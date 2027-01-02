#!/usr/bin/env python3
"""Gate for the S206 `-O` full opt presets (docs/S206OPALL.md).

S203 folded the 11 S192-S202 fold passes into the `-O` levels; the other 66
flags of the recommended chain (S16 base chain 33 + S202 recommended chain
B1-B3 33) still had to be spelled out by hand.  S206 folds the chain into the
`-O` levels; S213 (docs/S213O2PRESET.md) adds the three S208 passes
(inline1, deadload, reload) to -O2/-O3 only; S218 (docs/S218CHAINPRED.md)
adds `chainpred` to the chain (77 -> 78 flags, -O2/-O3 preset 80 -> 81
bits); S219 (docs/S219TIDY.md) adds `tidy` to the chain (78 -> 79 flags,
-O2/-O3 preset 81 -> 82 bits):

  -O0   all 79 off (the three S208 passes off)
  -O1   group A 33 + the first five folds (slimfold..microfold)      = 38
  -O2   all 79 + inline1 + deadload + reload = 82 on  (-O3 is clamped to
        -O2, so the same)
  -O3   all 82 on

An explicit per-pass `-fopt-*` / `-fno-opt-*` anywhere on the command line
puts the driver in manual mode: `-O` then does NOT expand the preset.  The
two master switches are position-sensitive, always honoured, and do not
enter manual mode:

  -fopt-fold / -fno-opt-fold   the 11 fold passes only
  -fopt-all  / -fno-opt-all    all 79 preset flags

Every preset bit is ANDed with its compile-time `ARKCC_FEATURE_OPT_<PASS>`
macro.

What this gate pins (the frozen S206 admission numbers):

  1. PRESET MATRIX.  `-v` reports the exact 79-bit vector for -O0/-O1/-O2/
     -O3, -O2 -fopt-fold, -O1 -fopt-fold, -O1 -fopt-all, -O2 -fno-opt-all,
     -O2 -fno-opt-fold and the manual-mode probes -O2 -fopt-boolbr,
     -O2 -fopt-thinfold, -O2 -fno-opt-all -fopt-boolbr.
  2. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BOOLBR=0
     -DARKCC_FEATURE_OPT_TRIMFOLD=0 still accepts -O2 (boolbr and trimfold
     stay 0, the other 77 are 1), writes the same text and object as the
     full build when no flag is given, still refuses explicit -fopt-boolbr
     and -fopt-trimfold by name (C3900U), and accepts -O2 -fopt-all with the
     same mask.
  3. 95 TU PLAIN PRESET READINGS.  On the 95-unit corpus with no other flags
     (just `-target arm -mcpu Cortex-M4` plus the HAL defines), the pinned
     totals are:

       arm                    insns   code bytes   text chars
       -O0                    67,368      148,076    1,196,765
       -O1                     8,656       22,694      342,401
       -O2                     4,908       12,156      200,167   (S219)
       -O3                     4,908       12,156      200,167   (S219)
       -O2 -fno-opt-all       47,386      106,620      894,165
       -O2 -fno-opt-fold       5,675       14,480      226,431   (S219)
       -O1 -fopt-all           5,103       12,656      209,233   (S219)

     S219 (tidy: local peephole cleanup, 7 units) moves every arm that
     carries the chain flag `-fopt-tidy` (O2, O3, O2nofold, O1all); O0, O1
     and O2noall do not change.  S218 (chainpred: compare-chain predication
     and chain-tail cleanup, stm32f4xx_hal_dma_ex.c only) had moved every
     arm carrying `-fopt-chainpred`; S217 had moved O2/O3/O2nofold/O1all
     by the cmphoist r12 reuse; O0/O1/O2noall stayed at their S213 pins
     throughout.

     Every unit must compile (-S and -c) in every arm.
  4. EQUIVALENCE.  On all 95 units `-O2` equals `-O2` + the 82 explicit
     `-fopt-*` flags (S219: the 79 + inline1 + deadload + reload) and `-O1`
     equals `-O1` + the 38 explicit flags (A 33 + first five folds), sha256
     per unit.
  5. KEY UNITS.  stm32f4xx_hal_dma.c, _dma_ex.c, _rcc.c, _rcc_ex.c and
     stm32f4xx_ll_utils.c build with `-c` at -O1 and -O2.
  6. RUNTIME.  FRAMED (ex_framed(2,3)) returns 16 and BIG_STRUCT (big(t).q[2])
     returns 5 under a -O2 --vector-table image (skipped if no unicorn).

Usage: run_opreset_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H
try:
    import run_exit_tests as E
    import run_inline_tests as I
except Exception:                                        # pragma: no cover
    E = I = None

GROUP_A = [
    'coalesce', 'addr', 'branch', 'cbranch', 'cbz', 'constcache', 'copyprop',
    'deadpush', 'imm', 'live', 'peep', 'prop', 'slotreg', 'strength',
    'vstack', 'vreg', 'cmat', 'pair', 'litpool', 'frame', 'voldmb',
    'constcond', 'boolmat', 'exit', 'bitmask', 'spill', 'ldhoist',
    'stackframe', 'deadins', 'ladderload', 'ladderstage', 'birthdest',
    'basefold',
]

GROUP_B = [
    'bot2', 'chainfold', 'pushpop', 'addrfold', 'remat', 'deadblk',
    'brclean', 'logbranch', 'isel2', 'boolfold', 'split', 'arghint',
    'widepool', 'vregir', '3addr', 'keep', 'coal2', 'immreuse', 'fullir',
    'mem2reg', 'poolreload', 'cmpbase', 'poolshare', 'litnarrow', 'lowtmp',
    'boolbr', 'reg16', 'reg16b', 'cmphoist', 'epimerge', 'latefold',
    'widthfold', 'bytefold', 'chainpred', 'tidy',
]

FOLDS = ['slimfold', 'deepfold', 'dupfold', 'thinfold', 'microfold',
         'guardfold', 'guardarm', 'slimarm', 'tailfold', 'lastfold',
         'trimfold']

FIRST_FIVE_FOLDS = FOLDS[:5]

PASSES = GROUP_A + GROUP_B + FOLDS
assert len(PASSES) == 79 and len(set(PASSES)) == 79

def vec(on):
    s = set(on)
    return tuple(1 if p in s else 0 for p in PASSES)

OFF = vec([])
O1 = vec(GROUP_A + FIRST_FIVE_FOLDS)
ON = vec(PASSES)
A_AND_FOLDS = vec(GROUP_A + FOLDS)
NOFOLD = vec(GROUP_A + GROUP_B)
BOOLBR_ONLY = vec(['boolbr'])
THIN_ONLY = vec(['thinfold'])

# S209 refresh: `.file` carries the base name only (-7,870..-7,960 text bytes
# per preset); the Thumb ADD sp T1 fix and the rename-web fix move O2/O3/O1all
# by +1 instruction (+60/+64 code bytes) and O2nofold by +2 (+200).
# S217 refresh: cmphoist stage-H r12 reuse (dma_ex only) moves O2/O3
# 5,059/12,516/215,208 -> 5,060/12,488/215,168, O2nofold -> 5,725/14,592/
# 227,717 and O1all -> 5,246/12,956/223,554; O0/O1/O2noall unchanged.
# S219 refresh: tidy (local peephole cleanup, 7 units) moves every arm
# that carries `-fopt-tidy`: O2/O3 4,923/12,192/200,519 -> 4,908/12,156/
# 200,167, O2nofold 5,725/14,592/227,717 -> 5,675/14,480/226,431 and O1all
# 5,114/12,672/209,520 -> 5,103/12,656/209,233; O0/O1/O2noall unchanged.
# S221 refresh: tidy R11/R12/R14/R15/R16 moves the same arms
# (O2/O3 4,876/12,060/199,649, O2nofold 5,636/14,344/225,798,
# O1all 5,061/12,524/208,570); O0/O1/O2noall unchanged.
# S222 refresh: tidy R17-R20 moves the same arms: O2/O3
# 4,873/12,048/199,597, O2nofold 5,626/14,312/225,626,
# O1all 5,059/12,516/208,526; O0/O1/O2noall unchanged.
# S224 refresh: tidy R21-R24 moves the same arms: O2/O3
# 4,858/12,004/199,390, O2nofold 5,614/14,288/225,464,
# O1all 5,044/12,476/208,319; O0/O1/O2noall unchanged.
# S226 refresh: tidy R16 extension + R25 moves the same arms: O2/O3
# 4,853/11,984/199,310, O2nofold 5,602/14,228/225,226,
# O1all 5,037/12,456/208,211; O0/O1/O2noall unchanged.
# S227 refresh: tidy R27 moves the same arms: O2/O3 4,848/11,964/199,192,
# O2nofold 5,600/14,220/225,183, O1all 5,032/12,436/208,093; O0/O1/O2noall
# unchanged.
# S228 refresh: tidy R28 (function-local literal pools) moves the same arms:
# O2/O3 4,848/11,952/199,323, O2nofold 5,600/14,208/225,314, O1all
# 5,032/12,424/208,250; O0/O1/O2noall unchanged.
# S229 refresh: tidy R29 (high-register wide literal LDR bridging) moves
# O2/O3 4,847/11,920/199,346, O2nofold 5,601/14,192/225,343, O1all
# 5,031/12,400/208,268; O0/O1/O2noall unchanged.
# S230 refresh: tidy R30a-R38 (11 rules) moves the tidy-carrying arms
# O2/O3 4,462/11,128/177,201, O2nofold 5,516/14,016/221,247, O1all
# 4,930/12,184/203,531; the unconditional assembler extensions (IT header
# recognition for all 15 forms, conditional MOV width narrowing) move
# O0 67,368/144,772/1,196,765, O1 8,655/22,622/342,356 and O2noall
# 47,386/103,600/894,165 as well.
# S231 refresh: tidy R39/R40 (header text shrink; docs/S231.md) moves
# the tidy-carrying arms by -6,387 text bytes: O2/O3 170,814, O2nofold
# 214,860, O1all 197,144; O0/O1/O2noall unchanged.
# S232 refresh: tidy R41/R42 (unreferenced .L label lines, blank lines;
# docs/S232.md) moves them again: O2/O3 153,490, O2nofold 185,363,
# O1all 172,662; O0/O1/O2noall unchanged.
PINS = [
    ('O0', ['-O0'], (67368, 144772, 1196765)),
    ('O1', ['-O1'], (8655, 22622, 342356)),
    # S213: -O2/-O3 carry inline1+deadload+reload; -O2 -fno-opt-fold is
    # 68 chain flags (the 11 folds stay off; S219: the 79 chain minus
    # the 11 folds) + those three.
    ('O2', ['-O2'], (4462, 11128, 153490)),
    ('O3', ['-O3'], (4462, 11128, 153490)),
    ('O2noall', ['-O2', '-fno-opt-all'], (47386, 103600, 894165)),
    ('O2nofold', ['-O2', '-fno-opt-fold'], (5516, 14016, 185363)),
    ('O1all', ['-O1', '-fopt-all'], (4930, 12184, 172662)),
]

KEY_UNITS = {'stm32f4xx_hal_dma.c', 'stm32f4xx_hal_dma_ex.c',
             'stm32f4xx_hal_rcc.c', 'stm32f4xx_hal_rcc_ex.c',
             'stm32f4xx_ll_utils.c'}

FLAG = '-fopt-fold'
NOFLAG = '-fno-opt-fold'
ALLFLAG = '-fopt-all'
NOALL = '-fno-opt-all'

failures, skips = [], []


def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)


def skip(what, why=''):
    print('[skip] %s%s' % (what, ('  (%s)' % why) if why else ''))
    skips.append(what)


def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')


def fold_vec(log):
    vals = dict(re.findall(r'opt_(\w+)=(\d)', log))
    return tuple(int(vals.get(p, -1)) for p in PASSES)


def v_run(arkcc, work, flags, tag):
    src = os.path.join(ROOT, 'examples', 'hello.c')
    out = os.path.join(work, 'v_%s.s' % tag)
    rc, log = run([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4', '-S',
                   '-o', out, src, '-v'] + flags, work)
    return rc, log


def build_asm(arkcc, work, flags, tag, src):
    base = os.path.basename(src)
    out = os.path.join(work, '%s_%s.s' % (tag, base.replace('.', '_')))
    cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + list(H.COMMON) +
           ['-S', '-o', out, src])
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, os.path.dirname(out))
    if rc != 0:
        return base, None, (log.strip().splitlines() or ['asm failed'])[0]
    return base, H.read_text(out), None


def build_obj(arkcc, work, flags, tag, idx, src):
    base = os.path.basename(src)
    d = os.path.join(work, tag, '%02d' % idx)
    os.makedirs(d, exist_ok=True)
    ofile = os.path.join(d, 'out.o')
    cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + list(H.COMMON) +
           ['-c', '-o', ofile, src])
    for inc in H.INC_DIRS:
        cmd += ['-I', inc]
    cmd += list(flags)
    rc, log = run(cmd, d)
    if rc != 0:
        return base, None, (log.strip().splitlines() or ['failed'])[0]
    with open(ofile, 'rb') as fh:
        hdr = fh.read(12)
    if len(hdr) < 12 or hdr[:8] != b'ARKOBJ2\n':
        return base, None, 'bad object header'
    return base, struct.unpack('<I', hdr[8:12])[0], None


def measure(arkcc, work, units, label, flags, workers):
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(
            lambda s: build_asm(arkcc, work, flags, label, s), units))
    txt, errs = {}, []
    for base, t, err in rows:
        if t is None:
            errs.append('%s: %s' % (base, err))
        else:
            txt[base] = t
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows2 = list(ex.map(
            lambda it: build_obj(arkcc, work, flags, label + 'c', it[0],
                                 it[1]), list(enumerate(units))))
    cb = {}
    for base, v, err in rows2:
        if v is None:
            errs.append('c %s: %s' % (base, err))
        else:
            cb[base] = v
    return txt, cb, errs


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_opreset_')
    old_tmp = {}
    for key in ('TMP', 'TEMP', 'TMPDIR'):
        old_tmp[key] = os.environ.get(key)
        os.environ[key] = work
    workers = min(16, (os.cpu_count() or 4))
    try:
        # --- 1. preset matrix ------------------------------------------------
        matrix = [
            ('O0', ['-O0'], OFF),
            ('O1', ['-O1'], O1),
            ('O2', ['-O2'], ON),
            ('O3', ['-O3'], ON),
            ('O2fold', ['-O2', FLAG], ON),
            ('O1fold', ['-O1', FLAG], A_AND_FOLDS),
            ('O1all', ['-O1', ALLFLAG], ON),
            ('O2noall', ['-O2', NOALL], OFF),
            ('O2nofold', ['-O2', NOFLAG], NOFOLD),
            ('O2boolbr', ['-O2', '-fopt-boolbr'], BOOLBR_ONLY),
            ('O2thin', ['-O2', '-fopt-thinfold'], THIN_ONLY),
            ('O2noallboolbr', ['-O2', NOALL, '-fopt-boolbr'], BOOLBR_ONLY),
        ]
        for tag, flags, want in matrix:
            rc, log = v_run(arkcc, work, flags, tag)
            got = fold_vec(log)
            check(rc == 0 and got == want,
                  '-v %s expands to %s' % (' '.join(flags), ''.join(
                      str(x) for x in want)),
                  'rc=%d got=%s' % (rc, ''.join(str(x) for x in got)))

        # --- 2. cropped build -------------------------------------------------
        crop_fields = ('boolbr', 'trimfold')
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_BOOLBR=0',
                   '-DARKCC_FEATURE_OPT_TRIMFOLD=0'], 'arkcc_noboolbr_trim')
        if not cropped:
            skip('a build without boolbr/trimfold keeps the preset clamped', err)
        else:
            want_crop = vec([p for p in PASSES if p not in crop_fields])
            rc, log = v_run(cropped, work, ['-O2'], 'crop_o2')
            check(rc == 0 and fold_vec(log) == want_crop,
                  'cropped build -O2 succeeds with boolbr=0, trimfold=0, '
                  'the other 77=1',
                  'rc=%d got=%s' % (rc, fold_vec(log)))
            for bad_name in crop_fields:
                rc, log = v_run(cropped, work, ['-fopt-' + bad_name],
                                'crop_' + bad_name)
                check(rc != 0 and 'C3900U' in log and bad_name in log,
                      'cropped build still refuses explicit -fopt-%s' % bad_name,
                      (log.strip().splitlines() or [''])[0][:90])
            rc, log = v_run(cropped, work, ['-O2', ALLFLAG], 'crop_all')
            check(rc == 0 and fold_vec(log) == want_crop,
                  'cropped build -O2 -fopt-all succeeds, same mask',
                  'rc=%d got=%s' % (rc, fold_vec(log)))
            src = os.path.join(ROOT, 'examples', 'hello.c')
            for mode in ('-S', '-c'):
                ext = '.s' if mode == '-S' else '.o'
                here = os.path.join(work, 'cq' + ext)
                there = os.path.join(work, 'fq' + ext)
                rc1, _ = run([cropped, '-target', 'arm', mode, '-o', here,
                              src], work)
                rc2, _ = run([arkcc, '-target', 'arm', mode, '-o', there,
                              src], work)
                same = (rc1 == 0 and rc2 == 0 and os.path.exists(here) and
                        os.path.exists(there) and
                        open(here, 'rb').read() == open(there, 'rb').read())
                check(same, 'cropped build writes the same %s as the full '
                      'build when no flag is given' % mode[1:])

        # --- 3. 95 TU plain preset readings ----------------------------------
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus has 95 units', str(len(units)))
        # Reused by the runtime/key-unit checks below.
        for label, flags, want in PINS:
            txt, cb, errs = measure(arkcc, work, units, label, flags, workers)
            if errs:
                check(False, '95 TU plain preset %s compiles every unit'
                      % label, '; '.join(errs[:3]))
                continue
            got = (sum(H.insn_count(t) for t in txt.values()), sum(cb.values()),
                   sum(len(t) for t in txt.values()))
            check(got == want,
                  '95 TU plain preset %s totals match the frozen pin' % label,
                  'insns=%d code=%d text=%d want=%s' % (
                      got[0], got[1], got[2], want))

        # --- 4. equivalence at -O2 and -O1 ------------------------------------
        f79 = ['-fopt-' + p for p in PASSES]
        # S219: the -O2 preset is the 79-flag chain plus the three S213
        # passes; -O1 stays at 38 flags.
        f82 = f79 + ['-fopt-inline1', '-fopt-deadload', '-fopt-reload']
        f38 = ['-fopt-' + p for p in (GROUP_A + FIRST_FIVE_FOLDS)]

        def one_eq(idx, src, lhs, rhs):
            out = []
            for tag, flags in (('a', lhs), ('b', rhs)):
                d = os.path.join(work, 'eq', tag, '%02d' % idx)
                os.makedirs(d, exist_ok=True)
                s = os.path.join(d, os.path.basename(src) + '.s')
                cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] +
                       list(H.COMMON) + ['-S', '-o', s, src])
                for inc in H.INC_DIRS:
                    cmd += ['-I', inc]
                cmd += list(flags)
                rc, log = run(cmd, d)
                if rc != 0:
                    return (os.path.basename(src), 'ERR', '')
                with open(s, 'rb') as fh:
                    out.append(hashlib.sha256(fh.read()).hexdigest())
            return (os.path.basename(src), out[0], out[1])

        for label, lhs, rhs in (('O2 vs O2+82', ['-O2'], ['-O2'] + f82),
                                ('O1 vs O1+38', ['-O1'], ['-O1'] + f38)):
            with ThreadPoolExecutor(max_workers=workers) as ex:
                rows = list(ex.map(
                    lambda it: one_eq(it[0], it[1], lhs, rhs),
                    list(enumerate(units))))
            bad = [r for r in rows if r[1] != r[2]]
            check(not bad and len(rows) == 95,
                  '-O2 equals -O2 + 82 explicit flags (sha256)' if label.startswith('O2')
                  else '-O1 equals -O1 + 38 explicit flags (sha256)',
                  'diff=%d' % len(bad))

        # --- 5. key units build with -c at -O1 and -O2 ------------------------
        for src in units:
            if os.path.basename(src) not in KEY_UNITS:
                continue
            for lvl in ('-O1', '-O2'):
                d = os.path.join(work, 'key', lvl, os.path.basename(src))
                os.makedirs(d, exist_ok=True)
                out = os.path.join(d, 'out.o')
                cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] +
                       list(H.COMMON) + ['-c', '-o', out, src])
                for inc in H.INC_DIRS:
                    cmd += ['-I', inc]
                cmd += [lvl]
                rc, log = run(cmd, d)
                check(rc == 0, '%s -c %s succeeds' % (
                    os.path.basename(src), lvl),
                    (log.strip().splitlines() or ['ok'])[0][:90])

        # --- 6. runtime semantics ---------------------------------------------
        if E is None or I is None:
            skip('runtime semantics', 'helpers not importable')
        elif not E.HAVE_UNICORN:
            skip('runtime semantics', 'python package unicorn missing')
        else:
            for name, body, want in (('framed', E.FRAMED, 16),
                                     ('bigstruct', I.BIG_STRUCT, 5)):
                src = os.path.join(work, name + '.c')
                with open(src, 'w', newline='\n', encoding='utf-8') as fh:
                    fh.write(E.STARTUP + body)
                out = os.path.join(work, name + '.bin')
                rc, log = run([arkcc, '-target', 'arm', '-mcpu',
                               'Cortex-M4', '--vector-table', '-O2', '-o',
                               out, src], work)
                if rc != 0:
                    check(False, '%s builds at -O2' % name,
                          (log.strip().splitlines() or [''])[0][:120])
                    continue
                with open(out, 'rb') as fh:
                    blob = fh.read()
                st, val, _ = E.run_image(blob)
                check(st == 'returned' and val == want,
                      '%s returns %d at -O2 --vector-table' % (name, want),
                      '%s=%s' % (st, val))
    finally:
        for key, val in old_tmp.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        shutil.rmtree(work, ignore_errors=True)

    print()
    if failures:
        print('FAILED %d check(s)' % len(failures))
        return 1
    print('all checks passed%s' % (' (%d skipped)' % len(skips)
                                   if skips else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
