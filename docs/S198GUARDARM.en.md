# S198: Guard-arm folding -- always-taken guard folding and shared-arm branch inversion (`-fopt-guardarm`)

**Status**: pre-registered (criteria frozen before implementation; not
changed after reading the numbers); opt-in, off by default.

## 1. Goal

After S197 `-fopt-guardfold`, the 95 STM32F4 HAL TUs are at **13,324 B** of
code (5,335 instructions / 231,033 text chars; armcc `-O2` baseline 13,920 B,
596 B below armcc). Per the user's instruction this batch **keeps pushing
down from 13,324 B**, using a channel not used by S188-S197: **always-taken
guard folding**, implemented as a new TU-level text pass
`ark_guardarm_text` ("guard-arm folding"), called once at the end of the
`codegen_arm` text chain after `ark_guardfold_text`, enabled by the single
flag `-fopt-guardarm`.

### 1.0 Motivation (S197 ON 95 TU measurements)

S197's guardfold only deletes `BEQ`/`CBZ` whose equality is provably
impossible (paths that can never hit). After it, `HAL_DMAEx_MultiBufferStart_IT`
in `stm32f4xx_hal_dma_ex.c` still contains the opposite kind of waste: the
guard interval excludes `r7 == 1120`, so the final `CMP r7, r11; BNE .Ltgt`
(`r11 = 1120`) is an **always-taken guard** -- the condition always holds and
the branch always jumps -- yet its fall-through arm is real, never-reachable
code (mostly `LDR/MOV; B ...` back to the target block, or an arm shared
with an earlier `BEQ`). In the shared-arm shape, the earlier `BEQ .Lcf` and
this always-taken `BNE` point to the same target block, forming a
`CMP; BEQ shared-arm; CMP; BNE same-target` pattern that can be inverted.
S197 had no "always true" direction, so these always-taken guards,
unreachable fall-through arms and invertible shared arms were never folded.

This pass reuses S197's CFG forward must-constant + unsigned interval +
affine dataflow and the exact flags state, proves `BNE`/`CBNZ` always taken
from "equality impossible", and folds in three rules: R1 dead-arm fold,
R2 shared-arm branch inversion, R3 always-taken guard to unconditional
branch. Up to 3 fixed-point iterations (each re-running the dataflow) reach
the fixed point. On the 95 TUs only `stm32f4xx_hal_dma_ex.c` hits; the
other 94 units stay byte-identical.

### 1.1 Shared analysis model

- **Function boundaries and items**: reuses the S195 `tf_*` framework
  (`tf_parse_func` -> `TfItems`; `TfAn` blocks / label map / succ). Unknown
  mnemonics or malformed IT blocks leave the whole function unchanged.
  `ITBLOCK` is opaque: its transfer clears the whole state and never folds.
- **Blocks and CFG**: `tf_an_build`. Each successor edge of a conditional
  branch or `CBZ/CBNZ` is classified as taken (target label) or fallthrough
  (next block); `preds[]` counts each block's incoming edges (including
  fallthrough edges).
- **State domain (block IN/OUT, same as S197)**: `const[16]` (must
  constants), `bounds[16]` (unsigned intervals `[lo, hi]`), `aff[16]`
  (`(root, delta)` affine), `flags` (`none` / `('cmp', reg, K)` /
  `('zero', reg)`); entry state empty, unreachable blocks never folded,
  forward worklist iterated to a fixed point.
- **Exact flags model (S197 fix kept)**: the text printer spells the 16-bit
  flag-setting forms (`SUBS`, `ADDS`, `MOVS`, `LSLS`, `ADCS`, ...) without
  the S: `SUB`/`ADD`/`MOV` and so on; this pass mirrors the encoder rules
  via `gf_addsub_sform` / `gf_insn_kills_flags` so `flags` matches the real
  encoding (32-bit spellings `ADD.W`/`AND.W`/`MOVW`/`ADDW` do not touch
  flags; 16-bit `ADD/SUB/MOV` immediate forms do set flags).
- **Equality possibility** `eq_possible(state, reg, target)` (same as S197):
  must-constant decides directly; `target ∉ bounds` is impossible; with
  affine `(root, delta)`, `(target − delta) mod 2^32 ∉ bounds(root)` is
  impossible; otherwise possible.
- **Path-level flag-dead analysis (CFG aware)** `gf_flags_dead_at(T, G, bi,
  kstart, depth)` (recursing into `gf_flags_dead_blk`):
  - scan instructions in order: a flag writer (pure `CMP/CMN/TST/TEQ` or an
    S-suffixed flag-writing instruction) -> dead (1); a conditional branch
    reads flags -> 0; a terminator (`B/CBZ/CBNZ/POP pc`) -> all CFG
    successors must be dead (`depth < 8`; no successor = return = dead 1);
    a non-flag instruction in `gf_nf_safe_list` -> continue (at most 24,
    otherwise 0); any other instruction -> 0;
  - block ends without a terminator -> fall into the next block with
    instructions; `depth >= 8` conservatively returns 0.
- **Fixed-point iteration**: `ark_guardarm_once` returns whether anything
  changed; `ark_guardarm_text` loops at most 3 times until
  `!ark_guardarm_once(b)` (currently the `BNE` produced by R2 is "possibly
  equal", not always taken, so a second round makes no further rewrite).

### 1.2 Rules (single family: always-taken guard folding)

At a block-tail `BNE` / `CBNZ`, when the current `flags` prove the branch
condition always holds (`BNE`: `flags = ('cmp', r, K)` and
`eq_possible(r, K)` false, or `flags = ('zero', r)` and `eq_possible(r, 0)`
false; `CBNZ rD, .L`: `eq_possible(rD, 0)` false), try in order:

1. **R1 dead-arm fold**: the fall-through block `ft` exists, `preds[ft] == 1`
   (only this guard enters it), the next block with instructions after `ft`
   is exactly the guard target `tgt` (`tgt == ft + 1`), and no label in `ft`
   is referenced: delete the guard line and all lines of `ft`. For `BNE`,
   if the nearest flag-writing item in the block is a pure `CMP` and flags
   are dead at the first instruction of `tgt` on every path
   (`gf_flags_dead_from`) -> also delete that `CMP`.
2. **R2 shared-arm branch inversion**: the guard is `BNE`; its block holds
   exactly 2 instructions (pure `CMP` + `BNE`) and `preds[bi] == 1`;
   `preds[ft] == 2`; the previous block with instructions `pa` ends with
   `BEQ` or `CBZ` whose fallthrough is the guard block and whose taken
   target is `ft`; no label in the guard block is referenced. Rewrite `pa`'s
   `BEQ` to `BNE tgtlab` (target becomes the guard's taken target), or its
   `CBZ` to `CBNZ` (keeping the register operand, target `tgtlab`); delete
   the guard block's pure `CMP` line and `BNE` line.
3. **R3 always-taken guard to unconditional branch**: when R1/R2 do not
   apply, if the `BNE` is immediately preceded by a pure `CMP` and flags
   are dead at the first instruction of the target block on every path ->
   rewrite `BNE` to `B` with the same target, delete the `CMP` line.

**Safety boundary**: only when `flags` are fully tracked and `eq_possible`
has evidence (constant / interval / affine difference from an interval
root); R1/R2 require no referenced labels and never delete or rename a
label; no line is inserted; no non-branch instruction other than `CMP` is
rewritten; unmatched lines stay byte-identical; the function set and label
set are unchanged; at most 3 fixed-point iterations.

**Not duplicate of S188-S197**: S197 guardfold only deletes impossible
`BEQ`/`CBZ`; these rules handle the opposite direction -- always-true
`BNE`/`CBNZ` guards, deleting unreachable fall-through arms, inverting
shared-arm `BEQ`/`CBZ`, turning always-taken guards into `B` with the pure
`CMP` deleted in pairs. No path that may still execute is removed.

## 2. Frozen criteria (before implementation; not changed after reading)

Corpus and arms: 95 TUs on the full S197 ON flag set (`COMBO + -fopt-poolshare
-fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold
-fopt-slimfold -fopt-deepfold -fopt-dupfold -fopt-thinfold -fopt-microfold
-fopt-guardfold`) are the **OFF arm** (5,335 instructions / 13,324 code bytes
/ 231,033 text chars; pinned after the S197 exact flags model fix, code bytes
unchanged); the **ON arm** = OFF + `-fopt-guardarm`. Primary metric is the LE
u32 `code_len` at offset 8..12 of the `-c` object `ARKOBJ2`.

1. **Bar and position**: ON must save **>= 200 B** of total 95-TU code bytes
   against OFF to pass the bar; either way it ships **opt-in, off by default**,
   without changing existing test pins or recommended config lists. No unit
   grows in code bytes; the **function set is unchanged**; the **existing
   label set is unchanged**; ON instruction count must not exceed OFF.
   Pre-registered expectation: 13,324 -> about **13,136 B** (text-layer
   measured **-188 B**, 1.411%), 5,335 -> about **5,242** instructions (-93),
   text 231,033 -> about **229,107** chars (-1,926); 13,136 / 13,920 =
   **0.94368x** (RATIO 9437), **784 B below armcc 13,920 B**. **If the
   measurement is < 200 B the miss is reported as-is without relaxing the
   bar**; any difference from the pre-registration is back-filled and
   explained.
2. **OFF IS OFF**: without the flag and with `-fno-opt-guardarm`, all 95
   units' `-c` code bytes and `-S` text are byte-identical per unit and equal
   to the corrected S197 ON arm pin (5,335 / 13,324 / 231,033); without the
   flag S197's pins stay (at the corrected values).
3. **Shape**: ON vs OFF `-S` text changes may only be: deleted lines (guard
   `BNE`, paired pure `CMP`, R1 dead fall-through block instruction lines
   including their `B/LDR/MOV`), and three rewrites -- `BEQ->BNE` (target
   becomes the guard target), `CBZ->CBNZ` (same register, target becomes the
   guard target), `BNE->B` (same target, with the adjacent pure `CMP`
   deleted); no inserted lines; no label, directive or function deleted or
   renamed; unmatched lines byte-identical.
4. **Semantics**: executable fixtures cover positives and key negatives
   (both arms return the same value, 512-byte SRAM snapshot and sp; ON code
   never larger; all 95 TUs compile):
   - positive: R1 always-taken guard + exclusive dead fall-through arm
     deleted; R2 shared-arm `BEQ`/`CBZ` inverted to `BNE`/`CBNZ`; R3
     always-taken `BNE` lowered to `B`;
   - negative: comparisons inside the guard interval (guard not always
     true) are kept; no bounds -> no fold; signed guards conservatively not
     folded; `IT` blocks not folded; `CMP` not deleted when the target
     block's first instruction reads flags; dead fall-through block with a
     referenced label is conservatively kept.
5. **Crop**: with `-DARKCC_FEATURE_OPT_GUARDARM=0`, `-fopt-guardarm` is
   refused by name (`C3900U`) and `-fno-opt-guardarm` is still accepted;
   the cropped build without the flag matches the full build's `-S`/`-c`
   byte-for-byte.

## 3. Pre-implementation measurement (S197 ON 95 TU texts + rule rewrite, re-assembled)

On the S197 ON 95 TU texts the rules of §1.1/§1.2 were applied (measured with
the C working copy, same flags as the OFF arm), re-assembled with the full
assemble flags and `ARKOBJ2` `code_len` read; 95/95 assemblies succeeded. The
baseline sum equals **13,324 B** exactly (byte-identical to the corrected
S197 pin):

| Rule | Hits | Net deleted lines | Notes |
|---|---:|---:|---|
| R1 dead-arm fold | 3 | 12 | 3 `CMP+BNE+dead arm` blocks (2x `LDR;B`, 1x `MOV;B`) |
| R2 shared-arm (`BEQ->BNE`) | 35 | 70 | each deletes `CMP+BNE` (2 lines) |
| R2 shared-arm (`CBZ->CBNZ`) | 4 | 8 | each deletes `CMP+BNE` (2 lines) |
| R3 always-taken guard to `B` | 3 | 3 | `CMP+BNE` (2 lines) replaced by one `B` |
| **Total (re-assembled)** | **45** | **93** | 1 unit down, 94 unchanged, 0 grown |

- 93 instructions (mostly 16-bit: pure `CMP r7, r11`, `BNE`/`BEQ`/`CBZ`/`B`,
  `LDR`, `MOV`; only an occasional 32-bit `CMP r7, #1168`) nominally 2 B each
  = 186 B; re-assembled measured saving **188 B** (2 B from `.align` /
  literal-pool backfill); final 95-TU code bytes 13,324 -> **13,136 B**
  (-188 B).
- Instructions and text: `-S` instruction count 5,335 -> **5,242** (-93);
  text chars 231,033 -> **229,107** (-1,926); no unit grows.
- Per-unit code bytes (OFF->ON): `stm32f4xx_hal_dma_ex.c` 1,804->1,616
  (-188); text 43,000 -> 41,074 chars (off sha256 `7b81778b78d4860e69b1e3ab
  805d27a62ef068448c05cb4ddab045b1db8ec76c`, on sha256 `db1b30c0c8c73629102412
  e29bac30404e59ff5eb4127a7c2136bc9a812e8351`); the other 94 units stay
  byte-identical.
- Pre-registered expectation: 13,324 -> about **13,136 B**: -188 B (-1.411%),
  **12 B short of the 200 B bar** (if the final reading remains 188 B the
  miss is reported as-is without relaxing the bar); 13,136 / 13,920 =
  **0.94368x** (RATIO 9437), **784 B below armcc**.
- Debug-instrumented MISS census (`ARKCC_GA_DBG`, `dma_ex` single unit): the
  2 remaining `BNE` sites are always taken but flags are not dead at the
  target block's first instruction (`fdead=0`), so deleting `CMP` is illegal
  and rewriting to `B` saves no bytes; conservatively left alone.
- Risks and conservatism: unknown mnemonics / malformed IT -> skipped;
  `ITBLOCK` clears state; `BL/BLX` kill caller-saved and flags; signed
  conditions not folded; `flags` none not folded; path-level flag-dead depth
  limit 8, straight-line safe-instruction limit 24; block without terminator
  recurses into next block; no successor treated as return = dead; R1/R2
  require no referenced labels and exact `preds`; only 3 fixed-point rounds.

## 4. Implementation plan

In `src/backend/arm/backend_arm.c`, reusing the S195/S196/S197 `tf_*` /
`GfState` text framework:

- Extend the shared framework macro guard to include
  `ARKCC_FEATURE_OPT_GUARDARM`; `ark_guardfold_text` and
  `ark_guardarm_text` and their call sites each stay guarded by their own
  macro.
- Add a `#if ARKCC_FEATURE_OPT_GUARDARM` section: `ark_guardarm_once(AsmBuffer
  *b)` (returns whether anything changed) and the fixed-point wrapper
  `ark_guardarm_text(AsmBuffer *b)` (at most 3 rounds), reusing `GfState`,
  `gf_eq_possible`, `gf_block_succ`, `gf_pred_block`, plus the CFG-aware
  `gf_flags_dead_at` / `gf_flags_dead_blk` / `gf_flags_dead_from`
  (path-level flag-dead, replacing S197's straight-line version),
  `gf_rewrite_br` and `gf_nf_safe_list`. Call once at the end of the
  `codegen_arm` text chain after `ark_guardfold_text` (only
  `g_config.enable_opt_guardarm && buf.len > 0`); forward declaration as in
  S197.
- Config wiring (following the S197 template): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_GUARDARM` (0 when `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_GUARDFOLD`, else 1);
  `include/config.h` adds `enable_opt_guardarm` (default 0); `src/config.c`
  defaults off, parses `-fopt-guardarm`/`-fno-opt-guardarm`/`guardarm`,
  logs it; `src/main.c` refuses `-fopt-guardarm` by name with `C3900U` in a
  cropped build (`!ARKCC_FEATURE_OPT_GUARDARM`) while accepting
  `-fno-opt-guardarm`; `Makefile` adds a `test-guardarm` target calling
  `tests/run_guardarm_tests.py` and includes it in `test`.
- Test `tests/run_guardarm_tests.py`: modeled on `run_guardfold_tests.py` --
  OFF IS OFF 95-unit pin (5,335 / 13,324 / 231,033), ON total pin (5,242 /
  13,136 / 229,107), honest >=200 B bar and armcc ratio assertions, per-unit
  code pin and no-growth, function/label sets unchanged, line-level shape
  classification (deletions + `BEQ->BNE`/`CBZ->CBNZ`/`BNE->B` or `CMP+BNE->B`
  rewrites), positive/negative fixtures executed, cropped build `C3900U` and
  no-flag equality.
- S197 sync: `tests/run_guardfold_tests.py` updated to the corrected pins
  (OFF 5,533 / 13,708 / 235,017, ON 5,335 / 13,324 / 231,033);
  `docs/S197GUARDFOLD.md`/`.en.md` gain the exact flags model fix note and
  measured pins.
- Assembler side: no assembler changes; rules only delete lines and rewrite
  branches.

## 5. Measured results (back-filled after implementation; §2 not changed)

The C implementation of this batch (`ark_guardarm_text`, `src/backend/arm/backend_arm.c`) was measured on the 95 TUs under the frozen §2 criteria, matching the §2/§3 expectations:

- **Three-arm totals (instructions / code bytes / text chars)**:
  - OFF arm (full S197 ON flags): **5,335 / 13,324 / 231,033**
  - `-fno-opt-guardarm`: **byte-identical per unit** to OFF (OFF IS OFF passes)
  - ON (`+ -fopt-guardarm`): **5,242 / 13,136 / 229,107**
- **Gain**: code bytes **-188 B (-1.411%)**, instructions **-93**, text chars **-1,926**; 13,136 / 13,920 = **0.94368x** (RATIO 9437), **784 B below armcc 13,920 B**.
- **Admission bar (stated honestly)**: -188 B is **12 B short of the frozen 200 B bar and does not clear it**; per §2 the bar is not relaxed and nothing is padded, the switch ships opt-in, off by default, and is not added to the recommended list.
- **Per unit**: only `stm32f4xx_hal_dma_ex.c` changes, code **1,804 -> 1,616 B (-188)**, text **43,000 -> 41,074 chars** (off sha256 `7b81778b78d4860e69b1e3ab805d27a62ef068448c05cb4ddab045b1db8ec76c`, on sha256 `db1b30c0c8c73629102412e29bac30404e59ff5eb4127a7c2136bc9a812e8351`); the other 94 units are byte-identical in `-c` code and `-S` text; no unit grows; function sets, label sets and instruction-count direction (not increased) hold for all 95 units.
- **Shape (sequence-diff classifier per §2.3)**: `del:CMP` 45 (42 deleted lines + 3 R3 fold CMPs), `del:BNE` 42, `del:LDR` 2, `del:B` 3, `del:MOV` 1, `rew:BEQ->BNE` 35, `rew:CBZ->CBNZ` 4, `rew:BNE->B` 3; nothing inserted, no label/directive/function removed or renamed, 93 net lines deleted.
- **Test `tests/run_guardarm_tests.py`**: all checks passed (`all checks passed (3 skipped)`):
  - R1 positive: dead arm and its paired `CMP+BNE`, 4 lines deleted (code 188 -> 180 B);
  - R1 labelled-fallthrough positive: same dead-arm fold with identical label sets on both arms (label lines kept);
  - R2+R3 positive: 2x `BEQ->BNE` shared-arm reversals + 1x `CMP+BNE->B` fold (code 328 -> 316 B);
  - R3 positive (`BEQ_POS_FIXTURE` shape): 3x `CMP+BNE->B` (code 324 -> 320 B);
  - 4 negatives (`rangeneg` / `noguard` / `signedneg` / `cbzpos`): text byte-identical after adding `-fopt-guardarm`; all positives and negatives return the same value, 512 B SRAM snapshot and sp on both arms, and ON code never grows;
  - 3 explicit skips (natural-C pipeline shape gaps, all covered by the corpus pins): R2 `CBZ->CBNZ` fixture, always-taken `CBNZ` fixture, dead arm kept when the fallthrough starts with a flag reader.
- **Fixes and notes during implementation**:
  - **S197 exact flag-setting model fix** (synced to `docs/S197GUARDFOLD.md`/`.en.md` and `tests/run_guardfold_tests.py`): 16-bit abbreviated `ADD/SUB/MOV` etc. actually set flags while `.W` forms do not; the guardfold pins are updated to 5,335 / 13,324 / 231,033 (108 BEQ / 79 CMP / 11 CBZ).
  - **R1 label boundary tightened**: R1 dead-arm folding requires that the fallthrough block `ft` carries no label item at all (otherwise it gives up), so the existing label set never changes; corpus hits are unchanged (measured pins and shape unchanged).
  - 2 debug MISS `BNE` sites stay conservative because flags are not dead at the start of the target block.

## 6. Gate and regression (back-filled after implementation)

- **Build**: full `arkcc.exe` build `EXIT=0`; the new `ARKCC_FEATURE_OPT_GUARDARM` section (`src/backend/arm/backend_arm.c`) adds **0 new warnings**; `-DARKCC_FEATURE_OPT_GUARDFOLD=0` syntax check passes (GUARDARM follows GUARDFOLD to 0 automatically).
- **Unit tests**: `tests/run_guardarm_tests.py` all checks passed (`all checks passed (3 skipped)`, `EXIT=0`); `tests/run_guardfold_tests.py` all checks passed after the S197 exact flag model fix (`all checks passed (2 skipped)`, `EXIT=0`); wired into the `Makefile` `test` list as `test-guardarm` after `test-guardfold`.
- **Cropped build**: with `-DARKCC_FEATURE_OPT_GUARDARM=0`, `-fopt-guardarm` is refused by name with `C3900U`, `-fno-opt-guardarm` is still accepted, and the no-flag `-S` text and `-c` object match the full build byte for byte.
- **Full `make test`**: `MAKE_EXIT=0`; all **134** targets in the `test` list (129 Python test scripts + 5 compile smoke targets) pass (`run_guardarm_tests.py` runs at the end, `all checks passed (3 skipped)`). The single `FAIL selftest ...` line is the soft-float comparator self-check (followed by `self check: comparator rejects a wrong answer (ok)`).
- **Untouched work**: the 11 modified test files and untracked build directories in the work tree are pre-existing WIP; this batch neither staged nor modified them.
