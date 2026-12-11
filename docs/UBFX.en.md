# Fuse `(x & M) >> n` into UBFX in the value form (`-fopt-ubfx`)

English | [中文](UBFX.md)

> S142. One line: **`(x & M) >> n`, where M is a single-use constant whose set
> bits are one contiguous run starting exactly at bit n and whose width fits the
> word, is exactly `UBFX x, #n, #width` — two instructions become one, and no
> extra register is needed to hold the constant.**
>
> Where: `src/backend/arm/backend_arm.c`
> (`rme_ubfx_width()` / `rme_ubfx_pass()` right after `rme_pow2_shift()`;
> called **before** `rme_liveness()`; the emit arm sits in `case RM_ALU`)
> Gate: `tests/run_ubfx_tests.py` (`make test-ubfx`)
> Switch: `-fopt-ubfx` / `-fno-opt-ubfx`, INI `opt-ubfx=` / `ubfx=`
> Crop: `-DARKCC_FEATURE_OPT_UBFX=0` refuses it by name (`C3900U`)
> **Off by default** (`enable_opt_ubfx = 0`).

---

## 1. What matches

In the value form an `AND` followed by a right shift fuses only when all of
these hold:

1. the shift is `RM_ALU` with token `TOK_SHR` and `aux & 0x100` (immediate);
2. the shift amount is a **single-use** constant (`rme_foldable_const()` yields
   `n`);
3. the shift reads the `AND` result, and that result has **exactly one reader**
   (`kuse == 1`);
4. the other `AND` operand is a **single-use** constant mask `M` (itself a
   single definition `MOVI`), and `AND` does not read the same value twice;
5. `rme_ubfx_width(M, n, &w)` holds:
   - every bit of `M` below bit n is clear;
   - `M >> n` is one contiguous run of 1s from bit 0 (no gaps);
   - `1 <= w <= 32` and `n + w <= 32`.

On a hit the shift is rewritten in place:

```c
r->src[0] = ins[andi].src[0];   /* read x directly, not the AND result */
r->val    = width;              /* borrow val to carry the UBFX width */
ins[andi]  becomes RM_NOP        /* the AND is gone, so is its mask constant */
```

At emit time `TOK_SHR + aux&0x100 + val>0` becomes `UBFX rD, rX, #n, #w`.

## 2. Why rewrite before liveness, not at emit time

Deciding later, from `kid/kuse` at emit time, walks into a semantics trap: the
`x` read by the `AND` may already be dead **at the shift** — `lastuse[x]` is
earlier than the shift's definition point, so the allocator hands the shift's
destination the same register as `x`. Reading `x` after that point would read
the overwritten value.

Rewriting before `rme_liveness()` avoids this entirely: `src[0]` points at `x`,
the live range naturally extends `x` to the shift, and the allocator must give
the destination a different register. The semantics are always correct. The
price is an occasional extra `MOV` (see the honest note in §4), but never a
wrong answer.

`val` is 0 by construction for `RM_ALU` (the builder passes `0,0`), so it is
borrowed for the width. `aux` high bits were avoided because the project
extracts tokens with `aux & ~0x100u` in many places; a new high bit would
pollute that.

## 3. The assembler must know it too

`arkcc` must be able to assemble its own output (the `MRS`/`MSR` precedent), so
the built-in assembler gained the Thumb-2 T1 encoding of `UBFX`:

```
F3C0|Rn ; ((lsb>>2)&7)<<12 | Rd<<8 | (lsb&3)<<6 | (width-1)
```

Both passes (the size pass and the emit pass) must count 4 bytes, or the build
reports `assembler size pass disagrees with the emit pass`. This support is
**not** under `ark-asm-extra`: UBFX is a base ARMv7-M instruction.

## 4. Measured gain

95 TUs, the recommended pipeline (12 `-fopt-*` switches) with and without the
switch:

| Arm | Total |
| --- | --- |
| off | 7,172 instructions / 285,395 bytes |
| on | 7,151 instructions / 284,984 bytes |
| net | **-21 instructions / -411 bytes** |

Exactly five units change, all shorter; the other 90 are byte-identical:

| Unit | off → on (instructions) |
| --- | --- |
| `system_stm32f4xx.c` | 112 → 105 (-7) |
| `stm32f4xx_hal_cortex.c` | 409 → 407 (-2) |
| `stm32f4xx_hal_rcc.c` | 988 → 984 (-4) |
| `stm32f4xx_hal_rcc_ex.c` | 425 → 418 (-7) |
| `stm32f4xx_ll_utils.c` | 384 → 383 (-1) |

The corpus emits 18 `UBFX` in total — three more than the "textually adjacent
pair" estimate, because this pass does not require the two instructions to be
adjacent in the textual stream.

**The honest part**: when the shift result is itself the return value, fusing
can cost one extra `MOV` — `x` now lives up to the shift (UBFX reads it), so the
destination cannot reuse its register, while the return value must land in
`r0`. The net there is 0, but it is **never longer**. The gate's `trigger`
fixture therefore feeds the result into a `+ 3` so that path really does drop
one instruction (42 → 40).

## 5. What the gate checks

`make test-ubfx`, 19 checks:

1. **OFF IS OFF**: the recommended pipeline and `+ -fno-opt-ubfx` are
   byte-identical on all 95 units, total pinned at 7,172 / 285,395.
2. **It fires and the net does not grow**: with the switch the total is pinned at
   7,151 / 284,984, the changed set is exactly the five units above, each by its
   pinned amount, the `UBFX` count is pinned at 18, no unit grows, and the other
   90 units are byte-identical.
3. **Fixtures**:
   - `trigger`: `(x & 0x0000F000) >> 12` becomes one `UBFX`, the off arm has no
     `UBFX`, the on arm is strictly shorter (42 → 40), and both arms return 13
     on the emulator;
   - `lowbits`: mask `0x00000F07` has dirty low bits → never fused, both arms
     byte-identical, both return 176;
   - `multiuse`: the `AND` result is read twice → never fused, both arms
     byte-identical, both return 68.
4. **Cropped out, refused**: `-DARKCC_FEATURE_OPT_UBFX=0` refuses the switch by
   name (`C3900U`) and, with the switch absent, writes the same text as the full
   build.

## 6. Relation to the other passes

- It rewrites IR **before** `rme_alloc()`, so what it changes is the live ranges
  themselves; the allocator sees nothing special;
- no conflict with `-fopt-strength`: that one turns `x * 2^k` into `LSL`, this
  one owns `AND` + `LSR`;
- off by default, so the recommended pipeline is unaffected.
