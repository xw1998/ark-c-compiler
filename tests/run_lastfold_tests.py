#!/usr/bin/env python3
"""Gate for -fopt-lastfold (S201, docs/S201LASTFOLD.md).

`-fopt-lastfold` is the S201 closing opt-in TU-level text pass over the
finished Thumb assembly, run after `-fopt-tailfold`.  It has two rules:

  E1  commutative three-register narrow: 4-byte `OP rD, rA, rD` with low
      registers rD != rA becomes the 2-byte `OP[S] rD, rA` form.  For the
      flag-setting inputs `ORR/AND/EOR/ADD` the flags must be dead
      afterwards (so the narrow form sets them harmlessly); the 4-byte
      `ORRS/ANDS/EORS/ADDS` inputs narrow to the same 2-byte form with no
      flag precondition (the narrow form still sets the same flags);
  E2  zero-register complement: 4-byte `MOV rD, #-1` (flags dead, low
      register rD) becomes 2-byte `MVN rD, rZ`, where rZ is the lowest
      low register proven to be zero at that point by a forward must-zero
      data-flow over the function CFG (entry empty, others 0xFF, only
      `MOV/MOVS rD, #0` adds a zero; rZ == rD is allowed because the MVN
      reads rZ == 0 before writing rD).

Existing labels, directives, functions and untouched lines stay byte-exact;
the pass never adds or removes a label.

What this gate pins (the frozen S201 admission numbers, docs/S201LASTFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S200 ON arm (TA.BASE_ARGS +
     -fopt-tailfold) are byte-identical in -c code bytes and -S text with
     and without `-fno-opt-lastfold`; the off totals are the pinned S200
     ON figures 5,175 instructions / 12,700 code bytes / 228,280 text
     bytes.
  2. WHAT IT IS WORTH.  With -fopt-lastfold the corpus moves to 5,175
     instructions / 12,692 code bytes / 228,272 text bytes (-8 B,
     -0.0630%); no unit grows; 2 units change code bytes and text
     (stm32f4xx_hal.c and stm32f4xx_hal_gpio.c); every unit keeps its
     function set, label set and instruction-count line set.  The switch
     saves only 8 B, 192 B SHORT of the frozen 200 B admission bar: the
     bar is NOT relaxed and the switch stays opt-in and off by default.
     12,692 B is 0.9118x armcc's 13,920 B (1,228 B below).
  3. TEXT SHAPE (as recorded in S201LASTFOLD.md section 5).  The two
     changed units only contain the E1/E2 shapes; pinned tallies are
     E1 = 2 (gpio.c) and E2 = 2 (hal.c).  S201 is the closing batch of
     the S192-S201 size-fold series; the text-level channels are
     exhausted (remaining corpus headroom is these two rules).
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover an E1
     positive (the HAL_GPIO_Init output-mode shape, 2 sites), an E2
     positive with rZ == rD and an E2 positive with rZ != rD (a
     zero-argument call-argument materialization), plus a byte-identical
     negative for E2 without a known-zero register; unreachable
     negatives are recorded by name rather than faked.  Both arms return
     the same value, sp and 512-byte SRAM snapshot, and the on arm's
     code is never larger.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_LASTFOLD=0
     refuses `-fopt-lastfold` by name (C3900U), still accepts
     `-fno-opt-lastfold`, and writes the same text and object as the full
     build when no lastfold flag is given.

Usage: run_lastfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import hashlib
import os
import re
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
import run_tailfold_tests as TA

FLAG = '-fopt-lastfold'
NOFLAG = '-fno-opt-lastfold'

# OFF arm = S200 ON arm (S199 ON + -fopt-tailfold).
BASE_ARGS = TA.BASE_ARGS + [TA.FLAG]

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5175, 12700, 228280)
# With -fopt-lastfold.
ON_PIN = (5175, 12692, 228272)
# Frozen admission bar; S201 saves 8 B, 192 B short (reported, not relaxed).
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9118           # round(on * 10000 / 13920) = 0.9118x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal.c':                (508, 504),
    'stm32f4xx_hal_gpio.c':           (880, 876),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal.c':                (9600, 9598,
        '290e66b3fa13387eca815f9ecc53c25d203b9683f1e82f7de125acae7503d94f',
        '03a563a8f5234904da23cc90a019fceef187d40f87b5b99ed693b27cd7f43990'),
    'stm32f4xx_hal_gpio.c':           (10415, 10409,
        '52bea9f4b4ea9195bfaf1e8f564962410bdd8af613c10adb12cb7482c0949811',
        'c69d87a77dad5c03d81bbb075ab703ecdbca290d6e98aaab7dc4f3e66560c209'),
}

# Per-unit line-change shape pins (see shape_of below).
SHAPE_PINS = {
    'stm32f4xx_hal.c': { 'e2': 2 },
    'stm32f4xx_hal_gpio.c': { 'e1': 2 },
}
SHAPE_TOTAL = { 'e1': 2, 'e2': 2 }

# --- fixtures --------------------------------------------------------------

# E1 positive: the HAL_GPIO_Init output-mode shape (LDR temp; BIC temp;
# UBFX/LSL; ORR rD, rA, rD; STR temp) fires E1 twice.
E1_POS_FIXTURE = TA.GPIO_POS_FIXTURE

# E2 positive with rZ == rD: `MOV r1, #0` ... `MOV r1, #-1` becomes
# `MVN r1, r1`.
E2_SELF_FIXTURE = r"""
__attribute__((noinline)) void e2b(volatile u32 *p, u32 k)
{
    u32 x = 0u;
    if (k) p[0] = x;
    p[1] = 0xFFFFFFFFu;
}
int main(void)
{
    e2b(ga, 1u);
    e2b(ga, 0u);
    return (int)(ga[0] + ga[1]);
}
"""

# E2 positive with rZ != rD: the third call argument materializes
# `MOV r2, #0` before `MOV r0, #-1`, so the fold uses r2.
E2_OTHER_FIXTURE = r"""
__attribute__((noinline)) void ext_call(u32 a, u32 b, u32 c)
{
    ga[3] = a + b + c;
}
__attribute__((noinline)) u32 e2f(u32 k)
{
    ext_call(0xFFFFFFFFu, k, 0u);
    ext_call(0xFFFFFFFFu, k ^ 1u, 0u);
    return k;
}
int main(void)
{
    return (int)e2f(5u) + (int)ga[0];
}
"""

# E2 negative: `MOV r1, #-1` and `MOV r0, #-1` appear with no zero-tracked
# low register before them, so the pass must leave the text untouched.
E2_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 e2c(volatile u32 *p, u32 k)
{
    u32 z = k & 0u;
    u32 r = 0xFFFFFFFFu;
    p[0] = r;
    p[1] = z;
    return r;
}
int main(void)
{
    return (int)e2c(ga, 9u);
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

LOW = r'r[0-7]'
RE_E1_IN = re.compile(r'^(ORR|AND|EOR|ADD|ORRS|ANDS|EORS|ADDS)\s+'
                      r'(' + LOW + r'),\s*(' + LOW + r'),\s*(' + LOW + r')$')
RE_E1_OUT = re.compile(r'^(ORRS|ANDS|EORS|ADDS)\s+'
                       r'(' + LOW + r'),\s*(' + LOW + r')$')
RE_MOVM1 = re.compile(r'^MOV\s+(' + LOW + r'),\s*#-1$')
RE_MVN = re.compile(r'^MVN\s+(' + LOW + r'),\s*(' + LOW + r')$')

def raw_labels(text):
    """All label lines as a multiset."""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and (not s.startswith('.') or s.startswith('.L')):
            out.append(s)
    return Counter(out)

def shape_of(off_text, on_text):
    """Line-sequence classifier for the S201 ON/OFF diff.

    Returns (Counter, bad).  Allowed hunks are exactly E1 and E2 as
    recorded in S201LASTFOLD.md section 1.2; anything else lands in `bad`.
    """
    C = Counter()
    bad = []
    a = off_text.splitlines()
    b = on_text.splitlines()
    try:
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                None, a, b, autojunk=False).get_opcodes():
            if tag == 'equal':
                continue
            o = [x.strip() for x in a[i1:i2]]
            p = [x.strip() for x in b[j1:j2]]
            if tag == 'replace' and len(o) == 1 and len(p) == 1:
                s0, s1 = o[0], p[0]
                # E1: OP rD, rA, rD -> OP[S] rD, rA
                m0 = RE_E1_IN.match(s0); m1 = RE_E1_OUT.match(s1)
                if m0 and m1:
                    d, a_, b_ = m0.group(2), m0.group(3), m0.group(4)
                    if b_ == d and a_ != d:
                        exp = m0.group(1) if m0.group(1).endswith('S') \
                            else m0.group(1) + 'S'
                        if m1.group(1) == exp and m1.group(2) == d \
                                and m1.group(3) == a_:
                            C['e1'] += 1
                            continue
                # E2: MOV rD, #-1 -> MVN rD, rZ
                mm0 = RE_MOVM1.match(s0); mv1 = RE_MVN.match(s1)
                if mm0 and mv1 and mm0.group(1) == mv1.group(1):
                    C['e2'] += 1
                    continue
                raise AssertionError('unknown 1->1: %r -> %r (line %d)' %
                                     (s0, s1, i1))
            raise AssertionError('unknown hunk %s %d->%d: %r -> %r' %
                                 (tag, len(o), len(p), o[:6], p[:6]))
    except AssertionError as exc:
        bad.append(str(exc))
        return C, bad
    return C, bad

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

def shape_of_dict(off_text, on_text):
    cnt, bad = shape_of(off_text, on_text)
    return dict((k, cnt[k]) for k in cnt if cnt[k]), bad

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_lastfold_')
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
        check(not diff, 'off is off: -fno-opt-lastfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-lastfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S200 ON total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 8 bytes',
              '-%d bytes (%.4f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch is 192 B short of the frozen 200 B bar (reported, '
              'bar not relaxed; opt-in, off by default)',
              '-%d B < %d B (%d B short)' % (saved, BAR, BAR - saved))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9118x armcc 13,920 B (1,228 B below)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 2 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed units move by their pinned amounts',
              ', '.join(bad[:3]) if bad else '2 units, total -8 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 2 units change text',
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
              'and sha256', ', '.join(tbad[:3]) if tbad else '2 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 93 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in off
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        labdiff = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(not labdiff, 'every unit keeps its label set',
              ', '.join(labdiff) if labdiff else '95 units')
        rawbad = []
        for k in off:
            r0, r1 = raw_labels(off[k]), raw_labels(on[k])
            if r0 != r1:
                rawbad.append(k)
        check(not rawbad,
              'no raw label line is added or removed',
              ', '.join(rawbad) if rawbad else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew,
              'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')
        insn_changed = [k for k in off
                        if H.insn_count(on[k]) != H.insn_count(off[k])]
        check(not insn_changed,
              'no unit instruction line count changes (4 B -> 2 B rewrites)',
              ', '.join(insn_changed) if insn_changed else '95 units')

        # --- 3. text shape ------------------------------------------------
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
              'the changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '2 units')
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
              'the changed units match the recorded S201 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'E1 and E2 rewrites only')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire (E1=2, E2=2)',
              ' '.join('%s=%d' % (k, tot[k]) for k in sorted(SHAPE_TOTAL)))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            def pos_fixture(name, label, body, want, cbytes=None):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    check(False, 'the %s positive fixture builds' % label, got)
                    return
                shape, bad = shape_of_dict(got['off']['text'],
                                           got['on']['text'])
                okc = True
                if cbytes is not None:
                    okc = (len(got['off']['code']), len(got['on']['code'])) \
                        == cbytes
                check(not bad and shape == want and okc,
                      'the %s positive fixture fires the recorded rules' %
                      label,
                      'shape %r, code %d -> %d bytes' %
                      (shape, len(got['off']['code']),
                       len(got['on']['code'])))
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

            pos_fixture('e1_pos', 'E1', E1_POS_FIXTURE, {'e1': 2})
            pos_fixture('e2_self', 'E2 (rZ == rD)', E2_SELF_FIXTURE,
                        {'e2': 1})
            pos_fixture('e2_other', 'E2 (rZ != rD)', E2_OTHER_FIXTURE,
                        {'e2': 2})
            neg_fixture('e2_neg', 'E2', E2_NEG_FIXTURE,
                        'no zero-tracked low register before MOV #-1')

            # Fixture gaps, recorded rather than faked.
            for rname, why in (
                ('E1 flags-live negative',
                 'keeping a 4-byte `OP rD, rA, rD` with flags used right '
                 'after it (branch on the OR result) is not reachable from '
                 'plain C in this pipeline: the backend emits the flag-'
                 'setting 2-byte form, ORRS, or a separate CMP; the '
                 'implementation keeps the !flo guard and E1 pins 2 sites'),
                ('E1 high-register negative',
                 'forcing the destination or source of the fold into r8+ '
                 'from natural C needs register pressure that the fixture '
                 'sizes here do not reach; the implementation checks both '
                 'registers are r0-r7 and the corpus fires only low-reg '
                 'sites (pinned E1 = 2)'),
                ('E2 flags-live negative',
                 '`MOV rD, #-1` followed immediately by a flag consumer is '
                 'not reachable from C because a constant -1 folds away at '
                 'the branch; the implementation keeps the !flo guard and '
                 'E2 pins 2 sites'),
            ):
                skip('the %s' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_LASTFOLD=0'], 'arkcc_nolastfold')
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
                  'the cropped build refuses -fopt-lastfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-lastfold')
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
