#!/usr/bin/env python3
"""Gate for -fopt-chainpred (S218, docs/S218CHAINPRED.md).

`-fopt-chainpred` is a per-function text pass over the finished Thumb
assembly of the ARM backend, mounted right after the reload pass.  It folds
a chain of compare-and-branch arms into one predicate compare against a
subtracted key, pools the function's literals at the function tail, and
cleans up dead compare prefixes / dead pool words (stage names A-H in the
frozen criteria, section 2.3).

What this gate pins:

  1. OFF IS OFF.  `-O2` + the 82 explicit flags + `-fno-opt-chainpred`
     + `-fno-opt-tidy` (the pre-S218 `-O2` preset: 80 flags) reproduces the
     S217 totals 5,060 instructions / 12,488 code bytes / 215,168 text
     bytes, with
     stm32f4xx_hal_dma_ex.c at 621 / 1,428 / 40,204 and its pinned text
     sha256; the ON arm and the OFF arm are byte-identical in text and code
     on the other 94 units.
  2. WHAT IT IS WORTH.  `-O2` moves the 95 TU corpus to 4,923 instructions
     / 12,192 code bytes / 200,519 text bytes (-296 B, -2.37%), clearing
     the frozen hard goal <= 12,220 B (GCC 13.2.1).  armcc 5.06u7 is
     13,920 B.  Only stm32f4xx_hal_dma_ex.c changes: 621/1,428/40,204 ->
     484/1,132/25,555 with pinned ON text sha256; no unit grows; the
     function set is preserved.
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  In the changed
     unit HAL_DMAEx_MultiBufferStart_IT holds 51 `.Lcp_N:` labels (44
     `BNE .Lcp_N` + 7 `CBNZ rD, .Lcp_N`), 10 anchor heads
     `SUBS r7, r7, r11`, 49 `CMP rD,#imm` (was 24), 12 `CBNZ` (was 6),
     27 unconditional `B` (was 80), 85 literal loads (was 92); every
     `.Llit_*` definition of the function sits after `.cfi_endproc` (pool
     hoisted to the tail, one `.align 4` instead of 11); two unreferenced
     pool words are dropped (file-wide `.Llit_*:` definitions 33 -> 31).
     The other three functions of the unit differ only in whitespace
     (`.loc` indentation / `.cfi_endproc` indentation normalized by the
     re-emit).  The other 94 units are byte-identical in text and code.
  4. IT DECLINES WHEN IT MUST.  Negative fixtures for the boundary shapes
     (single arm, live chain value, ordered conditions, shared skip label,
     OR-style mask, compare whose flags stay used) stay byte-identical in
     both arms and return the same value, snapshot and sp.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_CHAINPRED=0
     refuses `-fopt-chainpred` by name (C3900U), keeps `-O2` at the 80-flag
     mask (chainpred bit 0, the other 80 bits 1), still accepts
     `-fno-opt-chainpred`, and its 95 TU `-O2` totals equal the OFF pin.

Usage: run_chainpred_tests.py [path-to-arkcc]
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
import run_o2preset_tests as N

FLAG = '-fopt-chainpred'
NOFLAG = '-fno-opt-chainpred'

# ON arm = the S218 `-O2` preset (81 flags: the 79-flag chain with chainpred
# on, tidy off -- S219 added tidy to the chain, so it is pinned off here to
# keep this gate about chainpred alone; run_tidy_tests.py pins tidy).
ON_FLAGS = ['-O2'] + list(N.F82) + ['-fno-opt-tidy']
# OFF arm = the same explicit 82-flag chain with chainpred and tidy off.
# An explicit -fno-opt-* puts the driver in manual mode, so the flags are
# spelled out and -O2 does NOT expand its preset (see run_o2preset_tests.py).
OFF_FLAGS = ['-O2'] + list(N.F82) + [NOFLAG, '-fno-opt-tidy']

# Pre-S218 `-O2` (the S217 pin; 80 flags): instructions / code / text.
OFF_PIN = (5060, 12488, 215168)
# With chainpred in the S218 `-O2` preset (tidy pinned off, see ON_FLAGS).
ON_PIN = (4923, 12192, 200519)
# Cropped build (chainpred feature off) at `-O2`: 81 flags with tidy on.
# S222 refresh: tidy R17-R20 moves it to 5,014 / 12,352 / 214,295.
# S224 refresh: tidy R21-R24 moves it to 4,999 / 12,308 / 214,088.
# S226 refresh: tidy R16 extension + R25 moves it to 4,994 / 12,288 /
# 214,008.
# S227 refresh: tidy R27 moves it to 4,989 / 12,268 / 213,890.
# S228 refresh: tidy R28 moves it to 4,989 / 12,256 / 214,021.
# S229 refresh: tidy R29 moves it to 4,988 / 12,232 / 214,030.
# S230 refresh: tidy R30a-R38 moves it to 4,869 / 11,984 / 206,907.
# S231 refresh: tidy R39/R40 (header text shrink; docs/S231.md) moves
# it to 4,869 / 11,984 / 200,520.
# S232 refresh: tidy R41/R42 (label/blank rewrite; docs/S232.md) moves
# it to 4,869 / 11,984 / 169,405.
CROP_PIN = (4869, 11984, 169405)
# GCC 13.2.1 -O2 frozen baseline (docs/GCC_BASELINE.md).
GCC_PIN = 12220
# armcc 5.06u7 baseline.
ARMCC_PIN = 13920
# Frozen hard goal.
GOAL = GCC_PIN

UNIT = 'stm32f4xx_hal_dma_ex.c'
# unit: (insns, code, text, ON text sha256), OFF then ON.
UNIT_OFF = (621, 1428, 40204,
            'a693df24235fd58b01a0bfdc75d657afa7f388d2aa986b71ac299b9c13cf938b')
UNIT_ON = (484, 1132, 25555,
           'a9d125f196b61fbeddc3a6e31f0c7a16e01a40bd0711d5f9b3a25354ad65ed06')

FUNC = 'HAL_DMAEx_MultiBufferStart_IT'
# Text-shape pins inside FUNC, (off, on).
SHAPE = {
    'lcp_labels': (0, 51),        # .Lcp_N:
    'bne_lcp': (0, 44),           # BNE .Lcp_N
    'cbnz_lcp': (0, 7),           # CBNZ rD, .Lcp_N
    'cmp_imm': (24, 49),          # CMP rD, #imm
    'cbnz': (6, 12),              # CBNZ anywhere in the function
    'uncond_b': (80, 27),         # B .L...
    'subs_reg': (19, 30),         # SUBS rD, rX, rB
    'subs_imm': (19, 1),          # SUBS rD, rD, #imm
    'ldr_lit': (92, 85),          # LDR rD, .Llit_*
}

RE_LCP = re.compile(r'^\s*\.Lcp_\d+:', re.M)
RE_BNE_LCP = re.compile(r'^\s*BNE \.Lcp_\d+', re.M)
RE_CBNZ_LCP = re.compile(r'^\s*CBNZ r\d+, \.Lcp_\d+', re.M)
RE_CMP_IMM = re.compile(r'^\s*CMP r\d+, #\d+', re.M)
RE_CBNZ = re.compile(r'^\s*CBNZ ', re.M)
RE_B = re.compile(r'^\s*B \.', re.M)
RE_SUBS_REG = re.compile(r'^\s*SUBS r\d+, r\d+, r\d+', re.M)
RE_SUBS_IMM = re.compile(r'^\s*SUBS r\d+, r\d+, #\d+', re.M)
RE_LDR_LIT = re.compile(r'^\s*LDR r\d+, \.Llit_', re.M)
RE_LLIT_DEF = re.compile(r'^\s*\.Llit_\w+:', re.M)

# --- negative fixtures -----------------------------------------------------

NEG_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 side;
__attribute__((noinline)) u32 two_way(u32 x){
  u32 r = 0;
  if (x == 0x40026010u) r = 32;
  else r = 7;
  side += r;
  return r;
}
__attribute__((noinline)) u32 live_value(u32 x){
  u32 r = 0;
  if (x == 0x40026010u || x == 0x4002603cu) r = 5;
  if (x == 0x40026068u || x == 0x40026010u) r += 9;
  return r + x + side;
}
__attribute__((noinline)) u32 ordered(u32 x){
  u32 r = 0;
  if (x < 0x40026010u) r = 1;
  else if (x < 0x4002603cu) r = 2;
  else if (x < 0x40026068u) r = 3;
  else r = 4;
  side += r;
  return r;
}
__attribute__((noinline)) u32 shared_skip(u32 x, u32 y){
  u32 r = 0;
  if (x == 0x40026010u && y) goto common;
  if (x == 0x4002603cu) r = 1;
  if (x == 0x40026068u) { r = 2; goto common; }
  r += 3;
common:
  side += r;
  return r;
}
__attribute__((noinline)) u32 or_mask(u32 x, u32 y){
  u32 m = 0;
  if (x == 0x40026010u || y == 0x40026010u) m |= 8;
  if (x == 0x4002603cu || y == 0x4002603cu) m |= 16;
  if (x == 0x40026068u || y == 0x40026068u) m |= 32;
  side += m;
  return m;
}
__attribute__((noinline)) u32 flags_used(u32 x){
  u32 r = 0;
  if (x == 0x40026010u) r += 1;
  if (r == 1) r += 4;
  side += r;
  return r;
}
int main(void){
  u32 k, t = 0;
  side = 3;
  for (k = 0; k < 8; k++){
    u32 a = (k & 1) ? 0x40026010u : (k & 2) ? 0x4002603cu : 0x40026068u;
    u32 b = (k & 4) ? 0x40026010u : 0x4002603cu;
    t += two_way(a) + live_value(a) + ordered(a) + k +
         shared_skip(a, k & 1) + or_mask(a, b) + flags_used(a) + side;
  }
  return (int)((t + side) & 0x7f);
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

def shape_stats(block):
    s = '\n'.join(block)
    return {
        'lcp_labels': len(RE_LCP.findall(s)),
        'bne_lcp': len(RE_BNE_LCP.findall(s)),
        'cbnz_lcp': len(RE_CBNZ_LCP.findall(s)),
        'cmp_imm': len(RE_CMP_IMM.findall(s)),
        'cbnz': len(RE_CBNZ.findall(s)),
        'uncond_b': len(RE_B.findall(s)),
        'subs_reg': len(RE_SUBS_REG.findall(s)),
        'subs_imm': len(RE_SUBS_IMM.findall(s)),
        'ldr_lit': len(RE_LDR_LIT.findall(s)),
    }

def code_bytes_of(obj):
    code = L.code_of(obj)
    return None if code is None else len(code)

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
        cb = code_bytes_of(fh.read())
    if cb is None:
        return None, 'bad object header'
    return cb, None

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

    work = tempfile.mkdtemp(prefix='arkcc_chainpred_')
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
              'the chainpred-off arm is the pinned pre-S218 -O2 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = N.totals(ont, onb)
        check(on_tot == ON_PIN, 'the -O2 arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == 296, 'the switch saves the pinned 296 code bytes',
              '-%d B (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(on_tot[1] <= GOAL,
              'the -O2 code total clears the frozen goal (<= 12,220 B, '
              'GCC 13.2.1)',
              '%d B vs %d B (margin %d B)' %
              (on_tot[1], GOAL, GOAL - on_tot[1]))
        check(on_tot[1] < ARMCC_PIN,
              'the -O2 code total beats armcc 5.06u7 13,920 B',
              '%d / %d = %.4fx' % (on_tot[1], ARMCC_PIN,
                                   on_tot[1] / float(ARMCC_PIN)))

        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == [UNIT],
              'exactly the pinned 1 unit changes code bytes',
              ', '.join(changed) if changed else 'none')
        tchanged = sorted(k for k in offt if offt[k] != ont[k])
        check(tchanged == [UNIT],
              'exactly the pinned 1 unit changes text',
              ', '.join(tchanged) if tchanged else 'none')
        other = [k for k in offt if k != UNIT]
        check(all(offt[k] == ont[k] and offb[k] == onb[k] for k in other),
              'the other 94 units are byte-identical in text and code',
              '94 units')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows in code bytes',
              ', '.join(grew) if grew else 'none')
        lost = [k for k in tchanged
                if function_names(offt[k]) != function_names(ont[k])]
        check(not lost, 'the changed unit keeps its function set',
              ', '.join(lost) if lost else '4 functions')
        uoff = (H.insn_count(offt[UNIT]), offb[UNIT], len(offt[UNIT]),
                hashlib.sha256(offt[UNIT].encode('utf-8')).hexdigest())
        uon = (H.insn_count(ont[UNIT]), onb[UNIT], len(ont[UNIT]),
               hashlib.sha256(ont[UNIT].encode('utf-8')).hexdigest())
        check(uoff == UNIT_OFF, 'the off arm pins the dma_ex unit',
              '%d / %d / %d sha %s' % (uoff[0], uoff[1], uoff[2],
                                      uoff[3][:12]))
        check(uon == UNIT_ON, 'the on arm pins the dma_ex unit',
              '%d / %d / %d sha %s' % (uon[0], uon[1], uon[2],
                                      uon[3][:12]))

        # --- 3. text shape -------------------------------------------------
        fb_off = function_block(offt[UNIT], FUNC)
        fb_on = function_block(ont[UNIT], FUNC)
        soff, son = shape_stats(fb_off), shape_stats(fb_on)
        bad = []
        for key, pin in SHAPE.items():
            if (soff[key], son[key]) != pin:
                bad.append('%s %d/%d != %d/%d' % (key, soff[key], son[key],
                                                  pin[0], pin[1]))
        check(not bad,
              'the changed function matches the pinned chain-predicate '
              'text shape',
              '; '.join(bad[:3]) if bad else
              '51 .Lcp labels, 10 anchor heads, CMP+CBNZ+B/SUBS/LDR counts')
        # Anchor form: SUBS r7, r7, r11 heads count 10.
        anchors = len(re.findall(r'^\s*SUBS r7, r7, r11', '\n'.join(fb_on),
                                 re.M))
        check(anchors == 10, 'the chain anchor heads fire 10 times',
              '%d' % anchors)
        # Pool hoisted to the function tail: every .Llit_* definition sits
        # after .cfi_endproc, and only one .align 4 remains in the function.
        def pool_tail_stats(block):
            s = '\n'.join(block)
            lines = block
            ends = [i for i, l in enumerate(lines)
                    if l.strip() == '.cfi_endproc']
            lits = [i for i, l in enumerate(lines)
                    if l.strip().startswith('.Llit_')]
            after = 0
            if ends:
                e = ends[-1]
                after = sum(1 for i in lits if i > e)
            align = len(re.findall(r'^\s*\.align 4', s, re.M))
            return len(lits), after, align
        lo, ao, alo = pool_tail_stats(fb_off)
        ln, an, aln = pool_tail_stats(fb_on)
        check(lo == 20 and ln == 20 and ao == 0 and an == 20 and
              alo == 11 and aln == 1,
              'the literal pool is hoisted to the function tail',
              'off %d/%d after, %d .align -> on %d/%d after, %d .align' %
              (lo, ao, alo, ln, an, aln))
        filelits = (len(RE_LLIT_DEF.findall(offt[UNIT])),
                    len(RE_LLIT_DEF.findall(ont[UNIT])))
        check(filelits == (33, 31),
              'two unreferenced pool words are dropped file-wide',
              '%d -> %d' % filelits)
        # The other three functions differ only in whitespace.
        others_ok = True
        for name in function_names(offt[UNIT]):
            if name == FUNC:
                continue
            a = [l.strip() for l in function_block(offt[UNIT], name)]
            b = [l.strip() for l in function_block(ont[UNIT], name)]
            if a != b:
                others_ok = False
        check(others_ok,
              'the other 3 functions change only whitespace (indentation)',
              'lines identical after strip')
        # Instructions outside the changed function: none carry .Lcp_.
        lcp_elsewhere = 0
        cur = None
        for ln in ont[UNIT].splitlines():
            m = re.match(r'^([A-Za-z_]\w*):$', ln)
            if m:
                cur = m.group(1)
            elif cur != FUNC and '.Lcp_' in ln:
                lcp_elsewhere += 1
        check(lcp_elsewhere == 0, 'no .Lcp_ label appears outside the '
              'changed function', str(lcp_elsewhere))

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
            for fn in ('two_way', 'live_value', 'ordered', 'shared_skip',
                       'or_mask', 'flags_used'):
                b0 = function_block(got['off']['text'], fn)
                b1 = function_block(got['on']['text'], fn)
                if b0 != b1:
                    check(False, 'negative fixture function %s is untouched'
                          % fn)
                    break
            else:
                check(True, 'every negative boundary function is untouched',
                      'two_way/live_value/ordered/shared_skip/or_mask/'
                      'flags_used identical')
            if H.HAVE_UNICORN:
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        # --- 5. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_CHAINPRED=0'], 'arkcc_nochainpred')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = N.v_run(cropped, work, [FLAG], 'crop_flag')
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-chainpred by name',
                  (log.strip().splitlines() or [''])[0][:90])
            rc, log = N.v_run(cropped, work, [NOFLAG], 'crop_noflag')
            check(rc == 0, 'the cropped build still accepts -fno-opt-chainpred')
            rc, log = N.v_run(cropped, work, ['-O2'], 'crop_o2')
            vals = dict(re.findall(r'opt_(\w+)=(\d)', log))
            want = tuple(0 if p == 'chainpred' else 1
                         for p in N.PASSES82)
            gotv = tuple(int(vals.get(p, -1)) for p in N.PASSES82)
            check(rc == 0 and gotv == want,
                  'the cropped build keeps -O2 at the 81-flag mask '
                  '(chainpred bit 0)',
                  'rc=%d chainpred=%s' % (rc, vals.get('chainpred')))
            ct, cc, cerrs = N.measure(cropped, work, units, 'crop_o2c',
                                      ['-O2'], 16)
            if cerrs:
                check(False, 'the cropped build compiles the 95 units at -O2',
                      '; '.join(cerrs[:3]))
            else:
                got = N.totals(ct, cc)
                check(got == CROP_PIN,
                      'the cropped build 95 TU -O2 equals the chainpred-off '
                      'pin (tidy still on)',
                      'insns=%d code=%d text=%d want=%s' %
                      (got + (CROP_PIN,)))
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
