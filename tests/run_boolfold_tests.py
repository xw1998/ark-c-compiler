#!/usr/bin/env python3
"""Gate for -fopt-boolfold (S121, docs/EXPR_MODEL.md section 121).

The pass rewrites one exact shape in the value form's register machine:

    u = t ? 1 : 0;          ; one RM_MOVI 1 and one RM_MOVI 0 feeding a phi
    if (u) ...              ; one RM_BR that tests the phi

into `if (t) ...` by retargeting the test branch and emptying the two arms
and the join (their labels stay).  Nothing is added to the text: the branch
that tested `u` now tests `t`, and the constants, the extra compare and the
two branches around them disappear.  This gate pins the four properties that
make that safe:

  1. OFF IS OFF.  The recommended pipeline without this switch (PIPELINE
     below) and the same pipeline with -fno-opt-boolfold are byte-identical
     on all 95 corpus units, with the corpus totals pinned at 7,265
     instructions / 287,755 bytes.
  2. IT FIRES, AND ONLY WHERE THE FROZEN SHAPE IS.  With the switch on
     exactly three units change, each by its pinned amount (-65 / -20 / -8,
     corpus net -93 instructions and -2,360 bytes), the other 92 are
     byte-identical, every added line is a branch to a label that exists,
     and every removed line is one of the pieces the fold owns (a branch,
     `MOV r,#0` / `MOV r,#1`, `CMP r,#0`).
  3. IT DECLINES WHEN IT MUST.  A pure-C fixture with the exact shape is
     folded (five lines go, nothing is added, the function still returns the
     right value on the emulator in both arms); a fixture that reads `u`
     twice, one whose constants are not 0/1, and one whose test is inverted
     again before the branch are byte-identical in both arms and still
     compute the same value.
  4. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BOOLFOLD=0
     refuses `-fopt-boolfold` by name (C3900U), and still compiles the same
     file without the flag, byte-identically to the full build.

Usage: run_boolfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H          # the corpus builder and its pin helper
try:
    from run_arm_exec import STARTUP, run_image, HAVE_UNICORN
except Exception:                                        # pragma: no cover
    STARTUP, run_image, HAVE_UNICORN = '', None, False

FLAG = '-fopt-boolfold'
INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-mcpu', 'Cortex-M4']
# The value form only exists behind best-of-two; the pass lives inside it.
VALUE_FORM = ['-fopt-bot2']

# The recommended pipeline (alpha-5) *without* this switch -- the "off" arm
# this gate measures against.
PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2']
# S137: the switch is now part of the recommended pipeline, so BOTH here is
# the shipping pipeline and it is measured exactly where it ships.
BOTH = PIPELINE + [FLAG]

PIN_OFF = (7265, 287755)     # PIPELINE (S140: -fopt-strength value-form
                             # pow2 rule shaved 4; S134: -fopt-litpool moved address
                             # constants into the pool, all 3 units below moved)
PIN_ON = (7172, 285395)      # PIPELINE + FLAG (delta -93 / -2,360); since
                             # S137 this is the recommended pipeline (BOTH)
CHANGED = {
    'stm32f4xx_hal_rcc.c':     (1053, 988),
    'stm32f4xx_hal_rcc_ex.c':  (445, 425),
    'stm32f4xx_hal_pwr_ex.c':  (169, 161),
}

# --- fixtures ---------------------------------------------------------------
# The exact shape, spelled in C: the front end materialises `t ? 1 : 0` in
# two blocks, then the branch tests the merged value.
TRIGGER = """\
int bf_pad;
static int bf(int a)
{
    int u = (a & 8) ? 1 : 0;
    if (u) return 5;
    return 7;
}
int main(void) { return bf(9) * 2 + bf(1); }
"""

# `u` is read twice: the join has a second reader, so the fold must decline.
TWICE = """\
int bf2_pad;
static int bf2(int a)
{
    int u = (a & 8) ? 1 : 0;
    return u * 3 + u;
}
int main(void) { return bf2(9); }
"""

# The arms carry 2 and 0, not 1 and 0: not the frozen shape.
NOT10 = """\
int bf3_pad;
static int bf3(int a)
{
    int u = (a & 8) ? 2 : 0;
    if (u) return 5;
    return 7;
}
int main(void) { return bf3(9); }
"""

# `!u` adds a second inversion (`ITE EQ` / `MOVEQ` / `MOVNE`) between the join
# and the test: the join is no longer the value the branch tests.
INVERTED = """\
int bf4_pad;
static int bf4(int a)
{
    int u = (a & 8) ? 1 : 0;
    if (!u) return 5;
    return 7;
}
int main(void) { return bf4(9); }
"""

CASES = [
    ('trigger', TRIGGER, 17),
    ('twice', TWICE, 4),
    ('not10', NOT10, 5),
    ('inverted', INVERTED, 7),
]

BRANCH_RE = re.compile(r'^\s+(?:B|B(?!L)[A-Z]+|CBZ|CBNZ)\s+.*$')
LABELDEF_RE = re.compile(r'^\s*([.\w$]+):\s*$')
TARGET_RE = re.compile(
    r'^\s+(?:B|B(?!L)[A-Z]+|CBZ|CBNZ)\s+(\.L[.\w$]*)\s*$')
OWNED_REMOVED_RE = re.compile(
    r'^\s+(?:B|B[A-Z]+|CBZ|CBNZ|MOV|MOVS|CMP)\b.*$')
CONST_RE = re.compile(r'^\s+(?:MOV|MOVS)\s+r\d+,\s*#(?:0|1)\s*$')
INSN_RE = re.compile(r'^\s+[A-Za-z][A-Za-z0-9.]*\s')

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


def insn_count(text):
    return sum(1 for ln in text.splitlines() if INSN_RE.match(ln))


def write(path, text):
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(STARTUP + text)


def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')


def build(arkcc, work, name, flags, tag, base=None):
    """Compile one fixture twice: assembly text and a bootable image."""
    src = os.path.join(work, name + '.c')
    base = VALUE_FORM if base is None else base
    asm = os.path.join(work, '%s_%s.s' % (name, tag))
    rc, log = run([arkcc] + ASM_ARM + base + ['-I', INC, src, '-o', asm] +
                  list(flags), work)
    if rc != 0:
        return None, None, log.strip().splitlines()[:1] or ['asm failed']
    img = os.path.join(work, '%s_%s.bin' % (name, tag))
    rc, log = run([arkcc] + IMG_ARM + base + ['-I', INC, src, '-o', img] +
                  list(flags), work)
    if rc != 0:
        return None, None, log.strip().splitlines()[:1] or ['image failed']
    with open(asm, encoding='utf-8') as fh:
        text = fh.read()
    with open(img, 'rb') as fh:
        blob = fh.read()
    return text, blob, None


def removed_and_added(a, b):
    import difflib
    removed, added = [], []
    for ln in difflib.unified_diff(a.splitlines(), b.splitlines(),
                                   lineterm='', n=0):
        if ln.startswith('---') or ln.startswith('+++') or ln.startswith('@@'):
            continue
        if ln.startswith('-'):
            removed.append(ln[1:])
        elif ln.startswith('+'):
            added.append(ln[1:])
    return removed, added


def labels(text):
    return set(m.group(1) for ln in text.splitlines() for m in [LABELDEF_RE.match(ln)] if m)


def branch_targets(text):
    return set(m.group(1) for ln in text.splitlines() for m in [TARGET_RE.match(ln)] if m)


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

    work = tempfile.mkdtemp(prefix='arkcc_boolfold_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, PIPELINE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, PIPELINE + ['-fno-opt-boolfold'],
                                  'nofl', units)
        if e1 or e2:
            check(False, 'both no-flag arms build', str((e1 or e2)[:1]))
        else:
            diff = [k for k in base if base[k] != nofl[k]]
            tot_i = sum(H.insn_count(t) for t in base.values())
            tot_b = sum(len(t) for t in base.values())
            check(not diff,
                  'the recommended pipeline ignores the pass when it is off',
                  '%d unit(s) differ' % len(diff) if diff else 'all identical')
            check((tot_i, tot_b) == PIN_OFF,
                  'the no-flag corpus total is the pinned one',
                  '%d instructions / %d bytes' % (tot_i, tot_b))

        # --- 2. it fires only in the frozen shape ---------------------------
        onf, e3 = H.corpus_build(arkcc, work, BOTH, 'on', units)
        if not (e1 or e3):
            tot_i = sum(H.insn_count(t) for t in onf.values())
            tot_b = sum(len(t) for t in onf.values())
            check((tot_i, tot_b) == PIN_ON,
                  'the flag drops the corpus to the pinned total',
                  '%d instructions / %d bytes' % (tot_i, tot_b))
            changed = sorted(k for k in base if base[k] != onf[k])
            check(changed == sorted(CHANGED),
                  'exactly the three pinned units change',
                  ', '.join(changed))
            bad = []
            for k, (want_off, want_on) in CHANGED.items():
                if k not in base or k not in onf:
                    bad.append(k)
                    continue
                got = (H.insn_count(base[k]), H.insn_count(onf[k]))
                if got != (want_off, want_on):
                    bad.append('%s %s' % (k, got))
            check(not bad, 'each changed unit moves by its pinned amount',
                  ', '.join(bad) if bad else
                  ' '.join('%s %d->%d' % (k, a, b) for k, (a, b) in
                           sorted(CHANGED.items())))
            other = [k for k in base if k not in CHANGED]
            check(all(base[k] == onf[k] for k in other),
                  'every other unit is byte-identical',
                  '%d units' % len(other))
            offenders, dangling = [], []
            for k in changed:
                rm, ad = removed_and_added(base[k], onf[k])
                for ln in rm:
                    if not OWNED_REMOVED_RE.match(ln):
                        offenders.append('%s: %s' % (k, ln.strip()))
                for ln in ad:
                    if not BRANCH_RE.match(ln):
                        offenders.append('%s +: %s' % (k, ln.strip()))
                lab = labels(onf[k])
                for t in branch_targets(onf[k]):
                    if t not in lab:
                        dangling.append('%s -> %s' % (k, t))
            check(not offenders,
                  'only the fold owns the removed lines, nothing else is added',
                  '; '.join(offenders[:3]) if offenders else 'clean')
            check(not dangling, 'no branch is left pointing at a missing label',
                  '; '.join(dangling[:3]) if dangling else 'all targets defined')
        else:
            skip('corpus fire checks', 'an arm failed to build')

        # --- 3. fixtures: it fires, and declines when it must ---------------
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
            t_off, t_on = off['trigger'][0], on['trigger'][0]
            rm, ad = removed_and_added(t_off, t_on)
            n_off, n_on = insn_count(t_off), insn_count(t_on)
            check((n_off, n_on) == (72, 67),
                  'trigger: exactly five instructions go',
                  '%d -> %d' % (n_off, n_on))
            check(len(ad) == 1 and BRANCH_RE.match(ad[0]),
                  'trigger: the only added line is the retargeted branch',
                  '%d added' % len(ad))
            check(all(OWNED_REMOVED_RE.match(l) for l in rm),
                  'trigger: every removed line belongs to the fold',
                  '%d removed' % len(rm))
            check(sum(1 for l in rm if CONST_RE.match(l)) == 2,
                  'trigger: both materialised constants go',
                  '%d constant line(s)' % sum(1 for l in rm if CONST_RE.match(l)))
            check('and r1, r0, #8' in t_on.lower(),
                  'trigger: the folded test reads the original condition',
                  'AND r1, r0, #8 present')

        for name in ('twice', 'not10', 'inverted'):
            if off[name][2] or on[name][2]:
                continue
            check(off[name][0] == on[name][0],
                  '%s: byte-identical (not the frozen shape)' % name,
                  '%d/%d bytes' % (len(off[name][0]), len(on[name][0])))

        # --- 3b. same answer in both arms -----------------------------------
        if not HAVE_UNICORN:
            skip('emulator values', 'python package unicorn missing')
        else:
            for name, _, want in CASES:
                if off[name][2] or on[name][2]:
                    continue
                st1, v1, _ = run_image(off[name][1])
                st2, v2, _ = run_image(on[name][1])
                check(st1 == st2 == 'returned' and v1 == v2 == want,
                      '%s: off/on both return %d' % (name, want),
                      'off=%s on=%s' % (v1, v2))

        # --- 4. cropped out, refused ----------------------------------------
        crop, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_BOOLFOLD=0'],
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
                full = off['trigger'][0]
                with open(os.path.join(work, 'crop_plain.s'),
                          encoding='utf-8') as fh:
                    cropped = fh.read()
                check(full == cropped,
                      'the cropped build writes the same text as the full build',
                      '%d/%d bytes' % (len(full), len(cropped)))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('boolfold: %d check(s) FAILED' % len(failures))
        return 1
    print('boolfold: all checks passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
