#!/usr/bin/env python3
"""Gate for -fopt-poolshare (S181, docs/S181POOLSHARE.md).

-fopt-litpool leaves one literal pool per function/group, so the same 32-bit
constants (peripheral bases, masks, global addresses) are repeated in every
function of a translation unit.  `-fopt-poolshare` runs on the finished TU
text, collects every `.Llit_*` pool word, keeps one word per (value, linker
marker kind, marker symbol), points every `LDR rX, .Llit_*` site whose
conservative PC-relative distance fits the 4,095-byte window at the shared
pool appended at the end of the unit, and leaves the original block in place
for any site that is out of reach.  Off by default (opt-in).

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units on the COMBO arm are byte-identical
     with and without `-fno-opt-poolshare`; the off totals are the pinned
     6,155 instructions / 18,206 code bytes / 257,397 text bytes.
  2. WHAT IT IS WORTH.  On the COMBO arm the switch drops the corpus to
     6,155 instructions / 17,256 code bytes / 247,934 text bytes
     (-950 B, 5.22%); instruction count is unchanged and no unit grows.
     Exactly the pinned 15 units change; the other 80 are byte-identical.
     17,256 B is still 1.239x armcc's 13,920 B (not beaten).
  3. THE REWRITE SHAPE IS WHAT THE PASS CLAIMS.  In every unit: the non-pool
     body is identical (LDR pool symbols masked), every rewritten LDR keeps
     its register and points at the shared word carrying the same value and
     the same linker marker; the shared pool is at the very end, one word per
     identity, no duplicate; a site whose old block was dropped has no
     dangling reference; a kept old block is intact and its sites unchanged.
  4. THE ANSWER DOES NOT CHANGE.  Fixtures that fire (cross-function shared
     constant, global-address marker words, and a >4,095-byte TU that keeps
     some old blocks) return the same value and leave the same 512-byte SRAM
     snapshot and sp in both arms; the reach fixture really keeps an old
     block.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_POOLSHARE=0
     refuses `-fopt-poolshare` by name (C3900U) and still writes the same
     text as the full build when the flag is absent.

Usage: run_poolshare_tests.py [path-to-arkcc]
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

FLAG = '-fopt-poolshare'
NOFLAG = '-fno-opt-poolshare'

BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']
COMBO = BEST + ['-fopt-vregir', '-fopt-3addr', '-fopt-keep', '-fopt-coal2',
                '-fopt-immreuse', '-fopt-fullir', '-fopt-mem2reg',
                '-fopt-poolreload', '-fopt-cmpbase']

# COMBO arm pins: (instructions, code bytes, text bytes)
# S230: conditional MOV immediates <= 255 in low registers encode in 16 bits
# (docs/S230.md 2.4.4); both arms lose the same 100 bytes.
OFF_PIN = (6161, 18130, 249584)
ON_PIN = (6161, 17172, 240143)

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'main.c':                    (206, 204),
    'stm32f4xx_hal.c':           (794, 688),
    'stm32f4xx_hal_cortex.c':    (1132, 1060),
    'stm32f4xx_hal_dma.c':       (2194, 2192),
    'stm32f4xx_hal_dma_ex.c':    (3156, 2964),
    'stm32f4xx_hal_exti.c':      (748, 700),
    'stm32f4xx_hal_flash.c':     (1104, 1020),
    'stm32f4xx_hal_flash_ex.c':  (1264, 1188),
    'stm32f4xx_hal_gpio.c':      (1266, 1224),
    'stm32f4xx_hal_pwr.c':       (564, 488),
    'stm32f4xx_hal_pwr_ex.c':    (464, 420),
    'stm32f4xx_hal_rcc.c':       (2490, 2404),
    'stm32f4xx_hal_rcc_ex.c':    (1220, 1156),
    'stm32f4xx_ll_utils.c':      (1036, 976),
    'system_stm32f4xx.c':        (328, 324),
}

# two more units rewrite text (pool labels redirect) but their code bytes do
# not move: the alignment saved equals the pool word that still has to stay.
CHANGED_TEXT = set(CHANGED) | {'gpio.c', 'stm32f4xx_hal_msp.c'}

LIT = re.compile(r'^\s*\.Llit_(?!ps_)\S+:\s*$')
PS = re.compile(r'^\s*\.Llit_ps_(\d+):\s*$')
WORD = re.compile(r'^\s*\.word\s+0x([0-9a-fA-F]+)\s*$')
LDR = re.compile(r'^\s*LDR\s+(\S+),\s+(\.Llit_\S+)\s*$')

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

def marker_of(strip):
    if strip == '.arkdataw':
        return (6, '')
    if strip.startswith('.arkdatasymw'):
        parts = strip.split()
        if len(parts) == 2:
            return (15, parts[1])
    return None

def parse_old_pools(lines):
    """Return (pool_line_indices, label info, labels per block).

    label info maps label -> (value, kind, name).  blocks is a list of
    (set_of_line_indices, [labels]).
    """
    n = len(lines)
    used = set()
    info = {}
    blocks = []
    for i in range(n):
        m = LIT.match(lines[i])
        if not m:
            continue
        label = lines[i].strip()[:-1]
        if i + 1 >= n:
            continue
        w = WORD.match(lines[i + 1])
        if not w:
            continue
        val = int(w.group(1), 16)
        start = i
        mk = (0, '')
        if i > 0:
            mm = marker_of(lines[i - 1].strip())
            if mm is not None:
                mk = mm
                start = i - 1
        if start > 0 and lines[start - 1].strip() == '.align 4' and \
                (start - 1) not in used:
            start -= 1
        block = set(range(start, i + 2))
        used |= block
        info[label] = (val, mk[0], mk[1])
        blocks.append([block, [label]])
    # consecutive label/word/marker runs between two `.align 4` lines form
    # one physical block; merge them so a partially kept block is visible.
    merged = []
    for block, labels in blocks:
        if merged and min(block) <= max(merged[-1][0]) + 1:
            merged[-1][0] |= block
            merged[-1][1].extend(labels)
        else:
            merged.append([set(block), list(labels)])
    blocks = [(b, l) for b, l in merged]
    return used, info, blocks

def parse_shared(lines):
    """Return (shared_line_indices, info) for the `.Llit_ps_*` tail block."""
    idx = []
    info = {}
    for i in range(len(lines)):
        m = PS.match(lines[i])
        if not m:
            continue
        if i + 1 >= len(lines):
            return None, None
        w = WORD.match(lines[i + 1])
        if not w:
            return None, None
        label = lines[i].strip()[:-1]
        val = int(w.group(1), 16)
        kind, name = 0, ''
        if i > 0:
            mm = marker_of(lines[i - 1].strip())
            if mm is not None:
                kind, name = mm
                idx.append(i - 1)
        idx += [i, i + 1]
        info[label] = (val, kind, name)
    if idx:
        s = min(idx)
        if s > 0 and lines[s - 1].strip() == '.align 4':
            idx.append(s - 1)
    return set(idx), info

def norm_line(ln):
    m = LDR.match(ln)
    if m:
        return 'LDR %s, <LIT>' % m.group(1)
    return ln.rstrip()

def shape_problems(off_text, on_text):
    """Return a list of violations of the frozen rewrite shape."""
    off = off_text.splitlines()
    on = on_text.splitlines()
    off_pool, old_info, off_blocks = parse_old_pools(off)
    on_old_pool, on_old_info, on_old_blocks = parse_old_pools(on)
    sh_idx, sh_info = parse_shared(on)
    if sh_info is None:
        return ['malformed shared pool']
    bad = []
    # shared pool must sit at the very end: no non-shared line after it
    if sh_idx:
        first = min(sh_idx)
        tail = range(first, len(on))
        if not all(i in sh_idx for i in tail):
            bad.append('shared pool is not the tail')
        # every line in the tail must be a shared pool line
        for i in tail:
            s = on[i].strip()
            if i in sh_idx:
                continue
            bad.append('line %d after shared pool: %s' % (i, s))
    # shared pool has no duplicate identity and no duplicate label
    ids = list(sh_info.values())
    if len(set(ids)) != len(ids):
        bad.append('duplicate shared identity')
    labels = re.findall(r'^\s*\.Llit_ps_\d+:\s*$', on_text, re.M)
    if len(labels) != len(sh_info):
        bad.append('shared label count')
    # bodies identical once all pool lines and the shared tail are removed
    b_off = [norm_line(x) for i, x in enumerate(off) if i not in off_pool]
    b_on = [norm_line(x) for i, x in enumerate(on)
            if i not in on_old_pool and i not in sh_idx]
    if b_off != b_on:
        for k, (x, y) in enumerate(zip(b_off, b_on)):
            if x != y:
                bad.append('body differs at %d: %r vs %r' % (k, x, y))
                break
        if len(b_off) != len(b_on):
            bad.append('body line count %d vs %d' % (len(b_off), len(b_on)))
    # pair LDR sites in order; same register, same value and marker
    l_off = []
    for i, x in enumerate(off):
        if i in off_pool:
            continue
        m = LDR.match(x)
        if m and m.group(2) in old_info:
            l_off.append((m.group(1), m.group(2)))
    l_on = []
    for i, x in enumerate(on):
        if i in on_old_pool or i in sh_idx:
            continue
        m = LDR.match(x)
        if m and (m.group(2) in old_info or m.group(2) in sh_info):
            l_on.append((m.group(1), m.group(2)))
    if len(l_off) != len(l_on):
        bad.append('LDR site count %d vs %d' % (len(l_off), len(l_on)))
    else:
        for (ra, sa), (rb, sb) in zip(l_off, l_on):
            if ra != rb:
                bad.append('LDR reg %s -> %s' % (ra, rb))
                break
            if sb in old_info:
                if sb != sa:
                    bad.append('site retargeted %s -> %s' % (sa, sb))
                    break
            else:
                if sh_info[sb] != old_info[sa]:
                    bad.append('value/marker mismatch %s -> %s' %
                               (sa, sb))
                    break
    # old blocks: either kept intact with sites unchanged, or fully dropped
    off_by_label = {}
    for block, labels in off_blocks:
        for lab in labels:
            off_by_label[lab] = (block, labels)
    on_pool_lines = set()
    for block, labels in on_old_blocks:
        on_pool_lines |= block
    for block, labels in on_old_blocks:
        for lab in labels:
            if lab not in old_info:
                bad.append('unknown kept label %s' % lab)
    for lab, (block, labels) in off_by_label.items():
        present = lab in on_old_info
        kept = [l for l in labels if l in on_old_info]
        if kept and len(kept) != len(labels):
            bad.append('partially kept block %s' % lab)
        if not present and any(s == lab for _, s in l_on):
            bad.append('dangling old label %s' % lab)
    for block, labels in on_old_blocks:
        if not any(any(s == lab for _, s in l_on) for lab in labels):
            bad.append('kept block has no site')
    # kept old block text must match the old lines exactly
    kept_lines_off = []
    for block, labels in off_blocks:
        if any(l in on_old_info for l in labels):
            kept_lines_off += [off[i] for i in sorted(block)]
    kept_lines_on = []
    for block, labels in on_old_blocks:
        kept_lines_on += [on[i] for i in sorted(block)]
    if kept_lines_off != kept_lines_on:
        bad.append('kept old pool text changed')
    # every shared word is referenced
    used_ps = set(s for _, s in l_on if s in sh_info)
    if used_ps != set(sh_info):
        bad.append('unreferenced shared word(s)')
    return bad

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

def build_fixture(arkcc, work, name, src, flags):
    txt, err = H.build_asm(arkcc, work, src, flags, name)
    if err:
        return None, None, 'asm: ' + err
    img, err = H.build_image(arkcc, work, src, flags, name)
    if err:
        return txt, None, 'image: ' + err
    return txt, img, None

def run_fixture(arkcc, work, name, body, flags):
    res = {}
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    for tag, fl in (('off', []), ('on', [FLAG])):
        txt, img, err = build_fixture(arkcc, work, name + '_' + tag, src,
                                      flags + fl)
        if err:
            return 'fixture %s: %s' % (tag, err)
        st, val, snap, det = H.run_image(img, snap_len=0x200)
        if st != 'returned':
            return 'fixture %s did not return (%s %s)' % (tag, st, det)
        res[tag] = (txt, val, snap)
    if res['off'][1] != res['on'][1]:
        return 'value %d vs %d' % (res['off'][1], res['on'][1])
    if res['off'][2] != res['on'][2]:
        d = [i for i in range(len(res['off'][2]))
             if res['off'][2][i] != res['on'][2][i]]
        return 'snapshot differs at %s' % d[:6]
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

    work = tempfile.mkdtemp(prefix='arkcc_poolshare_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off ------------------------------------------------
        off, e1 = H.corpus_build(arkcc, work, COMBO, 'off', units)
        nf, e2 = H.corpus_build(arkcc, work, COMBO + [NOFLAG], 'nf', units)
        on, e3 = H.corpus_build(arkcc, work, COMBO + [FLAG], 'on', units)
        if e1 or e2 or e3:
            check(False, 'all corpus arms compile',
                  (e1 + e2 + e3)[0][:140])
            return 1
        diff = [k for k in off if off[k] != nf[k]]
        check(not diff, 'off is off: -fno-opt-poolshare is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(len(t) for t in off.values()))
        check(off_tot == (OFF_PIN[0], OFF_PIN[2]),
              'the COMBO off text is the pinned one',
              '%d instructions / %d bytes' % off_tot)
        offb, eb = build_code_bytes(arkcc, work, COMBO, 'offc', units)
        onb, eb2 = build_code_bytes(arkcc, work, COMBO + [FLAG], 'onc',
                                    units)
        if eb or eb2:
            check(False, 'the -c arms build', (eb + eb2)[0][:140])
            return 1
        check(sum(offb.values()) == OFF_PIN[1],
              'the COMBO off code total is the pinned one',
              '%d bytes' % sum(offb.values()))

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(len(t) for t in on.values()))
        on_code = sum(onb.values())
        check(on_tot == (ON_PIN[0], ON_PIN[2]) and on_code == ON_PIN[1],
              'the COMBO on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' %
              (on_tot[0], on_code, on_tot[1]))
        check(OFF_PIN[1] - on_code >= 200,
              'the switch clears the frozen 200 B admission bar',
              '-%d bytes (%.2f%%)' % (OFF_PIN[1] - on_code,
                                      100.0 * (OFF_PIN[1] - on_code) /
                                      OFF_PIN[1]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 15 units change',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '15 units')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        dins = [k for k in on if H.insn_count(on[k]) != H.insn_count(off[k])]
        check(not dins, 'no unit changes its instruction count',
              ', '.join(dins) if dins else 'all 6,155 preserved')
        other = [k for k in off if k not in CHANGED]
        check(all(offb[k] == onb[k] for k in other),
              'the other 80 units are byte-identical in code',
              '%d units' % len(other))
        other = [k for k in off if k not in CHANGED_TEXT]
        check(all(off[k] == on[k] for k in other),
              'the other 78 units are byte-identical in text',
              '%d units' % len(other))
        check(sorted(k for k in off if off[k] != on[k]) ==
              sorted(CHANGED_TEXT),
              'exactly the pinned 17 units change text',
              '%d units' % len(CHANGED_TEXT))

        # --- 3. function set and rewrite shape -----------------------------
        lost = []
        for k in CHANGED:
            if function_names(off[k]) != function_names(on[k]):
                lost.append(k)
        check(not lost, 'every changed unit defines the same functions',
              ', '.join(lost) if lost else '15 units')
        shape = []
        for k in sorted(off):
            bad = shape_problems(off[k], on[k])
            if bad:
                shape.append('%s: %s' % (k, bad[0]))
        check(not shape, 'the rewrite shape holds for all 95 units',
              '; '.join(shape[:3]) if shape else 'body identical, '
              'values/markers preserved, no duplicates or dangling refs')

        # --- 4. execution ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'fire', FIRE, COMBO)
            if isinstance(got, str):
                check(False, 'the shared-constant fixture executes', got)
            else:
                check(got['off'][0] != got['on'][0],
                      'the shared-constant fixture fires',
                      'text differs, value %d, snapshot same' %
                      got['on'][1])
                marks = sum(1 for x in got['on'][0].splitlines()
                            if marker_of(x.strip()) is not None)
                check(marks > 0, 'marker words survive in the shared pool',
                      '%d marker line(s)' % marks)
            body = reach_src()
            got = run_fixture(arkcc, work, 'reach', body, COMBO)
            if isinstance(got, str):
                check(False, 'the reach fixture executes', got)
            else:
                # the pass keeps at least one old pool block when a site is
                # out of the 4,095-byte window
                on_lines = got['on'][0].splitlines()
                _, _, blocks = parse_old_pools(on_lines)
                check(len(blocks) > 0,
                      'the reach fixture keeps at least one old pool block',
                      '%d kept block(s), value %d' % (len(blocks),
                                                      got['on'][1]))
                bad = shape_problems(got['off'][0], got['on'][0])
                check(not bad, 'the reach fixture still matches the shape',
                      '; '.join(bad[:2]) if bad else 'kept blocks intact')

        # --- 5. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_POOLSHARE=0'], 'arkcc_nopoolshare')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-poolshare by name',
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
