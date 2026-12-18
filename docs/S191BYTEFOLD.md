# S191：字节折叠——ITE 布尔赋值折叠、AND #255→UXTB、死 MUL 删除、MOV 拷贝消除、逻辑三操作数 S 形态重命名（`-fopt-bytefold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S190 `-fopt-widthfold` 之后，95 TU 代码字节为 **14,996 B**（5,908 指令；armcc `-O2`
基线 13,920 B，仍差 1,076 B / 1.0773×）。本批继续在**函数文本层**寻找新的安全
peephole 通道，组合为一个按固定顺序执行的自包含文本层 pass `-fopt-bytefold`
（在 `ark_widthfold_function` 之后、`ark_cbz_prune_function` 之前运行），含五个
stage：

- **B1 ITE 布尔赋值折叠**：`ITE <cond>; MOV<cond> rD, #1; MOV<!cond> rD, #0`
  （cond ∈ {EQ, NE}，两条 MOVcc 目标均为同一 rD（r0..r12，不含 sp/lr/pc；低寄存器 2 B、高寄存器 4 B）、
  首条 MOVcc 条件等于 cond 并写 #1、次条为相反条件并写 #0；ITE 区块内无其他指令），其后消费者为
  - (a) `CMP rD, #1; BEQ/BNE .L`（CMP 与分支之间只允许标签/伪指令），或
  - (b) `CBZ/CBNZ rD, .L`。
  要求：ITE 之前的紧邻指令（二者之间无标签/伪指令以外的指令）写标志（语料中均为
  `CMP`）；rD 在消费者分支指令处不活跃（不在该指令 live-out）；消费者分支指令处
  flags 死亡（两条后继路径均安全）；ITE 不位于既有 IT 块内。改写：删除 ITE、两条
  MOVcc 与（若有）`CMP rD, #1`，把消费者分支替换为 `B<cond'> .L`，其中 cond' 为原
  分支被采取的条件：`CMP #1; BEQ` → `B<cond>`，`CMP #1; BNE` → `B<inv(cond)>`，
  `CBZ` → `B<inv(cond)>`，`CBNZ` → `B<cond>`。每站净省 10–14 B（ITE 2 + 两条
  MOVcc 2/4 + CMP #1 4，分支替换同宽），语料 6 站合计 −72 B。
- **B2 AND #255→UXTB**：`AND rD, rS, #255`（4 B 修改立即数形式，无 S 后缀，rD/rS
  低寄存器 r0..r7），该站 flags 死亡 → `UXTB rD, rS`（2 B；UXTB 写 N/Z 标志，故要求
  flags 死亡）。净省 2 B。
- **B3 死 MUL 删除**：`MUL rD, rA, rB`（4 B 三操作数 32 位非 S 形式），rD 在该指令
  处不活跃（不在 live-out）→ 删除该行；32 位非 S `MUL` 不写标志。净省 4 B。
- **B4 MOV 拷贝消除**：2 B 低-低 `MOV rD, rS`（rD≠rS、无条件、无 S），rS 在该指令处
  不活跃（不在 live-out）→ 删除该行，并把 rD 的活跃 web 内所有使用改名为 rS；web
  校验（同一基本块/跨块 BFS，遇 rS 或 rD 重定义、合并点、函数出口按返回掩码检查
  rD 是否仍活跃、未处理指令凡提及 rD/rS 一律保守拒绝）与既有 `rg16b_rename_ok`
  同源。低-低 `MOV` 不写标志。每站毛省 2 B。
- **B5 逻辑三操作数 S 形态重命名**：4 B `AND/ORR/BIC/EOR rD, rA, rB`（三个寄存器
  均 r0..r7，rD≠rA），rA 在该指令处不活跃，该站 flags 死亡 → 改写为二操作数
  `ANDS/ORRS/BICS/EORS rA, rB`（2 B；Thumb-1 S 形态写标志，故要求 flags 死亡），
  再把 rD→rA 按 B4 同源的 web 校验改名。净省 2 B 毛省（加改名）。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S190 ON 完整旗标（`ASM_ARM + COMMON + BASE + COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold -fopt-widthfold`）为 **OFF 臂**
（5,908 指令 / 14,996 代码字节）；**ON 臂** = OFF 臂 + `-fopt-bytefold`。主口径为
`-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增、
   不改名函数）；**标签集合不变**（`.Lcf_<from>_<n>` 编号允许随前函数缩小平移，测试
   归一并另验标签集合）。预注册预期 95 TU 代码字节约 14,996→约 14,892 B（文本层
   模拟净省 104 B，实际以对齐、字面池重排后的三臂实测为准）；14,892 / 13,920 ≈
   1.0698×，**仍不超过 armcc**。若实测 <200 B，如实记录未达门槛、不放松判据凑数。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-bytefold` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S190 ON 臂（5,908 / 14,996）逐字节相同；不加
   旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下五类改写（按 B1→B5 顺序），未命中
   行逐字节保留；不新增/改名函数与标签：
   - **B1**：三行 ITE 布尔赋值块（`ITE EQ|NE` + 两条相反条件的
     `MOVEQ/MOVNE` 写同一 rD（r0..r12）的 #1/#0）与其后消费者分支，满足 §1 前置
     （前一条指令写标志、之间无标签、rD 在消费者分支处不活跃、分支站 flags 死亡、
     不在已有 IT 块内），替换为单条 `B<cond'> .L`（删除 ITE、两条 MOVcc 与可选
     `CMP rD,#1`）；条件映射见 §1。
   - **B2**：`AND rD, rS, #255`（低-低、无 S）且该站 flags 死亡 → `UXTB rD, rS`。
   - **B3**：`MUL rD, rA, rB`（4 B）且 rD 不在该指令 live-out → 删除该行。
   - **B4**：`MOV rD, rS`（2 B、低-低、rD≠rS）且 rS 在该指令不活跃、web 校验通过
     → 删除该行并把 rD→rS 改名。
   - **B5**：`AND/ORR/BIC/EOR rD, rA, rB`（4 B、三寄存器低、rD≠rA）且 rA 在该指令
     不活跃、该站 flags 死亡、web 校验通过 → 改 `ANDS/ORRS/BICS/EORS rA, rB` 并把
     rD→rA 改名。
4. **语义**：可执行夹具覆盖各规则正例与负例（两臂返回值、512 字节 SRAM 快照、sp
   一致；95 TU 全部编译通过）：
   - B1 正例：比较后经 ITE/MOV 物化布尔值再 `CMP #1; BEQ`（及 CBZ 形态）分支，两臂
     改写后走同一分支、返回值与 SRAM 快照一致；负例：分支后 flags 仍被读取、或 rD
     在分支后仍被使用、或 ITE 前紧邻不是写标志指令 → 逐字节不变；
   - B2 正例：`(x & 255)` → `UXTB`，边界值 0/1/127/128/255 结果一致；负例：AND 后
     flags 被使用（条件分支读 Z）、rD/rS 为高寄存器、立即数≠255 → 逐字节不变；
   - B3 正例：死 `MUL` 结果未被使用被删，返回值不变；负例：结果被使用、两操作数
     16 位 `MUL` → 不变；
   - B4 正例：拷贝后被使用被消除并改名，结果一致；负例：源 rS 在该指令 live-out、
     web 内源被重定义、名字冲突 → 不变；
   - B5 正例：不同目标的三操作数 `ORR` 且首源死、flags 死 → `ORRS` + 改名，结果
     一致；负例：flags 活、首源仍活跃、含高寄存器 → 不变。
5. **裁剪**：`-DARKCC_FEATURE_OPT_BYTEFOLD=0` 时 `-fopt-bytefold` 按名拒绝
   （`C3900U`），`-fno-opt-bytefold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S190 ON 产物 `out.s` 扫描，真实 Thumb 宽度解码 + CFG 活跃性/标志数据流，合并文本层模拟后重汇编）

在 S190 ON 的 95 单元 `out.s`（5,908 指令 / 14,996 B）上逐站模拟 B1–B5 组合并
重汇编实测：

| 规则 | 命中 | 预期 | 说明 |
|---|---:|---:|---|
| B1 ITE 布尔赋值折叠 | 6 站 | −72 B | 全在 `stm32f4xx_ll_utils.c`：r8 1、r0 2、r1 3（4 站 CMP#1+分支、2 站 CBZ）；另 2 站 ITE 因 rD 在消费者后仍活跃被排除（`LL_SetFlashLatency` r1、`UTILS_EnablePLLAndSwitchSystem` r1） |
| B2 AND #255→UXTB | 3 站 | −6 B | `stm32f4xx_hal_cortex.c` 2（`__NVIC_SetPriority`）、`stm32f4xx_hal_dma.c` 1（`DMA_CalcBaseAndBitshift`） |
| B3 死 MUL 删除 | 1 站 | −4 B | `system_stm32f4xx.c` `SystemCoreClockUpdate` `MUL r6, r2, r3` |
| B4 MOV 拷贝消除 | 7 站 | 毛 −14 B | `dma` 2（`HAL_DMA_Init` r0,r2；`HAL_DMA_DeInit` r4,r0）、`dma_ex` 1（`HAL_DMAEx_MultiBufferStart_IT` r0,r5）、`gpio` 3（`HAL_GPIO_DeInit` r5,r2 ×2、r4,r5）、`rcc` 1（`HAL_RCC_ClockConfig` r4,r0，被对齐吸收，净 0） |
| B5 逻辑 S 形态重命名 | 2 站 | 毛 −4 B | `dma` `HAL_DMA_Init` `ORR r5,r0,r2`→`ORRS r0,r2`；`ll_utils` `LL_RCC_PLL_ConfigDomain_SYS` `ORR r0,r6,r5`→`ORRS r6,r5` |
| **合计（重汇编模拟）** | | **−104 B** | 14,996 → **14,890 B**（含对齐收益；0 汇编失败、无单元增长） |

- 模拟逐单元变化（6 单元代码字节变化，合计 −104 B）：`cortex` 884→880（−4）、
  `dma` 2,004→1,996（−8）、`dma_ex` 2,492→2,488（−4）、`gpio` 1,036→1,024（−12）、
  `ll_utils` 908→836（−72）、`system_stm32f4xx` 252→248（−4）；`rcc` 2,112 不变
  （1 站 B4 命中被对齐吸收，文本有变、字节不变）；其余 88 单元逐字节不变。
- 预期 95 TU 代码字节约 14,996 → 约 14,890–14,892 B（约 1.0698×）；**仍不超过
  armcc**；**低于 200 B 门槛**（预计差约 96 B），按预注册如实以 opt-in、默认关交付，
  实际以三臂实测为准。
- 扫描已排除的候选（不作为本批规则）：
  - `.arkdata` 标记的 `MOVW→MOV`（9 站，在 `__arkcc_init_globals`，账面可省 18 B）：
    这 9 条 MOVW 前全部带 `.arkdata` 伪指令，是链接器要改写的重定位站点（reloc
    type 6，加 data delta）；后端注释明确 “The MOVW/MOVT pair is forced in the
    marked case: a 16-bit MOV has no halfword for the linker to patch”，改成 16 位
    MOV 会破坏重定位语义 → 因重定位/ABI 正确性排除（也是 S190 W-H 0 命中的原因）；
  - 立即数移位窄化（4 B `LSL/LSR/ASR` 共 43 条，可窄化低-低立即数形式 0 站）；
  - `ADD/SUB` 立即数窄化（0 站）、逻辑子操作数交换（0 新站）；
  - 4 B `LDR/STR` 形态：`LDR imm_hi 76`、`LDR ? 65`、`STR reg_hi 16`、`LDR idx 15`、
    `STR imm_hi 10`、`LDRSH imm 8`（低-低 `[rB,#0]`/`[rB,#8]` 但 Thumb-1 LDRSH
    无立即数形式，不可窄化）、`LDR reg_hi 4` 等，无可用 Thumb-1 形态；
  - `B→next`（0 站）、`LSL #0`（0 站）、`UBFX→LSRS`（无更优宽度）、高寄存器重分配
    （须跨函数重着色）；
  - 字面池去重 / 单引用池 / 池条目 16 位 / 常量池化 / 局部池复制（收益约 6–50 B，
    复杂度过高或收益过小）。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_BYTEFOLD` 自包含文本
层 pass `ark_bytefold_function(AsmBuffer *b, int from, unsigned retmask)`，仿
`ark_widthfold_function`/`lf_prepare`/`lf_apply_stage`/`lf_finish`/`lf_retext` 的
函数行切片/重建结构，复用共享分析工具 `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_target_label`/
`rg_reads_flags`/`rg_writes_flags_def`/`rg_flags_dead_after`；共享分析工具守卫（两处
`#if`）扩展加入 `ARKCC_FEATURE_OPT_BYTEFOLD`。B1–B5 按固定顺序逐 stage 分析当前
行数组、收集改写/删除，再统一应用；全部 stage 无改动时整函数文本逐字节不变。

- B1 为四行块模式匹配（ITE + MOVcc + MOVcc + 可选 CMP + 分支），校验前置写标志
  指令紧邻、标签/伪指令允许但不得有分支或其他指令插入、rD live-out 与分支站 flags
  死亡；不在既有 IT 块内改写。
- B2/B3 为单行模式（B2 校验低-低 + flags 死亡；B3 校验 4 B 且 rD 不活跃）。
- B4/B5 需要 web 改名，实现为自包含 BFS web 校验（与 `rg16b_rename_ok` 同源：
  基本块内顺序 + 分支汇合、按返回掩码处理出口 r0..r3、遇无法判定指令含 rD/rS 一律
  保守拒绝）。
- 配置接线（照 S190 范本）：`ARKCC_FEATURE_OPT_BYTEFOLD`（`ARKCC_PROFILE_STM32_MIN`
  或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、`enable_opt_bytefold`（默认 0）、
  `-fopt-bytefold`/`-fno-opt-bytefold`、`src/main.c` 裁剪 `C3900U` 按名拒绝、
  `Makefile` 的 `test-bytefold`（`tests/run_bytefold_tests.py`）并入 `test` 列表；
  默认关。调用点：`codegen_arm` 文本 pass 链中 `ark_widthfold_function` 之后、
  `ark_cbz_prune_function` 之前（`g_config.enable_opt_bytefold && !fn_user_asm`）。
- 汇编器侧：S190 已无条件放开 `ORRS/BICS/EORS`，本批预计无汇编器改动（若实现期
  发现需补门控，按 S190 做法同步更新 `tests/asm_cases/run_asm_cmp.py` 并如实记录）。

## 5. 实测结果（实现后回填，不改 §2 判据）

（待实现后回填三臂读数、逐单元代码/文本变化、规则命中形态、实现期偏差与夹具。）

## 6. 门禁与回归（实现后回填）

（待回填 `tests/run_bytefold_tests.py`、`run_asm_cmp.py`、全量 `make test` 结果与
改动文件清单。）
