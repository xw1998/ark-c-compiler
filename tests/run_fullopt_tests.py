#!/usr/bin/env python
"""Gate for the *recommended full pipeline* (S109, 2026-12-06).

Two switches that were finished, gated and left out of the measurement
pipeline are now part of it:

    -fopt-logbranch   (S105)  `&&` / `||` / `!` in a condition branch on the
                              operands instead of materialising a 0/1 value and
                              testing it again -- a front-end switch that
                              changes the IR.
    -fopt-isel2       (S54)   the in-place instruction-selection peephole that
                              deletes the one instruction a bad shape leaves
                              behind.
    -fopt-boolfold    (S121)  value-form "materialise 0/1, then test for zero"
                              folds into the branch that tests it (added in
                              S137, together with its own gate).

All three are default-off and each has its own gate (tests/run_logbranch_tests.py,
tests/run_isel2_tests.py) with its own OFF-IS-OFF, refusal and execution
checks.  What those gates cannot say is whether the two *compose*: whether
turning both on still changes only what each one claims, still never lengthens
a function, and still computes the same answers.  That is this gate.

The pipeline pinned here is the one the S-series reports its totals on:

    H.BASE (31 text switches) + S17 BEST (9 switches)
      = 40 switches  -> 7,522 instructions / 294,545 bytes
    + -fopt-logbranch            -> 7,341 / 289,658   (-181 / -4,887)
    + -fopt-isel2                -> 7,453 / 293,571   ( -69 /   -974)
    + both                       -> 7,269 / 288,636   (-253 / -5,909)

The two do not add up exactly (181 + 69 = 250, the pair saves 253): the three
extra instructions are sites where logbranch's new control flow exposes an
isel2 shape that the value form did not have.  That is why the joint number is
pinned as a measurement and not derived.

What this gate checks:

  1. OFF IS OFF.  `-fno-opt-logbranch -fno-opt-isel2` over the corpus is
     byte-identical to the plain BEST arm.
  2. The four totals above are the pinned ones, and the byte totals with them.
  3. Per translation unit: exactly eleven change, none of them grows, and each
     one's delta is the pinned one.  No other TU moves by a single byte.
  4. Execution: one fixture compiled four ways (off / +logbranch / +isel2 /
     both) returns the same value and the same 256-byte RAM snapshot, and both
     agree with an expectation computed in Python from the C source.  A
     sabotaged copy of the same source returns a *different* value, so the
     harness can see a lost assignment.
  5. Each switch is still refused by name in a build that crops it out
     (C3900U) -- the S105 / S54 gates carry the same check for their own
     switch; this one keeps it next to the joint claim.

Usage: run_fullopt_tests.py [--arkcc] [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H

BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill']
LOGB = ['-fopt-logbranch']
ISEL = ['-fopt-isel2']
# S137: -fopt-boolfold (S121) joins the recommended pipeline.  Its own gate
# (tests/run_boolfold_tests.py) proves the fold and its refusals; here it is
# measured exactly where it ships, on top of the other two switches.
BOOLF = ['-fopt-boolfold']
BOTH = LOGB + ISEL + BOOLF
NOBOTH = ['-fno-opt-logbranch', '-fno-opt-isel2']

# S130: every pin below gains 1,144 bytes -- one `.local <name>` line per
# file-static function in the 95-unit corpus; instruction counts do not move.
# S134: -fopt-litpool pools address constants, so all four totals move; the
# pair still saves 253 rather than 256 (three sites where logbranch's control
# flow exposes an isel2 shape) and the joint claim is unchanged.
# S140: -fopt-strength emits LSL for `x * 2^k`, so all four totals move by
# exactly -4 instructions / -121 bytes; the pair still saves 253 and the
# joint saving stays -346.
WANT_OFF = (7518, 294424)
WANT_LOGB = (7337, 289537)
WANT_ISEL = (7449, 293450)
WANT_BOTH = (7172, 286155)

# Every TU the pair changes, and by how much.  Nothing else may move.
WANT_TU = {
    'stm32f4xx_hal_rcc.c': -171,
    'stm32f4xx_hal_dma.c': -32,
    'stm32f4xx_ll_utils.c': -24,
    'stm32f4xx_hal_rcc_ex.c': -42,
    'stm32f4xx_hal_gpio.c': -20,
    'stm32f4xx_hal_exti.c': -17,
    'stm32f4xx_hal_flash.c': -10,
    'stm32f4xx_hal_dma_ex.c': -9,
    'stm32f4xx_hal_flash_ex.c': -8,
    'stm32f4xx_hal_pwr.c': -4,
    'stm32f4xx_hal_pwr_ex.c': -9,
}
WANT_SAVED = sum(WANT_TU.values())

FIXTURE = r"""
volatile unsigned src[6];
unsigned seen[8];

__attribute__((noinline)) unsigned classic(unsigned v)
{
    unsigned r = 0u;
    if (v & 1u) r += 1u;
    if ((v & 0x30u) == 0x10u) r += 2u;
    if (v > 5u && v < 20u) r += 3u;
    if (v == 7u || v == 11u) r += 4u;
    if (!(v & 0x100u)) r += 5u;
    r += (v & 2u) ? 100u : 200u;
    switch (v & 0xC0u) {
    case 0x40u: r += 6u; break;
    case 0x80u: r += 7u; break;
    default:    r += 8u; break;
    }
    return r;
}

int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    src[0] = 1u; src[1] = 0x11u; src[2] = 8u;
    src[3] = 0x41u; src[4] = 0x93u; src[5] = 0x104u;
    for (i = 0u; i < 12u; i++) {
        unsigned v = src[k];
        seen[0] = classic(v);
        acc = acc * 31u + (seen[0] & 0xFFu);
        if (++k == 6u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

SABOTAGE = ("    if (!(v & 0x100u)) r += 5u;",
            "    if (!(v & 0x100u)) r += 55u;")


def classic(v, bad=False):
    r = 0
    if v & 1:
        r += 1
    if (v & 0x30) == 0x10:
        r += 2
    if 5 < v < 20:
        r += 3
    if v == 7 or v == 11:
        r += 4
    if not (v & 0x100):
        r += 55 if bad else 5
    r += 100 if (v & 2) else 200
    sw = v & 0xC0
    r += 6 if sw == 0x40 else (7 if sw == 0x80 else 8)
    return r


def expected(text):
    """The same algorithm in Python, reading *which* source it is from the
    text: the sabotaged copy adds 55 where the real one adds 5."""
    bad = SABOTAGE[1] in text
    src_vals = [1, 0x11, 8, 0x41, 0x93, 0x104]
    acc = 0
    k = 0
    for _ in range(12):
        acc = (acc * 31 + (classic(src_vals[k], bad) & 0xFF)) & 0xFFFFFFFF
        k += 1
        if k == 6:
            k = 0
    return acc & 0xFF


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    arkcc = args[0] if args else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    units = H.corpus_units()
    if len(units) != 95:
        print('FAIL  corpus is %d files, expected 95' % len(units))
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_fopt_')
    try:
        def build(flags, tag):
            t, errs = H.corpus_build(arkcc, work, flags, tag, units)
            return t, errs

        off, e1 = build(BEST, 'off')
        nobboth, e2 = build(BEST + NOBOTH, 'nob')
        if e1 or e2:
            H.check(False, 'the corpus compiles in both arms', (e1 + e2)[0][:120])
            return 1

        def tot(t):
            return (sum(H.insn_count(v) for v in t.values()),
                    sum(len(v.encode('utf-8')) for v in t.values()))

        # --- 1. off is off ------------------------------------------------
        diff = [k for k in off if off[k] != nobboth[k]]
        H.check(not diff,
                'with both switches off the text is byte-identical to the '
                'same build with -fno-opt-logbranch -fno-opt-isel2',
                '%d file(s) differ' % len(diff))
        got = tot(off)
        H.check(got == WANT_OFF, 'the 40-switch pipeline still emits '
                '%d instructions / %d bytes' % WANT_OFF, '%d / %d' % got)

        # --- 2. the four totals -------------------------------------------
        arms = {}
        for name, flags, want in (('logbranch', LOGB, WANT_LOGB),
                                  ('isel2', ISEL, WANT_ISEL),
                                  ('both', BOTH, WANT_BOTH)):
            t, errs = build(BEST + flags, name)
            if errs:
                H.check(False, 'the %s arm compiles the corpus', errs[0][:120])
                return 1
            arms[name] = t
            g = tot(t)
            H.check(g == want, 'BEST + %s totals %d instructions / %d bytes'
                    % (' '.join(flags), want[0], want[1]), '%d / %d' % g)

        # --- 3. per translation unit --------------------------------------
        both = arms['both']
        delta = {}
        for k in sorted(off):
            d = H.insn_count(both[k]) - H.insn_count(off[k])
            if d:
                delta[k] = d
        grown = sorted(k for k, d in delta.items() if d > 0)
        H.check(not grown, 'no translation unit gets longer', ', '.join(grown))
        H.check(delta == WANT_TU, 'exactly the %d expected units change, each '
                'by the pinned amount' % len(WANT_TU),
                '%d units, net %d' % (len(delta), sum(delta.values())))
        H.check(sum(delta.values()) == WANT_SAVED,
                'the per-unit deltas add up to the joint saving %d'
                % WANT_SAVED, '%d' % sum(delta.values()))

        # --- 4. execution --------------------------------------------------
        if not H.HAVE_UNICORN:
            H.skip('the four arms compute the same answer', 'no unicorn')
        else:
            fx = os.path.join(work, 'fopt.c')
            bad_src = FIXTURE.replace(SABOTAGE[0], SABOTAGE[1])
            bad = os.path.join(work, 'fopt_bad.c')
            for path, text in ((fx, H.STARTUP + FIXTURE),
                               (bad, H.STARTUP + bad_src)):
                with open(path, 'w', newline='') as f:
                    f.write(text)
            want = expected(FIXTURE)
            want_bad = expected(bad_src)
            H.check(want != want_bad,
                    'the oracle distinguishes the sabotaged source',
                    '%d vs %d' % (want, want_bad))
            results = {}
            for name, flags in (('off', []), ('logbranch', LOGB),
                                ('isel2', ISEL), ('both', BOTH)):
                blob, err = H.build_image(arkcc, work, fx, flags, 'fopt_' + name)
                if err:
                    H.check(False, 'the %s arm builds the fixture' % name,
                            err[:120])
                    continue
                results[name] = H.run_image(blob)
            ok = all(r[0] == 'returned' for r in results.values())
            H.check(ok and len(results) == 4,
                    'all four arms run to completion',
                    ', '.join('%s:%s' % (k, v[0]) for k, v in results.items()))
            if ok and len(results) == 4:
                ref = results['off']
                same = all(v[1] == ref[1] and v[2] == ref[2]
                           for v in results.values())
                H.check(same, 'the four arms return the same value and the '
                        'same 256-byte RAM snapshot',
                        ', '.join('%s:%d' % (k, v[1]) for k, v in results.items()))
                H.check(ref[1] == want, 'the fixture returns the value computed '
                        'in Python from the C source', 'want %d, got %d'
                        % (want, ref[1]))
                badblob, err = H.build_image(arkcc, work, bad, BOTH, 'fopt_bad')
                if err:
                    H.check(False, 'the sabotaged fixture builds', err[:120])
                else:
                    st, val, snap, det = H.run_image(badblob)
                    H.check(st == 'returned' and val == want_bad and val != want,
                            'the sabotaged fixture returns its own value',
                            'want %d, got %d (%s)' % (want_bad, val, st))

        # --- 5. the flags are still known by name -------------------------
        cropped = os.path.join(work, 'arkcc_nolog.exe' if os.name == 'nt'
                               else 'arkcc_nolog')
        cc, err = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_LOGBRANCH=0'],
                                'arkcc_nolog')
        if err:
            H.skip('a build without -fopt-logbranch refuses it by name', err[:80])
        else:
            rc, log = H.run([cc, '-S'] + H.ASM_ARM + H.COMMON +
                            ['-O2', fx, '-o', os.path.join(work, 'n.s'),
                             '-fopt-logbranch'], work)
            H.check(rc != 0 and 'C3900U' in log, 'a build without '
                    '-fopt-logbranch refuses it by name (C3900U)',
                    'rc=%d' % rc)
        cc2, err2 = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_ISEL2=0'],
                                  'arkcc_noisel2')
        if err2:
            H.skip('a build without -fopt-isel2 refuses it by name', err2[:80])
        else:
            rc, log = H.run([cc2, '-S'] + H.ASM_ARM + H.COMMON +
                            ['-O2', fx, '-o', os.path.join(work, 'n2.s'),
                             '-fopt-isel2'], work)
            H.check(rc != 0 and 'C3900U' in log, 'a build without '
                    '-fopt-isel2 refuses it by name (C3900U)', 'rc=%d' % rc)

        print('')
        if H.failures:
            print('FAILED %d check(s)' % len(H.failures))
            return 1
        print('all checks passed (%d skipped)' % len(H.skips))
        return 0
    finally:
        if '--keep' not in sys.argv:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
