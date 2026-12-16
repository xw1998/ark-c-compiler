# S178: source-level/IR-level expression evaluation model or codegen-model replacement — criteria frozen first, then net ceiling (extreme gross union 564 -> 5,592, only 33 below armcc and under zero-cost assumptions; not a valid projectable net ceiling; stays closed, no source change)

**Bottom line**: after S177 closed S8b, this round follows the previous recommendation and formally
pre-registers and evaluates the last avenue: a **source-level/IR-level expression evaluation model,
or replacing the codegen model** (frozen criteria unchanged: reaching armcc 5,625 needs a proven net
saving of **>=531**; historical 5,619 bar >=537; any single channel <200 does not enter the
recommended pipeline). On the current best combo baseline of **6,156** instructions:

- **The current IR is still stack-machine form**: `ARKCC_DUMP_IR=1` over 95 TUs gives **212
  functions / 16,588 ops**; top op frequencies `PUSH_INT` 4,946, `BINARY` 2,615, `LABEL` 1,719,
  `PUSH_VAR` 1,427, `LOAD_IDX` 1,119. Value-form coverage is 211/212 (only
  `HAL_RCC_GetSysClockFreq` rejected for 64-bit). Per-class gaps vs armcc are `logic` +210,
  `immmov` +201, `pushpop` +157, `load` +118, `immconst` +94, `movreg` +90 — the main gap of an
  expression-evaluation/materialisation model.
- **New S178 model buckets (deduplicated per instruction)**: IT boolean-materialisation folding
  **51** (14 sites; overlap S177 3, new 48), constant reuse text ceiling **119** (26 functions / 59
  values; overlap 16, new 103), free physical register backed **110** (new 96, 9 with no free
  register; point liveness 109, same-block liveness only 17), `MOVW+MOVT->LDR literal` **15** (all
  in `__arkcc_init_globals`, byte-neutral), `SHIFT+AND->UBFX` **3**, in-block global load/ALU CSE
  new **0** (1/5 already covered by S177), other selection buckets 0.
- **Extreme gross union**: S177 strict set 381 + S178 net new 162 = **543**, plus epilogue scalar 21
  = **564** -> 6,156 - 564 = **5,592**, only **33 instructions (0.59%)** fewer than armcc 5,625.
  This is an **illegal gross** that treats constant reuse as zero-cost, ignores cross-block
  liveness, charges no new register save, ignores `MOVW/MOVT` literal bytes, and keeps all of S177's
  loose assumptions (volatile-unaware load CSE, 14 raw single-use immediate, 21 epilogue scalars).
- **Liveness-constrained views**: free-backed 109 -> union 545 -> **5,611** (only 14 spare);
  same-block liveness 17 -> union 460 -> **5,696**, still **71** more than armcc; S177 strict
  **402 -> 5,754** (129 more).
- **Verdict**: the largest single new bucket is 119 < 200; gross 564 exceeds 531 by only 33, so any
  real cost (9 constants with no free register, cross-block liveness, call-save, literal bytes,
  pass-interaction recount, volatile fix) drops below the bar. **S178 stays closed: not started,
  not implemented, no new switch, no source change.** armcc still not beaten: 6,156 / 5,625 =
  **1.094x** (531 more, +9.4%). No source change this round, full `make test` not run.

| Quantity | Value |
|---|---:|
| Baseline (S173 best combo, 95 TU, `-O2`) | **6,156 insns** / 257,636 bytes |
| armcc `-O2` (official incl. 468 helper bodies; entities 5,157) | **5,625 insns** |
| Net saving needed for 5,625 / for 5,619 | **531 / 537** |
| S177 strict union (incl. epilogue 21) | **402** -> 5,754, 129 more |
| S178 net new (dedup) | **162** (IT 48 + const free 96 + MOVW 15 + UBFX 3) |
| Extreme gross union (incl. epilogue 21) | **564** -> 5,592, only 33 fewer (zero-cost, illegal) |
| Liveness / same-block liveness | **545 -> 5,611** (14 spare) / **460 -> 5,696** (71 short) |
| Verdict | **not a valid net ceiling; S178 closed, not implemented, no source change** |

## 1. Frozen criteria (fixed before measurement, carried over from S176/S177 and RA_MODEL §5)

1. **Official bar**: the static ceiling must prove a net saving of **>=531** (6,156 - 5,625) and no
   byte growth; historical S8b bar >=537 (6,156 - 5,619).
2. **Per-channel bar**: any channel worth **<200** does not enter the recommended pipeline; it is
   left off by default (opt-in) or honestly not implemented.
3. **Implementation gates if started**: `OFF IS OFF` byte-exact; zero growing units; differential
   execution identical; trimmable with no un-trimmable dependency (new switches carry the `C3900U`
   comment); honest reporting; baseline 6,156 unchanged; correctness five and anti-false-green
   three carried over from `RA_MODEL.md` §5.
4. **Boundary statement**: these are static measurement ceilings on the current 6,156 assembly
   corpus, not a general impossibility proof. Every bucket uses relaxed assumptions (no cross-block
   liveness, no allocation pressure, no new save/byte cost), only to decide whether investing in a
   source-level/IR-level expression evaluation model or a codegen-model replacement is worthwhile.

## 2. Current model and corpus readings

- Assembly baseline: `D:/AItools/tmp/s174/base_combo/*.s` (95 TU, **6,156 insns / 257,636 bytes**);
  armcc side `D:/AItools/tmp/s159/asm_arm/*.s` (after filtering `__asm__*` helper bodies **5,157**;
  official 5,625 includes 468 helper-body insns).
- Per-class diff (ALL 6,156 vs 5,157 = +999; 186 paired functions 5,799 vs 5,157 = +642):
  `logic` 600/390 +210, `immmov` 590/389 +201, `pushpop` 311/154 +157, `load` 838/720 +118,
  `immconst` 94/0 +94, `movreg` 308/218 +90, `store` 603/532 +71, `branch` 1274/1203 +71,
  `spill_load` 53/6 +47, `cmp` 508/479 +29, `it_nop` 27/1 +26, `extend` 72/46 +26; classes below
  armcc: `addsub` -71, `shift` -36, `other` -19, `ldrlit` -11, `spill_store` -6.
- Per-function gap top: `HAL_RCC_OscConfig` +78 (414/336), `HAL_DMA_IRQHandler` +69 (240/171),
  `HAL_GPIO_Init` +61 (216/155), `HAL_DMA_PollForTransfer` +57 (164/107), `HAL_GPIO_DeInit` +55
  (149/94), `SystemCoreClockUpdate` +52, `HAL_RCC_GetSysClockFreq` +44, `DMA_CheckFifoParam` +37.
- Current IR: stack-machine IR 212 functions / 16,588 ops (largest
  `HAL_DMAEx_MultiBufferStart_IT` 3,336 ops); op frequencies `PUSH_INT` 4,946, `BINARY` 2,615,
  `LABEL` 1,719, `PUSH_VAR` 1,427, `LOAD_IDX` 1,119, `JMP` 741, `JZ` 659, `POP` 654, `STORE_IDX`
  571, `STORE` 363, `RETURN` 299, `DUP` 203, `GETARG` 203, `CALL` 201, `UNARY` 126, `TRUNC` 126,
  `JNZ` 56, `PUSH_GLOBAL_ADDR` 52, `PUSH_ADDR` 28, `PUSH_GLOBAL` 22, `DIV` 14, `STORE_GLOBAL` 13,
  `64BINARY` 5, `CDECL64` 2.
- Value-form coverage: `docs/MEM2REG.md` records 211/212 (only `HAL_RCC_GetSysClockFreq` rejected
  for 64-bit); `docs/ALLOCMODEL.md` records zero spills for the value-form allocator on the whole
  corpus (`taken=189/left=23/spill_vals=0`); the remaining stack-machine functions include
  `HAL_DMA_IRQHandler`, `HAL_DMAEx_MultiBufferStart_IT`, `HAL_FLASH_IRQHandler`.

## 3. S178 new model buckets

Reproduction scripts (read-only, not committed): `D:/AItools/tmp/s178/cls178.py` (per-class),
`gaps.py` (per-function), `dumpir178.py` / `irstats.py` (IR dump/stats), `probe178.py` /
`probe2.py` (corpus and IT survey), `s178b.py` (new buckets), `conststrict.py` / `constcost.py` /
`constfree.py` (constant views), `final178.py` (exact union), `live178.py` (point-liveness
sensitivity).

| Bucket | Insns | Overlap S177 | Net new | Notes |
|---|---:|---:|---:|---|
| IT boolean fold | **51** | 3 | **48** | 14 sites: `CMP; ITE; MOV #1; MOV #0; CMP #0; Bcc` -> `CMP; Bcc` (saves 4) or `CMP; ITE; MOV; MOV; CBZ` -> `CMP; Bcc` (saves 3); in `HAL_DMA_PollForTransfer`, `HAL_FLASHEx_Erase`, `HAL_GPIO_Init`, `HAL_GPIO_DeInit`, `LL_PLL_ConfigSystemClock_HSI/HSE` etc. |
| Constant reuse (text ceiling) | **119** | 16 | 103 | 26 functions / 59 values; later same-value `MOV #imm` in a function (ABI/branch/IT/PUSH/return uses excluded); 13 call-containing functions account for 72, no-call 47; no register cost charged |
| Constant reuse (free-backed) | **110** | 14 | **96** | requires an existing untouched r0-r11 across `[anchor+1, last_use]` (BL implicitly clobbers r0-r3/r12/lr); 9 have no free register |
| Constant reuse (point liveness) | **109** | 14 | 95 | plus approximate dead-before-anchor / dead-after-last-use liveness; same-block constrained only **17** (new 10) |
| `MOVW+MOVT->LDR` literal | **15** | 0 | **15** | all in `__arkcc_init_globals`; saves 1 insn each but 8 bytes of insns become 4-byte LDR + 4-byte literal, **byte-neutral**, and needs 1020B PC-relative reach |
| `SHIFT+AND->UBFX` | **3** | 0 | **3** | `__NVIC_SetPriority` x2 (`LSL #4; AND #255`), `HAL_RCCEx_GetPeriphCLKFreq` x1 (`LSR #28; AND #7`) |
| In-block global load/ALU CSE | 1 / 5 | 1 / 5 | **0** | `HAL_DMA_Init` load 1 + `UXTH/UXTB` 5, all already covered by S177 |
| Other selection buckets | 0 | 0 | 0 | redundant extend, double AND, MOVW+mask+UBFX all 0 |

## 4. Union, cost and verdict

| View | Dedup core | With epilogue | Result | vs armcc 5,625 |
|---|---:|---:|---:|---:|
| S177 strict union | 381 | 402 | **5,754** | 129 more |
| S177 + text constant 119 + IT | 532 | **553** | **5,603** | 22 fewer |
| S177 + free constant 110 + IT + MOVW 15 + UBFX 3 | 543 | **564** | **5,592** | 33 fewer |
| S177 + liveness constant 109 + IT (no MOVW/bytes) | 524 | 545 | **5,611** | 14 fewer |
| S177 + same-block liveness constant 17 + IT | 439 | 460 | **5,696** | 71 more |
| S177 strict + IT only (no constants) | 429 | 450 | **5,706** | 81 more |

- Under the frozen bar (net saving >=531), only the extreme gross 564 and liveness 545 clear it on
  paper, by **33 / 14 instructions (0.6% / 0.25%)**; neither charges: the 9 constants with no free
  register (needing a new register, cross-call save or spill), cross-block/cross-branch liveness
  (strict same-block falls to 5,696, 71 short), `MOVW/MOVT` literal bytes 15x4B and 1020B range, or
  the interaction recount of `pushpop/spill/remat/ldhoist/gvn/poolreload` after a model change
  (already noted in S177).
- Single-channel gains: IT 51, constants 119 (free 110), MOVW 15, UBFX 3 — **all <200**, so none may
  enter the recommended pipeline.
- Verdict: **S178 closed** — not started, not implemented, no new switch (no `-fopt-*`), no source
  change; current best combo remains 6,156 insns / 257,636 bytes vs armcc 5,625, **armcc still not
  beaten** (1.094x, 531 more, +9.4%). No source change, full `make test` not run (`OFF IS OFF` and
  baseline unchanged).
