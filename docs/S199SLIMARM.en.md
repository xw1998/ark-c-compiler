# S199: Segmented low-register renaming and short-form folding (`-fopt-slimarm`)

**Status**: pre-registered (criteria frozen before implementation; readings are
reported as-is); opt-in, off by default.

## 1. Goal

After S198 `-fopt-guardarm`, the 95-TU corpus measures **13,136 B** of code
(5,242 instructions / 229,107 text characters; armcc `-O2` baseline is
13,920 B, so the corpus is already 784 B below armcc). Per the user's
instruction, this batch continues downward from 13,136 B with new channels.
The main new channel is **segmented high-to-low register renaming**, paired
with four previously unused short-form / sharing rules. It is implemented as a
new TU-level text pass `ark_slimarm_text`, called once at the end of the
`codegen_arm` text chain after `ark_guardarm_text`, enabled only by
`-fopt-slimarm`.

### 1.0 Motivation (S198 ON 95-TU measurements)

In Thumb, most data-processing, memory-access and compare instructions that
touch high registers `r8-r12` are 32-bit encodings, while low registers
`r0-r7` can use 16-bit encodings. Existing passes only handle local or
function-wide forms; many high registers are still live only over **segments**.
For example, `LDR r0, [r9, #0]` (4 B) may be used repeatedly inside a few
basic blocks, while a low register `r3` is dead throughout that segment and no
blocking write occurs. Inserting `MOV r3, r9` (2 B) at the segment entry and
replacing every shrinkable `r9` use with `r3` turns each 4 B instruction into
2 B. A function may have several segmented windows (one high register can bind
to the same or different low registers in disjoint segments; a low register may
bind to only one high register in a function).

Four smaller, real opportunities are also included:
- **Bit-test folding**: `AND rD, rA, #(1<<k)` (4 B) + `CMP rD, #0|#mask` (2 B)
  + `BEQ/BNE` (2 B) becomes `LSLS rD, rA, #(31-k)` (2 B, moving the tested bit
  to the sign bit) + `BMI/BPL` (2 B). Flag-neutral, `rD/rA`-neutral intervening
  instructions are kept in place.
- **Negative-immediate compare**: `CMP rX, #4294967295` (4 B) and
  `ADDS rT, rX, #1` (2 B) produce identical flags when `rT` is a dead low
  register.
- **Thin wrapper tail call**: `PUSH {regs, lr}; BL target; POP {regs, pc}`
  (8 B) becomes `B target` (2 B), provided `target` is a `.type target,
  %function` ABI function in the same TU.
- **Initializer constant-pair pooling**: `MOVW rD,#lo; MOVT rD,#hi` (8 B)
  becomes `LDR rD, .Llit_s199_N` (2 B); equal values share one pool word per
  TU. Address pairs marked `.arkdata`/`.arkdatasym` must not be pooled.

### 1.1 Common analysis model

- **Function boundaries**: split the `-S` text at `.cfi_startproc` /
  `.cfi_endproc`. Any function containing `IT` (IT/ITx conditional blocks) is
  left byte-identical.
- **Syntax items**: parse label items and instruction items (mnemonic,
  operands, line index); map each label to the index of the following
  instruction and record whether the label is referenced by any branch.
  Unknown mnemonics, malformed lines, or incomplete parses cause the whole
  function to be left untouched (conservative).
- **Register R/W model**: 16-bit masks (`r0-r15`, including `sp/lr/pc`); per
  instruction record read set `R`, write set `W`, flag write `wf`, flag read
  `rf`, control kind (plain / `B` / `Bcc` / `CBZ` / `RET` / `CALL`) and branch
  target. `STR*` data is a read; `PUSH` reads, `POP` writes; `LDR*` only writes
  its destination; `BL/BLX` read/write `r0-r3/r12/lr`.
- **CFG and dataflow**: per-function instruction successors (`B`, `Bcc`,
  `CBZ/CBNZ`, `RET`, fall-through); backward iteration for register liveness
  (`live_in/live_out`) and flag liveness (`fl_in/fl_out`); forward iteration for
  `must_def_in` (entry initial defs `r0-r3/sp/lr`); dominator sets `dom` by the
  classic intersection algorithm.
- **Width decision**: mirror the arkcc assembler encoders to return each
  instruction's byte width (2/4). R1 requires width 4 before substitution and
  2 after. If the mnemonic is in the "narrow form auto-writes flags" set
  (`ADD/SUB/AND/ORR/EOR/BIC/MVN/LSL/LSR/ASR/MUL/NEG/RSB`), flags must also be
  dead after the site.

### 1.2 Rules (fixed phase order)

Run in the fixed order **R1 -> R2 -> R3 -> R4 -> R5** on the same text; lines
rewritten by an earlier rule are not rewritten again by a later rule (a line
conflict drops the later rewrite). All rules only perform the pre-registered
rewrites / line deletions / insertions; no existing label, directive or
function is deleted or renamed.

1. **R1 segmented low-register renaming**:
   - A site is legal when `H in {r8,r9,r10,r11,r12}`, `L in {r0..r7}`, the
     instruction reads `H`, does not write `H`, contains `H` exactly once in
     its full text, does not read or write `L`, and `H->L` shrinks width from
     4 B to 2 B with safe flags (see 1.1).
   - Blocked nodes write `H` or read/write `L`. An insertion point `p` must be
     non-blocked, `L` dead on entry (`L not in live_in[p]`), and
     `H in must_def_in[p]`.
   - Coverage: reachable set `R` from `p` along the CFG, minus nodes reachable
     from a blocked node in `R` without passing through `p` (set `B`). A legal
     site `s` must satisfy `s in R \ B` and `p` dominates `s`.
   - Selection: enumerate all `(p, covered sites)` candidates per `(H,L)` and
     select globally and greedily by new-site count (tie-break smallest `p`),
     requiring at least 2 new sites per window; sites are globally disjoint;
     one low register `L` may bind to only one high register `H` per function.
   - Rewrite: insert `    MOV L, H` before line `p`; replace the register token
     `H` with `L` at every site (whole-token match; all other bytes kept).
2. **R2 bit-test folding**: requires `AND(S) rD, rA, #mask` (`rD/rA` low,
   `mask = 1<<k`, `0 <= k <= 30`), immediately followed by `CMP rD, #0` or
   `CMP rD, #mask`; zero or more intervening instructions that neither
   read/write flags nor touch `rD/rA`, are not branches/terminators/calls, and
   have no label; then `BEQ`/`BNE`. No label may appear between `AND` and the
   branch (an unreferenced label immediately before the branch is allowed).
   `rD` must be dead after the branch and flags must be dead after the branch;
   no instruction inside an IT block. Rewrite: `AND` line becomes
   `    LSLS rD, rA, #(31-k)`, the `CMP` line is deleted, and the branch is
   rewritten by the mapping (`CMP #0`: `BEQ->BPL`, `BNE->BMI`; `CMP #mask`:
   `BEQ->BMI`, `BNE->BPL`).
3. **R3 negative-immediate compare**: `CMP rX, #4294967295` (or `#0xFFFFFFFF`
   / `#-1`) with low `X`; choose the lowest-numbered low register `T != X`
   with `T not in live_out[i]`; rewrite to `    ADDS T, X, #1` (identical
   flags; unchanged when no dead low register exists).
4. **R4 thin wrapper tail call**: a function with no labels and exactly three
   instructions: `PUSH {set1, lr}`, `BL target`, `POP {set2, pc}` with
   `set1 == set2`, where `target` has a `.type target, %function` declaration
   in the same TU. Rewrite: replace the first instruction line with
   `    B target` and delete the other two (directives such as `.loc` stay).
5. **R5 constant-pair pooling**: adjacent `MOVW rD, #lo` and `MOVT rD, #hi`
   (`rD` low, `0 <= lo,hi <= 0xffff`) with nothing but `.loc`/`.file`/blank
   lines between them and their previous non-`.loc/.file` line not starting
   with `.arkdata`/`.arkdatasym`; the TU's last non-empty line must start with
   `.word` (pool aligned to 4 bytes). Rewrite: the `MOVW` line becomes
   `    LDR rD, .Llit_s199_N`, the `MOVT` line is deleted, and a `.Llit_s199_N:`
   label plus `    .word 0x%08x` is appended at EOF (N counts from 0 per TU;
   equal values share one pool entry). Only `.Llit_s199_*` may be added.

**Safety boundary**: the function set is unchanged; the existing label set is
unchanged (new `.Llit_s199_*` pool labels are allowed, precedent
S193DEEPFOLD); no label, directive or function is deleted; unmatched lines stay
byte-identical; IT functions are skipped; functions with unknown mnemonics or
parse failures are skipped; every rewrite is justified by liveness / dominance
/ must-def analysis.

## 2. Frozen criteria (before implementation; readings are not redefined)

Corpus and arms: 95 TU with the full S198 ON flag chain (`COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16
-fopt-reg16b -fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold
-fopt-bytefold -fopt-slimfold -fopt-deepfold -fopt-dupfold -fopt-thinfold
-fopt-microfold -fopt-guardfold -fopt-guardarm`) is the **OFF arm**
(**5,242 instructions / 13,136 code bytes / 229,107 text characters**); the
**ON arm** is OFF + `-fopt-slimarm`. Primary metric: the LE u32 `code_len` at
offset 8..12 of the `-c` functional object `ARKOBJ2`.

1. **Bar and positioning**: the ON arm must save **>= 200 B** over OFF to pass
   the admission bar (from 13,136 B, that means **<= 12,936 B**). Either way the
   switch ships **opt-in, off by default**, without changing existing pins or
   recommended-flag lists. No unit may grow in code bytes; the function set is
   unchanged; the existing label set is unchanged (only added
   `.Llit_s199_*` allowed); ON instruction count must not exceed OFF (<=5,242).
   Pre-registered expectation: code bytes 13,136 -> **12,916 B** (-220 B,
   -1.6748%), instructions 5,242 -> **5,237** (-5), text characters 229,107 ->
   **229,069** (-38); 12,916 / 13,920 = **0.92787x** (RATIO 9279), **1,004 B
   below armcc**. If the measured saving is < 200 B, report that the bar was
   missed honestly and do not relax the criterion; if measured values differ
   from the pre-registration, backfill the actual values and explain why.
2. **OFF IS OFF**: with no flag and with `-fno-opt-slimarm`, all 95 units are
   byte-identical per unit in both `-c` code bytes and `-S` text, and identical
   to the S198 ON arm pins (5,242 / 13,136 / 229,107).
3. **Shape**: ON-vs-OFF `-S` text changes are limited to the five rule classes
   in 1.2: R1 inserts `MOV L,H` lines and substitutes `H->L` at sites; R2
   `AND->LSLS`, deletes `CMP`, rewrites `BEQ/BNE->BMI/BPL`; R3
   `CMP #-1 -> ADDS T,X,#1`; R4 replaces three lines by `B target` (deleting
   `BL`/`POP`); R5 `MOVW->LDR .Llit_s199_N`, deletes `MOVT`, and appends new
   pool labels/words at EOF. No existing label, directive or function may be
   deleted or renamed; unmatched lines are byte-identical; instruction count
   does not grow.
4. **Semantics**: executable fixtures cover positives and key negatives (both
   arms return the same value, 512-byte SRAM snapshot and sp match; ON code
   does not grow; all 95 TUs compile):
   - R1 positive: high register used across branches over a segment becomes
     `MOV` + low-register uses with identical results; negative:
     live low register at the insertion point or redefinition of the high
     register inside the segment blocks renaming;
   - R2 positive: `AND #mask; CMP; BEQ/BNE` folds to `LSLS; BMI/BPL`;
     negatives: `rD` live after branch, flags live after branch, intervening
     instruction touches `rD/rA` or flags -> unchanged;
   - R3 positive: `CMP #4294967295` becomes `ADDS` with identical conditions;
     negative: no dead low register -> unchanged;
   - R4 positive: thin wrapper becomes `B target` preserving the return value
     and caller `r4`; negatives: non-`%function` target or function with labels
     -> unchanged;
   - R5 positive: `MOVW/MOVT` constant pair pooled with equal values shared;
     negatives: `.arkdata`-marked pair or TU not ending in `.word` -> unchanged.
5. **Cropping**: with `-DARKCC_FEATURE_OPT_SLIMARM=0`, `-fopt-slimarm` is
   refused by name (`C3900U`), while `-fno-opt-slimarm` is still accepted; a
   cropped build without the flag produces `-S`/`-c` output byte-identical to
   the full build.

## 3. Pre-implementation quantification (S198 ON 95-TU text, rewritten and reassembled)

The S198 ON 95-TU text was rewritten per 1.1/1.2 (working-copy measurement with
the same full assembler flags) and reassembled; the `ARKOBJ2` `code_len` was
summed. 95/95 assembled; the baseline total is exactly **13,136 B** (matching
the S198 ON pin byte-for-byte):

| Rule | Hits | Notes |
|---|---:|---|
| R1 segmented low-register renaming | 12 windows / 86 sites / 12 `MOV` | single-rule measured net saving 144 B; all sites 4->2 B |
| R2 bit-test folding | 7 | 6 adjacent + 1 with an intervening `MOV`; nominal -28 B / -7 instructions |
| R3 negative-immediate compare | 3 | nominal -6 B / 0 instructions |
| R4 thin wrapper tail call | 3 | in `stm32f4xx_hal_cortex.c`; nominal -18 B / -6 instructions |
| R5 constant-pair pooling | 4 pairs / 3 pool words | `system` 3 pairs (2 words, duplicate shared) + `dma` 1 pair; nominal -12 B / -4 instructions |
| **Combined (reassembled)** | - | **13,136 -> 12,916 B (-220 B)**, 5,242 -> 5,237 instructions (-5), 229,107 -> 229,069 characters (-38) |

- Nominal savings sum to 208 B; reassembled actual is **220 B** (12 B
  difference from `.align`/pool layout and per-unit alignment: `ll_utils`
  actual -32 vs nominal -26, `dma/system` each 2 B more, `cortex/hal/gpio/rcc`
  each 2 B less).
- Per-unit code bytes (OFF->ON, changed units only): `stm32f4xx_hal.c`
  536->532 (-4); `stm32f4xx_hal_cortex.c` 840->824 (-16);
  `stm32f4xx_hal_dma.c` 1920->1908 (-12); `stm32f4xx_hal_dma_ex.c`
  1616->1496 (-120); `stm32f4xx_hal_flash.c` 844->840 (-4);
  `stm32f4xx_hal_rcc.c` 1892->1872 (-20); `stm32f4xx_ll_utils.c` 776->744
  (-32); `system_stm32f4xx.c` 216->204 (-12); the other 87 units keep their code
  bytes (`stm32f4xx_hal_gpio.c` changes text but not code bytes).
- Nine units change text (characters OFF->ON): `hal` 9638->9634; `cortex`
  14291->14183; `dma` 28133->28157; `dma_ex` 41074->41149; `flash`
  13036->13032; `gpio` 10518->10532; `rcc` 26140->26206; `ll_utils`
  12655->12521; `system` 2685->2718.
- Evaluated and rejected: the assembler does not recognize `CMN` (R3 uses
  `ADDS`); `CMP #0 + BEQ/BNE -> CBZ/CBNZ` candidates are 82/102 B away, outside
  the arkcc assembler's CBZ 16-bit forward range 0..62 B, so dropped; zero
  pool words are `.arkdatasymw`/`.arkdataw` relocation placeholders (not
  semantically valid), so dropped.

## 4. Implementation plan

Add a new `#if ARKCC_FEATURE_OPT_SLIMARM` section at the end of
`src/backend/arm/backend_arm.c` with a standalone text-layer analysis (it does
not use the S195 ITBLOCK simplification):

- Parse the `AsmBuffer` text into lines; split functions at
  `.cfi_startproc`/`.cfi_endproc`; build instruction items, label map and
  reference counts, read/write sets and flag reads/writes per function; skip
  functions containing IT; compute CFG successors, register/flag liveness,
  must-def-in and dominators; implement `s199_width` and R1-R5; build an edit
  list (replace/delete/insert-before) and append pool labels; write back to
  `AsmBuffer`. Call once at the end of the `codegen_arm` text chain after
  `ark_guardarm_text` (`g_config.enable_opt_slimarm && buf.len > 0`); forward
  declaration follows S198.
- Flag wiring (same pattern as S198): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_SLIMARM` (0 for `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_DEEPFOLD`, otherwise 1);
  `include/config.h` adds `enable_opt_slimarm` (default 0); `src/config.c`
  defaults off, parses `-fopt-slimarm`/`-fno-opt-slimarm`/`slimarm`, logs it;
  `src/main.c` refuses `-fopt-slimarm` by name with `C3900U` when
  `!ARKCC_FEATURE_OPT_SLIMARM`, while `-fno-opt-slimarm` is still accepted;
  `Makefile` adds a `test-slimarm` target running `tests/run_slimarm_tests.py`
  and adds it to the `test` list.
- Tests `tests/run_slimarm_tests.py`: modeled on `run_guardarm_tests.py` — OFF
  IS OFF 95-unit pins (5,242 / 13,136 / 229,107), ON totals (5,237 / 12,916 /
  229,069), honest 200 B bar and armcc ratio assertions, per-unit code pins and
  no-growth check, function/existing-label set invariants (new `.Llit_s199_*`
  allowed), line-level shape classification, emit-and-run positive/negative
  fixtures, cropped-build `C3900U` and no-flag byte-identity.
- Assembler side: no assembler changes in this batch.

## 5. Measured results (backfilled after implementation; criteria in 2 unchanged)

After implementation the 95-TU corpus was re-measured per section 2; every
number **matches the pre-registration**:

| Metric | OFF (S198 ON) | ON (+`-fopt-slimarm`) | Delta |
|---|---:|---:|---:|
| 95-TU code bytes (`ARKOBJ2` `code_len`) | 13,136 | **12,916** | **-220 B (-1.6748%)** |
| `-S` instruction lines | 5,242 | **5,237** | -5 |
| `-S` text characters | 229,107 | **229,069** | -38 |
| vs armcc 13,920 B | - | **0.92787x (RATIO 9279)** | 1,004 B below armcc |

- **Admission bar**: 220 B saved >= the frozen 200 B bar (20 B to spare);
  shipped opt-in and off by default.
- Per-unit code bytes match section 3 exactly: 8 units shrink (-220 B total),
  87 units keep their code bytes (`stm32f4xx_hal_gpio.c` changes text only),
  and **no unit grows** in code bytes.
- The same 9 units change text, with per-unit character counts and sha256
  pins matching section 3; the other 86 units are byte-identical in text and
  code.
- Line-level shape (ON vs OFF): R1 12 `MOV` inserts / 86 sites; R2 7
  (`AND->LSLS` 7 / `CMP` deleted 7 / `BEQ/BNE->BMI/BPL` 7); R3 3; R4 3
  (`BL`/`POP` deleted 3 each); R5 4 pairs / 3 pool words. Function sets and
  existing label sets are unchanged across all 95 units; the only new labels
  are `.Llit_s199_*`.
- **Instruction-line note**: the 12 inserted R1 `MOV` rows add one `-S`
  instruction line each to `stm32f4xx_hal_dma_ex.c`,
  `stm32f4xx_hal_gpio.c` and `stm32f4xx_hal_rcc.c`, but none of these units
  grows in code bytes; the total drops 5,242 -> 5,237 (-5), satisfying
  section 2 ("ON instruction count must not exceed OFF; no unit code bytes
  grow").
- The implementation is the section 4 plan (single pass, five rules,
  config/cropping wiring, `test-slimarm` added to `test`); no assembler
  changes.

## 6. Gates and regression (backfilled after implementation)

- **Build**: `make arkcc.exe` succeeds with 0 compiler warnings from the new
  S199 code (no new warnings across the build).
- **New test `tests/run_slimarm_tests.py`** (wired as `test-slimarm` and added
  to the `test` list in `Makefile`): every check passes with 3 explicit skips
  (reasons recorded):
  1. R2 natural-C positive: the frozen pipeline folds `AND+CMP+Bcc` in an
     earlier pass, so natural C cannot leave `AND; CMP; Bcc` for S199; only the
     7 corpus hits (with an intervening `MOV`, in `stm32f4xx_hal_dma.c` and
     `stm32f4xx_ll_utils.c`) reach R2 and are pinned in the shape checks;
  2. R2 `rD`-live / flags-live guard negatives: natural C only exposes these
     shapes folded earlier or inside IT blocks; covered by the intervening-write
     negative fixture and the implementation guards;
  3. R5 non-`.word` TU-tail negative: every natural C TU with a `MOVW/MOVT`
     pair also ends with a `.word` literal-pool entry, so the guard cannot be
     isolated through a C fixture; the implementation keeps the guard and all
     4 corpus pairs satisfy it.
- Test coverage (all pass): OFF IS OFF (95-unit pins 5,242 / 13,136 / 229,107
  and byte-identical `-S`/`-c`); ON totals (5,237 / 12,916 / 229,069); 200 B bar
  (-220 B, 20 B margin); armcc ratio 0.92787x (1,004 B below); 8-unit code byte
  pins and no growth; 9-unit text pins (bytes + sha256) and 86 other units
  byte-identical; `stm32f4xx_hal_gpio.c` text-only change; function and
  existing label sets unchanged, only `.Llit_s199_*` added; three R1 units add
  one instruction row each with no code-byte growth, total -5; line-level shape
  classification and tallies (`r1_ins=12 r1_site=86 r2_br=7 r2_fold=7 r3=3 r4=3
  r4_del=3 r5_lit=3 r5_pair=4`) match the pins; R1/R3/R4 positive and negative
  fixtures, R5 positive and `.arkdata` negative, R2 negative all run identically
  in both arms (return value, 512-byte SRAM snapshot, sp); cropped build
  (`-DARKCC_FEATURE_OPT_SLIMARM=0`) refuses `-fopt-slimarm` by name with
  `C3900U`, still accepts `-fno-opt-slimarm`, and its no-flag `-S`/`-c` output
  is byte-identical to the full build.
- **Full `make test`**: exit code 0; all 130 Python test scripts (including the
  new `run_slimarm_tests.py`) and every Makefile target pass with no existing
  pin broken.
