# S229: High-register wide literal LDR bridging (R29)

English | [中文](S229HIREGLIT.md)

**Status**: This is a **size optimization batch** (2026-12-31, HEAD `81551aa`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows S228 (ON 4,848 instructions / 11,952 code
bytes / 199,323 text bytes) and the user's instruction to open S229, handle
the 9 high-register wide literal LDRs, freeze the criteria document, push
it to gitee, and then implement.

This revision does one thing: **R29** bridges the 9 high-register wide
literal `LDR` instructions (4 B; the 16-bit `LDR (literal)` T1 encoding
supports only low registers, so they cannot be narrowed directly) in the
95 TU `-O2` corpus into low-register narrow `LDR`s (2 B) through
equivalent copy elimination / adjacent base-load fusion / adjacent copy
swap / base read-write block sinking / region swap plus pool-island moves
(the rule family R29a-R29f). Seven of the 9 sites are covered by the
rules and two have no safe scheme and are excluded (the `rcc` 29 R29c /
R29d candidates are rejected because the pool distance exceeds narrow
`LDR` reach). The frozen criteria in section 3 are written before any
source change and committed/pushed separately; sections 5 / 6 / 7 are
filled in after implementation and local validation. No full `make test`
(needs separate approval), no file deletions.

**Revised once before implementation** (after the `4ce9b23` freeze and
before any source change): re-checking the 9 wide sites in the section
2.3 fixed order showed that `dma_ex` 156 also satisfies **R29d** besides
the R29c shape (1 copy at 157 + two one-item base-access blocks at
617/751, scratch r1 free in the block-head `li`), and R29d precedes R29c
in the fixed order; re-simulated with the same layout model and real
reassembly, the `dma_ex` final state is **473 / 1,096 / 25,432** (sha256
`d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b`) and
the 95 TU totals become **4,847 / 11,920 / 199,346** (-1 instruction /
-32 B / +23 text vs S228). The section 2.3 rule text is unchanged; this
revision updates the readings and shape notes in sections 0.5 / 1 / 2.2 /
2.4 / 2.5 / 2.6 / 3.2 / 3.4.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md` /
   `docs/S222TIDY.md` / `docs/S224TIDY.md` / `docs/S226TIDY.md` /
   `docs/S227TIDY.md` / `docs/S228LITPOOL.md`, same `-I` list and macros
   `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pins (after S228): ON arm **4,848 instructions /
   11,952 code bytes / 199,323 text bytes**; OFF arm (`-O2` + 82 explicit
   flags + `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**. This round's
   investigation uses the 95 TU `-S` (LF line endings) and `-c` objects
   freshly produced by the current `arkcc.exe`; the 5 affected TUs'
   original readings match the S228 ON pins item by item (`dma_ex` 473 /
   1,104 / 25,418; `flash` 329 / 812 / 12,782; `flash_ex` 357 / 884 /
   12,715; `rcc` 714 / 1,800 / 25,964; `ll_utils` 270 / 684 / 11,064).
3. **Byte conventions**: `-c` object `ARKOBJ2` header offset 8..12 LE u32
   `code_len` (includes literal pool words, excludes data sections); text
   bytes are the `-S` output size in bytes.
4. **Width and layout convention**: every candidate decision, gain and
   alignment absorption is based on the **per-line layout model** of the
   candidate text (same as S228 section 0.4: walk the `-S` lines in order,
   instructions contribute the real 16/32-bit width obtained by sequential
   capstone disassembly of the `-c` object, each `.word` contributes 4 B,
   each `.align 4` pads to a multiple of 4, `.arkdataw` / `.arkdatasymw`
   are zero-byte marker lines). Candidate texts are line edits produced by
   the section 2.3 rules: deleted instruction lines are always replaced by
   an empty line (newline kept); **the only exception** is the R29f pool
   island move, where the source pool tail `<label>:` and `.word` lines
   are deleted whole (including newlines) and the same two lines are
   inserted after the dead-slot `.align 4` line. Predicted values come from
   the same model and are cross-checked by real reassembly (section 2.4).
5. **Baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; after S228 arkcc
   at 11,952 B is 268 B below GCC (0.9781x); S229 expects 11,920 B, 300 B
   below GCC (0.9755x) and 0.8563x of armcc.
6. **Boundary**: all conclusions hold only for these 95 TUs, this flag
   set and the current codegen.

---

## 1. Goal (user instruction)

> "Open S229, handle the 9 high-register wide literal LDRs; freeze the
> criteria document, push it to gitee, then implement."

**Hard goal**: the 95 TU `-O2` code bytes strictly below S228's 11,952 B
and <= **11,920 B** (at least 32 B more saved); the section 2 measurement
predicts **11,920 B** (300 B below GCC 13.2.1, 0.9755x; 0.8563x of armcc
5.06u7). Instructions expected 4,847 (-1); text bytes are filled in from
the measurement (expected 199,346). If a candidate is skipped by a
conservative check, the deviation rule of section 3.6 applies, but total
code must stay strictly below 11,952 B.

---

## 2. Read-only investigation (facts fixed before the criteria, all on real `-O2`)

### 2.1 Method and corpus

- The current worktree `arkcc.exe` freshly produces the 95 TU `-S` (LF
  line endings) and `-c`; the 5 affected TUs' instruction count, `code_len`
  and text length match the S228 ON pins item by item (section 0.2); no
  cached copies are used.
- **The 9 high-register wide literal `LDR`s**: the 9 high-register wide
  sites listed in S228 section 2.2 use `r8`/`r10`/`r11`/`r12`. The 16-bit
  `LDR (literal)` T1 encoding supports only `r0..r7`, so these 9 can only
  be encoded as 4 B `LDR.W`; S228 R28 did not handle them because the
  register is not low, not because of distance.
- Layout model and reassembly: candidate texts are produced by the
  section 2.3 rules on the real `-O2` `-S` text, measured by the layout
  model and verified by real reassembly:
  `arkcc.exe -target arm -mcpu Cortex-M4 -D STM32F401xE
  -D USE_HAL_DRIVER --reloc-data -O2 -c -o x.o x.s`.
- **Marker-line semantics** as in S228 section 2.1: `.arkdataw` /
  `.arkdatasymw` zero-byte marker lines belong to the following label+word.
  `flash` `ps_0` (`0x20000000`) carries an `.arkdataw` marker; `ll_utils`
  `ps_5` (`0x00000000`) carries `.arkdatasymw SystemCoreClock`; `flash_ex`
  `ps_1` is unmarked (its `pFlash` marker belongs to the preceding `ps_0`).
- **Correction to one S228 line number**: S228 sections 2.2 / 7 give the
  third `rcc` high-register wide site as "line 726 `r8`"; line 726 is in
  fact the `POP {r4, r5, r6, r7, r8, r9, pc}` tail of
  `HAL_RCC_ClockConfig`, and the wide site is line **739**
  (`LDR r8, .Llit_ps_1`) in `HAL_RCC_MCOConfig` (lines 731-798), same pool
  entry `ps_1` = `0x40023808`. This batch uses line 739 throughout.

### 2.2 The 9 high-register wide sites and negative results

Line numbers are from the freshly built ON `-S`; address / pool address /
distance come from the per-line layout model; "outcome" is what the
section 2.3 rules do.

| # | TU / function | line | instruction | pool entry (value / marker) | addr / pool / dist | other uses in function | outcome |
| ---: | --- | ---: | --- | --- | --- | --- | --- |
| 1 | `dma_ex` / `HAL_DMAEx_MultiBufferStart_IT` | 69 | `LDR r9, .Llit_ps_0` | `ps_0` `0x40026010` unmarked | 92 / 1064 / 972 | 67 PUSH, 150 `MOV r2, r9`, 902 POP (only these) | **R29b -4 B** |
| 2 | same | 152 | `LDR r12, .Llit_ps_2` | `ps_2` `0x40026458` unmarked | 210 / 1072 / 862 | 155/291/426 `CMP r4, r12`, 587/721 `CMP r5, r12` (5 CMPs) | excluded |
| 3 | same | 156 | `LDR r10, .Llit_ps_3` | `ps_3` `0x4002640c` unmarked | 218 / 1076 / 858 | 157 `MOV r5, r10`, 617/751 `STR r0, [r10, #0]` | **R29d -4 B** (R29c alone net 0, rejected) |
| 4 | `flash` / `HAL_FLASH_Program` | 17 | `LDR r8, .Llit_ps_0` | `ps_0` `0x20000000` `.arkdataw` | 12 / 772 / 760 | 18 `LDR r0, [r8, #24]`, 25/72 `STR r0, [r8, #24]` | **R29a type 2 -4 B** |
| 5 | `flash_ex` / `HAL_FLASHEx_Erase` | 34 | `LDR r8, .Llit_ps_1` | `ps_1` `0x40023c10` unmarked | 40 / 856 / 816 | 42 `MOV r4, r8`, 72 `LDR r0, [r8, #0]`, 74 `STR r1, [r8]` | **R29d -8 B** |
| 6 | `rcc` / `HAL_RCC_OscConfig` | 29 | `LDR r11, .Llit_ps_0` | `ps_0` `0x40023800` unmarked | 18 / 1724 / 1706 | 30/126/182 `MOV r5, r11`; 87/108/168/196/411 `LDR r6, [r11, #0]`; 449/470 `LDR r5, [r11, #0]` | excluded (R29c/R29d candidates rejected) |
| 7 | same | 293 | `LDR r8, .Llit_ps_7` | `ps_7` `0x40007000` unmarked | 420 / 1740 / 1320 | 294 `MOV r7, r8`; 295/299 `[r7]`; 297 BMI->317; 300 BL; 301 `MOV r7, r0`; 303 `[r8]`; 305 BMI->317; 307 `SUB r1, r0, r7`; 309 BHI->epi; 312 B->303 | **R29e + R29f -4 B** |
| 8 | `rcc` / `HAL_RCC_MCOConfig` | 739 | `LDR r8, .Llit_ps_1` | `ps_1` `0x40023808` unmarked | 1154 / 1728 / 574 | 733 PUSH, 748/775 `MOV r6, r8`, 796 POP (only these) | **R29b -4 B** |
| 9 | `ll_utils` / `UTILS_EnablePLLAndSwitchSystem` | 360 | `LDR r10, .Llit_ps_5` | `ps_5` `0x00000000` `.arkdatasymw SystemCoreClock` | 496 / 648 / 152 | 361 `LDR r0, [r10]`, 416 `MOV r4, r10` | **R29a type 1 -4 B** |

Negative results:

1. **High-register wide sites cannot be narrowed directly**: the 16-bit
   `LDR (literal)` T1 encoding supports only low registers; becoming 2 B
   requires loading the address into a low register and bridging (R29).
2. **`dma_ex` 152 / `r12` excluded**: besides the site, `r12` is only
   read by 5 `CMP`s (`CMP r4, r12` / `CMP r5, r12`) spread over the second
   half of the function (lines 155-721); there is no single-point
   low-register decomposition (CMP low/high register encodings plus the 5
   scattered branches), so no valid candidate is constructed.
3. **`rcc` 29 / `r11` excluded**: `r11` has 3 copies and 7 `[r11, #0]`
   base loads spread over the whole function; R29e is rejected because
   `r11` is still live at the `BPL` target (line 126 `MOV r5, r11`); the
   R29d and R29c candidates write `LDR r5/r0, .Llit_ps_0` whose distance
   to the pool is 1,706 B, beyond 1020 B (4 B), rejected by the common
   validation; no safe scheme.
4. **`dma_ex` 156 / `r10` is hit by R29d**: shape is 1 copy (157
   `MOV r5, r10`) plus 2 one-item base blocks (617, 751
   `STR r0, [r10, #0]`); dominance reachable uses = 0, both block-head
   `li` have r1 free and the block `STR` does not touch r1, so scratch =
   r1 (see section 2.4). The R29c adjacent copy swap simulated alone is
   25,417 text bytes, sha256
   `24703f024858cd929189fb69d3b2cedfdb789759698fc1b8f5a752e69f0e900a`,
   where the -2 B from the 4->2 B site is absorbed by alignment (code
   1,104 -> 1,104, +0) and would be rejected; but R29d precedes R29c in
   the fixed order, so once R29d hits, the site is no longer processed by
   R29c.
5. **`rcc` 293 without a pool island net 0, rejected**: the R29e candidate
   text is 25,950 bytes, sha256
   `ca5b0b4fc01af3e73d2c981dd2f409ed8e8783d1fde7424c70d7548462527736`;
   the site `LDR r7, .Llit_ps_7` is still 4 B (pool distance 1,316 B >
   1020 B) and code stays 1,800 -> 1,800 (+0), rejected; only the R29f
   pool island move yields -4 B.

### 2.3 Candidate rule family R29a-R29f (design frozen in section 3.3)

**Common preconditions**:

- Runs only inside the `-fopt-tidy` text pass; function ranges are paired
  by `.cfi_startproc`..`.cfi_endproc`.
- **Site**: a line `LDR rH, .Llit_ps_N` inside a function range (strict
  parse as `tlf_ldr_lab_parse`: `LDR <reg>, <label>`, only whitespace after
  the label), `rH` high register `r8..r12`; the label starts with
  `.Llit_ps_`, resolves to a pool entry with a valid `.word` value, and
  the current layout gives `rec == 4`.
- Non-move rules (R29a-R29e) allow the source pool entry to carry an
  `.arkdata*` marker; they never delete, clear or rewrite the source pool
  word (source `ps_*` label and `.word` stay). R29f requires an unmarked
  source entry.
- **Fixed attempt order**: for a site try **R29b -> R29a (type 1 before
  type 2) -> R29e (without pool island first, then with R29f) -> R29d ->
  R29c**, taking the first rule that passes all candidate checks; at most
  one edit per round, whole TU iterated to a fixpoint (cap 16 rounds).
- **Dominance condition** ("the site dominates" below): after removing the
  site item, no use item of rH is reachable from the function entry along
  the CFG (`succ`) (a use is an item whose `R|W` contains rH and which is
  not a PUSH/POP register list). Every path to an rH use goes through the
  site.
- **Deleted instruction lines become empty lines** (`""`, newline kept);
  newly inserted lines are indented by 4 spaces; rewritten lines keep
  their original indentation and spelling, replacing only the necessary
  register/label tokens (e.g. `LDR r0, [r10]` -> `LDR r0, [r0]`, no
  `, #0` added).
- **Candidate validation (acceptance)**: the candidate line array is
  re-laid-out by `df_layout_text` and must satisfy both:
  1. candidate TU code total **strictly smaller** than current code total;
  2. every newly written or narrowed literal `LDR` line (rewritten site
     line, rewritten copy lines, R29a type 1 base line, R29d inserted
     `LDR rS`) and every narrowed base-access line (base changed from a
     high to a low register) has `rec == 2` in the new layout.
  Otherwise the candidate is discarded and the text stays unchanged.

Rules:

- **R29b copy elimination**:
  - Shape: every reference to rH in the function (excluding PUSH/POP
    register lists) is exactly the site line plus k >= 1 `MOV rL, rH`
    lines (`rL` low register, normal line `tlf_line_is_norm`), all after
    the site and before the POP that writes rH (a POP with `pc` or a
    register list containing rH); the site dominates these copies.
  - If rH is in the call-clobber set `{r0, r1, r2, r3, r12, lr}`, no CALL
    item may lie between the site and any copy; `r8..r11` are
    callee-saved and unrestricted (`dma_ex` line 149 `BL
    DMA_MultiBufferSetConfig` lies between the r9 site 69 and copy 150,
    which must be allowed).
  - Transform: blank the site line; each copy line becomes
    `    LDR rL, <lit>`.
  - Hits: `dma_ex` 69 (1 copy: 150), `rcc` 739 (2 copies: 748, 775).
- **R29a adjacent base-load fusion**:
  - Shape: the line right after the site (line +1, must be an instruction
    item; no label / blank / comment / `.loc` in between) is `LDR rD, [rH]`
    or `LDR rD, [rH, #imm]`, `rD` low register, `imm` a multiple of 4
    with `0 <= imm <= 124`, rH only a base there.
  - **Type 1** (tried first): every other reference to rH (PUSH/POP
    excepted) is exactly k >= 1 `MOV rL, rH` copies (low register, normal
    line, after the site and before the POP that writes rH), dominated by
    the site; if rH is in the clobber set, no CALL between the site and
    the copies. Transform: the site line becomes `    LDR rD, <lit>`; the
    base line only changes its base register rH to rD (`[rH]`->`[rD]`,
    `[rH, #imm]`->`[rD, #imm]`, spelling kept); each copy line becomes
    `    LDR rL, <lit>`. Hit: `ll_utils` 360.
  - **Type 2** (when type 1 does not hold): rH's other references are
    unrestricted (rH may stay in use afterwards). Transform: the site and
    base lines (two lines) become three lines:
    ```
        LDR rD, <lit>
        MOV rH, rD
        LDR rD, [rD] / [rD, #imm]
    ```
    The third line only changes the base rH to rD. Hit: `flash` 17
    (rD = r0, rH = r8, `[r8, #24]`->`[r0, #24]`).
- **R29c adjacent copy swap**:
  - Shape: the line right after the site is `MOV rL, rH` (`rL` low
    register, normal line).
  - Transform: the two lines become `    LDR rL, <lit>` /
    `    MOV rH, rL` (adjacent lines, final state rL = rH = constant as
    in the original two lines; the intermediate state is unobservable).
  - No extra restriction on later uses; acceptance is decided by the
    common validation. The `dma_ex` 156 R29c-only candidate is net 0 and
    would be rejected, but R29d hits that site first in the fixed order
    (negative result 4, section 2.4).
- **R29d base read-write block sinking**:
  - Shape: every other reference to rH in the function (PUSH/POP and the
    site line excepted) is exactly: k >= 1 copies `MOV rL, rH` (low
    register, normal line, after the site and before the POP that writes
    rH), and m >= 1 base accesses `LDR/STR rD, [rH]` or `[rH, #imm]`
    (`imm` a multiple of 4 in 0..124, rH only a base); no other rH
    occurrence; the site dominates these references (copies and base
    accesses).
  - **Blocks**: in item order, adjacent base accesses (between them only
    kind == 0 ordinary items whose `R|W` mentions neither rH nor the
    candidate scratch, and no label line in between) form one block; a
    block is the item range [first, last].
  - **Scratch choice**: per block pick `rS` = the **first** register in
    `r0..r7` satisfying (a) the block-first item's `li` does not contain
    rS (`fn->li[first] & bit(rS) == 0`) and (b) `R|W` of every item in the
    block excludes rS; if none, discard the whole candidate. `flash_ex`
    gets r2.
  - **Transform**: blank the site line; each copy line becomes
    `    LDR rL, <lit>`; for each block insert `    LDR rS, <lit>`
    before the block-first item line and replace base rH by rS in the
    block's base-access lines (`[r8, #0]`->`[r2, #0]`, `[r8]`->`[r2]`).
  - All blocks are built and validated together; any failure discards the
    whole candidate. Hits: `flash_ex` 34, `dma_ex` 156 (copy 157, blocks
    617 and 751, scratch r1 in both).
- **R29e copy elimination + region swap**:
  - Shape: the line right after the site is `MOV rL, rH` (`rL` low
    register, normal line).
  - `d` = the first item after the copy that writes rL (`W & bit(rL)`);
    d must exist, `R(d)` must exclude rL and rH, d is kind == 0, its line
    is normal and not yet edited.
  - **Interval** (copy + 1 .. d - 1): no item's `R|W` mentions rH; no
    item writes rL; no PUSH/POP mentions rL/rH; no kind 5/6; for a branch
    (kind 1/2/3) with target t: if t is outside the interval require
    `fn->li[t] & bit(rH) == 0` (rL keeps its value and may stay live), if
    t is inside the interval only t == d is allowed; a CALL that clobbers
    rL or rH is rejected (`rcc` interval 295-300 contains 300
    `BL HAL_GetTick`; r7/r8 are not in the clobber set, allowed); no
    label line inside the interval.
  - **Region** (BFS from d): start at d and expand along `succ`; node x
    with `fn->li[x] & (bit(rL)|bit(rH))` non-zero is included and its
    successors expanded. All region nodes reject: kind 5/6, PUSH/POP
    mentioning rL/rH, CALL clobbering rL/rH, already edited lines.
    Region boundary: for an edge from a region node to a target t outside
    the region require `fn->li[t] & (bit(rL)|bit(rH)) == 0`; a predecessor
    outside the region entering it is only allowed as `d - 1` (the
    fallthrough item immediately before d); predecessors of interval items
    come only from the copy or from inside the interval (no external jump
    into the middle). `rcc` yields region
    `{301, 303, 304, 305, 306, 307, 308, 309, 312}`.
  - **Transform**: blank the copy line; the site line rH -> rL
    (`LDR rH, <lit>` -> `LDR rL, <lit>`); every region item line swaps
    rL <-> rH by word-boundary tokens (301 `MOV r7, r0`->`MOV r8, r0`,
    303 `LDR r0, [r8, #0]`->`[r7, #0]`, 307 `SUB r1, r0, r7`->
    `SUB r1, r0, r8`, etc.; the swap uses a temporary token in two
    steps). Hit: `rcc` 293.
  - The candidate without a pool island fails the common validation
    because the site line has `rec == 4` (negative result 5); then R29f
    retries.
- **R29f pool island move (R29e only)**:
  - Trigger: **only** when an R29e candidate fails validation because the
    site line has `rec != 2` (pool word beyond narrow `LDR` reach); no
    other rule triggers it.
  - Source entry requirements: valid `.word` value, **no `.arkdata*`
    marker**, and apart from the source label line, source `.word` line
    and the site line, no line in the whole TU mentions the label at word
    boundaries (`nother == 0`; `rcc` `ps_7` is referenced only by line 293).
  - **Dead slot choice**: the **first** `.align 4` line in TU line order
    (top to bottom) satisfying: skipping blank and label lines upward,
    the first instruction reached is terminal (`df_is_terminal_p`); between
    that terminal and the `.align 4` line there are only blank/label
    lines; every label in between is unreferenced in the whole TU. `rcc`
    first qualifies at line 424 (the `.align 4` after `B .Ltail_0`; labels
    422/423 unreferenced); later 533, 559 etc. are not selected even if
    they qualify (must be the first top-down).
  - **Transform**: after that `.align 4` line insert two lines `<lab>:`
    (column 0) and `    .word 0x%08x` (4-space indent, lowercase 8 hex
    digits, same value as the source word); **delete whole** the source
    pool tail `<lab>:` and `    .word 0x%08x` lines (including newlines,
    a real deletion, not blanking). The island candidate is re-laid-out
    with `df_layout_text`; accepted only if the site line has `rec == 2`
    and code strictly shrinks.
  - Hit: `rcc` 293 (`ps_7` = `0x40007000` moved after `.align 4` line
    424; source pool tail lines 1136-1137 deleted).

### 2.4 Exact simulation and reassembly verification

The original text of the 5 affected TUs, edited per the section 2.3
rules, is really reassembled with
`arkcc.exe -target arm -mcpu Cortex-M4 -D STM32F401xE -D USE_HAL_DRIVER
--reloc-data -O2 -c -o x.o x.s` and accounted by the layout model:

| TU | S228 ON insns / code / text | S229 simulated insns / code / text | delta insns / code / text | ON text sha256 |
| --- | --- | --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 473 / 1,104 / 25,418 | **473 / 1,096 / 25,432** | 0 / -8 B / +14 | `d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b` |
| `stm32f4xx_hal_flash.c` | 329 / 812 / 12,782 | **330 / 808 / 12,797** | +1 / -4 B / +15 | `e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec` |
| `stm32f4xx_hal_flash_ex.c` | 357 / 884 / 12,715 | **357 / 876 / 12,724** | 0 / -8 B / +9 | `f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340` |
| `stm32f4xx_hal_rcc.c` | 714 / 1,800 / 25,964 | **712 / 1,792 / 25,944** | -2 / -8 B / -20 | `8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6` |
| `stm32f4xx_ll_utils.c` | 270 / 684 / 11,064 | **270 / 680 / 11,069** | 0 / -4 B / +5 | `e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660` |

Per-unit notes:

- **`dma_ex`** (R29b site 69 + R29d site 156):
  - R29b: line 69 blanked; line 150 `    MOV r2, r9` ->
    `    LDR r2, .Llit_ps_0`. With this step alone: 472 / 1,100 / 25,404
    (sha
    `8584806c4e553f7b9bc7d32329875a2792806da613e3b99ccd084b96604b511f`),
    4 B instructions 29->28, 2 B instructions stay 444, total -1; align
    points (904/956), (971/1048), (983/1064) -> (904/952), (971/1044),
    (983/1060), code -4; text -14.
  - R29d: line 156 blanked; line 157 `    MOV r5, r10` ->
    `    LDR r5, .Llit_ps_3`; the two one-item base blocks (617, 751,
    scratch r1) each insert `    LDR r1, .Llit_ps_3` before
    `    STR r0, [r10, #0]` and rewrite it to `    STR r0, [r1, #0]`.
    Relative to the R29b-only text: 4 B instructions 28->25, 2 B
    444->448, total +1; align points (904/952), (971/1044), (983/1060)
    -> (906/948), (973/1040), (985/1056), code 1,100->1,096 (this step
    another -4); text 25,404->25,432 (+28).
  - Combined final state: 473 / 1,096 / 25,432 (delta 0 / -8 B / +14),
    sha256
    `d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b`.
- **`flash`** (R29a type 2, site 17): lines 17-18 become three lines
  `    LDR r0, .Llit_ps_0` / `    MOV r8, r0` / `    LDR r0, [r0, #24]`.
  4 B instructions 53->51, 2 B 276->279, total +1; align points
  (323/452), (535/772) -> (324/448), (536/768), code -4; text +15 (+1
  line).
- **`flash_ex`** (R29d, site 34): line 34 blanked; line 42
  `    MOV r4, r8` -> `    LDR r4, .Llit_ps_1`; lines 72-74 become four
  lines `    LDR r2, .Llit_ps_1` / `    LDR r0, [r2, #0]` /
  `    BIC r1, r0, #250` / `    STR r1, [r2]` (one line inserted at the
  block head, three base r8->r2). 4 B instructions 65->62, 2 B 292->295,
  total instructions unchanged; align points (380/612), (554/852) ->
  (381/604), (555/844), code -8; text +9.
- **`rcc`** (R29b site 739 + R29e/R29f site 293; bottom-up visits
  `HAL_RCC_MCOConfig` first, then `HAL_RCC_OscConfig`):
  - R29b: 739 blanked; 748 and 775 `    MOV r6, r8` ->
    `    LDR r6, .Llit_ps_1`;
  - R29e: 293 `LDR r8, .Llit_ps_7` -> `LDR r7, .Llit_ps_7`; 294 blanked;
    region 301/303/307 swap r7<->r8 (`MOV r8, r0`, `LDR r0, [r7, #0]`,
    `SUB r1, r0, r8`);
  - R29f: after dead-slot line 424 `.align 4` insert `.Llit_ps_7:` and
    `    .word 0x40007000`; delete source pool tail lines 1136-1137
    `.Llit_ps_7:` and `    .word 0x40007000` whole.
  - 4 B instructions 132->130, 2 B stay 582, total -2; align points
    (424/636), (533/816), (559/856), (672/1032), (1121/1724) ->
    (424/632), (535/816), (561/856), (674/1032), (1123/1720) (the island
    insertion shifts the last four align lines by +2); code 1800->1792
    (R29b -4 + R29e/R29f -4); text -20.
  - Component checks: R29b only (739) -> 713 / 1,796 / 25,958, sha
    `560bb2e269abbed58e7f575d3699c1bf0857337d590ed5a5e362aee609d9ded5`;
    R29e+R29f only (293) -> 713 / 1,796 / 25,950, sha
    `fbf6549524df870fbb2be3205ccfb9e3860e84c20b6b88044bcedf32a3f3340e`;
    R29b+R29e without pool island -> 712 / 1,796 / 25,944, sha
    `187b7f721e60bfeab2c51c7b214bac17909cc4b4d55234cd87cd3c1eb1bf745c`
    (rejected, see below); R29b+R29e+R29f = final 712 / 1,792 / 25,944,
    sha `8e3ac0d5...`.
- **`ll_utils`** (R29a type 1, site 360): lines 360-361 become two lines
  `    LDR r0, .Llit_ps_5` / `    LDR r0, [r0]`; line 416
  `    MOV r4, r10` -> `    LDR r4, .Llit_ps_5`. 4 B instructions 44->42,
  2 B 226->228, total instructions unchanged; align point (434/628) ->
  (434/624), code -4; text +5.

Negative values (all rejected by the acceptance condition; text
unchanged):

- `dma_ex` R29c alone (156): 473 / 1,104 / 25,417, sha
  `24703f024858cd929189fb69d3b2cedfdb789759698fc1b8f5a752e69f0e900a`
  (code +0); E1+R29c together: 472 / 1,100 / 25,403, sha
  `bb60d9f115ad656580c2ae9d6cd041226860bc2cbdd333c3a12340a40e80ec866`
  (R29c adds no code gain and fails the shape's strict-shrink validation,
  rejected). In the fixed order R29d precedes R29c and hits 156, so these
  two values are recorded only as R29c-alone negative results.
- `rcc` R29e without pool island: 714->713 instructions, code 1,800 (+0),
  text 25,950, sha `ca5b0b4f...`, rejected; R29b+R29e without pool
  island: 712 / 1,796 / 25,944, sha `187b7f72...`, rejected.
- Source pool words: no non-move rule touches a source `.word`; `rcc`
  `ps_7` is the only moved pool entry (unmarked, single reference).

### 2.5 Directions not included

- `dma_ex` 152 / `r12` (5 CMPs, negative result 2).
- `rcc` 29 / `r11` (R29e branch target keeps `r11` live; R29c/R29d
  candidates rejected by the 1,706 B pool distance, negative result 3).
- `rcc` 293 without pool island (net 0, rejected, negative result 5).
- Others: no cleanup of unreferenced source pool words (source `ps_*`
  label and `.word` stay); no moving `.arkdata*`-marked pool words; no
  `.Llit_lp_*` source; no cross-function handling; no zero-copy dead
  load; no low-register wide sites (already covered by S228 R28).

### 2.6 Expected totals (re-measured after implementation)

| TU | S228 ON insns / code / text | S229 expected insns / code / text | delta | basis |
| --- | --- | --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 473 / 1,104 / 25,418 | 473 / 1,096 / 25,432 | 0 / -8 B / +14 | R29b (69) + R29d (156) |
| `stm32f4xx_hal_flash.c` | 329 / 812 / 12,782 | 330 / 808 / 12,797 | +1 / -4 B / +15 | R29a type 2 (17) |
| `stm32f4xx_hal_flash_ex.c` | 357 / 884 / 12,715 | 357 / 876 / 12,724 | 0 / -8 B / +9 | R29d (34) |
| `stm32f4xx_hal_rcc.c` | 714 / 1,800 / 25,964 | 712 / 1,792 / 25,944 | -2 / -8 B / -20 | R29b (739) + R29e/R29f (293) |
| `stm32f4xx_ll_utils.c` | 270 / 684 / 11,064 | 270 / 680 / 11,069 | 0 / -4 B / +5 | R29a type 1 (360) |
| other 90 TUs | - | unchanged | 0 | - |
| total | 4,848 / 11,952 / 199,323 | **4,847 / 11,920 / 199,346** | **-1 / -32 B / +23** | |

---

## 3. Frozen criteria (fixed before implementation, not revised after reading results)

1. **Flags and hookup**: **no new flag, no new switch**; R29 joins the
   existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`).
   - Add `static void ark_hireglit_text(AsmBuffer *b);` next to the
     forward declarations of `ark_locpool_text` / `ark_tidy_text`.
   - In `codegen_arm`, after the `ark_locpool_text(&buf)` call, call
     `ark_hireglit_text(&buf);` under the same
     `#if ARKCC_FEATURE_OPT_TIDY && ARKCC_FEATURE_OPT_TAILFOLD` guard and
     the same `enable_opt_tidy && buf.len > 0` condition.
   - Place the definition after `ark_locpool_text` and before
     `#endif /* ARKCC_FEATURE_OPT_TIDY */`.
   - `-fno-opt-tidy` still guarantees **off-is-off**: OFF arm byte
     identical (4,923 / 12,192 / 200,519).
   - Touch only `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts and `docs/S229HIREGLIT*.md`; no config / main /
     preset / `Makefile` flag table changes; `arkcc.exe` build artifact is
     not committed as usual.
2. **Hard readings (expected values; measurement decides; deviations per
   section 3.6)**:
   - 95 TU `-O2` ON arm: expected **4,847 instructions / 11,920 code
     bytes / text filled in from measurement** (expected 199,346); hard
     goal **code <= 11,920 B and strictly below 11,952 B**.
   - Only 5 TUs change (ON tuple / ON text sha256):
     - `stm32f4xx_hal_dma_ex.c`: `(473, 1096, 25432, d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b)`;
     - `stm32f4xx_hal_flash.c`: `(330, 808, 12797, e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec)`;
     - `stm32f4xx_hal_flash_ex.c`: `(357, 876, 12724, f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340)`;
     - `stm32f4xx_hal_rcc.c`: `(712, 1792, 25944, 8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6)`;
     - `stm32f4xx_ll_utils.c`: `(270, 680, 11069, e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660)`.
     Their OFF tuples stay unchanged; the other 90 TUs' ON texts and `-c`
     objects are byte identical; the OFF arm stays 4,923 / 12,192 /
     200,519.
   - Every transformation is limited to the section 2.3 rule shapes:
     site line blanked, copy / base / region line rewrites (register swap
     or label substitution), R29a type 2 two lines -> three lines, R29d
     one inserted `    LDR rS, <lit>` line at the block head, R29f two
     lines `<lab>:` / `    .word ...` inserted after the dead-slot
     `.align 4` while deleting the two source pool tail lines whole; no
     rule-external instruction rewrite, register renumbering, new constant
     value or other pool word addition/removal.
3. **Semantics**: rule family R29a-R29f follows all section 2.3
   conditions and the fixed order (**R29b -> R29a (type 1, then type 2) ->
   R29e (without pool island first, then with R29f) -> R29d -> R29c**);
   at most one edit per round, whole TU iterated to a fixpoint (cap 16
   rounds); a site is a high-register `r8..r12` `LDR rH, .Llit_ps_N`
   line inside a function range (strict parse, only whitespace after the
   label), with a valid pool entry and current `rec == 4`; every use
   rule requires the site to dominate the rH use items; deleted
   instruction lines become empty lines, except R29f which deletes the
   source pool tail two lines whole and inserts the same two lines after
   the dead-slot `.align 4` (dead slot = first qualifying one in TU line
   order top to bottom); the R29e region swap uses word-boundary token
   swaps; a candidate must pass `df_layout_text`: candidate code total
   strictly smaller than current and every new/narrowed literal `LDR`
   line and narrowed base-access line has `rec == 2` in the new layout,
   otherwise the candidate is discarded and the text stays unchanged;
   allocation failure safely abandons the pass without half edits; no
   hard-coded function names/offsets, no disabling other passes, no
   changing fixture expectations to fit, no fixing existing semantic
   defects, no moving `.arkdata*`-marked pool words, no touching the
   existing `.Llit_lp_*` layout, no new warnings.
4. **Tests and pins**:
   - `tests/run_tidy_tests.py`: refresh `ON_PIN` from measurement
     (expected `(4847, 11920, 199346)`), `GOAL` (<= 11,920 B), `saved`
     (expected `272`); `OFF_PIN` must stay unchanged; `CHANGED` refreshes
     the 5 units' ON tuples and sha256 (`dma_ex`, `flash`, `flash_ex`,
     `rcc`, `ll_utils`, expected per section 3.2), the other 10 rows stay;
     still 15 text-changed / 14 code-changed units; `SHAPE` appends R29
     text-shape counts (filled from measurement: e.g. `dma_ex`
     `LDR r9, .Llit_ps_0` 1->0, `MOV r2, r9` 1->0, `LDR r2, .Llit_ps_0`
     0->1, `LDR r10, .Llit_ps_3` 1->0, `MOV r5, r10` 1->0,
     `LDR r5, .Llit_ps_3` 0->1, `LDR r1, .Llit_ps_3` 0->2,
     `STR r0, [r10, #0]` 2->0, `STR r0, [r1, #0]` +2 (existing lines
     17->19); `flash` `LDR r8, .Llit_ps_0` 1->0, `LDR r0, .Llit_ps_0` 0->1,
     `MOV r8, r0` 0->1, `LDR r0, [r0, #24]` 0->1; `flash_ex`
     `LDR r8, .Llit_ps_1` 1->0, `MOV r4, r8` 1->0, `LDR r4, .Llit_ps_1`
     0->1, `LDR r2, .Llit_ps_1` 0->1, `LDR r0, [r2, #0]` 0->1,
     `STR r1, [r2]` 0->1; `rcc` `LDR r8, .Llit_ps_7` 1->0,
     `LDR r7, .Llit_ps_7` 0->1, `MOV r7, r8` 1->0, `MOV r8, r0` 0->1,
     `MOV r7, r0` 1->0, `SUB r1, r0, r7` 1->0, `SUB r1, r0, r8` 0->1,
     `LDR r0, [r8, #0]` / `LDR r0, [r7, #0]` counts as measured,
     `LDR r6, .Llit_ps_1` 0->2, `MOV r6, r8` 2->0, `.Llit_ps_7:` and
     `.word 0x40007000` line counts unchanged (moved); `ll_utils`
     `LDR r10, .Llit_ps_5` 1->0, `LDR r0, .Llit_ps_5` 0->1,
     `LDR r0, [r0]` 0->1, `MOV r4, r10` 1->0, `LDR r4, .Llit_ps_5`
     0->1; exact counts filled from measurement after implementation; no
     existing entry rewritten); `NEG_EXTRA_FIXTURES` adds R29 negative
     fixtures covering: R29a non-adjacent site/base, imm out of range
     (>124 or not a multiple of 4), non-low destination register; R29b
     other rH reference besides copies, copy before the site, clobber-set
     CALL between site and copy; R29c non-adjacent copy; R29d no usable
     scratch, label inside a block, scratch used inside a block, imm out
     of range; R29e interval reads rH or rL, external predecessor into
     the region middle, rH live at a region exit target, interval CALL
     clobber, missing `d`; R29f `.arkdata*`-marked entry, multi-reference
     entry, no qualifying dead slot; plus a net-zero candidate rejected
     with text and code unchanged; both arms (`-fno-opt-tidy` / `-O2`)
     byte identical and same return value (executed when unicorn is
     available). Assertions logic unchanged; docstring gains R29.
   - `tests/run_o2preset_tests.py`, `tests/run_opreset_tests.py`,
     `tests/run_chainpred_tests.py`: if a tidy-carrying arm is affected,
     refresh its pins from measurement (expected -32 B code led by the 5
     units, etc.), no assertion logic change.
5. **Local regressions (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`, `tests/run_install_tests.py
   --arkcc ./arkcc.exe`, `tests/run_linkage_tests.py`,
   `tests/run_partiallink_tests.py`, `tests/run_reloc_text_tests.py`; if
   another script fails from the same transformation, only its pins may
   be refreshed from measurement and no assertion logic may change.
6. **Deviation rule**: if measurement differs from section 3.2, it may
   only come from alignment absorption or conservative skip; total code
   must stay strictly below 11,952 B; only the section 3.2 table TUs may
   change (or truthfully record new changes with attribution); report
   deviations and attribution in section 6; never revise section 3.2
   expectations afterwards.
7. **Build and worktree**: host build 0 new warnings (existing warnings
   kept); existing uncommitted WIP files stay untouched (not committed,
   not reverted, not deleted); no file deletions; no new branch;
   per-file `git add`, no `git add -A`; docs expose no local paths.

---

## 4. Implementation plan

1. In the `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c` (after
   `ark_locpool_text`) add `static void ark_hireglit_text(AsmBuffer *b)`
   using `df_lines_split` / `df_lines_join` / `df_lines_clone` over a line
   array:
   - Text quick screen: enter only when a high-register (`r8..r12`)
     `LDR rH, .Llit_ps_N` line exists (`tlf_ldr_lab_parse` + `df_is_low`).
   - Outer fixpoint (cap 16 rounds): when dirty, join and run
     `df_layout_text` for the current `rec` and code total; collect
     `.cfi_startproc`..`.cfi_endproc` function ranges bottom-up; in each
     function scan sites in line order and try the fixed order
     **R29b -> R29a (type 1/type 2) -> R29e(+R29f) -> R29d -> R29c**;
     build candidates on a `df_lines_clone` copy and validate with
     `df_layout_text` ("candidate code strictly smaller than current" and
     "every new/narrowed literal `LDR` line and narrowed base-access line
     has `rec == 2`"); the first accepted candidate replaces the current
     line array, `dirty = 1`, next round (one edit per round).
   - Reuse existing helpers: `tlf_parse_fn` / `tlf_analyze` /
     `tlf_line_is_norm` / `tlf_ldr_lab_parse` / `tlf_reg_subst` /
     `df_replace_reg_in_line` / `df_is_low` / `df_is_terminal_p` /
     `lpl_scan_pool` / `lpl_find_entry` / `lpl_count_other` /
     `df_contains_word` / `df_layout_text` / `df_lines_*`; register/reference
     sets from `TlfItem` `R`/`W`/`li`/`kind`/`tgt`/`succ`; the site
     dominance check is a BFS "after removing the site, no rH use item is
     reachable from entry".
   - R29f dead slot selection scans `.align 4` lines top to bottom in TU
     line order, verifying with `df_is_terminal_p` and `df_contains_word`
     that labels are unreferenced; island insertion and deletion operate
     on the line array.
   - Write back to `AsmBuffer` like `ark_tidy_text` / `ark_locpool_text`
     (`asmbuf_reserve` + `memcpy` + `b->buf[olen] = 0`, unchanged bytes
     stay untouched); allocation failure safely abandons the pass without
     half edits.
2. Host build `arkcc.exe` (0 new warnings) -> re-measure the 95 TUs
   ON/OFF with the measurement script: check ON `(4847, 11920, 199346)`,
   the 5 unit tuples and sha256 (section 2.4), OFF unchanged (4,923 /
   12,192 / 200,519), the other 90 TUs byte identical -> refresh
   `tests/run_tidy_tests.py` pins/GOAL/saved/CHANGED/SHAPE/negative
   fixtures/docstring and the affected o2preset/opreset/chainpred pins ->
   run section 3.5 local regressions -> fill sections 5/6/7 -> per-file
   commit and push -> deliver size comparison.
3. If measurement differs from section 3.2, record and attribute it per
   section 3.6.

---

## 5. Implementation record and measurements

### 5.1 Source changes

- Only `src/backend/arm/backend_arm.c` changed (net +1,040 lines); the
  config/main/preset/`Makefile` flag table is untouched and no flag or
  switch was added:
  - Forward declaration `static void ark_hireglit_text(AsmBuffer *b);`
    sits with `ark_locpool_text` / `ark_tidy_text` (line 36679); in
    `codegen_arm`, after the `ark_locpool_text(&buf)` call, under the
    same `#if ARKCC_FEATURE_OPT_TIDY && ARKCC_FEATURE_OPT_TAILFOLD` guard
    and the same `enable_opt_tidy && buf.len > 0` condition it calls
    `ark_hireglit_text(&buf);` (line 41278).
  - The definition sits after `ark_locpool_text` and before
    `#endif /* ARKCC_FEATURE_OPT_TIDY */` (lines 62557-63593).
    Structures `HrgIns` / `HrgNeed` / `HrgCand` / `HrgCtx`; candidate
    line copies and validation `hrg_cand_init/free/set/del/ins/need/try`
    (re-layout via `df_layout_text`, requiring candidate code strictly
    smaller than current and `rec == 2` for every new/narrowed literal
    `LDR` line and narrowed base-access line); line rewrites
    `hrg_set_ldr_lit` / `hrg_ins_ldr` / `hrg_replace_reg`; analysis
    helpers `hrg_high_reg` / `hrg_is_pushpop` / `hrg_item_has_reg` /
    `hrg_kill_pop` / `hrg_copy_low` / `hrg_base_item` /
    `hrg_call_between` / `hrg_dominated` / `hrg_swap_regs_line` /
    `hrg_find_dead_slot`; rules `hrg_r29b`, `hrg_r29a_base` /
    `hrg_r29a_type1` / `hrg_r29a_type2` / `hrg_r29a`,
    `hrg_r29e_build` / `hrg_r29e` (including the R29f dead-slot pool
    island), `hrg_r29d`, `hrg_r29c`; drivers `hrg_try_site` (fixed order
    R29b -> R29a type 1/type 2 -> R29e(+R29f) -> R29d -> R29c),
    `hrg_one_round` (at most one accepted edit per round),
    `hrg_quick_screen` (text quick screen for high-register
    `.Llit_ps_*` wide sites) and `ark_hireglit_text` (outer 16-round
    fixpoint over `.cfi_startproc`..`.cfi_endproc` function ranges
    bottom-up; write-back matches the existing tidy passes).
  - Reuses `tlf_parse_fn` / `tlf_analyze` / `tlf_ldr_lab_parse` /
    `df_layout_text` / `df_lines_*` / `lpl_scan_pool` /
    `lpl_find_entry` / `lpl_count_other` / `df_is_terminal_p` /
    `df_contains_word` etc.; allocation failure abandons the pass safely
    without half edits.
  - No hard-coded function names or offsets; other passes, the existing
    `.Llit_lp_*` layout, source pool words and `.arkdata*` markers are
    unchanged; no new flags.
- Host build passes (0 errors); the new S229 range (lines 62557-63593)
  has 0 compiler warnings; pre-existing source warnings are unchanged
  (see section 6.4).

### 5.2 Measured readings (95 TU, `-O2`, `-target arm -mcpu Cortex-M4 --reloc-data`)

| Arm | Insns | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| OFF (`-O2` + 82 explicit flags + `-fno-opt-tidy`) | 4,923 | 12,192 | 200,519 |
| ON (`-O2`, S229) | **4,847** | **11,920** | **199,346** |
| S228 ON (reference) | 4,848 | 11,952 | 199,323 |

- OFF is byte-identical to S228 (off-is-off OK); ON vs S228: -1 insn /
  -32 B (-0.27%) / +23 text bytes; clears the hard goal **code <= 11,920
  B** and matches the section 2.6 / 3.2 expectations item by item.
- Reference: GCC 13.2.1 12,220 B (300 B smaller, 0.9755x); armcc 5.06u7
  13,920 B (0.8563x).
- Relative to S228 only the 5 TUs expected by section 3.2 change (the
  other 90 TUs are byte-identical in `-S` text and `-c` object), matching
  section 2.6:

| TU | S228 ON insns / code / text | S229 ON insns / code / text | Delta | Rules hit | ON text sha256 |
| --- | --- | --- | --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 473 / 1,104 / 25,418 | 473 / 1,096 / 25,432 | 0 / -8 B / +14 | R29b (69) + R29d (156) | `d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b` |
| `stm32f4xx_hal_flash.c` | 329 / 812 / 12,782 | 330 / 808 / 12,797 | +1 / -4 B / +15 | R29a type 2 (17) | `e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec` |
| `stm32f4xx_hal_flash_ex.c` | 357 / 884 / 12,715 | 357 / 876 / 12,724 | 0 / -8 B / +9 | R29d (34) | `f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340` |
| `stm32f4xx_hal_rcc.c` | 714 / 1,800 / 25,964 | 712 / 1,792 / 25,944 | -2 / -8 B / -20 | R29b (739) + R29e/R29f (293) | `8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6` |
| `stm32f4xx_ll_utils.c` | 270 / 684 / 11,064 | 270 / 680 / 11,069 | 0 / -4 B / +5 | R29a type 1 (360) | `e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660` |

- Rule hits (7 sites, 5 TUs): R29b `dma_ex` 69 (copy 150) and `rcc` 739
  (copy 748, 775); R29a type 1 `ll_utils` 360; R29a type 2 `flash` 17;
  R29e + R29f `rcc` 293 (region
  `{301, 303, 304, 305, 306, 307, 308, 309, 312}`, `ps_7` =
  `0x40007000` moved after line 424 `.align 4` and the two pool-tail
  lines deleted); R29d `dma_ex` 156 (copy 157, blocks 617/751, scratch
  r1) and `flash_ex` 34 (scratch r2); R29c has no hits (`dma_ex` 156 is
  handled earlier by R29d in the fixed order). `dma_ex` 152 (r12) and
  `rcc` 29 (r11) are excluded per the section 2.2 negative results; no
  out-of-rule rewrites and no extra pool word additions or deletions.

### 5.3 Tests and pins

- `tests/run_tidy_tests.py`: `ON_PIN=(4847, 11920, 199346)`;
  `OFF_PIN=(4923, 12192, 200519)` unchanged; `saved == 272`;
  `GOAL = 11920`; `CHANGED` refreshes only the ON tuple and sha256 of the
  5 units (`dma_ex`, `flash`, `flash_ex`, `rcc`, `ll_utils`; the other 10
  rows keep their values; still 15 text-changed / 14 code-changed units);
  `SHAPE` appends 36 R29 shape counts for those 5 units (`dma_ex` 9,
  `flash` 4, `flash_ex` 6, `rcc` 12, `ll_utils` 5; existing entries are
  unchanged, including the 0->1 position assertion that moves `rcc`'s
  `.Llit_ps_7:` / `.word 0x40007000` before `.Llit_lp_0:`);
  `NEG_EXTRA_FIXTURES` adds 23 R29 negative fixtures (all byte-identical
  in text and code across the two arms; after installing unicorn the
  gate was re-run and every fixture also agrees in return value, 512 B
  SRAM snapshot and sp):

| Fixture | Rule / rejection path covered | Two-arm text / code (B) |
| --- | --- | ---: |
| `neg_r29a_gap` | R29a site and base not adjacent | 1,588 / 110 |
| `neg_r29a_imm128` | R29a base offset 128 out of range | 1,589 / 110 |
| `neg_r29a_imm6` | R29a base offset not a multiple of 4 | 1,575 / 110 |
| `neg_r29a_highdst` | R29a destination register not low | 1,593 / 110 |
| `neg_r29b_extra` | R29b has another rH reference besides the copy | 1,402 / 86 |
| `neg_r29b_copybefore` | R29b copy before the site | 1,509 / 98 |
| `neg_r29b_call` | R29b clobbering CALL between site and copy | 1,691 / 1,294 |
| `neg_r29c_gap` | R29c non-adjacent copy | 1,390 / 86 |
| `neg_r29c_net0` | net-0 candidate rejected (`dma_ex` 156-like R29c single candidate) | 1,551 / 1,290 |
| `neg_r29d_noscratch` | R29d no free scratch | 1,668 / 114 |
| `neg_r29d_label` | R29d label between blocks splits the block, second block has no scratch | 1,684 / 118 |
| `neg_r29d_blkuse` | R29d block uses the candidate scratch | 1,646 / 114 |
| `neg_r29d_imm128` | R29d base offset 128 out of range | 1,466 / 94 |
| `neg_r29d_imm2` | R29d base offset not a multiple of 4 | 1,452 / 94 |
| `neg_r29f_marked` | R29f source pool word carries `.arkdata*` markers | 1,974 / 1,310 |
| `neg_r29f_multi` | R29f source pool label multiply referenced (`nother > 0`) | 1,806 / 1,306 |
| `neg_r29f_noslot` | R29f no eligible dead slot | 1,634 / 1,298 |
| `neg_r29e_intrh` | R29e region reads rH | 1,628 / 1,298 |
| `neg_r29e_rl` | R29e region reads rL (section 6.1 item 4, stacked with the `d` rejection reason) | 1,595 / 1,298 |
| `neg_r29e_pred` | R29e predecessor outside the region enters mid-region | 1,683 / 1,306 |
| `neg_r29e_out` | R29e region exit target still lives in rH/rL (section 6.1 item 6, rejected after BFS pulls in the NOP block) | 1,677 / 1,306 |
| `neg_r29e_regcall` | R29e region node CALL clobbers rH/rL | 1,767 / 1,302 |
| `neg_r29e_nod` | R29e no `d` (later item writing rL) | 1,563 / 1,294 |

  The docstring adds the R29 rule description and the negative fixture
  list; assertion logic is unchanged.
- `tests/run_o2preset_tests.py`: refreshes `OFF_PIN=(4954, 12160, 204909)`,
  `ON_PIN=(4847, 11920, 199346)`, `O2NOFOLD_PIN=(5601, 14192, 225343)`,
  `NOINLINE1_PIN=(4890, 12016, 203092)`, `NODEADLOAD_PIN=(4874, 11984, 200441)`,
  `NORELOAD_PIN=(4884, 12000, 200096)` (`O2NOALL_PIN` unchanged); `CHANGED`
  refreshes both arms of the 5 units (the tidy-carrying OFF arm moves too:
  `dma_ex` code 1,184->1,176 / text 26,598->26,612, `flash` 820->816 /
  12,870->12,885, `flash_ex` 936->932 / 14,180->14,189, `rcc` 1,804->1,796
  / 25,984->25,964, `ll_utils` unchanged at 720 / 12,296) plus the ON
  tuple/sha256; the detail string becomes
  `'insns -107, code -240 B, text -5,563'`.
- `tests/run_opreset_tests.py`: refreshes `O2/O3=(4847, 11920, 199346)`,
  `O2nofold=(5601, 14192, 225343)`, `O1all=(5031, 12400, 208268)`;
  `O0`/`O1`/`O2noall` unchanged.
- `tests/run_chainpred_tests.py`: `CROP_PIN=(4988, 12232, 214030)`
  (cropped build still has tidy on); `OFF_PIN`/`ON_PIN` (tidy off)
  unchanged.

### 5.4 Local regressions

| Script | Result |
| --- | --- |
| `tests/run_tidy_tests.py` | all checks passed (0 skipped, 122 ok; includes unicorn runtime consistency for the 23 R29 negative fixtures) |
| `tests/run_o2preset_tests.py` | all checks passed (0 skipped) |
| `tests/run_opreset_tests.py` | all checks passed (0 skipped) |
| `tests/run_chainpred_tests.py` | all checks passed (0 skipped) |
| `tests/run_reload_tests.py` | all checks passed (2 skipped: Rule N positive / label-between-pair negative, same as S228) |
| `tests/run_install_tests.py --arkcc ./arkcc.exe` | all checks passed (includes unicorn running the install-tree program returning 181) |
| `tests/run_linkage_tests.py` | exit 0 (1 skip: no arm-none-eabi binutils) |
| `tests/run_partiallink_tests.py` | all checks passed (0 skipped) |
| `tests/run_reloc_text_tests.py` | all --reloc-text checks passed |

The full `make test` was not run (requires a separate request).

---

## 6. Criteria revisions and deviations

### 6.1 Implementation boundaries against the frozen text of section 2.3 (no rule semantics relaxed)

1. **R29d scratch liveness set**: section 2.3 says `fn->li[first]`; the
   implementation uses `fn->li2[first]` (the `tlf_R2` view: CALL argument
   registers count as reads, more conservative); it can only reject more,
   never accept more; `dma_ex`/`flash_ex` results across the 95 TUs are
   unchanged.
2. **R29e region exit target check unreachable**: the rejection branch
   `!inreg[t] && (fn->li[t] & (lbit | hbit)) != 0` required by section
   2.3 stays in the implementation as a defensive check, but the BFS
   inclusion condition is the same expression, so any target with live
   rL/rH is already included in the region; the branch is therefore
   unreachable; region exit semantics are guaranteed by the BFS closure.
3. **R29e in-interval CALL clobber branch unreachable**: the interval
   loop checks `(R | W) & hbit` and `W & lbit` first; BL's `W` includes
   r0-r3/r12/lr, so a CALL clobbering rL or rH is already rejected by the
   former, and the separate `tlf_call_clobbers_src` branch stays as a
   defensive check; the CALL clobber check inside region nodes is
   reachable and covered by `neg_r29e_regcall`.
4. **"R29e region reads rL" negative fixture**: section 3.4 requires
   this item, but section 2.3 and the implementation only forbid *writes*
   to rL inside the region (reads of rL inside the region are legal, the
   value is unchanged); `neg_r29e_rl` reads rL in the region and stacks
   the rejection reason that `d`'s `R` contains rL, recorded as a
   boundary note.
5. **"R29d label inside a block" negative fixture**: section 3.4 says
   label inside a block; the implementation splits the block at labels
   (it does not reject the whole candidate), covered by
   `neg_r29d_label` (the label splits the two base accesses into blocks
   and the second block has no free scratch).
6. **"rH still live at region exit target" negative fixture**: as in
   item 2 the rejection branch is unreachable; covered by `neg_r29e_out`
   (the region branch target is `NOP` (kind 6); because rH/rL are live
   it is pulled into the region by BFS and then triggers `e reg-kind`).

### 6.2 Criteria check (no deviation from section 3.2)

- ON 4,847 / 11,920 / 199,346, the 5 changed units' ON tuples and
  sha256, OFF 4,923 / 12,192 / 200,519 and the other 90 TUs being
  byte-identical all match section 3.2; no section 3.6 deviation item
  triggered; the hard goal of 11,920 B is met exactly.
- Among the 9 wide sites, 7 are covered by the rules; `dma_ex` 152 and
  `rcc` 29 are excluded per the section 2.2 negative results; no
  out-of-rule rewrites, register renumbering or language/constant
  changes occurred.
- The 23 R29 negative fixtures cover every section 3.4 requirement
  (items 4/5/6 are covered by combined rejection reasons or post-split
  rejection per the section 6.1 implementation boundaries).

### 6.3 Pin refreshes of tidy-carrying arms (permitted by section 3.4)

- All changes come from R29; pins were refreshed only from measurements,
  assertion logic unchanged: o2preset OFF / ON / O2nofold / noinline1 /
  nodeadload / noreload and both arms of the 5 `CHANGED` units, opreset
  O2/O3/O2nofold/O1all, chainpred `CROP_PIN`. In addition the o2preset
  OFF arm (79 explicit flags, including `-fopt-tidy`) is affected by R29
  too: 4,955 -> 4,954 insns (-1), 12,184 -> 12,160 B (-24 B), 204,891 ->
  204,909 B (+18), as expected; the tidy gate's OFF arm (82 explicit
  flags + `-fno-opt-tidy`) does not carry R29 and stays at 4,923 / 12,192
  / 200,519.
- No other script failed from the same transformation.

### 6.4 Build warning conventions

- Host build: 0 errors; pre-existing source warnings 103 (`backend_arm.c`
  101, `preproc.c` 1, `backend_c.c` 1, all in unchanged existing code);
  the new S229 range (lines 62557-63593) has 0 warnings. Same convention
  as S228 section 6.3.

### 6.5 Test environment note

- The test Python environment did not have `unicorn` installed, so the
  runtime semantics section skipped by design; after installing
  `unicorn 2.1.4` this round, `run_tidy_tests.py` and
  `run_install_tests.py` were re-run and the runtime semantics section
  (negative fixture return value / snapshot / sp, install-tree program
  returning 181) actually executed and passed. The earlier `(1 skipped)`
  results of the pin scripts were all due to the missing unicorn and were
  re-confirmed after installation (see section 5.4).

---

## 7. Not done and limitations

- Not included (rule exclusions or deferred to later batches):
  1. the two high-register wide sites `rcc` 29 / `r11` and `dma_ex` 152 /
     `r12` (section 2.2 negative results 2 and 3).
  2. R29f moving source pool words with `.arkdata*` markers (the
     non-moving rules R29a-R29e allow markers; R29f requires none).
  3. R29c had 0 hits this batch (`dma_ex` 156 is handled earlier by R29d
     in the fixed order); net-0 candidates are rejected by generic
     validation.
  4. Conservative/unreachable branches have no dedicated fixtures: R29e
     region exit rH/rL live, in-interval CALL clobber (section 6.1 items
     2, 3); R29d label-inside-block is handled by block splitting
     (section 6.1 item 5).
  5. S228 leftovers (marked pool words, `nother > 0 && nsites < 3`
     grouping, net-0 candidates, empty `.Llit_lp_*` cleanup, etc.) stay
     unchanged.
- Limitations:
  - Conclusions hold only for the 95 TU / this flag set / the current
    codegen.
  - R29 works only inside `-fopt-tidy`, within function ranges, on
    high-register `r8..r12` `.Llit_ps_*` wide sites; at most one edit per
    round, 16-round fixpoint; a candidate must have strictly smaller
    total code and `rec == 2` on every new/narrowed literal `LDR` and
    narrowed base-access line, otherwise it is rejected and text is
    unchanged.
  - The full `make test` was not run (requires a separate request).
  - `run_linkage_tests.py` skips 1 item for the assembly link section
    (no arm-none-eabi binutils); `run_reload_tests.py` skips the same 2
    pre-existing fixtures as S228.
