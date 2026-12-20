# S201：可交换三寄存器短形式与零值寄存器取反折叠（`-fopt-lastfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关；S192–S201
系列收官批。

## 1. 目标

S200 `-fopt-tailfold` 之后，95 TU 代码字节为 **12,700 B**（5,175 指令 /
228,280 文本字符；armcc `-O2` 基线 13,920 B，已低于 armcc 1,220 B）。本批按
用户指示：**继续推进，下一批再找新的通道，从 12,700 B 继续往下压，然后判断
差不多时开始收尾**。本批对剩余 4 字节指令做穷举量化，确认文本层通道已经见底：
仅剩两条低风险、字节级的短形式折叠规则有命中（合计预期 8 B），其余候选通道
均为零命中或高风险小收益。据此把 S201 定为**收官批**，实现为一个新的 TU 级
文本层 pass `ark_lastfold_text`（中文名「末折叠」），在 `codegen_arm` 文本链
末尾、`ark_tailfold_text` 之后单点调用，统一由旗标 `-fopt-lastfold` 打开；
并在本文档 §7 给出 S192–S201 系列收尾总结。

### 1.0 动机（S200 ON 95 TU 实测）

对 S200 ON 95 TU 的全部 751 条 4 字节指令逐类枚举并与实际编码宽度对齐
（`df_layout_text` / 反汇编对照），剩余可缩窄的形式只有两类：

- **E1 可交换三寄存器 4 字节 → 16 位二地址形式**：`OP rD, rA, rD`（4 字节，
  目的寄存器等于第二源寄存器，`rD/rA` 均为低寄存器，`rD ≠ rA`）。对可交换
  运算 `ORR/AND/EOR/ADD`，16 位二地址形式 `OPS rD, rA` 语义等价；无 `S`
  后缀的 4 字节形式要求在指令后 flags 死亡（16 位形式会置标志），已带 `S`
  的 4 字节形式可直接改写。语料中命中 2 处：`stm32f4xx_hal_gpio.c` 的
  `ORR r2, r6, r2` 与 `ORR r2, r5, r2`（flags 均死亡）→ `ORRS r2, r6` /
  `ORRS r2, r5`，每条 4 → 2 B，共 4 B。
  （其余 `dst==src2` 候选如 `AND/ANDS r0, r8, r0` 的第二源是低寄存器、第一源
  是高寄存器 `r8`，16 位形式不支持高寄存器，放弃。）
- **E2 零值寄存器取反折叠**：`MOV rD, #-1`（4 字节，`mov.w` 形式，`rD` 低
  寄存器）。若在该指令点存在一个由前向 must-zero 数据流证明在所有入路径上
  值为 0 的低寄存器 `rZ`（允许 `rZ == rD`，此时 `MVNS rD, rD` 由 0 得到
  `0xFFFFFFFF`），且 flags 在该指令后死亡，则改写为 16 位 `MVNS rD, rZ`。
  语料中命中 2 处：`stm32f4xx_hal.c` 的 `MOV r1, #-1`（前有 `MOV r1, #0`，
  `rZ = r1`）与 `MOV r0, #-1`（前有 `MOV r2, #0`，`rZ = r2`），每条 4 → 2 B，
  共 4 B。

**已评估并否决的其余通道**（全部基于 95 TU 实测，不加规则）：

- 常量寄存器复用（`CMP rX, #imm`、逻辑立即数 `dst==src1`、`MOVW` 常量）：
  含字面池/MOVW 常量寄存器跟踪，0 命中；
- 三寄存器 `dst==src1` 逻辑短形式：已由 S200 R2 覆盖，无剩余；
- `UBFX`：无 `lsb+width==32` 的组合，不可用 `LSL/LSR` 替代（同为 4 B）；
- `MOVW/MOVT` 地址对：`0x2000xxxx` 型地址，改 LDR 池同宽 6 B，无收益；
- `CMP rX, #0; Bcc` 剩余 4 处：目标超出 `CBZ/CBNZ` 范围或向后，其余是
  `BLT/BLS/BHI` 不可换；
- 16 位 `LDRSH rX, [rY, #0]` 后接 `UXTH`：无空闲零索引寄存器可用；
- 重复函数体合并：仅字面池标签不同，不可合并；
- 远距 `ldr.w` 字面池搬移/本地复制：按 (单元, 池标签) 最多次 4 次，需池布局
  与 CFI 管理，估计净收益 4–12 B，风险高，放弃；
- 重复指令块 outlining：估计约 12 B，需调用约定与寄存器保存分析，复杂度高，
  放弃；
- 高寄存器重命名：已被 S199 耗尽。

### 1.1 公共分析模型

- **函数边界 / 语法项 / 寄存器读写模型 / CFG 与活跃 / 实际编码宽度**：沿用
  S200 §1.1 的模型（`.cfi_startproc`/`.cfi_endproc` 划函数、标签映射与引用
  记录、16 位低寄存器掩码、读/写/flags 读写/控制流类型、后继表、活跃、
  `df_layout_text` 给出的每条指令实际编码宽度 `sz`）。含 `IT` 的函数整体原样
  不改；未知助记符或解析失败函数保守放弃。
- **精确 flags 活跃**：沿用 S200 的 `flo`（指令后 flags 是否活跃）。所有改写
  若把不置标志的 4 字节形式换成置标志的 16 位形式，都要求该站点 `!flo`。
- **must-zero 前向数据流（仅 E2）**：对每个可解析函数，在 CFG 上求每个程序点
  “在所有入路径上都保证为 0 的低寄存器集合”：
  - 函数入口集合为空（不假设任何寄存器为 0）；
  - 传函：写指令先删除被写寄存器；`MOV/MOVS rD, #0`（含 16 位窄形式）在
    删除后把 `rD` 加入集合（`rD` 低寄存器）；调用（`BL/BLX`）清空 `r0–r3`、
    `r12`、`lr`；`PUSH/POP` 按写明寄存器处理；未知助记符函数保守放弃 E2；
  - 合并：每个节点 `IN` = 所有前驱 `OUT` 的交集（无前驱即入口为空集），迭代
    至不动点；环上的节点从空集开始取交集，保守但安全；
  - 该分析只用于 E2 的 `rZ` 选择与站点判定，E1 不使用。

### 1.2 规则（固定相序）

按 **E1 → E2** 顺序在同一文本上执行；共享“已编辑行”集合（前序规则编辑/清空
的行不再被后续规则改写）。所有规则只做预注册允许的改写，不删除、不改名任何
既有标签、伪指令或函数；未命中行逐字节保留。所有站点要求当前行文本（空白
归一化后）与解析所得指令一致，否则放弃。

1. **E1 可交换三寄存器短形式**：站点 `OP rD, rA, rD`（`sz == 4`、`rD/rA` 低
   寄存器、`rD ≠ rA`、`OP ∈ {ORR, AND, EOR, ADD, ORRS, ANDS, EORS, ADDS}`）：
   - `OP` 无 `S` 后缀（`ORR/AND/EOR/ADD`）：要求 `!flo[ii]`；改写为
     `OPS rD, rA`；
   - `OP` 已带 `S` 后缀（`ORRS/ANDS/EORS/ADDS`）：不要求 flags 死亡；改写为
     `OPS rD, rA`（flags 语义不变）。
   改写后 4 → 2 B。
2. **E2 零值寄存器取反折叠**：站点 `MOV rD, #-1`（`sz == 4`、`rD` 低寄存器、
   文本为 `MOV` 立即数 `-1`），要求 `!flo[ii]`，且在该指令的 must-zero 入集合
   中存在低寄存器 `rZ`（允许 `rZ == rD`）；取编号最小的可用 `rZ`，改写为 16 位
   `MVNS rD, rZ`（4 → 2 B）。

**安全边界**：函数集合不变；既有标签集合不变（本批不新增标签）；不删除任何
标签/伪指令/函数；未命中行逐字节保留；IT 函数跳过；未知助记符/解析失败函数
跳过；所有改写均以精确 flags 活跃与 must-zero 数据流为据。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S200 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold -fopt-microfold -fopt-guardfold -fopt-guardarm
-fopt-slimarm -fopt-tailfold`）为 **OFF 臂**（**5,175 指令 / 12,700 代码字节 /
228,280 文本字符**）；**ON 臂** = OFF 臂 + `-fopt-lastfold`。主口径为 `-c`
功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：沿用 S192–S200 的 **≥200 B** 门槛惯例，但本批为收官批且
   量化已确认文本层通道见底：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B**
   才判定通过门槛；**无论是否通过，本批按既有约定以 opt-in、默认关交付，不改
   既有测试 pin 与推荐配置列表，不放松判据凑数**（S198 先例：188 B 仍如实
   记录未达门槛并以 opt-in 交付）。任何单元代码字节不得增长；**函数集合不变**；
   **既有标签集合不变**（本批不新增标签）；ON 指令数不得多于 OFF（≤5,175）。
   预注册预期 95 TU 代码字节 12,700 → **12,692 B**（净省 **8 B**，0.0630%），
   指令 5,175 → **5,173**（−2），文本字符 228,280 → 预计约 228,24x；12,692 /
   13,920 = **0.91178×**（RATIO 9118），**低于 armcc 13,920 B 1,228 B**。
   若实测与预注册有差异（例如 must-zero 对标签/分支的保守处理少命中），按
   实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-lastfold` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S200 ON 臂 pin（5,175 / 12,700 / 228,280）
   逐单元逐字节相同。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.2 两类改写：E1 把 4 字节
   三寄存器 `OP rD, rA, rD` 改写为 `OPS rD, rA`；E2 把 4 字节
   `MOV rD, #-1` 改写为 `MVNS rD, rZ`。不得删除/改名任何既有标签、指示符或
   函数；未命中行逐字节保留；既有指令数不增。
4. **语义**：可执行夹具覆盖正例与关键负例（两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - E1 正例：`ORR rD, rA, rD`（flags 死）→ `ORRS rD, rA`，结果一致；负例：
     flags 在之后仍被读（如后接条件分支消费该结果或使用标志）则不改，
     `rA` 为高寄存器不改；
   - E2 正例：`MOV rZ, #0` 后 `MOV rD, #-1` → `MVNS rD, rZ`（含 `rZ == rD`
     与 `rZ != rD` 两种），结果一致；负例：无保证为 0 的寄存器、或 flags 在
     指令后活跃则不改。
5. **裁剪**：`-DARKCC_FEATURE_OPT_LASTFOLD=0` 时 `-fopt-lastfold` 按名拒绝
   （`C3900U`），`-fno-opt-lastfold` 仍被接受；裁剪构建不带旗标产物与全量构建
   的 `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S200 ON 95 TU 产物文本 + 规则改写后重新汇编）

在 S200 ON 95 TU 文本上按 §1.1/§1.2 改写（工作副本测量，旗标与 OFF 臂一致），
以完整汇编旗标重新汇编并读 `ARKOBJ2` `code_len`；95/95 汇编成功。基线总和
精确等于 **12,700 B**（与 S200 ON pin 逐字节一致）。

| 规则 | 命中 | 单规则实测净省 |
|---|---:|---:|
| E1 可交换三寄存器短形式 | 2 站点 / 1 单元（`stm32f4xx_hal_gpio.c`） | 4 B |
| E2 零值寄存器取反折叠 | 2 站点 / 1 单元（`stm32f4xx_hal.c`：`rZ=r1` 与 `rZ=r2`） | 4 B |
| **合计（按相序组合、重新汇编实测）** | — | **12,700 → 12,692 B（−8 B）**，5,175 → 5,173 指令（−2） |

- 逐单元代码字节变化（OFF→ON，2 个单元）：
  `stm32f4xx_hal.c` 508→504；`stm32f4xx_hal_gpio.c` 880→876；
  其余 93 单元代码字节不变。
- 组合 8 B，**未达 200 B 门槛**；12,692 / 13,920 = 0.91178×（RATIO 9118），
  低于 armcc 1,228 B。按 §2.1 如实记录未达门槛、不放松判据。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_LASTFOLD` 段，
复用/仿照 S200 的 `TlfItem`/`TlfFn`/`tlf_parse_fn`/`tlf_analyze`/`tlf_ann`/
`df_layout_text` 等辅助，实现独立文本层分析：

- 解析 `AsmBuffer` 文本为行数组，按 `.cfi_startproc`/`.cfi_endproc` 划函数；
  每函数建立指令项、标签映射、后继表、精确 flags 活跃（`flo`）与实际编码宽度
  （`sz`）；跳过含 IT 的函数与含未知助记符的函数；对 E2 额外计算 must-zero
  前向数据流（交集合并、CFG 不动点）；按固定相序 E1 → E2 生成编辑列表（替换
  行，保留既有标签行），写回 `AsmBuffer`。在 `codegen_arm` 文本链末尾、
  `ark_tailfold_text` 之后单点调用（`g_config.enable_opt_lastfold && buf.len > 0`）；
  前向声明同 S200。
- 配置接线（照 S200 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_LASTFOLD`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 或 `!ARKCC_FEATURE_OPT_TAILFOLD` 时为 0，其余为 1）；
  `include/config.h` 新增 `enable_opt_lastfold`（默认 0）；`src/config.c`
  默认关、解析 `-fopt-lastfold`/`-fno-opt-lastfold`/`lastfold`、日志打印；
  `src/main.c` 裁剪（`!ARKCC_FEATURE_OPT_LASTFOLD`）时按名拒绝
  `-fopt-lastfold` 并报 `C3900U`，`-fno-opt-lastfold` 仍接受；`Makefile` 新增
  `test-lastfold` 目标调用 `tests/run_lastfold_tests.py` 并入 `test` 列表。
- 测试 `tests/run_lastfold_tests.py`：仿 `run_tailfold_tests.py`——OFF IS OFF
  95 单元 pin（5,175 / 12,700 / 228,280）、ON 总 pin（实测回填）、200 B 门槛
  如实断言（未达如实记录）、逐单元代码 pin 与无增长、函数/标签集合不变、行级
  形态分类、正负例夹具执行、裁剪构建 `C3900U` 与无旗标一致。
- 汇编器侧：本批无汇编器改动。

## 5. 实测结果（实现后回填，不改 §2 判据）

（实现后回填。）

## 6. 门禁与回归（实现后回填）

（实现后回填。）

## 7. S192–S201 系列收尾总结（实现后回填）

（实现后回填。）
