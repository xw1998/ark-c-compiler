# S191: Byte folding -- ITE boolean-assignment folding, AND #255 -> UXTB, dead MUL deletion, MOV copy elimination, logic three-operand S-form rename (`-fopt-bytefold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S190 `-fopt-widthfold`, the 95 STM32F4 HAL TUs are at **14,996 B** of code
(5,908 instructions; armcc `-O2` baseline 13,920 B, still 1,076 B / 1.0773x away).
This batch looks for new safe function-text peephole channels, combined into one
self-contained text-layer pass `-fopt-bytefold` with a fixed stage order, running
after `ark_widthfold_function` and before `ark_cbz_prune_function`, with five stages:

- **B1 ITE boolean-assignment folding**: `ITE <cond>; MOV<cond> rD, #1; MOV<!cond> rD, #0`
  (cond in {EQ, NE}, both MOVcc target the same rD (r0..r12, not sp/lr/pc; low
  register 2 B, high register 4 B), the first MOVcc condition equals cond and
  writes #1, the second has the opposite condition and writes #0; no other
  instruction inside the ITE block), followed by one of two consumer forms:
  - (a) `CMP rD, #1; BEQ/BNE .L` (only labels/pseudos allowed between CMP and the branch), or
  - (b) `CBZ/CBNZ rD, .L`.
  Requirements: the instruction immediately before the ITE (nothing but labels/pseudos
  in between) writes flags (all corpus cases are `CMP`); rD is not live at the
  consumer branch instruction (not in its live-out); flags are dead at the consumer
  branch instruction (both successors safe); the ITE is not inside an existing IT
  block. Rewrite: delete the ITE, both MOVcc and (if present) `CMP rD, #1`, and
  replace the consumer branch with `B<cond'> .L`, where cond' is the condition under
  which the original branch was taken: `CMP #1; BEQ` -> `B<cond>`, `CMP #1; BNE` ->
  `B<inv(cond)>`, `CBZ` -> `B<inv(cond)>`, `CBNZ` -> `B<cond>`. Net saving 10-14 B
  per site (ITE 2 + two MOVcc 2/4 + CMP #1 4, branch replacement same width); the six
  corpus sites total -72 B.
- **B2 AND #255 -> UXTB**: `AND rD, rS, #255` (4 B modified-immediate form, no S
  suffix, rD/rS low registers r0..r7), flags dead at the site -> `UXTB rD, rS` (2 B;
  UXTB writes N/Z, hence the dead-flags requirement). Net saving 2 B.
- **B3 dead MUL deletion**: `MUL rD, rA, rB` (4 B three-operand 32-bit non-S form),
  rD not live at the instruction (not in live-out) -> delete the line; the 32-bit
  non-S `MUL` does not write flags. Net saving 4 B.
- **B4 MOV copy elimination**: 2 B low-low `MOV rD, rS` (rD!=rS, unconditional, no
  S), rS not live at the instruction (not in live-out) -> delete the line and rename
  every use of rD in the live web to rS; web validation (same basic block / cross-block
  BFS, redefinition of rS or rD, merge points, function exit checked with the return
  mask for rD liveness, any unhandled instruction mentioning rD/rS conservatively
  rejected) identical in spirit to `rg16b_rename_ok`. Low-low `MOV` does not write
  flags. Gross saving 2 B per site.
- **B5 logic three-operand S-form rename**: 4 B `AND/ORR/BIC/EOR rD, rA, rB` (all
  three registers r0..r7, rD!=rA), rA not live at the instruction, flags dead at the
  site -> rewrite to the two-operand `ANDS/ORRS/BICS/EORS rA, rB` (2 B; the Thumb-1
  S form writes flags, hence dead flags), then rename rD -> rA with the same B4 web
  validation. Gross saving 2 B (plus the rename).

## 2. Frozen criteria (before implementation; not changed after reading numbers)

Corpus and arms: 95 TUs, S190 ON full flags (`ASM_ARM + COMMON + BASE + COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold`) are the **OFF arm**
(5,908 instructions / 14,996 code bytes); the **ON arm** = OFF arm + `-fopt-bytefold`.
The primary metric is the LE u32 `code_len` at offset 8..12 of the `ARKOBJ2` header
of the `-c` function object.

1. **Threshold and positioning**: ON must save **>=200 B** of total 95-TU code bytes
   over OFF to pass the threshold; regardless, this batch is delivered **opt-in, off
   by default** per existing convention, without changing existing test pins or the
   recommended-flag list. No arm may show code-byte growth in any unit; the
   **function set is unchanged** (no functions deleted, added or renamed); the
   **label set is unchanged** (`.Lcf_<from>_<n>` renumbering allowed as earlier
   functions shrink; tests normalize and separately verify the label set).
   Pre-registered expectation: 95-TU code bytes about 14,996 -> about 14,892 B (the
   text-layer simulation saves 104 B; actual three-arm measurement after alignment
   and literal-pool reordering prevails); 14,892 / 13,920 = about 1.0698x, **still
   not beating armcc**. If the measurement is <200 B, record the missed threshold
   honestly and do not relax criteria to pad the number.
2. **OFF IS OFF**: without the flag and with `-fno-opt-bytefold`, the 95-unit `-c`
   code bytes and `-S` text are byte-for-byte identical per unit, and identical to
   the S190 ON arm (5,908 / 14,996); existing pins without the flag stay unchanged.
3. **Shapes**: ON vs OFF `-S` text changes may only be the following five rewrite
   classes (in B1->B5 order); unmatched lines are preserved byte-for-byte; no
   functions or labels are added or renamed:
   - **B1**: a three-line ITE boolean-assignment block (`ITE EQ|NE` + two
     opposite-condition `MOVEQ/MOVNE` writes of #1/#0 to the same rD (r0..r12))
     plus its consumer branch, meeting the §1 preconditions (previous instruction
     writes flags, no label between, rD not live at the consumer branch, flags dead
     at the branch, not inside an existing IT block), replaced by a single
     `B<cond'> .L` (deleting ITE, both MOVcc and the optional `CMP rD,#1`); the
     condition mapping is given in §1.
   - **B2**: `AND rD, rS, #255` (low-low, no S) with flags dead at the site ->
     `UXTB rD, rS`.
   - **B3**: `MUL rD, rA, rB` (4 B) with rD not in live-out -> delete the line.
   - **B4**: `MOV rD, rS` (2 B, low-low, rD!=rS) with rS not live at the instruction
     and web validation passing -> delete the line and rename rD -> rS.
   - **B5**: `AND/ORR/BIC/EOR rD, rA, rB` (4 B, all low registers, rD!=rA) with rA
     not live at the instruction, flags dead at the site and web validation passing
     -> `ANDS/ORRS/BICS/EORS rA, rB` and rename rD -> rA.
4. **Semantics**: executable fixtures cover positive and negative cases for every rule
   (return values, 512-byte SRAM snapshot and sp equal between arms; all 95 TUs
   compile):
   - B1 positive: compare, materialize a boolean via ITE/MOV, then `CMP #1; BEQ` (and
     the CBZ form) branch; after the rewrite both arms take the same branch with
     identical return value and SRAM snapshot. Negative: flags still read after the
     branch, or rD still used after the branch, or the instruction before ITE is not
     a flag writer -> unchanged byte-for-byte.
   - B2 positive: `(x & 255)` -> `UXTB`, identical results for edge values 0/1/127/128/255.
     Negative: flags used after AND (conditional branch reads Z), rD/rS high registers,
     or immediate != 255 -> unchanged.
   - B3 positive: dead `MUL` result unused, deleted, return value unchanged. Negative:
     result used, or two-operand 16-bit `MUL` -> unchanged.
   - B4 positive: copy then use eliminated and renamed, result identical. Negative:
     source rS live at the site, source redefined inside the web, name clash ->
     unchanged.
   - B5 positive: three-operand `ORR` with dest != first source, first source dead and
     flags dead -> `ORRS` + rename, result identical. Negative: flags live, first
     source still live, or a high register present -> unchanged.
5. **Trimming**: with `-DARKCC_FEATURE_OPT_BYTEFOLD=0`, `-fopt-bytefold` is rejected by
   name (`C3900U`) while `-fno-opt-bytefold` is still accepted; the trimmed build
   without the flag produces `-S`/`-c` byte-identical to the full build.

## 3. Pre-implementation quantification (scan of S190 ON `out.s`, real Thumb width decoding + CFG liveness/flags dataflow, combined text-layer simulation re-assembled)

On the S190 ON 95-unit `out.s` (5,908 instructions / 14,996 B), B1-B5 are simulated
together and re-assembled:

| Rule | Hits | Expected | Notes |
|---|---:|---:|---|
| B1 ITE boolean-assignment fold | 6 | -72 B | all in `stm32f4xx_ll_utils.c`: r8 1, r0 2, r1 3 (4 CMP#1+branch, 2 CBZ); 2 other ITE sites excluded because rD is still live after the consumer (`LL_SetFlashLatency` r1, `UTILS_EnablePLLAndSwitchSystem` r1) |
| B2 AND #255 -> UXTB | 3 | -6 B | `stm32f4xx_hal_cortex.c` 2 (`__NVIC_SetPriority`), `stm32f4xx_hal_dma.c` 1 (`DMA_CalcBaseAndBitshift`) |
| B3 dead MUL deletion | 1 | -4 B | `system_stm32f4xx.c` `SystemCoreClockUpdate` `MUL r6, r2, r3` |
| B4 MOV copy elimination | 7 | gross -14 B | `dma` 2 (`HAL_DMA_Init` r0,r2; `HAL_DMA_DeInit` r4,r0), `dma_ex` 1 (`HAL_DMAEx_MultiBufferStart_IT` r0,r5), `gpio` 3 (`HAL_GPIO_DeInit` r5,r2 x2, r4,r5), `rcc` 1 (`HAL_RCC_ClockConfig` r4,r0, absorbed by alignment, net 0) |
| B5 logic S-form rename | 2 | gross -4 B | `dma` `HAL_DMA_Init` `ORR r5,r0,r2` -> `ORRS r0,r2`; `ll_utils` `LL_RCC_PLL_ConfigDomain_SYS` `ORR r0,r6,r5` -> `ORRS r6,r5` |
| **Total (re-assembled simulation)** | | **-104 B** | 14,996 -> **14,892 B** (including alignment gains; 0 assembly failures, no unit growth) |

- Simulated per-unit code change (6 units change, -104 B total): `cortex`
  884->880 (-4), `dma` 2,004->1,996 (-8), `dma_ex` 2,492->2,488 (-4), `gpio`
  1,036->1,024 (-12), `ll_utils` 908->836 (-72), `system_stm32f4xx` 252->248 (-4);
  `rcc` 2,112 unchanged (1 B4 hit absorbed by alignment: text changes, bytes do not);
  the other 88 units are byte-for-byte unchanged.
- Expectation: 95-TU code bytes about 14,996 -> about 14,890-14,892 B (about 1.0698x);
  **still not beating armcc**; **below the 200 B threshold** (expected short by about
  96 B), delivered opt-in, off by default per pre-registration; actual three-arm
  measurement prevails.
- Candidates excluded by the scan (not part of this batch):
  - `.arkdata`-marked `MOVW -> MOV` (9 sites in `__arkcc_init_globals`, nominally 18 B):
    all nine MOVWs are preceded by the `.arkdata` pseudo, a linker-patched relocation
    site (reloc type 6, data delta); the backend comment states "The MOVW/MOVT pair is
    forced in the marked case: a 16-bit MOV has no halfword for the linker to patch",
    so narrowing to 16-bit MOV would break relocation semantics -> excluded on
    relocation/ABI correctness (also why S190 W-H had 0 hits);
  - immediate-shift narrowing (43 4-B `LSL/LSR/ASR`, 0 narrowable low-low immediate-form sites);
  - `ADD/SUB` immediate narrowing (0 sites), logic sub-operand swap (0 new sites);
  - 4-B `LDR/STR` forms: `LDR imm_hi 76`, `LDR ? 65`, `STR reg_hi 16`, `LDR idx 15`,
    `STR imm_hi 10`, `LDRSH imm 8` (low-low `[rB,#0]`/`[rB,#8]` but Thumb-1 LDRSH has
    no immediate form), `LDR reg_hi 4`, etc. -- no usable Thumb-1 form;
  - `B -> next` (0 sites), `LSL #0` (0 sites), `UBFX -> LSRS` (no better width),
    high-register reallocation (requires cross-function recoloring);
  - literal-pool dedup / single-reference pool / 16-bit pool entries / constant pooling
    / local pool copy (about 6-50 B, too complex or too small).

## 4. Implementation plan

Add a new self-contained text-layer pass `#if ARKCC_FEATURE_OPT_BYTEFOLD`
`ark_bytefold_function(AsmBuffer *b, int from, unsigned retmask)` in
`src/backend/arm/backend_arm.c`, mirroring the line slicing/rebuild structure of
`ark_widthfold_function`/`lf_prepare`/`lf_apply_stage`/`lf_finish`/`lf_retext` and
reusing shared analysis utilities `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_target_label`/
`rg_reads_flags`/`rg_writes_flags_def`/`rg_flags_dead_after`; extend the shared-tool
guards (two `#if` blocks) with `ARKCC_FEATURE_OPT_BYTEFOLD`. B1-B5 run as stages in
fixed order, each analyzing the current line array and collecting rewrites/deletions
before applying them; if no stage changes anything, the function text stays
byte-for-byte identical.

- B1 is a multi-line block match (ITE + MOVcc + MOVcc + optional CMP + branch),
  verifying the immediately preceding flag-writing instruction, labels/pseudos allowed
  but no branch or other instruction inserted, rD live-out and dead flags at the
  consumer branch; never rewrites inside an existing IT block.
- B2/B3 are single-line patterns (B2 checks low-low + dead flags; B3 checks 4 B and
  rD not live).
- B4/B5 need web renaming, implemented as a self-contained BFS web check (same spirit
  as `rg16b_rename_ok`: sequential within a basic block + branch merges, exit r0..r3
  handled with the return mask, any unanalyzable instruction mentioning rD/rS
  conservatively rejected).
- Config wiring (following S190): `ARKCC_FEATURE_OPT_BYTEFOLD` (0 when
  `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT`, else 1), `enable_opt_bytefold`
  (default 0), `-fopt-bytefold`/`-fno-opt-bytefold`, `src/main.c` trimmed `C3900U`
  rejection by name, `Makefile` `test-bytefold` (`tests/run_bytefold_tests.py`) added
  to the `test` list; default off. Call point: in the `codegen_arm` text pass chain
  after `ark_widthfold_function` and before `ark_cbz_prune_function`
  (`g_config.enable_opt_bytefold && !fn_user_asm`).
- Assembler: S190 already made `ORRS/BICS/EORS` unconditional; no assembler change
  is expected for this batch (if implementation needs a gate, follow the S190
  approach, update `tests/asm_cases/run_asm_cmp.py`, and record it).

## 5. Measured results (to be filled in after implementation; §2 criteria unchanged)

(Three-arm numbers, per-unit code/text changes, rule hit shapes, implementation-time
deviations and fixtures to be filled in.)

## 6. Gates and regressions (to be filled in after implementation)

(`tests/run_bytefold_tests.py`, `run_asm_cmp.py`, full `make test` results and changed
file list to be filled in.)
