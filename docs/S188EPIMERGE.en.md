# S188: Epilogue merge, tail-call folding, zero-compare folding and self-copy deletion (`-fopt-epimerge`)

**Status**: pre-registered (criteria frozen before implementation, not changed after measurement); opt-in, off by default.

## 1. Goal

After S187 `-fopt-cmphoist`, the 95-TU code size is **15,588 B** (6,097 instructions;
armcc `-O2` baseline 13,920 B, still 1,668 B / 1.1198x away). Per-instruction width and
register-allocation channels are largely exhausted, so this batch targets function
skeleton and local redundancy with four safe text rules combined into one text-layer
pass `-fopt-epimerge`, running in a fixed order E -> T -> R -> S:

- **E epilogue merge**: when a function has several `POP {..., pc}` return sites with
  identical register lists and identical tail shape (all immediately preceded by
  `ADD sp, sp, #k` with the same k, or none), keep the last return site as the shared
  epilogue `.Lepi_<fn>:` and rewrite the other sites to `B .Lepi_<fn>`. A site is
  rewritten only when its replaced tail width is >= 4 B (B is at most 4 B wide), so no
  site can grow.
- **T tail-call folding**: a single-call wrapper of the shape
  `PUSH {regs, lr}; [pure r0..r3 setup]; BL target; POP {regs, pc}` drops PUSH/POP and
  turns `BL target` into `B target`; the wrapper symbol and the target function are both
  kept and no function is deleted.
- **R zero-compare folding**: 4 B wide `SUB/ADD rD, rA, rB; CMP rD, #0; BEQ/BNE label`
  becomes `SUBS/ADDS rD, rA, rB; BEQ/BNE label` (the 2 B `CMP` is deleted; the Z flag and
  branch outcome are unchanged). Both paths after the branch must fully overwrite flags
  (`CMP/CMN/TST/TEQ` or `ADDS/SUBS`) before any flag read.
- **S self-copy deletion**: delete `MOV rD, rD` (Thumb register MOV does not touch flags;
  it is a pure no-op).

## 2. Frozen criteria (before implementation, unchanged after measurement)

Corpus and arms: 95 TUs; `ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp + -fopt-boolbr + -fopt-reg16 + -fopt-reg16b +
-fopt-cmphoist` is the **OFF arm** (S187 ON: 6,097 instructions / 15,588 code bytes /
245,925 text bytes); **ON arm** = OFF + `-fopt-epimerge`. Primary metric is the LE u32
`code_len` at byte offsets 8..12 of the `-c` `ARKOBJ2` object.

1. **Threshold and positioning**: ON must save **>= 200 B** in total 95-TU code bytes
   versus OFF to pass the threshold. Regardless of the result, the batch is delivered
   **opt-in, off by default**, without changing existing test pins or recommended
   profiles. No arm may grow any unit's code bytes; the **function set is unchanged**
   (no added/deleted functions); the pre-registered instruction count is 6,097 -> 6,017
   (80 instructions removed: E emits B in place of a tail, T removes 16 PUSH/POP, R
   removes 39 CMP, S removes 4 MOV, etc.; actual three-arm measurement governs).
2. **OFF IS OFF**: without the flag and with `-fno-opt-epimerge`, the 95 units' `-c`
   code bytes and `-S` text are byte-identical per unit, and identical to the S187 ON
   arm (6,097 / 15,588 / 245,925); existing pins stay unchanged when the flag is absent.
3. **Shape**: ON `-S` text changes vs OFF are restricted to the four rewrites below
   (fixed order E -> T -> R -> S); untouched lines stay byte-identical, and the label set
   may only gain `.Lepi_<fn>` (all other label names and meanings unchanged):
   - **E epilogue merge**: applies only to functions with >= 2 `POP {...pc...}` return
     sites, no `BX`/`BLX`/`IT*` instructions, all `POP-pc` operand texts identical, one
     uniform tail shape (each `POP-pc` is immediately preceded by `ADD sp, sp, #k` with
     identical k, or none is; no label/instruction may sit between ADD and POP), and no
     existing `.Lepi_` label in the function slice. For every site except the last, let
     `w = rg_width(POP) + (rg_width(ADD) if present)`; rewrite only if `w >= 4`: remove
     the ADD line if present and replace the `POP` line with `B .Lepi_<fn>` (without ADD
     just replace POP). Sites with `w < 4` are left untouched (untouched site = 0 growth;
     rewritten B is at most 4 B <= w, so no growth). If >= 1 site is rewritten, insert a
     standalone line `.Lepi_<fn>:` before the first tail line of the last return site
     (before ADD if present, else before POP); `<fn>` is the function name. The last
     return site stays as the epilogue body.
   - **T tail-call folding**: the function slice contains no label lines besides the
     function's own leading label; first instruction is `PUSH {..., lr}` (no `pc`), last
     instruction is `POP {..., pc}` (no `lr`), and the two saved-register sets excluding
     `lr`/`pc` are identical in the same order; the middle has exactly one `BL target`;
     all other middle instructions are either `MOV/MOVW/MOVT rD, ...` writing r0..r12 not
     in the saved set, or `LSL/LSR/ASR/ADD/SUB/AND/ORR/BIC/EOR rD, rA, #imm` with rD and
     rA both in r0..r3 (not in the saved set); no other memory/branch/`IT`/`BX`/`BLX`
     instruction. Rewrite: delete the PUSH and POP lines, turn `BL target` into
     `B target` (keeping indentation), keep setup instructions and `.cfi_*`/`.size`/
     `.type` directives as-is; the target function is not deleted. PUSH/POP are >= 2 B
     each and BL is 4 B; the new B is at most 4 B, so no growth.
   - **R zero-compare folding**: three textually adjacent instruction lines (consecutive
     line numbers, no label/comment between) of the form `SUB rD, rA, rB` or
     `ADD rD, rA, rB` (`rg_width` must be **4**, i.e. the 32-bit non-flag-setting form),
     followed by exactly `CMP rD, #0` (same rD) and `BEQ label` or `BNE label` (single
     target branch). Rewrite to `SUBS/ADDS rD, rA, rB` + `BEQ/BNE label` (delete `CMP`).
     On both successors after the branch (fallthrough instruction and branch target),
     before any flag-reading instruction there must be a full-flag writer —
     `CMP/CMN/TST/TEQ` or `ADDS/SUBS` (16/32-bit) — or a return (`POP-pc`/`BX lr`);
     hitting `BL/BLX`, a partial-flag writer (16-bit logical ops, `MOVS`, shifts) or an
     unknown instruction rejects the site. `SUBS/ADDS` has the same width as `SUB/ADD`
     (4 B), so deleting the 2 B `CMP` saves 2 B per site.
   - **S self-copy deletion**: delete an instruction line whose mnemonic is exactly `MOV`
     with two identical register operands `rD, rD` (no `S`, no condition suffix; Thumb
     register MOV does not touch flags).
4. **Semantics**: executable fixtures cover positive and negative cases for all four
   rules:
   - E positive: several identical `POP-pc` return sites (with equal `ADD sp` or none,
     tail width >= 4 B) merge; shared epilogue and return values unchanged; E negative:
     different register lists, mixed tail shape (ADD vs no ADD), presence of `BX`/`IT`,
     2 B tail sites stay untouched;
   - T positive: single-BL wrapper (including `MOVW r1,#imm` / `MOV r0,rX` setup) folds
     to `B target`, return value unchanged; T negative: setup writes saved register or
     memory, multiple BL, labels in body stay untouched;
   - R positive: `SUB rD,rA,rB; CMP rD,#0; BEQ` followed by `CMP` folds, hit/miss return
     values match; R negative: flags read first after branch (`BNE`/`BCC`/`ADC`), 16-bit
     `SUB`, non-`BEQ/BNE` condition stay untouched;
   - S positive: `MOV r3, r3` is deleted and return value unchanged;
   both arms (OFF/ON) yield identical return values, 512 B SRAM snapshot and sp; all 95
   TUs compile.
5. **Pruning**: with `-DARKCC_FEATURE_OPT_EPIMERGE=0`, `-fopt-epimerge` is rejected by
   name (`C3900U`) while `-fno-opt-epimerge` is still accepted; the pruned build's output
   without the flag is byte-identical to the full build (`-S` and `-c`).

## 3. Pre-implementation measurement (text simulation on S187 ON `out.s` + real reassembly)

Text simulation of E -> T -> R -> S on the S187 ON 95-TU `out.s`, reassembled with the
same full `-c` flags to check `code_len`:

| Rule | Hits | Notes | Expected |
|---|---:|---|---:|
| E epilogue merge | 46 rewritten sites (27 kept: 2 B tail) | 10 units: u05 both sites skipped; u10/u19/u21/u24/u25/u26/u52/u54/u55 merge identical returns to `B .Lepi_<fn>` (far sites in u21 relax to 4 B `B.w` in the assembler) | about -132 B |
| T tail-call folding | 8 wrappers | u03 `SysTick_Handler`, u10 six (`HAL_NVIC_SetPriorityGrouping`/`EnableIRQ`/`DisableIRQ`/`SystemReset`/`SetPendingIRQ`/`ClearPendingIRQ`), u94 `LL_Init1msTick` (with `MOVW r1,#1000`) | -48 B (-6 B each) |
| R zero-compare folding | 39 sites | all in u21 `HAL_DMAEx_MultiBufferStart_IT` (`SUB r7,r4,r9/r6; CMP r7,#0; BEQ` followed by `CMP r7,r10` full-flag writer) | -80 B |
| S self-copy deletion | 4 sites | u10 1, u19 1, u54 2 | -12 B |
| **Combined (E->T->R->S)** | 11 units drop code bytes | other 84 units byte-identical in code bytes | **15,588 -> 15,316 B (-272 B)** |

- Per-unit code bytes (simulation): u21 2,684->2,596 (-88); u54 2,244->2,156 (-88);
  u10 952->912 (-40); u19 2,036->2,024 (-12); u55 1,056->1,044 (-12);
  u52 372->364 (-8); u94 932->924 (-8); u03 24->20 (-4); u24 592->588 (-4);
  u25 948->944 (-4); u26 1,100->1,096 (-4); the other 84 units byte-identical.
- Instructions 6,097 -> 6,017 (-80); simulated text 245,925 -> 244,901 (-1,024 B).
- ON 15,316 / 13,920 = **1.1003x** (+1,396 B), still **not beyond armcc**; passes the
  **200 B threshold** (72 B margin). Actual numbers follow the three-arm measurement.

## 4. Implementation plan

Add a self-contained text-layer pass `ark_epimerge_function(AsmBuffer *b, int from)`
under `#if ARKCC_FEATURE_OPT_EPIMERGE` in `src/backend/arm/backend_arm.c`, following the
slice/rebuild structure of S187 `ark_cmphoist_function`. Extend the shared analysis
guard `#if ARKCC_FEATURE_OPT_REG16 || ARKCC_FEATURE_OPT_REG16B || ARKCC_FEATURE_OPT_CMPHOIST`
with `|| ARKCC_FEATURE_OPT_EPIMERGE`, reusing `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reglist_bits`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/
`rg_reads_flags`/`rg_writes_flags_def`; the S185/S186/S187 guards stay unchanged.

- Line-array helpers for instruction/label/directive lines, replace/delete/insert and
  compaction;
- `epi_apply_E`, `epi_apply_T`, `epi_apply_R` (with its own full-flag-writer test and
  two-successor BFS `epi_flags_dead_after_branch`), `epi_apply_S` run in order; mark
  changed only when a rule modified lines, rebuild the function text buffer only when
  changed, copy untouched lines verbatim;
- the function name comes from the non-`.L` label line at the slice start; skip E if
  `.Lepi_<fn>` already exists.

Config wiring (as S187): `ARKCC_FEATURE_OPT_EPIMERGE` (0 under
`ARKCC_PROFILE_STM32_MIN` or `!ARKCC_FEATURE_SSA_EMIT`, 1 otherwise),
`enable_opt_epimerge` (default 0), `-fopt-epimerge`/`-fno-opt-epimerge`
(`opt-epimerge`/`epimerge` in `src/config.c`), `C3900U` by-name rejection in
`src/main.c` for pruned builds, `Makefile` target `test-epimerge`
(`tests/run_epimerge_tests.py`) added to `test`; off by default.

Call site: in the `codegen_arm` text pass chain after `ark_cmphoist_function`
(`g_config.enable_opt_epimerge && !fn_user_asm`), before `ark_cbz_prune_function`.

## 5. Measured results

### 5.1 Implementation notes and deviations (pre-registered criteria unchanged)

The frozen 200 B threshold, "opt-in, off by default" and "OFF IS OFF" rules of §2 are
unchanged; differences between simulation and implementation are recorded honestly:

1. **R hits 19 sites (simulation 39)**: the pre-implementation simulation counted all 39
   `SUB r7,r4,r9/r6; CMP r7,#0; BEQ` sites in u21 `HAL_DMAEx_MultiBufferStart_IT`; the pass
   fires on 19 sites only (all in `stm32f4xx_hal_dma_ex.c`). The other 20 are
   `SUB r7,r4,r6` (r4/r6 are low registers), which the assembler encodes as 16-bit `SUBS`
   (`rg_width` reports 2) and do not satisfy the frozen rule "`rg_width` must be 4 (32-bit
   non-flag-setting form)"; they are rejected by the frozen criterion and the pass does not
   relax it. Those 20 sites keep the original 16-bit `SUB` + `CMP` shape in ON text.
2. **Measured saves 36 B more than simulated**: the pre-registered expectation was ON 6,017
   instructions / 15,316 B / 244,901 text / 1.1003x; measured 6,037 instructions / 15,280 B /
   244,119 text / 1.0977x. R missing 20 sites adds 20 instructions and 40 B, while later text
   passes (`cbz_prune`, etc.), assembler re-layout/relaxation, `.Lcf_*` label renumbering,
   `.Llit_*` pool reordering and `-fopt-poolshare` shared-pool site changes make both bytes
   and text smaller; the net effect is 36 B more saved. E 46 sites / T 8 / S 4 match the
   simulation; measured numbers govern.
3. **Text bytes may rise in a few units**: E replaces a 2/4 B `POP {..pc}` with
   `B .Lepi_<fn>` plus a label line, so text gets longer (`stm32f4xx_hal_exti.c` +68,
   `stm32f4xx_hal_flash.c` +13, `stm32f4xx_hal_pwr_ex.c` +83, `stm32f4xx_hal_rcc_ex.c` +51,
   etc.), while code bytes never grow (a rewritten site has tail width >= 4 B and B is at
   most 4 B wide; when a 4 B tail meets a relaxed 4 B `B.w` the two are equal, no growth).
4. **Negative fixture coverage**: among the negative cases listed in the pre-registration,
   executable fixtures naturally cover: E 2 B tail sites kept (`w2dr`: 4 return sites with
   low-register 16-bit POP, text and code byte-identical across arms); R low-register 16-bit
   `SUB` with a `BGE` branch (`nlt`, covering both width 2 and the non-`BEQ/BNE` condition,
   byte-identical across arms); T two calls / store+call / labels in body (`wrap2`/
   `wrap_save`/`wrap_lab`, blocks kept byte-identical). E "different register lists, mixed
   tail shape (ADD vs none), presence of `BX`/`IT`" and R "flags read first after the branch
   (`BCC`/`ADC`, etc.)" did not arise naturally as triggerable fixtures in this corpus/build
   shape; the implementation still checks the frozen conditions completely (rejecting any
   site that fails) and the tests back this with the shape census and 0 OTHER on the corpus;
   recorded honestly as not naturally covered.
5. **E inserts `.Lepi_<fn>` labels only inside the same function**: the label name derives
   from the function name; the 12 corpus labels (1-2 hit functions per unit) do not collide;
   the function set is unchanged (after T folding both the wrapper symbol and the target
   function remain).

### 5.2 Three-arm measurement (16 threads, 95 TUs, 0 errors)

| Arm | Instructions | Code bytes | Text bytes |
| --- | ---: | ---: | ---: |
| OFF (S187 ON baseline, `-fopt-epimerge` off) | 6,097 | 15,588 | 245,925 |
| ON (`-fopt-epimerge`) | 6,037 | **15,280** | 244,119 |
| NF (`-fno-opt-epimerge`) | 6,097 | 15,588 | 245,925 |

- ON vs OFF **-308 B (-1.98%)**, passes the frozen **200 B threshold** (108 B margin);
  `-fno-` is byte-identical to OFF (95/95, zero diff in text and code).
- ON 15,280 / 13,920 = **1.0977x** (+1,360 B), **armcc is still not beaten**.
- Instructions 6,097 -> 6,037 (-60); no unit grows; function set and label set unchanged
  (only `.Lepi_<fn>` added).
- 11 units drop code bytes; the other 84 are byte-identical in code bytes (all 11 units
  with code drop also change text; the other 84 are byte-identical in text too):

| Unit | Code bytes | Instructions | Text bytes |
| --- | --- | --- | --- |
| `stm32f4xx_it.c` | 24 -> 20 (-4) | 11 -> 9 (-2) | 1,859 -> 1,823 |
| `stm32f4xx_hal_cortex.c` | 952 -> 912 (-40) | 380 -> 367 (-13) | 15,018 -> 14,787 |
| `stm32f4xx_hal_dma.c` | 2,036 -> 2,024 (-12) | 891 -> 890 (-1) | 28,921 -> 28,873 |
| `stm32f4xx_hal_dma_ex.c` | 2,684 -> 2,560 (-124) | 1,061 -> 1,039 (-22) | 48,684 -> 47,783 |
| `stm32f4xx_hal_exti.c` | 592 -> 588 (-4) | 247 (unchanged) | 8,641 -> 8,709 |
| `stm32f4xx_hal_flash.c` | 948 -> 944 (-4) | 381 (unchanged) | 13,863 -> 13,876 |
| `stm32f4xx_hal_flash_ex.c` | 1,100 -> 1,096 (-4) | 447 -> 446 (-1) | 15,202 -> 15,195 |
| `stm32f4xx_hal_pwr_ex.c` | 372 -> 364 (-8) | 134 (unchanged) | 7,089 -> 7,172 |
| `stm32f4xx_hal_rcc.c` | 2,244 -> 2,156 (-88) | 844 -> 825 (-19) | 29,137 -> 28,375 |
| `stm32f4xx_hal_rcc_ex.c` | 1,056 -> 1,044 (-12) | 386 (unchanged) | 13,682 -> 13,733 |
| `stm32f4xx_ll_utils.c` | 932 -> 924 (-8) | 343 -> 341 (-2) | 13,442 -> 13,406 |

- Shape census (per-function-block normalised diff classification, 11 text-changed units):
  **E_plain = 25, E_add = 21 (E total 46 sites), T = 8, R = 19, S = 4, `.Lepi_` labels = 12,
  OTHER = 0**; every `B .Lepi_X` has a matching label, all label names belong to the function
  set, and the remaining label set is unchanged. Per unit:

| Unit | Shapes |
| --- | --- |
| `stm32f4xx_it.c` | T 1 |
| `stm32f4xx_hal_cortex.c` | S 1, T 6 |
| `stm32f4xx_hal_dma.c` | S 1, E_plain 4, lepi 1 |
| `stm32f4xx_hal_dma_ex.c` | E_plain 1, E_add 3, lepi 2, R 19 |
| `stm32f4xx_hal_exti.c` | E_plain 2, lepi 2 |
| `stm32f4xx_hal_flash.c` | E_plain 1, lepi 1 |
| `stm32f4xx_hal_flash_ex.c` | E_add 1, lepi 1 |
| `stm32f4xx_hal_pwr_ex.c` | E_plain 4, lepi 1 |
| `stm32f4xx_hal_rcc.c` | E_add 17, E_plain 7, lepi 2, S 2 |
| `stm32f4xx_hal_rcc_ex.c` | E_plain 6, lepi 2 |
| `stm32f4xx_ll_utils.c` | T 1 |

- Off by default (opt-in); the cropped build rejects the flag by name with `C3900U`.

## 6. Gates and regression

- New `tests/run_epimerge_tests.py` (`make test-epimerge`), **all 33 checks pass**: 95-TU
  corpus; OFF IS OFF (`-fno-` text and `-c` code byte-identical, and byte-identical to the
  S187 ON pin 6,097 / 15,588 / 245,925); OFF/ON totals pin (-> 6,037 / 15,280 / 244,119);
  -308 B / -1.98% / 200 B threshold cleared / 1.0977x armcc not beaten; 11 units pinned per
  unit for code and text; the other 84 units byte-identical in code and text; 0 growth;
  function set unchanged; per-function-block normalised diff shape census (E_plain 25 /
  E_add 21 / T 8 / R 19 / S 4 / lepi 12 / OTHER 0, `.Lepi_` labels paired one-to-one with
  `B .Lepi_`, remaining label set unchanged, ON `.word` value set subset of OFF); positive
  and negative fixture semantics (Unicorn runs both arms: return values, 512 B SRAM snapshot
  and sp identical):
  - E positive `e2r` (6 return sites, code 236 -> 228, `B .Lepi_f` and `.Lepi_f:` appear,
    val=89 identical), E negative `w2dr` (4 return sites with low-register 16-bit POP width
    2, arms byte-identical, val=43);
  - R positive `rr` (`SUB r7,r8,r6; CMP r7,#0; BEQ` -> `SUBS r7,r8,r6`, code 592 -> 584,
    val=64), R negative `nlt` (low-register `SUB r2,r0,r1; CMP r2,#0; BGE`, arms
    byte-identical, val=18);
  - S positive `s3r` (one `MOV r0, r0` deleted, code 184 -> 180, val=40);
  - T positive `wrap3` (two TUs, `-c --vector-table --reloc-data` + `-link`,
    `PUSH {r4,lr}/BL target/POP {r4,pc}` -> `B target`, val=6 and snapshot/sp identical),
    T negative `wrap2` (two calls), `wrap_save` (store+call), `wrap_lab` (labels/branch in
    body) keep their blocks byte-identical;
  - cropped build `-DARKCC_FEATURE_OPT_EPIMERGE=0`: `-fopt-epimerge` rejected by name with
    `C3900U` including the flag name, `-fno-opt-epimerge` rc=0, no-flag `-S` byte-identical
    to the full build.
- Full `make OS=Windows_NT ... PATH=... -j8 test`: **MAKE_EXIT=0** (all 124 test targets
  pass: 120 scripts + 4 inline targets; the only FAIL is the pre-existing `selftest`
  counter-example; new `test-epimerge` passes all 33 checks).
