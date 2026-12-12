# -fopt-widepool: r2/r3 join the non-leaf pool (S145)

> Status: **default off, not in the recommended pipeline**. Alone it is worth
> -3 instructions (three units grow); together with `-fopt-arghint` it is worth
> -35 with no unit growing. Far below the 200-instruction bar, recorded with
> the same honesty as S138/S141/S142/S143.
> Gate: `make test-widepool` (`tests/run_widepool_tests.py`, 22 checks).

## 1. Why r2/r3 were off limits

In the value form's emitter `r12` is the temporary for everything that is not
a modified immediate (a wide compare, a global's address), while `r2`/`r3`
are the temporaries of *values that are spilled* and *addresses that are
rebuilt*:

| Emit site | Use | Register |
| --- | --- | --- |
| `rme_use_reg(..., 2)` / `(..., 3)` | a spilled value, loaded where it is read | r2 / r3 |
| stacked parameter (`aren >= 4`), destination without a register | load the word off the stack, then store it to its home | r2 |
| a global's `MOVW/MOVT` address | the `rT` of `LDR/STR rD, [rT]` | r3 (store) / r2 (load) |
| `rme_def_reg`'s "no home" write | written and never read; any non-pool register | r12 |

So since S113 (r0/r1 entered the pool) the non-leaf pool has been

```
rme_pool = { 4, 5, 6, 7, 8, 9, 10, 11, 0, 1 }   // ten
```

and r2/r3 were not in it -- which is exactly why `-fopt-arghint`'s hints can
only land in r0/r1 inside a non-leaf function.

## 2. What S145 does: try the wide pool, fall back when scratch is needed

```
rme_wide_pool = { 4, 5, 6, 7, 8, 9, 10, 11, 0, 1, 2, 3 }   // twelve
```

- The wide pool is accepted only when the allocation asks for **no scratch at
  all**: `nspill == 0` and no `spill == -2` (a value `-fopt-addrkeep` rebuilds
  at its uses).
- Otherwise the old pool runs a second time and the text is exactly the old
  text -- byte-identical, not approximately the same.
- Under the wide pool the emitter's only temporary is `r12`: the stacked
  parameter load, the global address and the folded-constant global store move
  from `2`/`3` to `F.tp`, and the folded-constant global store is skipped
  (otherwise the address and the value would fight over `r12`:
  `STR r12,[r12]`).
- r2/r3 are caller-saved: values live across a call are still kept out of them
  by the existing `cross[]` test, and `rme_save_list` only ever pushes pool
  members `> 3`, so the prologue does not grow.

Cost: `RME_NREG` (the buffer bound) becomes 12 and `RME_NPOOL 10` names the old
pool length.

## 3. Measured (95 corpus units, recommended-pipeline accounting)

| Arm | Instructions | Bytes | vs 7,172 |
| --- | --- | --- | --- |
| pipeline (off) | 7,172 | 285,395 | -- |
| pipeline + `-fopt-widepool` | **7,169** | 284,053 | -3 |
| pipeline + `-fopt-arghint` | 7,141 | 284,583 | -31 |
| pipeline + both | **7,106** | 282,626 | -66 (-35 against arghint) |

**The honest account of the switch alone**: fifteen units change and **three
grow** --

| Unit | off | on | note |
| --- | --- | --- | --- |
| `main.c` | 92 | 93 | one more MOV |
| `stm32f4xx_hal_flash_ex.c` | 486 | 487 | one more MOV |
| `stm32f4xx_ll_utils.c` | 384 | 387 | three more MOVs |
| `stm32f4xx_hal_dma.c` | 1082 | 1080 | -2 |
| `stm32f4xx_hal_cortex.c` | 409 | 408 | -1 |
| `stm32f4xx_hal_rcc_ex.c` | 425 | 422 | -3 |
| the other nine | -- | -- | same count, different text |

Bytes fall mostly as a **typographic** effect: `r2` prints one character
shorter than `r10`. Reading bytes as code size would misread this, so the
count is what is pinned.

With `-fopt-arghint` on both arms the wide pool is what makes the hint useful:
an argument that dies at its call can now land in r2/r3 instead of being moved
to r0/r1. All fifteen units **do not grow**, net -35.

## 4. Conclusion

- Twelve registers do not rescue the five functions that really spill: the wide
  pool is dropped there, and they need far more than twelve
  (`HAL_DMAEx_MultiBufferStart_IT` still spills 70 values with twelve).
- So "make r2/r3 allocatable" is not the lever that closes the 1.275x gap:
  **-3 alone, -35 with the hint**, under the 200-instruction bar. Going further
  means changing the emitter (moving the sequences that borrow r2/r3 onto
  another register, and telling the allocator who uses it) -- an alpha-5
  rewrite, not another switch.
- The switch stays because it is the groundwork for that rewrite: a value form
  that owns its locals needs r2/r3 in the pool.

## 4.1 S146 measured (and reverted): a per-point scratch does not pay

The natural next step after S145 is "move the sequences that borrow `r2/r3` onto other
registers and let the allocator know who uses them": after allocation build one 13-bit
live-register mask per instruction from `defpos..lastuse`, and take each instruction's scratch
from the registers the mask proves free (`r12` first, then `r2/r3/r0/r1`, then the `r4-r11`
the prologue already pushes); when none is left, emit the whole function again with the old
pool. The wide pool then no longer needs `nspill == 0`.

Readings on the 95 units (recommended-pipeline accounting):

| Arm | widepool | widepool + scratch |
| --- | --- | --- |
| alone | 7,169 | **7,171** (+2) |
| with `-fopt-arghint` | 7,106 | **7,127** (+21) |

Eight units change: `stm32f4xx_hal_rcc.c` -6 and `stm32f4xx_hal_flash_ex.c` -1 get shorter;
the rest grow (`hal` +1, `hal_cortex` +1, `hal_dma` +2, `hal_dma_ex` +1, `hal_rcc_ex` +3,
`system` +1). The growth has one direct cause: a value live across a call still cannot live in
`r2/r3` (the allocator's cross rule is unchanged), so the wide pool moves those parameters
into callee-saved registers at entry and back into `r2/r3` before the call -- two `MOV`s per
call-crossing parameter, which cancels what the two extra registers save in spills. In other
words, S145's `nspill == 0` gate was not caution but the boundary of this road: making `r2/r3`
pay requires changing the cross rule as well (a caller-saved register that lives across a call
needs somewhere else to be), which is the alpha-5 allocator rewrite, not a scratch picker.

Following "criteria not met, revert", this code is reverted; `docs/DEBT.md` section 4 keeps the
same numbers as evidence that alpha-5 should not walk this road again.

## 5. Gate (`tests/run_widepool_tests.py`, 22 checks)

1. **OFF IS OFF**: pipeline vs `-fno-opt-widepool` byte-identical on all 95
   units, total pinned at 7,172 / 285,395.
2. **Alone**: with `-fopt-widepool` the total is pinned at 7,169 / 284,053; the
   changed set is exactly those fifteen units; each unit's count is pinned;
   **exactly three units grow** (a documented fact the gate refuses to let
   become four); the other 80 are byte-identical.
3. **With the hint**: `-fopt-arghint` on both arms pins 7,106 / 282,626; the
   same fifteen units change; each is pinned; **no unit grows**.
4. **Fixtures**:
   - `wide`: a non-leaf loop function goes from
     `PUSH {r4,r5,r6,r7,r8,lr}` to `PUSH {r4,r5,r6,lr}`, `r8` disappears, the
     global address still goes through `r12`, the count does not grow, the text
     shrinks, and both arms return 41 on the emulator.
   - `spills`: thirteen live values across calls do not fit twelve registers,
     the wide pool is dropped, `big` is byte-identical, and both arms return 1.
5. **Cropped out, refused**: a `-DARKCC_FEATURE_OPT_WIDEPOOL=0` build refuses
   `-fopt-widepool` by name (`C3900U`) and writes the same text as the full
   build when the flag is absent.
