# S227: Local peephole cleanup, seventh batch (R26 wide ADD/SUB immediate narrowing + R27 adjacent logical-immediate pair folding)

English | [中文](S227TIDY.md)

**Status**: This is a **size optimization batch** (2026-12-31, HEAD `93ed2eb`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows S226 (ON 4,853 instructions / 11,984 code
bytes / 199,310 text bytes) and the user's instruction to open the next
batch, keep closing the gap to GCC, freeze the criteria document, push it
to gitee, and then implement.

This revision re-investigates on the real `-O2` corpus (widths from
capstone disassembly of the `-c` objects) and keeps only two new classes
with measured hits and a proof of semantics: **R26** (wide `ADD`/`SUB`
immediate becomes 16-bit `ADDS`/`SUBS` when the flags are dead) and
**R27** (two adjacent `AND`/`BIC`/`ORR` immediate instructions whose
composition as `(x & mask) | set` equals a single instruction are merged).
The frozen criteria in section 3 are written before any source change and
committed/pushed separately; sections 5 / 6 / 7 are filled in after
implementation and local validation. No full `make test` (needs separate
approval), no file deletions.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md` /
   `docs/S222TIDY.md` / `docs/S224TIDY.md` / `docs/S226TIDY.md`, same
   `-I` list and macros `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pins (after S226): ON arm **4,853 instructions /
   11,984 code bytes / 199,310 text bytes**; OFF arm (`-O2` + 82 explicit
   flags + `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**.
3. **Byte conventions**: `-c` object `ARKOBJ2` header offset 8..12 LE u32
   `code_len` (includes literal pool words, excludes data sections); text
   bytes are the `-S` output size in bytes.
4. **Width and layout convention**: every candidate decision, gain and
   alignment absorption is based on the real 16/32-bit widths obtained by
   sequential capstone disassembly of the `-c` object. This round
   confirmed that `.align 4` appears not only before the end-of-TU pool
   but also before each inline literal pool (`.Llit_lp_*`; 24 `.align 4`
   directives across the 95 TUs). This round therefore uses a **per-line
   layout model**: walk the `-S` lines in order, instructions contribute
   their measured capstone width, each `.word` contributes 4 B, each
   `.align 4` pads to a multiple of 4 (`.arkdataw` / `.arkdatasymw` are
   marker lines with no bytes). The model reproduces `code_len` for all
   95 TUs (total 4,853 instructions / 11,984 bytes); predicted post-change
   values come from the same model.
5. **Baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc at
   11,984 B is already 236 B below GCC (0.9807x).
6. **Boundary**: all conclusions hold only for these 95 TUs, this flag
   set and the current codegen.

---

## 1. Goal (user instruction)

> "Open the next batch, keep closing the gap to GCC; freeze the criteria
> document, push it to gitee, then implement."

**Hard goal**: the 95 TU `-O2` code bytes strictly below S226's 11,984 B
and <= **11,960 B** (at least 24 B more saved); the section 2 measurement
predicts **11,960 B** (260 B below GCC 13.2.1, 0.9787x). Instructions are
expected to move from 4,853 to **4,850** (-3); text bytes are filled in
from the measurement. If a candidate is skipped by a conservative check,
the deviation rule of section 3.6 applies, but total code must stay
strictly below 11,984 B.

---

## 2. Read-only investigation (facts fixed before the criteria, all on real `-O2`)

### 2.1 Method and corpus

- Each of the 95 TUs is compiled twice (`-S` and `-c`); the `.o` code
  section is sequentially disassembled with capstone and aligned with the
  `-S` instruction lines (`line`, `size`, `addr`, `mn`, `op`), giving the
  real width map of 4,853 instructions: **4,131 16-bit + 722 32-bit =
  11,150 instruction bytes**, plus 24 `.align 4` pads and 202 `.word`
  pool words = 11,984 B, matching the ON pin exactly.
- Per-TU CFG (successors classified by `B`/`Bcc`/`CBZ`/`CBNZ`/`BL`/`BX`/
  `POP {..pc}`) with register and flag liveness fixed point (flags are
  bit 16; `Bcc` reads flags, `CMP`/`CMN`/`TST`/`TEQ` and S-suffixed ALU
  write flags, `BL` is modeled as writing flags and r0-r3/r12/lr).
- The layout model of section 0.4 computes the net byte change of every
  rewrite including alignment absorption.

### 2.2 Confirmed zero-hit or void directions (negative results)

All of the following were checked on the real `-O2` corpus and are **not
done in this batch** (0 hits or zero net gain); they are recorded here so
they are not re-investigated later:

1. **No 16-bit immediate logical forms exist**: the 16-bit Thumb-2 data
   processing immediate forms are only `MOVS`/`CMP`/`ADDS`/`SUBS #imm8`;
   `ORRS`/`ANDS`/`BICS`/`EORS Rd,#imm8` have no 16-bit encoding (16-bit
   logicals only exist as in-place register forms `OP S Rd,Rm`). So the
   in-place small-immediate logicals in the corpus (`ORR rD,rD,#imm8`,
   `AND rD,rD,#imm8`, `BIC rD,rD,#imm8`; 25 instructions such as
   `ORR r0,r0,#22`, `AND r1,r1,#7`, `BIC r1,r1,#1`) **cannot be narrowed**.
2. **Wide 3-register logical `AND`/`BIC` (13 + 7)**: 16-bit `ANDS/BICS
   Rd,Rm` only supports in-place (`rD` equals one source); all 20 have
   `rD not in {rS, rM}` or a high register (`r8`-`r10`), so none narrows.
3. **Wide shifts (`lsl.w` 17 / `lsr.w` 3)**: 16-bit register shifts
   `LSLS/LSRS Rd,Rs` require `rD == rS`; all 20 have `rD != rS` or a high
   register; the only wide immediate shift is `gpio:352 LSL r8,r3,#2`
   (high destination). None narrows.
4. **Wide memory ops (`LDR.W` 50 / `STR.W` 9 / `LDRB.W` 2 / `STRB.W` 2
   etc.)**: checked one by one for low destination and base with an
   offset in the 16-bit immediate range (`LDR/STR` <= 124, `LDRB/STRB`
   <= 31, `LDRH/STRH` <= 62): **0 hits**; the 8 `LDRSH.W` (flash_ex
   184/201/289/340/346/357/363/390) are low registers with small offsets
   but ARMv7-M has no 16-bit `LDRSH` immediate form (the backend
   deliberately uses 4 B); the 15 wide literal `LDR` (dma:54 offset 1776,
   13 in rcc with offsets 1,044-1,700) all exceed 1020.
5. **7 wide branches**: `03_it:72 B HAL_IncTick` (external symbol) and 6
   conditional branches (`dma_ex:127 BNE` distance 766, `gpio:20 BHS`
   388, `gpio:27 BNE` 360, `gpio:243 BHS` 276, `rcc:149 BNE` 612,
   `rcc:309 BHI` 354) all exceed the 16-bit conditional branch range
   +-254.
6. **23 `UBFX`**: no `#0,#8` / `#0,#16` shape (which could become 2 B
   `UXTB`/`UXTH`); the remaining fields (`#6,#9`, `#4,#4`, `#0,#9`, ...)
   have no shorter single or double instruction equivalent.
7. **23 `MOVW`**: R5 already handles every low-register `MOVW` with
   `imm <= 255` and R19 handles poolable ones; the remaining immediates
   are 256/500/512/768/1000/1024/4095/5000/8192/9600/50000/63743 etc.,
   or the destination is high (`r11`); `MOVW` (4 B) equals two 2 B
   instructions (`MOVS`+`LSLS`) in length, so no net gain.
8. **10 `MOV.W`**: `#-1`/`#65536`/`#327680`/`#4194304` etc. are not
   16-bit encodable; `ll_utils:174 MOVNE r3,#1` is conditional, 4 B
   equals `IT`+`MOVS`.
9. **15 `CMP.W`**: all have large immediates or `#-1` (`CMP rX,#-1` ->
   `CMN #1` was already rejected in S226 section 2.2.3); 9 `ANDS` + 4
   `ANDS.W`: 16-bit `ANDS` only supports in-place (`rD == rS`) or
   in-place `#imm8`, none of which matches.
10. **3-register wide `ADD`/`SUB`**: 0; all 10 `SUBS.W` contain `r11`
    (ten `SUBS r7,r7,r11` in one dma_ex loop).
11. **Other adjacent logical pairs**: `01_main:54 BIC r2,r1,#49152 ;
    ORR r1,r2,#32768`, `flash:413-414 BIC r3,r3,#768 ; ORR r3,r3,#512`,
    `flash:428-429`, `flash:414-415 ORR #512 ; ORR #1`,
    `flash:429-430 ORR #256 ; ORR #1`, `flash_ex:432 BIC r2,r2,#768 ;
    ORR r3,r2,#4`, `flash_ex:528`, `flash_ex:543`,
    `ll_utils:392/404/410` etc. compose to `(x & mask) | set` with
    `set != 0` and `mask|set != all ones` (or a combined immediate
    0x201/0x101 that is not modimm encodable), so they cannot become a
    single `AND`/`BIC`/`ORR`.
12. **`AND rD,rS,#M ; CMP rD,#x` (13 sites, 8 of which have `rD` dead
    after the `CMP`)**: no shorter single-instruction equivalent (16-bit
    `TST` only tests "non-zero with M", not "equals M" or "equals x");
    not done in this batch.
13. **Function-local literal pools / pool localization**: could turn the
    14 rcc + 1 dma wide literal `LDR` into 2 B (about 30 B potential),
    but it is a pool layout change (cross-function placement, relocations
    and debug info, `.align 4` and branch range interactions); not
    included in this batch, kept as a later candidate.
14. **S224 section 7 leftovers** (R21 multi allowing the `rt == rs`
    chain, reordering R22 vs R16): not included in this batch, kept as
    later candidates.

### 2.3 Candidate one: R26 wide `ADD`/`SUB` immediate -> 16-bit `ADDS`/`SUBS`

- **Target shape**: `ADD rD, rS, #imm` or `SUB rD, rS, #imm` (4 B
  `ADDW`/`SUBW` encoding in `-c`) with `rD`, `rS` low registers `r0..r7`,
  `0 <= imm <= 255`, and the flags **dead** after the instruction
  (`fn->flo[i] == 0`). Rewrite to `ADDS rD, rS, #imm` / `SUBS rD, rS,
  #imm` (16-bit T2 encoding `0x3000`/`0x3800`, 2 B, Rd/Rn low registers,
  imm8 0..255).
- **Semantics**: the original is a non-S form (no flag write); the rewrite
  writes flags, which are dead afterwards (no instruction reads flags
  before the next flag writer), so the flag change is unobservable.
  `rD`, `rS`, `imm` and the result value are unchanged; no memory alias
  issue.
- **Real hits (7 sites / 5 TUs; each checked: no following instruction
  reads flags)**:

  | TU | Line | Original (4 B) | Rewrite (2 B) | Flag read after? |
  | --- | ---: | --- | --- | --- |
  | `26_stm32f4xx_hal_flash_ex.c` | 293 | `ADD r1, r0, #16` | `ADDS r1, r0, #16` | No (LDR/LDRB then CMP rewrites) |
  | `26_stm32f4xx_hal_flash_ex.c` | 318 | `ADD r1, r0, #20` | `ADDS r1, r0, #20` | No (LDRB/AND/STR/POP) |
  | `32_stm32f4xx_hal_gpio.c` | 79 | `ADD r2, r0, #32` | `ADDS r2, r0, #32` | No (LDR then LSR rewrites) |
  | `32_stm32f4xx_hal_gpio.c` | 94 | `ADD r6, r0, #32` | `ADDS r6, r0, #32` | No (LSR rewrites) |
  | `32_stm32f4xx_hal_gpio.c` | 343 | `ADD r5, r0, #32` | `ADDS r5, r0, #32` | No (LDR then LSR rewrites) |
  | `54_stm32f4xx_hal_rcc.c` | 1048 | `ADD r1, r0, #24` | `ADDS r1, r0, #24` | No (LDR/UBFX/STR/POP) |
  | `19_stm32f4xx_hal_dma.c` | 1083 | `SUB r2, r3, #16` | `SUBS r2, r3, #16` | No (MOV then UDIV rewrites) |

  Note: `gpio:382 ADD r6, r10, #1` has the high source `r10` and cannot
  narrow, so it is not a candidate. Each site saves 2 B of instruction
  bytes; the net code change depends on layout alignment (see 2.6).

### 2.4 Candidate two: R27 adjacent logical-immediate pair folding

- **Target shape**: two adjacent (indices `i` and `i + 1` in `fn->it`)
  3-operand immediate logical instructions in the same basic block,
  `OPa rT, rS, #A` ; `OPb rD, rT, #B`, with `OPa`, `OPb` in
  {`AND`, `BIC`, `ORR`}, the first source of the second being exactly the
  destination `rT` of the first, `A`/`B` non-negative 32-bit immediates;
  both lines unedited by earlier rules, the labels on the second line
  unreferenced (`tdy_lab_unref`); and either `rT` is dead after the
  second instruction (`tdy_live_after2(c, fn, i + 1, rT)` is false) or
  `rD == rT` (then the intermediate value is unobservable and `rT` holds
  the final result, so no deadness is needed).
- **Semantics**: view both instructions as `f(x) = (x & mask) | set`:
  `AND #A` -> `(A, 0)`, `BIC #A` -> `(~A, 0)`, `ORR #A` -> `(all ones,
  A)`. With `A' = ma & mb` and `S' = (sa & mb) | sb`, the result is
  `f(x) = (x & A') | S' = (x & (A' | S')) | S'`. Only two cases reduce to
  a single immediate logical instruction:
  1. `S' == 0`: a pure mask -> `AND #A'` (`A'` modimm encodable) or
     `BIC #~A'` (`~A'` modimm encodable);
  2. `A' | S' == 0xFFFFFFFF` (and `S' != 0`): a pure set -> `ORR #S'`
     (`S'` modimm encodable).
  Rewrite the first line as that single instruction (`OP rD, rS, #imm`,
  still the 4 B wide encoding) and delete the second line (empty it,
  `del[i+1] = 1`); flags are unchanged (neither original nor rewritten
  instruction writes flags).
- **Real hits (3 sites / 2 TUs; `rT` is dead after the pair in all)**:

  | TU | Lines | Original sequence | Composition | Rewrite |
  | --- | --- | --- | --- | --- |
  | `54_stm32f4xx_hal_rcc.c` | 573-574 | `BIC r1,r0,#7168` ; `ORR r0,r1,#7168` | `A'=~0x1C00`, `S'=0x1C00`, `A'\|S'=all ones` | `ORR r0,r0,#7168` |
  | `54_stm32f4xx_hal_rcc.c` | 582-583 | `BIC r1,r0,#57344` ; `ORR r0,r1,#57344` | `A'=~0xE000`, `S'=0xE000`, `A'\|S'=all ones` | `ORR r0,r0,#57344` |
  | `55_stm32f4xx_hal_rcc_ex.c` | 470-471 | `ORR r1,r1,#10420224` ; `ORR r2,r1,#2097152` | `A'=all ones`, `S'=0xBF0000` (modimm, rot 8) | `ORR r2,r1,#12517376` |

  Each site folds two 4 B instructions into one 4 B instruction:
  instructions -1, instruction bytes -4 B; the net code change depends
  on layout alignment (see 2.6). In `rcc_ex` the two instructions are
  separated by one blank line in the `-S` text (line 469) but are still
  adjacent in `fn->it`; rewriting the first line and emptying the second
  is sufficient.

### 2.5 Adjacent directions not included

See section 2.2 items 11 and 12: among adjacent same-destination
`BIC;ORR` / `ORR;ORR` pairs the composition is not a single representable
instruction (`flash:413-414`, `428-429`, `414-415`, `429-430`,
`flash_ex:432`, `528`, `543`, `ll_utils:392/404/410`, `main:54`) or the
combined immediate is not modimm encodable; `AND;CMP` pairs have no
single-instruction equivalent. `BIC;STR` / `ORR;STR` (32 / 62 sites) are
"compute then store" with no shorter form.

### 2.6 Expected totals (to be re-measured after implementation)

| TU | S226 insns / code | S227 expected insns / code | delta insns / code | Basis |
| --- | --- | --- | ---: | --- |
| `26_stm32f4xx_hal_flash_ex.c` | 357 / 884 | 357 / 880 | 0 / -4 B | R26 x2 (-4 B instruction bytes, alignment unchanged) |
| `32_stm32f4xx_hal_gpio.c` | 347 / 856 | 347 / 852 | 0 / -4 B | R26 x3 (-6 B instruction bytes, 2 B absorbed by alignment) |
| `19_stm32f4xx_hal_dma.c` | 836 / 1,864 | 836 / 1,864 | 0 / 0 B | R26 x1 (-2 B absorbed by alignment) |
| `54_stm32f4xx_hal_rcc.c` | 716 / 1,820 | 714 / 1,808 | -2 / -12 B | R27 x2 (-8 B) + R26 x1 (-2 B), alignment unchanged |
| `55_stm32f4xx_hal_rcc_ex.c` | 342 / 916 | 341 / 912 | -1 / -4 B | R27 x1 (-4 B) |
| Total | 4,853 / 11,984 | **4,850 / 11,960** | **-3 / -24 B** | |

The other 90 TUs are expected to be byte-identical in `-c` object and
`-S` text.

---

## 3. Frozen criteria (fixed before implementation, not changed after measuring)

1. **Flags and wiring**: **no new flags and no new switches**; both rules
   join the existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`) and run inside the per-function rule loop of
   `ark_tidy_text` (functions with `IT` still run only R2/R6b and do not
   enter the two new rules):
   - **R26**: new `tdy_rule_r26`, called right after `tdy_rule_r5` in the
     rule chain (tail of the per-function chain; `tf_line_ok` stops later
     rules from editing the same line again).
   - **R27**: new `tdy_rule_r27`, called right after `tdy_rule_r12` in
     the rule chain.
   - `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical to
     the S226 OFF arm (4,923 / 12,192 / 200,519).
   - Only `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts and `docs/S227TIDY*.md` are changed; no
     config/main/preset/`Makefile` flag table changes; the `arkcc.exe`
     build product is not committed, as usual.
2. **Hard readings (expected values; the measured table wins; deviations
   follow section 3.6)**:
   - 95 TU `-O2` ON arm: expected **4,850 instructions / 11,960 code
     bytes / text filled in from measurement**; hard goal **code
     <= 11,960 B and strictly below 11,984 B**.
   - Only the 5 TUs of the section 2.6 table change (deviations from
     conservative skipping or alignment absorption must be recorded in
     section 6); the other 90 TUs stay byte-identical in `-c` object and
     `-S` text.
   - Per-TU expectation (ON instructions / code bytes, baseline S226):

   | TU | S226 insns / code | S227 expected insns / code | delta code |
   | --- | --- | --- | ---: |
   | `26_stm32f4xx_hal_flash_ex.c` | 357 / 884 | 357 / 880 | -4 B |
   | `32_stm32f4xx_hal_gpio.c` | 347 / 856 | 347 / 852 | -4 B |
   | `19_stm32f4xx_hal_dma.c` | 836 / 1,864 | 836 / 1,864 | 0 B |
   | `54_stm32f4xx_hal_rcc.c` | 716 / 1,820 | 714 / 1,808 | -12 B |
   | `55_stm32f4xx_hal_rcc_ex.c` | 342 / 916 | 341 / 912 | -4 B |

   - Only the rule shapes of sections 2.3 / 2.4 may change lines; no
     out-of-rule instruction rewrites, register renumbering, new pool
     words or new constants.
3. **Semantics**: R26 rewrites only when flags are dead after the
   instruction (`fn->flo[i]`; functions with `IT` are conservatively
   skipped); R27 only accepts `rT` dead afterwards or `rD == rT`,
   unreferenced labels, both lines unedited, and a modimm-encodable
   combined immediate, otherwise it skips; no address changes, no
   hardcoded function names/offsets, no disabling other passes, no
   fixture expectation edits to make things pass; no pre-existing
   semantic defects are fixed.
4. **Tests and pins**: `tests/run_tidy_tests.py` refreshes `ON_PIN`,
   `GOAL` (<= 11,960 B), `saved`, the changed-unit table (ON tuples and
   sha256 for the 5 TUs), `SHAPE` (R26 `ADDS`/`SUBS` shapes and R27
   merged `ORR` shapes) and the header comment from measurement; the OFF
   pin must not change; assertion logic is unchanged. New negative
   fixtures: R26 with flags still live afterwards (e.g. a following
   `BEQ`/`IT`), high-register source/destination, `imm > 255`; R27 with
   `rT` still live afterwards and `rD != rT`, a non-modimm combined
   immediate, a composition not representable as one instruction
   (`set != 0` and `mask|set != all ones`), and a referenced label on
   the second line; both arms produce identical text and return values
   (executed when unicorn is available).
5. **Local regression (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`, `tests/run_install_tests.py --arkcc
   ./arkcc.exe`, `tests/run_linkage_tests.py`,
   `tests/run_partiallink_tests.py`, `tests/run_reloc_text_tests.py`;
   other scripts failing because of the same transformation may only have
   their pins refreshed from measurement, with assertion logic unchanged.
6. **Deviation rule**: if measurement differs from section 3.2, it may
   only come from alignment absorption or conservative skipping; total
   code must stay strictly below 11,984 B, only the 5 TUs of section 3.2
   may change, and section 6 must report the deviation and its cause;
   section 3.2 expectations are not revised afterwards.
7. **Build and worktree**: host build adds 0 warnings; the pre-existing
   uncommitted WIP files stay as they are (not committed, not reverted,
   not deleted); no file deletions; no new branches; `git add` per file,
   never `git add -A`; documents do not expose local paths.

---

## 4. Implementation plan

1. Add `tdy_rule_r26` in the `#if ARKCC_FEATURE_OPT_TIDY` section of
   `backend_arm.c`: walk `fn->it`, match `kind == 0`, `mn` `ADD` or `SUB`,
   `ops.n == 3`, low `rD`/`rS` (`s199_is_low_tok`), third operand `#imm`
   with `0 <= imm <= 255`, `fn->flo[i] == 0`, `tf_line_ok`; rewrite the
   line with `tf_fmt` as `ADDS`/`SUBS` and set `c->edited`.
2. Add `tdy_rule_r27`: walk adjacent pairs `i, i+1`, parse the two
   `AND`/`BIC`/`ORR` immediate instructions as in section 2.4, use
   `tf_log_kind`/`tf_imm_enc` for representation and modimm checks, check
   `rD == rT` or `tdy_live_after2`, unreferenced labels and `tf_line_ok`;
   after composing, rewrite the first line with `tf_fmt`, empty the
   second line and set `del[i+1] = 1`.
3. In the per-function rule loop of `ark_tidy_text`, call
   `tdy_rule_r26` right after `tdy_rule_r5` and `tdy_rule_r27` right
   after `tdy_rule_r12`.
4. Host build -> re-measure ON/OFF with the 95 TU measurement script
   (check per-TU predictions and alignment) -> refresh pins/shapes/
   negative fixtures in `tests/run_tidy_tests.py` -> local regression ->
   fill in sections 5/6/7 -> commit per file, push -> deliver the size
   comparison (GCC 13.2.1 / armcc).

---

## 5. Implementation log and measured readings

(To be filled in after implementation.)

---

## 6. Criteria revisions and deviations

(To be filled in after implementation.)

---

## 7. Not done and limitations

(To be filled in after implementation.)
