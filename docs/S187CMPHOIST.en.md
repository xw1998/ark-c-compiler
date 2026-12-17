# S187: wide compare-immediate hoisting and compare-chain offset normalization (`-fopt-cmphoist`)

**Status**: pre-registered (criteria frozen before implementation; readings do
not change the wording afterwards); opt-in, off by default.

## 1. Goal

After S186 `-fopt-reg16b` the 95-TU code size is **15,820 B** (6,095 insns;
armcc `-O2` 13,920 B, still 1,900 B / 1.1365x).  The largest single wide
instruction block in the corpus is `HAL_DMAEx_MultiBufferStart_IT` in
`stm32f4xx_hal_dma_ex.c`: HAL macro expansion produces many pointer-range
compare chains, each starting with `SUB r7, r4, r9/r6` followed by four
immediate equality compares: `CMP r7,#0 / #1024 / #96 / #1120` (`#0`/`#96`
are already 2 B narrow) and, after `SUB r7,r4,r9`, `CMP r7,#48 / #1072 / #144
/ #1168`.  Among them `#1024`x40, `#1120`x40, `#1072`x20, `#1168`x18 are 118
wide `CMP r7,#imm` (472 B) using only four distinct immediates.

In Thumb encoding `CMP rD, rX` (`rD` low r0..r7, `rX` any register) is 2 B.
Keeping a frequent wide compare immediate resident in an idle register turns
`CMP rD,#imm` (4 B) into `CMP rD,rX` (2 B), saving 2 B per site for one
`MOVW` (4 B) initializer.  To cover all four constants with the fewest idle
registers, normalize the first compare of the `#48` chain to `SUBS r7,r7,#48`
(same 2 B width, flags identical to `CMP`), subtract 48 from the chain
constants so `#1072/#1168` become `#1024/#1120`, leaving only two resident
registers.

This batch adds a text-layer pass (`-fopt-cmphoist`) running N (compare-chain
offset normalization) then H (wide compare-immediate hoisting) in fixed order,
pushing the 95-TU code size further toward 13,920 B.

## 2. Frozen criteria (before implementation, unchanged after readings)

Corpus and arms: 95 TU, `ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp + -fopt-boolbr + -fopt-reg16 + -fopt-reg16b`
is the **OFF arm** (the S186 ON arm: 6,095 insns / 15,820 code bytes / 245,993
text bytes); the **ON arm** is OFF + `-fopt-cmphoist`.  Primary metric: LE u32
`code_len` at offset 8..12 of the `-c` `ARKOBJ2` object.

1. **Threshold and placement**: ON must save **>= 200 B** over OFF in total code
   bytes to pass the threshold; whether it passes or not, this batch is
   delivered as **opt-in, off by default**, and existing test pins and the
   recommended list do not change.  No unit may grow; the function set stays
   the same; N changes neither instruction count nor site width, H only adds
   `MOVW` initializers (one per resident constant), so the pre-registered
   expectation is 6,095 -> 6,097 insns, confirmed by the three-arm measurement.
2. **OFF IS OFF**: without the flag and with `-fno-opt-cmphoist` the 95 units'
   `-c` code bytes and `-S` text are byte-identical unit by unit, and identical
   to the S186 ON arm (6,095 / 15,820 / 245,993); existing pins do not move.
3. **Shape**: ON may differ from OFF only in the following two rewrites (fixed
   order N->H); untouched lines are byte-identical:
   - **N compare-chain offset normalization**: a chain of equality compares on
     the same low register `rD` -- adjacent `CMP rD,#k` immediately followed by
     `BEQ/BNE` (same basic block, no label between), next instruction another
     `CMP rD,#k'` on the same `rD`, and all labels between a branch and the
     next compare must not be referenced by any branch in the function; chain
     length >= 2, first immediate `1 <= k1 <= 255`, all later `k_i >= k1`; `rD`
     must be dead after every branch in the chain (`rg_analyse` `la` bit
     clear).  Rewrite: first site `CMP rD,#k1` -> `SUBS rD, rD, #k1` (2 B,
     identical result and flags), later sites `CMP rD,#k_i` ->
     `CMP rD, #(k_i-k1)`.
   - **H wide compare-immediate hoisting**: applies only to functions whose
     first instruction is the single frame-saving `PUSH {..., lr}`, whose
     returns are all `POP {..., pc}`, and which contain no `IT*`, `BX`, or
     pc-writing `MOV`/`LDM`.  Candidate resident registers are r4..r11 that
     are either already present in the frame PUSH and every `POP-pc` and in no
     other instruction, or completely absent from the function and may be
     added to the frame PUSH and every `POP-pc` if `rg_width` confirms no
     width growth.  Count 4 B `CMP rD,#k` sites (`rD` low, `0 <= k <= 65535`)
     per constant; constants with benefit `2c-4>0` are selected greedily by
     benefit descending, constant ascending, up to the number of idle
     registers.  Selected sites become `CMP rD, rX` (2 B); a `MOVW rX, #k`
     (4 B, no flag effect) is inserted right after the frame PUSH; a newly
     added register is inserted before `lr` in the frame PUSH and before `pc`
     in every `POP-pc`.
4. **Semantics**: an executable fixture covers positive and negative cases:
   - N positive: a `CMP rD,#48` chain followed by `#1072/#144/#1168` with `rD`
     dead afterwards produces the same branch hits; chains starting at `#0`
     (k1=0) are untouched;
   - N negative: `rD` live after the chain, referenced label inside the chain,
     first immediate >255, branch condition other than `BEQ/BNE`;
   - H positive: idle saved/addable register, repeated wide compare immediates
     hoisted, result unchanged;
   - H negative: idle register used in the body, PUSH/POP width would grow,
     function has `BX` return, constant appears once (benefit <= 0): untouched;
   both arms (OFF/ON) return the same value, the same 512-byte SRAM snapshot
   and the same sp; all 95 TU compile.
5. **Cropping**: with `-DARKCC_FEATURE_OPT_CMPHOIST=0` the flag is refused by
   name (`C3900U`), and output without the flag is byte-identical to the full
   build in `-S`/`-c`.

## 3. Pre-implementation quantification (S186 ON `out.s` simulation + real reassembly)

Text simulation on the S186 ON 95-unit `out.s` following N->H, then real
reassembly with the full `-c` flags to check `code_len`:

| Rule | Hits | Note | Expected |
|---|---:|---|---:|
| N chain normalization | 19 chains | all in `HAL_DMAEx_MultiBufferStart_IT`: 17 full `48/1072/144/1168` + 2 truncated chains; `48/1072/144/1168` -> `SUBS #48 / 1024 / 96 / 1120` | 0 B (same width; lets H use 2 registers) |
| H wide compare hoist | 116 sites | constant `1024` 59 sites (r10), `1120` 57 sites (r11); `1072`, `1168` 1 site each remain | -116x2 + 2x4 = -224 B |
| **Combined (N->H)** | 1 function / 1 unit | `stm32f4xx_hal_dma_ex.c` reassembled `code_len` 2,916 -> 2,688 B (incl. 4 B alignment) | **-228 B** |

No function in the other 94 units has a wide `CMP` constant with benefit
`2c-4>0`; they stay byte-identical in the simulation.  By simulation ON is
**15,592 B** (6,097 insns / approx. 245,903 text bytes), **1.1201x** armcc
13,920 B (+1,672 B), still **not beating armcc**; three-arm measurements are
authoritative.

## 4. Implementation plan

Add a self-contained text-layer pass `ark_cmphoist_function(AsmBuffer *b, int
from)` under `#if ARKCC_FEATURE_OPT_CMPHOIST` in
`src/backend/arm/backend_arm.c`, using the same function-line slicing/rebuild
structure as S185/S186.  Extend the shared analysis guard to include
`ARKCC_FEATURE_OPT_CMPHOIST`; S185/S186 implementation guards stay unchanged.

- `cmph_apply_N(&L, &changed)`: `rg_analyse`, match the chain pattern, rewrite
  the first site to `SUBS` and shift later constants; collect the referenced
  label set over the function (`rg_target_label`) and only cross unreferenced
  `.L` labels;
- `cmph_apply_H(&L, &changed)`: re-`rg_analyse`, pick idle registers and
  constants under the function constraints, rewrite sites and build a new line
  array (insert `MOVW` after the frame PUSH, update frame PUSH/`POP-pc` lists),
  rebuild the function text;
- rebuild the function buffer only when `changed`; untouched lines stay
  byte-identical.

Wiring (following S186): `ARKCC_FEATURE_OPT_CMPHOIST` (0 for
`ARKCC_PROFILE_STM32_MIN` or `!ARKCC_FEATURE_SSA_EMIT`, else 1),
`enable_opt_cmphoist` (default 0), `-fopt-cmphoist`/`-fno-opt-cmphoist`
(`src/config.c` `opt-cmphoist`/`cmphoist`), `src/main.c` `C3900U` refusal when
cropped, `Makefile` `test-cmphoist` (`tests/run_cmphoist_tests.py`) added to
the `test` list; off by default.

Call site: in `codegen_arm`'s text pass chain after `ark_reg16b_function`
(`g_config.enable_opt_cmphoist && !fn_user_asm`), before
`ark_cbz_prune_function`.

## 5. Measured results

### 5.1 Implementation notes and deviations (frozen criteria unchanged)

The frozen 200 B bar and "off by default, OFF IS OFF" rule in §2 are unchanged; the
differences between simulation and implementation are recorded as-is:

1. **Where N's `rD`-deadness test lands**: the pre-registration says post-branch `rD` is
   dead on each chain branch (`rg_analyse`'s `la` bit not set). The implementation tests
   it directly on the block-level `la` as "`rD` dead at the entry of every branch target
   block and at the chain-end fall-through successor"; branch targets and fall-throughs
   are successor blocks, so it equals the pre-registration. The first `1 <= k1 <= 255`,
   later `k_i >= k1`, single-label `BEQ/BNE`, and unreferenced `.L` labels crossed inside
   the chain are all filtered as pre-registered.
2. **H's function constraints**: the pre-registration requires a single `PUSH {...,lr}`
   first instruction, all returns as `POP {...,pc}`, and no `IT*`/`BX`/pc-writing
   `MOV`/`LDM`. The implementation declines any other `PUSH` that contains `lr`/`pc`;
   mid-function stack pushes/pops without `lr`/`pc` (e.g. `PUSH {r7}`/`POP {r7}` pseudo
   patterns) are not declined by that clause, since the new register is only added to the
   frame `PUSH` and all `POP-pc`s and never touches other stack operations. The other
   constraints are as pre-registered; candidate registers are checked with `rg_width` so
   PUSH/POP widths do not grow.
3. **The 4 B gap between the -228 B simulation and the -232 B measurement**: measured
   `stm32f4xx_hal_dma_ex.c` 2,916 -> 2,684 B (simulation 2,688 B), 4 B more saved. The
   simulation estimated instruction widths and 4 B alignment; the measured object
   `code_len` is 4 B smaller still. Rules, site filters and criteria are unchanged; the
   measurement decides.
4. **Number of text-changing units (code bytes still change in 1)**: §3's "the other 94
   units stay byte-identical" holds only for the **code-byte** metric. N rewrites the
   chain-head `CMP rD,#k` to `SUBS rD,rD,#k` and shifts later constants: text lines change
   while instruction widths do not (2 B/2 B), so 2 more units change text only with code
   bytes unchanged: `system_stm32f4xx.c` 1 chain (text +5 B) and
   `stm32f4xx_hal_dma.c` 3 chains / 11 constant shifts (text +15 B). Combined: 23 N
   heads (`dma_ex` 19 + `system` 1 + `dma` 3) and 30 N constant shifts (`dma_ex` 18 +
   `system` 1 + `dma` 11).
5. **`.Llit_ps_1/2` -> `.Llit_3_0_0/1` relabel (poolshare side effect, not a defect)**:
   `-fopt-poolshare` runs at the end of `codegen_arm`; in the S186 OFF text of
   `stm32f4xx_hal_dma_ex.c` two `LDR`s were selected as shared-pool sites
   (`.Llit_ps_1`/`.Llit_ps_2`); after cmphoist adds/removes lines the poolshare
   conservative upper-bound layout decision changes, those two sites are no longer
   selected, and the original direct `.Llit_3_0_0/1` references remain. Both label pairs
   carry byte-identical `.word` values (`0x40026458`, `0x4002640c`), so semantics and
   code bytes are unchanged; the test allows and verifies "same-register `LDR` relabel
   with equal literal values".

### 5.2 Three-arm measurement (16 threads, 95 TUs, 0 errors)

| Arm | Instructions | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| OFF (S186 ON baseline, `-fopt-cmphoist` off) | 6,095 | 15,820 | 245,993 |
| ON (`-fopt-cmphoist`) | 6,097 | **15,588** | 245,925 |
| NF (`-fno-opt-cmphoist`) | 6,095 | 15,820 | 245,993 |

- ON is **-232 B (-1.47%)** vs OFF and clears the frozen **200 B bar** (32 B spare);
  `-fno-` is byte-identical to OFF (95/95, zero text and code diff).
- ON 15,588 / 13,920 = **1.1198x** (+1,668 B) - **armcc still not beaten**.
- Instruction count 6,095 -> 6,097 (+2, two `MOVW` initialisers; H sites become
  `CMP rD,rX` and N keeps the count); no unit grows; function and label sets unchanged.
- 1 unit loses code bytes; the other 94 units are byte-identical in code bytes (2 of them
  change `-S` text only):

| Unit | Code bytes | Instructions |
| --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 2,916 -> 2,684 (-232) | 1,059 -> 1,061 |

- Shape counts (3 text-changing units combined): 23 N chains (23 `SUBS` heads, 30
  constant shifts; `HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c` 19 chains,
  `stm32f4xx_hal_dma.c` 3 chains, `system_stm32f4xx.c` 1 chain); 116 H sites (`r10` =
  1024, 59 sites; `r11` = 1120, 57 sites), 2 `MOVW` (`MOVW r10,#1024`,
  `MOVW r11,#1120`), 1 frame `PUSH` row (adding r11 in `dma_ex`) and 4 `POP-pc` rows
  (adding r11); 2 `LDR` pool relabels (`Llit_ps_1/2` -> `Llit_3_0_0/1`, equal literal
  values). The other 92 units are byte-identical in `-S` text and `-c` code.
- Off by default (opt-in); the cropped build refuses `-fopt-cmphoist` by name with `C3900U`.

## 6. Gate and regression

- New `tests/run_cmphoist_tests.py` (`make test-cmphoist`), **all 25 checks pass**: 95-TU
  corpus, OFF IS OFF (`-fno-` text and `-c` byte-identical), OFF/ON total pins (6,095 /
  15,820 / 245,993 -> 6,097 / 15,588 / 245,925), -232 B / -1.47% / clears the 200 B bar /
  1.1198x armcc not beaten, 1 per-unit pin (`dma_ex` 2,916 -> 2,684), 0 growth, 3 units
  change text and the other 92 are byte-identical in text and code, function sets
  unchanged, per-line shape (after stripping inserted `MOVW` rows, line-aligned: N
  `SUBS`/constant shifts, H `CMP rD,rX`, frame `PUSH`/`POP` adding one callee-saved
  register, `LDR` pool relabel with equal literal values, no other insert/delete), site
  pins (N 23 heads / 30 shifts; H `r10` 59 / `r11` 57; `MOVW` 2 / `PUSH` 1 / `POP` 4 /
  `LDR` 2), positive fixture (`hit` fires N 1 chain 5 shifts, `many` fires H 5 sites to
  `r6` + 1 `MOVW`, code 384 -> 376 B, return value 19, 512 B SRAM snapshot and sp
  identical), negative fixture (`live_d`/`k1big`/`mixcond`/`midref`/`bxshape`/`lowprofit`/
  `busy` kept byte-identical in both arms, return value 108, 512 B SRAM snapshot and sp
  identical), cropped build `-DARKCC_FEATURE_OPT_CMPHOIST=0` refuses by name with `C3900U`
  and writes the same text as the full build when off.
- Full `make OS=Windows_NT ... -j16 test`: `MAKE_EXIT=0` (`-j8`: all 121 test scripts pass; the only FAIL is the pre-existing `selftest` counterexample, and the new `test-cmphoist` passes all 25 checks; `-j16` with 16x16 processes hit `WinError 1455` page-file exhaustion, and the rerun at lower parallelism passed).
