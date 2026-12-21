#!/usr/bin/env python3
"""Gate for -fopt-trimfold (S202, docs/S202TRIMFOLD.md).

`-fopt-trimfold` is the S202 TU-level text pass over the finished Thumb
assembly, run after `-fopt-lastfold`.  It reuses the S200 TlfFn/TlfItem
model (parsed items, CFG, exact register/flag liveness, actual width) and
applies four structural/data-flow rules in a fixed phase order:

  T3  result forwarding   `OP rD, ...` ; `MOV rS, rD` -> `OP rS, ...`
      when rD dies after the MOV and the MOV is not a branch target;
  T2  copy forwarding     `MOV rD, rS` ; y(rD) -> y(rS) when rD dies;
  T1  logical chain merge adjacent `ORR/AND/BIC/EOR rD, rD, #imm` chains
      on the same destination become one equivalent instruction;
  T4  leaf frame elim     drop the redundant PUSH/POP frame of leaf
      functions (no BL/BLX/BX/PUSH/POP in the body), renaming saved
      r4-r7 to free low registers r0-r3.

Every rewrite keeps the line count of the function (rewritten lines are
blanked or re-emitted in place); labels, directives and functions stay
byte-exact, and a function with an out-of-function branch or whose labels
are reached from another function is skipped whole (the S202 correctness
guard for tail-merged shared tails).  The pass is off unless
`-fopt-trimfold` is given.

What this gate pins (the frozen S202 admission numbers, docs/S202TRIMFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S201 ON arm (TA.BASE_ARGS +
     -fopt-tailfold + -fopt-lastfold) are byte-identical in -c code bytes
     and -S text with and without `-fno-opt-trimfold`; the off totals are
     the pinned S201 ON figures 5,175 instructions / 12,692 code bytes /
     228,272 text bytes.
  2. WHAT IT IS WORTH.  With -fopt-trimfold the corpus moves to 5,156
     instructions / 12,644 code bytes / 227,814 text bytes (-48 B,
     -0.3782%); no unit grows; 7 units change code bytes and 8 units
     change text (main.c changes text only, alignment absorbs its bytes).
     Every unit keeps its function set, label set and raw label lines.
     The switch saves 48 B, 152 B SHORT of the frozen 200 B admission bar:
     the bar is NOT relaxed and the switch stays opt-in and off by
     default.  12,644 B is 0.9083x armcc's 13,920 B (1,276 B below).
  3. TEXT SHAPE (as recorded in S202TRIMFOLD.md section 5).  Pinned tallies
     are T4 = 14, T1 = 4 chains, T3 = 1 site, T2 = 0.  The classifier
     accepts only those four rewrites on changed lines and rejects any
     other hunk.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover:
       full pipeline: T1 positive (logical guard chain), T4 positive
         (leaf loop), T4 negatives (non-leaf call via function pointer,
         PUSH containing argument registers r0-r3, not enough free low
         registers), T1 negative (masks that cannot merge into one
         encodable immediate);
       minimal pipeline: T3 positive (Reset_Handler result move), T2
         positive (copy forward), T3/T2 negative (destination still live);
     both arms return the same value, sp and 512-byte SRAM snapshot, and
     the on arm's code is never larger.  Unreachable negatives are
     recorded by name rather than faked.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_TRIMFOLD=0
     refuses `-fopt-trimfold` by name (C3900U), still accepts
     `-fno-opt-trimfold`, and writes the same text and object as the full
     build when no trimfold flag is given.

Usage: run_trimfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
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
import run_tailfold_tests as TA
import run_lastfold_tests as LF

FLAG = '-fopt-trimfold'
NOFLAG = '-fno-opt-trimfold'

# OFF arm = S201 ON arm (S200 ON + -fopt-tailfold + -fopt-lastfold).
BASE_ARGS = TA.BASE_ARGS + [TA.FLAG, LF.FLAG]

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5175, 12692, 228272)
# With -fopt-trimfold.
ON_PIN = (5156, 12644, 227814)
# Frozen admission bar; S202 saves 48 B, 152 B short (reported, not relaxed).
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9083           # round(on * 10000 / 13920) = 0.9083x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':         (820, 804),
    'stm32f4xx_hal_dma.c':            (1900, 1896),
    'stm32f4xx_hal_flash.c':          (828, 824),
    'stm32f4xx_hal_flash_ex.c':       (1000, 992),
    'stm32f4xx_hal_pwr.c':            (392, 388),
    'stm32f4xx_hal_rcc_ex.c':         (928, 920),
    'stm32f4xx_ll_utils.c':           (728, 724),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'main.c':                         (2259, 2242,
        '783a672a007b03d7a2b4f3709931cbccb5fa5e29a8d0c5340b211546b82a59b7',
        'ba584403ed3c3c0af3cfc76d8cfea5430b6a8892437c44b9f3b4c3997ea8fb47'),
    'stm32f4xx_hal_cortex.c':         (14199, 14038,
        '4bf433be9847dfd94876982712b50aefeb2297339c88293ddcd7048a54e698f4',
        'e6d3a1f121ffbef45dd0777c48ee1c8b019122a6241f538bce3bde6bd7230d6d'),
    'stm32f4xx_hal_dma.c':            (28155, 28117,
        'e0de47f2ed894dbe65c0ae9ba5ad49e8afc6904582133c59f89eb293ffe5fb68',
        '2dc2f37c59a3985d77cf5f9219df32048992d707da24b9d5263f5b7c279acd64'),
    'stm32f4xx_hal_flash.c':          (13029, 13009,
        '8aa70e0d2ab85916c011672ac5234c226058f2641fb977614d264f408d1b5cd7',
        '76bae06f5230ba09aa7295f7d430c242eae6e86d61bdd9a321e1ea997104621a'),
    'stm32f4xx_hal_flash_ex.c':       (14690, 14648,
        '7737fdf8d60b06daa8d90c44c25b3e96b91616ea48f8b625b65d10a03710a67d',
        'd2cb670d3d7f8589c913ea9c5527b1f4987be87b88200bde7fa4015fb809ed44'),
    'stm32f4xx_hal_pwr.c':            (7302, 7254,
        '0a446b304073863f719cb2e16c9ed36201c1a634623939bf9353fc9b854af114',
        'b49ce60b53f5a9ddd72d76914740a0d1f632d646db1a54241e7ab5280b7bf3f6'),
    'stm32f4xx_hal_rcc_ex.c':         (12641, 12581,
        'b70905b197f5e088c1700d6f6f1a8fad288eb42c7b67c641c16fa80c15dab4b1',
        '964b640f7bd86db5893f5b3beffea692e2358124ad3c6d2e595c0a3326bac941'),
    'stm32f4xx_ll_utils.c':           (12451, 12379,
        '33db8763c6ee9170d1ab62b80006a29c601767e14ba1ebab72a52ea4287275e3',
        'f134d54b8b9f8010de1946540439c69bb3b0b451e8604322f5e1d93b6a347a0a'),
}

# Per-unit line-change shape pins (see shape_of below).
SHAPE_PINS = {
    'main.c':                         { 't4': 1 },
    'stm32f4xx_hal_cortex.c':         { 't4': 7 },
    'stm32f4xx_hal_dma.c':            { 't3': 1, 't4': 1 },
    'stm32f4xx_hal_flash.c':          { 't1': 1 },
    'stm32f4xx_hal_flash_ex.c':       { 't1': 2 },
    'stm32f4xx_hal_pwr.c':            { 't4': 2 },
    'stm32f4xx_hal_rcc_ex.c':         { 't4': 1, 't1': 1 },
    'stm32f4xx_ll_utils.c':           { 't4': 2 },
}
SHAPE_TOTAL = { 't1': 4, 't2': 0, 't3': 1, 't4': 14 }

# --- fixtures --------------------------------------------------------------

# T1 positive: ORR/BIC/ORR on the same destination collapses to one
# instruction.  Execution uses a mapped SRAM word instead of an MMIO
# address so the same fixture runs under Unicorn.
T1_POS_FIXTURE = r"""
#define REG (*(volatile u32 *)0x20000100u)
__attribute__((noinline)) void fn_a(void)
{
    REG &= ~768u;
    REG |= 768u;
    REG |= 1u;
}
int main(void)
{
    REG = 3u;
    fn_a();
    return (int)REG;
}
"""

# T1 negative: two ORR masks whose combined immediate is not a Thumb
# modified immediate, so the pass must leave the text untouched.
T1_NEG_FIXTURE = r"""
#define REG (*(volatile u32 *)0x20000100u)
__attribute__((noinline)) void fn_a(void)
{
    REG |= 255u;
    REG |= 0xFF000000u;
}
int main(void)
{
    REG = 0u;
    fn_a();
    return (int)REG;
}
"""

# T4 positive: a leaf loop saves r4-r7 and maps them onto free r0-r3.
T4_POS_FIXTURE = r"""
__attribute__((noinline)) void fn_a(u32 n)
{
    u32 i;
    for (i = 0; i < n; i++) ga[i] = i;
}
int main(void)
{
    fn_a(4u);
    return (int)ga[3];
}
"""

# T4 negative: a leaf-shaped function that calls through a function
# pointer; PUSH still has to save lr for the call, so the frame stays.
T4_NONLEAF_FIXTURE = r"""
static __attribute__((noinline)) u32 ext_impl(u32 x) { return x + 1u; }
static u32 (*volatile fp)(u32) = ext_impl;
__attribute__((noinline)) u32 fn_a(u32 x)
{
    u32 s = 0;
    for (u32 i = 0; i < 3u; i++) s += fp(x + i);
    return s;
}
int main(void)
{
    return (int)fn_a(4u);
}
"""

# T4 negative: the PUSH mask contains argument registers r0-r3, so it is
# not a plain callee-saved leaf frame.
T4_PUSHARGS_FIXTURE = r"""
__attribute__((noinline)) void fn_a(u32 a, u32 b, u32 c, u32 d,
                                    u32 e, u32 f)
{
    u32 t = a;
    u32 u = b;
    u32 v = c;
    ga[0] = t + u + v + d + e + f;
}
int main(void)
{
    fn_a(1u, 2u, 3u, 4u, 5u, 6u);
    return (int)ga[0];
}
"""

# T4 negative: no free low register is left for the saved r4, so the
# leaf frame cannot be eliminated.
T4_NOVAC_FIXTURE = r"""
static volatile u32 ISER[8];
__attribute__((noinline)) void fn_a(u32 irqn)
{
    if (irqn < 32u) ISER[irqn >> 5] |= (1u << (irqn & 31u));
}
int main(void)
{
    fn_a(7u);
    return (int)ISER[0];
}
"""

# T3 positive under the minimal pipeline: Reset_Handler's result move
# `MOV r5, r0 ; ... ; MOV r0, r5` forwards the destination into the first
# move and blanks the second.
T3_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fn_a(volatile u32 *p, u32 a, u32 b, u32 c)
{
    u32 x = p[0] + a;
    u32 y = x + b;
    ga[0] = x;
    return y + x + c;
}
int main(void)
{
    ga[0] = 3u;
    return (int)fn_a(ga, 2u, 4u, 1u);
}
"""

# T2 positive under the minimal pipeline: `MOV r0, r5` is blanked and the
# following add reads r5 directly.
T2_POS_FIXTURE = r"""
__attribute__((noinline)) u32 fn_a(u32 a, u32 b, u32 c, u32 d)
{
    u32 t = a;
    u32 u = b;
    u32 v = c;
    u32 w = d;
    return t + u + v + w;
}
int main(void)
{
    return (int)fn_a(1u, 2u, 3u, 4u);
}
"""

# T3/T2 negative under the minimal pipeline: the copied destination stays
# live, so neither forwarding rule may fire.
T3T2_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 fn_a(u32 a, u32 b, u32 c, u32 d)
{
    u32 t = a + b;
    u32 u = t + c;
    u32 v = u + d;
    ga[0] = t;
    return v + t;
}
int main(void)
{
    return (int)fn_a(1u, 2u, 3u, 4u);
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

RE_MOVSRC = re.compile(
    r'^([A-Z][A-Z0-9.]*)\s+(r(?:1[0-5]|[0-9])),?\s*(.*)$')
RE_MOV2 = re.compile(
    r'^MOV\s+(r(?:1[0-5]|[0-9])),\s*(r(?:1[0-5]|[0-9]))$')
RE_LOG = re.compile(
    r'^(ORR|AND|BIC|EOR)\s+(r[0-7]),\s*(r[0-7]),\s*(#[^\s]+)$')
RE_PUSH = re.compile(r'^PUSH\s+\{([^}]*)\}$')
RE_POP = re.compile(r'^POP\s+\{([^}]*)\}$')
RE_REG = re.compile(r'\b(r(?:1[0-5]|[0-9]))\b')

def norm(line):
    return line.strip()

def raw_labels(text):
    """All label lines as a multiset."""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and (not s.startswith('.') or s.startswith('.L')):
            out.append(s)
    return Counter(out)

def func_ranges(lines):
    """(name, first_line, last_line) per `.type NAME, %function`."""
    out = []
    n = len(lines)
    for i, ln in enumerate(lines):
        m = re.match(r'^\.type\s+([^,\s]+),\s*%function$', ln.strip())
        if not m:
            continue
        name = m.group(1)
        j = i + 1
        while j < n and not lines[j].strip().startswith('.size ' + name + ','):
            j += 1
        out.append((name, i, min(j, n - 1)))
    return out

def parse_imm(tok):
    if not tok or not tok.startswith('#'):
        return None
    try:
        return int(tok[1:], 0)
    except ValueError:
        return None

def enc_imm12(v):
    v &= 0xFFFFFFFF
    rot = 0
    while rot < 32:
        r = v if rot == 0 else \
            ((v << rot) | (v >> (32 - rot))) & 0xFFFFFFFF
        if r < 256:
            return True
        rot += 2
    return False

def merge_chain(ops, imms, is_eor):
    """Acceptable merged (mnemonic, immediate) pairs for a T1 chain."""
    out = []
    if is_eor:
        X = 0
        for v in imms:
            X ^= v
        if X != 0 and enc_imm12(X):
            out.append(('EOR', X))
        return out
    A, O = 0xFFFFFFFF, 0
    for k, im in zip(ops, imms):
        if k == 0:
            A2, O2 = 0xFFFFFFFF, im
        elif k == 1:
            A2, O2 = im, 0
        else:
            A2, O2 = (~im) & 0xFFFFFFFF, 0
        O = (O & A2) | O2
        A = A & A2
    if O == 0:
        if A != 0xFFFFFFFF:
            if enc_imm12(A):
                out.append(('AND', A))
            elif enc_imm12((~A) & 0xFFFFFFFF):
                out.append(('BIC', (~A) & 0xFFFFFFFF))
    elif (A | O) == 0xFFFFFFFF:
        if enc_imm12(O):
            out.append(('ORR', O))
    return out

def is_directive(line):
    s = norm(line)
    return s == '' or (s.startswith('.') and not s.endswith(':'))

def next_changed(changed, i, off, on):
    """First changed line after i when only unchanged directives sit between."""
    for j in changed:
        if j <= i:
            continue
        if all(is_directive(off[k]) for k in range(i + 1, j)):
            return j
        return None
    return None

def classify_fn(off, on, lo, hi):
    """Return Counter of T1-T4 rules that explain a function's diff.

    Every rule preserves the line count; anything that does not match one
    of the four recorded rewrites raises AssertionError.
    """
    C = Counter()
    changed = [i for i in range(lo, hi + 1) if off[i] != on[i]]
    if not changed:
        return C

    def try_t4():
        push_i = None
        for i in changed:
            m = RE_PUSH.match(norm(off[i]))
            if m and norm(on[i]) == '':
                regs = [x.strip() for x in m.group(1).split(',')]
                if ('lr' in regs and len(set(regs)) == len(regs) and
                        all(x == 'lr' or x in ('r4', 'r5', 'r6', 'r7')
                            for x in regs)):
                    push_i = i
                    break
        if push_i is None:
            return None
        pro = [x.strip() for x in
               RE_PUSH.match(norm(off[push_i])).group(1).split(',')]
        saved = set(int(x[1:]) for x in pro if x != 'lr')
        rename, inverse = {}, {}
        pop_i = None
        for i in changed:
            if i == push_i:
                continue
            so, sn = norm(off[i]), norm(on[i])
            mo = RE_POP.match(so)
            if mo and sn == 'BX lr':
                regs = [x.strip() for x in mo.group(1).split(',')]
                if ('pc' in regs and len(set(regs)) == len(regs) and
                        all(x == 'pc' or x in ['r%d' % s for s in saved]
                            for x in regs)):
                    pop_i = i
                    continue
            to = [m.group(1) for m in RE_REG.finditer(so)]
            tn = [m.group(1) for m in RE_REG.finditer(sn)]
            if RE_REG.sub('@', so) != RE_REG.sub('@', sn) or len(to) != len(tn):
                return None
            if not to:
                return None
            anychg = False
            for ro, rn in zip(to, tn):
                ro_i = int(ro[1:])
                rn_i = int(rn[1:])
                if ro == rn:
                    if ro_i in saved:
                        return None
                    continue
                if ro_i not in saved or rn_i > 3:
                    return None
                if ro in rename and rename[ro] != rn:
                    return None
                if rn in inverse and inverse[rn] != ro:
                    return None
                rename[ro] = rn
                inverse[rn] = ro
                anychg = True
            if not anychg:
                return None
        for i in range(lo, hi + 1):
            if i == push_i:
                continue
            if pop_i is not None and i == pop_i:
                if norm(on[i]) != 'BX lr':
                    return None
                continue
            pred = norm(off[i])
            for ro, rn in rename.items():
                pred = re.sub(r'\b%s\b' % ro, rn, pred)
            if pred != norm(on[i]):
                return None
        return (push_i, pop_i)

    if try_t4():
        return Counter({'t4': 1})

    used = set()
    for i in changed:
        if i in used:
            continue
        so, sn = norm(off[i]), norm(on[i])
        j = next_changed(changed, i, off, on)
        # T3: rewritten destination and a blanked `MOV rS, rD`.
        if j is not None and norm(on[j]) == '':
            ym = RE_MOV2.match(norm(off[j]))
            xo = RE_MOVSRC.match(so)
            xn = RE_MOVSRC.match(sn)
            if (ym and xo and xn and xo.group(1) == xn.group(1) and
                    xo.group(3) == xn.group(3) and
                    ym.group(1) == xn.group(2) and
                    ym.group(2) == xo.group(2) and
                    xo.group(2) != xn.group(2)):
                C['t3'] += 1
                used.add(i)
                used.add(j)
                continue
        # T2: blanked `MOV rD, rS`, next item reads rS instead of rD.
        if sn == '':
            mm = RE_MOV2.match(so)
            if mm and j is not None and norm(on[j]) != '':
                rd, rs = mm.group(1), mm.group(2)
                pred = re.sub(r'\b%s\b' % rd, rs, norm(off[j]))
                if pred == norm(on[j]) and pred != norm(off[j]):
                    C['t2'] += 1
                    used.add(i)
                    used.add(j)
                    continue
        # T1: logical chain merged into the first instruction.
        mo = RE_LOG.match(so)
        mn_ = RE_LOG.match(sn)
        if (mo and mn_ and mo.group(2) == mo.group(3) and
                mn_.group(2) == mn_.group(3) and
                mo.group(2) == mn_.group(2)):
            rD = mo.group(2)
            kmap = {'ORR': 0, 'AND': 1, 'BIC': 2, 'EOR': 3}
            k0 = kmap[mo.group(1)]
            is_eor = (k0 == 3)
            ops = [k0]
            imms = [parse_imm(mo.group(4))]
            idxs = [i]
            cur = i
            while True:
                jj = next_changed(changed, cur, off, on)
                if jj is None or norm(on[jj]) != '':
                    break
                mj = RE_LOG.match(norm(off[jj]))
                if not mj or mj.group(2) != rD or mj.group(3) != rD:
                    break
                kk = kmap[mj.group(1)]
                if (kk == 3) != is_eor:
                    break
                v = parse_imm(mj.group(4))
                if v is None:
                    break
                ops.append(kk)
                imms.append(v)
                idxs.append(jj)
                cur = jj
            if len(ops) >= 2 and all(x is not None for x in imms):
                mn_op, mn_imm = mn_.group(1), parse_imm(mn_.group(4))
                exp = merge_chain(ops, imms, is_eor)
                if mn_imm is not None and (mn_op, mn_imm) in exp:
                    C['t1'] += 1
                    used.update(idxs)
                    continue
        raise AssertionError('unclassified change at %d: %r -> %r' %
                             (i, so, sn))
    if len(used) != len(changed):
        raise AssertionError('not all changed lines consumed')
    return C

def shape_of(off_text, on_text):
    """Line-aligned classifier for the S202 ON/OFF diff."""
    a = off_text.splitlines()
    b = on_text.splitlines()
    bad = []
    C = Counter()
    if len(a) != len(b):
        return C, ['line count %d -> %d' % (len(a), len(b))]
    covered = set()
    for name, lo, hi in func_ranges(a):
        ch = [i for i in range(lo, hi + 1) if a[i] != b[i]]
        if not ch:
            continue
        covered.update(ch)
        try:
            C.update(classify_fn(a, b, lo, hi))
        except AssertionError as exc:
            bad.append('%s: %s' % (name, exc))
    un = [i for i in range(len(a))
          if a[i] != b[i] and i not in covered]
    if un:
        bad.append('changes outside functions: %s' % un[:5])
    return C, bad

def build_code_bytes(arkcc, work, flags, tag, units):
    return MF.build_code_bytes(arkcc, work, flags, tag, units)

def build_one_full(arkcc, work, tag, idx, src, flags):
    return MF.build_one_full(arkcc, work, tag, idx, src, flags)

def run_fixture(arkcc, work, name, body, base_flags):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(base_flags) + extra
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

def shape_of_dict(off_text, on_text):
    cnt, bad = shape_of(off_text, on_text)
    return dict((k, cnt[k]) for k in cnt if cnt[k]), bad

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_trimfold_')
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
        check(not diff, 'off is off: -fno-opt-trimfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-trimfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S201 ON total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 48 bytes',
              '-%d bytes (%.4f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch is 152 B short of the frozen 200 B bar (reported, '
              'bar not relaxed; opt-in, off by default)',
              '-%d B < %d B (%d B short)' % (saved, BAR, BAR - saved))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9083x armcc 13,920 B (1,276 B below)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 7 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed units move by their pinned amounts',
              ', '.join(bad[:3]) if bad else '7 units, total -48 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 8 units change text',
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
              'and sha256', ', '.join(tbad[:3]) if tbad else '8 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 87 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in off
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        labdiff = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(not labdiff, 'every unit keeps its label set',
              ', '.join(labdiff) if labdiff else '95 units')
        rawbad = []
        for k in off:
            if raw_labels(off[k]) != raw_labels(on[k]):
                rawbad.append(k)
        check(not rawbad, 'no raw label line is added or removed',
              ', '.join(rawbad) if rawbad else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew,
              'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 3. text shape ------------------------------------------------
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
              '; '.join(build_bad[:3]) if build_bad else '8 units')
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
              'the changed units match the recorded S202 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'T1-T4 rewrites only')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire (T4=14, T1=4, T3=1, '
              'T2=0)',
              ' '.join('%s=%d' % (k, tot[k]) for k in sorted(SHAPE_TOTAL)))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            def pos_fixture(name, label, body, base_flags, want,
                            cbytes=None):
                got = run_fixture(arkcc, work, name, body, base_flags)
                if isinstance(got, str):
                    check(False, 'the %s positive fixture builds' % label, got)
                    return
                shape, bad = shape_of_dict(got['off']['text'],
                                           got['on']['text'])
                okc = True
                if cbytes is not None:
                    okc = (len(got['off']['code']), len(got['on']['code'])) \
                        == cbytes
                check(not bad and shape == want and okc,
                      'the %s positive fixture fires the recorded rules' %
                      label,
                      'shape %r, code %d -> %d bytes' %
                      (shape, len(got['off']['code']),
                       len(got['on']['code'])))
                check(same_run(got),
                      'the %s positive fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            def neg_fixture(name, label, body, base_flags, why):
                got = run_fixture(arkcc, work, name, body, base_flags)
                if isinstance(got, str):
                    check(False, 'the %s negative fixture builds' % label, got)
                    return
                check(got['off']['text'] == got['on']['text'],
                      'the %s negative fixture is byte-identical in text' %
                      label, '%s (text %d chars unchanged)' %
                      (why, len(got['on']['text'])))
                check(same_run(got),
                      'the %s negative fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            pos_fixture('t1_pos', 'T1 (full pipeline)', T1_POS_FIXTURE,
                        BASE_ARGS, {'t1': 1})
            pos_fixture('t4_pos', 'T4 (full pipeline)', T4_POS_FIXTURE,
                        BASE_ARGS, {'t4': 1})
            neg_fixture('t4_nonleaf', 'T4 non-leaf call',
                        T4_NONLEAF_FIXTURE, BASE_ARGS,
                        'function pointer call keeps lr live in PUSH')
            neg_fixture('t4_pushargs', 'T4 PUSH with argument registers',
                        T4_PUSHARGS_FIXTURE, BASE_ARGS,
                        'PUSH mask contains r0-r3, not a callee-saved frame')
            neg_fixture('t4_novac', 'T4 no free low register',
                        T4_NOVAC_FIXTURE, BASE_ARGS,
                        'all r0-r3 stay live, no register to rename r4 to')
            neg_fixture('t1_neg', 'T1 unencodable merge',
                        T1_NEG_FIXTURE, BASE_ARGS,
                        'combined ORR mask 0xFF0000FF is not a modified '
                        'immediate')
            pos_fixture('t3_pos', 'T3 (minimal pipeline)', T3_POS_FIXTURE,
                        [], {'t3': 1})
            pos_fixture('t2_pos', 'T2 (minimal pipeline)', T2_POS_FIXTURE,
                        [], {'t2': 1})
            neg_fixture('t3t2_neg', 'T3/T2 destination still live',
                        T3T2_NEG_FIXTURE, [],
                        'crossing copy remains live after the second add')

            # Fixture gaps, recorded rather than faked.
            for rname, why in (
                ('T2 flags-live / partial-word negative',
                 'a natural-C shape with `MOV rD, rS` directly before a '
                 'flag-setting consumer that the full liveness test keeps '
                 'unchanged was not reached by the fixture set; the '
                 'implementation keeps the lo/n succ guards and the corpus '
                 'has T2 = 0 sites'),
                ('T3 branch-target negative',
                 'making the `MOV rS, rD` the target of a branch from plain '
                 'C requires control flow that this pipeline tail-merges '
                 'or moves; the implementation keeps the is_target guard '
                 'and the corpus T3 site is not a target'),
                ('T2/T3 exact cross-function shared-tail guard',
                 'the corpus hit that guard during S202 development (a '
                 'tail-merged shared tail read the forwarded register); '
                 'natural-C fixtures for it are not reachable once the '
                 'shared-tail pass shapes the control flow, so the guard '
                 'is verified by the pinned corpus run instead'),
            ):
                skip('the %s' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_TRIMFOLD=0'], 'arkcc_notrimfold')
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
                  'the cropped build refuses -fopt-trimfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-trimfold')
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
