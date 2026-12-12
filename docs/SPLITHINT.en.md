# `-fopt-splithint`: handing the edge source's register to the allocator (S150, measured -5, reverted)

> Status: **measured below the bar, code reverted**. The switch no longer exists; the numbers
> stay here and in `docs/DEBT.md`. Letting the allocator *prefer* the sharing S149 already
> *allowed* is worth 5 instructions (-193 against -188, -226 against -221, -248 against -245),
> far below the 200-instruction rule.

## 1. The idea

S149's `-fopt-split` lets a join value and its edge source share a home: the per-block extents
say the two never want the register at the same instruction, so the allocator's `used[]` mask
stops having them block each other, and a pass over `RM_PEDGE` merges the homes afterwards. But
the allocator itself never *prefers* that home -- `rme_pick_reg` takes the first free slot of
the right class, so the join value landing on the source's register is luck of the scan order.

S150 handed `rme_pick_reg` a hint: for every `RM_PEDGE`, remember `phsrc[dst] = src`; when `dst`
is allocated and `src` already has a register, offer it as `hintreg` (an S143 argument hint
wins, since the ABI forces it). Semantically that is the last step from "allowed" to
"preferred".

## 2. Six arms (95 TUs, `-O2`, 12 recommended-pipeline flags)

| arm | insns | bytes | vs baseline |
|---|---:|---:|---:|
| baseline | 7,172 | 285,395 | -- |
| `-fopt-split` | 6,984 | 278,365 | −188 |
| `-fopt-split -fopt-arghint` | 6,951 | 277,832 | −221 |
| `-fopt-split -fopt-splithint` | 6,979 | 278,294 | −193 (+5) |
| `split + hint + arghint` | 6,946 | 277,761 | −226 (+5) |
| **`split + hint + arghint + wide`** | **6,924** | 276,077 | −248 (+3) |

Per unit (`split+arghint+wide` with and without the hint): **1 shorter, 93 unchanged, 1 longer**
(`stm32f4xx_hal_dma.c` 1,017 -> 1,018). Best arm 6,924 / 5,625 = 1.231x, the same figure after
rounding as 6,927 without the hint.

## 3. Why only 5 instructions

Because S149's **post-allocation merge already is the complete "prefer"**:

- the merge reads the **final** register table, and for every `RM_PEDGE` checks whether anything
  else in the source's slot conflicts with the join value; if not, it moves the join value there.
  That is exactly the outcome the hint hopes to reach early, and it does not depend on scan order;
- the hint only acts **at allocation time**: by then the source may not be allocated yet (a
  back edge's source is defined after the join value), or the slot may be marked `used[]` by a
  value that still conflicts -- in both cases the hint degrades to -1, identical to no hint.

In other words, nearly every case the hint can reach is already covered by the merge, and the
corners that are left are those five instructions. This reading complements S148's lesson: S148's
hint died of "guess first, chase later"; S150's hint does not fail, it simply has nothing left to
win -- **the merge already reaches the same answer, earlier**.

## 4. Reverted

Reverted under "criteria not met, revert": `config.h`, `arkcc_config.h`, `config.c`, `main.c` and
`backend_arm.c` are back to the S149 commit, and `arkcc -fopt-splithint` now reports
`C3900U: Unrecognized option`.

## 5. Next

The edge-copy road has paid 188-245 instructions up to S149; adding a hint (S150) or
hint-style coalescing (S148) leaves single digits. The remaining bulk is outside the value form:

- indirect calls (`BLX r12`) plus aligning plan/build's void-call stack rule (~80-120, only
  `HAL_DMA_IRQHandler` benefits; `rme_eligible` refuses `call_indirect` outright today);
- a 64-bit mixed value form (4 functions, 343 IR instructions);
- crossing 1.0x still needs the alpha-5 full register allocator and a mem2reg-level rewrite.
