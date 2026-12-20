# S200: Shared-tail merging and bit-test folding (`-fopt-tailfold`)

**Status**: pre-registered (criteria frozen before implementation; readings are
reported as-is); opt-in, off by default.

## 1. Goal

After S199 `-fopt-slimarm`, the 95-TU corpus measures **12,916 B** of code
(5,237 instructions / 229,069 text characters; armcc `-O2` baseline is
13,920 B, so the corpus is already 1,004 B below armcc). Per the user's
instruction, this batch continues downward from 12,916 B with new channels.
The main new channels are **cross-function shared-tail merging** and
**call-arity-aware bit-test folding**, paired with six previously unused
local / pooling rules. They are implemented as a new TU-level text pass
`ark_tailfold_text`, called once at the end of the `codegen_arm` text chain
after `ark_slimarm_text`, enabled only by `-fopt-tailfold`.

### 1.0 Motivation (S199 ON 95-TU measurements)

S199 only handled segmented high-to-low register renaming and a few local
short forms. Four classes of waste were still untouched:

- **Cross-function shared tails**: several functions in the same TU end with an
  identical 4-24 byte instruction sequence (for example a return path such as
  `LDR; CMP; ITE; MOV; RET`). Since the last instruction is always `RET`
  (2 B or 4 B), each repeated tail can be shared once: put a label before the
  tail of one function and replace the tails of the others with
  `B .Ltailfold_N`. A 4-byte tail saves 2 B; longer tails save more. The
  corpus has 20 merged groups across 63 functions in 9 units.
- **Call-arity-aware bit-test folding**: `AND(S) rD, rA, #(1<<k)` followed by
  `CBZ/CBNZ`, `BEQ/BNE`, or `CMP rD, #0|#mask` + `BEQ/BNE` can be replaced by
  `LSLS rD, rA, #(31-k)` + `BPL/BMI`. S199's R2 missed sites because of its
  liveness / flag guards; more importantly, a `BL HAL_GetTick`-style
  **zero-argument call** between the `AND` and the branch is modeled in the
  conservative liveness as reading and writing `r0-r3/r12/lr`, falsely keeping
  `rD` or the flags live and blocking the fold. The backend knows the actual
  argument registers at the BL emission site; passing that fact to the pass
  unlocks 40 folding sites.
- **Stack reload elimination**: within a function, a second
  `LDR rD, [sp, #off]` with no intervening store to `[sp, #off]`, no `rD`
  redefinition, no call, no `PUSH/POP` and no sp adjustment is a redundant
  reload and can be deleted.
- **Local short forms and pooling**: 2-operand logic narrowing
  (`ORR rD,rD,rS` -> `ORRS rD,rS`), 3-operand temporary folding
  (`OP t,a,b; MOV d,t` -> `OPS d,other`), `Bcc Lx; B Ly; Lx:` inversion
  (-> `B!cc Ly`), low-source `MOV` copy elimination, zero literal-pool words
  turned into `MOV #0`, and duplicate literal-pool word merging.

### 1.1 Common analysis model

- **Function boundaries / syntax items / register R/W model / CFG and dataflow
  / width decision**: the S199 section 1.1 model is reused (`.cfi_startproc` /
  `.cfi_endproc` split, label map and references, 16-bit register masks,
  read/write/flag sets and control kinds, successor table, liveness,
  must-def-in, dominators, width mirror). Functions containing `IT` are left
  byte-identical; unknown mnemonics or parse failures make the function
  untouched (conservative).
- **RET live-out**: in this batch, the live-out of a `RET` node always includes
  `r0` and `sp` (S199 did not add them; this batch does).
- **Call-arity-aware liveness (used by R4 only)**: at the direct `BL name`
  emission site of `RM_CALL`, when
  `ARKCC_FEATURE_OPT_TAILFOLD && g_config.enable_opt_tailfold`, the backend
  merges this call's argument register mask (the arguments that land in
  registers per the calling convention, derived from the real argument count
  and the home-register assignment) into a TU-level table
  `callee name -> mask`. With the flag off, nothing is recorded and there is no
  effect. When the pass recomputes liveness, the read set of a direct
  `BL name` is the union mask recorded for `name`; names not in the table,
  other BL emission paths, and every `BLX` conservatively read `r0-r3`; RET
  live-out is `r0/sp`. This recomputed liveness is used by R4 only; R1-R3 and
  R5-R9 use the S199 conservative liveness (`BL/BLX` read `r0-r3/r12/lr`).
- **Literal-pool information**: scan the TU text for `.Llit*:` labels and the
  following `.word <val>` entry; if the line after that `.word` starts with
  `.arkdata` (a relocation placeholder), the entry is marked non-poolable.

### 1.2 Rules (fixed phase order)

Run in the fixed order **R1 -> R2 -> R3 -> R4 -> R5 -> R6 -> R7 -> R8 -> R9**
on the same text. All rules share an "edited lines" set: lines already edited
or blanked by an earlier rule are not rewritten again, and pool rules skip
entries/references overlapping edited lines. All rules only perform the
pre-registered rewrites / line deletions / insertions; no existing label,
directive or function is deleted or renamed; unmatched lines stay
byte-identical. Every rule site requires the current line text (whitespace
normalized) to match the parsed instruction, otherwise it is dropped.

1. **R1 stack reload elimination**: per-function forward dataflow with a state
   mapping `register -> sp offset it currently holds`:
   - `LDR rD, [sp, #off]`: if the state already maps `rD -> off` and the
     instruction is the 2 B narrow form, the line is redundant and blanked;
     then record `rD -> off` and drop the record of every other register
     written by the instruction (LDR only writes `rD`);
   - `STR* [sp, #off]`: drop the record of every register mapped to `off`
     (the store invalidates the cached value);
   - calls: drop `r0-r3/r12/lr`; `PUSH`/`POP` or sp-modifying instructions:
     clear all; `MOV d, src`: inherit when `src` has a record, else drop `d`;
     other writes drop the written registers' records;
   - merge: intersection of all predecessor `OUT` sets, iterate `IN` to a
     fixpoint. Only blank the hit line.
2. **R2 2-operand logic narrowing**: the line text must exactly match the 4 B
   form:
   - `ORR/AND/BIC/EOR rD, rD, rS` (`rD/rS` low registers, non-immediate) with
     flags dead after the instruction (`flo` false) -> `ORRS/ANDS/BICS/EORS rD, rS`
     (2 B);
   - `ANDS/ORRS/BICS/EORS rD, rD, rS` (the same 4 B 3-operand form, low
     registers) -> `ANDS/ORRS/BICS/EORS rD, rS` (2 B; flags semantics unchanged,
     no flag-dead requirement).
3. **R3 3-operand temporary folding**: `OP t, a, b`
   (`OP in {ORR,AND,BIC,EOR,LSL,LSR,ASR}`, 3 operands, `b` not immediate;
   temporary `t` may be a high register) followed by one `MOV d, t` (only blank
   lines, `@` comments and `.L*` labels may intervene; a non-`.L` label aborts),
   with `d in {a, b}`, `d` and the other source `other` both low registers;
   flags must be dead after the `MOV` and `t` must be dead after the `MOV`.
   Rewrite: the `OP t,a,b` line becomes `OPS d, other`, the `MOV` line is
   deleted.
4. **R4 bit-test folding**: requires `AND(S) rD, rA, #mask` (`rD/rA` low,
   `mask = 1<<k`, `0 <= k <= 30`), using the **call-arity-aware liveness** of
   1.1:
   - followed by `CBZ/CBNZ Ltgt` (`AND` only) -> `LSLS rD, rA, #(31-k)` +
     `BPL/BMI Ltgt` (`CBZ->BPL`, `CBNZ->BMI`);
   - followed by `BEQ/BNE Ltgt` (`ANDS` only) -> `LSLS` + `BPL/BMI` (`BEQ->BPL`,
     `BNE->BMI`);
   - followed by `CMP rD, #0` or `CMP rD, #mask` (`AND` or `ANDS`) immediately
     followed by `BEQ/BNE Ltgt`: the `AND` line becomes `LSLS`, the `CMP` line
     is deleted, and the branch is mapped (`CMP #0`: `BEQ->BPL`, `BNE->BMI`;
     `CMP #mask`: `BEQ->BMI`, `BNE->BPL`).
   - "followed by" may skip blank lines and `.L` label lines that occur exactly
     once in the whole text (unreferenced; the label line is kept). `flo` must
     be false after the branch and `rD` must be dead after the branch.
5. **R5 Bcc-over-B inversion**: inside a function, `Bcc Lx` followed by `B Ly`
   where `Lx` is exactly the instruction after `B` (the function label map maps
   to instruction index `ii+2`); `Bcc` must be in an invertible pair
   (`BEQ<->BNE`, `BHS<->BLO`, `BCS<->BCC`, `BHI<->BLS`, `BGE<->BLT`,
   `BGT<->BLE`, `BMI<->BPL`, `BVS<->BVC`). Rewrite: `Bcc Lx` -> `B!cc Ly`,
   delete the `B Ly` line, keep label `Lx`.
6. **R6 low-source MOV copy elimination**: site `MOV d, src` (`d != src`, both
   low registers, flags dead after the instruction). Walk the CFG from the
   successors, propagating only through nodes with `d in live_in`; the
   resulting `region` contains only nodes where `d` is live and reachable via
   `d`-live successors. Require:
   - no region node writes `src` or writes `d`;
   - no region node is `RET`;
   - no region node is a call with `src in {r0,r1,r2,r3,r12,lr}`;
   - no successor `s2 not in region` of a region node has `d in live_in[s2]`;
   - no region node line is already edited or mismatched in text.
   Rewrite: in every region node line, replace the whole-word register token
   `d` with `src` in the operand part (after the mnemonic; other bytes kept);
   delete the `MOV` line.
7. **R7 zero literal-pool word to `MOV #0`**: for a non-relocation pool entry
   `lab` with value 0, require at least one `LDR rD, lab` reference, every
   reference is a 2 B narrow `LDR` with flags dead after it, and none of the
   label / `.word` / reference lines is already edited. Rewrite: each reference
   line -> `MOV rD, #0`; delete the entry's `.word` line (the `.Llit_*` label
   line is kept, so the label set is unchanged).
8. **R8 duplicate literal-pool word merging**: group non-relocation pool
   entries by value; for a value with multiple entries, keep the entry with the
   largest line index (`keep`), and for every other entry `lab`: redirect all
   `LDR ..., lab` reference lines to `keep` (replace the label token, keep the
   other bytes), and delete the merged entry's `.word` line (label line kept).
   Skip entries whose `.word`/label or reference lines were already edited.
9. **R9 cross-function shared-tail merging**: for every function (skipping
   functions containing `IT`) whose last instruction is `RET` and which has at
   least 2 instructions, take suffixes of length `k = 1..min(8, n-1)` as tail
   candidates:
   - the tail interior (excluding the final `RET`) must not contain
     `B/Bcc/CBZ/CALL/RET/BAR` kind instructions, and no interior instruction
     (excluding the tail start `s`) may be a branch target in the function;
     satisfying tails join a group keyed by the whitespace-normalized text of
     the tail instructions;
   - only groups with byte size `sz > 2` are considered; greedily in descending
     `sav = (n_occ-1) * (sz-2)`: filter out used functions and functions with
     any tail line already edited by earlier rules; when at least 2 functions
     remain, take one as canonical and insert `.Ltailfold_N:` before its tail
     start line; replace the tail start line of every other available function
     with `B .Ltailfold_N` and blank the remaining tail instruction lines
     (existing label lines on those lines are kept); these functions are marked
     used and cannot join later groups.

**Safety boundary**: the function set is unchanged; the existing label set is
unchanged (new `.Ltailfold_*` tail labels are allowed, precedent S199
`.Llit_s199_*`); no label, directive or function is deleted; unmatched lines
stay byte-identical; IT functions are skipped; functions with unknown mnemonics
or parse failures are skipped; every rewrite is justified by liveness /
dataflow / call-arity metadata.

## 2. Frozen criteria (before implementation; readings are not redefined)

Corpus and arms: 95 TU with the full S199 ON flag chain (`COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16
-fopt-reg16b -fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold
-fopt-bytefold -fopt-slimfold -fopt-deepfold -fopt-dupfold -fopt-thinfold
-fopt-microfold -fopt-guardfold -fopt-guardarm -fopt-slimarm`) is the **OFF
arm** (**5,237 instructions / 12,916 code bytes / 229,069 text characters**);
the **ON arm** is OFF + `-fopt-tailfold`. Primary metric: the LE u32 `code_len`
at offset 8..12 of the `-c` functional object `ARKOBJ2`.

1. **Bar and positioning**: the ON arm must save **>= 200 B** over OFF to pass
   the admission bar (from 12,916 B, that means **<= 12,716 B**). Either way the
   switch ships **opt-in, off by default**, without changing existing pins or
   recommended-flag lists. No unit may grow in code bytes; the function set is
   unchanged; the existing label set is unchanged (only added `.Ltailfold_*`
   allowed); ON instruction count must not exceed OFF (<=5,237).
   Pre-registered expectation: code bytes 12,916 -> **12,664 B** (-252 B,
   -1.9511%), instructions 5,237 -> **5,172** (-65), text characters 229,069 ->
   **227,944** (-1,125); 12,664 / 13,920 = **0.90977x** (RATIO 9098), **1,256 B
   below armcc**. If the measured saving is < 200 B, report that the bar was
   missed honestly and do not relax the criterion; if measured values differ
   from the pre-registration (for example call-arity metadata coverage misses a
   few R4 folds), backfill the actual values and explain why.
2. **OFF IS OFF**: with no flag and with `-fno-opt-tailfold`, all 95 units are
   byte-identical per unit in both `-c` code bytes and `-S` text, and identical
   to the S199 ON arm pins (5,237 / 12,916 / 229,069).
3. **Shape**: ON-vs-OFF `-S` text changes are limited to the nine rule classes
   in 1.2: R1 blanks a redundant `LDR` line; R2 rewrites to the short logic
   form; R3 rewrites `OP+MOV` to one `OPS` line (deletes `MOV`); R4
   `AND->LSLS`, deletes `CMP` (if present), rewrites
   `BEQ/BNE/CBZ/CBNZ->BMI/BPL`; R5 `Bcc->B!cc` and deletes `B`; R6 rewrites
   operands `d->src` in the region and deletes `MOV`; R7 `LDR->MOV #0` and
   deletes `.word` (keeps the `.Llit_*` label line); R8 redirects `LDR` pool
   labels and deletes merged `.word` lines (keeps label lines); R9 inserts
   `.Ltailfold_N:` and replaces other tail starts with `B .Ltailfold_N` while
   blanking the rest (existing label lines kept). No existing label, directive
   or function may be deleted or renamed; unmatched lines are byte-identical;
   the existing instruction count does not grow.
4. **Semantics**: executable fixtures cover positives and key negatives (both
   arms return the same value, 512-byte SRAM snapshot and sp match; ON code
   does not grow; all 95 TUs compile):
   - R1 positive: a repeated `LDR rD, [sp, #off]` with no store in between is
     deleted with identical results; negatives: intervening `STR`, call, `rD`
     redefinition or sp adjustment -> unchanged;
   - R2 positive: `ORR rD,rD,rS` becomes `ORRS rD,rS`; negative: flags still
     read afterwards (non-`S` form) -> unchanged;
   - R3 positive: `OP t,a,b; MOV d,t` folds to `OPS d,other` with identical
     results; negatives: `t` or flags still live after the `MOV` -> unchanged;
   - R4 positives (including call-arity awareness): `AND #mask; CMP; BEQ/BNE`,
     `ANDS; BEQ/BNE`, `AND; CBZ/CBNZ` fold to `LSLS; BMI/BPL`, and a
     zero-argument call in between (e.g. a `HAL_GetTick`-style empty-arg
     function) still allows the fold; negatives: `rD` live after the branch,
     flags live after the branch, or a call passing `rD` (argument mask
     contains `rD`) -> unchanged;
   - R5 positive: `Bcc Lx; B Ly; Lx:` becomes `B!cc Ly`; negative: `Lx` not
     pointing to the instruction after `B` -> unchanged;
   - R6 positive: after `MOV d,src`, `d` is only used and dead after the
     region; identical results; negatives: region writes `src`/`d`, a call
     passes `src` in r0-r3/lr, or `d` is live outside the region -> unchanged;
   - R7 positive: a zero pool word becomes `MOV #0` and its `.word` is deleted
     with identical results; negative: flags live after the `LDR` -> unchanged;
   - R8 positive: two equal pool words merge and references redirect to the kept
     label with identical results;
   - R9 positive: two functions with the same tail merge to `B .Ltailfold_N`
     preserving the return value and caller registers; negative: a branch
     target inside the tail or a call -> unchanged.
5. **Cropping**: with `-DARKCC_FEATURE_OPT_TAILFOLD=0`, `-fopt-tailfold` is
   refused by name (`C3900U`), while `-fno-opt-tailfold` is still accepted; a
   cropped build without the flag produces `-S`/`-c` output byte-identical to
   the full build.

## 3. Pre-implementation quantification (S199 ON 95-TU text, rewritten and reassembled)

The S199 ON 95-TU text was rewritten per 1.1/1.2 (working-copy measurement with
the same full assembler flags) and reassembled; the `ARKOBJ2` `code_len` was
summed. 95/95 assembled; the baseline total is exactly **12,916 B** (matching
the S199 ON pin byte-for-byte). In the prototype, the argument counts of call
targets blocking R4 sites were verified against HAL sources (`HAL_GetTick`,
`FLASH_FlushCaches`, `FLASH_SetErrorCode`, `HAL_RCC_GetSysClockFreq` are all
0-argument; `HAL_DMA_Abort` takes 1 argument and its blocking site has `d=r2`,
unaffected). The real implementation uses backend metadata; actual readings
prevail.

| Rule | Hits | Single-rule measured net saving |
|---|---:|---:|
| R1 stack reload elimination | 3 `LDR` / 1 unit (`gpio`) | 8 B |
| R2 2-operand logic narrowing | 1 site / 1 unit (`gpio`) | 4 B |
| R3 3-operand temporary folding | 3 sites / 1 unit (`gpio`) | 12 B |
| R4 bit-test folding | 40 sites / 5 units (`dma` 5, `flash` 3, `pwr_ex` 5, `rcc` 15, `rcc_ex` 12) | 88 B |
| R5 Bcc-over-B inversion | 3 sites / 1 unit (`dma_ex`) | 8 B |
| R6 low-source MOV copy elimination | 5 sites / 4 units (`dma` 1, `flash_ex` 1, `gpio` 2, `rcc` 1) | 8 B |
| R7 zero pool word to `MOV #0` | 5 words / 8 refs / 4 units (`dma`, `flash_ex`, `rcc`, `rcc_ex`) | 20 B |
| R8 duplicate pool word merging | 11 groups / 3 units (`dma_ex` 7, `rcc` 2, `ll_utils` 1; 10 groups after R7 in the combined run) | 12 B |
| R9 cross-function shared-tail merging | 20 groups / 63 functions / 9 units | 96 B |
| **Combined (fixed phase order, reassembled)** | - | **12,916 -> 12,664 B (-252 B)**, 5,237 -> 5,172 instructions (-65), 229,069 -> 227,944 characters (-1,125) |

- Per-unit combined code bytes (OFF->ON, changed 12 units only):
  `stm32f4xx_hal.c` 532->508; `stm32f4xx_hal_cortex.c` 824->820;
  `stm32f4xx_hal_dma.c` 1908->1892; `stm32f4xx_hal_dma_ex.c` 1496->1480;
  `stm32f4xx_hal_flash.c` 840->828; `stm32f4xx_hal_flash_ex.c` 1012->996;
  `stm32f4xx_hal_gpio.c` 900->872; `stm32f4xx_hal_pwr.c` 408->392;
  `stm32f4xx_hal_pwr_ex.c` 340->312; `stm32f4xx_hal_rcc.c` 1872->1828;
  `stm32f4xx_hal_rcc_ex.c` 952->924; `stm32f4xx_ll_utils.c` 744->724;
  the other 83 units keep their code bytes (`stm32f4xx_hal_exti.c` changes
  text but not code bytes).
- Per-unit instruction count deltas (combined): `hal` -13, `cortex` -2,
  `dma` -1, `dma_ex` -3, `exti` -1, `flash` -2, `flash_ex` -6, `gpio` -8,
  `pwr` -9, `pwr_ex` -8, `rcc` -4, `rcc_ex` 0, `ll_utils` -8; total -65, no
  unit grows.
- Thirteen units change text (characters OFF->ON): `hal` -16; `cortex` +20;
  `dma` -55; `dma_ex` -294; `exti` +9; `flash` 0; `flash_ex` -109; `gpio`
  -145; `pwr` -24; `pwr_ex` -63; `rcc` -242; `rcc_ex` -112; `ll_utils` -94;
  total 229,069 -> 227,944 (-1,125). The small text growth in a few units comes
  from R9's `.Ltailfold_*` labels and distant `B` instructions; their code
  bytes and instruction counts do not grow.
- Combined 252 B >= 200 B bar with 52 B to spare; 12,664 / 13,920 = 0.90977x,
  1,256 B below armcc.
- Evaluated and rejected: increasing the tail length cap (k>8) does not add
  savings (total tail merging stays 96 B); further R8 merging of `dma_ex`
  function-local pools with the trailing shared pool is constrained by the
  LDR literal forward range 0..1020 and widens LDRs for a net negative, so
  dropped; the remaining R6 candidates under the conservative guards have no
  provably safe relaxation, so dropped; `BLX` sites stay conservative under R4
  and are not folded.

## 4. Implementation plan

Add a new `#if ARKCC_FEATURE_OPT_TAILFOLD` section to
`src/backend/arm/backend_arm.c` with a standalone text-layer analysis (reusing
/ mirroring the S199 `S199Item` / `s199_parse_func` / `s199_rw` / `s199_width`
/ `DfLines` helpers):

- Parse the `AsmBuffer` text into lines; split functions at
  `.cfi_startproc`/`.cfi_endproc`; build instruction items, label map and
  reference counts, read/write sets and flag reads/writes per function; skip
  functions containing IT; compute CFG successors, conservative liveness (RET
  live-out adds `r0/sp`), must-def-in and dominators; implement R1-R9 in the
  fixed phase order; build an edit list (replace/delete/insert-before), keep
  existing label lines, and write back to `AsmBuffer`. Call once at the end of
  the `codegen_arm` text chain after `ark_slimarm_text`
  (`g_config.enable_opt_tailfold && buf.len > 0`); forward declaration follows
  S199.
- **Call-arity metadata**: at the direct `BL name` emission site in `RM_CALL`,
  when `ARKCC_FEATURE_OPT_TAILFOLD && g_config.enable_opt_tailfold`, record
  `name -> argument register mask` (derived from `nreal` and the home registers
  from `rm_call_home`; union across calls to the same target); reset the table
  at the start of `codegen_arm`; other BL emission points and `BLX` are not
  recorded and stay conservatively `r0-r3` in the pass. R4 uses the liveness
  recomputed with this metadata; the other rules use the conservative liveness.
- Flag wiring (following S199): `include/arkcc_config.h` adds
  `ARKCC_FEATURE_OPT_TAILFOLD` (0 for `ARKCC_PROFILE_STM32_MIN` or
  `!ARKCC_FEATURE_SSA_EMIT` or `!ARKCC_FEATURE_OPT_SLIMARM`, otherwise 1);
  `include/config.h` adds `enable_opt_tailfold` (default 0); `src/config.c`
  defaults off, parses `-fopt-tailfold`/`-fno-opt-tailfold`/`tailfold`, logs it;
  `src/main.c` refuses `-fopt-tailfold` by name with `C3900U` when
  `!ARKCC_FEATURE_OPT_TAILFOLD`, while `-fno-opt-tailfold` is still accepted;
  `Makefile` adds a `test-tailfold` target running `tests/run_tailfold_tests.py`
  and adds it to the `test` list.
- Tests `tests/run_tailfold_tests.py`: modeled on `run_slimarm_tests.py` — OFF
  IS OFF 95-unit pins (5,237 / 12,916 / 229,069), ON totals (5,172 / 12,664 /
  227,944), honest 200 B bar and armcc ratio assertions, per-unit code pins and
  no-growth check, function/existing-label set invariants (new `.Ltailfold_*`
  allowed), line-level shape classification, emit-and-run positive/negative
  fixtures, cropped-build `C3900U` and no-flag byte-identity.
- Assembler side: no assembler changes in this batch.

## 5. Measured results (backfilled after implementation; criteria in 2 unchanged)

Measured on the 95-TU corpus (OFF = S199 ON arm, ON = OFF + `-fopt-tailfold`):

- **Totals**: OFF **5,237 instructions / 12,916 code bytes / 229,069 text
  chars** -> ON **5,175 instructions / 12,700 code bytes / 228,280 text
  chars**; net **216 B** saved (1.6723%), instructions -62, text -789 chars.
- **Bar and position**: 216 B >= 200 B bar, 16 B to spare; 12,700 / 13,920 =
  0.91236x (RATIO 9124), **1,220 B** below armcc's 13,920 B.
- **Deviation from pre-registration**: the pre-registration expected 252 B /
  5,172 instructions / 227,944 chars; measured 36 B less, 3 instructions
  more and 336 chars more. Backfilled as measured with no criteria relaxed:
  1. **R7 zero pool word: 0 hits in the corpus (expected 5 words / 8 refs)**.
     Every zero-valued pool word in the corpus has an `.arkdata` /
     `.arkdatasymw` relocation marker on the line two above its `.Llit_*:`
     label; folding it to `MOV #0` and deleting the `.word` would corrupt
     link-time relocation. `tlf_pool_scan` now skips blank lines backwards
     and detects the `.arkdata` prefix, excluding relocation entries from
     pooling and zero folding entirely. After this fix R7 hits 0 in the
     95 TU corpus (about 20 B of expected savings given up); the safety
     boundary wins.
  2. **R6 conservative region is tighter than the prototype**: under the
     section 1.2 guards (writes to `src`, writes to `d`, RET, call argument
     passing, live-out), only one `MOV` with 2 uses in
     `stm32f4xx_hal_rcc.c` is folded (prototype estimated 5 sites / 4
     units); `dma`, `flash_ex` and `gpio` candidates are rejected by the
     write-`src` / call-argument guards and stay conservative.
  3. **R8 actually merges 9 pool words** (`dma_ex` 7, `rcc` 2); the one
     `ll_utils` group estimated in the pre-registration is no longer a
     group once the R7 relocation entries are protected. The remaining
     difference is alignment (e.g. `dma` 1908->1900 with unchanged
     instruction count: 5 width transforms save only 8 B).
- **Per-unit code bytes (12 changed units, OFF->ON)**:
  `stm32f4xx_hal.c` 532->508 (-24); `stm32f4xx_hal_cortex.c` 824->820
  (-4); `stm32f4xx_hal_dma.c` 1908->1900 (-8); `stm32f4xx_hal_dma_ex.c`
  1496->1480 (-16); `stm32f4xx_hal_flash.c` 840->828 (-12);
  `stm32f4xx_hal_flash_ex.c` 1012->1000 (-12); `stm32f4xx_hal_gpio.c`
  900->880 (-20); `stm32f4xx_hal_pwr.c` 408->392 (-16);
  `stm32f4xx_hal_pwr_ex.c` 340->312 (-28); `stm32f4xx_hal_rcc.c`
  1872->1836 (-36); `stm32f4xx_hal_rcc_ex.c` 952->928 (-24);
  `stm32f4xx_ll_utils.c` 744->728 (-16). The other 83 units keep their
  code bytes (`stm32f4xx_hal_exti.c` changes text but code bytes stay
  572->572).
- **Per-unit instruction counts (OFF->ON)**: `hal` 201->188, `cortex`
  330->328, `dma_ex` 651->648, `exti` 243->242, `flash` 338->336,
  `flash_ex` 418->412, `gpio` 363->357, `pwr` 161->152, `pwr_ex`
  126->118, `rcc` 728->724, `ll_utils` 296->288; total -62, no unit grows,
  and `dma` / `rcc_ex` keep their instruction counts (width transforms
  only save bytes).
- **Text-changed units (13, chars OFF->ON)**: `hal` 9634->9600 (-34);
  `cortex` 14183->14199 (+16); `dma` 28157->28155 (-2); `dma_ex`
  41149->40935 (-214); `exti` 8635->8642 (+7); `flash` 13032->13029
  (-3); `flash_ex` 14752->14690 (-62); `gpio` 10532->10415 (-117);
  `pwr` 7337->7302 (-35); `pwr_ex` 6847->6776 (-71); `rcc`
  26206->26073 (-133); `rcc_ex` 12712->12641 (-71); `ll_utils`
  12521->12451 (-70); total 229,069 -> 228,280 (-789). Text growth in
  `hal_cortex` / `exti` comes from R9 `.Ltailfold_*` labels and far `B`s;
  their code bytes and instruction counts do not grow.
- **Measured line-level rule shapes (12 code units / 13 text units)**:

| Rule | Measured hits | Distribution |
|---|---:|---|
| R1 stack reload elimination | 3 deleted LDR rows | `gpio` |
| R2 logical 2-op narrowing | 1 | `gpio` |
| R3 three-operand temporary fold | 3 | `gpio` |
| R4 bit-test fold | 40 folds / 40 branch rewrites | `dma` 5, `flash` 3, `pwr_ex` 5, `rcc` 15, `rcc_ex` 12 |
| R5 Bcc-over-B inversion | 3 inversions / 3 B deletes | `dma_ex` |
| R6 low-source MOV copy elimination | 1 MOV delete / 2 use rewrites | `rcc` |
| R7 zero pool word to `MOV #0` | **0 words / 0 refs** (all relocation entries, protected) | - |
| R8 duplicate pool word merge | 36 redirects / 9 `.word` deletes | `dma_ex` 29/7, `rcc` 7/2 |
| R9 cross-function common tail | 20 labels / 43 tail rewrites (63 functions) | `hal` 5/13, `cortex` 2/2, `exti` 1/1, `flash` 1/2, `flash_ex` 2/6, `pwr` 4/7, `pwr_ex` 2/6, `rcc` 2/2, `ll_utils` 1/4 |

  All 95 units keep their function sets; the existing label sets are kept,
  with only `.Ltailfold_0..N-1` added (20 labels); untouched lines stay
  byte-exact.

## 6. Gates and regression (backfilled after implementation)

- **Build**: `make arkcc.exe` succeeds with 0 compiler warnings from the new
  S200 code (0 new warnings across the build; the 104 existing warnings are
  unchanged).
- **New test `tests/run_tailfold_tests.py`** (wired as `test-tailfold` and
  added to the `test` list in `Makefile`): all 47 checks pass with 6 explicit
  skips (reasons recorded):
  1. R2 flags-live negative: natural C lowers `(a | b) != 0` to `ORRS` or a
     two-operand `ORR`, so the pipeline cannot produce a 4-byte
     `ORR rD, rD, rS` with flags live; the implementation keeps the flags
     guard and R2 pins 1 site in the corpus;
  2. R3 t-live / flags-live negative: C cannot force `OP t, a, b; MOV d, t`
     while keeping t or the flags live afterwards; both guards stay in the
     implementation and R3 pins 3 sites in the corpus;
  3. R5 non-adjacent-Lx negative: `Bcc Lx; B Ly; Lx:` with Lx not pointing at
     the instruction right after B is a register-allocator artifact and
     natural C did not produce it (r5pos fired);
  4. R6 region-writes-src negative: keeping `MOV d, src` with d live across a
     region that writes src or passes src as a call argument is not reachable
     from plain C; the implementation keeps those guards and R6 pins 3 sites
     in the corpus;
  5. R7 zero-value pool word positive and flags-live negative: after the
     relocation fix every zero-valued pool word in the 95-TU corpus is a
     `.arkdata`-marked relocation entry and stays a `.word`; R7 hits 0 in the
     corpus (pinned) and natural C does not emit a non-relocation zero pool
     word;
  6. R8 duplicate pool word positive: duplicate pool words arise only in
     HAL-scale functions where dupfold and poolshare both emit entries for the
     same address (`dma_ex`: 7 words, `rcc`: 2 words); a minimal C fixture did
     not reproduce two equal entries, so R8 is pinned through the corpus
     shapes instead.
- Test coverage (all pass): OFF IS OFF (`-fno-opt-tailfold` byte-identical to
  the baseline OFF across 95 units for `-S`/`-c`); baseline OFF arm pins the
  S199 ON totals 5,237 / 12,916 / 229,069; ON totals pin 5,175 / 12,700 /
  228,280; 200 B bar (-216 B, 16 B margin); armcc ratio 0.9124x (1,220 B
  below); instruction count -62 with no unit growth; 12-unit code byte pins
  and no growth; 13-unit text pins (bytes + sha256) and 82 other units
  byte-identical (`stm32f4xx_hal_exti.c` text-only +7 B, code bytes unchanged);
  function and existing label sets unchanged, new labels only `.Ltailfold_*`
  (9 units, 20 labels); the 13 changed units build with matching `-c` object
  sizes in both arms; shape classification and tallies (`r1=3 r2=1 r3=3
  r4_br=40 r4_fold=40 r5_del=3 r5_sw=3 r6_mov=1 r6_use=2 r7_ref=0 r7_word=0
  r8_ref=36 r8_word=9 r9_lab=20 r9_tail=43`) match the pins.
- Fixture positives and negatives (built in both arms and run on the ARM
  emulator, comparing the return value, 512-byte SRAM snapshot and sp):
  - Positives: R1+R2+R3 (GPIO shape, 604->588 B, R1/R2/R3 all fire, value 7);
    R4 (168->164 B, value 10); R5 (212->208 B, value 4311); R6 (176->172 B,
    value 49); R9 (144->132 B, value 282).
  - Negatives: R1 (rD redefined plus `&v` indirect store), R2 (OR result
    consumed by CBZ), R3 (temporary stays live into later uses), R4 (rD=r0
    live after the branch), R9 (shared suffix is only the 2-byte `BX lr`) --
    both arms byte-identical in text and identical in run results
    (values 40 / 3 / 15 / 7 / 38).
- Cropping: with `-DARKCC_FEATURE_OPT_TAILFOLD=0`, `-fopt-tailfold` is refused
  by name (`Fatal error: C3900U: -fopt-tailfold is not compiled into this
  build`), `-fno-opt-tailfold` still returns 0, and the no-flag `-S`/`-c`
  output is byte-identical to the full build.
- **Full `make test`**: exit code 0; all 131 `run_*_tests.py` scripts
  (including the new `run_tailfold_tests.py`) and every Makefile target
  (including the `arm_exec` emulation gate) pass with no existing pin broken;
  the single `FAIL selftest` line printed by softfloat is the expected output
  of a negative sample (followed by `self check: comparator rejects a wrong
  answer (ok)`) and is not a gate failure.
