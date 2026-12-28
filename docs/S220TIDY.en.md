# S220: Local peephole cleanup, second batch (`tidy` R7-R10 and R3 relaxation)

[中文](S220TIDY.md) | English

**Status**: size-optimization batch (2026-12-28, HEAD `085e6b6` plus the
uncommitted WIP in the working tree; HEAD alone does not build because
`src/compiler.c` uses the `opts->preinclude` field that only exists in the
WIP `include/compiler.h`). Follows the S219 full gate (145/145 PASS) and
the user's "the all-green gate readings are confirmed; continue narrowing
the size gap to GCC with the next batch". The frozen criteria in section 3
were written and committed/pushed on their own **before any source change**;
sections 5/6/7 are filled in after implementation and local verification.
No full `make test` (requires separate permission), no file deletion.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md`, with the same `-I` set and macros `STM32F401xE` /
   `USE_HAL_DRIVER`.
2. **arkcc**: built from the current working tree, `-target arm -O2 -mcpu
   Cortex-M4 --reloc-data`. Current pin (after S219): 95 TUs total
   **4,908 instructions / 12,156 code bytes / 200,167 text bytes**, matching
   S219 section 5.
3. **Byte conventions**: `-c` object `ARKOBJ2` header offset 8..12, LE u32
   `code_len` (literal pool words included, data sections excluded); text is
   the byte size of the `-S` output.
4. **Baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc
   12,156 B is 64 B below GCC (0.9948x).
5. **Encoding premise**: every saved byte is counted on the real 16/32-bit
   encoding of the current `-c` objects (re-assembling the `-S` text uses
   conservative wide encodings for branches and literal `LDR`, unlike the
   direct `-c` output).
6. **Boundary**: all conclusions hold only for these 95 TUs, this flag set
   and the current codegen.

---

## 1. Goal (user instruction)

> "The all-green gate readings are confirmed; continue narrowing the size
> gap to GCC with the next batch."

**Hard goal**: 95 TU `-O2` code bytes strictly below S219's 12,156 B and
<= **12,124 B** (at least 32 B saved); per section 2 the expected result is
**12,124 B** (96 B below GCC 13.2.1).

---

## 2. Read-only survey (facts confirmed before freezing the criteria)

### 2.1 Current pin (after S219)

- 95 TU `-O2`: 4,908 instructions / 12,156 code bytes / 200,167 text bytes.
- Machine-code width audit: all 756 four-byte instructions were checked
  against every Thumb-1 encodable shape; **0** have a single-instruction
  16-bit equivalent (MOV/CMP imm8, shifts imm5/reg, LDR/STR imm5,
  ADD/SUB imm3-imm8, 2-op logic, MVN, ADD reg, etc. all miss). The
  remaining 8 32-bit branches are all out of 16-bit range; the only small
  `MOVW` constants are 2 `MOVT` address pairs (already handled by S219
  R5). Therefore this batch's gains must come from multi-instruction
  rewrites.
- Expected changes land in 5 TUs: `stm32f4xx_hal_dma_ex.c`, `main.c`,
  `stm32f4xx_hal_gpio.c`, `stm32f4xx_hal_flash.c`,
  `stm32f4xx_hal_flash_ex.c`; the other 90 TUs are expected to be
  byte-identical.

### 2.2 Candidate rules (merged into the existing `ark_tidy_text` rule set, no new switch)

1. **R7 high-register copy followed by a zero compare**:
   `MOV rH, rL` + `CMP rH, #imm` (rH in r8..r12, rL in r0..r7, imm in
   0..255, adjacent items) -> `CMP rL, #imm` (the `MOV` stays).
   - Conditions: the CMP line has no referenced label (no branch may bypass
     the MOV); both lines unedited.
   - Gain: 32-bit `CMP rH,#imm` (4 B) -> 16-bit `CMP rL,#imm` (2 B),
     **-2 B** each.
   - Hits: 2 -- `stm32f4xx_hal_flash.c` lines 31-32 `MOV r9, r0; CMP r9, #0`;
     `stm32f4xx_hal_flash_ex.c` lines 181-182 `MOV r10, r0; CMP r10, #0`.
2. **R8 copy before a zero branch**:
   `MOV rA, rB` + `CBZ/CBNZ rA, L` (rA, rB in r0..r7, rA != rB) -> delete
   the `MOV` and test rB in the `CBZ/CBNZ`.
   - Conditions: rA is dead after the branch (`fn->lo` has no rA bit); no
     referenced labels on either line; the CBZ target stays in forward
     range (deleting 2 B only moves the target closer).
   - Gain: one 2 B `MOV` deleted, **-2 B** each.
   - Hits: 2 -- `main.c` lines 70-71 `MOV r1, r0; CBZ r1, ...` and lines
     84-85 `MOV r2, r0; CBZ r2, ...`.
3. **R9 address increment folding**:
   `ADD rD, rX, #imm`, then until rD is redefined rD is used only as the
   base of word accesses `[rD]`/`[rD, #0]` (`LDR`/`STR`), and rD is dead
   after its last use -> delete the `ADD` and fold `+imm` into every
   access's offset.
   - Conditions: imm in (0, 124] and a multiple of 4; the straight-line
     region has no CALL/RET/barrier/unconditional branch, no referenced
     label, no alignment directive; rX is not overwritten (unless
     rX == rD); each folded access's width is estimated from the real
     encoding (low base with offset <= 124 -> 2 B, otherwise 4 B) and the
     total gain must be > 0; an `LDR` whose destination is rD counts as a
     redefinition and ends the scan.
   - Hits: 4 --
     - `main.c` lines 66-68 `ADD r1, r0, #24` (4 B) + `STR r2, [r1]` ->
       `STR r2, [r0, #24]`, **-4 B**;
     - `stm32f4xx_hal_dma_ex.c` lines 141-143 `ADD r5, r5, #16` (2 B) +
       `STR r0, [r5, #0]` -> `STR r0, [r5, #16]`, **-2 B**;
     - `stm32f4xx_hal_dma_ex.c` lines 863-866 `ADD r1, r7, #20` (4 B) +
       `LDR r0, [r1]` + `STR r0, [r1, #0]` -> `[r7, #20]`, **-4 B**;
     - `stm32f4xx_hal_dma_ex.c` lines 889-891 `ADD r1, r8, #52` (4 B) +
       `STR r0, [r1, #0]` -> `STR r0, [r8, #52]` (4 B, high base),
       **-2 B**.
4. **R3 relaxation (existing literal PUSH/POP round-trip elimination)**:
   allow the region entry label to be branch-referenced.
   - The original rule required the deleted `LDR` line to have no
     referenced label and no branch outside the region to target anything
     inside it; the two remaining `dma_ex` pairs (lines 536-537/580-581
     and 825-826/851-852 of `HAL_DMAEx_MultiBufferStart_IT`) have entry
     labels `_268`/`_472` referenced by a forward `BLS`, so they were
     skipped.
   - Relaxation: the entry label may only be branch-referenced (`br_only`;
     the label line stays and falls through to the region's first
     instruction after the rewrite, which is semantically equivalent);
     outside branches may only target entry item i (not i+1..q); all
     other original conditions (rA dead at entry, no CALL/sp/other
     PUSH/POP, closed successors inside the region, literal pool after
     the POP, rB low register) are unchanged.
   - Gain: 2 instructions deleted per pair, `POP` -> `LDR` same width,
     **-4 B** each, 2 pairs = **-8 B**.
5. **R10 constant shift to 2-op flag-setting shift**:
   `MOV rT, #imm` + `LSL rD, rT, rM` (rT, rD, rM low registers, rD != rM,
   rT dead after the shift, flags dead after the shift) ->
   `MOV rD, #imm` + `LSLS rD, rM`.
   - Conditions: no referenced labels on either line; imm in 0..255; if rM
     is a high register, look backward for a low-register copy of the same
     value (`MOV rL, rM` / `MOV rM, rL`) in the straight-line region with
     no writes to rL/rM, no CALL/RET/barrier/unconditional branch and no
     referenced label in between, and use rL instead of rM.
   - Gain: `MOV` (2 B) + `LSL.W` (4 B) -> `MOV` (2 B) + `LSLS` (2 B),
     **-2 B** each.
   - Hits: 2 -- `stm32f4xx_hal_gpio.c` lines 21-22 `MOV r3, #1; LSL r4, r3, r6`
     (r6 low) and lines 244-245 `MOV r3, #1; LSL r4, r3, r10` (r10 high;
     line 240 `MOV r7, r10` gives the low copy r7 -> `LSLS r4, r7`).

**Expected total**: -10 instructions, -32 code bytes (12,156 -> **12,124**),
text to be filled from measurement; 5 TUs change:

| TU | Rules | Instruction delta | Code delta |
| --- | --- | ---: | ---: |
| `stm32f4xx_hal_dma_ex.c` | R3 x2, R9 x3 | -7 | -16 |
| `main.c` | R8 x2, R9 x1 | -3 | -8 |
| `stm32f4xx_hal_gpio.c` | R10 x2 | 0 | -4 |
| `stm32f4xx_hal_flash.c` | R7 x1 | 0 | -2 |
| `stm32f4xx_hal_flash_ex.c` | R7 x1 | 0 | -2 |
| Total | -- | **-10** | **-32** |

### 2.3 Evaluated but not selected (recorded as later candidates)

- `dma_ex` `MOVW r11, #1024` + 10x `SUBS r7, r7, r11` + `CMP r7, r11`:
  switching to immediates saves only -2 B net (`CMP` 2 B -> 4 B; `PUSH/POP`
  stay 4 B because r8-r10 remain), poor risk/reward; deferred.
- The 112 four-byte encodings caused by high registers (r8-r12: rcc 11,
  dma_ex 10, dma 10, gpio 4, ...) belong to register allocation; S192/S193/
  S199 already did renaming/demotion; out of scope.
- The 5 remaining `CMP rX, #0; Bcc` sites: 3 already use a 2 B `CMP`
  (no gain), 2 are covered by R7.

---

## 3. Frozen criteria (written before implementation, not changed after readings)

1. **Flags and hookup**: **no new flag and no new switch**; R7-R10 and the
   R3 relaxation are merged into the existing `-fopt-tidy`
   (`g_config.enable_opt_tidy`, `ARKCC_FEATURE_OPT_TIDY`), still running
   in `ark_tidy_text` (after `ark_chainpred_text` in the `arm_emit` text
   pass chain). `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical
   to the S219 OFF arm.
   - Only `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py` and
     `docs/S220TIDY*.md` are modified; config/main/presets/`Makefile` flag
     tables are untouched.
2. **Hard readings (expected values; deviations handled per 3.6)**:
   - 95 TU `-O2`: expected **4,898 instructions / 12,124 code bytes / text
     filled from measurement**; hard goal **code <= 12,124 B and strictly
     below 12,156 B**.
   - Only the 5 TUs in the 2.2 table change (per-TU changes matching the
     table, +/-2 B per unit allowed for encoding width, recorded in
     section 6); the other 90 TUs keep byte-identical `-c` objects and `-S`
     text.
   - Each transform may only change the lines described by the listed rule
     shapes; no out-of-rule instruction rewrites, register renumbering or
     new constants.
3. **Semantics**: only R7-R10 and the R3 relaxation; each does conservative
   legality checks (liveness, label references, branch/call/alignment
   barriers, width estimate) and gives up when not satisfied; no address
   changes, hard-coded function names/offsets, disabling other passes or
   editing fixture expectations to hit the number; no fixing pre-existing
   semantic defects.
4. **Tests and pins**: refresh `ON_PIN`, `CHANGED` (with ON text sha256),
   `SHAPE`, `GOAL` and the header comment in `tests/run_tidy_tests.py` from
   measurement; the OFF pin must stay unchanged; assertion logic is not
   modified. Negative fixtures keep/add R7-R10 boundary shapes (high-reg
   CMP with a branch bypassing the MOV, MOV+CBZ with rA still live after
   the branch, ADD fold region with CALL/referenced label/rX written,
   MOV #imm+LSL with live flags or rM==rD); both arms stay text-identical
   and return the same value (executed when unicorn is available).
5. **Local regression (full `make test` needs separate permission)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`; if any other script fails due to the same
   transform, only refresh its pins from measurement without changing
   assertion logic.
6. **Deviation rule**: deviations from 3.2 may only come from widened
   encodings or a candidate skipped by conservative checks; must still
   satisfy: total code <= 12,124 B, only the 5 TUs in the table change, and
   report deviations with attribution in section 6; do not retroactively
   edit the 3.2 expectations.
7. **Build and workspace**: host build with 0 new warnings (baseline 104);
   existing uncommitted WIP files stay untouched (not committed, not
   reverted, not deleted); no file deletions; no new branch; stage files
   one by one, no `git add -A`; docs must not expose local machine paths.

---

## 4. Implementation plan

1. Add `tdy_rule_r7`, `tdy_rule_r8`, `tdy_rule_r9`, `tdy_rule_r10` in the
   `ark_tidy_text` section of `backend_arm.c` (each taking `TlfCtx*`,
   `TlfFn*`, `del` and the `rec` width table), called in fixed order around
   `tdy_rule_r3`; only for parseable functions without IT blocks.
2. Relax `tdy_rule_r3`: use `tdy_lab_br_only` for the entry label, and let
   outside branches target only `(i, q]` forbidden.
3. Host build -> re-measure ON/OFF on the 95 TU corpus -> refresh pins,
   shapes and negative fixtures in `tests/run_tidy_tests.py` -> local
   regression -> fill sections 5/6/7 -> stage file by file, commit, push ->
   report the size comparison (GCC 13.2.1 / armcc 5.06u7).

---

## 5. Implementation record and measured readings

(filled in after implementation and local verification)

---

## 6. Criteria revisions and deviations

(filled in after implementation and local verification)

---

## 7. Not done and limitations

(filled in after implementation and local verification)
