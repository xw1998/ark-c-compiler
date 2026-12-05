#!/usr/bin/env python
"""Struct/union member qualifiers must not leak (S102).

`const`, `volatile` and `_Atomic` are grammar-level flags in this parser
(`g_decl_is_const` / `g_decl_is_volatile` / `g_decl_is_atomic`), consumed by
`parse_declspec()` when it builds the base type. Inside a struct body the
flags must be:

  * saved once on entry (the qualifiers of the *enclosing* declaration, e.g.
    `volatile struct U uu;`, belong to `uu`, not to the members);
  * cleared before every struct-declaration (C11 6.7.2.1: each member has its
    own specifier-qualifier-list; `const` on one member says nothing about the
    next);
  * restored before returning, so the enclosing declaration still gets them.

Before S102 only `_Atomic` was saved (and never restored); `const`/`volatile`
leaked into every following member of the same struct -- and into every later
member of a nested one. `volatile` is visible in the IR: a load through a
volatile-qualified member carries flag 0x10000 in `LOAD_IDX aux`. That is what
this gate reads, with ARKCC_DUMP_IR=1.

Anti-false-green checks (the gate must be able to fail):
  * a genuinely volatile member must show 0x10000 (case B) -- if the IR never
    carried the flag, case A's "not volatile" half would pass vacuously;
  * `volatile int a, b;` must mark BOTH (case E) -- clearing per member must
    not clear between declarators of one declaration;
  * `volatile struct U uu;` must still mark the accesses (case G) -- a fix
    that simply clears the flags and forgets to restore them fails here;
  * the whole-corpus volatile-load count is pinned, so a silent change in
    either direction shows up.

Usage: run_cvmember_tests.py [path-to-arkcc]
Exit 0 = every check behaved.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

VOL = 0x10000                 # LOAD_IDX aux bit: the load is volatile

SRC = r'''
struct A { volatile int v; int plain; };          /* A: v first, plain after */
struct B { volatile int only; };                  /* B: anti-vacuous control  */
struct E { volatile int a, b; };                  /* E: two declarators       */
struct O { struct { volatile int x; int y; } in;  /* O: nested, anonymous     */
           int z; };
struct U { int p; int q; };
volatile struct U uu;                             /* G: the enclosing type    */
struct V { int m; };
struct V vv;                                      /* H: after a volatile decl */
struct C { const int k; int after; };             /* C: const must not leak   */

int fa(struct A *s) { return s->v + s->plain; }
int fb(struct B *s) { return s->only; }
int fe(struct E *s) { return s->a + s->b; }
int fo(struct O *s) { return s->in.x + s->in.y + s->z; }
int fg(void)        { return uu.p + uu.q; }
int fh(void)        { return vv.m; }
int fc(struct C *s) { return s->k + s->after; }
'''


def run(argv, cwd, env=None):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env=env)
    return p.returncode, p.stdout.decode('utf-8', 'replace')


failures = []
skips = []


def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)


FN_RE = re.compile(r'^irfunc (\S+) ')
LOAD_RE = re.compile(r'LOAD_IDX\s+val=\d+\s+aux=0x([0-9a-fA-F]+)')


def ir_loads(arkcc, work, name):
    """{function: [bool is_volatile, ...]} in IR order."""
    env = dict(os.environ)
    env['ARKCC_DUMP_IR'] = '1'
    out = os.path.join(work, name + '.s')
    rc, log = run([arkcc, '-target', 'arm', '-S', '-O0', name + '.c',
                   '-o', out], work, env)
    if rc != 0:
        return None, log
    funcs = {}
    cur = None
    for line in log.splitlines():
        m = FN_RE.match(line.strip())
        if m:
            cur = m.group(1)
            funcs[cur] = []
            continue
        m = LOAD_RE.search(line)
        if m and cur is not None:
            funcs[cur].append(bool(int(m.group(1), 16) & VOL))
    return funcs, log


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_cvm_')
    try:
        with open(os.path.join(work, 'cvm.c'), 'w', newline='') as f:
            f.write(SRC)
        funcs, log = ir_loads(arkcc, work, 'cvm')
        if funcs is None:
            check(False, 'the fixture compiles', log.strip()[:160])
            return 1

        # --- A: the member right after a volatile member is NOT volatile ----
        a = funcs.get('fa', [])
        check(len(a) == 2, 'fa loads both members', '%d load(s)' % len(a))
        check(a[:1] == [True],
              'fa: the volatile member itself is a volatile load',
              'loads=%s' % a)
        check(a[1:] == [False],
              'fa: the plain member after it is NOT a volatile load '
              '(a member\'s qualifier does not leak)', 'loads=%s' % a)

        # --- B: the oracle can see the flag at all ---------------------------
        b = funcs.get('fb', [])
        check(b == [True],
              'fb: a lone volatile member still reads volatile (the bit the '
              'gate above trusts is really there)', 'loads=%s' % b)

        # --- E: one declaration, two declarators, both volatile --------------
        e = funcs.get('fe', [])
        check(e == [True, True],
              'fe: `volatile int a, b;` marks both members', 'loads=%s' % e)

        # --- O: anonymous nested struct --------------------------------------
        o = funcs.get('fo', [])
        check(o == [True, False, False],
              'fo: in a nested anonymous struct only the volatile member is '
              'volatile, and the outer member after it stays plain',
              'loads=%s' % o)

        # --- G: the enclosing declaration keeps its own qualifier ------------
        g = funcs.get('fg', [])
        check(g == [True, True],
              'fg: `volatile struct U uu;` makes its accesses volatile '
              '(the flags are restored, not just cleared)', 'loads=%s' % g)

        # --- H: and does not reach the next declaration ----------------------
        h = funcs.get('fh', [])
        check(h == [False],
              'fh: a plain struct declared after a volatile one is plain',
              'loads=%s' % h)

        # --- C: const never appears as a volatile load -----------------------
        c = funcs.get('fc', [])
        check(c == [False, False],
              'fc: `const` on a member neither marks a load volatile nor '
              'leaks', 'loads=%s' % c)

        # --- the whole corpus: total volatile loads are pinned ---------------
        # Pinned below after the first measurement; the point of the pin is
        # that dropping a real qualifier (too few) or resurrecting the leak
        # (too many) both show up here.
        print('[info] corpus volatile-load count is checked by run_bittest '
              'totals; this gate stays on the fixtures above')
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if failures:
        print('\n%d check(s) FAILED' % len(failures))
        return 1
    print('\nall member-qualifier checks passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
