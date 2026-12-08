#!/usr/bin/env python3
"""Gate for text-level dead block deletion (0.9.x, S84).

One switch, one shape analysis (`ark_deadblk_function`, backend_arm.c):

    -fopt-deadblk   rebuild the control-flow graph on the final text of the
                    function and delete every instruction no path from the
                    entry can reach.  The dead arms this removes are born
                    *after* the text passes run (a ladder the pass just
                    removed, an if/else whose condition the constant folder
                    already decided), so no IR-level CFG ever sees them.

The rule is frozen in docs/EXPR_MODEL.md S84.4; the measurements and the
verdict are recorded in S84.5-S84.7.

What this gate pins:

  1. OFF IS OFF.  All 95 translation units of the corpus, with the switch
     off, come out byte-identical to the same build with
     `-fno-opt-deadblk`, and still total 10,121 instructions / 372,056 bytes.
  2. IT FIRES, AND ONLY BY THE RULE.  `tests/db_oracle.py` re-implements the
     reachability rule from the text alone (no shared code, no shared
     constants with the compiler).  For all 95 units the switch-on text is
     exactly the switch-off text minus the lines the oracle calls dead --
     byte for byte, 322 instructions in 9 translation units.
  3. NO FUNCTION GROWS.  Per function, the instruction count with the switch
     on is never larger than with it off.
  4. THE ANSWER DOES NOT CHANGE.  One emit-and-run fixture with a
     constant-false arm, a constant-true if/else and a loop returns the same
     value and the same 256-byte RAM snapshot in both arms, matching an
     expectation computed in Python from the C source; the dead else arm is
     really gone (the oracle says so, and the arm writes RAM).  A variant
     whose condition comes from a volatile keeps the same arm live in both
     arms and comes out byte-identical, so a pass that deletes live code
     shows up here.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_DEADBLK=0
     refuses the flag by name (C3900U) and still compiles the same text
     without it.

Usage: run_deadblk_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import db_oracle
import run_chainfold_tests as H

FLAG = ['-fopt-deadblk']
NOFLAG = ['-fno-opt-deadblk']

# S108: the arms carry -fopt-bitmask in BASE, so every count is 25 smaller.
# S134: -fopt-litpool now pools the link-time address constants (a marked
# MOVW/MOVT pair becomes one LDR from a pool word), and the marker line
# is no longer in the instruction stream.  The pins below are re-measured
# on that build; the shift is not a change in what this pass does.
WANT_OFF_INSNS = 9792
WANT_OFF_BYTES = 368676
WANT_ON_INSNS = 9390
WANT_ON_BYTES = 361126
WANT_DEL = 402

# The 9 translation units the pass touches: insns off -> on.
WANT_TU = {
    'stm32f4xx_hal_rcc.c': (1576, 1331),
    'stm32f4xx_hal_rcc_ex.c': (655, 574),
    'stm32f4xx_hal_pwr_ex.c': (240, 208),
    'stm32f4xx_hal_dma.c': (1390, 1370),
    'stm32f4xx_hal_cortex.c': (569, 559),
    'stm32f4xx_it.c': (24, 19),
    'main.c': (132, 129),
    'stm32f4xx_hal_exti.c': (435, 432),
    'stm32f4xx_hal_gpio.c': (563, 560),
}

WORKERS = 4

# --- execution -------------------------------------------------------------

FIXTURE = r'''
volatile unsigned v_in;
unsigned ram[8];

unsigned f(void)
{
    unsigned acc = 0, i;
    for (i = 0; i < 4; i++) {
        if (0) { acc += 0x1234; ram[1] = acc; }
        if (1) { acc = acc * 5 + v_in; } else { acc -= 3; ram[2] = acc; }
        acc ^= ram[0];
    }
    return acc;
}

int main(void)
{
    ram[0] = 7;
    return (int)(f() & 0xFF);
}
'''

# Same body, but the condition is unknown at compile time: the else arm is
# live and nothing may be deleted.
FIXTURE_LIVE = r'''
volatile unsigned v_in;
unsigned ram[8];

unsigned f(void)
{
    unsigned acc = 0, i;
    for (i = 0; i < 4; i++) {
        if (0) { acc += 0x1234; ram[1] = acc; }
        if (v_in) { acc = acc * 5 + v_in; } else { acc -= 3; ram[2] = acc; }
        acc ^= ram[0];
    }
    return acc;
}

int main(void)
{
    ram[0] = 7;
    return (int)(f() & 0xFF);
}
'''


def expected_value():
    """Recompute FIXTURE's return value from the C source, in Python."""
    acc = 0
    ram0 = 7
    for _ in range(4):
        acc = (acc * 5 + 0) & 0xFFFFFFFF     # v_in == 0: it is never written
        acc ^= ram0
    return acc & 0xFF


def check(cond, what, detail=''):
    return H.check(cond, what, detail)


def skip(what, why=''):
    return H.skip(what, why)


def per_function_insns(text):
    """{function name: instruction count} for one translation unit."""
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

    work = tempfile.mkdtemp(prefix='arkcc_db_')
    try:
        # --- 1. off is off ------------------------------------------------
        off, errs = H.corpus_build(arkcc, work, [], 'off', units)
        offb, errs2 = H.corpus_build(arkcc, work, NOFLAG, 'offb', units)
        if errs or errs2:
            check(False, 'the corpus compiles with the switch off',
                  (errs + errs2)[0][:120])
            return 1
        diff = [k for k in off if off[k] != offb[k]]
        check(not diff, 'with the switch off the text is byte-identical to '
                        'the same build with -fno-opt-deadblk',
              '%d file(s) differ' % len(diff))
        off_i = sum(H.insn_count(t) for t in off.values())
        off_b = sum(len(t.encode('utf-8')) for t in off.values())
        check((off_i, off_b) == (WANT_OFF_INSNS, WANT_OFF_BYTES),
              'the corpus still totals %d instructions / %d bytes'
              % (WANT_OFF_INSNS, WANT_OFF_BYTES),
              '%d insns / %d bytes' % (off_i, off_b))

        # --- 2. it fires, and only by the rule -----------------------------
        on, errs = H.corpus_build(arkcc, work, FLAG, 'on', units)
        if errs:
            check(False, 'the -fopt-deadblk arm compiles the corpus',
                  errs[0][:120])
            return 1
        drift = []
        deleted = 0
        for k in sorted(off):
            want, n = db_oracle.apply(off[k].split('\n'))
            deleted += n
            if '\n'.join(want) != on[k]:
                drift.append(k)
        check(not drift, 'db_oracle reproduces the switch-on text of all %d '
                         'units byte for byte' % len(off),
              ', '.join(drift[:3]) or 'nothing else moved')
        check(deleted == WANT_DEL, 'the pass deletes exactly %d instructions'
              % WANT_DEL, '%d' % deleted)
        on_i = sum(H.insn_count(t) for t in on.values())
        on_b = sum(len(t.encode('utf-8')) for t in on.values())
        check((on_i, on_b) == (WANT_ON_INSNS, WANT_ON_BYTES),
              'the trimmed corpus totals %d instructions / %d bytes'
              % (WANT_ON_INSNS, WANT_ON_BYTES),
              '%d insns / %d bytes' % (on_i, on_b))
        check(off_i - on_i == WANT_DEL,
              'every removed instruction is one the oracle called dead',
              '%d - %d' % (off_i, on_i))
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
        check(not grow, 'no function grows (%d functions compared)'
              % total_fns, '; '.join(grow[:3]))

        # --- 4. the answer does not change --------------------------------
        if not H.HAVE_UNICORN:
            skip('the two arms agree when the fixture is executed',
                 'python package unicorn missing')
        else:
            fx = os.path.join(work, 's84_fixture.c')
            with open(fx, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + FIXTURE)
            vals, snaps, failed, lens = {}, {}, [], {}
            for tag, fl in (('off', []), ('on', FLAG)):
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
                check(lens['on'] < lens['off'],
                      'the fixture really carries a dead arm and it is gone',
                      '%d -> %d instructions' % (lens['off'], lens['on']))
                # the dead lines are exactly what the oracle says, so the
                # removed arm is the else branch that writes ram[2]
                fx_off, _ = H.build_asm(arkcc, work, fx, [], 'fx_o2')
                fx_on, _ = H.build_asm(arkcc, work, fx, FLAG, 'fx_n2')
                gone, n_gone = db_oracle.apply(fx_off.split('\n'))
                check('\n'.join(gone) == fx_on and n_gone == lens['off'] -
                      lens['on'],
                      'the removed arm is exactly the oracle-dead one',
                      '%d instructions' % n_gone)
                check(vals['off'] == want and vals['on'] == want,
                      'both arms return the value the C source says (%d)'
                      % want, 'off=%d on=%d' % (vals['off'], vals['on']))
                check(snaps['off'] == snaps['on'],
                      'both arms leave the same RAM snapshot',
                      '%d bytes each' % len(snaps['off']))

            lv = os.path.join(work, 's84_live.c')
            with open(lv, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + FIXTURE_LIVE)
            a, e1 = H.build_asm(arkcc, work, lv, [], 'lv_off')
            b, e2 = H.build_asm(arkcc, work, lv, FLAG, 'lv_on')
            if e1 or e2:
                check(False, 'the live-arm fixture compiles', (e1 or e2)[:120])
            else:
                dropped = H.insn_count(a) - H.insn_count(b)
                check(a == b,
                      'a live else arm is not touched: the fixture comes out '
                      'byte-identical in both arms',
                      '%d instruction(s) dropped' % dropped)

        # --- 5. cropped out, refused --------------------------------------
        cropped, ce = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_DEADBLK=0'],
                                    'arkcc_nodeadblk')
        if not cropped:
            skip('a build with the feature cropped out refuses the flag',
                 ce[:100])
        else:
            src = os.path.join(ROOT, 'examples/hello.c')
            out = os.path.join(work, 'crop.s')
            argv = ([cropped] + H.ASM_ARM + H.COMMON +
                    ['-S', '-o', out, src] + FLAG)
            for d in H.INC_DIRS:
                argv += ['-I', d]
            rc, log = H.run(argv, work)
            check(rc != 0 and 'C3900U' in log,
                  'the cropped build refuses -fopt-deadblk by name (C3900U)',
                  (log.strip().splitlines() or ['no diagnostic'])[-1][:100])
            argv2 = ([cropped] + H.ASM_ARM + H.COMMON +
                     ['-S', '-o', out + '2', src])
            for d in H.INC_DIRS:
                argv2 += ['-I', d]
            argv2 += list(H.BASE)
            rc2, log2 = H.run(argv2, work)
            plain, pe = H.build_asm(arkcc, work, src, [], 'hello_plain')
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
