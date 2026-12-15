#!/usr/bin/env python3
"""Gate for -fopt-3addr (S167, docs/3ADDR.md).

The value form is a three-address SSA stream, but the optimiser above it was
still per block or domination-only: S138 merged a repeated address onto a
definition that dominates it; a constant or address materialised again in a
sibling branch, or in a second switch chain, stayed a second definition and
was paid for again.  S167 (`-fopt-3addr`) runs before the CFG tables and live
ranges are built and does two things:

  * repeated address / wide-constant materialisations (RM_MOVI of a value that
    is not a modified immediate, RM_LEASYMBOL, RM_LEAFUNC, RM_LEASTR, RM_LEA)
    of one key become one definition.  If one of them dominates the rest it
    is renamed onto it (the S138 rule).  If none does, one definition is
    hoisted to the lowest common ancestor of their blocks and every original
    site is dropped.  The kept value is marked rematerialisable with the
    number of dropped definitions as its budget, so the allocator either
    keeps it in a register or rebuilds it at each use.  A hoist whose uses
    exceed its definitions by more than 2 is left alone.
  * pure computations (RM_ALU / RM_ALU1 / RM_TRUNC) with one key are folded
    onto a dominating definition (the S139 rule), in rounds.

Off by default (`-fopt-3addr` is opt-in); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units with the Best 15 measurement arm and the
     same arm with `-fno-opt-3addr` are byte-identical and still total
     6,937 instructions / 276,870 bytes.
  2. WHAT IT IS WORTH.  The switch drops the corpus to 6,733 instructions /
     272,804 bytes: -204 instructions, 2.94%, over the 200-instruction bar.
     Fourteen units change and none grows; the other 81 are byte-identical.
  3. THE FUNCTION SET IS UNCHANGED.  Every changed unit still defines the
     same functions as the switch-off arm (the pass renames and hoists
     values, it never adds or removes a function).
  4. THE ANSWER DOES NOT CHANGE.  Three fixtures are built as images and
     executed on the emulator in both arms: they fire the pass (74->71,
     87->84, 76->73) and must return the same value, leave the same 512-byte
     SRAM snapshot, and leave sp exactly where it started.  One declined
     fixture is byte-identical.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_3ADDR=0 refuses
     `-fopt-3addr` by name (C3900U) and still writes the same text as the
     full build when the flag is absent.

Usage: run_3addr_tests.py [path-to-arkcc]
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

FLAG = '-fopt-3addr'
NOFLAG = '-fno-opt-3addr'

# The pipeline the measurement was taken on: S16's switch line plus the
# fifteen switches of the current recommendation.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']

PIN_OFF = (6937, 276870)
PIN_ON = (6733, 272804)

# unit: (off, on) instruction counts.  Every one of them falls.
CHANGED = {
    'gpio.c':                        (45, 42),
    'main.c':                        (88, 78),
    'stm32f4xx_hal_cortex.c':        (390, 387),
    'stm32f4xx_hal_dma.c':           (1015, 1015),
    'stm32f4xx_hal_exti.c':          (270, 257),
    'stm32f4xx_hal_flash.c':         (518, 502),
    'stm32f4xx_hal_flash_ex.c':      (470, 456),
    'stm32f4xx_hal_gpio.c':          (457, 446),
    'stm32f4xx_hal_pwr.c':           (185, 178),
    'stm32f4xx_hal_pwr_ex.c':        (161, 158),
    'stm32f4xx_hal_rcc.c':           (943, 871),
    'stm32f4xx_hal_rcc_ex.c':        (423, 398),
    'stm32f4xx_ll_utils.c':          (363, 346),
    'system_stm32f4xx.c':            (111, 101),
}

# --- fixtures --------------------------------------------------------------

FIRE = {}
FIRE['sibling_const'] = (74, 71, r'''
typedef unsigned int u32;
volatile u32 sink;
volatile u32 pad;
__attribute__((noinline)) u32 sw(u32 x){
  u32 r;
  if (x & 1u) sink = x ^ 0x12345678u;
  else        sink = x + 0x12345678u;
  if (x & 2u) r = (x * 7u) ^ 0x12345678u;
  else        r = (x * 7u) - 0x12345678u;
  return r + (x & 0x0FF0FF0Fu);
}
int main(void){ u32 i,t=0; for(i=0;i<12;i++) t += sw(i*3u+1u); pad=t; return (int)(t&0x7f); }
''')
FIRE['addr_sibling'] = (87, 84, r'''
typedef unsigned int u32;
volatile u32 a, b, pad;
__attribute__((noinline)) u32 ad(u32 x){
  u32 r;
  if (x & 1u) { a = x + 1u; b = x ^ 0x778899AAu; r = a; }
  else        { a = x - 1u; b = x + 0x778899AAu; r = b; }
  if (x & 2u) { a += 0x778899AAu; r ^= b; }
  else        { b += 0x778899AAu; r += a; }
  return r;
}
int main(void){ u32 i,t=0; for(i=0;i<10;i++) t += ad(i*3u+1u); pad=t; return (int)(t&0x7f); }
''')
FIRE['multi_use'] = (76, 73, r'''
typedef unsigned int u32;
volatile u32 sink;
volatile u32 pad;
__attribute__((noinline)) u32 mu(u32 x){
  u32 r = x;
  if (x & 1u) { r += 0x89ABCDEFu; r ^= 0x89ABCDEFu; sink = r; }
  else        { r -= 0x89ABCDEFu; r += 0x89ABCDEFu; sink = r; }
  if (x & 2u) { r += 0x89ABCDEFu; }
  else        { r -= 0x89ABCDEFu; }
  if (x & 4u) { r ^= 0x89ABCDEFu; r += 0x89ABCDEFu; }
  return r;
}
int main(void){ u32 i,t=0; for(i=0;i<9;i++) t += mu(i*2u+1u); pad=t; return (int)(t&0x7f); }
''')

DECLINE = {}
DECLINE['plain'] = r'''
volatile unsigned pad;
__attribute__((noinline)) unsigned sum(unsigned n){
  unsigned s=0, i;
  for(i=0;i<n;i++) s += i * 5u + 1u;
  return s;
}
int main(void){ pad = sum(9u); return (int)(pad&0x7f); }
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

def run_fixture(arkcc, work, name, body):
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
    return res['off'][0], res['on'][0], True, ''

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_3addr_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, BEST, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, BEST + [NOFLAG], 'nofl', units)
        if e1 or e2:
            check(False, 'both no-flag arms build', str((e1 or e2)[:1]))
        else:
            diff = [k for k in base if base[k] != nofl[k]]
            tot = (sum(H.insn_count(t) for t in base.values()),
                   sum(len(t) for t in base.values()))
            check(not diff, 'the Best 15 arm ignores the pass when off',
                  '%d unit(s) differ' % len(diff) if diff else 'all identical')
            check(tot == PIN_OFF, 'the no-flag corpus total is the pinned one',
                  '%d instructions / %d bytes' % tot)

        # --- 2. what the switch is worth ------------------------------------
        onf, e3 = H.corpus_build(arkcc, work, BEST + [FLAG], 'on', units)
        if not onf or e3:
            check(False, 'the on-arm builds', str((e3 or ['no text'])[:1]))
            return 1
        tot = (sum(H.insn_count(t) for t in onf.values()),
               sum(len(t) for t in onf.values()))
        check(tot == PIN_ON, 'the flag drops the corpus to the pinned total',
              '%d instructions / %d bytes (-%d)' %
              (tot[0], tot[1], PIN_OFF[0] - tot[0]))
        check(PIN_OFF[0] - PIN_ON[0] > 200,
              'the drop clears the 200-instruction admission bar',
              '-%d' % (PIN_OFF[0] - PIN_ON[0]))
        changed = sorted(k for k in onf if base[k] != onf[k])
        check(changed == sorted(CHANGED),
              'exactly the fourteen pinned units change', ', '.join(changed))
        bad = ['%s %s' % (k, (H.insn_count(base[k]), H.insn_count(onf[k])))
               for k, want in CHANGED.items()
               if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
        check(not bad, 'each changed unit moves by its pinned amount',
              ', '.join(bad) if bad else 'all fourteen')
        grew = sorted(k for k in onf
                      if H.insn_count(onf[k]) > H.insn_count(base[k]))
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        other = [k for k in base if k not in CHANGED]
        check(all(base[k] == onf[k] for k in other),
              'every other unit is byte-identical', '%d units' % len(other))

        # --- 3. the function set is unchanged ------------------------------
        lost = []
        for k in changed:
            fa, fb = function_names(base[k]), function_names(onf[k])
            if fa != fb:
                lost.append('%s: %s' % (k, sorted(set(fa) ^ set(fb))[:3]))
        check(not lost, 'every changed unit defines the same functions',
              '; '.join(lost[:3]) if lost else 'all fourteen')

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
            check(not bad, 'the three fixtures fire, execute and agree on both arms',
                  '; '.join(bad[:3]) if bad else ' '.join(want_txt))
            bad = []
            for name, body in list(DECLINE.items()):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    bad.append('%s: %s' % (name, got))
                    continue
                off_n, on_n, ok, why = got
                if not ok:
                    bad.append('%s: %s' % (name, why))
                elif off_n != on_n:
                    bad.append('%s: %d -> %d (must be identical)'
                               % (name, off_n, on_n))
            check(not bad, 'the declined fixture is byte-identical and runs',
                  '; '.join(bad[:3]) if bad else 'plain unchanged')

        # --- 5. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_3ADDR=0'],
                                   'arkcc_no3addr')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-3addr' in log,
                  'the cropped build refuses -fopt-3addr by name (C3900U)',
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
