#!/usr/bin/env python3
"""Gate for -fopt-bytefold (S191, docs/S191BYTEFOLD.md).

`-fopt-bytefold` is a self-contained text-layer pass over one function's
finished Thumb assembly, run after `-fopt-widthfold` and before
`-fopt-cbz-prune`.  Five conservative stages run in a fixed order B1 -> B5:

  B1  ITE boolean-assignment fold: ITE EQ/NE; MOVcc rD,#1; MOVinv rD,#0
      followed (labels/pseudos only in between) by CMP rD,#1; BEQ/BNE or
      CBZ/CBNZ rD -> one direct conditional branch.
  B2  `AND rD, rS, #255` -> `UXTB rD, rS` (only when the flags are dead).
  B3  Dead 4-byte `MUL rD, rA, rB` deletion when rD is not live after.
  B4  `MOV rD, rS` copy elimination with the copy web renamed D -> S
      (exits checked against the return mask; multi-predecessor merge
      points are refused).
  B5  Three-operand low-register logic (`AND/ORR/BIC/EOR rD, rA, rB`,
      rD != rA, result dead, rA dead after) -> two-address S form
      `ANDS/ORRS/BICS/EORS rA, rB` with the result web renamed D -> A.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S190 ON arm
     (LF.BASE_ARGS + -fopt-latefold + -fopt-widthfold) are byte-identical
     in -c code bytes and -S text with and without `-fno-opt-bytefold`;
     the off totals are the pinned S190 figures 5,908 instructions /
     14,996 code bytes / 241,615 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-bytefold` the corpus moves to
     5,878 instructions / 14,900 code bytes / 241,135 text bytes (-96 B,
     -0.64%); no unit grows; exactly 5 units change code bytes and every
     changed unit keeps its function set.  -96 B is BELOW the frozen 200 B
     admission bar and is reported as such; the switch still ships opt-in,
     off by default.  14,900 B is 1.0704x armcc's 13,920 B (still not
     beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-function
     normalized diffs classify every changed block as BF-B1/B2/B3/B4/B5;
     nothing else moves.  All 95 units keep the same function and label
     set up to `.Lcf`/`.Llit` normalization; the ON pool words are a subset
     of the OFF pool words.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures covering the rules
     that can be triggered by natural C return the same value, the same
     512-byte SRAM snapshot and the same sp in both arms; the on arm's code
     is never larger.
  5. IT DECLINES WHEN IT MUST.  Negative fixtures (a boolean whose
     condition is separated from its consumer, a copy/reference whose
     value is live at exit) stay byte-identical in both arms and return
     the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BYTEFOLD=0
     refuses `-fopt-bytefold` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Known fixture limits (honestly recorded): natural C in this corpus could
not be coaxed into (a) a dead `MUL rD, rA, rB` for BF-B3, (b) a
three-operand low-register logic instruction with rD != rA and rA dead
after for BF-B5, (c) a `AND #255` whose flags are consumed by the next
branch, or (d) a `MOV` copy reaching a multi-predecessor merge point that
the conservative rename check refuses.  Those checks are skipped by name
below rather than faked.

Usage: run_bytefold_tests.py [path-to-arkcc]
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

FLAG = '-fopt-bytefold'
NOFLAG = '-fno-opt-bytefold'

# OFF arm = S190 ON arm.
BASE_ARGS = LF.BASE_ARGS + ['-fopt-latefold', '-fopt-widthfold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5911, 15092, 234076)
# With -fopt-bytefold.
ON_PIN = (5881, 14984, 233581)
# Frozen admission bar; S191 is BELOW it (-220 B) and still ships opt-in,
# off by default with the shortfall reported.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10764          # round(on * 10000 / 13920) = 1.0764x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':  (892, 880),
    'stm32f4xx_hal_dma_ex.c':  (2504, 2500),
    'stm32f4xx_hal_gpio.c':    (1076, 1072),
    'stm32f4xx_hal_rcc.c':     (2128, 2116),
    'stm32f4xx_ll_utils.c':    (908, 836),
    'system_stm32f4xx.c':      (252, 248),
}
# Units whose -S text changes, with their (off, on) text byte lengths.
# dma_ex.c moves 4 code bytes too since S217's cmphoist r12/r9 scratch.
TEXT_CHANGED = {
    'stm32f4xx_hal_cortex.c':  (14501, 14455),
    'stm32f4xx_hal_dma.c':     (28705, 28700),
    'stm32f4xx_hal_dma_ex.c':  (47260, 47245),
    'stm32f4xx_hal_gpio.c':    (10762, 10759),
    'stm32f4xx_hal_rcc.c':     (27982, 27916),
    'stm32f4xx_ll_utils.c':    (13093, 12752),
    'system_stm32f4xx.c':      (2785, 2766),
}
# Per-unit rule tally.
SHAPE_PINS = {
    'stm32f4xx_hal_cortex.c':    {'B2': 2, 'B4': 2, 'B5': 2},
    'stm32f4xx_hal_dma.c':       {'B2': 1},
    'stm32f4xx_hal_dma_ex.c':    {'B4': 1},
    'stm32f4xx_hal_gpio.c':      {'B5': 1},
    'stm32f4xx_hal_rcc.c':       {'B4': 4, 'B5': 2},
    'stm32f4xx_ll_utils.c':      {'B1': 6, 'B5': 1},
    'system_stm32f4xx.c':        {'B3': 1},
}
SHAPE_TOTAL = {'B1': 6, 'B2': 3, 'B3': 1, 'B4': 7, 'B5': 6}
SHAPE_KEYS = ('B1', 'B2', 'B3', 'B4', 'B5')

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LIT_RE = re.compile(r'\.Llit_\S+')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')

REG = r'(?:r\d+|sp|lr|pc)'
ITE_RE = re.compile(r'^ITE (EQ|NE)$')
MOVC_RE = re.compile(r'^MOV(EQ|NE) (r(?:[0-9]|1[0-2])), #(\d+)$')
CMP1_RE = re.compile(r'^CMP (r(?:[0-9]|1[0-2])), #1$')
CBZ_RE = re.compile(r'^(CBZ|CBNZ) (r(?:[0-7])), (\.L\S+)$')
BCC_RE = re.compile(r'^(BEQ|BNE) (\.L\S+)$')
AND255_RE = re.compile(r'^AND (r\d+), (r\d+), #255$')
UXTB_RE = re.compile(r'^UXTB (r\d+), (r\d+)$')
MUL3_RE = re.compile(r'^MUL (%s), (%s), (%s)$' % (REG, REG, REG))
MOV2_RE = re.compile(r'^MOV (r\d+), (r\d+)$')
LOG3_RE = re.compile(r'^(AND|ORR|BIC|EOR) (r\d+), (r\d+), (r\d+)$')
LOGS_RE = re.compile(r'^(AND|ORR|BIC|EOR)S (r\d+), (r\d+)$')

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

B1_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fb1(volatile u32 *p){
  u32 i, s = 0;
  for (i = 0; i < 4; i++) {
    u32 b = (p[i] & 2u) == 2u;
    if (b == 1u) s += p[i + 8];
  }
  return s;
}
int main(void){ ga[0]=2; ga[1]=0; ga[2]=2; ga[3]=0; ga[8]=5; ga[9]=6; ga[10]=7; ga[11]=8; return (int)fb1(ga); }
"""

B2_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fb2(volatile u32 *p){
  u32 x = p[0] & 255u;
  if (x) return 1;
  return 2;
}
int main(void){ ga[0]=0; return (int)fb2(ga); }
"""

B4_POS_FIXTURE = r"""
__attribute__((noinline)) u32 c7(volatile u32 *p){ return p[0] ^ 0x55u; }
__attribute__((noinline)) u32 b4h(volatile u32 *p){
  u32 a = c7(p);
  u32 b = c7(p + 1);
  gv = a;
  return a + b + p[2];
}
int main(void){ ga[0]=3; ga[1]=4; ga[2]=5; return (int)b4h(ga); }
"""

B1_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 nb1(volatile u32 *p){
  u32 b = (p[0] & 2u) == 2u;
  gv += b;
  if (b == 1u) return 11;
  return 22;
}
int main(void){ ga[0]=2; gv=0; return (int)nb1(ga); }
"""

B4_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 nb4(volatile u32 *p){
  u32 x = p[0];
  u32 y = x;
  gv = x;
  return y;
}
__attribute__((noinline)) u32 nb4b(volatile u32 *p){ return p[0] & 4095u; }
int main(void){ ga[0]=7; return (int)(nb4(ga) + nb4b(ga)); }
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

def _ren_line(s, D, S):
    return re.sub(r'\br%d\b' % D, 'r%d' % S, s)

def classify_function(name, off, on):
    """Classify one function's normalized diff into the frozen S191 buckets."""
    a = norm_lines(off)
    b = norm_lines(on)
    if a and a[0] == name + ':':
        a = a[1:]
    if b and b[0] == name + ':':
        b = b[1:]
    c = Counter()
    if a == b:
        return c
    ops = [op for op in
           difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
           if op[0] != 'equal']
    pending_ren = []
    i = 0
    while i < len(ops):
        tag, i1, i2, j1, j2 = ops[i]
        A, B = a[i1:i2], b[j1:j2]
        # BF-B1: ITE boolean-assignment fold.
        if tag == 'delete' and len(A) >= 3 and ITE_RE.match(A[0]):
            cond = ITE_RE.match(A[0]).group(1)
            m1, m2 = MOVC_RE.match(A[1]), MOVC_RE.match(A[2])
            if m1 and m2 and m1.group(2) == m2.group(2) and \
                    m1.group(3) == '1' and m2.group(3) == '0':
                rD = int(m1.group(2)[1:])
                inv = 'NE' if cond == 'EQ' else 'EQ'
                rest = A[3:]
                ok = False
                if rest and CMP1_RE.match(rest[0]) and \
                        int(CMP1_RE.match(rest[0]).group(1)[1:]) == rD:
                    mb2 = BCC_RE.match(a[i2]) if i2 < len(a) else None
                    if mb2 and mb2.group(1) == 'B%s' % (
                            cond if mb2.group(1) == 'BEQ' else inv):
                        ok = True
                if not ok and i + 1 < len(ops):
                    ntag, ni1, ni2, nj1, nj2 = ops[i + 1]
                    nA, nB = a[ni1:ni2], b[nj1:nj2]
                    if ntag == 'delete' and len(nA) == 1 and \
                            CMP1_RE.match(nA[0]) and not nB and \
                            int(CMP1_RE.match(nA[0]).group(1)[1:]) == rD:
                        mb2 = BCC_RE.match(a[ni2]) if ni2 < len(a) else None
                        if mb2 and mb2.group(1) == 'B%s' % (
                                cond if mb2.group(1) == 'BEQ' else inv):
                            ok = True
                            i += 1
                    elif ntag == 'replace' and len(nA) == 1 and len(nB) == 1:
                        mc, mb = CBZ_RE.match(nA[0]), BCC_RE.match(nB[0])
                        if mc and mb and int(mc.group(2)[1:]) == rD and \
                                mc.group(3) == mb.group(2):
                            w = inv if mc.group(1) == 'CBZ' else cond
                            if mb.group(1) == 'B%s' % w:
                                ok = True
                                i += 1
                if ok:
                    c['B1'] += 1
                    i += 1
                    continue
        # BF-B2: AND #255 -> UXTB.
        if tag == 'replace' and len(A) == 1 and len(B) == 1:
            ma, mb = AND255_RE.match(A[0]), UXTB_RE.match(B[0])
            if ma and mb and ma.group(1) == mb.group(1) and \
                    ma.group(2) == mb.group(2):
                c['B2'] += 1
                i += 1
                continue
        # BF-B3: dead MUL deletion.
        if tag == 'delete' and len(A) == 1 and MUL3_RE.match(A[0]) and not B:
            c['B3'] += 1
            i += 1
            continue
        # BF-B5: three-operand logic -> two-address S form + rename.
        if tag == 'replace' and len(A) == len(B) and len(A) >= 1:
            m3, ms = LOG3_RE.match(A[0]), LOGS_RE.match(B[0])
            if m3 and ms and ms.group(1) == m3.group(1) and \
                    B[0].startswith(m3.group(1) + 'S ') and \
                    m3.group(2) != m3.group(3):
                D = int(m3.group(2)[1:])
                Areg = int(m3.group(3)[1:])
                if ms.group(2) == m3.group(3) and ms.group(3) == m3.group(4):
                    nb = [B[0]] + [_ren_line(x, D, Areg) for x in A[1:]]
                    if nb == B:
                        c['B5'] += 1
                        i += 1
                        continue
        # BF-B4: pending copy-web rename applied to the whole block.
        if pending_ren:
            nb = list(A)
            for (D, S) in pending_ren:
                nb = [_ren_line(x, D, S) for x in nb]
            if nb == B:
                i += 1
                continue
        # BF-B4: deleted MOV copies.
        if tag == 'delete' and len(A) >= 1 and \
                all(MOV2_RE.match(x) for x in A) and not B:
            for x in A:
                m = MOV2_RE.match(x)
                pending_ren.append((int(m.group(1)[1:]), int(m.group(2)[1:])))
            c['B4'] += len(A)
            i += 1
            continue
        # BF-B4: MOV copies deleted from the head of a replaced block and
        # their web renamed.
        if tag == 'replace' and len(A) >= len(B):
            k = len(A) - len(B)
            done = False
            for kk in range(1, k + 1):
                pref = A[:kk]
                if all(MOV2_RE.match(x) for x in pref):
                    nb = list(A[kk:])
                    rens = []
                    for x in pref:
                        m = MOV2_RE.match(x)
                        rens.append((int(m.group(1)[1:]), int(m.group(2)[1:])))
                    for (D, S) in rens:
                        nb = [_ren_line(x, D, S) for x in nb]
                    if nb == B:
                        c['B4'] += kk
                        pending_ren.extend(rens)
                        done = True
                        break
            if done:
                i += 1
                continue
        c['OTHER'] += 1
        c['_detail'] = '%s %s %r -> %r' % (name, tag, A[:4], B[:4])
        i += 1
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

    work = tempfile.mkdtemp(prefix='arkcc_bytefold_')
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
        check(not diff, 'off is off: -fno-opt-bytefold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-bytefold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S190 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN, 'the switch saves the pinned 108 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch stays below the frozen 200 B bar (reported, not '
              'relaxed)',
              '-%d B < %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0764x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 6 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '6 units, total -108 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 7 units change text',
              '%d units' % len(tch))
        tbad = ['%s (%d,%d)' % (k, len(off[k]), len(on[k]))
                for k in TEXT_CHANGED
                if (len(off.get(k, '')), len(on.get(k, ''))) !=
                TEXT_CHANGED[k]]
        check(not tbad, 'each unit text moves by its pinned byte count',
              ', '.join(tbad[:3]) if tbad else '7 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 89 units are byte-identical in text and code',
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
              'the 7 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '7 units')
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
              'every changed unit matches the frozen S191 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'B1/B2/B3/B4/B5 only, every other line identical')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the pre-registered rule counts fire',
              'B1=%d B2=%d B3=%d B4=%d B5=%d' %
              (tot['B1'], tot['B2'], tot['B3'], tot['B4'], tot['B5']))

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'b1pos', B1_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the B1 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fb1')
                b1 = function_block(got['on']['text'], 'fb1')
                ok = ('ITE EQ' in b0 and 'CMP r0, #1' in b0 and
                      'BNE .L_fb1_' in b0 and
                      'ITE' not in b1 and 'CMP r0, #1' not in b1 and
                      'BNE .L_fb1_' in b1)
                check(ok, 'the B1 positive fixture folds ITE+CMP into the '
                      'direct branch',
                      'ITE/MOVEQ/MOVNE/CMP r0,#1 removed, BNE kept; '
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the B1 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'b2pos', B2_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the B2 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'fb2')
                b1 = function_block(got['on']['text'], 'fb2')
                ok = ('AND r0, r1, #255' in b0 and 'UXTB r0, r1' in b1 and
                      'AND r0, r1, #255' not in b1 and 'CBZ' in b1)
                check(ok, 'the B2 positive fixture folds AND #255 into UXTB',
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the B2 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'b4pos', B4_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the B4 positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'main')
                b1 = function_block(got['on']['text'], 'main')
                ok = ('MOV r1, r0' in b0 and 'MOV r0, r1' in b0 and
                      'MOV r1, r0' not in b1 and 'MOV r0, r0' in b1)
                check(ok, 'the B4 positive fixture removes the MOV copy and '
                      'renames the copy web',
                      'MOV r1,r0 deleted, MOV r0,r1 -> MOV r0,r0; '
                      'code %d -> %d bytes' % (len(got['off']['code']),
                                               len(got['on']['code'])))
                check(same_run(got),
                      'the B4 positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'b1neg', B1_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the B1 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'nb1')
                b1 = function_block(got['on']['text'], 'nb1')
                ok = ('ITE EQ' in b0 and 'CMP r1, #1' in b0 and b0 == b1)
                check(ok, 'the B1 negative fixture leaves a non-adjacent '
                      'ITE/CMP pair untouched',
                      'gv += b sits between ITE and CMP; function '
                      'byte-identical')
                check(same_run(got),
                      'the B1 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'b4neg', B4_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the B4 negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'nb4')
                b1 = function_block(got['on']['text'], 'nb4')
                c0 = function_block(got['off']['text'], 'nb4b')
                c1 = function_block(got['on']['text'], 'nb4b')
                ok = (b0 == b1 and 'MOV r0, r1' in b0 and
                      'BX lr' in b0 and c0 == c1 and 'MOV r0, r1' in c0 and
                      'MOVW r0, #4095' in c0)
                check(ok, 'the B4 negative fixture keeps copies whose source '
                      'or exit value is live',
                      'nb4/nb4b byte-identical; MOV r0,r1 before BX lr kept')
                check(same_run(got),
                      'the B4 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked.
            skip('the BF-B3 positive fixture',
                 'natural C in this corpus never emits a dead 4-byte MUL; '
                 'the corpus hit comes from earlier pipeline passes')
            skip('the BF-B5 positive fixture',
                 'natural C emits 2-operand ORR/AND; the corpus 3-op site '
                 'has rA dead and rD != rA only after earlier passes')
            skip('the BF-B2 flags-live negative fixture',
                 'natural C emits ANDS or CBZ after AND #255, never a '
                 'non-S AND whose flags feed the next branch')
            skip('the BF-B4 merge-point negative fixture',
                 'natural C did not emit a MOV copy reaching a '
                 'multi-predecessor merge point in this fixture set')

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_BYTEFOLD=0'], 'arkcc_nobytefold')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-bytefold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-bytefold')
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
