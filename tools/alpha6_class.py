#!/usr/bin/env python3
"""alpha-6 census: which instruction class carries the gap to armcc.

Read-only.  Builds the whole 95-TU corpus twice -- once with arkcc at the current
best arm (BEST + -fopt-bittest), once with armcc 5 at -O2 -- and prints a
per-class instruction histogram for both, plus the ratio.

The classes are deliberately coarse so the number cannot be massaged:

  mov        MOV / MOVS / MOVW / MOVT / MVN
  frame      PUSH / POP / STR|LDR whose base is sp / STMDB|LDMIA|STM|LDM fd
  mem        every other LDR / STR (incl. LDRB/H/SB/SH), LDMIA/STMIA on a
             non-sp base
  addsub     ADD(S) / SUB(S) / ADC / SBC / RSB
  cmp        CMP / CMN / TST / TEQ
  branch     B / B<cond> / BL / BX / BLX / CBZ / CBNZ
  logic      AND / ORR / EOR / BIC / LSL / LSR / ASR / ROR
  mul        MUL / MLA / UMULL / SMULL / UMLAL / SMLAL
  misc       everything else that is a real instruction

Usage:  python tools/alpha6_class.py ./arkcc.exe
"""
import collections
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H          # noqa: E402

ARMCC = r'D:/Keil_v5/ARM/ARMCC/bin/armcc.exe'
FROMELF = r'D:/Keil_v5/ARM/ARMCC/bin/fromelf.exe'
ARMCC_FLAGS = ['--cpu', 'Cortex-M4', '--c99', '-O2', '-c']
BEST = H.BASE + ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
                 '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
                 '-fopt-spill', '-fopt-bittest']

MOV = {'MOV', 'MOVS', 'MOVW', 'MOVT', 'MVN', 'MRS', 'MSR'}
FRAME = {'PUSH', 'POP', 'STMDB', 'LDMIA', 'STM', 'LDM'}
ADDSUB = {'ADD', 'ADDS', 'SUB', 'SUBS', 'ADC', 'ADCS', 'SBC', 'SBCS', 'RSB', 'RSBS'}
CMP = {'CMP', 'CMN', 'TST', 'TEQ'}
LOGIC = {'AND', 'ANDS', 'ORR', 'ORRS', 'EOR', 'EORS', 'BIC', 'BICS',
         'LSL', 'LSLS', 'LSR', 'LSRS', 'ASR', 'ASRS', 'ROR', 'RORS'}
MUL = {'MUL', 'MULS', 'MLA', 'MLS', 'UMULL', 'SMULL', 'UMLAL', 'SMLAL'}
SKIP = {'DCD', 'DCW', 'DCB', 'DCQ', 'ALIGN', 'SPACE', 'FIELD', 'EQU', 'DCI'}
MEM = {'LDR', 'LDRB', 'LDRH', 'LDRSB', 'LDRSH', 'LDRD', 'LDM', 'LDMIA',
       'STR', 'STRB', 'STRH', 'STRD', 'STM', 'STMIA', 'STMDB'}

ARMCC_LINE = re.compile(r'^\s+0x([0-9a-fA-F]{8}):\s+([0-9a-fA-F]+)\s+\S+\s+([A-Za-z.][A-Za-z0-9.]*)')


def bucket(mn, rest):
    if mn in MOV:
        return 'mov'
    if mn in FRAME:
        return 'frame'
    if mn in MEM:
        if 'sp' in rest or 'r13' in rest:
            return 'frame'
        return 'mem'
    if mn in ADDSUB:
        return 'addsub'
    if mn in CMP:
        return 'cmp'
    if mn in MUL:
        return 'mul'
    if mn in LOGIC:
        return 'logic'
    if mn == 'B' or mn.startswith('B') and mn not in MEM:
        return 'branch'
    if mn in ('BX', 'BLX', 'CBZ', 'CBNZ'):
        return 'branch'
    return 'misc'


def ours_count(h, src, work):
    unit = os.path.basename(src)
    txt, err = h['build_asm'](h['ark'], work, src, BEST, 'a6_' + unit.replace('.', '_'))
    if err or txt is None:
        return None
    c = collections.Counter()
    for ln in txt.splitlines():
        mn, rest = H.insn(ln)
        if mn is None or mn in SKIP:
            continue
        if mn.startswith('.') or mn.startswith('@'):
            continue
        c[bucket(mn.upper(), rest)] += 1
        c['_total'] += 1
    return c


def armcc_count(work, src):
    unit = os.path.basename(src)
    obj = os.path.join(work, 'a6_' + unit + '.o')
    cmd = [ARMCC] + ARMCC_FLAGS + ['-D', 'STM32F401xE', '-D', 'USE_HAL_DRIVER']
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += [src, '-o', obj]
    p = subprocess.run(cmd, cwd=work, capture_output=True)
    if p.returncode:
        return None
    p = subprocess.run([FROMELF, '-c', obj], cwd=work, capture_output=True)
    c = collections.Counter()
    in_code = False
    for line in p.stdout.decode('utf-8', 'replace').splitlines():
        if line.startswith('** Section #'):
            in_code = 'SHF_EXECINSTR' in line
            continue
        if not in_code:
            continue
        m = ARMCC_LINE.match(line)
        if not m or m.group(3).upper() in SKIP:
            continue
        mn = m.group(3).upper()
        rest = line[m.end():]
        c[bucket(mn, rest.lower())] += 1
        c['_total'] += 1
    return c


def main():
    ark = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else './arkcc.exe')
    work = os.path.join(os.environ.get('TEMP', '/tmp'), 'a6class')
    os.makedirs(work, exist_ok=True)
    units = H.corpus_units()
    h = {'build_asm': H.build_asm, 'ark': ark}
    with ThreadPoolExecutor(max_workers=8) as ex:
        o_rows = list(ex.map(lambda s: ours_count(h, s, work), units))
        a_rows = list(ex.map(lambda s: armcc_count(work, s), units))
    O, A = collections.Counter(), collections.Counter()
    bad = []
    for src, o, a in zip(units, o_rows, a_rows):
        if o is None or a is None:
            bad.append(os.path.basename(src))
            continue
        O.update(o)
        A.update(a)
    if bad:
        print('SKIPPED:', bad)
    order = ['mov', 'frame', 'mem', 'addsub', 'cmp', 'logic', 'branch', 'mul', 'misc']
    print('%-8s %8s %8s %7s   %s' % ('class', 'arkcc', 'armcc', 'ratio', 'delta'))
    for k in order:
        o, a = O[k], A[k]
        print('%-8s %8d %8d %6.2fx   %+d' % (k, o, a, (o / a) if a else 0, o - a))
    print('%-8s %8d %8d %6.2fx   %+d' % ('TOTAL', O['_total'], A['_total'],
                                         O['_total'] / A['_total'],
                                         O['_total'] - A['_total']))


if __name__ == '__main__':
    main()
