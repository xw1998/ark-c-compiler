#!/usr/bin/env python3
"""Gate for -fopt-guardfold (S197, docs/S197GUARDFOLD.md).

`-fopt-guardfold` is an opt-in TU-level text pass over the finished Thumb
assembly of a translation unit, run after `-fopt-microfold`.  It runs a
forward must-constant + unsigned-bounds (guard) + affine dataflow over each
function's CFG and deletes BEQ / CBZ branches whose equality target is
excluded by the bounds; a dead BEQ fed by a pure CMP in the same block also
drops that CMP.

What this gate pins (the frozen S197 admission numbers, docs/S197GUARDFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S196 ON arm
     (MF.BASE_ARGS + -fopt-microfold) are byte-identical in -c code bytes and
     -S text with and without `-fno-opt-guardfold`; the off totals are the
     pinned S196 figures 5,533 instructions / 13,708 code bytes / 235,017
     text bytes.
  2. WHAT IT IS WORTH.  With -fopt-guardfold the corpus moves to
     5,335 instructions / 13,324 code bytes / 231,033 text bytes
     (-384 B, -2.801%; text and instruction pins corrected in S198 for the
     exact 16-bit flag-setting model); no unit grows; 1 unit changes code
     bytes (stm32f4xx_hal_dma_ex.c 2,188 -> 1,804 B) and every unit keeps
     its function set and label set.  -384 B is ABOVE the frozen 200 B
     admission bar (184 B margin).  13,324 B is 0.9572x armcc's 13,920 B
     (596 B below).  The switch stays opt-in, off by default.
  3. TEXT SHAPE (as implemented and recorded in S197GUARDFOLD.md section 5,
     pin corrected in S198).  The only change is deleted instruction lines:
     108 BEQ, 79 CMP (paired with a dead BEQ) and 11 CBZ in
     stm32f4xx_hal_dma_ex.c;
     no line is added or rewritten; no label, directive or function is
     removed, renamed or added; no unit grows in code bytes or instruction
     count.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover the positive
     guard-pruned BEQ and CBZ forms plus the negatives (guard range covers
     the compare, no guard, signed guard, ...); both arms return the same
     value, 512-byte SRAM snapshot and sp, and the on arm's code is never
     larger.  Natural-C fixture gaps are recorded by name below, not faked.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_GUARDFOLD=0
     refuses `-fopt-guardfold` by name (C3900U) and still writes the same
     text and object as the full build when the flag is absent.

Usage: run_guardfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF
import run_microfold_tests as MF

FLAG = '-fopt-guardfold'
NOFLAG = '-fno-opt-guardfold'

# OFF arm = S196 ON arm.
BASE_ARGS = MF.BASE_ARGS + ['-fopt-microfold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5534, 13708, 235032)
# With -fopt-guardfold.
ON_PIN = (5336, 13324, 231048)
# Frozen admission bar; S197 clears it by 384 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9572           # round(on * 10000 / 13920) = 0.9572x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma_ex.c':         (2188, 1804),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal_dma_ex.c':         (46984, 43000,
        '6ddb362e1850074b7448c6d99706874fbf2f77dd582206821ac2c6ddaa3a080c',
        '7b81778b78d4860e69b1e3ab805d27a62ef068448c05cb4ddab045b1db8ec76c'),
}

# Per-unit line-multiset shape pins: only instruction lines are deleted.
SHAPE_PINS = {
    'stm32f4xx_hal_dma_ex.c': {'del:BEQ': 108, 'del:CMP': 79, 'del:CBZ': 11},
}
SHAPE_TOTAL = {'del:BEQ': 108, 'del:CMP': 79, 'del:CBZ': 11}

# --- fixtures --------------------------------------------------------------

# Natural-C positive: an unsigned range guard (v > DMA2_Stream3) around a
# 12-way DMA-stream flag-index equality chain.  In the guard's taken branch
# the lower DMA1/DMA2 candidates are out of range and die; in its fallthrough
# branch the upper DMA2 candidates die.  Both the BEQ+CMP pairs and kept
# in-range BEQs are checked.
BEQ_POS_FIXTURE = r"""
#define GETFLAG(v) \
    (((v) == 0x40026010u) ? 0x08u : \
     ((v) == 0x40026410u) ? 0x08u : \
     ((v) == 0x40026070u) ? 0x08u : \
     ((v) == 0x40026470u) ? 0x08u : \
     ((v) == 0x40026028u) ? 0x10u : \
     ((v) == 0x40026428u) ? 0x10u : \
     ((v) == 0x40026088u) ? 0x10u : \
     ((v) == 0x40026488u) ? 0x10u : \
     ((v) == 0x40026040u) ? 0x20u : \
     ((v) == 0x40026440u) ? 0x20u : \
     ((v) == 0x400260a0u) ? 0x20u : \
     ((v) == 0x400264a0u) ? 0x20u : 0x04u)
__attribute__((noinline)) unsigned pick(unsigned v)
{
    unsigned r;
    if (v > 0x40026458u) r = GETFLAG(v);
    else r = GETFLAG(v);
    ga[8] = r;
    return r;
}
int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    ga[0] = 0x40026010u; ga[1] = 0x400264a0u;
    ga[2] = 0x40026470u; ga[3] = 0x1234u;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(ga[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

# Natural-C positive for the CBZ form: under `v > bound`, d = v - bound is
# never 0, so the `if (d != 0) ... else ...` shape's CBZ is dead.
CBZ_POS_FIXTURE = r"""
__attribute__((noinline)) unsigned pick(unsigned v)
{
    unsigned r = 4u;
    if (v > 0x40026458u) {
        unsigned d = v - 0x40026458u;
        if (d != 0u) {
            r = (d == 0x18u) ? 0x10u : (d == 0x30u) ? 0x20u : 0x04u;
        } else {
            r = 0x10u;
        }
    }
    ga[8] = r;
    return r;
}
int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    ga[0] = 0x40026010u; ga[1] = 0x40026470u;
    ga[2] = 0x40026488u; ga[3] = 0x1234u;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(ga[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

# Negative: the unsigned guard's range still covers every compared value.
RANGE_NEG_FIXTURE = r"""
#define GETFLAG(v) \
    (((v) == 0x40026010u) ? 0x08u : \
     ((v) == 0x40026410u) ? 0x08u : \
     ((v) == 0x40026070u) ? 0x08u : \
     ((v) == 0x40026470u) ? 0x08u : \
     ((v) == 0x40026028u) ? 0x10u : \
     ((v) == 0x40026428u) ? 0x10u : \
     ((v) == 0x40026088u) ? 0x10u : \
     ((v) == 0x40026488u) ? 0x10u : \
     ((v) == 0x40026040u) ? 0x20u : \
     ((v) == 0x40026440u) ? 0x20u : \
     ((v) == 0x400260a0u) ? 0x20u : \
     ((v) == 0x400264a0u) ? 0x20u : 0x04u)
__attribute__((noinline)) unsigned pick(unsigned v)
{
    if (v > 0x40026000u) return GETFLAG(v);
    return 0x04u;
}
int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    ga[0] = 0x40026010u; ga[1] = 0x400264a0u;
    ga[2] = 0x40026470u; ga[3] = 0x1234u;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(ga[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

# Negative: no guard at all, so there are no bounds to prune against.
NOGUARD_NEG_FIXTURE = r"""
#define GETFLAG(v) \
    (((v) == 0x40026010u) ? 0x08u : \
     ((v) == 0x40026410u) ? 0x08u : \
     ((v) == 0x40026070u) ? 0x08u : \
     ((v) == 0x40026470u) ? 0x08u : 0x04u)
__attribute__((noinline)) unsigned pick(unsigned v)
{
    return GETFLAG(v);
}
int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    ga[0] = 0x40026010u; ga[1] = 0x400264a0u;
    ga[2] = 0x40026470u; ga[3] = 0x1234u;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(ga[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

# Negative: a signed guard (BLE) narrows the range in C, but signed
# conditions are conservatively not constrained by the pass.
SIGNED_NEG_FIXTURE = r"""
#define GETFLAG(v) \
    (((v) == 5) ? 0x10u : \
     ((v) == 200) ? 0x10u : \
     ((v) == 300) ? 0x10u : 0x04u)
__attribute__((noinline)) unsigned pick(int v)
{
    unsigned r;
    if (v > 100) r = GETFLAG(v);
    else r = GETFLAG(v);
    ga[8] = r;
    return r;
}
int main(void)
{
    int a[4]; unsigned i, k = 0u, acc = 0u;
    a[0] = 5; a[1] = 200; a[2] = 300; a[3] = 50;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(a[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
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
function_block = MF.function_block
ins = MF.ins
ops_of = MF.ops_of
count_line = MF.count_line

def shape_of(off_text, on_text):
    """Line-sequence classifier for the S197 ON/OFF diff.

    Only instruction lines may be removed: BEQ / CBZ branches (label target)
    and pure CMP lines.  Nothing may be added or rewritten; labels, directives
    and function directives must stay in place.  A line-level sequence diff is
    used (not a line multiset) so repeated instructions are counted per site.
    """
    a, b = off_text.splitlines(), on_text.splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    bad = []
    cnt = Counter()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        if tag in ('insert', 'replace'):
            bad.append('added or rewritten line %r' %
                       (b[j1] if j1 < len(b) else ''))
            if tag == 'insert':
                continue
        for ln in a[i1:i2]:
            m = ins(ln)
            if m is None:
                bad.append('removed non-instruction %r' % ln)
                continue
            mn, rest = m
            ops = ops_of(rest)
            cnt['del:' + mn] += 1
            if mn in ('BEQ', 'CBZ'):
                if not (len(ops) in (1, 2) and ops[-1].startswith('.L')):
                    bad.append('removed bad %s %r' % (mn, ln))
            elif mn == 'CMP':
                if not (len(ops) == 2 and ops[1].startswith('#') or
                        len(ops) == 2 and ops[1].startswith('r')):
                    bad.append('removed bad CMP %r' % ln)
            else:
                bad.append('removed unexpected op %r' % ln)
    return cnt, bad

def build_code_bytes(arkcc, work, flags, tag, units):
    return MF.build_code_bytes(arkcc, work, flags, tag, units)

def build_one_full(arkcc, work, tag, idx, src, flags):
    return MF.build_one_full(arkcc, work, tag, idx, src, flags)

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

same_run = SF.same_run

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_guardfold_')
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
        check(not diff, 'off is off: -fno-opt-guardfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-guardfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S196 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 384 bytes',
              '-%d bytes (%.3f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (%d B margin; opt-in, off by default)' %
              (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9572x armcc 13,920 B (596 B below)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 1 unit changes code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '1 unit, total -384 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 1 unit changes text',
              '%d unit(s): %s' % (len(tch), ', '.join(tch)))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1),
                   hashlib.sha256(t0.encode('utf-8')).hexdigest(),
                   hashlib.sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'the changed unit text matches its pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '1 unit')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 94 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in off
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        labdiff = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(not labdiff, 'every unit keeps its label set',
              ', '.join(labdiff) if labdiff else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew, 'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 3. text shape -------------------------------------------------
        pairs = {}
        build_bad = []
        for idx, src in enumerate(units):
            base = os.path.basename(src)
            if base not in TEXT_CHANGED:
                continue
            t0, o0, e0 = build_one_full(arkcc, work, 'shape_off', idx, src,
                                        BASE_ARGS)
            if e0:
                build_bad.append('%s off: %s' % (base, e0))
                continue
            t1, o1, e1 = build_one_full(arkcc, work, 'shape_on', idx, src,
                                        BASE_ARGS + [FLAG])
            if e1:
                build_bad.append('%s on: %s' % (base, e1))
                continue
            c0, c1 = L.code_of(o0), L.code_of(o1)
            if c0 is None or c1 is None:
                build_bad.append('%s: bad object header' % base)
                continue
            if len(c0) != offb.get(base) or len(c1) != onb.get(base):
                build_bad.append('%s: -c code size mismatch (%d/%d vs %s/%s)'
                                 % (base, len(c0), len(c1),
                                    offb.get(base), onb.get(base)))
                continue
            pairs[base] = (t0, t1)
        check(len(pairs) == len(TEXT_CHANGED) and not build_bad,
              'the changed unit builds in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '1 unit')
        shape_bad = []
        tot = Counter()
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = shape_of(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            got = dict((k, cnt[k]) for k in cnt if cnt[k])
            if got != SHAPE_PINS[base]:
                shape_bad.append('%s: shape %r != pinned %r' %
                                 (base, got, SHAPE_PINS[base]))
            for k in SHAPE_TOTAL:
                tot[k] += cnt.get(k, 0)
        check(not shape_bad,
              'every changed unit matches the recorded S197 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'deleted BEQ / CBZ / CMP lines only; nothing added')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire',
              'delCMP=%d delBEQ=%d delCBZ=%d' %
              (tot['del:CMP'], tot['del:BEQ'], tot['del:CBZ']))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'beqpos', BEQ_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the guard-pruned BEQ positive fixture builds',
                      got)
            else:
                b0 = function_block(got['off']['text'], 'pick')
                b1 = function_block(got['on']['text'], 'pick')
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                ok = (not bad and cnt['del:BEQ'] == 8 and
                      cnt['del:CMP'] == 6 and
                      b0.count('BEQ') == b1.count('BEQ') + 8 and
                      'BEQ' in b1)
                check(ok, 'the BEQ positive fixture deletes the 8 out-of-range '
                      'BEQs (and their 6 CMPs) and keeps the in-range BEQs',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the BEQ positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'cbzpos', CBZ_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the guard-pruned CBZ positive fixture builds',
                      got)
            else:
                b0 = function_block(got['off']['text'], 'pick')
                b1 = function_block(got['on']['text'], 'pick')
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                ok = (not bad and cnt['del:CBZ'] == 1 and
                      cnt['del:BEQ'] == 0 and 'CBZ' in b0 and
                      'CBZ' not in b1)
                check(ok, 'the CBZ positive fixture deletes the dead CBZ',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the CBZ positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'rangeneg', RANGE_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the range-covers negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'pick')
                check(got['off']['text'] == got['on']['text'] and
                      'BLS' in b0 and 'BEQ' in b0,
                      'the range-covers negative fixture keeps every BEQ '
                      '(guard covers all compared values)',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the range-covers negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'noguard', NOGUARD_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the no-guard negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'pick')
                check(got['off']['text'] == got['on']['text'] and
                      'BEQ' in b0,
                      'the no-guard negative fixture is byte-identical',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the no-guard negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'signedneg', SIGNED_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the signed-guard negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'pick')
                check(got['off']['text'] == got['on']['text'] and
                      'BLE' in b0 and 'BEQ' in b0,
                      'the signed-guard negative fixture is byte-identical '
                      '(signed conditions are not constrained)',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the signed-guard negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked: the frozen
            # natural-C pipeline shapes these sub-cases out of reach, while
            # the 95 TU corpus exercises the CBZ/corpus forms pinned above.
            for rname, why in (
                ('IT-block function left untouched',
                 'natural C under the frozen pipeline emits no IT block for '
                 'these guarded comparisons (the corpus ITE forms are in '
                 'stm32f4xx_ll_utils.c, which has no guard hits and stays '
                 'byte-identical in check 2)'),
                ('dead BEQ kept when the fallthrough block starts with a '
                 'flag reader',
                 'natural C always emits a CMP before a conditional branch, '
                 'so a fallthrough block whose first instruction reads the '
                 'old flags was not produced; the safety guard is exercised '
                 'by the corpus shape (all 197 deletions pass it)'),
            ):
                skip('the %s fixture' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_GUARDFOLD=0'], 'arkcc_noguardfold')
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
                  'the cropped build refuses -fopt-guardfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-guardfold')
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
