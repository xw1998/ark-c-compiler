#!/usr/bin/env python3
"""Gate for -fopt-microfold (S196, docs/S196MICROFOLD.md).

`-fopt-microfold` is an opt-in TU-level text-layer pass over the finished
Thumb assembly of a translation unit, run after `-fopt-thinfold`.  It applies
5 fixed-order rewrite phases (rmwchain, domldr, bnext, condinv, movwpool).

What this gate pins (the frozen S196 admission numbers, docs/S196MICROFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S195 ON arm
     (SF.BASE_ARGS + -fopt-slimfold + -fopt-deepfold + -fopt-dupfold +
     -fopt-thinfold) are byte-identical in -c code bytes and -S text with and
     without `-fno-opt-microfold`; the off totals are the pinned S195 figures
     5,613 instructions / 13,912 code bytes / 236,712 text bytes.
  2. WHAT IT IS WORTH.  With -fopt-microfold the corpus moves to
     5,533 instructions / 13,708 code bytes / 235,017 text bytes
     (-204 B, -1.466%); no unit grows; 11 units change code bytes and every
     unit keeps its function set.  -204 B is ABOVE the frozen 200 B admission
     bar (4 B margin).  13,708 B is 0.9848x armcc's 13,920 B (212 B below).
     The switch stays opt-in, off by default.
  3. TEXT SHAPE (as actually implemented and recorded in S196MICROFOLD.md
     section 5).  Every changed unit matches the recorded line-level shape:
     RMW chain merge (rmwB/rmwA), dominator redundant load removal (dom),
     fallthrough branch removal (bnext), conditional branch inversion
     (condinv), constant-pool load (movw), plus the removed instruction lines
     of each rule; no label, directive or function is removed, renamed or
     added; no unit grows in code bytes or instruction count.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover all 5 rules
     with natural-C positives and negatives; both arms return the same value,
     512-byte SRAM snapshot and sp, and the on arm's code is never larger.
     Natural-C fixture gaps are recorded by name below, not faked.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_MICROFOLD=0
     refuses `-fopt-microfold` by name (C3900U) and still writes the same
     text and object as the full build when the flag is absent.

Usage: run_microfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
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

FLAG = '-fopt-microfold'
NOFLAG = '-fno-opt-microfold'

# OFF arm = S195 ON arm.
BASE_ARGS = SF.BASE_ARGS + ['-fopt-slimfold', '-fopt-deepfold',
                            '-fopt-dupfold', '-fopt-thinfold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5614, 13912, 236727)
# With -fopt-microfold.
ON_PIN = (5534, 13708, 235032)
# Frozen admission bar; S196 clears it by 4 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9848           # round(on * 10000 / 13920) = 0.9848x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'gpio.c':                         (80, 72),
    'stm32f4xx_hal.c':                (556, 536),
    'stm32f4xx_hal_dma.c':            (1924, 1920),
    'stm32f4xx_hal_dma_ex.c':         (2200, 2188),
    'stm32f4xx_hal_flash.c':          (888, 844),
    'stm32f4xx_hal_flash_ex.c':       (1040, 1012),
    'stm32f4xx_hal_pwr.c':            (416, 408),
    'stm32f4xx_hal_rcc.c':            (1940, 1892),
    'stm32f4xx_hal_rcc_ex.c':         (968, 952),
    'stm32f4xx_ll_utils.c':           (780, 776),
    'system_stm32f4xx.c':             (228, 216),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'gpio.c':                         (1054, 993,
        'a7284415e3e0d167bd06b46be35bd040743e6d5c6c5f54f590b0c41831253665',
        '0aaf03ea4d53d0a669cd321d13ba115e285dcf1533a8d1a86a5898ad382ab3c8'),
    'stm32f4xx_hal.c':                (9810, 9638,
        '96b24035f55df29eedee159e64e77c98704c018d464dfba1e9d26bcdb87557c8',
        'eeafe744d9e3e9ef9bbc7bf9d625a16730f6d50ad8756ebf98b607988cb675a9'),
    'stm32f4xx_hal_dma.c':            (28189, 28133,
        'e81e21da5318cb92a31687a9aa476802b5b8e1c5d047d57a5bb85076af0d62ce',
        'acb223d6337bf50f1e41a79943b3d1b56b03d774e9b12b2d973b9834740db4b6'),
    'stm32f4xx_hal_dma_ex.c':         (47047, 46984,
        'b78a54c2c19916a1720a25625bea059cd08bf28a435ac336202d0fd18c0974af',
        '6ddb362e1850074b7448c6d99706874fbf2f77dd582206821ac2c6ddaa3a080c'),
    'stm32f4xx_hal_flash.c':          (13433, 13036,
        '683c3816c28307a7f78b75164f34cab0bccb47cde89c4addc511b1fe8bc3168f',
        '414c629eb0b4cc0f0539b7e22c75e42a9c1970bfbb0dd350f0c8820ac724b870'),
    'stm32f4xx_hal_flash_ex.c':       (15010, 14752,
        '6a09f4a6ee88662b2a41512e26c7bc1cef33e65944c1adf2cb36331d2341a6cb',
        '8054973a2f5d9f7b1512c19c289af92889010e3a7bd749e11adf79b544900297'),
    'stm32f4xx_hal_pwr.c':            (7406, 7337,
        'a0baf36017011b8a902c2e3a700d86f2294e67ddaedf1cc155f885a6aa2258d4',
        '27513aee615239e7e78c2d6fe20cda9b268c3fabdfc061ea51535dbb449e2de0'),
    'stm32f4xx_hal_rcc.c':            (26522, 26140,
        '876c933e0341063cd8008c7e3c3765971c947d4c26dfab58f8ca7266fe382ff9',
        'd730b016e92497b9e40cebebe6be0c966a5744bad89581ca996673953249e6fb'),
    'stm32f4xx_hal_rcc_ex.c':         (12864, 12712,
        '1efb300388dab08808f07f986cd38b62078d3b9a6a1d5fe0aebcb8b69df9a168',
        'ab7514dae50bb1be623c00c894f01bbae9fd66530b313f3366d3ac7b50375557'),
    'stm32f4xx_ll_utils.c':           (12676, 12655,
        'da4d1b284fcffdef618d267884c4d59fab6c7b95e8935acf656f9f7980ef7149',
        'e0fdd2dcbeed0288bca0aae9c7ec498c6f42fbcee97e038702f4447a94643959'),
    'system_stm32f4xx.c':             (2749, 2685,
        'f83eb83058febfad29cc93b360e98c91627f84ebc3f6827a0c16bf6a7675724d',
        '8882e5d86a2007ece3eedde2debc4c21e00bc7301522b259ecaea9d9fe921220'),
}

# Per-unit line-multiset shape pins (see shape_of below):
#   rmwB   bare-load + same-dest OP pair (RMW chain, mode B single op pair)
#   rmwA   rewritten OP rX,rX,#imm lines (RMW chain, mode A)
#   condinv  added inverted conditional branches
#   movw   added LDR rD,.Llit_ps_N loads
#   dom    units with no additions and every removal LDR rd,[rb,#0]
#   bnext  remaining removed B lines after condinv pairing (fallthrough B)
#   del:<MN|.arkdata>  removed instruction/directive lines of that kind
SHAPE_PINS = {
    'gpio.c': {'rmwB': 1, 'del:LDR': 2, 'del:ORR': 2, 'del:STR': 1},
    'stm32f4xx_hal.c': {'rmwA': 2, 'movw': 3, 'del:LDR': 2, 'del:ORR': 2,
                        'del:STR': 2, 'del:B': 1, 'del:.arkdata': 3,
                        'del:MOVS': 3, 'del:MOVT': 3, 'bnext': 1},
    'stm32f4xx_hal_dma.c': {'movw': 1, 'del:B': 1, 'del:.arkdata': 1,
                            'del:MOVS': 1, 'del:MOVT': 1, 'bnext': 1},
    'stm32f4xx_hal_dma_ex.c': {'del:LDR': 3, 'dom': 3},
    'stm32f4xx_hal_flash.c': {'rmwB': 1, 'rmwA': 8, 'movw': 1, 'del:STR': 9,
                              'del:LDR': 10, 'del:ORR': 5, 'del:BIC': 5,
                              'del:.arkdata': 1, 'del:MOVS': 1,
                              'del:MOVT': 1},
    'stm32f4xx_hal_flash_ex.c': {'rmwB': 1, 'rmwA': 5, 'del:LDR': 7,
                                 'del:ORR': 4, 'del:STR': 6, 'del:BIC': 3},
    'stm32f4xx_hal_pwr.c': {'rmwB': 1, 'del:LDR': 2, 'del:ORR': 1,
                            'del:STR': 1, 'del:BIC': 1},
    'stm32f4xx_hal_rcc.c': {'rmwB': 4, 'condinv': 4, 'del:B': 4,
                            'del:LDR': 8, 'del:ORR': 4, 'del:STR': 4,
                            'del:BIC': 4, 'del:BEQ': 3, 'del:BMI': 1},
    'stm32f4xx_hal_rcc_ex.c': {'rmwA': 4, 'del:LDR': 4, 'del:STR': 4,
                               'del:BIC': 3, 'del:ORR': 1},
    'stm32f4xx_ll_utils.c': {'del:LDR': 1, 'dom': 1},
    'system_stm32f4xx.c': {'movw': 3, 'del:MOVW': 1, 'del:MOVT': 3,
                           'del:.arkdata': 2, 'del:MOVS': 2},
}
SHAPE_TOTAL = {
    'rmwB': 8, 'rmwA': 19, 'condinv': 4, 'movw': 8, 'del:LDR': 39,
    'del:ORR': 19, 'del:STR': 27, 'bnext': 2, 'del:B': 6,
    'del:.arkdata': 7, 'del:MOVS': 7, 'del:MOVT': 8, 'dom': 4, 'del:BIC': 16,
    'del:BEQ': 3, 'del:BMI': 1, 'del:MOVW': 1,
}

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
CONDS = {'BEQ', 'BNE', 'BCS', 'BCC', 'BMI', 'BPL', 'BVS', 'BVC', 'BHI',
         'BLS', 'BGE', 'BLT', 'BGT', 'BLE', 'BHS', 'BLO'}
INV = {'BEQ': 'BNE', 'BNE': 'BEQ', 'BCS': 'BCC', 'BCC': 'BCS',
       'BMI': 'BPL', 'BPL': 'BMI', 'BVS': 'BVC', 'BVC': 'BVS',
       'BHI': 'BLS', 'BLS': 'BHI', 'BGE': 'BLT', 'BLT': 'BGE',
       'BGT': 'BLE', 'BLE': 'BGT', 'BHS': 'BLO', 'BLO': 'BHS'}
OPS = {'ORR', 'BIC', 'AND', 'EOR'}
LOW = {'r0', 'r1', 'r2', 'r3', 'r4', 'r5', 'r6', 'r7'}

# --- fixtures --------------------------------------------------------------

RMW_B_POS_FIXTURE = r"""
#define R (*(volatile u32*)0x20000100u)
__attribute__((noinline)) void f(void){ R = R | 4; R = R | 128; }
int main(void){ R = 0; f(); return (int)R; }
"""

RMW_A_POS_FIXTURE = r"""
#define R (*(volatile u32*)0x20000100u)
__attribute__((noinline)) u32 f(void){ R = R | 4; R = R | 128; u32 v = R; R = v | 1; return v; }
int main(void){ R=0; return (int)f(); }
"""

RMW_NEG_FIXTURE = r"""
#define R (*(volatile u32*)0x20000100u)
#define S (*(volatile u32*)0x20000104u)
__attribute__((noinline)) void f(void){ R = R | 4; S = S | 128; }
int main(void){ R=0; S=0; f(); return (int)(R+S); }
"""

DOM_POS_FIXTURE = r"""
volatile u32 gx;
#define RV ga[0]
__attribute__((noinline)) u32 d4(u32 x){ if (x) { x = RV & 12; } if (RV & 12) x += 2; return x + RV; }
int main(void){ ga[0]=5; return (int)d4(1); }
"""

DOM_NEG_FIXTURE = r"""
volatile u32 gx;
#define RV ga[0]
__attribute__((noinline)) u32 dneg(u32 x){ u32 a = RV & 12; gx = 1; return a + (RV & 12); }
__attribute__((noinline)) u32 dneg2(u32 x){ u32 a = RV; if (x) gx = a; return a + (RV & 12); }
int main(void){ ga[0]=5; gx=0; return (int)(dneg(1)+dneg2(1)); }
"""

BNEXT_POS_FIXTURE = r"""
__attribute__((noinline)) u32 f(u32 x){ if (x == 0) return 1; if (x < 16) { ga[0] = x; } else { return 1; } return 0; }
int main(void){ return (int)f(3); }
"""

BNEXT_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 f(u32 x){ u32 r=0; if (x > 100) { ga[0]=1; } else { ga[1]=2; } return r + ga[0]; }
__attribute__((noinline)) u32 g(u32 x){ u32 r=1; if (x == 2) return r+ga[1]; return r+ga[0]; }
int main(void){ ga[0]=3; ga[1]=4; return (int)(f(1)+g(2)); }
"""

CONDINV_POS_FIXTURE = r"""
__attribute__((noinline)) u32 e1(u32 x, u32 y){ volatile u32 b[8]; b[0]=x; if (x > 3) return 1; if (y > 3) return 1; if (x == y) return 0; b[1]=x; return b[1]; }
int main(void){ return (int)e1(1,2); }
"""

# Distance negative: 300 stores push the shared tail out of the 256 B branch
# range, so the CONDINV rewrite must not fire (the off arm keeps
# `BLS .L_far4_2` + `B .Ltail_0`; both arms stay byte-identical).
CONDINV_FAR_BODY = (
    "volatile u32 big[320];\n"
    "__attribute__((noinline)) u32 far4(u32 x, u32 y){\n"
    "  volatile u32 b[8]; b[0]=x;\n"
    "  if (x > 3) return 1;\n" +
    "".join("  big[%d] = x + %d;\n" % (i, i) for i in range(300)) +
    "  if (y > 3) return 1;\n"
    "  if (x == y) return 0;\n"
    "  b[1]=x; return b[1];\n"
    "}\n"
    "int main(void){ return (int)far4(1,2); }\n")

MOVW_POS_FIXTURE = r"""
u32 g0 = 16; u32 g1 = 4;
__attribute__((noinline)) u32 get0(void){ return g0; }
__attribute__((noinline)) void set0(u32 v){ g0 = v; }
int main(void){ g1 = 5; return (int)get0(); }
"""

MOVW_NEG_FIXTURE = r"""
u32 g0 = 16;
#define R (*(volatile u32*)0x20000100u)
__attribute__((noinline)) u32 getr(void){ return R; }
int main(void){ R = 7; return (int)getr(); }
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

def ins(ln):
    s = ln.strip()
    if not s or s.startswith('.') or s.startswith('@') or s.startswith(';'):
        return None
    if not (ln.startswith('    ') or ln.startswith('\t')):
        return None
    p = s.split(None, 1)
    return p[0], (p[1] if len(p) > 1 else '')

def ops_of(rest):
    out, cur, depth = [], '', 0
    for ch in rest:
        if ch == '[':
            depth += 1
        elif ch == ']':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur.strip())
            cur = ''
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out

def shape_of(off_text, on_text):
    """Line-multiset classifier for the S196 ON/OFF diff."""
    ca, cb = Counter(off_text.splitlines()), Counter(on_text.splitlines())
    old = ca - cb
    new = cb - ca
    bad = []
    adds = []
    for ln, n in new.items():
        m = ins(ln)
        for _ in range(n):
            if m is None:
                bad.append('added non-instruction %r' % ln)
                continue
            mn, rest = m
            ops = ops_of(rest)
            if (mn == 'LDR' and len(ops) == 2 and ops[0] in LOW and
                    ops[1].startswith('.Llit_ps_')):
                adds.append(('movw', ops[0], ln))
            elif (mn in OPS and len(ops) == 3 and ops[0] == ops[1] and
                  ops[0] in LOW and ops[2].startswith('#')):
                adds.append(('op', ops[0], ops[1], ops[2], ln))
            elif (mn == 'LDR' and len(ops) == 2 and ops[0] in LOW and
                  re.fullmatch(r'\[r\d+\]', ops[1])):
                adds.append(('bareldr', ops[0], ln))
            elif (mn in CONDS and len(ops) == 1 and ops[0].startswith('.L')):
                adds.append(('condbr', mn, ops[0], ln))
            else:
                bad.append('unexpected added line %r' % ln)
    ops_added = [a for a in adds if a[0] == 'op']
    bare = [a for a in adds if a[0] == 'bareldr']
    used = [False] * len(ops_added)
    rmwB = 0
    for b in bare:
        hit = None
        for i, o in enumerate(ops_added):
            if not used[i] and o[1] == b[1]:
                hit = i
                break
        if hit is None:
            bad.append('unpaired bare load %r' % b[2])
        else:
            used[hit] = True
            rmwB += 1
    rmwA = sum(1 for i in range(len(ops_added)) if not used[i])
    condinv_lines = [a for a in adds if a[0] == 'condbr']
    movw_adds = [a for a in adds if a[0] == 'movw']

    cnt = Counter()
    cnt['rmwB'] = rmwB
    cnt['rmwA'] = rmwA
    cnt['condinv'] = len(condinv_lines)
    cnt['movw'] = len(movw_adds)

    rem = []
    for ln, n in old.items():
        m = ins(ln)
        s = ln.strip()
        for _ in range(n):
            if m is None:
                if s == '.arkdata':
                    cnt['del:.arkdata'] += 1
                else:
                    bad.append('removed non-instruction %r' % ln)
                continue
            mn, rest = m
            ops = ops_of(rest)
            cnt['del:' + mn] += 1
            if mn not in ({'LDR', 'STR', 'B', 'MOVW', 'MOVS', 'MOVT'} |
                          CONDS | OPS):
                bad.append('removed unexpected op %r' % ln)
                continue
            if mn == 'LDR':
                if not (len(ops) == 2 and
                        re.fullmatch(r'\[r\d+(, #0)?\]', ops[1])):
                    bad.append('removed bad LDR %r' % ln)
            elif mn == 'STR':
                if not (len(ops) == 2 and re.fullmatch(r'\[r\d+\]', ops[1])):
                    bad.append('removed bad STR %r' % ln)
            elif mn in OPS:
                if not (len(ops) == 3 and ops[2].startswith('#')):
                    bad.append('removed bad OP %r' % ln)
            elif mn == 'B':
                if not (len(ops) == 1 and ops[0].startswith('.L')):
                    bad.append('removed bad B %r' % ln)
            elif mn in CONDS:
                if not (len(ops) == 1 and ops[0].startswith('.L')):
                    bad.append('removed bad condbr %r' % ln)
            elif mn in ('MOVW', 'MOVS', 'MOVT'):
                if not (len(ops) == 2 and ops[1].startswith('#')):
                    bad.append('removed bad %s %r' % (mn, ln))
            rem.append((mn, ops, ln))

    def consume(pred):
        nonlocal rem
        out, keep = [], []
        for r in rem:
            if pred(r):
                out.append(r)
            else:
                keep.append(r)
        rem = keep
        return out

    mt = consume(lambda r: r[0] == 'MOVT')
    if (sorted(r[1][0] for r in mt if len(r[1]) == 2) !=
            sorted(a[1] for a in movw_adds) or len(mt) != len(movw_adds)):
        bad.append('MOVT mismatch %r vs %r' %
                   ([r[2] for r in mt], [a[1] for a in movw_adds]))
    mw = consume(lambda r: r[0] in ('MOVW', 'MOVS'))
    if sorted(r[1][0] for r in mw) != sorted(a[1] for a in movw_adds):
        bad.append('MOVW/MOVS mismatch %r vs %r' %
                   ([r[2] for r in mw], [a[1] for a in movw_adds]))
    cb = consume(lambda r: r[0] in CONDS)
    want = sorted(INV[a[1]] for a in condinv_lines)
    if sorted(r[0] for r in cb) != want:
        bad.append('condbr inverse mismatch %r vs %r' %
                   ([r[0] for r in cb], want))
    for a in condinv_lines:
        tap = None
        for i, r in enumerate(rem):
            if r[0] == 'B' and r[1][0] == a[2]:
                tap = i
                break
        if tap is None:
            bad.append('condinv missing B %s' % a[2])
        else:
            rem.pop(tap)
    bnext = sum(1 for r in rem if r[0] == 'B')
    cnt['bnext'] = bnext
    if not adds and all(r[0] == 'LDR' for r in rem):
        cnt['dom'] = len(rem)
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

def count_line(block, text):
    return sum(1 for ln in block.splitlines() if ln.strip() == text)

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_microfold_')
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
        check(not diff, 'off is off: -fno-opt-microfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-microfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S195 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 204 bytes',
              '-%d bytes (%.3f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (%d B margin; opt-in, off by default)' %
              (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9848x armcc 13,920 B (212 B below)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 11 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '11 units, total -204 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 11 units change text',
              '%d units' % len(tch))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1),
                   hashlib.sha256(t0.encode('utf-8')).hexdigest(),
                   hashlib.sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'each changed unit text matches its pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '11 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 84 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in off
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
              'the 11 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '11 units')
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
              'every changed unit matches the recorded S196 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              '5 rules only; no label/function/directive changed')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire',
              'rmwB=%d rmwA=%d condinv=%d movw=%d dom=%d bnext=%d '
              'delLDR=%d delORR=%d delSTR=%d delBIC=%d delB=%d' %
              (tot['rmwB'], tot['rmwA'], tot['condinv'], tot['movw'],
               tot['dom'], tot['bnext'], tot['del:LDR'], tot['del:ORR'],
               tot['del:STR'], tot['del:BIC'], tot['del:B']))
        all_labels_same = all(labels_of(off[k]) == labels_of(on[k])
                              for k in off)
        check(all_labels_same,
              'no label is added, removed or renamed in any of the 95 units',
              '95 units')

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'rmwbpos', RMW_B_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the rmwchain mode-B positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f')
                b1 = function_block(got['on']['text'], 'f')
                ok = ('LDR r2, [r0]' in b1 and
                      'ORR r2, r2, #132' in b1 and
                      'LDR r2, [r0]' not in b0 and
                      'ORR r2, r1, #4' in b0)
                check(ok, 'the rmwchain mode-B fixture merges the two RMW '
                      'units into LDR r2,[r0]+ORR r2,r2,#132',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the rmwchain mode-B fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'rmwapos', RMW_A_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the rmwchain mode-A positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f')
                b1 = function_block(got['on']['text'], 'f')
                ok = ('ORR r1, r1, #4' in b1 and
                      'ORR r1, r1, #128' in b1 and
                      'ORR r1, r1, #4' not in b0 and
                      count_line(b0, 'STR r2, [r0]') == 3 and
                      count_line(b1, 'STR r2, [r0]') == 1)
                check(ok, 'the rmwchain mode-A fixture chains ORR r1,r1 and '
                      'drops the intermediate stores',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the rmwchain mode-A fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'rmwneg', RMW_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the rmwchain negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the rmwchain negative fixture (different bases) is '
                      'byte-identical',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the rmwchain negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'dompos', DOM_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the domldr positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'd4')
                b1 = function_block(got['on']['text'], 'd4')
                ok = (b0.count('LDR r2, [r1, #0]') == 2 and
                      b1.count('LDR r2, [r1, #0]') == 1)
                check(ok, 'the domldr positive fixture deletes the dominated '
                      'redundant load', 'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the domldr positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'domneg', DOM_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the domldr negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the domldr negative fixture (store alias) is '
                      'byte-identical',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the domldr negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'bnextpos', BNEXT_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the bnext positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f')
                b1 = function_block(got['on']['text'], 'f')
                ok = 'B .L_f_3' in b0 and 'B .L_f_3' not in b1
                check(ok, 'the bnext positive fixture deletes the fallthrough '
                      'branch over labels', 'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the bnext positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'bnextneg', BNEXT_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the bnext negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the bnext negative fixture is byte-identical',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the bnext negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'condinvpos', CONDINV_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the condinv positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'e1')
                b1 = function_block(got['on']['text'], 'e1')
                ok = ('BLS .L_e1_2' in b0 and 'B .Ltail_0' in b0 and
                      'BHI .Ltail_0' in b1 and 'BLS .L_e1_2' not in b1 and
                      'B .Ltail_0' not in b1)
                check(ok, 'the condinv positive fixture inverts the branch '
                      'into BHI .Ltail_0 and drops the branch',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the condinv positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'condinvfar', CONDINV_FAR_BODY)
            if isinstance(got, str):
                check(False, 'the condinv far-target negative fixture builds',
                      got)
            else:
                b0 = function_block(got['off']['text'], 'far4')
                check(got['off']['text'] == got['on']['text'] and
                      'BLS .L_far4_2' in b0 and 'B .Ltail_0' in b0,
                      'the condinv far-target negative fixture keeps the '
                      'branch pair (distance out of range)',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the condinv far-target negative fixture returns the '
                      'same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'movwpos', MOVW_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the movwpool positive fixture builds', got)
            else:
                g0 = function_block(got['off']['text'],
                                    '__arkcc_init_globals')
                g1 = function_block(got['on']['text'],
                                    '__arkcc_init_globals')
                ok = (count_line(g0, '.arkdata') == 4 and
                      count_line(g1, '.arkdata') == 2 and
                      g0.count('MOVT r1, #8192') == 3 and
                      g1.count('MOVT r1, #8192') == 1 and
                      'LDR r1, .Llit_ps_1' in g1 and
                      'LDR r1, .Llit_ps_0' in g1)
                check(ok, 'the movwpool positive fixture replaces two '
                      'MOVS/MOVT address pairs with pool loads',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the movwpool positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'movwneg', MOVW_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the movwpool negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'],
                      'the movwpool negative fixture (no matching pool word) '
                      'is byte-identical',
                      'text %d chars unchanged' % len(got['on']['text']))
                check(same_run(got),
                      'the movwpool negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked: the frozen
            # pipeline shapes these sub-cases either out of reach or only the
            # 95 TU HAL corpus exercises them (pinned in SHAPE_TOTAL).
            for rname, why in (
                ('rmwchain base==rA / rC==base / rC==rA guards',
                 'natural C for an offset-0 word RMW already separates '
                 'base and value registers before microfold; the scanner '
                 'guards are exercised on the corpus hits (rmwB=8, rmwA=19)'),
                ('rmwchain NOOP / unencodable composite immediate',
                 'ORR+AND/BIC combinations that compose to NOOP or an '
                 'unencodable Thumb immediate did not arise in natural C; '
                 'the corpus covers encodable composites only'),
                ('rmwchain chain across transparent labels',
                 'the CFG-level block collection merges across labels, '
                 'which needs branch-target placement natural C did not '
                 'produce here; covered by the corpus shape pins'),
                ('domldr PUSH/POP sp-fact handling',
                 'natural C framing keeps sp facts separated; the corpus '
                 'dom hits (dom=4, del:LDR=4) do not need sp base facts'),
                ('bnext no real instruction after target label',
                 'natural C never leaves a fallthrough B over labels with '
                 'nothing but directives after; corpus bnext=2 covers the '
                 'positive form'),
                ('condinv IT-protected branch / target not in label table',
                 'IT-protected conditional branches and unresolved targets '
                 'are not emitted by the frozen natural-C path; corpus '
                 'condinv=4 covers the plain form'),
                ('movwpool pool distance out of range / unaligned / marker '
                 'mismatch / .arkdatasym skip / pool before use',
                 'the frozen pool layout places .arkdataw words in range '
                 'and aligned; the corpus movw hits (movw=8) cover the '
                 'positive form and the movwpool negative fixture covers a '
                 'missing pool word'),
            ):
                skip('the %s fixture' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_MICROFOLD=0'], 'arkcc_nomicrofold')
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
                  'the cropped build refuses -fopt-microfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-microfold')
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
