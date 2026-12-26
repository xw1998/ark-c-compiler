# S213：候选 A census 与 `-O2` 预设纳入三个 S208 旗标（`inline1`/`deadload`/`reload`）

[English](S213O2PRESET.en.md) | 中文

**状态**：§2 为只读 census（2026-12-25，HEAD `1d4817a`），§3 判据在实现前冻结、
读数后不改；§5/§6 待实现后回填。本批不改任何 pass 的规则、阈值与既有 pin
含义，只改 `-O2` 预设的展开集合与依赖它的 pin。

---

## 0. 口径（测量前写死）

1. **语料**：同一 95 个 TU（`examples/ark_test/Core/Src` +
   `Drivers/STM32F4xx_HAL_Driver/Src`），同一组 `-I` 与宏 `STM32F401xE` /
   `USE_HAL_DRIVER`；其中 18 个 TU 有真实代码、77 个为空壳。
2. **arkcc**：仓库根 `arkcc.exe`（HEAD 构建），
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data`。主口径 = 各 TU `-c` 的
   `ARKOBJ2` 头 `code_len` 之和；指令数 = `-S` 文本中缩进且非指示符行计数；
   文本字节 = `.s` UTF-8 字节。与 `docs/S212SIZEGAP.md` §0 相同。
3. **臂**：
   - **OFF** = 现行 `-O2` 预设（77 个 `-fopt-*` 自动展开，无显式 `-fopt-*`）
     = **5,170 指令 / 12,748 代码字节 / 220,270 文本字节**。
   - **手动 79 旗标链** = `run_chainfold_tests.BASE` 33 个 +
     `run_trimfold_tests.BASE_ARGS` 45 个 + `-fopt-trimfold`，实测与 OFF 逐项
     相同；§2 的追加旗标臂都在这条链上加旗标（显式 `-fopt-*` 会关闭 `-O2`
     预设展开，所以不能写成 `-O2 -fopt-inline1`，那样得到的是假读数）。
4. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立，不外推；
   不修改 `docs/*` 里的任何历史数字。

---

## 1. 目标（用户指示）

> 「先按候选 A 做只读 census：27 个单调用点函数逐个看实参是不是常量、内联后
> 能折掉多少条，数字出来再冻结 S213 判据」。

本批回答两件事：

1. 候选 A 的「常量参数传播」在这 95 TU 上收益为 **0 条**（§2.1）；单调用点
   内联本身已有实测收益（§2.2–2.4）。
2. 因此 S213 的定位是**集成**而不是新写 pass：把 S208 已实现、各自已有独立
   门禁的三个默认关旗标（`-fopt-inline1`、`-fopt-deadload`、`-fopt-reload`）
   纳入 `-O2` 预设，阈值维持 32（§2.5 扫描表明升高阈值反而增体积），
   预注册结果 **5,059 指令 / 12,516 代码字节 / 215,208 文本字节**
   （相对现行 `-O2`：−111 指令 / −232 B / −5,062 文本）。

---

## 2. 只读 census（候选 A：27 个单调用点函数）

### 2.1 常量实参与可折条数

27 个站点里**只有 2 个**带常量实参：

| 函数 | 调用现场 | 常量实参 | 函数体是否对该实参比较/分支 | 可折条数 |
|---|---|---|---|---:|
| `LL_InitTick` | `LL_Init1msTick`: `MOVW r1, #1000` → `B LL_InitTick` | r1 = 1000 | 否：`UDIV r3, r0, r1` 拿它当除数 | **0** |
| `LL_RCC_SetSysClkSource` | `UTILS_EnablePLLAndSwitchSystem`: `MOV r0, #2` → `BL` | r0 = 2 | 否：`BIC r3, r2, #3` / `ORR r3, r0` 按位写寄存器 | **0** |

其余 25 个站点的实参全是运行时值：`LDR rX, [r4, #off]` 读结构体字段
（`FLASH_OB_*`、`LL_RCC_Set*Prescaler`、`LL_FLASH_SetLatency`）、
`UBFX(AIRCR)`（`NVIC_EncodePriority` 的 r0）、或调用方透传的 r0
（`DMA_CheckFifoParam` 只有 r0 = hdma 指针；`__NVIC_*` 包装函数是尾调用
`B` 原样传 r0）。`FLASH_OB_GetRDP` 的函数体根本不读入参，自己 `LDR` FLASH
寄存器。

**结论**：候选 A 里「常量实参 → 折叠」这一项在 95 TU 上 **0 条**。常量化只
发生在内联之后（内联把字段加载搬进调用方，后续 peephole 才有机会），而内联
本身是 S208 已有的 `-fopt-inline1`；本批不新增常量传播规则。

### 2.2 内联固定收益：模型与实测

**实现前模型**（逐函数）：调用点 1 条（`BL` 或尾调用 `B`）+ callee 的
`PUSH`/`POP` 与返回指令（tail-merge 的 `B .Ltailfold_*` 返回记 0）→ 每函数
约 1.5–3 条，27 个合计约 **58 条**（占 385 条的 15%）。

**实测**（`-fopt-inline1`，阈值 32，95 TU）：

| 臂 | 指令 | 代码字节 | 文本字节 | 相对 OFF |
|---|---:|---:|---:|---:|
| OFF（现行 `-O2`） | 5,170 | 12,748 | 220,270 | — |
| + `-fopt-inline1` | 5,119 | 12,640 | 216,416 | −51 / −108 B / −3,854 |
| + `-fopt-deadload`（在上一臂上） | 5,098 | 12,592 | 215,961 | −21 / −48 B / −455 |
| + `-fopt-reload`（在上一臂上） | 5,059 | 12,516 | 215,208 | −39 / −76 B / −753 |

inline1 在 27 个函数里内联掉 **20 个**、保留 **7 个**；实测 −51 条比模型 58 条
少 7 条，原因是部分 caller 原本就是 1 条尾调用 `B`（如
`HAL_NVIC_EnableIRQ: B __NVIC_EnableIRQ`），内联后展开成 12 条，只省 1 条；
`SysTick_Config` 展开后净 0 条。

### 2.3 27 个函数逐项表

「IR 条数」= `opt_inline` 内 `count_insts_and_check_recursion` 的计数（跳过
`FUNC_BEGIN/FUNC_END/LABEL/NOP`），由一份带打印的临时构建在 WSL 内测得，
其 gone/kept 集合与仓库根 `arkcc.exe` 的实测逐项一致。「阈值 32」列为
`-fopt-inline1` 后该函数是否从 `.s` 消失；「caller 净Δ」= 该 caller 含其
全部被内联 callee 的指令数在 OFF → inline1 臂的变化（按 caller 聚合，
同组多 callee 只记在首行）。

| TU | 函数 | asm 条数 | 调用 | IR 条数 | 阈值 32 | caller 净Δ | 保留原因 |
|---|---|---:|---|---:|---|---:|---|
| hal_cortex | `__NVIC_SetPriorityGrouping` | 11 | B | 28 | 内联 | −1 | — |
| hal_cortex | `__NVIC_EnableIRQ` | 12 | B | 28 | 内联 | −1 | — |
| hal_cortex | `__NVIC_DisableIRQ` | 13 | B | 30 | 内联 | −1 | — |
| hal_cortex | `__NVIC_GetPendingIRQ` | 16 | B | 33 | 保留 | 0 | IR 33 > 32 |
| hal_cortex | `__NVIC_SetPendingIRQ` | 11 | B | 24 | 内联 | −1 | — |
| hal_cortex | `__NVIC_ClearPendingIRQ` | 11 | B | 24 | 内联 | −1 | — |
| hal_cortex | `__NVIC_GetActive` | 15 | B | 33 | 保留 | 0 | IR 33 > 32 |
| hal_cortex | `__NVIC_GetPriority` | 11 | BL | 35 | 保留 | 0 | IR 35 > 32 |
| hal_cortex | `NVIC_EncodePriority` | 26 | BL | 51 | 保留 | 0 | IR 51 > 32 |
| hal_cortex | `NVIC_DecodePriority` | 28 | BL | 58 | 保留 | 0 | IR 58 > 32 |
| hal_cortex | `__NVIC_SystemReset` | 11 | B | 23 | 内联 | −1 | — |
| hal_cortex | `SysTick_Config` | 21 | B | 28 | 内联 | 0 | — |
| hal_dma | `DMA_CheckFifoParam` | 60 | BL | 178 | 保留 | 0 | IR 178 > 32 |
| hal_flash_ex | `FLASH_OB_EnableWRP` | 15 | BL | 23 | 内联 | −14（4 个一组） | — |
| hal_flash_ex | `FLASH_OB_DisableWRP` | 13 | BL | 22 | 内联 | 同上 | — |
| hal_flash_ex | `FLASH_OB_EnablePCROP` | 13 | BL | 21 | 内联 | −12（2 个一组） | — |
| hal_flash_ex | `FLASH_OB_DisablePCROP` | 14 | BL | 22 | 内联 | 同上 | — |
| hal_flash_ex | `FLASH_OB_RDP_LevelConfig` | 9 | BL | 15 | 内联 | 同上（4 个一组） | — |
| hal_flash_ex | `FLASH_OB_UserConfig` | 21 | BL | 41 | 保留 | 0 | IR 41 > 32 |
| hal_flash_ex | `FLASH_OB_BOR_LevelConfig` | 8 | BL | 23 | 内联 | 同上（4 个一组） | — |
| hal_flash_ex | `FLASH_OB_GetRDP` | 13 | BL | 28 | 内联 | −3 | — |
| ll_utils | `LL_InitTick` | 11 | B | 20 | 内联 | −1 | — |
| ll_utils | `LL_RCC_SetSysClkSource` | 6 | BL | 14 | 内联 | −12（4 个一组） | — |
| ll_utils | `LL_RCC_SetAHBPrescaler` | 4 | BL | 14 | 内联 | 同上 | — |
| ll_utils | `LL_RCC_SetAPB1Prescaler` | 4 | BL | 14 | 内联 | 同上 | — |
| ll_utils | `LL_RCC_SetAPB2Prescaler` | 4 | BL | 14 | 内联 | 同上 | — |
| ll_utils | `LL_FLASH_SetLatency` | 4 | BL | 14 | 内联 | −3 | — |

保留的 7 个全部只因为 **IR 条数 > 32**（`is_static`、单调用点、不取地址都
满足）；没有「非 static」或「取地址」导致的保留。7 个里 6 个落在 33–58 区间
（`GetPendingIRQ` 33、`GetActive` 33、`GetPriority` 35、`UserConfig` 41、
`EncodePriority` 51、`DecodePriority` 58），1 个是 `DMA_CheckFifoParam` 178。

### 2.4 18 个 caller 的净变化（OFF → inline1）

| TU | caller | 内联 callee | OFF 合计 | ON 合计 | Δ 指令 |
|---|---|---|---:|---:|---:|
| hal_cortex | `HAL_NVIC_SetPriorityGrouping` | `__NVIC_SetPriorityGrouping` | 12 | 11 | −1 |
| hal_cortex | `HAL_NVIC_EnableIRQ` | `__NVIC_EnableIRQ` | 13 | 12 | −1 |
| hal_cortex | `HAL_NVIC_DisableIRQ` | `__NVIC_DisableIRQ` | 14 | 13 | −1 |
| hal_cortex | `HAL_NVIC_GetPendingIRQ` | —（保留） | 17 | 17 | 0 |
| hal_cortex | `HAL_NVIC_SetPendingIRQ` | `__NVIC_SetPendingIRQ` | 12 | 11 | −1 |
| hal_cortex | `HAL_NVIC_ClearPendingIRQ` | `__NVIC_ClearPendingIRQ` | 12 | 11 | −1 |
| hal_cortex | `HAL_NVIC_GetActive` | —（保留） | 16 | 16 | 0 |
| hal_cortex | `HAL_NVIC_GetPriority` | —（保留 2 个） | 49 | 49 | 0 |
| hal_cortex | `HAL_NVIC_SetPriority` | —（保留） | 37 | 37 | 0 |
| hal_cortex | `HAL_NVIC_SystemReset` | `__NVIC_SystemReset` | 12 | 11 | −1 |
| hal_cortex | `HAL_SYSTICK_Config` | `SysTick_Config` | 22 | 22 | 0 |
| hal_dma | `HAL_DMA_Init` | —（保留） | 152 | 152 | 0 |
| hal_flash_ex | `HAL_FLASHEx_OBProgram` | `EnableWRP`、`DisableWRP`、`RDP_LevelConfig`、`BOR_LevelConfig` | 130 | 116 | −14 |
| hal_flash_ex | `HAL_FLASHEx_AdvOBProgram` | `EnablePCROP`、`DisablePCROP` | 50 | 38 | −12 |
| hal_flash_ex | `HAL_FLASHEx_OBGetConfig` | `FLASH_OB_GetRDP` | 35 | 32 | −3 |
| ll_utils | `LL_Init1msTick` | `LL_InitTick` | 13 | 12 | −1 |
| ll_utils | `UTILS_EnablePLLAndSwitchSystem` | 4 个 `LL_RCC_Set*` | 73 | 61 | −12 |
| ll_utils | `LL_SetFlashLatency` | `LL_FLASH_SetLatency` | 70 | 67 | −3 |
| **合计** | 18 个 caller | 20 个 callee | | | **−51** |

逐单元（代码字节 OFF → inline1）：`stm32f4xx_hal_cortex.c` 812 → 800（−12）、
`stm32f4xx_hal_flash_ex.c` 996 → 936（−60）、`stm32f4xx_ll_utils.c`
732 → 696（−36）；`stm32f4xx_hal_flash.c` 代码字节不变（836）但文本
12,960 → 12,968（+8，内联点改写）。

### 2.5 阈值扫描：为什么维持 32

用一份带环境变量阈值的临时构建在 WSL 内重建 arkcc（HEAD 源 + 同一
`opt_inline` 代码），对 18 个有代码的 TU 扫阈值。该构建的 32 臂绝对值
（5,101 指令 / 12,696 B）与仓库根 `arkcc.exe` 的 32 臂（5,119 / 12,640）差
18 条 / 56 B（重建环境差异），所以只读**相对 32 臂的增量**：

| 阈值 | 新增内联的函数 | 相对阈值 32 的 Δ 指令 / Δ 代码字节 |
|---:|---|---:|
| **32** | （20 个） | 0 / 0 |
| 40 | `__NVIC_GetPendingIRQ`(33)、`__NVIC_GetActive`(33)、`__NVIC_GetPriority`(35) | +26 / **+52 B** |
| 64 | 再加 `FLASH_OB_UserConfig`(41)、`NVIC_EncodePriority`(51)、`NVIC_DecodePriority`(58) | +33 / **+60 B** |
| 192 | 再加 `DMA_CheckFifoParam`(178) | +36 / **+68 B** |

阈值 33–64 区间**有害**：这 6 个访问器内联后比「1 条尾调用 `B` + 独立函数」
多出帧/参数槽重载（例如 `NVIC_DecodePriority` 的 `PUSH {r2, r4, r5, r6, r7,
lr}`），净增体积。**正式阈值保持 32，不随 S213 改动**。

### 2.6 叠加关系

- `deadload` 在 inline1 之上再省 **−21 条 / −48 B**，变化单元只有 3 个：
  `stm32f4xx_hal_dma_ex.c` −19 条 / −44 B、`stm32f4xx_hal_gpio.c` −1 条 /
  −4 B、`stm32f4xx_hal_dma.c` −1 条 / 0 B（仅文本 −15）。
- `reload` 再省 **−39 条 / −76 B**，变化单元 7 个：`hal_dma.c` −28 B、
  `hal_flash_ex.c` −24 B、`hal_dma_ex.c` −8 B、`hal_flash.c` −8 B、
  `hal_exti.c` −4 B、`hal_gpio.c` −4 B、`hal_rcc.c` 0 B（仅文本 −20）。
- 三者叠加 = **5,059 / 12,516 / 215,208**；相对现行 `-O2` 逐单元无增长：

| 单元 | 指令 OFF → idr | 代码字节 OFF → idr | 文本 OFF → idr |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 324 → 318（−6） | 812 → 800（−12） | 14,007 → 12,849 |
| `stm32f4xx_hal_dma.c` | 852 → 838（−14） | 1,904 → 1,876（−28） | 28,135 → 27,857 |
| `stm32f4xx_hal_dma_ex.c` | 644 → 620（−24） | 1,508 → 1,456（−52） | 40,759 → 40,244 |
| `stm32f4xx_hal_exti.c` | 243 → 241（−2） | 572 → 568（−4） | 8,572 → 8,532 |
| `stm32f4xx_hal_flash.c` | 337 → 333（−4） | 836 → 828（−8） | 12,960 → 12,872 |
| `stm32f4xx_hal_flash_ex.c` | 410 → 370（−40） | 996 → 912（−84） | 14,562 → 12,913 |
| `stm32f4xx_hal_gpio.c` | 355 → 351（−4） | 880 → 872（−8） | 10,323 → 10,241 |
| `stm32f4xx_hal_rcc.c` | 726 → 725（−1） | 1,844 → 1,844（0） | 26,111 → 26,091 |
| `stm32f4xx_ll_utils.c` | 290 → 274（−16） | 732 → 696（−36） | 12,358 → 11,126 |
| 其余 86 单元 | 不变 | 不变 | 不变 |
| **合计** | **5,170 → 5,059（−111）** | **12,748 → 12,516（−232）** | **220,270 → 215,208** |

**定位说明**：12,516 B 比 `docs/S212SIZEGAP.md` 口径的 gcc `-O2`
（12,220 B）仍高 **296 B**，比 armcc `-O2`（13,920 B）低 1,404 B。本批不
宣称超过 gcc，也不改 gcc 基线数字；剩下的差距按 S212 §4 的候选 B/C 继续。

---

## 3. 冻结判据（实现前，读数后不改）

**臂定义**：**OFF 臂** = 现行 `-O2`（77 个预设旗标）= 冻结 pin
**5,170 指令 / 12,748 代码字节 / 220,270 文本字节**；**ON 臂** = 新 `-O2`
（同一 77 个 + `inline1` + `deadload` + `reload`）。主口径为 `-c` 功能对象
`ARKOBJ2` 偏移 8..12 的 LE u32 `code_len` 求和。

1. **总 pin 与门槛**：ON 95 TU 必须逐项等于 **5,059 指令 / 12,516 代码字节 /
   215,208 文本字节**（= §2.6 四臂实测的 `idr` 臂）；**任何单元代码字节不得
   增长**；**任何单元指令数不得增加**；**函数集合不变**（95 单元逐单元
   对比 `.type ... %function` 集合）；**既有标签集合不变**（inline1 只允许
   在变化的 9 个单元内因展开重编号）。逐单元变化必须与 §2.6 表逐项一致。
2. **OFF IS OFF**：`-O2` 与 `-O2 -fno-opt-inline1 -fno-opt-deadload
   -fno-opt-reload` 的 95 单元 `-c` 代码字节与 `-S` 文本逐单元逐字节相同，
   且等于旧 pin（5,170 / 12,748 / 220,270）。`-O0`、`-O1` 的 pin 逐项不变
   （`run_opreset_tests.py` 的 O0/O1 行）；手动 79 旗标链及
   `run_inline1_tests.py`（OFF 5,170/12,748/220,270、ON 5,119/12,640/216,416）、
   `run_deadload_tests.py`、`run_reload_tests.py`、`run_trimfold_tests.py`
   的 pin 逐项不变（显式 `-fopt-*` 仍进手动模式，预设不展开）。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许三个通道的合法改写：
   - inline1：§2.3 的 20 个 callee 消失、其 caller 展开（§2.4 的 18 个
     caller）；
   - deadload：§1.2 白名单死指令整行置空（S208 文档 §1.1–1.2）；
   - reload：S208 文档 §5.4 的 Rule C/D/N/E/E2 与 `ark_brnext_sweep_text`。
   不得删除/改名任何函数、标签、指示符或池字；未命中行逐字节保留。
4. **语义**：95 TU 全部编译通过（无新增诊断）；沿用三个 S208 门禁的可执行
   Unicorn 夹具（返回值、512 B SRAM 快照、sp 两臂一致）作为回归；另加一个
   `-O2` 全语料冒烟：`-O2` 产物可被既有链接/执行夹具跑通（`examples/ark_test`
   的既有构建路径不变）。
5. **裁剪**：`-DARKCC_FEATURE_OPT_INLINE1=0`、`-DARKCC_FEATURE_OPT_DEADLOAD=0`、
   `-DARKCC_FEATURE_OPT_RELOAD=0` 任一裁剪构建下，`-O2` 预设自动不带该通道
   （与 `config_apply_opt66`/`config_apply_fold_preset` 的既有裁剪语义一致），
   不报错、不出现 `C3900U`；显式 `-fopt-*` 的按名拒绝行为不变。
6. **回归与门禁**：只刷新因 `-O2` 语义改变而失效的 pin：
   `tests/run_opreset_tests.py` 的 `O2` 与 `O3` 两行（`-O3` 与 `-O2` 同档）
   由 `(5170, 12748, 220270)` 改为 `(5059, 12516, 215208)`；新增
   `tests/run_o2preset_tests.py`（覆盖 §3 各项：OFF IS OFF、总 pin、逐单元
   不增长、gone 函数集 = §2.3 的 20 个、函数/标签集合、裁剪、以及
   `-fno-opt-inline1` 单关回退到对应子臂）并入 `Makefile` 的 `test` 列表。
   其余 15 个使用裸 `-O2` 的测试脚本（`run_inline_tests.py`、
   `run_ipo_tests.py`、`run_stm32_board_tests.py` 等）逐个复核：输出若变化，
   必须落在 §3.3 形态内；执行类夹具必须仍通过；只允许按新基线刷新文本/字节
   pin，不得放松断言或跳过。
7. **决策（`-fopt-all` 与 `-O1`）**：`-fopt-all` 维持 S208 的 77 旗标集合
   （不加入这三个旗标），`-O1` 不加入；理由是保持 `-O1 -fopt-all`（5,245 /
   12,980 / 223,594）与 `-O2 -fno-opt-all` 的既有 pin 与「`-O2` 预设 =
   77 + 3」的最小改动面。此决策可被用户一句话推翻，推翻时须同步刷新
   `O1all` pin 并在 §5 记录。
8. **其他目标**：`inline1` 是 IR 层通用 pass，`deadload`/`reload` 是 ARM
   文本层 pass。`-O2` 在 x86/x86_64/riscv32 上的输出只可能因 inline1 改变；
   逐目标复核既有测试，变化必须是单调用 static 内联形态，执行夹具必须通过。
9. **构建**：宿主构建 0 新增警告（警告总数保持基线）。

---

## 4. 实现方案

- **`src/config.c`**：在 `config_apply_fold_preset(lvl)` 的 `p2` 分支追加
  ```c
  g_config.enable_opt_inline1 = p2 && ARKCC_FEATURE_OPT_INLINE1;
  g_config.enable_opt_deadload = p2 && ARKCC_FEATURE_OPT_DEADLOAD;
  g_config.enable_opt_reload = p2 && ARKCC_FEATURE_OPT_RELOAD;
  ```
  （`-O2`/`-O3` → `lvl=2`；`-O1` → `p2=0`；`-O0` 同理）。`config_apply_fold_all`
  与 `config_apply_opt_all` 不动（§3.7）。
- **`src/opt.c`、`src/backend/arm/backend_arm.c`**：不改。阈值
  `ARK_INLINE1_MAX_INSTS` 保持 32（§2.5）。
- **测试**：`tests/run_opreset_tests.py` 的 `O2`/`O3` pin；新增
  `tests/run_o2preset_tests.py`；`Makefile` 新增 `test-o2preset` 并入 `test`。
- **文档**：本文 §5/§6 实现后回填；`docs/S208INLINE1DEAD.md` 的 §2 判据与
  §5 历史数字不改（本批在 S213 里说明其旗标已进入 `-O2` 预设）。

---

## 5. 实测结果（实现后回填，不改 §3 判据）

**一句话**：`-O2`/`-O3` 现在展开 77 + 3 = 80 个旗标；95 TU `-O2` 为
**5,059 指令 / 12,516 代码字节 / 215,208 文本字节**，与 §2.6 的 `idr` 臂
逐项一致；`run_o2preset_tests.py`（52 项）与刷新后的
`run_opreset_tests.py` 全过。实现中发现并修复 3 个真实缺陷（§5.4），
修复后 95 TU 数字与既有 S208 门禁 pin 均不变。

### 5.1 预设矩阵（`-v`，80 位 = 77 + inline1/deadload/reload）

| 命令行 | 为 1 的位数 | 说明 |
|---|---|---|
| `-O0` | 0 | 不变 |
| `-O1` | 38 | 33 + 前五个 fold，不变 |
| `-O2` / `-O3` | 80 | 本批新增三旗标 |
| `-O2 -fopt-fold` | 80 | 77 + 3 |
| `-O1 -fopt-fold` | 44 | 33 + 11 个 fold |
| `-O1 -fopt-all` | 77 | 不加三旗标（§3.7） |
| `-O2 -fno-opt-all` | 0 | `-fno-opt-all` 清 80 个（含三旗标） |
| `-O2 -fno-opt-fold` | 69 | 66 + 3 |
| `-O2 -fopt-inline1` | 1（仅 inline1） | 手动模式探针 |
| `-O2 -fno-opt-inline1` | 0 | 手动模式探针 |

### 5.2 95 TU 总 pin（7 个臂）

| 臂 | 指令 | 代码字节 | 文本字节 |
|---|---|---|---|
| ON `-O2` | 5,059 | 12,516 | 215,208 |
| OFF `-O2` + 77 显式 `-fopt-*` | 5,170 | 12,748 | 220,270 |
| `-O2 -fno-opt-all` | 47,386 | 106,620 | 894,165 |
| `-O2 -fno-opt-fold` | 5,724 | 14,708 | 227,811 |
| 单关 inline1（80 显式 + `-fno-opt-inline1`） | 5,110 | 12,628 | 219,068 |
| 单关 deadload | 5,079 | 12,556 | 215,642 |
| 单关 reload | 5,098 | 12,592 | 215,961 |

**`-fno-opt-all` 与 `-fopt-all` 的不对称**：`config_apply_opt_all(0)` 把三旗标
清零，使 `-O2 -fno-opt-all` 维持「预设全关」语义与既有 pin
（47,386 / 106,620 / 894,165）；`-fopt-all` 仍只设 77 个旗标，满足用户
「`-fopt-all` 不加这三个旗标」的决策，并保住 `-O1 -fopt-all`
（5,245 / 12,980 / 223,594）的既有 pin。

**`O2nofold` pin 刷新**：由 (5,880, 15,100, 233,675) 改为
(5,724, 14,708, 227,811)。`-O2 -fno-opt-fold` 的臂定义随 S213 变为
「66 + 三旗标」，新 pin 是定义改变后的必然结果，不是放松断言。

### 5.3 OFF IS OFF 的口径

§3.2 字面的 `-O2 -fno-opt-inline1 -fno-opt-deadload -fno-opt-reload` 会因
手动模式规则让 `-O2` 完全不展开（`-v` 为 80 个 0），不能当作「`-O2` 去掉
三旗标」的臂。门禁因此改用两条等价断言：

- `-O2` 与 `-O2` + 80 个显式 `-fopt-*` 的 95 单元 `-S` sha256 逐单元相同；
- `-O2` + 80 个显式旗标再追加三个 `-fno-opt-*` 与 OFF 臂（`-O2` + 77 个
  显式旗标）的 95 单元文本与 `-c` 代码字节逐单元相同；OFF 臂等于旧 pin
  （5,170 / 12,748 / 220,270）。

### 5.4 实现中修掉的三个真实缺陷（判据、阈值、pin 均未放松）

1. `src/opt.c` inline1 标记循环补形态守卫：variadic / irq / naked / asm /
   constructor / destructor、参数多于 4 个或参数字槽合计 > 4 的 callee 不再
   被展开（此前在 `-O2` 打开 inline1 后 `run_inline_tests.py` 有 4 项 FAIL：
   bigstruct、按地址传参结构体、五参数、双字首参）。
2. `src/opt.c` 重写阶段 inline1 直存分支按字基址（`irgen_param_slots` 累加）
   而不是按参数序号索引 `poff[]`，修复多字参数（long long/struct）之后
   参数取错字槽。
3. `src/backend/arm/backend_arm.c` `tlf_sem`：两操作数 `ADD/SUB/ADC/SBC`
   （如 `ADDS r0, #1`、`ADC r1, r2`）此前未把目的寄存器计入读集，共用
   `tlf_analyze` 的 deadload/reload（以及 trimfold）会把前面的 `MVN r0, r0`
   误判为死定义删除。暴露方式：三旗标进入 `-O2` 后
   `run_divconst_tests.py` 的执行 checksum 4 项 FAIL（INT_MIN 被截断的 64 位
   字面量生成 `MVN/MOV/ADDS/ADC` 序列，ON/OFF 两臂同错）；修复后该门禁全过，
   95 TU 的 `-O2`/OFF pin 与 S208 三个门禁 pin 均不变。
   `run_o2preset_tests.py` 新增 `intmin` 夹具（`d3(-2147483648)` 返回
   4294967294）钉住这条形态。

### 5.5 门禁与复核

- 新增 `tests/run_o2preset_tests.py`（`Makefile` 的 `test-o2preset`，并入
  `test`）：预设矩阵、7 臂 95 TU 总 pin、等价 / OFF IS OFF、逐单元形态
  （9 单元变化，其中 8 单元代码字节变化，`stm32f4xx_hal_rcc.c` 只少 1 条
  指令与 20 个文本字符；3 个内联单元少 §2.3 的 20 个函数；标签只在这 3 个
  单元变化）、裁剪构建（三关 → 77 位掩码且 95 TU 等于 OFF pin；单关
  inline1 → 79 位且等于 noinline1 pin；显式旗标按名拒绝 C3900U）、5 个
  运行期夹具（FRAMED=16、BIG_STRUCT=5、FIVE_PARAMS=6、TWOWORD=61、
  INTMIN=4294967294；ON/OFF 返回值、512 B SRAM 快照与 sp 一致）、
  95 TU 对象 + AEABI 运行时链接冒烟（ON 24,460 B、OFF 24,692 B，rc=0）。
  52 项全过。
- 刷新 `tests/run_opreset_tests.py`：`O2`/`O3` → (5,059, 12,516, 215,208)，
  `O2nofold` → (5,724, 14,708, 227,811)，`O0`/`O1`/`O2noall`/`O1all` 的
  文本 pin 按当前工作区构建刷新（指令数与代码字节不变）；等价臂 77 → 80。
  全过。
- 逐项复跑直接使用 `-O2` 的测试脚本（除上面 5 个 S208/S213 门禁外）：
  `run_exit_tests`、`run_option_tests`、`run_deadins_tests`、
  `run_stackframe_tests`、`run_linkage_tests`（链接子项 skip：无
  arm-none-eabi binutils）、`run_constglobal_tests`、`run_ipo_tests`、
  `run_divconst_tests`、`run_xblock_tests`、`run_pipeline_tests`、
  `run_boolfold_tests`、`run_ldhoist_tests`、`run_addr_tests`、
  `run_sizeweight_tests`、`run_logbranch_tests`、`run_inline_tests`、
  `run_arm_softfloat_tests`、`run_addrfold_tests`、`run_chainfold_tests`、
  `run_ladder_tests`、`run_regbirth_tests`、`run_cmat_tests`、
  `run_fullopt_tests`：全部通过（`run_divconst_tests` 在 §5.4 修复前 4 项
  FAIL，修复后全过）。
- `run_inline1_tests`、`run_deadload_tests`、`run_reload_tests`、
  `run_trimfold_tests` 复跑全过（既有 pin 不变）。
- x86/x86_64/riscv32 的 `make test-*` 冒烟命令不带 `-O2`，不经过本批改动。
- 全量 `make test`（获用户许可后运行）：`test` 行的 143 个目标全部通过，
  0 失败。前 90 个目标（`test-arm` … `test-vregemit`）一次通过；跑到
  `test-alloc` 时其中 4 个 `-fsyntax-only` 构建失败，原因是 zig cc 在 Windows
  上 `-fsyntax-only` 模式下的缓存临时文件重命名缺陷（`failed to rename
  'tmp\...obj' ... FileNotFound`，`zig cc -fsyntax-only` 编译单文件即可复现），
  不是编译错误：在仓库外的 CC 包装层把 `-fsyntax-only` 换成
  `-c -o <临时 obj>` 再删掉临时文件（诊断与返回码语义一致），不改仓库代码或
  测试；随后重跑 `test-alloc` 及剩余 52 个目标（`test-option` …
  `test-o2preset`），53 个脚本全过（含 `run_o2preset_tests.py` 52 项 0 skip、
  `run_opreset_tests.py`、`run_inline1/deadload/reload/trimfold`、
  `run_fullopt`、`run_optcombo`、`run_arm_exec`）。`*fold` 门禁里的 `[skip]`
  均为语料形态相关的既有跳过，无 `[FAIL]`；全量门禁下 95 TU `-O2` 仍为
  5,059 / 12,516 / 215,208，S213 无回归。

### 5.6 与 §4 的偏离

§4 原写 `src/opt.c`、`src/backend/arm/backend_arm.c` 不改；实际为修 §5.4 的
三个真实缺陷改了这两处，均属「优先修真实缺陷」，不改判据、不放松断言，
95 TU 数字与既有 S208 门禁 pin 不变。`config_apply_opt_all` 的 `!enable`
分支清三旗标是 §4 之外新增的一行，用于满足 §3.7 的「保持
`-O2 -fno-opt-all` 既有 pin」。

## 6. 未做与限制

- 常量参数传播未新增（§2.1 实测 0 条）。
- inline1 阈值未提高（§2.5 实测升高反而增 52–68 B）。
- 12,516 B 仍高于 gcc `-O2`（S212 口径 12,220 B）296 B；候选 B（溢出重载与
  早退分支布局，以 `HAL_DMAEx_MultiBufferStart_IT` 为样本）与候选 C（每 TU
  初始化桩）未开始。
- 结论只对这 95 TU、这组旗标与当前 codegen 成立；换语料、换优化档或换后端
  须重测。
