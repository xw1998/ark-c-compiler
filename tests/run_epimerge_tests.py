#!/usr/bin/env python3
"""Gate for -fopt-epimerge (S188, docs/S188EPIMERGE.md).

`-fopt-epimerge` is a text-layer pass over one function's finished Thumb
assembly, run after `-fopt-cmphoist` and before `-fopt-cbz-prune`.  Four
conservative rules run in a fixed order E -> T -> R -> S:

  E  tail merge: a function whose >=2 `POP {..., pc}` returns carry the
     identical register list and the identical tail shape (all `POP` directly
     preceded by the same `ADD sp, sp, #k`, or none) keeps the last return as
     shared tail `.Lepi_<fn>:`; every earlier site whose tail width is >= 4 B
     becomes `B .Lepi_<fn>` (the `ADD`, when present, is folded away with the
     pop).  Width-2 sites are left alone, so no site grows.
  T  tail-call fold: a single-call wrapper
     `PUSH {regs, lr}; setup; BL target; POP {regs, pc}` (no labels inside,
     setup only pure r0..r3 immediate ops or MOV/MOVW/MOVT into non-saved
     r0..r12) drops the PUSH/POP and turns `BL target` into `B target`;
     wrapper and target functions both stay.
  R  zero-compare fold: a 4 B `SUB/ADD rD, rA, rB; CMP rD, #0; BEQ|BNE label`
     becomes `SUBS/ADDS rD, rA, rB; BEQ|BNE label` when both successors
     overwrite the full flag set (CMP/CMN/TST/TEQ or ADDS/SUBS) or return
     before any flag read.
  S  self-copy delete: drop `MOV rD, rD`.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S187 ON arm
     (LT.BASE_ARGS + -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
     -fopt-cmphoist) are byte-identical in -c code bytes and -S text with and
     without `-fno-opt-epimerge`; the off totals are the pinned S217 figures
     6,102 instructions / 15,692 code bytes / 238,231 text bytes (the off
     arm carries the S217 cmphoist stage-H r12 reuse, MOVW r12, #1120).
  2. WHAT IT IS WORTH.  With `-fopt-epimerge` the corpus moves to
     6,043 instructions / 15,396 code bytes / 236,440 text bytes (-296 B,
     -1.89%); no unit grows; exactly 10 units change code bytes (11 change
     text) and every changed unit keeps its function set.  -296 B clears the
     frozen 200 B admission bar, and the switch still ships opt-in, off by
     default.  15,396 B is 1.1060x armcc's 13,920 B (still not beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-function
     normalized diffs classify every changed block as one of E_plain (25),
     E_add (21), T (8), R (19), S (4) or the paired `.Lepi_<fn>:` label (12);
     nothing else moves.  All 95 units keep the same function and label set
     up to `.Lcf`/`.Llit` normalization; every `.Lepi_<fn>` branch resolves to
     a label inside a function of the same unit; the ON pool words are a
     subset of the OFF pool words.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures covering E, T, R and
     S return the same value, the same 512-byte SRAM snapshot and the same
     sp in both arms; the on arm's code is never larger.
  5. IT DECLINES WHEN IT MUST.  Fixtures where the E tail is only 2 B wide,
     where the R branch is BGE on a 16-bit low-register SUB, and where the T
     wrapper has two calls, a label, or a saved-register store keep the
     function block byte-identical in both arms and return the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_EPIMERGE=0
     refuses `-fopt-epimerge` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_epimerge_tests.py [path-to-arkcc]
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

FLAG = '-fopt-epimerge'
NOFLAG = '-fno-opt-epimerge'

# OFF arm = S187 ON arm.
BASE_ARGS = LT.BASE_ARGS + ['-fopt-lowtmp', '-fopt-boolbr',
                            '-fopt-reg16', '-fopt-reg16b', '-fopt-cmphoist']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6102, 15692, 238231)
# With -fopt-epimerge.
ON_PIN = (6043, 15396, 236440)
# Frozen admission bar; S188 clears it and still ships opt-in, off by default.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 11060          # round(on * 10000 / 13920) = 1.1060x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':   (960, 924),
    'stm32f4xx_hal_dma.c':      (2040, 2032),
    'stm32f4xx_hal_dma_ex.c':   (2696, 2568),
    'stm32f4xx_hal_exti.c':     (596, 592),
    'stm32f4xx_hal_flash_ex.c': (1104, 1100),
    'stm32f4xx_hal_pwr_ex.c':   (372, 364),
    'stm32f4xx_hal_rcc.c':      (2256, 2168),
    'stm32f4xx_hal_rcc_ex.c':   (1068, 1056),
    'stm32f4xx_it.c':           (24, 20),
    'stm32f4xx_ll_utils.c':     (932, 928)
}
# Units whose -S text changes, with their (off, on) text byte lengths.
TEXT_CHANGED = {
    'stm32f4xx_hal_cortex.c':   (14952, 14736),
    'stm32f4xx_hal_dma.c':      (28859, 28811),
    'stm32f4xx_hal_dma_ex.c':   (48604, 47703),
    'stm32f4xx_hal_exti.c':     (8559, 8627),
    'stm32f4xx_hal_flash.c':    (13792, 13805),
    'stm32f4xx_hal_flash_ex.c': (15116, 15109),
    'stm32f4xx_hal_pwr_ex.c':   (7003, 7086),
    'stm32f4xx_hal_rcc.c':      (29158, 28396),
    'stm32f4xx_hal_rcc_ex.c':   (13728, 13779),
    'stm32f4xx_it.c':           (1797, 1761),
    'stm32f4xx_ll_utils.c':     (13360, 13324)
}
# Per-unit rule tally; total: E_plain 25, E_add 21, lepi 12, R 19, S 4, T 8.
SHAPE_PINS = {
    'stm32f4xx_it.c':            {'T': 1},
    'stm32f4xx_hal_cortex.c':    {'T': 6},
    'stm32f4xx_hal_dma.c':       {'S': 1, 'E_plain': 4, 'lepi': 1},
    'stm32f4xx_hal_dma_ex.c':    {'E_plain': 1, 'E_add': 3, 'lepi': 2,
                                  'R': 19},
    'stm32f4xx_hal_exti.c':      {'E_plain': 2, 'lepi': 2},
    'stm32f4xx_hal_flash.c':     {'E_plain': 1, 'lepi': 1},
    'stm32f4xx_hal_flash_ex.c':  {'E_add': 1, 'lepi': 1},
    'stm32f4xx_hal_pwr_ex.c':    {'E_plain': 4, 'lepi': 1},
    'stm32f4xx_hal_rcc.c':       {'E_add': 17, 'E_plain': 7, 'lepi': 2,
                                  'S': 2},
    'stm32f4xx_hal_rcc_ex.c':    {'E_plain': 6, 'lepi': 2},
    'stm32f4xx_ll_utils.c':      {'T': 1},
}
SHAPE_TOTAL = {'E_plain': 25, 'E_add': 21, 'lepi': 12, 'R': 19, 'S': 3,
               'T': 8}

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
LIT_RE = re.compile(r'\.Llit_\S+')
PUSH_RE = re.compile(r'^PUSH \{(.*)\}$')
POP_PC_RE = re.compile(r'^POP \{.*pc.*\}$')
MOVE_SELF_RE = re.compile(r'^MOV (r\d+), \1$')
WORD_RE = re.compile(r'^\s*\.word\s+(\S+)\s*$')

# --- fixtures --------------------------------------------------------------

E_POS_FIXTURE = r"""
typedef unsigned u32;
volatile u32 g_tmp;
__attribute__((noinline)) u32 ext(u32 x){ return x + 5u; }
__attribute__((noinline)) u32 f(u32 x, u32 y, u32 z){
  u32 a = ext(x) + y, b = ext(y) + x, c = ext(z) ^ a;
  if (x == 1) return a + b + c;
  if (x == 2) return a * 3 + b + c;
  if (y == 3) return a + ext(b) + c;
  if (z == 4) return b - a + c;
  if (x + y == 5) return a ^ b ^ c;
  return a + b ^ c;
}
int main(void){
  u32 t = 0, i;
  for (i = 0; i < 8; i++) t += f(i, i + 2, i * 2 + 1);
  g_tmp = t;
  return (int)(t & 0x7f);
}
"""

E_NEG_FIXTURE = r"""
typedef unsigned u32;
volatile u32 g_tmp;
__attribute__((noinline)) u32 ext(u32 x){ return x + 5u; }
__attribute__((noinline)) u32 g(u32 x){
  u32 a = ext(x);
  if (x == 1) return 5;
  if (x == 2) return a + 7;
  if (x == 3) return 9;
  return 11;
}
int main(void){
  u32 t = 0, i;
  for (i = 0; i < 8; i++) t += g(i) + g(i + 7);
  g_tmp = t;
  return (int)(t & 0x7f);
}
"""

S_POS_FIXTURE = r"""
volatile unsigned short tab[8];
volatile unsigned g_tmp;
unsigned f(unsigned i){ unsigned v = tab[i]; return v >> (v & 3); }
int main(void){
  unsigned i, t = 0;
  for (i = 0; i < 8; i++) tab[i] = (unsigned short)(i * 37 + 5);
  for (i = 0; i < 8; i++) t += f(i);
  g_tmp = t;
  return (int)(t & 0x7f);
}
"""

R_POS_FIXTURE = r"""
typedef unsigned u32;
volatile u32 g_tmp;
#define IDX(x) \
(((x) == 0x40026010u) ? 0x20u : \
 ((x) == 0x40026410u) ? 0x20u : \
 ((x) == 0x40026070u) ? 0x20u : \
 ((x) == 0x40026470u) ? 0x20u : \
 ((x) == 0x40026018u) ? 0x08u : \
 ((x) == 0x40026418u) ? 0x08u : \
 ((x) == 0x40026078u) ? 0x08u : \
 ((x) == 0x40026478u) ? 0x08u : \
 ((x) == 0x40026020u) ? 0x04u : \
 ((x) == 0x40026420u) ? 0x04u : \
 ((x) == 0x40026080u) ? 0x04u : \
 ((x) == 0x40026480u) ? 0x04u : 0x10u)
__attribute__((noinline)) u32 pick(u32 x){
  u32 a = IDX(x);
  u32 b = IDX(x) + x;
  return a + b;
}
__attribute__((noinline)) u32 inner(u32 x){
  u32 a = IDX(x);
  u32 b = IDX(x) + x;
  return a + b;
}
int main(void){
  const u32 vals[6] = {0x40026010u, 0x40026470u, 0x40026078u,
                       0x40026480u, 0x12345678u, 0x40026018u};
  u32 t = 0; int i;
  for (i = 0; i < 6; i++)
    t = t * 31 + pick(vals[i]) + inner(vals[i] ^ 4u);
  g_tmp = t;
  return (int)(t & 0x7f);
}
"""

R_NEG_FIXTURE = r"""
typedef unsigned u32;
volatile u32 g_tmp;
__attribute__((noinline)) u32 f(u32 a, u32 b){
  int d = (int)a - (int)b;
  if (d < 0) return 7;
  return 9;
}
int main(void){
  u32 t = 0, i;
  for (i = 1; i < 10; i++) t += f(i, 5) + f(5, i);
  g_tmp = t;
  return (int)(t & 0x7f);
}
"""

T_MAIN_FIXTURE = r"""
extern void target(void);
volatile unsigned side;
__attribute__((noinline)) void wrap3(void){ target(); }
__attribute__((noinline)) void wrap2(void){ target(); target(); }
__attribute__((noinline)) void wrap_save(unsigned a){
  side = a; target(); side += a;
}
__attribute__((noinline)) void wrap_lab(unsigned x){
  if (x) { target(); } else { target(); }
}
int main(void){
  side = 0; wrap3(); wrap2(); wrap_save(3); wrap_lab(1);
  return (int)(side & 0x7f);
}
"""

T_TARGET_FIXTURE = r"""
volatile unsigned target_side;
void target(void){ target_side++; }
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

def is_gpr_list(s, tok_ok, tok_bad):
    regs = [x.strip() for x in s.split(',') if x.strip()]
    return tok_ok in regs and tok_bad not in regs, regs

def classify_function(name, off, on):
    """Classify one function's normalized diff into the frozen rule buckets."""
    a = norm_lines(off)
    b = norm_lines(on)
    if a and a[0] == name + ':':
        a = a[1:]
    if b and b[0] == name + ':':
        b = b[1:]
    c = Counter()
    if a == b:
        return c
    # T: wrapper PUSH {..., lr} ... BL target / POP {..., pc} -> ... B target.
    if len(a) >= 3 and a[0].startswith('PUSH {') and POP_PC_RE.match(a[-1]):
        mp = PUSH_RE.match(a[0])
        pbody = mp.group(1) if mp else ''
        pop_at = a[-1].find('{')
        qbody = a[-1][pop_at + 1:a[-1].rfind('}')]
        okp, ps = is_gpr_list(pbody, 'lr', 'pc')
        okq, qs = is_gpr_list(qbody, 'pc', 'lr')
        mid = a[1:-1]
        if okp and okq and [x for x in ps if x != 'lr'] == \
                [x for x in qs if x != 'pc'] and mid and \
                mid[-1].startswith('BL ') and len(b) == len(mid) and \
                b[:-1] == mid[:-1] and b[-1].startswith('B ') and \
                b[-1][2:] == mid[-1][3:]:
            c['T'] += 1
            return c
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        A, B = a[i1:i2], b[j1:j2]
        if len(A) == 1 and len(B) == 0 and MOVE_SELF_RE.match(A[0]):
            c['S'] += 1
            continue
        if len(B) == 1 and B[0].startswith('B .Lepi_'):
            if len(A) == 1 and POP_PC_RE.match(A[0]):
                c['E_plain'] += 1
                continue
            if len(A) == 2 and A[0].startswith('ADD sp, sp, #') and \
                    POP_PC_RE.match(A[1]):
                c['E_add'] += 1
                continue
        if len(A) == 0 and len(B) == 1 and B[0].startswith('.Lepi_') and \
                B[0].endswith(':'):
            c['lepi'] += 1
            continue
        if len(A) == 2 and len(B) == 1:
            pa, pb = A[0].split(), B[0].split()
            if len(pa) == 4 and len(pb) == 4 and \
                    pa[0] in ('SUB', 'ADD') and pb[0] in ('SUBS', 'ADDS') and \
                    pa[1:] == pb[1:] and \
                    A[1] == 'CMP %s, #0' % pa[1].rstrip(','):
                c['R'] += 1
                continue
        c['OTHER'] += 1
        c['_detail'] = 'OTHER %s %r -> %r' % (tag, A[:4], B[:4])
    return c

def labels_of(text):
    out = set()
    for ln in text.splitlines():
        s = ln.strip()
        if not s.endswith(':'):
            continue
        s = s[:-1]
        if s.startswith('.Llit') or s.startswith('.Lepi_'):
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
        for k in ('E_plain', 'E_add', 'lepi', 'R', 'S', 'T'):
            tot[k] += c.get(k, 0)
    # Every .Lepi_ branch resolves inside a real function and is paired.
    branches = [ln.strip()[2:] for ln in on_text.splitlines()
                if ln.strip().startswith('B .Lepi_')]
    lepis = [ln.strip()[:-1] for ln in on_text.splitlines()
             if ln.strip().startswith('.Lepi_') and ln.strip().endswith(':')]
    fn_tail = dict((x[8:], x) for x in lepis)
    if len(lepis) != len(set(lepis)):
        bad.append('duplicate .Lepi label')
    for lb in lepis:
        f = lb[6:]
        if f not in fo:
            bad.append('.Lepi label not a function: %s' % lb)
    for br in branches:
        if br not in lepis:
            bad.append('unresolved tail branch: %s' % br)
    if len(branches) != tot['E_plain'] + tot['E_add']:
        bad.append('Lepi branch count %d != E sites %d' %
                   (len(branches), tot['E_plain'] + tot['E_add']))
    if len(lepis) != tot['lepi']:
        bad.append('Lepi label count %d != lepi %d' %
                   (len(lepis), tot['lepi']))
    if labels_of(off_text) != labels_of(on_text):
        bad.append('label set changed outside .Lepi_/.Lcf/.Llit')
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

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        flags = BASE_ARGS + extra
        txt, err = H.build_asm(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        obj = os.path.join(work, name + '_' + tag + '.o')
        cmd = [arkcc] + list(H.ASM_ARM) + list(H.COMMON) + \
            ['-c', '-o', obj, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + list(flags)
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
            img, err = H.build_image(arkcc, work, src, flags, name + '_' + tag)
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

    work = tempfile.mkdtemp(prefix='arkcc_epimerge_')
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
        check(not diff, 'off is off: -fno-opt-epimerge is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-epimerge text is identical',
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
        check(saved == SAVED_PIN, 'the switch saves the pinned 296 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR, 'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.1060x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 10 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '10 units, total -296 B')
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
              'every changed unit matches the frozen S188 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'E/T/R/S + .Lepi only, every other line identical')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the pre-registered rule counts fire',
              'E_plain=%d E_add=%d T=%d R=%d S=%d lepi=%d' %
              (tot['E_plain'], tot['E_add'], tot['T'], tot['R'], tot['S'],
               tot['lepi']))

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'epos', E_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the E positive fixture builds', got)
            else:
                t1 = got['on']['text']
                ok = ('B .Lepi_f' in t1 and '.Lepi_f:' in t1 and
                      len(got['on']['code']) < len(got['off']['code']))
                check(ok, 'the E positive fixture merges identical returns',
                      'code %d -> %d bytes, .Lepi_f tail' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the E positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'eneg', E_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the E width-2 negative fixture builds', got)
            else:
                check(got['off']['text'] == got['on']['text'] and
                      got['off']['code'] == got['on']['code'],
                      'the E width-2 negative fixture is untouched',
                      '16-bit POP tail left byte-identical')
                check(same_run(got),
                      'the E width-2 negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'rpos', R_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R positive fixture builds', got)
            else:
                moved = (got['off']['text'].count('SUB r7, r8, r6') >
                         got['on']['text'].count('SUB r7, r8, r6') and
                         'SUBS r7, r8, r6' in got['on']['text'] and
                         got['off']['text'].count('CMP r7, #0') >
                         got['on']['text'].count('CMP r7, #0'))
                check(moved and len(got['on']['code']) <
                      len(got['off']['code']),
                      'the R positive fixture folds wide SUB/CMP #0/BEQ',
                      'code %d -> %d bytes, SUBS replaces SUB+CMP' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the R positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'rneg', R_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the R negative fixture builds', got)
            else:
                has_bge = ('    SUB r2, r0, r1' in got['off']['text'] and
                           '    CMP r2, #0' in got['off']['text'] and
                           '    BGE ' in got['off']['text'])
                check(has_bge and got['off']['text'] == got['on']['text'] and
                      got['off']['code'] == got['on']['code'],
                      'the R negative fixture (BGE, 16-bit low-sub) is '
                      'untouched', 'SUB/CMP #0/BGE kept byte-identical')
                check(same_run(got),
                      'the R negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'spos', S_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the S positive fixture builds', got)
            else:
                check(got['on']['text'].count('MOV r0, r0') <
                      got['off']['text'].count('MOV r0, r0') and
                      len(got['on']['code']) < len(got['off']['code']),
                      'the S positive fixture deletes the self-copy',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the S positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # T: two translation units linked into one image.
            msrc = os.path.join(work, 'tmain.c')
            tsrc = os.path.join(work, 'ttgt.c')
            with open(msrc, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + T_MAIN_FIXTURE)
            with open(tsrc, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(T_TARGET_FIXTURE)
            t_res, t_err = {}, None
            flags_base = [arkcc] + list(H.ASM_ARM) + list(H.COMMON)
            for inc in H.INC_DIRS:
                flags_base += ['-I', inc]
            flags_base += list(H.BASE)
            for tag, extra in (('off', []), ('on', [FLAG])):
                flags = flags_base + BASE_ARGS + extra
                mo = os.path.join(work, 'tmain_' + tag + '.o')
                to = os.path.join(work, 'ttgt_' + tag + '.o')
                img = os.path.join(work, 'timg_' + tag + '.bin')
                rc, log = run(flags + ['-c', '--vector-table', '--reloc-data',
                                       '-o', mo, msrc], work)
                if rc != 0:
                    t_err = 'main %s: %s' % (tag, log.strip()[:100])
                    break
                rc, log = run(flags + ['-c', '--reloc-data', '-o', to, tsrc],
                              work)
                if rc != 0:
                    t_err = 'target %s: %s' % (tag, log.strip()[:100])
                    break
                rc, log = run([arkcc, '-link', mo, to, '--vector-table',
                               '--reloc-data', '-o', img], work)
                if rc != 0:
                    t_err = 'link %s: %s' % (tag, log.strip()[:100])
                    break
                txt, err = H.build_asm(arkcc, work, msrc, BASE_ARGS + extra,
                                       'tasm_' + tag)
                if err:
                    t_err = 'asm %s: %s' % (tag, err)
                    break
                st, val, sp, snap, det = L.run_image_sp(
                    open(img, 'rb').read(), snap_len=0x200)
                if st != 'returned':
                    t_err = 'run %s: %s %s' % (tag, st, det)
                    break
                t_res[tag] = {'text': txt, 'val': val, 'sp': sp, 'snap': snap}
            if t_err or len(t_res) != 2:
                check(False, 'the T wrapper link fixture builds', t_err or '')
            else:
                b0 = function_block(t_res['off']['text'], 'wrap3')
                b1 = function_block(t_res['on']['text'], 'wrap3')
                ok = ('BL target' in b0 and 'PUSH' in b0 and 'POP' in b0 and
                      'B target' in b1 and 'BL target' not in b1 and
                      'PUSH' not in b1 and 'POP' not in b1)
                check(ok, 'the T positive fixture folds the wrapper to B',
                      'PUSH/BL/POP -> B target')
                negatives = ('wrap2', 'wrap_save', 'wrap_lab')
                same = all(function_block(t_res['off']['text'], fn) ==
                           function_block(t_res['on']['text'], fn)
                           for fn in negatives)
                check(same, 'the T negative wrappers are untouched',
                      'two calls / store + call / label inside')
                check(t_res['off']['val'] == t_res['on']['val'] and
                      t_res['off']['snap'] == t_res['on']['snap'] and
                      t_res['off']['sp'] == t_res['on']['sp'],
                      'the T positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      t_res['on']['val'])

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_EPIMERGE=0'], 'arkcc_noepimerge')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-epimerge by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts -fno-opt-epimerge')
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
