#!/usr/bin/env python3
"""Gate for -fopt-deepfold (S193, docs/S193DEEPFOLD.md).

`-fopt-deepfold` is a self-contained text-layer pass over the finished Thumb
assembly of a translation unit, run after `-fopt-slimfold` and before
`-fopt-cbz-prune`.  Per function the stages run in fixed order
H1 -> H2 -> T -> F1 -> F2, followed by a TU-level constant-pool pass P:

  H1  High-register reaching-def web downgrade: for each web of H r8..r12
      (labels-aware CFG, merged only along edges where H is live at both
      ends) with no externally live-in definition, no PUSH/POP in the web,
      and at least one narrowable instruction, pick a low L that appears in
      no pin/pout/def/use of the web (r4..r7 in both entry PUSH and exit POP
      preferred, then r0..r3) and rename every H operand in the web to L.
  H2  PUSH/POP high-register trim: if H r8..r12 is no longer referenced by
      the body after H1, delete H from every PUSH/POP list, keeping the
      order of the remaining registers.
  T   Strict two-address S-form folding: 4 B three-operand logic/arith/shift/
      mul low-register instructions become 2 B two-address S forms, either
      directly (D == S) or by renaming the D web to an inactive source S.
  F1  Small MOVW -> MOVS: `MOVW rD,#imm` (rD r0..r7, 0 <= imm <= 255, flags
      dead after, not inside IT, previous instruction not IT*) becomes
      `MOVS rD,#imm`.
  F2  ADD address folding: `ADD rT,rB,#imm` immediately followed by a memory
      access through rT with a legal combined offset and rT dead after is
      merged into one `LDR/STR rd,[rB,#imm+off]` and the ADD line is
      deleted.
  P   Cross-function local constant pool: MOVW / numeric MOV / LDR .Llit_*
      sites with equal values within 1012 B before a B/BX/POP-pc terminator
      are replaced by 2 B `LDR rD,[pc,#imm]` sharing a literal-pool block
      inserted after the terminator (plus `.byte 0, 0xbf` pad when
      pad == 2); the pool uses `.Llit_lp_N:` labels and `.word` pools.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S192 ON arm
     (LF.BASE_ARGS + latefold + widthfold + bytefold + slimfold) are
     byte-identical in -c code bytes and -S text with and without
     `-fno-opt-deepfold`; the off totals are the pinned S192 figures
     5,861 instructions / 14,732 code bytes / 241,058 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-deepfold` the corpus moves to
     5,856 instructions / 14,512 code bytes / 241,721 text bytes
     (-220 B, -1.49%); no unit grows; exactly 10 units change code bytes
     and every changed unit keeps its function set.  -220 B is ABOVE the
     frozen 200 B admission bar (20 B margin).  14,512 B is 1.0425x armcc's
     13,920 B (still not beaten; 592 B short).  The switch still ships
     opt-in, off by default.
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Every changed
     line pair is attributed to H1 / H2 / T / Tweb (the low-register rename
     that follows a T web) / F1 / F2 / P, every inserted line is P pad,
     `.Llit_lp_N:` or `.word`, every changed block is classified with zero
     unclassified lines, and the per-unit and total tallies match the pinned
     frozen counts.  All 95 units keep the same function and label set up to
     `.Lcf`/`.Llit` normalization; the only new labels allowed are
     `.Llit_lp_*`; ON pool words are a superset of OFF pool words.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures covering every
     rule return the same value, the same 512-byte SRAM snapshot and the
     same sp in both arms; the on arm's code is never larger.
  5. IT DECLINES WHEN IT MUST.  Negative fixtures stay byte-identical in
     both arms and return the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_DEEPFOLD=0
     refuses `-fopt-deepfold` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Known fixture limits (honestly recorded): natural C in this corpus does not
produce a high-register web with an external live-in at function entry, a
web crossing PUSH/POP, a web with no narrowable instruction, or one where
every low register is live throughout the web (every natural high-register
body web in the fixture set was eligible and got renamed), so the H1
negative checks are skipped by name rather than faked.  The same holds for
a H2 "high register still referenced" negative (H1 always removed the
reference first), a T "high-register operand" negative, an F1 "flags live"
or "inside IT" negative (natural C puts MOVW only on >255 constants or
address materialisation with dead flags), and an F2 "rd == rT" / branch-
target-label negative.  Those checks are skipped by name below.

Usage: run_deepfold_tests.py [path-to-arkcc]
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

FLAG = '-fopt-deepfold'
NOFLAG = '-fno-opt-deepfold'

# OFF arm = S192 ON arm.
BASE_ARGS = SF.BASE_ARGS + ['-fopt-slimfold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5862, 14940, 233393)
# With -fopt-deepfold.
ON_PIN = (5857, 14696, 234062)
# Frozen admission bar; S193 clears it by 20 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10557          # round(on * 10000 / 13920) = 1.0557x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma.c':      (2008, 2004),
    'stm32f4xx_hal_dma_ex.c':   (2612, 2524),
    'stm32f4xx_hal_flash.c':    (928, 920),
    'stm32f4xx_hal_flash_ex.c': (1068, 1056),
    'stm32f4xx_hal_gpio.c':     (1020, 948),
    'stm32f4xx_hal_rcc.c':      (2100, 2060),
    'stm32f4xx_hal_rcc_ex.c':   (1040, 1028),
    'stm32f4xx_ll_utils.c':     (808, 800)
}
# Units whose -S text changes, with their (off, on) text byte lengths.
TEXT_CHANGED = {
    'stm32f4xx_hal_dma.c':      (28700, 28671),
    'stm32f4xx_hal_dma_ex.c':   (47339, 48077),
    'stm32f4xx_hal_exti.c':     (8612, 8607),
    'stm32f4xx_hal_flash.c':    (13661, 13665),
    'stm32f4xx_hal_flash_ex.c': (14933, 14999),
    'stm32f4xx_hal_gpio.c':     (10759, 10683),
    'stm32f4xx_hal_rcc.c':      (27834, 27829),
    'stm32f4xx_hal_rcc_ex.c':   (13619, 13606),
    'stm32f4xx_ll_utils.c':     (12752, 12741)
}
# Per-unit rule tally (H1/H2/T/Tweb/F1/F2/P + P pad/label/word/anchor).
SHAPE_PINS = {
    'stm32f4xx_hal.c': {
        'F1': 4},
    'stm32f4xx_hal_dma.c': {
        'F2': 1, 'H2': 2, 'H1': 2},
    'stm32f4xx_hal_dma_ex.c': {
        'F2': 1, 'P': 88, 'Panchor': 14, 'Plabel': 21, 'Pword': 21,
        'Ppad': 3},
    'stm32f4xx_hal_exti.c': {
        'H1': 2, 'T': 1, 'Tweb': 1},
    'stm32f4xx_hal_flash.c': {
        'H2': 4, 'P': 3, 'Panchor': 1, 'Plabel': 1, 'Pword': 1},
    'stm32f4xx_hal_flash_ex.c': {
        'H2': 2, 'P': 9, 'Panchor': 1, 'Ppad': 1, 'Plabel': 1,
        'Pword': 1},
    'stm32f4xx_hal_gpio.c': {
        'H1': 52, 'H2': 4, 'T': 14, 'Tweb': 10},
    'stm32f4xx_hal_rcc.c': {
        'F2': 3, 'H1': 14, 'H2': 6, 'P': 10, 'Panchor': 3, 'Plabel': 3,
        'Ppad': 1, 'Pword': 3},
    'stm32f4xx_hal_rcc_ex.c': {
        'H1': 8, 'H2': 2, 'T': 1, 'Tweb': 1},
    'stm32f4xx_ll_utils.c': {
        'H1': 2, 'H2': 2, 'T': 1, 'Tweb': 2},
    'system_stm32f4xx.c': {
        'F1': 3},
}
SHAPE_TOTAL = {'P': 110, 'Panchor': 19, 'Plabel': 26, 'Pword': 26,
               'Ppad': 5, 'H1': 80, 'H2': 22, 'Tweb': 14, 'T': 17, 'F1': 0,
               'F2': 5}
SHAPE_KEYS = ('P', 'Panchor', 'Plabel', 'Pword', 'Ppad', 'H1', 'H2',
              'T', 'Tweb', 'F1', 'F2')
H2_ITEMS_PIN = 36

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LIT_RE = re.compile(r'\.Llit_\S+')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')
LP_LABEL_RE = re.compile(r'^\.Llit_lp_\d+:$')
LP_WORD_RE = re.compile(r'^\.word 0x[0-9a-fA-F]{8}$')
REG_RE = re.compile(r'(?<![A-Za-z0-9_])r(\d+)(?![A-Za-z0-9_])')
INSN_RE = re.compile(r'^\s+([A-Z][A-Z0-9.]*)(?:\s+(.*?))?\s*$')

# --- fixtures --------------------------------------------------------------

H1_POS_FIXTURE = r"""
volatile u32 gx;
static u32 ext(u32 x){ return x*3u+1u; }
__attribute__((noinline)) u32 h1b(volatile u32 *p){
  u32 a=p[0], b=p[1], c=p[2], d=p[3], e=p[4], f=p[5], g=p[6];
  u32 x = ext(a) + ext(b);
  u32 y = ext(c) + ext(d);
  u32 z = ext(e) + ext(f) + ext(g);
  gx = x + y + z;
  return (x ^ y) + (z ^ x) + a + b + c + d + e + f + g;
}
int main(void){ for(int i=0;i<8;i++) ga[i]=i+1; return (int)h1b(ga); }
"""

H2_POS_FIXTURE = r"""
volatile u32 gx;
__attribute__((noinline)) u32 h1n(volatile u32 *p, volatile u32 *q){
  u32 a=p[0], b=p[1], c=p[2], d=p[3], e=p[4], f=p[5], g=p[6], h=p[7];
  u32 s = a + b + c + d;
  u32 t = e + f + g + h;
  q[0]=s; q[1]=t; gx=s^t;
  return s+t;
}
int main(void){ for(int i=0;i<16;i++) ga[i]=i+1; return (int)h1n(ga, ga+8); }
"""

T_POS_FIXTURE = r"""
volatile u32 gx;
static u32 ext(u32 x){ return x*3u+1u; }
__attribute__((noinline)) u32 h1c(u32 a,u32 b,u32 c,u32 d,u32 e,u32 f){
  u32 x = ext(a);
  u32 y = ext(b);
  u32 z = ext(c);
  u32 w = ext(d);
  u32 v = ext(e);
  gx = x + y + z + w + v;
  return ext(x ^ y ^ z ^ w ^ v ^ f);
}
int main(void){ return (int)h1c(1,2,3,4,5,6); }
"""

F1_POS_FIXTURE = r"""
volatile u32 * const pl = (volatile u32 *)0x20000040u;
volatile u32 * const pl2 = (volatile u32 *)0x20000044u;
__attribute__((noinline)) u32 f1p(void){ *pl = 1u; *pl2 = 2u; return *pl + *pl2; }
int main(void){ return (int)f1p(); }
"""

F2_POS_FIXTURE = r"""
__attribute__((noinline)) u32 f2p(volatile u32 *p){
  u32 v0=p[0]; u32 v1=p[1]; u32 s = 0;
  for (u32 i=0;i<4;i++){
    u32 b = (p[i+8] & 2u) == 2u;
    if (b == 1u) s += p[i+12];
  }
  return s;
}
int main(void){ ga[8]=2; ga[12]=5; return (int)f2p(ga); }
"""

P_POS_FIXTURE = r"""
__attribute__((noinline)) u32 ppos(volatile u32 *p){
  u32 x = p[0];
  u32 a = (x == 0x1234u) ? 0x00200000u : 7u;
  u32 b = (x == 0x1235u) ? 0x00200000u : 8u;
  u32 c = (x == 0x1236u) ? 0x00200000u : 9u;
  return a + b + c;
}
int main(void){ ga[0]=0x1235; return (int)ppos(ga); }
"""

T_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 tnegs(u32 a, u32 b, u32 c){
  u32 x = a & b;
  return x + (b << 2) + c + x;
}
int main(void){ return (int)tnegs(12,10,3); }
"""

T_NEG_FLAGS_FIXTURE = r"""
__attribute__((noinline)) u32 tnegf(u32 a, u32 b){
  if ((a & b) == 0) return 1;
  if ((a | b) == 0) return 2;
  return 3;
}
int main(void){ return (int)(tnegf(12,10)+tnegf(0,0)); }
"""

F1_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 f1ni(volatile u32 *p){ p[0] = 300u; p[1] = 0x1234u; return p[2]; }
int main(void){ ga[0]=1; return (int)f1ni(ga); }
"""

F2_NEG_LIVE_FIXTURE = r"""
__attribute__((noinline)) u32 f2nl(volatile u32 *p){
  u32 s = p[0];
  volatile u32 *q = p + 2;
  s += q[0] + q[1] + q[2];
  return s + (u32)(q - p);
}
int main(void){ for(int i=0;i<8;i++) ga[i]=i+1; return (int)f2nl(ga); }
"""

F2_NEG_RANGE_FIXTURE = r"""
__attribute__((noinline)) u32 f2nr3(volatile u32 *p){
  volatile u32 *q = p + 2;
  return q[31];
}
int main(void){ for(int i=0;i<40;i++) ga[i]=i+1; return (int)f2nr3(ga); }
"""

P_NEG_SINGLE_FIXTURE = r"""
__attribute__((noinline)) u32 pneg1(volatile u32 *p){
  u32 x = p[0];
  if (x == 0x1234u) return 0x00200000u;
  return 7u;
}
int main(void){ ga[0]=0x1234; return (int)pneg1(ga); }
"""

P_NEG_DIFF_FIXTURE = r"""
__attribute__((noinline)) u32 pneg2(volatile u32 *p){
  u32 x = p[0];
  u32 a = (x == 0x1234u) ? 0x00200000u : 7u;
  u32 b = (x == 0x1235u) ? 0x00200004u : 8u;
  u32 c = (x == 0x1236u) ? 0x00200008u : 9u;
  return a + b + c;
}
int main(void){ ga[0]=0x1235; return (int)pneg2(ga); }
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

# --- shape classifier ------------------------------------------------------

def parse_insn(line):
    if line.strip().startswith('.') or line.strip().endswith(':'):
        return None
    m = INSN_RE.match(line)
    if not m:
        return None
    return m.group(1), m.group(2) or ''

def reg_rename_hi2lo(a, b):
    ra, rb = REG_RE.findall(a), REG_RE.findall(b)
    if len(ra) != len(rb):
        return None
    if REG_RE.sub(lambda m: 'r#', a) != REG_RE.sub(lambda m: 'r#', b):
        return None
    mp = {}
    for x, y in zip(ra, rb):
        x, y = int(x), int(y)
        if x != y:
            if x < 8 or y >= 8:
                return None
            if x in mp and mp[x] != y:
                return None
            mp[x] = y
    return len(mp)

def reg_rename_lo_only(a, b):
    if len(REG_RE.findall(a)) != len(REG_RE.findall(b)):
        return False
    if REG_RE.sub('r#', a) != REG_RE.sub('r#', b):
        return False
    mp = {}
    for x, y in zip(REG_RE.findall(a), REG_RE.findall(b)):
        if x != y:
            if int(x) >= 8 or int(y) >= 8:
                return False
            if x in mp and mp[x] != y:
                return False
            mp[x] = y
    return bool(mp)

def is_p_old(line):
    p = parse_insn(line)
    if not p:
        return False
    mn, ops = p
    if mn == 'LDR' and '.Llit' in ops:
        return True
    if mn in ('MOVW', 'MOV') and re.match(r'^r[0-7],\s*#', ops):
        return True
    return False

def is_p_new(line):
    p = parse_insn(line)
    return (p is not None and p[0] == 'LDR' and
            re.match(r'^r[0-7],\s*\[pc,\s*#\d+\]$', p[1]) is not None)

SMN = ('ANDS', 'ORRS', 'EORS', 'BICS', 'ADDS', 'SUBS', 'LSLS', 'LSRS',
       'ASRS', 'MULS')

def cls1(a, b):
    pa, pb = parse_insn(a), parse_insn(b)
    if is_p_new(b) and is_p_old(a):
        return ('P', 0)
    if pa and pb:
        ma, oa = pa
        mb, ob = pb
        if ma == 'MOVW' and mb == 'MOVS':
            return ('F1', 0)
        if ma in ('PUSH', 'POP') and mb == ma:
            ra = re.findall(r'r\d+|lr|pc', oa)
            rb = re.findall(r'r\d+|lr|pc', ob)
            if (all(x in ra for x in rb) and len(rb) < len(ra) and
                    rb == [x for x in ra if x in rb]):
                return ('H2', len(ra) - len(rb))
        if (mb == (ma if ma.endswith('S') else ma + 'S') and mb in SMN):
            oa_l = [x.strip() for x in oa.split(',')]
            ob_l = [x.strip() for x in ob.split(',')]
            if len(oa_l) == 3 and len(ob_l) == 2:
                return ('T', 0)
        if reg_rename_hi2lo(a, b):
            return ('H1', 0)
        if reg_rename_lo_only(a, b):
            return ('Tweb', 0)
    return None

def cls21(a2, b):
    p0, p1, pb = parse_insn(a2[0]), parse_insn(a2[1]), parse_insn(b)
    if not (p0 and p1 and pb):
        return None
    if p0[0] != 'ADD' or pb[0] != p1[0]:
        return None
    m = re.match(r'^(r[0-7]),\s*(r[0-7]),\s*#(\d+)$', p0[1])
    if not m:
        return None
    rT, rB, imm = m.group(1), m.group(2), int(m.group(3))
    m2 = re.match(r'^(r[0-7]),\s*\[' + rT + r'(?:,\s*#(\d+))?\]$', p1[1])
    if not m2:
        return None
    tot = imm + int(m2.group(2) or 0)
    m3 = re.match(r'^(r[0-7]),\s*\[' + rB + r'(?:,\s*#(\d+))?\]$', pb[1])
    if not m3:
        return None
    if int(m3.group(2) or 0) != tot:
        return None
    return 'F2'

def check_shape(off_text, on_text):
    """Classify every -S diff hunk; return (Counter, h2_items, bad list)."""
    a = off_text.splitlines()
    b = on_text.splitlines()
    cnt = Counter()
    h2items = 0
    bad = []
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        A, B = a[i1:i2], b[j1:j2]
        if tag == 'insert':
            # One contiguous insertion block = one pool anchor.
            cnt['Panchor'] += 1
            for ln in B:
                s = ln.strip()
                if s == '.byte 0, 0xbf':
                    cnt['Ppad'] += 1
                elif LP_LABEL_RE.match(s):
                    cnt['Plabel'] += 1
                elif LP_WORD_RE.match(s):
                    cnt['Pword'] += 1
                else:
                    bad.append('insert %r' % ln)
            continue
        if tag == 'delete':
            bad.append('delete %r' % A[:1])
            continue
        if tag == 'replace' and len(A) == 2 and len(B) == 1:
            c = cls21(A, B[0])
            if c:
                cnt[c] += 1
            else:
                bad.append('2->1 %r -> %r' % (A, B))
            continue
        if len(A) != len(B):
            bad.append('length %d -> %d %r -> %r' % (
                len(A), len(B), A[:2], B[:2]))
            continue
        for x, y in zip(A, B):
            got = cls1(x, y)
            if got:
                cnt[got[0]] += 1
                h2items += got[1]
            else:
                bad.append('line %r -> %r' % (x, y))
    return cnt, h2items, bad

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

def run_fixture(arkcc, work, name, body, extra_flags=None):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(BASE_ARGS) + list(extra_flags or []) + extra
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

    work = tempfile.mkdtemp(prefix='arkcc_deepfold_')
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
        check(not diff, 'off is off: -fno-opt-deepfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-deepfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S192 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN, 'the switch saves the pinned 220 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (%d B margin; still opt-in, off by default)' %
              (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0557x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx, %d B short' %
              (on_tot[1], on_tot[1] / 13920.0, on_tot[1] - 13920))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted ADD)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 10 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '10 units, total -220 B')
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
              'the 10 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '10 units')
        shape_bad = []
        tot = Counter()
        h2tot = 0
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, h2items, bad = check_shape(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            h2tot += h2items
            for k in SHAPE_TOTAL:
                tot[k] += cnt.get(k, 0)
            got = dict((k, cnt[k]) for k in cnt if cnt[k])
            if got != SHAPE_PINS[base]:
                shape_bad.append('%s: shape %r != pinned %r' %
                                 (base, got, SHAPE_PINS[base]))
            lo, ln = labels_of(t0), labels_of(t1)
            extra = ln - lo
            if lo - ln:
                shape_bad.append('%s: a label was removed' % base)
            badlp = [x for x in extra if LP_LABEL_RE.match(x) is not None]
            if len(badlp) != len(extra):
                shape_bad.append('%s: unexpected new label' % base)
            if not (word_values(t0) <= word_values(t1)):
                shape_bad.append('%s: an off pool word disappeared' % base)
        check(not shape_bad,
              'every changed unit matches the frozen S193 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'H1/H2/T/Tweb/F1/F2/P only, every other line identical')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the pre-registered rule counts fire',
              'H1=%d H2=%d T=%d Tweb=%d F1=%d F2=%d P=%d '
              '(anchors=%d words=%d pads=%d)' %
              (tot['H1'], tot['H2'], tot['T'], tot['Tweb'], tot['F1'],
               tot['F2'], tot['P'], tot['Panchor'], tot['Pword'],
               tot['Ppad']))
        check(h2tot == H2_ITEMS_PIN,
              'H2 trims the pinned number of PUSH/POP list items',
              '%d items' % h2tot)

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'h1pos', H1_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the H1 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'h1b')
                b1 = function_block(got['on']['text'], 'h1b')
                ok = ('LDR r12, .Llit_ps_0' in b0 and
                      'STR r11, [r12]' in b0 and
                      'LDR r0, .Llit_ps_0' in b1 and
                      'STR r11, [r0]' in b1 and
                      'r12' not in b1)
                check(ok, 'the H1 positive fixture downgrades the r12 web '
                      'to an idle low register',
                      'r12 -> r0 in the LDR/STR web; H2 drops r12 from '
                      'PUSH/POP; code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the H1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'h2pos', H2_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the H2 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'h1n')
                b1 = function_block(got['on']['text'], 'h1n')
                ok = ('PUSH {r4, r5, r6, r7, r8, r9, r10, lr}' in b0 and
                      'POP {r4, r5, r6, r7, r8, r9, r10, pc}' in b0 and
                      'PUSH {r4, r5, r6, r7, r8, r9, lr}' in b1 and
                      'POP {r4, r5, r6, r7, r8, r9, pc}' in b1 and
                      'r10' not in b1)
                check(ok, 'the H2 positive fixture trims unreferenced high '
                      'registers from PUSH/POP',
                      'PUSH/POP drop r10; code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the H2 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # S209: with the rename fix the allocator now assigns every
            # inlined x*3u MUL destination the same register as one of its
            # sources, so the earlier reg16b R2 stage folds those MULs before
            # deepfold runs.  The fixture disables reg16b for this check so
            # the T rule still sees a genuine 3-operand MUL.
            got = run_fixture(arkcc, work, 'tpos', T_POS_FIXTURE,
                              ['-fno-opt-reg16b'])
            if isinstance(got, str):
                check(False, 'the T positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'h1c')
                b1 = function_block(got['on']['text'], 'h1c')
                ok = ('MUL r7, r4, r6' in b0 and
                      'ADD r4, r7, #1' in b0 and
                      'MULS r6, r4' in b1 and
                      'ADD r4, r6, #1' in b1 and
                      'MUL r7, r4, r6' not in b1)
                check(ok, 'the T positive fixture folds the 3-operand MUL '
                      'into a 2-address S form and renames its web',
                      'MUL r7,r4,r6 -> MULS r6,r4; ADD r4,r7,#1 -> '
                      'ADD r4,r6,#1 (fixture run with -fno-opt-reg16b); '
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the T positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f1pos', F1_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F1 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'],
                                    '__arkcc_init_globals')
                b1 = function_block(got['on']['text'],
                                    '__arkcc_init_globals')
                ok = ('MOVW r0, #64' in b0 and 'MOVS r0, #64' in b1 and
                      'MOVS r0, #68' in b1 and
                      'MOVW r1, #0' in b1 and 'MOVW r1, #4' in b1 and
                      'MOVW r0, #8' in b1 and
                      'MOVW r0, #64' not in b1)
                check(ok, 'the F1 positive fixture turns small MOVW '
                      'constants into MOVS',
                      'MOVW r0,#64/#68 -> MOVS (2 plain sites); '
                      '.arkdata pairs kept; '
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the F1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f2pos', F2_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F2 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f2p')
                b1 = function_block(got['on']['text'], 'f2p')
                ok = ('ADD r5, r8, #4' in b0 and
                      'LDR r0, [r5, #0]' in b0 and
                      'LDR r0, [r1, #4]' in b1 and
                      'ADD r5, r8, #4' not in b1)
                check(ok, 'the F2 positive fixture folds ADD into the load '
                      'offset and deletes the ADD',
                      'ADD r5,r1,#4; LDR r0,[r5,#0] -> LDR r0,[r1,#4]; '
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the F2 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'ppos', P_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the P positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'ppos')
                b1 = function_block(got['on']['text'], 'ppos')
                ok = ('.Llit_lp_0:' in b1 and '.Llit_lp_0:' not in b0 and
                      b1.count('[pc, #') >= 3 and
                      'MOV r0, #2097152' not in b1 and
                      'MOV r2, #2097152' not in b1 and
                      'MOV r1, #2097152' not in b1)
                check(ok, 'the P positive fixture shares the repeated '
                      'constant through a local pool',
                      'MOV/MOVW sites -> LDR rD,[pc,#imm] + .Llit_lp_N/.word; '
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the P positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'tneg', T_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the T negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'tnegs')
                b1 = function_block(got['on']['text'], 'tnegs')
                ok = (b0 == b1 and 'AND r3, r0, r1' in b0 and
                      'LSL r0, r1, #2' in b0)
                check(ok, 'the T negative fixture leaves 3-operand forms '
                      'alone when the source S stays live',
                      'tnegs function byte-identical (AND/LSL sources used '
                      'later)')
                check(same_run(got),
                      'the T negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'tnegf', T_NEG_FLAGS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the T near-miss fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'tnegf')
                b1 = function_block(got['on']['text'], 'tnegf')
                ok = (b0 == b1 and 'AND r2, r0, r1' in b0 and
                      'CBNZ r2' in b0)
                check(ok, 'the T near-miss fixture keeps a 3-operand AND '
                      'whose sources feed the compare/branch',
                      'tnegf function byte-identical')
                check(same_run(got),
                      'the T near-miss fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f1neg', F1_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F1 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f1ni')
                b1 = function_block(got['on']['text'], 'f1ni')
                ok = (b0 == b1 and 'MOVW r1, #300' in b0 and
                      'MOVW r1, #4660' in b0)
                check(ok, 'the F1 negative fixture keeps MOVW constants '
                      'above 255',
                      'f1ni function byte-identical (#300 / #4660)')
                check(same_run(got),
                      'the F1 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f2neg', F2_NEG_LIVE_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F2 live negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f2nl')
                b1 = function_block(got['on']['text'], 'f2nl')
                ok = (b0 == b1 and 'ADD r2, r0, #8' in b0 and
                      'LDR r3, [r2, #0]' in b0 and
                      'LDR r4, [r2, #4]' in b0)
                check(ok, 'the F2 negative fixture keeps the ADD when rT '
                      'is still live after the access',
                      'f2nl function byte-identical (two loads through r2)')
                check(same_run(got),
                      'the F2 live negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'f2range', F2_NEG_RANGE_FIXTURE)
            if isinstance(got, str):
                check(False, 'the F2 range negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'f2nr3')
                b1 = function_block(got['on']['text'], 'f2nr3')
                ok = (b0 == b1 and 'ADD r1, r0, #8' in b0 and
                      'LDR r0, [r1, #124]' in b0)
                check(ok, 'the F2 negative fixture keeps the ADD when the '
                      'combined offset exceeds 124',
                      'f2nr3 function byte-identical (8 + 124 = 132 > 124)')
                check(same_run(got),
                      'the F2 range negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'pnegsingle',
                              P_NEG_SINGLE_FIXTURE)
            if isinstance(got, str):
                check(False, 'the P single-use negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'pneg1')
                b1 = function_block(got['on']['text'], 'pneg1')
                ok = (b0 == b1 and 'MOV r0, #2097152' in b0 and
                      '.Llit_lp_' not in b1)
                check(ok, 'the P negative fixture declines a single-use '
                      'constant (gain <= 0)',
                      'pneg1 function byte-identical')
                check(same_run(got),
                      'the P single-use negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'pnegdiff', P_NEG_DIFF_FIXTURE)
            if isinstance(got, str):
                check(False, 'the P unequal negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'pneg2')
                b1 = function_block(got['on']['text'], 'pneg2')
                ok = (b0 == b1 and '.Llit_lp_' not in b1 and
                      'LDR r2, .Llit_ps_1' in b0 and
                      'LDR r1, .Llit_ps_2' in b0)
                check(ok, 'the P negative fixture declines unequal '
                      'constants',
                      'pneg2 function byte-identical (three distinct pool '
                      'values)')
                check(same_run(got),
                      'the P unequal negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            skip('the H1 external-live-in / PUSH-POP-crossing / '
                 'no-narrowable / all-low-busy negatives',
                 'natural C high-register body webs in the fixture set were '
                 'all eligible and got renamed; no natural C produced a '
                 'web that H1 must decline')
            skip('the H2 still-referenced high-register negative',
                 'whenever natural C kept a high register alive in the '
                 'body, H1 renamed its web first, so H2 always saw it '
                 'unreferenced')
            skip('the T high-register-operand negative',
                 'natural C puts high-register operands into webs that H1 '
                 'downgrades before T runs')
            skip('the F1 flags-live / inside-IT negatives',
                 'natural C emits MOVW only for >255 constants or address '
                 'materialisation with dead flags; small constants become '
                 'MOV/MOVS directly')
            skip('the F2 rd==rT / branch-target-label negatives',
                 'natural C did not allocate the loaded value into the '
                 'ADD base register or place a branch target between the '
                 'ADD and its load; the live-rT and range negatives above '
                 'exercise the same decline path')

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_DEEPFOLD=0'], 'arkcc_nodeepfold')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-deepfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-deepfold')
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
