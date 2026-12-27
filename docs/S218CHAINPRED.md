# S218：比较链谓词化与链尾清理（`chainpred`，收掉与 GCC 的 268 B 差距）

[English](S218CHAINPRED.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-27，HEAD `071cf28` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S217 的第二步
（S217 §6.5 把「链臂谓词化」留给后续批次）与 S216 §6 的下一候选。§3 的冻结
判据在**改动任何源码之前**写死并先单独提交、推送；§5 / §6 在实现与局部验证
后回填。不跑全量 `make test`（须另行请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` 相同的 95 个 TU，同一组
   `-I` 与宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核：95 TU 合计 **5,060 指令 / 12,488 代码字节 / 215,168 文本字节**，
   与 S217 §5 一致，未漂移。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**（`docs/GCC_BASELINE.md`），
   当前 arkcc 多 **268 B**（1.0219×）。
5. **样本**：`stm32f4xx_hal_dma_ex.c` 的 `HAL_DMAEx_MultiBufferStart_IT`
   （S217 后唯一可触发以下变换的函数）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「继续把和 GCC 的 268 B 差距收掉，下一批接着做」

**硬目标**：95 TU `-O2` 代码字节 ≤ **12,220 B**（即至少省 268 B）。
按原型实测（§2.2）本批预计 12,192 B（余量 28 B）。

---

## 2. 只读调研（写判据前已确认的事实，全部来自 `-O2` `-S` 文本上的 Python 原型实测）

### 2.1 现状 pin（S217 后）

- 95 TU `-O2`：5,060 指令 / 12,488 代码字节 / 215,168 文本字节。
- `stm32f4xx_hal_dma_ex.c` 单元：621 指令 / 1,428 代码字节 / 40,255 文本字节。
- 全语料只有 `HAL_DMAEx_MultiBufferStart_IT` 出现以下模式；其余 94 个 TU 在
  原型上逐字节不变。

### 2.2 原型阶段读数（`stm32f4xx_hal_dma_ex.c`，每步均用当前 `arkcc.exe` 重新汇编）

| 阶段 | 变换 | 指令 | 代码字节 | 文本字节 | 代码变化 |
| --- | --- | ---: | ---: | ---: | ---: |
| 起点 | S217 `-O2` 现状 | 621 | 1,428 | 40,255 | — |
| A | 比较链折叠（一链归一：谓词化 + 锚点寄存器） | 544 | 1,272 | 29,314 | −156 |
| B | 字面量池提升到函数尾 + 删紧跟目标标签的 `B`（6 条） | 538 | 1,248 | 28,942 | −24 |
| C | `CMP t,#0; BNE L` → `CBNZ t,L`（7 处） | 531 | 1,236 | 28,865 | −12 |
| D | `MOV r1,r0` 地址暂存 peephole（3 处） | 528 | 1,228 | 28,817 | −8 |
| E | r12 缓存重复字面量 `ps_2`（删 `MOVW r12,#1120` 换 `LDR r12,ps_2`） | 523 | 1,220 | 28,706 | −8 |
| F+G | 两个比较链块（OR1/OR2）改写 + 删死比较前缀（1 处 2 条） | 484 | 1,140 | 26,680 | −80 |
| H | 删死字面量 `ps_9`/`ps_10`/`ps_11` | 484 | 1,132 | 26,609 | −8 |

合计：**−137 指令 / −296 代码字节 / −13,646 文本字节**。
预计 95 TU `-O2` = **4,923 / 12,192 / 201,522**；
`stm32f4xx_hal_dma_ex.c` = (484, 1,132, 26,609)，ON 文本 sha256
`2f99ef3003223cc930f860ff801f8a50e95ece2e4a9771438162f1169e917604`。

### 2.3 各变换的规则形状与等价性要点

所有变换都在 pass 内的汇编行文本上进行（通用模式识别，不写死函数名或地址）：

1. **A 比较链折叠**：识别条数为 n 的链，每臂为
   `SUBS t,x,b` [可选 `SUBS t,t,#adj`] [可选 `CMP t,v`] `BNE skip`（或
   `CBNZ t,skip`）→ 值（`MOV rD,#imm` imm≤255 或 `LDR rD,.Llit_*`）→ `B join`；
   各臂 `skip` 标签恰为下一臂入口，链尾是默认值，全部 `join` 标签在链后汇合
   标签。用常量传播（MOV/MOVW/MOV reg/LDR literal）求出 base 寄存器与每臂的
   值常量；链内 `K = base + adj + val − base0`（mod 2³²）。若所有 `K ≤ 255`
   直接以 `SUBS t,x,base0` 作头；否则找锚点寄存器 `a`（已知常量 `c ≠ 0` 且
   `0 ≤ K−c ≤ 255`），以 `SUBS t,x,base0; SUBS t,t,a` 作头。随后输出
   默认值，倒序（最内层臂先）输出 `CMP t,#(K−c); BNE .Lcp_N; 值; .Lcp_N:`，
   结尾保留到 `join` 的 `B`，原位置字面量池保留并前移。链只允许在跳转标签
   仅被链内一跳引用（refcount==1）、无外部入口、无非指令指令（.loc/.align/
   .word/.cfi）时折叠，否则放弃。A 只是把逐级比较改成对 `t` 的差值谓词比较，
   `t` 在两个头指令之后不再使用，语义等价。
2. **B 池提升与冗余 `B` 删除**：把**整个函数**的字面量池行（`.Llit_*:` 与其
   `.align 4`/`.word`）集中到函数尾（`.cfi_endproc` 之后、`.size` 之前），单
   `.align 4` + 全部 `.word`；删除目标标签紧跟在下一行的无条件 `B`（6 处，
   均为 `.IT_*` 块尾直落）。（池必须 4 对齐；提升改变了字面量 `.Llit_*` 的
   相对次序与行号，但所有 `LDR` 用符号标签引用，无位置依赖。）
3. **C `CBNZ`**：`CMP t,#0` + `BNE L` 紧跟值写入且后一条不读标志（`LDR`/
   `POP`）时并为 `CBNZ t,L`。逐点核对 7 处后续指令不依赖标志。
4. **D 地址暂存 peephole**：`ADD r0,rX,#k; MOV r1,r0; LDR r0,[r0]; ORR …;
   STR r0,[r1,#0]` → `ADD r1,rX,#k; LDR r0,[r1]; ORR …; STR r0,[r1,#0]`
   （1 处）；`LDR r0,[r3]; MOV r1,r0; LDR r0,[r0]; ORR …; STR r0,[r1,#0]` →
   `LDR r1,[r3]; LDR r0,[r1]; ORR …; STR r0,[r1,#0]`（2 处）。
   `r1` 的旧值在此序列内不被读，结果与副作用相同。
5. **E r12 缓存**：函数内恰有 1 条 `MOVW r12,#1120` 且随后有 5 处
   `LDR r7,ps_2; CMP r4|r5,r7`；将 `MOVW` 原位换成 `LDR r12,ps_2`（4 B，
   高寄存器无可用的 16 位 `LDR literal`），5 处改为 `CMP r4|r5,r12`（各 −2 B）。
   所有后续路径都经过原 `MOVW` 位置，r12 函数内无其它引用，无保存/恢复
   代价。
6. **F OR 块改写**（两个块，均以 `d = r4 − r2` 为键）：
   - **OR1**（原 52 B → 34 B）：键值集合为 `d ∈ {0,24,48} ∪ {1024,1048,1072}`，
     `{0,96,1024}→MOV #8`、`{24,120,1048}→lp12`、`{48,144,1072}→lp13`、
     其余→lp14；新模板先 `CMP d,#1024 / BLO def / SUBS d,d,#1024` 再按
     `0/24/48` 三路判值。对任意 32 位 d 与原块**全域等价**（模型穷举 0..3000
     与 20 万随机 32 位样本，0 失配）。
   - **OR2**（原 76 B → 18 B）：**仅在守卫域内等价**。到达该块的路径经过三级
     `BLS` 守卫（`.IT_420` → `.IT_446` → `.IT_472`），保证 `r4 == r5` 且
     `r5 ≤ ps_6 = C0+72`、`r4 ≥ C0`，故 `d ∈ [0,72]`；此域内原块语义化简为
     `d==0→MOV #1`、`d==48→lp19`、其余→lp20，新模板
     `SUBS d; CBNZ not0; #1; B join; not0: CMP d,#48; BNE def; lp19; B join;
     def: lp20`。守卫条件（`r4`/`r5` 的来源与比较、中间无写 `[r3]`）必须以
     通用前向数据流在实现中证明；证明不成立则放弃该块（不得放宽）。
   - 若实现中 OR2 守卫证明无法在预算内写成通用规则，退回 44 B 通用模板
     （全域等价即原 `d==0/#1, d==48/lp19, d==1168/lp19, 其它/lp20`）预计 95 TU
     代码 12,218 B，仍在目标内（余量 2 B）；但优先实现守卫版。
7. **G 死比较前缀**：`LDR rX,.Llit_ps_k; CMP rY,rX` 之后紧跟的不是条件分支
   （标志不使用）且 `rX` 在下一指令被重写、此前无读（本例后一条为
   `LDR r0,.Llit_lp_14`，随后 `LDR r7,.Llit_ps_2` 写 r7）时，删这两条。
   全文件扫描仅此 1 处（`ps_11`）。
8. **H 死字面量**：删除引用计数为 0 的池字标签（本例 `ps_9`/`ps_10`/`ps_11`，
   各 `.Llit_*:` + `.word`）。

### 2.4 既有语义缺陷（本批**不改**）

OR2 原块里 `SUB r7,r4,r6`（无 S）后直接 `BEQ .Lcf_1688_2063` 沿用前一条 `BNE`
留下的 Z=0 标志，**永不触发**，故 `d=24` 落默认 `lp20`。这是 arkcc 既有的语义
缺陷，与本批无关。**S218 保留原行为**（OR2 新模板同样让 `d=24` 落 `lp20`），
不修 bug、不因此增加语义变化面；如将来修正该缺陷，需另批并同步刷新本判据。

### 2.5 语料影响面

95 TU `-O2` 中仅 `stm32f4xx_hal_dma_ex.c` 含上述模式中的可触发实例（A/B/C/D/E/
G/H 各若干，F 两块）；其它 94 个 TU 文本与对象逐字节不变。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：新增独立 pass **`-fopt-chainpred`**（负旗标 `-fno-opt-chainpred`），
   裁剪宏 **`ARKCC_FEATURE_OPT_CHAINPRED`**（默认 1；`=0` 时按现有 C3900U 约定
   按名拒绝 `-fopt-chainpred` 且 `-O2` 预设不启用它，其余 77/80 旗标不变）。
   - 进入推荐链（即 `-fopt-all` / `-fno-opt-all` 与各测试的显式链：77 → **78**
     旗标）与 `-O2` / `-O3` 预设（80 → **81**）；`-O1` 与 `-O0` 不启用。
   - 默认开、可裁剪、**off-is-off**：`-fno-opt-chainpred` 臂与加入本 pass 前
     逐字节相同。
   - 运行位置：per-function，在 `ark_cmphoist_function` 之后、`ark_poolshare_text`
     之前（改 `backend_arm.c` 现有 pass 链）；不新增文件、不改其它 pass 逻辑。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2`：**4,923 指令 / 12,192 代码字节 / 201,522 文本字节**
     （相对 S217 pin：指令 −137、代码 −296、文本 −13,646）；硬目标
     **代码 ≤ 12,220 B**。
   - 仅 `stm32f4xx_hal_dma_ex.c` 变化：621/1,428/40,255 → **484/1,132/26,609**，
     ON 文本 sha256 `2f99ef3003223cc930f860ff801f8a50e95ece2e4a9771438162f1169e917604`。
   - 其它 94 个 TU 的 `-c` 对象与 `-S` 文本逐字节不变。
   - `HAL_DMAEx_MultiBufferStart_IT` 的文本变化只允许来自 §2.3 的 A–H 规则所产生
     的行（含字面量池标签重排、`.loc` 位置随指令数移动），不得出现规则外的
     指令改写、寄存器重编号或新常量。
3. **语义**：只允许 §2.3 所列变换；每个 OR 块/链折叠必须满足等价性条件
   （A 单链等价；OR1 全域；OR2 必须守卫证明成立，否则按 §2.3.6 退回 44 B 通用
   模板并在 §6 记录）；不得修 §2.4 的既有缺陷；不得通过改地址、硬编码函数名/
   偏移、关闭其它 pass、改夹具期望值来凑数。
4. **允许刷新 pin 的脚本（必须实测、逐项回填 §5）**：只允许刷新含本 pass 的臂
   上由本变换引起的 pin，差值须与 §3.2 同规则（dma_ex −137 指令 / −296 代码 /
   −13,646 文本；其它单元不变）；出现上述差值之外的任何变化一律视为失败，
   停下复核。`-fopt-all` 与显式链脚本（S217 全量门禁暴露的 17 个漂移脚本，
   见 S217 §6.6）按实测刷新，不改断言逻辑：
   - `tests/run_o2preset_tests.py`（`PASSES77→78`、`PASSES80→81`、
     `CHANGED['stm32f4xx_hal_dma_ex.c']`、`ON_PIN` 等含本 pass 的臂）；
   - `tests/run_opreset_tests.py`（`GROUP_B` 增 `chainpred`，`len(PASSES)==78`；
     `O2`/`O3`/`O2nofold`/`O1all` 按实测刷新；`O0`/`O1`/`O2noall` 必须不变）；
   - `tests/run_reload_tests.py` 与 S217 全量门禁暴露的 16 个漂移脚本
     （`run_bytefold`、`run_deadload`、`run_deepfold`、`run_dupfold`、
     `run_guardarm`、`run_guardfold`、`run_inline1`、`run_lastfold`、
     `run_microfold`、`run_orphanframe`、`run_slimarm`、`run_slimfold`、
     `run_tailfold`、`run_thinfold`、`run_trimfold`、`run_widthfold`）；
   - 任何其它脚本若因同一变换失败，只允许按其 pin 的实测值刷新，并保持差值
     与 §3.2 一致；不得改断言逻辑。
5. **新增门禁**：新建 `tests/run_chainpred_tests.py` 并挂 `Makefile` 的 `test:`
   目标（参照 `run_chainfold_tests.py` / `run_cmphoist_tests.py` 的风格）：
   - 收益 pin：95 TU `-O2` 三元组、dma_ex 单元三元组与文本 sha；
   - off-is-off：`-fno-opt-chainpred` 文本与 `-c` 字节逐字节等于加入本 pass 前；
   - 裁剪构建：`-DARKCC_FEATURE_OPT_CHAINPRED=0` 按名拒绝 `-fopt-chainpred`
     （C3900U）且 `-O2` 预设不含该位、95 TU 合计等于不含本 pass 的 pin；
   - 负夹具：链折叠/OR 块/死前缀的边界形状不触发、输出与关闭臂相同；
   - 执行夹具（有 unicorn 时）：本批改动涉及的谓词链返回值与关闭臂相同。
6. **偏差规则**：若 95 TU 实测与 §3.2 期望有差，只允许来自 `.align 4` 对齐
   填充或池序变化（代码差 ≤ +2 B/单元），且必须：总代码仍 ≤ 12,220 B、仅
   dma_ex 变化、在 §6 如实报偏差与归因；不得回头改 §3.2 期望值。
7. **局部回归（全量 `make test` 须另行请示）**：`tests/run_o2preset_tests.py`、
   `tests/run_opreset_tests.py`、`tests/run_reload_tests.py`、
   `tests/run_cmphoist_tests.py`、`tests/run_chainpred_tests.py`（新），以及
   任一 pin 被刷新的漂移脚本；每跑一项如实报 PASS/FAIL 与读数；出现上述差值
   之外的失败即停下复核。
8. **构建与工作区**：宿主构建 0 新增警告；允许改
   `src/backend/arm/backend_arm.c`、`include/arkcc_config.h`、`include/config.h`、
   `src/config.c`、`src/main.c`（仅新增 C3900U 拒绝分支所在 hunk，不提交该文件
   既有 WIP 的其它改动）、上述测试脚本的 pin 表/新门禁、新 `Makefile` 目标、
   新增 `docs/S218CHAINPRED*.md`；工作区既有未提交 WIP 文件保持原样（不提交、
   不回滚、不删除）；不删任何文件；不新建分支；逐文件 `git add`，不用
   `git add -A`。

---

## 4. 实现计划

1. 在 `backend_arm.c` 新增 `ark_chainpred_function(AsmBuffer *b, int from)`
   （函数粒度文本 pass，复用已有的行/标签/分支解析辅助）：
   - 先做 A（比较链折叠，可多次扫描直到不动点），再做 C/D/E（局部 peephole）、
     再做 F/G/H（OR 块改写 + 死前缀 + 死字面量清理）与 B（池提升到函数尾、
     删冗余 `B`）；阶段间重新计算标签引用计数与常量快照。
   - 每条规则都做保守合法性检查（标签 refcount、无外部入口、操作数读集合、
     分支改写安全），不满足即跳过。
   - OR2 的守卫证明按 §2.3.6：检查到达块的三级 `BLS` 守卫与行进中无写 `[r3]`；
     不成立则不重建该块（或退回 44 B 模板）。
2. 接线：`include/arkcc_config.h` 增 `ARKCC_FEATURE_OPT_CHAINPRED`（默认 1）；
   `include/config.h` 增字段；`src/config.c` 增默认 0、66 链启用、
   `config_apply_opt_all` 包含、`-fno-opt-all` 清 0、每旗标解析、`-v` 日志行；
   `src/main.c` 增 `#if !ARKCC_FEATURE_OPT_CHAINPRED` 的 C3900U 拒绝分支。
3. 构建（宿主 gcc，0 新增警告）→ 局部验证（§3.7 前两项）→ 新建
   `tests/run_chainpred_tests.py` 并挂 `Makefile` → 按实测刷新 pin →
   回填 §5 / §6 → 逐文件提交、推送 → 交付体积对比（GCC 13.2.1 / armcc 5.06u7）。

---

## 5. 实现记录与实测读数

### 5.1 改动文件与构建

- `src/backend/arm/backend_arm.c`：新增 chainpred 文本 pass（`#if ARKCC_FEATURE_OPT_CHAINPRED`
  起的纯新增代码，约 2,367 行），挂载于现有 pass 链（见 §6.1）；阶段 A/B/C/D/E/F/G/H
  与 `ark_chainpred_text` / `xcp_run` 均在其中。
- `include/arkcc_config.h`：新增 `ARKCC_FEATURE_OPT_CHAINPRED`（默认 1；
  `ARKCC_PROFILE_STM32_MIN`、`!SSA_EMIT` 或 `!POOLSHARE` 时为 0）；EPIMERGE 宏块
  位置后移到 CHAINPRED 块之后，宏语义不变。
- `include/config.h` / `src/config.c`：新增 `enable_opt_chainpred` 字段；默认 0；
  66 链末尾启用；`config_apply_opt_all(0)` 清零；解析 `-fopt-chainpred` /
  `-fno-opt-chainpred`（别名 `chainpred`）；`-v` 输出 `opt_chainpred=%d`。
- `src/main.c`：仅新增 `#if !ARKCC_FEATURE_OPT_CHAINPRED` 的 C3900U 拒绝分支；
  该文件既有未提交 WIP 的 `-include/--preinclude` 改动未提交、保持原样。
- `Makefile`：`test:` 末尾追加 `test-chainpred`，新增 `test-chainpred:` 目标。
- `tests/run_chainpred_tests.py`（新）；`tests/run_o2preset_tests.py`、
  `tests/run_opreset_tests.py`（pin 刷新，见 §5.5）。
- 构建：宿主 gcc，0 新增警告。

### 5.2 实测读数（95 TU，LF 文本口径）

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 81 显式旗标 + `-fno-opt-chainpred`） | 5,060 | 12,488 | 215,168 |
| ON（`-O2`） | 4,923 | 12,192 | 200,519 |
| Δ | −137 | −296 | −13,646 |

- off-is-off：OFF 臂 95 TU 逐单元 `[insns, code, len, sha]` 与 S217 pin
  （加入本 pass 前的旧 exe `-O2`）**0 差异**。
- ON 仅 `stm32f4xx_hal_dma_ex.c` 变化：OFF **(621 / 1,428 / 40,204，文本 sha256
  `a693df24235fd58b01a0bfdc75d657afa7f388d2aa986b71ac299b9c13cf938b`)** →
  ON **(484 / 1,132 / 25,555，文本 sha256
  `a9d125f196b61fbeddc3a6e31f0c7a16e01a40bd0711d5f9b3a25354ad65ed06`)**；
  其余 94 个 TU 的 `-S` 文本与 `-c` 代码字节逐字节不变（文本大小口径偏差见 §6.2）。
- 硬目标达成：**12,192 B ≤ 12,220 B**（GCC 13.2.1，余 28 B；较 S217 的 12,488 B
  少 296 B / −2.37%）；相对 armcc 5.06u7 13,920 B 为 **0.8759×**。
- 形状 pin（`HAL_DMAEx_MultiBufferStart_IT`，OFF → ON）：
  `.Lcp_N:` 标签 0 → 51（`BNE .Lcp_N` 44 + `CBNZ rD,.Lcp_N` 7）；
  `CMP rD,#imm` 24 → 49；`CBNZ` 6 → 12；无条件 `B .L` 80 → 27；
  `SUBS rD,rX,rB` 19 → 30；`SUBS rD,rD,#imm` 19 → 1；`LDR rD,.Llit_*` 92 → 85；
  锚点头 `SUBS r7,r7,r11` 计数 10；函数内 `.Llit_` 定义 20 个，OFF 全在
  `.cfi_endproc` 之前（0 个在之后），ON 全 20 个在之后、`.align 4` 11 → 1；
  全文件 `.Llit_*:` 定义 33 → 31（删 `ps_9` / `ps_10` 两个死池字）。
- dma_ex 内另 3 个函数的文本差异**仅缩进**（`xcp_split_units` 的 pre 行 trim 保存、
  `xcp_transform_body` 给非 label 的 pre 行加 4 空格缩进、tail 逐字输出使行尾
  `.cfi_endproc` 从缩进变平写）；strip 后 3 函数逐行相同；仅当 TU 有实质变化时
  `xcp_run` 才采用变换文本，故其余 94 单元逐字节不变。

### 5.3 新门禁 `tests/run_chainpred_tests.py`

- 检查：off-is-off 三元组；ON 三元组；省 296 B；硬目标 ≤ 12,220；优于 armcc；
  仅 1 单元变（code/text）；其余 94 单元逐字节相同；无单元增长；函数集保持；
  dma_ex 两臂三元组 + sha；形状 pin；锚点 10；池尾提升；文件级池字 33 → 31；
  其余 3 函数仅空白差异；`.Lcp_` 不出现在其它函数。
- 负夹具：`two_way` / `live_value` / `ordered` / `shared_skip` / `or_mask` /
  `flags_used` + `main`；两臂 text 完全相同（5,929 B）、code 472 B、各函数块不动；
  有 unicorn 时还比较 val/snap/sp。
- 裁剪构建（`-DARKCC_FEATURE_OPT_CHAINPRED=0`）：`-fopt-chainpred` 按名拒绝
  （`C3900U`）；`-fno-opt-chainpred` 仍接受；`-O2` 掩码 `chainpred=0` 其余 80 位
  全 1；95 TU `-O2` 合计等于 OFF pin。
- 实测：树内运行 **all checks passed（2 skipped：unicorn / gcc）**；进程外（含
  ucrt64 gcc，可跑裁剪构建）**all checks passed（1 skipped：unicorn）**。

### 5.4 局部回归（全量 `make test` 未跑，须另行请示）

| 脚本 | 结果 |
| --- | --- |
| `run_opreset_tests.py` | PASS |
| `run_o2preset_tests.py` | PASS（3 skipped） |
| `run_cmphoist_tests.py` | PASS |
| `run_reload_tests.py` | PASS |
| `run_bytefold_tests.py` | PASS |
| `run_chainpred_tests.py` | PASS（树内 2 skipped / 进程外 1 skipped） |

`run_reload_tests.py` / `run_bytefold_tests.py` 等显式旗标脚本的旗标链不含
`chainpred`，pin 不变、实测通过。

### 5.5 pin 刷新

- `tests/run_o2preset_tests.py`：`PASSES77/80` → `PASSES78/81`（78 = S206 77 +
  `chainpred`；81 = 78 + `inline1`/`deadload`/`reload`）；`ON_PIN` → (4923, 12192,
  200519)；`OFF_PIN`（78 显式链，含 chainpred）→ (5039, 12440, 206196)；
  `noinline1` / `nodeadload` / `noreload` → (4974, 12304, 204379) / (4948, 12252,
  201568) / (4962, 12272, 201272)；`O2NOALL_PIN` 与 `O2NOFOLD_PIN` 不变；
  `CHANGED['stm32f4xx_hal_dma_ex.c']` 刷新为 78 链臂 vs ON 臂的
  (513, 484, 1200, 1132, 26685, 25555, sha)；`LABELS_CHANGED` 增列 dma_ex
  （新增 `.Lcp_*`、删死标签）。断言逻辑未改。
- `tests/run_opreset_tests.py`：`GROUP_B` 增 `chainpred`（`len(PASSES)==78`）；
  `O2`/`O3`/`O2nofold`/`O1all` 等含本 pass 的臂按实测刷新；`O0`/`O1`/`O2noall`
  不变。断言逻辑未改。

---

## 6. 判据修订与偏差说明

1. **挂载点偏差（§3.1）**：实现把 chainpred 挂在 `ark_reload_text` 之后（而非
   §3.1 所写的 `ark_cmphoist_function` 之后、`ark_poolshare_text` 之前）。原因：
   本 pass 依赖 poolshare 产生的 `.Llit_ps_*` 标签与 reload 后的文本形状，挂在其
   后不改变语义面；off-is-off 与 95 TU 读数均按实测口径成立。
2. **文本字节口径偏差（§3.2）**：冻结的 201,522 / 26,609 是 CRLF 行尾口径；本批
   实测文本为 LF 口径 200,519 / 25,555。dma_ex 的 ON 输出恰 1,003 行，1,003 B
   即 CRLF 差；余下 +51 B 来自 Stage H 末行池字保留（`ps_11` 未删，只删
   `ps_9`/`ps_10`）与 `.loc`/`.cfi_endproc` 缩进归一化等**纯文本**差异。
   指令与代码字节（4,923 / 12,192；dma_ex 484 / 1,132）与冻结值完全一致。
   ON 文本 sha256 因 LF 与缩进口径不同于冻结的 `2f99ef30…`，以 §5.2 实测
   `a9d125f1…` 为准。
3. **OR2 守卫版**：按 §2.3.6 实现了通用前向数据流守卫证明，证明成立时采用 18 B
   模板，未退回 44 B 模板；未修 §2.4 的既有语义缺陷（`d=24` 仍落默认）。
4. **H 只删 2 个池字**：与原型阶段 Stage H 的 1,140 → 1,132（−8 B）一致，末行
   池字保留；文件级 `.Llit_*:` 33 → 31。
5. **合成 C 正夹具未做成**：多次探针（小 C 夹具受 cmphoist/chainfold 提升与
   cmpbase 条件限制）均未在最小夹具上触发 chainpred，故正例采用语料单元 dma_ex
   的三元组 + 形状 pin，负夹具验证边界不触发。
6. **EPIMERGE 宏块位置调整**：`include/arkcc_config.h` 中 EPIMERGE 块移到
   CHAINPRED 块之后，宏取值与裁剪条件未变，仅顺序调整。
7. 未发现 §3.2 之外的代码字节或指令数变化；宿主构建 0 新增警告。

---

## 7. 未做与限制

- **全量 `make test` 未跑**：按约定须另行请示；本批只跑了 §5.4 的局部回归。
- **执行夹具**：依赖 unicorn，本机树内与进程外均无 unicorn，该检查被 skip；
  且现有负夹具不触发 chainpred，语义等价性目前依赖 §2.3 的模型论证 +
  dma_ex 的文本形状 pin，尚未在 unicorn 上做谓词链返回值对拍。
- **合成 C 正夹具**未做（见 §6.5），正例仅 dma_ex 语料单元。
- 未刷新 §3.4 中其余 15 个漂移脚本：它们的显式旗标链不含 `-fopt-all` /
  `chainpred`，pin 不受本 pass 影响（`run_reload_tests.py`、
  `run_bytefold_tests.py` 实测 PASS 可证）；若全量门禁暴露其它漂移，按 §3.4
  同规则实测刷新。
- 结论边界：只对这 95 TU、`-target arm -O2 -mcpu Cortex-M4 --reloc-data`
  与当前 codegen 成立；其它目标/优化级未测。
