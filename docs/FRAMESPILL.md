# S154：装帧与溢出策略的余量量化——溢出已归零，装帧只剩 PUSH/POP 的地板（上界 59，< 200 门槛，不新增机制）

**结论**：把「装帧（prologue/epilogue）与溢出（spill）」当成下一条收益线去量，结论是
**推荐配置下已经没有余量可挖**：

- **溢出侧**：值形态发射器在 `-fopt-split -fopt-arghint -fopt-widepool` 下，全语料
  **187 个函数全部 `nspill = 0`**（0 个溢出值、0 条溢出栈访问）；基线的 5 个溢出函数
  （145 个槽位、580 B）里 110 个槽位来自 `HAL_DMAEx_MultiBufferStart_IT` 的值形态候选，
  而那份候选在基线里**本来就被 `-fopt-bot2` 判定优于栈机文本而被淘汰**。所以溢出这块
  的收益早在 S149 的 −235 里记过账，**再挖是 0**。
- **装帧侧**：每个函数固定 1 条 `PUSH`、每条返回路径固定 1 条 `POP`，这已经是指令集的
  地板；剩下可动的只有帧调整 `SUB sp` / 每条返回的 `ADD sp`（最好一臂共 88 条）。两条
  真能落地的机制：
  - 「把帧折进 `PUSH` 列表」——受 Thumb `PUSH/POP` 寄存器**升序编码**约束，额外寄存器必须
    编号小于所有已保存寄存器（最多 r0–r3、4 个字），只能覆盖 ≤16 B 的小帧；全语料只有
    **7 个**这样的函数，上界 **14 条**；
  - 「多个 return 共享一个尾声」——只对有帧函数有效，上界 **45 条**（`Σ max(0, ADD−2)`）。

  两条合计 **59 条**，远低于 200 条门槛。

因此：**不新增 pass、不改代码**，只把四臂实测、溢出账本、装帧账本与两条路径的上界写进
本文档，并在 `docs/PHICOAL.md` 候选表里补一行收口。

## 1. 四臂实测

95 TU、`-O2 -mcpu Cortex-M4`、`-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`，
基线为 `tests/run_chainfold_tests.py` 的 31+2 开关（`PASSES + S16`）加上 BEST 12 开关。
`arkcc.exe` 为 `e6e2f32` 源码构建。

| 臂 | 指令 | PUSH | POP | `SUB sp` | `ADD sp` | `[sp]` 访存 | `[r6/r7]` 访存 | 有帧函数 | 帧字节 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 基线（BEST 12） | 7,172 | 178 | 238 | 29 | 65 | 202 | 80 | 29 | 1,076 |
| +`-fopt-split` | 7,008 | 170 | 228 | 29 | 65 | 137 | 82 | 29 | 900 |
| +`-fopt-widepool` | 7,169 | 178 | 238 | 29 | 65 | 202 | 59 | 29 | 1,076 |
| **`+split+arghint+wide`** | **6,937** | **170** | **228** | **28** | **60** | **135** | **56** | **28** | **892** |

三条读法：

1. **`-fopt-widepool` 单开只值 3 条**（7,172 → 7,169），它真正的贡献是把 `[r6/r7]` 访存
   从 80 压到 59、并在与 `split` 叠加时把最后的溢出槽清零（见 §2）；
2. **`-fopt-split` 是溢出与帧的主贡献者**：帧字节 1,076 → 900、`[sp]` 访存 202 → 137；
3. 最好一臂相对基线的 235 条里，PUSH/POP 少 8+10=18 条、帧调整少 1+5=6 条、`[sp]` 访存
   少 67 条——合计 91 条是「装帧/溢出」形态，其余 144 条是别处（边拷贝、冗余 MOV 等，
   见 `docs/EDGESPLIT.md`）。

> 口径提醒：这里的「帧字节」= 最终文本里 `SUB sp, sp, #imm` 的 imm 之和，按函数去重；
> 「有帧函数」= 至少有一条 `SUB sp, sp, #imm` 的函数。`[sp]` 访存包含**局部变量**访问，
> 不全是溢出，§2 用帧字节差额把它们分开。

## 2. 溢出账本

### 2.1 值形态候选的逐函数溢出（临时插桩，未入仓）

在 `ark_rmemit_function()` 算完 `F.frame` 之后打一行
`S154B <name> nv=<n> nspill=<n> local=<n> frame=<n>`，只有 `ARKCC_S154B=1` 时输出；
95 TU 全跑：

| 臂 | 函数数 | 溢出值合计 | 有溢出的函数 | 候选帧字节 |
| --- | ---: | ---: | ---: | ---: |
| 基线 | 187 | 145 | 5 | 1,008 |
| `split+arghint+wide` | 187 | **0** | **0** | 432 |

基线的 5 个溢出函数：

| 函数 | nv | nspill | local | frame |
| --- | ---: | ---: | ---: | ---: |
| `HAL_DMAEx_MultiBufferStart_IT` | 2,474 | **110** | 0 | 440 |
| `HAL_RCC_OscConfig` | 709 | 20 | 36 | 120 |
| `HAL_GPIO_Init` | 360 | 6 | 52 | 80 |
| `HAL_GPIO_DeInit` | 181 | 5 | 20 | 40 |
| `HAL_DMA_PollForTransfer` | 264 | 4 | 0 | 16 |

**关键交叉校验**：`HAL_DMAEx_MultiBufferStart_IT` 的值形态候选在基线里带 440 B 帧、110 个
溢出槽，但**最终文本里它是栈机版本**（1,175 条、`PUSH {r4-r9, lr}` + `SUB sp, #52`）——
`-fopt-bot2` 比较后选了更短的那一份。所以这 110 个槽位在基线的**最终代码里根本没付**。
这也是为什么不能把「候选统计」直接当成「文本代价」：本轮所有结论都以最终文本为准，
候选只用来回答「推荐配置下还有没有溢出值」——答案是 **187/187 全零**。

### 2.2 文本侧的帧字节分解

`F.frame = (local_size + 4 * nspill + 7) & ~7`，`local_size` 只由源码决定、在各臂之间
不变，所以**臂之间的帧字节差额必然全是溢出槽**：

| 臂 | 帧字节 | 相对「局部变量下界 892 B」的差额 | 折算溢出槽 |
| --- | ---: | ---: | ---: |
| 基线 | 1,076 | +184 B | 46 个字 |
| +`split` | 900 | +8 B | 2 个字 |
| +`widepool` | 1,076 | +184 B | 46 个字 |
| `split+arghint+wide` | **892** | **0** | **0** |

两路证据（逐函数 `nspill`、帧字节差额）互相印证：**推荐配置下溢出策略的余量为 0**。
`[sp]` 访存 202 → 135 的 67 条差额，也几乎全部集中在两个函数：
`HAL_RCC_OscConfig` 58 → 6、`HAL_DMA_PollForTransfer` 16 → 0。

## 3. 装帧账本：PUSH/POP 已在地板

最好一臂的装帧指令构成（最终文本，95 TU、216 个函数）：

| 量 | 值 | 能不能再减 |
| --- | ---: | --- |
| `PUSH` | 170 | 每个用到 callee-saved 的函数 1 条，已到地板 |
| `POP` | 228 | 每条返回路径 1 条（`POP {..., pc}`），已到地板 |
| `SUB sp, sp, #imm` | 28 | 每个有帧函数 1 条 |
| `ADD sp, sp, #imm` | 60 | 每条返回路径 1 条，可共享尾声 |
| 合计 | 486 | 可减的只有 §4 那两条 |

`POP`（228）比 `PUSH`（170）多 58 条，正是「多条返回路径」的代价；`ADD`（60）比 `SUB`（28）
多 32 条，与前者同源。这两组差额就是共享尾声能碰的全部空间。

值形态之外还有 10 个函数仍在 `r6/r7` 帧上（2,284 条、`[r6/r7]` 访存 56 条），
最大的两个是 `HAL_DMAEx_MultiBufferStart_IT`（1,175 条）和 `HAL_DMA_IRQHandler`（332 条）。
那是「rme 覆盖率/拒收原因」那条线，不是本轮的装帧/溢出线，本文档不动它。

## 4. 两条能落地的机制，合计上界 59 条

### 4.1 帧折进 `PUSH` 列表：上界 14 条

`PUSH {r4-r9, lr}` + `SUB sp, #16` 可以合成 `PUSH {r0-r3, r4-r9, lr}`：省掉 `SUB`，
每条返回路径上的 `ADD` 也一并省掉（`POP` 的条数不变，只是多弹回 r0–r3）。

硬约束来自 Thumb 编码：`PUSH` 的寄存器表按**编号升序对应地址升序**，帧占的槽位在
保存寄存器**之下**，所以垫进去的寄存器编号必须小于所有已保存寄存器。函数一旦保存了 r4，
能垫的只有 r0–r3（4 个字、且个数必须为偶），也就是**只能覆盖 ≤16 B 的帧**。

全语料帧 ≤16 B 的函数（最好一臂）：

| 函数 | 帧 | `ADD` | 折叠后省 |
| --- | ---: | ---: | ---: |
| `HAL_SYSTICK_Config` | 4 | 1 | 2 |
| `HAL_NVIC_GetPendingIRQ` | 4 | 1 | 2 |
| `HAL_NVIC_GetActive` | 4 | 1 | 2 |
| `HAL_EXTI_IRQHandler` | 4 | 1 | 2 |
| `HAL_PWR_EnableBkUpAccess` | 12 | 1 | 2 |
| `HAL_PWR_DisableBkUpAccess` | 12 | 1 | 2 |
| `LL_SetFlashLatency` | 16 | 1 | 2 |
| **合计** | | | **14** |

其余 21 个有帧函数的帧是 20–84 B（`HAL_FLASH_IRQHandler` 84、`SystemClock_Config` 80、
`HAL_GPIO_Init` 56、`HAL_RCC_MCOConfig` 56、`HAL_DMAEx_MultiBufferStart_IT` 52……），
超出席位，折叠不了。**上界 14 条**。

（如果放开「编号必须更小」这条，还可以把 r4 之后的高寄存器当帧位——但那要求 `POP` 也从
高位弹回，等于把整帧改写成「压栈式保存」，与 §3 的地板结论冲突，且要重做帧偏移口径，
不是本轮量级的事情。）

### 4.2 共享尾声：上界 45 条

多个 return 收敛到一个 `ADD sp` + `POP`，每个 return 改成 `B .Lepi`。R 条返回的收益是
R − 2（省 R−1 条 `ADD`、付 1 条 `B`，再省 R−1 条 `POP` 里被合并的 R−1 条——无帧函数
两者相等，收益 0；有帧函数才因 `ADD` 合并出 R−2）。

最好一臂按函数算 `Σ max(0, ADD − 2)`：

| 函数 | 帧 | `ADD` | 收益 |
| --- | ---: | ---: | ---: |
| `HAL_RCC_OscConfig` | 40 | 18 | 16 |
| `HAL_RCC_MCOConfig` | 56 | 13 | 11 |
| `SystemClock_Config` | 80 | 12 | 10 |
| `HAL_PWREx_ControlVoltageScaling` | 24 | 5 | 3 |
| `HAL_RCCEx_PeriphCLKConfig` | 32 | 5 | 3 |
| `HAL_DMAEx_MultiBufferStart_IT` | 52 | 4 | 2 |
| `HAL_DMA_IRQHandler` | 40 | 2 | 0 |
| `HAL_FLASH_Program` | 32 | 2 | 0 |
| **合计** | | | **45** |

（基线 48，`+widepool` 48；`-fopt-exit` 已经在收敛一部分出口，剩下的就是这些。）

### 4.3 合计

| 路径 | 上界 | 门槛 |
| --- | ---: | --- |
| 溢出策略 | **0** | 200 |
| 帧折进 `PUSH` | 14 | 200 |
| 共享尾声 | 45 | 200 |
| **总计** | **59** | 200 |

**59 < 200**：按「收益低于 200 条不进管线推荐、不保留实现」的规则，本轮**不新增机制**，
`backend_arm.c` 保持 `e6e2f32` 原样。

## 5. 为什么上界这么低（结构性原因）

1. **PUSH/POP 是函数级固定开销**：哪怕函数体只有 3 条指令，只要用了一个 callee-saved
   寄存器就得付 1 `PUSH` + 1 `POP`。216 个函数、398 条 PUSH/POP，平均每个函数 1.8 条，
   已经是「按需保存」的地板（`-fopt-pushpop`、`-fopt-deadpush` 已在做这件事）。
2. **`ADD`/`POP` 的条数由「返回路径数」决定**，不是由分配器决定。要么收敛出口
   （`-fopt-exit` 在做，剩 45 条），要么改控制流结构（不是 peephole 的活）。
3. **帧位编码约束**把「帧折进 PUSH」锁死在 ≤16 B；而 corpus 里 21/28 个有帧函数的帧
   是 20–84 B，正是「局部变量真的要用栈」的那批。
4. **寄存器供给已经到顶**：池 10 个（宽池 12 个），`RME_NREG 12` 对应 ARM 的 r4–r11 加
   r0–r3 的可用部分；要再降帧/溢出只能换掉线性扫描的分配模型（另一条线，不是本轮）。

## 6. 复现

```sh
# 1) 四臂文本统计（insn / PUSH / POP / SUB / ADD / [sp] / [r6,r7] / 帧）
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/batch.py

# 2) 逐函数帧字节（SUB sp, sp, #imm 的 imm 求和）
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/fr.py \
    D:/AItools/tmp/b154_base_* D:/AItools/tmp/b154_best_*

# 3) 共享尾声 / 帧折叠上界
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/tail.py
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe D:/AItools/tmp/s154/fold.py

# 4) 值形态逐函数 nspill（需在 ark_rmemit_function 的 F.frame 之后打一行 S154B；
#    临时构建到 D:/AItools/tmp/s154/arkcc_s154b.exe，量完 git checkout -- 还原）
ARKCC_S154B=1 arkcc_s154b.exe -target arm -O2 -mcpu Cortex-M4 ... -S -o x.s src.c
```

本轮插桩脚本与语料产物留在 `D:/AItools/tmp/s154/`（`batch.py`、`fr.py`、`tail.py`、
`fold.py`、`spm.py`、`s154b.py`），未入仓；`src/backend/arm/backend_arm.c` 已
`git checkout --` 还原到 `e6e2f32`，工作区无源码改动。

## 7. 决策

| 问题 | 答案 |
| --- | --- |
| 推荐配置下还溢出吗？ | 不溢出：187/187 函数 `nspill = 0`，帧字节差额 0 |
| 基线那 145 个溢出槽值多少钱？ | 已经算在 S149 的 −235 里；其中最大的 `HAL_DMAEx_MultiBufferStart_IT` 值形态候选本来就被 `bot2` 淘汰 |
| 装帧还能减多少？ | PUSH/POP 已到地板；帧调整 88 条里，帧折 `PUSH` 上界 14、共享尾声上界 45，合计 59 |
| 达到 200 门槛了吗？ | 没有，且两条机制的上界相加也到不了 |
| 本轮改代码了吗？ | 没有。插桩量完已还原，源码与 `e6e2f32` 一致 |

超过 armcc 的下一处增量只能换赛道：换掉线性扫描的分配模型（寄存器供给是瓶颈）、
或把仍在 `r6/r7` 帧上的 10 个函数（2,284 条）迁到值形态（rme 覆盖率/拒收原因）。
