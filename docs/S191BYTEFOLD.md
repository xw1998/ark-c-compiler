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

**结论**：ON 相对 OFF 95 TU 总代码字节省 **96 B（14,996 → 14,900 B，−0.64%）**，
指令 5,908 → 5,878（−30），文本 241,805 → 241,325 B（−480 B）。**−96 B 低于冻结的
≥200 B 门槛（差 104 B）**；按 §2.1 仍以 **opt-in、默认关**交付，并按预注册不放松
判据、不凑门槛。14,900 / 13,920 = **1.0704×**（+980 B），**仍未超过 armcc**。无单元
代码字节增长，95 单元全部编译通过（errs 0），函数集合不变，标签集合不变（改写只
删行/改寄存器名/分支条件替换，不新增或改名标签）。

### 5.1 三臂读数（95 TU；主口径 `-c` 功能对象 ARKOBJ2 偏移 8..12 的 LE u32 `code_len`）

| 臂 | 指令 | 代码字节 | 文本字节 |
|---|---:|---:|---:|
| OFF（S190 ON：§2 67 旗标 + `-fopt-widthfold`） | 5,908 | 14,996 | 241,805 |
| ON（OFF + `-fopt-bytefold`） | 5,878 | 14,900 | 241,325 |
| NF（OFF + `-fno-opt-bytefold`） | 5,908 | 14,996 | 241,805 |

OFF 与 NF 的 95 单元 `-c` 代码字节与 `-S` 文本逐单元逐字节相同（OFF IS OFF）；不带
旗标即 OFF 臂，既有 pin 不变。

### 5.2 逐单元代码字节变化（5 单元命中，合计 −96 B；其余 90 单元代码字节不变）

| 单元 | OFF | ON | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 884 | 876 | −8 |
| `stm32f4xx_hal_dma.c` | 2,004 | 2,000 | −4 |
| `stm32f4xx_hal_rcc.c` | 2,112 | 2,104 | −8 |
| `stm32f4xx_ll_utils.c` | 908 | 836 | −72 |
| `system_stm32f4xx.c` | 252 | 248 | −4 |
| **合计** | **14,996** | **14,900** | **−96** |

### 5.3 逐单元文本变化（6 单元；`-S` 文本字节）

| 单元 | OFF | ON | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 14,561 | 14,521 | −40 |
| `stm32f4xx_hal_dma.c` | 28,767 | 28,762 | −5 |
| `stm32f4xx_hal_dma_ex.c` | 47,340 | 47,325 | −15 |
| `stm32f4xx_hal_rcc.c` | 27,961 | 27,901 | −60 |
| `stm32f4xx_ll_utils.c` | 13,175 | 12,834 | −341 |
| `system_stm32f4xx.c` | 2,847 | 2,828 | −19 |
| **合计** | **241,805** | **241,325** | **−480** |

其中 `stm32f4xx_hal_dma_ex.c` 只改 1 处 `MOV`（`HAL_DMAEx_MultiBufferStart_IT`
r0,r5），落在对齐函数内，文本减少但代码字节不变；其余 89 单元文本与代码逐字节不变。

### 5.4 规则命中形态（归一化函数 diff：标签集合不变；`OTHER=0`）

| 规则 | 命中 | 站点 |
|---|---:|---|
| B1 ITE 布尔赋值折叠 | 6 | 全在 `stm32f4xx_ll_utils.c`：`LL_PLL_ConfigSystemClock_HSI` r8/r0、`LL_PLL_ConfigSystemClock_HSE` r1×2（4 站 `CMP rD,#1; BEQ/BNE`）、`UTILS_PLL_IsBusy` r1/r0（2 站 `CBZ`→`BNE`） |
| B2 AND #255→UXTB | 3 | `stm32f4xx_hal_cortex.c` `__NVIC_SetPriority` ×2、`stm32f4xx_hal_dma.c` `DMA_CalcBaseAndBitshift` ×1 |
| B3 死 MUL 删除 | 1 | `system_stm32f4xx.c` `SystemCoreClockUpdate` 删 `MUL r6, r2, r3`（4 B） |
| B4 MOV 拷贝消除 | 7 | `cortex` 2（`NVIC_DecodePriority` `MOV r4,r1`→删并把 `AND r1,r4,#7` 改 `AND r1,r1,#7`；`HAL_NVIC_GetPriority` 删 `MOV r1,r0`，`MOV r0,r1`→`MOV r0,r0`）、`dma_ex` 1（`MOV r0,r5`）、`rcc` 4（`HAL_RCC_GetSysClockFreq` `MOV r5,r0` 与 `MOV r7,r1` 各 2 站；改名后留下 `MOV r0,r0`/`MOV r1,r1` 各 2） |
| B5 逻辑三操作数 S 形态重命名 | 1 | `ll_utils` `LL_RCC_PLL_ConfigDomain_SYS` `ORR r0,r6,r5; STR r0,[r4]` → `ORRS r6,r5; STR r6,[r4]` |

### 5.5 实现期偏差与决策（不放松语义与判据）

- **首实现语义缺陷已修复**：初版 B4/B5 拷贝自 `rg16b_rename_ok` 缺少合并点与出口
  校验，实测 −148 B 但错误删除 `MOV r0,r1; BX lr` 返回拷贝并改写 merge 点 web
  （如 `HAL_FLASHEx_AdvOBProgram`、`HAL_DMA_Init` 返回值错误）。已为 `bf_rename_ok`
  补 `npred` 入度与 `bi0` 检查（遇多前驱 merge 块拒绝）以及终端 `POP {..,pc}`/`BX`
  的 `Dlive` 检查，`rg16b_rename_ok` 未动；修复后 −96 B，全部夹具返回值与 SRAM 快照
  一致，95 TU 全过。
- **与 §3 模拟（−104 B → 14,890–14,892）的差异**：实测 −96 B / 14,900 B。预注册
  模拟表中的 `dma` 2 站 B4（`HAL_DMA_Init` r0,r2；`HAL_DMA_DeInit` r4,r0）、`gpio`
  3 站 B4（`HAL_GPIO_DeInit` r5,r2×2、r4,r5）与 `dma` 1 站 B5（`HAL_DMA_Init`
  `ORR r5,r0,r2`）在实际文本上因 merge 点/出口 `rD` 活跃被保守拒绝；实际命中的 B4
  落在 `cortex` 2 站与 `rcc` 4 站。规则计数 pin 仍为 B1=6/B2=3/B3=1/B4=7/B5=1。
  逐单元实测：`cortex` 884→876（−8）、`dma` 2,004→2,000（−4，含对齐）、
  `rcc` 2,112→2,104（−8）、`ll_utils` 908→836（−72，含对齐）、`system` 252→248
  （−4）；`gpio` 代码不变（文本不变，因模拟站全部被拒）。
- **残留自拷贝**：B4 改名后产生 2 B 自拷贝共 5 条——`cortex` 1 条 `MOV r0,r0`、
  `rcc` 4 条（`MOV r0,r0` ×2、`MOV r1,r1` ×2），合法且不增长；本批按冻结的规则
  白名单不新增删除规则，记为后续批次的候选。

### 5.6 夹具（`tests/run_bytefold_tests.py`，Unicorn 可执行：返回值、512 B SRAM 快照、sp 一致）

- B1 正例：`for (i=0;i<4;i++){ u32 b=(p[i]&2u)==2u; if(b==1u) s+=p[i+8]; }`；ON 删除
  `ITE/MOVEQ/MOVNE/CMP r0,#1`、保留 `BNE`，code 188→172 B，value 12。
- B1 负例：`u32 b=(p[0]&2u)==2u; gv+=b; if(b==1u) return 11; return 22;`（ITE 与
  CMP 之间有指令），函数逐字节不变，value 11。
- B2 正例：`u32 x=p[0]&255u; if(x) return 1; return 2;`，`AND r0,r1,#255`→`UXTB r0,r1`，
  code 96→92 B，value 2。
- B4 正例：helper 调用两次 + `main(){ return b4h(ga); }`，删 `MOV r1,r0`、
  `MOV r0,r1`→`MOV r0,r0`，code 120→116 B，value 172。
- B4 负例：`u32 x=p[0]; u32 y=x; gv=x; return y;`（`MOV r0,r1; BX lr` 保留）与
  `return p[0]&4095u;`（`MOVW r0,#4095; AND; MOV r0,r1` 保留），两函数逐字节不变，
  value 14。
- 显式 skip（4 项）：BF-B3 正例（自然 C 在本语料不产生死 4 B `MUL`，语料命中来自前序
  pass）、BF-B5 正例（自然 C 只出二操作数 `ORR/AND`，语料三操作数站来自前序 pass）、
  BF-B2 flags-live 负例（自然 C 在 `AND #255` 后出 `ANDS` 或 `CBZ`，不出非 S `AND`
  后读标志）、BF-B4 merge-point 负例（当前夹具集未自然产生到达多前驱合并点的 `MOV`
  拷贝）。
- 裁剪构建（`-DARKCC_FEATURE_OPT_BYTEFOLD=0`）：`-fopt-bytefold` 报 `C3900U` 按名
  拒绝、`-fno-opt-bytefold` 接受、无旗标 `-S` 文本与全量构建逐字节一致。

## 6. 门禁与回归（实现后回填）

- `tests/run_bytefold_tests.py ./arkcc.exe`（`make test-bytefold`）：**全部通过 +
  4 项显式 skip**；含 OFF/ON/NF 三臂 pin（OFF 5,908/14,996/241,805；ON
  5,878/14,900/241,325；净省 96 B；1.0704× armcc；门槛不足如实记录）、逐单元代码/
  文本变化 pin、OFF IS OFF、函数集合不变、6 个变化单元的文本形态分类
  （B1/B2/B3/B4/B5 only，OTHER=0）、规则计数 pin B1=6/B2=3/B3=1/B4=7/B5=1、正负
  夹具、裁剪构建 3 项。
- `tests/asm_cases/run_asm_cmp.py --arkcc ./arkcc.exe --gnu-bin
  /d/AItools/msys2/msys64/ucrt64/bin`：`identical=12 differ=0`（10 份用例逐指令解码
  一致、`SWITCH_CASES` 20 ok、refusals 15 ok）。
- 全量 `make ... -j8 test`：**`MAKE_EXIT=0`**，所有目标通过（含 `run_bytefold_tests.py`
  全部通过+4 skip）；唯一既有 FAIL 为 `selftest` 既有反例（第 561 行），非本批引入。
- **构建环境注意**：`arkcc.exe` 需用 UCRT gcc（`cc` 解析到 `msys64/ucrt64/bin/cc`）构建。
  若 PATH 先命中 MSYS `/usr/bin/cc`（MSYS 运行时版 gcc），产物依赖 `msys-2.0.dll`，
  传给编译器的中文路径 argv 变为 UTF-8，而既有测试 pin 是按原生 UCRT 构建（GBK
  `argv` 路径字节口径，`tests/run_bytefold_tests.py` 的文本 pin 同口径）记录的，会
  造成既有 gvn/boolfold/chainfold/brclean/bittest/regbirth 等文本总数假红（每 TU
  差 2 字符 / 6 UTF-8 字节，指令数不变）。本批最终用 UCRT gcc 重建 `arkcc.exe` 后，
  全量 `make test` 通过；`tests/run_bytefold_tests.py` 文本 pin 已按该原生口径回填
  （OFF 241,805 / ON 241,325，逐单元 +2 字符）。
- 改动文件清单：`include/arkcc_config.h`、`include/config.h`、`src/config.c`、
  `src/main.c`、`Makefile`、`src/backend/arm/backend_arm.c`、
  `tests/run_bytefold_tests.py`、`docs/S191BYTEFOLD.md`/`.en.md`、
  `docs/PHICOAL.md`/`.en.md`、`docs/DEBT.md`/`.en.md`。11 个用户 WIP 测试与未跟踪
  文件未动。
- **结论重申**：−96 B < 200 B 门槛，按预注册以 opt-in、默认关交付，不放松正确性
  去凑门槛；14,900 B / armcc 13,920 B = 1.0704×，**仍未超过 armcc**。
