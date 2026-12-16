# S181: TU-wide literal pool sharing (`-fopt-poolshare`)

**Status**: implemented, off by default (opt-in), gate added; the 95-TU code-byte metric
drops from **18,206 B to 17,256 B** (**-950 B, -5.22%**), still **1.2397x** armcc's
13,920 B — armcc is not beaten.

## 1. Frozen criteria (before implementation, not changed after reading)

On the 95-TU corpus with `BASE + COMBO` (`-c` code bytes primary; instruction count and text
bytes for reference):

1. **Bar**: `-fopt-poolshare` must save at least **200 B** of total code bytes over the off arm,
   with no unit growing, unchanged instruction counts and unchanged function sets; otherwise do
   not adopt it.
2. **OFF IS OFF**: no flag and `-fno-opt-poolshare` are byte-identical, and equal the S180
   baseline 18,206 B / 6,155 instructions / 257,397 text bytes.
3. **Shape**: only old pool blocks may be removed/kept, `LDR rX, .Llit_*` may be redirected to the
   shared pool, and the shared pool is appended at the end; every other body line is unchanged,
   each site keeps its register, values and linker markers (`.arkdataw` / `.arkdatasymw NAME`)
   match, the shared pool has no duplicate identity, and an old block is either kept whole with
   its sites unchanged or dropped whole with no dangling reference.
4. **Semantics**: an executable fixture returns the same value, leaves the same 512-byte SRAM
   snapshot and sp in both arms; marker-bearing words stay equivalent; a >4,095-byte TU really
   keeps an out-of-reach old block and still runs correctly.
5. **Crop**: with `-DARKCC_FEATURE_OPT_POOLSHARE=0`, `-fopt-poolshare` is refused by name
   (`C3900U`), and the no-flag output is byte-identical to the full build.

## 2. Why this channel

S181 measured 11 switch variants (drop one flag, 95 TU `-c` bytes): `no_mem2reg` 18,470,
`no_cmpbase` 18,482, `no_widepool` 18,636 moved the most, so constant materialisation/pooling
is still the biggest bucket. `-fopt-litpool` only pools per function/group; the same 32-bit
constants (peripheral bases, masks, global addresses) are copied into every function. The 17
TUs with pools hold 388 pool words but only 190 distinct `(value, marker kind, marker name)`
identities — about 198 duplicate words at 4 B each. Merging saves code bytes with zero
instruction change. A Python prototype validated the direction (17 TUs, no growth) before the C
implementation.

## 3. Implementation

`src/backend/arm/backend_arm.c` adds a text-level TU pass `ark_poolshare_text(AsmBuffer *)`,
called at the end of `codegen_arm()` after all function/text passes and before
`return buf.buf;` (only when `g_config.enable_opt_poolshare && buf.len > 0`):

- **Feature/crop**: `ARKCC_FEATURE_OPT_POOLSHARE` (default 1; 0 on the STM32 profile or when
  `-fopt-litpool` is cropped away); `include/config.h`, `src/config.c`
  (`-fopt-poolshare` / `-fno-opt-poolshare`), `src/main.c` (`C3900U` on cropped builds),
  `Makefile` adds `test-poolshare`.
- **Recognition**: line-by-line TU text; an old pool block is `.align 4` + optional marker
  (`.arkdataw` kind 6 / `.arkdatasymw NAME` kind 15) + `.Llit_*:` + `.word 0x........`; a
  reference is `LDR rX, .Llit_*`. Any `.section` / `.data` / `.bss` / `.rodata`, unknown
  directive, malformed LDR, duplicate `.Llit_` symbol or a leftover `.Llit_ps_` makes the pass
  give up and leave the text untouched.
- **Identity**: `(value, marker kind, marker name)`. Two `.arkdatasymw` names are never merged
  even when both bake to zero; the marker moves with the word into the shared pool.
- **Reach fixed point**: each site gets a conservative upper bound on PC-relative distance
  (4 B per instruction, 8 B for `LDR rX, =sym`, n for `.align n`, 4 B per `.word`, etc.; lower
  bound 2 B per instruction). Sites over `PS_REACH = 4090` do not move, and their whole old
  block is marked kept; the shared pool layout is recomputed until no more sites are dropped.
  No movable site or no pool returns the text unchanged.
- **Rebuild**: kept lines are copied verbatim; movable `LDR`s become `LDR rX, .Llit_ps_<k>`;
  dropped old blocks vanish; one `.align 4` shared pool with only the still-used identities
  is appended (marker + `.Llit_ps_<k>:` + `.word`). All failure paths free temporaries and leave
  the text byte-for-byte unchanged.

## 4. 95-TU measurements (COMBO, 16 threads, 0 errors)

| Arm | Instructions | Code bytes (95 TU) | Text bytes (ref) |
|---|---:|---:|---:|
| OFF (default) | 6,155 | 18,206 | 257,397 |
| `-fno-opt-poolshare` | 6,155 | 18,206 | 257,397 (byte-identical to OFF) |
| `-fopt-poolshare` | 6,155 | **17,256** | 247,934 (-9,463) |
| Delta | 0 | **-950 (-5.22%)** | -9,463 |

17 TUs change text, 15 of them lose code bytes (table below); two more (`gpio.c` 100->100,
`stm32f4xx_hal_msp.c` 44->44) only redirect labels with alignment cancelling out. The other
78 TUs are byte-identical in text and the other 80 in code. **No unit grows, no unit changes
instruction count, function sets unchanged.**

| Unit | OFF B | ON B | Delta |
|---|---:|---:|---:|
| `stm32f4xx_hal_dma_ex.c` | 3,156 | 2,964 | -192 |
| `stm32f4xx_hal.c` | 794 | 688 | -106 |
| `stm32f4xx_hal_rcc.c` | 2,482 | 2,396 | -86 |
| `stm32f4xx_hal_flash.c` | 1,100 | 1,020 | -80 |
| `stm32f4xx_hal_flash_ex.c` | 1,268 | 1,192 | -76 |
| `stm32f4xx_hal_pwr.c` | 564 | 488 | -76 |
| `stm32f4xx_hal_cortex.c` | 1,132 | 1,060 | -72 |
| `stm32f4xx_hal_rcc_ex.c` | 1,200 | 1,140 | -60 |
| `stm32f4xx_ll_utils.c` | 1,064 | 1,004 | -60 |
| `stm32f4xx_hal_exti.c` | 748 | 700 | -48 |
| `stm32f4xx_hal_pwr_ex.c` | 472 | 428 | -44 |
| `stm32f4xx_hal_gpio.c` | 1,290 | 1,248 | -42 |
| `system_stm32f4xx.c` | 328 | 324 | -4 |
| `main.c` | 210 | 208 | -2 |
| `stm32f4xx_hal_dma.c` | 2,230 | 2,228 | -2 |

### Against armcc

- Code bytes: arkc 95 TU (COMBO + `-fopt-poolshare`) = **17,256 B** vs armcc 13,920 B,
  **1.2397x** (+3,336 B) — **armcc still not beaten** (the gap narrowed from S180's 18,206 B /
  1.3078x).
- Instructions: **6,155 vs 5,625 = 1.0942x** (+530), unchanged this round (pool sharing only
  reuses existing LDRs and deletes no instruction).
- Bar: -950 B >= 200 B, no growth, criteria pass; the switch stays opt-in and off by default,
  preserving the 18,206 B baseline without the flag.

## 5. Gate and regression

`tests/run_poolshare_tests.py` (`make test-poolshare`) pins OFF IS OFF (including
`-fno-` byte identity), OFF/ON totals and per-unit pins for the 15 units, no growth / no
instruction change, function sets, the rewrite shape of all 95 units (masked body identity,
LDR register/value/marker identity, shared pool at the tail without duplicates, no dangling old
labels, kept blocks intact), execution equality for the shared-constant and marker fixtures, a
>4,095-byte fixture that really keeps old blocks (151 kept blocks) and still runs, and the
cropped build `C3900U` plus off-text identity. All 21 checks pass. This round only adds the new
test target; with the switch off by default no existing test pin changes.

## 6. Limitations

- Only plain `.text` TUs; a TU containing other `.section`/data/debug sections is conservatively
  skipped (the pass refuses and returns the original text).
- Reach uses a conservative upper bound; sites more than 4090 B from the tail shared word keep
  their old block, so long TUs cannot share everything; the fixed point prevents unsafe moves.
- Pool sharing changes no instruction and does not eliminate cross-function materialisation;
  armcc is still not beaten.
