#!/usr/bin/env python3
"""Gate for -fopt-tidy (S222, docs/S222TIDY.md).

`-fopt-tidy` is a per-TU text pass over the finished Thumb assembly of the
ARM backend, mounted right after the chainpred pass.  It runs the ten local
peephole rules R1-R10 of the frozen S220 criteria (section 2.2), the
S221 batch of docs/S221TIDY.md and the S222 batch of docs/S222TIDY.md:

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
       (rT dead after the MOV; UXTB/UXTH, UDIV, LDR and commutative ALU)
  R17  AND/ORR/EOR/BIC rT,rS,X + MOV rX,rT -> OP rX,rS,X (rT dead)
  R18  AND rD,rS,#(1<<k) + CMP rD,#(1<<k) + BEQ/BNE -> ANDS rD,rS,#(1<<k)
       + BNE/BEQ (single-bit mask, flags dead after branch)
  R19  MOVW rD,#imm (low rD) -> LDR rD,.Llit_* when a forward pool word
       already holds imm and the narrow LDR offset fits 0..1020
  R20  Bcc/CBZ/CBNZ L + B L -> delete the conditional branch, keep B L

R13 was withdrawn: its candidate LDR/STR copy shape had no corpus hit.

What this gate pins:

  1. OFF IS OFF.  `-O2` + the 82 explicit flags + `-fno-opt-tidy` (the
     pre-S219 `-O2` preset: 81 flags) reproduces the S218 totals 4,923
     instructions / 12,192 code bytes / 200,519 text bytes.
  2. WHAT IT IS WORTH.  `-O2` moves the 95 TU corpus to 4,873 instructions
     / 12,048 code bytes / 199,597 text bytes (-144 B, -1.18%), clearing
     the frozen hard goal <= 12,048 B and 172 B below GCC 13.2.1 (12,220 B);
     armcc 5.06u7 is 13,920 B.  Exactly 14 units change text and 13 change
     code bytes, by their pinned (insns, code bytes, text bytes) and ON
     text sha256; no unit grows in code bytes or instructions; the other 81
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
     hal, dma, flash, flash_ex and ll_utils; S222 R17 logical+MOV fold in
     flash_ex, R18 ANDS/branch inversion in rcc_ex, R19 MOVW->LDR pool
     loads in dma_ex, and R20 same-target branch merge in dma).
  4. IT DECLINES WHEN IT MUST.  Negative fixtures (volatile duplicate load,
     large-immediate MOVW, duplicate mask with live result, mask after a
     clobber, tail chain, plus the R7 imm>255, R8 live result, R9 clobbered
     base / call in range / referenced label, R10 live shift-count, and
     S221 R11 non-power-of-two / live result / high register, R12
     mismatched destination or source, R14 live narrow result, R15 chain
     with live stored value / non-ORR chain, R16 non-commutative shift
     result copied by MOV boundaries, and S222 R17 non-matching source /
     live temp, R18 multi-bit mask, R19 MOVW with no matching pool word,
     R20 different branch targets)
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
ON_PIN = (4873, 12048, 199597)
# GCC 13.2.1 -O2 frozen baseline (docs/GCC_BASELINE.md).
GCC_PIN = 12220
# armcc 5.06u7 baseline.
ARMCC_PIN = 13920
# Frozen hard goal.
GOAL = 12048

# unit: (off insns, off code, off text, on insns, on code, on text,
#        on text sha256) -- section 2.2 / section 5 table.
CHANGED = {
    'main.c': (
        65, 180, 2180, 62, 172, 2138,
        '262268f3ba891bafab036331afcf420d2f84ef41583f3f50c2e8275134e2f87d'),
    'stm32f4xx_hal.c': (
        189, 508, 9529, 185, 496, 9467,
        'c687b8e9728f0457862be1e698c06112cd9892d255a5a3adbfa84e7e2fd5754d'),
    'stm32f4xx_hal_cortex.c': (
        318, 800, 12849, 313, 792, 12762,
        '664ef94c543f40d16cc64581603e13b41dd6badb92ec72131caa812628ef211d'),
    'stm32f4xx_hal_dma.c': (
        838, 1876, 27857, 836, 1864, 27792,
        '6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee'),
    'stm32f4xx_hal_dma_ex.c': (
        484, 1132, 25555, 473, 1104, 25418,
        'b1f54ba39615098d650115e40627686788febbd9b642153a19859d02a121e638'),
    'stm32f4xx_hal_exti.c': (
        241, 568, 8532, 241, 564, 8523,
        '7859d7fb4145bb4807dc5f76c773c55f1ed4f32e0a54628c9daa2d484affcd37'),
    'stm32f4xx_hal_flash.c': (
        333, 828, 12872, 331, 816, 12821,
        'fbb8a0b6bac106321863aa447ea042221d6a70b935073f7e2e18a04e29bb4554'),
    'stm32f4xx_hal_flash_ex.c': (
        370, 912, 12913, 357, 884, 12715,
        'a99effa69e9bd86058fded6597b296c5b7626832f8be1fd4656737b1d59660f3'),
    'stm32f4xx_hal_gpio.c': (
        351, 872, 10241, 351, 868, 10234,
        '65fad335078c5c4e4ef32f758a4e34b2d4a8fd1b60c9c5df97e9bd1e1cfc2dd2'),
    'stm32f4xx_hal_pwr.c': (
        151, 396, 7199, 151, 392, 7201,
        '265386e0e00f2f4b9a6501b5bb5abc2950961c82025b580c474c0ac7e64e9dac'),
    'stm32f4xx_hal_pwr_ex.c': (
        118, 312, 6690, 117, 312, 6655,
        '3296281030994a15f13c719b01f0935189b2c02487ff835069e4e58a6b5c45e4'),
    'stm32f4xx_hal_rcc.c': (
        725, 1844, 26091, 720, 1832, 25932,
        'effaeb66314814b8d16755e24651585562dd16eaa40ad079fe31fb257b338952'),
    'stm32f4xx_hal_rcc_ex.c': (
        346, 932, 12627, 345, 928, 12609,
        '9972deb32aed5d76881c4abc5f5d0312af74286f3597b9a6d6c9117aa27106d6'),
    'stm32f4xx_ll_utils.c': (
        274, 696, 11126, 271, 688, 11072,
        '370725f737c58f7d821bba593bc058f8b6f0ce7639caa0a1acd6c82482d81fa7'),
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
        (r'^\s*AND r2, r1, #65536$', 1, 0),
        (r'^\s*LSLS r2, r1, #15$', 0, 1),
        (r'^\s*CBZ r2, \.L_FLASH_WaitForLastOperation_1$', 1, 0),
        (r'^\s*BPL \.L_FLASH_WaitForLastOperation_1$', 0, 1),
        (r'^\s*AND r2, r1, #1$', 1, 0),
        (r'^\s*LSLS r2, r1, #31$', 0, 1),
        (r'^\s*CBZ r2, \.L_FLASH_WaitForLastOperation_7$', 1, 0),
        (r'^\s*BPL \.L_FLASH_WaitForLastOperation_7$', 0, 1),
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
    ],
    'stm32f4xx_hal_gpio.c': [
        (r'^\s*MOV r3, #1$', 2, 0),
        (r'^\s*MOV r4, #1$', 0, 2),
        (r'^\s*LSL r4, r3, r6$', 1, 0),
        (r'^\s*LSL r4, r3, r10$', 1, 0),
        (r'^\s*LSLS r4, r6$', 0, 1),
        (r'^\s*LSLS r4, r7$', 0, 1),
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
    ],
    'stm32f4xx_ll_utils.c': [
        (r'^\s*CMP r3, #49152$', 1, 0),
        (r'^\s*AND r3, r4, #49152$', 2, 1),
        (r'^\s*UDIV r2, r0, r1$', 1, 0),
        (r'^\s*UDIV r0, r0, r1$', 0, 1),
        (r'^\s*MOV r0, r2$', 1, 0),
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
  return (int)((r + side) & 0x7f);
}
"""

NEG_FUNCS = ('vol_dup', 'big_imm', 'big_movw', 'same_mask_twice',
             'mask_changes', 'tail_chain', 'r7_imm300', 'r8_live',
             'r9_rx', 'r9_call', 'r9_lab', 'r10_rtlive',
             'n11_nonpow2', 'n11_rdlive', 'n11_high', 'n12_ne', 'n12_diff',
             'm14_b', 'r15_live_e', 'n15_eor', 'r16_getp',
             'n17_src', 'n17_live_c', 'n17_live_d', 'n18_multi',
             'n19_lit', 'n20_targets')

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
        check(saved == 144, 'the switch saves the pinned 144 code bytes',
              '-%d B (%.2f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(on_tot[1] <= GOAL,
              'the -O2 code total clears the frozen goal (<= 12,048 B)',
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
              'exactly the pinned 13 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        tchanged = sorted(k for k in offt if offt[k] != ont[k])
        check(tchanged == sorted(CHANGED),
              'exactly the pinned 14 units change text',
              '%d unit(s)' % len(tchanged))
        other = [k for k in offt if k not in CHANGED]
        check(all(offt[k] == ont[k] and offb[k] == onb[k] for k in other),
              'the other 81 units are byte-identical in text and code',
              '81 units')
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
              ', '.join(fn_lost) if fn_lost else '14 units')
        lab_lost = [k for k in CHANGED
                    if MF.labels_of(offt[k]) != MF.labels_of(ont[k])]
        check(not lab_lost, 'every changed unit keeps its label set',
              ', '.join(lab_lost) if lab_lost else '14 units')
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
        check(not bad, 'the 14 changed units move by their pinned amounts '
              'and ON text sha256',
              '; '.join(bad[:2]) if bad else
              'insns -50, code -144 B, text -922 B')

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
              'R1-R20 shape counts off/on pinned across 14 units')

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
