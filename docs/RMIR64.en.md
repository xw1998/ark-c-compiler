# S152: 64-bit mixed value form -- measured -79 (3 functions, 161 -> 82), RCC gets slower; below the 200 bar, not implemented

**Conclusion**: the value-form (RMIR) emitter rejects any function that touches a 64-bit value
up front (`rme_eligible` reports `rm_reason` `RM_R_64="64-bit"`), so those functions fall back to
the stack machine. In the 95-TU corpus only 4 functions are affected, all in the STM32F4 HAL
flash/rcc units (373 IR ops together). S152 measured what opening this path would buy, using
"lo/hi word pair" C equivalents: three DoubleWord functions go 161 -> 82 (**-79**), while the
structural equivalent of `HAL_RCC_GetSysClockFreq` goes 84 -> 109 (**slower**). The total lies
between -54 and -79, **below the 200-instruction bar**, so per the standing rule (a gain below
the bar does not enter the recommended pipeline; record it honestly and revert the code) the
code is **not implemented and `src/backend/arm/backend_arm.c` is untouched**; only this note and
the numbers in `docs/DEBT.md` remain.

## 1. Gain (95 TU, BASE 12 switches)

Baseline = 7,172 instructions (`-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold
-fopt-remat -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch -fopt-isel2
-fopt-boolfold`, the same baseline as `docs/SPLIT.md` §3). All four functions currently sit on
the stack machine (their assembly is `PUSH`/`POP` pairs):

| function | today (stack machine) | lo/hi word-pair equivalent | delta |
|---|---:|---:|---:|
| `HAL_FLASH_Program` | 66 | 42 | **-24** |
| `HAL_FLASH_Program_IT` | 51 | 31 | **-20** |
| `FLASH_Program_DoubleWord` | 44 | 9 | **-35** |
| subtotal (3) | **161** | **82** | **-79** |
| `HAL_RCC_GetSysClockFreq` | 84 | 109 | **+25** |
| total (4) | 245 | 191 | -54 |

Two caveats:

- **What the "lo/hi equivalent" is**: the same function rewritten in C with the datum split into
  two 32-bit words (`FLASH_Program_DoubleWord32(a, dlo, dhi)`), compiled with the **same BASE
  switches**. The difference is exactly what the 64-bit shape costs today, so it is an **upper
  bound** on the gain: a real value form still has to join lo/hi into a pair for `r2:r3` (an extra
  `ARG_SKIP` alignment), so the real gain cannot exceed -79.
- **RCC is a negative gain**: `HAL_RCC_GetSysClockFreq` has four locals; once it enters the value
  form it spills heavily and the prologue grows to `PUSH {r4-r12, lr}`, going from 84 to 109. It is
  not a "register write sequence" like DoubleWord but a constant PLL computation, and the stack
  machine is leaner for it.

So the whole batch lies between -54 (all four enter the value form) and -79 (RCC stays on the
stack machine); **both are below 200**. The corpus drops from 7,172 to at most 7,093 (-1.1%), still
1.26x without split.

## 2. Why only these four functions

`ARKCC_RMEMIT_STATS` reports `why=64-bit` on exactly these four. In the IR (`ARKCC_DUMP_IR=1`):

- **`HAL_FLASH_Program` / `_IT`**: `GETARG val=16 aux=0x802` (`aux>>8=8` is the width, Data is
  64-bit; `&0xFF=2` is the first register number, an even pair), `PUSH_VAR val=16 aux=0x108`
  (width 8), `CDECL64` (a no-op marker), and a trailing `CALL aux=0x8` (argmask bit3=1 means arg 2
  is 8 bytes wide, landing in `r2:r3` per AAPCS). The rest of the body is ordinary 32-bit code --
  **64-bit appears only in a parameter and one call**.
- **`FLASH_Program_DoubleWord`**: `PUSH_VAR aux=0x108` reads Data -> `64BINARY aux=0x123`
  (`SHR`, and the shift count itself is a 64-bit pair) -> `POP` -> `TRUNC val=32` (drop the high
  word, zero instructions) -> `STORE_IDX`. Once the high-word store is handled as a word pair it
  degrades to two plain `STR`s, which is where the -35 comes from.
- **`HAL_RCC_GetSysClockFreq`**: two pairs of `64BINARY aux=0x111/0x112` (`MUL`/`DIV`) plus two
  `TRUNC 32`, i.e. the 64-bit intermediate of `HSE/2 * PLLN / PLLP`. 64-bit division needs
  `__aeabi_uldivmod`, and with four locals the value form carries more register pressure than the
  stack machine.

## 3. If implemented: word-pair model notes (to resurrect)

The change surface is wider than S151, touching the plan, build and emit layers:

1. **Width propagation in `rm_plan_step` / `ark_rmir_build`**: the stack width becomes "1 or 2
   words" with a `wstk`/`wout` width map; a 64-bit value is two stack words, **low word pushed
   first, high word on top** (matching today's `IR_PUSH_VAR` order).
2. **`IR_GETARG`**: with `aux>>8==8` push two words; the first register `aux&0xFF` is an even pair;
   the `val/4` slot index doubles accordingly.
3. **`IR_PUSH_VAR`**: `aux&0xFF==8` pushes two words.
4. **`IR_CALL` word count**: the real count is `na` (C argument count) + `popcount(argmask)`, not
   `val&0x1FFFFFFF`. `argmask` bit(2k+1) marks argument k as 8 bytes wide; AAPCS places
   `(uint32 Address, uint64 Data)` skipping `r1` (Address->r0, Data->r2:r3), which needs an
   `ARG_SKIP=1<<30`-style hole in the parallel copy.
5. **`IR_64BINARY`**: `ADDC`/`ADC` sequences plus a two-word shift count; helpers
   (`__aeabi_lmul`, `__aeabi_uldivmod`) return `r0:r1`, so the code must handle "return registers
   overlapping argument moves" and a clobbered `r12`; cycle breaking may need `lr` when
   callee-saved registers run out.
6. **`IR_TRUNC val=32`**: zero instructions (drop the high word); only `val=8/16` needs narrowing.
7. **`rme_eligible` / `rme_pure_def` / `rme_dce`**: open up the `LLONG` cases for
   `ret_type`/`paramtype_kind`, the `call_nargs` and `argmask` checks, and let 64-bit values
   participate in liveness.
8. **Prologue argument homing**: `r->aux>>8` is the width and `&0xFF` the first register; the two
   words must be homed as a pair.

Estimated effort 2--2.5 hours including a full `make test`, for -79. The risk concentrates on the
`r0:r1` helper return overlapping argument moves and on cycle-breaking parallel copies -- the same
class of problem S151 just hit with indirect calls.

## 4. Conclusion and follow-up

- **Not implemented.** -79 < the 200 bar; RCC's 25 extra instructions are a real negative gain, and
  a special case "only for DoubleWord" to capture -79 is not worth rewriting the plan/build width
  model.
- In the corpus 64-bit shows up only in four HAL units: three are register write sequences (the
  gain comes from folding `TRUNC` + store into two `STR`s), one is a constant PLL computation
  where the value form is worse.
- If a future corpus adds 64-bit-heavy units (64-bit timer counters, 64-bit DMA moves,
  `printf("%lld")`, code heavy in `aeabi_ldivmod`), re-measure under the same BASE protocol first;
  implement per §3 only once it passes 200.
- Reproduce: `D:/AItools/tmp/s152_measure.py` (baseline 7,172 and per-function counts),
  `D:/AItools/tmp/s152/dw32.c`, `rcc32.c` (lo/hi equivalents), `hf.ir`/`hr.ir` (`ARKCC_DUMP_IR`).
