"""S110 census: where the 1,933 instructions between the full pipeline and armcc live.

Not a gate -- armcc 5.06u7 is a local dependency, so this only runs on request:

    python tools/_gapcensus110.py            # all four tables
    python tools/_gapcensus110.py --shapes   # just the operand-shape table

The authoritative armcc count is the object-level one in tools/_armcc_corpus.py
(fromelf, 95 TU, 5,625).  This script reads armcc's `-S` text instead, which the
shape table needs; its own total is one line lower (5,624) because the text
classifier skips one pseudo/`NOP`-style line.  Both numbers are printed so the
two never get conflated.
"""
import os, re, sys, subprocess, collections, tempfile
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H

ARMCC = r'D:/Keil_v5/ARM/ARMCC/bin/armcc.exe'
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2']

DIRECTIVES = set('''ASSERT ATTR ENDP EXPORT EXPORTAS AREA THUMB DCD DCB DCW
IMPORT PRESERVE8 REQUIRE8 END KEEP MACRO EQU SPACE ALIGN CODE32 CODE16 ARM
ENTRY INCLUDE GET LTORG RN FIELD MAP FILEDEF PROC ENDFUNC'''.split())
NORM = {'MOVS': 'MOV', 'ADDS': 'ADD', 'SUBS': 'SUB', 'LSLS': 'LSL',
        'LSRS': 'LSR', 'ASRS': 'ASR', 'ORRS': 'ORR', 'BICS': 'BIC',
        'MVNS': 'MVN', 'MULS': 'MUL', 'RSBS': 'RSB', 'ANDS': 'AND',
        'EORS': 'EOR', 'ADCS': 'ADC', 'SBCS': 'SBC', 'CMPS': 'CMP',
        'CMNS': 'CMN', 'LDRSB': 'LDRSH', 'LDRT': 'LDR'}


def lines_of(text):
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith('.') or s.startswith(';') or s.startswith('@'):
            continue
        if not (ln.startswith(' ') or ln.startswith('\t')):
            continue
        p = s.split(None, 1)
        mn = p[0].upper()
        if mn.endswith(':') or mn in DIRECTIVES:
            continue
        yield NORM.get(mn, mn), (p[1] if len(p) > 1 else '')


def ops(rest):
    out, depth, cur = [], 0, ''
    for ch in rest:
        if ch in '[{': depth += 1
        elif ch in ']}': depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur.strip()); cur = ''
        else:
            cur += ch
    if cur.strip(): out.append(cur.strip())
    return out


def shape(mn, rest):
    o = ops(rest)
    if mn in ('LDR', 'STR', 'LDRB', 'STRB', 'LDRH', 'STRH', 'LDRSH', 'LDRD',
              'STRD'):
        mem = None
        for a in o[1:]:
            if a.startswith('['): mem = a
        if mem is None: return 'literal'
        if not mem.startswith('['): return 'literal'
        if re.search(r'\[pc', mem, re.I): return 'literal'
        if re.match(r'^\[r\d+\]$', mem): return 'base'
        if re.match(r'^\[r\d+,\s*#', mem): return 'offset'
        if re.match(r'^\[r\d+,\s*[+-]?r\d', mem): return 'indexed'
        if re.match(r'^\[sp', mem): return 'sp'
        return 'other'
    if mn in ('MOV', 'MVN'):
        if len(o) == 2 and o[1].startswith('#'): return 'imm'
        if len(o) == 2: return 'reg'
        return 'other'
    if mn in ('AND', 'ORR', 'EOR', 'BIC', 'ADD', 'SUB', 'LSL', 'LSR', 'ASR'):
        if len(o) == 3 and o[2].startswith('#'): return 'imm3'
        if len(o) == 3: return 'reg3'
        if len(o) == 2: return 'two'
        return 'other'
    return ''


def census(units, work):
    arkcc = os.path.join(ROOT, 'arkcc.exe')
    ours, errs = H.corpus_build(arkcc, work, BEST, 'ours', units)
    if errs:
        print('arkcc failures:', errs[:3]); return None

    def one(src):
        base = os.path.basename(src)
        out = os.path.join(work, 'arm_' + base.replace('.', '_') + '.s')
        cmd = [ARMCC, '-O2', '--cpu', 'Cortex-M4', '--c99', '-S', '-o', out]
        cmd += [a for a in H.COMMON if a != '--reloc-data']
        for d in H.INC_DIRS:
            cmd += ['-I', d]
        cmd += [src]
        p = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        if p.returncode != 0:
            return base, None
        with open(out, 'rb') as fh:
            return base, fh.read().decode('utf-8', 'replace')

    with ThreadPoolExecutor(max_workers=8) as ex:
        arm = dict(ex.map(one, units))
    return ours, arm


def main():
    shapes_only = '--shapes' in sys.argv
    units = H.corpus_units()
    work = tempfile.mkdtemp(prefix='gap110_')
    got = census(units, work)
    if got is None:
        return 1
    ours, arm = got

    ho = collections.Counter(); ha = collections.Counter()
    so = collections.Counter(); sa = collections.Counter()
    per = []
    for base, txt in ours.items():
        n = 0
        for mn, rest in lines_of(txt):
            ho[mn] += 1; n += 1
            k = shape(mn, rest)
            if k: so['%s/%s' % (mn, k)] += 1
        per.append([base, n, 0])
    for base, txt in arm.items():
        if txt is None: continue
        n = 0
        for mn, rest in lines_of(txt):
            ha[mn] += 1; n += 1
            k = shape(mn, rest)
            if k: sa['%s/%s' % (mn, k)] += 1
        for row in per:
            if row[0] == base: row[2] = n
    to = sum(r[1] for r in per); ta = sum(r[2] for r in per)
    print('units %d  full pipeline %d  armcc -S text %d  delta %+d'
          % (len(units), to, ta, to - ta))
    print('(armcc object-level total from tools/_armcc_corpus.py is 5,625)')

    if shapes_only:
        rows = sorted(set(so) | set(sa), key=lambda k: -(so[k] - sa[k]))
        print('%-26s %7s %7s %+7s' % ('shape', 'ours', 'armcc', 'delta'))
        for k in rows:
            if so[k] - sa[k] == 0: continue
            print('%-26s %7d %7d %+7d' % (k, so[k], sa[k], so[k] - sa[k]))
        return 0

    print('\n-- mnemonic histogram --')
    rows = sorted(set(ho) | set(ha), key=lambda k: -(ho[k] - ha[k]))
    print('%-10s %7s %7s %+7s' % ('mnem', 'ours', 'armcc', 'delta'))
    for k in rows:
        print('%-10s %7d %7d %+7d' % (k, ho[k], ha[k], ho[k] - ha[k]))

    print('\n-- operand shapes (non-zero delta) --')
    rows = sorted(set(so) | set(sa), key=lambda k: -(so[k] - sa[k]))
    print('%-26s %7s %7s %+7s' % ('shape', 'ours', 'armcc', 'delta'))
    for k in rows:
        if so[k] - sa[k] == 0: continue
        print('%-26s %7d %7d %+7d' % (k, so[k], sa[k], so[k] - sa[k]))

    print('\n-- per TU, worst first --')
    per.sort(key=lambda r: -(r[1] - r[2]))
    print('%-34s %6s %6s %+6s' % ('unit', 'ours', 'armcc', 'delta'))
    for base, a, b in per:
        if a - b == 0: continue
        print('%-34s %6d %6d %+6d' % (base, a, b, a - b))
    return 0


if __name__ == '__main__':
    sys.exit(main())
