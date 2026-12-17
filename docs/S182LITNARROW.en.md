# S182: Narrow literal-pool loads (`-fopt-litnarrow`)

**Status**: implemented, off by default (opt-in), gated; 95-TU code bytes drop from **17,256 B
to 16,672 B** (**-584 B, -3.38%**), still **1.1977x** armcc's 13,920 B; armcc is not beaten.

## 1. Frozen criteria (before implementation; not revised after measurement)

On the 95-TU corpus, baseline `COMMON + BASE + COMBO + -fopt-poolshare`, primary metric is the
LE u32 `code_len` at offset 8..12 of the `-c` `ARKOBJ2` object (instruction count and `-S` text
bytes are reference only):

1. **Threshold**: `-fopt-litnarrow` saves at least **200 B** of total code bytes vs. the OFF
   arm, with no unit growth, no change in per-unit instruction count (only encoding width
   changes) and the same function set; otherwise it is not adopted.
2. **OFF IS OFF**: without the flag and with `-fno-opt-litnarrow`, the `-c` code bytes and `-S`
   text are byte-identical per unit; `-S` text is byte-identical to the S181 ON arm (this
   channel changes only assembler encoding width, not backend text).
3. **Shape**: inside the object only "an original 4-byte `LDR rX,<label>` becomes a 2-byte
   `LDR rX,<label>` (r0-r7, 4-byte-aligned target, forward `0..1020 B` from the aligned PC)"
   is allowed; all other instruction bytes and relocation contents are unchanged; sites that
   select it must satisfy the range above, out-of-range sites stay 32-bit `LDR.W`.
4. **Semantics**: executable fixtures (resident literal, 3 functions sharing a pool, `>4,095 B`
   far-site fallback) give identical return values, SRAM snapshots and sp in both arms; for the
   95 TU every selected site is checked with unicorn to load the same value as the 32-bit
   baseline.
5. **Crop**: with `-DARKCC_FEATURE_OPT_LITNARROW=0`, `-fopt-litnarrow` is rejected by name
   (`C3900U`), and the no-flag product is byte-identical to the full build.

## 2. Why this one

After S181 the 95-TU code byte count is 17,256 B (armcc `-O2` 13,920 B; gap 3,336 B).
A census of the ON arm (`COMBO + -fopt-poolshare`) `out.s` / `out.o` shows:

- All 380 `LDR rX, .Llit_*` sites are 32-bit `LDR.W` (`df f8 .. ..` / `f8d0|f`), even when the
  pool is inside the 16-bit reach; Thumb has a 16-bit LDR literal (`01001 Rt imm8`, r0-r7,
  forward `0..1020 B` from the aligned PC, step 4) that saves 2 B per site.
- This channel changes only encoding width: no instruction and no text changes, the largest
  quantifiable gain at the time with the smallest semantic risk.

## 3. Implementation

- **Switch and crop**: `include/arkcc_config.h` adds `ARKCC_FEATURE_OPT_LITNARROW` (0 on
  `ARKCC_PROFILE_STM32_MIN`, else 1); `include/config.h` adds `int enable_opt_litnarrow;`;
  `src/config.c` parses `-fopt-litnarrow` / `-fno-opt-litnarrow`; `src/main.c` rejects the
  flag by name (`C3900U`) in a cropped build; `Makefile` adds `test-litnarrow`.
- **Assembler relaxation** (`src/backend/arm/backend_arm.c`): adds
  `AsmLitNarrow {pc, rd, name, shrink}` and to `ArmAsm` the fields
  `lits / lit_count / lit_cap / lit_decided / plan_litnarrow / lit_ord`, sharing `align_pcs`
  with `-fopt-branch` (kept under `ARKCC_FEATURE_OPT_BRANCH || ARKCC_FEATURE_OPT_LITNARROW`).
  - pass1: with `plan_litnarrow`, a `LDR rd,<label>` (not `[`) with `rd` in r0-r7 records an
    `AsmLitNarrow` by instruction ordinal; if that ordinal was decided `shrink` last round,
    PC advances 2 bytes, otherwise 4. `.align` offsets are recorded into `align_pcs` when
    branch or litnarrow planning is on.
  - `arm_decide_litnarrow()`: requires `rd` r0-r7, a 4-byte-aligned target,
    `pbase=(pc+4)&~3`, `off=target-pbase` in `0..1020` with `(off & 3)==0`, and at least one
    `.align` between the site and the target (the 2-byte shrink is absorbed by alignment
    padding so later sites never misalign); the shrink decision is kept by ordinal across
    rounds; returns the number of changes this round.
  - pass2: only when `plan_litnarrow && is_load && kind==0 && rd r0-r7`, looks up the
    decision by `lit_ord` in `lits[]`; when `shrink` and the offset is valid it emits the T1
    `0x4800 | ((rd&7)<<8) | ((off>>2)&0xFF)`, otherwise the original 32-bit `LDR.W`.
  - `arm_assemble()`: when `planning = plan_branches || plan_litnarrow`, runs `pass1_a`, then
    up to 32 rounds alternating `arm_decide_branches` / `arm_decide_litnarrow` and re-running
    pass1 while anything changed, until `changed == 0` (fixed point).
- This channel **does not change `-S` text**; the width choice happens inside the assembler,
  so all backend text pins are untouched and `OFF IS OFF` holds byte-for-byte by default.

## 4. Measured on 95 TUs (16 threads, 0 compile errors)

| Arm | Instructions | Code bytes (95 TU) | Text bytes (reference) |
|---|---:|---:|---:|
| OFF (default, COMBO + `-fopt-poolshare`) | 6,155 | 17,256 | 247,934 |
| `-fno-opt-litnarrow` | 6,155 | 17,256 | 247,934 (byte-identical to OFF) |
| `-fopt-litnarrow` | 6,155 | **16,672** | 247,934 (byte-identical to OFF) |
| Delta | 0 | **-584 (-3.38%)** | 0 |

- 17 TUs lose code bytes (table below); the other 78 TUs are byte-identical in code;
  **no unit grows, no unit changes instruction count, function sets are unchanged, and the
  `-S` text is byte-identical in all 95 TUs.**
- Site shape: of 380 literal `LDR` sites in the ON arm, **289 narrow to 16-bit T1**; 51 r0-r7
  sites have targets beyond 1020 B (all `>1020`), and 40 use r8+ and stay 32-bit. The
  object/text walker verifies all 289 sites: legal 4->2-byte change, 4-byte-aligned target,
  `imm8 == dist/4`, same pool word value on both sides (0 violations).

| Unit | OFF B | ON B | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 1,060 | 996 | -64 |
| `stm32f4xx_hal_rcc_ex.c` | 1,140 | 1,076 | -64 |
| `stm32f4xx_hal.c` | 688 | 636 | -52 |
| `stm32f4xx_hal_flash.c` | 1,020 | 968 | -52 |
| `stm32f4xx_hal_pwr.c` | 488 | 440 | -48 |
| `stm32f4xx_hal_rcc.c` | 2,396 | 2,352 | -44 |
| `stm32f4xx_ll_utils.c` | 1,004 | 960 | -44 |
| `stm32f4xx_hal_dma_ex.c` | 2,964 | 2,924 | -40 |
| `stm32f4xx_hal_exti.c` | 700 | 660 | -40 |
| `stm32f4xx_hal_flash_ex.c` | 1,192 | 1,152 | -40 |
| `stm32f4xx_hal_gpio.c` | 1,248 | 1,212 | -36 |
| `stm32f4xx_hal_pwr_ex.c` | 428 | 396 | -32 |
| `system_stm32f4xx.c` | 324 | 312 | -12 |
| `gpio.c` | 100 | 96 | -4 |
| `main.c` | 208 | 204 | -4 |
| `stm32f4xx_hal_msp.c` | 44 | 40 | -4 |
| `stm32f4xx_hal_dma.c` | 2,228 | 2,224 | -4 |

### Versus armcc

- Code bytes: arkc 95 TU (COMBO + `-fopt-poolshare` + `-fopt-litnarrow`) = **16,672 B** vs
  armcc 13,920 B, **1.1977x** (+2,752 B) — **armcc still not beaten**; a further step from
  S181's 17,256 B (1.2397x), and -1,534 B cumulative since S180's 18,206 B.
- Instructions: **6,155 vs 5,625 = 1.0942x** (+530), unchanged this round (width only, no
  instruction deleted).
- Threshold: -584 B >= 200 B, no unit growth — criteria met; the switch stays opt-in and off
  by default, keeping the 17,256 B baseline without the flag.

## 5. Gate and regressions

`tests/run_litnarrow_tests.py` (`make test-litnarrow`) pins: OFF IS OFF (`-fno-` identical),
OFF/ON total pins (6,155 / 17,256 / 247,934 and 6,155 / 16,672 / 247,934), the 200 B bar,
17 per-unit pins, no growth, no instruction change, `-S` text identical across all 95 units,
the other 78 units code-identical, function sets, the frozen encoding shape for the 17 changed
units, the 289 narrowed-site pin, unicorn single-instruction checks of all 289 sites against
the 32-bit baseline value, the `FIRE` shared-pool fixture (4 narrowed sites, value 61,
snapshot and sp identical), the `reach` far fixture (150 narrowed + 151 wide kept, value 48,
snapshot and sp identical), and the cropped build's `C3900U` plus identical no-flag text.
All 22 checks pass.

Related regressions `test-poolshare`, `test-branch`, `test-litpool`, `test-optcombo`,
`test-fullopt` pass; full `make test -j16` finished with `MAKE_RC=0` (the only `FAIL selftest`
line in the log is the pre-existing counterexample, not an exit failure). Off by default; no
existing test pin changed.

## 6. Limits and kept scope

- Handles `LDR rd,<label>` literal loads only; no `MOVW/MOVT`, pool layout or register choice.
- A `.align` must exist between the site and the target (otherwise a 2-byte shrink would
  misalign following code); no "in-range but unaligned" site occurs in the 95-TU corpus, so
  no reachable site is lost in practice.
- 51 out-of-range (`>1020 B`) and 40 r8+ sites stay 32-bit; further gains need pool layout
  segmentation or fewer r12/high-register uses, outside this switch.
- armcc still not beaten (16,672 B vs 13,920 B).
