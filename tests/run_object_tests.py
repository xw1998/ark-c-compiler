#!/usr/bin/env python3
"""Gate for "the text assembles": object-level build of the whole corpus (0.9.2, S70).

Every optimisation gate in this project compares `-S` text.  That is the right
altitude for the transforms themselves, but it cannot see a line the assembler
will reject.  S70 found exactly one: with `-fopt-pushpop` the pass could
re-materialise a literal-pool load *behind* the pool word, and Thumb-2
`LDR (literal)` only encodes a non-negative offset from the aligned PC, so
`stm32f4xx_hal_dma_ex.c` produced text that failed to assemble (see
docs/EXPR_MODEL.md section 71).

This gate closes the hole for the complete optimisation stack: it compiles all
95 corpus translation units with `H.BASE` plus `-fopt-chainfold
-fopt-pushpop -fopt-remat` all the way to objects, and pins the code-section
bytes read from each `ARKOBJ2` header.  77 of the 95 units are header-only
files emptied by conditionals and carry no code; the remaining 18 are pinned
one by one, so a change that turns assembler errors into silence, or one that
quietly changes the emitted code, both show up here.

Usage: run_object_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import struct
import subprocess
import sys
import tempfile
import shutil
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H        # the shared corpus harness

STACK = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

# Code-section bytes per unit, `H.BASE` + STACK, as measured in S70,
# re-pinned after S73 and again after S86.  S73 fixed -fopt-cmat losing a
# CBZ/CBNZ branch edge and therefore deleting a live definition; keeping that
# definition costs exactly 4 bytes in stm32f4xx_hal_dma.c and
# stm32f4xx_ll_utils.c (+8 total).  S86 deletes stack frames nothing
# addresses, which takes 28 bytes back out (dma -12, flash -8, gpio -4,
# ll_utils -4).  S108 folds `x & ~K` into one BIC, which takes another 24 bytes
# out (rcc -20, dma -16, rcc_ex -12, cortex -4, flash_ex -4).  The units not
# listed emit no code.
# S134: -fopt-litpool moved address constants into the literal pool, so the
# code sections move again: flash -120, flash_ex -36, system -20, hal -12,
# ll_utils -8, and rcc / dma +4 (one `MOVW` that base-fold used to shorten now
# needs the pair again).  Net -188 on the 18 code-bearing units.
# S230: conditional MOV immediates <= 255 in low registers encode in 16 bits
# (docs/S230.md 2.4.4), taking 160 bytes out of the 18 units: rcc -48,
# ll_utils -48, dma -16, dma_ex -12, exti -8, flash -8, pwr_ex -8,
# rcc_ex -8, gpio -4.
WANT_BYTES = {
    'stm32f4xx_hal_rcc.c': 4152,
    'stm32f4xx_hal_dma_ex.c': 3818,
    'stm32f4xx_hal_dma.c': 3648,
    'stm32f4xx_hal_rcc_ex.c': 1828,
    'stm32f4xx_hal_flash.c': 1708,
    'stm32f4xx_hal_flash_ex.c': 1736,
    'stm32f4xx_ll_utils.c': 1532,
    'stm32f4xx_hal_gpio.c': 1524,
    'stm32f4xx_hal_cortex.c': 1522,
    'stm32f4xx_hal_exti.c': 1156,
    'stm32f4xx_hal.c': 878,
    'stm32f4xx_hal_pwr.c': 720,
    'stm32f4xx_hal_pwr_ex.c': 668,
    'system_stm32f4xx.c': 360,
    'main.c': 316,
    'gpio.c': 124,
    'stm32f4xx_hal_msp.c': 64,
    'stm32f4xx_it.c': 50,
}
WANT_TOTAL = sum(WANT_BYTES.values())


def build_obj(arkcc, work, src, tag):
    """(code_len, error) for one translation unit compiled to an object."""
    out = os.path.join(work, '%s.o' % tag)
    cmd = ([arkcc] + list(H.ASM_ARM) + list(H.COMMON) +
           ['-c', '-o', out, src])
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(H.BASE) + STACK
    p = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    if p.returncode != 0:
        log = p.stdout.decode('utf-8', 'replace').strip().splitlines()
        return None, (log or ['object build failed'])[0]
    with open(out, 'rb') as fh:
        head = fh.read(12)
    if head[:8] != b'ARKOBJ2\n':
        return None, 'not an ARKOBJ2 object'
    return struct.unpack('<I', head[8:12])[0], None


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    units = H.corpus_units()
    if len(units) != 95:
        print('FAIL  corpus is %d files, expected 95' % len(units))
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_obj_')
    try:
        def one(src):
            base = os.path.basename(src)
            n, err = build_obj(arkcc, work, src, base.replace('.', '_'))
            return base, n, err

        with ThreadPoolExecutor(max_workers=H.WORKERS) as ex:
            rows = list(ex.map(one, units))

        errs = ['%s: %s' % (b, e) for b, n, e in rows if n is None]
        H.check(not errs,
                'every translation unit assembles: the full optimisation '
                'stack produces %d ARKOBJ2 objects' % len(units),
                '; '.join(errs[:3]) or '%d objects' % len(rows))

        got = dict((b, n) for b, n, e in rows if n is not None)
        got_nz = dict((b, n) for b, n in got.items() if n)
        # Header-only units must stay empty; code-bearing units are pinned.
        extra = sorted(set(got_nz) - set(WANT_BYTES))
        missing = sorted(set(WANT_BYTES) - set(got_nz))
        wrong = sorted(b for b in WANT_BYTES
                       if b in got_nz and got_nz[b] != WANT_BYTES[b])
        H.check(not extra and not missing and not wrong,
                'the code sections match the pinned per-unit sizes '
                '(%d units, %d bytes)' % (len(WANT_BYTES), WANT_TOTAL),
                (('extra=%s missing=%s wrong=%s'
                  % (extra[:3], missing[:3],
                     ['%s %d!=%d' % (b, got_nz[b], WANT_BYTES[b])
                      for b in wrong[:3]])) if (extra or missing or wrong)
                 else '%d bytes' % sum(got_nz.values())))

        empty = sorted(set(got) - set(got_nz))
        H.check(len(empty) == len(units) - len(WANT_BYTES),
                'the other %d units are header-only and emit no code'
                % (len(units) - len(WANT_BYTES)),
                '%d empty' % len(empty))
        return 0 if not H.failures else 1
    finally:
        if '--keep' not in sys.argv:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())