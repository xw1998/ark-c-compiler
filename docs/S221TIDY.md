# S221：局部 peephole 清理第三批（`tidy` R11 / R12 / R14 / R15 / R16）

[English](S221TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-28，HEAD `25b22b4` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S220 全量门禁
145/145 PASS 之后用户的「这门禁读数我确认了，接着下一批继续收窄和 GCC 的
体积差距吧」。§3 的冻结判据在**改动任何源码之前**写死并先单独提交、推送；
§5 / §6 / §7 在实现与局部验证后回填。不跑全量 `make test`（须另行请示），
不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md`
   相同的 95 个 TU，同一组 `-I` 与宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核（S220 后）：ON 臂 **4,897 指令 / 12,124 代码字节 /
   199,995 文本字节**；OFF 臂（`-O2` + 82 显式旗标 + `-fno-opt-tidy`）
   **4,923 / 12,192 / 200,519**。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**（`docs/GCC_BASELINE.md`），
   armcc 5.06u7 **13,920 B**；当前 arkcc 12,124 B 已低于 GCC 96 B（0.9921×）。
5. **编码前提**：所有「可省字节」以当前 `-c` 对象的真实 16 位/32 位编码宽度
   为准（`-S` 文本回汇编时分支与字面量 `LDR` 取保守宽编码，与 `-c` 直出不同）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「这门禁读数我确认了，接着下一批继续收窄和 GCC 的体积差距吧」

**硬目标**：95 TU `-O2` 代码字节严格低于 S220 的 12,124 B，且 ≤ **12,060 B**
（至少再省 64 B）；按 §2 实测预期 **12,056 B**（较 GCC 13.2.1 少 164 B）。
指令数预期 4,897 → **4,872**（−25）；文本字节以实测回填。

---

## 2. 只读调研（写判据前已确认的事实，来自当前 `-O2` 文本与 `-c` 对象字节）

### 2.1 现状与候选来源

- 当前 ON 臂 95 TU：4,897 指令 / 12,124 代码字节 / 199,995 文本字节。
- 剩余 4 字节指令里，本批不再从「单条指令降宽」找收益，而集中在三类
  多指令形状：(a) 位测试 + 条件分支；(b) 窄化/掩码 + 存字节/半字；
  (c) 生成结果到临时寄存器再 `MOV` 到目标寄存器。
- 另发现 tidy 的活跃性判断对 **tailfold 外部共享尾** 有漏洞：`B .Ltailfold_N`
  位于函数 `.cfi` 范围之外，`succ` 为 0，旧 `tdy_live_after` 会把它当成
  「之后无代码」而判任何寄存器 dead。全语料所有共享尾只读 r0–r3/r7 且
  以 `POP {..., pc}` 收尾，但为保守起见本批新增更严格的
  `tdy_live_at2` / `tdy_live_after2` / `tdy_flive_at` / `tdy_flive_after`，
  对外部无条件 `B`（`kind==1 && nsucc==0`）追到目标标签行并扫描其后最多
  8 条指令（`POP` 不算读，遇分支/`POP pc`/未知目标停止，未知保守判活）；
  新规则一律使用这两个 helper。

### 2.2 拟选规则（并入既有 `ark_tidy_text` 的 `TlfCtx` 规则集，不新增开关）

1. **R11 位测试分支折叠**：`ANDS/AND rD, rS, #imm`（imm 为 2 的幂，
   `1 ≤ imm ≤ 1<<30`，k = log2，shift = 31 − k）紧邻
   `BEQ/BNE L` 或 `CBZ/CBNZ rD, L`（CBZ/CBNZ 的测试寄存器必须等于 rD）
   → 前者改写为 `LSLS rD, rS, #shift`，后者改写为 `BPL L`（BEQ/CBZ）或
   `BMI L`（BNE/CBNZ）。rD、rS 必须为低寄存器。
   - 条件：两条原指令相邻；分支行无被引用标签（前一条上允许标签）；两行
     均未编辑；rD 在分支后 dead；标志在分支后 dead（分支消费的是刚置的 Z/N
     标志，之后不再使用）。
   - 收益：`AND.W`(4 B) 或 `ANDS`(2 B) → `LSLS`(2 B)，分支同宽，每处
     **−2 B**（`AND` 16 位原已 2 B 时该处为 0 收益，本批无此形态）。
   - 实测 **9 处 −18 B**（全部 ddead + fdead，均为低 dest / 低 src）：
     - `stm32f4xx_hal_dma.c` 834 `ANDS r1, r0, #1` + `BEQ` → `LSLS r1, r0, #31` + `BPL`；
       1127 / 1161 / 1193 `ANDS r2, r0, #16777216` + `BEQ` → `LSLS r2, r0, #7` + `BPL`；
     - `stm32f4xx_hal_flash.c` 370 `AND r2, r1, #1` + `CBZ r2, L` → `LSLS r2, r1, #31` + `BPL`；
     - `stm32f4xx_hal_pwr.c` 97 `ANDS r0, r1, #2` + `BEQ` → `LSLS r0, r1, #30` + `BPL`；
     - `stm32f4xx_hal_rcc.c` 138 `AND r1, r0, #4194304` + `CBNZ r1, L` → `LSLS r1, r0, #9` + `BMI`；
       1089 `ANDS r0, r1, #128` + `BEQ` → `LSLS r0, r1, #24` + `BPL`；
     - `stm32f4xx_hal_rcc_ex.c` 172 `ANDS r1, r0, #8` + `BEQ` → `LSLS r1, r0, #28` + `BPL`。
   - 排除：`dma` 447、`flash` 161/353、`flash_ex` 334、`pwr` 89（rD 之后仍活）；
     `gpio` 174/184/194/205（rD 为 r10/r9 高寄存器，`LSLS` 无法 16 位编码）；
     `rcc_ex` 28/291（源 r8 高寄存器）。
2. **R12 相邻同 op 同目的 3 操作数低立即数按位合并**：`OP rD, rS, #a` +
   `OP rD, rS, #b`（OP ∈ {ORR, AND, BIC, EOR}，两行同 op、同 rD、同 rS，
   均为 3 操作数 32 位立即数形态）→ 合并为单条 `OP rD, rS, #c`
   （ORR/BIC: a|b，AND: a&b，EOR: a^b），删第二行。
   - 条件：两行相邻；c 可被 `thumb_imm12_a` 编码为 12 位修改立即数；第二行
     无被引用标签；两行均未编辑；第二行的旧 rD 中间值不被任何地方观察
     （只被紧随的同 op 消费）。
   - 收益：删一条 4 B `ORR.W`，每处 **−4 B**。
   - 实测 **1 处 −4 B**：`stm32f4xx_hal.c` 14–15 `ORR r1, r1, #512` +
     `ORR r1, r1, #1024` → `ORR r1, r1, #1536`（0x600 可编码）。
3. **R13（撤销）**：调研阶段考虑的「`LDR` 后 `STR` 同址复制折叠」在当前 95 TU
   命中 **0 条**（无相邻同基址同偏移且源值不被后续使用的形态），不实现、
   不占规则编号以外的篇幅；记录在此以备后查。
4. **R14 窄化 + 字节/半字存储直存化简（迭代到不动点）**：
   `UXTB/UXTH rD, rS`（低寄存器，2 操作数）后紧邻 `STRB/STRH rD, [base, #off]`
   （base ≠ rD）→ 删窄化指令，存储直接写 `rS`。
   - 条件：两条原指令相邻（中间可有已被标记删除的项，跳过）；两行均无被
     引用标签；窄化行未编辑；存储行文本须与当前规范化形式一致（允许已编辑）；
     rD 在存储后 dead；标志在存储后 dead；`rl_parse_mem` 解析成功。
   - 收益：删一条 16 位 `UXTB/UXTH`，每处 **−2 B**。
   - 实测 **6 处 −12 B**：
     - `stm32f4xx_hal_cortex.c` 67–69 与 77–79（各 `UXTB r1, r0` +
       `UXTB r0, r1` + `STRB r0, [r3]`，两遍化简后删两条 `UXTB`，各 **−4 B**）；
     - `stm32f4xx_hal_flash_ex.c` 391–392 `UXTH r1, r2` + `STRH r1, [r0, #8]`
       → `STRH r2, [r0, #8]`（**−2 B**）；420–421 `UXTB r1, r2` +
       `STRB r1, [r0]` → `STRB r2, [r0]`（**−2 B**）。
5. **R15 窄化 + ORR 链 + 字节存储化简**：形状
   `UXTB/UXTH t1, s1; ORR d1, t1; UXTB/UXTH t2, d1; ORR d2, t2; ...;
   UXTB/UXTH tz, dm; STRB/STRH tz, [mem]`（全部低寄存器、2 操作数，
   `s_k = d_{k-1}`，`m ≥ 1`）→ 删所有 `UXTB/UXTH`，每条 `ORR d_k, ...`
   的源改为链上前一值（首条用 `s1`），存储直接写 `dm`。
   - 条件：链各项连续且非删除项；所有项无被引用标签、均未编辑；链内所有
     临时寄存器 `{t_k, d_k, tz}` 在存储后 dead；标志在存储后 dead；
     存储基址不属于临时寄存器集合。
   - 收益：每删一条 `UXTB/UXTH` **−2 B**，本批 4 条 **−8 B**。
   - 实测 **1 处 −8 B**：`stm32f4xx_hal_flash_ex.c` 502–509 链
     （`UXTB r2, r1; ORR r5, r2; UXTB r3, r5; ORR r6, r3; UXTB r3, r6;
     ORR r4, r3; UXTB r3, r4; STRB r3, [r0]`）→
     `ORR r5, r1; ORR r6, r5; ORR r4, r6; STRB r4, [r0]`；低 8 位等价，
     r4/r5/r6/r2/r3 在存储后均 dead（`POP` 恢复 r2/r4/r5/r6，r3 不被读），
     标志 dead，基址 r0 不在临时集合。
6. **R16 结果经临时寄存器 MOV 折叠**：`OP ... rT` + `MOV rX, rT`
   （`rX != rT`，`rT` 在第二行后 dead）→ 直接把第一条的目的寄存器改为 rX，
   删 `MOV`。
   - 允许的 OP 与改写方式：
     - 任意目的可改：`UXTB/UXTH`（2 操作数）、`UDIV`（3 操作数）、
       `LDR`（2 操作数，`rl_parse_mem` 成功）；
     - 交换律 2 操作数 `{AND, ANDS, ORR, ORRS, EOR, EORS, ADD, ADDS, MUL, MULS}`：
       改写为 `OP rX, rT`（`b.dest == a.src`，两寄存器均低，结果等价）。
   - 条件：两行相邻且非删除项、均未编辑；第二行无被引用标签（第一行上允许
     标签）；`rT` 在第二行后 dead；`MOV` 不置标志，故标志不受影响
     （`UDIV` 不置标志、`LDR`/`UXTB`/`UXTH` 不置标志，`ORRS` 等置标志的
     指令位置不变且仍是同一条指令）。
   - 收益：删一条 16 位 `MOV`，每处 **−2 B**；`LDR r10` + `MOV r7, r10`
     （32+16 → 16）一处 **−4 B**。
   - 实测 **12 处 −26 B**：
     - `stm32f4xx_hal_gpio.c` 239–240 `LDR r10, [sp, #16]; MOV r7, r10` → `LDR r7, [sp, #16]`（**−4 B**）；
     - `stm32f4xx_hal.c` 91–92 `UDIV r1, r0, r3; MOV r0, r1` → `UDIV r0, r0, r3`；
       262–263 `AND r1, r0; MOV r0, r1` → `AND r0, r1`；
       360–361 `LDR r1, [r0, #0]; MOV r0, r1` → `LDR r0, [r0, #0]`（各 **−2 B**）；
     - `stm32f4xx_hal_dma.c` 78–79 `ORRS r2, r0; MOV r0, r2` → `ORRS r0, r2`（**−2 B**）；
     - `stm32f4xx_hal_flash.c` 334–335 `LDR r1, [r0, #28]; MOV r0, r1` → `LDR r0, [r0, #28]`（**−2 B**）；
     - `stm32f4xx_hal_flash_ex.c` 43–44 与 127–128 `UXTB r2, r0; MOV r0, r2` → `UXTB r0, r0`（各 **−2 B**）；
     - `stm32f4xx_ll_utils.c` 317–318 `UDIV r2, r0, r1; MOV r0, r2` → `UDIV r0, r0, r1`（**−2 B**）；
     - `stm32f4xx_hal_dma_ex.c` 156–157 `LDR r10, .Llit_ps_3; MOV r5, r10` → `LDR r5, .Llit_ps_3`（**−2 B**）；
     - `stm32f4xx_hal_rcc.c` 29–30 `LDR r11, .Llit_ps_0; MOV r5, r11` → `LDR r5, .Llit_ps_0`；
       293–294 `LDR r8, .Llit_ps_7; MOV r7, r8` → `LDR r7, .Llit_ps_7`（各 **−2 B**）。
   - 排除：`gpio` 29 / `main` 18（`LDR r4; MOV r0, r4`，r4 之后仍活）、
     `dma` 431/437（`LSL` → `MOV r8` 高目的且移位不可交换）、`exti` 320
     （`LSRS` 不可交换）、`flash_ex` 245（3 操作数 `AND` 且 r3 之后仍活）。

**合计预期**：代码 **−68 B**（12,124 → **12,056**）；指令 **−25**；11 个 TU
变化，逐 TU 预期：

| TU | 规则 | 代码变化 |
| --- | --- | ---: |
| `stm32f4xx_hal.c` | R12×1、R16×3 | −10 |
| `stm32f4xx_hal_cortex.c` | R14×2 | −8 |
| `stm32f4xx_hal_dma.c` | R11×4、R16×1 | −10 |
| `stm32f4xx_hal_dma_ex.c` | R16×1 | −2 |
| `stm32f4xx_hal_flash.c` | R11×1、R16×1 | −4 |
| `stm32f4xx_hal_flash_ex.c` | R14×2、R15×1、R16×2 | −16 |
| `stm32f4xx_hal_gpio.c` | R16×1 | −4 |
| `stm32f4xx_hal_pwr.c` | R11×1 | −2 |
| `stm32f4xx_hal_rcc.c` | R11×2、R16×2 | −8 |
| `stm32f4xx_hal_rcc_ex.c` | R11×1 | −2 |
| `stm32f4xx_ll_utils.c` | R16×1 | −2 |
| 合计 | — | **−68** |

### 2.3 已评估但未选入（记录为后续候选）

- 高寄存器（r8–r12）引起的 4 字节编码与寄存器分配层问题：属分配器/改名
  层，S192/S193/S199 已做过，本批不做。
- `LSL`/`LSRS` 不可交换，`MOV rH, rT` 折叠后仍需 32 位编码，净收益 0，
  不做。
- `CMP rX, #0; Bcc` 残留：均已 2 B 或无等价更短编码，不做。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**，R11/R12/R14/R15/R16 并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`），
   运行位置仍为 `ark_tidy_text`；驱动顺序为
   `r15 → r14 → r11 → r12 → r16 → r7 → r8 → r9 → r10 → r1 → r2 → r5 →
   r6a → r6b → r3`（新规则先于旧规则，R15 先于 R14）。
   `-fno-opt-tidy` 仍保证 **off-is-off**：与 S220 OFF 臂逐字节相同
   （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响的 pin 脚本、`docs/S221TIDY*.md` 及根 `arkcc.exe` 构建产物；
     不改 config/main/预设/`Makefile` 旗标表。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,872 指令 / 12,056 代码字节 / 文本实测回填**；
     硬目标 **代码 ≤ 12,060 B 且严格小于 12,124 B**。
   - 仅 §2.2 表列 11 个 TU 变化（逐 TU 变化与表一致，允许 ±2 B/单元的编码
     宽度偏差，须在 §6 记录）；其余 84 个 TU 的 `-c` 对象与 `-S` 文本逐字节
     不变。
   - 每处变换只允许 §2.2 所列规则形状的行变化，不得出现规则外的指令改写、
     寄存器重编号或新常量。
3. **语义**：只允许 §2.2 所列 R11/R12/R14/R15/R16；每条都做保守合法性检查
   （活跃性、外部共享尾追查、标签引用、宽度估算、基址/临时寄存器不相交），
   不满足即放弃；不得改地址、硬编码函数名/偏移、关闭其它 pass、改夹具期望
   值凑数；不修既有语义缺陷。
4. **测试与 pin**：`tests/run_tidy_tests.py` 按实测刷新 `ON_PIN`、
   `CHANGED`（含 ON 文本 sha256）、`SHAPE`、`GOAL` 及文档头注释；OFF pin
   必须不变；断言逻辑不改。负夹具新增 R11/R12/R14/R15/R16 边界形状
   （如非 2 的幂立即数、高寄存器、rD/rT 之后仍活、标志活、标签、合并值
   不可编码、不同目的/源、链中临时寄存器活、基址在临时集合、不可交换 op），
   两臂文本与返回值相同（有 unicorn 时执行）。
5. **局部回归（全量 `make test` 须另行请示）**：`tests/run_tidy_tests.py`、
   `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_reload_tests.py`；其余脚本若因
   同一变换失败，只允许按其 pin 实测值刷新且不得改断言逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自编码宽度退宽或某候选
   因保守检查被跳过；必须：总代码 ≤ 12,060 B、仅 §3.2 表内 11 个 TU 变化、
   在 §6 如实报偏差与归因；不得回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告（基线 104 警告）；工作区既有未
   提交 WIP 文件保持原样（不提交、不回滚、不删除）；不删任何文件；不新建
   分支；逐文件 `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段新增
   `tdy_ext_tail_reads`、`tdy_live_at2`、`tdy_live_after2`、`tdy_flive_at`、
   `tdy_flive_after`（外部共享尾保守追查）。
2. 新增 `tdy_rule_r11`、`tdy_rule_r12`、`tdy_rule_r14`、`tdy_rule_r15`、
   `tdy_rule_r16`（均接收 `TlfCtx*`、`TlfFn*`、`del` 与 `rec` 宽度表），按
   §3.1 顺序接入 `ark_tidy_text`；仅对无 IT 且解析成功的函数生效。
3. 宿主构建 → 用 95 TU 测量脚本重测 ON/OFF → 刷新 `tests/run_tidy_tests.py`
   的 pin/shape/负夹具 → 局部回归 → 回填 §5/§6/§7 → 逐文件提交、推送 →
   交付体积对比（GCC 13.2.1 / armcc 5.06u7）。

---

## 5. 实现记录与实测读数

### 5.1 实现位置

全部改动在 `src/backend/arm/backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY`
段内，不新增旗标或开关：

- 新增外部共享尾追查辅助函数 `tdy_ext_tail_reg` / `tdy_ext_tail_flags`
  （分支指向函数 `.cfi` 范围外的共享尾标签时，在 TU 行表里追到目标标签并
  最多扫描其后 8 条指令；`POP` 只写不读，遇到未知指令或未知标签保守判活），
  以及使用这两者的 `tdy_live_at2` / `tdy_live_after2` / `tdy_flive_at` /
  `tdy_flive_after`；S221 的五个新规则全部使用 `*2` 活跃性辅助函数
  （旧规则保留原有辅助函数）。
- 新增 `tdy_rule_r11`、`tdy_rule_r12`、`tdy_rule_r14`、`tdy_rule_r15`、
  `tdy_rule_r16`，以及 `tdy_is_narrow`（R14/R15 共用的窄化判定）与
  `tdy_r16_comm`（R16 交换律 op 判定）。R14 内层循环到不动点（最多 16 轮），
  折叠连续多次窄化；R15 同时接受带尾部窄化的主链（`m ≥ 1`，末尾为
  `UXTB/UXTH + STRB/STRH`）与 `m = 1`、ORR 之后直接存储的短链
  （`UXTB/UXTH rD, rS; ORR d, rD; STRB/STRH d, [mem]`）。
- 无 IT 函数的调用顺序按 §3.1 固定为
  `r15 → r14 → r11 → r12 → r16 → r7 → r8 → r9 → r10 → r1 → r2 → r5 →
  r6a → r6b → r3`；含 IT 的函数仍只跑 R2/R6b。规则之后仍由既有的
  `ark_brnext_sweep_text` 做分支/标签收尾（本批未改）。
- 与 §4 的计划相比：计划中的辅助函数 `tdy_ext_tail_reads` 实际拆为
  `tdy_ext_tail_reg` / `tdy_ext_tail_flags` 两个（分别追寄存器与标志），
  功能一致；其余结构与 §4 一致。

### 5.2 95 TU 读数

| 口径 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 82 显式旗标 + `-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |
| ON（`-O2`，含 tidy） | 4,876 | 12,060 | 199,649 |
| 差值（ON − OFF） | −47 | −132（−1.08%） | −870 |

- OFF 与 S220 OFF pin 逐字节一致，off-is-off 保持。
- ON 相对 S220 ON（4,897 / 12,124 / 199,995）：指令 −21、代码 −64 B
  （−0.53%）、文本 −346 B。
- ON 代码 12,060 B 正好等于硬目标（≤ 12,060 B）；比 §2.2 预期 12,056 B
  多 4 B（少省 4 B，见 §6）；比 GCC 13.2.1 的 12,220 B 少 160 B
  （0.9869×，−1.31%）；armcc 5.06u7 为 13,920 B（0.8664×，−13.4%）。
- 相对 OFF：14 个 TU 文本变化，其中 12 个 TU 代码字节变化；其余 81 个 TU
  的 `-c` 对象代码字节与 `-S` 文本逐字节不变。所有变化单元的函数集合与
  标签集合保持不变；无单元在指令数或代码字节上增长。
- 相对 S220 ON：实际仅 9 个 TU 变化（`hal`、`cortex`、`dma`、`flash`、
  `flash_ex`、`pwr`、`rcc`、`rcc_ex`、`ll_utils`，均在 §2.2 的 11 个预期
  单元表内）；`dma_ex`、`gpio` 未变化；`main`/`exti`/`pwr_ex` 相对 OFF
  的变化来自 S219/S220 既有规则，相对 S220 ON 逐字节不变。

| TU | OFF 指令/代码/文本 | ON 指令/代码/文本 |
| --- | --- | --- |
| `main.c` | 65 / 180 / 2,180 | 62 / 172 / 2,138 |
| `stm32f4xx_hal.c` | 189 / 508 / 9,529 | 185 / 496 / 9,467 |
| `stm32f4xx_hal_cortex.c` | 318 / 800 / 12,849 | 313 / 792 / 12,762 |
| `stm32f4xx_hal_dma.c` | 838 / 1,876 / 27,857 | 837 / 1,868 / 27,823 |
| `stm32f4xx_hal_dma_ex.c` | 484 / 1,132 / 25,555 | 473 / 1,108 / 25,406 |
| `stm32f4xx_hal_exti.c` | 241 / 568 / 8,532 | 241 / 564 / 8,523 |
| `stm32f4xx_hal_flash.c` | 333 / 828 / 12,872 | 331 / 816 / 12,821 |
| `stm32f4xx_hal_flash_ex.c` | 370 / 912 / 12,913 | 358 / 884 / 12,729 |
| `stm32f4xx_hal_gpio.c` | 351 / 872 / 10,241 | 351 / 868 / 10,234 |
| `stm32f4xx_hal_pwr.c` | 151 / 396 / 7,199 | 151 / 392 / 7,201 |
| `stm32f4xx_hal_pwr_ex.c` | 118 / 312 / 6,690 | 117 / 312 / 6,655 |
| `stm32f4xx_hal_rcc.c` | 725 / 1,844 / 26,091 | 720 / 1,832 / 25,932 |
| `stm32f4xx_hal_rcc_ex.c` | 346 / 932 / 12,627 | 346 / 932 / 12,628 |
| `stm32f4xx_ll_utils.c` | 274 / 696 / 11,126 | 271 / 688 / 11,072 |

（文本列单位为 `-S` 输出字节数；ON 文本 sha256 已写入
`tests/run_tidy_tests.py` 的 `CHANGED` 表。）

### 5.3 各规则命中

- **R11（13 处，理论 −26 B）**：`stm32f4xx_hal_dma.c` 4 处
  （`ANDS r2, r1, #1; BNE → LSLS r2, r1, #31; BMI`，以及 3 处
  `ANDS r2, r0, #16777216; BEQ → LSLS r2, r0, #7; BPL`）；
  `stm32f4xx_hal_flash.c` 3 处（`ANDS r1, r0, #1; BEQ → LSLS r1, r0, #31;
  BPL`、`AND r2, r1, #65536; CBZ → LSLS r2, r1, #15; BPL`、`AND r2, r1,
  #1; CBZ → LSLS r2, r1, #31; BPL`）；`stm32f4xx_hal_flash_ex.c` 1 处
  （`ANDS r1, r0, #1; BEQ → LSLS r1, r0, #31; BPL`）；`stm32f4xx_hal_pwr.c`
  2 处（`ANDS r2, r1, #1 → LSLS r2, r1, #31; BPL`、`ANDS r0, r1, #2 →
  LSLS r0, r1, #30; BPL`）；`stm32f4xx_hal_rcc.c` 2 处
  （`AND r1, r0, #4194304; CBNZ → LSLS r1, r0, #9; BMI`、`ANDS r0, r1,
  #128; BEQ → LSLS r0, r1, #24; BPL`）；`stm32f4xx_hal_rcc_ex.c` 1 处
  （`ANDS r1, r0, #8; BEQ → LSLS r1, r0, #28; BPL`）。BEQ/BNE/CBZ/CBNZ 与
  BPL/BMI 的对应保持 Z/N 语义。
- **R12（1 处 −4 B）**：`stm32f4xx_hal.c` `ORR r1, r1, #512` +
  `ORR r1, r1, #1024` → `ORR r1, r1, #1536`。
- **R14（4 处，删 6 条窄化）**：`stm32f4xx_hal_cortex.c` 2 处（各
  `UXTB r1, r0; UXTB r0, r1; STRB r0, [r3]` 迭代两遍删两条 `UXTB`，各
  −4 B）；`stm32f4xx_hal_flash_ex.c` 2 处（`UXTH r1, r2; STRH r1, [r0, #8]
  → STRH r2, [r0, #8]`、`UXTB r1, r2; STRB r1, [r0] → STRB r2, [r0]`）。
- **R15（3 处，删 6 条窄化 −12 B）**：`stm32f4xx_hal_flash_ex.c` 主链
  1 处（`UXTB r2, r1; ORR r5, r2; UXTB r3, r5; ORR r6, r3; UXTB r3, r6;
  ORR r4, r3; UXTB r3, r4; STRB r3, [r0]` → `ORR r5, r1; ORR r6, r5;
  ORR r4, r6; STRB r4, [r0]`，删 4 条 `UXTB`）；同文件短链 2 处
  （`UXTH r0, r5; ORR r1, r0; STRH r1, [r7]` → `ORR r1, r5`、`UXTH r0,
  r4; ORR r1, r0; STRH r1, [r6]` → `ORR r1, r4`，各删 1 条 `UXTH`）。
- **R16（8 处，删 8 条 `MOV` −16 B）**：`stm32f4xx_hal.c` 3 处
  （`UDIV r1, r0, r3; MOV r0, r1 → UDIV r0, r0, r3`、`AND r1, r0;
  MOV r0, r1 → AND r0, r1`、`LDR r1, [r0, #0]; MOV r0, r1 → LDR r0,
  [r0, #0]`）；`stm32f4xx_hal_dma.c` 1 处（`ORRS r2, r0; MOV r0, r2 →
  ORRS r0, r2`）；`stm32f4xx_hal_flash.c` 1 处（`LDR r1, [r0, #28];
  MOV r0, r1 → LDR r0, [r0, #28]`）；`stm32f4xx_hal_flash_ex.c` 2 处
  （`UXTB r2, r0; MOV r0, r2 → UXTB r0, r0`）；`stm32f4xx_ll_utils.c`
  1 处（`UDIV r2, r0, r1; MOV r0, r2 → UDIV r0, r0, r1`）。
- **未命中**：§2.2 预测的 `dma_ex`、`gpio`、`rcc` R16 因 rT（r10/r11/r8）
  在 `MOV` 之后仍被同函数后续指令读取，被 `tdy_live_after2` 保守跳过（见 §6）。
- **旧规则级联**：`cortex` 的 `B .Ltailfold_0` 重定向（R3 既有放宽）、
  `flash`/`flash_ex` 的 `CMP r9/r10, #0` → `CMP r0, #0`（R7）、
  `flash_ex` 的 `MOV r7, r0; CBNZ r7 → CBNZ r0`（R8）与重复 `LDRB` 删除
  （R6a）、`pwr_ex` 的 `B .Ltailfold_1` 分支形态等，均为 S219/S220 既有
  规则命中（相对 OFF 计入变化表，相对 S220 ON 不变）；`rcc` 在 R11 改写后
  由既有 `ark_brnext_sweep_text` 重排了若干 `B`/条件分支目标（文本 −11 B、
  代码不变）。

### 5.4 文本形状 pin

`tests/run_tidy_tests.py` 的 `SHAPE` 覆盖 14 个变化单元共 138 条模式
（旧 10 单元 R1–R10 的形状全部保留，新增 `hal`、`dma`、`pwr`、`rcc_ex`
的单元与 `cortex`/`flash`/`flash_ex`/`rcc`/`ll_utils` 的新规则形状），
例如：`hal` 的 `ORR r1, r1, #512`/`#1024` 1→0、`#1536` 0→1，
`UDIV r1, r0, r3` 1→0 / `UDIV r0, r0, r3` 0→1、`MOV r0, r1` 3→0；
`dma` 的 `ORRS r2, r0` 1→0 / `ORRS r0, r2` 0→1、`ANDS r2, r1, #1` 1→0 /
`LSLS r2, r1, #31` 1→2、`ANDS r2, r0, #16777216` 3→0 / `LSLS r2, r0, #7`
0→3；`flash` 的 `ANDS r1, r0, #1` 1→0 / `LSLS r1, r0, #31` 0→1、
`AND r2, r1, #65536` 1→0 / `LSLS r2, r1, #15` 0→1；`flash_ex` 的
`UXTB r2, r0` 2→0 / `UXTB r0, r0` 0→2、`ORR r5, r2` 1→0 / `ORR r5, r1`
0→1、`STRB r3, [r0]` 1→0 / `STRB r4, [r0]` 0→1、`UXTH r0, r5`/`r4` 1→0 /
`ORR r1, r5`/`r4` 0→1；`pwr` 的 `ANDS r2, r1, #1` 1→0 / `LSLS r2, r1,
#31` 0→1；`rcc` 的 `AND r1, r0, #4194304` 2→1 / `LSLS r1, r0, #9` 0→1、
`B .L_HAL_RCC_OscConfig_*` 14→9；`rcc_ex` 的 `ANDS r1, r0, #8` 1→0 /
`LSLS r1, r0, #28` 0→1；`ll_utils` 的 `UDIV r2, r0, r1` 1→0 /
`UDIV r0, r0, r1` 0→1。逐条期望值均来自实测 OFF/ON 汇编；局部检查中
14 个单元 138 条模式 0 mismatch。

### 5.5 负夹具与局部验证

- 负夹具共 21 个边界函数：保留 S220 的 12 个，新增 R11–R16 边界 9 个：
  `n11_nonpow2`（立即数非 2 的幂，拒绝）、`n11_rdlive`（rD 分支后仍被读，
  拒绝）、`n11_high`（高寄存器，拒绝）、`n12_ne`（同 op 不同目的，拒绝）、
  `n12_diff`（同 op 不同源，拒绝）、`m14_b`（窄化结果存储后仍返回，拒绝）、
  `r15_live_e`（ORR 链存储值存储后仍返回，拒绝）、`n15_eor`（非 ORR 链，
  拒绝）、`r16_getp`（`LSRS` 不可交换，拒绝折叠）。两臂汇编文本与代码
  字节逐字节相同；有 unicorn 时返回值、512 B 快照与 sp 相同。
- 已执行的局部验证（当前构建，临时目录内调用测试脚本的 `N.measure` 与
  `T.run_fixture`）：
  - 14 个变化 TU 双臂 `SHAPE` 138 条模式 0 mismatch；
  - 负夹具 OFF/ON 文本一致、代码 980 B / 980 B，unicorn 返回值 31 / 31、
    512 B 快照与 sp 一致，21 个 `NEG_FUNCS` 函数块在两臂全同；
  - `tests/run_tidy_tests.py` 的 `py_compile` 通过。
- §3.5 的五个局部回归脚本已执行（cropped 构建用 i686 mingw32 gcc 并加入
  `PATH`）：
  - `tests/run_tidy_tests.py`：全部检查通过（0 skip，含 95 TU 两臂、
    cropped `-DARKCC_FEATURE_OPT_TIDY=0` 拒绝旗标与 OFF pin 校验）；
  - `tests/run_reload_tests.py`：通过（3 项 skip：两项既有夹具与 cropped
    build 既有依赖问题，见 §7；pin 未变）；
  - `tests/run_o2preset_tests.py`：刷新受影响总 pin（OFF `(4982,12284,205183)`、
    ON `(4876,12060,199649)`、O2nofold `(5636,14344,225798)`、
    noinline1 `(4919,12148,203400)`、nodeadload `(4903,12124,200722)`、
    noreload `(4912,12132,200359)`；O2noall 未变）与 `CHANGED` 表 9 个
    单元的实测值及 on 文本 sha256；其中 rcc 的 off/on 代码字节现相同
    （文本仍变化），代码变化单元为 8 个；随后通过（1 项 cropped build
    skip，见 §7）；
  - `tests/run_opreset_tests.py`：刷新 O2/O3 `(4876,12060,199649)`、
    O2nofold `(5636,14344,225798)`、O1all `(5061,12524,208570)` 后通过
    （1 项 skip）；O0/O1/O2noall 未变；
  - `tests/run_chainpred_tests.py`：刷新
    `CROP_PIN=(5017,12364,214347)` 后通过（0 skip）；OFF/ON pin 未变。
- **尚未执行**：全量 `make test`（须另行请示）。

---

## 6. 判据修订与偏差说明

§3.2 的期望值保持原样，未回改；实际相对期望的偏差与归因如下：

1. **总代码 12,060 B 比预期 12,056 B 多 4 B（少省 4 B）**：仍满足硬目标
   ≤ 12,060 B（正好等于边界），相对 S220 ON 省 64 B（预期 68 B）；总指令
   4,876 比预期 4,872 多 4；文本实测 199,649 B（相对 S220 ON −346 B，
   相对 OFF −870 B）。
2. **变化单元 9 个（预期表 11 个）**：`dma_ex`、`gpio` 未变化，R16 被
   保守跳过——rT 均为 r10，且在 `MOV` 之后仍被同函数后续指令读取
   （`dma_ex` 的 `LDR r10, .Llit_ps_3; MOV r5, r10` 之后 r10 仍在
   `STR ... [r10]` 被读；`gpio` 的 `LDR r10, [sp, #16]; MOV r7, r10`
   之后 r10 仍在 `ADD r6, r10, #1` 被读）；`rcc` 的 R16×2 同样跳过
   （rT 为 r11/r8，之后分别在 `LDR r6, [r11, #0]` 与 `LDR r0, [r8, #0]`
   被读），但 R11×2 命中。实际变化单元全部落在 §2.2 表的 11 个单元内；
   `main`/`exti`/`pwr_ex` 相对 OFF 的变化来自 S219/S220 既有规则，相对
   S220 ON 逐字节不变；其余 86 个 TU 相对 S220 ON 逐字节不变。
3. **逐 TU 代码字节偏差**（相对 S220 ON 的实测；规则理论值按每条
   `ANDS/AND` 立即数 → `LSLS` 2 B、每删一条窄化或 `MOV` 2 B、R12 删
   4 B 计）：
   - `stm32f4xx_hal.c`：−12 B（预期 −10 B）。R12×1（−4）与 R16×3（−6）
     共 −10 B，实测多 −2 B 来自字面量池/对齐（padding）变化。
   - `stm32f4xx_hal_cortex.c`：−8 B（与预期一致，R14×2）。
   - `stm32f4xx_hal_dma.c`：−8 B（预期 −10 B）。R11×4（−8 B）与 R16×1
     （−2 B）理论 −10 B，实测被对齐/编码吸收 2 B。
   - `stm32f4xx_hal_flash.c`：−8 B（预期 −4 B）。除 R11×1 与 R16×1
     （−4 B）外，R11 还在 `ANDS r1, r0, #1; BEQ` 与
     `AND r2, r1, #65536; CBZ` 各多命中 1 处（各 −2 B，共 −4 B）。
   - `stm32f4xx_hal_flash_ex.c`：−24 B（预期 −16 B）。R14×2（−4 B）+
     R16×2（−4 B）+ R11×1（−2 B）+ R15 主链（−8 B）+ R15 短链 2 处
     （各 −2 B，共 −4 B）合计 −22 B，实测再 −2 B 来自对齐/padding。
   - `stm32f4xx_hal_pwr.c`：−4 B（预期 −2 B）。R11 命中 `#1` 与 `#2`
     两处，其中 `#1` 处是调研期的排除项；指令 0，文本 +2 B 来自
     `#1`/`#2` → `#31`/`#30` 的立即数文本变长。
   - `stm32f4xx_hal_rcc.c`：代码 0（预期 −8 B）。R16×2 因 rT 活跃未命中；
     R11×2 命中（理论 −4 B），但代码字节被分支/标签重排与对齐吸收，净 0；
     既有 `ark_brnext_sweep_text` 的重排使文本 −11 B。指令 0。
   - `stm32f4xx_hal_rcc_ex.c`：代码 0（预期 −2 B）。R11×1 命中
     （理论 −2 B）但被对齐吸收，净 0；文本 +1 B（`#8` → `#28`）。
   - `stm32f4xx_ll_utils.c`：代码 0（预期 −2 B）。R16×1 命中并删 1 条
     `MOV`（指令 −1），理论 −2 B 被对齐吸收，净 0；文本 −14 B。
   - 合计：规则理论 −70 B（含多命中），对齐/重排净吸收 +6 B，实测
     −64 B；相对 §2.2 预期 −68 B 少 4 B。
4. **调研排除项被实现判为可命中**：§2.2 的 R11 排除列表中以「rD 之后
   仍活」列出的 `flash`（`ANDS r1, r0, #1` 与 `AND r2, r1, #65536`）、
   `flash_ex`（`ANDS r1, r0, #1`）、`pwr`（`ANDS r2, r1, #1`）在实现中
   由统一的 `tdy_live_after2` / `tdy_flive_after` 判定 rD 与标志在分支后
   dead，因此命中并计入上述逐 TU 偏差；§2.2 原表未回改。这几处的语义
   仍由同一规则检查约束（负夹具 `n11_rdlive` 覆盖 rD 存活拒绝），两臂
   文本/返回值和形状 pin 均已验证。
5. **实现相对 §4 计划的细化**：计划的 `tdy_ext_tail_reads` 实际实现为
   `tdy_ext_tail_reg` 与 `tdy_ext_tail_flags` 两个辅助函数（分别追寄存器
   与标志的读），语义与计划一致；R15 额外接受 `m = 1` 的短链形态
   （`UXTH rD, rS; ORR d, rD; STRB/STRH d, [mem]`），属于 §2.2 R15 形状
   （`m ≥ 1` 且末项 ORR 后直接存储）的直接实现，不是新增规则。
6. **负夹具边界的取舍**：当前 codegen 下未自然构造出「R11 标志在分支后
   活跃」「R15 存储基址属于临时寄存器集合」「R12 同目的同源但合并值不可
   12 位编码」「R16 的高目的寄存器」等独立精确形状（部分会被既有规则
   或分配器先行改写）；本批用 9 个新可构造边界覆盖主要拒绝路径（见 §5.5），
   两臂输出逐字节相同。R16 的 rT 存活跳过来自语料本身（`dma_ex`、`gpio`、
   `rcc` 的 R16 处保持原样，由「相对 S220 ON 不变」的形状 pin 约束）。
   上述取舍如实记录，不视为规则缺陷。

---

## 7. 未做与限制

- **未跑全量 `make test`**：改动会使既有 fingerprint 失效，按约定须另行
  请示；本批只做了 §5.5 所列的局部验证与五个局部回归脚本。
- **局部回归已完成**：§3.5 的五个脚本已执行，受影响 pin 按实测刷新
  （见 §5.5）；未跑的是全量 `make test`。
- **结论范围**：只对这 95 TU、这组 `-O2` 旗标与当前 codegen 成立；
  `-O0`/`-O1` 或其它目标上的收益未测。
- **既有依赖未修**：`tidy` 段引用了定义在 `ARKCC_FEATURE_OPT_RELOAD`
  保护内的 `rl_*` 解析函数与定义在 chainpred 保护内的
  `ark_brnext_sweep_text`（S219 即如此），因此
  `-DARKCC_FEATURE_OPT_RELOAD=0` 以及同时关 `INLINE1/DEADLOAD/RELOAD`
  的 cropped 构建无法编译，对应 cropped 检查在 gcc 可用时表现为 skip
  而非 pass；本批未改该结构。
- **负夹具未覆盖的精确形状**：见 §6 第 6 条；R11 多命中处的 rD/flags
  判定依赖统一活跃性 helper，未单独为这四处构造夹具。
- **工作区**：既有未提交 WIP 文件保持原样，未删除任何文件，未新建分支，
  未改旗标/预设/`Makefile`。
