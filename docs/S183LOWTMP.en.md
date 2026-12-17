# S183: demote high-register temporaries to low registers (`-fopt-lowtmp`)

**Status**: implemented (criteria frozen before implementation; readings do not
change the wording afterwards); gate `test-lowtmp` added; opt-in, off by default.

## 1. Goal

After S182 `-fopt-litnarrow` the 95-TU code size is **16,672 B** (armcc `-O2`
13,920 B, still 2,752 B / 1.1977x).  Direction 2: the backend still emits a
number of 32-bit instructions using r12 (ip) as a scratch register.  Renaming
that temporary to an otherwise idle low register r0-r3 over its value range lets
the Thumb assembler pick the 16-bit encoding of the same mnemonic/operands; the
semantics are unchanged, only the encoding width moves.

## 2. Frozen criteria (before implementation, unchanged after readings)

Corpus and arms: 95 TU, `ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow` is the **OFF arm** (the S182 ON arm: 6,155 insns / 16,672 code
bytes / 247,934 text bytes); the **ON arm** is OFF + `-fopt-lowtmp`.  Primary
metric: the LE u32 `code_len` at offset 8..12 of the `-c` `ARKOBJ2` object.

1. **Threshold and placement**: ON must save **>= 200 B** over OFF in total code
   bytes to enter the recommended configuration; if it falls short, follow the
   S172 precedent (`-fopt-poolreload`, -64 B): implement as **opt-in, off by
   default** and state the miss plainly.  No unit may grow, no unit may add
   instructions, and the function set must stay the same.  The pre-registration
   exact census bounds pure renaming at **170 B** (see section 3), so the batch
   is expected to miss 200 B; it is still delivered as opt-in only and does not
   change the default.
2. **OFF IS OFF**: without the flag and with `-fno-opt-lowtmp` the 95 units'
   `-c` code bytes and `-S` text are byte-identical unit by unit, and identical
   to the S182 ON arm (6,155 / 16,672 / 247,934); existing pins do not move.
3. **Shape**: ON may differ from OFF only by replacing the `r12` token with one
   of `r0`-`r3` (normalizing r0-r3 and r12 to `rX` in both arms yields identical
   text with the same line count).  Mnemonics, immediates, labels, memory
   operand shape and instruction order do not change; in the object the change
   is only encoding width (32->16 or unchanged), never a new 4-byte instruction.
   No instruction deletion and no duplicate-load elimination in this batch.
4. **Semantics**: executable fixtures (literal `LDR r12,.Llit` + `LDR/STR
   [r12]`, `MOV r12,#0` + several `STR [sp]`, volatile read-back `LDR
   r12,[r0,#0]`, indirect call `LDR r12,[r4,#imm]` + `ORR` + `BLX r12`) return
   the same value, leave the same 512-byte SRAM snapshot and the same sp in both
   arms; all 95 TU compile.
5. **Crop**: `-DARKCC_FEATURE_OPT_LOWTMP=0` refuses `-fopt-lowtmp` by name
   (`C3900U`); without the flag the crop build writes the same `-S`/`-c` output
   as the full build, byte for byte.

## 3. Pre-implementation census (S182 ON output, exact)

The ON arm (6,155 insns / 16,672 B) has **131** r12 instructions in 15 units /
29 functions:

| Class | Count | Note |
|---|---:|---|
| `LDR r12, .Llit_*` | 23 | 22 inside the T1 window (unit 19 has one at dist=1100) |
| `LDR dest=r12` | 20 | includes unit 19's 8 `LDR r12,[r4,#64..84]` and 00/01/02/52 `LDR r12,[r0,#0]` |
| `LDR base=r12` | 18 | 12 of them in unit 05 |
| `STR dest=r12->[sp]` | 9 | SP-relative T2 requires Rt in r0-r7 |
| `STR base=r12` | 9 | low base needs imm <= 124 and 4-byte aligned |
| `MOV r12,#imm` | 6 | 0 or 2; 16-bit once low |
| `ORR r12,r12,#1` | 9 | no 16-bit encoding, 0 B; renamed with its value range |
| `BLX r12` | 9 | already 16-bit, 0 B; renamed with its value range |
| `PUSH/POP {...,r12,...}` | 27 | with r8+ always 32-bit, 0 B; save lists untouched |

Exact sum of possible savings from per-instruction Thumb 16-bit rules: **170 B**
(per unit: 05=56, 04=20, 19=18, 01=14, 54=12, 00=10, 32=8, 94=8, 26=4, and
02/25/51/52/55 = 2 each).  Alignment padding may absorb a few bytes; the three-arm
measurement decides.  Merging the duplicate load around indirect calls in units
19/24 could save about 18 B more, but it deletes an instruction and needs a
volatile argument, so it is **out of scope** here (pure renaming only).

## 4. Implementation plan

Add a `keep_only == 6` branch to `lv_pass` in `src/backend/arm/backend_arm.c`
(`ark_lowtmp_function`, up to 8 rounds to a fixed point), reusing the existing
CFG, `use/def/in/out`, `la[]` live-after, `lv_repl_reg`/`lv_rebuild`/`lv_same`
and `pp_splice`:

- Only value chains inside one basic block that start with a **pure write** of
  r12 (the old r12 is not read) are candidates: scan forward in the block, lines
  reading r12 join the chain; read-modify-write shapes such as `ORR r12,r12,#1`
  continue it; the next non-reading write of r12 (including the call clobber of
  `BL`/`BLX`) ends it; at block end r12 must not be in `blk.out`.  IT-predicated
  instructions, PUSH/POP and branches/returns are never a start and a chain
  containing an IT line is abandoned.
- Candidate low registers are r0-r3 only (caller-saved; no save-list growth),
  picked in r0->r3 order as the first one with `la[i]` bit clear (dead after the
  def) and not read or written anywhere in the chain range other than the r12
  tokens being renamed.  Every rewritten instruction is round-trip checked with
  `lv_same`; any failure abandons the chain.
- `lv_repl_reg` replaces every `r12` token in the chain's instructions and
  `lv_rebuild` rebuilds the text; all instructions of the chain are renamed
  together so data flow stays consistent; `pp_splice` writes it back.
- New `ARKCC_FEATURE_OPT_LOWTMP` (0 in `ARKCC_PROFILE_STM32_MIN`, 1 otherwise;
  added to `ARKCC_NEED_LV`), `enable_opt_lowtmp`, `-fopt-lowtmp` /
  `-fno-opt-lowtmp`, crop `C3900U` in `src/main.c`, `Makefile` target
  `test-lowtmp`; off by default.
- Call site: end of the text-pass chain in `codegen_arm`, before `-fopt-cbz` /
  `ark_cbz_prune_function` (`g_config.enable_opt_lowtmp && !fn_user_asm`), with
  `fstart` and `ark_ret_mask(f->ret_type)`.  Because it lives in the backend
  text layer, `-S` text does change with the rename (criterion 3).

## 5. Measured results

Re-measured 95 TUs with 16 threads, three arms (primary metric: `-c` `ARKOBJ2`
`code_len` at offset 8..12; text = `-S` byte count):

| Arm | Flags | Insns | Code bytes | Text bytes |
|---|---|---:|---:|---:|
| OFF | COMBO + `-fopt-poolshare` + `-fopt-litnarrow` | 6,155 | 16,672 | 247,934 |
| NF | OFF + `-fno-opt-lowtmp` | 6,155 | 16,672 | 247,934 |
| ON | OFF + `-fopt-lowtmp` | 6,155 | **16,544** | 247,870 |

- **OFF IS OFF**: NF and OFF are byte-identical unit by unit in both `-c` code
  bytes and `-S` text; without the flag the default (off) is OFF.
- **Gain**: ON saves **-128 B (-0.77%)** over OFF and -64 B of text; 0 units
  grow, 0 instruction changes, function sets unchanged.
- **Threshold**: -128 B < the frozen 200 B bar -> delivered as **opt-in, off by
  default** per the pre-registration; it does not enter the recommended set.
- **Against armcc**: 16,544 / 13,920 = **1.1885x** (+2,624 B), instructions
  6,155 / 5,625 = 1.0942x — **armcc is still not beaten**.

Per-unit code-byte deltas (12 units lose bytes, the other 83 are byte-identical
in code):

| Unit | OFF | ON | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 636 | 588 | -48 |
| `main.c` | 204 | 188 | -16 |
| `gpio.c` | 96 | 84 | -12 |
| `stm32f4xx_hal_rcc.c` | 2,352 | 2,340 | -12 |
| `stm32f4xx_hal_gpio.c` | 1,212 | 1,204 | -8 |
| `stm32f4xx_ll_utils.c` | 960 | 952 | -8 |
| `stm32f4xx_hal_msp.c` | 40 | 36 | -4 |
| `stm32f4xx_hal_flash.c` | 968 | 964 | -4 |
| `stm32f4xx_hal_flash_ex.c` | 1,152 | 1,148 | -4 |
| `stm32f4xx_hal_pwr.c` | 440 | 436 | -4 |
| `stm32f4xx_hal_pwr_ex.c` | 396 | 392 | -4 |
| `stm32f4xx_hal_rcc_ex.c` | 1,076 | 1,072 | -4 |
| **Total** | | | **-128** |

`stm32f4xx_hal_dma.c` text drops 29,591 -> 29,589 (-2, one renamed
`LDR r12,.Llit`) but its code bytes stay 2,224 (the 2-byte shrink is absorbed
by `.align` padding).

Shape: 13 units change `-S` text, **64 lines** renamed, **63 instructions**
shrink 32 -> 16 (4 -> 2 bytes); the other 82 units are byte-identical in text
and code.  Normalizing `r0-r3` and `r12` to `rX` makes all 95 units line-for-line
identical with the same line count and function-label set; every differing OFF
line contains `r12` and every ON line has `r0-r3` and no `r12`.  Unit 19 keeps
one renamed `LDR r0,.Llit_ps_1` at 4 bytes (the pool is out of T1 reach), the
only one of the 64 lines that does not shrink.

Why it falls short of the 170 B ceiling in section 3 (verified, not a defect):

- unit 19 `HAL_DMA_IRQHandler`'s eight `LDR r12,[r4,#imm]; ...; ORR
  r12,r12,#1; BLX r12` chains are skipped conservatively: `BLX` passes
  arguments in r0-r3 (`lv_rw` treats r0-r3 as call reads), so no candidate low
  register is proven neither read nor written across the chain;
- units 04 `SystemCoreClockUpdate` (~10 lines) and 05 `HAL_SetTickFreq` (~4
  lines) carry r12 values across basic blocks / branch joins; this batch only
  renames same-block chains, so they are skipped;
- the remaining r12 lines are PUSH/POP save lists (always 32-bit, 0 B) and
  cross-block / indirect-call conservative sites;
- alignment absorption: `stm32f4xx_hal_dma.c` is renamed but saves 0 code bytes;
- merging duplicate loads in units 19/24 could save ~18 B more, but needs
  instruction deletion and a volatile argument and stays out of scope.

## 6. Gate and regression

- `tests/run_lowtmp_tests.py` (`make test-lowtmp`) passes **all 25 checks**:
  95 TUs compile, OFF IS OFF (`-c` and `-S`), OFF/ON total pins, 128 B and
  <200 B bar record, 1.1885x record, per-unit pins for 12 units, 0 growth,
  0 instruction change, 13 units change text, 82 units byte-identical, function
  sets, text/object shape for 13 units (64 renamed lines, 63 4->2 shrinks),
  two executable fixtures (r12 chain and indirect call) with identical value /
  512 B SRAM snapshot / sp, `BLX r12` kept conservatively, crop build
  `-DARKCC_FEATURE_OPT_LOWTMP=0` refuses with `C3900U` and writes the same text
  without the flag.
- Related regressions and the full `make test`: Related regressions `test-litnarrow`/`test-poolshare`/`test-branch`/`test-litpool`/`test-optcombo`/`test-fullopt` are part of the full `make test`; the full `make OS=Windows_NT ... PYTHON=... -j16 test` exited 0 (the log only has the pre-existing `FAIL selftest` opposite case, no new failure), and `test-lowtmp` passed all 25 checks inside it.
