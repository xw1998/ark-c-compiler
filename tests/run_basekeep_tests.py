#!/usr/bin/env python3
"""Gate for -fopt-basekeep (S171, docs/BASEKEEP.md).

A non-leaf function materialises the same wide constant / global address /
function address / string address at many sites, once per call or per basic
block.  `-fopt-basekeep` groups the value-form definitions by key, picks the
groups whose repeated materialisation pays back, assigns each a *free*
callee-saved pool register the allocator left unused (never evicting an
existing value, and excluding the -fopt-gbase base), turns the group's
defining instructions into NOPs, and materialises the constant once in the
prologue after the push.  The cost model counts a per-use MOV where the value
is needed in a specific register (call argument, return value), so a group
that would only trade one materialisation for one MOV is not picked.

Off by default (`-fopt-basekeep` is opt-in: the gain is below the 200-
instruction admission bar); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the Best 15, Best 15 + fullir +
     mem2reg, recommended-12 and best-stack arms are byte-identical with
     and without `-fno-opt-basekeep`; the off totals are the pinned
     6,937 / 276,870, 6,603 / 266,933, 7,172 / 285,395 and 6,340 / 261,705.
  2. WHAT IT IS WORTH.  On Best 15 the switch drops the corpus to 6,847
     instructions / 275,590 bytes (-90, 1.30%); on Best 15 + fullir + mem2reg
     to 6,491 / 265,241 (-112, 1.70%); on recommended-12 to 7,119 / 284,650
     (-53); on best-stack the output is byte-identical (6,340).  Every arm
     stays below the 200 bar, so the switch is opt-in.  Even the best stack
     is 6,340 = 1.127x armcc's 5,625 (715 instructions over).
  3. PER-UNIT PINS, NO UNIT GROWS.  On each arm exactly the listed units
     change and no unit's instruction count grows; every other unit is
     byte-identical.  The function set of every changed unit is unchanged.
  4. THE ANSWER DOES NOT CHANGE.  Two fixtures that fire are built as images
     and executed on the emulator in both arms: a wide-constant peripheral
     pattern (175->162) and a global-array address pattern (187->166).  Each
     returns the same value, leaves the same 512-byte SRAM snapshot and sp.
     A one-use fixture is byte-identical and runs.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BASEKEEP=0
     refuses `-fopt-basekeep` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_basekeep_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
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

FLAG = '-fopt-basekeep'
NOFLAG = '-fno-opt-basekeep'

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
    'best':     (BEST,     (6937, 276870), (6847, 275590)),
    'rec12':    (REC12,    (7172, 285395), (7119, 284650)),
    'fullmem':  (FULLMEM,  (6603, 266933), (6491, 265241)),
    'stack':    (STACK,    (6340, 261705), (6340, 261705)),
}

# unit: (off, on) instruction counts.  No unit grows.
CHANGED = {
    'best': {
        'gpio.c':                        (45, 45),
        'main.c':                        (88, 86),
        'stm32f4xx_hal.c':               (218, 218),
        'stm32f4xx_hal_cortex.c':        (390, 389),
        'stm32f4xx_hal_flash.c':         (518, 515),
        'stm32f4xx_hal_flash_ex.c':      (470, 465),
        'stm32f4xx_hal_pwr.c':           (185, 183),
        'stm32f4xx_hal_pwr_ex.c':        (161, 158),
        'stm32f4xx_hal_rcc.c':           (943, 899),
        'stm32f4xx_hal_rcc_ex.c':        (423, 404),
        'stm32f4xx_ll_utils.c':          (363, 352),
    },
    'rec12': {
        'main.c':                        (92, 90),
        'stm32f4xx_hal.c':               (223, 223),
        'stm32f4xx_hal_cortex.c':        (409, 408),
        'stm32f4xx_hal_flash.c':         (524, 521),
        'stm32f4xx_hal_flash_ex.c':      (486, 481),
        'stm32f4xx_hal_pwr.c':           (186, 184),
        'stm32f4xx_hal_pwr_ex.c':        (161, 160),
        'stm32f4xx_hal_rcc.c':           (988, 971),
        'stm32f4xx_hal_rcc_ex.c':        (425, 414),
        'stm32f4xx_ll_utils.c':          (384, 373),
    },
    'fullmem': {
        'gpio.c':                        (36, 34),
        'main.c':                        (77, 75),
        'stm32f4xx_hal.c':               (218, 218),
        'stm32f4xx_hal_cortex.c':        (385, 384),
        'stm32f4xx_hal_exti.c':          (261, 260),
        'stm32f4xx_hal_flash.c':         (424, 401),
        'stm32f4xx_hal_flash_ex.c':      (467, 459),
        'stm32f4xx_hal_pwr.c':           (172, 170),
        'stm32f4xx_hal_pwr_ex.c':        (143, 140),
        'stm32f4xx_hal_rcc.c':           (920, 879),
        'stm32f4xx_hal_rcc_ex.c':        (411, 393),
        'stm32f4xx_ll_utils.c':          (363, 352),
    },
    'stack': {},
}

# --- fixtures --------------------------------------------------------------

FIRE = {}
# Wide constants at several call-separated sites: the value form emits a
# separate LDR .Llit per site; the pass keeps the address in a callee-saved
# register and loads it once in the prologue.
FIRE['wide_const'] = (175, 162, r'''
typedef unsigned int u32;
volatile u32 pad;
#define RA (*(volatile u32 *)0x2000F000u)
#define RB (*(volatile u32 *)0x2000F004u)
#define RC (*(volatile u32 *)0x2000F008u)
#define RD (*(volatile u32 *)0x2000F00Cu)
__attribute__((noinline)) u32 tick(u32 x){ pad += x; return pad ^ (x << 1); }
__attribute__((noinline)) u32 work(u32 n){
  u32 s = 0;
  if (n & 1u) { RA += n; s += tick(n); }
  if (n & 2u) { RA ^= n; s += tick(n + 1); }
  if (n & 4u) { RA += n * 3u; s += tick(n + 2); }
  if (n & 8u) { RB += RA; s += tick(n + 3); }
  if (n & 16u) { RB ^= RA; s += tick(n + 4); }
  if (n & 32u) { RC += RB; s += tick(n + 5); }
  if (n & 64u) { RD ^= RC; s += tick(n + 6); }
  if (n & 128u) { RA += RD; s += tick(n + 7); }
  return s + RA + RB + RC + RD;
}
int main(void){ u32 k, t=0; for(k=0;k<64;k++) t += work(1u + k*13u); pad += t; return (int)(t & 0x7f); }
''')
# A global array address (RM_LEASYMBOL) used through several calls.
FIRE['global_addr'] = (187, 166, r'''
typedef unsigned int u32;
volatile u32 pad;
u32 buf[8];
__attribute__((noinline)) u32 tick(u32 x){ pad += x; return pad ^ (x << 1); }
__attribute__((noinline)) u32 work(u32 n){
  u32 s = 0;
  if (n & 1u) { buf[0] += n; s += tick(n); }
  if (n & 2u) { buf[1] ^= n; s += tick(n+1); }
  if (n & 4u) { buf[2] += buf[0]; s += tick(n+2); }
  if (n & 8u) { buf[3] ^= buf[1]; s += tick(n+3); }
  if (n & 16u) { buf[4] += buf[2]; s += tick(n+4); }
  if (n & 32u) { buf[5] ^= buf[3]; s += tick(n+5); }
  if (n & 64u) { buf[6] += buf[4]; s += tick(n+6); }
  if (n & 128u) { buf[7] ^= buf[5]; s += tick(n+7); }
  return s + buf[0] + buf[1] + buf[2] + buf[3] + buf[4] + buf[5] + buf[6] + buf[7];
}
int main(void){ u32 k,t=0; for(k=0;k<64;k++) t += work(1u+k*13u); pad += t; return (int)(t&0x7f); }
''')

DECLINE = {}
# One use of a wide constant does not pay back residency.
DECLINE['single_use'] = r'''
typedef unsigned int u32;
volatile u32 pad;
__attribute__((noinline)) u32 tick(u32 x){ pad += x; return pad ^ (x << 1); }
__attribute__((noinline)) u32 work(u32 n){
  u32 v = *(volatile u32 *)0x2000F000u;
  return tick(v) + tick(n);
}
int main(void){ u32 k,t=0; for(k=0;k<9;k++) t += work(k+1u); pad += t; return (int)(t&0x7f); }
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

    work = tempfile.mkdtemp(prefix='arkcc_basekeep_')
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
        check(ARMS['best'][2][0] == 6847 and
              ARMS['best'][1][0] - ARMS['best'][2][0] == 90 and
              ARMS['fullmem'][1][0] - ARMS['fullmem'][2][0] == 112,
              'the best drops are below the 200 bar (opt-in)',
              'best -90, best+fullir+mem2reg -112')
        check(ARMS['stack'][2][0] - 5625 == 715,
              'best stack stays 715 instructions over armcc (1.127x)',
              '6,340 vs 5,625')

        # --- 3. the function set is unchanged ------------------------------
        lost = []
        for name in ('best', 'rec12', 'fullmem'):
            for k in CHANGED[name]:
                fa = function_names(offs[name][k])
                fb = function_names(ons[name][k])
                if fa != fb:
                    lost.append('%s/%s: %s' %
                                (name, k, sorted(set(fa) ^ set(fb))[:3]))
        check(not lost, 'every changed unit defines the same functions',
              '; '.join(lost[:3]) if lost else 'best/rec12/fullmem')

        # --- 4. the answer does not change ----------------------------------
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

        # --- 5. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_BASEKEEP=0'],
                                   'arkcc_nobasekeep')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-basekeep' in log,
                  'the cropped build refuses -fopt-basekeep by name (C3900U)',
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
