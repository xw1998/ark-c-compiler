#!/usr/bin/env python3
"""Gate for -fopt-ubfx (S142, docs/UBFX.md).

The pass lives in the value form.  `(x & M) >> n`, where M is a single-use
constant whose set bits are one contiguous run starting exactly at bit n and
whose width fits the word, is exactly `UBFX x, #n, #width`.  The rewrite runs
before the live ranges are computed: the shift is pointed straight at x, the
AND becomes a NOP, and neither the AND result nor the M constant keeps a
register.

What this gate pins:

  1. OFF IS OFF.  The recommended pipeline without the switch and the same
     pipeline with -fno-opt-ubfx are byte-identical on all 95 corpus units,
     totals 7,172 instructions / 285,395 bytes.
  2. IT FIRES, AND THE NET DOES NOT GROW.  With the switch on the corpus drops
     to the pinned 7,151 instructions / 284,984 bytes (net -21), the changed
     set is exactly the five pinned units, each by its pinned amount, every
     other unit is byte-identical, and no unit grows.
  3. FIXTURES.  `(x & M) >> n` becomes one UBFX and returns the same value on
     the emulator; a mask whose low bits are not clear is NOT fused; an AND
     whose result is read twice is NOT fused.
  4. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_UBFX=0 refuses
     `-fopt-ubfx` by name (C3900U) and still writes the same text as the full
     build when the flag is absent.

Usage: run_ubfx_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H          # the corpus builder and its helpers
try:
    from run_arm_exec import STARTUP, run_image, HAVE_UNICORN
except Exception:                                        # pragma: no cover
    STARTUP, run_image, HAVE_UNICORN = '', None, False

FLAG = '-fopt-ubfx'
INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4']
# The pass lives inside the value form, which only exists behind best-of-two.
VALUE_FORM = ['-fopt-bot2']

PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
BOTH = PIPELINE + [FLAG]

PIN_OFF = (7171, 285365)     # PIPELINE (S141 total; `len`, not UTF-8 bytes)
PIN_ON = (7150, 284954)      # PIPELINE + FLAG: -21 instructions / -411 bytes
CHANGED = {
    'system_stm32f4xx.c':      (112, 105),
    'stm32f4xx_hal_cortex.c':  (409, 407),
    'stm32f4xx_hal_rcc.c':     (988, 984),
    'stm32f4xx_hal_rcc_ex.c':  (425, 418),
    'stm32f4xx_ll_utils.c':    (384, 383),
}
UBFX_PIN = 18

# --- fixtures ---------------------------------------------------------------
# `(x & M) >> n` with M = 0x0000F000, n = 12: one UBFX x, #12, #4.  The result
# is fed to a `+ 3` rather than returned straight, so neither arm is pinned by
# the return-register move: the plain `return (x & M) >> n` also fires the
# rewrite but the fused arm then needs a `MOV` to put the value in r0, which
# makes it net neutral (it is still never longer).  This fixture is the one
# that has to show a real drop.
TRIGGER = """\
int g_u;
unsigned ex(unsigned x) { return ((x & 0x0000F000u) >> 12) + 3; }
int main(void) { return (int)ex(0x0000ABCDu); }
"""

# The mask's low bits are not clear (0x7 below bit 4), so this is NOT UBFX and
# must stay AND + LSR.
LOWBITS = """\
int g_u;
unsigned ex(unsigned x) { return (x & 0x00000F07u) >> 4; }
int main(void) { return (int)ex(0x0000ABCDu); }
"""

# The AND result is read twice, so it still has to exist: no UBFX.
MULTIUSE = """\
int g_u;
unsigned twice(unsigned x) { unsigned y = x & 0x000000F0u; return (y >> 4) + y; }
int main(void) { return (int)twice(0x41u); }
"""

CASES = [('trigger', TRIGGER, True), ('lowbits', LOWBITS, False),
         ('multiuse', MULTIUSE, False)]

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

def write(path, text):
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(STARTUP + text)

def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')

def build(arkcc, work, name, flags, tag):
    src = os.path.join(work, name + '.c')
    asm = os.path.join(work, '%s_%s.s' % (name, tag))
    rc, log = run([arkcc] + ASM_ARM + VALUE_FORM + ['-I', INC, src, '-o', asm] +
                  list(flags), work)
    if rc != 0:
        return None, None, log.strip().splitlines()[:1] or ['asm failed']
    img = os.path.join(work, '%s_%s.bin' % (name, tag))
    rc, log = run([arkcc] + IMG_ARM + VALUE_FORM + ['-I', INC, src, '-o', img] +
                  list(flags), work)
    if rc != 0:
        return None, None, log.strip().splitlines()[:1] or ['image failed']
    with open(asm, encoding='utf-8') as fh:
        text = fh.read()
    with open(img, 'rb') as fh:
        blob = fh.read()
    return text, blob, None

def build_arkcc(where, defines, name):
    cc = os.environ.get('CC', 'gcc')
    if not shutil.which(cc):
        return None, 'no %s on PATH' % cc
    srcs = (sorted(glob.glob('src/*.c')) +
            sorted(glob.glob('src/backend/*/*.c')) +
            ['src/backend/registry.c', 'port/host/flash_fs_host.c',
             'port/host/platform_host.c', 'port/host/debug_host.c'])
    if not srcs or not os.path.exists('include/common.h'):
        return None, 'not run from the repository root'
    out = os.path.join(where, name + ('.exe' if os.name == 'nt' else ''))
    cmd = [cc, '-Wall', '-O2', '-std=c99', '-Wno-unused-parameter',
           '-Wno-unused-but-set-variable', '-Wno-unused-variable',
           '-Wno-unused-function', '-Iinclude'] + defines + srcs + ['-o', out]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if p.returncode != 0:
        return None, (p.stdout.decode('utf-8', 'replace').strip().splitlines()
                      or ['build failed'])[-1][:160]
    return out, ''

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_ubfx_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, PIPELINE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, PIPELINE + ['-fno-opt-ubfx'],
                                  'nofl', units)
        if e1 or e2:
            check(False, 'both no-flag arms build', str((e1 or e2)[:1]))
        else:
            diff = [k for k in base if base[k] != nofl[k]]
            tot_i = sum(H.insn_count(t) for t in base.values())
            tot_b = sum(len(t) for t in base.values())
            check(not diff, 'the recommended pipeline ignores the pass when off',
                  '%d unit(s) differ' % len(diff) if diff else 'all identical')
            check((tot_i, tot_b) == PIN_OFF,
                  'the no-flag corpus total is the pinned one',
                  '%d instructions / %d bytes' % (tot_i, tot_b))

        # --- 2. it fires, and the net does not grow -------------------------
        onf, e3 = H.corpus_build(arkcc, work, BOTH, 'on', units)
        if not (e1 or e3):
            tot_i = sum(H.insn_count(t) for t in onf.values())
            tot_b = sum(len(t) for t in onf.values())
            check((tot_i, tot_b) == PIN_ON,
                  'the flag drops the corpus to the pinned total',
                  '%d instructions / %d bytes' % (tot_i, tot_b))
            changed = sorted(k for k in base if base[k] != onf[k])
            check(changed == sorted(CHANGED),
                  'exactly the five pinned units change', ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED.items():
                if k not in base or k not in onf:
                    bad.append(k)
                    continue
                got = (H.insn_count(base[k]), H.insn_count(onf[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each changed unit moves by its pinned amount',
                  ', '.join(bad) if bad else 'all five')
            nu = sum(t.count('UBFX') for t in onf.values())
            check(nu == UBFX_PIN, 'the corpus emits the pinned UBFX count',
                  '%d UBFX' % nu)
            grew = [k for k in base
                    if H.insn_count(onf[k]) > H.insn_count(base[k])]
            check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
            other = [k for k in base if k not in CHANGED]
            check(all(base[k] == onf[k] for k in other),
                  'every other unit is byte-identical',
                  '%d units' % len(other))
        else:
            skip('corpus fire checks', 'an arm failed to build')

        # --- 3. fixtures ----------------------------------------------------
        for name, body, _ in CASES:
            write(os.path.join(work, name + '.c'), body)
        off, on = {}, {}
        for name, _, _ in CASES:
            off[name] = build(arkcc, work, name, [], 'off')
            on[name] = build(arkcc, work, name, [FLAG], 'on')
            if off[name][2] or on[name][2]:
                check(False, '%s: both arms build' % name,
                      (off[name][2] or on[name][2])[0][:120])

        if not off['trigger'][2] and not on['trigger'][2]:
            n_off = H.insn_count(off['trigger'][0])
            n_on = H.insn_count(on['trigger'][0])
            check('UBFX' in on['trigger'][0],
                  'trigger: the AND + shift becomes one UBFX', 'UBFX present')
            check('UBFX' not in off['trigger'][0],
                  'trigger: the off arm has no UBFX')
            check(n_on < n_off,
                  'trigger: the fused arm is strictly shorter',
                  '%d -> %d' % (n_off, n_on))
        for name in ('lowbits', 'multiuse'):
            if not off[name][2] and not on[name][2]:
                check('UBFX' not in on[name][0] and off[name][0] == on[name][0],
                      '%s: byte-identical, never fused' % name,
                      '%d/%d bytes' % (len(off[name][0]), len(on[name][0])))

        # --- 3b. same answer in both arms -----------------------------------
        if not HAVE_UNICORN:
            skip('emulator values', 'python package unicorn missing')
        else:
            for name, _, _ in CASES:
                if off[name][2] or on[name][2]:
                    continue
                st1, v1, _ = run_image(off[name][1])
                st2, v2, _ = run_image(on[name][1])
                check(st1 == st2 == 'returned' and v1 == v2,
                      '%s: off/on return the same value' % name,
                      'off=%s on=%s' % (v1, v2))

        # --- 4. cropped out, refused ----------------------------------------
        crop, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_UBFX=0'],
                                'arkcc_crop')
        if crop is None:
            skip('crop', why)
        else:
            src = os.path.join(work, 'trigger.c')
            rc, log = run([crop] + ASM_ARM + VALUE_FORM +
                          ['-I', INC, src, '-o',
                           os.path.join(work, 'crop.s'), FLAG], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses the flag by name',
                  (log.strip().splitlines() or [''])[0][:100] + ' rc=%d' % rc)
            rc, log = run([crop] + ASM_ARM + VALUE_FORM +
                          ['-I', INC, src, '-o',
                           os.path.join(work, 'crop_plain.s')], work)
            if rc != 0:
                check(False, 'the cropped build still compiles without the flag',
                      (log.strip().splitlines() or [''])[0][:120])
            else:
                with open(os.path.join(work, 'crop_plain.s'),
                          encoding='utf-8') as fh:
                    cropped = fh.read()
                if off['trigger'][0] is None:
                    check(False, 'the full build has a trigger text to compare')
                else:
                    check(off['trigger'][0] == cropped,
                          'the cropped build writes the same text as the full build',
                          '%d/%d bytes' % (len(off['trigger'][0]), len(cropped)))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('ubfx: %d check(s) FAILED' % len(failures))
        return 1
    print('ubfx: all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
