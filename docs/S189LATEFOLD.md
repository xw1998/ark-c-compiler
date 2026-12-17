# S189：收尾折叠——装载零扩展合并、死 MOV/拷贝传播、零索引简化、常量折叠、双路径安全 CBZ 再扫与空 B 删除（`-fopt-latefold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S188 `-fopt-epimerge` 之后，95 TU 代码字节为 **15,280 B**（6,037 指令；armcc `-O2`
基线 13,920 B，仍差 1,360 B / 1.0977×）。本批继续在**函数文本层**寻找新的安全
peephole 通道，组合为一个按固定顺序执行的自包含文本层 pass `-fopt-latefold`
（在 `ark_epimerge_function` 之后、`ark_cbz_prune_function` 之前运行），含八个 stage：

- **LF-A 装载零扩展合并**：相邻指令行 `LDRB rS, <addr>; UXTB rD, rS` 改为单条
  `LDRB rD, <addr>`；`LDRH rS, <addr>; UXTH rD, rS` 改为单条 `LDRH rD, <addr>`。
  两条装载本身已把结果零扩展，随后的 `UXTB/UXTH` 只做冗余掩码；合并后 rS 不再被写，
  要求 rS 在被删扩展指令后不活跃（或 rD==rS 时直接删除冗余扩展）。
- **LF-B 死寄存器 MOV 删除**：`MOV rD, rS`（rD≠rS）在 rD 不活跃且标志死亡时删除。
- **LF-C 死 MOV 拷贝传播**：同一基本块内 `MOV rD, rS`（标志死亡）后，若直到 rD 被
  重写 / rS 被写 / 块尾之前所有对 rD 的读用法都能改成 rS 且不增宽、停止点 rD 不活跃，
  则改写这些用法并删掉 MOV。
- **LF-D sp 零偏移加法**：`ADD rD, sp, #0` 改为 `MOV rD, sp`。
- **LF-E 零索引加载简化**：
  - E1 块内 `MOV rZ, #0` 的首次使用是 `MEM rT, [rB, rZ]`（或 `[rB, rZ, LSL #k]` 形态）
    且 rZ 在该访存后不活跃：删 MOV，改为 `MEM rT, [rB]`；
  - E2 紧邻 `MOV rZ, #0; LSL rI, rZ, #k; MEM rT, [rB, rI]`（rZ 在 LSL 后死、rI 在 MEM
    后死、MOV 与 LSL 后标志均死亡）：删前两条，改为 `MEM rT, [rB]`。
- **LF-F 常量折叠**：
  - F1 `MOV rZ,#imm; ...; CMP rZ, rX; BEQ/BNE`（rZ 首用即该 CMP、CMP 后 rZ 死）→
    删 MOV，改为 `CMP rX, #imm`（仅 BEQ/BNE，Z 标志对相等对称）；
  - F2 `MOV/MOVW rZ,#imm; ...; CMP rX, rZ` → 删 MOV，改为 `CMP rX, #imm`；
  - F3 `MOV/MOVW rZ,#imm; ...; ADD/SUB rD, rX, rZ` 或 `AND/ORR/BIC/EOR rD, rZ` →
    删 MOV，改为对应立即数形态。
  所有折叠都要求新立即数可被对应指令编码（`thumb_imm12_a` 或 16 位 0..255、
  `ADD/SUB` 允许 0..4095 的 ADDW/SUBW 形态），且净省 >0。
- **LF-G 双路径安全 CBZ 再扫**：在收尾折叠之后的最终文本上再扫
  `CMP rX, #0` + `BEQ/BNE .Llabel`，要求分支后**两条后继路径**（顺序下一指令与目标
  标签处）上标志都在首次读标志之前被整组标志写者覆盖（或到达返回/调用），区域保守
  上界 ≤64 B，融合为 `CBZ/CBNZ` 并删 `CMP`。不复用 S188 单向 `cbz_flags_dead` 的路径
  检查（只沿着 fall-through/无条件 B 走，不检查分支目标路径）。
- **LF-H 空 B 删除**：无条件 `B .Llabel` 的直接下一有效行就是 `.Llabel:` 时删除 B。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、`ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist
-fopt-epimerge` 为 **OFF 臂**（即 S188 ON：6,037 指令 / 15,280 代码字节 / 244,119
文本字节）；**ON 臂** = OFF 臂 + `-fopt-latefold`。主口径为 `-c` 功能对象 `ARKOBJ2`
偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增
   函数）；预注册预期 95 TU 代码字节约 15,280→约 15,032 B（保守净省约 248 B 理论值，
   实际以对齐、字面池重排后的三臂实测为准）。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-latefold` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S188 ON 臂（6,037 / 15,280 / 244,119）逐字节相同；
   不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下八类改写（按 LF-A→LF-H 顺序），
   未命中行逐字节保留；不新增/改名函数与标签（LF-G 只把 `CMP+BEQ/BNE` 改写成
   `CBZ/CBNZ`，LF-H 只删空 B）：
   - **LF-A**：`LDRB rS, <addr>` 紧跟 `UXTB rD, rS`（相邻指令行，中间可夹 `.loc` 等
     伪指令但不得有标签/代码）：rD==rS 时删 `UXTB`；rD≠rS 时要求 rS 在 `UXTB` 后
     不活跃，改 `LDRB` 目标为 rD 并删 `UXTB`，且
     `rg_width(旧 LDRB) + rg_width(UXTB) − rg_width(新 LDRB) > 0`。`LDRH rS, <addr>`
     紧跟 `UXTH rD, rS` 同理（只处理 `UXTB`/`UXTH`，不处理 SXTB/SXTH/SXTH）。
   - **LF-B**：`MOV rD, rS`（两操作数均为 r0..r15 寄存器，rD≠rS，助记符精确 `MOV`、
     无 S/条件后缀）：`rD` 不在该指令 live-out 中且 `rg_flags_dead_after(idx)` 为真，
     删除该行。
   - **LF-C**：`MOV rD, rS`（同 LF-B 形态，`rg_flags_dead_after` 为真）：同一基本块内
     向后扫到 rD 被写、rS 被写、分支/调用或块尾；只允许把 rD 作为**纯读**操作数
     （目标寄存器不是 rD、不是分支/调用/访存写目标）的指令改为读 rS，每次改写都要求
     `rg_width` 不增大；任意 rD 出现为纯写目标、访存加载目标、`POP` 目标或未知/分支/
     条件指令都放弃该站；到停止点时 rD 不活跃（live-out 不含 rD 或已死），至少改写
     1 处用法，删掉 MOV。
   - **LF-D**：`ADD rD, sp, #0`（3 操作数，第二为 `sp`，第三为 `#0`）改为
     `MOV rD, sp`，要求 `rg_width(新) < rg_width(旧)`。
   - **LF-E**：E1 `MOV rZ, #0`（rZ=r0..r7、无 S/条件）标志死亡，同一基本块内 rZ 的
     首次出现为 `LDR/STR/LDRB/STRB/LDRH/STRH rT, [rB, rZ]` 或
     `[rB, rZ, LSL #k]`（其间无写 rZ、无标签/分支），该访存后 rZ 不活跃且
     `rg_width(改后) ≤ rg_width(访存原宽) + 0`（净省 = `rg_width(MOV) + 原访存宽 −
     新访存宽 > 0`）→ 删 MOV、访存改为 `[rB]`。E2 紧邻三行指令 `MOV rZ, #0`、
     `LSL rI, rZ, #k`（k=1..31）、`LDR/STR/LDRB/STRB/LDRH/STRH rT, [rB, rI]`（中间
     无标签/分支/伪指令外的行）：rZ 在 LSL 后不活跃、rI 在访存后不活跃、MOV 与 LSL
     后标志均死亡 → 删前两条、访存改为 `[rB]`，净省>0。
   - **LF-F**：F1/F2/F3 均要求 MOV/MOVW 后标志死亡、同一基本块、MOV 与消费者之间
     无标签/分支且 rZ 首用就是该消费者、中间不写 rZ、消费者后 rZ 不活跃；F1 要求
     消费者后紧邻 `BEQ/BNE .Llabel` 且 rX 为 r0..r7、`#0` 判定按 Z 标志；所有新立即数
     必须由 `thumb_imm12_a()` 编码（16 位 0..255 或 32 位修正立即数；`ADD/SUB` 也
     允许 0..4095 的 ADDW/SUBW 立即数），且
     `rg_width(MOV) + rg_width(旧消费者) − rg_width(新消费者) > 0`。F1 只允许
     `BEQ/BNE`；F3 只允许 3 操作数 `ADD/SUB rD, rX, rZ` 与 2 操作数逻辑
     `AND/ORR/BIC/EOR rD, rZ`（前者改 `rD, rX, #imm`，后者改 `rD, rD, #imm`）。
   - **LF-G**：`CMP rX, #0`（rX=r0..r7）紧跟 `BEQ/BNE .Llabel`（同一函数、前向标签），
     `1 ≤ ninstr` 且中间代码保守上界（每条指令按 4 B、字面量加载按 8 B 计）≤64 B；
     分支后两条路径（fall-through 与标签处）上，在任何读标志指令之前必遇整组标志
     写者（`CMP/CMN/TST/TEQ` 或 `ADDS/SUBS`），或到达返回（`POP-pc`/`BX lr`）/
     调用（`BL`：AAPCS 不保留 NZCV，视为标志死亡）；遇其他部分标志写者、条件指令、
     条件分支、未知指令或超过步数预算即拒绝。融合为 `CBZ/CBNZ rX, .Llabel` 并删 CMP。
   - **LF-H**：无条件 `B .Llabel`（目标以 `.` 开头）删除当且仅当其后下一条非空/
     非伪指令行是 `.Llabel:`（中间无指令/其他标签/数据）。
4. **语义**：可执行夹具覆盖八类规则的正例与负例（两臂返回值、512 字节 SRAM 快照、sp
   一致；95 TU 全部编译通过）：
   - LF-A 正例：`LDRB r1,[r0]; UXTB r2,r1` / `LDRH r1,[r0]; UXTH r2,r1` 合并为
     单条装载、返回值一致；负例：UXTB 源仍活跃、SXTB/SXTH 不合并；
   - LF-B 正例：死亡 `MOV r3,r2` 删除，返回值不变；负例：r3 后续被使用或标志活不删；
   - LF-C 正例：`MOV r4,r1` 后 r1 仅作为 CMP/ADD 的源被读，改成直接读 r1、删 MOV；
     负例：r4 有纯写目标的使用、r1 中途被重写、改写会增宽时不传播；
   - LF-D 正例：`ADD r1, sp, #0` → `MOV r1, sp`，sp 值与返回值一致；负例：`#4` 不动；
   - LF-E 正例：`MOV r7,#0; LSL r1,r7,#2; LDR r0,[r5,r1]` → `LDR r0,[r5]`；
     负例：r1 后续仍活跃、MOV 后标志被读时不改；
   - LF-F 正例：`MOV r6,#65536; ADD r5,r4,r6` → `ADD r5,r4,#65536`、`MOV r5,#0;
     CMP r5,r7; BEQ` → `CMP r7,#0; BEQ` 返回值一致；负例：不可编码立即数（5000 /
     32704 / 4095）不折、后续 rZ 仍活跃不折；
   - LF-G 正例：`CMP r7,#0; BEQ .Lx` 后两条路径标志均被覆盖时融合为 CBZ；负例：
     目标路径直接读标志（`BNE` 或 ADC）或区域超 64 B 时不融合；
   - LF-H 正例：`B .Lx` 紧邻 `.Lx:` 被删；负例：中间有指令时不删。
5. **裁剪**：`-DARKCC_FEATURE_OPT_LATEFOLD=0` 时 `-fopt-latefold` 按名拒绝
   （`C3900U`），`-fno-opt-latefold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S188 ON 产物 `out.s` 扫描，基于真实指令宽度解码与 CFG 活跃性）

在 S188 ON 的 95 单元 `out.s`（6,037 指令 / 15,280 B）上用真实 Thumb 首半字宽度
解码 + CFG 活跃性/标志数据流扫描，按冻结规则逐条模拟：

| 规则 | 命中 | 说明 | 预期 |
|---|---:|---|---:|
| LF-A `LDRB+UXTB` | 30 站 | u04、u10（`HAL_MPU_ConfigRegion` 连续 20+）、u19、u21、u24、u25、u26、u32、u54 等 | −60 B |
| LF-A `LDRH+UXTH` | 7 站 | u26 `stm32f4xx_hal_flash_ex.c` 的 7 个 OB/FLASH 函数（另 1 站源寄存器仍活跃被拒） | −14 B |
| LF-B 死 MOV 删除 | 36 站 | u05 5 站、u19、u21、u24、u25、u26、u32、u54、u55 等（另有 3 站标志活不删） | −72 B |
| LF-C 拷贝传播 | 8 站 | u10 2、u19 1、u54 5（均为 `MOV r4,r0`/`r1,r0`/`r5,r0`/`r7,r1` 后紧跟一次纯读用法） | −16 B |
| LF-D `ADD sp,#0` | 2 站 | u00 `MX_GPIO_Init`、u01 `SystemClock_Config` | −4 B |
| LF-E1 零索引直接 | 2 站 | u21（`MOV r0,#0; LDR r7,[r7,r0,LSL #2]` → `[r7]` 等） | −6 B |
| LF-E2 零移位链 | 2 站 | u21 `HAL_DMAEx_MultiBufferStart_IT` 两处 `MOV r7,#0; LSL r1,r7,#2; LDR r0,[r5,r1]` | −8 B |
| LF-F 常量折叠 | 7 站 | cmp_swap 5 站（u19 2、u21 3，imm 0/2/5）、cmp_fold 1 站（u94 `#0xFFFFFFFF`）、alu_fold 1 站（u54 `MOV r3,#65536; ADD r5,r4,r3`）；另 15 站因立即数不可编码（5000/32704/4095/511）被拒 | −16 B |
| LF-G 双路径安全 CBZ | 23 站 | u21 20 站（chainfold 后残留 `CMP r7,#0; BEQ .Lcf_*`）、u19 1、u54 2；另 12 站区域保守上界 >64 B、1 站目标路径直接读标志被拒 | −46 B |
| LF-H 空 B | 3 站 | u19 `DMA_CheckFifoParam` 3 处 `B .L_*` 紧邻标签 | −6 B |
| **合计** | | 均按逐指令宽度模型估算，未计对齐/字面池重排的二次效应 | **约 −248 B** |

- 预期 95 TU 代码字节约 15,280 → 约 15,032 B（约 1.0799× armcc 13,920 B）；仍**未超过
  armcc**；相对 200 B 门槛理论余量约 48 B，实际以三臂实测为准。
- 扫描已排除的候选（不作为本批规则）：重复字面量池常量（u21 等大函数池距超 1020 B，
  16 位 LDR literal 不可达，池分片收益被复制代价抵消）；高寄存器重命名（仅 2 个函数有
  空闲低寄存器，约 30 B）；三寄存器 ALU 改 2 地址（剩余站均需复杂跨块重着色）；
  同址同目标重复 LDR（涉及 volatile/MMIO 风险，**不删除**）；store-then-load 栈转发
  （收益 0–2 B 且需跨指令证明）。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_LATEFOLD` 自包含文本层
pass `ark_latefold_function(AsmBuffer *b, int from)`，仿 S188 `ark_epimerge_function` 的
函数行切片/重建结构。共享分析工具守卫
`#if ARKCC_FEATURE_OPT_REG16 || ARKCC_FEATURE_OPT_REG16B || ARKCC_FEATURE_OPT_CMPHOIST || ARKCC_FEATURE_OPT_EPIMERGE`
扩展为 `|| ARKCC_FEATURE_OPT_LATEFOLD`，复用 `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/
`rg_split_ops`/`rg_reg_exact`/`rg_low`/`rg_branch_kind`/`rg_reads_flags`/
`rg_writes_flags_def`/`rg_flags_dead_after`/`thumb_imm12_a` 等；S185–S188 自身守卫不变。

- Stage 实现为独立 `lf_apply_A..H`：每个 stage 对当前行数组做一次分析并输出新行数组；
  每个 stage 内部先做只读分析收集改写（索引/新文本），再统一替换/删除，避免索引失效；
  任一 stage 无改动则直接复用当前行数组，全部 stage 均无改动时整函数文本保持原字节；
- LF-A/B/D/E/F/H 只替换/删除单行，LF-C 需按 lf_regsub 对消费者指令操作数字做
  token 级寄存器替换（仅替换独立 rN token，不触碰 `#imm`、`[...]` 中的地址以外语义）；
- LF-G 用 `rg_analyse` 的 CFG 块/后继构建双路径标志死亡 BFS（整组写者 kill 路径、
  读标志/部分写者/条件/未知拒绝、块尾沿后继、POP-pc/BX/BL 结束路径）；
- 函数名不再新增标签；只在 changed 时重建该函数文本 buffer，未命中函数逐字节不变。

配置接线（照 S188 范本）：`ARKCC_FEATURE_OPT_LATEFOLD`（`ARKCC_PROFILE_STM32_MIN`
或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、`enable_opt_latefold`（默认 0）、
`-fopt-latefold`/`-fno-opt-latefold`（`src/config.c` 的 `opt-latefold`/`latefold`）、
`src/main.c` 裁剪 `C3900U` 按名拒绝、`Makefile` 的 `test-latefold`
（`tests/run_latefold_tests.py`）并入 `test` 列表；默认关。

调用点：`codegen_arm` 文本 pass 链中 `ark_epimerge_function` 之后
（`g_config.enable_opt_latefold && !fn_user_asm`），`ark_cbz_prune_function` 之前。

## 5. 实测结果（实现后回填，不改 §2 判据）

（待回填）

## 6. 门禁与回归（实现后回填）

（待回填）
