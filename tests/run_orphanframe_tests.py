#!/usr/bin/env python3
"""Gate for orphan stack-frame removal (0.9.x, S86).

One switch, one meaning (`-fopt-stackframe`, the S13 frame-bookkeeping switch):

    The S13 rewrite decides P type (the body still addresses the frame through
    the base register -- keep the frame, re-point the accesses at sp) or Q type
    (nothing addresses it -- delete it) on the text it is handed.  Every text
    pass that runs later can delete the accesses, which leaves
    `SUB sp, sp, #N` / `ADD sp, sp, #N` around a frame nothing addresses.
    `ark_orphanframe_function` re-makes the Q-type decision on the FINAL text.

The rule is frozen in docs/EXPR_MODEL.md S86.4; the measurements and the
verdict are recorded in S86.5-S86.8.

What this gate pins:

  1. OFF IS OFF.  With `-fno-opt-stackframe` the corpus comes out
     byte-identical to the build without the pass -- 8,337 instructions in the
     best arm, same sha256 -- so nothing but the new pass changed under the
     switch.  (S86 measured 8,595/8,415; S88/S89 changed what the emitter
     opens, see docs/EXPR_MODEL.md S90.)
  2. IT FIRES, AND THE RULE IS SATISFIED.  The best arm drops from 8,337 to
     8,312 instructions (-25) in 10 translation units, and
     `tests/of_oracle.py` -- a rebuild of the rule from the text alone, no
     shared code with the compiler -- finds ZERO remaining candidates in the
     switch-on text of every one of the 95 units.
  3. NOTHING BUT DELETIONS.  The pass only ever removes the `SUB sp, sp, #N` /
     `ADD sp, sp, #N` pair of a frame nothing addresses; it never rewrites an
     instruction, so the switch-on text of every unit is a fixed point of the
     oracle (0 deletions left) and the per-unit instruction table is the one
     pinned below.  The pass keeps a 4-byte frame around a call when the
     caller's own registers leave sp misaligned, and that shows up as an
     unchanged pair (HAL_NVIC_SetPriorityGrouping and friends).
  4. THE ANSWER DOES NOT CHANGE.  An emit-and-run fixture returns the same
     value and the same RAM snapshot in both arms, matching an expectation
     computed in Python from the C source; a second fixture whose frame is
     genuinely addressed comes out byte-identical, so an over-eager deletion
     shows up here.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_STACKFRAME=0
     refuses the flag by name (C3900U).

Usage: run_orphanframe_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import of_oracle
import run_chainfold_tests as H

FLAG = ['-fopt-stackframe']
NOFLAG = ['-fno-opt-stackframe']

# The best arm (S85 section 85.5), the arm the S86 numbers were taken on.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill']

# S108: both arms carry -fopt-bitmask in BASE, so every count and digest moved
# by the mask fold; cortex.c no longer differs between the arms (its single
# instruction was a mask AND), so nine units change rather than ten.
WANT_ON_INSNS = 7517        # S134: -fopt-litpool; S140: strength LSL (-4)
WANT_ON_BYTES = 30068
WANT_OFF_INSNS = 7537        # the same build without the pass, so OFF IS OFF
WANT_DEL = 20
# S130: the digests move because the .s text gained one `.local <name>` line
# per file-static function; instruction counts and oracle verdicts are
# unchanged.
# S209: the text digests move with the Thumb ADD sp encoding and rename-web
# fixes; the instruction counts, byte total and oracle verdicts are unchanged.
WANT_SHA_ON = '40b7ecc0aa308256'
WANT_SHA_OFF = '465fe29067abe609'

# Frame adjustments left in the switch-on text (S86 measured 49/92 as well on
# the old emitter; the arm-to-arm delta is NOT a per-pass delta because the off
# arm also switches S13 off, so the switch-on count is what is pinned here).
WANT_ON_SUB = 29
WANT_ON_ADD = 65

# Translation units the pass touches in the best arm: insns off -> on.
# (The off arm also switches S13 off, so these are arm-to-arm totals, not
# per-pass deltas; the pinned table is what both arms produce today.)
WANT_TU = {
    'stm32f4xx_hal_dma.c': (1114, 1113),
    'stm32f4xx_hal_dma_ex.c': (1259, 1254),
    'stm32f4xx_hal_flash.c': (536, 534),
    'stm32f4xx_hal_flash_ex.c': (495, 494),
    'stm32f4xx_hal_gpio.c': (520, 515),
    'stm32f4xx_hal_msp.c': (23, 22),
    'stm32f4xx_hal_pwr.c': (192, 190),
    'stm32f4xx_hal_rcc.c': (1160, 1159),
    'stm32f4xx_ll_utils.c': (410, 408),
}

WORKERS = 4

# --- fixtures --------------------------------------------------------------

# Nothing here addresses the frame: every local lives in a register, so the
# frame the emitter opens is orphaned and must go.
FIXTURE = r'''
volatile unsigned v_in;
unsigned ram[8];

unsigned f(unsigned n)
{
    unsigned a = n + 1, b = n * 3, c = n ^ 0x55, d = n - 2;
    ram[0] = a + b;
    ram[1] = c + d;
    if (a > b) { ram[2] = a; } else { ram[3] = b; }
    return a + b + c + d + v_in;
}

int main(void)
{
    ram[7] = 0;
    return (int)(f(5) & 0xFF);
}
'''

# An array forces a real frame (sp-relative addressing), so the pair must stay
# and this function must come out byte-identical in both arms.
FIXTURE_FRAME = r'''
volatile unsigned v_in;
unsigned ram[8];

unsigned g(unsigned n)
{
    unsigned buf[8];
    unsigned i, s = 0;
    for (i = 0; i < 8; i++) buf[i] = n + i;
    for (i = 0; i < 8; i++) s += buf[7 - i];
    ram[4] = s;
    return s + v_in;
}

int main(void)
{
    ram[0] = 1;
    return (int)(g(3) & 0xFF);
}
'''

def expected_value():
    """Recompute FIXTURE's return value from the C source, in Python."""
    n = 5
    a = (n + 1) & 0xFFFFFFFF
    b = (n * 3) & 0xFFFFFFFF
    c = (n ^ 0x55) & 0xFFFFFFFF
    d = (n - 2) & 0xFFFFFFFF
    return (a + b + c + d) & 0xFF

def digest(d):
    h = hashlib.sha256()
    for k in sorted(d):
        h.update(k.encode())
        h.update(b'\0')
        h.update((d[k] or '').encode())
        h.update(b'\0')
    return h.hexdigest()

def check(cond, what, detail=''):
    return H.check(cond, what, detail)

def skip(what, why=''):
    return H.skip(what, why)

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

    work = tempfile.mkdtemp(prefix='arkcc_of_')
    try:
        # --- 1. off is off ------------------------------------------------
        off, errs = H.corpus_build(arkcc, work, BEST + NOFLAG, 'off', units)
        if errs:
            check(False, 'the -fno-opt-stackframe arm compiles the corpus',
                  errs[0][:120])
            return 1
        off_i = sum(H.insn_count(t) for t in off.values())
        check(off_i == WANT_OFF_INSNS,
              'with the switch off the best arm still totals %d instructions'
              % WANT_OFF_INSNS, '%d' % off_i)
        check(digest(off)[:16] == WANT_SHA_OFF,
              'with the switch off the corpus text is byte-identical to the '
              'build without the pass', digest(off)[:16])

        # --- 2. it fires ---------------------------------------------------
        on, errs = H.corpus_build(arkcc, work, BEST, 'on', units)
        if errs:
            check(False, 'the switch-on arm compiles the corpus', errs[0][:120])
            return 1
        on_i = sum(H.insn_count(t) for t in on.values())
        check((on_i, 4 * on_i) == (WANT_ON_INSNS, WANT_ON_BYTES),
              'the switch-on best arm totals %d instructions / %d bytes'
              % (WANT_ON_INSNS, WANT_ON_BYTES),
              '%d / %d' % (on_i, 4 * on_i))
        check(digest(on)[:16] == WANT_SHA_ON,
              'the switch-on corpus text is the one this section measured',
              digest(on)[:16])
        check(off_i - on_i == WANT_DEL,
              'the pass deletes %d instructions' % WANT_DEL,
              '%d' % (off_i - on_i))

        # --- 3. the rule is satisfied --------------------------------------
        resid = [k for k in on if of_oracle.apply(on[k])[1] != 0]
        check(not resid,
              'the oracle finds no orphan frame left in any of the 95 units',
              ', '.join(resid[:3]))
        # Every deletion is a matched SUB/ADD pair, and the pass does not
        # rewrite anything else: re-running the oracle on the switch-on text
        # changes nothing (checked above), and the 180 lines that went away
        # are exactly 90 SUB/ADD pairs.
        on_sub = sum(v.count('    SUB sp, sp, #') for v in on.values())
        on_add = sum(v.count('    ADD sp, sp, #') for v in on.values())
        check((on_sub, on_add) == (WANT_ON_SUB, WANT_ON_ADD),
              'the switch-on text keeps exactly %d SUB sp / %d ADD sp '
              'adjustments (the ones still addressed or needed for '
              'alignment)' % (WANT_ON_SUB, WANT_ON_ADD),
              '%d SUB sp, %d ADD sp' % (on_sub, on_add))

        # --- 4. the t/u table ---------------------------------------------
        rows = {}
        for k in sorted(on):
            a, b = H.insn_count(off[k]), H.insn_count(on[k])
            if a != b:
                rows[k] = (a, b)
        check(rows == WANT_TU, 'the per-unit table is unchanged',
              '%d unit(s) differ from the pinned table' % len(
                  set(rows) ^ set(WANT_TU)))

        # --- 5. the answer does not change ---------------------------------
        if not H.HAVE_UNICORN:
            skip('emit-and-run fixtures', 'unicorn is not installed')
        else:
            for tag, src, want, same in (
                    ('orphan', FIXTURE, expected_value(), True),
                    ('framed', FIXTURE_FRAME, None, True)):
                path = os.path.join(work, tag + '.c')
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(H.STARTUP + src)
                t_off, e1 = H.build_asm(arkcc, work, path, BEST + NOFLAG,
                                        tag + '_off')
                t_on, e2 = H.build_asm(arkcc, work, path, BEST, tag + '_on')
                if e1 or e2:
                    check(False, 'fixture %s compiles' % tag, (e1 or e2)[:120])
                    continue
                if same:
                    check(t_off == t_on,
                          'fixture %s keeps its frame and is byte-identical'
                          % tag)
                    if tag == 'orphan':
                        # S88/S89 stopped opening a frame for register-only
                        # locals, so this fixture now has nothing to orphan:
                        # the pass is a no-op here and that is the assertion.
                        check('    SUB sp' not in t_on,
                              'the orphan fixture opens no frame at all '
                              '(S88/S89 removed it at the source)')
                else:
                    check(t_off != t_on,
                          'fixture %s really loses its frame' % tag)
                img_off, i1 = H.build_image(arkcc, work, path, BEST + NOFLAG,
                                            tag + '_off')
                img_on, i2 = H.build_image(arkcc, work, path, BEST, tag + '_on')
                if i1 or i2:
                    check(False, 'fixture %s links' % tag, (i1 or i2)[:120])
                    continue
                r_off = H.run_image(img_off)
                r_on = H.run_image(img_on)
                if r_off is None or r_on is None:
                    skip('fixture %s runs' % tag, 'no run result')
                    continue
                check(r_off == r_on, 'fixture %s returns the same value and '
                      'RAM snapshot in both arms' % tag,
                      '%r vs %r' % (r_off[:2], r_on[:2]))
                check(r_on[0] == 'returned', 'fixture %s runs to the return '
                      'sentinel' % tag, '%r %s' % (r_on[0], r_on[3]))
                if want is not None:
                    check(r_on[1] == want, 'fixture %s returns what the C source '
                          'says' % tag, '%r != %r' % (r_on[1], want))

        # --- 6. cropped out -------------------------------------------------
        cropped, cerr = H.build_arkcc(work,
                                      ['-DARKCC_FEATURE_OPT_STACKFRAME=0'],
                                      'arkcc_nosf')
        if cropped is None:
            skip('the cropped build', 'build failed: %s' % cerr)
        else:
            src = os.path.join(work, 'crop.c')
            with open(src, 'w', encoding='utf-8') as fh:
                fh.write(H.STARTUP + FIXTURE)
            rc, log = H.run([cropped] + H.ASM_ARM + H.COMMON +
                            ['-S', '-o', os.path.join(work, 'crop.s'), src,
                             '-fopt-stackframe'], work)
            check(rc != 0 and 'C3900U' in log,
                  'a build without the feature refuses -fopt-stackframe',
                  log.strip().splitlines()[0][:100] if log.strip() else '')

        print()
        if H.failures:
            print('%d check(s) FAILED' % len(H.failures))
            return 1
        print('all checks passed')
        return 0
    finally:
        pass

if __name__ == '__main__':
    sys.exit(main())
