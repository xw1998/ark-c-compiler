#!/usr/bin/env python3
"""Gate for -fopt-tailfold (S200, docs/S200TAILFOLD.md).

`-fopt-tailfold` is an opt-in TU-level text pass over the finished Thumb
assembly of a translation unit, run after `-fopt-slimarm`.  Its nine rules
work on the same text in a fixed order:

  R1  redundant stack reload: a second `LDR rD, [sp, #off]` while rD still
      holds the value loaded from that slot (no store to the slot, rD
      redefinition, call or sp change in between) is deleted;
  R2  logical 2-op narrowing: 4-byte `ORR/AND/BIC/EOR rD, rD, rS` becomes
      the 2-byte `...S rD, rS` form (flags dead), and the 4-byte `...S
      rD, rD, rS` form becomes 2-byte `...S rD, rS`;
  R3  three-operand temporary fold: `OP t, a, b; MOV d, t` becomes
      `OPS d, other` and the `MOV` is deleted;
  R4  call-argument-aware bit-test fold: `AND(S) rD, rA, #mask` followed by
      `CBZ/CBNZ`, `BEQ/BNE` or `CMP rD, #0|#mask` + `BEQ/BNE` becomes
      `LSLS rD, rA, #(31-k)` + `BPL/BMI`, using real call-argument masks so
      a zero-argument `BL` between the mask and the branch does not block;
  R5  Bcc-over-B inversion: `Bcc Lx; B Ly; Lx:` becomes `B!cc Ly` and the
      `B` is deleted;
  R6  low-source MOV copy elimination: `MOV d, src` is deleted and the
      region where d is live is re-pointed at src;
  R7  zero literal pool word: `LDR rD, lab` with value 0 becomes
      `MOV rD, #0` and the `.word` is deleted (label kept); relocation
      entries (`.arkdata...` marker on the line above the label) are
      never folded;
  R8  duplicate literal pool word merge: references to an earlier equal
      pool word are redirected to the last one and the `.word` deleted;
  R9  cross-function common tail merge: an identical >=4-byte return tail
      is kept once, a `.Ltailfold_N:` label is inserted before it, and the
      other functions end in `B .Ltailfold_N` (their tail lines cleared).

Existing labels, directives, functions and untouched lines stay byte-exact;
the only new labels are `.Ltailfold_*`.

What this gate pins (the frozen S200 admission numbers, docs/S200TAILFOLD.md):

  1. OFF IS OFF.  All 95 corpus units on the S199 ON arm
     (GA.BASE_ARGS + GA.FLAG + -fopt-slimarm) are byte-identical in -c code
     bytes and -S text with and without `-fno-opt-tailfold`; the off totals
     are the pinned S199 ON figures 5,237 instructions / 12,916 code bytes /
     229,069 text bytes.
  2. WHAT IT IS WORTH.  With -fopt-tailfold the corpus moves to 5,175
     instructions / 12,700 code bytes / 228,280 text bytes (-216 B,
     -1.6723%); no unit grows; 12 units change code bytes and 13 units
     change text (stm32f4xx_hal_exti.c changes text but not code bytes);
     every unit keeps its function set, label set and instruction count or
     shrinks.  The 200 B admission bar is met with 16 B to spare.
     12,700 B is 0.9124x armcc's 13,920 B (1,220 B below).
  3. TEXT SHAPE (as recorded in S200TAILFOLD.md section 5).  The thirteen
     changed units only contain the S200 nine-rule shapes; the pinned
     tallies are R7 = 0 (all zero pool words in the corpus are relocation
     entries and must stay `.word`) and total -62 instructions.
  4. THE ANSWER DOES NOT CHANGE.  Emit-and-run fixtures cover R1+R2+R3,
     R4, R5, R6 and R9 positives (including a zero-argument call inside
     the R4 site), plus byte-identical negatives for R1, R2, R3, R4 (rD
     live after the branch) and R9; gaps are recorded by name rather than
     faked.  Both arms return the same value, 512-byte SRAM snapshot and
     sp, and the on arm's code is never larger.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_TAILFOLD=0
     refuses `-fopt-tailfold` by name (C3900U), still accepts
     `-fno-opt-tailfold`, and writes the same text and object as the full
     build when no tailfold flag is given.

Usage: run_tailfold_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF
import run_microfold_tests as MF
import run_guardfold_tests as G
import run_guardarm_tests as GA
import run_slimarm_tests as S

FLAG = '-fopt-tailfold'
NOFLAG = '-fno-opt-tailfold'

# OFF arm = S199 ON arm (S198 ON + -fopt-slimarm).
BASE_ARGS = S.BASE_ARGS + [S.FLAG]

# Baseline arm pins: (insns, code, text).
OFF_PIN = (5238, 12916, 229084)
# With -fopt-tailfold.
ON_PIN = (5176, 12700, 228295)
# Frozen admission bar; S200 meets it by 16 B.
BAR = 200
SAVED_PIN = OFF_PIN[1] - ON_PIN[1]
RATIO_PIN = 9124           # round(on * 10000 / 13920) = 0.9124x armcc

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal.c':                (532, 508),
    'stm32f4xx_hal_cortex.c':         (824, 820),
    'stm32f4xx_hal_dma.c':            (1908, 1900),
    'stm32f4xx_hal_dma_ex.c':         (1496, 1480),
    'stm32f4xx_hal_flash.c':          (840, 828),
    'stm32f4xx_hal_flash_ex.c':       (1012, 1000),
    'stm32f4xx_hal_gpio.c':           (900, 880),
    'stm32f4xx_hal_pwr.c':            (408, 392),
    'stm32f4xx_hal_pwr_ex.c':         (340, 312),
    'stm32f4xx_hal_rcc.c':            (1872, 1836),
    'stm32f4xx_hal_rcc_ex.c':         (952, 928),
    'stm32f4xx_ll_utils.c':           (744, 728),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal.c':                (9634, 9600,
        '4ec014d9c889892d823cd2d45f7d171cac7c6dc68bb0df93f067df48127022ef',
        '290e66b3fa13387eca815f9ecc53c25d203b9683f1e82f7de125acae7503d94f'),
    'stm32f4xx_hal_cortex.c':         (14183, 14199,
        '63c63fcf80c51e8cd285f3169699cafce9c6297cb48ea7e325f0bebb81208e62',
        '4bf433be9847dfd94876982712b50aefeb2297339c88293ddcd7048a54e698f4'),
    'stm32f4xx_hal_dma.c':            (28157, 28155,
        '61623a1176614bfe7c7eb103ba937d255fbc8af67b19c8ed30b829923ec78c0a',
        'e0de47f2ed894dbe65c0ae9ba5ad49e8afc6904582133c59f89eb293ffe5fb68'),
    'stm32f4xx_hal_dma_ex.c':         (41149, 40935,
        'e7a22bc7cdf087b3c19999ed5e66b5a1d8b3fef511e2449d1e7a7fa0901ab30e',
        '550eb301d47a9184eeabd94f6760a0673e1e94830190882fd49334795f9f9a36'),
    'stm32f4xx_hal_exti.c':           (8635, 8642,
        '5b0001c42ef38077ac6b2622f84381ed8e468b036ffd6acca3a46ba686733ca4',
        '8d3ab5f2917de840e48b827ac8bc51505467d542be45fc2518ad92a177860aa8'),
    'stm32f4xx_hal_flash.c':          (13032, 13029,
        '834203f15d4f71545f2df4f1fab3d8a67496813059e391d7e0fd52d687bbecfe',
        '8aa70e0d2ab85916c011672ac5234c226058f2641fb977614d264f408d1b5cd7'),
    'stm32f4xx_hal_flash_ex.c':       (14752, 14690,
        '8054973a2f5d9f7b1512c19c289af92889010e3a7bd749e11adf79b544900297',
        '7737fdf8d60b06daa8d90c44c25b3e96b91616ea48f8b625b65d10a03710a67d'),
    'stm32f4xx_hal_gpio.c':           (10532, 10415,
        '51ef495d29862d6d2049bca0884643617387b67ef9dbd67594efb7eceffd75bb',
        '52bea9f4b4ea9195bfaf1e8f564962410bdd8af613c10adb12cb7482c0949811'),
    'stm32f4xx_hal_pwr.c':            (7337, 7302,
        '27513aee615239e7e78c2d6fe20cda9b268c3fabdfc061ea51535dbb449e2de0',
        '0a446b304073863f719cb2e16c9ed36201c1a634623939bf9353fc9b854af114'),
    'stm32f4xx_hal_pwr_ex.c':         (6847, 6776,
        'cf8c155ab064b518ddf2c61002345e902957a80e541bf8f7d6f1e33a36c89ca1',
        'd132aae9698bc31ad5ab36d7273b08c70eabc13b93959e7a70dfc6ab1f59a7be'),
    'stm32f4xx_hal_rcc.c':            (26206, 26073,
        '052d3a7e609b42c074484e4783c426efd79b6339ab304518feb0d55461853f18',
        '23a4daafc4b9df59784214ee24aa71918b19205d832cba8a2fc113b303df6a5e'),
    'stm32f4xx_hal_rcc_ex.c':         (12712, 12641,
        'ab7514dae50bb1be623c00c894f01bbae9fd66530b313f3366d3ac7b50375557',
        'b70905b197f5e088c1700d6f6f1a8fad288eb42c7b67c641c16fa80c15dab4b1'),
    'stm32f4xx_ll_utils.c':           (12521, 12451,
        '78842804bd27301d845af26286045fa691053178b08bd5ff07cee036e58b26f6',
        '33db8763c6ee9170d1ab62b80006a29c601767e14ba1ebab72a52ea4287275e3'),
}

# Per-unit line-change shape pins (see shape_of below).
SHAPE_PINS = {
    'stm32f4xx_hal.c': {
        'r9_lab': 5, 'r9_tail': 13,
    },
    'stm32f4xx_hal_cortex.c': {
        'r9_lab': 2, 'r9_tail': 2,
    },
    'stm32f4xx_hal_dma.c': {
        'r4_fold': 5, 'r4_br': 5,
    },
    'stm32f4xx_hal_dma_ex.c': {
        'r5_sw': 3, 'r5_del': 3, 'r8_ref': 29, 'r8_word': 7,
    },
    'stm32f4xx_hal_exti.c': {
        'r9_lab': 1, 'r9_tail': 1,
    },
    'stm32f4xx_hal_flash.c': {
        'r4_fold': 3, 'r4_br': 3, 'r9_lab': 1, 'r9_tail': 2,
    },
    'stm32f4xx_hal_flash_ex.c': {
        'r9_lab': 2, 'r9_tail': 6,
    },
    'stm32f4xx_hal_gpio.c': {
        'r1': 3, 'r2': 1, 'r3': 3,
    },
    'stm32f4xx_hal_pwr.c': {
        'r9_lab': 4, 'r9_tail': 7,
    },
    'stm32f4xx_hal_pwr_ex.c': {
        'r4_fold': 5, 'r4_br': 5, 'r9_lab': 2, 'r9_tail': 6,
    },
    'stm32f4xx_hal_rcc.c': {
        'r4_fold': 15, 'r4_br': 15, 'r6_mov': 1, 'r6_use': 2,
        'r8_ref': 7, 'r8_word': 2, 'r9_lab': 2, 'r9_tail': 2,
    },
    'stm32f4xx_hal_rcc_ex.c': {
        'r4_fold': 12, 'r4_br': 12,
    },
    'stm32f4xx_ll_utils.c': {
        'r9_lab': 1, 'r9_tail': 4,
    },
}
SHAPE_TOTAL = {
    'r1': 3, 'r2': 1, 'r3': 3, 'r4_fold': 40, 'r4_br': 40,
    'r5_sw': 3, 'r5_del': 3, 'r6_mov': 1, 'r6_use': 2,
    'r7_ref': 0, 'r7_word': 0, 'r8_ref': 36, 'r8_word': 9,
    'r9_lab': 20, 'r9_tail': 43,
}

# --- fixtures --------------------------------------------------------------

# R1/R2/R3 positive: HAL_GPIO_Init-shaped loop with static peripheral copies;
# R1 deletes one redundant stack reload, R2 narrows one ORR, R3 folds
# three OP+MOV temporary sites.
GPIO_POS_FIXTURE = r"""
#include "stm32f4xx_hal.h"
#define GPIO_NUMBER 16U
static GPIO_TypeDef g_gpio;
static SYSCFG_TypeDef g_syscfg;
static EXTI_TypeDef g_exti;
static RCC_TypeDef g_rcc;
#undef SYSCFG
#define SYSCFG (&g_syscfg)
#undef EXTI
#define EXTI (&g_exti)
#undef RCC
#define RCC (&g_rcc)
void HAL_GPIO_Init(GPIO_TypeDef *GPIOx, GPIO_InitTypeDef *GPIO_Init)
{
  uint32_t position;
  uint32_t ioposition = 0x00U;
  uint32_t iocurrent = 0x00U;
  uint32_t temp = 0x00U;
  for (position = 0U; position < GPIO_NUMBER; position++)
  {
    ioposition = 0x01U << position;
    iocurrent = (uint32_t)(GPIO_Init->Pin) & ioposition;
    if (iocurrent == ioposition)
    {
      if (((GPIO_Init->Mode & GPIO_MODE) == MODE_OUTPUT) ||
          (GPIO_Init->Mode & GPIO_MODE) == MODE_AF)
      {
        temp = GPIOx->OSPEEDR;
        temp &= ~(GPIO_OSPEEDER_OSPEEDR0 << (position * 2U));
        temp |= (GPIO_Init->Speed << (position * 2U));
        GPIOx->OSPEEDR = temp;
        temp = GPIOx->OTYPER;
        temp &= ~(GPIO_OTYPER_OT_0 << position);
        temp |= (((GPIO_Init->Mode & OUTPUT_TYPE) >> OUTPUT_TYPE_Pos) << position);
        GPIOx->OTYPER = temp;
       }
      if ((GPIO_Init->Mode & GPIO_MODE) != MODE_ANALOG)
      {
        temp = GPIOx->PUPDR;
        temp &= ~(GPIO_PUPDR_PUPDR0 << (position * 2U));
        temp |= ((GPIO_Init->Pull) << (position * 2U));
        GPIOx->PUPDR = temp;
      }
      if ((GPIO_Init->Mode & GPIO_MODE) == MODE_AF)
      {
        temp = GPIOx->AFR[position >> 3U];
        temp &= ~(0xFU << ((uint32_t)(position & 0x07U) * 4U));
        temp |= ((uint32_t)(GPIO_Init->Alternate) << (((uint32_t)position & 0x07U) * 4U));
        GPIOx->AFR[position >> 3U] = temp;
      }
      temp = GPIOx->MODER;
      temp &= ~(GPIO_MODER_MODER0 << (position * 2U));
      temp |= ((GPIO_Init->Mode & GPIO_MODE) << (position * 2U));
      GPIOx->MODER = temp;
      if ((GPIO_Init->Mode & EXTI_MODE) != 0x00U)
      {
        __HAL_RCC_SYSCFG_CLK_ENABLE();
        temp = SYSCFG->EXTICR[position >> 2U];
        temp &= ~(0x0FU << (4U * (position & 0x03U)));
        temp |= ((uint32_t)(GPIO_GET_INDEX(GPIOx)) << (4U * (position & 0x03U)));
        SYSCFG->EXTICR[position >> 2U] = temp;
        temp = EXTI->RTSR;
        temp &= ~((uint32_t)iocurrent);
        if ((GPIO_Init->Mode & TRIGGER_RISING) != 0x00U)
        {
          temp |= iocurrent;
        }
        EXTI->RTSR = temp;
        temp = EXTI->FTSR;
        temp &= ~((uint32_t)iocurrent);
        if ((GPIO_Init->Mode & TRIGGER_FALLING) != 0x00U)
        {
          temp |= iocurrent;
        }
        EXTI->FTSR = temp;
        temp = EXTI->EMR;
        temp &= ~((uint32_t)iocurrent);
        if ((GPIO_Init->Mode & EXTI_EVT) != 0x00U)
        {
          temp |= iocurrent;
        }
        EXTI->EMR = temp;
        temp = EXTI->IMR;
        temp &= ~((uint32_t)iocurrent);
        if ((GPIO_Init->Mode & EXTI_IT) != 0x00U)
        {
          temp |= iocurrent;
        }
        EXTI->IMR = temp;
      }
    }
  }
}
static GPIO_InitTypeDef g_cfg;
int main(void)
{
    g_cfg.Pin = 0x55u; g_cfg.Mode = GPIO_MODE_OUTPUT_PP | GPIO_MODE_IT_RISING;
    g_cfg.Pull = GPIO_PULLUP; g_cfg.Speed = GPIO_SPEED_FREQ_HIGH;
    g_cfg.Alternate = 5u;
    HAL_GPIO_Init(&g_gpio, &g_cfg);
    return (int)(g_gpio.MODER ^ g_gpio.PUPDR ^ g_exti.RTSR ^ g_exti.IMR ^ g_syscfg.EXTICR[0]);
}
"""

# R4 positive: a zero-argument call sits between the mask and the compare;
# the call-argument-aware liveness must still fold the bit test.
R4_POS_FIXTURE = r"""
volatile u32 ticks;
__attribute__((noinline)) u32 hal_get_tick(void)
{
    u32 i, s = 0u;
    for (i = 0u; i < 3u; i++) s += ticks + i;
    return s;
}
__attribute__((noinline)) u32 r4pos(volatile u32 *p, u32 start)
{
    while ((*p & 1u) != 0u) {
        if ((hal_get_tick() - start) > 5u) return 3u;
        ticks += 2u;
    }
    return 7u;
}
int main(void)
{
    u32 s;
    ticks = 0u;
    ga[0] = 0u;
    s = r4pos(&ga[0], 0u);
    ga[0] = 1u;
    ticks = 100u;
    s += r4pos(&ga[0], 0u);
    return (int)s;
}
"""

# R5 positive: a range guard followed by an address chain produces
# `Bcc Lx; B Ly; Lx:` and R5 inverts it into `B!cc Ly`.
R5_POS_FIXTURE = r"""
__attribute__((noinline)) u32 r5pos(u32 x)
{
    if (x > 0x40026458u) return 0x1000u;
    return (x == 0x40026010u) ? 8u :
           (x == 0x40026410u) ? 8u :
           (x == 0x40026070u) ? 8u :
           (x == 0x40026470u) ? 8u :
           (x == 0x40026028u) ? 0x80u :
           (x == 0x40026428u) ? 0x80u :
           (x == 0x40026088u) ? 0x80u :
           (x == 0x40026488u) ? 0x80u : 0x3Fu;
}
int main(void)
{
    u32 s = 0u;
    s += r5pos(0x40026010u) + r5pos(0x40026410u) + r5pos(0x40026070u);
    s += r5pos(0x40026028u) + r5pos(0x40026488u) + r5pos(0x1234u);
    return (int)s;
}
"""

# R6 positive: a five-level address chain yields `MOV d, src` with the
# destination live only in the following use region.
R6_POS_FIXTURE = r"""
__attribute__((noinline)) u32 r6pos(u32 x)
{
    return x == 0x40026010u ? 8u :
           x == 0x40026410u ? 8u :
           x == 0x40026028u ? 8u :
           x == 0x40026428u ? 8u :
           x == 0x40026040u ? 8u : 9u;
}
int main(void)
{
    u32 s;
    s = r6pos(0x40026010u) + r6pos(0x40026410u) + r6pos(0x40026028u);
    s += r6pos(0x40026428u) + r6pos(0x40026040u) + r6pos(0x12345678u);
    return (int)s;
}
"""

# R9 positive: two functions share the exact same return tail; R6 also fires
# on the two tails (MOV copies).
R9_POS_FIXTURE = r"""
__attribute__((noinline)) u32 f1(u32 a, u32 b)
{
    u32 r = a * 3u;
    if (a > b) r += ga[0];
    r = r * 5u + 11u;
    return r;
}
__attribute__((noinline)) u32 f2(u32 a, u32 b)
{
    u32 r = a * 7u;
    if (a < b) r -= ga[1];
    r = r * 5u + 11u;
    return r;
}
int main(void)
{
    ga[0] = 1u; ga[1] = 2u;
    return (int)(f1(4u, 5u) + f2(6u, 7u));
}
"""

# R1 negative: repeated `LDR rD, [sp, #8]` are separated by rD redefinitions
# and an indirect store through &v, so no redundant load survives.
R1_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r1neg(u32 k)
{
    u32 v = k + 3u;
    volatile u32 *q = &v;
    u32 s = v;
    *q = k + 5u;
    s += v;
    *q = k + 7u;
    s += v;
    *q = k + 9u;
    s += v;
    return s;
}
int main(void)
{
    return (int)r1neg(4u);
}
"""

# R2 negative: the OR result is consumed by CBZ in the already narrow
# two-operand text, so the four-byte three-operand site never appears and
# the text is byte-identical.
R2_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r2neg(u32 a, u32 b)
{
    return (a | b) ? 1u : 2u;
}
int main(void)
{
    return (int)(r2neg(1u, 2u) + r2neg(0u, 0u));
}
"""

# R3 negative: the temporary stays live into the later uses, so the
# OP+MOV pair cannot be folded; text is byte-identical.
R3_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r3neg(u32 a, u32 b)
{
    u32 t = a | b;
    u32 r = t + 1u;
    return r + t;
}
int main(void)
{
    return (int)r3neg(3u, 5u);
}
"""

# R4 negative: `AND + CBZ` appears, but rD (r0) is live after the branch
# (used by the final ADD), so the fold must not fire; text is identical.
R4_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 r4neg(volatile u32 *p)
{
    u32 t = p[0] & 4u;
    u32 s = 1u;
    if (t != 0u) s = 3u;
    return s + t;
}
int main(void)
{
    ga[0] = 4u;
    return (int)r4neg(ga);
}
"""

# R9 negative: the two functions share only the 2-byte `BX lr` suffix, whose
# size is not above the 2-byte merge floor, so nothing is merged.
R9_NEG_FIXTURE = r"""
__attribute__((noinline)) u32 d1(u32 x) { return (x * 3u) ^ 1u; }
__attribute__((noinline)) u32 d2(u32 x) { return (x * 7u) ^ 2u; }
int main(void)
{
    return (int)(d1(3u) + d2(4u));
}
"""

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

function_names = MF.function_names
labels_of = MF.labels_of

TAIL_LAB = re.compile(r'^\.Ltailfold_(\d+):$')
LOW = r'r(?:[0-9]|1[0-2])'
POOL = r'\.Llit_[A-Za-z0-9_]+'
RE_LDR_SP = re.compile(r'^LDR\s+(' + LOW + r'),\s*\[sp(?:,\s*#\d+)?\]$')
RE_AND = re.compile(r'^AND(S?)\s+(' + LOW + r'),\s*(' + LOW + r'),\s*#(\d+)$')
RE_LSLS = re.compile(r'^LSLS\s+(' + LOW + r'),\s*(' + LOW + r'),\s*#(\d+)$')
RE_OP = re.compile(r'^(ORR|AND|BIC|EOR)\s+(' + LOW + r'),\s*(' + LOW + r'),\s*(' + LOW + r')$')
RE_OP2 = re.compile(r'^(ORRS|ANDS|BICS|EORS)\s+(' + LOW + r'),\s*(' + LOW + r')$')
RE_MOV2 = re.compile(r'^MOV\s+(' + LOW + r'),\s*(' + LOW + r')$')
RE_LDRPOOL = re.compile(r'^LDR\s+(' + LOW + r'),\s*(' + POOL + r')$')
RE_MOV0 = re.compile(r'^MOV\s+(' + LOW + r'),\s*#0$')
RE_WORD = re.compile(r'^\.word\s+(0x[0-9a-fA-F]+)$')
RE_POOL_LAB = re.compile(r'^(' + POOL + r'):$')
RE_TAIL_LAB = re.compile(r'^\.Ltailfold_(\d+):$')
RE_BR = re.compile(r'^(BEQ|BNE|BPL|BMI)\s+(\.L[A-Za-z0-9_]+)$')
RE_CBZ = re.compile(r'^(CBZ|CBNZ)\s+r(?:[0-9]|1[0-2]),\s*(\.L[A-Za-z0-9_]+)$')
RE_B = re.compile(r'^B\s+(\.L[A-Za-z0-9_]+)$')
RE_CMP = re.compile(r'^CMP\s+(' + LOW + r'),\s*#(\d+)$')
RE_RET = re.compile(r'^(BX\s+lr|POP\s+\{[^}]*\bpc\b[^}]*\})$')

def raw_labels(text):
    """All label lines as a multiset (tailfold labels included)."""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and (not s.startswith('.') or s.startswith('.L')):
            out.append(s)
    return Counter(out)

def split_mn(s):
    s = s.strip()
    if not s or s.startswith('.') or s.startswith('@') or s.startswith(';'):
        return None, None
    p = s.split(None, 1)
    return p[0], (p[1] if len(p) > 1 else '')

def pool_map(lines):
    m = {}
    for i, ln in enumerate(lines):
        s = ln.strip()
        mm = RE_POOL_LAB.match(s)
        if mm and i + 1 < len(lines):
            w = RE_WORD.match(lines[i + 1].strip())
            if w:
                m[mm.group(1)] = int(w.group(1), 16)
    return m

def parse_fold_src(s):
    mm = RE_AND.match(s)
    if not mm:
        return None
    d, a, mask = mm.group(2), mm.group(3), int(mm.group(4))
    if mask <= 0 or (mask & (mask - 1)) != 0:
        return None
    return (d, a, mask.bit_length() - 1)

def parse_lsls(s):
    mm = RE_LSLS.match(s)
    if not mm:
        return None
    return (mm.group(1), mm.group(2), int(mm.group(3)))

def parse_br(s):
    mm = RE_BR.match(s)
    if mm:
        return (mm.group(1), mm.group(2))
    mm = RE_CBZ.match(s)
    if mm:
        return (mm.group(1), mm.group(2))
    return None

def shape_of(off_text, on_text):
    """Line-sequence classifier for the S200 ON/OFF diff.

    Returns (Counter, bad).  Allowed hunks are exactly R1-R9 as recorded in
    S200TAILFOLD.md section 1.2; anything else lands in `bad`.
    """
    C = Counter()
    bad = []
    a = off_text.splitlines()
    b = on_text.splitlines()
    pm = pool_map(a)
    mov_from = set(); redir_from = set(); redir_to = set()
    r5_sw_tgts = []; r5_del_tgts = []
    r8_word_labs = set(); r7_word_labs = set()
    tail_labs = set(); ins_labs = set()
    try:
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                None, a, b, autojunk=False).get_opcodes():
            if tag == 'equal':
                continue
            o = [x.strip() for x in a[i1:i2]]
            p = [x.strip() for x in b[j1:j2]]
            dl, dr = len(o), len(p)
            # R9 label insertion
            if tag == 'insert' and dl == 0 and dr == 1:
                mm = RE_TAIL_LAB.match(p[0])
                if mm:
                    C['r9_lab'] += 1
                    ins_labs.add(p[0][:-1])
                    continue
                raise AssertionError('unknown insert: %r -> %r' % (o, p))
            if dl == 1 and dr == 1:
                s0, s1 = o[0], p[0]
                # R1: dead stack load
                if s1 == '' and RE_LDR_SP.match(s0):
                    C['r1'] += 1
                    continue
                # R2: ORR self -> ORRS
                m0 = RE_OP.match(s0); m1 = RE_OP2.match(s1)
                if m0 and m1 and m1.group(1) == m0.group(1) + 'S' \
                        and m0.group(2) == m0.group(3) \
                        and m1.group(2) == m0.group(2) \
                        and m1.group(3) == m0.group(4):
                    C['r2'] += 1
                    continue
                # R4 single-line split: ANDS -> LSLS
                f0 = parse_fold_src(s0); l1 = parse_lsls(s1)
                if f0 and l1 and (l1[0], l1[1], 31 - l1[2]) == f0 \
                        and s0.split()[0] == 'ANDS':
                    C['r4_fold'] += 1
                    continue
                # R4 single-line split: BEQ/BNE -> BPL/BMI same target
                b0 = parse_br(s0); b1 = parse_br(s1)
                if b0 and b1 and b0[0] in ('BEQ', 'BNE') \
                        and b1[0] in ('BPL', 'BMI') \
                        and b0[1] == b1[1] \
                        and {'BEQ': 'BPL', 'BNE': 'BMI'}[b0[0]] == b1[0]:
                    C['r4_br'] += 1
                    continue
                # R5: conditional branch inverted, target changed
                if b0 and b1 and b0[0] in ('BEQ', 'BNE') \
                        and b1[0] in ('BEQ', 'BNE') \
                        and b0[0] != b1[0] and b0[1] != b1[1]:
                    C['r5_sw'] += 1
                    r5_sw_tgts.append(b1[1])
                    continue
                # R5: B removed
                if s1 == '' and RE_B.match(s0):
                    C['r5_del'] += 1
                    r5_del_tgts.append(RE_B.match(s0).group(1))
                    continue
                # R6: MOV d, src removed
                if s1 == '' and RE_MOV2.match(s0):
                    C['r6_mov'] += 1
                    continue
                # R6: operand use rewritten d -> src
                m0m, rest0 = split_mn(s0)
                m1m, rest1 = split_mn(s1)
                if m0m and m0m == m1m and rest0 != rest1 \
                        and m0m != 'MOV' and rest0.isascii() \
                        and rest1.isascii():
                    hit = None
                    toks0 = sorted(set(re.findall(
                        r'\b(r(?:[0-9]|1[0-2]))\b', rest0)))
                    toks1 = set(re.findall(
                        r'\b(r(?:[0-9]|1[0-2]))\b', rest1))
                    diff_new = toks1 - set(toks0)
                    if len(diff_new) == 1:
                        src = list(diff_new)[0]
                        for tok in toks0:
                            if tok != src and \
                                    re.sub(r'\b' + src + r'\b', tok,
                                           rest1) == rest0:
                                hit = (tok, src)
                                break
                    if hit:
                        C['r6_use'] += 1
                        continue
                # R7: LDR rD, .Llit -> MOV rD, #0
                lp0 = RE_LDRPOOL.match(s0); mv1 = RE_MOV0.match(s1)
                if lp0 and mv1 and lp0.group(1) == mv1.group(1) \
                        and pm.get(lp0.group(2)) == 0:
                    C['r7_ref'] += 1
                    mov_from.add(lp0.group(2))
                    continue
                # R8: LDR rD, old -> LDR rD, new
                if lp0:
                    lp1 = RE_LDRPOOL.match(s1)
                    if lp1 and lp1.group(1) == lp0.group(1) \
                            and lp1.group(2) != lp0.group(2) \
                            and lp0.group(2) in pm and lp1.group(2) in pm \
                            and pm[lp0.group(2)] == pm[lp1.group(2)]:
                        C['r8_ref'] += 1
                        redir_from.add(lp0.group(2))
                        redir_to.add(lp1.group(2))
                        continue
                # word deletions
                w0 = RE_WORD.match(s0)
                if w0 and s1 == '':
                    lab = a[i1 - 1].strip() if i1 > 0 else ''
                    if RE_POOL_LAB.match(lab):
                        lab = lab[:-1]
                        val = int(w0.group(1), 16)
                        if val == 0 and lab in mov_from:
                            C['r7_word'] += 1
                            r7_word_labs.add(lab)
                            continue
                        if lab in redir_from:
                            C['r8_word'] += 1
                            r8_word_labs.add(lab)
                            continue
                    raise AssertionError(
                        'word deletion not classified: %r ctx=%r' %
                        (s0, a[max(0, i1 - 2):i2]))
                raise AssertionError('unknown 1->1: %r -> %r (line %d)' %
                                     (s0, s1, i1))
            if dl == 2 and dr == 2:
                # R3: OP + MOV -> OPS + ''
                m0 = RE_OP.match(o[0]); m1 = RE_MOV2.match(o[1])
                n0 = RE_OP2.match(p[0])
                if m0 and m1 and n0 and n0.group(1) == m0.group(1) + 'S' \
                        and p[1] == '':
                    d, a_, b_ = m0.group(2), m0.group(3), m0.group(4)
                    md, ms = m1.group(1), m1.group(2)
                    if ms == d and md in (a_, b_):
                        other = b_ if md == a_ else a_
                        if n0.group(2) == md and n0.group(3) == other:
                            C['r3'] += 1
                            continue
                # R4 2->2: AND(S) + CBZ/CBNZ/BEQ/BNE -> LSLS + BPL/BMI
                f0 = parse_fold_src(o[0]); l1 = parse_lsls(p[0])
                br0 = parse_br(o[1]); br1 = parse_br(p[1])
                if f0 and l1 and br0 and br1 and l1[0] == f0[0] \
                        and l1[1] == f0[1] and l1[2] == 31 - f0[2]:
                    ok = False
                    if o[0].startswith('ANDS ') and br0[0] in ('BEQ', 'BNE'):
                        ok = br1[0] == {'BEQ': 'BPL', 'BNE': 'BMI'}[br0[0]]
                    elif o[0].startswith('AND ') and br0[0] in ('CBZ', 'CBNZ'):
                        ok = br1[0] == {'CBZ': 'BPL', 'CBNZ': 'BMI'}[br0[0]]
                    if ok and br1[1] == br0[1]:
                        C['r4_fold'] += 1
                        C['r4_br'] += 1
                        continue
                # R9 tail merge
                if p[0].startswith('B .Ltailfold_') and p[1] == '' \
                        and RE_RET.match(o[1]):
                    C['r9_tail'] += 1
                    tail_labs.add(p[0].split()[1])
                    continue
                raise AssertionError('unknown 2->2: %r -> %r' % (o, p))
            if dl == 3 and dr == 3:
                # R4: AND(S) + CMP #0/#mask + BEQ/BNE -> LSLS + '' + BMI/BPL
                f0 = parse_fold_src(o[0]); cm = RE_CMP.match(o[1])
                br0 = parse_br(o[2])
                l1 = parse_lsls(p[0]); br1 = parse_br(p[2])
                if f0 and cm and br0 and l1 and br1 and p[1] == '' \
                        and l1[0] == f0[0] and l1[1] == f0[1] \
                        and l1[2] == 31 - f0[2] \
                        and br0[0] in ('BEQ', 'BNE') \
                        and cm.group(1) == f0[0] and br1[1] == br0[1]:
                    cval = int(cm.group(2)); mask = 1 << f0[2]
                    if cval == 0:
                        exp = {'BEQ': 'BPL', 'BNE': 'BMI'}[br0[0]]
                    elif cval == mask:
                        exp = {'BEQ': 'BMI', 'BNE': 'BPL'}[br0[0]]
                    else:
                        exp = None
                    if br1[0] == exp:
                        C['r4_fold'] += 1
                        C['r4_br'] += 1
                        continue
                # R9
                if p[0].startswith('B .Ltailfold_') and p[1] == '' \
                        and p[2] == '' and RE_RET.match(o[2]):
                    C['r9_tail'] += 1
                    tail_labs.add(p[0].split()[1])
                    continue
                raise AssertionError('unknown 3->3: %r -> %r' % (o, p))
            if dl == 4 and dr == 4:
                # R4 double: ANDS+BNE+ANDS+BEQ -> LSLS+BMI+LSLS+BPL
                good = True
                for q in (0, 2):
                    f0 = parse_fold_src(o[q]); l1 = parse_lsls(p[q])
                    br0 = parse_br(o[q + 1]); br1 = parse_br(p[q + 1])
                    if not (f0 and l1 and br0 and br1 and l1[0] == f0[0]
                            and l1[1] == f0[1] and l1[2] == 31 - f0[2]
                            and br0[0] in ('BEQ', 'BNE')
                            and o[q].startswith('ANDS ')
                            and br1[0] == {'BEQ': 'BPL',
                                           'BNE': 'BMI'}[br0[0]]
                            and br1[1] == br0[1]):
                        good = False
                if good:
                    C['r4_fold'] += 2
                    C['r4_br'] += 2
                    continue
                # R9 k=4
                if p[0].startswith('B .Ltailfold_') and p[1:] == ['', '', ''] \
                        and RE_RET.match(o[3]):
                    C['r9_tail'] += 1
                    tail_labs.add(p[0].split()[1])
                    continue
                raise AssertionError('unknown 4->4: %r -> %r' % (o, p))
            raise AssertionError('unknown hunk %s %d->%d: %r -> %r' %
                                 (tag, dl, dr, o[:6], p[:6]))
    except AssertionError as exc:
        bad.append(str(exc))
        return C, bad
    if C['r4_fold'] != C['r4_br']:
        bad.append('r4_fold %d != r4_br %d' % (C['r4_fold'], C['r4_br']))
    if C['r5_sw'] != C['r5_del']:
        bad.append('r5_sw %d != r5_del %d' % (C['r5_sw'], C['r5_del']))
    if sorted(r5_sw_tgts) != sorted(r5_del_tgts):
        bad.append('r5 targets differ: %r vs %r' %
                   (r5_sw_tgts, r5_del_tgts))
    if mov_from != r7_word_labs:
        bad.append('r7 refs %r != deleted words %r' %
                   (mov_from, r7_word_labs))
    if redir_from != r8_word_labs:
        bad.append('r8 refs %r != deleted words %r' %
                   (redir_from, r8_word_labs))
    for ol in redir_from:
        if not any(pm.get(ol) == pm.get(to) for to in redir_to):
            bad.append('r8 value mismatch for %s' % ol)
    if ins_labs != tail_labs:
        bad.append('r9 labels %r != targets %r' % (ins_labs, tail_labs))
    if len(ins_labs) != C['r9_lab'] or C['r9_tail'] < C['r9_lab']:
        bad.append('r9 tally mismatch: %d labels, %d tails' %
                   (C['r9_lab'], C['r9_tail']))
    nums = sorted(int(x.rsplit('_', 1)[1]) for x in ins_labs)
    if nums != list(range(len(nums))):
        bad.append('r9 labels not 0..N-1: %r' % nums)
    return C, bad

def build_code_bytes(arkcc, work, flags, tag, units):
    return MF.build_code_bytes(arkcc, work, flags, tag, units)

def build_one_full(arkcc, work, tag, idx, src, flags):
    return MF.build_one_full(arkcc, work, tag, idx, src, flags)

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(BASE_ARGS) + extra
        txt, err = H.build_asm(arkcc, work, src, fl, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        obj = os.path.join(work, name + '_' + tag + '.o')
        cmd = [arkcc] + list(H.ASM_ARM) + list(H.COMMON) + \
            ['-c', '-o', obj, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + list(fl)
        rc, log = run(cmd, work)
        if rc != 0:
            return 'fixture %s obj: %s' % (
                tag, (log.strip().splitlines() or ['failed'])[0])
        with open(obj, 'rb') as fh:
            code = L.code_of(fh.read())
        if code is None:
            return 'fixture %s bad object header' % tag
        res[tag] = {'text': txt, 'code': code}
        if H.HAVE_UNICORN:
            img, err = H.build_image(arkcc, work, src, fl, name + '_' + tag)
            if err:
                return 'fixture %s image: %s' % (tag, err)
            st, val, sp, snap, det = L.run_image_sp(img, snap_len=0x200)
            if st != 'returned':
                return 'fixture %s did not return (%s %s)' % (tag, st, det)
            res[tag].update({'val': val, 'sp': sp, 'snap': snap})
    if len(res['on']['code']) > len(res['off']['code']):
        return 'fixture code grew %d -> %d' % (len(res['off']['code']),
                                               len(res['on']['code']))
    return res

same_run = SF.same_run

def shape_of_dict(off_text, on_text):
    cnt, bad = shape_of(off_text, on_text)
    return dict((k, cnt[k]) for k in cnt if cnt[k]), bad

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_tailfold_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off ------------------------------------------------
        off, e1 = H.corpus_build(arkcc, work, BASE_ARGS, 'off', units)
        nf, e2 = H.corpus_build(arkcc, work, BASE_ARGS + [NOFLAG], 'nf',
                                units)
        on, e3 = H.corpus_build(arkcc, work, BASE_ARGS + [FLAG], 'on',
                                units)
        if e1 or e2 or e3:
            check(False, 'all corpus arms compile', (e1 + e2 + e3)[0][:140])
            return 1
        offb, eb = build_code_bytes(arkcc, work, BASE_ARGS, 'offc', units)
        nfb, eb2 = build_code_bytes(arkcc, work, BASE_ARGS + [NOFLAG],
                                    'nfc', units)
        onb, eb3 = build_code_bytes(arkcc, work, BASE_ARGS + [FLAG], 'onc',
                                    units)
        if eb or eb2 or eb3:
            check(False, 'the -c arms build', (eb + eb2 + eb3)[0][:140])
            return 1
        diff = [k for k in offb if offb[k] != nfb[k]]
        check(not diff, 'off is off: -fno-opt-tailfold is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-tailfold text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned S199 ON total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth ----------------------------------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = OFF_PIN[1] - on_tot[1]
        check(saved == SAVED_PIN,
              'the switch saves the pinned 216 bytes',
              '-%d bytes (%.4f%%)' % (saved, 100.0 * saved / OFF_PIN[1]))
        check(saved >= BAR,
              'the switch meets the frozen 200 B admission bar',
              '-%d B >= %d B (%d B to spare)' % (saved, BAR, saved - BAR))
        check(round(on_tot[1] * 10000.0 / 13920) == RATIO_PIN,
              'the on arm is 0.9124x armcc 13,920 B (1,220 B below)',
              '%d / 13920 = %.5fx, %d B below armcc' %
              (on_tot[1], on_tot[1] / 13920.0, 13920 - on_tot[1]))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 12 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed units move by their pinned amounts',
              ', '.join(bad[:3]) if bad else '12 units, total -216 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 13 units change text',
              '%d unit(s): %s' % (len(tch), ', '.join(tch)))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1),
                   hashlib.sha256(t0.encode('utf-8')).hexdigest(),
                   hashlib.sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'the changed unit texts match their pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '13 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 82 units are byte-identical in text and code',
              '%d units' % len(other))
        check(offb.get('stm32f4xx_hal_exti.c') ==
              onb.get('stm32f4xx_hal_exti.c') and
              off.get('stm32f4xx_hal_exti.c') !=
              on.get('stm32f4xx_hal_exti.c'),
              'stm32f4xx_hal_exti.c changes text but not code bytes',
              '%s -> %s B' % (offb.get('stm32f4xx_hal_exti.c'),
                              onb.get('stm32f4xx_hal_exti.c')))
        lost = [k for k in off
                if function_names(off[k]) != function_names(on[k])]
        check(not lost, 'every unit keeps its function set',
              ', '.join(lost) if lost else '95 units')
        labdiff = []
        for k in off:
            l0, l1 = labels_of(off[k]), labels_of(on[k])
            extra = l1 - l0
            if not (l0 <= l1) or any(not TAIL_LAB.match(x + ':')
                                     for x in extra):
                labdiff.append(k)
        check(not labdiff, 'every unit keeps its existing label set',
              ', '.join(labdiff) if labdiff else
              '95 units, additions limited to .Ltailfold_*')
        rawbad = []
        for k in off:
            r0, r1 = raw_labels(off[k]), raw_labels(on[k])
            removed = r0 - r1
            added = [x for x in (r1 - r0).elements()
                     if not TAIL_LAB.match(x)]
            if removed or added:
                rawbad.append('%s removed=%r added=%r' %
                              (k, list(removed)[:2], added[:2]))
        check(not rawbad,
              'the only new labels are .Ltailfold_* tail labels',
              '; '.join(rawbad[:3]) if rawbad else
              '9 units add tail labels, none removed')
        insn_grew = sorted(k for k in off
                           if H.insn_count(on[k]) > H.insn_count(off[k]))
        check(not insn_grew,
              'no unit grows its instruction count',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 3. text shape ------------------------------------------------
        pairs = {}
        build_bad = []
        for idx, src in enumerate(units):
            base = os.path.basename(src)
            if base not in TEXT_CHANGED:
                continue
            t0, o0, e0 = build_one_full(arkcc, work, 'shape_off', idx, src,
                                        BASE_ARGS)
            if e0:
                build_bad.append('%s off: %s' % (base, e0))
                continue
            t1, o1, e1 = build_one_full(arkcc, work, 'shape_on', idx, src,
                                        BASE_ARGS + [FLAG])
            if e1:
                build_bad.append('%s on: %s' % (base, e1))
                continue
            c0, c1 = L.code_of(o0), L.code_of(o1)
            if c0 is None or c1 is None:
                build_bad.append('%s: bad object header' % base)
                continue
            if len(c0) != offb.get(base) or len(c1) != onb.get(base):
                build_bad.append('%s: -c code size mismatch (%d/%d vs %s/%s)'
                                 % (base, len(c0), len(c1),
                                    offb.get(base), onb.get(base)))
                continue
            pairs[base] = (t0, t1)
        check(len(pairs) == len(TEXT_CHANGED) and not build_bad,
              'the changed units build in both arms with matching -c bytes',
              '; '.join(build_bad[:3]) if build_bad else '13 units')
        shape_bad = []
        tot = Counter()
        for base in sorted(pairs):
            t0, t1 = pairs[base]
            cnt, bad = shape_of(t0, t1)
            if bad:
                shape_bad.append('%s: %s' % (base, bad[0]))
                continue
            got = dict((k, cnt[k]) for k in cnt if cnt[k])
            if got != SHAPE_PINS[base]:
                shape_bad.append('%s: shape %r != pinned %r' %
                                 (base, got, SHAPE_PINS[base]))
            for k in SHAPE_TOTAL:
                tot[k] += cnt.get(k, 0)
        check(not shape_bad,
              'the changed units match the recorded S200 text shape',
              '; '.join(shape_bad[:3]) if shape_bad else
              'R1-R9 rewrites, deletes and tail labels only')
        check(all(tot[k] == SHAPE_TOTAL[k] for k in SHAPE_TOTAL),
              'the recorded line-change tallies fire (R7 stays 0)',
              ' '.join('%s=%d' % (k, tot[k]) for k in sorted(SHAPE_TOTAL)))

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            def pos_fixture(name, label, body, want, cbytes=None):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    check(False, 'the %s positive fixture builds' % label, got)
                    return
                shape, bad = shape_of_dict(got['off']['text'],
                                           got['on']['text'])
                okc = True
                if cbytes is not None:
                    okc = (len(got['off']['code']), len(got['on']['code'])) \
                        == cbytes
                check(not bad and shape == want and okc,
                      'the %s positive fixture fires the recorded rules' %
                      label,
                      'shape %r, code %d -> %d bytes' %
                      (shape, len(got['off']['code']),
                       len(got['on']['code'])))
                check(same_run(got),
                      'the %s positive fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            def neg_fixture(name, label, body, why):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    check(False, 'the %s negative fixture builds' % label, got)
                    return
                check(got['off']['text'] == got['on']['text'],
                      'the %s negative fixture is byte-identical in text' %
                      label, '%s (text %d chars unchanged)' %
                      (why, len(got['on']['text'])))
                check(same_run(got),
                      'the %s negative fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            pos_fixture('gpio_pos', 'R1+R2+R3', GPIO_POS_FIXTURE,
                        {'r1': 1, 'r2': 1, 'r3': 3}, (604, 588))
            pos_fixture('r4_pos', 'R4', R4_POS_FIXTURE,
                        {'r4_fold': 1, 'r4_br': 1})
            pos_fixture('r5_pos', 'R5', R5_POS_FIXTURE,
                        {'r5_sw': 1, 'r5_del': 1})
            pos_fixture('r6_pos', 'R6', R6_POS_FIXTURE,
                        {'r6_mov': 1, 'r6_use': 5})
            pos_fixture('r9_pos', 'R9', R9_POS_FIXTURE,
                        {'r6_mov': 2, 'r6_use': 2,
                         'r9_lab': 1, 'r9_tail': 1})

            neg_fixture('r1_neg', 'R1', R1_NEG_FIXTURE,
                        'rD redefined and an indirect store between loads')
            neg_fixture('r2_neg', 'R2', R2_NEG_FIXTURE,
                        'OR result consumed by CBZ, no 4-byte site')
            neg_fixture('r3_neg', 'R3', R3_NEG_FIXTURE,
                        'temporary stays live into later uses')
            neg_fixture('r4_neg', 'R4', R4_NEG_FIXTURE,
                        'rD (r0) live after the branch')
            neg_fixture('r9_neg', 'R9', R9_NEG_FIXTURE,
                        'shared suffix is only 2-byte BX lr')

            # Fixture gaps, recorded rather than faked.
            for rname, why in (
                ('R2 flags-live negative',
                 'natural C lowers `(a | b) != 0` to ORRS or a two-'
                 'operand ORR; a 4-byte `ORR rD, rD, rS` with flags live '
                 'after it is not reachable from C in this pipeline; the '
                 'implementation keeps the flo guard and R2 pins 1 site'),
                ('R3 t-live / flags-live negative',
                 'C has no way to force the `OP t, a, b; MOV d, t` pair '
                 'while keeping t or the flags live afterwards; the '
                 'implementation keeps both guards and R3 pins 3 sites'),
                ('R5 non-adjacent-Lx negative',
                 '`Bcc Lx; B Ly; Lx:` with Lx not pointing at the '
                 'instruction right after B is a register-allocator '
                 'artifact; natural C did not produce it (r5pos fired)'),
                ('R6 region-writes-src negative',
                 'keeping `MOV d, src` with d live across a region that '
                 'writes src or passes src as a call argument is not '
                 'reachable from plain C; the implementation keeps those '
                 'guards and R6 pins 3 sites'),
                ('R7 zero-value pool word positive and flags-live negative',
                 'after the relocation fix every zero-valued pool word in '
                 'the 95 TU corpus is a `.arkdata`-marked relocation entry '
                 'and stays a .word; R7 hits 0 in the corpus (pinned) and '
                 'natural C does not emit a non-relocation zero pool word'),
                ('R8 duplicate pool word positive',
                 'duplicate pool words arise only in HAL-scale functions '
                 'where dupfold and poolshare both emit entries for the '
                 'same address (dma_ex: 7 words, rcc: 2 words); a minimal '
                 'C fixture did not reproduce two equal entries, so R8 is '
                 'pinned through the corpus shapes instead'),
            ):
                skip('the %s' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_TAILFOLD=0'], 'arkcc_notailfold')
        for key, val in old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-tailfold by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-tailfold')
            here = os.path.join(work, 'c1.s')
            there = os.path.join(work, 'c2.s')
            run([cropped, '-target', 'arm', '-S', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-S', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same text when off')
            here = os.path.join(work, 'c1.o')
            there = os.path.join(work, 'c2.o')
            run([cropped, '-target', 'arm', '-c', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-c', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same object when off')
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
