# S202：结果前送、逻辑立即数链合并与叶函数帧消除（`-fopt-trimfold`）

**状态**：判据实现前冻结（预注册）；读数后不改口径，§5/§6/§7 实现后回填；
opt-in、默认关；S202 为 S192–S202 系列收尾批。§7 给出 S192–S202 系列收尾总结框架，
读数回填后更新逐批表与累计。

## 1. 目标

S201 `-fopt-lastfold` 之后，95 TU 代码字节为 **12,692 B**（5,175 指令 /
228,272 文本字符；armcc `-O2` 基线 13,920 B，已低于 armcc 1,228 B）。本批按
用户指示：**继续推进，下一批找新的通道往下压，同时再做一轮系列收尾总结**。
S201 已确认逐指令的窄化文本通道见底，本批转向**结构/数据流层**的新通道：不再
逐条把 4 B 指令缩成 2 B，而是用函数级/相邻指令级的数据流事实**删指令或合并
多条指令**，以新的 TU 级文本 pass `ark_trimfold_text`（中文名「裁折叠」）统一
实现，旗标 `-fopt-trimfold` 默认关、可按名裁剪。四条规则（固定相序
T3 → T2 → T1 → T4）合计预期净省 **约 50 B**（未达 200 B 门槛，按 S198/S201
先例如实记录、以 opt-in 交付，不放松判据）。本文档 §7 给出 S192–S202 系列
收尾总结。

### 1.0 动机（S201 ON 95 TU 实测）

对 S201 ON 95 TU 成品文本按“还有什么能**删掉**而不只是缩窄”重新枚举，确认
文本层剩余通道如下：

- **新通道 A：叶函数帧消除（T4）**。S201 逐条指令枚举看不到这一类——它不改
  某条指令的编码，而是证明整个 `PUSH`/`POP` 帧对是多余的。函数内无
  `BL/BLX/BX`（叶函数）、恰有一对首 `PUSH {..., lr}` / 末 `POP {..., pc}`，
  `saved` 集合为低寄存器 `r4–r7`：其中函数体完全未引用的可直接丢弃；被引用
  的可重命名到函数体内完全未引用的 `r0–r3` 之一（`r0–r3` 在函数体内无任何
  引用 ⇒ 无入参/局部值依赖，调用者也不要求保留）。重命名后 `PUSH` 行整行
  删除（−2 B），`POP {..., pc}` 改写为 2 B 的 `BX lr`（等宽，0 B）。另含
  noreturn 形态（无 `POP`、末指令为函数内回边 `B`，如 `Error_Handler` /
  `__NVIC_SystemReset`），同样只删 `PUSH`（−2 B）。95 TU 实测命中
  **14 个函数 × 2 B = 28 B**：
  `Error_Handler`、`__NVIC_SetPriorityGrouping`、`__NVIC_EnableIRQ`、
  `__NVIC_DisableIRQ`、`__NVIC_SystemReset`、`HAL_MPU_Disable`、
  `HAL_MPU_Enable`、`HAL_CORTEX_ClearEvent`、`DMA_CheckFifoParam`、
  `HAL_PWR_EnterSLEEPMode`、`HAL_PWR_EnterSTANDBYMode`、
  `HAL_RCCEx_GetPeriphCLKConfig`、`LL_mDelay`、
  `UTILS_GetPLLOutputFrequency`（其中 3 个需把已用 `saved` 重命名到空闲
  `r0–r3`，其余 11 个 `saved` 未用直接丢弃）。
- **新通道 B：逻辑立即数链合并（T1）**。相邻（中间只允许 `.loc` 行、无标签）
  同目的寄存器的 `ORR/AND/BIC/EOR rD, rD, #imm`（4 B，二地址读改写）链，
  按位语义累积为单一仿射变换 `f(x)=(x&A)|O`（EOR 单独按异或积处理）；若累积
  结果可归约成单条“置标志无关”的 4 B 二地址逻辑立即数指令（归约规则：
  `O==0` → `AND rD, rD, #A`（`thumb_imm12_a(A)` 可编码）或
  `BIC rD, rD, #~A`（`~A` 可编码）；`O!=0 且 (A|O)==~0` →
  `ORR rD, rD, #O`（`O` 可编码）；EOR 链 → `EOR rD, rD, #X`（`X` 可编码）），
  则整链替换为一条指令（链长 k → 1，省 `4*(k-1)` B）。95 TU 实测命中
  **5 条链（全为长度 2）= 20 B**：
  `stm32f4xx_hal.c`：`ORR r1,r1,#512; ORR r1,r1,#1024` → `ORR r1,r1,#1536`；
  `stm32f4xx_hal_flash.c`：`BIC r1,r1,#768; ORR r1,r1,#768` → `ORR r1,r1,#768`；
  `stm32f4xx_hal_flash_ex.c`：`ORR r1,r1,#2048; BIC r1,r1,#2048` →
  `BIC r1,r1,#2048`；`ORR r1,r1,#4096; BIC r1,r1,#4096` → `BIC r1,r1,#4096`；
  `stm32f4xx_hal_rcc_ex.c`：`BIC r1,r1,#7936; BIC r1,r1,#8192` →
  `BIC r1,r1,#16128`（0x3F00）。
- **新通道 C：结果前送（T3）**。`x` 纯目的写 `rD`（`rD ∈ W(x)`、
  `rD ∉ R(x)`，即不读改写），紧邻 `MOV rS, rD`（2 B 非 flags），`rD` 在
  `MOV` 后死亡、`MOV` 行不是分支目标、重定向 `x` 目的到 `rS` 后编码宽度不变
  （`s199_width` 相等）→ 把 `x` 的目的改为 `rS` 并删除 `MOV` 行（−2 B）。
  95 TU 实测命中 **1 站点 = 2 B**：
  `LDR r0, [r9, #0]; MOV r10, r0` → `LDR r10, [r9, #0]`（均 4 B，省 `MOV`
  2 B）。
- **新通道 D：拷贝前送（T2）**。`x = MOV rD, rS`（2 B 非 flags），紧邻指令 `y`
  读 `rD` 且不写 `rD`、`rD` 在 `y` 后死亡、`y` 行非分支目标、把 `y` 中 `rD`
  整词替换为 `rS` 后宽度不变 → 合并为一条（`MOV` 行删除，−2 B）；
  `y` 为 `CBZ/CBNZ rD, L` 时仅要求 `rD` 低寄存器、`rS` 低寄存器、宽度
  2 B 不变。95 TU 实测命中 **0 站点 = 0 B**（规则保留，作为结构对称的通用
  前送；不预期语料命中）。

**已评估并否决的其余通道**（全部基于 S201 ON 95 TU 实测，不加规则）：

- `CMP #-1` → `CMN #1`：两者均 4 B，无省；
- `MOVW` 小常量（均值 >255）：0 命中；
- `ADD rD, sp, #imm` 汇编器不支持，无可用短形式；
- `BL` 尾调用改写：仅 3 处，无净字节收益；
- 字面池零值 / padding：已是重定位占位或对齐填充，无收益；
- `UBFX` 21 处均 `lsb > 0`，无 `lsb+width==32` 可换 `LSL/LSR`；
- 高寄存器（r8–r11）剩余 4 B 非 BL 指令 83 条：需真正寄存器重分配，文本
  pass 不可为（S199 已耗尽）；
- 非叶函数 `PUSH {r4, lr}` 删除单个寄存器：`PUSH {r4, lr}`→`PUSH {lr}`
  仍 2 B、`POP {r4, pc}`→`POP {pc}` 仍 2 B，无字节收益；
- 4 B 远距 `Bcc` 改短跳转：依赖汇编器松弛距离，且仅约 8 站点，风险高收益小，
  放弃。

### 1.1 公共分析模型

- **函数边界 / 语法项 / 寄存器读写模型 / CFG 与活跃 / 实际编码宽度**：沿用
  S200/S201 §1.1 的模型（`.cfi_startproc`/`.cfi_endproc` 划函数、标签映射、
  读写/标志/控制流类型、后继表、精确寄存器与 flags 活跃 `li/lo/fli/flo`、
  `df_layout_text` 给出的实际编码宽度 `sz`）。含 `IT` 的函数整体不改；未知
  助记符或解析失败函数保守放弃。
- **已编辑行集合 `edited[]`**：前序规则改写/清空的行不再被后续规则读取或改写；
  所有站点要求当前行文本（空白归一化后）与解析所得指令一致，否则放弃。
- **标签目标判定**：`fn->labs` 记录每个标签的指令下标；任何“删除紧邻指令”
  的规则（T3/T2/T1）都要求被删/被合并的后续行不是标签目标，且不跨过标签行
  （`fn->it` 中标签不占项，故另以 `fn->labs` 的 `idx` 下标检查；标签位于两条
  指令中间时其 `idx` 即二者之间，命中后续指令下标时视为目标而放弃）。
- **宽度判定**：改写后用 `s199_width(mn, &ops2)` 复核与被改写指令原 `sz`
  相等；已知宽模型不含的助记符保守放弃（`BX lr` 固定写死 2 B 不再查表）。
- **禁止跨越风险**：T4 要求函数体内没有任何额外 `PUSH/POP/BL/BLX/BX`、无
  `lr/pc` 引用（`POP` 行除外）、`saved` 只含低寄存器 `r4–r7`（含 `r0–r3`
  即视为可能持有入参，整函数跳过）、函数内无 `IT`。

### 1.2 规则（固定相序）

按 **T3 → T2 → T1 → T4** 顺序在同一文本上执行（T1 在前会改写指令集合、
影响活跃判断；T4 为文本级整函数扫描，放最后避免受前面基于 `fn->it` 判据的
干扰）。只做预注册允许的改写；不删除、不改名任何既有标签、伪指令或函数；
未命中行逐字节保留。

1. **T3 结果前送**：站点 `x`（`kind == 0`、`x.sz` 与 `x.mn` 在允许表：
   `AND/ORR/BIC/EOR/ANDS/ORRS/BICS/EORS/ADD/SUB/ADDS/SUBS/LSL/LSR/ASR/
   LSLS/LSRS/ASRS/MOV/MOVS/MOVW/MOVT/MVN/MVNS/NEG/NEGS/RSB/RSBS/MUL/MULS/
   UXTB/UXTH/SXTB/SXTH/REV/REV16/REVSH/LDR/LDRB/LDRH/LDRSB/LDRSH/CLZ/SDIV/
   UDIV`）紧邻 `y = MOV rS, rD`（`y.sz == 2`、`!y.wf`、`y.ops.n == 2`、
   `rS/rD ∈ r0–r12`、`rS != rD`）：要求 `x.ops.n >= 1`、`x.ops.v[0] == rD`、
   `rD ∈ W(x)`、`rD ∉ R(x)`、`y` 行非标签目标、`rD` 在 `y` 之后不活跃
   （`y` 的 live-out 不含 `rD`；`y` 无后继则放弃）、把 `x.ops.v[0]` 换成
   `rS` 后 `s199_width == x.sz`。改写 `x` 行为新目的寄存器，清空 `y` 行。
2. **T2 拷贝前送**：站点 `x = MOV rD, rS`（`x.sz == 2`、`!x.wf`、
   `x.ops.n == 2`、`rD/rS ∈ r0–r12`、`rD != rS`），紧邻 `y` 行非标签目标、
   `x` 行非标签目标：
   - `y.kind == 3`（`CBZ/CBNZ`）：要求 `y.ops.v[0] == rD`、`rD` 与 `rS` 均低
     寄存器、`y.sz == 2`、`rD` 在 `y` 之后不活跃 → 把 `y` 的 `v[0]` 换成 `rS`，
     清空 `x` 行；
   - `y.kind == 0` 且非 `PUSH/POP`：要求 `rD ∈ R(y)`、`rD ∉ W(y)`、`rD` 在
     `y` 之后不活跃、把 `y` 的全部操作数中 `rD` 整词替换为 `rS` 后
     `s199_width == y.sz` → 改写 `y` 行并清空 `x` 行。
3. **T1 逻辑立即数链合并**：从 `ii` 起收集最多 6 条相邻指令（后续行有标签
   目标、或为已编辑行、或非 `kind == 0`、`sz == 4`、`ops.n == 3`、
   `v0 == v1 == rD` 低寄存器同目的寄存器、助记符在
   `{ORR, AND, BIC, EOR}`，或中间遇非 `.loc` 指令即停）。链全为同族时按
   §1.0 通道 B 的位语义计算累积（ORR/AND/BIC 仿射 `f(x)=(x&A)|O`，EOR 异或
   积），取**最长可归约前缀（长度 ≥ 2）**；归约结果须经 `thumb_imm12_a` 判定
   可编码。把 `ii` 行改写为 `    MN rD, rD, #imm`，其余链行清空。
4. **T4 叶函数帧消除**：文本级扫描 `c->cur` 中每个解析成功的函数（`fn->fs`/
   `fn->fe` 之间）：
   - 收集函数内指令行（非空、非标签、非 `.` 指示符、非 `@` 注释）；其中任一
     指令行已被前序规则编辑（`edited[ln]`）则整函数跳过；
   - 要求恰有 1 条 `PUSH` 且为函数内第一条指令（按指令序，`.loc`/标签行可
     出现在其前）；0 条或 1 条 `POP`；有 `POP` 时须为最后一条指令、寄存器
     列表含 `pc`、且除 `pc` 外的寄存器集合与 `PUSH` 的 `saved` 完全一致；
   - 要求无 `BL/BLX/BX`（`POP` 行除外）、函数体内无 `lr/pc` 引用（`PUSH`/
     `POP` 行除外）、`saved` 集合非空且全为 `r4–r7`（含 `r0–r3` 或更高寄存器
     则跳过）；无 `POP` 时要求最后一条指令为向函数内某标签的 `B`（noreturn，
     如 `Error_Handler`/`__NVIC_SystemReset`）且该标签在函数体内；
   - 用 `s199_regs_of` 收集函数体（`PUSH` 与 `POP` 之间，或 `PUSH` 到函数尾）
     引用集合 `used`；对 `saved` 保序处理：未在 `used` 中的直接丢弃；被引用
     的按顺序映射到最小的 `used` 未引用的 `r0–r3`（`free` 不够则整函数跳过，
     不做部分应用）；
   - 用 `s199_subst_buf` 对函数体每一指令行做整词寄存器替换（低 → 低，宽度
     不变）；`PUSH` 行清空；有 `POP` 行则改写为 `    BX lr`（2 B 等宽）；
     全部改写行标记 `edited`。

**安全边界**：函数集合不变；既有标签集合不变（本批不新增标签）；不删除任何
标签/伪指令/函数；未命中行逐字节保留；IT 函数跳过；未知助记符/解析失败函数
跳过；所有删指令类改写均以精确活跃（`rD` 死亡）与标签目标检查为据；T4 以
“仅低寄存器 saved、函数体无 BL/BX/lr/pc、空闲目标寄存器在函数体内零引用”
为据。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S201 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold -fopt-microfold -fopt-guardfold -fopt-guardarm
-fopt-slimarm -fopt-tailfold -fopt-lastfold`）为 **OFF 臂**（**5,175 指令 /
12,692 代码字节 / 228,272 文本字符**）；**ON 臂** = OFF 臂 +
`-fopt-trimfold`。主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32
`code_len`。

1. **门槛与定位**：沿用 S192–S201 的 **≥200 B** 门槛惯例：ON 相对 OFF 的
   95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；**无论是否通过，本批按
   既有约定以 opt-in、默认关交付，不改既有测试 pin 与推荐配置列表，不放松
   判据凑数**（S198 188 B、S201 8 B 先例）。任何单元代码字节不得增长；
   **函数集合不变**；**既有标签集合不变**（本批不新增标签）；ON 指令数不得
   多于 OFF（≤5,175）。预注册预期 95 TU 代码字节 12,692 → **12,642 B**
   （净省 **50 B**，0.394%），指令 5,175 → **5,155**（−20），文本字符
   228,272 → 预计约 227,8xx；12,642 / 13,920 = **0.90819×**（RATIO 9082），
   **低于 armcc 13,920 B 1,278 B**。若实测与预注册有差异（例如活跃/标签守
   卫少命中或 T1 归约不可编码），按实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-trimfold` 的 95 单元 `-c` 代码
   字节与 `-S` 文本逐单元逐字节相同，且与 S201 ON 臂 pin（5,175 / 12,692 /
   228,272）逐单元逐字节相同。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.2 四类改写：T3 重定向
   目的寄存器并删除相邻 `MOV rS, rD`；T2 删除相邻 `MOV rD, rS` 并把 `y` 中
   `rD` 换成 `rS`；T1 把相邻同目的逻辑立即数链合并为一条
   `MN rD, rD, #imm`；T4 删除叶函数 `PUSH` 行、`POP {..., pc}` 改写为
   `BX lr`、函数体低寄存器 `<->` 低寄存器整词替换。不得删除/改名任何既有
   标签、指示符或函数；未命中行逐字节保留；既有指令数不增。
4. **语义**：可执行夹具覆盖正例与关键负例（两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - T3 正例：纯目的计算后紧邻复制到另一寄存器并死亡 → 合并后结果一致；
     负例：结果寄存器在 `MOV` 后仍被读/为分支目标则不合并；
   - T2 正例：`MOV rD, rS` 后紧邻以 `rD` 为源、之后死亡 → 合并结果一致；
     负例：`rD` 仍活跃则不合并；
   - T1 正例：同目的 `ORR/BIC/AND` 立即数链合并后结果一致；负例：累积立即数
     不可编码或两指令间有标签则不合并；
   - T4 正例：叶函数保存未用/可重命名寄存器 → 删 `PUSH` 后结果与寄存器保存
     约定一致（含 `r4–r7` 调用者值恢复检查）；负例：非叶（含 `BL`）、
     `PUSH` 含 `r0–r3` 或空闲低寄存器不足时不改。
5. **裁剪**：`-DARKCC_FEATURE_OPT_TRIMFOLD=0` 时 `-fopt-trimfold` 按名拒绝
   （`C3900U`），`-fno-opt-trimfold` 仍被接受；裁剪构建不带旗标产物与全量构建
   的 `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S201 ON 95 TU 产物文本 + 规则静态扫描）

在 S201 ON 95 TU 文本上用分析脚本按 §1.1/§1.2 规则静态扫描（未改旗标，
OFF 臂与 §2 一致）；基线总和精确等于 **12,692 B**（与 S201 ON pin 逐字节
一致）。

| 规则 | 命中 | 单规则预期净省 |
|---|---:|---:|
| T3 结果前送 | 1 站点 / 1 单元（`stm32f4xx_hal_dma.c` `HAL_DMA_PollForTransfer`） | 2 B |
| T2 拷贝前送 | 0 站点 | 0 B |
| T1 逻辑立即数链合并 | 5 链 / 4 单元（`stm32f4xx_hal.c` 1、`stm32f4xx_hal_flash.c` 1、`stm32f4xx_hal_flash_ex.c` 2、`stm32f4xx_hal_rcc_ex.c` 1） | 20 B |
| T4 叶函数帧消除 | 14 函数 / 9 单元（见 §1.0 名单） | 28 B |
| **合计（按相序组合、预计重新汇编）** | — | **12,692 → 12,642 B（−50 B）**，5,175 → 5,155 指令（−20） |

- 逐单元代码字节预期变化（按命中站点计，OFF→ON）：
  `main.c` −2；`stm32f4xx_hal.c` −4；`stm32f4xx_hal_cortex.c` −10（5 函数）；
  `stm32f4xx_hal_dma.c` −4（2 函数 + 1 T3）；`stm32f4xx_hal_flash.c` −4；
  `stm32f4xx_hal_flash_ex.c` −8；`stm32f4xx_hal_pwr.c` −4；
  `stm32f4xx_hal_rcc_ex.c` −6；`stm32f4xx_ll_utils.c` −4；其余 86 单元不变。
  （静态扫描计数，实现后以 §5 实测为准。）
- 组合 50 B，**预计未达 200 B 门槛**；12,642 / 13,920 = 0.90819×
  （RATIO 9082），低于 armcc 1,278 B。按 §2.1 如实记录未达门槛、不放松判据。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_TRIMFOLD` 段
（置于 `#if ARKCC_FEATURE_OPT_LASTFOLD` 块之后、`#endif /*
ARKCC_FEATURE_OPT_SLIMARM */` 之前，以复用 S200 的 `TlfItem`/`TlfFn`/`TlfCtx`/
`tlf_parse_fn`/`tlf_analyze`/`df_layout_text`/`s199_width`/`s199_subst_buf`/
`s199_regs_of`/`thumb_imm12_a` 等辅助），实现独立文本层分析
`ark_trimfold_text(AsmBuffer *b)`：

- 解析与 S201 相同的驱动框架（行数组、`df_layout_text` 实际宽度 `rec`、
  `.cfi_startproc`/`.cfi_endproc` 划函数、构建 `ln_fn`/`ln_ii` 映射）；
- `tf_apply` 按固定相序调用 T3 → T2 → T1 → T4 各自子函数（共享 `edited[]`
  与 `cur[]`）；T4 走 `cur[]` 文本级整函数扫描，另外建 `line -> fn` 区间表；
- 在 `codegen_arm` 文本链末尾、`ark_lastfold_text` 之后单点调用
  （`g_config.enable_opt_trimfold && buf.len > 0`）；前向声明同 S200。
- 配置接线（照 S201 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_TRIMFOLD`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 或 `!ARKCC_FEATURE_OPT_DEEPFOLD` 或
  `!ARKCC_FEATURE_OPT_SLIMARM` 或 `!ARKCC_FEATURE_OPT_TAILFOLD` 或
  `!ARKCC_FEATURE_OPT_LASTFOLD` 时为 0，其余为 1）；
  `include/config.h` 新增 `enable_opt_trimfold`（默认 0）；`src/config.c`
  默认关、解析 `-fopt-trimfold`/`-fno-opt-trimfold`/`trimfold`、日志打印；
  `src/main.c` 裁剪（`!ARKCC_FEATURE_OPT_TRIMFOLD`）时按名拒绝
  `-fopt-trimfold` 并报 `C3900U`，`-fno-opt-trimfold` 仍接受；`Makefile`
  新增 `test-trimfold` 目标调用 `tests/run_trimfold_tests.py` 并入 `test`
  列表。
- 测试 `tests/run_trimfold_tests.py`：仿 `run_lastfold_tests.py`——OFF IS OFF
  95 单元 pin（5,175 / 12,692 / 228,272）、ON 总 pin（实测回填）、200 B
  门槛如实断言（未达如实记录）、逐单元代码 pin 与无增长、函数/标签集合不变、
  行级形态分类、T1–T4 正负例可执行夹具、裁剪构建 `C3900U` 与无旗标一致。
- 汇编器侧：本批无汇编器改动。

## 5. 实测结果（实现后回填，不改 §2 判据）

实现后回填（OFF/ON 总读数、逐单元、形态、夹具、与预注册差异）。

## 6. 门禁与回归（实现后回填）

实现后回填（构建警告数、新测试、全量 `make test`、OFF IS OFF 复核）。

## 7. S192–S202 系列收尾总结（实现后回填）

实现后回填；框架：系列定位、逐批读数表（S191–S202）、累计、门槛纪律、收尾
判断（文本层通道见底 + S202 结构/数据流层增量）、交付形态。
