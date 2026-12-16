#!/usr/bin/env python3
"""Gate for -fopt-poolreload (S172, docs/POOLRELOAD.md).

The same literal-pool constant is loaded into a register at many sites in a
function (once per access site): `LDR rD, .Llit_*` where several `.Llit_*`
symbols hold the same `.word` value.  `-fopt-poolreload` groups the load
sites by the loaded *value* (not the symbol), picks the groups that pay back
(two or more legal sites), chooses a free register, inserts one load at the
dominant common ancestor of the sites, deletes the site loads and rewrites
their uses to the holder register.  A holder that is not already saved is
added to the PUSH/POP lists and the frame is shortened by four bytes per new
register so `sp` keeps the address the body was written for.

Off by default (`-fopt-poolreload` is opt-in: the gain is below the 200-
instruction admission bar); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the Best 15, Best 15 + fullir +
     mem2reg, recommended-12 and best-stack arms are byte-identical with
     and without `-fno-opt-poolreload`; the off totals are the pinned
     6,937 / 276,870, 6,603 / 266,933, 7,172 / 285,395 and 6,340 / 261,705.
  2. WHAT IT IS WORTH.  On Best 15 the switch drops the corpus to 6,811
     instructions / 274,165 bytes (-126, 1.82%); on Best 15 + fullir + mem2reg
     to 6,491 / 264,506 (-112, 1.70%); on recommended-12 to 7,053 / 282,766
     (-119); on best-stack to 6,276 / 260,284 (-64).  Every arm stays below
     the 200 bar, so the switch is opt-in.  Even the best stack is
     6,276 = 1.116x armcc's 5,625 (651 instructions over).
  3. PER-UNIT PINS, NO UNIT GROWS.  On each arm exactly the listed units
     change and no unit's instruction count grows; every other unit is
     byte-identical.  The function set of every changed unit is unchanged.
  4. THE REWRITE SHAPE IS WHAT THE PASS CLAIMS.  In every changed unit the
     non-pool body lines are identical after masking register names; only
     `LDR rD, .Llit_*` lines disappear; PUSH/POP save lists only grow
     (same number of lines, superset of registers); SUB/ADD sp immediates
     only shrink by a multiple of four.
  5. THE ANSWER DOES NOT CHANGE.  A fixture that fires (two if-else chains
     over the same four 0x2000F0xx constants) is built as an image and
     executed on the emulator in both arms (123->120); it returns the same
     value, leaves the same 512-byte SRAM snapshot and sp.  A one-use pool
     load fixture is byte-identical and runs.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_POOLRELOAD=0
     refuses `-fopt-poolreload` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_poolreload_tests.py [path-to-arkcc]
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

FLAG = '-fopt-poolreload'
NOFLAG = '-fno-opt-poolreload'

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
    'best':     (BEST,     (6937, 276870), (6811, 274165)),
    'rec12':    (REC12,    (7172, 285395), (7053, 282766)),
    'fullmem':  (FULLMEM,  (6603, 266933), (6491, 264506)),
    'stack':    (STACK,    (6340, 261705), (6276, 260284)),
}

# unit: (off, on) instruction counts.  No unit grows.
CHANGED = {
    'best': {
        'stm32f4xx_hal_cortex.c':        (390, 389),
        'stm32f4xx_hal_dma_ex.c':        (1239, 1182),
        'stm32f4xx_hal_exti.c':          (270, 266),
        'stm32f4xx_hal_flash.c':         (518, 497),
        'stm32f4xx_hal_flash_ex.c':      (470, 464),
        'stm32f4xx_hal_gpio.c':          (457, 454),
        'stm32f4xx_hal_pwr.c':           (185, 182),
        'stm32f4xx_hal_rcc.c':           (943, 929),
        'stm32f4xx_hal_rcc_ex.c':        (423, 419),
        'stm32f4xx_ll_utils.c':          (363, 356),
        'system_stm32f4xx.c':            (111, 105),
    },
    'rec12': {
        'stm32f4xx_hal.c':               (223, 222),
        'stm32f4xx_hal_cortex.c':        (409, 408),
        'stm32f4xx_hal_dma_ex.c':        (1245, 1188),
        'stm32f4xx_hal_exti.c':          (274, 270),
        'stm32f4xx_hal_flash.c':         (524, 503),
        'stm32f4xx_hal_flash_ex.c':      (486, 483),
        'stm32f4xx_hal_gpio.c':          (495, 493),
        'stm32f4xx_hal_pwr.c':           (186, 181),
        'stm32f4xx_hal_rcc.c':           (988, 980),
        'stm32f4xx_hal_rcc_ex.c':        (425, 422),
        'stm32f4xx_ll_utils.c':          (384, 380),
        'system_stm32f4xx.c':            (112, 102),
    },
    'fullmem': {
        'gpio.c':                        (36, 34),
        'main.c':                        (77, 76),
        'stm32f4xx_hal_cortex.c':        (385, 384),
        'stm32f4xx_hal_dma_ex.c':        (1239, 1182),
        'stm32f4xx_hal_exti.c':          (261, 257),
        'stm32f4xx_hal_flash.c':         (424, 414),
        'stm32f4xx_hal_flash_ex.c':      (467, 461),
        'stm32f4xx_hal_gpio.c':          (423, 422),
        'stm32f4xx_hal_pwr.c':           (172, 170),
        'stm32f4xx_hal_rcc.c':           (920, 905),
        'stm32f4xx_ll_utils.c':          (363, 356),
        'system_stm32f4xx.c':            (111, 105),
    },
    'stack': {
        'stm32f4xx_hal_dma_ex.c':        (1236, 1179),
        'stm32f4xx_hal_rcc.c':           (848, 841),
    },
}

POOL_RE = re.compile(r'^\s+LDR\s+r\d+,\s+\.Llit')
REG_RE = re.compile(r'\b(?:r\d+|sp|lr|pc|ip)\b')


def mask_line(ln):
    return REG_RE.sub('R', ln)


def split_body(lines):
    keep, frames = [], []
    for ln in lines:
        if POOL_RE.match(ln):
            continue
        s = ln.strip()
        if s.startswith(('PUSH ', 'POP ', 'SUB sp, sp, #', 'ADD sp, sp, #')):
            frames.append(s)
        else:
            keep.append(mask_line(ln))
    return collections.Counter(keep), frames


def regset(s):
    return set(re.findall(r'\br\d+\b', s))


# --- fixtures --------------------------------------------------------------

FIRE = {}
# Two if-else chains compare against the same four 0x2000F0xx constants; each
# comparison loads the same pool value into the scratch register, and the
# chains are separate sites for the same value.  The pass keeps each value
# in a free register instead of reloading it in every chain block.
FIRE['const_chains'] = (123, 120, r'''
typedef unsigned int u32;
volatile u32 pad;
__attribute__((noinline)) u32 tick(u32 x){ volatile u32 q = x; return q * 3u + 1u; }
__attribute__((noinline)) u32 work(u32 n, u32 m){
  volatile u32 loc[4];
  u32 r, q;
  loc[0] = n ^ m;
  if (n == 0x2000F000u) r = 1;
  else if (n == 0x2000F004u) r = 2;
  else if (n == 0x2000F008u) r = 3;
  else if (n == 0x2000F00Cu) r = 4;
  else r = 0;
  if (m == 0x2000F000u) q = 5;
  else if (m == 0x2000F004u) q = 6;
  else if (m == 0x2000F008u) q = 7;
  else if (m == 0x2000F00Cu) q = 8;
  else q = 0;
  return r + q + loc[0] + tick(n + m);
}
int main(void){ u32 k,t=0; for(k=0;k<64;k++) t += work(k*0x2000F000u ^ k, k+0x2000F004u); pad += t; return (int)(t & 0x7f); }
''')

DECLINE = {}
# A single pool load does not pay back residency.
DECLINE['single_use'] = r'''
typedef unsigned int u32;
volatile u32 pad;
__attribute__((noinline)) u32 work(u32 n){
  volatile u32 loc[4];
  loc[0] = n;
  return *(volatile u32 *)0x2000F000u + loc[0];
}
int main(void){ u32 k,t=0; for(k=0;k<9;k++) t += work(k+1u); pad = t; return (int)(t&0x7f); }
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

    work = tempfile.mkdtemp(prefix='arkcc_poolreload_')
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
        check(ARMS['best'][2][0] == 6811 and
              ARMS['best'][1][0] - ARMS['best'][2][0] == 126 and
              ARMS['fullmem'][1][0] - ARMS['fullmem'][2][0] == 112 and
              ARMS['rec12'][1][0] - ARMS['rec12'][2][0] == 119 and
              ARMS['stack'][1][0] - ARMS['stack'][2][0] == 64,
              'every drop is below the 200 bar (opt-in)',
              'best -126, fullmem -112, rec12 -119, stack -64')
        check(ARMS['stack'][2][0] - 5625 == 651,
              'best stack stays 651 instructions over armcc (1.116x)',
              '6,276 vs 5,625')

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
                ta = offs[name][k].splitlines()
                tb = ons[name][k].splitlines()
                ka, fa = split_body(ta)
                kb, fb = split_body(tb)
                if ka != kb:
                    shape.append('%s/%s body' % (name, k))
                # pool loads only disappear
                pa = sum(1 for x in ta if POOL_RE.match(x))
                pb = sum(1 for x in tb if POOL_RE.match(x))
                if pb >= pa:
                    shape.append('%s/%s pool %d->%d' % (name, k, pa, pb))
                for op in ('PUSH', 'POP'):
                    la = [regset(x) for x in ta if x.strip().startswith(op + ' ')]
                    lb = [regset(x) for x in tb if x.strip().startswith(op + ' ')]
                    if len(la) != len(lb):
                        shape.append('%s/%s %s count' % (name, k, op))
                        continue
                    for x, y in zip(la, lb):
                        if not y >= x:
                            shape.append('%s/%s %s shrink' % (name, k, op))
                for op in ('SUB sp, sp, #', 'ADD sp, sp, #'):
                    la = [int(x.strip().split('#')[1]) for x in ta
                          if x.strip().startswith(op)]
                    lb = [int(x.strip().split('#')[1]) for x in tb
                          if x.strip().startswith(op)]
                    if len(la) != len(lb):
                        shape.append('%s/%s %s count' % (name, k, op[:3]))
                        continue
                    for x, y in zip(la, lb):
                        if y > x or (x - y) % 4:
                            shape.append('%s/%s %s %d->%d' %
                                         (name, k, op[:3], x, y))
        check(not shape,
              'only pool loads disappear and frames only widen',
              '; '.join(shape[:3]) if shape else 'body masked-identical')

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
            check(not bad, 'the one-use fixture is byte-identical and runs',
                  '; '.join(bad[:3]) if bad else 'single_use unchanged')

        # --- 6. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_POOLRELOAD=0'],
                                   'arkcc_nopoolreload')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-poolreload' in log,
                  'the cropped build refuses -fopt-poolreload by name (C3900U)',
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
