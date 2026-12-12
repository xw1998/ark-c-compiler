#!/usr/bin/env python3
"""Gate for -fopt-split: a join value may share its source's register.

The linear scan gives a value one register for the whole [defpos, lastuse]
pair.  A phi's join value is defined by one edge copy per predecessor, so that
pair spans every arm of the branch and every block a use sits in -- and the
allocator then believes the join value wants its register in blocks where the
value is not even live.  `-fopt-split` keeps the liveness answer (per-value,
per-block live extents) and lets two values share a register whenever their
extents never cover the same instruction; a phi's edge copy is allowed to be
the single shared instruction, because reading the source and writing the join
value there is one register, not two.  The edge copy then disappears.

Nothing here is a style check: each claim fails on a plausible wrong
implementation.

  1. OFF IS OFF.  The default build and -fno-opt-split are byte-identical,
     assembly and image (the pass allocates, so it must be cuttable).
  2. THE PASS ANSWERS.  Both fixtures return the Python answer with the switch
     on -- the register sharing is real, not disabled by refusing to merge.
  3. THE PASS CHANGES CODE.  On at least one fixture the text differs, and no
     fixture gets longer (a split that costs instructions is not a split).
  4. THE PASS COMPOSES.  The fixture answers on the density line with and
     without the switch, so the shared registers are not a special case of a
     pass-off build.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_SPLIT=0 refuses
     -fopt-split by name (C3900U) and still compiles without it.

Usage: run_split_tests.py [path-to-arkcc]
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

SPLIT = '-fopt-split'
ASM_ARM = ['-target', 'arm', '-mcpu', 'Cortex-M4', '-S']
INC = os.path.join(ROOT, 'stdlib', 'include')

DENSE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
         '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
         '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']

# A value joined over two arms and read after the join, with a temporary in
# each arm that dies at the end of its block: the join value is live on both
# paths, the temporaries are not, and the linear interval cannot say so.
SP_PHI = """\
int sp_seed = 3;
static int sp_side(int x) { return x * 5; }
int main(void)
{
    int v = sp_seed;
    int r;
    if (v > 1) {
        int t = v + 10;
        r = t + sp_side(v);
    } else {
        int u = v * 2 + 1;
        r = u + 4;
    }
    return r;
}
"""

# The same shape inside a loop: the join value lives across the back edge,
# the per-arm temporaries do not.
SP_LOOP = """\
int sp_seed = 1;
static int sp_bump(int x) { return x + 2; }
int main(void)
{
    int i, s = sp_seed & 0;
    for (i = 0; i < 4; i++) {
        if (i & 1) s += sp_bump(i);
        else s += i * 2;
    }
    return s;
}
"""

# A value that is live *through* a block it neither defines, uses, nor runs a
# PEDGE in: the loop-invariant pointer `q` is read in the loop body, but the
# header block between two reads only carries it.  A per-block split that
# forgot to record the live-in/out blocks handed an edge copy the pointer's
# register there, and the load then read from the wrong address.  The answer is
# 0+1+...+7 = 28 (the array is zeroed), so a clobbered pointer reads nothing.
SP_CARRY = """\
int sp_data[8];
static int sp_zero;
static int sp_side2(int x) { return x + sp_zero; }
int main(void)
{
    int *q = sp_data;
    int i, s = 0;
    for (i = 0; i < 8; i++) s += q[i] + i;
    return s + sp_side2(0);
}
"""

CASES = [
    ('sp_phi', SP_PHI, 28),      # (3 + 10) + 3*5
    ('sp_loop', SP_LOOP, 12),    # 0 + 3 + 4 + 5
    ('sp_carry', SP_CARRY, 28),  # 0 + 1 + ... + 7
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

    work = tempfile.mkdtemp(prefix='arkcc_split_')
    try:
        for name, body, _ in CASES:
            write(os.path.join(work, name + '.c'), body)

        # --- 1. off is off --------------------------------------------------
        for name, _body, _want in CASES:
            off = build(arkcc, work, name, [], 'o1')
            off2 = build(arkcc, work, name, ['-fno-opt-split'], 'o2')
            if off[2] or off2[2]:
                check(False, '%s: the default build compiles the fixture'
                      % name, (off[2] or off2[2])[0][:120])
            else:
                check(off[0] == off2[0] and off[1] == off2[1],
                      '%s: the default build ignores the pass '
                      '(-fno-opt-split is byte-identical)' % name,
                      '%d/%d bytes' % (len(off[1]), len(off2[1])))

        base_ins = {}
        split_ins = {}
        if not V.HAVE_UNICORN:
            skip('emulator answers', 'python package unicorn missing')
        else:
            # --- 2. the pass answers --------------------------------------
            for name, _body, want in CASES:
                t, val, err = answers(arkcc, work, name, [SPLIT],
                                      'c_' + name)
                if err:
                    check(False, '%s: the split build compiles' % name,
                          err[0][:120])
                    continue
                check(val == want,
                      '%s: -fopt-split returns the right answer' % name,
                      'got %s want %d' % (val, want))

            # --- 4. the pass composes -------------------------------------
            for name, _body, want in CASES:
                for lab, extra in (('dense', []), ('dense+split', [SPLIT])):
                    t, val, err = answers(arkcc, work, name, DENSE + extra,
                                          'd_' + lab + name)
                    if err:
                        check(False, '%s: the %s set compiles'
                              % (name, lab), err[0][:120])
                        continue
                    check(val == want,
                          '%s: the %s set returns the right answer'
                          % (name, lab), 'got %s want %d' % (val, want))

        # --- 3. the pass changes code ------------------------------------
        off_txt = build(arkcc, work, 'sp_phi', DENSE, 'i_off')[0]
        on_txt = build(arkcc, work, 'sp_phi', DENSE + [SPLIT], 'i_on')[0]
        for name, _body, _want in CASES:
            o = build(arkcc, work, name, DENSE, 'n_off')[0]
            n = build(arkcc, work, name, DENSE + [SPLIT], 'n_on')[0]
            if o is None or n is None:
                check(False, '%s: both builds produce text' % name, '')
                continue
            base_ins[name] = insn_count(o)
            split_ins[name] = insn_count(n)
            check(split_ins[name] <= base_ins[name],
                  '%s: the split build is not longer' % name,
                  '%d vs %d' % (split_ins[name], base_ins[name]))
        changed = sum(1 for k in base_ins if split_ins[k] != base_ins[k])
        check(changed >= 1,
              'the split build changes the text of at least one fixture',
              '%d of %d changed' % (changed, len(base_ins)))

        # --- 5. cropped out, refused -------------------------------------
        trimmed, why = build_arkcc(work, ['-DARKCC_FEATURE_OPT_SPLIT=0'],
                                   'arkcc_nosplit')
        if trimmed is None:
            skip('a cropped build refuses -fopt-split', why)
        else:
            rc, log = run([trimmed] + ASM_ARM + ['-O2', '-I', INC,
                          os.path.join(work, 'sp_phi.c'), '-o', 't.s', SPLIT],
                          work)
            check(rc != 0 and 'C3900U' in log and SPLIT in log,
                  'the cropped build refuses %s by name' % SPLIT,
                  'rc=%d' % rc)
            rc, log = run([trimmed] + ASM_ARM + ['-O2', '-I', INC,
                          os.path.join(work, 'sp_phi.c'), '-o', 't.s'], work)
            check(rc == 0, 'the cropped build still compiles without it',
                  'rc=%d' % rc)
        return 1 if V.failures else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    rc = main()
    if V.failures:
        print('\nsplit: %d check(s) FAILED%s' % (
            len(V.failures),
            (', %d skipped' % len(V.skips)) if V.skips else ''))
        for f in V.failures:
            print('  - ' + f)
    else:
        print('\nsplit: all checks passed%s' % (
            (' (%d skipped)' % len(V.skips)) if V.skips else ''))
    sys.exit(rc)
