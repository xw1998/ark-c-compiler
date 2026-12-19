# S198：守卫臂折叠——恒真守卫折叠与共享臂分支反转（`-fopt-guardarm`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S197 `-fopt-guardfold` 之后，95 TU 代码字节为 **13,324 B**（5,335 指令 /
231,033 文本字符；armcc `-O2` 基线 13,920 B，已低于 armcc 596 B）。本批按用户
指示：**继续推进，下一批再找新的通道，从 13,324 B 继续往下压**。与 S188–S197
既有规则不同，本批寻找一个此前未用的通道——**恒真守卫折叠**（always-taken
guard folding），实现为一个新的 TU 级文本层 pass `ark_guardarm_text`（中文名
「守卫臂折叠」），在 `codegen_arm` 文本链末尾、`ark_guardfold_text` 之后单点
调用，统一由旗标 `-fopt-guardarm` 打开。

### 1.0 动机（S197 ON 95 TU 实测）

S197 的 guardfold 只删「等值不可能成立」的 `BEQ`/`CBZ`（不可能命中的路径），
删完后 `stm32f4xx_hal_dma_ex.c` 的 `HAL_DMAEx_MultiBufferStart_IT` 里仍留下
一类反向浪费：守卫区间已排除 `r7 == 1120`，于是最后一条
`CMP r7, r11; BNE .Ltgt`（`r11 = 1120`）成为**恒真守卫**——条件恒成立、分支
永远跳转，但其直落臂（fall-through）仍是一段真实存在、永远不可达的代码
（多为 `LDR/MOV; B ...` 回到目标块或与前面的 `BEQ` 共享的臂）。类似地，在
共享臂形态中，前一条 `BEQ .Lcf` 与这条恒真 `BNE` 指向同一目标块，形成
「`CMP; BEQ 共享臂; CMP; BNE 同一目标`」的可反转结构。S197 没有「恒真」方向
的规则，这些恒真守卫、不可达直落臂与可反转共享臂从未被折叠。

本 pass 复用 S197 的 CFG 前向 must 常量 + 无符号区间 + 仿射数据流与精确 flags
状态，在分支处按「等值不可能成立」判定 `BNE`/`CBNZ` 恒真，再做三种折叠：
R1 死臂折叠、R2 共享臂分支反转、R3 恒真守卫降为无条件转移。以 3 次定点迭代
（每轮重新做数据流）达到不动点。95 TU 上只有 `stm32f4xx_hal_dma_ex.c` 命中，
其余 94 单元逐字节不变。

### 1.1 公共分析模型

- **函数边界与语法项**：复用 S195 `tf_*` 框架（`tf_parse_func` → `TfItems`；
  `TfAn` 的 blocks / labmap / succ）。未知助记符、畸形 IT 块 → 该函数原样不改。
  `ITBLOCK` 是不透明项：转移时清空全部状态、不参与折叠。
- **基本块与 CFG**：沿用 `tf_an_build`。条件分支与 `CBZ/CBNZ` 的每条后继边按
  taken（命中目标标签）/ fallthrough（直落下一块）区分；`preds[]` 记录每个块
  的入边数（含 fallthrough 入边）。
- **状态域（每基本块入口/出口，与 S197 相同）**：`const[16]`（must 常量）、
  `bounds[16]`（无符号区间 `[lo, hi]`）、`aff[16]`（`(root, delta)` 仿射）、
  `flags`（`none` / `('cmp', reg, K)` / `('zero', reg)`）；入口空状态、不可达块
  不参与折叠、前向工作队列迭代到不动点。
- **精确标志模型（S197 修正保留）**：文本打印把 16 位写标志形式（`SUBS`、
  `ADDS`、`MOVS`、`LSLS`、`ADCS` 等）缩写为不带 S 的 `SUB`/`ADD`/`MOV` 等；
  本 pass 用 `gf_addsub_sform` / `gf_insn_kills_flags` 镜像编码器规则，使
  `flags` 状态与真实编码一致（`ADD.W`/`AND.W`/`MOVW`/`ADDW` 等 32 位拼写不
  改标志；16 位 `ADD/SUB/MOV` 立即数形式写标志）。
- **等值可能性判定** `eq_possible(state, reg, target)`（与 S197 相同）：常量直
  判；`target ∉ bounds` 为不可能；有仿射 `(root, delta)` 时以
  `(target − delta) mod 2^32 ∉ bounds(root)` 判不可能；无实据返回可能。
- **路径级 flag-dead 分析（CFG 感知）** `gf_flags_dead_at(T, G, bi, kstart,
  depth)`（内部递归 `gf_flags_dead_blk`）：
  - 顺序扫描块内指令：遇写标志指令（纯比较 `CMP/CMN/TST/TEQ` 或带 S 后缀的
    标志写指令）→ 死（1）；遇条件分支 → 读标志 → 0；遇终止符（`B/CBZ/CBNZ/
    POP pc`）→ 所有 CFG 后继都必须为死（`depth < 8`，无后继=返回=死 1）；遇
    `gf_nf_safe_list` 中的非标志指令 → 继续（最多 24 条，超限返回 0）；其他
    指令 → 0；
  - 块结尾无终止符 → 落入下一个有指令的块递归；`depth >= 8` 保守返回 0。
- **定点迭代**：`ark_guardarm_once` 返回「是否有改动」；`ark_guardarm_text`
  最多循环 3 次直到 `!ark_guardarm_once(b)`（当前 R2 产物 `BNE` 为「可能相等」
  恒真不成立，第二轮不再产生新改写）。

### 1.2 规则（单一规则族：恒真守卫折叠）

在块尾 `BNE` / `CBNZ` 处，当前 `flags` 证明分支条件恒成立时
（`BNE`：`flags = ('cmp', r, K)` 且 `eq_possible(r, K)` 为假，或
`flags = ('zero', r)` 且 `eq_possible(r, 0)` 为假；`CBNZ rD, .L`：
`eq_possible(rD, 0)` 为假），按序尝试：

1. **R1 死臂折叠**：直落块 `ft` 存在、`ft` 的入边数 `preds[ft] == 1`（只由本
   守卫进入）、`ft` 之后的下一个有指令块恰为守卫目标块 `tgt`（`tgt == ft + 1`），
   且 `ft` 内没有任何被引用的标签：删除守卫行与 `ft` 的全部行。若为 `BNE` 且
   同块内最近的写标志项是纯 `CMP` 且 `tgt` 首条指令处标志在任何路径上都已
   死亡（`gf_flags_dead_from`）→ 同时删除该 `CMP` 行。
2. **R2 共享臂分支反转**：守卫为 `BNE`，守卫所在块恰含 2 条指令（纯 `CMP` +
   `BNE`）、该块入边数 `preds[bi] == 1`；`ft` 入边数 `preds[ft] == 2`；前一有
   指令块 `pa` 的末条为 `BEQ` 或 `CBZ`，其 fallthrough 落到守卫块、taken 落到
   `ft`；守卫块内无被引用标签。则把 `pa` 的 `BEQ` 改写为 `BNE tgtlab`（目标
   改为守卫的 taken 目标），或把 `CBZ` 改写为 `CBNZ`（保留原寄存器操作数，目标
   改为 `tgtlab`）；删除守卫块的纯 `CMP` 行与 `BNE` 行。
3. **R3 恒真守卫降为无条件转移**：R1/R2 均不适用时，若 `BNE` 前一条指令紧邻
   纯 `CMP` 且目标块首条指令处标志在所有路径上已死亡 → 把 `BNE` 改写为同
   目标的 `B`，删除该 `CMP` 行。

**安全边界**：只在 `flags` 可被完整跟踪且 `eq_possible` 有实据（常量 / 区间 /
与区间根的仿射差）时才判定恒真；R1/R2 要求无被引用标签，绝不删除或改名标签；
不新增行；不改写 `CMP` 以外非分支指令；未命中行逐字节保留；函数集合与标签
集合不变；最多 3 次定点迭代。

**与 S188–S197 不重复**：S197 guardfold 只删「不可能命中」的 `BEQ`/`CBZ`；
本规则处理相反方向——「恒为真」的 `BNE`/`CBNZ` 守卫，删不可达直落臂、反转
共享臂的 `BEQ`/`CBZ`、把恒真守卫降为 `B` 并成对删除纯 `CMP`。不以删除任何
仍可能执行的路径为代价。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S197 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold -fopt-microfold -fopt-guardfold`）为 **OFF 臂**
（5,335 指令 / 13,324 代码字节 / 231,033 文本字符；S197 精确标志模型修正
后插 pin，代码字节不变）；**ON 臂** = OFF 臂 + `-fopt-guardarm`。主口径为
`-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过
   门槛；无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试
   pin 与推荐配置列表。任何单元代码字节不得增长；**函数集合不变**；**既有
   标签集合不变**；ON 指令数不得多于 OFF。预注册预期 95 TU 代码字节 13,324 →
   约 **13,136 B**（文本层实测净省 **188 B**，1.411%），指令 5,335 → 约
   **5,242**（−93），文本字符 231,033 → 约 **229,107**（−1,926）；
   13,136 / 13,920 = **0.94368×**（RATIO 9437），**低于 armcc 13,920 B 784 B**。
   **若实测 <200 B 如实记录未达门槛、不放松判据凑数**；若实测与预注册有差异，
   按实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-guardarm` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S197 ON 臂修正后 pin（5,335 / 13,324 /
   231,033）逐单元逐字节相同；不加旗标时 S197 既有 pin 维持（按修正后 pin）。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许：删除行（守卫行 `BNE`、配对
   纯 `CMP` 行、R1 删除的死直落块指令行，含其 `B/LDR/MOV` 等），以及三类改写
   ——`BEQ→BNE`（目标变为守卫目标）、`CBZ→CBNZ`（保留寄存器，目标变为守卫
   目标）、`BNE→B`（同目标，且其紧邻纯 `CMP` 行被删）；不得有插入行，不得
   删除/改名任何标签、伪指令或函数；未命中行逐字节保留。
4. **语义**：可执行夹具覆盖正例与关键负例（两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - 正例：R1 恒真守卫 + 独占死直落臂被删；R2 共享臂 `BEQ`/`CBZ` 反转为
     `BNE`/`CBNZ`；R3 恒真 `BNE` 降为 `B`；
   - 负例：区间覆盖的比较（守卫不恒真）不折叠；无 bounds 不折叠；有符号守卫
     保守不剪；`IT` 块内不剪；标志在目标块首条指令被读取（不删 `CMP`）；死
     直落块内标签被引用时不删块（保守跳过）。
5. **裁剪**：`-DARKCC_FEATURE_OPT_GUARDARM=0` 时 `-fopt-guardarm` 按名拒绝
   （`C3900U`），`-fno-opt-guardarm` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S197 ON 95 TU 产物文本 + 规则改写后重新汇编）

在 S197 ON 95 TU 文本上按 §1.1/§1.2 改写（C 实现工作副本测量，旗标与 OFF 臂
一致），以完整汇编旗标重新汇编并读 `ARKOBJ2` `code_len`；95/95 汇编成功。
基线总和精确等于 **13,324 B**（与 S197 修正 pin 逐字节一致）：

| 规则 | 命中次数 | 净删行数 | 说明 |
|---|---:|---:|---|
| R1 死臂折叠 | 3 | 12 | 3 处 `CMP+BNE+死臂`（2×`LDR;B`、1×`MOV;B`）整块删除 |
| R2 共享臂反转（`BEQ→BNE`） | 35 | 70 | 每处删 `CMP+BNE` 两行 |
| R2 共享臂反转（`CBZ→CBNZ`） | 4 | 8 | 每处删 `CMP+BNE` 两行 |
| R3 恒真守卫降为 `B` | 3 | 3 | `CMP+BNE` 两行替换为单行 `B` |
| **合计（重新汇编实测）** | **45 处** | **93** | 1 单元下降、94 不变、0 增长 |

- 93 条指令（多为 16 位：纯 `CMP r7, r11`、`BNE`/`BEQ`/`CBZ`/`B`、`LDR`、
  `MOV`；仅个别 32 位 `CMP r7, #1168`）按名义 2 B/条约 186 B；重新汇编实测
  净省 **188 B**（差 2 B 来自 `.align`/常量池布局回填），最终以 95 TU 重新
  汇编的代码字节 13,324 → **13,136 B**（−188 B）为准。
- 指令与文本：`-S` 指令数 5,335 → **5,242**（−93）；文本字符数 231,033 →
  **229,107**（−1,926）；无单元增长。
- 逐单元代码字节（OFF→ON）：`stm32f4xx_hal_dma_ex.c` 1,804→1,616（−188）；
  文本 43,000 → 41,074 字符（off sha256 `7b81778b78d4860e69b1e3ab805d27a62ef
  068448c05cb4ddab045b1db8ec76c`，on sha256 `db1b30c0c8c73629102412e29bac30
  404e59ff5eb4127a7c2136bc9a812e8351`）；其余 94 单元逐字节不变。
- 预注册预期 95 TU 代码字节 13,324 → 约 **13,136 B**：−188 B（−1.411%），
  **低于 200 B 门槛 12 B**（若最终读数仍为 188 B 则如实记录未达门槛，不放松
  判据凑数）；13,136 / 13,920 = **0.94368×**（RATIO 9437），**低于 armcc
  784 B**。
- 调试插桩 MISS 统计（`ARKCC_GA_DBG`，`dma_ex` 单单元）：剩余 2 处 `BNE`
  虽恒真但目标块首条处 `flags` 未死亡（`fdead=0`），删 `CMP` 不合法、改 `B`
  无字节收益，保守不动。
- 已评估风险与保守面：未知助记符/畸形 IT → 跳过；`ITBLOCK` 清空状态；
  `BL/BLX` 杀 caller-saved 与 flags；有符号条件不剪；`flags` 为 `none` 不剪；
  路径级 flag-dead 深度上限 8、连续安全指令上限 24；块结尾无终止符落到下一
  有指令块递归；无后继视为返回=死；R1/R2 要求无被引用标签、`preds` 精确匹配；
  只做 3 次定点迭代。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 复用 S195/S196/S197 `tf_*`/`GfState` 文本层
框架：

- 将公共框架区宏守卫扩展为加入 `ARKCC_FEATURE_OPT_GUARDARM`；
  `ark_guardfold_text` 与 `ark_guardarm_text` 及其调用点各自由对应宏守卫。
- 新增 `#if ARKCC_FEATURE_OPT_GUARDARM` 段：`ark_guardarm_once(AsmBuffer *b)`
  （返回是否有改动）与定点包装 `ark_guardarm_text(AsmBuffer *b)`（最多 3 次），
  复用 `GfState`、`gf_eq_possible`、`gf_block_succ`、`gf_pred_block`，新增
  CFG 感知 `gf_flags_dead_at` / `gf_flags_dead_blk` / `gf_flags_dead_from`
  （路径级 flag-dead，替换 S197 的直线扫描版本）、`gf_rewrite_br` 行改写与
  `gf_nf_safe_list`。在 `codegen_arm` 文本链末尾、`ark_guardfold_text` 调用
  之后单点调用（仅 `g_config.enable_opt_guardarm && buf.len > 0`）；前向声明
  同 S197。
- 配置接线（照 S197 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_GUARDARM`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 或 `!ARKCC_FEATURE_OPT_GUARDFOLD` 时为 0，其余为
  1）；`include/config.h` 新增 `enable_opt_guardarm`（默认 0）；`src/config.c`
  默认关、解析 `-fopt-guardarm`/`-fno-opt-guardarm`/`guardarm`、日志打印；
  `src/main.c` 裁剪（`!ARKCC_FEATURE_OPT_GUARDARM`）时按名拒绝
  `-fopt-guardarm` 并报 `C3900U`，`-fno-opt-guardarm` 仍接受；`Makefile` 新增
  `test-guardarm` 目标调用 `tests/run_guardarm_tests.py` 并入 `test` 列表。
- 测试 `tests/run_guardarm_tests.py`：仿 `run_guardfold_tests.py`——OFF IS OFF
  95 单元 pin（5,335 / 13,324 / 231,033）、ON 总 pin（5,242 / 13,136 /
  229,107）、200 B 门槛与 armcc 比值如实断言、逐单元代码 pin 与无增长、函数/
  标签集合不变、行级形态分类（删除行 + `BEQ→BNE`/`CBZ→CBNZ`/`BNE→B` 或
  `CMP+BNE→B` 改写）、正负例夹具执行、裁剪构建 `C3900U` 与无旗标一致。
- S197 同步：`tests/run_guardfold_tests.py` 更新修正后 pin（OFF 5,533 /
  13,708 / 235,017，ON 5,335 / 13,324 / 231,033），`docs/S197GUARDFOLD.md`/
  `.en.md` 补精确标志模型修正说明与实测 pin。
- 汇编器侧：本批无汇编器改动；规则只删除/改写分支与删行

## 5. 实测结果（实现后回填，不改 §2 判据）

本批 C 实现（`ark_guardarm_text`，`src/backend/arm/backend_arm.c`）在 95 TU 上按 §2 冻结口径实测，读数与 §2/§3 预期一致：

- **三臂合计（指令 / 代码字节 / 文本字符）**：
  - OFF 臂（S197 ON 完整旗标）：**5,335 / 13,324 / 231,033**
  - `-fno-opt-guardarm`：与 OFF **逐单元逐字节相同**（OFF IS OFF 通过）
  - ON（`+ -fopt-guardarm`）：**5,242 / 13,136 / 229,107**
- **收益**：代码字节 **−188 B（−1.411%）**，指令 **−93**，文本字符 **−1,926**；13,136 / 13,920 = **0.94368×**（RATIO 9437），**低于 armcc 13,920 B 784 B**。
- **门槛结论（如实）**：−188 B **低于冻结的 200 B 门槛 12 B，未达门槛**；按 §2 不放松判据、不凑数，以 opt-in、默认关交付，不进入推荐配置。
- **逐单元**：仅 `stm32f4xx_hal_dma_ex.c` 变化，代码 **1,804 → 1,616 B（−188）**，文本 **43,000 → 41,074 字符**（off sha256 `7b81778b78d4860e69b1e3ab805d27a62ef068448c05cb4ddab045b1db8ec76c`，on sha256 `db1b30c0c8c73629102412e29bac30404e59ff5eb4127a7c2136bc9a812e8351`）；其余 94 单元 `-c` 代码与 `-S` 文本逐字节不变；无单元增长；95 单元函数集合、标签集合与指令数方向（不增）全部保持。
- **形态（按 §2.3 口径的序列比对分类器）**：`del:CMP` 45（42 行删除 + 3 处 R3 折叠中的 CMP）、`del:BNE` 42、`del:LDR` 2、`del:B` 3、`del:MOV` 1、`rew:BEQ->BNE` 35、`rew:CBZ->CBNZ` 4、`rew:BNE->B` 3；无插入行，无标签/伪指令/函数被删除或改名，净删 93 行。
- **测试 `tests/run_guardarm_tests.py`**：全部检查通过（`all checks passed (3 skipped)`）：
  - R1 正例：死臂与配对的 `CMP+BNE` 4 行删除（代码 188 → 180 B）；
  - R1 带标签直落臂正例：同样折叠死臂且两条臂的标签集合完全一致（标签行保留）；
  - R2+R3 正例：2× `BEQ→BNE` 共享臂反转 + 1× `CMP+BNE→B` 恒真降级（代码 328 → 316 B）；
  - R3 正例（`BEQ_POS_FIXTURE` 形态）：3× `CMP+BNE→B`（代码 324 → 320 B）；
  - 4 个负例（`rangeneg` / `noguard` / `signedneg` / `cbzpos`）加 `-fopt-guardarm` 后文本逐字节不变；上述正负例两臂返回值、512 B SRAM 快照与 sp 全部一致且 ON 代码不增长；
  - 3 项显式 skip（受自然 C 生成形态限制，均由语料形态覆盖）：R2 `CBZ→CBNZ` 夹具、恒真 `CBNZ` 夹具、直落块首条为 flag reader 的保守负例。
- **实现期修正与说明**：
  - **S197 精确标志模型修正**（已同步 `docs/S197GUARDFOLD.md`/`.en.md` 与 `tests/run_guardfold_tests.py`）：16 位缩写 `ADD/SUB/MOV` 等实际写标志、`.W` 不写，按此更新 guardfold pin 为 5,335 / 13,324 / 231,033（108 BEQ / 79 CMP / 11 CBZ）。
  - **R1 标签边界收紧**：R1 死臂折叠要求直落块 `ft` 内不存在任何标签项（有则放弃折叠），确保任何情况下既有标签集合不变；语料命中不变（实测 pin 与形态均不变）。
  - 调试 MISS 2 处 `BNE` 因目标首块处 flags 未死亡而保守不动。

## 6. 门禁与回归（实现后回填）

- **构建**：`arkcc.exe` 全量构建 `EXIT=0`，新增 `ARKCC_FEATURE_OPT_GUARDARM` 段（`src/backend/arm/backend_arm.c`）**0 新警告**；`-DARKCC_FEATURE_OPT_GUARDFOLD=0` 语法检查通过（GUARDARM 自动随 GUARDFOLD 为 0）。
- **单测**：`tests/run_guardarm_tests.py` 全部检查通过（`all checks passed (3 skipped)`，`EXIT=0`）；`tests/run_guardfold_tests.py` 在 S197 精确标志模型修正后全部通过（`all checks passed (2 skipped)`，`EXIT=0`）；已并入 `Makefile` 的 `test` 列表（`test-guardarm`，位于 `test-guardfold` 之后）。
- **裁剪构建**：`-DARKCC_FEATURE_OPT_GUARDARM=0` 时 `-fopt-guardarm` 按名报 `C3900U` 拒绝，`-fno-opt-guardarm` 仍接受，无旗标时 `-S` 文本与 `-c` 对象和全量构建逐字节一致。
- **全量 `make test`**：`MAKE_EXIT=0`，`test` 列表共 **134** 个测试目标（129 个 Python 测试脚本 + 5 个编译冒烟目标）全部通过（`run_guardarm_tests.py` 在末尾，`all checks passed (3 skipped)`）；唯一一行 `FAIL selftest ...` 是软浮点比较器自检（随后打印 `self check: comparator rejects a wrong answer (ok)`）。
- **无关改动**：工作区里 11 个已修改测试文件与各未跟踪构建目录均为既有 WIP，本批未暂存、未修改。
