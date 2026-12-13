# S157: constant pool — "pool 0 vs 391" was a counting artifact; the pool has long been in use (846 vs 391); headroom ceiling 185, does not clear the 200 bar (not implemented)

**Conclusion**: treating "constant pool 0 vs 391" as the next gain line turns up, first of all, that
**the 0 is a classifier bug**: arkcc has been emitting a literal pool all along, only in symbol form
`LDR rX, .Llit_N` + `.word`, while the S156 family classifier only recognised the direct
`LDR rX, [pc, #imm]` form and booked every arkcc pool load as ordinary `mem`. Recounted by symbol form:

- **arkcc pool loads 846, armcc 391** — arkcc does not "lack a pool", it loads **455 more than armcc**.
  The direction "recover 391" does not exist (§1).
- The pool channel not only exists, it has **already eaten the big chunk**: with `-fopt-litpool`
  (which lives in `BASE`) turned off, the whole corpus goes from **6,937 to 8,359 (+1,422)**. So the
  gain *realised* on this line is 1,422 instructions, not 391 waiting to be recovered (§2).
- What is left to squeeze out of "constants" is two small pieces:
  1. **15 MOVW/MOVT pairs are not pooled**, all inside 4 `__arkcc_init_globals` — they are
     `.arkdata`/`.arkdatasym` linker-patch values, which `-fopt-litpool` rejects by design (the
     halfwords get rewritten by the linker, so they cannot become pool loads) (§2.3);
  2. **458 repeated loads of the same constant** (181 sites, 62 functions). That is the **designed
     outcome** of "one `LDR` per use", not a defect: to load a constant fewer times it must live
     **resident in a callee-saved register**. The ceiling: **185** with per-constant PUSH/POP,
     only **149** with per-function shared PUSH/POP (§4).
- Hence the **optimistic ceiling on the constant line = 15 + 185 = 200, exactly the bar**, and both
  ends assume "zero extra MOVs, all high registers empty"; the net against armcc is smaller still.
  **It cannot clear the 200 bar**, so by the standing rule we **do not implement, do not change code** (§5).

## 1. Fixing the metric: `.Llit` *is* a pool load

S156's family table says `pool` = `arkcc 0 / armcc 391`. armcc is right: `fromelf -c` shows pool
loads as `LDR r0,[pc,#+16]`. But arkcc's emitter reaches 32-bit constants through a symbol reference:

```asm
    MOVW r1, #8192
    LDR  r0, .Llit_2_0_0      ; <- this is the pool load
    BL   HAL_GPIO_WritePin
    ...
    .align 4
.Llit_2_0_0:
    .word 0x40020800
```

S156's `classify()` tested `'[pc' in rest`, the symbol form did not match, and those 846 loads were
counted into `mem`. Recounting all 95 TUs by symbol form (best arm 6,937):

| Item | arkcc | armcc | note |
| --- | ---: | ---: | --- |
| total instructions | 6,937 | 5,625 | 1.233x |
| pool loads `LDR rX, .Llit_N` / `LDR rX,[pc,#]` | **846** | **391** | arkcc has 455 more |
| `MOVW` | 80 | 0 | 16-bit constants, one insn each, already the floor |
| `MOVT` (high half of 32-bit constants) | 15 | 0 | only `__arkcc_init_globals` left |
| pool data `.word` | 388 | — | data, not instructions |

So "the pool 0 vs 391 gap" is inverted in sign: **arkcc loads constants 455 instructions more often
than armcc**, and that is exactly the piece §4 measures.

## 2. The pool channel is in use and has eaten the big chunk

### 2.1 Real gain of `-fopt-litpool`: 1,422

`-fopt-litpool` lives in `BASE` (always on). Its rule: for a 32-bit constant used c times,
`MOVW+MOVT` costs 2c instructions; one load into the pool plus one `LDR` per site (a shared `LDR`
template) costs "1 per site + 1 word in the pool", saving **c−1** instructions. (The `4(c−1)` in the
original comment is a **byte** metric: instructions are 4 bytes, a pool entry is 4 bytes per
constant, so byte gain and instruction gain have the same shape.)

Direct comparison (same best arm, only this one switch flipped):

| Configuration | total instructions | pool loads | MOVW | MOVT |
| --- | ---: | ---: | ---: | ---: |
| BEST (litpool on) | **6,937** | 846 | 80 | 15 |
| BEST `-fno-opt-litpool` | 8,359 | 0 | 1,021 | 908 |

**1,422 instructions** is the gain this line has already delivered, matching the part of the 908
`MOVT`s that got pooled. In other words, "recover 391" was already done earlier in the S-series,
and it delivered more than 391.

### 2.2 `-fopt-constcache` delivers 0 today

`-fopt-constcache` (also in `BASE`) is designed to load a 32-bit constant used ≥5 times into r8-r11
once at function entry and use `MOV rD, rC` at each site. Its input is the **un-pooled** `MOVW/MOVT`
pair. Measured:

| Configuration | total instructions |
| --- | ---: |
| BEST | 6,937 |
| BEST `-fno-opt-constcache` | 6,937 |

No difference. Reason: litpool turns the pairs into `LDR` first, so constcache's candidate pairs no
longer exist on the corpus; and `--reloc-data` makes most 32-bit constants relocatable
`.arkdata` markers, which constcache poisons by design. So "add one more constant cache" is already
fully occupied by the pool path.

### 2.3 The 15 remaining MOVW/MOVT pairs

Only 15 `MOVT` survive, all in the `__arkcc_init_globals` of 4 TUs (`system_stm32f4xx.c` 7,
`stm32f4xx_hal.c` 4, `stm32f4xx_hal_dma.c` 3, `stm32f4xx_hal_flash.c` 1). These are **linker patch
values** for global initialisation (`.arkdata`/`.arkdatasym`) and litpool rejects them explicitly:
the linker rewrites the two halfwords of `MOVW/MOVT` in place, which a pool load cannot patch. They
could be rewritten (pool + one `LDR`), but the gain is exactly those 15, a corner.

## 3. Distribution of repeated loads: 458, concentrated in long stack-machine functions

Of the 846 pool loads, **458 are repeated loads of the same `.Llit` inside one function** (181
sites, 62 functions). Per function the distribution is very skewed:

| Function | repeated loads | arkcc/armcc total | note |
| --- | ---: | ---: | --- |
| `HAL_DMAEx_MultiBufferStart_IT` | **219** | 1,175 / 447 | long stack machine, one of S156's 9 stack-machine functions (30 spill lines) |
| `HAL_RCC_OscConfig` | 35 | 450 / 336 | value form |
| `HAL_FLASH_IRQHandler` | 22 | 139 / 77 | stack-machine IRQ (booked in S155) |
| `HAL_RCC_ClockConfig` | 18 | 155 / 112 | value form |
| `SystemCoreClockUpdate` | 12 | 80 / 43 | value form |
| the other 57 functions | 152 | — | mostly 1–5 each |

Drop `HAL_DMAEx_MultiBufferStart_IT` and repeated loads fall to 239, and the overall gap from 1,312
to 584. That is to say: **the "looks huge" part of the pool line is actually S155's stack-machine
coverage debt** (that function is 1,175 vs armcc's 447, a 728 gap; a constant-reuse pass cannot touch
its root cause).

Also, repeated loads are not all "wasted duplicates":
- the cheap subset — **same basic block, no call in between** — is only **71** (58 functions);
- the other 387 span branches (loops / conditional blocks); keeping a constant resident there means
  keeping it live across blocks, which costs register pressure.

## 4. Ceiling for keeping constants resident in registers

To load a constant once, the only mechanism is to **make it resident in a callee-saved register
(r8-r11)** and use that register directly as an operand at each site (not a `MOV` copy). The cost is
a PUSH/POP push (1 PUSH + 1 POP). For a constant used c times, gain = c (c `LDR`s saved) − 2
(PUSH/POP) − 0 (no copy) = c − 2; the entry load counts as "saves c−1", i.e. **c − 1 − 2 = c − 3**.

Corpus-wide pool-load frequency (counted per label; 1 = used once, not a candidate):

```
c=1: 207  c=2: 89   c=3: 30   c=4: 12   c=5: 20
c=6: 24   c=7: 1    c=9: 1    c=10: 4
```

Two ceilings:

| Model | formula | result |
| --- | --- | ---: |
| per-constant dedicated PUSH/POP (conservative, no sharing) | Σ max(0, c−3), c ≥ 4 | **185** |
| per-function shared PUSH/POP, ≤4 hottest constants per function | Σ(c−1 of the top-4) − 2 | **149** |

185 is the ideal "every constant owns its own PUSH/POP pair and every site turns into a zero-cost
register operand"; 149 is the realistic "several constants in one function share one PUSH/POP"
model (r8-r11 is only 4 registers). Both assume r8-r11 are entirely free — in practice
`-fopt-regalloc` already uses them for hot local slots, so often only 1–2 are actually available;
149 is closer to what could land.

## 5. Why it cannot clear 200

1. **The direction does not exist**: pool is not 0 but 846 vs 391 (arkcc more); the premise "recover
   391" is itself a counting artifact.
2. **The pool is already maxed**: `-fopt-litpool` delivers 1,422; `-fopt-constcache` delivers 0 on
   the corpus (candidates already pooled); the 15 remaining pairs are linker patch values, worth 15.
3. **Repeated-load ceiling 185 / 149**, both below 200; and the 219 repeated loads in
   `HAL_DMAEx_MultiBufferStart_IT` belong to S155 stack-machine coverage (that function is 728
   behind; the root cause is stack depth / refused value promotion, not constants).
4. **Together 15 + 185 = 200, exactly the bar**, with both ends assuming "zero extra MOVs + all high
   registers free"; the net will only be smaller.

Therefore: **do not implement, do not change `src/backend/arm/backend_arm.c`**; keep this document
and the readings in `docs/DEBT.md`, add one row to the `docs/PHICOAL.md` candidate table, and add a
footnote under the family table in `docs/ALLOCMODEL.md` §3 correcting the `pool 0` metric.

## 6. Reproduction

- Script `D:/AItools/tmp/s157/pool.py` (first version; its classifier still judges the pool by `[pc`)
  plus the symbol-form recount of this section (inline in the session; also saved as `recount.py`
  under `D:/AItools/tmp/s157/`).
- Metric: `corpus_build`, best arm `BASE + BEST` (31 + 2 + 12 + split/arghint/widepool),
  `COMMON=['-D','STM32F401xE','-D','USE_HAL_DRIVER','--reloc-data']`.
- Pool detection (corrected): `LDR*/LDRB*/LDRH*` whose operand contains `.Llit` or `=` is a pool
  load; `.word` is pool data and not counted as an instruction.
- armcc: `D:/MDK/core/ARM/ARMCC/bin/armcc.exe --cpu Cortex-M4 --c99 -O2 -c` + `fromelf -c`; **must
  set `TMP=TEMP=TMPDIR=D:/AItools/tmp`**, otherwise armcc fails to create its temp asm under
  `C:\Windows\` (and silently reports a wrong total of 4,575). Correct totals: 5,625 all / 391 pool.
- Control experiments: `-fno-opt-litpool` (8,359), `-fno-opt-constcache` (6,937),
  `-fno-opt-remat` (7,045 / pool 909), `-fno-opt-widepool` (6,978 / pool 850).

## 7. Decision and what comes next

- **Decision**: S157 changes no code; adds this document and `.en.md`, one paragraph each to
  `docs/DEBT.md`/`.en.md`, one row each to the `docs/PHICOAL.md`/`.en.md` candidate tables, and a
  footnote to `docs/ALLOCMODEL.md` §3.
- **What it means going forward**: the constant/pool line is closed here — pooling is implemented
  (−1,422), the constant cache has no candidates, and the constant-in-register ceiling is 185.
  **To clear 200 the dimension must change** (the whole IR / expression materialisation model, or a
  combination such as 64-bit / indirect calls); the single-instruction cracks have all been measured.
