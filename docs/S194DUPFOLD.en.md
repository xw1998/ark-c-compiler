# S194: Duplicate folding -- redundant load elimination, literal-pool duplicate word dedup, strict-terminator tail merging (`-fopt-dupfold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S193 `-fopt-deepfold`, the 95 STM32F4 HAL TUs are at **14,512 B** of code
(5,856 instructions; armcc `-O2` baseline 13,920 B, 592 B / 1.0425x away). Per the
user's instruction this batch **keeps looking for new channels to push from
14,512 B toward 13,920 B**, combining three independent, croppable duplicate
elimination channels into one TU-level text pass `ark_dupfold_text` (called once at
the end of the `codegen_arm` text chain after `ark_deepfold_text`), in the fixed
order **RLE -> POOL -> TM**, all enabled by the single flag `-fopt-dupfold`:

- **RLE redundant load elimination** (function level, CFG must-analysis): for each
  `.cfi_startproc`..`.cfi_endproc` function, split basic blocks at labels and
  branch/terminator instructions; run a forward must data-flow analysis tracking
  "register = memory `[base+#off]`" fact triples `(base, off, value_reg)` where
  base in r0..r12/sp, off is a decimal immediate (default 0), value_reg in
  r0..r12. If an `LDR rD, [rB, #off]` has fact `(rB, off, rD)` at entry on every
  predecessor path and `rD != rB`, delete that `LDR` line:
  - initial IN[0] = empty, every other block's IN starts as the universe U (all
    observed (base,off) pairs x r0..r12), OUT starts empty; iterate taking the
    intersection of predecessor OUTs (least fixpoint, conservative and sound), at
    most 200 rounds; reachability by BFS from block 0, unreachable blocks have
    IN/OUT treated as empty and do not participate in successor merges;
  - fact transfer: `LDR rD,[rB,#off]` first removes every fact with
    `x[2]==rD || x[0]==rD`, then records `(rB,off,rD)` when `rD != rB`;
    `STR rS,[rB,#off]` clears all old facts and keeps only `(rB,off,rS)` when
    `rS != rB`; other loads (`LDRB/LDRH/LDRSH`, ...) clear facts involving rd or
    based on rd; `PUSH/POP/LDM/STM/BL/BLX/unknown instructions` clear all facts;
    `ADD/SUB/MOV/MOVW sp, ...` clear facts with `x[0]=='sp'`; a generic ALU
    writing first operand rd clears `x[2]==rd || x[0]==rd`;
    `CMP/CMN/TST/NOP/WFE/WFI/SEV/DSB/DMB/ISB/CPSID` keep facts unchanged; branches
    (`B/Bcc/CBZ/CBNZ`) at block end keep facts (they only affect CFG edges);
  - conservative skips: any `IT*` inside the function -> skip the whole function;
    any `BX` that is not `BX lr` -> skip the whole function; a branch target that
    is a `.L*` label missing from the function's block label table (unresolvable
    target) -> skip the whole function; supported branch forms: unconditional `B`,
    conditional `B<cond>`, `CBZ/CBNZ`, `BX lr`, `POP/LDM {...,pc}` terminators;
  - on a hit only that `LDR` line is deleted; all other lines are byte-identical.
- **POOL literal-pool duplicate word dedup** (TU level): scan the whole TU for
  adjacent `.Llit_ps_<N>:`/`.Llit_lp_<N>:` label lines followed by a numeric
  `.word 0x...` line (the label immediately followed by one pure-hex `.word`
  line); skip an entry when the line immediately before the label or after the
  `.word` starts with `.arkdata` (linker symbol placeholder word). Among entries
  with equal value in the same TU: keep a `ps` entry preferentially (among equal
  kinds keep the earliest in text order); for each dropped entry redirect its
  references and delete its `.word` line but **keep its label line** (existing
  label set stays unchanged); references in instruction lines are rewritten to
  the kept label using an exact numeric boundary (a label name `.Llit_xx_N` is
  not followed by a digit); label lines themselves and `.word` lines are not
  rewritten.
- **TM strict-terminator tail merging** (function level): split functions by
  `.cfi_startproc`..`.cfi_endproc`; skip functions containing `IT*`; split
  function blocks at labels (a label ends the current block) and branch/terminator
  instructions; a candidate block must have at least 2 instructions and its last
  instruction must be a strict terminator (`B`, unconditional `BX`, or `POP` whose
  register list contains `pc`); for each start position `st in [0, m-2]` in the
  block take the suffix `ins[st:]`, excluding any suffix containing `[pc` or
  `.Llit`; the suffix key is the tuple of normalized instruction texts
  (whitespace collapsed to one space). Group by exact suffix key; sort groups by
  `(-suffix length, -number of hit locations, key lexicographic order)` and
  greedily select: a group is taken only when it has at least 2 unused locations,
  and once taken those locations' blocks are marked used (one block participates
  in at most one group). For each group the first location is the host: insert a
  `.Ltail_N:` label line before the host suffix's first instruction (N increments
  from 0 in selection order); for every other location rewrite the first suffix
  line to `    B .Ltail_N` and delete the remaining suffix instruction lines. The
  new label `.Ltail_N` is the only new label allowed in this batch; the global
  traversal order of the counter is deterministic.

All three rules default off (opt-in); unmatched lines are preserved byte for byte.

## 2. Frozen criteria (before implementation; not changed after reading the numbers)

Corpus and arms: 95 TU, S193 ON complete flags (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold
-fopt-slimfold -fopt-deepfold`) are the **OFF arm** (5,856 instructions / 14,512
code bytes / 241,721 text bytes); **ON arm** = OFF arm + `-fopt-dupfold`. The main
measure is the `-c` object `ARKOBJ2` LE u32 `code_len` at offset 8..12.

1. **Admission bar and position**: ON must save **>=200 B** of total 95 TU code
   bytes over OFF to pass the bar; regardless, per existing convention this batch
   ships **opt-in, off by default**, without changing existing test pins or the
   recommended-config list. No arm may grow any unit's code bytes; **function set
   unchanged** (no function deleted, added, or renamed); **existing label set
   unchanged** (existing labels never renamed/deleted; POOL keeps the label lines
   of deduped entries; the only new labels allowed are TM's `.Ltail_*`);
   **instruction-shape rule**: ON instruction count must not exceed OFF; only RLE
   (deleting redundant `LDR`) and TM (collapsing a suffix of >=2 instructions to
   one `B`) may reduce instructions, POOL changes no instructions. Pre-registered
   expectation: 95 TU code bytes 14,512 -> about **14,232 B** (text-layer
   combination simulation saves 280 B: RLE -172, POOL -36, TM -72), instructions
   5,856 -> about **5,762** (RLE -60, TM -34, total -94);
   14,232 / 13,920 ~ **1.0224x**, **still not beating armcc** (about 312 B behind).
   If measured <200 B, record the miss honestly without relaxing the bar; if the
   measurement differs from the pre-implementation simulation, fill in the actual
   numbers and explain.
2. **OFF IS OFF**: without the flag and with `-fno-opt-dupfold`, all 95 units are
   byte-identical per unit in `-c` code bytes and `-S` text, and identical to the
   S193 ON arm (5,856 / 14,512 / 241,721); without the flag existing pins hold.
3. **Shape**: ON-vs-OFF `-S` text changes are limited to these three rule classes
   (in RLE -> POOL -> TM order); unmatched lines are byte-identical:
   - **RLE**: delete an `LDR rD, [rB, #off]` line for which the CFG must fact
     `(rB, off, rD)` holds;
   - **POOL**: delete duplicate `.word` lines of equal-valued
     `.Llit_ps_*/lp_*` entries, keep their label lines, rewrite instruction-line
     references from old labels to the kept label;
   - **TM**: write `B .Ltail_N` at the first suffix line of each non-host block in
     a group and delete the rest of the suffix lines, and insert `.Ltail_N:`
     before the host suffix; new labels are only `.Ltail_*`.
4. **Semantics**: executable fixtures cover positive and negative cases for every
   rule (both arms return the same value, 512-byte SRAM snapshot and sp; all 95 TU
   compile):
   - RLE positive: same base+offset, `STR`/`LDR` then another `LDR` into the same
     register (including a cross-block merge where all predecessor paths agree) ->
     the redundant load is deleted, same value/SRAM; negative: one incoming path
     writes a different value at a merge, memory may be changed by a call/unknown
     instruction around the store, base register redefined, `rD==rB`, function
     contains `IT`/a non-`BX lr` `BX`/unresolved branch -> byte-identical;
   - POOL positive: two same-value `.Llit_ps_*` (or `ps`/`lp`) words in one TU are
     shared, at least one duplicate `.word` is deleted and references point to the
     kept label, same value and SRAM; negative: unequal values, `.arkdata`
     symbol placeholder words, only a single entry -> byte-identical;
   - TM positive: two blocks in one function ending with the same >=2-instruction
     suffix (e.g. `MOV r0,#1; POP {r4,pc}`) -> one gets `.Ltail_N:`, the other
     becomes `B .Ltail_N` and drops its suffix lines, same value/SRAM/sp;
     negative: different suffixes, suffix containing `[pc`/`.Llit`, function with
     `IT`, single-instruction suffix, only one occurrence -> byte-identical.
5. **Cropping**: with `-DARKCC_FEATURE_OPT_DUPFOLD=0`, `-fopt-dupfold` is refused
   by name (`C3900U`) while `-fno-opt-dupfold` is still accepted; the cropped
   build without the flag matches the full build byte for byte in `-S`/`-c`.

## 3. Pre-implementation quantification (S193 ON 95 TU text + CFG must analysis, text rewritten then reassembled)

| Stage | Hits | Standalone/pipeline delta | Notes |
|---|---:|---:|---|
| RLE redundant load elimination | 60 `LDR` deletions | **-172 B** (standalone 14,512->14,340) | `dma_ex` 22, `rcc` 13, `flash` 9, `hal_gpio` 3, `ll_utils` 3, `rcc_ex` 2, `dma` 2, `exti` 2, `flash_ex` 2, `gpio` 1, `main` 1; instructions -60 |
| POOL literal-pool duplicate word dedup | 9 `.word` dedups | **-36 B** (standalone 14,512->14,476) | `dma_ex` 7, `rcc` 2; `ps` preferred, label lines kept, instruction refs rewritten |
| TM strict-terminator tail merging | 12 groups / 65 suffix instruction lines rewritten as 31 `B .Ltail_N` | **-72 B** (standalone 14,512->14,440) | `rcc` 3 groups, `rcc_ex` 3, `dma` 2, `dma_ex`/`cortex`/`pwr_ex`/`hal` 1 each; instructions -34 |
| **Total (combination simulation, reassembled)** | | **-280 B** | 14,512 -> 14,232 B, instructions 5,856 -> 5,762 (-94), 0 assembly failures, no unit grows |

- Sequential measurement: 14,512 -> (RLE) 14,340 (-172) -> (RLE+POOL) 14,304
  (another -36) -> (RLE+POOL+TM) **14,232** (another -72). The three rules are
  additive on this corpus with no cross-rule interference.
- Combination simulation per-unit code-byte deltas (14 units have rule hits; 13
  drop in code for -280 B total, `stm32f4xx_hal.c` saves only 2 B in tail merging
  which is absorbed by section alignment and keeps 568 B, 0 units grow; the other
  81 units are byte-identical): `dma_ex` 2,392->2,260 (-132), `rcc` 2,052->1,984
  (-68), `rcc_ex` 1,016->996 (-20), `flash` 916->900 (-16), `cortex` 860->852
  (-8), `dma` 1,996->1,988 (-8), `flash_ex` 1,052->1,048 (-4), `gpio` 84->80
  (-4), `main` 188->184 (-4), `exti` 580->576 (-4), `hal_gpio` 944->940 (-4),
  `pwr_ex` 356->352 (-4), `ll_utils` 800->796 (-4), `hal` 568->568 (0, text
  changed).
- Pre-registered expectation: 95 TU code bytes 14,512 -> about **14,232 B**
  (1.0224x armcc), **still not beating armcc 13,920 B** (312 B behind), **above the
  200 B bar** (about 80 B margin).
- Evaluated limits and risks: RLE's must analysis only tracks explicit `LDR/STR`
  forms and clears facts / skips the function for any instruction, call, or
  unknown mnemonic that cannot prove memory untouched or for any control-flow
  target it cannot resolve, preferring soundness; POOL rewriting must match the
  numeric boundary of label names so `.Llit_lp_1` never rewrites `.Llit_lp_10`;
  TM's `B .Ltail_N` is re-encoded by the assembler (the 95 TU simulation
  reassembles cleanly; implementation must confirm the same on the real 95 TU
  with no range error or assembly failure, and if a candidate falls out of
  short-branch range the group is conservatively skipped).

## 4. Implementation plan

In `src/backend/arm/backend_arm.c` add a block under `#if ARKCC_FEATURE_OPT_DUPFOLD`:

- TU-level `ark_dupfold_text(AsmBuffer *b)`: mirror `ark_deepfold_text`'s whole-TU
  line-array pass, placed at the end of the `codegen_arm` text chain after
  `ark_deepfold_text` (only `g_config.enable_opt_dupfold && buf.len > 0`), fixed
  order RLE -> POOL -> TM, each stage rewriting/deleting/inserting directly on the
  current line array, reusing S193's `DfLines`/`df_lines_split`/`df_lines_join`/
  `df_lines_push`/`df_lines_clone`/`df_strdup`/`df_is_ws`/`df_wordch`/
  `df_trim_copy`/`df_ins_match`/`df_strip_ops`/`df_lbl_match`/`df_is_stop_meta`/
  `df_split_ops`/`df_reg_bit`/`df_regs_of` helpers:
  - RLE: slice functions by `.cfi_startproc`..`.cfi_endproc`, build
    label/terminator-split blocks and CFG (`B`/`B<cond>`/`CBZ`/`CBNZ`/`BX lr`/
    `POP {...,pc}`/`BL`/`BLX`), run must-intersection iteration on `(base,off,
    value_reg)` facts (at most 200 rounds), delete redundant `LDR` lines per
    section 1; skip the whole function on `IT`, non-`BX lr` `BX`, or an unknown
    `.L` branch target;
  - POOL: scan `.Llit_ps_/lp_` + numeric `.word` entries, skip entries adjacent
    to `.arkdata*`, dedup per section 1 keeping label lines, rewrite references
    only on instruction lines with numeric boundaries;
  - TM: slice blocks per function, take strict-terminator suffixes, exclude
    `[pc`/`.Llit`, group by normalized text, apply section 1 sorting/greedy
    selection to insert `.Ltail_N:` and rewrite other locations, numbering in
    selection order.
- Config wiring (following S190-S193): `ARKCC_FEATURE_OPT_DUPFOLD` (0 when
  `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT`, else 1),
  `enable_opt_dupfold` (default 0), `-fopt-dupfold`/`-fno-opt-dupfold`,
  `src/main.c` trimmed `C3900U` rejection by name, `Makefile` `test-dupfold`
  (`tests/run_dupfold_tests.py`) added to `test`; default off. Call point: in the
  `codegen_arm` text pass chain after `ark_deepfold_text`
  (`g_config.enable_opt_dupfold && buf.len > 0`).
- Assembler: no assembler change is expected for this batch; if implementation
  finds a gate is needed, follow the S190/S191 approach, update
  `tests/asm_cases/run_asm_cmp.py`, and record it truthfully.

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

95 TU three arms (`-S` text and `-c` object `code_len`):

| Arm | insns | code B | text B | vs OFF |
|---|---:|---:|---:|---:|
| OFF (S193 ON flags) | 5,856 | 14,512 | 241,721 | -- |
| `-fno-opt-dupfold` | 5,856 | 14,512 | 241,721 | byte-identical per unit |
| ON (+`-fopt-dupfold`) | 5,762 | **14,268** | 239,803 | insns -94, code **-244 B (-1.68%)**, text -1,918 |

- **Bar**: -244 B >= 200 B, bar cleared (44 B margin); **armcc still not
  beaten**: 14,268 / 13,920 = **1.0250x**, **348 B** short. Opt-in, off by
  default, existing pins unchanged; no unit grows code bytes or instruction
  count, 0 errors across 95 units.
- 13 units lose code bytes for -244 B total; 14 units change text
  (`stm32f4xx_hal.c` text only), the other 81 units are byte-identical in text
  and code; all 95 keep the function set, no existing label removed or renamed
  (only contiguous `.Ltail_0..N-1` added, 12 total); the `.word` multiset is
  unchanged.
- Per-unit code change (OFF->ON): `gpio.c` 84->80 (-4), `main.c` 188->184 (-4),
  `stm32f4xx_hal_cortex.c` 860->852 (-8), `stm32f4xx_hal_dma.c` 1,996->1,988
  (-8), `stm32f4xx_hal_dma_ex.c` 2,392->2,288 (-104), `stm32f4xx_hal_exti.c`
  580->576 (-4), `stm32f4xx_hal_flash.c` 916->900 (-16),
  `stm32f4xx_hal_flash_ex.c` 1,052->1,048 (-4), `stm32f4xx_hal_gpio.c`
  944->940 (-4), `stm32f4xx_hal_pwr_ex.c` 356->352 (-4),
  `stm32f4xx_hal_rcc.c` 2,052->1,992 (-60), `stm32f4xx_hal_rcc_ex.c`
  1,016->996 (-20), `stm32f4xx_ll_utils.c` 800->796 (-4).
- Per-unit text length (OFF->ON): `gpio.c` 1,075->1,054; `main.c`
  2,280->2,259; `stm32f4xx_hal.c` 9,901->9,894; `stm32f4xx_hal_cortex.c`
  14,416->14,371; `stm32f4xx_hal_dma.c` 28,733->28,632;
  `stm32f4xx_hal_dma_ex.c` 48,030->47,757; `stm32f4xx_hal_exti.c`
  8,692->8,650; `stm32f4xx_hal_flash.c` 13,737->13,562;
  `stm32f4xx_hal_flash_ex.c` 15,085->15,040; `stm32f4xx_hal_gpio.c`
  10,787->10,722; `stm32f4xx_hal_pwr_ex.c` 7,172->7,094;
  `stm32f4xx_hal_rcc.c` 27,816->27,095; `stm32f4xx_hal_rcc_ex.c`
  13,560->13,299; `stm32f4xx_ll_utils.c` 12,826->12,763.
- Line-multiset deltas over all 95 TUs: removed 60 `LDR rD,[rB,#off]` lines,
  65 other suffix instruction lines (125 total = RLE 60 + TM 65), 111
  `LDR rD,[pc,#imm]` lines, 3 `.byte 0, 0xbf` pad lines; added 111 symbolic
  `LDR rD,.Llit_lp_N` lines, 19 `.align 4` lines, 12 `.Ltail_N:` lines, 31
  `B .Ltail_N` lines; no `.word` deleted; 31 new `B` lines -> net -94 insns.
  The two `ITE` functions of `stm32f4xx_ll_utils.c` (`LL_SetFlashLatency`,
  `UTILS_EnablePLLAndSwitchSystem`) are byte-identical in both arms.
- **Deviations from the section 3 pre-implementation simulation (recorded
  honestly; criteria unchanged)**:
  1. **POOL `.Llit_lp_*` deduplication withdrawn**: S193 P pool loads used a
     fixed `[pc,#imm]` offset, which goes stale once POOL deletes a line
     (unsound); with symbolic references, redirecting a deduped lp entry or a
     site to a distant ps entry turns a 16-bit `LDR` into a 4-byte `LDR.W` and
     grows a unit, so `du_stage_pool` handles only `.Llit_ps_*` and does
     `if (is_lp) continue;`. The only equal-valued `.Llit_ps` entries in the
     corpus are `.arkdatasymw` symbol-placeholder zero words, which the
     pre-registered rule already skips -> **POOL hits 0**, the pre-registered
     -36 B is not obtained; measured 14,268 B is 36 B above the pre-registered
     14,232 B and still clears the 200 B bar.
  2. **P sites made symbolic + `.align 4`**: with dupfold ON, `df_stage_p`
     emits `LDR rD, .Llit_lp_N` symbolic loads and inserts `    .align 4` at
     anchors instead of the old `.byte 0, 0xbf` pad; `arm_decide_litnarrow`
     includes `.Llit_lp_*` in narrowing planning when dupfold is enabled; the
     non-dupfold path keeps the S193 output byte for byte (OFF IS OFF).
  3. **Branches across `.align` may shrink conservatively**: with `.align 4`
     before each pool, branches cross alignment; the old
     `arm_decide_branches` marked every branch across `.align` as
     `blocked=1` (no shrink), degrading `BNE`/`B` into 4-byte `BNE.W`/`B.W`
     under ON. Changed to a `has_align` test: non-dupfold keeps the old
     behaviour, dupfold ON allows shrinking without the optimistic `off -= 2`
     across alignment (current distance, conservative). After the fix ON
     dropped from 14,404 B to 14,268 B.
- Semantic verification (unicorn executable fixtures; both arms return the same
  value, 512 B SRAM snapshot and sp, and ON code never grows): RLE positive
  deletes the redundant `LDR` (value 2 matches), TM positive inserts
  `.Ltail_0:` and 92->88 B (value 7 matches), P symbolic relocation positive
  rewrites `[pc,#imm]` to `LDR r0, .Llit_lp_0` + `.align 4` (132->132 B,
  value 2097168 matches); the four RLE negatives (branch/base/store/indirect
  call), the TM different-return-constant negative and the POOL distinct-value
  negative are byte-identical in both arms and return the same value. Corpus
  compiles with 0 errors; this batch did not do a line-by-line golden-model
  comparison, covering correctness instead by `-S` line-multiset shape
  classification + `.word`/label invariants + fixture differential execution.

## 6. Gate and regression (filled in after implementation)

- `tests/run_dupfold_tests.py` (new; `Makefile` `test-dupfold` target added to
  `test`): **all checks passed, 3 explicit skips**. Assertions cover: OFF IS
  OFF (`-fno-` 95 units byte-identical in `-c`/`-S` and equal to the S193 pin
  5,856 / 14,512 / 241,721); ON pin 5,762 / 14,268 / 239,803; -244 B >= 200 B
  bar; 1.0250x armcc, 348 B short; no unit/instruction growth; 13-unit code pin
  and 14-unit text pin, 81 units byte-identical; 95-unit function set
  unchanged; line-shape classification and total pins (oldldr 60 / oldins 65 /
  oldpc 111 / oldpad 3 / symldr 111 / align 19 / taillab 12 / tailb 31),
  `.word` multiset unchanged, labels only add contiguous `.Ltail_0..N-1`,
  `[pc]` load count equals symbolic load count; corpus `ITE` functions
  byte-identical; positive/negative fixtures execute the same; cropped build
  `-DARKCC_FEATURE_OPT_DUPFOLD=0` refuses `-fopt-dupfold` by name with
  `C3900U`, still accepts `-fno-opt-dupfold`, and matches the full build text
  when the flag is absent.
- Skips (recorded honestly): POOL positive (poolshare already dedupes by value
  under the frozen flags, so natural C cannot make a non-placeholder duplicate
  `.Llit_ps`; the duplicate ps words in the corpus are `.arkdatasymw`
  placeholders that the rule must skip, covered by the "no `.word` deleted"
  assertion); IT-function negative (natural C fixtures do not emit IT; covered
  by the corpus `ITE` functions `LL_SetFlashLatency` /
  `UTILS_EnablePLLAndSwitchSystem` staying byte-identical); `.Llit`/`[pc` TM
  suffix negatives (natural C keeps >=2 instructions after a literal load or
  hoists the load out of the suffix, so every merged suffix was legal and
  literal-free; ON text no longer has fixed `[pc,#imm]` pool loads).
- Assembler-side change: in `src/backend/arm/backend_arm.c`,
  `arm_decide_branches` (conservative shrink of branches across `.align` when
  dupfold is ON; old behaviour otherwise) and `arm_decide_litnarrow`
  (`.Llit_lp_*` allowed in narrowing planning when dupfold is ON), both gated
  by `g_config.enable_opt_dupfold`, leaving the OFF path byte-identical.
- Full `make test`: `MAKE_EXIT=0`, every test script passed (including the new `run_dupfold_tests.py`), no failure or exception in the log..
