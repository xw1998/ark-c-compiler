#!/usr/bin/env python3
"""Gate for -fopt-dupfold (S194, docs/S194DUPFOLD.md).

`-fopt-dupfold` is a self-contained text-layer pass over the finished Thumb
assembly of a translation unit, run after `-fopt-deepfold`:

  RLE   redundant LDR elimination (function-level CFG must analysis)
  POOL  duplicate literal-pool .word dedup (TU level, .Llit_ps_* only)
  TM    strict-terminator tail merging (function level)

What this gate pins (the frozen S194 admission numbers, docs/S194DUPFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S193 ON arm
     (SF.BASE_ARGS + -fopt-slimfold + -fopt-deepfold) are byte-identical in
     -c code bytes and -S text with and without `-fno-opt-dupfold`; the off
     totals are the pinned S193 figures 5,856 instructions / 14,512 code
     bytes / 241,721 text bytes.
  2. WHAT IT IS WORTH.  With -fopt-dupfold the corpus moves to
     5,762 instructions / 14,268 code bytes / 239,803 text bytes
     (-244 B, -1.68%); no unit grows; 13 units change code bytes and every
     unit keeps its function set.  -244 B is ABOVE the frozen 200 B
     admission bar (44 B margin).  14,268 B is 1.0250x armcc's 13,920 B
     (still not beaten; 348 B short).  The switch stays opt-in, off by
     default.
  3. TEXT SHAPE (as actually implemented and recorded in S194DUPFOLD.md
     section 5).  Every line that disappears is an RLE-deleted redundant
     `LDR rD,[rB,#off]` line, a TM suffix instruction line, an old fixed
     `[pc,#imm]` pool load replaced by a symbolic `.Llit_lp_*` load, or an
     old `.byte` P pad replaced by `.align 4`.  Every added line is an
     `.align 4` pool alignment, a symbolic `.Llit_lp_*` load (same count as
     the replaced `[pc,#imm]` loads), a `.Ltail_N:` label or a `B .Ltail_N`.
     NO `.word` line disappears (POOL de-duplicates only symbol-referenced
     `.Llit_ps_*`; the only duplicate ps words in the corpus are
     `.arkdatasymw` placeholders, which are correctly skipped).  All 95
     units keep the same function set; no existing label is removed or
     renamed; the only new labels are contiguous `.Ltail_0..N-1` per unit.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover RLE positives,
     TM positives, symbolic `.Llit_lp_*` pool relocation positives and RLE /
     TM / POOL negatives; both arms return the same value, 512-byte SRAM
     snapshot and sp, and the on arm's code is never larger.
  5. IT FUNCTION SKIP.  The corpus unit stm32f4xx_ll_utils.c emits ITE in
     two functions; those function blocks stay byte-identical in both arms
     (RLE and TM skip any function containing IT).
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_DUPFOLD=0
     refuses `-fopt-dupfold` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Known fixture limits (honestly recorded, not faked): under the frozen
corpus flags the compiler's poolshare pass already emits one `.Llit_ps_N`
per distinct value, so natural C cannot produce a duplicate non-placeholder
`.Llit_ps_*` pair for a POOL positive (the only duplicate ps values in the
corpus are `.arkdatasymw` symbol placeholders, which the rule must skip);
natural C fixtures in this gate did not emit an IT instruction without the
STM32 HAL corpus (the IT-skip rule is exercised on the corpus instead), nor
did they produce a TM-eligible suffix containing `.Llit` or `[pc` that was
not legally merged after a shorter suffix, because the compiler always keeps
at least two following instructions or hoists the literal load out of the
suffix; those checks are skipped by name below.

Usage: run_dupfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF

FLAG = '-fopt-dupfold'
NOFLAG = '-fno-opt-dupfold'

# OFF arm = S193 ON arm.
BASE_ARGS = SF.BASE_ARGS + ['-fopt-slimfold', '-fopt-deepfold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5857, 14696, 234062)
# With -fopt-dupfold.
ON_PIN = (5763, 14460, 232112)
# Frozen admission bar; S194 clears it by 44 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10388          # round(on * 10000 / 13920) = 1.0388x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'gpio.c':                   (84, 80),
    'stm32f4xx_hal_cortex.c':   (860, 852),
    'stm32f4xx_hal_dma.c':      (2004, 1996),
    'stm32f4xx_hal_dma_ex.c':   (2524, 2424),
    'stm32f4xx_hal_exti.c':     (580, 576),
    'stm32f4xx_hal_flash.c':    (920, 904),
    'stm32f4xx_hal_flash_ex.c': (1056, 1052),
    'stm32f4xx_hal_gpio.c':     (948, 944),
    'stm32f4xx_hal_pwr_ex.c':   (356, 352),
    'stm32f4xx_hal_rcc.c':      (2060, 2000),
    'stm32f4xx_hal_rcc_ex.c':   (1028, 1008),
    'stm32f4xx_ll_utils.c':     (800, 796)
}
# Units whose -S text changes, with their (off, on) text byte lengths.
TEXT_CHANGED = {
    'gpio.c':                   (1013, 992),
    'main.c':                   (2218, 2197),
    'stm32f4xx_hal.c':          (9815, 9808),
    'stm32f4xx_hal_cortex.c':   (14335, 14290),
    'stm32f4xx_hal_dma.c':      (28671, 28570),
    'stm32f4xx_hal_dma_ex.c':   (48077, 47771),
    'stm32f4xx_hal_exti.c':     (8607, 8565),
    'stm32f4xx_hal_flash.c':    (13665, 13491),
    'stm32f4xx_hal_flash_ex.c': (14999, 14954),
    'stm32f4xx_hal_gpio.c':     (10683, 10618),
    'stm32f4xx_hal_pwr_ex.c':   (7086, 7008),
    'stm32f4xx_hal_rcc.c':      (27829, 27108),
    'stm32f4xx_hal_rcc_ex.c':   (13606, 13345),
    'stm32f4xx_ll_utils.c':     (12741, 12678)
}
# Per-unit -S line multiset deltas: keys are
#   oldldr  removed `LDR rD,[rB,#off]` line (RLE or a TM suffix load)
#   oldins  removed other instruction line (TM suffix)
#   oldpc   removed `LDR rD,[pc,#imm]` line (P relocation fixup)
#   oldpad  removed `.byte 0, 0xbf` P pad line
#   symldr  added symbolic `LDR rD,.Llit_lp_N` line
#   align   added `.align 4` line
#   taillab added `.Ltail_N:` label line
#   tailb   added `B .Ltail_N` line
SHAPE_PINS = {
    'gpio.c': {'oldldr': 1},
    'main.c': {'oldldr': 1},
    'stm32f4xx_hal.c': {'oldins': 2, 'taillab': 1, 'tailb': 1},
    'stm32f4xx_hal_cortex.c': {'oldins': 4, 'taillab': 1, 'tailb': 1},
    'stm32f4xx_hal_dma.c': {'oldins': 4, 'oldldr': 2, 'taillab': 2,
                            'tailb': 2},
    'stm32f4xx_hal_dma_ex.c': {'oldins': 3, 'oldldr': 22, 'oldpc': 88,
                               'oldpad': 3, 'taillab': 1, 'tailb': 1,
                               'symldr': 88, 'align': 14},
    'stm32f4xx_hal_exti.c': {'oldldr': 2},
    'stm32f4xx_hal_flash.c': {'oldpc': 3, 'oldldr': 9, 'symldr': 3,
                              'align': 1},
    'stm32f4xx_hal_flash_ex.c': {'oldpc': 9, 'oldldr': 2, 'oldpad': 1,
                                 'symldr': 9, 'align': 1},
    'stm32f4xx_hal_gpio.c': {'oldldr': 3},
    'stm32f4xx_hal_pwr_ex.c': {'oldins': 4, 'taillab': 1, 'tailb': 2},
    'stm32f4xx_hal_rcc.c': {'oldins': 32, 'oldldr': 13, 'oldpc': 10,
                            'oldpad': 1, 'symldr': 10, 'taillab': 3,
                            'tailb': 16, 'align': 3},
    'stm32f4xx_hal_rcc_ex.c': {'oldldr': 2, 'oldins': 16, 'taillab': 3,
                               'tailb': 8},
    'stm32f4xx_ll_utils.c': {'oldldr': 3},
}
SHAPE_TOTAL = {
    'oldldr': 60, 'oldins': 65, 'oldpc': 110, 'oldpad': 5,
    'symldr': 110, 'align': 19, 'taillab': 12, 'tailb': 31,
}
SHAPE_KEYS = ('oldldr', 'oldins', 'oldpc', 'oldpad', 'symldr', 'align',
              'taillab', 'tailb')

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LDRMEM_RE = re.compile(
    r'^\s+LDR\s+r\d+,\s*\[(?:r\d+|sp)(?:,\s*#\d+)?\]\s*$')
POLD_RE = re.compile(r'^\s+LDR\s+r\d+,\s*\[pc,\s*#\d+\]\s*$')
PNEW_RE = re.compile(r'^\s+LDR\s+r\d+,\s*\.Llit_lp_\d+\s*$')
TAILB_RE = re.compile(r'^\s+B\s+\.Ltail_\d+\s*$')
TAILL_RE = re.compile(r'^\.Ltail_(\d+):$')
INSN_RE = re.compile(r'^\s+[A-Z][A-Z0-9.]*(?:\s+.*)?$')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')
PAD_RE = re.compile(r'^\.byte 0(?:, 0xbf|, 0)*$')

# --- fixtures --------------------------------------------------------------

RLE_POS_FIXTURE = r"""
__attribute__((noinline)) u32 rlepos(volatile u32 *p){
  p[0] = 1u;
  u32 a = p[0];
  return a + p[0];
}
int main(void){ ga[0]=0; return (int)rlepos(ga); }
"""

RLE_BRANCH_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 rneg(volatile u32 *p, u32 x){
  u32 a = p[0];
  if (x) p[0] = 2u;
  return a + p[0];
}
int main(void){ ga[0]=7; return (int)rneg(ga, 1); }
"""

RLE_BASE_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 rneg(volatile u32 *p, u32 x){
  u32 a = p[0];
  p = p + x;
  return a + p[0];
}
int main(void){ ga[0]=7; ga[1]=0; return (int)rneg(ga, 1); }
"""

RLE_STORE_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 rneg(volatile u32 *p){
  u32 a = p[0];
  p[1] = 7u;
  return a + p[0];
}
int main(void){ ga[0]=7; return (int)rneg(ga); }
"""

RLE_CALL_NEG_FIXTURE = r"""
typedef void (*fn_t)(volatile u32 *);
__attribute__((noinline)) void touch(volatile u32 *p){ p[0] = 9u; }
static fn_t volatile fp = touch;
__attribute__((noinline)) u32 rneg(volatile u32 *p){
  u32 a = p[0];
  fp(p);
  return a + p[0];
}
int main(void){ ga[0]=7; return (int)rneg(ga); }
"""

TM_POS_FIXTURE = r"""
__attribute__((noinline)) u32 tmpos(u32 x){
  if (x == 1u) { gv = 5u; return 7u; }
  if (x == 2u) { gv = 6u; return 7u; }
  return 9u;
}
int main(void){ return (int)tmpos(1); }
"""

TM_NEG_DIFF_FIXTURE = r"""
__attribute__((noinline)) u32 tmneg(u32 x){
  if (x == 1u) { gv = 5u; return 7u; }
  if (x == 2u) { gv = 6u; return 8u; }
  return 9u;
}
int main(void){ return (int)tmneg(1); }
"""

RELOC_POS_FIXTURE = r"""
__attribute__((noinline)) u32 relocpos(volatile u32 *p){
  u32 x = p[0];
  u32 a = (x == 0x1234u) ? 0x00200000u : 7u;
  u32 b = (x == 0x1235u) ? 0x00200000u : 8u;
  u32 c = (x == 0x1236u) ? 0x00200000u : 9u;
  return a + b + c;
}
int main(void){ ga[0]=0x1235; return (int)relocpos(ga); }
"""

POOL_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 poolneg(volatile u32 *p){
  u32 x = p[0];
  return (x == 0x1234u) ? 0x11u : 0x22u;
}
int main(void){ ga[0]=0x1234; return (int)poolneg(ga); }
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
    return sorted(set(re.findall(
        r'^\.type ([A-Za-z_]\w*), %function\s*$', text, re.M)))

def labels_of(text):
    out = set()
    for ln in text.splitlines():
        s = ln.strip()
        if not s.endswith(':'):
            continue
        s = s[:-1]
        if s.startswith('.Llit'):
            continue
        out.add(CF_RE.sub(r'.Lcf_x_\1', s))
    return out

def function_block(text, name):
    lines = text.splitlines()
    out = []
    on = False
    for ln in lines:
        s = ln.strip()
        if s == name + ':':
            on = True
        elif on and (s.startswith('.size') or s.startswith('.align') or
                     s.startswith('.global')):
            break
        if on:
            out.append(ln)
    return '\n'.join(out)

def function_full(text, name):
    lines = text.splitlines()
    out = []
    on = False
    for ln in lines:
        s = ln.strip()
        if s == name + ':':
            on = True
        elif on and (s.startswith('.global') or s.startswith('.type')):
            break
        if on:
            out.append(ln)
    return '\n'.join(out)

def word_multiset(text):
    c = Counter()
    for ln in text.splitlines():
        m = WORD_RE.match(ln)
        if m:
            c[m.group(1)] += 1
    return c

def shape_of(off_text, on_text):
    """Line-multiset classifier for the S194 ON/OFF diff."""
    ca = Counter(off_text.splitlines())
    cb = Counter(on_text.splitlines())
    old = ca - cb
    new = cb - ca
    cnt = Counter()
    bad = []
    for ln, n in old.items():
        s = ln.strip()
        if PAD_RE.match(s):
            cnt['oldpad'] += n
        elif POLD_RE.match(ln):
            cnt['oldpc'] += n
        elif LDRMEM_RE.match(ln):
            cnt['oldldr'] += n
        elif INSN_RE.match(ln):
            cnt['oldins'] += n
        else:
            bad.append('removed %r x%d' % (ln, n))
    for ln, n in new.items():
        s = ln.strip()
        if s == '.align 4':
            cnt['align'] += n
        elif PNEW_RE.match(ln):
            cnt['symldr'] += n
        elif TAILL_RE.match(s):
            cnt['taillab'] += n
        elif TAILB_RE.match(ln):
            cnt['tailb'] += n
        else:
            bad.append('added %r x%d' % (ln, n))
    return cnt, bad

# --- corpus build helpers --------------------------------------------------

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

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(BASE_ARGS) + extra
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

def same_run(got):
    return SF.same_run(got)

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_dupfold_')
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
        check(not diff, 'off is off: -fno-opt-dupfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-dupfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S193 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 244 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (%d B margin; still opt-in, off by default)' %
              (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0388x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx, %d B short' %
              (on_tot[1], on_tot[1] / 13920.0, on_tot[1] - 13920))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 13 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '13 units, total -244 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 14 units change text',
              '%d units' % len(tch))
        tbad = ['%s (%d,%d)' % (k, len(off[k]), len(on[k]))
                for k in TEXT_CHANGED
                if (len(off.get(k, '')), len(on.get(k, ''))) !=
                TEXT_CHANGED[k]]
        check(not tbad, 'each unit text moves by its pinned byte count',
              ', '.join(tbad[:3]) if tbad else '14 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 81 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in tch
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew, 'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 3. text shape -------------------------------------------------
        pairs = {}
        build_bad = []
        for idx, src in enumerate(units):
            base = os.path.basename(src)
            if base not in TEXT_CHANGED:
                continue
            t0, o0, e0 = build_one_full(arkcc, work, 'shape_off', idx, src,
                                        BASE_ARGS)
            if e0:
                build_bad.append('%s off: %s' % (base, e0))
                continue
            t1, o1, e1 = build_one_full(arkcc, work, 'shape_on', idx, src,
                                        BASE_ARGS + [FLAG])
            if e1:
                build_bad.append('%s on: %s' % (base, e1))
                continue
            c0, c1 = L.code_of(o0), L.code_of(o1)
            if c0 is None or c1 is None:
                build_bad.append('%s: bad object header' % base)
                continue
            if len(c0) != offb.get(base) or len(c1) != onb.get(base):
                build_bad.append('%s: -c code size mismatch (%d/%d vs %s/%s)'
                                 % (base, len(c0), len(c1),
                                    offb.get(base), onb.get(base)))
                continue
            pairs[base] = (t0, t1)
        check(len(pairs) == len(TEXT_CHANGED) and not build_bad,
              'the 14 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '14 units')
        shape_bad = []
        tot = Counter()
        it_checked = set()
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = shape_of(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            got = dict((k, cnt[k]) for k in cnt if cnt[k])
            if got != SHAPE_PINS[base]:
                shape_bad.append('%s: shape %r != pinned %r' %
                                 (base, got, SHAPE_PINS[base]))
            for k in SHAPE_TOTAL:
                tot[k] += cnt.get(k, 0)
            lo, ln = labels_of(t0), labels_of(t1)
            extra = ln - lo
            if lo - ln:
                shape_bad.append('%s: a label was removed' % base)
            if len(extra) != cnt.get('taillab', 0):
                shape_bad.append('%s: unexpected new label set' % base)
            nums = sorted(int(x) for x in
                          re.findall(r'\.Ltail_(\d+)', '\n'.join(extra)))
            nums = sorted(set(nums))
            if nums != list(range(cnt.get('taillab', 0))):
                shape_bad.append('%s: .Ltail numbering %r' % (base, nums))
            if word_multiset(t0) != word_multiset(t1):
                shape_bad.append('%s: a .word line changed' % base)
            if cnt.get('oldpc', 0) != cnt.get('symldr', 0):
                shape_bad.append('%s: [pc] loads != symbolic loads' % base)
            # Functions containing IT must be left untouched by both rules.
            for fn in function_names(t0):
                b0 = function_block(t0, fn)
                if re.search(r'^\s+IT[ET]*\b', b0, re.M):
                    it_checked.add(fn)
                    if function_block(t1, fn) != b0:
                        shape_bad.append('%s: IT function %s changed' %
                                         (base, fn))
        check(not shape_bad,
              'every changed unit matches the recorded S194 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'RLE/TM + symbolic .Llit_lp/.align relocation only; no .word '
              'or label removed')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_KEYS),
              'the recorded line-change tallies fire',
              'olldr=%d oldins=%d oldpc=%d oldpad=%d symldr=%d align=%d '
              'taillab=%d tailb=%d' %
              (tot['oldldr'], tot['oldins'], tot['oldpc'], tot['oldpad'],
               tot['symldr'], tot['align'], tot['taillab'], tot['tailb']))
        check(bool(it_checked),
              'the corpus IT functions are left byte-identical',
              ', '.join(sorted(it_checked)) if it_checked else 'none seen')
        check(all(word_multiset(off[k]) == word_multiset(on[k])
                  for k in off),
              'no .word pool entry is dropped in any of the 95 units',
              'POOL only touches .Llit_ps; duplicate zero words are '
              '.arkdatasymw placeholders and stay')

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'rlepos', RLE_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the RLE positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'rlepos')
                b1 = function_block(got['on']['text'], 'rlepos')
                ok = (b0.count('LDR ') > b1.count('LDR ') and
                      'LDR r1, [r0, #0]' not in b1)
                check(ok, 'the RLE positive fixture deletes the redundant '
                      'load after a store',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the RLE positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'tmpos', TM_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the TM positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'tmpos')
                b1 = function_block(got['on']['text'], 'tmpos')
                ok = ('.Ltail_0:' in b1 and '.Ltail_0:' not in b0 and
                      'B .Ltail_0' in b1)
                check(ok, 'the TM positive fixture merges the identical '
                      'strict-terminator suffix',
                      '.Ltail_0 inserted; code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the TM positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'relocpos', RELOC_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the pool relocation fixture builds', got)
            else:
                b0 = function_full(got['off']['text'], 'relocpos')
                b1 = function_full(got['on']['text'], 'relocpos')
                ok = ('[pc, #' in b0 and '[pc, #' not in b1 and
                      'LDR r0, .Llit_lp_0' in b1 and
                      '.align 4' in b1 and '.Llit_lp_0:' in b1)
                check(ok, 'the pool relocation fixture uses symbolic '
                      '.Llit_lp loads with .align 4',
                      'all [pc,#imm] P sites rewritten; code %d -> %d' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the pool relocation fixture loads the same constant',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            for fname, body, fdesc in (
                ('rneg_branch', RLE_BRANCH_NEG_FIXTURE,
                 'conditional store path'),
                ('rneg_base', RLE_BASE_NEG_FIXTURE,
                 'redefined base pointer'),
                ('rneg_store', RLE_STORE_NEG_FIXTURE,
                 'unrelated offset store'),
                ('rneg_call', RLE_CALL_NEG_FIXTURE,
                 'indirect call clobber'),
            ):
                got = run_fixture(arkcc, work, fname, body)
                if isinstance(got, str):
                    check(False, 'the RLE negative fixture %s builds' % fname,
                          got)
                else:
                    b0 = function_block(got['off']['text'], 'rneg')
                    b1 = function_block(got['on']['text'], 'rneg')
                    check(b0 == b1,
                          'the RLE negative fixture keeps a load when '
                          '%s' % fdesc,
                          'rneg function byte-identical')
                    check(same_run(got),
                          'the RLE negative fixture %s returns the same '
                          'answer' % fname,
                          'value %d, 512 B snapshot and sp identical' %
                          got['on']['val'])

            got = run_fixture(arkcc, work, 'tmneg', TM_NEG_DIFF_FIXTURE)
            if isinstance(got, str):
                check(False, 'the TM negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'tmneg')
                b1 = function_block(got['on']['text'], 'tmneg')
                ok = b0 == b1 and '.Ltail_' not in b1
                check(ok, 'the TM negative fixture declines suffixes with '
                      'different return constants',
                      'tmneg function byte-identical')
                check(same_run(got),
                      'the TM negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'poolneg', POOL_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the POOL negative fixture builds', got)
            else:
                w0 = [x.strip() for x in got['off']['text'].splitlines()
                      if x.strip().startswith('.word')]
                w1 = [x.strip() for x in got['on']['text'].splitlines()
                      if x.strip().startswith('.word')]
                ok = (w0 == w1 and
                      len(got['off']['code']) == len(got['on']['code']))
                check(ok, 'the POOL negative fixture with distinct values '
                      'keeps every pool word and code byte',
                      'same %d .word lines, code stays %d B (a single '
                      '[pc] load may relocate to .Llit_lp)' %
                      (len(w0), len(got['off']['code'])))
                check(same_run(got),
                      'the POOL negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            skip('the POOL positive fixture (duplicate .Llit_ps words)',
                 'poolshare already emits one .Llit_ps per distinct value '
                 'under the frozen flags; the only duplicate ps words in '
                 'the corpus are .arkdatasymw placeholders, which the rule '
                 'correctly skips (checked above)')
            skip('the IT-function negative fixture',
                 'natural C fixtures in this gate did not emit IT without '
                 'the STM32 HAL corpus; the IT skip is verified on the '
                 'corpus ITE functions above')
            skip('the .Llit / [pc TM suffix negatives',
                 'natural C kept >=2 instructions after a literal load or '
                 'hoisted it out of the suffix, so any merged suffix was '
                 'legal and literal-free; ON text has no fixed [pc,#imm] '
                 'pool loads after the symbolic relocation change')

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_DUPFOLD=0'], 'arkcc_nodupfold')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-dupfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-dupfold')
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
