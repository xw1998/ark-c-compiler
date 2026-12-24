#!/usr/bin/env python3
"""Gate for -fopt-widepool (S145, docs/WIDEPOOL.md).

r2 and r3 have always been the value form's non-leaf scratch: a spilled
value is loaded there, a global's address is built there.  S145 offers them
to the allocator instead, which leaves the emitter with r12 only.  That is
only sound when the allocation asks for no scratch at all -- no spill, no
rebuilt address -- so the wider pool runs first and is kept only if the
allocation needs neither; otherwise the old ten-register pool runs a second
time and the text is exactly the old text.

What this gate pins:

  1. OFF IS OFF.  The recommended pipeline without the switch and the same
     pipeline with -fno-opt-widepool are byte-identical on all 95 corpus
     units, totals 7,171 instructions / 277,315 bytes.
  2. WHAT IT IS WORTH, HONESTLY.  Alone the switch is worth 0 instructions
     in count but -1,168 bytes: 7,171 / 276,147 bytes, fifteen units change
     and THREE OF THEM GROW (main.c +1, flash_ex +1, ll_utils +3).  The bytes
     fall because a value in r2 prints one character shorter than in r10 --
     a text metric, not a code metric.  Combined with -fopt-arghint the wide
     pool is what lets an argument be hinted into r2/r3: 7,140 -> 7,108
     instructions, fifteen units change and none grows.
  3. FIXTURES.  A loop whose values fit in the wide pool drops two pushes
     and returns the same value on the emulator; a function that spills
     keeps the old pool and its text is byte-identical.
  4. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_WIDEPOOL=0
     refuses `-fopt-widepool` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_widepool_tests.py [path-to-arkcc]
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

FLAG = '-fopt-widepool'
HINT = '-fopt-arghint'
INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-fno-opt-all', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-fno-opt-all', '-mcpu', 'Cortex-M4']
# The allocator only runs inside the value form, which only exists behind
# best-of-two.
VALUE_FORM = ['-fopt-bot2']

PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
BOTH = PIPELINE + [FLAG]
WITHHINT = PIPELINE + [HINT]
ALL = PIPELINE + [HINT, FLAG]

PIN_OFF = (7171, 277315)     # PIPELINE
PIN_ON = (7171, 276147)      # PIPELINE + FLAG: 0 instructions / -1168 bytes
PIN_BOTH = (7108, 274720)    # PIPELINE + HINT + FLAG: -32 against 7,140
CHANGED = {                  # unit: (off, on) instruction counts, alone
    'main.c':                   (92, 93),     # grows: one more MOV
    'stm32f4xx_hal.c':          (223, 222),
    'stm32f4xx_hal_cortex.c':   (409, 408),
    'stm32f4xx_hal_dma.c':      (1081, 1079),
    'stm32f4xx_hal_dma_ex.c':   (1245, 1245),
    'stm32f4xx_hal_exti.c':     (274, 274),
    'stm32f4xx_hal_flash.c':    (524, 524),
    'stm32f4xx_hal_flash_ex.c': (486, 487),   # grows: one more MOV
    'stm32f4xx_hal_gpio.c':     (495, 495),
    'stm32f4xx_hal_pwr.c':      (186, 186),
    'stm32f4xx_hal_pwr_ex.c':   (161, 161),
    'stm32f4xx_hal_rcc.c':      (988, 988),
    'stm32f4xx_hal_rcc_ex.c':   (425, 425),
    'stm32f4xx_ll_utils.c':     (384, 387),   # grows: three more MOVs
    'system_stm32f4xx.c':       (112, 111),
}
CHANGED_BOTH = {             # with the hint on both arms
    'main.c':                   (89, 88),
    'stm32f4xx_hal.c':          (222, 221),
    'stm32f4xx_hal_cortex.c':   (400, 394),
    'stm32f4xx_hal_dma.c':      (1077, 1067),
    'stm32f4xx_hal_dma_ex.c':   (1244, 1240),
    'stm32f4xx_hal_exti.c':     (272, 272),
    'stm32f4xx_hal_flash.c':    (524, 524),
    'stm32f4xx_hal_flash_ex.c': (480, 478),
    'stm32f4xx_hal_gpio.c':     (495, 495),
    'stm32f4xx_hal_pwr.c':      (185, 185),
    'stm32f4xx_hal_pwr_ex.c':   (161, 161),
    'stm32f4xx_hal_rcc.c':      (984, 984),
    'stm32f4xx_hal_rcc_ex.c':   (425, 425),
    'stm32f4xx_ll_utils.c':     (384, 377),
    'system_stm32f4xx.c':       (112, 111),
}

# --- fixtures ---------------------------------------------------------------
# A non-leaf function whose values fit: with r2/r3 in the pool the loop
# counter and the loaded global live there instead of r8/r7, so the prologue
# saves three registers instead of five.  `sink` is defined here (a loop, so
# it is a real call) because the single-file image resolves every reference.
WIDE = """\
int g_u;
void sink(int a, int b) { int i; for (i = 0; i < b; i++) g_u += a; }
int f(int n) { int v = n + 1; sink(7, v); return n; }
int main(void) { return f(41); }
"""

# Thirteen live values across three calls: twelve registers are not enough, the
# allocation spills, and the wide pool has to be dropped.  `big` must then be
# byte-identical between the arms.
SPILLS = """\
int g_u;
void sink(int a, int b) { int i; for (i = 0; i < b; i++) g_u += a; }
int big(int a, int b, int c, int d, int e, int f2, int m, int n, int o,
        int p, int q, int r, int s, int t) {
    int v1 = a + 1, v2 = b + 2, v3 = c + 3, v4 = d + 4, v5 = e + 5;
    int v6 = f2 + 6, v7 = m + 7, v8 = n + 8, v9 = o + 9, v10 = p + 10;
    int v11 = q + 11, v12 = r + 12;
    sink(v1, v2); sink(v3, v4); sink(v5, v6);
    return v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8 + v9 + v10 + v11 + v12 + s + t;
}
int main(void) { return big(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14) > 0; }
"""

CASES = [('wide', WIDE), ('spills', SPILLS)]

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

def func_text(text, name):
    i = text.index('\n' + name + ':')
    j = text.index('.size ' + name, i)
    return text[i:j]

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_widepool_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, PIPELINE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, PIPELINE + ['-fno-opt-widepool'],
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

        # --- 2a. what the switch is worth alone -----------------------------
        onf, e3 = H.corpus_build(arkcc, work, BOTH, 'on', units)
        if not (e1 or e3):
            tot_i = sum(H.insn_count(t) for t in onf.values())
            tot_b = sum(len(t) for t in onf.values())
            check((tot_i, tot_b) == PIN_ON,
                  'alone the flag drops the corpus to the pinned total',
                  '%d instructions / %d bytes' % (tot_i, tot_b))
            changed = sorted(k for k in base if base[k] != onf[k])
            check(changed == sorted(CHANGED),
                  'exactly the fifteen pinned units change', ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED.items():
                got = (H.insn_count(base[k]), H.insn_count(onf[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each changed unit moves by its pinned amount',
                  ', '.join(bad) if bad else 'all fifteen')
            grew = sorted(k for k in base
                          if H.insn_count(onf[k]) > H.insn_count(base[k]))
            check(grew == ['main.c', 'stm32f4xx_hal_flash_ex.c',
                           'stm32f4xx_ll_utils.c'],
                  'alone exactly three units grow, as documented',
                  ', '.join(grew) if grew else 'none')
            other = [k for k in base if k not in CHANGED]
            check(all(base[k] == onf[k] for k in other),
                  'every other unit is byte-identical',
                  '%d units' % len(other))
        else:
            skip('corpus fire checks', 'an arm failed to build')

        # --- 2b. what it is worth with the hint on both arms ----------------
        wh, e4 = H.corpus_build(arkcc, work, WITHHINT, 'wh', units)
        al, e5 = H.corpus_build(arkcc, work, ALL, 'all', units)
        if not (e4 or e5):
            tot_i = sum(H.insn_count(t) for t in al.values())
            tot_b = sum(len(t) for t in al.values())
            check((tot_i, tot_b) == PIN_BOTH,
                  'with -fopt-arghint the wide pool drops to the pinned total',
                  '%d instructions / %d bytes' % (tot_i, tot_b))
            changed = sorted(k for k in wh if wh[k] != al[k])
            check(changed == sorted(CHANGED_BOTH),
                  'exactly the fifteen pinned units change with the hint too',
                  ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED_BOTH.items():
                got = (H.insn_count(wh[k]), H.insn_count(al[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each unit moves by its pinned amount with the hint',
                  ', '.join(bad) if bad else 'all fifteen')
            grew = [k for k in wh if H.insn_count(al[k]) > H.insn_count(wh[k])]
            check(not grew, 'with the hint no unit grows',
                  ', '.join(grew) if grew else 'none')
        else:
            skip('hint-arm corpus checks', 'an arm failed to build')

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

        if not off['wide'][2] and not on['wide'][2]:
            fo = func_text(off['wide'][0], 'sink')
            fn = func_text(on['wide'][0], 'sink')
            check('PUSH {r4, r5, r6, r7, r8, lr}' in fo,
                  'wide: the off arm saves five registers in sink')
            check('PUSH {r4, r5, r6, lr}' in fn,
                  'wide: the on arm saves three, r2/r3 carry the values')
            check('r8' not in fn and 'MOV r12' in fn,
                  'wide: r8 is gone and the address still uses r12')
            # The prologue saves two registers, not two instructions: the
            # count cannot fall where a PUSH is one line either way.  What
            # must hold is that the count does not grow and the text shrinks.
            check(H.insn_count(on['wide'][0]) <= H.insn_count(off['wide'][0]),
                  'wide: the function never grows',
                  '%d -> %d' % (H.insn_count(off['wide'][0]),
                                H.insn_count(on['wide'][0])))
            check(len(on['wide'][0]) < len(off['wide'][0]),
                  'wide: the text shrinks with the shorter register names',
                  '%d -> %d bytes' % (len(off['wide'][0]),
                                      len(on['wide'][0])))
        if not off['spills'][2] and not on['spills'][2]:
            check(func_text(off['spills'][0], 'big') ==
                  func_text(on['spills'][0], 'big'),
                  'spills: a function that cannot fit keeps its old text',
                  '%d bytes' % len(func_text(on['spills'][0], 'big')))

        # --- 3b. same answer in both arms -----------------------------------
        if not HAVE_UNICORN:
            skip('emulator values', 'python package unicorn missing')
        else:
            for name, _ in CASES:
                if off[name][2] or on[name][2]:
                    continue
                st1, v1, _ = run_image(off[name][1])
                st2, v2, _ = run_image(on[name][1])
                check(st1 == st2 == 'returned' and v1 == v2,
                      '%s: off/on return the same value' % name,
                      'off=%s on=%s' % (v1, v2))

        # --- 4. cropped out, refused ----------------------------------------
        crop, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_WIDEPOOL=0'],
                                'arkcc_crop')
        if crop is None:
            skip('crop', why)
        else:
            src = os.path.join(work, 'wide.c')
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
                check(off['wide'][0] == cropped,
                      'the cropped build writes the same text as the full build',
                      '%d/%d bytes' % (len(off['wide'][0] or ''),
                                       len(cropped)))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('widepool: %d check(s) FAILED' % len(failures))
        return 1
    print('widepool: all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
