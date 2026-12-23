#!/usr/bin/env python3
"""Gate for -fopt-inline1 (S208, docs/S208INLINE1DEAD.md).

`-fopt-inline1` is the S208 opt-in IR-layer pass inside `opt_inline`: a
static function that is not taken by address, not recursive and has exactly
one IR_CALL site is expanded even when it is above the normal inline
threshold, up to 32 IR instructions, and its arguments are stored straight
into the callee parameter slots (no temporary slot + GETARG copy).  The
now-unused static body is dropped by the existing unused-static removal.
The switch is off by default and is not part of the -O2 / -fopt-all presets.

What this gate pins (docs/S208INLINE1DEAD.md sections 2 and 5):

  1. OFF IS OFF.  All 95 corpus units on the S207 ON arm (T.BASE_ARGS +
     -fopt-trimfold, 79 flags) are byte-identical in -c code bytes and -S
     text with and without `-fno-opt-inline1`.
  2. BASELINE PIN AND DEVIATION.  The off arm measures 5,167 instructions /
     12,740 code bytes / 228,080 text bytes.  S208 section 2 froze the code
     pin at 12,748 B; the shipped assembler's `ADD sp, sp, #imm` correction
     lowers the off arm by 8 B, so 12,740 B is recorded as a deviation in
     section 5 rather than used to relax anything (instructions and text
     chars match the frozen numbers).
  3. WHAT IT IS WORTH.  With -fopt-inline1 the corpus moves to 5,116
     instructions / 12,636 code bytes / 224,226 text bytes (-104 B); no unit
     grows; 3 units change code bytes and 4 units change text (flash.c only
     text).  12,636 B is still 112 B above GCC's 12,524 B; alone it does
     not meet the section 2 bar, and the bar is not relaxed here.
  4. SHAPE.  Only the 4 pinned units change text (byte-exact sha256 pinned).
     In the 3 code-changing units the pass removes exactly the pinned
     single-call static functions and adds none; labels are renumbered by
     inlining and are allowed to change only there.  The other 91 units are
     byte-identical in text and code, and every unit keeps its instruction
     count or loses instructions.
  5. EXECUTION.  Emit-and-run fixtures cover single-call statics with 0, 1
     and 4 parameters (the callee body disappears, call gone) and
     byte-identical negatives for two call sites, address taken, recursion
     and a body above the 32-instruction threshold.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_INLINE1=0
     refuses `-fopt-inline1` by name (C3900U), still accepts
     `-fno-opt-inline1`, and writes the same text and object when off.

Usage: run_inline1_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF
import run_microfold_tests as MF
import run_trimfold_tests as T

FLAG = '-fopt-inline1'
NOFLAG = '-fno-opt-inline1'

# OFF arm = S207 ON arm (79 flags).
BASE_ARGS = T.BASE_ARGS + [T.FLAG]

# (instructions, code bytes, text chars).
OFF_PIN = (5167, 12740, 228080)
ON_PIN = (5116, 12636, 224226)
GCC_PIN = 12524
ARMCC_PIN = 13920

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':         (812, 800),
    'stm32f4xx_hal_flash_ex.c':       (996, 936),
    'stm32f4xx_ll_utils.c':           (724, 692),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal_cortex.c': (14091, 12933,
        'e6c294555e54be465f6e1c5dcbed4384b233ee1d5ccda9eccd73a1d2c46e6a7b',
        'ab1b960f230534571c26caba7ea8c94d53ac74b7f1064c7ee66c5030c1c2db6d'),
    'stm32f4xx_hal_flash.c': (13044, 13052,
        '1f16ca1544246298935d8cab7ce0332e6290d377861d13be1b93c6e9c99d5335',
        'cb867ceb21b3cbc8938a76c34c3ab68ba5dcb1265647cb5e86a6b557c9bd9443'),
    'stm32f4xx_hal_flash_ex.c': (14646, 13174,
        '436ecadb1a3f231cc5455611153032530689aa850c9863d3050a9c5e04fef0f8',
        '23241aa16846a5ef2c9ae503fe1db9ec8dc80a09dd9d8cbf1ba8e9fa0099a50f'),
    'stm32f4xx_ll_utils.c': (12392, 11160,
        '3fef15f02fd06be29808951390d37b7ef147d40d76bf3615d17c8c6336fdd152',
        '2890fbe059870cc225715ad175279848d9d3e78cbb92ebdda8193a5e9abd3fb3'),
}
# Static functions the pass drops (all single-call, above the old threshold).
FUNC_REMOVED = {
    'stm32f4xx_hal_cortex.c': [
        'SysTick_Config', '__NVIC_ClearPendingIRQ', '__NVIC_DisableIRQ',
        '__NVIC_EnableIRQ', '__NVIC_SetPendingIRQ',
        '__NVIC_SetPriorityGrouping', '__NVIC_SystemReset',
    ],
    'stm32f4xx_hal_flash_ex.c': [
        'FLASH_OB_BOR_LevelConfig', 'FLASH_OB_DisablePCROP',
        'FLASH_OB_DisableWRP', 'FLASH_OB_EnablePCROP', 'FLASH_OB_EnableWRP',
        'FLASH_OB_GetRDP', 'FLASH_OB_RDP_LevelConfig',
    ],
    'stm32f4xx_ll_utils.c': [
        'LL_FLASH_SetLatency', 'LL_InitTick', 'LL_RCC_SetAHBPrescaler',
        'LL_RCC_SetAPB1Prescaler', 'LL_RCC_SetAPB2Prescaler',
        'LL_RCC_SetSysClkSource',
    ],
}

# --- fixtures --------------------------------------------------------------

POS0_FIXTURE = r"""
static u32 z0(void)
{
    u32 t = 1u;
    t = t + 2u;
    t = t ^ 7u;
    t = t * 3u;
    t = t - 4u;
    return t;
}
int main(void)
{
    u32 r = z0();
    gv = r;
    gv = gv + 1u;
    gv = gv ^ 2u;
    gv = gv * 3u;
    gv = gv - 4u;
    return (int)(r + gv);
}
"""

POS1_FIXTURE = r"""
static u32 z1(u32 a)
{
    u32 t = a;
    t = t + 2u;
    t = t ^ 7u;
    t = t * 3u;
    t = t - a;
    return t;
}
int main(void)
{
    u32 r = z1(5u);
    gv = r;
    gv = gv + 1u;
    gv = gv ^ 2u;
    gv = gv * 3u;
    gv = gv - 4u;
    return (int)(r + gv);
}
"""

POS4_FIXTURE = r"""
static u32 add4(u32 a, u32 b, u32 c, u32 d)
{
    u32 x = a + b;
    u32 y = c ^ d;
    u32 z = x * y;
    u32 w = z + a;
    return w - d;
}
int main(void)
{
    u32 r = add4(1u, 2u, 3u, 4u);
    gv = r;
    gv = gv + 1u;
    gv = gv ^ 2u;
    gv = gv * 3u;
    gv = gv - 4u;
    return (int)(r + gv);
}
"""

NEG_TWO_FIXTURE = r"""
static u32 z1(u32 a)
{
    u32 t = a;
    t = t + 2u;
    t = t ^ 7u;
    t = t * 3u;
    t = t - a;
    return t;
}
int main(void)
{
    u32 r = z1(5u);
    return (int)(r + z1(7u));
}
"""

NEG_ADDR_FIXTURE = r"""
static u32 z1(u32 a)
{
    u32 t = a;
    t = t + 2u;
    t = t ^ 7u;
    t = t * 3u;
    t = t - a;
    return t;
}
u32 (*volatile fp)(u32) = z1;
int main(void)
{
    return (int)fp(5u);
}
"""

NEG_REC_FIXTURE = r"""
static u32 zr(u32 a)
{
    if (a == 0u) return 1u;
    return a + zr(a - 1u);
}
int main(void)
{
    return (int)zr(4u);
}
"""

NEG_BIG_FIXTURE = r"""
static u32 big(u32 a)
{
    u32 t = a;
    t = t + 1u; t = t + 2u; t = t + 3u; t = t + 4u;
    t = t + 5u; t = t + 6u; t = t + 7u; t = t + 8u;
    t = t + 9u; t = t + 10u; t = t + 11u; t = t + 12u;
    t = t + 13u; t = t ^ a;
    return t;
}
int main(void)
{
    return (int)big(3u);
}
"""

# --- helpers ---------------------------------------------------------------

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

function_names = MF.function_names
labels_of = MF.labels_of
build_code_bytes = MF.build_code_bytes
build_one_full = MF.build_one_full
same_run = SF.same_run

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(BASE_ARGS) + extra
        txt, err = H.build_asm(arkcc, work, src, fl, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        obj = os.path.join(work, name + '_' + tag + '.o')
        cmd = [arkcc] + list(H.ASM_ARM) + list(H.COMMON) + \
            ['-c', '-o', obj, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + list(fl)
        rc, log = run(cmd, work)
        if rc != 0:
            return 'fixture %s obj: %s' % (
                tag, (log.strip().splitlines() or ['failed'])[0])
        with open(obj, 'rb') as fh:
            code = L.code_of(fh.read())
        if code is None:
            return 'fixture %s bad object header' % tag
        res[tag] = {'text': txt, 'code': code}
        if H.HAVE_UNICORN:
            img, err = H.build_image(arkcc, work, src, fl, name + '_' + tag)
            if err:
                return 'fixture %s image: %s' % (tag, err)
            st, val, sp, snap, det = L.run_image_sp(img, snap_len=0x200)
            if st != 'returned':
                return 'fixture %s did not return (%s %s)' % (tag, st, det)
            res[tag].update({'val': val, 'sp': sp, 'snap': snap})
    if len(res['on']['code']) > len(res['off']['code']):
        return 'fixture code grew %d -> %d' % (len(res['off']['code']),
                                               len(res['on']['code']))
    return res

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_inline1_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off ------------------------------------------------
        off, e1 = H.corpus_build(arkcc, work, BASE_ARGS, 'off', units)
        nf, e2 = H.corpus_build(arkcc, work, BASE_ARGS + [NOFLAG], 'nf',
                                units)
        on, e3 = H.corpus_build(arkcc, work, BASE_ARGS + [FLAG], 'on',
                                units)
        if e1 or e2 or e3:
            check(False, 'all corpus arms compile', (e1 + e2 + e3)[0][:140])
            return 1
        offb, eb = build_code_bytes(arkcc, work, BASE_ARGS, 'offc', units)
        nfb, eb2 = build_code_bytes(arkcc, work, BASE_ARGS + [NOFLAG],
                                    'nfc', units)
        onb, eb3 = build_code_bytes(arkcc, work, BASE_ARGS + [FLAG], 'onc',
                                    units)
        if eb or eb2 or eb3:
            check(False, 'the -c arms build', (eb + eb2 + eb3)[0][:140])
            return 1
        diff = [k for k in offb if offb[k] != nfb[k]]
        check(not diff, 'off is off: -fno-opt-inline1 is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-inline1 text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot[0] == OFF_PIN[0] and off_tot[1] == OFF_PIN[1]
              and off_tot[2] == OFF_PIN[2],
              'the baseline off arm matches the S207 pin, with the '
              'recorded 12,748 -> 12,740 assembler deviation',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = off_tot[1] - on_tot[1]
        check(saved == 104, 'inline1 alone saves the pinned 104 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / off_tot[1]))
        check(on_tot[1] > GCC_PIN and on_tot[1] < ARMCC_PIN,
              'inline1 alone is still above GCC 12,524 B but below armcc '
              '13,920 B (bar not relaxed; deadload/reload close the gap)',
              '%d B: %d B above GCC, %d B below armcc' %
              (on_tot[1], on_tot[1] - GCC_PIN, ARMCC_PIN - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))

        # --- 3. per-unit pins and text shape ------------------------------
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 3 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed units move by their pinned amounts',
              ', '.join(bad[:3]) if bad else '3 units, total -104 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 4 units change text',
              '%d unit(s): %s' % (len(tch), ', '.join(tch)))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1),
                   hashlib.sha256(t0.encode('utf-8')).hexdigest(),
                   hashlib.sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'the changed unit texts match their pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '4 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 91 units are byte-identical in text and code',
              '%d units' % len(other))

        # Functions: the pass only drops the pinned single-call statics.
        fdiff = [k for k in off
                 if function_names(off[k]) != function_names(on[k])]
        check(fdiff == sorted(FUNC_REMOVED),
              'only the 3 pinned units lose functions',
              ', '.join(fdiff) if fdiff else '3 units')
        fbad = []
        for k in FUNC_REMOVED:
            rem = set(function_names(off[k])) - set(function_names(on[k]))
            add = set(function_names(on[k])) - set(function_names(off[k]))
            if sorted(rem) != sorted(FUNC_REMOVED[k]) or add:
                fbad.append('%s: removed %s added %s' %
                            (k, sorted(rem), sorted(add)))
        check(not fbad,
              'exactly the pinned single-call static functions are removed '
              'and none added',
              '; '.join(fbad[:2]) if fbad else
              '%d functions removed' % sum(len(v) for v in FUNC_REMOVED.values()))
        labch = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(labch == sorted(FUNC_REMOVED),
              'labels only change in the 3 inlining units (renumbered by '
              'inline expansion); the other 92 units keep their label set '
              '(recorded deviation from the frozen text)',
              ', '.join(labch) if labch else '3 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew,
              'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            def pos_fixture(name, label, body, fn):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    check(False, 'the %s positive fixture builds' % label, got)
                    return
                off_t, on_t = got['off']['text'], got['on']['text']
                gone = ((fn + ':\n') in off_t and (fn + ':\n') not in on_t)
                check(gone and off_t != on_t,
                      'the %s positive fixture inlines and drops %s' %
                      (label, fn),
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the %s positive fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            def neg_fixture(name, label, body, why):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    check(False, 'the %s negative fixture builds' % label, got)
                    return
                check(got['off']['text'] == got['on']['text'],
                      'the %s negative fixture is byte-identical in text' %
                      label, '%s (text %d chars unchanged)' %
                      (why, len(got['on']['text'])))
                check(same_run(got),
                      'the %s negative fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            pos_fixture('pos0', '0-arg single call', POS0_FIXTURE, 'z0')
            pos_fixture('pos1', '1-arg single call', POS1_FIXTURE, 'z1')
            pos_fixture('pos4', '4-arg single call', POS4_FIXTURE, 'add4')
            neg_fixture('neg_two', 'two call sites', NEG_TWO_FIXTURE,
                        'the function has two IR_CALL references')
            neg_fixture('neg_addr', 'address taken', NEG_ADDR_FIXTURE,
                        'the function is referenced by IR_PUSH_FUNC')
            neg_fixture('neg_rec', 'recursive', NEG_REC_FIXTURE,
                        'the function calls itself')
            neg_fixture('neg_big', 'above 32 instructions', NEG_BIG_FIXTURE,
                        'the callee body exceeds ARK_INLINE1_MAX_INSTS')

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_INLINE1=0'], 'arkcc_noinline1')
        for key, val in old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-inline1 by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-inline1')
            here = os.path.join(work, 'c1.s')
            there = os.path.join(work, 'c2.s')
            run([cropped, '-target', 'arm', '-S', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-S', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same text when off')
            here = os.path.join(work, 'c1.o')
            there = os.path.join(work, 'c2.o')
            run([cropped, '-target', 'arm', '-c', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-c', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same object when off')
    finally:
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
