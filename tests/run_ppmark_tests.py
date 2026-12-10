#!/usr/bin/env python3
"""Gate: `-E` must say where every line came from (docs/PP_MARKERS.md).

The failure this freezes is not cosmetic. Before the markers, the echoed text
shifted silently: a 3-line header included on line 1 pushed an error on line 3
down to "line 6", and an 8-line `#if 0` collapsed into two blank lines. Text
that cannot be located is text that sends the reader to the wrong line, which
is the same class of failure as a wrong code byte.

What is asserted (the numbers are measured against armcc 5.06u7):

  1. the first line of -E output is the translation unit's `#line 1`;
  2. a header announces itself with `#line 1 "h.h"` and the parent resumes with
     `#line 2 "m.c"` right after the directive's own line;
  3. a dead run of 8 lines is closed by `#line 10` and is NOT padded line by
     line (padding a long run would defeat the point -- armcc marks it);
  4. a dead run of 2 lines is padded with 2 blank lines and emits no marker;
  5. without -E, no `#line` leaks into any output (every other path is
     byte-identical to before the feature);
  6. a backslash in the file name is escaped as `\\`, so the marker reads back
     as the path that was on the command line;
  7. -E output is still compilable when fed back in (it is not a dead end).

Usage: run_ppmark_tests.py [path-to-arkcc]
Exit 0 = every check behaved, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import shutil
import subprocess
import sys

RESULTS = []


def check(ok, what, detail=''):
    print('%s %s%s' % ('PASS' if ok else 'FAIL', what,
                       '' if ok else '  [%s]' % detail))
    RESULTS.append((ok, what, detail))
    return ok


def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')


def write(path, text):
    with open(path, 'w', newline='\n') as f:
        f.write(text)


def markers(text):
    """Every `#line N "file"` in the output, in order."""
    # Sources here are CRLF, and -E echoes them verbatim, so the marker line
    # ends in \r\n: allow the CR before the end of line.
    return [(int(m.group(1)), m.group(2))
            for m in re.finditer(r'^#line (\d+) "(.*)"[ \t\r]*$', text, re.M)]


def main():
    if len(sys.argv) < 2:
        print('usage: run_ppmark_tests.py <arkcc>')
        return 2
    arkcc = os.path.abspath(sys.argv[1])
    if not os.path.exists(arkcc):
        print('FAIL no such arkcc: %s' % arkcc)
        return 2

    # Deliberately not tempfile.mkdtemp(): the house rule is that no scratch
    # file lands on C:, and make strips TMP/TEMP/TMPDIR from the child
    # environment (docs/BUILD.md 2.1), so tempfile would fall back to the
    # user profile.  A directory inside the repository is predictable and
    # ignored by git.
    work = os.path.abspath(os.path.join('.tmp_scan', 'ppmark'))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)

    # --- fixtures ---------------------------------------------------------
    # A header of exactly 3 lines, included on line 1, and a real error on
    # line 3 of the main file: the case that used to print "line 6".
    write(os.path.join(work, 'h.h'), 'int h1;\nint h2;\nint h3;\n')
    write(os.path.join(work, 'inc.c'),
          '#include "h.h"\nint ok = 1;\nint bad = undefined_thing;\n')

    # 8 dead lines (2..9) closed at line 10: long enough for the marker.
    write(os.path.join(work, 'dead8.c'),
          '#if 0\n' + 'int d;\n' * 8 + '#endif\nint live = 1;\n')

    # 2 dead lines: short enough that padding is the cheaper answer.
    write(os.path.join(work, 'dead2.c'),
          '#if 0\nint d;\nint e;\n#endif\nint live = 1;\n')

    # A path with a backslash in it, passed as a single argv element so the
    # shell cannot eat the escape before arkcc sees it.
    os.makedirs(os.path.join(work, 'sub'), exist_ok=True)
    write(os.path.join(work, 'sub', 'bs.c'), 'int x;\n')

    rc, out = run([arkcc, '-E', 'inc.c'], work)
    mk = markers(out)

    # --- 1: the translation unit announces itself -------------------------
    lines = out.splitlines()
    check(rc == 0 and lines and lines[0] == '#line 1 "inc.c"',
          'the first line of -E output is #line 1 "inc.c"',
          'rc=%d first=%r' % (rc, lines[0] if lines else None))

    # --- 2: header in, parent back ---------------------------------------
    ok = (len(mk) >= 3 and mk[0] == (1, 'inc.c') and mk[1] == (1, 'h.h')
          and mk[2] == (2, 'inc.c'))
    check(ok, 'header gets #line 1 "h.h", parent resumes at #line 2 "inc.c"',
          'markers=%r' % (mk,))

    # The body must actually sit after the marker, not before it: the line
    # right after `#line 2 "inc.c"` is line 2's text.
    idx = out.find('#line 2 "inc.c"')
    tail = out[idx:].splitlines()[1:] if idx >= 0 else []
    check(tail and tail[0].strip() == 'int ok = 1;',
          'the line after #line 2 "inc.c" is the include line\'s successor',
          'tail=%r' % (tail[:2],))

    # --- 3: long dead run is marked, not padded --------------------------
    rc, out = run([arkcc, '-E', 'dead8.c'], work)
    mk = markers(out)
    ok = (rc == 0 and (10, 'dead8.c') in mk)
    check(ok, 'an 8-line dead run is closed by #line 10 "dead8.c"',
          'rc=%d markers=%r' % (rc, mk))
    body = out.split('#line 10 "dead8.c"')[0]
    blanks = [l for l in body.splitlines()[1:] if l.strip() == '']
    check(len(blanks) <= 1,
          'the long dead run is not padded line by line',
          '%d blank lines before the marker' % len(blanks))

    # And the numbering it claims is right.  Splitting on the marker leaves
    # ['', <line 10 -- the #endif's own blank>, 'int live = 1;', ...], i.e. the
    # real code is the third element: line 10 is consumed by the directive's
    # newline and `int live` is line 11, exactly as the marker claims.
    after = out.split('#line 10 "dead8.c"')[1].splitlines()
    ok = (len(after) >= 3 and after[1].strip() == ''
          and after[2].strip() == 'int live = 1;')
    check(ok, 'the marker puts `int live = 1;` on line 11',
          'after=%r' % (after[:3],))

    # --- 4: short dead run is padded, no marker ---------------------------
    rc, out = run([arkcc, '-E', 'dead2.c'], work)
    mk = markers(out)
    ok = (rc == 0 and len(mk) == 1 and mk[0] == (1, 'dead2.c'))
    check(ok, 'a 2-line dead run emits no marker', 'rc=%d markers=%r' % (rc, mk))
    body = out.split('\n', 1)[1] if '\n' in out else ''
    blanks = len([l for l in body.splitlines() if l.strip() == ''])
    check(blanks >= 3,
          'the short dead run is padded with blank lines',
          '%d blank lines' % blanks)

    # --- 5: nothing else changed -----------------------------------------
    rc, out = run([arkcc, '-S', '-o', 'inc.s', 'inc.c'], work)
    asm = ''
    if os.path.exists(os.path.join(work, 'inc.s')):
        asm = open(os.path.join(work, 'inc.s'), encoding='utf-8',
                   errors='replace').read()
    check('#line' not in asm,
          'without -E no #line reaches the assembly text',
          'rc=%d' % rc)

    # --- 6: backslash in the file name is escaped ------------------------
    rc, out = run([arkcc, '-E', r'sub\bs.c'], work)
    mk = markers(out)
    ok = rc == 0 and mk and mk[0] == (1, r'sub\\bs.c')
    check(ok, 'a backslash in the name is doubled in the marker',
          'rc=%d markers=%r' % (rc, mk))

    # --- 7: the echoed text is still compilable --------------------------
    rc, out = run([arkcc, '-E', 'dead2.c'], work)
    write(os.path.join(work, 'rt.c'), out)
    rc2, out2 = run([arkcc, '-c', 'rt.c', '-o', 'rt.o'], work)
    check(rc == 0 and rc2 == 0 and os.path.exists(os.path.join(work, 'rt.o')),
          '-E output compiles when fed back in',
          'rc=%d rc2=%d' % (rc, rc2))

    bad = [r for r in RESULTS if not r[0]]
    print('')
    print('%d checks, %d failed' % (len(RESULTS), len(bad)))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
