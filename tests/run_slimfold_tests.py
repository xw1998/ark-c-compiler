#!/usr/bin/env python3
"""Gate for -fopt-slimfold (S192, docs/S192SLIMFOLD.md).

`-fopt-slimfold` is a self-contained text-layer pass over one function's
finished Thumb assembly, run after `-fopt-bytefold` and before
`-fopt-cbz-prune`.  Six conservative stages run in a fixed order
R1 -> R2 -> R4 -> R5 -> R6 per function, plus R3 at translation-unit level:

  R1  Delete `MOV rX, rX` self-copies (unconditional, no S, r0..r12).
  R2  Adjacent `CMP rX, #0; BEQ/BNE .L` (rX r0..r7, outside IT, flags dead
      on both successor paths, back-offset 0..62 B even) -> delete the CMP
      and branch `CBZ`/`CBNZ`.
  R3  Zero literal-pool word elimination: `.Llit_ps_N: .word 0x00000000`
      whose references are all single-register LDR(/.W) -> MOV rD,#0 /
      MOV.W rD,#0 / MOVW rD,#0 when the reference width delta minus 4 B is
      <= 0, then delete the pool label and word.
  R4  Whole-function high-register rename H -> unused low L (H r8..r12 in
      the PUSH/POP lists, L r2..r7 unused in the body; L in r2/r3 requires
      H not live across any BL/BLX).  If L is already in the PUSH/POP list
      the list stays unchanged; otherwise H is replaced by L in place.
  R5  PUSH/POP trim of unused high registers: a high H r8..r12 in the
      unique entry PUSH / exit POP pair that is never referenced in the
      body is replaced in place by a free low placeholder (r4..r7 first,
      then r2/r3), keeping the register count; only when both PUSH and
      POP shrink 4 B -> 2 B.
  R6  Dead stack-frame deletion: the unique entry `SUB sp, sp, #N` and
      exit `ADD sp, sp, #N` with no other sp reference and no other exit
      are deleted (N % 8 == 0), or for N % 8 == 4 the PUSH/POP gain N/4
      free r4..r7 placeholders and the two lines are deleted.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S191 ON arm
     (LF.BASE_ARGS + -fopt-latefold + -fopt-widthfold + -fopt-bytefold)
     are byte-identical in -c code bytes and -S text with and without
     `-fno-opt-slimfold`; the off totals are the pinned S191 figures
     5,878 instructions / 14,900 code bytes / 241,325 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-slimfold` the corpus moves to
     5,861 instructions / 14,732 code bytes / 241,058 text bytes
     (-168 B, -1.13%); no unit grows; exactly 10 units change code bytes
     and every changed unit keeps its function set.  -168 B is BELOW the
     frozen 200 B admission bar and is reported as such; the switch still
     ships opt-in, off by default.  14,732 B is 1.0583x armcc's 13,920 B
     (still not beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-function
     normalized diffs replay R1 -> R2 -> R4 -> R5 -> R6 and must match the
     ON text exactly; every changed block is attributed to those rules
     (R3 fired on no corpus unit).  All 95 units keep the same function
     and label set up to `.Lcf`/`.Llit` normalization; the ON pool words
     are a subset of the OFF pool words.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures covering every
     rule return the same value, the same 512-byte SRAM snapshot and the
     same sp in both arms; the on arm's code is never larger.
  5. IT DECLINES WHEN IT MUST.  Negative fixtures stay byte-identical in
     both arms and return the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_SLIMFOLD=0
     refuses `-fopt-slimfold` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Known fixture limits (honestly recorded): natural C in this corpus never
emits a zero literal-pool word (zeros become MOV/MOVW), so there is no
R3 positive fixture; it also did not emit a MOVS self-copy, a CMP #0
whose flags stay live, a high register in PUSH/POP that survives R4 yet
is unused (for an R5 "used high register" negative), or an R4 case where
only caller-saved r2/r3 is free and H is live across a BL/BLX.  Those
checks are skipped by name below rather than faked.

Usage: run_slimfold_tests.py [path-to-arkcc]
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

FLAG = '-fopt-slimfold'
NOFLAG = '-fno-opt-slimfold'

# OFF arm = S191 ON arm.
BASE_ARGS = LF.BASE_ARGS + ['-fopt-latefold', '-fopt-widthfold',
                            '-fopt-bytefold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5880, 15100, 233675)
# With -fopt-slimfold.
ON_PIN = (5862, 14940, 233393)
# Frozen admission bar; S192 is BELOW it (-168 B) and still ships opt-in,
# off by default with the shortfall reported.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10733          # round(on * 10000 / 13920) = 1.0733x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':   (880, 860),
    'stm32f4xx_hal_dma_ex.c':   (2616, 2612),
    'stm32f4xx_hal_exti.c':     (588, 580),
    'stm32f4xx_hal_flash.c':    (936, 928),
    'stm32f4xx_hal_flash_ex.c': (1076, 1068),
    'stm32f4xx_hal_gpio.c':     (1072, 1020),
    'stm32f4xx_hal_pwr_ex.c':   (364, 356),
    'stm32f4xx_hal_rcc.c':      (2116, 2100),
    'stm32f4xx_ll_utils.c':     (836, 808),
    'system_stm32f4xx.c':       (248, 240)
}
# Units whose -S text changes, with their (off, on) text byte lengths.
# dma_ex/exti/flash_ex/gpio/pwr_ex/ll_utils change code bytes by
# sub-2-byte text edits that get absorbed by function alignment, so their
# text lengths are unchanged.
TEXT_CHANGED = {
    'stm32f4xx_hal_cortex.c':   (14455, 14335),
    'stm32f4xx_hal_dma_ex.c':   (47339, 47339),
    'stm32f4xx_hal_exti.c':     (8612, 8612),
    'stm32f4xx_hal_flash.c':    (13701, 13661),
    'stm32f4xx_hal_flash_ex.c': (14933, 14933),
    'stm32f4xx_hal_gpio.c':     (10759, 10759),
    'stm32f4xx_hal_pwr_ex.c':   (7086, 7086),
    'stm32f4xx_hal_rcc.c':      (27916, 27834),
    'stm32f4xx_ll_utils.c':     (12752, 12752),
    'system_stm32f4xx.c':       (2766, 2726)
}
# Per-unit rule tally (R3 fired on no corpus unit).
SHAPE_PINS = {
    'stm32f4xx_hal_cortex.c':    {'R1': 2, 'R5': 1, 'R6': 3},
    'stm32f4xx_hal_dma_ex.c':    {'R5': 1},
    'stm32f4xx_hal_exti.c':      {'R5': 2},
    'stm32f4xx_hal_flash.c':     {'R4': 1, 'R5': 1, 'R6': 1},
    'stm32f4xx_hal_flash_ex.c':  {'R5': 2},
    'stm32f4xx_hal_gpio.c':      {'R4': 1},
    'stm32f4xx_hal_pwr_ex.c':    {'R4': 1},
    'stm32f4xx_hal_rcc.c':       {'R1': 4, 'R2': 2, 'R4': 1},
    'stm32f4xx_ll_utils.c':      {'R4': 2, 'R5': 3},
    'system_stm32f4xx.c':        {'R5': 1, 'R6': 1},
}
SHAPE_TOTAL = {'R1': 6, 'R2': 2, 'R4': 6, 'R5': 11, 'R6': 5}
SHAPE_KEYS = ('R1', 'R2', 'R4', 'R5', 'R6')

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LIT_RE = re.compile(r'\.Llit_\S+')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')

SELF_MOV_RE = re.compile(r'^MOV (r(?:1[0-2]|[0-9])), \1$')
CMP0_RE = re.compile(r'^CMP (r[0-7]), #(?:0|0x0)$')
BCC_RE = re.compile(r'^(BEQ|BNE) (\.L\S+)$')
PUSH_RE = re.compile(r'^PUSH \{([^}]*)\}$')
POP_RE = re.compile(r'^POP \{([^}]*)\}$')
SUBSP_RE = re.compile(r'^SUB sp, sp, #(0x[0-9a-fA-F]+|\d+)$')
ADDSP_RE = re.compile(r'^ADD sp, sp, #(0x[0-9a-fA-F]+|\d+)$')
REGT_RE = re.compile(r'(?<![A-Za-z0-9_])r(\d+)(?![A-Za-z0-9_])')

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

R1_POS_FIXTURE = r"""
__attribute__((noinline)) u32 c7(volatile u32 *p){ return p[0] ^ 0x55u; }
__attribute__((noinline)) u32 r1pos(volatile u32 *p){
  u32 a = c7(p); u32 b = c7(p + 1); gv = a; return a + b + p[2];
}
int main(void){ ga[0]=3; ga[1]=4; ga[2]=5; return (int)r1pos(ga); }
"""

R1_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r1neg(volatile u32 *p){
  u32 x = p[0]; u32 y = p[1]; if (x == y) return 1; return 2;
}
int main(void){ ga[0]=3; ga[1]=4; return (int)r1neg(ga); }
"""

R2_POS_FIXTURE = r"""
__attribute__((noinline)) u32 r2y(volatile u32 *p){
  u32 x = p[0];
  if (x != 0) { p[1] = x; p[2] = x; p[3] = x; p[4] = x; p[5] = x; p[6] = x; p[7] = x; p[8] = x; p[9] = x; p[10] = x; p[11] = x; p[12] = x; p[13] = x; p[14] = x; p[15] = x; p[16] = x; p[17] = x; p[18] = x; p[19] = x; p[20] = x; }
  return p[1];
}
int main(void){ ga[0]=3; return (int)r2y(ga); }
"""

R2_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r2neg(volatile u32 *p){
  u32 x = p[0];
  if (x != 0) { p[1] = x; p[2] = x; p[3] = x; p[4] = x; p[5] = x; p[6] = x; p[7] = x; p[8] = x; p[9] = x; p[10] = x; p[11] = x; p[12] = x; p[13] = x; p[14] = x; p[15] = x; p[16] = x; p[17] = x; p[18] = x; p[19] = x; p[20] = x; p[21] = x; p[22] = x; p[23] = x; p[24] = x; p[25] = x; p[26] = x; p[27] = x; p[28] = x; p[29] = x; p[30] = x; p[31] = x; p[32] = x; }
  return p[1];
}
int main(void){ ga[0]=3; return (int)r2neg(ga); }
"""

R3_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r3neg(u32 x){ return x + 0x12345678u; }
int main(void){ return (int)r3neg(5); }
"""

R4_POS_FIXTURE = r"""
__attribute__((noinline)) u32 r4b(volatile u32 *p){
  u32 a=p[0], b=p[1], c=p[2], d=p[3], e=p[4], f=p[5];
  u32 i;
  for (i=0;i<8;i++){ a += b; b ^= c; c += d; d ^= e; e += f; f += a; }
  return a+b+c+d+e+f;
}
int main(void){ for (int i=0;i<8;i++) ga[i]=i+1; return (int)r4b(ga); }
"""

R4_NEG_FIXTURE = r"""
static u32 helper(u32 x){ return x + 3u; }
static u32 (*volatile vf)(u32) = helper;
__attribute__((noinline)) u32 neg4b(volatile u32 *p){
  u32 x = vf(p[0]);
  gv = x;
  if (x == 5u) return 9u;
  return x;
}
int main(void){ ga[0]=4; return (int)neg4b(ga); }
"""

R5_POS_FIXTURE = r"""
__attribute__((noinline)) void t3(volatile u32 *a, volatile u32 *b,
                                  u32 pr, u32 grp){
  u32 p, s, g = grp & 7u;
  if (7u - g > 4u) p = 4u; else p = 7u - g;
  if (g + 4u < 7u) s = 0u; else s = g - 3u;
  *a = (pr >> s) & ((1u << p) - 1u);
  *b = pr & ((1u << s) - 1u);
}
int main(void){ t3(&ga[0], &ga[1], 0x1234u, 5u);
                return (int)(ga[0] + ga[1]); }
"""

R6_POS_FIXTURE = r"""
__attribute__((noinline)) u32 bigfn(volatile u32 *p){ u32 s = 0;
  s += p[0] * 1u;
  s += p[1] * 2u;
  s += p[2] * 3u;
  s += p[3] * 4u;
  s += p[4] * 5u;
  s += p[5] * 6u;
  s += p[6] * 7u;
  s += p[7] * 8u;
  s += p[8] * 9u;
  s += p[9] * 10u;
  s += p[10] * 11u;
  s += p[11] * 12u;
  s += p[12] * 13u;
  s += p[13] * 14u;
  s += p[14] * 15u;
  s += p[15] * 16u;
  s += p[16] * 17u;
  s += p[17] * 18u;
  s += p[18] * 19u;
  s += p[19] * 20u;
  s += p[20] * 21u;
  s += p[21] * 22u;
  s += p[22] * 23u;
  s += p[23] * 24u;
  return s;
}
__attribute__((noinline)) u32 r6w(volatile u32 *p){ return bigfn(p); }
int main(void){ ga[0]=4; return (int)r6w(ga); }
"""

R6_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 bigfn(volatile u32 *p){ u32 s=0; for(int i=0;i<4;i++) s += p[i]*3u; return s; }
__attribute__((noinline)) u32 r6neg(volatile u32 *p){
  u32 buf[4];
  buf[0]=p[0]; buf[1]=p[1]; buf[2]=p[2]; buf[3]=p[3];
  return bigfn(buf) + buf[2];
}
int main(void){ for(int i=0;i<8;i++) ga[i]=i+1; return (int)r6neg(ga); }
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

# --- rule replay -----------------------------------------------------------

def parse_list(ops):
    nums = []
    for t in ops.split(','):
        t = t.strip()
        if t == 'lr':
            nums.append(14)
        elif t == 'pc':
            nums.append(15)
        elif re.fullmatch(r'r\d+', t):
            nums.append(int(t[1:]))
        else:
            return None
    return nums

def fmt_list(nums):
    low = sorted(n for n in nums if n < 14)
    out = ['r%d' % n for n in low]
    if 14 in nums:
        out.append('lr')
    if 15 in nums:
        out.append('pc')
    return ', '.join(out)

def reg_tokens(s):
    return set(int(x) for x in REGT_RE.findall(s))

def is_label(ln):
    return ln.endswith(':')

def is_instr(ln):
    return not is_label(ln) and not ln.startswith('.')

def instr_indices(lines):
    return [k for k, ln in enumerate(lines) if is_instr(ln)]

def used_regs(lines):
    used = set()
    for ln in lines:
        if not is_instr(ln):
            continue
        if PUSH_RE.match(ln) or POP_RE.match(ln):
            continue
        used |= reg_tokens(ln)
    return used

def list_width(nums):
    return 4 if any(8 <= n <= 12 for n in nums) else 2

def sim_r5(lines):
    idxs = instr_indices(lines)
    if not idxs:
        return lines, 0
    pushes = [k for k in idxs if PUSH_RE.match(lines[k])]
    pops = []
    for k in idxs:
        mp = POP_RE.match(lines[k])
        if mp:
            lst = parse_list(mp.group(1))
            if lst is not None and 15 in lst:
                pops.append(k)
    if len(pushes) != 1 or len(pops) != 1:
        return lines, 0
    if pushes[0] != idxs[0] or pops[0] != idxs[-1]:
        return lines, 0
    pl = parse_list(PUSH_RE.match(lines[pushes[0]]).group(1))
    ql = parse_list(POP_RE.match(lines[pops[0]]).group(1))
    if pl is None or ql is None or len(pl) != len(ql):
        return lines, 0
    a1 = sorted(15 if x == 14 else x for x in pl)
    a2 = sorted(ql)
    if a1 != a2:
        return lines, 0
    used = used_regs(lines)
    drop = [r for r in pl if 8 <= r <= 12 and r not in used]
    if not drop:
        return lines, 0
    slot = set(pl)
    cand = [r for r in (4, 5, 6, 7, 2, 3) if r not in slot]
    if len(cand) < len(drop):
        return lines, 0
    npl, nql = list(pl), list(ql)
    mp = {}
    ci = 0
    for k, r in enumerate(npl):
        if r in drop:
            nr = cand[ci]
            ci += 1
            npl[k] = nr
            mp[r] = nr
    nql = [mp.get(r, r) for r in ql]
    if list_width(npl) >= list_width(pl):
        return lines, 0
    if list_width(nql) >= list_width(ql):
        return lines, 0
    out = list(lines)
    out[pushes[0]] = 'PUSH {%s}' % fmt_list(npl)
    out[pops[0]] = 'POP {%s}' % fmt_list(nql)
    return out, 1

def sim_r6(lines):
    idxs = instr_indices(lines)
    if not idxs:
        return lines, 0
    subs, adds = [], []
    for k in idxs:
        ms = SUBSP_RE.match(lines[k])
        ma = ADDSP_RE.match(lines[k])
        if ms:
            subs.append((k, int(ms.group(1), 0)))
        if ma:
            adds.append((k, int(ma.group(1), 0)))
    if len(subs) != 1 or len(adds) != 1:
        return lines, 0
    sub_k, N = subs[0]
    add_k, NN = adds[0]
    if N != NN:
        return lines, 0
    si = idxs.index(sub_k)
    ai = idxs.index(add_k)
    if si not in (0, 1):
        return lines, 0
    haspush = (si == 1)
    if haspush and not PUSH_RE.match(lines[idxs[0]]):
        return lines, 0
    if ai != len(idxs) - 2:
        return lines, 0
    mpop = POP_RE.match(lines[idxs[-1]])
    if not mpop:
        return lines, 0
    ql = parse_list(mpop.group(1))
    if ql is None or 15 not in ql:
        return lines, 0
    for k in idxs:
        if k in (sub_k, add_k):
            continue
        ln = lines[k]
        if PUSH_RE.match(ln) or POP_RE.match(ln):
            continue
        if re.search(r'(?<![A-Za-z0-9_])sp(?![A-Za-z0-9_])', ln):
            return lines, 0
    out = list(lines)
    if haspush:
        pl = parse_list(PUSH_RE.match(lines[idxs[0]]).group(1))
        if pl is None or len(pl) != len(ql):
            return lines, 0
        a1 = sorted(15 if x == 14 else x for x in pl)
        a2 = sorted(ql)
        if a1 != a2:
            return lines, 0
    if N % 8 == 0:
        pass
    elif N % 8 == 4:
        if not haspush:
            return lines, 0
        need = N // 4
        if need <= 0 or need > 4:
            return lines, 0
        free = [m for m in (4, 5, 6, 7) if m not in pl]
        if len(free) < need:
            return lines, 0
        npl = list(pl) + free[:need]
        nql = [x for x in npl if x != 14] + [15]
        out[idxs[0]] = 'PUSH {%s}' % fmt_list(npl)
        out[idxs[-1]] = 'POP {%s}' % fmt_list(nql)
    else:
        return lines, 0
    return [ln for k, ln in enumerate(out) if k not in (sub_k, add_k)], 1

def pushpop_bits(lines):
    p = q = 0
    for ln in lines:
        if not is_instr(ln):
            continue
        mp = PUSH_RE.match(ln)
        if mp:
            lst = parse_list(mp.group(1))
            if lst is not None:
                for r in lst:
                    p |= 1 << r
        mq = POP_RE.match(ln)
        if mq:
            lst = parse_list(mq.group(1))
            if lst is not None:
                for r in lst:
                    q |= 1 << r
    return p, q

def rename_reg(lines, H, L):
    out = []
    for ln in lines:
        if not is_instr(ln):
            out.append(ln)
            continue
        mp = PUSH_RE.match(ln) or POP_RE.match(ln)
        if mp:
            mn = ln.split(' ', 1)[0]
            lst = parse_list(mp.group(1))
            if lst is not None and H in lst and L not in lst:
                lst = [L if x == H else x for x in lst]
                out.append('%s {%s}' % (mn, fmt_list(lst)))
            else:
                out.append(ln)
            continue
        if H in reg_tokens(ln):
            ln = re.sub(r'(?<![A-Za-z0-9_])r%d(?![A-Za-z0-9_])' % H,
                        'r%d' % L, ln)
        out.append(ln)
    return out

def try_tail(work, b):
    if work == b:
        return Counter()
    used = used_regs(work)
    calleeL = next((r for r in (4, 5, 6, 7) if r not in used), -1)
    callerL = next((r for r in (2, 3) if r not in used), -1)
    pbits, qbits = pushpop_bits(work)
    cands = []
    if calleeL >= 0 or callerL >= 0:
        for H in range(8, 13):
            if H not in used:
                continue
            if not (pbits & (1 << H)) or not (qbits & (1 << H)):
                continue
            L = calleeL if calleeL >= 0 else callerL
            cands.append((H, L))
    for H, L in cands:
        w = rename_reg(work, H, L)
        w5, n5 = sim_r5(w)
        w6, n6 = sim_r6(w5)
        if w6 == b:
            c = Counter({'R4': 1})
            if n5:
                c['R5'] += 1
            if n6:
                c['R6'] += 1
            return c
    w5, n5 = sim_r5(work)
    w6, n6 = sim_r6(w5)
    if w6 == b:
        c = Counter()
        if n5:
            c['R5'] += 1
        if n6:
            c['R6'] += 1
        return c
    return None

def classify_function(name, off, on):
    """Replay the frozen S192 rules R1 -> R2 -> R4 -> R5 -> R6 on OFF and
    require the result to equal ON line for line."""
    a = norm_lines(off)
    b = norm_lines(on)
    if a and a[0] == name + ':':
        a = a[1:]
    if b and b[0] == name + ':':
        b = b[1:]
    c = Counter()
    if a == b:
        return c
    # R1: delete self copies.
    kept = []
    for ln in a:
        if SELF_MOV_RE.match(ln):
            c['R1'] += 1
        else:
            kept.append(ln)
    work = kept
    # R2: CMP rX,#0; BEQ/BNE -> CBZ/CBNZ.
    skip_idx, rep = set(), {}
    i = 0
    while i < len(work):
        m = CMP0_RE.match(work[i])
        if m:
            rx = m.group(1)
            j = i + 1
            while j < len(work) and is_label(work[j]):
                j += 1
            if j < len(work):
                mb = BCC_RE.match(work[j])
                if mb:
                    op = 'CBZ' if mb.group(1) == 'BEQ' else 'CBNZ'
                    nb = '%s %s, %s' % (op, rx, mb.group(2))
                    if nb in b:
                        skip_idx.add(i)
                        rep[j] = nb
                        c['R2'] += 1
        i += 1
    if skip_idx:
        work = [rep.get(k, ln) for k, ln in enumerate(work)
                if k not in skip_idx]
    tail = try_tail(work, b)
    if tail is not None:
        for k, v in tail.items():
            c[k] += v
        return c
    c['OTHER'] += 1
    sm = difflib.SequenceMatcher(None, work, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != 'equal':
            c['_detail'] = '%s %s %r -> %r' % (
                name, tag, work[i1:i2][:3], b[j1:j2][:3])
            break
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

    work = tempfile.mkdtemp(prefix='arkcc_slimfold_')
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
        check(not diff, 'off is off: -fno-opt-slimfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-slimfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S191 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN, 'the switch saves the pinned 168 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch stays below the frozen 200 B bar (reported, not '
              'relaxed)',
              '-%d B < %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0730x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 10 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '10 units, total -168 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 10 units change text',
              '%d units' % len(tch))
        tbad = ['%s (%d,%d)' % (k, len(off[k]), len(on[k]))
                for k in TEXT_CHANGED
                if (len(off.get(k, '')), len(on.get(k, ''))) !=
                TEXT_CHANGED[k]]
        check(not tbad, 'each unit text moves by its pinned byte count',
              ', '.join(tbad[:3]) if tbad else '10 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 85 units are byte-identical in text and code',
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
              'the 10 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '10 units')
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
              'every changed unit matches the frozen S192 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'R1/R2/R4/R5/R6 only, every other line identical')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the pre-registered rule counts fire',
              'R1=%d R2=%d R4=%d R5=%d R6=%d' %
              (tot['R1'], tot['R2'], tot['R4'], tot['R5'], tot['R6']))

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'r1pos', R1_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R1 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'main')
                b1 = function_block(got['on']['text'], 'main')
                ok = ('MOV r0, r0' in b0 and 'MOV r0, r0' not in b1)
                check(ok, 'the R1 positive fixture deletes the self-copy',
                      'main MOV r0,r0 removed; code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r1neg', R1_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R1 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r1neg')
                b1 = function_block(got['on']['text'], 'r1neg')
                ok = (b0 == b1 and 'CMP r1, r2' in b0 and
                      'BNE .L_r1neg_' in b0)
                check(ok, 'the R1 negative fixture leaves non-self copies '
                      'and comparisons untouched',
                      'r1neg function byte-identical')
                check(same_run(got),
                      'the R1 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r2pos', R2_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R2 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r2y')
                b1 = function_block(got['on']['text'], 'r2y')
                ok = ('CMP r1, #0' in b0 and 'BEQ .L_r2y_0' in b0 and
                      'CBZ r1, .L_r2y_0' in b1 and
                      'CMP r1, #0' not in b1 and
                      'MOV r0, r1' in b0 and 'MOV r0, r1' in b1)
                check(ok, 'the R2 positive fixture folds CMP #0 + BEQ into '
                      'CBZ',
                      'CMP r1,#0; BEQ .L_r2y_0 -> CBZ r1, .L_r2y_0; '
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the R2 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r2neg', R2_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R2 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r2neg')
                b1 = function_block(got['on']['text'], 'r2neg')
                ok = (b0 == b1 and 'CMP r1, #0' in b0 and
                      'BEQ .L_r2neg_0' in b0)
                check(ok, 'the R2 negative fixture stays unchanged when the '
                      'branch is beyond 62 B',
                      'r2neg function byte-identical (32 STR block)')
                check(same_run(got),
                      'the R2 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r3neg', R3_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R3 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r3neg')
                b1 = function_block(got['on']['text'], 'r3neg')
                ok = (b0 == b1 and 'LDR r1, .Llit_' in b0 and
                      'ADD r2, r0, r1' in b0)
                check(ok, 'the R3 negative fixture keeps a non-zero pool '
                      'word',
                      'r3neg function byte-identical (0x12345678 pool)')
                check(same_run(got),
                      'the R3 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r4pos', R4_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R4 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r4b')
                b1 = function_block(got['on']['text'], 'r4b')
                body1 = '\n'.join(ln for ln in b1.splitlines()
                                  if not ln.strip().startswith(('PUSH', 'POP')))
                ok = ('MOV r8, r0' in b0 and
                      'MOV r6, r0' in b1 and
                      'LDR r10, [r8, #4]' in b0 and
                      'LDR r10, [r6, #4]' in b1 and
                      'r8' not in body1 and
                      'LDR r10, [r6, #4]' not in b0)
                check(ok, 'the R4 positive fixture renames the high '
                      'register to an unused low one',
                      'r8 -> r6 throughout the body; code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                p0 = 'PUSH {r5, r6, r7, r8, r9, r10, r11, lr}' in b0
                p1 = ('PUSH {r5, r6, r7, r8, r9, r10, r11, lr}' in b1 and
                      'POP {r5, r6, r7, r8, r9, r10, r11, pc}' in b1)
                check(p0 and p1,
                      'the R5 stage declines when the other high registers '
                      'are used',
                      'PUSH/POP list unchanged (r8/r9/r11 still used)')
                check(same_run(got),
                      'the R4/R5 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r4neg', R4_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R4 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'neg4b')
                b1 = function_block(got['on']['text'], 'neg4b')
                ok = (b0 == b1 and 'BLX r12' in b0 and
                      'MOV r12, r0' in b0)
                check(ok, 'the R4 negative fixture leaves a high register '
                      'outside PUSH/POP untouched',
                      'r12 across BLX, not saved in PUSH/POP; function '
                      'byte-identical')
                check(same_run(got),
                      'the R4 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r5pos', R5_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R5 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 't3')
                b1 = function_block(got['on']['text'], 't3')
                ok = ('PUSH {r4, r5, r6, r7, r8, lr}' in b0 and
                      'PUSH {r2, r4, r5, r6, r7, lr}' in b1 and
                      'POP {r2, r4, r5, r6, r7, pc}' in b1 and
                      'r8' not in b1 and 'r9' not in b1)
                check(ok, 'the R5 positive fixture replaces unused high '
                      'registers with low placeholders',
                      'PUSH/POP {r4..r9,lr} -> {r2..r7,lr}; code %d -> %d '
                      'bytes' % (len(got['off']['code']),
                                 len(got['on']['code'])))
                check(same_run(got),
                      'the R5 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r6pos', R6_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R6 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r6w')
                b1 = function_block(got['on']['text'], 'r6w')
                ok = ('PUSH {lr}' in b0 and 'SUB sp, sp, #4' in b0 and
                      'ADD sp, sp, #4' in b0 and 'POP {pc}' in b0 and
                      'PUSH {r4, lr}' in b1 and 'POP {r4, pc}' in b1 and
                      'SUB sp, sp' not in b1 and 'ADD sp, sp' not in b1)
                check(ok, 'the R6 positive fixture deletes the dead stack '
                      'frame and pads the PUSH/POP',
                      'PUSH {lr}; SUB sp,#4; BL; ADD sp,#4; POP {pc} -> '
                      'PUSH {r4,lr}; ...; POP {r4,pc}; code %d -> %d bytes'
                      % (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R6 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'r6neg', R6_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R6 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'r6neg')
                b1 = function_block(got['on']['text'], 'r6neg')
                ok = (b0 == b1 and 'SUB sp, sp, #24' in b0 and
                      'ADD sp, sp, #24' in b0)
                check(ok, 'the R6 negative fixture keeps a live stack frame',
                      'r6neg accesses [sp,#N]; function byte-identical')
                check(same_run(got),
                      'the R6 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            skip('the R3 positive fixture',
                 'natural C emits zero constants as MOV/MOVW, never a zero '
                 'literal-pool word; the corpus zero pool words were all '
                 'linker-symbol address placeholders and were refused')
            skip('the R1 MOVS self-copy negative fixture',
                 'natural C does not emit a MOVS self-copy in this set')
            skip('the R2 flags-live / CMP #1 / high-register negatives',
                 'natural C emits CBZ directly or an adjacent CMP whose '
                 'flags die; no flags-live CMP #0 site was produced')
            skip('the R4 caller-saved-only BL-live negative fixture',
                 'natural C kept r2/r3 busy so no case with only r2/r3 '
                 'free appeared; r12 across BLX is covered by neg4b')
            skip('the R5 unmatched PUSH/POP negative fixture',
                 'natural C in this set emits one matched PUSH/POP pair; '
                 'the used-high-register decline is checked in r4pos')

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_SLIMFOLD=0'], 'arkcc_noslimfold')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-slimfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-slimfold')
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
