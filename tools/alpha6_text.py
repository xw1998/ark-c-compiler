#!/usr/bin/env python3
"""alpha-6 census, part two: is the text layer really exhausted?

Section 104 of docs/EXPR_MODEL.md claims that every local rewrite left in the
final text is in the tens of instructions, so the remaining 2,223-instruction
gap to armcc cannot be closed by another peephole.  This script is the evidence
for that claim: five independent censuses over the whole 95-TU corpus, each
measured at the current best arm (H.BASE + BEST + -fopt-bittest) and, where it
matters, at the two pure arms as well.

  T1  ldr+mov            `LDR rA, [sp, #k]` / `MOV rD, rA`   -> `LDR rD, [sp, #k]`
  T2  stld               `STR rX, [sp, #k]` ... `LDR rY, [sp, #k]` inside one
                         block with no other access to k  (block-local slot)
  T3  dup-dest           an instruction whose destination is written again by a
                         later instruction in the same block without being read
                         -- counted only for the shapes whose arity is
                         unambiguous, so the number is a *lower* bound
  T4  dead frame store   `STR rX, [sp, #k]` where no `LDR ... [sp, #k]` and no
                         `ADD rY, sp, #k` exists anywhere in the function
  T5  three-address      `MOV rD, rS` fused with the following data-processing
                         instruction that can absorb rS as a separate operand

Every rule here is "rather miss than misreport": a register is treated as read
whenever it appears anywhere in an operand, including inside `[...]`; `MOVT`
always counts as reading its destination (it only writes the upper half); a
two-operand data-processing form (`LSL rD, rS` with no third operand) counts as
reading its destination.

Usage:  python tools/alpha6_text.py ./arkcc.exe
"""
import collections
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H          # noqa: E402

BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-bittest']
ARMS = [('best', BEST),
        ('value', BEST + ['-fopt-ssaemit']),
        ('stack', BEST + ['-fno-opt-bot2'])]

REG = re.compile(r'\br\d+\b|\bsp\b|\blr\b|\bpc\b')
LDRSP = re.compile(r'^LDR\s+(r\d+),\s*\[sp,\s*#(\d+)\]$')
STRSP = re.compile(r'^STR\s+(r\d+),\s*\[sp,\s*#(\d+)\]$')
ADDSP = re.compile(r'^ADD\s+(r\d+),\s*sp,\s*#(\d+)$')
MOVREG = re.compile(r'^MOV\s+(r\d+),\s*(r\d+)$')
MOVIMM = re.compile(r'^MOV\s+(r\d+),\s*#')
FUNC = re.compile(r'^([A-Za-z_]\w*):$')
TERM = {'B', 'BX', 'BLX', 'CBZ', 'CBNZ'}
DP3 = {'ADD', 'SUB', 'RSB', 'AND', 'ORR', 'EOR', 'BIC', 'MUL', 'LSL', 'LSR', 'ASR'}
# shapes whose destination is unambiguously written whole, with the operand
# list unambiguous about whether the destination is also read
FULLWRITE = {'MOV', 'MOVW', 'MVN', 'ADD', 'SUB', 'RSB', 'AND', 'ORR', 'EOR',
             'BIC', 'LSL', 'LSR', 'ASR', 'MUL', 'LDR'}


def parse(s):
    p = s.split(None, 1)
    mn = p[0]
    rest = p[1] if len(p) > 1 else ''
    ops = [x.strip() for x in rest.split(',')] if rest else []
    return mn, ops, rest


def blocks_of(lines):
    blocks, cur = [], []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith('@'):
            continue
        if s.startswith('.'):
            continue
        if s.endswith(':'):
            if cur:
                blocks.append(cur)
                cur = []
            continue
        if not H.is_insn(ln):
            continue
        cur.append(s)
        mn = s.split(None, 1)[0]
        if mn in TERM or (mn == 'POP' and 'pc' in s):
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def census(ark, flags, tag):
    work = os.path.join(os.environ.get('TEMP', '/tmp'), 'a6text')
    os.makedirs(work, exist_ok=True)

    def one(src):
        base = os.path.basename(src)
        txt, err = H.build_asm(ark, work, src, flags, tag + '_' + base.replace('.', '_'))
        return base, txt if not err else None

    tot = collections.Counter()
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(one, H.corpus_units()))
    for _base, txt in rows:
        if txt is None:
            continue
        lines = txt.splitlines()
        # T4 is per function: collect which slots are read / address-taken
        funcs, cur = [], None
        for ln in lines:
            s = ln.strip()
            m = FUNC.match(s)
            if m and not s.startswith('.L'):
                if cur:
                    funcs.append(cur)
                cur = (s[:-1], [])
                continue
            if cur is not None and (H.is_insn(ln) or s.endswith(':')):
                cur[1].append(s)
        if cur:
            funcs.append(cur)
        for _name, ins in funcs:
            reads = set()
            addrs = set()
            for s in ins:
                m = LDRSP.match(s)
                if m:
                    reads.add(m.group(2))
                m = ADDSP.match(s)
                if m:
                    addrs.add(m.group(2))
            for s in ins:
                m = STRSP.match(s)
                if m and m.group(2) not in reads and m.group(2) not in addrs:
                    tot['T4'] += 1
        for blk in blocks_of(lines):
            # T1
            for a, b in zip(blk, blk[1:]):
                m1 = LDRSP.match(a)
                m2 = MOVREG.match(b)
                if m1 and m2 and m1.group(1) == m2.group(2) and m1.group(1) != m2.group(1):
                    tot['T1'] += 1
            # T2
            st = collections.Counter()
            ld = collections.Counter()
            for s in blk:
                m = STRSP.match(s)
                if m:
                    st[m.group(2)] += 1
                    continue
                m = LDRSP.match(s)
                if m:
                    ld[m.group(2)] += 1
            for k in st:
                if st[k] == 1 and ld.get(k, 0) == 1:
                    tot['T2'] += 1
            # T3 and T5
            for i, s in enumerate(blk):
                mn, ops, rest = parse(s)
                if mn in FULLWRITE and ops and re.match(r'^r\d+$', ops[0]):
                    d = ops[0]
                    for t in blk[i + 1:]:
                        tmn, tops, trest = parse(t)
                        toks = REG.findall(trest)
                        use = sum(1 for x in toks if x == d)
                        # only a form that provably does not read its own
                        # destination may have that occurrence discounted
                        if tmn in FULLWRITE and tops and tops[0] == d:
                            if tmn in ('MOV', 'MOVW', 'MVN', 'LDR') and len(tops) == 2:
                                use -= 1
                            elif tmn in DP3 and len(tops) == 3:
                                use -= 1
                        if use > 0:
                            break
                        if tmn in FULLWRITE and tops and tops[0] == d and tmn != 'MOVT':
                            tot['T3'] += 1
                            break
                        if tmn in TERM:
                            break
                if mn == 'MOV' and len(ops) == 2:
                    m1 = MOVREG.match(s)
                    if not m1 or i + 1 >= len(blk):
                        continue
                    d, s2 = m1.group(1), m1.group(2)
                    if d == s2:
                        continue
                    tmn, tops, _t = parse(blk[i + 1])
                    if tmn not in DP3:
                        continue
                    if len(tops) == 3 and tops[0] == d and tops[1] == d:
                        tot['T5'] += 1          # OP rD, rD, <src|#imm>
                    elif len(tops) == 2 and tops[0] == d:
                        tot['T5'] += 1          # two-operand accumulator form
    return tot


def main():
    ark = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else './arkcc.exe')
    print('%-6s %6s %6s %6s %6s %6s %7s' %
          ('arm', 'T1', 'T2', 'T3', 'T4', 'T5', 'TOTAL'))
    for tag, flags in ARMS:
        t = census(ark, flags, tag)
        print('%-6s %6d %6d %6d %6d %6d %7d' %
              (tag, t['T1'], t['T2'], t['T3'], t['T4'], t['T5'],
               t['T1'] + t['T2'] + t['T3'] + t['T4'] + t['T5']))


if __name__ == '__main__':
    main()
