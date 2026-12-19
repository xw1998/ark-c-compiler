#!/usr/bin/env python3
"""Gate for -fopt-guardarm (S198, docs/S198GUARDARM.md).

`-fopt-guardarm` is an opt-in TU-level text pass over the finished Thumb
assembly of a translation unit, run after `-fopt-guardfold`.  It folds
always-taken guard branches (a BNE/CBNZ whose comparison the incoming
bounds/constant dataflow proves can never fall through): rule R1 removes an
unreachable dead arm, rule R2 reverses a shared-arm guard onto the other
arm, and rule R3 turns a proven-taken CMP+BNE into a plain B, dropping the
CMP.  All rules only remove instruction lines, rewrite a branch in place,
or fold CMP+BNE into B; labels, directives, functions and label sets are
untouched.

What this gate pins (the frozen S198 admission numbers, docs/S198GUARDARM.md):

  1. OFF IS OFF.  All 95 corpus units on the S197 ON arm
     (MF.BASE_ARGS + -fopt-microfold -fopt-guardfold) are byte-identical in
     -c code bytes and -S text with and without `-fno-opt-guardarm`; the off
     totals are the pinned S197 figures 5,335 instructions / 13,324 code
     bytes / 231,033 text bytes.
  2. WHAT IT IS WORTH.  With -fopt-guardarm the corpus moves to
     5,242 instructions / 13,136 code bytes / 229,107 text bytes
     (-188 B, -1.411%); no unit grows; 1 unit changes code bytes
     (stm32f4xx_hal_dma_ex.c 1,804 -> 1,616 B) and every unit keeps its
     function set and label set.  -188 B is 12 B SHORT of the frozen 200 B
     admission bar; the bar is not relaxed and the switch stays opt-in, off
     by default.  13,136 B is 0.9437x armcc's 13,920 B (784 B below).
  3. TEXT SHAPE (as recorded in S198GUARDARM.md section 5).  In
     stm32f4xx_hal_dma_ex.c only: 42 CMP + 42 BNE + 2 LDR + 3 B + 1 MOV
     deleted (R1 dead arms and R2/R3 guards), 35 BEQ -> BNE and 4 CBZ -> CBNZ
     rewrites (R2), and 3 CMP+BNE -> B folds (R3; counted as del:CMP +
     rew:BNE->B); no line is added; no label, directive or function is
     removed, renamed or added; no unit grows in code bytes or instruction
     count.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover the R1 dead-arm
     fold (including a dead arm whose fallthrough carries a label), the R2
     shared-arm reversal and the R3 always-taken B fold, plus negatives
     (guard range covers the compare, no guard, signed guard, the S197 CBZ
     positive) where text is byte-identical; both arms return the same
     value, 512-byte SRAM snapshot and sp, and the on arm's code is never
     larger.  Natural-C fixture gaps are recorded by name below, not faked.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_GUARDARM=0
     refuses `-fopt-guardarm` by name (C3900U) and still writes the same
     text and object as the full build when the flag is absent.

Usage: run_guardarm_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF
import run_microfold_tests as MF
import run_guardfold_tests as G

FLAG = '-fopt-guardarm'
NOFLAG = '-fno-opt-guardarm'

# OFF arm = S197 ON arm.
BASE_ARGS = G.BASE_ARGS + [G.FLAG]

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5335, 13324, 231033)
# With -fopt-guardarm.
ON_PIN = (5242, 13136, 229107)
# Frozen admission bar; S198 is 12 B short of it (reported, not relaxed).
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9437           # round(on * 10000 / 13920) = 0.9437x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma_ex.c':         (1804, 1616),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal_dma_ex.c':         (43000, 41074,
        '7b81778b78d4860e69b1e3ab805d27a62ef068448c05cb4ddab045b1db8ec76c',
        'db1b30c0c8c73629102412e29bac30404e59ff5eb4127a7c2136bc9a812e8351'),
}

# Per-unit line-multiset shape pins.
#  - del:CMP 45 = 42 deleted CMP lines + 3 R3 CMP folds; del:BNE 42 (R1+R2).
#  - rew:BNE->B 3 = the R3 CMP+BNE -> B folds.
SHAPE_PINS = {
    'stm32f4xx_hal_dma_ex.c': {
        'del:CMP': 45, 'del:BNE': 42, 'del:LDR': 2, 'del:B': 3,
        'del:MOV': 1, 'rew:BEQ->BNE': 35, 'rew:CBZ->CBNZ': 4,
        'rew:BNE->B': 3,
    },
}
SHAPE_TOTAL = SHAPE_PINS['stm32f4xx_hal_dma_ex.c']

# --- fixtures --------------------------------------------------------------

# Natural-C positive for R1 (dead arm fold): under `v <= 0x40026070`, the
# equality 0x40026410 is impossible, so the CMP+BNE guard is always taken and
# its dead arm (MOV+B) is removed with it.
R1_POS_FIXTURE = r"""
__attribute__((noinline)) unsigned pick(unsigned v)
{
    unsigned r = 4u;
    if (v <= 0x40026070u) {
        if (v == 0x40026410u) r = 0x10u;
        else r = 0x20u;
    } else {
        r = 0x30u;
    }
    ga[8] = r;
    return r;
}
int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    ga[0] = 0x40026010u; ga[1] = 0x40026070u;
    ga[2] = 0x40026000u; ga[3] = 0x40027000u;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(ga[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

# Natural-C positive for R1 with a tighter bound: the fallthrough arm carries
# the branch target label (.L_pick_2).  The dead arm folds but the label line
# must stay in place (label set is unchanged by the pass).
R1_LABEL_FIXTURE = R1_POS_FIXTURE.replace('0x40026070u', '0x40026028u')

# Shared 12-way DMA-style flag chain used by the R2 / R3 fixtures.
_CHAIN = r"""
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
"""

# Natural-C positive for R2 (shared-arm reversal, two sites) plus one R3 site:
# under `v <= 0x4002606f` the branch guards on the shared arms are always
# taken; two of them are reversed onto the other arm (BEQ -> BNE to the shared
# label, dropping CMP+BNE) and one proven-taken CMP+BNE becomes B.
R2_POS_FIXTURE = _CHAIN + r"""
__attribute__((noinline)) unsigned pick(unsigned v)
{
    unsigned r;
    if (v <= 0x4002606fu) r = GETFLAG(v);
    else r = GETFLAG(v);
    ga[8] = r;
    return r;
}
int main(void)
{
    unsigned i, k = 0u, acc = 0u;
    ga[0] = 0x40026010u; ga[1] = 0x40026070u;
    ga[2] = 0x40026410u; ga[3] = 0x400264a0u;
    for (i = 0u; i < 8u; i++) {
        acc = acc * 31u + pick(ga[k]);
        if (++k == 4u) k = 0u;
    }
    return (int)(acc & 0xFFu);
}
"""

# Negative fixtures: adding -fopt-guardarm must leave the -fopt-guardfold
# text byte-identical.
NEG_FIXTURES = (
    ('rangeneg', G.RANGE_NEG_FIXTURE),
    ('noguard', G.NOGUARD_NEG_FIXTURE),
    ('signedneg', G.SIGNED_NEG_FIXTURE),
    ('cbzpos', G.CBZ_POS_FIXTURE),
)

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

def shape_of(off_text, on_text):
    """Line-sequence classifier for the S198 ON/OFF diff.

    Allowed: delete instruction lines (CMP/BNE/LDR/MOV/B), 1->1 rewrite
    BEQ -> BNE or CBZ -> CBNZ (target may move for R2), and 2->1 fold
    CMP + BNE -> B (R3, same target).  Anything added, a non-instruction
    removed/rewritten, or an unexpected mnemonic is a shape violation.
    A rewritten branch target (R2) must name a label whose BNE was deleted.
    """
    a, b = off_text.splitlines(), on_text.splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    bad = []
    cnt = Counter()
    new_targets, del_bne_targets = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        if tag == 'insert':
            bad.append('added line %r' % b[j1])
            continue
        if tag == 'replace':
            dl, dr = i2 - i1, j2 - j1
            if dl == 1 and dr == 1:
                mo, mn = ins(a[i1]), ins(b[j1])
                if mo is None or mn is None:
                    bad.append('non-instruction replace %r -> %r' %
                               (a[i1], b[j1]))
                    continue
                (m0, r0), (m1, r1) = mo, mn
                o0, o1 = ops_of(r0), ops_of(r1)
                if (m0 == 'BEQ' and m1 == 'BNE' and len(o0) == len(o1) == 1
                        and o0[0].startswith('.L') and o1[0].startswith('.L')):
                    cnt['rew:BEQ->BNE'] += 1
                    new_targets.append(o1[0])
                elif (m0 == 'CBZ' and m1 == 'CBNZ' and len(o0) == len(o1) == 2
                        and o0[0] == o1[0] and o0[1].startswith('.L')
                        and o1[1].startswith('.L')):
                    cnt['rew:CBZ->CBNZ'] += 1
                    new_targets.append(o1[1])
                else:
                    bad.append('unexpected replace %r -> %r' %
                               (a[i1], b[j1]))
            elif dl == 2 and dr == 1:
                p0, p1, p2 = ins(a[i1]), ins(a[i1 + 1]), ins(b[j1])
                if (p0 and p1 and p2 and p0[0] == 'CMP' and
                        p1[0] == 'BNE' and p2[0] == 'B' and
                        ops_of(p1[1]) == ops_of(p2[1]) and
                        len(ops_of(p2[1])) == 1 and
                        ops_of(p2[1])[0].startswith('.L')):
                    cnt['del:CMP'] += 1
                    cnt['rew:BNE->B'] += 1
                else:
                    bad.append('unexpected 2->1 replace %r -> %r' %
                               (a[i1:i2], b[j1]))
            else:
                bad.append('unexpected replace %d->%d lines' % (dl, dr))
            continue
        # delete
        for ln in a[i1:i2]:
            m = ins(ln)
            if m is None:
                bad.append('removed non-instruction %r' % ln)
                continue
            mn, rest = m
            ops = ops_of(rest)
            cnt['del:' + mn] += 1
            if mn == 'BNE':
                if len(ops) == 1 and ops[0].startswith('.L'):
                    del_bne_targets.append(ops[0])
                else:
                    bad.append('removed bad BNE %r' % ln)
            elif mn in ('CMP', 'LDR', 'MOV', 'B'):
                if mn == 'CMP' and not (len(ops) == 2 and
                                        (ops[1].startswith('#') or
                                         ops[1].startswith('r'))):
                    bad.append('removed bad CMP %r' % ln)
            else:
                bad.append('removed unexpected op %r' % ln)
    if Counter(new_targets) - Counter(del_bne_targets):
        bad.append('rewritten target without matching deleted BNE: %r' %
                   list((Counter(new_targets) - Counter(del_bne_targets))))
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

    work = tempfile.mkdtemp(prefix='arkcc_guardarm_')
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
        check(not diff, 'off is off: -fno-opt-guardarm is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-guardarm text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S197 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 188 bytes',
              '-%d bytes (%.3f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch is 12 B short of the frozen 200 B bar (reported, '
              'bar not relaxed; opt-in, off by default)',
              '-%d B < %d B (%d B short)' % (saved, BAR, BAR - saved))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9437x armcc 13,920 B (784 B below)',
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
              ', '.join(bad[:3]) if bad else '1 unit, total -188 B')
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
              'the changed unit matches the recorded S198 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'R1/R2/R3 deletions, branch reversals and CMP+BNE->B folds')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire',
              'delCMP=%d delBNE=%d rewBEQ=%d rewCBZ=%d rewB=%d' %
              (tot['del:CMP'], tot['del:BNE'], tot['rew:BEQ->BNE'],
               tot['rew:CBZ->CBNZ'], tot['rew:BNE->B']))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'r1pos', R1_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R1 dead-arm positive fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                ok = (not bad and cnt['del:CMP'] == 1 and
                      cnt['del:BNE'] == 1 and cnt['del:MOV'] == 1 and
                      cnt['del:B'] == 1)
                check(ok, 'the R1 positive fixture deletes the dead arm and '
                      'its CMP+BNE guard',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r1label', R1_LABEL_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R1 labelled-fallthrough fixture builds',
                      got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                ok = (not bad and cnt['del:CMP'] == 1 and
                      cnt['del:BNE'] == 1 and cnt['del:MOV'] == 1 and
                      cnt['del:B'] == 1 and
                      labels_of(got['off']['text']) ==
                      labels_of(got['on']['text']) and
                      labels_of(got['on']['text']))
                check(ok, 'the R1 labelled-fallthrough fixture keeps every '
                      'label while folding the dead arm',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R1 labelled-fallthrough fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r2pos', R2_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R2/R3 shared-arm positive fixture builds',
                      got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                ok = (not bad and cnt['rew:BEQ->BNE'] == 2 and
                      cnt['rew:BNE->B'] == 1 and cnt['del:CMP'] == 3 and
                      cnt['del:BNE'] == 2)
                check(ok, 'the R2/R3 positive fixture reverses the 2 shared '
                      'arms (BEQ -> BNE) and folds the 1 always-taken '
                      'CMP+BNE into B',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R2/R3 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r3pos', G.BEQ_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R3 always-taken positive fixture builds',
                      got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                ok = (not bad and cnt['rew:BNE->B'] == 3 and
                      cnt['del:CMP'] == 3 and cnt['del:BNE'] == 0)
                check(ok, 'the R3 positive fixture folds the 3 proven-taken '
                      'CMP+BNE guards into B',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R3 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            for fname, body in NEG_FIXTURES:
                got = run_fixture(arkcc, work, fname, body)
                if isinstance(got, str):
                    check(False, 'the %s negative fixture builds' % fname,
                          got)
                else:
                    check(got['off']['text'] == got['on']['text'],
                          'the %s negative fixture is byte-identical in text'
                          % fname,
                          'text %d chars unchanged' %
                          len(got['on']['text']))
                    check(same_run(got),
                          'the %s negative fixture returns the same answer'
                          % fname,
                          'value %d, 512 B snapshot and sp identical' %
                          got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            for rname, why in (
                ('R2 CBZ->CBNZ shared-arm reversal fixture',
                 'natural C under the frozen pipeline only produces the CBZ '
                 'form for the S197 guard-pruned shape (cbzpos above, which '
                 'stays byte-identical here); the 4 corpus CBZ->CBNZ '
                 'reversals in stm32f4xx_hal_dma_ex.c are pinned in check 3'),
                ('CBNZ guard always taken fixture',
                 'natural C under the frozen pipeline does not emit a CBNZ '
                 'guard in the corpus shape; the CBNZ form shares the R3 '
                 'rewriter and is exercised by the corpus pins'),
                ('dead arm kept when the fallthrough block starts with a '
                 'flag reader',
                 'natural C always emits a CMP before a conditional branch, '
                 'so a fallthrough block whose first instruction reads the '
                 'old flags was not produced; the safety guard is exercised '
                 'by the corpus shape (all 93 deleted lines pass it)'),
            ):
                skip('the %s' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_GUARDARM=0'], 'arkcc_noguardarm')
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
                  'the cropped build refuses -fopt-guardarm by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-guardarm')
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
