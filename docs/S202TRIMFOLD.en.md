# S202: Result forwarding, logical-immediate chain merge and leaf-function frame elimination (`-fopt-trimfold`)

**Status**: criteria frozen before implementation (pre-registration); readings do
not redefine them; §5/§6/§7 are backfilled after implementation; opt-in, off by
default; S202 is the closing batch of the S192–S202 series. Section 7 gives the
wrap-up framework for the series.

## 1. Goal

After S201 `-fopt-lastfold`, the 95-TU corpus is **12,692 B** of code (5,175
instructions / 228,272 text characters; armcc `-O2` baseline is 13,920 B, so the
compiler is already 1,228 B below armcc). Following the user's instruction —
keep pushing with new channels, and do another series wrap-up — this batch
moves from per-instruction narrowing (exhausted by S201) to
**structure/data-flow channels**: instead of shrinking a 4-byte instruction to
2 bytes, it uses function-level / adjacent-instruction data-flow facts to
**delete instructions or merge several instructions**. It is implemented as a
new TU-level text pass `ark_trimfold_text` ("trim fold") gated by
`-fopt-trimfold` (off by default, individually trimmable). Four rules in fixed
order (T3 → T2 → T1 → T4) are expected to save **about 50 B** in total (below
the 200 B bar; recorded honestly and shipped opt-in following the S198/S201
precedent, without relaxing the criterion). Section 7 gives the S192–S202
series wrap-up.

### 1.0 Motivation (S201 ON 95-TU measurements)

The finished S201 ON 95-TU text was re-enumerated for "what can be **deleted**",
not merely narrowed:

- **New channel A: leaf-function frame elimination (T4)**. Per-instruction
  enumeration cannot see this: it does not change any single encoding but
  proves a whole `PUSH`/`POP` frame redundant. A leaf function (no `BL/BLX/BX`)
  with exactly one leading `PUSH {..., lr}` / trailing `POP {..., pc}` and a
  `saved` set of low registers `r4–r7`: registers never referenced in the body
  are simply dropped; referenced ones are renamed to one of the `r0–r3`
  registers not referenced anywhere in the body (no reference means no incoming
  argument / local value depends on them and the caller does not require
  caller-saved registers to survive). After renaming, the `PUSH` line is
  deleted (−2 B) and `POP {..., pc}` is rewritten to the 2-byte `BX lr` (same
  width, 0 B). The noreturn shape (no `POP`, last instruction is a backward
  branch inside the function, e.g. `Error_Handler` / `__NVIC_SystemReset`)
  drops only `PUSH` (−2 B). Measured on the 95 TU: **14 functions × 2 B =
  28 B**: `Error_Handler`, `__NVIC_SetPriorityGrouping`, `__NVIC_EnableIRQ`,
  `__NVIC_DisableIRQ`, `__NVIC_SystemReset`, `HAL_MPU_Disable`,
  `HAL_MPU_Enable`, `HAL_CORTEX_ClearEvent`, `DMA_CheckFifoParam`,
  `HAL_PWR_EnterSLEEPMode`, `HAL_PWR_EnterSTANDBYMode`,
  `HAL_RCCEx_GetPeriphCLKConfig`, `LL_mDelay`,
  `UTILS_GetPLLOutputFrequency` (3 of them rename used `saved` registers to a
  free `r0–r3`; the other 11 drop unused `saved` registers).
- **New channel B: logical-immediate chain merge (T1)**. A run of adjacent
  (only `.loc` lines allowed in between, no label) `ORR/AND/BIC/EOR rD, rD,
  #imm` (4 B, two-address read-modify-write) on the same destination register
  accumulates as a bitwise affine map `f(x)=(x&A)|O` (EOR: xor product) and, if
  the accumulated effect reduces to a single 4 B two-address logical-immediate
  instruction (reduction: `O==0` → `AND rD, rD, #A` when `thumb_imm12_a(A)`, or
  `BIC rD, rD, #~A` when `~A` is encodable; `O!=0 && (A|O)==~0` → `ORR rD, rD,
  #O` when `O` is encodable; EOR chain → `EOR rD, rD, #X` when `X` is
  encodable), the whole chain is replaced by one instruction (length k → 1,
  saving `4*(k-1)` B). Measured: **5 chains (all length 2) = 20 B**:
  `stm32f4xx_hal.c`: `ORR r1,r1,#512; ORR r1,r1,#1024` → `ORR r1,r1,#1536`;
  `stm32f4xx_hal_flash.c`: `BIC r1,r1,#768; ORR r1,r1,#768` → `ORR r1,r1,#768`;
  `stm32f4xx_hal_flash_ex.c`: `ORR r1,r1,#2048; BIC r1,r1,#2048` →
  `BIC r1,r1,#2048`; `ORR r1,r1,#4096; BIC r1,r1,#4096` → `BIC r1,r1,#4096`;
  `stm32f4xx_hal_rcc_ex.c`: `BIC r1,r1,#7936; BIC r1,r1,#8192` →
  `BIC r1,r1,#16128` (0x3F00).
- **New channel C: result forwarding (T3)**. `x` writes a pure destination
  `rD` (`rD ∈ W(x)`, `rD ∉ R(x)`) and is immediately followed by
  `MOV rS, rD` (2 B, no flags), `rD` is dead after the `MOV`, the `MOV` line
  is not a branch target, and retargeting `x`'s destination to `rS` keeps the
  encoding width (`s199_width` equal) → retarget `x` to `rS` and delete the
  `MOV` line (−2 B). Measured: **1 site = 2 B**:
  `LDR r0, [r9, #0]; MOV r10, r0` → `LDR r10, [r9, #0]` (both 4 B, saving the
  2 B `MOV`).
- **New channel D: copy forwarding (T2)**. `x = MOV rD, rS` (2 B, no flags),
  followed by `y` that reads `rD` and does not write `rD`, `rD` dead after
  `y`, `y` line not a branch target, and replacing `rD` by `rS` in `y`
  preserves the width → merge into one instruction (delete `MOV`, −2 B). For
  `y = CBZ/CBNZ rD, L`, require `rD` and `rS` low registers and the 2 B width
  preserved. Measured: **0 sites = 0 B** (the rule stays for structural
  symmetry; no corpus hit expected).

**Other channels evaluated and rejected** (all measured on S201 ON 95 TU, no
rule added):

- `CMP #-1` → `CMN #1`: both 4 B, no saving;
- `MOVW` small constants (mean > 255): 0 hits;
- `ADD rD, sp, #imm` has no supported short form in the assembler;
- `BL` tail-call rewrite: only 3 sites, no net byte gain;
- zero literal-pool words / padding: relocation placeholders or alignment, no
  gain;
- `UBFX` (21 sites) all have `lsb > 0`; no `lsb+width==32` case for `LSL/LSR`;
- the 83 remaining 4 B non-BL instructions using high registers (r8–r11): need
  real register reallocation, out of reach for a text pass (exhausted by S199);
- removing a single register from `PUSH {r4, lr}` in a non-leaf function:
  `PUSH {r4, lr}`→`PUSH {lr}` is still 2 B and `POP {r4, pc}`→`POP {pc}` is
  still 2 B, no gain;
- 4 B far `Bcc` to short branch: depends on assembler relaxation distance and
  only ~8 sites; high risk, small gain, dropped.

### 1.1 Common analysis model

- **Function boundaries / parsed items / register read-write model / CFG and
  liveness / actual encoding width**: reuse the S200/S201 §1.1 model
  (`.cfi_startproc`/`.cfi_endproc` split, label map, read/write/flags/control
  kinds, successor table, exact register and flags liveness `li/lo/fli/flo`,
  actual width `sz` from `df_layout_text`). Functions containing `IT` are left
  untouched; unknown mnemonics or unparsable functions are conservatively
  skipped.
- **Edited-line set `edited[]`**: a line edited/cleared by an earlier rule is
  neither read nor rewritten later; every site requires the current line text
  (whitespace-normalized) to match the parsed instruction, otherwise skipped.
- **Label-target check**: `fn->labs` maps every label to an instruction index;
  every rule that deletes an adjacent instruction (T3/T2/T1) requires the
  deleted/merged line not to be a label target and not to cross a label line
  (labels do not occupy items in `fn->it`, so `fn->labs` indices are checked; a
  label between two instructions has the index between them and a hit on the
  following instruction index counts as a target and aborts).
- **Width check**: after rewriting, `s199_width(mn, &ops2)` must equal the
  original `sz` of the rewritten instruction; mnemonics the width model does
  not know are conservatively skipped (`BX lr` is hard-coded 2 B and not looked
  up).
- **Safety margin**: T4 requires no other `PUSH/POP/BL/BLX/BX`, no `lr/pc`
  reference (except the `POP` line) in the body, `saved` only `r4–r7` (any
  `r0–r3` is treated as possibly holding an incoming argument and the whole
  function is skipped), and no `IT` in the function.

### 1.2 Rules (fixed phase order)

Run **T3 → T2 → T1 → T4** on the same text (T1 first would rewrite the
instruction set and disturb liveness; T4 is a whole-function text scan and runs
last so it is not disturbed by the earlier `fn->it`-based judgements). Only the
pre-registered rewrite shapes are performed; no existing label, directive or
function is deleted or renamed; untouched lines stay byte-exact.

1. **T3 result forwarding**: site `x` (`kind == 0`, `x.mn` in the allow list
   `AND/ORR/BIC/EOR/ANDS/ORRS/BICS/EORS/ADD/SUB/ADDS/SUBS/LSL/LSR/ASR/LSLS/
   LSRS/ASRS/MOV/MOVS/MOVW/MOVT/MVN/MVNS/NEG/NEGS/RSB/RSBS/MUL/MULS/UXTB/
   UXTH/SXTB/SXTH/REV/REV16/REVSH/LDR/LDRB/LDRH/LDRSB/LDRSH/CLZ/SDIV/UDIV`)
   immediately followed by `y = MOV rS, rD` (`y.sz == 2`, `!y.wf`,
   `y.ops.n == 2`, `rS/rD ∈ r0–r12`, `rS != rD`): require `x.ops.n >= 1`,
   `x.ops.v[0] == rD`, `rD ∈ W(x)`, `rD ∉ R(x)`, `y` line is not a label
   target, `rD` not live after `y` (live-out of `y` does not contain `rD`;
   no successor → abort), and replacing `x.ops.v[0]` by `rS` keeps
   `s199_width == x.sz`. Rewrite `x` with the new destination and clear the
   `y` line.
2. **T2 copy forwarding**: site `x = MOV rD, rS` (`x.sz == 2`, `!x.wf`,
   `x.ops.n == 2`, `rD/rS ∈ r0–r12`, `rD != rS`), with the following `y` line
   and the `x` line not label targets:
   - `y.kind == 3` (`CBZ/CBNZ`): require `y.ops.v[0] == rD`, `rD` and `rS` low
     registers, `y.sz == 2`, `rD` not live after `y` → replace `y`'s `v[0]` by
     `rS` and clear the `x` line;
   - `y.kind == 0`, not `PUSH/POP`: require `rD ∈ R(y)`, `rD ∉ W(y)`, `rD` not
     live after `y`, and replacing the whole-word `rD` with `rS` in all `y`
     operands keeps `s199_width == y.sz` → rewrite the `y` line and clear the
     `x` line.
3. **T1 logical-immediate chain merge**: starting at `ii`, collect up to 6
   adjacent instructions (stop on a label target, an already-edited line, or a
   line that is not `kind == 0`, `sz == 4`, `ops.n == 3`, `v0 == v1 == rD`
   low register same destination, mnemonic in `{ORR, AND, BIC, EOR}`; a label
   line stops the chain). If the chain is of one family, accumulate the
   bitwise effect from channel B above (ORR/AND/BIC affine `f(x)=(x&A)|O`,
   EOR xor product) and take the **longest reducible prefix (length ≥ 2)**;
   the reduced immediate must pass `thumb_imm12_a`. Rewrite line `ii` to
   `    MN rD, rD, #imm` and clear the remaining chain lines.
4. **T4 leaf-function frame elimination**: text-level scan of `c->cur` for every
   successfully parsed function (`fn->fs`/`fn->fe`):
   - collect instruction lines in the function (non-empty, non-label, not a `.`
     directive, not `@` comment); if any instruction line was edited by an
     earlier rule (`edited[ln]`), skip the whole function;
   - require exactly one `PUSH`, as the first instruction (`.loc`/label lines
     may precede it); zero or one `POP`; if present, `POP` is the last
     instruction, its register list contains `pc`, and the other registers
     equal the `PUSH` `saved` set exactly;
   - require no `BL/BLX/BX` (except the `POP` line), no `lr/pc` reference in
     the body (except the `PUSH`/`POP` lines), a non-empty `saved` set of only
     `r4–r7` (any `r0–r3` or higher register → skip); with no `POP`, require
     the last instruction to be a `B` to a label inside the function (noreturn,
     e.g. `Error_Handler`/`__NVIC_SystemReset`) and the label to be inside the
     function;
   - collect the body's register set `used` with `s199_regs_of` (between `PUSH`
     and `POP`, or from `PUSH` to function end); process `saved` in order:
     registers not in `used` are dropped; referenced ones are mapped in order to
     the smallest `r0–r3` not in `used` (if `free` is insufficient, skip the
     whole function, no partial application);
   - apply whole-word register substitution (low → low, width unchanged) to
     every body instruction line with `s199_subst_buf`; clear the `PUSH` line;
     rewrite the `POP` line to `    BX lr` (same 2 B); mark all rewritten lines
     `edited`.

**Safety boundary**: function set unchanged; existing label set unchanged (no
new labels in this batch); no label/directive/function deleted; untouched lines
byte-exact; IT functions skipped; unknown-mnemonic/unparsable functions skipped;
every instruction-deleting rewrite is justified by exact liveness (`rD` dead)
and the label-target check; T4 is justified by "low-register-only `saved`, no
BL/BX/lr/pc in body, zero references to the free target registers in body".

## 2. Frozen criteria (before implementation; readings do not redefine them)

Corpus and arms: 95 TU, S201 ON full flags (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist
-fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold
-fopt-deepfold -fopt-dupfold -fopt-thinfold -fopt-microfold -fopt-guardfold
-fopt-guardarm -fopt-slimarm -fopt-tailfold -fopt-lastfold`) as the **OFF arm**
(**5,175 instructions / 12,692 code bytes / 228,272 text characters**); **ON
arm** = OFF arm + `-fopt-trimfold`. Primary metric: LE u32 `code_len` at offset
8..12 of the `-c` functional object `ARKOBJ2`.

1. **Bar and positioning**: follow the S192–S201 **≥200 B** bar: ON must save
   **≥200 B** on the 95-TU total to pass; **whether or not it passes, the batch
   ships opt-in, off by default, without changing existing test pins or
   recommended flag lists, and without relaxing the criterion** (S198 188 B,
   S201 8 B precedent). No unit may grow; **function set unchanged**;
   **existing label set unchanged** (no new labels this batch); ON instruction
   count not above OFF (≤5,175). Pre-registered expectation: 12,692 → **12,642
   B** (net saving **50 B**, 0.394%), instructions 5,175 → **5,155** (−20),
   text characters 228,272 → about 227,8xx; 12,642 / 13,920 = **0.90819×**
   (RATIO 9082), **1,278 B below armcc 13,920 B**. Differences from the
   pre-registration (e.g. fewer hits due to liveness/label guards or a
   non-encodable T1 reduction) are backfilled and explained.
2. **OFF IS OFF**: the 95-unit `-c` code bytes and `-S` text without the flag
   equal those with `-fno-opt-trimfold` byte-for-byte per unit, and equal the
   S201 ON arm pin (5,175 / 12,692 / 228,272).
3. **Shape**: ON-vs-OFF `-S` text changes are limited to the four §1.2 rewrites:
   T3 retargets the destination and deletes the adjacent `MOV rS, rD`; T2
   deletes the adjacent `MOV rD, rS` and replaces `rD` with `rS` in `y`; T1
   merges adjacent same-destination logical-immediate chains into one
   `MN rD, rD, #imm`; T4 deletes the leaf `PUSH` line, rewrites `POP {..., pc}`
   to `BX lr`, and substitutes low registers low-to-low in the body. No
   existing label/directive/function deleted or renamed; untouched lines
   byte-exact; instruction count not increased.
4. **Semantics**: executable fixtures cover positives and key negatives (both
   arms agree on return values, a 512-byte SRAM snapshot, and sp; ON code does
   not grow; all 95 TU compile):
   - T3 positive: pure-destination compute followed by a copy to another
     register with death → merged result equal; negative: result still read
     after `MOV` / target of a branch → not merged;
   - T2 positive: `MOV rD, rS` followed by a `rD`-source instruction with
     death → merged result equal; negative: `rD` still live → not merged;
   - T1 positive: same-destination `ORR/BIC/AND` immediate chain merges with
     equal result; negative: non-encodable accumulated immediate or a label
     between instructions → not merged;
   - T4 positive: leaf function with unused/renamable saved registers → after
     dropping `PUSH`, results and the callee-saved contract hold (including a
     caller `r4–r7` restoration check); negative: non-leaf (`BL`), `PUSH` with
     `r0–r3`, or insufficient free low registers → not changed.
5. **Trimming**: with `-DARKCC_FEATURE_OPT_TRIMFOLD=0`, `-fopt-trimfold` is
   rejected by name (`C3900U`) while `-fno-opt-trimfold` is still accepted;
   the trimmed build without the flag matches the full build `-S`/`-c`
   byte-for-byte.

## 3. Pre-implementation quantification (S201 ON 95-TU text + static scan)

The S201 ON 95-TU text was scanned statically per §1.1/§1.2 (flags unchanged
from §2); the baseline total equals **12,692 B** exactly (byte-for-byte with
the S201 ON pin).

| Rule | Hits | Expected net saving |
|---|---:|---:|
| T3 result forwarding | 1 site / 1 unit (`stm32f4xx_hal_dma.c` `HAL_DMA_PollForTransfer`) | 2 B |
| T2 copy forwarding | 0 sites | 0 B |
| T1 logical-immediate chain merge | 5 chains / 4 units (`stm32f4xx_hal.c` 1, `stm32f4xx_hal_flash.c` 1, `stm32f4xx_hal_flash_ex.c` 2, `stm32f4xx_hal_rcc_ex.c` 1) | 20 B |
| T4 leaf-function frame elimination | 14 functions / 9 units (list in §1.0) | 28 B |
| **Total (fixed phase order)** | — | **12,692 → 12,642 B (−50 B)**, 5,175 → 5,155 instr (−20) |

- Expected per-unit code byte changes (by hit site, OFF→ON): `main.c` −2;
  `stm32f4xx_hal.c` −4; `stm32f4xx_hal_cortex.c` −10 (5 functions);
  `stm32f4xx_hal_dma.c` −4 (2 functions + 1 T3); `stm32f4xx_hal_flash.c` −4;
  `stm32f4xx_hal_flash_ex.c` −8; `stm32f4xx_hal_pwr.c` −4;
  `stm32f4xx_hal_rcc_ex.c` −6; `stm32f4xx_ll_utils.c` −4; the other 86 units
  unchanged. (Static scan counts; §5 reports the measured values.)
- Total 50 B, **expected below the 200 B bar**; 12,642 / 13,920 = 0.90819×
  (RATIO 9082), 1,278 B below armcc. Per §2.1 the miss is recorded honestly
  without relaxing the criterion.

## 4. Implementation plan

Add a `#if ARKCC_FEATURE_OPT_TRIMFOLD` block in
`src/backend/arm/backend_arm.c` (after the `#if ARKCC_FEATURE_OPT_LASTFOLD`
block and before `#endif /* ARKCC_FEATURE_OPT_SLIMARM */`, reusing S200's
`TlfItem`/`TlfFn`/`TlfCtx`/`tlf_parse_fn`/`tlf_analyze`/`df_layout_text`/
`s199_width`/`s199_subst_buf`/`s199_regs_of`/`thumb_imm12_a`), implementing a
standalone text pass `ark_trimfold_text(AsmBuffer *b)`:

- same driver skeleton as S201 (line array, actual widths `rec` from
  `df_layout_text`, `.cfi_startproc`/`.cfi_endproc` functions, `ln_fn`/`ln_ii`
  maps);
- `tf_apply` calls T3 → T2 → T1 → T4 in fixed order (shared `edited[]` and
  `cur[]`); T4 scans `cur[]` text-level per function, with an additional
  line-range table;
- called once at the end of the `codegen_arm` text chain after
  `ark_lastfold_text` (`g_config.enable_opt_trimfold && buf.len > 0`); forward
  declaration as in S200.
- Config wiring (following S201): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_TRIMFOLD` (0 when `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_DEEPFOLD` or
  `!ARKCC_FEATURE_OPT_SLIMARM` or `!ARKCC_FEATURE_OPT_TAILFOLD` or
  `!ARKCC_FEATURE_OPT_LASTFOLD`, else 1); `include/config.h` adds
  `enable_opt_trimfold` (default 0); `src/config.c` parses
  `-fopt-trimfold`/`-fno-opt-trimfold`/`trimfold` and logs it; `src/main.c`
  rejects `-fopt-trimfold` by name with `C3900U` when trimmed
  (`!ARKCC_FEATURE_OPT_TRIMFOLD`) while still accepting `-fno-opt-trimfold`;
  `Makefile` adds a `test-trimfold` target for `tests/run_trimfold_tests.py`
  and includes it in the `test` list.
- Tests `tests/run_trimfold_tests.py`: modeled on `run_lastfold_tests.py` — OFF
  IS OFF 95-unit pin (5,175 / 12,692 / 228,272), ON total pin (backfilled from
  measurement), honest assertion of the 200 B bar (miss recorded), per-unit code
  pins and no growth, function/label sets unchanged, line-level shape
  classification, T1–T4 positive/negative executable fixtures, trimmed build
  `C3900U` and no-flag equality.
- Assembler: no changes this batch.

## 5. Measured results (backfilled after implementation; §2 criteria unchanged)

Backfilled after implementation (OFF/ON totals, per-unit, shape, fixtures,
differences from pre-registration).

## 6. Gate and regression (backfilled after implementation)

Backfilled after implementation (build warning count, new tests, full
`make test`, OFF IS OFF re-check).

## 7. S192–S202 series wrap-up (backfilled after implementation)

Backfilled after implementation; framework: series positioning, per-batch table
(S191–S202), cumulative, bar discipline, closing judgement (text layer
exhausted + S202 structure/data-flow increment), delivery shape.
