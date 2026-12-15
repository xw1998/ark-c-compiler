# S168: S8b virtual-register form of the value-form IR rewrite (`-fopt-vregir`) — Best 15 arm **6,724 (-213, -3.07%)**, **-9 more** than `-fopt-3addr`; still short of armcc by 1,052

**Verdict**: item 5 of `docs/IRVREG.md` §10 has landed (`-fopt-vregir`, a virtual-register pass
over the value-form three-address RMIR, before the CFG tables and live ranges are built).  It is
a superset of S167 `-fopt-3addr`: address / wide-constant retention and pure-computation
numbering run with **the retention use gate opened** (`u > cnt+2` no longer skips the group),
a new **`r3_gvn_hoist`** hoists identical pure computations from sibling blocks to their deepest
common dominator (LCA) when every operand is already available there, and S139's `rme_gvn` and
`rme_gvn_loads` are wired back in (load CSE has **0 hits** on the corpus, reported honestly).

On the 95 TU / Best 15 arm baseline of 6,937 instructions, `-fopt-vregir` alone yields
**6,724 instructions / 272,621 bytes, -213 (-3.07%)**, **-9** over `-fopt-3addr` (6,733) on the
same arm.  Stacked with `-fopt-3addr -fopt-keep -fopt-coal2 -fopt-immreuse` it reaches
**6,677 (-260, -3.75%)**, vregir's increment being **-11**.  It is **still far below the
380–472 S163 projection**: S164–S167 ate most of the redeeming channels, narrow-constant
merging is a negative result, load CSE has 0 hits, and cross-branch pure computation hoisting
saves only 1 more instruction on real code.

| Metric | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TU, `-O2`) | **6,937** / 276,870 bytes |
| `-fopt-vregir` (Best 15 arm) | **6,724** / 272,621 bytes |
| **Net gain (Best 15 arm)** | **-213 (-3.07%), -4,249 bytes** |
| Same arm `-fopt-3addr` (S167) | 6,733 / 272,804 bytes (-204) |
| **vregir increment over 3addr** | **-9** (`flash` -5, `rcc` -4; all other units byte-identical) |
| `vregir + 3addr + keep + coal2 + immreuse` | **6,677** (6,688 → 6,677, vregir increment **-11**) |
| Changed units (vs baseline) | **14 / 95** (other 81 byte-identical), 0 grew |
| 12-switch recommended pipeline | 7,172 → 7,000 (**-172, -2.40%**); only **-2** over 3addr's 7,002 |
| vs armcc `-O2` (5,625) | Best 15 1.233x → **1.195x**; all 7 switches 6,677 = **1.187x**; recommended 1.275x → **1.244x** |
| Gap to armcc | all 7 switches still **+1,052 (+18.7%)** |
| Differential execution | 4 firing fixtures 74→71 / 87→84 / 76→73 / 71→70 + 1 declining fixture byte-identical; return value, 512-byte SRAM snapshot, sp agree |
| Default | **off** (`-fopt-vregir` opt-in, croppable via `ARKCC_FEATURE_OPT_VREGIR`); recommended-pipeline increment -2 is far below the 200 bar |

## 1. What the pass does

Within the same `rme_3addr` entry, `vreg` branches:

1. **Class A use gate opened for vregir**: `if (!vreg && u > (long long)cnt + 2)` still skips
   groups in 3addr mode; under vregir a group is no longer dropped because it has more uses
   than definitions.  Measured alone, removing the 3addr gate gives 6,733 → 6,725 (-8); the full
   vregir result 6,724 is that -8 plus -1 from pure computation hoisting.
2. **New `r3_gvn_hoist`**: S139/S167 numbering only folds a duplicate onto a dominating
   definition; the same computation in two sibling arms has none and is paid twice.  After
   `r3_gvn`, identical pure computations are grouped by (op, aux, val, src0, src1) (`+ & | ^`
   commutative).  Groups with a dominance relation go back to the old rule; otherwise the
   intersection of dominator sets gives the LCA, every operand must already be available at the
   insertion point (defined in a block dominating the LCA, or earlier in the same block; negative
   slots rejected), a new vreg (`nv++`, cap 8192) is inserted before the first non
   `LABEL/PARAM/GETARG/PHI` instruction of the LCA block, original sites become `RM_NOP`, and
   readers are rewritten.  Only pure, non-trapping operations move (`RM_ALU` excluding `DIV/MOD`,
   `RM_ALU1`, `RM_TRUNC`); no memory is moved.
3. **S139 GVN and load CSE wired back in**: `rme_gvn` / `rme_gvn_loads` run when
   `vregir || (gvn && !3addr)` (early-return relaxed accordingly).  Load CSE has **0 hits** on
   the 95 TU corpus (repeated loads in `dma.c` are mostly `aux=65536` = `IR_AUX_VOLATILE` or use
   different address vregs; in-block duplicates were already eaten by `sse_opt`).
4. **Takes over `addrkeep`**: like 3addr, vregir skips `rme_addrkeep` (its logic is included).

## 2. Legality and boundaries

- **Value form only**: `rme_3addr` runs at `if (enable_opt_3addr || enable_opt_vregir)` after
  `rme_dce` and before `F.ins/tgt/bstart`; the entry has a hard `nv > 8192 || n > 20000` cap and
  new vregs respect 8192.
- **Dominance, reachability, insertion point**: reuse S167's block ranges, fall-through /
  successors, BFS reachability and dominator bitmaps; unreachable blocks are excluded; an empty
  LCA block makes the group decline.
- **Operand availability**: `r3_hoist_safe` admits pure computations only; src0/src1 must be
  defined before the insertion point on every path, otherwise the group is left grouped but not
  hoisted.
- **Scheduling equivalence**: the new def writes a fresh vreg, original defs become `RM_NOP`,
  readers (`src[]` and `args[]`) are rewritten; block count and instruction order otherwise stay,
  no function is added or removed.
- **Conservative decline**: out-of-range block, unresolved branch target, conditional branch
  without fall-through, allocation failure → return -1 and fall back to the previous path.

## 3. Implementation and switch

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_vregir;` (after `enable_opt_3addr`) |
| `src/config.c` | default `0`; parses `-fopt-vregir` / `-fopt-vregir=0/1` / `-fno-opt-vregir` (short name `vregir`); `ark_log` prints `opt_vregir=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_VREGIR`: 0 on `STM32_MIN` or when any of `3ADDR/GVN/SSA_EMIT` is cropped, else 1 (defined after `ARKCC_FEATURE_OPT_BOT2` to avoid forward macro references) |
| `src/main.c` | when compiled out, refuses by name: `Fatal error: C3900U: -fopt-vregir ...` |
| `src/backend/arm/backend_arm.c` | `R3Hoist` extended with aux/nsrc/src0/src1; new `r3_hoist_safe`, `r3_gvn_hoist`; `vreg` flag in `rme_3addr`, class A gate only for non-vregir, `r3_gvn_hoist` after `r3_gvn`, splice copies the new fields; GVN/loads call condition and early returns relaxed; `addrkeep` yields |
| `Makefile` | `test-vregir` target, wired into `test:` |
| `tests/run_vregir_tests.py` | five check groups (OFF IS OFF / pinned totals / 14 per-unit / function set / 4 firing + 1 declining fixture differential execution / cropped C3900U) |

## 4. Measurements

### 4.1 Best 15 arm per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `gpio.c` | 45 | 42 | 3 |
| `main.c` | 88 | 78 | 10 |
| `stm32f4xx_hal_cortex.c` | 390 | 387 | 3 |
| `stm32f4xx_hal_dma.c` | 1015 | 1015 | 0 (text changed) |
| `stm32f4xx_hal_exti.c` | 270 | 257 | 13 |
| `stm32f4xx_hal_flash.c` | 518 | 497 | 21 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 456 | 14 |
| `stm32f4xx_hal_gpio.c` | 457 | 446 | 11 |
| `stm32f4xx_hal_pwr.c` | 185 | 178 | 7 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 158 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 867 | 76 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 398 | 25 |
| `stm32f4xx_ll_utils.c` | 363 | 346 | 17 |
| `system_stm32f4xx.c` | 111 | 101 | 10 |
| **Total** | **6,937** | **6,724** | **213** |

14 units change, none grows, the other 81 are byte-identical.  Against S167 (6,733) only
`stm32f4xx_hal_flash.c` (502→497) and `stm32f4xx_hal_rcc.c` (871→867) change further, -9 total.

### 4.2 Combination arms and recommended pipeline

| Arm | Instructions | vs previous row |
|---|---:|---:|
| Best 15 arm | 6,937 | — |
| + `-fopt-3addr` | 6,733 | -204 |
| + `-fopt-vregir` (alone) | 6,724 | -213 (-9 vs 3addr) |
| Best 15 + `3addr keep coal2 immreuse` | 6,688 | -249 |
| Best 15 + `vregir 3addr keep coal2 immreuse` | **6,677** | **-260** (-11 vs 6,688) |
| 12-switch recommended pipeline | 7,172 | — |
| + `-fopt-3addr` | 7,002 | -170 |
| + `-fopt-vregir` | **7,000** | **-172** (-2 vs 3addr) |

On the recommended pipeline vregir saves only 2 more instructions, far below the 200 bar, so by
the "gain > 200 enters the recommended pipeline" rule it stays **off by default, opt-in**.  Best
15 with all 7 switches is 6,677, still **+1,052 (1.187x)** over armcc's 5,625: **armcc is not
beaten**.

### 4.3 Differential execution

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `sibling_const` | wide constant repeated in sibling branches | 74 | 71 | agree |
| `addr_sibling` | global address repeated in sibling branches | 87 | 84 | agree |
| `multi_use` | constant shared by several if chains | 76 | 73 | agree |
| `pure_hoist` | both arms compute `((x+y)<<3)`, `x+0x1234567` | 71 | 70 | agree (`r3_gvn_hoist` fires) |
| `plain` (decline) | `sum` loop, no candidate | 56 | 56 | byte-identical |

### 4.4 Switch semantics

- `OFF IS OFF`: Best 15 arm without the flag vs with `-fno-opt-vregir` are byte-identical over
  95 units, still 6,937 / 276,870 bytes.
- Cropped build (`-DARKCC_FEATURE_OPT_VREGIR=0`): `-fopt-vregir` is refused by name (`C3900U`);
  without the flag the output is byte-identical to the full build.
- Passing `-fopt-3addr` alongside is fine (same 6,724 as vregir alone); vregir is a superset.

## 5. Why only -9, not the 380–472 of S163

1. **S164–S167 already spent the earlier channels**: keep (-60), coal2 (-20), immreuse (-17),
   3addr (-204) add up to -301; the channels in the S163 380–472 account that the existing
   value-form RMIR could redeem (literal/base retention, copies, duplicate immediates, part of
   address/constant reloads) have landed.  vregir is an **increment** on 3addr, hence only -9.
2. **Narrow-constant merging is a negative result (reverted)**: letting class A accept narrow
   `RM_MOVI` made Best 15 worse: 6,937 → 7,253 / 7,244 / 7,190 across variants.  Single-def,
   single-use narrow constants were folded into immediates by `rme_constprep`; merging them into
   a shared vreg prevents that fold and adds register pressure and `MOV`s.  The S167 rule (wide
   `MOVI` and addresses only) is kept.
3. **Load CSE has 0 hits**: `rme_gvn_loads` merges nothing on the 95 TU corpus; repeated loads
   are volatile (`IR_AUX_VOLATILE`) or use different address vregs, and in-block duplicates are
   already handled by `sse_opt`.
4. **Cross-branch pure hoisting is limited by narrow-constant vreg splitting**: `r3_same_b`
   compares operand vreg ids, and the same narrow immediate (e.g. `MOV #37`) is materialised as
   a different vreg in each sibling branch, so the computation keys differ.  Only operands that
   share a vreg (parameters, class-A-merged wide constants) group; on real code this saves 1
   further instruction (the `pure_hoist` fixture shows it firing reliably, 71→70).
5. **bot2's two-form selection amplifies local regressions**: the value form does not win in
   every function; `bot2` picks the shorter of value-form and stack-machine form per function,
   so any locally worse value-form change raises the total directly (that is how the
   narrow-constant experiment failed).

## 6. Reproduction

```bash
python -X utf8 D:/AItools/tmp/s163/arm.py s168_base
python -X utf8 D:/AItools/tmp/s163/arm.py s168_3     -fopt-3addr
python -X utf8 D:/AItools/tmp/s163/arm.py s168_v     -fopt-vregir
python -X utf8 D:/AItools/tmp/s163/arm.py s168_v5    -fopt-vregir -fopt-3addr -fopt-keep -fopt-coal2 -fopt-immreuse
python -X utf8 D:/AItools/tmp/s167/m12.py rec12
python -X utf8 D:/AItools/tmp/s167/m12.py rec12_v -fopt-vregir
make test-vregir
```

## 7. Summary

- The S8b virtual-register IR rewrite is implemented as `-fopt-vregir`: Best 15 arm
  **6,724 (-213, -3.07%)**, **-9** over S167; with keep/coal2/immreuse/3addr **6,677 (-260)**.
- **armcc is still not beaten**: all 7 switches 6,677 / 5,625 = **1.187x**, still **+1,052**;
  recommended pipeline 7,000 / 5,625 = **1.244x**.
- Recommended-pipeline increment is only -2, far below 200 → **off by default, opt-in**;
  `OFF IS OFF` and cropped-build refusal (C3900U) both hold; `test-vregir` is green.
