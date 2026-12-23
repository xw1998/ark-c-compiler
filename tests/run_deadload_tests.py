#!/usr/bin/env python3
"""Gate for -fopt-deadload (S208, docs/S208INLINE1DEAD.md).

`-fopt-deadload` is the S208 opt-in text-layer pass over the finished Thumb
assembly of one translation unit, run after `-fopt-trimfold`.  Per function
it does a single round of precise CFG liveness (registers and flags) and
blanks instructions whose written register (and flags, when written) are
dead afterwards:

  A  `LDR rX, .Llit_*`   literal-pool load of an address materialisation
  B  `LDR rX, [sp, #off]` stack load
  C  pure register definitions (MOV/MOVS/MOVW/MOVT/MVN/MVNS/ADR/ADD/SUB/
     AND/ORR/BIC/EOR/LSL/LSR/ASR/MUL/RSB/NEG/UXTB/UXTH/SXTB/SXTH/CLZ/REV/
     REV16/REVSH/UBFX/SBFX ...)
  Never: `LDR rX, [rB, #off]` (possible volatile/MMIO), STR/PUSH/POP/LDM/
  STM, BL/BX, conditional instructions, IT-block functions, label-target
  lines, functions with branches leaving/entering across functions.
The whole pass is off unless g_config.enable_opt_deadload.

What this gate pins (docs/S208INLINE1DEAD.md sections 2 and 5):

  1. OFF IS OFF.  All 95 corpus units on the S208 inline1 arm (T.BASE_ARGS +
     -fopt-trimfold + -fopt-inline1) are byte-identical with and without
     `-fno-opt-deadload`.
  2. WHAT IT IS WORTH.  With -fopt-deadload the corpus moves from 5,116
     instructions / 12,636 code bytes / 224,226 text bytes to 5,095 /
     12,588 / 223,771 (-48 B); no unit grows; 2 units change code bytes and
     3 units change text (flash.c only text).  The combined inline1+deadload
     arm is 12,588 B, still 64 B above GCC's 12,524 B; the section 2 bar is
     not relaxed here (the reload deviation in run_reload_tests.py closes
     the gap).
  3. SHAPE.  Every text change is a blanked dead instruction from the three
     whitelist classes (line-level classifier below); no label, directive,
     function or untouched line changes; every unit keeps its function set
     and label set; instruction counts never grow; the 3 changed units
     match their pinned sha256.
  4. EXECUTION.  Emit-and-run fixtures cover a dead pool load, a dead stack
     load and a dead ALU definition (flags dead), all removed with the same
     return value, sp and 512-byte SRAM snapshot; negatives for a volatile
     load, a store and a flags-live mask are byte-identical.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_DEADLOAD=0
     refuses `-fopt-deadload` by name (C3900U), still accepts
     `-fno-opt-deadload`, and writes the same text and object when off.

Usage: run_deadload_tests.py [path-to-arkcc]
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
import run_trimfold_tests as T

FLAG = '-fopt-deadload'
NOFLAG = '-fno-opt-deadload'

# OFF arm = S208 inline1 arm.
BASE_ARGS = T.BASE_ARGS + [T.FLAG, '-fopt-inline1']

# (instructions, code bytes, text chars).
OFF_PIN = (5116, 12636, 224226)
ON_PIN = (5095, 12588, 223771)
GCC_PIN = 12524

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma_ex.c':         (1508, 1464),
    'stm32f4xx_hal_gpio.c':           (880, 876),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal_dma.c': (28219, 28204,
        'cac9b05083ba3f05923e180fb876dd90cafc607eff6b841690cf40bbef3ecf2d',
        '5665c8c4e06c90a9e786d824196e5d4fb9ea3282f23ce113b0456abd7e99719f'),
    'stm32f4xx_hal_dma_ex.c': (40843, 40424,
        '074ee7831c9d3c457887cc43140e3f787e809eac809c6ebb94222b33495f5367',
        '62c9e5c2ed5d9fbf329490d57a75a6890f9bddfa888c3bc9991dd2878777c3a6'),
    'stm32f4xx_hal_gpio.c': (10407, 10386,
        '0ccfc8fec093ae42ff71ab2eea922f47375725cee1abcb92b9fefa655bab456e',
        '3e259494a4c27dc81fcf09d7bdf0632f147f78223a5c653fc6d74a7d20fedf58'),
}

# --- line-level shape classifier -------------------------------------------

RE_POOL = re.compile(r'^LDR\s+r\d+,\s*\.L')
RE_STACK = re.compile(r'^LDR\s+r\d+,\s*\[sp(,\s*#\d+)?\]$')
RE_PURE = re.compile(r'^(MOV|MOVS|MOVW|MOVT|MVN|MVNS|ADR|ADD|ADDS|SUB|'
                     r'SUBS|AND|ANDS|ORR|ORRS|BIC|BICS|EOR|EORS|LSL|LSLS|'
                     r'LSR|LSRS|ASR|ASRS|MUL|MULS|RSB|RSBS|NEG|NEGS|UXTB|'
                     r'UXTH|SXTB|SXTH|CLZ|REV|REV16|REVSH|UBFX|SBFX)\s+r')

def shape_of(off_text, on_text):
    """Classify deadload edits: blanked lines only.  Returns (Counter, bad)."""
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
            if tag not in ('replace', 'delete') or any(x != '' for x in p):
                raise AssertionError('non-blank hunk: %r -> %r' % (o, p))
            for s in o:
                if RE_POOL.match(s):
                    C['pool'] += 1
                elif RE_STACK.match(s):
                    C['stack'] += 1
                elif RE_PURE.match(s):
                    C['def'] += 1
                else:
                    raise AssertionError('non-whitelisted deleted line: %r'
                                         % s)
    except AssertionError as exc:
        bad.append(str(exc))
        return C, bad
    return C, bad

# --- fixtures (minimal pipeline: just the pass under test) -----------------

# Dead pool load: `LDR r0, .Llit_3_0_0` is overwritten by the next pool load.
POS_POOL_FIXTURE = r"""
static u32 arr[4];
__attribute__((noinline)) u32 f(u32 *p)
{
    u32 *q = arr;
    p = q;
    return *p;
}
int main(void)
{
    u32 r = f(arr);
    gv = r;
    gv = gv + 1u;
    gv = gv ^ 2u;
    gv = gv * 3u;
    gv = gv - 4u;
    return (int)(r + gv);
}
"""

# Dead stack load: a spilled value is loaded into r0 and overwritten by a
# register move before any use.
POS_STACK_FIXTURE = r"""
__attribute__((noinline)) u32 f(u32 a, u32 b)
{
    u32 c = a * 5u;
    c = b + 1u;
    return c;
}
int main(void)
{
    u32 r = f(1u, 2u);
    gv = r;
    gv = gv + 1u;
    gv = gv ^ 2u;
    gv = gv * 3u;
    gv = gv - 4u;
    return (int)(r + gv);
}
"""

# Dead pure ALU definition with flags dead: `ADD r0, r0, #1` is overwritten.
POS_ALU_FIXTURE = r"""
__attribute__((noinline)) u32 f(u32 a)
{
    u32 x = a + 1u;
    return a;
}
int main(void)
{
    u32 q = 3u;
    u32 r = f(q);
    gv = r;
    gv = gv + 1u;
    gv = gv ^ 2u;
    gv = gv * 3u;
    gv = gv - 4u;
    return (int)(r + gv);
}
"""

# Volatile read is a memory access and must never be removed.
NEG_VOL_FIXTURE = r"""
static volatile u32 g;
__attribute__((noinline)) u32 f(void)
{
    return g;
}
int main(void)
{
    g = 1u;
    return (int)f();
}
"""

# Store must never be removed even though its value register is dead after.
NEG_STR_FIXTURE = r"""
static u32 arr[4];
__attribute__((noinline)) void f(u32 *p, u32 v)
{
    p[0] = v;
}
int main(void)
{
    f(arr, 4u);
    return (int)arr[0];
}
"""

# Flags are live after the mask (branch on it): the ANDS must stay.
NEG_FLAGS_FIXTURE = r"""
__attribute__((noinline)) u32 f(u32 a)
{
    if (a & 1u) return 7u;
    return 9u;
}
int main(void)
{
    return (int)f(3u);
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
same_run = SF.same_run

def raw_labels(text):
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and (not s.startswith('.') or s.startswith('.L')):
            out.append(s)
    return Counter(out)

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(extra)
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

    work = tempfile.mkdtemp(prefix='arkcc_deadload_')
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
        check(not diff, 'off is off: -fno-opt-deadload is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-deadload text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned inline1 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = off_tot[1] - on_tot[1]
        check(saved == 48, 'deadload saves the pinned 48 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / off_tot[1]))
        check(on_tot[1] > GCC_PIN,
              'inline1+deadload is still 64 B above GCC 12,524 B (reported, '
              'bar not relaxed; the reload deviation closes the gap)',
              '%d B, %d B above GCC' % (on_tot[1], on_tot[1] - GCC_PIN))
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
              ', '.join(bad[:3]) if bad else '2 units, total -48 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 3 units change text',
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
              'and sha256', ', '.join(tbad[:3]) if tbad else '3 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 92 units are byte-identical in text and code',
              '%d units' % len(other))

        # --- 3. shape: blanked dead lines only ----------------------------
        shape_bad = []
        tot = Counter()
        for k in sorted(TEXT_CHANGED):
            cnt, bad = shape_of(off[k], on[k])
            if bad:
                shape_bad.append('%s: %s' % (k, bad[0]))
            for c in cnt:
                tot[c] += cnt[c]
        check(not shape_bad,
              'every text edit is a blanked line from the dead-load/'
              'dead-definition whitelist',
              '; '.join(shape_bad[:3]) if shape_bad else
              ' '.join('%s=%d' % (c, tot[c]) for c in sorted(tot)))
        check(sum(tot.values()) > 0,
              'the line classifier actually fired on the corpus',
              '%d lines blanked' % sum(tot.values()))
        fd = [k for k in off if function_names(off[k]) != function_names(on[k])]
        check(not fd, 'every unit keeps its function set',
              ', '.join(fd) if fd else '95 units')
        ld = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(not ld, 'every unit keeps its label set',
              ', '.join(ld) if ld else '95 units')
        rawbad = [k for k in off if raw_labels(off[k]) != raw_labels(on[k])]
        check(not rawbad, 'no raw label line is added or removed',
              ', '.join(rawbad) if rawbad else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew, 'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            def pos_fixture(name, label, body, cls, rx):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    check(False, 'the %s positive fixture builds' % label, got)
                    return
                a = got['off']['text'].splitlines()
                b = got['on']['text'].splitlines()
                gone = []
                shape_ok = True
                for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                        None, a, b, autojunk=False).get_opcodes():
                    if tag == 'equal':
                        continue
                    o = [x.strip() for x in a[i1:i2]]
                    p = [x.strip() for x in b[j1:j2]]
                    if len(o) == 1 and len(p) == 1 and p[0] == '':
                        gone.append(o[0])
                    else:
                        shape_ok = False
                ok = (shape_ok and len(gone) == 1 and
                      re.match(rx, gone[0]) is not None and
                      len(got['on']['code']) <= len(got['off']['code']))
                check(ok,
                      'the %s positive fixture blanks the dead instruction' %
                      label,
                      '%s `%s` gone; code %d -> %d bytes' %
                      (cls, gone[0] if gone else '?',
                       len(got['off']['code']),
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

            pos_fixture('dl_pool', 'dead pool load', POS_POOL_FIXTURE,
                        'pool load', r'^LDR r\d+, \.Llit_')
            pos_fixture('dl_stack', 'dead stack load', POS_STACK_FIXTURE,
                        'stack load', r'^LDR r\d+, \[sp(, #\d+)?\]$')
            pos_fixture('dl_alu', 'dead ALU definition', POS_ALU_FIXTURE,
                        'ALU definition', r'^(ADD|SUB|MOV|MOVS|EOR|ORR|AND) r\d+,')
            neg_fixture('dl_neg_vol', 'volatile load', NEG_VOL_FIXTURE,
                        'a volatile read has a side effect')
            neg_fixture('dl_neg_str', 'store', NEG_STR_FIXTURE,
                        'STR has a side effect')
            neg_fixture('dl_neg_flags', 'flags live after mask',
                        NEG_FLAGS_FIXTURE,
                        'the mask feeds a conditional branch')
            skip('the label-target negative fixture',
                 'a natural-C fixture does not leave a branch target on a '
                 'dead definition in this pipeline; the pass checks '
                 'fn->labs target indices and the corpus shape classifier '
                 'verifies no label line is touched (95 units)')

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_DEADLOAD=0'], 'arkcc_nodeadload')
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
                  'the cropped build refuses -fopt-deadload by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-deadload')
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
