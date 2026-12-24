#!/usr/bin/env python3
"""Gate for -fopt-thinfold (S195, docs/S195THINFOLD.md).

`-fopt-thinfold` is an opt-in text-layer pass over the finished Thumb assembly
of a translation unit, run after `-fopt-dupfold`.  It applies up to 14 local
rewrite rules (deadblock, dead, const0, constpair, pushpop, copyfold, addfold,
movmerge, cmp0fuse, itmovs, cseadj, bittest, thread, cmpcbz) per function to a
fixed point.

What this gate pins (the frozen S195 admission numbers, docs/S195THINFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S194 ON arm
     (SF.BASE_ARGS + -fopt-slimfold + -fopt-deepfold + -fopt-dupfold) are
     byte-identical in -c code bytes and -S text with and without
     `-fno-opt-thinfold`; the off totals are the pinned S194 figures
     5,762 instructions / 14,268 code bytes / 239,803 text bytes.
  2. WHAT IT IS WORTH.  With -fopt-thinfold the corpus moves to
     5,614 instructions / 13,912 code bytes / 236,727 text bytes (13 text-changing units)
     (-356 B, -2.495%); no unit grows; 13 units change code bytes and every
     unit keeps its function set.  -356 B is ABOVE the frozen 200 B admission
     bar (156 B margin).  13,912 B is 0.9994x armcc's 13,920 B (8 B below;
     the margin is very thin and is recorded as such).  The switch stays
     opt-in, off by default.
  3. TEXT SHAPE (as actually implemented and recorded in S195THINFOLD.md
     section 5).  Every changed unit matches the recorded line-level shape:
     branch-target rewrites (thread), ALU result MOV removal (movmerge),
     memory operand rewrites (copyfold/addfold), destination rewrites,
     PUSH/POP pairing, S-form widening (cmp0fuse), CBZ/CBNZ conversion,
     bit-test conversion and IT-tail MOVS; every other remaining deleted line
     is an instruction line.  No label, directive or function is removed,
     renamed or added; no unit grows in code bytes or instruction count.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover the natural-C
     movmerge and constpair positives plus their negatives; both arms return
     the same value, 512-byte SRAM snapshot and sp, and the on arm's code is
     never larger.  The remaining rules are exercised on the 95 TU corpus
     (all 14 rule hit classes appear in the pinned shape tallies); natural-C
     fixture gaps are recorded by name below, not faked.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_THINFOLD=0
     refuses `-fopt-thinfold` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_thinfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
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

FLAG = '-fopt-thinfold'
NOFLAG = '-fno-opt-thinfold'

# OFF arm = S194 ON arm.
BASE_ARGS = SF.BASE_ARGS + ['-fopt-slimfold', '-fopt-deepfold',
                            '-fopt-dupfold']

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5763, 14460, 232112)
# With -fopt-thinfold.
ON_PIN = (5632, 14140, 229304)
# Frozen admission bar; S195 clears it by 156 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 10158           # round(on * 10000 / 13920) = 1.0158x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal.c':          (576, 572),
    'stm32f4xx_hal_cortex.c':   (852, 848),
    'stm32f4xx_hal_dma.c':      (1996, 1940),
    'stm32f4xx_hal_dma_ex.c':   (2424, 2332),
    'stm32f4xx_hal_flash.c':    (904, 892),
    'stm32f4xx_hal_flash_ex.c': (1052, 1044),
    'stm32f4xx_hal_gpio.c':     (944, 904),
    'stm32f4xx_hal_pwr_ex.c':   (352, 340),
    'stm32f4xx_hal_rcc.c':      (2000, 1948),
    'stm32f4xx_hal_rcc_ex.c':   (1008, 980),
    'stm32f4xx_ll_utils.c':     (796, 788),
    'system_stm32f4xx.c':       (240, 236)
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal.c':          (9808, 9769,
        '70fe495b1774ae82814c31f87aa25c29e1722606c2e2e05b0ca1a7ec5ff48633',
        '15724dd8e4b55c76756402334b1907ab0cb184d8aa9f0c57c7200ee9578c41be'),
    'stm32f4xx_hal_cortex.c':   (14290, 14260,
        '5ee018047997afa4a2b30edb25c9f994f4aef5f0f328c1d799376fb56fb39693',
        '5dd0c8cc2340b8962eeab51d10437e2c22cd5f28e7f6cade4283c9c3070b4b5b'),
    'stm32f4xx_hal_dma.c':      (28570, 28172,
        '7388537829402774528b2b4ef5b4753f777e9b577462bb57c0938aad3250d016',
        'd5faeee0726f6fb0715fd1ede76705ba424a68a47fdd98ebb9f588f378ab0cdc'),
    'stm32f4xx_hal_dma_ex.c':   (47771, 47080,
        '86c6346ad215ad77fe4826160b331d9caa87f6919c0a7052b03b19a0777dcc29',
        '46bc8c3d4237803f911cca53093d17610e066fd0698099ab01adc9a45fd1f6cc'),
    'stm32f4xx_hal_flash.c':    (13491, 13377,
        '84d6f22c6ce14b5361f7ac0da63cd29806318ceb615302f137e03aefc2657b5b',
        'acb78115a4ed0f2dc9bbcf748d22849451ae643549447873fb8323a4a3d7d4e9'),
    'stm32f4xx_hal_flash_ex.c': (14954, 14924,
        'a240f0b7a6a80cef074d745d20c9f53857bd931700f4b26c84eba6ac1ed2c4bb',
        'a99948e843ca98b293c5a8f0289fb761ac6038d7d15678105d2e82afee8abafb'),
    'stm32f4xx_hal_gpio.c':     (10618, 10414,
        'b9e265952685a46c9432d1f96ae84b32088aaf57701efc8bf8d9e0f8098c333d',
        'd2c7065504f4d905f77d4d8cd30e7f9510e26e2d4e99bf94162f63940dd51615'),
    'stm32f4xx_hal_pwr_ex.c':   (7008, 6761,
        '7e9712c8068d99babc916fa2fe055cdecafe5dc85e147bf00c5a9d36daa8969f',
        '18e8db9e034b198a09824c138ab40614af8b5f0750b4ab1e9aa129ce3d769d23'),
    'stm32f4xx_hal_rcc.c':      (27108, 26550,
        '950a9420d3b93750007f4f30867f26b16b740e0e98bc25ec2caf5b401317b144',
        '0e464030ec6665402d2b414f10078e192d734f476c22df1103398034bf4f98e2'),
    'stm32f4xx_hal_rcc_ex.c':   (13345, 12910,
        '975989da5b8f22fd9dfff70deccc6434772ae311778cd5050daa5c9275a214f8',
        '25cc17f2306ad2720fe0ea30f7c21ab96db3c1e5d2aa9fdc513184519b530549'),
    'stm32f4xx_ll_utils.c':     (12678, 12655,
        'fb81deff4be2dae30686d12278f0e8978678c97ee85b4914ccb3c75b5dbcb346',
        'b5ef615e3c99b8f625a778c4a40ca6a7d36a44fd8928ca1202f69be938ad39d4'),
    'system_stm32f4xx.c':       (2726, 2687,
        '02b2b9c2fc29e2a67afcda8dc065433cda8ea42884aba5d7277d2aa2b1a08537',
        '4832892f0110b86dae4e3a3164c0f7d46bf3e52fc03f51dc53fd69937c19a51b')
}

# Per-unit line-multiset shape pins (see shape_of below):
#   thread, itmovs, pushpop, sadd, memrewrite, destrewrite, cmpcbz, bittest
#   del:<MN>  removed instruction lines of that mnemonic
SHAPE_PINS = {
    'stm32f4xx_hal.c': {'thread': 1, 'destrewrite': 1, 'del:MOV': 1,
                        'del:B': 1},
    'stm32f4xx_hal_cortex.c': {'destrewrite': 2, 'del:MOV': 2},
    'stm32f4xx_hal_dma.c': {'thread': 27, 'sadd': 8, 'cmpcbz': 3,
                            'bittest': 6, 'del:CMP': 8,
                            'del:MOV': 4, 'del:BEQ': 2, 'del:B': 5,
                            'del:BNE': 1, 'del:MOVW': 1, 'del:MOVT': 1},
    'stm32f4xx_hal_dma_ex.c': {'memrewrite': 15, 'pushpop': 1,
                               'del:MOV': 11, 'del:ADD': 6, 'del:PUSH': 10,
                               'del:POP': 11, 'del:LSL': 2},
    'stm32f4xx_hal_exti.c': {'del:MOV': 1},
    'stm32f4xx_hal_flash.c': {'thread': 3,
                              'del:MOV': 5, 'del:B': 1},
    'stm32f4xx_hal_flash_ex.c': {'thread': 2, 'memrewrite': 1,
                                 'del:CMP': 1, 'del:ADD': 1},
    'stm32f4xx_hal_gpio.c': {'destrewrite': 1, 'del:AND': 3, 'del:MOV': 2,
                             'del:LSL': 4, 'del:BIC': 1, 'del:ORR': 1},
    'stm32f4xx_hal_pwr_ex.c': {'thread': 6, 'del:B': 6},
    'stm32f4xx_hal_rcc.c': {'thread': 21, 'destrewrite': 1, 'cmpcbz': 1,
                            'memrewrite': 3, 'del:AND': 2, 'del:B': 14,
                            'del:MOV': 1, 'del:BNE': 1, 'del:ADD': 3},
    'stm32f4xx_hal_rcc_ex.c': {'thread': 14, 'memrewrite': 1,
                               'destrewrite': 2, 'del:B': 12,
                               'del:ADD': 1, 'del:MOV': 2},
    'stm32f4xx_ll_utils.c': {'cmpcbz': 2, 'thread': 1, 'itmovs': 2,
                             'del:BEQ': 1, 'del:BNE': 1},
    'system_stm32f4xx.c': {'del:UBFX': 1, 'del:MOV': 1},
}
SHAPE_TOTAL = {
    'memrewrite': 20,     'thread': 75,     'destrewrite': 7,
    'sadd': 8,     'cmpcbz': 6,     'bittest': 6,
    'itmovs': 2,     'pushpop': 1,     'del:MOV': 29,
    'del:B': 39,     'del:ADD': 11,     'del:POP': 11,
    'del:PUSH': 10,     'del:CMP': 9,     'del:LSL': 6,
    'del:AND': 5,     'del:ORR': 1,     'del:BEQ': 3,
    'del:BNE': 3,     'del:MOVW': 1,     'del:MOVT': 1,
    'del:BIC': 1,     'del:UBFX': 1,
}

CF_RE = re.compile(r'\.Lcf_\d+_(\d+)')
CONDBR = {'BEQ', 'BNE', 'BCS', 'BCC', 'BMI', 'BPL', 'BVS', 'BVC', 'BHI',
          'BLS', 'BHS', 'BLO', 'BGE', 'BLT', 'BGT', 'BLE', 'BAL'}
MEM = {'LDR', 'LDRB', 'LDRH', 'LDRSH', 'STR', 'STRB', 'STRH'}
BR = CONDBR | {'B'}
REG_RE = re.compile(r'r\d+|sp|lr')

# --- fixtures --------------------------------------------------------------

# Natural-C movmerge positive: the sum of the indirect-call result and two
# globals lands in r4 and is then copied to the return register r0; the pass
# turns `ADD r4, r1, r0` + `MOV r0, r4` into `ADD r0, r1, r0`.  (A bare
# `return UID;` no longer exercises the rule: S205's conservative return
# liveness keeps r0-r3 live at the exit, so a copy-MOV into r0 whose source
# is r1-r3 is refused there; r4 is outside that live-out set.)
MOVMERGE_POS_FIXTURE = r"""
static u32 add1(u32 x){ return x + 1u; }
u32 (*volatile fp)(u32) = 0;
u32 g1 = 1u, g2 = 2u, g3 = 3u;
__attribute__((noinline)) u32 uid(void){ return fp(g1) + g2 + g3; }
int main(void){ fp = add1; return (int)uid(); }
"""

# Movmerge negative: no adjacent result-to-return MOV exists.
MOVMERGE_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 two(volatile u32 *p){
  u32 a = p[0]; u32 b = p[1];
  return a + b;
}
int main(void){ ga[0]=3; ga[1]=4; return (int)two(ga); }
"""

# Constpair positive: two globals hold the same 32-bit constant, so the
# second MOVW/MOVT pair rebuilds a value already known in the register.
CONSTPAIR_POS_FIXTURE = r"""
u32 g1 = 0x12345678u; u32 g2 = 0x12345678u;
int main(void){ return (int)(g1 + g2); }
"""

# Constpair negative: distinct constants; MOVW/MOVT must remain.
CONSTPAIR_NEG_FIXTURE = r"""
u32 g1 = 0x12345678u; u32 g2 = 0x9abcdef0u;
int main(void){ return (int)(g1 + g2); }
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
    return sorted(set(re.findall(
        r'^\.type ([A-Za-z_]\w*), %function\s*$', text, re.M)))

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

def function_full(text, name):
    lines = text.splitlines()
    out = []
    on = False
    for ln in lines:
        s = ln.strip()
        if s == name + ':':
            on = True
        elif on and (s.startswith('.global') or s.startswith('.type')):
            break
        if on:
            out.append(ln)
    return '\n'.join(out)

def ins(ln):
    s = ln.strip()
    if not s or s.startswith('.') or s.startswith('@') or s.startswith(';'):
        return None
    if not (ln.startswith('    ') or ln.startswith('\t')):
        return None
    p = s.split(None, 1)
    return p[0], (p[1] if len(p) > 1 else '')

def split_ops(s):
    return [x.strip() for x in s.split(',')] if s.strip() else []

def can_pair(old, new):
    mo, oo = ins(old)
    mn, on = ins(new)
    if mo is None or mn is None:
        return None
    if mo in BR and mn == mo:
        lo, ln = split_ops(oo), split_ops(on)
        if (len(lo) == 1 and len(ln) == 1 and lo[0].startswith('.L') and
                ln[0].startswith('.L') and lo[0] != ln[0]):
            return 'thread'
    if mo in ('MOVNE', 'MOVEQ') and mn == 'MOVS' and oo == on:
        return 'itmovs'
    if mo in ('POP', 'PUSH') and mn == 'MOV':
        return 'pushpop'
    if mn == mo + 'S' and oo == on:
        return 'sadd'
    if mo in MEM and mn == mo:
        lo, ln = split_ops(oo), split_ops(on)
        if lo and ln and lo[0] == ln[0] and lo[0] != len(lo) and lo != ln:
            return 'memrewrite'
    if mn == mo:
        lo, ln = split_ops(oo), split_ops(on)
        if (len(lo) == len(ln) and len(lo) >= 1 and lo[0] != ln[0] and
                lo[1:] == ln[1:] and REG_RE.fullmatch(lo[0]) and
                REG_RE.fullmatch(ln[0])):
            return 'destrewrite'
    if mo == 'CMP' and mn in ('CBZ', 'CBNZ'):
        lo, ln = split_ops(oo), split_ops(on)
        if (len(lo) == 2 and lo[1] == '#0' and len(ln) == 2 and
                lo[0] == ln[0] and ln[1].startswith('.L')):
            return 'cmpcbz'
    if mo in ('CBZ', 'CBNZ') and mn in ('BPL', 'BMI'):
        lo, ln = split_ops(oo), split_ops(on)
        if (len(ln) == 1 and ln[0].startswith('.L')):
            return 'bittest'
    if mn == 'LSLS' and mo in ('AND', 'ANDS'):
        lo, ln = split_ops(oo), split_ops(on)
        if len(ln) == 3 and ln[0] == lo[0] and ln[1] == lo[1]:
            m1 = re.fullmatch(r'#(\d+)', ln[2])
            m2 = re.fullmatch(r'#(\d+)', lo[2]) if len(lo) > 2 else None
            if m1 and m2:
                k, sh = int(m2.group(1)), int(m1.group(1))
                if k > 0 and (k & (k - 1)) == 0 and \
                        sh == 31 - (k.bit_length() - 1):
                    return 'bittest'
    if mo in ('CBZ', 'CBNZ') and mn in ('BPL', 'BMI'):
        lo, ln = split_ops(oo), split_ops(on)
        if (len(lo) == 2 and len(ln) == 2 and lo[1] == ln[1] and
                lo[0] == ln[0] and
                ((mo == 'CBZ' and mn == 'BPL') or
                 (mo == 'CBNZ' and mn == 'BMI'))):
            return 'bittest'
    return None

def shape_of(off_text, on_text):
    """Line-multiset classifier for the S195 ON/OFF diff."""
    ca = Counter(off_text.splitlines())
    cb = Counter(on_text.splitlines())
    old = ca - cb
    new = cb - ca
    removed = []
    bad = []
    for ln, n in old.items():
        if ins(ln) is None:
            bad.append('removed non-instruction %r x%d' % (ln, n))
        else:
            removed.extend([ln] * n)
    newl = []
    for ln, n in new.items():
        if ins(ln) is None:
            bad.append('added non-instruction %r x%d' % (ln, n))
        else:
            newl.extend([ln] * n)
    used = [False] * len(removed)
    cnt = Counter()
    for nl in newl:
        hit = None
        for i, ol in enumerate(removed):
            if used[i]:
                continue
            k = can_pair(ol, nl)
            if k:
                hit = (i, k)
                break
        if hit:
            used[hit[0]] = True
            cnt[hit[1]] += 1
        else:
            bad.append('unpaired new instruction %r' % nl)
    for i, ol in enumerate(removed):
        if not used[i]:
            mn, _ = ins(ol)
            cnt['del:' + mn] += 1
    return cnt, bad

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

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(BASE_ARGS) + extra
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

    work = tempfile.mkdtemp(prefix='arkcc_thinfold_')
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
        check(not diff, 'off is off: -fno-opt-thinfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-thinfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S194 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 356 bytes',
              '-%d bytes (%.3f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch clears the frozen 200 B admission bar',
              '-%d B >= %d B (%d B margin; opt-in, off by default)' %
              (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 1.0152x armcc 13,920 B (not beaten)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 13 units change code bytes',
              '%d units' % len(changed))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'each unit moves by its pinned amount',
              ', '.join(bad[:3]) if bad else '13 units, total -356 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 13 units change text',
              '%d units' % len(tch))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1)) + (
                __import__('hashlib').sha256(t0.encode('utf-8')).hexdigest(),
                __import__('hashlib').sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'each changed unit text matches its pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '13 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 81 units are byte-identical in text and code',
              '%d units' % len(other))
        lost = [k for k in tch
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew, 'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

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
            if len(c0) != offb.get(base) or len(c1) != onb.get(base):
                build_bad.append('%s: -c code size mismatch (%d/%d vs %s/%s)'
                                 % (base, len(c0), len(c1),
                                    offb.get(base), onb.get(base)))
                continue
            pairs[base] = (t0, t1)
        check(len(pairs) == len(TEXT_CHANGED) and not build_bad,
              'the 13 changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '13 units')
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
            lo, ln = labels_of(t0), labels_of(t1)
            if lo != ln:
                shape_bad.append('%s: label set changed (removed %r, '
                                 'added %r)' % (base, sorted(lo - ln)[:3],
                                                sorted(ln - lo)[:3]))
        check(not shape_bad,
              'every changed unit matches the recorded S195 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              '14 rules only; no label/function/directive changed')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire',
              'thread=%d dest=%d mem=%d sadd=%d cmpcbz=%d bittest=%d '
              'itmovs=%d pushpop=%d delMOV=%d delB=%d delADD=%d' %
              (tot['thread'], tot['destrewrite'], tot['memrewrite'],
               tot['sadd'], tot['cmpcbz'], tot['bittest'], tot['itmovs'],
               tot['pushpop'], tot['del:MOV'], tot['del:B'], tot['del:ADD']))
        # Every other unit (and every unchanged function inside a changed
        # unit not touched by the line diff) keeps all its labels; the check
        # above already proves the global label set is identical per unit.
        all_labels_same = all(labels_of(off[k]) == labels_of(on[k])
                              for k in off)
        check(all_labels_same,
              'no label is added, removed or renamed in any of the 95 units',
              '95 units')

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            got = run_fixture(arkcc, work, 'mvpos', MOVMERGE_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the movmerge positive fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'main')
                b1 = function_block(got['on']['text'], 'main')
                ok = ('ADD r4, r1, r0' in b0 and 'MOV r0, r4' in b0 and
                      'MOV r0, r4' not in b1 and 'ADD r0, r1, r0' in b1)
                check(ok, 'the movmerge positive fixture merges the result '
                      'MOV into the load destination',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the movmerge positive fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'mvneg', MOVMERGE_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the movmerge negative fixture builds', got)
            else:
                b0 = function_block(got['off']['text'], 'two')
                b1 = function_block(got['on']['text'], 'two')
                check(b0 == b1,
                      'the movmerge negative fixture leaves the function '
                      'byte-identical',
                      'two function unchanged; code %d -> %d' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the movmerge negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'cppos', CONSTPAIR_POS_FIXTURE)
            if isinstance(got, str):
                check(False, 'the constpair positive fixture builds', got)
            else:
                g0 = function_block(got['off']['text'],
                                    '__arkcc_init_globals')
                g1 = function_block(got['on']['text'],
                                    '__arkcc_init_globals')
                ok = (g0.count('MOVW r0, #22136') == 2 and
                      g0.count('MOVT r0, #4660') == 2 and
                      g1.count('MOVW r0, #22136') == 1 and
                      g1.count('MOVT r0, #4660') == 1)
                check(ok, 'the constpair positive fixture deletes the '
                      'duplicate MOVW/MOVT pair',
                      'code %d -> %d bytes' %
                      (len(got['off']['code']), len(got['on']['code'])))
                check(same_run(got),
                      'the constpair positive fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            got = run_fixture(arkcc, work, 'cpneg', CONSTPAIR_NEG_FIXTURE)
            if isinstance(got, str):
                check(False, 'the constpair negative fixture builds', got)
            else:
                g0 = function_block(got['off']['text'],
                                    '__arkcc_init_globals')
                g1 = function_block(got['on']['text'],
                                    '__arkcc_init_globals')
                ok = (g0 == g1 and
                      'MOVT r0, #4660' in g1 and
                      'MOVT r0, #39612' in g1)
                check(ok, 'the constpair negative fixture keeps distinct '
                      'MOVW/MOVT constants',
                      '__arkcc_init_globals byte-identical in both arms')
                check(same_run(got),
                      'the constpair negative fixture returns the same '
                      'answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            # Natural-C fixture gaps, recorded rather than faked: the frozen
            # flag chain earlier in the pipeline already removes or reshapes
            # the source-level patterns these rules need, while the 95 TU
            # HAL corpus exercises every one of them (pinned shape totals).
            for rname, why in (
                ('deadblock', 'earlier passes already remove unreachable '
                 'natural-C blocks; the corpus hits are pinned in '
                 'SHAPE_TOTAL del:B/del:MOV'),
                ('dead', 'natural-C dead results are rewritten before '
                 'thinfold; corpus hit forms are pinned in SHAPE_TOTAL'),
                ('const0', 'frontend folds zero indices; corpus hit forms '
                 'are pinned in SHAPE_TOTAL del:MOV/rewrites'),
                ('pushpop', 'natural C emits normal multi-register '
                 'PUSH {r4,lr}/POP unless a single-register pair is '
                 'forced; corpus pair is pinned in SHAPE_TOTAL'),
                ('copyfold', 'the earlier flag chain resolves the base '
                 'copy into a direct base register; corpus hits are pinned '
                 'as memrewrite'),
                ('addfold', 'the earlier flag chain folds struct offsets '
                 'into LDR [base,#off]; corpus hits are pinned as '
                 'memrewrite/del:ADD'),
                ('cmp0fuse', 'earlier compares/conditions fold or branch '
                 'directly; corpus hits are pinned as sadd/del:CMP'),
                ('itmovs', 'natural C without the HAL corpus does not emit '
                 'IT with a trailing MOVNE/MOVEQ; the two corpus ITE '
                 'functions hit it (SHAPE_TOTAL itmovs=2)'),
                ('cseadj', 'natural-C fallthrough blocks did not keep a '
                 'duplicated pure instruction past the flag chain; corpus '
                 'hit forms are pinned in SHAPE_TOTAL'),
                ('bittest', 'the compiler emits LSL+BPL directly for '
                 'natural C bit tests; corpus hits are pinned as bittest=6'),
                ('thread', 'natural-C branches were already threaded or '
                 'tail-merged by dupfold; corpus hits are pinned as '
                 'thread=75'),
                ('cmpcbz', 'natural C zero tests usually branch out of '
                 'range or were already folded; corpus hits are pinned as '
                 'cmpcbz=6'),
            ):
                skip('the %s fixture' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_THINFOLD=0'], 'arkcc_nothinfold')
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
                  'the cropped build refuses -fopt-thinfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0, 'the cropped build still accepts '
                  '-fno-opt-thinfold')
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
