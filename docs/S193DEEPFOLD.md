# S193：深折叠——高寄存 web 降级与 PUSH/POP 裁剪、严格二地址 S 形态、MOVW/地址折叠、跨函数局部常量池（`-fopt-deepfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S192 `-fopt-slimfold` 之后，95 TU 代码字节为 **14,732 B**（5,861 指令；armcc `-O2`
基线 13,920 B，差 812 B / 1.0583×）。本批按用户指示：**继续找新的通道，从 14,732 B
往 13,920 B 压**，把四个已量化通道组合为一个按固定顺序执行的函数级文本层 pass
`ark_deepfold_function`（H1→H2→T→F1→F2，在 `ark_slimfold_function` 之后、
`ark_cbz_prune_function` 之前运行）加一个 TU 级 pass `ark_deepfold_pool_text`（P，在
`ark_slimfold_pool_text` 之后运行），统一由旗标 `-fopt-deepfold` 打开：

- **H1 高寄存器 reaching-def web 降级**（函数级，标签感知 CFG + 寄存器活跃性）：对每个
  函数内 H ∈ {r8..r12} 的每个 reaching-def web（按 CFG 边合并、仅合并 H 在边两端活跃
  的定义链）：
  - web 不得跨入外部活跃定义（web 内任一「H 在 live-in」的指令，其块内前驱或所有可达
    前驱块末必须也在 web 内；块 0 入口存在 H live-in 即拒绝）；web 内不得含 PUSH/POP；
    web 内至少有一条指令在改写 H 后会变窄——`LDR/LDRB/LDRH/LDRSH/STR/STRB/STRH/CMP/
    UXTB/UXTH/SXTB/SXTH/MOVW`，或 `MOV/ADD/SUB/LSL/LSR/ASR/AND/ORR/BIC/EOR/MVN` 且该
    指令之后 flags 死亡（窄编码写标志）；
  - 候选 web 按「可缩窄指令数」降序贪心处理；为每个 web 选一个在整个 web 的
    pin/pout/def/use 中都不出现的低寄存器 L：先选同时出现在入口 PUSH 与出口 POP 列表
    中的 r4..r7，再选 r0..r3；已被前面 web 占用的 L 不可再用（避免交叠冲突）；
  - 改写：该 web 内所有提到 H 的操作数整体改名为 L（含条件执行前缀与 `[rX,#off]` 基址
    寄存器，不动标签与 `#imm`）。
- **H2 PUSH/POP 高寄存器裁剪**（紧接 H1）：对每个 H ∈ {r8..r12}，若它出现在入口 PUSH
  列表且 H1 之后函数体（除 PUSH/POP 外）**不再引用 H**，则从所有 PUSH/POP 列表中删去
  H（保持其余寄存器顺序；列表项减少，汇编器按实际列表选 2 B 或 4 B 编码）。
- **T 严格二地址 S 形态**（函数级，CFG + 活跃性 + web 改名）：对函数内每条 4 B
  三操作数指令 `OP rD, rA, rB/#imm`：rD ∈ r0..r7；`OP` ∈ {AND,ORR,EOR,BIC,ADD,SUB,
  LSL,LSR,ASR,MUL}（非 S 形态，要求该指令之后 flags 死亡）或已带 S 的
  {ANDS,ORRS,EORS,BICS,ADDS,SUBS,LSLS,LSRS,ASRS,MULS}；立即数操作数只允许
  ADD/SUB 的 0..255 且另一源为低寄存器；候选源寄存器 S：
  - `AND/ORR/EOR/ADD/MUL`：rA 为低寄存器且（rB 为低寄存器或 ADD 的 0..255 立即数）时
    可取 S=rA（另一源为 rB），rA/rB 均为低寄存器时可取 S=rB（另一源为 rA）；
  - `BIC/SUB/LSL/LSR/ASR`：仅 rA 为低寄存器且 rB 为低寄存器（SUB 另允许 0..255
    立即数）时可取 S=rA；
  - **直接 D==S**：就地改写为二地址 `OP(S) rD, other`，不要求 S 之后不活跃；
  - **改名 D!=S**：要求 S 在该指令之后不活跃（S ∉ pout）、S 在该 web 的其他指令
    pin/pout/def/use 中完全不出现、D 的 reaching-def web 以该指令为头且无外部活跃
    入口、web 未被其他站点占用；改为 `OP(S) S, other` 并沿 web 把后续 D 改名为 S。
  每个站点 4 B → 2 B（可缩窄的低寄存器二地址 S 形态）。
- **F1 MOVW 小常量→MOVS**（函数级）：4 B `MOVW rD, #imm`（rD ∈ r0..r7、0≤imm≤255，
  且该指令之后 flags 死亡、前一条指令不是 `IT*`）改写为 2 B `MOVS rD, #imm`。flags
  死亡判定：同基本块内向后扫描，遇读标志指令（条件分支、`IT*`、`ADC/SBC`、
  `MOVEQ/MOVNE`）判活，遇整组写标志者判死，块末分支为 `B/BL/BX/POP` 判死，否则判活。
- **F2 ADD 地址折叠**（函数级）：4 B `ADD rT, rB, #imm`（rT/rB 低寄存器、rT≠rB、
  imm>0）后紧跟（只允许跨过非分支目标的标签/伪指令，跳过被引用标签即拒绝）一条访存
  `LDR/STR/LDRB/STRB/LDRH/STRH[/.W] rd, [rT(, #off)]`（rd≠rT、rT 在该访存之后不活跃）：
  合并偏移 tot=imm+off，要求 `LDR/STR`：tot%4==0 且 tot≤124；`LDRB/STRB`：tot≤31；
  `LDRH/STRH`：tot%2==0 且 tot≤62；把访存改写为 `MN rd, [rB]`（tot==0）或
  `MN rd, [rB, #tot]`，并删除 `ADD` 行（每站 4 B → 2 B 或 6 B → 4 B）。
- **P 跨函数局部常量池**（TU 级）：在整 TU 文本上按真实 Thumb 宽度计算每条指令地址。
  - 候选站点（4 B、非 IT 覆盖内、首个操作数为低寄存器 r0..r7 且两个操作数）：
    `MOVW rD, #imm`（0≤imm≤0xffff）；4 B `MOV rD, #imm`（数值立即数）；`LDR rD, .Llit_*`
    （该标签在同单元内紧跟纯数值 `.word`，且前一行不是 `.arkdata*` 标记）；
  - 锚点：函数内非 IT 覆盖的终止指令 `B`、`BX`、或寄存器列表含 `pc` 的 `POP`；
  - 候选配对：同 TU 内站点在锚点之前、原始地址距离 ≤1012 B、值相等；
  - 选择：parity-aware 迭代贪心（最多 6 轮收敛）。初始锚点 pad 代价
    `(anchor_addr+anchor_size)%4`；每轮对未覆盖站点计算 each (anchor, value) 的
    `gain = 2×新增站点数 − 4 − (锚点尚未建池 ? 当前 pad 代价 : 0)`，取 gain 最大且 >0
    者（确定性顺序：锚点文本顺序、再值升序），把该值加入该锚点池并覆盖其站点；
    本轮结束按当前布局重算各候选锚点实际 pad（2 B 站点替换、池块插入后
    `pad=(end%4)`），pad 代价不变则收敛，否则下一轮；
  - 最终布局重算：被覆盖站点改写为 2 B `LDR rD, [pc, #imm]`；锚点指令源码行后、后续
    标签前插入池块：`pad==2` 时先插 `    .byte 0, 0xbf`（16 位 NOP 填充；**禁用
    `.align`**，避免分支放宽/对齐副作用），再为每个池词插 `.Llit_lp_N:` 与
    `    .word 0x%08x`（N 按锚点文本顺序、池词顺序递增）；`imm = pool_word_addr −
    ((new_site_addr + 4) & ~3)`，必须满足 `0 ≤ imm ≤ 1020` 且 `imm % 4 == 0`；
    任一站点 imm 非法则放弃该站点替换并按布局重算（不得写出越界立即数）；
  - 保守放弃：TU 含 `.section`/`.data`/`.bss` 或未知段切换指示符时整个 P 不改写，
    保持原文。

所有六条规则默认关（opt-in）；未命中行逐字节保留；任一 stage 无改动时整个函数文本
逐字节不变。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S192 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold`）为 **OFF 臂**
（5,861 指令 / 14,732 代码字节 / 241,058 文本）；**ON 臂** = OFF 臂 +
`-fopt-deepfold`。主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增、
   不改名函数）；**既有标签集合不变**（不改名/不删除既有标签，前函数缩小只导致
   `.Lcf_` 编号位置平移，按既有归一校验）；允许新增的只有 P 规则生成的池标签
   `.Llit_lp_*` 与其 `.word` 行（校验时按 `.Llit*` 归一/排除）。**指令集合形态**：
   ON 指令数不得多于 OFF，只有 F2 允许删除指令（每条 addrf 删除一条 `ADD`）；其余
   规则只改写/窄化，不新增指令。预注册预期 95 TU 代码字节 14,732 → 约 **14,512 B**
   （文本层组合模拟净省 220 B），指令 5,861 → 约 **5,856**（−5 条 F2 的 ADD）；
   14,512 / 13,920 ≈ **1.0425×**，**仍不超过 armcc**（差约 592 B）。若实测 <200 B，
   如实记录未达门槛、不放松判据凑数；若实测与预注册模拟有差异，按实际回填并说明。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-deepfold` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S192 ON 臂（5,861 / 14,732 / 241,058）逐字节相同；
   不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下六类改写（按 H1→H2→T→F1→F2→P
   顺序），未命中行逐字节保留：
   - **H1**：高寄存器 web 操作数 H→低寄存器 L（无外部活跃入口、无 PUSH/POP、可缩窄、
     L 在 web 内全空闲）；
   - **H2**：H 不再被函数体引用后从 PUSH/POP 列表删除；
   - **T**：4 B 三操作数逻辑/算术/移位/乘法→2 B 二地址 S 形态（直接 D==S 或 D-web
     改名到 S，flags/活跃性/web 条件满足）；
   - **F1**：`MOVW rD,#imm`（低寄存器、≤255、flags 死、非 IT）→ `MOVS rD,#imm`；
   - **F2**：`ADD rT,rB,#imm` + `访存 rd,[rT,#off]`（偏移合法、rd≠rT、rT 之后死）→
     删除 ADD 并合并偏移为 `访存 rd,[rB,#imm+off]`；
   - **P**：P 候选站点→`LDR rD, [pc, #imm]`（2 B），终止指令后插
     `.byte 0, 0xbf`（pad=2）与 `.Llit_lp_N:`/`.word 0x%08x` 池块；跨度/imm 必须按
     最终布局落在 0..1020 的 4 的倍数。
4. **语义**：可执行夹具覆盖各规则正例与负例（两臂返回值、512 字节 SRAM 快照、sp 一致；
   95 TU 全部编译通过）：
   - H1 正例：循环/外设访问中高寄存器定义链可降级到空闲低寄存器并缩窄，返回值一致；
     负例：高寄存器在函数入口 live-in、web 内跨 PUSH/POP、无可缩窄指令、低寄存器均在
     web 内活跃 → 逐字节不变；
   - H2 正例：PUSH/POP 中高寄存器在 H1 后不再被引用 → 删除并使 PUSH/POP 4 B→2 B，
     行为与 `[sp,#N]` 偏移一致；负例：高寄存器仍被函数体引用、PUSH/POP 列表不配对 →
     不变；
   - T 正例：`LSL/AND/MUL rD,rA,rB`（低寄存器、S 处不活跃、flags 死）→ 二地址 S 形态
     并按 web 改名，返回值一致；负例：非 S 形态 flags 活、操作数含高寄存器、源寄存器 S
     在 D-web 内仍活跃 → 不变；
   - F1 正例：`MOVW rD,#small` 后 flags 死 → `MOVS rD,#small`，返回值一致；负例：
     立即数 >255、flags 活（条件分支紧随）、高寄存器、IT 块内 → 不变；
   - F2 正例：`ADD rT,rB,#imm` + `LDR rd,[rT,#off]` 合并偏移并删 ADD，返回值/SRAM/
     sp 一致；负例：偏移超范围、rd==rT、rT 之后仍活跃、中间有分支目标标签 → 不变；
   - P 正例：同 TU 多个重复小常量/字面量在终止指令前被 2 B `LDR [pc,#imm]` 共享，
     返回值与 SRAM 一致且代码缩小；负例：仅单次使用（gain≤0）、值不相等、跨超过
     1020 B、锚点为高寄存器站点/IT 内、`.arkdata` 符号池词 → 逐字节不变。
5. **裁剪**：`-DARKCC_FEATURE_OPT_DEEPFOLD=0` 时 `-fopt-deepfold` 按名拒绝
   （`C3900U`），`-fno-opt-deepfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S192 ON 95 TU 产物文本 + 真实 Thumb 宽度解码 + CFG 活跃性/web 分析，文本改写后重新汇编）

| 阶段 | 命中 | 单独/顺序实测 Δ | 说明 |
|---|---:|---:|---|
| H1 高寄存 web 降级 | 65 条指令改名 | （与 H2 合计） | r8 23 / r9 26 / r10 14 / r12 2 条操作数改名 |
| H2 PUSH/POP 裁剪 | 36 处列表删项 | **−52 B**（H1+H2） | r8 10 / r9 4 / r10 14 / r11 2 / r12 6 条 PUSH/POP 列表裁剪 |
| T 严格二地址 S 形态 | 9 站 | −20 B（在 H 之后） | `gpio` 8 站 + `rcc_ex` 1 站（`MUL r4,r0,r3`→`MULS r0,r3`），直接 1 / web 改名 8 |
| F1 MOVW 小常量→MOVS | 9 站 | （与 F2 合计） | `hal` 4、`dma` 1、`flash` 1、`system` 3 |
| F2 ADD 地址折叠 | 5 站 | **−32 B**（F1+F2） | `dma` 1、`dma_ex` 1、`rcc` 3 |
| P 跨函数局部常量池 | 111 站点 / 19 锚点 / 26 池词 / 3 pad | **−116 B** | `dma_ex` 89 站/14 锚点/21 词/1 pad、`flash` 3/1/1/0、`flash_ex` 9/1/1/1、`rcc` 10/3/3/1 |
| **合计（组合模拟，重新汇编）** | | **−220 B** | 14,732 → 14,512 B，指令 5,861 → 5,856，0 汇编失败、无单元增长 |

- 顺序实测：14,732 →（H1+H2）14,680（−52）→（T）14,660（−20）→（F1+F2）14,628
  （−32）→（P）**14,512**（−116）。
- 组合模拟逐单元代码字节变化（10 单元变化，合计 −220 B；其余 85 单元不变）：
  `hal` 576→568（−8）、`dma` 2,000→1,996（−4）、`dma_ex` 2,488→2,392（−96）、
  `flash` 924→916（−8）、`flash_ex` 1,064→1,052（−12）、`gpio` 980→944（−36）、
  `rcc` 2,088→2,052（−36）、`rcc_ex` 1,028→1,016（−12）、`ll_utils` 804→800（−4）、
  `system_stm32f4xx` 240→236（−4）。
- 预注册预期 95 TU 代码字节 14,732 → 约 **14,512 B**（1.0425× armcc），**仍不超过
  armcc 13,920 B**（差 592 B）；**高于 200 B 门槛**（余量约 20 B）。
- 已评估的限制与风险：汇编写 C 侧宽度预测必须与 ark 汇编器实际编码宽度一致（本批
  主风险；实现时对 95 TU 逐一对照 objdump/annot 校验，任何不确定助记符保守拒绝）；
  汇编器不支持表达式立即数（实测 `[pc, #(expr)]` 编码为 imm=0），P 必须预计算确切
  整数 imm；P 的跨函数插入扩展函数 `.size` 文本元数据但不改代码/函数/标签集合。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_DEEPFOLD` 的两段：

- 函数级 `ark_deepfold_function(AsmBuffer *b, int from, unsigned retmask)`：仿
  `ark_slimfold_function`/`lf_prepare` 的函数行切片/重建结构，复用共享分析工具
  `RgLines`/`RFunc`/`rg_analyse`/`rg_width`/`rg_split_ops`/`rg_reg_exact`/`rg_low`/
  `rg_branch_kind`/`rg_target_label`/`rg_reads_flags`/`rg_writes_flags_def`/
  `rg_flags_dead_after`/`rg_replace_reg`；固定顺序 H1→H2→T→F1→F2，每 stage 重新分析
  当前行数组后统一应用，无改动时整函数文本逐字节不变。H1/T 需要寄存器 reaching-def
  web 与 pin/pout 活跃性（按标签感知 CFG 构建块、合并 H/D 活跃边）；F1/F2 使用
  `rg_flags_dead_after`/`rg_analyse` live-out。
- TU 级 `ark_deepfold_pool_text(AsmBuffer *b)`：仿 `ark_slimfold_pool_text` 的整 TU
  文本 pass，位于 `codegen_arm` 文本链末尾 `ark_slimfold_pool_text` 之后（仅
  `g_config.enable_opt_deepfold && buf.len > 0`）。解析指令行/标签/`.word`，按与汇编
  器一致的宽度模型算出每条指令地址，执行 §1 P 的贪心选择与最终布局，输出 `LDR
  rD, [pc, #imm]`、`.byte 0, 0xbf` 与 `.Llit_lp_N:`/`.word`。宽度预测复用/扩展
  `rg_width` 并在实现期中用 annot3/objdump 对 95 TU 逐条核对；遇 `.section`/`.data`/
  `.bss`/未知指示符整 TU 放弃。
- 配置接线（照 S190–S192 范本）：`ARKCC_FEATURE_OPT_DEEPFOLD`
  （`ARKCC_PROFILE_STM32_MIN` 或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、
  `enable_opt_deepfold`（默认 0）、`-fopt-deepfold`/`-fno-opt-deepfold`、
  `src/main.c` 裁剪 `C3900U` 按名拒绝、`Makefile` 的 `test-deepfold`
  （`tests/run_deepfold_tests.py`）并入 `test` 列表；默认关。调用点：`codegen_arm`
  文本 pass 链中 `ark_slimfold_function` 之后、`ark_cbz_prune_function` 之前
  （`g_config.enable_opt_deepfold && !fn_user_asm`）。
- 汇编器侧：本批预计无汇编器改动（`LDR rD,[pc,#imm]` 与 `.byte 0, 0xbf` 已有支持）；
  若实现期发现需补门控，按 S190/S191 做法同步更新 `tests/asm_cases/run_asm_cmp.py`
  并如实记录。

## 5. 实测结果（实现后回填，不改 §2 判据）

- 95 TU 三臂（OFF 臂 = S192 ON：`LF.BASE_ARGS + latefold + widthfold + bytefold +
  slimfold`）：
  - OFF = **5,861 指令 / 14,732 B 代码 / 241,058 B 文本**（与 S192 pin 相同）。
  - `-fno-opt-deepfold` 与 OFF 逐字节相同（95 单元代码与文本均同），OFF IS OFF。
  - ON = **5,856 指令 / 14,512 B 代码 / 241,721 B 文本**：净省 **−220 B（−1.49%）**，
    指令 **−5**（全部来自 F2 删除 `ADD`，其余规则不改条数）。
  - **−220 B 达到冻结的 200 B 门槛（余量 20 B）**；但 14,512 / 13,920 = **1.0425×**，
    仍差 **592 B**，**仍未超过 armcc**；按预注册仍 **opt-in、默认关、不进推荐配置**。
  - 逐单元代码字节（10 单元下降，合计 −220 B，0 增长，其余 85 单元逐字节不变）：
    `hal` 576→568（−8）、`dma` 2,000→1,996（−4）、`dma_ex` 2,488→2,392（−96）、
    `flash` 924→916（−8）、`flash_ex` 1,064→1,052（−12）、`gpio` 980→944（−36）、
    `rcc` 2,088→2,052（−36）、`rcc_ex` 1,028→1,016（−12）、`ll_utils` 804→800（−4）、
    `system_stm32f4xx` 240→236（−4）。与 §3 实现前量化逐项一致（合计 −220 B）。
  - 文本变化 11 单元（10 个降代码单元 + `stm32f4xx_hal_exti.c` 8,694→8,692 字节，仅
    H1 把 `ORR r12,r1,#1; BLX r12` 改名为 r4，代码字节不变）；其余 84 单元文本与
    代码逐字节相同；95 单元函数集合不变，标签集合只新增 `.Llit_lp_*`，OFF 池词
    是 ON 池词子集。
  - 与实现前离线黄金模型（§1 规则的独立模拟输出）逐行对比 **0 差异**（忽略 `.file`
    行）。
- 形态计数（逐 hunk 分类，0 未分类）：H1=60、H2=22（共删 36 个 PUSH/POP 列表项）、
  T=9、Tweb=11、F1=9、F2=5、P=111 站点（19 锚点块、26 个 `.Llit_lp_*` 标签/池词、
  3 个 `.byte 0, 0xbf` pad）。逐单元 pin 见 `tests/run_deepfold_tests.py`。
- 语义夹具（emit-and-run，比较返回值、512 B SRAM 快照与 sp）：H1/H2/T/F1/F2/P 六个
  正例全部命中且 OFF/ON 答案一致；T（源 S 仍活跃）、T（CMP 前使用）、F1（>255）、
  F2（rT 仍活跃）、F2（合并偏移 >124）、P（单次使用）、P（不等值）七个负例在两个臂
  逐字节相同且答案一致。

## 6. 门禁与回归（实现后回填）

- 门禁：`tests/run_deepfold_tests.py ./arkcc.exe` 全部检查通过（5 项显式 skip，均因
  自然 C 无法构造对应拒绝形态，测试 docstring 如实记录）；断言覆盖 OFF IS OFF、
  基线与 ON 总量 pin、−220 B/200 B 门槛/1.0425× 比值、逐单元代码与文本 pin、
  形态分类与 pin、函数/标签集合、`-S`/`-c` 代码字节一致、汇编后语义夹具正负例、
  裁剪构建（`-DARKCC_FEATURE_OPT_DEEPFOLD=0` 按名拒绝 `C3900U`、接受
  `-fno-opt-deepfold`、不带旗标文本与全量构建一致）。
- 汇编器：`ark_asm_extra_name` 放开 `LSLS/LSRS/ASRS/MULS` 四个核心 Thumb-1 二地址
  S 形态助记符（此前仅在 `-fopt-branch` 开关列表缺项被拒）；`tests/asm_cases/
  run_asm_cmp.py` 的 `SWITCH_CASES` 同步移除这 4 项（switch 列表 16 助记符，on
  汇编/off 拒绝）；实测 `run_asm_cmp.py --arkcc ./arkcc.exe --gnu-bin ...`：
  identical=12 differ=0。
- 全量 `make test`：`MAKE_EXIT=0`（新增 `test-deepfold` 已并入 `test` 列表）。
- 实现与 §4 方案的结构差异（规则语义与 §1/§2 一致）：实际实现为整 TU 行数组
  `ark_deepfold_text`（`codegen_arm` 文本链末尾 `ark_slimfold_pool_text` 之后单点
  调用），内部按 4 个 stage 顺序调用 `df_stage_h`（H1+H2）、`df_stage_t`、
  `df_stage_f`（F1+F2）、`df_stage_p`；每个 stage 前后用汇编器自身 `pass1_a`
  宽度记录器对当前文本重新排版测址（`df_layout_text`），而不是 §4 写的函数级
  `ark_deepfold_function` + TU 级 `ark_deepfold_pool_text` 两个入口；P 为最多 6 轮
  parity-aware 贪心，锚点按文本顺序、值升序，最终布局若任一站点 imm 越界或池词
  缺失（`bad>0`）则整体放弃本次 P 改写；F/T 规则按 §1 实际口径实现（T 的
  ADD/SUB 允许 0..255 立即数，候选集合与 S 选取同 §1）。
- 既有缺陷（非本批引入，未修改）：实现期发现 `-fopt-reg16` 在候选循环型 H2 夹具
  （8 个跨循环活跃 u32）上错编（OFF 臂去掉 `-fopt-deepfold` 同样触发，
  `LDR r2,[r2,#4]` 使用未初始化寄存器并 fault），故 H2 正例改用直线型夹具
  （PUSH/POP 由 `{r4..r10,lr}` 裁到 `{r4..r9,lr}`，代码 156→152 B，返回值一致）；
  该既有缺陷未在本批修改，留待后续单独立项定位。
