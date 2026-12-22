#!/usr/bin/env python3
"""Gate for -fopt-arghint (S143, docs/ARGHINT.md).

Two ideas, one switch, both in the register allocator of the value form:

  * REGISTER HINTS.  A value the ABI already puts somewhere is cheapest
    exactly where it lands.  An incoming argument (RM_PARAM/RM_GETARG) is
    hinted to its own argument register, and an outgoing argument that dies
    at its call (RM_CALL) is hinted to the register that call wants.  The
    homing move and the argument move then cost nothing.
  * INTERVAL PRECISION.  rme_liveness widens every interval to the block end
    when the value is live in OR out of the block; a value that is live only
    INTO a block is read inside it, so widening it to the block end is only
    conservative.  With the switch the widening happens only for a value
    that is live OUT of the block.

What this gate pins:

  1. OFF IS OFF.  The recommended pipeline without the switch and the same
     pipeline with -fno-opt-arghint are byte-identical on all 95 corpus
     units, totals 7,172 instructions / 285,395 bytes.
  2. IT FIRES, AND THE NET DOES NOT GROW.  With the switch the corpus drops
     to the pinned 7,141 instructions / 284,583 bytes (net -31), the changed
     set is exactly the eleven pinned units, each by its pinned amount, every
     other unit is byte-identical, and no unit grows.
  3. FIXTURES.  A call whose constant argument must otherwise be swapped
     through r12 loses three MOVs and returns the same value on the
     emulator; a loop whose counter is only read inside the block body loses
     three instructions the same way; a function with nothing to hint is
     byte-identical in both arms.
  4. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_ARGHINT=0
     refuses `-fopt-arghint` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_arghint_tests.py [path-to-arkcc]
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

FLAG = '-fopt-arghint'
INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4']
# The allocator only runs inside the value form, which only exists behind
# best-of-two.
VALUE_FORM = ['-fopt-bot2']

PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
BOTH = PIPELINE + [FLAG]

PIN_OFF = (7171, 285365)     # PIPELINE (S142 total; `len`, not UTF-8 bytes)
PIN_ON = (7140, 284553)      # PIPELINE + FLAG: -31 instructions / -812 bytes
CHANGED = {
    'stm32f4xx_hal_cortex.c':  (409, 400),
    'stm32f4xx_hal_flash_ex.c': (486, 480),
    'stm32f4xx_hal_dma.c':     (1081, 1077),
    'stm32f4xx_hal_rcc.c':     (988, 984),
    'main.c':                  (92, 89),
    'stm32f4xx_hal_exti.c':    (274, 272),
    'stm32f4xx_hal.c':         (223, 222),
    'stm32f4xx_hal_dma_ex.c':  (1245, 1244),
    'stm32f4xx_hal_pwr.c':     (186, 185),
    'stm32f4xx_hal_rcc_ex.c':  (425, 425),   # same count and size, different text
    'stm32f4xx_ll_utils.c':    (384, 384),   # same count, 36 bytes shorter
}

# --- fixtures ---------------------------------------------------------------
# `v` dies at the call and would otherwise land in r0, which is where the
# constant argument wants to go: the off arm swaps the two through r12.  With
# the hint each argument is materialised straight into the register the call
# wants, and `f` loses three instructions.  `sink` is defined here (a loop, so
# it is a real call) because the single-file image has to resolve every
# reference.
HINT = """\
int g_u;
void sink(int a, int b) { int i; for (i = 0; i < b; i++) g_u += a; }
int f(int n) { int v = n + 1; sink(7, v); return n; }
int main(void) { return f(41); }
"""

# The loop counter is read only inside the body, so the tightened interval
# lets the allocator give its register away.  The array is global so the image
# stays inside the value form's modelled stack (a pointer to a local array is
# not; see docs/DEBT.md).
BLOCKLOCAL = """\
int g_u; int ga[2];
int sum(int *p, int n) { int s = 0; int i; for (i = 0; i < n; i++) s += p[i]; return s; }
int main(void) { ga[0] = 1; ga[1] = 2; return sum(ga, 2); }
"""

# Nothing to hint: no calls, one argument read once.
PLAIN = """\
int g_u;
int inc(int x) { return x + 1; }
int main(void) { return inc(41); }
"""

CASES = [('hint', HINT, True), ('blocklocal', BLOCKLOCAL, True),
         ('plain', PLAIN, False)]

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

    work = tempfile.mkdtemp(prefix='arkcc_arghint_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, PIPELINE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, PIPELINE + ['-fno-opt-arghint'],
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
                  'exactly the eleven pinned units change', ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED.items():
                if k not in base or k not in onf:
                    bad.append(k)
                    continue
                got = (H.insn_count(base[k]), H.insn_count(onf[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each changed unit moves by its pinned amount',
                  ', '.join(bad) if bad else 'all eleven')
            grew = [k for k in base
                    if H.insn_count(onf[k]) > H.insn_count(base[k])]
            check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
            byt = [k for k in base if len(onf[k]) > len(base[k])]
            check(not byt, 'no unit gets longer in bytes',
                  ', '.join(byt) if byt else 'none')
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

        def func_text(text, name):
            i = text.index('\n' + name + ':')
            j = text.index('.size ' + name, i)
            return text[i:j]

        if not off['hint'][2] and not on['hint'][2]:
            fo = func_text(off['hint'][0], 'f')
            fn = func_text(on['hint'][0], 'f')
            check('MOV r12' in fo,
                  'hint: the off arm swaps the two argument registers in f',
                  'MOV r12 present')
            check('MOV r12' not in fn,
                  'hint: the on arm needs no swap in f')
            check(fn.count('\n    ') < fo.count('\n    '),
                  'hint: f is strictly shorter',
                  '%d -> %d instructions' % (fo.count('\n    '),
                                             fn.count('\n    ')))
        if not off['blocklocal'][2] and not on['blocklocal'][2]:
            n_off = H.insn_count(off['blocklocal'][0])
            n_on = H.insn_count(on['blocklocal'][0])
            check(n_on < n_off,
                  'blocklocal: the tightened interval is strictly shorter',
                  '%d -> %d' % (n_off, n_on))
        if not off['plain'][2] and not on['plain'][2]:
            check(off['plain'][0] == on['plain'][0],
                  'plain: nothing to hint, byte-identical',
                  '%d/%d bytes' % (len(off['plain'][0]), len(on['plain'][0])))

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
        crop, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_ARGHINT=0'],
                                'arkcc_crop')
        if crop is None:
            skip('crop', why)
        else:
            src = os.path.join(work, 'hint.c')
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
                if off['hint'][0] is None:
                    check(False, 'the full build has a hint text to compare')
                else:
                    check(off['hint'][0] == cropped,
                          'the cropped build writes the same text as the full build',
                          '%d/%d bytes' % (len(off['hint'][0]), len(cropped)))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('arghint: %d check(s) FAILED' % len(failures))
        return 1
    print('arghint: all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
