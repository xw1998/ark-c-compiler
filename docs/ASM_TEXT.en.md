# Emitted assembly text contract (`.s`)

The output of `arkcc -S` is **a text artefact read by people and other tools**. The compiler's own
object path (`-c`, ARKOBJ2) never reads that text, so a text-layer defect is invisible to every
existing gate. This document records the two promises measured and fixed in S129, and the honest
boundaries that remain.

## 1. Why this needs its own gate

On the internal path, symbol information lives in the object symbol table and instructions live in
binary encodings. The text path is a separate leg:

- users hand `.s` to `arm-none-eabi-as`, Keil `armasm`, or paste it into an issue;
- people read `.s` to decide whether a function is exported or file-private;
- a slice/trimmed build may emit only `.s` and hand it to an external toolchain, with the compiler
  out of the loop.

So "what the `.s` says" is itself a contract and needs its own assertions; "the internal path
works" does not imply it.

## 2. Promise one: symbol visibility is a direct function of the source

| Source form | Expected `.s` | Before the fix |
| --- | --- | --- |
| `int f(void)` | `.global f` + `.type f, %function` | same |
| `static int f(void)` | `.local f` + `.type f, %function`, **no `.global`** | every function got `.global` |
| `__attribute__((weak)) int f(void)` | `.global f` + `.weak f` | same |
| `__attribute__((used)) static int f(void)` | still no `.global`, rewritten as `.local f`, keep the `@ __attribute__((used))` comment | had `.global` |

Before the fix the ARM backend was the only one of three that did this: `riscv32`
(`backend_riscv32.c:938`) and `x86_64` (`backend_x86_64.c:592`) already gate `.globl` on
`!is_static`. The consequence is not a style issue: every HAL translation unit includes
`core_cm4.h`, which has `static inline` `NVIC_*` and `SysTick_Config`. Once such an inline body is
not inlined it becomes a real function, was exported unconditionally, and two units linked together
hit `multiple definition` -- an error the source never implies.

Measured (two units each with `static int helper(int)`):

```
before: b.o: in function `helper': multiple definition of `helper'; a.o:... first defined here
S129:   the text stops exporting statics; `.s` assembles with a real as
S130:   the object symbol table keeps both private bodies apart ->
        nm ab.o -> t helper$$<hash>, t helper$$<hash>, fa/fb = T, wfun = W

S130 closes the last mile below the text layer: the assembler records `.local` in
`AsmLabel.is_local`, and the object writer gives every unit-private symbol a
`$$<low 8 hex of FNV-1a(input path)>` suffix. **The object format does not change** (still
`name_len(4)+name+offset(4)+type(1)+is_weak(1)`); the *name* is what changes, because
`ld_add_sym()` keys on names -- a local flag bit alone would still resolve b.o's `helper` to
a.o's body.
```

Cross-unit duplication of **weak** symbols is legal and must not be swept up: in the old corpus
`HAL_MspInit` and `HAL_RCC_DeInit` are each defined by 2 units, exactly what `__weak` is for, and
they must keep `.global` + `.weak`.

## 3. Promise two: the text is accepted by a real assembler

The header used to be:

```asm
; Ark C Compiler - generated Thumb-2 assembly
.thumb
.text
```

Neither line is legal:

1. GNU as reads `;` as a **statement separator** (the ARM line comment is `@`), so the first line
   became an empty statement followed by garbage and as reported `bad instruction`.
2. No `.syntax unified`. The function bodies already use `IT` blocks and condition suffixes such as
   `MOVGT`/`MOVLE`, and unified syntax is what makes them valid; without the directive as reports
   `Thumb does not support conditional execution`.

After the fix:

```asm
@ arkcc
.syntax unified
.thumb
.text
```

`@ arkcc` is the `-O2` (`-fopt-tidy`) banner since S231: the tidy text pass shrinks the old
long banner `@ Ark C Compiler - generated Thumb-2 assembly` to this line and, when the text
carries no `.loc` line, drops the `.file 1 "<unit>"` directive; a build without tidy keeps
the long banner and always keeps `.file`. `@` is accepted as a comment starter by both GNU as
and armasm -- the only character the two toolchains agree on -- so the header needs no
per-target fork. Since S232 the tidy text pass also drops unreferenced `.L*` local label
lines (whose name occurs only once in the whole text at word boundaries) and blank lines
(0-byte lines); non-`.L` labels, referenced labels and lines containing spaces/tabs are
untouched, and instructions and object bytes do not change.

## 4. Boundaries (stated honestly, not fixed here)

**4.1 The `.arkdata*` directives from `--reloc-data`**

**87** of the 95 corpus units assemble directly with `arm-none-eabi-as`. The remaining **8**
(`a4/a5/a19/a25/a26/a54/...`, i.e. the `--reloc-data` units) still do not: they use internal
pseudo-ops `.arkdata` / `.arkdatasym` to say "put a relocatable data symbol here", which is arkcc's
own object-format dialect and unknown to GNU as. That is a format choice, not a defect; accepting
them externally would mean rewriting the two directives as standard `.section` + `.long sym`
sequences, which is a separate piece of work.

**4.2 One `__arkcc_init_globals` strong symbol per TU**

When the unit has any `.data`/`.bss` global, the backend unconditionally emits

```
.global __arkcc_init_globals
```

This is **not** a defect: the shared name is by design, and the linker chains every copy in object
order and runs them all (`src/compiler.c:2859` ff., "chain every object's
`__arkcc_init_globals`"). In a full-image link (`--reloc-data`, the only supported multi-object
image mode), `ld_add_sym` keeps the first definition and the chain `BL`s every other body in turn;
`PUSH {lr}` saves the return address and the final `POP {pc}` hands control back to
`Reset_Handler`, so all four units' globals are initialised.

`ld_add_sym` only counts duplicate strong symbols whose name starts with `__` instead of warning
per instance (to keep the private run-time helpers from spamming every link), so this chain is
silent outside `-v`.

The remaining gap is `-r -link` **partial** linking (merging objects into one object without
building an image): that pass does not run the chain above, so same-named bodies collapse to the
first. This is the same root cause as the `static` problem in S129.5 -- the object symbol table
has no "file-private" bit, because `obj_put_sym()` (`src/compiler.c:861`) cannot write "local".
The fix is pre-registered in S130; until then, multi-unit `.data`/`.bss` initialisation across
`-r -link` should be read as "no image, no init", not as "the link succeeded, therefore correct".

## 5. The gate

`tests/run_linkage_tests.py` (`make test-linkage`), 13 checks, each with a counter-proof:

| # | Assertion |
| --- | --- |
| 1 | a `static` function does not appear in `.global` |
| 2 | an ordinary function still has `.global` |
| 3 | `__weak` has both `.global` and `.weak` |
| 4 | the header's first line starts with `@` |
| 5 | the header declares `.syntax unified` |
| 6-7 | both fixtures' `.s` assemble with `arm-none-eabi-as` |
| 8 | deleting `.syntax unified` must fail (`rc=1`), proving the directive is not decoration |
| 9 | two units with same-named `static`s merge with `ld -r` |
| 10 | `nm` on the merged object shows 2 x `t helper` (lowercase t = local) |
| 11 | `fa`/`fb` stay `T`, `wfun` stays `W` |
| 12-13 | **counter-proof**: put `.global helper` back and the same link must report `multiple definition` |

Checks 8 and 12-13 are what prove the gate can fail; without them the first two would still pass
with the fixes completely inert.

Assembler lookup order: `$ARKCC_ARM_AS` -> `D:/tools/mdk_agent_toolchains/*/bin` ->
`~/armgnu-extract/*/bin` -> `which arm-none-eabi-as`, and a candidate is trusted **only if it
produces an object file larger than 64 bytes**. On this machine everything under `armgnu-extract`
is a 0-byte stub (`as --version` prints nothing, `rc=0`, no file written); judging by exit code
alone would yield a false green.

## 6. Trim cost

Both fixes are pure corrections: no switch, no run-time cost, no code-size increase (the header
gains one `.syntax unified` line; each `static` function loses one `.global` line). Every trimmed
build inherits them; no `ARKCC_FEATURE_*` gate is needed.

## 7. Effect on existing pins (every one re-measured)

Text byte pins (the `len(text.encode('utf-8'))` kind in `tests/run_*.py`) shift by **+335 B** over
the 95 corpus units: each unit gains one `.syntax unified` line (18 B x 95 = 1,710) minus the
`.global <name>` lines that are no longer emitted (one per surviving `static` function), net +335.
Instruction counts are **unchanged** -- these two edits touch visibility and comments only.

| Pin | Old | New |
| --- | ---: | ---: |
| unoptimised corpus in `run_chainfold` / `addrfold` / `brclean` / `deadblk` / `pushpop` / `remat` / `movtpair` / `regbirth` | 367,376 | 367,711 |
| `run_chainfold` ON | 353,318 | 353,653 |
| `run_addrfold` `S17+S19-a` / son | 353,031 / 352,281 | 353,366 / 352,616 |
| `run_brclean` / `run_deadblk` ON | 361,204 / 359,826 | 361,539 / 360,161 |
| `run_pushpop` ON | 367,089 | 367,424 |
| `run_remat` ON / son | 365,020 / 350,651 | 365,355 / 350,986 |
| `run_movtpair` `-fno-opt-birthdest` | 369,671 | 370,006 |
| `run_regbirth` OFF | 369,994 | 370,329 |
| the 350,651 family (`alloc` / `bot2` / `isel2` / `rmir` / `rmemit` / `ssaemit` / `vemit` / `vregemit`) | 350,651 | 350,986 |
| `run_bot2` ON | 301,041 | 301,376 |
| `run_isel2` ON | 348,696 | 349,031 |
| `run_logbranch` ON | 287,567 | 287,902 |
| `run_bittest` OFF / ON | 293,346 / 292,502 | 293,681 / 292,837 |
| `run_fullopt` four arms | 293,346 / 288,459 / 292,288 / 287,353 | 293,681 / 288,794 / 292,623 / 287,688 |
| `run_ssaemit` / `run_vemit` / `run_rmemit` ON | 329,290 / 363,389 / 349,912 | 329,625 / 363,724 / 350,247 |
| `run_chainfold` `stm32f4xx_hal_dma_ex.c` | 1,671/70,245 -> 1,315/56,187 | 1,671/70,228 -> 1,315/56,170 |

`run_orphanframe_tests.py` pins the first 16 hex digits of a SHA-256 over the text, so both arms
move: `off 0bca65e5758fc4ba -> 77842cf6d60776c5`, `on 0d3e43b139ceaeb9 -> eaa128c50a5ed5d2`. Its
`WANT_ON_BYTES = 30484` is `4 x 7621` (the 4-bytes-per-instruction image measure) and stays as is.

No criterion was relaxed by this refresh: "zero units grow", "OFF IS OFF" (now comparing the same
build with the switches on and off, still byte-identical) and "each unit's instruction delta is the
old pinned value" all still pass; only the number that counts the header directive moved.
