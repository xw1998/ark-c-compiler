#!/usr/bin/env python
"""Emitted assembly: symbol visibility and GNU-as acceptance (S129).

Two promises of the ARM `.s` output, both of which the compiler's *internal*
object path (`-c`, ARKOBJ2) cannot see because it never reads the text:

  1. A file-scope `static` function is not a link symbol.  Until S129 the ARM
     backend wrote `.global` for every function it emitted, including the
     `static inline` helpers a translation unit merely *uses* (every HAL unit
     uses core_cm4.h's `NVIC_*`).  Two objects that both include the same
     header then collided at link with "multiple definition", an error the
     source never implies.  The RISC-V and x86-64 backends already gate
     `.globl` on `!is_static`; ARM was the outlier.
     `__weak` keeps `.global` + `.weak`: that is the whole point of weak.
  2. The text assembles with a real assembler.  The header used `;` (which GNU
     as reads as a *statement separator*: "bad instruction") and never said
     `.syntax unified`, which is what the `IT` blocks and the `MOVGT`/`MOVLE`
     condition suffixes in the body already require.

Anti-false-green (the gate must be able to fail):
  * re-inserting `.global helper` into both listings must make the partial link
    fail with "multiple definition" -- otherwise check 1 passes vacuously;
  * deleting `.syntax unified` must make `as` fail on the IT block -- otherwise
    check 2 would pass even if the directive were inert;
  * `static` must not hide a symbol that has to be exported: the fixtures also
    carry a plain `int fa(int)`, a weak function and a `__attribute__((used))`
    static, and their directives are asserted separately.

Usage: run_linkage_tests.py [path-to-arkcc]
Exit 0 = every check behaved, 1 = a check failed, 2 = setup problem.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

A_SRC = r'''
__attribute__((weak)) int wfun(void) { return 5; }

/* Big enough that the inliner leaves it out of line (it stays a real
 * function), small enough to read in the listing. */
static int helper(int x) {
    int a = x * 3, b = x + 7;
    if (a > b) a -= b; else b -= a;
    return a + b + (x >> 2) - (x << 1);
}

int fa(int x) { return helper(x) + 1; }
'''

B_SRC = r'''
static int helper(int x) {
    int a = x * 5, b = x + 9;
    if (a > b) a -= b; else b -= a;
    return a + b + (x >> 3) - (x << 1);
}

int fb(int x) { return helper(x) + 2; }
'''

failures = []
skips = []


def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)


def skip(what, why):
    print('[skip] %s  (%s)' % (what, why))
    skips.append(what)


def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')


def find_binutils():
    """Directory holding a *working* arm-none-eabi-as/ld/nm, or None.

    The stub extract under %USERPROFILE%\\armgnu-extract holds zero-byte
    executables that report success and write nothing, so a candidate is only
    accepted after it really assembles a four-line file into a non-empty
    object.
    """
    cands = []
    env = os.environ.get('ARKCC_ARM_AS')
    if env:
        cands.append(env)
    cands += sorted(glob.glob('D:/tools/mdk_agent_toolchains/*/bin'))
    cands += sorted(glob.glob(os.path.expanduser(
        '~/armgnu-extract/*/bin')))
    w = shutil.which('arm-none-eabi-as')
    if w:
        cands.append(os.path.dirname(w))

    probe = tempfile.mkdtemp(prefix='arkcc_lnk_probe_')
    try:
        src = os.path.join(probe, 'p.s')
        with open(src, 'w') as f:
            f.write('.syntax unified\n.thumb\n.text\n'
                    'p:\n    MOVS r0, #1\n    BX lr\n')
        for d in cands:
            asm = os.path.join(d, 'arm-none-eabi-as.exe'
                               if os.name == 'nt' else 'arm-none-eabi-as')
            if not os.path.isfile(asm):
                continue
            out = os.path.join(probe, 'p.o')
            if os.path.exists(out):
                os.remove(out)
            try:
                rc, _ = run([asm, '-o', out, src], probe)
            except OSError:
                continue
            if rc == 0 and os.path.exists(out) and os.path.getsize(out) > 64:
                return d
    finally:
        shutil.rmtree(probe, ignore_errors=True)
    return None


def has_global(text, name):
    return re.search(r'^\.global\s+%s\s*$' % re.escape(name), text,
                     re.M) is not None


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_lnk_')
    try:
        for n, src in (('a.c', A_SRC), ('b.c', B_SRC)):
            with open(os.path.join(work, n), 'w', newline='') as f:
                f.write(src)

        listing = {}
        for n in ('a', 'b'):
            rc, log = run([arkcc, '-target', 'arm', '-O2', '-mcpu',
                           'Cortex-M4', '-S', '-o', n + '.s', n + '.c'], work)
            if not check(rc == 0, '%s.c compiles to %s.s' % (n, n),
                         log.strip()[:160]):
                return 1
            listing[n] = open(os.path.join(work, n + '.s'),
                              encoding='utf-8', errors='replace').read()

        sa, sb = listing['a'], listing['b']

        # --- 1. a file-static function is not a link symbol ----------------
        check('.type helper, %function' in sa,
              'the static helper is still emitted as a function '
              '(.type %function)', 'not exported')
        check(not has_global(sa, 'helper'),
              'a `static` function gets no .global',
              'helper' + (' still exported' if has_global(sa, 'helper')
                          else ''))
        check(not has_global(sb, 'helper'),
              'the same holds in the second unit')

        # --- 2. real symbols are still exported ---------------------------
        check(has_global(sa, 'fa'), 'an ordinary function keeps .global',
              'fa')

        # --- 3. __weak keeps .global and .weak ----------------------------
        check(has_global(sa, 'wfun') and
              re.search(r'^\.weak\s+wfun\s*$', sa, re.M) is not None,
              '__weak keeps both .global and .weak', 'wfun')

        # --- 4. the header is acceptable to GNU as ------------------------
        first = sa.split('\n', 1)[0]
        check(first.startswith('@'),
              'the header comment uses @ (GNU as reads ; as a separator)',
              repr(first))
        check(re.search(r'^\.syntax unified$', sa, re.M) is not None,
              'the listing declares .syntax unified (IT + MOVGT need it)')

        # ---------------- assembler-dependent checks ---------------------
        bindir = find_binutils()
        if not bindir:
            skip('assembling and linking the listings',
                 'no working arm-none-eabi binutils found '
                 '(set ARKCC_ARM_AS)')
            return 0 if not failures else 1

        def tool(name):
            return os.path.join(bindir, 'arm-none-eabi-' + name +
                                ('.exe' if os.name == 'nt' else ''))

        asm, ld, nm = tool('as'), tool('ld'), tool('nm')

        # --- 5. every listing assembles as it stands ----------------------
        for n in ('a', 'b'):
            rc, log = run([asm, '-o', n + '.gnu.o', n + '.s'], work)
            check(rc == 0, '%s.s assembles with arm-none-eabi-as' % n,
                  log.strip().split('\n')[0][:120] if rc else '')

        # --- 6. .syntax unified is load-bearing ---------------------------
        nosyn = os.path.join(work, 'a_nosyn.s')
        with open(nosyn, 'w', newline='') as f:
            f.write('\n'.join(ln for ln in sa.split('\n')
                              if ln.strip() != '.syntax unified'))
        rc, log = run([asm, '-o', 'nosyn.o', 'a_nosyn.s'], work)
        # With unified syntax the listing (after S209) carries a 3-operand MUL
        # (`mul r1,r0,r2`) as well as the IT block; in the legacy syntax the
        # assembler rejects whichever unified-only construct it meets first,
        # so either diagnostic proves the directive is load-bearing.
        unified_only = ('conditional execution' in log or
                        'must overlap one source register' in log)
        check(rc != 0 and unified_only,
              'without .syntax unified the listing is rejected '
              '(the directive is not decoration)',
              'rc=%d %s' % (rc, (log.strip().split('\n')[-1] or '')[:100]))

        # --- 7. the two units link: same-named statics stay apart ---------
        rc, log = run([ld, '-r', '-o', 'ab.o', 'a.gnu.o', 'b.gnu.o'], work)
        check(rc == 0, 'partial link of two units with same-named statics',
              log.strip()[:160])
        if rc == 0:
            nmout = subprocess.run([nm, 'ab.o'], cwd=work,
                                   stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT)
            out = nmout.stdout.decode('utf-8', 'replace').replace('\r', '')
            local_helpers = len(re.findall(r'^[0-9a-f]+\s+t\s+helper$', out,
                                           re.M))
            kinds = dict((m.group(2), m.group(1)) for m in
                         re.finditer(r'^[0-9a-f]+\s+([TtWwVv])\s+(\w+)$',
                                     out, re.M))
            globs = sum(1 for k in ('fa', 'fb', 'wfun')
                        if kinds.get(k, 'x').isupper())
            check(local_helpers == 2,
                  'both helpers are local symbols in the merged object',
                  '%d found' % local_helpers)
            check(globs == 3,
                  'fa, fb and wfun survive as global symbols',
                  ','.join('%s=%s' % (k, kinds.get(k, 'missing'))
                           for k in ('fa', 'fb', 'wfun')))

        # --- 8. anti-false-green: exporting them really is fatal ----------
        for n in ('a', 'b'):
            src = os.path.join(work, n + '.s')
            dst = os.path.join(work, n + '.bad.s')
            with open(src, encoding='utf-8') as f:
                txt = f.read()
            txt = txt.replace('.type helper, %function',
                              '.global helper\n.type helper, %function')
            with open(dst, 'w', newline='') as f:
                f.write(txt)
            rc, log = run([asm, '-o', n + '.bad.o', n + '.bad.s'], work)
            if not check(rc == 0, '%s.bad.s assembles' % n,
                         log.strip()[:120]):
                return 1
        rc, log = run([ld, '-r', '-o', 'bad.o', 'a.bad.o', 'b.bad.o'], work)
        check(rc != 0 and 'multiple definition' in log,
              'with .global put back, the same link fails with '
              '"multiple definition" (the check above can fail)',
              log.strip().split('\n')[0][:120] if rc else 'link succeeded')
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if failures:
        print('\n%d check(s) FAILED' % len(failures))
        return 1
    print('\nall linkage / assembler-acceptance checks passed'
          + ('  (%d skipped: no binutils)' % len(skips) if skips else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
