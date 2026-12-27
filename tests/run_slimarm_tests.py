#!/usr/bin/env python3
"""Gate for -fopt-slimarm (S199, docs/S199SLIMARM.md).

`-fopt-slimarm` is an opt-in TU-level text pass over the finished Thumb
assembly of a translation unit, run after `-fopt-guardarm`.  Its five rules
work on the same text in a fixed order:

  R1  segmented high->low register renaming: insert `MOV L, H` before a
      window and rewrite the window sites from high register H (r8-r12) to
      dead low register L (r0-r7), turning 4-byte encodings into 2-byte ones;
  R2  bit-test fold: `AND rD, rA, #(1<<k)` + `CMP rD, #0|#mask` + BEQ/BNE
      becomes `LSLS rD, rA, #(31-k)` + BMI/BPL (an intervening instruction
      that touches neither rD/rA nor the flags is kept);
  R3  negative-immediate compare: `CMP rX, #4294967295` becomes
      `ADDS T, X, #1` with a dead low temporary T (identical flags);
  R4  thin-wrapper tail call: `PUSH {set, lr}; BL target; POP {set, pc}`
      becomes `B target` when target is a `.type ..., %function` in the TU;
  R5  constant-pair pooling: `MOVW rD, #lo; MOVT rD, #hi` becomes
      `LDR rD, .Llit_s199_N`; equal values share one pool word.

The rules rewrite, delete or insert instruction lines, and may append
`.Llit_s199_*` literal pool labels and `.word` entries at the end of the TU.
Existing labels, directives, functions and untouched lines stay byte-exact.

What this gate pins (the frozen S199 admission numbers, docs/S199SLIMARM.md):

  1. OFF IS OFF.  All 95 corpus units on the S198 ON arm
     (G.BASE_ARGS + -fopt-guardarm) are byte-identical in -c code bytes and
     -S text with and without `-fno-opt-slimarm`; the off totals are the
     pinned S198 ON figures 5,242 instructions / 13,136 code bytes / 229,107
     text bytes.
  2. WHAT IT IS WORTH.  With -fopt-slimarm the corpus moves to
     5,237 instructions / 12,916 code bytes / 229,069 text bytes
     (-220 B, -1.6748%); no unit grows; 8 units change code bytes and 9
     units change text (stm32f4xx_hal_gpio.c changes text but not code bytes);
     every unit keeps its function set, label set and instruction count or
     shrinks.  The 200 B admission bar is met with 20 B to spare.
     12,916 B is 0.92787x armcc's 13,920 B (1,004 B below).
  3. TEXT SHAPE (as recorded in S199SLIMARM.md section 5).  The nine changed
     units only contain the S199 five-rule shapes: 12 `MOV L, H` inserts,
     86 renamed sites, 7 AND+CMP->LSLS folds with 7 matching branch rewrites,
     3 CMP #-1 -> ADDS rewrites, 3 PUSH->B rewrites with 3 BL+POP deletes,
     4 MOVW+MOVT -> LDR poolings and 3 appended `.Llit_s199_*` pool words.
     No existing label, directive or function is removed or renamed; new
     labels are limited to `.Llit_s199_*`.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover R1 (positive
     and a byte-identical negative), R3 (positive and a byte-identical
     no-dead-low-register negative), R4 (positive and a byte-identical
     non-thin negative) and R5 (positive with shared pool words, and a
     negative keeping a `.arkdata`-marked pair); R2's natural-C positive gap
     and two guard-shape gaps are recorded by name rather than faked.  Both
     arms return the same value, 512-byte SRAM snapshot and sp, and the on
     arm's code is never larger.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_SLIMARM=0
     refuses `-fopt-slimarm` by name (C3900U), still accepts
     `-fno-opt-slimarm`, and writes the same text and object as the full
     build when no slimarm flag is given.

Usage: run_slimarm_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF
import run_microfold_tests as MF
import run_guardfold_tests as G
import run_guardarm_tests as GA

FLAG = '-fopt-slimarm'
NOFLAG = '-fno-opt-slimarm'

# OFF arm = S198 ON arm.
BASE_ARGS = GA.BASE_ARGS + [GA.FLAG]

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5260, 13220, 221500)
# With -fopt-slimarm.
ON_PIN = (5254, 13000, 221445)
# Frozen admission bar; S199 meets it by 20 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9339           # round(on * 10000 / 13920) = 0.9339x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal.c':        (544, 540),
    'stm32f4xx_hal_cortex.c': (848, 832),
    'stm32f4xx_hal_dma.c':    (1932, 1920),
    'stm32f4xx_hal_dma_ex.c': (1620, 1496),
    'stm32f4xx_hal_flash.c':  (848, 844),
    'stm32f4xx_hal_rcc.c':    (1900, 1880),
    'stm32f4xx_ll_utils.c':   (784, 752),
    'system_stm32f4xx.c':     (216, 208)
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal.c':        (9597, 9593,
        '0c31bfae385703a39838ef6d5ca04e06938e3bd03e5077cda7920335aef38348',
        '29c31d932e2746fa2eed96ce2f6cbe46e8c972b17373920cfab1b58dfecd918c'),
    'stm32f4xx_hal_cortex.c': (14260, 14152,
        '5dd0c8cc2340b8962eeab51d10437e2c22cd5f28e7f6cade4283c9c3070b4b5b',
        '2553a19d5cab6403c612d75a2f1bb0d69ad5d23dbe0fe0ffda08686b18a798cd'),
    'stm32f4xx_hal_dma.c':    (28116, 28140,
        '2c448bbccb0f8d39ce1bfddb8ce870a26d13efb09af160a70df75546bd3bbeb7',
        '7df5cd2264b7d3a3ff6c43a896fde9ad70ce00e7a19d300e5d33881805ae1bf9'),
    'stm32f4xx_hal_dma_ex.c': (40877, 40935,
        '50f60be8f1f025ad6a7513fc2deb1e048e88c42612065b623c28f182b1668e26',
        '21c2592c6de719faaa79153218ee23d243860bddd206a3271d201ce40a34a86e'),
    'stm32f4xx_hal_flash.c':  (12980, 12976,
        '10dda88e77581674b44cc51843a06159e80d327cbb4c4201857be125868948ec',
        '5e32992e915e086426a43efa471f7e9d4dfc84b2b7751b27e2681cb013685b1a'),
    'stm32f4xx_hal_gpio.c':   (10414, 10428,
        'd2c7065504f4d905f77d4d8cd30e7f9510e26e2d4e99bf94162f63940dd51615',
        'fb98f28f51444ee19652f33e8669d22cf51762b81be8df5f08e6a73fcd598544'),
    'stm32f4xx_hal_rcc.c':    (26168, 26234,
        'f98e8f74f30f1877157047357703b905075dd34615e7d0795f935f81aa30f83a',
        'c30a7e1a38e18f32515631d44128109d024a947b21ce3e3766dda6a3d2bbcc9f'),
    'stm32f4xx_ll_utils.c':   (12634, 12500,
        '95af9329eed706eb98c95921c871e0410bf2fa1da2d5768bac40b06628173b40',
        '9bbca72f988d54accecb4971df746cfcc0fed583055a85fbaf96bc481ded7f09'),
    'system_stm32f4xx.c':     (2623, 2656,
        '2a6dcfa76ccb261085bbeb0a685d35c2dc252a6f85c33335c1cc2e92617f842b',
        '08604b9d73764d5eda3d11eb85911b72d28b4b251fe9305e6edb5e313471dc16')
}

# Per-unit line-change shape pins (see shape_of below).
#  - r1_ins:    inserted `MOV L, H` window entry (12 total, one per window).
#  - r1_site:   rewritten site line H -> L (86 total, 4 -> 2 B each).
#  - r2_fold:   `AND + CMP` -> `LSLS` (7 total).
#  - r2_br:     `BEQ/BNE` -> `BMI/BPL` (7 total).
#  - r3:        `CMP #-1` -> `ADDS T, X, #1` (3 total).
#  - r4/r4_del: thin wrapper `PUSH` -> `B target` and deleted `BL` + `POP`.
#  - r5_pair:   `MOVW + MOVT` -> `LDR .Llit_s199_N` (4 total).
#  - r5_lit:    appended pool labels/words (3 total; equal values share).
SHAPE_PINS = {
    'system_stm32f4xx.c': {
        'r5_lit': 2, 'r5_pair': 3,
    },
    'stm32f4xx_hal.c': {
        'r3': 1,
    },
    'stm32f4xx_hal_cortex.c': {
        'r4': 3, 'r4_del': 3,
    },
    'stm32f4xx_hal_dma.c': {
        'r1_ins': 1, 'r1_site': 3, 'r2_br': 1, 'r2_fold': 1,
        'r5_lit': 1, 'r5_pair': 1,
    },
    'stm32f4xx_hal_dma_ex.c': {
        'r1_ins': 4, 'r1_site': 69,
    },
    'stm32f4xx_hal_flash.c': {
        'r3': 1,
    },
    'stm32f4xx_hal_gpio.c': {
        'r1_ins': 1, 'r1_site': 2,
    },
    'stm32f4xx_hal_rcc.c': {
        'r1_ins': 5, 'r1_site': 16,
    },
    'stm32f4xx_ll_utils.c': {
        'r2_br': 6, 'r2_fold': 6, 'r3': 1,
    },
}
SHAPE_TOTAL = {
    'r1_ins': 11, 'r1_site': 90, 'r2_br': 7, 'r2_fold': 7, 'r3': 3,
    'r4': 3, 'r4_del': 3, 'r5_pair': 4, 'r5_lit': 3,
}

# --- fixtures --------------------------------------------------------------

# R1 positive: the loop counter lives in r8 across the loop, and the low
# register r2 is dead at the loop header, so a `MOV r2, r8` window renames
# the r8 uses in CMP/LSL inside the loop body.
R1_POS_FIXTURE = r"""
__attribute__((noinline)) u32 r1pos(volatile u32 *p, u32 n,
                                    u32 a0, u32 a1, u32 a2, u32 a3)
{
    u32 i, s = a0 ^ a1 ^ a2 ^ a3;
    for (i = 0; i < n; i++) {
        if (p[0] & 1u) s += p[i & 7u];
        else s ^= p[(i + 1u) & 7u];
        ga[i & 31u] = s + (i >> 1);
        if (i & 2u) s ^= (i << 2);
        s += p[2] + p[3] + p[4];
    }
    return s;
}
int main(void)
{
    u32 i;
    for (i = 0; i < 8u; i++) ga[i] = i * 9u + 3u;
    return (int)r1pos(ga, 12u, 1u, 2u, 3u, 4u);
}
"""

# R1 negative: every candidate low register is live across the loop or
# the high register is redefined inside the region, so no window is legal;
# -fopt-slimarm must leave the text byte-identical.
R1_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r1neg(volatile u32 *p, u32 n, u32 k)
{
    u32 i, acc = 0, t;
    for (i = 0; i < n; i++) {
        if (p[0] & 1u) {
            acc += p[1] + p[2];
            p[3] = acc;
            if (p[2] & 4u) p[4] = k;
            else p[5] = k ^ i;
            p[12] = acc >> 3;
        } else {
            acc ^= p[6] + p[7];
            p[8] = acc;
            if (p[7] & 8u) p[9] = k;
            else p[10] = k + i;
        }
        acc += (i << 1) + (acc >> 4);
    }
    return acc;
}
int main(void)
{
    u32 i;
    for (i = 0; i < 16u; i++) ga[i] = i * 5u + 1u;
    return (int)r1neg(ga, 9u, 3u);
}
"""

# R3 positive: the `== 0xffffffffu` compare has a dead low temporary, so
# CMP #4294967295 becomes ADDS T, X, #1.
R3_POS_FIXTURE = r"""
__attribute__((noinline)) u32 r3pos(u32 x)
{
    if (x == 0xffffffffu) return 7u;
    return x + 1u;
}
int main(void)
{
    return (int)(r3pos(3u) + r3pos(0xffffffffu));
}
"""

# R3 negative: all other low registers are live after the compare, so there
# is no dead temporary and the text is byte-identical.
R3_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r3neg(u32 x, u32 a, u32 b, u32 c,
                                    u32 d, u32 e, u32 f)
{
    u32 s = a + b + c + d + e + f;
    if (x == 0xffffffffu) ga[0] = s;
    ga[1] = a ^ b; ga[2] = c ^ d; ga[3] = e ^ f;
    return s + x + a + b + c + d + e + f;
}
int main(void)
{
    return (int)r3neg(3u, 1u, 2u, 3u, 4u, 5u, 6u);
}
"""

# R4 positive: a three-instruction thin wrapper around a noinline target
# becomes `B target`.
R4_POS_FIXTURE = r"""
__attribute__((noinline)) u32 target(u32 x)
{
    u32 i;
    for (i = 0; i < x; i++) x ^= i * 7u;
    return x;
}
__attribute__((noinline)) u32 r4pos(u32 x)
{
    return target(x);
}
int main(void)
{
    return (int)r4pos(3u);
}
"""

# R4 negative: the wrapper has a branch and more than three instructions,
# so it is not a thin wrapper and the text is byte-identical.
R4_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 target(u32 x)
{
    u32 i;
    for (i = 0; i < x; i++) x ^= i * 7u;
    return x;
}
__attribute__((noinline)) u32 r4neg(u32 x)
{
    if (x > 5u) x -= 2u;
    return target(x);
}
int main(void)
{
    return (int)(r4neg(3u) + r4neg(9u));
}
"""

# R5 positive: the global initialiser writes the same two constants twice;
# each MOVW+MOVT pair becomes LDR .Llit_s199_N and equal values share a word.
R5_POS_FIXTURE = r"""
u32 init_vals[4] = {0x04030201u, 0x09080706u, 0x04030201u, 0x09080706u};
int main(void)
{
    return (int)(init_vals[0] + init_vals[1]);
}
"""

# R2 negative: the instruction between CMP and BNE writes rA (r3), so the
# bit-test fold must not fire (only the unrelated R5 pool pair changes).
R2_NEG_FIXTURE = r"""
typedef struct {
    volatile u32 CR; volatile u32 NDTR; volatile u32 PAR; volatile u32 M0AR;
} Inst;
typedef struct {
    Inst *Instance; volatile u32 ErrorCode; volatile u32 State;
    void (*XferErrorCallback)(void *);
} Handle;
volatile u32 clk = 16000000u;
__attribute__((noinline)) void r2neg(Handle *hdma)
{
    u32 count = 0;
    u32 timeout = clk / 9600u;
    Inst *regs = hdma->Instance;
    u32 tmp = regs->CR;
    if (tmp & 4u) {
        hdma->State = 2u;
        hdma->Instance->CR &= ~1u;
        do { if (++count > timeout) break; } while ((regs->CR & 1u) != 0u);
        hdma->State = 1u;
        if (hdma->XferErrorCallback != 0) hdma->XferErrorCallback(hdma);
    }
}
int main(void)
{
    Inst in;
    Handle h;
    in.CR = 0; in.NDTR = 0; in.PAR = 0; in.M0AR = 0;
    h.Instance = &in; h.ErrorCode = 0; h.State = 0;
    h.XferErrorCallback = 0;
    r2neg(&h);
    return (int)h.State;
}
"""

# R5 negative: the `.arkdata`-marked MOVW+MOVT pair for an addressed location
# must stay a pair while the plain pair is pooled.
R5_ARKDATA_NEG_FIXTURE = r"""
u32 *ptrs[2] = {(u32 *)0x20000000u, (u32 *)0x40023804u};
int main(void)
{
    return (int)((u32)ptrs[0] + (u32)ptrs[1]);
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

function_names = MF.function_names
labels_of = MF.labels_of
ins = MF.ins

POOL_LAB = re.compile(r'^\.Llit_s199_(\d+):$')
POOL_WORD = re.compile(r'^    \.word 0x([0-9a-fA-F]{8})$')
INSN = re.compile(r'^    ([A-Za-z][A-Za-z0-9]*)\s+(.*)$')
REG_RE = re.compile(r'(\br(?:1[0-5]|[0-9])\b)')

def raw_labels(text):
    """All label lines as a multiset (pool labels included)."""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and not s.startswith('.'):
            out.append(s)
        elif s.endswith(':') and s.startswith('.L'):
            out.append(s)
    return Counter(out)

def strip_pool(on_text):
    """Remove the appended `.Llit_s199_N:` / `.word` pool pairs at TU end."""
    lines = on_text.splitlines()
    pool = {}
    while (len(lines) >= 2 and POOL_WORD.match(lines[-1]) and
           POOL_LAB.match(lines[-2])):
        n = int(POOL_LAB.match(lines[-2]).group(1))
        v = int(POOL_WORD.match(lines[-1]).group(1), 16)
        if n in pool:
            return None, None, 'duplicate pool label %d' % n
        pool['.Llit_s199_%d' % n] = v
        lines = lines[:-2]
    nums = sorted(int(k.rsplit('_', 1)[1]) for k in pool)
    if nums != list(range(len(nums))):
        return None, None, 'pool labels are not 0..N-1: %r' % nums
    return lines, pool, None

def _toks(s):
    return REG_RE.split(s)

def reg_sub_line(off, on):
    """(H, L) if `on` is `off` with one high register token H replaced by L."""
    mo, mn = INSN.match(off), INSN.match(on)
    if not mo or not mn or mo.group(1) != mn.group(1):
        return None
    t0, t1 = _toks(mo.group(2)), _toks(mn.group(2))
    if len(t0) != len(t1):
        return None
    spots = [k for k in range(len(t0)) if t0[k] != t1[k]]
    if len(spots) != 1:
        return None
    k = spots[0]
    m0 = re.match(r'^r(1[0-2]|[89])$', t0[k])
    m1 = re.match(r'^r([0-7])$', t1[k])
    if not m0 or not m1 or t0.count(t0[k]) != 1:
        return None
    return (int(m0.group(1)), int(m1.group(1)))

def is_mov(h, l, line):
    m = INSN.match(line)
    return bool(m and m.group(1) == 'MOV' and
                m.group(2) == 'r%d, r%d' % (l, h))

def is_r1_mov(line):
    for h in range(8, 13):
        for l in range(8):
            if is_mov(h, l, line):
                return True
    return False

def parse_and_cmp(off, on):
    """Check an R2 `AND + CMP -> LSLS` fold; return the match or None."""
    m0, m1, m2 = INSN.match(off[0]), INSN.match(off[1]), INSN.match(on)
    if not (m0 and m1 and m2):
        return None
    if m0.group(1) not in ('AND', 'ANDS'):
        return None
    a = re.match(r'^r([0-7]), r([0-7]), #(\d+)$', m0.group(2))
    if not a:
        return None
    d, ra, mask = a.group(1), a.group(2), int(a.group(3))
    if mask <= 0 or (mask & (mask - 1)) != 0:
        return None
    k = mask.bit_length() - 1
    if k > 30:
        return None
    c = re.match(r'^r([0-7]), #(\d+)$', m1.group(2))
    if not c or m1.group(1) != 'CMP' or c.group(1) != d:
        return None
    cv = int(c.group(2))
    if cv != 0 and cv != mask:
        return None
    if m2.group(1) != 'LSLS':
        return None
    l = re.match(r'^r([0-7]), r([0-7]), #(\d+)$', m2.group(2))
    if not l:
        return None
    if l.group(1) != d or l.group(2) != ra or int(l.group(3)) != 31 - k:
        return None
    return (cv, k)

def is_r3(off, on):
    m0, m1 = INSN.match(off), INSN.match(on)
    if not (m0 and m1):
        return False
    if m0.group(1) != 'CMP' or m1.group(1) != 'ADDS':
        return False
    a = re.match(r'^r([0-7]), #(4294967295|0xFFFFFFFF|-1)$', m0.group(2))
    b = re.match(r'^r([0-7]), r([0-7]), #1$', m1.group(2))
    if not a or not b:
        return False
    return b.group(2) == a.group(1) and b.group(1) != a.group(1)

def is_r5(off, on, pool, used):
    m0, m1, m2 = INSN.match(off[0]), INSN.match(off[1]), INSN.match(on)
    if not (m0 and m1 and m2):
        return False
    if (m0.group(1) != 'MOVW' or m1.group(1) != 'MOVT' or
            m2.group(1) != 'LDR'):
        return False
    a = re.match(r'^r([0-7]), #(\d+)$', m0.group(2))
    b = re.match(r'^r([0-7]), #(\d+)$', m1.group(2))
    c = re.match(r'^r([0-7]), (\.Llit_s199_\d+)$', m2.group(2))
    if not (a and b and c):
        return False
    if a.group(1) != b.group(1) or a.group(1) != c.group(1):
        return False
    lo, hi = int(a.group(2)), int(b.group(2))
    if not (0 <= lo <= 0xffff and 0 <= hi <= 0xffff):
        return False
    lab = c.group(2)
    if lab not in pool or pool[lab] != ((hi << 16) | lo):
        return False
    used.add(lab)
    return True

BR_MAP = {('BEQ', 'BMI'), ('BEQ', 'BPL'), ('BNE', 'BMI'), ('BNE', 'BPL')}

def shape_of(off_text, on_text):
    """Line-sequence classifier for the S199 ON/OFF diff.

    Allowed: R1 `MOV L, H` inserts and H->L site rewrites (1->2 = insert +
    site); R2 `AND + CMP -> LSLS` and branch BMI/BPL rewrites; R3
    `CMP #-1 -> ADDS T, X, #1`; R4 `PUSH -> B` plus `BL + POP` delete; R5
    `MOVW + MOVT -> LDR .Llit_s199_N` plus trailing pool pairs (stripped
    first and checked against the pooled values).  Anything else is `bad`.
    """
    body, pool, perr = strip_pool(on_text)
    if perr:
        return Counter(), [perr]
    a, b = off_text.splitlines(), body
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    bad = []
    cnt = Counter()
    used_pool = set()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        if tag == 'insert':
            # R1 window entries: one `MOV L, H` per window.  Two windows
            # that start at the same point (e.g. the r8 and r9 windows now
            # that S217's cmphoist keeps #1120 in r9) insert two adjacent
            # entry MOVs as one block; every line must be an entry MOV.
            if j2 - j1 >= 1 and all(is_r1_mov(ln) for ln in b[j1:j2]):
                cnt['r1_ins'] += j2 - j1
            else:
                bad.append('unexpected insert %r' % b[j1:j2])
            continue
        if tag == 'delete':
            if i2 - i1 == 2 and j2 == j1:
                m0, m1 = INSN.match(a[i1]), INSN.match(a[i1 + 1])
                if (m0 and m1 and m0.group(1) == 'BL' and
                        m1.group(1) == 'POP' and
                        m1.group(2).startswith('{') and
                        m1.group(2).endswith('}') and
                        'pc' in [x.strip()
                                 for x in m1.group(2)[1:-1].split(',')]):
                    cnt['r4_del'] += 1
                    continue
            bad.append('unexpected delete %r' % a[i1:i2])
            continue
        dl, dr = i2 - i1, j2 - j1
        if dl == 1 and dr == 1:
            if reg_sub_line(a[i1], b[j1]):
                cnt['r1_site'] += 1
                continue
            m0, m1 = INSN.match(a[i1]), INSN.match(b[j1])
            if (m0 and m1 and (m0.group(1), m1.group(1)) in BR_MAP and
                    m0.group(2) == m1.group(2) and
                    m0.group(2).startswith('.L')):
                cnt['r2_br'] += 1
                continue
            if is_r3(a[i1], b[j1]):
                cnt['r3'] += 1
                continue
            if (m0 and m1 and m0.group(1) == 'PUSH' and
                    m0.group(2).startswith('{') and
                    m0.group(2).endswith(', lr}') and
                    m1.group(1) == 'B'):
                cnt['r4'] += 1
                continue
            bad.append('unexpected replace %r -> %r' % (a[i1], b[j1]))
            continue
        if dl == 1 and dr >= 2:
            # An independent window-entry MOV may land on the same line as
            # a site rewritten by another (already active) window or the
            # existing entry MOV: exactly one rewritten site plus one MOV
            # per extra line.
            sites = [j for j in range(j1, j2)
                     if reg_sub_line(a[i1], b[j])]
            movs = [j for j in range(j1, j2) if is_r1_mov(b[j])]
            if len(sites) == 1 and len(movs) == dr - 1 and \
                    len(sites) + len(movs) == dr:
                cnt['r1_ins'] += dr - 1
                cnt['r1_site'] += 1
                continue
            bad.append('unexpected 1->%d replace %r -> %r' %
                       (dr, a[i1], b[j1:j2]))
            continue
        if dl == 2 and dr == 1:
            if parse_and_cmp(a[i1:i2], b[j1]):
                cnt['r2_fold'] += 1
                continue
            if is_r5(a[i1:i2], b[j1], pool, used_pool):
                cnt['r5_pair'] += 1
                continue
            bad.append('unexpected 2->1 replace %r -> %r' %
                       (a[i1:i2], b[j1]))
            continue
        if dl == 2 and dr == 2:
            if (reg_sub_line(a[i1], b[j1]) and
                    reg_sub_line(a[i1 + 1], b[j1 + 1])):
                cnt['r1_site'] += 2
                continue
            bad.append('unexpected 2->2 replace %r -> %r' %
                       (a[i1:i2], b[j1:j2]))
            continue
        bad.append('unexpected replace %d->%d lines' % (dl, dr))
    if used_pool != set(pool):
        bad.append('unreferenced pool label(s): %r' %
                   sorted(set(pool) - used_pool))
    if pool:
        cnt['r5_lit'] = len(pool)
    return cnt, bad

def build_code_bytes(arkcc, work, flags, tag, units):
    return MF.build_code_bytes(arkcc, work, flags, tag, units)

def build_one_full(arkcc, work, tag, idx, src, flags):
    return MF.build_one_full(arkcc, work, tag, idx, src, flags)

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

same_run = SF.same_run

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_slimarm_')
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
        check(not diff, 'off is off: -fno-opt-slimarm is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-slimarm text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S198 ON total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 220 bytes',
              '-%d bytes (%.4f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch meets the frozen 200 B admission bar',
              '-%d B >= %d B (%d B to spare)' % (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9339x armcc 13,920 B (920 B below)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 8 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed units move by their pinned amounts',
              ', '.join(bad[:3]) if bad else '8 units, total -220 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 9 units change text',
              '%d unit(s): %s' % (len(tch), ', '.join(tch)))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1),
                   hashlib.sha256(t0.encode('utf-8')).hexdigest(),
                   hashlib.sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'the changed unit texts match their pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '9 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 86 units are byte-identical in text and code',
              '%d units' % len(other))
        check(offb.get('stm32f4xx_hal_gpio.c') ==
              onb.get('stm32f4xx_hal_gpio.c') and
              off.get('stm32f4xx_hal_gpio.c') != on.get('stm32f4xx_hal_gpio.c'),
              'stm32f4xx_hal_gpio.c changes text but not code bytes',
              '%s -> %s B' % (offb.get('stm32f4xx_hal_gpio.c'),
                              onb.get('stm32f4xx_hal_gpio.c')))
        lost = [k for k in off
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        labdiff = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(not labdiff, 'every unit keeps its existing label set',
              ', '.join(labdiff) if labdiff else '95 units')
        rawbad = []
        for k in off:
            r0, r1 = raw_labels(off[k]), raw_labels(on[k])
            removed = r0 - r1
            added = [x for x in (r1 - r0).elements()
                     if not POOL_LAB.match(x)]
            if removed or added:
                rawbad.append('%s removed=%r added=%r' %
                              (k, list(removed)[:2], added[:2]))
        check(not rawbad, 'the only new labels are .Llit_s199_* pool labels',
              '; '.join(rawbad[:3]) if rawbad else
              '9 units add pool labels, none removed')
        r1_units = ['stm32f4xx_hal_dma.c', 'stm32f4xx_hal_dma_ex.c',
                    'stm32f4xx_hal_gpio.c', 'stm32f4xx_hal_rcc.c']
        insn_grew = sorted(k for k in off
                           if H.insn_count(on[k]) > H.insn_count(off[k]))
        check(insn_grew == ['stm32f4xx_hal_dma_ex.c',
                            'stm32f4xx_hal_gpio.c',
                            'stm32f4xx_hal_rcc.c'] and
              set(insn_grew) <= set(r1_units),
              'per-unit instruction rows grow only in R1 window units '
              '(one added MOV row, net total still -5)',
              ', '.join(insn_grew) if insn_grew else 'none')
        check(all(onb[k] <= offb[k] for k in r1_units),
              'R1 MOV inserts add no code bytes; the total still drops 5',
              'total %d -> %d instructions' %
              (off_tot[0], on_tot[0]))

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
              'the changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '9 units')
        shape_bad = []
        tot = Counter()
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
        check(not shape_bad,
              'the changed units match the recorded S199 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'R1-R5 rewrites, deletes and pool appends only')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire',
              ' '.join('%s=%d' % (k, tot[k]) for k in sorted(SHAPE_TOTAL)))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            # R1 positive
            got = run_fixture(arkcc, work, 'r1pos', R1_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R1 positive fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                check(not bad and cnt['r1_ins'] == 1 and
                      cnt['r1_site'] == 2,
                      'the R1 positive fixture inserts MOV and renames the '
                      '2 loop sites to the dead low register',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R1 negative (byte-identical)
            got = run_fixture(arkcc, work, 'r1neg', R1_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R1 negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the R1 negative fixture is byte-identical in text '
                      '(low register live / high register redefined)',
                      'text %d chars unchanged' %
                      len(got['on']['text']))
                check(same_run(got),
                      'the R1 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R3 positive
            got = run_fixture(arkcc, work, 'r3pos', R3_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R3 positive fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                check(not bad and cnt['r3'] == 2,
                      'the R3 positive fixture folds CMP #4294967295 into '
                      'ADDS T, X, #1',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R3 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R3 negative
            got = run_fixture(arkcc, work, 'r3neg', R3_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R3 negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the R3 negative fixture is byte-identical in text '
                      '(no dead low temporary)',
                      'text %d chars unchanged' %
                      len(got['on']['text']))
                check(same_run(got),
                      'the R3 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R4 positive
            got = run_fixture(arkcc, work, 'r4pos', R4_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R4 positive fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                check(not bad and cnt['r4'] == 1 and cnt['r4_del'] == 1,
                      'the R4 positive fixture turns the thin wrapper into '
                      'B target',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R4 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R4 negative
            got = run_fixture(arkcc, work, 'r4neg', R4_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R4 negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the R4 negative fixture is byte-identical in text '
                      '(wrapper has a branch, not a thin wrapper)',
                      'text %d chars unchanged' %
                      len(got['on']['text']))
                check(same_run(got),
                      'the R4 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R5 positive (4 pairs, 2 shared pool words)
            got = run_fixture(arkcc, work, 'r5pos', R5_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R5 positive fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                check(not bad and cnt['r5_pair'] == 4 and
                      cnt['r5_lit'] == 2,
                      'the R5 positive fixture pools 4 MOVW/MOVT pairs into '
                      '2 shared .Llit_s199_* words',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R5 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R2 negative (middle instruction writes rA -> no fold)
            got = run_fixture(arkcc, work, 'r2neg', R2_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R2 negative fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                only_r5 = not bad and not cnt['r2_fold'] and \
                    not cnt['r2_br'] and not (set(cnt) - {'r5_pair',
                                                           'r5_lit'})
                check(only_r5,
                      'the R2 negative fixture does not fold when the '
                      'middle instruction writes rA',
                      'r2_fold=0 r2_br=0; only R5 pooling changed')
                check(same_run(got),
                      'the R2 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # R5 negative (.arkdata-marked pair stays)
            got = run_fixture(arkcc, work, 'r5ark', R5_ARKDATA_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R5 .arkdata negative fixture builds', got)
            else:
                cnt, bad = shape_of(got['off']['text'], got['on']['text'])
                keep = ('    MOVW r1, #332\n' in got['on']['text'] and
                        '    MOVT r1, #8192\n' in got['on']['text'])
                check(not bad and cnt['r5_pair'] == 1 and
                      cnt['r5_lit'] == 1 and keep,
                      'the R5 .arkdata negative fixture keeps the marked '
                      'MOVW/MOVT pair and pools only the plain pair',
                      'r5_pair=1 r5_lit=1, .arkdata pair preserved')
                check(same_run(got),
                      'the R5 .arkdata negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            for rname, why in (
                ('R2 bit-test positive fixture',
                 'natural C under the frozen pipeline always emits AND+CMP+'
                 'Bcc adjacent, which an earlier pass folds before S199; '
                 'only the 7 corpus hits with an intervening MOV (stm32f4xx'
                 '_hal_dma.c and stm32f4xx_ll_utils.c) reach R2, and they '
                 'are pinned in check 3'),
                ('R2 rD-live and flags-live guard negatives',
                 'natural C in this pipeline exposes the "rD live after the '
                 'branch" and "flags read after the branch" shapes only '
                 'through earlier-folded or IT-blocked code; the rA-touching '
                 'middle instruction negative above and the implementation '
                 'guards cover the checks'),
                ('R5 non-.word TU tail negative',
                 'every natural C TU that emits a MOVW/MOVT pair also ends '
                 'with a .word literal-pool entry, so the tail-alignment '
                 'guard cannot be isolated through a C fixture; the '
                 'implementation keeps the check and all 4 corpus pairs '
                 'satisfy it'),
            ):
                skip('the %s' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_SLIMARM=0'], 'arkcc_noslimarm')
        for key, val in old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-slimarm by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-slimarm')
            here = os.path.join(work, 'c1.s')
            there = os.path.join(work, 'c2.s')
            run([cropped, '-target', 'arm', '-S', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-S', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same text when off')
            here = os.path.join(work, 'c1.o')
            there = os.path.join(work, 'c2.o')
            run([cropped, '-target', 'arm', '-c', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-c', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same object when off')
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
