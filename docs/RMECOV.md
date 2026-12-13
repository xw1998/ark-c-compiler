# S155：rme 覆盖率——还留在栈机上的 8 个函数、5 类拒收原因、IRQ 放行实测 −78（低于 200 门槛，不实现）

**结论**：把「怎么把最后几个函数迁到值形态」当成下一条收益线去量，量完的结果是
**这条线的余量只有 78 条，而且最大的那头（`HAL_DMA_IRQHandler`，333 条）今天根本量不出来**：

- 95 TU、212 个函数里，**真正的栈机函数只有 8 个、合计 620 条**（8.9%）。S155 之前
  认为的「10 个还在 `r6/r7` 帧上的函数」是**统计口径错了**：`[r6]`/`[r7]` 命中里有 5 个是
  值形态/值驻留发射器把 r6/r7 当**值寄存器**用（`[r6]` 是经指针访存），不是帧指针
  （§1）。
- 8 个函数的去向分三类（§2、§3）：
  - **5 个是中断处理函数**（`is_irq` 被 `rme_eligible` 一刀拒收）。把这一条放行后实测
    **−78 条**（6,937 → 6,859），发射出的文本与栈机同款收尾（`POP {…, pc}` / `BX lr`），
    **语义正确**，但 78 < 200，按既定规则**不进管线**（§4）；
  - **2 个有明确的外部账**：`FLASH_Program_DoubleWord` 是 64 位（S152 已量 −35）、
    `MX_GPIO_Init` 是值形态**反而多 2 条**（bot2 正确保留栈机文本），都没有新增收益；
  - **1 个（`HAL_DMA_IRQHandler`，333 条）按既有定论保持拒绝**：它的 IR 在分支汇合处
    **机器栈深度不一致**（一条路径上的中间值只在那条路径上 PUSH），min-depth 计划在
    另一条路径的 `POP` 上就空了（`RM_R_STACK`）。`docs/EXPR_MODEL.md` §57.5 已经判定
    「抬成 max 就是错答案」，并把这个函数**按名字钉在门禁里**；而且它还有 8 处
    `BLX ip` 回调（第二道门 `call_indirect`）。S155 不改这条定论（§5）。
- 所以：**不实现、不改 `src/backend/arm/backend_arm.c`**，只留本文与
  `docs/DEBT.md` 的读数，并在 `docs/PHICOAL.md` 候选表补一行收口。

## 1. 口径纠正：`[r6]/[r7]` 不等于栈机帧

S154 的账本里有一个容易被误读的计数：`[r6/r7]` 访存（最好一臂 56 条）。它被当成
「栈机帧访问数」，进而在 S155 被展开成「10 个函数还在 `r6/r7` 帧上」。实际上本仓库
有**三种**最终文本形态，后两种都把 r6/r7 当普通值寄存器：

| 形态 | 序言特征 | 帧基址 | r6/r7 的角色 |
| --- | --- | --- | --- |
| 栈机 | `PUSH {r5, r6, r7[, …], lr}` + `SUB sp` + **`MOV r6, sp`** | `r6` | 帧指针 |
| rmemit 值形态 | `PUSH {r4[, …], lr}` + `SUB sp`，**无 `MOV r6, sp`** | `sp` | 值寄存器 |
| 值驻留发射器（V-6） | `PUSH {r4[, …], lr}` + `SUB sp` + `MOV r8, r0`，**无 `MOV r6, sp`** | `sp` | 值寄存器 |

**判定栈机的唯一可靠依据是 `MOV r6, sp`**，不是 `[r6]` 出现与否。用这条口径重数，
`[r6]/[r7]` 命中的 10 个函数里只有 5 个是栈机帧（`HAL_DMA_IRQHandler`、
`HAL_FLASH_IRQHandler`、`MX_GPIO_Init`、`FLASH_Program_DoubleWord`、
`HAL_GPIO_EXTI_IRQHandler`），另外 5 个（`HAL_DMAEx_MultiBufferStart_IT`、
`HAL_GPIO_Init`、`HAL_GPIO_DeInit`、`LL_PLL_ConfigSystemClock_HSE`、以及
`HAL_GPIO_LockPin` 一族）早就在值形态/值驻留文本上，`[r6]` 只是 `LDR r0, [r6]`
这种**经值寄存器的指针访问**。

## 2. 8 个栈机函数账本（95 TU，最好一臂）

最好一臂 = BEST 12 + `-fopt-split -fopt-arghint -fopt-widepool`，官方口径 **6,937 条**、
212 个函数。按 `MOV r6, sp` 判定，栈机函数 **8 个、620 条**：

| 函数 | 条数 | `[r6/r7]` | 拒收原因（`why=`） | 迁移后实测 |
| --- | ---: | ---: | --- | ---: |
| `HAL_DMA_IRQHandler` | 333 | 12 | `plan`（汇合处栈深不一致，见 §5） | 量不出 |
| `HAL_FLASH_IRQHandler` | 140 | 10 | `variadic/naked/irq/asm`（`is_irq`） | **98（−42）** |
| `MX_GPIO_Init` | 46 | 11 | 值形态 47 > 栈机 45，bot2 保留栈机 | 47（更差） |
| `FLASH_Program_DoubleWord` | 45 | 6 | `plan`（`64BINARY`，64 位） | S152：−35 |
| `HAL_GPIO_EXTI_IRQHandler` | 21 | 6 | `variadic/naked/irq/asm`（`is_irq`） | **8（−13）** |
| `HAL_PWR_PVD_IRQHandler` | 14 | 0 | 同上（`is_irq`） | **9（−5）** |
| `HAL_RCC_NMI_IRQHandler` | 14 | 0 | 同上（`is_irq`） | **9（−5）** |
| `HAL_SYSTICK_IRQHandler` | 7 | 0 | 同上（`is_irq`） | **2（−5）** |
| **合计** | **620** | | | |

统计来源：`ARKCC_RMEMIT_STATS=1` 的 `rmemit taken|left … why=` 行。**只有 `left` 行的
`why=` 可信**——`s_rme_why` 是静态变量、跨调用不重置，`taken` 行带的是上一次调用的残留串。

## 3. 五类拒收原因，逐类定性

1. **`is_irq`（5 个函数，196 条）**：`rme_eligible()` 把 `f->is_irq` 与
   variadic / naked / `__asm` 并列一刀拒收。这条规则是**保守**而非**必要**：栈机的 IRQ
   序言/尾声本来就和普通函数**逐字相同**（`PUSH {r5, r6, r7, lr}` / `POP {…, pc}`，
   见 `emit_prologue` 21939 行、`emit_epilogue_return` 21979 行两处 `is_irq` 分支两侧
   同一份文本），值形态也不碰 `lr` 以外的特殊寄存器。§4 的实测证实了这一点。
2. **汇合处栈深不一致（`HAL_DMA_IRQHandler`，333 条）**：见 §5。
3. **64 位（`FLASH_Program_DoubleWord`，45 条）**：`rm_plan_step` 在 `64BINARY` /
   `CDECL64` 上直接不认。S152 用 lo/hi 字对等价量过这条线（−79，其中本函数 −35），
   已记账，**这里不重复计**。
4. **值形态就是更差（`MX_GPIO_Init`，46 条）**：值形态 47 条 > 栈机 45 条，bot2 的比较
   正确保留栈机文本。这类函数**没有可挖收益**，不是「覆盖不到」。
5. **其它发射器已经接管**：`HAL_FLASH_Program` / `_IT`、`HAL_GPIO_LockPin`、
   `HAL_FLASHEx_Erase` 在 rmemit 里是 `left`（`plan` / `idx_srcneg` / `call_argneg`），
   但最终文本是**值驻留发射器**的（`PUSH {r5, r6, r7, r8, lr}` + `MOV r8, r0`，无帧指针），
   本来就不在栈机上——它们在 S155 里是**已覆盖**，不是欠账。

## 4. IRQ 放行的实测：−78 条，语义正确，但低于门槛

做法（临时插桩，已还原）：`rme_eligible()` 的 `is_irq` 判断挂上 `ARKCC_S155I` 环境开关，
其余不动。同一套最好一臂开关跑 95 TU：

| | 6,937 → | 差值 |
| --- | ---: | ---: |
| 全语料 | **6,859** | **−78** |

逐函数（`tests/run_chainfold_tests.py` 的 `insn_count` 口径，bot2 比较后、deadblk 之前的
条数与最终文本一致）：

| 函数 | 栈机 | 值形态 | 差 |
| --- | ---: | ---: | ---: |
| `HAL_FLASH_IRQHandler` | 140 | 98 | −42 |
| `HAL_GPIO_EXTI_IRQHandler` | 21 | 8 | −13 |
| `HAL_PWR_PVD_IRQHandler` | 14 | 9 | −5 |
| `HAL_RCC_NMI_IRQHandler` | 14 | 9 | −5 |
| `HAL_SYSTICK_IRQHandler` | 7 | 2 | −5 |
| `stm32f4xx_it.c` 里 8 个弱处理函数 | 3 | 2 | −1 ×8 |
| **合计** | | | **−78** |

**语义核对**（这是放行前必须过的一关，不是「条数少了就算赢」）：

- `HAL_GPIO_EXTI_IRQHandler` 值形态只用 r1/r2（硬件入栈已保存 r0–r3/r12/lr），结尾
  `BX lr`——`lr` 里是 `EXC_RETURN`，M-profile 上 `BX lr` 就是异常返回，**没有 PUSH**，
  比栈机的 `PUSH {r5,r6,r7,lr}` + 帧 + `POP {r5,r6,r7,pc}` 少 13 条；
- `HAL_FLASH_IRQHandler` 值形态用 r0–r3/r4–r8/r12，序言是 `PUSH {r4, r5, r6, r7, r8, lr}`、
  尾声 `POP {r4, r5, r6, r7, r8, pc}`——**用到的每个 callee-saved 寄存器都保存了**，
  r0–r3/r12 由硬件入栈覆盖，收尾同样走 `pc ← EXC_RETURN`；
- 没有函数因为这次放行变长（全语料逐函数 diff，变长的 0 个）。

结论：**这是一条真实、正确、可以一行落地的 −78**，但它小于 200 条门槛，按既定规则
（低于门槛不进管线推荐、如实记录并撤回代码）**不实现**；本文把它作为「已知的、
已核过语义的选项」留档，门槛若调整可直接复活。

## 5. `HAL_DMA_IRQHandler`（333 条）：为什么今天迁不动

`ARKCC_RMIR_JOINDBG=1` 给出的失败点是 `blk=64 op=POP`；把 `IR_POP` 在 `d < 1` 时放行
后，`ark_rmir_build` 自己报 `RM_R_STACK`（`backend_arm.c` 4943 行的同一处深度检查）。
按 `rm_plan_step` 的规则对 IR 做符号模拟，下溢发生在 `HAL_DMA_IRQHandler` 的第 100 条：

```
  47 JMP   -> L5                   ; 一条路径：条件 ? A : B 的 A 臂
  48 LABEL L4                      ; 另一条路径：B 臂
  49..59  ……（比 A 臂多留一个值在机器栈上）
  60 LABEL L5                      ; 汇合
  63 JZ    -> L2                   ; 消费条件
  71 DUP / 77 STORE_IDX / 78 POP    ; `x = (x & ~m) | …` 形状的一条
 100 POP                           ; 抽象栈已空 —— RM_R_STACK
```

原因是**汇合点两条路径的机器栈深度不同**：一条臂把中间值留在栈上（栈机用物理 `PUSH`
完全合法），`ark_rmir_plan` 在汇合处取 `min(depth)`，于是留下那份值的那条路径在
`JZ` 之后的 `POP` 上就空了。**这条早有定论**：`docs/EXPR_MODEL.md` §57.2 把它归为
「两条前驱深度不同」的 B 类，§57.5 的判词是「min 规则下把它抬成 max 只会让另一条前驱
读到一个不存在的字，那就是错答案」，因此选择保持拒绝，并在门禁里**按名字钉住**
`join` 拒绝集合恰为 `{HAL_DMA_IRQHandler}`。S155 不推翻这条结论，只补两件事：

- 该函数**同时**还有第二道门：8 处回调调用是 `BLX ip`（间接调用），`rme_eligible`
  会用 `call_indirect` 再拒一次。S151 把间接调用打通并实测「语料收益 0」，但那个 0
  只统计**走到过 `rme_eligible` 的函数**——本函数在 `plan` 就出局，从来没被数进去
  （见 `docs/CALLIND.md`）；
- 它的最终文本今天已经是**三次发射里最短的那份**（333 条），而 armcc 同函数是 171 条
  （`docs/EXPR_MODEL.md` §57 的 α1 普查口径），差距在发射器形状本身，不在「迁不迁
  值形态」。

收益也**量不出来**：函数进不了值形态就不存在可比的第二条文本。按全语料 bot2 的分桶
统计（`rm/stack` 比值）：

| 栈机条数区间 | 函数数 | 值形态胜 | 比值中位 | 比值范围 |
| --- | ---: | ---: | ---: | ---: |
| 0–20 | 105 | 99 | 0.80 | 0.25–1.38 |
| 20–50 | 48 | 45 | 0.71 | 0.38–1.27 |
| 50–100 | 24 | 24 | 0.76 | 0.45–0.98 |
| 100–200 | 7 | 7 | 0.89 | 0.63–0.94 |
| 200–400 | 3 | 3 | 0.64 | 0.63–0.91 |
| ≥400 | 2 | 1 | 1.00 | 0.59–**1.40** |

333 条落在 200–400 这一桶（中位 0.64，即 −120 上下），但同桶样本只有 3 个、全是 RCC
时钟配置这类**直线代码**；而 `HAL_DMAEx_MultiBufferStart_IT` 这种**分支密集**的大函数
是 1.40×（值形态更差）。`HAL_DMA_IRQHandler` 属于后者那一类，**收益连正负都定不了**，
所以本文不把它计入上界。

## 6. 与既有结论去重

| 已量过的线 | 读数 | 与本篇的关系 |
| --- | ---: | --- |
| S151 间接调用（`BLX r12`） | 0（仅统计到达 `rme_eligible` 的函数） | `HAL_DMA_IRQHandler` 因 `plan` 先出局未被计入，它的 8 处回调正是 `BLX ip`（§5） |
| S152 64 位混合值形态 | −79（本函数 −35） | `FLASH_Program_DoubleWord` 的 45 条已在这笔账里 |
| S149/S151 `-fopt-split` | −235 | 已进管线；本篇的栈机函数都不再受 split 影响 |
| S153 边拷贝天花板 | 199 | 边侧，与本篇的「函数级拒收」不同层 |
| S154 装帧/溢出 | 59 | 装帧侧；本篇 8 个函数的 PUSH/POP 已在那本账里 |
| EXPR_MODEL §57.5（B 类汇合） | 拒绝 | `HAL_DMA_IRQHandler` 的深度不一致已定性并钉在门禁里；本篇只补它的第二道门（`call_indirect`）与 IR 行号 |
| **S155 本篇** | **−78（IRQ）** | 唯一的新读数 |

## 7. 复现

```sh
# 1) 栈机函数清单（MOV r6, sp 判定）
python D:/AItools/tmp/s155/census2.py <best 臂的 *.s 目录>

# 2) 每文件的 rmemit 状态（只看 left 行的 why=）
ARKCC_RMEMIT_STATS=1 arkcc.exe <最好一臂开关> -S -o out.s src.c

# 3) plan 失败的具体 IR op
ARKCC_RMEMIT_STATS=1 ARKCC_RMIR_JOINDBG=1 arkcc.exe <同上> ...

# 4) IRQ 放行实验（需临时插桩）
#    rme_eligible 的 is_irq 判断挂 ARKCC_S155I；其余不动，重跑 95 TU 取 insn_count
```

语料口径与 `tests/run_chainfold_tests.py` 一致：`-target arm -O2 -mcpu Cortex-M4`、
`-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`、31+2 基础开关 + BEST 12 +
`-fopt-split -fopt-arghint -fopt-widepool`。脚本在 `D:/AItools/tmp/s155/`
（`census2.py`、`per10.py`、`plan.py`、`meas.py`、`allbot2.py`），插桩已
`git checkout -- src/backend/arm/backend_arm.c` 还原。

## 8. 决策

- **不改代码**：IRQ 放行 −78、`MX_GPIO_Init` 0、`FLASH_Program_DoubleWord` 已在 S152、
  `HAL_DMA_IRQHandler` 不可量且需要结构性改造——**可测余量 78 < 200**。
- **留档**：IRQ 放行是「已核过语义的一行改动」，门槛若变可直接复活；`HAL_DMA_IRQHandler`
  的失败形状（汇合处栈深不一致）是「按路径区分栈形状」那条线的前置证据。
- **口径修正**：今后「栈机函数」一律用 `MOV r6, sp` 判定，`[r6/r7]` 访存数**不能**当帧
  访问数用（S154 表里那一列的标题应读作「含值寄存器的指针访存」）。
