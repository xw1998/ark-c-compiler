# S222：局部 peephole 清理第四批（`tidy` R17 / R18 / R19 / R20）

[English](S222TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-29，HEAD `936861f` + 当前工作区
未提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S221 全量门禁
145/145 PASS（ON 4,876 指令 / 12,060 代码字节 / 199,649 文本字节）之后
用户的「S221 已完成，接着开始下一批，继续收窄与 GCC 的体积差距」。§3 的
冻结判据在**改动任何源码之前**写死并先单独提交、推送；§5 / §6 / §7 在
实现与局部验证后回填。不跑全量 `make test`（须另行请示），不删除任何
文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md` /
   `docs/S221TIDY.md` 相同的 95 个 TU，同一组 `-I` 与宏 `STM32F401xE` /
   `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核（S221 后）：ON 臂 **4,876 指令 / 12,060 代码字节 /
   199,649 文本字节**；OFF 臂（`-O2` + 82 显式旗标 + `-fno-opt-tidy`）
   **4,923 / 12,192 / 200,519**。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**（`docs/GCC_BASELINE.md`），
   armcc 5.06u7 **13,920 B**；当前 arkcc 12,060 B 已低于 GCC 160 B（0.9869×）。
5. **编码前提**：所有「可省字节」以当前 `-c` 对象的真实 16 位/32 位编码宽度
   为准（`-S` 文本回汇编时分支与字面量 `LDR` 取保守宽编码，与 `-c` 直出不同）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「S221 已完成，接着开始下一批，继续收窄与 GCC 的体积差距」

**硬目标**：95 TU `-O2` 代码字节严格低于 S221 的 12,060 B，且 ≤ **12,048 B**
（至少再省 12 B）；按 §2 实测预期 **12,048 B**（较 GCC 13.2.1 少 172 B）。
指令数预期 4,876 → **4,873**（−3）；文本字节以实测回填。

---

## 2. 只读调研（写判据前已确认的事实，来自当前 `-O2` 文本与 `-c` 对象字节）

### 2.1 现状与候选来源

- 当前 ON 臂 95 TU：4,876 指令 / 12,060 代码字节 / 199,649 文本字节。
- S221 之后，单条指令降宽与多指令折叠的常见形态已基本清空；本批转向
  四类彼此独立的剩余形态：(a) 3 操作数逻辑立即数写入临时寄存器后再
  `MOV` 到目标寄存器；(b) `AND` 单 bit 掩码 + `CMP` 同值 + 条件分支；
  (c) `MOVW` 小常量重复已有字面量池字；(d) 条件分支与紧随的无条件分支
  指向同一标签。
- 本轮对每条候选都在仓库外的临时目录里用修改后的 `-S` 文本重新汇编为
  `-c` 对象，实测 `code_len` 变化后才写入
  本表；凡语义不能严格等价或实测无字节收益的候选见 §2.3。
- 活跃性仍使用 S221 的保守 helper `tdy_live_after2` / `tdy_flive_after`
  （外部共享尾追查）与 `tdy_lab_unref`（标签引用检查），新规则不退回旧
  helper。

### 2.2 拟选规则（并入既有 `ark_tidy_text` 的 `TlfCtx` 规则集，不新增开关）

1. **R17 3 操作数逻辑运算 + `MOV` 折叠**：
   `AND/ORR/EOR/BIC rT, rS, X` 后紧邻 `MOV rX, rT`（`rX != rT`）→ 改第一条
   目的为 `rX`（`OP rX, rS, X`），删 `MOV`。
   - 条件：两行相邻且非删除项、均未编辑；`a->kind == 0, b->kind == 0`；
     `a->ops.n == 3`、`a->mn ∈ {AND, ORR, EOR, BIC}`（非 S 后缀）；
     `b->mn == "MOV"`、`b->ops.n == 2`、`b->ops.v[1] == a->ops.v[0]`；
     `rT`、`rX` 为低寄存器且 `rT != rX`；`rT` 在第二行后 dead
     （`tdy_live_after2(c, fn, i + 1, rT) == 0`）；第二行无被引用标签
     （`tdy_lab_unref`）；两行文本 `tf_line_ok`。
     `rS == rT` 时新指令仍先读 rT 再写 rX，语义不变；`AND/ORR/EOR/BIC`
     与 `MOV` 均不置标志，标志语义不变；X 原样保留（寄存器或立即数）。
   - 收益：删一条 16 位 `MOV`，每处 **−2 B**（被对齐吸收时为 0）。
   - 实测全语料唯一命中 `stm32f4xx_hal_flash_ex.c` 的
     `AND r3, r3, #32` + `MOV r0, r3`（中间隔空行，函数 item 相邻）→
     `AND r0, r3, #32`；预测 `-c` 对象代码字节 **0 B**（指令 −1，文本减少，
     后续对齐吸收 2 B）。
2. **R18 `AND` 单 bit 掩码 + `CMP` 同值 + 条件分支取反**：
   `AND rD, rS, #imm` + `CMP rD, #imm` + `BEQ/BNE L`（`imm` 为单 bit，
   `1 ≤ imm ≤ 1<<30`）→ `ANDS rD, rS, #imm` + `BNE/BEQ L`（条件互换），
   删 `CMP`。
   - 条件：三行相邻且非删除项、均未编辑；`a->kind == 0, b->kind == 0,
     c->kind == 2`；`a->mn == "AND"`、`a->ops.n == 3`，`rD`、`rS` 低寄存器，
     `imm` 单 bit 且 `THUMB` 12 位修改立即数可编码（`thumb_imm12_a`）；
     `b->mn == "CMP"`、`b->ops.n == 2`、`b->ops.v[0] == a->ops.v[0]`、
     `b->ops.v[1]` 与 `a->ops.v[2]` 同一立即数；`c->mn ∈ {BEQ, BNE}` 且有
     目标；`b` 行（被删行）无被引用标签；`c` 行文本 `tf_line_ok`；标志在
     分支后 dead（`tdy_flive_after(c, fn, i + 2) == 0`）；改写后的 `ANDS`
     结果仍在 `rD`（值语义完全保留，后续读 `rD` 不受影响，因此不需要
     `rD` dead，也不使用 LSLS 形式）。
     `ANDS` 的 Z = (rS & mask == 0)，原 `CMP rD, #mask` 的 Z = (rD == mask)
     = (rS & mask == mask)；对单 bit mask 二者 Z 互为相反数（非 0 即等于
     mask），故互换 BEQ/BNE 后语义严格等价。
   - 收益：删一条 16 位 `CMP`，每处 **−2~−4 B**（依原编码宽度）。
   - 实测全语料唯一命中 `stm32f4xx_hal_rcc_ex.c` 的
     `AND r2, r3, #8388608` + `CMP r2, #8388608` + `BEQ .L_HAL_RCCEx_GetPeriphCLKFreq_4`
     → `ANDS r2, r3, #8388608` + `BNE .L_HAL_RCCEx_GetPeriphCLKFreq_4`；
     预测 `-c` 对象 **−4 B**（删 4 B 编码的 `CMP.W`），指令 −1。后续
     `CBZ r2` 仍读 r2，值未变。
3. **R19 `MOVW` 小常量 → 已有前向字面量池的 16 位 `LDR`**：
   `MOVW rD, #imm` → `LDR rD, .Llit_*`，其中 `.Llit_*` 是文档本 TU 中已
   定义、`word` 值等于 `imm` 的字面量池标签。
   - 条件（TU 级扫描，遍历 `c->cur` 未被编辑行）：行内 `MOVW`、`ops.n == 2`、
     `rD` 低寄存器（0..7）；不是 `MOVW/MOVT` 高低半对
     （`tdy_line_movt_pair`）；前一个非空行不是 `.arkdata*`（避免触碰
     link-time relocation 数据）；存在 `.Llit` 标签（定义在 `.word` 行
     紧邻上方，允许同址多个标签，取紧邻 `.word` 的最后一个），`word` 值
     解析为十六进制/整数等于 `imm`，且该 `.word` 行在当前行之后（前向池）；
     用 `tlf_cur_pos` 取当前布局（含此前所有规则编辑），计
     `base = (pos[MOVW] + 4) & ~3`、`delta = pos[.word] - base`，要求
     `delta >= 0 && delta <= 1020 && (delta & 3) == 0`；每次替换后重新调用
     `tlf_cur_pos` 重算（前一条 4 B→2 B 会使后续地址前移）；改写行
     `    LDR rD, <label>`，标记 `edited`。`LDR` 与 `MOVW` 均不改标志，
     值语义一致（`MOVW` 零扩展 16 位；`imm ≤ 65535` 时池字同值）。
   - 收益：每条 `MOVW`（4 B）→ 16 位 `LDR`（2 B），**−2 B**。
   - 实测全语料仅命中 `stm32f4xx_hal_dma_ex.c` 第 17、88 行
     `MOVW r0, #256` → `LDR r0, .Llit_lp_16`（池字 929/930 行
     `.word 0x00000100`，文件后面 4 处已在用该标签）；预测 `-c` 对象
     **−4 B**（每处 2 B，共 2 处），指令数不变。
   - 排除：`stm32f4xx_hal_flash_ex.c` 第 495 行 `MOVW r0, #50000`（池在前，
     反向）；`stm32f4xx_hal_dma_ex.c` 第 68 行 `MOVW r11, #1024`（高寄存器，
     16 位 `LDR` 不可编码）。
4. **R20 同目标分支合并**：相邻 `Bcc L`（或 `CBZ/CBNZ rX, L`）+ `B L` →
   删除条件分支行，保留 `B L`。
   - 条件：两行相邻且非删除项、均未编辑；`a->kind ∈ {2, 3}` 且有目标
     `a->tgt`；`b->kind == 1`、`b->mn == "B"`、`b->tgt` 与 `a->tgt` 相同；
     两行文本 `tf_line_ok`；被删行 `a` 无被引用标签（`tdy_lab_unref`）。
     条件成立与否都落到同一条无条件 `B L`，故删条件分支后控制流与目标
     完全不变；`b` 行不做任何改动。
   - 收益：删一条条件分支（2 B 或 4 B），**−2~−4 B**。
   - 实测全语料唯一命中 `stm32f4xx_hal_dma.c` 第 1122–1123 行
     `BEQ .L_DMA_CheckFifoParam_1` + `B .L_DMA_CheckFifoParam_1`
     （`BEQ` 为窄编码 2 B，但删后 `B` 接替且对齐变化使总代码）；
     预测 `-c` 对象 **−4 B**（实测 `1,868 → 1,864`），指令 −1。

**合计预期**：代码 **−12 B**（12,060 → **12,048**）；指令 **−3**（4,876 →
**4,873**）；4 个 TU 变化，逐 TU 预期：

| TU | 规则 | 指令变化 | 代码变化 |
| --- | --- | ---: | ---: |
| `stm32f4xx_hal_flash_ex.c` | R17×1 | −1 | 0 |
| `stm32f4xx_hal_rcc_ex.c` | R18×1 | −1 | −4 |
| `stm32f4xx_hal_dma_ex.c` | R19×2 | 0 | −4 |
| `stm32f4xx_hal_dma.c` | R20×1 | −1 | −4 |
| 合计 | — | **−3** | **−12** |

### 2.3 已评估但未选入（记录为后续候选或否决）

- **UBFX #1 + 条件分支 → LSLS + BPL/BMI：否决**。`LSLS rD, rS, #(31−lsb)`
  的零/非零取决于 rS 低 (lsb+1) 位是否全 0，不等于 bit lsb 是否为 0。
  `system_stm32f4xx.s` 的 `UBFX r4, r4, #22, #1` 源为全 32 位值，替换后
  `CBZ` 行为改变（bit22=0 但低 23 位有 1 时旧 `CBZ` 走、新不走），
  语义不等价，否决；`gpio.s` 的 `UBFX #1` 结果后接 `LSL` 用作值，也不可。
  改 `ANDS rD, rS, #(1<<k)` 仍为 4 B，无字节收益。
- **用 `LSLS` + BPL/BMI 代替 R18 的 `ANDS` + 取反：否决**。同上的零值
  问题：R18 命中处后续还有 `CBZ r2` 读 rD，`LSLS r2, r3, #8` 后 r2 的
  零/非零不再等于 bit23；改为 `ANDS r2, r3, #8388608` 保留 r2 值后再取反
  才严格等价。另多 bit mask 的 `CMP == mask` 与 `ANDS` 的 Z 不等价
  （如 `#100663296`、`#3`、`#768`），R18 只接受单 bit mask。
- **`CMN rX, #1`**：实测汇编器编码为 4 B `cmn.w`，无字节收益，不做。
- **放开 MOVT 配对**：会破坏 `.arkdata` link-time MOVW/MOVT relocation
  （type6/15，`arm_patch_movw_movt` 校验），不做。
- **条件 MOV/MOVS、`BLS/BHI` 扩展、非单 bit mask 的 `ANDS`**：语料净收益
  为 0 或语义不等价（多 bit mask 见上），不做。
- **IT 条件化**：当前汇编器不支持条件后缀窄化（`LDREQ`/`SUBHI` 等），
  IT 化不省反增，不做。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**，R17/R18/R19/R20 并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`），
   运行位置仍为 `ark_tidy_text`。
   - 函数内规则驱动顺序：`r15 → r14 → r11 → r12 → r16 → r17 → r18 → r7 →
     r8 → r9 → r10 → r1 → r2 → r5 → r6a → r6b → r3 → r20`（新规则 R17/R18
     在旧规则之前，R20 在 r3 之后；含 IT 函数仍只跑 R2/R6b）。
   - TU 级规则顺序：`tdy_rule_r5_stub → tdy_rule_r4 → tdy_rule_r19`，之后
     才 join 输出并运行既有 `ark_brnext_sweep_text`；R19 每次替换后用
     `tlf_cur_pos` 以当前文本重算布局，并正确释放临时数组。
   - `-fno-opt-tidy` 仍保证 **off-is-off**：与 S221 OFF 臂逐字节相同
     （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响的 pin 脚本、`docs/S222TIDY*.md` 及根 `arkcc.exe` 构建产物；
     不改 config/main/预设/`Makefile` 旗标表。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,873 指令 / 12,048 代码字节 / 文本实测回填**；
     硬目标 **代码 ≤ 12,048 B 且严格小于 12,060 B**。
   - 仅 §2.2 表列 4 个 TU 变化（逐 TU 变化与表一致，允许 ±2 B/单元的编码
     宽度偏差，须在 §6 记录）；其余 91 个 TU 的 `-c` 对象与 `-S` 文本逐字节
     不变。
   - 每处变换只允许 §2.2 所列规则形状的行变化，不得出现规则外的指令改写、
     寄存器重编号或新常量。
3. **语义**：只允许 §2.2 所列 R17/R18/R19/R20；每条都做保守合法性检查
   （活跃性、外部共享尾追查、标签引用、宽度/范围、MOVT 配对与 `.arkdata`
   保护），不满足即放弃；不得改地址、硬编码函数名/偏移、关闭其它 pass、
   改夹具期望值凑数；不修既有语义缺陷。
4. **测试与 pin**：`tests/run_tidy_tests.py` 按实测刷新 `ON_PIN`、
   `CHANGED`（含 ON 文本 sha256）、`SHAPE`、`GOAL` 及文档头注释；OFF pin
   必须不变；断言逻辑不改。负夹具新增 R17/R18/R19/R20 边界形状
   （如 R17 非 3 操作数逻辑/源不等于临时寄存器/临时寄存器之后仍活；
   R18 多 bit mask/`CMP` 值不同/标志在分支后活/`CMP` 行有标签引用；
   R19 池在前/高寄存器/`.arkdata` 池字/超出 1020 范围或非字对齐/MOVT 对；
   R20 两分支目标不同/条件分支行有被引用标签），两臂文本与返回值相同
   （有 unicorn 时执行）。
5. **局部回归（全量 `make test` 须另行请示）**：`tests/run_tidy_tests.py`、
   `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_reload_tests.py`；其余脚本若因
   同一变换失败，只允许按其 pin 实测值刷新且不得改断言逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自编码宽度退宽或某候选
   因保守检查被跳过；必须：总代码 ≤ 12,048 B、仅 §3.2 表内 4 个 TU 变化、
   在 §6 如实报偏差与归因；不得回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告（基线 104 警告）；工作区既有未
   提交 WIP 文件保持原样（不提交、不回滚、不删除）；不删任何文件；不新建
   分支；逐文件 `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段新增
   `tdy_rule_r17`、`tdy_rule_r18`、`tdy_rule_r20`（函数内规则，接收
   `TlfCtx*`、`TlfFn*`、`del`）与 `tdy_rule_r19`（TU 级规则），复用既有
   `tdy_live_after2`、`tdy_flive_after`、`tdy_lab_unref`、`tf_line_ok`、
   `tf_fmt`、`tdy_line_movt_pair`、`tlf_cur_pos`。
2. 按 §3.1 顺序接入 `ark_tidy_text`：R17/R18 插在 `tdy_rule_r16` 之后；
   R20 插在 `tdy_rule_r3` 之后；R19 在 `tdy_rule_r4` 之后、join 输出之前
   调用。仅对无 IT 且解析成功的函数生效（R19 TU 级只处理未被编辑行）。
3. 宿主构建 → 用 95 TU 测量脚本重测 ON/OFF → 刷新 `tests/run_tidy_tests.py`
   的 pin/shape/负夹具 → 局部回归 → 回填 §5/§6/§7 → 逐文件提交、推送 →
   交付体积对比（GCC 13.2.1 / armcc 5.06u7）。

---

## 5. 实现记录与实测读数

### 5.1 实现位置

- 新增规则均在 `src/backend/arm/backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY`
  段内：
  - `tdy_rule_r17`（函数内，3 操作数逻辑运算 + `MOV` 折叠）；
  - `tdy_rule_r18`（函数内，`AND` 单 bit 掩码 + `CMP` + 条件分支取反）；
  - `tdy_rule_r20`（函数内，同目标条件分支 + `B` 合并）；
  - `tdy_rule_r19`（TU 级，`MOVW` 小常量改写为前向字面量池的 16 位 `LDR`）。
- 接入 `ark_tidy_text` 的顺序与 §3.1 冻结一致：函数内
  `r15 -> r14 -> r11 -> r12 -> r16 -> r17 -> r18 -> r7 -> r8 -> r9 -> r10
  -> r1 -> r2 -> r5 -> r6a -> r6b -> r3 -> r20`；TU 级
  `r5_stub -> r4 -> r19`，之后 join 输出并运行 `ark_brnext_sweep_text`；
  含 IT 函数仍只跑 R2/R6b。
- 复用既有 `tdy_live_after2`、`tdy_flive_after`、`tdy_lab_unref`、
  `tf_line_ok`、`tf_fmt`、`tdy_line_movt_pair`、`tlf_cur_pos`；未新增旗标
  或开关，仍由 `-fopt-tidy` / `ARKCC_FEATURE_OPT_TIDY` 控制；
  `-fno-opt-tidy` 下 OFF 臂与 S221 逐字节相同。

### 5.2 宿主构建

- 32 位 mingw gcc 直接编译宿主可执行文件，exit 0；共 103 条 warning，全部
  来自既有代码，本批新增代码无 warning。与改动前同一工具链的构建警告数一致
  （§3.7 写死的 104 为沿用早前其他工具链记录的基线，见 §6）。

### 5.3 95 TU `-O2` 实测读数

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| S221 ON | 4,876 | 12,060 | 199,649 |
| S222 ON | **4,873** | **12,048** | **199,597** |
| Δ（S222 − S221） | −3 | −12 B | −52 B |
| S222 OFF（`-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |

- OFF 臂与 S221 OFF 逐字节相同（4,923 / 12,192 / 200,519），off-is-off 成立。
- 相对对照基线：较 GCC 13.2.1 `-O2` 的 12,220 B 少 **172 B**（0.9859×）；
  较 armcc 5.06u7 的 13,920 B 少 **1,872 B**（0.8655×）。
- 相对 S222 OFF 臂：指令 −50、代码 −144 B、文本 −922 B。
- 达标：代码 12,048 B 等于冻结目标 12,048 B 的上限且严格低于 S221 的
  12,060 B。

### 5.4 逐 TU 变化（相对 S221 ON；其余 91 个 TU 的 `-c` 对象与 `-S` 文本逐字节不变）

| TU | 规则 | ON 指令 | ON 代码 | ON 文本 | Δ 指令 | Δ 代码 | Δ 文本 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `stm32f4xx_hal_dma.c` | R20×1 | 836 | 1,864 | 27,792 | −1 | −4 B | −31 |
| `stm32f4xx_hal_dma_ex.c` | R19×2 | 473 | 1,104 | 25,418 | 0 | −4 B | +12 |
| `stm32f4xx_hal_flash_ex.c` | R17×1 | 357 | 884 | 12,715 | −1 | 0 | −14 |
| `stm32f4xx_hal_rcc_ex.c` | R18×1 | 345 | 928 | 12,609 | −1 | −4 B | −19 |

（表中“Δ”列为相对 S221 ON 的变化；旧 ON 读数：dma 837/1,868/27,823；
dma_ex 473/1,108/25,406；flash_ex 358/884/12,729；rcc_ex 346/932/12,628。）

4 个变化单元的 ON 对象 sha256（全文）：

- `stm32f4xx_hal_dma.c`：
  `6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee`
- `stm32f4xx_hal_dma_ex.c`：
  `b1f54ba39615098d650115e40627686788febbd9b642153a19859d02a121e638`
- `stm32f4xx_hal_flash_ex.c`：
  `a99effa69e9bd86058fded6597b296c5b7626832f8be1fd4656737b1d59660f3`
- `stm32f4xx_hal_rcc_ex.c`：
  `9972deb32aed5d76881c4abc5f5d0312af74286f3597b9a6d6c9117aa27106d6`

### 5.5 `tests/run_tidy_tests.py` 刷新与负夹具

- 按实测刷新 `ON_PIN = (4873, 12048, 199597)`、`GOAL = 12048`，OFF_PIN
  保持不变；文档头注释同步为 S222 读数与 R17–R20 描述。
- `CHANGED` 表按实测更新 4 个单元（dma、dma_ex、flash_ex、rcc_ex），其中
  rcc_ex 新进入代码变化集合；整套变化表为 14 个文本变化单元 / 13 个代码
  变化单元；文本行数断言同步为 144。
- `SHAPE` 新增 R17–R20 模式断言，并按实测调整 dma 的 BEQ 计数等。
- 负夹具新增 6 个函数：`n17_src`（R17 源与临时寄存器关系不满足）、
  `n17_live_c`、`n17_live_d`（R17 临时寄存器在 `MOV` 之后仍活）、
  `n18_multi`（R18 多 bit 掩码）、`n19_lit`（R19 无可匹配的前向池字）、
  `n20_targets`（R20 两分支目标不同）。
- 实测：OFF/ON 两臂文本与代码均 1192 B 逐字节相同，所有 NEG_FUNCS 函数块
  不变；unicorn 执行返回值 52，sp 与 512 B 快照相同。
- 夹具 main 中新增负夹具函数的调用彼此独立赋值，避免把整条大表达式放进
  main 触发 R16 改写导致两臂不同（见 §6.6）。

### 5.6 局部回归结果（均 exit 0 / all checks passed；未跑全量 `make test`）

- `tests/run_tidy_tests.py`：all checks passed。
- `tests/run_o2preset_tests.py`：all checks passed；按实测刷新 OFF_PIN
  `(4980, 12276, 205139)`、ON_PIN `(4873, 12048, 199597)`、O2NOFOLD_PIN
  `(5626, 14312, 225626)`、NOINLINE1_PIN `(4916, 12132, 203348)`、
  NODEADLOAD_PIN `(4900, 12116, 200664)`、NORELOAD_PIN `(4910, 12124,
  200321)`，以及 dma / dma_ex / flash_ex 的 CHANGED 行与细节文案；
  changed_code 8 个单元。
- `tests/run_opreset_tests.py`：all checks passed（1 skipped，既有跳过项）；
  刷新 O2 / O3 `(4873, 12048, 199597)`、O2nofold `(5626, 14312, 225626)`、
  O1all `(5059, 12516, 208526)`。
- `tests/run_chainpred_tests.py`：all checks passed（1 skipped，既有跳过项）；
  刷新裁剪臂 `CROP_PIN = (5014, 12352, 214295)`。
- `tests/run_reload_tests.py`：all checks passed（3 skipped，均为既有跳过项）；
  其 BASE_ARGS 不含 tidy，无需改动。

---

## 6. 判据修订与偏差说明

1. **硬读数与预期一致**：95 TU ON 实测 4,873 指令 / 12,048 代码字节 /
   199,597 文本字节，其中指令 −3、代码 −12 B 与 §2.2 预测完全一致；文本
   −52 B 按 §3.2 约定以实测回填。无编码宽度退宽导致的偏差，无需按 §3.6
   记录额外偏差。
2. **逐 TU 与 §2.2 表对应**：dma（R20×1，−1 指令 / −4 B / −31 文本）、
   dma_ex（R19×2，0 / −4 B / +12 文本）、flash_ex（R17×1，−1 / 0 / −14
   文本）、rcc_ex（R18×1，−1 / −4 B / −19 文本）；其余 91 个 TU 逐字节
   不变；OFF 臂与 S221 逐字节相同。dma_ex 文本 +12 B 来自两条 `MOVW`
   （各 4 B，12 字符级）替换为 `LDR rD, .Llit_*`（标签名更长导致文本略增）
   而对象代码 −4 B，属预期内的文本/对象口径差异。
3. **警告基线**：§3.7 写的「基线 104 警告」为沿用早前记录的基线数；本机
   同一工具链改动前构建实测 103 条警告，本批构建同为 103 条且新增代码
   0 警告，满足「0 新增警告」。
4. **负夹具覆盖范围**：按 §3.4 新增了主要边界形状（R17 源不匹配与临时
   寄存器仍活、R18 多 bit 掩码、R19 无可匹配前向池字、R20 目标不同）。
   §3.4 用「如」列举的部分子类未逐一构造自然 C 夹具：R19 的 `.arkdata`
   池字保护、超出 1020 范围或非字对齐、MOVT 半字对、高寄存器 `MOVW`；
   R18 的 `CMP` 值不同 / 标志在分支后仍活 / `CMP` 行有被引用标签；R20
   条件分支行有被引用标签。这些情形在实现中均保留了保守检查，但仅由代码
   审阅保证，未由负夹具执行验证。
5. **一次被放弃的负夹具**：原拟加入 6 参数函数 `n19_highmovw` 覆盖高寄存器
   `MOVW`，但实测其生成的是低寄存器 `MOVW r7,#4660`（并非真正的高寄存器
   边界），且合并进主夹具后两臂 unicorn 执行均 fault；已移除该函数、调用
   与 NEG_FUNCS 项，保留 `n19_lit` 与既有 `big_movw`。docstring 描述同步
   改为实际覆盖形状，不声称覆盖高寄存器。
6. **夹具 main 结构调整**：新增负夹具函数调用最初并入 main 原表达式，导致
   main 内联触发 R16 改写使两臂不同；改为先把原表达式结果存入 `u32 r`，
   再逐个独立调用各负夹具函数并求和返回，恢复两臂逐字节相同。这是夹具
   结构调整，不改任何断言逻辑或期望值。
7. **断言逻辑未改**：五个回归脚本只刷新按实测得到的 pin / CHANGED / SHAPE
   数值与描述文字，未改断言逻辑或放宽判定；`run_tidy_tests.py` 的
   `saved == 144` 由原值同步为新实测。

---

## 7. 未做与限制

1. **未跑全量门禁**：按约束未执行全量 `make test` / `ci_gate`（须另行
   请示），只跑五个局部回归；全量结果待许可后补跑。
2. **未改动的范围**：未改旗标、预设、`Makefile`、`config`/`main`；未触碰
   工作区既有未提交 WIP（不提交、不回滚、不删除）；未删除任何文件；本批
   只提交实现、测试与文档相关文件。
3. **结论适用范围**：所有读数只对这 95 个 TU、
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data` 与当前 codegen 成立；
   换语料、旗标或后端版本需重测。
4. **规则固有限制**：
   - R17 仅处理低寄存器、非 S 后缀、3 操作数、相邻且第二行无引用标签、
     临时寄存器随后 dead 的两条指令；被 `MOV` 以外的消费者打断或临时寄存器
     仍活时不触发；
   - R18 仅接受单 bit 掩码（1..1<<30）、12 位修改立即数可编码、`CMP`
     立即数相同、条件分支为 `BEQ/BNE`、分支后标志 dead；多 bit 掩码或标志
     仍活时不触发；
   - R19 是 TU 级前向扫描，依赖 `tlf_cur_pos` 布局且每次替换后重算（最坏
     O(n^2)）；只处理低寄存器、`imm <= 0xFFFF`、非 MOVT 对、前非空行非
     `.arkdata*`、delta 在 0..1020 且 4 对齐的前向池字；高寄存器或反向池
     不触发；
   - R20 要求两条分支同目标且相邻未编辑、被删行无引用标签；不同目标或带
     引用标签时不触发。
5. **夹具覆盖限制**：见 §6.4，部分边界子类只有实现中的保守检查，未构造
   对应负夹具。
6. **口径提示**：`-S` 文本与 `-c` 对象的编码宽度口径不同（分支与字面量
   `LDR` 回汇编取保守宽编码），体积比较以 `-c` 对象 `code_len` 为准。
