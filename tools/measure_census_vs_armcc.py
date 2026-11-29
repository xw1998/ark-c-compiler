#!/usr/bin/env python3
"""Census the 95-unit HAL corpus instruction by instruction, armcc vs arkcc.

Why this tool exists: `docs/COMPARISON.md` compares two totals (5,619 insns /
13,920 B for armcc -O2 against our stack).  A total says how far we are, not
where the distance comes from.  This tool compiles the same corpus with the real
`armcc.exe` (16,039,376 B, ARM Compiler 5.06u7 build 960, licensed on this
machine), disassembles it with `fromelf -c`, and prints the two instruction
censuses side by side by mnemonic *class*, so every later slice can be aimed at
the class that actually carries the extra instructions.

Read-only with respect to the repository: objects are written to a temporary
directory, nothing is committed.
"""
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H        # the shared corpus harness

ARMCC = r'D:/Keil_v5/ARM/ARMCC/bin/armcc.exe'
FROMELF = r'D:/Keil_v5/ARM/ARMCC/bin/fromelf.exe'

ARMCC_FLAGS = ['--cpu', 'Cortex-M4', '--c99', '-O2', '-c']
ARK_FLAGS = list(H.BASE) + ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

# Mnemonic classes.  Every class answers one question about where the
# instructions go, so a slice can be aimed without re-reading the listing.
CLASSES = [
    ('stack',    ('PUSH', 'POP')),
    ('mem',      ('LDR', 'LDRB', 'LDRH', 'LDRSB', 'LDRSH', 'LDRD',
                  'STR', 'STRB', 'STRH', 'STRD',
                  'LDM', 'LDMIA', 'STM', 'STMIA')),
    ('mov',      ('MOV', 'MOVS', 'MOVW', 'MOVT')),
    ('addsub',   ('ADD', 'ADDS', 'ADDW', 'ADC', 'SUB', 'SUBS', 'SUBW', 'SBC',
                  'RSB', 'NEG')),
    ('logic',    ('AND', 'ANDS', 'ORR', 'ORRS', 'EOR', 'EORS', 'BIC', 'BICS',
                  'MVN', 'MVNS', 'TST', 'ORNW')),
    ('shift',    ('LSL', 'LSLS', 'LSR', 'LSRS', 'ASR', 'ASRS', 'ROR', 'RORS',
                  'RRX')),
    ('muldiv',   ('MUL', 'MULS', 'MLA', 'MLS', 'UDIV', 'SDIV', 'UMULL',
                  'SMULL', 'SMMUL')),
    ('cmp',      ('CMP', 'CMN')),
    ('branch',   ('B', 'Bcc', 'BEQ', 'BNE', 'BGT', 'BLT', 'BGE', 'BLE', 'BHI',
                  'BLS', 'BHS', 'BLO', 'BLO', 'BPL', 'BMI', 'BVS', 'BVC',
                  'BAL', 'CBZ', 'CBNZ')),
    ('call',     ('BL', 'BLX', 'BX')),
    ('sat',      ('SXTB', 'SXTH', 'UXTB', 'UXTH', 'SBFX', 'UBFX', 'BFI',
                  'BFC', 'REV', 'REV16', 'REVSH', 'CLZ', 'RBIT')),
]
UNCAT = 'other'

# `0x00000000:    ba40        @.      REV16    r0,r0`
FROMELF_LINE = re.compile(
    r'^\s+0x([0-9a-fA-F]{8}):\s+([0-9a-fA-F]+)\s+\S+\s+([A-Za-z.][A-Za-z0-9.]*)\s*(.*)$')


def klass(mn):
    up = mn.upper()
    for name, mns in CLASSES:
        if up in mns:
            return name
    return UNCAT


def armcc_build(work, src, tag):
    obj = os.path.join(work, tag + '.o')
    cmd = [ARMCC] + ARMCC_FLAGS + ['-D', 'STM32F401xE', '-D', 'USE_HAL_DRIVER']
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += [src, '-o', obj]
    p = subprocess.run(cmd, cwd=work, capture_output=True)
    if p.returncode != 0:
        out = (p.stdout or b'').decode('utf-8', 'replace') + \
              (p.stderr or b'').decode('utf-8', 'replace')
        return None, out.strip().splitlines()[:3]
    p = subprocess.run([FROMELF, '-c', obj], cwd=work, capture_output=True)
    if p.returncode != 0:
        return None, ['fromelf failed']
    return p.stdout.decode('utf-8', 'replace'), None


def armcc_census(text):
    """Return (insns, bytes, {class: [insns, bytes]}, {mn: insns})."""
    insns = 0
    nbytes = 0
    by_class = {}
    by_mn = {}
    in_code = False
    for line in text.splitlines():
        if line.startswith('** Section #'):
            in_code = 'SHF_EXECINSTR' in line
            continue
        if not in_code:
            continue
        m = FROMELF_LINE.match(line)
        if not m:
            continue
        enc = m.group(2)
        mn = m.group(3)
        n = len(enc) // 2
        insns += 1
        nbytes += n
        c = klass(mn)
        slot = by_class.setdefault(c, [0, 0])
        slot[0] += 1
        slot[1] += n
        by_mn[mn.upper()] = by_mn.get(mn.upper(), 0) + 1
    return insns, nbytes, by_class, by_mn


ARK_LINE = re.compile(r'^(\s+)([A-Za-z.][A-Za-z0-9.]*)\s*(.*)$')
ARK_BYTES = {}          # mnemonic -> bytes, filled by measure_code_bytes


def ark_census(text):
    insns = 0
    by_class = {}
    by_mn = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(('.', '#', '@', ';')):
            continue
        m = ARK_LINE.match(line)
        if not m:
            continue
        mn = m.group(2)
        u = mn.upper()
        if u.startswith('.') or u in ('EQU', 'SECTION', 'AREA'):
            continue
        insns += 1
        c = klass(u)
        by_class.setdefault(c, [0, 0])[0] += 1
        by_mn[u] = by_mn.get(u, 0) + 1
    return insns, by_class, by_mn


def main(argv):
    arkcc = argv[1] if len(argv) > 1 else os.path.join(ROOT, 'arkcc.exe')
    threads = 8
    for a in argv[2:]:
        if a.startswith('--threads='):
            threads = int(a.split('=')[1])
    units = H.corpus_units()
    work = tempfile.mkdtemp(prefix='census_')

    def one(i_src):
        i, src = i_src
        tag = 'a%03d' % i
        text, err = armcc_build(work, src, tag)
        if err:
            return i, os.path.basename(src), None, None, err
        res = armcc_census(text)
        return i, os.path.basename(src), None, res, None

    a_ins = a_by = 0
    a_class = {}
    a_mn = {}
    fails = []
    with ThreadPoolExecutor(max_workers=threads) as ex:
        for i, name, _, res, err in ex.map(one, enumerate(units)):
            if err:
                fails.append((name, err))
                continue
            ai, ab, ac, am = res
            a_ins += ai
            a_by += ab
            for c, (n, b) in ac.items():
                s = a_class.setdefault(c, [0, 0])
                s[0] += n
                s[1] += b
            for k, v in am.items():
                a_mn[k] = a_mn.get(k, 0) + v

    # our side: the same corpus through the switch-on stack
    ok_units = [u for u in units]
    ark_ins = 0
    ark_class = {}
    ark_mn = {}
    ark_err = []

    def mine(i_src):
        i, src = i_src
        text, err = H.build_asm(arkcc, work, src, ARK_FLAGS, 'k%03d' % i)
        if err:
            return i, os.path.basename(src), None, err
        return i, os.path.basename(src), ark_census(text), None

    with ThreadPoolExecutor(max_workers=threads) as ex:
        for i, name, res, err in ex.map(mine, enumerate(ok_units)):
            if err:
                ark_err.append((name, err))
                continue
            n, cls, mn = res
            ark_ins += n
            for c, v in cls.items():
                ark_class.setdefault(c, [0, 0])[0] += v[0]
            for k, v in mn.items():
                ark_mn[k] = ark_mn.get(k, 0) + v

    print('units            %d   armcc built %d / arkcc built %d'
          % (len(units), len(units) - len(fails), len(units) - len(ark_err)))
    for name, err in fails[:5]:
        print('  armcc FAIL %-34s %s' % (name, err[0] if err else ''))
    for name, err in ark_err[:5]:
        print('  arkcc FAIL %-34s %s' % (name, err))
    print()
    print('%-10s %9s %9s %9s %9s %8s' %
          ('class', 'armcc', 'armcc B', 'arkcc', 'arkcc B', 'ark/arm'))
    keys = sorted(set(a_class) | set(ark_class),
                  key=lambda c: -(a_class.get(c, [0, 0])[0] +
                                  ark_class.get(c, [0, 0])[0]))
    for c in keys:
        ai, ab = a_class.get(c, [0, 0])
        ki, kb = ark_class.get(c, [0, 0])
        print('%-10s %9d %9d %9d %9d %8s' %
              (c, ai, ab, ki, kb, ('%.2f' % (ki / ai)) if ai else '-'))
    print('%-10s %9d %9d %9d %9d %8.2f' %
          ('TOTAL', a_ins, a_by, ark_ins, 0, ark_ins / a_ins if a_ins else 0))
    print()
    print('top mnemonics armcc :', ', '.join(
        '%s=%d' % kv for kv in sorted(a_mn.items(), key=lambda kv: -kv[1])[:14]))
    print('top mnemonics arkcc :', ', '.join(
        '%s=%d' % kv for kv in sorted(ark_mn.items(), key=lambda kv: -kv[1])[:14]))
    print('\nwork dir', work)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))