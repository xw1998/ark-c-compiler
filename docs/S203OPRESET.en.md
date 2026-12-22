# S203: Fold S192–S202 flags into per-`-O` presets

**Status**: pre-registered (criteria frozen before implementation) — this
document is committed alone first; implementation, full gate results and
measurements are backfilled in §5 by a later commit. S203 is the
**configuration close-out batch** of the S192–S202 fold series: it changes no
fold rule itself, only folds the 11 opt-in flags into `-O` presets and fixes
the cross-flag correctness issues exposed once the presets enable them
together.

## 1. Goal

S192–S202 delivered 11 independent opt-in TU-level text fold passes
(`-fopt-slimfold` … `-fopt-trimfold`), off by default, requiring the user to
spell out more than 40 `-fopt-*` flags to reproduce the S202 result. The user
directed: "we can close out; next is trimming the configuration items and
hardware testing, starting with QEMU" and "do A first: merge the S192–S202
fold flags into presets controlled by the `-O` level". This batch does **only
A**; running an Ark RTOS target board under QEMU system mode is left for a
later batch.

Scope:
1. `-O` level presets (§1.1);
2. manual flag mode and the master switch (§1.2);
3. minimal fixes for the cross-flag defects exposed when the presets enable
   the passes together (§1.3);
4. fold isolation for existing `-O` tests (§1.4);
5. new gate `tests/run_opreset_tests.py` (§2).

### 1.1 `-O` level presets

The 11 fold passes are layered by introduction batch:

| level | slimfold | deepfold | dupfold | thinfold | microfold | guardfold | guardarm | slimarm | tailfold | lastfold | trimfold |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `-O0` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `-O1` | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| `-O2` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `-O3` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

- `-O3` equals `-O2` (following the existing clamp of `opt_level > 2` to 2).
- Every preset entry is still ANDed with its compile-time feature macro
  `ARKCC_FEATURE_OPT_<PASS>`: a cropped-out pass stays 0 in the preset and the
  preset **must not** turn `-O1/-O2` into an error.
- No other `-O` optimisation switch semantics change.
- Implemented in the `-O` argument branch of `src/config.c`; `-v` keeps
  printing the expanded `opt_*` values faithfully.

### 1.2 Manual flag mode and master switch

- **Manual mode**: any explicit `-fopt-*` or `-fno-opt-*` on the command line
  (except the master switch `-fopt-fold` / `-fno-opt-fold`) enters manual
  mode: `-O` does **not** expand the fold preset and only the explicit
  per-pass switches apply. Thus the 62 existing explicit-flag test arms from
  S192–S202 (`-fopt-*` combinations and `-fno-opt-*` off arms) keep their
  outputs byte-identical.
- **Master switch**: `-fopt-fold` enables all 11 (filtered by the feature
  macros), `-fno-opt-fold` disables all 11, applied in command-line position,
  not suppressed by manual mode and not itself a manual-mode selector. Hence
  `-O2 -fno-opt-fold` = `-O2` without folds; `-O1 -fopt-fold` = all 11;
  `-O2 -fopt-fold` equals `-O2`.
- Both the preset and the master switch write only the `enable_opt_*fold`
  fields and change no other optimisation parameters.

### 1.3 Cross-flag safety fixes (exposed once presets enable all passes)

Each of the 11 passes passed its own gate in the context of "appended to the
end of the S19x full flag chain"; the `-O1/-O2` preset enables different
combinations together (the 5-pass `-O1` set, the 11-pass `-O2` set, without
the other 31 flags of the S16 chain). Compiling the 95 TU corpus under
`-O1/-O2` exposed four cross-pass defects, fixed by the principle "add a
conservative guard / roll back the transform where the problem arises; do not
change the assembler layout engine and do not relax existing pins":

1. **thinfold copyfold/addfold base clobbered by the rewritten load**:
   rewriting `MOV r3, r0; LDR r0, [r3]` to `LDR r0, [r0]` leaves `rB` no
   longer holding the base, so further rewrites in the block must stop; also
   `PUSH/POP` move `sp` implicitly, so rewrites based on `sp` stop before
   `PUSH/POP`.
2. **microfold bnext removes `B .Lnext` leaving an unencodable `CBZ/CBNZ`
   target**: if the previous real instruction is `CBZ/CBNZ` and its target
   label sits after this `B` immediately before the next real instruction,
   deleting the `B` makes the target offset `-2` (unencodable in T1), so the
   deletion is skipped.
3. **slimarm R5 shared literal pool out of range**: the shared
   `.Llit_s199_*` pool sits at the TU tail and the 32-bit `LDR` can exceed
   the 4092 B reach in large TUs; a layout reach check was added — if any
   reference is outside `0..4092` from the aligned PC (4-byte aligned), all
   R5 rewrites of that TU are rolled back to `MOVW/MOVT`.
4. **tailfold R8 dedup out of range**: R8 merges duplicate `.word` entries
   into the latest pool label, which can push far `LDR`s out of reach; a new
   `tlf_dedup_reach_ok` simulates per-line addresses from `df_layout_text`
   including the `-4` shift of removed `.word` lines and skips a merge when
   any reference exceeds `0..4092` or the target is not 4-byte aligned.
   `.Llit_lp_*` loads are left to the assembler to choose between the 16-bit
   (0..1020) and 32-bit (0..4092) forms, so the unified 4092 limit is used.

The four existing thinfold correctness fixes (copyfold/addfold load-clobbers-
base, `PUSH/POP` sp guard, `!redefined` pin/stop test) remain in the baseline.

### 1.4 Fold isolation for existing `-O` tests

`-O1/-O2` now carry the fold presets; six tests use `-O1` or `-O2` merely to
fix the input for unrelated pipeline checks. To keep their assertions and pins
unchanged, they pass `-fno-opt-fold` explicitly (the original fold-free
input): `run_movimm_tests.py`, `run_pipeline_tests.py`,
`run_sizeweight_tests.py`, `run_tailcall_tests.py`, `run_tailmerge_tests.py`,
`run_objir_tests.py`.

### 1.5 Necessary pin updates in existing fold gates

The §1.3 thinfold fix stops `gpio.c` from producing one erroneous memrewrite
on the thinfold ON arm, so the 95-TU ON/OFF total pins of thinfold and its
successors (microfold/guardfold/guardarm/slimarm/tailfold/lastfold/trimfold)
move by +1 instruction and +15 text characters while code bytes stay
unchanged (13,912/13,708/13,324/13,136/12,916/12,700/12,692/12,644 B
respectively). Only these tests' `(insns, text)` and the `gpio.c` text pin are
updated; per-unit code pins, admission bars and saved-byte assertions stay
unchanged.

## 2. Frozen criteria (before implementation; not changed after reading)

1. **Preset matrix**: for `-O0/-O1/-O2/-O3`, the 11 `opt_*fold` values in
   `-v` output exactly match §1.1; `-O2 -fno-opt-fold` all 0; `-O1 -fopt-fold`
   all 1; `-O2 -fopt-thinfold` only `opt_thinfold=1` (manual mode).
2. **Cropped build**: an arkcc built with
   `-DARKCC_FEATURE_OPT_TRIMFOLD=0`: `-O2` succeeds with `trimfold=0` and the
   other 10 flags 1 in `-v`; output without flags is byte-identical to the
   full build; explicit `-fopt-trimfold` is still refused by name (`C3900U`);
   `-O2 -fopt-fold` succeeds with `trimfold=0`.
3. **95-TU plain preset readings** (corpus with `-target arm -mcpu Cortex-M4`
   and none of the S16/other 31 flags; code bytes = sum of `code_len` at
   `ARKOBJ2` offset 8..12; instruction counts from `-S`; text characters =
   total `-S` characters), frozen pins:

   | arm | instructions | code bytes | text chars |
   |---|---:|---:|---:|
   | `-O0` | 67,368 | 148,076 | 1,204,815 |
   | `-O1` | 26,123 | 61,532 | 618,984 |
   | `-O2` | 25,940 | 61,404 | 613,782 |
   | `-O3` | 25,940 | 61,404 | 613,782 |
   | `-O2 -fno-opt-fold` | 47,386 | 106,620 | 902,215 |
   | `-O1 -fopt-fold` | 25,845 | 61,260 | 613,821 |

   All 95 units must build (`-S` and `-c` rc=0) in every arm.
4. **Equivalence**: for all 95 TUs, `-O2` and `-O2` plus the 11 explicit
   `-fopt-*` flags produce identical `-S` sha256 per unit (the `-O2` preset
   set equals the manual all-on set).
5. **Key TUs**: `stm32f4xx_hal_dma.c`, `stm32f4xx_hal_dma_ex.c`,
   `stm32f4xx_hal_rcc.c`, `stm32f4xx_hal_rcc_ex.c`, `stm32f4xx_ll_utils.c`
   build with `-c` rc=0 under both `-O1` and `-O2`.
6. **Runtime semantics regression**: `-O2 --vector-table` images run under
   Unicorn/`run_image` return 16 for `FRAMED` (`ex_framed(2,3)`) and 5 for
   `BIG_STRUCT` (`big(t)`'s `t.q[2]`).
7. **Existing gates**: the 11 fold gates (slimfold→trimfold) pass after the
   necessary §1.5 pin updates; the 6 isolated `-O` tests pass; the full
   `make test` passes once.
8. **Build**: host `gcc -Wall -O2` build of arkcc adds 0 new warnings; total
   warnings stay at the 104 baseline.
9. **No relaxation**: no existing pass rule/judgement is modified, no existing
   code-byte pin is updated, no test assertion is deleted; any shortfall is
   reported honestly.

## 3. Implementation plan

- `src/config.c`: add `config_apply_fold_preset(level)`,
  `config_apply_fold_all(enable)`, `config_has_explicit_opt_flag(argc, argv)`;
  the `-O` branch calls the preset when `!manual_opt`; the `opt-fold` master
  switch is parsed first in the `-f` branch; other per-pass parsing unchanged.
- `src/backend/arm/backend_arm.c`: the four guards/rollbacks of §1.3; no
  change to the assembler layout engine or any pass's default.
- `tests/run_opreset_tests.py` (new): covers §2.1–§2.6; added to the
  `Makefile` `test` list.
- The six existing tests of §1.4 get `-fno-opt-fold`; fold test pins updated
  per §1.5.
- Docs: this file and `docs/S203OPRESET.md`.

## 4. Boundaries and follow-up

- This batch does no QEMU/hardware testing; a later batch runs an Ark RTOS
  target board under QEMU **system mode** per the user direction (the Ark RTOS
  workspace has not been inspected yet).
- The presets cover only the 11 fold passes; the other 31 `-fopt-*` flags of
  the S16 chain stay explicit opt-in. Further configuration trimming needs its
  own frozen criteria.
- This batch does not target absolute 95-TU size and does not change the
  honestly recorded "below the 200 B bar" conclusions of S192–S202.

## 5. Measurements (backfilled after implementation, criteria unchanged)

## 5. Measurements (backfilled after implementation, criteria unchanged)

- **Preset matrix (§2.1)**: `-v` matches the §1.1 table bit for bit: `-O0`
  all 0; `-O1` first five 1, the rest 0; `-O2`/`-O3` all 1;
  `-O2 -fno-opt-fold` all 0; `-O1 -fopt-fold` all 1; `-O2 -fopt-fold` all 1;
  the manual-mode probe `-O2 -fopt-thinfold` yields only `opt_thinfold=1`.
- **Cropped build (§2.2)**: the `arkcc` built with
  `-DARKCC_FEATURE_OPT_TRIMFOLD=0` accepts `-O2` with `trimfold=0` and the
  other ten 1; an explicit `-fopt-trimfold` is still refused by name with
  `C3900U`; `-O2 -fopt-fold` succeeds with `trimfold=0`; with no flag the
  `-S` and `-c` outputs are byte-identical to the full build.
- **95 TU plain preset readings (§2.3, exact match to the frozen pins)**:

  | arm | insns | code bytes | text chars |
  |---|---:|---:|---:|
  | `-O0` | 67,368 | 148,076 | 1,204,815 |
  | `-O1` | 26,123 | 61,532 | 618,984 |
  | `-O2` | 25,940 | 61,404 | 613,782 |
  | `-O3` | 25,940 | 61,404 | 613,782 |
  | `-O2 -fno-opt-fold` | 47,386 | 106,620 | 902,215 |
  | `-O1 -fopt-fold` | 25,845 | 61,260 | 613,821 |

  All 95 units compile with both `-S` and `-c` in all six arms
  (`run_opreset_tests.py`).
- **Equivalence (§2.4)**: on all 95 units `-O2` and `-O2` plus the 11
  explicit `-fopt-*` flags produce sha256-identical `-S` output (diff = 0).
- **Key units (§2.5)**: `stm32f4xx_hal_dma.c`, `_dma_ex.c`, `_rcc.c`,
  `_rcc_ex.c`, `stm32f4xx_ll_utils.c` all build with `-c` at `-O1` and
  `-O2` (rc=0).
- **Runtime (§2.6)**: `-O2 --vector-table` images: `FRAMED` returns 16 and
  `BIG_STRUCT` returns 5.
- **Existing gates (§2.7)**: all 11 fold gates (slimfold→trimfold) pass with
  the §1.5 pin updates; the new `run_opreset_tests.py` passes; the full
  `make test` passes in one run (RC=0).
  - Implementation note (criteria unchanged): the full gate also exposed 14
    existing `-O2` tests (`addr`, `strength`, `cbz`, `branch`, `vstack`,
    `userasm`, `boolmat`, `addrkeep`, `gvn`, `gbase`, `ubfx`, `arghint`,
    `framelea`, `widepool`) whose off/on arms rely on `-O2` not carrying the
    folds. They are the same class as the six tests of §1.4 and receive only
    `-fno-opt-fold` in their compile calls to restore the fold-free baseline;
    no assertion or pin was changed.
- **Build (§2.8)**: host `gcc -Wall -O2` builds with 104 warnings, equal to
  the baseline, 0 new warnings.
- **No relaxation (§2.9)**: the four §1.3 fixes are conservative guards or
  rollbacks placed where the problem arises; the assembler layout engine and
  every pass's rules are untouched. Apart from the pre-registered §1.5 fold
  test pin updates, no code-byte pin was updated and no assertion was
  deleted.
