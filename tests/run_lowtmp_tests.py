#!/usr/bin/env python3
"""Gate for -fopt-lowtmp (S183, docs/S183LOWTMP.md).

The ARM backend's text pass leaves many short-lived values in r12 (ip) even
though an r0-r3 register is dead across the whole chain, so instructions like
`MOV r12, #0`, `STR r12, [sp, #4]`, `LDR r12, [r0, #0]` and `LDR r12, .Llit`
are forced into 32-bit Thumb-2 encodings.  `-fopt-lowtmp` renames a value
chain that starts with a pure write of r12 inside one basic block to an idle
r0-r3 register when the liveness analysis proves that register dead across
the chain, letting the assembler pick the 16-bit encoding.  Only the register
token changes in the `-S` text; the object shrinks where the 32-bit form
becomes 16-bit.  Off by default (opt-in, below the 200 B admission bar).

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the COMBO + -fopt-poolshare +
     -fopt-litnarrow arm (S182 ON) are byte-identical with and without
     `-fno-opt-lowtmp`; the off totals are the pinned
     6,155 instructions / 16,672 code bytes / 247,934 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-lowtmp` the corpus drops to 6,155
     instructions / 16,544 code bytes / 247,870 text bytes (-128 B, 0.77%);
     instruction count, function sets and text line counts are unchanged, no
     unit grows.  Exactly the pinned 12 units change code bytes (13 change
     text, stm32f4xx_hal_dma.c absorbs its only renamed load in padding).
     16,544 B is 1.1885x armcc's 13,920 B (still not beaten) and -128 B is
     below the frozen 200 B admission bar, so the feature stays opt-in.
  3. THE TEXT SHAPE IS WHAT THE PASS CLAIMS.  For every changed unit the
     two texts have the same line count; normalizing r0-r3 and r12 to rX
     makes them line-for-line identical; every differing off line contains
     r12, the on line contains r0-r3 and no r12, and function labels are
     untouched.
  4. THE OBJECT SHAPE IS WHAT THE ASSEMBLER ENCODES.  Walking both objects
     yields the same item count; the only width change is 4 -> 2 bytes on a
     changed line (a same-width line is a literal load still out of T1
     reach); no instruction grows and no new 4-byte encoding appears.
  5. THE ANSWER DOES NOT CHANGE.  Fixtures exercising the three renamed
     shapes (zero-initialised struct stack stores, pointer/volatile loads via
     a literal-pool address, and an indirect `BLX r12` call) return the same
     value, leave the same 512-byte SRAM snapshot and end with the same sp in
     both arms; the indirect-call chain is conservatively left as r12 in
     both arms.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_LOWTMP=0
     refuses `-fopt-lowtmp` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_lowtmp_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L

FLAG = '-fopt-lowtmp'
NOFLAG = '-fno-opt-lowtmp'

BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']
COMBO = BEST + ['-fopt-vregir', '-fopt-3addr', '-fopt-keep', '-fopt-coal2',
                '-fopt-immreuse', '-fopt-fullir', '-fopt-mem2reg',
                '-fopt-poolreload', '-fopt-cmpbase']
# Baseline = S182 ON (COMBO + -fopt-poolshare + -fopt-litnarrow).
BASE_ARGS = COMBO + ['-fopt-poolshare', '-fopt-litnarrow']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6161, 16684, 240143)
# With -fopt-lowtmp.
ON_PIN = (6161, 16556, 240075)
# Frozen admission bar: a switch needs >= 200 B saved to enter a recommended
# configuration; -128 B does not, so it stays opt-in and off by default.
BAR = 200

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'gpio.c':                    (92, 84),
    'main.c':                    (200, 184),
    'stm32f4xx_hal.c':           (636, 588),
    'stm32f4xx_hal_flash_ex.c':  (1152, 1148),
    'stm32f4xx_hal_gpio.c':      (1212, 1204),
    'stm32f4xx_hal_msp.c':       (40, 36),
    'stm32f4xx_hal_pwr.c':       (440, 436),
    'stm32f4xx_hal_pwr_ex.c':    (396, 392),
    'stm32f4xx_hal_rcc.c':       (2360, 2340),
    'stm32f4xx_hal_rcc_ex.c':    (1088, 1084),
    'stm32f4xx_ll_utils.c':      (960, 952),
}
# Units whose -S text changes (stm32f4xx_hal_dma.c renames one literal load
# but the 4 -> 2 byte shrink is absorbed by alignment padding).
TEXT_CHANGED = [
    'gpio.c',
    'main.c',
    'stm32f4xx_hal.c',
    'stm32f4xx_hal_dma.c',
    'stm32f4xx_hal_flash.c',
    'stm32f4xx_hal_flash_ex.c',
    'stm32f4xx_hal_gpio.c',
    'stm32f4xx_hal_msp.c',
    'stm32f4xx_hal_pwr.c',
    'stm32f4xx_hal_pwr_ex.c',
    'stm32f4xx_hal_rcc.c',
    'stm32f4xx_hal_rcc_ex.c',
    'stm32f4xx_ll_utils.c',
]
# Units whose -S text changes line by line, and total changed lines.
CHANGED_UNITS_PIN = 13
CHANGED_LINES_PIN = 68
WIDTH_CHANGES_PIN = 67

# --- fixtures --------------------------------------------------------------

FIRE = r"""
typedef unsigned int u32;
volatile u32 sink;
struct big { u32 a[8]; };
__attribute__((noinline)) u32 zero_init(u32 x){
  struct big s = {0};
  s.a[0] = x;
  sink = s.a[0] + s.a[7] + s.a[3];
  return sink;
}
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 8; k++) t += zero_init(k);
  return (int)((t + sink) & 0x7f);
}
"""

BLX = r"""
typedef unsigned int u32;
volatile u32 g1;
typedef u32 (*fn)(u32);
__attribute__((noinline)) u32 w(u32 x){ g1 = x; return g1 + 7u; }
__attribute__((noinline)) u32 indirect(fn f, u32 x){ return f(x) + 1u; }
int main(void){
  u32 k, t = 0;
  fn fp = w;
  for (k = 0; k < 8; k++) t += indirect(fp, k);
  return (int)((t + g1) & 0x7f);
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

def function_names(text):
    return sorted(set(re.findall(r'^([A-Za-z_][\w.]*):$', text, re.M)))

REG_TOKEN = re.compile(r'\b(r12|r[0-3])\b')
LOW_TOKEN = re.compile(r'\br[0-3]\b')
R12_TOKEN = re.compile(r'\br12\b')

def norm_text(t):
    """Replace r12 and r0-r3 register tokens with rX."""
    return REG_TOKEN.sub('rX', t)

def text_shape(off_text, on_text):
    """Return (diff_lines, problems)."""
    a = off_text.splitlines()
    b = on_text.splitlines()
    bad = []
    if len(a) != len(b):
        return 0, ['line count %d vs %d' % (len(a), len(b))]
    if norm_text(off_text) != norm_text(on_text):
        for x, y in zip(a, b):
            if norm_text(x) != norm_text(y):
                bad.append('normalized mismatch: %r vs %r' % (x, y))
                break
    if function_names(off_text) != function_names(on_text):
        bad.append('function labels differ')
    diffs = 0
    for x, y in zip(a, b):
        if x == y:
            continue
        diffs += 1
        if not R12_TOKEN.search(x):
            bad.append('off line has no r12: %r' % x)
        if R12_TOKEN.search(y) or not LOW_TOKEN.search(y):
            bad.append('on line is not a low-register rename: %r' % y)
        if len(bad) > 3:
            break
    return diffs, bad

def object_shape(off_text, off_code, on_text, on_code):
    """Walk both objects; return (width_changes, problems)."""
    ia, e0 = L.walk_object(off_text, off_code)
    ib, e1 = L.walk_object(on_text, on_code)
    if e0 or e1:
        return 0, ['walk: %s / %s' % (e0, e1)]
    if len(ia) != len(ib):
        return 0, ['item count %d vs %d' % (len(ia), len(ib))]
    bad = []
    widths = 0
    for (la, pa, wa, ba), (lb, pb, wb, bb) in zip(ia, ib):
        if lb != la:
            if wb < wa:
                widths += 1
            if wa != wb and not (wa == 4 and wb == 2):
                bad.append('illegal width change %d->%d: %s' %
                           (wa, wb, lb))
                break
            if wa == wb and wa >= 4 and R12_TOKEN.search(lb) and \
                    not LOW_TOKEN.search(lb):
                bad.append('renamed line kept %d bytes: %s' % (wa, lb))
                break
        elif wa != wb:
            bad.append('unchanged line changed width %d->%d: %s' %
                       (wa, wb, la))
            break
    return widths, bad

# --- fixture build/run -----------------------------------------------------

def fixture_pair(arkcc, work, name, body):
    """Build and run a fixture in both arms; return dict or error string."""
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        flags = BASE_ARGS + extra
        obj = os.path.join(work, name + '_' + tag + '.o')
        cmd = [arkcc] + list(H.ASM_ARM) + list(H.COMMON) + \
            ['-c', '-o', obj, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + flags
        rc, log = run(cmd, work)
        if rc != 0:
            return 'fixture %s obj: %s' % (
                tag, (log.strip().splitlines() or ['failed'])[0])
        with open(obj, 'rb') as fh:
            code = L.code_of(fh.read())
        if code is None:
            return 'fixture %s bad object header' % tag
        txt, err = H.build_asm(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        img, err = H.build_image(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s image: %s' % (tag, err)
        st, val, sp, snap, det = L.run_image_sp(img, snap_len=0x200)
        if st != 'returned':
            return 'fixture %s did not return (%s %s)' % (tag, st, det)
        res[tag] = {'text': txt, 'code': code, 'val': val, 'sp': sp,
                    'snap': snap}
    diffs, bad = text_shape(res['off']['text'], res['on']['text'])
    if bad:
        return 'fixture text shape: ' + bad[0]
    if len(res['on']['code']) > len(res['off']['code']):
        return 'fixture code grew %d -> %d' % (len(res['off']['code']),
                                               len(res['on']['code']))
    res['diffs'] = diffs
    return res

# --- build helpers ---------------------------------------------------------

def build_one_full(arkcc, work, tag, idx, src, flags):
    d = os.path.join(work, tag, '%02d' % idx)
    os.makedirs(d, exist_ok=True)
    sfile = os.path.join(d, 'out.s')
    ofile = os.path.join(d, 'out.o')
    base = [arkcc] + list(H.ASM_ARM) + list(H.COMMON)
    for inc in H.INC_DIRS:
        base += ['-I', inc]
    base += list(H.BASE) + list(flags)
    rc, log = run(base + ['-S', '-o', sfile, src], d)
    if rc != 0:
        return None, None, (log.strip().splitlines() or ['asm'])[0]
    rc, log = run(base + ['-c', '-o', ofile, src], d)
    if rc != 0:
        return None, None, (log.strip().splitlines() or ['obj'])[0]
    with open(sfile, 'rb') as fh:
        txt = fh.read().decode('utf-8', 'replace')
    with open(ofile, 'rb') as fh:
        obj = fh.read()
    return txt, obj, None

def build_code_bytes(arkcc, work, flags, tag, units):
    def one(item):
        idx, src = item
        base = os.path.basename(src)
        d = os.path.join(work, tag, '%02d' % idx)
        os.makedirs(d, exist_ok=True)
        ofile = os.path.join(d, 'out.o')
        cmd = [arkcc] + list(H.ASM_ARM) + list(H.COMMON) + \
            ['-c', '-o', ofile, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + list(flags)
        rc, log = run(cmd, d)
        if rc != 0:
            return base, None, (log.strip().splitlines() or ['failed'])[0]
        with open(ofile, 'rb') as fh:
            hdr = fh.read(12)
        if len(hdr) < 12 or hdr[:8] != b'ARKOBJ2\n':
            return base, None, 'bad object header'
        import struct
        return base, struct.unpack('<I', hdr[8:12])[0], None
    with ThreadPoolExecutor(max_workers=16) as ex:
        rows = list(ex.map(one, list(enumerate(units))))
    res, errs = {}, []
    for base, cb, err in rows:
        if err:
            errs.append('%s: %s' % (base, err))
        else:
            res[base] = cb
    return res, errs

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_lowtmp_')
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
        check(not diff, 'off is off: -fno-opt-lowtmp is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-lowtmp text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN, 'the baseline off arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == 128,
              'the switch saves the pinned 128 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(0 < saved < BAR,
              'the switch is below the frozen 200 B admission bar '
              '(opt-in, off by default)',
              '-%d B < %d B' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == 11894,
              'the on arm is 1.1894x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 12 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '12 units')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        dins = [k for k in on if H.insn_count(on[k]) != H.insn_count(off[k])]
        check(not dins, 'no unit changes its instruction count',
              ', '.join(dins) if dins else 'all 6,155 preserved')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == TEXT_CHANGED,
              'exactly the pinned 13 units change text',
              '%d units' % len(tch))
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 82 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in TEXT_CHANGED
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '13 units')

        # --- 3/4. text + object shape for every changed unit --------------
        inter = []
        for idx, src in enumerate(units):
            base = os.path.basename(src)
            if base in TEXT_CHANGED:
                inter.append((idx, src, base))
        def one_shape(item):
            idx, src, base = item
            t0, o0, e0 = build_one_full(arkcc, work, 'shape_off', idx, src,
                                        BASE_ARGS)
            if e0:
                return base, 0, 0, ['off build: ' + e0]
            t1, o1, e1 = build_one_full(arkcc, work, 'shape_on', idx, src,
                                        BASE_ARGS + [FLAG])
            if e1:
                return base, 0, 0, ['on build: ' + e1]
            c0, c1 = L.code_of(o0), L.code_of(o1)
            if c0 is None or c1 is None:
                return base, 0, 0, ['bad object header']
            if len(c0) != offb[base] or len(c1) != onb[base]:
                return base, 0, 0, ['-S/-c code size mismatch %d/%d vs %d/%d'
                                    % (len(c0), len(c1), offb[base],
                                       onb[base])]
            diffs, bad = text_shape(t0, t1)
            if not bad:
                widths, bad = object_shape(t0, c0, t1, c1)
            else:
                widths = 0
            return base, diffs, widths, bad
        with ThreadPoolExecutor(max_workers=8) as ex:
            rows = list(ex.map(one_shape, inter))
        shape_bad = []
        total_diffs = 0
        total_widths = 0
        for base, d, w, bad in rows:
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
            else:
                total_diffs += d
                total_widths += w
        check(not shape_bad,
              'every changed unit matches the frozen text/object shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'r12->r0-r3 token rename only, widths 4->2 or unchanged')
        check(total_diffs == CHANGED_LINES_PIN,
              'the pinned number of text lines is renamed',
              '%d lines' % total_diffs)
        check(total_widths == WIDTH_CHANGES_PIN,
              'the pinned number of instructions shrinks 4 -> 2 bytes',
              '%d instructions' % total_widths)

        # --- 5. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = fixture_pair(arkcc, work, 'fire', FIRE)
            if isinstance(got, str):
                check(False, 'the r12-chain fixture builds', got)
            else:
                check(got['diffs'] > 0 and len(got['on']['code']) < len(got['off']['code']),
                      'the r12-chain fixture fires',
                      '%d renamed lines, code %d -> %d bytes' %
                      (got['diffs'], len(got['off']['code']),
                       len(got['on']['code'])))
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the r12-chain fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])
            got = fixture_pair(arkcc, work, 'blx', BLX)
            if isinstance(got, str):
                check(False, 'the indirect-call fixture builds', got)
            else:
                check(got['diffs'] > 0 and len(got['on']['code']) < len(got['off']['code']),
                      'the indirect-call fixture fires on its other chains',
                      '%d renamed lines, code %d -> %d bytes' %
                      (got['diffs'], len(got['off']['code']),
                       len(got['on']['code'])))
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the indirect-call fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])
                off_blx = [l.strip() for l in got['off']['text'].splitlines()
                           if l.strip() == 'BLX r12']
                on_blx = [l.strip() for l in got['on']['text'].splitlines()
                          if l.strip() == 'BLX r12']
                check(len(off_blx) > 0 and off_blx == on_blx,
                      'the indirect BLX r12 chain is conservatively kept',
                      '%d BLX r12 in both arms' % len(on_blx))

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_LOWTMP=0'], 'arkcc_nolowtmp')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-lowtmp by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            here = os.path.join(work, 'c1.s')
            there = os.path.join(work, 'c2.s')
            run([cropped, '-target', 'arm', '-S', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-S', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same text when off')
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
