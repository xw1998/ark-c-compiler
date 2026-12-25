# S212: Three-way `-O2` size gap on the 95 TU corpus (arkcc / armcc / gcc)

English | [中文](S212SIZEGAP.md)

**Status**: read-only measurement (2026-12-25, HEAD `76f126d`); no source change,
no pin change. This document answers one question: **where does the `-O2` size
gap against gcc and armcc come from on the 95 TU corpus**. Section 4 lists the
candidate directions read off the numbers; criteria and implementation go into a
separate pre-registration document.

---

## 0. Measurement rules (frozen before measuring)

1. **Corpus**: the same 95 TUs (`examples/ark_test/Core/Src` +
   `Drivers/STM32F4xx_HAL_Driver/Src`), the same `-I` set and the same macros
   `STM32F401xE` / `USE_HAL_DRIVER`. **18 TUs carry real code, 77 are empty
   shells** (they produce no user code).
2. **arkcc**: `-target arm -O2 -mcpu Cortex-M4 --reloc-data` (after S206, `-O2`
   turns on all 77 `-fopt-*` passes). Main metric = sum of the `ARKOBJ2` header
   `code_len` over per-TU `-c` objects; instruction count = indented,
   non-directive lines in the `-S` text; text bytes = UTF-8 bytes of the `.s`.
3. **armcc**: 5.06 update 7 (build 960), `--cpu Cortex-M4 --c99 -O2 -c`; code
   bytes = sum of ELF sections carrying `SHF_EXECINSTR`; instruction count =
   instruction lines from `fromelf -c` (skipping
   `DCD/DCW/DCB/DCQ/ALIGN/SPACE/FIELD/EQU/DCI`).
4. **gcc**: arm-none-eabi-gcc **13.2.1** (the same version as
   `docs/GCC_BASELINE.md`), `-mcpu=cortex-m4 -mthumb -O2` (plus `-Os` for
   reference); code bytes = sum of `SHF_EXECINSTR` sections; instruction count =
   `-S` text counted with the same rule.
5. **Scope**: every conclusion holds for these 95 TUs and these flags only; no
   historical number in existing `docs/*` is touched.

---

## 1. Three-way totals (all 95 TUs)

| Arm | Insns | Code bytes | `.s` text bytes | Bytes per insn |
|---|---:|---:|---:|---:|
| **arkcc `-O2`** (HEAD) | **5,170** | **12,748** | 220,270 | 2.47 |
| **armcc `-O2`** | 5,625 | 13,920 | — | 2.47 |
| **gcc `-O2`** | **4,469** | **12,220** | 172,410 | 2.73 |
| gcc `-Os` (reference) | 4,303 | 11,544 | 167,968 | 2.68 |

Differences:

- **arkcc vs gcc `-O2`**: insns **+701 (+15.7%)**, code bytes **+528 B (+4.3%)**,
  text bytes +47,860 (+27.8%).
- **arkcc vs armcc `-O2`**: insns −455 (−8.1%), code bytes −1,172 B (−8.4%).
- **gcc `-O2` vs armcc `-O2`**: insns −1,156 (−20.6%), code bytes −1,700 B (−12.2%).

Two accounting notes:

- On the 77 empty shells **armcc still emits 360 instructions / 840 B** (its
  `.rev16_text` / `.revsh_text` / `.rrx_text` intrinsic veneers per file), while
  arkcc and gcc emit 0. Restricted to the 18 real TUs: arkcc 5,170 / 12,748 B,
  armcc 5,265 / 13,080 B, gcc 4,469 / 12,220 B.
- Reproducibility: gcc's **4,469 instructions match `docs/GCC_BASELINE.md` line
  for line**; armcc's **13,920 B matches that document**, while the instruction
  count 5,625 is 6 more than its 5,619 (a counting-rule difference; the byte
  column is unaffected).
- Bytes per instruction includes literal pools and alignment padding, so it is a
  density indicator only, never a judging criterion.

---

## 2. Per-TU comparison (18 non-empty units, sorted by byte delta)

`dB = arkcc bytes − gcc bytes`, `dI = arkcc insns − gcc insns`.

| TU | arkcc insns | arkcc B | armcc insns | armcc B | gcc insns | gcc B | gcc `-Os` insns | gcc `-Os` B | dB | dI |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `stm32f4xx_hal_dma_ex.c` | 644 | 1508 | 1051 | 2590 | 341 | 932 | 434 | 1108 | **+576** | **+303** |
| `stm32f4xx_hal_flash_ex.c` | 410 | 996 | 330 | 806 | 318 | 832 | 290 | 776 | +164 | +92 |
| `stm32f4xx_hal_dma.c` | 852 | 1904 | 707 | 1718 | 703 | 1760 | 640 | 1560 | +144 | +149 |
| `system_stm32f4xx.c` | 73 | 208 | 50 | 142 | 38 | 116 | 38 | 112 | +92 | +35 |
| `stm32f4xx_ll_utils.c` | 290 | 732 | 249 | 634 | 246 | 664 | 244 | 640 | +68 | +44 |
| `stm32f4xx_hal_exti.c` | 243 | 572 | 227 | 522 | 211 | 548 | 206 | 532 | +24 | +32 |
| `stm32f4xx_hal_cortex.c` | 324 | 812 | 277 | 706 | 251 | 800 | 241 | 740 | +12 | +73 |
| `stm32f4xx_hal_rcc_ex.c` | 346 | 932 | 366 | 934 | 340 | 924 | 329 | 896 | +8 | +6 |
| `stm32f4xx_hal_gpio.c` | 355 | 880 | 297 | 746 | 295 | 884 | 268 | 752 | −4 | +60 |
| `stm32f4xx_it.c` | 9 | 20 | 15 | 34 | 9 | 36 | 9 | 20 | −16 | 0 |
| `stm32f4xx_hal_msp.c` | 11 | 36 | 23 | 62 | 21 | 56 | 21 | 56 | −20 | −10 |
| `main.c` | 65 | 180 | 77 | 206 | 72 | 208 | 73 | 208 | −28 | −7 |
| `gpio.c` | 27 | 72 | 40 | 110 | 38 | 108 | 38 | 108 | −36 | −11 |
| `stm32f4xx_hal_rcc.c` | 726 | 1844 | 689 | 1762 | 701 | 1884 | 654 | 1736 | −40 | +25 |
| `stm32f4xx_hal.c` | 189 | 508 | 187 | 470 | 176 | 556 | 175 | 548 | −48 | +13 |
| `stm32f4xx_hal_pwr_ex.c` | 118 | 312 | 144 | 350 | 138 | 384 | 132 | 368 | −72 | −20 |
| `stm32f4xx_hal_pwr.c` | 151 | 396 | 173 | 414 | 172 | 484 | 165 | 468 | −88 | −21 |
| `stm32f4xx_hal_flash.c` | 337 | 836 | 363 | 874 | 399 | 1044 | 346 | 916 | −208 | −62 |
| **18 TU total** | **5170** | **12748** | **5265** | **13080** | **4469** | **12220** | **4303** | **11544** | **+528** | **+701** |

How to read it:

- The byte gap is **highly concentrated**: `hal_dma_ex` alone is +576 B, already
  109% of the 18-TU total of +528 B; `flash_ex`, `hal_dma`, `system`, `ll_utils`
  add another +468 B. On most other units arkcc is already smaller than gcc
  (`hal_flash` −208, `pwr` −88, `pwr_ex` −72, `hal` −48, `rcc` −40, `gpio` −36).
- The instruction gap is flatter: the top four units account for +579 of +701 (83%).

---

## 3. Where the gap comes from

### 3.1 Splitting the 701-instruction gap by function boundary (18 TUs)

| Segment | Insns | Note |
|---|---:|---|
| static functions gcc inlines away (arkcc keeps them separate) | **556** | 39 functions; 79.3% of the gap |
| the 173 functions both compilers emit (arkcc − gcc) | **+88** | arkcc 4,557 vs gcc 4,469, +2.0% |
| instructions outside any function (arkcc only) | **+57** | `.data`/`.bss` init stubs in 4 TUs |
| total | **+701** | matches the §1 gap |

- Of the 39 arkcc-only functions, **27 have exactly one call site** (17 `BL` +
  10 tail-call `B`), 385 instructions; **12 have two call sites**, 171
  instructions. Largest: `DMA_CheckFifoParam` 60, `NVIC_DecodePriority` 28,
  `NVIC_EncodePriority` 26, `DMA_CalcBaseAndBitshift` 23, `SysTick_Config` 21,
  `FLASH_OB_UserConfig` 21, `DMA_SetConfig` 20, `__NVIC_SetPriority` 18,
  `__NVIC_GetPendingIRQ` 16, `DMA_MultiBufferSetConfig` 16.
- The 556 is **the size of the separate functions arkcc keeps, not bytes that can
  simply be deleted**: inlining mostly moves code to the call site; the net win
  comes from call overhead and constant-argument propagation.
- The 57 outside-function instructions are arkcc's per-TU init stub for static
  data (`hal.c` 18, `system_stm32f4xx.c` 19, `hal_flash.c` 14, `hal_dma.c` 6);
  gcc puts initialisers into a data section instead. At ~2.3 B per instruction
  that is roughly 130 B.

### 3.2 The single largest site: `HAL_DMAEx_MultiBufferStart_IT`

arkcc 580 vs gcc 292 (**+288**, 41% of the instruction gap; this TU's byte gap
of +576 B is 109% of the total byte gap). Instruction mix:

| Mnemonic | arkcc | gcc | delta |
|---|---:|---:|---:|
| `LDR` | 144 | 33 | +111 |
| `B` | 80 | 17 | +63 |
| `BNE` | 60 | 1 | +59 |
| `CMP` | 76 | 21 | +55 |
| `SUB` / `SUBS` | 42 / 38 | 0 / 8 | +42 / +30 |
| `BLS` | 15 | 2 | +13 |
| `MOV` | 43 | 58 | −15 |
| `MOVS` | 0 | 31 | −31 |
| `STR` | 37 | 78 | −41 |
| rest (`PUSH/POP/MOVW/BL/ORR/CBZ/CBNZ/ADD/BEQ/...`) | 46 | 44 | +2 |

Two shapes stand out:

1. **Spilling**: the entry does `SUB sp, sp, #52`, and `LDR` is 144 vs 33 with
   many `LDR rX, [sp, #..]` reloads; gcc uses more `STR`/`MOVS` (78/31) to keep
   values in registers.
2. **Branch layout**: arkcc emits each state test as `CMP; BNE skip; ...; B exit`
   (80 `B` + 60 `BNE`), while gcc uses predication (`ITETE`) and shared exits
   (17 `B`).

The function is HAL's DMA double-buffer start/enable state machine with many
`if (state == X) return HAL_ERROR` early exits; the gap sits in repeated spill
reloads and early-exit branch layout, not in instruction width (§3.3).

### 3.3 Why the byte gap is smaller than the instruction gap

Bytes per instruction: arkcc **2.47**, armcc 2.47, gcc **2.73**. arkcc squeezes
more instructions into 16-bit forms (the direction of the S192–S201 text-layer
series), so 15.7% more instructions cost only 4.3% more bytes. Consequence:
**byte-only squeezing has little room left; to close the gap to gcc, the
instruction count is where the work is** (inlining / spilling / branch layout).

### 3.4 Per-TU attribution (each row's columns add up)

| TU | dB | dI | arkcc-only (inlined away by gcc) | shared-function delta | outside |
|---|---:|---:|---:|---:|---:|
| `stm32f4xx_hal_dma_ex.c` | +576 | +303 | 16 | +287 | 0 |
| `stm32f4xx_hal_flash_ex.c` | +164 | +92 | 117 | −25 | 0 |
| `stm32f4xx_hal_dma.c` | +144 | +149 | 103 | +40 | 6 |
| `system_stm32f4xx.c` | +92 | +35 | 0 | +16 | 19 |
| `stm32f4xx_ll_utils.c` | +68 | +44 | 75 | −31 | 0 |
| `stm32f4xx_hal_exti.c` | +24 | +32 | 0 | +32 | 0 |
| `stm32f4xx_hal_cortex.c` | +12 | +73 | 204 | −131 | 0 |
| `stm32f4xx_hal_rcc_ex.c` | +8 | +6 | 0 | +6 | 0 |
| `stm32f4xx_hal_gpio.c` | −4 | +60 | 0 | +60 | 0 |
| `stm32f4xx_it.c` | −16 | 0 | 0 | 0 | 0 |
| `stm32f4xx_hal_msp.c` | −20 | −10 | 0 | −10 | 0 |
| `main.c` | −28 | −7 | 0 | −7 | 0 |
| `gpio.c` | −36 | −11 | 0 | −11 | 0 |
| `stm32f4xx_hal_rcc.c` | −40 | +25 | 0 | +25 | 0 |
| `stm32f4xx_hal.c` | −48 | +13 | 0 | −5 | 18 |
| `stm32f4xx_hal_pwr_ex.c` | −72 | −20 | 0 | −20 | 0 |
| `stm32f4xx_hal_pwr.c` | −88 | −21 | 0 | −21 | 0 |
| `stm32f4xx_hal_flash.c` | −208 | −62 | 41 | −117 | 14 |

Note the two middle columns **must not be read in isolation**: when gcc inlines
a static function into its caller, those instructions show up in the shared
function (e.g. `hal_cortex`'s +204 / −131 are two sides of one move).

---

## 4. Next-batch candidates read off the gap (no implementation)

| Candidate | Evidence in this document | Direction | Risk / precondition |
|---|---|---|---|
| A. Single-call-site static-function inlining (+ constant-argument propagation) | 27 single-call-site functions, 385 instructions; `DMA_CheckFifoParam` 60, `NVIC_*` 54, `FLASH_OB_UserConfig` 21 | lower instruction count; a single-call-site inline at least saves call overhead, constant arguments fold branches | multi-call-site inlining (12 functions, 171 insns) may grow size; run a gain census before fixing a threshold |
| B. Spill reloads and early-exit branch layout (sample: `HAL_DMAEx_MultiBufferStart_IT`) | one function +288 insns / +576 B; `LDR` 144 vs 33, `B` 80 vs 17 | lowers instructions and bytes; removes 109% of the byte gap | touches register allocation and branch layout; census the spill slots and branch targets first, then split into small batches |
| C. Per-TU init-stub dedup / compaction | 57 outside-function instructions (4 TUs), ~130 B estimated | lowers bytes | touches data-section semantics; confirm the `-c` object and linker contract first |
| D. Multi-call-site static-function inlining | 12 functions, 171 insns | uncertain | after A; decide from A's measurements |

---

## 5. Not done / limits

- Read-only: no source change, no pin change, no full gate run (no source delta).
- Only `-O2` measured (plus gcc `-Os` for reference); `-O0/-O1` not measured.
- The per-function comparison relies on `.type/.size` markers; arkcc's
  outside-function instructions are listed separately (§3.1).
- Size only (instructions, code bytes, text bytes); runtime performance, register
  usage and stack depth are not compared.
- Bytes per instruction includes literal pools and alignment padding and is a
  density indicator only.
