# S189: Late folds -- load zero-extension merge, dead MOV / copy propagation, zero-index simplification, constant folding, dual-path-safe CBZ re-sweep and empty-B deletion (`-fopt-latefold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S188 `-fopt-epimerge`, the 95 STM32F4 HAL TUs are at **15,280 B** of code
(6,037 instructions; armcc `-O2` baseline 13,920 B, still 1,360 B / 1.0977x away).
This batch looks for new safe function-text peephole channels, combined into one
self-contained text-layer pass `-fopt-latefold` with a fixed stage order, running
after `ark_epimerge_function` and before `ark_cbz_prune_function`:

- **LF-A load zero-extension merge**: adjacent `LDRB rS, <addr>; UXTB rD, rS` becomes
  one `LDRB rD, <addr>`; `LDRH rS, <addr>; UXTH rD, rS` becomes one `LDRH rD, <addr>`.
  Both loads already zero-extend, so the extension only re-masks; rS must be dead
  after the removed extension (or rD==rS, where the extension is simply redundant).
- **LF-B dead register MOV deletion**: delete `MOV rD, rS` (rD!=rS) when rD is not
  live-out and the flags are dead after it.
- **LF-C dead-MOV copy propagation**: inside one basic block, `MOV rD, rS` (flags
  dead) is deleted when every read-only use of rD before rD is rewritten / rS is
  written / block end can use rS without widening and rD is dead at the stop point.
- **LF-D sp zero-offset add**: `ADD rD, sp, #0` becomes `MOV rD, sp`.
- **LF-E zero-index load simplification**:
  - E1: the first use of a block-local `MOV rZ, #0` is `MEM rT, [rB, rZ]` (or
    `[rB, rZ, LSL #k]`) and rZ is dead after that access: delete the MOV and use
    `MEM rT, [rB]`;
  - E2: adjacent `MOV rZ, #0; LSL rI, rZ, #k; MEM rT, [rB, rI]` (rZ dead after LSL,
    rI dead after MEM, flags dead after both MOV and LSL): delete the first two and
    use `MEM rT, [rB]`.
- **LF-F constant folding**: F1 `MOV rZ,#imm; ...; CMP rZ, rX; BEQ/BNE` (first use of
  rZ is that CMP, rZ dead after CMP) -> delete MOV and use `CMP rX, #imm` (BEQ/BNE
  only: Z is symmetric for equality); F2 `MOV/MOVW rZ,#imm; ...; CMP rX, rZ` -> delete
  MOV and use `CMP rX, #imm`; F3 `MOV/MOVW rZ,#imm; ...; ADD/SUB rD, rX, rZ` or
  `AND/ORR/BIC/EOR rD, rZ` -> delete MOV and use the immediate form. Every new
  immediate must be encodable by the target instruction (`thumb_imm12_a` or 16-bit
  0..255, and `ADD/SUB` may use the 0..4095 ADDW/SUBW form), and the saving must be >0.
- **LF-G dual-path-safe CBZ re-sweep**: on the final text after the late folds, fuse
  `CMP rX, #0` + `BEQ/BNE .Llabel` into `CBZ/CBNZ` deleting the CMP, provided that on
  **both successors** of the branch (fall-through and target label) the flags are
  overwritten by a full flag-writing group before any flag read (or a return/call is
  reached), and the conservative region upper bound is <=64 B. This does not reuse
  S188's single-path `cbz_flags_dead` check (which walks only fall-through/unconditional
  B and does not check the branch target path).
- **LF-H empty-B deletion**: delete unconditional `B .Llabel` when the very next live
  line is `.Llabel:`.

## 2. Frozen criteria (before implementation; not changed after reading numbers)

Corpus and arms: 95 TUs, flags `ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist
-fopt-epimerge` = **OFF arm** (S188 ON: 6,037 instructions / 15,280 code bytes /
244,119 text bytes); **ON arm** = OFF + `-fopt-latefold`. Main metric: LE u32
`code_len` at `-c` ARKOBJ2 offset 8..12.

1. **Threshold and role**: ON must save **>=200 B** total code bytes over OFF across
   the 95 TUs; whether or not it passes, the batch ships **opt-in, off by default**
   without changing existing test pins or recommended flag lists. No arm may grow any
   unit's code bytes; the **function set is unchanged** (no deleted/added functions).
   Pre-registered expectation: 15,280 -> about 15,032 B (raw text estimate about 248 B;
   actual numbers from three-arm measurement after alignment/literal-pool reflow).
2. **OFF IS OFF**: without the flag and with `-fno-opt-latefold`, all 95 units are
   byte-identical in `-c` code bytes and `-S` text, and identical to the S188 ON arm
   (6,037 / 15,280 / 244,119); without the flag existing pins are unchanged.
3. **Shapes**: ON-vs-OFF `-S` text changes are limited to these eight rewrite classes
   (in LF-A..LF-H order), untouched lines stay byte-identical, and no function or label
   is added/renamed (LF-G only turns `CMP+BEQ/BNE` into `CBZ/CBNZ`; LF-H only deletes an
   empty B):
   - **LF-A**: `LDRB rS, <addr>` immediately followed by `UXTB rD, rS` (adjacent
     instruction lines; only pseudo-ops such as `.loc` between them, no labels/code):
     if rD==rS delete the `UXTB`; else require rS dead after the `UXTB`, retarget the
     `LDRB` to rD and delete the `UXTB`, with
     `rg_width(old LDRB) + rg_width(UXTB) - rg_width(new LDRB) > 0`. Same for
     `LDRH rS, <addr>` + `UXTH rD, rS` (only UXTB/UXTH, never SXTB/SXTH).
   - **LF-B**: `MOV rD, rS` (both operands registers r0..r15, rD!=rS, exact `MOV`
     without S/condition suffix): delete the line when rD is not in the instruction's
     live-out set and `rg_flags_dead_after(idx)` holds.
   - **LF-C**: `MOV rD, rS` (same form, flags dead after): walk forward in the same
     basic block until rD is written, rS is written, a branch/call, or block end; only
     read-only uses of rD (destination is not rD; not a branch/call/load destination)
     may be changed to read rS, each rewrite must not increase `rg_width`; any use of
     rD as pure destination, load destination, `POP` destination, or any
     unknown/branch/conditional instruction aborts the site; at the stop point rD must
     be dead (not live-out or already dead), at least one use rewritten, then delete
     the MOV.
   - **LF-D**: `ADD rD, sp, #0` (3 operands, second `sp`, third `#0`) becomes
     `MOV rD, sp` when `rg_width(new) < rg_width(old)`.
   - **LF-E**: E1 `MOV rZ, #0` (rZ=r0..r7, no S/condition) with flags dead after, whose
     first occurrence of rZ in the basic block is `LDR/STR/LDRB/STRB/LDRH/STRH rT,
     [rB, rZ]` or `[rB, rZ, LSL #k]` (no write of rZ/label/branch between); rZ dead
     after the access; net saving `rg_width(MOV) + rg_width(old access) - rg_width(new
     access) > 0` -> delete MOV and use `[rB]`. E2 adjacent three instruction lines
     `MOV rZ, #0`, `LSL rI, rZ, #k` (k=1..31), `LDR/STR/LDRB/STRB/LDRH/STRH rT,
     [rB, rI]` (no label/branch/other code between): rZ dead after LSL, rI dead after
     the access, flags dead after both MOV and LSL -> delete the first two and use
     `[rB]`, net saving >0.
   - **LF-F**: F1/F2/F3 all require flags dead after MOV/MOVW, same basic block, no
     label/branch between MOV and consumer, rZ's first use is that consumer, no write
     of rZ in between, rZ dead after the consumer; F1 requires the next instruction to
     be `BEQ/BNE .Llabel`, rX in r0..r7 and uses Z only; every new immediate must be
     encodable by `thumb_imm12_a()` (16-bit 0..255 or 32-bit modified immediate;
     `ADD/SUB` may also use 0..4095 ADDW/SUBW), and
     `rg_width(MOV) + rg_width(old consumer) - rg_width(new consumer) > 0`. F1 allows
     only `BEQ/BNE`; F3 allows only 3-operand `ADD/SUB rD, rX, rZ` and 2-operand logical
     `AND/ORR/BIC/EOR rD, rZ` (rewritten to `rD, rX, #imm` and `rD, rD, #imm`).
   - **LF-G**: `CMP rX, #0` (rX=r0..r7) immediately followed by `BEQ/BNE .Llabel` (same
     function, forward label), `1 <= ninstr`, conservative region upper bound (4 B per
     instruction, 8 B per literal load) <=64 B; on both paths (fall-through and target
     label) a full flag-writing group (`CMP/CMN/TST/TEQ` or `ADDS/SUBS`) must be met
     before any flag read, or a return (`POP-pc`/`BX lr`)/call (`BL`: AAPCS does not
     preserve NZCV, treated as flags dead) ends the path; any other partial flag writer,
     conditional instruction, conditional branch, unknown instruction or step-budget
     overflow declines. Fuse to `CBZ/CBNZ rX, .Llabel` and delete the CMP.
   - **LF-H**: delete unconditional `B .Llabel` (target starts with `.`) iff the next
     non-empty/non-pseudo line is `.Llabel:` (no instruction/other label/data between).
4. **Semantics**: executable fixtures cover positive and negative cases for all eight
   classes (both arms: return value, 512-byte SRAM snapshot, sp identical; all 95 TUs
   compile):
   - LF-A pos: `LDRB r1,[r0]; UXTB r2,r1` / `LDRH r1,[r0]; UXTH r2,r1` merge, value
     unchanged; neg: source still live, SXTB/SXTH not merged;
   - LF-B pos: dead `MOV r3,r2` deleted, value unchanged; neg: r3 used later or flags
     live -> not deleted;
   - LF-C pos: `MOV r4,r1` followed by r1 used only as a CMP/ADD source directly;
     neg: write-destination use, r1 rewritten midway, or widening -> not propagated;
   - LF-D pos: `ADD r1, sp, #0` -> `MOV r1, sp`, sp/value unchanged; neg: `#4` untouched;
   - LF-E pos: `MOV r7,#0; LSL r1,r7,#2; LDR r0,[r5,r1]` -> `LDR r0,[r5]`;
     neg: r1 still live, or MOV flags read -> untouched;
   - LF-F pos: `MOV r6,#65536; ADD r5,r4,r6` -> `ADD r5,r4,#65536` and `MOV r5,#0;
     CMP r5,r7; BEQ` -> `CMP r7,#0; BEQ`; neg: unencodable immediates (5000/32704/4095)
     and live rZ -> untouched;
   - LF-G pos: `CMP r7,#0; BEQ .Lx` fused to CBZ when both paths overwrite flags;
     neg: target path reads flags (`BNE` or ADC) or region >64 B -> untouched;
   - LF-H pos: `B .Lx` next to `.Lx:` deleted; neg: instruction in between -> untouched.
5. **Trimming**: with `-DARKCC_FEATURE_OPT_LATEFOLD=0`, `-fopt-latefold` is rejected
   by name (`C3900U`), `-fno-opt-latefold` is still accepted; a trimmed build without
   the flag is byte-identical to the full build in `-S` and `-c`.

## 3. Pre-implementation quantification (S188 ON `out.s` scan with decoded instruction widths and CFG liveness)

Scanned the S188 ON 95-TU `out.s` (6,037 instructions / 15,280 B) with real Thumb
halfword width decoding plus CFG liveness/flag dataflow:

| Rule | Sites | Notes | Expected |
|---|---:|---|---:|
| LF-A `LDRB+UXTB` | 30 | u04, u10 (`HAL_MPU_ConfigRegion` has 20+), u19, u21, u24, u25, u26, u32, u54, ... | -60 B |
| LF-A `LDRH+UXTH` | 7 | u26 `stm32f4xx_hal_flash_ex.c` OB/FLASH functions (1 more rejected: source still live) | -14 B |
| LF-B dead MOV | 36 | u05 5, u19, u21, u24, u25, u26, u32, u54, u55, ... (3 more with live flags rejected) | -72 B |
| LF-C copy propagation | 8 | u10 2, u19 1, u54 5 (`MOV r4,r0`/`r1,r0`/`r5,r0`/`r7,r1` followed by one read-only use) | -16 B |
| LF-D `ADD sp,#0` | 2 | u00 `MX_GPIO_Init`, u01 `SystemClock_Config` | -4 B |
| LF-E1 direct zero index | 2 | u21 (`MOV r0,#0; LDR r7,[r7,r0,LSL #2]` -> `[r7]`) | -6 B |
| LF-E2 zero shift chain | 2 | u21 `HAL_DMAEx_MultiBufferStart_IT`: two `MOV r7,#0; LSL r1,r7,#2; LDR r0,[r5,r1]` | -8 B |
| LF-F constant folding | 7 | cmp_swap 5 (u19 2, u21 3, imm 0/2/5), cmp_fold 1 (u94 `#0xFFFFFFFF`), alu_fold 1 (u54 `MOV r3,#65536; ADD r5,r4,r3`); 15 other sites rejected (unencodable 5000/32704/4095/511) | -16 B |
| LF-G dual-path-safe CBZ | 23 | u21 20 (post-chainfold `CMP r7,#0; BEQ .Lcf_*`), u19 1, u54 2; 12 more region bound >64 B and 1 target-path flag reader rejected | -46 B |
| LF-H empty B | 3 | u19 `DMA_CheckFifoParam` | -6 B |
| **Total** | | width-model estimates; alignment/literal-pool second-order effects excluded | **about -248 B** |

- Expected: 15,280 -> about 15,032 B (about 1.0799x armcc 13,920 B), still **not above
  armcc**; theoretical margin over the 200 B threshold is about 48 B; actual numbers
  come from the three-arm measurement.
- Candidates excluded on purpose: duplicate literal-pool constants (large u21 pool is
  beyond 1020 B for 16-bit LDR literal; pool splitting cost offsets the gain), high-reg
  renaming (only 2 functions have idle low regs, about 30 B), 3-register ALU to
  2-address (needs complex cross-block recoloring), same-address/same-destination
  duplicate LDR (volatile/MMIO risk, **not deleted**), store-then-load stack forwarding
  (0-2 B gain and cross-instruction proof needed).

## 4. Implementation plan

Add `#if ARKCC_FEATURE_OPT_LATEFOLD` self-contained text pass
`ark_latefold_function(AsmBuffer *b, int from)` in `src/backend/arm/backend_arm.c`,
following S188 `ark_epimerge_function`'s per-function line slice/rebuild. Extend the
shared analysis guard to include `ARKCC_FEATURE_OPT_LATEFOLD` and reuse
`RgLines`/`RFunc`/`rg_analyse`/`rg_width`/`rg_split_ops`/`rg_reg_exact`/`rg_low`/
`rg_branch_kind`/`rg_reads_flags`/`rg_writes_flags_def`/`rg_flags_dead_after`/
`thumb_imm12_a`; S185-S188 guards unchanged.

- Stages are independent `lf_apply_A..H` passes over the current line array; each
  collects edits read-only first, then applies replacements/deletions together. A stage
  with no change reuses the array; if no stage changes anything the function text stays
  byte-identical;
- LF-A/B/D/E/F/H replace/delete single lines; LF-C uses token-level register
  substitution over consumer operand text (only exact rN tokens);
- LF-G builds a dual-successor flag-death BFS on the `rg_analyse` CFG (full writer kills
  a path; flag reads/partial writers/conditionals/unknown decline; block ends follow
  successors; POP-pc/BX/BL end a path);
- No new labels/functions; rewrite the function buffer only when changed.

Config wiring (as S188): `ARKCC_FEATURE_OPT_LATEFOLD` (0 for
`ARKCC_PROFILE_STM32_MIN` or `!ARKCC_FEATURE_SSA_EMIT`, else 1), `enable_opt_latefold`
(default 0), `-fopt-latefold`/`-fno-opt-latefold` (`src/config.c`
`opt-latefold`/`latefold`), `src/main.c` trimmed `C3900U` rejection by name, `Makefile`
`test-latefold` (`tests/run_latefold_tests.py`) in the `test` list; default off.

Call site: in `codegen_arm` text pass chain after `ark_epimerge_function`
(`g_config.enable_opt_latefold && !fn_user_asm`), before `ark_cbz_prune_function`.

## 5. Measured results (to fill in after implementation; criteria in section 2 unchanged)

(to be filled in)

## 6. Gates and regression (to fill in after implementation)

(to be filled in)
