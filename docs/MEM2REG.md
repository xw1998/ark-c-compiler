# S170：mem2reg 级局部变量（`-fopt-mem2reg`）——Best 15 + fullir 臂 **6,603（−112，−1.67%）**，低于 200 门槛、默认关（opt-in）；仍未追上 armcc

**结论**：S167–S169 的值形态 IR 重写已经把大部分函数放进 RMIR + 全局分配器，但还有两类
普通 C 局部变量被挡在门外：**地址未取的 `volatile` 局部变量**，以及 **负槽号操作数**
（`rme_slotize` 改名前，操作数上是即将被重命名的旧槽号，形状检查会因此把整个函数拒回栈机）。
本轮 `-fopt-mem2reg` 只做这两件事：把非取址 volatile 局部槽提升到寄存器，并让 `rme_slotize`
在 `rme_eligible` 之前运行。Best 15 + fullir 口径 **6,715 → 6,603 条（−112，−1.67%）**、
字节 **269,958 → 266,933（−3,025）**；收益 **112 < 200 门槛**，按规则默认关、opt-in，不进入
推荐管线。与 `vregir+3addr+keep+coal2+immreuse+fullir` 叠加后最好一臂 **6,443 → 6,340**
（−103），但**仍未追上 armcc `-O2`（5,625 条）**：6,340 / 5,625 = **1.127×**，还多 **715 条**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| Best 15 + `-fopt-fullir`（off 基线） | **6,715** 条 / 269,958 字节 |
| 上者 + `-fopt-mem2reg` | **6,603** 条 / 266,933 字节 |
| **净收益（Best 15 + fullir 臂）** | **−112 条（−1.67%），−3,025 字节** |
| `-fopt-mem2reg` 单独（Best 15 臂） | 6,937 → **6,866**（−71） |
| 12 旗标推荐管线 + fullir | 6,971 → **6,895**（−76） |
| 最佳组合 `vregir+3addr+keep+coal2+immreuse+fullir` | 6,443 → **6,340**（−103） |
| 变化单元（Best 15 + fullir off→on） | **10 / 95**（其余 85 单元逐字节一致），增长单元 0 |
| rmemit 覆盖 | **211 / 212** 函数进入值形态（仅 `HAL_RCC_GetSysClockFreq` 因 64 位被拒） |
| 与 armcc `-O2`（5,625 条）比 | Best 15+fullir+mem2reg 1.174×；推荐管线 1.226×；最佳组合 **1.127×** |
| 距 armcc 还差 | 最佳组合仍多 **715 条（+12.7%）** |
| 差分执行对照 | 4 个触发夹具 70→59 / 83→82 / 72→68 / 118→115 + 1 个拒绝夹具逐字节同；返回值、512 字节 SRAM 快照、sp 一致 |
| 默认 | **关**（`-fopt-mem2reg` opt-in，`ARKCC_FEATURE_OPT_MEM2REG` 可整块裁掉；收益 112 未过 200 门槛） |

## 1. 这条 pass 做什么

`-fopt-mem2reg` 不引入新 IR 形式，只放宽值形态路径的两处准入，全部行为由
`g_config.enable_opt_mem2reg` 门控，关时逐字节不变。

1. **非取址 `volatile` 局部槽提升**：
   - `ark_rmir_slot_ok` 的 `IR_AUX_VOLATILE` 拒绝改为仅在开关关闭时生效（`COMPLEX` / `SLOT64`
     照旧拒绝）；
   - `rm_plan_step` 的 `IR_PUSH_VAR` 与 `IR_STORE` 上的 `IR_AUX_VOLATILE` 守卫同理，仅在开关
     关闭时拒绝。
   - 语义边界：局部 volatile 对象的地址没有取，外部代码/硬件看不到它，提升到寄存器合法；
     但其余 pass（`rme_dce` 等）可以删除对它的死写（本来它就是局部对象）。**外设 volatile
     读不在此列**：`IR_LOAD_IDX` 带 `IR_AUX_VOLATILE` 的访存（如 `HAL_PWR_EnableBkUpAccess`
     里的 `LDR r12,[r0]`）仍原样保留；volatile 全局仍在内存里。
2. **`rme_slotize` 提前到 `rme_eligible` 之前**：开关打开时，`ark_rmemit_function` 的 valform
   分支与 else 分支都先 `rme_slotize` 再 `rme_eligible`（开关关闭保持原顺序）。此前负槽号
   操作数（`slotize` 即将改名的快照）会被 `call_argneg` / `store_srcneg` / `idx_srcneg`
   等形状检查误拒整函数；先改名后，这些函数得以进入值形态。`slotize` 改不掉的负槽号仍留在
   negatives 里，照旧被 `rme_eligible` 拒绝。

## 2. 合法性与边界

- **只在值形态路径**：仍走 `rme_*` → `rme_alloc` → `rme_emit`；拒绝时调用方照旧落回栈机。
- **地址被取的局部对象不提升**：`ARKCC_RMIR_SLOTDBG` 普查只剩 8 个 `addr-taken` 槽
  （`SystemClock_Config` s0/s1/s12/s13、`MX_GPIO_Init` s0/s1、`HAL_RCC_MCOConfig` s6/s7，
  局部 struct 传指针），需要 SROA / copy-in-out，不在本轮范围。
- **64 位局部仍被拒**：`HAL_RCC_GetSysClockFreq` 的 IR 含 `64BINARY` + `PUSH_VAR pllm` +
  `POP` + `TRUNC 32`，被 `rme_eligible` 以 64-bit 拒绝（rmemit 212→211 的唯一缺口）。
- **w==4 符号性混合放宽已试并回滚（负结果）**：原理上 w==4 的符号性是空约束，但放开后
  `HAL_GPIO_Init` / `HAL_GPIO_DeInit` 的值形态变差、`bot2` 回退到栈机，整体反而比只做 volatile
  多约 40 条（Best 15 + fullir：vol+reorder 6,603 vs 再加 signedness 6,643），因此代码中
  不含该放宽，符号性检查保持原样。
- **OFF IS OFF**：开关默认 0；Best 15 与 Best 15+fullir 两口径不带 flag 与带
  `-fno-opt-mem2reg` 的 95 单元全部逐字节一致。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_mem2reg;`（`-fopt-mem2reg`） |
| `src/config.c` | 默认 `0`；解析 `-fopt-mem2reg` / `-fopt-mem2reg=0/1` / `-fno-opt-mem2reg`（短名 `mem2reg`）；`ark_log` 打出 `opt_mem2reg=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_MEM2REG`：`STM32_MIN` 档或 `SSA_EMIT` 被裁时 0，否则 1 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-mem2reg is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `ark_rmir_slot_ok` 的 `IR_AUX_VOLATILE` 门控；`rm_plan_step` 的 `IR_PUSH_VAR`/`IR_STORE` 门控；`ark_rmemit_function` 两分支按开关调整 `rme_slotize`/`rme_eligible` 顺序 |
| `Makefile` | `test-mem2reg` 目标；已挂进 `test:` 聚合 |
| `tests/run_mem2reg_tests.py` | 门禁 5 组检查（OFF IS OFF 两口径 / 钉数 / 10 单元逐单元 / 函数集合 / 4 触发 + 1 拒绝夹具差分执行 / 裁剪构建 C3900U） |

## 4. 实测

### 4.1 Best 15 + fullir 臂逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `gpio.c` | 45 | 36 | 9 |
| `main.c` | 88 | 77 | 11 |
| `stm32f4xx_hal_dma.c` | 932 | 931 | 1 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 467 | 3 |
| `stm32f4xx_hal_gpio.c` | 444 | 423 | 21 |
| `stm32f4xx_hal_msp.c` | 22 | 11 | 11 |
| `stm32f4xx_hal_pwr.c` | 180 | 172 | 8 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 143 | 18 |
| `stm32f4xx_hal_rcc.c` | 938 | 920 | 18 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 411 | 12 |
| **合计（95 TU）** | **6,715** | **6,603** | **112** |

10 个单元变化，无单元增长，其余 85 单元逐字节相同；变化单元函数集合不变。

### 4.2 组合臂与推荐管线

| 臂 | 指令 | 相对上一行 |
|---|---:|---:|
| Best 15 臂 | 6,937 | — |
| + `-fopt-mem2reg` | **6,866** | **−71** |
| Best 15 + `-fopt-fullir` | 6,715 | — |
| + `-fopt-mem2reg` | **6,603** | **−112** |
| 12 旗标推荐管线 + `-fopt-fullir` | 6,971 | — |
| + `-fopt-mem2reg` | **6,895** | **−76** |
| `vregir+3addr+keep+coal2+immreuse+fullir` | 6,443 | — |
| + `-fopt-mem2reg` | **6,340** | **−103** |

所有口径收益都在 71–112 条，**低于 200 门槛** → 默认关（opt-in），不进入推荐管线。

### 4.3 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时一致：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `vol_local` | 非取址 `volatile u32 t` 局部 | 70 | 59 | 一致 |
| `idx_a` | 索引源负槽号（`idx_srcneg`） | 83 | 82 | 一致 |
| `call_b` | 存入值负槽号（`store_srcneg`） | 72 | 68 | 一致 |
| `call_arg` | 调用实参负槽号（`call_argneg`） | 118 | 115 | 一致 |
| `addr_taken`（拒绝） | 地址被取的局部 struct | 64 | 64 | 逐字节相同 |

### 4.4 开关语义

- `OFF IS OFF`：Best 15 臂（6,937 / 276,870）与 Best 15 + fullir 臂（6,715 / 269,958）
  不带 flag 与带 `-fno-opt-mem2reg` 的 95 单元全部逐字节相同。
- 裁剪构建（`-DARKCC_FEATURE_OPT_MEM2REG=0`）：`-fopt-mem2reg` 报 `C3900U` 按名拒绝；不带
  flag 时产物与完整构建逐字节相同。

## 5. 为什么还追不上 armcc

1. **mem2reg 级的局部变量收益只有 112 条**：90% 以上的函数早已由 S167–S169 的值形态 IR
   进入寄存器分配，剩下没提升的只有非取址 volatile 槽和少量负槽号操作数，量不够大。
2. **剩余缺口在结构线**：地址被取的局部对象（8 个槽）、`HAL_RCC_GetSysClockFreq` 的 64 位
   局部、跨调用全局基址常驻、常量池重装与最热函数 `HAL_DMAEx_MultiBufferStart_IT`、
   `HAL_RCC_OscConfig`、`HAL_DMA_IRQHandler` 的 MOV/LOAD 形态，需要下一轮结构优化。
3. **best arm 仍多 715 条（+12.7%）**：6,340 / 5,625 = 1.127×，超过 armcc 还需要更大的结构
   改动，不是单个 mem2reg 级 pass 能补齐的。

## 6. 复现

```bash
# Best 15 臂：基线 / fullir / fullir + mem2reg
python -X utf8 D:/AItools/tmp/s163/arm.py s170_base
python -X utf8 D:/AItools/tmp/s163/arm.py s170_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s163/arm.py s170_fullmem -fopt-fullir -fopt-mem2reg
# 12 旗标推荐管线
python -X utf8 D:/AItools/tmp/s167/m12.py s170_rec12_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s167/m12.py s170_rec12_fullmem -fopt-fullir -fopt-mem2reg
# 门禁
make test-mem2reg
```

## 7. 结论

- `-fopt-mem2reg` 完成 mem2reg 级局部变量：非取址 volatile 局部槽提升 + `rme_slotize`
  先于 `rme_eligible`；Best 15 + fullir 臂 **6,715 → 6,603（−112，−1.67%）**，字节
  **269,958 → 266,933（−3,025）**。
- 收益 112 < 200 门槛 → **默认关（opt-in）**；`OFF IS OFF` 逐字节成立，裁剪构建按名拒绝
  （C3900U），门禁 `test-mem2reg` 全绿。
- **仍未超过 armcc**：最佳组合 6,340 / 5,625 = **1.127×**，还多 **715 条（+12.7%）**；
  Best 15 + fullir + mem2reg 1.174×，推荐管线 1.226×。
