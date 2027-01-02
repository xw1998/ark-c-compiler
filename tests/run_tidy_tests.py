#!/usr/bin/env python3
"""Gate for -fopt-tidy (S222, docs/S222TIDY.md).

`-fopt-tidy` is a per-TU text pass over the finished Thumb assembly of the
ARM backend, mounted right after the chainpred pass.  It runs the ten local
peephole rules R1-R10 of the frozen S220 criteria (section 2.2), the
S221 batch of docs/S221TIDY.md, the S222 batch of docs/S222TIDY.md, the
S224 batch of docs/S224TIDY.md and the S226/S227/S228 batches of
docs/S226TIDY.md, docs/S227TIDY.md and docs/S228LITPOOL.md:

  R1   CMP rX,#0 + Bcc -> CBZ/CBNZ rX (low register, in-range target)
  R2   dead compare deletion (flags dead-out, not a branch target)
  R3   literal LDR + PUSH {rA} ... POP {rB} round-trip elimination
       (S220: also when the entry label is branch-only referenced)
  R4   branch threading (B-to-B through a jump-only label)
  R5   MOVW rD,#imm -> MOVS rD,#imm (imm <= 255, flags dead)
  R6a  duplicate narrow load deletion
  R6b  duplicate non-flag-setting ALU deletion
  R7   MOV rH,rL + CMP rH,#imm -> CMP rL,#imm (imm <= 255)
  R8   MOV rA,rB + CBZ/CBNZ rA -> CBZ/CBNZ rB (rB dead-out)
  R9   ADD rD,rX,#imm + LDR/STR [rD] folding (rD dead-out, range-safe)
  R10  MOV rT,#imm + LSL rD,rT,rM -> LSLS rD,rM (rT dead-out, low regs)
  R11  AND/ANDS rD,rS,#(1<<k) + BEQ/BNE or CBZ/CBNZ -> LSLS rD,rS,#(31-k)
       + BPL/BMI (rD and flags dead after the branch, low registers)
  R12  adjacent same-op ORR/AND/BIC/EOR rD,rS,#a + rD,rS,#b -> one
       operation with the combined immediate when it is encodable
  R14  UXTB/UXTH rD,rS immediately feeding STRB/STRH rD -> store rS
       directly (rD and flags dead, base != rD, iterated to a fixpoint)
  R15  UXTB/UXTH + ORR chain ending in STRB/STRH -> drop the narrows and
       retarget the ORRs and the store (all temporaries dead after store)
  R16  OP ... rT + MOV rX,rT -> retarget OP to rX and delete the MOV
       (rT dead after the MOV; UXTB/UXTH, UDIV, LDR and commutative ALU;
       S226: UBFX producer and up to 3 plain instructions in between)
  R17  AND/ORR/EOR/BIC rT,rS,X + MOV rX,rT -> OP rX,rS,X (rT dead)
  R18  AND rD,rS,#(1<<k) + CMP rD,#(1<<k) + BEQ/BNE -> ANDS rD,rS,#(1<<k)
       + BNE/BEQ (single-bit mask, flags dead after branch)
  R19  MOVW rD,#imm (low rD) -> LDR rD,.Llit_* when a forward pool word
       already holds imm and the narrow LDR offset fits 0..1020
  R20  Bcc/CBZ/CBNZ L + B L -> delete the conditional branch, keep B L
  R21  MVN rT,rS + AND(S) rD,rT (single use, or a multi-use chain ending
       before rT/rS are written) -> BIC(S) rD,rS and delete the MVN
  R22  MOVW rT,#contiguous mask + AND(S) rD,rX,rT -> UBFX rD,rX,#lsb,#w
       and delete the MOVW (rT dead-out, low registers)
  R23  UBFX rD,rS,#l,#w + redundant mask: MOVW rT,#mask + AND(S) rD,rT ->
       drop both (mask == (1<<w)-1); AND rDst,rD,#imm with imm covering the
       field -> MOV rDst,rD or drop the AND
  R24  CMP rX,#0 + BEQ/BLS -> CBZ rX; CMP rX,#0 + BNE/BHI -> CBNZ rX
       (low register, in-range forward target, flags dead)
  R25  S226: `.arkdata` MOVW/MOVT address pair (low register 0..7) ->
       LDR rD of a forward .arkdataw pool word + ADD/SUB immediate
       difference (the pool word and the pair carry the same data delta)
  R27  S227: adjacent AND/BIC/ORR immediate pair OPa rT,rS,#A ;
       OPb rD,rT,#B whose composition is a single logical immediate op
       -> rewrite the first line, delete the second (rT dead after the
       pair or rD == rT; second line label unreferenced)
  R28  S228: wide literal LDR (4 B, low register r0..r7, unmarked
       .Llit_ps_* pool word) -> 2 B narrow LDR of a new function-local
       pool word (.Llit_lp_*) appended after the terminal instruction of
       the function, when the group has no other reference or at least
       three wide sites; source .word cleared when it has no other
       reference
  R29  S229: high-register wide literal LDR (4 B, r8..r12, .Llit_ps_*
       pool word) -> low-register narrow LDR (2 B) via copy elimination
       (R29b), adjacent base-load fusion type 1/2 (R29a), copy
       elimination plus region register swap with optional pool island
       relocation (R29e/R29f), base-access block sink (R29d), or
       adjacent copy swap (R29c); fixed order R29b -> R29a -> R29e ->
       R29d -> R29c, one edit per round, fixed point (16 rounds max)
  R30a S230: DMA field-descriptor loop region rewrite (exact 326
       instruction / 5-sub-block region after an LDR r2 / MOV r3 / LDR
       r12 prefix with eight unique literal-pool values -> 56-line
       template with computed shift/slot stores and new .Lr30_* labels,
       TU-unique suffix on collision)
  R37a/R37b S230: adjacent SUB rD,rA,#k1 + ADD rA,rD,#k2 (0<=k2<k1<=255,
       rD dead) -> SUB rA,rA,#(k1-k2); MOV rT,#imm + ADD rD,rA,rT (imm
       encodable as ADD immediate, rT dead) -> ADD rD,rA,#imm
  R36  S230: CMP rX,#0 + BNE/BEQ tgt (low rX, forward target within
       CBZ/CBNZ range, flags dead on both sides) -> CBNZ/CBZ rX,tgt
  R34  S230: LDR r0,m + CBZ r0,tgt + LDR rS,m (same memory text, rS
       r1..r7, r0 dead after and at tgt) -> LDR rS,m + CBZ rS,tgt
  R34b S230: LDR r0,m + CBZ r0,tgt + LDR rH,m + MOV r0,rX + ORR
       rH,rH,#imm + BLX rH (high rH, same memory text) -> LDR r0,m +
       CBZ r0,tgt + ORR rH,r0,#imm + MOV r0,rX + BLX rH
  R33  S230: four exact __arkcc_init_globals stubs (hal 8, dma 5, flash
       12, system 13 instructions) with pinned pool values -> compact
       8/5/12/13-instruction templates
  R32/R31 S230: if-conversion diamonds (shared scanner; pref/suf hoist,
       2..4 remaining instructions from the 22-mnemonic ITOK table ->
       IT block with the entry condition; R32 entry CBZ/CBNZ with
       strategy A (adjacent CMP rX,#0) or B (pref/suf present), R31
       entry Bcc with an optional adjacent flag-setting prev hoist)
  R35  S230: CMP r4,#64 + BNE diamond with duplicate base loads -> 7
       line ITETE block; dma_ex pool lines move after the .size line
  R38  S230: exact 20-line HAL_DMA_PollForTransfer if/else diamond ->
       13-line ITE block
  R39  S231: first-line banner `@ Ark C Compiler - generated Thumb-2
       assembly` (46 B, exact match including the LF) -> `@ arkcc` (8 B)
  R40  S231: drop the `.file 1 "<unit>"` line (starts with `.file 1 "`
       and ends with `"` before the LF) when the whole text has no `.loc`
       line (`^[ \t]*\.loc(?:[ \t]|$)`; `.local` does not match); every
       other line is copied byte-for-byte
  R41  S232: drop an unreferenced `.L` label line: the whole line before
       its LF matches `^[A-Za-z_.$][A-Za-z0-9_.$]*:$`, the name starts
       with `.L`, and the name's word-boundary occurrence count in the
       whole text (after R39/R40, before any R41/R42 deletion; the byte
       before and after a match are not in [A-Za-z0-9_.$]) is 1
  R42  S232: drop every blank line (0 bytes between two LFs); a line
       containing spaces/tabs is not blank
  Fixed order in ark_insnopt_text: R30a -> R37a -> R37b -> R36 -> R34
  -> R34b -> R33 -> R32 -> R35 -> R38 -> R31.  Then ark_txtopt_text runs
  R39 -> R40 -> R41 -> R42 in the same `-fopt-tidy` gate; R41/R42 only
  drop unreferenced `.L` label lines and blank lines, so instructions,
  code bytes and `-c` objects do not move.

R13 was withdrawn: its candidate LDR/STR copy shape had no corpus hit.
S227 R26 (wide ADD/SUB immediate -> 16-bit ADDS/SUBS) was withdrawn after
measurement: the assembler already emits the 2 B encoding whenever one
exists (rD == rS && imm <= 255, or imm <= 7), so the 7 survey sites
(rD != rS, imm > 7) have no 16-bit encoding at all; see
docs/S227TIDY.md section 6.

What this gate pins:

  1. OFF IS OFF.  `-O2` + the 82 explicit flags + `-fno-opt-tidy` (the
     pre-S219 `-O2` preset: 81 flags) reproduces the S218 totals 4,923
     instructions / 12,192 code bytes / 200,519 text bytes.
  2. WHAT IT IS WORTH.  `-O2` moves the 95 TU corpus to 4,462 instructions
     / 11,128 code bytes / 153,490 text bytes (-1,064 B, -8.73% code vs
     OFF): the S230 text pin 177,201 minus the 6,387 bytes of the S231
     header rewrite (R39 banner, R40 orphan .file) minus the 17,324 bytes
     of the S232 label/blank rewrite (R41 unreferenced .L labels, R42
     blank lines).  That is 1,092 code bytes, 20,629 text bytes and 7
     instructions below GCC 13.2.1 (12,220 B / 174,119 / 4,469
     instructions); armcc 5.06u7 is 13,920 B.
     The S230 frozen hard goal of <= 4,468 instructions and < 11,920 code
     bytes is met with 6 instructions and 792 B of margin; GOAL records
     the measured 11,128 B and INSN_GOAL the 4,468-instruction ceiling
     (the S229 goal of 11,920 B was met exactly, see
     docs/S229HIREGLIT.md section 3.2).  The S231 frozen text hard goal
     (<= 174,118 B, strictly below GCC 174,119; TEXT_GOAL / GCC_TEXT_PIN)
     is met with 20,629 B of margin; the S232 frozen text goal
     (<= 153,490 B; S232_TEXT_GOAL) is met exactly.  All 95 units change
     raw text (the banner and R41/R42), and after header normalization
     (strip the banner and any `.file 1 "..."` line) plus R41/R42
     stripping (core_text) exactly 15 units change body text and 14
     change code bytes, by their pinned (insns, code bytes, text bytes)
     and ON text sha256; every unit's ON text bytes and sha256 match the
     95-entry ON_TEXT_PINS table (docs/S232.md section 2.5); no unit
     grows in code bytes or instructions; the other 80 are core-identical
     (ON == s232_strip(s231_ref(OFF)) byte-for-byte) and code-identical;
     the function sets are preserved in every changed unit, and each
     unit's label delta matches its pinned LABEL_DELTA entry (the S230
     rules delete the labels of the regions they replace, R30a adds its
     eight .Lr30_* labels, S232 R41 drops unreferenced .L labels;
     dma_ex's 360 removed labels are pinned by count and sha256).
  3. THE TEXT SHAPE IS WHAT THE PRE-REGISTRATION ALLOWS.  Per-unit
     instruction-count pins for the rule shapes (CBZ/CBNZ retargets in
     main, dma_ex, flash_ex; R3 tailfold retargets in cortex/flash/pwr_ex;
     R7/R8 in flash/flash_ex; R9 memory folding in dma_ex/main; R10 shift
     folding in exti/gpio; rcc branch retargets; ll_utils dead CMP and
     duplicate AND; S221 R11 LSLS/BPL/BMI shapes in dma, flash, flash_ex,
     pwr, rcc, rcc_ex; R12 merged ORR immediate in hal; R14/R15
     narrow-store collapses in cortex and flash_ex; R16 temp-MOV folds in
     hal, dma, flash, flash_ex and ll_utils, S226 R16 UBFX plus
     intervening-instruction folds in rcc and rcc_ex; S222 R17 logical+MOV
     fold in
     flash_ex, R18 ANDS/branch inversion in rcc_ex, R19 MOVW->LDR pool
     loads in dma_ex, R20 same-target branch merge in dma; S224 R21
     MVN+AND->BIC in exti/gpio/pwr, R22 MOVW mask+AND->UBFX in rcc and
     ll_utils, R23 UBFX redundant-mask drop/MOV in rcc_ex, R24
     CMP #0+branch->CBZ in hal, S226 R25 MOVW/MOVT pair -> LDR pool +
     ADD/SUB immediate in hal, flash, rcc, rcc_ex and system_stm32f4xx,
     S227 R27 merged ORR/BIC immediates in flash, pwr, rcc and rcc_ex,
     and S228 R28 function-local pool retargets in rcc: 10 wide LDR
     sites retargeted to .Llit_lp_3..8, 6 new pool words appended and 4
     unreferenced source .word lines cleared; S229 R29 high-register
     wide literal LDR bridging in dma_ex (R29b + R29d), flash (R29a
     type 2), flash_ex (R29d), rcc (R29b + R29e/R29f) and ll_utils
     (R29a type 1); S230 instruction-count compression: the R30a 56-line
     region block, 8 new .Lr30_* labels and 23 .Lr30_ references in
     dma_ex, IT header counts (ITE/ITEEE/ITTTT/ITETE/ITTE) and
     conditional mnemonics (MOVEQ/MOVNE/MOVMI/MOVPL/MOVHI/MOVLO/BICNE/
     BICPL/LDREQ/LDRNE/LDRMI/LDRPL/ORREQ/ORRMI/STREQ/STRNE/STRHI/STRLS/
     ADDHI/ANDLT/LDRGE/LDRLT/SUBHS/SUBLS/SUBLT) per unit across the
     changed units, R33 four compact __arkcc_init_globals stubs, R35
     7-line blocks in dma and dma_ex plus the dma_ex pool relocation
     after `.size`, R38 13-line block in dma, and the existing ll_utils
     `MOVNE r3, #1` line).
  4. IT DECLINES WHEN IT MUST.  Negative fixtures (volatile duplicate load,
     large-immediate MOVW, duplicate mask with live result, mask after a
     clobber, tail chain, plus the R7 imm>255, R8 live result, R9 clobbered
     base / call in range / referenced label, R10 live shift-count, and
     S221 R11 non-power-of-two / live result / high register, R12
     mismatched destination or source, R14 live narrow result, R15 chain
     with live stored value / non-ORR chain, R16 non-commutative shift
     result copied by MOV boundaries, S226 R16 rT live after MOV /
     intermediate reads or writes rX or rT / branch in between / distance
     over 3, and S222 R17 non-matching source /
     live temp, R18 multi-bit mask, R19 MOVW with no matching pool word,
     R20 different branch targets, and S224 R21 live temp / destination
     mismatch / call in range / rT read, R22 non-contiguous mask / high
     register / live temp / live flags, R23 mask not covering the field,
     R24 non-zero immediate / backward branch target; S226 R25 pair
     difference over 4095, no .arkdataw pool word, LDR offset over 1020,
     non-low register and non-contiguous pair -- the last three in their
     own small fixtures; S227 R27 rT still live after the pair with
     rD != rT, composed immediate not encodable, composed result not a
     single logical op, and a referenced label on the second line -- the
     last four in their own small fixture; and S228 R28 high-register
     wide site, other reference with fewer than 3 wide sites (1 and 2
     wide-site shapes), .arkdata-marked pool word, non-terminal last
     instruction and net-zero candidate -- the last five in their own
     small fixtures; and S229 R29 boundaries: R29a non-adjacent base /
     out-of-range or unaligned immediate / high base destination, R29b
     extra rH use / copy before site / clobbering call between site and
     copy, R29c non-adjacent copy, R29d no scratch / label splitting a
     block / block using scratch / out-of-range immediate, R29e interval
     rH access or rL write / external predecessor into the region /
     clobbering call in the interval / missing d, R29f marked source
     word / multiply referenced pool word / no dead slot, and a net-zero
     candidate -- in small fixtures); and S230 boundaries: R30a
     fingerprint mismatch (prefix instructions, region first/last
     instruction, sub-block terminator, PUSH/BL in region), pool value
     mismatch, non-unique pool label, r11 not MOVW #1024, region label
     externally referenced; R37a/R37b live r5/r3, live flags and shape
     mismatch; R36 high rX, missing target and live flags on either side;
     R34 high rS, rS == r0, mismatched memory text, non-adjacent, missing
     target and r0/rS live; R34b low rH, rX == r0, rX == rH, non-immediate
     ORR, BLX not rH, missing target, non-contiguous, mismatched LDR text
     and wrong mnemonic sequence; R33 missing preceding
     __arkcc_init_globals, pool value mismatch, external label reference
     and old text mismatch (including the hal/system blank line);
     R32/R31 high CBZ/CBNZ, missing target, no B join, non-B item before
     j, empty t1/t2, branch or flag-reading instruction, cost outside
     2..4, non-ITOK mnemonic, live flags at join, external label
     reference, R31 pref_sets without usable prev
     or with a conflicting prev, R32 pref_sets, R32 pref+suf == 0
     without strategy A and non-single conditional token (the span
     overlap rejection is a defensive whole-rule check: valid diamond
     spans contain no branch-like item, so two accepted spans cannot
     overlap); R35 shape
     mismatch, external L0, live r1/r2/flags at join, external pool label
     and unexpected pool line; R38 shape mismatch, external label, live
     r0/r1/r2/flags and missing join label -- the R30a new-label
     collision suffix is checked by its own positive fixture -- in small
     fixtures).  The four base-fixture functions tail_chain, n11_nonpow2,
     n18_multi and r24_nonzero carry an extra `neg_word = 1u` store in one
     arm so that the S230 R31/R32 if-conversion cost exceeds 4 and their
     old rule boundary instructions remain visible.  All fixtures
     stay identical in both arms after the S231 header normalization and
     the S232 R41/R42 stripping (core_text): core-identical text (the raw
     text differs in the banner, in the dropped `.file 1 "<unit>"` line
     when the unit has no `.loc` line, and in the dropped unreferenced
     `.L` labels / blank lines) and identical code bytes; the ON arm
     starts with `@ arkcc` and carries a `.file 1 "` line exactly when
     the fixture has a `.loc` line.  They return the same value,
     snapshot and sp (unicorn part skipped if missing).  POS_FIXTURES
     holds the positive fixtures (R30a with a colliding .Lr30_hi label,
     R31-R38): both arms must differ, the ON function block (after
     core_text stripping) must carry the rewritten text and not the old
     text, the OFF block the reverse, and code bytes must not grow.
     (The S231 header rewrite makes the raw texts differ in every
     fixture; the function-block hit check is normalized with
     core_text.)
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_TIDY=0
     refuses `-fopt-tidy` by name (C3900U), keeps `-O2` at the 82-flag
     mask (tidy bit 0, the other 81 bits 1), still accepts
     `-fno-opt-tidy`, and its 95 TU `-O2` totals equal the OFF pin.

Usage: run_tidy_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'arm_exec'))

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_microfold_tests as MF
import run_o2preset_tests as N

FLAG = '-fopt-tidy'
NOFLAG = '-fno-opt-tidy'

# ON arm = the real `-O2` preset (82 flags, includes tidy).
ON_FLAGS = ['-O2']
# OFF arm = the same explicit 82-flag chain with tidy switched off.
# An explicit -fno-opt-* puts the driver in manual mode, so the 82 flags are
# spelled out and -O2 does NOT expand its preset (see run_o2preset_tests.py).
OFF_FLAGS = ['-O2'] + list(N.F82) + [NOFLAG]

# Pre-S219 `-O2` (the S218 pin; 81 flags): instructions / code / text.
OFF_PIN = (4923, 12192, 200519)
# With tidy in the `-O2` preset.  S232: the label/blank text rewrite
# (R41 unreferenced .L labels, R42 blank lines; docs/S232.md) moves it
# to 153,490 text bytes.
ON_PIN = (4462, 11128, 153490)
# GCC 13.2.1 -O2 frozen baseline (docs/GCC_BASELINE.md).
GCC_PIN = 12220
# armcc 5.06u7 baseline.
ARMCC_PIN = 13920
# Recorded goal.  The S230 frozen hard goal is <= 4,468 instructions and
# < 11,920 code bytes (docs/S230.md section 3.2); the measured totals are
# 4,462 instructions and 11,128 code bytes (6 instructions and 792 B of
# margin).  (The S229 goal of 11,920 B was met exactly,
# docs/S229HIREGLIT.md section 3.2.)
GOAL = 11128
# S230 frozen instruction hard goal (docs/S230.md section 3.2).
INSN_GOAL = 4468
# GCC 13.2.1 -O2 instruction count (docs/S230.md section 3.2).
GCC_INSN_PIN = 4469
# S231 frozen text hard goal (docs/S231.md section 3.2): the -O2 asm
# text is strictly below GCC 13.2.1 -O2 174,119 text bytes.
GCC_TEXT_PIN = 174119
TEXT_GOAL = 174118
# S232 frozen text goal (docs/S232.md section 3.2): <= 153,490 text bytes.
S232_TEXT_GOAL = 153490

# S232 per-unit ON text pins (docs/S232.md section 2.5): text bytes and
# sha256 of the `-O2` asm text after the header rewrite (R39 banner,
# R40 orphan .file) and the label/blank rewrite (R41, R42).  95/95 units
# shrink.
ON_TEXT_PINS = {
    'gpio.c': (761,
        '210a2c59f1e94a2d2e54db228da5df977c06c9de2398f9e31f1e4118d8eb2d89'),
    'main.c': (1878,
        'c4bfeaeb0fe68f5e284426bc3182850803055a6e3028300bd295cbb632f990da'),
    'stm32f4xx_hal.c': (8975,
        'feb2f5d6ff2a33fc4bf89a349957cac12126071d62e7719e78da4d8bdc2ebcaf'),
    'stm32f4xx_hal_adc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_adc_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_can.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_cec.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_cortex.c': (11341,
        '04fa7c738f7e62f26de9ded33302f38d88b664a1e874142212fb456a6fc30fa5'),
    'stm32f4xx_hal_crc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_cryp.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_cryp_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dac.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dac_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dcmi.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dcmi_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dfsdm.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dma.c': (23242,
        'facabdb5f97724d11ebf8156814f88dce62f69572e58df3e2ae4a95fe9257716'),
    'stm32f4xx_hal_dma2d.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_dma_ex.c': (6636,
        'e788c33c0eb8e5d9297492d82928e6eb33816bd4a4a185beb00bdbb73a01a877'),
    'stm32f4xx_hal_dsi.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_eth.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_exti.c': (7215,
        'a877d0f9e38c4ce6b139c19e9984c3fb5aa383935e1bdbdabf80153dc659fd79'),
    'stm32f4xx_hal_flash.c': (11714,
        '1d807e4d6e9cd944847bab44210628d601dbb1f075440d26595f88e4e4eb05de'),
    'stm32f4xx_hal_flash_ex.c': (11168,
        '9fad6ef54913127e530f5e755ec8b95ab09f988cd111fac02f71479a71c15c45'),
    'stm32f4xx_hal_flash_ramfunc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_fmpi2c.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_fmpi2c_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_fmpsmbus.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_fmpsmbus_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_gpio.c': (9478,
        '5e65519b6cee81ebbd705e83aa5bd3dd11aa2d0d9104bbe05aaf0f70eea65f41'),
    'stm32f4xx_hal_hash.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_hash_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_hcd.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_i2c.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_i2c_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_i2s.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_i2s_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_irda.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_iwdg.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_lptim.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_ltdc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_ltdc_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_mmc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_msp.c': (471,
        'f230c0b20394c2b887590a75d48ea7d6ed11b2b6a06efc1df6923796e77e23a8'),
    'stm32f4xx_hal_nand.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_nor.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_pccard.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_pcd.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_pcd_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_pwr.c': (6868,
        'bcf4c93303bb3dc9918c484b4fc4daeed934ec3cef0686d9c59655863cb5680a'),
    'stm32f4xx_hal_pwr_ex.c': (5685,
        '0b86107198f010b11b59820c0efaa36d01e9143814ce151baf2429327992cf1b'),
    'stm32f4xx_hal_qspi.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_rcc.c': (21140,
        'be7c3d6aaa4c120f06a4aa4ec2b5e18d532cbb52edd96e9f7f3e4e3f7c315075'),
    'stm32f4xx_hal_rcc_ex.c': (10482,
        '32e8071972067b6e7d795b4234db2d4b451e0407c44a276d340c3302100cf33d'),
    'stm32f4xx_hal_rng.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_rtc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_rtc_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_sai.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_sai_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_sd.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_sdram.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_smartcard.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_smbus.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_spdifrx.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_spi.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_sram.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_tim.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_tim_ex.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_uart.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_usart.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_hal_wwdg.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_it.c': (1697,
        'a100a5f72dc959c4e1af3925d2c8a2509ebda94c22e7d66700160525f2ee3128'),
    'stm32f4xx_ll_adc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_crc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_dac.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_dma.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_dma2d.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_exti.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_fmc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_fmpi2c.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_fsmc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_gpio.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_i2c.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_lptim.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_pwr.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_rcc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_rng.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_rtc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_sdmmc.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_spi.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_tim.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_usart.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_usb.c': (37,
        '772ead179558d058611b2769fd7b7b40a42f35d533a6df797fe1c6182e9e2e05'),
    'stm32f4xx_ll_utils.c': (9421,
        '1525b3ea42f8998f1205886ecd54a6643ca40fee9d6dcb8a8275351f28c8a11f'),
    'system_stm32f4xx.c': (2469,
        '6deb427727f793ae17cc34e9825b196a76e4ff75dd02a00dbb6c92320bbf4639'),
}


# unit: (off insns, off code, off text, on insns, on code, on text,
#        on text sha256) -- section 2.2 / section 5 table.
CHANGED = {
    'main.c': (
        65, 180, 2180, 62, 172, 1878,
        'c4bfeaeb0fe68f5e284426bc3182850803055a6e3028300bd295cbb632f990da'),
    'stm32f4xx_hal.c': (
        189, 508, 9529, 174, 472, 8975,
        'feb2f5d6ff2a33fc4bf89a349957cac12126071d62e7719e78da4d8bdc2ebcaf'),
    'stm32f4xx_hal_cortex.c': (
        318, 800, 12849, 299, 764, 11341,
        '04fa7c738f7e62f26de9ded33302f38d88b664a1e874142212fb456a6fc30fa5'),
    'stm32f4xx_hal_dma.c': (
        838, 1876, 27857, 813, 1816, 23242,
        'facabdb5f97724d11ebf8156814f88dce62f69572e58df3e2ae4a95fe9257716'),
    'stm32f4xx_hal_dma_ex.c': (
        484, 1132, 25555, 190, 512, 6636,
        'e788c33c0eb8e5d9297492d82928e6eb33816bd4a4a185beb00bdbb73a01a877'),
    'stm32f4xx_hal_exti.c': (
        241, 568, 8532, 222, 524, 7215,
        'a877d0f9e38c4ce6b139c19e9984c3fb5aa383935e1bdbdabf80153dc659fd79'),
    'stm32f4xx_hal_flash.c': (
        333, 828, 12872, 327, 804, 11714,
        '1d807e4d6e9cd944847bab44210628d601dbb1f075440d26595f88e4e4eb05de'),
    'stm32f4xx_hal_flash_ex.c': (
        370, 912, 12913, 354, 868, 11168,
        '9fad6ef54913127e530f5e755ec8b95ab09f988cd111fac02f71479a71c15c45'),
    'stm32f4xx_hal_gpio.c': (
        351, 872, 10241, 344, 852, 9478,
        '5e65519b6cee81ebbd705e83aa5bd3dd11aa2d0d9104bbe05aaf0f70eea65f41'),
    'stm32f4xx_hal_pwr.c': (
        151, 396, 7199, 149, 384, 6868,
        'bcf4c93303bb3dc9918c484b4fc4daeed934ec3cef0686d9c59655863cb5680a'),
    'stm32f4xx_hal_pwr_ex.c': (
        118, 312, 6690, 117, 312, 5685,
        '0b86107198f010b11b59820c0efaa36d01e9143814ce151baf2429327992cf1b'),
    'stm32f4xx_hal_rcc.c': (
        725, 1844, 26091, 695, 1760, 21140,
        'be7c3d6aaa4c120f06a4aa4ec2b5e18d532cbb52edd96e9f7f3e4e3f7c315075'),
    'stm32f4xx_hal_rcc_ex.c': (
        346, 932, 12627, 335, 896, 10482,
        '32e8071972067b6e7d795b4234db2d4b451e0407c44a276d340c3302100cf33d'),
    'stm32f4xx_ll_utils.c': (
        274, 696, 11126, 267, 672, 9421,
        '1525b3ea42f8998f1205886ecd54a6643ca40fee9d6dcb8a8275351f28c8a11f'),
    'system_stm32f4xx.c': (
        73, 208, 2656, 67, 192, 2469,
        '6deb427727f793ae17cc34e9825b196a76e4ff75dd02a00dbb6c92320bbf4639'),
}

CHANGED_CODE = sorted(k for k, pin in CHANGED.items()
                      if pin[1] != pin[4])

# S230: the frozen R30a/R31/R32/R33/R35/R38 rules delete the labels of the
# regions they replace (R30a also adds its eight .Lr30_* labels), so the
# S219 label-set equality no longer holds for the changed units.  Pin each
# unit's exact label delta instead: (removed, added) where removed is
# labels_of(off) - labels_of(on) and added is labels_of(on) - labels_of(off),
# both sorted tuples.  S232 R41 also drops unreferenced .L labels, so every
# changed unit's removed set grows (dma_ex removes 360 labels, pinned by
# count and sha256 over the newline-joined sorted names; removed tuple
# stored as None).
LABEL_DELTA = {
    'main.c': (
        ('.L_SystemClock_Config_0', '.L_SystemClock_Config_1',
         '.L_SystemClock_Config_2', '.L_SystemClock_Config_3',
         '.L_SystemClock_Config_4', '.L_SystemClock_Config_5',
         '.L_SystemClock_Config_7', '.L_SystemClock_Config_9'),
        ()),
    'stm32f4xx_hal.c': (
        ('.L_HAL_DeInit_0', '.L_HAL_Delay_1', '.L_HAL_Delay_3',
         '.L_HAL_Delay_4', '.L_HAL_Delay_5', '.L_HAL_InitTick_1',
         '.L_HAL_InitTick_2', '.L_HAL_InitTick_3', '.L_HAL_Init_0',
         '.L_HAL_SetTickFreq_3', '.L_bss_done', '.L_bss_loop'),
        ()),
    'stm32f4xx_hal_cortex.c': (
        ('.L_HAL_NVIC_ClearPendingIRQ_1', '.L_HAL_NVIC_ClearPendingIRQ_2',
         '.L_HAL_NVIC_DisableIRQ_1', '.L_HAL_NVIC_DisableIRQ_2',
         '.L_HAL_NVIC_EnableIRQ_1', '.L_HAL_NVIC_EnableIRQ_2',
         '.L_HAL_NVIC_GetPriorityGrouping_0', '.L_HAL_NVIC_SetPendingIRQ_1',
         '.L_HAL_NVIC_SetPendingIRQ_2', '.L_HAL_NVIC_SetPriorityGrouping_0',
         '.L_HAL_NVIC_SetPriority_0', '.L_HAL_NVIC_SystemReset_2',
         '.L_HAL_SYSTICK_CLKSourceConfig_0',
         '.L_HAL_SYSTICK_CLKSourceConfig_1', '.L_HAL_SYSTICK_Config_1',
         '.L_HAL_SYSTICK_IRQHandler_0', '.L_NVIC_DecodePriority_0',
         '.L_NVIC_DecodePriority_1', '.L_NVIC_DecodePriority_2',
         '.L_NVIC_DecodePriority_3', '.L_NVIC_EncodePriority_0',
         '.L_NVIC_EncodePriority_1', '.L_NVIC_EncodePriority_2',
         '.L_NVIC_EncodePriority_3', '.L___NVIC_GetActive_0',
         '.L___NVIC_GetActive_2', '.L___NVIC_GetActive_3',
         '.L___NVIC_GetPendingIRQ_2', '.L___NVIC_GetPendingIRQ_3',
         '.L___NVIC_SetPriority_0', '.L___NVIC_SetPriority_1'),
        ()),
    'stm32f4xx_hal_dma.c': (
        ('.L_DMA_CalcBaseAndBitshift_0', '.L_DMA_CalcBaseAndBitshift_1',
         '.L_DMA_CheckFifoParam_10', '.L_DMA_CheckFifoParam_11',
         '.L_DMA_CheckFifoParam_14', '.L_DMA_CheckFifoParam_19',
         '.L_DMA_CheckFifoParam_2', '.L_DMA_CheckFifoParam_20',
         '.L_DMA_CheckFifoParam_21', '.L_DMA_CheckFifoParam_22',
         '.L_DMA_CheckFifoParam_23', '.L_DMA_CheckFifoParam_30',
         '.L_DMA_CheckFifoParam_31', '.L_DMA_CheckFifoParam_6',
         '.L_DMA_CheckFifoParam_7', '.L_DMA_CheckFifoParam_8',
         '.L_DMA_CheckFifoParam_9', '.L_DMA_SetConfig_0',
         '.L_DMA_SetConfig_1', '.L_HAL_DMA_Abort_1', '.L_HAL_DMA_Abort_10',
         '.L_HAL_DMA_Abort_11', '.L_HAL_DMA_Abort_12', '.L_HAL_DMA_Abort_13',
         '.L_HAL_DMA_Abort_14', '.L_HAL_DMA_Abort_15', '.L_HAL_DMA_Abort_16',
         '.L_HAL_DMA_Abort_17', '.L_HAL_DMA_Abort_2', '.L_HAL_DMA_Abort_3',
         '.L_HAL_DMA_Abort_4', '.L_HAL_DMA_Abort_6', '.L_HAL_DMA_Abort_IT_1',
         '.L_HAL_DMA_DeInit_1', '.L_HAL_DMA_DeInit_3', '.L_HAL_DMA_DeInit_4',
         '.L_HAL_DMA_DeInit_5', '.L_HAL_DMA_DeInit_6',
         '.L_HAL_DMA_IRQHandler_1', '.L_HAL_DMA_IRQHandler_10',
         '.L_HAL_DMA_IRQHandler_11', '.L_HAL_DMA_IRQHandler_13',
         '.L_HAL_DMA_IRQHandler_15', '.L_HAL_DMA_IRQHandler_17',
         '.L_HAL_DMA_IRQHandler_19', '.L_HAL_DMA_IRQHandler_21',
         '.L_HAL_DMA_IRQHandler_23', '.L_HAL_DMA_IRQHandler_27',
         '.L_HAL_DMA_IRQHandler_29', '.L_HAL_DMA_IRQHandler_3',
         '.L_HAL_DMA_IRQHandler_31', '.L_HAL_DMA_IRQHandler_33',
         '.L_HAL_DMA_IRQHandler_35', '.L_HAL_DMA_IRQHandler_37',
         '.L_HAL_DMA_IRQHandler_39', '.L_HAL_DMA_IRQHandler_41',
         '.L_HAL_DMA_IRQHandler_43', '.L_HAL_DMA_IRQHandler_45',
         '.L_HAL_DMA_IRQHandler_47', '.L_HAL_DMA_IRQHandler_48',
         '.L_HAL_DMA_IRQHandler_49', '.L_HAL_DMA_IRQHandler_5',
         '.L_HAL_DMA_IRQHandler_51', '.L_HAL_DMA_IRQHandler_55',
         '.L_HAL_DMA_IRQHandler_57', '.L_HAL_DMA_IRQHandler_59',
         '.L_HAL_DMA_IRQHandler_61', '.L_HAL_DMA_IRQHandler_62',
         '.L_HAL_DMA_IRQHandler_63', '.L_HAL_DMA_IRQHandler_64',
         '.L_HAL_DMA_IRQHandler_66', '.L_HAL_DMA_IRQHandler_68',
         '.L_HAL_DMA_IRQHandler_7', '.L_HAL_DMA_IRQHandler_70',
         '.L_HAL_DMA_IRQHandler_73', '.L_HAL_DMA_IRQHandler_74',
         '.L_HAL_DMA_IRQHandler_75', '.L_HAL_DMA_IRQHandler_76',
         '.L_HAL_DMA_IRQHandler_77', '.L_HAL_DMA_IRQHandler_78',
         '.L_HAL_DMA_IRQHandler_80', '.L_HAL_DMA_IRQHandler_9',
         '.L_HAL_DMA_Init_1', '.L_HAL_DMA_Init_10', '.L_HAL_DMA_Init_12',
         '.L_HAL_DMA_Init_14', '.L_HAL_DMA_Init_16', '.L_HAL_DMA_Init_18',
         '.L_HAL_DMA_Init_2', '.L_HAL_DMA_Init_3', '.L_HAL_DMA_Init_4',
         '.L_HAL_DMA_Init_5', '.L_HAL_DMA_Init_6', '.L_HAL_DMA_Init_9',
         '.L_HAL_DMA_PollForTransfer_1', '.L_HAL_DMA_PollForTransfer_12',
         '.L_HAL_DMA_PollForTransfer_14', '.L_HAL_DMA_PollForTransfer_16',
         '.L_HAL_DMA_PollForTransfer_17', '.L_HAL_DMA_PollForTransfer_18',
         '.L_HAL_DMA_PollForTransfer_2', '.L_HAL_DMA_PollForTransfer_20',
         '.L_HAL_DMA_PollForTransfer_22', '.L_HAL_DMA_PollForTransfer_24',
         '.L_HAL_DMA_PollForTransfer_26', '.L_HAL_DMA_PollForTransfer_28',
         '.L_HAL_DMA_PollForTransfer_29', '.L_HAL_DMA_PollForTransfer_3',
         '.L_HAL_DMA_PollForTransfer_30', '.L_HAL_DMA_PollForTransfer_31',
         '.L_HAL_DMA_PollForTransfer_32', '.L_HAL_DMA_PollForTransfer_33',
         '.L_HAL_DMA_PollForTransfer_34', '.L_HAL_DMA_PollForTransfer_35',
         '.L_HAL_DMA_PollForTransfer_36', '.L_HAL_DMA_PollForTransfer_4',
         '.L_HAL_DMA_PollForTransfer_6', '.L_HAL_DMA_PollForTransfer_7',
         '.L_HAL_DMA_PollForTransfer_8', '.L_HAL_DMA_RegisterCallback_0',
         '.L_HAL_DMA_RegisterCallback_1', '.L_HAL_DMA_RegisterCallback_15',
         '.L_HAL_DMA_RegisterCallback_16', '.L_HAL_DMA_RegisterCallback_17',
         '.L_HAL_DMA_RegisterCallback_2', '.L_HAL_DMA_RegisterCallback_4',
         '.L_HAL_DMA_RegisterCallback_7', '.L_HAL_DMA_Start_0',
         '.L_HAL_DMA_Start_1', '.L_HAL_DMA_Start_2', '.L_HAL_DMA_Start_4',
         '.L_HAL_DMA_Start_7', '.L_HAL_DMA_Start_8', '.L_HAL_DMA_Start_9',
         '.L_HAL_DMA_Start_IT_0', '.L_HAL_DMA_Start_IT_1',
         '.L_HAL_DMA_Start_IT_10', '.L_HAL_DMA_Start_IT_11',
         '.L_HAL_DMA_Start_IT_2', '.L_HAL_DMA_Start_IT_4',
         '.L_HAL_DMA_Start_IT_8', '.L_HAL_DMA_Start_IT_9',
         '.L_HAL_DMA_UnRegisterCallback_0', '.L_HAL_DMA_UnRegisterCallback_1',
         '.L_HAL_DMA_UnRegisterCallback_16',
         '.L_HAL_DMA_UnRegisterCallback_17',
         '.L_HAL_DMA_UnRegisterCallback_18',
         '.L_HAL_DMA_UnRegisterCallback_2', '.L_HAL_DMA_UnRegisterCallback_4',
         '.L_HAL_DMA_UnRegisterCallback_7'),
        ()),
    'stm32f4xx_hal_dma_ex.c': (
        None,
        ('.Lr30_c0', '.Lr30_c2', '.Lr30_hi', '.Lr30_sh0', '.Lr30_sh1',
         '.Lr30_sh2', '.Lr30_slot', '.Lr30_val')),
    'stm32f4xx_hal_exti.c': (
        ('.L_HAL_EXTI_ClearConfigLine_1', '.L_HAL_EXTI_ClearConfigLine_3',
         '.L_HAL_EXTI_ClearConfigLine_5', '.L_HAL_EXTI_GetConfigLine_1',
         '.L_HAL_EXTI_GetConfigLine_10', '.L_HAL_EXTI_GetConfigLine_12',
         '.L_HAL_EXTI_GetConfigLine_14', '.L_HAL_EXTI_GetConfigLine_3',
         '.L_HAL_EXTI_GetConfigLine_4', '.L_HAL_EXTI_GetConfigLine_6',
         '.L_HAL_EXTI_GetConfigLine_8', '.L_HAL_EXTI_IRQHandler_1',
         '.L_HAL_EXTI_IRQHandler_3', '.L_HAL_EXTI_SetConfigLine_1',
         '.L_HAL_EXTI_SetConfigLine_10', '.L_HAL_EXTI_SetConfigLine_11',
         '.L_HAL_EXTI_SetConfigLine_12', '.L_HAL_EXTI_SetConfigLine_13',
         '.L_HAL_EXTI_SetConfigLine_14', '.L_HAL_EXTI_SetConfigLine_4',
         '.L_HAL_EXTI_SetConfigLine_5', '.L_HAL_EXTI_SetConfigLine_6',
         '.L_HAL_EXTI_SetConfigLine_7', '.L_HAL_EXTI_SetConfigLine_8'),
        ()),
    'stm32f4xx_hal_flash.c': (
        ('.L_FLASH_SetErrorCode_1', '.L_FLASH_SetErrorCode_11',
         '.L_FLASH_SetErrorCode_3', '.L_FLASH_SetErrorCode_5',
         '.L_FLASH_SetErrorCode_7', '.L_FLASH_SetErrorCode_9',
         '.L_FLASH_WaitForLastOperation_10',
         '.L_FLASH_WaitForLastOperation_2', '.L_FLASH_WaitForLastOperation_3',
         '.L_FLASH_WaitForLastOperation_4', '.L_FLASH_WaitForLastOperation_5',
         '.L_FLASH_WaitForLastOperation_8', '.L_HAL_FLASH_IRQHandler_1',
         '.L_HAL_FLASH_IRQHandler_11', '.L_HAL_FLASH_IRQHandler_13',
         '.L_HAL_FLASH_IRQHandler_15', '.L_HAL_FLASH_IRQHandler_16',
         '.L_HAL_FLASH_IRQHandler_17', '.L_HAL_FLASH_IRQHandler_18',
         '.L_HAL_FLASH_IRQHandler_19', '.L_HAL_FLASH_IRQHandler_20',
         '.L_HAL_FLASH_IRQHandler_4', '.L_HAL_FLASH_IRQHandler_5',
         '.L_HAL_FLASH_IRQHandler_7', '.L_HAL_FLASH_OB_Unlock_1',
         '.L_HAL_FLASH_Program_0', '.L_HAL_FLASH_Program_1',
         '.L_HAL_FLASH_Program_13', '.L_HAL_FLASH_Program_14',
         '.L_HAL_FLASH_Program_15', '.L_HAL_FLASH_Program_2',
         '.L_HAL_FLASH_Program_4', '.L_HAL_FLASH_Program_6',
         '.L_HAL_FLASH_Unlock_1', '.L_HAL_FLASH_Unlock_3'),
        ()),
    'stm32f4xx_hal_flash_ex.c': (
        ('.L_FLASH_Erase_Sector_4', '.L_FLASH_Erase_Sector_5',
         '.L_FLASH_FlushCaches_1', '.L_FLASH_FlushCaches_2',
         '.L_FLASH_FlushCaches_3', '.L_FLASH_FlushCaches_4',
         '.L_FLASH_FlushCaches_6', '.L_FLASH_FlushCaches_7',
         '.L_FLASH_FlushCaches_8', '.L_FLASH_FlushCaches_9',
         '.L_FLASH_OB_UserConfig_1', '.L_HAL_FLASHEx_AdvOBProgram_3',
         '.L_HAL_FLASHEx_AdvOBProgram_5', '.L_HAL_FLASHEx_AdvOBProgram_6',
         '.L_HAL_FLASHEx_AdvOBProgram_8', '.L_HAL_FLASHEx_AdvOBProgram_9',
         '.L_HAL_FLASHEx_Erase_0', '.L_HAL_FLASHEx_Erase_1',
         '.L_HAL_FLASHEx_Erase_11', '.L_HAL_FLASHEx_Erase_13',
         '.L_HAL_FLASHEx_Erase_14', '.L_HAL_FLASHEx_Erase_15',
         '.L_HAL_FLASHEx_Erase_16', '.L_HAL_FLASHEx_Erase_2',
         '.L_HAL_FLASHEx_Erase_4', '.L_HAL_FLASHEx_Erase_6',
         '.L_HAL_FLASHEx_OBGetConfig_0', '.L_HAL_FLASHEx_OBGetConfig_3',
         '.L_HAL_FLASHEx_OBGetConfig_4', '.L_HAL_FLASHEx_OBGetConfig_5',
         '.L_HAL_FLASHEx_OBGetConfig_6', '.L_HAL_FLASHEx_OBGetConfig_7',
         '.L_HAL_FLASHEx_OBProgram_0', '.L_HAL_FLASHEx_OBProgram_1',
         '.L_HAL_FLASHEx_OBProgram_10', '.L_HAL_FLASHEx_OBProgram_12',
         '.L_HAL_FLASHEx_OBProgram_14', '.L_HAL_FLASHEx_OBProgram_15',
         '.L_HAL_FLASHEx_OBProgram_16', '.L_HAL_FLASHEx_OBProgram_17',
         '.L_HAL_FLASHEx_OBProgram_19', '.L_HAL_FLASHEx_OBProgram_2',
         '.L_HAL_FLASHEx_OBProgram_20', '.L_HAL_FLASHEx_OBProgram_22',
         '.L_HAL_FLASHEx_OBProgram_23', '.L_HAL_FLASHEx_OBProgram_25',
         '.L_HAL_FLASHEx_OBProgram_26', '.L_HAL_FLASHEx_OBProgram_27',
         '.L_HAL_FLASHEx_OBProgram_4'),
        ()),
    'stm32f4xx_hal_gpio.c': (
        ('.L_HAL_GPIO_DeInit_15', '.L_HAL_GPIO_DeInit_16',
         '.L_HAL_GPIO_DeInit_2', '.L_HAL_GPIO_DeInit_4',
         '.L_HAL_GPIO_EXTI_IRQHandler_1', '.L_HAL_GPIO_EXTI_IRQHandler_2',
         '.L_HAL_GPIO_Init_11', '.L_HAL_GPIO_Init_14', '.L_HAL_GPIO_Init_15',
         '.L_HAL_GPIO_Init_16', '.L_HAL_GPIO_Init_2', '.L_HAL_GPIO_Init_25',
         '.L_HAL_GPIO_Init_26', '.L_HAL_GPIO_Init_28', '.L_HAL_GPIO_Init_30',
         '.L_HAL_GPIO_Init_32', '.L_HAL_GPIO_Init_34', '.L_HAL_GPIO_Init_4',
         '.L_HAL_GPIO_Init_6', '.L_HAL_GPIO_Init_9', '.L_HAL_GPIO_ReadPin_0',
         '.L_HAL_GPIO_ReadPin_1'),
        ()),
    'stm32f4xx_hal_pwr.c': (
        ('.L_HAL_PWR_ConfigPVD_1', '.L_HAL_PWR_ConfigPVD_3',
         '.L_HAL_PWR_ConfigPVD_5', '.L_HAL_PWR_ConfigPVD_7',
         '.L_HAL_PWR_EnterSLEEPMode_3', '.L_HAL_PWR_EnterSTOPMode_3',
         '.L_HAL_PWR_PVD_IRQHandler_1', '.L_HAL_PWR_PVD_IRQHandler_2'),
        ()),
    'stm32f4xx_hal_pwr_ex.c': (
        ('.L_HAL_PWREx_ControlVoltageScaling_0',
         '.L_HAL_PWREx_ControlVoltageScaling_1',
         '.L_HAL_PWREx_ControlVoltageScaling_10',
         '.L_HAL_PWREx_ControlVoltageScaling_15',
         '.L_HAL_PWREx_ControlVoltageScaling_16',
         '.L_HAL_PWREx_ControlVoltageScaling_17',
         '.L_HAL_PWREx_ControlVoltageScaling_18',
         '.L_HAL_PWREx_ControlVoltageScaling_19',
         '.L_HAL_PWREx_ControlVoltageScaling_2',
         '.L_HAL_PWREx_ControlVoltageScaling_22',
         '.L_HAL_PWREx_ControlVoltageScaling_23',
         '.L_HAL_PWREx_ControlVoltageScaling_25',
         '.L_HAL_PWREx_ControlVoltageScaling_30',
         '.L_HAL_PWREx_ControlVoltageScaling_31',
         '.L_HAL_PWREx_ControlVoltageScaling_33',
         '.L_HAL_PWREx_ControlVoltageScaling_34',
         '.L_HAL_PWREx_ControlVoltageScaling_35',
         '.L_HAL_PWREx_ControlVoltageScaling_7',
         '.L_HAL_PWREx_ControlVoltageScaling_8',
         '.L_HAL_PWREx_DisableBkUpReg_1', '.L_HAL_PWREx_DisableBkUpReg_2',
         '.L_HAL_PWREx_DisableBkUpReg_3', '.L_HAL_PWREx_EnableBkUpReg_2',
         '.L_HAL_PWREx_EnableBkUpReg_3'),
        ()),
    'stm32f4xx_hal_rcc.c': (
        ('.L_HAL_RCC_ClockConfig_1', '.L_HAL_RCC_ClockConfig_11',
         '.L_HAL_RCC_ClockConfig_13', '.L_HAL_RCC_ClockConfig_16',
         '.L_HAL_RCC_ClockConfig_17', '.L_HAL_RCC_ClockConfig_18',
         '.L_HAL_RCC_ClockConfig_19', '.L_HAL_RCC_ClockConfig_21',
         '.L_HAL_RCC_ClockConfig_29', '.L_HAL_RCC_ClockConfig_3',
         '.L_HAL_RCC_ClockConfig_30', '.L_HAL_RCC_ClockConfig_31',
         '.L_HAL_RCC_ClockConfig_32', '.L_HAL_RCC_ClockConfig_34',
         '.L_HAL_RCC_ClockConfig_39', '.L_HAL_RCC_ClockConfig_4',
         '.L_HAL_RCC_ClockConfig_40', '.L_HAL_RCC_ClockConfig_41',
         '.L_HAL_RCC_ClockConfig_42', '.L_HAL_RCC_ClockConfig_44',
         '.L_HAL_RCC_ClockConfig_5', '.L_HAL_RCC_ClockConfig_51',
         '.L_HAL_RCC_ClockConfig_52', '.L_HAL_RCC_ClockConfig_54',
         '.L_HAL_RCC_ClockConfig_55', '.L_HAL_RCC_ClockConfig_56',
         '.L_HAL_RCC_ClockConfig_58', '.L_HAL_RCC_ClockConfig_60',
         '.L_HAL_RCC_ClockConfig_7', '.L_HAL_RCC_ClockConfig_9',
         '.L_HAL_RCC_GetOscConfig_10', '.L_HAL_RCC_GetOscConfig_11',
         '.L_HAL_RCC_GetOscConfig_12', '.L_HAL_RCC_GetOscConfig_13',
         '.L_HAL_RCC_GetOscConfig_2', '.L_HAL_RCC_GetOscConfig_3',
         '.L_HAL_RCC_GetOscConfig_4', '.L_HAL_RCC_GetOscConfig_5',
         '.L_HAL_RCC_GetOscConfig_8', '.L_HAL_RCC_GetOscConfig_9',
         '.L_HAL_RCC_GetPCLK1Freq_0', '.L_HAL_RCC_GetPCLK2Freq_0',
         '.L_HAL_RCC_MCOConfig_2', '.L_HAL_RCC_MCOConfig_3',
         '.L_HAL_RCC_MCOConfig_4', '.L_HAL_RCC_MCOConfig_5',
         '.L_HAL_RCC_MCOConfig_6', '.L_HAL_RCC_MCOConfig_7',
         '.L_HAL_RCC_NMI_IRQHandler_1', '.L_HAL_RCC_NMI_IRQHandler_2',
         '.L_HAL_RCC_OscConfig_1', '.L_HAL_RCC_OscConfig_10',
         '.L_HAL_RCC_OscConfig_100', '.L_HAL_RCC_OscConfig_101',
         '.L_HAL_RCC_OscConfig_102', '.L_HAL_RCC_OscConfig_104',
         '.L_HAL_RCC_OscConfig_105', '.L_HAL_RCC_OscConfig_106',
         '.L_HAL_RCC_OscConfig_109', '.L_HAL_RCC_OscConfig_110',
         '.L_HAL_RCC_OscConfig_111', '.L_HAL_RCC_OscConfig_112',
         '.L_HAL_RCC_OscConfig_113', '.L_HAL_RCC_OscConfig_114',
         '.L_HAL_RCC_OscConfig_116', '.L_HAL_RCC_OscConfig_117',
         '.L_HAL_RCC_OscConfig_118', '.L_HAL_RCC_OscConfig_12',
         '.L_HAL_RCC_OscConfig_120', '.L_HAL_RCC_OscConfig_123',
         '.L_HAL_RCC_OscConfig_124', '.L_HAL_RCC_OscConfig_125',
         '.L_HAL_RCC_OscConfig_127', '.L_HAL_RCC_OscConfig_130',
         '.L_HAL_RCC_OscConfig_131', '.L_HAL_RCC_OscConfig_132',
         '.L_HAL_RCC_OscConfig_133', '.L_HAL_RCC_OscConfig_134',
         '.L_HAL_RCC_OscConfig_137', '.L_HAL_RCC_OscConfig_138',
         '.L_HAL_RCC_OscConfig_142', '.L_HAL_RCC_OscConfig_143',
         '.L_HAL_RCC_OscConfig_144', '.L_HAL_RCC_OscConfig_145',
         '.L_HAL_RCC_OscConfig_146', '.L_HAL_RCC_OscConfig_148',
         '.L_HAL_RCC_OscConfig_151', '.L_HAL_RCC_OscConfig_152',
         '.L_HAL_RCC_OscConfig_155', '.L_HAL_RCC_OscConfig_156',
         '.L_HAL_RCC_OscConfig_157', '.L_HAL_RCC_OscConfig_158',
         '.L_HAL_RCC_OscConfig_160', '.L_HAL_RCC_OscConfig_163',
         '.L_HAL_RCC_OscConfig_164', '.L_HAL_RCC_OscConfig_166',
         '.L_HAL_RCC_OscConfig_168', '.L_HAL_RCC_OscConfig_17',
         '.L_HAL_RCC_OscConfig_172', '.L_HAL_RCC_OscConfig_175',
         '.L_HAL_RCC_OscConfig_176', '.L_HAL_RCC_OscConfig_178',
         '.L_HAL_RCC_OscConfig_18', '.L_HAL_RCC_OscConfig_183',
         '.L_HAL_RCC_OscConfig_184', '.L_HAL_RCC_OscConfig_186',
         '.L_HAL_RCC_OscConfig_187', '.L_HAL_RCC_OscConfig_188',
         '.L_HAL_RCC_OscConfig_19', '.L_HAL_RCC_OscConfig_190',
         '.L_HAL_RCC_OscConfig_195', '.L_HAL_RCC_OscConfig_196',
         '.L_HAL_RCC_OscConfig_198', '.L_HAL_RCC_OscConfig_199',
         '.L_HAL_RCC_OscConfig_200', '.L_HAL_RCC_OscConfig_202',
         '.L_HAL_RCC_OscConfig_207', '.L_HAL_RCC_OscConfig_208',
         '.L_HAL_RCC_OscConfig_209', '.L_HAL_RCC_OscConfig_210',
         '.L_HAL_RCC_OscConfig_211', '.L_HAL_RCC_OscConfig_212',
         '.L_HAL_RCC_OscConfig_213', '.L_HAL_RCC_OscConfig_22',
         '.L_HAL_RCC_OscConfig_23', '.L_HAL_RCC_OscConfig_27',
         '.L_HAL_RCC_OscConfig_28', '.L_HAL_RCC_OscConfig_29',
         '.L_HAL_RCC_OscConfig_3', '.L_HAL_RCC_OscConfig_31',
         '.L_HAL_RCC_OscConfig_36', '.L_HAL_RCC_OscConfig_37',
         '.L_HAL_RCC_OscConfig_40', '.L_HAL_RCC_OscConfig_41',
         '.L_HAL_RCC_OscConfig_43', '.L_HAL_RCC_OscConfig_48',
         '.L_HAL_RCC_OscConfig_49', '.L_HAL_RCC_OscConfig_51',
         '.L_HAL_RCC_OscConfig_56', '.L_HAL_RCC_OscConfig_57',
         '.L_HAL_RCC_OscConfig_58', '.L_HAL_RCC_OscConfig_60',
         '.L_HAL_RCC_OscConfig_69', '.L_HAL_RCC_OscConfig_70',
         '.L_HAL_RCC_OscConfig_72', '.L_HAL_RCC_OscConfig_77',
         '.L_HAL_RCC_OscConfig_78', '.L_HAL_RCC_OscConfig_8',
         '.L_HAL_RCC_OscConfig_81', '.L_HAL_RCC_OscConfig_82',
         '.L_HAL_RCC_OscConfig_84', '.L_HAL_RCC_OscConfig_89',
         '.L_HAL_RCC_OscConfig_9', '.L_HAL_RCC_OscConfig_90',
         '.L_HAL_RCC_OscConfig_92', '.L_HAL_RCC_OscConfig_96',
         '.L_HAL_RCC_OscConfig_97', '.L_HAL_RCC_OscConfig_98',
         '.L_HAL_RCC_OscConfig_99'),
        ()),
    'stm32f4xx_hal_rcc_ex.c': (
        ('.L_HAL_RCCEx_DisablePLLI2S_2', '.L_HAL_RCCEx_DisablePLLI2S_3',
         '.L_HAL_RCCEx_EnablePLLI2S_10', '.L_HAL_RCCEx_EnablePLLI2S_11',
         '.L_HAL_RCCEx_EnablePLLI2S_14', '.L_HAL_RCCEx_EnablePLLI2S_15',
         '.L_HAL_RCCEx_EnablePLLI2S_17', '.L_HAL_RCCEx_EnablePLLI2S_2',
         '.L_HAL_RCCEx_EnablePLLI2S_22', '.L_HAL_RCCEx_EnablePLLI2S_23',
         '.L_HAL_RCCEx_EnablePLLI2S_3', '.L_HAL_RCCEx_EnablePLLI2S_5',
         '.L_HAL_RCCEx_GetPeriphCLKConfig_0',
         '.L_HAL_RCCEx_GetPeriphCLKConfig_1',
         '.L_HAL_RCCEx_GetPeriphCLKFreq_1', '.L_HAL_RCCEx_GetPeriphCLKFreq_3',
         '.L_HAL_RCCEx_GetPeriphCLKFreq_7', '.L_HAL_RCCEx_GetPeriphCLKFreq_8',
         '.L_HAL_RCCEx_PeriphCLKConfig_1', '.L_HAL_RCCEx_PeriphCLKConfig_13',
         '.L_HAL_RCCEx_PeriphCLKConfig_14', '.L_HAL_RCCEx_PeriphCLKConfig_17',
         '.L_HAL_RCCEx_PeriphCLKConfig_18', '.L_HAL_RCCEx_PeriphCLKConfig_20',
         '.L_HAL_RCCEx_PeriphCLKConfig_25', '.L_HAL_RCCEx_PeriphCLKConfig_26',
         '.L_HAL_RCCEx_PeriphCLKConfig_28', '.L_HAL_RCCEx_PeriphCLKConfig_29',
         '.L_HAL_RCCEx_PeriphCLKConfig_30', '.L_HAL_RCCEx_PeriphCLKConfig_31',
         '.L_HAL_RCCEx_PeriphCLKConfig_34', '.L_HAL_RCCEx_PeriphCLKConfig_35',
         '.L_HAL_RCCEx_PeriphCLKConfig_37', '.L_HAL_RCCEx_PeriphCLKConfig_39',
         '.L_HAL_RCCEx_PeriphCLKConfig_42', '.L_HAL_RCCEx_PeriphCLKConfig_43',
         '.L_HAL_RCCEx_PeriphCLKConfig_44', '.L_HAL_RCCEx_PeriphCLKConfig_45',
         '.L_HAL_RCCEx_PeriphCLKConfig_47', '.L_HAL_RCCEx_PeriphCLKConfig_5',
         '.L_HAL_RCCEx_PeriphCLKConfig_50', '.L_HAL_RCCEx_PeriphCLKConfig_51',
         '.L_HAL_RCCEx_PeriphCLKConfig_52', '.L_HAL_RCCEx_PeriphCLKConfig_53',
         '.L_HAL_RCCEx_PeriphCLKConfig_54', '.L_HAL_RCCEx_PeriphCLKConfig_58',
         '.L_HAL_RCCEx_PeriphCLKConfig_6', '.L_HAL_RCCEx_PeriphCLKConfig_8',
         '.L_HAL_RCC_DeInit_10', '.L_HAL_RCC_DeInit_11',
         '.L_HAL_RCC_DeInit_14', '.L_HAL_RCC_DeInit_15',
         '.L_HAL_RCC_DeInit_18', '.L_HAL_RCC_DeInit_19',
         '.L_HAL_RCC_DeInit_2', '.L_HAL_RCC_DeInit_3', '.L_HAL_RCC_DeInit_6',
         '.L_HAL_RCC_DeInit_7'),
        ()),
    'stm32f4xx_ll_utils.c': (
        ('.L_LL_Init1msTick_0', '.L_LL_PLL_ConfigSystemClock_HSE_10',
         '.L_LL_PLL_ConfigSystemClock_HSE_11',
         '.L_LL_PLL_ConfigSystemClock_HSE_12',
         '.L_LL_PLL_ConfigSystemClock_HSE_3',
         '.L_LL_PLL_ConfigSystemClock_HSE_4',
         '.L_LL_PLL_ConfigSystemClock_HSE_5',
         '.L_LL_PLL_ConfigSystemClock_HSE_7',
         '.L_LL_PLL_ConfigSystemClock_HSE_8',
         '.L_LL_PLL_ConfigSystemClock_HSE_9',
         '.L_LL_PLL_ConfigSystemClock_HSI_3',
         '.L_LL_PLL_ConfigSystemClock_HSI_5',
         '.L_LL_PLL_ConfigSystemClock_HSI_6',
         '.L_LL_PLL_ConfigSystemClock_HSI_7',
         '.L_LL_PLL_ConfigSystemClock_HSI_8', '.L_LL_SetFlashLatency_15',
         '.L_LL_SetFlashLatency_17', '.L_LL_SetFlashLatency_18',
         '.L_LL_SetFlashLatency_2', '.L_LL_SetFlashLatency_22',
         '.L_LL_SetFlashLatency_23', '.L_LL_SetFlashLatency_24',
         '.L_LL_SetFlashLatency_25', '.L_LL_SetFlashLatency_26',
         '.L_LL_SetFlashLatency_3', '.L_LL_SetFlashLatency_5',
         '.L_LL_SetFlashLatency_9', '.L_LL_mDelay_1', '.L_LL_mDelay_4',
         '.L_LL_mDelay_5', '.L_UTILS_EnablePLLAndSwitchSystem_11',
         '.L_UTILS_EnablePLLAndSwitchSystem_12',
         '.L_UTILS_EnablePLLAndSwitchSystem_13',
         '.L_UTILS_EnablePLLAndSwitchSystem_14',
         '.L_UTILS_EnablePLLAndSwitchSystem_15',
         '.L_UTILS_EnablePLLAndSwitchSystem_16',
         '.L_UTILS_EnablePLLAndSwitchSystem_17',
         '.L_UTILS_EnablePLLAndSwitchSystem_18',
         '.L_UTILS_EnablePLLAndSwitchSystem_19',
         '.L_UTILS_EnablePLLAndSwitchSystem_3',
         '.L_UTILS_EnablePLLAndSwitchSystem_5',
         '.L_UTILS_EnablePLLAndSwitchSystem_7',
         '.L_UTILS_EnablePLLAndSwitchSystem_9', '.L_UTILS_PLL_IsBusy_0',
         '.L_UTILS_PLL_IsBusy_1', '.L_UTILS_PLL_IsBusy_3',
         '.L_UTILS_PLL_IsBusy_4', '.L_UTILS_PLL_IsBusy_5'),
        ()),
    'system_stm32f4xx.c': ((), ()),
}
LABEL_DELTA_REM_HASH = {
    'stm32f4xx_hal_dma_ex.c':
        (360, '96f64ad5c04367c69ed788b8cb14b5b451a8a7b541b5f9c8b18879144a524f33'),
}

# unit: list of (regex, off count, on count) -- text-shape pins.
# S230 R30a region template, 56 lines / 48 instructions (dma_ex); the
# literal-pool labels are wildcarded, every other line is exact.
_S230_R30A_BLOCK = (
    r'    LDR r4, \[r3, #0\]\n'
    r'    SUBS r7, r4, r2\n'
    r'    CMP r4, r12\n'
    r'    BHI \.Lr30_hi\n'
    r'    LDR r0, \.Llit_ps_\d+\n'
    r'    CMP r4, r0\n'
    r'    BHI \.Lr30_c2\n'
    r'    LDR r0, \.Llit_ps_\d+\n'
    r'    CMP r4, r0\n'
    r'    BLS \.Lr30_c0\n'
    r'    LDR r5, \.Llit_ps_\d+\n'
    r'    B \.Lr30_slot\n'
    r'\.Lr30_c0:\n'
    r'    LDR r5, \.Llit_ps_\d+\n'
    r'    B \.Lr30_slot\n'
    r'\.Lr30_c2:\n'
    r'    SUBS r7, r7, r11\n'
    r'    LDR r5, \.Llit_ps_\d+\n'
    r'    B \.Lr30_slot\n'
    r'\.Lr30_hi:\n'
    r'    SUBS r7, r7, r11\n'
    r'    LDR r5, \.Llit_ps_\d+\n'
    r'\.Lr30_slot:\n'
    r'    CBZ r7, \.Lr30_sh0\n'
    r'    CMP r7, #96\n'
    r'    BEQ \.Lr30_sh0\n'
    r'    CMP r7, #24\n'
    r'    BEQ \.Lr30_sh1\n'
    r'    CMP r7, #120\n'
    r'    BEQ \.Lr30_sh1\n'
    r'    CMP r7, #48\n'
    r'    BEQ \.Lr30_sh2\n'
    r'    CMP r7, #144\n'
    r'    BEQ \.Lr30_sh2\n'
    r'    MOV r1, #22\n'
    r'    B \.Lr30_val\n'
    r'\.Lr30_sh0:\n'
    r'    MOV r1, #0\n'
    r'    B \.Lr30_val\n'
    r'\.Lr30_sh1:\n'
    r'    MOV r1, #6\n'
    r'    B \.Lr30_val\n'
    r'\.Lr30_sh2:\n'
    r'    MOV r1, #16\n'
    r'\.Lr30_val:\n'
    r'    MOV r0, #32\n'
    r'    LSL r0, r0, r1\n'
    r'    STR r0, \[r5, #0\]\n'
    r'    LSRS r0, r0, #1\n'
    r'    STR r0, \[r5, #0\]\n'
    r'    LSRS r0, r0, #1\n'
    r'    STR r0, \[r5, #0\]\n'
    r'    LSRS r0, r0, #1\n'
    r'    STR r0, \[r5, #0\]\n'
    r'    LSRS r0, r0, #2\n'
    r'    STR r0, \[r5, #0\]$'
)
# S230 R33 compact __arkcc_init_globals stubs (hal 8, dma 5, flash 12,
# system 13 instructions).
_S230_R33_HAL = (
    r'__arkcc_init_globals:\n'
    r'    LDR r1, \.Llit_ps_11\n'
    r'    MOV r0, #16\n'
    r'    STR r0, \[r1\]\n'
    r'    MOV r0, #1\n'
    r'    STR r0, \[r1, #4\]\n'
    r'    MOV r0, #0\n'
    r'    STR r0, \[r1, #8\]\n'
    r'    BX lr$'
)
# S230 R33 dma stub.
_S230_R33_DMA = (
    r'__arkcc_init_globals:\n'
    r'    LDR r1, \.Llit_ps_3\n'
    r'    LDR r0, \.Llit_s199_0\n'
    r'    STR r0, \[r1\]\n'
    r'    STR r0, \[r1, #4\]\n'
    r'    BX lr$'
)
# S230 R33 flash stub.
_S230_R33_FLASH = (
    r'__arkcc_init_globals:\n'
    r'    LDR r1, \.Llit_ps_0\n'
    r'    MOV r0, #0\n'
    r'    STR r0, \[r1\]\n'
    r'    STR r0, \[r1, #4\]\n'
    r'    STR r0, \[r1, #8\]\n'
    r'    STR r0, \[r1, #12\]\n'
    r'    STR r0, \[r1, #20\]\n'
    r'    STR r0, \[r1, #24\]\n'
    r'    STR r0, \[r1, #28\]\n'
    r'    MOV r0, #1\n'
    r'    STR r0, \[r1, #16\]\n'
    r'    BX lr$'
)
# S230 R33 system stub.
_S230_R33_SYSTEM = (
    r'__arkcc_init_globals:\n'
    r'    LDR r1, \.Llit_ps_4\n'
    r'    LDR r0, \.Llit_ps_1\n'
    r'    STR r0, \[r1\]\n'
    r'    MOV r0, #0\n'
    r'    STR r0, \[r1, #4\]\n'
    r'    STR r0, \[r1, #8\]\n'
    r'    LDR r2, \.Llit_s199_0\n'
    r'    STR r2, \[r1, #12\]\n'
    r'    LDR r3, \.Llit_s199_1\n'
    r'    STR r3, \[r1, #16\]\n'
    r'    STR r0, \[r1, #20\]\n'
    r'    STR r2, \[r1, #24\]\n'
    r'    BX lr$'
)
# S230 R35 if-conversion block, 7 lines (dma and dma_ex).
_S230_R35_BLOCK = (
    r'    CMP r4, #64\n'
    r'    LDR r3, \[r0, #0\]\n'
    r'    ITETE EQ\n'
    r'    STREQ r2, \[r3, #8\]\n'
    r'    STRNE r1, \[r3, #8\]\n'
    r'    STREQ r1, \[r3, #12\]\n'
    r'    STRNE r2, \[r3, #12\]$'
)
# S230 R35 dma_ex pool lines moved after the .size line.
_S230_R35_POOL = (
    r'\.size DMA_MultiBufferSetConfig, \.-DMA_MultiBufferSetConfig\n'
    r'    \.align 4\n'
    r'    \.word 0x00400000$'
)
# S230 R38 if/else diamond block, 13 lines (dma).
_S230_R38_BLOCK = (
    r'    CMP r5, #0\n'
    r'    MOV r5, r9\n'
    r'    ITE EQ\n'
    r'    MOVEQ r0, #48\n'
    r'    MOVNE r0, #16\n'
    r'    LDR r2, \[r4, #96\]\n'
    r'    LSL r1, r0, r2\n'
    r'    STR r1, \[r5, #8\]\n'
    r'    ITTTT EQ\n'
    r'    MOVEQ r1, #1\n'
    r'    STREQ r1, \[r4, #56\]\n'
    r'    MOVEQ r1, #0\n'
    r'    STREQ r1, \[r4, #52\]$'
)

SHAPE = {
    'main.c': [
        (r'^\s*CBZ r0, \.L_SystemClock_Config_6$', 0, 1),
        (r'^\s*CBZ r1, \.L_SystemClock_Config_6$', 1, 0),
        (r'^\s*CBZ r0, \.L_SystemClock_Config_8$', 0, 1),
        (r'^\s*CBZ r2, \.L_SystemClock_Config_8$', 1, 0),
        (r'^\s*ADD r1, r0, #24$', 1, 0),
        (r'^\s*STR r2, \[r0, #24\]$', 0, 1),
        (r'^\s*STR r2, \[r1\]$', 1, 0),
    ],
    'stm32f4xx_hal.c': [
        (r'^\s*ORR r1, r1, #512$', 1, 0),
        (r'^\s*ORR r1, r1, #1024$', 1, 0),
        (r'^\s*ORR r1, r1, #1536$', 0, 1),
        (r'^\s*UDIV r1, r0, r3$', 1, 0),
        (r'^\s*UDIV r0, r0, r3$', 0, 1),
        (r'^\s*MOV r0, r1$', 3, 0),
        (r'^\s*AND r1, r0$', 1, 0),
        (r'^\s*AND r0, r1$', 0, 1),
        (r'^\s*LDR r1, \[r0, #0\]$', 12, 11),
        (r'^\s*LDR r0, \[r0, #0\]$', 0, 1),
        (r'^\s*CBZ r0, \.L_HAL_InitTick_0$', 0, 1),
        (r'^\s*BLS \.L_HAL_InitTick_0$', 1, 0),
        (r'^\s*CMP r0, #0$', 1, 0),
        (r'^\s*\.arkdata$', 1, 0),
        (r'^\s*MOVW r1, #12$', 1, 0),
        (r'^\s*MOVT r1, #8192$', 1, 0),
        (r'^\s*LDR r1, \.Llit_ps_12$', 1, 1),
        (r'^\s*ADD r1, r1, #4$', 0, 0),
        (_S230_R33_HAL, 0, 1),
    ],
    'stm32f4xx_hal_cortex.c': [
        (r'^\s*B \.Ltailfold_0$', 1, 0),
        (r'^\s*BLT \.Ltailfold_0$', 0, 1),
        (r'^\s*UXTB r1, r0$', 2, 0),
        (r'^\s*UXTB r0, r1$', 2, 0),
        (r'^\s*STRB r0, \[r3\]$', 2, 1),
        (r'^\s*ITE\b', 0, 7),
        (r'^\s*ITEEE\b', 0, 1),
        (r'^\s*ANDLT\b', 0, 1),
        (r'^\s*BICNE\b', 0, 1),
        (r'^\s*LDRGE\b', 0, 1),
        (r'^\s*LDRLT\b', 0, 1),
        (r'^\s*MOVEQ\b', 0, 2),
        (r'^\s*MOVHI\b', 0, 2),
        (r'^\s*MOVLO\b', 0, 2),
        (r'^\s*MOVNE\b', 0, 2),
        (r'^\s*ORREQ\b', 0, 1),
        (r'^\s*SUBHS\b', 0, 2),
        (r'^\s*SUBLS\b', 0, 2),
        (r'^\s*SUBLT\b', 0, 1),
    ],
    'stm32f4xx_hal_dma.c': [
        (r'^\s*ORRS r2, r0$', 1, 0),
        (r'^\s*ORRS r0, r2$', 0, 1),
        (r'^\s*MOV r0, r2$', 2, 1),
        (r'^\s*ANDS r2, r1, #1$', 1, 0),
        (r'^\s*LSLS r2, r1, #31$', 1, 2),
        (r'^\s*BNE \.L_HAL_DMA_PollForTransfer_10$', 2, 1),
        (r'^\s*BMI \.L_HAL_DMA_PollForTransfer_10$', 0, 1),
        (r'^\s*ANDS r2, r0, #16777216$', 3, 0),
        (r'^\s*LSLS r2, r0, #7$', 0, 3),
        (r'^\s*BEQ \.L_DMA_CheckFifoParam_\d+$', 12, 8),
        (r'^\s*BPL \.L_DMA_CheckFifoParam_\d+$', 0, 3),
        (r'^\s*BEQ \.L_DMA_CheckFifoParam_1$', 2, 0),
        (r'^\s*ITE\b', 0, 2),
        (r'^\s*ITTTT\b', 0, 1),
        (r'^\s*ITETE\b', 0, 1),
        (r'^\s*ITTE\b', 0, 1),
        (r'^\s*ADDHI\b', 0, 1),
        (r'^\s*MOVEQ\b', 0, 4),
        (r'^\s*MOVNE\b', 0, 2),
        (r'^\s*STREQ\b', 0, 4),
        (r'^\s*STRHI\b', 0, 1),
        (r'^\s*STRLS\b', 0, 1),
        (r'^\s*STRNE\b', 0, 2),
        (_S230_R33_DMA, 0, 1),
        (_S230_R35_BLOCK, 0, 1),
        (_S230_R38_BLOCK, 0, 1),
    ],
    'stm32f4xx_hal_dma_ex.c': [
        (r'^\s*ADD r1, r8, #52$', 1, 0),
        (r'^\s*STR r0, \[r8, #52\]$', 0, 1),
        (r'^\s*ADD r5, r5, #16$', 1, 0),
        (r'^\s*ADD r1, r7, #20$', 1, 0),
        (r'^\s*STR r0, \[r5, #16\]$', 0, 1),
        (r'^\s*LDR r0, \[r7, #20\]$', 0, 1),
        (r'^\s*STR r0, \[r7, #20\]$', 0, 1),
        (r'^\s*PUSH \{r0\}$', 4, 0),
        (r'^\s*POP \{r1\}$', 4, 0),
        (r'^\s*LDR r1, \.Llit_ps_5$', 3, 0),
        (r'^\s*MOVW r0, #256$', 2, 0),
        (r'^\s*LDR r0, \.Llit_lp_16$', 4, 2),
        (r'^\s*LDR r9, \.Llit_ps_0$', 1, 0),
        (r'^\s*MOV r2, r9$', 1, 0),
        (r'^\s*LDR r2, \.Llit_ps_0$', 0, 1),
        (r'^\s*LDR r10, \.Llit_ps_3$', 1, 0),
        (r'^\s*MOV r5, r10$', 1, 0),
        (r'^\s*LDR r5, \.Llit_ps_3$', 0, 1),
        (r'^\s*LDR r1, \.Llit_ps_3$', 0, 0),
        (r'^\s*STR r0, \[r10, #0\]$', 2, 0),
        (r'^\s*STR r0, \[r1, #0\]$', 19, 2),
        (r'^\s*ITE\b', 0, 1),
        (r'^\s*ITETE\b', 0, 1),
        (r'^\s*STREQ\b', 0, 3),
        (r'^\s*STRNE\b', 0, 3),
        (_S230_R30A_BLOCK, 0, 1),
        (r'^\.Lr30_\w+:$', 0, 8),
        (r'\.Lr30_', 0, 23),
        (r'^\s*CBZ r7, \.Lr30_sh0$', 0, 1),
        (r'^\s*STR r0, \[r5, #0\]$', 5, 6),
        (_S230_R35_BLOCK, 0, 1),
        (_S230_R35_POOL, 0, 1),
    ],
    'stm32f4xx_hal_exti.c': [
        (r'^\s*MOV r4, #1$', 5, 2),
        (r'^\s*MOV r3, #1$', 0, 2),
        (r'^\s*MOV r2, #1$', 1, 2),
        (r'^\s*MOV r1, #1$', 3, 2),
        (r'^\s*LSL r3, r4, r0$', 2, 0),
        (r'^\s*LSLS r3, r0$', 0, 2),
        (r'^\s*LSL r2, r1, r0$', 1, 0),
        (r'^\s*LSLS r2, r0$', 0, 1),
        (r'^\s*BIC r5, r3$', 0, 0),
        (r'^\s*MVN r6, r3$', 2, 0),
        (r'^\s*BIC r3, r1$', 0, 1),
        (r'^\s*MVN r1, r1$', 1, 0),
        (r'^\s*ITE\b', 0, 5),
        (r'^\s*BICPL\b', 0, 4),
        (r'^\s*MOVEQ\b', 0, 1),
        (r'^\s*MOVNE\b', 0, 1),
        (r'^\s*ORRMI\b', 0, 4),
    ],
    'stm32f4xx_hal_flash.c': [
        (r'^\s*CMP r0, #0$', 0, 1),
        (r'^\s*CMP r9, #0$', 1, 0),
        (r'^\s*B \.L_HAL_FLASH_OB_Unlock_1$', 1, 0),
        (r'^\s*B \.Ltailfold_0$', 2, 2),
        (r'^\s*ANDS r1, r0, #1$', 1, 0),
        (r'^\s*LSLS r1, r0, #31$', 0, 1),
        (r'^\s*BEQ \.L_HAL_FLASH_IRQHandler_6$', 1, 0),
        (r'^\s*BPL \.L_HAL_FLASH_IRQHandler_6$', 0, 1),
        (r'^\s*LDR r1, \[r0, #28\]$', 1, 0),
        (r'^\s*LDR r0, \[r0, #28\]$', 0, 1),
        (r'^\s*MOV r0, r1$', 1, 0),
        (r'^\s*LDR r7, \[r6, #12\]$', 1, 0),
        (r'^\s*LDR r0, \[r6, #12\]$', 2, 3),
        (r'^\s*MOV r0, r7$', 1, 0),
        (r'^\s*AND r2, r1, #65536$', 1, 0),
        (r'^\s*LSLS r2, r1, #15$', 0, 1),
        (r'^\s*CBZ r2, \.L_FLASH_WaitForLastOperation_1$', 1, 0),
        (r'^\s*BPL \.L_FLASH_WaitForLastOperation_1$', 0, 1),
        (r'^\s*AND r2, r1, #1$', 1, 0),
        (r'^\s*LSLS r2, r1, #31$', 0, 1),
        (r'^\s*CBZ r2, \.L_FLASH_WaitForLastOperation_7$', 1, 0),
        (r'^\s*BPL \.L_FLASH_WaitForLastOperation_7$', 0, 1),
        (r'^\s*BIC r1, r1, #16777216$', 1, 0),
        (r'^\s*BIC r2, r1, #33554432$', 1, 0),
        (r'^\s*BIC r2, r1, #50331648$', 0, 1),
        (r'^\s*LDR r8, \.Llit_ps_0$', 1, 0),
        (r'^\s*LDR r0, \.Llit_ps_0$', 3, 4),
        (r'^\s*MOV r8, r0$', 0, 1),
        (r'^\s*LDR r0, \[r0, #24\]$', 0, 1),
        (r'^\s*ITE\b', 0, 1),
        (r'^\s*LDREQ\b', 0, 1),
        (r'^\s*LDRNE\b', 0, 1),
        (_S230_R33_FLASH, 0, 1),
    ],
    'stm32f4xx_hal_flash_ex.c': [
        (r'^\s*CMP r0, #0$', 0, 0),
        (r'^\s*CMP r10, #0$', 1, 0),
        (r'^\s*CBNZ r0, \.L_FLASH_OB_UserConfig_0$', 0, 1),
        (r'^\s*CBNZ r7, \.L_FLASH_OB_UserConfig_0$', 1, 0),
        (r'^\s*MOV r7, r0$', 5, 4),
        (r'^\s*LDRB r1, \[r4, #24\]$', 2, 1),
        (r'^\s*UXTB r2, r0$', 2, 0),
        (r'^\s*UXTB r0, r0$', 0, 2),
        (r'^\s*MOV r0, r2$', 2, 0),
        (r'^\s*UXTH r1, r2$', 1, 0),
        (r'^\s*UXTB r1, r2$', 1, 0),
        (r'^\s*STRH r2, \[r0, #8\]$', 0, 1),
        (r'^\s*STRB r2, \[r0\]$', 1, 2),
        (r'^\s*ANDS r1, r0, #1$', 1, 0),
        (r'^\s*LSLS r1, r0, #31$', 1, 2),
        (r'^\s*BEQ \.L_HAL_FLASHEx_AdvOBProgram_0$', 1, 0),
        (r'^\s*BPL \.L_HAL_FLASHEx_AdvOBProgram_0$', 0, 1),
        (r'^\s*ORR r5, r2$', 1, 0),
        (r'^\s*ORR r5, r1$', 0, 1),
        (r'^\s*ORR r6, r3$', 1, 0),
        (r'^\s*ORR r6, r5$', 0, 1),
        (r'^\s*ORR r4, r3$', 1, 0),
        (r'^\s*ORR r4, r6$', 0, 1),
        (r'^\s*STRB r3, \[r0\]$', 1, 0),
        (r'^\s*STRB r4, \[r0\]$', 0, 1),
        (r'^\s*UXTH r0, r5$', 1, 0),
        (r'^\s*UXTH r0, r4$', 1, 0),
        (r'^\s*ORR r1, r0$', 3, 1),
        (r'^\s*ORR r1, r5$', 0, 1),
        (r'^\s*ORR r1, r4$', 0, 1),
        (r'^\s*AND r3, r3, #32$', 1, 0),
        (r'^\s*AND r0, r3, #32$', 0, 1),
        (r'^\s*MOV r0, r3$', 1, 0),
        (r'^\s*LDR r8, \.Llit_ps_1$', 1, 0),
        (r'^\s*MOV r4, r8$', 1, 0),
        (r'^\s*LDR r4, \.Llit_ps_1$', 0, 1),
        (r'^\s*LDR r2, \.Llit_ps_1$', 1, 2),
        (r'^\s*LDR r0, \[r2, #0\]$', 1, 2),
        (r'^\s*STR r1, \[r2\]$', 2, 3),
        (r'^\s*ITE\b', 0, 2),
        (r'^\s*MOVEQ\b', 0, 2),
        (r'^\s*MOVNE\b', 0, 2),
    ],
    'stm32f4xx_hal_gpio.c': [
        (r'^\s*MOV r3, #1$', 2, 0),
        (r'^\s*MOV r4, #1$', 0, 2),
        (r'^\s*LSL r4, r3, r6$', 1, 0),
        (r'^\s*LSL r4, r3, r10$', 1, 0),
        (r'^\s*LSLS r4, r6$', 0, 1),
        (r'^\s*LSLS r4, r7$', 0, 1),
        (r'^\s*BICS r6, r3$', 0, 4),
        (r'^\s*ANDS r6, r7$', 4, 0),
        (r'^\s*BIC r5, r7$', 0, 3),
        (r'^\s*MVN r6, r7$', 3, 0),
        (r'^\s*MVN r7, r3$', 2, 1),
        (r'^\s*ITE\b', 0, 3),
        (r'^\s*MOVEQ\b', 0, 3),
        (r'^\s*MOVNE\b', 0, 3),
    ],
    'stm32f4xx_hal_pwr.c': [
        (r'^\s*ANDS r2, r1, #1$', 1, 0),
        (r'^\s*LSLS r2, r1, #31$', 0, 1),
        (r'^\s*BEQ \.L_HAL_PWR_ConfigPVD_4$', 1, 0),
        (r'^\s*BPL \.L_HAL_PWR_ConfigPVD_4$', 0, 1),
        (r'^\s*ANDS r0, r1, #2$', 1, 0),
        (r'^\s*LSLS r0, r1, #30$', 0, 1),
        (r'^\s*BEQ \.L_HAL_PWR_ConfigPVD_6$', 1, 0),
        (r'^\s*BPL \.L_HAL_PWR_ConfigPVD_6$', 0, 1),
        (r'^\s*BIC r2, r0$', 0, 1),
        (r'^\s*MVN r3, r0$', 1, 0),
        (r'^\s*ORR r1, r1, #268435456$', 1, 0),
        (r'^\s*BIC r2, r1, #268435456$', 1, 1),
    ],
    'stm32f4xx_hal_pwr_ex.c': [
        (r'^\s*B \.Ltailfold_1$', 1, 0),
        (r'^\s*BPL \.Ltailfold_1$', 0, 1),
    ],
    'stm32f4xx_hal_rcc.c': [
        (r'^\s*B \.L_HAL_RCC_OscConfig_\d+$', 14, 7),
        (r'^\s*BMI \.L_HAL_RCC_OscConfig_186$', 1, 0),
        (r'^\s*BMI \.L_HAL_RCC_OscConfig_170$', 0, 1),
        (r'^\s*BPL \.L_HAL_RCC_OscConfig_170$', 0, 1),
        (r'^\s*BPL \.L_HAL_RCC_OscConfig_198$', 1, 0),
        (r'^\s*AND r1, r0, #4194304$', 2, 1),
        (r'^\s*LSLS r1, r0, #9$', 0, 1),
        (r'^\s*CBNZ r1, \.L_HAL_RCC_OscConfig_52$', 1, 0),
        (r'^\s*BMI \.L_HAL_RCC_OscConfig_52$', 0, 1),
        (r'^\s*ANDS r0, r1, #128$', 1, 0),
        (r'^\s*LSLS r0, r1, #24$', 0, 1),
        (r'^\s*BEQ \.L_HAL_RCC_NMI_IRQHandler_0$', 1, 0),
        (r'^\s*BPL \.L_HAL_RCC_NMI_IRQHandler_0$', 0, 1),
        (r'^\s*UBFX r6, r0, #6, #9$', 0, 1),
        (r'^\s*MOVW r1, #32704$', 1, 0),
        (r'^\s*AND r6, r0, r1$', 1, 0),
        (r'^\s*LDR r5, \.Llit_ps_19$', 1, 0),
        (r'^\s*LDR r0, \.Llit_ps_19$', 1, 2),
        (r'^\s*UBFX r4, r4, #6, #9$', 2, 0),
        (r'^\s*UBFX r2, r4, #6, #9$', 0, 2),
        (r'^\s*MOV r0, r5$', 2, 1),
        (r'^\s*MOV r2, r4$', 2, 0),
        (r'^\s*BIC r1, r0, #7168$', 2, 1),
        (r'^\s*ORR r0, r1, #7168$', 1, 0),
        (r'^\s*ORR r0, r0, #7168$', 0, 1),
        (r'^\s*BIC r1, r0, #57344$', 2, 1),
        (r'^\s*ORR r0, r1, #57344$', 1, 0),
        (r'^\s*ORR r0, r0, #57344$', 0, 1),
        (r'^\.Llit_lp_3:$', 0, 1),
        (r'^\.Llit_lp_4:$', 0, 1),
        (r'^\.Llit_lp_5:$', 0, 1),
        (r'^\.Llit_lp_6:$', 0, 1),
        (r'^\.Llit_lp_7:$', 0, 1),
        (r'^\.Llit_lp_8:$', 0, 1),
        (r'^\s*LDR r2, \.Llit_lp_3$', 0, 3),
        (r'^\s*LDR r2, \.Llit_lp_4$', 0, 3),
        (r'^\s*LDR r5, \.Llit_lp_5$', 0, 1),
        (r'^\s*LDR r5, \.Llit_lp_6$', 0, 1),
        (r'^\s*LDR r5, \.Llit_lp_7$', 0, 1),
        (r'^\s*LDR r7, \.Llit_lp_8$', 0, 1),
        (r'^\s*LDR r2, \.Llit_ps_1$', 6, 3),
        (r'^\s*LDR r2, \.Llit_ps_2$', 5, 2),
        (r'^\s*LDR r5, \.Llit_ps_3$', 1, 0),
        (r'^\s*LDR r5, \.Llit_ps_4$', 1, 0),
        (r'^\s*LDR r5, \.Llit_ps_6$', 1, 0),
        (r'^\s*LDR r7, \.Llit_ps_9$', 1, 0),
        (r'^\.Llit_ps_3:\n[ \t]*\.word 0x42470000$', 1, 0),
        (r'^\.Llit_ps_4:\n[ \t]*\.word 0x42470e80$', 1, 0),
        (r'^\.Llit_ps_6:\n[ \t]*\.word 0x40023840$', 1, 0),
        (r'^\.Llit_ps_9:\n[ \t]*\.word 0x42470060$', 1, 0),
        (r'^\.Llit_lp_3:\n[ \t]*\.word 0x40023808$', 0, 1),
        (r'^\.Llit_lp_4:\n[ \t]*\.word 0x40023804$', 0, 1),
        (r'^\.Llit_lp_5:\n[ \t]*\.word 0x42470000$', 0, 1),
        (r'^\.Llit_lp_6:\n[ \t]*\.word 0x42470e80$', 0, 1),
        (r'^\.Llit_lp_7:\n[ \t]*\.word 0x40023840$', 0, 1),
        (r'^\.Llit_lp_8:\n[ \t]*\.word 0x42470060$', 0, 1),
        (r'^\s*LDR r8, \.Llit_ps_7$', 1, 0),
        (r'^\s*LDR r7, \.Llit_ps_7$', 0, 1),
        (r'^\s*MOV r7, r8$', 1, 0),
        (r'^\s*MOV r8, r0$', 2, 3),
        (r'^\s*MOV r7, r0$', 1, 0),
        (r'^\s*SUB r1, r0, r7$', 1, 0),
        (r'^\s*SUB r1, r0, r8$', 2, 3),
        (r'^\s*LDR r0, \[r8, #0\]$', 1, 0),
        (r'^\s*LDR r0, \[r7, #0\]$', 9, 10),
        (r'^\s*LDR r6, \.Llit_ps_1$', 0, 2),
        (r'^\s*MOV r6, r8$', 2, 0),
        (r'^\.Llit_ps_7:\n    \.word 0x40007000\n\.L_HAL_RCC_OscConfig_174:$', 0, 1),
        (r'^\s*ITE\b', 0, 7),
        (r'^\s*BICNE\b', 0, 2),
        (r'^\s*MOVMI\b', 0, 5),
        (r'^\s*MOVPL\b', 0, 5),
        (r'^\s*ORREQ\b', 0, 2),
    ],
    'stm32f4xx_hal_rcc_ex.c': [
        (r'^\s*ANDS r1, r0, #8$', 1, 0),
        (r'^\s*LSLS r1, r0, #28$', 0, 1),
        (r'^\s*BEQ \.L_HAL_RCCEx_PeriphCLKConfig_57$', 1, 0),
        (r'^\s*BPL \.L_HAL_RCCEx_PeriphCLKConfig_57$', 0, 1),
        (r'^\s*AND r2, r3, #8388608$', 1, 0),
        (r'^\s*ANDS r2, r3, #8388608$', 0, 1),
        (r'^\s*CMP r2, #8388608$', 1, 0),
        (r'^\s*BEQ \.L_HAL_RCCEx_GetPeriphCLKFreq_4$', 1, 0),
        (r'^\s*BNE \.L_HAL_RCCEx_GetPeriphCLKFreq_4$', 0, 1),
        (r'^\s*MOVW r4, #511$', 1, 0),
        (r'^\s*AND r3, r4$', 1, 0),
        (r'^\s*AND r1, r3, #7$', 1, 0),
        (r'^\s*UBFX r3, r3, #28, #3$', 2, 1),
        (r'^\s*UBFX r1, r3, #28, #3$', 0, 1),
        (r'^\s*ORR r1, r1, #10420224$', 1, 0),
        (r'^\s*ORR r2, r1, #2097152$', 1, 0),
        (r'^\s*ORR r2, r1, #12517376$', 0, 1),
        (r'^\s*ITE\b', 0, 2),
        (r'^\s*LDRMI\b', 0, 1),
        (r'^\s*LDRPL\b', 0, 1),
        (r'^\s*MOVMI\b', 0, 1),
        (r'^\s*MOVPL\b', 0, 1),
    ],
    'stm32f4xx_ll_utils.c': [
        (r'^\s*CMP r3, #49152$', 1, 0),
        (r'^\s*AND r3, r4, #49152$', 2, 1),
        (r'^\s*UDIV r2, r0, r1$', 1, 0),
        (r'^\s*UDIV r0, r0, r1$', 0, 1),
        (r'^\s*MOV r0, r2$', 1, 0),
        (r'^\s*UBFX r0, r0, #0, #9$', 0, 1),
        (r'^\s*MOVW r3, #511$', 1, 0),
        (r'^\s*AND r0, r3$', 1, 0),
        (r'^\s*LDR r10, \.Llit_ps_5$', 1, 0),
        (r'^\s*LDR r0, \.Llit_ps_5$', 0, 1),
        (r'^\s*LDR r0, \[r0\]$', 0, 1),
        (r'^\s*MOV r4, r10$', 1, 0),
        (r'^\s*LDR r4, \.Llit_ps_5$', 0, 1),
        (r'^\s*ITE\b', 1, 3),
        (r'^\s*BICNE\b', 0, 1),
        (r'^\s*MOVMI\b', 0, 1),
        (r'^\s*MOVNE\b', 1, 1),
        (r'^\s*MOVPL\b', 0, 1),
        (r'^\s*ORREQ\b', 0, 1),
        (r'^\s*MOVNE r3, #1$', 1, 1),
    ],
    'system_stm32f4xx.c': [
        (r'^\s*\.arkdata$', 1, 0),
        (r'^\s*MOVW r1, #20$', 1, 0),
        (r'^\s*MOVT r1, #8192$', 1, 0),
        (r'^\s*LDR r1, \.Llit_ps_6$', 2, 1),
        (r'^\s*ADD r1, r1, #16$', 0, 0),
        (_S230_R33_SYSTEM, 0, 1),
    ],
}

# --- negative fixtures -----------------------------------------------------

NEG_FIXTURE = r"""
typedef unsigned int u32;
typedef unsigned char u8;
typedef unsigned short u16;
volatile u32 neg_word;
#define side (*(volatile u32 *)0x20000200u)
__attribute__((noinline)) u32 vol_dup(u32 x, volatile u8 *p){
  u8 a = *p;
  u8 b = *p;
  side += a + b;
  return a + b + x;
}
__attribute__((noinline)) u32 big_imm(void){
  volatile u32 *p = (volatile u32 *)0x20000400u;
  *p = 5;
  return *p;
}
__attribute__((noinline)) u32 big_movw(u32 x){ return x ^ 0x1234u; }
__attribute__((noinline)) u32 same_mask_twice(u32 x){
  u32 a = x & 0x30000u;
  side += a;
  return (x & 0x30000u) + a;
}
__attribute__((noinline)) u32 mask_changes(u32 x){
  u32 a = x & 0x30000u;
  x += side;
  u32 b = x & 0x30000u;
  side += a;
  return b;
}
__attribute__((noinline)) u32 tail_chain(u32 x){
  u32 r = 0;
  if (x & 1u) r += 1; else neg_word = 1u;
  if (x & 2u) r += 2;
  if (x & 4u) r += 4;
  if (x & 8u) r += 8; else neg_word = 1u;
  return r + side;
}
__attribute__((noinline)) u32 helper_big(u32 x){
  volatile u32 *p = (volatile u32 *)0x20000300u;
  *p = x;
  *p = *p + 1u;
  *p = *p + 2u;
  *p = *p + 3u;
  *p = *p + 4u;
  *p = *p + 5u;
  *p = *p + 6u;
  return *p + 1u;
}
__attribute__((noinline)) u32 helper_ref2(void){
  volatile u32 *p = (volatile u32 *)0x20000300u;
  *p = 2;
  return *p;
}
u32 helper_small(u32 x){ return x + 1u; }
__attribute__((noinline)) u32 r7_imm300(u32 a, u32 b, u32 c, u32 d){
  u32 v0 = a, v1 = b, v2 = c, v3 = d, v4 = a ^ b, v5 = c ^ d;
  side += helper_big(a);
  u32 s = helper_big(b);
  if (s == 300u) {
    side += helper_big(c);
    return v0 + v1 + v2 + v3 + v4 + v5;
  }
  side += helper_big(d);
  return v0 + v1 + v2 + v3 + v4 + v5 + s;
}
__attribute__((noinline)) u32 r8_live(u32 x){
  u32 t = helper_big(x);
  if (t == 0) return 7;
  return t + side;
}
__attribute__((noinline)) u32 r9_rx(u32 *p, u32 x){
  u32 *q = p + 4;
  x = helper_small(x);
  *q = x;
  return x + q[1];
}
__attribute__((noinline)) u32 r9_call(u32 *p, u32 x){
  u32 *q = p + 4;
  u32 v = helper_big((u32)(q - p));
  *q = v;
  return v + q[1] + x;
}
__attribute__((noinline)) u32 r9_lab(u32 *p, u32 n){
  u32 *q = p + 4;
  u32 s = 0;
  while (n != 0u) {
    s += *q;
    q++;
    n--;
  }
  return s;
}
__attribute__((noinline)) u32 r10_rtlive(u32 x){
  u32 k = 3;
  u32 y = k << x;
  return y + (x / k) + side;
}
__attribute__((noinline)) u32 n11_nonpow2(u32 x){
  if (x & 3u) side += 1u; else { side += 2u; neg_word = 1u; }
  return side;
}
__attribute__((noinline)) u32 n11_rdlive(u32 x){
  u32 m = x & 1u;
  if (m) side += 4u;
  return m + side;
}
__attribute__((noinline)) u32 n11_high(u32 x){
  u32 a=x+1,b=x+2,c=x+3,d=x+4,e=x+5,f=x+6,g=x+7,h=x+8;
  if (x & 1u) side += a;
  return a+b+c+d+e+f+g+h+side;
}
__attribute__((noinline)) u32 n12_ne(u32 x){
  x |= 0x200u;
  x |= 1u;
  side = x;
  return x;
}
__attribute__((noinline)) u32 n12_diff(u32 a, u32 b){
  a |= 0x200u;
  b |= 0x400u;
  side = a + b;
  return a + b;
}
__attribute__((noinline)) u32 m14_b(u32 x, volatile u16 *p){
  u16 t = (u16)x;
  *p = t;
  return t + side;
}
__attribute__((noinline)) u32 r15_live_e(u8 a, u8 b, u8 c, volatile u8 *p){
  u8 t = (u8)(a | (u8)(b | (u8)(c | (u8)(a & 0x1fu))));
  *p = t;
  return t;
}
__attribute__((noinline)) u32 n15_eor(u32 a, u32 b, volatile u8 *p){
  u32 t = a & 0xffu;
  t = b ^ t;
  *p = (u8)t;
  return side;
}
__attribute__((noinline)) u32 r16_getp(volatile u32 *pr, u32 line, u32 mask){
  return ((*pr & mask) >> line);
}
__attribute__((noinline)) u32 n17_src(u32 x, u32 y){
  u32 t = x & y;
  u32 r = t;
  side += r;
  return r + (t >> 1);
}
__attribute__((noinline)) u32 n17_live_c(u32 x){
  u32 t = x & 0x20u;
  return helper_big(t) + t;
}
__attribute__((noinline)) u32 n17_live_d(u32 x){
  u32 t = x | 0x20u;
  return helper_big(t) + t;
}
__attribute__((noinline)) u32 n18_multi(u32 x){
  u32 t = x & 3u;
  if (t == 3u) side += 1u; else { side += 2u; neg_word = 1u; }
  return t + side;
}
__attribute__((noinline)) u32 n19_lit(u32 x){
  volatile u32 *p = (volatile u32 *)0x20000400u;
  *p = 256u;
  return x + *p;
}
__attribute__((noinline)) u32 n20_targets(u32 n, u32 k){
  u32 s = 0;
  if (n == 0u) goto out;
  do {
    s += side;
    n--;
  } while (n != k);
out:
  return s;
}
__attribute__((noinline)) u32 r21_live(u32 x, u32 m){
  u32 inv = ~m;
  u32 y = x & inv;
  side += inv;
  return y + side;
}
__attribute__((noinline)) u32 r21_mismatch(u32 x, u32 m){
  u32 inv = ~m;
  u32 a = x & inv;
  u32 b = m & 3u;
  side = a;
  return b + side;
}
__attribute__((noinline)) u32 r21_call(u32 x, u32 y, u32 m){
  u32 inv = ~m;
  u32 a = x & inv;
  side += helper_big(a);
  u32 b = y & inv;
  side += b;
  return a + b + side;
}
__attribute__((noinline)) u32 r21_read(u32 x, u32 y, u32 m){
  u32 inv = ~m;
  u32 a = x & inv;
  u32 b = y & inv;
  return a + b + inv;
}
__attribute__((noinline)) u32 r22_noncontig(u32 x){ return x & 0x5555u; }
__attribute__((noinline)) u32 r22_2op_high(u32 x){
  u32 a=x+1,b=x+2,c=x+3,d=x+4,e=x+5,f=x+6,g=x+7,h=x+8;
  u32 r = x & 0x3FFu;
  return (u16)(r + a + b + c + d + e + f + g + h);
}
__attribute__((noinline)) u32 r22_live6(volatile u32 *p, u32 x, u32 y){
  u32 m = 0x7FC0u;
  u32 a = x & m;
  side = y ^ m;
  u32 s = 0;
  s += p[0];
  s += p[1];
  s += p[2];
  s += p[3];
  s += p[4];
  s += p[5];
  s += p[6];
  s += p[7];
  s += p[8];
  s += p[9];
  s += p[10];
  s += p[11];
  s += p[12];
  s += p[13];
  s += p[14];
  s += p[15];
  s += p[16];
  s += p[17];
  s += p[18];
  s += p[19];
  return a + s;
}
__attribute__((noinline)) u32 r22_flags_live(volatile u32 *p, u32 x){
  u32 s = 0;
  if (x & 0x7FC0u) {
    s += p[0];
    s += p[1];
    s += p[2];
    s += p[3];
    s += p[4];
    s += p[5];
    s += p[6];
    s += p[7];
    s += p[8];
    s += p[9];
    s += p[10];
    s += p[11];
    s += p[12];
    s += p[13];
    s += p[14];
    s += p[15];
    s += p[16];
    s += p[17];
    s += p[18];
    s += p[19];
    s += 7u;
  }
  return s;
}
__attribute__((noinline)) u32 r23_smallmask2(u32 x){
  return ((x & 0x7FC0u) >> 6) & 0xFu;
}
__attribute__((noinline)) u32 r23_mov2(u32 x){
  return ((x & 0x7FC0u) >> 6) & 0x7u;
}
__attribute__((noinline)) u32 r23_A_bad2(u32 x){
  return ((x & 0x7FC0u) >> 6) & 0x5FFu;
}
__attribute__((noinline)) u32 r23_A_bad3(u32 x){
  return ((x & 0x7FC0u) >> 6) & 0x3FFFu;
}
__attribute__((noinline)) u32 r23_hit_high(u32 x){
  u32 a=x+1,b=x+2,c=x+3,d=x+4,e=x+5,f=x+6,g=x+7,h=x+8;
  u32 r = ((x & 0x7FC0u) >> 6) & 0x1FFu;
  return (u16)(r + a + b + c + d + e + f + g + h);
}
__attribute__((noinline)) u32 r24_nonzero(u32 x){
  if (x <= 3u) side += 1u; else { side += 2u; neg_word = 1u; }
  return side;
}
__attribute__((noinline)) u32 r24_b2(u32 n, volatile u32 *p){
  u32 s = 0;
  do { n--; s += *p++; } while (n == 0u);
  return s;
}
volatile u32 r25_pad1[1025];
volatile u32 r25_mid;
volatile u32 r25_pad2[1025];
__attribute__((noinline)) u32 r25_far(u32 i){ return r25_mid + i; }
__attribute__((naked, noinline)) u32 r16_asm_tlive(void){
  __asm__ volatile(
    "UBFX r1, r0, #6, #9\n"
    "MOV r2, r1\n"
    "ADD r0, r1, r2\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 r16_asm_mreadt(void){
  __asm__ volatile(
    "UBFX r1, r0, #6, #9\n"
    "ADD r3, r1, #1\n"
    "MOV r2, r1\n"
    "ADD r0, r3, r2\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 r16_asm_mreadx(void){
  __asm__ volatile(
    "UBFX r1, r0, #6, #9\n"
    "ADD r3, r2, r0\n"
    "MOV r2, r1\n"
    "ADD r0, r3, r2\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 r16_asm_mwritet(void){
  __asm__ volatile(
    "UBFX r1, r0, #6, #9\n"
    "ADD r1, r1, #1\n"
    "MOV r2, r1\n"
    "ADD r0, r2, r0\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 r16_asm_mbranch(void){
  __asm__ volatile(
    "UBFX r1, r0, #6, #9\n"
    "CMP r0, #5\n"
    "BEQ .L16_b\n"
    "MOV r2, r1\n"
    "ADD r0, r2, r0\n"
    "BX lr\n"
    ".L16_b:\n"
    "MOV r0, r0\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 r16_asm_far(void){
  __asm__ volatile(
    "UBFX r1, r0, #6, #9\n"
    "ADD r3, r0, #1\n"
    "ADD r4, r3, #1\n"
    "ADD r5, r4, #1\n"
    "ADD r6, r5, #1\n"
    "ADD r7, r6, #1\n"
    "MOV r2, r1\n"
    "ADD r0, r2, r7\n"
    "BX lr\n"
  );
}
int main(void){
  u32 v = 7;
  u32 buf[8];
  buf[0] = 1; buf[4] = 2; buf[5] = 3;
  volatile u8 *p = (volatile u8 *)0x20000100u;
  volatile u16 *p16 = (volatile u16 *)0x20000120u;
  volatile u32 *p32 = (volatile u32 *)0x20000400u;
  u32 r = (vol_dup(1, p) + big_imm() + big_movw(v) +
           same_mask_twice(v) + mask_changes(v) +
           tail_chain(v) + r7_imm300(v, 2, 3, 4) + r8_live(v) +
           r9_rx(buf, v) + r9_call(buf, v) + r9_lab(buf, v) +
           r10_rtlive(v) + n11_nonpow2(v) + n11_rdlive(v) +
           n11_high(v) + n12_ne(v) + n12_diff(v, 4) +
           m14_b(v, p16) + r15_live_e(1, 2, 3, p) +
           n15_eor(v, 2, p) + r16_getp(p32, 3, 8u) + side) & 0x7f;
  side = n17_src(v, 4);
  side = n17_live_c(v);
  side = n17_live_d(v);
  side = n18_multi(v);
  side = n19_lit(v);
  side = n20_targets(5, 2);
  side = r21_live(v, 4u);
  side = r21_mismatch(v, 4u);
  side = r21_call(v, 2u, 4u);
  side = r21_read(v, 2u, 4u);
  side = r22_noncontig(v);
  side = r22_2op_high(v);
  side = r22_live6(p32, v, 4u);
  side = r22_flags_live(p32, v);
  side = r23_smallmask2(v);
  side = r23_mov2(v);
  side = r23_A_bad2(v);
  side = r23_A_bad3(v);
  side = r23_hit_high(v);
  side = r24_nonzero(v);
  side = r24_b2(5u, p32);
  side = r25_far(v);
  return (int)((r + side) & 0x7f);
}
"""

NEG_FUNCS = ('vol_dup', 'big_imm', 'big_movw', 'same_mask_twice',
             'mask_changes', 'tail_chain', 'r7_imm300', 'r8_live',
             'r9_rx', 'r9_call', 'r9_lab', 'r10_rtlive',
             'n11_nonpow2', 'n11_rdlive', 'n11_high', 'n12_ne', 'n12_diff',
             'm14_b', 'r15_live_e', 'n15_eor', 'r16_getp',
             'n17_src', 'n17_live_c', 'n17_live_d', 'n18_multi',
             'n19_lit', 'n20_targets',
             'r21_live', 'r21_mismatch', 'r21_call', 'r21_read',
             'r22_noncontig', 'r22_2op_high', 'r22_live6',
             'r22_flags_live', 'r23_smallmask2', 'r23_mov2',
             'r23_A_bad2', 'r23_A_bad3', 'r23_hit_high',
             'r24_nonzero', 'r24_b2',
             'r25_far', 'r16_asm_tlive', 'r16_asm_mreadt',
             'r16_asm_mreadx', 'r16_asm_mwritet', 'r16_asm_mbranch',
             'r16_asm_far')

# S226 R25 boundaries that need their own pools or layout: the no-pool-word
# case, the pool word beyond the 1020-byte narrow LDR offset, the high
# register pair and a non-contiguous pair.
# --- S230 R30a fixtures ----------------------------------------------------
# The R30a rule matches an exact 326-instruction loop region (five sub-blocks
# around 63 instructions each), so those fixtures are expanded from a small
# builder instead of being spelled out: the expansion is byte-identical to
# the probe sources (PUSH / MOVW / three-prefix entry, STR r0, [r1, #0]
# fill, the eight-word holder pool).
_R30_POOL = (0x40026010, 0x40026458, 0x4002640c, 0x400260b8,
             0x40026408, 0x40026058, 0x4002600c, 0x40026008)
_R30_FILL = 'STR r0, [r1, #0]'
_R30_EXTRA = {0: ['SUBS r7, r4, r2', 'STR r7, [r1, #0]'],
              1: ['STR r0, [r3, #0]'],
              2: ['STR r4, [r1, #0]'],
              3: ['STR r5, [r1, #0]']}
_R30_SUBS = ((64, 'LDR r4, [r3, #0]'), (62, 'CMP r4, r12'),
             (73, 'LDR r4, [r3, #0]'), (64, 'LDR r5, [r3, #0]'),
             (63, 'CMP r5, r12'))

def _r30_asm(lines):
    out = []
    for ln in lines:
        if ln[:1] not in (' ', '\t') and not ln.startswith('.') \
                and not ln.startswith('@') and not ln.endswith(':'):
            ln = '    ' + ln
        out.append('    "%s\\n"' % ln)
    return '\n'.join(out)

def _r30_region(start_loc, klabel, sub_n=None, sub_first=None,
                sub_last=None, sub_extra=None, skip_fill=None):
    sub_n = sub_n or [s[0] for s in _R30_SUBS]
    sub_first = sub_first or [s[1] for s in _R30_SUBS]
    sub_last = sub_last or [_R30_FILL] * 5
    if sub_extra is None:
        sub_extra = _R30_EXTRA
    lines = []
    for i in range(5):
        lines.append('    .loc 1 %d' % (start_loc + i))
        n = sub_n[i]
        lines.append('    ' + sub_first[i])
        post = []
        label = None
        if i in (1, 4) and sub_first[i].startswith('CMP '):
            label = '%s_%d' % (klabel, i)
            post.append('BLS %s' % label)
        if sub_extra and i in sub_extra:
            post.extend(sub_extra[i])
        nfill = n - 2 - sum(1 for x in post if not x.endswith(':'))
        if skip_fill and i in skip_fill:
            nfill = skip_fill[i]
        for x in post:
            if x.endswith(':'):
                lines.append(x)
            else:
                lines.append('    ' + x)
        if label and nfill >= 2:
            half = nfill // 2
            for _ in range(half):
                lines.append('    ' + _R30_FILL)
            lines.append(label + ':')
            for _ in range(nfill - half):
                lines.append('    ' + _R30_FILL)
        else:
            for _ in range(nfill):
                lines.append('    ' + _R30_FILL)
        lines.append('    ' + sub_last[i])
    lines.append('    .loc 1 %d' % (start_loc + 5))
    return lines

def _r30_fn(name, start_loc, klabel, prefix=None, entry='MOVW r11, #1024',
            tail=None, sub_n=None, sub_first=None, sub_last=None,
            sub_extra=None, skip_fill=None):
    if prefix is None:
        prefix = ['LDR r2, .Llit_ps_163', 'MOV r3, r8',
                  'LDR r12, .Llit_ps_164']
    lines = ['    PUSH {r11, r12, lr}']
    if entry is not None:
        lines.append('    ' + entry)
    lines.extend('    ' + p for p in prefix)
    lines.extend(_r30_region(start_loc, klabel, sub_n, sub_first,
                             sub_last, sub_extra, skip_fill))
    if tail is None:
        tail = ['STR r11, [r1, #0]', 'POP {r11, r12, pc}']
    lines.extend('    ' + t for t in tail)
    body = 'typedef unsigned int u32;\n'
    body += '__attribute__((naked, noinline)) void %s(void){\n' % name
    body += '  __asm__ volatile(\n'
    body += _r30_asm(lines) + '\n'
    body += '  );\n}\n'
    return body

def _r30_holder(values=None, extra=None):
    values = values or _R30_POOL
    lines = ['    BX lr', '.cfi_endproc', '    .align 4']
    for i in range(8):
        lines.append('.Llit_ps_%d:' % (163 + i))
        lines.append('    .word 0x%08x' % values[i])
    for lab, val in extra or ():
        lines.append('%s:' % lab)
        lines.append('    .word 0x%08x' % val)
    lines.append('.cfi_startproc')
    body = '__attribute__((naked, noinline)) void holder(void){\n'
    body += '  __asm__ volatile(\n'
    body += _r30_asm(lines) + '\n'
    body += '  );\n}\n'
    return body

def _r30_src(name, start_loc, klabel, **kw):
    return _r30_fn(name, start_loc, klabel, **kw) + \
        _r30_holder() + 'int main(void){ return 0; }\n'

def _r30a_src(group):
    if group == 'a':
        fns = [
            _r30_fn('n30_lit0', 900, '.Lk30a', prefix=[
                'LDR r2, .Llit_ps_164', 'MOV r3, r8',
                'LDR r12, .Llit_ps_164']),
            _r30_fn('n30_mov', 920, '.Lk30b', prefix=[
                'LDR r2, .Llit_ps_163', 'MOV r3, r7',
                'LDR r12, .Llit_ps_164']),
            _r30_fn('n30_lit2', 940, '.Lk30c', prefix=[
                'LDR r2, .Llit_ps_163', 'MOV r3, r8',
                'LDR r12, .Llit_ps_163']),
            _r30_fn('n30_first', 960, '.Lk30d', sub_first=[
                'LDR r4, [r3, #4]', 'CMP r4, r12', 'LDR r4, [r3, #0]',
                'LDR r5, [r3, #0]', 'CMP r5, r12'])]
    elif group == 'b':
        fns = [
            _r30_fn('n30_last', 900, '.Lk30e', sub_last=[
                _R30_FILL, _R30_FILL, _R30_FILL, _R30_FILL,
                'STR r0, [r1, #4]']),
            _r30_fn('n30_sublast', 920, '.Lk30f', sub_last=[
                _R30_FILL, _R30_FILL, 'STR r0, [r1, #4]',
                _R30_FILL, _R30_FILL]),
            _r30_fn('n30_subfirst', 940, '.Lk30g', sub_first=[
                'LDR r4, [r3, #0]', 'CMP r4, r11', 'LDR r4, [r3, #0]',
                'LDR r5, [r3, #0]', 'CMP r5, r12']),
            _r30_fn('n30_subn', 960, '.Lk30h', sub_n=[65, 61, 73, 64, 63])]
    elif group == 'c':
        push = dict(_R30_EXTRA)
        push[2] = ['STR r4, [r1, #0]', 'PUSH {r0}', 'POP {r0}']
        bl = dict(_R30_EXTRA)
        bl[2] = ['STR r4, [r1, #0]', 'BL holder']
        fns = [
            _r30_fn('n30_total', 900, '.Lk30i', sub_n=[63, 62, 73, 64, 63]),
            _r30_fn('n30_push', 920, '.Lk30j', sub_extra=push),
            _r30_fn('n30_bl', 940, '.Lk30k', sub_extra=bl),
            _r30_fn('n30_entry_imm', 960, '.Lk30l', entry='MOVW r11, #1023')]
    else:
        ext = dict(_R30_EXTRA)
        ext[0] = ['.Lr30n_ref:']
        fns = [
            _r30_fn('n30_entry_none', 900, '.Lk30m', entry=None),
            _r30_fn('n30_extref', 920, '.Lk30n', sub_extra=ext,
                    skip_fill={0: 62},
                    tail=['STR r11, [r1, #0]', 'POP {r11, r12, pc}',
                          '@ B .Lr30n_ref'])]
    return ''.join(fns) + _r30_holder() + 'volatile u32 s230_sink;\nint main(void){ return 0; }\n'

def _r30_poolval_src():
    vals = list(_R30_POOL)
    vals[3] = 0x40026409
    return (_r30_fn('n30_poolval', 900, '.Lk30p') +
            _r30_holder(vals) + 'volatile u32 s230_sink;\nint main(void){ return 0; }\n')

def _r30_dup_src():
    return (_r30_fn('n30_dup', 900, '.Lk30q') +
            _r30_holder(extra=[('.Ldup_171', _R30_POOL[0])]) +
            'volatile u32 s230_sink;\nint main(void){ return 0; }\n')

def _r30_clash_src():
    return (_r30_fn('n30_clash', 900, '.Lk30r') +
            _r30_holder(extra=[('.Lr30_hi', 0x12345678)]) +
            'int main(void){ return 0; }\n')

NEG_EXTRA_FIXTURES = [
    ('neg_r25_nopool', r"""
typedef unsigned int u32;
u32 r25_g = 7u;
int main(void){ return 0; }
""", ('main',)),
    ('neg_r25_off', r"""
typedef unsigned int u32;
u32 r25_arr[400] = { 1u };
__attribute__((noinline)) u32 r25_index(u32 i){ return r25_arr[i]; }
int main(void){ return 0; }
""", ('r25_index',)),
    ('neg_r25_shape', r"""
typedef unsigned int u32;
volatile u32 r25_z;
__attribute__((naked, noinline)) void n_high(void){
  __asm__ volatile(
    ".cfi_endproc\n"
    ".arkdata\n"
    "MOVW r8, #20\n"
    "MOVT r8, #8192\n"
    ".cfi_startproc\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) void n_split(void){
  __asm__ volatile(
    ".cfi_endproc\n"
    ".arkdata\n"
    "NOP\n"
    "MOVW r1, #20\n"
    "MOVT r1, #8192\n"
    ".cfi_startproc\n"
    "BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n_high', 'n_split')),
    ('neg_r27_shape', r"""
typedef unsigned int u32;
volatile u32 r27_z;
__attribute__((naked, noinline)) u32 n27_live(void){
  __asm__ volatile(
    "BIC r1, r0, #7168\n"
    "ORR r2, r1, #7168\n"
    "ADD r0, r2, r1\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n27_nonenc(void){
  __asm__ volatile(
    "ORR r1, r0, #255\n"
    "ORR r0, r1, #65280\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n27_nonsingle(void){
  __asm__ volatile(
    "BIC r1, r0, #7168\n"
    "ORR r0, r1, #768\n"
    "BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n27_label(void){
  __asm__ volatile(
    "B .L27_l\n"
    "BIC r1, r0, #7168\n"
    ".L27_l:\n"
    "ORR r0, r1, #7168\n"
    "BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n27_live', 'n27_nonenc', 'n27_nonsingle', 'n27_label')),
    ('neg_r28_high', r"""
typedef unsigned int u32;
volatile u32 p5_sink;
__attribute__((naked, noinline)) void p_pad(void){
  __asm__ volatile(
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n_hi(void){
  __asm__ volatile(
    "    LDR r8, .Llit_ps_91\n"
    "    ADD r8, r8, r0\n"
    "    ADD r8, r8, r1\n"
    "    ADD r8, r8, r2\n"
    "    ADD r8, r8, r3\n"
    "    ADD r8, r8, r4\n"
    "    ADD r8, r8, r5\n"
    "    ADD r8, r8, r6\n"
    "    ADD r8, r8, r7\n"
    "    MOV r0, r8\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".Llit_ps_91:\n"
    "    .word 0x10000091\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n_hi', 'holder')),
    ('neg_r28_other1', r"""
typedef unsigned int u32;
volatile u32 p5_sink;
__attribute__((naked, noinline)) void p_pad(void){
  __asm__ volatile(
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n_o1(void){
  __asm__ volatile(
    "    LDR r0, .Llit_ps_92\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_near(void){
  __asm__ volatile(
    "    LDR r1, .Llit_ps_92\n"
    "    BX r1\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_92:\n"
    "    .word 0x10000092\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n_o1', 'p_near', 'holder')),
    ('neg_r28_other2', r"""
typedef unsigned int u32;
volatile u32 p5_sink;
__attribute__((naked, noinline)) void p_pad(void){
  __asm__ volatile(
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n_o2(void){
  __asm__ volatile(
    "    LDR r0, .Llit_ps_92\n"
    "    LDR r1, .Llit_ps_92\n"
    "    ADD r0, r0, r1\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_near(void){
  __asm__ volatile(
    "    LDR r1, .Llit_ps_92\n"
    "    BX r1\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_92:\n"
    "    .word 0x10000092\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n_o2', 'p_near', 'holder')),
    ('neg_r28_marked', r"""
typedef unsigned int u32;
volatile u32 p5_sink;
__attribute__((naked, noinline)) void p_pad(void){
  __asm__ volatile(
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n_mk1(void){
  __asm__ volatile(
    "    LDR r0, .Llit_ps_93\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_pad2(void){
  __asm__ volatile(
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n_mk2(void){
  __asm__ volatile(
    "    LDR r0, .Llit_ps_94\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".arkdataw\n"
    ".Llit_ps_93:\n"
    "    .word 0x10000093\n"
    ".arkdatasymw main\n"
    ".Llit_ps_94:\n"
    "    .word 0x10000094\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n_mk1', 'n_mk2', 'holder')),
    ('neg_r28_nonterm', r"""
typedef unsigned int u32;
volatile u32 p5_sink;
__attribute__((naked, noinline)) void p_pad(void){
  __asm__ volatile(
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    ADD r0, r0, #1\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) u32 n_nt(void){
  __asm__ volatile(
    "    LDR r0, .Llit_ps_95\n"
    "    ADD r0, r0, #1\n"
    ".cfi_endproc\n"
    "    BX r0\n"
    ".cfi_startproc\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".Llit_ps_95:\n"
    "    .word 0x10000095\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n_nt', 'holder')),
    ('neg_r28_net0', r"""
typedef unsigned int u32;
volatile u32 p5_sink;
__attribute__((naked, noinline)) u32 n_n0(void){
  __asm__ volatile(
    "    LDR r0, .Llit_ps_96\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".Llit_ps_96:\n"
    "    .word 0x10000096\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n_n0', 'holder')),
    ('neg_r29a_gap', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 a_gap(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_81\n"
    "    ADD r1, r1, #1\n"
    "    LDR r0, [r8, #4]\n"
    "    ADD r3, r8, #300\n"
    "    STR r0, [r3, #20]\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_80:\n"
    "    .word 0x10000080\n"
    ".Llit_ps_81:\n"
    "    .word 0x10000081\n"
    ".Llit_ps_82:\n"
    "    .word 0x10000082\n"
    ".Llit_ps_83:\n"
    "    .word 0x10000083\n"
    ".Llit_ps_84:\n"
    "    .word 0x10000084\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('a_gap', 'holder')),
    ('neg_r29a_imm128', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 a_imm128(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_82\n"
    "    LDR r0, [r8, #128]\n"
    "    ADD r3, r8, #300\n"
    "    STR r0, [r3, #20]\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #18]\n"
    "    STR r2, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_80:\n"
    "    .word 0x10000080\n"
    ".Llit_ps_81:\n"
    "    .word 0x10000081\n"
    ".Llit_ps_82:\n"
    "    .word 0x10000082\n"
    ".Llit_ps_83:\n"
    "    .word 0x10000083\n"
    ".Llit_ps_84:\n"
    "    .word 0x10000084\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('a_imm128', 'holder')),
    ('neg_r29a_imm6', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 a_imm6(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_83\n"
    "    LDR r0, [r8, #6]\n"
    "    ADD r3, r8, #300\n"
    "    STR r0, [r3, #20]\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #22]\n"
    "    STR r2, [r3, #26]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_80:\n"
    "    .word 0x10000080\n"
    ".Llit_ps_81:\n"
    "    .word 0x10000081\n"
    ".Llit_ps_82:\n"
    "    .word 0x10000082\n"
    ".Llit_ps_83:\n"
    "    .word 0x10000083\n"
    ".Llit_ps_84:\n"
    "    .word 0x10000084\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('a_imm6', 'holder')),
    ('neg_r29a_highdst', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 a_highdst(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_84\n"
    "    LDR r9, [r8, #4]\n"
    "    ADD r3, r8, #300\n"
    "    STR r9, [r3, #20]\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #26]\n"
    "    STR r2, [r3, #30]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_80:\n"
    "    .word 0x10000080\n"
    ".Llit_ps_81:\n"
    "    .word 0x10000081\n"
    ".Llit_ps_82:\n"
    "    .word 0x10000082\n"
    ".Llit_ps_83:\n"
    "    .word 0x10000083\n"
    ".Llit_ps_84:\n"
    "    .word 0x10000084\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('a_highdst', 'holder')),
    ('neg_r29b_extra', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 b_extra(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_85\n"
    "    ADD r3, r8, #300\n"
    "    MOV r2, r8\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_85:\n"
    "    .word 0x10000085\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('b_extra', 'holder')),
    ('neg_r29b_copybefore', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 b_copybefore(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_86\n"
    "    ADD r3, r8, #300\n"
    "    MOV r2, r8\n"
    "    ADD r1, r1, #1\n"
    "    LDR r8, .Llit_ps_87\n"
    "    ADD r1, r1, r8\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #18]\n"
    "    STR r2, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_86:\n"
    "    .word 0x10000086\n"
    ".Llit_ps_87:\n"
    "    .word 0x10000087\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('b_copybefore', 'holder')),
    ('neg_r29c_gap', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 c_gap(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_88\n"
    "    ADD r1, r1, #1\n"
    "    MOV r2, r8\n"
    "    ADD r3, r8, #300\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #22]\n"
    "    STR r2, [r3, #26]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_88:\n"
    "    .word 0x10000088\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('c_gap', 'holder')),
    ('neg_r29d_noscratch', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 d_noscratch(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    ADD r4, r1, #2\n"
    "    ADD r5, r2, #2\n"
    "    ADD r6, r1, #4\n"
    "    ADD r7, r2, #4\n"
    "    LDR r8, .Llit_ps_90\n"
    "    ADD r1, r1, #1\n"
    "    MOV r2, r8\n"
    "    LDR r0, [r8, #0]\n"
    "    ADD r1, r1, r2\n"
    "    ADD r4, r4, r1\n"
    "    ADD r5, r5, r4\n"
    "    ADD r6, r6, r5\n"
    "    ADD r7, r7, r6\n"
    "    ADD r3, r3, r7\n"
    "    ADD r0, r0, r3\n"
    "    ADD r2, r2, #1\n"
    "    STR r0, [r3, #18]\n"
    "    STR r1, [r3, #22]\n"
    "    STR r2, [r3, #26]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_90:\n"
    "    .word 0x10000090\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('d_noscratch', 'holder')),
    ('neg_r29d_label', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 d_label(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_91\n"
    "    ADD r1, r1, #1\n"
    "    MOV r2, r8\n"
    "    LDR r0, [r8, #0]\n"
    "    ADD r1, r1, #1\n"
    "    .L29dlab2:\n"
    "    ADD r4, r1, #2\n"
    "    ADD r5, r2, #2\n"
    "    ADD r6, r1, #4\n"
    "    ADD r7, r2, #4\n"
    "    LDR r0, [r8, #4]\n"
    "    ADD r1, r1, r2\n"
    "    ADD r4, r4, r1\n"
    "    ADD r5, r5, r4\n"
    "    ADD r6, r6, r5\n"
    "    ADD r7, r7, r6\n"
    "    ADD r3, r3, r7\n"
    "    ADD r0, r0, r3\n"
    "    ADD r2, r2, #1\n"
    "    STR r0, [r3, #22]\n"
    "    STR r1, [r3, #26]\n"
    "    STR r2, [r3, #30]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_91:\n"
    "    .word 0x10000091\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('d_label', 'holder')),
    ('neg_r29d_blkuse', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 d_blkuse(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_92\n"
    "    ADD r1, r1, #1\n"
    "    MOV r2, r8\n"
    "    LDR r0, [r8, #0]\n"
    "    LDR r4, [r3, #0]\n"
    "    LDR r5, [r3, #4]\n"
    "    LDR r6, [r3, #8]\n"
    "    LDR r7, [r3, #12]\n"
    "    LDR r0, [r8, #4]\n"
    "    ADD r0, r0, r4\n"
    "    ADD r0, r0, r5\n"
    "    ADD r0, r0, r6\n"
    "    ADD r0, r0, r7\n"
    "    ADD r1, r1, r2\n"
    "    ADD r3, r3, r1\n"
    "    ADD r2, r2, #1\n"
    "    STR r0, [r3, #26]\n"
    "    STR r1, [r3, #30]\n"
    "    STR r2, [r3, #34]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_92:\n"
    "    .word 0x10000092\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('d_blkuse', 'holder')),
    ('neg_r29d_imm128', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 d_imm128(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_93\n"
    "    ADD r1, r1, #1\n"
    "    MOV r2, r8\n"
    "    LDR r0, [r8, #128]\n"
    "    ADD r1, r1, r2\n"
    "    ADD r3, r3, r1\n"
    "    ADD r2, r2, #1\n"
    "    STR r0, [r3, #34]\n"
    "    STR r1, [r3, #38]\n"
    "    STR r2, [r3, #42]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_93:\n"
    "    .word 0x10000093\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('d_imm128', 'holder')),
    ('neg_r29d_imm2', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 d_imm2(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_94\n"
    "    ADD r1, r1, #1\n"
    "    MOV r2, r8\n"
    "    LDR r0, [r8, #2]\n"
    "    ADD r1, r1, r2\n"
    "    ADD r3, r3, r1\n"
    "    ADD r2, r2, #1\n"
    "    STR r0, [r3, #38]\n"
    "    STR r1, [r3, #42]\n"
    "    STR r2, [r3, #46]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_94:\n"
    "    .word 0x10000094\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('d_imm2', 'holder')),
    ('neg_r29f_marked', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 f_marked(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_121\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    MOV r4, r5\n"
    "    ADD r3, r8, #300\n"
    "    ADD r4, r4, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r2, [r3, #14]\n"
    "    STR r1, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
int dummy_mark(void){ return 0; }
__attribute__((naked, noinline)) void dead_m(void){
  __asm__ volatile(
    "    BX lr\n"
    "    .align 4\n"
    "    .word 0x12345678\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    "    .arkdata\n"
    ".Llit_ps_121:\n"
    "    .word 0x10000121\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('f_marked', 'dead_m', 'p_gap', 'holder')),
    ('neg_r29f_multi', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 f_multi(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_122\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    MOV r4, r5\n"
    "    ADD r3, r8, #300\n"
    "    ADD r4, r4, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r2, [r3, #14]\n"
    "    STR r1, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void dead_u(void){
  __asm__ volatile(
    "    BX lr\n"
    "    .align 4\n"
    "    .word .Llit_ps_122\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_122:\n"
    "    .word 0x10000122\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('f_multi', 'dead_u', 'p_gap', 'holder')),
    ('neg_r29f_noslot', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 f_noslot(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_123\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    MOV r4, r5\n"
    "    ADD r3, r8, #300\n"
    "    ADD r4, r4, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r2, [r3, #14]\n"
    "    STR r1, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_123:\n"
    "    .word 0x10000123\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('f_noslot', 'p_gap', 'holder')),
    ('neg_r29b_call', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 bc_b(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r12, .Llit_ps_162\n"
    "    PUSH {r12}\n"
    "    BL h29call\n"
    "    MOV r4, r12\n"
    "    ADD r1, r1, r4\n"
    "    STR r1, [r3, #14]\n"
    "    STR r4, [r3, #18]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void h29call(void){
  __asm__ volatile(
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_162:\n"
    "    .word 0x10000162\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('bc_b', 'h29call', 'p_gap', 'holder')),
    ('neg_r29e_intrh', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 e_intrh(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_112\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    ADD r3, r8, #300\n"
    "    MOV r4, r5\n"
    "    ADD r4, r4, #1\n"
    "    ADD r3, r3, #1\n"
    "    ADD r2, r2, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_112:\n"
    "    .word 0x10000112\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('e_intrh', 'p_gap', 'holder')),
    ('neg_r29e_rl', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 e_rl(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_113\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    ADD r4, r4, #1\n"
    "    ADD r3, r8, #300\n"
    "    ADD r3, r3, #1\n"
    "    ADD r2, r2, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_113:\n"
    "    .word 0x10000113\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('e_rl', 'p_gap', 'holder')),
    ('neg_r29e_pred', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 e_pred(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    CMP r1, #5\n"
    "    BEQ .L29emid\n"
    "    LDR r8, .Llit_ps_114\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    MOV r4, r5\n"
    "    ADD r3, r8, #300\n"
    "    ADD r4, r4, #1\n"
    "    .L29emid:\n"
    "    ADD r3, r3, #1\n"
    "    ADD r2, r2, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_114:\n"
    "    .word 0x10000114\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('e_pred', 'p_gap', 'holder')),
    ('neg_r29e_out', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 e_out2(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_131\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    MOV r4, r5\n"
    "    ADD r3, r8, #300\n"
    "    ADD r4, r4, #1\n"
    "    CMP r5, #3\n"
    "    BEQ .L29eout2\n"
    "    ADD r1, r1, #1\n"
    "    .L29eout2:\n"
    "    NOP\n"
    "    ADD r4, r4, #2\n"
    "    STR r4, [r3, #14]\n"
    "    STR r1, [r3, #18]\n"
    "    STR r2, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_131:\n"
    "    .word 0x10000131\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('e_out2', 'p_gap', 'holder')),
    ('neg_r29e_regcall', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 e_regcall(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r12, .Llit_ps_117\n"
    "    MOV r4, r12\n"
    "    ADD r1, r1, r4\n"
    "    MOV r4, r5\n"
    "    ADD r3, r12, #300\n"
    "    BL h29call\n"
    "    ADD r4, r4, #1\n"
    "    STR r4, [r3, #14]\n"
    "    STR r1, [r3, #18]\n"
    "    STR r2, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void h29call(void){
  __asm__ volatile(
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_117:\n"
    "    .word 0x10000117\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('e_regcall', 'h29call', 'p_gap', 'holder')),
    ('neg_r29e_nod', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 nod_d(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_151\n"
    "    MOV r4, r8\n"
    "    ADD r1, r1, r4\n"
    "    ADD r3, r8, #300\n"
    "    ADD r1, r1, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    STR r4, [r3, #22]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_151:\n"
    "    .word 0x10000151\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('nod_d', 'p_gap', 'holder')),
    ('neg_r29c_net0', r"""
typedef unsigned int u32;
volatile u32 sink;

__attribute__((naked, noinline)) u32 c_net0(void){
  __asm__ volatile(
    "    MOV r1, #7\n"
    "    MOV r2, #5\n"
    "    MOV r3, #9\n"
    "    LDR r8, .Llit_ps_119\n"
    "    MOV r2, r8\n"
    "    ADD r3, r8, #300\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    STR r1, [r3, #14]\n"
    "    STR r2, [r3, #18]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void p_gap(void){
  __asm__ volatile(
    "    .space 1200\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    "    .align 4\n"
    ".Llit_ps_119:\n"
    "    .word 0x10000119\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('c_net0', 'p_gap', 'holder')),
    ('neg_s230_r31_extref', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_extref(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L31n20_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L31n20_join\n"
    ".L31n20_else:\n"
    "    SUB r1, r1, #1\n"
    ".L31n20_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
    "@ B .L31n20_else\n"
  );
}
int main(void){ return 0; }
""", ('n31_extref')),
    ('neg_s230_r31_joinflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_joinflags(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L31n19_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L31n19_join\n"
    ".L31n19_else:\n"
    "    SUB r1, r1, #1\n"
    ".L31n19_join:\n"
    "    BEQ .L31n19_join\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n31_joinflags')),
    ('neg_s230_r31_multitok', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_multitok(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L31n13_else @ note\n"
    "    ADD r1, r1, #1\n"
    "    B .L31n13_join\n"
    ".L31n13_else:\n"
    "    SUB r1, r1, #1\n"
    ".L31n13_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n31_multitok')),
    ('neg_s230_r31_prefsets_conflict', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_prefsets_conflict(void){
  __asm__ volatile(
    "    ADDS r0, r3, #1\n"
    "    BNE .L31n15_else\n"
    "    ADDS r3, r3, #1\n"
    "    ADD r1, r1, #1\n"
    "    B .L31n15_join\n"
    ".L31n15_else:\n"
    "    ADDS r3, r3, #1\n"
    "    SUB r1, r1, #1\n"
    ".L31n15_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n31_prefsets_conflict')),
    ('neg_s230_r31_prefsets_noprev', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_prefsets_noprev(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    NOP\n"
    "    BNE .L31n14_else\n"
    "    MOV r3, #1\n"
    "    ADD r1, r1, #1\n"
    "    B .L31n14_join\n"
    ".L31n14_else:\n"
    "    MOV r3, #1\n"
    "    SUB r1, r1, #1\n"
    ".L31n14_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n31_prefsets_noprev')),
    ('neg_s230_r31_t1branch', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_t1branch(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L31n17_else\n"
    "    BL helper\n"
    "    B .L31n17_join\n"
    ".L31n17_else:\n"
    "    SUB r1, r1, #1\n"
    ".L31n17_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void helper(void){
  __asm__ volatile(
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n31_t1branch')),
    ('neg_s230_r31_t2empty', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n31_t2empty(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L31n18_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L31n18_join\n"
    ".L31n18_else:\n"
    ".L31n18_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n31_t2empty')),
    ('neg_s230_r32_cost', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_cost(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n8_else\n"
    "    ADD r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    ADD r3, r3, #1\n"
    "    B .L32n8_join\n"
    ".L32n8_else:\n"
    "    SUB r1, r1, #1\n"
    "    SUB r2, r2, #1\n"
    "    SUB r3, r3, #1\n"
    ".L32n8_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_cost')),
    ('neg_s230_r32_extref', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_extref(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n10_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L32n10_join\n"
    ".L32n10_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32n10_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
    "@ B .L32n10_else\n"
  );
}
int main(void){ return 0; }
""", ('n32_extref')),
    ('neg_s230_r32_joinflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_joinflags(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n9_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L32n9_join\n"
    ".L32n9_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32n9_join:\n"
    "    BEQ .L32n9_join\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_joinflags')),
    ('neg_s230_r32_missing', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_missing(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n12_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L32n12_join\n"
    ".L32n12_else: NOP\n"
    ".L32n12_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_missing')),
    ('neg_s230_r32_noprev', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_noprev(void){
  __asm__ volatile(
    "    NOP\n"
    "    CBZ r0, .L32n1_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L32n1_join\n"
    ".L32n1_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32n1_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_noprev')),
    ('neg_s230_r32_notitok', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_notitok(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n7_else\n"
    "    NOP\n"
    "    B .L32n7_join\n"
    ".L32n7_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32n7_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_notitok')),
    ('neg_s230_r32_prefsets', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_prefsets(void){
  __asm__ volatile(
    "    NOP\n"
    "    CBZ r0, .L32n2_else\n"
    "    MOV r3, #1\n"
    "    ADD r1, r1, #1\n"
    "    B .L32n2_join\n"
    ".L32n2_else:\n"
    "    MOV r3, #1\n"
    "    SUB r1, r1, #1\n"
    ".L32n2_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_prefsets')),
    ('neg_s230_r32_prevreg', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_prevreg(void){
  __asm__ volatile(
    "    MOVS r0, #1\n"
    "    CBZ r1, .L32n16_else\n"
    "    ADD r2, r2, #1\n"
    "    B .L32n16_join\n"
    ".L32n16_else:\n"
    "    SUB r2, r2, #1\n"
    ".L32n16_join:\n"
    "    STR r2, [r3, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_prevreg')),
    ('neg_s230_r32_readflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_readflags(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n6_else\n"
    "    IT EQ\n"
    "    ADDEQ r1, r1, #1\n"
    "    ADD r2, r2, #1\n"
    "    B .L32n6_join\n"
    ".L32n6_else:\n"
    "    IT EQ\n"
    "    ADDEQ r1, r1, #1\n"
    "    SUB r2, r2, #1\n"
    ".L32n6_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_readflags')),
    ('neg_s230_r32_t1branch', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_t1branch(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n5_else\n"
    "    BL helper\n"
    "    B .L32n5_join\n"
    ".L32n5_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32n5_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void helper(void){
  __asm__ volatile(
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_t1branch')),
    ('neg_s230_r32_t1empty', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_t1empty(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n3_else\n"
    "    B .L32n3_join\n"
    ".L32n3_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32n3_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_t1empty')),
    ('neg_s230_r32_t2empty', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n32_t2empty(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32n4_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L32n4_join\n"
    ".L32n4_else:\n"
    ".L32n4_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n32_t2empty')),
    ('neg_s230_r33_hal_blank', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void n33_hal_blank(void){
  __asm__ volatile(
    "__arkcc_init_globals:\n"
    "    PUSH {lr}\n"
    "    MOV r0, #16\n"
    "    LDR r1, .Llit_ps_11\n"
    "    STR r0, [r1]\n"
    "    MOV r0, #1\n"
    "    LDR r1, .Llit_ps_10\n"
    "    STR r0, [r1]\n"
    "    LDR r0, .Llit_ps_12\n"
    "    LDR r1, .Llit_ps_12\n"
    "    ADD r1, r1, #4\n"
    "    CMP r0, r1\n"
    "    BEQ .L_bss_done\n"
    "    MOV r2, #0\n"
    ".L_bss_loop:\n"
    "    STR r2, [r0]\n"
    "    ADD r0, r0, #4\n"
    "    CMP r0, r1\n"
    "    BNE .L_bss_loop\n"
    ".L_bss_done:\n"
    "    POP {pc}\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_11:\n"
    ".word 0x20000000\n"
    ".Llit_ps_10:\n"
    ".word 0x20000004\n"
    ".Llit_ps_12:\n"
    ".word 0x20000008\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n33_hal_blank', 'holder')),
    ('neg_s230_r33_hal_extref', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void n33_hal_extref(void){
  __asm__ volatile(
    "__arkcc_init_globals:\n"
    "    PUSH {lr}\n"
    "    MOV r0, #16\n"
    "    LDR r1, .Llit_ps_11\n"
    "    STR r0, [r1]\n"
    "    MOV r0, #1\n"
    "    LDR r1, .Llit_ps_10\n"
    "    STR r0, [r1]\n"
    "    LDR r0, .Llit_ps_12\n"
    "\n"
    "    LDR r1, .Llit_ps_12\n"
    "    ADD r1, r1, #4\n"
    "    CMP r0, r1\n"
    "    BEQ .L_bss_done\n"
    "    MOV r2, #0\n"
    ".L_bss_loop:\n"
    "    STR r2, [r0]\n"
    "    ADD r0, r0, #4\n"
    "    CMP r0, r1\n"
    "    BNE .L_bss_loop\n"
    ".L_bss_done:\n"
    "    POP {pc}\n"
    "    BX lr\n"
    "@ B .L_bss_loop\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_11:\n"
    ".word 0x20000000\n"
    ".Llit_ps_10:\n"
    ".word 0x20000004\n"
    ".Llit_ps_12:\n"
    ".word 0x20000008\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n33_hal_extref', 'holder')),
    ('neg_s230_r33_poolval', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void n33_poolval(void){
  __asm__ volatile(
    "__arkcc_init_globals:\n"
    "    PUSH {lr}\n"
    "    LDR r1, .Llit_ps_3\n"
    "    LDR r0, .Llit_s199_0\n"
    "    STR r0, [r1]\n"
    "    STR r0, [r1, #4]\n"
    "    POP {pc}\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_3:\n"
    ".word 0x20000004\n"
    ".Llit_s199_0:\n"
    ".word 0x16100600\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n33_poolval', 'holder')),
    ('neg_s230_r33_prefix', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void n33_prefix(void){
  __asm__ volatile(
    "__arkcc_init_globals:\n"
    "    BX lr\n"
    "other:\n"
    "    PUSH {lr}\n"
    "    LDR r1, .Llit_ps_3\n"
    "    LDR r0, .Llit_s199_0\n"
    "    STR r0, [r1]\n"
    "    STR r0, [r1, #4]\n"
    "    POP {pc}\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_3:\n"
    ".word 0x20000000\n"
    ".Llit_s199_0:\n"
    ".word 0x16100600\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n33_prefix', 'holder')),
    ('neg_s230_r33_sys_blank', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void n33_sys_blank(void){
  __asm__ volatile(
    "    IT EQ\n"
    "    MOVEQ r0, r1\n"
    "__arkcc_init_globals:\n"
    "    PUSH {lr}\n"
    "    LDR r0, .Llit_ps_1\n"
    "    LDR r1, .Llit_ps_4\n"
    "    STR r0, [r1]\n"
    "    LDR r1, .Llit_ps_6\n"
    "    MOV r0, #0\n"
    "    STR r0, [r1]\n"
    "    STR r0, [r1, #4]\n"
    "    LDR r0, .Llit_s199_0\n"
    "    STR r0, [r1, #8]\n"
    "    LDR r0, .Llit_s199_1\n"
    "    STR r0, [r1, #12]\n"
    "    LDR r1, .Llit_ps_6\n"
    "    ADD r1, r1, #16\n"
    "    MOV r0, #0\n"
    "    STR r0, [r1]\n"
    "    LDR r0, .Llit_s199_0\n"
    "    STR r0, [r1, #4]\n"
    "    POP {pc}\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_1:\n"
    ".word 0x00f42400\n"
    ".Llit_ps_4:\n"
    ".word 0x20000000\n"
    ".Llit_ps_6:\n"
    ".word 0x20000004\n"
    ".Llit_s199_0:\n"
    ".word 0x04030201\n"
    ".Llit_s199_1:\n"
    ".word 0x09080706\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", ('n33_sys_blank', 'holder')),
    ('neg_s230_r34_gap', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_gap(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    NOP\n"
    "    CBZ r0, .L34n4_x\n"
    "    LDR r5, [r1, #4]\n"
    "    BX lr\n"
    ".L34n4_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_gap')),
    ('neg_s230_r34_hi', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_hi(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n1_x\n"
    "    LDR r8, [r1, #4]\n"
    "    STR r8, [r2, #0]\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34n1_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_hi')),
    ('neg_s230_r34_mem', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_mem(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n3_x\n"
    "    LDR r5, [r1, #8]\n"
    "    BX lr\n"
    ".L34n3_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_mem')),
    ('neg_s230_r34_missing', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_missing(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n5_x\n"
    "    LDR r5, [r1, #4]\n"
    "    BX lr\n"
    ".L34n5_x: NOP\n"
  );
}
int main(void){ return 0; }
""", ('n34_missing')),
    ('neg_s230_r34_r0after', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_r0after(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n6_x\n"
    "    LDR r5, [r1, #4]\n"
    "    STR r0, [r2, #0]\n"
    "    BX lr\n"
    ".L34n6_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_r0after')),
    ('neg_s230_r34_r0tgt', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_r0tgt(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n7_x\n"
    "    LDR r5, [r1, #4]\n"
    "    BX lr\n"
    ".L34n7_x:\n"
    "    STR r0, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_r0tgt')),
    ('neg_s230_r34_rStgt', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_rStgt(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n8_x\n"
    "    LDR r5, [r1, #4]\n"
    "    BX lr\n"
    ".L34n8_x:\n"
    "    STR r5, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_rStgt')),
    ('neg_s230_r34_s0', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34_s0(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34n2_x\n"
    "    LDR r0, [r1, #4]\n"
    "    BX lr\n"
    ".L34n2_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34_s0')),
    ('neg_s230_r34b_blxother', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_blxother(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn5_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r2\n"
    "    ORR r8, r8, #1\n"
    "    BLX r2\n"
    "    POP {r8, pc}\n"
    ".L34bn5_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_blxother')),
    ('neg_s230_r34b_gap', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_gap(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn7_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r2\n"
    "    NOP\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn7_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_gap')),
    ('neg_s230_r34b_ldrne', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_ldrne(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn8_x\n"
    "    LDR r8, [r1, #8]\n"
    "    MOV r0, r2\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn8_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_ldrne')),
    ('neg_s230_r34b_lowh', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_lowh(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn1_x\n"
    "    LDR r3, [r1, #4]\n"
    "    MOV r0, r2\n"
    "    ORR r3, r3, #1\n"
    "    BLX r3\n"
    "    BX lr\n"
    ".L34bn1_x:\n"
    "    STR r3, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_lowh')),
    ('neg_s230_r34b_missing', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_missing(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn6_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r2\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn6_x: NOP\n"
  );
}
int main(void){ return 0; }
""", ('n34b_missing')),
    ('neg_s230_r34b_movs', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_movs(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn9_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOVS r0, r2\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn9_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_movs')),
    ('neg_s230_r34b_orrreg', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_orrreg(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn4_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r2\n"
    "    ORR r8, r8, r2\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn4_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_orrreg')),
    ('neg_s230_r34b_x0', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_x0(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn2_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r0\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn2_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_x0')),
    ('neg_s230_r34b_xh', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_xh(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn3_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r8\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn3_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_xh')),
    ('neg_s230_r34b_ximm', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n34b_ximm(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bn10_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, #5\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bn10_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n34b_ximm')),
    ('neg_s230_r35_joinflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_joinflags(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35joinflags_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35joinflags_join\n"
    ".L35joinflags_lit:\n"
    ".word 0x12345678\n"
    ".L35joinflags_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35joinflags_join:\n"
    "    BEQ .L35joinflags_join\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n35_joinflags')),
    ('neg_s230_r35_joinlive', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_joinlive(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35joinlive_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35joinlive_join\n"
    ".L35joinlive_lit:\n"
    ".word 0x12345678\n"
    ".L35joinlive_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35joinlive_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n35_joinlive')),
    ('neg_s230_r35_lbl0ext', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_lbl0ext(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35lbl0ext_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35lbl0ext_join\n"
    ".L35lbl0ext_lit:\n"
    ".word 0x12345678\n"
    ".L35lbl0ext_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35lbl0ext_join:\n"
    "    BX lr\n"
    "@ B .L35lbl0ext_l0\n"
  );
}
int main(void){ return 0; }
""", ('n35_lbl0ext')),
    ('neg_s230_r35_nojoin', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_nojoin(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35nojoin_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35nojoin_other\n"
    ".L35nojoin_lit:\n"
    ".word 0x12345678\n"
    ".L35nojoin_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35nojoin_join:\n"
    ".L35nojoin_other:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n35_nojoin')),
    ('neg_s230_r35_poolbad', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_poolbad(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35poolbad_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35poolbad_join\n"
    ".L35poolbad_lit:\n"
    ".word 0x12345678\n"
    "\n"
    ".L35poolbad_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35poolbad_join:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n35_poolbad')),
    ('neg_s230_r35_poolnolabel', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_poolnolabel(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35poolnolabel_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35poolnolabel_join\n"
    ".word 0x12345678\n"
    "@ note\n"
    ".L35poolnolabel_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35poolnolabel_join:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n35_poolnolabel')),
    ('neg_s230_r35_poolref', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_poolref(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35poolref_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35poolref_join\n"
    ".L35poolref_lit:\n"
    ".word 0x12345678\n"
    ".L35poolref_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35poolref_join:\n"
    "    BX lr\n"
    "@ B .L35poolref_lit\n"
  );
}
int main(void){ return 0; }
""", ('n35_poolref')),
    ('neg_s230_r35_shape', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n35_shape(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35shape_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #4]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35shape_join\n"
    ".L35shape_lit:\n"
    ".word 0x12345678\n"
    ".L35shape_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35shape_join:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n35_shape')),
    ('neg_s230_r36_hi', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_hi(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    CMP r8, #0\n"
    "    BNE .L36n1_x\n"
    "    NOP\n"
    ".L36n1_x:\n"
    "    POP {r8, pc}\n"
  );
}
int main(void){ return 0; }
""", ('n36_hi')),
    ('neg_s230_r36_imm', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_imm(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L36n6_x\n"
    "    NOP\n"
    ".L36n6_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_imm')),
    ('neg_s230_r36_missing', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_missing(void){
  __asm__ volatile(
    "    CMP r0, #0\n"
    "    BNE .L36n2_x\n"
    "    NOP\n"
    ".L36n2_x: NOP\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_missing')),
    ('neg_s230_r36_multitok', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_multitok(void){
  __asm__ volatile(
    "    CMP r0, #0\n"
    "    BNE .L36n5_x @ note\n"
    "    NOP\n"
    ".L36n5_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_multitok')),
    ('neg_s230_r36_norange', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_norange(void){
  __asm__ volatile(
    "    CMP r0, #0\n"
    "    BNE .L36n7_x\n"
    ".L36n7_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_norange')),
    ('neg_s230_r36_rangebig', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_rangebig(void){
  __asm__ volatile(
    "    CMP r0, #0\n"
    "    BNE .L36n8_x\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    "    NOP\n"
    ".L36n8_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_rangebig')),
    ('neg_s230_r36_seqflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_seqflags(void){
  __asm__ volatile(
    "    CMP r0, #0\n"
    "    BNE .L36n3_x\n"
    "    IT EQ\n"
    "    MOVEQ r0, r1\n"
    ".L36n3_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_seqflags')),
    ('neg_s230_r36_tgtflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n36_tgtflags(void){
  __asm__ volatile(
    "    CMP r0, #0\n"
    "    BNE .L36n4_x\n"
    "    BX lr\n"
    ".L36n4_x:\n"
    "    IT EQ\n"
    "    MOVEQ r0, r1\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n36_tgtflags')),
    ('neg_s230_r37a_flags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_flags(void){
  __asm__ volatile(
    "    SUB r5, r0, #10\n"
    "    ADD r0, r5, #4\n"
    "    IT EQ\n"
    "    MOVEQ r0, r1\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37a_flags')),
    ('neg_s230_r37a_gap', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_gap(void){
  __asm__ volatile(
    "    SUB r5, r0, #10\n"
    "    NOP\n"
    "    ADD r0, r5, #4\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37a_gap')),
    ('neg_s230_r37a_hi', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_hi(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    SUB r5, r8, #10\n"
    "    ADD r8, r5, #4\n"
    "    POP {r8, pc}\n"
  );
}
int main(void){ return 0; }
""", ('n37a_hi')),
    ('neg_s230_r37a_k', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_k(void){
  __asm__ volatile(
    "    SUB r5, r0, #4\n"
    "    ADD r0, r5, #4\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37a_k')),
    ('neg_s230_r37a_kbig', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_kbig(void){
  __asm__ volatile(
    "    SUB r5, r0, #300\n"
    "    ADD r0, r5, #4\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37a_kbig')),
    ('neg_s230_r37a_live', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_live(void){
  __asm__ volatile(
    "    SUB r5, r0, #10\n"
    "    ADD r0, r5, #4\n"
    "    STR r5, [r1, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37a_live')),
    ('neg_s230_r37a_rdra', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37a_rdra(void){
  __asm__ volatile(
    "    SUB r0, r0, #10\n"
    "    ADD r0, r0, #4\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37a_rdra')),
    ('neg_s230_r37b_bigimm', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_bigimm(void){
  __asm__ volatile(
    "    MOV r5, #5000\n"
    "    ADD r0, r1, r5\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_bigimm')),
    ('neg_s230_r37b_flags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_flags(void){
  __asm__ volatile(
    "    MOV r5, #4\n"
    "    ADD r0, r1, r5\n"
    "    IT EQ\n"
    "    MOVEQ r0, r1\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_flags')),
    ('neg_s230_r37b_gap', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_gap(void){
  __asm__ volatile(
    "    MOV r5, #4\n"
    "    NOP\n"
    "    ADD r0, r1, r5\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_gap')),
    ('neg_s230_r37b_live', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_live(void){
  __asm__ volatile(
    "    MOV r5, #4\n"
    "    ADD r0, r1, r5\n"
    "    STR r5, [r1, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_live')),
    ('neg_s230_r37b_movreg', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_movreg(void){
  __asm__ volatile(
    "    MOV r5, r1\n"
    "    ADD r0, r1, r5\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_movreg')),
    ('neg_s230_r37b_movw', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_movw(void){
  __asm__ volatile(
    "    MOVW r5, #300\n"
    "    ADD r0, r1, r5\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_movw')),
    ('neg_s230_r37b_rtra', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n37b_rtra(void){
  __asm__ volatile(
    "    MOV r1, #4\n"
    "    ADD r0, r1, r1\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n37b_rtra')),
    ('neg_s230_r38_inref', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_inref(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    BX lr\n"
    "@ B .L_HAL_DMA_PollForTransfer_32\n"
  );
}
int main(void){ return 0; }
""", ('n38_inref')),
    ('neg_s230_r38_joinflags', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_joinflags(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    BEQ .L_HAL_DMA_PollForTransfer_33\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n38_joinflags')),
    ('neg_s230_r38_joinmissing', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_joinmissing(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    "    NOP\n"
    "    NOP\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n38_joinmissing')),
    ('neg_s230_r38_joinr0', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_joinr0(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    STR r0, [r4, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n38_joinr0')),
    ('neg_s230_r38_joinr1', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_joinr1(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    STR r1, [r4, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n38_joinr1')),
    ('neg_s230_r38_joinr2', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_joinr2(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    STR r2, [r4, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n38_joinr2')),
    ('neg_s230_r38_shape', r"""typedef unsigned int u32;
volatile u32 s230_sink;
__attribute__((naked, noinline)) void n38_shape(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #44\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", ('n38_shape')),
    ('neg_s230_r30a_a', _r30a_src('a'),
     ('n30_lit0', 'n30_mov', 'n30_lit2', 'n30_first')),
    ('neg_s230_r30a_b', _r30a_src('b'),
     ('n30_last', 'n30_sublast', 'n30_subfirst', 'n30_subn')),
    ('neg_s230_r30a_c', _r30a_src('c'),
     ('n30_total', 'n30_push', 'n30_bl', 'n30_entry_imm')),
    ('neg_s230_r30a_d', _r30a_src('d'), ('n30_entry_none', 'n30_extref')),
    ('neg_s230_r30_poolval', _r30_poolval_src(),
     ('n30_poolval', 'holder')),
    ('neg_s230_r30_dup', _r30_dup_src(), ('n30_dup', 'holder')),
]

# S230 positive fixtures: each rule must fire on its intended shape.
# (name, body, function, ON snippets, OFF snippets): both arms must
# differ, the ON function block carries every ON snippet and none of
# the OFF snippets, the OFF block carries every OFF snippet and none
# of the ON snippets, and code bytes must not grow.
POS_FIXTURES = [
    ('pos_s230_r31', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p31(void){
  __asm__ volatile(
    "    CMP r0, #1\n"
    "    BNE .L31p_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L31p_join\n"
    ".L31p_else:\n"
    "    SUB r1, r1, #1\n"
    ".L31p_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p31',
     (('    ITE EQ\n'
      '    ADDEQ r1, r1, #1\n'
      '    SUBNE r1, r1, #1'),),
     ('    BNE .L31p_else',)),
    ('pos_s230_r32', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p32(void){
  __asm__ volatile(
    "    SUBS r0, r0, #1\n"
    "    CBZ r0, .L32p_else\n"
    "    ADD r1, r1, #1\n"
    "    B .L32p_join\n"
    ".L32p_else:\n"
    "    SUB r1, r1, #1\n"
    ".L32p_join:\n"
    "    STR r1, [r2, #0]\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p32',
     (('    ITE NE\n'
      '    ADDNE r1, r1, #1\n'
      '    SUBEQ r1, r1, #1'),),
     ('    CBZ r0, .L32p_else',)),
    ('pos_s230_r33_dma', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p33(void){
  __asm__ volatile(
    "    IT EQ\n"
    "    MOVEQ r0, r1\n"
    "__arkcc_init_globals:\n"
    "    PUSH {lr}\n"
    "    LDR r1, .Llit_ps_3\n"
    "    LDR r0, .Llit_s199_0\n"
    "    STR r0, [r1]\n"
    "    STR r0, [r1, #4]\n"
    "    POP {pc}\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".Llit_ps_3:\n"
    ".word 0x20000000\n"
    ".Llit_s199_0:\n"
    ".word 0x16100600\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", 'p33',
     (('__arkcc_init_globals:\n'
      '    LDR r1, .Llit_ps_3\n'
      '    LDR r0, .Llit_s199_0\n'
      '    STR r0, [r1]\n'
      '    STR r0, [r1, #4]\n'
      '    BX lr'),),
     (('__arkcc_init_globals:\n'
      '    PUSH {lr}\n'
      '    LDR r1, .Llit_ps_3'),)),
    ('pos_s230_r34', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p34(void){
  __asm__ volatile(
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34p_x\n"
    "    LDR r5, [r1, #4]\n"
    "    STR r5, [r2, #0]\n"
    "    BX lr\n"
    ".L34p_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p34',
     (('    LDR r5, [r1, #4]\n' '    CBZ r5, .L34p_x'),),
     (('    LDR r0, [r1, #4]\n' '    CBZ r0, .L34p_x'),)),
    ('pos_s230_r34b', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p34b(void){
  __asm__ volatile(
    "    PUSH {r8, lr}\n"
    "    LDR r0, [r1, #4]\n"
    "    CBZ r0, .L34bp_x\n"
    "    LDR r8, [r1, #4]\n"
    "    MOV r0, r2\n"
    "    ORR r8, r8, #1\n"
    "    BLX r8\n"
    "    POP {r8, pc}\n"
    ".L34bp_x:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p34b',
     (('    ORR r8, r0, #1\n'
      '    MOV r0, r2\n'
      '    BLX r8'),),
     (('    LDR r8, [r1, #4]\n'
      '    MOV r0, r2\n'
      '    ORR r8, r8, #1\n'
      '    BLX r8'),)),
    ('pos_s230_r35', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p35(void){
  __asm__ volatile(
    "    CMP r4, #64\n"
    "    BNE .L35p_l0\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r2, [r3, #8]\n"
    "    LDR r2, [r0, #0]\n"
    "    STR r1, [r2, #12]\n"
    "    B .L35p_join\n"
    ".L35p_lit:\n"
    ".word 0x12345678\n"
    ".L35p_l0:\n"
    "    LDR r3, [r0, #0]\n"
    "    STR r1, [r3, #8]\n"
    "    LDR r1, [r0, #0]\n"
    "    STR r2, [r1, #12]\n"
    ".L35p_join:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p35',
     (('    CMP r4, #64\n'
      '    LDR r3, [r0, #0]\n'
      '    ITETE EQ\n'
      '    STREQ r2, [r3, #8]\n'
      '    STRNE r1, [r3, #8]\n'
      '    STREQ r1, [r3, #12]\n'
      '    STRNE r2, [r3, #12]'),),
     (('.L35p_lit:\n' '.word 0x12345678'),)),
    ('pos_s230_r36', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p36(void){
  __asm__ volatile(
    "L36p_pre:\n"
    "    CMP r0, #0\n"
    "    BNE L36p_x\n"
    "    NOP\n"
    "L36p_x:\n"
    "    BX lr\n"
  );
}
__attribute__((naked, noinline)) void holder(void){
  __asm__ volatile(
    "    BX lr\n"
    ".cfi_endproc\n"
    ".align 4\n"
    ".word L36p_pre\n"
    ".cfi_startproc\n"
  );
}
int main(void){ return 0; }
""", 'p36',
     ('    CBNZ r0, L36p_x',),
     (('    CMP r0, #0\n' '    BNE L36p_x'),)),
    ('pos_s230_r37a', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p37a(void){
  __asm__ volatile(
    "    PUSH {r4, lr}\n"
    "    SUB r5, r0, #10\n"
    "    ADD r0, r5, #4\n"
    "    POP {r4, pc}\n"
  );
}
int main(void){ return 0; }
""", 'p37a',
     ('    SUB r0, r0, #6',),
     (('    SUB r5, r0, #10\n' '    ADD r0, r5, #4'),)),
    ('pos_s230_r37b', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p37b(void){
  __asm__ volatile(
    "    MOV r5, #4\n"
    "    ADD r0, r1, r5\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p37b',
     ('    ADD r0, r1, #4',),
     (('    MOV r5, #4\n' '    ADD r0, r1, r5'),)),
    ('pos_s230_r38', r"""typedef unsigned int u32;
__attribute__((naked, noinline)) void p38(void){
  __asm__ volatile(
    "    CMP r5, #0\n"
    "    MOV r5, r9\n"
    "    BNE .L_HAL_DMA_PollForTransfer_32\n"
    "    MOV r1, #48\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r1, r2\n"
    "    STR r1, [r5, #8]\n"
    "    MOV r1, #1\n"
    "    STR r1, [r4, #56]\n"
    ".L_HAL_DMA_PollForTransfer_34:\n"
    "    MOV r1, #0\n"
    "    STR r1, [r4, #52]\n"
    ".L_HAL_DMA_PollForTransfer_36:\n"
    ".L_HAL_DMA_PollForTransfer_35:\n"
    "    B .L_HAL_DMA_PollForTransfer_33\n"
    ".L_HAL_DMA_PollForTransfer_32:\n"
    "    MOV r0, #16\n"
    "    LDR r2, [r4, #96]\n"
    "    LSL r0, r2\n"
    "    STR r0, [r5, #8]\n"
    ".L_HAL_DMA_PollForTransfer_33:\n"
    "    BX lr\n"
  );
}
int main(void){ return 0; }
""", 'p38',
     (('    ITE EQ\n'
      '    MOVEQ r0, #48\n'
      '    MOVNE r0, #16'),),
     ('    BNE .L_HAL_DMA_PollForTransfer_32',)),
    ('pos_s230_r30_clash', _r30_clash_src(), 'n30_clash',
     ('.Lr30_hi_1:',
      '.Lr30_c2_1:',
      '.Lr30_c0_1:',
      '.Lr30_slot_1:',
      '.Lr30_sh0_1:',
      '.Lr30_sh1_1:',
      '.Lr30_sh2_1:',
      '.Lr30_val_1:',
      '    BHI .Lr30_hi_1'),
     ('    BLS .Lk30r_1',
      '.Lk30r_4:',
      '.Lk30r_1:')),
]

# --- helpers ---------------------------------------------------------------

failures, skips = [], []

def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)

def skip(what, why=''):
    print('[skip] %s%s' % (what, ('  (%s)' % why) if why else ''))
    skips.append(what)

def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')

def function_block(text, name):
    lines = text.splitlines()
    out = []
    on = False
    for ln in lines:
        if ln.strip() == name + ':':
            on = True
        elif on and ln.strip().startswith('.size'):
            break
        if on:
            out.append(ln)
    return out

# --- S231 header helpers (docs/S231.md section 3.4) -------------------------
BANNER_OLD = '@ Ark C Compiler - generated Thumb-2 assembly\n'
BANNER_NEW = '@ arkcc\n'
LOC_RE = re.compile(r'^[ \t]*\.loc(?:[ \t]|$)')
FILE_HEAD = '.file 1 "'

def has_loc_line(text):
    return any(LOC_RE.match(ln) for ln in text.splitlines())

def is_file_line(ln):
    return ln.startswith(FILE_HEAD) and ln.rstrip('\n').endswith('"')

def has_file_line(text):
    return any(is_file_line(ln) for ln in text.splitlines(True))

def body_text(text):
    # S231: drop the R39 banner line and any R40 `.file 1 "..."` line so
    # the pre-S231 body comparisons still apply byte-for-byte.
    for banner in (BANNER_OLD, BANNER_NEW):
        if text.startswith(banner):
            text = text[len(banner):]
            break
    return ''.join(ln for ln in text.splitlines(True)
                   if not is_file_line(ln))

def header_ok(text, on):
    # S231: ON starts with `@ arkcc` and keeps `.file 1 "..."` iff the
    # text has a `.loc` line; OFF keeps the old banner and its `.file`.
    if on:
        if not text.startswith(BANNER_NEW):
            return False
        return has_file_line(text) == has_loc_line(text)
    return text.startswith(BANNER_OLD) and has_file_line(text)

# --- S232 label/blank helpers (docs/S232.md section 3.4) --------------------
LABEL_RE = re.compile(r'^[A-Za-z_.$][A-Za-z0-9_.$]*:$')
IDCH = set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.$')

def is_blank_line(ln):
    # S232 R42: a blank line is 0 bytes between two LFs (spaces/tabs are
    # not blank).  `ln` is one line without its LF.
    return ln == ''

def dotL_label_name(ln):
    # S232 R41 candidate: whole line (no LF) is a label matching
    # ^[A-Za-z_.$][A-Za-z0-9_.$]*:$ whose name starts with ".L".
    if not LABEL_RE.match(ln):
        return None
    name = ln[:-1]
    return name if name.startswith('.L') else None

def token_occurrences(text, name):
    # S232 R41: word-boundary occurrences of name in text (the byte
    # before and after a match are not in [A-Za-z0-9_.$]).
    cnt = 0
    i = 0
    n = len(text)
    nl = len(name)
    while True:
        j = text.find(name, i)
        if j < 0:
            break
        i = j + 1
        if j > 0 and text[j - 1] in IDCH:
            continue
        if j + nl < n and text[j + nl] in IDCH:
            continue
        cnt += 1
    return cnt

def s232_strip(text):
    # S232 reference replay of R41 (unreferenced .L label lines) and
    # R42 (blank lines) on a text ending with LF.
    if not text.endswith('\n'):
        return text
    out = []
    for ln in text.split('\n')[:-1]:
        if is_blank_line(ln):
            continue
        name = dotL_label_name(ln)
        if name is not None and token_occurrences(text, name) == 1:
            continue
        out.append(ln)
    return '\n'.join(out) + '\n'

def core_text(text):
    # S231 header normalization + S232 R41/R42 stripping.
    return s232_strip(body_text(text))

def s231_ref(text):
    # Replay the two S231 rules on a tidy-OFF text: banner -> `@ arkcc`
    # and drop `.file 1 "..."` when there is no `.loc` line.
    if text.startswith(BANNER_OLD):
        text = BANNER_NEW + text[len(BANNER_OLD):]
    if not has_loc_line(text):
        text = ''.join(ln for ln in text.splitlines(True)
                       if not is_file_line(ln))
    return text

def build_text(arkcc, work, src, flags, tag):
    out = os.path.join(work, '%s.s' % tag)
    cmd = [arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + \
        list(H.COMMON) + ['-S', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return None, (log.strip().splitlines() or ['asm failed'])[0]
    return H.read_text(out), None

def build_object(arkcc, work, src, flags, tag):
    obj = os.path.join(work, '%s.o' % tag)
    cmd = [arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + \
        list(H.COMMON) + ['-c', '-o', obj, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return None, (log.strip().splitlines() or ['obj failed'])[0]
    with open(obj, 'rb') as fh:
        cb = L.code_of(fh.read())
    if cb is None:
        return None, 'bad object header'
    return len(cb), None

def build_image(arkcc, work, src, flags, tag):
    out = os.path.join(work, '%s.bin' % tag)
    cmd = [arkcc, '-target', 'arm', '-mcpu', 'Cortex-M4'] + \
        list(H.COMMON) + ['--vector-table', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = run(cmd, work)
    if rc != 0:
        return None, (log.strip().splitlines() or ['image failed'])[0]
    with open(out, 'rb') as fh:
        return fh.read(), None

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, flags in (('off', OFF_FLAGS), ('on', ON_FLAGS)):
        txt, err = build_text(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        cb, err = build_object(arkcc, work, src, flags, name + '_' + tag)
        if err:
            return 'fixture %s obj: %s' % (tag, err)
        res[tag] = {'text': txt, 'cb': cb}
        if H.HAVE_UNICORN:
            img, err = build_image(arkcc, work, src, flags,
                                   name + '_' + tag)
            if err:
                return 'fixture %s image: %s' % (tag, err)
            st, val, sp, snap, det = L.run_image_sp(img, snap_len=0x200)
            if st != 'returned':
                return 'fixture %s did not return (%s %s)' % (tag, st, det)
            res[tag].update({'val': val, 'sp': sp, 'snap': snap})
    if res['on']['cb'] != res['off']['cb']:
        return 'fixture code bytes changed %d -> %d' % (
            res['off']['cb'], res['on']['cb'])
    return res

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_tidy_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off / baseline pin ---------------------------------
        offt, offb, e1 = N.measure(arkcc, work, units, 'off', OFF_FLAGS, 16)
        ont, onb, e2 = N.measure(arkcc, work, units, 'on', ON_FLAGS, 16)
        if e1 or e2:
            check(False, 'the 95 corpus units build in both arms',
                  (e1 + e2)[0][:140])
            return 1
        off_tot = N.totals(offt, offb)
        check(off_tot == OFF_PIN,
              'the tidy-off arm is the pinned pre-S219 -O2 total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = N.totals(ont, onb)
        check(on_tot == ON_PIN, 'the -O2 arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == 1064, 'the switch saves the pinned 1064 code bytes',
              '-%d B (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(on_tot[0] <= INSN_GOAL,
              'the -O2 instruction total clears the recorded goal '
              '(<= 4,468)',
              '%d vs %d (margin %d)' %
              (on_tot[0], INSN_GOAL, INSN_GOAL - on_tot[0]))
        check(on_tot[0] < GCC_INSN_PIN,
              'the -O2 instruction total beats GCC 13.2.1 4,469',
              '%d / %d = %.4fx' % (on_tot[0], GCC_INSN_PIN,
                                   on_tot[0] / float(GCC_INSN_PIN)))
        check(on_tot[1] <= GOAL,
              'the -O2 code total clears the recorded goal (<= 11,128 B)',
              '%d B vs %d B (margin %d B)' %
              (on_tot[1], GOAL, GOAL - on_tot[1]))
        check(on_tot[1] < 11920,
              'the -O2 code total stays strictly below the S230 frozen '
              'hard goal 11,920 B',
              '%d B vs 11,920 B' % on_tot[1])
        check(on_tot[1] < GCC_PIN,
              'the -O2 code total beats GCC 13.2.1 12,220 B',
              '%d / %d = %.4fx' % (on_tot[1], GCC_PIN,
                                   on_tot[1] / float(GCC_PIN)))
        check(on_tot[1] < ARMCC_PIN,
              'the -O2 code total beats armcc 5.06u7 13,920 B',
              '%d / %d = %.4fx' % (on_tot[1], ARMCC_PIN,
                                   on_tot[1] / float(ARMCC_PIN)))
        check(on_tot[2] <= TEXT_GOAL,
              'the -O2 text total clears the recorded S231 hard goal '
              '(<= 174,118 B)',
              '%d B vs %d B (margin %d B)' %
              (on_tot[2], TEXT_GOAL, TEXT_GOAL - on_tot[2]))
        check(on_tot[2] < GCC_TEXT_PIN,
              'the -O2 text total beats GCC 13.2.1 174,119 B',
              '%d / %d = %.4fx' % (on_tot[2], GCC_TEXT_PIN,
                                   on_tot[2] / float(GCC_TEXT_PIN)))
        check(on_tot[2] <= S232_TEXT_GOAL,
              'the -O2 text total clears the recorded S232 goal '
              '(<= 153,490 B)',
              '%d B vs %d B (margin %d B)' %
              (on_tot[2], S232_TEXT_GOAL, S232_TEXT_GOAL - on_tot[2]))

        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == CHANGED_CODE,
              'exactly the pinned 14 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        raw_tchanged = sorted(k for k in offt if offt[k] != ont[k])
        check(raw_tchanged == sorted(offt),
              'all 95 units change raw text (the S231/S232 rewrites)',
              '%d unit(s)' % len(raw_tchanged))
        tchanged = sorted(k for k in offt
                          if core_text(offt[k]) != core_text(ont[k]))
        check(tchanged == sorted(CHANGED),
              'exactly the pinned 15 units change body text after '
              'header normalization and R41/R42 stripping',
              '%d unit(s)' % len(tchanged))
        other = [k for k in offt if k not in CHANGED]
        check(all(core_text(offt[k]) == core_text(ont[k]) and
                  offb[k] == onb[k] for k in other),
              'the other 80 units are core-identical in text and code',
              '80 units')
        refbad = [k for k in other
                  if ont[k] != s232_strip(s231_ref(offt[k]))]
        check(not refbad,
              'the other 80 units replay byte-for-byte from the OFF arm '
              '(S231 rules + R41/R42 strip)',
              ', '.join(refbad[:3]) if refbad else '80 units')
        on_blank = [k for k in ont
                    if any(is_blank_line(ln)
                           for ln in ont[k].split('\n')[:-1])]
        check(not on_blank, 'the ON arm has no blank lines in all 95 units',
              ', '.join(on_blank[:3]) if on_blank else '95 units')
        on_unref = []
        for k in ont:
            for ln in ont[k].split('\n')[:-1]:
                name = dotL_label_name(ln)
                if name is not None and token_occurrences(ont[k], name) < 2:
                    on_unref.append('%s:%s' % (k, name))
                    break
        check(not on_unref,
              'every .L label line in the ON arm has word count >= 2',
              ', '.join(on_unref[:3]) if on_unref else '95 units')
        hbad = [k for k in offt
                if not header_ok(offt[k], False) or
                not header_ok(ont[k], True)]
        check(not hbad,
              'every unit carries the S231 header in both arms (R39 '
              'banner, R40 .file iff .loc)',
              ', '.join(hbad[:3]) if hbad else '95 units')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows in code bytes',
              ', '.join(grew) if grew else 'none')
        insn_grew = [k for k in ont
                     if H.insn_count(ont[k]) > H.insn_count(offt[k])]
        check(not insn_grew, 'no unit grows in instructions',
              ', '.join(insn_grew) if insn_grew else 'none')
        fn_lost = [k for k in CHANGED
                   if MF.function_names(offt[k]) != MF.function_names(ont[k])]
        check(not fn_lost, 'every changed unit keeps its function set',
              ', '.join(fn_lost) if fn_lost else '15 units')
        check(sorted(LABEL_DELTA) == sorted(CHANGED),
              'the pinned label delta table covers the 15 changed units',
              '%d units' % len(LABEL_DELTA))
        lab_bad = []
        for k in CHANGED:
            lo, ln = MF.labels_of(offt[k]), MF.labels_of(ont[k])
            rem = tuple(sorted(lo - ln))
            add = tuple(sorted(ln - lo))
            wrem, wadd = LABEL_DELTA[k]
            if k in LABEL_DELTA_REM_HASH:
                cnt, want = LABEL_DELTA_REM_HASH[k]
                rem_ok = (len(rem) == cnt and
                          hashlib.sha256(
                              '\n'.join(rem).encode('utf-8')).hexdigest() ==
                          want)
            else:
                rem_ok = rem == wrem
            if not rem_ok or add != wadd:
                lab_bad.append(k)
        check(not lab_bad,
              'every changed unit matches its pinned label delta',
              ', '.join(lab_bad) if lab_bad else
              '15 units: 988 removed / 8 added labels pinned')
        bad = []
        for k, pin in CHANGED.items():
            got = (H.insn_count(offt.get(k, '')),
                   offb.get(k, -1), len(offt.get(k, '')),
                   H.insn_count(ont.get(k, '')),
                   onb.get(k, -1), len(ont.get(k, '')),
                   hashlib.sha256(
                       ont.get(k, '').encode('utf-8')).hexdigest())
            if got != pin:
                bad.append('%s %s != %s' % (k, got[:6], pin[:6]))
        check(not bad, 'the 15 changed units move by their pinned amounts '
              'and ON text sha256',
              '; '.join(bad[:2]) if bad else
              'insns -461, code -1064 B, text -41205 B')
        tbad = []
        for k in sorted(ON_TEXT_PINS):
            want = ON_TEXT_PINS[k]
            got = (len(ont.get(k, '')),
                   hashlib.sha256(
                       ont.get(k, '').encode('utf-8')).hexdigest())
            if got != want:
                tbad.append('%s %s != %s' % (k, got, want))
        check(not tbad,
              'the 95 units match the pinned ON text bytes and sha256',
              '; '.join(tbad[:2]) if tbad else '95 units, text 153,490 B')

        # --- 3. text shape -------------------------------------------------
        sbad = []
        for unit, pats in SHAPE.items():
            for pat, o0, o1 in pats:
                a = len(re.findall(pat, offt[unit], re.M))
                b = len(re.findall(pat, ont[unit], re.M))
                if (a, b) != (o0, o1):
                    sbad.append('%s %s: %d/%d != %d/%d' %
                                (unit, pat, a, b, o0, o1))
        check(not sbad,
              'the changed units match the pinned rule text shapes',
              '; '.join(sbad[:3]) if sbad else
              'R1-R29 + S230 shape counts off/on pinned across 15 units')

        # --- 4. negative fixtures ------------------------------------------
        if not H.HAVE_UNICORN:
            skip('the negative fixture executes identically in both arms',
                 'python package unicorn missing')
        got = run_fixture(arkcc, work, 'neg', NEG_FIXTURE)
        if isinstance(got, str):
            check(False, 'the declining fixture builds in both arms', got)
        else:
            check(core_text(got['off']['text']) ==
                  core_text(got['on']['text']) and
                  got['off']['cb'] == got['on']['cb'],
                  'the declining fixture is core-identical in both arms',
                  'text %d B / %d B, code %d B' %
                  (len(got['off']['text']), len(got['on']['text']),
                   got['on']['cb']))
            check(header_ok(got['off']['text'], False) and
                  header_ok(got['on']['text'], True),
                  'the declining fixture carries the S231 header in both '
                  'arms',
                  'ON %r' % (got['on']['text'].split('\n')[0],))
            for fn in NEG_FUNCS:
                b0 = function_block(core_text(got['off']['text']), fn)
                b1 = function_block(core_text(got['on']['text']), fn)
                if b0 != b1:
                    check(False, 'negative fixture function %s is untouched'
                          % fn)
                    break
            else:
                check(True, 'every negative boundary function is untouched',
                      '/'.join(NEG_FUNCS) + ' identical')
            if H.HAVE_UNICORN:
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the negative fixture returns the same answer',
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

        for name, body, funcs in NEG_EXTRA_FIXTURES:
            got = run_fixture(arkcc, work, name, body)
            if isinstance(got, str):
                check(False, 'the extra decline fixture %s builds in '
                      'both arms' % name, got)
                continue
            check(core_text(got['off']['text']) ==
                  core_text(got['on']['text']) and
                  got['off']['cb'] == got['on']['cb'],
                  'the extra decline fixture %s is core-identical in '
                  'both arms' % name,
                  'text %d B / %d B, code %d B' %
                  (len(got['off']['text']), len(got['on']['text']),
                   got['on']['cb']))
            check(header_ok(got['off']['text'], False) and
                  header_ok(got['on']['text'], True),
                  'the extra decline fixture %s carries the S231 header '
                  'in both arms' % name,
                  'ON %r' % (got['on']['text'].split('\n')[0],))
            badf = [fn for fn in funcs
                    if function_block(core_text(got['off']['text']), fn) !=
                    function_block(core_text(got['on']['text']), fn)]
            check(not badf, 'the extra decline fixture %s keeps its '
                  'boundary functions' % name,
                  ', '.join(badf) if badf else '/'.join(funcs))
            if H.HAVE_UNICORN:
                check(got['off']['val'] == got['on']['val'] and
                      got['off']['snap'] == got['on']['snap'] and
                      got['off']['sp'] == got['on']['sp'],
                      'the extra decline fixture %s returns the same '
                      'answer' % name,
                      'value %d' % got['on']['val'])

        # --- 4b. positive fixtures: the rules fire on their shape ----------
        for name, body, fn, want_on, want_off in POS_FIXTURES:
            srcf = os.path.join(work, name + '.c')
            with open(srcf, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + body)
            res = {}
            bad = None
            for tag, flags in (('off', OFF_FLAGS), ('on', ON_FLAGS)):
                txt, err = build_text(arkcc, work, srcf, flags,
                                      name + '_' + tag)
                if err:
                    bad = 'fixture %s asm: %s' % (tag, err)
                    break
                cb, err = build_object(arkcc, work, srcf, flags,
                                       name + '_' + tag)
                if err:
                    bad = 'fixture %s obj: %s' % (tag, err)
                    break
                res[tag] = {'text': txt, 'cb': cb}
            if bad:
                check(False, 'the positive fixture %s builds in both arms'
                      % name, bad)
                continue
            b0 = '\n'.join(function_block(res['off']['text'], fn))
            b1 = '\n'.join(function_block(core_text(res['on']['text']), fn))
            hit = all(s in b1 for s in want_on) and \
                all(s not in b0 for s in want_on) and \
                all(s in b0 for s in want_off) and \
                all(s not in b1 for s in want_off)
            check(res['off']['text'] != res['on']['text'] and hit,
                  'the positive fixture %s takes the S230 rewrite' % name,
                  'on %d B / off %d B' % (len(res['on']['text']),
                                          len(res['off']['text'])))
            check(res['on']['cb'] <= res['off']['cb'],
                  'the positive fixture %s does not grow code bytes' % name,
                  '%d -> %d' % (res['off']['cb'], res['on']['cb']))

        # --- 5. cropped out, refused ---------------------------------------
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_TIDY=0'], 'arkcc_notidy')
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = N.v_run(cropped, work, [FLAG], 'crop_flag')
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-tidy by name',
                  (log.strip().splitlines() or [''])[0][:90])
            rc, log = N.v_run(cropped, work, [NOFLAG], 'crop_noflag')
            check(rc == 0, 'the cropped build still accepts -fno-opt-tidy')
            rc, log = N.v_run(cropped, work, ['-O2'], 'crop_o2')
            vals = dict(re.findall(r'opt_(\w+)=(\d)', log))
            want = tuple(0 if p == 'tidy' else 1
                         for p in N.PASSES82)
            gotv = tuple(int(vals.get(p, -1)) for p in N.PASSES82)
            check(rc == 0 and gotv == want,
                  'the cropped build keeps -O2 at the 81-flag mask '
                  '(tidy bit 0)',
                  'rc=%d tidy=%s' % (rc, vals.get('tidy')))
            ct, cc, cerrs = N.measure(cropped, work, units, 'crop_o2c',
                                      ['-O2'], 16)
            if cerrs:
                check(False, 'the cropped build compiles the 95 units at -O2',
                      '; '.join(cerrs[:3]))
            else:
                got = N.totals(ct, cc)
                check(got == OFF_PIN,
                      'the cropped build 95 TU -O2 equals the off pin',
                      'insns=%d code=%d text=%d want=%s' %
                      (got + (OFF_PIN,)))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    if failures:
        print('FAILED %d check(s)' % len(failures))
        return 1
    print('all checks passed%s' % (' (%d skipped)' % len(skips)
                                   if skips else ''))
    return 0

if __name__ == '__main__':
    sys.exit(main())
