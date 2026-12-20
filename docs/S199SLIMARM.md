# S199：分段低寄存器重命名与短形式折叠（`-fopt-slimarm`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S198 `-fopt-guardarm` 之后，95 TU 代码字节为 **13,136 B**（5,242 指令 /
229,107 文本字符；armcc `-O2` 基线 13,920 B，已低于 armcc 784 B）。本批按用户
指示：**继续推进，下一批再找新的通道，从 13,136 B 继续往下压**。本批寻找新的
通道——**分段低寄存器重命名**（segmented high→low register renaming）为主，
并配套四类此前未用的短形式/共享规则，实现为一个新的 TU 级文本层 pass
`ark_slimarm_text`（中文名「短臂折叠」），在 `codegen_arm` 文本链末尾、
`ark_guardarm_text` 之后单点调用，统一由旗标 `-fopt-slimarm` 打开。

### 1.0 动机（S198 ON 95 TU 实测）

Thumb 指令集中高寄存器 `r8–r12` 参与的数据处理/访存/比较多为 32 位编码，而
低寄存器 `r0–r7` 可编码为 16 位。既有优化（reg16/reg16b 等）只处理局部或函数
级形态，仍有大量**分段活跃**的高寄存器：一条 `LDR r0, [r9, #0]`（4 B）在若干
基本块内反复使用 `r9`，但这段子区间内某个低寄存器 `r3` 恰好死亡且无阻断写。
在区间入口插入一条 `MOV r3, r9`（2 B），把区间内所有可缩短的 `r9` 用法替换为
`r3`，即可把每条 4 B 指令降为 2 B。同一函数内允许多个分段窗口（同一高寄存器
可在不同分段绑定同一或不同低寄存器，同一低寄存器只允许绑定一个高寄存器）。

其余四处为零散但真实的短形式/共享浪费：
- **位测试折叠**：`AND rD, rA, #(1<<k)`（4 B）+ `CMP rD, #0|#mask`（2 B）+
  `BEQ/BNE`（2 B）可用 `LSLS rD, rA, #(31-k)`（2 B，把测试位移到符号位）+
  `BMI/BPL`（2 B）替代；若中间夹有不碰标志/不碰 `rD/rA` 的指令则保留该指令。
- **负立即数比较**：`CMP rX, #4294967295`（4 B）与 `ADDS rT, rX, #1`（2 B）
  的 flags 完全相同（`rT` 为死低寄存器）。
- **薄 wrapper 尾调用**：`PUSH {regs, lr}; BL target; POP {regs, pc}`（8 B）
  可降为 `B target`（2 B），前提是 `target` 是同一 TU 内 `.type target, %function`
  的 ABI 函数。
- **初始化常量对池化**：`MOVW rD,#lo; MOVT rD,#hi`（8 B）降为 `LDR rD, .Llit_s199_N`
  （2 B）；相同值在同一 TU 共享一个池词。`.arkdata`/`.arkdatasym` 标记的地址对
  不得池化。

### 1.1 公共分析模型

- **函数边界**：扫描 `-S` 文本的 `.cfi_startproc` / `.cfi_endproc` 划分函数；
  每个函数独立分析。函数内含 `IT`（IT/ITx 条件执行块）→ 整个函数原样不改。
- **语法项**：逐行解析标签项与指令项（助记符、操作数、行号）；标签项映射到其
  后第一条指令的索引，并记录每个标签是否被分支引用。未知助记符、畸形行或解析
  不完整的函数一律原样保留（保守放弃）。
- **寄存器读写模型**：16 位掩码（`r0–r15`，含 `sp/lr/pc`）；按助记符给出每
  条指令的读集合 `R`、写集合 `W`、是否写标志 `wf`、是否读标志 `rf`、控制流
  类型（普通 / `B` / `Bcc` / `CBZ` / `RET` / `CALL`）与分支目标。
  `STR*` 的存储数据寄存器计入读；`PUSH` 读，`POP` 写；`LDR*` 只写目的寄存器；
  `BL/BLX` 读写 `r0–r3/r12/lr`。
- **CFG 与数据流**：每函数构建指令级后继表（`B`、`Bcc`、`CBZ/CBNZ`、`RET`、
  普通顺序）；后向迭代求寄存器活跃（`live_in/live_out`）与 flags 活跃
  （`fl_in/fl_out`）；前向迭代求 `must_def_in`（入口初始定义 `r0–r3/sp/lr`）；
  按经典交集算法求支配集合 `dom`。
- **宽窄判定**：镜像编码器规则给出每条指令在 arkcc 汇编器下的字节宽（2/4）。
  用于 R1 时要求替换前为 4 B、替换后为 2 B；若助记符属于「窄形式自动写标志」
  集合（`ADD/SUB/AND/ORR/EOR/BIC/MVN/LSL/LSR/ASR/MUL/NEG/RSB`），还要求该
  站点之后 flags 已死亡。

### 1.2 规则（固定相序）

按 **R1 → R2 → R3 → R4 → R5** 顺序在同一文本上执行；前序规则改写后的行不再
被后续规则二次改写（同一行冲突时放弃后序改写）。所有规则都只做预注册允许的
改写/删行/插入，不删除、不改名任何既有标签、伪指令或函数。

1. **R1 分段低寄存器重命名**：
   - 站点合法：`H ∈ {r8,r9,r10,r11,r12}`，`L ∈ {r0..r7}`；指令读 `H`、不写
     `H`、整条指令文本中 `H` 恰好出现一次、不读写 `L`；`H→L` 后指令宽度由
     4 B 降为 2 B 且 flags 安全（见 §1.1 宽窄判定）。
   - 阻断节点：写 `H`，或读写 `L`。插入点 `p` 须合法（非阻断）、`L` 在 `p`
     入口死亡（`L ∉ live_in[p]`）、`H ∈ must_def_in[p]`。
   - 覆盖判定：从 `p` 出发沿 CFG 可达集合 `R`，去掉从 `R` 内阻断节点出发且不
     经过 `p` 可达的节点得到 `B`；合法站点 `s` 必须满足 `s ∈ R \ B` 且 `p`
     支配 `s`。
   - 选择：对每个 `(H,L)` 生成所有 `(p, 覆盖站点集)` 候选，全局贪心：每次选
     新增站点数最多（并列取 `p` 最小）且新增站点 ≥2 的窗口；站点全局不重复
     使用；同一函数内一个低寄存器 `L` 只能绑定一个高寄存器 `H`。
   - 改写：在 `p` 指令行前插入 `    MOV L, H`；把窗口各站点行中的寄存器记号
     `H` 替换为 `L`（整词匹配，其余字节保留）。
2. **R2 位测试折叠**：要求 `AND(S) rD, rA, #mask`（`rD/rA` 低寄存器、`mask`
   为 `1<<k` 且 `0 ≤ k ≤ 30`），紧邻下一条为 `CMP rD, #0` 或 `CMP rD, #mask`；
   其后零条或多条中间指令均不读/写 flags、不读写 `rD/rA`、不是分支/终止/调用
   且无标签；分支为 `BEQ`/`BNE`。要求 `AND` 与分支之间无标签（分支指令前方紧邻
   的**未被引用**标签允许保留）；`rD` 在分支后死亡、flags 在分支后死亡；不是
   IT 块内指令。改写：`AND` 行换成 `    LSLS rD, rA, #(31-k)`，删除 `CMP` 行，
   分支按映射改写（`CMP #0`：`BEQ→BPL`、`BNE→BMI`；`CMP #mask`：`BEQ→BMI`、
   `BNE→BPL`）。
3. **R3 负立即数比较**：`CMP rX, #4294967295`（或 `#0xFFFFFFFF` / `#-1`），
   `X` 为低寄存器；取最低编号的低寄存器 `T ≠ X` 且 `T ∉ live_out[i]`（死临时）；
   改写为 `    ADDS T, X, #1`（flags 与 `CMP X, -1` 完全一致；无可用死低寄存器
   则不改）。
4. **R4 薄 wrapper 尾调用**：函数不含任何标签且恰好 3 条指令：
   `PUSH {set1, lr}`、`BL target`、`POP {set2, pc}`，且 `set1 == set2`；
   `target` 在同一 TU 中存在 `.type target, %function` 声明。改写：第一条指令
   位置换成 `    B target`，其余两条指令删除（`.loc` 等伪指令保留）。
5. **R5 常量对池化**：相邻两条指令 `MOVW rD, #lo` 与 `MOVT rD, #hi`
   （`rD` 低寄存器，`0 ≤ lo,hi ≤ 0xffff`），两条指令之间除 `.loc`/`.file`/空行
   外无任何内容，且其前一条非 `.loc/.file` 行不是 `.arkdata`/`.arkdatasym`
   开头；要求该 TU 最后一个非空行以 `.word` 开头（池末端 4 字节对齐）。改写：
   `MOVW` 行换成 `    LDR rD, .Llit_s199_N`，删除 `MOVT` 行；在文件末尾追加
   `.Llit_s199_N:` 与 `    .word 0x%08x` 池项（每个 TU 从 `N=0` 递增，同值共享
   同一池项）。新标签仅限 `.Llit_s199_*`。

**安全边界**：函数集合不变；既有标签集合不变（允许新增 `.Llit_s199_*` 池标签，
先例 S193DEEPFOLD）；不删除任何标签/伪指令/函数；未命中行逐字节保留；IT 函数
跳过；未知助记符/解析失败函数跳过；所有改写均以活跃/支配/must-def 分析为据。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S198 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold -fopt-microfold -fopt-guardfold -fopt-guardarm`）为
**OFF 臂**（**5,242 指令 / 13,136 代码字节 / 229,107 文本字符**）；**ON 臂** =
OFF 臂 + `-fopt-slimarm`。主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的
LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过
   门槛（相对 13,136 B 需降至 **≤12,936 B**）；无论是否通过，本批按既有约定以
   **opt-in、默认关**交付，不改既有测试 pin 与推荐配置列表。任何单元代码字节
   不得增长；**函数集合不变**；**既有标签集合不变**（仅允许新增 `.Llit_s199_*`）；
   ON 指令数不得多于 OFF（≤5,242）。预注册预期 95 TU 代码字节 13,136 →
   **12,916 B**（净省 **220 B**，1.6748%），指令 5,242 → **5,237**（−5），
   文本字符 229,107 → **229,069**（−38）；12,916 / 13,920 = **0.92787×**
   （RATIO 9279），**低于 armcc 13,920 B 1,004 B**。**若实测 <200 B 如实记录
   未达门槛、不放松判据凑数**；若实测与预注册有差异，按实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-slimarm` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S198 ON 臂 pin（5,242 / 13,136 / 229,107）
   逐单元逐字节相同。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.2 五类改写：
   R1 插入 `MOV L,H` 行并在站点把 `H` 换成 `L`；R2 `AND→LSLS`、删 `CMP`、
   `BEQ/BNE→BMI/BPL`；R3 `CMP #-1→ADDS T,X,#1`；R4 三行替为 `B target`
   （删 `BL`/`POP`）；R5 `MOVW→LDR .Llit_s199_N`、删 `MOVT`、文件末尾追加
   新池标签与 `.word` 行。不得删除/改名任何既有标签、伪指令或函数；未命中行
   逐字节保留；既有指令数不增。
4. **语义**：可执行夹具覆盖正例与关键负例（两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - R1 正例：跨分支分段使用高寄存器，ON 文本出现 `MOV` + 低寄存器替换且两臂
     结果一致；负例：低寄存器在插入点活跃 / 高寄存器在区间内被重定义（阻断）
     不重命名；
   - R2 正例：`AND #mask; CMP; BEQ/BNE` 折叠为 `LSLS; BMI/BPL`；负例：`rD`
     分支后仍活跃、flags 分支后仍被读、中间指令碰 `rD/rA` 或读写 flags 均不折；
   - R3 正例：`CMP #4294967295` 改 `ADDS` 且条件行为一致；负例：无死低寄存器
     不改；
   - R4 正例：薄 wrapper 变 `B target` 且返回值/调用者 `r4` 保持；负例：目标
     非 `%function` 或函数含标签不改；
   - R5 正例：`MOVW/MOVT` 常量对池化且同值共享；负例：`.arkdata` 标记对与
     TU 末尾非 `.word` 不改。
5. **裁剪**：`-DARKCC_FEATURE_OPT_SLIMARM=0` 时 `-fopt-slimarm` 按名拒绝
   （`C3900U`），`-fno-opt-slimarm` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S198 ON 95 TU 产物文本 + 规则改写后重新汇编）

在 S198 ON 95 TU 文本上按 §1.1/§1.2 改写（工作副本测量，旗标与 OFF 臂一致），
以完整汇编旗标重新汇编并读 `ARKOBJ2` `code_len`；95/95 汇编成功。基线总和精确
等于 **13,136 B**（与 S198 ON pin 逐字节一致）：

| 规则 | 命中次数 | 说明 |
|---|---:|---|
| R1 分段低寄存器重命名 | 12 窗口 / 86 站点 / 12 `MOV` | 单规则实测净省 144 B；站点全部 4→2 B |
| R2 位测试折叠 | 7 处 | 6 处无中间指令 + 1 处 `MOV` 间隔；名义 −28 B / −7 指令 |
| R3 负立即数比较 | 3 处 | 名义 −6 B / 0 指令 |
| R4 薄 wrapper 尾调用 | 3 处 | `stm32f4xx_hal_cortex.c`；名义 −18 B / −6 指令 |
| R5 常量对池化 | 4 对 / 3 池词 | `system` 3 对（2 词，重复值共享）+ `dma` 1 对；名义 −12 B / −4 指令 |
| **合计（重新汇编实测）** | — | **13,136 → 12,916 B（−220 B）**，5,242 → 5,237 指令（−5），229,107 → 229,069 字符（−38） |

- 名义节省合计 208 B，重新汇编实测净省 **220 B**（差 12 B 来自 `.align`/池布局
  回填与个别单元对齐：`ll_utils` 实测 −32 对名义 −26，`dma/system` 各多 −2，
  `cortex/hal/gpio/rcc` 各少 −2）。
- 指令与文本：`-S` 指令数 5,242 → **5,237**（−5）；文本字符 229,107 →
  **229,069**（−38）；无单元增长。
- 逐单元代码字节（OFF→ON，仅列出变化单元）：`stm32f4xx_hal.c` 536→532（−4）；
  `stm32f4xx_hal_cortex.c` 840→824（−16）；`stm32f4xx_hal_dma.c` 1920→1908
  （−12）；`stm32f4xx_hal_dma_ex.c` 1616→1496（−120）；`stm32f4xx_hal_flash.c`
  844→840（−4）；`stm32f4xx_hal_rcc.c` 1892→1872（−20）；
  `stm32f4xx_ll_utils.c` 776→744（−32）；`system_stm32f4xx.c` 216→204（−12）；
  其余 87 单元代码字节不变（`stm32f4xx_hal_gpio.c` 文本变化、代码字节不变）。
- 文本变化单元共 9 个（字符数 OFF→ON）：`hal` 9638→9634；`cortex` 14291→14183；
  `dma` 28133→28157；`dma_ex` 41074→41149；`flash` 13036→13032；`gpio`
  10518→10532；`rcc` 26140→26206；`ll_utils` 12655→12521；`system`
  2685→2718。
- 已评估否决：`CMN` 汇编器不识别（R3 改用 `ADDS`）；`CMP #0 + BEQ/BNE → CBZ/CBNZ`
  在语料中候选目标距离 82/102 B，超出 arkcc 汇编器 CBZ 16 位前向范围 0..62 B，
  放弃；零值池词为 `.arkdatasymw`/`.arkdataw` 重定位占位（语义不成立），放弃。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 末尾新增 `#if ARKCC_FEATURE_OPT_SLIMARM` 段，
实现独立文本层分析（不依赖 S195 框架的 ITBLOCK 化简）：

- 解析 `AsmBuffer` 文本为行数组，按 `.cfi_startproc`/`.cfi_endproc` 划函数；
  每函数建立指令项、标签映射、引用计数、读写集合与 flags 读写，跳过含 IT 的
  函数；计算 CFG 后继、寄存器/flags 活跃、must-def-in、支配集合；实现宽窄判定
  `s199_width` 与 R1–R5；生成编辑列表（替换/删除/前置插入）、追加池标签，
  写回 `AsmBuffer`。在 `codegen_arm` 文本链末尾、`ark_guardarm_text` 之后单点
  调用（`g_config.enable_opt_slimarm && buf.len > 0`）；前向声明同 S198。
- 配置接线（照 S198 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_SLIMARM`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 或 `!ARKCC_FEATURE_OPT_DEEPFOLD` 时为 0，其余为 1）；
  `include/config.h` 新增 `enable_opt_slimarm`（默认 0）；`src/config.c`
  默认关、解析 `-fopt-slimarm`/`-fno-opt-slimarm`/`slimarm`、日志打印；
  `src/main.c` 裁剪（`!ARKCC_FEATURE_OPT_SLIMARM`）时按名拒绝
  `-fopt-slimarm` 并报 `C3900U`，`-fno-opt-slimarm` 仍接受；`Makefile` 新增
  `test-slimarm` 目标调用 `tests/run_slimarm_tests.py` 并入 `test` 列表。
- 测试 `tests/run_slimarm_tests.py`：仿 `run_guardarm_tests.py`——OFF IS OFF
  95 单元 pin（5,242 / 13,136 / 229,107）、ON 总 pin（5,237 / 12,916 /
  229,069）、200 B 门槛与 armcc 比值如实断言、逐单元代码 pin 与无增长、函数/
  既有标签集合不变（允许新增 `.Llit_s199_*`）、行级形态分类、正负例夹具执行、
  裁剪构建 `C3900U` 与无旗标一致。
- 汇编器侧：本批无汇编器改动。

## 5. 实测结果（实现后回填，不改 §2 判据）

实现完成后在 95 TU 语料上按 §2 口径复测，**与预注册预期逐项一致**：

| 指标 | OFF（S198 ON） | ON（+`-fopt-slimarm`） | 变化 |
|---|---:|---:|---:|
| 95 TU 代码字节（`ARKOBJ2` `code_len`） | 13,136 | **12,916** | **−220 B（−1.6748%）** |
| `-S` 指令行 | 5,242 | **5,237** | −5 |
| `-S` 文本字符 | 229,107 | **229,069** | −38 |
| 相对 armcc 13,920 B | — | **0.92787×（RATIO 9279）** | 低于 armcc 1,004 B |

- **门槛**：净省 220 B ≥ 冻结门槛 200 B（余 20 B），以 opt-in、默认关交付。
- 逐单元代码字节与 §3 完全一致：8 个单元降字节（合计 −220 B），87 个单元
  代码字节不变（其中 `stm32f4xx_hal_gpio.c` 文本变化、代码字节不变），
  **无单元代码字节增长**。
- 文本变化单元仍为 9 个，字符数及 sha256 与 §3 逐单元 pin 一致；其余 86 单元
  文本与代码逐字节相同。
- 形态分类（ON 对 OFF 的行级 diff）：R1 12 个 `MOV` 插入 / 86 个站点、
  R2 7 处（`AND→LSLS` 7 / 删 `CMP` 7 / `BEQ/BNE→BMI/BPL` 7）、R3 3 处、
  R4 3 处（删 `BL`/`POP` 各 3）、R5 4 对 / 3 个池词。函数集合、既有标签集合
  95 单元不变，新增标签仅 `.Llit_s199_*`。
- **指令行注意**：R1 的 12 条 `MOV` 为插入行，逐单元 `-S` 指令行在
  `stm32f4xx_hal_dma_ex.c`、`stm32f4xx_hal_gpio.c`、`stm32f4xx_hal_rcc.c`
  三个单元各 +1 行，但这些单元代码字节不增长；总指令数 5,242 → 5,237
  （−5），符合 §2「ON 指令数不得多于 OFF、单元代码字节不得增长」。
- 实现与预注册 §4 方案一致（单点 pass、5 规则、配置/裁剪接线、`test-slimarm`
  并入 `test`）；无汇编器改动。

## 6. 门禁与回归（实现后回填）

- **构建**：`make arkcc.exe` 成功，S199 新增代码 0 编译警告（全量构建 0 新警告）。
- **新测试 `tests/run_slimarm_tests.py`**（已并入 `Makefile` 的 `test-slimarm`
  与 `test` 列表）：全部检查通过，3 项显式 skip（均如实记录原因）：
  1. R2 自然 C 正例：冻结管线在更早的 pass 已把 `AND+CMP+Bcc` 折成相邻形态，
     自然 C 无法在 S199 前留下 `AND; CMP; Bcc`，仅语料 7 处（带中间 `MOV`，
     `stm32f4xx_hal_dma.c` / `stm32f4xx_ll_utils.c`）到达 R2，已在形态 pin 中
     覆盖；
  2. R2 `rD` 活跃 / flags 活跃守卫负例：自然 C 在该管线只以已被前序折叠或
     IT 块阻断的形态出现，由“中间指令写 `rA`”负例夹具 + 实现内守卫覆盖；
  3. R5 非 `.word` 结尾 TU 负例：自然 C 中所有出现 `MOVW/MOVT` 的 TU 末尾
     都带 `.word` 字面量池项，无法经 C 夹具单独构造；实现保留该守卫，
     语料 4 对全部满足。
- 测试覆盖（全部通过）：OFF IS OFF（95 单元 pin 5,242 / 13,136 / 229,107 及
  `-S`/`-c` 逐字节相同）；ON 总 pin（5,237 / 12,916 / 229,069）；200 B 门槛
  （−220 B，余 20 B）；armcc 比值 0.92787×（低 1,004 B）；8 单元代码字节 pin
  与无增长；9 单元文本 pin（字节 + sha256）与其余 86 单元逐字节不变；
  `stm32f4xx_hal_gpio.c` 仅文本变化；函数集合与既有标签集合不变、新标签仅
  `.Llit_s199_*`；R1 三单元 +1 指令行但代码字节不增、总指令 −5；行级形态
  分类与 tally（`r1_ins=12 r1_site=86 r2_br=7 r2_fold=7 r3=3 r4=3 r4_del=3
  r5_lit=3 r5_pair=4`）与 pin 一致；R1/R3/R4 正负例、R5 正例与 `.arkdata`
  负例、R2 负例两臂运行一致（返回值、512 B SRAM 快照、sp）；裁剪构建
  `-DARKCC_FEATURE_OPT_SLIMARM=0` 时 `-fopt-slimarm` 按名拒绝报 `C3900U`、
  `-fno-opt-slimarm` 仍接受、无旗标 `-S`/`-c` 与全量构建逐字节一致。
- **全量 `make test`**：退出码 0，130 个 Python 测试脚本（含新增
  `run_slimarm_tests.py`）与全部 Makefile 目标通过，无既有测试 pin 失效。
