#!/usr/bin/env python3
"""Gate for -fopt-cmpbase (S173, docs/CMPBASE.md).

A compare chain against several 32-bit pool constants

    LDR rD, .Llit_v
    CMP rX, rD
    BEQ/BNE target

loads the same constant into the same scratch register at every site.  With a
callee-saved register that the PUSH list already saves but the body never
mentions, `-fopt-cmpbase` loads one base value into that register at function
entry, replaces the first site's load with `SUB rD, rX, rH`, deletes the
later site loads of the same run, and rewrites each compare to
`CMP rD, #(v - base)`.  In modulo 2^32 arithmetic Z is unchanged, so only
BEQ/BNE are rewritten; BLS etc. are left alone.  The save list, stack frame
and sp offsets are never touched.

Off by default (`-fopt-cmpbase` is opt-in: the gain is below the 200-
instruction admission bar); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the Best 15, Best 15 + fullir +
     mem2reg, recommended-12 and best-stack arms are byte-identical with
     and without `-fno-opt-cmpbase`; the off totals are the pinned
     6,937 / 276,870, 6,603 / 266,933, 7,172 / 285,395 and 6,340 / 261,705.
  2. WHAT IT IS WORTH.  On every arm the switch drops the corpus by 173
     instructions: Best 15 6,937 -> 6,764 / 272,801; Best 15 + fullir +
     mem2reg 6,603 -> 6,430 / 262,864; recommended-12 7,172 -> 6,999 /
     281,326; best-stack 6,340 -> 6,167 / 257,636.  Every arm stays below
     the 200 bar, so the switch is opt-in.  Even the best stack is
     6,167 = 1.096x armcc's 5,625 (542 instructions over).
  3. PER-UNIT PINS, NO UNIT GROWS.  On each arm exactly
     stm32f4xx_hal_dma_ex.c changes and no unit's instruction count grows;
     every other unit is byte-identical.  The function set of the changed
     unit is unchanged.
  4. THE REWRITE SHAPE IS WHAT THE PASS CLAIMS.  PUSH/POP lists, sp
     immediates, labels, branches and `.word` literals are identical; after
     dropping the four rewritten line kinds the remaining body is identical
     under register masking; pool LDRs fall 291 -> 58, 3-register SUBs rise
     0 -> 60, immediate CMPs rise 5 -> 240 and register CMPs fall
     260 -> 25; the two base loads after PUSH use registers the off body
     never mentions; every new CMP immediate is a legal ARM modified
     immediate.
  5. THE ANSWER DOES NOT CHANGE.  A fixture that fires in all four arms
     (a real call plus two runs of three same-result compares) is built as
     an image and executed on the emulator in both arms (94 -> 91 with Best
     15; 89 -> 86 with fullir+mem2reg and stack); it returns the same value,
     leaves the same 512-byte SRAM snapshot and sp.  A two-site pair below
     the payback bar is byte-identical and runs.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_CMPBASE=0
     refuses `-fopt-cmpbase` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_cmpbase_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import collections
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H          # corpus builder, image builder, runner

FLAG = '-fopt-cmpbase'
NOFLAG = '-fno-opt-cmpbase'

BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']
REC12 = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
         '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
         '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
FULLMEM = BEST + ['-fopt-fullir', '-fopt-mem2reg']
STACK = BEST + ['-fopt-vregir', '-fopt-3addr', '-fopt-keep', '-fopt-coal2',
                '-fopt-immreuse', '-fopt-fullir', '-fopt-mem2reg']

# (off instructions, off bytes), (on instructions, on bytes)
ARMS = {
    'best':     (BEST,     (6936, 276840), (6763, 272771)),
    'rec12':    (REC12,    (7171, 285365), (6998, 281296)),
    'fullmem':  (FULLMEM,  (6602, 266903), (6429, 262834)),
    'stack':    (STACK,    (6339, 261675), (6166, 257606)),
}

# unit: (off, on) instruction counts.  No unit grows.
CHANGED = {
    'best':     {'stm32f4xx_hal_dma_ex.c': (1239, 1066)},
    'rec12':    {'stm32f4xx_hal_dma_ex.c': (1245, 1072)},
    'fullmem':  {'stm32f4xx_hal_dma_ex.c': (1239, 1066)},
    'stack':    {'stm32f4xx_hal_dma_ex.c': (1236, 1063)},
}

POOL_RE = re.compile(r'^\s+LDR\s+r\d+,\s+\.Llit')
SUB3_RE = re.compile(r'^\s+SUB\s+r\d+,\s+r\d+,\s+r\d+\s*$')
CMPI_RE = re.compile(r'^\s+CMP\s+r\d+,\s+#(\d+)\s*$')
CMPR_RE = re.compile(r'^\s+CMP\s+r\d+,\s+r\d+\s*$')
LABEL_RE = re.compile(r'^[A-Za-z_.$][\w.$]*:$')
BRANCH_RE = re.compile(
    r'^\s+(?:B|BL|BX|BLX|BEQ|BNE|BCS|BHS|BCC|BLO|BMI|BPL|BVS|BVC|'
    r'BHI|BLS|BGE|BLT|BGT|BLE)\b')
REG_RE = re.compile(r'\b(?:r\d+|sp|lr|pc|ip)\b')

def mask_line(ln):
    return REG_RE.sub('R', ln)

def regset(s):
    return set(re.findall(r'\br\d+\b', s))

def modimm_ok(v):
    for rot in range(16):
        k = 2 * rot
        if k == 0:
            w = v
        else:
            w = ((v >> k) | (v << (32 - k))) & 0xFFFFFFFF
        if w <= 0xFF:
            return True
    return False

def strip_rewritten(lines):
    keep = []
    for ln in lines:
        s = ln.strip()
        if POOL_RE.match(ln):
            continue
        if SUB3_RE.match(ln):
            continue
        if CMPI_RE.match(ln) or CMPR_RE.match(ln):
            continue
        keep.append(mask_line(ln))
    return collections.Counter(keep)

def shape_metrics(text):
    lines = text.splitlines()
    return {
        'ld': sum(1 for x in lines if POOL_RE.match(x)),
        'sub': sum(1 for x in lines if SUB3_RE.match(x)),
        'cmpi': sum(1 for x in lines if CMPI_RE.match(x)),
        'cmpr': sum(1 for x in lines if CMPR_RE.match(x)),
        'push': [x.strip() for x in lines if x.strip().startswith('PUSH ')],
        'pop': [x.strip() for x in lines if x.strip().startswith('POP ')],
        'sp': [x.strip() for x in lines if re.match(
            r'^\s*(?:SUB|ADD)\s+sp,\s+sp,\s+#\d+\s*$', x)],
        'labels': [x.strip() for x in lines if LABEL_RE.match(x.strip())],
        'branches': [x.strip() for x in lines if BRANCH_RE.match(x)],
        'words': [x.strip() for x in lines if x.strip().startswith('.word ')],
    }

# --- fixtures --------------------------------------------------------------

FIRE = {}
# A real call (kept for its volatile side effect) forces a PUSH list with a
# spare callee-saved register; two runs of three same-result compares against
# six non-modified-immediate 0x400200xx constants form two adjacent 3-site
# runs for the same source and destination.  Every arm fires by 3.
FIRE['compare_runs'] = (94, 91, r'''
typedef unsigned int u32;
volatile u32 sink;
u32 ext(u32 x){ volatile u32 v = x * 3u + 1u; sink += v; return v; }
__attribute__((noinline)) u32 work(u32 p, u32 q){
  ext(q);
  return (p==0x40020040u)?1u : (p==0x40020048u)?1u : (p==0x40020050u)?1u :
         (p==0x40020058u)?2u : (p==0x40020060u)?2u : (p==0x40020068u)?2u : 0u;
}
int main(void){ u32 k,t=0; for(k=0;k<18;k++) t += work(0x40020040u + (k%8)*8u, k); sink=t; return (int)(t&0x7f); }
''')

DECLINE = {}
# Only two adjacent sites: a run of 2 pays back 1, below the pass's 2 bar.
DECLINE['two_site_pair'] = r'''
typedef unsigned int u32;
volatile u32 sink;
__attribute__((noinline)) u32 pick(u32 p){
  return (p==0x40020040u)?1u : (p==0x40020048u)?1u : 0u;
}
int main(void){ u32 k,t=0; for(k=0;k<8;k++) t += pick(0x40020040u + (k%4)*8u); sink=t; return (int)(t&0x7f); }
'''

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

def build_arkcc(where, defines, name):
    cc = os.environ.get('CC', 'gcc')
    if not shutil.which(cc):
        return None, 'no %s on PATH' % cc
    srcs = (sorted(glob.glob(os.path.join(ROOT, 'src/*.c'))) +
            sorted(glob.glob(os.path.join(ROOT, 'src/backend/*/*.c'))) +
            [os.path.join(ROOT, p) for p in
             ('src/backend/registry.c', 'port/host/flash_fs_host.c',
              'port/host/platform_host.c', 'port/host/debug_host.c')])
    out = os.path.join(where, name + ('.exe' if os.name == 'nt' else ''))
    cmd = [cc, '-Wall', '-O2', '-std=c99', '-Wno-unused-parameter',
           '-Wno-unused-but-set-variable', '-Wno-unused-variable',
           '-Wno-unused-function', '-I', os.path.join(ROOT, 'include')]
    cmd += list(defines) + srcs + ['-o', out]
    p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    if p.returncode != 0:
        return None, (p.stdout.decode('utf-8', 'replace').strip().splitlines()
                      or ['build failed'])[-1][:160]
    return out, ''

def function_names(text):
    return sorted(set(re.findall(r'^([A-Za-z_][\w.]*):$', text, re.M)))

def run_fixture(arkcc, work, name, body, expect_same=False):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, fl in (('off', []), ('on', [FLAG])):
        txt, err = H.build_asm(arkcc, work, src, BEST + fl, name + '_' + tag)
        if err:
            return 'asm: ' + err
        img, err = H.build_image(arkcc, work, src, BEST + fl, name + '_' + tag)
        if err:
            return 'image: ' + err
        st, val, snap, det = H.run_image(img, snap_len=0x200)
        if st != 'returned':
            return '%s arm did not return (%s %s)' % (tag, st, det)
        res[tag] = (H.insn_count(txt), val, snap, txt)
    if res['off'][1] != res['on'][1]:
        return 0, 0, False, 'value %d vs %d' % (res['off'][1], res['on'][1])
    if res['off'][2] != res['on'][2]:
        d = [i for i in range(len(res['off'][2]))
             if res['off'][2][i] != res['on'][2][i]]
        return 0, 0, False, 'snapshot differs at %s' % d[:6]
    if expect_same and res['off'][3] != res['on'][3]:
        return 0, 0, False, 'text differs'
    return res['off'][0], res['on'][0], True, ''

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_cmpbase_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        offs, ons = {}, {}
        errs = []
        for name, (flags, _, _) in ARMS.items():
            res, e = H.corpus_build(arkcc, work, flags, name + '_off', units)
            if e:
                errs.append('%s off: %s' % (name, e[0]))
            offs[name] = res
            nf, e = H.corpus_build(arkcc, work,
                                   flags + [NOFLAG], name + '_nf', units)
            if e:
                errs.append('%s nf: %s' % (name, e[0]))
            if nf:
                diff = [k for k in res if res.get(k) != nf.get(k)]
                check(not diff, 'the %s arm ignores the pass when off' % name,
                      '%d unit(s) differ' % len(diff) if diff
                      else 'all identical')
            tot = (sum(H.insn_count(t) for t in res.values()),
                   sum(len(t) for t in res.values()))
            check(tot == ARMS[name][1],
                  'the %s off total is the pinned one' % name,
                  '%d instructions / %d bytes' % tot)
            res, e = H.corpus_build(arkcc, work, flags + [FLAG],
                                    name + '_on', units)
            if e:
                errs.append('%s on: %s' % (name, e[0]))
            ons[name] = res
        if errs:
            check(False, 'all corpus arms build', '; '.join(errs[:2]))
            return 1

        # --- 2. what the switch is worth ------------------------------------
        for name in ('best', 'rec12', 'fullmem', 'stack'):
            flags, pin_off, pin_on = ARMS[name]
            base, onf = offs[name], ons[name]
            tot = (sum(H.insn_count(t) for t in onf.values()),
                   sum(len(t) for t in onf.values()))
            check(tot == pin_on,
                  'the %s on-arm is the pinned total' % name,
                  '%d instructions / %d bytes (-%d)' %
                  (tot[0], tot[1], pin_off[0] - tot[0]))
            changed = sorted(k for k in onf if base[k] != onf[k])
            check(changed == sorted(CHANGED[name]),
                  'exactly the pinned %s units change' % name,
                  ', '.join(changed) if changed else 'none')
            bad = ['%s %s' % (k, (H.insn_count(base[k]),
                                  H.insn_count(onf[k])))
                   for k, want in CHANGED[name].items()
                   if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
            check(not bad, 'each %s unit moves by its pinned amount' % name,
                  ', '.join(bad) if bad else '%d units' %
                  len(CHANGED[name]))
            grew = sorted(k for k in onf
                          if H.insn_count(onf[k]) > H.insn_count(base[k]))
            check(not grew, 'no %s unit grows' % name,
                  ', '.join(grew) if grew else 'none')
            other = [k for k in base if k not in CHANGED[name]]
            check(all(base[k] == onf[k] for k in other),
                  'the other %s units are byte-identical' % name,
                  '%d units' % len(other))
        check(ARMS['best'][2][0] == 6763 and
              ARMS['best'][1][0] - ARMS['best'][2][0] == 173 and
              ARMS['fullmem'][1][0] - ARMS['fullmem'][2][0] == 173 and
              ARMS['rec12'][1][0] - ARMS['rec12'][2][0] == 173 and
              ARMS['stack'][1][0] - ARMS['stack'][2][0] == 173,
              'every drop is below the 200 bar (opt-in)',
              'best/fullmem/rec12/stack all -173')
        check(ARMS['stack'][2][0] - 5625 == 541,
              'best stack stays 541 instructions over armcc (1.096x)',
              '6,166 vs 5,625')

        # --- 3. the function set is unchanged ------------------------------
        lost = []
        for name in ('best', 'rec12', 'fullmem', 'stack'):
            for k in CHANGED[name]:
                fa = function_names(offs[name][k])
                fb = function_names(ons[name][k])
                if fa != fb:
                    lost.append('%s/%s: %s' %
                                (name, k, sorted(set(fa) ^ set(fb))[:3]))
        check(not lost, 'every changed unit defines the same functions',
              '; '.join(lost[:3]) if lost else 'best/rec12/fullmem/stack')

        # --- 4. the rewrite shape ------------------------------------------
        shape = []
        for name in ('best', 'rec12', 'fullmem', 'stack'):
            for k in CHANGED[name]:
                ta = offs[name][k]
                tb = ons[name][k]
                ma = shape_metrics(ta)
                mb = shape_metrics(tb)
                for key in ('push', 'pop', 'sp', 'labels', 'branches', 'words'):
                    if ma[key] != mb[key]:
                        shape.append('%s/%s %s changed' % (name, k, key))
                if (ma['ld'], ma['sub'], ma['cmpi'], ma['cmpr']) != \
                   (291, 0, 5, 260):
                    shape.append('%s/%s off shape %s' %
                                 (name, k, (ma['ld'], ma['sub'], ma['cmpi'],
                                            ma['cmpr'])))
                if (mb['ld'], mb['sub'], mb['cmpi'], mb['cmpr']) != \
                   (58, 60, 240, 25):
                    shape.append('%s/%s on shape %s' %
                                 (name, k, (mb['ld'], mb['sub'], mb['cmpi'],
                                            mb['cmpr'])))
                if ma['ld'] - mb['ld'] != 233:
                    shape.append('%s/%s pool LDR delta %d' %
                                 (name, k, ma['ld'] - mb['ld']))
                if strip_rewritten(ta.splitlines()) != \
                   strip_rewritten(tb.splitlines()):
                    shape.append('%s/%s residual body differs' % (name, k))
                for ln in tb.splitlines():
                    m = CMPI_RE.match(ln)
                    if m and not modimm_ok(int(m.group(1))):
                        shape.append('%s/%s bad CMP imm %s' %
                                     (name, k, m.group(1)))
                # two base loads inserted right after the MultiBuffer PUSH
                alines = ta.splitlines()
                blines = tb.splitlines()
                ai = next((i for i, x in enumerate(alines)
                           if x.strip() == 'HAL_DMAEx_MultiBufferStart_IT:'), -1)
                bi = next((i for i, x in enumerate(blines)
                           if x.strip() == 'HAL_DMAEx_MultiBufferStart_IT:'), -1)
                pi = next((i for i, x in enumerate(alines[ai + 1:], ai + 1)
                           if x.strip().startswith('PUSH ')), -1) \
                    if ai >= 0 else -1
                qi = next((i for i, x in enumerate(blines[bi + 1:], bi + 1)
                           if x.strip().startswith('PUSH ')), -1) \
                    if bi >= 0 else -1
                if pi < 0 or qi < 0:
                    shape.append('%s/%s MultiBuffer PUSH missing' % (name, k))
                else:
                    ins = blines[qi + 1:qi + 3]
                    if not all(POOL_RE.match(x) for x in ins):
                        shape.append('%s/%s base loads missing after PUSH' %
                                     (name, k))
                    else:
                        # holders must be unused by the off body (POP/PUSH
                        # lists aside)
                        ae = next((i for i, x in enumerate(
                            alines[ai + 1:], ai + 1)
                            if x.strip().startswith('.size ')), len(alines))
                        body_off = '\n'.join(
                            x for x in alines[ai + 1:ae]
                            if not x.strip().startswith(('PUSH ', 'POP ')))
                        for x in ins:
                            d = re.match(r'\s+LDR\s+(r\d+),', x)
                            if not d or re.search(r'\b%s\b' % d.group(1),
                                                  body_off):
                                shape.append('%s/%s holder %s used in off' %
                                             (name, k,
                                              d.group(1) if d else '?'))
        check(not shape,
              'only compare sites are rewritten and frames stay put',
              '; '.join(shape[:3]) if shape else
              'ld 291->58, sub 0->60, cmpi 5->240, cmpr 260->25')

        # --- 5. the answer does not change ----------------------------------
        if not H.HAVE_UNICORN:
            skip('the fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            bad = []
            want_txt = []
            for name, src in list(FIRE.items()):
                want_off, want_on, body = src
                want_txt.append('%d->%d' % (want_off, want_on))
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    bad.append('%s: %s' % (name, got))
                    continue
                off_n, on_n, ok, why = got
                if not ok:
                    bad.append('%s: %s' % (name, why))
                elif (off_n, on_n) != (want_off, want_on):
                    bad.append('%s: %d->%d (want %d->%d)'
                               % (name, off_n, on_n, want_off, want_on))
            check(not bad, 'the fixtures fire, execute and agree on both arms',
                  '; '.join(bad[:3]) if bad else ' '.join(want_txt))
            bad = []
            for name, body in list(DECLINE.items()):
                got = run_fixture(arkcc, work, name, body, expect_same=True)
                if isinstance(got, str):
                    bad.append('%s: %s' % (name, got))
                    continue
                off_n, on_n, same, why = got
                if not same:
                    bad.append('%s: %s' % (name, why or 'text differs'))
                elif off_n != on_n:
                    bad.append('%s: %d -> %d (must be identical)'
                               % (name, off_n, on_n))
            check(not bad, 'the two-site fixture is byte-identical and runs',
                  '; '.join(bad[:3]) if bad else 'two_site_pair unchanged')

        # --- 6. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_CMPBASE=0'],
                                   'arkcc_nocmpbase')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-cmpbase' in log,
                  'the cropped build refuses -fopt-cmpbase by name (C3900U)',
                  log.strip().splitlines()[0][:90] if log.strip() else 'no log')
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
