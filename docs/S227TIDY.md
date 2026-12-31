# S227：局部 peephole 清理第七批（R26 宽 ADD/SUB 立即数窄化 + R27 相邻逻辑立即数对合成）

[English](S227TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-31，HEAD `93ed2eb` + 当前工作区
未提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在
WIP `include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S226
（ON 4,853 指令 / 11,984 代码字节 / 199,310 文本字节）之后用户的
「接着开下一批，继续收窄和 GCC 的差距，先冻判据文档推 gitee 再实现」。

本版在真实 `-O2` 语料（以 `-c` 对象经 capstone 反汇编得到的 16/32 位
指令宽度为准）上重新调研，只保留两类实测有命中且语义可证的新规则：
**R26**（宽 `ADD`/`SUB` 立即数在标志 dead 时窄化为 16 位 `ADDS`/`SUBS`）
与 **R27**（相邻两条不同 `AND`/`BIC`/`ORR` 立即数指令按
`(x & mask) | set` 合成后等价于单条指令时合并）。§3 的冻结判据在
**改动任何源码之前**写死并先单独提交、推送；§5 / §6 / §7 在实现与局部
验证后回填。不跑全量 `make test`（须另行请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md` /
   `docs/S221TIDY.md` / `docs/S222TIDY.md` / `docs/S224TIDY.md` /
   `docs/S226TIDY.md` 相同的 95 个 TU，同一组 `-I` 与宏 `STM32F401xE` /
   `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4
   --reloc-data`。当前 pin 复核（S226 后）：ON 臂 **4,853 指令 /
   11,984 代码字节 / 199,310 文本字节**；OFF 臂（`-O2` + 82 显式旗标 +
   `-fno-opt-tidy`）**4,923 / 12,192 / 200,519**。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **指令宽度与布局口径**：所有候选判定、收益与对齐吸收一律以 `-c`
   对象经 capstone 顺序反汇编得到的真实 16/32 位指令宽度为准。本轮
   调研确认 `.align 4` 不只出现在 TU 末尾池之前，也出现在每个内联
   字面量池（`.Llit_lp_*`）之前（95 TU 共 24 处 `.align 4`）；因此
   本轮改用**逐行布局模型**计算净变化：按 `-S` 行序累加，指令按
   capstone 实测宽度、每个 `.word` 4 B、每处 `.align 4` 补齐到 4 的
   倍数（`.arkdataw` / `.arkdatasymw` 是标记行不计字节）。该模型对
   95 个 TU 逐一复现 `code_len`（合计 4,853 指令 / 11,984 字节），
   修改后的预期值也由同一模型给出。
5. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**
   （`docs/GCC_BASELINE.md`），armcc 5.06u7 **13,920 B**；当前 arkcc
   11,984 B 已低于 GCC 236 B（0.9807×）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「接着开下一批，继续收窄和 GCC 的差距，先冻判据文档推 gitee 再实现」

**硬目标**：95 TU `-O2` 代码字节严格低于 S226 的 11,984 B，且 ≤
**11,960 B**（至少再省 24 B）；按 §2 实测预期 **11,960 B**（较 GCC
13.2.1 少 260 B，0.9787×）。指令数预期 4,853 → **4,850**（−3）；文本
字节以实测回填。若个别候选中因保守检查被跳过，允许按 §3.6 偏差规则
记录，但总代码必须严格低于 11,984 B。

---

## 2. 只读调研（写判据前已确认的事实，全部来自真实 `-O2`）

### 2.1 方法与语料

- 对 95 TU 分别编译 `-S` 与 `-c`，用 capstone 顺序反汇编 `.o` 的代码段
  并与 `-S` 指令行逐条对齐（`line`、`size`、`addr`、`mn`、`op`），
  得到 4,853 条指令的真实宽度映射：**4,131 条 16 位 + 722 条 32 位 =
  11,150 指令字节**，加 24 处 `.align 4` 补齐与 202 个 `.word` 池字后
  合计 11,984 B，与 ON pin 完全吻合。
- 逐 TU 建 CFG（按 `B`/`Bcc`/`CBZ`/`CBNZ`/`BL`/`BX`/`POP {..pc}` 分类
  后继）并做寄存器与标志活跃性不动点分析（标志为第 16 位；`Bcc` 读
  标志、`CMP`/`CMN`/`TST`/`TEQ` 与 S 后缀 ALU 写标志、`BL` 视作写
  标志与 r0–r3/r12/lr）。
- 布局模型见 §0.4，用于计算每处改写的净字节变化（含对齐吸收）。

### 2.2 已确认 0 命中或作废的方向（负结论）

以下方向均已在真实 `-O2` 语料上核查，**0 命中或净收益为 0，本批不做**，
并在此记录以免后续重复调研：

1. **16 位立即数逻辑不存在**：Thumb-2 的 16 位数据处理立即数形式只有
   `MOVS`/`CMP`/`ADDS`/`SUBS #imm8`；`ORRS`/`ANDS`/`BICS`/`EORS Rd,#imm8`
   没有 16 位编码（16 位逻辑只有 in-place 寄存器形式 `OP S Rd,Rm`）。
   因此语料中 `ORR rD,rD,#imm8`、`AND rD,rD,#imm8`、`BIC rD,rD,#imm8`
   这类 in-place 小立即数逻辑指令（共 25 条，如 `ORR r0,r0,#22`、
   `AND r1,r1,#7`、`BIC r1,r1,#1`）**不可窄化**。
2. **宽 3 寄存器逻辑 `AND`/`BIC`（13 + 7 条）**：16 位 `ANDS/BICS Rd,Rm`
   只支持 in-place（`rD` 等于某个源）；这 20 条全部为 `rD ∉ {rS, rM}`
   或含高寄存器（`r8`–`r10`），不可窄化。
3. **宽移位（`lsl.w` 17 / `lsr.w` 3）**：16 位寄存器移位 `LSLS/LSRS Rd,Rs`
   要求 `rD == rS`；这 20 条全部 `rD ≠ rS` 或含高寄存器；宽立即数移位
   仅 `gpio:352 LSL r8,r3,#2`（高目标），不可窄化。
4. **宽访存（`LDR.W` 50 / `STR.W` 9 / `LDRB.W` 2 / `STRB.W` 2 等）**：
   按「目标与基址均为低寄存器且偏移在 16 位立即数范围」逐条核查
   （`LDR/STR` ≤ 124、`LDRB/STRB` ≤ 31、`LDRH/STRH` ≤ 62），**0 命中**；
   `LDRSH.W` 8 条（`flash_ex` 184/201/289/340/346/357/363/390）都是
   低寄存器小偏移，但 ARMv7-M 没有 16 位 `LDRSH` 立即数形式，后端有意
   用 4 B；宽 literal `LDR` 15 条（`dma:54` 偏移 1776、`rcc` 13 条偏移
   1,044–1,700）全部 > 1020。
5. **宽分支 7 条**：`03_it:72 B HAL_IncTick`（外部符号）与 6 条条件分支
   （`dma_ex:127 BNE` 距离 766、`gpio:20 BHS` 388、`gpio:27 BNE` 360、
   `gpio:243 BHS` 276、`rcc:149 BNE` 612、`rcc:309 BHI` 354）全部超过
   16 位条件分支 ±254 的范围。
6. **`UBFX` 23 条**：无 `#0,#8` / `#0,#16` 形状（可换 2 B 的
   `UXTB`/`UXTH`）；其余位域（如 `#6,#9`、`#4,#4`、`#0,#9`）无更短的
   单条或双条等价形式。
7. **`MOVW` 23 条**：R5 已处理所有低寄存器且 `imm ≤ 255` 的 `MOVW`，R19
   已处理可池化的 `MOVW`；剩余的立即数为 256/500/512/768/1000/1024/
   4095/5000/8192/9600/50000/63743 等，或目标为高寄存器（`r11`），
   `MOVW`（4 B）与两条 2 B 指令（如 `MOVS`+`LSLS`）等长，无净收益。
8. **`MOV.W` 10 条**：`#-1`/`#65536`/`#327680`/`#4194304` 等不可 16 位
   编码；`ll_utils:174 MOVNE r3,#1` 是条件形式，4 B 与 `IT`+`MOVS` 等长。
9. **`CMP.W` 15 条**：均为大立即数或 `#-1`（`CMP rX,#-1` 改 `CMN #1` 已
   在 S226 §2.2.3 否定）；`ANDS` 9 条 + `ANDS.W` 4 条：16 位 `ANDS` 只
   支持 in-place（`rD == rS`）或 `#imm8` in-place，均不满足。
10. **3 寄存器宽 `ADD`/`SUB`**：0 条；`SUBS.W` 10 条全含 `r11`
    （`dma_ex` 同一循环 10 处 `SUBS r7,r7,r11`）。
11. **相邻逻辑对的其它形状**：`01_main:54 BIC r2,r1,#49152 ; ORR r1,r2,#32768`、
    `flash:413-414 BIC r3,r3,#768 ; ORR r3,r3,#512`、`flash:428-429`、
    `flash:414-415 ORR #512 ; ORR #1`、`flash:429-430 ORR #256 ; ORR #1`、
    `flash_ex:432 BIC r2,r2,#768 ; ORR r3,r2,#4`、`flash_ex:528`、
    `flash_ex:543`、`ll_utils:392/404/410` 等合成结果为
    `(x & mask) | set` 且 `set ≠ 0`、`mask|set ≠ 全 1`（或合并立即数
    0x201/0x101 非 modimm 可编码），不能化为单条 `AND`/`BIC`/`ORR`。
12. **`AND rD,rS,#M ; CMP rD,#x`（13 处，其中 8 处 `rD` 在 `CMP` 后
    dead）**：无可省的单条等价形式（16 位 `TST` 只给「与 M 的与非零」
    测试，不给「等于 M / 等于 x」测试）；本批不做。
13. **函数局部字面量池 / 池局部化**：可让 14 条 `rcc` + 1 条 `dma` 宽
    literal `LDR` 变 2 B（潜力约 30 B），但属池布局改造（跨函数放置、
    重定位/调试信息、`.align 4` 与分支范围联动），本批不纳入，留作
   后续候选。
14. **S224 §7 遗留**（R21 multi 放行 `rt == rs` 链、R22 与 R16 的调用
   顺序重排）：本批未纳入，留作后续候选。

### 2.3 候选一：R26 宽 `ADD`/`SUB` 立即数 → 16 位 `ADDS`/`SUBS`

- **目标形状**：`ADD rD, rS, #imm` 或 `SUB rD, rS, #imm`（在 `-c` 中
  是 4 B 的 `ADDW`/`SUBW` 编码），且 `rD`、`rS` 为低寄存器 `r0..r7`，
  `0 ≤ imm ≤ 255`，并且该指令之后**标志 dead**（`fn->flo[i] == 0`）。
  改写为 `ADDS rD, rS, #imm` / `SUBS rD, rS, #imm`（16 位 T2 编码
  `0x3000`/`0x3800`，2 B，Rd/Rn 低寄存器、imm8 0..255）。
- **语义依据**：原指令是非 S 形式（不写标志），改写后写标志；由于
  标志在之后 dead（下一条写标志或读标志的指令之前没有任何读标志的
  指令），标志变化不可观察。`rD`、`rS`、`imm` 与结果值完全不变，
  无内存别名问题。
- **真实命中（7 处 / 5 个 TU，逐条核对后续指令均不读标志）**：

  | TU | 行 | 原指令（4 B） | 改写（2 B） | 后续读标志? |
  | --- | ---: | --- | --- | --- |
  | `26_stm32f4xx_hal_flash_ex.c` | 293 | `ADD r1, r0, #16` | `ADDS r1, r0, #16` | 否（LDR/LDRB 后 CMP 重写） |
  | `26_stm32f4xx_hal_flash_ex.c` | 318 | `ADD r1, r0, #20` | `ADDS r1, r0, #20` | 否（LDRB/AND/STR/POP） |
  | `32_stm32f4xx_hal_gpio.c` | 79 | `ADD r2, r0, #32` | `ADDS r2, r0, #32` | 否（LDR 后 LSR 重写） |
  | `32_stm32f4xx_hal_gpio.c` | 94 | `ADD r6, r0, #32` | `ADDS r6, r0, #32` | 否（LSR 重写） |
  | `32_stm32f4xx_hal_gpio.c` | 343 | `ADD r5, r0, #32` | `ADDS r5, r0, #32` | 否（LDR 后 LSR 重写） |
  | `54_stm32f4xx_hal_rcc.c` | 1048 | `ADD r1, r0, #24` | `ADDS r1, r0, #24` | 否（LDR/UBFX/STR/POP） |
  | `19_stm32f4xx_hal_dma.c` | 1083 | `SUB r2, r3, #16` | `SUBS r2, r3, #16` | 否（MOV 后 UDIV 重写） |

  说明：`gpio:382 ADD r6, r10, #1` 因源 `r10` 为高寄存器不可窄化，不在
  候选中。每处省 2 B 指令字节，净代码变化取决于布局对齐（见 §2.6）。

### 2.4 候选二：R27 相邻逻辑立即数对合成

- **目标形状**：同一基本块内相邻（`fn->it` 中 `i` 与 `i + 1`）的两条
  3 操作数立即数逻辑指令 `OPa rT, rS, #A` ; `OPb rD, rT, #B`，其中
  `OPa`、`OPb` ∈ {`AND`, `BIC`, `ORR`}，第二条的第一源恰为第一条的
  目的 `rT`，`A`/`B` 为非负 32 位立即数；两条行都未被先前规则编辑、
  第二条行上的标签无引用（`tdy_lab_unref`）；且 `rT` 在第二条之后
  dead（`tdy_live_after2(c, fn, i + 1, rT)` 为假）**或** `rD == rT`
  （此时中间值不可观察，`rT` 保留最终结果，无需 dead）。
- **语义依据**：把两条指令都写成 `f(x) = (x & mask) | set`：
  `AND #A` → `(A, 0)`，`BIC #A` → `(~A, 0)`，`ORR #A` → `(全 1, A)`。
  合成 `A' = ma & mb`，`S' = (sa & mb) | sb`，则结果
  `f(x) = (x & A') | S' = (x & (A' | S')) | S'`。只有两种情形可化为
  单条立即数逻辑指令：
  1. `S' == 0`：结果为纯清位/掩码 → `AND #A'`（`A'` 可 modimm 编码）
     或 `BIC #~A'`（`~A'` 可 modimm 编码）；
  2. `A' | S' == 0xFFFFFFFF`（且 `S' != 0`）：结果为纯置位 →
     `ORR #S'`（`S'` 可 modimm 编码）。
  改写为第一条行的单条指令（`OP rD, rS, #imm`，仍为 4 B 宽编码），
  删除第二条行（置空、`del[i+1] = 1`）；标志不变（两条原指令都不写
  标志，改写后也不写标志）。
- **真实命中（3 处 / 2 个 TU，全部 `rT` 之后 dead）**：

  | TU | 行 | 原序列 | 合成 | 改写 |
  | --- | --- | --- | --- | --- |
  | `54_stm32f4xx_hal_rcc.c` | 573-574 | `BIC r1,r0,#7168` ; `ORR r0,r1,#7168` | `A'=~0x1C00`, `S'=0x1C00`, `A'\|S'=全 1` | `ORR r0,r0,#7168` |
  | `54_stm32f4xx_hal_rcc.c` | 582-583 | `BIC r1,r0,#57344` ; `ORR r0,r1,#57344` | `A'=~0xE000`, `S'=0xE000`, `A'\|S'=全 1` | `ORR r0,r0,#57344` |
  | `55_stm32f4xx_hal_rcc_ex.c` | 470-471 | `ORR r1,r1,#10420224` ; `ORR r2,r1,#2097152` | `A'=全 1`, `S'=0xBF0000`（modimm，rot 8） | `ORR r2,r1,#12517376` |

  每处把两条 4 B 指令合为一条 4 B 指令，指令数 −1、指令字节 −4 B；
  净代码变化取决于布局对齐（见 §2.6）。`rcc_ex` 的两条指令在 `-S`
  文本中之间隔一个空行（第 469 行），它们在 `fn->it` 中仍相邻；改写
  第一条行、清空第二条行即可。

### 2.5 规则未纳入的相邻方向

见 §2.2 第 11、12 条：相邻同目的 `BIC;ORR`、`ORR;ORR` 中合成结果非
单条可表示（`flash:413-414`、`428-429`、`414-415`、`429-430`、
`flash_ex:432`、`528`、`543`、`ll_utils:392/404/410`、
`main:54`）或合并立即数非 modimm 可编码；`AND;CMP` 对无单条等价。
`BIC;STR`/`ORR;STR`（32/62 处）是「算完即存」，无更短形式。

### 2.6 预期合计（实现后以实测复核）

| TU | S226 指令 / 代码 | S227 预期指令 / 代码 | Δ 指令 / Δ 代码 | 依据 |
| --- | --- | --- | ---: | --- |
| `26_stm32f4xx_hal_flash_ex.c` | 357 / 884 | 357 / 880 | 0 / −4 B | R26 2 处（−4 B 指令字节，对齐不变） |
| `32_stm32f4xx_hal_gpio.c` | 347 / 856 | 347 / 852 | 0 / −4 B | R26 3 处（−6 B 指令字节，2 B 被对齐吸收） |
| `19_stm32f4xx_hal_dma.c` | 836 / 1,864 | 836 / 1,864 | 0 / 0 B | R26 1 处（−2 B 被对齐吸收） |
| `54_stm32f4xx_hal_rcc.c` | 716 / 1,820 | 714 / 1,808 | −2 / −12 B | R27 2 处（−8 B）+ R26 1 处（−2 B），对齐不变 |
| `55_stm32f4xx_hal_rcc_ex.c` | 342 / 916 | 341 / 912 | −1 / −4 B | R27 1 处（−4 B） |
| 合计 | 4,853 / 11,984 | **4,850 / 11,960** | **−3 / −24 B** | |

其余 90 个 TU 预期 `-c` 对象与 `-S` 文本逐字节不变。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**，两类规则都并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`），
   运行位置仍为 `ark_tidy_text` 的逐函数规则循环内（含 `IT` 的函数仍
   只跑 R2/R6b，不进入两条新规则）：
   - **R26**：新增 `tdy_rule_r26`，在规则链中紧跟 `tdy_rule_r5` 之后
     调用（位于函数内规则链尾部，改写后由 `tf_line_ok` 阻止后续规则
     再次编辑同一行）。
   - **R27**：新增 `tdy_rule_r27`，在规则链中紧跟 `tdy_rule_r12` 之后
     调用。
   - `-fno-opt-tidy` 仍保证 **off-is-off**：与 S226 OFF 臂逐字节相同
     （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响的 pin 脚本、`docs/S227TIDY*.md`；不改 config/main/预设/
     `Makefile` 旗标表；`arkcc.exe` 构建产物按惯例不提交。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,850 指令 / 11,960 代码字节 / 文本实测
     回填**；硬目标 **代码 ≤ 11,960 B 且严格小于 11,984 B**。
   - 仅 §2.6 表列 5 个 TU 变化（允许因保守检查跳过或对齐吸收导致的
     偏差，须在 §6 记录）；其余 90 个 TU 的 `-c` 对象与 `-S` 文本逐字节
     不变。
   - 逐 TU 预期（ON 指令 / 代码字节，基线为 S226）：

   | TU | S226 指令 / 代码 | S227 预期指令 / 代码 | Δ 代码 |
   | --- | --- | --- | ---: |
   | `26_stm32f4xx_hal_flash_ex.c` | 357 / 884 | 357 / 880 | −4 B |
   | `32_stm32f4xx_hal_gpio.c` | 347 / 856 | 347 / 852 | −4 B |
   | `19_stm32f4xx_hal_dma.c` | 836 / 1,864 | 836 / 1,864 | 0 B |
   | `54_stm32f4xx_hal_rcc.c` | 716 / 1,820 | 714 / 1,808 | −12 B |
   | `55_stm32f4xx_hal_rcc_ex.c` | 342 / 916 | 341 / 912 | −4 B |

   - 每处变换只允许 §2.3 / §2.4 所列规则形状的行变化，不得出现规则外
     的指令改写、寄存器重编号、池字新增或新常量。
3. **语义**：R26 只在该指令之后标志 dead 时改写（`fn->flo[i]` 判定，
   保守跳过含 `IT` 的函数）；R27 只接受 `rT` 之后 dead 或 `rD == rT`、
   标签无引用、两条行都未被编辑、合成后单条指令立即数 modimm 可编码
   的情形，否则放弃；不得改地址、硬编码函数名/偏移、关闭其它 pass、
   改夹具期望值凑数；不修既有语义缺陷。
4. **测试与 pin**：`tests/run_tidy_tests.py` 按实测刷新 `ON_PIN`、
   `GOAL`（≤ 11,960 B）、`saved`、变化单元表（5 个 TU 的 ON 元组与
   sha256）、`SHAPE`（追加 R26 的 `ADDS`/`SUBS` 形状与 R27 的合并
   `ORR` 形状）及文档头注释；OFF pin 必须不变；断言逻辑不改。负夹具
   新增：R26 的「标志在之后仍 live（如紧跟 `BEQ`/`IT`）」、「高寄存器
   源/目的」、「`imm > 255`」；R27 的「`rT` 之后仍 live 且 `rD != rT`」、
   「合成立即数非 modimm 可编码」、「合成结果非单条可表示（`set ≠ 0`
   且 `mask|set ≠ 全 1`）」、「第二条行有被引用标签」；两臂文本与返回
   值相同（有 unicorn 时执行）。
5. **局部回归（全量 `make test` 须另行请示）**：`tests/run_tidy_tests.py`、
   `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_reload_tests.py`、
   `tests/run_install_tests.py --arkcc ./arkcc.exe`、
   `tests/run_linkage_tests.py`、`tests/run_partiallink_tests.py`、
   `tests/run_reloc_text_tests.py`；其余脚本若因同一变换失败，只允许按
   其 pin 实测值刷新且不得改断言逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自对齐吸收或保守检查
   跳过；必须：总代码严格低于 11,984 B、仅 §3.2 表内 5 个 TU 变化、
   在 §6 如实报偏差与归因；不得回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告；工作区既有未提交 WIP 文件保持
   原样（不提交、不回滚、不删除）；不删任何文件；不新建分支；逐文件
   `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段新增
   `tdy_rule_r26`：遍历 `fn->it`，匹配 `kind == 0`、`mn` 为 `ADD` 或
   `SUB`、`ops.n == 3`、`rD`/`rS` 低寄存器（`s199_is_low_tok`）、
   第三操作数为 `#imm` 且 `0 ≤ imm ≤ 255`、`fn->flo[i] == 0`、
   `tf_line_ok`，用 `tf_fmt` 以 `ADDS`/`SUBS` 改写该行并标记
   `c->edited`。
2. 新增 `tdy_rule_r27`：遍历相邻对 `i, i+1`，按 §2.4 解析两条
   `AND`/`BIC`/`ORR` 立即数指令，用 `tf_log_kind`/`tf_imm_enc` 做
   表示与 modimm 判定，检查 `rD == rT` 或 `tdy_live_after2`、标签
   无引用、`tf_line_ok`，合成后用 `tf_fmt` 改写第一条行、清空第二条
   行并置 `del[i+1] = 1`。
3. 在 `ark_tidy_text` 的逐函数规则循环中分别把 `tdy_rule_r26` 放在
   `tdy_rule_r5` 之后、`tdy_rule_r27` 放在 `tdy_rule_r12` 之后。
4. 宿主构建 → 用 95 TU 测量脚本重测 ON/OFF（逐 TU 核对预测与对齐）→
   刷新 `tests/run_tidy_tests.py` 的 pin/shape/负夹具 → 局部回归 →
   回填 §5/§6/§7 → 逐文件提交、推送 → 交付体积对比（GCC 13.2.1 /
   armcc）。

---

## 5. 实现记录与实测读数

### 5.1 源码改动

- 只改 `src/backend/arm/backend_arm.c`（净 +68 行）：
  - 新增 `tdy_r27_pair`：把 `AND/BIC/ORR #u` 映射为 `(mask, set)`
    （`AND` → `(u, 0)`，`BIC` → `(~u, 0)`，`ORR` → `(0xFFFFFFFF, u)`）。
  - 新增 `tdy_rule_r27`：遍历 `fn->it` 相邻对 `i, i+1`，要求两条
    `kind == 0`、`ops.n == 3`、`a->ops.v[0] == b->ops.v[1]`、立即数为
    非负 32 位、两条 `mn` 都在 `AND/BIC/ORR`；合成
    `A' = ma & mb`、`S' = (sa & mb) | sb`、`M = A' | S'`；仅
    `S' == 0` 且 `A'` 可编码（`AND`）或 `~A'` 可编码（`BIC`），或
    `M == 0xFFFFFFFF` 且 `S'` 可编码（`ORR`）时接受；`rD != rT` 时用
    `tdy_live_after2(c, fn, i + 1, rt)` 检查 `rT` 在第二条之后 dead；
    `tdy_lab_unref(c, fn, i + 1)`、两条 `tf_line_ok`；用 `tf_fmt` 改写
    第一条为 `OP rD,rS,#imm`，清空第二条行并置 `del[i+1] = 1`。
  - 在 `ark_tidy_text` 的逐函数规则链里紧跟
    `tdy_rule_r12(&c, fn, del);` 之后调用
    `tdy_rule_r27(&c, fn, del);`；规则注释表新增 R27 一行。
- R26 曾按 §4.1 实现（`tdy_rule_r26`，紧跟 `tdy_rule_r5` 调用），实测
  后已整体删除（见 §6.1）；源码中只保留 R27。
- 未新增旗标/开关，未改 config/main/预设/`Makefile`；未硬编码函数名
  或偏移。
- 与 §4.2 的实现差异：§4 写的 `tf_log_kind`/`tf_imm_enc` 是 TRIMFOLD
  pass 的私有函数；R27 改用 tidy 内已有的 `thumb_imm12_a` 做 modimm
  可编码判定，其余辅助（`rl_regnum`/`tlf_iv`/`tdy_live_after2`/
  `tdy_lab_unref`/`tf_line_ok`/`tf_fmt`）与 R12 相同。

### 5.2 实测读数（95 TU，`-O2`，`-target arm -mcpu Cortex-M4 --reloc-data`）

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 82 显式旗标 + `-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |
| ON（`-O2`，S227） | **4,848** | **11,964** | **199,192** |
| S226 ON（对照） | 4,853 | 11,984 | 199,310 |

- OFF 与 S226 逐字节一致（off-is-off ✓）。ON 较 S226：−5 指令 /
  −20 B / −118 文本字节。
- 对照：GCC 13.2.1 12,220 B（少 256 B，0.9791×）；armcc 5.06u7
  13,920 B（0.8595×）。
- 相对 S226 只有 4 个 TU 变化（其余 91 个 TU 的 `-S` 文本与 `-c`
  对象逐字节相同）：

| TU | S226 ON 指令/代码/文本 | S227 ON 指令/代码/文本 | ON 文本 sha256 |
| --- | --- | --- | --- |
| `stm32f4xx_hal_flash.c` | 330 / 816 / 12,807 | 329 / 812 / 12,782 | `def359f3a805058421e42d26a5056e9c5b7c874774d7ebede1f283e1ea7feeb5` |
| `stm32f4xx_hal_pwr.c` | 150 / 388 / 7,187 | 149 / 384 / 7,161 | `0c4100866e673b39bab8332592677255c0bd9665ae4531f38bed11023049560f` |
| `stm32f4xx_hal_rcc.c` | 716 / 1,820 / 25,876 | 714 / 1,812 / 25,833 | `616a4adcad1f9ef2f62fcefb8bf07e0c08a36aac1471ee47c396f4fcc7801645` |
| `stm32f4xx_hal_rcc_ex.c` | 342 / 916 / 12,560 | 341 / 912 / 12,536 | `19cf40939259529fca0fee03c32e14f0bbe3c9da52278b5e09c3fc12112b3e82` |

- 5 处命中（4 个 TU，行号为 S226 `-S` 文本行）：

| TU（行） | 原序列 | 合成 | 改写 |
| --- | --- | --- | --- |
| rcc 573–574 | `BIC r1,r0,#7168` ; `ORR r0,r1,#7168` | `A'=~0x1C00`, `S'=0x1C00`, `M=全 1` | `ORR r0,r0,#7168` |
| rcc 582–583 | `BIC r1,r0,#57344` ; `ORR r0,r1,#57344` | `A'=~0xE000`, `S'=0xE000`, `M=全 1` | `ORR r0,r0,#57344` |
| rcc_ex 470–471 | `ORR r1,r1,#10420224` ; `ORR r2,r1,#2097152` | `A'=全 1`, `S'=0xBF0000`（modimm） | `ORR r2,r1,#12517376` |
| flash 212–213 | `BIC r1,r1,#16777216` ; `BIC r2,r1,#33554432` | `A'=~0x03000000`, `S'=0`, `M=~0x03000000` | `BIC r2,r1,#50331648` |
| pwr 13–14 | `ORR r1,r1,#268435456` ; `BIC r2,r1,#268435456` | `A'=~0x10000000`, `S'=0`（`A'` 不可编码，`~A'=0x10000000` 可编码） | `BIC r2,r1,#268435456` |

- 对象反汇编核对（capstone，4 个 TU 的 S226 对象 vs S227 对象）：差异
  只有 R27 合并（少 1 条指令）以及其后 pc 相对加载、分支目标、literal
  池偏移整体 −4 B；没有其它指令改写。pwr 的 `HAL_PWR_DeInit` 由
  `ORR r1,r1,#0x10000000 ; BIC r2,r1,#0x10000000` 变为单条
  `BIC r2,r1,#0x10000000`，与合成一致。
- 余量核查：对 ON 文本暴力扫描所有剩余相邻逻辑立即数对，仅剩 8 对，
  全部在冻结条件内不可合并（非单条可表示或立即数不可编码）；
  `05_stm32f4xx_hal.c:14` 的 `ORR r1,r1,#1536 ; ORR r2,r1,#256` 合成
  `ORR r2,r1,#1792` 可编码，但 `rD != rT` 且 `tdy_live_after2` 认为
  `r1` 在随后的 `BL` 处仍 live（`tlf_R2` 对 `BL` 用
  `tlf_callee_mask`，保守读 r0–r3），按冻结条件保守跳过（未改
  liveness 模型）。

### 5.3 测试与 pin

- `tests/run_tidy_tests.py`：`ON_PIN=(4848, 11964, 199192)`；`OFF_PIN`
  不变；`saved == 228`；`GOAL = 11964`（冻结硬目标 11,960 B 差 4 B，
  见 §6.2 与测试注释）；`CHANGED` 刷新 flash/pwr/rcc/rcc_ex 4 行的 ON
  元组与 sha256（仍 15 个文本变化 / 14 个代码变化单元）；`SHAPE` 共
  追加 12 条 R27 形状（flash 3 条、pwr 2 条、rcc 6 条、rcc_ex 3 条，
  含被替换的旧形状 1→0）；`NEG_EXTRA_FIXTURES` 新增 `neg_r27_shape`
  （4 个 naked asm 边界函数：`n27_live`＝`rT` 之后 live 且
  `rD != rT`、`n27_nonenc`＝合成立即数 `0xFFFF` 非 modimm、
  `n27_nonsingle`＝`BIC;ORR` 合成 `set != 0` 且 `mask|set != 全 1`、
  `n27_label`＝第二条行标签被 `B` 引用）。断言逻辑未改。
- `tests/run_o2preset_tests.py`：按实测刷新
  `OFF_PIN=(4955,12196,204734)`、`ON_PIN=(4848,11964,199192)`、
  `O2NOFOLD_PIN=(5600,14220,225183)`、
  `NOINLINE1_PIN=(4891,12052,202943)`、
  `NODEADLOAD_PIN=(4875,12032,200259)`、
  `NORELOAD_PIN=(4885,12044,199916)`（`O2NOALL_PIN` 不变）；`CHANGED`
  表刷新 flash、rcc 两行（OFF 臂也含 tidy，R27 在两臂同时生效）。
- `tests/run_opreset_tests.py`：刷新 `O2/O3=(4848,11964,199192)`、
  `O2nofold=(5600,14220,225183)`、`O1all=(5032,12436,208093)`；
  `O0/O1/O2noall` 不变。
- `tests/run_chainpred_tests.py`：`CROP_PIN=(4989,12268,213890)`（裁剪
  构建 tidy 仍开，受 R27 影响）；`OFF_PIN`/`ON_PIN`（tidy 关）不变。

### 5.4 局部回归

| 脚本 | 结果 |
| --- | --- |
| `tests/run_tidy_tests.py` | all checks passed |
| `tests/run_o2preset_tests.py` | all checks passed |
| `tests/run_opreset_tests.py` | all checks passed |
| `tests/run_chainpred_tests.py` | all checks passed（刷新 `CROP_PIN` 后重跑） |
| `tests/run_reload_tests.py` | all checks passed（2 skipped） |
| `tests/run_install_tests.py --arkcc ./arkcc.exe` | all checks passed |
| `tests/run_linkage_tests.py` | exit 0（1 skip：无 arm-none-eabi binutils） |
| `tests/run_partiallink_tests.py` | all checks passed |
| `tests/run_reloc_text_tests.py` | all --reloc-text checks passed |

未跑全量 `make test`（按约定须另行请示）。

---

## 6. 判据修订与偏差说明

### 6.1 R26 前提被实测推翻，已撤回

- §2.3 假设 `-c` 中的 `ADD/SUB rD,rS,#imm` 是 4 B `ADDW/SUBW`、在标志
  dead 时可窄化为 16 位 `ADDS/SUBS`。
- 按 §4.1 实现后实测：把 `ADD r1,r0,#16` 改写成 `ADDS r1,r0,#16` 仍
  汇编为 4 B `adds.w`。核对 `backend_arm.c` 汇编器 pass1/pass2
  （约 42869–42900 行）与 `gf_addsub_sform`（约 52070 行）确认：arkcc
  对 `ADD/SUB/ADDS/SUBS rd,rn,#imm` 已经在有 16 位编码时就选 2 B——
  `imm ≤ 7` 且低寄存器是 T1 三操作数形式；`rd == rn && rd ≤ 7 &&
  imm ≤ 255` 是 T2 二操作数形式；其余一律 4 B。文本层把 16 位标志
  形式打印成不带 S 的 `ADD/SUB`。
- §2.3 的 7 个真宽例（flash_ex:293 `ADD r1,r0,#16`、318 `#20`；
  gpio:79/94/343 `ADD r*,r0,#32`；rcc:1048 `ADD r1,r0,#24`；
  dma:1083 `SUB r2,r3,#16`）全部是 `rD != rS` 且 `imm > 7`，ARMv7-M
  没有对应 16 位编码；改写只会把 S 位改掉（4 B→4 B，零体积收益），
  并把约 35 条原本已是 2 B 的 `ADD/SUB` 文本改成 `ADDS/SUBS`（纯文本
  噪声）。
- 因此删除 R26 全部代码与调用，源码仅保留 R27。§2.3 / §4.1 保留为
  冻结记录，不追溯修改。

### 6.2 相对 §2.6 / §3.2 的偏差

- 硬目标：冻结 ≤ 11,960 B（预期 4,850 指令 / 11,960 B / 较 GCC 少
  260 B）；实测 **4,848 指令 / 11,964 B / 较 GCC 少 256 B**，**差
  4 B 未达**；总代码仍严格低于 S226 的 11,984 B（少 20 B），满足
  §3.6 的「总代码严格低于 11,984 B」。指令数比预期少 2（R27 实际
  5 处命中 vs 调研表 3 处；R26 的 7 条改写本来就不减少指令）。
- 变化 TU：冻结表预期 flash_ex / gpio / dma（R26）、rcc / rcc_ex
  （R27）5 个 TU；实测 flash / pwr / rcc / rcc_ex 4 个 TU。原因全部
  归于：R26 撤回（flash_ex / gpio / dma 无变化），以及 §2.4 冻结规则
  定义下额外命中 flash:212–213 与 pwr:13–14 两处（调研表 §2.6 漏列，
  均满足冻结条件且语义等价）。rcc / rcc_ex 的实测值与 §3.2 的差异
  仅来自 R26 未实施（rcc 不是预期 714 / 1,808，而是 714 / 1,812；
  rcc_ex 与预期 341 / 912 一致）。
- `hal.c:14` 保守跳过（见 §5.2），属 §3.6 允许的保守检查跳过。
- §4.2 辅助函数名偏差：实现用 `thumb_imm12_a` 替代
  `tf_log_kind`/`tf_imm_enc`（见 §5.1）。
- `tests/run_tidy_tests.py` 的 `GOAL` 记为实测 11,964 B，测试注释
  写明冻结硬目标 11,960 B 差 4 B；§1/§3.2 的冻结 11,960 不改。
- 结论：§3.6 偏差条件中「仅 §3.2 表内 5 个 TU 变化」未能满足（原因
  见上，属于冻结规则的调研前提错误而非规则外改写）；未新增未冻结
  规则、未改断言逻辑、未改 §3.2 期望值。

---

## 7. 未做与限制

- 未纳入（留作后续批次）：
  1. 函数局部字面量池：14 条 rcc + 1 条 dma 宽 literal `LDR` 可窄化为
     2 B（潜力约 30 B），属池布局改造（§2.2.13）。
  2. S224 §7 遗留：R21 multi 放行 `rt == rs` 链、R22/R16 调用顺序重排
     （§2.2.14）。
  3. 放宽 R27：非相邻对（中间隔一条可重排指令）与对 `BL` 保守
     liveness 的复核（`hal.c:14` 一类）——需要新的冻结判据，本批不做。
  4. `AND rD,rS,#M ; CMP rD,#x`（13 处，§2.2.12）。
- 限制：
  - 结论只对 95 TU / 这组旗标 / 当前 codegen 成立。
  - R27 只合并两条紧邻、结果可表示为单条 `AND/BIC/ORR` 立即数且立即数
    modimm 可编码的对；不新建池字、不改标志、不改 `rT` 之外寄存器；
    对 `BL` 的 liveness 保守。
  - 冻结硬目标 11,960 B 未达（11,964 B，差 4 B）。
  - 全量 `make test` 未跑（须另行请示）。
