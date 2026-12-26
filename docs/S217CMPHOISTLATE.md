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
