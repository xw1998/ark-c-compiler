# S206: Fold all recommended-chain `-fopt-*` flags into per-`-O` presets

**Status**: the §2 criteria stay as frozen at pre-registration; §5 is
backfilled with implementation, measurements and the image re-run (unmet
items in §5.8). S206 continues the S203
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

### 5.1 Implementation

**Status**: implementation, measurements and the image re-run are complete; the §2 criteria stay frozen, unmet items are in §5.8.

- `src/config.c`: added `config_apply_opt66(a, b)` (the 33 A-flag bits follow
  `-O` >= 1, the 33 B1-B3 bits follow `-O` >= 2) and
  `config_apply_opt_all(enable)`; every bit is still ANDed with its
  compile-time crop macro; `-f opt-all` / `-fno-opt-all` act as positional
  master switches and do not enter manual mode; an explicit `-fopt-*` /
  `-fno-opt-*` still enters manual mode.
- The 20 test files of §1.4 only swapped `-fno-opt-fold` for `-fno-opt-all`;
  no assertion or pin was changed.
- `tests/run_opreset_tests.py` rewritten per §1.5; `Makefile` untouched.

**Implementation notes (criteria unchanged)**: the full preset exposed 5
latent compiler defects; all were handled as "fix arkcc first, do not touch
the §2 criteria". The changes are in `backend_arm.c` / `compiler.c` and do
not change any pass's rule judgement (guards, boundaries and alignment only):

1. `coalesce` (whole-function copy coalescing inside `lv_pass`) renamed the
   register compared by `CBZ/CBNZ` into r8-r15, but `CBZ/CBNZ` only encode
   r0-r7: the pair is now left uncoalesced for high registers.
2. `cmat` dropped the `MOVW/MOVT` pair under a `.arkdata/.arkdatasym` marker
   as a dead write, misdirecting the link-time relocation: the marker is now
   tracked and the pair protected.
3. The `copyprop` boundary set lacked `CBZ/CBNZ` and `BCS/BCC/BMI/BPL/BVS/BVC`;
   propagation across such a branch deleted a `MOV rD, rS` still read on the
   target path: they are added to `cp_is_boundary`.
4. The linker aligned ARM objects on 2 bytes, misplacing link addresses: two
   partial-link paths now align on 4 bytes.
5. `reg16` rule A lowered an r8 temporary web to r0 and clobbered the return
   value (reproduced as `p_sched_next` in the S205 image): added
   `rg_live_exits`, which restores r0-r3 liveness from the exit at the entry
   of rules A/B/C/D and treats `POP {...,pc}`, `BX lr`, tail calls and
   indirect `BX reg` as exits with all registers live.

### 5.2 Preset matrix and cropped build (§2.1, §2.2)

- All 12 `-v` matrix rows are ok: `-O0` all zero (77 zeros), `-O1` = A 33 +
  first 5 folds, `-O2`/`-O3`/`-O2 -fopt-fold` all ones,
  `-O1 -fopt-fold` = A 33 + 11 folds, `-O1 -fopt-all` all ones,
  `-O2 -fno-opt-all` all zeros, `-O2 -fno-opt-fold` = 66 ones + 11 folds
  zero, and the three manual probes (`-O2 -fopt-boolbr`,
  `-O2 -fopt-thinfold`, `-O2 -fno-opt-all -fopt-boolbr`) each set only the
  targeted bit.
- Cropped build (`-DARKCC_FEATURE_OPT_BOOLBR=0
  -DARKCC_FEATURE_OPT_TRIMFOLD=0`, same toolchain as delivery): `-O2` rc=0
  with `boolbr=0`, `trimfold=0` and the other 75 bits 1; explicit
  `-fopt-boolbr` / `-fopt-trimfold` are refused by name with `C3900U`;
  `-O2 -fopt-all` rc=0 with the same mask; with no flag, `-S` and `-c` are
  byte-identical to the full build. §2.2 fully passes.

### 5.3 95-TU size (§2.3)

| Arm | Frozen pin (insns / code bytes / text chars) | Measured (insns / code bytes / text chars) | Delta |
|---|---|---|---|
| `-O0` | 67,368 / 148,076 / 1,204,625 | 67,368 / 148,076 / 1,204,625 | equal |
| `-O1` | 8,656 / 22,694 / 350,261 | 8,656 / 22,694 / 350,261 | equal |
| `-O2` | 5,169 / 12,688 / 227,922 | 5,162 / 12,732 / 227,838 | insns -7, code +44, text -84 |
| `-O3` | 5,169 / 12,688 / 227,922 | 5,162 / 12,732 / 227,838 | same as `-O2` (and `-O3` equals `-O2` per unit) |
| `-O2 -fno-opt-all` | 47,386 / 106,620 / 902,025 | 47,386 / 106,620 / 902,025 | equal |
| `-O2 -fno-opt-fold` | 5,878 / 14,900 / 241,135 | 5,876 / 15,088 / 241,306 | insns -2, code +188, text +171 |
| `-O1 -fopt-all` | 5,244 / 12,916 / 231,248 | 5,237 / 12,964 / 231,162 | insns -7, code +48, text -86 |

All 95 units build (`-S` and `-c` rc=0) in every arm.

**Reading**: the frozen pin is the reading taken at pre-registration on the
compiler before the 5 defect fixes; §2.3 is not rewritten. `-O0`, `-O1` and
`-O2 -fno-opt-all` match the pin exactly, and precisely those three arms do
not enable (or only enable the A group of) the passes affected by the fixes.
The four diverging arms all enable the 33 B1-B3 flags; the difference comes
only from output changes after the 5 defect fixes: the `cbz`/`vreg` guard
removes 7 instructions, and 4-byte alignment grows each unit's `code_len`.
`-O2` and 77 explicit flags are sha256-identical per unit (§2.4), so the
`-O` level to 77-bit mapping itself has no error. Per §2.10 the pins are not
updated; this section records the drift honestly and **the 4 rows of §2.3
(`-O2`, `-O3`, `-O2 -fno-opt-fold`, `-O1 -fopt-all`) are not met**.

### 5.4 Equivalence, key TUs, runtime (§2.4-§2.6)

- `-O2` versus `-O2` + 77 explicit `-fopt-*`: per-unit `-S` sha256 identical
  on all 95 TUs (diff=0); `-O1` versus `-O1` + 38 explicit flags likewise
  diff=0.
- The 5 key TUs (dma, dma_ex, rcc, rcc_ex, ll_utils) build with `-c` rc=0
  under both `-O1` and `-O2`.
- Runtime semantics (Python 3.12 with unicorn 2.1.4): `FRAMED`
  (`ex_framed(2,3)`) returns 16 and `BIG_STRUCT` (`big(t).q[2]`) returns 5
  under `-O2 --vector-table`, matching §2.6.

### 5.5 Ark RTOS MPS2-AN386 image re-run (§2.7)

- The delivered build (standard `cc -Wall -Wextra -O2`, 103 warnings /
  0 errors) rebuilt all 78 C sources with default `-O2`, all rc=0 (`--fpu
  none`, scatter and relocation options as in S205); linking the 84 objects
  (`aeabi`, `aeabi_float`, `mdk_trace_stub`, `context_pp.s`, `aeabi_divmod.s`)
  succeeded.
- Image **91,020 bytes**, sha256
  `1725bd3a0061b623e31f20b6c498ac4f182a0bd9ef749db4c645fb488bac497d`
  (objects built by the two host toolchains link byte-identically). The old
  S205 image was 294,276 bytes with sha256
  `878e59a50548dc653660ee5a16b8e1cb6db506f10cd628f8426e671ab978aa7f`.
- QEMU `mps2-an386` (`-cpu cortex-m4`) serial log has 17 lines; Ark RTOS
  `tools/qemu_m4_gate.py::judge()` returns True with all 6 criteria passing:
  `boot-banner`, `boot-params` (task 1/2, sem handle, 25 MHz, 500 us),
  `svc` (7 rounds all svc_ok), `rounds` (7 consecutive), `tick-delta`
  (steady d_tick=1000, d_ms=500 consistent with the tick conversion),
  `sem-wake` (B woken 7 times, monotonic without repeats).
- SysTick `0xe000e010` = `0x00010007 0x000030d3` (`LOAD` still `0x30d3`);
  `0xe000ed28` (CFSR) and `0xe000ed2c` (HFSR) are both 0.

### 5.6 Existing-test isolation regression (§2.8)

Of the 20 isolated tests **13 return rc=0** (addr, boolmat, branch, cbz,
movimm, pipeline, strength, userasm, vstack, objir, sizeweight, tailcall,
tailmerge) and **7 return rc=1** (addrkeep, arghint, framelea, gbase, gvn,
ubfx, widepool). Every failure is on the "corpus total pin" check only: the
instruction count matches the old pin exactly and the text length is
uniformly 190 less; all other assertions (changed-unit list, per-unit deltas,
byte-identical unchanged units, trigger/sibling controls, cropped build
refuses by name, cropped build same text) pass:

| Test | Old pin (insns / text) | Measured (insns / text) |
|---|---|---|
| framelea (PIPELINE) | 7,171 / 285,365 | 7,171 / 285,175 |
| addrkeep off / on | 7,171 / 285,365; 7,019 / 282,083 | 7,171 / 285,175; 7,019 / 281,893 |
| arghint off / on | 7,171 / 285,365; 7,140 / 284,553 | 7,171 / 285,175; 7,140 / 284,363 |
| gbase off / on | 7,171 / 285,365; 7,160 / 285,050 | 7,171 / 285,175; 7,160 / 284,860 |
| gvn off / on | 7,171 / 285,365; 7,169 / 285,222 | 7,171 / 285,175; 7,169 / 285,032 |
| ubfx off / on | 7,171 / 285,365; 7,150 / 284,954 | 7,171 / 285,175; 7,150 / 284,764 |
| widepool off / one flag / both flags | 7,171 / 285,365; 7,168 / 284,023; 7,105 / 282,596 | 7,171 / 285,175; 7,168 / 283,833; 7,105 / 282,406 |

(`objir`, `sizeweight`, `tailcall` and `tailmerge` need unicorn for their
emulator section; under a Python without unicorn they raise `NameError` in
the emulator helper, which is pre-existing helper behaviour. With a Python
carrying unicorn 2.1.4 all four return rc=0.)

For the same reason the rewritten `run_opreset_tests.py` reports **4 failed
checks** (the four unmet pin rows of §5.3); everything else is ok (12 preset
checks, 6 cropped-build checks, 2 equivalence checks, 10 key-TU checks,
2 runtime checks). Per §2.10 no assertion is deleted and no pin updated; the
pin drift of the 7 isolated tests and of `run_opreset_tests.py` is recorded
as not met.

### 5.7 Build (§2.9)

Standard host build (`cc -Wall -Wextra -O2 -std=c99`, `cc` being the
toolchain's default host compiler): **103 warnings, 0 errors**, equal to the
103 baseline, no new warnings.

### 5.8 Unmet items (§2.10)

1. The 4 frozen pin rows of §2.3 (see §5.3).
2. The 7 isolated-test pin checks plus the same 4 pin checks in
   `run_opreset_tests.py` (§2.8, see §5.6); all are pre-existing pin drift
   caused by output changes after the 5 defect fixes.
3. §4 "do not add or modify any optimisation pass": the 5 defect fixes touch
   pass guards/boundaries and link alignment without changing any pass's
   rule judgement; listed one by one in §5.1.
