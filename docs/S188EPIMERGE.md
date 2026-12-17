# S188：尾声合并、尾调用折叠、零比较折叠与自复制删除（`-fopt-epimerge`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S187 `-fopt-cmphoist` 之后，95 TU 代码字节为 **15,588 B**（6,097 指令；armcc `-O2`
基线 13,920 B，仍差 1,668 B / 1.1198×）。在逐指令宽度与寄存分配层面继续大幅缩小的
通道已基本用尽，本批转向**函数骨架与局部冗余**层面的四条安全文本规则，组合为一个
文本层 pass `-fopt-epimerge`，固定顺序执行 E→T→R→S：

- **E 尾声合并**：同一函数多个 `POP {..., pc}` 返回点寄存器表完全相同、尾部形态
  一致（全部紧邻前同为 `ADD sp, sp, #k` 且 k 相同，或全部没有）时，保留最后一个
  返回点作为共享尾声 `.Lepi_<fn>:`，其余返回点改写为 `B .Lepi_<fn>`；每个站点只在
  被替换尾部总宽 ≥4 B 时改写（B 最宽 4 B，保证任何站点不增长）。
- **T 尾调用折叠**：`PUSH {regs, lr}; [纯 r0..r3 setup]; BL target; POP {regs, pc}`
  形态的单调用 wrapper，删除 PUSH/POP 并把 `BL target` 改为 `B target`；wrapper 函数
  符号与 target 函数都保留，不删除任何函数。
- **R 零比较折叠**：4 B 宽 `SUB/ADD rD, rA, rB; CMP rD, #0; BEQ/BNE label` →
  `SUBS/ADDS rD, rA, rB; BEQ/BNE label`（删除 2 B `CMP`，Z 标志与分支结果不变；
  要求分支后两条路径上标志在被读之前必被 `CMP/CMN/TST/TEQ` 或 `ADDS/SUBS` 整组覆盖）。
- **S 自复制删除**：删除 `MOV rD, rD`（Thumb MOV 寄存器形态不改标志，纯空操作）。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、`ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp + -fopt-boolbr + -fopt-reg16 + -fopt-reg16b +
-fopt-cmphoist` 为 **OFF 臂**（S187 ON 臂：6,097 指令 / 15,588 代码字节 /
245,925 文本字节）；**ON 臂** = OFF 臂 + `-fopt-epimerge`。主口径为 `-c` 功能对象
`ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增
   函数）；预注册预期 95 TU 指令数 6,097→6,017（删除 80 条指令：E 改写 B 与原尾部
   同条数、T 删 PUSH/POP 16 条、R 删 39 条 CMP、S 删 4 条 MOV 等，以三臂实测为准）。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-epimerge` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S187 ON 臂（6,097 / 15,588 / 245,925）逐字节
   相同；不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下四类改写（固定顺序 E→T→R→S），
   未命中行逐字节保留；标签集合只允许新增 `.Lepi_<fn>`（其余标签名与含义不变）：
   - **E 尾声合并**：仅对满足以下条件的函数生效——含 ≥2 条 `POP {...pc...}` 返回点；
     函数内无 `BX`/`BLX`/`IT*` 指令；所有 `POP-pc` 的操作数文本完全相同；所有返回点
     尾部形态一致（每个 `POP-pc` 或其紧邻前一行恰好是 `ADD sp, sp, #k` 且 k 相同，
     或全部不是；`ADD` 与 `POP` 之间不得夹标签/指令）；函数切片内不存在 `.Lepi_`
     标签。对除最后一个返回点外的每个站点，计算尾部宽度
     `w = rg_width(POP) + (有 ADD 时 rg_width(ADD))`；仅当 `w ≥ 4` 时改写：有 ADD 则
     删除该 ADD 行，`POP` 行改为 `B .Lepi_<fn>`；无 ADD 则仅把 `POP` 行改为
     `B .Lepi_<fn>`。`w < 4` 的站点保留原样（每站不改写即 0 增长；改写站 B 最宽
     4 B ≤ w，保证不增长）。若至少改写 1 站，在最后返回点的尾部首行（有 `ADD` 则
     在 `ADD` 行前，否则在 `POP` 行前）插入独立一行 `.Lepi_<fn>:` 作为共享尾声，
     其中 `<fn>` 为函数名。最后返回点本身保持原样作为尾声体。
   - **T 尾调用折叠**：函数切片内除函数自身首行标签外无其他标签行；首条指令为
     `PUSH {..., lr}`（不含 `pc`），末条指令为 `POP {..., pc}`（不含 `lr`），两者除
     `lr`/`pc` 外的保存寄存器集合完全相同且顺序一致；中间指令恰好有 1 条
     `BL target`；其余中间指令只允许为：写目标寄存器为 r0..r12 且不在保存寄存器集合
     中的 `MOV/MOVW/MOVT rD, ...`，或 `LSL/LSR/ASR/ADD/SUB/AND/ORR/BIC/EOR rD, rA, #imm`
     且 rD、rA 均为 r0..r3（不在保存寄存器集合）；不含其他访存/分支/`IT`/`BX`/`BLX`
     指令。改写：删除 PUSH 行与 POP 行，`BL target` 行改为 `B target`（保留缩进），
     其余 setup 指令与 `.cfi_*`/`.size`/`.type` 等伪指令原样保留；不删除 target 函数。
     PUSH/POP 至少各 2 B、BL 4 B，改写后 B 最宽 4 B，保证不增长。
   - **R 零比较折叠**：三行指令文本相邻（行号连续，中间无标签/注释），形如
     `SUB rD, rA, rB` 或 `ADD rD, rA, rB`（`rg_width` 必须为 **4**，即 32 位不改标志
     形态），紧跟精确 `CMP rD, #0`（同一 rD），紧跟 `BEQ label` 或 `BNE label`
     （单一目标分支）。改写为 `SUBS/ADDS rD, rA, rB` + `BEQ/BNE label`（删除 `CMP`
     行）；要求分支后的两条后继路径（顺序下一指令与分支目标标签处）上，在任何读标志
     指令之前必定遇到整组标志写者——`CMP/CMN/TST/TEQ` 或 `ADDS/SUBS`（含 16/32 位），
     或到达返回（`POP-pc`/`BX lr`）；遇到 `BL/BLX`、其他部分标志写者（如 16 位逻辑
     运算、`MOVS`、移位）或未知指令即拒绝该站。`SUBS/ADDS` 与 `SUB/ADD` 同宽（4 B），
     删除 2 B `CMP`，每站净省 2 B。
   - **S 自复制删除**：删除助记符精确为 `MOV`、两操作数为同一寄存器 `rD, rD` 的指令行
     （无 `S` 后缀、无条件后缀；Thumb MOV 寄存器形态不改标志）。
4. **语义**：可执行夹具覆盖四类规则的正例与负例：
   - E 正例：同一函数多个相同 `POP-pc` 返回点（带相同 `ADD sp` 或无 ADD、尾部宽 ≥4 B）
     被合并，共享尾声与返回值不变；E 负例：寄存器表不同、尾部形态混合（有无 ADD）、
     存在 `BX`/`IT`、尾部宽 2 B 站点不改写；
   - T 正例：单 BL wrapper（含 `MOVW r1,#imm`/`MOV r0,rX` setup）折叠为 `B target`，
     返回值不变；T 负例：setup 写保存寄存器或内存、多条 BL、函数体含标签时不改写；
   - R 正例：`SUB rD,rA,rB; CMP rD,#0; BEQ` 后接 `CMP` 时折叠，命中/不命中返回值与原
     一致；R 负例：分支后先读标志（如 `BNE`/`BCC`/`ADC`）、`SUB` 为 16 位形态、
     条件非 `BEQ/BNE` 时不改写；
   - S 正例：`MOV r3, r3` 被删除且返回值不变；
   两臂（OFF/ON）返回值、512 字节 SRAM 快照、sp 一致；95 TU 全部编译通过。
5. **裁剪**：`-DARKCC_FEATURE_OPT_EPIMERGE=0` 时 `-fopt-epimerge` 按名拒绝
   （`C3900U`），`-fno-opt-epimerge` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S187 ON 产物 `out.s` 模拟 + 真实汇编复核）

在 S187 ON 的 95 单元 `out.s` 上按 E→T→R→S 规则做文本模拟，并用与 `-c` 相同的
完整旗标重新汇编核对 `code_len`：

| 规则 | 命中 | 说明 | 预期 |
|---|---:|---|---:|
| E 尾声合并 | 46 站改写（27 站因尾宽 2 B 保留） | 10 个单元：u05 2 站全部跳过；u10/u19/u21/u24/u25/u26/u52/u54/u55 的相同返回点合并为 `B .Lepi_<fn>`（u21 函数尾距远时由汇编器自动放宽为 4 B `B.w`） | 约 −132 B |
| T 尾调用折叠 | 8 个 wrapper | u03 `SysTick_Handler`、u10 6 个（`HAL_NVIC_SetPriorityGrouping`/`EnableIRQ`/`DisableIRQ`/`SystemReset`/`SetPendingIRQ`/`ClearPendingIRQ`）、u94 `LL_Init1msTick`（带 `MOVW r1,#1000`） | −48 B（每函数 −6 B） |
| R 零比较折叠 | 39 站 | 全部在 u21 `HAL_DMAEx_MultiBufferStart_IT`（`SUB r7,r4,r9/r6; CMP r7,#0; BEQ` 后接 `CMP r7,r10` 整组写标志） | −80 B |
| S 自复制删除 | 4 站 | u10 1 站、u19 1 站、u54 2 站 | −12 B |
| **组合（E→T→R→S）** | 11 单元代码字节下降 | 其余 84 单元代码字节不变 | **15,588 → 15,316 B（−272 B）** |

- 单元代码字节变化（模拟）：
  - u21 2,684→2,596（−88）；u54 2,244→2,156（−88）；u10 952→912（−40）；
    u19 2,036→2,024（−12）；u55 1,056→1,044（−12）；u52 372→364（−8）；
    u94 932→924（−8）；u03 24→20（−4）；u24 592→588（−4）；u25 948→944（−4）；
    u26 1,100→1,096（−4）；其余 84 单元逐字节不变。
- 指令数 6,097 → 6,017（−80）；模拟文本 245,925 → 244,901（−1,024 B）。
- ON 15,316 / 13,920 = **1.1003×**（+1,396 B），仍**未超过 armcc**；过 **200 B 门槛**
  （余 72 B）。实际数字以三臂实测为准。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_EPIMERGE` 自包含文本层
pass `ark_epimerge_function(AsmBuffer *b, int from)`，仿 S187 `ark_cmphoist_function` 的
函数行切片/重建结构。共享分析工具守卫
`#if ARKCC_FEATURE_OPT_REG16 || ARKCC_FEATURE_OPT_REG16B || ARKCC_FEATURE_OPT_CMPHOIST`
扩展为 `|| ARKCC_FEATURE_OPT_EPIMERGE`，复用 `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reglist_bits`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/
`rg_reads_flags`/`rg_writes_flags_def` 等；S185/S186/S187 自身实现守卫不变。

- 行数组辅助：识别指令行/标签行/伪指令行；按需替换、删除、插入行，最后压缩空行槽；
- `epi_apply_E`、`epi_apply_T`、`epi_apply_R`（自带整组标志写者判定与双后继 BFS
  `epi_flags_dead_after_branch`）、`epi_apply_S` 依次执行；任一规则改了行才标记
  changed，仅在 changed 时重建该函数文本 buffer，未命中行原样搬运；
- 函数名由切片起始的非 `.L` 标签行取得；`.Lepi_<fn>` 已存在则跳过 E。

配置接线（照 S187 范本）：`ARKCC_FEATURE_OPT_EPIMERGE`（`ARKCC_PROFILE_STM32_MIN`
或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、`enable_opt_epimerge`（默认 0）、
`-fopt-epimerge`/`-fno-opt-epimerge`（`src/config.c` 的 `opt-epimerge`/`epimerge`）、
`src/main.c` 裁剪 `C3900U` 按名拒绝、`Makefile` 的 `test-epimerge`
（`tests/run_epimerge_tests.py`）并入 `test` 列表；默认关。

调用点：`codegen_arm` 文本 pass 链中 `ark_cmphoist_function` 之后
（`g_config.enable_opt_epimerge && !fn_user_asm`），`ark_cbz_prune_function` 之前。

## 5. 实测结果

### 5.1 实现期说明与偏差（预注册口径不变）

不改变 §2 冻结的 200 B 门槛、“opt-in 默认关、OFF IS OFF”口径，如实记录实现与模拟的差异：

1. **R 实际 19 站（模拟 39 站）**：预注册模拟把 u21 `HAL_DMAEx_MultiBufferStart_IT` 的全部
   39 个 `SUB r7,r4,r9/r6; CMP r7,#0; BEQ` 站计入，实际只命中 19 站（全部在
   `stm32f4xx_hal_dma_ex.c`）。其余 20 个是 `SUB r7,r4,r6`（r4/r6 全低寄存器），汇编器会把
   `SUB` 编成 16 位 `SUBS`（`rg_width` 判为 2），不满足冻结规则“`rg_width` 必须为 4（32 位
   不改标志形态）”，按冻结判据拒收；pass 未放宽判据。这 20 站在 ON 文本中保留原 16 位
   `SUB` + `CMP` 形态。
2. **实测比模拟多省 36 B**：预注册预期 ON 6,017 指令 / 15,316 B / 244,901 文本 / 1.1003×；
   实测 6,037 指令 / 15,280 B / 244,119 文本 / 1.0977×。原因：R 少命中 20 站（+20 条指令、
   +40 B），而规则改写后后续文本 pass（`cbz_prune` 等）与汇编器重新排布/放宽、`.Lcf_*`
   标签重编号、`.Llit_*` 池重排与 `-fopt-poolshare` 共享池站点变化使实际字节与文本都更小；
   两类效应相加后净多省 36 B。E 46 站 / T 8 站 / S 4 站与模拟一致，以实测为准。
3. **文本字节可在个别单元上升**：E 用 `B .Lepi_<fn>`（4 字节指令 + 标签行）替代 2/4 字节
   `POP {..pc}`，文本长度增加（`stm32f4xx_hal_exti.c` +68、`stm32f4xx_hal_flash.c` +13、
   `stm32f4xx_hal_pwr_ex.c` +83、`stm32f4xx_hal_rcc_ex.c` +51 等），代码字节仍只降不增
   （改写站点满足尾宽 ≥4 B，B 汇编器最宽 4 B；E 标签使汇编器可能把远距 `B` 放宽为 4 B
   `B.w` 的情形已计入“不改写即 0 增长、改写站 B ≤ 尾宽”约束，仅当站点尾宽 4 B 且 B.w 4 B
   相等，不增长）。
4. **负例夹具覆盖范围**：预注册列出的负例中，已用可执行夹具自然覆盖：E 尾部宽 2 B 站点
   保留（`w2dr`，4 返回点低寄存器 16 位 POP，两臂文本与代码逐字节相同）、R 低寄存器 16 位
   `SUB` 且分支为 `BGE`（`nlt`，同时覆盖宽度 2 与非 `BEQ/BNE` 条件，两臂逐字节相同）、
   T 两次调用 / store+调用 / 函数体含标签（`wrap2`/`wrap_save`/`wrap_lab`，块逐字节保留）。
   E 的“寄存器表不同、尾部形态混合（有无 ADD）、含 `BX`/`IT`”与 R 的“分支后先读标志
   （`BCC`/`ADC` 等）”在语料与该构建形态下未自然产出可触发用例，规则实现按冻结条件完整
   校验（未满足即拒绝），测试以形态统计与语料 0 OTHER 为证，如实记为未自然覆盖。
5. **`-fopt-epimerge` 的 E 只在同函数内插入 `.Lepi_<fn>` 标签**：标签名由函数名生成，
   语料 12 个标签（每单元命中函数数 1–2）互不冲突；函数集合不变（T 折叠后 wrapper 的符号
   与 target 函数均保留）。

### 5.2 三臂实测（16 线程，95 TU，0 错误）

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（S187 ON 基线，`-fopt-epimerge` 关） | 6,097 | 15,588 | 245,925 |
| ON（`-fopt-epimerge`） | 6,037 | **15,280** | 244,119 |
| NF（`-fno-opt-epimerge`） | 6,097 | 15,588 | 245,925 |

- ON 相对 OFF **−308 B（−1.98%）**，通过冻结的 **200 B 门槛**（余 108 B）；`-fno-` 与
  OFF 逐字节相同（95/95，文本与代码均 0 差异）。
- ON 15,280 / 13,920 = **1.0977×**（+1,360 B），**仍未超过 armcc**。
- 指令数 6,097 → 6,037（−60）；无单元增长；函数集合与标签集合不变（仅新增 `.Lepi_<fn>`）。
- 11 个单元代码字节下降，其余 84 个单元代码字节逐字节不变（代码下降的 11 个单元文本
  均有变化，其余 84 单元文本亦逐字节相同）：

| 单元 | 代码字节 | 指令 | 文本字节 |
| --- | --- | --- | --- |
| `stm32f4xx_it.c` | 24 → 20（−4） | 11 → 9（−2） | 1,859 → 1,823 |
| `stm32f4xx_hal_cortex.c` | 952 → 912（−40） | 380 → 367（−13） | 15,018 → 14,787 |
| `stm32f4xx_hal_dma.c` | 2,036 → 2,024（−12） | 891 → 890（−1） | 28,921 → 28,873 |
| `stm32f4xx_hal_dma_ex.c` | 2,684 → 2,560（−124） | 1,061 → 1,039（−22） | 48,684 → 47,783 |
| `stm32f4xx_hal_exti.c` | 592 → 588（−4） | 247（不变） | 8,641 → 8,709 |
| `stm32f4xx_hal_flash.c` | 948 → 944（−4） | 381（不变） | 13,863 → 13,876 |
| `stm32f4xx_hal_flash_ex.c` | 1,100 → 1,096（−4） | 447 → 446（−1） | 15,202 → 15,195 |
| `stm32f4xx_hal_pwr_ex.c` | 372 → 364（−8） | 134（不变） | 7,089 → 7,172 |
| `stm32f4xx_hal_rcc.c` | 2,244 → 2,156（−88） | 844 → 825（−19） | 29,137 → 28,375 |
| `stm32f4xx_hal_rcc_ex.c` | 1,056 → 1,044（−12） | 386（不变） | 13,682 → 13,733 |
| `stm32f4xx_ll_utils.c` | 932 → 924（−8） | 343 → 341（−2） | 13,442 → 13,406 |

- 形态统计（逐函数块归一化 diff 分类，11 个文本变化单元合计）：**E_plain = 25、E_add = 21
  （E 合计 46 站）、T = 8、R = 19、S = 4、`.Lepi_` 标签 = 12、OTHER = 0**；每个
  `B .Lepi_X` 都有对应标签，标签名均属函数集合，其余标签集合不变。逐单元：

| 单元 | 形态 |
| --- | --- |
| `stm32f4xx_it.c` | T 1 |
| `stm32f4xx_hal_cortex.c` | S 1、T 6 |
| `stm32f4xx_hal_dma.c` | S 1、E_plain 4、lepi 1 |
| `stm32f4xx_hal_dma_ex.c` | E_plain 1、E_add 3、lepi 2、R 19 |
| `stm32f4xx_hal_exti.c` | E_plain 2、lepi 2 |
| `stm32f4xx_hal_flash.c` | E_plain 1、lepi 1 |
| `stm32f4xx_hal_flash_ex.c` | E_add 1、lepi 1 |
| `stm32f4xx_hal_pwr_ex.c` | E_plain 4、lepi 1 |
| `stm32f4xx_hal_rcc.c` | E_add 17、E_plain 7、lepi 2、S 2 |
| `stm32f4xx_hal_rcc_ex.c` | E_plain 6、lepi 2 |
| `stm32f4xx_ll_utils.c` | T 1 |

- 默认关（opt-in）；裁剪构建按名报 `C3900U`。

## 6. 门禁与回归

- 新增 `tests/run_epimerge_tests.py`（`make test-epimerge`），**33 项全过**：语料 95 TU、
  OFF IS OFF（`-fno-` 文本与 `-c` 代码逐字节同，且逐字节等于 S187 ON pin 6,097 / 15,588 /
  245,925）、OFF/ON 总量 pin（→ 6,037 / 15,280 / 244,119）、−308 B / −1.98% / 过 200 B
  门槛 / 1.0977× 未超 armcc、11 单元逐单元代码与文本 pin、其余 84 单元代码与文本逐字节
  不变、0 增长、函数集合不变、逐函数块归一化 diff 形态分类（E_plain 25 / E_add 21 / T 8 /
  R 19 / S 4 / lepi 12 / OTHER 0，`.Lepi_` 标签与 `B .Lepi_` 一一对应、其余标签集合不变、
  ON `.word` 值集合 ⊆ OFF）、正负例夹具语义（Unicorn 运行两臂返回值、512 B SRAM 快照、
  sp 一致）：
  - E 正例 `e2r`（6 返回点，代码 236 → 228，出现 `B .Lepi_f` 与 `.Lepi_f:`，val=89 一致）、
    E 负例 `w2dr`（4 返回点低寄存器 16 位 POP 宽 2，两臂逐字节同，val=43）；
  - R 正例 `rr`（`SUB r7,r8,r6; CMP r7,#0; BEQ` → `SUBS r7,r8,r6`，代码 592 → 584，val=64）、
    R 负例 `nlt`（低寄存器 `SUB r2,r0,r1; CMP r2,#0; BGE`，两臂逐字节同，val=18）；
  - S 正例 `s3r`（删 1 条 `MOV r0, r0`，代码 184 → 180，val=40）；
  - T 正例 `wrap3`（双 TU `-c --vector-table --reloc-data` + `-link`，`PUSH {r4,lr}/BL target/
    POP {r4,pc}` → `B target`，两臂 val=6、快照与 sp 一致）、T 负例 `wrap2`（两次调用）、
    `wrap_save`（store+调用）、`wrap_lab`（体含标签/分支）块逐字节保留；
  - 裁剪构建 `-DARKCC_FEATURE_OPT_EPIMERGE=0`：`-fopt-epimerge` 按名报 `C3900U` 且含旗标名，
    `-fno-opt-epimerge` rc=0，无旗标 `-S` 与全量构建逐字节一致。
- 全量 `make OS=Windows_NT ... PATH=... -j8 test`：**MAKE_EXIT=0**（124 个 test 目标全过：120 个脚本 + 4 个内联目标，唯一
  FAIL 为既有 `selftest` 反例；新 `test-epimerge` 33 项全过）。
