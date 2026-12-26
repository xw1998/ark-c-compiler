# S216: Read-only review of the next candidates (MOVS narrowing, init stub, wide-immediate compare chain)

English | [中文](S216NEXTCAND.md)

**Status**: this is a **read-only census** (2026-12-26, HEAD `0713f4d` plus the
uncommitted working-tree WIP; HEAD alone cannot build because `src/compiler.c`
uses the `opts->preinclude` field that exists only in the WIP
`include/compiler.h`). No source, test or pin changes; no file was deleted; the
full gate was not run. Section 1 corrects one candidate size in
`docs/S214CANDIDATEB.md` section 2.5, section 2 measures the S212 candidate C
(init stub) exactly, section 3 recomputes the per-TU gap, section 4 locates
the only remaining big item, and section 6 freezes the verdict after reading
the numbers.

---

## 0. Ground rules

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md`, with the same `-I` set and the macros `STM32F401xE` /
   `USE_HAL_DRIVER`.
2. **arkcc**: the current working-tree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pin re-checked: 95 TUs total **5,059 instructions /
   12,516 code bytes / 215,208 text bytes**, matching S213 section 3 and S214
   section 2.6, no drift.
3. **Byte metric**: `code_len` from the `ARKOBJ2` header of the `-c` object
   (includes literal-pool words, excludes the data section). The gcc reference
   reuses the per-TU numbers of `docs/S212SIZEGAP.md` section 2 (18 non-empty
   TUs, 12,220 B in total); they were not re-measured here.
4. **Stub bytes**: the `__arkcc_init_globals` body of each of the 4 TUs plus
   the pool words it references were extracted into a standalone `.s` file,
   assembled with the same `arkcc -c`, and its `code_len` read back.
5. **Boundary**: every conclusion holds only for these 95 TUs, this flag set
   and the current codegen.

---

## 1. The `MOVS` narrowing candidate (S214 section 2.5) does not hold

S214 section 2.5 recorded "425 `MOV rX, #imm<=255` with destination r0-r7 across
the corpus / 850 B savable" and asked for a flag-liveness census first. This
review finds that **the candidate size counts a `MOVS` that is already 2 bytes
as if it were a 4-byte `MOVW`**:

- The pass 1 width rule and the pass 2 encoder of
  `src/backend/arm/backend_arm.c` already emit a 16-bit `MOVS`
  (`0x2000 | rd<<8 | imm8`) for `MOV rX, #imm` with rX in r0-r7 and imm <= 255,
  while the text is still spelled `MOV` (comment: "16-bit MOVS rD,#imm8 is
  printed as MOV").
- Measured minimal fixture `int f(void){ return 1; }` at `-O2`: the `.s` text
  is `MOV r0, #1` + `BX lr`, and the `-c` object has `code_len` = **4 B**
  (2 + 2); `return 300` uses `MOVW` (4 B). So `MOV` with r0-r7 and imm <= 255 is
  already 2 bytes.
- Verdict: spelling it as an explicit `MOVS` changes **no encoding width**, so
  the saving is **0 B** and the candidate is dropped. The S214 section 2.5 row
  "arkcc `MOVS` 0 / gcc 31" is also a spelling difference (gcc prints `movs`,
  arkcc prints `MOV`), not an encoding difference.
- `docs/S214CANDIDATEB.md` is left untouched; section 1 here is authoritative.

---

## 2. Exact numbers for the init stub (S212 candidate C)

The `__arkcc_init_globals` body of the four TUs that have static initialisers
(S212 section 3.1 counted 57 instructions):

| TU | stub instructions | pool words | `code_len` (insns + pool) | initialised words | bss words |
|---|---:|---:|---:|---:|---:|
| `stm32f4xx_hal.c` | 18 | 3 | 64 B | 2 | 1 |
| `stm32f4xx_hal_dma.c` | 6 | 2 | 24 B | 2 | 0 |
| `stm32f4xx_hal_flash.c` | 14 | 1 | 36 B | 8 | 0 |
| `system_stm32f4xx.c` | 19 | 5 | 76 B | 5 | 2 |
| **total** | **57** | **11** | **200 B** | **17** | **3** |

- 57 instructions = 156 B of instruction bytes + 44 B of pool words = **200 B**,
  1.6% of 12,516 B.
- **gcc's counterpart is not zero**: the 17 initialised words sit in gcc's
  `.data` as 68 B, which the code-only metric simply does not count. Under a
  real "flash = code + data" metric arkcc pays 200 B against gcc's 68 B, i.e.
  **132 B** extra; under this repository's code-only pin it is 200 B.
- Removing the stub needs initialised-data section support in the object format
  and the linker: `ARKOBJ2` currently has a code section only and
  `__arkcc_init_globals` is its replacement (the linker chains the per-object
  bodies and `Reset_Handler` calls them before `main`). That is an architectural
  change, not a size batch.
- Only crumbs can be shaved inside the stub (for example the `MOVW` + `MOVT`
  pair of `stm32f4xx_hal.c` is 8 B versus `LDR` from the pool at 2 B + 4 B,
  saving 2 B); under 20 B across the corpus.
- Verdict: **not opened as a size batch** (see section 6).

---

## 3. Recomputed per-TU gap (current `-O2` 12,516 vs gcc 12,220)

`dB = arkcc code bytes - gcc bytes`; "after stub" subtracts that TU's stub
`code_len` (section 2) from the arkcc side. 18 non-empty TUs, sorted by the
current `dB`:

| TU | arkcc B | gcc B | dB | dB after stub |
|---|---:|---:|---:|---:|
| `stm32f4xx_hal_dma_ex.c` | 1456 | 932 | **+524** | +524 |
| `stm32f4xx_hal_dma.c` | 1876 | 1760 | +116 | +92 |
| `system_stm32f4xx.c` | 208 | 116 | +92 | +16 |
| `stm32f4xx_hal_flash_ex.c` | 912 | 832 | +80 | +80 |
| `stm32f4xx_ll_utils.c` | 696 | 664 | +32 | +32 |
| `stm32f4xx_hal_exti.c` | 568 | 548 | +20 | +20 |
| `stm32f4xx_hal_rcc_ex.c` | 932 | 924 | +8 | +8 |
| `stm32f4xx_hal_cortex.c` | 800 | 800 | 0 | 0 |
| `stm32f4xx_hal_gpio.c` | 872 | 884 | -12 | -12 |
| `stm32f4xx_it.c` | 20 | 36 | -16 | -16 |
| `stm32f4xx_hal_msp.c` | 36 | 56 | -20 | -20 |
| `main.c` | 180 | 208 | -28 | -28 |
| `gpio.c` | 72 | 108 | -36 | -36 |
| `stm32f4xx_hal_rcc.c` | 1844 | 1884 | -40 | -40 |
| `stm32f4xx_hal.c` | 508 | 556 | -48 | -112 |
| `stm32f4xx_hal_pwr_ex.c` | 312 | 384 | -72 | -72 |
| `stm32f4xx_hal_pwr.c` | 396 | 484 | -88 | -88 |
| `stm32f4xx_hal_flash.c` | 828 | 1044 | -216 | -252 |
| **total** | **12,516** | **12,220** | **+296** | **+96** |

Reading:

- Of the 296 B gap, **200 B is the init-stub metric difference** (section 2);
  what remains is about **96 B** of real codegen gap.
- That 96 B is still highly concentrated: `hal_dma_ex` alone is +524 B,
  `hal_dma` +92 B, `flash_ex` +80 B; most other units are already smaller than
  gcc.
- The `hal_dma_ex` and `hal_dma` deltas both contain the same macro expansion
  (section 4).

---

## 4. The only remaining big item: the compare chain in `HAL_DMAEx_MultiBufferStart_IT`

Current-build instruction histogram of that function (same shape as S212
section 3.2): 76 `CMP`, 60 `BNE`, 15 `BLS`, 80 `B`, 121 `LDR`, 42 `SUB`,
38 `SUBS`, 37 `STR`, 43 `MOV`. Chain arms, defined as a `CMP` immediately
followed by `BNE/BLS/BEQ`: **74** (18 with a wide-immediate `CMP`, 56 with a
register `CMP`).

Shape (the 4-way `__HAL_DMA_CLEAR_FLAG` plus the 16-way `==` chain of
`__HAL_DMA_GET_*_FLAG_INDEX`, expanded 5 times):

```
    SUBS r7, r4, r2        2 B
    CMP  r7, #1120         4 B   (immediate > 255, no 16-bit CMP encoding)
    BNE  .Lskip            2 B
    MOV  r0, #32           2 B   (or LDR r0, .Llit)
    B    .Ljoin            2 B
```

Wide-immediate arms cost about 12 B, register-compare arms about 10 B, so the
74 arms total roughly **780 B**, more than half of the TU's 1,456 B. gcc's
function is 292 instructions / 932 B; per arm it does `ADDS r3, #24;
CMP r4, r3` (4 B) plus a predicated store with no per-arm branch, about 6 B per
arm.

- Ceiling of a single-point fix: dropping the 74 arms from about 10-12 B to
  about 6 B saves **300-450 B**, which would turn the current +296 B gap into
  roughly -150 B.
- Precondition: every arm compares the same expression against a distinct
  constant and assigns the same destination register, so the if-else chain can
  be flattened into predicated assignments (`CMP` + `IT` + conditional `MOV`);
  at most one arm can match, so the semantics are unchanged. That is a new
  backend pass, not a local patch.

---

## 5. Small candidates quantified along the way (not worth their own batch)

Wide-immediate `CMP rX, #imm>255`: **35 sites in 13 functions** across the
corpus: `1120` 17 times (all in `HAL_DMAEx_MultiBufferStart_IT`), `1000` 3,
`100663296` 3, `25165824` 2, and 1 each for the rest. Holding the constant in a
register to shrink `CMP` to 16 bits caps at 2 B per site = 70 B; after load
setup only the `1120` group (17 sites) pays off, about **30 B**.

---

## 6. Frozen verdict (after reading the numbers)

1. **The S214 section 2.5 `MOVS` narrowing candidate is dropped** (0 B
   saving); do not open it, and no flag-liveness census is needed for it.
2. **The init stub (S212 candidate C) is not opened as a size batch**: the
   200 B in the code-only metric is a metric difference, the real flash
   difference is 132 B, and removing it requires object-format and linker work;
   under 20 B can be shaved inside the stub.
3. **The only direction worth opening next (S217)** is compare-chain
   predication / constant-in-register, with `HAL_DMAEx_MultiBufferStart_IT` as
   the sample, ceiling about 300-450 B. Freeze the criteria first and split the
   work in two steps: step one "repeated wide immediate into a register"
   (about 30 B, independently verifiable), step two "predicate the chain arms".
   Both steps must pass the S215 `stk2` execution fixture, the 95 TU pin and
   `tests/run_o2preset_tests.py`; no existing assertion may be relaxed.

---

## 7. Not done and limitations

- Only `-O2` was measured; the gcc reference reuses S212 numbers and was not
  re-measured; `-O0/-O1/-O3` were not measured.
- The 200 B stub figure comes from assembling the stub body standalone, not
  from verifying byte-equality of its placement inside the whole TU object
  (pool words shared with other code could shift it by +-4 B).
- No ARM `objdump` is available on this host, so byte counts rely on the
  `ARKOBJ2` `code_len` and text rules, without an object disassembly check.
- Read-only: no source, test or pin change, no file deleted; the section 4
  saving is a shape estimate, not a post-implementation measurement.
