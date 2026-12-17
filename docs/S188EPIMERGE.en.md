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

(to be filled in after implementation; pre-registered criteria unchanged)

## 6. Gates and regression

(to be filled in after implementation)
