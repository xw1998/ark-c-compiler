#!/usr/bin/env python3
"""Gate for -fopt-tidy (S220, docs/S220TIDY.md).

`-fopt-tidy` is a per-TU text pass over the finished Thumb assembly of the
ARM backend, mounted right after the chainpred pass.  It runs the ten local
peephole rules R1-R10 of the frozen criteria (section 2.2):

  R1   CMP rX,#0 + Bcc -> CBZ/CBNZ rX (low register, in-range target)
  R2   dead compare deletion (flags dead-out, not a branch target)
  R3   literal LDR + PUSH {rA} ... POP {rB} round-trip elimination
       (S220: also when the entry label is branch-only referenced)
  R4   branch threading (B-to-B through a jump-only label)
  R5   MOVW rD,#imm -> MOVS rD,#imm (imm <= 255, flags dead)
  R6a  duplicate narrow load deletion
  R6b  duplicate non-flag-setting ALU deletion
  R7   MOV rH,rL + CMP rH,#imm -> CMP rL,#imm (imm <= 255)
  R8   MOV rA,rB + CBZ/CBNZ rA -> CBZ/CBNZ rB (rB dead-out)
  R9   ADD rD,rX,#imm + LDR/STR [rD] folding (rD dead-out, range-safe)
  R10  MOV rT,#imm + LSL rD,rT,rM -> LSLS rD,rM (rT dead-out, low regs)

What this gate pins:

  1. OFF IS OFF.  `-O2` + the 82 explicit flags + `-fno-opt-tidy` (the
     pre-S219 `-O2` preset: 81 flags) reproduces the S218 totals 4,923
     instructions / 12,192 code bytes / 200,519 text bytes.
  2. WHAT IT IS WORTH.  `-O2` moves the 95 TU corpus to 4,897 instructions
     / 12,124 code bytes / 199,995 text bytes (-68 B, -0.56%), clearing
     the frozen hard goal <= 12,124 B and 96 B below GCC 13.2.1 (12,220 B);
     armcc 5.06u7 is 13,920 B.  Exactly 10 units change text and 8 change
     code bytes (section 2.2 table plus the measured S220 hits), by their
     pinned (insns, code bytes, text bytes) and ON text sha256; no unit
     grows in code bytes or instructions; the other 85 are byte-identical
     in text and code; the function and label sets are preserved in every
     changed unit.
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-unit
     instruction-count pins for the rule shapes (CBZ/CBNZ retargets in
     main, dma_ex, flash_ex; R3 tailfold retargets in cortex/flash/pwr_ex;
     R7/R8 in flash/flash_ex; R9 memory folding in dma_ex/main; R10 shift
     folding in exti/gpio; rcc branch retargets; ll_utils dead CMP and
     duplicate AND).
  4. IT DECLINES WHEN IT MUST.  Negative fixtures (volatile duplicate load,
     large-immediate MOVW, duplicate mask with live result, mask after a
     clobber, tail chain, plus the R7 imm>255, R8 live result, R9 clobbered
     base / call in range / referenced label, R10 live shift-count
     boundaries) stay byte-identical in both arms and return the same
     value, snapshot and sp (unicorn part skipped if missing).
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_TIDY=0
     refuses `-fopt-tidy` by name (C3900U), keeps `-O2` at the 82-flag
     mask (tidy bit 0, the other 81 bits 1), still accepts
     `-fno-opt-tidy`, and its 95 TU `-O2` totals equal the OFF pin.

Usage: run_tidy_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_microfold_tests as MF
import run_o2preset_tests as N

FLAG = '-fopt-tidy'
NOFLAG = '-fno-opt-tidy'

# ON arm = the real `-O2` preset (82 flags, includes tidy).
ON_FLAGS = ['-O2']
# OFF arm = the same explicit 82-flag chain with tidy switched off.
# An explicit -fno-opt-* puts the driver in manual mode, so the 82 flags are
# spelled out and -O2 does NOT expand its preset (see run_o2preset_tests.py).
OFF_FLAGS = ['-O2'] + list(N.F82) + [NOFLAG]

# Pre-S219 `-O2` (the S218 pin; 81 flags): instructions / code / text.
OFF_PIN = (4923, 12192, 200519)
# With tidy in the `-O2` preset.
ON_PIN = (4897, 12124, 199995)
# GCC 13.2.1 -O2 frozen baseline (docs/GCC_BASELINE.md).
GCC_PIN = 12220
# armcc 5.06u7 baseline.
ARMCC_PIN = 13920
# Frozen hard goal.
GOAL = 12124

# unit: (off insns, off code, off text, on insns, on code, on text,
#        on text sha256) -- section 2.2 / section 5 table.
CHANGED = {
    'main.c': (
        65, 180, 2180, 62, 172, 2138,
        '262268f3ba891bafab036331afcf420d2f84ef41583f3f50c2e8275134e2f87d'),
    'stm32f4xx_hal_cortex.c': (
        318, 800, 12849, 317, 800, 12822,
        'f93215e31a4b166839b2f64b25cf83422432d98688494f2c779a20837887ce7b'),
    'stm32f4xx_hal_dma_ex.c': (
        484, 1132, 25555, 473, 1108, 25406,
        '14c6fe7db15b9d1d35e141abf1bf26ec7ab8f9e55c8146af2bd2ee253638c565'),
    'stm32f4xx_hal_exti.c': (
        241, 568, 8532, 241, 564, 8523,
        '7859d7fb4145bb4807dc5f76c773c55f1ed4f32e0a54628c9daa2d484affcd37'),
    'stm32f4xx_hal_flash.c': (
        333, 828, 12872, 332, 824, 12842,
        'f14c67ddd019b9830118e5ea3c0bb3636fb2f216bdd08f2de3ca82ec85780450'),
    'stm32f4xx_hal_flash_ex.c': (
        370, 912, 12913, 368, 908, 12876,
        '6375b6da41d637160fae171b8f31dc86b1c1cfe56dc9672cc859da77913afd03'),
    'stm32f4xx_hal_gpio.c': (
        351, 872, 10241, 351, 868, 10234,
        '65fad335078c5c4e4ef32f758a4e34b2d4a8fd1b60c9c5df97e9bd1e1cfc2dd2'),
    'stm32f4xx_hal_pwr_ex.c': (
        118, 312, 6690, 117, 312, 6655,
        '3296281030994a15f13c719b01f0935189b2c02487ff835069e4e58a6b5c45e4'),
    'stm32f4xx_hal_rcc.c': (
        725, 1844, 26091, 720, 1832, 25943,
        'a338b3970737700050f897dc8ce2abefffbc1f795bbe497e3bf4a3e0cdd684bf'),
    'stm32f4xx_ll_utils.c': (
        274, 696, 11126, 272, 688, 11086,
        '33466c522d7326915d49eeef1ce6c356dcdd7f3d167132d2324de92ad1c31c8c'),
}

CHANGED_CODE = sorted(k for k, pin in CHANGED.items()
                      if pin[1] != pin[4])

# unit: list of (regex, off count, on count) -- text-shape pins.
SHAPE = {
    'main.c': [
        (r'^\s*CBZ r0, \.L_SystemClock_Config_6$', 0, 1),
        (r'^\s*CBZ r1, \.L_SystemClock_Config_6$', 1, 0),
        (r'^\s*CBZ r0, \.L_SystemClock_Config_8$', 0, 1),
        (r'^\s*CBZ r2, \.L_SystemClock_Config_8$', 1, 0),
        (r'^\s*ADD r1, r0, #24$', 1, 0),
        (r'^\s*STR r2, \[r0, #24\]$', 0, 1),
        (r'^\s*STR r2, \[r1\]$', 1, 0),
    ],
    'stm32f4xx_hal_cortex.c': [
        (r'^\s*B \.Ltailfold_0$', 1, 0),
        (r'^\s*BLT \.Ltailfold_0$', 0, 1),
    ],
    'stm32f4xx_hal_dma_ex.c': [
        (r'^\s*ADD r1, r8, #52$', 1, 0),
        (r'^\s*STR r0, \[r8, #52\]$', 0, 1),
        (r'^\s*ADD r5, r5, #16$', 1, 0),
        (r'^\s*ADD r1, r7, #20$', 1, 0),
        (r'^\s*STR r0, \[r5, #16\]$', 0, 1),
        (r'^\s*LDR r0, \[r7, #20\]$', 0, 1),
        (r'^\s*STR r0, \[r7, #20\]$', 0, 1),
        (r'^\s*PUSH \{r0\}$', 4, 0),
        (r'^\s*POP \{r1\}$', 4, 0),
        (r'^\s*LDR r1, \.Llit_ps_5$', 3, 5),
    ],
    'stm32f4xx_hal_exti.c': [
        (r'^\s*MOV r4, #1$', 5, 3),
        (r'^\s*MOV r3, #1$', 0, 2),
        (r'^\s*MOV r2, #1$', 1, 2),
        (r'^\s*MOV r1, #1$', 3, 2),
        (r'^\s*LSL r3, r4, r0$', 2, 0),
        (r'^\s*LSLS r3, r0$', 0, 2),
        (r'^\s*LSL r2, r1, r0$', 1, 0),
        (r'^\s*LSLS r2, r0$', 0, 1),
    ],
    'stm32f4xx_hal_flash.c': [
        (r'^\s*CMP r0, #0$', 0, 1),
        (r'^\s*CMP r9, #0$', 1, 0),
        (r'^\s*B \.L_HAL_FLASH_OB_Unlock_1$', 1, 0),
        (r'^\s*B \.Ltailfold_0$', 2, 2),
    ],
    'stm32f4xx_hal_flash_ex.c': [
        (r'^\s*CMP r0, #0$', 0, 1),
        (r'^\s*CMP r10, #0$', 1, 0),
        (r'^\s*CBNZ r0, \.L_FLASH_OB_UserConfig_0$', 0, 1),
        (r'^\s*CBNZ r7, \.L_FLASH_OB_UserConfig_0$', 1, 0),
        (r'^\s*MOV r7, r0$', 5, 4),
        (r'^\s*LDRB r1, \[r4, #24\]$', 2, 1),
    ],
    'stm32f4xx_hal_gpio.c': [
        (r'^\s*MOV r3, #1$', 2, 0),
        (r'^\s*MOV r4, #1$', 0, 2),
        (r'^\s*LSL r4, r3, r6$', 1, 0),
        (r'^\s*LSL r4, r3, r10$', 1, 0),
        (r'^\s*LSLS r4, r6$', 0, 1),
        (r'^\s*LSLS r4, r7$', 0, 1),
    ],
    'stm32f4xx_hal_pwr_ex.c': [
        (r'^\s*B \.Ltailfold_1$', 1, 0),
        (r'^\s*BPL \.Ltailfold_1$', 0, 1),
    ],
    'stm32f4xx_hal_rcc.c': [
        (r'^\s*B \.L_HAL_RCC_OscConfig_\d+$', 14, 9),
        (r'^\s*BMI \.L_HAL_RCC_OscConfig_186$', 1, 0),
        (r'^\s*BMI \.L_HAL_RCC_OscConfig_170$', 0, 1),
        (r'^\s*BPL \.L_HAL_RCC_OscConfig_170$', 0, 1),
        (r'^\s*BPL \.L_HAL_RCC_OscConfig_198$', 1, 0),
    ],
    'stm32f4xx_ll_utils.c': [
        (r'^\s*CMP r3, #49152$', 1, 0),
        (r'^\s*AND r3, r4, #49152$', 2, 1),
    ],
}

# --- negative fixtures -----------------------------------------------------

NEG_FIXTURE = r"""
typedef unsigned int u32;
typedef unsigned char u8;
volatile u32 neg_word;
#define side (*(volatile u32 *)0x20000200u)
__attribute__((noinline)) u32 vol_dup(u32 x, volatile u8 *p){
  u8 a = *p;
  u8 b = *p;
  side += a + b;
  return a + b + x;
}
__attribute__((noinline)) u32 big_imm(void){
  volatile u32 *p = (volatile u32 *)0x20000400u;
  *p = 5;
  return *p;
}
__attribute__((noinline)) u32 big_movw(u32 x){ return x ^ 0x1234u; }
__attribute__((noinline)) u32 same_mask_twice(u32 x){
  u32 a = x & 0x30000u;
  side += a;
  return (x & 0x30000u) + a;
}
__attribute__((noinline)) u32 mask_changes(u32 x){
  u32 a = x & 0x30000u;
  x += side;
  u32 b = x & 0x30000u;
  side += a;
  return b;
}
__attribute__((noinline)) u32 tail_chain(u32 x){
  u32 r = 0;
  if (x & 1u) r += 1;
  if (x & 2u) r += 2;
  if (x & 4u) r += 4;
  if (x & 8u) r += 8;
  return r + side;
}
__attribute__((noinline)) u32 helper_big(u32 x){
  volatile u32 *p = (volatile u32 *)0x20000300u;
  *p = x;
  *p = *p + 1u;
  *p = *p + 2u;
  *p = *p + 3u;
  *p = *p + 4u;
  *p = *p + 5u;
  *p = *p + 6u;
  return *p + 1u;
}
u32 helper_small(u32 x){ return x + 1u; }
__attribute__((noinline)) u32 r7_imm300(u32 a, u32 b, u32 c, u32 d){
  u32 v0 = a, v1 = b, v2 = c, v3 = d, v4 = a ^ b, v5 = c ^ d;
  side += helper_big(a);
  u32 s = helper_big(b);
  if (s == 300u) {
    side += helper_big(c);
    return v0 + v1 + v2 + v3 + v4 + v5;
  }
  side += helper_big(d);
  return v0 + v1 + v2 + v3 + v4 + v5 + s;
}
__attribute__((noinline)) u32 r8_live(u32 x){
  u32 t = helper_big(x);
  if (t == 0) return 7;
  return t + side;
}
__attribute__((noinline)) u32 r9_rx(u32 *p, u32 x){
  u32 *q = p + 4;
  x = helper_small(x);
  *q = x;
  return x + q[1];
}
__attribute__((noinline)) u32 r9_call(u32 *p, u32 x){
  u32 *q = p + 4;
  u32 v = helper_big((u32)(q - p));
  *q = v;
  return v + q[1] + x;
}
__attribute__((noinline)) u32 r9_lab(u32 *p, u32 n){
  u32 *q = p + 4;
  u32 s = 0;
  while (n != 0u) {
    s += *q;
    q++;
    n--;
  }
  return s;
}
__attribute__((noinline)) u32 r10_rtlive(u32 x){
  u32 k = 3;
  u32 y = k << x;
  return y + (x / k) + side;
}
int main(void){
  u32 v = 7;
  u32 buf[8];
  buf[0] = 1; buf[4] = 2; buf[5] = 3;
  volatile u8 *p = (volatile u8 *)0x20000100u;
  return (int)((vol_dup(1, p) + big_imm() + big_movw(v) +
                same_mask_twice(v) + mask_changes(v) +
                tail_chain(v) + r7_imm300(v, 2, 3, 4) + r8_live(v) +
                r9_rx(buf, v) + r9_call(buf, v) + r9_lab(buf, v) +
                r10_rtlive(v) + side) & 0x7f);
}
"""

NEG_FUNCS = ('vol_dup', 'big_imm', 'big_movw', 'same_mask_twice',
             'mask_changes', 'tail_chain', 'r7_imm300', 'r8_live',
             'r9_rx', 'r9_call', 'r9_lab', 'r10_rtlive')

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

def function_block(text, name):
    lines = text.splitlines()
    out = []
    on = False
    for ln in lines:
        if ln.strip() == name + ':':
            on = True
        elif on and ln.strip().startswith('.size'):
            break
        if on:
            out.append(ln)
    return out

def build_text(arkcc, work, src, flags, tag):
    out = os.path.join(work, '%s.s' % tag)
    cmd = [arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + \
        list(H.COMMON) + ['-S', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return None, (log.strip().splitlines() or ['asm failed'])[0]
    return H.read_text(out), None

def build_object(arkcc, work, src, flags, tag):
    obj = os.path.join(work, '%s.o' % tag)
    cmd = [arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + \
        list(H.COMMON) + ['-c', '-o', obj, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return None, (log.strip().splitlines() or ['obj failed'])[0]
    with open(obj, 'rb') as fh:
        cb = L.code_of(fh.read())
    if cb is None:
        return None, 'bad object header'
    return len(cb), None

def build_image(arkcc, work, src, flags, tag):
    out = os.path.join(work, '%s.bin' % tag)
    cmd = [arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + \
        list(H.COMMON) + ['--vector-table', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return None, (log.strip().splitlines() or ['image failed'])[0]
    with open(out, 'rb') as fh:
        return fh.read(), None

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, flags in (('off', OFF_FLAGS), ('on', ON_FLAGS)):
        txt, err = build_text(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        cb, err = build_object(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s obj: %s' % (tag, err)
        res[tag] = {'text': txt, 'cb': cb}
        if H.HAVE_UNICORN:
            img, err = build_image(arkcc, work, src, flags,
                                   name + '_' + tag)
            if err:
                return 'fixture %s image: %s' % (tag, err)
            st, val, sp, snap, det = L.run_image_sp(img, snap_len=0x200)
            if st != 'returned':
                return 'fixture %s did not return (%s %s)' % (tag, st, det)
            res[tag].update({'val': val, 'sp': sp, 'snap': snap})
    if res['on']['cb'] != res['off']['cb']:
        return 'fixture code bytes changed %d -> %d' % (
            res['off']['cb'], res['on']['cb'])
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

    work = tempfile.mkdtemp(prefix='arkcc_tidy_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off / baseline pin ---------------------------------
        offt, offb, e1 = N.measure(arkcc, work, units, 'off', OFF_FLAGS, 16)
        ont, onb, e2 = N.measure(arkcc, work, units, 'on', ON_FLAGS, 16)
        if e1 or e2:
            check(False, 'the 95 corpus units build in both arms',
                  (e1 + e2)[0][:140])
            return 1
        off_tot = N.totals(offt, offb)
        check(off_tot == OFF_PIN,
              'the tidy-off arm is the pinned pre-S219 -O2 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = N.totals(ont, onb)
        check(on_tot == ON_PIN, 'the -O2 arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == 68, 'the switch saves the pinned 68 code bytes',
              '-%d B (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(on_tot[1] <= GOAL,
              'the -O2 code total clears the frozen goal (<= 12,124 B)',
              '%d B vs %d B (margin %d B)' %
              (on_tot[1], GOAL, GOAL - on_tot[1]))
        check(on_tot[1] < GCC_PIN,
              'the -O2 code total beats GCC 13.2.1 12,220 B',
              '%d / %d = %.4fx' % (on_tot[1], GCC_PIN,
                                   on_tot[1] / float(GCC_PIN)))
        check(on_tot[1] < ARMCC_PIN,
              'the -O2 code total beats armcc 5.06u7 13,920 B',
              '%d / %d = %.4fx' % (on_tot[1], ARMCC_PIN,
                                   on_tot[1] / float(ARMCC_PIN)))

        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == CHANGED_CODE,
              'exactly the pinned 8 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        tchanged = sorted(k for k in offt if offt[k] != ont[k])
        check(tchanged == sorted(CHANGED),
              'exactly the pinned 10 units change text',
              '%d unit(s)' % len(tchanged))
        other = [k for k in offt if k not in CHANGED]
        check(all(offt[k] == ont[k] and offb[k] == onb[k] for k in other),
              'the other 85 units are byte-identical in text and code',
              '85 units')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows in code bytes',
              ', '.join(grew) if grew else 'none')
        insn_grew = [k for k in ont
                     if H.insn_count(ont[k]) > H.insn_count(offt[k])]
        check(not insn_grew, 'no unit grows in instructions',
              ', '.join(insn_grew) if insn_grew else 'none')
        fn_lost = [k for k in CHANGED
                   if MF.function_names(offt[k]) != MF.function_names(ont[k])]
        check(not fn_lost, 'every changed unit keeps its function set',
              ', '.join(fn_lost) if fn_lost else '10 units')
        lab_lost = [k for k in CHANGED
                    if MF.labels_of(offt[k]) != MF.labels_of(ont[k])]
        check(not lab_lost, 'every changed unit keeps its label set',
              ', '.join(lab_lost) if lab_lost else '10 units')
        bad = []
        for k, pin in CHANGED.items():
            got = (H.insn_count(offt.get(k, '')),
                   offb.get(k, -1), len(offt.get(k, '')),
                   H.insn_count(ont.get(k, '')),
                   onb.get(k, -1), len(ont.get(k, '')),
                   hashlib.sha256(
                       ont.get(k, '').encode('utf-8')).hexdigest())
            if got != pin:
                bad.append('%s %s != %s' % (k, got[:6], pin[:6]))
        check(not bad, 'the 10 changed units move by their pinned amounts '
              'and ON text sha256',
              '; '.join(bad[:2]) if bad else
              'insns -26, code -68 B, text -524 B')

        # --- 3. text shape -------------------------------------------------
        sbad = []
        for unit, pats in SHAPE.items():
            for pat, o0, o1 in pats:
                a = len(re.findall(pat, offt[unit], re.M))
                b = len(re.findall(pat, ont[unit], re.M))
                if (a, b) != (o0, o1):
                    sbad.append('%s %s: %d/%d != %d/%d' %
                                (unit, pat, a, b, o0, o1))
        check(not sbad,
              'the changed units match the pinned rule text shapes',
              '; '.join(sbad[:3]) if sbad else
              'R1-R10 shape counts off/on pinned across 10 units')

        # --- 4. negative fixtures ------------------------------------------
        if not H.HAVE_UNICORN:
            skip('the negative fixture executes identically in both arms',
                 'python package unicorn missing')
        got = run_fixture(arkcc, work, 'neg', NEG_FIXTURE)
        if isinstance(got, str):
            check(False, 'the declining fixture builds in both arms', got)
        else:
            check(got['off']['text'] == got['on']['text'] and
                  got['off']['cb'] == got['on']['cb'],
                  'the declining fixture is byte-identical in both arms',
                  'text %d B, code %d B' % (len(got['on']['text']),
                                            got['on']['cb']))
            for fn in NEG_FUNCS:
                b0 = function_block(got['off']['text'], fn)
                b1 = function_block(got['on']['text'], fn)
                if b0 != b1:
                    check(False, 'negative fixture function %s is untouched'
                          % fn)
                    break
            else:
                check(True, 'every negative boundary function is untouched',
                      '/'.join(NEG_FUNCS) + ' identical')
            if H.HAVE_UNICORN:
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        # --- 5. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_TIDY=0'], 'arkcc_notidy')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = N.v_run(cropped, work, [FLAG], 'crop_flag')
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-tidy by name',
                  (log.strip().splitlines() or [''])[0][:90])
            rc, log = N.v_run(cropped, work, [NOFLAG], 'crop_noflag')
            check(rc == 0, 'the cropped build still accepts -fno-opt-tidy')
            rc, log = N.v_run(cropped, work, ['-O2'], 'crop_o2')
            vals = dict(re.findall(r'opt_(\w+)=(\d)', log))
            want = tuple(0 if p == 'tidy' else 1
                         for p in N.PASSES82)
            gotv = tuple(int(vals.get(p, -1)) for p in N.PASSES82)
            check(rc == 0 and gotv == want,
                  'the cropped build keeps -O2 at the 81-flag mask '
                  '(tidy bit 0)',
                  'rc=%d tidy=%s' % (rc, vals.get('tidy')))
            ct, cc, cerrs = N.measure(cropped, work, units, 'crop_o2c',
                                      ['-O2'], 16)
            if cerrs:
                check(False, 'the cropped build compiles the 95 units at -O2',
                      '; '.join(cerrs[:3]))
            else:
                got = N.totals(ct, cc)
                check(got == OFF_PIN,
                      'the cropped build 95 TU -O2 equals the off pin',
                      'insns=%d code=%d text=%d want=%s' %
                      (got + (OFF_PIN,)))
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
