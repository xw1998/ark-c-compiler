# S196：微折叠——RMW 链合并、支配冗余装载消除、直落分支消除、条件分支取反与常量池装载（`-fopt-microfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S195 `-fopt-thinfold` 之后，95 TU 代码字节为 **13,912 B**（5,613 指令 / 236,712 文本
字节；armcc `-O2` 基线 13,920 B，首次低于 armcc 8 B）。本批按用户指示：**继续推进，
下一批再找新的通道，从 13,912 B 继续往下压**。本批寻找与 S195 14 条规则不同的 5 条
文本层通道，组合为一个新的 TU 级文本层 pass `ark_microfold_text`（中文名「微折叠」），
在 `codegen_arm` 文本链末尾、`ark_thinfold_text` 之后单点调用，统一由旗标
`-fopt-microfold` 打开。

与 S195 的函数内固定点不同，本 pass 为 **TU 级固定相序单轮 pass**，按固定顺序执行
5 条规则，每条规则（`movwpool` 除外）在一轮内扫描全 TU、命中即收集编辑、在该相结束
时统一应用，然后进入下一相；`movwpool` 在其相内循环扫描直至无候选（每命中一次立即
重算布局）。各相在开始时对当前整 TU 文本做一次布局（`df_layout_text`，记录每行字节
宽度与当前地址），供需要地址/距离判定的规则使用。

固定相序：
**rmwchain → domldr → bnext → condinv → movwpool**。

### 1.0 公共分析模型

- **函数边界**：整 TU 文本按「去空白后以 `:` 结尾且不以 `.` 开头的行」（函数头标签）
  切分函数体；函数体从函数头行到下一函数头行之前；函数外的文本逐字节保留。
- **语法项与 CFG**：复用 S195 `tf_*` 框架（`tf_parse_func` → `TfItem` / `blocks`、
  `succ/nsucc`、`pout`、`u/d` 位图）。遇到未知助记符或畸形 IT 块 → 该函数原样不改。
  指令行解析只看受支持集合；`ITBLOCK` 作为不透明项。
- **布局**：`df_layout_text` 对整 TU 文本规划每行字节宽度（与 `cmpcbz` 同源）；
  删除行在拼接后的文本中已不存在；本 pass 需要地址时以当前文本重新做布局。
- **编辑**：规则要么删除行，要么等行改写为一条新行（宽度由新行形态确定）；
  未命中行逐字节保留；不新增任何标签；函数集合不变。

### 1.1 五条规则

1. **rmwchain 读改存链合并**：同一基本块内连续出现 ≥2 个「读改存单元」：
   `LDR rA, [base, (#0)]` + `OP rC, rA, #imm`（`OP ∈ {ORR,BIC,AND,EOR}`）+
   `STR rC, [base, (#0)]`；要求偏移为 0（省略或显式 `#0`）、`base` 为低寄存器且
   `base != rA`、`base != rC`、各单元 `base/off/ld(rA)/op(rC)` 完全相同；允许单元之间
   的透明标签（经 CFG 基本块收集，标签不切块）。设链长 k≥2：
   - **模式 B**（rA 链死亡且可合成单条指令）：最后一个单元 `STR` 的 `pout` 不含 rA；
     所有单元 `OP ∈ {ORR,BIC,AND}`；按顺序合成为 `(P,Q)`：
     `ORR #im → (P2=all, Q2=im)`、`BIC #im → (~im, 0)`、`AND #im → (im, 0)`，
     `P=P&P2`、`Q=(Q&P2)|Q2`；合成结果非 `NOOP`（`P==all、Q==0`）、可由 Thumb
     改值立即数编码（`thumb_imm_ok`：循环右移偶数 2 位得 ≤255）、且 `rC != base`、
     `rC != rA`。命中后：首个单元改写为
     `LDR rC, [base]` + `OPx rC, rC, #immx` + `STR rC, [base]`，删除其余单元
     的 3(k−1) 行。
   - **模式 A**（否则）：单元 0..k−2 的 `OP` 改写为 `OP rA, rA, #imm`，保留最后
     一个 `OP`；删除单元 0..k−2 的 `STR` 与单元 1..k−1 的 `LDR`。
   `OPx/immx`：`P==all → ORR Q`（需 `thumb_imm_ok(Q)`）；`Q==0 → AND P` 或
   `BIC ~P` 取先可编码者；`(P|Q)==all 且 thumb_imm_ok(Q) → ORR Q`；其余不合成。
2. **domldr 支配冗余装载消除**：对每个函数按 CFG 做「must-available」前向数据流。
   状态为寄存器 → 基址寄存器，表示该寄存器当前持有 `[base+0]` 字装载的值；仅统计
   入口块可达的基本块；入口 IN 为空。块内转移逐项执行：
   - `BL/BLX`、`ITBLOCK`、所有存储类 `STR/STRB/STRH/STRD/STM/STMDB/STMFD/STMEA`
     以及任何未知指令 → 清空全部事实（别名安全，任何存储可能改写所装载的字）；
   - `B/B<cond>/BX/CBZ/CBNZ/CMP/CMN/TST/TEQ/DSB/ISB/DMB/NOP/SEV/WFE/WFI/YIELD/
     CPSID/CPSIE` → 事实不变；
   - `PUSH` → 仅丢弃 base 为 sp 的事实（其他保留）；
   - `POP` → 丢弃 base 为 sp 的事实，并杀死被弹寄存器自身作为 key 以及作为 base
     的事实；
   - `LDR rd, [rb(,#0)]`（字、偏移 0）：若 `rd != rb` 且当前 `fact[rd]==rb` →
     命中（删除该行，仅在最终统计/删除时记录）；随后先杀死 `rd` 自身及 `rd` 为
     base 的旧事实，再置 `fact[rd]=rb`（`rd==rb` 时只杀不设）；
   - 其他访存（非字 LDR 或带索引/非零偏移等复合地址）→ 只杀目的寄存器自身及其
     作为 base 的事实；
   - 写目的寄存器的纯写/运算指令（`MOV/MOVS/MOVW/MOVT/MOVEQ/MOVNE/MVN/MVNS/UXTB/
     UXTH/SXTB/SXTH/LSL/LSR/ASR/LSLS/LSRS/ASRS/AND/ORR/BIC/EOR/ANDS/ORRS/BICS/
     EORS/ADD/SUB/ADDS/SUBS/MUL/MULS/UDIV/UBFX`；目的为 sp 时清空全部）→ 杀
     目的寄存器自身及其作为 base 的事实；
   - 其他 → 清空全部。
   数据流：块间以「两边都有的相同事实」取交集合并；迭代到不动点；命中判定只在可达
   且 IN/OUT 已求出的块上重放（计数/记录用）时进行；按块内顺序删除所有命中 LDR 行。
3. **bnext 直落分支消除**：对 `B .Ltarget` 行：向后跳过空行、标签行与
   `.loc/.cfi/.size/.type` 伪指令后，若 `target` 恰好属于被跳过的标签集合且之后确有
   一条真实指令行（非 `.` 开头、非标签），则删除该 `B` 行（实际 4 B）。
4. **condinv 条件分支取反直落**：对 `B<cond> T` 行（`cond ∈ BEQ/BNE/BCS/BCC/BMI/
   BPL/BVS/BVC/BHI/BLS/BGE/BLT/BGT/BLE/BHS/BLO`；前一行不以 `IT` 开头）：跳过空行/
   标签/伪指令到达下一条真实指令 `j` 行，要求 `j` 行恰为 `B U`；`B` 之后跳过空行/
   标签/伪指令，要求 `T` 在其标签集合中（即 `T` 就在 `j` 之后的标签中）且 `U` 在
   全 TU 标签表中；按该相开始时的布局：`wB` 为 `j` 行当前宽度（缺省 2），
   `unew = addr(U) − (wB if 行号(U) > j else 0)`，`delta = unew − (addr(i) + 4)`，
   要求 `-256 <= delta <= 254` 且 `delta` 为偶数；命中后第 i 行改写为
   `B<!cond> U`（条件取反表 BEQ↔BNE、BCS↔BCC、BMI↔BPL、BVS↔BVC、BHI↔BLS、
   BGE↔BLT、BGT↔BLE、BHS↔BLO），删除第 j 行。
5. **movwpool 常量池装载**：扫描全 TU 所有 `.L...:` 标签行 i 且下一行为
   `.word <const>`（`int(x,0) & 0xffffffff`）构造常量池表；标签前一行的去空白文本为
   `.arkdataw` → marker=1，以 `.arkdatasymw` 开头 → marker=2，否则为 0。再扫描
   `MOVW rD,#lo` 或 `MOVS rD,#lo`（仅 MOVS 需 `0 <= lo <= 255`；lo/hi 为十进制
   0..65535；rD 为低寄存器 r0..r7）紧跟 `MOVT rD,#hi`：宽度检查（MOVW/MOVT 需
   w1=w2=4；MOVS/MOVT 需 w1=2、w2=4）；若 i−1 行以 `.arkdatasym` 开头则跳过；若
   i−1 行去空白文本为 `.arkdata` 则 marked=True（否则 False）；合成
   `v2 = (lo & 0xffff) | ((hi & 0xffff) << 16)`；在池表中选值等于 `v2` 且
   （marked 时 marker==1 / 非 marked 时 marker==0）的项；按当前布局计算
   `ia = addr(i)`、`wa = addr(pool 标签)`，要求 `wa > ia`、`off = wa − ((ia+4)&~3)`
   满足 `0 <= off <= 1020` 且 `off % 4 == 0`；命中后 `MOVW/MOVS` 行改写为
   `LDR rD, <pool_label>`（2 B），删除 `MOVT` 行；若 marked 同时删除 i−1 行的
   `.arkdata` 行。每命中一次立即应用并重新布局，再从头扫描，直至无候选。

所有 5 条规则默认关（opt-in）；未命中行逐字节保留；不新增任何标签；函数集合不变。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S195 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold`）为 **OFF 臂**（5,613 指令 / 13,912 代码字节 /
236,712 文本字符）；**ON 臂** = OFF 臂 + `-fopt-microfold`。主口径为 `-c` 功能对象
`ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何单元代码字节不得增长；**函数集合不变**（不删除、不新增、不改名
   函数）；**既有标签集合不变**（不改名/不删除/不新增任何标签）；ON 指令数不得多于
   OFF。预注册预期 95 TU 代码字节 13,912 → 约 **13,708 B**（原型文本层实测净省
   **204 B**，1.466%），指令 5,613 → 约 **5,533**（−80），文本字符数
   236,712 → 约 **235,017**（−1,695）；13,708 / 13,920 = **0.98477×**，**低于
   armcc 13,920 B 212 B**（继续低于 armcc，如实记录）。若实测 <200 B 如实记录未达
   门槛、不放松判据凑数；若实测与预注册原型有差异，按实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-microfold` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S195 ON 臂（5,613 / 13,912 / 236,712）逐单元逐字节
   相同；不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.1 中 5 类改写，未命中行逐字节
   保留；不新增标签、不删除或改名既有标签；函数集合不变；除上述规则的删行/改写/
   删 `.arkdata` 行外不得改动任何行。
4. **语义**：可执行夹具覆盖各规则正例与关键负例（两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - rmwchain 正例：模式 B（rA 死）多条 RMW 合并为单条 `LDR/OP/STR`；模式 A（rA
     活）合并为对 rA 的连续 `OP` 并删重载/中间存储；负例：不同 base/imm 链、rC 与
     base 或 rA 相同、不可编码立即数；
   - domldr 正例：支配位置的 `[rb,#0]` 重复装载删除；负例：中间有存储/`BL`/IT 块
     清空事实时不删除、`PUSH/POP` 保留非 sp 事实但不误删被弹寄存器、`rd==rb`；
   - bnext 正例：`B .L` 后紧跟目标标签的直落分支删除；负例：目标在标签之后有其它
     指令、不是直落；
   - condinv 正例：`B<cond> T` + `T:` + `B U` 模式改写为 `B<!cond> U` 并删 `B`；
     负例：距离超出 [-256,254]、奇数、`IT` 保护行、目标不在全 TU 标签表；
   - movwpool 正例：`MOVW/MOVT` 重建池中已有常量改写为 `LDR rD, .Lpool` 并删
     `MOVT`（marked 时另删 `.arkdata`）；负例：值不匹配、池距离越界/非 4 对齐、
     marker 与 marked 不匹配、`.arkdatasym` 前一行跳过、池在前方。
   （受自然 C 生成形态限制无法构造的夹具按 S194/S195 惯例显式 skip 并如实记录。）
5. **裁剪**：`-DARKCC_FEATURE_OPT_MICROFOLD=0` 时 `-fopt-microfold` 按名拒绝
   （`C3900U`），`-fno-opt-microfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S195 ON 95 TU 产物文本 + 5 条规则原型文本改写后重新汇编）

原型（`proto196_A.py`）已按 §1 的 5 条规则在 95 TU S195 ON 文本上运行，以完整 S195
汇编旗标重新汇编并读 `ARKOBJ2` `code_len`；95/95 汇编成功，0 失败。基线重新汇编
总和精确等于 **13,912 B**（与 S195 逐字节一致）：

| 规则 | 命中次数 | 静态估算字节 | 说明 |
|---|---:|---:|---|
| rmwchain 读改存链合并 | 18 链（B 8 / A 10） | 148 | 链重载/中间存储消除 |
| domldr 支配冗余装载消除 | 4 | 14 | 全部整字偏移 0 装载 |
| bnext 直落分支消除 | 2 | 8 | `hal.c` / `hal_dma.c` |
| condinv 条件分支取反直落 | 4 | 8 | 全在 `stm32f4xx_hal_rcc.c` |
| movwpool 常量池装载 | 8 | 34 | 池内重复 32 位常量 |
| **合计（原型重新汇编实测）** | **36 处** | **−204 B（13,912→13,708）** | 11 单元下降、84 不变、0 增长 |

- 静态估算字节之和（212 B）≠ 实际重新汇编净省（204 B）：因 `-fopt-branch` 计划在
  各相位联动重新分配分支宽度，最终口径以 95 TU 重新汇编的总字节 13,912 → 13,708
  （−204 B）为准。
- 指令与文本：按既有 `is_insn` 口径，指令 5,613 → **5,533**（−80）；`-S` 文本字符数
  236,712 → **235,017**（−1,695）；无单元增长。
- 逐单元代码字节（OFF→ON，11 个下降、84 个不变、0 个增长）：
  `gpio.c` 80→72（−8）、`stm32f4xx_hal.c` 556→536（−20）、
  `stm32f4xx_hal_dma.c` 1,924→1,920（−4）、`stm32f4xx_hal_dma_ex.c` 2,200→2,188
  （−12）、`stm32f4xx_hal_flash.c` 888→844（−44）、`stm32f4xx_hal_flash_ex.c`
  1,040→1,012（−28）、`stm32f4xx_hal_pwr.c` 416→408（−8）、
  `stm32f4xx_hal_rcc.c` 1,940→1,892（−48）、`stm32f4xx_hal_rcc_ex.c` 968→952
  （−16）、`stm32f4xx_ll_utils.c` 780→776（−4）、`system_stm32f4xx.c` 228→216
  （−12）。
- 预注册预期 95 TU 代码字节 13,912 → 约 **13,708 B**：−204 B（−1.466%）≥ 200 B
  门槛（余量 4 B）；13,708 / 13,920 = **0.98477×**，**低于 armcc 212 B**（读数后
  如实回填，不夸大）。
- 已评估风险与保守面：未知助记符/畸形 IT → 整函数跳过；`domldr` 任何存储/未知指令
  清空全部事实（别名安全），`PUSH/POP` 仅保留/杀伤受限事实；`bnext`/`condinv` 在前
  一行是 IT 时不动（IT 块保护，语料命中处均不在 IT 块）；`condinv` 距离用相开始
  布局并检查 `[-256,254]` 偶数；`movwpool` 严格检查宽度、marker、对齐与
  `0..1020` 范围；已裁掉依赖 `CMN` 助记符的候选规则（arkcc 汇编器不支持 `CMN`）。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 复用 S195 `tf_*` 文本层框架：

- 将 S195 `#if ARKCC_FEATURE_OPT_THINFOLD` 公共框架区（`TfItem/TfAn/tf_parse_func/
  tf_an_build/tf_apply_edits/df_layout_text` 等辅助与 `tf_*` 定义）的编译守卫改为
  `#if ARKCC_FEATURE_OPT_THINFOLD || ARKCC_FEATURE_OPT_MICROFOLD`；`ark_thinfold_text`
  及其调用点仍只由 `ARKCC_FEATURE_OPT_THINFOLD` 守卫。
- 新增 `#if ARKCC_FEATURE_OPT_MICROFOLD` 段：`ark_microfold_text(AsmBuffer *b)` 及
  `mf_*` 5 条规则实现（按 §1.1 与原型逐条移植；`rmwchain` 实现 `thumb_imm_ok`/
  `compose_seq` 与基本块链扫描；`domldr` 用 16 项 `hold[16]` 数组做 must-available
  数据流；`bnext`/`condinv` 基于 `df_layout_text` 的当前布局；`movwpool` 循环扫描
  单命中应用重布局）。在 `codegen_arm` 文本链末尾、`ark_thinfold_text` 调用之后单点
  调用（仅 `g_config.enable_opt_microfold && buf.len > 0`）；前向声明同 S195。
- 配置接线（照 S195 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_MICROFOLD`（`ARKCC_PROFILE_STM32_MIN` 或 `!ARKCC_FEATURE_SSA_EMIT`
  或 `!ARKCC_FEATURE_OPT_DEEPFOLD` 时为 0，其余为 1）；`include/config.h` 新增
  `enable_opt_microfold`（默认 0）；`src/config.c` 默认关、解析
  `-fopt-microfold`/`-fno-opt-microfold`/`microfold`、日志打印；`src/main.c` 裁剪
  （`!ARKCC_FEATURE_OPT_MICROFOLD`）时按名拒绝 `-fopt-microfold` 并报 `C3900U`，
  `-fno-opt-microfold` 仍接受；`Makefile` 新增 `test-microfold` 目标调用
  `tests/run_microfold_tests.py` 并入 `test` 列表。
- 测试 `tests/run_microfold_tests.py`：仿 `run_thinfold_tests.py`——OFF IS OFF 95
  单元 pin（5,613 / 13,912 / 236,712）、ON 总 pin（预期 5,533 / 13,708 / 文本待实测
  回填）、200 B 门槛与 armcc 比值断言、逐单元代码 pin 与无增长、函数/标签集合不变、
  行级形态分类、5 条规则正负例 unicorn 夹具执行（返回值/SRAM/sp 一致）、裁剪构建
  `C3900U` 与无旗标一致。
- 汇编器侧：本批预计无汇编器改动；规则只产出既有助记符形态（`LDR/STR/OP/B<cond>`）。

## 5. 实测结果（实现后回填，不改 §2 判据）

- 实现与接线：`src/backend/arm/backend_arm.c` 复用 S195 `tf_*` 文本层框架，
  `#if ARKCC_FEATURE_OPT_THINFOLD || ARKCC_FEATURE_OPT_MICROFOLD` 守卫公共区；
  新增 `#if ARKCC_FEATURE_OPT_MICROFOLD` 段实现 `ark_microfold_text` 与
  `mf_phase_rmwchain / mf_phase_domldr / mf_phase_bnext / mf_phase_condinv /
  mf_phase_movwpool` 五项规则（固定相序 rmwchain → domldr → bnext → condinv →
  movwpool），在 `ark_thinfold_text` 之后单点调用；新代码 GCC `-Wall -Wextra`
  0 Warning，构建 0 错误。`ARKCC_FEATURE_OPT_MICROFOLD` 默认 1
  （`ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT ||
  !ARKCC_FEATURE_OPT_DEEPFOLD` 时裁为 0）；`-fopt-microfold` 打开、默认关，
  `-fno-opt-microfold` 关闭。C 实现 95 TU 实测与预注册原型完全一致（三数字与
  逐单元代码/文本 pin 全符合）。
- 三臂实测（95 TU，S195 ON 完整旗标）：

  | 臂 | 指令 | 代码字节 | 文本字符数 |
  |---|---:|---:|---:|
  | OFF（不加旗标） | 5,613 | 13,912 | 236,712 |
  | `-fno-opt-microfold` | 5,613 | 13,912 | 236,712 |
  | `-fopt-microfold` | 5,533 | **13,708** | 235,017 |

- OFF IS OFF：不带旗标与 `-fno-opt-microfold` 的 95 单元 `-c` 代码字节与 `-S` 文本
  逐单元逐字节一致（差异 0），且与 S195 ON 臂 pin 完全一致；0 编译错误；0 单元
  代码字节增长；0 单元指令数增长；指令 5,613 → 5,533（−80），文本
  236,712 → 235,017（−1,695）。
- 门槛与定位：净省 **204 B（−1.466%）≥ 200 B 门槛**（余量 4 B）；
  13,708 / 13,920 = **0.98477×**（RATIO 9848），**低于 armcc 13,920 B 212 B**；
  本批仍 opt-in、默认关，未改既有测试 pin 与推荐配置列表。
- 逐单元代码字节（OFF→ON；11 单元下降、其他 84 单元不变、0 增长）：
  `gpio.c` 80→72（−8）、`stm32f4xx_hal.c` 556→536（−20）、
  `stm32f4xx_hal_dma.c` 1,924→1,920（−4）、`stm32f4xx_hal_dma_ex.c` 2,200→2,188
  （−12）、`stm32f4xx_hal_flash.c` 888→844（−44）、`stm32f4xx_hal_flash_ex.c`
  1,040→1,012（−28）、`stm32f4xx_hal_pwr.c` 416→408（−8）、
  `stm32f4xx_hal_rcc.c` 1,940→1,892（−48）、`stm32f4xx_hal_rcc_ex.c` 968→952
  （−16）、`stm32f4xx_ll_utils.c` 780→776（−4）、`system_stm32f4xx.c` 228→216
  （−12）。
- 文本变化 11 单元（字符数，OFF→ON）：`gpio.c` 1039→978、`stm32f4xx_hal.c`
  9810→9638、`stm32f4xx_hal_dma.c` 28189→28133、`stm32f4xx_hal_dma_ex.c`
  47047→46984、`stm32f4xx_hal_flash.c` 13433→13036、`stm32f4xx_hal_flash_ex.c`
  15010→14752、`stm32f4xx_hal_pwr.c` 7406→7337、`stm32f4xx_hal_rcc.c`
  26522→26140、`stm32f4xx_hal_rcc_ex.c` 12864→12712、`stm32f4xx_ll_utils.c`
  12676→12655、`system_stm32f4xx.c` 2749→2685；另外 84 单元文本与代码逐字节不变；
  95 单元函数集合、标签集合均不变（无新增/删除/改名标签）。
- 行级形态统计（规则改写配对 + 剩余删行，总计）：rmwB 8、rmwA 19、condinv 4、
  movw 8、dom 4、bnext 2；删行 del:LDR 39、del:ORR 19、del:STR 27、del:BIC 16、
  del:B 6、del:.arkdata 7、del:MOVS 7、del:MOVT 8、del:BEQ 3、del:BMI 1、
  del:MOVW 1。逐单元形态 pin（`run_microfold_tests.py` 固化）：
  `gpio.c` {rmwB:1, del:LDR:2, del:ORR:2, del:STR:1}；
  `stm32f4xx_hal.c` {rmwA:2, movw:3, del:LDR:2, del:ORR:2, del:STR:2, del:B:1,
  del:.arkdata:3, del:MOVS:3, del:MOVT:3, bnext:1}；
  `stm32f4xx_hal_dma.c` {movw:1, del:B:1, del:.arkdata:1, del:MOVS:1, del:MOVT:1,
  bnext:1}；`stm32f4xx_hal_dma_ex.c` {del:LDR:3, dom:3}；
  `stm32f4xx_hal_flash.c` {rmwB:1, rmwA:8, movw:1, del:STR:9, del:LDR:10,
  del:ORR:5, del:BIC:5, del:.arkdata:1, del:MOVS:1, del:MOVT:1}；
  `stm32f4xx_hal_flash_ex.c` {rmwB:1, rmwA:5, del:LDR:7, del:ORR:4, del:STR:6,
  del:BIC:3}；`stm32f4xx_hal_pwr.c` {rmwB:1, del:LDR:2, del:ORR:1, del:STR:1,
  del:BIC:1}；`stm32f4xx_hal_rcc.c` {rmwB:4, condinv:4, del:B:4, del:LDR:8,
  del:ORR:4, del:STR:4, del:BIC:4, del:BEQ:3, del:BMI:1}；
  `stm32f4xx_hal_rcc_ex.c` {rmwA:4, del:LDR:4, del:STR:4, del:BIC:3, del:ORR:1}；
  `stm32f4xx_ll_utils.c` {del:LDR:1, dom:1}；
  `system_stm32f4xx.c` {movw:3, del:MOVW:1, del:MOVT:3, del:.arkdata:2,
  del:MOVS:2}。
- 可执行夹具（unicorn，两臂返回值/512 字节 SRAM 快照/sp 一致且 ON 代码不增长）：
  - rmwchain 模式 B 正例 `f()`：`LDR r2,[r0]` + `ORR r2,r2,#132` 合成，代码
    96→88 B，返回值 132；
  - rmwchain 模式 A 正例 `f()`：`ORR r1,r1,#4` / `#128` 连续改值，中间
    `STR r2,[r0]` 3→1，代码 104→96 B，返回值 132；
  - rmwchain 负例（不同 base）：两臂文本逐字节一致，返回值 132；
  - domldr 正例 `d4()`：`LDR r2,[r1,#0]` 2→1，代码 104→100 B，返回值 11；
  - domldr 负例（中间存储别名）：两臂文本逐字节一致，返回值 17；
  - bnext 正例 `f()`：删去 `B .L_f_3`，代码 80→76 B，返回值 0；
  - bnext 负例：两臂文本逐字节一致，返回值 6；
  - condinv 正例 `e1()`：`BLS .L_e1_2` + `B .Ltail_0` → `BHI .Ltail_0`，代码
    96→94 B，返回值 1；
  - condinv 远距负例 `far4()`（300 条存储把共享尾推出分支范围）：两臂文本逐字节
    一致，保留 `BLS .L_far4_2` + `B .Ltail_0`，返回值 1；
  - movwpool 正例 `__arkcc_init_globals`：`.arkdata` 4→2、`MOVT r1,#8192` 3→1、
    出现 `LDR r1,.Llit_ps_1` / `LDR r1,.Llit_ps_0`，代码 108→100 B，返回值 16；
  - movwpool 负例（池无匹配词）：两臂文本逐字节一致，返回值 7。
  受自然 C 生成形态限制未构造的细粒度子情形（rmwchain base/rA/rC 守卫与 NOOP/
  不可编码立即数、跨透明标签链、domldr 的 PUSH/POP sp 事实、bnext 无后继指令、
  condinv IT 保护/目标不在标签表、movwpool 池距离越界/非对齐/marker 不匹配/
  `.arkdatasym`/池在前方）按 §2.4 惯例在测试中显式 skip（7 项）；95 TU 语料已
  覆盖全部 5 条规则的命中形态与总计 pin。

## 6. 门禁与回归（实现后回填）

- `tests/run_microfold_tests.py` 已加入并接入 `Makefile` `test`（目标
  `test-microfold`）：95 TU 三臂编译与 OFF IS OFF、OFF/ON 三数字 pin、200 B 门槛
  与 armcc 比值、11 单元代码逐单元 pin、11 单元文本字符数与 SHA256 pin、84 单元
  逐字节一致、函数集合与指令数不增长、行级形态分类逐单元与总计 pin、95 单元标签
  集合不变、11 个正负夹具两臂 unicorn 执行、7 项显式 skip、裁剪构建 `C3900U`
  与无旗标 `-S`/`-c` 逐字节一致。
- 实测：`env -u PYTHONHOME -u PYTHONPATH <python> tests/run_microfold_tests.py
  ./arkcc.exe` 全部检查通过（`TEST_EXIT=0`，7 项显式 skip，均为自然 C 夹具覆盖
  缺口，理由与 §5 一致）。
- 裁剪构建 `-DARKCC_FEATURE_OPT_MICROFOLD=0`：`-fopt-microfold` 按名拒绝并报
  `C3900U`；`-fno-opt-microfold` 仍被接受；无旗标 `-S` 与 `-c` 产物与全量构建
  逐字节一致。
- 全量回归 `make test`：`MAKE_EXIT=0`，全部测试目标（含列表末尾的 `test-microfold`）通过；日志 3,698 行，71 处 `all checks passed`，0 处 `FAIL`/`Traceback`/`make: ***`，无编译警告相关失败；`run_microfold_tests.py` 输出 `all checks passed (7 skipped)` 后正常收尾。
