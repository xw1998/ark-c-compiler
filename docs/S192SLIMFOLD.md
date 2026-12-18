# S192：瘦身折叠——自拷贝删除、CMP #0→CBZ/CBNZ、零值字面池消除、整函数高寄存器改名、PUSH/POP 裁剪、死栈帧删除（`-fopt-slimfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S191 `-fopt-bytefold` 之后，95 TU 代码字节为 **14,900 B**（5,878 指令；armcc `-O2`
基线 13,920 B，差 980 B / 1.0704×）。本批按用户指示：**先把 S191 残留的
`MOV rX,rX` 自拷贝删掉，再叠出若干新的函数文本层通道**，组合为一个按固定顺序执行的
自包含文本层 pass `-fopt-slimfold`（在 `ark_bytefold_function` 之后、
`ark_cbz_prune_function` 之前运行），含六个 stage：

- **R1 自拷贝删除**：`MOV rX, rX`（无条件、无 S、rX ∈ r0..r12，低寄存器 2 B / 高寄存器
  4 B）→ 删除该行。Thumb `MOV <reg>`（T1/T2）均不写标志。语料命中 S191 残留的 5 条
  2 B 自拷贝（`cortex` `HAL_NVIC_GetPriority` 1 条、`rcc` `HAL_RCC_GetSysClockFreq`
  4 条）。
- **R2 CMP #0 分支放宽为 CBZ/CBNZ**：`CMP rX, #0; BEQ/BNE .L`（两指令在函数指令序列中
  相邻，之间只允许标签/伪指令；rX ∈ r0..r7 低寄存器；`#0`/`#0x0`），要求：
  - 两条后继路径（分支落入点与目标标签）的 flags 均死亡（同 S189 G 规则
    `lf_g_path_safe` 的双路径安全判定：沿路遇到全写标志指令即认为 flags 被杀，遇读
    标志/无法判定指令即拒绝；遇分支按 CFG 传播）；
  - 目标标签在分支后向，且**按实际 Thumb 宽度计算**的 CBZ 偏移满足本汇编器 16 位
    CBZ/CBNZ 前向范围 **0..62 B**（偶数；汇编器报错上限即 62 B）；
  - 不在既有 IT 块内（CMP 与分支均不在 IT 覆盖范围内）。
  改写：删除 `CMP`，`BEQ → CBZ`、`BNE → CBNZ`（`CBZ/CBNZ` 不读不写标志，CMP 的
  Z 位等于 rX==0；要求 flags 死即可删除 CMP）。每站 4 B → 2 B。
- **R3 零值字面量池消除**：对每个字面量池条目 `.Llit_ps_N: .word 0x00000000`（值恰为
  0），若其所有引用均为 `LDR rD, .Llit_ps_N`（或 `LDR.W`）形式且位于本单元：
  - 引用寄存器为低寄存器 r0..r7 且该站 flags 死亡 → 改写为 `MOV rD, #0`（2 B，MOVS
    写标志故要求 flags 死）；
  - 其余低寄存器（flags 活）→ `MOV.W rD, #0`（4 B，T2 MOV 不写标志）；
  - 高寄存器 r8..r12 → `MOVW rD, #0`（4 B，不写标志，与 `LDR.W` 同宽）。
  仅当「引用站点宽度增量 − 池词 4 B ≤ 0」时应用；应用后删除该 `.Llit_ps_N:` 与
  `.word` 两行（池内其余条目保持不变，`.align 4` 由汇编器按剩余池布局重排）。
  语料 9 个零池词、16 个引用站（`hal`/`dma`/`flash_ex`/`rcc`×3/`rcc_ex`/`ll_utils`×2）。
- **R4 整函数高寄存器改名**：对函数体（指令操作数，不含 PUSH/POP 列表）中活跃使用的
  单个高寄存器 H ∈ {r8..r12}，找函数体内**完全未被引用**的低寄存器 L ∈ {r2..r7}
  （优先 r4..r7 被调用者保存寄存器；若只有 r2/r3 可用，则要求 H 在该函数**任何 BL/BLX
  处均不活跃**，即 H 的值不跨函数调用——save-live 检查）。要求 H 同时出现在该函数
  唯一入口 `PUSH` 与出口 `POP`（含 pc）列表中；按 PUSH/POP 列表匹配。
  - 若 L 已在 PUSH/POP 列表中：PUSH/POP **保持原样不动**（栈帧大小/偏移不变，H 继续
    被保存/恢复但不再使用）；
  - 否则把 PUSH/POP 列表中的 H 原位替换为 L（寄存器个数不变，栈帧大小与 `[sp,#N]`
    偏移不变；PUSH/POP 宽度若因此由 4 B 变 2 B 自然收益）。
  改写：函数体内所有 H 操作数整体改名为 L（含条件执行前缀指令操作数与 `[rX,#off]`
  基址寄存器；不动标签、不动 `#imm`）。只做「低化」不改函数集合/标签集合。每个命中
  函数最多改一个高寄存器（取出现字节数最大且 L 安全者）。语料 7 函数。
- **R5 PUSH/POP 未用高寄存器裁剪（低寄存器补位）**：函数有唯一入口 `PUSH`（为第一条
  指令）与唯一出口 `POP {..., pc}`（为最后一条指令），两者寄存器列表匹配（lr↔pc）。
  若 PUSH 列表中的高寄存器 H ∈ {r8..r12} 在函数体（除 PUSH/POP）**完全未被引用**：
  把 H 从 PUSH/POP 列表中替换为低寄存器占位 L（优先 r4..r7 中不在列表者，其次 r2/r3
  中不在列表者），保持**寄存器个数不变**（栈帧大小、8 B 调用对齐与 `[sp,#N]` 偏移
  完全不变）；仅当替换后 PUSH/POP 宽度确实下降（原列表含高寄存器、新列表全低寄存器
  +lr/pc，4 B→2 B）时才应用。占位寄存器在入口被保存、出口被恢复（r4..r7 为被调用者
  保存、r2/r3 为调用者保存，均不影响函数体既有语义；函数体不引用该占位寄存器，若
  函数的其他指令引用也不冲突——占位保存/恢复只让原值在出口还原）。语料 10 函数。
- **R6 死栈帧删除/对齐补齐**：函数唯一入口 `PUSH`（可缺省）后紧跟 `SUB sp, sp, #N`
  （N 为十进制立即数），函数末尾紧邻出口 `POP {..., pc}` 之前有对应
  `ADD sp, sp, #N`，且函数体内**无其他任何 sp 引用**（除 PUSH/POP、该 SUB/ADD 外，
  任何指令操作数都不含 sp）、无其他出口（无第二处 `POP {...,pc}`/`BX`/`BLX lr`）：
  - N 是 8 的倍数：直接删除 SUB 与 ADD 两行（栈帧总量仍为 8 的倍数，对齐不变；无
    `[sp]` 访问故偏移无关）；
  - N % 8 == 4：向 16 位 PUSH/POP 列表补 `N/4` 个**未在列表中**的低被调用者保存寄存器
    （r4..r7）作占位，PUSH 列表保持含 lr、POP 保持含 pc，然后删除 SUB 与 ADD 两行。
    改写后栈帧总量 = 原 PUSH 字节数 + N，与原来完全一致（8 B 对齐不变、无 [sp] 访问）。
    例如 `PUSH {lr}; SUB sp,#4; …; ADD sp,#4; POP {pc}` → `PUSH {r4, lr}; …;
    POP {r4, pc}`（每条 PUSH/POP 仍 2 B，净省 2 条 SUB/ADD 共 4 B）。
  语料命中 5 函数（`cortex` 3 个 Cortex 包装函数、`flash` `HAL_FLASH_IRQHandler`、
  `system` `SystemCoreClockUpdate`）。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S191 ON 完整旗标（`ASM_ARM + COMMON + BASE + COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold -fopt-bytefold`）为
**OFF 臂**（5,878 指令 / 14,900 代码字节）；**ON 臂** = OFF 臂 + `-fopt-slimfold`。
主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增、
   不改名函数）；**标签集合不变**（改写不新增/改名标签；前函数缩小只导致 `.Lcf_` 等
   编号位置平移，按既有归一方式校验）。预注册预期 95 TU 代码字节 14,900 → 约
   **14,684 B**（文本层组合模拟净省 216 B，实际以对齐、字面池重排后的三臂实测为准）；
   14,684 / 13,920 ≈ **1.0549×**，**仍不超过 armcc**（差约 764 B）。若实测 <200 B，
   如实记录未达门槛、不放松判据凑数；若实测与预注册模拟有差异，按实际回填并说明。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-slimfold` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S191 ON 臂（5,878 / 14,900 / 241,325）逐字节相同；
   不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下六类改写（按 R1→R6 顺序），未命中
   行逐字节保留；不新增/改名函数与标签：
   - **R1**：`MOV rX, rX`（无条件、无 S、r0..r12）→ 删除该行；
   - **R2**：相邻 `CMP rX, #0; BEQ/BNE .L`（rX r0..r7、非 IT 块内、双路径 flags 死、
     实际宽度后向偏移 0..62 B 偶数）→ 删除 CMP，分支改 `CBZ`/`CBNZ`；
   - **R3**：`.Llit_ps_N: .word 0x00000000` 所有引用为单寄存器 `LDR(/.W)`，按引用寄存器
     高/低与 flags 死活改写为 `MOV rD,#0` / `MOV.W rD,#0` / `MOVW rD,#0`，满足
     「引用增量−4 B≤0」时删去池标签与 `.word` 两行；
   - **R4**：整函数高寄存器 H→未被引用低寄存器 L（H 在 PUSH/POP 列表、L ∈ r2..r7；
     L 为 r2/r3 时 H 不得跨 BL 活跃；L 已在 PUSH/POP 时列表不动，否则原位替换 H），
     函数体操作数中 H 全部改 L；
   - **R5**：唯一 PUSH/POP 对中未用高寄存器 H ∈ r8..r12 原位替换为不在列表中的低
     占位寄存器（保持个数），仅 4 B→2 B 时应用；
   - **R6**：唯一 `SUB sp,sp,#N`/`ADD sp,sp,#N` 且函数体无其他 sp 引用与出口时删除两行
     （N%8==0），或向 PUSH/POP 补 N/4 个 r4..r7 占位并删除两行（N%8==4）。
4. **语义**：可执行夹具覆盖各规则正例与负例（两臂返回值、512 字节 SRAM 快照、sp 一致；
   95 TU 全部编译通过）：
   - R1 正例：产生 `MOV rX,rX`（如拷贝/改名后自拷贝）被删除且返回值一致；负例：
     `MOV rX,rY`（rX≠rY）、`MOVS` 自拷贝（写标志，不匹配）→ 逐字节不变；
   - R2 正例：`CMP rX,#0; BEQ/BNE`（双路径 flags 死、前向 ≤62 B）→ CBZ/CBNZ，分支
     结果与返回值一致；负例：分支后 flags 仍被读、目标超 62 B、CMP #1、rX 高寄存器、
     IT 块内 → 逐字节不变；
   - R3 正例：零常量经池装载（低寄存器 flags 死 / 高寄存器）→ MOV/MOV.W/MOVW，值
     一致；负例：池值为非零、引用被用于比较/地址或池值被两条以上引用导致增量>4 B
     → 不变；
   - R4 正例：函数体用高寄存器而某低寄存器整函数未用且 H 在 PUSH/POP → 整体改名，
     返回值/SRAM/sp 一致；负例：低寄存器均被引用、H 不在 PUSH/POP、H 跨 BL 活跃且仅有
     caller-saved 低寄存器可换 → 不变；
   - R5 正例：PUSH/POP 含未用高寄存器 → 低占位替换后 PUSH/POP 2 B，行为一致（含
     `[sp,#N]` 偏移不变）；负例：高寄存器在函数体被引用、PUSH/POP 不配对、替换后宽度
     不变 → 不变；
   - R6 正例：`PUSH {lr}; SUB sp,#4; BL …; ADD sp,#4; POP {pc}` 与 N=8 倍数死栈帧被删，
     返回值/SRAM/sp 一致；负例：函数体有 `[sp,#N]` 访问、有第二出口、`ADD rX,sp,#N`
     引用 sp → 不变。
5. **裁剪**：`-DARKCC_FEATURE_OPT_SLIMFOLD=0` 时 `-fopt-slimfold` 按名拒绝
   （`C3900U`），`-fno-opt-slimfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S191 ON 产物文本 + 真实 Thumb 宽度解码 + CFG 活跃性/标志数据流，文本改写后重新汇编）

在 S191 ON 的 95 单元 `.s`（5,878 指令 / 14,900 B）上逐规则模拟并重新汇编实测：

| 规则 | 命中 | 单独实测 Δ | 说明 |
|---|---:|---:|---|
| R1 自拷贝删除 | 5 站 | −8 B | `cortex` 1 条 `MOV r0,r0`（`HAL_NVIC_GetPriority`）、`rcc` 4 条（`HAL_RCC_GetSysClockFreq` r0/r1 各 2）；毛 −10 B，1 站被函数对齐吸收 |
| R2 CMP#0→CBZ/CBNZ | 5 站 | −8 B | `dma` `HAL_DMA_IRQHandler` 1（36 B）、`dma` `DMA_CheckFifoParam` 1（42 B）、`rcc` `HAL_RCC_OscConfig` 2（40/56 B）、`rcc` `HAL_RCC_MCOConfig` 1（56 B）；受本汇编器 CBZ 0..62 B 范围限制，超距 7 站被排除 |
| R3 零值字面池消除 | 9 词 / 16 引用 | −36 B | 零池词分布：`hal` 1、`dma` 1、`flash_ex` 1、`rcc` 3（`.Llit_ps_11/18/19`）、`rcc_ex` 1、`ll_utils` 2（`.Llit_ps_7/13`）；引用站 2 B→2 B 或 4 B→4 B，收益来自删除池词 |
| R4 整函数高寄存器改名 | 7 函数 | −100 B | `dma` `HAL_DMA_IRQHandler` r8→r3、`flash` `HAL_FLASH_IRQHandler` r8→r7、`gpio` `HAL_GPIO_Init` r8→r5、`pwr_ex` `HAL_PWREx_ControlVoltageScaling` r8→r3、`rcc` `HAL_RCC_OscConfig` r9→r3、`ll_utils` `LL_mDelay` r8→r4、`ll_utils` `UTILS_EnablePLLAndSwitchSystem` r8→r6；`rcc` `HAL_RCC_MCOConfig` r8 因跨 BL 活跃且仅 r3 空闲被排除（候选 8 → 安全 7） |
| R5 PUSH/POP 高寄存器裁剪 | 10 函数 | −40 B | `cortex` `NVIC_DecodePriority`、`dma_ex` `HAL_DMAEx_MultiBufferStart`、`exti` `HAL_EXTI_SetConfigLine`/`HAL_EXTI_ClearConfigLine`、`flash` `HAL_FLASH_Program_IT`、`flash_ex` `HAL_FLASHEx_OBGetConfig`/`FLASH_OB_UserConfig`、`ll_utils` `LL_RCC_PLL_ConfigDomain_SYS`/`LL_PLL_ConfigSystemClock_HSI`、`system` `SystemCoreClockUpdate`（各 1 个未用高寄存器，4 B→2 B ×2 条） |
| R6 死栈帧删除 | 5 函数 | −20 B | `cortex` `HAL_SYSTICK_Config`/`HAL_NVIC_GetPendingIRQ`/`HAL_NVIC_GetActive`（N=4，`PUSH {lr}`→`PUSH {r4,lr}` 等价改写，各 −4）、`flash` `HAL_FLASH_IRQHandler`（N=64 直接删，−4）、`system` `SystemCoreClockUpdate`（N=40 直接删，−4）；`rcc` `HAL_RCC_MCOConfig` 因有 `ADD r7,sp,#24` 引用 sp 被排除 |
| **合计（组合模拟，重新汇编）** | | **−216 B** | 单独相加 −212 B，组合后对齐/池重排再赚 4 B；0 汇编失败、无单元增长 |

- 组合模拟逐单元代码字节变化（12 单元变化，合计 −216 B；其余 83 单元不变）：
  `hal` 576→572（−4）、`cortex` 876→860（−16）、`dma` 2,000→1,980（−20）、
  `dma_ex` 2,492→2,488（−4）、`exti` 588→580（−8）、`flash` 936→924（−12）、
  `flash_ex` 1,072→1,060（−12）、`gpio` 1,036→980（−56）、`pwr_ex` 364→356（−8）、
  `rcc` 2,104→2,076（−28）、`rcc_ex` 1,028→1,024（−4）、`ll_utils` 836→800（−36）、
  `system_stm32f4xx` 248→240（−8）。
- 综合模拟指令数 5,878→5,858（−20：R2 删 5 条 CMP、R1 删 5 条 MOV、R6 删 10 条
  SUB/ADD）。
- 预注册预期 95 TU 代码字节约 14,900 → 约 14,684 B（1.0549× armcc），**仍不超过
  armcc 13,920 B**；**高于 200 B 门槛**。
- 已评估未纳入本批的候选（避免重复探索）：第 4 条 4 B 逻辑/移位立即数无 Thumb-1
  编码；UBFX 22 条换移位不不窄；MOVW 小立即数 9 条均 flags 活（无 2 B 形态）；MOVW
  重复常量池化/局部字面池重定位（约 18–26 B，收益低且池可达性/重定位复杂）；块内
  高寄存器改名（与 R4 整函数改名重叠，R4 已覆盖可改名段）；MOV 拷贝/栈槽重复装载
  （多为 ABI 参数或 volatile 外设读不可删）；不可达基本块 0 B；尾调用改写约 6 B。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_SLIMFOLD` 自包含文本
层 pass `ark_slimfold_function(AsmBuffer *b, int from, unsigned retmask)`，仿
`ark_bytefold_function`/`lf_prepare`/`lf_apply_stage`/`lf_finish`/`lf_retext` 的函数
行切片/重建结构，复用共享分析工具 `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_target_label`/
`rg_reads_flags`/`rg_writes_flags_def`/`rg_flags_dead_after`；共享分析工具守卫（两处
`#if`）扩展加入 `ARKCC_FEATURE_OPT_SLIMFOLD`。六个 stage 按 R1→R6 固定顺序逐 stage
分析当前行数组、收集改写/删除再统一应用；每个 stage 需要活跃性/标志时按当前行重建
分析（`lf_prepare`）；全部 stage 无改动时整函数文本逐字节不变。

- R1 单行模式：解析 `MOV rX, rX`（无条件、无 S、r0..r12）删除。
- R2 模式匹配相邻 `CMP rX,#0` + `BEQ/BNE .L`，复用 `lf_g_path_safe` 双路径检查，
  按 `rg_width` 计算实际后向偏移（0..62 B 偶数），并检查不在既有 IT 块内。
- R3 按当前函数文本收集 `.Llit_ps_N: .word 0x00000000`（或 `.word 0`）与其引用行，
  依据 `rg_flags_dead_after` 决定 2 B MOV 或 4 B MOV.W/MOVW，满足增量条件时删池行。
- R4/R5/R6 基于 `RFunc` 指令序列做寄存器集合统计（PUSH/POP 解析、主体引用集合、
  BL/BLX 处活跃性来自 `rg_analyse` live-out）与框架指令解析；R4 需校验 L 在体内完全
  未引用（含所有操作数、不含 PUSH/POP）、H 同时在 PUSH/POP 列表中、L 为 r2/r3 时 H
  在所有 BL/BLX 处不活跃；R5/R6 需校验 PUSH/POP 配对、唯一出口、无其他 sp 引用与
  其他出口。
- 配置接线（照 S190/S191 范本）：`ARKCC_FEATURE_OPT_SLIMFOLD`
  （`ARKCC_PROFILE_STM32_MIN` 或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、
  `enable_opt_slimfold`（默认 0）、`-fopt-slimfold`/`-fno-opt-slimfold`、
  `src/main.c` 裁剪 `C3900U` 按名拒绝、`Makefile` 的 `test-slimfold`
  （`tests/run_slimfold_tests.py`）并入 `test` 列表；默认关。调用点：`codegen_arm`
  文本 pass 链中 `ark_bytefold_function` 之后、`ark_cbz_prune_function` 之前
  （`g_config.enable_opt_slimfold && !fn_user_asm`）。
- 汇编器侧：本批预计无汇编器改动；若实现期发现需补门控，按 S190/S191 做法同步更新
  `tests/asm_cases/run_asm_cmp.py` 并如实记录。

## 5. 实测结果（实现后回填，不改 §2 判据）

95 TU 三臂实测（OFF 臂 = S191 ON 完整旗标）：

| 臂 | 指令 | 代码字节 | -S 文本字节 |
|---|---:|---:|---:|
| OFF（不加 `-fopt-slimfold`） | 5,878 | 14,900 | 241,325 |
| `-fno-opt-slimfold` | 5,878 | 14,900 | 241,325 |
| ON（`-fopt-slimfold`） | **5,861** | **14,732** | **241,058** |
| 差值 | −17 | **−168 B（−1.13%）** | −267 |

- **OFF IS OFF**：`-fno-opt-slimfold` 的 95 单元 `-c` 代码字节与 `-S` 文本与 OFF 逐单元
  逐字节相同，且 OFF 与 S191 ON 的 pin（5,878 / 14,900 / 241,325）一致。
- 指令数校验：5,878 − 5（R1 删 MOV）− 2（R2 删 CMP）− 10（R6 删 SUB/ADD）= 5,861；
  R4/R5 只改寄存器宽度不改指令条数。
- **门槛**：净省 **168 B < 200 B**，**未达冻结门槛（差 32 B）**；不追加规则、不放宽判据
  凑数，按预注册仍 **opt-in、默认关、不进推荐配置**。
- **相对 armcc**：14,732 / 13,920 = **1.0583×**（+812 B），**仍未超过 armcc 13,920 B**。

逐单元代码字节变化（10 单元下降，合计 −168 B；其余 85 单元逐字节不变；无单元增长）：

| 单元 | OFF | ON | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 876 | 860 | −16 |
| `stm32f4xx_hal_dma_ex.c` | 2,492 | 2,488 | −4 |
| `stm32f4xx_hal_exti.c` | 588 | 580 | −8 |
| `stm32f4xx_hal_flash.c` | 936 | 924 | −12 |
| `stm32f4xx_hal_flash_ex.c` | 1,072 | 1,064 | −8 |
| `stm32f4xx_hal_gpio.c` | 1,036 | 980 | −56 |
| `stm32f4xx_hal_pwr_ex.c` | 364 | 356 | −8 |
| `stm32f4xx_hal_rcc.c` | 2,104 | 2,088 | −16 |
| `stm32f4xx_ll_utils.c` | 836 | 804 | −32 |
| `system_stm32f4xx.c` | 248 | 240 | −8 |

文本变化 10 单元（内容变化；其中 `dma_ex`/`exti`/`flash_ex`/`gpio`/`pwr_ex`/`ll_utils`
为 2 B 级替换被函数对齐吸收，文本长度不变）：`cortex` 14,521→14,416、`flash`
13,772→13,732、`rcc` 27,901→27,819、`system` 2,828→2,788，其余 6 单元长度不变。
函数集合与标签集合不变（仅 `.Lcf_` 等编号位置平移，按归一校验）。

形态计数（R1→R6 重放逐行匹配，OTHER 0）：**R1=5 / R2=2 / R3=0 / R4=6 / R5=11 /
R6=5**，合计 29 个改写站，逐单元：`cortex` R1 1 + R5 1 + R6 3、`dma_ex` R5 1、
`exti` R5 2、`flash` R4 1 + R5 1 + R6 1、`flash_ex` R5 2、`gpio` R4 1、`pwr_ex`
R4 1、`rcc` R1 4 + R2 2 + R4 1、`ll_utils` R4 2 + R5 3、`system` R5 1 + R6 1。

与 §3 实现前模拟（−216 B）的差异（按实测回填，不放松冻结判据）：

1. **R3 0 命中**（模拟 9 词 / 16 引用 −36 B）：模拟中的零值池词全是前一行 `.arkdatasymw`
   的符号地址占位（池里是重定位符号而非常量 0），实现按冻结语义检查池词前一行
   `.arkdata*` 标记后拒绝改写，语料命中 0；自然 C 的零常量走 `MOV/MOVW`，不落字面池。
2. **R4 命中 6 函数**（模拟 7）：`dma` `HAL_DMA_IRQHandler` 的 r8→r3 因 r8 在
   `BLX r12`/`BLX r5` 处仍活跃、仅有 caller-saved r3 空闲，被冻结 save-live 检查拒绝；
   实际命中：`flash` `HAL_FLASH_IRQHandler` r8→r7、`gpio` `HAL_GPIO_Init` r8→r5、
   `pwr_ex` `HAL_PWREx_ControlVoltageScaling` r8→r3、`rcc` `HAL_RCC_OscConfig` r9→r3、
   `ll_utils` `LL_mDelay` r8→r4、`ll_utils` `UTILS_EnablePLLAndSwitchSystem` r8→r6。
3. **R2 仅 2 站**（模拟 5）：两站均在 `rcc` `HAL_RCC_OscConfig`（两处 `CMP r0,#0; BEQ`
   → `CBZ`）；`dma` 两站因路径含 BLX 被 `lf_g_path_safe` 保守拒绝，`rcc` `MCOConfig`
   及另一 `OscConfig` 站未命中。
4. **R5 命中 11 函数**（模拟 10）：`ll_utils` `UTILS_EnablePLLAndSwitchSystem` 在 R4
   改名后仍留一个未用高寄存器，随后被 R5 命中（R4+R5 组合）；明细：`cortex` 1、
   `dma_ex` 1、`exti` 2、`flash` 1、`flash_ex` 2、`ll_utils` 3、`system` 1。
5. 其余个别单元与模拟差 4 B，以实测为准；总差 48 B 主要来自 R3（−36 B）与 `dma` R4
   被拒及其对齐连带，**未放松任何判据**。

## 6. 门禁与回归（实现后回填）

- `tests/run_slimfold_tests.py`：**全部检查通过（5 项显式 skip）**，覆盖：
  OFF IS OFF（95 单元 `-c`/`-S` 逐字节同）、三臂 pin（5,878/14,900/241,325 →
  5,861/14,732/241,058）、净省 168 B 且如实报告低于 200 B 门槛、1.0583× armcc 未超过、
  10 单元逐项代码/文本变化与无增长、其余 85 单元逐字节不变、函数集合不变、10 改动单元
  双臂 `-c` 一致、冻结形态重放（R1/R2/R4/R5/R6 计数与逐行白名单）、可执行夹具
  （R1/R2/R3/R4/R5/R6 正/负例两臂返回值、512 B SRAM 快照与 sp 一致）、裁剪构建按名
  拒绝 `-fopt-slimfold`（`C3900U`）并接受 `-fno-opt-slimfold`、裁剪关闭时 `-S`
  与全量一致。
- 显式 skip（自然 C 无法构造或语料无站点，如实记录不伪造）：R3 正例（自然 C 零常量不
  落池）、R1 `MOVS` 自拷贝负例、R2 flags-live/CMP #1/高寄存器负例、R4 仅 caller-saved
  且跨 BL 活跃负例（`r12` 跨 BLX 已由 neg4b 覆盖）、R5 不配对 PUSH/POP 负例（已用
  高寄存器拒绝由 r4pos 覆盖）。
- 汇编器：本批无汇编器改动；`tests/asm_cases/run_asm_cmp.py` 回归 identical=12
  differ=0。
- 构建：`arkcc.exe` 使用 UCRT gcc 重建，无新增编译警告。
- 全量 `make test`：`MAKE_EXIT=0`（含新增 `test-slimfold`；唯一既有 `selftest` FAIL
  行为非本批引入）。
- 未提交/未触碰用户既有 WIP；仅提交本批修改/新增文件。
