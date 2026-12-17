# S190: Width folding -- UBFX extraction merge, BIC inverted mask, two-address logic S-forms, branch-pair reversal folding, dead stack-read deletion, late MOVW->MOV/CBZ, implicit-S compare deletion, MUL two-operand and empty conditional-branch deletion (`-fopt-widthfold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S189 `-fopt-latefold`, the 95 STM32F4 HAL TUs are at **15,148 B** of code
(5,974 instructions; armcc `-O2` baseline 13,920 B, still 1,228 B / 1.0882x away).
This batch looks for new safe function-text peephole channels, combined into one
self-contained text-layer pass `-fopt-widthfold` with a fixed stage order, running
after `ark_latefold_function` and before `ark_cbz_prune_function`, with thirteen stages:

- **W-A1 mask+shift to UBFX**: `AND rD, rA, #mask; LSR rE, rD, #n` -> `UBFX rE, rA, #n, #w`,
  where mask is a contiguous run of w ones (`lowbit(mask)==n`, `mask>>n==(1<<w)-1`,
  `n+w<=32`), rD is dead after the LSR or rD==rE, flags are dead at the LSR site, and
  the saving is >0.
- **W-A2 MOVW mask+AND+shift to UBFX**: `MOVW rM, #mask; AND rD, rA, rM; LSR rE, rD, #n`
  -> `UBFX rE, rA, #n, #w`, rM dead after AND, rD dead after LSR or rD==rE, flags dead
  at the LSR site, saving >0.
- **W-B inverted mask BIC**: `MVN rT, rM; AND rD, rA, rT` -> `BIC rD, rA, rM`, rT dead
  after AND, flags dead at the AND site (16-bit `MVN` assembles as `MVNS` and writes
  flags; removing it requires dead flags), saving >0.
- **W-C logical three-operand two-address S-form**: low-register `AND/ORR/EOR rD, rA, rB`
  with rD==rA (or rD==rB for AND/ORR/EOR) and flags dead at that site -> two-operand
  `ANDS/ORRS/EORS` (low-low 2 B), saving >0. The same rule is kept for `BIC` (0 hits
  in the corpus).
- **W-D AND-result zero-compare deletion**: `AND ...; CMP rD, #0; BEQ/BNE/BMI/BPL` ->
  `ANDS` form with the `CMP` deleted (flags dead at the branch site; expected 0 hits,
  kept for generality).
- **W-E conditional branch + unconditional branch + label folding**:
  `Bcc .Lx; B .Ly; .Lx:` -> `Bcc_inv .Ly` deleting the `B`; targets may be `.L*` or
  `.Lepi_*`; inversion table BEQ<->BNE, BHS/BLO, BHI/BLS, BGE/BLT, BGT/BLE, BMI/BPL,
  BVS/BVC; saving >0.
- **W-F dead stack-read deletion**: delete `LDR rD, [sp, #k]` (constant offset k, rD low
  register) when rD is not live-out at that instruction. The stack slot is not volatile,
  so deleting a dead read does not change observable behaviour.
- **W-G late CBZ/CBNZ re-sweep**: on the final text, re-sweep `CMP rD, #0; BEQ/BNE .Lx`
  requiring a low-register rD, forward target, conservative region bound <=64 B and
  dead flags at the branch site (both successor paths safe, recomputed on the final
  text following the `ark_cbz_function` criterion), fusing to `CBZ/CBNZ` and deleting
  the `CMP`. This closes sites that appear after S189 LF-G due to earlier stage edits.
- **W-H MOVW narrowing to MOV**: `MOVW rD, #imm` (low register, 0<=imm<=255, flags dead)
  -> `MOV rD, #imm` (2 B). `MOVW` does not write flags and neither does low-register
  `MOV`; dead flags are still required to stay conservative.
- **W-I CMP #0 deletion after an implicit-S instruction**: `<2 B implicit-S instruction
  writing rD>; CMP rD, #0; BEQ/BNE/BMI/BPL` with flags dead at the branch site -> delete
  the `CMP` (the preceding instruction already set N/Z). Restricted to mn in
  {ADD,SUB,LSL,LSR,ASR,AND,ORR,BIC,EOR,MUL,MVN,UXTB,UXTH,SXTB,SXTH,MOV} with real width
  2 B, not a high-register MOV, not an sp form.
- **W-K MUL two-operand form**: low-register `MUL rD, rA, rB` with rD==rA (or rD==rB)
  and flags dead -> `MUL rD, other` (two-operand, 2 B), saving >0.
- **W-L empty conditional-branch deletion**: delete `Bcc .Lx` when the very next live
  line is `.Lx:`.
- **W-M dead result to TST/TEQ**: `AND/EOR +imm/reg; CMP rD, #0; Bcc` with rD dead ->
  `TST/TEQ` and delete the CMP (only low-low register `TST rD, rX` 2 B form; expected
  0 hits, kept for generality).

## 2. Frozen criteria (before implementation; not changed after reading numbers)

Corpus and arms: 95 TUs, S189 ON full flags (`ASM_ARM + COMMON + BASE + COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold`) = **OFF arm** (5,974 instructions /
15,148 code bytes); **ON arm** = OFF + `-fopt-widthfold`. Main metric: LE u32
`code_len` at `-c` ARKOBJ2 offset 8..12.

1. **Threshold and role**: ON must save **>=200 B** total code bytes over OFF across
   the 95 TUs; whether or not it passes, the batch ships **opt-in, off by default**
   without changing existing test pins or recommended flag lists. No arm may grow any
   unit's code bytes; the **function set is unchanged** (no deleted/added functions).
   Pre-registered expectation: 15,148 -> about 14,964 B (text-layer simulation saving
   about 184 B; actual numbers from three-arm measurement after alignment/literal-pool
   reflow). If the measurement is <200 B, record honestly that the threshold was not
   met without loosening criteria.
2. **OFF IS OFF**: with no flag vs `-fno-opt-widthfold`, the 95 units' `-c` code bytes
   and `-S` text are byte-identical unit by unit, and identical to the S189 ON arm
   (5,974 / 15,148); existing pins are unchanged when no flag is given.
3. **Shapes**: ON vs OFF `-S` text changes may only contain these fourteen rewrites
   (in W-A1..W-M order); unmatched lines are preserved byte for byte; no functions or
   labels are added/renamed:
   - **W-A1**: adjacent `AND rD, rA, #mask` and `LSR rE, rD, #n` (adjacent code lines
     within one function; `.loc`-like pseudo lines may intervene but no label/branch/
     other instruction): mask is a contiguous ones run, `lowbit(mask)==n`,
     `mask>>n==(1<<w)-1`, `1<=w`, `n+w<=32`, rD not live after LSR or rD==rE, flags dead
     at the LSR site, registers r0..r12, and
     `rg_width(old AND)+rg_width(old LSR)-rg_width(UBFX) > 0` -> replace with
     `UBFX rE, rA, #n, #w`.
   - **W-A2**: `MOVW rM, #mask; AND rD, rA, rM; LSR rE, rD, #n` consecutive three lines
     meeting W-A1's bit-run condition, rM not live after AND, rD not live after LSR or
     rD==rE, flags dead at the LSR site, saving >0 -> replace with `UBFX rE, rA, #n, #w`.
   - **W-B**: adjacent `MVN rT, rM; AND rD, rA, rT` (rT!=rD, rT!=rA), rT not live after
     AND, flags dead at the AND site, `rg_width(MVN)+rg_width(AND)-rg_width(BIC) > 0`
     -> `BIC rD, rA, rM`.
   - **W-C**: low-register three-operand `AND/ORR/EOR rD, rA, rB` (rD==rA or rD==rB, all
     three r0..r7), flags dead at the site, `rg_width(old) > rg_width(new)` -> rewrite to
     two-operand `ANDS/ORRS/EORS rD, rOther`. The assembler must drop the `--asm-extra`
     gate for `ORRS/BICS/EORS` (same as existing `ANDS/UBFX/CBZ` ungating) and update the
     assertions in `tests/asm_cases/run_asm_cmp.py` accordingly.
   - **W-D**: `AND ...; CMP rD, #0; BEQ/BNE/BMI/BPL`, CMP immediately follows the AND,
     flags dead at the branch site, low-register rD -> `ANDS` form and delete the CMP.
   - **W-E**: `Bcc .Lx; B .Ly; .Lx:` exactly three consecutive lines (conditional branch,
     unconditional branch, target label `.Lx:`), `Bcc_inv` exists, `.Ly` is a function or
     epilogue label -> replace with `Bcc_inv .Ly` (delete the B; keep `.Lx:`). No other
     label/instruction between the B and `.Lx:`.
   - **W-F**: `LDR rD, [sp, #k]` (rD=r0..r7, constant `#k`, no writeback/index register)
     with rD not live-out at the instruction -> delete the line.
   - **W-G**: `CMP rD, #0` (rD=r0..r7) immediately followed by `BEQ/BNE .Lx` (forward
     label, same function), conservative intermediate-code bound <=64 B (4 B per
     instruction, 8 B per literal load), flags overwritten by a full flag writer before
     any flag read on both successors (or return/call/tail-call) -> `CBZ/CBNZ rD, .Lx`
     and delete the CMP.
   - **W-H**: `MOVW rD, #imm` (rD=r0..r7, 0<=imm<=255, no S/condition), flags dead at the
     site, `rg_width(MOVW)=4 > rg_width(MOV)=2` -> `MOV rD, #imm`.
   - **W-I**: previous instruction is a 2 B implicit-S instruction writing rD (whitelist
     in section 1, `rg_width==2`, not high-register/not sp form), immediately followed by
     `CMP rD, #0` and `BEQ/BNE/BMI/BPL`, flags dead at the branch site -> delete the CMP.
   - **W-K**: `MUL rD, rA, rB` (low registers, rD==rA or rD==rB), flags dead at the site,
     saving >0 -> `MUL rD, rOther`.
   - **W-L**: conditional `Bcc .Llabel` whose next non-empty/non-pseudo line is
     `.Llabel:` (no instruction/other label/data in between) -> delete the line.
   - **W-M**: `AND/EOR ...; CMP rD, #0; Bcc`, rD dead after the branch, flags dead at the
     branch site -> `TST/TEQ` and delete the CMP.
4. **Semantics**: executable fixtures cover positive and negative cases for each rule
   (both arms' return value, 512 B SRAM snapshot, sp identical; all 95 TUs compile):
   - W-A1/A2: `(x>>4)&15` / `(x>>6)&0x1FF` merge into UBFX with identical results;
     negative: non-contiguous mask or rD still live does not merge;
   - W-B: `x & ~m` becomes BIC when m is in a register, same result; negative: rT still
     live does not merge;
   - W-C: `ORR r1,r1,r3` with dead flags -> `ORRS r1,r3`; negative: live flags unchanged;
   - W-E: `if` with two arms folds into an inverted conditional branch, same result;
     negative: an instruction between `.Lx` and `.Ly` blocks the rewrite;
   - W-F: dead stack read deleted, return/snapshot unchanged; negative: used read kept;
   - W-G: late `CMP r0,#0; BEQ` fuses to CBZ; negative: region >64 B or flag read on the
     target path blocks fusion;
   - W-H: `MOVW r1,#20` (flags dead) -> `MOV r1,#20`; negative: imm=256 or live flags
     unchanged;
   - W-I/K/L each have positive and negative fixtures;
   - W-D/M are implemented with expected 0 hits (covered by fixtures or recorded skips).
5. **Trimming**: `-DARKCC_FEATURE_OPT_WIDTHFOLD=0` rejects `-fopt-widthfold` by name
   (`C3900U`), still accepts `-fno-opt-widthfold`; the trimmed build's flagless output is
   byte-identical to the full build's `-S`/`-c` output.

## 3. Pre-implementation quantification (S189 ON `out.s` scan, real Thumb width decode + CFG liveness/flag dataflow)

On the S189 ON 95-unit `out.s` (5,974 instructions / 15,148 B), the combined rule set
was simulated with real width decoding + CFG liveness/flag dataflow (iterated to a fixed
point, then reassembled):

| Rule | Hits | Estimate | Notes |
|---|---:|---:|---|
| W-A1 `AND+LSR->UBFX` | 15 | -30 B | u04 3, u10 2, u32 1, u54 6, u55 2, u94 1 |
| W-A2 `MOVW+AND+LSR->UBFX` | 7 | -28 B | u04 2, u54 3, u55 2 (mask 32704) |
| W-B `MVN+AND->BIC` | 7 | -26 B | u24 1, u32 6 |
| W-C logic two-address S-form | 6 | -12 B | u19 `HAL_DMA_Init` 4, `HAL_DMA_PollForTransfer` 2 (ORRS/ANDS) |
| W-D AND+CMP delete CMP | 0 | 0 | already covered by earlier rules/existing passes |
| W-E branch-pair reversal folding | 10 | -20 B | u05 1, u19 1, u54 3, u55 1, u94 4 |
| W-F dead stack-read deletion | 17 | -34 B | u04 8, u21 1, u25 4, u54 4 |
| W-G late CBZ/CBNZ | 9 | -18 B | u19 2, u21 4, u54 3 |
| W-H MOVW->MOV | 9 | -18 B | all in `__arkcc_init_globals` (u04 3, u05 4, u19 1, u25 1) |
| W-I CMP deletion after implicit-S | 1 | -2 B | u26 `HAL_FLASHEx_Erase` |
| W-K MUL two-operand | 1 | -2 B | u94 `UTILS_GetPLLOutputFrequency` |
| W-L empty conditional-branch deletion | 1 | -2 B | u94 `LL_SetFlashLatency` |
| W-M dead result TST/TEQ | 0 | 0 | already covered by W-G etc. |
| **Total (reassembled measurement)** | | **-184 B** | 15,148 -> **14,964 B**, 0 assembly failures, no unit growth, 10 units changed |

- Simulated per-unit changes (-184 B): u04 284->248 (-36), u05 580->568 (-12),
  u10 888->884 (-4), u19 2016->1996 (-20), u21 2500->2492 (-8), u25 944->932 (-12),
  u32 1060->1036 (-24), u54 2148->2104 (-44), u55 1040->1028 (-12), u94 920->908 (-12).
- Expected 95-TU code bytes: 15,148 -> about 14,964 B (about 1.0750x armcc 13,920 B);
  still **does not beat armcc**; **below the 200 B threshold** (about 16 B short);
  shipped opt-in, off by default per pre-registration; actual numbers from the three-arm
  measurement.
- Excluded candidates (not rules here): literal-pool zero/duplicate dedup (all are
  `.arkdatasymw` relocation placeholders, not constants convertible to `MOV #0`); dead
  MOV deletion (liveness false positives at exits r0..r3, already handled by S189);
  high-register renaming (gain below bound, needs cross-function recolouring); existing
  old switch `-fopt-ubfx` (-84 B, not a new channel); narrow-pool alone gains only a few
  relocation zeros.

## 4. Implementation plan

In `src/backend/arm/backend_arm.c`, add a `#if ARKCC_FEATURE_OPT_WIDTHFOLD` self-contained
text-layer pass `ark_widthfold_function(AsmBuffer *b, int from, unsigned retmask)`
following the row-slice/rebuild structure of `ark_latefold_function`/`lf_prepare`,
reusing shared analysis tools `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/`rg_split_ops`/
`rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_target_label`/`rg_reads_flags`/
`rg_writes_flags_def`/`rg_flags_dead_after`/`epi_emit_ins`; extend the shared analysis
guard with `ARKCC_FEATURE_OPT_WIDTHFOLD`.

- Each stage performs one read-only analysis pass over the current line array, collects
  rewrites (index/new text), then applies replacements/deletions; a stage with no change
  reuses the current array; if all stages have no change the function text stays
  byte-identical;
- W-A1/A2/B/C/E/H/I/K/L/M rewrite/delete adjacent lines; W-F/W-G need the same-origin
  liveness recomputation as `lf_prepare` (terminal block r0..r3 live-out from the return
  mask, `lf_bracket_regs` adding bracket index registers);
- W-G's conservative region bound uses the real instruction width model (`rg_width`,
  literal loads 8 B), not the early coarse `ARK_CBZ_MAX_REGION`; the two-successor flag
  death check follows `cbz_flags_dead` on the final text;
- The assembler must drop the `--asm-extra` gate for `ORRS/BICS/EORS` and update the
  rejection assertions in `tests/asm_cases/run_asm_cmp.py` (same as existing
  `ANDS/UBFX/CBZ` ungating).

Config wiring (following S189): `ARKCC_FEATURE_OPT_WIDTHFOLD` (0 for
`ARKCC_PROFILE_STM32_MIN` or `!ARKCC_FEATURE_SSA_EMIT`, else 1), `enable_opt_widthfold`
(default 0), `-fopt-widthfold`/`-fno-opt-widthfold`, `src/main.c` trimmed `C3900U`
rejection by name, `Makefile` `test-widthfold` (`tests/run_widthfold_tests.py`) added to
the `test` list; off by default. Call site: in the `codegen_arm` text pass chain after
`ark_latefold_function`, before `ark_cbz_prune_function`
(`g_config.enable_opt_widthfold && !fn_user_asm`).

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

**Result**: the ON arm saves only **152 B** of total 95-TU code bytes over OFF
(15,148 -> 14,996 B, -1.00%); instructions 5,974 -> 5,908 (-66), text 243,181 ->
241,805 B (-1,376 B). **-152 B is below the frozen >=200 B bar (48 B short)**; under
section 2.1 the switch still ships **opt-in, off by default**, and the criteria are
not relaxed to chase the bar. 14,996 / 13,920 = **1.0773x** (+1,076 B), **armcc is
still not beaten**. No unit grows code bytes, all 95 units compile (errs 0), the
function set is unchanged (no function added/removed/renamed), the label set is
unchanged (only `.Lcf_<from>_<n>` numbers shift with smaller preceding functions).

### 5.1 Three arms (16 threads, 95 TUs; primary metric = `-c` object ARKOBJ2 bytes 8..12 LE u32 `code_len`)

| Arm | Instructions | Code bytes | Text bytes |
|---|---:|---:|---:|
| OFF (S189 ON: section 2's 66 flags + `-fopt-latefold`) | 5,974 | 15,148 | 243,181 |
| ON (OFF + `-fopt-widthfold`) | 5,908 | 14,996 | 241,805 |
| NF (OFF + `-fno-opt-widthfold`) | 5,974 | 15,148 | 243,181 |

OFF and NF are byte-identical per unit in both `-c` code bytes and `-S` text
(OFF IS OFF); with no flag the OFF arm is the default and existing pins hold.

### 5.2 Per-unit code bytes (10 units changed, -152 B total; other 85 units unchanged)

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 580 | 576 | -4 |
| `stm32f4xx_hal_cortex.c` | 888 | 884 | -4 |
| `stm32f4xx_hal_dma.c` | 2,016 | 2,004 | -12 |
| `stm32f4xx_hal_dma_ex.c` | 2,500 | 2,492 | -8 |
| `stm32f4xx_hal_flash.c` | 944 | 936 | -8 |
| `stm32f4xx_hal_gpio.c` | 1,060 | 1,036 | -24 |
| `stm32f4xx_hal_rcc.c` | 2,148 | 2,112 | -36 |
| `stm32f4xx_hal_rcc_ex.c` | 1,040 | 1,028 | -12 |
| `stm32f4xx_ll_utils.c` | 920 | 908 | -12 |
| `system_stm32f4xx.c` | 284 | 252 | -32 |
| **Total** | **15,148** | **14,996** | **-152** |

### 5.3 Per-unit text (`-S` text bytes; 11 units changed)

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 9,922 | 9,901 | -21 |
| `stm32f4xx_hal_cortex.c` | 14,595 | 14,561 | -34 |
| `stm32f4xx_hal_dma.c` | 28,816 | 28,767 | -49 |
| `stm32f4xx_hal_dma_ex.c` | 47,400 | 47,340 | -60 |
| `stm32f4xx_hal_exti.c` | 8,709 | 8,694 | -15 |
| `stm32f4xx_hal_flash.c` | 13,860 | 13,772 | -88 |
| `stm32f4xx_hal_gpio.c` | 10,950 | 10,845 | -105 |
| `stm32f4xx_hal_rcc.c` | 28,316 | 27,961 | -355 |
| `stm32f4xx_hal_rcc_ex.c` | 13,717 | 13,573 | -144 |
| `stm32f4xx_ll_utils.c` | 13,391 | 13,175 | -216 |
| `system_stm32f4xx.c` | 3,136 | 2,847 | -289 |
| **Total** | **243,181** | **241,805** | **-1,376** |

`stm32f4xx_hal_exti.c` rewrites one `MVN+AND` to `BIC` inside an aligned function,
so its text shrinks while code bytes stay equal; the other 84 units are byte-identical
in text and code.

### 5.4 Rule shape (normalised function diff: `.Lcf_<from>_<n>` normalised and label set checked, `.Llit_*` normalised; `OTHER=0`)

| Unit | Hits |
|---|---|
| `stm32f4xx_hal.c` | E 1 |
| `stm32f4xx_hal_cortex.c` | A1 2 |
| `stm32f4xx_hal_dma.c` | C 6, E 1 |
| `stm32f4xx_hal_dma_ex.c` | I 4 |
| `stm32f4xx_hal_exti.c` | B 1 |
| `stm32f4xx_hal_flash.c` | F 4 |
| `stm32f4xx_hal_gpio.c` | A1 1, B 6 |
| `stm32f4xx_hal_rcc.c` | A1 6, A2 3, E 3, F 3 |
| `stm32f4xx_hal_rcc_ex.c` | A1 2, A2 2, E 1 |
| `stm32f4xx_ll_utils.c` | A1 1, E 4, K 1, L 1 |
| `system_stm32f4xx.c` | A1 3, A2 2, F 8 |

Totals: **A1 15, A2 7, B 7, C 6, E 10, F 15, I 4, K 1, L 1; D/G/H/M 0**; untouched
lines stay byte-identical. A1/A2/B/C/E match the section 3 simulation (15/7/7/6/10).
Differences: F 15 (simulated 17; two fewer: no `u21` site and `rcc` 3 rather than 4),
G 0 (simulated 9; already consumed by S189 `-fopt-latefold` LF-G), H 0 (simulated 9;
all in `__arkcc_init_globals`, not hit by the real widthfold pass), I 4 (simulated 1;
all four real sites are `SUB r7,r5,r6; CMP r7,#0` in `dma_ex`, while the simulated
single site `HAL_FLASHEx_Erase` was the MOV mis-hit excluded by the correction in
section 5.5). Per-site details are in `SHAPE_PINS` and the shape classifier in
`tests/run_widthfold_tests.py`.

### 5.5 Implementation deviations and decisions (no semantic or criteria relaxation)

- **W-I whitelist correction (soundness first, literal deviation from section 1)**:
  initially section 1's whitelist included `MOV/UXTB/UXTH/SXTB/SXTH`, and the pass
  deleted `CMP` in `MOV r7, r0; CMP r7, #0; BNE` in `stm32f4xx_hal_flash_ex.c` — a
  real miscompile, because 16-bit Thumb `MOV rD, rM` (0x46xx) and T1
  `UXTB/UXTH/SXTB/SXTH` **do not write flags**. Fixed: the whitelist is now
  `ADD/SUB/LSL/LSR/ASR/AND/ORR/BIC/EOR/MUL/MVN`, plus an all-low-register guard
  (`ADD rD, sp, #imm` and immediate forms do not set flags either). `flash_ex` is
  byte-identical again; `dma_ex` keeps its 4 valid `SUB` sites (-8 B). This is a
  tightening correction to the frozen section 1 whitelist, recorded under
  "semantics first".
- **A2 AND shape**: the corpus contains both 3-operand `AND rD, rA, rM` and
  2-operand `AND rD, rM` (rD is the value being masked) after `MOVW rM, #mask`;
  the implementation accepts both, rewriting only when the bit-run condition holds
  and the net width shrinks (`rcc`/`rcc_ex`/`system` sites are the 2-operand form).
- **W-C needs assembler ungating**: `ORRS/BICS/EORS` were removed from
  `SWITCH_CASES` in `tests/asm_cases/run_asm_cmp.py` (10 rejection entries remain:
  `ADDS/SUBS/ANDS/ORRS/EORS/BICS/MRS/MSR/CBZ/CBNZ` are accepted unconditionally),
  following the existing `ANDS/UBFX/CBZ` handling; `--asm-extra` still covers only
  the mnemonics the backend never emits.
- **Gate-environment fix (not an S190 semantic change)**: running
  `run_asm_cmp.py` with the current GNU binutils 2.47, `10_armasm_alias.s` failed
  because GAS picks the 16-bit `pop/push` for `ldmfd/stmfd sp!` while arkc's
  assembler (and the plain `ldmia/stmdb sp!` spellings) always emitted the 32-bit
  `ldmia.w/stmdb.w` - decoded-equivalent but a byte difference (`EXIT=1`). The
  `pass1_a`/`pass2_a` LDM/STM branches now emit `PUSH` for
  `stmdb sp!, {r0-r7[,lr]}` (including the STMFD alias) and `POP` for
  `ldmia sp!, {r0-r7[,pc]}` (including the LDMFD alias), with the size pass kept
  in sync. This is purely an assembler encoding choice and does not affect
  compiler code generation; case 10 goes from 38 B to GAS's 34 B.
- **Gap to the section 3 simulation (-184 B vs -152 B, -32 B)**: F 17->15 (+4 B),
  G 9->0 (+18 B), H 9->0 (+18 B), I 1->4 (-6 B), plus about -2 B of literal-pool /
  alignment noise: about +32 B; the measured figure is authoritative.
- **W-F dead stack reads**: `flash.c` 4 lines, `system_stm32f4xx.c` 8 lines (two
  groups of 4), `rcc.c` 3 lines; deleted only for low-register `LDR rD, [sp, #k]`
  when rD is not live-out.
- **Labels and pools**: `.Lcf_<from>_<n>` numbers shift as preceding functions
  shrink; tests normalise to `.Lcf_x_\1` and also check the function/label sets;
  `.Llit_*` is normalised and the ON pool word set must be a subset of OFF's.
- **Call site**: `codegen_arm` after `ark_latefold_function` and before
  `ark_cbz_prune_function` (`!fn_user_asm` and `g_config.enable_opt_widthfold`).

### 5.6 Fixtures (`tests/run_widthfold_tests.py`, Unicorn-executable: return value, 512 B SRAM snapshot, sp identical)

- W-A1/A2 positive (`BASE_ARGS`): `(x & 0xF0u) >> 4` `AND r0,r1,#240; LSR r1,r0,#4`
  -> `UBFX r1,r1,#4,#4`; `(x & 0x7FC0u) >> 6` `MOVW r0,#32704; AND r1,r0;
  LSR r0,r1,#6` -> `UBFX r0,r1,#6,#9` (fixture code 116 -> 104 B);
- W-A negative (`BASE_ARGS`): non-contiguous mask `0x50`, misaligned mask `(0x7FC0
  >> 3)` and a value still used after the AND (`x & 0xF0; gv=x; return x>>4`) stay
  byte-identical across three functions;
- W-E positive/negative (`BASE_ARGS`): `while` tail `BNE .L_fe_2; B .L_fe_1` ->
  `BEQ .L_fe_1`; an inline-return `if/else` does not form the three-line shape and
  stays byte-identical;
- W-I positive (`BASE_ARGS`): long `if (p[0]-p[1]==0)` body deletes `CMP r3,#0`
  after `SUB r3,r1,r2`; negative: `LDR r1,[r1]; CMP r1,#0; BEQ` is kept (`LDR` does
  not write flags and is not on the whitelist);
- explicit skips (6, honestly recorded as not naturally reachable): WF-B/C positive
  (natural C emits only 2-operand `AND/ORR`; the corpus 3-operand sites come from
  earlier passes), WF-F positive (natural C does not produce an on-demand dead stack
  read), WF-K positive (natural C `MUL` is 2-operand or the dest is not a source),
  WF-L positive (no `Bcc` directly followed by its own label was produced), and
  WF-D/G/H/M positive (zero corpus hits in the real pass).

## 6. Gates and regression

- `tests/run_widthfold_tests.py ./arkcc.exe` (`make test-widthfold`): **34 passed +
  6 explicit skips (listed above)**; covers the 95-TU three-arm pins, per-unit
  code/text pins, OFF IS OFF, function set, label set (normalised), shape classifier
  with `OTHER=0`, W-A/E/I executable positive/negative fixtures, and a cropped build
  (`-DARKCC_FEATURE_OPT_WIDTHFOLD=0`: `-fopt-widthfold` rejected by name with
  `C3900U`, `-fno-opt-widthfold` still accepted, flag-off `-S` text byte-identical
  to the full build).
- `tests/asm_cases/run_asm_cmp.py --gnu-bin /d/AItools/msys2/msys64/ucrt64/bin`:
  `identical=12 differ=0` (10 cases decoded identically instruction by
  instruction, `SWITCH_CASES` 20 ok, refusals 15 ok; passes after dropping the
  three `ORRS/EORS/BICS` rejection assertions and adding the 16-bit `PUSH/POP`
  encoding parity).
- Full `make OS=Windows_NT ... -j8 test`: **`MAKE_EXIT=0`**, all targets pass (including `run_widthfold_tests.py` 34 passed + 6 skips; the only pre-existing
  FAIL is the `selftest` counterexample, not introduced here; if `-j8` is interrupted
  by the Windows page-file limit, the remaining targets are run serially and
  recorded at the end of this document).
- The 11 uncommitted user WIP tests and untracked files were not touched; S190
  adds/modifies only `src/backend/arm/backend_arm.c`, `include/arkcc_config.h`,
  `include/config.h`, `src/config.c`, `src/main.c`, `Makefile`,
  `tests/run_widthfold_tests.py`, `tests/asm_cases/run_asm_cmp.py`,
  `docs/S190WIDTHFOLD.md`/`.en.md`, `docs/PHICOAL.md`/`.en.md`,
  `docs/DEBT.md`/`.en.md`.
- **Restated conclusion**: -152 B < the 200 B bar; shipped opt-in, off by default per
  pre-registration without relaxing correctness to chase the bar; 14,996 B / armcc
  13,920 B = 1.0773x, **armcc is still not beaten**.
