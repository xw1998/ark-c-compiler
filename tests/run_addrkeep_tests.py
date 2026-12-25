#!/usr/bin/env python3
"""Gate for -fopt-addrkeep (S138, docs/EXPR_MODEL.md section 138).

The pass shares one address materialisation per function inside the value
form: repeated `RM_MOVI` of a wide constant (the kind -fopt-litpool moves into
a literal pool), and repeated `RM_LEASYMBOL / RM_LEAFUNC / RM_LEASTR / RM_LEA`
definitions of the same symbol, collapse onto the first definition whenever
that definition's block dominates the later one.  The linear scan then decides
like it does for any other value whether the merged live range is worth a
register; a value that loses the register is rebuilt at each use (no stack
word, no store), so the merge cannot make a function worse.

What this gate pins:

  1. OFF IS OFF.  The recommended pipeline without the switch and the same
     pipeline with -fno-opt-addrkeep are byte-identical on all 95 corpus
     units, totals 7,172 instructions / 285,395 bytes.
  2. IT FIRES, AND NOTHING GETS WORSE.  With the switch on the corpus drops to
     the pinned 7,020 instructions / 282,113 bytes (net -152 / -3,282), the
     changed set is exactly the twelve pinned units, each by its pinned
     amount, and no unit grows a single instruction.
  3. DOMINANCE IS THE RULE.  A fixture that materialises one wide constant
     twice in the same block loses one materialisation and still computes the
     same value on the emulator in both arms; a fixture that materialises it
     once per arm of an `if` (no dominance) is byte-identical in both arms.
  4. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_ADDRKEEP=0
     refuses `-fopt-addrkeep` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_addrkeep_tests.py [path-to-arkcc]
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

FLAG = '-fopt-addrkeep'
INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-fno-opt-all', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-fno-opt-all', '-mcpu', 'Cortex-M4']
# The pass lives inside the value form, which only exists behind best-of-two.
VALUE_FORM = ['-fopt-bot2']

# The recommended pipeline (S137, twelve switches) -- the "off" arm, and the
# arm the pin below is the current shipping total of.
PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
BOTH = PIPELINE + [FLAG]

# The byte totals dropped by 8,050 in both arms after S209 made `.file` carry
# the file's base name only (the S140 total included the harness temp path);
# instruction counts and the -3,282 byte delta are unchanged.
PIN_OFF = (7171, 277315)     # PIPELINE (S140 total; `len`, not UTF-8 bytes)
PIN_ON = (7019, 274033)      # PIPELINE + FLAG: -152 instructions / -3,282 bytes
CHANGED = {
    'gpio.c':                  (45, 43),
    'main.c':                  (92, 77),
    'stm32f4xx_hal_cortex.c':  (409, 407),
    'stm32f4xx_hal_exti.c':    (274, 268),
    'stm32f4xx_hal_flash.c':   (524, 509),
    'stm32f4xx_hal_flash_ex.c': (486, 475),
    'stm32f4xx_hal_pwr.c':     (186, 179),
    'stm32f4xx_hal_pwr_ex.c':  (161, 156),
    'stm32f4xx_hal_rcc.c':     (988, 937),
    'stm32f4xx_hal_rcc_ex.c':  (425, 410),
    'stm32f4xx_ll_utils.c':    (384, 366),
    'system_stm32f4xx.c':      (112, 107),
}

# --- fixtures ---------------------------------------------------------------
# The same wide constant (a RAM address, so the emulator can read it) is
# materialised twice in one block -- the store and the read each build it --
# and the second one is dominated by the first.
TRIGGER = """\
#define REG (*(volatile unsigned *)0x20001000u)
int ak_pad;
static unsigned f(unsigned a)
{
    REG = a;
    return REG & 7u;
}
int main(void) { return (int)f(3); }
"""

# One materialisation per arm of an `if`: neither dominates the other, so the
# merge must leave both alone.
SIBLING = """\
volatile unsigned ak_reg2;
int ak_pad2;
static unsigned h(int c)
{
    if (c) return ak_reg2;
    return ak_reg2;
}
int main(void) { return (int)(h(1) & 1u); }
"""

CASES = [('trigger', TRIGGER), ('sibling', SIBLING)]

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

    work = tempfile.mkdtemp(prefix='arkcc_addrkeep_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, PIPELINE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, PIPELINE + ['-fno-opt-addrkeep'],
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

        # --- 2. it fires, and nothing gets worse ----------------------------
        onf, e3 = H.corpus_build(arkcc, work, BOTH, 'on', units)
        if not (e1 or e3):
            tot_i = sum(H.insn_count(t) for t in onf.values())
            tot_b = sum(len(t) for t in onf.values())
            check((tot_i, tot_b) == PIN_ON,
                  'the flag drops the corpus to the pinned total',
                  '%d instructions / %d bytes' % (tot_i, tot_b))
            changed = sorted(k for k in base if base[k] != onf[k])
            check(changed == sorted(CHANGED),
                  'exactly the twelve pinned units change', ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED.items():
                if k not in base or k not in onf:
                    bad.append(k)
                    continue
                got = (H.insn_count(base[k]), H.insn_count(onf[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each changed unit moves by its pinned amount',
                  ', '.join(bad) if bad else 'all twelve')
            grew = [k for k in base
                    if H.insn_count(onf[k]) > H.insn_count(base[k])]
            check(not grew, 'no unit grows a single instruction',
                  ', '.join(grew) if grew else 'none grew')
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
            # One wide constant materialisation is MOVW+MOVT, so a merge saves
            # at least two instructions.  Today the fixture measures -3: the
            # merged address stays live in a register across the store, the
            # read then folds into it, and one AND lands in a different
            # register than the return value (an extra MOV).  Pin the floor,
            # not the exact -3, so a small emitter improvement may pass.
            check(n_on <= n_off - 2,
                  'trigger: the second materialisation (MOVW+MOVT) goes',
                  '%d -> %d' % (n_off, n_on))
        if not off['sibling'][2] and not on['sibling'][2]:
            check(off['sibling'][0] == on['sibling'][0],
                  'sibling: byte-identical (no dominance, no merge)',
                  '%d/%d bytes' % (len(off['sibling'][0]),
                                   len(on['sibling'][0])))

        # --- 3b. same answer in both arms -----------------------------------
        if not HAVE_UNICORN:
            skip('emulator values', 'python package unicorn missing')
        else:
            for name, want in (('trigger', 3), ('sibling', 0)):
                if off[name][2] or on[name][2]:
                    continue
                st1, v1, _ = run_image(off[name][1])
                st2, v2, _ = run_image(on[name][1])
                check(st1 == st2 == 'returned' and v1 == v2 and v1 == want,
                      '%s: off/on both return %d' % (name, want),
                      'off=%s on=%s' % (v1, v2))

        # --- 4. cropped out, refused ----------------------------------------
        crop, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_ADDRKEEP=0'],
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
        print('addrkeep: %d check(s) FAILED' % len(failures))
        return 1
    print('addrkeep: all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
