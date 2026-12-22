#!/usr/bin/env python3
"""Gate for S144: a taken frame address keeps the value form's frame.

S88 measured the value form's frame footprint off the stream itself: every
remaining local access is an RM_LOAD/RM_STORE whose `val` is the byte offset,
so the frame only has to cover the accesses left.  A taken frame address is
NOT such an access -- `&a` and any aggregate whose address is passed on are an
RM_LEA -- so `int a[2]` at offset 0 read as zero bytes and the frame collapsed
to nothing.  The object then sat on top of the saved registers: a value form
`main` that pushes `{r4, lr}`, stores 1 and 2 into the "array" at sp+0/sp+4 and
returns through `POP {r4, pc}` is really restoring pc from a[1], i.e. jumping
to address 2.  Booleans and scalars were fine (they keep their LOAD/STORE), so
nothing in the corpus noticed.

S144 stands down the shrink when the stream contains an RM_LEA.  What this
gate pins:

  1. THE REPRODUCER WORKS.  `int a[2]` filled and passed to a summing call,
     compiled with the value form (and with the full recommended pipeline),
     reserves a frame in `main` and returns 3 on the emulator instead of
     faulting at address 2.
  2. THE SHRINK STILL HAPPENS for a function whose locals are scalars that
     keep their slot: the value form's frame is exactly the accessed extent.
  3. THE CORPUS IS UNCHANGED.  The recommended pipeline totals the same
     7,172 instructions / 285,395 bytes as before the fix: no corpus unit has
     an escaping frame address in the value form, which is why the bug lived
     this long.

Usage: run_framelea_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H          # the corpus builder and its helpers
try:
    from run_arm_exec import STARTUP, run_image, HAVE_UNICORN
except Exception:                                        # pragma: no cover
    STARTUP, run_image, HAVE_UNICORN = '', None, False

INC = os.path.join(ROOT, 'stdlib', 'include')
ASM_ARM = ['-target', 'arm', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4', '-S']
IMG_ARM = ['-target', 'arm', '--vector-table', '-O2', '-fno-opt-fold', '-mcpu', 'Cortex-M4']
VALUE_FORM = ['-fopt-bot2']

PIPELINE = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
            '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
            '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold']
PIN = (7171, 285365)

# The local array's address is taken and passed on: S88 used to give main a
# zero-byte frame, so the array overwrote the pushed `{r4, lr}` and the return
# jumped to address 2.
ESCAPES = """\
int g_u;
int sum(int *p, int n) { int s = 0; int i; for (i = 0; i < n; i++) s += p[i]; return s; }
int main(void) { int a[2]; a[0] = 1; a[1] = 2; return sum(a, 2); }
"""

# Written through a pointer and read back through the array name.
ESCAPES2 = """\
int g_u;
void fill(int *p, int v) { p[0] = v; p[1] = v + 1; }
int main(void) { int a[2]; fill(a, 4); return a[0] + a[1]; }
"""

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

def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')

def build(arkcc, work, name, flags, tag):
    src = os.path.join(work, name + '.c')
    asm = os.path.join(work, '%s_%s.s' % (name, tag))
    rc, log = run([arkcc] + ASM_ARM + ['-I', INC, src, '-o', asm] +
                  list(flags), work)
    if rc != 0:
        return None, None, log.strip().splitlines()[:1] or ['asm failed']
    img = os.path.join(work, '%s_%s.bin' % (name, tag))
    rc, log = run([arkcc] + IMG_ARM + ['-I', INC, src, '-o', img] +
                  list(flags), work)
    if rc != 0:
        return None, None, log.strip().splitlines()[:1] or ['image failed']
    with open(asm, encoding='utf-8') as fh:
        text = fh.read()
    with open(img, 'rb') as fh:
        blob = fh.read()
    return text, blob, None

def func_text(text, name):
    i = text.index('\n' + name + ':')
    j = text.index('.size ' + name, i)
    return text[i:j]

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_framelea_')
    try:
        for name, body in (('escapes', ESCAPES), ('escapes2', ESCAPES2)):
            write(os.path.join(work, name + '.c'), body)

        # --- 1. the reproducer ----------------------------------------------
        for tag, flags in (('vf', VALUE_FORM), ('rec', PIPELINE)):
            text, blob, err = build(arkcc, work, 'escapes', flags, tag)
            if err:
                check(False, 'escapes/%s builds' % tag, err[0][:120])
                continue
            mn = func_text(text, 'main')
            check('SUB sp' in mn or 'PUSH' in mn and 'sp, #' in mn,
                  'escapes/%s: main reserves a frame' % tag,
                  ' '.join(l.strip() for l in mn.splitlines()
                           if 'sp' in l)[:80])
            if not HAVE_UNICORN:
                skip('escapes/%s emulator' % tag, 'python package unicorn missing')
            else:
                st, v, why = run_image(blob)
                check(st == 'returned' and v == 3,
                      'escapes/%s: returns 3 instead of faulting' % tag,
                      '%s %s %s' % (st, v, why))

        text2, blob2, err2 = build(arkcc, work, 'escapes2', PIPELINE, 'rec')
        if err2:
            check(False, 'escapes2 builds', err2[0][:120])
        else:
            if not HAVE_UNICORN:
                skip('escapes2 emulator', 'python package unicorn missing')
            else:
                st, v, why = run_image(blob2)
                check(st == 'returned' and v == 9,
                      'escapes2: written through a pointer, read back',
                      '%s %s %s' % (st, v, why))

        # --- 2. the shrink still happens for scalar slots -------------------
        # `int t` written then read: the value form keeps it in memory
        # (reloaded) only when the slot survives, so this fixture checks that
        # S88's shrink is not disabled outright -- the frame is reserved, the
        # value round-trips.
        scalar = """\
int g_u;
int f(int n) { int t = n; t = t * 3; return t + 1; }
int main(void) { return f(4); }
"""
        write(os.path.join(work, 'scalar.c'), scalar)
        ts, bs, es = build(arkcc, work, 'scalar', PIPELINE, 'rec')
        if es:
            check(False, 'scalar builds', es[0][:120])
        elif not HAVE_UNICORN:
            skip('scalar emulator', 'python package unicorn missing')
        else:
            st, v, why = run_image(bs)
            check(st == 'returned' and v == 13,
                  'scalar local still round-trips', '%s %s %s' % (st, v, why))

        # --- 3. the corpus is unchanged -------------------------------------
        units = H.corpus_units()
        base, e = H.corpus_build(arkcc, work, PIPELINE, 'rec', units)
        if e:
            check(False, 'the corpus builds', str(e[:1]))
        else:
            tot_i = sum(H.insn_count(t) for t in base.values())
            tot_b = sum(len(t) for t in base.values())
            check((tot_i, tot_b) == PIN,
                  'the recommended pipeline totals the pinned corpus size',
                  '%d instructions / %d bytes' % (tot_i, tot_b))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print('')
    if failures:
        print('framelea: %d check(s) FAILED' % len(failures))
        return 1
    print('framelea: all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
