# S223: Conditional-compilation guard fixes for cropped builds (7 gate subchecks)

English | [中文](S223CROPGUARD.md)

**Status**: This is a **cropped-build defect fix batch** (2026-12-30, HEAD
`01baa11` + the uncommitted worktree WIP build; HEAD alone does not compile
because `src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows the previous full `make test` run under the
same-source toolchain (145/145 PASS), where the cropped-build subchecks of 7
tests were skipped because the `-DARKCC_FEATURE_OPT_*=0` builds failed to
compile or link. The frozen criteria in §3 are written before any source
change and committed/pushed on their own first; §5 / §6 / §7 are filled in
after implementation and local verification. No full `make test` (needs
separate approval), no files are deleted, and no assertion logic is changed.

---

## 0. Measurement conventions (fixed before measuring)

1. **Target tests**: `test-addrkeep`, `test-copyprop`, `test-lastfold`,
   `test-o2preset`, `test-opreset`, `test-reload`, `test-trimfold`
   (scripts `tests/run_*_tests.py`).
2. **Cropped build command**: the scripts share `build_arkcc(where, defines,
   name)`: `$CC -Wall -O2 -std=c99 -Wno-unused-parameter
   -Wno-unused-but-set-variable -Wno-unused-variable -Wno-unused-function
   -I include <defines> <sources> -o <exe>`; `CC` comes from the environment.
   Local verification reuses the same-source native 32-bit mingw gcc
   (toolchain version 16.2.0) and the temporary wrapper from the previous
   round (only for non-ASCII output paths and cc1 lookup; not part of the
   repository).
3. **Eight crop macro combinations** (confirmed by read-only diagnostics
   before writing criteria):
   - `ADDRKEEP=0`
   - `COPYPROP=0`
   - `LASTFOLD=0`
   - `TRIMFOLD=0`
   - `BOOLBR=0 + TRIMFOLD=0`
   - `RELOAD=0`
   - `INLINE1=0 + DEADLOAD=0 + RELOAD=0`
   - `INLINE1=0` (control; already builds today)
4. **Default build baseline**: after S222, the 95 TU `-O2` ON arm is 4,873
   insns / 12,048 code bytes / 199,597 text bytes; OFF arm (`-fno-opt-tidy`)
   4,923 / 12,192 / 200,519; carried by the pins in
   `tests/run_tidy_tests.py`.
5. **Scope of conclusions**: all conclusions hold only for these 8 macro
   combinations, the current toolchain and the current codegen; changing the
   macro set or backend version requires re-measurement.

---

## 1. Goal (user instruction)

> "Fix the 7 subchecks skipped due to cropped-build defects; freeze the criteria document and push to gitee first, then implement"

**Hard goal**: all 8 crop configurations compile and link (0 errors, 0 new
warnings); the cropped-build subchecks of the 7 tests no longer skip and all
assertions pass; assertion logic and fixture expected values are unchanged;
the default (all features on) build output and behavior are unchanged.

---

## 2. Read-only survey (facts confirmed before writing criteria)

### 2.1 Current state and skip counts of the 7 tests

| Test | Crop macro combination | Current result | Skips before | Cropped-build subcheck |
| --- | --- | --- | ---: | --- |
| `test-addrkeep` | `ADDRKEEP=0` | PASS | 1 | `crop` |
| `test-copyprop` | `COPYPROP=0` | PASS | 1 | `a cropped build refuses -fopt-copyprop` |
| `test-lastfold` | `LASTFOLD=0` | PASS | 4 | `a build without the feature refuses the switch by name` |
| `test-o2preset` | `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | PASS | 1 | `a build without the three passes keeps -O2 at the 79-flag mask` |
| `test-opreset` | `BOOLBR=0 + TRIMFOLD=0` | PASS | 1 | `a build without boolbr/trimfold keeps the preset clamped` |
| `test-reload` | `RELOAD=0` | PASS | 3 | `a build without the feature refuses the switch by name` |
| `test-trimfold` | `TRIMFOLD=0` | PASS | 4 | `a build without the feature refuses the switch by name` |

Note: the other skips in `test-lastfold` / `test-reload` / `test-trimfold`
are pre-existing "structurally unreachable negative fixtures" (natural C
cannot produce those shapes in the current pipeline) and are unrelated to
cropped builds; they must stay as they are after the fix. The other crop
configuration of `test-o2preset`, `INLINE1=0` (crop1), already builds and
passes today and serves as a control that must not regress.

### 2.2 Failure shape of the 8 crop configurations (per-config diagnostics)

| Macro combination | Failure shape | Missing symbol / error |
| --- | --- | --- |
| `ADDRKEEP=0` | 1 compile error | `implicit declaration of function 'rme_ak_first'` |
| `COPYPROP=0` | 2 link errors | `undefined reference to 'cp_writes'` (two references) |
| `LASTFOLD=0` | 7 compile errors | implicit declarations of `rl_regnum`, `tf_line_ok`, `tf_fmt`, `rl_rw`, `rl_parse_mem`, `rl_mn_in`, `ark_brnext_sweep_text` |
| `TRIMFOLD=0` | 7 compile errors | same as above (`LASTFOLD` stays on, `TRIMFOLD=0` still makes `RELOAD` default to 0) |
| `BOOLBR=0 + TRIMFOLD=0` | 7 compile errors | same as above |
| `RELOAD=0` | 5 compile errors | implicit declarations of `rl_regnum`, `rl_rw`, `rl_parse_mem`, `rl_mn_in`, `ark_brnext_sweep_text` |
| `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | 5 compile errors | same as above |
| `INLINE1=0` | no errors | control, builds successfully |

### 2.3 Root-cause classification (three kinds of guard defects)

1. **GVN calls an ADDRKEEP-block helper**: `rme_ak_first` (decides whether
   definition a precedes definition b on every path) is defined inside the
   `#if ARKCC_FEATURE_OPT_ADDRKEEP` block, but the GVN block
   (`#if ARKCC_FEATURE_OPT_GVN`) calls it in two places (dominance checks for
   duplicate definition merging and duplicate load merging). With
   `ADDRKEEP=0` and `GVN=1` there is no declaration.
2. **NEED_LV shared read test calls COPYPROP's `cp_writes`**: `cp_writes` is
   defined inside the `#if ARKCC_FEATURE_OPT_COPYPROP` rules block, forward
   declared above; `cp_reads` (under `#if ARKCC_NEED_LV`) and the KEEP block
   (`NEED_LV` and `KEEP`) both reference it. With `COPYPROP=0` and
   `NEED_LV=1` the link fails.
3. **TIDY depends on TRIMFOLD / RELOAD block helpers**: `ark_tidy_text` under
   `#if ARKCC_FEATURE_OPT_TIDY` calls
   - `tf_line_ok`, `tf_fmt` from the TRIMFOLD block (line unedited and
     normalized-form match, format an assembly line);
   - `rl_regnum`, `rl_parse_mem`, `rl_mn_in`, `rl_rw`,
     `ark_brnext_sweep_text` from the RELOAD block; `rl_rw` additionally
     depends on `rl_is_unary` and `rl_is_alu` from the RELOAD block, and
     `rl_parse_mem` depends on `rl_regnum`.
   The default dependencies of `ARKCC_FEATURE_OPT_TIDY` include only
   `DEEPFOLD/SLIMARM/TAILFOLD/POOLSHARE`, not `TRIMFOLD/RELOAD`;
   `LASTFOLD=0` or `TRIMFOLD=0` makes `TRIMFOLD` and `RELOAD` default to 0,
   and `RELOAD=0` sets `RELOAD=0` directly, while `TIDY` stays 1, giving 5 or
   7 implicit declarations.

### 2.4 Constraint consequences (bounding the fix)

- **Cannot** remove the errors by making TIDY default-depend on
  TRIMFOLD/RELOAD: that would turn `TIDY` off when `TRIMFOLD=0` or
  `RELOAD=0`, changing the cropped `-O2` flag mask and conflicting with the
  frozen expectations of `test-opreset` (must keep 77 flags) and
  `test-o2preset` (must keep 79 flags).
- **Cannot** simply widen the whole TRIMFOLD / RELOAD block guards to
  `|| TIDY`: then cropping TRIMFOLD/RELOAD would still compile the whole pass
  into the product, weakening crop semantics and possibly producing
  unused-function warnings in builds without `-Wno-unused-function`.
- Use a **minimal shared-helper** approach: only helpers reused across
  features leave their exclusive block or get their guard widened to
  `A || B`; each pass body stays strictly under its original macro.

---

## 3. Frozen criteria (fixed before implementation, not changed after readings)

1. **Change scope**: only conditional-compilation guards and function
   placement in `src/backend/arm/backend_arm.c` (plus
   `docs/S223CROPGUARD*.md`); no changes to any file under `tests/`, no
   changes to defaults in `include/arkcc_config.h`, flag table, presets,
   `Makefile` or `main`. No function-body semantic change; no hardcoded
   function-name special cases or offsets; no fixing of pre-existing semantic
   defects.
2. **Fix shapes for the three defect kinds**:
   - `rme_ak_first`: its definition is visible whenever
     `ARKCC_FEATURE_OPT_ADDRKEEP || ARKCC_FEATURE_OPT_GVN`; function body
     kept verbatim; `rme_addrkeep` and other ADDRKEEP-only content stay
     strictly under `ARKCC_FEATURE_OPT_ADDRKEEP`.
   - `cp_writes`: definition moves out of
     `#if ARKCC_FEATURE_OPT_COPYPROP` while staying inside
     `#if ARKCC_NEED_LV`; body verbatim; `cp_is_boundary`, `cp_op_ok`,
     `cp_pass` and other COPYPROP-only rules stay strictly under
     `ARKCC_FEATURE_OPT_COPYPROP`.
   - TIDY shared helpers: `tf_line_ok`, `tf_fmt` visible under
     `ARKCC_FEATURE_OPT_TRIMFOLD || ARKCC_FEATURE_OPT_TIDY`; `rl_regnum`,
     `rl_parse_mem`, `rl_mn_in`, `rl_is_unary`, `rl_is_alu`, `rl_rw`,
     `ark_brnext_sweep_text` visible under
     `ARKCC_FEATURE_OPT_RELOAD || ARKCC_FEATURE_OPT_TIDY`; bodies verbatim.
     All other TRIMFOLD/RELOAD-only code (including `ark_trimfold_text`,
     `ark_reload_text`, `rl_is_pure_nf` and the reload dataflow
     implementation) stays strictly under its original macro.
   - Guard boundaries may be adjusted slightly as long as "its own pass body
     is not brought into a cropped product, and no shared helper is missing";
     feature defaults and dependency relations in `arkcc_config.h` must
     **not** change.
3. **Build criterion**: all 8 macro combinations in §2.2 compile and link
   (exit 0, 0 errors) with the §0.2 command; a diagnostic build with `-Wall`
   (without relaxing unused-function warnings) adds no warnings relative to
   HEAD; the default all-on host build adds no warnings.
4. **Test criterion**: re-running the 7 scripts in the §0.2 same-source
   environment passes all checks, with:
   - previously skipped cropped-build subchecks actually run and pass; skip
     counts become: `test-addrkeep` 0, `test-copyprop` 0, `test-lastfold` 3,
     `test-o2preset` 0, `test-opreset` 0, `test-reload` 2,
     `test-trimfold` 3 (the remaining ones are the structurally unreachable
     negative fixtures from §2.1).
   - all original assertions stay: cropped builds refuse `-fopt-*` by name
     (`C3900U`), accept `-fno-opt-*`, and with the flag off produce `.s`/`.o`
     byte-identical to the full build with off; `test-opreset` cropped `-O2`
     mask keeps the 77 flags other than `boolbr`/`trimfold`; `test-o2preset`
     crop3 keeps the 79-flag mask and 95 TU totals equal to `OFF_PIN`, and
     crop1 keeps the 81 flags and `NOINLINE1_PIN`.
   - `tests/` has no changes relative to the start of this batch.
5. **No default-behavior regression**: `tests/run_tidy_tests.py` passes
   unchanged with ON/OFF pins unchanged (4,873/12,048/199,597 and
   4,923/12,192/200,519); existing pins in the 8 target tests are unchanged
   under the default all-on configuration.
6. **Local verification boundary**: this batch runs only the 7 scripts above
   plus `tests/run_tidy_tests.py`; full `make test` / `ci_gate` needs separate
   approval. Three consecutive failures on the same target stop and ask.
7. **Worktree and delivery**: pre-existing uncommitted WIP stays untouched
   (not committed, not reverted, not deleted); no files deleted; no new
   branch; file-by-file `git add`, never `git add -A`; push only to
   `origin master`; docs use LF, expose no local paths, use no ASCII
   diagrams, and stay bilingual; state methods with preconditions and
   failure conditions, no absolute claims.

---

## 4. Implementation plan

1. Adjust guard boundaries and the `cp_writes` placement in
   `src/backend/arm/backend_arm.c` per §3.2.
2. Run read-only diagnostic builds for the 8 macro combinations (first
   `-fsyntax-only`, then full link), confirm 0 errors; check with `-Wall` that
   there are 0 new warnings.
3. Run the 7 scripts one by one in the same-source toolchain environment and
   record skip counts and results before/after, plus the key subcheck output.
4. Run `tests/run_tidy_tests.py` to confirm the default ON/OFF pins are
   unchanged.
5. Fill in §5/§6/§7, commit file by file and push to `origin master`; report
   the changes, verification readings and remaining risks.

---

## 5. Implementation record and measured readings

### 5.1 Change list

Only `src/backend/arm/backend_arm.c` was modified (+41 / -19 lines against
`01baa11`), plus the backfill of this document and its Chinese counterpart. No
change to `tests/`, `include/arkcc_config.h`, flag tables, presets, `Makefile`
or `main`; no file was deleted; no function body semantics changed.

| Helper | Guard / placement change | Function body |
| --- | --- | --- |
| `rme_ak_first` | Moved out of the `#if ARKCC_FEATURE_OPT_ADDRKEEP` block and wrapped in `#if ARKCC_FEATURE_OPT_ADDRKEEP \|\| ARKCC_FEATURE_OPT_GVN`; `rme_ak_wide` and `rme_addrkeep` stay in the ADDRKEEP block | Byte-for-byte unchanged |
| `cp_writes` | Definition moved from the `#if ARKCC_FEATURE_OPT_COPYPROP` rule block to the `#if ARKCC_NEED_LV` section before `cp_dest_only` / `cp_reads`, and the old forward declaration was removed; COPYPROP rule functions stay in the COPYPROP block | Byte-for-byte unchanged |
| `tf_line_ok`, `tf_fmt` | Guard changed to `#if ARKCC_FEATURE_OPT_TRIMFOLD \|\| ARKCC_FEATURE_OPT_TIDY`; `tf_is_target`, `tf_item_regs` etc. stay in the TRIMFOLD block | Byte-for-byte unchanged |
| `rl_regnum`, `rl_parse_mem`, `rl_mn_in`, `rl_is_unary`, `rl_is_alu` | Shared block guarded by `#if ARKCC_FEATURE_OPT_RELOAD \|\| ARKCC_FEATURE_OPT_TIDY`; `rl_is_pure_nf` stays under `ARKCC_FEATURE_OPT_RELOAD` only | Byte-for-byte unchanged |
| `rl_rw`, `ark_brnext_sweep_text` | Each shared block guarded by `#if ARKCC_FEATURE_OPT_RELOAD \|\| ARKCC_FEATURE_OPT_TIDY`; reload data-flow code, `ark_reload_text` and `ark_trimfold_text` stay under their original exclusive macros | Byte-for-byte unchanged |

All `#if` / `#endif` pairs are balanced; the feature defaults and dependencies in
`arkcc_config.h` are unchanged.

### 5.2 Diagnostic builds

Same-source 32-bit mingw gcc 16.2.0, compiling and linking the source set of
§0.2 in full. The diagnostics deliberately **omitted** `-Wno-unused-function`
(stricter than the §0.2 script command) to confirm that the shared helpers do
not produce unused-function warnings in cropped configurations.

| Macro combination | Exit | Errors | Total warnings | Shared-helper unused / implicit warnings |
| --- | ---: | ---: | ---: | ---: |
| `ADDRKEEP=0` | 0 | 0 | 118 | 0 |
| `COPYPROP=0` | 0 | 0 | 118 | 0 |
| `LASTFOLD=0` | 0 | 0 | 119 | 0 |
| `TRIMFOLD=0` | 0 | 0 | 119 | 0 |
| `BOOLBR=0 + TRIMFOLD=0` | 0 | 0 | 119 | 0 |
| `RELOAD=0` | 0 | 0 | 119 | 0 |
| `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | 0 | 0 | 119 | 0 |
| `INLINE1=0` (control) | 0 | 0 | 119 | 0 |
| Default (all on) | 0 | 0 | 119 | 0 |

The 118 / 119 warnings are pre-existing. Rebuilding the default all-on
`arkcc.exe` gives 103 warnings, matching the S222 §5.2 baseline (0 new).

### 5.3 Test results and skip counts

The scripts `tests/run_*_tests.py ./arkcc.exe` were run one by one in the same
§0.2 toolchain environment.

| Test | Crop macros | Skip before | Skip after | Result | Formerly skipped subcheck readings |
| --- | --- | ---: | ---: | --- | --- |
| `test-addrkeep` | `ADDRKEEP=0` | 1 | 0 | PASS | Cropped build refuses `-fopt-addrkeep` by name; off text matches the full build (1506/1506 bytes) |
| `test-copyprop` | `COPYPROP=0` | 1 | 0 | PASS | Cropped build refuses `-fopt-copyprop` by name (rc=1); compiles without the flag (rc=0) |
| `test-lastfold` | `LASTFOLD=0` | 4 | 3 | PASS | Cropped build refuses `-fopt-lastfold` by name, accepts `-fno-opt-lastfold`, off `.s` / `.o` match the full build |
| `test-o2preset` | `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | 1 | 0 | PASS | crop3 `-O2` keeps the 79-flag mask and 95 TU equal the OFF pin (4,980 / 12,276 / 205,139); crop1 keeps 81 flags and equals the noinline1 pin (4,916 / 12,132 / 203,348) |
| `test-opreset` | `BOOLBR=0 + TRIMFOLD=0` | 1 | 0 | PASS | Cropped `-O2` keeps the 77 flags other than `boolbr` / `trimfold`; `-O2 -fopt-all` keeps the same mask |
| `test-reload` | `RELOAD=0` | 3 | 2 | PASS | Cropped build refuses `-fopt-reload` by name, accepts `-fno-opt-reload`, off text and object match |
| `test-trimfold` | `TRIMFOLD=0` | 4 | 3 | PASS | Cropped build refuses `-fopt-trimfold` by name, accepts `-fno-opt-trimfold`, off text and object match |
| `test-tidy` (regression) | default | 0 | 0 | PASS | ON pin 4,873 / 12,048 / 199,597, OFF pin 4,923 / 12,192 / 200,519; cropped 95 TU equal the OFF pin |

The remaining skips (`test-lastfold` 3, `test-reload` 2, `test-trimfold` 3)
match the §2.1 prediction; they are the existing structurally unreachable negative
fixtures and out of scope for this batch.

---

## 6. Criteria revisions and deviations

1. **No criteria revision**: the frozen criteria in §3 were not changed after
   implementation; every reading in §5 satisfies them.
2. **Stricter diagnostics than §0.2**: the diagnostics omitted
   `-Wno-unused-function` so that unused-function warnings from the shared
   helpers would be visible; the cropped builds inside the 7 test scripts still
   use each script's own `build_arkcc` command.
3. **`tools/gate_resume.py` was not used**: in this environment (Git Bash) make
   does not receive `OS=Windows_NT`, so `ifeq ($(OS),Windows_NT)` fails and the
   make invoked inside `gate_resume` takes the non-Windows branch. Neither
   `Makefile`, `gate_resume.py` nor any test script was changed; instead the
   python test entry points were run one by one in the same toolchain wrapper
   environment as the previous round.
4. **Longer `test-o2preset` run**: after the fix it also runs the previously
   skipped crop3 measurement (95 TU totals), so it takes longer than before;
   this is expected.
5. **`[inject]` messages in the test logs**: the
   `[inject] ... continuing without delete protection` lines come from the
   same-source toolchain test wrapper and are unrelated to this batch; they do
   not affect the exit code or assertion results.

---

## 7. Not done and limitations

- **Full `make test` / `ci_gate` not run**: per §3.6 this needs separate
  approval. Only the 7 target scripts and `tests/run_tidy_tests.py` were run,
  all PASS. Whether the full 145 checks remain green is still to be verified.
- **No `tests/` change**: no file under `tests/` was edited in this batch; the
  existing uncommitted modifications under `tests/` are pre-existing WIP, left
  untouched and not included in the commit.
- **Feature dependencies unchanged**: `ARKCC_FEATURE_OPT_TIDY` still does not
  depend on `TRIMFOLD` / `RELOAD` by default; the shared helpers are compiled
  into the configurations that need them via `A || B` guards, and each
exclusive pass body stays under its original macro.
- **Scope of conclusions**: the results hold only for the 8 crop macro
  combinations in §0.3, the current same-source toolchain and the current
  codegen; new or changed macro combinations, or backend changes, require a
  re-measurement.
- **Remaining structural skips untouched**: the 3 `test-lastfold`, 2
  `test-reload` and 3 `test-trimfold` skips are pre-existing negative fixtures
  and were not changed by this batch.
- **Build artifact not committed**: the root `arkcc.exe` is a local build
  artifact and is not part of this commit (`01baa11` did not include it either).
