#!/usr/bin/env python3
"""Gate for the S213 -O2 preset (docs/S213O2PRESET.md).

-O2 and -O3 now expand the 79-flag chain (S206 77 + S218 `chainpred` + S219
`tidy`) plus the three S208 passes (inline1, deadload, reload) = 82 flags.
-O1 keeps its 38 flags, -fopt-all keeps the 79-flag set (S213 section 3.7:
the three passes are NOT added to it), and -fno-opt-all clears all 82 so
`-O2 -fno-opt-all` stays the "preset all off" arm it always was.

An explicit per-pass `-fopt-*` / `-fno-opt-*` anywhere on the command line
still puts the driver in manual mode: `-O2` then does NOT expand the preset,
so `-O2 -fno-opt-inline1` is the manual-mode probe (all off), not "the -O2
preset without inline1".  The OFF arm below is therefore the explicit
79-flag chain (`-O2` + 79 `-fopt-*`), and the single-off arms are the
explicit 82-flag chain with one `-fno-opt-*` appended.

What this gate pins (the frozen S213 section 3 criteria):

  1. PRESET VECTOR.  `-v` reports the exact 82-bit vector for -O0/-O1/-O2/
     -O3, -O2 -fopt-fold, -O1 -fopt-fold, -O1 -fopt-all, -O2 -fno-opt-all,
     -O2 -fno-opt-fold, and the manual-mode probes -O2 -fopt-inline1 and
     -O2 -fno-opt-inline1.
  2. TOTAL PINS.  95 TU totals (instructions / code bytes / text chars):

       ON   -O2                      4,908 /  12,156 / 200,167  (S219)
       OFF  -O2 + 79 explicit flags  5,026 /  12,416 / 205,869  (S219)
       -O2 -fno-opt-all             47,386 / 106,620 / 894,165  (S217)
       -O2 -fno-opt-fold             5,675 /  14,480 / 226,431  (S219)
       single off: noinline1         4,959 /  12,268 / 204,027  (S219)
                   nodeadload         4,935 /  12,220 / 201,241  (S219)
                   noreload           4,947 /  12,240 / 200,920  (S219)

     S219 (tidy: local peephole cleanup, 9 units) moves every arm above
     that carries `-fopt-tidy` (ON, OFF, O2nofold, noinline1, nodeadload,
     noreload); O2noall does not carry the chain and stays at its S217
     pin.  S218 (chainpred, dma_ex only) had moved every arm carrying
     `-fopt-chainpred`; S217 (cmphoist stage-H r12 reuse) had moved every
     arm carrying `-fopt-cmphoist`.

  3. OFF IS OFF / EQUIVALENCE.  `-O2` + 82 explicit flags is sha256-identical
     to `-O2` per unit; `-O2` + 82 explicit flags with the three `-fno-opt-*`
     appended is byte-identical in text and code to the OFF arm on all 95
     units; `-O2` + 79 explicit flags is the OFF arm.
  4. PER-UNIT SHAPE.  Exactly the 9 units of section 2.6 change, by their
     pinned (insns, code bytes, text chars) and ON text sha256; all 9 change
     code bytes; the other 86 are byte-identical; no unit grows in code or
     instructions.  Only the 3 inlining units lose functions (the pinned 20),
     none gain; labels change only in those 3 inlining units plus dma_ex
     (S218 chainpred removes dead labels and adds `.Lcp_*` labels there).
  5. CROPPED OUT, REFUSED.  A build with the three features = 0 keeps `-O2`
     at the 79-flag mask (no C3900U), refuses explicit -fopt-inline1 /
     -fopt-deadload / -fopt-reload by name, and its 95 TU `-O2` totals equal
     the OFF pin; a build with only INLINE1 = 0 keeps the other 81 on and
     equals the noinline1 pin.
  6. RUNTIME.  FRAMED, BIG_STRUCT, FIVE_PARAMS, a two-word-parameter
     fixture and an INT_MIN % 3 fixture return the same value in the ON and
     OFF arms with the same 512 B SRAM snapshot and sp (skipped if unicorn
     is missing).  The 95 ON objects link into one image with the AEABI
     runtime.

Usage: run_o2preset_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H
import run_opreset_tests as O
import run_microfold_tests as MF
import run_litnarrow_tests as L

try:
    import run_exit_tests as E
    import run_inline_tests as I
except Exception:                                        # pragma: no cover
    E = I = None

PASSES79 = list(O.PASSES)          # S219: S206 77 + chainpred + tidy
S208 = ['inline1', 'deadload', 'reload']
PASSES82 = PASSES79 + S208
assert len(PASSES79) == 79 and len(set(PASSES79)) == 79
assert len(PASSES82) == 82 and len(set(PASSES82)) == 82

F79 = ['-fopt-' + p for p in PASSES79]
F82 = ['-fopt-' + p for p in PASSES82]
OFF_FLAGS = ['-O2'] + F79
ON_FLAGS = ['-O2']
OFFX_FLAGS = ['-O2'] + F82 + ['-fno-opt-inline1', '-fno-opt-deadload',
                              '-fno-opt-reload']
ONX_FLAGS = ['-O2'] + F82
NOINLINE1_FLAGS = ['-O2'] + F82 + ['-fno-opt-inline1']
NODEADLOAD_FLAGS = ['-O2'] + F82 + ['-fno-opt-deadload']
NORELOAD_FLAGS = ['-O2'] + F82 + ['-fno-opt-reload']


def vec82(on):
    s = set(on)
    return tuple(1 if p in s else 0 for p in PASSES82)


ALL82 = vec82(PASSES82)
ALL0 = vec82([])
O1_VEC = vec82(O.GROUP_A + O.FIRST_FIVE_FOLDS)
O1FOLD_VEC = vec82(O.GROUP_A + O.FOLDS)
O1ALL_VEC = vec82(PASSES79)
O2NOFOLD_VEC = vec82([p for p in PASSES79 if p not in O.FOLDS] + S208)
INLINE1_ONLY = vec82(['inline1'])
NOINLINE1_VEC = vec82(PASSES79 + ['deadload', 'reload'])

# S221 refresh: tidy R11/R12/R14/R15/R16 moves every arm that carries
# `-fopt-tidy` (ON, OFF, O2nofold, single-off); O2noall stays.
# S222 refresh: tidy R17/R18/R19/R20 moves the same tidy-carrying arms
# again; O2noall stays.  S222 ON pin is 12,048 B.
# S224 refresh: tidy R21-R24 moves the same tidy-carrying arms again;
# O2noall stays.  S224 ON pin is 12,004 B.
# S226 refresh: tidy R16 extension + R25 moves the same tidy-carrying arms
# again (-5 insns / -20 B / -80 text); O2noall stays.  S226 ON pin is
# 11,984 B.
# S227 refresh: tidy R27 (adjacent logical immediate pair fold; R26 was
# withdrawn) moves the same tidy-carrying arms; O2noall stays.  S227 ON
# pin is 11,964 B.
# S228 refresh: tidy R28 (function-local literal pool narrowing) moves
# the same tidy-carrying arms; O2noall stays.  S228 ON pin is 11,952 B.
# S229 refresh: tidy R29 (high-register wide literal LDR bridging) moves
# the same tidy-carrying arms; O2noall stays.  S229 ON pin is 11,920 B.
# S230 refresh: tidy R30a-R38 (11 rules) moves the tidy-carrying arms to
# 4,462/11,128/177,201; the unconditional assembler extensions (IT header
# recognition for all 15 forms, conditional MOV width narrowing) also move
# the non-tidy arms O2noall (106,620 -> 103,600 code) and the single-off
# arms.  S230 ON pin is 11,128 B.
# S232 refresh: tidy R41/R42 (unreferenced .L label lines, blank lines;
# docs/S232.md) moves every tidy-carrying arm further down; insns and
# code bytes do not move and O2noall stays.
OFF_PIN = (4850, 11940, 167950)
ON_PIN = (4462, 11128, 153490)
O2NOALL_PIN = (47386, 103600, 894165)
O2NOFOLD_PIN = (5516, 14016, 185363)
NOINLINE1_PIN = (4506, 11220, 157808)
NODEADLOAD_PIN = (4769, 11768, 162846)
NORELOAD_PIN = (4779, 11784, 162761)

# unit: (off insns, on insns, off code, on code, off text, on text,
#        on text sha256) -- section 2.6 table.
CHANGED = {
    'stm32f4xx_hal_cortex.c': (
        305, 299, 776, 764, 12658, 11341,
        '04fa7c738f7e62f26de9ded33302f38d88b664a1e874142212fb456a6fc30fa5'),
    'stm32f4xx_hal_dma.c': (
        827, 813, 1844, 1816, 23546, 23242,
        'facabdb5f97724d11ebf8156814f88dce62f69572e58df3e2ae4a95fe9257716'),
    'stm32f4xx_hal_dma_ex.c': (
        503, 190, 1168, 512, 16096, 6636,
        'e788c33c0eb8e5d9297492d82928e6eb33816bd4a4a185beb00bdbb73a01a877'),
    'stm32f4xx_hal_exti.c': (
        224, 222, 528, 524, 7257, 7215,
        'a877d0f9e38c4ce6b139c19e9984c3fb5aa383935e1bdbdabf80153dc659fd79'),
    'stm32f4xx_hal_flash.c': (
        331, 327, 812, 804, 11833, 11714,
        '1d807e4d6e9cd944847bab44210628d601dbb1f075440d26595f88e4e4eb05de'),
    'stm32f4xx_hal_flash_ex.c': (
        382, 354, 924, 868, 12861, 11168,
        '9fad6ef54913127e530f5e755ec8b95ab09f988cd111fac02f71479a71c15c45'),
    'stm32f4xx_hal_gpio.c': (
        348, 344, 860, 852, 9564, 9478,
        '5e65519b6cee81ebbd705e83aa5bd3dd11aa2d0d9104bbe05aaf0f70eea65f41'),
    'stm32f4xx_hal_rcc.c': (
        696, 695, 1764, 1760, 21161, 21140,
        'be7c3d6aaa4c120f06a4aa4ec2b5e18d532cbb52edd96e9f7f3e4e3f7c315075'),
    'stm32f4xx_ll_utils.c': (
        283, 267, 708, 672, 10839, 9421,
        '1525b3ea42f8998f1205886ecd54a6643ca40fee9d6dcb8a8275351f28c8a11f'),
}

CHANGED_CODE = sorted(k for k, pin in CHANGED.items() if pin[2] != pin[3])

# Static functions inline1 drops (section 2.3, the 20 inlined callees).
FUNC_REMOVED = {
    'stm32f4xx_hal_cortex.c': [
        'SysTick_Config', '__NVIC_ClearPendingIRQ', '__NVIC_DisableIRQ',
        '__NVIC_EnableIRQ', '__NVIC_SetPendingIRQ',
        '__NVIC_SetPriorityGrouping', '__NVIC_SystemReset',
    ],
    'stm32f4xx_hal_flash_ex.c': [
        'FLASH_OB_BOR_LevelConfig', 'FLASH_OB_DisablePCROP',
        'FLASH_OB_DisableWRP', 'FLASH_OB_EnablePCROP', 'FLASH_OB_EnableWRP',
        'FLASH_OB_GetRDP', 'FLASH_OB_RDP_LevelConfig',
    ],
    'stm32f4xx_ll_utils.c': [
        'LL_FLASH_SetLatency', 'LL_InitTick', 'LL_RCC_SetAHBPrescaler',
        'LL_RCC_SetAPB1Prescaler', 'LL_RCC_SetAPB2Prescaler',
        'LL_RCC_SetSysClkSource',
    ],
}

# S218: chainpred leaves dma_ex with a different label set (dead labels
# removed, `.Lcp_*` added) in addition to the 3 inlining units.  S232:
# R41 drops unreferenced .L labels, and after that the two arms' label
# sets also differ in flash (.L_HAL_FLASH_IRQHandler_13 only in OFF).
LABELS_CHANGED = sorted(list(FUNC_REMOVED) +
                        ['stm32f4xx_hal_dma_ex.c', 'stm32f4xx_hal_flash.c'])

# A two-word first parameter followed by a word: GETARG's low byte is the
# word slot, so the second parameter sits in slot 2 (the S213 opt.c fix).
TWOWORD_FIXTURE = r"""
int g;
static long long tw(long long a, int b)
{
    long long t = a + (long long)b;
    t = t ^ 0x1234LL;
    return t;
}
int main(void)
{
    long long r = tw(0x0000000100000002LL, 7);
    g = (int)(r & 0x7F);
    return g;
}
"""
TWOWORD_WANT = 61

# A 64-bit literal materialised as MVN/MOV/ADDS/ADC and then passed as an
# int: deadload/reload delete the MVN when tlf_sem forgets that a two-operand
# ADD/SUB/ADC/SBC reads its destination.  -2147483648 % 3 is -2 (unsigned
# 4294967294); the buggy passes returned 4294967295.  This is the shape the
# --divconst checksum caught once the three passes entered the -O2 preset.
INTMIN_FIXTURE = r"""
int g;
static int d3(int x) { return x % 3; }
int main(void)
{
    g = d3(-2147483648);
    return g;
}
"""
INTMIN_WANT = 4294967294

# A fifth parameter arrives on the stack (aren >= 4) while r1 still feeds
# another parameter's home: the stacked LDR used to be issued before the
# parallel copy, so r1 was clobbered and b became e (S215, docs/S215STACKARGFIX.md).
STK2_FIXTURE = r"""
void __arkcc_init_globals(void) {}
int Reset_Handler(void) { __arkcc_init_globals(); return main(); }
int g(int a, int b, int c, int d) { return a + b + c + d; }
int f3(int a, int b, int c, int d, int e)
{
    int v1 = a * 3, v2 = b * 5, v3 = c * 7;
    int t1 = g(v1, v2, v1, v2);
    int t2 = g(v1, v2, v1, v2);
    return t1 + t2 + e;
}
int main(void) { return f3(1, 2, 3, 4, 9) & 0x7f; }
"""
STK2_WANT = 61
S215_ARMS = [
    ('O1', ['-O1']),
    ('O2', ['-O2']),
    ('O3', ['-O3']),
    ('ALL82', ['-O2'] + F82),
    ('ALL82nobot2', ['-O2'] + F82 + ['-fno-opt-bot2']),
    ('O1df', ['-O1', '-fno-opt-all', '-fopt-vreg', '-fopt-vstack',
              '-fopt-deepfold']),
]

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


def fold_vec82(log):
    import re
    vals = dict(re.findall(r'opt_(\w+)=(\d)', log))
    return tuple(int(vals.get(p, -1)) for p in PASSES82)

def v_run(arkcc, work, flags, tag):
    src = os.path.join(ROOT, 'examples', 'hello.c')
    out = os.path.join(work, 'v_%s.s' % tag)
    rc, log = run([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4', '-S',
                   '-o', out, src, '-v'] + flags, work)
    return rc, log


def build_asm(arkcc, work, flags, tag, src):
    """No H.BASE: these arms are the real -O presets, not explicit chains."""
    base = os.path.basename(src)
    out = os.path.join(work, '%s_%s.s' % (tag, base.replace('.', '_')))
    cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + list(H.COMMON) +
           ['-S', '-o', out, src])
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return base, None, (log.strip().splitlines() or ['asm failed'])[0]
    return base, H.read_text(out), None


def build_obj(arkcc, work, flags, tag, idx, src):
    base = os.path.basename(src)
    d = os.path.join(work, tag, '%02d' % idx)
    os.makedirs(d, exist_ok=True)
    ofile = os.path.join(d, 'out.o')
    cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + list(H.COMMON) +
           ['-c', '-o', ofile, src])
    for inc in H.INC_DIRS:
        cmd += ['-I', inc]
    cmd += list(flags)
    rc, log = run(cmd, d)
    if rc != 0:
        return base, None, (log.strip().splitlines() or ['failed'])[0]
    with open(ofile, 'rb') as fh:
        hdr = fh.read(12)
    if len(hdr) < 12 or hdr[:8] != b'ARKOBJ2\n':
        return base, None, 'bad object header'
    return base, struct.unpack('<I', hdr[8:12])[0], None


def measure(arkcc, work, units, label, flags, workers):
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(
            lambda s: build_asm(arkcc, work, flags, label, s), units))
    txt, errs = {}, []
    for base, t, err in rows:
        if t is None:
            errs.append('%s: %s' % (base, err))
        else:
            txt[base] = t
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows2 = list(ex.map(
            lambda it: build_obj(arkcc, work, flags, label + '_c', it[0],
                                 it[1]), list(enumerate(units))))
    cb = {}
    for base, v, err in rows2:
        if v is None:
            errs.append('c %s: %s' % (base, err))
        else:
            cb[base] = v
    return txt, cb, errs


def totals(txt, cb):
    return (sum(H.insn_count(t) for t in txt.values()), sum(cb.values()),
            sum(len(t) for t in txt.values()))


def text_sha(arkcc, work, units, flags, tag, workers):
    def one(item):
        idx, src = item
        base = os.path.basename(src)
        d = os.path.join(work, tag, '%02d' % idx)
        os.makedirs(d, exist_ok=True)
        out = os.path.join(d, 'out.s')
        cmd = ([arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] +
               list(H.COMMON) + ['-S', '-o', out, src])
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(flags)
        rc, log = run(cmd, d)
        if rc != 0:
            return base, None, (log.strip().splitlines() or ['failed'])[0]
        with open(out, 'rb') as fh:
            return base, hashlib.sha256(fh.read()).hexdigest(), None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(one, list(enumerate(units))))
    res, errs = {}, []
    for base, h, err in rows:
        if h is None:
            errs.append('%s: %s' % (base, err))
        else:
            res[base] = h
    return res, errs


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_o2preset_')
    old_tmp = {}
    for key in ('TMP', 'TEMP', 'TMPDIR'):
        old_tmp[key] = os.environ.get(key)
        os.environ[key] = work
    workers = min(16, (os.cpu_count() or 4))
    try:
        # --- 1. preset vector ---------------------------------------------
        matrix = [
            ('O0', ['-O0'], ALL0),
            ('O1', ['-O1'], O1_VEC),
            ('O2', ['-O2'], ALL82),
            ('O3', ['-O3'], ALL82),
            ('O2fold', ['-O2', '-fopt-fold'], ALL82),
            ('O1fold', ['-O1', '-fopt-fold'], O1FOLD_VEC),
            ('O1all', ['-O1', '-fopt-all'], O1ALL_VEC),
            ('O2noall', ['-O2', '-fno-opt-all'], ALL0),
            ('O2nofold', ['-O2', '-fno-opt-fold'], O2NOFOLD_VEC),
            ('O2inline1', ['-O2', '-fopt-inline1'], INLINE1_ONLY),
            ('O2noinline1', ['-O2', '-fno-opt-inline1'], ALL0),
        ]
        for tag, flags, want in matrix:
            rc, log = v_run(arkcc, work, flags, tag)
            got = fold_vec82(log)
            check(rc == 0 and got == want,
                  '-v %s expands to %s' % (' '.join(flags), ''.join(
                      str(x) for x in want)),
                  'rc=%d got=%s' % (rc, ''.join(str(x) for x in got)))

        # --- 2. 95 TU arms -------------------------------------------------
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))
        on_t, on_c, e_on = measure(arkcc, work, units, 'on', ON_FLAGS,
                                   workers)
        off_t, off_c, e_off = measure(arkcc, work, units, 'off', OFF_FLAGS,
                                      workers)
        if e_on or e_off:
            check(False, 'the ON and OFF arms compile every unit',
                  '; '.join((e_on + e_off)[:3]))
            return 1
        on_tot, off_tot = totals(on_t, on_c), totals(off_t, off_c)
        check(on_tot == ON_PIN, 'the ON arm (-O2) matches the frozen pin',
              'insns=%d code=%d text=%d want=%s' % (on_tot + (ON_PIN,)))
        check(off_tot == OFF_PIN,
              'the OFF arm (-O2 + 79 explicit flags) matches the S219 pin',
              'insns=%d code=%d text=%d want=%s' % (off_tot + (OFF_PIN,)))

        for label, flags, pin in (
                ('O2noall', ['-O2', '-fno-opt-all'], O2NOALL_PIN),
                ('O2nofold', ['-O2', '-fno-opt-fold'], O2NOFOLD_PIN),
                ('noinline1', NOINLINE1_FLAGS, NOINLINE1_PIN),
                ('nodeadload', NODEADLOAD_FLAGS, NODEADLOAD_PIN),
                ('noreload', NORELOAD_FLAGS, NORELOAD_PIN)):
            txt, cb, errs = measure(arkcc, work, units, label, flags, workers)
            if errs:
                check(False, '95 TU %s compiles every unit' % label,
                      '; '.join(errs[:3]))
                continue
            got = totals(txt, cb)
            check(got == pin,
                  '95 TU %s totals match the frozen pin' % label,
                  'insns=%d code=%d text=%d want=%s' % (got + (pin,)))

        # --- 3. off is off / equivalence -----------------------------------
        sha_onx, e_onx = text_sha(arkcc, work, units, ONX_FLAGS, 'onx',
                                  workers)
        if e_onx:
            check(False, 'the -O2 + 82 explicit flags arm compiles',
                  '; '.join(e_onx[:3]))
        else:
            bad = [k for k in on_t
                   if sha_onx.get(k) != hashlib.sha256(
                       on_t[k].encode('utf-8')).hexdigest()]
            check(not bad, '-O2 equals -O2 + 82 explicit flags (sha256)',
                  'diff=%d' % len(bad))

        offx_t, offx_c, e_offx = measure(arkcc, work, units, 'offx',
                                         OFFX_FLAGS, workers)
        if e_offx:
            check(False, 'the three-off arm compiles every unit',
                  '; '.join(e_offx[:3]))
        else:
            tdiff = [k for k in off_t if off_t[k] != offx_t[k]]
            cdiff = [k for k in off_c if off_c[k] != offx_c[k]]
            check(not tdiff and not cdiff,
                  'off is off: -O2 + 82 explicit flags with the three '
                  '-fno-opt-* appended equals the OFF arm (text and code)',
                  'text diff=%d code diff=%d' % (len(tdiff), len(cdiff)))

        # --- 4. per-unit shape ---------------------------------------------
        changed_c = sorted(k for k in off_c if off_c[k] != on_c[k])
        check(changed_c == CHANGED_CODE,
              'exactly the pinned 9 units change code bytes',
              '%d unit(s): %s' % (len(changed_c), ', '.join(changed_c)))
        bad = []
        for k, pin in CHANGED.items():
            got = (H.insn_count(off_t.get(k, '')), H.insn_count(on_t.get(k, '')),
                   off_c.get(k), on_c.get(k),
                   len(off_t.get(k, '')), len(on_t.get(k, '')))
            if got != pin[:6]:
                bad.append('%s %s want %s' % (k, got, pin[:6]))
        check(not bad, 'the 9 changed units move by their pinned amounts',
              '; '.join(bad[:2]) if bad else
              'insns -388, code -812 B, text -14,460')
        grew = [k for k in on_c if on_c[k] > off_c[k]]
        check(not grew, 'no unit grows in code bytes',
              ', '.join(grew) if grew else '95 units')
        insn_grew = [k for k in on_t
                     if H.insn_count(on_t[k]) > H.insn_count(off_t[k])]
        check(not insn_grew, 'no unit grows in instructions',
              ', '.join(insn_grew) if insn_grew else '95 units')
        changed_t = sorted(k for k in off_t if off_t[k] != on_t[k])
        check(changed_t == sorted(CHANGED),
              'exactly the pinned 9 units change text',
              '%d unit(s)' % len(changed_t))
        tbad = [k for k, pin in CHANGED.items()
                if hashlib.sha256(on_t.get(k, '').encode('utf-8')).hexdigest()
                != pin[6]]
        check(not tbad, 'the ON text of the 9 changed units matches its '
              'pinned sha256', ', '.join(tbad[:3]) if tbad else '9 units')
        other = [k for k in off_t if k not in CHANGED]
        check(all(off_t[k] == on_t[k] and off_c[k] == on_c[k] for k in other),
              'the other 86 units are byte-identical in text and code',
              '%d units' % len(other))

        function_names, labels_of = MF.function_names, MF.labels_of
        fdiff = sorted(k for k in off_t
                       if function_names(off_t[k]) != function_names(on_t[k]))
        check(fdiff == sorted(FUNC_REMOVED),
              'only the 3 inlining units change their function set',
              ', '.join(fdiff) if fdiff else '3 units')
        fbad = []
        for k in FUNC_REMOVED:
            rem = set(function_names(off_t[k])) - set(function_names(on_t[k]))
            add = set(function_names(on_t[k])) - set(function_names(off_t[k]))
            if sorted(rem) != sorted(FUNC_REMOVED[k]) or add:
                fbad.append('%s: removed %s added %s' %
                            (k, sorted(rem), sorted(add)))
        check(not fbad,
              'exactly the pinned 20 single-call static functions are '
              'removed and none added',
              '; '.join(fbad[:2]) if fbad else '20 functions')
        labch = sorted(k for k in off_t if labels_of(off_t[k]) !=
                       labels_of(on_t[k]))
        check(labch == LABELS_CHANGED,
              'labels only change in the 3 inlining units plus dma_ex '
              'and flash',
              ', '.join(labch) if labch else '5 units')

        # --- 5. cropped builds ---------------------------------------------
        crop3, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_INLINE1=0',
                   '-DARKCC_FEATURE_OPT_DEADLOAD=0',
                   '-DARKCC_FEATURE_OPT_RELOAD=0'], 'arkcc_no3')
        if not crop3:
            skip('a build without the three passes keeps -O2 at the 79-flag '
                 'mask', err)
        else:
            rc, log = v_run(crop3, work, ['-O2'], 'crop3_o2')
            check(rc == 0 and fold_vec82(log) == O1ALL_VEC,
                  'cropped build (three features off) -O2 keeps the 79-flag '
                  'mask', 'rc=%d' % rc)
            for bad_name in S208:
                rc, log = v_run(crop3, work, ['-fopt-' + bad_name],
                                'crop3_' + bad_name)
                check(rc != 0 and 'C3900U' in log and bad_name in log,
                      'cropped build refuses explicit -fopt-%s by name'
                      % bad_name,
                      (log.strip().splitlines() or [''])[0][:90])
            rc, log = v_run(crop3, work, ['-fno-opt-inline1'], 'crop3_noi')
            check(rc == 0, 'cropped build still accepts -fno-opt-inline1')
            ct, cc, cerrs = measure(crop3, work, units, 'crop3', ['-O2'],
                                    workers)
            if cerrs:
                check(False, 'cropped build compiles the 95 units at -O2',
                      '; '.join(cerrs[:3]))
            else:
                got = totals(ct, cc)
                check(got == OFF_PIN,
                      'cropped build (three off) 95 TU -O2 equals the OFF '
                      'pin', 'insns=%d code=%d text=%d want=%s' %
                      (got + (OFF_PIN,)))

        crop1, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_INLINE1=0'], 'arkcc_noinline1')
        if not crop1:
            skip('a build without inline1 keeps the other 81 flags', err)
        else:
            rc, log = v_run(crop1, work, ['-O2'], 'crop1_o2')
            check(rc == 0 and fold_vec82(log) == NOINLINE1_VEC,
                  'cropped build (inline1 off) -O2 keeps the other 81 flags',
                  'rc=%d' % rc)
            ct, cc, cerrs = measure(crop1, work, units, 'crop1', ['-O2'],
                                    workers)
            if cerrs:
                check(False, 'cropped build (inline1 off) compiles the 95 '
                      'units at -O2', '; '.join(cerrs[:3]))
            else:
                got = totals(ct, cc)
                check(got == NOINLINE1_PIN,
                      'cropped build (inline1 off) 95 TU -O2 equals the '
                      'noinline1 pin',
                      'insns=%d code=%d text=%d want=%s' %
                      (got + (NOINLINE1_PIN,)))

        # --- 6. runtime semantics ------------------------------------------
        if E is None or I is None or not E.HAVE_UNICORN:
            skip('runtime semantics under -O2',
                 'python package unicorn missing')
        else:
            fixtures = [
                ('framed', E.FRAMED, 16),
                ('bigstruct', I.BIG_STRUCT, 5),
                ('five', I.FIVE_PARAMS, 6),
                ('twoword', TWOWORD_FIXTURE, TWOWORD_WANT),
                ('intmin', INTMIN_FIXTURE, INTMIN_WANT),
            ]
            # S215: the stk2 fixture runs under every arm that used to
            # miscompile it (docs/S215STACKARGFIX.md section 3.1).
            stk2_src = os.path.join(work, 'stk2.c')
            with open(stk2_src, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(STK2_FIXTURE)
            for tag, fl in S215_ARMS:
                out = os.path.join(work, 'stk2_%s.bin' % tag)
                rc, log = run([arkcc, '-target', 'arm', '-mcpu',
                               'Cortex-M4', '--vector-table', '-o', out,
                               stk2_src] + fl, work)
                if rc != 0:
                    check(False, 'stk2 builds at %s' % tag,
                          (log.strip().splitlines() or [''])[0][:120])
                    continue
                with open(out, 'rb') as fh:
                    blob = fh.read()
                st, val, det = E.run_image(blob)
                check(st == 'returned' and val == STK2_WANT,
                      'stk2 returns %d at %s' % (STK2_WANT, tag),
                      '%s %s' % (st, det) if st != 'returned'
                      else 'got=%d' % val)
            for name, body, want in fixtures:
                src = os.path.join(work, name + '.c')
                with open(src, 'w', newline='\n', encoding='utf-8') as fh:
                    fh.write(E.STARTUP + body)
                res = {}
                for tag, fl in (('on', ON_FLAGS), ('off', OFF_FLAGS)):
                    out = os.path.join(work, '%s_%s.bin' % (name, tag))
                    rc, log = run([arkcc, '-target', 'arm', '-mcpu',
                                   'Cortex-M4', '--vector-table', '-o', out,
                                   src] + fl, work)
                    if rc != 0:
                        check(False, '%s builds at %s' % (name, tag),
                              (log.strip().splitlines() or [''])[0][:120])
                        break
                    with open(out, 'rb') as fh:
                        blob = fh.read()
                    st, val, sp, snap, det = L.run_image_sp(blob,
                                                            snap_len=0x200)
                    if st != 'returned':
                        check(False, '%s runs at %s' % (name, tag),
                              '%s %s' % (st, det))
                        break
                    res[tag] = (val, sp, snap)
                if len(res) != 2:
                    continue
                check(res['on'][0] == want and res['off'][0] == want,
                      '%s returns %d in both arms' % (name, want),
                      'on=%d off=%d' % (res['on'][0], res['off'][0]))
                check(res['on'] == res['off'],
                      '%s keeps the 512 B SRAM snapshot and sp across arms'
                      % name, 'value %d' % res['on'][0])

        # --- 7. full-corpus link smoke -------------------------------------
        aeabi = os.path.join(work, 'aeabi.obj')
        aeabid = os.path.join(work, 'aeabi_div.obj')
        rc1, log1 = run([arkcc, '-target', 'arm', '-c', '-o', aeabi,
                         os.path.join(ROOT, 'stdlib', 'src', 'arm',
                                      'aeabi.c')], work)
        rc2, log2 = run([arkcc, '-target', 'arm', '-c', '-o', aeabid,
                         os.path.join(ROOT, 'stdlib', 'src', 'arm',
                                      'aeabi_divmod.s')], work)
        if rc1 or rc2:
            skip('full-corpus link smoke', 'AEABI runtime did not build')
        else:
            sizes = {}
            for tag in ('on', 'off'):
                objs = [os.path.join(work, tag + '_c', '%02d' % i, 'out.o')
                        for i in range(len(units))]
                img = os.path.join(work, 'link_%s.bin' % tag)
                rc, log = run([arkcc, '-link'] + objs +
                              [aeabi, aeabid, '--vector-table', '--reloc-data',
                               '-mcpu', 'Cortex-M4', '-o', img], work)
                ok = (rc == 0 and os.path.exists(img) and
                      os.path.getsize(img) > 0)
                if ok:
                    sizes[tag] = os.path.getsize(img)
                check(ok, 'the 95 %s objects link into one image with the '
                      'AEABI runtime' % ('-O2' if tag == 'on' else 'OFF'),
                      (log.strip().splitlines() or ['ok'])[-1][:120]
                      if not ok else '%d bytes' % sizes.get(tag, 0))
            if len(sizes) == 2:
                check(sizes['on'] <= sizes['off'],
                      'the linked ON image is not larger than the OFF image',
                      '%d vs %d bytes' % (sizes['on'], sizes['off']))
    finally:
        for key, val in old_tmp.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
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
