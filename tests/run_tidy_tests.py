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
  2. WHAT IT IS WORTH.  `-O2` moves the 95 TU corpus to 4,847 instructions
     / 11,920 code bytes / 199,346 text bytes (-272 B, -2.23%), 300 B
     below GCC 13.2.1 (12,220 B); armcc 5.06u7 is 13,920 B.  The S229
     frozen hard goal of 11,920 B is met exactly; GOAL records the
     measured 11,920 B (the S228 goal of 11,952 B was met exactly, see
     docs/S228LITPOOL.md section 3.2).  Exactly
     15 units change text and 14 change
     code bytes, by their pinned (insns, code bytes, text bytes) and ON
     text sha256; no unit grows in code bytes or instructions; the other 80
     are byte-identical in text and code; the function and label sets are
     preserved in every changed unit.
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
     (R29a type 1)).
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
     candidate -- in small fixtures)
     stay byte-identical in both arms and
     return the same value, snapshot and sp (unicorn part skipped if
     missing).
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
# With tidy in the `-O2` preset.
ON_PIN = (4847, 11920, 199346)
# GCC 13.2.1 -O2 frozen baseline (docs/GCC_BASELINE.md).
GCC_PIN = 12220
# armcc 5.06u7 baseline.
ARMCC_PIN = 13920
# Recorded goal.  The S229 frozen hard goal is 11,920 B (docs/S229HIREGLIT.md
# section 3.2); the measured total is 11,920 B, met exactly.  (The S228
# frozen goal was 11,952 B; the measured total was 11,952 B, met exactly,
# docs/S228LITPOOL.md section 3.2.)
GOAL = 11920

# unit: (off insns, off code, off text, on insns, on code, on text,
#        on text sha256) -- section 2.2 / section 5 table.
CHANGED = {
    'main.c': (
        65, 180, 2180, 62, 172, 2138,
        '262268f3ba891bafab036331afcf420d2f84ef41583f3f50c2e8275134e2f87d'),
    'stm32f4xx_hal.c': (
        189, 508, 9529, 184, 492, 9452,
        '4e578f631f30567dd0797b6049e7ce3eb02b8f6c13cfce15d17df78c0f65b0c2'),
    'stm32f4xx_hal_cortex.c': (
        318, 800, 12849, 313, 792, 12762,
        '664ef94c543f40d16cc64581603e13b41dd6badb92ec72131caa812628ef211d'),
    'stm32f4xx_hal_dma.c': (
        838, 1876, 27857, 836, 1864, 27792,
        '6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee'),
    'stm32f4xx_hal_dma_ex.c': (
        484, 1132, 25555, 473, 1096, 25432,
        'd7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b'),
    'stm32f4xx_hal_exti.c': (
        241, 568, 8532, 236, 552, 8453,
        'acffd9579d47315c7bfd69abd42902f16ab1068fb4b6dcd9929df7e8a130222d'),
    'stm32f4xx_hal_flash.c': (
        333, 828, 12872, 330, 808, 12797,
        'e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec'),
    'stm32f4xx_hal_flash_ex.c': (
        370, 912, 12913, 357, 876, 12724,
        'f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340'),
    'stm32f4xx_hal_gpio.c': (
        351, 872, 10241, 347, 856, 10178,
        '1a87d3a5cfba1a2b62ae2204905cdf6ac0ce62780c68663b458d8e2cc46baae6'),
    'stm32f4xx_hal_pwr.c': (
        151, 396, 7199, 149, 384, 7161,
        '0c4100866e673b39bab8332592677255c0bd9665ae4531f38bed11023049560f'),
    'stm32f4xx_hal_pwr_ex.c': (
        118, 312, 6690, 117, 312, 6655,
        '3296281030994a15f13c719b01f0935189b2c02487ff835069e4e58a6b5c45e4'),
    'stm32f4xx_hal_rcc.c': (
        725, 1844, 26091, 712, 1792, 25944,
        '8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6'),
    'stm32f4xx_hal_rcc_ex.c': (
        346, 932, 12627, 341, 912, 12536,
        '19cf40939259529fca0fee03c32e14f0bbe3c9da52278b5e09c3fc12112b3e82'),
    'stm32f4xx_ll_utils.c': (
        274, 696, 11126, 270, 680, 11069,
        'e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660'),
    'system_stm32f4xx.c': (
        73, 208, 2656, 73, 204, 2651,
        '76db49cc0257610df08063af446557a74498217a74cc37877310b1b8208d78ee'),
}

CHANGED_CODE = sorted(k for k, pin in CHANGED.items()
                      if pin[1] != pin[4])

# unit: list of (regex, off count, on count) -- text-shape pins.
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
        (r'^\s*LDR r1, \.Llit_ps_12$', 1, 2),
        (r'^\s*ADD r1, r1, #4$', 0, 1),
    ],
    'stm32f4xx_hal_cortex.c': [
        (r'^\s*B \.Ltailfold_0$', 1, 0),
        (r'^\s*BLT \.Ltailfold_0$', 0, 1),
        (r'^\s*UXTB r1, r0$', 2, 0),
        (r'^\s*UXTB r0, r1$', 2, 0),
        (r'^\s*STRB r0, \[r3\]$', 2, 2),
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
        (r'^\s*LDR r1, \.Llit_ps_5$', 3, 5),
        (r'^\s*MOVW r0, #256$', 2, 0),
        (r'^\s*LDR r0, \.Llit_lp_16$', 4, 6),
        (r'^\s*LDR r9, \.Llit_ps_0$', 1, 0),
        (r'^\s*MOV r2, r9$', 1, 0),
        (r'^\s*LDR r2, \.Llit_ps_0$', 0, 1),
        (r'^\s*LDR r10, \.Llit_ps_3$', 1, 0),
        (r'^\s*MOV r5, r10$', 1, 0),
        (r'^\s*LDR r5, \.Llit_ps_3$', 0, 1),
        (r'^\s*LDR r1, \.Llit_ps_3$', 0, 2),
        (r'^\s*STR r0, \[r10, #0\]$', 2, 0),
        (r'^\s*STR r0, \[r1, #0\]$', 19, 19),
    ],
    'stm32f4xx_hal_exti.c': [
        (r'^\s*MOV r4, #1$', 5, 3),
        (r'^\s*MOV r3, #1$', 0, 2),
        (r'^\s*MOV r2, #1$', 1, 2),
        (r'^\s*MOV r1, #1$', 3, 2),
        (r'^\s*LSL r3, r4, r0$', 2, 0),
        (r'^\s*LSLS r3, r0$', 0, 2),
        (r'^\s*LSL r2, r1, r0$', 1, 0),
        (r'^\s*LSLS r2, r0$', 0, 1),
        (r'^\s*BIC r5, r3$', 0, 2),
        (r'^\s*MVN r6, r3$', 2, 0),
        (r'^\s*BIC r3, r1$', 0, 1),
        (r'^\s*MVN r1, r1$', 1, 0),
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
    ],
    'stm32f4xx_hal_flash_ex.c': [
        (r'^\s*CMP r0, #0$', 0, 1),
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
        (r'^\s*B \.L_HAL_RCC_OscConfig_\d+$', 14, 9),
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
        (r'^\.Llit_ps_7:\n    \.word 0x40007000\n\.Llit_lp_0:$', 0, 1),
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
    ],
    'system_stm32f4xx.c': [
        (r'^\s*\.arkdata$', 1, 0),
        (r'^\s*MOVW r1, #20$', 1, 0),
        (r'^\s*MOVT r1, #8192$', 1, 0),
        (r'^\s*LDR r1, \.Llit_ps_6$', 2, 3),
        (r'^\s*ADD r1, r1, #16$', 0, 1),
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
  if (x & 1u) r += 1;
  if (x & 2u) r += 2;
  if (x & 4u) r += 4;
  if (x & 8u) r += 8;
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
  if (x & 3u) side += 1u; else side += 2u;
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
  if (t == 3u) side += 1u; else side += 2u;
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
  if (x <= 3u) side += 1u; else side += 2u;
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
        check(saved == 272, 'the switch saves the pinned 272 code bytes',
              '-%d B (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(on_tot[1] <= GOAL,
              'the -O2 code total clears the recorded goal (<= 11,920 B)',
              '%d B vs %d B (margin %d B)' %
              (on_tot[1], GOAL, GOAL - on_tot[1]))
        check(on_tot[1] < GCC_PIN,
              'the -O2 code total beats GCC 13.2.1 12,220 B',
              '%d / %d = %.4fx' % (on_tot[1], GCC_PIN,
                                   on_tot[1] / float(GCC_PIN)))
        check(on_tot[1] < ARMCC_PIN,
              'the -O2 code total beats armcc 5.06u7 13,920 B',
              '%d / %d = %.4fx' % (on_tot[1], ARMCC_PIN,
                                   on_tot[1] / float(ARMCC_PIN)))

        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == CHANGED_CODE,
              'exactly the pinned 14 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        tchanged = sorted(k for k in offt if offt[k] != ont[k])
        check(tchanged == sorted(CHANGED),
              'exactly the pinned 15 units change text',
              '%d unit(s)' % len(tchanged))
        other = [k for k in offt if k not in CHANGED]
        check(all(offt[k] == ont[k] and offb[k] == onb[k] for k in other),
              'the other 80 units are byte-identical in text and code',
              '80 units')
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
        lab_lost = [k for k in CHANGED
                    if MF.labels_of(offt[k]) != MF.labels_of(ont[k])]
        check(not lab_lost, 'every changed unit keeps its label set',
              ', '.join(lab_lost) if lab_lost else '15 units')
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
              'insns -76, code -272 B, text -1173 B')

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
              'R1-R29 shape counts off/on pinned across 15 units')

        # --- 4. negative fixtures ------------------------------------------
        if not H.HAVE_UNICORN:
            skip('the negative fixture executes identically in both arms',
                 'python package unicorn missing')
        got = run_fixture(arkcc, work, 'neg', NEG_FIXTURE)
        if isinstance(got, str):
            check(False, 'the declining fixture builds in both arms', got)
        else:
            check(got['off']['text'] == got['on']['text'] and
                  got['off']['cb'] == got['on']['cb'],
                  'the declining fixture is byte-identical in both arms',
                  'text %d B, code %d B' % (len(got['on']['text']),
                                            got['on']['cb']))
            for fn in NEG_FUNCS:
                b0 = function_block(got['off']['text'], fn)
                b1 = function_block(got['on']['text'], fn)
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
            check(got['off']['text'] == got['on']['text'] and
                  got['off']['cb'] == got['on']['cb'],
                  'the extra decline fixture %s is byte-identical in '
                  'both arms' % name,
                  'text %d B, code %d B' % (len(got['on']['text']),
                                            got['on']['cb']))
            badf = [fn for fn in funcs
                    if function_block(got['off']['text'], fn) !=
                    function_block(got['on']['text'], fn)]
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
