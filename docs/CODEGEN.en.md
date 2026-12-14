# S161: per-function code generation — only 50 instructions behind 0.418 asm/IR op, cannot clear the 200 bar (not implemented)

**Conclusion**: Driving "how many Thumb instructions one IR op expands into" to its floor buys
**at most 50 instructions** (6,937 → 6,887, −0.72%); 8 of those are MMIO volatile reads that
**must not be removed**, so the truly removable set is **42**. All the relevant switches already
in the tree, enabled together, measure **−36**. Closing the armcc gap needs **−1,312 (−18.9%)**,
26× more than this dimension can offer. Therefore it **cannot clear the 200 bar**; this round
changes no `src/` or `include/` code, only this document and its Chinese counterpart.

| Quantity | Value |
|---|---:|
| Current metric (Best 15 arm, 95 TUs, `-O2`) | 6,937 |
| armcc 5.06u7 on the same corpus | 5,625 (`.text` 5,157 + `__rev16/__revsh/__rrx` helpers 468) |
| Gap | 1,312 (1.233×, needs −18.9%) |
| IR ops (212 functions) | 16,588 |
| Expansion rate | 6,937 / 16,588 = **0.418** asm/op |
| Strictly removable (CFG liveness, corrected) | **50** (42 removable + 8 volatile reads) |
| Best measured switch arm | **−36** (nine-in-one `bt2`; `ubfx` −22, `gvn` −13, `bittest` −1, rest 0) |

## 1. What this dimension is

"Per-function code generation" is the step after the IR is frozen: turning one function's IR into
Thumb — instruction selection, register allocation, stack slots and prologue/epilogue, constant
materialisation, branch shapes, dead-instruction recycling. It is a sibling of the four dimensions
already closed, not a repeat of them:

| Dimension | Round | Result |
|---|---|---|
| Text / constant pool | S157 | pool 0 vs 391; part of the 455 recoverable, still short of 200 |
| Allocation model | S156 | beyond linear scan: 120 headroom |
| Whole IR / expression materialisation | S158 | 16,588 ops → 6,937 (0.418); reaching 5,625 needs −19.0% expansion; strictly foldable text shapes 60 / loose 176 |
| Calling convention / ABI | S159 | marshalling tail 290 vs 157, reclaimable 69 (net 40) |
| Cross-function IPO/LTO | S160 | best whole-program arm −6, inlining +30 … +188 |
| **Per-function code generation** | **this S161** | **strictly removable 50 (removable 42), best switch arm −36** |

The first four measure *what the IR looks like*; this one measures *whether the same IR can be
shorter*. Since S158 pinned the ratio at 0.418, the only question here is: **how many instructions
can 0.418 still give up without touching the IR**.

## 2. Corpus and metric

- Corpus: 95 `.c` files under `examples/ark_test/{Core/Src, Drivers/STM32F4xx_HAL_Driver/Src}`,
  identical to S149–S160 (`corpus_units()` in `tests/run_chainfold_tests.py`).
- Compile: `-target arm -O2 -mcpu Cortex-M4 -D STM32F401xE -D USE_HAL_DRIVER --reloc-data` plus the
  **Best 15 arm** (`-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat
  -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch -fopt-isel2
  -fopt-boolfold -fopt-split -fopt-arghint -fopt-widepool`); counting matches the gate (instruction lines only).
- IR side: `ARKCC_DUMP_IR=1` writes the stack-machine IR to **stderr**, header
  `irfunc NAME params= locals= ops=`, body lines `^\s+\d+\s+([A-Z_0-9]+)\s`. All 95 exported:
  212 functions, 16,588 ops.
- armcc side: `D:/MDK/core/ARM/ARMCC/bin/armcc.exe` (5.06u7 build 960) + `fromelf -c`, same 95 TUs,
  same `-D` set, `-O2` (armcc 5.06 has no `--lto`).
- Scripts live in `D:/AItools/tmp/s161/` and are not committed (`mk.py` reproduces 6,937,
  `dump.py` exports IR, `extra.py` runs the extra arms, `live6.py` strict liveness, `blk3.py` block-local cross-check).

## 3. How 0.418 breaks down

The IR is a stack machine: 26 op classes, 16,588 ops.

| Class | Count | Share | Existing fold channel |
|---|---:|---:|---|
| `PUSH_INT` | 4,946 | 29.82% | `isel2`, `widepool`, `remat` |
| `BINARY` | 2,615 | 15.76% | `chainfold`, `bot2`, `isel2` |
| `LABEL` | 1,719 | 10.36% | `deadblk`, `brclean` |
| `PUSH_VAR` | 1,427 | 8.60% | `addrfold`, `ldhoist` |
| `LOAD_IDX` | 1,119 | 6.75% | `ldhoist`, `remat` |
| `JMP` / `JZ` | 741 / 659 | 8.44% | `brclean`, `logbranch` |
| `POP` | 654 | 3.94% | `pushpop` |
| `STORE_IDX` / `STORE` | 571 / 363 | 5.63% | `spill`, `addrfold` |
| `RETURN` | 299 | 1.80% | `arghint` |
| `FUNC_BEGIN/END` | 212 / 212 | 2.56% | prologue/epilogue |
| `DUP` / `GETARG` / `CALL` | 203 / 203 / 201 | 3.66% | `arghint`, `pushpop` |
| remaining 11 classes | 603 | 3.64% | — |

One warning up front: **these 26 classes are not linearly additive yields**. An ordinary
least-squares fit gives R²=0.9964 but negative coefficients (`LOAD_IDX` −1.36, `STORE_IDX` −1.78,
`JZ` −0.34, `GETARG` −0.92) — a stack machine is naturally collinear (`PUSH_VAR → LOAD_IDX → BINARY`
always travel together), so regression coefficients **cannot be used as per-class yields**.
This document therefore uses only two provable routes: **per-function paired diff** (§4) and a
**census of provably removable instructions** (§5–§6).

## 4. Per-function paired diff: the overspend sits in 102 functions

Pair both disassemblies by function name (184 pairs, same TU, same name):

| Statistic | Value |
|---|---:|
| Net arkcc vs armcc over paired functions | 6,570 vs 5,157 = **+1,413** |
| Functions where arkcc is longer | 102, gross **+1,559** |
| Functions where arkcc is shorter | 29, gross **−146** |
| Identical | 53 |
| arkcc-only out-of-line functions (armcc inlined them away) | 26 / **367 insns** |

Two metric corrections must be stated first, otherwise 6,937 vs 5,625 is misread:

1. **armcc's 468 instructions are not code, they are helpers**: every TU carries out-of-line copies
   of `__rev16/__revsh/__rrx` (156×3); arkcc emits none. Comparing against `.text` = 5,157 is the
   like-for-like count.
2. **arkcc keeps 26 functions out of line**: `NVIC_DecodePriority` 31, `NVIC_EncodePriority` 29,
   `FLASH_OB_UserConfig` 23, `SysTick_Config` 21, `__NVIC_GetPendingIRQ/GetActive/GetPriority` 16 each …
   367 instructions total. Every one of them **has real `BL` call sites** (not dead code); armcc
   inlined them and left no body. Under §4's metric this overspend is structural — the only way to
   erase it is inlining, and S160 already showed inlining loses on this corpus (copying a 3-insn body
   into 68 sites = +136).

The flexible part lives in the 102 "longer" functions; the head of the list:

| Function | arkcc | armcc | Diff |
|---|---:|---:|---:|
| `HAL_DMAEx_MultiBufferStart_IT` | 1,175 | 983 | **+192** |
| `HAL_DMA_IRQHandler` | 332 | 171 | **+161** |
| `HAL_RCC_OscConfig` | 450 | 336 | +114 |
| `HAL_GPIO_Init` | — | — | +77 |
| `SystemCoreClockUpdate` | 106 | 43 | +63 |
| `HAL_FLASH_IRQHandler` | — | — | +62 |
| `HAL_GPIO_DeInit` | — | — | +60 |
| `HAL_DMA_PollForTransfer` | — | — | +57 |
| `HAL_RCC_GetSysClockFreq` | — | — | +49 |
| `DMA_CheckFifoParam` / `HAL_RCC_ClockConfig` | — | — | +37 / +37 |

The deficit side is only 29 functions / −146 in total, led by `HAL_NVIC_GetPriority` −20,
`HAL_NVIC_SetPriority` −13, `HAL_SYSTICK_Config` −12, `HAL_NVIC_GetPendingIRQ/GetActive` −10 each.
In other words: **the overspend is structural — bigger functions overspend more — not one bad
instruction class.**

## 5. Strict shape census: 145 text-level foldables, few truly removable

Matching shapes instruction by instruction on the Best arm, after correcting the classifier
(`NODEST` excludes non-writing instructions, conditional writes inside `IT` blocks handled
separately, `MOVT` treated as read-modify-halfword, blocks split on `.type/.size` **and** local labels):

| Shape | Count | Note |
|---|---:|---|
| `ubfx` (`AND` contiguous mask + `LSR` trailing zeros → `UBFX`) | 14 | two become one, saves 14 |
| `redundant_ext` (`LDRB` followed by same-value `UXTB`) | 31 | one removable, saves 31 |
| adjacent `sp_store` / `sp_load` same slot | 3 | saves 3 |
| `self_move` / `branch_to_next` | 0 / 0 | already eaten by `peep` / `brclean` |
| block-local `dead_def` (written, overwritten before read; after IT/MOVT/RMW fixes) | **64** | cross-checked against §6's liveness metric |

`-fopt-ubfx` exists and measures **−22** (more than the census's 14, because it also perturbs
downstream isel); it is *not* in the Best 15 arm because the net is too small and it occasionally
goes backwards on large functions (turning `AND`+`LSR` into `UBFX` can cost a later `LSL` fold, net +8).

## 6. Strict liveness dead writes: 50, of which 8 are unremovable

Recomputed with CFG + register liveness (per-function blocks, `IT` blocks recognised, `MOVT` as
read-modify, local labels as block starts, **`r0` live at function exit**):

| Metric | Result | Note |
|---|---:|---|
| Loose count (no return-value rule, no IT split, `MOVW/MOVT` treated as plain writes) | 411 | `dead_write` 353 + `dead_load` 58 |
| of which "return-value placeholders" (`MOV r0, #k` right before `POP {…, pc}` / `BX lr`) | 168 | **unremovable** |
| of which `MOVEQ/MOVNE` paired assignments inside `IT` blocks | 20 | **unremovable** (mutually exclusive paths) |
| of which `MOVW/MOVT` constant pairs | 15 | removed by read-modify semantics |
| of which block merging caused by un-split function boundaries / local labels | ~60 | removed by parser fix |
| **Strict total** | **50** | 36 `dead_load` + 14 `dead_write`, spread over 13 functions |

Composition of the strict 50:

| Category | Count | Removable |
|---|---:|---|
| duplicate stack reload (`LDR r12, [sp, #72]` twice in a row) | 12 | yes |
| literal-pool load (`LDR r0, .Llit_…` loaded and dropped) | 14 | yes |
| dead register write (`MOV r7, #8` never read) | 14 | yes |
| MMIO volatile read (`LDR r5, [r6, #8]`, base from a peripheral pointer) | 8 | **no** (reads have side effects) |
| Total | 50 | removable **42** |

Highly concentrated: `HAL_DMAEx_MultiBufferStart_IT` 16, `HAL_DMA_IRQHandler` 15, the other 11
functions 1–2 each. Those two are also #1 and #2 on the §4 overspend list — the waste is two faces of
one thing: **stack-machine materialisation → spill → reload → overwrite**.

## 7. Measured switches: best is −36

Enabling the 9 relocation-related `-fopt-*` switches individually and then all together, same 95 TUs:

| Arm | Count | vs 6,937 |
|---|---:|---:|
| Best 15 (baseline) | 6,937 | — |
| `+ -fopt-ubfx` | 6,915 | **−22** |
| `+ -fopt-gvn` | 6,924 | −13 |
| `+ -fopt-bittest` | 6,936 | −1 |
| `+ -fopt-deadins` | 6,937 | 0 |
| `+ -fopt-deadpush` | 6,937 | 0 |
| `+ -fopt-copyprop` | 6,937 | 0 |
| `+ -fopt-live` | 6,937 | 0 |
| `+ -fopt-peep` | 6,937 | 0 |
| `+ -fopt-bitmask` | 6,937 | 0 |
| nine-in-one `bt2` | 6,901 | **−36** |

Two notes:

- `deadins` / `deadpush` / `copyprop` / `live` all measure **0** — not because they are missing, but
  because those channels are **already in the default pipeline**; enabling them again reproduces the
  same bytes.
- The nine-in-one is −36, not the sum of the parts (which would be −36 plus overlap): these channels
  **compete for the same instructions**, so there is no "turn everything on and add it up" headroom.

## 8. Why it cannot clear the 200 bar

Three independent lines of evidence point the same way:

1. **Provably removable ceiling = 42** (strict 50 minus 8 volatile reads). That is the ceiling of
   "delete instructions without changing the IR" — 0.61% of 6,937.
2. **Measured ceiling of implemented switches = 36** (nine-in-one). Ceiling and measurement sit close
   together: this line is not unimplemented, it is simply out of material.
3. **Closing the gap needs −1,312 (18.9%)**. Even rewriting all 102 overspending functions to armcc's
   shape would mean replacing the whole "stack-machine materialisation → spill → reload" pattern —
   that is S158's dimension (change the IR/expression model, not the codegen), and S158 already
   measured it: reaching 5,625 requires pushing the expansion rate from 0.418 to 0.339, with only
   60 (strict) / 176 (loose) foldable text shapes available.

Put differently: 0.418 is **not inflated**. Of the 16,588 IR ops, `PUSH_INT` is 29.8%, `LABEL` 10.4%,
prologue/epilogue 2.6% — those are shape costs. What genuinely floats as "extra instructions"
(dead writes + foldable shapes + redundant extensions) sums to **42 + 14 + 31 + 3 = 90**, and
`ubfx` and `redundant_ext` partially overlap with the dead-write set, so the realistic band is
**50–90**.

## 9. Reproduce

Temporary scripts (not committed, under `D:/AItools/tmp/s161/`):

```bash
# 1) reproduce the Best 15 baseline 6,937
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe -X utf8 mk.py
# 2) export IR (ARKCC_DUMP_IR=1 goes to stderr) and copy asm alongside
... dump.py
# 3) run the 9 extra switch arms
... extra.py            # writes arm_<tag>/*.s + armtot.json
# 4) strict liveness dead writes (return value live / IT blocks / MOVT read-modify /
#    local labels as block starts / .size ends the function)
... live6.py            # corrected metric: 50
# 5) block-local cross-check
... blk3.py             # 64
```

Counting matches the gate (`tests/run_chainfold_tests.py:insn_count()`).

## 10. Decision and follow-up

- **Not implemented**: the entire realisable gain of this dimension (42) is under a quarter of the
  200 bar. Per the standing rule — "gains below the 200 bar do not enter the recommended pipeline;
  record honestly, change no code" — this round changes zero lines in `src/` or `include/`.
- `-fopt-ubfx` stays off by default: −22 is below the bar and it can fight downstream folds on large
  functions (net +8 has been observed).
- The nine-in-one `bt2` (−36) likewise stays out of the recommended pipeline, same reason.
- With this, **the text layer (S157), allocation layer (S156), IR materialisation layer (S158),
  ABI layer (S159), whole-program layer (S160) and per-function codegen layer (S161) are all
  measured and closed**. What remains is either accepting 1.233× or going back to the structural
  layer and rebuilding the IR (0.418 → 0.339). The latter is not "an optimisation", it is a model
  swap and needs its own plan.
