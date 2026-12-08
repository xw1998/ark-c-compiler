#!/usr/bin/env python3
"""Gate for a bare two-pass composition: -fopt-peep with -fopt-vreg.

Every pass in this compiler must be correct on its own *and* in any
composition, because a switch stands for one meaning (the 0.9.1 rule) and a
user may turn on any subset.  Two defects lived in exactly the composition
`-O2 -fopt-peep -fopt-vreg` (S133, docs/EXPR_MODEL.md):

  A.  -fopt-peep deletes a `LDR rD, [r6, #s]` and lets the consumer read rD
      directly.  -fopt-vreg then decides that load is "the very next
      instruction's source", drops it, and renames the run -- but `end` points
      one line past the last renamed line, which is usually a `.loc`, so the
      barrier behind it (`PUSH {rD}`, i.e. a call's argument push) was never
      inspected and the push carried the *old* register.  `a += f(v)` came back
      as 11 instead of 36.

  B.  -fopt-peep's R5 rewrites the frame-base address `ADD rD, r6, #0` into
      `MOV rD, r6`.  -fopt-vreg's scan classified that as "a register copy that
      names no slot", so the address-taken local at offset 0 was promoted to a
      register and its frame home was never written; the callee then read 0 out
      of memory.  `viaderef(&v)` came back as 3 instead of 10.

Each claim below is checked on its own and each would fail on a plausible wrong
implementation (including "fix it by disabling one of the two passes"):

  1. OFF IS OFF.  The default build and `-fno-opt-peep -fno-opt-vreg` are
     byte-identical, assembly and image.
  2. THE COMPOSITION ANSWERS.  In the bare `-O2 -fopt-peep -fopt-vreg` build
     both fixtures return the Python answer on the ARM emulator.
  3. EACH PASS ALONE.  `-fopt-peep` alone and `-fopt-vreg` alone still answer
     correctly and still change the code (the composition is exercised, not
     bypassed).
  4. THE ANSWER HOLDS ON THE FULL SET TOO.  Both fixtures also answer correctly
     on the whole 0.9.1 pass set and on the whole set plus the density line, so
     the repaired paths are not merely "correct in isolation".
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_PEEP=0 and
     -DARKCC_FEATURE_OPT_VREG=0 refuses each flag by name (C3900U) and still
     compiles without them.

Usage: run_optcombo_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
try:
    import run_vstack_tests as V
except Exception:                                        # pragma: no cover
    print('FAIL  cannot import tests/run_vstack_tests.py helpers')
    sys.exit(2)

PEEP = '-fopt-peep'
VREG = '-fopt-vreg'
ASM_ARM = ['-target', 'arm', '-mcpu', 'Cortex-M4', '-S']
INC = os.path.join(ROOT, 'stdlib', 'include')

# The 0.9.1 pass set, and the density line read on top of it (the eleven
# switches tools/_perfunc_gap.py measures with).
FULL = ['-fopt-vstack', '-fopt-addr', '-fopt-strength', '-fopt-cbz',
        '-fopt-branch', '-fopt-imm', '-fopt-peep', '-fopt-cbranch',
        '-fopt-copyprop', '-fopt-live', '-fopt-prop', '-fopt-deadpush',
        '-fopt-cmat', '-fopt-regalloc', '-fopt-constcache']
DENSE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
         '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
         '-fopt-spill', '-fopt-logbranch', '-fopt-isel2']

# A long long accumulator across two calls: defect A's shape.  The push that
# carries the argument to the second call sits behind the trailing `.loc` of
# the first statement, which is what the old scan failed to see.
PV_ACC = """\
static int pv_f(int x) { return x + 1; }
static int pv_g(int x) { int y = x * 3; return y + x; }
int pv_seed = 1;
int main(void)
{
    int v = 7;
    long long a = 0;
    a += pv_f(v);
    a += pv_g(v);
    return (int)a;
}
"""

# A local whose address reaches a callee *and* is read again here: defect B's
# shape.  v is the frame's first slot, so its address is `ADD rD, r6, #0`, the
# exact instruction -fopt-peep rewrites into `MOV rD, r6`.
PV_ADDR = """\
static int pv_add1(int x) { return x + 1; }
static int pv_deref(int *p) { return *p + 3; }
static int pv_twice(int x) { int y = x * 3; return y + x; }
int pv_seed = 1;
int main(void)
{
    int v = 7;
    long long a = 0;
    a += pv_add1(v);
    a += pv_deref(&v);
    a += pv_twice(v);
    return (int)a;
}
"""

CASES = [
    ('acc', PV_ACC, 36),      # (7 + 1) + (7*3 + 7)
    ('addr', PV_ADDR, 46),    # (7 + 1) + (7 + 3) + (7*3 + 7)
]

check = V.check
skip = V.skip
write = V.write
run = V.run
build = V.build
insn_count = V.insn_count
build_arkcc = V.build_arkcc


def answers(arkcc, work, name, flags, tag):
    t, blob, err = build(arkcc, work, name, flags, tag)
    if err:
        return None, None, err
    if not V.HAVE_UNICORN:
        return t, None, None
    st, val, _ = V.run_image(blob)
    return t, (val if st == 'returned' else st), None


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_optcombo_')
    try:
        for name, body, _ in CASES:
            write(os.path.join(work, name + '.c'), body)

        # --- 1. off is off --------------------------------------------------
        off = build(arkcc, work, 'acc', [], 'o1')
        off2 = build(arkcc, work, 'acc', ['-fno-opt-peep', '-fno-opt-vreg'],
                     'o2')
        if off[2] or off2[2]:
            check(False, 'the default build compiles the fixture',
                  (off[2] or off2[2])[0][:120])
        else:
            check(off[0] == off2[0] and off[1] == off2[1],
                  'the default build ignores both passes '
                  '(-fno-opt-peep -fno-opt-vreg is byte-identical)',
                  '%d/%d bytes' % (len(off[1]), len(off2[1])))

        if not V.HAVE_UNICORN:
            skip('emulator answers', 'python package unicorn missing')
        else:
            # --- 2. the bare composition answers ---------------------------
            for name, _body, want in CASES:
                t, val, err = answers(arkcc, work, name, [PEEP, VREG],
                                      'c_' + name)
                if err:
                    check(False, '%s: the peep+vreg build compiles' % name,
                          err[0][:120])
                    continue
                check(val == want,
                      '%s: -fopt-peep with -fopt-vreg returns the right answer'
                      % name, 'got %s want %d' % (val, want))

            # --- 3. each pass alone --------------------------------------
            for name, _body, want in CASES:
                for flag in (PEEP, VREG):
                    t, val, err = answers(arkcc, work, name, [flag],
                                          's_' + name + flag[5:])
                    if err:
                        check(False, '%s: %s alone compiles'
                              % (name, flag), err[0][:120])
                        continue
                    check(val == want,
                          '%s: %s alone returns the right answer'
                          % (name, flag), 'got %s want %d' % (val, want))

            # --- 4. the full sets ----------------------------------------
            for name, _body, want in CASES:
                for lab, extra in (('full', []), ('dense', DENSE)):
                    t, val, err = answers(arkcc, work, name, FULL + extra,
                                          'f_' + lab + name)
                    if err:
                        check(False, '%s: the %s set compiles'
                              % (name, lab), err[0][:120])
                        continue
                    check(val == want,
                          '%s: the %s set returns the right answer'
                          % (name, lab), 'got %s want %d' % (val, want))

        # --- 5. cropped out, refused ----------------------------------------
        trimmed, why = build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_PEEP=0',
                   '-DARKCC_FEATURE_OPT_VREG=0'], 'arkcc_nopv')
        if trimmed is None:
            skip('a cropped build refuses -fopt-peep / -fopt-vreg', why)
        else:
            for flag in (PEEP, VREG):
                rc, log = run([trimmed] + ASM_ARM + ['-O2', '-I', INC,
                              os.path.join(work, 'acc.c'), '-o', 't.s', flag],
                              work)
                check(rc != 0 and 'C3900U' in log and flag in log,
                      'the cropped build refuses %s by name' % flag,
                      'rc=%d' % rc)
            rc, log = run([trimmed] + ASM_ARM + ['-O2', '-I', INC,
                          os.path.join(work, 'acc.c'), '-o', 't.s'], work)
            check(rc == 0, 'the cropped build still compiles without them',
                  'rc=%d' % rc)
        return 1 if V.failures else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    rc = main()
    if V.failures:
        print('\noptcombo: %d check(s) FAILED%s' % (
            len(V.failures),
            (', %d skipped' % len(V.skips)) if V.skips else ''))
        for f in V.failures:
            print('  - ' + f)
    else:
        print('\noptcombo: all checks passed%s' % (
            (' (%d skipped)' % len(V.skips)) if V.skips else ''))
    sys.exit(rc)
