# S171：跨调用全局基址常驻（`-fopt-basekeep`）——Best 15 + fullir + mem2reg 臂 **6,491（−112，−1.70%）**，Best 15 臂 **6,847（−90，−1.30%）**，低于 200 门槛、默认关（opt-in）；仍未追上 armcc

**结论**：值形态 IR 里同一宽常量 / 全局地址 / 函数地址 / 字符串地址会在每个调用或每个
基本块各物化一次（`LDR rX, .Llit`、`MOVW/MOVT` 对或共享地址的逐点重建）。本轮
`-fopt-basekeep` 在值形态 IR 上按 key 给这些定义分组，取回本最大的若干组，给每组分配一个
分配器**完全空闲**的 callee-saved 池寄存器（r4–r11），把组内定义指令改成 NOP，并在 prologue
的 `PUSH` 之后物化一次，使常量跨函数内所有 `BL` 调用常驻。Best 15 臂 **6,937 → 6,847 条
（−90，−1.30%）**、字节 **276,870 → 275,590（−1,280）**；Best 15 + fullir + mem2reg 臂
**6,603 → 6,491 条（−112，−1.70%）**、字节 **266,933 → 265,241（−1,692）**；12 旗标推荐管线
**7,172 → 7,119（−53）**；最佳组合（`vregir+3addr+keep+coal2+immreuse+fullir+mem2reg`）
**6,340 → 6,340（0，逐字节一致）**。收益 **112 < 200 门槛**，按规则默认关、opt-in；**仍未追上
armcc `-O2`（5,625 条）**：Best 15 + fullir + mem2reg 为 1.154×，最佳组合 **6,340 / 5,625 =
1.127×，还多 715 条**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| Best 15 + `-fopt-basekeep` | **6,847** 条 / 275,590 字节（−90，−1,280 字节） |
| Best 15 + fullir + mem2reg（off） | **6,603** 条 / 266,933 字节 |
| 上者 + `-fopt-basekeep` | **6,491** 条 / 265,241 字节（−112，−1,692 字节） |
| 12 旗标推荐管线 | 7,172 → **7,119**（−53，−745 字节） |
| 最佳组合（stack） | 6,340 → **6,340**（0，逐字节一致） |
| **最大净收益** | **−112 条（−1.70%），−1,692 字节** |
| 变化单元 | Best 15：11 / 95；fullir+mem2reg：12 / 95；推荐管线：10 / 95；stack：0 |
| 增长单元 | **0**（所有臂） |
| 与 armcc `-O2`（5,625 条）比 | Best 15+basekeep 1.217×；fullir+mem2reg+basekeep 1.154×；最佳组合 **1.127×** |
| 距 armcc 还差 | 最佳组合仍多 **715 条（+12.7%）** |
| 差分执行对照 | 2 个触发夹具 175→162、187→166 + 1 个单次使用夹具逐字节同；返回值、512 字节 SRAM 快照、sp 一致 |
| 默认 | **关**（`-fopt-basekeep` opt-in，`ARKCC_FEATURE_OPT_BASEKEEP` 可整块裁掉；收益 112 未过 200 门槛） |

## 1. 这条 pass 做什么

`-fopt-basekeep` 位于值形态 RMIR 发射前的 `ark_rmemit_function` 中（`gbase` 决策之后、
emission 之前），只在 `g_config.enable_opt_basekeep` 打开时调用 `rme_basekeep_pass`：

1. **触发条件**：函数非叶（`!F->leaf`）且含至少一条 `RM_CALL`；只有跨调用常驻才值得占用
   callee-saved 寄存器。
2. **候选定义**：单定义（`multi[v] == 0`）、未被 `skip[d]` 跳过、`defpos/lastuse` 有效的
   vreg，定义指令为：
   - `RM_MOVI` 且立即数是宽常量（不能编码为 Thumb 修改立即数、`> 0xFFFF`）；
   - `RM_LEASYMBOL`（全局地址）、`RM_LEAFUNC`（函数地址）、`RM_LEASTR`（字符串地址）。
3. **分组与按键**：同一 key 的多个 vreg 合为一组——`RM_LEASYMBOL`/`RM_LEAFUNC` 按符号名
   `strcmp`，`RM_LEASTR`/`RM_MOVI` 按值比较。值形态在调用/分支两侧各有一份定义时，它们本来
   各自付一次物化，合并成一次常驻才能省下重复项。
4. **成本模型**：设 `mat` 为一条定义物化成本（`litpool` 打开时宽 `MOVI` 与 `LEASYMBOL` 为 1，
   `LEAFUNC`/`LEASTR` 为 1；`litpool` 关闭时宽 `MOVI`/`LEASYMBOL` 为 2）。旧成本：
   - `F->reg[v] >= 0`（已在寄存器）：`mat`；
   - `F->spill[v] == -2 && F->rmop[v]`（逐点重建的地址）：`uc[v] * mat`；
   - `F->spill[v] >= 0`（溢出槽）：`mat + 1 + uc[v]`。
   新成本 `mat + add`，`add` 累加该组所有 v 的**受限使用** `cc[v]`：作为 `RM_CALL` 参数
   （`args[]`）或 `RM_RET` 返回值时仍需一条 `MOV` 从常驻寄存器搬到 r0–r3。只有
   `oldsum > mat + add` 的组才可能入选；按 `oldsum - mat - add` 降序贪心取槽。
5. **寄存器分配**：只选 `F->pool[j] > 3 && !(used & (1 << j))` 的空闲槽（r4–r11 中
   `rme_used_mask` 与 `g_gb_slot` 都没占用的寄存器），**不驱逐任何已有值**。prologue 在
   `rme_prologue`（PUSH）之后、gbase 物化之后逐组 `rme_bk_emit` 一次；函数收尾的 PUSH/POP
   保存列表按 `rme_used_mask` + `g_gb_slot` 自动加宽（`rme_used_mask_gb`）。
6. **改写**：选中组内每个 v 的 `F.reg[v] = slot`、`F.spill[v] = -1`，定义指令置 `RM_NOP`
   并清空操作数；后续发射直接使用常驻寄存器。
7. **上限**：最多 16 组（`g_bk_items[16]`）；槽位不足或增益降为 `<= 0` 时停止。

与 S141 `-fopt-gbase` 的区别：gbase 只常驻一个数据窗口基址并把窗口内全局访存折成
`[base, #off]`；basekeep 是值形态通用化，可同时常驻多个任意宽常量/地址，不改访存形态，
只把重复的物化定义合并为 prologue 一次。

## 2. 合法性与边界

- **只在值形态路径**：仍走 `rme_*` → `rme_alloc` → `rme_emit`；关开关时函数完全不调用该
  pass，输出逐字节不变。
- **不驱逐已有值**：没有空闲 callee-saved 池寄存器时整组放弃，不会让分配器回退或增加溢出。
- **单定义组**：同一 v 被重复定义（多定义合并）不进入候选，避免改写非支配定义。
- **调用/返回受限使用计入成本**：`cc[v]` 对调用实参与返回值计一条 `MOV`，消除了 main.c
  早先的 +1 假增益。
- **`cp_parse` 长寄存器列表截断修复（受限范围）**：实现过程中发现既有 `cp_ins` 的
  `char op[4][40]` 操作数缓冲会截断 10 寄存器 PUSH/POP 列表（`{r4,...,r12,pc}` 共 47 字符），
  丢掉 `pc` 后 `lv_ends_block` 误判非返回，live pass 会删掉早退路径的 `MOV r0,#1`（在
  `HAL_RCC_OscConfig` 上复现）。本轮把缓冲扩大到 `op[4][96]`，但 `cp_parse` 的操作数窗口
  只在 `enable_opt_basekeep && g_bk_longlist` 时放宽到 95；`g_bk_longlist` 是文件级 static，
  每个函数解析前清零、`rme_basekeep_pass` 开头清零、只有实际选中至少一个组时置 1。这样关开关
  与未命中函数的解析与原版逐字节一致，既有 6,937 / 7,172 / 6,340 等 pin 不受影响。
  **该截断是既有潜在误编译，不在本轮全局修复**（全局放宽会使多个既有 pinned 文本变化），
  只在 basekeep 命中的函数上生效；后续应单独评估全局修复。
- **OFF IS OFF**：Best 15 / fullir+mem2reg / 推荐 12 / best-stack 四个臂不带 flag 与带
  `-fno-opt-basekeep` 的 95 单元全部逐字节一致，并分别钉住 6,937 / 6,603 / 7,172 / 6,340。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_basekeep;`（`-fopt-basekeep`） |
| `src/config.c` | 默认 `0`；解析 `-fopt-basekeep` / `-fopt-basekeep=0/1` / `-fno-opt-basekeep`（短名 `basekeep`）；`ark_log` 打出 `opt_basekeep=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_BASEKEEP`：`STM32_MIN` 档或 `SSA_EMIT` 被裁时 0，否则 1 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-basekeep is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `g_bk_items/g_bk_n/g_bk_longlist`；`rme_bk_imm_wide`/`rme_bk_mat`/`rme_bk_same`/`rme_bk_emit`/`rme_basekeep_pass`；`ark_rmemit_function` 在 gbase 后调用 pass、prologue 后逐组物化；`cp_ins` 操作数缓冲 40→96 与 `cp_parse` 条件放宽 |
| `Makefile` | `test-basekeep` 目标；已挂进 `test:` 聚合 |
| `tests/run_basekeep_tests.py` | 门禁 5 组检查（OFF IS OFF 四口径 / 钉数与逐单元 / 函数集合 / 2 触发 + 1 拒绝夹具差分执行 / 裁剪构建 C3900U） |

## 4. 实测

### 4.1 Best 15 臂逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `gpio.c` | 45 | 45 | 0（文本变） |
| `main.c` | 88 | 86 | 2 |
| `stm32f4xx_hal.c` | 218 | 218 | 0（文本变） |
| `stm32f4xx_hal_cortex.c` | 390 | 389 | 1 |
| `stm32f4xx_hal_flash.c` | 518 | 515 | 3 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 465 | 5 |
| `stm32f4xx_hal_pwr.c` | 185 | 183 | 2 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 158 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 899 | 44 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 404 | 19 |
| `stm32f4xx_ll_utils.c` | 363 | 352 | 11 |
| **合计（95 TU）** | **6,937** | **6,847** | **90** |

11 个单元变化，无单元增长，其余 84 单元逐字节相同；变化单元函数集合不变。

### 4.2 组合臂与推荐管线

| 臂 | off | on | 省 | 字节 off → on |
|---|---:|---:|---:|---:|
| Best 15 | 6,937 | **6,847** | −90 | 276,870 → 275,590（−1,280） |
| 12 旗标推荐管线 | 7,172 | **7,119** | −53 | 285,395 → 284,650（−745） |
| Best 15 + fullir + mem2reg | 6,603 | **6,491** | −112 | 266,933 → 265,241（−1,692） |
| 最佳组合（stack） | 6,340 | **6,340** | 0 | 261,705 → 261,705（逐字节一致） |

所有口径收益在 0–112 条，**低于 200 门槛** → 默认关（opt-in），不进入推荐管线。最佳组合
上 basekeep 完全不触发（该配置的 addrkeep/3addr/keep/coal2/immreuse 已吸收这些重复物化）。
Best 15 + fullir + mem2reg 臂 12 个变化单元：`gpio.c` 36→34、`main.c` 77→75、
`stm32f4xx_hal.c` 218→218、`cortex` 385→384、`exti` 261→260、`flash` 424→401、
`flash_ex` 467→459、`pwr` 172→170、`pwr_ex` 143→140、`rcc` 920→879、`rcc_ex` 411→393、
`ll_utils` 363→352；无增长。`hal_pwr_ex.c` 的 `.s` 文本字节可因更宽的 PUSH/POP 列表略增
（Best 15 臂 8,004→8,034，指令 161→158），总字节仍净降。

### 4.3 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时一致：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `wide_const` | 多个调用分隔点重复的宽地址常量 | 175 | 162 | 一致 |
| `global_addr` | 全局数组地址（`RM_LEASYMBOL`）跨调用重复 | 187 | 166 | 一致 |
| `single_use`（拒绝） | 宽常量只使用一次，入不敷出 | 77 | 77 | 逐字节相同 |

### 4.4 开关语义

- `OFF IS OFF`：四个臂（6,937、6,603、7,172、6,340）不带 flag 与带 `-fno-opt-basekeep`
  的 95 单元全部逐字节相同。
- 裁剪构建（`-DARKCC_FEATURE_OPT_BASEKEEP=0`）：`-fopt-basekeep` 报 `C3900U` 按名拒绝；
  不带 flag 时产物与完整构建逐字节相同。

## 5. 为什么还追不上 armcc

1. **basekeep 的收益只有 90–112 条**：值形态分配器与 litpool 已经把大部分重复常量吸收
   成单次物化；能被 basekeep 命中的只剩跨调用、跨分支的多份定义，且每个常驻常量还要多占
   一个 callee-saved 寄存器与 PUSH/POP 开销。
2. **最佳组合完全不触发**：`vregir+3addr+keep+coal2+immreuse+fullir+mem2reg` 已有文本层与
   值层保留机制，6,340 条中没有 basekeep 可拿的重复物化。
3. **剩余缺口在结构线**：地址被取的局部对象、`HAL_RCC_GetSysClockFreq` 的 64 位局部、
   常量池重装与最热函数 `HAL_DMAEx_MultiBufferStart_IT`、`HAL_RCC_OscConfig`、
   `HAL_DMA_IRQHandler` 的 MOV/LOAD 形态，需要后续结构优化。
4. **best arm 仍多 715 条（+12.7%）**：6,340 / 5,625 = 1.127×，超过 armcc 需要更大的结构
   改动。

## 6. 复现

```bash
# 门禁（含 8 组 95 TU 对照测量、差分执行与裁剪构建）
make test-basekeep
# 8 臂测量脚本（本机临时目录）
python D:/AItools/tmp/s171/measure_bk.py
```

## 7. 结论

- `-fopt-basekeep` 完成跨调用全局基址/宽常量常驻：值形态 IR 上按 key 分组、只用空闲
  callee-saved 池寄存器、prologue 物化一次；Best 15 臂 **6,937 → 6,847（−90，−1.30%）**，
  Best 15 + fullir + mem2reg 臂 **6,603 → 6,491（−112，−1.70%）**，推荐管线
  **7,172 → 7,119（−53）**，最佳组合 6,340 不变。
- 收益 112 < 200 门槛 → **默认关（opt-in）**；`OFF IS OFF` 逐字节成立，裁剪构建按名拒绝
  （C3900U），门禁 `test-basekeep` 全绿。
- **仍未超过 armcc**：最佳组合 6,340 / 5,625 = **1.127×**，还多 **715 条（+12.7%）**；
  Best 15 + fullir + mem2reg + basekeep 1.154×，推荐管线 1.266×。
