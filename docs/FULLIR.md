# S169：S8b 值形态 IR 全量覆盖（`-fopt-fullir`）——Best 15 臂 **6,715（−222，−3.20%）**，过 200 门槛；仍未追上 armcc（差 1,090 条）

**结论**：S168 的 `-fopt-vregir` 已让值形态三地址 RMIR 覆盖了大部分函数，但还有一整类函数
被 `rme_eligible` 整函数拒绝、落回栈机：**中断处理函数（`is_irq`）**、**间接调用（`BLX r12`）**
和**含 64 位值的函数**。本轮 `-fopt-fullir` 把这三类补进同一条 RMIR + 全局线性扫描分配器
（`rme_alloc`）链路：IRQ 函数按 `EXC_RETURN` 路径放行，间接调用把 callee 作为 `args[0]`
（停 r12、Thumb 位置 1、`BLX r12`），64 位值用**两个 32 位 vreg 对（lo,hi）**表示，不新增
RMIR opcode。

在 95 TU / Best 15 臂的 6,937 条基线上，`-fopt-fullir` 单独 **6,715 条 / 269,958 字节，
净省 222 条（−3.20%）**，**首次在 Best 15 口径上以 222 条超过 200 门槛**（推荐管线 12 旗标
口径 7,172 → 6,971，−201，同样过线）；与 `vregir+3addr+keep+coal2+immreuse` 叠加到
**6,443 条（−234）**。但**仍未追上 armcc `-O2`**：全 8 开关 6,443 / 5,625 = **1.145×**，
还多 **818 条**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| `-fopt-fullir`（Best 15 臂） | **6,715** 条 / 269,958 字节 |
| **净收益（Best 15 臂）** | **−222 条（−3.20%），−6,912 字节** |
| 变化单元（vs 基线） | **9 / 95**（其余 86 单元逐字节一致），增长单元 0 |
| `vregir + 3addr + keep + coal2 + immreuse`（不含 fullir） | 6,677 条 / 271,741 字节 |
| 上者 + `-fopt-fullir` | **6,443** 条 / 264,528 字节（−234） |
| 12 旗标推荐管线 | 7,172 → **6,971**（−201，−2.80%）；再叠 `-fopt-vregir` 7,000 → **6,781**（−219） |
| 与 armcc `-O2`（5,625 条）比 | Best 15 单开关 1.194×；全 8 开关 **6,443 = 1.145×**；推荐管线 6,971 = 1.239× |
| 距 armcc 还差 | 全 8 开关仍多 **818 条（+14.5%）** |
| 差分执行对照 | 5 个触发夹具 285→269 / 219→200 / 87→82 / 87→85 / 59→58 + 1 个拒绝夹具逐字节同；返回值、512 字节 SRAM 快照、sp 一致 |
| 默认 | **关**（`-fopt-fullir` opt-in，`ARKCC_FEATURE_OPT_FULLIR` 可整块裁掉；Best 15 口径 −222 过 200 门槛，推荐管线也 −201 过线，按规则可计入推荐管线候选；开关本身仍默认 0） |

## 1. 这条 pass 做什么

`-fopt-fullir` 不引入新的中间形式：它仍然把 IR 编成值形态三地址 RMIR，再由 S168 之前的
全局线性扫描分配器（`rme_alloc`）分配。它做的是**把此前被拒绝的三类函数放行，并给 64 位值
补上 pair vreg 表示**。全部行为由 `g_config.enable_opt_fullir` 门控，关时逐字节不变。

1. **中断处理函数（`is_irq`）放行**：`rme_eligible` 的 `f->is_irq && !fullir` 拒绝改由开关
   放行。M-profile 的每次返回都走 lr 里的 `EXC_RETURN`，两条尾声（叶函数 `BX lr`、非叶
   `POP {..., pc}`）都跳这条路径；序言的 lr 保存/恢复无副作用（`docs/FULLIR.md` 门禁夹具
   `irq_body` 59→58 验证返回值与 SRAM 快照一致）。
2. **间接调用放行**：`RM_CALL` 的 `name[0]=='?'` 表示间接调用，callee 作为 `args[0]`、
   实参从 `args[1]` 起，先停 r12、置 Thumb 位、`BLX r12`；**void 间接调用**后面 irgen 会发
   `IR_POP`，所以值形态也保留一个字的返回值占位，与栈机一致。
3. **64 位值 = 两个 32 位 vreg 对（lo,hi）**：
   - **64 位参数（`IR_GETARG` width 8）**：`rm_getarg_aren` 按 `param_types` 重算 AAPCS
     寄存器配对（`aapcs_assign` 得 map/soff，8 字节参数对齐偶数寄存器，ncrn 奇数则 +1；
     `aux` 低 8 位是 word-slot key，**不能直接用 arg_idx**），发两条 `RM_PARAM` 并压两字。
     实测 `HAL_FLASH_Program` 的 `Data`（uint64）从 `address` 占 r0 后对齐到 r2:r3。
   - **64 位栈槽（`IR_PUSH_VAR` / `IR_STORE` width 8）**：压/清一对槽；`IR_STORE` w8 整对
     拒绝（本轮目标函数不需要 w8 写回）。
   - **64 位调用实参（`IR_CALL`）**：`rm_call_words` 按 `aux` 的 argmask 位累加 2/1 字
     （拒绝 float/double 位与 `aux2 != 0`），`rm_call_home` 给出字→物理寄存器的 home 表
     （含偶数对齐），超过 r3 的调用拒绝。
   - **常量 64 位右移（`IR_64BINARY` SHR）**：仅当移位量可由 `rm_const_eval` 求出（穿透
     `RM_MOVI`/单目/双目纯 ALU，深度上限 12）且 `bh==0 && 0<=ksh<=63` 时分解为 32 位
     vreg 对序列：`k=0` 无指令；`k=32` 特化为 `lo=ahi`、`hi=0` 或 `ASR #31`；`1..31` 为
     `(alo LSR k)|(ahi LSL 32-k)` 与 `ahi SHR`；`33..63` 为 `ahi SHR(s)` 与 `0/ASR #31`。
     无符号移位用 `LSR`、有符号用 `rm_ashr32`（算术右移）。
   - `IR_CDECL64` 在 fullir 下为 no-op；`IR_64BINARY` 从原先的 `RM_R_64` 拒绝组移出。
4. **容量按需放大**：`ark_rmemit_function` 容量乘数 `code_count * (fullir ? 8 : 3) + 16 +
   plan.nstores`；`ark_rmir_census` 同理 `(fullir ? 8 : 2)`（也是门控的）。

## 2. 合法性与边界

- **只在值形态路径**：仍走 `rme_*` → `rme_alloc` → `rme_emit`；`RM_CALL` 实参字数在
  fullir 下限制为 `nargs <= 8` 且必须能由 `rm_call_home` 放进 r0–r3。
- **64 位边界（本轮明确不做的）**：`IR_64BINARY` 只支持常量 `SHR`；不支持 ADD/SUB/MUL/DIV/MOD/
  BAND/BOR/BXOR；不支持 64 位返回值（`ret_type` LLONG 仍在 `rme_eligible` 拒绝）；不支持
  float/double；`IR_STORE` w8 仍拒绝；`IR_PUSH_VAR`/`IR_GETARG` 只支持 width 8（w>8 仍拒绝）；
  混合参数寄存器场景由 `rm_call_words`/`rm_call_home` 拒绝（超 4 字）。
- **间接调用**：callee 停 r12，Thumb 位 or 1；间接 void 调用保持一字栈占位。
- **保守放弃**：`rme_eligible` 任一检查失败或 RMIR 构建失败返回拒绝，调用方照旧落回栈机。
- **OFF IS OFF**：所有新行为、包括容量乘数与 `sse_const_alu` 的 signed SHR 修正，都在
  `enable_opt_fullir` 为真时启用；默认关时 95 TU 与 HEAD 逐字节相同。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_fullir;`（`-fopt-fullir`） |
| `src/config.c` | 默认 `0`；解析 `-fopt-fullir` / `-fopt-fullir=0/1` / `-fno-opt-fullir`（短名 `fullir`）；`ark_log` 打出 `opt_fullir=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_FULLIR`：`STM32_MIN` 档或 `SSA_EMIT` 被裁时 0，否则 1 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-fullir is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | 新增 `rm_call_words`、`rm_call_home`、`rm_ashr32`、`rm_const_eval`、`rm_getarg_aren`；`rm_plan_step` 加 `ncode` 处理 64 位压栈/存储/残数/调用；`ark_rmir_slot_ok` w8 分支；`ark_rmir_build` 的 w8 构建、间接调用展平、`IR_64BINARY` 常量 SHR 分解；`rme_eligible` 放行 IRQ/LLONG 参数/间接调用；`rme_arghint` 与 `RM_CALL` 发射按 home 表落寄存器；`sse_const_alu` signed SHR；容量乘数 8× |
| `Makefile` | `test-fullir` 目标；已挂进 `test:` 聚合 |
| `tests/run_fullir_tests.py` | 门禁 5 组检查（OFF IS OFF / 钉数 / 9 单元逐单元 / 函数集合 / 5 触发 + 1 拒绝夹具差分执行 / 裁剪构建 C3900U） |

辅助函数：`rm_call_words`、`rm_call_home`、`rm_ashr32`、`rm_const_eval`、`rm_getarg_aren`。

## 4. 实测

### 4.1 Best 15 臂逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `main.c` | 88 | 88 | 0（文本变） |
| `stm32f4xx_hal_cortex.c` | 390 | 385 | 5 |
| `stm32f4xx_hal_dma.c` | 1015 | 932 | 83 |
| `stm32f4xx_hal_exti.c` | 270 | 261 | 9 |
| `stm32f4xx_hal_flash.c` | 518 | 424 | 94 |
| `stm32f4xx_hal_gpio.c` | 457 | 444 | 13 |
| `stm32f4xx_hal_pwr.c` | 185 | 180 | 5 |
| `stm32f4xx_hal_rcc.c` | 943 | 938 | 5 |
| `stm32f4xx_it.c` | 19 | 11 | 8 |
| **合计** | **6,937** | **6,715** | **222** |

9 个单元变化，无单元增长，其余 86 单元逐字节相同。

64 位函数收益（`stm32f4xx_hal_flash.c`）：

| 函数 | Best 15 off | Best 15 + fullir | vregir 组合 off | vregir 组合 + fullir |
|---|---:|---:|---:|---:|
| `HAL_FLASH_Program` | 66 | **53** | 58 | **50** |
| `HAL_FLASH_Program_IT` | 51 | **39** | 45 | **39** |
| `FLASH_Program_DoubleWord` | 44 | **17** | 44 | **17** |

三个函数均 `rmemit taken`（`HAL_FLASH_Program` rmir=77、IT rmir=51、DoubleWord rmir=35），
反汇编核对 `FLASH_Program_DoubleWord` 17 条：`STR r2,[r4]`、`ISB SY`、`STR r5,[r4,#4]`，
返回正确；`HAL_FLASH_Program` 调 DoubleWord 用 `MOV r0,r5; MOV r2,r6; MOV r3,r7`（r1 空出
偶数对齐），Byte/HalfWord/Word 的 `UXTB/UXTH/MOV` 正确。

### 4.2 组合臂与推荐管线

| 臂 | 指令 | 相对上一行 |
|---|---:|---:|
| Best 15 臂 | 6,937 | — |
| + `-fopt-fullir` | **6,715** | **−222** |
| Best 15 + `vregir 3addr keep coal2 immreuse` | 6,677 | — |
| 上者 + `-fopt-fullir` | **6,443** | **−234** |
| 12 旗标推荐管线 | 7,172 | — |
| + `-fopt-fullir` | 6,971 | −201 |
| + `-fopt-fullir -fopt-vregir` | 6,781 | −219 |

Best 15 口径 −222、推荐管线口径 −201，均过 200 门槛，按规则可计入推荐管线候选；
开关默认仍为 0（OFF IS OFF 不改基线）。

### 4.3 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时一致：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `shr64` | 64 位常量右移 `v>>7`、`v>>32`、`v>>9` + 64 位加 | 285 | 269 | 一致 |
| `u64call` | 64 位参数调用（`take(int, u64)` 对齐到 r2:r3） | 219 | 200 | 一致 |
| `indirect2` | 函数指针调用（2 实参） | 87 | 82 | 一致 |
| `indirect_void` | void 间接调用 | 87 | 85 | 一致 |
| `irq_body` | `SysTick_Handler` 中断处理函数 | 59 | 58 | 一致 |
| `plain`（拒绝） | 普通两参函数，无候选 | 38 | 38 | 逐字节相同 |

注：`shr64`/`u64call` 在夹具内定义了 `__aeabi_llsl`/`__aeabi_llsr` 的 32 位实现（off 臂栈机
会调用它们，on 臂把常量移位内联）。

### 4.4 开关语义

- `OFF IS OFF`：Best 15 臂不带 flag 与带 `-fno-opt-fullir` 的 95 单元全部逐字节相同，仍为
  6,937 条 / 276,870 字节。
- 裁剪构建（`-DARKCC_FEATURE_OPT_FULLIR=0`）：`-fopt-fullir` 报 `C3900U` 按名拒绝；不带 flag
  时产物与完整构建逐字节相同。

## 5. 为什么还追不上 armcc

1. **S8b 全量重写已经兑现了大头，剩余是结构线**：S164–S169 把值保留、拷贝合并、重复立即数、
   三地址编号、虚拟寄存器提升、64 位/IRQ/间接调用覆盖合计从 6,937 推到 6,443，但仍比 armcc
   多 818 条（+14.5%）。
2. **64 位覆盖只做了常量 SHR**：其它 64 位运算（加/减/乘/位运算、64 位返回值、非对齐、浮动）
   仍整函数落栈机；先把常量 SHR 打通已带来 flash 三函数 66→50 / 51→39 / 44→17。
3. **典型函数级热点在结构**：`HAL_DMAEx_MultiBufferStart_IT`、`HAL_DMA_IRQHandler`、
   `HAL_RCC_OscConfig` 等头部差距来自「单次物化即可折叠」以外的共享/重装，需继续结构线
   （mem2reg 级局部变量、跨调用全局基址常驻、常量池重装等）。

## 6. 复现

```bash
# Best 15 臂：基线 / fullir / vregir 组合
python -X utf8 D:/AItools/tmp/s163/arm.py s169_base
python -X utf8 D:/AItools/tmp/s163/arm.py s169_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s163/arm.py s169_f7full -fopt-vregir -fopt-3addr -fopt-keep -fopt-coal2 -fopt-immreuse -fopt-fullir
# 12 旗标推荐管线
python -X utf8 D:/AItools/tmp/s167/m12.py s169_rec12_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s167/m12.py s169_rec12_vfull -fopt-vregir -fopt-fullir
# 门禁
make test-fullir
```

## 7. 结论

- S8b 值形态 IR 的最后一类函数（IRQ、间接调用、64 位 pair vreg）已由 `-fopt-fullir` 打通：
  Best 15 臂 **6,715（−222，−3.20%，过 200 门槛）**；推荐管线 **7,172 → 6,971（−201）**；
  与 `vregir+3addr+keep+coal2+immreuse` 叠加到 **6,443（−234）**。
- **仍未超过 armcc**：全 8 开关 6,443 / 5,625 = **1.145×**，还多 **818 条**；推荐管线
  6,971 / 5,625 = **1.239×**。
- `OFF IS OFF` 逐字节成立，裁剪构建按名拒绝（C3900U），门禁 `test-fullir` 全绿。
