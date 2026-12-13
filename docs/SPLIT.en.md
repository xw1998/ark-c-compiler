# `-fopt-split`: splitting a join value's live range at the block edge (S149, kept)

> Status: **kept**. Alone it saves 164 instructions (7,172 -> 7,008), 194 with
> `-fopt-arghint` and 235 with `-fopt-arghint -fopt-widepool`. These are the **sound** numbers
> re-measured in S151 after the soundness fix in §6; the S149 commit recorded 188/221/245,
> which were measured on the defect that let a live-through block be skipped (it miscompiled,
> see §6). It is **off by default** and not part of the recommended pipeline flags yet; every
> number below comes from the four-arm measurement in §3.

## 1. What it fixes

`rme_liveness` gives every value one pair `[defpos, lastuse]`, and the linear scan decides
conflicts from that pair. One pair cannot express "this value stops needing a register at a
block edge":

- a value read only inside its block (live-in, not live-out) gets `lastuse` widened to the end
  of the block;
- a phi join value is defined by one `RM_PEDGE` per predecessor, and `defpos` is the position
  of the **earliest** edge while `lastuse` is the last read after the join, so its range spans
  every branch.

As a result the edge copy's source and the join value "look" overlapped for a whole block, the
merge is refused, and the allocator treats the join value as one long-lived value that pushes
others out. That is exactly where S148's `-fopt-phicoal` died: 379 of 413 candidates were
rejected by interval conflict and only 21 copies coalesced.

## 2. What changed

**The liveness answer is kept** (previously it was `free`d right after use): one per-block
bitmap `bmask` per value plus the occupied extent `blo`/`bhi` inside each block:

- live-out block: `bhi` extends to the block end; live-in block: `blo` extends to the block start;
- definitions and uses inside the block give the exact position.

The conflict test `rme_split_conflict(u, v)` becomes: conflict only if there is a block that
contains both and their extents really overlap. The single overlap that is allowed is **the edge
copy itself** -- the source ends at the `RM_PEDGE` and the join value starts at the same
instruction; reading the source and writing the join value is one register's business.

On top of that, two changes:

1. **Allocator** `used[]` mask: a value whose extent overlaps but for which
   `rme_split_conflict` is false no longer blocks the register, so a join value can take its
   edge source's register directly; the eviction candidate loop uses the same filter.
2. **Post-allocation merge** `rme_split_merge`: walk every `RM_PEDGE`, and if no other value in
   the source's final slot conflicts with the join value, move the join value onto the source's
   slot. Values that cross a call still may not use r0–r3 (the same rule as `rme_pick_reg`).

The emitter already prints no `MOV` when `a == d`, so a successful merge makes the edge copy
disappear.

## 3. Four arms (95 TUs, `-O2`, 12 recommended-pipeline flags)

| arm | insns | bytes | vs baseline |
| --- | ---: | ---: | ---: |
| baseline | 7,172 | 285,395 | -- |
| `-fopt-arghint` | 7,141 | 284,583 | −31 |
| `-fopt-split` | 7,008 | 279,367 | −164 |
| `-fopt-split -fopt-arghint` | 6,978 | 278,903 | −194 |
| `-fopt-split -fopt-arghint -fopt-widepool` | **6,937** | 276,870 | **−235** |

Best arm 6,937 vs armcc 5,625 = **1.233×**. Per unit: **14 shorter, 81 unchanged, 0 longer**.
(S149 originally recorded 6,927 / −245 / 1.231× and 12/83/0; those came from the unsound
extent build and are corrected here.)

## 4. Blast radius

The change is in the allocator's conflict test, not in the emission sequence, so `OFF IS OFF` is
constructive: with the option off, `bmask` is empty and `rme_split_conflict` returns 1
(conservative), byte-identical to the old behaviour. The cropped build
(`-DARKCC_FEATURE_OPT_SPLIT=0`) replaces the two functions with macro definitions (always
conflict / always zero) so no implicit declaration is left behind.

## 5. Gate

`tests/run_split_tests.py` (`make test-split`):

1. `-fno-opt-split` is byte-identical to the default build (asm and image);
2. three fixtures (branch join, join inside a loop, and the live-through loop-carried
   pointer `sp_carry`) return the Python-computed answer under
   unicorn;
3. the split build changes at least one fixture's text, and no fixture gets longer;
4. the full density flag combination still returns the correct answers;
5. the cropped build refuses `-fopt-split` by name (`C3900U`) and still compiles without it.

## 6. Next

- The merge happens **after** allocation; the allocator itself only *allows* sharing, it does not
  *prefer* it. S150 passed the edge source as a hint into `rme_pick_reg` and measured **3–5
  instructions** (S151-corrected baseline: -238 against -235) and was reverted: the post-allocation merge reads the final
  register table and does not depend on scan order, so it has already done the preferring. See
  `docs/SPLITHINT.md`.
- The remaining gap is still register supply: twelve registers carry 6,937 instructions over 95
  TUs, still 1,302 short of 5,625.
- The real bulk sits outside the value form: indirect calls (`BLX r12`) and a 64-bit mixed value
  form are still unsupported (both measured and reverted: `docs/CALLIND.md`, `docs/RMIR64.md`).
- **S153 measured how much this mechanism has left**: 566 phi nodes / 1,120 edges corpus-wide,
  663 edge `MOV`s in the final text with split off and only **199** with it on -- that is the
  ceiling for any "edge split / edge merge" mechanism, below the 200 bar, so no second mechanism
  is built. Skip reasons and the argument are in `docs/EDGESPLIT.md`.

## 6. S151 fix: `bmask` omitted live-through blocks (soundness)

The per-block extents gate `rme_split_conflict()` on `bmask` (which blocks a value is "in").
The builder set `bmask` only for the **def / use / PEDGE** block of a value; a block the value
merely **passes through** (live-in and live-out, with no def, use or PEDGE of its own) was
written to `blo/bhi` but never to `bmask`. The conflict test then skipped that block outright
and waved through an illegal share at a block edge:

- a cross-block loop-invariant (say an array pointer taken before the loop and read once per
  iteration) holds its register while it passes through the header block; an edge copy in that
  block was handed the same register and clobbered it.
- Minimal repro (`sp_carry` in `tests/run_split_tests.py`): `int *q = sp_data;` with
  `s += q[i] + i;` in the loop. The defect emits `MOV r0, r2` (s's edge copy) over `q`'s
  register r0 in the header, the `LDR` reads the wrong address, and unicorn aborts with
  `UC_ERR_READ_UNMAPPED`.

**Fix**: also `RME_BSET(F->bmask + b*W, j)` in the lin/lout loop, so a live-through block joins
`bmask` -- exactly the "live in / defined / used in" set §1 already describes. Ten lines;
`-fno-opt-split` stays byte-identical (`bmask` is only allocated with the switch on).

The fix moves the real result from 6,927 (−245) back to 6,937 (−235): the ten instructions
between them are exactly the illegal shares the defect dropped, now charged back. S149 had
passed the full `make test` before this -- no fixture then covered "an edge copy inside a
live-through block"; `sp_carry` closes that blind spot.
