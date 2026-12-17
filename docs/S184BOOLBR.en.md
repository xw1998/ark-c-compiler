# S184: boolean materialization fused with its consumer branch (`-fopt-boolbr`)

**Status**: pre-registered (criteria frozen before implementation; readings do
not change the wording afterwards); opt-in, off by default.

## 1. Goal

After S183 `-fopt-lowtmp` the 95-TU code size is **16,544 B** (armcc `-O2`
13,920 B, still 2,624 B / 1.1885x).  At some conditionals the backend first
materializes a boolean: `ITE <C>` + two 4-byte conditional moves
`MOV<C> rd,#1` / `MOV<!C> rd,#0` (10 B), and then consumes `rd` as 0/1 via
`CMP rd,#0` + `BEQ/BNE` or `CBZ/CBNZ rd,label`.  The whole sequence is
equivalent to a direct `B<cond> label` (2 B) on the original condition `C`;
the materialization and the consumer test are redundant.

## 2. Frozen criteria (before implementation, unchanged after readings)

Corpus and arms: 95 TU, `ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp` is the **OFF arm** (the S183 ON arm: 6,155
insns / 16,544 code bytes / 247,870 text bytes); the **ON arm** is OFF +
`-fopt-boolbr`.  Primary metric: the LE u32 `code_len` at offset 8..12 of the
`-c` `ARKOBJ2` object.

1. **Threshold and placement**: ON must save **>= 200 B** over OFF in total code
   bytes to pass the threshold; whether it passes or not, following the S182/
   S183 convention this batch is delivered as **opt-in, off by default**, and
   existing test pins and the recommended list do not change.  No unit may
   grow, no instruction may be added (this pass deletes instructions:
   pre-registered expectation is 6,155 -> **6,090** insns, -65, confirmed by
   the three-arm measurement); the function set must stay the same.
2. **OFF IS OFF**: without the flag and with `-fno-opt-boolbr` the 95 units'
   `-c` code bytes and `-S` text are byte-identical unit by unit, and identical
   to the S183 ON arm (6,155 / 16,544 / 247,870); existing pins do not move.
3. **Shape**: ON may differ from OFF only in the following four changes, never
   crossing any `.L` label:
   - delete `ITE <C>` (2 B);
   - delete the two adjacent conditional moves `MOV<C> rd,#1` and
     `MOV<!C> rd,#0` (4 B each, values 1/0);
   - if the consumer is `CMP rd,#k` + `Bcc label` (k in {0,1}, Bcc in
     {BEQ,BNE}), delete that `CMP` and replace the `Bcc` line with
     `B<cond> label` derived from the original condition `C`;
   - if the consumer is `CBZ/CBNZ rd,label`, replace that line with
     `B<cond> label`.
   Between the `ITE` block and the consumer, neutral lines that do not write
   flags, do not read or write `rd`, and are not branches/calls/labels may be
   present; they are kept byte-for-byte in the original order.  Apart from the
   deletions and the one branch rewrite, every other line is byte-identical.
   Condition derivation (materialization `vc=1, vn=0`): `CMP rd,#0; BEQ` ->
   `NOT C`, `CMP rd,#0; BNE` -> `C`, `CMP rd,#1; BEQ` -> `C`, `CMP rd,#1; BNE`
   -> `NOT C`, `CBZ` -> `NOT C`, `CBNZ` -> `C` (complements: `EQ<->NE,
   LO<->HS, HI<->LS, CC<->CS, LT<->GE, GT<->LE, MI<->PL, VS<->VC`).  `rd` must
   be proven dead-live on both successors of the consumer branch (written before
   any read, or dead via return/`BX`/`BL`); otherwise the site is left alone.
4. **Semantics**: executable fixtures (`EQ/NE/LO/HI` conditions, `CMP rd,#0/#1`
   + `BEQ/BNE`, `CBZ/CBNZ`, neutral `MOV` between the ITE block and consumer,
   a live negative case where `rd` is reused after the consumer, and a label
   barrier) return the same value, leave the same 512-byte SRAM snapshot and
   the same sp in both arms; all 95 TU compile.
5. **Crop**: `-DARKCC_FEATURE_OPT_BOOLBR=0` refuses `-fopt-boolbr` by name
   (`C3900U`); without the flag the crop build writes the same `-S`/`-c` output
   as the full build, byte for byte.

## 3. Pre-implementation census (S183 ON output, exact)

The OFF arm `out.s` has **26** `ITE` blocks: **19** are followed by a branch
consumer (`CMP rd,#0` + `BEQ/BNE` or `CBZ/CBNZ rd`), 7 are labelled/value-form
(unit 94).  A block-CFG liveness check proves **18** of the 19 keep `rd` dead
on both successors of the consumer branch (written before any read); only
`94:241` is excluded (`r1` is reused by a second `CBZ r1`).  The 18 sites:

| Unit | Sites (ITE line numbers) | Consumer | Frozen site count |
|---|---:|---|---:|
| 19 | 450, 459, 467, 473, 480, 547, 556, 580, 900 | 5 `CMP#0+BEQ/BNE` + 4 `CBZ/CBNZ` | 9 |
| 26 | 63 | 1 `CMP#0+BEQ` | 1 |
| 32 | 18, 30, 39, 46, 275, 285 | 5 `CMP#0+BEQ` + 1 `CBNZ` | 6 |
| 52 | 21, 177 | 2 `CBNZ` | 2 |

Together **11** `CMP+BEQ/BNE` sites and **7** `CBZ/CBNZ` sites; every site
materializes with `vc=1, vn=0` (`MOV<C> rd,#1` / `MOV<!C> rd,#0`).  Byte
account per shape: a `CMP+branch` site deletes `ITE`(2) + two `MOVcc`(4+4) +
`CMP`(2) = 12 B while the 2-byte `Bcc` becomes a 2-byte `Bcond`; a `CBZ/CBNZ`
site deletes `ITE`(2) + two `MOVcc`(4+4) = 10 B while the 2-byte branch stays
2 B.  **Theoretical total 11*12 + 7*10 = 202 B**; reassembling the transformed
`out.s` with `arkcc.exe -c` (with `-fopt-branch -fopt-litnarrow`; the baseline
`code_len` matches the existing objects exactly) measures **-204 B** (unit 19
-100, 26 -12, 32 -72, 52 -20; unit 32 gains 2 B from alignment padding), i.e.
**16,544 -> 16,340 B**, **1.1739x** armcc's 13,920 B.  The three-arm
measurement decides.

## 4. Implementation plan

Add a text-layer pass `ark_boolbr_function(AsmBuffer *b, int from)` to
`src/backend/arm/backend_arm.c`, following the line slicing and rebuilding
infrastructure of `ark_cbz_function`/`ark_cbz_prune_function`, scanning the
function text line by line:

- find an `ITE <C>` line whose next two lines are `MOV<C> rd,#1` and
  `MOV<!C> rd,#0` (or the swapped-value / complement-condition shape), and
  remember `rd` and the original condition `C`;
- the immediately preceding instruction must write flags (the corpus uses
  `CMP`; `CMP/CMN/TST` accepted) and flags must not be overwritten nor labels/
  branches/`BL`/`BX` crossed between it and the consumer;
- scan forward from `ITE+3` to the first consumer: neutral lines that do not
  write flags and do not read or write `rd` (such as `MOV rX,rY`, `LDR/STR`)
  are allowed; give up after more than 20 lines or on any line that does not
  qualify; a `CMP rd,#k` + `BEQ/BNE` or `CBZ/CBNZ rd,label` is the consumer
  (`k in {0,1}`), anything else gives up;
- liveness proof: a conservative text-layer successor scan (as verified in the
  pre-implementation check: `POP` writes, `BL` conservatively reads r0-r3,
  `CBZ/CBNZ/Bcc` read the condition register and fork on target and
  fall-through, `BX/POP {pc}`/function end is dead) must show `rd` written
  before any read on both successors; any uncertain instruction abandons the
  site;
- rewrite: delete `ITE` and the two `MOVcc`; for a `CMP+branch` site also
  delete the `CMP` and replace the branch line with `B<derived> label`; for a
  `CBZ/CBNZ` site replace that line with `B<derived> label`; copy every other
  line verbatim.  If no site matches, return the original buffer untouched.
- New `ARKCC_FEATURE_OPT_BOOLBR` (0 in `ARKCC_PROFILE_STM32_MIN`, 1 otherwise),
  `enable_opt_boolbr`, `-fopt-boolbr`/`-fno-opt-boolbr`, crop `C3900U` in
  `src/main.c`, `Makefile` target `test-boolbr`; off by default.
- Call site: in the `codegen_arm` text-pass chain after `ark_lowtmp_function`
  and before `ark_cbz_prune_function` (`g_config.enable_opt_boolbr &&
  !fn_user_asm`).

## 5. Measured results

95 TUs, three arms, 16 threads (re-checked: the OFF arm is byte-identical to
the S183 ON arm):

| Arm | Flags | Instructions | Code bytes | Text bytes |
|---|---|---:|---:|---:|
| OFF | S183 ON | 6,155 | 16,544 | 247,870 |
| NF | OFF + `-fno-opt-boolbr` | 6,155 | 16,544 | 247,870 |
| ON | OFF + `-fopt-boolbr` | **6,090** | **16,340** | **246,863** |

- **OFF IS OFF**: with `-fno-opt-boolbr` all 95 units are byte-identical in `-c`
  code bytes and `-S` text to the arm without the flag, and equal to the frozen
  baseline (6,155 / 16,544 / 247,870).
- **What it is worth**: ON saves **-204 B (-1.23%)** vs OFF, removes **65
  instructions** (6,155 -> 6,090) and 1,007 text bytes; this matches the
  pre-implementation simulation (theory 202 B, 2 B alignment absorbed in unit
  32; measured equals the pre-registered -204 B byte for byte). Per-unit code
  bytes: unit 19 `stm32f4xx_hal_dma.c` 2,224 -> 2,124 (-100, 9 sites), unit 26
  `stm32f4xx_hal_flash_ex.c` 1,148 -> 1,136 (-12, 1 site), unit 32
  `stm32f4xx_hal_gpio.c` 1,204 -> 1,132 (-72, 6 sites), unit 52
  `stm32f4xx_hal_pwr_ex.c` 392 -> 372 (-20, 2 sites); the other 91 units are
  byte-identical in text and code; 0 growth, function sets unchanged.
- **Sites**: all 18 pre-registered sites fire (11 `CMP+BEQ/BNE` x 12 B + 7
  `CBZ/CBNZ` x 10 B); 18 x 3 + 11 = 65 text lines removed.
- **Bar and positioning**: -204 B **clears** the frozen 200 B bar; per the
  pre-registration the switch is still delivered **opt-in, off by default**,
  and existing test pins and the recommended configuration list are unchanged.
- **Against armcc**: 16,340 / 13,920 = **1.1739x** (+2,420 B), instructions
  6,090 / 5,625 = 1.0827x — **armcc still not beaten**.

Implementation-time fix (frozen criteria unchanged): the first version of the
liveness analysis treated "`ITE` + two `MOVcc` writing the same register" as
"write then keep scanning", so 3 sites in unit 19 and 2 in unit 32 were
rejected because a later `CMP rd,#0` (the consumer of another site in the
chain) read `rd` (first measurement -144 B). Treating that pattern as an
unconditional write of its register (the value is dead, path ends) gave 18/18
sites and the pre-registered -204 B.

**Limitations (as built)**:

- Liveness is a conservative text-level scan: `BL`/`BLX` are treated per AAPCS
  as clobbering r0-r3 (path dead), while r4+ continue to the next line,
  matching §2 ("路径经返回/`BX`/`BL` 已死"); the "BL conservatively reads r0-r3"
  wording in §4 is superseded by §2 (a callee does not preserve r0-r3, so any
  value still live across a call must be written back first).
- Between the `ITE` block and its consumer only up to 20 neutral lines are
  allowed (no read/write of `rd`, no flag write or flag read, no branch, label
  or directive); a `.loc`, a label or any unrecognised line abandons the site;
  a condition-suffixed or unknown instruction that mentions `rd` declines.
- Only the `MOV<C> rd,#1` / `MOV<!C> rd,#0` (either value order) materialisation
  and the `CMP rd,#0/#1` + `BEQ/BNE`, `CBZ/CBNZ rd` consumers are recognised;
  user inline-assembly functions (`fn_user_asm`) are skipped whole.
- The pass runs after `ark_lowtmp_function` and before
  `ark_cbz_prune_function`, reads only the `-S` text and knows nothing about
  16/32-bit encoding widths; byte savings are measured on the `-c` `ARKOBJ2`
  `code_len`.

## 6. Gate and regression

- New `tests/run_boolbr_tests.py` (`make test-boolbr`), **all 31 checks pass**:
  OFF IS OFF (`-fno-` text and `-c` byte-identical), OFF/ON totals pins,
  -204 B / -65 instructions / per-unit pin of the 4 units / 0 growth /
  function sets unchanged, 18 sites (11 CMP + 7 CBZ) with 65 lines removed,
  per-unit text shape checked line by line against the pre-registered
  condition derivation (neutral lines kept byte-for-byte, no label or
  directive crossed), runnable fixtures (positive fixture with 1 `CMP#0+BEQ`
  site; CBZ fixture with 6 sites covering `LO/EQ/NE/HI`; both arms return the
  same value, 512 B SRAM snapshot and sp; the live-rd negative fixture keeps
  its `ITE` block byte-identical in both arms), cropped build
  `-DARKCC_FEATURE_OPT_BOOLBR=0` refuses by name with `C3900U` and writes the
  same text as the full build when the flag is absent.
- Full `make OS=Windows_NT ... -j16 test`: `MAKE_EXIT=0`, everything passed with
  no failures (the pre-existing `FAIL selftest` counter-example did not occur in
  this run; no new failures).
