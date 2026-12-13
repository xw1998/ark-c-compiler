# S154: frame / spill headroom quantified — spills are already zero, the frame cost is down to the PUSH/POP floor (ceiling 59, < the 200 bar, no new mechanism)

**Conclusion**: measuring "frame (prologue/epilogue) and spill" as the next gain line shows there
is **no headroom left in the recommended configuration**:

- **Spill side**: with `-fopt-split -fopt-arghint -fopt-widepool` the value-form emitter reports
  **`nspill = 0` on all 187 functions** of the corpus (zero spilled values, zero spill stack
  accesses). The baseline's 5 spilling functions (145 slots, 580 B) include 110 slots in the
  *candidate* for `HAL_DMAEx_MultiBufferStart_IT`, but that candidate **loses the `-fopt-bot2`
  comparison to the stack-machine text and is discarded**. So the spill gain was already booked
  in S149's −235; **digging here yields 0**.
- **Frame side**: one `PUSH` per function and one `POP` per return path are the instruction-set
  floor. What remains movable is the frame adjustment `SUB sp` and the per-return `ADD sp`
  (88 instructions in the best arm). Two mechanisms can actually land:
  - **folding the frame into the `PUSH` list** — Thumb `PUSH/POP` encodes registers in ascending
    number order and the frame sits *below* the saved registers, so the extra registers must be
    numbered lower than every saved register (at most r0–r3, four words). Only frames ≤16 B
    qualify: **7 functions** corpus-wide, ceiling **14 instructions**;
  - **a shared epilogue** — only worth anything for functions with a frame: ceiling **45**
    (`Σ max(0, ADD−2)`).

  Together **59 instructions**, far below the 200 bar.

Therefore: **no new pass, no code change**. This document records the four-arm measurement, the
spill ledger, the frame ledger and the ceiling of both paths, and adds one closing row to the
candidate table in `docs/PHICOAL.md`.

## 1. Four-arm measurement

95 TUs, `-O2 -mcpu Cortex-M4`, `-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`; baseline is the
31+2 switches of `tests/run_chainfold_tests.py` (`PASSES + S16`) plus the BEST 12 switches.
`arkcc.exe` built from the `e6e2f32` sources.

| Arm | Instr | PUSH | POP | `SUB sp` | `ADD sp` | `[sp]` mem | `[r6/r7]` mem | framed fns | frame bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline (BEST 12) | 7,172 | 178 | 238 | 29 | 65 | 202 | 80 | 29 | 1,076 |
| +`-fopt-split` | 7,008 | 170 | 228 | 29 | 65 | 137 | 82 | 29 | 900 |
| +`-fopt-widepool` | 7,169 | 178 | 238 | 29 | 65 | 202 | 59 | 29 | 1,076 |
| **`+split+arghint+wide`** | **6,937** | **170** | **228** | **28** | **60** | **135** | **56** | **28** | **892** |

Three readings:

1. **`-fopt-widepool` alone is worth only 3 instructions** (7,172 → 7,169); its real contribution
   is pushing `[r6/r7]` accesses from 80 to 59 and, stacked on `split`, clearing the last spill
   slots (§2);
2. **`-fopt-split` drives both spills and frames**: frame bytes 1,076 → 900, `[sp]` accesses
   202 → 137;
3. of the 235 instructions the best arm saves, 18 are PUSH/POP, 6 are frame adjustments and 67
   are `[sp]` accesses — 91 in total are frame/spill shapes; the other 144 are elsewhere
   (edge copies and redundant MOVs, see `docs/EDGESPLIT.md`).

> Definition note: "frame bytes" is the sum of the `SUB sp, sp, #imm` immediates in the final
> text, one per function; "framed function" means at least one such `SUB`. `[sp]` accesses
> include **local-variable** traffic, not only spills; §2 separates them by frame-byte deltas.

## 2. Spill ledger

### 2.1 Per-function spills of the value-form candidate (temporary instrumentation, not committed)

One line `S154B <name> nv=<n> nspill=<n> local=<n> frame=<n>` right after `F.frame` is computed in
`ark_rmemit_function()`, printed only when `ARKCC_S154B=1`; all 95 TUs:

| Arm | Functions | Spilled values | Functions with spills | Candidate frame bytes |
| --- | ---: | ---: | ---: | ---: |
| baseline | 187 | 145 | 5 | 1,008 |
| `split+arghint+wide` | 187 | **0** | **0** | 432 |

The baseline's five spilling functions:

| Function | nv | nspill | local | frame |
| --- | ---: | ---: | ---: | ---: |
| `HAL_DMAEx_MultiBufferStart_IT` | 2,474 | **110** | 0 | 440 |
| `HAL_RCC_OscConfig` | 709 | 20 | 36 | 120 |
| `HAL_GPIO_Init` | 360 | 6 | 52 | 80 |
| `HAL_GPIO_DeInit` | 181 | 5 | 20 | 40 |
| `HAL_DMA_PollForTransfer` | 264 | 4 | 0 | 16 |

**The key cross-check**: the value-form candidate for `HAL_DMAEx_MultiBufferStart_IT` carries a
440 B frame and 110 spill slots in the baseline, yet **the final text is the stack-machine
version** (1,175 instructions, `PUSH {r4-r9, lr}` + `SUB sp, #52`) — `-fopt-bot2` compared and
kept the shorter one. Those 110 slots are therefore **never paid** in the baseline's final code.
That is exactly why candidate statistics must not be read as text cost: every conclusion here
rests on the final text, while the candidate count only answers "does the recommended
configuration still spill" — **187/187 are zero**.

### 2.2 Decomposing the frame bytes on the text side

`F.frame = (local_size + 4 * nspill + 7) & ~7`, and `local_size` is fixed by the source, identical
across arms, so **any frame-byte delta between arms is spill slots**:

| Arm | Frame bytes | Delta vs the "locals only" 892 B | Spill words |
| --- | ---: | ---: | ---: |
| baseline | 1,076 | +184 B | 46 words |
| +`split` | 900 | +8 B | 2 words |
| +`widepool` | 1,076 | +184 B | 46 words |
| `split+arghint+wide` | **892** | **0** | **0** |

Two independent lines of evidence (per-function `nspill`, frame-byte deltas) agree: **the spill
policy has zero headroom in the recommended configuration**. The 202 → 135 drop in `[sp]`
accesses is likewise concentrated in two functions: `HAL_RCC_OscConfig` 58 → 6 and
`HAL_DMA_PollForTransfer` 16 → 0.

## 3. Frame ledger: PUSH/POP are already at the floor

Frame instructions in the best arm (final text, 95 TUs, 216 functions):

| Quantity | Value | Can it shrink? |
| --- | ---: | --- |
| `PUSH` | 170 | one per function that uses a callee-saved register — the floor |
| `POP` | 228 | one per return path (`POP {..., pc}`) — the floor |
| `SUB sp, sp, #imm` | 28 | one per framed function |
| `ADD sp, sp, #imm` | 60 | one per return path; shareable via an epilogue |
| total | 486 | only §4's two mechanisms touch it |

`POP` (228) exceeds `PUSH` (170) by 58 — the price of multiple return paths; `ADD` (60) exceeds
`SUB` (28) by 32 from the same source. Those two deltas are the entire population a shared
epilogue can touch.

Beyond the value form, 10 functions still run on `r6/r7` frames (2,284 instructions, 56 `[r6/r7]`
accesses), led by `HAL_DMAEx_MultiBufferStart_IT` (1,175) and `HAL_DMA_IRQHandler` (332). That is
the "rme coverage / refusal reasons" line, not this one; this document leaves it alone.

## 4. Two landable mechanisms, 59 instructions in total

### 4.1 Folding the frame into `PUSH`: ceiling 14

`PUSH {r4-r9, lr}` + `SUB sp, #16` can become `PUSH {r0-r3, r4-r9, lr}`: the `SUB` goes away and
so does the `ADD` on every return path (`POP` keeps its count, it merely pops r0–r3 as well).

The hard constraint is the Thumb encoding: the `PUSH` register list maps ascending register
numbers to ascending addresses, and the frame sits **below** the saved registers, so the padding
registers must be numbered lower than every saved register. Once a function saves r4, only
r0–r3 qualify (four words, and the count must be even) — i.e. **frames ≤16 B only**.

Functions with a frame ≤16 B (best arm):

| Function | Frame | `ADD` | Saved by folding |
| --- | ---: | ---: | ---: |
| `HAL_SYSTICK_Config` | 4 | 1 | 2 |
| `HAL_NVIC_GetPendingIRQ` | 4 | 1 | 2 |
| `HAL_NVIC_GetActive` | 4 | 1 | 2 |
| `HAL_EXTI_IRQHandler` | 4 | 1 | 2 |
| `HAL_PWR_EnableBkUpAccess` | 12 | 1 | 2 |
| `HAL_PWR_DisableBkUpAccess` | 12 | 1 | 2 |
| `LL_SetFlashLatency` | 16 | 1 | 2 |
| **total** | | | **14** |

The other 21 framed functions have 20–84 B frames (`HAL_FLASH_IRQHandler` 84,
`SystemClock_Config` 80, `HAL_GPIO_Init` 56, `HAL_RCC_MCOConfig` 56,
`HAL_DMAEx_MultiBufferStart_IT` 52, …), which do not fit. **Ceiling 14.**

(Relaxing "must be numbered lower" would let high registers hold frame words, but then `POP` has
to restore them from high slots too — that is rewriting the frame as a push-style save, which
contradicts §3's floor and redefines the frame-offset rule; not this round's scale.)

### 4.2 Shared epilogue: ceiling 45

Converge all returns onto one `ADD sp` + `POP`, each return becoming `B .Lepi`. With R return
paths the gain is R − 2 (save R−1 `ADD`, pay one `B`, and the R−1 merged `POP`s cancel out —
zero gain without a frame, R−2 with one, where only the `ADD` merges).

Per function `Σ max(0, ADD − 2)` in the best arm:

| Function | Frame | `ADD` | Gain |
| --- | ---: | ---: | ---: |
| `HAL_RCC_OscConfig` | 40 | 18 | 16 |
| `HAL_RCC_MCOConfig` | 56 | 13 | 11 |
| `SystemClock_Config` | 80 | 12 | 10 |
| `HAL_PWREx_ControlVoltageScaling` | 24 | 5 | 3 |
| `HAL_RCCEx_PeriphCLKConfig` | 32 | 5 | 3 |
| `HAL_DMAEx_MultiBufferStart_IT` | 52 | 4 | 2 |
| `HAL_DMA_IRQHandler` | 40 | 2 | 0 |
| `HAL_FLASH_Program` | 32 | 2 | 0 |
| **total** | | | **45** |

(The baseline and `+widepool` arms both give 48; `-fopt-exit` already converges some exits, and
these are what is left.)

### 4.3 Sum

| Path | Ceiling | Bar |
| --- | ---: | --- |
| spill policy | **0** | 200 |
| frame folded into `PUSH` | 14 | 200 |
| shared epilogue | 45 | 200 |
| **total** | **59** | 200 |

**59 < 200**: under "gains below 200 instructions are not recommended into the pipeline and their
implementation is not kept", this round **adds no mechanism** and `backend_arm.c` stays at
`e6e2f32`.

## 5. Why the ceiling is this low (structural reasons)

1. **PUSH/POP is a per-function fixed cost**: a function using a single callee-saved register pays
   one `PUSH` + one `POP` even if its body is three instructions. 216 functions, 398 PUSH/POPs,
   1.8 per function on average — already the "save only what is used" floor
   (`-fopt-pushpop`, `-fopt-deadpush` do this).
2. **The `ADD`/`POP` counts follow the number of return paths**, not the allocator. Either converge
   exits (`-fopt-exit` is doing it; 45 left) or restructure control flow (not a peephole job).
3. **The frame-slot encoding constraint** pins "fold the frame into PUSH" at ≤16 B, while 21 of 28
   framed functions need 20–84 B — precisely those whose locals really live on the stack.
4. **Register supply is maxed out**: a 10-entry pool (12 wide), `RME_NREG 12` covering r4–r11 plus
   the usable part of r0–r3. Going lower on frames/spills means replacing the linear-scan
   allocation model — a different line, not this round.

## 6. Reproduction

```sh
# 1) four-arm text statistics (insn / PUSH / POP / SUB / ADD / [sp] / [r6,r7] / frames)
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/batch.py

# 2) per-function frame bytes (sum of the SUB sp, sp, #imm immediates)
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/fr.py \
    D:/AItools/tmp/b154_base_* D:/AItools/tmp/b154_best_*

# 3) shared-epilogue / frame-fold ceilings
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/tail.py
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/fold.py

# 4) per-function nspill of the value form (needs one S154B line after F.frame in
#    ark_rmemit_function; built temporarily to D:/AItools/tmp/s154/arkcc_s154b.exe,
#    then git checkout -- to restore)
ARKCC_S154B=1 arkcc_s154b.exe -target arm -O2 -mcpu Cortex-M4 ... -S -o x.s src.c
```

This round's scripts and corpus artefacts stay in `D:/AItools/tmp/s154/` (`batch.py`, `fr.py`,
`tail.py`, `fold.py`, `spm.py`, `s154b.py`), not committed; `src/backend/arm/backend_arm.c` has
been restored with `git checkout --` to `e6e2f32`, so the working tree carries no source change.

## 7. Decision

| Question | Answer |
| --- | --- |
| Does the recommended configuration still spill? | No: `nspill = 0` on 187/187 functions, frame delta 0 |
| What were the baseline's 145 spill slots worth? | Already inside S149's −235; the largest one (`HAL_DMAEx_MultiBufferStart_IT` value form) loses to `bot2` and is never paid |
| How much can frames still save? | PUSH/POP are at the floor; of the 88 frame adjustments, folding caps at 14 and a shared epilogue at 45 — 59 in total |
| Does it meet the 200 bar? | No, and the two mechanisms together cannot reach it |
| Did this round change code? | No. The instrumentation has been reverted; the sources match `e6e2f32` |

The next increment over armcc has to change lanes: replace the linear-scan allocation model
(register supply is the bottleneck), or move the 10 functions still on `r6/r7` frames (2,284
instructions) onto the value form (rme coverage / refusal reasons).
