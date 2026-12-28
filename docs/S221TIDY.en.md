# S221: Local peephole cleanup, third batch (`tidy` R11 / R12 / R14 / R15 / R16)

English | [中文](S221TIDY.md)

**Status**: This is a **size optimization batch** (2026-12-28, HEAD `25b22b4` +
the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows the full-gate 145/145 PASS of S220 and the
user request: "this gate reading is confirmed, go on with the next batch to
narrow the size gap to GCC". The frozen criteria in §3 are written before
any source change and committed/pushed on their own first; §5 / §6 / §7 are
filled in after implementation and local verification. No full `make test`
(needs separate approval), and no files are deleted.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md`, with the same `-I` set and the
   macros `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: current worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin (after S220): ON arm **4,897 insns / 12,124
   code bytes / 199,995 text bytes**; OFF arm (`-O2` + 82 explicit flags +
   `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**.
3. **Byte convention**: LE u32 `code_len` at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal pool words, excludes data
   sections); text is the byte size of `-S` output.
4. **Reference baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc
   12,124 B is 96 B below GCC (0.9921x).
5. **Encoding premise**: every "saved bytes" figure uses the real 16/32-bit
   encoding width in the current `-c` object (`-S` text reassembly uses
   conservative wide encodings for branches and literal `LDR`, which differs
   from direct `-c` output).
6. **Scope**: all conclusions hold only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "This gate reading is confirmed, go on with the next batch to narrow the size gap to GCC"

**Hard goal**: 95 TU `-O2` code bytes strictly below S220's 12,124 B and
≤ **12,060 B** (at least 64 B saved); per §2 the expected value is
**12,056 B** (164 B below GCC 13.2.1). Instruction count expected to go from
4,897 to **4,872** (-25); text bytes to be filled in from measurement.

---

## 2. Read-only survey (facts confirmed before writing criteria, from current `-O2` text and `-c` object bytes)

### 2.1 Current state and candidate sources

- Current ON arm over 95 TUs: 4,897 insns / 12,124 code bytes / 199,995 text bytes.
- Among remaining 4-byte instructions this batch no longer looks for single
  instruction narrowing; it targets three multi-instruction shapes:
  (a) bit test + conditional branch; (b) narrow/mask + byte/halfword store;
  (c) result into a temp register then `MOV` to the target register.
- Also found: the tidy liveness check has a hole for **tailfold external shared
  tails**: `B .Ltailfold_N` lies outside the function `.cfi` range, so `succ`
  is 0 and the old `tdy_live_after` treats it as "no code follows" and reports
  any register dead. All shared tails in the corpus read only r0-r3/r7 and end
  with `POP {..., pc}`, but to stay conservative this batch adds stricter
  `tdy_live_at2` / `tdy_live_after2` / `tdy_flive_at` / `tdy_flive_after`:
  an external unconditional `B` (`kind==1 && nsucc==0`) is chased to its
  target label line and up to 8 following instructions are scanned (`POP` does
  not count as a read; stop at branch / `POP pc` / unknown target; unknown is
  conservatively reported live). All new rules use these two helpers.

### 2.2 Selected rules (merged into the existing `ark_tidy_text` `TlfCtx` rule set, no new switch)

1. **R11 Bit-test branch folding**: `ANDS/AND rD, rS, #imm` (imm a power of
   two, `1 <= imm <= 1<<30`, k = log2, shift = 31 - k) immediately followed by
   `BEQ/BNE L` or `CBZ/CBNZ rD, L` (the CBZ/CBNZ test register must equal rD)
   -> rewrite the first to `LSLS rD, rS, #shift` and the branch to `BPL L`
   (BEQ/CBZ) or `BMI L` (BNE/CBNZ). rD and rS must be low registers.
   - Conditions: the two instructions are adjacent; the branch line has no
     referenced label (a label on the first line is allowed); both lines are
     unedited; rD is dead after the branch; flags are dead after the branch
     (the branch consumes the Z/N flag just set and no later use remains).
   - Saving: `AND.W` (4 B) or `ANDS` (2 B) -> `LSLS` (2 B), branch same width,
     **-2 B** each (a 16-bit `AND` would already be 2 B and save 0; no such
     shape in this batch).
   - Measured **9 sites, -18 B** (all rD dead + flags dead, low dest / low src):
     - `stm32f4xx_hal_dma.c` 834 `ANDS r1, r0, #1` + `BEQ` -> `LSLS r1, r0, #31` + `BPL`;
       1127 / 1161 / 1193 `ANDS r2, r0, #16777216` + `BEQ` -> `LSLS r2, r0, #7` + `BPL`;
     - `stm32f4xx_hal_flash.c` 370 `AND r2, r1, #1` + `CBZ r2, L` -> `LSLS r2, r1, #31` + `BPL`;
     - `stm32f4xx_hal_pwr.c` 97 `ANDS r0, r1, #2` + `BEQ` -> `LSLS r0, r1, #30` + `BPL`;
     - `stm32f4xx_hal_rcc.c` 138 `AND r1, r0, #4194304` + `CBNZ r1, L` -> `LSLS r1, r0, #9` + `BMI`;
       1089 `ANDS r0, r1, #128` + `BEQ` -> `LSLS r0, r1, #24` + `BPL`;
     - `stm32f4xx_hal_rcc_ex.c` 172 `ANDS r1, r0, #8` + `BEQ` -> `LSLS r1, r0, #28` + `BPL`.
   - Excluded: `dma` 447, `flash` 161/353, `flash_ex` 334, `pwr` 89 (rD still
     live); `gpio` 174/184/194/205 (rD is r10/r9, `LSLS` has no 16-bit form);
     `rcc_ex` 28/291 (source r8 is high).
2. **R12 Merge adjacent same-op same-dest 3-operand low-immediate**: `OP rD, rS, #a` +
   `OP rD, rS, #b` (OP in {ORR, AND, BIC, EOR}, same op, same rD, same rS,
   both 3-operand 32-bit immediate forms) -> single `OP rD, rS, #c`
   (ORR/BIC: a|b, AND: a&b, EOR: a^b), drop the second line.
   - Conditions: adjacent; c encodable by `thumb_imm12_a` as a 12-bit modified
     immediate; second line has no referenced label; both lines unedited; the
     intermediate rD value of the second line is observed nowhere (consumed
     only by the immediately following same-op).
   - Saving: one 4 B `ORR.W` removed, **-4 B** each.
   - Measured **1 site, -4 B**: `stm32f4xx_hal.c` 14-15 `ORR r1, r1, #512` +
     `ORR r1, r1, #1024` -> `ORR r1, r1, #1536` (0x600 is encodable).
3. **R13 (withdrawn)**: the "fold `LDR` then same-address `STR` copy" idea
   considered during survey hits **0 sites** in the current 95 TUs (no adjacent
   same-base same-offset shape whose source value is later unused); not
   implemented, recorded here for later reference.
4. **R14 Narrowing + byte/halfword store direct-store simplification (iterate to fixed point)**:
   `UXTB/UXTH rD, rS` (low registers, 2 operands) immediately followed by
   `STRB/STRH rD, [base, #off]` (base != rD) -> drop the narrowing instruction,
   store writes `rS` directly.
   - Conditions: adjacent (deleted items in between may be skipped); no
     referenced label on either line; narrowing line unedited; the store line
     text must match its current normalized form (edited allowed); rD dead
     after the store; flags dead after the store; `rl_parse_mem` succeeds.
   - Saving: one 16-bit `UXTB/UXTH` removed, **-2 B** each.
   - Measured **6 sites, -12 B**:
     - `stm32f4xx_hal_cortex.c` 67-69 and 77-79 (each `UXTB r1, r0` +
       `UXTB r0, r1` + `STRB r0, [r3]`; after two passes both `UXTB` are
       dropped, **-4 B** each);
     - `stm32f4xx_hal_flash_ex.c` 391-392 `UXTH r1, r2` + `STRH r1, [r0, #8]`
       -> `STRH r2, [r0, #8]` (**-2 B**); 420-421 `UXTB r1, r2` +
       `STRB r1, [r0]` -> `STRB r2, [r0]` (**-2 B**).
5. **R15 Narrowing + ORR chain + byte store simplification**: shape
   `UXTB/UXTH t1, s1; ORR d1, t1; UXTB/UXTH t2, d1; ORR d2, t2; ...;
   UXTB/UXTH tz, dm; STRB/STRH tz, [mem]` (all low registers, 2 operands,
   `s_k = d_{k-1}`, `m >= 1`) -> drop every `UXTB/UXTH`, change each
   `ORR d_k, ...` source to the previous value in the chain (first uses `s1`),
   store writes `dm` directly.
   - Conditions: chain items contiguous and non-deleted; no referenced label
     on any item; all unedited; all temporaries `{t_k, d_k, tz}` dead after
     the store; flags dead after the store; store base not in the temporary set.
   - Saving: **-2 B** per dropped `UXTB/UXTH`; 4 here -> **-8 B**.
   - Measured **1 site, -8 B**: `stm32f4xx_hal_flash_ex.c` 502-509 chain
     (`UXTB r2, r1; ORR r5, r2; UXTB r3, r5; ORR r6, r3; UXTB r3, r6;
     ORR r4, r3; UXTB r3, r4; STRB r3, [r0]`) ->
     `ORR r5, r1; ORR r6, r5; ORR r4, r6; STRB r4, [r0]`; equivalent in the
     low 8 bits; r4/r5/r6/r2/r3 are all dead after the store (`POP` restores
     r2/r4/r5/r6, r3 is never read), flags dead, base r0 not in the temp set.
6. **R16 Fold `MOV` of a result held in a temp register**: `OP ... rT` +
   `MOV rX, rT` (`rX != rT`, `rT` dead after the second line) -> retarget the
   first instruction's destination to rX, drop the `MOV`.
   - Allowed OPs and rewrites:
     - any destination: `UXTB/UXTH` (2 operands), `UDIV` (3 operands),
       `LDR` (2 operands, `rl_parse_mem` succeeds);
     - commutative 2-operand `{AND, ANDS, ORR, ORRS, EOR, EORS, ADD, ADDS,
       MUL, MULS}`: rewrite to `OP rX, rT` (`b.dest == a.src`, both low,
       equivalent).
   - Conditions: adjacent and non-deleted, both unedited; second line has no
     referenced label (first may); `rT` dead after the second line; `MOV`
     does not set flags, so flags are unaffected (`UDIV`, `LDR`, `UXTB`,
     `UXTH` do not set flags; flag-setting instructions such as `ORRS` stay
     at the same position and remain the same instruction).
   - Saving: one 16-bit `MOV` removed, **-2 B** each; `LDR r10` + `MOV r7, r10`
     (32+16 -> 16) is **-4 B**.
   - Measured **12 sites, -26 B**:
     - `stm32f4xx_hal_gpio.c` 239-240 `LDR r10, [sp, #16]; MOV r7, r10` -> `LDR r7, [sp, #16]` (**-4 B**);
     - `stm32f4xx_hal.c` 91-92 `UDIV r1, r0, r3; MOV r0, r1` -> `UDIV r0, r0, r3`;
       262-263 `AND r1, r0; MOV r0, r1` -> `AND r0, r1`;
       360-361 `LDR r1, [r0, #0]; MOV r0, r1` -> `LDR r0, [r0, #0]` (**-2 B** each);
     - `stm32f4xx_hal_dma.c` 78-79 `ORRS r2, r0; MOV r0, r2` -> `ORRS r0, r2` (**-2 B**);
     - `stm32f4xx_hal_flash.c` 334-335 `LDR r1, [r0, #28]; MOV r0, r1` -> `LDR r0, [r0, #28]` (**-2 B**);
     - `stm32f4xx_hal_flash_ex.c` 43-44 and 127-128 `UXTB r2, r0; MOV r0, r2` -> `UXTB r0, r0` (**-2 B** each);
     - `stm32f4xx_ll_utils.c` 317-318 `UDIV r2, r0, r1; MOV r0, r2` -> `UDIV r0, r0, r1` (**-2 B**);
     - `stm32f4xx_hal_dma_ex.c` 156-157 `LDR r10, .Llit_ps_3; MOV r5, r10` -> `LDR r5, .Llit_ps_3` (**-2 B**);
     - `stm32f4xx_hal_rcc.c` 29-30 `LDR r11, .Llit_ps_0; MOV r5, r11` -> `LDR r5, .Llit_ps_0`;
       293-294 `LDR r8, .Llit_ps_7; MOV r7, r8` -> `LDR r7, .Llit_ps_7` (**-2 B** each).
   - Excluded: `gpio` 29 / `main` 18 (`LDR r4; MOV r0, r4`, r4 still live),
     `dma` 431/437 (`LSL` -> `MOV r8` high dest, shift not commutative),
     `exti` 320 (`LSRS` not commutative), `flash_ex` 245 (3-operand `AND`,
     r3 still live).

**Expected total**: code **-68 B** (12,124 -> **12,056**); insns **-25**;
11 TUs change, expected per TU:

| TU | Rules | Code delta |
| --- | --- | ---: |
| `stm32f4xx_hal.c` | R12x1, R16x3 | -10 |
| `stm32f4xx_hal_cortex.c` | R14x2 | -8 |
| `stm32f4xx_hal_dma.c` | R11x4, R16x1 | -10 |
| `stm32f4xx_hal_dma_ex.c` | R16x1 | -2 |
| `stm32f4xx_hal_flash.c` | R11x1, R16x1 | -4 |
| `stm32f4xx_hal_flash_ex.c` | R14x2, R15x1, R16x2 | -16 |
| `stm32f4xx_hal_gpio.c` | R16x1 | -4 |
| `stm32f4xx_hal_pwr.c` | R11x1 | -2 |
| `stm32f4xx_hal_rcc.c` | R11x2, R16x2 | -8 |
| `stm32f4xx_hal_rcc_ex.c` | R11x1 | -2 |
| `stm32f4xx_ll_utils.c` | R16x1 | -2 |
| Total | - | **-68** |

### 2.3 Evaluated but not selected (recorded as later candidates)

- High registers (r8-r12) causing 4-byte encodings and register allocation
  issues: allocator/renaming layer; already explored in S192/S193/S199, not
  in this batch.
- `LSL`/`LSRS` not commutative; folding `MOV rH, rT` still needs 32-bit
  encoding (net 0), skipped.
- Residual `CMP rX, #0; Bcc`: all already 2 B or without a shorter equivalent.

---

## 3. Frozen criteria (fixed before implementation, not changed after reading results)

1. **Flags and integration**: **no new flags or switches**; R11/R12/R14/R15/R16
   merge into the existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`), still inside `ark_tidy_text`; driver order:
   `r15 -> r14 -> r11 -> r12 -> r16 -> r7 -> r8 -> r9 -> r10 -> r1 -> r2 -> r5 ->
   r6a -> r6b -> r3` (new rules before old rules, R15 before R14).
   `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical to the
   S220 OFF arm (4,923 / 12,192 / 200,519).
   - Only `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`, affected
     pin scripts, `docs/S221TIDY*.md` and the root `arkcc.exe` build artifact
     may change; no config/main/preset/`Makefile` flag table changes.
2. **Hard readings (expected values; measurement rules per §3.6)**:
   - 95 TU `-O2` ON arm: expected **4,872 insns / 12,056 code bytes / text
     filled in from measurement**; hard goal **code <= 12,060 B and strictly
     below 12,124 B**.
   - Only the 11 TUs in the §2.2 table change (per-TU deltas match the table,
     ±2 B per cell encoding-width deviation allowed, to be recorded in §6);
     the other 84 TUs' `-c` objects and `-S` text are byte-identical.
   - Each transformation may only produce line changes of the shapes listed
     in §2.2; no out-of-rule instruction rewrites, register renumbering or
     new constants.
3. **Semantics**: only R11/R12/R14/R15/R16 from §2.2; each performs
   conservative legality checks (liveness, external shared tail chase, label
   references, width estimation, base/temp register disjointness), giving up
   when unmet; no address changes, no hard-coded function names/offsets, no
   disabling other passes, no fixture expectation tweaks; no fixing of
   pre-existing semantic defects.
4. **Tests and pins**: `tests/run_tidy_tests.py` refreshes `ON_PIN`,
   `CHANGED` (including ON text sha256), `SHAPE`, `GOAL` and header comments
   from measurement; OFF pin must not change; assertion logic unchanged.
   Negative fixtures add R11/R12/R14/R15/R16 boundary shapes (non-power-of-two
   imm, high registers, rD/rT still live, flags live, labels, unencodable
   merged value, different dest/src, live temp in chain, base in temp set,
   non-commutative op), with identical text and return values in both arms
   (executed when unicorn is available).
5. **Local regression (full `make test` requires separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`; if any other script fails from the same
   transformations, only its pin may be refreshed to measured values, never
   assertion logic.
6. **Deviation rules**: if measurement differs from §3.2, it may only come
   from wider encoding or a candidate skipped by conservative checks; must:
   total code <= 12,060 B, only the 11 TUs in the §3.2 table change, report
   deviations and attribution honestly in §6; never edit §3.2 expectations.
7. **Build and worktree**: host build with 0 new warnings (baseline 104
   warnings); pre-existing uncommitted WIP files kept as-is (not committed,
   not reverted, not deleted); no files deleted; no new branch; stage files
   individually, never `git add -A`; docs must not expose local machine paths.

---

## 4. Implementation plan

1. In the `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c`, add
   `tdy_ext_tail_reads`, `tdy_live_at2`, `tdy_live_after2`, `tdy_flive_at`,
   `tdy_flive_after` (conservative external shared tail chase).
2. Add `tdy_rule_r11`, `tdy_rule_r12`, `tdy_rule_r14`, `tdy_rule_r15`,
   `tdy_rule_r16` (each takes `TlfCtx*`, `TlfFn*`, `del` and the `rec` width
   table) and wire them into `ark_tidy_text` in the §3.1 order; active only
   for IT-free, successfully parsed functions.
3. Host build -> remeasure ON/OFF over 95 TUs -> refresh
   `tests/run_tidy_tests.py` pins/shape/negative fixtures -> local regression
   -> fill §5/§6/§7 -> commit and push file by file -> report size comparison
   (GCC 13.2.1 / armcc 5.06u7).

---

## 5. Implementation record and measured readings

(To be filled in after implementation and local verification.)

## 6. Criteria revisions and deviation notes

(To be filled in.)

## 7. Not done and limitations

(To be filled in.)
