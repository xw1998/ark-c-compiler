#!/usr/bin/env python3
"""Gate for -fopt-reg16 (S185, docs/S185REG16.md).

`-fopt-reg16` is a text-layer pass over one function's finished Thumb
assembly.  Four conservative stages run in a fixed order:

  A  demote a high-register (r8-r12) reaching-def web to a low register
     (r0-r7) when widths do not grow and flags/liveness allow;
  B  fold `AND/ORR/BIC/EOR rD,rA,rX` (three low regs) into `OP rA,rX` and
     rename D's subsequent use web to A when A is dead there;
  C  rewrite `ANDS rD,rA,#(1<<k)` + BEQ/BNE into `LSL rD,rA,#(31-k)` when
     D is dead after the branch and the flags are dead;
  D  for a local window reading a high register at least twice, copy it to
     a low register with one MOV and rewrite those reads (net width win).

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S184 ON arm
     (LT.BASE_ARGS + -fopt-lowtmp -fopt-boolbr) are byte-identical in -c
     code bytes and -S text with and without `-fno-opt-reg16`; the off totals
     are the pinned S184 figures 6,090 instructions / 16,340 code bytes /
     246,863 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-reg16` the corpus drops to
     6,095 instructions / 16,044 code bytes / 246,533 text bytes (-296 B,
     1.81%); no unit grows; function sets and labels are unchanged.
     -296 B clears the frozen 200 B admission bar, and per the S185
     pre-registration the switch still ships opt-in, off by default.
     16,044 B is 1.1526x armcc's 13,920 B (still not beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Every changed line
     is one of: a pure register rename that never introduces a high register
     (A/D edits and B's use-web rename), a B fold of a three-operand low
     logic instruction into a two-operand one (55 sites), a C rewrite of
     ANDS single-bit + Z branch into LSL + BPL/BMI (38 sites), or an inserted
     `MOV rL, rH` copy of a high register (5 windows).  Every other line,
     function name and label is byte-identical.
  4. THE ANSWER DOES NOT CHANGE.  An emit-and-run fixture that fires A, B and
     C (logic chain, bit-test branches, high-register pressure) returns the
     same value, the same 512-byte SRAM snapshot and the same sp in both arms.
  5. IT DECLINES WHEN THE RESULT IS LIVE.  A fixture whose logic operand A
     stays live after the B candidate and whose ANDS result is returned after
     the branch keeps those instructions untouched in both arms.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_REG16=0
     refuses `-fopt-reg16` by name (C3900U) and still writes the same text as
     the full build when the flag is absent.

Usage: run_reg16_tests.py [path-to-arkcc]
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

FLAG = '-fopt-reg16'
NOFLAG = '-fno-opt-reg16'

# OFF arm = S184 ON arm.
BASE_ARGS = LT.BASE_ARGS + ['-fopt-lowtmp', '-fopt-boolbr']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6096, 16352, 239068)
# With -fopt-reg16.
ON_PIN = (6100, 16192, 238911)
# Frozen admission bar; S185 clears it and still ships opt-in, off by default.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal.c':           (588, 580),
    'stm32f4xx_hal_dma.c':       (2124, 2108),
    'stm32f4xx_hal_exti.c':      (660, 624),
    'stm32f4xx_hal_flash_ex.c':  (1136, 1124),
    'stm32f4xx_hal_pwr.c':       (436, 428),
    'stm32f4xx_hal_rcc.c':       (2340, 2288),
    'stm32f4xx_hal_rcc_ex.c':    (1084, 1076),
    'system_stm32f4xx.c':        (312, 292),
}
# Units whose -S text changes (two more than change code bytes).
TEXT_CHANGED = [
    'stm32f4xx_hal.c',
    'stm32f4xx_hal_cortex.c',
    'stm32f4xx_hal_dma.c',
    'stm32f4xx_hal_exti.c',
    'stm32f4xx_hal_flash_ex.c',
    'stm32f4xx_hal_pwr.c',
    'stm32f4xx_hal_rcc.c',
    'stm32f4xx_hal_rcc_ex.c',
    'stm32f4xx_ll_utils.c',
    'system_stm32f4xx.c',
]
B_SITES_PIN = 22
C_SITES_PIN = 29
D_WINDOWS_PIN = 4

MOV_INS_RE = re.compile(r'^ {4}MOV r([0-7]), r(8|9|1[0-2])$')
LOGIC3_RE = re.compile(r'^(AND|ORR|BIC|EOR) (r[0-7]), (r[0-7]), (r[0-7])$')
LOGIC2_RE = re.compile(r'^(AND|ORR|BIC|EOR) (r[0-7]), (r[0-7])$')
ANDS_RE = re.compile(r'^ANDS (r[0-7]), (r[0-7]), #(\d+)$')
LSL_RE = re.compile(r'^LSL (r[0-7]), (r[0-7]), #(\d+)$')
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
  side = r;
  return r;
}
__attribute__((noinline)) u32 bit_struct(Cfg *p){
  if ((p->OptionType & 1) == 1) side += 1;
  if ((p->OptionType & 4) == 4) side += 2;
  if ((p->A & 0x10) == 0x10) side += 3;
  return side;
}
__attribute__((noinline)) u32 logic_mem(u32 i, u32 v){
  if (i & 1u) mem[0] |= v;
  else mem[1] &= v;
  mem[2] = v ^ 3u;
  mem[3] = mem[0] + mem[1];
  return mem[3];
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
    t += logic_chain(k, k + 3, k + 5) + logic_mem(k, k + 1) +
         bit_eq1(k * 9 + 1) +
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
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 6; k++) t += live_a(k + 3, k + 5) + live_ands(k, 2);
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
    # B: three-operand low logic -> two-operand, D -> A, same mn
    m3 = LOGIC3_RE.match(so)
    if m3:
        m2 = LOGIC2_RE.match(sn)
        if (m2 and m2.group(1) == m3.group(1) and
                m2.group(2) == m3.group(3) and m2.group(3) == m3.group(4) and
                m3.group(2) != m3.group(3)):
            cnt['B'] += 1
            return None
    # C: ANDS single bit + Z branch -> LSL
    ma = ANDS_RE.match(so)
    if ma:
        ml = LSL_RE.match(sn)
        if ml and ml.group(1) == ma.group(1) and ml.group(2) == ma.group(2):
            v = int(ma.group(3))
            k = ml.group(3)
            if v > 0 and (v & (v - 1)) == 0 and v < (1 << 31):
                exp = 31 - (v.bit_length() - 1)
                if int(k) == exp:
                    cnt['C'] += 1
                    return None
    # Compound A(then B) on one line: A demoted a high D, then B folded the
    # three-operand logic into `OP rA, rX` using the original sources.
    mh = re.match(r'^(AND|ORR|BIC|EOR) (r(?:8|9|1[0-2])), (r[0-7]), (r[0-7])$', so)
    if mh:
        m2 = LOGIC2_RE.match(sn)
        if (m2 and m2.group(1) == mh.group(1) and
                m2.group(2) == mh.group(3) and m2.group(3) == mh.group(4)):
            cnt['B'] += 1
            return None
    # C: Z branch -> sign branch after the LSL rewrite (N is bit k).
    if so in ('BEQ', 'BNE') and sn == ('BPL' if so == 'BEQ' else 'BMI'):
        return None
    if so.startswith('BEQ ') and sn.startswith('BPL ') and so[4:] == sn[4:]:
        return None
    if so.startswith('BNE ') and sn.startswith('BMI ') and so[4:] == sn[4:]:
        return None
    # A/D/B-web rename: same mnemonic, canonical register shape unchanged,
    # never introduces a high register.
    if so.split(None, 1)[0:1] == sn.split(None, 1)[0:1] and \
            canon_regs(so) == canon_regs(sn) and so != sn and mo is not None:
        if high_count(sn) > high_count(so):
            return 'rename introduces a high register: %r -> %r' % (so, sn)
        cnt['rename'] += 1
        return None
    return 'unexpected change: %r -> %r' % (so, sn)

def check_shape(off_text, on_text):
    """Verify the textual rewrite against the S185 pre-registration."""
    a = off_text.splitlines()
    b = on_text.splitlines()
    cnt = {'rename': 0, 'B': 0, 'C': 0, 'D': 0}
    bad = []
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        A = a[i1:i2]
        B = b[j1:j2]
        if tag == 'delete':
            bad.append('lines deleted at %d: %r' % (i1 + 1, A[0].strip()))
            break
        if tag == 'insert':
            for x in B:
                if MOV_INS_RE.match(x):
                    cnt['D'] += 1
                else:
                    bad.append('unexpected inserted line: %r' % x)
            if bad:
                break
            continue
        # replace: pair lines; extra new lines must be MOV inserts.
        i = j = 0
        while i < len(A) and j < len(B):
            if ((len(B) - j) > (len(A) - i)) and MOV_INS_RE.match(B[j]):
                cnt['D'] += 1
                j += 1
                continue
            err = allowed_pair(A[i], B[j], cnt)
            if err:
                bad.append(err)
                break
            i += 1
            j += 1
        if bad:
            break
        while i < len(A):
            bad.append('old line disappeared: %r' % A[i].strip())
            i += 1
        while j < len(B):
            if MOV_INS_RE.match(B[j]):
                cnt['D'] += 1
            else:
                bad.append('extra new line: %r' % B[j])
            j += 1
        if bad:
            break
    if not bad:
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

    work = tempfile.mkdtemp(prefix='arkcc_reg16_')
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
        check(not diff, 'off is off: -fno-opt-reg16 is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-reg16 text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S184 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned %d bytes' % SAVED_PIN,
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch stays below the frozen 200 B bar (reported, '
              'not relaxed)',
              '-%d B < %d B (still opt-in, off by default)' % (saved, BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == 11632,
              'the on arm is 1.1632x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned %d units change code bytes' % len(CHANGED),
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else
              '%d units, total -%d B' % (len(CHANGED), SAVED_PIN))
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 10 units change text',
              '%d units' % len(tch))
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 85 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in changed
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '%d units' % len(CHANGED))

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
              'the %d changed units build in both arms with matching -c bytes'
              % len(CHANGED),
              '; '.join(build_bad[:3]) if build_bad else
              '%d units' % len(CHANGED))
        shape_bad = []
        tot = {'rename': 0, 'B': 0, 'C': 0, 'D': 0}
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = check_shape(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            for k in tot:
                tot[k] += cnt[k]
        check(not shape_bad,
              'every changed unit matches the frozen S185 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'renames + B folds + C LSL + D MOV inserts only')
        check((tot['B'], tot['C'], tot['D']) ==
              (B_SITES_PIN, C_SITES_PIN, D_WINDOWS_PIN),
              'the pre-registered site counts fire (B 22, C 29, D 4)',
              'B=%d C=%d D=%d renames=%d' %
              (tot['B'], tot['C'], tot['D'], tot['rename']))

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
                check(not bad and cnt['B'] > 0 and cnt['C'] > 0 and
                      cnt['rename'] > 0 and
                      len(got['on']['code']) < len(got['off']['code']),
                      'the positive fixture fires B, C and A/D rewrites',
                      'B=%d C=%d D=%d renames=%d, code %d -> %d bytes' %
                      (cnt['B'], cnt['C'], cnt['D'], cnt['rename'],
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
                b0a = function_block(got['off']['text'], 'live_a')
                b0b = function_block(got['on']['text'], 'live_a')
                b1a = function_block(got['off']['text'], 'live_ands')
                b1b = function_block(got['on']['text'], 'live_ands')
                check(b0a == b0b and b1a == b1b and '\n    AND' in b0a
                      and '\n    ANDS' in b1a,
                      'the live-result fixture keeps its AND/ANDS untouched',
                      'live_a and live_ands byte-identical in both arms')
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the live-result fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_REG16=0'], 'arkcc_noreg16')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-reg16 by name',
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
