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

(to be filled in)

## 6. Gates and regression

(to be filled in)
