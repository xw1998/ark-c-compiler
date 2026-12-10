# The `-E` line-marker contract (`#line`)

`arkcc -E` prints **text meant for people and for other tools**. Its only use is "locate the
problem from the text", so it has to answer one question: **which file and line did this line
come from?**

Before the markers existed it could not answer, and not merely by omission -- it answered
**wrong**:

```c
/* m.c */
#include "h.h"          /* h.h is 3 lines */
int ok = 1;
int bad = undefined_thing;     /* really line 3 */
```

```
$ arkcc -E m.c
int h1;                    <- the 3 header lines spliced in
int h2;
int h3;

int ok = 1;
int bad = undefined_thing;
```

No markers at all, and the 3 header lines push every later line of the main file down by 3.
`#if 0` regions fail the same way: the whole region collapses into two blank lines (one for
`#if`, one for `#endif`), so every line after it is off by the region's length.

## 1. The three places a marker is emitted (measured armcc 5.06u7 shape)

| When | Output |
| --- | --- |
| entering a file (translation unit or header), before its first line | `#line 1 "m.c"` / `#line 1 "h.h"` |
| back in the parent after `#include`, after that directive's own line | `#line 2 "m.c"` |
| a run of lines that produced no output reaches 6+, before the directive that ends it | `#line 10 "m.c"` |

The third is armcc's choice: short dead runs are padded with blank lines (cheap and just as
exact), long ones are realigned by one marker instead of padding every line. The threshold is
the measured 6.

`#line N "f"` means what C99 6.10.4 says: **the next physical line is N**. So every marker is
emitted *before* the line it names -- on return from an `#include` the directive's own line is
written first, then the marker, so the parent's next real line lands on `N+1`.

## 2. Why only `-E` turns this on

The preprocessor hands its text to the lexer through **the same buffer**. Once
`#line 12 "f.c"` is in it, the lexer would need a new directive plus a way to change its own
line number and file name -- that is a different job (see §4). So the markers are switchable:
only `-E` enables them, and every other path is byte-identical to before.

## 3. Gate

`make test-ppmark` (`tests/run_ppmark_tests.py`) asserts:

1. the first line of `-E` output is the main file's `#line 1`;
2. a header gets its own `#line 1 "h.h"`, and the parent resumes with `#line 2 "m.c"`;
3. an 8-line dead region yields `#line 10` and does **not** pad 8 blank lines;
4. a 2-line dead region pads 2 blank lines and emits no marker;
5. without `-E` no `#line` appears in the output (nothing else changed);
6. backslashes in the file name are escaped as `\\`, so reading the marker back gives the
   path that was on the command line;
7. `-E` output compiles when fed back in.

## 4. Still not done (registered as debt)

- **The internal pipeline (`-c`) still numbers lines wrongly**: after a header or a dead
  region, positions are offset exactly as before -- an error on line 3 after a 3-line
  `#include` still prints `line 6`. Fixing it means teaching the lexer `#line`, giving `Token`
  a file name, and letting `diag` echo headers (today only the main file is echoable, see
  "Only the main file is echoable" in `src/diag.c`). That is an architectural change, not a
  patch.
- **The `#line` directive itself is still inert**: `src/preproc.c` still says "accepted and
  ignored". The markers above are an *output* contract; the input side needs the same `Token`
  file-name machinery.
- **`__FILE__` reports the main file inside a header** (C99 wants the current file) -- same
  debt as above.
