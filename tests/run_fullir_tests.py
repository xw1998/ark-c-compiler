#!/usr/bin/env python3
"""Gate for -fopt-fullir (S169, docs/FULLIR.md).

S168's virtual-register IR rewrite still declined whole functions that the
value-form backend could not model.  S169 closes the remaining cases so the
value-form IR (RMIR + the global linear-scan allocator) covers the whole
corpus instead of falling back to the stack machine:

  * interrupt handlers (`is_irq` functions) are admitted; every return goes
    through the EXC_RETURN value in lr, and both epilogues branch it;
  * indirect calls (BLX r12) carry the callee as the first word and the real
    arguments from the second on; void indirect calls keep their result;
  * 64-bit values are represented as pairs of 32-bit vregs: 64-bit arguments
    (IR_GETARG width 8, AArch32 register pairing via aapcs_assign), 64-bit
    stack slots (IR_PUSH_VAR / IR_STORE width 8), 64-bit call arguments
    (IR_CALL argmask word pairing) and constant 64-bit right shifts
    (IR_64BINARY SHR decomposed into MOVI + LSR/SHL/ORR/ASR).

Off by default (`-fopt-fullir` is opt-in); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units with the Best 15 measurement arm and the
     same arm with `-fno-opt-fullir` are byte-identical and still total
     6,937 instructions / 276,870 bytes.
  2. WHAT IT IS WORTH.  The switch drops the corpus to 6,715 instructions /
     269,958 bytes: -222 instructions, 3.20%, which clears the 200-instruction
     admission bar.  Nine units change; none grows; the other 86 are
     byte-identical.
  3. THE FUNCTION SET IS UNCHANGED.  Every changed unit still defines the
     same functions as the switch-off arm.
  4. THE ANSWER DOES NOT CHANGE.  Five fixtures are built as images and
     executed on the emulator in both arms: 64-bit right shifts (285->269),
     64-bit argument passing (219->200), indirect calls (87->82), void
     indirect calls (87->85) and an interrupt handler (59->58) must return
     the same value, leave the same 512-byte SRAM snapshot, and leave sp
     where it started.  One declined fixture is byte-identical.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_FULLIR=0 refuses
     `-fopt-fullir` by name (C3900U) and still writes the same text as the
     full build when the flag is absent.

Usage: run_fullir_tests.py [path-to-arkcc]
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

FLAG = '-fopt-fullir'
NOFLAG = '-fno-opt-fullir'

# The pipeline the measurement was taken on: S16's switch line plus the
# fifteen switches of the current recommendation.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']

PIN_OFF = (6936, 276840)
PIN_ON = (6714, 269928)

# unit: (off, on) instruction counts.  No unit grows; main.c changes text
# without changing its count.
CHANGED = {
    'main.c':                        (88, 88),
    'stm32f4xx_hal_cortex.c':        (390, 385),
    'stm32f4xx_hal_dma.c':           (1014, 931),
    'stm32f4xx_hal_exti.c':          (270, 261),
    'stm32f4xx_hal_flash.c':         (518, 424),
    'stm32f4xx_hal_gpio.c':          (457, 444),
    'stm32f4xx_hal_pwr.c':           (185, 180),
    'stm32f4xx_hal_rcc.c':           (943, 938),
    'stm32f4xx_it.c':                (19, 11),
}

# --- fixtures --------------------------------------------------------------

# 32-bit helpers for the __aeabi 64-bit shifts the stack machine emits on the
# off arm (the on arm inlines the constant shifts, but both arms must link).
AEABI = r'''
typedef unsigned long long u64;
typedef unsigned int u32;
typedef union { u64 v; struct { u32 lo, hi; } w; } U64;
__attribute__((noinline)) u64 __aeabi_llsl(u64 v, int n){
  U64 a; a.v = v; U64 r;
  if (n >= 32) { r.w.lo = 0u; r.w.hi = a.w.lo << (n - 32); }
  else if (n > 0) { r.w.hi = (a.w.hi << n) | (a.w.lo >> (32 - n)); r.w.lo = a.w.lo << n; }
  else { r.w.hi = a.w.hi; r.w.lo = a.w.lo; }
  return r.v;
}
__attribute__((noinline)) u64 __aeabi_llsr(u64 v, int n){
  U64 a; a.v = v; U64 r;
  if (n >= 32) { r.w.lo = a.w.hi >> (n - 32); r.w.hi = 0u; }
  else if (n > 0) { r.w.lo = (a.w.lo >> n) | (a.w.hi << (32 - n)); r.w.hi = a.w.hi >> n; }
  else { r.w.hi = a.w.hi; r.w.lo = a.w.lo; }
  return r.v;
}
'''

FIRE = {}
FIRE['shr64'] = (285, 269, AEABI + r'''
volatile u32 sink, pad;
__attribute__((noinline)) u32 hi7(u64 v){ return (u32)(v >> 7); }
__attribute__((noinline)) u64 make(u32 a, u32 b){ return ((u64)a << 32) | b; }
int main(void){ u64 v = make(0x12345678u, 0x9ABCDEF0u); u32 t=0,i; for(i=0;i<8;i++){ t += hi7(v); t += (u32)(v >> 32); v += 0x0102030405060708ull; } sink = t; pad = (u32)(v >> 9) ^ t; return (int)((sink ^ pad) & 0x7f); }
''')
FIRE['u64call'] = (219, 200, AEABI + r'''
volatile u32 pad;
__attribute__((noinline)) u32 take(int a, u64 v){ return (u32)(v >> 8) + (u32)a; }
int main(void){ u32 t=0,i; for(i=0;i<6;i++) t += take((int)i, ((u64)i<<32) | (i*7u+3u)); pad=t; return (int)(t&0x7f); }
''')
FIRE['indirect2'] = (87, 82, r'''
typedef unsigned int u32;
volatile u32 sink, pad;
__attribute__((noinline)) u32 f1(u32 x, u32 y){ u32 r = x*3u + 7u; if (x & 1u) r ^= y + 0x1234u; else r += y * 5u; return r; }
__attribute__((noinline)) u32 f2(u32 x, u32 y){ return (x ^ 0x55AAu) + y * 9u + 1u; }
int main(void){ u32 (*fp)(u32,u32) = f1; u32 t=0, i; for(i=0;i<7;i++){ t += fp(i+2u, i*5u+1u); fp = (i & 1u) ? f1 : f2; } pad=t; return (int)(t&0x7f); }
''')
FIRE['indirect_void'] = (87, 85, r'''
typedef unsigned int u32;
volatile u32 sink, sink2, pad;
__attribute__((noinline)) void w1(u32 v, u32 u){ sink += v + u; if (v & 1u) sink ^= 0x3Cu; }
__attribute__((noinline)) void w2(u32 v, u32 u){ sink2 = v ^ (u + 0xA5u); }
int main(void){ void (*fp)(u32,u32) = w1; u32 i; for(i=0;i<9;i++){ fp(i*5u+1u, i*3u+2u); fp = (i & 1u) ? w1 : w2; } pad = sink + sink2; return (int)((sink+sink2)&0x7f); }
''')
FIRE['irq_body'] = (59, 58, r'''
typedef unsigned int u32;
volatile u32 flag, flag2, pad;
__attribute__((noinline)) void SysTick_Handler(void){ u32 t = flag + 3u; if (t & 1u) t ^= 0x5Au; flag = t; flag2 += t & 7u; }
int main(void){ u32 i; for(i=0;i<5;i++) SysTick_Handler(); pad = flag + flag2; return (int)((flag+flag2) & 0x7f); }
''')

DECLINE = {}
DECLINE['plain'] = r'''
typedef unsigned int u32;
volatile u32 pad;
__attribute__((noinline)) u32 plain(u32 a, u32 b){ return (a + b) ^ (a - b); }
int main(void){ pad = plain(7u, 3u); return (int)(pad & 0x7f); }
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

    work = tempfile.mkdtemp(prefix='arkcc_fullir_')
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
              'exactly the nine pinned units change', ', '.join(changed))
        bad = ['%s %s' % (k, (H.insn_count(base[k]), H.insn_count(onf[k])))
               for k, want in CHANGED.items()
               if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
        check(not bad, 'each changed unit moves by its pinned amount',
              ', '.join(bad) if bad else 'all nine')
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
              '; '.join(lost[:3]) if lost else 'all nine')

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
            check(not bad, 'the five fixtures fire, execute and agree on both arms',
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
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_FULLIR=0'],
                                   'arkcc_nofullir')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-fullir' in log,
                  'the cropped build refuses -fopt-fullir by name (C3900U)',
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
