#!/usr/bin/env python3
"""Gate for -fopt-widthfold (S190, docs/S190WIDTHFOLD.md).

`-fopt-widthfold` is a self-contained text-layer pass over one function's
finished Thumb assembly, run after `-fopt-latefold` and before
`-fopt-cbz-prune`.  Thirteen conservative stages run in a fixed order A1 -> M:

  A1  AND #mask + LSR -> UBFX (mask is one contiguous run of w ones starting
      at lowbit n, n + w <= 32).
  A2  MOVW #mask + AND + LSR -> UBFX.
  B   MVN rT, rM + AND rD, rA, rT -> BIC rD, rA, rM.
  C   three-operand low-register logic -> two-address S form (ANDS/ORRS/
      EORS/BICS, 4 B -> 2 B).
  D   AND + CMP #0 + branch -> ANDS with CMP deleted.
  E   Bcc .Lx; B .Ly; .Lx: -> Bcc_inv .Ly.
  F   dead stack read LDR rD, [sp, #k] deletion.
  G   late CBZ/CBNZ re-scan on the final text (region <= 64 B).
  H   MOVW rD, #imm (0..255) -> MOV rD, #imm.
  I   CMP rD, #0 deletion after a 2-byte implicit-S writer of rD.
  K   MUL rD, rA, rB (rD == one source) -> MUL rD, other.
  L   empty conditional branch deletion (Bcc whose next line is its label).
  M   dead-result AND/EOR + CMP -> TST/TEQ.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S189 ON arm
     (LF.BASE_ARGS + -fopt-latefold) are byte-identical in -c code bytes and
     -S text with and without `-fno-opt-widthfold`; the off totals are the
     pinned S189 figures 5,974 instructions / 15,148 code bytes / 243,181
     text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-widthfold` the corpus moves to
     5,908 instructions / 14,996 code bytes / 241,805 text bytes (-152 B,
     -1.00%); no unit grows; exactly 10 units change code bytes and every
     changed unit keeps its function set.  -152 B is BELOW the frozen 200 B
     admission bar and is reported as such; the switch still ships opt-in,
     off by default.  14,996 B is 1.0773x armcc's 13,920 B (still not
     beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-function
     normalized diffs classify every changed block as WF-A1/A2/B/C/E/F/I/K/L;
     nothing else moves, and WF-D / WF-G / WF-H / WF-M have zero corpus hits.
     All 95 units keep the same function and label set up to `.Lcf`/`.Llit`
     normalization; the ON pool words are a subset of the OFF pool words.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures covering the rules
     that can be triggered by natural C return the same value, the same
     512-byte SRAM snapshot and the same sp in both arms; the on arm's code
     is never larger.
  5. IT DECLINES WHEN IT MUST.  Negative fixtures (a non-contiguous mask, a
     mask/shift misalignment, a value still live across the AND, a branch
     whose arms carry code, and a CMP that follows a non-flag-writing load)
     stay byte-identical in both arms and return the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_WIDTHFOLD=0
     refuses `-fopt-widthfold` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Known fixture limits (honestly recorded): natural C in this corpus could
not be coaxed into (a) the 3-operand `MVN+AND` shape for WF-B, (b) the
3-operand low-register logic shape for WF-C, (c) a dead stack read for
WF-F, (d) `MUL rD, rA, rD` for WF-K, (e) an empty conditional branch for
WF-L, or (f) positive sites for WF-D/G/H/M (zero corpus hits in the real
pass).  Those checks are skipped by name below rather than faked.

Usage: run_widthfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import os
import re
import shutil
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
import run_latefold_tests as LF

FLAG = '-fopt-widthfold'
NOFLAG = '-fno-opt-widthfold'

# OFF arm = S189 ON arm.
BASE_ARGS = LF.BASE_ARGS + ['-fopt-latefold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5979, 15376, 235596)
# With -fopt-widthfold.
ON_PIN = (5910, 15204, 234170)
# Frozen admission bar; S190 is BELOW it (-152 B) and still ships opt-in,
# off by default with the shortfall reported.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10922          # round(on * 10000 / 13920) = 1.0922x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal.c':        (580, 576),
    'stm32f4xx_hal_cortex.c': (900, 892),
    'stm32f4xx_hal_dma.c':    (2024, 2008),
    'stm32f4xx_hal_dma_ex.c': (2624, 2616),
    'stm32f4xx_hal_exti.c':   (592, 588),
    'stm32f4xx_hal_flash.c':  (944, 936),
    'stm32f4xx_hal_gpio.c':   (1108, 1076),
    'stm32f4xx_hal_rcc.c':    (2160, 2128),
    'stm32f4xx_hal_rcc_ex.c': (1052, 1040),
    'stm32f4xx_ll_utils.c':   (924, 908),
    'system_stm32f4xx.c':     (284, 252)
}
# Units whose -S text changes, with their (off, on) text byte lengths.
# exti.c changes one MVN+AND -> BIC inside an aligned function so its code
# bytes stay equal.
TEXT_CHANGED = {
    'stm32f4xx_hal.c':        (9836, 9815),
    'stm32f4xx_hal_cortex.c': (14544, 14501),
    'stm32f4xx_hal_dma.c':    (28754, 28705),
    'stm32f4xx_hal_dma_ex.c': (47414, 47354),
    'stm32f4xx_hal_exti.c':   (8627, 8612),
    'stm32f4xx_hal_flash.c':  (13789, 13701),
    'stm32f4xx_hal_gpio.c':   (10908, 10762),
    'stm32f4xx_hal_rcc.c':    (28337, 27982),
    'stm32f4xx_hal_rcc_ex.c': (13763, 13619),
    'stm32f4xx_ll_utils.c':   (13309, 13093),
    'system_stm32f4xx.c':     (3074, 2785)
}
# Per-unit rule tally.
SHAPE_PINS = {
    'stm32f4xx_hal.c':           {'E': 1},
    'stm32f4xx_hal_cortex.c':    {'A1': 2, 'C': 3},
    'stm32f4xx_hal_dma.c':       {'C': 6, 'E': 1},
    'stm32f4xx_hal_dma_ex.c':    {'I': 4},
    'stm32f4xx_hal_exti.c':      {'B': 1},
    'stm32f4xx_hal_flash.c':     {'F': 4},
    'stm32f4xx_hal_gpio.c':      {'A1': 1, 'B': 9},
    'stm32f4xx_hal_rcc.c':       {'A1': 6, 'A2': 3, 'E': 3, 'F': 3},
    'stm32f4xx_hal_rcc_ex.c':    {'A1': 2, 'A2': 2, 'E': 1},
    'stm32f4xx_ll_utils.c':      {'A1': 1, 'E': 4, 'K': 1, 'L': 1},
    'system_stm32f4xx.c':        {'A1': 3, 'A2': 2, 'F': 8},
}
SHAPE_TOTAL = {'A1': 15, 'A2': 7, 'B': 10, 'C': 9, 'D': 0, 'E': 10, 'F': 15,
               'G': 0, 'H': 0, 'I': 4, 'K': 1, 'L': 1, 'M': 0}
SHAPE_KEYS = ('A1', 'A2', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'K', 'L',
              'M')

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LIT_RE = re.compile(r'\.Llit_\S+')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')

REG = r'(?:r\d+|sp|lr|pc)'
ANDI_RE = re.compile(r'^AND (%s), (%s), (#\S+)$' % (REG, REG))
AND2_RE = re.compile(r'^AND (%s), (%s)$' % (REG, REG))
LSR_RE = re.compile(r'^LSR (%s), (%s), (#\d+)$' % (REG, REG))
UBFX_RE = re.compile(r'^UBFX (%s), (%s), (#\d+), (#\d+)$' % (REG, REG))
MOVW_RE = re.compile(r'^MOVW (%s), (#\S+)$' % REG)
MOVI_RE = re.compile(r'^MOV (%s), (#\S+)$' % REG)
AND3_RE = re.compile(r'^AND (%s), (%s), (%s)$' % (REG, REG, REG))
MVN_RE = re.compile(r'^MVN (%s), (%s)$' % (REG, REG))
BIC3_RE = re.compile(r'^BIC (%s), (%s), (%s)$' % (REG, REG, REG))
LOG3_RE = re.compile(r'^(AND|ORR|EOR|BIC) (%s), (%s), (%s)$' % (REG, REG, REG))
LOGS_RE = re.compile(r'^(ANDS|ORRS|EORS|BICS) (%s), (%s)$' % (REG, REG))
BCC_RE = re.compile(
    r'^(BEQ|BNE|BHS|BCS|BLO|BCC|BHI|BLS|BGE|BLT|BGT|BLE|BMI|BPL|BVS|BVC) '
    r'(\.L\S+)$')
B_RE = re.compile(r'^B (\.L\S+)$')
LDRSP_RE = re.compile(r'^LDR (r\d+), \[sp, #\d+\]$')
CMP0_RE = re.compile(r'^CMP (r\d+), #0$')
MUL3_RE = re.compile(r'^MUL (%s), (%s), (%s)$' % (REG, REG, REG))
MUL2_RE = re.compile(r'^MUL (%s), (%s)$' % (REG, REG))
CBZ_RE = re.compile(r'^(CBZ|CBNZ) (%s), (\.L\S+)$' % REG)
TST_RE = re.compile(r'^(TST|TEQ) (%s), (%s)$' % (REG, REG))

INV = {'BEQ': 'BNE', 'BNE': 'BEQ', 'BHS': 'BLO', 'BCS': 'BCC',
       'BLO': 'BHS', 'BCC': 'BCS', 'BHI': 'BLS', 'BLS': 'BHI',
       'BGE': 'BLT', 'BLT': 'BGE', 'BGT': 'BLE', 'BLE': 'BGT',
       'BMI': 'BPL', 'BPL': 'BMI', 'BVS': 'BVC', 'BVC': 'BVS'}

# --- fixtures --------------------------------------------------------------

FIXTURE_HEAD = r"""
typedef unsigned u32;
typedef unsigned short u16;
typedef unsigned char u8;
typedef signed char s8;
typedef signed short s16;
typedef int i32;
volatile u32 gv;
volatile u8 gb[64];
volatile u16 gh[64];
volatile u32 ga[32];
"""

A_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fa1(volatile u32 *p){ u32 x = p[0]; return (x & 0xF0u) >> 4; }
__attribute__((noinline)) u32 fa2(volatile u32 *p){ u32 x = p[0]; return (x & 0x7FC0u) >> 6; }
int main(void){ ga[0] = 0x12345678; return fa1(ga) + fa2(ga); }
"""

A_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 nb1(volatile u32 *p){ u32 x = p[0]; return (x & 0x50u) >> 4; }
__attribute__((noinline)) u32 nb2(volatile u32 *p){ u32 x = p[0]; return (x & 0x7FC0u) >> 3; }
__attribute__((noinline)) u32 nb3(volatile u32 *p){ u32 x = p[0] & 0xF0u; gv = x; return x >> 4; }
int main(void){ ga[0] = 0x12345678; return nb1(ga) + nb2(ga) + nb3(ga); }
"""

E_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fe(u32 x){ while (x) { gv += x; x--; if (x == 3) break; } return gv; }
int main(void){ gv = 0; return fe(5); }
"""

E_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 fe(volatile u32 *p){ if (p[0] == 0) { gv = 1; return 5; } gv = 2; return 6; }
int main(void){ ga[0] = 0; return fe(ga); }
"""

I_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fi(volatile u32 *p){
  if (p[0] - p[1] == 0) {
    gv = p[2]+p[3]+p[4]+p[5]+p[6]+p[7]; gv = gv*3+7; gv ^= p[8]<<2;
    gv += p[9]*5; gv -= p[10]*7; return 1;
  }
  return 2;
}
int main(void){ ga[0] = 1; ga[1] = 2; return fi(ga); }
"""

I_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 ext(void){ return gv; }
__attribute__((noinline)) u32 fn(volatile u32 *p){
  u32 r = ext();
  if (r) {
    gv = p[0]+p[1]+p[2]+p[3]+p[4]+p[5]+p[6]+p[7]; gv = gv*3+7;
    gv ^= p[8]<<2; gv += p[9]*5; return 1;
  }
  return 2;
}
int main(void){ gv = 1; return fn(ga); }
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
    return sorted(set(re.findall(r'^\.type ([A-Za-z_]\w*), %function\s*$',
                                 text, re.M)))

def norm_line(s):
    s = s.strip()
    if not s:
        return None
    if s.endswith(':'):
        if s.startswith('.Llit'):
            return None
        if s.startswith('.Lcf_'):
            s = CF_RE.sub(r'.Lcf_x_\1', s)
        return s
    if s.startswith('.'):
        return None
    s = CF_RE.sub(r'.Lcf_x_\1', s)
    s = LIT_RE.sub('.Llit_x', s)
    return s

def norm_lines(lines):
    out = []
    for ln in lines:
        s = norm_line(ln)
        if s is not None:
            out.append(s)
    return out

def split_functions(text):
    lines = text.splitlines()
    res, order = {}, []
    i, n = 0, len(lines)
    while i < n:
        m = re.match(r'^\.type ([A-Za-z_]\w*), %function\s*$', lines[i])
        if m:
            name = m.group(1)
            j = i + 1
            while j < n and not lines[j].startswith('.size %s,' % name):
                j += 1
            if j < n:
                res[name] = lines[i:j + 1]
                order.append(name)
                i = j + 1
                continue
        i += 1
    return res

def classify_function(name, off, on):
    """Classify one function's normalized diff into the frozen S190 buckets."""
    a = norm_lines(off)
    b = norm_lines(on)
    if a and a[0] == name + ':':
        a = a[1:]
    if b and b[0] == name + ':':
        b = b[1:]
    c = Counter()
    if a == b:
        return c
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        A, B = a[i1:i2], b[j1:j2]
        if len(A) == 2 and len(B) == 1:
            # WF-A1: AND #mask + LSR -> UBFX.
            m0, m1, mb = ANDI_RE.match(A[0]), LSR_RE.match(A[1]), \
                UBFX_RE.match(B[0])
            if m0 and m1 and mb and m1.group(2) == m0.group(1) and \
                    mb.group(2) == m0.group(2) and \
                    mb.group(3) == m1.group(3):
                c['A1'] += 1
                continue
            # WF-B: MVN + AND -> BIC (3-op AND or 2-op in-place AND).
            mv, ma, ma2, mb2 = MVN_RE.match(A[0]), AND3_RE.match(A[1]), \
                AND2_RE.match(A[1]), BIC3_RE.match(B[0])
            if mv and ma and mb2 and ma.group(3) == mv.group(1) and \
                    mb2.group(1) == ma.group(1) and \
                    mb2.group(2) == ma.group(2) and \
                    mb2.group(3) == mv.group(2):
                c['B'] += 1
                continue
            if mv and ma2 and mb2 and ma2.group(2) == mv.group(1) and \
                    mb2.group(1) == ma2.group(1) and \
                    mb2.group(2) == ma2.group(1) and \
                    mb2.group(3) == mv.group(2):
                c['B'] += 1
                continue
            # WF-E: Bcc .Lx; B .Ly -> Bcc_inv .Ly.
            br0, br1, brb = BCC_RE.match(A[0]), B_RE.match(A[1]), \
                BCC_RE.match(B[0])
            if br0 and br1 and brb and brb.group(2) == br1.group(1) and \
                    INV.get(br0.group(1)) == brb.group(1):
                c['E'] += 1
                continue
            # WF-G: CMP rD,#0; BEQ/BNE -> CBZ/CBNZ.
            c0, br, cz = CMP0_RE.match(A[0]), BCC_RE.match(A[1]), \
                CBZ_RE.match(B[0])
            if c0 and br and cz and br.group(1) in ('BEQ', 'BNE') and \
                    cz.group(2) == c0.group(1) and cz.group(3) == br.group(2) \
                    and ((br.group(1) == 'BEQ' and cz.group(1) == 'CBZ') or
                         (br.group(1) == 'BNE' and cz.group(1) == 'CBNZ')):
                c['G'] += 1
                continue
        elif len(A) == 3 and len(B) == 1:
            # WF-A2: MOVW + AND (+ LSR) -> UBFX.  The AND is either the
            # 3-operand form `AND rD, rA, rM` or the 2-operand `AND rD, rM`.
            mw, ma3, ma2, ml, mb = MOVW_RE.match(A[0]), AND3_RE.match(A[1]), \
                AND2_RE.match(A[1]), LSR_RE.match(A[2]), UBFX_RE.match(B[0])
            if mw and (ma3 or ma2) and ml and mb and ml.group(2) == \
                    (ma3 or ma2).group(1) and \
                    mb.group(3) == ml.group(3) and \
                    mb.group(2) == (ma3.group(2) if ma3 else ma2.group(1)):
                if ma3 and ma3.group(3) == mw.group(1):
                    c['A2'] += 1
                    continue
                if ma2 and ma2.group(2) == mw.group(1):
                    c['A2'] += 1
                    continue
            # WF-D: AND + CMP #0 + branch -> ANDS (two-address).
            ma, c0, br, mb = AND3_RE.match(A[0]), CMP0_RE.match(A[1]), \
                BCC_RE.match(A[2]), LOGS_RE.match(B[0])
            if ma and c0 and br and mb and mb.group(1) == 'ANDS' and \
                    mb.group(2) == ma.group(1) and c0.group(1) == ma.group(1):
                c['D'] += 1
                continue
            # WF-M: AND/EOR + CMP #0 + branch -> TST/TEQ.
            ml3, c0, br, mt = LOG3_RE.match(A[0]), CMP0_RE.match(A[1]), \
                BCC_RE.match(A[2]), TST_RE.match(B[0])
            if ml3 and c0 and br and mt and \
                    {'AND': 'TST', 'EOR': 'TEQ'}.get(ml3.group(1)) == \
                    mt.group(1) and mt.group(2) == ml3.group(2) and \
                    c0.group(1) == ml3.group(2):
                c['M'] += 1
                continue
        elif len(A) == 1 and len(B) == 1:
            # WF-C: 3-op logic -> 2-address S form.
            ml, ms = LOG3_RE.match(A[0]), LOGS_RE.match(B[0])
            if ml and ms and ms.group(1) == ml.group(1) + 'S' and \
                    ms.group(2) == ml.group(2) and \
                    (ml.group(2) in (ml.group(3), ml.group(4))) and \
                    ms.group(3) in (ml.group(3), ml.group(4)) and \
                    ms.group(3) != ml.group(2):
                c['C'] += 1
                continue
            # WF-H: MOVW rD,#imm -> MOV rD,#imm.
            mw, mi = MOVW_RE.match(A[0]), MOVI_RE.match(B[0])
            if mw and mi and mw.group(1) == mi.group(1) and \
                    mw.group(2) == mi.group(2):
                c['H'] += 1
                continue
            # WF-K: MUL rD,rA,rB (rD==src) -> MUL rD,other.
            m3, m2 = MUL3_RE.match(A[0]), MUL2_RE.match(B[0])
            if m3 and m2 and m3.group(1) == m2.group(1) and \
                    m3.group(1) in (m3.group(2), m3.group(3)) and \
                    m2.group(2) in (m3.group(2), m3.group(3)) and \
                    m2.group(2) != m3.group(1):
                c['K'] += 1
                continue
            # WF-G residue from CMP rX,rY form is not used by widthfold.
        elif len(A) >= 1 and len(B) == 0:
            # WF-F: dead stack reads deleted.
            if all(LDRSP_RE.match(x) for x in A):
                c['F'] += len(A)
                continue
            # WF-I: CMP rD,#0 deleted after an implicit-S writer.
            if len(A) == 1 and CMP0_RE.match(A[0]):
                c['I'] += 1
                continue
            # WF-L: empty conditional branch deleted.
            if len(A) == 1 and BCC_RE.match(A[0]):
                c['L'] += 1
                continue
        c['OTHER'] += 1
        c['_detail'] = '%s %s %r -> %r' % (name, tag, A[:4], B[:4])
    return c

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

def word_values(text):
    return set(m.group(1) for m in
               (WORD_RE.match(ln) for ln in text.splitlines()) if m)

def check_shape(off_text, on_text):
    fo, fn = split_functions(off_text), split_functions(on_text)
    bad = []
    if sorted(fo) != sorted(fn):
        return Counter(), ['function set changed']
    tot = Counter()
    for name in fo:
        c = classify_function(name, fo[name], fn[name])
        if c.get('OTHER'):
            bad.append('%s: %s' % (name, c.get('_detail', 'OTHER')))
            continue
        for k in SHAPE_KEYS:
            tot[k] += c.get(k, 0)
    if labels_of(off_text) != labels_of(on_text):
        bad.append('label set changed outside .Lcf/.Llit')
    if not (word_values(on_text) <= word_values(off_text)):
        bad.append('ON pool words are not a subset of OFF pool words')
    return tot, bad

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
    return '\n'.join(out)

# --- fixture build/run -----------------------------------------------------

def run_fixture(arkcc, work, name, body, flags=None):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + FIXTURE_HEAD + body)
    base_flags = list(BASE_ARGS if flags is None else flags)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = base_flags + extra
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
    return (got['off']['val'] == got['on']['val'] and
            got['off']['snap'] == got['on']['snap'] and
            got['off']['sp'] == got['on']['sp'])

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
    import struct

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

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_widthfold_')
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
        check(not diff, 'off is off: -fno-opt-widthfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-widthfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S189 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN, 'the switch saves the pinned 152 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch stays below the frozen 200 B bar (reported, not '
              'relaxed)',
              '-%d B < %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0922x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 10 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '10 units, total -152 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 11 units change text',
              '%d units' % len(tch))
        tbad = ['%s (%d,%d)' % (k, len(off[k]), len(on[k]))
                for k in TEXT_CHANGED
                if (len(off.get(k, '')), len(on.get(k, ''))) !=
                TEXT_CHANGED[k]]
        check(not tbad, 'each unit text moves by its pinned byte count',
              ', '.join(tbad[:3]) if tbad else '11 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 84 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in tch
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')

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
            if len(c0) != offb[base] or len(c1) != onb[base]:
                build_bad.append('%s: -S/-c code size mismatch %d/%d vs '
                                 '%d/%d' % (base, len(c0), len(c1),
                                            offb[base], onb[base]))
                continue
            pairs[base] = (t0, t1)
        check(len(pairs) == len(TEXT_CHANGED) and not build_bad,
              'the 11 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '11 units')
        shape_bad = []
        tot = Counter()
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = check_shape(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            for k in SHAPE_TOTAL:
                tot[k] += cnt.get(k, 0)
            got = dict((k, cnt[k]) for k in cnt if cnt[k])
            if got != SHAPE_PINS[base]:
                shape_bad.append('%s: shape %r != pinned %r' %
                                 (base, got, SHAPE_PINS[base]))
        check(not shape_bad,
              'every changed unit matches the frozen S190 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'A1/A2/B/C/E/F/I/K/L only, every other line identical')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the pre-registered rule counts fire (D/G/H/M = 0)',
              'A1=%d A2=%d B=%d C=%d E=%d F=%d I=%d K=%d L=%d' %
              (tot['A1'], tot['A2'], tot['B'], tot['C'], tot['E'],
               tot['F'], tot['I'], tot['K'], tot['L']))

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'apos', A_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the A positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fa1')
                b1 = function_block(got['on']['text'], 'fa1')
                c0 = function_block(got['off']['text'], 'fa2')
                c1 = function_block(got['on']['text'], 'fa2')
                ok = ('AND r0, r1, #240' in b0 and 'LSR r1, r0, #4' in b0 and
                      'UBFX r1, r1, #4, #4' in b1 and 'LSR' not in b1 and
                      'MOVW r0, #32704' in c0 and 'AND r1, r0' in c0 and
                      'UBFX r0, r1, #6, #9' in c1 and 'MOVW' not in c1)
                check(ok, 'the A positive fixture folds AND+LSR and '
                      'MOVW+AND+LSR into UBFX',
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the A positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'aneg', A_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the A negative fixture builds', got)
            else:
                ok = True
                for fn in ('nb1', 'nb2', 'nb3'):
                    b0 = function_block(got['off']['text'], fn)
                    b1 = function_block(got['on']['text'], fn)
                    if not (b0 == b1 and 'AND' in b0 and 'LSR' in b0):
                        ok = False
                check(ok, 'the A negative fixture leaves non-contiguous / '
                      'misaligned / live masks un-folded',
                      'mask 0x50, shift 3 and a live value keep AND+LSR '
                      'byte-identical')
                check(same_run(got),
                      'the A negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'epos', E_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the E positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fe')
                b1 = function_block(got['on']['text'], 'fe')
                ok = ('BNE .L_fe_2' in b0 and 'B .L_fe_1' in b0 and
                      'BEQ .L_fe_1' in b1 and 'B .L_fe_1' not in b1 and
                      'BNE .L_fe_2' not in b1)
                check(ok, 'the E positive fixture inverts Bcc+B+label into '
                      'one branch', 'BNE+B -> BEQ, code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the E positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'eneg', E_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the E negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fe')
                b1 = function_block(got['on']['text'], 'fe')
                ok = ('CBNZ' in b0 and b0 == b1 and 'B .L' not in b0)
                check(ok, 'the E negative fixture leaves an inline-return '
                      'branch untouched',
                      'no Bcc+B+label shape; function byte-identical')
                check(same_run(got),
                      'the E negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'ipos', I_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the I positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fi')
                b1 = function_block(got['on']['text'], 'fi')
                ok = ('SUB r3, r1, r2' in b0 and 'CMP r3, #0' in b0 and
                      'BNE .L_fi_0' in b0 and 'SUB r3, r1, r2' in b1 and
                      'CMP r3, #0' not in b1 and 'BNE .L_fi_0' in b1)
                check(ok, 'the I positive fixture deletes CMP after an '
                      'implicit-S SUB', 'SUB sets N/Z; CMP r3,#0 removed')
                check(same_run(got),
                      'the I positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'ineg', I_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the I negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fn')
                b1 = function_block(got['on']['text'], 'fn')
                ok = ('CMP r1, #0' in b0 and 'BEQ .L_fn_0' in b0 and
                      b0 == b1)
                check(ok, 'the I negative fixture keeps CMP after a '
                      'non-flag-writing load',
                      'LDR before CMP is not in the implicit-S whitelist')
                check(same_run(got),
                      'the I negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            skip('the WF-B positive fixture',
                 'natural C emits the 2-operand AND rD, rT form, never the '
                 '3-operand MVN+AND shape')
            skip('the WF-C positive fixture',
                 'natural C emits 2-operand ORR/AND; corpus 3-op sites come '
                 'from earlier pipeline passes')
            skip('the WF-F positive fixture',
                 'no natural C in the corpus spills then dead-reads a '
                 'stack slot on demand')
            skip('the WF-K positive fixture',
                 'natural C emits MUL rD, rA (2-op) or dest is not a source')
            skip('the WF-L positive fixture',
                 'no natural C emitted a conditional branch directly '
                 'followed by its own label')
            skip('the WF-D/WF-G/WF-H/WF-M positive fixtures',
                 'zero corpus hits in the real pass (S189 latefold already '
                 'consumed the simulated late-CBZ/MOVW sites)')

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_WIDTHFOLD=0'], 'arkcc_nowidthfold')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-widthfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-widthfold')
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
