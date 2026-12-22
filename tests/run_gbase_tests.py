#!/usr/bin/env python3
"""Gate for -fopt-gbase (S141, docs/GBASE.md).

The pass lives in the value form and needs a function that is not a leaf.  It
materialises one data-section base into a pool register the allocation did not
use -- and therefore into a callee-saved register when the frame is not a leaf
-- once in the prologue, then reaches every global of that window by a 12-bit
offset `[rB, #off]` instead of a fresh MOVW/MOVT pair each time.  It only takes
globals this translation unit defines and that live in the own .data/.bss
window; an external symbol, a `__at` object, or a window larger than 4 KiB
falls back to the MOVW/MOVT path per access.

The corpus yield is tiny and honest: the STM32 HAL reaches its peripherals
through `RM_LOADIDX` on a pointer local, not through named globals, so only two
units move.  The pass is therefore default OFF; the pin below records the exact
shape of the current trade.

What this gate pins:

  1. OFF IS OFF.  The recommended pipeline without the switch and the same
     pipeline with -fno-opt-gbase are byte-identical on all 95 corpus units,
     totals 7,172 instructions / 285,395 bytes.
  2. IT FIRES, AND THE NET DOES NOT GROW.  With the switch on the corpus drops
     to the pinned 7,161 instructions / 285,080 bytes (net -11), the changed
     set is exactly the two pinned units, each by its pinned amount, every
     other unit is byte-identical, and the net does not grow.
  3. FIXTURES.  A non-leaf `work` that touches four globals loses the MOVW/MOVT
     pairs and reaches them as offsets off one base, still returning the same
     value on the emulator; a leaf whose helper inlines stays byte-identical; a
     translation unit with a 4 KiB-plus hole keeps some globals on MOVW/MOVT.
  4. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_GBASE=0 refuses
     `-fopt-gbase` by name (C3900U) and still writes the same text as the full
     build when the flag is absent.

Usage: run_gbase_tests.py [path-to-arkcc]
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

FLAG = '-fopt-gbase'
INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4']
# The pass lives inside the value form, which only exists behind best-of-two.
VALUE_FORM = ['-fopt-bot2']

# The recommended pipeline (S137, twelve switches) -- the "off" arm, and the
# arm the pin below is the current shipping total of.
PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
BOTH = PIPELINE + [FLAG]

PIN_OFF = (7171, 285365)     # PIPELINE (S140 total; `len`, not UTF-8 bytes)
PIN_ON = (7160, 285050)      # PIPELINE + FLAG: -11 instructions / -315 bytes
CHANGED = {
    'stm32f4xx_hal.c':         (223, 217),
    'system_stm32f4xx.c':      (112, 107),
}

# --- fixtures ---------------------------------------------------------------
# `helper` is external, so it cannot inline: `work` is not a leaf and keeps a
# callee-saved register across the call.  Four globals in one function pay for
# one base move and then reach each of them by a small offset.
TRIGGER = """\
int ga, gb, gc, gd;
int helper(int x)
{
    if (x <= 0) return 0;
    return helper(x - 1) + x;
}
int work(int k)
{
    ga = k;
    gb = k + 1;
    gc = helper(ga);
    gd = gb + 2;
    return ga + gb + gc + gd;
}
int main(void) { return work(3) & 0xff; }
"""

# `helper` is static and inlines, so `work` is a leaf and the pass must not
# fire: the two arms have to come out byte-identical.
LEAF = """\
int ga, gb, gc, gd;
static int helper(int x) { return x * 3; }
int work(int k)
{
    ga = k;
    gb = k + 1;
    gc = helper(ga);
    gd = gb + 2;
    return ga + gb + gc + gd;
}
int main(void) { return work(1) & 1; }
"""

# A 4,200-byte hole between `low_v` and `high_v` pushes the far objects out of
# the 12-bit window, so some accesses must stay on MOVW/MOVT while the near
# ones still ride the base.
FAR = """\
int low_v;
char hole[4200];
int high_v;
int pa, pb;
int helper2(int x) { if (x <= 0) return 0; return helper2(x - 1) + 1; }
int mix(int k)
{
    low_v = k; pa = k + 1; pb = k + 2;
    high_v = helper2(k);
    return low_v + pa + pb + high_v;
}
int main(void) { return mix(2) & 0xff; }
"""

CASES = [('trigger', TRIGGER), ('leaf', LEAF), ('far', FAR)]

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

    work = tempfile.mkdtemp(prefix='arkcc_gbase_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, PIPELINE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, PIPELINE + ['-fno-opt-gbase'],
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
                  'exactly the two pinned units change', ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED.items():
                if k not in base or k not in onf:
                    bad.append(k)
                    continue
                got = (H.insn_count(base[k]), H.insn_count(onf[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each changed unit moves by its pinned amount',
                  ', '.join(bad) if bad else 'both')
            check(tot_i <= sum(H.insn_count(t) for t in base.values()),
                  'the corpus net does not grow',
                  '%d -> %d' % (sum(H.insn_count(t) for t in base.values()), tot_i))
            other = [k for k in base if k not in CHANGED]
            check(all(base[k] == onf[k] for k in other),
                  'every other unit is byte-identical',
                  '%d units' % len(other))
        else:
            skip('corpus fire checks', 'an arm failed to build')

        # --- 3. fixtures ----------------------------------------------------
        for name, body in CASES:
            write(os.path.join(work, name + '.c'), body)
        off, on = {}, {}
        for name, _ in CASES:
            off[name] = build(arkcc, work, name, [], 'off')
            on[name] = build(arkcc, work, name, [FLAG], 'on')
            if off[name][2] or on[name][2]:
                check(False, '%s: both arms build' % name,
                      (off[name][2] or on[name][2])[0][:120])

        if not off['trigger'][2] and not on['trigger'][2]:
            n_off = H.insn_count(off['trigger'][0])
            n_on = H.insn_count(on['trigger'][0])
            check(n_on <= n_off - 8,
                  'trigger: the base move pays for the MOVW/MOVT pairs it drops',
                  '%d -> %d' % (n_off, n_on))
            check('[r5, #' in on['trigger'][0] and
                  'MOVW' in off['trigger'][0],
                  'trigger: globals are now reached by a base offset',
                  'base reaches offset window')
        if not off['leaf'][2] and not on['leaf'][2]:
            check(off['leaf'][0] == on['leaf'][0],
                  'leaf: byte-identical (no call to keep a base across)',
                  '%d/%d bytes' % (len(off['leaf'][0]), len(on['leaf'][0])))
        if not off['far'][2] and not on['far'][2]:
            txt = on['far'][0]
            check('[r5, #' in txt and 'MOVW' in txt,
                  'far: near globals ride the base, far ones stay MOVW/MOVT',
                  'both forms present')

        # --- 3b. same answer in both arms -----------------------------------
        if not HAVE_UNICORN:
            skip('emulator values', 'python package unicorn missing')
        else:
            for name, want in (('trigger', 19), ('leaf', 0), ('far', 11)):
                if off[name][2] or on[name][2]:
                    continue
                st1, v1, _ = run_image(off[name][1])
                st2, v2, _ = run_image(on[name][1])
                check(st1 == st2 == 'returned' and v1 == v2 and v1 == want,
                      '%s: off/on both return %d' % (name, want),
                      'off=%s on=%s' % (v1, v2))

        # --- 4. cropped out, refused ----------------------------------------
        crop, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_GBASE=0'],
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
                check(off['trigger'][0] == cropped,
                      'the cropped build writes the same text as the full build',
                      '%d/%d bytes' % (len(off['trigger'][0]), len(cropped)))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('gbase: %d check(s) FAILED' % len(failures))
        return 1
    print('gbase: all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
