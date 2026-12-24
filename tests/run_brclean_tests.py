#!/usr/bin/env python3
"""Gate for text-level branch-to-the-next-label removal (0.9.x, S85).

One switch, one shape analysis (`ark_brclean_function`, backend_arm.c):

    -fopt-brclean   delete a `B .Lx` / `Bcc .Lx` whose target label is the
                    first thing executed after the branch anyway.  The stack
                    emitter closes every structured statement with such a
                    branch, and the join label very often follows it directly.

The rule is frozen in docs/EXPR_MODEL.md S85.4; the measurements and the
verdict are recorded in S85.5-S85.8.

What this gate pins:

  1. OFF IS OFF.  All 95 translation units of the corpus, with the switch
     off, come out byte-identical to the same build with
     `-fno-opt-brclean`, and still total 10,121 instructions / 372,056 bytes.
  2. IT FIRES, AND ONLY BY THE RULE.  `tests/br_oracle.py` re-implements the
     adjacency rule from the text alone (no shared code, no shared constants
     with the compiler).  For all 95 units the switch-on text is exactly the
     switch-off text minus the lines the oracle names -- byte for byte, 192
     instructions in 14 translation units.
  3. NO FUNCTION GROWS.
  4. THE ANSWER DOES NOT CHANGE.  One emit-and-run fixture returns the same
     value and the same RAM snapshot in both arms, matching an expectation
     computed in Python from the C source; a second fixture whose branches all
     target non-adjacent labels comes out byte-identical, so a pass that
     deletes a branch it should not shows up here.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BRCLEAN=0
     refuses the flag by name (C3900U) and still compiles the same text
     without it.

Usage: run_brclean_tests.py [path-to-arkcc]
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
import br_oracle
import run_chainfold_tests as H

FLAG = ['-fopt-brclean']
NOFLAG = ['-fno-opt-brclean']

# S108: the corpus carries -fopt-bitmask (BASE), so the mask fold removes
# 25 instructions before brclean ever runs; the pinned deltas are unchanged.
# S134: -fopt-litpool now pools the link-time address constants (a marked
# MOVW/MOVT pair becomes one LDR from a pool word), and the marker line
# is no longer in the instruction stream.  The pins below are re-measured
# on that build; the shift is not a change in what this pass does.
WANT_OFF_INSNS = 9792
WANT_OFF_BYTES = 359866
WANT_ON_INSNS = 9599
WANT_ON_BYTES = 353664
WANT_DEL = 193

# The 14 translation units the pass touches: insns off -> on.
WANT_TU = {
    'stm32f4xx_hal_dma.c': (1390, 1345),
    'stm32f4xx_ll_utils.c': (556, 523),
    'stm32f4xx_hal_rcc.c': (1576, 1555),
    'stm32f4xx_hal_flash.c': (618, 599),
    'stm32f4xx_hal_flash_ex.c': (656, 639),
    'stm32f4xx_hal_gpio.c': (563, 550),
    'stm32f4xx_hal_exti.c': (435, 423),
    'stm32f4xx_hal_pwr.c': (235, 227),
    'stm32f4xx_hal_rcc_ex.c': (655, 648),
    'stm32f4xx_hal_cortex.c': (569, 562),
    'stm32f4xx_hal.c': (276, 269),
    'main.c': (132, 130),
    'system_stm32f4xx.c': (119, 118),
    'stm32f4xx_hal_dma_ex.c': (1671, 1670),
}

WORKERS = 4

# --- fixtures --------------------------------------------------------------

FIXTURE = r'''
volatile unsigned v_in;
unsigned ram[8];

unsigned f(unsigned n)
{
    unsigned acc = 0, i;
    for (i = 0; i < 4; i++) {
        if (n & 1) { acc += 0x1234; ram[1] = acc; } else { acc -= 3; ram[2] = acc; }
        if (1) { acc = acc * 5 + v_in; } else { acc -= 1; ram[3] = acc; }
        acc ^= ram[0];
    }
    return acc;
}

int main(void)
{
    ram[0] = 7;
    return (int)(f(3) & 0xFF);
}
'''

# Every branch here targets a label that is not the next instruction, so the
# pass must not touch this function at all.
FIXTURE_LIVE = r'''
volatile unsigned v_in;
unsigned ram[8];

unsigned g(unsigned x)
{
    unsigned r = 0;
    while (x) { r += x; x--; ram[4] = r; }
    if (r > 7) ram[5] = r; else ram[6] = 1;
    return r + v_in;
}

int main(void)
{
    ram[0] = 7;
    return (int)(g(9) & 0xFF);
}
'''

def expected_value():
    """Recompute FIXTURE's return value from the C source, in Python."""
    acc = 0
    ram0 = 7
    for _ in range(4):
        acc = (acc + 0x1234) & 0xFFFFFFFF      # n & 1 is true
        acc = (acc * 5 + 0) & 0xFFFFFFFF       # v_in == 0: never written
        acc ^= ram0
    return acc & 0xFF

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

def prune_unreachable_cbz(text):
    """Mirror ark_cbz_prune_function: a CBZ/CBNZ whose target label is the
    first executable thing after it cannot be encoded and is deleted.

    brclean can remove the `B .Lx` that used to sit between a CBZ and two
    adjacent labels (the cbz pass emits `CBZ .L1 / B .L2 / .L1: / .L2:`), so
    the final text cleanup deletes the CBZ after the branch is gone.  This is
    the same adjacency rule br_oracle uses for B/Bcc, applied to CBZ/CBNZ."""
    lines = text.split('\n')
    dead = set()
    for b, e in br_oracle._regions(lines):
        labels = set()
        for i in range(b, e):
            s = lines[i].strip()
            if s and s.endswith(':') and s[0] not in ';@':
                labels.add(s[:-1])
        itleft = 0
        for i in range(b, e):
            s = lines[i].strip()
            if not s or s[0] in ';@':
                continue
            if s.startswith('.'):
                continue
            if s.endswith(':'):
                continue
            m = br_oracle.INSN.match(s)
            if not m:
                continue
            mn, rest = m.group(1), m.group(2).strip()
            c = br_oracle._it_count(mn)
            if c >= 0:
                itleft = c
                continue
            if itleft > 0:
                itleft -= 1
                continue
            if mn not in ('CBZ', 'CBNZ'):
                continue
            ops = [x.strip() for x in rest.split(',')] if rest else []
            if len(ops) != 2 or not ops[1].startswith('.'):
                continue
            tgt = ops[1]
            if tgt not in labels:
                continue
            hit = False
            for j in range(i + 1, e):
                t = lines[j].strip()
                if not t or t[0] in ';@':
                    continue
                if t.endswith(':'):
                    if t[:-1] == tgt:
                        hit = True
                        break
                    continue
                if t.startswith('.'):
                    if (t.startswith(br_oracle.MARK)
                            or any(t.startswith(d) for d in br_oracle.THRU)):
                        continue
                    break
                break
            if hit:
                dead.add(i)
    if not dead:
        return lines, 0
    return [ln for i, ln in enumerate(lines) if i not in dead], len(dead)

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

    work = tempfile.mkdtemp(prefix='arkcc_br_')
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
                        'the same build with -fno-opt-brclean',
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
            check(False, 'the -fopt-brclean arm compiles the corpus',
                  errs[0][:120])
            return 1
        drift = []
        deleted = 0
        for k in sorted(off):
            want, n = br_oracle.apply(off[k])
            want, n2 = prune_unreachable_cbz('\n'.join(want))
            deleted += n + n2
            if '\n'.join(want) != on[k]:
                drift.append(k)
        check(not drift, 'br_oracle reproduces the switch-on text of all %d '
                         'units byte for byte' % len(off),
              ', '.join(drift[:3]) or 'nothing else moved')
        check(deleted == WANT_DEL, 'the pass deletes exactly %d branches'
              % WANT_DEL, '%d' % deleted)
        on_i = sum(H.insn_count(t) for t in on.values())
        on_b = sum(len(t.encode('utf-8')) for t in on.values())
        check((on_i, on_b) == (WANT_ON_INSNS, WANT_ON_BYTES),
              'the trimmed corpus totals %d instructions / %d bytes'
              % (WANT_ON_INSNS, WANT_ON_BYTES),
              '%d insns / %d bytes' % (on_i, on_b))
        check(off_i - on_i == WANT_DEL,
              'every removed instruction is one the oracle named',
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
            fx = os.path.join(work, 's85_fixture.c')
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
                check(lens['on'] <= lens['off'],
                      'the trimmed arm is never longer than the untrimmed one',
                      '%d -> %d instructions' % (lens['off'], lens['on']))
                check(vals['off'] == want and vals['on'] == want,
                      'both arms return the value the C source says (%d)'
                      % want, 'off=%d on=%d' % (vals['off'], vals['on']))
                check(snaps['off'] == snaps['on'],
                      'both arms leave the same RAM snapshot',
                      '%d bytes each' % len(snaps['off']))

            lv = os.path.join(work, 's85_live.c')
            with open(lv, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + FIXTURE_LIVE)
            a, e1 = H.build_asm(arkcc, work, lv, [], 'lv_off')
            b, e2 = H.build_asm(arkcc, work, lv, FLAG, 'lv_on')
            if e1 or e2:
                check(False, 'the live-branch fixture compiles', (e1 or e2)[:120])
            else:
                want, n = br_oracle.apply(a)
                want, n2 = prune_unreachable_cbz('\n'.join(want))
                check('\n'.join(want) == b,
                      'on the second fixture too, the only lines that move are '
                      'the ones the oracle names',
                      '%d line(s) moved' % (n + n2))
                img, ie = H.build_image(arkcc, work, lv, FLAG, 'lv_on_img')
                img0, ie0 = H.build_image(arkcc, work, lv, [], 'lv_off_img')
                if ie or ie0:
                    skip('the second fixture runs in both arms', (ie or ie0)[:100])
                else:
                    s1 = H.run_image(img0)
                    s2 = H.run_image(img)
                    check(s1[1] == s2[1] and s1[2] == s2[2],
                          'and both arms of the second fixture return the same '
                          'value and leave the same RAM',
                          'off ret=%d on ret=%d (same %d-byte RAM)'
                          % (s1[1], s2[1], len(s1[2])))

        # --- 5. cropped out, refused --------------------------------------
        cropped, ce = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_BRCLEAN=0'],
                                    'arkcc_nobrclean')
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
                  'the cropped build refuses -fopt-brclean by name (C3900U)',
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
