# S228: Function-local literal pools (R28 wide literal LDR pooling)

English | [中文](S228LITPOOL.md)

**Status**: This is a **size optimization batch** (2026-12-31, HEAD `6d44fcf`
+ the uncommitted worktree WIP build; HEAD alone does not compile because
`src/compiler.c` uses `opts->preinclude`, which exists only in the WIP
`include/compiler.h`). It follows S227 (ON 4,848 instructions / 11,964 code
bytes / 199,192 text bytes) and the user's instruction to open S228, narrow
function-local literal pools, freeze the criteria document, push it to
gitee, and then implement.

This revision does one thing: **R28** turns the wide literal `LDR`
instructions (4 B; low register, source pool entry without an `.arkdata*`
marker, label `.Llit_ps_*`) that are beyond the reach of the 16-bit `LDR`
(literal) in the 95 TU `-O2` corpus into loads from a new literal pool
placed at the end of the function (`.Llit_lp_*`), making them 2 B narrow
`LDR`s; source pool words with no remaining references have their `.word`
line cleared. The frozen criteria in section 3 are written before any
source change and committed/pushed separately; sections 5 / 6 / 7 are
filled in after implementation and local validation. No full `make test`
(needs separate approval), no file deletions.

---

## 0. Measurement conventions (fixed before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` / `docs/S216NEXTCAND.md` /
   `docs/S217CMPHOISTLATE.md` / `docs/S218CHAINPRED.md` /
   `docs/S219TIDY.md` / `docs/S220TIDY.md` / `docs/S221TIDY.md` /
   `docs/S222TIDY.md` / `docs/S224TIDY.md` / `docs/S226TIDY.md` /
   `docs/S227TIDY.md`, same `-I` list and macros `STM32F401xE` /
   `USE_HAL_DRIVER`.
2. **arkcc**: worktree build, `-target arm -O2 -mcpu Cortex-M4
   --reloc-data`. Current pins (after S227): ON arm **4,848 instructions /
   11,964 code bytes / 199,192 text bytes**; OFF arm (`-O2` + 82 explicit
   flags + `-fno-opt-tidy`) **4,923 / 12,192 / 200,519**. This round's
   investigation uses the 95 TU `-S` (LF line endings) and `-c` objects
   freshly produced by the current `arkcc.exe`; their totals match the
   pins above item by item.
3. **Byte conventions**: `-c` object `ARKOBJ2` header offset 8..12 LE u32
   `code_len` (includes literal pool words, excludes data sections); text
   bytes are the `-S` output size in bytes.
4. **Width and layout convention**: every candidate decision, gain and
   alignment absorption is based on the **per-line layout model** of the
   candidate text: walk the `-S` lines in order, instructions contribute
   the real 16/32-bit width obtained by sequential capstone disassembly
   of the `-c` object, each `.word` contributes 4 B, each `.align 4` pads
   to a multiple of 4 (`.arkdataw` / `.arkdatasymw` are zero-byte marker
   lines). The model reproduces `code_len` for all 95 TUs (total 4,848
   instructions / 11,964 bytes); predicted post-change values come from
   the same model and are cross-checked by real reassembly (section 2.4).
5. **Baselines**: GCC 13.2.1 `-O2` 95 TU code **12,220 B**
   (`docs/GCC_BASELINE.md`), armcc 5.06u7 **13,920 B**; current arkcc at
   11,964 B is already 256 B below GCC (0.9791x).
6. **Boundary**: all conclusions hold only for these 95 TUs, this flag
   set and the current codegen.

---

## 1. Goal (user instruction)

> "Open S228, narrow function-local literal pools; freeze the criteria
> document, push it to gitee, then implement."

**Hard goal**: the 95 TU `-O2` code bytes strictly below S227's 11,964 B
and <= **11,952 B** (at least 12 B more saved); the section 2 measurement
predicts **11,952 B** (268 B below GCC 13.2.1, 0.9781x). Instructions stay
at 4,848 (narrowing does not change the instruction count); text bytes
are filled in from the measurement (expected 199,323). If a candidate is
skipped by a conservative check, the deviation rule of section 3.6
applies, but total code must stay strictly below 11,964 B.

---

## 2. Read-only investigation (facts fixed before the criteria, all on real `-O2`)

### 2.1 Method and corpus

- The current worktree `arkcc.exe` compiles `-S` (LF line endings kept)
  and `-c` for all 95 TUs; per-TU instruction counts, `code_len` and text
  lengths are re-checked: total 4,848 instructions / 11,964 code bytes /
  199,192 text bytes, matching the S227 ON pin; no cached copy is used.
- Sequential capstone disassembly of the `-c` code section is aligned
  with the `-S` instruction lines. Across the corpus, **414 literal
  `LDR`s are 2 B narrow** and **23 are 4 B wide**; of the 23 wide ones,
  **14 use low registers** (`rcc` 13 + `dma` 1) and **9 use high
  registers** (`rcc` 3, `dma_ex` 3, `flash` 1, `flash_ex` 1, `ll_utils`
  1).
- The per-line layout model (section 0.4) first reproduces `code_len` on
  the original text; candidate text is measured by the same model and
  verified by real reassembly:
  `arkcc.exe -target arm -mcpu Cortex-M4 -D STM32F401xE
  -D USE_HAL_DRIVER --reloc-data -O2 -c -o x.o x.s`.
- **Marker-line semantics**: `.arkdataw` / `.arkdatasymw` are zero-byte
  marker lines placed after the previous pool word and before the next
  `.Llit_*:` label; the assembler registers the relocation using
  `a->pc`, which already points at the next pool word, so a marker
  belongs to the **label+word after it**, not to the preceding pool word
  (for example in `rcc`, `.arkdatasymw AHBPrescTable` is followed by
  `.Llit_ps_11:`, so the marker belongs to `ps_11`).

### 2.2 Confirmed negative results and corrections to S227 counts

1. **Correction to S227 sections 2.2.13 and 7**: S227 wrote "14 rcc + 1
   dma wide literal `LDR` (about 30 B potential)"; re-measuring with
   fresh text this round gives **23 wide literal `LDR`s** in the corpus,
   of which **14 are low-register wide sites** (`rcc` 13 + `dma` 1) and
   **9 are high-register wide sites** (not narrowable); 3 of the 16
   `rcc` wide sites use high registers (`r11`/`r8`/`r8`). Only the 14
   low-register sites can narrow, and the only net gain actually
   reachable is `rcc`'s 12 B (`dma` 0 B, section 2.6); S227's "about
   30 B" was an overestimate.
2. **High-register wide literal `LDR` cannot narrow**: the 16-bit `LDR`
   (literal) T1 encoding supports only low registers `r0..r7`; the 9
   high-register wide sites (`rcc` lines 29 `r11` / 293 `r8` / 726 `r8`;
   `dma_ex` 3; `flash` 1; `flash_ex` 1; `ll_utils` 1) stay unchanged.
3. **Pool words carrying `.arkdata*` markers cannot be moved**: the
   marker can carry a symbol relocation or data history (`rcc` `ps_11`
   = `AHBPrescTable`, `ps_12` = `SystemCoreClock`, `ps_13` =
   `uwTickPrio`, `ps_20` = `APBPrescTable`; `dma` `ps_1` =
   `SystemCoreClock`, `ps_3` = `.arkdataw`, etc.); moving or clearing
   them would drop the marker, so they are excluded.
4. **`.Llit_lp_*` sources do not participate**: existing function-local
   pools (S193 `poolshare`; `rcc` has `.Llit_lp_0`, `.Llit_lp_1` (empty
   labels) and `.Llit_lp_2` (`0x00001388`), maximum index 2) are only
   part of the layout, not R28 source labels, and their existing labels
   are neither moved nor cleared.
5. **Only active under `-O2` (`-fopt-tidy`)**: R28 is part of the
   `-fopt-tidy` text pass; the `-fno-opt-tidy` arm is completely
   unchanged.

### 2.3 Candidate: R28 wide literal LDR -> function-local literal pool

- **Target shape**: a line `LDR rD, .Llit_ps_N` inside a function range
  (between `.cfi_startproc` and `.cfi_endproc`) where: `rD` is a low
  register `r0..r7`; the source label starts with `.Llit_ps_` and
  resolves to a pool entry in the TU; the pool entry has a valid `.word`
  value and **no** `.arkdata*` marker; and the line has `rec == 4` (4 B
  wide `LDR`) in the current layout.
- **Grouping and eligibility**: group by source label. For each group:
  - `nsites` = number of wide sites in the group that match the target
    shape;
  - `nother` = number of lines in the whole TU (excluding the source
    label definition line, the source `.word` line and the group's wide
    site lines) that still mention the label as a word (including narrow
    `LDR`s in other functions, high-register wide `LDR`s and any other
    reference);
  - eligibility **`nother == 0 || nsites >= 3`** (the lower-bound net
    gain model `2*nsites + (nother == 0 ? 4 : 0) > 4`).
- **Measured `rcc` sites** (`HAL_RCC_OscConfig`, line numbers in the
  fresh ON `-S`):

  | Source label | Value | Wide site lines | `nsites` | `nother` | Eligible |
  | --- | --- | --- | ---: | ---: | --- |
  | `.Llit_ps_1` | `0x40023808` | 34, 130, 397 | 3 | 6 | yes |
  | `.Llit_ps_2` | `0x40023804` | 41, 136, 442 | 3 | 3 | yes |
  | `.Llit_ps_3` | `0x42470000` | 160 | 1 | 0 | yes |
  | `.Llit_ps_4` | `0x42470e80` | 217 | 1 | 0 | yes |
  | `.Llit_ps_5` | `0x40023874` | 227, 253 | 2 | 1 | no |
  | `.Llit_ps_6` | `0x40023840` | 276 | 1 | 0 | yes |
  | `.Llit_ps_8` | `0x40023870` | 317 | 1 | 1 | no |
  | `.Llit_ps_9` | `0x42470060` | 402 | 1 | 0 | yes |

  Not selected wide sites: line 29 `LDR r11, .Llit_ps_0`, line 293
  `LDR r8, .Llit_ps_7`, line 726 `LDR r8, .Llit_ps_1` (high registers).
  The 6 other reference lines of `ps_1` include the high-register wide
  site at line 726 and 5 narrow sites; the 3 other reference lines of
  `ps_2` include 3 narrow sites; the 1 other reference line of `ps_5` is
  the narrow site at line 1010; the 1 other reference line of `ps_8` is
  the narrow site at line 992.
- **New local pool**: inserted after the last instruction of the function
  range:
  - one line `    .align 4`;
  - then, in **source-label lexicographic order** (`strcmp`), for each
    selected group output `<newlab>:` and `    .word 0x%08x` (lowercase
    8 hex digits, value equal to the source pool word).
  - New label numbering starts at **the maximum N over all existing
    `.Llit_lp_<N>:` labels in the TU plus 1** and increments. In `rcc`
    the existing maximum is 2, so the new labels are `.Llit_lp_3`
    (from `ps_1`, `0x40023808`), `.Llit_lp_4` (from `ps_2`,
    `0x40023804`), `.Llit_lp_5` (from `ps_3`, `0x42470000`),
    `.Llit_lp_6` (from `ps_4`, `0x42470e80`), `.Llit_lp_7` (from
    `ps_6`, `0x40023840`), `.Llit_lp_8` (from `ps_9`, `0x42470060`).
  - The insertion anchor requires the function's last instruction to be
    **terminal**: `B`, `BX` or a `POP` containing `pc` (reusing
    `df_is_terminal_p`); otherwise the function is skipped. The last
    instruction of `rcc`'s `HAL_RCC_OscConfig` is line 532
    `POP {r3, r4, r5, r6, r7, r8, r11, pc}`, which qualifies.
- **Site retargeting**: only replace the old label at the end of the
  `LDR rD, <old label>` line with the new label, keeping the leading
  indentation and the `LDR rD, ` prefix (only whitespace remains at the
  end of the line).
- **Source pool word cleanup**: for each selected group with
  `nother == 0`, blank its `.word` line (set the line to empty; keep the
  source label line; do not delete any line); groups with `nother > 0`
  (`rcc` `ps_1`, `ps_2`) keep the source `.word` unchanged. `rcc`
  clears the `.word` lines of `ps_3`/`ps_4`/`ps_6`/`ps_9`.
- **Acceptance condition**: re-layout the candidate text
  (`df_layout_text`); it must satisfy both:
  1. candidate total code size **strictly less** than current total code
     size;
  2. every retargeted site line has candidate `rec == 2` (really a 2 B
     narrow `LDR`).
  Otherwise the whole function candidate is discarded and the text is
  unchanged.
- **Semantic basis**: pool word values are bit-identical; only the
  `LDR` reading the same constant is retargeted to a closer
  function-local pool; registers, constant values, instruction semantics
  and instruction count are unchanged; `.align 4` only affects layout;
  the data section is untouched; a cleared source pool word has no
  remaining reference anywhere in the TU (`nother == 0`), and its
  `.Llit_ps_N:` label line is kept.

### 2.4 Exact simulation and reassembly verification

- **`rcc` `HAL_RCC_OscConfig`**:
  - instructions 714 -> 714; code 1,812 -> **1,800** (-12 B); text
    25,833 -> **25,964** (+131); ON text sha256 =
    `744eb14a7879cca4224e9a2d473ca04c92bc54fb7290f64fb4e778c25001cfef`.
  - 10 site lines retargeted and 4 -> 2 B: lines 34/130/397 -> `lp_3`,
    41/136/442 -> `lp_4`, 160 -> `lp_5`, 217 -> `lp_6`, 276 -> `lp_7`,
    402 -> `lp_8`.
  - `.word` count 24 -> 26 (6 added, 4 cleared); neither the inserted
    `.align 4` (line 533) nor the TU-end alignment adds padding:
    10 sites x -2 B = -20 B, net pool words +8 B, total -12 B.
  - Capstone comparison of the original and candidate objects: among the
    714 instructions only the 10 lines above change width 4 -> 2 and
    shape from `LDR rN, .Llit_ps_*` to `LDR rN, .Llit_lp_*`; all other
    instruction widths and bytes are identical (2 B instructions
    572 -> 582, 4 B instructions 142 -> 132).
- **`dma` `HAL_DMA_Init`**: `ps_0` (`0xf010803f`, line 54
  `LDR r0, .Llit_ps_0`, `nsites=1`, `nother=0`) is eligible; the new
  label would be `.Llit_lp_0` (`dma` has no existing `.Llit_lp_*`, so
  its maximum index is treated as -1); reassembling the candidate text
  still gives code **1,864 B** (the 2 B site saving is absorbed by 2 B
  of extra padding in the TU-end `.align 4`, net change 0), so the
  acceptance condition rejects it and the `dma` text stays at 27,792
  bytes (ON sha256
  `6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee`).
- **Whole-corpus expectation**: only `rcc` changes; the `-S` text and
  `-c` objects of the other 94 TUs stay byte-identical; ON totals
  **4,848 instructions / 11,952 code bytes / 199,323 text bytes**.

### 2.5 Directions not included

- The 9 high-register wide sites (section 2.2 item 2).
- Pool words with `.arkdata*` markers (section 2.2 item 3).
- Groups with `nother > 0` and `nsites < 3` (`rcc` `ps_5`, `ps_8`).
- Zero-net-gain candidates (`dma`, section 2.4).
- Cleaning existing empty `.Llit_lp_0`/`.Llit_lp_1` labels, sharing new
  pools across functions, placing the pool anywhere other than the end
  of the function: all are pool layout changes, not in this batch.

### 2.6 Expected totals (re-measured after implementation)

| TU | S227 ON insns / code / text | S228 expected insns / code / text | Delta | Basis |
| --- | --- | --- | --- | --- |
| `stm32f4xx_hal_rcc.c` | 714 / 1,812 / 25,833 | 714 / 1,800 / 25,964 | 0 / -12 B / +131 | R28 10 sites, 6 new pool words, 4 source words cleared |
| `stm32f4xx_hal_dma.c` | 836 / 1,864 / 27,792 | 836 / 1,864 / 27,792 | 0 / 0 B / 0 | candidate net 0 rejected |
| other 93 TUs | -- | unchanged | 0 | -- |
| total | 4,848 / 11,964 / 199,192 | **4,848 / 11,952 / 199,323** | **0 / -12 B / +131** | |

---

## 3. Frozen criteria (fixed before implementation, not revised after reading results)

1. **Flag and hook-up**: **no new flag, no new switch**; R28 joins the
   existing `-fopt-tidy` (`g_config.enable_opt_tidy`,
   `ARKCC_FEATURE_OPT_TIDY`).
   - Add `static void ark_locpool_text(AsmBuffer *b);` with the forward
     declaration next to `ark_tidy_text`.
   - In `codegen_arm`, call `ark_locpool_text(&buf);` after
     `if (g_config.enable_opt_tidy && buf.len > 0) ark_tidy_text(&buf);`
     under the same `#if ARKCC_FEATURE_OPT_TIDY && ARKCC_FEATURE_OPT_TAILFOLD`
     guard and the same `enable_opt_tidy && buf.len > 0` condition.
   - Put the function definition after `ark_tidy_text` and before
     `#endif /* ARKCC_FEATURE_OPT_TIDY */`.
   - `-fno-opt-tidy` still guarantees **off-is-off**: the OFF arm is
     byte-identical (4,923 / 12,192 / 200,519).
   - Only modify `src/backend/arm/backend_arm.c`, `tests/run_tidy_tests.py`,
     affected pin scripts and `docs/S228LITPOOL*.md`; do not touch
     config/main/presets/the `Makefile` flag table; `arkcc.exe` build
     output is not committed as usual.
2. **Hard numbers (expected values; measurement follows this table, and
   deviations follow section 3.6)**:
   - 95 TU `-O2` ON arm: expected **4,848 instructions / 11,952 code
     bytes / text filled from measurement** (expected 199,323); hard
     goal **code <= 11,952 B and strictly below 11,964 B**.
   - Only `stm32f4xx_hal_rcc.c` changes: ON tuple
     `(714, 1800, 25964, sha256 744eb14a7879cca4224e9a2d473ca04c92bc54fb7290f64fb4e778c25001cfef)`;
     its OFF tuple stays `(725, 1844, 26091)`; the ON text and `-c`
     objects of `dma` and the other 93 TUs stay byte-identical (`dma`
     keeps `(836, 1864, 27792, sha256
     6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee)`).
   - Every transform may only change lines of the shapes listed in
     section 2.3 (site line label replacement, blanking the `.word`
     line of source entries with `nother == 0`, inserting one
     `.align 4` line and `<newlab>:` / `.word` lines at the end of the
     function); no out-of-rule instruction rewrite, register
     renumbering, new constant value or other pool word changes.
3. **Semantics**: the source pool must satisfy `LDR rD, .Llit_ps_N`,
   low register `rD`, valid `.word` value, no `.arkdata*` marker,
   current layout `rec == 4`; group eligibility `nother == 0 ||
   nsites >= 3`; the anchor function's last instruction must be terminal
   (`B`/`BX`/`POP {..pc}`), otherwise the function is skipped; new
   labels start at the TU's current max `.Llit_lp_<N>` + 1 in
   source-label lexicographic order; only site line labels are changed
   and `nother == 0` source `.word` lines are blanked (the source label
   line is kept); the candidate must pass `df_layout_text` with
   candidate code total strictly smaller than current and every
   retargeted site line `rec == 2`, otherwise the whole function
   candidate is rolled back and the text is unchanged; do not hardcode
   function names/offsets, do not turn off other passes, do not edit
   fixture expectations to pass, do not fix pre-existing semantic bugs,
   do not move marked pool words, do not touch existing `.Llit_lp_*`
   layout.
4. **Tests and pins**:
   - `tests/run_tidy_tests.py`: refresh `ON_PIN` (expected
     `(4848, 11952, 199323)`), `GOAL` (<= 11,952 B), `saved` (expected
     `240`) from measurement; `OFF_PIN` must stay unchanged; `CHANGED`
     refreshes only the `rcc` ON tuple and sha256 (expected
     `(714, 1800, 25964, sha 744e...)`), while `dma` and every other
     row keep their old values; still 15 text-changing / 14
     code-changing units; `SHAPE` appends the `rcc` R28 shape counts
     (new labels `.Llit_lp_3:`..`.Llit_lp_8:` each 0 -> 1; retargeted
     loads `LDR r2, .Llit_lp_3` 0 -> 3, `LDR r2, .Llit_lp_4` 0 -> 3,
     `LDR r5, .Llit_lp_5` / `LDR r5, .Llit_lp_6` / `LDR r5, .Llit_lp_7`
     / `LDR r7, .Llit_lp_8` each 0 -> 1; old sites
     `LDR r2, .Llit_ps_1` 6 -> 3, `LDR r2, .Llit_ps_2` 5 -> 2,
     `LDR r5, .Llit_ps_3` 1 -> 0, `LDR r5, .Llit_ps_4` 1 -> 0,
     `LDR r5, .Llit_ps_6` 1 -> 0, `LDR r7, .Llit_ps_9` 1 -> 0; cleared
     source words `.word 0x42470000` / `0x42470e80` / `0x40023840` /
     `0x42470060` each 1 -> 0); `NEG_EXTRA_FIXTURES` adds R28 negative
     fixtures covering: a high-register wide site stays put; `nother > 0`
     with `nsites < 3` (both a 1-wide-site + 1-other-reference shape and
     a 2-wide-site + 1-other-reference shape) is not moved; a pool word
     with an `.arkdataw`/`.arkdatasymw` marker is not moved; a function
     whose last instruction is not terminal is skipped; a net-zero
     candidate (site gain absorbed by `.align 4` padding) is rejected
     with text and code unchanged; both arms (`-fno-opt-tidy` / `-O2`)
     have identical text and return value (executed when unicorn is
     available). Assertion logic is not changed.
   - `tests/run_o2preset_tests.py`, `tests/run_opreset_tests.py`,
     `tests/run_chainpred_tests.py`: if tidy-carrying arms are affected,
     refresh their pins to measured values (expect `rcc`-driven -12 B
     code / +131 text etc.); do not change assertion logic.
5. **Local regressions (full `make test` needs separate approval)**:
   `tests/run_tidy_tests.py`, `tests/run_o2preset_tests.py`,
   `tests/run_opreset_tests.py`, `tests/run_chainpred_tests.py`,
   `tests/run_reload_tests.py`, `tests/run_install_tests.py
   --arkcc ./arkcc.exe`, `tests/run_linkage_tests.py`,
   `tests/run_partiallink_tests.py`, `tests/run_reloc_text_tests.py`;
   if any other script fails due to the same transform, only refresh its
   pin to the measured value without changing assertion logic.
6. **Deviation rules**: if measurement differs from section 3.2, it may
   only come from alignment absorption or a conservative skip; total
   code must stay strictly below 11,964 B; any TU changes beyond the
   section 3.2 expected table must be recorded with cause in section 6;
   section 3.2 expectations must not be revised retroactively.
7. **Build and workspace**: host build has 0 new warnings (the 2
   existing warnings remain); existing uncommitted WIP files stay as
   they are (not committed, not reverted, not deleted); no file is
   deleted; no new branch; `git add` per file, never `git add -A`;
   documents expose no local paths.

---

## 4. Implementation plan

1. Add `static void ark_locpool_text(AsmBuffer *b)` in the
   `#if ARKCC_FEATURE_OPT_TIDY` section of `backend_arm.c` after
   `ark_tidy_text`, using `df_lines_split` / `df_lines_join` /
   `df_lines_clone` to maintain the line array:
   - Parse all `.Llit_ps_<N>:` pool entries in the TU (label line,
     optional `.arkdata*` marker line, `.word` line and value; a marker
     is the `.arkdata*` line immediately before the label among non-empty
     lines, or between the label and the `.word`), and compute the
     maximum index among existing `.Llit_lp_<N>:` labels.
   - Scan `.cfi_startproc`..`.cfi_endproc` function ranges (bottom-up so
     line shifts from an accepted function do not affect earlier
     functions); skip a function unless it contains an
     `LDR rD, .Llit_ps_*` with low register `rD` (`tlf_ldr_lab_parse` +
     `df_is_low`).
   - Use `df_layout_text` to get the current `rec` and total `code`
     size; collect wide sites with `rec == 4`, unmarked pool entry and
     valid value; group by source label; count other reference lines
     across the TU as `nother`; select groups with `nother == 0 ||
     nsites >= 3`.
   - Check the function's last instruction is terminal
     (`df_ins_match` + `df_is_terminal_p`), otherwise skip.
   - On a `df_lines_clone` candidate line array: assign new labels
     `maxlp+1...` in source-label lexicographic order; retarget site
     lines (keep prefix + new label); insert `    .align 4` and
     `<newlab>:` / `    .word 0x%08x` after the last instruction line;
     blank the source `.word` lines with `nother == 0`.
   - Recompute with `df_layout_text`: accept only if candidate code is
     strictly smaller than current and every retargeted site line has
     `rec == 2` (then replace the current array); otherwise discard the
     candidate; write back to the `AsmBuffer` (no-op if bytes are
     identical).
   - On allocation failure safely abandon this pass without partial
     changes; write back the same way as `ark_tidy_text` /
     `ark_deepfold_text` (`asmbuf_reserve` + `memcpy` +
     `b->buf[olen] = 0`).
2. Build `arkcc.exe` on the host (0 new warnings) -> re-measure the 95
   TUs ON/OFF with the measurement script: verify ON
   `(4848, 11952, 199323)`, `rcc` text/sha, `dma` unchanged, the other
   94 TUs byte-identical -> refresh pins/GOAL/saved/CHANGED/SHAPE/
   negative fixtures and the docstring in `tests/run_tidy_tests.py`,
   refresh affected o2preset/opreset/chainpred pins -> run the section
   3.5 local regressions -> fill in sections 5/6/7 -> commit per file,
   push -> report the size comparison (GCC 13.2.1 / armcc).

---

## 5. Implementation record and measurements

(To be filled in after implementation and local validation.)

---

## 6. Criteria revisions and deviations

(To be filled in after implementation and local validation.)

---

## 7. Not done and limitations

(To be filled in after implementation and local validation.)
