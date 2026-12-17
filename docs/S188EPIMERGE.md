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

（实现后回填，预注册口径不变）

## 6. 门禁与回归

（实现后回填）
