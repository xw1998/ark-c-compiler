# S172: literal-pool same-value reload residency (`-fopt-poolreload`) — Best 15 arm **6,811 (-126, -1.82%)**, Best 15 + fullir + mem2reg arm **6,491 (-112, -1.70%)**, best stack **6,276 (-64, 1.116x armcc)**; below the 200 bar, off by default (opt-in); armcc still not beaten

**Conclusion**: the same `.word` value in the literal pool is loaded once per access site
inside a function, and different sites often refer to different `.Llit_*` symbols (especially in
MultiBuffer code: `LDR rD, .Llit_*` symbols differ, values are equal).  `-fopt-poolreload` is a
text-layer whole-function pass that groups every literal-load site by the loaded **value**,
gives each group with at least two legal sites a free holder register, inserts one new `.Llit`
load at the common dominator (LCA) of the sites, deletes the site loads and rewrites their
readers to the holder register; when the holder is not already saved it widens the PUSH/POP
lists and shrinks the `SUB/ADD sp` immediate by 4x the new register count so in-frame offsets
stay unchanged.
Best 15 arm **6,937 → 6,811 instructions (-126, -1.82%)**, bytes **276,870 → 274,165
(-2,705)**; Best 15 + fullir + mem2reg arm **6,603 → 6,491 (-112, -1.70%)**, bytes **266,933 →
264,506 (-2,427)**; 12-switch recommended pipeline **7,172 → 7,053 (-119)**; best stack
**6,340 → 6,276 (-64)**, bytes **261,705 → 260,284 (-1,421)**.  Gain **126 < 200 bar** →
off by default (opt-in); **armcc `-O2` (5,625) still not beaten**: best stack **6,276 / 5,625 =
1.116x, 651 instructions over**.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TU, `-O2`) | **6,937** instructions / 276,870 bytes |
| Best 15 + `-fopt-poolreload` | **6,811** / 274,165 (-126, -2,705 bytes) |
| Best 15 + fullir + mem2reg (off) | **6,603** / 266,933 |
| Above + `-fopt-poolreload` | **6,491** / 264,506 (-112, -2,427 bytes) |
| 12-switch recommended pipeline | 7,172 → **7,053** (-119, -2,629 bytes) |
| Best stack (off) | **6,340** / 261,705 |
| Above + `-fopt-poolreload` | **6,276** / 260,284 (-64, -1,421 bytes) |
| **Largest net gain** | **-126 instructions (-1.82%), -2,705 bytes** |
| Changed units | Best 15: 11 / 95; fullir+mem2reg: 12 / 95; recommended: 12 / 95; stack: 2 / 95 |
| Growing units | **0** (all arms) |
| Against armcc `-O2` (5,625) | Best 15 1.211x; fullir+mem2reg 1.154x; recommended 1.254x; best stack **1.116x** |
| Still short of armcc | best stack is still **651 instructions (+11.6%)** over |
| Differential execution | firing fixture 123→120: same return value, 512-byte SRAM snapshot and sp; one-use fixture byte-identical |
| Default | **off** (`-fopt-poolreload` opt-in, `ARKCC_FEATURE_OPT_POOLRELOAD` croppable; gain 126 below the 200 bar) |

## 1. What this pass does

`-fopt-poolreload` is a text-layer whole-function pass reusing the `lv_pass` infrastructure
(`keep_only == 4`).  The wrapper `ark_poolreload_function` runs up to 16 rounds of `lv_pass`
until nothing changes, called before `ark_keep_function` / `arm_skip_frame_opts` when
`g_config.enable_opt_poolreload && !fn_user_asm`:

1. **Pool value table**: scan `.Llit*` labels and the `.word` on the next line into a
   symbol → value map; newly inserted loads reuse an equal-valued symbol or add a new one.
2. **Site detection**: `LDR rD, .Llit_*` sites (destination r0–r12, not r6, no writeback, no
   branch/IT constraints), grouped by the loaded `.word` **value** — different symbols with
   the same value are one group.
3. **Legality and dominance**: per-site reachable-block BFS and line-level legality scan
   (`rdd`/branch/occupancy/`itwmask`/live ends); no illegal promotion across branches;
   dominators iterated up to 128 rounds.
4. **LCA and insertion**: groups processed in descending legal-site count; the LCA is the
   deepest reachable block in the intersection of the sites' dominator sets.  Insertion line
   `insl` is the earliest legal site line in the LCA block (or `blk[lca].last`, must not be
   IT).
5. **New `.Llit` label**: `labpick` only picks an available `.Llit` whose label line is after
   `insl` and whose label count stays within `(cnt+1)*4+8+4*(nins+1) <= 3900`; `LV_LAB_CAP=1024`
   is widened only for this pass, overflow declines the whole function.
6. **Holder register**: candidate order `pord = {4,5,7,8,9,10,11,12,0,1,2,3}`, strict
   `usedmask` — every register explicitly or implicitly used in the body is excluded, never
   clobbering a live value.  For an unsaved callee-saved holder: `fbytes > 0` requires
   `cur_extra < max_extra`, `max_extra = (fbytes - max_end) / 4`; `fbytes == 0` requires
   `((npr2 + cur_extra) & 1) == 0` (stack 8-byte alignment parity), otherwise refused.
7. **Rewrite**: insert `LDR rH, <lab>` at `insl`; drop site loads (`pdrop`); record and, after
   reparse, rewrite readers to `rH` via `prwn/prwf/prwt/prwo`.  Frame close merges the new
   register into the PUSH/POP save lists (`newmask2 = pushmask2 | calmask`), `newfb2 = fbytes -
   4 * nnew` must be at least `max_end` or else `((npr2 + nnew) * 4) % 8 == 0`; the `SUB/ADD
   sp` immediate shrinks by 4 per new register.
8. **Consistency check**: rebuild through `lv_same` + `keep_swap_reg` + `lv_rebuild`; any
   failure returns 0 and leaves the function untouched; success splices via `pp_splice`, sets
   `g_bk_longlist = 1` and returns `changed2`.

Difference from S164 `-fopt-keep`: keep retains the first load per `.Llit_n` **symbol** and
deletes later same-symbol loads (no cross-symbol, no cross-block, no frame widening); poolreload
groups by `.word` **value**, crosses symbols and promotes to the LCA block, at the cost of one
register and possibly wider PUSH/POP.

## 2. Legality and boundaries

- **Only inside the basekeep / literal-pool pass chain**: with the switch off the function
  never calls the pass and output is byte-identical.
- **Strict usedmask**: any register used in the body (including implicit reads) is excluded
  from holder selection; no existing value is evicted or clobbered; with no free register the
  group is dropped.
- **Insertion must precede sites**: `labpick` requires the new label line after `insl`; if the
  LCA block has no legal insertion point the group is refused.
- **Frame offsets preserved**: when a holder needs pushing, `SUB/ADD sp` immediates shrink by
  4 bytes per register and the new frame size must not fall below `max_end`; `fbytes == 0`
  applies the parity rule so `sp` stays aligned.
- **Fail-closed**: any reparse/rebuild check failure leaves the whole function unchanged.
- **Parser buffer fixes**: the existing `slab` label index changed from `signed char` to
  `short` (large function with 660 labels overflowed and truncated); the `cp_parse` operand
  window widens to 95 only when `(enable_opt_basekeep || enable_opt_poolreload) &&
  g_bk_longlist`, and `LV_LAB_CAP` widens only for `keep_only == 4`.  Non-matching functions
  parse byte-identically and existing pins are untouched.
- **OFF IS OFF**: all 95 units on the Best 15 / fullir+mem2reg / recommended-12 / best-stack
  arms are byte-identical with and without `-fno-opt-poolreload`, pinning 6,937 / 6,603 /
  7,172 / 6,340.

## 3. Implementation and switches

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_poolreload;` (`-fopt-poolreload`) |
| `src/config.c` | default `0`; parses `-fopt-poolreload` / `-fopt-poolreload=0/1` / `-fno-opt-poolreload` (short `poolreload`); `ark_log` prints `opt_poolreload=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_POOLRELOAD`: 0 for `STM32_MIN` or when `SSA_EMIT` is cropped, else 1; `ARKCC_NEED_LV` includes the macro |
| `src/main.c` | when compiled out, refused by name: `Fatal error: C3900U: -fopt-poolreload is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | new `lv_pass(..., keep_only == 4)` branch; `ark_poolreload_function` wrapper (up to 16 rounds); pool value table / site scan / dominance iteration / LCA / `labpick` / holder selection / frame close / reader rewrite; `slab` index `short`; `LV_LAB_CAP` and `cp_parse` conditional widening; keep helper guards widened to `KEEP \|\| POOLRELOAD` |
| `Makefile` | `test-poolreload` target, wired into the `test:` aggregate |
| `tests/run_poolreload_tests.py` | 6 gate groups (OFF IS OFF four arms / pins and per-unit / function set / rewrite-shape invariants / 2 fixtures differential execution / cropped build C3900U) |

## 4. Measurements

### 4.1 Best 15 arm per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 390 | 389 | 1 |
| `stm32f4xx_hal_dma_ex.c` | 1,239 | 1,182 | 57 |
| `stm32f4xx_hal_exti.c` | 270 | 266 | 4 |
| `stm32f4xx_hal_flash.c` | 518 | 497 | 21 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 464 | 6 |
| `stm32f4xx_hal_gpio.c` | 457 | 454 | 3 |
| `stm32f4xx_hal_pwr.c` | 185 | 182 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 929 | 14 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 419 | 4 |
| `stm32f4xx_ll_utils.c` | 363 | 356 | 7 |
| `system_stm32f4xx.c` | 111 | 105 | 6 |
| **Total (95 TU)** | **6,937** | **6,811** | **126** |

11 units change, none grows, the other 84 units are byte-identical; the function set of every
changed unit is unchanged.

### 4.2 Combined arms and recommended pipeline

| Arm | off | on | saved | bytes off → on |
|---|---:|---:|---:|---:|
| Best 15 | 6,937 | **6,811** | -126 | 276,870 → 274,165 (-2,705) |
| 12-switch recommended pipeline | 7,172 | **7,053** | -119 | 285,395 → 282,766 (-2,629) |
| Best 15 + fullir + mem2reg | 6,603 | **6,491** | -112 | 266,933 → 264,506 (-2,427) |
| Best stack | 6,340 | **6,276** | -64 | 261,705 → 260,284 (-1,421) |

All arms save 64–126 instructions, **below the 200 bar** → off by default (opt-in), not added
to the recommended pipeline.

- fullir+mem2reg arm, 12 changed units: `gpio.c` 36→34, `main.c` 77→76, `cortex` 385→384,
  `dma_ex` 1239→1182, `exti` 261→257, `flash` 424→414, `flash_ex` 467→461, `hal_gpio`
  423→422, `pwr` 172→170, `rcc` 920→905, `ll_utils` 363→356, `system` 111→105.
- recommended pipeline, 12 changed units: `hal.c` 223→222, `cortex` 409→408, `dma_ex`
  1245→1188, `exti` 274→270, `flash` 524→503, `flash_ex` 486→483, `hal_gpio` 495→493,
  `pwr` 186→181, `rcc` 988→980, `rcc_ex` 425→422, `ll_utils` 384→380, `system` 112→102.
- best stack, 2 changed units: `dma_ex` 1236→1179, `rcc` 848→841; the other 93 units are
  byte-identical.

### 4.3 Rewrite-shape invariants

Every changed unit passes: after removing `LDR rD, .Llit*` lines and masking register names,
the multiset of remaining lines is identical (body logic unchanged); only pool-load lines are
gone; PUSH/POP save-list line counts are unchanged and their register sets are supersets;
`SUB/ADD sp` immediates never grow and all differences are multiples of four.

### 4.4 Differential execution

Same methodology as before: identical off/on return value + 512-byte SRAM snapshot + sp equal
at return:

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `const_chains` | two if-else chains comparing the same four `0x2000F0xx` constants | 123 | 120 | agree |
| `single_use` (declining) | one pool load, does not pay back | 54 | 54 | byte-identical |

### 4.5 Switch semantics

- `OFF IS OFF`: all 95 units on the four arms (6,937, 6,603, 7,172, 6,340) are byte-identical
  without the flag and with `-fno-opt-poolreload`.
- Cropped build (`-DARKCC_FEATURE_OPT_POOLRELOAD=0`): `-fopt-poolreload` is refused by name
  (`C3900U`); without the flag output is byte-identical to the full build.

## 5. Why armcc is still ahead

1. **Only 64–126 instructions saved**: litpool, keep and immreuse already absorbed same-symbol
   duplicate loads; little cross-symbol same-value reloading is left, and each promoted group
   pays a register (possibly wider PUSH/POP) plus one new load at the LCA.
2. **Strict usedmask and frame rules are conservative**: many site groups are rejected because
   all registers are busy at the LCA or the frame has no headroom; the gains come mainly from
   the large functions `dma_ex` (-57), `flash` (-21), `rcc` (-14).
3. **The remaining gap is structural**: MOV/LOAD shapes in the hottest functions
   `HAL_RCC_OscConfig` and `HAL_DMA_IRQHandler`, address-taken local objects, and the 64-bit
   local in `HAL_RCC_GetSysClockFreq` need later structural work.
4. **The best arm is still 651 instructions (+11.6%) over**: 6,276 / 5,625 = 1.116x; beating
   armcc needs a larger structural change.

## 6. Reproduce

```bash
# Gate (8 sets of 95 TU comparisons, rewrite-shape checks, differential execution, cropped build)
make test-poolreload
# Four-arm measurement script (local temp dir)
python D:/AItools/tmp/s172/measure_pool.py
```

## 7. Conclusion

- `-fopt-poolreload` implements literal-pool same-value reload residency: group by `.word`
  value, insert one new `.Llit` load at the LCA, select the holder with a strict usedmask,
  widen PUSH/POP and shrink `SUB/ADD sp` together; Best 15 **6,937 → 6,811 (-126, -1.82%)**,
  Best 15 + fullir + mem2reg **6,603 → 6,491 (-112, -1.70%)**, recommended pipeline
  **7,172 → 7,053 (-119)**, best stack **6,340 → 6,276 (-64)**.
- Gain 126 < 200 bar → **off by default (opt-in)**; `OFF IS OFF` holds byte-for-byte, cropped
  builds refuse by name (`C3900U`), and `test-poolreload` is green.
- **armcc still not beaten**: best stack 6,276 / 5,625 = **1.116x**, 651 instructions
  (+11.6%) over; Best 15 + fullir + mem2reg + poolreload 1.154x, recommended pipeline 1.254x.
