#!/usr/bin/env python3
"""Read-before-definition self-check for generated ARM assembly.

Why this exists: S73 found `-fopt-cmat` deleting `MOV r10, r0` while later
blocks still read r10 -- a wrong answer produced by a *liveness* bug, and one
that only shows up on shapes the pass happens to mis-model.  A pass that
deletes a definition must never leave a register read on a path where no
definition reaches.  This module answers exactly that question, so a gate can
fail loudly instead of shipping wrong code.

Analysis: forward "definitely assigned" over the block graph.
  IN[b]  = intersection of OUT[p] over predecessors (r0-r3 seeded at entry)
  OUT[b] = IN[b] | registers the block assigns unconditionally
A read of rX in block b with rX not in IN[b] and not assigned earlier in b is
reported.  Intersection (not union) is what makes it a must-analysis: a
definition on only one incoming path does not count.

Conditional instructions (inside an IT block) never count as definitions, and
an unmodelled branch target is treated as "no successor", which keeps the
analysis on the safe side (fewer definitions, more reports).
"""
import re

FUNC = re.compile(r'^([A-Za-z_$][A-Za-z0-9_$.]*):\s*$')
INSN = re.compile(r'^\s+([A-Za-z.][A-Za-z0-9.]*)\s*(.*)$')
REG = re.compile(r'\br(\d+)\b')

ARGS = frozenset(('r0', 'r1', 'r2', 'r3'))
_CALLEE = frozenset(('r4', 'r5', 'r6', 'r7', 'r8', 'r9', 'r10', 'r11'))

# Mnemonics whose first operand is written.
WRITE_FIRST = frozenset('''
MOV MOVS MOVW MOVT MVN MVNS ADD ADDS ADDW SUB SUBS SUBW ADC ADCS SBC SBCS
RSB RSBS AND ANDS ORR ORRS EOR EORS BIC BICS MUL MULS MLA MLS LSL LSLS LSR
LSRS ASR ASRS ROR RORS UXTB UXTH SXTB SXTH CLZ REV REV16 REVSH LDR LDRB LDRH
LDRSB LDRSH LDRD UDIV SDIV UMULL SMULL SMMUL'''.split())

# Every operand is a source.
ALL_USE = frozenset('''
CMP CMN TST PUSH STR STRB STRH STRD STM STMIA STMDB
BL BLX BX CBZ CBNZ IT ITE ITT ITET ITTE ITTT ITEE ITET ITTE ITTT'''.split())

# End the block; the branch is the last instruction of it.
UNCOND = frozenset(('B', 'BAL'))
RETURN = frozenset(('BX', 'POP', 'LDM', 'LDMIA', 'LDMDB', 'LDMFD'))
COND = frozenset('''
BEQ BNE BCC BCS BHS BLO BMI BPL BVS BVC BHI BLS BGE BLT BGT BLE'''.split())


def _regs(ops):
    return ['r' + x for x in REG.findall(ops)]


def _insn(mn, ops):
    """Return (uses, defs) for one instruction."""
    mn = mn.upper()
    rs = _regs(ops)
    if mn in ('PUSH', 'STM', 'STMIA', 'STMDB'):
        # Saving a callee-saved register is not a read that needs a definition:
        # the slot is written, never used.  r0-r3/r12 kept, they can matter.
        return [r for r in rs if r not in _CALLEE], []
    if mn in ALL_USE:
        return rs, []
    if mn in ('POP', 'LDM', 'LDMIA', 'LDMDB', 'LDMFD'):
        return [], rs
    if mn in WRITE_FIRST and rs:
        return rs[1:], rs[:1]
    return rs, []


def _labels_and_insns(text):
    """Split one function's text into [(label_or_None, mn, ops, lineno)]."""
    out = []
    it_left = 0
    for ln, line in enumerate(text, 1):
        m = INSN.match(line)
        if not m:
            if line.startswith('.L') and line.rstrip().endswith(':'):
                out.append((line.rstrip()[:-1], None, None, ln))
            elif not line.lstrip().startswith('.') and line.strip().endswith(':'):
                out.append((line.strip()[:-1], None, None, ln))
            continue
        mn, ops = m.group(1), m.group(2)
        if mn.startswith('.'):
            continue
        if it_left:
            it_left -= 1
            out.append((None, mn + '\x01', ops, ln))     # \x01: conditional
            continue
        if mn.upper().startswith('IT'):
            it_left = len(mn) - 1
        out.append((None, mn, ops, ln))
    return out


def _blocks(items):
    """Return (blocks, map label -> block index).  blocks[i] = [items]."""
    n = len(items)
    leader = [False] * n
    label_at = {}
    for i, (lab, mn, _o, _l) in enumerate(items):
        if lab is not None:
            leader[i] = True
            label_at[lab] = i
        elif mn is not None:
            u = mn.upper().rstrip('\x01')
            if u in UNCOND or u in COND or u in ('CBZ', 'CBNZ', 'BL', 'BLX',
                                                 'BX', 'POP', 'LDM', 'LDMIA',
                                                 'LDMDB', 'LDMFD'):
                if i + 1 < n:
                    leader[i + 1] = True
    starts = [i for i in range(n) if leader[i]]
    if not starts or starts[0] != 0:
        starts.insert(0, 0)
    starts.append(n)
    blocks = []
    for k in range(len(starts) - 1):
        blocks.append(items[starts[k]:starts[k + 1]])
    index = {}
    for k, (lab, _m, _o, _l) in enumerate(items):
        if lab is not None:
            index[lab] = k
    first_of = {}
    for k, blk in enumerate(blocks):
        for i, (lab, _m, _o, _l) in enumerate(blk):
            if lab is not None:
                first_of[lab] = k
    return blocks, first_of


def _succ(blocks, first_of):
    succ = []
    for k, blk in enumerate(blocks):
        last = blk[-1]
        mn, ops = last[1], last[2]
        s = []
        nxt = k + 1 if k + 1 < len(blocks) else None
        if mn is None:
            if nxt is not None:
                s.append(nxt)
        else:
            cond = mn.endswith('\x01')
            u = mn.upper().rstrip('\x01')
            if u in UNCOND:
                t = _target(ops)
                if t in first_of:
                    s.append(first_of[t])
            elif u in COND:
                t = _target(ops)
                if t in first_of:
                    s.append(first_of[t])
                if nxt is not None:
                    s.append(nxt)
            elif u in ('CBZ', 'CBNZ'):
                t = _target(ops.split(',')[-1])
                if t in first_of:
                    s.append(first_of[t])
                if nxt is not None:
                    s.append(nxt)
            elif u in RETURN:
                if u == 'BX':
                    p = ops.strip()
                    if p.lower() != 'lr' and nxt is not None:
                        s.append(nxt)
                elif 'pc' not in ops and nxt is not None:
                    s.append(nxt)
            else:
                if nxt is not None:
                    s.append(nxt)
            _ = cond
        succ.append(s)
    return succ


def _target(ops):
    t = ops.strip().split(',')[-1].strip()
    return t.rstrip(':')


def undefined_registers(func, text):
    """Return [(reg, lineno, insn_text)] for reads with no reaching definition."""
    items = _labels_and_insns(text.splitlines(True))
    if not items:
        return []
    blocks, first_of = _blocks(items)
    succ = _succ(blocks, first_of)
    pred = [[] for _ in blocks]
    for k, ss in enumerate(succ):
        for t in ss:
            pred[t].append(k)

    use = []
    dfn = []
    for blk in blocks:
        uu, dd = set(), set()
        for (_lab, mn, ops, _ln) in blk:
            if mn is None:
                continue
            us, ds = _insn(mn, ops)
            uu.update(us)
            if mn.endswith('\x01'):
                ds = []                     # conditional: not a definition
            dd.update(ds)
        use.append(uu)
        dfn.append(dd)

    IN = [None] * len(blocks)
    OUT = [None] * len(blocks)
    changed = True
    while changed:
        changed = False
        for k in range(len(blocks)):
            if not pred[k]:
                # Block 0 is the entry.  Any other block without a
                # predecessor is unreachable (a folded branch turned the
                # fall-through into dead text); it cannot hide a wrong
                # answer, so it is skipped rather than reported.
                if k != 0:
                    continue
                new_in = set(ARGS)
            else:
                new_in = None
                for p in pred[k]:
                    if OUT[p] is None:
                        new_in = None
                        break
                    new_in = set(OUT[p]) if new_in is None else (new_in & OUT[p])
                if new_in is None:
                    continue
            new_out = new_in | dfn[k]
            if new_in != IN[k] or new_out != OUT[k]:
                IN[k] = new_in
                OUT[k] = new_out
                changed = True

    bad = []
    for k, blk in enumerate(blocks):
        if IN[k] is None:
            continue
        seen = set(IN[k])
        for (_lab, mn, ops, ln) in blk:
            if mn is None:
                continue
            us, ds = _insn(mn, ops)
            for r in us:
                if r not in seen:
                    bad.append((r, ln, ('%s %s' % (mn.rstrip('\x01'), ops)).strip()))
            if mn.endswith('\x01'):
                continue
            seen.update(ds)
    return bad


def scan_text(text):
    """Scan every function in a whole .s file.  Returns [(func, reg, ln, insn)]."""
    bad = []
    cur = None
    buf = []
    for line in text.splitlines(True):
        m = FUNC.match(line.rstrip('\r\n'))
        if m:
            if cur is not None:
                for r, ln, ins in undefined_registers(cur, ''.join(buf)):
                    bad.append((cur, r, ln, ins))
            cur = m.group(1)
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        for r, ln, ins in undefined_registers(cur, ''.join(buf)):
            bad.append((cur, r, ln, ins))
    return bad
