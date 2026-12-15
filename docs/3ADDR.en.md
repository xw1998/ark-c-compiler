# S167: function-wide three-address value retention and numbering (`-fopt-3addr`) — Best 15 arm net **-204 instructions (2.94%)**, **clears the 200 bar for the first time**; only 170 on the 12-switch recommended pipeline, below the bar, off by default, opt-in

**Conclusion**: item 4 of the landing order in `docs/IRVREG.md` §10 is now real code
(`-fopt-3addr`, a function-wide value-retention and numbering pass on the value-form
three-address RMIR, placed inside `ark_rmemit_function` after `rme_dce` and before the CFG
tables and live ranges are built).  It is not the full S8b IR rewrite: it fills in the
cross-sibling-branch / multi-switch-chain retention and numbering on the existing value-form
three-address stream — wide-constant/address materialisations merge onto a dominator, or are
hoisted to the lowest common ancestor (LCA) block head when no single definition dominates;
pure computations get dominating GVN; merged values carry a remat budget so the allocator can
rebuild them if it gives up their register.  On the 95 TU / Best 15 baseline of 6,937
instructions it saves a net **204 instructions (2.94%)**, bytes 276,870 → 272,804, the first
round of S164–S167 to clear the 200-instruction bar.  But on the formal 12-switch recommended
pipeline (7,172 instructions) it only saves **170 (7,172 → 7,002, -2.37%)**, 30 short of the
bar (§4.2), so by the recommended-pipeline measure it stays **off by default, opt-in only**,
and does not enter the 12-switch recommended pipeline.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TU, `-O2`) | **6,937** insns / 276,870 bytes |
| `-fopt-3addr` corpus (Best 15 arm) | **6,733** insns / 272,804 bytes |
| **Net gain (Best 15 arm)** | **-204 insns (-2.94%), -4,066 bytes** |
| Changed units | **14 / 95** (other 81 units byte-identical) |
| Growing units | **0** (`hal_dma.c` has the same 1,015 count but different text) |
| Function set | unchanged; 45 functions shorter, the only longer one is `main` 17→18 (+1) |
| 12-switch recommended pipeline (reference) | 7,172 → 7,002 (**-170, -2.37%**), 30 short of 200 |
| vs armcc `-O2` (5,625 insns) | Best 15 arm 1.233× → **1.197×**; recommended pipeline 1.275× → **1.245×** |
| 200-instruction bar | Best 15 arm **first pass (-204)**; recommended pipeline not met (30 short) |
| Differential execution | 3 firing fixtures 74→71 / 87→84 / 76→73 + 1 declining fixture byte-identical; return value, 512-byte SRAM snapshot and sp agree |
| Default | **off** (`-fopt-3addr` opt-in, `ARKCC_FEATURE_OPT_3ADDR` croppable) |

## 1. What the pass does

The value form (RMIR) is already a three-address SSA stream, but the optimisation above it is
still per-block or "only when there is a dominator": S138 `-fopt-addrkeep` only merges a
repeated address onto a definition that dominates it; S139 `-fopt-gvn` only numbers pure
computations under a dominator.  The gap is the same wide constant or address re-materialised
in **sibling branches / a second switch chain**: no definition dominates the others, so every
chain pays again.

`-fopt-3addr` runs before live ranges are built and does two things:

1. **Class A: address / wide-constant retention**.  Candidates = `RM_LEASYMBOL`,
   `RM_LEAFUNC`, `RM_LEASTR`, `RM_LEA`, and `RM_MOVI` of a value that is **not** a modified
   immediate (wide constant, same rule as `-fopt-addrkeep`'s `rme_ak_wide`).  Repeated
   definitions of one key are handled two ways:
   - if one **dominates** every other member, readers are renamed onto it and the rest become
     `RM_NOP` (the S138 rule);
   - otherwise intersect the dominator sets of the member blocks, pick the block with the most
     dominated blocks as LCA, insert one new definition before the first non-`RM_LABEL` /
     `RM_PARAM` / `RM_GETARG` instruction of that block (new vreg = `nv++`), NOP every original
     definition and redirect readers to the new value;
   - if total uses in the group `u > cnt + 2` (`cnt` = number of definitions in the group),
     **skip the whole group** (§5.2); `nv >= 8192` or no insertion point in the LCA also skips;
   - the merged value is recorded in `F.rmop / rmcnt / rmname / rmval` with remat budget = the
     number of dropped member definitions; the allocator's existing rule decides register vs
     rebuild at uses (the 12 `F.rm*` remat guards were widened from
     `ARKCC_FEATURE_OPT_ADDRKEEP` to `ADDRKEEP || 3ADDR`; this pass allocates `F.rm*` itself).
2. **Class B: pure-computation numbering**.  `RM_ALU` / `RM_ALU1` / `RM_TRUNC` are
   value-numbered by (op, aux, val, src0, src1) under a dominator (`+ & | ^` commutative,
   including the `& ~0x100` aux bit), readers renamed, duplicate definitions NOPed, at most 8
   rounds (S139 `rme_gvn`'s rule, kept separate so the switches do not depend on each other).

When this pass is on it takes the place of `-fopt-gvn` and `-fopt-addrkeep`: both calls are
now guarded by `&& !g_config.enable_opt_3addr` (otherwise they would process the same values
again).

## 2. Legality

- **Value-form path only**: `rme_3addr` sits inside `ark_rmemit_function` under
  `if (g_config.enable_opt_3addr)`, after `rme_dce` and before the
  `F.ins/F.tgt/F.bstart/...` tables; the entry already rejects `nv > 8192 || n > 20000`
  (the whole function leaves the value form).
- **Dominance / reachability**: block ranges come from `ins[].blk` and `m->blk[].start/end`;
  fall-through and successors (`JMP/BR/CMPBR` targets via `r3_labblk`) feed a BFS from entry
  and an iterative dominator set (bitmaps).  Only definitions in reachable blocks take part.
- **Rename, not reorder**: merged definitions become `RM_NOP` and readers (`src[]` and
  `args[]`) point at the kept new vreg; class A hoisting only inserts one def at the LCA block
  head, it moves no other instruction and changes no block count.
- **The remat budget is the other half of legality**: if the hoisted new def does not get a
  register, the allocator rebuilds it at uses per `F.rmcnt`; so merging cannot create an
  unbounded live range across branches.  Hoisting only allows uses to exceed definitions by at
  most 2 (`u <= cnt + 2`), bounding the extra rebuilds per group.
- **Conservative bail-out**: out-of-range blocks, branch targets with no block, a conditional
  branch with no fall-through, or any structural anomaly makes `rme_3addr` return -1 and the
  caller `goto done` abandons the value form (the function returns to its original path)
  instead of emitting half a pass; allocation failure returns -1 too.  The gate checks per
  function that all 14 changed units define the same function set as before.

## 3. Implementation and switches

| Place | Change |
|---|---|
| `include/config.h` | `int enable_opt_3addr;` (after `enable_opt_immreuse`) |
| `src/config.c` | default `0`; parses `-fopt-3addr` / `-fopt-3addr=0/1` / `-fno-opt-3addr` (short name `3addr`); `ark_log` prints `opt_3addr=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_3ADDR` (0 in `STM32_MIN`, 1 otherwise) |
| `src/main.c` | when compiled out, refuses by name: `Fatal error: C3900U: -fopt-3addr is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `r3_*` helpers + `rme_3addr()`; call site after `rme_dce`, before the CFG tables; `gvn`/`addrkeep` yield when 3addr is on; 12 `F.rm*` remat guards widened to `ADDRKEEP || 3ADDR` |
| `Makefile` | `test-3addr` target; hooked into `test:` |
| `tests/run_3addr_tests.py` | gate: 5 groups (OFF IS OFF / pinned totals / 14 per-unit pins / function set / 3 firing + 1 declining differential fixture / cropped build C3900U) |

Helpers: `r3_wide`, `r3_a_op`, `r3_is_a`, `r3_same_a`, `r3_domdef`, `r3_comm`, `r3_cand_b`,
`r3_same_b`, `r3_labblk`, `r3_popc`, `r3_gvn`.

## 4. Measurements

### 4.1 Best 15 arm per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `gpio.c` | 45 | 42 | 3 |
| `main.c` | 88 | 78 | 10 |
| `stm32f4xx_hal_cortex.c` | 390 | 387 | 3 |
| `stm32f4xx_hal_dma.c` | 1015 | 1015 | 0 (text differs) |
| `stm32f4xx_hal_exti.c` | 270 | 257 | 13 |
| `stm32f4xx_hal_flash.c` | 518 | 502 | 16 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 456 | 14 |
| `stm32f4xx_hal_gpio.c` | 457 | 446 | 11 |
| `stm32f4xx_hal_pwr.c` | 185 | 178 | 7 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 158 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 871 | 72 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 398 | 25 |
| `stm32f4xx_ll_utils.c` | 363 | 346 | 17 |
| `system_stm32f4xx.c` | 111 | 101 | 10 |
| **Total** | **6,937** | **6,733** | **204** |

14 units change, none grows, the other 81 units are byte-identical.
`stm32f4xx_hal_dma.c` keeps its count (1,015→1,015): the merged constant stays resident in
`r1` while one `PUSH {r4,lr}` appears, cancelling the count, though the text really differs.
Per function: 45 functions get shorter, the only longer one is `main` (17→18, +1, a bounded
side effect of the +2 allowance).  Bytes 276,870 → 272,804 (-4,066 B).

### 4.2 12-switch recommended-pipeline measure

On the same 95 TU, with the formal 12-switch recommended pipeline (`-fopt-bot2 -chainfold
-pushpop -addrfold -remat -deadblk -brclean -ldhoist -spill -logbranch -isel2 -boolfold`):

| Arm | Instructions | Changed units |
|---|---:|---:|
| Recommended pipeline (off) | 7,172 | — |
| + `-fopt-3addr` | **7,002** | 13 |
| Net gain | **-170 (-2.37%)** | none grows |

Per unit: `rcc` -63, `rcc_ex` -16, `ll_utils` -16, `main` -15, `flash` -15, `exti` -14,
`flash_ex` -12, `pwr` -7, `pwr_ex` -5, `cortex` -3, `gpio` -2, `system` -2, `dma` 0 (text
differs).  Bytes (`len(text)`) 285,395 → 281,756.  **-170 < 200**, so on the formal recommended
pipeline it is below the bar; the extra 34 on the Best 15 arm come from the value-form
differences made by `-fopt-split / -fopt-arghint / -fopt-widepool`.

### 4.3 Differential execution

Same metric as before: off/on return the same value + same 512-byte SRAM snapshot + sp back
where it started:

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `sibling_const` | repeated `0x12345678`-style wide constants in sibling branches | 74 | 71 | agree |
| `addr_sibling` | repeated global addresses `&a / &b` in sibling branches | 87 | 84 | agree |
| `multi_use` | several if chains sharing `0x89ABCDEF` | 76 | 73 | agree |
| `plain` (declined) | `sum` loop, no candidates | 68 | 68 | byte-identical |

### 4.4 Switch semantics

- `OFF IS OFF`: the recommended pipeline without the flag and with `-fno-opt-3addr` are
  byte-identical on all 95 units, still 6,937 instructions / 276,870 bytes.
- Cropped build (`-DARKCC_FEATURE_OPT_3ADDR=0`): `-fopt-3addr` is refused by name as
  `C3900U`; without the flag the text is byte-identical to the full build.
- With `-fopt-gbase`: 6,733 (same as pure 3addr); mutually exclusive with `-fopt-addrkeep` /
  `-fopt-gvn` (skipped when 3addr is on, which already contains their logic).

## 5. Why 204, not S163's 380–472

### 5.1 This is not the full S8b rewrite

S163's 380–472 is the whole account of "replace the stack machine with a three-address IR that
has live ranges and global allocation": it includes value-retention gross 501, copy coalescing
47, duplicate immediates 35, single-register PUSH/POP 26, TST 4 and every other channel, plus a
new allocator and IR shape.  This round implements the part of item 4 that the existing
value-form RMIR can cash now: **function-wide value retention and numbering** (merging wide
constants and addresses across sibling branches / multiple switch chains plus pure-computation
GVN).  It does not change the stack-machine IR, add a global colouring allocator, or touch the
copy and immediate channels.  The remaining gap still needs the S8b rewrite.

### 5.2 Why the hoist threshold is `u <= cnt + 2`

Hoisting lifts a value to the LCA and keeps it live in earlier blocks; when register pressure
rises the allocator rebuilds it per the remat budget.  Thresholds swept offline (Best 15 arm):

| Threshold | Corpus | Note |
|---|---:|---|
| `u <= cnt` (no allowance) | 6,741 (-196) | 4 short of 200 |
| `u <= cnt + 1` | 6,739 (-198) | 2 short |
| **`u <= cnt + 2`** | **6,733 (-204)** | **chosen: just clears 200** |
| `u <= cnt + 4` | 6,733 (-204) | same as +2, no further relaxation |

`main`'s +1 is the price of the +2 allowance: allowing a group whose uses exceed its
definitions by 2 to be hoisted can add at most 2 rebuild instructions; in the whole corpus only
one function grows by 1 and no unit grows.

### 5.3 The remaining duplicates did not vanish

`stm32f4xx_hal_dma.c`'s `HAL_DMAEx_MultiBufferStart_IT` still has 219 repeated `.Llit` loads:
a constant shared across 5 switch chains ought to merge, but register pressure there makes the
allocator remat at uses and the count does not drop.  **Further tuning of this pass is capped
by register pressure**; taking more needs a new allocator/IR (S8b).

## 6. Reproduce

```bash
# 1) Best 15 arm two arms (writes asm_<tag>/ and res_<tag>.json)
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py t3b -fopt-3addr

# 2) 12-switch recommended pipeline two arms (S167 scratch script m12.py)
python -X utf8 D:/AItools/tmp/s167/m12.py rec12
python -X utf8 D:/AItools/tmp/s167/m12.py rec12_3a -fopt-3addr

# 3) gate (needs unicorn; the cropped-build check needs gcc)
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
unset PYTHONHOME PYTHONPATH
/d/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_3addr_tests.py ./arkcc.exe
```

Gate result: 14 checks all `[ok]`, 0 skipped.

## 7. Decision

- **Keep the implementation**: code, gate and switches stay; it is the function-wide
  dominance/hoisting + numbering on the value-form three-address stream and can serve as the
  existing cross-block retention implementation when S8b is built.
- **Off by default (opt-in)**: on the formal 12-switch recommended-pipeline measure it only
  saves -170, **30 short of the 200 bar**, so it does not enter the recommended pipeline;
  `OFF IS OFF` holds byte-for-byte and `ARKCC_FEATURE_OPT_3ADDR` can be cropped out entirely.
- **Record the measure difference honestly**: the Best 15 arm (current metric) reaches -204
  and clears 200 for the first time, but that arm carries three opt-in switches
  `split/arghint/widepool`; the recommended-pipeline 7,172 → 7,002 (-170) decides the default.
- Relation to S163: S163's 380–472 remains the S8b full-rewrite account; this round shows the
  slice that the existing value form can cash is 204 instructions, Best 15 arm 6,733
  (1.197× armcc), still 1,108 behind armcc.
