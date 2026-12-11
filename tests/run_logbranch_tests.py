#!/usr/bin/env python3
"""Gate for the S105 logical-branch lowering (-fopt-logbranch, 0.9.1).

`if (a && b)` used to be lowered as "build the value 0/1 with ITE/MOVcc, then
test that value again":

    ... (a) ...
    CMP r0, #0
    BEQ  .Lfalse
    ... (b) ...
    MOV  r0, #0
    PUSH {r0}
    POP  {r1}
    POP  {r0}
    CMP  r0, r1
    ITE  NE
    MOVNE r0, #1
    MOVEQ r0, #0
    PUSH {r0}
    B    .Lend
.Lfalse:
    MOV  r0, #0
    PUSH {r0}
.Lend:
    POP  {r0}
    CMP  r0, #0
    BEQ  .Lbody

The switch seeds the branch straight from the operands instead:

    ... (a) ...
    CMP r0, #0
    BEQ .Lend
    ... (b) ...
    CMP r0, #0
    BEQ .Lend

It is a front-end change (src/irgen.c: irgen_cond_branch), so it is only
correct because the leaves still go through irgen_cond_to_bool: a 64-bit
operand collapses the same way, side effects keep source order, and each
operand is evaluated at most once.

What this gate pins:

  1. OFF IS OFF.  `-fno-opt-logbranch` writes byte for byte the switch-off
     text of all 95 units (7,565 instructions).  The default is off, so this
     also proves the flag has to be asked for.
  2. IT FIRES, AND ONLY WHERE DECLARED.  The switch-on arm is 7,381
     instructions / minus 184, exactly the 8 units below change, no unit grows,
     the ITE count falls from 40 to 10, and 12 functions shrink while none
     grows.
  3. IT DECLINES WHEN IT MUST.  `int x = a && b;` (a value, not a branch),
     `if (a)`, and `if (a & b)` come out byte-identical: the rewrite only
     exists at cond->branch sites.
  4. THE ANSWER DOES NOT CHANGE.  A fixture over `&&`, `||`, `!`, nesting,
     side effects, `long long`, `char` and pointers returns the same value in
     four arms and the same value as an independent Python oracle; the oracle
     is also shown to distinguish two different inputs, so "equal and wrong"
     cannot pass.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_LOGBRANCH=0
     refuses -fopt-logbranch by name (C3900U) and still compiles the same file
     without the flag.

Usage: run_logbranch_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H        # shared corpus harness
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))
try:
    from run_arm_exec import STARTUP, run_image, HAVE_UNICORN
except Exception:                                        # pragma: no cover
    STARTUP, run_image, HAVE_UNICORN = '', None, False

FLAG = '-fopt-logbranch'
NOFLAG = '-fno-opt-logbranch'
# The best arm, as in run_bittest_tests.py: the pinned stack of S79..S98.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill']
OFFARM = BEST + ['-fopt-bittest']
ONARM = OFFARM + [FLAG]

# S108: the arms carry -fopt-bitmask in BASE, so every count drops by 87 - the
# mask fold already removed two materialise-and-retest sequences the lowering
# used to find.
# S125: OFFARM carries -fopt-bittest (OFFARM is "the best arm, as in
# run_bittest_tests.py", and that gate's own ON arm is this same stack), so the
# counts moved down by a further 193 and the saving is 184 rather than 180.
# S130: +1,144 bytes on both arms (one `.local <name>` line per file-static
# function), so the 184-instruction saving is unchanged.
# S134: -fopt-litpool now pools the link-time address constants (a marked
# MOVW/MOVT pair becomes one LDR from a pool word), and the marker line
# is no longer in the instruction stream.  The pins below are re-measured
# on that build; the shift is not a change in what this pass does.
# S140: -fopt-strength (in BASE) now emits LSL for `x * 2^k`, so both arms
# lose four instructions/bytes in stm32f4xx_hal_exti.c; the 184 saving stands.
WANT_OFF_INSNS = 7468
WANT_OFF_BYTES = 293664
WANT_ON_INSNS = 7284
WANT_ON_BYTES = 288729
WANT_SAVED = 184
WANT_ITE_OFF = 40
WANT_ITE_ON = 10
WANT_SHRUNK_FUNCS = 12

# Units the lowering touches: instructions off -> on.  A unit that changes
# without being listed here, or a listed unit that stops changing, fails.
WANT_TU = {
    'stm32f4xx_hal_dma.c': (1107, 1083),
    'stm32f4xx_hal_dma_ex.c': (1254, 1245),
    'stm32f4xx_hal_exti.c': (288, 274),
    'stm32f4xx_hal_flash.c': (532, 526),
    'stm32f4xx_hal_gpio.c': (515, 508),
    'stm32f4xx_hal_rcc.c': (1139, 1055),
    'stm32f4xx_hal_rcc_ex.c': (461, 445),
    'stm32f4xx_ll_utils.c': (408, 384),
}

# --- fixtures -------------------------------------------------------------

FIXTURE = r'''
int lg_pad;
int lg_sink[8];

static int step(int *p) { (*p)++; return *p; }

static int v_if(int a, int b)
{
    int s = 0;
    if (a && b) s += 1;
    if (a || b) s += 2;
    if (!a) s += 4;
    if (!(a && b)) s += 8;
    if (!(a || b)) s += 16;
    if (a && !b) s += 32;
    if (!a || !b) s += 64;
    if (!(!a && b)) s += 128;
    return s;
}

static int v_side(int a, int b)
{
    int n = 0, s = 0;
    if (step(&n) > 0 && a) s += n;
    if (a || step(&n) > 0) s += n;
    if (b && step(&n) > 0) s += n;
    if (!a || step(&n) > 0) s += n;
    if (a && b && step(&n) > 0) s += n;
    s += n * 100;
    return s;
}

static int v_while(int n)
{
    int s = 0;
    while (n && s < 10) { s += n; n--; }
    for (n = 0; n < 4 && !(n & 1); n++) s += 1;
    do { s += 1; } while (!(s & 1) && s < 8);
    return s;
}

static int v_tern(int a, int b)
{
    return (a && b) ? 3 : ((a || b) ? 5 : 7);
}

static int v_value(int a, int b)
{
    int x = a && b;
    int y = a || b;
    int z = !a;
    return x * 4 + y * 2 + z;
}

static int v_ll(long long x, int a)
{
    if (x && a) return 1;
    if (x || a) return 2;
    if (!x) return 3;
    return 4;
}

static int v_misc(char c, const char *p)
{
    if (c && p) return 1;
    if (!c || !p) return 2;
    return 3;
}

int main(void)
{
    int i, r = 0;
    for (i = 0; i < 4; i++) {
        r = r * 7 + v_if(i & 1, (i > 1) & 1);
        r = r * 7 + v_side(i & 1, (i > 0) & 1);
        r = r * 7 + v_while(i + 1);
        r = r * 7 + v_tern(i & 1, (i > 1) & 1);
        r = r * 7 + v_value(i & 1, (i > 1) & 1);
        r = r * 7 + v_ll((long long)i - 1, i & 1);
        r = r * 7 + v_misc((char)i, i ? "x" : 0);
        lg_sink[i & 7] = r & 0xFF;
        r &= 0xFF;
    }
    return r;
}
'''

# Value contexts: no branch consumes the logical value, so the rewrite must
# not fire and both arms must agree byte for byte.
DECLINE = r'''
int dg_pad;
int dg_a, dg_b;

int d_plain(int a, int b)
{
    if (a) return 1;
    if (a & b) return 2;
    if (a == b) return 3;
    return 4;
}

int d_value(int a, int b)
{
    int x = a && b;
    int y = a || b;
    int z = !a;
    dg_a = x;
    dg_b = y;
    return x * 4 + y * 2 + z;
}

int main(void)
{
    return (d_plain(1, 0) + d_plain(1, 1) + d_value(1, 0) + d_value(0, 0)) & 0xFF;
}
'''

# --- python oracle --------------------------------------------------------

def py_step(n):
    return n + 1

def py_if(a, b):
    s = 0
    if a and b: s += 1
    if a or b: s += 2
    if not a: s += 4
    if not (a and b): s += 8
    if not (a or b): s += 16
    if a and not b: s += 32
    if (not a) or (not b): s += 64
    if not ((not a) and b): s += 128
    return s

def py_side(a, b):
    # step(&n) > 0 is always true, so each guard reduces to whether its
    # right-hand side is evaluated at all -- that is what && and || decide.
    n = 0
    s = 0
    n = py_step(n)                 # step(&n) > 0 && a
    if a:
        s += n                     # n is 1 here
    if not a:                      # a || step(&n) > 0
        n = py_step(n)
    s += n
    if b:                          # b && step(&n) > 0
        n = py_step(n)
        s += n
    if a:                          # !a || step(&n) > 0
        n = py_step(n)
    s += n
    if a and b:                    # a && b && step(&n) > 0
        n = py_step(n)
        s += n
    s += n * 100
    return s

def py_while(n):
    s = 0
    while n and s < 10:
        s += n
        n -= 1
    n = 0
    while n < 4 and not (n & 1):
        s += 1
        n += 1
    while True:
        s += 1
        if not ((not (s & 1)) and s < 8):
            break
    return s

def py_tern(a, b):
    return 3 if (a and b) else (5 if (a or b) else 7)

def py_value(a, b):
    x = 1 if (a and b) else 0
    y = 1 if (a or b) else 0
    z = 0 if a else 1
    return x * 4 + y * 2 + z

def py_ll(x, a):
    if x and a: return 1
    if x or a: return 2
    if not x: return 3
    return 4

def py_misc(c, p):
    if c and p: return 1
    if (not c) or (not p): return 2
    return 3

def py_main():
    r = 0
    for i in range(4):
        a = i & 1
        b = 1 if i > 1 else 0
        r = r * 7 + py_if(a, b)
        r = r * 7 + py_side(a, 1 if i > 0 else 0)
        r = r * 7 + py_while(i + 1)
        r = r * 7 + py_tern(a, b)
        r = r * 7 + py_value(a, b)
        r = r * 7 + py_ll(i - 1, a)
        r = r * 7 + py_misc(i, 1 if i else 0)
        r &= 0xFF
    return r

# --- harness --------------------------------------------------------------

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

def write(path, text):
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(STARTUP + text)

def funcs(text):
    """name -> instruction count, split on the function label + .cfi_endproc."""
    out = {}
    cur, n = None, 0
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and not s.startswith('.'):
            cur, n = s[:-1], 0
        if s == '.cfi_endproc' and cur:
            out[cur] = n
            cur = None
        elif H.is_insn(ln) and cur:
            n += 1
    return out

def ite_count(text):
    n = 0
    for ln in text.splitlines():
        m = re.match(r'\s+(IT[A-Z]*)\b', ln)
        if m and H.is_insn(ln):
            n += 1
    return n

def main(argv):
    global WANT_OFF_BYTES, WANT_ON_BYTES
    arkcc = None
    for a in argv[1:]:
        if not a.startswith('-'):
            arkcc = a
            break
    if arkcc is None:
        arkcc = os.path.join(ROOT, 'arkcc.exe' if os.name == 'nt' else 'arkcc')
    if not os.path.exists(arkcc):
        print('setup: no compiler at %s' % arkcc)
        return 2
    if not os.path.exists(os.path.join(ROOT, 'examples', 'ark_test')):
        print('setup: corpus missing under %s' % ROOT)
        return 2

    work = tempfile.mkdtemp(prefix='logbr')
    try:
        units = H.corpus_units()
        if len(units) < 90:
            print('setup: only %d corpus units' % len(units))
            return 2

        # --- 1. off is off ------------------------------------------------
        off, e1 = H.corpus_build(arkcc, work, OFFARM, 'off', units)
        noflag, e2 = H.corpus_build(arkcc, work, OFFARM + [NOFLAG], 'noflag', units)
        if e1 or e2:
            check(False, 'both switch-off arms build', (e1 + e2)[0][:120])
            return 1
        off_i = sum(H.insn_count(t) for t in off.values())
        off_b = sum(len(t.encode('utf-8')) for t in off.values())
        same = all(off[k] == noflag[k] for k in off)
        check(same, '-fno-opt-logbranch is byte-identical to the default arm')
        check((off_i, off_b) == (WANT_OFF_INSNS, WANT_OFF_BYTES),
              'the switch-off corpus is still %d instructions / %d bytes'
              % (WANT_OFF_INSNS, WANT_OFF_BYTES),
              'got %d / %d' % (off_i, off_b))

        # --- 2. it fires, and only where declared --------------------------
        on, e3 = H.corpus_build(arkcc, work, ONARM, 'on', units)
        if e3:
            check(False, 'the switch-on arm builds', e3[0][:120])
            return 1
        on_i = sum(H.insn_count(t) for t in on.values())
        on_b = sum(len(t.encode('utf-8')) for t in on.values())
        check((on_i, on_b) == (WANT_ON_INSNS, WANT_ON_BYTES) and on_b < off_b,
              'the switch-on corpus is %d instructions (%d saved)'
              % (WANT_ON_INSNS, WANT_SAVED),
              'got %d / %d bytes (off %d)' % (on_i, on_b, off_b))
        changed = {}
        grew = []
        for k in sorted(off):
            a = H.insn_count(off[k])
            b = H.insn_count(on[k])
            if b > a:
                grew.append((k, a, b))
            elif b < a:
                changed[k] = (a, b)
        check(not grew, 'no unit grows', str(grew[:3]))
        check(changed == WANT_TU, 'exactly the 8 declared units change',
              'got %d: %s' % (len(changed),
                              ','.join(sorted(set(changed) ^ set(WANT_TU)))))
        check(ite_count(''.join(off.values())) == WANT_ITE_OFF,
              'the switch-off corpus has %d IT blocks' % WANT_ITE_OFF)
        check(ite_count(''.join(on.values())) == WANT_ITE_ON,
              'the switch-on corpus has %d IT blocks' % WANT_ITE_ON)

        # --- 2b. no function grows ----------------------------------------
        shrunk, grown_fn = [], []
        for k in sorted(off):
            fo, fn = funcs(off[k]), funcs(on[k])
            for name, c in fo.items():
                c2 = fn.get(name)
                if c2 is None:
                    grown_fn.append((k, name, 'missing'))
                elif c2 > c:
                    grown_fn.append((k, name, c2 - c))
                elif c2 < c:
                    shrunk.append(c - c2)
        check(not grown_fn, 'no function grows', str(grown_fn[:3]))
        check(len(shrunk) == WANT_SHRUNK_FUNCS and sum(shrunk) == WANT_SAVED,
              'exactly %d functions shrink, by %d in total'
              % (WANT_SHRUNK_FUNCS, WANT_SAVED),
              'got %d / %d' % (len(shrunk), sum(shrunk)))

        # --- 3. it declines when it must ----------------------------------
        write(os.path.join(work, 'decline.c'), DECLINE)
        d_on, derr_on = H.build_asm(arkcc, work, os.path.join(work, 'decline.c'),
                                    BEST + [FLAG], 'decl_on')
        d_off, derr_off = H.build_asm(arkcc, work, os.path.join(work, 'decline.c'),
                                      BEST, 'decl_off')
        if derr_on or derr_off:
            check(False, 'the decline fixture builds', (derr_on or derr_off)[:120])
        else:
            check(d_on == d_off,
                  'a logical value used as a value, if (a) and if (a & b) are '
                  'left byte-identical',
                  'on/off=%d/%d bytes, %d/%d insns'
                  % (len(d_on), len(d_off), H.insn_count(d_on),
                     H.insn_count(d_off)))

        # --- 4. the answer is the same ------------------------------------
        write(os.path.join(work, 'value.c'), FIXTURE)
        want = py_main()
        arms = {}
        for tag, flags in (('base', BEST),
                           ('off', BEST + [NOFLAG]),
                           ('on', ONARM),
                           ('nopass', [FLAG])):
            blob, err = H.build_image(arkcc, work,
                                     os.path.join(work, 'value.c'),
                                           flags, 'val_' + tag)
            if err:
                check(False, 'value: %s arm builds' % tag, err[:120])
                arms = None
                break
            arms[tag] = blob
        if arms is not None:
            if not HAVE_UNICORN:
                skip('value: emulator', 'python package unicorn missing')
            else:
                got, ok = {}, True
                for tag in ('base', 'off', 'on', 'nopass'):
                    st, val, snap, det = H.run_image(arms[tag])
                    if st != 'returned':
                        check(False, 'value: %s arm returns' % tag,
                              '%s %s' % (st, det))
                        ok = False
                        break
                    got[tag] = (val, snap)
                if ok:
                    check(all(v[0] == want for v in got.values()),
                          'value: four arms return %d (Python agrees)' % want,
                          ' '.join('%s=%s' % (k, got[k][0]) for k in got))
                    check(len({v[1] for v in got.values()}) == 1,
                          'value: four arms leave the same RAM snapshot',
                          '%d bytes' % len(got['on'][1]))
                    check(got['base'][1] != bytes(len(got['base'][1])),
                          'value: the snapshot is not all zeros')
                    check(py_if(1, 1) != py_if(1, 0) and py_side(1, 1) != py_side(1, 0),
                          'the oracle separates different inputs')

        # --- 5. cropped out, refused --------------------------------------
        trimmed, why = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_LOGBRANCH=0'],
                                     'arkcc_nolb')
        if trimmed is None:
            skip('a cropped build refuses -fopt-logbranch', why)
        else:
            rc, log = H.run([trimmed, '-target', 'arm', '-O2', '-S',
                             os.path.join(work, 'value.c'), '-o', 't.s', FLAG],
                            work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-logbranch by name',
                  'rc=%d' % rc)
            rc, log = H.run([trimmed, '-target', 'arm', '-O2', '-S',
                             os.path.join(work, 'value.c'), '-o', 't.s'], work)
            check(rc == 0, 'the cropped build still compiles without the flag',
                  'rc=%d' % rc)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('%d check(s) failed:' % len(failures))
        for f in failures:
            print('  - %s' % f)
        return 1
    print('all checks passed%s' % ('  (%d skipped)' % len(skips) if skips else ''))
    return 0

if __name__ == '__main__':
    sys.exit(main(sys.argv))
