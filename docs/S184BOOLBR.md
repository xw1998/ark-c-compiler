# S184：布尔物化与消费分支融合（`-fopt-boolbr`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S183 `-fopt-lowtmp` 之后，95 TU 代码字节为 **16,544 B**（armcc `-O2` 13,920 B，仍差
2,624 B / 1.1885×）。后端在一些条件表达式处先做“布尔物化”：`ITE <C>` + 两条 4 字节
条件移动 `MOV<C> rd,#1` / `MOV<!C> rd,#0`（共 10 B），随后把 `rd` 当 0/1 再交给
`CMP rd,#0` + `BEQ/BNE` 或 `CBZ/CBNZ rd,label` 消费。整段等价于直接用最初的条件
`B<cond> label`（2 B），中间的物化与消费判断全是冗余。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、`ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare + -fopt-litnarrow
+ -fopt-lowtmp` 为 **OFF 臂**（S183 ON 臂：6,155 指令 / 16,544 代码字节 / 247,870
文本字节）；**ON 臂** = OFF 臂 + `-fopt-boolbr`。主口径为 `-c` 功能对象 `ARKOBJ2`
偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按 S182/S183 既有约定仍以 **opt-in、默认关**交付，不改既有
   测试 pin 与推荐配置列表。任何臂都不允许出现单元代码字节增长；不允许新增指令
   （本通道会删指令，预注册预期 95 TU 指令数 6,155 → **6,090**，−65 条，以三臂实测
   为准）；函数集合不变。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-boolbr` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S183 ON 臂（6,155 / 16,544 / 247,870）逐字节相同；
   不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下四种，且不跨任何 `.L` 标签：
   - 删除 `ITE <C>`（2 B）；
   - 删除紧邻的两条条件移动 `MOV<C> rd,#1` 与 `MOV<!C> rd,#0`（各 4 B，值 1/0）；
   - 若消费者为 `CMP rd,#k` + `Bcc label`（k∈{0,1}，Bcc∈{BEQ,BNE}），删除该
     `CMP` 并把 `Bcc` 行替换为基于原始条件 `C` 的 `B<cond> label`；
   - 若消费者为 `CBZ/CBNZ rd,label`，把该行替换为 `B<cond> label`。
   `ITE` 块与消费者之间允许存在不改标志、不读写 `rd`、无分支/调用/标签的中性行，
   这些行按原序逐字节保留；除上述删行与一条分支改写外，其余行逐字节相同。条件推导
   （物化 `vc=1, vn=0`）：`CMP rd,#0; BEQ`→`NOT C`、`CMP rd,#0; BNE`→`C`、
   `CMP rd,#1; BEQ`→`C`、`CMP rd,#1; BNE`→`NOT C`、`CBZ`→`NOT C`、`CBNZ`→`C`
   （互补：`EQ↔NE, LO↔HS, HI↔LS, CC↔CS, LT↔GE, GT↔LE, MI↔PL, VS↔VC`）。
   `rd` 必须在消费分支的两条后继（fall-through 与目标）上都证明在再次读到之前先被
   写（或路径经返回/`BX`/`BL` 已死）；不能证明时保留原样。
4. **语义**：可执行夹具（覆盖 `CMP` 的 `EQ/NE/LO/HI` 条件、`CMP rd,#0/#1` + `BEQ/BNE`、
   `CBZ/CBNZ`、ITE 与消费者之间的中性 `MOV`、`rd` 在消费后被复用的活跃负例、跨标签
   屏障）两臂（OFF/ON）返回值、512 字节 SRAM 快照、sp 一致；95 TU 全部编译通过。
5. **裁剪**：`-DARKCC_FEATURE_OPT_BOOLBR=0` 时 `-fopt-boolbr` 按名拒绝（`C3900U`），
   不带旗标产物与全量构建的 `-S`/`-c` 逐字节一致。

## 3. 实现前量化（ON 臂 S183 产物，精确）

OFF 臂 `out.s` 共 **26** 个 `ITE` 块：其中 **19** 个后面有分支消费者（`CMP rd,#0` +
`BEQ/BNE` 或 `CBZ/CBNZ rd`），7 个是带 `.L` 标签/值形式（单元 94）。经基本块 CFG
活跃性验证，19 个中有 **18** 个的 `rd` 在消费分支两条后继上都先被写（死活跃）；
仅 `94:241` 被排除（`r1` 在第二个 `CBZ r1` 被复用）。18 个站点：

| 单元 | 站点（ITE 行号） | 消费者 | 预注册站点数 |
|---|---:|---|---:|
| 19 | 450, 459, 467, 473, 480, 547, 556, 580, 900 | 5 个 `CMP#0+BEQ/BNE` + 4 个 `CBZ/CBNZ` | 9 |
| 26 | 63 | 1 个 `CMP#0+BEQ` | 1 |
| 32 | 18, 30, 39, 46, 275, 285 | 5 个 `CMP#0+BEQ` + 1 个 `CBNZ` | 6 |
| 52 | 21, 177 | 2 个 `CBNZ` | 2 |

合计 **11** 个 `CMP+BEQ/BNE` 站点与 **7** 个 `CBZ/CBNZ` 站点；所有站点物化均为
`vc=1, vn=0`（`MOV<C> rd,#1` / `MOV<!C> rd,#0`）。按形态逐站点字节账：
`CMP+分支` 站点删 `ITE`(2)+两 `MOVcc`(4+4)+`CMP`(2)=12 B，分支由 `Bcc`(2) 换成
`Bcond`(2) 字节不变；`CBZ/CBNZ` 站点删 `ITE`(2)+两 `MOVcc`(4+4)=10 B，分支由
2 B 换成 2 B。**理论合计 11×12 + 7×10 = 202 B**；用 `arkcc.exe -c` 重新汇编模拟
（带 `-fopt-branch -fopt-litnarrow`，基线 `code_len` 与现有对象完全一致）测得
**−204 B**（单元 19 −100、26 −12、32 −72、52 −20；单元 32 多 2 B 来自对齐填充吸收），
即 **16,544 → 16,340 B**，相对 armcc 13,920 B = **1.1739×**。以三臂实测为准。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_boolbr_function(AsmBuffer *b, int from)`，
仿 `ark_cbz_function`/`ark_cbz_prune_function` 的行切片与重建基建，逐行扫描函数文本：

- 找 `ITE <C>` 行，要求下两行为 `MOV<C> rd,#1` 与 `MOV<!C> rd,#0`（或值互换/条件
  反置的同类形态），记下 `rd` 与原始条件 `C`；
- 向前找到的紧邻前驱必须是改标志指令（本语料为 `CMP`，可接受 `CMP/CMN/TST`），
  且从该处到消费者之间标志不会被改写、不会跨标签/分支/`BL`/`BX` 指令；
- 从 `ITE+3` 向后扫描到首个消费者：行进路线上允许不改标志、不读写 `rd` 的指令（如
  `MOV rX,rY`、`LDR/STR` 等），遇到超过 20 条或任何不满足条件的行即放弃；遇到
  `CMP rd,#k` + `BEQ/BNE` 或 `CBZ/CBNZ rd,label` 即消费者（`k∈{0,1}`），其余放弃；
- 活跃性证明：用保守的文本层后继扫描（参考实现前验证脚本：`POP` 为写、`BL` 对
  r0–r3 保守视为读取、`CBZ/CBNZ/Bcc` 读取条件寄存器并按目标与 fall-through 分支、
  `BX/POP {pc}`/函数结束为死），要求 `rd` 在两条后继上都在被再次读取前先被写；
  遇到不确定指令即放弃该站点；
- 改写：删除 `ITE` 与两条 `MOVcc`；`CMP+分支` 站点同时删除 `CMP` 并把分支行改写为
  `B<derived> label`；`CBZ/CBNZ` 站点把该行改写为 `B<derived> label`；其余行原样
  搬运。没有站点命中时返回原 buffer 不改任何字节。
- 新增 `ARKCC_FEATURE_OPT_BOOLBR`（`ARKCC_PROFILE_STM32_MIN` 时为 0，其余 1）、
  `enable_opt_boolbr`、`-fopt-boolbr`/`-fno-opt-boolbr`、`src/main.c` 裁剪 `C3900U`、
  `Makefile` 的 `test-boolbr`；默认关。
- 调用点：`codegen_arm` 文本 pass 链中 `ark_lowtmp_function` 之后、
  `ark_cbz_prune_function` 之前（`g_config.enable_opt_boolbr && !fn_user_asm`）。

## 5. 实测结果

（待实现后回填）

## 6. 门禁与回归

（待实现后回填）
