# Common-subexpression / load redundancy elimination in the value form (`-fopt-gvn`)

English | [中文](GVN.md)

> S139. One line: **number pure operations and loads in the value form (RMIR),
> rewrite dominated repeats onto the first definition, leave a `NOP` where the
> tail copy was.**
>
> Where: `src/backend/arm/backend_arm.c`, `rme_gvn()` + `rme_gvn_loads()`
> Gate: `tests/run_gvn_tests.py` (`make test-gvn`)
> Switch: `-fopt-gvn` / `-fno-opt-gvn`, INI `opt-gvn=` / `gvn=`
> Crop: `-DARKCC_FEATURE_OPT_GVN=0` refuses the flag by name (`C3900U`)
> **Default OFF** (`enable_opt_gvn = 0`); turn it on explicitly.

---

## 1. Where it sits

The value form already turns a function into a list of "value = definition"
entries, so CSE is just: give identical **operator + identical source values**
the same number, then point later uses at the first definition. `rme_gvn` runs
after `rme_dce` and before CFG construction, so it only folds **within a block**;
cross-block load redundancy is handled by `rme_gvn_loads`, a must analysis on
the CFG:

- `in[b] = AND out[p]` (available only if every predecessor has it),
  `out[b] = in[b] && !kill[b]`;
- `kill` follows the write set: an ordinary frame store kills frame loads, a
  global store kills global loads, `RM_CALL` / `RM_STOREIDX` / `RM_BFLDS` / any
  `volatile` flag kills everything;
- on a hit, rename and `NOP` the tail.

Candidates: `RM_ALU`, `RM_ALU1`, `RM_TRUNC` (pure arithmetic), `RM_LOAD`,
`RM_LOADSYM`, `RM_LOADIDX` (loads). `volatile`, `IR_AUX_SLOT64` and
`IR_AUX_COMPLEX` are never candidates.

## 2. Why the yield is small (the honest part)

On the STM32 HAL corpus the most repeated loads are **peripheral register
reads** — `RM_LOADIDX` with `aux = 0x10000` (volatile). Those must really hit
the hardware on every access, so any CSE is wrong and the candidate rule
excludes them. What is left to merge is the occasional duplicated arithmetic
comparison and a few non-volatile local loads.

Measured on 95 translation units (recommended pipeline + switch):

| | instructions | bytes |
| --- | --- | --- |
| off | 7,172 | 285,395 |
| on | 7,170 | 285,252 |
| net | **-2** | **-143** |

Four units change, and two of them **grow**: `stm32f4xx_hal_gpio.c` +1,
`stm32f4xx_ll_utils.c` +2 — materialising a compare shared by two uses as a
boolean (`ITE` + `MOVNE #1` + `MOVEQ #0`) costs more than emitting `CMP`+branch
twice. That is the usual "CSE saves a definition, booleanisation adds one"
trade, not a bug.

Following project convention, a pass below the bar ships default-off with its
switch, its gate and the numbers written down. The conclusion: **there is still
redundancy in the value form, but the bulk of it is not CSE-able ordinary
loads.**

## 3. What the gate pins

`make test-gvn`, 11 checks:

1. **OFF IS OFF**: the recommended pipeline and the same pipeline with
   `-fno-opt-gvn` are byte-identical on all 95 units, total pinned at
   7,172 / 285,395.
2. **It fires and the net does not grow**: with the switch the total is pinned
   at 7,170 / 285,252, the changed set is exactly the four pinned units, each
   moves by its pinned amount, the other 91 are byte-identical, and the corpus
   net does not grow.
3. **Dominance is the rule**: in the fixture a dominated recompute of `a + b`
   loses one `ADD`; a `volatile` read in both arms of an `if` keeps the arms
   byte-identical (no cross-dominance merge, no volatile sharing). Both arms
   return the same value on the emulator.
4. **Cropped out, refused**: a `-DARKCC_FEATURE_OPT_GVN=0` build refuses the
   flag by name (`C3900U`) and, without the flag, writes byte-identical text to
   the full build.

## 4. Relation to other passes

- `rme_gvn` runs after `rme_dce`; the folded-away duplicates are cleaned by the
  next `rme_dce` round or the pre-emit `NOP` sweep. `rme_gvn_loads` runs before
  `rme_addrkeep`: merge loads first, then addresses.
- Orthogonal to `-fopt-addrkeep`: addrkeep merges address **materialisations**
  (`MOVI` / `LEA` family); this pass merges **reads and computations**.
- Default off, so the recommended pipeline is unaffected (gate check 1 pins it).
