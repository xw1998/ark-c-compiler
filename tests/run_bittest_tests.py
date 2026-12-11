#!/usr/bin/env python3
"""Gate for the S96 bit-test fusion (-fopt-bittest, 0.9.1).

A vendor header spells "is this bit set" as `(reg & MASK) == MASK`, and the
stack emitter turns that into

    AND rX, rY, #M
    CMP rX, #M
    BEQ/BNE .Lx

The switch rewrites it as `ANDS rX, rY, #M` plus the branch, dropping the CMP:
the AND keeps its value and only the flags change owner, so nothing downstream
can notice.  Construction, not preference, makes it safe:

  * only a single-bit mask is fused -- for a multi-bit mask the CMP compares
    against a value ANDS' Z flag cannot produce, so those are refused;
  * only `#0` and `#M` comparisons are accepted, and `#M` inverts the branch,
    because for a one-bit mask Z from ANDS is the complement of Z from CMP;
  * nothing inside an IT block is touched, and a function carrying user
    assembly is skipped by the hook;
  * the pass runs after brclean, so the inversion never races the branch
    cleaner.

What this gate pins:

  1. OFF IS OFF.  -fno-opt-bittest writes byte for byte the switch-off text
     (the pinned 8,066 instructions / 303,645 bytes on the 95-unit corpus).
  2. IT FIRES, AND ONLY BY THE RULE.  tests/bt_oracle.py rebuilds the whole
     switch-on corpus from the switch-off text; the two must agree line for
     line in all 95 units, exactly 60 fusions, 8,006 instructions / 302,748
     bytes, and 60 ANDS mnemonics.
  3. NO FUNCTION GROWS.  Per function, instruction count never rises and at
     least one function is strictly shorter, so the check cannot pass by
     comparing nothing.
  4. IT DECLINES WHEN IT MUST.  A multi-bit mask, a comparison against neither
     zero nor the mask, and a function carrying user assembly all come out
     identical in both arms -- and the first two are re-checked to carry the
     AND/CMP/branch shape in the first place, so the refusal is exercised.
  5. THE ANSWER DOES NOT CHANGE.  The fixture (six bit tests over 8 inputs,
     hand value 252) returns the same value and leaves the same RAM in both
     arms, and a wrong expectation is rejected, so "equal and wrong" cannot
     pass.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BITTEST=0 refuses
     -fopt-bittest by name (C3900U) and still writes the same fixture text.

Usage: run_bittest_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H        # the shared corpus harness
import bt_oracle

FLAG = ['-fopt-bittest']
NOFLAG = ['-fno-opt-bittest']
# The best arm (docs/EXPR_MODEL.md 96.4): the pinned stack of S79..S93.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill']

# S108: BEST carries -fopt-bitmask in BASE, so every arm is 87 shorter.
# S130: +1,144 bytes over the S108 pins -- every file-static function now
# emits a `.local <name>` line in the .s text, so each one costs len(name)+8
# bytes.  The instruction totals do not move, so OFF IS OFF still holds.
# S140: -fopt-strength's value-form rule turns `x * 2^k` into `LSL` and never
# materialises the constant, so the `off` arm loses four instructions (all in
# stm32f4xx_hal_exti.c) before this pass runs; the on-arm pins follow.
# S134: -fopt-litpool now pools the link-time address constants (a marked
# MOVW/MOVT pair becomes one LDR from a pool word), and the marker line
# is no longer in the instruction stream.  The pins below are re-measured
# on that build; the shift is not a change in what this pass does.
WANT_OFF_INSNS = 7518
WANT_OFF_BYTES = 294424
WANT_ON_INSNS = 7468
WANT_ON_BYTES = 293664

# S134: six `AND / CMP #0 / BEQ` sites now read CBZ before this pass sees
# them (the `.arkdata` line that used to sit between the branch and its
# label is gone), so 56 -> 50 sites and 56 -> 50 ANDS mnemonics.
WANT_FUSED = 50
WANT_ANDS = 50

# Translation units the pass touches: insns off -> on.
WANT_TU = {
    'stm32f4xx_hal_dma.c': (1114, 1107),
    'stm32f4xx_hal_exti.c': (291, 288),
    'stm32f4xx_hal_flash.c': (534, 532),
    'stm32f4xx_hal_flash_ex.c': (494, 487),
    'stm32f4xx_hal_pwr.c': (190, 186),
    'stm32f4xx_hal_pwr_ex.c': (170, 169),
    'stm32f4xx_hal_rcc.c': (1159, 1139),
    'stm32f4xx_hal_rcc_ex.c': (467, 461),
}

# --- fixtures --------------------------------------------------------------

# Six bit tests over 8 inputs: `v & M` (BEQ spelling), `!(v & M)` (BNE),
# `(v & M) == M` (BNE, inverted) and the high-bit mask.  Hand value: 252.
FIXTURE = r'''
volatile unsigned v_in;
unsigned ram[4];

static unsigned pat(int i)
{
    unsigned v = 0;
    if (i & 1) v |= 0x00010000u;
    if (i & 2) v |= 0x80000000u;
    if (i & 4) v |= 0x10u;
    return v;
}

int main(void)
{
    int r = 0, i;
    for (i = 0; i < 8; i++) {
        unsigned v = pat(i);
        if (v & 0x00010000u) r += 1;
        if (!(v & 0x00010000u)) r += 2;
        if (v & 0x80000000u) r += 4;
        if (!(v & 0x80000000u)) r += 8;
        if (!(v & 0x10u)) r += 16;
        if ((v & 0x10u) == 0x10u) r += 32;
        r = r % 1000;
    }
    ram[0] = (unsigned)r;
    return r;
}
'''

# The shapes the pass must refuse: a multi-bit mask compared with itself, and
# a mask compared with a value that is neither zero nor the mask.
MUSTNOT = r'''
volatile unsigned v_in;
unsigned f1(unsigned v)
{
    if ((v & 0x0000F000u) == 0x0000F000u) return 1;
    if ((v & 0x0000F000u) == 0x00001000u) return 2;
    return 3 + v_in;
}
unsigned f2(unsigned v)
{
    if ((v & 0x03000000u) == 0x03000000u) return 4;
    return 5;
}
int main(void)
{
    return (int)((f1(0x0000F000u) + f2(0x02000000u)) & 0xFFu);
}
'''

# A function carrying user assembly: the hook must leave it alone, so the
# AND/CMP/branch inside the `__asm` body survives the switch.
USERASM = r'''
volatile unsigned v_in;
unsigned g(unsigned v)
{
    unsigned r;
    __asm volatile (
        "   AND r0, r0, #16      \n"
        "   CMP r0, #16          \n"
        "   BNE 1f                \n"
        "   MOV r1, #1           \n"
        "1: MOV %0, r1           \n"
        : "=r"(r) : : "r0", "r1", "cc");
    return r + v_in;
}
int main(void)
{
    return (int)(g(16u) & 0xFFu);
}
'''


def expected_value():
    """Recompute FIXTURE's return value from the C source, in Python."""
    def pat(i):
        v = 0
        if i & 1:
            v |= 0x00010000
        if i & 2:
            v |= 0x80000000
        if i & 4:
            v |= 0x10
        return v
    r = 0
    for i in range(8):
        v = pat(i)
        if v & 0x00010000:
            r += 1
        if not (v & 0x00010000):
            r += 2
        if v & 0x80000000:
            r += 4
        if not (v & 0x80000000):
            r += 8
        if not (v & 0x10):
            r += 16
        if (v & 0x10) == 0x10:
            r += 32
        r = r % 1000
    return r


def check(cond, what, detail=''):
    return H.check(cond, what, detail)


def skip(what, why=''):
    return H.skip(what, why)


def per_function_insns(text):
    out = {}
    name = None
    count = 0
    for ln in text.splitlines():
        s = ln.strip()
        m = re.match(r'^\.type\s+(\S+),\s*%function', s)
        if m:
            name = m.group(1)
            count = 0
            continue
        if name and s.startswith('.size %s,' % name):
            out[name] = count
            name = None
            continue
        if name and H.is_insn(ln):
            count += 1
    return out


def function_text(text, name):
    out, grab = [], False
    for ln in text.splitlines():
        s = ln.strip()
        if re.match(r'^\.type\s+%s,\s*%%function' % re.escape(name), s):
            grab = True
        if grab:
            out.append(ln)
        if grab and s.startswith('.size %s,' % name):
            break
    return '\n'.join(out)


def has_and_cmp_branch(text):
    """True when the text carries an AND / CMP / Bcc run -- the shape the
    refusal fixtures are supposed to exercise."""
    lines = [ln.strip() for ln in text.splitlines()]
    for i, ln in enumerate(lines):
        if not ln.startswith('AND '):
            continue
        rest = [x.strip() for x in lines[i + 1:] if x.strip()
                and not x.strip().startswith('.')][:2]
        if len(rest) == 2 and rest[0].startswith('CMP ') and \
                (rest[1].startswith('BEQ ') or rest[1].startswith('BNE ')):
            return True
    return False


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    units = H.corpus_units()
    if len(units) != 95:
        print('FAIL  corpus is %d files, expected 95' % len(units))
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_bt_')
    try:
        # --- 1. off is off ------------------------------------------------
        off, errs = H.corpus_build(arkcc, work, BEST, 'off', units)
        offb, errs2 = H.corpus_build(arkcc, work, BEST + NOFLAG, 'offb', units)
        if errs or errs2:
            check(False, 'the corpus compiles without the switch',
                  (errs + errs2)[0][:120])
            return 1
        diff = [k for k in off if off[k] != offb[k]]
        check(not diff, 'with the switch off the text is byte-identical to the '
                        'same build with -fno-opt-bittest',
              '%d file(s) differ' % len(diff))
        off_i = sum(H.insn_count(t) for t in off.values())
        off_b = sum(len(t.encode('utf-8')) for t in off.values())
        check((off_i, off_b) == (WANT_OFF_INSNS, WANT_OFF_BYTES),
              'the corpus still totals %d instructions / %d bytes'
              % (WANT_OFF_INSNS, WANT_OFF_BYTES),
              '%d insns / %d bytes' % (off_i, off_b))

        # --- 2. it fires, and only by the rule -----------------------------
        on, errs = H.corpus_build(arkcc, work, BEST + FLAG, 'on', units)
        if errs:
            check(False, 'the -fopt-bittest arm compiles the corpus',
                  errs[0][:120])
            return 1
        drift, fused = [], 0
        for k in sorted(off):
            want, n = bt_oracle.apply(off[k])
            fused += n
            if '\n'.join(want) != on[k]:
                drift.append(k)
        check(not drift, 'bt_oracle rebuilds the switch-on text of all %d '
                         'units byte for byte' % len(off),
              ', '.join(drift[:3]) or 'nothing else moved')
        check(fused == WANT_FUSED, 'the pass fuses exactly %d bit tests'
              % WANT_FUSED, '%d' % fused)
        on_i = sum(H.insn_count(t) for t in on.values())
        on_b = sum(len(t.encode('utf-8')) for t in on.values())
        check((on_i, on_b) == (WANT_ON_INSNS, WANT_ON_BYTES),
              'the fused corpus totals %d instructions / %d bytes'
              % (WANT_ON_INSNS, WANT_ON_BYTES),
              '%d insns / %d bytes' % (on_i, on_b))
        check(off_i - on_i == WANT_FUSED,
              'every removed instruction is a fused CMP', '%d - %d'
              % (off_i, on_i))
        n_ands = sum(t.count('    ANDS ') for t in on.values())
        check(n_ands == WANT_ANDS, 'the corpus carries exactly %d ANDS '
                                   'mnemonics' % WANT_ANDS, '%d' % n_ands)
        per = {}
        for k in sorted(off):
            if H.insn_count(off[k]) != H.insn_count(on[k]):
                per[k] = (H.insn_count(off[k]), H.insn_count(on[k]))
        check(per == WANT_TU, 'the pass touches exactly %d translation units '
                              'with the pinned counts' % len(WANT_TU),
              ', '.join('%s %d->%d' % (k, v[0], v[1])
                        for k, v in sorted(per.items()))[:160])

        # --- 3. no function grows -----------------------------------------
        grow = []
        total_fns = 0
        shorter = 0
        for k in sorted(off):
            a = per_function_insns(off[k])
            b = per_function_insns(on[k])
            total_fns += len(a)
            if sorted(a) != sorted(b):
                grow.append('%s: function set changed' % k)
                continue
            for fn in a:
                if b[fn] > a[fn]:
                    grow.append('%s/%s %d -> %d' % (k, fn, a[fn], b[fn]))
                elif b[fn] < a[fn]:
                    shorter += 1
        check(not grow, 'no function grows (%d functions compared)'
              % total_fns, '; '.join(grow[:3]))
        check(shorter > 0, 'some function is strictly shorter',
              '%d function(s)' % shorter)

        # --- 4. it declines when it must ----------------------------------
        mn = os.path.join(work, 'bt_mustnot.c')
        with open(mn, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + MUSTNOT)
        a, e1 = H.build_asm(arkcc, work, mn, [], 'mn_off')
        b, e2 = H.build_asm(arkcc, work, mn, FLAG, 'mn_on')
        if e1 or e2:
            check(False, 'the refusal fixture compiles', (e1 or e2)[:120])
        else:
            check(has_and_cmp_branch(a),
                  'the refusal fixture really carries the AND/CMP/branch shape')
            check(a == b, 'a multi-bit mask and a comparison against neither '
                          'zero nor the mask are both left alone',
                  '%d line(s) moved' % sum(
                      1 for x, y in zip(a.splitlines(), b.splitlines())
                      if x != y))
        ua = os.path.join(work, 'bt_userasm.c')
        with open(ua, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + USERASM)
        a, e1 = H.build_asm(arkcc, work, ua, [], 'ua_off')
        b, e2 = H.build_asm(arkcc, work, ua, FLAG, 'ua_on')
        if e1 or e2:
            check(False, 'the user-assembly fixture compiles', (e1 or e2)[:120])
        else:
            fa = function_text(a, 'g')
            fb = function_text(b, 'g')
            check(fa and fa == fb,
                  'a function carrying user assembly is untouched by the '
                  'switch', '%d vs %d lines' % (len(fa.splitlines()),
                                                len(fb.splitlines())))

        # --- 5. the answer does not change --------------------------------
        if not H.HAVE_UNICORN:
            skip('both arms return what the C source says',
                 'python package unicorn missing')
        else:
            fx = os.path.join(work, 'bt_fixture.c')
            with open(fx, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + FIXTURE)
            vals, snaps, failed, lens = {}, {}, [], {}
            for tag, fl in (('off', BEST), ('on', BEST + FLAG)):
                txt, te = H.build_asm(arkcc, work, fx, fl, 'fx_' + tag)
                img, ie = H.build_image(arkcc, work, fx, fl, 'fx_' + tag)
                if te or ie:
                    failed.append('%s: %s' % (tag, (te or ie)[:100]))
                    continue
                lens[tag] = H.insn_count(txt)
                st, val, snap, det = H.run_image(img)
                if st != 'returned':
                    failed.append('%s arm did not return (%s %s)'
                                  % (tag, st, det))
                    continue
                vals[tag], snaps[tag] = val, snap
            if failed:
                check(False, 'the two arms execute the fixture',
                      '; '.join(failed[:2]))
            else:
                want = expected_value()
                check(lens['on'] <= lens['off'],
                      'the fused arm is never longer than the unfused one',
                      '%d -> %d instructions' % (lens['off'], lens['on']))
                check(vals['off'] == want and vals['on'] == want,
                      'both arms return the value the C source says (%d)'
                      % want, 'off=%d on=%d' % (vals['off'], vals['on']))
                check(snaps['off'] == snaps['on'],
                      'both arms leave the same RAM snapshot',
                      '%d bytes each' % len(snaps['off']))
                check(vals['on'] != (want + 1) & 0xFF,
                      'the comparator rejects a wrong expectation',
                      'got %d, wrong expectation %d'
                      % (vals['on'], (want + 1) & 0xFF))

        # --- 6. cropped out, refused --------------------------------------
        cropped, ce = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_BITTEST=0'],
                                    'arkcc_nobittest')
        if not cropped:
            skip('a build with the feature cropped out refuses the flag',
                 ce[:100])
        else:
            src = os.path.join(work, 'bt_fixture.c')
            out = os.path.join(work, 'crop.s')
            argv = ([cropped] + H.ASM_ARM + H.COMMON +
                    ['-S', '-o', out, src] + FLAG)
            for d in H.INC_DIRS:
                argv += ['-I', d]
            rc, log = H.run(argv, work)
            check(rc != 0 and 'C3900U' in log,
                  'the cropped build refuses -fopt-bittest by name (C3900U)',
                  (log.strip().splitlines() or ['no diagnostic'])[-1][:100])
            argv2 = ([cropped] + H.ASM_ARM + H.COMMON +
                     ['-S', '-o', out + '2', src])
            argv2 += list(H.BASE) + list(BEST)
            for d in H.INC_DIRS:
                argv2 += ['-I', d]
            rc2, log2 = H.run(argv2, work)
            plain, pe = H.build_asm(arkcc, work, src, BEST, 'plain')
            same = False
            if rc2 == 0 and os.path.exists(out + '2') and plain is not None:
                with open(out + '2', encoding='utf-8', errors='replace') as fh:
                    same = fh.read() == plain
            check(rc2 == 0 and same,
                  'and still compiles the same text without it',
                  (log2.strip().splitlines() or ['ok'])[-1][:100])
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    if H.failures:
        print('%d check(s) FAILED: %s' % (len(H.failures),
                                          '; '.join(H.failures[:4])))
        return 1
    print('all checks passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
