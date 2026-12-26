# S215: Fix the -O1/-O2 miscompilation where a stacked parameter load clobbers an incoming register, plus the deepfold push-slot offset drift

English | [中文](S215STACKARGFIX.md)

**Status**: this is a **defect-fix batch** (2026-12-26, HEAD `b5e6dd6` plus the
uncommitted working-tree WIP; HEAD alone cannot build because
`src/compiler.c` uses the `opts->preinclude` field that exists only in the WIP
`include/compiler.h`). Section 3 criteria are frozen and committed/pushed
**before any source change**; sections 5/6 are filled in after implementation
and local verification. This batch only fixes two root causes already bisected
to function/line in `src/backend/arm/backend_arm.c` and adds a runtime fixture
in `tests/run_o2preset_tests.py`; the full `make test` is **not** run here
(needs separate permission).

---

## 0. Measurement rules (frozen before measuring)

1. **Fixture**: `stk2.c` (from `docs/S214CANDIDATEB.md` section 2.8, correct
   value **61**):

   ```c
   void __arkcc_init_globals(void) {}
   int Reset_Handler(void) { __arkcc_init_globals(); return main(); }
   int g(int a, int b, int c, int d) { return a + b + c + d; }
   int f3(int a, int b, int c, int d, int e) {
       int v1 = a * 3, v2 = b * 5, v3 = c * 7;
       int t1 = g(v1, v2, v1, v2);
       int t2 = g(v1, v2, v1, v2);
       return t1 + t2 + e;
   }
   int main(void) { return f3(1, 2, 3, 4, 9) & 0x7f; }
   ```

   Derivation: `v1=3`, `v2=10`, `v3=21`; `t1 = t2 = g(3,10,3,10) = 26`;
   `26+26+9 = 61` (still 61 after `& 0x7f`). The return value is read through
   `tests/arm_exec/run_arm_exec.py` `run_image`, compiled with
   `arkcc.exe stk2.c -target arm -mcpu Cortex-M4 --vector-table -o X.bin <arm>`.
2. **Flag chains**: the **ALL80 chain** = `['-O2']` + 80 explicit `-fopt-*`
   flags (77 preset flags + `inline1`/`deadload`/`reload`). A single-off arm
   appends one `-fno-opt-<pass>` to the ALL80 chain. **Never** use
   `-O2 -fno-opt-<pass>` for attribution: an explicit `-fno-opt-*` puts the
   driver in manual mode (`config_has_explicit_opt_flag()=1`, `opt_level` goes
   to 0, the `-O2` preset does not expand), so the reading is not attributable.
3. **Compiler**: the working-tree `arkcc.exe` (source unchanged). The RMIR
   readings in section 2.3 come from an instrumented copy built **outside the
   repo** (print statements only); the repo `src/` is untouched.
4. **Corpus pin rules**: the same 95 TUs as `docs/S213O2PRESET.md` section 0
   (`examples/ark_test/Core/Src` + `Drivers/STM32F4xx_HAL_Driver/Src`),
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data`; primary metric is the sum
   of the `-c` object `ARKOBJ2` header LE u32 `code_len` at offset 8..12; text
   metric is `-S` text bytes.
5. **Boundary**: every reading in section 2 holds only for this fixture, these
   flag chains and the current codegen; nothing is extrapolated.

---

## 1. Goal (user instruction)

> "First open a separate batch to fix this -O1/-O2 miscompilation where a stacked parameter clobbers an incoming parameter, bisect the root cause to the specific pass, and write a frozen-criteria document before touching source."

Three steps: (1) read-only bisect of the root causes to pass / function /
line (section 2); (2) freeze the criteria and commit/push them before any
source change (sections 3-4); (3) implement, verify locally and fill in
(sections 5-6).

---

## 2. Read-only root-cause bisection

### 2.1 Arm matrix (reproduced before freezing criteria)

| Arm | Return value | Verdict |
|---|---:|---|
| `-O0` | 61 | correct |
| `-O1` | 52 | **wrong** |
| `-O2` | 73 | **wrong** |
| `-O3` | 73 | **wrong** |
| `-O2 --pipeline=lite` | 61 | correct (RMIR value-form emitter skipped) |
| `-O1 -fno-opt-all -fopt-vreg -fopt-vstack` | 61 | correct |
| above + `-fopt-deepfold` | 55 | **wrong** |
| above minus deepfold, plus `-fopt-dce` | 55 | **wrong** |
| `-O2` + 77 explicit `-fopt-*` (manual mode, `opt_level=0`) | 61 | correct |
| `-O2` + 80 explicit `-fopt-*` (ALL80 chain) | 73 | **wrong** |
| ALL80 chain + `-fno-opt-inline` | 61 | correct |
| ALL80 chain + `-fno-opt-bot2` | 52 | **wrong** |

### 2.2 ALL80 single-flag-off census (80 arms, one flag off each)

- Only **`-fno-opt-bot2`** changes the result: 73 -> 52 (still wrong, the wrong
  value changes);
- the other 79 keep 73; **`-fno-opt-inline`** measured 61 (last row of section
  2.1): `inline` changes whether defect 2 triggers, it does not remove it.
- Conclusion: 73 and 52 are **two independent wrong values** from two root
  causes; `-O1` (52) and the minimal arm + deepfold (55) point root cause 1 at
  **deepfold**, and ALL80's 73 points root cause 2 at the **value-form (RMIR)
  emitter**.

### 2.3 Defect 2: stacked parameter LDR emitted before the parallel copy in the RMIR prologue

- Location: `src/backend/arm/backend_arm.c`, the RMIR emission block
  **13486-13569** ("home the incoming argument registers before anything
  reads them"):
  - inside one single `for (i = 0; i < n; i++)` loop (13503-13567), an
    `RM_PARAM`/`RM_GETARG` with `aren >= 4` (13511) **immediately** emits
    `rme_ldr_off(&tb, "LDR", rd, off)` (13519) or via the `t2` scratch the
    `LDR`+`STR` pair (13521);
  - the copies that home register parameters (`aren < 4`) into their registers
    are collected into `mv_d/mv_s` and only emitted **after the loop** by
    `if (nmv > 0) rme_parcopy(...)` (13568).
- Instrumented reading (instrumented copy outside the repo, ALL80 arm, `f3`
  RMIR: 24 instructions / 19 values, `leaf=0 wide=1 np=12 frame=0 nspill=0`,
  pool `{r4,r5,r6,r7,r8,r9,r10,r11,r0,r1,r2,r3}`):
  - `i0 PARAM d=0 aren=0 reg=8->pool[8]=r0`; `i1 PARAM d=1 aren=1 reg=11->pool[11]=r3`
    (b homes to r3, incoming is r1); `i4 PARAM/GETARG d=4 aren=4 reg=9->pool[9]=r1`
    (e); `i5 MOVI 3`; `i6 MUL(a,3)`; `i7 MOVI 5`; `i8 MUL(b,5)` (s0=1 is b);
    `i11..i13 ADD`; `i21/i22 ADD` (+e); `i23 RET`.
  - **The allocation itself is correct**: e->r1, b->r3. Emission order is
    wrong: `LDR r1, [sp, #16]` (e, from i4) goes out first, then
    `rme_parcopy` emits `MOV r3, r1`, but r1 already holds e (9), so b's home
    gets e; a later text pass (copy propagation) folds `r3` into `r1`, and
    `MUL r0, r1, r4` uses e for b -> `201 & 0x7f = 73`.
- Same-shape latent hazard (same loop): when `aren >= 4` and the destination
  has no register, the scratch is `t2 = (F.leaf || F.wide) ? F.tp : 2`
  (13516); for non-leaf non-wide `t2 = r2` clobbers the not-yet-homed incoming
  `r2`. This batch checks that too.

### 2.4 Defect 1: deepfold stage H removes high-register PUSH/POP slots without compensating stack-argument offsets

- Location: `src/backend/arm/backend_arm.c`, `df_stage_h`, **44739-44763**: for
  `hi = 8..12`, when the high register no longer appears in the function body
  (`rem == 0`, 44753), lines 44754-44762 call `df_filter_pushpop(NL.v[li], H)`
  on every `PUSH`/`POP` of the function to drop that slot - **without**
  compensating the caller-argument / va-area offsets by -4.
- Disassembly reading (same fixture `f3`):

  | Arm | `f3` prologue size | Expected arg offset | Actual `LDR` | Return |
  |---|---|---:|---:|---:|---:|
  | `-O1 -fno-opt-all -fopt-vreg -fopt-vstack` | PUSH 7 (28 B) + SUB 84 | 112 | `[r6, #112]` | 61 (correct) |
  | above + `-fopt-deepfold` | PUSH 6 (24 B) + SUB 84 | 108 | `[r6, #112]` | 55 (+4) |
  | `-O1` | PUSH 5 (20 B) + SUB 88 | 108 | `[sp, #112]` | 52 (+4) |
  | ALL80 + `-fno-opt-bot2` | PUSH 5 (20 B) + SUB 184 | 204 | `[sp, #208]` | 52 (+4) |

  Each `df_filter_pushpop` shrinks the PUSH by 4 B, so sp sits 4 B less below
  the function entry than before, and every `[r6, #N]` / `[sp, #N]` that
  points at a caller stack argument (offset >= frame size) now reads 4 bytes
  too high.
- Existing shift infrastructure: `ra_shift_line` (15185) is only called from
  the regalloc / vreg paths and only handles `[r6, #N]` and the
  `MOVW rX, #N` + `ADD rX, r6, rX` address pair; it **does not cover
  `[sp, #N]`** (the `-O1` and `bot2 off` arms are sp form), its callers pass a
  positive `delta`, and `ra_num_out` (15098) only prints non-negative numbers,
  so it cannot be used for -4 as is.

### 2.5 Relation to S214 section 2.8

- S214 section 2.8 recorded: `-O1` 52, `-O2` 73, `-O3` 73; `opt_level=0` manual
  arms 61; `--pipeline=lite` 61. This batch attributes the two wrong values to
  defect 2 (RMIR emission order, 73) and defect 1 (deepfold stage H, 52 / 55).
  Neither root cause affects the 95 TU pin (S213 ON pin), but both are real
  semantic errors.

---

## 3. Frozen criteria (written before implementation, not relaxed afterwards)

1. **Fixture semantics**: `stk2.c` must return **61** on **all** of:
   `-O0`, `-O1`, `-O2`, `-O3`; `-O1 -fno-opt-all -fopt-vreg -fopt-vstack`
   (already 61) and with `-fopt-deepfold` added; the 55 arm with `deepfold`
   under `-O1 -fno-opt-all`; the ALL80 chain; ALL80 + `-fno-opt-bot2`;
   ALL80 + `-fno-opt-inline`; ALL80 + `-fno-opt-inline1` / `-fno-opt-deadload`
   / `-fno-opt-reload` each; `-O2` + 77 explicit flags (stays 61);
   `-O2 --pipeline=lite` (stays 61).
2. **No relaxation**: do not change section 0 rules, do not delete or weaken any
   existing assertion, do not change the fixture or its expected value; do
   **not** fix by disabling deepfold slot removal, disabling the stacked
   argument path, or banning the `aren >= 4` LDR when a live parameter exists.
   The only allowed fixes are offset compensation (defect 1) and ordering /
   scratch selection (defect 2). `-O0` output (no deepfold, no RMIR value form)
   must be **byte-identical**.
3. **Pins unchanged**:
   - 95 TU `-O2`: **5,059 insns / 12,516 code bytes / 215,208 text bytes**;
   - 95 TU OFF arm (`-O2` + 77 explicit flags): **5,170 / 12,748 / 220,270**;
   - S213 section 3 single-off pins unchanged: `noinline1` 5,110/12,628/219,068,
     `nodeadload` 5,079/12,556/215,642, `noreload` 5,098/12,592/215,961,
     `-O2 -fno-opt-all` 47,386/106,620/894,165, `-O2 -fno-opt-fold`
     5,724/14,708/227,811;
   - `tests/run_deepfold_tests.py` `OFF_PIN` (5,862 / 14,940 / 233,393),
     `ON_PIN` (5,857 / 14,696 / 234,062) and the per-unit `CHANGED` /
     `TEXT_CHANGED` tables unchanged; `tests/run_opreset_tests.py` O0/O1/O2/O3
     rows unchanged.
   - **Only allowed exception**: if a `-S` text pin changes solely because an
     offset immediate loses a digit (e.g. `#112` -> `#108`, `#100` -> `#96`)
     while code bytes and instruction counts stay item-by-item unchanged,
     record every such item in section 5 and refresh that **text** pin; no
     assertion may be relaxed or skipped. Any other pin change is a failure.
4. **Shape**:
   - Fix 2 may only reorder instructions inside the RMIR emitter prologue and
     choose a different scratch register; instruction set, count and register
     allocation results must not change. `-O1` skips this path and its text
     must be byte-identical.
   - Fix 1 may only subtract 4 * (removed slots) from `[r6, #N]` / `[sp, #N]`
     offsets >= current frame size and from the `MOVW` + `ADD r6` address pair
     inside `df_stage_h` when a high-register slot is removed; line shape and
     instruction counts unchanged.
   - Other targets (x86/x86_64/riscv32) and `-O0` output unchanged (the fixes
     live in the ARM text/emitter layer and are gated by `-O` level or explicit
     flags).
5. **Cropping and config**: a `-DARKCC_FEATURE_OPT_DEEPFOLD=0` cropped build
   still refuses `-fopt-deepfold` (C3900U); existing `-fno-opt-*` semantics
   unchanged.
6. **Regression and gates (local, full gate needs permission)**:
   - add runtime fixture(s) to `tests/run_o2preset_tests.py`: `stk2.c` returns
     61 under `-O1`, `-O2`, `-O3`, the ALL80 chain, ALL80 + `-fno-opt-bot2`,
     and `-O1 -fno-opt-all -fopt-vreg -fopt-vstack -fopt-deepfold` (using the
     existing `run_arm_exec` rules, skipping when unicorn is missing);
   - re-check `tests/run_o2preset_tests.py`, `tests/run_deepfold_tests.py`,
     `tests/run_opreset_tests.py` and the pins of section 3.3;
   - new fixtures must not change any existing assertion.
   - the **full `make test` is not run in this batch**; ask after local
     verification.
7. **Build**: 0 new host warnings; only `src/backend/arm/backend_arm.c`,
   `tests/run_o2preset_tests.py` and the new `docs/S215STACKARGFIX*.md` may
   change; existing uncommitted WIP files stay as they are (not committed,
   not reverted, not deleted); no new branch; add files one by one, never
   `git add -A`.

---

## 4. Implementation plan

- **Fix 2 (RMIR prologue, 13486-13569)**: split the homing loop into two
  passes:
  - first pass, in `i` order, handles `aren < 4` `RM_PARAM`/`RM_GETARG`
    (collects `mv_d/mv_s`, keeps the existing spill stores and value-slot
    stores, which read the raw incoming registers and must precede the
    parcopy);
  - emit `rme_parcopy`;
  - second pass emits the `aren >= 4` `LDR`s (both the `rd >= 0` branch and the
    `t2` scratch branch).
  - also check the `t2` scratch path: after parcopy the incoming registers are
    consumed, but `t2` must still not hold a live homed value (for non-leaf
    non-wide `t2 = r2`); if it conflicts with an assigned home, pick an
    available call-clobbered register instead. Details and readings go to
    section 5.
- **Fix 1 (deepfold stage H, 44739-44763)**:
  - in `df_stage_h`, accumulate `ndel` = high-register slots removed from this
    function;
  - after removing all H registers, when `ndel > 0`: parse the frame size from
    the function prologue `SUB sp, sp, #N` (local offsets `< frame`, caller
    arguments / va area `>= frame`), scan the function's text body and rewrite
    `[r6, #N]` / `[sp, #N]` with `N >= frame` to `N - 4*ndel`; handle the
    `MOVW rX, #N` + `ADD rX, r6, rX` address pair the same way; do not touch
    `PUSH`/`POP`, `SUB/ADD sp, sp, #N`, `MOV r6, sp`.
  - use a local helper modelled on `ra_shift_line`'s shape matching (supporting
    `[sp, #`, the `frame` threshold and negative `delta`); do not alter the
    existing `ra_shift_line` regalloc path.
- **Verification**: re-run every arm of section 3.1; re-check the pins of
  section 3.3; run the local tests of section 3.6; full `make test` awaits
  permission.
- **Commits**: first commit this frozen-criteria document (Chinese/English,
  one file at a time, commit, push origin master), then change source; after
  implementation fill sections 5/6 and commit/push again.

---

## 5. Measured results (filled after implementation, criteria unchanged)

### 5.1 Implementation summary

- **Touched**: `src/backend/arm/backend_arm.c` (two hunks),
  `tests/run_o2preset_tests.py` (new fixture plus one refreshed text sha,
  see 5.5), and the two documents of this batch. No other source or backend
  changed.
- **Fix (2) (RMIR prologue)**: the `aren >= 4` load of `RM_PARAM`/`RM_GETARG`
  is split out of the homing loop and emitted after `rme_parcopy`; the
  instruction set, count and register allocation are unchanged, only the
  order moves. The `t2` scratch path (non-leaf non-wide uses `t2 = r2`) now
  runs after the inlined `aren < 4` copies are emitted, so incoming `r0-r3`
  have been consumed; matches the check point of section 4.
- **Fix (1) (deepfold stage H)**: `df_stage_h` accumulates the number of
  dropped slots `ndel`; after removal it parses the frame size `frame` from
  the prologue `SUB sp, sp, #N` and uses the new local helpers `df_num_out`,
  `df_line_adds_r6`, `df_shift_stack_line` to subtract `4*ndel` from the
  immediate of `[r6, #N]` / `[sp, #N]` (`N >= frame`) and of
  `MOVW rX, #N` + `ADD rX, r6, rX` pairs; `PUSH`/`POP`,
  `SUB/ADD sp, sp, #N` and `MOV r6, sp` stay, comments after `@` are kept.
- **Build**: working-tree sources + host gcc `-Wall -Wextra -O2 -std=c99`
  (four `-Wno-*`): `build_rc=0`; the 104 normalized warnings are identical
  to before the change and none is in the touched line ranges (0 new
  warnings).

### 5.2 Arm matrix (all = 61)

| Arm | Value | Arm | Value |
|---|---:|---|---:|
| `-O0` | 61 | ALL80 | 61 |
| `-O1` | 61 | ALL80 + `-fno-opt-bot2` | 61 |
| `-O2` | 61 | ALL80 + `-fno-opt-inline` | 61 |
| `-O3` | 61 | ALL80 + `-fno-opt-inline1` | 61 |
| `-O1 -fno-opt-all -fopt-vreg -fopt-vstack` | 61 | ALL80 + `-fno-opt-deadload` | 61 |
| same + `-fopt-deepfold` | 61 | ALL80 + `-fno-opt-reload` | 61 |
| same + `-fopt-deepfold -fopt-dce` | 61 | `-O2` + 77 explicit flags | 61 |
| the `-O1 -fno-opt-all` 55 arm | 61 | `-O2 --pipeline=lite` | 61 |

### 5.3 Corpus pins (all unchanged)

| Arm | Old pin (insns/code/text) | New pin | Verdict |
|---|---|---|---|
| `-O2` (ON) | 5,059 / 12,516 / 215,208 | same | SAME |
| `-O2` + 77 explicit flags (OFF) | 5,170 / 12,748 / 220,270 | same | SAME |
| OFF + `-fno-opt-inline1` | 5,110 / 12,628 / 219,068 | same | SAME |
| OFF + `-fno-opt-deadload` | 5,079 / 12,556 / 215,642 | same | SAME |
| OFF + `-fno-opt-reload` | 5,098 / 12,592 / 215,961 | same | SAME |
| `-O2 -fno-opt-all` | 47,386 / 106,620 / 894,165 | same | SAME |
| `-O2 -fno-opt-fold` | 5,724 / 14,708 / 227,811 | same | SAME |
| `-O0` | 67,368 / 148,076 / 1,196,765 | same | SAME |
| `-O1` | 8,656 / 22,694 / 342,401 | same | SAME |
| `-O3` | 5,059 / 12,516 / 215,208 | same | SAME |

The `-O0` and `-O2 -fno-opt-all` arms are byte-identical on all 95 units in
text and code.

### 5.4 Per-unit shape

- Only the `-S` text of `stm32f4xx_hal_dma_ex.c` changes; the other 94 units
  are byte-identical; instruction and code-byte counts are unchanged on
  every unit.
- `-O1`: `LDR r0, [sp, #72]` to `[sp, #64]` (two high-register slots dropped
  by deepfold, `4*ndel=8`); 1590 / 3902 / 71253 unchanged.
- `-O2`, `-O3`, OFF, `noinline1`, `nodeadload`, `noreload`, `fnooptfold`
  (7 arms): in the prologue of `HAL_DMAEx_MultiBufferStart`, two lines move
  from `LDR r0, [sp, #24]; MOV r4, r0` to `MOV r4, r0; LDR r0, [sp, #24]`.
  The function has 5 parameters and `DataLength` is the stacked word at
  `[sp, #24]`; the old order loaded the fifth parameter into r0 and then
  copied it to r4, making r4 `DataLength` instead of `hdma`. That is the
  real miscompilation fixed by (2); both instructions are the same width, so
  byte and text lengths do not change.

### 5.5 Deviation note (one text sha refreshed, no assertion relaxed)

The literal exception of section 3.3 only names "immediate digit-count
changes"; section 3.4 explicitly allows fix (2) to "adjust instruction
order", and reordering necessarily changes the `-S` text sha256. The only
affected entry is the ON text sha256 of `stm32f4xx_hal_dma_ex.c` (old
`34f910da...` to new `7bcce024...`); that function keeps 620 instructions,
1,456 code bytes and 40,244 text bytes, all matching the frozen pin. The
other 8 changed units keep their sha256 and the 86 unchanged units are
untouched. Accordingly only this one text sha256 is refreshed in the
`CHANGED` table of `tests/run_o2preset_tests.py`; no assertion is deleted or
relaxed, and the wording gap is recorded here.

### 5.6 Local tests

- `tests/run_o2preset_tests.py` (new build): **all checks passed (2 skipped)**.
  The new `stk2` fixture returns 61 on all 6 arms (`-O1`, `-O2`, `-O3`,
  ALL80, ALL80 + `-fno-opt-bot2`,
  `-O1 -fno-opt-all -fopt-vreg -fopt-vstack -fopt-deepfold`). The 2 skips
  are gcc cropped-build checks (64-bit host gcc cannot start in this host
  shell, see section 6).
- `tests/run_opreset_tests.py` (new build): **all checks passed (1 skipped)**;
  the skip is the existing gcc cropped-build check (no gcc on PATH, unrelated
  to this batch).
- `tests/run_deepfold_tests.py` (new build): **all checks passed (6 skipped)**;
  5 are natural-C negatives not produced by the corpus (existing behaviour)
  and 1 is the gcc cropped-build check. The deepfold crop requirement of
  section 3.5 was checked separately with a 32-bit host gcc build with
  `-DARKCC_FEATURE_OPT_DEEPFOLD=0`: build rc=0; explicit `-fopt-deepfold` is
  refused by name `C3900U` (rc=1); `-O1`/`-O2` still build and `stk2`
  returns 61.
- **Full `make test` not run** (requires separate permission, as agreed).

---

## 6. Not done and limitations (filled after implementation)

- Full `make test` / `ci_gate` not run; waiting for explicit permission.
- The 64-bit host gcc cannot start inside this host shell (exit code 127),
  so the 2 cropped-build checks of `run_o2preset_tests.py` and the 1 of
  `run_opreset_tests.py` are skipped by the existing rules; the deepfold
  crop check was instead verified manually with a 32-bit gcc build
  (5.6). They can be re-run outside the process tree later.
- `df_shift_stack_line` only matches `[r6, #N]`, `[sp, #N]` and
  `MOVW rX, #N` + `ADD rX, r6, rX` pairs; other address forms (for example
  `ADD rX, sp, #imm`) are not shifted here. None is observed from the
  current codegen, but a later batch that emits one must first extend this
  or its offset will keep drifting when deepfold drops a slot.
- Fix (2) applies only to the RMIR prologue (the value-form emitter);
  `--pipeline=lite` and the other backends are unchanged. Fix (1) applies
  only to the ARM text layer of deepfold stage H; both act only at the
  relevant optimisation levels / explicit flags.
- The 95 TU pin is insensitive to this defect class (dma_ex has identical
  instruction, code-byte and text counts before and after); the `stk2`
  execution fixture is the oracle for this fix, and future fixes of this
  class need execution evidence kept.
- The working tree contains unrelated uncommitted WIP (other sources and
  tests); this batch did not touch, commit or roll back it.
