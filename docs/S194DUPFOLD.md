# S194：重复折叠——冗余装载消除、常量池重复词去重、严格终止符尾部合并（`-fopt-dupfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S193 `-fopt-deepfold` 之后，95 TU 代码字节为 **14,512 B**（5,856 指令；armcc `-O2`
基线 13,920 B，差 592 B / 1.0425×）。本批按用户指示：**继续找新的通道，从 14,512 B
往 13,920 B 压**。本批把三个独立、可裁切的重复消除通道组合为一个 TU 级文本层 pass
`ark_dupfold_text`（在 `codegen_arm` 文本链末尾 `ark_deepfold_text` 之后单点调用），
固定顺序 **RLE → POOL → TM**，统一由旗标 `-fopt-dupfold` 打开：

- **RLE 冗余装载消除**（函数级、CFG must-analysis）：对每个
  `.cfi_startproc`..`.cfi_endproc` 函数，按标签与分支/终止指令切分基本块，用前向
  must 数据流分析跟踪「寄存器 = 内存 `[base+#off]`」事实三元组
  `(base, off, value_reg)`，其中 base ∈ r0..r12/sp，off 为十进制立即数（缺省 0），
  value_reg ∈ r0..r12。若 `LDR rD, [rB, #off]` 的所有前驱路径入口上已有事实
  `(rB, off, rD)`，且 `rD != rB`，则删除该 `LDR` 行：
  - 初始 IN[0] = 空集，其余块 IN 初值 = 全集 U（所有出现过的 (base,off) 对 ×
    r0..r12），OUT 初值 = 空集；迭代取前驱 OUT 的交集（least fixpoint，保守 sound），
    最多 200 轮；从块 0 BFS 计算可达性，不可达块 IN/OUT 视为空集、不参与后继合并；
  - 事实转移：`LDR rD,[rB,#off]` 先删除所有 `x[2]==rD || x[0]==rD` 的事实，若
    `rD != rB` 再记入 `(rB,off,rD)`；`STR rS,[rB,#off]` 清空全部旧事实，仅当
    `rS != rB` 时保留 `(rB,off,rS)`；`LDRB/LDRH/LDRSH` 等其他装载清空与 rd 相关/以
    rd 为基址的事实；`PUSH/POP/LDM/STM/BL/BLX/未知指令` 清空全部事实；
    `ADD/SUB/MOV/MOVW sp, ...` 清空 `x[0]=='sp'` 的事实；普通 ALU 写首操作数 rd 时
    清空 `x[2]==rd || x[0]==rd`；`CMP/CMN/TST/NOP/WFE/WFI/SEV/DSB/DMB/ISB/CPSID`
    不改变事实；分支（`B/Bcc/CBZ/CBNZ`）在块末不改变事实（只影响控制流边）；
  - 保守跳过：函数内出现任何 `IT*` → 整个函数跳过；函数内出现 `BX` 且不全是
    `BX lr`（即非 `BX lr` 的 `BX` 寄存器返回/尾调用）→ 整个函数跳过；分支目标为
    `.L*` 标签但不在本函数块标签表中（无法解析目标）→ 整个函数跳过；支持的分支
    形态：无条件 `B`、条件 `B<cond>`、`CBZ/CBNZ`、`BX lr`、`POP/LDM {...,pc}` 终止；
  - 命中行只删除该 `LDR` 行，其余行逐字节不变。
- **POOL 常量池重复词去重**（TU 级）：扫描整 TU 中相邻的
  `.Llit_ps_<N>:`/`.Llit_lp_<N>:` 标签行 + 数值 `.word 0x...` 行（标签后紧跟单行
  纯十六进制 `.word`）；若标签相邻前一行或后一行以 `.arkdata` 开头（链接器符号
  占位词），跳过该项。对同 TU 内同值的多个条目：保留优先 `ps` 条目（同为 `ps`
  或同为 `lp` 时取文本顺序最早者），对每个被去重条目重定向引用并删除其 `.word`
  行，但**保留其标签行**（保持既有标签集合不变）；指令行中对该标签的引用按标签名
  精确边界（`.Llit_xx_N` 后不接数字）改写为保留标签，标签行本身与 `.word` 行不改写。
- **TM 严格终止符尾部合并**（函数级）：按 `.cfi_startproc`..`.cfi_endproc` 分函数，
  含 `IT*` 的函数跳过；函数内按标签（标签到达即结束当前块）和分支/终止指令切块；
  候选块须含至少 2 条指令、最后一条是严格终止符（`B`/无条件 `BX`/寄存器列表含
  `pc` 的 `POP`）；对块内每个起始位置 `st ∈ [0, m-2]` 取后缀 `ins[st:]`，排除
  后缀含 `[pc` 或 `.Llit` 的候选；后缀键为各指令规范化文本（空白折叠为单空格）的
  元组。按精确后缀键分组；组按 `(-后缀长度, -命中位置数, 键字典序)` 排序贪心选择：
  组内未占用的位置数 ≥2 才采用，一旦采用则把这些位置所在块标记为已占用（一个块
  至多参与一个组）。每组取首个位置为宿主：在宿主后缀第一条指令行前插入
  `.Ltail_N:`（N 从 0 按选择顺序递增）；其余每个位置把后缀首行改写为
  `    B .Ltail_N` 并删除其后缀其余指令行。新标签 `.Ltail_N` 是本批唯一允许新增
  的标签；同一函数内各块共享计数器的全局遍历顺序保持确定性。

三条规则默认关（opt-in）；未命中行逐字节保留。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S193 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold`）为
**OFF 臂**（5,856 指令 / 14,512 代码字节 / 241,721 文本）；**ON 臂** = OFF 臂 +
`-fopt-dupfold`。主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增、
   不改名函数）；**既有标签集合不变**（不改名/不删除既有标签；POOL 被去重条目的
   标签行保留；允许新增的只有 TM 生成的 `.Ltail_*` 标签）；**指令集合形态**：ON
   指令数不得多于 OFF，只有 RLE（删除冗余 `LDR`）与 TM（后缀 ≥2 条压缩为一条
   `B`）会减少指令，POOL 不改变指令。预注册预期 95 TU 代码字节 14,512 → 约
   **14,232 B**（文本层组合模拟净省 280 B：RLE −172、POOL −36、TM −72），指令
   5,856 → 约 **5,762**（RLE −60、TM −34，共 −94）；
   14,232 / 13,920 ≈ **1.0224×**，**仍不超过 armcc**（差约 312 B）。若实测 <200 B，
   如实记录未达门槛、不放松判据凑数；若实测与预注册模拟有差异，按实际回填并说明。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-dupfold` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S193 ON 臂（5,856 / 14,512 / 241,721）逐字节相同；
   不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下三类改写（按 RLE→POOL→TM 顺序），
   未命中行逐字节保留：
   - **RLE**：删除满足 CFG must 事实 `(rB, off, rD)` 的 `LDR rD, [rB, #off]` 行；
   - **POOL**：同值 `.Llit_ps_*/lp_*` 的重复 `.word` 行删除、其标签行保留、指令行
     中旧标签引用改为保留标签；
   - **TM**：在组内其余块后缀首行写入 `B .Ltail_N`、删除其后缀其余指令行，并在
     宿主后缀前插入 `.Ltail_N:`；新标签仅 `.Ltail_*`。
4. **语义**：可执行夹具覆盖各规则正例与负例（两臂返回值、512 字节 SRAM 快照、sp 一致；
   95 TU 全部编译通过）：
   - RLE 正例：同一基址+偏移先 `STR`/`LDR` 后再 `LDR` 到同寄存器（含跨基本块汇合且
     所有前驱路径一致）→ 删除冗余装载，返回值/SRAM 一致；负例：分支汇合前一路写
     不同值、store 前后内存可能被调用/未知指令修改、基址寄存器被重定义、`rD==rB`、
     函数含 `IT`/非 `BX lr` 的 `BX`/未解析分支 → 逐字节不变；
   - POOL 正例：同 TU 两个 `.Llit_ps_*` 或 `ps`/`lp` 同值词被共享，至少一个重复
     `.word` 删除且引用指向保留标签，返回值与 SRAM 一致；负例：值不同、`.arkdata`
     符号占位词、仅单个条目 → 逐字节不变；
   - TM 正例：同函数内两个块以相同 ≥2 条指令后缀（如 `MOV r0,#1; POP {r4,pc}`）
     结束 → 一处插入 `.Ltail_N:`、另一处改 `B .Ltail_N` 并删后缀，返回值/SRAM/sp
     一致；负例：不同后缀、含 `[pc`/`.Llit` 的后缀、含 `IT` 的函数、单指令后缀、
     仅一处出现 → 逐字节不变。
5. **裁剪**：`-DARKCC_FEATURE_OPT_DUPFOLD=0` 时 `-fopt-dupfold` 按名拒绝
   （`C3900U`），`-fno-opt-dupfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S193 ON 95 TU 产物文本 + CFG must 分析 + 文本改写后重新汇编）

| 阶段 | 命中 | 单独/顺序实测 Δ | 说明 |
|---|---:|---:|---|
| RLE 冗余装载消除 | 60 条 `LDR` 删除 | **−172 B**（单独 14,512→14,340） | `dma_ex` 22、`rcc` 13、`flash` 9、`hal_gpio` 3、`ll_utils` 3、`rcc_ex` 2、`dma` 2、`exti` 2、`flash_ex` 2、`gpio` 1、`main` 1；指令 −60 |
| POOL 常量池重复词去重 | 9 个 `.word` 去重 | **−36 B**（单独 14,512→14,476） | `dma_ex` 7、`rcc` 2；`ps` 优先、保留标签行、指令引用改写 |
| TM 严格终止符尾部合并 | 12 组 / 65 条后缀指令行改写为 31 条 `B .Ltail_N` | **−72 B**（单独 14,512→14,440） | `rcc` 3 组、`rcc_ex` 3 组、`dma` 2 组、`dma_ex`/`cortex`/`pwr_ex`/`hal` 各 1 组；指令 −34 |
| **合计（组合模拟，重新汇编）** | | **−280 B** | 14,512 → 14,232 B，指令 5,856 → 5,762（−94），0 汇编失败、无单元增长 |

- 顺序实测：14,512 →（RLE）14,340（−172）→（RLE+POOL）14,304（再 −36）→
  （RLE+POOL+TM）**14,232**（再 −72）。三条规则在本语料上可加，无跨规则干扰。
- 组合模拟逐单元代码字节变化（14 单元有规则命中；其中 13 单元代码下降合计
  −280 B，`stm32f4xx_hal.c` 尾部合并只缩小 2 B 被段对齐吸收、代码长度保持 568 B，
  0 单元增长；其余 81 单元逐字节不变）：
  `dma_ex` 2,392→2,260（−132）、`rcc` 2,052→1,984（−68）、`rcc_ex` 1,016→996
  （−20）、`flash` 916→900（−16）、`cortex` 860→852（−8）、`dma` 1,996→1,988
  （−8）、`flash_ex` 1,052→1,048（−4）、`gpio` 84→80（−4）、`main` 188→184
  （−4）、`exti` 580→576（−4）、`hal_gpio` 944→940（−4）、`pwr_ex` 356→352
  （−4）、`ll_utils` 800→796（−4）、`hal` 568→568（0，文本变化）。
- 预注册预期 95 TU 代码字节 14,512 → 约 **14,232 B**（1.0224× armcc），**仍不超过
  armcc 13,920 B**（差 312 B）；**高于 200 B 门槛**（余量约 80 B）。
- 已评估的限制与风险：RLE 的 must 分析只跟踪明确的 `LDR/STR` 形态，凡不能证明
  内存不被修改的指令、调用、未知助记符或控制流目标一律清空事实/跳过函数，保守
  优先 soundness；POOL 改写必须按标签名数字边界匹配，避免 `.Llit_lp_1` 误改
  `.Llit_lp_10`；TM 改写后的 `B .Ltail_N` 由汇编器重新编码，95 TU 模拟重新汇编
  全部成功，实现期须用同一 95 TU 实测确认无越界/汇编失败（若某个候选超出短分支
  范围则保守跳过该组）。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_DUPFOLD` 代码段：

- TU 级 `ark_dupfold_text(AsmBuffer *b)`：仿 `ark_deepfold_text` 的整 TU 行数组
  pass，位于 `codegen_arm` 文本链末尾、`ark_deepfold_text` 之后（仅
  `g_config.enable_opt_dupfold && buf.len > 0`），固定顺序 RLE → POOL → TM，每阶段
  直接在当前行数组上改写/删除/插入，复用 S193 的 `DfLines`/`df_lines_split`/
  `df_lines_join`/`df_lines_push`/`df_lines_clone`/`df_strdup`/`df_is_ws`/`df_wordch`/
  `df_trim_copy`/`df_ins_match`/`df_strip_ops`/`df_lbl_match`/`df_is_stop_meta`/
  `df_split_ops`/`df_reg_bit`/`df_regs_of` 等工具：
  - RLE：按 `.cfi_startproc`..`.cfi_endproc` 切函数，构建标签/终止切分的基本块与
    CFG（`B`/`B<cond>`/`CBZ`/`CBNZ`/`BX lr`/`POP {...,pc}`/`BL`/`BLX`），对
    `(base,off,value_reg)` 事实做 must 交集迭代（最多 200 轮），按 §1 规则删除
    冗余 `LDR` 行；`IT`、非 `BX lr` 的 `BX`、未知 `.L` 分支目标整函数跳过；
  - POOL：扫描 `.Llit_ps_/lp_` + 数值 `.word` 条目，跳过 `.arkdata*` 邻接项，按
    §1 去重并保留标签行，只对指令行按数字边界改写引用；
  - TM：按函数切块、取严格终止符后缀、排除 `[pc`/`.Llit`、按规范化文本分组、按
    §1 的排序/贪心选择插入 `.Ltail_N:` 并改写其他位置，编号按选择顺序递增。
- 配置接线（照 S190–S193 范本）：`ARKCC_FEATURE_OPT_DUPFOLD`
  （`ARKCC_PROFILE_STM32_MIN` 或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、
  `enable_opt_dupfold`（默认 0）、`-fopt-dupfold`/`-fno-opt-dupfold`、
  `src/main.c` 裁剪 `C3900U` 按名拒绝、`Makefile` 的 `test-dupfold`
  （`tests/run_dupfold_tests.py`）并入 `test` 列表；默认关。调用点：`codegen_arm`
  文本 pass 链中 `ark_deepfold_text` 之后（`g_config.enable_opt_dupfold && buf.len
  > 0`）。
- 汇编器侧：本批预计无汇编器改动；若实现期发现需补门控，按 S190/S191 做法同步
  更新 `tests/asm_cases/run_asm_cmp.py` 并如实记录。

## 5. 实测结果（实现后回填，不改 §2 判据）

95 TU 三臂（`-S` 文本与 `-c` 对象 `code_len`）：

| 臂 | 指令 | 代码字节 | 文本字节 | 相对 OFF |
|---|---:|---:|---:|---:|
| OFF（S193 ON 旗标） | 5,856 | 14,512 | 241,721 | — |
| `-fno-opt-dupfold` | 5,856 | 14,512 | 241,721 | 逐单元逐字节相同 |
| ON（+`-fopt-dupfold`） | 5,762 | **14,268** | 239,803 | 指令 −94，代码 **−244 B（−1.68%）**，文本 −1,918 |

- **门槛**：−244 B ≥ 200 B，过门槛（余量 44 B）；**仍未超过 armcc**：
  14,268 / 13,920 = **1.0250×**，差 **348 B**。opt-in、默认关，不改既有 pin；
  无单元代码字节增长、无单元指令数增长，95 单元 error 0。
- 13 单元代码字节下降合计 −244 B；14 单元文本变化（`stm32f4xx_hal.c` 仅文本），
  其余 81 单元文本与代码逐字节相同；95 单元函数集合不变、既有标签不删不改名
  （仅新增连续 `.Ltail_0..N-1`，共 12 个）；`.word` 多重集不变。
- 逐单元代码变化（OFF→ON）：`gpio.c` 84→80（−4）、`main.c` 188→184（−4）、
  `stm32f4xx_hal_cortex.c` 860→852（−8）、`stm32f4xx_hal_dma.c` 1,996→1,988（−8）、
  `stm32f4xx_hal_dma_ex.c` 2,392→2,288（−104）、`stm32f4xx_hal_exti.c` 580→576（−4）、
  `stm32f4xx_hal_flash.c` 916→900（−16）、`stm32f4xx_hal_flash_ex.c` 1,052→1,048（−4）、
  `stm32f4xx_hal_gpio.c` 944→940（−4）、`stm32f4xx_hal_pwr_ex.c` 356→352（−4）、
  `stm32f4xx_hal_rcc.c` 2,052→1,992（−60）、`stm32f4xx_hal_rcc_ex.c` 1,016→996（−20）、
  `stm32f4xx_ll_utils.c` 800→796（−4）。
- 逐单元文本长度（OFF→ON）：`gpio.c` 1,075→1,054；`main.c` 2,280→2,259；
  `stm32f4xx_hal.c` 9,901→9,894；`stm32f4xx_hal_cortex.c` 14,416→14,371；
  `stm32f4xx_hal_dma.c` 28,733→28,632；`stm32f4xx_hal_dma_ex.c` 48,030→47,757；
  `stm32f4xx_hal_exti.c` 8,692→8,650；`stm32f4xx_hal_flash.c` 13,737→13,562；
  `stm32f4xx_hal_flash_ex.c` 15,085→15,040；`stm32f4xx_hal_gpio.c` 10,787→10,722；
  `stm32f4xx_hal_pwr_ex.c` 7,172→7,094；`stm32f4xx_hal_rcc.c` 27,816→27,095；
  `stm32f4xx_hal_rcc_ex.c` 13,560→13,299；`stm32f4xx_ll_utils.c` 12,826→12,763。
- 行级多重集差（全 95 TU）：删除 `LDR rD,[rB,#off]` 60 行、其他后缀指令行 65 行
  （合计 125 = RLE 60 + TM 65）、`LDR rD,[pc,#imm]` 111 行、`.byte 0, 0xbf` pad
  3 行；新增符号装载 `LDR rD,.Llit_lp_N` 111 行、`.align 4` 19 行、`.Ltail_N:`
  12 行、`B .Ltail_N` 31 行；`.word` 无删除；新 `B` 31 行 → 净 −94 指令。
  `stm32f4xx_ll_utils.c` 两个含 `ITE` 的函数（`LL_SetFlashLatency`、
  `UTILS_EnablePLLAndSwitchSystem`）两臂逐字节不变。
- **与 §3 预注册模拟的偏差（如实记录，判据不变）**：
  1. **POOL `.Llit_lp_*` 去重撤回**：S193 P 的池装载原本是固定偏移 `[pc,#imm]`，
     POOL 删行后偏移错位（语义不安全）；改成符号引用后，对 lp 条目去重回指或把
     站点重定向到远端 ps 会把 16 位 `LDR` 变成 4 字节 `LDR.W` 导致单元膨胀，因此
     `du_stage_pool` 只处理 `.Llit_ps_*` 并 `if (is_lp) continue;`。语料中同值
     `.Llit_ps` 只有 `.arkdatasymw` 符号占位零词，预注册规则本就跳过 → **POOL
     命中 0**，预注册的 −36 B 未取得；实测 14,268 B 比预注册 14,232 B 多 36 B，
     仍高于 200 B 门槛。
  2. **P 站点符号化 + `.align 4`**：dupfold ON 时 `df_stage_p` 输出
     `LDR rD, .Llit_lp_N` 符号装载、锚点插 `    .align 4`（替代原 `.byte 0, 0xbf`
     pad）；`arm_decide_litnarrow` 在 dupfold 启用时对 `.Llit_lp_*` 一并做窄化
     规划；非 dupfold 路径逐字节保持 S193 输出（OFF IS OFF）。
  3. **跨 `.align` 分支允许保守收缩**：池前 `.align 4` 让分支跨对齐后，原
     `arm_decide_branches` 对跨 `.align` 分支一律 `blocked=1` 不收缩，ON 下
     `BNE`/`B` 退化为 4 字节 `BNE.W`/`B.W`；改为 `has_align` 判定：非 dupfold
     维持旧行为，dupfold ON 时允许收缩且跨对齐不做乐观 `off -= 2`，用当前距离
     保守判定。修复后 ON 由 14,404 B 降到 14,268 B。
- 语义验证（unicorn 可执行夹具，OFF/ON 双臂返回值、512 B SRAM 快照、sp 一致且
  ON 代码不增长）：RLE 正例删冗余 `LDR`（值 2 一致）、TM 正例插入 `.Ltail_0:`
  并 92→88 B（值 7 一致）、P 符号重定位正例 `[pc,#imm]`→`LDR r0, .Llit_lp_0`
  + `.align 4`（132→132 B，值 2097168 一致）；RLE 分支/base/store/间接调用
  4 个负例、TM 不同返回常量负例、POOL 不同值负例均两臂逐字节相同且返回值一致。
  语料编译 0 error；本批未做逐行黄金模型对比，改由 `-S` 行多重集形态分类 +
  `.word`/标签不变量 + 夹具差分执行覆盖。

## 6. 门禁与回归（实现后回填）

- `tests/run_dupfold_tests.py`（新增，`Makefile` 的 `test-dupfold` 目标并入
  `test`）：**全部通过，3 项显式 skip**。断言覆盖：OFF IS OFF（`-fno-` 95 单元
  `-c`/`-S` 逐字节同且等于 S193 pin 5,856 / 14,512 / 241,721）；ON pin
  5,762 / 14,268 / 239,803；−244 B ≥ 200 B 门槛；1.0250× armcc 差 348 B；
  无单元/指令数增长；13 单元代码 pin 与 14 单元文本 pin、81 单元逐字节同；
  95 单元函数集合不变；行级形态分类与总计 pin（oldldr 60 / oldins 65 /
  oldpc 111 / oldpad 3 / symldr 111 / align 19 / taillab 12 / tailb 31）、
  `.word` 多重集不变、标签只增连续 `.Ltail_0..N-1`、`[pc]` 装载数与符号装载数
  相等；语料 `ITE` 函数逐字节不变；夹具正负例执行一致；裁剪构建
  `-DARKCC_FEATURE_OPT_DUPFOLD=0` 按名拒绝 `-fopt-dupfold` 报 `C3900U`、仍接受
  `-fno-opt-dupfold`、无旗标文本与全量构建一致。
- skip 项（如实记录）：POOL 正例（poolshare 在冻结旗标下已按值去重，自然 C 造
  不出非占位重复 `.Llit_ps`；语料中重复 ps 词都是须跳过的 `.arkdatasymw` 占位，
  已由“无 `.word` 删除”断言覆盖）；IT 函数负例（自然 C 夹具不生成 IT，改由语料
  `LL_SetFlashLatency` / `UTILS_EnablePLLAndSwitchSystem` 两个 `ITE` 函数逐字节
  不变覆盖）；含 `.Llit`/`[pc` 的 TM 后缀负例（自然 C 在字面量装载后保留 ≥2 条
  指令或把装载提到后缀之外，合并的后缀均合法且无字面量；ON 文本中已无固定
  `[pc,#imm]` 池装载）。
- 汇编器侧改动：`src/backend/arm/backend_arm.c` 的 `arm_decide_branches`
  （跨 `.align` 分支在 dupfold ON 下保守收缩；非 dupfold 保持旧行为）与
  `arm_decide_litnarrow`（dupfold ON 时允许 `.Llit_lp_*` 参与窄化规划），均受
  `g_config.enable_opt_dupfold` 门控，OFF 路径逐字节不变。
- 全量 `make test`：`MAKE_EXIT=0`，全部测试脚本通过（含新增 `run_dupfold_tests.py`），日志无失败/异常。。
