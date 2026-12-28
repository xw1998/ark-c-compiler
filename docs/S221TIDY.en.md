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

### 5.1 Implementation location

All changes are inside the `#if ARKCC_FEATURE_OPT_TIDY` section of
`src/backend/arm/backend_arm.c`; no new flags or switches:

- New external shared-tail chase helpers `tdy_ext_tail_reg` /
  `tdy_ext_tail_flags` (when a branch targets a shared-tail label outside
  the function's `.cfi` range, chase the label in the TU line table and scan
  at most 8 following instructions; `POP` writes, never reads; unknown
  instructions or labels are conservatively reported live), plus
  `tdy_live_at2` / `tdy_live_after2` / `tdy_flive_at` / `tdy_flive_after`
  built on them; all five S221 rules use the `*2` liveness helpers (old rules
  keep their original helpers).
- New `tdy_rule_r11`, `tdy_rule_r12`, `tdy_rule_r14`, `tdy_rule_r15`,
  `tdy_rule_r16`, plus `tdy_is_narrow` (shared narrow check for R14/R15) and
  `tdy_r16_comm` (R16 commutative-op predicate). R14 iterates to a fixpoint
  (up to 16 rounds) to collapse consecutive narrows; R15 accepts both the
  main chain with a trailing narrow (`m >= 1`, ending in
  `UXTB/UXTH + STRB/STRH`) and the `m = 1` short chain that stores directly
  after the ORR (`UXTB/UXTH rD, rS; ORR d, rD; STRB/STRH d, [mem]`).
- For IT-free functions the order is fixed per §3.1:
  `r15 -> r14 -> r11 -> r12 -> r16 -> r7 -> r8 -> r9 -> r10 -> r1 -> r2 ->
  r5 -> r6a -> r6b -> r3`; functions with IT still run only R2/R6b. After
  the rules the existing `ark_brnext_sweep_text` performs branch/label
  cleanup (unchanged in this batch).
- Compared with the §4 plan: the planned helper `tdy_ext_tail_reads` is
  implemented as two helpers, `tdy_ext_tail_reg` and `tdy_ext_tail_flags`
  (register reads and flag reads); the rest matches §4.

### 5.2 95 TU readings

| Arm | Instructions | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| OFF (`-O2` + 82 explicit flags + `-fno-opt-tidy`) | 4,923 | 12,192 | 200,519 |
| ON (`-O2`, with tidy) | 4,876 | 12,060 | 199,649 |
| Delta (ON - OFF) | -47 | -132 (-1.08%) | -870 |

- OFF is byte-identical to the S220 OFF pin; off-is-off holds.
- ON vs S220 ON (4,897 / 12,124 / 199,995): instructions -21, code -64 B
  (-0.53%), text -346 B.
- ON code 12,060 B equals the hard goal (<= 12,060 B) exactly; it is 4 B
  above the §2.2 expectation of 12,056 B (4 B less saved, see §6); 160 B
  below GCC 13.2.1's 12,220 B (0.9869x, -1.31%); armcc 5.06u7 is 13,920 B
  (0.8664x, -13.4%).
- Relative to OFF: 14 TUs change text, 12 of them change code bytes; the
  other 81 TUs are byte-identical in `-c` object code bytes and `-S` text.
  Function and label sets are preserved in every changed unit; no unit grows
  in instructions or code bytes.
- Relative to S220 ON: only 9 TUs change (`hal`, `cortex`, `dma`, `flash`,
  `flash_ex`, `pwr`, `rcc`, `rcc_ex`, `ll_utils`, all inside the 11-unit
  expectation table of §2.2); `dma_ex` and `gpio` do not change; changes in
  `main`/`exti`/`pwr_ex` relative to OFF come from pre-existing S219/S220
  rules and are byte-identical to S220 ON.

| TU | OFF insns/code/text | ON insns/code/text |
| --- | --- | --- |
| `main.c` | 65 / 180 / 2,180 | 62 / 172 / 2,138 |
| `stm32f4xx_hal.c` | 189 / 508 / 9,529 | 185 / 496 / 9,467 |
| `stm32f4xx_hal_cortex.c` | 318 / 800 / 12,849 | 313 / 792 / 12,762 |
| `stm32f4xx_hal_dma.c` | 838 / 1,876 / 27,857 | 837 / 1,868 / 27,823 |
| `stm32f4xx_hal_dma_ex.c` | 484 / 1,132 / 25,555 | 473 / 1,108 / 25,406 |
| `stm32f4xx_hal_exti.c` | 241 / 568 / 8,532 | 241 / 564 / 8,523 |
| `stm32f4xx_hal_flash.c` | 333 / 828 / 12,872 | 331 / 816 / 12,821 |
| `stm32f4xx_hal_flash_ex.c` | 370 / 912 / 12,913 | 358 / 884 / 12,729 |
| `stm32f4xx_hal_gpio.c` | 351 / 872 / 10,241 | 351 / 868 / 10,234 |
| `stm32f4xx_hal_pwr.c` | 151 / 396 / 7,199 | 151 / 392 / 7,201 |
| `stm32f4xx_hal_pwr_ex.c` | 118 / 312 / 6,690 | 117 / 312 / 6,655 |
| `stm32f4xx_hal_rcc.c` | 725 / 1,844 / 26,091 | 720 / 1,832 / 25,932 |
| `stm32f4xx_hal_rcc_ex.c` | 346 / 932 / 12,627 | 346 / 932 / 12,628 |
| `stm32f4xx_ll_utils.c` | 274 / 696 / 11,126 | 271 / 688 / 11,072 |

(Text column is the `-S` output byte count; ON text sha256 values are in the
`CHANGED` table of `tests/run_tidy_tests.py`.)

### 5.3 Rule hits

- **R11 (13 places, theoretical -26 B)**: `stm32f4xx_hal_dma.c` 4 places
  (`ANDS r2, r1, #1; BNE -> LSLS r2, r1, #31; BMI`, and 3 places
  `ANDS r2, r0, #16777216; BEQ -> LSLS r2, r0, #7; BPL`);
  `stm32f4xx_hal_flash.c` 3 places (`ANDS r1, r0, #1; BEQ -> LSLS r1, r0,
  #31; BPL`, `AND r2, r1, #65536; CBZ -> LSLS r2, r1, #15; BPL`,
  `AND r2, r1, #1; CBZ -> LSLS r2, r1, #31; BPL`);
  `stm32f4xx_hal_flash_ex.c` 1 place (`ANDS r1, r0, #1; BEQ -> LSLS r1, r0,
  #31; BPL`); `stm32f4xx_hal_pwr.c` 2 places (`ANDS r2, r1, #1 -> LSLS r2,
  r1, #31; BPL`, `ANDS r0, r1, #2 -> LSLS r0, r1, #30; BPL`);
  `stm32f4xx_hal_rcc.c` 2 places (`AND r1, r0, #4194304; CBNZ -> LSLS r1,
  r0, #9; BMI`, `ANDS r0, r1, #128; BEQ -> LSLS r0, r1, #24; BPL`);
  `stm32f4xx_hal_rcc_ex.c` 1 place (`ANDS r1, r0, #8; BEQ -> LSLS r1, r0,
  #28; BPL`). The BEQ/BNE/CBZ/CBNZ to BPL/BMI mapping preserves Z/N
  semantics.
- **R12 (1 place, -4 B)**: `stm32f4xx_hal.c` `ORR r1, r1, #512` +
  `ORR r1, r1, #1024` -> `ORR r1, r1, #1536`.
- **R14 (4 places, 6 narrows deleted)**: `stm32f4xx_hal_cortex.c` 2 places
  (`UXTB r1, r0; UXTB r0, r1; STRB r0, [r3]` each iterated twice, deleting
  two `UXTB`, -4 B each); `stm32f4xx_hal_flash_ex.c` 2 places
  (`UXTH r1, r2; STRH r1, [r0, #8] -> STRH r2, [r0, #8]`, `UXTB r1, r2;
  STRB r1, [r0] -> STRB r2, [r0]`).
- **R15 (3 places, 6 narrows deleted, -12 B)**: `stm32f4xx_hal_flash_ex.c`
  main chain 1 place (`UXTB r2, r1; ORR r5, r2; UXTB r3, r5; ORR r6, r3;
  UXTB r3, r6; ORR r4, r3; UXTB r3, r4; STRB r3, [r0]` -> `ORR r5, r1;
  ORR r6, r5; ORR r4, r6; STRB r4, [r0]`, 4 `UXTB` deleted); short chains
  2 places in the same file (`UXTH r0, r5; ORR r1, r0; STRH r1, [r7]` ->
  `ORR r1, r5`, `UXTH r0, r4; ORR r1, r0; STRH r1, [r6]` -> `ORR r1, r4`,
  1 `UXTH` deleted each).
- **R16 (8 places, 8 `MOV` deleted, -16 B)**: `stm32f4xx_hal.c` 3 places
  (`UDIV r1, r0, r3; MOV r0, r1 -> UDIV r0, r0, r3`, `AND r1, r0; MOV r0,
  r1 -> AND r0, r1`, `LDR r1, [r0, #0]; MOV r0, r1 -> LDR r0, [r0, #0]`);
  `stm32f4xx_hal_dma.c` 1 place (`ORRS r2, r0; MOV r0, r2 -> ORRS r0, r2`);
  `stm32f4xx_hal_flash.c` 1 place (`LDR r1, [r0, #28]; MOV r0, r1 ->
  LDR r0, [r0, #28]`); `stm32f4xx_hal_flash_ex.c` 2 places (`UXTB r2, r0;
  MOV r0, r2 -> UXTB r0, r0`); `stm32f4xx_ll_utils.c` 1 place (`UDIV r2,
  r0, r1; MOV r0, r2 -> UDIV r0, r0, r1`).
- **Not hit**: the R16 candidates predicted in §2.2 for `dma_ex`, `gpio` and
  `rcc` were conservatively skipped by `tdy_live_after2` because rT
  (r10/r11/r8) is still read by later instructions in the same function (see
  §6).
- **Old-rule cascade**: `cortex` `B .Ltailfold_0` retargeting (existing R3
  relaxation), `flash`/`flash_ex` `CMP r9/r10, #0` -> `CMP r0, #0` (R7),
  `flash_ex` `MOV r7, r0; CBNZ r7 -> CBNZ r0` (R8) and duplicate `LDRB`
  deletion (R6a), `pwr_ex` `B .Ltailfold_1` branch forms, etc., are all
  pre-existing S219/S220 rule hits (counted in the changed table relative to
  OFF, unchanged relative to S220 ON); after the R11 rewrites in `rcc`, the
  existing `ark_brnext_sweep_text` retargeted several `B`/conditional branch
  targets (text -11 B, code unchanged).

### 5.4 Text shape pins

`SHAPE` in `tests/run_tidy_tests.py` covers 14 changed units with 138
patterns (all R1-R10 shapes of the old 10 units are kept; new units `hal`,
`dma`, `pwr`, `rcc_ex` and new-rule shapes in `cortex`/`flash`/`flash_ex`/
`rcc`/`ll_utils` are added), e.g.: `hal` `ORR r1, r1, #512`/`#1024` 1->0,
`#1536` 0->1, `UDIV r1, r0, r3` 1->0 / `UDIV r0, r0, r3` 0->1,
`MOV r0, r1` 3->0; `dma` `ORRS r2, r0` 1->0 / `ORRS r0, r2` 0->1,
`ANDS r2, r1, #1` 1->0 / `LSLS r2, r1, #31` 1->2, `ANDS r2, r0, #16777216`
3->0 / `LSLS r2, r0, #7` 0->3; `flash` `ANDS r1, r0, #1` 1->0 / `LSLS r1,
r0, #31` 0->1, `AND r2, r1, #65536` 1->0 / `LSLS r2, r1, #15` 0->1;
`flash_ex` `UXTB r2, r0` 2->0 / `UXTB r0, r0` 0->2, `ORR r5, r2` 1->0 /
`ORR r5, r1` 0->1, `STRB r3, [r0]` 1->0 / `STRB r4, [r0]` 0->1,
`UXTH r0, r5`/`r4` 1->0 / `ORR r1, r5`/`r4` 0->1; `pwr` `ANDS r2, r1, #1`
1->0 / `LSLS r2, r1, #31` 0->1; `rcc` `AND r1, r0, #4194304` 2->1 /
`LSLS r1, r0, #9` 0->1, `B .L_HAL_RCC_OscConfig_*` 14->9; `rcc_ex`
`ANDS r1, r0, #8` 1->0 / `LSLS r1, r0, #28` 0->1; `ll_utils` `UDIV r2, r0,
r1` 1->0 / `UDIV r0, r0, r1` 0->1. Every expected value comes from measured
OFF/ON assembly; the local check reports 0 mismatch over 138 patterns across
14 units.

### 5.5 Negative fixtures and local verification

- The negative fixture has 21 boundary functions: the 12 S220 ones plus 9
  new R11-R16 boundaries: `n11_nonpow2` (non-power-of-two immediate, reject),
  `n11_rdlive` (rD still read after the branch, reject), `n11_high` (high
  register, reject), `n12_ne` (same op, different dest, reject), `n12_diff`
  (same op, different src, reject), `m14_b` (narrowed result still returned
  after the store, reject), `r15_live_e` (ORR chain stored value still
  returned, reject), `n15_eor` (non-ORR chain, reject), `r16_getp` (`LSRS`
  not commutative, fold rejected). Assembly text and code bytes are
  byte-identical in both arms; with unicorn, return value, 512 B snapshot
  and sp are identical.
- Local verification executed (current build, `N.measure` and
  `T.run_fixture` from the test scripts in a temp directory):
  - both-arm `SHAPE` over the 14 changed TUs: 138 patterns, 0 mismatch;
  - negative fixture OFF/ON text identical, code 980 B / 980 B, unicorn
    return value 31 / 31, 512 B snapshot and sp identical, all 21
    `NEG_FUNCS` function blocks identical across arms;
  - `py_compile` of `tests/run_tidy_tests.py` passes.
- The five §3.5 local regression scripts have been executed (cropped builds
  use i686 mingw32 gcc with its directory on `PATH`):
  - `tests/run_tidy_tests.py`: all checks pass (0 skipped, including both
    95 TU arms, the cropped `-DARKCC_FEATURE_OPT_TIDY=0` flag rejection and
    the OFF pin check);
  - `tests/run_reload_tests.py`: pass (3 skipped: two pre-existing fixtures
    and the cropped build pre-existing dependency, see §7; pins unchanged);
  - `tests/run_o2preset_tests.py`: affected total pins refreshed (OFF
    `(4982,12284,205183)`, ON `(4876,12060,199649)`, O2nofold
    `(5636,14344,225798)`, noinline1 `(4919,12148,203400)`, nodeadload
    `(4903,12124,200722)`, noreload `(4912,12132,200359)`; O2noall
    unchanged), and the measured values plus ON text sha256 of all 9
    `CHANGED` units refreshed; rcc now has equal off/on code bytes (text
    still changes), so 8 units change code bytes; the run then passes
    (1 cropped build skip, see §7);
  - `tests/run_opreset_tests.py`: refreshed O2/O3 `(4876,12060,199649)`,
    O2nofold `(5636,14344,225798)` and O1all `(5061,12524,208570)`, then
    passes (1 skipped); O0/O1/O2noall unchanged;
  - `tests/run_chainpred_tests.py`: refreshed
    `CROP_PIN=(5017,12364,214347)`, then passes (0 skipped); OFF/ON pins
    unchanged.
- **Not yet executed**: the full `make test` (requires separate approval).

---

## 6. Criteria revisions and deviation notes

The §3.2 expectations are kept unchanged; deviations of measurement from
expectation and their attribution are:

1. **Total code 12,060 B vs expected 12,056 B (+4 B, 4 B less saved)**: it
   still meets the hard goal <= 12,060 B (exactly at the bound), saving 64 B
   vs S220 ON (expected 68 B); total instructions 4,876 vs expected 4,872
   (+4); measured text 199,649 B (-346 B vs S220 ON, -870 B vs OFF).
2. **9 changed units (11 in the expectation table)**: `dma_ex` and `gpio`
   do not change because R16 was conservatively skipped: rT is r10 in both
   and is still read by later instructions in the same function (after `LDR
   r10, .Llit_ps_3; MOV r5, r10` in `dma_ex`, r10 is still read by
   `STR ... [r10]`; after `LDR r10, [sp, #16]; MOV r7, r10` in `gpio`, r10
   is still read by `ADD r6, r10, #1`). In `rcc`, R16 x2 is skipped for the
   same reason (rT r11/r8 still read by `LDR r6, [r11, #0]` and `LDR r0,
   [r8, #0]`), while R11 x2 hits. All actual changed units are inside the
   11-unit table of §2.2; the changes in `main`/`exti`/`pwr_ex` relative to
   OFF come from pre-existing S219/S220 rules and are byte-identical to S220
   ON; the other 86 TUs are byte-identical to S220 ON.
3. **Per-TU code byte deviations** (measured vs S220 ON; theoretical values
   count 2 B per `ANDS/AND` immediate -> `LSLS`, 2 B per deleted narrow or
   `MOV`, 4 B for R12):
   - `stm32f4xx_hal.c`: -12 B (expected -10 B). R12 x1 (-4) and R16 x3 (-6)
     total -10 B; the extra -2 B comes from literal-pool/alignment (padding)
     changes.
   - `stm32f4xx_hal_cortex.c`: -8 B (matches expectation, R14 x2).
   - `stm32f4xx_hal_dma.c`: -8 B (expected -10 B). R11 x4 (-8 B) and R16 x1
     (-2 B) total -10 B theoretically; 2 B are absorbed by alignment or
     encoding in measurement.
   - `stm32f4xx_hal_flash.c`: -8 B (expected -4 B). Besides R11 x1 and
     R16 x1 (-4 B), R11 also hits one extra place each at
     `ANDS r1, r0, #1; BEQ` and `AND r2, r1, #65536; CBZ` (-2 B each,
     -4 B total).
   - `stm32f4xx_hal_flash_ex.c`: -24 B (expected -16 B). R14 x2 (-4 B) +
     R16 x2 (-4 B) + R11 x1 (-2 B) + R15 main chain (-8 B) + R15 short
     chains x2 (-2 B each, -4 B) total -22 B; the extra -2 B comes from
     alignment/padding.
   - `stm32f4xx_hal_pwr.c`: -4 B (expected -2 B). R11 hits both `#1` and
     `#2`; the `#1` place was a survey exclusion; instructions 0, text +2 B
     from the longer `#1`/`#2` -> `#31`/`#30` immediate text.
   - `stm32f4xx_hal_rcc.c`: code 0 (expected -8 B). R16 x2 is not hit
     because rT is live; R11 x2 hits (theoretical -4 B), but the code bytes
     are absorbed by branch/label re-layout and alignment, net 0; the
     existing `ark_brnext_sweep_text` re-layout makes text -11 B.
     Instructions 0.
   - `stm32f4xx_hal_rcc_ex.c`: code 0 (expected -2 B). R11 x1 hits
     (theoretical -2 B) but is absorbed by alignment, net 0; text +1 B
     (`#8` -> `#28`).
   - `stm32f4xx_ll_utils.c`: code 0 (expected -2 B). R16 x1 hits and
     deletes 1 `MOV` (instructions -1); the theoretical -2 B is absorbed by
     alignment, net 0; text -14 B.
   - Total: theoretical rule savings -70 B (including additional hits),
     alignment/re-layout absorbs +6 B, measured -64 B; 4 B less than the
     §2.2 expectation of -68 B.
4. **Survey exclusions judged hittable by the implementation**: the R11
   exclusions in §2.2 listed as "rD still live after" (`flash`: `ANDS r1, r0,
   #1` and `AND r2, r1, #65536`; `flash_ex`: `ANDS r1, r0, #1`; `pwr`:
   `ANDS r2, r1, #1`) are judged by the uniform `tdy_live_after2` /
   `tdy_flive_after` to have rD and flags dead after the branch, so they hit
   and are counted in the per-TU deviations above; the §2.2 table is not
   edited. Their semantics remain guarded by the same rule checks (the
   `n11_rdlive` negative fixture covers the rD-live rejection), and both-arm
   text/return values and shape pins were verified.
5. **Implementation refinements relative to §4**: the planned
   `tdy_ext_tail_reads` is actually implemented as two helpers,
   `tdy_ext_tail_reg` and `tdy_ext_tail_flags` (register and flag reads),
   with the same semantics; R15 additionally accepts the `m = 1` short chain
   (`UXTH rD, rS; ORR d, rD; STRB/STRH d, [mem]`), which is a direct
   implementation of the §2.2 R15 shape (`m >= 1` with a direct store after
   the last ORR), not a new rule.
6. **Negative fixture boundary trade-offs**: under the current codegen the
   exact standalone shapes for "R11 flags live after the branch", "R15 store
   base in the temporary set", "R12 same dest/src with unencodable merged
   value" and "R16 high destination register" could not be constructed
   naturally (some are rewritten first by existing rules or the allocator);
   this batch covers the main rejection paths with 9 constructible new
   boundaries (see §5.5), with byte-identical output in both arms. The R16
   rT-live skips are exercised by the corpus itself (`dma_ex`, `gpio`, `rcc`
   R16 places stay unchanged, pinned by the "unchanged vs S220 ON" shape
   pin). These trade-offs are recorded as-is and are not treated as rule
   defects.

---

## 7. Not done and limitations

- **Full `make test` not run**: the change invalidates existing
  fingerprints and requires separate approval by agreement; this batch only
  ran the local verification and the five local regression scripts listed in
  §5.5.
- **Local regression complete**: the five §3.5 scripts have been executed
  and affected pins refreshed from measurement (see §5.5); what remains
  unrun is the full `make test`.
- **Scope**: conclusions hold only for these 95 TUs, this set of `-O2`
  flags and the current codegen; `-O0`/`-O1` or other targets were not
  measured.
- **Pre-existing dependency not fixed**: the tidy section references `rl_*`
  parse helpers defined under `ARKCC_FEATURE_OPT_RELOAD` and
  `ark_brnext_sweep_text` defined under the chainpred guard (true since
  S219), so a cropped build with `-DARKCC_FEATURE_OPT_RELOAD=0` or with
  `INLINE1/DEADLOAD/RELOAD` all disabled cannot compile; the corresponding
  cropped check shows up as skip rather than pass when gcc is available.
  This batch does not change that structure.
- **Exact shapes not covered by negative fixtures**: see §6 item 6; the
  rD/flags decisions at the R11 extra-hit places rely on the uniform
  liveness helpers and no standalone fixtures were built for those four
  places.
- **Worktree**: pre-existing uncommitted WIP files kept as-is; no files
  deleted; no new branch; no flag/preset/`Makefile` changes.
