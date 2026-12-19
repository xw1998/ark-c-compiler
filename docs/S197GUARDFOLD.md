# S197：守卫折叠——守卫区间等值比较裁剪（`-fopt-guardfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S196 `-fopt-microfold` 之后，95 TU 代码字节为 **13,708 B**（5,533 指令 /
235,017 文本字节；armcc `-O2` 基线 13,920 B，已低于 armcc 212 B）。本批按用户
指示：**继续推进，下一批再找新的通道，从 13,708 B 继续往下压**。与 S188–S196
既有规则不同，本批寻找一个此前未用的通道——**守卫区间等值比较裁剪**
（range-guarded equality pruning），实现为一个新的 TU 级文本层 pass
`ark_guardfold_text`（中文名「守卫折叠」），在 `codegen_arm` 文本链末尾、
`ark_microfold_text` 之后单点调用，统一由旗标 `-fopt-guardfold` 打开。

### 1.0 动机（S196 ON 95 TU 实测）

S196 之后剩余的最大单点文本浪费在 `stm32f4xx_hal_dma_ex.c` 的
`HAL_DMAEx_MultiBufferStart_IT`（1,916 B / 873 指令）：5 条
`__HAL_DMA_CLEAR_FLAG(hdma, __HAL_DMA_GET_*_FLAG_INDEX(hdma))` 宏各展开成一棵
16 路比较树，共 20 个叶子。每个叶子先由外层无符号二分守卫
（`CMP r4, .Llit; BLS/BHI`）把 stream 地址 `r4` 限制到一个区间（例如
`r4 >= 0x40026459`），随后却仍对 3 个基址组各做一条 **4 候选相等链**：

```
    SUBS r7, r4, r9        ; r7 = r4 - 0x40026010
    BEQ .Lcf_..._112
    CMP r7, r10            ; r10 = 1024
    BEQ .Lcf_..._112
    CMP r7, #96
    BEQ .Lcf_..._112
    CMP r7, r11            ; r11 = 1120
    BNE .L_..._20
```

此时 `r7 >= 0x449`，`r7 == 0` / `r7 == 1024` / `r7 == 96` 在该叶子区间内已被守卫
排除，永远不会命中；`CBZ r7, .Lcf_...`（候选基址偏移 `+0`）同样不可能命中。
S188–S196 没有区间（bounds）数据流，这些死比较/死分支从未被删掉。

本 pass 沿 CFG 做**前向 must 常量 + 无符号区间（守卫）数据流 + 仿射跟踪**
（`rD = rRoot + delta`），对 BEQ / CBZ 判定「等值不可能成立」后删除死分支
（及其已死的纯 `CMP`），单轮完成。95 TU 上只有 `stm32f4xx_hal_dma_ex.c`
命中，其余 94 单元逐字节不变。

### 1.1 公共分析模型

- **函数边界与语法项**：复用 S195 `tf_*` 框架（`tf_parse_func` →
  `TfItems`；`TfAn` 的 blocks / labmap / succ）。未知助记符、畸形 IT 块 → 该函数
  原样不改。`ITBLOCK` 是不透明项：转移时清空全部状态、不剪枝。
- **基本块与 CFG**：沿用 `tf_an_build`。块内只含指令项；分支目标标签映射到块。
  条件分支与 `CBZ/CBNZ` 的每条后继边按「taken（命中目标标签）/ fallthrough
  （直落下一块）」区分。
- **状态域（每基本块入口/出口）**：
  - `const[16]`：寄存器→32 位 must 常量；
  - `bounds[16]`：寄存器→无符号整数区间 `[lo, hi]`（`lo <= hi`）；
  - `aff[16]`：寄存器→`(root, delta)`，表示该寄存器当前值 = `root + delta`
    （`delta` 为有符号整数，`root` 为未被改写的寄存器）；
  - `flags`：最近一次写标志指令的可用信息，`none` / `('cmp', reg, K)`（`CMP
    reg, K`，K 为 must 常量）/ `('zero', reg)`（SUBS/ADDS/MOVS/ANDS/… 以结果
    寄存器为 0 判定 Z）。
- **入口状态**：入口块 IN 为空状态（无任何事实）；未可达块不参与剪枝。
- **转移函数**（逐指令；写寄存器 `kwrite(r)` 清除 `r` 的 const/bounds/aff 并
  删掉 `root == r` 的仿射条目）：
  - `CMP rX, <const>`（`<const>` 为 `#imm` 或状态中的 must 常量寄存器）→
    `flags = ('cmp', rX, K)`；`CMP` 非常量、`CMN/TST/TEQ` → `flags = none`；
  - 条件分支 / `B/BX/CBZ/CBNZ` / `PUSH` / 存储类（`STR/STRB/STRH/STRD/STMDB/
    STMIA`）/ `DSB/ISB/DMB/NOP/SEV/WFE/WFI/YIELD/CPSID/CPSIE`：状态不变；
  - `BL/BLX`：杀 `r0-r3,r12,lr` 与 `flags`；
  - `POP/LDMIA`：杀死操作数中列出的 `r0..r12` 寄存器（不动 flags）；
  - `LDR rD, .Llit_*`：若该标签为全 TU `.word <常量>` 池项 → `const[rD]=v`、
    `bounds[rD]=[v,v]`；其他 `LDR*`（含 `LDRD`）→ `kwrite` 目的寄存器；
  - `MOV/MOVS/MOVW rD, #imm` 或常量寄存器 → 置常量并令 `bounds=[v,v]`；
    `MOV/MOVS rD, rS` 且 rS 有仿射 → 复制 `(root,delta)` 与 bounds；否则
    `kwrite(rD)`；`MOVS` 另置 `flags = ('zero', rD)`；
  - `ADD/ADDS/ADDW/SUB/SUBS/SUBW rD, rA, <const>`（三操作数，`<const>` 为
    `#imm` 或 must 常量寄存器）：若 `rA` 为常量 → 常量折叠；否则
    `aff[rD] = (root, delta ± k)`（`rA` 已有仿射则继承其 root/delta），并按
    root 的 bounds 平移得 `bounds[rD]`（仅在不发生 32 位回绕时）；`ADDS/SUBS`
    置 `flags = ('zero', rD)`；
  - 逻辑/移位/乘法/扩展类（`AND/ANDS/ORR/ORRS/BIC/BICS/EOR/EORS/LSL/LSLS/
    LSR/LSRS/ASR/ASRS/ROR/RORS/MUL/MULS/UDIV/RSB/SBC/ADC/NEG/NEGS/MVN/MVNS/
    UXTB/UXTH/SXTB/SXTH/UBFX/SBFX/REV/REV16/REVSH/SXTAH/UXTAH/MOVT`）→
    `kwrite` 目的寄存器；带 S 后缀者置 `flags = ('zero', rD)`；
  - 其他未知指令 → `kwrite` 第一寄存器操作数，`flags = none`。
- **边约束**：若块尾是条件分支且 `flags` 为 `('cmp', reg, K)` 或 `('zero',
  reg)`，对 taken / fallthrough 两条边分别按分支条件收紧 `bounds[reg]`：
  - `BEQ` taken / `BNE` 不取 → 收紧到 `[K, K]`（K 为等值目标值，`zero` 时 K=0）；
  - `BLS` taken → `hi=min(hi,K)`，不取 → `lo=max(lo,K+1)`；
  - `BHI` taken → `lo=max(lo,K+1)`，不取 → `hi=min(hi,K)`；
  - `BCS/BHS` taken → `lo=max(lo,K)`，不取 → `hi=min(hi,K-1)`；
  - `BCC/BLO` taken → `hi=min(hi,K-1)`，不取 → `lo=max(lo,K)`；
  - 结果为空区间时丢弃该寄存器 bounds（不传播不可达性）；有符号条件
    `BGE/BLT/BGT/BLE` 及条件为 `none` 时保守不加约束；`CBZ/CBNZ` 边不加约束。
- **汇合（块入口）**：常量两侧相等才保留；仿射两侧完全相同才保留（常量寄存
  器不保留仿射）；bounds 取交集（`max(lo)` / `min(hi)`，空则丢弃）；`flags` 两侧
  完全相同才保留。工作队列迭代到不动点（首次到达的块直接取边状态）。
- **等值可能性判定** `eq_possible(state, reg, target)`：
  1. `reg` 有 must 常量 → 常量是否等于 `target`；
  2. `reg` 有 bounds 且 `target ∉ [lo,hi]` → 不可能；
  3. `reg` 有仿射 `(root, delta)`：若 `root` 有常量 → 检查
     `root + delta ≡ target (mod 2^32)`；若 `root` 有 bounds → 令
     `cand = (target − delta) mod 2^32`，`cand ∉ [lo,hi]` 则不可能；
  4. 否则可能（不剪）。

### 1.2 规则（单一规则族：守卫区间等值比较裁剪）

对每个可达基本块按块内顺序重放状态；在分支指令处：

1. **BEQ-死**：块尾 `BEQ .L` 且当前等值目标不可能成立（`flags = ('cmp', r,
   K)` → `eq_possible(r, K)` 为假；`flags = ('zero', r)` → `eq_possible(r, 0)`
   为假），且直落后继块存在且其首条指令是写标志指令（`CMP/CMN/TST/TEQ` 或带
   S 后缀的标志写指令）或无条件转移（`B/BX/BL/BLX` 或带 `pc` 的 `POP`）：
   - 删除该 `BEQ` 行；
   - 若当前 `flags` 来自**同一基本块内最近的写标志指令**且该指令恰为纯比较
     `CMP`（不产生寄存器结果），并且上一条安全检查成立（标志在其后不会再被
     读取），同时删除该 `CMP` 行；若标志来源是 `SUBS` 等写寄存器的指令则只删
     `BEQ`、保留该指令。
2. **CBZ-死**：块尾 `CBZ rD, .L` 且 `eq_possible(rD, 0)` 为假，且直落后继块满足
   同上「写标志/无条件转移」安全检查：删除该 `CBZ` 行。

**安全边界**：只在 `flags` 可被完整跟踪时才判定；`eq_possible` 只在有实据
（常量 / 区间 / 与区间根的仿射差）时返回假；删除 `CMP` 必须以「后继直落块首条
指令写标志或无条件转移」为守卫，确保标志死后再删；不删除任何标签/伪指令行；
不新增行；未命中行逐字节保留；函数集合与标签集合不变。

**与 S188–S196 不重复**：既有 pass 使用常量传播（S195 `const0`/`deadblk` 等）、
局部模式匹配（S196 的 5 条规则、S194 的 RLE/POOL/TM）与表达式/候选集变换
（S187 cmphoist、S173 cmpbase）；本规则首次引入**无符号区间（守卫）前向数据流
+ 仿射根值反解**，以「区间排除等值目标」为唯一判定依据。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S196 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold -fopt-microfold`）为 **OFF 臂**（5,533 指令 /
13,708 代码字节 / 235,017 文本字符）；**ON 臂** = OFF 臂 +
`-fopt-guardfold`。主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的 LE u32
`code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何单元代码字节不得增长；**函数集合不变**（不删除、不新增、不改名
   函数）；**既有标签集合不变**（不改名/不删除/不新增任何标签）；ON 指令数不得多于
   OFF。预注册预期 95 TU 代码字节 13,708 → 约 **13,324 B**（原型文本层实测净省
   **384 B**，2.801%），指令 5,533 → 约 **5,336**（−197），文本字符数
   235,017 → 约 **231,057**（−3,960）；13,324 / 13,920 = **0.95718×**
   （RATIO 9572），**低于 armcc 13,920 B 596 B**（继续低于 armcc，如实记录）。
   若实测 <200 B 如实记录未达门槛、不放松判据凑数；若实测与预注册原型有差异，
   按实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-guardfold` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S196 ON 臂（5,533 / 13,708 / 235,017）逐单元
   逐字节相同；不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.2 的删行（`BEQ`、`CBZ`、
   `CMP` 行删除），不新增/改写任何行，不删除或改名任何标签、伪指令或函数；未命中
   行逐字节保留。
4. **语义**：可执行夹具覆盖正例与关键负例（两臂返回值、512 字节 SRAM 快照、sp
   一致；ON 代码不增长；95 TU 全部编译通过）：
   - 正例：运行期地址被无符号范围守卫限定后，其内不可能命中的等值比较分支
     （`BEQ`/`CBZ`）被删除，`CMP` 与 `BEQ` 成对删除；
   - 负例：守卫区间覆盖的比较不删除；缺少范围守卫（无 bounds）的比较不删除；
     有符号守卫（`BGE/BLT/BGT/BLE`）保守不剪；`IT` 块内不剪；标志在直落块
     首条指令被读取（非写标志/非无条件转移）时不删 `CMP`。
   （受自然 C 生成形态限制无法构造的夹具按 S194/S195 惯例显式 skip 并如实记录。）
5. **裁剪**：`-DARKCC_FEATURE_OPT_GUARDFOLD=0` 时 `-fopt-guardfold` 按名拒绝
   （`C3900U`），`-fno-opt-guardfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S196 ON 95 TU 产物文本 + 原型文本改写后重新汇编）

原型（`guardprune.py` + `drv197.py`）按 §1.1/§1.2 在 95 TU S196 ON 文本上运行，
以完整 S197 汇编旗标重新汇编并读 `ARKOBJ2` `code_len`；95/95 汇编成功，0 失败。
基线重新汇编总和精确等于 **13,708 B**（与 S196 逐字节一致）：

| 规则 | 命中次数 | 删除指令数 | 名义字节 | 说明 |
|---|---:|---:|---:|---|
| BEQ-死（成对删 CMP+BEQ） | 79 | 158 | 158 | 全部在 `stm32f4xx_hal_dma_ex.c` 的 20 个叶子比较链 |
| BEQ-死（`SUBS;BEQ` 仅删 BEQ） | 28 | 28 | 28 | 同上 |
| CBZ-死（删 CBZ） | 11 | 11 | 11 | 同上 |
| **合计（原型重新汇编实测）** | **118 处** | **197** | **−384 B（13,708→13,324）** | 1 单元下降、94 不变、0 增长 |

- 被删的 197 条指令（含 79 条双高寄存器 `CMP r7, r10`，Thumb-1 的 `CMP Rn,
  Rm` 为 16 位；`BEQ`/`CBZ` 为 16 位）按 2 B/条名义计 394 B；重新汇编实测净省
  **384 B**（差 10 B 来自删除后 `.align`/常量池布局的回填），最终以 95 TU 重新
  汇编的代码字节 13,708 → 13,324（−384 B）为准。
- 指令与文本：`-S` 文本指令数 5,533 → **5,335**（−198）；文本字符数
  235,017 → **231,033**（−3,984）；无单元增长。
- 逐单元代码字节（OFF→ON，1 个下降、94 个不变、0 个增长）：
  `stm32f4xx_hal_dma_ex.c` 2,188→1,804（−384）；其余 94 单元逐字节不变。
- 预注册预期 95 TU 代码字节 13,708 → 约 **13,324 B**：−384 B（−2.801%）≥ 200 B
  门槛（余量 184 B）；13,324 / 13,920 = **0.95718×**（RATIO 9572），**低于 armcc
  596 B**（读数后如实回填，不夸大）。
- 已评估风险与保守面：未知助记符/畸形 IT → `tf_parse_func` 直接跳过；`ITBLOCK`
  清空全部状态；`BL/BLX` 杀 caller-saved 与 flags；有符号条件不剪；`flags` 为
  `none` 不剪；删 `CMP` 以直落块首条指令写标志/无条件转移为守卫；`bounds` 只在
  不 32 位回绕时从仿射根平移；区间为空时丢弃而不是传播不可达。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 复用 S195/S196 `tf_*` 文本层框架与
`mf_func_starts` / `tf_apply_edits` / `df_lines_*`：

- 将 `#if ARKCC_FEATURE_OPT_THINFOLD || ARKCC_FEATURE_OPT_MICROFOLD` 公共框架区
  的守卫扩展为 `|| ARKCC_FEATURE_OPT_GUARDFOLD`；`ark_thinfold_text` 与
  `ark_microfold_text` 及其调用点仍各自由对应宏守卫。
- 新增 `#if ARKCC_FEATURE_OPT_GUARDFOLD` 段：`ark_guardfold_text(AsmBuffer *b)`
  与 `gf_*` 辅助（`GfState` 状态结构、`gf_transfer`、`gf_join`、`gf_edge_constrain`、
  `gf_eq_possible`、全 TU `.Llit` 常量池表 `GfPool`、按 `TfAn` 的块/后继做前向
  数据流与剪枝扫描、以 `dead[]` 删行）。在 `codegen_arm` 文本链末尾、
  `ark_microfold_text` 调用之后单点调用（仅 `g_config.enable_opt_guardfold &&
  buf.len > 0`）；前向声明同 S196。
- 配置接线（照 S196 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_GUARDFOLD`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 或 `!ARKCC_FEATURE_OPT_DEEPFOLD` 时为 0，其余为 1）；
  `include/config.h` 新增 `enable_opt_guardfold`（默认 0）；`src/config.c` 默认关、
  解析 `-fopt-guardfold`/`-fno-opt-guardfold`/`guardfold`、日志打印；`src/main.c`
  裁剪（`!ARKCC_FEATURE_OPT_GUARDFOLD`）时按名拒绝 `-fopt-guardfold` 并报
  `C3900U`，`-fno-opt-guardfold` 仍接受；`Makefile` 新增 `test-guardfold` 目标
  调用 `tests/run_guardfold_tests.py` 并入 `test` 列表。
- 测试 `tests/run_guardfold_tests.py`：仿 `run_microfold_tests.py`——OFF IS OFF
  95 单元 pin（5,533 / 13,708 / 235,017）、ON 总 pin（5,335 / 13,324 / 231,033）、
  200 B 门槛与 armcc 比值断言、逐单元代码 pin 与无增长、函数/标签集合不变、
  行级形态分类（仅 del:BEQ / del:CBZ / del:CMP）、正负例 unicorn 夹具执行、
  裁剪构建 `C3900U` 与无旗标一致。
- 汇编器侧：本批无汇编器改动；规则只删除既有指令行。

## 5. 实测结果（实现后回填，不改 §2 判据）

本批 C 实现（`ark_guardfold_text`，`src/backend/arm/backend_arm.c`）在 95 TU 上按 §2 冻结口径实测，读数如下（OFF 臂 = S196 ON 完整旗标；`-c` 功能对象 `ARKOBJ2` `code_len`）：

- **三臂合计（指令 / 代码字节 / 文本字符）**：
  - OFF：**5,533 / 13,708 / 235,017**（与 S196 pin 逐字节一致）
  - `-fno-opt-guardfold`：与 OFF **逐单元逐字节相同**（OFF IS OFF 通过）
  - ON（`+ -fopt-guardfold`）：**5,335 / 13,324 / 231,033**
- **收益**：代码字节 **−384 B（−2.801%）**，≥ 200 B 门槛（余量 **184 B**）；指令 5,533 → 5,335（**−198**）；文本字符 −3,984。13,324 / 13,920 = **0.95718×**（RATIO 9572），**低于 armcc 13,920 B 596 B**。
- **与预注册的差异（按 §2 如实说明）**：预注册 §2 基于原型写约 **5,336 指令 / 231,057 字符**；C 实现初测为 5,336 / 231,056（原型多输出一个末尾空行，C 文本层直接删行不补行，删除行集合与内容一致：107 BEQ / 79 CMP / 11 CBZ）。随后 **S198 精确标志模型修正**（16 位缩写 `ADD/SUB/MOV` 等实际写标志；`gf_addsub_sform`/`gf_insn_kills_flags`）使 guardfold 多剪 1 条死 BEQ，实测收敛为 **5,335 / 13,324 / 231,033**（指令 −1、文本 −23 字符，代码字节不变 13,324 B），形态变为 **108 BEQ + 79 CMP + 11 CBZ = 198 行**；`tests/run_guardfold_tests.py` 与本节按修正后 pin 回填。
- **逐单元**：仅 `stm32f4xx_hal_dma_ex.c` 变化，代码 **2,188 → 1,804 B（−384）**，文本 **46,984 → 43,000 字符**（off sha256 `6ddb362e1850074b7448c6d99706874fbf2f77dd582206821ac2c6ddaa3a080c`，on sha256 `7b81778b78d4860e69b1e3ab805d27a62ef068448c05cb4ddab045b1db8ec76c`）；其余 94 单元 `-c` 代码与 `-S` 文本逐字节不变；无单元增长。
- **形态（行级序列比对）**：仅删行 **108 BEQ + 79 CMP + 11 CBZ = 198 行**，无增行、无改写；标签/伪指令/函数行全部保留；函数集合与标签集合不变；无单元指令数增长。
- **规则命中分布**：成对删 `CMP+BEQ` 79 处（158 行）、`SUBS;BEQ` 仅删 BEQ 28 处（28 行）、删 `CBZ` 11 处（11 行），共 118 处，与 §3 原型量化表一致；全部位于 `stm32f4xx_hal_dma_ex.c` 的 20 个叶子比较链。
- **测试 `tests/run_guardfold_tests.py`**：全部检查通过（`all checks passed (2 skipped)`）：
  - 正例夹具：`BEQ_POS_FIXTURE` 删除 8 条越界 BEQ（及 6 条纯 CMP），保留区间内 BEQ，代码 352 → 324 B，两臂返回值 40、512 B SRAM 快照与 sp 一致；`CBZ_POS_FIXTURE` 删除 1 条死 CBZ，代码 184 → 184 B，两臂返回值 0、快照与 sp 一致；
  - 负例夹具：`RANGE_NEG_FIXTURE`（守卫区间覆盖全部比较值）文本不变；`NOGUARD_NEG_FIXTURE`（无范围守卫）逐字节相同；`SIGNED_NEG_FIXTURE`（有符号 `BLE` 守卫）逐字节相同；三者两臂运行结果一致；
  - 裁剪构建：`-DARKCC_FEATURE_OPT_GUARDFOLD=0` 时 `-fopt-guardfold` 报 `C3900U` 按名拒绝，`-fno-opt-guardfold` 仍接受，无旗标产物文本与对象与全量构建一致；
  - 显式 skip（2 项，受自然 C 生成形态限制）：`IT` 块内不剪（语料中 ITE 仅 `stm32f4xx_ll_utils.c` 且无守卫命中、整单元不变）、直落块首条读标志不删 `CMP`（自然 C 条件分支前总有 `CMP`，该安全守卫由语料全部 197 处删除路径覆盖）。

## 6. 门禁与回归（实现后回填）

- **构建**：`arkcc.exe` 全量构建 `BUILD_EXIT=0`，新增 `ARKCC_FEATURE_OPT_GUARDFOLD` 段（`src/backend/arm/backend_arm.c`）**0 新警告**；`-DARKCC_FEATURE_OPT_GUARDFOLD=0` 裁剪构建通过，`-fopt-guardfold` 按名报 `C3900U`，`-fno-opt-guardfold` 仍被接受，无旗标时文本与对象和全量构建一致。
- **单测**：`tests/run_guardfold_tests.py` 全部检查通过（`all checks passed (2 skipped)`，`EXIT=0`）；已并入 `Makefile` 的 `test` 列表（`test-guardfold`，位于 `test-microfold` 之后）。
- **测试修正（实现未变、pin 未变）**：
  1. `shape_of` 由「行多重集差」改为「逐行序列比对」（`difflib.SequenceMatcher`），因为多重集会把重复出现的指令行（如多条 `CMP r7, r10`）在全文里相消，导致语料统计只数出 53 BEQ / 3 CMP / 11 CBZ；序列比对按位置统计，实测 **108 BEQ / 79 CMP / 11 CBZ**（S198 修正后），与 pin 一致，并保持「只许删行、不许增行/改写、只许 BEQ/CBZ/纯 CMP」的形态校验。
  2. `BEQ_POS_FIXTURE` 断言按实际汇编形态更正：`if (v > bound) r = GETFLAG(v); else r = GETFLAG(v);` 的两个分支在未合并时各展开一份 12 路等值链，ON 臂共删 **8 条 BEQ + 6 条 CMP**（代码 352 → 324 B），保留区间内 BEQ，两臂返回值 40、512 B 快照与 sp 一致。
- **全量 `make test`**：`MAKE_EXIT=0`，`test` 列表全部通过（当时共 128 个 Python 测试脚本；S198 加入 `test-guardarm` 后为 129 个；`run_guardfold_tests.py` 在末尾，`all checks passed (2 skipped)`），无失败；唯一一行 `FAIL selftest ...` 是软浮点比较器自检（用于确认比较器能拒绝错误答案，随后打印 `self check: comparator rejects a wrong answer (ok)`）。
- **无关改动**：工作区里 11 个已修改测试文件与各未跟踪构建目录均为既有 WIP，本批未暂存、未修改。
