# S202: Result forwarding, logical-immediate chain merge and leaf-function frame elimination (`-fopt-trimfold`)

**Status**: implemented and backfilled with measurements — the 95 TU drop from
12,692 B to **12,644 B (net −48 B, −0.3782%)**, below the frozen 200 B bar
(152 B short), recorded honestly per §2.1 without relaxing the criterion;
opt-in, off by default; S202 is the closing batch of the S192–S202 series and
§7 is the series wrap-up.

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

### 5.1 Totals (95 TU)

| Arm | Instr | Code bytes | Text chars |
|---|---:|---:|---:|
| OFF (`-fopt-tailfold -fopt-lastfold`) | 5,175 | 12,692 | 228,272 |
| ON (OFF + `-fopt-trimfold`) | 5,156 | 12,644 | 227,814 |
| Change | −19 | **−48 B (−0.3782%)** | −458 |

- 12,644 / 13,920 = **0.90833×** (RATIO 9083), 1,276 B below armcc.
- **48 B < 200 B bar (152 B short)**; recorded honestly per §2.1 without
  relaxing the criterion; opt-in, off by default.
- No unit grows code bytes.

### 5.2 Per-unit code bytes (OFF → ON)

| Unit | OFF | ON | Change |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 820 | 804 | −16 |
| `stm32f4xx_hal_dma.c` | 1,900 | 1,896 | −4 |
| `stm32f4xx_hal_flash.c` | 828 | 824 | −4 |
| `stm32f4xx_hal_flash_ex.c` | 1,000 | 992 | −8 |
| `stm32f4xx_hal_pwr.c` | 392 | 388 | −4 |
| `stm32f4xx_hal_rcc_ex.c` | 928 | 920 | −8 |
| `stm32f4xx_ll_utils.c` | 728 | 724 | −4 |
| Other 88 units | — | — | 0 |

`main.c` text shrinks 2,259 → 2,242 chars (T4 removes `PUSH`), but code bytes
are unchanged (absorbed by 4-byte alignment), so it is not in the table. Eight
units change text (including `main.c`); their char counts and sha256 are
pinned and checked; the other 87 units are byte-identical in text and code.

### 5.3 Hit shapes and sites

Line-aligned shape classification (rules never add/remove lines) gives
**T4 = 14, T1 = 4, T3 = 1, T2 = 0** across the corpus, with per-unit pins:
`main.c` {t4:1}; `stm32f4xx_hal_cortex.c` {t4:7}; `stm32f4xx_hal_dma.c`
{t3:1, t4:1}; `stm32f4xx_hal_flash.c` {t1:1}; `stm32f4xx_hal_flash_ex.c`
{t1:2}; `stm32f4xx_hal_pwr.c` {t4:2}; `stm32f4xx_hal_rcc_ex.c`
{t1:1, t4:1}; `stm32f4xx_ll_utils.c` {t4:2}.

- **T4 (14 functions)**: matches the frozen §1.0 list — `main.c`
  `Error_Handler`; 7 in cortex (`__NVIC_SetPriorityGrouping`/
  `__NVIC_EnableIRQ`/`__NVIC_DisableIRQ`/`__NVIC_SystemReset`/
  `HAL_MPU_Disable`/`HAL_MPU_Enable`/`HAL_CORTEX_ClearEvent`); dma
  `DMA_CheckFifoParam`; pwr `HAL_PWR_EnterSLEEPMode`/
  `HAL_PWR_EnterSTANDBYMode`; rcc_ex `HAL_RCCEx_GetPeriphCLKConfig`;
  ll_utils `LL_mDelay`/`UTILS_GetPLLOutputFrequency`. `PUSH` removed, `POP`
  becomes `BX lr`.
- **T1 (4 chains)**: `stm32f4xx_hal_flash.c` `BIC #768; ORR #768` →
  `ORR #768`; `stm32f4xx_hal_flash_ex.c` `ORR #2048; BIC #2048` →
  `BIC #2048` and `ORR #4096; BIC #4096` → `BIC #4096`;
  `stm32f4xx_hal_rcc_ex.c` `BIC #7936; BIC #8192` → `BIC #16128`. Each
  chain removes one 4-byte instruction (−16 B total).
- **T3 (1 site)**: `stm32f4xx_hal_dma.c` `HAL_DMA_PollForTransfer`
  `LDR r0, [r9, #0]; MOV r10, r0` → `LDR r10, [r9, #0]` (−2 B).
- **T2 (0 sites)**: matches §3.
- Branch relaxation after deletions: −2 B extra each in cortex and rcc_ex.

Correctness fix during development: an initial 12,632 B reading had T2 rewrite
4 functions in `stm32f4xx_hal_flash_ex.c` (`MOV r5, r0; CBNZ r5` followed by a
shared tail reading `r5`); adding the cross-function shared-tail guard
(`tf_fn_has_ext_branch` / `tf_lab_cross_referred`) dropped T2 to 0 and put the
total at 12,644 B. The same guard skips 1 T1 chain in `stm32f4xx_hal.c`
`HAL_Init` (its `.Ltailfold_3` tail is referenced by another function's `B`).

### 5.4 Fixtures (`tests/run_trimfold_tests.py`)

| Fixture | Pipeline | Shape | Result |
|---|---|---|---|
| T1 positive | full | {t1:1} | code 96 → 92 B, value 771, same result |
| T1 negative (merged mask 0xFF0000FF not encodable) | full | — | text byte-identical, value 4,278,190,335 |
| T4 positive | full | {t4:1} | code 104 → 100 B, value 3 |
| T4 non-leaf (`BL`) negative | full | — | text unchanged, value 18 |
| T4 `PUSH` with r0–r3 negative | full | — | text unchanged, value 21 |
| T4 no free low register negative | full | — | text unchanged, value 128 |
| T3 positive | minimal | {t3:1} | text rewritten (code 142 → 142 B), value 15 |
| T2 positive | minimal | {t2:1} | code 128 → 126 B, value 13 |
| T3/T2 destination live negative | minimal | — | text unchanged, value 13 |

All fixtures match across arms (512 B snapshot and `sp` identical). Three
skips follow the S201 precedent: T2 flags-live/partial-word and T3
branch-target negatives are not reachable from natural C; the T2/T3 exact
cross-function shared-tail fixture is verified by the corpus pin (T2 = 0, T3
site is not a target).

### 5.5 Differences from pre-registration

§3 expected 12,642 B / −50 B / 5,155 instr / RATIO 9082; measured **12,644 B
/ −48 B / 5,156 instr / RATIO 9083**, +2 B, from:

1. 1 T1 chain in `stm32f4xx_hal.c` (−4 B) skipped by the shared-tail guard
   (+4 B);
2. `main.c` T4 removes `PUSH` in text but alignment absorbs the code bytes
   (expected −2 B, measured 0, +2 B);
3. branch relaxation gives −2 B extra each in cortex and rcc_ex (−4 B).

Net +4 + 2 − 4 = +2 B. Also, the §3 per-unit note lists cortex as −10
(5 functions), inconsistent with the frozen §1.0 list of 7 functions; the
frozen total (T4 28 B + T1 20 B + T3 2 B = 50 B) counts 14 functions and is
correct, and the measured cortex is −16 B (7 frames −14 B + branch relaxation
−2 B). All other units match §3.

## 6. Gate and regression (backfilled after implementation)

- **Build**: full `make` has 0 errors; compiler warnings are **104**, the
  same as S201 (0 new).
- **New test**: `tests/run_trimfold_tests.py` is wired into the `Makefile`
  `test` list (`test-trimfold` at the end of the list), passing both
  standalone and in the full run: 95-unit OFF IS OFF (`-fno-opt-trimfold`
  byte-identical in text and `-c`); OFF arm equals the S201 ON pin (5,175 /
  12,692 / 228,272); ON pin 5,156 / 12,644 / 227,814; honest −48 B and
  152 B short of the 200 B bar; 0.9083× armcc; per-unit code pins for 7
  units and text sha256 for 8 units; the other 87 units byte-identical;
  function sets, label sets and raw label lines unchanged; instruction count
  does not grow; shape pins (T1=4, T2=0, T3=1, T4=14); fixture shapes and
  run results match; cropped build rejects `-fopt-trimfold` with `C3900U`,
  accepts `-fno-opt-trimfold`, and matches the full build byte for byte when
  off. Three skips and reasons are in §5.4.
- **Full `make test`**: completed in one run, `FULLTEST_RC=0`, all 135 test
  targets (including the new `test-trimfold` and S201 `test-lastfold`)
  passed, no failures.

## 7. S192–S202 series wrap-up (backfilled after implementation)

### 7.1 Series positioning

S192–S202 is the second leg of the 95-TU code-byte compression series
(S190–S191 brought the baseline down to 14,900 B). This leg goes from
14,900 B to 12,644 B; S201 converged at the end of the per-instruction short
form channel, and S202, as the closing batch, first moved to the
structure/data-flow layer and settles the series.

### 7.2 Per-batch readings (ON arm, 95 TU; armcc `-O2` baseline 13,920 B)

| Batch | Flag | Instr | Code bytes | vs previous |
|---|---|---:|---:|---:|
| S191 | `-fopt-bytefold` | 5,878 | 14,900 | — (series start) |
| S192 | `-fopt-slimfold` | 5,861 | 14,732 | −168 B |
| S193 | `-fopt-deepfold` | 5,856 | 14,512 | −220 B |
| S194 | `-fopt-dupfold` | 5,762 | 14,268 | −244 B |
| S195 | `-fopt-thinfold` | 5,613 | 13,912 | −356 B |
| S196 | `-fopt-microfold` | 5,533 | 13,708 | −204 B |
| S197 | `-fopt-guardfold` | 5,335 | 13,324 | −384 B |
| S198 | `-fopt-guardarm` | 5,242 | 13,136 | −188 B (below 200 B bar, opt-in) |
| S199 | `-fopt-slimarm` | 5,237 | 12,916 | −220 B |
| S200 | `-fopt-tailfold` | 5,175 | 12,700 | −216 B |
| S201 | `-fopt-lastfold` | 5,175 | 12,692 | −8 B (below bar, opt-in) |
| S202 | `-fopt-trimfold` | 5,156 | 12,644 | −48 B (below bar, opt-in) |

### 7.3 Cumulative

S191 (14,900 B / 5,878 instr / 241,325 text chars) → S202 (12,644 B /
5,156 instr / 227,814 text chars): net **−2,256 B (−15.14%)**, **−722
instructions (−12.28%)**, text chars −13,511. Relative to armcc 13,920 B it
is **1,276 B lower (0.90833×)**.

### 7.4 Bar discipline

The frozen 200 B bar was never relaxed; S198 (188 B), S201 (8 B) and S202
(48 B) missed it and are recorded honestly with actual readings, delivered
opt-in and off by default, without padding or changing the metric.

### 7.5 Channel status and closing judgement

- The per-instruction text-layer channel of S192–S201 is exhausted (S201
  found only 8 B).
- S202 first moved to the structure/data-flow layer (result forwarding,
  logical-immediate chain merge, leaf-function frame elimination) and found
  only 48 B of legal sites on the 95 TU: T2 has no sites in the full
  pipeline, T3 has 1, T4 has 14 leaf frames, T1 has 4 chains (the 5th is
  skipped by the shared-tail guard). Structural redundancy beyond
  per-instruction short forms is very thin on this corpus.
- Conclusion: the series is in a deliverable state; all 11 batches S192–S202
  are off by default, independently trimmable, reproducible, and add no new
  compiler warnings. Further progress does not lie in this corpus's
  structure layer; new 200-B channels need another corpus or metric.

### 7.6 Delivery shape

Each batch has five fixed parts: pre-registered criteria (Chinese and English
docs, frozen and committed/pushed separately) → implementation (opt-in, off by
default, trimmable, trimmed build rejects by name with `C3900U`) → tests
(standalone script in `make test`, with OFF IS OFF / full pins / negatives /
trimmed build) → gate (0 new build warnings, full `make test`) → measured
backfill (criteria unchanged).
