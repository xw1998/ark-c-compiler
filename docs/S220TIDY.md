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

（实现与局部验证后回填）

---

## 6. 判据修订与偏差说明

（实现与局部验证后回填）

---

## 7. 未做与限制

（实现与局部验证后回填）
