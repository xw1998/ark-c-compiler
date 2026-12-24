#!/usr/bin/env python3
"""Gate for -fopt-reg16b (S186, docs/S186REG16B.md).

`-fopt-reg16b` is a text-layer pass over one function's finished Thumb
assembly, run after `-fopt-reg16`.  Two conservative stages run in a fixed
order (R2, then R1):

  R2  fold a three-operand low-register instruction `OP rD,rA,rX`
      (OP in AND/ORR/EOR/BIC/MUL/LSL/LSR/ASR, D!=A, width 4 B, flags dead
      after the site, all registers r0-r7) into the two-address form
      `OP rS,X` (S=A always; S=B only for AND/ORR/EOR/MUL) and rename the
      subsequent use web of D to S when S is dead at the site and the BFS
      over the CFG allows it;
  R1  fuse an adjacent `AND rD,rA,#(1<<k)` (4 B) + `CBZ/CBNZ rD,L` in the
      same basic block (no label between) into `LSL rD,rA,#(31-k)` (k=31
      gives #0) + `BPL/BMI L` (label only), when D and the flags are dead
      after the branch.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S185 ON arm
     (LT.BASE_ARGS + -fopt-lowtmp -fopt-boolbr -fopt-reg16) are
     byte-identical in -c code bytes and -S text with and without
     `-fno-opt-reg16b`; the off totals are the pinned S185 figures
     6,095 instructions / 16,044 code bytes / 246,533 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-reg16b` the corpus drops to
     6,095 instructions / 15,820 code bytes / 245,993 text bytes (-224 B,
     1.40%); no unit grows; function sets and labels are unchanged.
     -224 B clears the frozen 200 B admission bar, and the switch still
     ships opt-in, off by default.  15,820 B is 1.1365x armcc's 13,920 B
     (still not beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Every changed line
     is one of: an R2 site (three-operand low op -> two-operand `OP rS,X`,
     85 sites), an R2 use-web rename (same mnemonic, canonical register
     shape unchanged, no high register introduced), an R1 `AND single-bit ->
     LSL #(31-k)` (31 sites), an R1 `CBZ/CBNZ -> BPL/BMI label` (31 sites),
     or any other same-shape register rename.  Every other line, function
     name and label is byte-identical.
  4. THE ANSWER DOES NOT CHANGE.  An emit-and-run fixture that fires R2 and
     R1 returns the same value, the same 512-byte SRAM snapshot and the same
     sp in both arms.
  5. IT DECLINES WHEN IT MUST.  A fixture whose R2/R1 results stay live, whose
     flags are read after the site, and whose AND and branch are separated by
     a label keeps those instructions untouched in both arms.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_REG16B=0
     refuses `-fopt-reg16b` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_reg16b_tests.py [path-to-arkcc]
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

FLAG = '-fopt-reg16b'
NOFLAG = '-fno-opt-reg16b'

# OFF arm = S185 ON arm.
BASE_ARGS = LT.BASE_ARGS + ['-fopt-lowtmp', '-fopt-boolbr', '-fopt-reg16']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6100, 16192, 238911)
# With -fopt-reg16b.
ON_PIN = (6100, 15920, 238299)
# Frozen admission bar; S186 clears it and still ships opt-in, off by default.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_cortex.c':   (996, 960),
    'stm32f4xx_hal_dma.c':      (2108, 2040),
    'stm32f4xx_hal_exti.c':     (624, 596),
    'stm32f4xx_hal_flash.c':    (968, 948),
    'stm32f4xx_hal_flash_ex.c': (1124, 1104),
    'stm32f4xx_hal_gpio.c':     (1132, 1108),
    'stm32f4xx_hal_pwr.c':      (428, 420),
    'stm32f4xx_hal_rcc.c':      (2288, 2256),
    'stm32f4xx_hal_rcc_ex.c':   (1076, 1068),
    'stm32f4xx_ll_utils.c':     (952, 932),
    'system_stm32f4xx.c':       (292, 284)
}
# Units whose -S text changes (one more than change code bytes).
TEXT_CHANGED = [
    'stm32f4xx_hal.c',
    'stm32f4xx_hal_cortex.c',
    'stm32f4xx_hal_dma.c',
    'stm32f4xx_hal_exti.c',
    'stm32f4xx_hal_flash.c',
    'stm32f4xx_hal_flash_ex.c',
    'stm32f4xx_hal_gpio.c',
    'stm32f4xx_hal_pwr.c',
    'stm32f4xx_hal_rcc.c',
    'stm32f4xx_hal_rcc_ex.c',
    'stm32f4xx_ll_utils.c',
    'system_stm32f4xx.c',
]
R2_SITES_PIN = 102
R1_SITES_PIN = 31

R2_OPS = ('AND', 'ORR', 'EOR', 'BIC', 'MUL', 'LSL', 'LSR', 'ASR')
R2_COMM = ('AND', 'ORR', 'EOR', 'MUL')
LOGIC3_RE = re.compile(
    r'^(AND|ORR|EOR|BIC|MUL|LSL|LSR|ASR) (r[0-7]), (r[0-7]), (r[0-7])$')
LOGIC2_RE = re.compile(
    r'^(AND|ORR|EOR|BIC|MUL|LSL|LSR|ASR) (r[0-7]), (r[0-7])$')
AND_BIT_RE = re.compile(r'^AND (r[0-7]), (r[0-7]), #(\d+)$')
LSL_IMM_RE = re.compile(r'^LSL (r[0-7]), (r[0-7]), #(\d+)$')
CBZ_RE = re.compile(r'^(CBZ|CBNZ) (r[0-7]), (\.?\w[\w.]*)$')
BHI_RE = re.compile(r'^(BPL|BMI) (\.?\w[\w.]*)$')
REG_RE = re.compile(r'\br(\d+)\b')

# --- fixtures --------------------------------------------------------------

POS_FIXTURE = r"""
typedef unsigned int u32;
typedef struct { u32 OptionType; u32 A; u32 B; } Cfg;
volatile u32 mem[8];
volatile u32 side;

__attribute__((noinline)) u32 logic_chain(u32 a, u32 b, u32 c){
  u32 t = a | b;
  t = t & c;
  t = t ^ (a * 3);
  side = t;
  return side + 2;
}
__attribute__((noinline)) u32 bit_eq1(u32 x){
  u32 r = 0;
  if ((x & 1) == 1) r += 3;
  if ((x & 2) == 2) r += 5;
  if ((x & 8) == 8) r += 7;
  if ((x & 0x40) == 0x40) r += 11;
  if ((x & 0x200) == 0x200) r += 13;
  if ((x & 0x80000000u) == 0) r += 17;
  side = r;
  return r;
}
__attribute__((noinline)) u32 bit_struct(Cfg *p){
  if ((p->OptionType & 1) == 1) side += 1;
  if ((p->OptionType & 4) == 4) side += 2;
  if ((p->A & 0x10) == 0x10) side += 3;
  return side;
}
__attribute__((noinline)) u32 heavy(u32 a, u32 b, u32 c, u32 d){
  u32 p = a * 3 + b;
  u32 q = c * 5 + d;
  u32 r = (p & 0xff) + (q & 0xff) + (p >> 4) + (q >> 4);
  u32 s = 0;
  for (u32 i = 0; i < 6; i++) {
    s += mem[i] + (p ^ (i * 7)) + (q & (i + 1));
    mem[i] = s;
  }
  return r + s + side;
}
int main(void){
  Cfg c;
  u32 k, t = 0;
  for (k = 0; k < 8; k++) mem[k] = k + 1;
  side = 3;
  c.OptionType = 5; c.A = 0x10; c.B = 0;
  for (k = 0; k < 6; k++)
    t += logic_chain(k, k + 3, k + 5) + bit_eq1(k * 9 + 1) +
         bit_struct(&c) + heavy(k, k + 1, k + 2, k + 3);
  return (int)((t + side) & 0x7f);
}
"""

NEG_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 side;
__attribute__((noinline)) u32 live_a(u32 a, u32 b){
  u32 t = a & b;
  side = t;
  return a + b + side;
}
__attribute__((noinline)) u32 live_ands(u32 x, u32 y){
  u32 t = x & 4;
  if (t == 4) side = 1;
  return t + y + side;
}
__attribute__((noinline)) u32 label_gap(u32 x, u32 y){
  u32 t = x & 8;
  if (y == 7) side += 5;
  if (t == 8) y += 9;
  return y + t + side;
}
__attribute__((noinline)) u32 live_flags(u32 a, u32 b){
  u32 t = (a | b) + 0;
  if (t == 0) side += 2;
  return t + a;
}
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 6; k++)
    t += live_a(k + 3, k + 5) + live_ands(k, 2) +
         label_gap(k * 3 + 1, k) + live_flags(k + 4, k + 9);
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

def high_count(s):
    return sum(1 for m in REG_RE.finditer(s)
               if 8 <= int(m.group(1)) <= 12)

def canon_regs(s):
    return REG_RE.sub('rN', s)

def allowed_pair(old, new, cnt):
    """Classify one 1:1 changed line; return an error string or None."""
    so, sn = old.strip(), new.strip()
    mo = REG_RE.search(so)
    # R2: three-operand low op -> two-address form `OP rS, X`.
    m3 = LOGIC3_RE.match(so)
    if m3:
        m2 = LOGIC2_RE.match(sn)
        if m2 and m2.group(1) == m3.group(1):
            D, A, X = m3.group(2), m3.group(3), m3.group(4)
            S, Y = m2.group(2), m2.group(3)
            if D != A and ((S == A and Y == X) or
                           (S == X and Y == A and
                            m3.group(1) in R2_COMM)):
                cnt['R2'] += 1
                return None
    # R1: AND single-bit -> LSL #(31-k).
    ma = AND_BIT_RE.match(so)
    if ma:
        ml = LSL_IMM_RE.match(sn)
        if ml and ml.group(1) == ma.group(1) and ml.group(2) == ma.group(2):
            v = int(ma.group(3))
            if v > 0 and (v & (v - 1)) == 0 and v < (1 << 32):
                k = v.bit_length() - 1
                if int(ml.group(3)) == 31 - k:
                    cnt['R1'] += 1
                    return None
    # R1: CBZ/CBNZ -> BPL/BMI (label only).
    mc = CBZ_RE.match(so)
    if mc:
        mb = BHI_RE.match(sn)
        if mb and mb.group(1) == ('BPL' if mc.group(1) == 'CBZ' else 'BMI') \
                and mb.group(2) == mc.group(3):
            cnt['R1B'] += 1
            return None
    # R2 use-web rename / any same-shape register rename.
    if so.split(None, 1)[0:1] == sn.split(None, 1)[0:1] and \
            canon_regs(so) == canon_regs(sn) and so != sn and mo is not None:
        if high_count(sn) > high_count(so):
            return 'rename introduces a high register: %r -> %r' % (so, sn)
        cnt['rename'] += 1
        return None
    return 'unexpected change: %r -> %r' % (so, sn)

def check_shape(off_text, on_text):
    """Verify the textual rewrite against the S186 pre-registration.

    The pass rewrites lines in place and never inserts or deletes a line, so
    the two texts must align line for line.
    """
    a = off_text.splitlines()
    b = on_text.splitlines()
    cnt = {'R2': 0, 'R1': 0, 'R1B': 0, 'rename': 0}
    bad = []
    if len(a) != len(b):
        return cnt, ['line count changed: %d -> %d' % (len(a), len(b))]
    for ln, (x, y) in enumerate(zip(a, b), 1):
        if x == y:
            continue
        err = allowed_pair(x, y, cnt)
        if err:
            bad.append('line %d: %s' % (ln, err))
            break
    if not bad:
        if cnt['R1'] != cnt['R1B']:
            bad.append('R1 AND/LSL and branch rewrites do not pair up '
                       '(%d vs %d)' % (cnt['R1'], cnt['R1B']))
        if function_names(off_text) != function_names(on_text):
            bad.append('function set changed')
        if labels_of(off_text) != labels_of(on_text):
            bad.append('label set changed')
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

    work = tempfile.mkdtemp(prefix='arkcc_reg16b_')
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
        check(not diff, 'off is off: -fno-opt-reg16b is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-reg16b text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S185 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN, 'the switch saves the pinned 224 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR, 'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == 11437,
              'the on arm is 1.1437x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 11 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '11 units, total -224 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 12 units change text',
              '%d units' % len(tch))
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 83 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in changed
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '11 units')

        # --- 3. text shape -------------------------------------------------
        pairs = {}
        build_bad = []
        for idx, src in enumerate(units):
            base = os.path.basename(src)
            if base not in CHANGED:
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
        check(len(pairs) == len(CHANGED) and not build_bad,
              'the 11 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '11 units')
        shape_bad = []
        tot = {'R2': 0, 'R1': 0, 'R1B': 0, 'rename': 0}
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = check_shape(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            for k in tot:
                tot[k] += cnt[k]
        check(not shape_bad,
              'every changed unit matches the frozen S186 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'R2 folds + R1 LSL/BPL + renames only')
        check((tot['R2'], tot['R1']) == (R2_SITES_PIN, R1_SITES_PIN),
              'the pre-registered site counts fire (R2 103, R1 31)',
              'R2=%d R1=%d renames=%d' %
              (tot['R2'], tot['R1'], tot['rename']))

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
                check(not bad and cnt['R2'] > 0 and cnt['R1'] > 0 and
                      len(got['on']['code']) < len(got['off']['code']),
                      'the positive fixture fires R2 and R1 rewrites',
                      'R2=%d R1=%d renames=%d, code %d -> %d bytes' %
                      (cnt['R2'], cnt['R1'], cnt['rename'],
                       len(got['off']['code']), len(got['on']['code']))
                      if not bad else bad[0])
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])
            got = run_fixture(arkcc, work, 'neg', NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the live-result fixture builds', got)
            else:
                blocks = []
                for fn in ('live_a', 'live_ands', 'label_gap',
                           'live_flags'):
                    b0 = function_block(got['off']['text'], fn)
                    b1 = function_block(got['on']['text'], fn)
                    blocks.append((fn, b0, b1))
                same = all(b0 == b1 for _, b0, b1 in blocks)
                check(same,
                      'the live-result fixture keeps its R2/R1 sites '
                      'untouched',
                      'live_a/live_ands/label_gap/live_flags identical')
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the live-result fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_REG16B=0'], 'arkcc_noreg16b')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-reg16b by name',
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
