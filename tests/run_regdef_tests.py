#!/usr/bin/env python3
"""Gate for read-before-definition in generated ARM assembly (S73).

Why this gate exists: `-fopt-cmat` deletes definitions it believes dead, and
its liveness runs over a block graph built from the instruction table.  One
missing edge is enough to make it delete a definition that a later block still
reads, and the compiler then emits a register that nothing defines -- a wrong
answer that no instruction-count or byte comparison can see.

S73 found exactly that: the `CBZ/CBNZ` branch edge was computed from `"rN,
.L_x"` without skipping the space after the comma, so the name never matched
the label, the target block got no predecessor, and M8 deleted `MOV r10, r0`
while fifteen later blocks read r10.  The fix skips every space; this gate
keeps the whole class out:

  1. THE CHECKER ITSELF.  A hand-written snippet with one definition deleted
     must be reported with the right register, and the same snippet with the
     definition present must be clean.  Without this the rest of the gate could
     pass by never looking at anything.

  2. THE S73 SHAPE.  A guard (`if (!p) return 1;`) followed by repeated field
     reads of `p`: the pointer stays live in a high register across a fused
     branch, which is the shape that lost its definition.  The scan must be
     clean and the emulator must return the Python answer.

  3. REAL DRIVERS, FULL SWITCH SET.  Five HAL translation units with every
     switch on (the arm the bug appeared in) must be free of reads with no
     reaching definition.

Nothing is written to the repository: every object, image and listing goes to
a temporary directory.

Usage: run_regdef_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import sys
import tempfile
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
try:
    import run_vstack_tests as V
    import run_chainfold_tests as H
    import regdef
except Exception:                                        # pragma: no cover
    print('FAIL  cannot import tests/ helpers')
    sys.exit(2)

check = V.check
skip = V.skip

# The arm the defect appeared in: every switch on plus the three late ones.
EXTRA = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']
FULLARM = list(H.BASE) + EXTRA          # for helpers that do not add BASE

# --- 1. the checker itself -------------------------------------------------
CLEAN = """\
rdef_ok:
    MOV r10, r0
    CBNZ r0, .L_ok
    MOV r0, #1
    BX lr
.L_ok:
    LDR r0, [r10, #0]
    BX lr
"""

BROKEN = """\
rdef_bad:
    CBNZ r0, .L_bad
    MOV r0, #1
    BX lr
.L_bad:
    LDR r0, [r10, #0]
    BX lr
"""

# --- 2. the S73 shape ------------------------------------------------------
# `p` is used in three consecutive tests after the guard, so the emitter keeps
# it in a high register across the `CBNZ` that guards the early return.
SHAPE = """\
typedef struct { unsigned int r[3]; } rdef_dev;
static rdef_dev g_dev;
int rdef_guard(rdef_dev *p)
{
    if (!p) return 1;
    if ((p->r[0] & 1u) != 1u) return 2;
    if ((p->r[1] & 12u) != 4u) return 3;
    if ((p->r[2] & 0x400000u) != 0x400000u) return 4;
    return 0;
}
int main(void)
{
    g_dev.r[0] = 2u; g_dev.r[1] = 4u; g_dev.r[2] = 0x400000u;
    return rdef_guard(&g_dev) * 10 + rdef_guard(0);
}
"""

# --- 3. real drivers: the units the bug was found in ----------------------
TUS = [
    'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_rcc.c',
    'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_dma.c',
    'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_gpio.c',
    'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_flash.c',
    'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_pwr_ex.c',
]


def report(bad):
    return '; '.join('%s:%s line %d (%s)' % (f, r, ln, ins)
                     for f, r, ln, ins in bad[:4])


def main(argv):
    arkcc = argv[1] if len(argv) > 1 else os.path.join(ROOT, 'arkcc.exe')
    if not os.path.exists(arkcc):
        print('FAIL  %s not found' % arkcc)
        return 2
    work = tempfile.mkdtemp(prefix='regdef_')
    try:
        # --- 1. the checker itself ---------------------------------------
        bad = regdef.scan_text(CLEAN)
        check(not bad, 'regdef: a defined register is not reported', report(bad))
        bad = regdef.scan_text(BROKEN)
        check(len(bad) == 1 and bad[0][1] == 'r10',
              'regdef: the checker catches a deleted definition',
              report(bad) or 'nothing reported')

        # --- 2. the S73 shape --------------------------------------------
        V.write(os.path.join(work, 'rdef_shape.c'), SHAPE)
        text, blob, err = V.build(arkcc, work, 'rdef_shape', FULLARM, 'shape')
        if err:
            check(False, 'S73 shape: the fixture builds', err[0][:120])
        else:
            bad = regdef.scan_text(text)
            check(not bad, 'S73 shape: no read without a reaching definition',
                  report(bad))
            ncbz = text.count('    CBZ ') + text.count('    CBNZ ')
            check(ncbz > 0,
                  'S73 shape: the fused branch is really in the fixture',
                  '%d CBZ/CBNZ' % ncbz)
            if not V.HAVE_UNICORN:
                skip('S73 shape: the answer is unchanged',
                     'python package unicorn missing')
            else:
                st, val, _log = V.run_image(blob)
                check(st == 'returned' and val == 21,
                      'S73 shape: the answer is unchanged',
                      'got %s/%s want=21' % (st, val))

        # --- 3. real drivers ---------------------------------------------
        for rel in TUS:
            src = os.path.join(ROOT, rel)
            name = os.path.basename(rel)
            text, err = H.build_asm(arkcc, work, src, EXTRA, name[:-2])
            if err:
                check(False, '%s: builds with every switch on' % name, err)
                continue
            bad = regdef.scan_text(text)
            check(not bad, '%s: no read without a reaching definition' % name,
                  report(bad))
        return 1 if V.failures else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    rc = main(sys.argv)
    if V.failures:
        print('\nregdef: %d check(s) FAILED%s' % (
            len(V.failures),
            (', %d skipped' % len(V.skips)) if V.skips else ''))
        for f in V.failures:
            print('  - ' + f)
    else:
        print('\nregdef: all checks passed%s' % (
            (' (%d skipped)' % len(V.skips)) if V.skips else ''))
    sys.exit(rc)
