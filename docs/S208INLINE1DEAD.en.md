# S208: Single-call-site static inlining with direct argument stores and text-layer dead-load/dead-definition elimination (`-fopt-inline1`, `-fopt-deadload`)

**Status**: §2 criteria were frozen before implementation and are not redefined
by readings; §5/§6 are backfilled after implementation. This batch adds two
flags that are off by default and individually trimmable, aiming to bring the
95-TU corpus to **GCC ARM Thumb-2 `-O2` parity (12,524 B) or below** while
staying below armcc `-O2` (13,920 B).

## 1. Goal

User instruction: "keep optimizing arkcc, try to beat both gcc and armcc".

The S207 ON chain (79 `-fopt-*` flags: `run_chainfold_tests.py::BASE` 33 +
`run_trimfold_tests.py::BASE_ARGS` 45 + `-fopt-trimfold`) measures **5,167
instructions / 12,748 code bytes / 228,080 text characters** on the 95-TU
corpus (after the five S206 defect fixes); GCC ARM Thumb-2 `-O2` `.text*`
total on the same corpus is **12,524 B** (224 B gap) and the armcc `-O2`
baseline is 13,920 B (already 1,172 B above). This batch changes no existing
criterion or pin and adds two channels:

1. `-fopt-inline1`: inline a static function that has exactly one call site
   and store its arguments directly into the callee's parameter slots (IR
   layer, inside `opt_inline`);
2. `-fopt-deadload`: text-layer dead-load/dead-definition elimination (delete
   a whole instruction line whose written registers or flags are not live
   after it).

Both flags are off by default, are not added to the `-O2` preset or
`-fopt-all` (the 77-flag preset is unchanged), and do not change any existing
`-O` pin.

### 1.0 Motivation (pre-implementation measurements)

- **Baseline gap**: 12,748 − 12,524 = **224 B** (about 1.8% of the GCC total).
- **Channels ruled out** (all measured on S207 ON 95 TU, no rule added):
  - Redundant pool loads: same-register within a block 0; cross-block CFG
    data flow same-reg 0, other-reg 3 (needs register allocation, <6 B) —
    rejected;
  - Common peepholes: `B` to next line 0, `MOV rX, rX` 0, repeated `LDR` in a
    block 3, `MOV`+`MOV` 6 — already cleaned by the existing 79 flags;
  - Flag ablation: 13 flags disabled one at a time, all positive delta
    (coalesce +520, addr +568, branch +1522, cbranch +528, cbz +32,
    constcache +0, copyprop +12, deadpush +16, imm +532, live +666, peep +464,
    prop +8, slotreg +0) — no negative-return flag to drop;
  - Instruction histogram (ark 5,167 vs GCC 4,434): mov 690/208, ldr 1205/953,
    b 336/145, bne 153/46, sub 108/19, bls 59/13, cbz 69/24, push 85/51,
    bl 161/130 — the gap is in calls/inlining (bl, push/pop, mov, ldr), not
    in encoding width.
- **New channel A: single-call-site static inlining (`-fopt-inline1`)**.
  `opt_inline` only inlines by instruction-count threshold (12 by default);
  the corpus has a batch of static functions with exactly one call site and
  no address-taken reference that the threshold leaves out. After inlining,
  `ir_drop_unused_static` drops the now-unreferenced body, and the call site
  needs no `BL`, argument moves or prologue/epilogue. The prototype (threshold
  32, §3) measures 12,748 → **12,644 B (−104 B)**, instructions 5,167 → 5,116
  (−51), text 228,080 → 224,226.
- **New channel B: text-layer dead-load/dead-definition elimination
  (`-fopt-deadload`)**. A static scan over the S207 ON 95-TU text using exact
  liveness finds 43 dead pool loads (`LDR rX, .Llit_*`, 86 B) + 7 dead stack
  loads (`LDR rX, [sp, #off]`, 14 B) = **50 lines ≈ 100 B**, plus a batch of
  pure `MOV/MOVW/ADR/ALU` instructions whose destination register is dead
  after the instruction and whose flags are dead too. They survive the
  existing passes (mostly cross-block data-flow corners) and deleting them
  does not change semantics.

### 1.1 Shared analysis model

- **Function boundaries / syntax items / register read-write model / CFG and
  liveness / actual encoding width**: same model as S200/S201/S202 §1.1
  (`TlfItem`/`TlfFn`/`tlf_parse_fn`/`tlf_analyze`: `.cfi_startproc`/
  `.cfi_endproc` delimit functions, label map, read/write/flag/control-flow
  classes, successor table, exact register and flag liveness `li/lo/fli/flo`,
  `df_layout_text` encoding width `sz`). Functions containing `IT` are left
  untouched; unknown mnemonics or unparseable functions are skipped
  conservatively.
- **Deletion test** (one instruction `x` may be deleted only if all hold):
  1. `x` is plain (`kind == 0`, no control flow), writes no memory and does
     not write `sp`/`pc`/`lr`;
  2. `x`'s mnemonic is in one of the three §1.2 whitelists;
  3. `W(x)` is non-empty and `(W(x) & lo[i]) == 0` (every register written by
     `x` is dead in the live-out);
  4. if `x.wf` then `flo[i] == 0` (flags dead after `x`);
  5. the `x` line is not a label target (no `idx == i` in `fn->labs`);
  6. the enclosing function parsed, has no `IT`, and has no shared
     cross-function tail (the S202 `tf_fn_has_ext_branch` /
     `tf_lab_cross_referred` guards are reused).
- **Rewrite**: clear the hit line (same representation as S202's deleted
  instructions: an empty line; `df_layout_text`/the assembler re-layout).
  Labels, `.loc` lines, pool words and unhit lines stay byte-identical.
- **One pass, no iteration**: liveness is not recomputed after a deletion, to
  avoid amplifying the deletion surface; final code bytes are authoritative.

### 1.2 Rules (fixed order)

1. **`-fopt-inline1` (IR layer, inside `opt_inline`; after existing candidate
   marking and before expansion)**:
   - candidate: `f->is_static`, not `is_used`/`is_unused`/`is_weak`,
     `alias_target == 0`, no recursive self-call (IR_CALL in its own body),
     exactly one IR_CALL reference, zero IR_PUSH_FUNC references,
     `inst_count <= 32`, and not already in the existing `can_inline` set;
   - expansion: reuse the existing inline path; argument stores write directly
     into the callee parameter slots `L1 + poff[j]` (first scan the body's
     IR_GETARGs to build the arg→offset map; if not unique or missing, fall
     back to the existing temp-slot + GETARG copy path); `IR_GETARG` becomes
     `IR_NOP`; `IR_RETURN` → `IR_JMP(end_label)`; label offsets shift by
     `+caller->label_count`;
   - gate: `g_config.enable_opt_inline1`; the inline pipeline itself is still
     enabled by `-O2` / `--autoinline` (a lone `-fopt-inline1` does not
     implicitly enable the inline pipeline, and is harmless).
2. **`-fopt-deadload` (text layer, `ark_deadload_text`, called after
   `ark_trimfold_text`)**: for each function satisfying §1.1, one scan clearing
   hit lines per §1.1. First-version whitelist (conservative):
   - **Class A (pool load)**: `LDR rX, .L...` (`ops.n == 2`, source operand
     starts with `.L` and is not `[`, i.e. a `.Llit_*` pool word load);
   - **Class B (stack load)**: `LDR rX, [sp]` or `LDR rX, [sp, #off]`;
   - **Class C (pure register write)**: `MOV/MOVS/MOVW/MOVT/MVN/MVNS/ADR/ADD/
     ADDS/SUB/SUBS/AND/ANDS/ORR/ORRS/BIC/BICS/EOR/EORS/LSL/LSLS/LSR/LSRS/
     ASR/ASRS/MUL/MULS/RSB/RSBS/NEG/NEGS/UXTB/UXTH/SXTB/SXTH/CLZ/REV/REV16/
     REVSH/UBFX/SBFX` (destination is the single register in `W`, not
     `sp`/`pc`).
   - **Never deleted**: `LDR rX, [rB, #off]` (possibly volatile/MMIO, a read
     may have side effects), `STR/PUSH/POP/LDM/STM`, `BL/BX`, conditional
     instructions, instructions inside `IT`, instructions writing
     `sp`/`pc`/`lr`, label targets.

**Safety boundary**: function set unchanged; existing label set unchanged (no
new labels this batch); no label/pseudo-instruction/function/pool word
deleted; unhit lines byte-identical; `IT` functions skipped; unknown mnemonics
/ unparseable functions skipped; every deletion rests on exact liveness
(register or flag death) and the label-target check.

## 2. Frozen criteria (before implementation; readings do not redefine them)

Corpus and arms: 95 TU (`run_chainfold_tests.py::corpus_units()`); **OFF arm**
= the S207 ON full flag chain (`BASE` 33 + `BASE_ARGS` 45 + `-fopt-trimfold`,
79 flags), frozen pin **5,167 instructions / 12,748 code bytes / 228,080 text
characters**; **ON arm** = OFF arm + `-fopt-inline1` + `-fopt-deadload`. Main
metric: sum of the LE u32 `code_len` at offset 8..12 of the `-c` functional
object `ARKOBJ2`.

1. **Bar and positioning**: ON 95-TU total code bytes **≤ 12,524 B** (GCC ARM
   Thumb-2 `-O2` `.text*` total on the same corpus) and below armcc 13,920 B;
   **no unit grows**; ON instructions ≤ OFF (≤5,167); **function set
   unchanged**; **existing label set unchanged**. Pre-registered expectation:
   ON ≈ **12,51x–12,54x B** (inline1 prototype −104 B → 12,644; deadload
   static estimate −100~−130 B → about 12,514–12,544). If the reading misses
   12,524 B, record it honestly per precedent and **do not relax the bar**;
   ship both flags opt-in, off by default.
2. **OFF IS OFF**: without the two flags and with `-fno-opt-inline1
   -fno-opt-deadload`, the 95-unit `-c` code bytes and `-S` text are identical
   unit by unit and byte by byte, and equal to the OFF pin (5,167 / 12,748 /
   228,080).
3. **Shape**: ON vs OFF `-S` text changes are limited to the two §1.2
   rewrites: inline1 call-site expansion (call site gone, callee body copied,
   arguments stored directly into callee slots, unreferenced static body
   dropped); deadload clearing whitelist dead instruction lines. No existing
   label, directive or function deleted or renamed; unhit lines byte-identical.
4. **Semantics**: executable fixtures (Unicorn image run; both arms agree on
   return value, 512-byte SRAM snapshot and sp; ON code does not grow; all 95
   TU compile):
   - inline1 positive: single-call static function (0 args, 1 arg, many args,
     with return) inlined with identical result; negative: two call sites,
     address taken (IR_PUSH_FUNC), recursion, over threshold not inlined;
   - deadload positive: dead pool load, dead stack load, dead `MOV`/ALU write
     (flags dead) deleted with identical result; negative: register live
     afterwards, flags live afterwards, instruction is a label target, memory
     writes (`STR`/`LDR [rB]`) not deleted.
5. **Cropping**: with `-DARKCC_FEATURE_OPT_INLINE1=0`, `-fopt-inline1` is
   refused by name (`C3900U`) while `-fno-opt-inline1` is still accepted; same
   for `-DARKCC_FEATURE_OPT_DEADLOAD=0` and `-fopt-deadload`; a cropped build
   without the flags matches the full build's `-S`/`-c` byte for byte.
6. **Regression and gate**: no existing test pin is relaxed; add
   `tests/run_inline1_tests.py` and `tests/run_deadload_tests.py` (covering
   §2), `Makefile` gains `test-inline1` / `test-deadload` and adds them to
   the `test` list; existing `-O2`/`-O1`/`-O0` and `-fopt-all` pins unchanged
   (the two flags are not in the preset).
7. **Build**: host build adds 0 new warnings (warning total stays at the 103
   baseline).

## 3. Pre-implementation quantification

### 3.1 inline1 threshold sweep (prototype, 95-TU total code bytes)

| `ARK_INLINE1_MAX` (prototype env var) | 0/12 | 16 | 24 | **32** | 48 | 400 |
|---|---:|---:|---:|---:|---:|---:|
| Code bytes | 12,748 | 12,720 | 12,660 | **12,644** | 12,704 | 12,720 |

Thresholds 33–48 are harmful (`stm32f4xx_hal_cortex.c` inlines small accessors
such as `__NVIC_GetPendingIRQ`/`GetActive`/`GetPriority`; the inlined body
costs more prologue/frame/parameter-slot reloads than the standalone function,
+52 B) → the formal threshold is **32**. Per-unit change at threshold 32:

| Unit | OFF | ON | Change |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 812 | 800 | −12 |
| `stm32f4xx_hal_flash_ex.c` | 996 | 936 | −60 |
| `stm32f4xx_ll_utils.c` | 724 | 692 | −32 |
| other 92 units | — | — | 0 |
| **Total** | **12,748** | **12,644** | **−104** |

### 3.2 deadload static scan (S207 ON 95-TU text, no flag changed)

| Class | Hits | Estimated saving |
|---|---:|---:|
| A pool load `LDR rX, .Llit_*` | 43 lines | 86 B |
| B stack load `LDR rX, [sp, #off]` | 7 lines | 14 B |
| C pure register write (flags dead) | some | estimated 0~30 B |
| **Total** | ≥50 lines | **100~130 B** |

Per unit (A+B): `stm32f4xx_hal.c` 6, `cortex.c` 1, `dma_ex.c` 21+4, `exti.c` 1,
`flash.c` 1, `flash_ex.c` 0+1, `gpio.c` 0+1, `pwr.c` 2, `pwr_ex.c` 5, `rcc.c`
4+1, `ll_utils.c` 2. Class C is measured after implementing §1.1's exact
liveness and flag-death test; branch relaxation after deleting instructions
may save or give back 2 B; §5 readings are authoritative.

### 3.3 Combined expectation

12,748 − 104 (inline1) − 100~130 (deadload) = **12,514–12,544 B**; the
12,524 B bar lies inside that range; pre-registered expectation: **barely
meets it or misses by ≤20 B**, recorded honestly per §2.1.

## 4. Implementation plan

- **`src/opt.c`**: inside `opt_inline`, add the inline1 candidate marking and
  direct argument stores (threshold constant 32; remove the prototype env var
  and `<stdlib.h>` debug code); active only when
  `g_config.enable_opt_inline1`; when off, `opt_inline` keeps byte-identical
  behavior (OFF IS OFF).
- **`src/backend/arm/backend_arm.c`**: add an `#if ARKCC_FEATURE_OPT_DEADLOAD`
  block after the `#if ARKCC_FEATURE_OPT_TRIMFOLD` block and before the
  closing `#endif` of `ARKCC_FEATURE_OPT_SLIMARM`, reusing `TlfCtx`/`TlfFn`/
  `tlf_parse_fn`/`tlf_analyze`/`df_layout_text`/`tf_fn_has_ext_branch`/
  `tf_lab_cross_referred`; implement `ark_deadload_text(AsmBuffer *b)`; call
  it once at the end of the `codegen_arm` text chain after
  `ark_trimfold_text` (`g_config.enable_opt_deadload && buf.len > 0`);
  forward declaration like S202.
- **Config wiring (S201/S202 pattern)**: `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_INLINE1` and `ARKCC_FEATURE_OPT_DEADLOAD` (0 when
  `ARKCC_PROFILE_STM32_MIN` or `!ARKCC_FEATURE_SSA_EMIT` or
  `!ARKCC_FEATURE_OPT_DEEPFOLD` or `!ARKCC_FEATURE_OPT_SLIMARM` or
  `!ARKCC_FEATURE_OPT_TAILFOLD` or `!ARKCC_FEATURE_OPT_LASTFOLD` or
  `!ARKCC_FEATURE_OPT_TRIMFOLD`, else 1); `include/config.h` adds
  `enable_opt_inline1` and `enable_opt_deadload` (default 0); `src/config.c`
  defaults off, parses `-fopt-inline1`/`-fno-opt-inline1`/`inline1` and
  `-fopt-deadload`/`-fno-opt-deadload`/`deadload`, logs them; `src/main.c`
  refuses by name with `C3900U` when cropped while `-fno-opt-*` is still
  accepted; `Makefile` adds `test-inline1` and `test-deadload` to `test`.
- **Tests**: `tests/run_inline1_tests.py`, `tests/run_deadload_tests.py`
  (modeled on `run_trimfold_tests.py`: OFF IS OFF, ON total pin, honest bar
  assertion, per-unit pin and no growth, function/label sets unchanged, line
  shape classification, positive/negative executable fixtures, cropped
  `C3900U` and no-flag identity).
- Assembler side: no changes this batch.

## 5. Measured results (backfilled after implementation; §2 criteria unchanged)

To be backfilled.

## 6. Gate and regression (backfilled after implementation)

To be backfilled.

## 7. Wrap-up (backfilled after implementation)

To be backfilled.
