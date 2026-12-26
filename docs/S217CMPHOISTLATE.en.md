# S217: cmphoist stage H late-idle register reuse (step 1: hoisting the repeated wide immediate #1120)

English | [中文](S217CMPHOISTLATE.md)

**Status**: this is a **size-optimization batch** (2026-12-26, HEAD `ff87fe6` plus
the uncommitted working-tree WIP; HEAD alone cannot build because
`src/compiler.c` uses the `opts->preinclude` field that exists only in the WIP
`include/compiler.h`). Per `docs/S216NEXTCAND.md` section 6 item 3, the S217
direction is constant folding / predication of the compare chain, split into
two steps: this batch only does **step 1, "repeated wide immediate into a
register"**; step 2 "chain-arm predication" is left for a later batch. The
frozen criteria of section 3 were written and committed/pushed **before any
source change**; sections 5 and 6 are filled in after implementation and local
verification. The full `make test` is not run (needs separate permission); no
file is deleted.

---

## 0. Ground rules (written before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md`
   / `docs/S216NEXTCAND.md`, with the same `-I` set and the macros `STM32F401xE`
   / `USE_HAL_DRIVER`.
2. **arkcc**: the current working-tree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin re-checked: 95 TUs total **5,059 instructions /
   12,516 code bytes / 215,208 text bytes**, matching S213 section 3, S214
   section 2.6 and S216 section 0; no drift.
3. **Byte metric**: `code_len`, the LE u32 at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal-pool words, excludes the data
   section); text metric is the `-S` output byte count.
4. **Sample**: `HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c`
   (the only function in the whole corpus with repeated wide-immediate `CMP`).
5. **Boundary**: every conclusion holds only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "Write the S217 frozen criteria per section 6, do step 1 first: the 30 B of
> repeated wide immediate into a register."

S216 sections 5 and 6 froze this: across the corpus there are 35 wide-immediate
`CMP rX,#imm>255` sites, and only `#1120` (17 sites, all in
`HAL_DMAEx_MultiBufferStart_IT`) pays off. Putting the constant in a register
turns `CMP` into the 16-bit form: upper bound 2 B per site = 34 B, minus one
`MOVW` (4 B) gives a net **30 B**.

---

## 2. Read-only survey (facts confirmed before writing the criteria)

### 2.1 The transform infrastructure already exists

cmphoist stage H in `src/backend/arm/backend_arm.c` (S187,
`ark_cmphoist_function` -> `cmph_apply_H`) already implements "repeated wide
immediate into a register": in a function with a single frame `PUSH {..., lr}`,
all returns `POP {..., pc}`, and no IT/BX/pc-writing instruction, 4 B
`CMP rD,#k` (k <= 65535) are grouped by constant; constants with
profit = 2c-4 > 0 are assigned greedily (profit descending, k ascending) to
free registers (r4-r11 that appear only in PUSH/POP, or are completely unused
and addable to PUSH/POP without width growth); `MOVW rX,#k` is inserted after
the frame PUSH and the matching `CMP rD,#k` become `CMP rD,rX` (2 B).

### 2.2 Already applied to `#1024` (the 30 B is already inside the current pin)

The current `-O2` text of `HAL_DMAEx_MultiBufferStart_IT` already contains one
`MOVW r11, #1024` and 17 `CMP r7, r11` (saves 17*2-4 = 30 B).

### 2.3 Why the 17 `#1120` sites are not hoisted

The function has 557 instructions (611 labels): r11 is the only **syntactic**
free register and it is taken by `#1024`; r4-r8 are live throughout; r9 and r10
are cmpbase (S173) base holders. The 17 `#1120` sites and one `#1072` site
(c=1, profit = -2, not selected) stay 4 B.

### 2.4 r9 is dead before the first `#1120` site (reusable)

- r9 appears in only 4 instructions of the whole function: PUSH,
  `LDR r9, .Llit_ps_0` (instruction index 2), `MOV r2, r9` (index 56), POP-pc;
  its last use is at index **56**.
- The first `CMP r7, #1120` is at index **65**, the last at **503**; all 17
  sites lie in (56, 503].
- Branch check (parsing the `-O2` `-S` text instruction by instruction):
  - no branch at index > 56 has a target <= 56 (no back edge crosses the
    insertion point 56);
  - no branch at index <= 56 has a target in (56, 503] (the prefix never jumps
    into the hoisted region; the only out-of-range target is the `.Lepi_*`
    epilogue `POP` at index 556 > 503);
  - the only back edge in the function is index 28 -> 18 (`B .Ltail_0`), before
    the insertion point, and the range [18, 28] does not mention r9.
- Instruction 56 is `MOV r2, r9` (ordinary instruction, not an unconditional
  control transfer).

Conclusion: inserting `MOVW r9, #1120` after instruction 56 and rewriting the
17 `CMP r7,#1120` to `CMP r7, r9` is semantics-preserving; r9 is already in
PUSH and POP-pc (PUSH/POP unchanged, no width growth).

### 2.5 Corpus impact

Scanning the 95 TU `-O2` text: the only function where a wide-immediate
`CMP rX,#imm>255` appears >= 3 times for the same constant is
`HAL_DMAEx_MultiBufferStart_IT` with `#1120` (17 sites). The rule must change
only this one unit and one function.

---

## 3. Frozen criteria (written before implementation, not relaxed afterwards)

1. **Rule (the only allowed transform)**: add a **late-idle** class to the free
   register set of `cmph_apply_H`; everything else stays as it is.
   - A register r in {4..11} that appears in the frame PUSH and in every POP-pc
     and is not syntactically free (`cnt[r] > 1 + npoppc`); let L be the index
     of the **last occurrence** of r in the function excluding the PUSH line and
     POP-pc lines (it must exist, and instruction L must not be an unconditional
     control transfer such as `B`/`BX`/`BL`/`BLX`/`POP-pc`); let M be the largest
     index among all `CMP` sites of candidate constants with profit > 0.
   - r may be used as a free register when all of these hold:
     a) every site index of the constant k assigned to r is > L;
     b) for every branch instruction with a resolvable target: if its index
        s > L then the target index t must be > L; if s <= L then t must be
        <= L or t > M (external/unresolved targets such as `BL`/`BLX` are not
        counted);
     c) r does not occur after L (by definition of L; the rewritten
        `CMP rD, r` only reads it).
   - When selected: `MOVW rX, #k` is inserted on the **line right after**
     instruction L (same indentation as the line of L); the PUSH / POP lists are
     not modified (r is already in them); no instruction width rule changes.
   - **Syntactic free registers take priority** over late-idle registers; the
     greedy order (profit descending, k ascending) is unchanged; no new flag is
     added, the rule rides on `-fopt-cmphoist` (already in the `-O2` preset).
2. **Expected readings (hard criteria)**:
   - 95 TU `-O2`: **5,060 instructions / 12,486 code bytes / 215,176 text
     bytes** (relative to the current pin: +1 instruction, -30 code bytes,
     -32 text bytes).
   - Only `stm32f4xx_hal_dma_ex.c` changes: code 1,456 -> **1,426 B**. The text
     of `HAL_DMAEx_MultiBufferStart_IT` may change only in two ways: one new
     line `    MOVW r9, #1120`, and 17 lines `    CMP r7, #1120` ->
     `    CMP r7, r9`. Every other line (PUSH/POP, `MOVW r11, #1024`, the 17
     `CMP r7, r11`, the single `CMP r7, #1072`) is byte-identical.
   - The `-c` bytes and `-S` text of the other 94 TUs are byte-identical.
3. **No relaxation**: do not change section 0 rules, do not delete or weaken any
   existing assertion, do not change a fixture or its expected value; do not pad
   the numbers by disabling cmphoist, changing the greedy order, touching other
   passes or changing the cmpbase base selection. Source changes are allowed
   only inside `cmph_apply_H` (plus necessary comments). The `-fno-opt-cmphoist`
   arm and cropped builds (`-DARKCC_FEATURE_OPT_CMPHOIST=0`) are unchanged.
4. **Allowed pin refreshes in other flag chains (must be measured, recorded item
   by item in section 5)**: only pins on arms that include `-fopt-cmphoist` and
   only by the section 3.2 delta (that function -30 B code, +1 instruction,
   -32 text bytes; no other unit changes):
   - `tests/run_cmphoist_tests.py`: `OFF_PIN` unchanged; `ON_PIN` by the delta
     above; the on value of `CHANGED['stm32f4xx_hal_dma_ex.c']` minus 30;
     `MOVW_PIN` 1 -> 2; `H_R11_PIN` 59 and `H_R10_PIN` 0 unchanged; add
     `H_R9_PIN = 17`; `TEXT_CHANGED` `(19, 35)` unchanged; add one positive
     fixture that fires the late-idle rule (ON arm and OFF arm return the same
     value, same SRAM snapshot and same sp; the ON arm code is smaller).
   - `tests/run_epimerge_tests.py`, `tests/run_latefold_tests.py`: only the
     totals of the cmphoist arms and the `stm32f4xx_hal_dma_ex.c` unit pin, as
     measured;
   - `tests/run_o2preset_tests.py`: `ON_PIN` = 5,060 / 12,486 / 215,176;
     `NOFOLD`, `noinline1`, `nodeadload`, `noreload` arms refreshed by the same
     delta as measured; `OFF_PIN` and `O2NOALL_PIN` must stay unchanged;
   - `tests/run_opreset_tests.py`: the `O2` / `O3` / `O2nofold` rows refreshed
     by the same delta as measured; `O0` / `O1` / `O2noall` / `O1all` must stay
     unchanged;
   - if any other script fails because of the same transform, only its pins may
     be refreshed by the same delta, never its assertion logic; any change
     other than that delta is a failure: stop and re-check.
5. **Regression and gates (local; the full `make test` needs separate
   permission)**:
   - run `tests/run_cmphoist_tests.py`, `tests/run_o2preset_tests.py`,
     `tests/run_opreset_tests.py`, `tests/run_epimerge_tests.py`,
     `tests/run_latefold_tests.py`;
   - the S215 `stk2` runtime fixture keeps returning 61 (covered by the gates
     above);
   - manually re-check the three 95 TU `-O2` pins and the text of
     `HAL_DMAEx_MultiBufferStart_IT`.
6. **Build**: 0 new host warnings; only `src/backend/arm/backend_arm.c`, the pin
   tables / new fixture of the test scripts above, and the new
   `docs/S217CMPHOISTLATE*.md` may change; existing uncommitted WIP files stay
   as they are (not committed, not reverted, not deleted); no new branch; add
   files one by one, never `git add -A`.

---

## 4. Implementation plan

1. `cmph_apply_H`: next to `free_regs`, add `free_after[8]` (the MOVW insertion
   point: syntactic-free / newly pushed registers keep "after PUSH";
   late-idle registers use the `-S` line number of instruction L). First collect
   the candidate constants (profit > 0) and compute M, then test each r4-r11
   against the section 3.1 late-idle conditions; when assigning, additionally
   require `minSite[k] > L`.
2. Output rebuild: insert each `MOVW rX,#k` after the line given by
   `free_after` (after the PUSH line as before; after the line of instruction L
   otherwise, with the leading whitespace of L's line).
3. Build -> local verification (section 3.5) -> refresh pins as measured
   (section 3.4) -> fill sections 5 / 6 -> add and commit file by file, push ->
   deliver.
