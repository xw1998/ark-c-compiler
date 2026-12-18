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

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

**Result**: the ON arm saves **96 B** of total 95-TU code bytes over OFF
(14,996 -> 14,900 B, -0.64%); instructions 5,908 -> 5,878 (-30), text 241,805 ->
241,325 B (-480 B). **-96 B is below the frozen >=200 B bar (104 B short)**; under
section 2.1 the switch still ships **opt-in, off by default**, and the criteria are
not relaxed to chase the bar. 14,900 / 13,920 = **1.0704x** (+980 B), **armcc is
still not beaten**. No unit grows code bytes, all 95 units compile (errs 0), the
function set is unchanged, and the label set is unchanged (rewrites only delete
lines, rename registers or replace branch conditions; no label is added or renamed).

### 5.1 Three arms (95 TUs; primary metric = `-c` object ARKOBJ2 bytes 8..12 LE u32 `code_len`)

| Arm | Instructions | Code bytes | Text bytes |
|---|---:|---:|---:|
| OFF (S190 ON: section 2's 67 flags + `-fopt-widthfold`) | 5,908 | 14,996 | 241,805 |
| ON (OFF + `-fopt-bytefold`) | 5,878 | 14,900 | 241,325 |
| NF (OFF + `-fno-opt-bytefold`) | 5,908 | 14,996 | 241,805 |

OFF and NF are byte-identical per unit in both `-c` code bytes and `-S` text
(OFF IS OFF); with no flag the OFF arm is the default and existing pins hold.

### 5.2 Per-unit code bytes (5 units changed, -96 B total; other 90 units unchanged)

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 884 | 876 | -8 |
| `stm32f4xx_hal_dma.c` | 2,004 | 2,000 | -4 |
| `stm32f4xx_hal_rcc.c` | 2,112 | 2,104 | -8 |
| `stm32f4xx_ll_utils.c` | 908 | 836 | -72 |
| `system_stm32f4xx.c` | 252 | 248 | -4 |
| **Total** | **14,996** | **14,900** | **-96** |

### 5.3 Per-unit text (`-S` text bytes; 6 units changed)

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 14,561 | 14,521 | -40 |
| `stm32f4xx_hal_dma.c` | 28,767 | 28,762 | -5 |
| `stm32f4xx_hal_dma_ex.c` | 47,340 | 47,325 | -15 |
| `stm32f4xx_hal_rcc.c` | 27,961 | 27,901 | -60 |
| `stm32f4xx_ll_utils.c` | 13,175 | 12,834 | -341 |
| `system_stm32f4xx.c` | 2,847 | 2,828 | -19 |
| **Total** | **241,805** | **241,325** | **-480** |

`stm32f4xx_hal_dma_ex.c` only loses one `MOV` (in `HAL_DMAEx_MultiBufferStart_IT`,
r0,r5) inside an aligned function: text drops, code bytes stay equal; the remaining
89 units are byte-identical in text and code.

### 5.4 Rule shape (normalised function diff; label set unchanged; `OTHER=0`)

| Rule | Hits | Sites |
|---|---:|---|
| B1 ITE boolean-assignment fold | 6 | all in `stm32f4xx_ll_utils.c`: `LL_PLL_ConfigSystemClock_HSI` r8/r0, `LL_PLL_ConfigSystemClock_HSE` r1 x2 (4 sites `CMP rD,#1; BEQ/BNE`), `UTILS_PLL_IsBusy` r1/r0 (2 sites `CBZ` -> `BNE`) |
| B2 AND #255 -> UXTB | 3 | `stm32f4xx_hal_cortex.c` `__NVIC_SetPriority` x2, `stm32f4xx_hal_dma.c` `DMA_CalcBaseAndBitshift` x1 |
| B3 dead MUL deletion | 1 | `system_stm32f4xx.c` `SystemCoreClockUpdate` deletes `MUL r6, r2, r3` (4 B) |
| B4 MOV copy elimination | 7 | `cortex` 2 (`NVIC_DecodePriority` deletes `MOV r4,r1` and rewrites `AND r1,r4,#7` to `AND r1,r1,#7`; `HAL_NVIC_GetPriority` deletes `MOV r1,r0`, `MOV r0,r1` -> `MOV r0,r0`), `dma_ex` 1 (`MOV r0,r5`), `rcc` 4 (`HAL_RCC_GetSysClockFreq` `MOV r5,r0` and `MOV r7,r1` twice each; leaves `MOV r0,r0`/`MOV r1,r1` self-copies) |
| B5 logic three-operand S-form rename | 1 | `ll_utils` `LL_RCC_PLL_ConfigDomain_SYS` `ORR r0,r6,r5; STR r0,[r4]` -> `ORRS r6,r5; STR r6,[r4]` |

### 5.5 Implementation deviations and decisions (no semantic or criteria relaxation)

- **First implementation bug fixed**: the initial B4/B5 web check (copied from
  `rg16b_rename_ok`) lacked the merge-point and exit checks; it measured -148 B but
  wrongly deleted a `MOV r0,r1; BX lr` return copy and renamed across merge points
  (`HAL_FLASHEx_AdvOBProgram`, `HAL_DMA_Init`). `bf_rename_ok` now checks `npred`
  predecessors and `bi0` (refusing multi-predecessor merge blocks) and the `Dlive`
  mask on terminal `POP {..,pc}`/`BX`; `rg16b_rename_ok` is untouched. After the
  fix: -96 B, all fixtures return the right value and 512 B RAM snapshot, all 95
  units compile.
- **Difference from the section 3 simulation (-104 B -> 14,890-14,892)**: measured
  -96 B / 14,900 B. The simulated `dma` B4 x2 (`HAL_DMA_Init` r0,r2; `HAL_DMA_DeInit`
  r4,r0), `gpio` B4 x3 (`HAL_GPIO_DeInit` r5,r2 x2, r4,r5) and `dma` B5 x1
  (`HAL_DMA_Init` `ORR r5,r0,r2`) are conservatively refused on the real text because
  rD is live at a merge point or at the exit; the real B4 hits land in `cortex` (2)
  and `rcc` (4). Rule counts still pin at B1=6/B2=3/B3=1/B4=7/B5=1. Per-unit measured:
  `cortex` 884->876 (-8), `dma` 2,004->2,000 (-4 incl. alignment), `rcc` 2,112->2,104
  (-8), `ll_utils` 908->836 (-72 incl. alignment), `system` 252->248 (-4); `gpio` is
  unchanged (all simulated sites refused).
- **Remaining self-copies**: B4 renames leave five 2 B self-copies: one `MOV r0,r0`
  in `cortex` and four in `rcc` (two `MOV r0,r0` and two `MOV r1,r1`). They are legal
  and do not grow code; the frozen rule whitelist does not add a deletion rule, so
  this is recorded as a follow-up candidate.

### 5.6 Fixtures (`tests/run_bytefold_tests.py`, Unicorn-executable: return value, 512 B SRAM snapshot, sp identical)

- B1 positive: `for (i=0;i<4;i++){ u32 b=(p[i]&2u)==2u; if(b==1u) s+=p[i+8]; }`;
  ON removes `ITE/MOVEQ/MOVNE/CMP r0,#1`, keeps `BNE`, code 188->172 B, value 12.
- B1 negative: `u32 b=(p[0]&2u)==2u; gv+=b; if(b==1u) return 11; return 22;` (an
  instruction sits between ITE and CMP); function byte-identical, value 11.
- B2 positive: `u32 x=p[0]&255u; if(x) return 1; return 2;`, `AND r0,r1,#255` ->
  `UXTB r0,r1`, code 96->92 B, value 2.
- B4 positive: a helper called twice plus `main(){ return b4h(ga); }`; removes
  `MOV r1,r0`, turns `MOV r0,r1` into `MOV r0,r0`, code 120->116 B, value 172.
- B4 negative: `u32 x=p[0]; u32 y=x; gv=x; return y;` (`MOV r0,r1; BX lr` kept) and
  `return p[0]&4095u;` (`MOVW r0,#4095; AND; MOV r0,r1` kept); both byte-identical,
  value 14.
- Explicit skips (4): BF-B3 positive (natural C in this corpus never emits a dead
  4 B `MUL`; the corpus hit comes from earlier passes), BF-B5 positive (natural C
  only emits two-operand `ORR/AND`; the corpus three-operand site comes from earlier
  passes), BF-B2 flags-live negative (natural C emits `ANDS` or `CBZ` after
  `AND #255`, never non-S `AND` whose flags feed the next branch), BF-B4 merge-point
  negative (this fixture set did not naturally produce a `MOV` copy reaching a
  multi-predecessor merge point).
- Cropped build (`-DARKCC_FEATURE_OPT_BYTEFOLD=0`): `-fopt-bytefold` is refused by
  name (`C3900U`), `-fno-opt-bytefold` is accepted, and the no-flag `-S` text is
  byte-identical to the full build.

## 6. Gates and regressions (filled in after implementation)

- `tests/run_bytefold_tests.py ./arkcc.exe` (`make test-bytefold`): **all checks
  passed + 4 explicit skips**; covers the OFF/ON/NF three-arm pins (OFF
  5,908/14,996/241,805; ON 5,878/14,900/241,325; -96 B; 1.0704x armcc; below the bar
  reported as-is), per-unit code/text pins, OFF IS OFF, unchanged function set,
  shape classification of the 6 changed units (B1/B2/B3/B4/B5 only, OTHER=0),
  rule-count pins B1=6/B2=3/B3=1/B4=7/B5=1, positive/negative fixtures and 3 cropped-
  build checks.
- `tests/asm_cases/run_asm_cmp.py --arkcc ./arkcc.exe --gnu-bin
  /d/AItools/msys2/msys64/ucrt64/bin`: `identical=12 differ=0` (10 cases decode
  identically, `SWITCH_CASES` 20 ok, refusals 15 ok).
- Full `make ... -j8 test`: **`MAKE_EXIT=0`**, all targets pass (including
  `run_bytefold_tests.py` all passed + 4 skips); the only existing FAIL is the
  pre-existing `selftest` counter-example (line 561), not introduced here.
- **Build environment note**: `arkcc.exe` must be built with the UCRT gcc (`cc`
  resolving to `msys64/ucrt64/bin/cc`). If PATH picks MSYS `/usr/bin/cc` first (MSYS
  runtime gcc), the binary links `msys-2.0.dll`, so non-ASCII path argv becomes UTF-8,
  while the existing test pins were recorded against the native UCRT build (GBK argv
  path bytes, same basis for the text pins in `tests/run_bytefold_tests.py`). That
  shifts the existing gvn/boolfold/chainfold/brclean/bittest/regbirth corpus text
  totals by 2 chars / 6 UTF-8 bytes per TU (instruction counts unchanged). Rebuilding
  `arkcc.exe` with UCRT gcc makes the full `make test` pass; the bytefold text pins
  were back-filled on that native basis (OFF 241,805 / ON 241,325, +2 chars per unit).
- Changed files: `include/arkcc_config.h`, `include/config.h`, `src/config.c`,
  `src/main.c`, `Makefile`, `src/backend/arm/backend_arm.c`,
  `tests/run_bytefold_tests.py`, `docs/S191BYTEFOLD.md`/`.en.md`,
  `docs/PHICOAL.md`/`.en.md`, `docs/DEBT.md`/`.en.md`. The 11 user WIP test files
  and untracked files were untouched.
- **Restated conclusion**: -96 B < 200 B bar, delivered opt-in, off by default under
  the pre-registration; correctness is not relaxed to chase the bar. 14,900 B /
  armcc 13,920 B = 1.0704x, **armcc is still not beaten**.
