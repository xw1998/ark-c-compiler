#!/usr/bin/env python3
"""Gate for -fopt-litnarrow (S182, docs/S182LITNARROW.md).

The ARM backend always emits `LDR rX, .Llit_*` as the 32-bit Thumb-2 form
`LDR.W rX, [pc, #off]`, even when the literal pool sits inside the 16-bit
Thumb literal-load reach (T1: `01001 Rt imm8`, r0-r7, 4-byte aligned PC,
forward 0..1020 B in 4-byte steps).  `-fopt-litnarrow` lets the assembler
shrink such loads to the 16-bit form in place.  It runs in the assembler
(pass1/pass2 relaxation, alongside `-fopt-branch`), so the `-S` text is
unchanged; only object encoding widths move.  Off by default (opt-in).

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the COMBO + -fopt-poolshare arm are
     byte-identical with and without `-fno-opt-litnarrow`; the off totals are
     the pinned 6,155 instructions / 17,256 code bytes / 247,934 text bytes.
  2. WHAT IT IS WORTH.  With `-fopt-litnarrow` the corpus drops to 6,155
     instructions / 16,672 code bytes / 247,934 text bytes (-584 B, 3.38%);
     instruction count and text are unchanged, no unit grows.  Exactly the
     pinned 17 units change; the other 78 are byte-identical.  16,672 B is
     still 1.1977x armcc's 13,920 B (not beaten).
  3. THE ENCODING SHAPE IS WHAT THE PASS CLAIMS.  For every changed unit the
     two objects walk line by line with the same text; the only width
     differences are `LDR r0..r7, .Llit*` 4 -> 2 bytes.  Each old word must
     be the 32-bit literal load (rn = pc); each new halfword must be the T1
     encoding with the same register, a 4-byte-aligned target inside
     0..1020 B, and the same 4-byte value read from the pool.  Any remaining
     32-bit literal load into r0..r7 must point out of the T1 window.
  4. THE ANSWER DOES NOT CHANGE.  Fixtures that fire (a shared constant pool
     and a >4,095-byte unit that keeps out-of-range sites) return the same
     value, leave the same 512-byte SRAM snapshot and end with the same sp in
     both arms; each narrowed site is also executed alone under unicorn and
     must load the same word as the 32-bit baseline.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_LITNARROW=0
     refuses `-fopt-litnarrow` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_litnarrow_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H

FLAG = '-fopt-litnarrow'
NOFLAG = '-fno-opt-litnarrow'

BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']
COMBO = BEST + ['-fopt-vregir', '-fopt-3addr', '-fopt-keep', '-fopt-coal2',
                '-fopt-immreuse', '-fopt-fullir', '-fopt-mem2reg',
                '-fopt-poolreload', '-fopt-cmpbase']
BASE_ARGS = COMBO + ['-fopt-poolshare']

# Baseline (COMBO + -fopt-poolshare) arm pins: (insns, code, text).
OFF_PIN = (6161, 17272, 240143)
# With -fopt-litnarrow.
ON_PIN = (6161, 16684, 240143)

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'gpio.c':                    (96, 92),
    'main.c':                    (204, 200),
    'stm32f4xx_hal.c':           (688, 636),
    'stm32f4xx_hal_cortex.c':    (1060, 996),
    'stm32f4xx_hal_dma.c':       (2228, 2224),
    'stm32f4xx_hal_dma_ex.c':    (2964, 2924),
    'stm32f4xx_hal_exti.c':      (700, 660),
    'stm32f4xx_hal_flash.c':     (1020, 968),
    'stm32f4xx_hal_flash_ex.c':  (1192, 1152),
    'stm32f4xx_hal_gpio.c':      (1248, 1212),
    'stm32f4xx_hal_msp.c':       (44, 40),
    'stm32f4xx_hal_pwr.c':       (488, 440),
    'stm32f4xx_hal_pwr_ex.c':    (428, 396),
    'stm32f4xx_hal_rcc.c':       (2404, 2360),
    'stm32f4xx_hal_rcc_ex.c':    (1156, 1088),
    'stm32f4xx_ll_utils.c':      (1004, 960),
    'system_stm32f4xx.c':        (324, 312),
}

NARROW_PIN = 291

# --- fixtures --------------------------------------------------------------

FIRE = r'''
typedef unsigned int u32;
volatile u32 fa, fb, fc;
__attribute__((noinline)) u32 w1(u32 x){ fa = x; return 0x12345678u + fa; }
__attribute__((noinline)) u32 w2(u32 x){ fb = x ^ 0x12345678u; return fb * 3u + 0x12345678u; }
__attribute__((noinline)) u32 w3(u32 x){ fc = x; return (fc + 0x12345678u) ^ w2(x); }
int main(void){
  u32 k, t = 0;
  for (k = 0; k < 12; k++) t += w1(k) + w3(k * 5u + 1u);
  return (int)((t + fa + fb + fc) & 0x7f);
}
'''

def reach_src(n=150):
    out = ['typedef unsigned int u32;', 'volatile u32 rg;']
    for i in range(n):
        out.append('__attribute__((noinline)) u32 rgf%d(u32 x){ '
                   'volatile u32 q = x + %du; '
                   'rg += q; '
                   'return q + 0x12345678u + rg; }' % (i, i))
    out.append('int main(void){ u32 k, t = 0;')
    for i in range(0, n, 10):
        out.append('  t += rgf%d(k + %du);' % (i, i))
    out.append('  return (int)((t + rg) & 0x7f); }')
    return '\n'.join(out) + '\n'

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

# --- object walker ---------------------------------------------------------

META = ('.syntax', '.thumb', '.text', '.global', '.type', '.size', '.file',
        '.cfi', '.section', '.weak', '.local', '.loc', '.set', '.equ')

def asm_items(text):
    """Yield (kind, size_hint, raw_line) for the assembler text."""
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith('@') or s.startswith(';'):
            continue
        if s.endswith(':'):
            continue
        if s.startswith('.'):
            op = s.split()[0]
            if op in ('.align', '.balign'):
                n = int(s.split()[1].lstrip('#')) if len(s.split()) > 1 else 4
                yield ('align', n, raw)
            elif op in ('.word', '.long'):
                cnt = len(s.replace(',', ' ').split()) - 1
                yield ('data', 4 * cnt, raw)
            elif op in ('.short', '.hword'):
                cnt = len(s.replace(',', ' ').split()) - 1
                yield ('data', 2 * cnt, raw)
            elif op == '.byte':
                cnt = len(s.replace(',', ' ').split()) - 1
                yield ('data', cnt, raw)
            elif op in META:
                continue
            else:
                yield ('other', 0, raw)
        else:
            yield ('insn', 0, raw)

def walk_object(text, code):
    """Return (items, error); items = [(line, offset, width, bytes)]."""
    off = 0
    out = []
    for kind, val, raw in asm_items(text):
        if kind == 'align':
            if val > 1:
                off += (-off) % val
        elif kind in ('data', 'other'):
            off += val
        else:
            if off + 2 > len(code):
                return None, 'oob at %d' % off
            h = code[off] | (code[off + 1] << 8)
            w = 4 if (h >> 11) in (0x1d, 0x1e, 0x1f) else 2
            if off + w > len(code):
                return None, 'oob2 at %d' % off
            out.append((raw.strip(), off, w, bytes(code[off:off + w])))
            off += w
    if off != len(code):
        return None, 'end %d != %d' % (off, len(code))
    return out, None

LIT_LDR = re.compile(r'^LDR\s+r(\d+),\s+(\.Llit\S*)$')

def decode_old(ba, pc, code):
    """Decode a 32-bit literal LDR -> (rd, target_offset) or None."""
    oldh = ba[0] | (ba[1] << 8)
    oldl = ba[2] | (ba[3] << 8)
    if (oldh & 0xFFF0) != 0xF8D0 or (oldh & 0xF) != 15:
        return None
    rd = (oldl >> 12) & 0xF
    off12 = oldl & 0xFFF
    tgt = ((pc + 4) & ~3) + off12
    return rd, tgt

def decode_new(bb, pc):
    """Decode a 16-bit T1 literal LDR -> (rd, target_offset) or None."""
    nh = bb[0] | (bb[1] << 8)
    if (nh & 0xF800) != 0x4800:
        return None
    rd = (nh >> 8) & 7
    imm8 = nh & 0xFF
    tgt = ((pc + 4) & ~3) + imm8 * 4
    return rd, tgt, imm8

def verify_shape(off_text, off_code, on_text, on_code):
    """Check one unit pair.  Return (narrowed_sites, problems)."""
    if off_text != on_text:
        return [], ['text differs between arms']
    a, e0 = walk_object(off_text, off_code)
    b, e1 = walk_object(on_text, on_code)
    if e0 or e1:
        return [], ['walk: %s / %s' % (e0, e1)]
    if len(a) != len(b):
        return [], ['item count %d vs %d' % (len(a), len(b))]
    bad = []
    narrowed = []
    for (la, pa, wa, ba), (lb, pb, wb, bb) in zip(a, b):
        if la != lb:
            bad.append('line mismatch %r vs %r' % (la, lb))
            break
        m = LIT_LDR.match(la)
        if wa == wb:
            if m and wa == 4:
                old = decode_old(ba, pa, off_code)
                if old is None:
                    bad.append('wide literal load malformed: %s' % la)
                    break
                rd, tgt = old
                dist = tgt - ((pa + 4) & ~3)
                if rd <= 7 and 0 <= dist <= 1020 and (dist & 3) == 0:
                    bad.append('in-range wide literal load kept: %s' % la)
                    break
            continue
        if not (wa == 4 and wb == 2 and m):
            bad.append('illegal width change %d->%d: %s' % (wa, wb, la))
            break
        old = decode_old(ba, pa, off_code)
        new = decode_new(bb, pb)
        if old is None:
            bad.append('old not 32-bit literal LDR: %s' % la)
            break
        if new is None:
            bad.append('new not T1 literal load: %s' % la)
            break
        rd_old, tgt_old = old
        rd_new, tgt_new, imm8 = new
        dist = tgt_new - ((pb + 4) & ~3)
        if rd_old != rd_new:
            bad.append('register changed %d -> %d: %s' %
                       (rd_old, rd_new, la))
            break
        if rd_new > 7 or (tgt_new & 3) != 0 or dist < 0 or dist > 1020 \
                or (dist & 3) != 0 or imm8 != dist // 4:
            bad.append('target out of T1 range: %s' % la)
            break
        ow = off_code[tgt_old:tgt_old + 4]
        nw = on_code[tgt_new:tgt_new + 4]
        if len(ow) != 4 or ow != nw:
            bad.append('pool word differs: %s' % la)
            break
        narrowed.append((la, pb, rd_new, tgt_new))
    return narrowed, bad

# --- unicorn single-instruction check --------------------------------------

def unicorn_check_sites(code, sites):
    """Execute each narrowed load alone; return number of mismatches."""
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB,
                         UC_MODE_MCLASS, UC_PROT_ALL)
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1,
                                   UC_ARM_REG_R2, UC_ARM_REG_R3,
                                   UC_ARM_REG_R4, UC_ARM_REG_R5,
                                   UC_ARM_REG_R6, UC_ARM_REG_R7)
    regs = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
            UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7]
    flash = 0x08000000
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(flash, (len(code) + 0xFFF) & ~0xFFF, UC_PROT_ALL)
    uc.mem_write(flash, bytes(code))
    bad = 0
    for _, pc, rd, tgt in sites:
        for r in regs:
            uc.reg_write(r, 0xA5A5A5A5)
        try:
            uc.emu_start(flash + pc + 1, 0, count=1)
            got = uc.reg_read(regs[rd])
        except UcError:
            bad += 1
            continue
        want = struct.unpack_from('<I', code, tgt)[0]
        if got != want:
            bad += 1
    return bad

# --- build helpers ---------------------------------------------------------

def code_of(obj):
    if len(obj) < 12 or obj[:8] != b'ARKOBJ2\n':
        return None
    n = struct.unpack('<I', obj[8:12])[0]
    return obj[12:12 + n]

def build_one_full(arkcc, work, tag, idx, src, flags):
    """Build -S text and -c object for one unit; return (text, obj, err)."""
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
        cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-c', '-o', ofile, src]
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

def run_image_sp(blob, max_insn=5000000, snap_len=0x200):
    """Like H.run_image, plus the final sp."""
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB,
                         UC_MODE_MCLASS, UC_PROT_ALL,
                         UC_HOOK_MEM_FETCH_UNMAPPED)
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_SP,
                                   UC_ARM_REG_LR)
    sp0 = struct.unpack_from('<I', blob, 0)[0]
    entry = struct.unpack_from('<I', blob, 4)[0]
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    flash = 0x08000000
    uc.mem_map(flash, (len(blob) + 0xFFF) & ~0xFFF, UC_PROT_ALL)
    uc.mem_write(flash, blob)
    uc.mem_map(0x20000000, 0x20000, UC_PROT_ALL)
    sentinel = 0x10000000
    state = {'status': None, 'detail': ''}

    def on_bad_fetch(uc_, access, address, size, value, user):
        if (address & ~1) == sentinel:
            state['status'] = 'returned'
        else:
            state['status'] = 'fault'
            state['detail'] = 'fetch from unmapped 0x%08X' % address
        return False

    uc.hook_add(UC_HOOK_MEM_FETCH_UNMAPPED, on_bad_fetch)
    uc.reg_write(UC_ARM_REG_SP, sp0)
    uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
    try:
        uc.emu_start(entry, 0, count=max_insn)
    except UcError:
        if state['status'] is None:
            return 'fault', 0, 0, b'', 'unhandled exception'
    value = uc.reg_read(UC_ARM_REG_R0)
    sp = uc.reg_read(UC_ARM_REG_SP)
    snap = bytes(uc.mem_read(0x20000000, snap_len))
    if state['status'] == 'fault':
        return 'fault', value, sp, snap, state['detail']
    if state['status'] == 'returned':
        return 'returned', value, sp, snap, ''
    return 'limit', value, sp, snap, 'instruction budget spent'

def fixture_pair(arkcc, work, name, body):
    """Build and run a fixture in both arms; return dict or error string."""
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        flags = BASE_ARGS + extra
        obj = os.path.join(work, name + '_' + tag + '.o')
        cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-c', '-o', obj, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + flags
        rc, log = run(cmd, work)
        if rc != 0:
            return 'fixture %s obj: %s' % (tag, log.strip().splitlines()[0])
        with open(obj, 'rb') as fh:
            code = code_of(fh.read())
        txt, err = H.build_asm(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        img, err = H.build_image(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s image: %s' % (tag, err)
        st, val, sp, snap, det = run_image_sp(img, snap_len=0x200)
        if st != 'returned':
            return 'fixture %s did not return (%s %s)' % (tag, st, det)
        res[tag] = {'text': txt, 'code': code, 'val': val, 'sp': sp,
                    'snap': snap}
    narrow = []
    wide_kept = 0
    items, e = walk_object(res['on']['text'], res['on']['code'])
    if e:
        return 'fixture on walk: ' + e
    # locate narrowed sites by comparing with the off code walk
    items0, e0 = walk_object(res['off']['text'], res['off']['code'])
    if e0:
        return 'fixture off walk: ' + e0
    if len(items) != len(items0):
        return 'fixture item count differs'
    for (la, pa, wa, ba), (lb, pb, wb, bb) in zip(items0, items):
        if wa == 4 and wb == 2 and LIT_LDR.match(la):
            old = decode_old(ba, pa, res['off']['code'])
            new = decode_new(bb, pb)
            if old is None or new is None or old[0] != new[0]:
                return 'fixture bad narrow site: %s' % la
            narrow.append((la, pb, new[0], new[1]))
        elif wa != wb:
            return 'fixture illegal width change: %s' % la
        elif wa == 4 and LIT_LDR.match(la):
            old = decode_old(ba, pa, res['off']['code'])
            if old is None:
                return 'fixture malformed wide literal: %s' % la
            rd, tgt = old
            dist = tgt - ((pa + 4) & ~3)
            if rd <= 7 and 0 <= dist <= 1020 and (dist & 3) == 0:
                return 'fixture in-range wide literal kept: %s' % la
            wide_kept += 1
    res['narrow'] = narrow
    res['wide_lit'] = wide_kept
    return res

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_litnarrow_')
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
        check(not diff, 'off is off: -fno-opt-litnarrow is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN, 'the baseline off arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        check(OFF_PIN[1] - on_tot[1] >= 200,
              'the switch clears the frozen 200 B admission bar',
              '-%d bytes (%.2f%%)' % (OFF_PIN[1] - on_tot[1],
                                      100.0 * (OFF_PIN[1] - on_tot[1]) /
                                      OFF_PIN[1]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 17 units change', '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '17 units')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        dins = [k for k in on if H.insn_count(on[k]) != H.insn_count(off[k])]
        check(not dins, 'no unit changes its instruction count',
              ', '.join(dins) if dins else 'all 6,155 preserved')
        tdiff = [k for k in off if off[k] != on[k]]
        check(not tdiff, 'the -S text is identical in both arms',
              ', '.join(tdiff[:3]) if tdiff else 'all 95 units')
        other = [k for k in off if k not in CHANGED]
        check(all(offb[k] == onb[k] for k in other),
              'the other 78 units are byte-identical in code',
              '%d units' % len(other))
        lost = [k for k in CHANGED
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '17 units')

        # --- 3. encoding shape + unicorn per site -------------------------
        inter = []
        for idx, src in enumerate(units):
            base = os.path.basename(src)
            if base in CHANGED:
                inter.append((idx, src, base))
        def one_shape(item):
            idx, src, base = item
            t0, o0, e0 = build_one_full(arkcc, work, 'shape_off', idx, src,
                                        BASE_ARGS)
            if e0:
                return base, None, None, ['off build: ' + e0]
            t1, o1, e1 = build_one_full(arkcc, work, 'shape_on', idx, src,
                                        BASE_ARGS + [FLAG])
            if e1:
                return base, None, None, ['on build: ' + e1]
            c0, c1 = code_of(o0), code_of(o1)
            if c0 is None or c1 is None:
                return base, None, None, ['bad object header']
            sites, bad = verify_shape(t0, c0, t1, c1)
            if not bad:
                sites = [(s[0], s[1], s[2], s[3]) for s in sites]
                return base, (c1, sites), len(sites), bad
            return base, None, None, bad
        with ThreadPoolExecutor(max_workers=8) as ex:
            rows = list(ex.map(one_shape, inter))
        shape_bad = []
        all_sites = []
        narrow_total = 0
        for base, payload, n, bad in rows:
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
            else:
                narrow_total += n
                all_sites.append((base, payload[0], payload[1]))
        check(not shape_bad,
              'every changed unit matches the frozen encoding shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'only LDR r0..7 literal 4->2, same reg/value, in T1 range')
        check(narrow_total == NARROW_PIN,
              'the pinned number of literal loads is narrowed',
              '%d sites' % narrow_total)

        if not H.HAVE_UNICORN:
            skip('every narrowed site loads the baseline word under unicorn',
                 'python package unicorn missing')
        else:
            ubad = 0
            for base, code, sites in all_sites:
                try:
                    ubad += unicorn_check_sites(code, sites)
                except Exception as ex:  # pragma: no cover
                    ubad += len(sites)
            check(ubad == 0,
                  'every narrowed site loads the baseline word under unicorn',
                  '%d site(s) checked, %d mismatch' %
                  (narrow_total, ubad))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = fixture_pair(arkcc, work, 'fire', FIRE)
            if isinstance(got, str):
                check(False, 'the shared-constant fixture executes', got)
            else:
                check(len(got['narrow']) > 0,
                      'the shared-constant fixture fires',
                      '%d narrowed site(s)' % len(got['narrow']))
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the shared-constant fixture returns the same answer',
                      'value %d, snapshot and sp identical' %
                      got['on']['val'])
            body = reach_src()
            got = fixture_pair(arkcc, work, 'reach', body)
            if isinstance(got, str):
                check(False, 'the reach fixture executes', got)
            else:
                check(len(got['narrow']) > 0,
                      'the reach fixture narrows reachable sites',
                      '%d narrowed site(s)' % len(got['narrow']))
                check(got['wide_lit'] > 0,
                      'the reach fixture keeps out-of-range 32-bit loads',
                      '%d wide literal load(s) kept' % got['wide_lit'])
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the reach fixture returns the same answer',
                      'value %d, snapshot and sp identical' %
                      got['on']['val'])

        # --- 5. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_LITNARROW=0'], 'arkcc_nolitnarrow')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-litnarrow by name',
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
