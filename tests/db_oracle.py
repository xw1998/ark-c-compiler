"""Independent reconstruction of the S84 text-level dead block deletion.

Nothing here shares code or constants with the compiler: it reads the
`-S` text, rebuilds each function's control-flow graph from the mnemonics and
local labels, and returns the line numbers of the instruction lines no path
from the entry can reach.  `tests/run_deadblk_tests.py` asserts that the
switch-on text is exactly the switch-off text minus those lines.

Mirrored rules (docs/EXPR_MODEL.md S84.3):
  - a function starts at `.type NAME, %function` and ends at `.size NAME, ...`;
  - a line ending in `:` is a label; `.name` lines are directives: data
    directives (`.word`, ...) end the fall-through path, everything else in
    the known set is transparent, and a directive outside the known set makes
    the whole function unanalysable;
  - `.arkdatasym NAME` tags the instruction after it, which is never deleted;
  - an instruction inside an IT block is never deleted;
  - an unresolvable control transfer (a branch to an unknown label, `BX rN`,
    `MOV pc, ...`, a branch inside an IT block) makes the function
    unanalysable.
"""
import re

DATA = ('.word', '.byte', '.short', '.int', '.long', '.ascii', '.asciz',
        '.string', '.hword', '.quad', '.4byte', '.2byte', '.1byte', '.space',
        '.zero', '.fill')
THRU = ('.loc', '.cfi_', '.align', '.p2align', '.balign', '.thumb_func',
        '.global', '.globl', '.type', '.file', '.section', '.text', '.syntax',
        '.arch', '.fpu', '.eabi_attribute', '.code', '.thumb', '.arm',
        '.weak', '.equ', '.set', '.skip', '.ident', '.symver',
        '.bss', '.data', '.arkdata', '.arktext', '.ark_buf',
        '.init_array', '.fini_array')
COND = ('BNE', 'BEQ', 'BLS', 'BHI', 'BCC', 'BCS', 'BLO', 'BHS',
        'BMI', 'BPL', 'BGT', 'BGE', 'BLT', 'BLE', 'BVS', 'BVC')
class Bail(Exception):
    pass


LAST_BAIL = [None]


def _classify(line):
    s = line.strip()
    if not s:
        return 'thru'
    if s.endswith(':') and not s.startswith('..'):
        return 'label'
    if s.startswith(';') or s.startswith('@'):
        return 'thru'
    if s[0] == '.':
        if s.startswith('.arkdatasym'):
            return 'mark'
        for d in DATA:
            if s == d or s.startswith(d + ' ') or s.startswith(d + '\t'):
                return 'data'
        for d in THRU:
            if s.startswith(d):
                return 'thru'
        return 'unknown'
    if ' ' not in s:
        return 'opaque'          # a mnemonic with no operands (NOP)
    return 'insn'


def _split(s):
    """`ADD r0, r1, #4` -> ('ADD', ['r0', 'r1', '#4'])."""
    p = s.split(None, 1)
    mn = p[0]
    if len(p) == 1:
        return mn, []
    return mn, [x.strip() for x in p[1].split(',')]


def _branches(mn):
    return (mn in COND or mn in ('B', 'B.W', 'CBZ', 'CBNZ', 'BX', 'BLX') or
            mn.startswith('BL'))  # BL/BLX only: BIC/BFI/BFC are not branches


def _it_count(mn):
    if mn[:2] != 'IT':
        return -1
    for ch in mn:
        if ch not in 'IT':
            return -1
    return len(mn) - 2


def _has_pc(ops):
    return any(re.search(r'(?<![A-Za-z0-9_])pc(?![A-Za-z0-9_])', o) for o in ops)


def _fn_dead(region):
    """Line indices (relative to `region`) the rule deletes."""
    kinds = [_classify(l) for l in region]
    if 'unknown' in kinds:
        return []
    n = len(region)
    prot = [k == 'opaque' for k in kinds]
    pending = False
    for i, k in enumerate(kinds):
        if k == 'mark':
            pending = True
            continue
        if k == 'thru':
            continue
        if k == 'insn' and pending:
            prot[i] = True
        pending = False
    left = 0
    for i, k in enumerate(kinds):
        if k != 'insn':
            continue
        mn, ops = _split(region[i].strip())
        c = _it_count(mn)
        if c >= 0:
            left = c
            continue
        if left > 0:
            prot[i] = True
            left -= 1

    lab = {}
    for i, k in enumerate(kinds):
        if k == 'label':
            lab[region[i].strip()[:-1]] = i

    def succ(i):
        k = kinds[i]
        if k in ('thru', 'label', 'mark', 'opaque'):
            return [i + 1]
        if k == 'data':
            return []
        s = region[i].strip()
        mn, ops = _split(s)
        if prot[i]:
            if _branches(mn):
                raise Bail(('site1', s))
            return [i + 1]
        if mn == 'B' and len(ops) == 1 and ops[0].startswith('.'):
            if ops[0] not in lab:
                raise Bail(('site2', s))
            return [lab[ops[0]]]
        if mn in COND and len(ops) == 1 and ops[0].startswith('.'):
            if ops[0] not in lab:
                raise Bail(('site3', s))
            return [lab[ops[0]], i + 1]
        if mn in ('CBZ', 'CBNZ'):
            if len(ops) != 2 or ops[1] not in lab:
                raise Bail(('site4', s))
            return [lab[ops[1]], i + 1]
        if mn == 'BX':
            if ops == ['lr']:
                return []
            raise Bail(('site5', s))
        if mn == 'BL' or mn == 'BLX' or mn.startswith('BL'):
            return [i + 1]
        if mn == 'POP' or mn.startswith('LDM'):
            if ops and _has_pc(ops):
                return []
            return [i + 1]
        if mn in ('MOV', 'ADD') and len(ops) == 2 and ops[0] == 'pc':
            raise Bail(('site6', s))
        if _branches(mn):
            raise Bail(('site7', s))
        return [i + 1]

    seen = {0}
    st = [0]
    try:
        while st:
            i = st.pop()
            for j in succ(i):
                if 0 <= j < n and j not in seen:
                    seen.add(j)
                    st.append(j)
    except Bail as e:
        LAST_BAIL[0] = e.args[0]
        return []
    return [i for i in range(n)
            if kinds[i] == 'insn' and i not in seen and not prot[i]]


_TYPE = re.compile(r'^\.type\s+(\S+),\s*%function')


def dead_lines(lines):
    """Indices into `lines` (the whole text, split on '\\n') to delete."""
    out = []
    n = len(lines)
    i = 0
    while i < n:
        m = _TYPE.match(lines[i].strip())
        if not m:
            i += 1
            continue
        name = m.group(1)
        pat = re.compile(r'^\.size\s+%s\s*,' % re.escape(name))
        j = i + 1
        while j < n and not pat.match(lines[j].strip()):
            j += 1
        if j >= n:
            break
        out += [i + k for k in _fn_dead(lines[i:j])]
        i = j + 1
    return out


def apply(lines):
    dead = set(dead_lines(lines))
    return [l for k, l in enumerate(lines) if k not in dead], len(dead)
