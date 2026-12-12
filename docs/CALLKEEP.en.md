# `-fopt-callkeep`: letting cross-call values live in r0–r3 (S147, measured negative, reverted)

> Status: **measured negative, code reverted**. No option is left behind and it is not part of
> the recommended pipeline. Both rounds came out at **+3 instructions** (`-fopt-arghint`
> 7,141 → 7,144, `-fopt-arghint -fopt-widepool` 7,106 → 7,109), far below the 200-instruction
> bar. Recorded here under the same rule as S138/S141–S146.

## 1. What it tried to fix

Since S113 the value-form (RMIR) allocator has hard-coded one rule (the `cross` branch of
`rme_pick_reg`):

```
a value whose live range spans an RM_CALL may only use callee-saved registers   pool[j] > 3
```

The reason is that r0–r3 are caller-saved: a cross-call value placed in r0 has to be stored
before every call and reloaded after it, one `STR`/`LDR` pair each time. So r0/r1 (and, since
S145, r2/r3) in the pool remained the cheap seat for **non-cross-call** values.

S147 set out to test the opposite: once callee-saved registers run out, is it cheaper to put a
cross-call value in r0–r3 and have the emitter save/restore it at the call site than to spill it
to the stack? Under that idea each such value would take one frame word (`kslot`, after the spill
area) and cost two instructions per call it spans.

## 2. What changed (now reverted)

| Location | Change |
| --- | --- |
| `RmeFn` | added `int *xc; int *kslot; int nkeep; int keep;` |
| `rme_pick_reg` | new `kallow` parameter; the `cross` branch and the `nspill>0` fallback both admit r0–r3 |
| `rme_alloc` | `cross` reused from `F->xc` instead of a local array; three `rme_pick_reg` calls pass `kallow`; victim guard gained `!kallow` |
| `ark_rmemit_function` | one RM_CALL scan fills `F.xc`; `kslot` allocation and `F.frame` account for it |
| RM_CALL branch | `STR` every cross-call value before the call, `LDR` it back after |
| `config.h` / `arkcc_config.h` / `config.c` / `main.c` | `-fopt-callkeep`, off by default, `C3900U` when compiled out |

## 3. Two rounds of measurement (95 TUs, `-O2`, 12-flag recommended pipeline)

### 3.1 Round 1: +228, blown up by the argument hint

| arm | insns | bytes |
| --- | ---: | ---: |
| off | 7,172 | 285,395 |
| `-fopt-callkeep` | 7,172 | 285,395 |
| `-fopt-arghint` | 7,141 | 284,583 |
| **`arghint + callkeep`** | **7,400** | 290,441 |
| `-fopt-widepool` | 7,169 | 284,053 |
| `widepool + callkeep` | 7,169 | 284,053 |
| `arghint + widepool` | 7,106 | 282,626 |
| **`arghint + widepool + callkeep`** | **7,383** | 289,067 |

All 13 units under `ah+ck` grew: `hal_rcc.c` +95, `hal_dma` +35, `hal_flash_ex`/`hal_rcc_ex` +31
each, `ll_utils` +26, `hal_flash` +12, … The cause is that `-fopt-arghint` hints **incoming
arguments** into r0–r3, and `kallow` let **cross-call arguments accept that hint too** — an
argument that should have moved into a callee-saved register on entry stayed in r0, adding one
`STR`/`LDR` pair at every call site. The hint and the `cross` rule are two faces of one decision.

### 3.2 Round 2: take the hint out of kallow, back to +3

Two fixes: (1) the hint branch no longer accepts `kallow` (cross-call values do not take r0–r3
hints); (2) the victim guard is relaxed so `kallow` may evict a non-cross value off r0/r1.

| arm | insns | bytes | vs parent |
| --- | ---: | ---: | ---: |
| off | 7,172 | 285,395 | — |
| `callkeep` | 7,175 | 285,454 | **+3** |
| `arghint` | 7,141 | 284,583 | — |
| `arghint + callkeep` | 7,144 | 284,642 | **+3** |
| `widepool` | 7,169 | 284,053 | — |
| `widepool + callkeep` | 7,172 | 284,112 | **+3** |
| `arghint + widepool` | 7,106 | 282,626 | — |
| `arghint + widepool + callkeep` | 7,109 | 282,685 | **+3** |

All four pairs are **+3**, and the whole delta comes from one unit: `stm32f4xx_hal_rcc.c`
988 → 991.

## 4. Why it is necessarily +3 rather than −N

`kallow` only takes effect at one moment: **r4–r11 all occupied**, at which point a cross-call
value is placed in r0–r3. Exactly one function in the corpus meets that condition (in
`hal_rcc.c`), and there the extra `STR`/`LDR` pair bought nothing — that function does not spill
at all, so a cross-call value in r4–r11 costs zero, and moving it to r0 is pure loss.

This is not an implementation shortfall; the arithmetic of the route forbids a win:

- cross-call value in **callee-saved**: **0** instructions per call (one `PUSH` in the prologue,
  amortised over the whole function).
- cross-call value in **r0–r3**: **≥2** instructions per call (`STR` + `LDR`).
- So only a cross-call value that would otherwise **spill** can pay: a spill costs one
  `LDR`/`STR` pair **per use**, r0–r3 costs one pair **per call**. It wins only when
  `calls < uses`.

No function in the corpus has nine or more simultaneously live cross-call values (the
`HAL_DMAEx_MultiBufferStart_IT` case from S145 spills 70 values, but almost none of them cross a
call), so that "only when" never fired.

## 5. Conclusion

- "Give cross-call values a different home" does not pay on this corpus, and the reason is not a
  defect but the arithmetic of register counts: eight callee-saved registers are enough, and
  moving to caller-saved only adds instructions.
- Together with S146 the role of r0–r3 is now clear: **a cheap seat for non-cross-call values and
  the emitter's scratch registers, but not a home for cross-call values.** S143/S145/S146/S147
  each hit the same wall from a different angle.
- The real headroom is where it was: **the emitter does not own locals**. The number of
  cross-call values is what must shrink (mem2reg / rematerialisation / interval splitting), not
  where they live — that is the alpha-5 allocator rewrite.

The readings above are final; the code was reverted with `git checkout`, `arkcc.exe` was rebuilt
from the reverted sources, and the full `make test` passes.
