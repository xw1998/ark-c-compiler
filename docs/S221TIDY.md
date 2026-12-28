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

（待实现与局部验证后回填。）

## 6. 判据修订与偏差说明

（待回填。）

## 7. 未做与限制

（待回填。）
