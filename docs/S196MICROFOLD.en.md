# S196: Micro folding -- RMW chain merging, dominating redundant load elimination, fallthrough branch removal, conditional branch inversion and constant-pool loads (`-fopt-microfold`)

**Status**: pre-registered (criteria frozen before implementation; not changed
after reading the numbers); opt-in, off by default.

## 1. Goal

After S195 `-fopt-thinfold`, the 95 STM32F4 HAL TUs are at **13,912 B** of code
(5,613 instructions / 236,712 text bytes; armcc `-O2` baseline 13,920 B, 8 B
below armcc for the first time). Per the user's instruction this batch **keeps
pushing down from 13,912 B**, looking for 5 new channels that differ from the
S195 rules and combining them into one new TU-level text pass
`ark_microfold_text` ("micro folding"), called once at the end of the
`codegen_arm` text chain after `ark_thinfold_text`, all enabled by the single
flag `-fopt-microfold`.

Unlike the S195 per-function fixed point, this pass is a **TU-level single
round in fixed phase order**: the 5 rules run in a fixed order; each rule
(except `movwpool`) scans the whole TU once, collects edits on hits, applies
them together at the end of the phase, then the next phase starts; `movwpool`
loops inside its phase until no candidate remains (each hit is applied
immediately and the layout is recomputed). Each phase lays out the current TU
text once at phase start (`df_layout_text`, recording per-line byte width and
current address) for rules that need addresses or distances.

Fixed phase order:
**rmwchain -> domldr -> bnext -> condinv -> movwpool**.

### 1.0 Shared analysis model

- **Function boundaries**: the TU text is split into function bodies at lines
  that end with `:` after trimming and do not start with `.` (function header
  labels); a body runs from its header line to the line before the next header;
  text outside functions is kept byte-for-byte.
- **Items and CFG**: reuses the S195 `tf_*` framework (`tf_parse_func` ->
  `TfItem` / `blocks`, `succ/nsucc`, `pout`, `u/d` bitmaps). An unknown
  mnemonic or malformed IT block leaves the whole function unchanged. Only the
  supported instruction set is parsed; `ITBLOCK` is opaque.
- **Layout**: `df_layout_text` lays out the whole TU and records the byte width
  of each line (same source as `cmpcbz`); deleted lines are gone from the joined
  text; rules that need addresses re-lay out the current text.
- **Edits**: a rule either deletes lines or rewrites a line into one new line
  (width from the new shape); unmatched lines stay byte-identical; no new
  labels; the function set is unchanged.

### 1.1 The 5 rules

1. **rmwchain read-modify-write chain merging**: within one basic block, at
   least 2 consecutive RMW units: `LDR rA, [base, (#0)]` + `OP rC, rA, #imm`
   (`OP in {ORR,BIC,AND,EOR}`) + `STR rC, [base, (#0)]`; offset must be 0
   (omitted or explicit `#0`), `base` is a low register with `base != rA`,
   `base != rC`, and all units share the same `base/off/ld(rA)/op(rC)`;
   transparent labels between units are allowed (collected per CFG basic
   block). For chain length k>=2:
   - **Mode B** (rA dead at chain end and single-instruction composable): the
     last unit's `STR` `pout` does not contain rA; every `OP in {ORR,BIC,AND}`;
     compose in order into `(P,Q)`: `ORR #im -> (P2=all, Q2=im)`,
     `BIC #im -> (~im, 0)`, `AND #im -> (im, 0)`, `P=P&P2`,
     `Q=(Q&P2)|Q2`; the result must not be `NOOP` (`P==all, Q==0`), must be a
     Thumb modified-immediate (`thumb_imm_ok`: rotate right by an even 2-bit
     amount to <=255), and `rC != base`, `rC != rA`. On hit: rewrite the first
     unit to `LDR rC, [base]` + `OPx rC, rC, #immx` + `STR rC, [base]`, delete
     the other 3(k-1) lines.
   - **Mode A** (otherwise): rewrite units 0..k-2 `OP` to `OP rA, rA, #imm`,
     keep the last `OP`; delete units 0..k-2 `STR` and units 1..k-1 `LDR`.
   `OPx/immx`: `P==all -> ORR Q` (needs `thumb_imm_ok(Q)`); `Q==0 -> AND P` or
   `BIC ~P`, whichever encodes first; `(P|Q)==all and thumb_imm_ok(Q) -> ORR Q`;
   otherwise not composable.
2. **domldr dominating redundant load elimination**: per function, a
   must-available forward dataflow on the CFG. State maps a register to a base
   register, meaning the register currently holds the word loaded from
   `[base+0]`; only blocks reachable from entry are counted; entry IN is empty.
   Transfer per item:
   - `BL/BLX`, `ITBLOCK`, all stores `STR/STRB/STRH/STRD/STM/STMDB/STMFD/STMEA`
     and any unknown instruction -> clear all facts (alias safety: any store may
     overwrite the loaded word);
   - `B/B<cond>/BX/CBZ/CBNZ/CMP/CMN/TST/TEQ/DSB/ISB/DMB/NOP/SEV/WFE/WFI/YIELD/
     CPSID/CPSIE` -> facts unchanged;
   - `PUSH` -> drop only facts whose base is sp (others kept);
   - `POP` -> drop sp-based facts, and kill popped registers both as keys and
     as bases;
   - `LDR rd, [rb(,#0)]` (word, offset 0): if `rd != rb` and current
     `fact[rd]==rb` -> hit (delete the line, recorded only in the final
     pass); then kill old facts of `rd` as key and base, then set
     `fact[rd]=rb` (`rd==rb` kills only, no set);
   - other memory ops (non-word LDR or indexed/non-zero offset addresses) ->
     kill only the destination register as key and base;
   - pure writes / ALU writing a destination (`MOV/MOVS/MOVW/MOVT/MOVEQ/
     MOVNE/MVN/MVNS/UXTB/UXTH/SXTB/SXTH/LSL/LSR/ASR/LSLS/LSRS/ASRS/AND/ORR/
     BIC/EOR/ANDS/ORRS/BICS/EORS/ADD/SUB/ADDS/SUBS/MUL/MULS/UDIV/UBFX`; dest
     sp clears all) -> kill the destination as key and base;
   - anything else -> clear all.
   Dataflow merges blocks by keeping only facts identical on both sides;
   iterate to fixed point; hit detection replays reachable blocks with solved
   IN/OUT (counting/recording only); delete all hit LDR lines in block order.
3. **bnext fallthrough branch removal**: for `B .Ltarget`, skip forward over
   blank lines, label lines and `.loc/.cfi/.size/.type` directives; if `target`
   is among the skipped labels and a real instruction line (not starting with
   `.`, not a label) follows, delete the `B` line (4 B in practice).
4. **condinv conditional branch inversion**: for `B<cond> T` (`cond in BEQ/
   BNE/BCS/BCC/BMI/BPL/BVS/BVC/BHI/BLS/BGE/BLT/BGT/BLE/BHS/BLO`; previous line
   does not start with `IT`): skip blank/label/directive lines to the next real
   instruction line `j`, which must be `B U`; after `B` skip blank/label/
   directive lines and require `T` among those labels (so `T` sits right after
   `j`) and `U` in the whole-TU label table; using the phase-start layout:
   `wB` is line `j`'s width (default 2),
   `unew = addr(U) - (wB if line(U) > j else 0)`,
   `delta = unew - (addr(i) + 4)`, requiring `-256 <= delta <= 254` and even;
   on hit rewrite line i to `B<!cond> U` (inverse table BEQ<->BNE, BCS<->BCC,
   BMI<->BPL, BVS<->BVC, BHI<->BLS, BGE<->BLT, BGT<->BLE, BHS<->BLO) and delete
   line j.
5. **movwpool constant-pool loads**: scan all `.L...:` label lines i whose next
   line is `.word <const>` (`int(x,0) & 0xffffffff`) into a pool table; the
   line before the label: trimmed text `.arkdataw` -> marker=1, starting with
   `.arkdatasymw` -> marker=2, otherwise 0. Then scan `MOVW rD,#lo` or
   `MOVS rD,#lo` (MOVS requires `0 <= lo <= 255`; lo/hi decimal 0..65535; rD
   low register r0..r7) immediately followed by `MOVT rD,#hi`: width check
   (MOVW/MOVT need w1=w2=4; MOVS/MOVT need w1=2, w2=4); if line i-1 starts with
   `.arkdatasym` skip; if line i-1 trims to `.arkdata` then marked=True (else
   False); compose `v2 = (lo & 0xffff) | ((hi & 0xffff) << 16)`; choose a pool
   entry with the same value and (marker==1 when marked / marker==0 when not);
   using the current layout `ia = addr(i)`, `wa = addr(pool label)`, require
   `wa > ia`, `off = wa - ((ia+4)&~3)` with `0 <= off <= 1020` and `off % 4 == 0`;
   on hit rewrite `MOVW/MOVS` to `LDR rD, <pool_label>` (2 B), delete the
   `MOVT` line; if marked also delete the `.arkdata` line at i-1. Apply each hit
   immediately, re-lay out and rescan until no candidate remains.

All 5 rules are off by default (opt-in); unmatched lines stay byte-identical;
no new labels; the function set is unchanged.

## 2. Frozen criteria (before implementation; not changed after reading the numbers)

Corpus and arms: 95 TU with the S195 ON full flags (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold
-fopt-slimfold -fopt-deepfold -fopt-dupfold -fopt-thinfold`) is the **OFF arm**
(5,613 instructions / 13,912 code bytes / 236,712 text chars); **ON arm** = OFF
arm + `-fopt-microfold`. Primary metric is the LE u32 `code_len` at offset 8..12
of the `-c` functional object `ARKOBJ2`.

1. **Bar and position**: ON must save **>=200 B** total code bytes over OFF on
   the 95 TUs to pass the bar; pass or not, the batch ships **opt-in, off by
   default** without changing existing test pins or the recommended flag list.
   No unit may grow; **function set unchanged** (no deleting, adding or
   renaming functions); **existing label set unchanged** (no renaming, deleting
   or adding labels); ON instruction count must not exceed OFF. Pre-registered
   expectation: 95 TU code bytes 13,912 -> about **13,708 B** (prototype text
   pass measured **204 B** saved, 1.466%), instructions 5,613 -> about **5,533**
   (-80), text chars 236,712 -> about **235,017** (-1,695);
   13,708 / 13,920 = **0.98477x**, **212 B below armcc 13,920 B** (still below
   armcc, recorded honestly). If measured <200 B, record missing the bar
   honestly and do not relax the criteria; if measured differs from the
   prototype, fill in the actual figures and explain why.
2. **OFF IS OFF**: without the flag and with `-fno-opt-microfold`, the 95-unit
   `-c` code bytes and `-S` text are byte-identical per unit and identical to
   the S195 ON arm (5,613 / 13,912 / 236,712); existing pins unchanged.
3. **Shape**: ON vs OFF `-S` changes may only be the 5 rewrite classes of
   section 1.1; unmatched lines stay byte-identical; no new labels; existing
   labels neither deleted nor renamed; function set unchanged; no line other
   than the listed deletions/rewrites/`.arkdata` deletion may change.
4. **Semantics**: executable fixtures cover positive and key negative cases
   per rule (both arms same return value, 512-byte SRAM snapshot and sp; ON
   code never grows; all 95 TUs compile):
   - rmwchain positive: mode B (rA dead) merges multiple RMWs into one
     `LDR/OP/STR`; mode A (rA live) merges into consecutive `OP`s on rA dropping
     reloads/intermediate stores; negative: different base/imm chain, rC equals
     base or rA, unencodable immediate;
   - domldr positive: dominating duplicate `[rb,#0]` load deleted; negative: a
     store/`BL`/IT block in between clears facts, `PUSH/POP` keeps non-sp facts
     without mis-deleting popped registers, `rd==rb`;
   - bnext positive: `B .L` immediately followed by its target label is
     deleted; negative: other instructions after the target label, not
     fallthrough;
   - condinv positive: `B<cond> T` + `T:` + `B U` becomes `B<!cond> U` with the
     `B` deleted; negative: distance outside [-256,254], odd, IT-protected
     line, target not in the whole-TU label table;
   - movwpool positive: `MOVW/MOVT` rebuilding an existing pool constant
     becomes `LDR rD, .Lpool` with `MOVT` deleted (and `.arkdata` deleted when
     marked); negative: value mismatch, pool distance out of range / not
     4-aligned, marker does not match marked, `.arkdatasym` previous line
     skipped, pool before the pair.
   (Natural-C fixtures that cannot be constructed due to codegen shapes are
   explicitly skipped and recorded per the S194/S195 convention.)
5. **Crop**: with `-DARKCC_FEATURE_OPT_MICROFOLD=0`, `-fopt-microfold` is
   refused by name (`C3900U`), `-fno-opt-microfold` is still accepted; the
   cropped build's no-flag outputs are byte-identical to the full build's
   `-S`/`-c`.

## 3. Pre-implementation quantification (S195 ON 95 TU text + 5-rule text prototype reassembled)

The prototype (`proto196_A.py`) ran the section 1 rules on the 95 TU S195 ON
text, reassembled with the full S195 assembly flags and read `ARKOBJ2`
`code_len`; 95/95 assembled, 0 failed. The reassembled baseline total equals
**13,912 B** exactly (byte-identical to S195):

| Rule | Hits | Static bytes | Notes |
|---|---:|---:|---|
| rmwchain RMW chain merging | 18 chains (B 8 / A 10) | 148 | reload/intermediate store removal |
| domldr dominating redundant load removal | 4 | 14 | all word loads with offset 0 |
| bnext fallthrough branch removal | 2 | 8 | `hal.c` / `hal_dma.c` |
| condinv conditional branch inversion | 4 | 8 | all in `stm32f4xx_hal_rcc.c` |
| movwpool constant-pool load | 8 | 34 | duplicate 32-bit constants in pool |
| **Total (prototype reassembled)** | **36 hits** | **-204 B (13,912->13,708)** | 11 units down, 84 unchanged, 0 up |

- The static byte sum (212 B) differs from the reassembled saving (204 B):
  the `-fopt-branch` planner redistributes branch widths across phases; the
  final metric is the 95 TU reassembled total 13,912 -> 13,708 (-204 B).
- Instructions and text: under the existing `is_insn` metric, instructions
  5,613 -> **5,533** (-80); `-S` text chars 236,712 -> **235,017** (-1,695); no
  unit grows.
- Per-unit code bytes (OFF->ON; 11 down, 84 unchanged, 0 up): `gpio.c` 80->72
  (-8), `stm32f4xx_hal.c` 556->536 (-20), `stm32f4xx_hal_dma.c` 1,924->1,920
  (-4), `stm32f4xx_hal_dma_ex.c` 2,200->2,188 (-12), `stm32f4xx_hal_flash.c`
  888->844 (-44), `stm32f4xx_hal_flash_ex.c` 1,040->1,012 (-28),
  `stm32f4xx_hal_pwr.c` 416->408 (-8), `stm32f4xx_hal_rcc.c` 1,940->1,892
  (-48), `stm32f4xx_hal_rcc_ex.c` 968->952 (-16), `stm32f4xx_ll_utils.c`
  780->776 (-4), `system_stm32f4xx.c` 228->216 (-12).
- Pre-registered expectation: 95 TU code bytes 13,912 -> about **13,708 B**,
  -204 B (-1.466%) >= the 200 B bar (4 B margin); 13,708 / 13,920 =
  **0.98477x**, **212 B below armcc** (filled in honestly after reading).
- Risks and conservative guards: unknown mnemonics/malformed IT -> whole
  function skipped; `domldr` clears all facts on any store/unknown instruction
  (alias-safe), `PUSH/POP` only keep/kill restricted facts; `bnext`/`condinv`
  skip when the previous line is an IT header (IT protection; corpus hits are
  all outside IT blocks); `condinv` distance uses the phase-start layout and
  checks `[-256,254]` even; `movwpool` strictly checks width, marker, alignment
  and `0..1020` range; the candidate rule needing the `CMN` mnemonic was cut
  (the arkcc assembler does not support `CMN`).

## 4. Implementation plan

In `src/backend/arm/backend_arm.c`, reuse the S195 `tf_*` text-layer framework:

- Change the guard of the S195 `#if ARKCC_FEATURE_OPT_THINFOLD` shared framework
  block (`TfItem/TfAn/tf_parse_func/tf_an_build/tf_apply_edits/df_layout_text`
  and `tf_*` helpers) to
  `#if ARKCC_FEATURE_OPT_THINFOLD || ARKCC_FEATURE_OPT_MICROFOLD`;
  `ark_thinfold_text` and its call site remain guarded only by
  `ARKCC_FEATURE_OPT_THINFOLD`.
- Add a `#if ARKCC_FEATURE_OPT_MICROFOLD` section: `ark_microfold_text(AsmBuffer
  *b)` and `mf_*` implementations of the 5 rules (ported from section 1.1 and
  the prototype; `rmwchain` implements `thumb_imm_ok`/`compose_seq` and basic
  block chain scanning; `domldr` uses a 16-entry `hold[16]` array for the
  must-available dataflow; `bnext`/`condinv` use the current `df_layout_text`
  layout; `movwpool` loops single-hit apply and re-layout). Call it once at the
  end of the `codegen_arm` text chain after `ark_thinfold_text`, only when
  `g_config.enable_opt_microfold && buf.len > 0`; forward declaration as in
  S195.
- Config wiring (S195 template): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_MICROFOLD` (0 when `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_DEEPFOLD`, else 1);
  `include/config.h` adds `enable_opt_microfold` (default 0); `src/config.c`
  defaults off, parses `-fopt-microfold`/`-fno-opt-microfold`/`microfold`, logs
  it; `src/main.c` refuses `-fopt-microfold` by name with `C3900U` when cropped
  (`!ARKCC_FEATURE_OPT_MICROFOLD`) while still accepting `-fno-opt-microfold`;
  `Makefile` adds a `test-microfold` target running
  `tests/run_microfold_tests.py` into the `test` list.
- Tests `tests/run_microfold_tests.py`: modeled on `run_thinfold_tests.py` --
  95 TU OFF IS OFF pins (5,613 / 13,912 / 236,712), ON total pins (expected
  5,533 / 13,708 / text filled in after measuring), 200 B bar and armcc ratio
  assertions, per-unit code pins and no growth, function/label sets unchanged,
  line-shape classification, positive/negative unicorn fixtures per rule (same
  return value/SRAM/sp), cropped build `C3900U` and no-flag identity.
- Assembler side: expected no assembler change; rules only emit existing
  mnemonic forms (`LDR/STR/OP/B<cond>`).

## 5. Measured results (filled in after implementation; section 2 criteria unchanged)

- Implementation and wiring: `src/backend/arm/backend_arm.c` reuses the S195
  `tf_*` text-layer framework under
  `#if ARKCC_FEATURE_OPT_THINFOLD || ARKCC_FEATURE_OPT_MICROFOLD`; a new
  `#if ARKCC_FEATURE_OPT_MICROFOLD` section implements `ark_microfold_text`
  with `mf_phase_rmwchain / mf_phase_domldr / mf_phase_bnext /
  mf_phase_condinv / mf_phase_movwpool` in the fixed phase order rmwchain ->
  domldr -> bnext -> condinv -> movwpool, invoked once after
  `ark_thinfold_text`; new code has 0 GCC `-Wall -Wextra` warnings and the
  build has 0 errors. `ARKCC_FEATURE_OPT_MICROFOLD` defaults to 1 (cropped to
  0 when `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT ||
  !ARKCC_FEATURE_OPT_DEEPFOLD`); `-fopt-microfold` enables it (off by
  default), `-fno-opt-microfold` disables it. The C implementation matches
  the pre-registered prototype exactly on the 95 TU measurement (all three
  totals and every per-unit code/text pin).
- Three-arm measurement (95 TU, full S195 ON flags):

  | Arm | Instructions | Code bytes | Text chars |
  |---|---:|---:|---:|
  | OFF (no flag) | 5,613 | 13,912 | 236,712 |
  | `-fno-opt-microfold` | 5,613 | 13,912 | 236,712 |
  | `-fopt-microfold` | 5,533 | **13,708** | 235,017 |

- OFF IS OFF: without the flag and with `-fno-opt-microfold`, the 95-unit `-c`
  code bytes and `-S` text are byte-identical per unit (0 differences) and
  match the S195 ON pins exactly; 0 compile errors; 0 units grow in code bytes;
  0 units grow in instruction count; instructions 5,613 -> 5,533 (-80), text
  236,712 -> 235,017 (-1,695).
- Bar and position: net saving **204 B (-1.466%) >= the 200 B bar** (4 B
  margin); 13,708 / 13,920 = **0.98477x** (RATIO 9848), **212 B below armcc
  13,920 B**; still opt-in off by default, existing test pins and the
  recommended list unchanged.
- Per-unit code bytes (OFF->ON; 11 units down, other 84 unchanged, 0 up):
  `gpio.c` 80->72 (-8), `stm32f4xx_hal.c` 556->536 (-20),
  `stm32f4xx_hal_dma.c` 1,924->1,920 (-4), `stm32f4xx_hal_dma_ex.c`
  2,200->2,188 (-12), `stm32f4xx_hal_flash.c` 888->844 (-44),
  `stm32f4xx_hal_flash_ex.c` 1,040->1,012 (-28), `stm32f4xx_hal_pwr.c`
  416->408 (-8), `stm32f4xx_hal_rcc.c` 1,940->1,892 (-48),
  `stm32f4xx_hal_rcc_ex.c` 968->952 (-16), `stm32f4xx_ll_utils.c` 780->776
  (-4), `system_stm32f4xx.c` 228->216 (-12).
- Text changes in 11 units (chars, OFF->ON): `gpio.c` 1039->978,
  `stm32f4xx_hal.c` 9810->9638, `stm32f4xx_hal_dma.c` 28189->28133,
  `stm32f4xx_hal_dma_ex.c` 47047->46984, `stm32f4xx_hal_flash.c`
  13433->13036, `stm32f4xx_hal_flash_ex.c` 15010->14752,
  `stm32f4xx_hal_pwr.c` 7406->7337, `stm32f4xx_hal_rcc.c` 26522->26140,
  `stm32f4xx_hal_rcc_ex.c` 12864->12712, `stm32f4xx_ll_utils.c`
  12676->12655, `system_stm32f4xx.c` 2749->2685; the other 84 units are
  byte-identical in text and code; all 95 units keep their function set and
  label set (no label added, deleted or renamed).
- Line-shape tallies (rule rewrite pairing + remaining deleted lines):
  rmwB 8, rmwA 19, condinv 4, movw 8, dom 4, bnext 2; deleted del:LDR 39,
  del:ORR 19, del:STR 27, del:BIC 16, del:B 6, del:.arkdata 7, del:MOVS 7,
  del:MOVT 8, del:BEQ 3, del:BMI 1, del:MOVW 1. Per-unit shape pins (pinned in
  `run_microfold_tests.py`): `gpio.c` {rmwB:1, del:LDR:2, del:ORR:2, del:STR:1};
  `stm32f4xx_hal.c` {rmwA:2, movw:3, del:LDR:2, del:ORR:2, del:STR:2, del:B:1,
  del:.arkdata:3, del:MOVS:3, del:MOVT:3, bnext:1};
  `stm32f4xx_hal_dma.c` {movw:1, del:B:1, del:.arkdata:1, del:MOVS:1,
  del:MOVT:1, bnext:1}; `stm32f4xx_hal_dma_ex.c` {del:LDR:3, dom:3};
  `stm32f4xx_hal_flash.c` {rmwB:1, rmwA:8, movw:1, del:STR:9, del:LDR:10,
  del:ORR:5, del:BIC:5, del:.arkdata:1, del:MOVS:1, del:MOVT:1};
  `stm32f4xx_hal_flash_ex.c` {rmwB:1, rmwA:5, del:LDR:7, del:ORR:4,
  del:STR:6, del:BIC:3}; `stm32f4xx_hal_pwr.c` {rmwB:1, del:LDR:2, del:ORR:1,
  del:STR:1, del:BIC:1}; `stm32f4xx_hal_rcc.c` {rmwB:4, condinv:4, del:B:4,
  del:LDR:8, del:ORR:4, del:STR:4, del:BIC:4, del:BEQ:3, del:BMI:1};
  `stm32f4xx_hal_rcc_ex.c` {rmwA:4, del:LDR:4, del:STR:4, del:BIC:3,
  del:ORR:1}; `stm32f4xx_ll_utils.c` {del:LDR:1, dom:1};
  `system_stm32f4xx.c` {movw:3, del:MOVW:1, del:MOVT:3, del:.arkdata:2,
  del:MOVS:2}.
- Executable fixtures (unicorn; both arms return the same value, 512-byte SRAM
  snapshot and sp, and ON code never grows):
  - rmwchain mode B positive `f()`: `LDR r2,[r0]` + `ORR r2,r2,#132` merged,
    code 96->88 B, return value 132;
  - rmwchain mode A positive `f()`: consecutive `ORR r1,r1,#4` / `#128`,
    intermediate `STR r2,[r0]` 3->1, code 104->96 B, return value 132;
  - rmwchain negative (different bases): both arms byte-identical, return 132;
  - domldr positive `d4()`: `LDR r2,[r1,#0]` 2->1, code 104->100 B, return 11;
  - domldr negative (store alias): both arms byte-identical, return 17;
  - bnext positive `f()`: removes `B .L_f_3`, code 80->76 B, return 0;
  - bnext negative: both arms byte-identical, return 6;
  - condinv positive `e1()`: `BLS .L_e1_2` + `B .Ltail_0` -> `BHI .Ltail_0`,
    code 96->94 B, return 1;
  - condinv far-target negative `far4()` (300 stores push the shared tail out
    of branch range): both arms byte-identical, keeps `BLS .L_far4_2` +
    `B .Ltail_0`, return 1;
  - movwpool positive `__arkcc_init_globals`: `.arkdata` 4->2,
    `MOVT r1,#8192` 3->1, `LDR r1,.Llit_ps_1` / `LDR r1,.Llit_ps_0` appear,
    code 108->100 B, return 16;
  - movwpool negative (no matching pool word): both arms byte-identical,
    return 7.
  Fine-grained sub-cases not constructible from natural C (rmwchain
  base/rA/rC guards and NOOP/unencodable immediate, chains across transparent
  labels, domldr PUSH/POP sp facts, bnext with no following instruction,
  condinv IT protection / target outside the label table, movwpool pool
  distance out of range / unaligned / marker mismatch / `.arkdatasym` / pool
  before use) are explicitly skipped in the test per section 2.4 (7 skips);
  the 95 TU corpus covers every rule's hit form and the total pins.

## 6. Gate and regression (filled in after implementation)

- `tests/run_microfold_tests.py` is added and wired into `Makefile` `test`
  (target `test-microfold`): 95 TU three-arm compile and OFF IS OFF, OFF/ON
  three-number pins, 200 B bar and armcc ratio, 11-unit per-unit code pins,
  11-unit text char + SHA256 pins, 84 units byte-identical, function set and
  instruction count non-growing, per-unit and total line-shape pins, 95-unit
  label set unchanged, 11 positive/negative fixtures executed in both arms
  with unicorn, 7 explicit skips, cropped build `C3900U` and no-flag
  `-S`/`-c` byte identity.
- Measured: `env -u PYTHONHOME -u PYTHONPATH <python> tests/run_microfold_tests.py
  ./arkcc.exe` passes every check (`TEST_EXIT=0`, 7 explicit skips, all
  natural-C fixture gaps, reasons recorded in section 5).
- Cropped build `-DARKCC_FEATURE_OPT_MICROFOLD=0`: `-fopt-microfold` is
  refused by name with `C3900U`; `-fno-opt-microfold` is still accepted;
  no-flag `-S` and `-c` outputs are byte-identical to the full build's.
- Full regression `make test`: `MAKE_EXIT=0`, every test target passed (including `test-microfold` at the end of the list); the 3,698-line log has 71 `all checks passed` lines, 0 `FAIL`/`Traceback`/`make: ***` lines, and `run_microfold_tests.py` ends with `all checks passed (7 skipped)` before a clean exit.
