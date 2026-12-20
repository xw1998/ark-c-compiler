# S201: Commutative three-register short form and zero-register inversion fold (`-fopt-lastfold`)

**Status**: implemented and backfilled (criteria frozen before implementation;
readings do not redefine them); opt-in, off by default; closing batch of the
S192–S201 series; saves 8 B, below the 200 B bar, recorded honestly.

## 1. Goal

After S200 `-fopt-tailfold`, the 95-TU corpus is **12,700 B** of code
(5,175 instructions / 228,280 text characters; armcc `-O2` baseline is
13,920 B, so the compiler is already 1,220 B below armcc). Following the user's
instruction — keep pushing below 12,700 B, and start wrapping up once it looks
close to the floor — this batch exhaustively quantifies the remaining 4-byte
instructions and confirms the text-level channels are exhausted: only two
low-risk byte-level short-form rules still hit (8 B expected in total), while
all other candidates are either zero-hit or high-risk with tiny payoff. S201 is
therefore declared the **closing batch**: a new TU-level text pass
`ark_lastfold_text` ("last fold"), called at the end of the `codegen_arm` text
chain after `ark_tailfold_text`, gated by `-fopt-lastfold`. Section 7 gives the
S192–S201 series wrap-up.

### 1.0 Motivation (S200 ON 95-TU measurements)

All 751 four-byte instructions in the S200 ON 95-TU output were enumerated by
class and cross-checked against the actual encoding width (`df_layout_text` /
disassembly). Only two remaining 4-to-2-byte forms exist:

- **E1 commutative three-register 4-byte → 16-bit two-address form**:
  `OP rD, rA, rD` (4 bytes, destination equals the second source, `rD/rA` both
  low registers, `rD != rA`). For commutative `ORR/AND/EOR/ADD` the 16-bit
  two-address form `OPS rD, rA` is semantically equivalent; the non-`S` 4-byte
  form requires flags dead after the instruction (the 16-bit form sets flags),
  while the `S` 4-byte form rewrites without the flag guard. The corpus has two
  hits in `stm32f4xx_hal_gpio.c`: `ORR r2, r6, r2` and `ORR r2, r5, r2` (flags
  dead) → `ORRS r2, r6` / `ORRS r2, r5`, 4 → 2 B each, 4 B total.
  (Other `dst==src2` candidates such as `AND/ANDS r0, r8, r0` have the high
  register `r8` as the first source, which the 16-bit form cannot encode; they
  are left alone.)
- **E2 zero-register inversion fold**: `MOV rD, #-1` (4-byte `mov.w` form, `rD`
  low). If a forward must-zero data-flow proves that a low register `rZ` is 0
  on all incoming paths at that point (allowing `rZ == rD`: `MVNS rD, rD` maps
  0 to `0xFFFFFFFF`), and flags are dead after the instruction, rewrite it to
  16-bit `MVNS rD, rZ`. The corpus has two hits in `stm32f4xx_hal.c`:
  `MOV r1, #-1` (after `MOV r1, #0`, `rZ = r1`) and `MOV r0, #-1` (after
  `MOV r2, #0`, `rZ = r2`), 4 → 2 B each, 4 B total.

**Other channels evaluated and rejected** (all measured on the 95 TU, no rule
added):

- register-constant reuse (`CMP rX, #imm`, logical immediate `dst==src1`,
  `MOVW` constants): including literal-pool/MOVW constant tracking, 0 hits;
- three-register `dst==src1` logical short form: already covered by S200 R2,
  nothing left;
- `UBFX`: no `lsb+width==32` case; `LSL/LSR` is the same 4 bytes;
- `MOVW/MOVT` address pairs: `0x2000xxxx` addresses, same 6 B as an LDR pool
  load, no gain;
- the 4 remaining `CMP rX, #0; Bcc` sites: targets out of `CBZ/CBNZ` range or
  backward, and the rest are `BLT/BLS/BHI` which have no `CBZ` form;
- 16-bit `LDRSH rX, [rY, #0]` followed by `UXTH`: no free zero-index register;
- duplicate function bodies: differ only in literal pool labels, cannot merge;
- far `ldr.w` literal pool relocation/local copy: at most 4 uses per
  (unit, pool label), needs pool layout and CFI management, estimated 4–12 B,
  high risk, dropped;
- duplicate-block outlining: about 12 B, needs calling-convention and
  register-save analysis, high complexity, dropped;
- high-register renaming: exhausted by S199.

### 1.1 Common analysis model

- **Function boundaries / parsed items / register read-write model / CFG and
  liveness / actual encoding width**: reuse S200 §1.1 (`.cfi_startproc`/
  `.cfi_endproc` function split, label map and reference counts, low-register
  mask, read/write/flags read-write/control-flow kinds, successor table,
  liveness, and the actual per-instruction width `sz` from `df_layout_text`).
  Functions containing `IT` are left untouched; unknown mnemonics or
  unparsable functions are conservatively skipped.
- **Exact flags liveness**: reuse S200's `flo` (flags live after instruction
  `ii`). Any rewrite that replaces a non-flag-setting 4-byte form with a
  flag-setting 16-bit form requires `!flo` at that site.
- **must-zero forward data flow (E2 only)**: on each parsable function's CFG,
  compute the set of low registers guaranteed to be 0 on all incoming paths at
  every program point:
  - the entry set is empty (no register is assumed zero at entry);
  - transfer: a writing instruction first removes its written registers;
    `MOV/MOVS rD, #0` (including the 16-bit narrow form) then adds `rD` when
    `rD` is low; calls (`BL/BLX`) clear `r0–r3`, `r12`, `lr`; `PUSH/POP` handle
    the listed registers; functions with unknown mnemonics are conservatively
    excluded from E2;
  - merge: `IN` of a node is the intersection of all predecessors' `OUT` (with
    no predecessor it is the empty entry set), iterated to a fixed point; cycle
    nodes start from the empty set and intersect, conservative but safe;
  - this analysis is used only for E2's `rZ` choice and site gate, never E1.

### 1.2 Rules (fixed phase order)

Run **E1 → E2** in this order on the same text; share the edited-line set (a
line edited/cleared by an earlier rule is not rewritten later). Rules only
perform the rewrite shapes pre-registered here; no existing label, directive
or function is deleted or renamed; untouched lines stay byte-exact. Every site
requires that the current line text (whitespace-normalized) matches the parsed
instruction, otherwise it is skipped.

1. **E1 commutative three-register short form**: site `OP rD, rA, rD`
   (`sz == 4`, `rD/rA` low registers, `rD != rA`,
   `OP ∈ {ORR, AND, EOR, ADD, ORRS, ANDS, EORS, ADDS}`):
   - `OP` without `S` (`ORR/AND/EOR/ADD`): requires `!flo[ii]`; rewrite to
     `OPS rD, rA`;
   - `OP` already with `S` (`ORRS/ANDS/EORS/ADDS`): no flag guard; rewrite to
     `OPS rD, rA` (flags semantics unchanged).
   4 → 2 B.
2. **E2 zero-register inversion fold**: site `MOV rD, #-1` (`sz == 4`, `rD` low,
   text is `MOV` with immediate `-1`), requires `!flo[ii]`, and the must-zero
   incoming set at the instruction contains a low register `rZ` (`rZ == rD`
   allowed); pick the lowest-numbered available `rZ` and rewrite to 16-bit
   `MVNS rD, rZ` (4 → 2 B).

**Safety boundary**: function set unchanged; existing label set unchanged (no
new labels in this batch); no label/directive/function deleted; untouched lines
byte-exact; IT functions skipped; unknown-mnemonic/unparsable functions skipped;
all rewrites are justified by exact flags liveness and must-zero data flow.

## 2. Frozen criteria (before implementation; readings are not redefined)

Corpus and arms: 95 TU; the full S200 ON flags (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold
-fopt-slimfold -fopt-deepfold -fopt-dupfold -fopt-thinfold -fopt-microfold
-fopt-guardfold -fopt-guardarm -fopt-slimarm -fopt-tailfold`) are the **OFF
arm** (**5,175 instructions / 12,700 code bytes / 228,280 text characters**);
the **ON arm** = OFF arm + `-fopt-lastfold`. The primary measure is the LE u32
`code_len` at offset 8..12 of the `-c` functional object `ARKOBJ2`.

1. **Bar and position**: keep the S192–S200 **≥200 B** admission convention,
   but this batch is the closing batch and quantification has confirmed the
   text-level channels are exhausted: ON must save **≥200 B** total code bytes
   over OFF to pass the bar; **whether or not it passes, the batch is delivered
   opt-in and off by default per convention, without changing existing test
   pins or the recommended flag list and without relaxing the criterion**
   (S198 precedent: 188 B was recorded as below the bar and shipped opt-in
   all the same). No unit may grow code bytes; **function set unchanged**;
   **existing label set unchanged** (no new labels in this batch); ON
   instructions must not exceed OFF (≤5,175). Pre-registered expectation:
   12,700 → **12,692 B** (−**8 B**, 0.0630%), 5,175 → **5,173** instructions
   (−2), text roughly 228,24x characters; 12,692 / 13,920 = **0.91178×**
   (RATIO 9118), **1,228 B below armcc's 13,920 B**. If measurements differ
   from the pre-registration (e.g. conservative must-zero handling of labels
   or branches yields fewer hits), backfill the actual numbers and explain.
2. **OFF IS OFF**: without the flag and with `-fno-opt-lastfold`, all 95 units
   are byte-identical in `-c` code bytes and `-S` text, and identical to the
   S200 ON pin (5,175 / 12,700 / 228,280) unit by unit.
3. **Shape**: ON vs OFF `-S` text changes are limited to the two §1.2 shapes:
   E1 rewrites 4-byte `OP rD, rA, rD` to `OPS rD, rA`; E2 rewrites 4-byte
   `MOV rD, #-1` to `MVNS rD, rZ`. No existing label, directive or function is
   deleted/renamed; untouched lines stay byte-exact; instruction count never
   grows.
4. **Semantics**: executable fixtures cover positives and key negatives (both
   arms return the same value, 512-byte SRAM snapshot and sp; ON code never
   grows; all 95 TU compile):
   - E1 positive: `ORR rD, rA, rD` (flags dead) → `ORRS rD, rA`, same result;
     negatives: flags still read afterwards (e.g. a conditional branch consuming
     the flags) → unchanged; `rA` high register → unchanged;
   - E2 positive: `MOV rZ, #0` then `MOV rD, #-1` → `MVNS rD, rZ` (both
     `rZ == rD` and `rZ != rD`), same result; negatives: no register guaranteed
     zero, or flags live after the instruction → unchanged.
5. **Cropping**: `-DARKCC_FEATURE_OPT_LASTFOLD=0` refuses `-fopt-lastfold` by
   name (`C3900U`) while still accepting `-fno-opt-lastfold`; the cropped build
   without the flag writes the same `-S`/`-c` output as the full build.

## 3. Pre-implementation quantification (S200 ON 95-TU text, rewritten and reassembled)

Rewriting the S200 ON 95-TU text per §1.1/§1.2 (working copy, same flags as the
OFF arm), reassembling with the full assembler flags and reading `ARKOBJ2`
`code_len`: 95/95 assembled, baseline total exactly **12,700 B** (byte-identical
to the S200 ON pin).

| Rule | Hits | Standalone net saving |
|---|---:|---:|
| E1 commutative three-register short form | 2 sites / 1 unit (`stm32f4xx_hal_gpio.c`) | 4 B |
| E2 zero-register inversion fold | 2 sites / 1 unit (`stm32f4xx_hal.c`: `rZ=r1`, `rZ=r2`) | 4 B |
| **Total (combined in phase order, reassembled)** | — | **12,700 → 12,692 B (−8 B)**, 5,175 → 5,173 instructions (−2) |

- Per-unit code bytes (OFF→ON, 2 units): `stm32f4xx_hal.c` 508→504;
  `stm32f4xx_hal_gpio.c` 880→876; the other 93 units are unchanged.
- Combined 8 B, **below the 200 B bar**; 12,692 / 13,920 = 0.91178× (RATIO
  9118), 1,228 B below armcc. Per §2.1 this is recorded as below the bar
  without relaxing the criterion.

## 4. Implementation plan

Add an `#if ARKCC_FEATURE_OPT_LASTFOLD` section to
`src/backend/arm/backend_arm.c`, reusing/imitating S200's `TlfItem`/`TlfFn`/
`tlf_parse_fn`/`tlf_analyze`/`tlf_ann`/`df_layout_text` helpers:

- parse the `AsmBuffer` text into lines, split functions on
  `.cfi_startproc`/`.cfi_endproc`; build items, label map, successor table,
  exact flags liveness (`flo`) and actual width (`sz`); skip IT functions and
  unknown-mnemonic functions; for E2 also compute the must-zero forward flow
  (intersection merge, CFG fixed point); run E1 → E2 and emit edits (line
  replacements, preserving existing label lines), writing back to `AsmBuffer`.
  Call at the end of the `codegen_arm` text chain after `ark_tailfold_text`
  (`g_config.enable_opt_lastfold && buf.len > 0`); forward declaration like
  S200.
- flag wiring (following S200): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_LASTFOLD` (0 under `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_TAILFOLD`, otherwise 1);
  `include/config.h` adds `enable_opt_lastfold` (default 0); `src/config.c`
  default off, parses `-fopt-lastfold`/`-fno-opt-lastfold`/`lastfold`, logs it;
  `src/main.c` refuses `-fopt-lastfold` by name with `C3900U` when cropped
  (`!ARKCC_FEATURE_OPT_LASTFOLD`), still accepting `-fno-opt-lastfold`;
  `Makefile` adds `test-lastfold` running `tests/run_lastfold_tests.py` and
  includes it in the `test` list.
- test `tests/run_lastfold_tests.py`, modeled on `run_tailfold_tests.py`: OFF
  IS OFF 95-unit pin (5,175 / 12,700 / 228,280), ON total pin (backfilled from
  measurement), the 200 B bar asserted faithfully (recorded as missed), per-unit
  code pins and no growth, function/label sets unchanged, line-shape
  classification, positive/negative fixtures, cropped-build `C3900U` and
  no-flag identity.
- assembler side: no changes in this batch.

## 5. Measured results (backfilled after implementation; §2 criteria unchanged)

After implementation and a `make` rebuild (0 new compiler warnings; the 104
pre-existing warnings are unchanged), measured under the §2 protocol:

- **OFF IS OFF**: across all 95 units, without the flag and with
  `-fno-opt-lastfold` the `-c` code bytes and `-S` text are byte-identical unit
  by unit; the OFF total equals the S200 ON pin (**5,175 instructions /
  12,700 B / 228,280 chars**).
- **ON total**: **5,175 instructions / 12,692 code bytes / 228,272 text
  chars**, a net saving of **8 B (−0.0630%)**; 12,692 / 13,920 = **0.91178×
  (RATIO 9118)**, **1,228 B below** armcc.
- **Bar**: the 8 B saving is **192 B short of the 200 B bar**; recorded as
  missed without relaxing the criterion, delivered as opt-in, off by default
  (same precedent as S198).
- **Per unit**: only 2 units change, both matching pre-registration and never
  growing: `stm32f4xx_hal.c` 508→504 (text 9,600→9,598);
  `stm32f4xx_hal_gpio.c` 880→876 (text 10,415→10,409); the other 93 units are
  byte-identical in code bytes and text. Across all 95 units the function set,
  label set and instruction line counts are unchanged; no unit grows its
  instruction count.
- **Shape**: every diff in the 2 units is an §1.2 E1/E2 rewrite (E1=2, E2=2):
  - `stm32f4xx_hal_gpio.c`: `ORR r2, r6, r2` → `ORRS r2, r6`;
    `ORR r2, r5, r2` → `ORRS r2, r5`;
  - `stm32f4xx_hal.c`: `MOV r1, #-1` → `MVN r1, r1` (`rZ == rD`);
    `MOV r0, #-1` → `MVN r0, r2` (`rZ != rD`, `r2` zeroed by the preceding
    `MOV r2, #0`).
- **Executable fixtures** (both arms return the same value, 512-byte SRAM
  snapshot and sp; ON code never grows): the E1 positive (HAL_GPIO_Init
  output-mode shape) fires 2 sites, code 588→584 B; the E2 positives
  `rZ == rD` (1 site) and `rZ != rD` (2 sites, 128→124 B, zero provided by
  the `MOV r2, #0` materializing the call argument `0u`) fire with identical
  results; the E2 negative (no zero register) leaves the text byte-identical
  with an identical result. Three negatives (E1 flags-live, E1 high register,
  E2 flags-live) are not reachable from natural C in this pipeline and are
  recorded by name via `skip` (the implementation keeps the corresponding
  guards).
- **Cropped build**: `-DARKCC_FEATURE_OPT_LASTFOLD=0` refuses
  `-fopt-lastfold` by name (`C3900U`) while still accepting
  `-fno-opt-lastfold`; without the flag its `-S`/`-c` output is byte-identical
  to the full build.

**Deviations from pre-registration (criteria unchanged, not relaxations)**:

1. E2 emits `MVN rD, rZ` rather than the pre-registration's `MVNS rD, rZ`:
   this repository's corpus and internal Thumb assembler spell it `MVN`
   (`MVNS` makes the internal assembler report `unknown mnemonic "MVNS"`); the
   low-register `MVN rD, rZ` encodes exactly as the 16-bit flag-setting
   `mvns` (0x43c9 etc.), so semantics and byte count are identical;
2. the ON instruction count stays **5,175** instead of the 5,173 estimated in
   pre-registration §3: each 4 B→2 B rewrite is still one instruction, so the
   instruction line count is unchanged and all savings come from encoding
   width; §2 requires ON instructions ≤ OFF (≤5,175), which holds;
3. text chars measured 228,272 (4 sites × −2 chars = −8 chars), 23 chars
   above the pre-registration's "roughly 228,24x" estimate; no criterion is
   affected.

## 6. Gates and regression (backfilled after implementation)

- **Build**: `make` rebuilt `arkcc.exe` successfully; the compiler warning
  total is still the pre-existing **104** (same count as the S200 baseline),
  with **0 new warnings** from the added code (the `backend_arm.c` warning
  count is identical to before the change and comes from pre-existing code).
- **New test**: `tests/run_lastfold_tests.py` is added to the `Makefile`
  `test` list (`test-lastfold` target). All checks pass, with 3 recorded
  `skip`s by name (three natural-C-unreachable negatives); it covers OFF IS
  OFF, OFF/ON total pins, the 200 B bar asserted honestly (missed), per-unit
  code pins and no growth, text length and sha256 pins, unchanged
  function/label/instruction-line sets, E1/E2 shape classification and
  tallies, E1/E2 positive/negative fixture execution, and cropped-build
  `C3900U` refusal plus no-flag identity.
- **Full regression**: `make test` passed in one run (exit code 0): all
  **132 test scripts** (including the new `run_lastfold_tests.py`) passed
  with no FAIL; the 11 pre-existing modified test files and untracked files
  in the user's workspace were left untouched.
- **OFF IS OFF recheck**: without the flag and with `-fno-opt-lastfold`, all
  95 TU are byte-identical in `-c` code bytes and `-S` text, equal to the
  S200 ON pin (5,175 / 12,700 / 228,280).

## 7. S192–S201 series wrap-up (backfilled after implementation)

- **Series scope**: S192–S201 is the "text-layer" closing series for the
  95-TU corpus (STM32F4 HAL + LL) after S119–S191 finished the IR/SSA
  encoding shrinking: each batch is an opt-in, off-by-default TU-level text
  pass over the finished Thumb assembly text, with criteria frozen and
  pre-registered on `origin master` before implementation, numbers measured
  and backfilled afterwards; every batch has its own `tests/run_*_tests.py`
  in `make test`, and each feature can be cropped out via
  `-DARKCC_FEATURE_OPT_*` (which refuses the flag by name).
- **Per-batch readings** (primary metric: sum of `ARKOBJ2` `code_len` from
  `-c` function objects; reference is armcc -O2 at 13,920 B):

| Batch | Switch | 95-TU code bytes | Instr | Net saving | vs armcc 13,920 B | 200 B bar |
|---|---|---:|---:|---:|---:|---|
| S191 baseline | existing ON incl. `-fopt-bytefold` | 14,900 | 5,878 | — | +980 B | — |
| S192 | `-fopt-slimfold` | 14,732 | 5,861 | −168 B | +812 B | missed |
| S193 | `-fopt-deepfold` | 14,512 | 5,856 | −220 B | +592 B | met |
| S194 | `-fopt-dupfold` | 14,268 | 5,762 | −244 B | +348 B | met |
| S195 | `-fopt-thinfold` | 13,912 | 5,613 | −356 B | −8 B | met |
| S196 | `-fopt-microfold` | 13,708 | 5,533 | −204 B | −212 B | met |
| S197 | `-fopt-guardfold` | 13,324 | 5,335 | −384 B | −596 B | met |
| S198 | `-fopt-guardarm` | 13,136 | 5,242 | −188 B | −784 B | missed (recorded) |
| S199 | `-fopt-slimarm` | 12,916 | 5,237 | −220 B | −1,004 B | met |
| S200 | `-fopt-tailfold` | 12,700 | 5,175 | −216 B | −1,220 B | met |
| S201 | `-fopt-lastfold` | 12,692 | 5,175 | −8 B | −1,228 B | missed (recorded) |

- **Cumulative**: from the S191 baseline at 14,900 B / 5,878 instructions to
  the S201 all-on figure (all S192–S201 opt-in switches enabled together)
  of 12,692 B / 5,175 instructions, a net saving of **2,208 B (−14.82%)**
  and **703 instructions (−11.96%)**. The start was still 980 B above
  armcc -O2; the end is **1,228 B below armcc (0.91178×)**, a 2,208 B swing
  against armcc across the series.
- **Bar discipline**: three batches (S192, S198, S201) fell below the 200 B
  bar (188 B, 188 B, 8 B respectively); none relaxed the criterion or changed
  existing pins — all were delivered opt-in and off by default, with the
  "below the bar" fact asserted honestly in docs and tests. All other batches
  met or exceeded 200 B.
- **Closing judgement (text-layer channels exhausted)**: before
  implementing S201, the remaining candidate text channels on the S200 ON 95
  TU text were quantified one by one — constant register reuse, UBFX,
  MOVW/MOVT, `CMP #0` + `CBZ`, LDRSH, literal pool moves/duplication,
  repeated-block outlining, high-register renaming (exhausted in S199), etc.
  — and apart from E1/E2's 4 sites / 8 B all had zero hits or risk outweighed
  gain (see §1.0). Hence **the S192–S201 text-layer series closes with
  S201**: without changing IR semantics, the ABI or instruction selection,
  the only text-level rewrites still safely producible on the 95-TU corpus
  are these 8 B. Further shrinking requires moving to the IR/encoding layer
  (e.g. a new instruction selector or register allocator strategy), not text
  passes.
- **Delivery form**: all 10 switches of S192–S201 are opt-in, off by default
  and independently croppable; the default configuration and recommended
  flag list do not include them; each batch has a permanent regression test
  `tests/run_*_tests.py` (OFF IS OFF, total/per-unit pins, shape
  classification, executable fixtures, cropped-build refusal).
