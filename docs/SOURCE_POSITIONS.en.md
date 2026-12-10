# Source positions (2026-12-10)

The compiler has two kinds of "line number", and they used to be treated as one:

- **buffer line**: the physical line of the preprocessed text. This is what the lexer counts.
- **source position**: the `file:line` the user wrote.

Once a header is spliced in and an `#if 0` region is deleted, the two stop agreeing. That was
`docs/DEBT.md` items 1 and 2: a 3-line header on line 1 made an error on line 3 of the main file
print as `line 6`; an error inside the header printed the **main** file name with a number that
belongs to nobody; `__FILE__` inside a header expanded to the main file name; `#line` was
"accepted and ignored".

This note writes down the contract after the fix, and why the fix did **not** take the route the
debt note first imagined.

---

## 1. Contract

1. **A diagnostic's position is the one the user wrote.** The `file:line` printed by `arkcc -c`
   points at a line the user can open -- from the main file, from a header, from after an
   `#if 0`, or after a `#line` remapping.
2. **The echoed text is that line's text.** An error in a header echoes the header's line; an
   error in the main file echoes the main file's line. The caret is unaffected: it is counted in
   the bytes of that same line.
3. **`#line N ["file"]` works per C99 6.10.4.** The next source line is N; with a name, that name
   becomes `__FILE__` from then on and is used for diagnostics too.
4. **`__FILE__` is "the current file".** The command-line name in the main file, the header name
   inside a header, the `#line` name after a `#line`.
5. **Nothing but "where it is reported" changed.** `Token.line`, AST lines, `.loc` directives,
   object bytes, `-E` output and the `#1-D` echo are byte-identical to before.
6. **Off is yesterday.** `-DARKCC_FEATURE_LINE_MAP=0` restores the old numbering exactly
   (including a header error borrowing the main file's name) and the assembly and object do not
   change a byte.
7. **A map that cannot be built falls back as a whole.** On overflow, or when the memory pool is
   rewound under it, the map marks itself unusable and every consumer uses buffer-relative lines
   again -- **a half-correct position is worse than the honest old one**.

## 2. Implementation: a side map (srcmap)

`include/srcmap.h` / `src/srcmap.c`.

The preprocessor keeps its books **beside** the output buffer: whenever it stands at the start of
an output line it records `byte offset -> (file, source line)`. After the buffer is finished,
`srcmap_finish()` converts the offsets into 1-based line numbers in one pass. When a diagnostic is
printed, `DiagLoc.line` (a buffer line) is replaced by the (file, line) that `srcmap_resolve()`
returns; the echo still reads its text from `g.src` at the **buffer line** -- and `g.src` is the
preprocessed buffer that holds the header text verbatim, so a header line echoes correctly.

Recording rules (`srcmap_note`):

- record only at the **start** of an output line, so counting newlines once aligns buffer lines
  with map lines;
- do not record a run of consecutive lines of the same file (the previous entry covers them), so
  a normal TU needs one entry per `#include` plus one per `#if 0` run -- tens to hundreds;
- when the same offset is named again, **replace** rather than append (the earlier line produced
  no text at all, e.g. a directive line);
- on overflow the whole table becomes unusable and is cleared; it is never half-used.

The pool is rewound between translation units, so the map compares `mem_pool_generation()` and
invalidates itself when it changed. Names are copied into the pool by `srcmap_intern()`, at most
64 distinct names; beyond that nothing is recorded (an entry would hold a pointer that dies with
the caller's buffer).

## 3. Why not "lexer understands `#line` + `Token` carries a file name"

That was the route `docs/DEBT.md` first imagined. It was dropped after inspection, for reasons
that can be checked:

1. **Putting `#line` into the lexer's input shifts every physical line.** `Token.line` moves ->
   `.loc 1 N` moves -> the golden `.s` files (`tests/mvd/*.s`, `tests/mvb/*.s`) and many object
   byte baselines all change. That is not "re-baseline once": `.loc` is part of the debug info,
   and changing it is changing the product in disguise.
2. **Defining `Token.line` as a "logical line" touches 30 places.** The AST stores only `line`;
   the 30 `DiagLoc` construction sites in sema/irgen/memlint/mirpass/unusedresult/enumcheck all
   set `loc.file = 0` and would have to change, and the only gain is "the number now means
   something else" -- at the cost of the whole front end.
3. **The side map changes none of that.** `Token`, the AST, every call site, `.loc`, object
   bytes and `-E` output stay put; only the coordinates used when *printing* move. That satisfies
   this project's `OFF IS OFF` rule: the feature is one translation in the presentation layer,
   not a re-routing of the pipeline.

`#line` is therefore implemented for real **in the preprocessor** (where it belongs), instead of
teaching the lexer to recognise a marker: the lexer still skips a `#...` line at the start of a
line (so `-E` output can be compiled again), but it needs no notion of `#line` semantics.

## 4. Gate

`make test-srcmap` (`tests/run_srcmap_tests.py`, 14 checks):

| # | assertion |
|---|-----------|
| 1 | an error on line 3 after a 3-line header prints `line 3`, and `line 6` is gone |
| 2 | an error inside a header prints `"hbad.h", line 2` |
| 3 | the echoed text is the header's line |
| 4 | an error after `#if 0` prints its real line |
| 5 | a main-file error still echoes its own line |
| 6 | `#line 100` makes `__LINE__` 100 |
| 7 | `#line 100 "virt.c"` makes `__FILE__` `"virt.c"` |
| 8 | a diagnostic after `#line` prints `"virt.c", line 102` |
| 9 | `-DARKCC_FEATURE_LINE_MAP=0` restores `line 6` (OFF IS OFF, main side) |
| 10 | likewise the header error keeps the old main-file name (OFF IS OFF, header side) |
| 11-14 | for a unit with a header, a dead zone and functions, `.s` and `.o` are byte-identical across the switch; and that identical assembly really carries `.loc` |

The script builds its own `-DARKCC_FEATURE_LINE_MAP=0` binary with `build_arkcc()` and does not
use `tempfile` (scratch stays in `.tmp_scan/srcmap_gate`, never on C:).

## 5. Known limits

- `#line` operands are not macro-expanded (C99 allows `#line LINE_MACRO`). Only a decimal
  literal is accepted today, optionally followed by a file name; anything else is reported as an
  invalid operand instead of being silently accepted.
- The map covers the produced text only; the preprocessor's own diagnostics (`#error`, an
  unclosed `#if`, `#1-D`) already use `g_pp_file`/`g_pp_line` and neither go through the map nor
  should (the map is not `finish`ed yet at that point).
- A TU may have at most 64 distinct file names and 4096 entries (128 on the STM32_MIN profile).
  Exceeding either does not lose one position: the **whole** map falls back to the old numbering
  -- see contract rule 7.
