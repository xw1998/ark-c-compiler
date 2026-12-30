# S224：局部 peephole 清理第五批（`tidy` R21 / R22 / R23 / R24）

[English](S224TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-30，HEAD `738fa35` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S223 全量卫生
`make test` 145/145 PASS（ON 4,873 指令 / 12,048 代码字节 / 199,597 文本
字节）之后用户的「接着开下一批，继续收窄和 GCC 的差距，先冻判据文档推
gitee 再实现」。§3 的冻结判据在**改动任何源码之前**写死并先单独提交、
推送；§5 / §6 / §7 已在实现与局部验证后回填。不跑全量 `make test`（须另行
请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md` /
   `docs/S221TIDY.md` / `docs/S222TIDY.md` 相同的 95 个 TU，同一组 `-I` 与
   宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核（S223 后）：ON 臂 **4,873 指令 / 12,048 代码字节 /
   199,597 文本字节**；OFF 臂（`-O2` + 82 显式旗标 + `-fno-opt-tidy`）
   **4,923 / 12,192 / 200,519**。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**（`docs/GCC_BASELINE.md`），
   armcc 5.06u7 **13,920 B**；当前 arkcc 12,048 B 已低于 GCC 172 B（0.9859×）。
5. **编码前提**：所有「可省字节」与「对齐吸收」以当前 `-c` 对象经反汇编
   （capstone 顺序反汇编）读取的真实 16 位/32 位指令宽度为准，而不是
   `-S` 文本回汇编的宽度（`-S` 文本重新汇编时字面量 `LDR` 与分支取保守
   宽编码，与 `-c` 直出不同）。已核：所有 TU 的指令字节总长 E 满足
   `E % 4 == 0`，且 `code_len == E + 字面量池字节数`；因此删去 d 字节
   （d 为偶）后，新字面量池前的 `align 4` 填充量为 `(4 - (E - d) % 4) % 4`：
   `d % 4 == 0` 时净减 d，`d % 4 == 2` 时净减 d − 2（被对齐吸收 2 B）。
   个别 TU（`stm32f4xx_hal_rcc.s`）有函数中段 `.align 4` 中间池，净减以
   实测为准。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「接着开下一批，继续收窄和 GCC 的差距，先冻判据文档推 gitee 再实现」

**硬目标**：95 TU `-O2` 代码字节严格低于 S223 的 12,048 B，且 ≤ **12,012 B**
（至少再省 36 B）；按 §2 实测预期 **12,012 B**（较 GCC 13.2.1 少 208 B）。
指令数预期 4,873 → **4,856**（−17）；文本字节以实测回填。若个别候选中因
保守检查被跳过，允许按 §3.6 偏差规则记录，但总代码必须严格低于 12,048 B。

---

## 2. 只读调研（写判据前已确认的事实，来自当前 `-O2` 文本与 `-c` 对象反汇编）

### 2.1 现状与候选来源

- 当前 ON 臂 95 TU：4,873 指令 / 12,048 代码字节 / 199,597 文本字节。
- S222 之后剩余的目标形态集中在「为取反/掩码而多出的一条装填指令」：
  (a) `MVN rT, rS` 之后 `AND`/`ANDS` 以 `rT` 作掩码（可改成 `BIC`/`BICS`
  直接以 `rS` 为掩码，删掉 `MVN`）；(b) `MOVW rT, #mask` 后用 `AND`
  提取连续位段（可直接用 `UBFX`，删掉 `MOVW`）；(c) `UBFX` 缩小位宽后
  再按位段宽度做一次多余掩码（可删掩码或缩为 `MOV`）；(d) `CMP rX, #0`
  后接 `BLS`/`BHI`（无符号 ≤0 与 >0 分别等价于 EQ、NE，可并入 `CBZ`/`CBNZ`）。
- 每条候选都先用当前 `-c` 对象反汇编确认各指令的真实编码宽度（实测
  `BIC rX, rY, rZ` 3 操作数为 4 B、`BIC rX, rY` / `BICS rX, rY` 2 操作数
  为 2 B、`UBFX` 为 4 B、3 操作数 `AND.W` 为 4 B、2 操作数 `AND`/`ANDS`
  为 2 B 并置标志、`MOV rX, rY` 16 位形式 2 B 并置标志）；凡语义不能严格
  等价或真实编码下无收益的候选见 §2.3。
- 活跃性仍使用既有的保守 helper `tdy_live_after2` / `tdy_flive_after`
  （外部共享尾追查）与 `tdy_lab_unref`（标签引用检查），新规则不退回旧
  helper。

### 2.2 拟选规则（全部并入既有 `ark_tidy_text` 的 `TlfCtx` 规则集，不新增开关）

1. **R21 `MVN rT, rS` + `AND/ANDS` 用 `rT` 作掩码 → `BIC/BICS`（删 `MVN`）**：
   - 单用形态：`a = MVN rT, rS`，`b` 紧邻且以 `rT` 为掩码、`rT` 在 `b` 后
     dead（`tdy_live_after2(c, fn, i + 1, rT) == 0`）：
     - 2 操作数 `AND(S) rD, rT`（`rD != rT`）→ `BIC(S) rD, rS`（2 B 同宽，
       标志语义等价）；`rD == rT` 时需 3 操作数 `BIC`（4 B），无收益，跳过；
     - 3 操作数 `AND rD, rX, rT`（`rT` 在 `ops.v[1]` 或 `ops.v[2]`，另一操作
       数为 `rX`，`rX != rT`）→ `BIC rD, rX, rS`（4 B 同宽，删 `MVN` 省 2 B），
       要求改写后标志在 `b` 后 dead（`tdy_flive_after(c, fn, i + 1) == 0`）。
   - 多用途链（multi）：`a = MVN rT, rS` 后多个 `AND/ANDS` 以 `rT` 作掩码
     （2 操作数 → `BIC(S) rD, rS`；3 操作数 → `BIC rD, rX, rS`），扫描到
     `rT` 被完全覆写为止。条件：扫描区间内被删/改写行均无被引用标签
     （`tdy_lab_unref` 逐项通过）；遇到分支只接受前向分支且目标索引大于当前
     扫描位置；遇到 `CALL`/`RET`/`BAR` 放弃；非匹配指令不得读 `rT`、不得
     写 `rS`；标志跟踪：原 `MVN` 与后续 2 操作数 `BIC(S)` 的置标志改写之间
     若标志被读（`x->rf`）则放弃；最后一次使用后 `tdy_live_after2(c, fn,
     last_use, rT) == 0`。`rS == rT`（如 `MVN r4, r4`）时删 `MVN` 后
     `BIC rD, rS` 仍读原 `rT` 旧值，语义正确。
   - 收益：每处 **−2 B**（删一条 16 位 `MVN`；被对齐吸收时为 0）。
   - 实测命中：
     - `stm32f4xx_hal_exti.s`：单用 5 处（38–39、52–53、91–92、105–106、
       241–242），multi 1 处（212 起 `MVN r4, r4`，213/217/224/228 四次
       `AND r6, r4`，经 221 前向 `BPL`，在 238 被 `AND r4, r2, #3` 覆写）；
       合计 raw −12 B，指令 −6，预测代码 564 → **552 B**；
     - `stm32f4xx_hal_gpio.s`：单用 3 处（340–341、361–362、375–376），
       multi 1 处（304 起 `MVN r7, r3`，305/309/313/317 四次 `ANDS r6, r7`，
       线性在 321 被 `AND r7, r6, #3` 覆写）；合计 raw −8 B，指令 −4，
       预测代码 868 → **860 B**；
     - `stm32f4xx_hal_pwr.s`：单用 1 处（146–147）；raw −2 B，指令 −1，
       E 348 → 346 被对齐吸收 2 B，预测代码 392 → **392 B**（净 0）。
2. **R22 `MOVW rT, #mask` + `AND/ANDS` → `UBFX`（删 `MOVW`）**：
   `mask` 必须是连续位段 `((1u << w) - 1u) << lsb`（`lsb + w <= 32`，
   `w >= 1`）。
   - 2 操作数 `AND(S) rD, rN`：`AND rD, rN` 语义为 `rD = rD & rN`。
     - 若 `rD == rT`（掩码装在目的寄存器里）→ `UBFX rD, rN, #lsb, #w`
       （被掩码值为 `rN`），要求 `rD` 低寄存器；
     - 若 `rN == rT`（掩码在源寄存器里）→ `UBFX rD, rD, #lsb, #w`，
       要求 `rD` 低寄存器且 `rT` 在 `b` 后 dead
       （`tdy_live_after2(c, fn, i + 1, rT) == 0`）；
     - 两种形态均为 2 操作数 `AND(S)` 置标志被移除，须
       `tdy_flive_after(c, fn, i + 1) == 0`（`UBFX` 不改标志）；
   - 3 操作数 `AND rD, rX, rT`（`rT` 在 `ops.v[1]` 或 `ops.v[2]`，另一为
     `rX`，`rX != rT`，仅非 S 版本）→ `UBFX rD, rX, #lsb, #w`；要求
     `rD`、`rX` 低寄存器，`rT` 在 `b` 后 dead，标志 dead。
   - 两行均 `tf_line_ok`，被删行 `a` 无被引用标签（`tdy_lab_unref`）。
   - 收益：2 操作数形态 `MOVW` 4 B + `AND` 2 B → `UBFX` 4 B，**−2 B**；
     3 操作数形态 `MOVW` 4 B + `AND.W` 4 B → `UBFX` 4 B，**−4 B**。
   - 实测命中：
     - `stm32f4xx_hal.s` 261–262 `MOVW r0, #4095` + `AND r0, r1`：
       `rD == rT == r0`（掩码在目的寄存器，`r1` 是 `LDR` 读入的值），
       → `UBFX r0, r1, #0, #12`；raw −2 B，指令 −1；
     - `stm32f4xx_hal_rcc.s` 504–505 `MOVW r1, #32704` + `AND r6, r0, r1`
       → `UBFX r6, r0, #6, #9`（3 操作数形态，`MOVW` 4 B 删除、`AND.W`
       4 B 由 `UBFX` 4 B 替代，raw −4 B），指令 −1，预测代码 1,832 →
       **1,828 B**；
     - `stm32f4xx_ll_utils.s` 310–311 `MOVW r3, #511` + `AND r0, r3`
       → `UBFX r0, r0, #0, #9`（掩码 `r3` 需在 `b` 后 dead、标志 dead；
       若保守检查判定 `r3` 仍活则跳过，该 TU 不变），raw −2 B，指令 −1，
       E 632 → 630 被对齐吸收 2 B，预测代码 688 → **688 B**（净 0）。
3. **R23 UBFX 窄化后的冗余掩码（须在 R22 之前运行，避免 R22 抢先改写）**：
   - (A) `UBFX rD, rS, #l, #w` + `MOVW rT, #mask` + `AND/ANDS rD, rT`
     （`mask == (1u << w) - 1u`，2 操作数，`rT != rD`，`rT` 在第三行后 dead，
     第三行置标志被删须 `tdy_flive_after(c, fn, i + 2) == 0`，后两行无被
     引用标签，三行均 `tf_line_ok`）→ 删 `MOVW` 与 `AND` 两行（`UBFX` 已
     保证高位于零），省 **6 B**（`MOVW` 4 B + `AND` 2 B）。
     命中 `stm32f4xx_hal_rcc_ex.s` 256–258（`UBFX r3, r3, #6, #9`；
     `MOVW r4, #511`；`AND r3, r4`）。
   - (B) `UBFX rD, rS, #l, #w` + `AND rDst, rE, #imm`（3 操作数非 S 立即数
     形式，`rE == rD`，`(imm & ((1u << w) - 1u)) == ((1u << w) - 1u)`，
     `rDst` 低寄存器，`tdy_flive_after(c, fn, i + 1) == 0`，第二行
     `tf_line_ok`）：若 `rDst != rD` 改写为 `MOV rDst, rD`（4 B → 2 B，
     省 2 B）；若 `rDst == rD` 则删除 `AND` 行（省 4 B）。
     命中 `stm32f4xx_hal_rcc_ex.s` 261–262（`UBFX r3, r3, #28, #3`；
     `AND r1, r3, #7` → `MOV r1, r3`）。
   - 该 TU 合计 raw −8 B，指令 −2，预测代码 928 → **920 B**。
4. **R24 扩展 R1：`CMP rX, #0` + `BLS/BHI L` → `CBZ/CBNZ L`**：
   在既有 `tdy_rule_r1` 内，把条件分支接受集从 `BEQ/BNE` 扩展为
   `BEQ|BLS -> CBZ`、`BNE|BHI -> CBNZ`（`BLS` 无符号 `<= 0` 即 `== 0`
   且 Z=1；`BHI` 无符号 `> 0` 即 `!= 0` 且 Z=0），其余条件（`CMP rX, #0`
   2 操作数低寄存器、目标标签在函数中且前向偏移 `(delta - 4) <= 62`、
   标志 dead、`tdy_lab_unref`、`tdy_has_align`）完全沿用既有 R1。
   - 收益：删一条 16 位 `CMP`，**−2 B**（被对齐吸收时为 0）。
   - 实测全语料唯一满足条件命中 `stm32f4xx_hal.s` 94–95 `CMP r0, #0` +
     `BLS .L_HAL_InitTick_0` → `CBZ r0, .L_HAL_InitTick_0`；raw −2 B，
     指令 −1，预测代码 496 → **492 B**（与 R22 合计 −4 B）。
   - 另见 `stm32f4xx_ll_utils.s` 178 的 `CMP r4, #0` + `BHI`：目标标签在
     前（回边，R1 要求前向）且所在函数含 `IT`（只跑 R2/R6b），不命中。

**合计预期**：代码 **−36 B**（12,048 → **12,012**）；指令 **−17**（4,873 →
**4,856**）；7 个 TU 变化，逐 TU 预期：

| TU | 规则 | Δ 指令 | Δ 代码 |
| --- | --- | ---: | ---: |
| `stm32f4xx_hal.c` | R22×1、R24×1 | −2 | −4 B |
| `stm32f4xx_hal_exti.c` | R21×6（单用 5 + multi 1） | −6 | −12 B |
| `stm32f4xx_hal_gpio.c` | R21×4（单用 3 + multi 1） | −4 | −8 B |
| `stm32f4xx_hal_pwr.c` | R21×1 | −1 | 0 |
| `stm32f4xx_ll_utils.c` | R22×1 | −1 | 0 |
| `stm32f4xx_hal_rcc.c` | R22×1 | −1 | −4 B |
| `stm32f4xx_hal_rcc_ex.c` | R23×2（A×1、B×1） | −2 | −8 B |
| 合计 | — | **−17** | **−36 B** |

### 2.3 已评估但未选入（记录为后续候选或否决）

- **`MVN rT,rS` + `AND rT, rX`（目的等于临时寄存器）**：2 操作数形态
  `rD == rT` 无法用 2 操作数 `BIC`（会丢原值语义），改 3 操作数 `BIC rT,
  rD, rS` 为 4 B，与 `MVN` 2 B + `AND` 2 B 相比无字节收益，跳过
  （`stm32f4xx_hal_gpio.s` 428 案）。
- **`stm32f4xx_hal_gpio.s` 171 的 `MVN r7, r3` 链**：扫描区间含被引用标签、
  跨基本块，风险高，且 raw 省 2 B 也会被对齐吸收（净收益 0），保守跳过。
- **`MOVW r3, #63743`（`stm32f4xx_hal_cortex.s` 185）**：掩码非连续位段，
  无法用单条 `UBFX` 表示，否决。
- **`MOVW r7, #4095` + `AND r8, r3, r7`（`stm32f4xx_hal_rcc_ex.s` 163）**：
  `r8` 为高寄存器，`UBFX` 仅支持低寄存器目的，否决。
- **`MVN` 后 `UXTH`/`UINT` 转换链（`stm32f4xx_hal_flash_ex.s`）**：
  `MVN; UXTH; AND` 链不满足 R21/R22 形状，否决。
- **`stm32f4xx_hal.s` 104 `MVN r0, r2`（r2 = 0）后接 `MOV`/`BL`**：非掩码
  消费者，不适用 R21。
- **历史否决项不变**：重复字面量加载、store→load 转发、`UBFX #1` + `LSLS`、
  `CMN rX, #1`、MOVT 配对放开、条件 MOV、IT 条件化、多 bit mask 的
  `ANDS`+分支取反。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**，R21/R22/R23/R24 并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`），
   运行位置仍为 `ark_tidy_text`。
   - 函数内规则驱动顺序：`r15 → r14 → r11 → r12 → r16 → r17 → r18 →
     r21 → r23 → r22 → r7 → r8 → r9 → r10 → r1 → r2 → r5 → r6a → r6b →
     r3 → r20`（R21 在 `r18` 之后，R23 先于 R22；R24 在既有 `r1` 内部
     扩展；含 IT 函数仍只跑 R2/R6b）。
   - `-fno-opt-tidy` 仍保证 **off-is-off**：与 S223 OFF 臂逐字节相同
     （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响的 pin 脚本、`docs/S224TIDY*.md` 及根 `arkcc.exe` 构建产物；
     不改 config/main/预设/`Makefile` 旗标表。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,856 指令 / 12,012 代码字节 / 文本实测
     回填**；硬目标 **代码 ≤ 12,012 B 且严格小于 12,048 B**。
   - 仅 §2.2 表列 7 个 TU 变化（逐 TU 变化与下表一致，允许 ±2 B/单元偏差，
     须在 §6 记录）；其余 88 个 TU 的 `-c` 对象与 `-S` 文本逐字节不变。
   - 逐 TU 预期（ON 代码字节，含字面量池；基线为 S223）：

   | TU | S223 指令 / 代码 / 文本 | S224 预期指令 / 代码 | Δ 代码 |
   | --- | --- | --- | ---: |
   | `stm32f4xx_hal.c` | 185 / 496 / 9,467 | 183 / 492 | −4 B |
   | `stm32f4xx_hal_exti.c` | 241 / 564 / 8,523 | 235 / 552 | −12 B |
   | `stm32f4xx_hal_gpio.c` | 351 / 868 / 10,234 | 347 / 860 | −8 B |
   | `stm32f4xx_hal_pwr.c` | 151 / 392 / 7,201 | 150 / 392 | 0 |
   | `stm32f4xx_ll_utils.c` | 271 / 688 / 11,072 | 270 / 688 | 0 |
   | `stm32f4xx_hal_rcc.c` | 720 / 1,832 / 25,932 | 719 / 1,828 | −4 B |
   | `stm32f4xx_hal_rcc_ex.c` | 345 / 928 / 12,609 | 343 / 920 | −8 B |

   - 每处变换只允许 §2.2 所列规则形状的行变化，不得出现规则外的指令改写、
     寄存器重编号或新常量。
3. **语义**：只允许 §2.2 所列 R21/R22/R23/R24；每条都做保守合法性检查
   （活跃性、外部共享尾追查、标签引用、宽度/范围、标志跟踪），不满足即
   放弃；不得改地址、硬编码函数名/偏移、关闭其它 pass、改夹具期望值凑数；
   不修既有语义缺陷。
4. **测试与 pin**：`tests/run_tidy_tests.py` 按实测刷新 `ON_PIN`、`GOAL`、
   `CHANGED`（含 ON 文本 sha256）、`SHAPE` 及文档头注释；OFF pin 必须不变；
   断言逻辑不改。负夹具新增 R21/R22/R23/R24 边界形状（R21 源/临时寄存器
   不匹配、临时寄存器之后仍活、multi 链中遇 CALL 或被读 `rT`；R22 非连续
   位段、高寄存器、`rT` 仍活、标志仍活；R23 掩码不等于 `(1<<w)-1`、
   目的高寄存器；R24 非零 `CMP` 立即数、回边目标），两臂文本与返回值相同
   （有 unicorn 时执行）。
5. **局部回归（全量 `make test` 须另行请示）**：`tests/run_tidy_tests.py`、
   `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_reload_tests.py`；其余脚本若
   因同一变换失败，只允许按其 pin 实测值刷新且不得改断言逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自编码宽度退宽或某候选
   因保守检查被跳过；必须：总代码严格低于 12,048 B、仅 §3.2 表内 7 个 TU
   变化、在 §6 如实报偏差与归因；不得回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告；工作区既有未提交 WIP 文件保持
   原样（不提交、不回滚、不删除）；不删任何文件；不新建分支；逐文件
   `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段新增
   `tdy_rule_r21`（含单用与 multi 标量扫描）、`tdy_rule_r23`（A/B 两形态）、
   `tdy_rule_r22`（2/3 操作数两形态），并在 `tdy_rule_r1` 内扩展 `BLS/BHI`
   映射到 `CBZ/CBNZ`；段头规则注释清单补 R21–R24。
2. 在 `ark_tidy_text` 驱动处把 `r21 → r23 → r22` 插在 `r18` 之后；
   复用 `tdy_live_after2`、`tdy_flive_after`、`tdy_lab_unref`、`tf_line_ok`、
   `tf_fmt`、`s199_is_low_tok`、`rl_regnum`。
3. 宿主构建 → 用 95 TU 测量脚本重测 ON/OFF（逐 TU 核对预测与对齐）→
   刷新 `tests/run_tidy_tests.py` 的 pin/shape/负夹具 → 局部回归 →
   回填 §5/§6/§7 → 逐文件提交、推送 → 交付体积对比（GCC 13.2.1 / armcc）。

---

## 5. 实现记录与实测读数

### 5.1 源码改动与构建

- 仅改 `src/backend/arm/backend_arm.c`（`#if ARKCC_FEATURE_OPT_TIDY` 段）：
  - `tdy_rule_r1`：R24 扩展（`BEQ|BLS -> CBZ`、`BNE|BHI -> CBNZ`）；沿用
    `CMP rX,#0`、低寄存器、`!fn->flo[i+1]`、`tdy_lab_unref`、目标索引
    > i+1、前向 delta 4..66（偶数）、无 `.align`、`tf_line_ok` 等条件。
  - 新增 `tdy_r21_use` / `tdy_rule_r21`：单用与 multi 链两种形态，改写为
    `BIC/BICS` 并置空删除 `MVN` 行。
  - 新增 `tdy_rule_r23`：形态 (A) 删 `MOVW`+`AND`，形态 (B) 改 `MOV` 或删
    `AND`。
  - 新增 `tdy_contig_field` / `tdy_rule_r22`：连续位段 `MOVW`+`AND(S)` ->
    `UBFX`（2/3 操作数两形态），置空删除 `MOVW` 行。
  - `ark_tidy_text` 驱动按 `r15 r14 r11 r12 r16 r17 r18 r21 r23 r22 r7 r8
    r9 r10 r1 r2 r5 r6a r6b r3 r20` 调用；含 `IT` 函数仍只跑 `r2/r6b`；
    段头规则注释清单补 R21–R24。不新增旗标/开关，不改 config/main/预设/
    `Makefile` 旗标表。
- 宿主构建（32 位 mingw gcc 交叉宿主构建命令：`make OS=Windows_NT
  CC=<gcc> arkcc.exe`，命令行传入 `TMP/TEMP/TMPDIR`）0 错误，103 warning
  （与基线同数，新增代码区零新增警告）；根 `arkcc.exe` 已重建。

### 5.2 95 TU 实测（`-target arm -O2 -mcpu Cortex-M4 --reloc-data`）

- **OFF**（`-O2` + 82 显式旗标 + `-fno-opt-tidy`）：**4,923 / 12,192 /
  200,519**，与 S223 逐项一致（off-is-off）。
- **ON**（`-O2`）：**4,858 指令 / 12,004 代码字节 / 199,390 文本字节**
  （S223：4,873 / 12,048 / 199,597；Δ **−15 指令 / −44 B / −207 文本字节**）。
- 达标：硬目标 ≤ 12,012 B（余量 8 B）且严格低于 12,048 B；对 GCC 13.2.1
  （12,220 B）低 216 B（**0.9823×**）；对 armcc 5.06u7（13,920 B）低
  1,916 B（**0.8624×**）。
- 范围：13 个 TU 变代码字节、14 个 TU 变文本、其余 81 个逐字节相同；无
  单元增长；全部 changed unit 函数集与标签集保持；14 个 `CHANGED` 合计
  **−65 指令 / −188 B / −1,129 文本字节**。

逐 TU（S223 ON -> S224 ON）：

| TU | 规则命中 | S223 指令/代码/文本 | S224 指令/代码/文本 | Δ 指令 / Δ 代码 | ON 文本 sha256（前 12 位） |
| --- | --- | --- | --- | ---: | --- |
| `stm32f4xx_hal.c` | R24×1 | 185 / 496 / 9,467 | 184 / 496 / 9,457 | −1 / 0 | `44f673d8f280` |
| `stm32f4xx_hal_exti.c` | R21 单用×5 | 241 / 564 / 8,523 | 236 / 552 / 8,453 | −5 / −12 B | `acffd9579d47` |
| `stm32f4xx_hal_gpio.c` | R21 单用×3 + multi×1 | 351 / 868 / 10,234 | 347 / 856 / 10,178 | −4 / −12 B | `1a87d3a5cfba` |
| `stm32f4xx_hal_pwr.c` | R21 单用×1 | 151 / 392 / 7,201 | 150 / 388 / 7,187 | −1 / −4 B | `26e50719f2ed` |
| `stm32f4xx_hal_rcc.c` | R22 3-op×1 | 720 / 1,832 / 25,932 | 719 / 1,828 / 25,918 | −1 / −4 B | `b0b2fcf7ad8f` |
| `stm32f4xx_hal_rcc_ex.c` | R23 (A)×1 + (B)×1 | 345 / 928 / 12,609 | 343 / 920 / 12,574 | −2 / −8 B | `27bee7f2ac04` |
| `stm32f4xx_ll_utils.c` | R22 2-op×1 | 271 / 688 / 11,072 | 270 / 684 / 11,064 | −1 / −4 B | `e111c52a913d` |
| 合计 | — | — | — | **−15 / −44 B** | — |

其余 7 个在 S223 已变化的单元（`main.c`、`stm32f4xx_hal_cortex.c`、
`stm32f4xx_hal_dma.c`、`stm32f4xx_hal_dma_ex.c`、
`stm32f4xx_hal_flash.c`、`stm32f4xx_hal_flash_ex.c`、
`stm32f4xx_hal_pwr_ex.c`）的 ON 元组与 sha256 不变。

### 5.3 测试与 pin 刷新

- `tests/run_tidy_tests.py`：`ON_PIN=(4858,12004,199390)`、`GOAL=12012`、
  `saved 144->188`、7 个目标 TU 的 ON 元组与 sha256、`SHAPE` 追加 R21–R24
  形状、文档头注释；`OFF_PIN` 不变、断言逻辑不改。
- 负夹具新增 15 个函数覆盖 §3.4：`r21_live`、`r21_mismatch`、`r21_call`、
  `r21_read`；`r22_noncontig`、`r22_2op_high`、`r22_live6`、
  `r22_flags_live`；`r23_smallmask2`、`r23_mov2`、`r23_A_bad2`、
  `r23_A_bad3`、`r23_hit_high`；`r24_nonzero`、`r24_b2`。两臂整段文本与
  代码逐字节一致，每个函数块 untouched，unicorn 返回值 / 512 B 快照 / sp
  相同。
- 其余脚本按实测刷新 pin（断言逻辑不改）：`run_o2preset_tests.py`
  （`OFF_PIN=(4965,12236,204932)`、`ON_PIN=(4858,12004,199390)`、
  `O2NOFOLD=(5614,14288,225464)`、`NOINLINE1=(4901,12092,203141)`、
  `NODEADLOAD=(4885,12072,200457)`、`NORELOAD=(4895,12084,200114)`；
  `O2NOALL` 不变；`CHANGED` 的 exti/gpio/rcc/ll_utils 项更新）；
  `run_opreset_tests.py`（O2/O3 `(4858,12004,199390)`、O2nofold
  `(5614,14288,225464)`、O1all `(5044,12476,208319)`；O0/O1/O2noall 不变）；
  `run_chainpred_tests.py`（`CROP_PIN=(4999,12308,214088)`）；
  `run_reload_tests.py` 无 pin 变化。

### 5.4 局部回归（不含全量 `make test`）

- `tests/run_tidy_tests.py`：all checks passed（含裁剪构建子检查）。
- `tests/run_o2preset_tests.py`：all checks passed。
- `tests/run_opreset_tests.py`：all checks passed。
- `tests/run_chainpred_tests.py`：all checks passed（含裁剪构建子检查）。
- `tests/run_reload_tests.py`：all checks passed（2 skipped，为脚本既有的
  自然 C 夹具零命中项）。

---

## 6. 判据修订与偏差说明

§3.2 期望表保持原样、未回头修改。实际 12,004 B 比期望 12,012 B 少 8 B，
指令 4,858 比期望 4,856 多 2 条；逐 TU 偏差与归因：

1. **`stm32f4xx_hal.c`（实际 184/496/9,457，期望 183/492）**：R22 被保守
   跳过。该处原形为 `AND r1, r0` + `MOV r0, r1`（`MOVW r0, #4095` 之后，
   掩码目的寄存器形态），R16（交换律 + MOV 折叠）先把它改写为
   `AND r0, r1` 并删除 `MOV`，同时把该行标记为已编辑；随后 R22 的
   `tf_line_ok` 因该行已被编辑返回假而放弃（同轮内被先前规则改写的行，
   后续规则自动保守放弃）。因此该单元仅 R24（`CMP r0, #0` + `BLS
   .L_HAL_InitTick_0` -> `CBZ r0, .L_HAL_InitTick_0`）命中：指令 −1，
   代码 0 B（对齐 / 池吸收）。
2. **`stm32f4xx_hal_exti.c`（实际 236/552/8,453，期望 235/552）**：R21
   multi 被保守跳过。multi 扫描对每个匹配指令先查写源寄存器（`W rs`）再
   查写临时寄存器（`W rt`）；本例链首 `MVN r4, r4` 满足 `rt == rs`，每次
   匹配的写集合都含 `rs` 位，扫描提前放弃。仅 5 处单用 `BIC` 命中：指令
   −5、代码 −12 B（代码与期望一致）。
3. **`stm32f4xx_hal_gpio.c` / `stm32f4xx_hal_pwr.c` /
   `stm32f4xx_ll_utils.c` 各比期望表多省 4 B**（gpio −12 B vs −8 B；pwr
   −4 B vs 0；ll_utils −4 B vs 0）：按 §0.5 口径以 `-c` 对象实测的编码
   宽度与对齐吸收为准，读数见 §5.2 逐 TU 表。
4. `stm32f4xx_hal_rcc.c` 与 `stm32f4xx_hal_rcc_ex.c` 与期望完全一致。仅
   §3.2 表列 7 个 TU 变化，其余 88 个 TU 的 `-c` 对象与 `-S` 文本逐字节
   不变（满足 §3.6）。

合计：总代码 12,004 B 严格低于 12,048 B、且达冻结上限 12,012 B（余量
8 B）；所有偏离均为保守跳过或实测编码宽度，未改 §3.2 期望。

---

## 7. 未做与限制

- 全量 `make test` / `ci_gate` 须用户明确许可，本批未跑；本批只跑 §3.5
  的 5 个局部回归。
- 未增强 R21 multi（未调整 `W rs` 检查顺序以放行 `rt == rs` 链），未重排
  R22 与 R16 的先后：本批已满足预注册目标且有余量，避免引入未预注册的
  规则交互语义；列为后续候选。
- R21 multi 扫描保守上限为 use ≤ 16、branch ≤ 8，遇 `CALL`/`RET`/`BAR`
  或未匹配读 `rT`、写 `rS` 即放弃；单用要求 `rT` 在消费者后 dead。
- 不修既有语义缺陷、不改其它 pass、不新增旗标或开关；工作区既有未提交
  WIP 保持原样，未删除任何文件。
- 结论只对这 95 个 TU、`-target arm -O2 -mcpu Cortex-M4 --reloc-data`
  成立。
