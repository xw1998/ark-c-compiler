#!/usr/bin/env python3
"""Gate: a diagnostic must name the file and line the user wrote.

The failure this freezes is the first item of docs/DEBT.md: the lexer counts
lines of the *preprocessed* text, and that text is the translation unit with
every header spliced in and every `#if 0` run deleted.  So a 3-line header
included on line 1 pushed an error on line 3 of the main file down to
"line 6", and an error inside the header was printed with the *main* file's
name and a number that exists in nobody's file.

The fix is a side map (include/srcmap.h): the preprocessor records which
(file, line) produced each output line; the diagnostic layer translates the
position when it prints.  Nothing the lexer counts moves, so `.loc` and every
object byte stay what they were -- and the second half of this gate proves it
by comparing a build with the map against one without, byte for byte.

What is asserted:

  1. an error on line 3 after a 3-line header prints "line 3" (was "line 6");
  2. an error inside a header names the header and the line inside it;
  3. the echoed source line is the header's own text, not a shifted main line;
  4. an error after an `#if 0` block prints the line it is really on;
  5. the echo of a main-file error still shows that line's own text;
  6. `#line 100 "virt.c"` makes __LINE__ 100 and __FILE__ "virt.c";
  7. a diagnostic after `#line` is reported at the remapped line and file;
  8. -DARKCC_FEATURE_LINE_MAP=0 restores the old numbering exactly (both the
     main-file shift and the header's borrowed main name) -- OFF IS OFF;
  9. the cropped and full builds write byte-identical assembly and objects for
     a unit with a header, a dead zone and functions (no `.loc` drift).

Usage: run_srcmap_tests.py [path-to-arkcc]
Exit 0 = every check behaved, 1 = a check failed, 2 = setup problem.
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H

check = H.check
build_arkcc, run = H.build_arkcc, H.run


def write(path, text):
    with open(path, 'w', newline='\n') as f:
        f.write(text)


def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def main():
    if len(sys.argv) < 2:
        print('usage: run_srcmap_tests.py <arkcc>')
        return 2
    on = os.path.abspath(sys.argv[1])
    if not os.path.exists(on):
        print('FAIL no such arkcc: %s' % on)
        return 2

    # Scratch goes under the system temp dir (TMP/TEMP first) so the output
    # path stays ASCII; a repo-relative path can carry non-ASCII characters
    # that the 32-bit linker cannot open (docs/S225SRCMAPWORK.md).
    work = tempfile.mkdtemp(prefix='arkcc_srcmap_')

    off, why = build_arkcc(work, ['-DARKCC_FEATURE_LINE_MAP=0'], 'arkcc_off')
    if off is None:
        shutil.rmtree(work, ignore_errors=True)
        print('FAIL the -DARKCC_FEATURE_LINE_MAP=0 build did not link: %s' % why)
        return 1

    # --- fixtures ---------------------------------------------------------
    # Exactly 3 lines, included on line 1, error on line 3 of the main file.
    write(os.path.join(work, 'h3.h'),
          '#define H1 1\n#define H2 2\n#define H3 3\n')
    write(os.path.join(work, 'inc3.c'),
          '#include "h3.h"\nint main(void) {\n    return undefined_thing;\n}\n')

    # An error inside the header itself.
    write(os.path.join(work, 'hbad.h'),
          '#define HB 1\nint broken = bad_ident;\n')
    write(os.path.join(work, 'incbad.c'),
          '#include "hbad.h"\nint ok;\n')

    # Four dead lines, error on the real line 6.
    write(os.path.join(work, 'dead.c'),
          '#if 0\nint a;\nint b;\nint c;\n#endif\n'
          'int main(void) { return nope; }\n')

    # C99 6.10.4 remapping.
    write(os.path.join(work, 'remap.c'),
          '#line 100 "virt.c"\n'
          'int x = __LINE__;\n'
          'const char *f = __FILE__;\n'
          'int y = broken_x;\n')

    # Byte-identity fixture: header + dead zone + real code.  No __LINE__ /
    # #line here on purpose -- those change the program text, and the point of
    # this comparison is that the *presentation* change moved no code byte.
    write(os.path.join(work, 'bh.h'),
          '#define K 7\n'
          'static int hfun(int v) { return v * K; }\n')
    write(os.path.join(work, 'body.c'),
          '#include "bh.h"\n'
          '#if 0\n'
          'int dead_one;\n'
          'int dead_two;\n'
          '#endif\n'
          'int leaf(int a, int b) { return a * 3 + b; }\n'
          'int main(void)\n'
          '{\n'
          '    int i, s = 0;\n'
          '    for (i = 0; i < 5; i++)\n'
          '        s += leaf(i, hfun(i));\n'
          '    return s;\n'
          '}\n')

    # --- 1: the header no longer shifts the main-file number --------------
    rc, out = run([on, '-c', 'inc3.c', '-o', 'inc3_on.o'], work)
    check(rc == 1 and '"inc3.c", line 3' in out,
          'an error on line 3 after a 3-line header prints line 3',
          'rc=%d out=%r' % (rc, out.strip().splitlines()[:1]))
    check('line 6' not in out, 'the shifted number (line 6) is gone')

    # --- 2/3: an error inside a header names the header ------------------
    rc, out = run([on, '-c', 'incbad.c', '-o', 'incbad_on.o'], work)
    check(rc == 1 and '"hbad.h", line 2' in out,
          'an error inside a header names the header and its line',
          'rc=%d out=%r' % (rc, out.strip().splitlines()[:1]))
    check('int broken = bad_ident;' in out,
          'the echo shows the header line the user wrote')

    # --- 4: a dead zone no longer shifts the number ----------------------
    rc, out = run([on, '-c', 'dead.c', '-o', 'dead_on.o'], work)
    check(rc == 1 and '"dead.c", line 6' in out,
          'an error after an #if 0 block prints its real line',
          'rc=%d out=%r' % (rc, out.strip().splitlines()[:1]))

    # --- 5: the echo of a main-file error is still that line's text ------
    check('int main(void) { return nope; }' in out,
          'the echo of a main-file error shows its own line')

    # --- 6: #line drives __LINE__ and __FILE__ ---------------------------
    rc, out = run([on, '-E', 'remap.c'], work)
    check(rc == 0 and 'int x = 100;' in out,
          '#line 100 makes __LINE__ 100', 'rc=%d' % rc)
    check(rc == 0 and '"virt.c"' in out,
          '#line 100 "virt.c" makes __FILE__ "virt.c"')

    # --- 7: a diagnostic after #line is remapped -------------------------
    rc, out = run([on, '-c', 'remap.c', '-o', 'remap_on.o'], work)
    check(rc == 1 and '"virt.c", line 102' in out,
          'a diagnostic after #line is reported at the remapped position',
          'rc=%d out=%r' % (rc, out.strip().splitlines()[:1]))

    # --- 8: the crop restores the old numbering exactly ------------------
    rc, out = run([off, '-c', 'inc3.c', '-o', 'inc3_off.o'], work)
    check(rc == 1 and '"inc3.c", line 6' in out,
          'with the map off the old shifted number (line 6) is back',
          'rc=%d out=%r' % (rc, out.strip().splitlines()[:1]))
    rc, out = run([off, '-c', 'incbad.c', '-o', 'incbad_off.o'], work)
    check(rc == 1 and '"incbad.c", line 2' in out and 'hbad.h' not in out,
          'with the map off a header error keeps the old main-file name')

    # --- 9: OFF IS OFF -- assembly and objects byte-identical ------------
    for tag, args in (('asm', ['-S']), ('obj', ['-c'])):
        ext = '.s' if tag == 'asm' else '.o'
        a = os.path.join(work, 'body_on' + ext)
        b = os.path.join(work, 'body_off' + ext)
        rca, la = run([on] + args + ['-o', a, 'body.c'], work)
        rcb, lb = run([off] + args + ['-o', b, 'body.c'], work)
        ok = rca == 0 and rcb == 0 and os.path.exists(a) and \
            os.path.exists(b) and read_bytes(a) == read_bytes(b)
        detail = 'rc=%d/%d' % (rca, rcb)
        if rca != 0:
            detail += ' ' + (la.strip().splitlines() or [''])[0]
        check(ok, 'the %s of a unit with a header and a dead zone is byte-identical'
              % ('assembly' if tag == 'asm' else 'object'), detail)
        if tag == 'asm' and ok:
            check('.loc' in H.read_text(a),
                  'the identical assembly really carries .loc directives')

    bad = len(H.failures)
    print('')
    print('%d failed' % bad)
    shutil.rmtree(work, ignore_errors=True)
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
