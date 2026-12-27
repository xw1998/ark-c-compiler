# S219：局部 peephole 清理（`tidy`，继续收窄与 GCC 的体积差距）

[English](S219TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-27，HEAD `d09b769` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S218 之后用户的
「继续把和 GCC 剩下的差距收掉，下一批接着做」。§3 的冻结判据在**改动任何
源码之前**写死并先单独提交、推送；§5 / §6 / §7 在实现与局部验证后回填。
不跑全量 `make test`（须另行请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` 相同的 95 个 TU，同一组 `-I` 与宏 `STM32F401xE` /
   `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核：95 TU 合计 **4,923 指令 / 12,192 代码字节 / 200,519 文本字节**，
   与 S218 §5 一致，未漂移。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**（`docs/GCC_BASELINE.md`），
   armcc 5.06u7 **13,920 B**；当前 arkcc 12,192 B 已低于 GCC 28 B（0.9977×）。
5. **编码前提**：本批的收益依赖后端真实编码宽度（16 位/32 位），而不是
   `-S` 文本回汇编后的宽度——`arkcc` 直接汇编 `.s` 时对 `B<cc>` 与字面量
   `LDR` 取保守宽编码，与 `-c` 直出的对象不同。所有「可省字节」均在 `-c`
   对象上核对（见 §2）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「继续把和 GCC 剩下的差距收掉，下一批接着做」

**硬目标**：95 TU `-O2` 代码字节严格低于 S218 的 12,192 B，且 ≤ **12,156 B**
（至少再省 36 B）；按 §2 实测预期 **12,144 B**（较 GCC 13.2.1 少 76 B）。

---

## 2. 只读调研（写判据前已确认的事实，来自当前 `-O2` 文本与 `-c` 对象字节）

### 2.1 现状 pin（S218 后）

- 95 TU `-O2`：4,923 指令 / 12,192 代码字节 / 200,519 文本字节。
- 候选变化只落在 9 个 TU：`stm32f4xx_hal_dma_ex.c`、`stm32f4xx_hal_flash.c`、
  `stm32f4xx_hal_flash_ex.c`、`stm32f4xx_hal_rcc.c`、`stm32f4xx_ll_utils.c`、
  `stm32f4xx_hal.c`、`system_stm32f4xx.c`、`stm32f4xx_hal_cortex.c`、
  `stm32f4xx_hal_pwr_ex.c`；其余 86 个 TU 预期逐字节不变。

### 2.2 拟选规则（TU 级文本 pass，挂在 chainpred 之后，复用 `TlfCtx` 基础设施）

1. **R1 零比较分支融合**：`CMP rX,#0` + `BEQ/BNE L` → `CBZ/CBNZ rX,L`。
   - 条件：rX ∈ r0..r7（CBZ/CBNZ 只有低寄存器 T1 编码）；L 在本 TU 内；
     分支为 16 位 T1 且目标在 CBZ 前向可达范围（0..126 字节）内；标志在
     两出口均 dead；无 IT 块。
   - 收益：`CMP`(2 B) 消失，`Bcc`(2 B) → `CBZ`(2 B)，每处 **−2 B**。
   - 实测可触发 **2 处**：`stm32f4xx_ll_utils.c` 的
     `CMP r0,#0; BNE .L_LL_PLL_ConfigSystemClock_HSE_0`（目标 +74 B）、
     `CMP r7,#0; BNE .L_UTILS_EnablePLLAndSwitchSystem_2`（目标 +76 B）。
   - 不可触发（已核对）：`flash.c`/`flash_ex.c` 两处寄存器是 r9/r10（高寄存器，
     无 CBZ 编码）；`rcc.c` 的 `CMP r1,#0; BEQ` 目标 +236 B，超出 CBZ 范围。
2. **R2 死比较删除**：`CMP/CMN/TST/TEQ` 之后所有路径在读到标志前先写标志
   （即标志 dead-out）且该指令不是任何分支目标时删除。
   - 实测 **1 处**：`stm32f4xx_ll_utils.c` 的 `CMP r3, #49152`（32 位编码 4 B），
     其后紧跟第二个 `AND r3, r4, #49152` 与 `CMP r3, #32768`，中间的
     `.L_LL_SetFlashLatency_22/_2/_3` 无任何引用。收益 **−4 B**。
3. **R3 字面量 PUSH/POP 往返消除**：`LDR rA, .Llit_X` + `PUSH {rA}` … `POP {rB}`
   → 删 `LDR` 与 `PUSH`，`POP {rB}` 改写为 `LDR rB, .Llit_X`。
   - 条件（全部满足才做）：rA、rB 为低寄存器；POP 为单寄存器；从 PUSH 到 POP
     的区域无 CALL/BL/BLX、无其它 PUSH/POP、无任何 sp 访问、无 IT；区域内每个
     节点的后继仍在区域内（所有路径都到 POP）、区域外无跳入；rA 在
     PUSH 之后到被覆盖前不被读（即原 LDR 值只经栈传给 rB）；改写后
     `LDR rB` 在 16 位字面量窗口内（否则收益降为 2 B，仍合法）。
   - 收益：原 `LDR`(2 B)+`PUSH`(2 B)+`POP`(2 B)=6 B → `LDR`(2 B)，每处 **−4 B**。
   - 实测 **4 处**，全在 `stm32f4xx_hal_dma_ex.c` 的
     `HAL_DMAEx_MultiBufferStart_IT`（PUSH 行 328/537/758/826，POP 行
     355/580/787/851，均为 `LDR r0,.Llit_ps_k; PUSH {r0}` → `POP {r1}`）。
4. **R4 分支穿线（branch-to-branch）**：若标签 L 的唯一可达方式是跳转
   （前一条真实指令为无条件转移/BX/POP pc/函数首），且 L 的第一条真实指令是
   `B T`（T 为本 TU 内标签），则把所有指向 L 的分支改指 T，并删除 `B T`。
   - 条件：所有引用 L 的分支（B/Bcc/CBZ/CBNZ）改指 T 后编码不超范围
     （16 位 Bcc ≤ +254，CBZ ≤ +126，B ≤ ±2048）；L 至少 1 个引用；无外部
     引用/无 .loc 等数据指令夹在中间。
   - 收益：删除 `B T`（16 位 2 B），每处 **−2 B**。
   - 实测预期 **7 处**：`hal_cortex.c` 的 `.L___NVIC_GetActive_0`、
     `hal_flash.c` 的 `.L_HAL_FLASH_OB_Unlock_1`、
     `hal_pwr_ex.c` 的 `.L_HAL_PWREx_DisableBkUpReg_1`（均指向 `.Ltailfold_N`），
     以及 `hal_rcc.c` 的 `.L_HAL_RCC_OscConfig_27/_96/_142/_198`。
   - 不触发（已核对）：`hal_rcc.c` 的 `_7`（引用是 CBNZ，到目标 >126 B）、
     `_186`（引用是 BMI，到目标约 150 B，超 Bcc 范围）；其余「标签后紧跟 B」
     的多数是 fallthrough 可达（不能删），或引用数为 0（标签本身就是流程）。
5. **R5 `MOVW rD,#imm` → `MOVS rD,#imm`**：rD ∈ r0..r7，imm ∈ 0..255，标志在
   此后 dead（到下一条写标志的指令前无读标志），且 MOVW 不在 IT 块内。
   - 收益：MOVW 恒 4 B → MOVS 2 B，每处 **−2 B**。
   - 实测 **2 处**：`stm32f4xx_hal.c` 行 397 `MOVW r1,#12`、
     `system_stm32f4xx.c` 行 96 `MOVW r1,#20`（均在 `__arkcc_init_globals` 桩的
     `.arkdata` 之后，随后 MOVT + CMP/MOV 先写标志；reload 的 N 规则只处理
     `.cfi_startproc` 函数，故这两处未处理）。
6. **R6a 窄加载重复删除**：同一直线区域内
   `LDRB/LDRH/LDRSB/LDRSH rD, [rB,#off]` 重复且 rD 已持有同一 (rB,off) 值、
   rB 非 constmask（非字面量常量地址，避免 MMIO volatile）、中间无 store/
   call/分支/标签被引用/写 rB 或 rD。
   - 收益：删 1 条 LDRB（2 B），**−2 B**。
   - 实测 **1 处**：`stm32f4xx_hal_flash_ex.c` 行 241 `LDRB r1, [r4, #24]`
     （与行 238 重复，中间只有 `AND r2, r1, #128`）。
7. **R6b 同目的寄存器纯运算重复删除**：无 S 标志的纯 ALU 指令
   （AND/ORR/EOR/BIC/ADD/SUB/LSL/LSR/ASR/ROR 等）与前一条同助记符、同操作数
   文本、同目的寄存器相同，中间无分支/调用/被引用标签、无写其操作数寄存器。
   - 收益：删 1 条 32 位 AND（4 B），**−4 B**。
   - 实测 **1 处**：`stm32f4xx_ll_utils.c` 行 112 的第二个
     `AND r3, r4, #49152`（在 R2 删除死 CMP 之后与前一条相邻）。

**合计预期**：指令 −20、代码 −48 B（12,192 → **12,144**）、文本约 200,0xx
（以实测为准）；9 个 TU 变化，逐 TU 预期：

| TU | 规则 | 代码变化 |
| --- | --- | ---: |
| `stm32f4xx_hal_dma_ex.c` | R3×4 | −16 |
| `stm32f4xx_ll_utils.c` | R1×2、R2、R6b | −12 |
| `stm32f4xx_hal_rcc.c` | R4×4 | −8 |
| `stm32f4xx_hal_flash.c` | R4 | −2 |
| `stm32f4xx_hal_flash_ex.c` | R6a | −2 |
| `stm32f4xx_hal.c` | R5 | −2 |
| `system_stm32f4xx.c` | R5 | −2 |
| `stm32f4xx_hal_cortex.c` | R4 | −2 |
| `stm32f4xx_hal_pwr_ex.c` | R4 | −2 |

### 2.3 已评估但未选入（记录为后续候选）

- `STR rD,[rB]; LDR rE,[rB]` → `MOV rE,rD`：两者同为 2 B，无字节收益。
- `LSL rD, rS, #0`（2 处）：`MOV` 同为 2 B，无收益；若 rD==rS 才可删，但无此例。
- `LDR rA,.Llit; MOV rB,rA`（4 处）：rA 后续仍被使用，需跨块 copy prop。
- `dma_ex` 键计算跨臂重复、`HAL_DMA_IRQHandler` 循环不变量：需 CSE/LICM，
  通用化与正确性成本高，另批。
- `CMP rD,#0` 紧跟已设标志的 S 指令：全语料 0 处。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：新增独立 pass **`-fopt-tidy`**（负旗标 `-fno-opt-tidy`），
   裁剪宏 **`ARKCC_FEATURE_OPT_TIDY`**（默认 1；`=0` 时按现有 C3900U 约定按名
   拒绝 `-fopt-tidy`，`-O2` 预设不启用它，其余旗标不变）。名字不用 `peep`：
   已有旧 pass `-fopt-peep`（栈上寄存器拷贝消除）。
   - 进入推荐链（`-fopt-all` / `-fno-opt-all` 与各测试显式链：78 → **79** 旗标）
     与 `-O2` / `-O3` 预设（81 → **82**）；`-O1` 与 `-O0` 不启用。
   - 默认开、可裁剪、**off-is-off**：`-fno-opt-tidy` 臂与加入本 pass 前逐字节
     相同。
   - 运行位置：TU 级文本 pass，挂在 `ark_chainpred_text` 之后（`arm_emit`
     pass 链末尾）；不新增文件、不改其它 pass 逻辑。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2`：预期 **4,903 指令 / 12,144 代码字节 / 文本约 200,0xx**；
     硬目标 **代码 ≤ 12,156 B 且严格小于 12,192 B**。
   - 仅 §2.2 表列 9 个 TU 变化（逐 TU 变化与表一致，允许 ±2 B/单元的编码
     宽度偏差，须在 §6 记录）；其余 86 个 TU 的 `-c` 对象与 `-S` 文本逐字节
     不变。
   - 每处变换只允许 §2.2 所列规则形状的行变化，不得出现规则外的指令改写、
     寄存器重编号或新常量。
3. **语义**：只允许 §2.2 所列 R1–R6b 变换；每条都做保守合法性检查（标志
   liveness、分支范围、标签引用计数、sp/调用、constmask、IT），不满足即
   放弃；不得通过改地址、硬编码函数名/偏移、关闭其它 pass、改夹具期望值
   来凑数；不修既有语义缺陷。
4. **允许刷新 pin 的脚本（必须实测、逐项回填 §5）**：只允许刷新含本 pass 的
   臂上由本变换引起的 pin，差值须与 §3.2 一致；出现差值之外的任何变化一律
   视为失败，停下复核。`-fopt-all` 与显式链脚本按实测刷新，不改断言逻辑：
   - `tests/run_o2preset_tests.py`（`PASSES78→79`、`PASSES81→82`、
     `CHANGED`、`ON_PIN` 等含本 pass 的臂）；
   - `tests/run_opreset_tests.py`（`GROUP_B` 增 `tidy`，`len(PASSES)==79`；
     `O2`/`O3`/`O2nofold`/`O1all` 等含本 pass 的臂按实测刷新；`O0`/`O1`/
     `O2noall` 必须不变）；
   - `tests/run_reload_tests.py` 与 S217 全量门禁暴露的 16 个漂移脚本
     （`run_bytefold`、`run_deadload`、`run_deepfold`、`run_dupfold`、
     `run_guardarm`、`run_guardfold`、`run_inline1`、`run_lastfold`、
     `run_microfold`、`run_orphanframe`、`run_slimarm`、`run_slimfold`、
     `run_tailfold`、`run_thinfold`、`run_trimfold`、`run_widthfold`）；
   - 任何其它脚本若因同一变换失败，只允许按其 pin 的实测值刷新，并保持差值
     与 §3.2 一致；不得改断言逻辑。
5. **新增门禁**：新建 `tests/run_tidy_tests.py` 并挂 `Makefile` 的 `test:`
   目标（参照 `run_chainpred_tests.py` / `run_chainfold_tests.py` 的风格）：
   - 收益 pin：95 TU `-O2` 三元组、9 个变化单元的代码字节；
   - off-is-off：`-fno-opt-tidy` 文本与 `-c` 字节逐字节等于加入本 pass 前；
   - 裁剪构建：`-DARKCC_FEATURE_OPT_TIDY=0` 按名拒绝 `-fopt-tidy`（C3900U）
     且 `-O2` 预设不含该位、95 TU 合计等于 OFF pin；
   - 负夹具：R1–R6b 的边界形状不触发（高寄存器 CBZ、超范围 CBZ、标志活跃的
     死比较、含调用的 PUSH/POP 区域、可 fallthrough 的标签后 B、MOVW 后读
     标志、有 store 夹在中间的窄加载、constmask 基址等），两臂文本相同；
   - 执行夹具（有 unicorn 时）：改动涉及的函数返回值与关闭臂相同。
6. **偏差规则**：若 95 TU 实测与 §3.2 期望有差，只允许来自分支/字面量编码
   宽度（某处退为 32 位则收益少 2 B）或某候选因保守检查被跳过（少一处则
   少 2–4 B）；必须：总代码 ≤ 12,156 B、仅 §3.2 表内 9 个 TU 变化、在 §6
   如实报偏差与归因；不得回头改 §3.2 期望值。
7. **局部回归（全量 `make test` 须另行请示）**：`tests/run_o2preset_tests.py`、
   `tests/run_opreset_tests.py`、`tests/run_reload_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_tidy_tests.py`（新），以及任一
   pin 被刷新的漂移脚本；每跑一项如实报 PASS/FAIL 与读数；出现上述差值之外
   的失败即停下复核。
8. **构建与工作区**：宿主构建 0 新增警告；允许改
   `src/backend/arm/backend_arm.c`、`include/arkcc_config.h`、`include/config.h`、
   `src/config.c`、`src/main.c`（仅新增 C3900U 拒绝分支所在 hunk，不提交该文件
   既有 WIP 的其它改动）、上述测试脚本的 pin 表/新门禁、新 `Makefile` 目标、
   新增 `docs/S219TIDY*.md`；工作区既有未提交 WIP 文件保持原样（不提交、
   不回滚、不删除）；不删任何文件；不新建分支；逐文件 `git add`，不用
   `git add -A`。

---

## 4. 实现计划

1. 在 `backend_arm.c` 新增 `ark_tidy_text(AsmBuffer *b)`（TU 级文本 pass，照
   `ark_reload_text` 的脚手架：`df_lines_split` → 逐行 `cur[i]` → `.cfi_*` 配对
   `tlf_parse_fn` / `tlf_analyze` → 规则 → 写回 `AsmBuffer`）：
   - R1/R2/R5/R6a/R6b 用 `TlfFn` 的指令项、CFG 后继与 `li/lo/fli/flo` 活跃
     信息做检查；
   - R3 用 CFG 可达性 + 区域扫描（无 CALL/sp/PUSH/POP/IT、无外跳入）；
   - R4 用 TU 级标签引用计数（含 `.Ltailfold_*` 跨函数标签，做全 TU 文本扫描）
     与分支范围估算（保守上限）；所有编辑写 `cur[]` 并置 `edited[]`。
   - R5 需覆盖 `.arkdata` 之后的 `__arkcc_init_globals` 桩（不在
     `.cfi_startproc` 内）：用行级扫描 + 简单前向标志活跃判断。
2. 接线：`include/arkcc_config.h` 增 `ARKCC_FEATURE_OPT_TIDY`（默认 1，裁剪条件
   同 CHAINPRED：`STM32_MIN || !SSA_EMIT || !POOLSHARE` → 0）；`include/config.h`
   增字段；`src/config.c` 增默认 0、78 链启用（→79）、`config_apply_opt_all`
   包含、`-fno-opt-all` 清 0、旗标解析、`-v` 日志行；`src/main.c` 增
   `#if !ARKCC_FEATURE_OPT_TIDY` 的 C3900U 拒绝分支。
3. 构建（宿主 gcc，0 新增警告）→ 局部验证 → 新建 `tests/run_tidy_tests.py`
   并挂 `Makefile` → 按实测刷新 pin → 回填 §5 / §6 / §7 → 逐文件提交、推送
   → 交付体积对比（GCC 13.2.1 / armcc 5.06u7）。

---

## 5. 实现记录与实测读数

### 5.1 实现

- `src/backend/arm/backend_arm.c`：新增 `ark_tidy_text`（TU 级文本 pass）及
  `tdy_*` 辅助（行切分、标签引用扫描、CFG/活跃检查、7 条规则 R1–R6b 与
  `__arkcc_init_globals` 桩的行级 R5）；挂在 `arm_emit` 文本 pass 链的
  `ark_chainpred_text` 之后，由 `g_config.enable_opt_tidy` 控制。
- 接线：`include/arkcc_config.h` 新增 `ARKCC_FEATURE_OPT_TIDY`（默认 1，裁剪
  条件见 §6）；`include/config.h` 新增 `enable_opt_tidy`；`src/config.c` 增
  默认值 0、79 旗标推荐链、`-O2`/`-O3` 的 82 位预设、`-fno-opt-all` 清零、
  `-fopt-tidy` / `-fno-opt-tidy` 解析与 `-v` 日志；`src/main.c` 增
  `#if !ARKCC_FEATURE_OPT_TIDY` 的 C3900U 拒绝分支（只提交该 hunk）；`Makefile`
  的 `test:` 目标增 `test-tidy`。
- 构建：宿主 gcc `-Wall -Wextra -O2 -std=c99`，104 警告 / 0 error（与 S218
  持平，无新增警告）。
- 新增 `tests/run_tidy_tests.py`（收益 pin、off-is-off、逐单元形状、负夹具、
  裁剪构建），已挂 `Makefile`。

### 5.2 实测读数（95 TU，`-target arm -mcpu Cortex-M4 --reloc-data`）

| 臂 | 指令 | 代码字节 | 文本字节 |
|---|---|---|---|
| S218（`-O2` + 82 显式 flags + `-fno-opt-tidy`，OFF） | 4,923 | 12,192 | 200,519 |
| S219 `-O2`（ON） | **4,908** | **12,156** | **200,167** |
| 差 | −15 | **−36** | −352 |
| GCC 13.2.1 `-O2` | — | 12,220 | — |
| armcc 5.06u7 | — | 13,920 | — |

- 相对 GCC 13.2.1：12,156 / 12,220 = **0.9948×**（少 64 B）；相对 armcc
  5.06u7：12,156 / 13,920 = **0.8733×**（少 1,764 B）。
- 冻结硬目标 ≤ 12,156 B 达成（余量 0 B）；严格低于 S218 的 12,192 B。
- 95 个 TU 的 `-O2` 目标对象可链接为单一镜像（含 AEABI 运行库）：
  ON 24,100 B、OFF 24,360 B，ON 不大于 OFF。

逐 TU 变化（7 个 TU；其余 88 个 TU 的文本与对象代码逐字节不变；函数集合与
标签集合均不变）：

| TU | OFF 指令/码/文本 | ON 指令/码/文本 | Δ码 |
|---|---|---|---|
| `stm32f4xx_hal_cortex.c` | 318 / 800 / 12,849 | 317 / 800 / 12,822 | 0（对齐吸收） |
| `stm32f4xx_hal_dma_ex.c` | 484 / 1,132 / 25,555 | 480 / 1,124 / 25,505 | −8 |
| `stm32f4xx_hal_flash.c` | 333 / 828 / 12,872 | 332 / 824 / 12,842 | −4 |
| `stm32f4xx_hal_flash_ex.c` | 370 / 912 / 12,913 | 369 / 908 / 12,891 | −4 |
| `stm32f4xx_hal_pwr_ex.c` | 118 / 312 / 6,690 | 117 / 312 / 6,655 | 0（对齐吸收） |
| `stm32f4xx_hal_rcc.c` | 725 / 1,844 / 26,091 | 720 / 1,832 / 25,943 | −12 |
| `stm32f4xx_ll_utils.c` | 274 / 696 / 11,126 | 272 / 688 / 11,086 | −8 |
| 合计 | — | — | **−36** |

`stm32f4xx_hal.c` 与 `system_stm32f4xx.c` 最终**不再变化**（R5 修正，见 §6.4）。

### 5.3 各臂读数（均已写入测试 pin）

- OFF（`-O2` + 82 显式 flags + `-fno-opt-tidy`）：4,923 / 12,192 / 200,519；
  ON（`-O2`）：4,908 / 12,156 / 200,167。
- `-O2` + 79 显式链 flags（o2preset 的 OFF 臂）：5,026 / 12,416 / 205,869
  （S218 为 5,039 / 12,440 / 206,196）。
- `-O2 -fno-opt-all`：47,386 / 106,620 / 894,165（不变）。
- `-O2 -fno-opt-fold`：5,675 / 14,480 / 226,431（S218 为 5,725 / 14,592 / 227,717）。
- `-O1 -fopt-all`：5,103 / 12,656 / 209,233（S218 为 5,114 / 12,672 / 209,520）。
- 单关：noinline1 4,959 / 12,268 / 204,027；nodeadload 4,935 / 12,220 / 201,241；
  noreload 4,947 / 12,240 / 200,920。
- `-O0` 67,368 / 148,076 / 1,196,765、`-O1` 8,656 / 22,694 / 342,401 不变。
- chainpred 门禁（tidy 关以隔离语义）：ON 4,923 / 12,192 / 200,519；OFF（再关
  chainpred）5,060 / 12,488 / 215,168；裁剪构建（chainpred=0、tidy 开）
  5,044 / 12,448 / 214,802。
- 裁剪构建（`-DARKCC_FEATURE_OPT_TIDY=0`）：按名拒绝 `-fopt-tidy`（C3900U），
  仍接受 `-fno-opt-tidy`，`-O2` 预设掩码 tidy 位 0 / 其余 81 位 1，95 TU 合计
  等于 OFF pin（4,923 / 12,192 / 200,519）；只关 inline1 的裁剪构建 `-O2` 等于
  noinline1 pin。

### 5.4 局部回归（全部 PASS）

| 脚本 | 结果 |
|---|---|
| `tests/run_tidy_tests.py`（新） | all checks passed（1 skipped：unicorn missing） |
| `tests/run_opreset_tests.py` | all checks passed（2 skipped） |
| `tests/run_o2preset_tests.py` | all checks passed（2 skipped；链接冒烟 ON 24,100 B / OFF 24,360 B） |
| `tests/run_chainpred_tests.py` | all checks passed（1 skipped） |
| `tests/run_reload_tests.py` | all checks passed（2 skipped；读数不变） |

- 16 个漂移脚本（§3.4 所列）经 grep 核对：它们的 pin 来自不含 `tidy` 的显式
  旗标链，本 pass 不参与，故无需刷新；未逐个重跑。
- 全量 `make test` / `ci_gate` 未跑（须另行请示）。

---

## 6. 判据修订与偏差说明

1. **R1 触发 0 处**（§2.2 预期 2 处）：CBZ/CBNZ 的 16 位前向范围实测为 0..62
   字节（不是 §2.2 写的 0..126），两处候选（+74 B / +76 B）超出范围，保守
   跳过；收益比预期少 4 B。
2. **R3 触发 2 处**（§2.2 预期 4 处）：`stm32f4xx_hal_dma_ex.c` 只合并 2 组
   `PUSH {r0}`/`POP {r1}` 往返（代码 −8 B 而非 −16 B）；另外 2 组因保守检查
   （区域内有外跳入或 rA 在区间内被读）被跳过。
3. **R4 触发 5 处**（§2.2 预期 4 处，仅 rcc 一项即 5 处，含 `_186`）：比预期
   多 1 处合法的 B-to-B 线程化。
4. **R5 修正（重要）**：R5 初版也会改写 `__arkcc_init_globals` 桩里 bss 范围的
   `MOVW r1,#imm; MOVT r1,#8192` 地址对（`hal.c` 的 `#12`、`system` 的 `#20`），
   链接 95 个对象时报 `data address at offset 910 ... is not a MOVW/MOVT pair`
   （OFF 臂同样报错）。已修：R5 与 R5 stub 都跳过后随同寄存器 `MOVT` 的
   `MOVW`。修正后 `hal.c`、`system` 不再变化，变化单元由 9 变为 7，代码由
   12,148 B 回到 12,156 B（仍 ≤ 12,156 B 硬目标，余量 0 B）。该修正使实际
   收益为 −36 B，与 §1 硬目标下限一致。
5. **裁剪条件比 §4 计划更严**：`ARKCC_FEATURE_OPT_TIDY` 还要求
   `SSA_EMIT` / `POOLSHARE` / `DEEPFOLD` / `SLIMARM` / `TAILFOLD` 且非
   `STM32_MIN`，否则为 0。
6. **对齐吸收**：目标 `.text` 4 字节对齐 padding 使 `cortex`、`pwr_ex` 指令数
   减少而代码字节不变。
7. **IT 感知路径**：含 IT 块的函数（`ll_utils` 的 `LL_SetFlashLatency` 含
   `ITE NE`）只跑不依赖全量 liveness 的 R2/R6b，且只作用于 IT 块外指令。
8. **负夹具**：运行期夹具在 unicorn 中执行，因此夹具只用一个 bss 全局
   （`volatile u32 neg_word`）让编译器生成 `__arkcc_init_globals` 定义
   （启动桩会调用它），并把原写外设地址 `0x40020400` 的 `big_imm` 改为
   已映射 RAM 地址 `0x20000400`（unicorn 运行器只映射 flash 与
   `0x20000000` 起 128 KiB RAM）。该 bss 全局的 `MOVW/MOVT` 对同时是 R5
   行级 stub 的负边界：门禁确认 `__arkcc_init_globals` 中这对指令在两臂
   逐字节不变。首次带 unicorn 的全量门禁暴露了原夹具（无全局、外设地址）
   的两个问题，见 §8。
9. **测试 pin 刷新**：`run_tidy_tests.py` 新建；`run_opreset_tests.py`、
   `run_o2preset_tests.py`、`run_chainpred_tests.py` 按实测刷新 pin/形状表；
   `run_o2preset_tests.py` 的「8 units change code bytes」文案改为 9（与其
   `CHANGED` 表 9 项一致），断言逻辑未改。`run_reload_tests.py` 与 16 个漂移
   脚本读数不变。

---

## 7. 未做与限制

- R1 未触发（0 处）、R3 仅 2 处；若后续放宽 CBZ 变体（如长分支）可作为下一批
  候选。
- 运行期语义检查（tidy 负夹具、o2preset 运行期夹具、reload 夹具）需要
  unicorn：项目专用 venv（Python 3.12，unicorn 2.1.4）具备；默认
  Python 3.10 没有，用后者跑会 skip 这些检查。
- 局部回归 5 个脚本已跑；获许可后全量 `make test` 经 `tools/gate_resume.py`
  跑完 145 个目标，读数见 §8。
- 16 个漂移脚本未逐个重跑，仅 grep 核对其 pin 不含本 pass。
- 所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 8. 全量 `make test` 门禁（获许可后）

- 运行器：`tools/gate_resume.py`（串行、可断点续跑）；解释器用带 unicorn 的
  项目 venv Python（3.12.16 + unicorn 2.1.4），`TMP/TEMP/TMPDIR` 指向工具
  临时目录。
- 首次全量：145 个目标，144 PASS / 1 FAIL（`test-tidy`），总耗时 231m58s
  （约 3.87 h，145 个目标全部重跑）。
- 唯一失败项 `test-tidy` 的原因：此前该脚本只在不带 unicorn 的 Python 下
  跑过，unicorn 分支（负夹具镜像构建与执行）从未真正执行。带 unicorn 后
  暴露夹具两处问题：
  1. 夹具无任何全局，单文件镜像不生成 `__arkcc_init_globals` 定义，而启动
     桩调用它，链接报 `1 reference(s) cannot be resolved ...
     __arkcc_init_globals`；
  2. `big_imm` 写外设地址 `0x40020400`，而 unicorn 运行器只映射 flash 与
     `0x20000000` 起 128 KiB RAM，写操作触发未映射异常。
- 修正（只改 `tests/run_tidy_tests.py` 的负夹具，不改断言与 pin）：加一个
  bss 全局 `volatile u32 neg_word`；`big_imm` 地址改为 `0x20000400`。修正
  后该夹具两臂逐字节相同（text 3,473 B、code 256 B），6 个边界函数不变，
  返回值 64 与 512 B 快照、sp 一致；`__arkcc_init_globals` 的 `MOVW/MOVT`
  对在两臂也逐字节不变。
- 重跑（`gate_resume.py` 断点续跑，144 项缓存命中）：`test-tidy` PASS，
  1m45s；全量门禁 145/145 PASS（1 项重跑 + 144 项缓存）。
- 未改动 `arkcc.exe`、`Makefile` 或其他测试，其余 144 项指纹未变。
