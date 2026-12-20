# S201: Commutative three-register short form and zero-register inversion fold (`-fopt-lastfold`)

**Status**: pre-registration (criteria frozen before implementation; readings do
not redefine them); opt-in, off by default; closing batch of the S192–S201
series.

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

(Backfilled after implementation.)

## 6. Gates and regression (backfilled after implementation)

(Backfilled after implementation.)

## 7. S192–S201 series wrap-up (backfilled after implementation)

(Backfilled after implementation.)
