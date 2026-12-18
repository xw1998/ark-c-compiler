# S192: Slim folding -- self-copy deletion, CMP #0 -> CBZ/CBNZ, zero literal-pool elimination, whole-function high-register rename, PUSH/POP trimming, dead stack frame deletion (`-fopt-slimfold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S191 `-fopt-bytefold`, the 95 STM32F4 HAL TUs are at **14,900 B** of code
(5,878 instructions; armcc `-O2` baseline 13,920 B, 980 B / 1.0704x away). Per the
user's instruction this batch **first deletes the `MOV rX,rX` self-copies left by
S191, then stacks several new function-text-layer channels**, combined into one
self-contained text-layer pass `-fopt-slimfold` running in a fixed stage order
(after `ark_bytefold_function` and before `ark_cbz_prune_function`), with six
stages:

- **R1 self-copy deletion**: `MOV rX, rX` (unconditional, no S, rX in r0..r12; low
  register 2 B / high register 4 B) -> delete the line. Thumb `MOV <reg>` (T1/T2)
  never writes flags. The corpus hits the 5 leftover 2 B self-copies from S191
  (`cortex` `HAL_NVIC_GetPriority` 1, `rcc` `HAL_RCC_GetSysClockFreq` 4).
- **R2 CMP #0 branch -> CBZ/CBNZ**: `CMP rX, #0; BEQ/BNE .L` (the two instructions
  are adjacent in the function instruction sequence; only labels/pseudos allowed
  between; rX in r0..r7 low registers; `#0`/`#0x0`), requiring:
  - flags are dead on both successor paths (same two-path safety check as the S189 G
    rule `lf_g_path_safe`: a full flag writer along the path kills flags, a flag
    reader or unanalyzable instruction refuses, branches propagate over the CFG);
  - the target label is forward and the CBZ offset **computed with the real Thumb
    widths** is within this assembler's 16-bit CBZ/CBNZ forward range **0..62 B**
    (even; 62 B is the assembler's error limit);
  - not inside an existing IT block (neither CMP nor the branch is covered by IT).
  Rewrite: delete `CMP`, `BEQ -> CBZ`, `BNE -> CBNZ` (CBZ/CBNZ reads and writes no
  flags; the CMP Z bit equals rX==0; with dead flags the CMP can be removed). Each
  site 4 B -> 2 B.
- **R3 zero literal-pool elimination**: for each literal-pool entry
  `.Llit_ps_N: .word 0x00000000` (value exactly 0), if every reference to it is a
  `LDR rD, .Llit_ps_N` (or `LDR.W`) inside the same unit:
  - reference register low r0..r7 and flags dead at the site -> rewrite to
    `MOV rD, #0` (2 B; MOVS writes flags, hence dead flags required);
  - other low register (flags live) -> `MOV.W rD, #0` (4 B; T2 MOV writes no flags);
  - high register r8..r12 -> `MOVW rD, #0` (4 B; no flags, same width as `LDR.W`).
  Apply only when `reference width delta - 4 B pool word <= 0`; after applying,
  delete the `.Llit_ps_N:` and `.word` two lines (remaining pool entries keep their
  order; `.align 4` is laid out by the assembler around the remaining pool).
  The corpus has 9 zero pool words and 16 reference sites (`hal`/`dma`/`flash_ex`/
  `rcc` x3/`rcc_ex`/`ll_utils` x2).
- **R4 whole-function high-register rename**: for a single high register H in
  {r8..r12} actively used in the function body (instruction operands, excluding
  PUSH/POP lists), find a low register L in {r2..r7} that is **completely
  unreferenced** in the body (prefer callee-saved r4..r7; if only r2/r3 is
  available, require that H is not live at **any BL/BLX** in the function, i.e. H's
  value does not cross a call -- save-live check). H must appear in both the unique
  entry `PUSH` and the exit `POP` (with pc) lists; matched by PUSH/POP list.
  - If L is already in the PUSH/POP list: PUSH/POP is **left untouched** (stack
    frame size/offsets unchanged; H is still saved/restored but no longer used);
  - otherwise replace H in place with L in the PUSH/POP lists (register count
    unchanged, stack frame size and `[sp,#N]` offsets unchanged; if PUSH/POP width
    drops 4 B -> 2 B that is a natural bonus).
  Rewrite: rename every H operand in the function body to L (including conditional
  instruction operands and `[rX,#off]` base registers; labels and `#imm` untouched).
  Down-coloring only; function set and label set unchanged. At most one high
  register renamed per hit function (the one with the largest byte count whose L is
  safe). Corpus: 7 functions.
- **R5 PUSH/POP unused high-register trimming (low-register fill)**: the function
  has a unique entry `PUSH` (first instruction) and a unique exit `POP {..., pc}`
  (last instruction), with matching register lists (lr <-> pc). If a high register
  H in {r8..r12} in the PUSH list is **completely unreferenced** in the body
  (excluding PUSH/POP): replace H in place with a low placeholder L (prefer r4..r7
  not in the list, then r2/r3 not in the list), keeping the **register count
  unchanged** (stack frame size, 8 B call alignment and `[sp,#N]` offsets fully
  unchanged); apply only when the replacement actually narrows PUSH/POP (original
  list has a high register, new list all low + lr/pc, 4 B -> 2 B). The placeholder
  is saved at entry and restored at exit (r4..r7 callee-saved, r2/r3 caller-saved;
  neither affects the body's existing semantics since the body does not reference
  the placeholder, and saving/restoring it simply restores the original value at
  exit). Corpus: 10 functions.
- **R6 dead stack frame deletion / alignment fill**: the function has a unique entry
  `PUSH` (optional) immediately followed by `SUB sp, sp, #N` (N a decimal
  immediate) and, immediately before the exit `POP {..., pc}` at the end, a
  matching `ADD sp, sp, #N`; the body has **no other sp reference** (no operand of
  any other instruction mentions sp) and **no other exit** (no second
  `POP {...,pc}` / `BX` / `BLX lr`):
  - N is a multiple of 8: delete the SUB and ADD lines directly (stack frame stays
    a multiple of 8, alignment unchanged; no `[sp]` access so offsets are moot);
  - N % 8 == 4: add `N/4` low callee-saved registers (r4..r7) **not already in the
    list** as placeholders to the 16-bit PUSH/POP lists (PUSH keeps lr, POP keeps
    pc), then delete the SUB and ADD lines. The new frame total = original PUSH
    bytes + N, identical to before (8 B alignment unchanged, no [sp] access).
    Example: `PUSH {lr}; SUB sp,#4; ...; ADD sp,#4; POP {pc}` -> `PUSH {r4, lr}; ...;
    POP {r4, pc}` (each PUSH/POP still 2 B, net saving 2 SUB/ADD = 4 B).
  Corpus hits 5 functions (`cortex` 3 Cortex wrapper functions, `flash`
  `HAL_FLASH_IRQHandler`, `system` `SystemCoreClockUpdate`).

## 2. Frozen criteria (before implementation; not changed after reading numbers)

Corpus and arms: 95 TUs, S191 ON full flags (`ASM_ARM + COMMON + BASE + COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold`) are the
**OFF arm** (5,878 instructions / 14,900 code bytes); the **ON arm** = OFF arm +
`-fopt-slimfold`. The primary metric is the LE u32 `code_len` at offset 8..12 of the
`ARKOBJ2` header of the `-c` function object.

1. **Threshold and positioning**: ON must save **>=200 B** of total 95-TU code bytes
   over OFF to pass the threshold; regardless, this batch is delivered **opt-in, off
   by default** per existing convention, without changing existing test pins or the
   recommended-flag list. No arm may show code-byte growth in any unit; the
   **function set is unchanged** (no functions deleted, added or renamed); the
   **label set is unchanged** (rewrites add/rename no labels; earlier functions
   shrinking only shifts `.Lcf_` numbering, checked with the existing normalization).
   Pre-registered expectation: 95-TU code bytes 14,900 -> about **14,684 B** (the
   combined text-layer simulation saves 216 B; the actual three-arm measurement
   after alignment and literal-pool reordering prevails); 14,684 / 13,920 = about
   **1.0549x**, **still not beating armcc** (about 764 B short). If the measurement
   is <200 B, record the missed threshold honestly and do not relax criteria to pad
   the number; if the measurement differs from the simulation, fill in the actual
   result and explain.
2. **OFF IS OFF**: without the flag and with `-fno-opt-slimfold`, the 95-unit `-c`
   code bytes and `-S` text are byte-for-byte identical per unit, and identical to
   the S191 ON arm (5,878 / 14,900 / 241,325); existing pins without the flag stay
   unchanged.
3. **Shapes**: ON vs OFF `-S` text changes may only be the following six rewrite
   classes (in R1->R6 order); unmatched lines are preserved byte-for-byte; no
   functions or labels are added or renamed:
   - **R1**: `MOV rX, rX` (unconditional, no S, r0..r12) -> delete the line;
   - **R2**: adjacent `CMP rX, #0; BEQ/BNE .L` (rX r0..r7, not inside an IT block,
     flags dead on both paths, real-width forward offset 0..62 B even) -> delete
     CMP, branch becomes `CBZ`/`CBNZ`;
   - **R3**: `.Llit_ps_N: .word 0x00000000` whose every reference is a single-
     register `LDR(/.W)`, rewritten by reference register high/low and flags
     liveness to `MOV rD,#0` / `MOV.W rD,#0` / `MOVW rD,#0`, and when
     "reference delta - 4 B <= 0" the pool label and `.word` two lines are deleted;
   - **R4**: whole-function high register H -> unreferenced low register L (H in
     PUSH/POP lists, L in r2..r7; when L is r2/r3, H must not be live across BL; if
     L is already in PUSH/POP the lists stay untouched, otherwise H is replaced in
     place), every H operand in the body renamed to L;
   - **R5**: unused high register H in {r8..r12} in the unique PUSH/POP pair
     replaced in place with a low placeholder not in the list (count kept), applied
     only when 4 B -> 2 B;
   - **R6**: unique `SUB sp,sp,#N`/`ADD sp,sp,#N` with no other sp reference and no
     other exit -> delete both lines (N%8==0), or add N/4 r4..r7 placeholders to
     PUSH/POP and delete both lines (N%8==4).
4. **Semantics**: executable fixtures cover positive and negative cases for every
   rule (return values, 512-byte SRAM snapshot and sp equal between arms; all 95
   TUs compile):
   - R1 positive: a `MOV rX,rX` (e.g. after copy/rename) is deleted and the return
     value is identical; negative: `MOV rX,rY` (rX!=rY), `MOVS` self-copy (writes
     flags, does not match) -> byte-for-byte unchanged;
   - R2 positive: `CMP rX,#0; BEQ/BNE` (flags dead on both paths, forward <=62 B) ->
     CBZ/CBNZ, branch result and return value identical; negative: flags still read
     after the branch, target beyond 62 B, CMP #1, rX high register, inside an IT
     block -> byte-for-byte unchanged;
   - R3 positive: zero constant loaded through the pool (low register with flags
     dead / high register) -> MOV/MOV.W/MOVW, value identical; negative: pool value
     non-zero, reference used in compare/address, or pool value referenced more than
     twice so the delta >4 B -> unchanged;
   - R4 positive: body uses a high register while some low register is unused in
     the whole function and H is in PUSH/POP -> renamed, return value/SRAM/sp
     identical; negative: all low registers referenced, H not in PUSH/POP, H live
     across BL with only caller-saved low register available -> unchanged;
   - R5 positive: PUSH/POP contains an unused high register -> low placeholder
     replacement makes PUSH/POP 2 B, behavior identical (including `[sp,#N]`
     offsets); negative: high register referenced in the body, PUSH/POP not paired,
     replacement does not narrow -> unchanged;
   - R6 positive: `PUSH {lr}; SUB sp,#4; BL ...; ADD sp,#4; POP {pc}` and a
     multiple-of-8 dead stack frame are deleted, return value/SRAM/sp identical;
     negative: body has `[sp,#N]` access, has a second exit, `ADD rX,sp,#N`
     references sp -> unchanged.
5. **Trimming**: with `-DARKCC_FEATURE_OPT_SLIMFOLD=0`, `-fopt-slimfold` is rejected
   by name (`C3900U`) while `-fno-opt-slimfold` is still accepted; the trimmed build
   without the flag produces `-S`/`-c` byte-identical to the full build.

## 3. Pre-implementation quantification (S191 ON product text + real Thumb width decoding + CFG liveness/flags dataflow, text rewritten and re-assembled)

On the S191 ON 95-unit `.s` (5,878 instructions / 14,900 B), each rule is simulated
and re-assembled:

| Rule | Hits | Standalone measured delta | Notes |
|---|---:|---:|---|
| R1 self-copy deletion | 5 sites | -8 B | `cortex` 1 `MOV r0,r0` (`HAL_NVIC_GetPriority`), `rcc` 4 (`HAL_RCC_GetSysClockFreq` r0/r1 x2 each); gross -10 B, 1 site absorbed by function alignment |
| R2 CMP#0 -> CBZ/CBNZ | 5 sites | -8 B | `dma` `HAL_DMA_IRQHandler` 1 (36 B), `dma` `DMA_CheckFifoParam` 1 (42 B), `rcc` `HAL_RCC_OscConfig` 2 (40/56 B), `rcc` `HAL_RCC_MCOConfig` 1 (56 B); limited by this assembler's CBZ 0..62 B range, 7 out-of-range sites excluded |
| R3 zero literal-pool elimination | 9 words / 16 refs | -36 B | zero pool word distribution: `hal` 1, `dma` 1, `flash_ex` 1, `rcc` 3 (`.Llit_ps_11/18/19`), `rcc_ex` 1, `ll_utils` 2 (`.Llit_ps_7/13`); reference sites 2 B->2 B or 4 B->4 B, savings come from deleting pool words |
| R4 whole-function high-register rename | 7 functions | -100 B | `dma` `HAL_DMA_IRQHandler` r8->r3, `flash` `HAL_FLASH_IRQHandler` r8->r7, `gpio` `HAL_GPIO_Init` r8->r5, `pwr_ex` `HAL_PWREx_ControlVoltageScaling` r8->r3, `rcc` `HAL_RCC_OscConfig` r9->r3, `ll_utils` `LL_mDelay` r8->r4, `ll_utils` `UTILS_EnablePLLAndSwitchSystem` r8->r6; `rcc` `HAL_RCC_MCOConfig` r8 excluded (live across BL with only r3 free; candidates 8 -> safe 7) |
| R5 PUSH/POP high-register trimming | 10 functions | -40 B | `cortex` `NVIC_DecodePriority`, `dma_ex` `HAL_DMAEx_MultiBufferStart`, `exti` `HAL_EXTI_SetConfigLine`/`HAL_EXTI_ClearConfigLine`, `flash` `HAL_FLASH_Program_IT`, `flash_ex` `HAL_FLASHEx_OBGetConfig`/`FLASH_OB_UserConfig`, `ll_utils` `LL_RCC_PLL_ConfigDomain_SYS`/`LL_PLL_ConfigSystemClock_HSI`, `system` `SystemCoreClockUpdate` (one unused high register each, 4 B->2 B x2 lines) |
| R6 dead stack frame deletion | 5 functions | -20 B | `cortex` `HAL_SYSTICK_Config`/`HAL_NVIC_GetPendingIRQ`/`HAL_NVIC_GetActive` (N=4, `PUSH {lr}`->`PUSH {r4,lr}` equivalent rewrite, -4 each), `flash` `HAL_FLASH_IRQHandler` (N=64 direct delete, -4), `system` `SystemCoreClockUpdate` (N=40 direct delete, -4); `rcc` `HAL_RCC_MCOConfig` excluded because `ADD r7,sp,#24` references sp |
| **Total (combined simulation, re-assembled)** | | **-216 B** | standalone sum -212 B, combined alignment/pool reordering earns another 4 B; 0 assembly failures, no unit grows |

- Combined simulated per-unit code bytes (12 units change, -216 B total; other 83
  units unchanged):
  `hal` 576->572 (-4), `cortex` 876->860 (-16), `dma` 2,000->1,980 (-20),
  `dma_ex` 2,492->2,488 (-4), `exti` 588->580 (-8), `flash` 936->924 (-12),
  `flash_ex` 1,072->1,060 (-12), `gpio` 1,036->980 (-56), `pwr_ex` 364->356 (-8),
  `rcc` 2,104->2,076 (-28), `rcc_ex` 1,028->1,024 (-4), `ll_utils` 836->800 (-36),
  `system_stm32f4xx` 248->240 (-8).
- Simulated combined instruction count 5,878->5,858 (-20: R2 deletes 5 CMP, R1
  deletes 5 MOV, R6 deletes 10 SUB/ADD).
- Pre-registered expectation: 95-TU code bytes about 14,900 -> about 14,684 B
  (1.0549x armcc), **still not beating armcc 13,920 B**; **above the 200 B
  threshold**.
- Candidates evaluated and left out of this batch (to avoid re-exploring): 4 B
  logic/shift immediate has no Thumb-1 encoding; 22 UBFX -> shift do not narrow;
  9 small-immediate MOVW are all flags-live (no 2 B form); MOVW repeated-constant
  pooling / local literal-pool relocation (about 18-26 B, low gain and complex
  pool reachability/relocation); block-level high-register rename (overlaps with R4
  whole-function rename, which already covers renamable regions); MOV copies /
  repeated stack-slot loads (mostly ABI arguments or volatile peripheral reads,
  cannot be deleted); unreachable blocks 0 B; tail-call rewrite about 6 B.

## 4. Implementation plan

Add in `src/backend/arm/backend_arm.c` a new self-contained text-layer pass
`#if ARKCC_FEATURE_OPT_SLIMFOLD` `ark_slimfold_function(AsmBuffer *b, int from,
unsigned retmask)`, mirroring the function-line slicing/rebuild structure of
`ark_bytefold_function`/`lf_prepare`/`lf_apply_stage`/`lf_finish`/`lf_retext` and
reusing shared analysis utilities `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_target_label`/
`rg_reads_flags`/`rg_writes_flags_def`/`rg_flags_dead_after`; extend both shared
guards (`#if`) with `ARKCC_FEATURE_OPT_SLIMFOLD`. Six stages run in fixed R1->R6
order; each stage analyzes the current line array, collects rewrites/deletions and
applies them together; when a stage needs liveness/flags it rebuilds the analysis
(`lf_prepare`) from the current lines; if no stage changes anything, the function
text stays byte-for-byte identical.

- R1 is a single-line pattern: parse `MOV rX, rX` (unconditional, no S, r0..r12)
  and delete.
- R2 matches adjacent `CMP rX,#0` + `BEQ/BNE .L`, reuses `lf_g_path_safe` for the
  two-path check, computes the real forward offset with `rg_width` (0..62 B even),
  and checks that the site is not inside an existing IT block.
- R3 collects `.Llit_ps_N: .word 0x00000000` (or `.word 0`) and its reference lines
  from the current function text, chooses 2 B MOV vs 4 B MOV.W/MOVW via
  `rg_flags_dead_after`, and deletes the pool lines when the delta condition holds.
- R4/R5/R6 use the `RFunc` instruction sequence and register-set statistics (PUSH/POP
  parsing, body reference sets, BL/BLX liveness from `rg_analyse` live-out) and
  frame-instruction parsing; R4 must verify L is completely unreferenced in the body
  (all operands, excluding PUSH/POP), H is in the PUSH/POP lists, and when L is
  r2/r3 that H is not live at any BL/BLX; R5/R6 must verify PUSH/POP pairing, a
  unique exit, and no other sp reference or exit.
- Config wiring (following S190/S191): `ARKCC_FEATURE_OPT_SLIMFOLD` (0 when
  `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT`, else 1),
  `enable_opt_slimfold` (default 0), `-fopt-slimfold`/`-fno-opt-slimfold`,
  `src/main.c` trimmed `C3900U` rejection by name, `Makefile` `test-slimfold`
  (`tests/run_slimfold_tests.py`) added to the `test` list; default off. Call point:
  in the `codegen_arm` text pass chain after `ark_bytefold_function` and before
  `ark_cbz_prune_function` (`g_config.enable_opt_slimfold && !fn_user_asm`).
- Assembler: no assembler change is expected for this batch; if implementation
  finds a gate is needed, follow the S190/S191 approach, update
  `tests/asm_cases/run_asm_cmp.py`, and record it truthfully.

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

95-TU three-arm measurement (OFF arm = S191 ON full flags):

| Arm | Instructions | Code bytes | -S text bytes |
|---|---:|---:|---:|
| OFF (no `-fopt-slimfold`) | 5,878 | 14,900 | 241,325 |
| `-fno-opt-slimfold` | 5,878 | 14,900 | 241,325 |
| ON (`-fopt-slimfold`) | **5,861** | **14,732** | **241,058** |
| Delta | -17 | **-168 B (-1.13%)** | -267 |

- **OFF IS OFF**: `-fno-opt-slimfold` matches OFF byte-for-byte on all 95 units in
  `-c` code bytes and `-S` text; OFF matches the S191 ON pin (5,878 / 14,900 /
  241,325).
- Instruction check: 5,878 - 5 (R1 removed MOV) - 2 (R2 removed CMP) - 10 (R6
  removed SUB/ADD) = 5,861; R4/R5 only change register widths, not instruction count.
- **Bar**: net saving **168 B < 200 B**, **below the frozen bar by 32 B**; no extra
  rules were added and no criterion was relaxed; per the pre-registration it stays
  **opt-in, off by default, not in the recommended list**.
- **Against armcc**: 14,732 / 13,920 = **1.0583x** (+812 B), **armcc's 13,920 B is
  still not beaten**.

Per-unit code-byte changes (10 units drop, total -168 B; the other 85 units are
byte-identical; no unit grows):

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 876 | 860 | -16 |
| `stm32f4xx_hal_dma_ex.c` | 2,492 | 2,488 | -4 |
| `stm32f4xx_hal_exti.c` | 588 | 580 | -8 |
| `stm32f4xx_hal_flash.c` | 936 | 924 | -12 |
| `stm32f4xx_hal_flash_ex.c` | 1,072 | 1,064 | -8 |
| `stm32f4xx_hal_gpio.c` | 1,036 | 980 | -56 |
| `stm32f4xx_hal_pwr_ex.c` | 364 | 356 | -8 |
| `stm32f4xx_hal_rcc.c` | 2,104 | 2,088 | -16 |
| `stm32f4xx_ll_utils.c` | 836 | 804 | -32 |
| `system_stm32f4xx.c` | 248 | 240 | -8 |

Ten units change text (content change; `dma_ex`/`exti`/`flash_ex`/`gpio`/`pwr_ex`/
`ll_utils` are 2 B replacements absorbed by function alignment, so text length is
unchanged): `cortex` 14,521->14,416, `flash` 13,772->13,732, `rcc`
27,901->27,819, `system` 2,828->2,788; the other 6 lengths are unchanged. Function
and label sets are unchanged (only `.Lcf_` numbering shifts, checked by the usual
normalisation).

Shape counts (replayed R1->R6 line by line, OTHER 0): **R1=5 / R2=2 / R3=0 / R4=6 /
R5=11 / R6=5**, 29 rewrite sites total; per unit: `cortex` R1 1 + R5 1 + R6 3,
`dma_ex` R5 1, `exti` R5 2, `flash` R4 1 + R5 1 + R6 1, `flash_ex` R5 2, `gpio`
R4 1, `pwr_ex` R4 1, `rcc` R1 4 + R2 2 + R4 1, `ll_utils` R4 2 + R5 3, `system`
R5 1 + R6 1.

Differences from the section 3 simulation (-216 B), filled in from the real
measurement without relaxing any frozen criterion:

1. **R3 fires 0 times** (simulated 9 words / 16 refs, -36 B): every simulated zero
   pool word was in fact a `.arkdatasymw` linker-symbol address placeholder (the
   previous line is `.arkdata*`), not the constant zero; the implementation checks
   the previous `.arkdata*` marker and refuses it, so the corpus hit is 0. Natural C
   emits zero constants as `MOV/MOVW`, never as a pool word.
2. **R4 fires 6 functions** (simulated 7): `dma` `HAL_DMA_IRQHandler` r8->r3 was
   rejected by the frozen save-live check because r8 is live across `BLX r12` /
   `BLX r5` and only caller-saved r3 is free. Actual hits: `flash`
   `HAL_FLASH_IRQHandler` r8->r7, `gpio` `HAL_GPIO_Init` r8->r5, `pwr_ex`
   `HAL_PWREx_ControlVoltageScaling` r8->r3, `rcc` `HAL_RCC_OscConfig` r9->r3,
   `ll_utils` `LL_mDelay` r8->r4, `ll_utils` `UTILS_EnablePLLAndSwitchSystem`
   r8->r6.
3. **R2 fires only 2 sites** (simulated 5): both in `rcc` `HAL_RCC_OscConfig` (two
   `CMP r0,#0; BEQ` -> `CBZ`); the two `dma` sites were conservatively rejected by
   `lf_g_path_safe` because the path contains a BLX, and `rcc` `MCOConfig` and the
   other `OscConfig` site did not match.
4. **R5 fires 11 functions** (simulated 10): `ll_utils`
   `UTILS_EnablePLLAndSwitchSystem` keeps one unused high register after R4's rename
   and is then hit by R5 (an R4+R5 combination); breakdown: `cortex` 1, `dma_ex` 1,
   `exti` 2, `flash` 1, `flash_ex` 2, `ll_utils` 3, `system` 1.
5. Other individual units differ from the simulation by 4 B; the measured numbers
   stand. The 48 B shortfall is mainly R3 (-36 B) plus the rejected `dma` R4 and its
   alignment knock-on; **no criterion was relaxed**.

## 6. Gate and regression (filled in after implementation)

- `tests/run_slimfold_tests.py`: **all checks passed (5 explicit skips)**. Covers
  OFF IS OFF (95 units byte-identical in `-c`/`-S`), three-arm pins
  (5,878/14,900/241,325 -> 5,861/14,732/241,058), the 168 B saving with the missed
  200 B bar reported honestly, 1.0583x armcc not beaten, the 10 per-unit code/text
  changes and zero growth, the other 85 units byte-identical, unchanged function
  sets, matching `-c` bytes for the 10 changed units in both arms, frozen shape
  replay (R1/R2/R4/R5/R6 counts and per-line whitelist), executable fixtures (R1-R6
  positive/negative cases with matching return values, 512 B SRAM snapshot and sp),
  cropped build rejecting `-fopt-slimfold` by name (`C3900U`) while accepting
  `-fno-opt-slimfold`, and identical `-S` output when the switch is off.
- Explicit skips (natural C cannot construct them or the corpus has no site;
  recorded rather than faked): R3 positive fixture (natural C zero constants do not
  use the pool), R1 `MOVS` self-copy negative, R2 flags-live / CMP #1 / high-reg
  negatives, R4 caller-saved-only BL-live negative (`r12` across BLX is covered by
  neg4b), R5 unmatched PUSH/POP negative (used-high-register decline is covered by
  r4pos).
- Assembler: no change in this batch; `tests/asm_cases/run_asm_cmp.py` regression
  reports identical=12 differ=0.
- Build: `arkcc.exe` rebuilt with UCRT gcc, no new compiler warnings.
- Full `make test`: `MAKE_EXIT=0` (including the new `test-slimfold`; the one
  pre-existing `selftest` FAIL line is not introduced by this batch).
- Existing user WIP was neither touched nor committed; only this batch's modified /
  new files are committed.
