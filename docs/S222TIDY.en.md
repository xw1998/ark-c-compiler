# S222: Local peephole cleanup, fourth batch (`tidy` R17 / R18 / R19 / R20)

English | [中文](S222TIDY.md)

**Status**: This is a **size optimization batch** (2026-12-29, HEAD `936861f`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows the full-gate 145/145 PASS of S221 (ON
4,876 insns / 12,060 code bytes / 199,649 text bytes) and the user request:
"S221 is done; start the next batch and keep narrowing the size gap to GCC".
The frozen criteria in §3 are written before any source change and
committed/pushed on their own first; §5 / §6 / §7 are filled in after
implementation and local verification. No full `make test` (needs separate
approval), and no files are deleted.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md`, with the
   same `-I` set and the macros `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: current worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin (after S221): ON arm **4,876 insns / 12,060
   code bytes / 199,649 text bytes**; OFF arm (`-O2` + 82 explicit flags +
   `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**.
3. **Byte convention**: LE u32 `code_len` at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal pool words, excludes data
   sections); text is the byte size of `-S` output.
4. **Reference baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc
   12,060 B is 160 B below GCC (0.9869x).
5. **Encoding premise**: every "saved bytes" figure uses the real 16/32-bit
   encoding width in the current `-c` object (`-S` text reassembly uses
   conservative wide encodings for branches and literal `LDR`, which differs
   from direct `-c` output).
6. **Scope**: all conclusions hold only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "S221 is done; start the next batch and keep narrowing the size gap to GCC"

**Hard goal**: 95 TU `-O2` code bytes strictly below S221's 12,060 B and
≤ **12,048 B** (at least 12 B saved); per §2 the expected value is
**12,048 B** (172 B below GCC 13.2.1). Instruction count expected to go from
4,876 to **4,873** (-3); text bytes to be filled in from measurement.

---

## 2. Read-only survey (facts confirmed before writing criteria, from current `-O2` text and `-c` object bytes)

### 2.1 Current state and candidate sources

- Current ON arm over 95 TUs: 4,876 insns / 12,060 code bytes / 199,649 text bytes.
- After S221 the common single-instruction narrowing and multi-instruction
  folding shapes are largely exhausted; this batch targets four independent
  remaining shapes: (a) a 3-operand logical immediate into a temporary
  register followed by `MOV` to the target register; (b) `AND` with a
  single-bit mask + `CMP` against the same value + conditional branch;
  (c) `MOVW` of a small constant that already exists in the literal pool;
  (d) a conditional branch immediately followed by an unconditional branch
  to the same label.
- Every candidate was re-assembled from modified `-S` text into a `-c`
  object in a temporary directory outside the repository, and its `code_len`
  change was measured before it was written into this table; candidates that
  are not strictly semantics-preserving or save no bytes are listed in §2.3.
- Liveness still uses S221's conservative helpers `tdy_live_after2` /
  `tdy_flive_after` (external shared-tail chase) and `tdy_lab_unref` (label
  reference check); new rules do not fall back to the old helpers.

### 2.2 Selected rules (merged into the existing `ark_tidy_text` `TlfCtx` rule set, no new flag)

1. **R17 3-operand logical op + `MOV` fold**:
   `AND/ORR/EOR/BIC rT, rS, X` followed by `MOV rX, rT` (`rX != rT`) ->
   rewrite the first op's destination to `rX` (`OP rX, rS, X`) and delete
   the `MOV`.
   - Conditions: the two lines are adjacent non-deleted items and both
     unedited; `a->kind == 0, b->kind == 0`; `a->ops.n == 3` and
     `a->mn in {AND, ORR, EOR, BIC}` (non-S); `b->mn == "MOV"`,
     `b->ops.n == 2`, `b->ops.v[1] == a->ops.v[0]`; `rT`, `rX` are low
     registers and `rT != rX`; `rT` is dead after the second line
     (`tdy_live_after2(c, fn, i + 1, rT) == 0`); the second line has no
     referenced label (`tdy_lab_unref`); both lines pass `tf_line_ok`.
     When `rS == rT` the new instruction still reads rT before writing rX,
     so semantics are unchanged; `AND/ORR/EOR/BIC` and `MOV` do not write
     flags, so flags are unchanged; X is kept as-is (register or immediate).
   - Saving: one 16-bit `MOV` deleted, **-2 B** per site (0 when absorbed
     by alignment).
   - The only hit in the corpus is `stm32f4xx_hal_flash_ex.c`
     `AND r3, r3, #32` + `MOV r0, r3` (separated by an empty line, but
     adjacent function items) -> `AND r0, r3, #32`; predicted `-c` object
     code change **0 B** (one fewer instruction, shorter text, 2 B absorbed
     by alignment).
2. **R18 `AND` single-bit mask + `CMP` same value + inverted branch**:
   `AND rD, rS, #imm` + `CMP rD, #imm` + `BEQ/BNE L` (`imm` a single bit,
   `1 <= imm <= 1<<30`) -> `ANDS rD, rS, #imm` + `BNE/BEQ L` (condition
   swapped), deleting the `CMP`.
   - Conditions: the three lines are adjacent non-deleted items and all
     unedited; `a->kind == 0, b->kind == 0, c->kind == 2`; `a->mn == "AND"`,
     `a->ops.n == 3`, `rD`, `rS` low registers, `imm` single-bit and
     encodable as a 12-bit modified immediate (`thumb_imm12_a`);
     `b->mn == "CMP"`, `b->ops.n == 2`, `b->ops.v[0] == a->ops.v[0]`,
     `b->ops.v[1]` the same immediate as `a->ops.v[2]`;
     `c->mn in {BEQ, BNE}` with a target; the deleted line `b` has no
     referenced label; the branch line `c` passes `tf_line_ok`; flags are
     dead after the branch (`tdy_flive_after(c, fn, i + 2) == 0`); the
     rewritten `ANDS` still leaves its result in `rD` (value semantics
     fully preserved, later reads of `rD` unaffected, so `rD` need not be
     dead and the LSLS form is not used).
     `ANDS` sets Z = (rS & mask == 0); the original `CMP rD, #mask` sets
     Z = (rD == mask) = (rS & mask == mask); for a single-bit mask those
     two Z values are exact opposites (non-zero means equal to mask), so
     swapping BEQ/BNE is strictly equivalent.
   - Saving: one 16-bit `CMP` deleted, **-2..-4 B** per site (depending on
     the original encoding width).
   - The only hit in the corpus is `stm32f4xx_hal_rcc_ex.c`
     `AND r2, r3, #8388608` + `CMP r2, #8388608` +
     `BEQ .L_HAL_RCCEx_GetPeriphCLKFreq_4` -> `ANDS r2, r3, #8388608` +
     `BNE .L_HAL_RCCEx_GetPeriphCLKFreq_4`; predicted `-c` object **-4 B**
     (a 4-byte `CMP.W` removed), one fewer instruction. The following
     `CBZ r2` still reads r2 and sees the same value.
3. **R19 `MOVW` small constant -> 16-bit `LDR` from an existing forward
   literal pool word**:
   `MOVW rD, #imm` -> `LDR rD, .Llit_*`, where `.Llit_*` is a literal pool
   label already defined in the same TU whose `.word` value equals `imm`.
   - Conditions (TU-level scan over unedited `c->cur` lines): the line is a
     `MOVW` with `ops.n == 2` and low `rD` (0..7); it is not a MOVW/MOVT
     half pair (`tdy_line_movt_pair`); the previous non-empty line is not
     `.arkdata*` (to avoid touching link-time relocation data); a `.Llit`
     label exists whose `.word` line immediately follows (possibly several
     same-address labels; take the last one adjacent to the `.word`), whose
     value parses as an integer/hex equal to `imm`, and whose `.word` line
     comes **after** the MOVW (forward pool); using `tlf_cur_pos` on the
     current layout (including all prior rule edits), compute
     `base = (pos[MOVW] + 4) & ~3` and `delta = pos[.word] - base`; require
     `delta >= 0 && delta <= 1020 && (delta & 3) == 0`; after each rewrite
     call `tlf_cur_pos` again (a prior 4 B -> 2 B shrank later addresses);
     rewrite the line to `    LDR rD, <label>` and mark `edited`. `LDR` and
     `MOVW` both leave flags unchanged and load the same value (`MOVW`
     zero-extends 16 bits; for `imm <= 65535` the pool word is identical).
   - Saving: each `MOVW` (4 B) -> 16-bit `LDR` (2 B), **-2 B**.
   - The only hits in the corpus are `stm32f4xx_hal_dma_ex.c` lines 17 and
     88 `MOVW r0, #256` -> `LDR r0, .Llit_lp_16` (pool word at lines
     929/930 `.word 0x00000100`, already used by four earlier `LDR`s);
     predicted `-c` object **-4 B** (2 B each, 2 sites), instruction count
     unchanged.
   - Excluded: `stm32f4xx_hal_flash_ex.c` line 495 `MOVW r0, #50000`
     (pool is before it, backward); `stm32f4xx_hal_dma_ex.c` line 68
     `MOVW r11, #1024` (high register, 16-bit `LDR` not encodable).
4. **R20 same-target branch merge**: adjacent `Bcc L` (or `CBZ/CBNZ rX, L`)
   + `B L` -> delete the conditional branch line, keep `B L`.
   - Conditions: the two lines are adjacent non-deleted items and both
     unedited; `a->kind in {2, 3}` with target `a->tgt`; `b->kind == 1`,
     `b->mn == "B"`, `b->tgt` equal to `a->tgt`; both pass `tf_line_ok`;
     the deleted line `a` has no referenced label (`tdy_lab_unref`).
     Whether the condition holds or not, control reaches the same
     unconditional `B L`, so deleting the conditional branch preserves
     control flow and target; line `b` is untouched.
   - Saving: one conditional branch (2 B or 4 B) deleted, **-2..-4 B**.
   - The only hit in the corpus is `stm32f4xx_hal_dma.c` lines 1122-1123
     `BEQ .L_DMA_CheckFifoParam_1` + `B .L_DMA_CheckFifoParam_1`
     (`BEQ` is a narrow 2 B encoding, but after deletion `B` takes over and
     alignment changes the total); predicted `-c` object **-4 B** (measured
     `1,868 -> 1,864`), one fewer instruction.

**Total expected**: code **-12 B** (12,060 -> **12,048**); instructions
**-3** (4,876 -> **4,873**); 4 TUs change, per-TU expectation:

| TU | Rule | Insns | Code |
| --- | --- | ---: | ---: |
| `stm32f4xx_hal_flash_ex.c` | R17 x1 | -1 | 0 |
| `stm32f4xx_hal_rcc_ex.c` | R18 x1 | -1 | -4 |
| `stm32f4xx_hal_dma_ex.c` | R19 x2 | 0 | -4 |
| `stm32f4xx_hal_dma.c` | R20 x1 | -1 | -4 |
| Total | — | **-3** | **-12** |

### 2.3 Evaluated but not selected (recorded as later candidates or rejected)

- **UBFX #1 + conditional branch -> LSLS + BPL/BMI: rejected**. The zero /
  non-zero result of `LSLS rD, rS, #(31-lsb)` depends on whether the low
  (lsb+1) bits of rS are all zero, not on bit `lsb` alone. In
  `system_stm32f4xx.s`, `UBFX r4, r4, #22, #1` reads the full 32-bit value;
  after replacement the `CBZ` behavior changes (bit22 = 0 while any low 23
  bits are 1: old `CBZ` taken, new not taken), so it is not equivalent and
  is rejected; the `UBFX #1` in `gpio.s` feeds an `LSL` as a value and is
  also unusable. Rewriting to `ANDS rD, rS, #(1<<k)` is still 4 B and saves
  nothing.
- **Using `LSLS` + BPL/BMI instead of R18's `ANDS` + inverted branch:
  rejected**. Same zero-value problem: the R18 hit is followed by `CBZ r2`
  reading rD, and after `LSLS r2, r3, #8` the zero/non-zero of r2 no longer
  equals bit23; only `ANDS r2, r3, #8388608` (keeping the r2 value) plus
  branch inversion is strictly equivalent. Also multi-bit masks do not make
  `CMP == mask` equivalent to `ANDS` Z (`#100663296`, `#3`, `#768`), so R18
  accepts single-bit masks only.
- **`CMN rX, #1`**: the assembler encodes it as a 4-byte `cmn.w`, no byte
  saving; not done.
- **Relaxing the MOVT pairing check**: would break `.arkdata` link-time
  MOVW/MOVT relocations (type6/15, validated by `arm_patch_movw_movt`); not
  done.
- **Conditional MOV/MOVS, `BLS/BHI` extension, non-single-bit `ANDS`**:
  zero net corpus saving or not equivalent (multi-bit masks above); not
  done.
- **IT conditionalization**: the current assembler does not support
  conditional suffix narrowing (`LDREQ`/`SUBHI`, etc.); IT-izing does not
  save and may grow, not done.

---

## 3. Frozen criteria (fixed before implementation; not changed after reading results)

1. **Flag and integration**: **no new flag, no new switch**; R17/R18/R19/R20
   are merged into the existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`) and still run inside `ark_tidy_text`.
   - In-function rule order: `r15 -> r14 -> r11 -> r12 -> r16 -> r17 -> r18
     -> r7 -> r8 -> r9 -> r10 -> r1 -> r2 -> r5 -> r6a -> r6b -> r3 -> r20`
     (new R17/R18 before the old rules, R20 after r3; IT-containing
     functions still run only R2/R6b).
   - TU-level rule order: `tdy_rule_r5_stub -> tdy_rule_r4 -> tdy_rule_r19`,
     then join output and run the existing `ark_brnext_sweep_text`; after each
     R19 rewrite, recompute layout on the current text with `tlf_cur_pos`
     and free the temporary arrays properly.
   - `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical to the
     S221 OFF arm (4,923 / 12,192 / 200,519).
   - Only change `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts, `docs/S222TIDY*.md` and the root `arkcc.exe` build
     artifact; do not change config/main/presets/`Makefile` flag table.
2. **Hard readings (expected; measured values governed by this table; see
   §3.6 for deviations)**:
   - 95 TU `-O2` ON arm: expected **4,873 insns / 12,048 code bytes / text
     filled in from measurement**; hard goal **code <= 12,048 B and strictly
     below 12,060 B**.
   - Only the 4 TUs listed in §2.2 change (per-TU change matching the table,
     ±2 B/unit encoding-width deviation allowed and recorded in §6); the
     other 91 TUs' `-c` objects and `-S` text are byte-identical.
   - Each transformation only changes lines of the shapes listed in §2.2; no
     out-of-rule instruction rewrite, register renumbering or new constant.
3. **Semantics**: only R17/R18/R19/R20 from §2.2; each performs conservative
   legality checks (liveness, external shared-tail chase, label references,
   width/range, MOVT pairing and `.arkdata` protection); skip when not
   satisfied. Do not change addresses, hardcode function names/offsets,
   disable other passes, tweak fixture expected values to fit; do not fix
   existing semantic defects.
4. **Tests and pins**: refresh `ON_PIN`, `CHANGED` (including ON text
   sha256), `SHAPE`, `GOAL` and the header comment in
   `tests/run_tidy_tests.py` from measurements; OFF pin must stay unchanged;
   assertion logic unchanged. Add negative fixtures for R17/R18/R19/R20
   boundary shapes (e.g. R17 non-3-operand logical / source not equal to
   temporary / temporary still live afterwards; R18 multi-bit mask / `CMP`
   value differs / flags live after branch / `CMP` line has a referenced
   label; R19 pool before / high register / `.arkdata` pool word / beyond
   1020 range or not word-aligned / MOVT pair; R20 branches with different
   targets / conditional branch line has a referenced label), both arms
   produce identical text and return value (executed when unicorn is
   available).
5. **Local regression (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`; if any other script fails due to the same
   transformation, only refresh its pins from measurement; do not change
   assertion logic.
6. **Deviation rules**: if measurements differ from §3.2, differences may
   only come from encoding width widening or a candidate skipped by
   conservative checks; must satisfy: total code <= 12,048 B, only the 4 TUs
   in §3.2 change, report the deviation and attribution honestly in §6; do
   not go back and change §3.2 expectations.
7. **Build and worktree**: host build with 0 new warnings (baseline 104
   warnings); existing uncommitted WIP files stay untouched (not committed,
   not reverted, not deleted); do not delete any files; do not create a new
   branch; `git add` file by file, never `git add -A`; docs contain no local
   paths.

---

## 4. Implementation plan

1. Add `tdy_rule_r17`, `tdy_rule_r18`, `tdy_rule_r20` (in-function rules
   taking `TlfCtx*`, `TlfFn*`, `del`) and `tdy_rule_r19` (TU-level rule) in
   the `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c`, reusing
   `tdy_live_after2`, `tdy_flive_after`, `tdy_lab_unref`, `tf_line_ok`,
   `tf_fmt`, `tdy_line_movt_pair`, `tlf_cur_pos`.
2. Hook them into `ark_tidy_text` in the §3.1 order: R17/R18 after
   `tdy_rule_r16`; R20 after `tdy_rule_r3`; R19 after `tdy_rule_r4` and
   before joining output. Only parsed non-IT functions (R19 TU-level only
   touches unedited lines).
3. Host build -> re-measure ON/OFF over 95 TUs -> refresh pin/shape/negative
   fixtures in `tests/run_tidy_tests.py` -> local regression -> fill in
   §5/§6/§7 -> commit file by file, push -> report size comparison
   (GCC 13.2.1 / armcc 5.06u7).

---

## 5. Implementation record and measured readings

### 5.1 Implementation locations

- New rules are all inside the `#if ARKCC_FEATURE_OPT_TIDY` section of
  `src/backend/arm/backend_arm.c`:
  - `tdy_rule_r17` (in-function, 3-operand logical op + `MOV` fold);
  - `tdy_rule_r18` (in-function, `AND` single-bit mask + `CMP` + branch
    inversion);
  - `tdy_rule_r20` (in-function, same-target conditional branch + `B` merge);
  - `tdy_rule_r19` (TU-level, `MOVW` small constant -> 16-bit `LDR` from a
    forward literal pool word).
- Hookup order in `ark_tidy_text` matches the frozen §3.1: in-function
  `r15 -> r14 -> r11 -> r12 -> r16 -> r17 -> r18 -> r7 -> r8 -> r9 -> r10
  -> r1 -> r2 -> r5 -> r6a -> r6b -> r3 -> r20`; TU-level
  `r5_stub -> r4 -> r19`, then join output and run
  `ark_brnext_sweep_text`; IT-containing functions still run only R2/R6b.
- Reuses the existing `tdy_live_after2`, `tdy_flive_after`, `tdy_lab_unref`,
  `tf_line_ok`, `tf_fmt`, `tdy_line_movt_pair`, `tlf_cur_pos`; no new flag
  or switch, still controlled by `-fopt-tidy` / `ARKCC_FEATURE_OPT_TIDY`;
  under `-fno-opt-tidy` the OFF arm is byte-identical to S221.

### 5.2 Host build

- Direct host build with 32-bit mingw gcc, exit 0; 103 warnings in total,
  all from pre-existing code, zero warnings in the new code. Same warning
  count as the pre-change build under the same toolchain (the 104 quoted in
  §3.7 was an earlier baseline from another toolchain; see §6).

### 5.3 95 TU `-O2` measured readings

| Arm | Insns | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| S221 ON | 4,876 | 12,060 | 199,649 |
| S222 ON | **4,873** | **12,048** | **199,597** |
| Delta (S222 - S221) | -3 | -12 B | -52 B |
| S222 OFF (`-fno-opt-tidy`) | 4,923 | 12,192 | 200,519 |

- The OFF arm is byte-identical to S221 OFF (4,923 / 12,192 / 200,519), so
  off-is-off holds.
- Against the reference baselines: 172 B below GCC 13.2.1 `-O2` 12,220 B
  (0.9859x); 1,872 B below armcc 5.06u7 13,920 B (0.8655x).
- Against the S222 OFF arm: -50 insns, -144 B code, -922 B text.
- Goal met: 12,048 B is at the frozen 12,048 B cap and strictly below S221's
  12,060 B.

### 5.4 Per-TU changes (relative to S221 ON; the other 91 TUs' `-c` objects and `-S` text are byte-identical)

| TU | Rule | ON insns | ON code | ON text | Delta insns | Delta code | Delta text |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `stm32f4xx_hal_dma.c` | R20 x1 | 836 | 1,864 | 27,792 | -1 | -4 B | -31 |
| `stm32f4xx_hal_dma_ex.c` | R19 x2 | 473 | 1,104 | 25,418 | 0 | -4 B | +12 |
| `stm32f4xx_hal_flash_ex.c` | R17 x1 | 357 | 884 | 12,715 | -1 | 0 | -14 |
| `stm32f4xx_hal_rcc_ex.c` | R18 x1 | 345 | 928 | 12,609 | -1 | -4 B | -19 |

(Deltas are relative to S221 ON; old ON readings: dma 837/1,868/27,823;
dma_ex 473/1,108/25,406; flash_ex 358/884/12,729; rcc_ex 346/932/12,628.)

Full ON-object sha256 for the 4 changed units:

- `stm32f4xx_hal_dma.c`:
  `6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee`
- `stm32f4xx_hal_dma_ex.c`:
  `b1f54ba39615098d650115e40627686788febbd9b642153a19859d02a121e638`
- `stm32f4xx_hal_flash_ex.c`:
  `a99effa69e9bd86058fded6597b296c5b7626832f8be1fd4656737b1d59660f3`
- `stm32f4xx_hal_rcc_ex.c`:
  `9972deb32aed5d76881c4abc5f5d0312af74286f3597b9a6d6c9117aa27106d6`

### 5.5 `tests/run_tidy_tests.py` refresh and negative fixtures

- Refreshed `ON_PIN = (4873, 12048, 199597)` and `GOAL = 12048` from
  measurement; OFF_PIN unchanged; the header comment updated to the S222
  readings and R17-R20 description.
- `CHANGED` refreshed for the 4 measured units (dma, dma_ex, flash_ex,
  rcc_ex); rcc_ex newly enters the code-change set. The full change table
  has 14 text-changing units / 13 code-changing units; the text line-count
  assertion was synced to 144.
- `SHAPE` adds R17-R20 pattern assertions and adjusts the dma BEQ counts
  etc. per measurement.
- Six negative fixture functions added: `n17_src` (R17 source/temporary
  relationship not satisfied), `n17_live_c`, `n17_live_d` (R17 temporary
  still live after `MOV`), `n18_multi` (R18 multi-bit mask), `n19_lit` (R19
  no matching forward pool word), `n20_targets` (R20 branches with
  different targets).
- Measured: OFF/ON arms have identical text and code of 1192 B; every
  NEG_FUNCS function block is identical; unicorn run returns 52 with
  identical sp and 512 B snapshot.
- Calls to the new negative fixture functions in main are assigned
  independently, avoiding the whole large expression in main triggering an
  R16 rewrite that would make the two arms differ (see §6.6).

### 5.6 Local regression results (all exit 0 / all checks passed; no full `make test`)

- `tests/run_tidy_tests.py`: all checks passed.
- `tests/run_o2preset_tests.py`: all checks passed; refreshed OFF_PIN
  `(4980, 12276, 205139)`, ON_PIN `(4873, 12048, 199597)`, O2NOFOLD_PIN
  `(5626, 14312, 225626)`, NOINLINE1_PIN `(4916, 12132, 203348)`,
  NODEADLOAD_PIN `(4900, 12116, 200664)`, NORELOAD_PIN `(4910, 12124,
  200321)`, plus the CHANGED rows and detail text for dma / dma_ex /
  flash_ex; changed_code has 8 units.
- `tests/run_opreset_tests.py`: all checks passed (1 skipped, pre-existing
  skip); refreshed O2 / O3 `(4873, 12048, 199597)`, O2nofold `(5626, 14312,
  225626)`, O1all `(5059, 12516, 208526)`.
- `tests/run_chainpred_tests.py`: all checks passed (1 skipped, pre-existing
  skip); refreshed the crop arm `CROP_PIN = (5014, 12352, 214295)`.
- `tests/run_reload_tests.py`: all checks passed (3 skipped, all pre-existing
  skips); its BASE_ARGS do not include tidy, so no change was needed.

---

## 6. Criteria revisions and deviations

1. **Hard readings match expectations**: 95 TU ON measured 4,873 insns /
   12,048 code bytes / 199,597 text bytes; -3 insns and -12 B code match the
   §2.2 predictions exactly; text -52 B is filled in from measurement as
   agreed in §3.2. No encoding-width widening deviation occurred, so no
   extra deviation entry under §3.6 is needed.
2. **Per-TU matches §2.2**: dma (R20 x1, -1 insn / -4 B / -31 text), dma_ex
   (R19 x2, 0 / -4 B / +12 text), flash_ex (R17 x1, -1 / 0 / -14 text),
   rcc_ex (R18 x1, -1 / -4 B / -19 text); the other 91 TUs are
   byte-identical; the OFF arm is byte-identical to S221. The dma_ex text
   +12 B comes from two `MOVW` (4 B each, 12 char-level) replaced by
   `LDR rD, .Llit_*` (longer label text) while the object code shrinks by
   4 B, an expected difference between text and object conventions.
3. **Warning baseline**: the "baseline 104 warnings" in §3.7 was carried
   over from an earlier record; under the same toolchain on this host, the
   pre-change build measured 103 warnings and this batch also measures 103
   with 0 warnings in new code, satisfying "0 new warnings".
4. **Negative fixture coverage**: the main boundary shapes per §3.4 were
   added (R17 non-matching source and live temporary, R18 multi-bit mask,
   R19 no matching forward pool word, R20 different targets). Some
   subclasses listed with "e.g." in §3.4 were not individually constructed
   as natural-C fixtures: R19 `.arkdata` pool-word protection, beyond-1020
   range or non-word alignment, MOVT half pair, high-register `MOVW`; R18
   `CMP` value differs / flags live after branch / `CMP` line has a
   referenced label; R20 conditional branch line has a referenced label.
   All these cases retain conservative checks in the implementation but are
   guaranteed only by code review, not executed by negative fixtures.
5. **One abandoned negative fixture**: a 6-argument function
   `n19_highmovw` was planned to cover high-register `MOVW`, but it
   actually emitted low-register `MOVW r7,#4660` (not a real high-register
   boundary), and when merged into the main fixture both arms faulted under
   unicorn execution. The function, its call and its NEG_FUNCS entry were
   removed; `n19_lit` and the existing `big_movw` were kept. The docstring
   description was synced to the actual covered shapes and does not claim
   high-register coverage.
6. **Fixture main restructuring**: the new negative fixture calls were
   initially folded into main's original expression, which made main's
   inlining trigger an R16 rewrite and made the two arms differ. Moving the
   original expression result into `u32 r` first and then assigning each
   negative fixture call independently and returning their sum restored
   byte-identical arms. This is a fixture restructuring, not a change to
   assertion logic or expected values.
7. **Assertion logic unchanged**: the five regression scripts only refreshed
   measured pins / CHANGED / SHAPE values and description text, without
   changing assertion logic or relaxing checks; `saved == 144` in
   `run_tidy_tests.py` was synced to the new measurement.

---

## 7. Not done and limitations

1. **No full gate**: per the constraints, full `make test` / `ci_gate` was
   not run (needs separate approval); only the five local regressions were
   run. The full result is to be run after approval.
2. **Untouched scope**: no flag, preset, `Makefile`, `config` or `main`
   changes; existing uncommitted worktree WIP was not touched (not
   committed, not reverted, not deleted); no files were deleted; this batch
   commits only implementation, test and documentation files.
3. **Scope of conclusions**: all readings hold only for these 95 TUs,
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data` and the current codegen;
   changing the corpus, flags or backend version requires re-measurement.
4. **Inherent rule limits**:
   - R17 handles only low registers, non-S suffix, 3 operands, adjacent
     lines where the second has no referenced label, and a temporary dead
     afterwards; it does not fire when interrupted by a consumer other than
     `MOV` or when the temporary is still live;
   - R18 accepts only single-bit masks (1..1<<30), encodable 12-bit modified
     immediates, equal `CMP` immediate, `BEQ/BNE` branch, and flags dead
     after the branch; multi-bit masks or live flags do not fire;
   - R19 is a TU-level forward scan depending on `tlf_cur_pos` layout and
     recomputing after each rewrite (worst-case O(n^2)); it handles only low
     registers, `imm <= 0xFFFF`, non-MOVT pairs, non-`.arkdata*` immediately
     preceding line, and forward pool words with delta in 0..1020 and
     4-byte aligned; high registers or backward pools do not fire;
   - R20 requires the two branches to share a target, be adjacent and
     unedited, and the deleted line to have no referenced label; different
     targets or referenced labels do not fire.
5. **Fixture coverage limit**: see §6.4; some boundary subclasses are
   guaranteed only by conservative checks in the implementation without a
   matching negative fixture.
6. **Convention note**: `-S` text and `-c` object use different encoding
   width conventions (reassembling branches and literal `LDR` from text
   takes conservative wide encodings); size comparisons use the `-c` object
   `code_len`.
