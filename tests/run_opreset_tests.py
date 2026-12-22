#!/usr/bin/env python3
"""Gate for the S203 `-O` fold presets (docs/S203OPRESET.md).

S192-S202 delivered 11 TU-level fold passes (`-fopt-slimfold` ...
`-fopt-trimfold`), each opt-in and off by default.  S203 folds them into
the `-O` levels so that a plain `-O1`/`-O2` carries a useful subset without
spelling out 40+ explicit flags:

  -O0   all 11 off
  -O1   slimfold deepfold dupfold thinfold microfold (the first five)
  -O2   all 11 on        (-O3 is clamped to -O2, so the same)
  -O3   all 11 on

An explicit per-pass `-fopt-*` / `-fno-opt-*` anywhere on the command line
puts the driver in manual mode: `-O` then does NOT expand the preset.  The
master switch `-fopt-fold` / `-fno-opt-fold` is position-sensitive, always
honoured, and does not enter manual mode.  Every preset bit is ANDed with
its compile-time `ARKCC_FEATURE_OPT_<PASS>` macro.

What this gate pins (the frozen S203 admission numbers):

  1. PRESET MATRIX.  `-v` reports the exact 11-bit vector for -O0/-O1/-O2/-O3,
     -O2 -fno-opt-fold, -O1 -fopt-fold, -O2 -fopt-fold and the manual-mode
     probe -O2 -fopt-thinfold.
  2. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_TRIMFOLD=0 still
     accepts -O2 (trimfold stays 0, the other ten are 1), writes the same
     text and object as the full build when no flag is given, still refuses
     an explicit -fopt-trimfold by name (C3900U), and accepts -O2 -fopt-fold
     with trimfold=0.
  3. 95 TU PLAIN PRESET READINGS.  On the 95-unit corpus with no S16 flags
     (just `-target arm -mcpu Cortex-M4` plus the HAL defines), the pinned
     totals are:

       arm                insns   code bytes   text chars
       -O0                67,368      148,076    1,204,815
       -O1                26,123       61,532      618,984
       -O2                25,940       61,404      613,782
       -O3                25,940       61,404      613,782
       -O2 -fno-opt-fold  47,386      106,620      902,215
       -O1 -fopt-fold     25,845       61,260      613,821

     Every unit must compile (-S and -c) in every arm.
  4. EQUIVALENCE.  On all 95 units `-O2` and `-O2` + the 11 explicit `-fopt-*`
     flags produce sha256-identical `-S` output without hidden `-fopt-*`
     flags on the command line (the preset vector is exactly the manual one).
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

PASSES = ['slimfold', 'deepfold', 'dupfold', 'thinfold', 'microfold',
          'guardfold', 'guardarm', 'slimarm', 'tailfold', 'lastfold',
          'trimfold']

OFF = (0,) * 11
O1 = (1,) * 5 + (0,) * 6
ON = (1,) * 11
THIN_ONLY = tuple(1 if p == 'thinfold' else 0 for p in PASSES)

PINS = [
    ('O0', ['-O0'], (67368, 148076, 1204815)),
    ('O1', ['-O1'], (26123, 61532, 618984)),
    ('O2', ['-O2'], (25940, 61404, 613782)),
    ('O3', ['-O3'], (25940, 61404, 613782)),
    ('O2nofold', ['-O2', '-fno-opt-fold'], (47386, 106620, 902215)),
    ('O1fold', ['-O1', '-fopt-fold'], (25845, 61260, 613821)),
]

KEY_UNITS = {'stm32f4xx_hal_dma.c', 'stm32f4xx_hal_dma_ex.c',
             'stm32f4xx_hal_rcc.c', 'stm32f4xx_hal_rcc_ex.c',
             'stm32f4xx_ll_utils.c'}

FLAG = '-fopt-fold'
NOFLAG = '-fno-opt-fold'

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
            ('O2nofold', ['-O2', NOFLAG], OFF),
            ('O1fold', ['-O1', FLAG], ON),
            ('O2fold', ['-O2', FLAG], ON),
            ('O2thin', ['-O2', '-fopt-thinfold'], THIN_ONLY),
        ]
        for tag, flags, want in matrix:
            rc, log = v_run(arkcc, work, flags, tag)
            got = fold_vec(log)
            check(rc == 0 and got == want,
                  '-v %s expands to %s' % (' '.join(flags), ''.join(
                      str(x) for x in want)),
                  'rc=%d got=%s' % (rc, ''.join(str(x) for x in got)))

        # --- 2. cropped build -------------------------------------------------
        fields = 'trimfold'
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_TRIMFOLD=0'], 'arkcc_notrim')
        if not cropped:
            skip('a build without trimfold keeps the preset clamped', err)
        else:
            want_crop = tuple(0 if p == fields else 1 for p in PASSES)
            rc, log = v_run(cropped, work, ['-O2'], 'crop_o2')
            check(rc == 0 and fold_vec(log) == want_crop,
                  'cropped build -O2 succeeds with trimfold=0, other ten=1',
                  'rc=%d got=%s' % (rc, fold_vec(log)))
            rc, log = v_run(cropped, work, ['-fopt-trimfold'], 'crop_trim')
            check(rc != 0 and 'C3900U' in log and 'trimfold' in log,
                  'cropped build still refuses explicit -fopt-trimfold',
                  (log.strip().splitlines() or [''])[0][:90])
            rc, log = v_run(cropped, work, ['-O2', FLAG], 'crop_all')
            check(rc == 0 and fold_vec(log) == want_crop,
                  'cropped build -O2 -fopt-fold succeeds, trimfold=0',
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

        # --- 4. equivalence at -O2 --------------------------------------------
        f11 = ['-fopt-' + p for p in PASSES]

        def one_eq(idx, src):
            out = []
            for tag, flags in (('a', ['-O2']), ('b', ['-O2'] + f11)):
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

        with ThreadPoolExecutor(max_workers=workers) as ex:
            rows = list(ex.map(lambda it: one_eq(it[0], it[1]),
                               list(enumerate(units))))
        bad = [r for r in rows if r[1] != r[2]]
        check(not bad and len(rows) == 95,
              '-O2 equals -O2 + 11 explicit folds on all 95 units (sha256)',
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
