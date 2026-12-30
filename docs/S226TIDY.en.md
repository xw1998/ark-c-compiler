# S226: Local peephole cleanup, sixth batch (revised: R16 extension + R25 `.arkdata` address-pair pooling)

English | [中文](S226TIDY.md)

**Status**: This is a **size optimization batch** (2026-12-30, HEAD `0b99d23`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows S224 (ON 4,858 instructions / 12,004 code
bytes / 199,390 text bytes) and S225 (gate environment fix, no compiler
output change).

**This document is the revision.** The criteria committed as `0b99d23`
called a "three-instruction round-trip fold" R25; its 24 candidates came
from a crude `-S` text scan and a wrong `-O1` assembly investigation, and
it has **0 hits** in the real `-O2` corpus (measured on real 16/32-bit
widths from capstone disassembly of the `-c` objects). That rule and the
old criteria document were withdrawn before implementation; where the old
document conflicts with this one, this one wins. This revision re-investigates
on the real `-O2` corpus and keeps only two classes with measured hits and
a proof of semantics: the **R16 extension** (existing R16 gains a `UBFX`
producer and may look up to 3 same-block instructions between the producer
and the `MOV`), and the **redefined R25** (`.arkdata`-marked `MOVW`/`MOVT`
address pairs become `LDR` of an existing `.arkdataw` pool word plus an
`ADD`/`SUB` immediate difference). The frozen criteria in §3 are written
before any source change and committed/pushed separately; §5 / §6 / §7 are
filled in after implementation and local validation. No full `make test`
(needs separate approval), no file deletions.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md` /
   `docs/S222TIDY.md` / `docs/S224TIDY.md`, same `-I` list and macros
   `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pins (after S224 / S225): ON arm **4,858
   instructions / 12,004 code bytes / 199,390 text bytes**; OFF arm
   (`-O2` + the 82 explicit flags + `-fno-opt-tidy`) **4,923 / 12,192 /
   200,519**.
3. **Byte definition**: the LE u32 `code_len` at `ARKOBJ2` header offset
   8..12 of the `-c` object (includes literal pool words, excludes data
   sections); text is the `-S` output byte count.
4. **Instruction width definition (key to this batch)**: every candidate
   decision, saving and alignment absorption is based on the real 16/32-bit
   widths from sequential capstone disassembly of the `-c` objects, not on
   `-S` text reassembly or mnemonic-based estimates (`-S` text reassembled
   conservatively widens literal `LDR` and branches, and `ADD rD, rD, #imm`
   can be narrow or wide). Verified: for all 95 TUs the instruction byte
   length E satisfies `E % 4 == 0`; `.align 4` sits only right before the
   trailing literal pool (`pad = (4 - E % 4) % 4`,
   `code = E + pad + 4 * pool_words`). Removing d bytes (d even) changes
   the net size by `d` plus the `pad` delta: with `d = 2`, an original
   `pad = 2` becomes 0 and gives net −4 B; an original `pad = 0` becomes 2
   and gives net 0 B.
5. **Baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc
   12,004 B is 216 B below GCC (0.9823×).
6. **Boundary**: all conclusions hold only for these 95 TUs, these flags
   and the current codegen.

---

## 1. Goal (user instruction)

> "Withdraw R25, re-investigate on the real -O2 corpus and re-freeze the
> criteria (recommended) ... state the target byte count from the real
> hits of the new investigation; do not carry over 92 B."

**Hard goal**: 95 TU `-O2` code bytes strictly below S224's 12,004 B and
<= **11,984 B** (at least 20 B more saved); the §2 measurement expects
**11,980 B** (240 B below GCC 13.2.1, 0.9804×). Instructions are expected
to go 4,858 -> **4,851** (−7); text bytes are filled in from measurement.
If an individual candidate is skipped by a conservative check, the
deviation rules of §3.6 apply, but the total code must be strictly below
12,004 B.

---

## 2. Read-only investigation (facts fixed before the criteria, all on real `-O2`)

### 2.1 Method and corpus

- Each of the 95 TUs was compiled with `-S` and `-c`; the `.o` code section
  was disassembled sequentially with capstone and aligned one-to-one with
  the `-S` instruction lines (`rel`, `line`, `size`, `addr`, `mn`, `op`),
  giving a real-width map of 4,858 instructions and 12,004 code bytes
  (totals match the pins exactly). Every "bytes removable", "narrowable"
  and "alignment absorbed" decision is made on that map.
- Per TU, a CFG and register/flag liveness were built, and reachability was
  analyzed with all symbols defined by `.type NAME, %function`,
  `.global NAME` and `.thumb_func` as entries.

### 2.2 Confirmed zero-hit or void directions (negative results)

All of these were checked on the real `-O2` corpus and have **0 hits or 0
saving; this batch does not do them**, recorded here to avoid re-investigating:

1. **Original R25 three-instruction round-trip fold** (`MOV rT,rX`;
   `OP rT,rS`; `MOV rX,rT`): 0 hits (the old 24 sites came from the wrong
   investigation; they do not exist in real `-O2`).
2. **Global unreachable code**: CFG reachability from all `.type %function`
   / `.global` / `.thumb_func` entries finds **0 dead instructions**. The
   earlier "57 unreachable" count was a false positive from missing
   entries; there is no dead code to delete.
3. **`CMP rX,#-1` -> `CMN rX,#1`**: void. This backend has no 16-bit
   immediate form of `CMN` (the encoder documents that `CMN r0,#4` is
   always 32-bit), so the rewrite stays 4 B; the only corpus site
   `CMP r6,#4294967295` sits in a TU with trailing `pad = 0`, so even a
   2 B saving would be absorbed: net 0.
4. **Wide non-S ALU narrowed to the S form with dead flags**: 0 candidates
   (e.g. `ADD r7,r2,#1` in `-S` text is already a 2 B `ADDS` in `-c`).
5. **Branch simplifications**: no fallthrough `B`; no `Bcc` skipping a
   following `B`; `Bcc`+`B` and `B`->`B` are dual-far-target or same-width
   with no saving; the `Bcc`-over-one-instruction shapes are `CBZ`/`BNE`
   semantics and cannot be dropped.
6. **`MOV rD,rS` + single-use propagation**: 0 hits (all 40 targets are
   call arguments, return copies, `POP`/`BX`).
7. **Other local shapes**: only 1 adjacent duplicate instruction and it
   stays; no wide 3-operand ALU/shift with `rD==rS` low registers; no
   16-bit immediate `ORR/AND/BIC/EOR`; no 16-bit SP-relative `LDRB`; wide
   literal `LDR`s are either offset > 1020 or high target; literal pool
   dedup gives 0; dead `MOV` 0; dead pure instructions 0.
8. **`MOVW`/`MOVT` outside `.arkdata`**: single `MOVW`, same value twice
   (e.g. 8192×2, 500×2, 5000×2) pool to net 0 or worse; `.arkdatasymw`
   pairs are not candidates.
9. **`MOVS #0; CMP #0; BNE`** and other duplicate compares after joins
   need a global transformation and are not in this batch.

### 2.3 Candidate one: R16 extension (`UBFX` producer + 1–4 instruction gap)

Existing R16 (`tdy_rule_r16`) only handles an adjacent `OP ... rT` ;
`MOV rX,rT` (`rT` dead after the `MOV`), supporting `UXTB/UXTH/UDIV/LDR`
and commutative 2-operand ALU. The real `-O2` corpus has 5 hits that need
two extensions:

- **New `UBFX rT, rS, #l, #w` producer**: retarget the destination to `rX`
  (`UBFX rX, rS, #l, #w`), other operands unchanged. `UBFX` is a 32-bit
  encoding and the width does not change (still 4 B); deleting the 2 B
  `MOV` gives net −2 B. Semantics: the old sequence computes
  `rT = field(rS)` then `rX = rT`; the rewrite computes `rX = field(rS)`
  directly because `rS` is unmodified and `rT` is dead after the `MOV`.
- **Allow 1–4 instructions between producer and `MOV`** (the `MOV` is the
  2nd to 4th instruction after the producer, at most 3 in between): every
  intermediate instruction must be in the same basic block and be an
  ordinary data/memory instruction (`kind == 0`, not a branch, call or
  return); it must neither read nor write `rT` and neither read nor write
  `rX` (the rewrite writes `rX` earlier and no longer writes `rT`); no
  intermediate or `MOV` line may carry a referenced label; all involved
  lines must be unedited and not deleted by earlier rules; the producer
  line gets the same label/edit check; `rT` is dead after the `MOV` (as
  before, via `tdy_live_after2`).
- Real hits (each checked for liveness and context; 5 sites in 3 TUs):
  - `55_stm32f4xx_hal_rcc_ex.c:261-262`:
    `UBFX r3,r3,#28,#3` ; `MOV r1,r3` -> `UBFX r1,r3,#28,#3`.
  - `25_stm32f4xx_hal_flash.c:178,180`:
    `LDR r7,[r6,#12]` ; `LDRB r1,[r6,#8]` ; `MOV r0,r7` ->
    `LDR r0,[r6,#12]` (the middle `LDRB` touches neither `r0` nor `r7`;
    `r7` dead).
  - `54_stm32f4xx_hal_rcc.c:859,863`:
    `LDR r5,.Llit_ps_19` ; `LDR r4,[r6]` ; `UBFX r4,r4,#6,#9` ;
    `MOV r3,#0` ; `MOV r0,r5` -> `LDR r0,.Llit_ps_19` (the middle
    instructions touch neither `r0` nor `r5`; `r5` is dead on this path;
    the other path in the same function reads `r5` from an earlier
    `LDR r5` and is unaffected).
  - `54_stm32f4xx_hal_rcc.c:861,865`:
    `UBFX r4,r4,#6,#9` ... `MOV r2,r4` -> `UBFX r2,r4,#6,#9` (the middle
    `MOV r3,#0` / `MOV r0,r5` / `MOV r1,#0` touch neither `r2` nor `r4`;
    `r4` dead).
  - `54_stm32f4xx_hal_rcc.c:875,879`: the repeated same-shaped block
    `UBFX r4,r4,#6,#9` ... `MOV r2,r4` -> `UBFX r2,r4,#6,#9`.

  | TU | Hit lines | S224 insns / code | Net code delta |
  | --- | --- | --- | ---: |
  | `stm32f4xx_hal_rcc_ex.c` | 261-262 | 343 / 920 | −4 B (920 -> 916) |
  | `stm32f4xx_hal_flash.c` | 178,180 | 331 / 816 | −4 B (816 -> 812) |
  | `stm32f4xx_hal_rcc.c` | 859,863 / 861,865 / 875,879 | 719 / 1,828 | −8 B (1,828 -> 1,820) |

  Note: `rcc_ex` and `flash` each delete one 2 B instruction, changing
  `pad = 2` to 0, so net −4 B; `rcc` deletes three instructions (6 B),
  `pad = 2` to 0, so net −8 B. Total **−16 B / −5 instructions**.

### 2.4 Candidate two: R25 (redefined) `.arkdata` address pair -> `.arkdataw` pool `LDR` + immediate difference

- **Target shape** (whole-TU line pass, covering init stubs without
  `.cfi_startproc`): a `.arkdata` line followed by a `MOVW rD,#lo` line
  and a `MOVT rD,#hi` line (`rD` low register 0..7; parsed `lo`/`hi` form
  `T = (hi << 16) | lo`). This is the fixed pair emitted by `emit_mov_addr32`
  to materialize an `.arkdata` address.
- **Semantic basis (verified in linker source)**: under `--reloc-data`, the
  `.arkdata` `MOVW/MOVT` pair is relocation type 6 (`arm_patch_movw_movt`)
  and an `.arkdataw` pool word is type 16 (`ARM_RELOC_DATA_WORD`,
  `arm_patch_word32`); both add the **same** per-object data delta
  `g_ld_data_delta[obj]` in `ld_relocate_data`. So if an existing
  `.arkdataw` pool word with initial value `V` has `diff = T − V`,
  `|diff| <= 4095`, rewriting the pair to `LDR rD, .Llit_X` (loads
  `V + delta`, narrow 2 B) plus `ADD rD, rD, #diff` (or `SUB rD, rD,
  #abs(diff)` for negative `diff`; conservatively the 4 B non-S wide form
  to avoid touching flags) yields `T + delta` in both cases, equivalent to
  the original `MOVW/MOVT`. With `diff == 0` only the `LDR` remains and
  both original lines are deleted. The `.arkdata` marker line is removed
  after the rewrite; the rewritten objects still keep their other
  `.arkdataw`/`.arkdatasymw` pool words (both hit objects have other data
  relocation words), and the `--reloc-data` link path must confirm no
  `patched == 0`-style error in local regression.
- **Conservative conditions**: choose the existing `.arkdataw` pool word
  with the smallest `|diff|` (exact match first); the `LDR` must be the
  narrow 16-bit form (PC-relative offset recomputed on the post-rewrite
  layout, 4-byte aligned and in 0..1020); low target register; both the
  `-S` text and `-c` layout must be recomputed; do not touch `.arkdatasymw`,
  `.arkdata` symbol pairs, or other lines inside `.cfi` functions; do not
  touch lines outside the match.
- Real hits (only 2 `.arkdata` sites in the 95 TUs, both in init stubs
  without `.cfi`):

  | TU / lines | Original sequence | Target | Chosen pool word | diff | Rewrite | old end / pad | new end / pad | Net code |
  | --- | --- | --- | --- | ---: | --- | --- | --- | ---: |
  | `system_stm32f4xx.c:95-97` | `.arkdata`; `MOVW r1,#20`; `MOVT r1,#8192` | `0x20000014` | `.Llit_ps_6 = 0x20000004` (`.arkdataw`) | +16 | `LDR r1,.Llit_ps_6`; `ADD r1,r1,#16` | 170 / 2 | 168 / 0 | −4 B (208 -> 204) |
  | `stm32f4xx_hal.c:396-398` | `.arkdata`; `MOVW r1,#12`; `MOVT r1,#8192` | `0x2000000c` | `.Llit_ps_12 = 0x20000008` (`.arkdataw`) | +4 | `LDR r1,.Llit_ps_12`; `ADD r1,r1,#4` | 410 / 2 | 408 / 0 | −4 B (496 -> 492) |

  Both old `MOVW+MOVT` pairs are 8 B; `LDR` (2 B) + `ADD` (4 B) is 6 B,
  and trailing `pad` goes 2 -> 0, so each is net −4 B. Recomputing the
  layout gives `LDR` offsets 36 (`system`) and 68 (`hal`), 4-byte aligned
  and well below 1020. Total **−8 B / −2 instructions**.

### 2.5 Adjacent directions not included

- `19_dma:432/438` `LSL r0,r1; MOV r8,r0` targets high `r8`, so even a
  narrower producer yields no byte saving; `24_exti:321` is a 2-operand
  `LSRS` whose destination is its source, so the destination cannot be
  changed; all other `MOV`-adjacent sites are call arguments or return
  copies.
- The many remaining wide `ORR/AND/BIC/LDR/UBFX/MOVW` have no locally
  removable shape (see §2.2).

### 2.6 Expected totals (to be re-measured after implementation)

| TU | S224 insns / code | S226 expected insns / code | Δ insns / Δ code |
| --- | --- | --- | ---: |
| `stm32f4xx_hal_rcc.c` | 719 / 1,828 | 716 / 1,820 | −3 / −8 B |
| `stm32f4xx_hal_rcc_ex.c` | 343 / 920 | 342 / 916 | −1 / −4 B |
| `stm32f4xx_hal_flash.c` | 331 / 816 | 330 / 812 | −1 / −4 B |
| `system_stm32f4xx.c` | 73 / 208 | 72 / 204 | −1 / −4 B |
| `stm32f4xx_hal.c` | 184 / 496 | 183 / 492 | −1 / −4 B |
| Total | 4,858 / 12,004 | **4,851 / 11,980** | **−7 / −24 B** |

The other 90 TUs are expected to be byte-identical in `-c` object and `-S`
text.

---

## 3. Frozen criteria (fixed before implementation, not changed after measuring)

1. **Flags and integration**: **no new flags, no new switches**; both rules
   join the existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`) and still run in `ark_tidy_text`.
   - **R16 extension**: modify the existing `tdy_rule_r16` directly (keeping
     its slot in the per-function rule chain), add the `UBFX` producer
     branch and the search for the `MOV` up to the 4th instruction after
     the producer; functions with `IT` still only run R2/R6b and do not
     enter R16.
   - **R25 (redefined)**: add a whole-TU line rule (same layer as R19 /
     R5_stub: line scan over the whole TU, covering init stubs without
     `.cfi`), run in the global phase of `ark_tidy_text`, rewriting per
     the shape and conservative conditions of §2.4.
   - `-fno-opt-tidy` still guarantees **off-is-off**: byte-identical to the
     S224 OFF arm (4,923 / 12,192 / 200,519).
   - Only touch `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts, `docs/S226TIDY*.md` and the root `arkcc.exe`
     build output; do not change config/main/presets/`Makefile` flag tables.
2. **Hard readings (expected values; measured values must match this table,
   deviations per §3.6)**:
   - 95 TU `-O2` ON arm: expected **4,851 instructions / 11,980 code bytes
     / text filled in from measurement**; hard goal **code <= 11,984 B and
     strictly below 12,004 B**.
   - Only the 5 TUs in the §2.6 table change (up to ±4 B per unit from
     alignment or a conservative skip is allowed and must be recorded in
     §6); the other 90 TUs stay byte-identical in `-c` object and `-S` text.
   - Per-TU expectation (ON instructions / code bytes; baseline S224):

   | TU | S224 insns / code | S226 expected insns / code | Δ code |
   | --- | --- | --- | ---: |
   | `stm32f4xx_hal_rcc.c` | 719 / 1,828 | 716 / 1,820 | −8 B |
   | `stm32f4xx_hal_rcc_ex.c` | 343 / 920 | 342 / 916 | −4 B |
   | `stm32f4xx_hal_flash.c` | 331 / 816 | 330 / 812 | −4 B |
   | `system_stm32f4xx.c` | 73 / 208 | 72 / 204 | −4 B |
   | `stm32f4xx_hal.c` | 184 / 496 | 183 / 492 | −4 B |

   - Every transformation may only change lines in the §2.3 / §2.4 rule
     shapes; no instruction rewrites, register renumbering, pool word
     addition or new constants outside the rules.
3. **Semantics**: both rules apply the conservative checks of §2.3 / §2.4
   and decline when any fails; the R25 linker same-data-delta argument must
   be tested through the `--reloc-data` link path in local regression (see
   §3.5); do not change addresses, hardcode function names/offsets, disable
   other passes, or bend fixture expectations; do not fix existing semantic
   defects.
4. **Tests and pins**: refresh `tests/run_tidy_tests.py` from measurement:
   `ON_PIN`, `GOAL` (<= 11,984 B), `saved` (212 B), the changed-unit table
   (add ON tuples and sha256 for `stm32f4xx_hal.c` / `stm32f4xx_hal_flash.c`
   / `stm32f4xx_hal_rcc.c` / `stm32f4xx_hal_rcc_ex.c` / `system_stm32f4xx.c`),
   `SHAPE` (add R16 extension and R25 shapes) and the docstring header; the
   OFF pin must not change; assertion logic must not change. Add negative
   fixtures: R16 `UBFX` producer with `rT` live afterwards, intermediate
   reading/writing `rX` or `rT`, a branch in between, gap over 4
   instructions; R25 `diff > 4095`, no `.arkdataw` pool word, non-contiguous
   `.arkdata` pair, high register, `LDR` offset out of range; both arms must
   produce identical text and return value (executed when unicorn exists).
5. **Local regression (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`, plus local tests covering the
   `--reloc-data` link/relocation path (e.g. `tests/run_install_tests.py`
   and `tests/run_reloc*`, whichever exist in `tests/`); any other script
   that fails from the same transformation may only have its pinned values
   refreshed from measurement, never its assertion logic.
6. **Deviation rule**: if measurement differs from §3.2 expectations, only
   alignment absorption, a conservative skip, or a linker constraint
   dropping a site is acceptable; require total code strictly below
   12,004 B, only the 5 TUs of §3.2 changed, and honest deviation reporting
   with attribution in §6; do not go back and edit the §3.2 expectations.
7. **Build and worktree**: host build with 0 new warnings; existing
   uncommitted WIP files stay untouched (not committed, not reverted, not
   deleted); delete no files; no new branch; `git add` per file, never
   `git add -A`; docs expose no local paths.

---

## 4. Implementation plan

1. In the `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c`, modify
   `tdy_rule_r16`: add the `UBFX` producer branch (retarget `ops.v[0]` to
   `rx`); relax "adjacent" to a `MOV` search over `d = 1..4`, checking
   intermediates are plain non-control-flow instructions whose read/write
   masks do not touch `rT`/`rX`, all relevant labels are unreferenced, and
   lines are unedited/undeleted; keep `tdy_live_after2` and width checks.
2. Add `tdy_rule_r25`: whole-TU line scan for `.arkdata` + `MOVW rD,#lo` +
   `MOVT rD,#hi`, find forward pool `.word` lines marked `.arkdataw`, pick
   the minimal `|diff|`, recompute line positions so the `LDR` offset is in
   0..1020 and 4-aligned; use `tlf_set_line` to rewrite the `MOVW` line,
   the `MOVT` line and the `.arkdata` line (empty), marking `c->edited`;
   call it in the global phase of `ark_tidy_text`.
3. Host build -> re-measure ON/OFF over the 95 TUs (check per-TU predictions
   and alignment) -> refresh `tests/run_tidy_tests.py` pins/shapes/negative
   fixtures -> local regression (including the `--reloc-data` link path) ->
   fill in §5/§6/§7 -> commit per file, push -> report the size comparison
   (GCC 13.2.1 / armcc).

---

## 5. Implementation log and measured readings

### 5.1 Source changes

Only the `#if ARKCC_FEATURE_OPT_TIDY` section of
`src/backend/arm/backend_arm.c` changed; no new flag or switch (still
`-fopt-tidy`):

- **`tdy_rule_r16` (extended)**: adds a `UBFX` producer branch (retargets
  the destination to `rX`); relaxes the adjacent `MOV` to a search over
  `d = 1..4` (the `MOV` sits at the 1st..4th position after the producer,
  i.e. at most 3 intermediate instructions). Intermediate items must be
  plain data/memory instructions (`kind == 0`) in the same basic block,
  unedited, with unreferenced labels and read/write masks that touch
  neither `rT` nor `rX`; and all intermediates (including items already
  deleted by earlier R16/R17 folds, `del[k]`) must have pairwise disjoint
  read/write masks. The producer line's label is not required to be
  unreferenced (baseline R16 behaviour kept: e.g. `hal.c`'s
  `.Ltailfold_1` is a jump target, and the rewrite stays valid when
  entered there). `rT` dead after the consumer is checked with the local
  write-back-aware `tdy_r16_live_after`. Besides `MOV rX,rT`, the pre-R23
  form `UBFX rT,rS,#l,#w ; AND rX,rT,#imm` is also accepted (when the low
  `w` bits of `imm` are all set, the `AND` is a pure copy): the `UBFX`
  destination is retargeted to `rX`.
- **New `tdy_rule_r25` (whole-TU line pass)**: recognises `.arkdata` +
  `MOVW rD,#lo` + `MOVT rD,#hi` outside `.cfi` functions (`ln_fn < 0`,
  `rD` in `r0..r7`, only blank/`.loc`/`.file` lines between `MOVW` and
  `MOVT`), scans forward for `.Llit` pool `.word` lines tagged
  `.arkdataw` (type 16 only, never `.arkdatasymw`), and picks the smallest
  `|diff| <= 4095` (equal values first). It rewrites the `MOVW` line to
  `LDR rD,.Llit_X`, the `MOVT` line to `ADD rD,rD,#diff` /
  `SUB rD,rD,#|diff|` (empty when `diff == 0`), and clears the `.arkdata`
  line; it recomputes the layout with `tlf_cur_pos` and rolls back the
  whole group when the `LDR` PC-relative offset is outside 0..1020 or not
  4-byte aligned (none of the three lines is marked edited). It runs in
  the global phase of `ark_tidy_text`, order `r5_stub, r4, r25, r19`.

### 5.2 Measured 95-TU readings

`-target arm -O2 -mcpu Cortex-M4 --reloc-data`, same `-I` list and macros:

| Arm | Insns | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| OFF (`-O2` + 82 explicit + `-fno-opt-tidy`) | 4,923 | 12,192 | 200,519 |
| ON (`-O2`) | 4,853 | 11,984 | 199,310 |
| Delta (ON - OFF) | -70 | -208 B (-1.71%) | -1,209 |

- OFF is byte-identical to S224 (off-is-off holds). Against S224 ON
  (4,858 / 12,004 / 199,390) this batch gives **-5 insns / -20 code bytes
  / -80 text bytes**.
- The hard goal (code <= 11,984 B and strictly below 12,004 B) is **met
  exactly** (11,984 B); 236 B below GCC 13.2.1 (12,220 B, 0.9807x) and
  0.8609x of armcc 5.06u7 (13,920 B); 4 B above the 11,980 B expectation
  in section 1 (see section 6).

Per-TU readings (ON arm, baseline S224; only the five TUs of section 2.6
change, the other 90 TUs are byte-identical in `-c` code bytes and `-S`
text):

| TU | S224 insns / code | S226 actual insns / code | d insns / d code | Sec 2.6 expected | Cause |
| --- | --- | --- | ---: | ---: | --- |
| `stm32f4xx_hal_rcc.c` | 719 / 1,828 | 716 / 1,820 | -3 / -8 B | -8 B | R16 extension, 3 hits |
| `stm32f4xx_hal_rcc_ex.c` | 343 / 920 | 342 / 916 | -1 / -4 B | -4 B | R16 extension, 1 hit (`UBFX; AND` form) |
| `stm32f4xx_hal_flash.c` | 331 / 816 | 330 / 816 | -1 / 0 B | -4 B | R16 extension, 1 hit; 2 B absorbed by alignment |
| `system_stm32f4xx.c` | 73 / 208 | 73 / 204 | 0 / -4 B | -4 B | R25, 1 hit (2 insns -> 2 insns) |
| `stm32f4xx_hal.c` | 184 / 496 | 184 / 492 | 0 / -4 B | -4 B | R25, 1 hit (2 insns -> 2 insns) |
| Total | 4,858 / 12,004 | 4,853 / 11,984 | -5 / -20 B | -7 / -24 B | see section 6 |

Hit details (matching sections 2.3 / 2.4):

- R16 extension, 5 hits in 3 TUs: `rcc_ex` 1 hit
  (`UBFX r3,r3,#28,#3 ; AND r1,r3,#7` -> `UBFX r1,r3,#28,#3`);
  `flash` 1 hit (`LDR r7,[r6,#12] ; LDRB r1,[r6,#8] ; MOV r0,r7` ->
  `LDR r0,[r6,#12]`); `rcc` 3 hits (`LDR r5,.Llit_ps_19 ... MOV r0,r5`
  -> `LDR r0,.Llit_ps_19`, plus two `UBFX r4,r4,#6,#9 ... MOV r2,r4` ->
  `UBFX r2,r4,#6,#9`).
- R25, 2 hits in 2 TUs: `system_stm32f4xx.c` (`.arkdata`; `MOVW r1,#20`;
  `MOVT r1,#8192` -> `LDR r1,.Llit_ps_6` ; `ADD r1,r1,#16`, pool word
  `.Llit_ps_6 = 0x20000004`, diff +16) and `stm32f4xx_hal.c`
  (`.arkdata`; `MOVW r1,#12`; `MOVT r1,#8192` -> `LDR r1,.Llit_ps_12` ;
  `ADD r1,r1,#4`, pool word `.Llit_ps_12 = 0x20000008`, diff +4).
- Against the tidy-off arm (OFF), 15 TUs change `-S` text (`main.c` plus
  14 HAL TUs; `pwr_ex` changes text only, not code) and 14 TUs change code
  bytes; this is the cumulative effect of rules R1-R24 and this batch's
  R16 extension / R25.

### 5.3 Tests and negative fixtures

- `tests/run_tidy_tests.py` refreshed from measurements: `ON_PIN =
  (4853, 11984, 199310)`, `GOAL = 11984`, the 15-unit `CHANGED` table
  (off/on triples and ON text sha256; `stm32f4xx_hal.c` and
  `system_stm32f4xx.c` added), `SHAPE` (R16 extension and R25
  `UBFX`/`LDR .Llit_ps_*`/`ADD`/`.arkdata`/`MOVW`/`MOVT` counts), and the
  module docstring; assertion logic unchanged. All checks pass (including
  the cropped build 95 TU `-O2` equal to the OFF pin 4,923 / 12,192 /
  200,519).
- Negative fixtures (both arms, tidy off/on; per fixture: `-S` text and
  code bytes identical, function block untouched, unicorn return value /
  512 B snapshot / sp identical):
  - `NEG_FIXTURE` embeds `r25_far` (pool word is 4,100 / 4,104 away from
    the two absolute-address stubs, > 4,095: rejected) and six naked
    inline-assembly R16 negative functions: `r16_asm_tlive` (`rT` still
    live after `MOV`), `r16_asm_mreadt` / `r16_asm_mreadx` (an
    intermediate reads `rT` / `rX`), `r16_asm_mwritet` (an intermediate
    writes `rT`), `r16_asm_mbranch` (a branch in between),
    `r16_asm_far` (5 intermediates, above the limit of 3). The positive
    control `r16_asm_pos` is folded, proving each negative is rejected by
    its own guard.
  - `NEG_EXTRA_FIXTURES`: `neg_r25_nopool` (no `.arkdataw` pool word),
    `neg_r25_off` (`LDR` offset about 1,600 B > 1020), `neg_r25_shape`
    (address pair in high register `r8`; non-adjacent `MOVW`/`MOVT`).

### 5.4 Local regression (no full `make test`)

- `tests/run_tidy_tests.py` -> rc=0, all checks passed.
- `tests/run_o2preset_tests.py` -> rc=0, all checks passed; step 7 links
  the 95 ON / OFF objects plus the AEABI runtime into one image with
  `--reloc-data` (ON 23,928 B <= OFF 24,160 B), covering the type 6/16
  data relocations of the R25-rewritten objects.
- `tests/run_opreset_tests.py` -> rc=0, all checks passed.
- `tests/run_chainpred_tests.py` -> rc=0, all checks passed (cropped-arm
  `CROP_PIN` refreshed to 4,994 / 12,288 / 214,008).
- `tests/run_reload_tests.py` -> rc=0, all checks passed (2 pre-existing
  skips).
- `tests/run_install_tests.py --arkcc ./arkcc.exe` -> rc=0 (includes
  `--reloc-data` linking and emulator execution).
- `tests/run_linkage_tests.py` (rc=0; 1 pre-existing skip for missing
  external arm-none-eabi binutils), `tests/run_partiallink_tests.py`
  (rc=0), `tests/run_reloc_text_tests.py` (rc=0, all `--reloc-text`
  checks passed).
- Refreshed pins: `run_o2preset_tests.py` (ON 4,853/11,984/199,310;
  OFF 4,960/12,216/204,852; O2nofold 5,602/14,228/225,226; noinline1
  4,896/12,072/203,061; nodeadload 4,880/12,052/200,377; noreload
  4,890/12,064/200,034; `CHANGED` rows for flash and rcc; O2noall
  unchanged); `run_opreset_tests.py` (O2/O3 4,853/11,984/199,310;
  O2nofold 5,602/14,228/225,226; O1all 5,037/12,456/208,211;
  O0/O1/O2noall unchanged); `run_chainpred_tests.py` (`CROP_PIN` only).
  Only pins and comments changed; assertion logic unchanged.

---

## 6. Criteria revisions and deviations

These are the actual readings versus the section 2 / section 3
expectations, or implementation clarifications. Per section 3.6 they are
recorded here as-is; the frozen expectations are not rewritten:

1. **R25 keeps the instruction count (expected -1 insn per site, actual
   0)**: section 2.6 recorded `system` and `hal` as -1 insn each, but the
   rewrite is `MOVW`+`MOVT` (2 insns) -> `LDR`+`ADD` (still 2 insns);
   code bytes are still -4 B each (8 B -> 6 B and `pad` 2 -> 0). Total
   insns +2 (expected 4,851, actual 4,853).
2. **`flash` alignment absorption (expected -4 B, actual 0 B)**:
   after removing one 2 B `MOV`, `flash` had `pad = 0` before and
   `pad = 2` after; code bytes 816 -> 816 (insns 331 -> 330). Total code
   +4 B (expected 11,980, actual 11,984), still strictly below 12,004 B
   and within the hard cap of 11,984 B.
3. **`saved` figure**: section 3.4 wrote `saved (212 B)`; the measured
   OFF - ON difference is **208 B** (188 B at S224, net 20 B more this
   batch). The test pin is refreshed to the measured 208.
4. **`rcc_ex` hit form**: section 2.3 recorded `UBFX r3,r3,#28,#3 ;
   MOV r1,r3`; real `-O2` has the pre-R23 form `UBFX r3,r3,#28,#3 ;
   AND r1,r3,#7` there (`AND` low 3 bits all set, a pure copy). The
   implementation accepts both `MOV rX,rT` and `AND rX,rT,#imm` with the
   low `w` bits all set; the rewrite equals section 2.3:
   `UBFX r1,r3,#28,#3`.
5. **Deleted intermediates**: an intermediate position may hold an item
   already deleted by an earlier R16/R17 fold (`del[k]`), provided the
   read/write masks of those items are pairwise disjoint and disjoint
   from the current `rT`/`rX`, producer and consumer. This relaxes
   section 2.3's "intermediate is a plain data/memory instruction" (a
   deleted item has no separate code) for adjacent `rcc` folds sharing an
   intermediate; otherwise the fold is conservatively skipped.
6. **Producer line label**: section 2.3 required a label check on the
   producer line; the implementation keeps baseline R16 (the producer
   line label is not required to be unreferenced, e.g. `hal.c`'s
   `.Ltailfold_1` is a jump target and entry semantics still hold);
   consumer and intermediate lines still require unreferenced labels. The
   six `r16_asm_*` fixtures cover the guards that are actually enforced.
7. **Intermediate-distance wording**: section 2.3 wrote "1-4 plain
   instructions in between (... at most 3 intermediate instructions)",
   which is inconsistent; the implementation matches section 3.1: the
   `MOV` is at the 1st to 4th position after the producer, at most 3
   intermediates (0 allowed).
8. **Negative-fixture reachability**: the four R25 negative shapes cannot
   all be built in one C fixture, so besides `r25_far` embedded in
   `NEG_FIXTURE` (`diff > 4095`), three separate small fixtures in
   `NEG_EXTRA_FIXTURES` cover no pool word, `LDR` offset over range, and
   high-register / non-adjacent pair; the R16 negatives are synthesised
   with naked inline assembly (so the backend does not delete dead
   instructions early and R24 and other rules do not disturb them), with
   the positive control `r16_asm_pos`.
9. **Linker path measured**: the shared data-delta argument of section
   2.4 is covered by `run_o2preset_tests.py` step 7 (95 TU ON/OFF objects
   + AEABI linked into one image with `--reloc-data`, ON 23,928 B <= OFF
   24,160 B) and by `run_install_tests.py` (`--reloc-data` link plus
   emulator run); both pass with no `patched == 0` style relocation
   failure.

The remaining negative conclusions of section 2 and the other criteria of
section 3 hold (no new flag, off-is-off OFF pin unchanged, no
out-of-rule rewrite, no file deletion, per-file `git add`, no local
paths in documents).

---

## 7. Not done and limitations

1. **Full `make test` not run** (requires separate approval per
   convention); only the local gates and the link/relocation regressions
   listed in section 5.4 were run.
2. **Scope**: all readings hold only for these 95 TUs, this `-I`/macro
   set, `-target arm -O2/-O3 -mcpu Cortex-M4 --reloc-data` and the
   current codegen; `-O1`, other MCUs/architectures (RV32 etc.) and
   cropped-build combinations were not re-measured.
3. **R25 coverage**: only `.arkdata` address pairs outside `.cfi`
   functions with only blank/`.loc`/`.file` lines between `MOVW` and
   `MOVT`, using forward `.arkdataw` type 16 pool words; in-function
   pairs, `.arkdatasymw` and offsets beyond 1020 / not 4-aligned are
   conservatively skipped.
4. **Conservative boundaries of the R16 extension**: functions with `IT`
   still run only R2/R6b and skip R16; intermediate and `MOV` legality is
   judged conservatively from the basic block and register read/write
   masks with no memory alias analysis; `rT` dead after the consumer is
   decided by local liveness.
5. **Distance to target**: the measured 11,984 B sits exactly at the hard
   cap, 4 B above the 11,980 B expectation in section 1 (section 6 items
   1 and 2); 236 B below GCC 13.2.1 (0.9807x).
6. **No pre-existing semantic defect changed, no file deleted**; the
   `arkcc.exe` build artifact is not committed per convention; existing
   uncommitted WIP is untouched.
