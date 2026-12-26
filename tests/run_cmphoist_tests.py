#!/usr/bin/env python3
"""Gate for -fopt-cmphoist (S187, docs/S187CMPHOIST.md).

`-fopt-cmphoist` is a text-layer pass over one function's finished Thumb
assembly, run after `-fopt-reg16b` and before `-fopt-cbz-prune`.  Two
conservative stages run in a fixed order (N, then H):

  N  normalize a compare chain on one low register rD: a chain of adjacent
     `CMP rD,#k / BEQ|BNE` pairs in the same basic block (>=2 sites, first
     immediate 1..255, later immediates >= the first, labels between a
     branch and the next compare unreferenced, rD dead at every branch
     target and at the chain's fallthrough) becomes `SUBS rD,rD,#k1` at the
     first site and `CMP rD,#(k-k1)` at the later sites;
  H  hoist a frequently compared wide immediate into an idle callee-saved
     register: in a function whose first instruction is the single frame
     `PUSH {..., lr}`, whose returns are all `POP {..., pc}`, and which has
     no IT*/BX/BLX/pc-writing non-POP, 4 B `CMP rD,#k` sites (rD low,
     0 <= k <= 65535) are grouped by constant; constants with benefit
     2c-4 > 0 are selected greedily (c descending, k ascending) into idle
     r4..r11 registers (already saved-and-unused, or absent and addable to
     the frame without growing PUSH/POP width).  Selected sites become
     `CMP rD, rX` (2 B); `MOVW rX, #k` is inserted after the frame PUSH.
     S217 adds r12 as a last-resort scratch: it is used only when the
     function never names r12/ip anywhere, every hoisted site lies after
     the last call (the MOVW is placed right after that call; a function
     with no call places it after the frame PUSH), and no branch crosses
     the insertion point (a branch from after it must not target at or
     before it, and a branch from at or before it must not target inside
     the hoisted range).  r12 is caller-saved, so the frame is unchanged.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S186 ON arm
     (LT.BASE_ARGS + -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b)
     are byte-identical in -c code bytes and -S text with and without
     `-fno-opt-cmphoist`; the off totals are the pinned post-S209 figures
     6,100 instructions / 15,920 code bytes / 238,299 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-cmphoist` the corpus moves to
     6,102 instructions / 15,692 code bytes / 238,231 text bytes (-228 B,
     -1.43%); no unit grows; only stm32f4xx_hal_dma_ex.c changes
     (2,924 -> 2,696 B, -228 B) and every changed unit keeps its function
     set.  -228 B clears the frozen 200 B admission bar, and the switch
     still ships opt-in, off by default.  15,692 B is 1.1273x armcc's
     13,920 B (still not beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Three units change
     text (two of them only by N chains that keep the same code bytes:
     system_stm32f4xx.c 1 chain, stm32f4xx_hal_dma.c 3 chains,
     stm32f4xx_hal_dma_ex.c 19 chains + H).  Every changed region is one of:
     an N first-site `CMP rD,#k -> SUBS rD,rD,#k` (23 sites), an N
     later-site immediate shift `CMP rD,#k -> CMP rD,#(k-k1)` (30 sites), an
     H hoisted site `CMP rD,#k -> CMP rD, rX` (116 sites: r11 59, r12 57),
     the frame PUSH replaced by PUSH+MOVW r11+MOVW r12 (1 PUSH, 2 inserted
     MOVW), the four POP-pc lists extended with r11, or two literal-load
     label rewrites `.Llit_ps_n -> .Llit_3_0_m` whose pool words hold the
     same value (the pool-sharing pass keeps a direct reference on the new
     layout).  Every other line, function name and label definition is
     byte-identical.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures that fire N and H
     return the same value, the same 512-byte SRAM snapshot and the same
     sp in both arms; the on arm's code is smaller.
  5. IT DECLINES WHEN IT MUST.  Fixtures where the chain value stays live,
     the first immediate is >255, the chain holds a non-BEQ/BNE branch or a
     referenced label, the function returns via BX, the constant benefit is
     <=0, no callee-saved register is idle, or the function already names
     r12 (so r12 is not a free scratch) keep the function block
     byte-identical in both arms and return the same answer.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_CMPHOIST=0
     refuses `-fopt-cmphoist` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_cmphoist_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_lowtmp_tests as LT

FLAG = '-fopt-cmphoist'
NOFLAG = '-fno-opt-cmphoist'

# OFF arm = S186 ON arm.
BASE_ARGS = LT.BASE_ARGS + ['-fopt-lowtmp', '-fopt-boolbr',
                            '-fopt-reg16', '-fopt-reg16b']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6100, 15920, 238299)
# With -fopt-cmphoist.
ON_PIN = (6102, 15692, 238231)
# Frozen admission bar; S187 clears it and still ships opt-in, off by default.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 11273          # round(on * 10000 / 13920) = 1.1273x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma_ex.c':  (2924, 2696),
}
# Units whose -S text changes, with their (N first-site, N shift-site) pins.
TEXT_CHANGED = {
    'system_stm32f4xx.c':     (1, 1),
    'stm32f4xx_hal_dma.c':    (3, 11),
    'stm32f4xx_hal_dma_ex.c': (19, 18),
}

# Text shape pins across the changed units.
N_FIRST_PIN = 23           # CMP rD,#k -> SUBS rD,rD,#k
N_SHIFT_PIN = 30           # CMP rD,#k -> CMP rD,#(k-k1)
H_R10_PIN = 0              # r10 is now a live literal base in dma_ex
H_R11_PIN = 59             # callee-saved hoist
H_R12_PIN = 57             # S217 r12 scratch hoist
MOVW_PIN = 2               # inserted MOVW r11,#1024 + MOVW r12,#1120
PUSHPOP_PIN = 5            # 1 extended PUSH + 4 extended POP-pc
LDR_PIN = 2                # .Llit_ps_n -> .Llit_3_0_m (same pool value)

SUBS_RE = re.compile(r'^SUBS (r[0-7]), (r[0-7]), #(\d+)$')
CMP_IMM_RE = re.compile(r'^CMP (r[0-7]), #(\d+)$')
CMP_REG_RE = re.compile(r'^CMP (r[0-7]), (r([0-9]+))$')
MOVW_RE = re.compile(r'^MOVW (r([0-9]+)), #(\d+)$')
PUSH_RE = re.compile(r'^(PUSH|POP) \{(.*)\}$')
LDR_LIT_RE = re.compile(r'^LDR (r[0-9]+), (\.Llit_\w+)$')
REG_RE = re.compile(r'\br(\d+)\b')

# --- fixtures --------------------------------------------------------------

POS_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 side;
volatile u32 mem[8];
__attribute__((noinline)) u32 bump(u32 x){ return x + 1; }
__attribute__((noinline)) u32 hit(u32 x){
  u32 r = 0;
  if (x == 48 || x == 1072 || x == 144 || x == 1024 || x == 1120 || x == 1168)
    r = 7;
  side += r;
  return r;
}
__attribute__((noinline)) u32 many(u32 a, u32 b){
  u32 r = bump(a);
  if (a == 1024) r += bump(1);
  if (b == 1024) r += bump(2);
  if (a == 1072) r += bump(3);
  if (b == 1072) r += bump(4);
  if (a == 1024) r += bump(5);
  if (b == 1024) r += bump(6);
  if (a == 1120) r += bump(7);
  if (b == 1120) r += bump(8);
  if (a == 1024) r += bump(9);
  if (b == 1168) r += bump(10);
  side = r;
  return r;
}
__attribute__((noinline)) u32 two(u32 a, u32 b){
  u32 v3=a+3, v4=a+4, v5=a+5, v6=a+6, v7=a+7, v8=a+8, v9=a+9;
  u32 r = 0;
  if (a == 1024) r += 1;
  if (b == 1120) r += 2;
  if (a == 1024) r += 3;
  if (b == 1120) r += 4;
  if (a == 1024) r += 5;
  if (b == 1120) r += 6;
  if (a == 1024) r += 7;
  if (b == 1120) r += 8;
  if (a == 1024) r += 9;
  if (b == 1120) r += 10;
  if (a == 1024) r += 11;
  if (b == 1120) r += 12;
  return r + v3 + v4 + v5 + v6 + v7 + v8 + v9;
}
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 8; k++) mem[k] = k + 1;
  side = 3;
  for (k = 0; k < 6; k++)
    t += hit(k == 2 ? 1072 : k * 9 + 40) + many(k + 1000, k + 1022) +
         two(k == 1 ? 1024 : k + 1020, k == 2 ? 1120 : k + 1024) + side;
  return (int)((t + side) & 0x7f);
}
"""

NEG_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 side;
__attribute__((noinline)) u32 bump(u32 x){ return x + 1; }
__attribute__((noinline)) u32 live_d(u32 x){
  u32 r = 0;
  if (x == 48 || x == 1072 || x == 144) r = 1;
  side += r;
  return r + x + side;
}
__attribute__((noinline)) u32 k1big(u32 x){
  u32 r = 0;
  if (x == 1072 || x == 144 || x == 1168) r = 2;
  side += r;
  return r;
}
__attribute__((noinline)) u32 mixcond(u32 x){
  u32 r = 0;
  if (x == 48 || x < 200 || x == 1024 || x == 1120) r = 5;
  side += r;
  return r;
}
__attribute__((noinline)) u32 midref(u32 x, u32 y){
  u32 r = 0;
  if (x == 48 && y == 1) goto common;
  if (x == 1072) { r = 1; }
  if (x == 144) { r = 2; goto common; }
  r += 3;
common:
  side += r;
  return r;
}
__attribute__((noinline)) u32 bxshape(u32 a, u32 b){
  u32 r = 0;
  if (a == 1024) r += 1;
  if (b == 1024) r += 2;
  if (a == 1024) r += 3;
  if (b == 1024) r += 4;
  if (a == 1024) r += 5;
  if (b == 1024) r += 6;
  side = r;
  return r;
}
__attribute__((noinline)) u32 lowprofit(u32 a, u32 b){
  u32 r = bump(a);
  if (a == 1024) r += bump(1);
  if (b == 1024) r += bump(2);
  side = r;
  return r;
}
__attribute__((noinline)) u32 r12used(u32 a, u32 b){
  u32 v3=a+3, v4=a+4, v5=a+5, v6=a+6, v7=a+7, v8=a+8, v9=a+9, v10=a+10;
  u32 r = 0;
  if (a == 1024) r += 1;
  if (b == 1120) r += 2;
  if (a == 1024) r += 3;
  if (b == 1120) r += 4;
  if (a == 1024) r += 5;
  if (b == 1120) r += 6;
  if (a == 1024) r += 7;
  if (b == 1120) r += 8;
  if (a == 1024) r += 9;
  if (b == 1120) r += 10;
  if (a == 1024) r += 11;
  if (b == 1120) r += 12;
  side = r;
  return r + v3 + v4 + v5 + v6 + v7 + v8 + v9 + v10;
}
__attribute__((noinline)) u32 rec(u32 n){ return n ? rec(n - 1) + 1 : 0; }
__attribute__((noinline)) u32 latecall(u32 a, u32 b){
  u32 v3=a+3, v4=a+4, v5=a+5, v6=a+6, v7=a+7, v8=a+8, v9=a+9;
  u32 r = b;
  if (a == 1024) r += 1;
  if (a == 1024) r += 2;
  if (a == 1024) r += 3;
  if (a == 1024) r += 4;
  if (a == 1024) r += 5;
  if (a == 1024) r += 6;
  r += rec(r & 3);
  side = r;
  return r + v3 + v4 + v5 + v6 + v7 + v8 + v9;
}
int main(void){
  u32 k, t = 0;
  side = 3;
  for (k = 0; k < 6; k++)
    t += live_d(k == 1 ? 48 : k + 100) + k1big(k == 2 ? 144 : k + 1030) +
         mixcond(k == 2 ? 48 : k == 3 ? 144 : k + 1015) +
         midref(k == 1 ? 48 : k * 700 + 372, k == 1 ? 1 : k) +
         bxshape(k + 1020, k + 1024) + lowprofit(k + 1020, k + 1024) +
         r12used(k == 1 ? 1024 : k + 1020, k == 2 ? 1120 : k + 1024) +
         latecall(k + 1020, k + 3) + side;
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

def labels_of(text):
    return [ln.strip() for ln in text.splitlines()
            if ln.strip().endswith(':') and not ln.startswith(' ')]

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

def lit_words(text):
    """Map each .Llit_* pool label to the .word line that follows it."""
    lines = text.splitlines()
    d = {}
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith('.Llit_') and s.endswith(':') and i + 1 < len(lines):
            d[s[:-1]] = lines[i + 1].strip()
    return d

def reglist(s):
    return [x.strip() for x in s.split(',') if x.strip()]

def list_insert_before(lst, tok, newreg):
    out = list(lst)
    if tok not in out:
        return None
    out.insert(out.index(tok), newreg)
    return out

def classify_1to1(x, y, cnt, movw_of, state):
    """Classify one 1:1 changed line; return an error string or None."""
    so, sn = x.strip(), y.strip()
    # N first site: CMP rD,#k -> SUBS rD,rD,#k; sets the chain shift k.
    mo, mn = CMP_IMM_RE.match(so), SUBS_RE.match(sn)
    if mo and mn:
        if mn.group(1) == mo.group(1) and mn.group(2) == mo.group(1) and \
                mn.group(3) == mo.group(2) and 1 <= int(mo.group(2)) <= 255:
            cnt['N_FIRST'] += 1
            state['shift'] = int(mo.group(2))
            return None
    # N later site: CMP rD,#k -> CMP rD,#(k-k1), k1 from the chain's SUBS.
    mo, mn = CMP_IMM_RE.match(so), CMP_IMM_RE.match(sn)
    if mo and mn:
        k0, k1 = int(mo.group(2)), int(mn.group(2))
        if mo.group(1) == mn.group(1) and k1 >= 1 and \
                state.get('shift') and k1 == k0 - state['shift']:
            cnt['N_SHIFT'] += 1
            return None
    # H site: CMP rD,#k -> CMP rD, rX (resident constant C, k in {C, C+48}).
    mo = CMP_IMM_RE.match(so)
    mn = CMP_REG_RE.match(sn)
    if mo and mn:
        rx = int(mn.group(3))
        if mo.group(1) == mn.group(1) and rx in movw_of:
            c = movw_of[rx]
            ok = int(mo.group(2)) == c or (
                state.get('shift') and
                int(mo.group(2)) == c + state['shift'])
            if ok:
                cnt['H_R%d' % rx] = cnt.get('H_R%d' % rx, 0) + 1
                return None
    # Frame PUSH / POP-pc list extended with one new callee-saved register.
    mo, mn = PUSH_RE.match(so), PUSH_RE.match(sn)
    if mo and mn and mo.group(1) == mn.group(1):
        op, np = reglist(mo.group(2)), reglist(mn.group(2))
        tok = 'lr' if mo.group(1) == 'PUSH' else 'pc'
        added = [r for r in np if r not in op]
        if len(np) == len(op) + 1 and len(added) == 1 and \
                added[0].startswith('r') and added[0][1:].isdigit():
            regno = int(added[0][1:])
            exp = list_insert_before(op, tok, added[0])
            if exp is not None and np == exp and 4 <= regno <= 11:
                if mo.group(1) == 'PUSH':
                    cnt['PUSH'] += 1
                else:
                    cnt['POP'] += 1
                return None
    # Pool-share label rewrite: same LDR, same register in both arms.
    mo, mn = LDR_LIT_RE.match(so), LDR_LIT_RE.match(sn)
    if mo and mn and mo.group(1) == mn.group(1) and mo.group(2) != mn.group(2):
        cnt['LDR'] += 1
        return None
    return 'unexpected change: %r -> %r' % (so, sn)

def check_shape(off_text, on_text):
    """Verify the textual rewrite against the S187 pre-registration.

    The pass rewrites lines in place; the only line insertions inside a
    function are the MOVW initializers placed right after the frame PUSH
    (callee-saved registers) or right after the last call (S217: r12
    scratch).  Strip those inserted MOVW lines, then the two texts must
    align line for line.
    """
    a = off_text.splitlines()
    b = on_text.splitlines()
    cnt = {'N_FIRST': 0, 'N_SHIFT': 0, 'PUSH': 0, 'POP': 0, 'LDR': 0,
           'MOVW': 0}
    bad = []
    movw_of = {}
    for ln in b:
        m = MOVW_RE.match(ln.strip())
        if m:
            movw_of[int(m.group(2))] = int(m.group(3))
    keep = []
    j = 0
    for i, ln in enumerate(b):
        s = ln.strip()
        if MOVW_RE.match(s) and i > 0:
            prev = b[i - 1].strip()
            # An inserted initializer directly follows the frame PUSH (or a
            # previously inserted initializer); a MOVW already present at the
            # same point in the off text is kept.
            if (prev.startswith('PUSH ') or MOVW_RE.match(prev) or
                    prev.startswith('BL ')) and \
                    not (j < len(a) and a[j].strip() == s):
                cnt['MOVW'] += 1
                continue
        keep.append(ln)
        j += 1
    if len(a) != len(keep):
        return cnt, ['line count changed after stripping MOVW: %d -> %d' %
                     (len(a), len(keep))]
    state = {'shift': 0}
    for ln, (x, y) in enumerate(zip(a, keep), 1):
        if x == y:
            continue
        err = classify_1to1(x, y, cnt, movw_of, state)
        if err:
            bad.append('line %d: %s' % (ln, err))
            break
    if not bad:
        if function_names(off_text) != function_names(on_text):
            bad.append('function set changed')
        if labels_of(off_text) != labels_of(on_text):
            bad.append('label set changed')
        # Pool-label rewrites must keep the same word value.
        wo, wn = lit_words(off_text), lit_words(on_text)
        for x, y in zip(a, keep):
            mo = LDR_LIT_RE.match(x.strip())
            mn = LDR_LIT_RE.match(y.strip())
            if mo and mn and mo.group(2) != mn.group(2):
                if wo.get(mo.group(2)) != wn.get(mn.group(2)):
                    bad.append('literal label rewrite changes the value: '
                               '%s -> %s' % (mo.group(2), mn.group(2)))
                    break
    return cnt, bad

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

    work = tempfile.mkdtemp(prefix='arkcc_cmphoist_')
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
        check(not diff, 'off is off: -fno-opt-cmphoist is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-cmphoist text is identical',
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
        check(saved == SAVED_PIN, 'the switch saves the pinned 228 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch clears the frozen 200 B bar (S217; still opt-in, '
              'off by default)',
              '-%d B >= %d B' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.1273x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 1 unit changes code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '1 unit, total -228 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 3 units change text',
              '%d units' % len(tch))
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 92 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in tch
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '3 units')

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
              'the 3 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '3 units')
        shape_bad = []
        tot = {'N_FIRST': 0, 'N_SHIFT': 0, 'PUSH': 0, 'POP': 0, 'LDR': 0,
               'MOVW': 0}
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = check_shape(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            for k, v in cnt.items():
                tot[k] = tot.get(k, 0) + v
            if (cnt['N_FIRST'], cnt['N_SHIFT']) != TEXT_CHANGED[base]:
                shape_bad.append('%s: N counts %d/%d != pinned %d/%d' %
                                 (base, cnt['N_FIRST'], cnt['N_SHIFT'],
                                  TEXT_CHANGED[base][0], TEXT_CHANGED[base][1]))
        check(not shape_bad,
              'every changed unit matches the frozen S187 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'N SUBS/shift + H cmp-reg + MOVW + PUSH/POP + pool label only')
        check((tot['N_FIRST'], tot['N_SHIFT']) == (N_FIRST_PIN, N_SHIFT_PIN),
              'the pre-registered N site counts fire (23 SUBS, 30 shifts)',
              'N_FIRST=%d N_SHIFT=%d' % (tot['N_FIRST'], tot['N_SHIFT']))
        check((tot.get('H_R10', 0), tot.get('H_R11', 0),
               tot.get('H_R12', 0)) == (H_R10_PIN, H_R11_PIN, H_R12_PIN),
              'the pre-registered H site counts fire (r11 59, r12 57)',
              'r10=%d r11=%d r12=%d' % (tot.get('H_R10', 0),
                                        tot.get('H_R11', 0),
                                        tot.get('H_R12', 0)))
        check((tot['MOVW'], tot['PUSH'], tot['POP'], tot['LDR']) ==
              (MOVW_PIN, 1, 4, LDR_PIN),
              'the pre-registered MOVW/PUSH/POP/LDR counts fire',
              'MOVW=%d PUSH=%d POP=%d LDR=%d' %
              (tot['MOVW'], tot['PUSH'], tot['POP'], tot['LDR']))

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'pos', POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the combined positive fixture builds', got)
            else:
                cnt, bad = check_shape(got['off']['text'],
                                       got['on']['text'])
                check(not bad and cnt['N_FIRST'] > 0 and cnt['N_SHIFT'] > 0
                      and sum(v for k, v in cnt.items()
                              if k.startswith('H_R')) > 0 and
                      cnt.get('H_R12', 0) > 0 and
                      cnt['MOVW'] > 0 and
                      len(got['on']['code']) < len(got['off']['code']),
                      'the positive fixture fires N and H rewrites',
                      'N=%d/%d H=%s MOVW=%d code %d -> %d bytes' %
                      (cnt['N_FIRST'], cnt['N_SHIFT'],
                       {k: v for k, v in cnt.items() if k.startswith('H_R')},
                       cnt['MOVW'], len(got['off']['code']),
                       len(got['on']['code']))
                      if not bad else bad[0])
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])
            got = run_fixture(arkcc, work, 'neg', NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the declining fixture builds', got)
            else:
                blocks = []
                for fn in ('live_d', 'k1big', 'mixcond', 'midref',
                           'bxshape', 'lowprofit', 'r12used', 'latecall'):
                    b0 = function_block(got['off']['text'], fn)
                    b1 = function_block(got['on']['text'], fn)
                    blocks.append((fn, b0, b1))
                same = all(b0 == b1 for _, b0, b1 in blocks)
                check(same,
                      'the declining fixture keeps every negative site '
                      'untouched',
                      'live_d/k1big/mixcond/midref/bxshape/lowprofit/'
                      'r12used/latecall identical')
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the declining fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_CMPHOIST=0'], 'arkcc_nocmphoist')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-cmphoist by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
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
