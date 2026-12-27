# S219: local peephole cleanup (`tidy`, further narrowing the size gap to GCC)

English | [中文](S219TIDY.md)

**Status**: this is a **size-optimization batch** (2026-12-27, HEAD `d09b769` plus
the uncommitted working-tree WIP; HEAD alone cannot build because
`src/compiler.c` uses the `opts->preinclude` field that exists only in the WIP
`include/compiler.h`). It follows the user's instruction after S218: "keep
closing the remaining gap to GCC; carry on with the next batch." The frozen
criteria of section 3 were written and committed/pushed **before any source
change**; sections 5, 6 and 7 are filled in after implementation and local
verification. The full `make test` is not run (needs separate permission); no
file is deleted.

---

## 0. Ground rules (written before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md`
   / `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md`, with the same `-I` set and the macros `STM32F401xE` /
   `USE_HAL_DRIVER`.
2. **arkcc**: the current working-tree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin re-checked: 95 TUs total **4,923 instructions /
   12,192 code bytes / 200,519 text bytes**, matching S218 section 5; no drift.
3. **Byte metric**: `code_len`, the LE u32 at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal-pool words, excludes the data
   section); text metric is the `-S` output byte count.
4. **Baseline**: GCC 13.2.1 `-O2` 95 TUs code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; arkcc is currently
   12,192 B, 28 B below GCC (0.9977x).
5. **Encoding premise**: the savings of this batch depend on the real encoding
   widths (16-bit / 32-bit) the backend emits, not on re-assembling the `-S`
   text: when `arkcc` assembles a `.s` file directly it takes conservative wide
   encodings for `B<cc>` and literal `LDR`, unlike the `-c` path. Every "bytes
   saved" claim below was checked on the `-c` object (section 2).
6. **Boundary**: every conclusion holds only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "Keep closing the remaining gap to GCC; carry on with the next batch."

**Hard target**: 95 TU `-O2` code bytes strictly below S218's 12,192 B and
<= **12,156 B** (at least 36 B saved); expected **12,144 B** by section 2
(76 B below GCC 13.2.1).

---

## 2. Read-only survey (facts confirmed before writing the criteria, from the
current `-O2` text and `-c` object bytes)

### 2.1 Current pin (after S218)

- 95 TU `-O2`: 4,923 instructions / 12,192 code bytes / 200,519 text bytes.
- Candidate changes touch only 9 TUs: `stm32f4xx_hal_dma_ex.c`,
  `stm32f4xx_hal_flash.c`, `stm32f4xx_hal_flash_ex.c`, `stm32f4xx_hal_rcc.c`,
  `stm32f4xx_ll_utils.c`, `stm32f4xx_hal.c`, `system_stm32f4xx.c`,
  `stm32f4xx_hal_cortex.c`, `stm32f4xx_hal_pwr_ex.c`; the other 86 TUs are
  expected to stay byte-identical.

### 2.2 Selected rules (TU-level text pass after chainpred, reusing the `TlfCtx`
infrastructure)

1. **R1 zero-compare branch fusion**: `CMP rX,#0` + `BEQ/BNE L` ->
   `CBZ/CBNZ rX,L`.
   - Conditions: rX in r0..r7 (CBZ/CBNZ only have the low-register T1 encoding);
     L in this TU; the branch is 16-bit T1 and the target is inside the CBZ
     forward range (0..126 bytes); flags dead on both exits; no IT block.
   - Saving: `CMP` (2 B) disappears, `Bcc` (2 B) -> `CBZ` (2 B): **-2 B** each.
   - Triggered **2 times**: `stm32f4xx_ll_utils.c`,
     `CMP r0,#0; BNE .L_LL_PLL_ConfigSystemClock_HSE_0` (target +74 B) and
     `CMP r7,#0; BNE .L_UTILS_EnablePLLAndSwitchSystem_2` (target +76 B).
   - Not triggered (checked): `flash.c`/`flash_ex.c` use r9/r10 (high registers,
     no CBZ encoding); `rcc.c` `CMP r1,#0; BEQ` reaches +236 B, beyond the CBZ
     range.
2. **R2 dead compare removal**: delete `CMP/CMN/TST/TEQ` when every path writes
   the flags before reading them (flags dead-out) and the instruction is not a
   branch target.
   - Triggered **1 time**: `stm32f4xx_ll_utils.c` `CMP r3, #49152` (32-bit,
     4 B); the following `AND r3, r4, #49152` and `CMP r3, #32768` overwrite
     the flags, and `.L_LL_SetFlashLatency_22/_2/_3` have no references.
     Saving **-4 B**.
3. **R3 literal PUSH/POP round-trip removal**: `LDR rA, .Llit_X` + `PUSH {rA}`
     ... `POP {rB}` -> delete `LDR` and `PUSH`, rewrite `POP {rB}` as
     `LDR rB, .Llit_X`.
   - Conditions (all required): rA, rB low registers; single-register POP; the
     region from PUSH to POP has no CALL/BL/BLX, no other PUSH/POP, no sp access
     and no IT; every successor of every node in the region stays in the region
     (all paths reach POP) and no branch enters from outside; rA is not read
     between PUSH and being overwritten (the literal value only travels through
     the stack to rB); the rewritten `LDR rB` fits the 16-bit literal window
     (otherwise the saving drops to 2 B, still legal).
   - Saving: `LDR`(2 B)+`PUSH`(2 B)+`POP`(2 B)=6 B -> `LDR`(2 B): **-4 B** each.
   - Triggered **4 times**, all in `stm32f4xx_hal_dma_ex.c`
     (`HAL_DMAEx_MultiBufferStart_IT`, PUSH lines 328/537/758/826, POP lines
     355/580/787/851, all `LDR r0,.Llit_ps_k; PUSH {r0}` -> `POP {r1}`).
4. **R4 branch-to-branch threading**: when label L is reachable only by a jump
   (the preceding real instruction is an unconditional branch / BX / POP pc, or
   L starts a function) and L's first real instruction is `B T` (T a label in
   this TU), retarget every branch to L onto T and delete `B T`.
   - Conditions: every branch to L (B/Bcc/CBZ/CBNZ) still reaches T in its
     encoding range after retargeting (16-bit Bcc <= +254, CBZ <= +126,
     B <= +-2048); L has at least one reference; no external reference and no
     `.loc`/data directive between label and `B`.
   - Saving: delete `B T` (16-bit, 2 B): **-2 B** each.
   - Expected **7 times**: `hal_cortex.c` `.L___NVIC_GetActive_0`,
     `hal_flash.c` `.L_HAL_FLASH_OB_Unlock_1`, `hal_pwr_ex.c`
     `.L_HAL_PWREx_DisableBkUpReg_1` (all to `.Ltailfold_N`), and `hal_rcc.c`
     `.L_HAL_RCC_OscConfig_27/_96/_142/_198`.
   - Not triggered (checked): `hal_rcc.c` `_7` (reference is CBNZ, target
     >126 B), `_186` (reference is BMI, target ~150 B, beyond Bcc range); most
     other "label followed by B" cases are fallthrough-reachable (cannot
     delete) or have zero references (the label is the flow itself).
5. **R5 `MOVW rD,#imm` -> `MOVS rD,#imm`**: rD in r0..r7, imm in 0..255, flags
   dead after it (no flag read before the next flag write), not inside an IT
   block.
   - Saving: MOVW is always 4 B -> MOVS 2 B: **-2 B** each.
   - Triggered **2 times**: `stm32f4xx_hal.c` line 397 `MOVW r1,#12`,
     `system_stm32f4xx.c` line 96 `MOVW r1,#20` (both in the
     `__arkcc_init_globals` stub after `.arkdata`, followed by MOVT + CMP/MOV
     that write the flags first; reload's rule N only handles `.cfi_startproc`
     functions, so these two were left alone).
6. **R6a duplicate narrow load removal**: within a straight-line region a
   repeated `LDRB/LDRH/LDRSB/LDRSH rD, [rB,#off]` where rD already holds the
   same (rB,off) value, rB is not constmask (not a literal constant address,
   avoiding MMIO volatile), with no store/call/branch/referenced label/write of
   rB or rD in between.
   - Saving: delete one LDRB (2 B): **-2 B**.
   - Triggered **1 time**: `stm32f4xx_hal_flash_ex.c` line 241
     `LDRB r1, [r4, #24]` (duplicate of line 238; only `AND r2, r1, #128` in
     between).
7. **R6b duplicate pure operation removal**: a flag-free ALU instruction
   (AND/ORR/EOR/BIC/ADD/SUB/LSL/LSR/ASR/ROR etc.) identical to the previous one
   in mnemonic, operand text and destination register, with no
   branch/call/referenced label and no write of its operand registers in
   between.
   - Saving: delete one 32-bit AND (4 B): **-4 B**.
   - Triggered **1 time**: `stm32f4xx_ll_utils.c` line 112, the second
     `AND r3, r4, #49152` (adjacent to the first once R2 removes the dead CMP).

**Expected total**: instructions -20, code -48 B (12,192 -> **12,144**), text
about 200,0xx (actuals to be measured); 9 TUs change, per-TU expectation:

| TU | Rules | Code change |
| --- | --- | ---: |
| `stm32f4xx_hal_dma_ex.c` | R3 x4 | -16 |
| `stm32f4xx_ll_utils.c` | R1 x2, R2, R6b | -12 |
| `stm32f4xx_hal_rcc.c` | R4 x4 | -8 |
| `stm32f4xx_hal_flash.c` | R4 | -2 |
| `stm32f4xx_hal_flash_ex.c` | R6a | -2 |
| `stm32f4xx_hal.c` | R5 | -2 |
| `system_stm32f4xx.c` | R5 | -2 |
| `stm32f4xx_hal_cortex.c` | R4 | -2 |
| `stm32f4xx_hal_pwr_ex.c` | R4 | -2 |

### 2.3 Evaluated but not selected (recorded as later candidates)

- `STR rD,[rB]; LDR rE,[rB]` -> `MOV rE,rD`: both 2 B, no byte saving.
- `LSL rD, rS, #0` (2 sites): `MOV` is also 2 B, no saving; deletable only if
  rD==rS, which does not occur.
- `LDR rA,.Llit; MOV rB,rA` (4 sites): rA is still used later, needs cross-block
  copy propagation.
- `dma_ex` key computation repeated across arms, `HAL_DMA_IRQHandler` loop
  invariants: need CSE/LICM, high generalization and correctness cost, later
  batch.
- `CMP rD,#0` right after an S-suffixed instruction that already set the flags:
  0 occurrences in the corpus.

---

## 3. Frozen criteria (written before implementation; readings do not change them)

1. **Flag and wiring**: new independent pass **`-fopt-tidy`** (negative flag
   `-fno-opt-tidy`), crop macro **`ARKCC_FEATURE_OPT_TIDY`** (default 1; when
   `=0`, reject `-fopt-tidy` by name with the existing C3900U convention and
   do not enable it in the `-O2` preset; other flags unchanged). The name is not
   `peep` because an older pass `-fopt-peep` (stack register copy removal)
   already exists.
   - Joins the recommended chain (`-fopt-all` / `-fno-opt-all` and the explicit
     chains in the tests: 78 -> **79** flags) and the `-O2` / `-O3` presets
     (81 -> **82**); `-O1` and `-O0` do not enable it.
   - Default on, croppable, **off-is-off**: the `-fno-opt-tidy` arm is
     byte-identical to the build before this pass.
   - Position: TU-level text pass mounted after `ark_chainpred_text` (end of
     the `arm_emit` pass chain); no new source file, no change to other pass
     logic.
2. **Hard readings (expected values; measurements follow this table, deviations
   per section 3.6)**:
   - 95 TU `-O2`: expected **4,903 instructions / 12,144 code bytes / text about
     200,0xx**; hard target **code <= 12,156 B and strictly below 12,192 B**.
   - Only the 9 TUs listed in section 2.2 change (per-TU changes match the table,
     allowing +-2 B per unit for encoding width, recorded in section 6); the
     other 86 TUs stay byte-identical in both `-c` object and `-S` text.
   - Each transform may only change lines of the shapes listed in section 2.2;
     no instruction rewrite, register renumbering or new constant outside the
     rules.
3. **Semantics**: only the R1-R6b transforms of section 2.2; each one runs
   conservative legality checks (flag liveness, branch range, label reference
   counts, sp/calls, constmask, IT) and is skipped when any fails; no address
   tricks, hardcoded function names/offsets, disabling other passes, or
   editing fixture expectations to make the numbers; no existing semantic
   defects are fixed.
4. **Scripts allowed to refresh pins (must be measured and recorded in section
   5)**: only pins moved by this transform on arms that include the pass, and
   the delta must match section 3.2; any change outside that delta is a
   failure and stops the batch for review. `-fopt-all` and explicit-chain
   scripts are refreshed by measurement without changing assertion logic:
   - `tests/run_o2preset_tests.py` (`PASSES78->79`, `PASSES81->82`, `CHANGED`,
     `ON_PIN` and other arms carrying this pass);
   - `tests/run_opreset_tests.py` (`GROUP_B` gains `tidy`, `len(PASSES)==79`;
     `O2`/`O3`/`O2nofold`/`O1all` and other arms carrying this pass refreshed
     by measurement; `O0`/`O1`/`O2noall` must not change);
   - `tests/run_reload_tests.py` and the 16 drift scripts exposed by the S217
     full gate (`run_bytefold`, `run_deadload`, `run_deepfold`, `run_dupfold`,
     `run_guardarm`, `run_guardfold`, `run_inline1`, `run_lastfold`,
     `run_microfold`, `run_orphanframe`, `run_slimarm`, `run_slimfold`,
     `run_tailfold`, `run_thinfold`, `run_trimfold`, `run_widthfold`);
   - any other script that fails because of the same transform may only have
     its pins refreshed to the measured values with the same delta as section
     3.2; assertion logic must not change.
5. **New gate**: create `tests/run_tidy_tests.py` and hook it into the
   `Makefile` `test:` target (same style as `run_chainpred_tests.py` /
   `run_chainfold_tests.py`):
   - gain pin: 95 TU `-O2` triple, code bytes of the 9 changed units;
   - off-is-off: `-fno-opt-tidy` text and `-c` bytes byte-identical to before
     the pass;
   - cropped build: `-DARKCC_FEATURE_OPT_TIDY=0` rejects `-fopt-tidy` by name
     (C3900U) and the `-O2` preset has this bit clear, with the 95 TU total
     equal to the OFF pin;
   - negative fixtures: boundary shapes of R1-R6b do not trigger (high-register
     CBZ, out-of-range CBZ, dead compare with live flags, PUSH/POP region with
     a call, fallthrough-reachable label before B, flag read after MOVW, narrow
     load with an intervening store, constmask base, etc.), both arms identical;
   - execution fixture (when unicorn is available): functions touched by this
     batch return the same values as the OFF arm.
6. **Deviation rule**: if the 95 TU measurement differs from section 3.2, it
   may only come from branch/literal encoding width (a site falling back to
   32-bit costs 2 B of saving) or a candidate skipped by a conservative check
   (2-4 B less); it must satisfy: total code <= 12,156 B, only the 9 TUs of
   section 3.2 change, deviation and cause reported in section 6; the expected
   values of section 3.2 are not edited afterwards.
7. **Local regression (full `make test` needs separate permission)**:
   `tests/run_o2preset_tests.py`, `tests/run_opreset_tests.py`,
   `tests/run_reload_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_tidy_tests.py` (new), and any drift script whose pin was
   refreshed; report PASS/FAIL and readings honestly for each; stop for review
   on any failure outside the expected delta.
8. **Build and working tree**: host build with 0 new warnings; may change
   `src/backend/arm/backend_arm.c`, `include/arkcc_config.h`, `include/config.h`,
   `src/config.c`, `src/main.c` (only the hunk adding the C3900U rejection
   branch; do not commit that file's existing WIP changes), the pin tables/new
   gate in the test scripts above, the new `Makefile` target, and the new
   `docs/S219TIDY*.md`; existing uncommitted WIP files stay untouched (not
   committed, not reverted, not deleted); no file is deleted; no new branch;
   stage file by file, never `git add -A`.

---

## 4. Implementation plan

1. Add `ark_tidy_text(AsmBuffer *b)` in `backend_arm.c` (TU-level text pass,
   following the `ark_reload_text` scaffolding: `df_lines_split` -> per-line
   `cur[i]` -> `.cfi_*` pairing `tlf_parse_fn` / `tlf_analyze` -> rules -> write
   back to `AsmBuffer`):
   - R1/R2/R5/R6a/R6b use `TlfFn` items, CFG successors and `li/lo/fli/flo`
     liveness;
   - R3 uses CFG reachability plus a region scan (no CALL/sp/PUSH/POP/IT, no
     branch entering from outside);
   - R4 uses TU-level label reference counts (including `.Ltailfold_*`
     cross-function labels, via a whole-TU text scan) and conservative branch
     range estimates; all edits write `cur[]` and set `edited[]`.
   - R5 must also cover the `__arkcc_init_globals` stub after `.arkdata` (not
     inside `.cfi_startproc`): line scan plus a simple forward flag-liveness
     check.
2. Wiring: add `ARKCC_FEATURE_OPT_TIDY` to `include/arkcc_config.h` (default 1,
   cropped under the same condition as CHAINPRED: `STM32_MIN || !SSA_EMIT ||
   !POOLSHARE` -> 0); add the field to `include/config.h`; in `src/config.c`
   add default 0, enable at the end of the 78 chain (-> 79), include in
   `config_apply_opt_all`, clear in `-fno-opt-all`, parse the flag, log it in
   `-v`; in `src/main.c` add the `#if !ARKCC_FEATURE_OPT_TIDY` C3900U rejection
   branch.
3. Build (host gcc, 0 new warnings) -> local verification -> create
   `tests/run_tidy_tests.py` and hook it into `Makefile` -> refresh pins by
   measurement -> fill sections 5 / 6 / 7 -> stage file by file, commit, push ->
   report the size comparison (GCC 13.2.1 / armcc 5.06u7).

---

## 5. Implementation record and measurements

### 5.1 Implementation

- `src/backend/arm/backend_arm.c`: new `ark_tidy_text` (TU-level text pass) plus
  `tdy_*` helpers (line splitting, label reference scan, CFG/liveness checks,
  rules R1-R6b and a line-level R5 for the `__arkcc_init_globals` stub).  It is
  mounted after `ark_chainpred_text` in the `arm_emit` text pass chain and is
  controlled by `g_config.enable_opt_tidy`.
- Wiring: `include/arkcc_config.h` adds `ARKCC_FEATURE_OPT_TIDY` (default 1,
  crop condition in section 6); `include/config.h` adds `enable_opt_tidy`;
  `src/config.c` adds the default 0, the 79-flag recommended chain, the 82-bit
  `-O2`/`-O3` presets, `-fno-opt-all` clearing, `-fopt-tidy` / `-fno-opt-tidy`
  parsing and the `-v` log line; `src/main.c` adds the
  `#if !ARKCC_FEATURE_OPT_TIDY` C3900U refusal branch (only that hunk is
  committed); `Makefile` adds `test-tidy` to the `test:` target.
- Build: host gcc `-Wall -Wextra -O2 -std=c99`, 104 warnings / 0 errors (same
  as S218, no new warnings).
- New `tests/run_tidy_tests.py` (gain pins, off-is-off, per-unit shapes,
  negative fixtures, cropped builds), wired into `Makefile`.

### 5.2 Measurements (95 TU, `-target arm -mcpu Cortex-M4 --reloc-data`)

| arm | instructions | code bytes | text bytes |
|---|---|---|---|
| S218 (`-O2` + 82 explicit flags + `-fno-opt-tidy`, OFF) | 4,923 | 12,192 | 200,519 |
| S219 `-O2` (ON) | **4,908** | **12,156** | **200,167** |
| delta | -15 | **-36** | -352 |
| GCC 13.2.1 `-O2` | - | 12,220 | - |
| armcc 5.06u7 | - | 13,920 | - |

- Against GCC 13.2.1: 12,156 / 12,220 = **0.9948x** (64 B less); against armcc
  5.06u7: 12,156 / 13,920 = **0.8733x** (1,764 B less).
- The frozen hard goal <= 12,156 B is met (margin 0 B); strictly below the
  S218 12,192 B.
- The 95 `-O2` objects link into one image with the AEABI runtime: ON 24,100 B,
  OFF 24,360 B; ON is not larger than OFF.

Per-unit changes (7 TUs; the other 88 TUs are byte-identical in text and code;
function and label sets are preserved in every changed unit):

| TU | OFF insns/code/text | ON insns/code/text | code delta |
|---|---|---|---|
| `stm32f4xx_hal_cortex.c` | 318 / 800 / 12,849 | 317 / 800 / 12,822 | 0 (alignment) |
| `stm32f4xx_hal_dma_ex.c` | 484 / 1,132 / 25,555 | 480 / 1,124 / 25,505 | -8 |
| `stm32f4xx_hal_flash.c` | 333 / 828 / 12,872 | 332 / 824 / 12,842 | -4 |
| `stm32f4xx_hal_flash_ex.c` | 370 / 912 / 12,913 | 369 / 908 / 12,891 | -4 |
| `stm32f4xx_hal_pwr_ex.c` | 118 / 312 / 6,690 | 117 / 312 / 6,655 | 0 (alignment) |
| `stm32f4xx_hal_rcc.c` | 725 / 1,844 / 26,091 | 720 / 1,832 / 25,943 | -12 |
| `stm32f4xx_ll_utils.c` | 274 / 696 / 11,126 | 272 / 688 / 11,086 | -8 |
| total | - | - | **-36** |

`stm32f4xx_hal.c` and `system_stm32f4xx.c` no longer change in the end (R5
fix, see section 6.4).

### 5.3 Arm readings (all written into the test pins)

- OFF (`-O2` + 82 explicit flags + `-fno-opt-tidy`): 4,923 / 12,192 / 200,519;
  ON (`-O2`): 4,908 / 12,156 / 200,167.
- `-O2` + 79 explicit chain flags (the o2preset OFF arm): 5,026 / 12,416 /
  205,869 (S218: 5,039 / 12,440 / 206,196).
- `-O2 -fno-opt-all`: 47,386 / 106,620 / 894,165 (unchanged).
- `-O2 -fno-opt-fold`: 5,675 / 14,480 / 226,431 (S218: 5,725 / 14,592 /
  227,717).
- `-O1 -fopt-all`: 5,103 / 12,656 / 209,233 (S218: 5,114 / 12,672 / 209,520).
- single-off: noinline1 4,959 / 12,268 / 204,027; nodeadload 4,935 / 12,220 /
  201,241; noreload 4,947 / 12,240 / 200,920.
- `-O0` 67,368 / 148,076 / 1,196,765 and `-O1` 8,656 / 22,694 / 342,401 are
  unchanged.
- chainpred gate (tidy off to isolate the semantics): ON 4,923 / 12,192 /
  200,519; OFF (also chainpred off) 5,060 / 12,488 / 215,168; cropped build
  (chainpred=0, tidy on) 5,044 / 12,448 / 214,802.
- Cropped build (`-DARKCC_FEATURE_OPT_TIDY=0`): refuses `-fopt-tidy` by name
  (C3900U), still accepts `-fno-opt-tidy`, `-O2` mask keeps tidy bit 0 and the
  other 81 bits 1, 95 TU total equals the OFF pin (4,923 / 12,192 / 200,519);
  a build with only inline1 off equals the noinline1 pin.

### 5.4 Local regressions (all PASS)

| script | result |
|---|---|
| `tests/run_tidy_tests.py` (new) | all checks passed (1 skipped: unicorn missing) |
| `tests/run_opreset_tests.py` | all checks passed (2 skipped) |
| `tests/run_o2preset_tests.py` | all checks passed (2 skipped; link smoke ON 24,100 B / OFF 24,360 B) |
| `tests/run_chainpred_tests.py` | all checks passed (1 skipped) |
| `tests/run_reload_tests.py` | all checks passed (2 skipped; readings unchanged) |

- The 16 drift scripts listed in section 3.4 were checked by grep: their pins
  come from explicit flag chains without `tidy`, so this pass does not take
  part and no refresh is needed; they were not re-run individually.
- The full `make test` / `ci_gate` was not run (needs a separate request).

---

## 6. Criterion revisions and deviations

1. **R1 fires 0 times** (section 2.2 expected 2): the measured 16-bit CBZ/CBNZ
   forward range is 0..62 bytes (not the 0..126 in section 2.2); both
   candidates (+74 B / +76 B) are out of range and conservatively skipped;
   the gain is 4 B less than expected.
2. **R3 fires 2 times** (section 2.2 expected 4): `stm32f4xx_hal_dma_ex.c`
   collapses only 2 `PUSH {r0}`/`POP {r1}` round-trips (code -8 B instead of
   -16 B); the other 2 fail the conservative checks (an outside jump enters the
   region, or rA is read inside it) and are skipped.
3. **R4 fires 5 times** (section 2.2 expected 4, all in rcc, including `_186`):
   one more legal B-to-B threading than expected.
4. **R5 fix (important)**: the first R5 also rewrote the bss-range
   `MOVW r1,#imm; MOVT r1,#8192` address pair in the `__arkcc_init_globals`
   stub (`hal.c` `#12`, `system` `#20`), and linking the 95 objects failed
   with `data address at offset 910 ... is not a MOVW/MOVT pair` (the OFF arm
   failed the same way).  Fixed: R5 and R5 stub skip a `MOVW` followed by a
   `MOVT` on the same register.  After the fix `hal.c` and `system` no longer
   change, the changed units drop from 9 to 7, and code goes from 12,148 B back
   to 12,156 B (still <= the 12,156 B hard goal, margin 0 B).  The actual gain
   is therefore -36 B, exactly the section 1 hard-goal floor.
5. **The crop condition is stricter than the section 4 plan**:
   `ARKCC_FEATURE_OPT_TIDY` also requires `SSA_EMIT` / `POOLSHARE` /
   `DEEPFOLD` / `SLIMARM` / `TAILFOLD` and not `STM32_MIN`, otherwise 0.
6. **Alignment absorption**: 4-byte `.text` alignment padding makes `cortex`
   and `pwr_ex` lose instructions but not code bytes.
7. **IT-aware path**: functions with IT blocks (`ll_utils`
   `LL_SetFlashLatency` has `ITE NE`) run only R2/R6b (no full liveness) and
   only on instructions outside every IT block.
8. **Negative fixtures**: the runtime fixture runs under unicorn, so it carries
   exactly one bss global (`volatile u32 neg_word`) that makes the compiler
   emit the `__arkcc_init_globals` definition the startup stub calls, and the
   `big_imm` store that used peripheral address `0x40020400` now targets RAM
   address `0x20000400` (the unicorn runner maps only flash and the 128 KiB
   RAM window at `0x20000000`).  That bss global's `MOVW/MOVT` pair is also
   the R5 line-level stub boundary: the gate confirms the pair inside
   `__arkcc_init_globals` is byte-identical in both arms.  The first full gate
   run with unicorn exposed the two problems of the original fixture (no
   global, peripheral address); see section 8.
9. **Test pin refresh**: `run_tidy_tests.py` is new; `run_opreset_tests.py`,
   `run_o2preset_tests.py` and `run_chainpred_tests.py` have their pins and
   shape tables refreshed from the measurements; the `run_o2preset_tests.py`
   wording "8 units change code bytes" now reads 9 (matching its 9-entry
   `CHANGED` table); assertion logic is unchanged.  `run_reload_tests.py` and
   the 16 drift scripts are unchanged.

---

## 7. Not done and limits

- R1 fires 0 times and R3 only 2 times; relaxing CBZ variants (e.g. long
  branches) can be a later candidate.
- The runtime semantic checks (tidy negative fixtures, o2preset runtime
  fixtures, reload fixtures) need unicorn: the project venv (Python 3.12,
  unicorn 2.1.4) has it; the default Python 3.10 does not, and running under
  the latter skips those checks.
- The 5 local regression scripts were run; after permission was granted the
  full `make test` ran all 145 targets through `tools/gate_resume.py`, see
  section 8.
- The 16 drift scripts were not re-run individually; grep confirmed their pins
  do not include this pass.
- All conclusions hold only for these 95 TUs, this flag set and the current
  codegen.

---

## 8. Full `make test` gate (after permission was granted)

- Runner: `tools/gate_resume.py` (serial, resumable); interpreter: the project
  venv Python with unicorn (3.12.16 + unicorn 2.1.4), with `TMP/TEMP/TMPDIR`
  pointing at the tool temp directory.
- First full run: 145 targets, 144 PASS / 1 FAIL (`test-tidy`), total
  231m58s (about 3.87 h; all 145 targets were re-run).
- Cause of the single failure (`test-tidy`): the script had only ever run
  under a Python without unicorn, so its unicorn branch (negative fixture
  image build and execution) had never actually executed.  With unicorn it
  exposed two fixture problems:
  1. the fixture had no globals at all, so a single-file image does not emit
     the `__arkcc_init_globals` definition the startup stub calls; the link
     failed with `1 reference(s) cannot be resolved ... __arkcc_init_globals`;
  2. `big_imm` stored to peripheral address `0x40020400`, which the unicorn
     runner does not map (only flash and the 128 KiB RAM window at
     `0x20000000`), so the store raised an unmapped exception.
- Fix (only the negative fixture in `tests/run_tidy_tests.py`; assertions and
  pins unchanged): add one bss global `volatile u32 neg_word`; change the
  `big_imm` address to `0x20000400`.  With the fix the fixture is
  byte-identical in both arms (text 3,473 B, code 256 B), the 6 boundary
  functions are unchanged, and the return value 64, the 512 B snapshot and sp
  all match; the `MOVW/MOVT` pair of `__arkcc_init_globals` is byte-identical
  in both arms too.
- Rerun (resume with `gate_resume.py`, 144 targets cached): `test-tidy` PASS
  in 1m45s; the full gate is 145/145 PASS (1 re-run + 144 cached).
- `arkcc.exe`, the `Makefile` and the other tests were not changed, so the
  fingerprints of the other 144 targets are unchanged.
