# S226: Local peephole cleanup, sixth batch (`tidy` R25: three-instruction round trip)

English | [中文](S226TIDY.md)

**Status**: This is a **size optimization batch** (2026-12-30, HEAD `666eabe`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows S224 (ON 4,858 instructions / 12,004 code
bytes / 199,390 text bytes) and S225 (gate environment fix, no compiler
output change) and the user request: "start the next batch, keep narrowing
the gap to GCC; freeze the criteria doc, push to gitee, then implement".
The frozen criteria in §3 are written before any source change and
committed/pushed on their own first; §5 / §6 / §7 are filled in after
implementation and local verification. No full `make test` (needs separate
approval), and no files are deleted.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md` /
   `docs/S222TIDY.md` / `docs/S224TIDY.md`, with the same `-I` set and the
   macros `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: current worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin (after S224 / S225): ON arm **4,858 insns /
   12,004 code bytes / 199,390 text bytes**; OFF arm (`-O2` + 82 explicit
   flags + `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**.
3. **Byte convention**: LE u32 `code_len` at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal pool words, excludes data
   sections); text is the byte size of `-S` output.
4. **Reference baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc
   12,004 B is 216 B below GCC (0.9823x).
5. **Encoding premise**: every "saved bytes" and "alignment absorption"
   figure uses the real 16/32-bit instruction widths in the current `-c`
   object read by disassembly (capstone linear disassembly), not the widths
   from reassembling `-S` text (reassembled `-S` text uses conservative
   broad encodings for literal `LDR` and branches, unlike direct `-c`
   output). Verified: in every TU the total instruction-byte length E
   satisfies `E % 4 == 0` and `code_len == E + literal-pool bytes`; hence
   after removing d bytes (d even), the `align 4` padding before the new
   literal pool is `(4 - (E - d) % 4) % 4`: for `d % 4 == 0` the net saving
   is d, for `d % 4 == 2` it is d - 2 (2 B absorbed by alignment). A few
   TUs have mid-function `.align 4` intermediate pools, so net savings
   there follow measurement.
6. **Scope**: all conclusions hold only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "start the next batch, keep narrowing the gap to GCC; freeze the criteria
> doc, push to gitee, then implement"

**Hard goal**: 95 TU `-O2` code bytes strictly below S224's 12,004 B, and
<= **11,912 B** (at least another 92 B saved); expected per §2:
**11,908 B** (312 B below GCC 13.2.1). Instruction count expected
4,858 -> **4,810** (-48); text bytes filled in from measurement. If an
individual candidate is skipped by conservative checks, the deviation is
recorded per §3.6, but total code must stay strictly below 12,004 B.

---

## 2. Read-only survey (facts confirmed before writing criteria, from the
current `-O2` text and `-c` object disassembly)

### 2.1 Current state and candidate sources

- Current ON arm, 95 TUs: 4,858 insns / 12,004 code bytes / 199,390 text
  bytes.
- After S224, one high-frequency remaining shape is a "three-instruction
  round trip": `MOV rT, rX` immediately followed by a 2-operand 16-bit
  operation `OP rT, rS` writing `rT`, immediately followed by
  `MOV rX, rT`. The temporary `rT` is only a carrier; the net effect is
  exactly `OP rX, rS`, but two 16-bit `MOV`s (2 B + 2 B) are paid.
- A read-only scan of the current 95 TU ON `-S` text (function contains no
  `IT`, three adjacent instructions, all low registers, `rT != rX`, `OP` a
  2-operand 16-bit form) found **24 occurrences** in 6 TUs; per-TU counts
  (each occurrence 6 B -> 2 B, raw -4 B):

  | TU | Hits | Shapes (`OP` distribution) |
  | --- | ---: | --- |
  | `stm32f4xx_hal_cortex.c` | 11 | `AND`x4, `ORR`x6, `LSL`x1 |
  | `stm32f4xx_hal_dma.c` | 7 | `ORR`x7 |
  | `stm32f4xx_hal_exti.c` | 2 | `AND`x1, `LSR`x1 |
  | `stm32f4xx_hal_gpio.c` | 1 | `LSL`x1 |
  | `stm32f4xx_hal_pwr.c` | 1 | `AND`x1 |
  | `stm32f4xx_ll_utils.c` | 2 | `AND`x2 |

- None of the three instruction lines in these 24 occurrences carries a
  referenced label (read-only check: no label before the line, label
  reference count 0), and all are in functions without `IT`, so the
  existing `tdy_live_after2` / `tdy_lab_unref` / `tf_line_ok` can be
  reused.
- The same shape occurs 11 more times in functions containing `IT` (`exti`,
  `gpio`, `pwr_ex`, `rcc`, etc.); the existing tidy driver only runs
  R2/R6b on IT-containing functions and builds no liveness data there, so
  this batch excludes them (listed as a future candidate in §7).

### 2.2 Selected rule (merged into the existing `ark_tidy_text` `TlfCtx`
rule set; no new flags)

**R25 three-instruction round-trip fold**: three adjacent plain
instructions

```text
MOV rT, rX
OP  rT, rS
MOV rX, rT
```

become

```text
OP  rX, rS
```

where `OP` is limited to the 2-operand 16-bit low-register forms
`AND` / `ORR` / `EOR` / `LSL` / `LSR` / `ASR` / `ADD` / `SUB`.

- **Shape conditions**: all three instructions have `kind == 0` (plain),
  adjacent (`i`, `i+1`, `i+2`); `a->mn == "MOV"`, `c->mn == "MOV"`,
  `a->ops.n == 2`, `b->ops.n == 2`, `c->ops.n == 2`;
  `rT = a->ops.v[0]`, `rX = a->ops.v[1]` are low registers (`tdy_lowreg`,
  r0..r7) and `rT != rX`; `c->ops.v[0] == rX` and `c->ops.v[1] == rT`;
  `b->ops.v[0] == rT`, `b->ops.v[1]` is a low register (`rS`);
  `b->mn` is one of the 8 mnemonics above.
- **Conservative checks**: none of the three lines was deleted (`del`) or
  edited by an earlier rule in this pass (`tf_line_ok`); labels on all
  three lines are unreferenced (`tdy_lab_unref` per line, because line `a`
  changes semantics and lines `b`/`c` are deleted); `rT` is dead after the
  third instruction (`tdy_live_after2(c, fn, i + 2, rT) == 0`).
- **Semantics**: the original sequence `MOV rT, rX`; `OP rT, rS`;
  `MOV rX, rT` leaves `rX = old_rX OP rS` (and `rT` gets the same value
  but must be dead). Final flags come from the third `MOV`, which sets N/Z
  from the result and leaves C/V from the second `OP`. The rewritten
  2-operand `OP rX, rS` produces the same result and N/Z from the same
  result; `LSL/LSR/ASR/ADD/SUB` give the same C/V as the second `OP`, while
  `AND/ORR/EOR` leave C/V unchanged, so both register and flag semantics
  are strictly identical; no extra flags-dead requirement is needed.
- **Rewrite placement**: result is written at `a->line`, `b->line` and
  `c->line` are emptied and marked `edited`, `del[i+1] = del[i+2] = 1`
  (same as existing rules such as R17).
- **Saving**: **-4 B** per occurrence (two 16-bit `MOV`s deleted, the
  2-operand `OP` stays 2 B), -2 instructions.

**Expected total**: code **-96 B** (12,004 -> **11,908**); instructions
**-48** (4,858 -> **4,810**); 6 TUs change, per-TU expectation (text bytes
filled in from measurement):

| TU | Hits | S224 insns / code / text | S226 expected insns / code | d insns / d code |
| --- | ---: | --- | --- | ---: |
| `stm32f4xx_hal_cortex.c` | 11 | 313 / 792 / 12,762 | 291 / 748 | -22 / -44 B |
| `stm32f4xx_hal_dma.c` | 7 | 836 / 1,864 / 27,792 | 822 / 1,836 | -14 / -28 B |
| `stm32f4xx_hal_exti.c` | 2 | 236 / 552 / 8,453 | 232 / 544 | -4 / -8 B |
| `stm32f4xx_hal_gpio.c` | 1 | 347 / 856 / 10,178 | 345 / 852 | -2 / -4 B |
| `stm32f4xx_hal_pwr.c` | 1 | 150 / 388 / 7,187 | 148 / 384 | -2 / -4 B |
| `stm32f4xx_ll_utils.c` | 2 | 270 / 684 / 11,064 | 266 / 676 | -4 / -8 B |
| Total | **24** | 4,858 / 12,004 / 199,390 | **4,810 / 11,908** | **-48 / -96 B** |

### 2.3 Evaluated but not selected (future candidates or rejected)

- **Forward single-copy fold** `MOV rT, rX` + following instruction using
  `rT` only as a source: about 49 candidate spots in non-IT functions over
  the 95 TUs, but it requires per-operand substitution, destination/source
  and encoding-width classification (e.g. `UXTB r5, r0` -> `UXTB r5, r9`
  widens from 16-bit to 32-bit), flags-dead and high-register constraints;
  clearly higher risk and implementation cost than R25, deferred.
- **`rY != rX` variant** (`MOV rT, rX`; `OP rT, rS`; `MOV rY, rT` with
  `rY != rX`): requires rewriting to 3-operand `OP.W rY, rX, rS` (4 B,
  saving 2 B), and 32-bit `OP.W` flag behavior differs from 16-bit `OP`,
  requiring extra flags-dead and width arguments; deferred.
- **11 occurrences of the same shape in IT-containing functions**: the
  existing driver runs only R2/R6b and builds no liveness there; this batch
  does not change that design; future candidate.
- **S224 §7 leftovers** (allowing the `rt == rs` chain in R21 multi,
  reordering R22 before R16): not in this batch, to avoid unregistered rule
  interaction semantics.
- **High registers / non-2-operand `OP` (e.g. `MOV`, `MUL`, `UXTB`, `LDR`)**:
  encoding width or flag semantics do not preserve strict equivalence,
  skipped.
- **Historical rejections unchanged**: duplicate literal reload,
  store->load forwarding, `UBFX #1` + `LSLS`, `CMN rX, #1`, MOVT pairing
  relaxation, conditional MOV, IT conditionalization, multi-bit mask
  `ANDS`+branch inversion.

---

## 3. Frozen criteria (written before implementation; not changed after
reading results)

1. **Flags and integration**: **no new flags, no new switches**; R25 is
   merged into the existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`), still running in `ark_tidy_text`.
   - Per-function rule driver order: `r15 -> r14 -> r11 -> r12 -> r16 ->
     r17 -> r18 -> r21 -> r23 -> r22 -> r7 -> r8 -> r9 -> r10 -> r1 ->
     r2 -> r5 -> r6a -> r6b -> r3 -> r20 -> r25` (R25 appended last; IT
     functions still run only R2/R6b).
   - `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical to the
     S224 OFF arm (4,923 / 12,192 / 200,519).
   - Only `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts, `docs/S226TIDY*.md` and the root `arkcc.exe`
     build output may change; no config/main/preset/`Makefile` flag table
     change.
2. **Hard readings (expected values; measurement follows this table, and
   deviations follow §3.6)**:
   - 95 TU `-O2` ON arm: expected **4,810 instructions / 11,908 code bytes
     / text filled from measurement**; hard goal **code <= 11,912 B and
     strictly below 12,004 B**.
   - Only the 6 TUs in the §2.2 table change (per-TU values match the table
     below, allowing +-4 B/unit alignment or conservative-skip deviations,
     to be recorded in §6); the other 89 TUs are byte-identical in both
     `-c` object and `-S` text.
   - Per-TU expectation (ON insns / code bytes, baseline S224):

   | TU | S224 insns / code | S226 expected insns / code | d code |
   | --- | --- | --- | ---: |
   | `stm32f4xx_hal_cortex.c` | 313 / 792 | 291 / 748 | -44 B |
   | `stm32f4xx_hal_dma.c` | 836 / 1,864 | 822 / 1,836 | -28 B |
   | `stm32f4xx_hal_exti.c` | 236 / 552 | 232 / 544 | -8 B |
   | `stm32f4xx_hal_gpio.c` | 347 / 856 | 345 / 852 | -4 B |
   | `stm32f4xx_hal_pwr.c` | 150 / 388 | 148 / 384 | -4 B |
   | `stm32f4xx_ll_utils.c` | 270 / 684 | 266 / 676 | -8 B |

   - Each transformation allows only the line changes of the §2.2 rule
     shape; no out-of-rule instruction rewriting, register renumbering or
     new constants.
3. **Semantics**: only the §2.2 R25 is allowed; each occurrence runs the
   conservative legality checks (low registers, adjacency, not edited by an
   earlier rule, label references, `rT` dead-out) and is skipped when not
   satisfied; no address changes, hardcoded function names/offsets,
   disabling other passes, or fixture-expectation changes to make counts
   fit; existing semantic defects are not fixed.
4. **Tests and pins**: `tests/run_tidy_tests.py` refreshes `ON_PIN`,
   `GOAL` (<= 11,912 B), `saved` (284 B), the 6 TU ON tuples and sha256,
   `SHAPE` (append R25 folded shapes) and the header comment per
   measurement; OFF pin must stay unchanged; assertion logic unchanged.
   Negative fixtures add R25 boundary shapes (`rT` live afterwards, high
   register, `rT == rX`, non-adjacent three lines, referenced label, `OP`
   outside the 8 mnemonics); both arms are identical in text and return
   value (executed when unicorn is available).
5. **Local regression (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`; any other script failing due to the same
   transformation may only have its pin refreshed from measurement, with no
   assertion-logic change.
6. **Deviation rules**: if measurement differs from §3.2, it may only come
   from encoding width / alignment absorption or a candidate skipped by
   conservative checks; total code must stay strictly below 12,004 B, only
   the 6 TUs in §3.2 may change, and §6 must report the deviation and
   cause; §3.2 expectations are not changed retroactively.
7. **Build and workspace**: host build with 0 new warnings; existing
   uncommitted WIP files stay untouched (not committed, not reverted, not
   deleted); no files deleted; no new branch; per-file `git add`, never
   `git add -A`; docs expose no local paths.

---

## 4. Implementation plan

1. Add `tdy_rule_r25` (per §2.2 shape and conservative checks) in the
   `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c`, and add R25 to
   the section header rule comment list.
2. Append `r25` after `r20` in the `ark_tidy_text` driver; reuse
   `tdy_lowreg`, `tdy_lab_unref`, `tdy_live_after2`, `tf_line_ok`,
   `tf_fmt`.
3. Host build -> remeasure ON/OFF on the 95 TU corpus (check per-TU
   predictions and alignment) -> refresh `tests/run_tidy_tests.py`
   pins/shape/negative fixtures -> local regression -> fill §5/§6/§7 ->
   per-file commit and push -> report size comparison (GCC 13.2.1 / armcc).

---

## 5. Implementation record and measurements

(Filled in after implementation and local verification.)

---

## 6. Criteria revisions and deviations

(Filled in after implementation and local verification.)

---

## 7. Not done and limitations

(Filled in after implementation and local verification.)
