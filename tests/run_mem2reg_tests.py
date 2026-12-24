#!/usr/bin/env python3
"""Gate for -fopt-mem2reg (S170, docs/MEM2REG.md).

The value-form IR rewrite (S167-S169) admits a function only when every
operand already names a positive promoted virtual slot.  Two classes of
ordinary C locals were still kept on memory instead of being promoted:

  * non-address-taken `volatile` locals (`volatile u32 t;`).  Their address
    is never taken, so no outside observer can see them; the slot is now
    promoted unless the address escapes or the type is COMPLEX / 64-bit.
    Volatile *peripheral* reads (IR_LOAD_IDX with IR_AUX_VOLATILE) and
    volatile globals stay on memory.
  * negative slot operands (`IR_PUSH_VAR` / `IR_STORE` / call arguments /
    indexed sources before `rme_slotize` renumbers them).  The slotization
    pass now runs before the shape check (`rme_eligible`) when the switch is
    on, so those functions are admitted instead of being declined whole.

Off by default (`-fopt-mem2reg` is opt-in, the gain is below the 200-
instruction admission bar); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units with the Best 15 arm, and with the
     Best 15 + fullir arm, are byte-identical with and without
     `-fno-opt-mem2reg`; the totals are the pinned 6,939 / 268,964 and
     6,717 / 262,052.
  2. WHAT IT IS WORTH.  On the Best 15 + fullir arm the switch drops the
     corpus to 6,605 instructions / 259,027 bytes: -112 instructions, 1.67%
     (-3,025 bytes).  That is below the 200 bar, which is why the switch is
     opt-in and not in the recommended pipeline.  Ten units change; none
     grows; the other 85 are byte-identical.
  3. THE FUNCTION SET IS UNCHANGED.  Every changed unit still defines the
     same functions as the switch-off arm.
  4. THE ANSWER DOES NOT CHANGE.  Four fixtures that the off arm declines
     (volatile local, indexed source, stored value, call argument) are built
     as images and executed on the emulator in both arms: 70->59, 83->82,
     72->68, 118->115.  Each must return the same value, leave the same
     512-byte SRAM snapshot, and leave sp where it started.  One declined
     fixture (address-taken local struct) is byte-identical and runs.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_MEM2REG=0
     refuses `-fopt-mem2reg` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_mem2reg_tests.py [path-to-arkcc]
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

FLAG = '-fopt-mem2reg'
NOFLAG = '-fno-opt-mem2reg'

# The pipeline the measurement was taken on: S16's switch line plus the
# fifteen switches of the current recommendation, with -fopt-fullir on.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']
BASE = BEST + ['-fopt-fullir']

PIN_BEST = (6939, 268964)
PIN_OFF = (6717, 262052)
PIN_ON = (6605, 259027)

# unit: (off, on) instruction counts.  No unit grows.
CHANGED = {
    'gpio.c':                        (45, 36),
    'main.c':                        (88, 77),
    'stm32f4xx_hal_dma.c':           (931, 930),
    'stm32f4xx_hal_flash_ex.c':      (470, 467),
    'stm32f4xx_hal_gpio.c':          (444, 423),
    'stm32f4xx_hal_msp.c':           (22, 11),
    'stm32f4xx_hal_pwr.c':           (180, 172),
    'stm32f4xx_hal_pwr_ex.c':        (161, 143),
    'stm32f4xx_hal_rcc.c':           (938, 920),
    'stm32f4xx_hal_rcc_ex.c':        (426, 414),
}

# --- fixtures --------------------------------------------------------------

FIRE = {}
# Non-address-taken volatile local: off keeps every access on memory, on
# promotes it to a register.
FIRE['vol_local'] = (70, 59, r'''
typedef unsigned int u32;
volatile u32 sink, pad;
__attribute__((noinline)) u32 calc(u32 a, u32 b){
  volatile u32 t;
  t = a * 3u + b;
  if (t & 4u) t ^= 0x55u;
  t += (t >> 2);
  return t;
}
int main(void){ u32 i,s=0; for(i=0;i<9;i++) s+=calc(i+1u, i*7u); pad=s; return (int)(s&0x7f); }
''')
# Indexed source with a negative slot operand (`idx_srcneg`).
FIRE['idx_a'] = (83, 82, r'''
typedef unsigned int u32;
volatile u32 pad;
u32 tab[8] = {11u,22u,33u,44u,55u,66u,77u,88u};
u32 work(u32 x){ return x*3u + 1u; }
int main(void){ u32 i,s=0; for(i=0;i<7;i++){ tab[1] = i; s += tab[1] + work(i); } pad+=s; return (int)(s&0x7f); }
''')
# Stored value with a negative slot operand (`store_srcneg`).
FIRE['call_b'] = (72, 68, r'''
typedef unsigned int u32;
volatile u32 pad;
__attribute__((noinline)) u32 cal(u32 x){ return x*3u + 1u; }
int main(void){ u32 i,s=0; for(i=0;i<9;i++){ s += cal(i*5u+2u) + cal(i) + (u32)i; } pad+=s; return (int)(s&0x7f); }
''')
# Call argument with a negative slot operand (`call_argneg`).
FIRE['call_arg'] = (118, 115, r'''
typedef unsigned int u32;
volatile u32 pad;
u32 tab[6] = {11u,22u,33u,44u,55u,66u};
__attribute__((noinline)) void set_sector(u32 a, u32 idx){ pad += a + idx; }
__attribute__((noinline)) u32 loop(u32 a){
  int idx;
  for (idx = 0; idx < 4; idx++) { set_sector(a, (u32)idx); }
  return (u32)idx + a;
}
u32 pick(u32 a){
  int idx;
  u32 s = 0;
  for (idx = 0; idx < 4; idx++) { s += tab[(u32)idx + (a & 1u)] + (u32)idx; }
  return s + (u32)idx;
}
int main(void){ u32 i,s=0; for(i=0;i<5;i++){ s+=loop(i*7u+1u); s+=pick(i);} pad+=s; return (int)(s&0x7f); }
''')

DECLINE = {}
# Address-taken local struct: the slot must stay in memory (needs SROA /
# copy-in-out, out of scope for this pass).
DECLINE['addr_taken'] = r'''
typedef unsigned int u32;
struct P { u32 x, y; };
volatile u32 pad;
__attribute__((noinline)) u32 sum(struct P *p){ return p->x + p->y; }
__attribute__((noinline)) u32 use(u32 a, u32 b){ struct P p; p.x=a+1u; p.y=b*3u; return sum(&p); }
int main(void){ u32 i,s=0; for(i=0;i<9;i++) s+=use(i+2u, i+5u); pad=s; return (int)(s&0x7f); }
'''

# --- helpers ---------------------------------------------------------------
# (same helpers as run_fullir_tests.py)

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
        txt, err = H.build_asm(arkcc, work, src, BASE + fl, name + '_' + tag)
        if err:
            return 'asm: ' + err
        img, err = H.build_image(arkcc, work, src, BASE + fl, name + '_' + tag)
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

    work = tempfile.mkdtemp(prefix='arkcc_mem2reg_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, BASE, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, BASE + [NOFLAG], 'nofl', units)
        best, e3 = H.corpus_build(arkcc, work, BEST, 'best', units)
        bestn, e4 = H.corpus_build(arkcc, work, BEST + [NOFLAG], 'bestn', units)
        if e1 or e2 or e3 or e4:
            check(False, 'all no-flag arms build', str((e1 or e2 or e3 or e4)[:1]))
        else:
            diff = [k for k in base if base[k] != nofl[k]]
            tot = (sum(H.insn_count(t) for t in base.values()),
                   sum(len(t) for t in base.values()))
            check(not diff, 'the Best 15 + fullir arm ignores the pass when off',
                  '%d unit(s) differ' % len(diff) if diff else 'all identical')
            check(tot == PIN_OFF, 'the no-flag corpus total is the pinned one',
                  '%d instructions / %d bytes' % tot)
            diff = [k for k in best if best[k] != bestn[k]]
            totb = (sum(H.insn_count(t) for t in best.values()),
                    sum(len(t) for t in best.values()))
            check(not diff, 'the Best 15 arm ignores the pass when off',
                  '%d unit(s) differ' % len(diff) if diff else 'all identical')
            check(totb == PIN_BEST, 'the Best 15 total is the pinned one',
                  '%d instructions / %d bytes' % totb)

        # --- 2. what the switch is worth ------------------------------------
        onf, e5 = H.corpus_build(arkcc, work, BASE + [FLAG], 'on', units)
        if not onf or e5:
            check(False, 'the on-arm builds', str((e5 or ['no text'])[:1]))
            return 1
        tot = (sum(H.insn_count(t) for t in onf.values()),
               sum(len(t) for t in onf.values()))
        check(tot == PIN_ON, 'the flag drops the corpus to the pinned total',
              '%d instructions / %d bytes (-%d, -%d bytes)' %
              (tot[0], tot[1], PIN_OFF[0] - tot[0], PIN_OFF[1] - tot[1]))
        check(PIN_OFF[0] - PIN_ON[0] == 112,
              'the drop is 112 instructions, below the 200 bar (opt-in)',
              '-%d' % (PIN_OFF[0] - PIN_ON[0]))
        changed = sorted(k for k in onf if base[k] != onf[k])
        check(changed == sorted(CHANGED),
              'exactly the ten pinned units change', ', '.join(changed))
        bad = ['%s %s' % (k, (H.insn_count(base[k]), H.insn_count(onf[k])))
               for k, want in CHANGED.items()
               if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
        check(not bad, 'each changed unit moves by its pinned amount',
              ', '.join(bad) if bad else 'all ten')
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
              '; '.join(lost[:3]) if lost else 'all ten')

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
            check(not bad, 'the four fixtures fire, execute and agree on both arms',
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
            check(not bad, 'the declined fixture is byte-identical and runs',
                  '; '.join(bad[:3]) if bad else 'addr_taken unchanged')

        # --- 5. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_MEM2REG=0'],
                                   'arkcc_nomem2reg')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-mem2reg' in log,
                  'the cropped build refuses -fopt-mem2reg by name (C3900U)',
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
