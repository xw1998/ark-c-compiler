# S224: Local peephole cleanup, fifth batch (`tidy` R21 / R22 / R23 / R24)

English | [中文](S224TIDY.md)

**Status**: This is a **size optimization batch** (2026-12-30, HEAD `738fa35`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows the S223 full hygiene gate `make test`
145/145 PASS (ON 4,873 insns / 12,048 code bytes / 199,597 text bytes) and
the user request: "start the next batch, keep narrowing the gap to GCC;
freeze the criteria doc, push to gitee, then implement". The frozen criteria
in §3 are written before any source change and committed/pushed on their own
first; §5 / §6 / §7 are filled in after implementation and local
verification. No full `make test` (needs separate approval), and no files are
deleted.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md` /
   `docs/S222TIDY.md`, with the same `-I` set and the macros `STM32F401xE` /
   `USE_HAL_DRIVER`.
2. **arkcc**: current worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin (after S223): ON arm **4,873 insns / 12,048
   code bytes / 199,597 text bytes**; OFF arm (`-O2` + 82 explicit flags +
   `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**.
3. **Byte convention**: LE u32 `code_len` at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal pool words, excludes data
   sections); text is the byte size of `-S` output.
4. **Reference baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc
   12,048 B is 172 B below GCC (0.9859x).
5. **Encoding premise**: every "saved bytes" and "alignment absorption"
   figure uses the real 16/32-bit instruction widths in the current `-c`
   object read by disassembly (capstone linear disassembly), not the widths
   from reassembling `-S` text (reassigned `-S` text uses conservative wide
   encodings for literal `LDR` and branches, unlike direct `-c` output).
   Verified: in every TU the total instruction-byte length E satisfies
   `E % 4 == 0` and `code_len == E + literal-pool bytes`; hence after
   removing d bytes (d even), the `align 4` padding before the new literal
   pool is `(4 - (E - d) % 4) % 4`: for `d % 4 == 0` the net saving is d, for
   `d % 4 == 2` it is d - 2 (2 B absorbed by alignment). A few TUs
   (`stm32f4xx_hal_rcc.s`) have mid-function `.align 4` intermediate pools,
   so net savings there follow measurement.
6. **Scope**: all conclusions hold only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "start the next batch, keep narrowing the gap to GCC; freeze the criteria
> doc, push to gitee, then implement"

**Hard goal**: 95 TU `-O2` code bytes strictly below S223's 12,048 B, and
<= **12,012 B** (at least another 36 B saved); expected per §2:
**12,012 B** (208 B below GCC 13.2.1). Instruction count expected
4,873 -> **4,856** (-17); text bytes filled in from measurement. If an
individual candidate is skipped by conservative checks, the deviation is
recorded per §3.6, but total code must stay strictly below 12,048 B.

---

## 2. Read-only survey (facts confirmed before writing criteria, from the
current `-O2` text and `-c` object disassembly)

### 2.1 Current state and candidate sources

- Current ON arm, 95 TUs: 4,873 insns / 12,048 code bytes / 199,597 text
  bytes.
- After S222, the remaining target shapes center on "one extra instruction
  to invert or load a mask":
  (a) `MVN rT, rS` followed by `AND`/`ANDS` using `rT` as the mask (can use
  `BIC`/`BICS` directly with `rS` as the mask, deleting `MVN`);
  (b) `MOVW rT, #mask` followed by `AND` extracting a contiguous bit field
  (can use `UBFX` directly, deleting `MOVW`);
  (c) `UBFX` narrowing a field followed by a redundant mask of the field
  width (can delete the mask or shrink it to `MOV`);
  (d) `CMP rX, #0` followed by `BLS`/`BHI` (unsigned <= 0 and > 0 equal EQ
  and NE respectively, can fold into `CBZ`/`CBNZ`).
- For every candidate the real encoding width of each instruction was
  confirmed by disassembling the current `-c` object (measured: 3-operand
  `BIC rX, rY, rZ` is 4 B; 2-operand `BIC rX, rY` / `BICS rX, rY` are 2 B;
  `UBFX` is 4 B; 3-operand `AND.W` is 4 B; 2-operand `AND`/`ANDS` are 2 B
  and set flags; the 16-bit form of `MOV rX, rY` is 2 B and sets flags).
  Candidates that are not strictly equivalent or bring no saving under the
  real encodings are listed in §2.3.
- Liveness keeps using the existing conservative helpers `tdy_live_after2` /
  `tdy_flive_after` (external shared tail lookup) and `tdy_lab_unref` (label
  reference check); the new rules do not fall back to old helpers.

### 2.2 Selected rules (all merged into the existing `ark_tidy_text` `TlfCtx`
rule set; no new flags)

1. **R21 `MVN rT, rS` + `AND/ANDS` using `rT` as mask -> `BIC/BICS`
   (delete `MVN`)**:
   - Single-use form: `a = MVN rT, rS`, `b` adjacent, using `rT` as mask,
     `rT` dead after `b` (`tdy_live_after2(c, fn, i + 1, rT) == 0`):
     - 2-operand `AND(S) rD, rT` (`rD != rT`) -> `BIC(S) rD, rS` (2 B, same
       width; flag semantics equivalent); when `rD == rT` a 3-operand `BIC`
       (4 B) is required, no saving, skipped;
     - 3-operand `AND rD, rX, rT` (`rT` in `ops.v[1]` or `ops.v[2]`, the
       other operand `rX`, `rX != rT`) -> `BIC rD, rX, rS` (4 B, same width,
       deletes `MVN`, saving 2 B); flags must be dead after `b`
       (`tdy_flive_after(c, fn, i + 1) == 0`).
   - Multi-use chain: after `a = MVN rT, rS`, several `AND/ANDS` use `rT`
     as mask (2-operand -> `BIC(S) rD, rS`; 3-operand -> `BIC rD, rX, rS`),
     scanning until `rT` is fully overwritten. Conditions: every deleted or
     rewritten line in the scan range has no referenced label
     (`tdy_lab_unref` per line); branches must be forward with target index
     greater than the current scan position; give up on `CALL`/`RET`/`BAR`;
     non-matching instructions must not read `rT` or write `rS`; flag
     tracking: give up if flags are read (`x->rf`) between the original
     `MVN` and any rewritten 2-operand `BIC(S)` that would set flags; after
     the last use `tdy_live_after2(c, fn, last_use, rT) == 0`. When
     `rS == rT` (e.g. `MVN r4, r4`), deleting `MVN` leaves `BIC rD, rS`
     reading the old value of `rT`, which is semantically correct.
   - Saving: **-2 B** per site (one 16-bit `MVN` deleted; 0 when alignment
     absorbs it).
   - Measured hits:
     - `stm32f4xx_hal_exti.s`: 5 single-use sites (38-39, 52-53, 91-92,
       105-106, 241-242), 1 multi-use site (212 `MVN r4, r4`, four
       `AND r6, r4` at 213/217/224/228, across a forward `BPL` at 221,
       overwritten at 238 by `AND r4, r2, #3`); total raw -12 B, insns -6,
       predicted code 564 -> **552 B**;
     - `stm32f4xx_hal_gpio.s`: 3 single-use sites (340-341, 361-362,
       375-376), 1 multi-use site (304 `MVN r7, r3`, four `ANDS r6, r7` at
       305/309/313/317, linearly overwritten at 321 by `AND r7, r6, #3`);
       total raw -8 B, insns -4, predicted code 868 -> **860 B**;
     - `stm32f4xx_hal_pwr.s`: 1 single-use site (146-147); raw -2 B,
       insns -1, E 348 -> 346 with 2 B absorbed by alignment, predicted code
       392 -> **392 B** (net 0).
2. **R22 `MOVW rT, #mask` + `AND/ANDS` -> `UBFX` (delete `MOVW`)**:
   `mask` must be a contiguous bit field `((1u << w) - 1u) << lsb`
   (`lsb + w <= 32`, `w >= 1`).
   - 2-operand `AND(S) rD, rN`: `AND rD, rN` means `rD = rD & rN`.
     - if `rD == rT` (mask held in destination) -> `UBFX rD, rN, #lsb, #w`
       (value to mask is `rN`), `rD` must be low;
     - if `rN == rT` (mask in source) -> `UBFX rD, rD, #lsb, #w`, `rD` must
       be low and `rT` dead after `b` (`tdy_live_after2(c, fn, i + 1, rT)
       == 0`);
     - both forms remove a 2-operand `AND(S)` that sets flags, so flags must
       be dead (`tdy_flive_after(c, fn, i + 1) == 0`; `UBFX` does not touch
       flags).
   - 3-operand `AND rD, rX, rT` (`rT` in `ops.v[1]` or `ops.v[2]`, the other
     `rX`, `rX != rT`, non-S form only) -> `UBFX rD, rX, #lsb, #w`; `rD` and
     `rX` must be low, `rT` dead after `b`, flags dead.
   - Both lines pass `tf_line_ok`; deleted line `a` has no referenced label
     (`tdy_lab_unref`).
   - Saving: 2-operand form `MOVW` 4 B + `AND` 2 B -> `UBFX` 4 B, **-2 B**;
     3-operand form `MOVW` 4 B + `AND.W` 4 B -> `UBFX` 4 B, **-4 B**.
   - Measured hits:
     - `stm32f4xx_hal.s` 261-262 `MOVW r0, #4095` + `AND r0, r1`:
       `rD == rT == r0` (mask in destination, `r1` loaded by `LDR`) ->
       `UBFX r0, r1, #0, #12`; raw -2 B, insns -1;
     - `stm32f4xx_hal_rcc.s` 504-505 `MOVW r1, #32704` + `AND r6, r0, r1`
       -> `UBFX r6, r0, #6, #9` (3-operand form, `MOVW` 4 B deleted,
       `AND.W` 4 B replaced by `UBFX` 4 B, raw -4 B), insns -1, predicted
       code 1,832 -> **1,828 B**;
     - `stm32f4xx_ll_utils.s` 310-311 `MOVW r3, #511` + `AND r0, r3`
       -> `UBFX r0, r0, #0, #9` (mask `r3` must be dead after `b`, flags
       dead; skipped if the conservative check finds `r3` still live, TU
       unchanged), raw -2 B, insns -1, E 632 -> 630 with 2 B absorbed by
       alignment, predicted code 688 -> **688 B** (net 0).
3. **R23 redundant mask after UBFX narrowing (must run before R22 so R22
   cannot rewrite first)**:
   - (A) `UBFX rD, rS, #l, #w` + `MOVW rT, #mask` + `AND/ANDS rD, rT`
     (`mask == (1u << w) - 1u`, 2-operand, `rT != rD`, `rT` dead after the
     third line, flags dead after the third line since the 2-operand `AND`
     that set them is deleted (`tdy_flive_after(c, fn, i + 2) == 0`), last
     two lines have no referenced label, all three lines `tf_line_ok`) ->
     delete `MOVW` and `AND` (both lines; `UBFX` already zeroes high bits),
     saving **6 B** (`MOVW` 4 B + `AND` 2 B).
     Hit `stm32f4xx_hal_rcc_ex.s` 256-258 (`UBFX r3, r3, #6, #9`;
     `MOVW r4, #511`; `AND r3, r4`).
   - (B) `UBFX rD, rS, #l, #w` + `AND rDst, rE, #imm` (3-operand non-S
     immediate form, `rE == rD`, `(imm & ((1u << w) - 1u)) == ((1u << w) -
     1u)`, `rDst` low, `tdy_flive_after(c, fn, i + 1) == 0`, second line
     `tf_line_ok`): if `rDst != rD` rewrite to `MOV rDst, rD` (4 B -> 2 B,
     saving 2 B); if `rDst == rD` delete the `AND` line (saving 4 B).
     Hit `stm32f4xx_hal_rcc_ex.s` 261-262 (`UBFX r3, r3, #28, #3`;
     `AND r1, r3, #7` -> `MOV r1, r3`).
   - Total for this TU: raw -8 B, insns -2, predicted code 928 -> **920 B**.
4. **R24 extend R1: `CMP rX, #0` + `BLS/BHI L` -> `CBZ/CBNZ L`**:
   inside the existing `tdy_rule_r1`, extend the accepted branch set from
   `BEQ/BNE` to `BEQ|BLS -> CBZ`, `BNE|BHI -> CBNZ` (`BLS` unsigned <= 0 is
   `== 0` with Z=1; `BHI` unsigned > 0 is `!= 0` with Z=0); all other
   conditions (`CMP rX, #0` 2-operand low register, target label in the
   function with forward offset `(delta - 4) <= 62`, flags dead,
   `tdy_lab_unref`, `tdy_has_align`) follow existing R1 unchanged.
   - Saving: one 16-bit `CMP` deleted, **-2 B** (0 when alignment absorbs).
   - Sole corpus hit satisfying the conditions: `stm32f4xx_hal.s` 94-95
     `CMP r0, #0` + `BLS .L_HAL_InitTick_0` -> `CBZ r0, .L_HAL_InitTick_0`;
     raw -2 B, insns -1, predicted code 496 -> **492 B** (with R22, total
     -4 B).
   - Also `stm32f4xx_ll_utils.s` 178 `CMP r4, #0` + `BHI`: target label is
     backward (loop back-edge; R1 requires forward) and the function
     contains `IT` (only R2/R6b run), not a hit.

**Total expectation**: code **-36 B** (12,048 -> **12,012**); instructions
**-17** (4,873 -> **4,856**); 7 TUs change, per-TU expectation:

| TU | Rule | Delta insns | Delta code |
| --- | --- | ---: | ---: |
| `stm32f4xx_hal.c` | R22 x1, R24 x1 | -2 | -4 B |
| `stm32f4xx_hal_exti.c` | R21 x6 (5 single + 1 multi) | -6 | -12 B |
| `stm32f4xx_hal_gpio.c` | R21 x4 (3 single + 1 multi) | -4 | -8 B |
| `stm32f4xx_hal_pwr.c` | R21 x1 | -1 | 0 |
| `stm32f4xx_ll_utils.c` | R22 x1 | -1 | 0 |
| `stm32f4xx_hal_rcc.c` | R22 x1 | -1 | -4 B |
| `stm32f4xx_hal_rcc_ex.c` | R23 x2 (A x1, B x1) | -2 | -8 B |
| Total | — | **-17** | **-36 B** |

### 2.3 Evaluated but not selected (recorded as later candidates or rejected)

- **`MVN rT, rS` + `AND rT, rX` (destination equals temporary)**: the
  2-operand form with `rD == rT` cannot use 2-operand `BIC` (loses original
  value semantics); rewriting to 3-operand `BIC rT, rD, rS` is 4 B, no
  saving over `MVN` 2 B + `AND` 2 B; skipped (`stm32f4xx_hal_gpio.s` 428).
- **`stm32f4xx_hal_gpio.s` 171 `MVN r7, r3` chain**: scan range contains
  referenced labels and crosses basic blocks, high risk, and the raw 2 B
  saving would be absorbed by alignment anyway (net 0); conservatively
  skipped.
- **`MOVW r3, #63743` (`stm32f4xx_hal_cortex.s` 185)**: mask is not a
  contiguous bit field, cannot be expressed by a single `UBFX`; rejected.
- **`MOVW r7, #4095` + `AND r8, r3, r7` (`stm32f4xx_hal_rcc_ex.s` 163)**:
  `r8` is a high register; `UBFX` supports low destination only; rejected.
- **`MVN` + `UXTH`/`UINT` chain (`stm32f4xx_hal_flash_ex.s`)**: the
  `MVN; UXTH; AND` chain does not match R21/R22 shapes; rejected.
- **`stm32f4xx_hal.s` 104 `MVN r0, r2` (r2 = 0) followed by `MOV`/`BL`**:
  not a mask consumer, R21 does not apply.
- **Previously rejected items unchanged**: duplicate literal loads, store ->
  load forwarding, `UBFX #1` + `LSLS`, `CMN rX, #1`, relaxing MOVT pairing,
  conditional MOV, IT conversion, multi-bit mask `ANDS` + inverted branch.

---

## 3. Frozen criteria (written before implementation; readings do not
change them)

1. **Flags and integration**: **no new flags, no new switches**; R21/R22/R23/
   R24 merge into the existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`), still driven from `ark_tidy_text`.
   - Function-level rule order: `r15 -> r14 -> r11 -> r12 -> r16 -> r17 ->
     r18 -> r21 -> r23 -> r22 -> r7 -> r8 -> r9 -> r10 -> r1 -> r2 -> r5 ->
     r6a -> r6b -> r3 -> r20` (R21 after `r18`, R23 before R22; R24 is
     inside the existing `r1`; IT functions still run R2/R6b only).
   - `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical to the
     S223 OFF arm (4,923 / 12,192 / 200,519).
   - Only `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts, `docs/S224TIDY*.md` and the root `arkcc.exe`
     build artifact are changed; config/main/presets/`Makefile` flag table
     untouched.
2. **Hard readings (expected values; measured readings follow this table,
   deviations per §3.6)**:
   - 95 TU `-O2` ON arm: expected **4,856 insns / 12,012 code bytes / text
     filled from measurement**; hard goal **code <= 12,012 B and strictly
     below 12,048 B**.
   - Only the 7 TUs in §2.2 change (per-TU deltas match the table below,
     allowing +-2 B per unit deviation, recorded in §6); the other 88 TUs'
     `-c` objects and `-S` texts are byte-identical.
   - Per-TU expectation (ON code bytes, including literal pools; baseline is
     S223):

   | TU | S223 insns / code / text | S224 expected insns / code | Delta code |
   | --- | --- | --- | ---: |
   | `stm32f4xx_hal.c` | 185 / 496 / 9,467 | 183 / 492 | -4 B |
   | `stm32f4xx_hal_exti.c` | 241 / 564 / 8,523 | 235 / 552 | -12 B |
   | `stm32f4xx_hal_gpio.c` | 351 / 868 / 10,234 | 347 / 860 | -8 B |
   | `stm32f4xx_hal_pwr.c` | 151 / 392 / 7,201 | 150 / 392 | 0 |
   | `stm32f4xx_ll_utils.c` | 271 / 688 / 11,072 | 270 / 688 | 0 |
   | `stm32f4xx_hal_rcc.c` | 720 / 1,832 / 25,932 | 719 / 1,828 | -4 B |
   | `stm32f4xx_hal_rcc_ex.c` | 345 / 928 / 12,609 | 343 / 920 | -8 B |

   - Each transformation may only produce line changes of the shapes listed
     in §2.2; no instruction rewrites outside the rules, no register
     renumbering, no new constants.
3. **Semantics**: only §2.2 R21/R22/R23/R24 are allowed; each performs
   conservative legality checks (liveness, external shared tail lookup,
   label references, width/range, flag tracking) and gives up if unmet; no
   address changes, no hard-coded function names/offsets, no disabling other
   passes, no editing fixture expectations to fit; existing semantic defects
   are not fixed.
4. **Tests and pins**: `tests/run_tidy_tests.py` refreshes `ON_PIN`,
   `GOAL`, `CHANGED` (including ON text sha256), `SHAPE` and the header
   comment from measurements; OFF pin must not change; assertion logic
   untouched. New negative fixtures cover R21/R22/R23/R24 boundary shapes
   (R21 source/temporary mismatch, temporary live after, multi chain hitting
   CALL or a read of `rT`; R22 non-contiguous field, high register, `rT`
   still live, flags still live; R23 mask not equal to `(1<<w)-1`, high
   destination; R24 non-zero `CMP` immediate, backward target), with both
   arms identical in text and return value (executed when unicorn is
   available).
5. **Local regressions (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`; any other script failing from the same
   transformation may only have its pins refreshed from measurements without
   changing assertion logic.
6. **Deviation rule**: if measurements differ from §3.2, only encoding width
   increases or candidates skipped by conservative checks are acceptable;
   required: total code strictly below 12,048 B, only the 7 TUs in §3.2
   change, deviations and causes reported honestly in §6; §3.2 expectations
   are not edited retroactively.
7. **Build and worktree**: host build has 0 new warnings; existing
   uncommitted WIP files stay untouched (not committed, not reverted, not
   deleted); no files deleted; no new branch; per-file `git add`, never
   `git add -A`; docs expose no local machine paths.

---

## 4. Implementation plan

1. Add `tdy_rule_r21` (single-use + scalar multi-use scan), `tdy_rule_r23`
   (A/B forms) and `tdy_rule_r22` (2/3-operand forms) to the
   `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c`, and extend
   `tdy_rule_r1` with `BLS/BHI` mapped to `CBZ/CBNZ`; update the section
   rule-list comment with R21-R24.
2. Insert `r21 -> r23 -> r22` right after `r18` in the `ark_tidy_text`
   driver; reuse `tdy_live_after2`, `tdy_flive_after`, `tdy_lab_unref`,
   `tf_line_ok`, `tf_fmt`, `s199_is_low_tok`, `rl_regnum`.
3. Host build -> re-measure 95 TU ON/OFF with the measurement script (verify
   per-TU predictions and alignment) -> refresh pins/shapes/negative fixtures
   in `tests/run_tidy_tests.py` -> local regressions -> fill §5/§6/§7 ->
   per-file commit and push -> report size comparison (GCC 13.2.1 / armcc).

---

## 5. Implementation record and measured readings

(to be filled in after implementation and local verification)

---

## 6. Criteria deviations and explanations

(to be filled in after implementation and local verification)

---

## 7. Not done and limitations

(to be filled in after implementation and local verification)
