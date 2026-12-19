# S197: Guard folding -- range-guarded equality comparison pruning (`-fopt-guardfold`)

**Status**: pre-registered (criteria frozen before implementation; not
changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S196 `-fopt-microfold`, the 95 STM32F4 HAL TUs are at **13,708 B** of
code (5,533 instructions / 235,017 text bytes; armcc `-O2` baseline 13,920 B,
212 B below armcc). Per the user's instruction this batch **keeps pushing
down from 13,708 B**, using a channel not used by S188-S196: **range-guarded
equality pruning**, implemented as a new TU-level text pass
`ark_guardfold_text` ("guard folding"), called once at the end of the
`codegen_arm` text chain after `ark_microfold_text`, enabled by the single
flag `-fopt-guardfold`.

### 1.0 Motivation (S196 ON 95 TU measurements)

After S196 the largest single remaining text waste is
`HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c` (1,916 B / 873
instructions): each of the 5 `__HAL_DMA_CLEAR_FLAG(hdma,
__HAL_DMA_GET_*_FLAG_INDEX(hdma))` macros expands into a 16-way comparison
tree, 20 leaves in total. Each leaf is first bounded by an outer unsigned
binary guard (`CMP r4, .Llit; BLS/BHI`) to an interval of stream addresses
(e.g. `r4 >= 0x40026459`), but still performs a **4-candidate equality chain**
for each of 3 base-address groups:

```
    SUBS r7, r4, r9        ; r7 = r4 - 0x40026010
    BEQ .Lcf_..._112
    CMP r7, r10            ; r10 = 1024
    BEQ .Lcf_..._112
    CMP r7, #96
    BEQ .Lcf_..._112
    CMP r7, r11            ; r11 = 1120
    BNE .L_..._20
```

Here `r7 >= 0x449`, so `r7 == 0` / `r7 == 1024` / `r7 == 96` are excluded by
the guard and can never hit; `CBZ r7, .Lcf_...` (candidate offset `+0`) can
never hit either. S188-S196 had no interval (bounds) dataflow, so these dead
compares/branches were never deleted.

This pass runs a forward **must-constant + unsigned interval (guard) dataflow
with affine tracking** (`rD = rRoot + delta`) along the CFG and deletes dead
equality branches (`BEQ`/`CBZ`, plus a dead pure `CMP`) when equality is
proved impossible, in a single round. On the 95 TUs only
`stm32f4xx_hal_dma_ex.c` hits; the other 94 units stay byte-identical.

### 1.1 Shared analysis model

- **Function boundaries and items**: reuses the S195 `tf_*` framework
  (`tf_parse_func` -> `TfItems`; `TfAn` blocks / label map / succ). Unknown
  mnemonics or malformed IT blocks leave the whole function unchanged.
  `ITBLOCK` is opaque: its transfer clears the whole state and never prunes.
- **Blocks and CFG**: `tf_an_build`. Blocks hold instruction items only;
  branch target labels map to blocks. Each successor edge of a conditional
  branch or `CBZ/CBNZ` is classified as taken (target label) or fallthrough
  (next block).
- **State domain (block IN/OUT)**:
  - `const[16]`: register -> 32-bit must constant;
  - `bounds[16]`: register -> unsigned interval `[lo, hi]` (`lo <= hi`);
  - `aff[16]`: register -> `(root, delta)` meaning the register currently
    holds `root + delta` (signed `delta`, `root` not rewritten since);
  - `flags`: usable info from the most recent flag-writing instruction:
    `none` / `('cmp', reg, K)` (`CMP reg, K`, K a must constant) /
    `('zero', reg)` (SUBS/ADDS/MOVS/ANDS/... where Z means result == 0).
- **Entry state**: entry block IN is empty; unreachable blocks do not prune.
- **Transfer** (per instruction; writing register `kwrite(r)` clears `r`'s
  const/bounds/aff and drops affine entries with `root == r`):
  - `CMP rX, <const>` (`#imm` or a must-constant register) ->
    `flags = ('cmp', rX, K)`; non-constant `CMP`, `CMN/TST/TEQ` -> `none`;
  - conditional branch / `B/BX/CBZ/CBNZ` / `PUSH` / stores (`STR/STRB/STRH/
    STRD/STMDB/STMIA`) / `DSB/ISB/DMB/NOP/SEV/WFE/WFI/YIELD/CPSID/CPSIE`:
    state unchanged;
  - `BL/BLX`: kill `r0-r3,r12,lr` and `flags`;
  - `POP/LDMIA`: kill listed `r0..r12` registers (flags untouched);
  - `LDR rD, .Llit_*`: if the label is a TU-wide `.word <const>` pool entry ->
    `const[rD]=v`, `bounds[rD]=[v,v]`; other `LDR*` (incl. `LDRD`) ->
    `kwrite` the destination;
  - `MOV/MOVS/MOVW rD, #imm` or constant register -> constant, `bounds=[v,v]`;
    `MOV/MOVS rD, rS` with rS affine -> copy `(root,delta)` and bounds;
    otherwise `kwrite(rD)`; `MOVS` also sets `flags = ('zero', rD)`;
  - `ADD/ADDS/ADDW/SUB/SUBS/SUBW rD, rA, <const>` (3 operands, `<const>` is
    `#imm` or a must-constant register): if `rA` constant -> constant fold;
    else `aff[rD] = (root, delta +/- k)` (inherits rA's root/delta when rA is
    affine), `bounds[rD]` shifted from root's bounds (only without 32-bit
    wrap); `ADDS/SUBS` set `flags = ('zero', rD)`;
  - logic/shift/mul/extend (listed in the Chinese doc) -> `kwrite` dest;
    S-suffixed forms set `flags = ('zero', rD)`;
  - any other unknown instruction -> `kwrite` first register operand,
    `flags = none`.
- **Edge constraints**: when a block ends in a conditional branch and `flags`
  is `('cmp', reg, K)` or `('zero', reg)`, tighten `bounds[reg]` on the taken
  / fallthrough edges by the condition:
  - `BEQ` taken / `BNE` not taken -> `[K, K]` (K=0 for `zero`);
  - `BLS` taken -> `hi=min(hi,K)`, else `lo=max(lo,K+1)`;
  - `BHI` taken -> `lo=max(lo,K+1)`, else `hi=min(hi,K)`;
  - `BCS/BHS` taken -> `lo=max(lo,K)`, else `hi=min(hi,K-1)`;
  - `BCC/BLO` taken -> `hi=min(hi,K-1)`, else `lo=max(lo,K)`;
  - an empty interval drops that register's bounds (no reachability
    tracking); signed `BGE/BLT/BGT/BLE` and `flags = none` add nothing;
    `CBZ/CBNZ` edges add nothing.
- **Join (block IN)**: constants only if equal on both sides; affine only if
  identical (a constant register never keeps affine); bounds intersect
  (`max(lo)` / `min(hi)`, dropped if empty); `flags` only if identical.
  Iterate the worklist to a fixed point (first arrival takes the edge state).
- **Equality possibility** `eq_possible(state, reg, target)`:
  1. `reg` must-constant -> equals `target`?
  2. `reg` bounds and `target` outside `[lo,hi]` -> impossible;
  3. `reg` affine `(root, delta)`: root constant -> check
     `root + delta == target (mod 2^32)`; root bounds with
     `cand = (target - delta) mod 2^32` outside `[lo,hi]` -> impossible;
  4. otherwise possible (no prune).

### 1.2 Rule (one rule family: range-guarded equality pruning)

For each reachable block replay the state in block order; at a branch:

1. **Dead BEQ**: block ends with `BEQ .L` whose equality target is impossible
   (`flags = ('cmp', r, K)` -> `!eq_possible(r, K)`; `flags = ('zero', r)` ->
   `!eq_possible(r, 0)`), and the fallthrough block exists and its first
   instruction writes flags (`CMP/CMN/TST/TEQ` or an S-suffixed flag writer)
   or is an unconditional transfer (`B/BX/BL/BLX` or `POP` with `pc`):
   - delete the `BEQ` line;
   - if `flags` came from the **nearest flag-writing instruction in the same
     block** and that instruction is a pure `CMP` (no register result), delete
     that `CMP` line as well; if the flag source is a register-writing
     instruction such as `SUBS`, delete only the `BEQ`.
2. **Dead CBZ**: block ends with `CBZ rD, .L` and `!eq_possible(rD, 0)`, with
   the same fallthrough safety guard: delete the `CBZ` line.

**Safety boundary**: only prune when `flags` is fully tracked;
`eq_possible` returns false only with evidence (constant / bounds / affine
difference to a bounded root); deleting `CMP` is guarded by "the fallthrough
block's first instruction writes flags or is an unconditional transfer" so
flags are dead before `CMP` goes; no label/directive line is deleted; no line
is added; unmatched lines stay byte-identical; function and label sets are
unchanged.

**Not a repeat of S188-S196**: existing passes use constant propagation (S195
`const0`/`deadblk`, ...), local pattern matching (S196's 5 rules, S194
RLE/POOL/TM) and expression/candidate-set rewriting (S187 cmphoist, S173
cmpbase). This rule is the first to use an **unsigned interval (guard)
forward dataflow plus affine root inversion**, pruning solely because the
interval excludes the equality target.

## 2. Frozen criteria (before implementation, not changed after reading)

Corpus and arms: 95 TUs on the full S196 ON flag set (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold
-fopt-slimfold -fopt-deepfold -fopt-dupfold -fopt-thinfold -fopt-microfold`)
are the **OFF arm** (5,533 instructions / 13,708 code bytes / 235,017 text
chars); the **ON arm** = OFF + `-fopt-guardfold`. Primary metric is the LE u32
`code_len` at offset 8..12 of the `-c` object `ARKOBJ2`.

1. **Bar and position**: ON must save **>= 200 B** of total 95-TU code bytes
   against OFF to pass the bar; either way it ships **opt-in, off by default**,
   without changing existing test pins or recommended config lists. No unit
   grows in code bytes; the **function set is unchanged**; the **existing label
   set is unchanged** (no label added, removed or renamed); ON instruction
   count must not exceed OFF. Pre-registered expectation: 13,708 -> about
   **13,324 B** (prototype text rewrite measured **-384 B**, 2.801%),
   5,533 -> about **5,336** instructions (-197), text 235,017 -> about
   **231,057** chars (-3,960); 13,324 / 13,920 = **0.95718x** (RATIO 9572),
   **596 B below armcc 13,920 B**. If the measurement is < 200 B the miss is
   reported as-is without relaxing the bar; any difference from the prototype
   is back-filled and explained.
2. **OFF IS OFF**: without the flag and with `-fno-opt-guardfold`, all 95
   units' `-c` code bytes and `-S` text are byte-identical per unit and equal
   to the S196 ON arm (5,533 / 13,708 / 235,017); existing pins unchanged.
3. **Shape**: ON vs OFF `-S` text changes may only be the deletions of §1.2
   (`BEQ`, `CBZ`, `CMP` lines); no line is added or rewritten; no label,
   directive or function is deleted or renamed; unmatched lines stay
   byte-identical.
4. **Semantics**: executable fixtures cover positives and key negatives
   (both arms return the same value, 512-byte SRAM snapshot and sp; ON code
   never larger; all 95 TUs compile):
   - positive: comparisons that can never hit inside an unsigned range guard
     on a runtime address (`BEQ`/`CBZ`) are deleted, pure `CMP` + `BEQ` in
     pairs;
   - negative: comparisons inside the guard interval are kept; without a
     range guard (no bounds) they are kept; signed guards (`BGE/BLT/BGT/BLE`)
     are conservatively not pruned; `IT` blocks are not pruned; `CMP` is not
     deleted when the fallthrough's first instruction reads flags (not a
     flag writer / unconditional transfer).
   (Fixtures that natural C cannot generate are explicitly skipped per the
   S194/S195 convention and recorded as-is.)
5. **Crop**: with `-DARKCC_FEATURE_OPT_GUARDFOLD=0`, `-fopt-guardfold` is
   refused by name (`C3900U`) and `-fno-opt-guardfold` is still accepted;
   the cropped build without the flag matches the full build's `-S`/`-c`
   byte-for-byte.

## 3. Pre-implementation measurement (S196 ON 95 TU texts + prototype rewrite, re-assembled)

Prototype (`guardprune.py` + `drv197.py`) ran §1.1/§1.2 over the 95 S196 ON
texts, re-assembled with the full S197 assemble flags and read `ARKOBJ2`
`code_len`; 95/95 assemblies succeeded. The baseline re-assembled sum equals
**13,708 B** exactly (byte-identical to S196):

| Rule | Hits | Deleted insns | Nominal bytes | Note |
|---|---:|---:|---:|---|
| Dead BEQ (paired CMP+BEQ) | 79 | 158 | 158 | all in the 20 leaf compare chains of `stm32f4xx_hal_dma_ex.c` |
| Dead BEQ (`SUBS;BEQ`, BEQ only) | 28 | 28 | 28 | same |
| Dead CBZ (CBZ deleted) | 11 | 11 | 11 | same |
| **Total (prototype re-assembly measured)** | **118 places** | **197** | **-384 B (13,708 -> 13,324)** | 1 unit shrinks, 94 unchanged, 0 grow |

- The 197 deleted instructions (including 79 two-high-register `CMP r7, r10`,
  16-bit in Thumb-1 `CMP Rn, Rm`; `BEQ`/`CBZ` are 16-bit) nominal 2 B each =
  394 B; re-assembled net saving is **384 B** (the 10 B difference is
  `.align`/literal-pool layout back-fill after deletion). The official number
  is the re-assembled 95-TU code bytes 13,708 -> 13,324 (-384 B).
- Instructions and text: `-S` instruction count 5,533 -> **5,335** (-198);
  text chars 235,017 -> **231,033** (-3,984); no unit grows.
- Per-unit code bytes (OFF -> ON; 1 shrinks, 94 identical, 0 grow):
  `stm32f4xx_hal_dma_ex.c` 2,188 -> 1,804 (-384); the other 94 units are
  byte-identical.
- Pre-registered expectation: 13,708 -> about **13,324 B**, -384 B (-2.801%)
  >= 200 B bar (184 B margin); 13,324 / 13,920 = **0.95718x** (RATIO 9572),
  **596 B below armcc** (back-filled honestly after measurement).
- Risks and conservative surface: unknown mnemonics/malformed IT ->
  `tf_parse_func` skips; `ITBLOCK` clears the whole state; `BL/BLX` kills
  caller-saved + flags; signed conditions never prune; `flags = none` never
  prunes; `CMP` deletion guarded by the fallthrough block's first
  instruction; affine bounds only shifted without 32-bit wrap; an empty
  interval is dropped rather than tracking unreachability.

## 4. Implementation plan

In `src/backend/arm/backend_arm.c`, reuse the S195/S196 `tf_*` framework and
`mf_func_starts` / `tf_apply_edits` / `df_lines_*`:

- Extend the `#if ARKCC_FEATURE_OPT_THINFOLD || ARKCC_FEATURE_OPT_MICROFOLD`
  shared-framework guard to `|| ARKCC_FEATURE_OPT_GUARDFOLD`;
  `ark_thinfold_text` and `ark_microfold_text` keep their own guards.
- Add an `#if ARKCC_FEATURE_OPT_GUARDFOLD` section: `ark_guardfold_text(
  AsmBuffer *b)` and `gf_*` helpers (`GfState`, `gf_transfer`, `gf_join`,
  `gf_edge_constrain`, `gf_eq_possible`, TU `.Llit` pool table `GfPool`,
  forward dataflow over `TfAn` blocks/succ, pruning scan, `dead[]` deletion).
  Called once at the end of the `codegen_arm` text chain after
  `ark_microfold_text` (only when `g_config.enable_opt_guardfold && buf.len >
  0`); forward declaration like S196.
- Config wiring (S196 template): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_GUARDFOLD` (0 for `ARKCC_PROFILE_STM32_MIN`,
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_DEEPFOLD`, else 1);
  `include/config.h` adds `enable_opt_guardfold` (default 0); `src/config.c`
  defaults off, parses `-fopt-guardfold`/`-fno-opt-guardfold`/`guardfold`,
  logs it; `src/main.c` refuses `-fopt-guardfold` by name (`C3900U`) when
  cropped and still accepts `-fno-opt-guardfold`; `Makefile` adds
  `test-guardfold` calling `tests/run_guardfold_tests.py` and adds it to
  `test`.
- Test `tests/run_guardfold_tests.py` modelled on `run_microfold_tests.py`:
  OFF IS OFF 95-unit pins (5,533 / 13,708 / 235,017), ON pins (5,335 /
  13,324 / 231,033), 200 B bar and armcc ratio assertions, per-unit code pins
  and no growth, function/label set invariants, line-shape classifier (only
  del:BEQ / del:CBZ / del:CMP), positive/negative unicorn fixtures, cropped
  build `C3900U` and no-flag byte identity.
- Assembler: unchanged; the rule only deletes existing instruction lines.

## 5. Measured results (back-filled after implementation)

The C implementation of this batch (`ark_guardfold_text`, `src/backend/arm/backend_arm.c`) was measured on the 95 TUs under the frozen §2 criteria (OFF arm = full S196 ON flags; LE u32 `code_len` of `ARKOBJ2` in the `-c` object):

- **Three-arm totals (instructions / code bytes / text chars)**:
  - OFF: **5,533 / 13,708 / 235,017** (byte-identical to the S196 pin)
  - `-fno-opt-guardfold`: **byte-identical per unit** to OFF (OFF IS OFF passes)
  - ON (`+ -fopt-guardfold`): **5,335 / 13,324 / 231,033**
- **Gain**: code bytes **-384 B (-2.801%)**, clears the 200 B bar (**184 B** margin); instructions 5,533 -> 5,335 (**-198**); text -3,984 chars. 13,324 / 13,920 = **0.95718x** (RATIO 9572), **596 B below armcc 13,920 B**.
- **Difference from pre-registration (stated per §2)**: §2 wrote about **5,336 instructions / 231,057 chars** from the prototype; the C implementation first measured 5,336 / 231,056 (the Python prototype emitted an extra trailing blank line; the C text pass deletes lines without adding any, with an identical deleted line set: 107 BEQ / 79 CMP / 11 CBZ). The **S198 exact flag-setting model fix** (16-bit abbreviated `ADD/SUB/MOV` etc. actually set flags; `gf_addsub_sform` / `gf_insn_kills_flags`) then let guardfold prune one more dead BEQ, converging to **5,335 / 13,324 / 231,033** (-1 instruction, -23 text chars, code bytes unchanged at 13,324 B), shape **108 BEQ + 79 CMP + 11 CBZ = 198 lines**; `tests/run_guardfold_tests.py` and this section are back-filled with the corrected pins.
- **Per unit**: only `stm32f4xx_hal_dma_ex.c` changes, code **2,188 -> 1,804 B (-384)**, text **46,984 -> 43,000 chars** (off sha256 `6ddb362e1850074b7448c6d99706874fbf2f77dd582206821ac2c6ddaa3a080c`, on sha256 `7b81778b78d4860e69b1e3ab805d27a62ef068448c05cb4ddab045b1db8ec76c`); the other 94 units are byte-identical in `-c` code and `-S` text; no unit grows.
- **Shape (line-level sequence diff)**: only **108 BEQ + 79 CMP + 11 CBZ = 198 lines** deleted, nothing added or rewritten; labels/directives/functions preserved; function and label sets unchanged; no unit instruction count grows.
- **Rule hit distribution**: 79 paired `CMP+BEQ` deletions (158 lines), 28 `SUBS;BEQ` BEQ-only deletions (28 lines), 11 `CBZ` deletions (11 lines), 118 sites in total, matching the §3 prototype table; all in the 20 leaf comparison chains of `stm32f4xx_hal_dma_ex.c`.
- **Test `tests/run_guardfold_tests.py`**: all checks passed (`all checks passed (2 skipped)`):
  - Positive fixtures: `BEQ_POS_FIXTURE` deletes 8 out-of-range BEQs (and their 6 pure CMPs), keeps the in-range BEQs, code 352 -> 324 B, both arms return 40 with identical 512 B SRAM snapshot and sp; `CBZ_POS_FIXTURE` deletes 1 dead CBZ, code 184 -> 184 B, both arms return 0 with identical snapshot and sp;
  - Negative fixtures: `RANGE_NEG_FIXTURE` (guard covers all compared values) text unchanged; `NOGUARD_NEG_FIXTURE` (no range guard) byte-identical; `SIGNED_NEG_FIXTURE` (`BLE` signed guard) byte-identical; all three run with identical results in both arms;
  - Cropped build: with `-DARKCC_FEATURE_OPT_GUARDFOLD=0`, `-fopt-guardfold` is refused by name with `C3900U`, `-fno-opt-guardfold` is still accepted, and the no-flag text/object match the full build;
  - Explicit skips (2, due to natural-C code shapes): no prune inside `IT` blocks (the corpus ITE forms are only in `stm32f4xx_ll_utils.c`, which has no guard hits and is unchanged as a whole); a dead BEQ kept when the fallthrough block starts with a flag reader (natural C always emits a `CMP` before a conditional branch; the safety guard is exercised by all 197 corpus deletions).

## 6. Gate and regression (back-filled after implementation)

- **Build**: full `arkcc.exe` build `BUILD_EXIT=0`; the new `ARKCC_FEATURE_OPT_GUARDFOLD` section (`src/backend/arm/backend_arm.c`) adds **0 new warnings**. The cropped build (`-DARKCC_FEATURE_OPT_GUARDFOLD=0`) passes: `-fopt-guardfold` is refused by name with `C3900U`, `-fno-opt-guardfold` is still accepted, and with no flag the text and object match the full build.
- **Unit test**: `tests/run_guardfold_tests.py` all checks passed (`all checks passed (2 skipped)`, `EXIT=0`); wired into the `Makefile` `test` list as `test-guardfold` after `test-microfold`.
- **Test fixes (implementation and pins unchanged)**:
  1. `shape_of` now uses a line-sequence diff (`difflib.SequenceMatcher`) instead of a line-multiset difference: the multiset cancelled repeated instruction lines (e.g. several `CMP r7, r10` occurrences elsewhere in the file) and only counted 53 BEQ / 3 CMP / 11 CBZ; the sequence diff counts by position and measures **108 BEQ / 79 CMP / 11 CBZ** (after the S198 correction), matching the pin, while keeping the shape rule (deletions only; BEQ / CBZ / pure CMP only; nothing added or rewritten).
  2. The `BEQ_POS_FIXTURE` assertion was corrected to the actual assembly shape: `if (v > bound) r = GETFLAG(v); else r = GETFLAG(v);` leaves one 12-way equality chain in each branch when not merged, so the ON arm deletes **8 BEQs + 6 CMPs** in total (code 352 -> 324 B), keeps the in-range BEQs, and both arms return 40 with identical 512 B snapshot and sp.
- **Full `make test`**: `MAKE_EXIT=0`; all targets in the `test` list pass (128 Python test scripts at the time; 129 after S198 added `test-guardarm`; `run_guardfold_tests.py` runs at the end, `all checks passed (2 skipped)`), no failures. The single `FAIL selftest ...` line is the soft-float comparator self-check (it proves the comparator rejects a wrong answer, followed by `self check: comparator rejects a wrong answer (ok)`).
- **Untouched work**: the 11 modified test files and untracked build directories in the work tree are pre-existing WIP; this batch neither staged nor modified them.
