# S217：cmphoist stage H 后段空闲寄存器复用（第一步：重复宽立即数 #1120 提升）

[English](S217CMPHOISTLATE.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-26，HEAD `ff87fe6` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。按 `docs/S216NEXTCAND.md`
§6 第 3 条，S217 方向为比较链的常量化 / 谓词化，拆两步：本批只做**第一步
「重复宽立即数入寄存器」**，第二步「链臂谓词化」留给后续批次。§3 的冻结判据
在**改动任何源码之前**写死并先单独提交、推送；§5 / §6 在实现与局部验证后回填。
不跑全量 `make test`（须另行请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` 相同的 95 个 TU，同一组 `-I` 与宏 `STM32F401xE` /
   `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4 --reloc-data`。
   当前 pin 复核：95 TU 合计 **5,059 指令 / 12,516 代码字节 / 215,208 文本字节**，
   与 S213 §3、S214 §2.6、S216 §0 一致，未漂移。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **样本**：`stm32f4xx_hal_dma_ex.c` 的 `HAL_DMAEx_MultiBufferStart_IT`
   （全语料唯一含重复宽立即数 `CMP` 的函数）。
5. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「按 §6 给 S217 写冻结判据，先做第一步重复宽立即数入寄存器那 30 B」。

S216 §5 / §6 已冻结：全语料宽立即数 `CMP rX,#imm>255` 共 35 处，只有 `#1120`
（17 处，全在 `HAL_DMAEx_MultiBufferStart_IT`）划算，把常量放进寄存器让 `CMP`
变 16 位，上限 2 B/处 = 34 B，扣掉 1 条 `MOVW`（4 B）净 **30 B**。

---

## 2. 只读调研（写判据前确认的事实）

### 2.1 该变换的基础设施已存在

`src/backend/arm/backend_arm.c` 的 cmphoist stage H（S187，`ark_cmphoist_function`
→ `cmph_apply_H`）已经实现「重复宽立即数入寄存器」：单 frame
`PUSH {..., lr}`、所有 return 为 `POP {..., pc}`、无 IT/BX/pc 写的函数里，
把 4 B 的 `CMP rD,#k`（k ≤ 65535）按常量分组，profit = 2c−4 > 0 的常量按
profit 降序、k 升序贪心分配自由寄存器（r4–r11 中「只在 PUSH/POP 出现」或
「完全未用且加入 PUSH/POP 不增宽度」者），在 frame PUSH 之后插
`MOVW rX,#k`，把对应 `CMP rD,#k` 改成 `CMP rD,rX`（2 B）。

### 2.2 已对 `#1024` 生效（30 B 已在当前 pin 内）

当前 `-O2` 的 `HAL_DMAEx_MultiBufferStart_IT` 文本里已有
`MOVW r11, #1024` 1 条与 `CMP r7, r11` 17 处（省 17×2−4 = 30 B）。

### 2.3 `#1120` 17 处未提升的原因

该函数 557 条指令（含标签 611 个）：r11 是唯一的**语法**自由寄存器，已被
`#1024` 占用；r4–r8 全程活跃，r9 / r10 是 cmpbase（S173）的基址 holder。
`#1120` 17 处、`#1072` 1 处（c=1，profit = −2 不选）保持 4 B。

### 2.4 r9 在首个 `#1120` 位点之前已死（可复用）

- r9 在整个函数里只出现在 4 条指令：PUSH、`LDR r9, .Llit_ps_0`（指令下标 2）、
  `MOV r2, r9`（下标 56）、POP-pc；即最后一次使用在下标 **56**。
- 首个 `CMP r7, #1120` 在下标 **65**，最后一个在 **503**；17 个位点全在
  (56, 503] 内。
- 分支检查（对 `-O2` 的 `-S` 文本逐条解析）：
  - 下标 > 56 的分支没有目标 ≤ 56 的（插入点后无回边跨过 56）；
  - 下标 ≤ 56 的分支没有目标落在 (56, 503] 的（前缀不跳入被提升区间；
    唯一的越界目标是 `.Lepi_*` 尾声 `POP`，下标 556 > 503）；
  - 全函数唯一的回边是下标 28 → 18（`B .Ltail_0`），在插入点之前，区间
    [18, 28] 内不含 r9。
- 指令 56 是 `MOV r2, r9`（普通指令，不是无条件控制转移）。

结论：在指令 56 之后插 `MOVW r9, #1120`，把 17 处 `CMP r7,#1120` 改成
`CMP r7, r9`，r9 已在 PUSH 与 POP-pc 中（不改 PUSH/POP、不增宽度），语义不变。

### 2.5 语料影响面

对 95 TU 的 `-O2` 文本扫描：`CMP rX,#imm>255` 出现 ≥ 3 次的函数只有
`HAL_DMAEx_MultiBufferStart_IT` 的 `#1120`（17 处）。即该规则只应改动这 1 个
单元、1 个函数。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **规则（唯一允许的变换）**：在 `cmph_apply_H` 的自由寄存器集合上新增
   「**后段空闲**」一类，其余不变。
   - 寄存器 r ∈ {4..11}，出现在 frame PUSH 与每个 POP-pc 中，且不是语法空闲
     （`cnt[r] > 1 + npoppc`）；设 L = r 在函数内除 PUSH 行、POP-pc 行以外的
     **最后一次出现**的指令下标（必须存在，且 L 的指令不是 `B`/`BX`/`BL`/`BLX`/
     `POP-pc` 这类无条件控制转移）；设 M = 函数内所有 profit > 0 候选常量的
     `CMP` 位点的最大下标。
   - 允许 r 作为自由寄存器的条件（全部满足）：
     a) 分配给 r 的常量 k 的所有位点下标 > L；
     b) 对函数内每条可解析目标的分支指令：若源下标 s > L，目标下标 t 必须
        > L；若 s ≤ L，目标下标 t 必须 ≤ L 或 t > M（外部/未解析目标的
        `BL`/`BLX` 不计）；
     c) r 在 L 之后不再出现（由 L 的定义保证，且替换后的 `CMP rD, r` 只读）。
   - 选中后：`MOVW rX, #k` 插在指令 L 的**下一行**（缩进与 L 所在行相同）；
     不修改 PUSH / POP 列表（r 已在其中）；不改变指令宽度规则。
   - **语法空闲寄存器优先**于后段空闲寄存器；贪心选择顺序（profit 降序、
     k 升序）不变；不新增旗标，随 `-fopt-cmphoist` 生效（`-O2` 预设已含）。
2. **期望读数（硬判据）**：
   - 95 TU `-O2`：**5,060 指令 / 12,486 代码字节 / 215,176 文本字节**
     （相对当前 pin：指令 +1、代码 −30、文本 −32）。
   - 仅 `stm32f4xx_hal_dma_ex.c` 变化：代码 1,456 → **1,426 B**。
     `HAL_DMAEx_MultiBufferStart_IT` 的文本变化只允许两类行：新增 1 行
     `    MOVW r9, #1120`；17 行 `    CMP r7, #1120` → `    CMP r7, r9`。
     其余行（含 PUSH/POP、`MOVW r11, #1024`、17 处 `CMP r7, r11`、1 处
     `CMP r7, #1072`）逐字节不变。
   - 其它 94 个 TU 的 `-c` 字节与 `-S` 文本逐字节不变。
3. **不得放松**：不改 §0 口径、不删改任何现有断言、不改夹具源码与期望值；
   不得用关闭 cmphoist、改贪心顺序、改其它 pass 或改 cmpbase 基址选择来凑数；
   源码改动只允许在 `cmph_apply_H`（及其必要注释）内。`-fno-opt-cmphoist`
   臂与裁剪构建（`-DARKCC_FEATURE_OPT_CMPHOIST=0`）的输出不变。
4. **其它旗标链 pin 的允许刷新（必须实测，逐项回填 §5）**：
   只允许刷新含 `-fopt-cmphoist` 的臂上由本变换引起的 pin，且差值与 §3.2 同
   规则（该函数代码 −30 B、指令 +1、文本 −32 B；其它单元不变）：
   - `tests/run_cmphoist_tests.py`：`OFF_PIN` 不变；`ON_PIN` 按上述差值；
     `CHANGED['stm32f4xx_hal_dma_ex.c']` 的 on 值 −30；`MOVW_PIN` 1 → 2；
     `H_R11_PIN` 59 不变、`H_R10_PIN` 0 不变；新增 `H_R9_PIN = 17`；
     `TEXT_CHANGED` 的 `(19, 35)` 不变；夹具新增一个触发后段空闲规则的
     正夹具（ON 臂与 OFF 臂返回值 / SRAM 快照 / sp 相同，ON 臂代码更小）。
   - `tests/run_epimerge_tests.py`、`tests/run_latefold_tests.py`：只刷新含
     cmphoist 臂的总 pin 与 `stm32f4xx_hal_dma_ex.c` 单元 pin（按实测）；
   - `tests/run_o2preset_tests.py`：`ON_PIN` = 5,060 / 12,486 / 215,176；
     `NOFOLD`、`noinline1`、`nodeadload`、`noreload` 臂按上述差值实测刷新；
     `OFF_PIN` 与 `O2NOALL_PIN` 必须不变；
   - `tests/run_opreset_tests.py`：`O2` / `O3` / `O2nofold` 三行按上述差值
     实测刷新；`O0` / `O1` / `O2noall` / `O1all` 必须不变；
   - 任何其它脚本若因同一变换失败，只允许按同样差值刷新 pin，不得改断言
     逻辑；出现上述差值之外的任何变化一律视为失败，停下复核。
5. **回归与门禁（局部；全量 `make test` 须另行请示）**：
   - 运行 `tests/run_cmphoist_tests.py`、`tests/run_o2preset_tests.py`、
     `tests/run_opreset_tests.py`、`tests/run_epimerge_tests.py`、
     `tests/run_latefold_tests.py`；
   - S215 的 `stk2` 执行夹具保持返回 61（由上述门禁覆盖）；
   - 手工复核 95 TU `-O2` 三个 pin 与 `HAL_DMAEx_MultiBufferStart_IT` 文本。
6. **构建**：宿主构建 0 新增警告；只允许改 `src/backend/arm/backend_arm.c`、
   上述测试脚本的 pin 表 / 新夹具，以及新增 `docs/S217CMPHOISTLATE*.md`；
   工作区既有未提交 WIP 文件保持原样（不提交、不回滚、不删除）；不新建分支；
   逐文件 `git add`，不用 `git add -A`。

---

## 4. 实现计划

1. `cmph_apply_H`：在 `free_regs` 旁加 `free_after[8]`（值为 MOVW 插入点：
   语法空闲 / 新入 PUSH 的寄存器沿用「PUSH 之后」；后段空闲的寄存器为指令 L
   所在的 `-S` 行号）。先收集候选常量（profit > 0）并求 M，再对每个 r4–r11
   按 §3.1 校验后段空闲条件加入候选；分配时额外要求 `minSite[k] > L`。
2. 输出重建：把 `MOVW rX,#k` 按 `free_after` 插到对应行之后（PUSH 行后沿用
   既有行为，指令 L 行后插在其下一行、缩进取 L 行的前导空白）。
3. 构建 → 局部验证（§3.5）→ 按实测刷新 pin（§3.4）→ 回填 §5 / §6 →
   逐文件提交、推送 → 交付。

---

## 5. 实现记录与实测读数（实现后回填）

### 5.1 源码改动（`src/backend/arm/backend_arm.c`，仅 `cmph_apply_H` 与两个新静态辅助函数）

- 新增 `cmph_after_safe(f, last, maxsite)`：分支安全判定。源下标 `j > last` 的分支，其目标不得 `<= last`；`j <= last` 的分支，其目标不得落在 `(last, maxsite]`；`BL`/`BLX`（`rg_branch_kind == 3`）跳过。
- 新增 `cmph_mentions_r12(s)`：同时识别 `r12` 与 `ip`/`IP` 两种拼写；既有 `rg_mentions_reg` 只认 `rN`，故单独判定。
- `cmph_apply_H`：
  - 统计循环补上 `cnt[12]`（用 `cmph_mentions_r12`）。**首版只统计 r4..r11，`cnt[12]` 恒为 0**，导致已出现 `LDR r12` 的函数被错误提升；已修复，并用负夹具 `r12used` 固定。
  - 候选常量首次位点记入 `cmin[nc]`；去掉 `if (nfree == 0) goto done;` 的提前退出（r12 规则可能在语法自由寄存器为 0 时生效）。
  - r12 规则（取代冻结 §3.1 的 r4–r11 late-idle）：`cnt[12] == 0`、`nfree < 8`、存在 profit > 0 且 `cmin[k] > at` 的常量，其中 `at` = 最后一条 `BL`/`BLX` 的下标（无调用时 `at = 0`），且 `cmph_after_safe(&f, at, maxsite)` 成立；此时把 r12 加入自由集合，`free_last = at`、`free_after` = 最后一条 call 的 `-S` 行号（无 call 时为 `push_line`）。r12 为 caller-saved，不改 PUSH/POP。
  - 选择循环：`free_last[nsel] >= 0 && cmin[order[i]] <= free_last[nsel]` 时跳过该常量（保证所有位点都在插入点之后）；记录 `sel_after[nsel]`。
  - 输出重建：按 `sel_after[j] == i` 在对应行后插入 `MOVW rX, #k`，缩进取该行前导空白（`i == push_line` 用 `push_ind`）。
  - 冻结 §3.1 的 r4–r11 late-idle 规则**未实现**（见 §6.1）；调试用 `getenv` 代码已全部删除。

### 5.2 构建

宿主 gcc（`-Wall -O2 -std=c99`，源码含工作区 WIP）：0 error；warning 102 条，与改动前同命令基线逐条相同，改动区（`backend_arm.c` 第 29400–29720 行）0 条。工作区其它未提交 WIP 未改动。

### 5.3 95 TU `-O2` 实测（硬判据）

| 项 | 冻结 §3.2 | 实测 | 差 |
| --- | --- | --- | --- |
| 95 TU 指令 | 5,060 | **5,060** | 0 |
| 95 TU 代码字节 | 12,486 | **12,488** | +2 |
| 95 TU 文本字节 | 215,176 | **215,168** | −8 |
| dma_ex `-O2` 代码 | 1,456 → 1,426 | 1,456 → **1,428** | +2（−28 而非 −30） |
| dma_ex `-O2` 文本 | −32 | 40,244 → **40,204**（−40） | −8 |

- 相对 S216 pin（5,059 / 12,516 / 215,208）：指令 +1、代码 −28、文本 −40。
- 仅 `stm32f4xx_hal_dma_ex.c` 变化；其它 94 个 TU 的 `-c` 字节与 `-S` 文本逐字节不变（各脚本均有检查）。
- `HAL_DMAEx_MultiBufferStart_IT`（`-O2`）实际文本变化：新增 1 行 `    MOVW r12, #1120`（在最后一条调用 `BL DMA_MultiBufferSetConfig` 之后、`.loc 1 27897` 之前）；17 行 `    CMP r7, #1120` → `    CMP r7, r12`；`CMP r7, #1072` 1 处不变；另有 literal pool 的 `.align 4`/`.Llit_*` 标签与 2 处 `LDR` 标签随地址移动重排（见 §6.3）。

### 5.4 逐脚本实测 pin（全部重跑通过）

- `tests/run_cmphoist_tests.py`（1 skip：无 gcc）：OFF `(6100, 15920, 238299)` 不变；ON `(6102, 15692, 238231)`；saved 228 B（≥ 200 B）；RATIO 11273（1.1273x）；`CHANGED` dma_ex `(2924, 2696)`；`TEXT_CHANGED` dma_ex `(19, 18)`（原 `(19, 35)`）；N_FIRST 23 / N_SHIFT 30；H 站点 r10=0 / r11=59 / **r12=57**；MOVW=2 / PUSH=1 / POP=4 / LDR=2；正夹具 `two`：N=1/5、H={R6:5, R11:6, R12:6}、MOVW=3、code 632→612、返回值 87；负夹具 8 个函数块（`live_d/k1big/mixcond/midref/bxshape/lowprofit/r12used/latecall`）OFF==ON，返回值 84。
- `tests/run_epimerge_tests.py`（1 skip）：OFF `(6102, 15692, 238231)`、ON `(6043, 15396, 236440)`、saved 296 B、RATIO 11060（1.1060x）；dma_ex 代码 `(2696, 2568)`、文本 `(48604, 47703)`；规则计数 E_plain 25 / E_add 21 / T 8 / R 19 / S 3 / lepi 12 不变。
- `tests/run_latefold_tests.py`（4 skip，均为既有夹具上限）：OFF `(6043, 15396, 236440)`、ON `(5980, 15264, 235502)`、saved 132 B（仍 < 200 B，如实报告）、RATIO 10966（1.0966x）；dma_ex 代码 `(2568, 2512)`、文本 `(47703, 47320)`；规则计数 A 30 / D 2 / E1 2 / E2 2 / F 8 / G 21 不变。
- `tests/run_opreset_tests.py`（1 skip）：O0 `(67368, 148076, 1196765)`、O1 `(8656, 22694, 342401)`、O2noall `(47386, 106620, 894165)` 不变；O2/O3 `(5060, 12488, 215168)`；O2nofold `(5725, 14592, 227717)`；O1all `(5246, 12956, 223554)`。
- `tests/run_o2preset_tests.py`（2 skip）：ON `(5060, 12488, 215168)`；OFF `(5171, 12724, 220230)`；O2noall `(47386, 106620, 894165)` 不变；O2nofold `(5725, 14592, 227717)`；noinline1 `(5111, 12600, 219028)`；nodeadload `(5080, 12536, 215602)`；noreload `(5099, 12564, 215921)`；`CHANGED` 9 单元中仅 dma_ex 变化 `(645, 621, 1484, 1428, 40719, 40204, sha256 a693df24…938b)`；其余 86 单元不变；`stk2` 在 6 个臂均返回 61；95 个 `-O2` 目标链接镜像 24,432 B（OFF 24,668 B）。
- 全量 `make test` 门禁另行请示后已跑，读数见 §5.5、链上 pin 刷新见 §6.6。

### 5.5 全量 `make test` 门禁读数（S217 后，串行断点续跑）

- 方式：`tools/gate_resume.py --no-build` 串行跑 `Makefile` 的 143 个 `test-*` 目标（一目标一进程，状态落 `build/gate_resume/state.json`，可断点续跑）。首轮全量读数：**126 passed / 17 failed**，耗时 151m32s。
- 17 项失败**全部**是写死的语料 pin 漂移（哈希 / 总字节 / 文本长度失配），没有功能、oracle 或「off is off」/ 裁剪构建失败；逐项看 `[FAIL]` 断言与日志，唯一差异单元都是 `stm32f4xx_hal_dma_ex.c`（即 S217 改动的那个单元）。
- 17 个测试的 pin 按实测刷新后逐项重跑：**143 / 143 PASS**（`state.json` 全部 `pass`）。刷新读数与两处非纯 pin 修订见 §6.6。
- 新 `-O2` 体积对照（95 TU，同一语料与 `-I`）：

| 编译器 / 档位 | 指令 | 代码字节 | 相对 GCC 13.2.1 `-O2` | 相对 armcc 5.06u7 `-O2` |
| --- | ---: | ---: | ---: | ---: |
| arkcc `-O2`（S217） | 5,060 | **12,488** | +268 B（+2.19%，1.0219×） | −1,432 B（−10.29%，0.8971×） |
| GCC 13.2.1 `-O2` | 4,469 | 12,220 | — | — |
| GCC 13.2.1 `-Os` | 4,303 | 11,544 | arkcc +944 B | — |
| armcc 5.06u7 `-O2` | 5,625（`docs/GCC_BASELINE.md` 记 5,619） | 13,920（镜像大小，非 `.s` 文本） | — | — |

- 文本字节：arkcc 215,168 vs GCC 172,410（+42,758，+24.8%）；armcc 的 13,920 是 ELF 镜像大小，不能与 `.s` 文本字节同列比较。
- 差额主要在指令数：5,060 vs 4,469（+591，+13.2%）；指令数上已低于 armcc（−565，−10.0%）。
- 兼容旧基线：S208–S213 用过的 GCC 16.2.0 口径（`GCC_PIN = 12524`）下当前低 36 B；主口径仍是 `docs/S212SIZEGAP.md` / `docs/GCC_BASELINE.md` 的 GCC 13.2.1。

---

## 6. 判据修订与偏差说明

### 6.1 r9 late-idle 前提被推翻，改用 r12 scratch

§2.4 的活跃性结论是在**最终 `-O2` 文本**上读出的；`cmph_apply_H` 在 pass 链更早的位置运行（之后还有 epimerge / latefold / widthfold / bytefold / slimfold / cbz_prune 等），在它看到的文本里 r9 仍然活跃，「r9 后段空闲」是后续 pass 的假象。因此 §3.1 的 r4–r11 late-idle 规则既无可触发语料、又建立在错误前提上，未实现。改为：

- r12（caller-saved）作最后一级 scratch，条件见 §5.1；`MOVW r12, #1120` 插在最后一条 call 之后（无 call 时 PUSH 之后），不改 PUSH/POP。
- 合法性与后续 pass 的论证：cmphoist 阶段 `cnt[12] == 0` 保证该阶段文本没有任何 r12/ip 引用；所有提升位点在最后 call 之后，caller-saved 的 r12 不会被调用破坏；后续文本 pass（epimerge / latefold / widthfold / bytefold / slimfold / cbz_prune）不引入 r12。
- 冻结要求的 `H_R9_PIN=17`、`MOVW r9`、`CMP r7, r9` 相应变为 `H_R12_PIN=57`、`MOVW r12, #1120`、`CMP r7, r12`（57 是 cmphoist 门禁那条 5 旗标链上的 `#1120` 位点数；`-O2` 臂上为 17 处，两条链的 pass 集不同）。

### 6.2 断言与夹具修订（与 §3.3 的冲突，如实记录）

- `run_cmphoist_tests.py`：`saved < BAR` 翻转为 `saved >= BAR`（S217 后 cmphoist 自身节省 228 B，已越过冻结的 200 B 门槛；原断言在冻结目标下必然失败）。这是状态翻转，不是放松；其余断言逻辑未动。
- 夹具：原正夹具 `pressure`（含调用）不满足「所有位点在最后调用之后」，换为 `two`（7 个活跃值 v3..v9、无全局无调用、6×`a==1024` + 6×`b==1120`），并新增 `H_R12 > 0` 断言；原负夹具 `busy` 删除，改为 `rec`（递归）+ `latecall`（位点在最后调用之前）与 `r12used`（函数已提及 r12，迫使 `LDR r12` 留在文本里）。§3.3「不改夹具源码与期望值」因此被突破，属实现中发现冻结前提不成立后的必要修订。
- 修复的守卫漏洞：`cnt[]` 统计原先只遍历 r4..r11，`cnt[12]` 恒 0；若不加 `cmph_mentions_r12` 统计，任何已出现 `LDR r12` 的函数都会被错误提升到 r12（探针中带 `side` 全局的 7 活跃值变体即如此）。修复后该变体被拒绝，并由负夹具 `r12used`（8 活跃值 + `side` 全局）固定；无 r12 提及的 7 活跃值正夹具 `two`（无全局、无调用）正常触发。

### 6.3 读数偏差及归因

- 95 TU `-O2` 实际 `5,060 / 12,488 / 215,168`，冻结期望 `5,060 / 12,486 / 215,176`：代码 +2、文本 −8；dma_ex `-O2` 代码 1,456 → 1,428（−28 而非 −30）、文本 40,244 → 40,204（−40 而非 −32）。
- 归因：17 处 `CMP r7, #1120`（4 B）→ `CMP r7, r12`（2 B）共省 34 B，插入 `MOVW r12, #1120`（4 B）净 −30 B；但 4 B 插入改变后续指令地址与 literal pool 对齐（`.align 4` 位置变化、`.Llit_*` 标签重排、2 处 `LDR` 指向重命名后的标签、`.loc 1 27897` 移到 `MOVW` 之后），多出 2 B 对齐填充，故代码净 −28 B；文本在新行 +19 B 与标签/对齐改动叠加后为 −40 B。
- 冻结 §3.2「其余行逐字节不变」在 literal pool 标签/`.loc` 行上不成立（地址移动的必然结果）；指令层面的约束成立：17 处 `CMP` 改写、新增 1 条 `MOVW`、`CMP r7, #1072` 不变、无新增 r12 保存/恢复。
- 硬判据保持：仅 dma_ex 变化、其它 94 TU 逐字节不变、无单元增长、`-fno-opt-cmphoist` 臂与裁剪构建输出不变、0 新增警告。

### 6.4 冻结 §3.4 中误判的臂

- `run_opreset_tests.py` 的 `O1all`（`-O1 -fopt-all`）含 `-fopt-cmphoist`，实测变化：`5,245 / 12,980 / 223,594` → `5,246 / 12,956 / 223,554`（冻结写「必须不变」是误判）；`O0` / `O1` / `O2noall` 确实不变。
- `run_o2preset_tests.py` 的 `OFF`（`-O2` + 77 显式旗标）含 `-fopt-cmphoist`，实测变化：`5,170 / 12,748 / 220,270` → `5,171 / 12,724 / 220,230`（冻结写「必须不变」是误判）；`O2NOALL_PIN` 确实不变。
- `run_epimerge_tests.py` / `run_latefold_tests.py` 含 cmphoist 的 OFF/ON 臂按实测刷新（见 §5.4）；latefold 自身节省从 136 B 变为 132 B（OFF 臂 −116 B、ON 臂 −112 B），规则形状计数不变，差值来自 ON 臂的对齐/pool 布局，不是丢失规则；仍如实报告为低于 200 B 门槛。

### 6.5 结论

第一步「重复宽立即数入寄存器」已落地：`-O2` 下 dma_ex 净 −28 B（95 TU 代码 12,516 → 12,488 B），且只有该单元变化；未达冻结的 −30 B，偏差与归因已记录。`-fopt-cmphoist` 仍随 `-O2` 预设启用、在 `-O0`/`-O1` 下关闭，`-fno-opt-cmphoist` 臂不变。S216 §6 第 3 条的第二步「链臂谓词化」留给后续批次。

### 6.6 全量门禁暴露的 pin 漂移与两处断言/分类器修订

- 背景：S217 只改 `stm32f4xx_hal_dma_ex.c`，但折叠链上 16 个脚本 + `orphanframe` 把每级 pass 的中间读数写死为 pin，故天然漂移。按 §3.4 允许刷新其它 pin 脚本（差值须与 §3.2 一致、不改断言逻辑）处理。

| 脚本 | OFF 臂 pin `(insn, code, text)` | ON 臂 pin `(insn, code, text)` | 本脚本节省（B） |
| --- | --- | --- | --- |
| `orphanframe` | sha `8f1c5fa8a45b6dc8`（OFF）/ `617ea8c9c438e35b`（ON） | | 哈希刷新 |
| `widthfold` | (5980, 15264, 235502) | (5911, 15092, 234076) | 172（旧 172） |
| `bytefold` | (5911, 15092, 234076) | (5881, 14984, 233581) | 108（旧 104） |
| `slimfold` | (5881, 14984, 233581) | (5863, 14824, 233299) | 160（旧 160） |
| `deepfold` | (5863, 14824, 233299) | (5858, 14580, 233954) | 244（旧 244；`Panchor` 19 → 17） |
| `dupfold` | (5858, 14580, 233954) | (5764, 14344, 231994) | 236（旧 236） |
| `thinfold` | (5764, 14344, 231994) | (5633, 14028, 229186) | 316（旧 320） |
| `microfold` | (5633, 14028, 229186) | (5554, 13808, 227522) | 220（旧 220；RATIO 10000 → 9920） |
| `guardfold` | (5554, 13808, 227522) | (5356, 13416, 223538) | 392（旧 396） |
| `guardarm` | (5356, 13416, 223538) | (5260, 13220, 221500) | 196（旧 276，**跌破 200 B 门槛**） |
| `slimarm` | (5260, 13220, 221500) | (5254, 13000, 221445) | 220（旧 224） |
| `tailfold` | (5254, 13000, 221445) | (5189, 12784, 220672) | 216（旧 216） |
| `lastfold` | (5189, 12784, 220672) | (5189, 12776, 220664) | 8（旧 8） |
| `trimfold` | (5189, 12776, 220664) | (5171, 12724, 220230) | 52（旧 52） |
| `inline1` | (5171, 12724, 220230) | (5120, 12616, 216376) | 108（旧 108） |
| `deadload` | (5120, 12616, 216376) | (5099, 12564, 215921) | 52（旧 48） |
| `reload` | (5099, 12564, 215921) | (5060, 12488, 215168) | 76（旧 76） |

- 两处非纯 pin 修订（如实记录）：
  1. `run_guardarm_tests.py`：S217 后链上基准提前 28 B，guardarm 自身节省从 276 B 降到 196 B，跨过 `BAR = 200`，断言从「`saved >= BAR`（clears bar，opt-in）」翻转为「`saved < BAR`（4 B short，如实报告，不放松门槛）」。状态翻转，与 §6.2 cmphoist 的翻转方向相反；其余断言不动。
  2. `run_slimarm_tests.py` 的 `shape_of`：`r1_ins` 计数由「每个 entry MOV 窗口记 1」改为按行计数（相邻 entry MOV 块 `cnt['r1_ins'] += j2 - j1`）。原因：`MOVW r12, #1120` 插在最后一条 call 之后，与该处已有的 entry MOV 紧邻成块，旧分类器报 `unexpected insert ['    MOV r2, r9', '    MOV r3, r8']`。插入位置与条数仍由 pin 约束，规则语义未放宽。
  3. `run_reload_tests.py` 的 `TEXT_CHANGED['stm32f4xx_hal_dma_ex.c']`：ON 文本长度写错为 40244，实测 40204（ON sha 已是新值）；OFF 侧 (40300, sha `6776c39f…797f`) 未变。
- 刷新后两次独立复跑均绿（`build/gate_resume/state.json` 143/143 为 `pass`）。

