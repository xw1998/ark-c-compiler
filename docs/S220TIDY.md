# S220：局部 peephole 清理第二批（`tidy` R7–R10 与 R3 放宽）

[English](S220TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-28，HEAD `085e6b6` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S219 全量门禁
145/145 PASS 之后用户的「门禁全绿的读数已经确认了，接着下一批继续收窄和
GCC 的体积差距吧」。§3 的冻结判据在**改动任何源码之前**写死并先单独提交、
推送；§5 / §6 / §7 在实现与局部验证后回填。不跑全量 `make test`（须另行
请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` 相同的 95 个 TU，同一组
   `-I` 与宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核（S219 后）：95 TU 合计 **4,908 指令 / 12,156 代码字节 /
   200,167 文本字节**，与 S219 §5 一致，未漂移。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**（`docs/GCC_BASELINE.md`），
   armcc 5.06u7 **13,920 B**；当前 arkcc 12,156 B 已低于 GCC 64 B（0.9948×）。
5. **编码前提**：所有「可省字节」以当前 `-c` 对象的真实 16 位/32 位编码宽度
   为准（`-S` 文本回汇编时分支与字面量 `LDR` 取保守宽编码，与 `-c` 直出不同）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「门禁全绿的读数已经确认了，接着下一批继续收窄和 GCC 的体积差距吧」

**硬目标**：95 TU `-O2` 代码字节严格低于 S219 的 12,156 B，且 ≤ **12,124 B**
（至少再省 32 B）；按 §2 实测预期 **12,124 B**（较 GCC 13.2.1 少 96 B）。

---

## 2. 只读调研（写判据前已确认的事实，来自当前 `-O2` 文本与 `-c` 对象字节）

### 2.1 现状 pin（S219 后）

- 95 TU `-O2`：4,908 指令 / 12,156 代码字节 / 200,167 文本字节。
- 机器码宽度审计：全部 756 条 4 字节指令逐条按 Thumb-1 可编码形态复核，
  **0 条**存在单条 16 位等价编码（MOV/CMP imm8、移位 imm5/reg、LDR/STR
  imm5、ADD/SUB imm3-imm8、2-op 逻辑、MVN、ADD reg 等全部形态均不命中）；
  剩余 8 条 32 位分支全部超 16 位范围；小立即数 `MOVW` 仅 2 条且均为
  `MOVT` 地址对（S219 R5 已确认）。因此本批收益只能来自**多指令改写**。
- 候选变化只落在 5 个 TU：`stm32f4xx_hal_dma_ex.c`、`main.c`、
  `stm32f4xx_hal_gpio.c`、`stm32f4xx_hal_flash.c`、
  `stm32f4xx_hal_flash_ex.c`；其余 90 个 TU 预期逐字节不变。

### 2.2 拟选规则（并入既有 `ark_tidy_text` 的 `TlfCtx` 规则集，不新增开关）

1. **R7 高寄存器复制后的零比较降级**：`MOV rH, rL` + `CMP rH, #imm`
   （rH ∈ r8..r12、rL ∈ r0..r7、imm ∈ 0..255、两指令相邻）→
   `CMP rL, #imm`（保留 `MOV`）。
   - 条件：CMP 行无被引用标签（分支不能绕过 MOV 直达 CMP）；两行未编辑。
   - 收益：`CMP rH,#imm` 32 位 4 B → `CMP rL,#imm` 16 位 2 B，每处 **−2 B**。
   - 实测 **2 处**：`stm32f4xx_hal_flash.c` 行 31–32 `MOV r9, r0; CMP r9, #0`；
     `stm32f4xx_hal_flash_ex.c` 行 181–182 `MOV r10, r0; CMP r10, #0`。
2. **R8 复制后零分支的 MOV 消除**：`MOV rA, rB` + `CBZ/CBNZ rA, L`
   （rA、rB ∈ r0..r7，rA ≠ rB）→ 删 `MOV`，`CBZ/CBNZ` 改判 rB。
   - 条件：rA 在分支后 dead（`fn->lo` 不含 rA）；两行均无被引用标签；
     CBZ 目标仍在前向可达范围内（删除 2 B 只会让目标更近）。
   - 收益：删 2 B `MOV`，每处 **−2 B**。
   - 实测 **2 处**：`main.c` 行 70–71 `MOV r1, r0; CBZ r1, .L_SystemClock_Config_6`、
     行 84–85 `MOV r2, r0; CBZ r2, .L_SystemClock_Config_8`。
3. **R9 地址增量折叠**：`ADD rD, rX, #imm` 之后、rD 被重定义前，rD 只以
   `[rD]`/`[rD, #0]` 作基址做字访存（`LDR`/`STR`），且 rD 最后使用后 dead →
   删 `ADD`，各访存改 `[rX, #off+imm]`。
   - 条件：imm ∈ (0, 124] 且 4 的倍数；直线区域内无 CALL/RET/屏障/无条件
     分支、无被引用标签、无对齐指令；rX 不被改写（rX==rD 时除外）；每个
     折叠后的访存宽度按真实编码估算（低基址 offset ≤ 124 → 2 B，否则 4 B）
     且总收益 > 0；LDR 目的为 rD 时视为重定义并在此终止扫描。
   - 实测 **4 处**：
     - `main.c` 行 66–68 `ADD r1, r0, #24`(4 B) + `STR r2, [r1]` → `STR r2, [r0, #24]`，**−4 B**；
     - `stm32f4xx_hal_dma_ex.c` 行 141–143 `ADD r5, r5, #16`(2 B) + `STR r0, [r5, #0]` → `STR r0, [r5, #16]`，**−2 B**；
     - `stm32f4xx_hal_dma_ex.c` 行 863–866 `ADD r1, r7, #20`(4 B) + `LDR r0, [r1]` + `STR r0, [r1, #0]` → `[r7, #20]`，**−4 B**；
     - `stm32f4xx_hal_dma_ex.c` 行 889–891 `ADD r1, r8, #52`(4 B) + `STR r0, [r1, #0]` → `STR r0, [r8, #52]`(4 B，高基址)，**−2 B**。
4. **R3 放宽（既有字面量 PUSH/POP 往返消除）**：允许区域入口标签被分支引用。
   - 原实现要求被删的 `LDR` 行无被引用标签、且区域外无分支指向区域内任何项；
     实际 `dma_ex` 剩余两组（`HAL_DMAEx_MultiBufferStart_IT` 行 536–537/580–581
     与 825–826/851–852）的入口标签 `_268`/`_472` 被前向 `BLS` 引用，被误跳过。
   - 放宽条件：入口标签只允许「只被分支引用」（`br_only`，删除的 LDR 行仍
     保留标签行，改写后落到区域第一条指令，语义等价）；区域外分支只允许指向
     入口项 i（不允许指向 i+1..q）；其余原条件（rA 在入口 dead、无 CALL/sp/
     其它 PUSH/POP、区域内后继闭合、字面量池在 POP 之后、rB 低寄存器）不变。
   - 收益：每处删 2 条指令、`POP`→`LDR` 同宽，**−4 B**，共 **2 处 −8 B**。
5. **R10 常量移位改 2-op 标志移位**：`MOV rT, #imm` + `LSL rD, rT, rM`
   （rT、rD、rM 低寄存器，rD ≠ rM，rT 在移位后 dead，标志在移位后 dead）
   → `MOV rD, #imm` + `LSLS rD, rM`。
   - 条件：两行均无被引用标签；imm ∈ 0..255；若 rM 为高寄存器，允许向前
     查找同值的低寄存器副本 `MOV rL, rM`/`MOV rM, rL`（直线区域内，中间无
     写 rL/rM、无 CALL/RET/屏障/无条件分支、无被引用标签），用 rL 替换 rM。
   - 收益：`MOV`(2 B) + `LSL.W`(4 B) → `MOV`(2 B) + `LSLS`(2 B)，每处 **−2 B**。
   - 实测 **2 处**：`stm32f4xx_hal_gpio.c` 行 21–22 `MOV r3, #1; LSL r4, r3, r6`
     （r6 低）与行 244–245 `MOV r3, #1; LSL r4, r3, r10`（r10 高，经行 240
     `MOV r7, r10` 取低寄存器 r7 → `LSLS r4, r7`）。

**合计预期**：指令 −10、代码 −32 B（12,156 → **12,124**）、文本以实测为准；
5 个 TU 变化，逐 TU 预期：

| TU | 规则 | 指令变化 | 代码变化 |
| --- | --- | ---: | ---: |
| `stm32f4xx_hal_dma_ex.c` | R3×2、R9×3 | −7 | −16 |
| `main.c` | R8×2、R9×1 | −3 | −8 |
| `stm32f4xx_hal_gpio.c` | R10×2 | 0 | −4 |
| `stm32f4xx_hal_flash.c` | R7×1 | 0 | −2 |
| `stm32f4xx_hal_flash_ex.c` | R7×1 | 0 | −2 |
| 合计 | — | **−10** | **−32** |

### 2.3 已评估但未选入（记录为后续候选）

- `dma_ex` 的 `MOVW r11, #1024` + 10×`SUBS r7, r7, r11` + `CMP r7, r11`：
  改立即数净收益仅 −2 B（`CMP` 2 B→4 B，`PUSH/POP` 因 r8–r10 仍在仍为 4 B），
  风险收益比差，暂缓。
- 高寄存器（r8–r12）引起的 4 字节编码共 112 条（rcc 11、dma_ex 10、dma 10、
  gpio 4 等）：属寄存器分配层，S192/S193/S199 已做过改名/降级，本批不做。
- `CMP rX, #0; Bcc` 残留 5 条：3 条已是 2 B `CMP` 无收益，2 条已被 R7 覆盖。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**，R7–R10 与 R3 放宽并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`），
   运行位置仍为 `ark_tidy_text`（`arm_emit` 文本 pass 链 `ark_chainpred_text`
   之后）。`-fno-opt-tidy` 仍保证 **off-is-off**：与 S219 OFF 臂逐字节相同。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     `docs/S220TIDY*.md`；不改 config/main/预设/`Makefile` 旗标表。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2`：预期 **4,898 指令 / 12,124 代码字节 / 文本实测回填**；
     硬目标 **代码 ≤ 12,124 B 且严格小于 12,156 B**。
   - 仅 §2.2 表列 5 个 TU 变化（逐 TU 变化与表一致，允许 ±2 B/单元的编码
     宽度偏差，须在 §6 记录）；其余 90 个 TU 的 `-c` 对象与 `-S` 文本逐字节
     不变。
   - 每处变换只允许 §2.2 所列规则形状的行变化，不得出现规则外的指令改写、
     寄存器重编号或新常量。
3. **语义**：只允许 §2.2 所列 R7–R10 与 R3 放宽；每条都做保守合法性检查
   （活跃性、标签引用、分支/调用/对齐屏障、宽度估算），不满足即放弃；不得
   改地址、硬编码函数名/偏移、关闭其它 pass、改夹具期望值凑数；不修既有
   语义缺陷。
4. **测试与 pin**：`tests/run_tidy_tests.py` 按实测刷新 `ON_PIN`、
   `CHANGED`（含 ON 文本 sha256）、`SHAPE`、`GOAL` 及文档头注释；OFF pin
   必须不变；断言逻辑不改。负夹具新增/保持 R7–R10 边界形状（高寄存器
   CMP 前有 MOV 被分支绕过、MOV+CBZ 的 rA 分支后仍活跃、ADD 折叠区间有
   CALL/被引用标签/rX 被写、MOV #imm+LSL 标志活跃或 rM==rD），两臂文本与
   返回值相同（有 unicorn 时执行）。
5. **局部回归（全量 `make test` 须另行请示）**：`tests/run_tidy_tests.py`、
   `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_reload_tests.py`；其余脚本若因
   同一变换失败，只允许按其 pin 实测值刷新且不得改断言逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自编码宽度退宽或某候选
   因保守检查被跳过；必须：总代码 ≤ 12,124 B、仅 §3.2 表内 5 个 TU 变化、
   在 §6 如实报偏差与归因；不得回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告（基线 104 警告）；工作区既有未
   提交 WIP 文件保持原样（不提交、不回滚、不删除）；不删任何文件；不新建
   分支；逐文件 `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `ark_tidy_text` 段新增 `tdy_rule_r7`、`tdy_rule_r8`、
   `tdy_rule_r9`、`tdy_rule_r10`（均接收 `TlfCtx*`、`TlfFn*`、`del` 与 `rec`
   宽度表），在 `tdy_rule_r3` 之前/之后按固定顺序调用；仅对无 IT 且解析成功
   的函数生效。
2. 放宽 `tdy_rule_r3`：入口标签用 `tdy_lab_br_only`，区域外分支只禁止指向
   `(i, q]`。
3. 宿主构建 → 用 95 TU 测量脚本重测 ON/OFF → 刷新 `tests/run_tidy_tests.py`
   的 pin/shape/负夹具 → 局部回归 → 回填 §5/§6/§7 → 逐文件提交、推送 →
   交付体积对比（GCC 13.2.1 / armcc 5.06u7）。

---

## 5. 实现记录与实测读数

### 5.1 实现位置

全部改动在 `src/backend/arm/backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY`
段内，不新增旗标或开关：

- 新增 `tdy_rule_r7`、`tdy_rule_r8`、`tdy_rule_r9`、`tdy_rule_r10` 与辅助
  函数 `tdy_live_at` / `tdy_live_after`（只服务 R8/R9 的局部活跃性，
  不修改全局 `tlf_analyze`）、`tdy_mem_base_off`、`tdy_word_access_w`、
  `tdy_low_copy_of`、`tdy_lab_br_only`；`TlfFn` 增加 `name[128]`，
  新增 `g_tlf_retmask[]` / `tlf_note_retmask` / `tlf_retmask_of` 记录
  每个已解析函数的返回寄存器掩码，供 R8/R9 的跨调用活跃性使用。
- `tdy_rule_r3` 放宽：入口标签改用 `tdy_lab_br_only`，区域外分支只禁止
  指向 `(i, q]`（入口 i 允许被分支引用），区域内部仍要求
  `tdy_lab_unref`。
- 无 IT 函数上的调用顺序固定为
  `r7, r8, r9, r10, r1, r2, r5, r6a, r6b, r3`（R7–R10 先于旧规则，避免
  旧规则改写后形状消失）；含 IT 的函数仍只跑 R2/R6b。

### 5.2 95 TU 读数

| 口径 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 82 显式旗标 + `-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |
| ON（`-O2`，含 tidy） | 4,897 | 12,124 | 199,995 |
| 差值 | −26 | −68（−0.56%） | −524 |

- OFF 与 S218/S219 OFF pin 逐字节一致，off-is-off 保持。
- ON 代码 12,124 B 正好等于硬目标；比 S219 的 12,156 B 再省 32 B；
  比 GCC 13.2.1 的 12,220 B 少 96 B（0.9921×，−0.79%）；
  armcc 5.06u7 为 13,920 B（0.8710×，−12.9%）。
- 逐 TU：10 个 TU 文本变化，其中 8 个代码字节变化；其余 85 个 TU 的
  `-c` 对象代码字节与 `-S` 文本逐字节不变。所有变化单元的函数集合与
  标签集合保持不变；无单元在指令数或代码字节上增长。

| TU | OFF 指令/代码/文本 | ON 指令/代码/文本 |
| --- | --- | --- |
| `main.c` | 65 / 180 / 2,180 | 62 / 172 / 2,138 |
| `stm32f4xx_hal_cortex.c` | 318 / 800 / 12,849 | 317 / 800 / 12,822 |
| `stm32f4xx_hal_dma_ex.c` | 484 / 1,132 / 25,555 | 473 / 1,108 / 25,406 |
| `stm32f4xx_hal_exti.c` | 241 / 568 / 8,532 | 241 / 564 / 8,523 |
| `stm32f4xx_hal_flash.c` | 333 / 828 / 12,872 | 332 / 824 / 12,842 |
| `stm32f4xx_hal_flash_ex.c` | 370 / 912 / 12,913 | 368 / 908 / 12,876 |
| `stm32f4xx_hal_gpio.c` | 351 / 872 / 10,241 | 351 / 868 / 10,234 |
| `stm32f4xx_hal_pwr_ex.c` | 118 / 312 / 6,690 | 117 / 312 / 6,655 |
| `stm32f4xx_hal_rcc.c` | 725 / 1,844 / 26,091 | 720 / 1,832 / 25,943 |
| `stm32f4xx_ll_utils.c` | 274 / 696 / 11,126 | 272 / 688 / 11,086 |

（文本列单位为 `-S` 输出字节数；ON 文本 sha256 已写入
`tests/run_tidy_tests.py` 的 `CHANGED` 表。）

### 5.3 各规则命中

- **R7（高寄存器 CMP 降级）2 处**：`stm32f4xx_hal_flash.c`
  `MOV r9, r0; CMP r9, #0` → `CMP r0, #0`；`stm32f4xx_hal_flash_ex.c`
  `MOV r10, r0; CMP r10, #0` → `CMP r0, #0`。
- **R8（复制后零分支消 MOV）3 处**：`main.c` 2 处（`MOV r1, r0;
  CBZ r1, .L_SystemClock_Config_6`、`MOV r2, r0; CBZ r2, ..._8`）；
  `stm32f4xx_hal_flash_ex.c` 额外 1 处（`MOV r7, r0; CBNZ r7,
  .L_FLASH_OB_UserConfig_0` → `CBNZ r0, ...`）。
- **R9（地址增量折叠）4 处**：`main.c` 1 处（`ADD r1, r0, #24` +
  `STR r2, [r1]` → `STR r2, [r0, #24]`）；`stm32f4xx_hal_dma_ex.c`
  3 处（`ADD r5, r5, #16`、`ADD r1, r7, #20`、`ADD r1, r8, #52` 各自
  折叠进 `[r5, #16]`、`[r7, #20]`、`[r8, #52]`）。
- **R10（常量移位改 2-op 标志移位）5 处**：`stm32f4xx_hal_gpio.c`
  2 处（`MOV r3, #1; LSL r4, r3, r6` → `MOV r4, #1; LSLS r4, r6`，
  以及经 `MOV r7, r10` 取低寄存器副本的 `LSL r4, r3, r10` →
  `LSLS r4, r7`）；`stm32f4xx_hal_exti.c` 额外 3 处（均为低寄存器 rM：
  `MOV r4, #1; LSL r3, r4, r0` ×2、`MOV r1, #1; LSL r2, r1, r0` ×1）。
- **R3 放宽命中 2 处**：`stm32f4xx_hal_dma_ex.c` 的
  `HAL_DMAEx_MultiBufferStart_IT` 两组字面量 `PUSH/POP` 往返；入口标签
  `.L_HAL_DMAEx_MultiBufferStart_IT_10` 被前向 `BNE ..._10` 引用，经
  `tdy_lab_br_only` 放宽后命中（合计 −8 B）。

### 5.4 文本形状 pin

`tests/run_tidy_tests.py` 的 `SHAPE` 覆盖 10 个变化单元的关键计数
（OFF/ON），例如：`main.c` 的 `CBZ r0, ..._6` 0→1 / `CBZ r1, ..._6`
1→0、`STR r2, [r0, #24]` 0→1 / `ADD r1, r0, #24` 1→0；`dma_ex` 的
`PUSH {r0}` 4→0、`POP {r1}` 4→0、`LDR r1, .Llit_ps_5` 3→5；`exti` 的
`MOV r4, #1` 5→3、`LSLS r3, r0` 0→2；`flash` 的 `CMP r9, #0` 1→0 /
`CMP r0, #0` 0→1；`flash_ex` 的 `CMP r10, #0` 1→0、`CBNZ r7, ...` 1→0、
`CBNZ r0, ...` 0→1；`gpio` 的 `LSL r4, r3, r6` 1→0、`LSLS r4, r6` 0→1、
`LSLS r4, r7` 0→1；`ll_utils` 的 `CMP r3, #49152` 1→0、
`AND r3, r4, #49152` 2→1；以及 `cortex`/`pwr_ex` 的 `B .Ltailfold_*`
重定向、`rcc` 的分支重定向计数。逐条期望值均来自实测 OFF/ON 汇编。

### 5.5 负夹具与局部验证

- 负夹具合并 12 个边界函数：原有 6 个（`vol_dup`、`big_imm`、
  `big_movw`、`same_mask_twice`、`mask_changes`、`tail_chain`）加 R7–R10
  边界 6 个：`r7_imm300`（`MOV r9, r0; CMP r9, #300`，imm>255 拒绝）、
  `r8_live`（`MOV r4, r0; CBNZ r4` 后 r4 仍被使用）、`r9_rx`（折叠区间内
  rX 被写）、`r9_call`（区间内 `ADD r6, r4, #16` 后接 `BL helper_big`）、
  `r9_lab`（被引用循环标签 + rD 重定义）、`r10_rtlive`（`MOV r1, #3;
  LSL r2, r1, r0` 后 r1 仍活跃）。两臂汇编文本与代码字节逐字节相同，
  unicorn 执行返回值、512 B 快照与 sp 相同。
- 局部回归（宿主 gcc 构建 cropped 版本时使用 i686 mingw32 gcc）：
  - `tests/run_tidy_tests.py`：全部检查通过（含 95 TU 两臂、cropped
    `-DARKCC_FEATURE_OPT_TIDY=0` 拒绝旗标与 OFF pin 校验）。
  - `tests/run_reload_tests.py`：通过（3 项 skip，其中 cropped build
    skip 为既有依赖问题，见 §7）。
  - `tests/run_o2preset_tests.py`：刷新 ON/OFF/O2nofold/noinline1/
    nodeadload/noreload 总 pin 与 9 个变化单元 pin、sha256 后通过
    （1 项 cropped build skip，见 §7）。
  - `tests/run_opreset_tests.py`：刷新 O2/O3/O2nofold/O1all pin 后通过。
  - `tests/run_chainpred_tests.py`：刷新 CROP_PIN 后通过。

---

## 6. 判据修订与偏差说明

§3.2 的期望值保持原样，未回改；以下为实测相对期望的偏差与归因：

1. **总指令 4,897 比预期 4,898 少 1**：来自 `stm32f4xx_hal_flash_ex.c` 额外
   命中的 1 处 R8（`MOV r7, r0; CBNZ r7` → `CBNZ r0`，相对 OFF −2 条指令，
   S219 为 −1）；总代码 12,124 B 正好等于硬目标，未越界。
2. **变化单元 10 个（预期 5 个）**：`cortex`/`pwr_ex`/`rcc`/`ll_utils`
   4 个来自 S219 既有规则，其 ON 文本/代码相对 S219 ON 未变（只是相对 OFF
   仍计入变化表）；`flash`/`flash_ex` 的 R7 与额外 R8、`exti` 的额外 R10
   为本批新命中；`main`/`dma_ex`/`gpio` 与 §2.2 表一致。相对 S219 ON，
   本批代码净变化 −32 B 全部来自 `main`(−8)、`dma_ex`(−16)、`gpio`(−4)、
   `exti`(−4)。
3. **`stm32f4xx_hal_flash.c` 的 R7 命中不改变代码/文本字节**：
   `CMP r9, #0` → `CMP r0, #0` 寄存器名等长，且 2 B 被后续 `.align 4`
   字面量池吸收；仍相对 OFF 计入变化单元。
4. **`stm32f4xx_hal_flash_ex.c` 除 R7 外还命中 1 处 R8**：指令相对 OFF
   −2（预期 −1），代码 908 B 不变（对齐吸收），文本 −37 B（预期表未列）。
5. **`stm32f4xx_hal_exti.c` 被 R10 额外命中 3 处**（均为低寄存器 rM），
   相对 OFF 代码 −4 B、指令 0，§2.2 预期表未列该单元。
6. **R9 入口标签实现细化**：§2.2 文字写「无被引用标签」，但同一节把
   `dma_ex` 行 889–891（入口标签被 `BNE ..._10` 引用）列为期望命中；
   实现采用与 R3 同构的 `tdy_lab_br_only`（入口标签允许只被分支引用，
   区域内仍须 `tdy_lab_unref`）。分支落到被删 `ADD` 的标签会自然落到
   后续指令，且 r1 在入口已 dead，语义保持；该细化已在本批验证中确认
   命中。
7. **负夹具边界形状的取舍**：在当前 codegen 下，`noinline` 属性未实现，
   小函数会被内联；常量左移的 C 写法又会被基线既有的
   `const << var` 变换干扰，因此未能从自然 C 构造出「R7 的 MOV 被分支
   绕过」与「R10 的 rM==rD / 标志活跃」两个精确形状。本批用可构造且
   合法的边界覆盖：R7 以 imm>255 拒绝、R8 以结果存活拒绝、R9 以 rX
   被写 / 区间含 CALL / 被引用标签拒绝、R10 以移位量寄存器移位后存活
   拒绝；这些边界在两臂均保持逐字节相同。此差异如实记录，不视为规则
   缺陷。

---

## 7. 未做与限制

- **未跑全量 `make test`**：改动会使既有 fingerprint 失效，按约定须另行
  请示；本批只跑了 §3.5 的局部回归。
- **结论范围**：只对这 95 TU、这组 `-O2` 旗标与当前 codegen 成立；
  `-O0`/`-O1` 或其它目标上的收益未测。
- **既有依赖未修**：`tidy` 段引用了定义在 `ARKCC_FEATURE_OPT_RELOAD`
  保护内的 `rl_*` 解析函数与定义在 chainpred 保护内的
  `ark_brnext_sweep_text`（S219 即如此），因此 `-DARKCC_FEATURE_OPT_RELOAD=0`
  以及同时关 `INLINE1/DEADLOAD/RELOAD` 的 cropped 构建无法编译，对应
  cropped 检查在 gcc 可用时表现为 skip 而非 pass；本批未改该结构。
- **既有语义缺陷未修**：常量 `k << var` 的代码生成异常（可能生成
  `var << const` 形状）为基线既有行为，OFF/ON 相同，不在本批范围；
  负夹具已避开依赖该表达式。
- **负夹具未覆盖的精确形状**：见 §6 第 7 条。
- **工作区**：既有未提交 WIP 文件保持原样，未删除任何文件，未新建分支。
