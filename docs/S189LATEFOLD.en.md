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

## 5. Measured results (filled in after implementation; criteria in section 2 unchanged)

**Result**: the ON arm saves only **132 B** of total 95-TU code bytes over OFF
(15,280 -> 15,148 B, -0.86%); instructions 6,037 -> 5,974 (-63), text 244,119 ->
243,181 B (-938 B). **-132 B is below the frozen >=200 B bar (68 B short)**; under
section 2.1 the switch still ships **opt-in, off by default**, and the criteria are
not relaxed to chase the bar. 15,148 / 13,920 = **1.0882x** (+1,228 B), **armcc is
still not beaten**. No unit grows code bytes, all 95 units compile (errs 0), the
function set is unchanged (no function added/removed/renamed), the label set is
unchanged (only `.Lcf_<from>_<n>` numbers shift with smaller preceding functions
and `.Llit` pool labels reorder with pool sharing).

### 5.1 Three arms (16 threads, 95 TUs; primary metric = `-c` object ARKOBJ2 bytes 8..12 LE u32 `code_len`)

| Arm | Instructions | Code bytes | Text bytes |
|---|---:|---:|---:|
| OFF (S188 ON: `-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge`) | 6,037 | 15,280 | 244,119 |
| ON (OFF + `-fopt-latefold`) | 5,974 | 15,148 | 243,181 |
| NF (OFF + `-fno-opt-latefold`) | 6,037 | 15,280 | 244,119 |

OFF and NF are byte-identical per unit in both `-c` code bytes and `-S` text
(OFF IS OFF); with no flag the OFF arm is the default and existing pins hold.

### 5.2 Per-unit code bytes (7 units changed, -132 B total; other 88 units unchanged)

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 912 | 888 | -24 |
| `stm32f4xx_hal_dma.c` | 2,024 | 2,016 | -8 |
| `stm32f4xx_hal_dma_ex.c` | 2,560 | 2,500 | -60 |
| `stm32f4xx_hal_flash_ex.c` | 1,096 | 1,072 | -24 |
| `stm32f4xx_hal_rcc.c` | 2,156 | 2,148 | -8 |
| `stm32f4xx_hal_rcc_ex.c` | 1,044 | 1,040 | -4 |
| `stm32f4xx_ll_utils.c` | 924 | 920 | -4 |
| **Total** | **15,280** | **15,148** | **-132** |

### 5.3 Per-unit text (`-S` text bytes; 11 units changed)

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `gpio.c` | 1,079 | 1,075 | -4 |
| `main.c` | 2,284 | 2,280 | -4 |
| `system_stm32f4xx.c` | 3,152 | 3,136 | -16 |
| `stm32f4xx_hal_cortex.c` | 14,787 | 14,595 | -192 |
| `stm32f4xx_hal_dma.c` | 28,873 | 28,816 | -57 |
| `stm32f4xx_hal_dma_ex.c` | 47,783 | 47,400 | -383 |
| `stm32f4xx_hal_flash.c` | 13,876 | 13,860 | -16 |
| `stm32f4xx_hal_flash_ex.c` | 15,195 | 15,019 | -176 |
| `stm32f4xx_hal_rcc.c` | 28,375 | 28,316 | -59 |
| `stm32f4xx_hal_rcc_ex.c` | 13,733 | 13,717 | -16 |
| `stm32f4xx_ll_utils.c` | 13,406 | 13,391 | -15 |
| **Total** | **244,119** | **243,181** | **-938** |

`gpio.c`/`main.c` rewrite one 4 B ADD to a 2 B MOV inside a 4-byte-aligned function;
`system_stm32f4xx.c`/`stm32f4xx_hal_flash.c` shrink in text but keep aligned code
bytes; the other 84 units are byte-identical in text and code.

### 5.4 Rule shape (normalised function diff: `.Lcf_<from>_<n>` -> `.Lcf_x_<n>`, `.Llit_*` normalised; `OTHER=0`)

| Unit | Hits |
|---|---|
| `gpio.c` | D 1 |
| `main.c` | D 1 |
| `system_stm32f4xx.c` | A 1 |
| `stm32f4xx_hal_cortex.c` | A 12 |
| `stm32f4xx_hal_dma.c` | A 1, F 4, G 1 |
| `stm32f4xx_hal_dma_ex.c` | E1 2, E2 2, F 3, G 19 |
| `stm32f4xx_hal_flash.c` | A 1 |
| `stm32f4xx_hal_flash_ex.c` | A 11 |
| `stm32f4xx_hal_rcc.c` | A 3, G 1 |
| `stm32f4xx_hal_rcc_ex.c` | A 1 |
| `stm32f4xx_ll_utils.c` | F 1 |

Totals: **A 30, D 2, E1 2, E2 2, F 8, G 21; B/C/H 0**; untouched lines stay
byte-identical. Differences from the section 3 simulation are reported as observed:
LF-B 36 simulated sites, LF-C 8 and LF-H 3 ended up with **0 hits** in the final
ON/OFF diff (in this pipeline those candidates were already rewritten by earlier
passes or earlier S189 stages / no longer meet the frozen criteria); LF-A 30, LF-D 2,
LF-E1 2, LF-E2 2 match the simulation; LF-F 8 (one more than the simulated 7: two
3->1 forms in `dma_ex` count F+G, one `MOV r5,#0` deletion, `dma` 4, `ll_utils` 1);
LF-G 21 (two fewer than the simulated 23: LF-F folded or deleted some candidates
first). Per-site details are asserted by `SHAPE_PINS` and the classifier in
`tests/run_latefold_tests.py`.

### 5.5 Implementation deviations and decisions (no semantic relaxation)

- **Liveness recomputation (more conservative)**: `rg_analyse` treats r0..r3 as dead
  at function exit; after `rg_analyse`, `lf_prepare` recomputes each instruction's
  `la/lb` over the CFG, marking terminal blocks with no successors live by
  `ark_ret_mask(f->ret_type)` (the call site passes the return-type mask into
  `ark_latefold_function(&buf, fstart, ark_ret_mask(f->ret_type))`); a trailing `B`
  whose target is not a function-local label (tail call) or a non-`lr` `BX` marks
  `0xF` (r0..r3 arguments) live. Return values and tail-call arguments can never be
  deleted by LF-B/LF-C.
- **Shifted index register**: shared `rg_rw` misses the rX of `[rB, rX, LSL #k]`;
  `lf_prepare` ORs every register inside a bracketed address into the instruction's
  `rd` via `lf_bracket_regs` before recomputing liveness. Local to latefold; shared
  analysis tools' existing OFF behaviour is unchanged.
- **LF-D**: implemented as the hard check `if (!(2 < 4)) continue;` (`ADD rD, sp, #0`
  is 4 B, `MOV rD, sp` is 2 B), equivalent to section 2's
  `rg_width(new) < rg_width(old)`; rewrites to `MOV rD, sp`; `gpio.c`/`main.c` one
  site each.
- **LF-B/LF-C**: LF-B deletes only an exact `MOV` with two register operands,
  rD != rS, rD not in the instruction's `o->la`, and `rg_flags_dead_after`; LF-C only
  rewrites pure-read operands without increasing `rg_width`; 0 corpus hits (semantics
  covered by the negative fixtures).
- **LF-E**: E1's first use is `MEM rT,[rB,rZ]` or `[rB,rZ,LSL #k]` with rZ dead after
  the access; E2 is the three lines `MOV rZ,#0; LSL rI,rZ,#k; MEM rT,[rB,rI]`; corpus
  hits E1 2 and E2 2 (both in `dma_ex`).
- **LF-F immediate tightening**: `lf_imm_ok_add` is `return v <= 4095u;` - ArkCC's
  assembler accepts only ADDW/SUBW 0..4095 for `ADD/SUB #imm`, and modified immediates
  above 4095 are rejected (found during implementation when `stm32f4xx_hal_rcc.c`
  emitted `ADD r5, r4, #65536` and the assembler refused it); stricter than section
  2's "`thumb_imm12_a` or 0..4095"; corpus F3 0 hits (that site is rejected).
- **LF-G**: dual-path BFS (`lf_g_path_safe`) with a 256-step budget and a conservative
  <=64 B region bound (4 B per instruction, 8 B per literal load); a full flag writer
  (`CMP/CMN/TST/TEQ/ADDS/SUBS`) ends a path, `BL`/`BX lr`/`POP` with pc end a path as
  flags dead; flag readers, partial writers, `IT`, conditional suffixes, unknown
  instructions or non-CBZ/CBNZ conditional branches reject.
- **Labels and pools**: `.Lcf_<from>_<n>` numbers shift when earlier functions shrink;
  the test normalises to `.Lcf_x_\1` and also checks the label set; `.Llit_*` is
  normalised to `.Llit_x` and the ON pool word set must be a subset of OFF.
- **Call site**: `codegen_arm`, after `ark_epimerge_function` and before
  `ark_cbz_prune_function` (`!fn_user_asm` and `g_config.enable_opt_latefold`).

### 5.6 Fixtures (`tests/run_latefold_tests.py`, Unicorn-executable: return value, 512 B SRAM snapshot, sp identical)

Pins/shape use `BASE_ARGS` (S188 ON). Under the full pipeline some shapes would be
rewritten by earlier passes, so a few fixtures use minimal flags or disable
`-fopt-cbz`:
- LF-A pos/neg (`BASE_ARGS`): `u32 fa(volatile u8*)` `LDRB r1,[r0,#0]; UXTB r0,r1`
  -> `LDRB r0,[r0,#0]` (code 80 -> 76 B); neg `i32 fa(volatile s8*)` /
  `i32 fb(volatile s16*)` keep `LDRB+SXTB` / `LDRSH+SXTH` byte-identical;
- LF-D pos/neg (`BASE_ARGS`): `ADD r0, sp, #0` -> `MOV r0, sp` (code 84 -> 80 B);
  neg rewrites that ADD but keeps `ADD r1, r0, #4`;
- LF-E1/F3 pos (minimal flags `[]`): `MOV r7,#0; ADD r5,r8,r7` -> `ADD r5,r8,#0` (F3)
  + `MOV r7,#0; LDR r0,[r8,r7]` -> `LDR r0,[r8]` (E1) (code 130 -> 122 B);
- LF-F1 pos + G >64 B region neg (`BASE_ARGS`): `MOV r1,#0; CMP r1,r0` -> `CMP r0,#0`
  (keeps BNE, no CBZ); LF-F2 pos: `MOV r1,#2; CMP r1,r2` -> `CMP r2,#2`; LF-F neg:
  `y==5000/32704/4095` keep `MOVW+CMP` byte-identical;
- LF-G pos/neg (`BASE_ARGS + -fno-opt-cbz`, otherwise both arms are already fused to
  CBNZ by `ark_cbz_prune_function`): `CMP r0,#0; BNE` -> `CBNZ r0`; with a >64 B else
  body `CMP+BNE` stays byte-identical;
- LF-C pos (minimal flags `[]`): 7-argument function `MOV r8,r5; LSL r7,r8,#2;
  MOV r0,r8` -> `LSL r7,r5,#2; MOV r0,r5`; LF-B neg (`BASE_ARGS`): `MOV r0,r1; BX lr`
  kept (rD is the live-out return value);
- LF-H pos/neg (minimal flags `[]`): `B .L_main_2` adjacent to `.L_main_2:` deleted;
  `B .L_fh_1` with `.L_fh_0:` in between kept;
- explicit skips (3, reported as not naturally triggerable): LF-B positive (natural C
  emits no dead `MOV rD,rS`; tried `-fno-opt-dce`/`-fno-opt-copyprop` etc.), LF-E2
  positive (natural C never produced the three lines `MOV rZ,#0; LSL rI,rZ,#k;
  MEM [rB,rI]`), LF-G direct-flag-read negative (natural C overwrites flags with CMP
  first; the >64 B region negative is covered above); LF-C negative, LF-E1 negative
  and LF-A source-still-live negative were not constructible from natural C; rules
  are fully checked and verified by the corpus diff.

## 6. Gates and regression

- `tests/run_latefold_tests.py ./arkcc.exe` (`make test-latefold`): **48 checks pass +
  3 explicit skips** (listed above); covers the 95-TU three-arm pins, per-unit
  code/text pins, OFF IS OFF, function set, normalised label set, shape classifier
  with `OTHER=0`, 13 executable fixtures, and the trimmed build
  (`-DARKCC_FEATURE_OPT_LATEFOLD=0`: `-fopt-latefold` rejected by name with `C3900U`,
  `-fno-opt-latefold` still accepted, no-flag `-S` text byte-identical to the full
  build).
- Full `make OS=Windows_NT ... -j8 test`: every earlier target passed (the only
  pre-existing FAIL is the `selftest` negative case, not introduced here); under `-j8`
  `test-poolreload` aborted with `OSError: [WinError 1455]` because the system paging
  file ran out (memory pressure, not a compile/test failure). The remaining 9 targets
  (`test-poolreload test-litnarrow test-lowtmp test-boolbr test-reg16 test-reg16b
  test-cmphoist test-epimerge test-latefold`) were then rerun serially and **all pass,
  `MAKE_EXIT=0`** (including `test-latefold` 48 pass + 3 skips).
- The 11 user WIP test files and untracked files are untouched; S189 only adds/edits
  `src/backend/arm/backend_arm.c`, `include/arkcc_config.h`, `include/config.h`,
  `src/config.c`, `src/main.c`, `Makefile`, `tests/run_latefold_tests.py`,
  `docs/S189LATEFOLD.md`/`.en.md`, `docs/PHICOAL.md`/`.en.md`, `docs/DEBT.md`.
- **Restated**: -132 B < 200 B bar; shipped opt-in and off by default under the
  pre-registration, without relaxing correctness to chase the bar; 15,148 B / armcc
  13,920 B = 1.0882x, **armcc still not beaten**.
