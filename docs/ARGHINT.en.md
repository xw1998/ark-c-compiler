# Argument register hints in the value-form allocator (`-fopt-arghint`)

English | [中文](ARGHINT.md)

> S143.  In one sentence: **the ABI already puts a value in a register -- an
> incoming argument is in its own argument register, and an outgoing argument
> that dies at its call is about to land in the register that call wants -- so
> the allocator should leave it there, and both the homing move and the
> argument move become zero instructions.**
>
> Where: `src/backend/arm/backend_arm.c` (`rme_pick_reg()` gains a `hintreg`
> parameter; `rme_alloc()` scans the stream to fill `hint[]`; the widening
> condition in `rme_liveness()`)
> Gate: `tests/run_arghint_tests.py` (`make test-arghint`)
> Switch: `-fopt-arghint` / `-fno-opt-arghint`, INI `opt-arghint=` / `arghint=`
> Crop: with `-DARKCC_FEATURE_OPT_ARGHINT=0` the name is refused (`C3900U`)
> **Off by default** (`enable_opt_arghint = 0`).

---

## 1. Where a hint comes from

Before the scan, `rme_alloc()` walks the stream and records, for every value,
the register it would rather live in:

| Instruction | Hint |
| --- | --- |
| `RM_PARAM` / `RM_GETARG` (defines a value) | that value's own argument register, `aux & 0xFF` (0-3) |
| k-th argument of an `RM_CALL` (k < 4) | `k`, **only when the value dies at that call** (`lastuse[v] == i`) |

`rme_pick_reg()` tries the hint first: if the pool has that register number,
it is free at this point and the class constraint holds (a value that spans a
call may only take a callee-saved register), the value goes there; otherwise
the old choice logic runs unchanged.

Hints only make sense for `r0..r3`, and a **non-leaf** function's pool
(`{r4..r11, r0, r1}`) can only carry the `r0`/`r1` ones -- `r2`/`r3` are the
emitter's scratch registers in a non-leaf function and are never handed out to
a value.  A leaf function uses `{r0, r1, r2, r3}`, so all four can be hinted.

## 2. Why the interval widening moves too

`rme_liveness()` widens every interval to the end of the block whenever the
value is live **in or out** of it.  A value that is live in but not live out
has all its reads inside the block, so widening it is merely conservative --
but it also makes the value look like it spans a call (`cross`), which forces
it into a callee-saved register and makes the hint unusable.

With the switch the widening happens only for a value that is live **out** of
the block.  Block-local values then really die early and hints take effect --
measured alone, this part is -3 instructions with no unit growing.

## 3. Measured gain

95 TUs, the recommended pipeline (twelve `-fopt-*`) with and without the
switch:

| | Instructions | Bytes |
| --- | --- | --- |
| off | 7,172 | 285,395 |
| on | 7,141 | 284,583 |
| net | **-31** | **-812** |

Exactly eleven units change, none grows:

| Unit | off -> on (instructions) | bytes |
| --- | --- | --- |
| `stm32f4xx_hal_cortex.c` | 409 -> 400 (-9) | -267 |
| `stm32f4xx_hal_flash_ex.c` | 486 -> 480 (-6) | -198 |
| `stm32f4xx_hal_dma.c` | 1082 -> 1078 (-4) | -114 |
| `stm32f4xx_hal_rcc.c` | 988 -> 984 (-4) | -64 |
| `main.c` | 92 -> 89 (-3) | -47 |
| `stm32f4xx_hal_exti.c` | 274 -> 272 (-2) | -38 |
| `stm32f4xx_hal.c` | 223 -> 222 (-1) | -15 |
| `stm32f4xx_hal_dma_ex.c` | 1245 -> 1244 (-1) | -18 |
| `stm32f4xx_hal_pwr.c` | 186 -> 185 (-1) | -15 |
| `stm32f4xx_ll_utils.c` | 384 -> 384 (+-0) | -36 |
| `stm32f4xx_hal_rcc_ex.c` | 425 -> 425 (+-0) | +-0 (different text, registers moved) |

The other 84 units are byte-identical.

**Two honest notes**:

- -31 instructions is **below the project's 200-instruction landing bar**, so
  following S138/S141/S142 this switch is **off by default and not in the
  recommended pipeline**.  It does show that "tell the allocator where the ABI
  lands things" is a real lever, but with `r2`/`r3` unallocatable in a non-leaf
  function only two positions can be honoured, and that bounds the gain.
- To go further, `r2`/`r3` would have to become allocatable in non-leaf
  functions (which means either the emitter's `r2`/`r3` scratch sequences all
  move to `r12`, or the allocator learns which sequences borrow them).  That is
  alpha-5 emitter work, not another hint.

## 4. What the gate pins

`make test-arghint`, 18 checks:

1. **OFF IS OFF**: the recommended pipeline and `+ -fno-opt-arghint` are
   byte-identical on all 95 units, total pinned at 7,172 / 285,395.
2. **It fires and the net does not grow**: with the switch the total is pinned
   at 7,141 / 284,583, the changed set is exactly the eleven units above, each
   by its pinned amount, no unit grows in instructions or bytes, and the other
   84 units are byte-identical.
3. **Fixtures**:
   - `hint`: `sink(7, v)` with `v` dying at the call -- the off arm swaps the
     two argument registers through `r12`, the on arm needs no swap and `f`
     drops from 12 to 9 instructions; both arms return 41 on the emulator;
   - `blocklocal`: a loop counter read only inside the block -- the on arm is
     strictly shorter (78 -> 75), both arms return 3;
   - `plain`: nothing to hint -- both arms are byte-identical.
4. **Cropped out, refused**: a build with `-DARKCC_FEATURE_OPT_ARGHINT=0`
   refuses the name (`C3900U`) and, without the flag, writes exactly the text
   the full build writes.

## 5. Relation to the other passes

- The hint lives inside the allocator; it is invisible to the IR and to the
  emitter.  When the switch is off `hint[]` stays all `-1` and the extra branch
  in `rme_pick_reg()` never fires.
- The widening change happens **only** when the switch is on; with it off,
  `rme_liveness()` is byte-for-byte what S112 made it.
- Off by default, so the recommended pipeline's output is unchanged.
