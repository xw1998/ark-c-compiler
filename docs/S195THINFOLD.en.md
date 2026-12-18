# S195: Thin folding -- dead block/dead write elimination, constant-pair and copy/address folding, compare-zero fusion, branch threading and CBZ conversion (`-fopt-thinfold`)

**Status**: pre-registered (criteria frozen before implementation; not changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S194 `-fopt-dupfold`, the 95 STM32F4 HAL TUs are at **14,268 B** of code
(5,762 instructions / 239,803 text bytes; armcc `-O2` baseline 13,920 B, 348 B /
1.0250x away). Per the user's instruction this batch **keeps looking for new
channels to push from 14,268 B toward 13,920 B**, combining 14 independent,
croppable text-level local and control-flow rules into one TU-level text pass
`ark_thinfold_text` ("thin folding"), called once at the end of the `codegen_arm`
text chain after `ark_dupfold_text`, all enabled by the single flag
`-fopt-thinfold`. Inside each function a **fixed-point loop** runs: rebuild
CFG / register liveness / flag liveness, scan the 14 rules in the fixed order,
apply the first hit and restart, until a full round has no hit (at most 2000
rounds); a function with no hit stays byte-identical.

Fixed rule order:
**deadblock -> dead -> const0 -> constpair -> pushpop -> copyfold -> addfold ->
movmerge -> cmp0fuse -> itmovs -> cseadj -> bittest -> thread -> cmpcbz**.

### 1.0 Shared analysis model (used by all 14 rules)

- **Function boundaries**: the TU text is split into function bodies at lines
  that end with `:` after trimming and do not start with `.` (function header
  labels); a body runs from its header line to the line before the next header;
  text outside functions is kept byte-for-byte.
- **Items**: each line of a body parses into a label item (`name:`), an
  instruction item (`MN ops`), or an IT-block item (an `IT*` condition header
  plus the next `len(mn)-1` instruction lines merged into one opaque `ITBLOCK`
  item recording the `span` line numbers, with def/use taken as the union of
  its lines). Only the supported mnemonic set (`KNOWN`: `B/BX/BL/BLX/CBZ/CBNZ/
  PUSH/POP/CMP/CMN/TST/TEQ/DSB/ISB/DMB/NOP/SEV/WFE/WFI/YIELD/CPSID/CPSIE/MOV/
  MOVS/MOVW/MOVT/MOVEQ/MOVNE/MVN/MVNS/UXTB/UXTH/SXTB/SXTH/AND/ORR/BIC/EOR/ANDS/
  ORRS/BICS/EORS/ADD/SUB/ADDS/SUBS/LSL/LSR/ASR/LSLS/LSRS/ASRS/MUL/MULS/UDIV/
  UBFX/LDR/LDRB/LDRH/LDRSH/STR/STRB/STRH` and conditional branches `BEQ..BAL`)
  is parsed. **Any unknown mnemonic, unparseable line or malformed IT block ->
  the whole function is returned unchanged**.
- **Basic blocks and CFG**: a label not referenced by any instruction operand
  (and not starting with `.Llit`) is transparent and does not split a block;
  other labels end the current block and register `label -> next block` as a
  branch target. Terminators are `B`, conditional `B<cond>`, `CBZ/CBNZ`, `BX`,
  and `POP` whose register list contains `pc`; a block ends after them. CFG
  successors: `B` to a local label points at that block (an external-symbol
  tail call is a terminator with no successor and adds r0-r3 uses); conditional
  branches / `CBZ/CBNZ` have target block + fallthrough; `BX` and `POP {...,pc}`
  have none; everything else (including `BL/BLX`) falls through. A block with no
  successor is treated as live-out on r0 (return value); implicit def/use:
  `BL/BLX` define r0-r3/r12/lr and use r0-r3 (`BLX` also reads the target
  register); `BX` reads the target; `PUSH` uses the list; `POP` defines the list
  (pc counts as a use only); `CMP/CMN/TST/TEQ` use operands; `MOVEQ/MOVNE` use
  dest and source and define dest; others use operand positions. `pout` = the
  set of registers live after the instruction.
- **Flag liveness**: backward boolean dataflow over the same CFG. **Defining
  (fdef)**: `BL/BLX`; `CMP/CMN/TST/TEQ`; S-form mnemonics `ADDS/SUBS/MOVS/ANDS/
  ORRS/BICS/EORS/LSLS/LSRS/ASRS/MULS/MVNS/NEGS`; and the 16-bit Thumb forms
  that really write flags (verified instruction by instruction with the
  assembler): `MOV rD,#0..255` (low reg), `MOV rD,rS` (low-low), `MVN` low-low,
  `ADD/SUB rD,rN,#imm` (low-low, imm<=255 when `rD==rN`, else imm<=7) and
  `ADD/SUB rD,rN,rM` (low-low), two-operand `AND/ORR/BIC/EOR` low-low,
  `LSL/LSR/ASR` two-operand low-low, three-operand low-low immediate, and
  three-operand register with `rD==rM` (low-low), two-operand `MUL` low-low.
  **Using (fuse)**: conditional branches, conditional MOV, `IT*`,
  `ADC/ADCS/SBC/SBCS/RSC`; an `ITBLOCK` item counts as both read and write.
  Flags are dead at function exit. `fpout` = flags live after the instruction.
- **Byte-width table** (used only by `cmpcbz`): at pass entry the whole TU text
  is laid out once and each instruction line's byte width recorded (unknown
  lines conservatively 4 B); `cmpcbz` uses that static table to measure the byte
  distance from the branch after `CMP` to the target label. Later rules only
  shorten instructions, so the static table over-estimates and is conservative.

### 1.1 The 14 rules

1. **deadblock**: BFS reachability from the function entry block over the CFG;
   delete every instruction item (for ITBLOCK its entire `span`) in unreachable
   blocks. Only instruction items are deleted; labels and directive lines stay;
   a `B` to an external symbol is a terminator; if a conditional branch /
   `CBZ/CBNZ` / `B` targets a `.L*` not in the function label map, the rule
   gives up (no edit).
2. **dead**: delete a pure single-destination write whose destination is
   r0..r12 (not sp/lr/pc), not in `pout`, and not `(fd && fpout)`; mnemonics:
   `MOV,MOVS,MOVW,UXTB,UXTH,LSL,LSR,ASR,MVN,ORR,ORRS,AND,ANDS,BIC,BICS,EOR,EORS,
   ADD,SUB,ADDS,SUBS,MUL,MULS,UBFX` (**no `UDIV`**, avoiding divide-by-zero trap
   differences).
3. **const0**: forward constant propagation within a block (only constant 0 and
   identical `MOV` immediates): a memory operand `[base, idx]` with `idx` known
   0 is rewritten to `[base]`; `MOV rD,rS` copies a known constant; `MOV
   rD,#imm` (not MOVS) with the same known value and not `(fd && fpout)` is
   deleted; `LSL/LSR/ASR rD,rS,#/reg` with a known-0 source sets rD known 0;
   `MOVW` and any register write clear that register's known value.
4. **constpair**: track known 32-bit constants within a block: `MOVW rD,#lo`
   and `MOVS/MOV rD,#lo` (0..255 low reg) establish the low 16 bits; `MOVT
   rD,#hi` whose high half equals the known value is deleted; `MOVW/MOV/MOVS
   rD,#lo` followed by `MOVT rD,#hi` whose combined value equals the known
   32-bit value deletes both lines (`MOV/MOVS` requires not `(fd && fpout)`);
   `MOV/MOVS rD,#imm` equal to the known value and not `(fd && fpout)` is
   deleted; `MOV rD,rS` copies the known value; other writes clear it.
5. **pushpop**: within one block, a single-register `PUSH {rS}` (rS not sp/pc)
   paired with a later single-register `POP {rD}` (rD not sp/pc), with no
   `PUSH`, `BL/BLX/BX/ITBLOCK`, and no instruction reading or writing sp in
   between. If rS is not written in between: `rD==rS` deletes both lines;
   otherwise the `POP` line becomes `MOV rD, rS` (requires flags dead after the
   POP). If rS is written in between and `rD!=rS`, with rD not read or written
   in between, no flag read/write in between, and flags dead after the POP: the
   `PUSH` line becomes `MOV rD, rS` and the `POP` line is deleted.
6. **copyfold**: within a block, `MOV rT, rB` (`rT!=rB`, rT/rB in r0..r12, not
   sp/lr/pc and rB not pc/lr, and not `fd && fpout`) followed by rewritable
   memory operands `[rT(,#off)]` (base rT, no index) in the block: rewrite each
   base to rB; stop collecting on `STR rT,[rT...]`, any other read or write of
   rT, a write of rB, a `BL/BLX` whose clobber set contains rT/rB, or a `POP`
   writing rT/rB; accumulate exact Thumb width growth `neww-oldw` and give up
   above 2 B; if rT is redefined during the scan (e.g. `LDR rT,[...]`) no
   end-of-block death for rT is required, otherwise rT must not be in the block
   end `pout`; on success delete the `MOV` line and rewrite all matched memory
   lines.
7. **addfold**: within a block, `ADD rT, rB, #imm` (`rT!=rB`, rT/rB in r0..r12,
   not sp/pc/lr, `imm>0`, not `fd && fpout`) followed by rewritable memory
   operands `[rT(,#off)]`: rewrite all to `[rB, #imm+off]` (`tot<=4095`, offset
   omitted when tot==0) and delete the `ADD` line; stop conditions, redefinition
   and block-end death are the same as copyfold, growth <= 2 B.
8. **movmerge**: adjacent `p` immediately followed by `MOV rD, rS` (d!=s, low
   regs, not sp/lr/pc, MOV not `fd && fpout`): p writes only s (`p.d == bit(s)`
   and `p.u` excludes s), `mv.pout` excludes s, and p is not
   `BL/BLX/PUSH/POP/MOVW/MOVT/ITBLOCK` -> rewrite p's destination s to d
   (replacing only the first operand) and delete the `MOV` line.
9. **cmp0fuse**: between `CMP rX,#0` and a following `BEQ/BNE` branch (branch
   `fpout` false) there are only instructions that neither read/write flags nor
   read/write rX; the nearest previous definition p of rX (no flag read/write in
   between) must define rX and not read flags: if p is already S-form (`fd`
   true) delete the CMP; otherwise p's mnemonic is one of
   `MOV/ADD/SUB/AND/ORR/BIC/EOR/MUL/LSL/LSR/ASR` and rX is a low register (MOV
   source must be a low register or a 0..255 immediate) -> append `S` to p and
   delete the CMP.
10. **itmovs**: when an `ITBLOCK` item has `fpout` false and the last line of
    its `span` is `MOVNE|MOVEQ r0-r7, #0..255`, rewrite that last line to `MOVS
    rX, #imm` (earlier IT lines are not touched, so IT condition flags are not
    disturbed).
11. **cseadj**: when B1 ends with a conditional branch / `CBZ/CBNZ` and the
    fallthrough block B2 has B1 as its only predecessor (`preds[bi+1]==[bi]`),
    for the first two instructions q of B2 (mnemonic in the non-S pure set
    `AND,ORR,BIC,EOR,ADD,SUB,LSL,LSR,ASR,MUL,MVN,UXTB,UXTH,SXTB,SXTH,MOVW,UDIV,
    UBFX`, with a destination register, excluding two-operand low-low forms,
    and not `fd && fpout`), search backwards in B1 for p with the same mnemonic
    and operands: if nothing between p and q writes `p.u|p.d`, has an
    `ITBLOCK`, or is `BL/BLX`, delete the q line.
12. **bittest**: `AND/ANDS rD,rN,#(1<<k)` (low regs, single-bit mask) followed
    immediately by `CBZ/CBNZ rD, .L` (rD low, target `.L*`, branch `fpout`
    false, branch `pout` excludes rD) -> `LSLS rD, rN, #(31-k)` and `BPL/BMI .L`
    (CBZ->BPL, CBNZ->BMI).
13. **thread**: for a branch line (`B` or conditional `B<cond>`, excluding
    `BL/BLX/B.W/CBZ/CBNZ`, not in an IT-protected line, target `.L*`): if the
    first effective instruction after the target label (skipping blanks,
    comments, `.loc/.cfi`, labels) is `B .Lnew`, follow the chain of single-`B`
    label blocks (with cycle detection) and rewrite the branch target to the
    chain tail; only the target operand of that line changes.
14. **cmpcbz**: within one block, `CMP rX,#0` immediately followed by `BEQ/BNE
    .L` (rX low, not sp/pc, branch `fpout` false, target `.L*` in the function
    and later in the text, byte distance from the branch to the target label per
    the section 1.0 static width table in **2..62**) -> rewrite the `CMP` line to
    `CBZ/CBNZ rX, .L` (BEQ->CBZ, BNE->CBNZ) and delete the branch line.

All 14 rules are off by default (opt-in); non-hit lines stay byte-identical; no
new labels are created; the function set is unchanged.

## 2. Frozen criteria (before implementation; not changed after reading the numbers)

Corpus and arms: 95 TUs, S194 ON complete flags (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist
-fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold
-fopt-deepfold -fopt-dupfold`) are the **OFF arm** (5,762 instructions / 14,268
code bytes / 239,803 text bytes); the **ON arm** = OFF arm + `-fopt-thinfold`.
The main metric is the LE u32 `code_len` at offset 8..12 of the `-c` ARKOBJ2
object.

1. **Admission bar and position**: ON must save **>=200 B** of total code bytes
   over OFF across the 95 TUs to clear the bar; pass or fail, the batch ships
   **opt-in, off by default** and does not change existing test pins or the
   recommended flag list. No arm may grow any unit's code bytes; **the function
   set is unchanged** (no function deleted, added or renamed); **the existing
   label set is unchanged** (no existing label renamed or deleted, and this
   batch adds **no** labels); **instruction shape**: the ON instruction count
   must not exceed OFF; only deleting/equal-line rewriting rules reduce
   instructions, and no rule adds an instruction. Pre-registered expectation:
   14,268 -> about **13,912 B** (prototype text-level saving **356 B**, 2.495%),
   instructions 5,762 -> about **5,613** (-149); 13,912 / 13,920 = **0.99943x**,
   **expected to be 8 B below armcc's 13,920 B** (first time below armcc; the
   margin is tiny and is recorded honestly). If the measurement is <200 B,
   record that the bar was missed honestly and do not relax criteria; if it
   differs from the pre-registered prototype, fill in the real numbers and
   explain why.
2. **OFF IS OFF**: without the flag and with `-fno-opt-thinfold`, the 95 units
   are byte-identical per unit in `-c` code bytes and `-S` text, and identical
   to the S194 ON arm (5,762 / 14,268 / 239,803); existing pins are unchanged
   when the flag is absent.
3. **Shape**: ON vs OFF `-S` text changes are limited to the 14 rewrite classes
   of section 1.1; non-hit lines stay byte-identical; no labels added, deleted
   or renamed; function set unchanged.
4. **Semantics**: executable fixtures cover positives and key negatives of each
   rule (both arms return the same value, 512-byte SRAM snapshot and sp; ON
   code never grows; all 95 TUs compile):
   - deadblock positive: unreachable dead block deleted, value/SRAM equal;
     negative: external-symbol `B` tail call not treated as dead, fully
     reachable function byte-identical;
   - dead positive: dead `MOV`/`LSL` write deleted; negative: destination still
     live, or instruction writes flags and a branch uses them (flags live) ->
     kept;
   - const0 positive: `[rB, rZ]` with rZ known 0 rewritten to `[rB]`, duplicate
     `MOV` immediate deleted; negative: non-zero / unknown index, different
     value;
   - constpair positive: `MOVW`+`MOVT` rebuilding a known constant deleted;
     negative: different high half or value;
   - pushpop positive: single-register `PUSH/POP` pair removed / changed to
     `MOV`; negative: sp read/write between, `BL`, flags live, multi-register;
   - copyfold positive: `MOV` basis followed by `[rT,#off]` loads rewritten and
     `MOV` deleted; negative: rT used elsewhere, rB written, growth > 2 B, flags
     live;
   - addfold positive: `ADD` address folded into following memory offsets and
     `ADD` deleted; negative: `imm+off>4095`, growth exceeded, flags live;
   - movmerge positive: p result immediately moved by `MOV` merged into p's
     destination; negative: source still live after the MOV, MOV flags live;
   - cmp0fuse positive: ALU result + `CMP #0` + `BEQ/BNE` fused; negative: flag
     write in between, p cannot take S, branch flags live;
   - itmovs positive: last conditional `MOV` of an IT block becomes `MOVS`
     (also exercised by the two `ITE` corpus functions); negative: not last,
     flags live, immediate > 255;
   - cseadj positive: common pure instruction on both sides of a conditional
     fallthrough deduplicated; negative: operand written in between, multiple
     predecessors, q writes flags and flags live;
   - bittest positive: single-bit `AND`+`CBZ` -> `LSLS`+`BPL`; negative:
     multi-bit mask, rD still live, flags live;
   - thread positive: a target label followed by a `B` chain is redirected to
     the chain tail; negative: `BL` / IT-protected region, non-`.L*` target;
   - cmpcbz positive: `CMP #0`+`BEQ/BNE` -> `CBZ/CBNZ`; negative: backward
     target or distance > 62 B, flags live, high register.
   (Fixtures that natural C cannot emit are explicitly skipped and recorded, as
   in S194.)
5. **Crop**: with `-DARKCC_FEATURE_OPT_THINFOLD=0`, `-fopt-thinfold` is refused
   by name (`C3900U`) and `-fno-opt-thinfold` is still accepted; the cropped
   build without the flag is byte-identical to the full build in `-S`/`-c`.

## 3. Pre-implementation quantification (S194 ON 95 TU text + 14-rule text prototype reassembled)

The prototype implementing section 1's 14 rules and shared analysis was run on
the 95 TU (18 non-empty units) S194 ON text; the rewritten text was reassembled
by arkcc and `ARKOBJ2` `code_len` read back; 18/18 assembled, 0 failed:

| Rule | Hits | Total bytes after dropping this rule (LOO) | Notes |
|---|---:|---:|---|
| deadblock | 39 | +80 (13992) | whole unreachable blocks deleted |
| dead | 32 | +80 (13992) | dead destination, live flags preserved |
| const0 | 3 | +44 (13956) | zero index / duplicate immediate |
| constpair | 1 | +8 (13920) | MOVT with same high half |
| pushpop | 11 | +40 (13952) | single-register pairs to MOV/delete |
| copyfold | 8 | +4 (13916) | memory base rewrite |
| addfold | 12 | +28 (13940) | offset merge, ADD deleted |
| movmerge | 16 | +32 (13944) | p destination becomes MOV destination |
| cmp0fuse | 9 | +16 (13928) | ALU result flags reused |
| itmovs | 2 | +4 (13916) | two ITE functions in `ll_utils.c` |
| cseadj | 3 | +12 (13924) | conditional fallthrough block |
| bittest | 3 | +8 (13920) | single-bit AND + CBZ |
| thread | 77 | +80 (13992) | branch chain target forwarding |
| cmpcbz | 6 | +12 (13924) | distance 2..62 B |
| **Sum (14 rules, fixed point)** | **222** | **-356 B (14268->13912)** | 18/18 ok, 0 fail, no unit grows |

- LOO values overlap across rules (threading exposes dead blocks/writes), so
  their sum exceeds 356 B; the fixed-point combined row is the reference.
- Instructions and text: under the existing `is_insn` measure the 18 non-empty
  units go 5,762 -> **5,613** (-149) instructions and 9,415 -> 9,266 lines
  (-149); no unit grows. The prototype left comment placeholders for deleted
  lines to keep line indices stable (does not affect assembly); the real C
  implementation deletes lines and has the same `-c` code bytes.
- Per-unit code bytes (OFF->ON, 18 non-empty units; 13 drop, 5 unchanged, 0
  grow): `gpio.c` 80->80, `main.c` 184->184, `stm32f4xx_hal.c` 568->556 (-12),
  `stm32f4xx_hal_cortex.c` 852->840 (-12), `stm32f4xx_hal_dma.c` 1,988->1,924
  (-64), `stm32f4xx_hal_dma_ex.c` 2,288->2,200 (-88), `stm32f4xx_hal_exti.c`
  576->572 (-4), `stm32f4xx_hal_flash.c` 900->888 (-12),
  `stm32f4xx_hal_flash_ex.c` 1,048->1,040 (-8), `stm32f4xx_hal_gpio.c`
  940->900 (-40), `stm32f4xx_hal_msp.c` 36->36, `stm32f4xx_hal_pwr.c` 416->416,
  `stm32f4xx_hal_pwr_ex.c` 352->340 (-12), `stm32f4xx_hal_rcc.c` 1,992->1,940
  (-52), `stm32f4xx_hal_rcc_ex.c` 996->968 (-28), `stm32f4xx_it.c` 20->20,
  `stm32f4xx_ll_utils.c` 796->780 (-16), `system_stm32f4xx.c` 236->228 (-8).
- Pre-registered expectation: 14,268 -> about **13,912 B**: -356 B (-2.495%)
  >= the 200 B bar; 13,912 / 13,920 = **0.99943x**, **8 B below armcc** (tiny
  margin; reported honestly after measurement).
- Risks and conservative aspects considered: unknown mnemonic / malformed IT ->
  whole function skipped; the flag model was completed against measured 16-bit
  Thumb encodings (`MOV` low-low, three-operand shifts with `rD==rM`, ...), and
  `copyfold`/`movmerge`/`pushpop`/`cseadj` carry a `fd && fpout` guard for
  flag-writing MOVs (does not change the 13,912 B result; cmp0fuse hits 9);
  `cmpcbz` distance uses the pass-entry static width table (unknown = 4 B; later
  rules only shorten, so conservative); `deadblock` deletes only instruction
  items, keeps labels and `.loc/.cfi`, and gives up if a branch target cannot
  be resolved.

## 4. Implementation plan

Add a `#if ARKCC_FEATURE_OPT_THINFOLD` section in
`src/backend/arm/backend_arm.c`:

- TU-level `ark_thinfold_text(AsmBuffer *b)`: a whole-TU line-array pass like
  `ark_dupfold_text` / `ark_deepfold_text`, placed at the end of the
  `codegen_arm` text chain after `ark_dupfold_text` (only when
  `g_config.enable_opt_thinfold && buf.len > 0`):
  - use `DfLines` (`df_lines_split/join/push/clone/strdup/is_ws/wordch/
    trim_copy/ins_match/strip_ops/lbl_match/is_stop_meta/split_ops/reg_bit/
    regs_of`, ...) to split functions at function header lines; parse items
    (labels / instructions / ITBLOCK) and build blocks, CFG, register liveness
    and flag liveness; unknown mnemonics or parse failures leave the whole
    function unchanged;
  - at pass entry lay out the whole TU once (`df_layout_text` or equivalent
    pass1 layout) to record per-line byte widths for the `cmpcbz` distance
    check (unknown lines 4 B);
  - per-function fixed-point loop (up to 2000 rounds, rule order as section 1):
    apply the first hit and restart; edits delete a line or replace it with one
    new line (`movmerge` rewrites the first operand, like `rewrite_dest`);
  - new code has 0 warnings; OFF IS OFF: when disabled the path does not run
    and the output is byte-identical.
- Config wiring (following S194): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_THINFOLD` (0 when `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT`, else 1); `include/config.h` adds
  `enable_opt_thinfold` (default 0); `src/config.c` defaults off, parses
  `-fopt-thinfold`/`-fno-opt-thinfold`/`thinfold`, logs it; `src/main.c` refuses
  `-fopt-thinfold` by name with `C3900U` when cropped
  (`!ARKCC_FEATURE_OPT_THINFOLD`) and still accepts `-fno-opt-thinfold`;
  `Makefile` adds a `test-thinfold` target running `tests/run_thinfold_tests.py`
  into the `test` list.
- Tests `tests/run_thinfold_tests.py`: modeled on `run_dupfold_tests.py` -- OFF
  IS OFF 95-unit pins (5,762 / 14,268 / 239,803), ON total pin (expected 5,613 /
  13,912 / text filled in after measurement), bar and armcc ratio assertions,
  per-unit code pins and no growth, function/label set invariants, line-level
  shape classification, positive/negative rule fixtures executed under unicorn
  (same value/SRAM/sp), cropped build `C3900U` and no-flag identity.
- Assembler side: no assembler change is expected (rules only emit existing
  mnemonic forms: `MOVS/LSLS/BPL/BMI/CBZ/CBNZ/S-form ALU`). If a gate is needed
  during implementation, update the assembler comparison cases as before and
  record it honestly.

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

- Implementation and wiring: `src/backend/arm/backend_arm.c` adds
  `ark_thinfold_text` and the 14 rules (per-function fixed point, order as in
  section 1), invoked once after `ark_dupfold_text` only when
  `g_config.enable_opt_thinfold` is on; `ARKCC_FEATURE_OPT_THINFOLD` defaults
  to 0, `-fopt-thinfold` enables it and `-fno-opt-thinfold` disables it.
  Implementation-time fixes: `TfItem` gained the `pin` field; six compiler
  warnings were removed with bounded format precision / `strlen+memcpy`; the
  new S195 code region has 0 warnings under GCC `-Wall -Wextra`. The C
  implementation and the Python prototype are byte-for-byte identical across
  all 95 TU `-S` texts (`ndiff 0`), with 222 total rule hits.
- Three-arm measurement (95 TU, S194 ON full flag chain):

  | Arm | Instructions | Code bytes | Text chars |
  |---|---:|---:|---:|
  | OFF (no flag) | 5,762 | 14,268 | 239,803 |
  | `-fno-opt-thinfold` | 5,762 | 14,268 | 239,803 |
  | `-fopt-thinfold` | 5,613 | **13,912** | 236,712 |

- OFF IS OFF: with no flag and with `-fno-opt-thinfold`, all 95 units are
  byte-identical in `-c` code bytes and `-S` text (0 differences). 0 compile
  errors; 0 units grow in code bytes; 0 units grow in instruction count;
  instructions 5,762 -> 5,613 (-149).
- Bar and position: saves **356 B (-2.495%) >= the 200 B bar** (156 B margin);
  13,912 / 13,920 = **0.99943x**, **8 B below armcc's 13,920 B** (a very thin
  margin, recorded honestly). The switch remains opt-in, off by default, and
  existing test pins and the recommended configuration are unchanged.
- Per-unit code bytes (OFF->ON; 13 units drop, 5 non-empty units unchanged, 0
  grow): `stm32f4xx_hal.c` 568->556 (-12), `stm32f4xx_hal_cortex.c` 852->840
  (-12), `stm32f4xx_hal_dma.c` 1,988->1,924 (-64),
  `stm32f4xx_hal_dma_ex.c` 2,288->2,200 (-88), `stm32f4xx_hal_exti.c`
  576->572 (-4), `stm32f4xx_hal_flash.c` 900->888 (-12),
  `stm32f4xx_hal_flash_ex.c` 1,048->1,040 (-8), `stm32f4xx_hal_gpio.c`
  940->900 (-40), `stm32f4xx_hal_pwr_ex.c` 352->340 (-12),
  `stm32f4xx_hal_rcc.c` 1,992->1,940 (-52), `stm32f4xx_hal_rcc_ex.c` 996->968
  (-28), `stm32f4xx_ll_utils.c` 796->780 (-16), `system_stm32f4xx.c` 236->228
  (-8); `gpio.c` 80, `main.c` 184, `stm32f4xx_hal_msp.c` 36,
  `stm32f4xx_hal_pwr.c` 416 and `stm32f4xx_it.c` 20 are unchanged.
- 14 units change text (character counts, matching the existing measure):
  `gpio.c` 1054->1039, `stm32f4xx_hal.c` 9894->9810,
  `stm32f4xx_hal_cortex.c` 14371->14291, `stm32f4xx_hal_dma.c` 28632->28189,
  `stm32f4xx_hal_dma_ex.c` 47757->47047, `stm32f4xx_hal_exti.c` 8650->8635,
  `stm32f4xx_hal_flash.c` 13562->13433, `stm32f4xx_hal_flash_ex.c`
  15040->15010, `stm32f4xx_hal_gpio.c` 10722->10518, `stm32f4xx_hal_pwr_ex.c`
  7094->6847, `stm32f4xx_hal_rcc.c` 27095->26522, `stm32f4xx_hal_rcc_ex.c`
  13299->12864, `stm32f4xx_ll_utils.c` 12763->12676, `system_stm32f4xx.c`
  2788->2749; the other 81 units are byte-identical in text and code; all 95
  units keep their function set and existing label set, with no added,
  removed or renamed label.
- Rule hits (C and prototype identical; total 222): deadblock 39, dead 32,
  const0 3, constpair 1, pushpop 11, copyfold 8, addfold 12, movmerge 16,
  cmp0fuse 9, itmovs 2, cseadj 3, bittest 3, thread 77, cmpcbz 6. Final text
  line-shape tallies (rewrite pairs plus remaining deleted lines): thread 75,
  destrewrite 16, memrewrite 25, sadd 8, cmpcbz 6, bittest 6, itmovs 2,
  pushpop 1; deleted lines del:MOV 40, del:B 39, del:ADD 12, del:POP 11,
  del:PUSH 10, del:CMP 9, del:LSL 7, del:AND 6, del:ORR 4, del:BEQ 3, del:BNE
  3, del:MOVW 2, del:MOVT 1, del:BIC 1, del:UBFX 1 (2 of the 77 thread hits
  later had their successor lines deleted by other rules, so they land in the
  deleted-line tallies).
- Crop condition recorded honestly: in `include/arkcc_config.h`,
  `ARKCC_FEATURE_OPT_THINFOLD` is 0 when
  `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD`
  (one extra `!ARKCC_FEATURE_OPT_DEEPFOLD` beyond the section 2 draft because
  it reuses the S193 text-pass helpers).
- Executable fixtures (unicorn; both arms return the same value, 512-byte SRAM
  snapshot and sp, and ON code never grows): movmerge positive `uid()` deletes
  the result `MOV r0, r1` (code 68->64 B); movmerge negative keeps its
  function byte-identical; constpair positive reduces the duplicate
  `MOVW/MOVT` pair in `__arkcc_init_globals` from 2 to 1 (code 108->100 B);
  constpair negative keeps distinct constants byte-identical. Natural-C
  fixtures for the other 12 rules did not trigger because of the earlier flag
  chain / codegen shapes and are explicitly skipped by name per section 2.4;
  the 95 TU corpus exercises all 14 rule hit classes and shapes.

## 6. Gate and regression (filled in after implementation)

- `tests/run_thinfold_tests.py` added, modeled on `run_dupfold_tests.py`: 95
  TU three-arm compiles and OFF IS OFF, OFF/ON pins, 200 B bar and armcc
  ratio, 13-unit per-unit code pins, 14-unit text chars and SHA256 pins, 81
  units byte-identical, function set and instruction count not growing,
  per-unit and total line-shape pins, 95-unit label sets unchanged, four
  positive/negative fixtures executed under unicorn in both arms, 12 explicit
  natural-C fixture skips, cropped-build `C3900U` and no-flag `-S`/`-c`
  byte-identity.
- Measured: `env -u PYTHONHOME -u PYTHONPATH <python> tests/run_thinfold_tests.py
  ./arkcc.exe` passes every check (12 explicit skips, all natural-C fixture
  coverage gaps with reasons recorded in section 5).
- Cropped build `-DARKCC_FEATURE_OPT_THINFOLD=0`: `-fopt-thinfold` is refused by
  name with `C3900U`; `-fno-opt-thinfold` is still accepted; no-flag `-S` and
  `-c` outputs are byte-identical to the full build.
- Full regression `make test`: `MAKE_EXIT=0`, every test script passed
  (including the new `run_thinfold_tests.py`, 70 `all checks passed` lines in
  the log), with no failure and no exception; `test-thinfold` is the last test
  target and passed.
