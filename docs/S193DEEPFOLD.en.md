# S193: Deep folding -- high-register web demotion and PUSH/POP trim, strict two-address S form, MOVW/address folding, cross-function local literal pool (`-fopt-deepfold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S192 `-fopt-slimfold`, the 95 STM32F4 HAL TUs are at **14,732 B** of code
(5,861 instructions; armcc `-O2` baseline 13,920 B, 812 B / 1.0583x away). Per the
user's instruction this batch **keeps looking for new channels to push from
14,732 B toward 13,920 B**, combining four already-quantified channels into one
fixed-order function-text pass `ark_deepfold_function` (H1 -> H2 -> T -> F1 -> F2,
after `ark_slimfold_function` and before `ark_cbz_prune_function`) plus one TU-level
pass `ark_deepfold_pool_text` (P, after `ark_slimfold_pool_text`), all enabled by
the single flag `-fopt-deepfold`:

- **H1 high-register reaching-def web demotion** (function level, label-aware CFG
  plus register liveness): for every reaching-def web of H in {r8..r12} inside a
  function (merged along CFG edges only where H is live on both sides):
  - the web must not enter from an external live definition (every instruction with
    H in live-in must have its in-block predecessor, or all reachable predecessor
    block tails, inside the web; an H live-in at block-0 entry is refused); the web
    contains no PUSH/POP; it contains at least one instruction that gets narrower
    when H is renamed -- `LDR/LDRB/LDRH/LDRSH/STR/STRB/STRH/CMP/UXTB/UXTH/SXTB/
    SXTH/MOVW`, or `MOV/ADD/SUB/LSL/LSR/ASR/AND/ORR/BIC/EOR/MVN` whose flags are
    dead after that instruction (16-bit forms write flags);
  - candidate webs are processed greedily by descending shrinkable-instruction
    count; for each web pick a low register L that does not appear in
    pin/pout/def/use anywhere in the web: first r4..r7 that appear in both the
    entry PUSH and exit POP lists, then r0..r3; an L already used by an earlier web
    is not reused (no overlap conflicts);
  - rewrite: every operand mentioning H in the web is renamed to L (including
    condition-prefixed instructions and `[rX,#off]` base registers; labels and
    `#imm` untouched).
- **H2 PUSH/POP high-register trim** (right after H1): for each H in {r8..r12}
  that appears in the entry PUSH list, if the function body (excluding PUSH/POP)
  **no longer references H** after H1, remove H from all PUSH/POP lists (keeping
  the order of the rest; the assembler picks 2 B or 4 B encoding from the actual
  list).
- **T strict two-address S form** (function level, CFG + liveness + web rename):
  for every 4 B three-operand instruction `OP rD, rA, rB/#imm` in a function: rD in
  r0..r7; `OP` in {AND,ORR,EOR,BIC,ADD,SUB,LSL,LSR,ASR,MUL} (non-S form, flags
  must be dead after the instruction) or already S
  {ANDS,ORRS,EORS,BICS,ADDS,SUBS,LSLS,LSRS,ASRS,MULS}; an immediate operand is
  only allowed for ADD/SUB in 0..255 with the other source a low register;
  candidate source register S:
  - `AND/ORR/EOR/ADD/MUL`: S=rA (other operand rB) when rA is low and (rB is low or
    ADD's 0..255 immediate); S=rB (other operand rA) when both rA and rB are low;
  - `BIC/SUB/LSL/LSR/ASR`: only S=rA when rA is low and rB is low (SUB also allows
    a 0..255 immediate);
  - **direct D==S**: rewrite in place to two-address `OP(S) rD, other`; S need not
    be dead afterwards;
  - **rename D!=S**: require S not live after the instruction (S not in pout), S
    absent from pin/pout/def/use of every other instruction in the web, D's
    reaching-def web headed by this instruction with no external live entry, and
    the web not claimed by another site; rewrite to `OP(S) S, other` and rename D
    to S in the following web instructions.
  Each site 4 B -> 2 B (shrinkable low-register two-address S form).
- **F1 MOVW small constant -> MOVS** (function level): 4 B `MOVW rD, #imm`
  (rD in r0..r7, 0<=imm<=255, flags dead after the instruction, previous
  instruction not `IT*`) -> 2 B `MOVS rD, #imm`. Flag-dead rule: scan forward in
  the same basic block; a flag reader (conditional branch, `IT*`, `ADC/SBC`,
  `MOVEQ/MOVNE`) means live, a full flag writer means dead; at block end a
  `B/BL/BX/POP` terminator means dead, otherwise live.
- **F2 ADD address folding** (function level): 4 B `ADD rT, rB, #imm` (rT/rB low,
  rT!=rB, imm>0) immediately followed (only non-branch-target labels/pseudos may
  be skipped; a referenced label refuses) by a memory op
  `LDR/STR/LDRB/STRB/LDRH/STRH[/.W] rd, [rT(, #off)]` (rd!=rT, rT dead after the
  memory op): merged offset tot=imm+off must satisfy `LDR/STR`: tot%4==0 and
  tot<=124; `LDRB/STRB`: tot<=31; `LDRH/STRH`: tot%2==0 and tot<=62; rewrite the
  memory op to `MN rd, [rB]` (tot==0) or `MN rd, [rB, #tot]` and delete the ADD
  line (each site 4 B -> 2 B or 6 B -> 4 B).
- **P cross-function local literal pool** (TU level): compute every instruction
  address on the whole TU text using real Thumb widths.
  - candidate sites (4 B, outside IT, first operand low r0..r7, two operands):
    `MOVW rD, #imm` (0<=imm<=0xffff); 4 B `MOV rD, #imm` (numeric immediate);
    `LDR rD, .Llit_*` (label defined in the same unit as a numeric-only `.word`,
    not preceded by an `.arkdata*` marker);
  - anchors: non-IT terminal instructions `B`, `BX`, or `POP` whose register list
    contains `pc`;
  - candidate pair: same TU, site before anchor, original distance <=1012 B, equal
    value;
  - selection: parity-aware iterative greedy (converges in at most 6 rounds). The
    initial anchor pad cost is `(anchor_addr+anchor_size)%4`; each round computes
    for every uncovered site and each (anchor, value)
    `gain = 2*new_sites - 4 - (anchor has no pool yet ? current pad cost : 0)`,
    picks the largest gain > 0 (deterministic order: anchor text order, then value
    ascending), adds the value to that anchor's pool and covers its sites; at
    round end recompute every candidate anchor's actual pad under the current
    layout (after 2 B site rewrites and pool insertions, `pad=end%4`); stop when
    pad costs are unchanged, otherwise iterate;
  - final layout recomputation: covered sites become 2 B `LDR rD, [pc, #imm]`;
    after each anchor's source line and before any following label insert the pool
    block: when `pad==2` first `    .byte 0, 0xbf` (16-bit NOP padding; **never
    `.align`**, to avoid branch relaxation/alignment side effects), then for each
    pool word `.Llit_lp_N:` and `    .word 0x%08x` (N increasing in anchor text
    order then pool-word order); `imm = pool_word_addr - ((new_site_addr + 4) &
    ~3)`, required `0 <= imm <= 1020` and `imm % 4 == 0`; if any site's imm is
    invalid, drop that site's replacement and recompute the layout (never emit an
    out-of-range immediate);
  - conservative bail-out: if the TU contains `.section`/`.data`/`.bss` or an
    unknown section directive, P leaves the whole TU unchanged.

All six rules default off (opt-in); unmatched lines are preserved byte for byte;
if a stage makes no change the whole function text is byte-identical.

## 2. Frozen criteria (before implementation; not changed after reading the numbers)

Corpus and arms: 95 TU, S192 ON complete flags (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold
-fopt-slimfold`) are the **OFF arm** (5,861 instructions / 14,732 code bytes /
241,058 text bytes); **ON arm** = OFF arm + `-fopt-deepfold`. The main measure is
the `-c` object `ARKOBJ2` LE u32 `code_len` at offset 8..12.

1. **Admission bar and position**: ON must save **>=200 B** of total 95 TU code
   bytes over OFF to pass the bar; regardless, per existing convention this batch
   ships **opt-in, off by default**, without changing existing test pins or the
   recommended-config list. No arm may grow any unit's code bytes; **function set
   unchanged** (no function deleted, added, or renamed); **existing label set
   unchanged** (existing labels never renamed/deleted; shrinking an earlier
   function only shifts `.Lcf_` numbering, checked with the existing
   normalization); the only new labels allowed are P's pool labels `.Llit_lp_*`
   and their `.word` lines (normalized away / excluded under `.Llit*` in checks).
   **Instruction-shape rule**: ON instruction count must not exceed OFF; only F2
   may delete instructions (each addrf deletes one `ADD`); the other rules only
   rewrite/narrow, never add instructions. Pre-registered expectation: 95 TU code
   bytes 14,732 -> about **14,512 B** (text-layer combination simulation saves
   220 B), instructions 5,861 -> about **5,856** (-5 F2 ADDs);
   14,512 / 13,920 ~ **1.0425x**, **still not beating armcc** (about 592 B behind).
   If measured <200 B, record the miss honestly without relaxing the bar; if the
   measurement differs from the pre-implementation simulation, fill in the actual
   numbers and explain.
2. **OFF IS OFF**: without the flag and with `-fno-opt-deepfold`, all 95 units are
   byte-identical per unit in `-c` code bytes and `-S` text, and identical to the
   S192 ON arm (5,861 / 14,732 / 241,058); without the flag existing pins hold.
3. **Shape**: ON-vs-OFF `-S` text changes are limited to these six rule classes
   (in H1 -> H2 -> T -> F1 -> F2 -> P order); unmatched lines are byte-identical:
   - **H1**: high-register web operand H -> low register L (no external live entry,
     no PUSH/POP, shrinkable, L free throughout the web);
   - **H2**: delete H from PUSH/POP lists once the body no longer references H;
   - **T**: 4 B three-operand logic/arithmetic/shift/multiply -> 2 B two-address S
     form (direct D==S, or D-web renamed to S; flags/liveness/web conditions hold);
   - **F1**: `MOVW rD,#imm` (low register, <=255, flags dead, non-IT) ->
     `MOVS rD,#imm`;
   - **F2**: `ADD rT,rB,#imm` + memory op `rd,[rT,#off]` (offset in range, rd!=rT,
     rT dead afterwards) -> delete ADD and merge offset into
     `memory op rd,[rB,#imm+off]`;
   - **P**: P candidate sites -> `LDR rD, [pc, #imm]` (2 B), and insert
     `.byte 0, 0xbf` (pad=2) plus `.Llit_lp_N:`/`.word 0x%08x` pool blocks after
     terminal instructions; the span/imm must land on a multiple of 4 in 0..1020
     under the final layout.
4. **Semantics**: executable fixtures cover positive and negative cases for every
   rule (both arms return the same value, 512-byte SRAM snapshot and sp; all 95 TU
   compile):
   - H1 positive: a high-register definition chain in a loop/peripheral access
     demotes to a free low register and narrows, same return value; negative: high
     register live-in at function entry, web crossing PUSH/POP, no shrinkable
     instruction, all low registers live in the web -> byte-identical;
   - H2 positive: high register in PUSH/POP no longer referenced after H1 ->
     deleted, PUSH/POP 4 B -> 2 B, same behaviour and `[sp,#N]` offsets; negative:
     high register still referenced in the body, unpaired PUSH/POP -> unchanged;
   - T positive: `LSL/AND/MUL rD,rA,rB` (low registers, S dead, flags dead) ->
     two-address S form with web rename, same return value; negative: non-S form
     with live flags, high-register operand, source S still live in the D-web ->
     unchanged;
   - F1 positive: `MOVW rD,#small` with dead flags -> `MOVS rD,#small`, same return
     value; negative: immediate >255, live flags (conditional branch right after),
     high register, inside IT -> unchanged;
   - F2 positive: `ADD rT,rB,#imm` + `LDR rd,[rT,#off]` merges offset and deletes
     ADD, same value/SRAM/sp; negative: offset out of range, rd==rT, rT still live
     afterwards, a branch-target label in between -> unchanged;
   - P positive: repeated small constants/literals in one TU before a terminal
     instruction are shared through 2 B `LDR [pc,#imm]`, same value and SRAM and
     smaller code; negative: single use (gain<=0), unequal values, more than
     1020 B apart, anchor inside IT or not a terminal, `.arkdata` symbol pool word
     -> byte-identical.
5. **Cropping**: with `-DARKCC_FEATURE_OPT_DEEPFOLD=0`, `-fopt-deepfold` is refused
   by name (`C3900U`) while `-fno-opt-deepfold` is still accepted; the cropped
   build without the flag matches the full build byte for byte in `-S`/`-c`.

## 3. Pre-implementation quantification (S192 ON 95 TU text + real Thumb width decoding + CFG liveness/web analysis, text rewritten then reassembled)

| Stage | Hits | Standalone/pipeline delta | Notes |
|---|---:|---:|---|
| H1 high-register web demotion | 65 instructions renamed | (with H2) | r8 23 / r9 26 / r10 14 / r12 2 operand renames |
| H2 PUSH/POP trim | 36 list removals | **-52 B** (H1+H2) | r8 10 / r9 4 / r10 14 / r11 2 / r12 6 PUSH/POP list trims |
| T strict two-address S form | 9 sites | -20 B (after H) | `gpio` 8 + `rcc_ex` 1 (`MUL r4,r0,r3`->`MULS r0,r3`), direct 1 / web rename 8 |
| F1 MOVW small constant -> MOVS | 9 sites | (with F2) | `hal` 4, `dma` 1, `flash` 1, `system` 3 |
| F2 ADD address folding | 5 sites | **-32 B** (F1+F2) | `dma` 1, `dma_ex` 1, `rcc` 3 |
| P cross-function local literal pool | 111 sites / 19 anchors / 26 words / 3 pads | **-116 B** | `dma_ex` 89/14/21/1, `flash` 3/1/1/0, `flash_ex` 9/1/1/1, `rcc` 10/3/3/1 |
| **Total (combination simulation, reassembled)** | | **-220 B** | 14,732 -> 14,512 B, instructions 5,861 -> 5,856, 0 assembly failures, no unit grows |

- Sequential measurement: 14,732 -> (H1+H2) 14,680 (-52) -> (T) 14,660 (-20) ->
  (F1+F2) 14,628 (-32) -> (P) **14,512** (-116).
- Combination simulation per-unit code-byte deltas (10 units change, total -220 B;
  the other 85 are unchanged): `hal` 576->568 (-8), `dma` 2,000->1,996 (-4),
  `dma_ex` 2,488->2,392 (-96), `flash` 924->916 (-8), `flash_ex` 1,064->1,052
  (-12), `gpio` 980->944 (-36), `rcc` 2,088->2,052 (-36), `rcc_ex` 1,028->1,016
  (-12), `ll_utils` 804->800 (-4), `system_stm32f4xx` 240->236 (-4).
- Pre-registered expectation: 95 TU code bytes 14,732 -> about **14,512 B**
  (1.0425x armcc), **still not beating armcc 13,920 B** (592 B behind), **above the
  200 B bar** (about 20 B margin).
- Evaluated limits and risks: the C-side width prediction must match the ark
  assembler's actual encoding widths (the main risk of this batch; during
  implementation verify all 95 TU one by one against objdump/annot and
  conservatively refuse any uncertain mnemonic); the assembler does not support
  expression immediates (measured: `[pc, #(expr)]` encodes with imm=0), so P must
  precompute the exact integer imm; P's cross-function insertion extends function
  `.size` text metadata but does not change the code/function/label sets.

## 4. Implementation plan

In `src/backend/arm/backend_arm.c` add two blocks under
`#if ARKCC_FEATURE_OPT_DEEPFOLD`:

- Function-level `ark_deepfold_function(AsmBuffer *b, int from, unsigned retmask)`:
  mirror `ark_slimfold_function`/`lf_prepare` line slicing/rebuilding, reusing the
  shared analysis tools `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/`rg_split_ops`/
  `rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_target_label`/`rg_reads_flags`/
  `rg_writes_flags_def`/`rg_flags_dead_after`/`rg_replace_reg`; fixed order
  H1 -> H2 -> T -> F1 -> F2, re-analyzing the current line array each stage and
  applying changes together; byte-identical function text when no change. H1/T
  need register reaching-def webs and pin/pout liveness (label-aware CFG blocks,
  merging H/D live edges); F1/F2 use `rg_flags_dead_after`/`rg_analyse` live-out.
- TU-level `ark_deepfold_pool_text(AsmBuffer *b)`: mirror `ark_slimfold_pool_text`
  whole-TU text pass, placed at the end of the `codegen_arm` text chain after
  `ark_slimfold_pool_text` (only `g_config.enable_opt_deepfold && buf.len > 0`).
  Parse instruction lines/labels/`.word`, compute each instruction address with a
  width model matching the assembler, run §1 P greedy selection and final layout,
  emit `LDR rD, [pc, #imm]`, `.byte 0, 0xbf` and `.Llit_lp_N:`/`.word`. The width
  prediction reuses/extends `rg_width` and is checked instruction-by-instruction
  against annot3/objdump over the 95 TU during implementation; on
  `.section`/`.data`/`.bss`/unknown directives the whole TU bails out.
- Config wiring (following S190-S192): `ARKCC_FEATURE_OPT_DEEPFOLD` (0 when
  `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT`, else 1),
  `enable_opt_deepfold` (default 0), `-fopt-deepfold`/`-fno-opt-deepfold`,
  `src/main.c` trimmed `C3900U` rejection by name, `Makefile` `test-deepfold`
  (`tests/run_deepfold_tests.py`) added to `test`; default off. Call point: in the
  `codegen_arm` text pass chain after `ark_slimfold_function` and before
  `ark_cbz_prune_function` (`g_config.enable_opt_deepfold && !fn_user_asm`).
- Assembler: no assembler change is expected for this batch (`LDR rD,[pc,#imm]`
  and `.byte 0, 0xbf` are already supported); if implementation finds a gate is
  needed, follow the S190/S191 approach, update `tests/asm_cases/run_asm_cmp.py`,
  and record it truthfully.

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

- 95 TU three arms (OFF arm = S192 ON: `LF.BASE_ARGS + latefold + widthfold +
  bytefold + slimfold`):
  - OFF = **5,861 instructions / 14,732 code bytes / 241,058 text bytes** (same
    as the S192 pin).
  - `-fno-opt-deepfold` is byte-identical to OFF (code and text, all 95 units):
    OFF IS OFF.
  - ON = **5,856 instructions / 14,512 code bytes / 241,721 text bytes**: net
    saving **-220 B (-1.49%)**, instructions **-5** (all from F2 deleting
    `ADD`; the other rules do not change the instruction count).
  - **-220 B clears the frozen 200 B bar (20 B margin)**; but 14,512 / 13,920 =
    **1.0425x**, still **592 B behind**, **armcc still not beaten**; per the
    pre-registration it remains **opt-in, off by default, not in the recommended
    list**.
  - Per-unit code bytes (10 units drop, total -220 B, 0 growth, the other 85
    units byte-identical): `hal` 576->568 (-8), `dma` 2,000->1,996 (-4),
    `dma_ex` 2,488->2,392 (-96), `flash` 924->916 (-8), `flash_ex`
    1,064->1,052 (-12), `gpio` 980->944 (-36), `rcc` 2,088->2,052 (-36),
    `rcc_ex` 1,028->1,016 (-12), `ll_utils` 804->800 (-4), `system_stm32f4xx`
    240->236 (-4). Every unit matches the section 3 pre-implementation
    quantification (total -220 B).
  - Text changes in 11 units (the 10 code-dropping units plus
    `stm32f4xx_hal_exti.c` 8,694->8,692 bytes, where H1 alone renames
    `ORR r12,r1,#1; BLX r12` to r4 with unchanged code bytes); the other 84
    units are byte-identical in text and code; the function set is unchanged in
    all 95 units; the only new labels are `.Llit_lp_*`; OFF pool words are a
    subset of ON pool words.
  - Line-by-line comparison against the pre-implementation offline golden model
    (an independent simulation of the section 1 rules): **0 differences**
    (ignoring `.file` lines).
- Shape tally (per-hunk classification, 0 unclassified): H1=60, H2=22 (36
  PUSH/POP list items deleted), T=9, Tweb=11, F1=9, F2=5, P=111 sites (19 anchor
  blocks, 26 `.Llit_lp_*` labels/words, 3 `.byte 0, 0xbf` pads). Per-unit pins
  live in `tests/run_deepfold_tests.py`.
- Semantic fixtures (emit-and-run, comparing return value, 512-byte SRAM
  snapshot and sp): all six positive fixtures H1/H2/T/F1/F2/P fire and return
  the same answer in both arms; the seven negative fixtures (T source S live,
  T used before CMP, F1 >255, F2 rT live, F2 combined offset >124, P single-use,
  P unequal) are byte-identical in both arms and return the same answer.

## 6. Gate and regression (filled in after implementation)

- Gate: `tests/run_deepfold_tests.py ./arkcc.exe` passes every check (5 explicit
  skips, all because natural C could not produce the corresponding decline
  shape; recorded honestly in the test docstring). Assertions cover OFF IS OFF,
  baseline and ON total pins, the -220 B / 200 B bar / 1.0425x ratio, per-unit
  code and text pins, shape classification and pins, function/label sets,
  `-S`/`-c` code-byte agreement, assembled positive/negative semantic fixtures,
  and the cropped build (`-DARKCC_FEATURE_OPT_DEEPFOLD=0` refuses
  `-fopt-deepfold` by name with `C3900U`, accepts `-fno-opt-deepfold`, and
  writes the same text as the full build without the flag).
- Assembler: `ark_asm_extra_name` now lets through the four core Thumb-1
  two-address S-form mnemonics `LSLS/LSRS/ASRS/MULS` (previously rejected
  because they were missing from the switch list); `SWITCH_CASES` in
  `tests/asm_cases/run_asm_cmp.py` drops those 4 entries in sync (switch list
  now 16 mnemonics, assembled on / rejected off); measured with
  `run_asm_cmp.py --arkcc ./arkcc.exe --gnu-bin ...`: identical=12 differ=0.
- Full `make test`: `MAKE_EXIT=0` (the new `test-deepfold` is wired into the
  `test` list).
- Structural differences from the section 4 plan (rule semantics match sections
  1/2): the implementation is a whole-TU line array `ark_deepfold_text` called
  once at the end of the `codegen_arm` text chain after
  `ark_slimfold_pool_text`, running four stages in order `df_stage_h` (H1+H2),
  `df_stage_t`, `df_stage_f` (F1+F2), `df_stage_p`; before and after each stage
  the current text is re-laid out and re-measured with the assembler's own
  `pass1_a` width recorder (`df_layout_text`), instead of the section 4 plan of
  two entries `ark_deepfold_function` (function level) plus
  `ark_deepfold_pool_text` (TU level); P runs up to 6 parity-aware greedy
  rounds, anchors in text order and values ascending, and if the final layout
  finds any out-of-range site imm or missing pool word (`bad>0`) it abandons
  all P rewrites for that unit; the F/T rules follow the actual section 1
  wording (T allows 0..255 immediates on ADD/SUB; candidate set and S choice as
  in section 1).
- Pre-existing defect (not introduced or changed by this batch): during
  implementation `-fopt-reg16` was found to miscompile the loop-shaped candidate
  H2 fixture (8 u32 values live across a loop): even with `-fopt-deepfold`
  removed from the OFF arm, `LDR r2,[r2,#4]` reads an uninitialised register and
  faults. The H2 positive fixture therefore uses a straight-line fixture
  (PUSH/POP trimmed from `{r4..r10,lr}` to `{r4..r9,lr}`, code 156->152 B, same
  return value). That pre-existing defect is left untouched and recorded for a
  separate follow-up.
