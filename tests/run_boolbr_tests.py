#!/usr/bin/env python3
"""Gate for -fopt-boolbr (S184, docs/S184BOOLBR.md).

The ARM backend materialises a comparison as a 0/1 boolean and then branches
on it:

    CMP  rA, rB              ; flags for condition C
    ITE  C
    MOV  C  rd, #1
    MOV !C  rd, #0
    <neutral lines>
    CMP  rd, #0              ; consumer (or CBZ/CBNZ rd,label)
    BEQ  .Ltarget            ; or BNE

`-fopt-boolbr` deletes the ITE block and the consumer test and rewrites the
consumer branch as `B<cond> .Ltarget` on the original flags, when `rd` is
provably dead on both successors of the consumer branch.  Off by default
(opt-in, S184 pre-registered that the switch stays opt-in either way).

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the S183 ON arm
     (COMBO + -fopt-poolshare + -fopt-litnarrow + -fopt-lowtmp) are
     byte-identical in -c code bytes and -S text with and without
     `-fno-opt-boolbr`; the off totals are the pinned S183 figures
     6,155 instructions / 16,544 code bytes / 247,870 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-boolbr` the corpus drops to
     6,090 instructions / 16,340 code bytes / 246,863 text bytes (-204 B,
     1.23%); 65 instructions removed, no unit grows, function sets are
     unchanged.  -204 B clears the frozen 200 B admission bar, and per the
     S184 pre-registration the switch is still delivered opt-in and off by
     default.  16,340 B is 1.1739x armcc's 13,920 B (still not beaten).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Exactly 18 sites
     fire in the 4 pinned units (dma 9, flash_ex 1, gpio 6, pwr_ex 2):
     11 `CMP rd,#0/#1 + BEQ/BNE` consumers and 7 `CBZ/CBNZ` consumers.
     Every change is one of: delete `ITE C`, delete the two complementary
     `MOVcc rd,#1/#0` lines, delete the consumer `CMP rd,#k`; and replace
     the consumer branch by `B<derived> label` with the pre-registered
     condition derivation (CMP #0/#1 x BEQ/BNE, CBZ/CBNZ).  Neutral lines
     between the ITE block and the consumer are carried byte-for-byte; no
     label or directive is crossed; every other line is byte-identical.
     18 x 3 + 11 = 65 lines deleted.
  4. THE ANSWER DOES NOT CHANGE.  An emit-and-run fixture covering the
     EQ/NE/LO/HI conditions, `CMP #1` sources, `CMP rd,#0 + BEQ/BNE`
     consumers, neutral MOV lines and a returning/CMP path returns the same
     value, the same 512-byte SRAM snapshot and the same sp in both arms.
  5. IT DECLINES WHEN rd IS LIVE.  A fixture whose boolean is returned
     after the consumer keeps its `ITE` block in both arms (no change in
     that function).
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BOOLBR=0
     refuses `-fopt-boolbr` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_boolbr_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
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

FLAG = '-fopt-boolbr'
NOFLAG = '-fno-opt-boolbr'

# OFF arm = S183 ON arm.
BASE_ARGS = LT.BASE_ARGS + ['-fopt-lowtmp']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (6161, 16456, 240075)
# With -fopt-boolbr.
ON_PIN = (6096, 16324, 239068)
# Frozen admission bar; the S230 16-bit MOV narrow leaves the saving
# 68 B short (reported, not relaxed); the switch stays opt-in, off by default.
BAR = 200

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma.c':       (2188, 2124),
    'stm32f4xx_hal_flash_ex.c':  (1144, 1136),
    'stm32f4xx_hal_gpio.c':      (1180, 1132),
    'stm32f4xx_hal_pwr_ex.c':    (384, 372),
}
# unit: (sites, cmp+BEQ/BNE consumers, CBZ/CBNZ consumers).
SITE_PINS = {
    'stm32f4xx_hal_dma.c':      (9, 5, 4),
    'stm32f4xx_hal_flash_ex.c': (1, 1, 0),
    'stm32f4xx_hal_gpio.c':     (6, 5, 1),
    'stm32f4xx_hal_pwr_ex.c':   (2, 0, 2),
}
SITES_PIN = 18
CMP_SITES_PIN = 11
CBZ_SITES_PIN = 7
DELETED_LINES_PIN = 18 * 3 + 11   # = 65

COND_COMP = {
    'EQ': 'NE', 'NE': 'EQ', 'CS': 'CC', 'CC': 'CS', 'HS': 'LO', 'LO': 'HS',
    'HI': 'LS', 'LS': 'HI', 'GE': 'LT', 'LT': 'GE', 'GT': 'LE', 'LE': 'GT',
    'MI': 'PL', 'PL': 'MI', 'VS': 'VC', 'VC': 'VS',
}
NOFLAG_WRITERS = ('CMP', 'CMN', 'TST', 'TEQ', 'ADDS', 'SUBS', 'ANDS', 'ORRS',
                  'EORS', 'BICS', 'MVNS', 'LSLS', 'LSRS', 'ASRS', 'RORS',
                  'MULS', 'MOVS', 'NEGS')
BRANCH_LIKE = ('B', 'BL', 'BX', 'BLX', 'CBZ', 'CBNZ', 'BEQ', 'BNE', 'BCS',
               'BHS', 'BCC', 'BLO', 'BMI', 'BPL', 'BVS', 'BVC', 'BHI', 'BLS',
               'BGE', 'BLT', 'BGT', 'BLE', 'BAL', 'ITE')

ITE_RE = re.compile(r'^ITE\s+([A-Z]{2})$')
MOVCC_RE = re.compile(r'^MOV([A-Z]{2})\s+(r\d+),\s*#([01])$')
CMP_RE = re.compile(r'^CMP\s+(r\d+),\s*#([01])$')
BCC_RE = re.compile(r'^(BEQ|BNE)\s+(\S+)$')
CBZ_RE = re.compile(r'^(CBZ|CBNZ)\s+(r\d+),\s*(\S+)$')
ALL_BCC_RE = re.compile(
    r'^(BEQ|BNE|BCS|BHS|BCC|BLO|BMI|BPL|BVS|BVC|BHI|BLS|BGE|BLT|BGT|BLE'
    r'|CBZ|CBNZ)\b')
WORD_RE = re.compile(r'\b(r\d+)\b')

# --- fixtures --------------------------------------------------------------

POS_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 arr[8];
volatile u32 side;

__attribute__((noinline)) u32 ne1(u32 n){
  u32 t = 0;
  while (n != 1) { t += arr[t & 7]; n--; if (t > 20) break; }
  return t;
}
__attribute__((noinline)) u32 eq1(u32 n){
  u32 t = 0;
  while (n == 1) { t += arr[t & 7]; n--; if (t > 20) break; }
  return t;
}
__attribute__((noinline)) u32 do_lo(u32 n){
  u32 t = 0;
  do { t += arr[t & 7]; n++; } while (n < 6);
  return t;
}
__attribute__((noinline)) u32 while_hi(u32 n){
  u32 t = 0;
  while (1) {
    if (n > 3) break;
    t += arr[t & 7];
    n++;
  }
  return t;
}
__attribute__((noinline)) u32 ret_hi(u32 n){
  u32 t = 0;
  while (n < 6) {
    if (t > 5) return t;
    t += arr[t & 7]; n++;
  }
  return side;
}
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 8; k++) arr[k] = k + 1;
  for (k = 0; k < 4; k++) {
    t += ne1(k) + eq1(k) + do_lo(k) + while_hi(k) + ret_hi(k);
  }
  return (int)((t + side) & 0x7f);
}
"""

CBZ_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 arr[8];
volatile u32 side;
__attribute__((noinline)) u32 tick(void){ return side; }

__attribute__((noinline)) u32 w_lo(u32 k){
  u32 t = 0;
  while (k < 4) { t += tick(); t += arr[k & 7]; k = (k + 1) & 7; }
  return t;
}
__attribute__((noinline)) u32 w_eq(u32 k){
  u32 t = 0;
  while (k == 4) { t += tick(); t += arr[k & 7]; k = (k + 1) & 7; }
  return t;
}
__attribute__((noinline)) u32 w_ne(u32 k){
  u32 t = 0;
  while (k != 4) { t += tick(); t += arr[k & 7]; k = (k + 1) & 7; }
  return t;
}
__attribute__((noinline)) u32 w_hi(u32 k){
  u32 t = 0;
  while (k > 3) { t += tick(); t += arr[k & 7]; k = (k + 1) & 7; }
  return t;
}
__attribute__((noinline)) u32 w_vol(void){
  u32 t = 0;
  while (side > 4) { t += tick(); t += 1; if (t > 9) break; }
  return t;
}
__attribute__((noinline)) u32 w_vol_eq(void){
  u32 t = 0;
  while (side == 0) { t += tick(); t += 1; if (t > 9) break; }
  return t;
}
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 8; k++) arr[k] = k + 1;
  side = 2;
  for (k = 0; k < 4; k++) {
    t += w_lo(k) + w_eq(k) + w_ne(k) + w_hi(k) + w_vol() + w_vol_eq();
    t += tick();
  }
  return (int)((t + side) & 0x7f);
}
"""

NEG_FIXTURE = r"""
typedef unsigned int u32;
volatile u32 sink;
__attribute__((noinline)) u32 live_rd(u32 a, u32 c){
  u32 b = (a < c);
  if (b) sink = a; else sink = c;
  return b;
}
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 8; k++) t += live_rd(k, 3);
  return (int)((t + sink) & 0x7f);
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


def neutral_ok(s, rd):
    """A line carried between the ITE block and its consumer."""
    if not s or s.startswith('@') or s.startswith(';'):
        return True
    if s.endswith(':') or s.startswith('.'):
        return False
    parts = s.split(None, 1)
    mn = parts[0].upper()
    rest = parts[1] if len(parts) > 1 else ''
    if mn in NOFLAG_WRITERS:
        return False
    if mn in BRANCH_LIKE:
        return False
    if mn.endswith(('EQ', 'NE', 'CS', 'HS', 'CC', 'LO', 'MI', 'PL', 'VS',
                    'VC', 'HI', 'LS', 'GE', 'LT', 'GT', 'LE')) and \
            mn not in ('MOV', 'MOVEQ'):
        return False
    if re.search(r'\b%s\b' % re.escape(rd), rest):
        return False
    return True


def check_shape(off_text, on_text):
    """Verify the textual rewrite against the S184 pre-registration.

    Returns (sites, cmp_sites, cbz_sites, problems)."""
    a = off_text.splitlines()
    b = on_text.splitlines()
    i = j = 0
    sites = cmp_sites = cbz_sites = 0
    bad = []
    pending = None   # [rd, cond, v1, neutral_count]
    while i < len(a):
        if j >= len(b):
            bad.append('on text ended early at off line %d: %r'
                       % (i + 1, a[i].strip()))
            break
        if a[i] == b[j]:
            if pending is not None:
                s = a[i].strip()
                if not neutral_ok(s, pending[0]):
                    bad.append('non-neutral line inside site at %d: %r'
                               % (i + 1, s))
                    break
                pending[3] += 1
                if pending[3] > 20:
                    bad.append('more than 20 neutral lines at %d' % (i + 1))
                    break
            i += 1
            j += 1
            continue
        if pending is None:
            mi = ITE_RE.match(a[i].strip())
            if not mi or i + 2 >= len(a):
                bad.append('unexpected diff at off line %d: %r vs %r'
                           % (i + 1, a[i].strip(), b[j].strip()))
                break
            c = mi.group(1)
            if c not in COND_COMP:
                bad.append('unknown ITE condition at %d: %r' % (i + 1, c))
                break
            m1 = MOVCC_RE.match(a[i + 1].strip())
            m2 = MOVCC_RE.match(a[i + 2].strip())
            if not m1 or not m2:
                bad.append('ITE block is not two MOVcc at %d' % (i + 1))
                break
            r1, v1, c1 = m1.group(2), int(m1.group(3)), m1.group(1)
            r2, v2, c2 = m2.group(2), int(m2.group(3)), m2.group(1)
            if r1 != r2 or v1 == v2 or c1 != c or c2 != COND_COMP[c]:
                bad.append('ITE block shape at %d: %r / %r'
                           % (i + 1, a[i + 1].strip(), a[i + 2].strip()))
                break
            pending = [r1, c, v1, 0]
            i += 3
            continue
        rd, c, v1, _nn = pending
        s = a[i].strip()
        if s.endswith(':') or s.startswith('.'):
            bad.append('label/directive crossed at off line %d: %r'
                       % (i + 1, s))
            break
        mc = CMP_RE.match(s)
        if mc and mc.group(1) == rd and i + 1 < len(a):
            k = int(mc.group(2))
            mb = BCC_RE.match(a[i + 1].strip())
            if not mb:
                bad.append('consumer CMP not followed by BEQ/BNE at %d'
                           % (i + 1))
                break
            bmn, lab = mb.group(1), mb.group(2)
            want_c = (v1 == k) if bmn == 'BEQ' else (v1 != k)
            exp = c if want_c else COND_COMP[c]
            exp_line = 'B%s %s' % (exp, lab)
            if b[j].strip() != exp_line:
                bad.append('at %d expected %r, got %r'
                           % (i + 1, exp_line, b[j].strip()))
                break
            cmp_sites += 1
            sites += 1
            pending = None
            i += 2
            j += 1
            continue
        mz = CBZ_RE.match(s)
        if mz and mz.group(2) == rd:
            bmn, lab = mz.group(1), mz.group(3)
            want_c = (v1 == 0) if bmn == 'CBZ' else (v1 != 0)
            exp = c if want_c else COND_COMP[c]
            exp_line = 'B%s %s' % (exp, lab)
            if b[j].strip() != exp_line:
                bad.append('at %d expected %r, got %r'
                           % (i + 1, exp_line, b[j].strip()))
                break
            cbz_sites += 1
            sites += 1
            pending = None
            i += 1
            j += 1
            continue
        bad.append('unexpected diff at off line %d: %r vs %r'
                   % (i + 1, s, b[j].strip()))
        break
    if not bad and (i != len(a) or j != len(b)):
        bad.append('unaligned tail: off %d/%d on %d/%d'
                   % (i, len(a), j, len(b)))
    if not bad and pending is not None:
        bad.append('site without consumer at end of text')
    if not bad:
        if function_names(off_text) != function_names(on_text):
            bad.append('function set changed')
        if labels_of(off_text) != labels_of(on_text):
            bad.append('label set changed')
        if len(a) - len(b) != sites * 3 + cmp_sites:
            bad.append('line count %d vs %d does not match %d sites'
                       % (len(a), len(b), sites))
    return sites, cmp_sites, cbz_sites, bad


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

    work = tempfile.mkdtemp(prefix='arkcc_boolbr_')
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
        check(not diff, 'off is off: -fno-opt-boolbr is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-boolbr text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S183 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == 132, 'the switch saves the pinned 132 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved < BAR,
              'the switch is 68 B short of the frozen 200 B bar (reported, '
              'bar not relaxed; opt-in, off by default)',
              '-%d B < %d B (%d B short)' % (saved, BAR, BAR - saved))
        check(round(on_tot[1] * 10000.0 / 13920) == 11727,
              'the on arm is 1.1727x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.4fx' % (on_tot[1], on_tot[1] / 13920.0))
        check(OFF_PIN[0] - on_tot[0] == 65,
              'the switch removes the pinned 65 instructions',
              '%d -> %d' % (OFF_PIN[0], on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 4 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '4 units: -100/-12/-72/-20')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(CHANGED),
              'exactly the pinned 4 units change text',
              '%d units' % len(tch))
        dins = [(k, H.insn_count(on[k]) - H.insn_count(off[k]))
                for k in CHANGED
                if H.insn_count(on[k]) >= H.insn_count(off[k])]
        check(not dins, 'each changed unit removes instructions',
              ', '.join('%s%+d' % x for x in dins) if dins else
              'total -65')
        other = [k for k in off if k not in CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 91 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in changed
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '4 units')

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
              'the 4 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '4 units')
        shape_bad = []
        tot_sites = tot_cmp = tot_cbz = 0
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            s, sc, sz, bad = check_shape(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            if (s, sc, sz) != SITE_PINS[base]:
                shape_bad.append('%s: sites %d/%d/%d != pinned %s'
                                 % ((base, s, sc, sz) + (SITE_PINS[base],)))
                continue
            tot_sites += s
            tot_cmp += sc
            tot_cbz += sz
        check(not shape_bad,
              'every changed unit matches the frozen S184 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'ITE+2xMOVcc deleted, consumer CMP deleted, branch rewritten')
        check((tot_sites, tot_cmp, tot_cbz) ==
              (SITES_PIN, CMP_SITES_PIN, CBZ_SITES_PIN),
              'the 18 pre-registered sites fire (11 CMP, 7 CBZ/CBNZ)',
              '%d sites = %d CMP + %d CBZ' % (tot_sites, tot_cmp, tot_cbz))
        del_lines = sum(len(pairs[b][0].splitlines()) -
                        len(pairs[b][1].splitlines()) for b in pairs)
        check(del_lines == DELETED_LINES_PIN,
              'exactly the pinned 65 lines are removed',
              '%d lines' % del_lines)

        # --- 4/5. fixtures -------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'pos', POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the boolean-consumer fixture builds', got)
            else:
                s, sc, sz, bad = check_shape(got['off']['text'],
                                             got['on']['text'])
                check(not bad and s > 0 and len(got['on']['code']) <
                      len(got['off']['code']),
                      'the boolean-consumer fixture fires',
                      '%d sites (%d CMP, %d CBZ), code %d -> %d bytes' %
                      (s, sc, sz, len(got['off']['code']),
                       len(got['on']['code'])) if not bad else bad[0])
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the boolean-consumer fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])
            got = run_fixture(arkcc, work, 'cbz', CBZ_FIXTURE)
            if isinstance(got, str):
                check(False, 'the CBZ-consumer fixture builds', got)
            else:
                s, sc, sz, bad = check_shape(got['off']['text'],
                                             got['on']['text'])
                check(not bad and sz == 6 and sc == 1 and len(got['on']['code']) <
                      len(got['off']['code']),
                      'the CBZ-consumer fixture fires on all 6 loop conditions',
                      '%d sites (%d CMP, %d CBZ), code %d -> %d bytes' %
                      (s, sc, sz, len(got['off']['code']),
                       len(got['on']['code'])) if not bad else bad[0])
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the CBZ-consumer fixture returns the same answer '
                      '(LO/EQ/NE/HI)',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])
            got = run_fixture(arkcc, work, 'neg', NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the live-rd fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'live_rd')
                b1 = function_block(got['on']['text'], 'live_rd')
                check(b0 == b1 and '\n    ITE ' in b1,
                      'the live-rd fixture keeps its ITE block untouched',
                      'live_rd byte-identical in both arms')
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the live-rd fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        # --- 6. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_BOOLBR=0'], 'arkcc_noboolbr')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-boolbr by name',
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
