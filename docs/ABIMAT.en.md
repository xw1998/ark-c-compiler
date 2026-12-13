# S159: the calling-convention/ABI side — argument/return materialisation reclaims 69 instructions (net +40), far below the 200 bar (not implemented)

**Conclusion**: measuring the "calling-convention/ABI side" as a dimension of its own, it cannot supply 200
instructions.

- **The size of call-site materialisation**: across 212 functions and the Best arm's 6,937 instructions,
  the "marshalling suffix" — the contiguous run of instructions right before a `BL` that writes `r0-r3` or
  pushes to the stack — totals **290** (armcc: 157), **4.2%** of the text (armcc 2.8%), averaging **1.59**
  per call (armcc 1.03). That is the **whole pot** of this dimension, but most of it is "the argument value
  had to be computed anyway", not recoverable waste (§2).
- **The genuinely recoverable subclasses** (source / result dead or non-live after the call), counted per
  instruction over **184 common functions**: arkcc **69**, armcc under the same metric **29**, **net +40**.
  Breakdown: argument moves whose source is dead 34, callee entry parameter copies 12, return moves 10,
  return value stored straight to the stack 7, stored then reloaded 3, dead return moves 3 (§3, §4).
- **Neither 69 nor 40 is anywhere near 200**, yet reaching 5,625 from 6,937 means cutting **1,312 (18.9%)**;
  69 is only 5.3%. And the single most important step on this road — keeping a value resident in `r0-r3`
  across a call — was already measured at **+3 (a regression) and reverted** in `docs/CALLKEEP.md` (S147).
  Argument-register hints (`docs/ARGHINT.md`, S143) are implemented, tail calls (`docs/TAILCALL.md`) are
  implemented, and indirect calls (`docs/CALLIND.md`, S151) measured 0. The low-hanging fruit is picked; the
  residual is exactly these 69 (§5).
- Therefore it **cannot clear the 200 bar**; by the standing rule we **do not implement, do not change code**,
  and only keep this document and `.en.md` (§7).

## 1. What this dimension is, and why arghint/callkeep/tailcall are already picked

"The calling-convention/ABI side" means two things: **the cost of placing actual arguments into `r0-r3` (or
the stack) at the call site**, and **the `MOV` cost of moving the result out of `r0` to where it is really used
at the return point**. Under ARM AAPCS, arguments travel in `r0-r3` and results in `r0`; if the compiler can
make a value "already where it belongs", it saves a move; otherwise it inserts a `MOV`.

This layer has been attacked three times before, each landing below 200 or at a regression:

| Direction | Document | Conclusion |
|---|---|---|
| Argument-register hints (prefer `r0-r3` for values) | `docs/ARGHINT.md` (S143) | implemented (`-fopt-arghint`) |
| Keep values resident in `r0-r3` across calls | `docs/CALLKEEP.md` (S147) | measured **+3**, a regression, reverted |
| Tail calls | `docs/TAILCALL.md` | implemented |
| Indirect calls | `docs/CALLIND.md` (S151) | measured **0** |

So this round does not ask "should we add register hints"; it asks how much **residual moving** is left: within
the call-site marshalling suffix, how many `MOV`s have a source that is already dead (pure waste); at the return
point, how many `MOV rD,r0` have a result that is used immediately or not at all. Those two subclasses are the
reclaimable amount (§3, §4).

## 2. The size of call-site materialisation (whole corpus)

Measured with the "contiguous marshalling suffix" definition (`abi4.py`): scanning back from each `BL` until an
instruction that is not "writes `r0-r3` or `PUSH`/`STR` through `sp`", that run is the argument setup of the call:

| Metric | arkcc | armcc |
|---|---:|---:|
| `BL` calls (all 212/186 functions) | 182 | 153 |
| total marshalling-suffix instructions | **290** | **157** |
| of which `LDR` (load argument from memory) | 63 | 33 |
| of which `MOV #imm` (immediate setup) | 43 | 20 |
| of which `MOV reg` (register move) | 80 | 56 |
| of which `ALU` (computed straight into `r0-r3`) | 94 | 24 |
| of which stack store (`PUSH`/`STR [sp]`) | 10 | 24 |
| average per call | 1.59 | 1.03 |
| share of text (/6,937, /5,625) | 4.2% | 2.8% |
| calls that carry a suffix | 124 | 67 |
| calls with a suffix of ≥4 | 27 | 9 |

How to read it:
- **The total gap of 133 (290 vs 157) is not recoverable**. The gaps in `LDR` (63 vs 33) and `ALU` (94 vs 24)
  are mostly "arkcc computes an argument into a temp then `MOV r0,x`, while armcc computes straight into `r0`" —
  a register-placement problem in the emitter, i.e. the S158 (IR/expression materialisation) account, not
  something the ABI layer alone can take. What belongs to ABI moving is the source-dead part of the 80 `MOV reg` (§3).
- `setup_stack` is larger on armcc (24 vs 10): armcc prefers to push the 5th+ arguments, arkcc keeps more in
  registers — a style difference, not waste.
- Note `calls` here is 182 vs 153, unlike the intersection metric in §3 (164 vs 142): §3 counts only the 184
  **common functions** to stay apples-to-apples; §2 measures the size over all functions. The two are not mixed.

## 3. Reclaimable on the argument side (184 common functions)

"Common functions" = the 184 functions that both armcc and arkcc have (armcc's 186 real functions after removing
`__asm___*` helpers, intersected with arkcc; the 28 arkcc-only functions such as `LL_*`, `FLASH_OB_*`,
`__arkcc_init_globals` are excluded from the comparison). Over these 184, arkcc has 6,424 instructions and armcc
5,026; per class:

| Class | Meaning | arkcc | armcc | delta |
|---|---|---:|---:|---:|
| `calls` | `BL` calls | 164 | 142 | 22 |
| `arg_reg` | `MOV rA,x` with `rA∈r0-r3` within 8 before the call (argument setup move) | 95 | 57 | 38 |
| **`arg_reg_src_dead`** | of which the source `x` is dead after the call (coalescible, pure waste) | **34** | **22** | 12 |
| `prologue_param_mov` | `MOV rSaved,rArg` within 12 at entry (`rArg∈r0-r3`) | 62 | 51 | 11 |
| **`prologue_param_notlive`** | of which the callee parameter is not live across a call (could stay in `r0-r3`) | **12** | **5** | 7 |

**Argument-side reclaimable = `arg_reg_src_dead` + `prologue_param_notlive` = 34 + 12 = 46** (armcc 22 + 5 = 27,
net +19).

Real shapes of `arg_reg_src_dead` (verified against source):
- `FLASH_Program_DoubleWord` before the call: `MOV r3,r0; MOV r0,r5; MOV r1,r7; MOV r2,r4` — `r0`/`r5`/`r7`/`r4`
  are not read again after the `BL`; the 4 moves are pure assignment. armcc does it with fewer moves.
- `HAL_NVIC_SetPriority` / `HAL_NVIC_GetPriority` include a `MOV r1,r0; MOV r0,r1` round trip that could be coalesced.
- `HAL_FLASH_Program_IT` has `MOV r1,r5; MOV r0,r8; MOV r2,r9; MOV r3,r7` (4 moves) before one call.

Real shapes of `prologue_param_notlive`:
- `HAL_DMA_DeInit` entry `PUSH {r4,lr}; MOV r4,r0; CBNZ r4,...`: `r0` is copied to `r4` and then used by
  `CBNZ r4`, and `r4` is not live across a call afterwards — `CBNZ r0` could read `r0` directly, saving a `MOV`.
- Same shape in `HAL_RCC_ClockConfig` / `HAL_RCC_OscConfig` / `HAL_SetTickFreq` / `LL_mDelay`.
- Counter-example: `FLASH_Program_DoubleWord` entry is `PUSH {...}; SUB sp,sp,#24; MOV r6,sp; STR r0,[r6,#0]`
  — the parameter is **stored straight to the stack**, not `MOV`-copied; that shape is not reclaimable here
  (`abi4.py` counts it under argument setup, not at the `MOV` level).

## 4. Reclaimable on the return side

| Class | Meaning | arkcc | armcc | delta |
|---|---|---:|---:|---:|
| `ret_mov` | `MOV rD,r0` right after `BL` (`rD≠r0`) | 49 | 33 | 16 |
| **`ret_mov_keepable`** | result used before the next call but need not move (could stay in `r0`) | **10** | **0** | 10 |
| `ret_mov_dead` | `rD` never used after `MOV rD,r0` (dead move) | 3 | 2 | 1 |
| **`ret_str_sp`** | return value in `r0` stored straight to the stack | **7** | **0** | 7 |
| **`ret_spill_reload`** | stored then reloaded from the same offset (avoidable) | **3** | **0** | 3 |

**Return-side reclaimable = `ret_mov_keepable` + `ret_mov_dead` + `ret_str_sp` + `ret_spill_reload`
= 10 + 3 + 7 + 3 = 23** (armcc 0 + 2 + 0 + 0 = 2, net +21).

`ret_mov_keepable` criterion: after `BL`, `MOV rD,r0`, then before the next `BL`/`POP`/`BX` `rD` is used at least
once but `r0` is neither overwritten nor the target of a call — the result lives in `r0` the whole time, so the move
is redundant. Samples: the `STR r0,[sp,#N] → LDR rX,[sp,#N]` round trips in `HAL_FLASHEx_Erase`,
`HAL_FLASH_Program`, `HAL_RCC_GetSysClockFreq` (3), plus 10 `MOV rD,r0` consumed by the very next instruction.

`ret_str_sp` 7 and `ret_spill_reload` 3 show that a return value is sometimes stacked because "`r0` is needed for
something else next", and reloaded right after — avoidable, but only 3. armcc is 0 in these three cells: it never
stores a return value.

## 5. Why it cannot clear the 200 bar

Reaching 5,625 means cutting **1,312 (18.9%)** from 6,937. The evidence on this dimension:

1. **Reclaimable 69 = 5.3% of 1,312**. Argument side 46 + return side 23. Even implementing all of it (removing
   every `MOV rD,r0` and every source-dead argument move) yields only 69 — less than a third of 200.
2. **Net only +40** (69 arkcc − 29 armcc under the same metric). armcc also does moving on this road, so part of
   the reclaimable space is already taken; only 40 actually separate the two.
3. **The key mechanism is already demonstrated to be a regression**. Cashing in `arg_reg_src_dead` and
   `ret_mov_keepable` is essentially "prefer keeping a value resident in `r0-r3` across a call" — exactly what
   `docs/CALLKEEP.md` (S147) did, measured **+3 (worse)** and reverted. The ceiling is not "can it be written" but
   "writing it makes things worse".
4. **Most of the 290 pot is not recoverable**: the `LDR`/`ALU` gaps (63−33, 94−24) are "compute into a temp then
   move into place", the S158 IR-materialisation account; armcc's own `setup_mov` 56 is armcc moving too. The
   recoverable `arg_reg_src_dead` is only 34/290 = 11.7% of the pot.

Conclusion: **the calling-convention/ABI side reclaims 69 instructions (net +40), far below 200; and the key
"resident in r0-r3" mechanism was disproven as +3 in S147. It cannot clear the 200 bar; not implemented, no code
change.**

## 6. Reproduce

```
# 0) both corpora (95 TUs; asm_ark from the S158 Best arm, asm_arm from armcc -O2 + fromelf)
#    arkcc: Best arm 6,937; armcc: 5,625 (armbuild.py dump)
python D:/AItools/tmp/s159/armbuild.py     # armcc-side dump (units 95 errs 0)

# 1) intersection-metric per-class counts (the main table, authoritative)
python D:/AItools/tmp/s159/abi_final.py    # common funcs 184  insns ark 6424 arm 5026

# 2) call-site marshalling suffix (whole corpus, §2)
python D:/AItools/tmp/s159/abi4.py         # setup_insns 290 vs 157  avg 1.59 vs 1.03

# 3) frames / leaf functions (auxiliary)
python D:/AItools/tmp/s159/abi5.py         # leaf 150 vs 142  PUSH 170 vs 66  spill_store 61 vs 40
```

- Metric: `corpus_build`, Best arm `BASE + BEST` (`-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold
  -fopt-remat -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch -fopt-isel2 -fopt-boolfold
  -fopt-split -fopt-arghint -fopt-widepool`), `COMMON=['-D','STM32F401xE','-D','USE_HAL_DRIVER','--reloc-data']`,
  `H.INC_DIRS` 6 include directories.
- `CALL` uses `^BL(X)?(EQ|NE|CS|CC|MI|PL|VS|VC|HI|LS|GE|LT|GT|LE|AL)?$` (**never** `startswith('BL')`, or
  `BLS`/`BLE` conditional branches get counted as calls).
- Operand splitting must be bracket-aware (`ops_split`); the destination register must **not** count as a source
  (otherwise `ret_mov` is always 0 and `arg_self_mov` is inflated).
- Filter armcc's `__asm___*` helpers (each TU emits `REV16`/`REVSH`/`RRX` inline-assembly stubs), or the function
  count is inflated to 420.
- armcc: `D:/MDK/core/ARM/ARMCC/bin/armcc.exe --cpu Cortex-M4 --c99 -O2 -c` + `fromelf -c`;
  **must set `TMP=TEMP=TMPDIR=D:/AItools/tmp`**, or it silently reports 4,575.

## 7. Decision and follow-up

- **Decision**: S159 does not implement, does not change code; adds this document and `.en.md`, one paragraph each
  in `docs/DEBT.md`/`.en.md`, one row each in the `docs/PHICOAL.md`/`.en.md` candidate table.
- **Meaning for follow-up**: single-instruction level (S149–S157), the whole IR/expression materialisation layer
  (S158) and the calling-convention/ABI side (S159) are all measured below 200. To keep chasing 5,625 the remaining
  dimension is **cross-function IPO/LTO** (inlining small blocks, cross-TU constant propagation / dead-function
  elimination), or accept 6,937 / 5,625 = 1.233×. The ABI side (including CALLKEEP) can be considered closed.
