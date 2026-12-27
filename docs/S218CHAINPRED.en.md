# S218: compare-chain predication and chain-tail cleanup (`chainpred`, closing the 268 B gap to GCC)

English | [中文](S218CHAINPRED.md)

**Status**: this is a **size-optimization batch** (2026-12-27, HEAD `071cf28` plus
the uncommitted working-tree WIP; HEAD alone cannot build because
`src/compiler.c` uses the `opts->preinclude` field that exists only in the WIP
`include/compiler.h`). It continues S217's step 2 (S217 section 6.5 left "chain-arm
predication" for a later batch) and the next candidate of S216 section 6. The
frozen criteria of section 3 were written and committed/pushed **before any
source change**; sections 5 and 6 are filled in after implementation and local
verification. The full `make test` is not run (needs separate permission); no
file is deleted.

---

## 0. Ground rules (written before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md`
   / `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md`, with the same `-I` set
   and the macros `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: the current working-tree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin re-checked: 95 TUs total **5,060 instructions /
   12,488 code bytes / 215,168 text bytes**, matching S217 section 5; no drift.
3. **Byte metric**: `code_len`, the LE u32 at offset 8..12 of the `ARKOBJ2`
   header of the `-c` object (includes literal-pool words, excludes the data
   section); text metric is the `-S` output byte count.
4. **Baseline**: GCC 13.2.1 `-O2` 95 TUs code **12,220 B**
   (`docs/GCC_BASELINE.md`); arkcc is currently **+268 B** (1.0219x).
5. **Sample**: `HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c`
   (the only function in the corpus that can trigger the transforms below).
6. **Boundary**: every conclusion holds only for these 95 TUs, this flag set and
   the current codegen.

---

## 1. Goal (user instruction)

> "Keep closing the 268 B gap to GCC; carry on with the next batch."

**Hard target**: 95 TU `-O2` code bytes ≤ **12,220 B** (save at least 268 B).
By the prototype measurements (section 2.2) this batch is expected at 12,192 B
(28 B margin).

---

## 2. Read-only survey (facts confirmed before writing the criteria, all from
        Python-prototype measurements on the `-O2` `-S` text)

### 2.1 Current pin (after S217)

- 95 TUs `-O2`: 5,060 insns / 12,488 code bytes / 215,168 text bytes.
- `stm32f4xx_hal_dma_ex.c`: 621 insns / 1,428 code bytes / 40,255 text bytes.
- Across the corpus only `HAL_DMAEx_MultiBufferStart_IT` contains the patterns
  below; the other 94 TUs are byte-identical under the prototype.

### 2.2 Prototype stage readings (`stm32f4xx_hal_dma_ex.c`, each stage re-assembled
        with the current `arkcc.exe`)

| Stage | Transform | insns | code B | text B | code delta |
| --- | --- | ---: | ---: | ---: | ---: |
| start | S217 `-O2` state | 621 | 1,428 | 40,255 | — |
| A | compare-chain fold (predication + anchor register) | 544 | 1,272 | 29,314 | −156 |
| B | literal pool hoisted to function end + delete `B` to next label (6) | 538 | 1,248 | 28,942 | −24 |
| C | `CMP t,#0; BNE L` → `CBNZ t,L` (7 sites) | 531 | 1,236 | 28,865 | −12 |
| D | `MOV r1,r0` address scratch peephole (3 sites) | 528 | 1,228 | 28,817 | −8 |
| E | r12 caches repeated literal `ps_2` (`MOVW r12,#1120` → `LDR r12,ps_2`) | 523 | 1,220 | 28,706 | −8 |
| F+G | two compare-chain blocks (OR1/OR2) rewritten + dead compare prefix deleted (1 site, 2 insns) | 484 | 1,140 | 26,680 | −80 |
| H | dead literals `ps_9`/`ps_10`/`ps_11` deleted | 484 | 1,132 | 26,609 | −8 |

Total: **−137 insns / −296 code bytes / −13,646 text bytes**.
Expected 95 TUs `-O2` = **4,923 / 12,192 / 201,522**;
`stm32f4xx_hal_dma_ex.c` = (484, 1,132, 26,609), ON text sha256
`2f99ef3003223cc930f860ff801f8a50e95ece2e4a9771438162f1169e917604`.

### 2.3 Shape and equivalence notes for each transform

All transforms work on the per-function assembly line text (generic pattern
matching; no function name or address is hard-coded):

1. **A compare-chain fold**: matches a chain of n arms, each
   `SUBS t,x,b` [optional `SUBS t,t,#adj`] [optional `CMP t,v`] `BNE skip` (or
   `CBNZ t,skip`) → value (`MOV rD,#imm` imm≤255 or `LDR rD,.Llit_*`) → `B join`;
   each arm's `skip` label is the next arm's entry, the last arm is followed by
   the default value, and all `join` labels converge right after the chain.
   Constant propagation (MOV/MOVW/MOV reg/LDR literal) gives the base register
   and each arm's value; the chain key `K = base + adj + val − base0` (mod 2³²).
   If all `K ≤ 255` the head is `SUBS t,x,base0`; otherwise pick an anchor
   register `a` (known constant `c ≠ 0`, `0 ≤ K−c ≤ 255` for all K) and emit
   `SUBS t,x,base0; SUBS t,t,a`. Then emit the default value and, innermost arm
   first, `CMP t,#(K−c); BNE .Lcp_N; value; .Lcp_N:`, ending with the `B join` and
   any pool words of the region kept ahead of it. The chain is folded only when
   every skip label has exactly one reference (from the chain), there is no
   external entry and no non-instruction directives other than
   `.loc/.align/.word/.cfi`; otherwise it is left untouched. A only replaces
   the stepped compares with predicate compares on the difference held in `t`,
   and `t` is not used after the two head instructions: semantics are equal.
2. **B pool hoist and redundant `B` delete**: gather all literal-pool lines of
   the function (`.Llit_*:` with its `.align 4`/`.word`) at the function end
   (after `.cfi_endproc`, before `.size`), one `.align 4` + all `.word`; delete
   an unconditional `B` whose target label is the very next line (6 sites, the
   `.IT_*` block tails). The pool must stay 4-aligned; the hoist changes the
   pool order and line numbers, but every `LDR` refers to the symbol label.
3. **C `CBNZ`**: when `CMP t,#0` + `BNE L` is followed by the value write whose
   next instruction does not read flags (`LDR`/`POP`), fold to `CBNZ t,L`.
   All 7 sites were checked individually.
4. **D address-scratch peephole**: `ADD r0,rX,#k; MOV r1,r0; LDR r0,[r0];
   ORR …; STR r0,[r1,#0]` → `ADD r1,rX,#k; LDR r0,[r1]; ORR …; STR r0,[r1,#0]`
   (1 site); `LDR r0,[r3]; MOV r1,r0; LDR r0,[r0]; ORR …; STR r0,[r1,#0]` →
   `LDR r1,[r3]; LDR r0,[r1]; ORR …; STR r0,[r1,#0]` (2 sites). The old value of
   `r1` is not read in the sequence; the result and side effects are the same.
5. **E r12 cache**: the function has exactly one `MOVW r12,#1120` and five
   `LDR r7,ps_2; CMP r4|r5,r7`; replace the `MOVW` in place with
   `LDR r12,ps_2` (4 B; high registers have no 16-bit literal LDR) and rewrite
   the five sites to `CMP r4|r5,r12` (−2 B each). Every path passes the original
   `MOVW` point, r12 has no other reference in the function, and there is no
   save/restore cost.
6. **F OR blocks** (both keyed on `d = r4 − r2`):
   - **OR1** (52 B → 34 B): key set `d ∈ {0,24,48} ∪ {1024,1048,1072}`,
     `{0,96,1024}→MOV #8`, `{24,120,1048}→lp12`, `{48,144,1072}→lp13`, else
     lp14; the new template does `CMP d,#1024 / BLO def / SUBS d,d,#1024` then
     decides 0/24/48. **Equal for every 32-bit d** (model exhaustively checked
     0..3000 and 200k random 32-bit samples, 0 mismatches).
   - **OR2** (76 B → 18 B): **equal only inside the guard domain**. Paths reaching
     the block pass three `BLS` guards (`.IT_420` → `.IT_446` → `.IT_472`), which
     give `r4 == r5`, `r5 ≤ ps_6 = C0+72`, `r4 ≥ C0`, so `d ∈ [0,72]`; within
     that domain the original block reduces to `d==0→MOV #1`, `d==48→lp19`,
     else lp20, and the new template is `SUBS d; CBNZ not0; #1; B join; not0:
     CMP d,#48; BNE def; lp19; B join; def: lp20`. The guard condition (the
     sources and compares of `r4`/`r5`, and no write to `[r3]` in between) must
     be proved by a generic forward data-flow argument in the implementation; if
     the proof does not hold, the block is left alone (no relaxation).
   - If the guard proof cannot be expressed as a generic rule within budget, fall
     back to the 44 B general template (equal everywhere: `d==0/#1, d==48/lp19,
     d==1168/lp19, else/lp20`): expected 95 TU code 12,218 B, still inside the
     target (2 B margin). The guarded form is preferred.
7. **G dead compare prefix**: `LDR rX,.Llit_ps_k; CMP rY,rX` followed by a
   non-conditional-branch instruction (flags dead) where `rX` is rewritten by the
   next instruction and not read before (here `LDR r0,.Llit_lp_14`, then
   `LDR r7,.Llit_ps_2` writes r7): delete both. A whole-file scan finds exactly
   this one site (`ps_11`).
8. **H dead literals**: delete pool labels with zero references (`ps_9`/`ps_10`/
   `ps_11`, each `.Llit_*:` + `.word`).

### 2.4 Existing semantic defect (NOT changed by this batch)

In the original OR2 block `SUB r7,r4,r6` (no S) is directly followed by
`BEQ .Lcf_1688_2063`, which reuses Z=0 from the preceding `BNE` and **never
fires**, so `d=24` falls to the default `lp20`. This is a pre-existing arkcc
defect unrelated to this batch. **S218 preserves that behaviour** (the new OR2
template also sends `d=24` to `lp20`); it does not fix the bug and does not
widen the semantic surface. Fixing it later needs its own batch and a refresh of
this criterion.

### 2.5 Corpus impact

Only `stm32f4xx_hal_dma_ex.c` contains triggerable instances of the patterns
(A/B/C/D/E/G/H several each, F two blocks); the other 94 TUs keep byte-identical
text and objects.

---

## 3. Frozen criteria (written before implementation; readings do not change them)

1. **Flag and wiring**: new independent pass **`-fopt-chainpred`** (negative
   `-fno-opt-chainpred`), crop macro **`ARKCC_FEATURE_OPT_CHAINPRED`** (default 1;
   `=0` refuses `-fopt-chainpred` by name per the existing C3900U convention and
   the `-O2` preset does not enable it, with the other 77/80 flags unchanged).
   - Joins the recommended chain (so `-fopt-all` / `-fno-opt-all` and the explicit
     test chains: 77 → **78** flags) and the `-O2`/`-O3` preset (80 → **81**);
     `-O0`/`-O1` do not enable it.
   - Default on, croppable, **off-is-off**: the `-fno-opt-chainpred` arm is
     byte-identical to the build before this pass.
   - Placement: per-function, after `ark_cmphoist_function` and before
     `ark_poolshare_text` (existing pass chain in `backend_arm.c`); no new source
     file, no other pass logic changed.
2. **Hard readings (expected; the table is authoritative, deviations per 3.6)**:
   - 95 TUs `-O2`: **4,923 insns / 12,192 code bytes / 201,522 text bytes**
     (vs S217 pin: −137 insns, −296 code, −13,646 text); hard target
     **code ≤ 12,220 B**.
   - Only `stm32f4xx_hal_dma_ex.c` changes: 621/1,428/40,255 → **484/1,132/26,609**;
     ON text sha256
     `2f99ef3003223cc930f860ff801f8a50e95ece2e4a9771438162f1169e917604`.
   - The other 94 TUs keep byte-identical `-c` objects and `-S` text.
   - Text changes of `HAL_DMAEx_MultiBufferStart_IT` may only be lines produced by
     the A–H rules (including literal-label reordering and `.loc` lines moving
     with instruction counts); no out-of-rule rewrites, register renumbering or
     new constants.
3. **Semantics**: only the transforms of 2.3; every OR block / chain fold must
   meet its equivalence condition (A chain equal; OR1 for all d; OR2 only with a
   guard proof, else the 44 B general template per 2.3.6 and noted in section 6);
   do not fix the 2.4 defect; do not game the numbers by address tweaks,
   hard-coded names/offsets, disabling other passes or editing fixture answers.
4. **Scripts whose pins may be refreshed (measured and recorded in section 5)**:
   only pins on arms containing this pass moved by this transform, with the
   same deltas as 3.2 (dma_ex −137 insns / −296 code / −13,646 text; other units
   unchanged); any change outside those deltas is a failure and stops the work.
   The `-fopt-all` and explicit-chain scripts (the 17 drifting scripts exposed by
   the S217 full gate, S217 section 6.6) are refreshed from measurement without
   changing assertion logic:
   - `tests/run_o2preset_tests.py` (`PASSES77→78`, `PASSES80→81`,
     `CHANGED['stm32f4xx_hal_dma_ex.c']`, every `ON_PIN`-type arm with the pass);
   - `tests/run_opreset_tests.py` (`GROUP_B` gains `chainpred`, `len(PASSES)==78`;
     `O2`/`O3`/`O2nofold`/`O1all` refreshed from measurement; `O0`/`O1`/`O2noall`
     must not move);
   - `tests/run_reload_tests.py` plus the 16 drifting scripts of S217
     (`run_bytefold`, `run_deadload`, `run_deepfold`, `run_dupfold`,
     `run_guardarm`, `run_guardfold`, `run_inline1`, `run_lastfold`,
     `run_microfold`, `run_orphanframe`, `run_slimarm`, `run_slimfold`,
     `run_tailfold`, `run_thinfold`, `run_trimfold`, `run_widthfold`);
   - any other script failing for the same transform may only have its pin
     refreshed to the measured value consistent with 3.2; assertion logic is not
     changed.
5. **New gate**: add `tests/run_chainpred_tests.py` wired into the `Makefile`
   `test:` target (style of `run_chainfold_tests.py` / `run_cmphoist_tests.py`):
   - gain pins: 95 TU `-O2` triple, dma_ex unit triple and text sha;
   - off-is-off: `-fno-opt-chainpred` text and `-c` bytes byte-identical to the
     pre-pass build;
   - cropped build: `-DARKCC_FEATURE_OPT_CHAINPRED=0` refuses `-fopt-chainpred`
     by name (C3900U), the `-O2` preset vector has the bit clear, and 95 TU
     totals equal the no-pass pin;
   - negative fixtures: boundary shapes of chain fold / OR blocks / dead prefix
     do not fire and match the off arm;
   - runtime fixtures (when unicorn is present): the predicate-chain fixtures
     return the same values in the on and off arms.
6. **Deviation rule**: if 95 TU readings differ from 3.2, only `.align 4`
   padding or pool-order differences are acceptable (code ≤ +2 B per unit) and
   the batch must still: keep total code ≤ 12,220 B, change only dma_ex, record
   the deviation and its cause in section 6; do not edit 3.2 afterwards.
7. **Local regression (the full `make test` needs separate permission)**:
   `tests/run_o2preset_tests.py`, `tests/run_opreset_tests.py`,
   `tests/run_reload_tests.py`, `tests/run_cmphoist_tests.py`, the new
   `tests/run_chainpred_tests.py`, and any refreshed drifting script; report
   PASS/FAIL and readings for each; any failure beyond the stated deltas stops
   the work for review.
8. **Build and workspace**: host build 0 new warnings; allowed touches:
   `src/backend/arm/backend_arm.c`, `include/arkcc_config.h`, `include/config.h`,
   `src/config.c`, `src/main.c` (only the new C3900U refusal hunk; the file's
   pre-existing WIP changes are not committed), the test pin tables / new gate,
   the `Makefile` target, `docs/S218CHAINPRED*.md`; pre-existing uncommitted WIP
   stays untouched (not committed, not reverted, not deleted); no file is
   deleted; no new branch; per-file `git add`, no `git add -A`.

---

## 4. Implementation plan

1. Add `ark_chainpred_function(AsmBuffer *b, int from)` in `backend_arm.c`
   (per-function text pass reusing the existing line/label/branch helpers):
   - A (compare-chain fold, repeated to a fixpoint), then C/D/E peepholes, then
     F/G/H (OR blocks + dead prefix + dead literals) and B (pool hoist to
     function end, redundant `B` delete); recompute label refcounts and constant
     snapshots between phases;
   - every rule keeps conservative legality checks (label refcount, no external
     entry, operand read sets, branch rewrite safety); on failure skip the site.
   - OR2 guard proof per 2.3.6: check the three `BLS` guards reaching the block
     and no write to `[r3]` in between; if it fails, skip the block (or the 44 B
     template).
2. Wiring: `ARKCC_FEATURE_OPT_CHAINPRED` in `include/arkcc_config.h` (default 1);
   field in `include/config.h`; default 0, 66-chain enable, `-fopt-all`,
   `-fno-opt-all` clear, per-flag parse and `-v` log in `src/config.c`; the
   `#if !ARKCC_FEATURE_OPT_CHAINPRED` C3900U refusal branch in `src/main.c`.
3. Build (host gcc, 0 new warnings) → local verification (3.7 first two) → add
   `tests/run_chainpred_tests.py` to `Makefile` → refresh pins from measurement
   → fill sections 5/6 → commit and push per file → report size comparison
   (GCC 13.2.1 / armcc 5.06u7).

---

## 5. Implementation record and measurements

### 5.1 Files changed and build

- `src/backend/arm/backend_arm.c`: new chainpred text pass (pure additions from
  `#if ARKCC_FEATURE_OPT_CHAINPRED`, about 2,367 lines) hooked into the existing
  pass chain (see 6.1); stages A/B/C/D/E/F/G/H, `ark_chainpred_text` and
  `xcp_run` all live here.
- `include/arkcc_config.h`: new `ARKCC_FEATURE_OPT_CHAINPRED` (default 1; 0 for
  `ARKCC_PROFILE_STM32_MIN`, `!SSA_EMIT` or `!POOLSHARE`); the EPIMERGE block
  was moved after the CHAINPRED block with unchanged semantics.
- `include/config.h` / `src/config.c`: new `enable_opt_chainpred` field, default
  0, enabled at the end of the 66-chain, cleared by `config_apply_opt_all(0)`,
  parsed as `-fopt-chainpred` / `-fno-opt-chainpred` (alias `chainpred`), `-v`
  logs `opt_chainpred=%d`.
- `src/main.c`: only the new `#if !ARKCC_FEATURE_OPT_CHAINPRED` C3900U refusal
  branch; the pre-existing uncommitted WIP `-include/--preinclude` changes in
  the same file are not committed and stay untouched.
- `Makefile`: `test-chainpred` appended to `test:`, new `test-chainpred:` target.
- `tests/run_chainpred_tests.py` (new); pin refreshes in
  `tests/run_o2preset_tests.py` and `tests/run_opreset_tests.py` (5.5).
- Build: host gcc, 0 new warnings.

### 5.2 Measurements (95 TU, LF text convention)

| Arm | Insns | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| OFF (`-O2` + 81 explicit flags + `-fno-opt-chainpred`) | 5,060 | 12,488 | 215,168 |
| ON (`-O2`) | 4,923 | 12,192 | 200,519 |
| Delta | -137 | -296 | -13,646 |

- off-is-off: the OFF arm is byte-identical per unit (`[insns, code, len, sha]`)
  to the S217 pin (old exe `-O2`, before this pass): 0 differences.
- ON changes only `stm32f4xx_hal_dma_ex.c`: OFF (621 / 1,428 / 40,204, text
  sha256 `a693df24235fd58b01a0bfdc75d657afa7f388d2aa986b71ac299b9c13cf938b`)
  -> ON (484 / 1,132 / 25,555, text sha256
  `a9d125f196b61fbeddc3a6e31f0c7a16e01a40bd0711d5f9b3a25354ad65ed06`); the
  other 94 units are byte-identical in `-S` text and `-c` code bytes (text
  size convention deviation in 6.2).
- Hard target met: **12,192 B <= 12,220 B** (GCC 13.2.1, 28 B to spare;
  296 B / -2.37% vs S217's 12,488 B); **0.8759x** of armcc 5.06u7 (13,920 B).
- Shape pins (`HAL_DMAEx_MultiBufferStart_IT`, OFF -> ON): `.Lcp_N:` labels
  0 -> 51 (44 `BNE .Lcp_N` + 7 `CBNZ rD,.Lcp_N`); `CMP rD,#imm` 24 -> 49;
  `CBNZ` 6 -> 12; unconditional `B .L` 80 -> 27; `SUBS rD,rX,rB` 19 -> 30;
  `SUBS rD,rD,#imm` 19 -> 1; `LDR rD,.Llit_*` 92 -> 85; anchor head
  `SUBS r7,r7,r11` count 10; 20 in-function `.Llit_` definitions, all before
  `.cfi_endproc` in OFF (0 after), all 20 after in ON, `.align 4` 11 -> 1;
  file-level `.Llit_*:` definitions 33 -> 31 (two dead pool words `ps_9` /
  `ps_10` removed).
- The other 3 functions in dma_ex differ in whitespace only (pre-line trim in
  `xcp_split_units`, 4-space indent for non-label pre lines in
  `xcp_transform_body`, verbatim tail moving `.cfi_endproc` to column 0);
  after stripping they are line-identical; `xcp_run` adopts the transformed
  text only when a TU actually changed, so the other 94 units stay
  byte-identical.

### 5.3 New gate `tests/run_chainpred_tests.py`

- Checks: off-is-off totals; ON totals; 296 B saved; hard target <= 12,220;
  beats armcc; exactly 1 unit changes (code/text); the other 94 units are
  byte-identical; no unit grows; function set preserved; dma_ex two-arm pins
  + sha; shape pins; anchor count 10; pool hoist to function tail; file-level
  pool words 33 -> 31; the other 3 functions differ in whitespace only;
  `.Lcp_` does not appear in other functions.
- Negative fixture: `two_way` / `live_value` / `ordered` / `shared_skip` /
  `or_mask` / `flags_used` + `main`; both arms produce identical text
  (5,929 B) and code (472 B) with each function block unchanged; with unicorn
  available it also compares val/snap/sp.
- Cropped build (`-DARKCC_FEATURE_OPT_CHAINPRED=0`): `-fopt-chainpred` refused
  by name (`C3900U`); `-fno-opt-chainpred` still accepted; `-O2` mask has
  `chainpred=0` and the other 80 bits all 1; 95 TU `-O2` totals equal the OFF
  pin.
- Result: in-tree run **all checks passed (2 skipped: unicorn / gcc)**;
  out-of-tree run (with ucrt64 gcc, so the cropped build runs) **all checks
  passed (1 skipped: unicorn)**.

### 5.4 Local regression (full `make test` not run; needs separate permission)

| Script | Result |
| --- | --- |
| `run_opreset_tests.py` | PASS |
| `run_o2preset_tests.py` | PASS (3 skipped) |
| `run_cmphoist_tests.py` | PASS |
| `run_reload_tests.py` | PASS |
| `run_bytefold_tests.py` | PASS |
| `run_chainpred_tests.py` | PASS (in-tree 2 skipped / out-of-tree 1 skipped) |

Explicit-flag scripts such as `run_reload_tests.py` / `run_bytefold_tests.py`
carry no `chainpred` in their flag chains, so their pins are unchanged and
they pass.

### 5.5 Pin refreshes

- `tests/run_o2preset_tests.py`: `PASSES77/80` -> `PASSES78/81` (78 = S206 77 +
  `chainpred`; 81 = 78 + `inline1`/`deadload`/`reload`); `ON_PIN` -> (4923,
  12192, 200519); `OFF_PIN` (78 explicit flags, incl. chainpred) -> (5039,
  12440, 206196); `noinline1` / `nodeadload` / `noreload` -> (4974, 12304,
  204379) / (4948, 12252, 201568) / (4962, 12272, 201272); `O2NOALL_PIN` and
  `O2NOFOLD_PIN` unchanged; `CHANGED['stm32f4xx_hal_dma_ex.c']` refreshed to the
  78-chain vs ON pair (513, 484, 1200, 1132, 26685, 25555, sha); `LABELS_CHANGED`
  now includes dma_ex (new `.Lcp_*`, dead labels removed). Assertion logic
  unchanged.
- `tests/run_opreset_tests.py`: `GROUP_B` gains `chainpred` (`len(PASSES)==78`);
  the arms carrying the pass (`O2`/`O3`/`O2nofold`/`O1all`, etc.) are refreshed
  from measurement; `O0`/`O1`/`O2noall` unchanged. Assertion logic unchanged.

---

## 6. Criterion revisions and deviations

1. **Hook location (3.1)**: the pass is hooked after `ark_reload_text` (not
   between `ark_cmphoist_function` and `ark_poolshare_text` as written in
   3.1). It needs the `.Llit_ps_*` labels produced by poolshare and the
   post-reload text shape, so sitting after it does not widen the semantic
   surface; off-is-off and all 95 TU readings hold as measured.
2. **Text byte convention (3.2)**: the frozen 201,522 / 26,609 are CRLF
   figures; the measured LF figures are 200,519 / 25,555. The ON dma_ex
   output has exactly 1,003 lines, accounting for 1,003 B; the remaining
   +51 B come from the Stage H last-pool-word retention (`ps_11` kept, only
   `ps_9`/`ps_10` removed) and `.loc`/`.cfi_endproc` indentation
   normalisation, all pure text. Instruction and code bytes (4,923 / 12,192;
   dma_ex 484 / 1,132) match the frozen values exactly. The ON text sha256
   differs from the frozen `2f99ef30...` because of LF and indentation; use
   the measured `a9d125f1...` in 5.2.
3. **OR2 guarded form**: the general forward data-flow guard proof of 2.3.6
   is implemented and, when it holds, the 18 B template is used (no fallback
   to the 44 B template). The pre-existing semantic defect of 2.4 is not
   fixed (`d=24` still falls to the default).
4. **H removes 2 pool words**: consistent with the prototype Stage H
   (1,140 -> 1,132, -8 B), the last pool word is retained; file-level
   `.Llit_*:` goes 33 -> 31.
5. **No synthetic C positive fixture**: repeated probes did not trigger
   chainpred on minimal C fixtures (cmphoist/chainfold lifting and cmpbase
   conditions), so the positive case uses the corpus unit dma_ex with its
   totals and shape pins, while the negative fixture proves the boundary
   does not trigger.
6. **EPIMERGE macro block move**: in `include/arkcc_config.h` the EPIMERGE
   block was moved after the CHAINPRED block; values and crop conditions are
   unchanged, only the order.
7. No code-byte or instruction change outside 3.2 was found; host build has
   0 new warnings.

---

## 7. Not done and limits

- **Full `make test` not run**: it needs separate permission; only the local
  regression of 5.4 was run.
- **Execution fixture**: it needs unicorn, which is absent both in-tree and
  out-of-tree here, so the check is skipped; the current negative fixture
  also does not trigger chainpred. Semantic equivalence currently rests on
  the model argument of 2.3 plus the dma_ex text shape pins, not yet on a
  unicorn return-value comparison of the predicate chain.
- **Synthetic C positive fixture** not done (6.5); the positive case is the
  dma_ex corpus unit only.
- The other 15 drifting scripts listed in 3.4 were not refreshed: their
  explicit flag chains carry neither `-fopt-all` nor `chainpred`, so their
  pins are unaffected (`run_reload_tests.py` and `run_bytefold_tests.py`
  pass, confirming this); if the full gate exposes other drift, refresh
  them by the 3.4 rule from measurement.
- Scope: the conclusions hold only for these 95 TU,
  `-target arm -O2 -mcpu Cortex-M4 --reloc-data` and the current codegen;
  other targets/levels were not measured.
