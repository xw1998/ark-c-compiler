#!/usr/bin/env python3
"""Gate for -fopt-latefold (S189, docs/S189LATEFOLD.md).

`-fopt-latefold` is a self-contained text-layer pass over one function's
finished Thumb assembly, run after `-fopt-epimerge` and before
`-fopt-cbz-prune`.  Eight conservative stages run in a fixed order A -> H:

  A  load zero-extend merge: `LDRB rS, <addr>; UXTB rD, rS` becomes one
     `LDRB rD, <addr>` (and LDRH/UXTH likewise); SXTB/SXTH are never merged.
  B  dead register MOV delete: `MOV rD, rS` (rD != rS) with rD not live-out
     and flags dead.
  C  dead MOV copy propagation: propagate a pure-read rD to rS when the
     source stays intact and the stop point is dead.
  D  sp zero-offset add: `ADD rD, sp, #0` becomes `MOV rD, sp` (4 B -> 2 B).
  E  zero-index load/store: E1 drops `MOV rZ,#0` before `MEM [rB, rZ(,LSL)]`
     and uses `[rB]`; E2 folds `MOV rZ,#0; LSL rI, rZ, #k; MEM [rB, rI]`
     into `MEM [rB]`.
  F  constant fold: F1/F2 turn `MOV rZ,#imm; ...; CMP` into `CMP #imm`,
     F3 folds `MOV rZ,#imm` into an ADD/SUB/logic immediate, only when the
     immediate is encodable and the net width shrinks.
  G  dual-path safe CBZ rescan: `CMP rX, #0; BEQ/BNE .L` becomes CBZ/CBNZ
     only when both successor paths overwrite the flags (or return/call)
     before any flag read, with a conservative 64 B region bound.
  H  empty B delete: drop `B .L` when the next effective line is `.L:`.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S188 ON arm
     (LT.BASE_ARGS + -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
     -fopt-cmphoist -fopt-epimerge) are byte-identical in -c code bytes and
     -S text with and without `-fno-opt-latefold`; the off totals are the
     pinned S217 figures 6,043 instructions / 15,396 code bytes / 236,440
     text bytes (the off arm carries the S217 cmphoist r12 reuse).
  2. WHAT IT IS WORTH.  With `-fopt-latefold` the corpus moves to
     5,980 instructions / 15,264 code bytes / 235,502 text bytes (-132 B,
     -0.86%); no unit grows; exactly 8 units change code bytes and every
     changed unit keeps its function set.  -132 B is BELOW the frozen 200 B
     admission bar and is reported as such; the switch still ships opt-in,
     off by default.  15,264 B is 1.0966x armcc's 13,920 B (still not
     beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-function
     normalized diffs classify every changed block as LF-A (30), LF-D (2),
     LF-E1 (2), LF-E2 (2), LF-F (8) or LF-G (21); nothing else moves, and
     LF-B / LF-C / LF-H have zero corpus hits.  All 95 units keep the same
     function and label set up to `.Lcf`/`.Llit` normalization; the ON pool
     words are a subset of the OFF pool words.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures covering the rules
     that can be triggered by natural C return the same value, the same
     512-byte SRAM snapshot and the same sp in both arms; the on arm's code
     is never larger.
  5. IT DECLINES WHEN IT MUST.  Negative fixtures (SXTB/SXTH loads, `#4`
     add, unencodable compare immediates 5000/32704/4095, a >64 B G region,
     a live MOV rD,rS, a G CMP kept by -fno-opt-cbz, and H's non-adjacent
     label) stay byte-identical in both arms and return the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_LATEFOLD=0
     refuses `-fopt-latefold` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Known fixture limits (honestly recorded): natural C in this corpus could
not be coaxed into (a) a dead `MOV rD, rS` for LF-B, (b) the three-line
`MOV rZ,#0; LSL rI, rZ, #k; MEM [rB, rI]` shape for LF-E2, or (c) a G
target block that reads flags directly.  Those checks are skipped by name
below rather than faked.

Usage: run_latefold_tests.py [path-to-arkcc]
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
import run_lowtmp_tests as LT

FLAG = '-fopt-latefold'
NOFLAG = '-fno-opt-latefold'

# OFF arm = S188 ON arm.
BASE_ARGS = LT.BASE_ARGS + ['-fopt-lowtmp', '-fopt-boolbr',
                            '-fopt-reg16', '-fopt-reg16b', '-fopt-cmphoist',
                            '-fopt-epimerge']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6043, 15396, 236440)
# With -fopt-latefold.
ON_PIN = (5980, 15264, 235502)
# Frozen admission bar; S189 is BELOW it (-132 B) and still ships opt-in,
# off by default with the shortfall reported.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10966          # round(on * 10000 / 13920) = 1.0966x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':   (924, 900),
    'stm32f4xx_hal_dma.c':      (2032, 2024),
    'stm32f4xx_hal_dma_ex.c':   (2568, 2512),
    'stm32f4xx_hal_flash.c':    (948, 944),
    'stm32f4xx_hal_flash_ex.c': (1100, 1076),
    'stm32f4xx_hal_rcc.c':      (2168, 2160),
    'stm32f4xx_hal_rcc_ex.c':   (1056, 1052),
    'stm32f4xx_ll_utils.c':     (928, 924)
}
# Units whose -S text changes, with their (off, on) text byte lengths.
# flash.c / system_stm32f4xx.c change instructions but not aligned code
# bytes; gpio.c / main.c change one 4 B -> 2 B ADD inside a 4-byte aligned
# function so code bytes also stay equal.
TEXT_CHANGED = {
    'gpio.c':                   (1017, 1013),
    'main.c':                   (2222, 2218),
    'stm32f4xx_hal_cortex.c':   (14736, 14544),
    'stm32f4xx_hal_dma.c':      (28811, 28754),
    'stm32f4xx_hal_dma_ex.c':   (47703, 47320),
    'stm32f4xx_hal_flash.c':    (13805, 13789),
    'stm32f4xx_hal_flash_ex.c': (15109, 14933),
    'stm32f4xx_hal_rcc.c':      (28396, 28337),
    'stm32f4xx_hal_rcc_ex.c':   (13779, 13763),
    'stm32f4xx_ll_utils.c':     (13324, 13309),
    'system_stm32f4xx.c':       (3090, 3074)
}
# Per-unit rule tally; total: A 30, D 2, E1 2, E2 2, F 8, G 21.
SHAPE_PINS = {
    'gpio.c':                    {'D': 1},
    'main.c':                    {'D': 1},
    'system_stm32f4xx.c':        {'A': 1},
    'stm32f4xx_hal_cortex.c':    {'A': 12},
    'stm32f4xx_hal_dma.c':       {'A': 1, 'F': 4, 'G': 1},
    'stm32f4xx_hal_dma_ex.c':    {'E1': 2, 'E2': 2, 'F': 3, 'G': 19},
    'stm32f4xx_hal_flash.c':     {'A': 1},
    'stm32f4xx_hal_flash_ex.c':  {'A': 11},
    'stm32f4xx_hal_rcc.c':       {'A': 3, 'G': 1},
    'stm32f4xx_hal_rcc_ex.c':    {'A': 1},
    'stm32f4xx_ll_utils.c':      {'F': 1},
}
SHAPE_TOTAL = {'A': 30, 'D': 2, 'E1': 2, 'E2': 2, 'F': 8, 'G': 21}
SHAPE_KEYS = ('A', 'B', 'C', 'D', 'E1', 'E2', 'F', 'G', 'H')

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LIT_RE = re.compile(r'\.Llit_\S+')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')

REG = r'(?:r\d+|sp|lr|pc)'
LD_RE = re.compile(r'^(LDRB|LDRH) (%s), (.*)$' % REG)
UX_RE = re.compile(r'^(UXTB|UXTH) (%s), (%s)$' % (REG, REG))
ADDSP_RE = re.compile(r'^ADD (r\d+), sp, #0$')
MOVSP_RE = re.compile(r'^MOV (r\d+), sp$')
MOVI_RE = re.compile(r'^(MOV|MOVW) (r\d+), (#-?\w+)$')
ZERO_RE = re.compile(r'^MOV (r\d+), #0$')
LSL_RE = re.compile(r'^LSL (r\d+), (r\d+), (#\d+)$')
MEM_RE = re.compile(
    r'^(LDR|STR|LDRB|STRB|LDRH|STRH) ([^,]+), \[([^\[\]]+)\]$')
CMP0_RE = re.compile(r'^CMP (r[0-7]), #0$')
CMPR_RE = re.compile(r'^CMP (%s), (%s)$' % (REG, REG))
CMPI_RE = re.compile(r'^CMP (%s), (#-?\w+)$' % REG)
BR_RE = re.compile(r'^(BEQ|BNE) (\.L\S+)$')
CBZ_RE = re.compile(r'^(CBZ|CBNZ) (%s), (\.L\S+)$' % REG)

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
volatile s8 gsb[64];
volatile s16 gsh[64];
volatile u32 ga[32];
struct In { u32 a; u32 b; };
struct Out { u32 x; struct In in; u32 y; };
volatile struct Out go;
"""

A_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fa(volatile u8 *p){ return p[0]; }
int main(void){ gb[0] = 7; return fa(gb); }
"""

A_NEG_FIXTURE = r"""
__attribute__((noinline)) i32 fa(volatile s8 *p){ return p[0]; }
__attribute__((noinline)) i32 fb(volatile s16 *p){ return p[0]; }
int main(void){ gsb[0] = -3; gsh[1] = -300; return fa(gsb) + fb(gsh); }
"""

D_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fd(void){ char b[12]; b[0]=1; gv=(u32)b; return b[0]; }
int main(void){ return fd(); }
"""

D_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 fd(void){ char b[16]; gv=(u32)&b[4]; return b[4]; }
int main(void){ return fd(); }
"""

E1_F3_FIXTURE = r"""
__attribute__((noinline)) u32 fe(volatile u32 *p){
  u32 i=0; p[i]=3; p[i]|=4; return p[i];
}
int main(void){ ga[0]=0; return fe(ga); }
"""

F1_FIXTURE = r"""
__attribute__((noinline)) u32 ff(u32 x){
  u32 z = 0;
  if (z == x) return 1;
  gv = x+1; gv = gv*3+7; gv ^= x<<2; gv += x*5; gv -= x*7; gv += x*11; gv ^= x*13;
  return gv + x*17 + x*19 + x*23 + x*29 + x*31;
}
int main(void){ return ff(gv); }
"""

F2_FIXTURE = r"""
__attribute__((noinline)) u32 f02(volatile u32 *p){
  if (2 == p[14]) return 1;
  return 5;
}
int main(void){ ga[14]=2; return f02(ga); }
"""

F_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 f5000(volatile u32 *p){
  u32 y=p[0]; if (y==5000) return 1; return 2;
}
__attribute__((noinline)) u32 f32704(volatile u32 *p){
  u32 y=p[0]; if (y==32704) return 1; return 2;
}
__attribute__((noinline)) u32 f4095(volatile u32 *p){
  u32 y=p[0]; if (y==4095) return 1; return 2;
}
int main(void){ ga[0]=5000; return f5000(ga)+f32704(ga)+f4095(ga); }
"""

G_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fg(u32 x){
  if (x == 0) { gv = 1; return 3; }
  gv = 2; return 4;
}
int main(void){ return fg(0); }
"""

G_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 fg(u32 x){
  if (x == 0) { gv = 1; return 3; }
  gv = x+1; gv = gv*3+7; gv ^= x<<2; gv += x*5; gv -= x*7; gv += x*11; gv ^= x*13;
  return gv + x*17 + x*19 + x*23 + x*29 + x*31;
}
int main(void){ return fg(0); }
"""

C_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fc(u32 a,u32 b,u32 c,u32 d,u32 e,u32 f,u32 g){
  u32 t = a+b*3+c*5+d*7+e*11+f*13+g*17;
  u32 q = t ^ (t>>3);
  u32 r = q + (q<<2);
  return r + gv + b;
}
int main(void){ return fc(1,2,3,4,5,6,7); }
"""

B_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 fb(u32 x, u32 y){ return y; }
int main(void){ return fb(gv, 7); }
"""

H_FIXTURE = r"""
__attribute__((noinline)) u32 fh(u32 x){ if (x) { gv=1; } return gv; }
int main(void){ return fh(gv); }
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

def load_repl(b, a_ldr, a_ux):
    m0, m1, mb = LD_RE.match(a_ldr), UX_RE.match(a_ux), LD_RE.match(b)
    if not (m0 and m1 and mb):
        return False
    if m0.group(1) != mb.group(1):
        return False
    if {"LDRB": "UXTB", "LDRH": "UXTH"}[m0.group(1)] != m1.group(1):
        return False
    if m1.group(3) != m0.group(2) or mb.group(2) != m1.group(2):
        return False
    return mb.group(3) == m0.group(3)

def classify_function(name, off, on):
    """Classify one function's normalized diff into the frozen S189 buckets."""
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
            # LF-A: LDRB/LDRH + UXTB/UXTH -> widened load.
            if load_repl(B[0], A[0], A[1]):
                c['A'] += 1
                continue
            # LF-E1: MOV rZ,#0 ; MEM [rB, rZ(, LSL #k)] -> MEM [rB].
            mz, ma, mb = ZERO_RE.match(A[0]), MEM_RE.match(A[1]), MEM_RE.match(B[0])
            if mz and ma and mb and ma.group(1) == mb.group(1) and \
                    ma.group(2) == mb.group(2):
                inner = [p.strip() for p in ma.group(3).split(',')]
                binner = [p.strip() for p in mb.group(3).split(',')]
                if len(inner) in (2, 3) and len(binner) == 1 and \
                        inner[0] == binner[0] and inner[1] == mz.group(1):
                    if len(inner) == 2 or \
                            re.match(r'^LSL #(?:[1-9]|[12]\d|3[01])$',
                                     inner[2]):
                        c['E1'] += 1
                        continue
            # LF-F2: MOV/MOVW rX,#imm ; CMP rY,rX -> CMP rY,#imm.
            mi, mc, mb2 = MOVI_RE.match(A[0]), CMPR_RE.match(A[1]), \
                CMPI_RE.match(B[0])
            if mi and mc and mb2 and mc.group(2) == mi.group(2) and \
                    mb2.group(1) == mc.group(1) and \
                    mb2.group(2) == mi.group(3):
                c['F'] += 1
                continue
            # LF-G from CMP rX,#0.
            m0, br, cz = CMP0_RE.match(A[0]), BR_RE.match(A[1]), \
                CBZ_RE.match(B[0])
            if m0 and br and cz and cz.group(2) == m0.group(1) and \
                    cz.group(3) == br.group(2) and \
                    ((br.group(1) == 'BEQ' and cz.group(1) == 'CBZ') or
                     (br.group(1) == 'BNE' and cz.group(1) == 'CBNZ')):
                c['G'] += 1
                continue
            # LF-G from CMP rX,rY where rX is the zero register.
            mr = CMPR_RE.match(A[0])
            if mr and br and cz and cz.group(2) == mr.group(2) and \
                    cz.group(3) == br.group(2) and \
                    ((br.group(1) == 'BEQ' and cz.group(1) == 'CBZ') or
                     (br.group(1) == 'BNE' and cz.group(1) == 'CBNZ')):
                c['G'] += 1
                continue
        elif len(A) == 3 and len(B) == 1:
            # LF-E2: MOV rZ,#0 ; LSL rI,rZ,#k ; MEM [rB,rI] -> MEM [rB].
            mz, ml = ZERO_RE.match(A[0]), LSL_RE.match(A[1])
            ma, mb = MEM_RE.match(A[2]), MEM_RE.match(B[0])
            if mz and ml and ma and mb and ml.group(2) == mz.group(1) and \
                    ma.group(1) == mb.group(1) and ma.group(2) == mb.group(2):
                inner = [p.strip() for p in ma.group(3).split(',')]
                binner = [p.strip() for p in mb.group(3).split(',')]
                if len(inner) == 2 and len(binner) == 1 and \
                        inner[0] == binner[0] and inner[1] == ml.group(1):
                    c['E2'] += 1
                    continue
            # LF-F1 + LF-G: CMP x,rY ; BEQ/BNE ; MOV x,#0 -> CBZ/CBNZ rY.
            mr, br = CMPR_RE.match(A[0]), BR_RE.match(A[1])
            mz2, cz = ZERO_RE.match(A[2]), CBZ_RE.match(B[0])
            if mr and br and mz2 and cz and mr.group(1) == mz2.group(1) and \
                    cz.group(2) == mr.group(2) and \
                    cz.group(3) == br.group(2) and \
                    ((br.group(1) == 'BEQ' and cz.group(1) == 'CBZ') or
                     (br.group(1) == 'BNE' and cz.group(1) == 'CBNZ')):
                c['F'] += 1
                c['G'] += 1
                continue
        elif len(A) == 1 and len(B) == 0:
            # LF-F1/F2: the materialising MOV/MOVW is deleted.
            if MOVI_RE.match(A[0]):
                c['F'] += 1
                continue
        elif len(A) == 1 and len(B) == 1:
            # LF-D: ADD rD, sp, #0 -> MOV rD, sp.
            ma, mb = ADDSP_RE.match(A[0]), MOVSP_RE.match(B[0])
            if ma and mb and ma.group(1) == mb.group(1):
                c['D'] += 1
                continue
            # LF-F1 residue: CMP rX,rY -> CMP r?, #imm after MOV delete.
            mc, mi = CMPR_RE.match(A[0]), CMPI_RE.match(B[0])
            if mc and mi and mi.group(1) in (mc.group(1), mc.group(2)):
                c['F'] += 1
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

    work = tempfile.mkdtemp(prefix='arkcc_latefold_')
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
        check(not diff, 'off is off: -fno-opt-latefold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-latefold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S217 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN, 'the switch saves the pinned 132 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch stays below the frozen 200 B bar (reported, not '
              'relaxed)',
              '-%d B < %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0966x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 8 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '8 units, total -132 B')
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
              'every changed unit matches the frozen S189 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'A/D/E1/E2/F/G only, every other line identical')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the pre-registered rule counts fire (B/C/H = 0)',
              'A=%d D=%d E1=%d E2=%d F=%d G=%d' %
              (tot['A'], tot['D'], tot['E1'], tot['E2'], tot['F'],
               tot['G']))

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'apos', A_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the A positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fa')
                b1 = function_block(got['on']['text'], 'fa')
                ok = ('LDRB r1, [r0, #0]' in b0 and 'UXTB r0, r1' in b0 and
                      'LDRB r0, [r0, #0]' in b1 and 'UXTB' not in b1)
                check(ok, 'the A positive fixture merges LDRB+UXTB',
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
                b0 = function_block(got['off']['text'], 'fa')
                b1 = function_block(got['on']['text'], 'fa')
                c0 = function_block(got['off']['text'], 'fb')
                c1 = function_block(got['on']['text'], 'fb')
                ok = ('LDRB r1, [r0, #0]' in b0 and 'SXTB r0, r1' in b0 and
                      b0 == b1 and
                      'LDRSH r1, [r0, #0]' in c0 and 'SXTH r0, r1' in c0 and
                      c0 == c1)
                check(ok, 'the A negative fixture leaves SXTB/SXTH loads '
                      'untouched', 'LDRB/UXTB merge never fires on signed '
                      'extensions')
                check(same_run(got),
                      'the A negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'dpos', D_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the D positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fd')
                b1 = function_block(got['on']['text'], 'fd')
                ok = ('ADD r0, sp, #0' in b0 and 'MOV r0, sp' in b1 and
                      'ADD r0, sp, #0' not in b1)
                check(ok, 'the D positive fixture rewrites ADD sp,#0 to MOV',
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the D positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'dneg', D_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the D negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fd')
                b1 = function_block(got['on']['text'], 'fd')
                ok = ('ADD r0, sp, #0' in b0 and
                      'ADD r1, r0, #4' in b0 and
                      'MOV r0, sp' in b1 and
                      'ADD r1, r0, #4' in b1)
                check(ok, 'the D negative fixture keeps the #4 add',
                      'only ADD sp,#0 moves; ADD #4 is untouched')
                check(same_run(got),
                      'the D negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'e1f3', E1_F3_FIXTURE, flags=[])
            if isinstance(got, str):
                check(False, 'the E1/F3 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fe')
                b1 = function_block(got['on']['text'], 'fe')
                ok = ('ADD r5, r8, r7' in b0 and 'LDR r0, [r8, r7]' in b0 and
                      'ADD r5, r8, #0' in b1 and 'LDR r0, [r8]' in b1 and
                      'MOV r7, #0' not in b1)
                check(ok, 'the E1/F3 positive fixture drops zero-index and '
                      'folds constant zero ADD',
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the E1/F3 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f1', F1_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F1 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'ff')
                b1 = function_block(got['on']['text'], 'ff')
                ok = ('MOV r1, #0' in b0 and 'CMP r1, r0' in b0 and
                      'CMP r0, #0' in b1 and 'MOV r1, #0' not in b1)
                check(ok, 'the F1 positive fixture folds MOV #0 into CMP',
                      'CMP r0,#0 replaces MOV+CMP; >64 B region keeps BNE')
                check('CBNZ' not in b1 and 'CBZ' not in b1 and
                      'BNE' in b1,
                      'the G check declines the >64 B region',
                      'pre-frozen region bound respected')
                check(same_run(got),
                      'the F1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f2', F2_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F2 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f02')
                b1 = function_block(got['on']['text'], 'f02')
                ok = ('MOV r1, #2' in b0 and 'CMP r1, r2' in b0 and
                      'CMP r2, #2' in b1 and 'MOV r1, #2' not in b1)
                check(ok, 'the F2 positive fixture folds CMP against a '
                      'materialised constant', 'MOV #2 deleted, CMP r2,#2')
                check(same_run(got),
                      'the F2 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'fneg', F_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F negative fixture builds', got)
            else:
                ok = True
                for fn, imm in (('f5000', 'MOVW r0, #5000'),
                                ('f32704', 'MOVW r0, #32704'),
                                ('f4095', 'MOVW r0, #4095')):
                    b0 = function_block(got['off']['text'], fn)
                    b1 = function_block(got['on']['text'], fn)
                    if not (imm in b0 and b0 == b1):
                        ok = False
                check(ok, 'the F negative fixture leaves unencodable '
                      'immediates un-folded',
                      '5000 / 32704 / 4095 keep MOVW+CMP byte-identical')
                check(same_run(got),
                      'the F negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            G_FLAGS = BASE_ARGS + ['-fno-opt-cbz']
            got = run_fixture(arkcc, work, 'gpos', G_POS_FIXTURE,
                              flags=G_FLAGS)
            if isinstance(got, str):
                check(False, 'the G positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fg')
                b1 = function_block(got['on']['text'], 'fg')
                ok = ('CMP r0, #0' in b0 and 'BNE' in b0 and
                      'CBNZ r0,' in b1 and 'CMP r0, #0' not in b1)
                check(ok, 'the G positive fixture fuses CMP r0,#0 + BNE '
                      'into CBNZ', 'both paths are flag-safe')
                check(same_run(got),
                      'the G positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'gneg', G_NEG_FIXTURE,
                              flags=G_FLAGS)
            if isinstance(got, str):
                check(False, 'the G negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fg')
                b1 = function_block(got['on']['text'], 'fg')
                ok = ('CMP r0, #0' in b0 and 'BNE' in b0 and b0 == b1)
                check(ok, 'the G negative (>64 B region) is untouched',
                      'CMP r0,#0 + BNE kept byte-identical')
                check(same_run(got),
                      'the G negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'cpos', C_POS_FIXTURE, flags=[])
            if isinstance(got, str):
                check(False, 'the C positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fc')
                b1 = function_block(got['on']['text'], 'fc')
                ok = ('MOV r8, r5' in b0 and 'LSL r7, r8, #2' in b0 and
                      'MOV r8, r5' not in b1 and 'LSL r7, r5, #2' in b1 and
                      'MOV r0, r5' in b1)
                check(ok, 'the C positive fixture propagates the dead copy',
                      'MOV r8,r5 deleted; reads use r5')
                check(same_run(got),
                      'the C positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'bneg', B_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the B negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fb')
                b1 = function_block(got['on']['text'], 'fb')
                ok = 'MOV r0, r1' in b0 and b0 == b1
                check(ok, 'the B negative fixture keeps a live MOV r0,r1',
                      'return value rD live-out is never deleted')
                check(same_run(got),
                      'the B negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'hfx', H_FIXTURE, flags=[])
            if isinstance(got, str):
                check(False, 'the H positive/negative fixture builds', got)
            else:
                m0 = function_block(got['off']['text'], 'main')
                m1 = function_block(got['on']['text'], 'main')
                f0 = function_block(got['off']['text'], 'fh')
                f1 = function_block(got['on']['text'], 'fh')
                ok = ('B .L_main_2' in m0 and 'B .L_main_2' not in m1 and
                      'B .L_fh_1' in f0 and f0 == f1)
                check(ok, 'the H fixture deletes only the adjacent empty B',
                      'B before its label goes; B with another label '
                      'between stays')
                check(same_run(got),
                      'the H fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            skip('the LF-B positive fixture',
                 'no natural C in the corpus emits a dead MOV rD,rS')
            skip('the LF-E2 positive fixture',
                 'no natural C emitted MOV rZ,#0; LSL rI,rZ,#k; MEM [rB,rI]')
            skip('the LF-G direct-flag-read negative fixture',
                 'natural C overwrites flags before the target block reads '
                 'them; the >64 B W region negative is covered above')

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_LATEFOLD=0'], 'arkcc_nolatefold')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-latefold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts -fno-opt-latefold')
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
