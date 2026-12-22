# S206: Fold all recommended-chain `-fopt-*` flags into per-`-O` presets

**Status**: pre-registered (criteria frozen before implementation) — this
document is committed alone first; implementation, measurements and the image
re-run are backfilled in §5 by a later commit. S206 continues the S203
configuration close-out: S203 folded only the 11 fold passes into `-O`
presets and the remaining 66 flags of the recommended chain still had to be
spelled out one by one. This batch folds **all 77** recommended-chain
`-fopt-*` flags into the `-O` presets, checks the 95-TU size under the
default `-O2` pipeline, rebuilds the S205 Ark RTOS MPS2-AN386 image with the
default `-O2`, and re-runs the QEMU gate. No pass rule is modified.

## 1. Goal and scope

User direction: "the QEMU tier passes now; next trim the flags: merge those
`-fopt-*` into per-`-O` presets, then check the size under the default
pipeline and whether this image still matches."

Scope:
1. Extend the `-O` preset to all 77 recommended-chain `-fopt-*` flags
   (§1.1, §1.2);
2. Add a whole-preset master switch `-fopt-all` / `-fno-opt-all` (§1.3);
3. Keep the feature-macro ANDing and the manual-mode semantics (§1.3);
4. Restore the whole-preset isolation of existing `-O` tests (§1.4);
5. Rewrite `tests/run_opreset_tests.py` as the new preset gate (§1.5);
6. Rebuild the Ark RTOS MPS2-AN386 image under default `-O2` and re-run the
   QEMU gate (§2.7).

### 1.1 The 77 flags in the preset

**Group A: S16 base chain (33)**

coalesce, addr, branch, cbranch, cbz, constcache, copyprop, deadpush, imm,
live, peep, prop, slotreg, strength, vstack, vreg, cmat, pair, litpool,
frame, voldmb, constcond, boolmat, exit, bitmask, spill, ldhoist,
stackframe, deadins, ladderload, ladderstage, birthdest, basefold.

**Group B: S202 recommended chain (44, 2 of them overlap group A)**

- B1 density chain (13 new): bot2, chainfold, pushpop, addrfold, remat,
  deadblk, brclean, logbranch, isel2, boolfold, split, arghint, widepool;
  (ldhoist and spill of BEST are already in group A)
- B2 value-shape chain (9): vregir, 3addr, keep, coal2, immreuse, fullir,
  mem2reg, poolreload, cmpbase;
- B3 mid-fold chain (11): poolshare, litnarrow, lowtmp, boolbr, reg16,
  reg16b, cmphoist, epimerge, latefold, widthfold, bytefold;
- B4 fold chain (11): slimfold, deepfold, dupfold, thinfold, microfold,
  guardfold, guardarm, slimarm, tailfold, lastfold, trimfold.

Total: A 33 + B 44 = **77** (identical item by item to the S202 close-out
"S16 base chain 33 + recommended chain 44").

**The 19 `-fopt-*` flags not in the preset** (stay explicit opt-in, semantics
unchanged):

| Class | Flags | Reason |
|---|---|---|
| On by default | constfold, dce | `config_init` already defaults them to 1 per feature macro |
| Managed separately by `-O` | inline, vectorize | Keep the existing `-O2` branch semantics |
| Experimental / alternate backend switches | regalloc, regalloc-near, volbar, basekeep, bittest, addrkeep, gvn, gbase, ubfx, vregemit, alloc, rstack, vemit, rmemit, ssaemit | Default off, not part of the recommended chain |

### 1.2 `-O` level table

| level | group A 33 | B1–B3 33 | fold 11 | total 77 |
|---|:-:|:-:|:-:|:-:|
| `-O0` | 0 | 0 | 0 | 0 |
| `-O1` | 1 | 0 | only slimfold, deepfold, dupfold, thinfold, microfold (5) | 38 |
| `-O2` | 1 | 1 | 1 | 77 |
| `-O3` | 1 | 1 | 1 | 77 |

- `-O3` equals `-O2` (following the existing clamp of `opt_level > 2` to 2).
- `-O1` keeps the S203 "first 5 folds" and adds the 33 group-A base flags.
- Every preset bit is still ANDed with the compile-time feature macro
  `ARKCC_FEATURE_OPT_<MACRO>`; a cropped-out pass stays 0 in the preset and
  **must not** make `-O1/-O2` an error. Mapping: birthdest and basefold share
  `REGBIRTH`, ladderload and ladderstage share `LADDER`, the rest map to the
  upper-case flag name.
- The existing `-O` semantics for inline/vectorize/constfold/dce are
  unchanged.

### 1.3 Manual mode and the two master switches

- **Manual mode** (as in S203): any explicit `-fopt-*` / `-fno-opt-*` on the
  command line (except the two master switches) enters manual mode and `-O`
  expands no preset.
- **Fold master switch** (as in S203): `-fopt-fold` / `-fno-opt-fold`
  control only the 11 fold passes, apply in command-line position, and do not
  count as manual mode.
- **Whole-preset master switch** (new): `-fopt-all` / `-fno-opt-all` control
  all 77 preset flags (also filtered by the feature macros), apply in
  command-line position, and do not count as manual mode.
  - `-O2 -fno-opt-all` = the old `-O2` baseline with no preset flags;
  - `-O1 -fopt-all` = all 77 flags on under `-O1`;
  - `-O2 -fno-opt-all -fopt-boolbr` = only `boolbr=1`, the other 76 are 0.

### 1.4 Whole-preset isolation for existing `-O` tests

S203 added `-fno-opt-fold` to the `-O1/-O2` calls of 20 test files to restore
the "fold-free baseline". This batch makes `-O2` also carry the 66 group-A
and B1–B3 flags, so those 20 files (`run_addr_tests.py`,
`run_addrkeep_tests.py`, `run_arghint_tests.py`, `run_boolmat_tests.py`,
`run_branch_tests.py`, `run_cbz_tests.py`, `run_framelea_tests.py`,
`run_gbase_tests.py`, `run_gvn_tests.py`, `run_movimm_tests.py`,
`run_objir_tests.py`, `run_pipeline_tests.py`, `run_sizeweight_tests.py`,
`run_strength_tests.py`, `run_tailcall_tests.py`, `run_tailmerge_tests.py`,
`run_ubfx_tests.py`, `run_userasm_tests.py`, `run_vstack_tests.py`,
`run_widepool_tests.py`) get `-fno-opt-fold` replaced by `-fno-opt-all`
(equivalent to the original "no-preset baseline" input), with **no assertion
or pin changed**; `run_opreset_tests.py` is rewritten per §1.5.

### 1.5 New gate `tests/run_opreset_tests.py`

Rewritten as the S206 gate: 77-bit preset matrix, cropped build, frozen
95-TU pins, per-unit sha256 equivalence of `-O2`/`-O1` with explicit flag
sets, key units, runtime semantics. The existing `test-opreset` target in the
`Makefile` is unchanged.

## 2. Frozen criteria (before implementation; not changed after reading)

1. **Preset matrix (`-v`, check each of the 77 `opt_*` fields)**:
   - `-O0`: all 77 are 0;
   - `-O1`: group A 33 + the first 5 folds are 1, the other 39 are 0;
   - `-O2`, `-O3`, `-O2 -fopt-fold`: all 77 are 1;
   - `-O1 -fopt-fold`: group A 33 + all 11 folds are 1, B1–B3 33 are 0;
   - `-O1 -fopt-all`: all 77 are 1;
   - `-O2 -fno-opt-all`: all 77 are 0;
   - `-O2 -fno-opt-fold`: the 11 folds are 0, the other 66 are 1;
   - manual-mode probes: `-O2 -fopt-boolbr` and `-O2 -fopt-thinfold` have
     only that bit 1 and the other 76 are 0; `-O2 -fno-opt-all -fopt-boolbr`
     has only `boolbr=1`.
2. **Cropped build**: build a cropped arkcc with
   `-DARKCC_FEATURE_OPT_BOOLBR=0 -DARKCC_FEATURE_OPT_TRIMFOLD=0`:
   - `-O2` succeeds; in `-v` `boolbr=0`, `trimfold=0`, the other 75 are 1;
   - explicit `-fopt-boolbr`, `-fopt-trimfold` are still refused by name
     (`C3900U`);
   - `-O2 -fopt-all` succeeds with the same mask;
   - with no flag, the `-S` and `-c` outputs are byte-identical to the full
     build.
3. **95-TU frozen pins** (corpus with `-target arm -mcpu Cortex-M4` and no
   other flag; instruction count from `-S`; code bytes = sum of `code_len` at
   `ARKOBJ2` offset 8..12; text chars = total `-S` characters):

   | arm | insns | code bytes | text chars |
   |---|---:|---:|---:|
   | `-O0` | 67,368 | 148,076 | 1,204,625 |
   | `-O1` | 8,656 | 22,694 | 350,261 |
   | `-O2` | 5,169 | 12,688 | 227,922 |
   | `-O3` | 5,169 | 12,688 | 227,922 |
   | `-O2 -fno-opt-all` | 47,386 | 106,620 | 902,025 |
   | `-O2 -fno-opt-fold` | 5,878 | 14,900 | 241,135 |
   | `-O1 -fopt-all` | 5,244 | 12,916 | 231,248 |

   All 95 units must build (`-S` and `-c` rc=0) in every arm.
4. **Equivalence**: on all 95 TUs, `-O2` and `-O2` plus the 77 explicit
   `-fopt-*` flags produce sha256-identical `-S` output per unit; `-O1` and
   `-O1` plus the 38 explicit flags (A 33 + first 5 folds) are likewise
   identical per unit.
5. **Key TUs**: `stm32f4xx_hal_dma.c`, `stm32f4xx_hal_dma_ex.c`,
   `stm32f4xx_hal_rcc.c`, `stm32f4xx_hal_rcc_ex.c`, `stm32f4xx_ll_utils.c`
   build with `-c` rc=0 under `-O1` and `-O2`.
6. **Runtime semantics**: Unicorn/`run_image` runs `FRAMED`
   (`ex_framed(2,3)`) returning 16 and `BIG_STRUCT` (`big(t).q[2]`)
   returning 5 (`-O2 --vector-table`).
7. **Ark RTOS MPS2-AN386 image re-run**: rebuild the 78 C sources,
   `aeabi`/`aeabi_float`, `mdk_trace_stub`, `context_pp.s`, `aeabi_divmod.s`
   with the new default `-O2` and link 84 objects; run under QEMU
   `mps2-an386` (`-cpu cortex-m4`), feed the serial log to Ark RTOS
   `tools/qemu_m4_gate.py::judge()`, and all 6 criteria (boot-banner,
   boot-params, svc, rounds, tick-delta, sem-wake) pass; SysTick `LOAD` is
   still `0x30d3` and `CFSR/HFSR` are 0; record the new image size and
   sha256.
8. **Existing-test isolation regression**: the 20 isolated tests of §1.4 and
   the rewritten `run_opreset_tests.py` pass (no full `make test`, per the
   unified-gate rule).
9. **Build**: host `gcc -Wall -O2` build of arkcc adds 0 new warnings; total
   warnings stay at the 103 baseline.
10. **No relaxation**: no pass rule/judgement is modified, no test assertion
    is deleted, no code-byte pin outside §2.3 is updated; any shortfall is
    reported honestly.

## 3. Implementation plan

- `src/config.c`: add the 77-bit preset expansion function (`-O` levels,
  38/77) and `config_apply_opt_all(enable)`; `config_has_explicit_opt_flag`
  skips the two master switches `opt-all` and `opt-fold`; the `-f` branch
  handles `opt-all` first; `-v` keeps printing the 77 `opt_*` fields.
- `tests/run_opreset_tests.py`: rewritten per §1.5; the 20 files of §1.4 get
  whole-preset isolation.
- Docs: `docs/S206OPALL.md` / `docs/S206OPALL.en.md`.

## 4. Boundaries

- Do not fold the 19 excluded flags of §1.1 into the preset; do not change
  their existing switch semantics.
- Do not add or modify any optimisation pass; `-O2` output changes only
  through the enlarged preset set.
- Do not modify any file in the Ark RTOS workspace; the QEMU re-run only
  reads its `judge()`.

## 5. Measurements (backfilled after implementation, criteria unchanged)
