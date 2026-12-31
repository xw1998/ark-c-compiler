# S228：函数局部字面量池（R28 宽 literal LDR 局部池化）

[English](S228LITPOOL.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-31，HEAD `6d44fcf` + 当前工作区
未提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在
WIP `include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S227
（ON 4,848 指令 / 11,964 代码字节 / 199,192 文本字节）之后用户的
「接着开 S228，收窄函数局部字面量池，先冻判据文档推 gitee 再实现」。

本版只做一件事：**R28** 把 95 TU `-O2` 语料里超出 16 位 `LDR`
（literal）可达范围的宽 literal `LDR`（4 B；低寄存器、源池项无
`.arkdata*` 标记的 `.Llit_ps_*`）改成读函数末尾新建的局部字面量池
（`.Llit_lp_*`），成为 2 B 窄 `LDR`；对没有剩余引用的源池字清空其
`.word` 行。§3 的冻结判据在**改动任何源码之前**写死并先单独提交、
推送；§5 / §6 / §7 在实现与局部验证后回填。不跑全量 `make test`
（须另行请示），不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md` /
   `docs/S221TIDY.md` / `docs/S222TIDY.md` / `docs/S224TIDY.md` /
   `docs/S226TIDY.md` / `docs/S227TIDY.md` 相同的 95 个 TU，同一组
   `-I` 与宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4
   --reloc-data`。当前 pin 复核（S227 后）：ON 臂 **4,848 指令 /
   11,964 代码字节 / 199,192 文本字节**；OFF 臂（`-O2` + 82 显式旗标 +
   `-fno-opt-tidy`）**4,923 / 12,192 / 200,519**。本轮调研用当前
   `arkcc.exe` 现编的 95 TU `-S`（LF 行尾文本）与 `-c` 对象，合成
   合计与上述 pin 逐项一致。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32
   `code_len`（含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **指令宽度与布局口径**：所有候选判定、收益与对齐吸收一律以定稿
   文本的**逐行布局模型**为准：按 `-S` 行序，指令按该 TU 的 `-c`
   对象经 capstone 顺序反汇编得到的真实 16/32 位宽度、每个 `.word`
   4 B、每处 `.align 4` 补齐到 4 的倍数（`.arkdataw` /
   `.arkdatasymw` 是零字节标记行）。该模型对 95 个 TU 逐一复现
   `code_len`（合计 4,848 指令 / 11,964 字节），修改后的预期值由
   同一模型给出并用真实汇编器重组装复核（§2.4）。
5. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**
   （`docs/GCC_BASELINE.md`），armcc 5.06u7 **13,920 B**；当前 arkcc
   11,964 B 已低于 GCC 256 B（0.9791×）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「接着开 S228，收窄函数局部字面量池，先冻判据文档推 gitee 再实现」

**硬目标**：95 TU `-O2` 代码字节严格低于 S227 的 11,964 B，且 ≤
**11,952 B**（至少再省 12 B）；按 §2 实测预期 **11,952 B**（较 GCC
13.2.1 少 268 B，0.9781×）。指令数保持 4,848 不变（窄化不改指令条
数）；文本字节以实测回填（预期 199,323）。若个别候选中因保守检查
被跳过，允许按 §3.6 偏差规则记录，但总代码必须严格低于 11,964 B。

---

## 2. 只读调研（写判据前已确认的事实，全部来自真实 `-O2`）

### 2.1 方法与语料

- 用当前工作区构建的 `arkcc.exe` 对 95 TU 现编 `-S`（保持 LF 行尾）与
  `-c`，逐 TU 复核指令数、`code_len`、文本长度：总计 4,848 指令 /
  11,964 代码字节 / 199,192 文本字节，与 S227 ON pin 一致；所用文本
  不是任何缓存副本。
- capstone 顺序反汇编 `-c` 代码段并与 `-S` 指令行对齐。全语料
  literal `LDR` 中 **414 条为 2 B 窄**、**23 条为 4 B 宽**；23 条宽里
  **14 条低寄存器**（`rcc` 13 + `dma` 1）、**9 条高寄存器**（`rcc` 3、
  `dma_ex` 3、`flash` 1、`flash_ex` 1、`ll_utils` 1）。
- 逐行布局模型（§0.4）先对原文本复现 `code_len`；候选文本由同一
  模型计算净变化，并用真实汇编器重组装验证：
  `arkcc.exe -target arm -mcpu Cortex-M4 -D STM32F401xE
  -D USE_HAL_DRIVER --reloc-data -O2 -c -o x.o x.s`。
- **标记行语义**：`.arkdataw` / `.arkdatasymw` 是零字节标记行，位于
  前一个池字之后、下一个 `.Llit_*:` 标签之前；汇编器在解析时
  `a->pc` 已指向下一个池字，重定位按 `a->pc` 登记，因此标记属于
  **其后的 label+word**，不属于前一个池字（例如 `rcc` 中
  `.arkdatasymw AHBPrescTable` 之后是 `.Llit_ps_11:`，标记属于
  `ps_11`）。

### 2.2 已确认的负结论与对 S227 计数的纠正

1. **纠正 S227 §2.2.13 与 §7 的计数**：S227 写「14 条 `rcc` + 1 条
   `dma` 宽 literal `LDR`（潜力约 30 B）」；本轮用现编文本实测：全
   语料宽 literal `LDR` 共 **23 条**，其中 **低寄存器宽站 14 条**
   （`rcc` 13 + `dma` 1）、**高寄存器宽站 9 条**（不可窄化）；`rcc`
   的 16 条宽站里 3 条为高寄存器（`r11`/`r8`/`r8`）。可窄化的只有
   低寄存器 14 条，实际可达净收益只有 `rcc` 的 12 B（`dma` 0 B，见
   §2.6）；S227 的「约 30 B」是高估。
2. **高寄存器宽 literal `LDR` 不可窄化**：16 位 `LDR (literal)` T1
   编码只支持低寄存器 `r0..r7`；9 条高寄存器宽站（`rcc` 行 29
   `r11`/行 293 `r8`/行 726 `r8`；`dma_ex` 3 条；`flash` 1 条；
   `flash_ex` 1 条；`ll_utils` 1 条）保持原样。
3. **带 `.arkdata*` 标记的池字不可搬移**：标记可能挂着符号重定位或
   数据历史信息（`rcc` 的 `ps_11`=`AHBPrescTable`、`ps_12`=
   `SystemCoreClock`、`ps_13`=`uwTickPrio`、`ps_20`=`APBPrescTable`；
   `dma` 的 `ps_1`=`SystemCoreClock`、`ps_3`=`.arkdataw` 等）；移动
   或清空会丢标记，排除。
4. **`.Llit_lp_*` 源不参与**：既有函数局部池（S193 `poolshare`；
   `rcc` 现有 `.Llit_lp_0`、`.Llit_lp_1`（空标签）与 `.Llit_lp_2`
   （`0x00001388`），最大编号 2）只作为布局的一部分，不作为 R28 源
   标签，也不移动/清理其既有标签。
5. **仅 `-O2`（`-fopt-tidy`）下生效**：R28 是 `-fopt-tidy` 文本 pass
   的一部分；`-fno-opt-tidy` 臂完全不变。

### 2.3 候选：R28 宽 literal LDR → 函数局部字面量池

- **目标形状**：函数区间（`.cfi_startproc` 与 `.cfi_endproc` 之间）
  内的 `LDR rD, .Llit_ps_N` 行，满足：`rD` 为低寄存器 `r0..r7`；
  源标签以 `.Llit_ps_` 开头且能在 TU 内解析到池项；池项有合法
  `.word` 值、且**无** `.arkdata*` 标记；当前布局下该行
  `rec == 4`（4 B 宽 `LDR`）。
- **分组与资格**：按源标签分组。对每组：
  - `nsites` = 该组满足目标形状的宽站数；
  - `nother` = 全 TU 中（排除源标签定义行、源 `.word` 行、该组宽站
    行）仍按词边界出现该标签的行数（包含其它函数里的窄 `LDR`、高
    寄存器宽 `LDR` 等一切其它引用）；
  - 资格条件 **`nother == 0 || nsites >= 3`**（等价于
    `2*nsites + (nother == 0 ? 4 : 0) > 4` 的净收益下界估计）。
- **`rcc` 实测站点**（`HAL_RCC_OscConfig`，行号为现编 ON `-S` 行号）：

  | 源标签 | 值 | 宽站行 | `nsites` | `nother` | 资格 |
  | --- | --- | --- | ---: | ---: | --- |
  | `.Llit_ps_1` | `0x40023808` | 34, 130, 397 | 3 | 6 | 是 |
  | `.Llit_ps_2` | `0x40023804` | 41, 136, 442 | 3 | 3 | 是 |
  | `.Llit_ps_3` | `0x42470000` | 160 | 1 | 0 | 是 |
  | `.Llit_ps_4` | `0x42470e80` | 217 | 1 | 0 | 是 |
  | `.Llit_ps_5` | `0x40023874` | 227, 253 | 2 | 1 | 否 |
  | `.Llit_ps_6` | `0x40023840` | 276 | 1 | 0 | 是 |
  | `.Llit_ps_8` | `0x40023870` | 317 | 1 | 1 | 否 |
  | `.Llit_ps_9` | `0x42470060` | 402 | 1 | 0 | 是 |

  不选的宽站：行 29 `LDR r11, .Llit_ps_0`、行 293
  `LDR r8, .Llit_ps_7`、行 726 `LDR r8, .Llit_ps_1`（高寄存器）。
  `ps_1` 的 6 行其它引用含行 726 的高寄存器宽站与 5 条窄站；`ps_2`
  的 3 行其它引用含 3 条窄站；`ps_5` 的 1 行为行 1010 窄站；`ps_8`
  的 1 行为行 992 窄站。
- **新局部池**：在函数区间最后一条指令之后插入：
  - 一行 `    .align 4`；
  - 再按**源标签字典序**（`strcmp`）依次为每个选中组输出
    `<newlab>:` 与 `    .word 0x%08x`（小写 8 位十六进制，值与源池字
    相同）。
  - 新标签编号从 **TU 当前全部 `.Llit_lp_<N>:` 的最大 N 加 1** 起
    递增分配。`rcc` 现有最大编号为 2，故依次得到
    `.Llit_lp_3`（←`ps_1`，`0x40023808`）、`.Llit_lp_4`（←`ps_2`，
    `0x40023804`）、`.Llit_lp_5`（←`ps_3`，`0x42470000`）、
    `.Llit_lp_6`（←`ps_4`，`0x42470e80`）、`.Llit_lp_7`（←`ps_6`，
    `0x40023840`）、`.Llit_lp_8`（←`ps_9`，`0x42470060`）。
  - 插入锚点要求函数最后一条指令是 **terminal**：`B`、`BX` 或含
    `pc` 的 `POP`（判定复用 `df_is_terminal_p`）；否则跳过该函数。
    `rcc` 的 `HAL_RCC_OscConfig` 最后一条指令是行 532
    `POP {r3, r4, r5, r6, r7, r8, r11, pc}`，满足。
- **站点改指**：只把 `LDR rD, <旧标签>` 行末的旧标签替换为新标签，
  保留行首缩进与 `LDR rD, ` 前缀（行尾只有空白）。
- **源池字清理**：对选中组中 `nother == 0` 的源项，把其 `.word` 行
  置空（保留源标签行，不删除行）；`nother > 0` 的源项（`rcc` 的
  `ps_1`、`ps_2`）保留源 `.word` 不变。`rcc` 清空
  `ps_3`/`ps_4`/`ps_6`/`ps_9` 的 `.word`。
- **接受条件**：对候选文本重新布局（`df_layout_text`），必须同时
  满足：
  1. 候选 code 总量**严格小于**当前 code 总量；
  2. 每个改指站点行的候选 `rec == 2`（确为 2 B 窄 `LDR`）。
  否则整个函数候选丢弃，文本保持不变。
- **语义依据**：池字值逐位不变，只把读取同一常量的 `LDR` 改指到更
  近的函数局部池；不改寄存器、不改常量值、不改指令语义与条数；
  `.align 4` 只影响布局；不触碰数据段；被清空的源池字在全 TU 中已
  无任何引用（`nother == 0`），且保留其 `.Llit_ps_N:` 标签行。

### 2.4 精确模拟与重组装验证

- **`rcc` `HAL_RCC_OscConfig`**：
  - 指令 714 → 714；code 1,812 → **1,800**（−12 B）；text
    25,833 → **25,964**（+131）；ON 文本 sha256 =
    `744eb14a7879cca4224e9a2d473ca04c92bc54fb7290f64fb4e778c25001cfef`。
  - 10 条站点行改指并 4→2 B：行 34/130/397→`lp_3`，
    41/136/442→`lp_4`，160→`lp_5`，217→`lp_6`，276→`lp_7`，
    402→`lp_8`。
  - `.word` 数 24 → 26（新增 6，清空 4）；插入处的 `.align 4`
    （行 533）与 TU 末尾对齐补齐均未产生额外 padding：
    10 站 × −2 B = −20 B，净池字 +8 B，合计 −12 B。
  - capstone 对比原对象与候选对象：714 条指令中只有上述 10 条宽度
    4→2 且指令形状从 `LDR rN, .Llit_ps_*` 变为
    `LDR rN, .Llit_lp_*`；其余指令宽度与文本逐条相同（2 B 指令
    572→582，4 B 指令 142→132）。
- **`dma` `HAL_DMA_Init`**：`ps_0`（`0xf010803f`，行 54
  `LDR r0, .Llit_ps_0`，`nsites=1`，`nother=0`）按资格条件可候选，
  新标签 `.Llit_lp_0`（`dma` 无既有 `.Llit_lp_*`，最大编号视为
  −1）；候选文本重组装 code 仍为 **1,864 B**（2 B 站点收益被 TU
  末尾 `.align 4` 新增的 2 B 补齐吸收，净变化 0），按接受条件拒绝，
  `dma` 文本保持 27,792 原样（ON sha256
  `6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee`）。
- **全语料预期**：只有 `rcc` 发生变化，其余 94 个 TU 的 `-S` 文本与
  `-c` 对象逐字节不变；ON 合计 **4,848 指令 / 11,952 代码字节 /
  199,323 文本字节**。

### 2.5 规则未纳入的方向

- 高寄存器宽站 9 条（§2.2 第 2 条）。
- 带 `.arkdata*` 标记的池字（§2.2 第 3 条）。
- `nother > 0` 且 `nsites < 3` 的分组（`rcc` 的 `ps_5`、`ps_8`）。
- 净收益为 0 的候选（`dma`，§2.4）。
- 清理既有空 `.Llit_lp_0`/`.Llit_lp_1` 标签、跨函数共享新池、把池
  移出函数末尾以外的位置：均属池布局改造，本批不动。

### 2.6 预期合计（实现后以实测复核）

| TU | S227 ON 指令 / 代码 / 文本 | S228 预期指令 / 代码 / 文本 | Δ | 依据 |
| --- | --- | --- | --- | --- |
| `stm32f4xx_hal_rcc.c` | 714 / 1,812 / 25,833 | 714 / 1,800 / 25,964 | 0 / −12 B / +131 | R28 10 站，6 新池字，4 源字清空 |
| `stm32f4xx_hal_dma.c` | 836 / 1,864 / 27,792 | 836 / 1,864 / 27,792 | 0 / 0 B / 0 | 候选净 0 被拒 |
| 其余 93 个 TU | — | 不变 | 0 | — |
| 合计 | 4,848 / 11,964 / 199,192 | **4,848 / 11,952 / 199,323** | **0 / −12 B / +131** | |

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**；R28 并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`）。
   - 新增 `static void ark_locpool_text(AsmBuffer *b);`，前向声明与
     `ark_tidy_text` 同处。
   - 在 `codegen_arm` 中 `if (g_config.enable_opt_tidy && buf.len > 0)
     ark_tidy_text(&buf);` 之后，用同一
     `#if ARKCC_FEATURE_OPT_TIDY && ARKCC_FEATURE_OPT_TAILFOLD` 守卫与
     同一 `enable_opt_tidy && buf.len > 0` 条件调用
     `ark_locpool_text(&buf);`。
   - 函数定义放在 `ark_tidy_text` 之后、`#endif /* ARKCC_FEATURE_OPT_TIDY */`
     之前。
   - `-fno-opt-tidy` 仍保证 **off-is-off**：OFF 臂逐字节相同
     （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响 pin 脚本、`docs/S228LITPOOL*.md`；不改 config/main/预设/
     `Makefile` 旗标表；`arkcc.exe` 构建产物按惯例不提交。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,848 指令 / 11,952 代码字节 / 文本
     实测回填**（预期 199,323）；硬目标 **代码 ≤ 11,952 B 且严格
     小于 11,964 B**。
   - 仅 `stm32f4xx_hal_rcc.c` 变化：ON 元组
     `(714, 1800, 25964, sha256 744eb14a7879cca4224e9a2d473ca04c92bc54fb7290f64fb4e778c25001cfef)`，
     其 OFF 元组保持 `(725, 1844, 26091)` 不变化；`dma` 及其余 93 TU
     的 ON 文本与 `-c` 对象逐字节不变（`dma` 保持 `(836, 1864,
     27792, sha256 6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee)`）。
   - 每处变换只允许 §2.3 所列规则形状的行变化（站点行标签替换、源
     `nother==0` 的 `.word` 行置空、函数末尾插入 1 行 `.align 4` 与
     若干 `<newlab>:` / `.word` 行），不得出现规则外的指令改写、
     寄存器重编号、新常量值或其它池字增删。
3. **语义**：源池必须满足 `LDR rD, .Llit_ps_N`、`rD` 低寄存器、
     池项有合法 `.word` 值、无 `.arkdata*` 标记、当前布局
     `rec == 4`；分组资格 `nother == 0 || nsites >= 3`；锚点函数最后
     一条指令必须是 terminal（`B`/`BX`/`POP {..pc}`），否则跳过该
     函数；新标签从 TU 当前最大 `.Llit_lp_<N>`+1 起按源标签字典序
     分配；只改站点行标签、清空 `nother==0` 源 `.word` 行（保留源
     label 行）；候选须经 `df_layout_text` 验证候选 code 总量严格
     小于当前总量且每个改指站点行 `rec == 2`，否则整函数候选回滚、
     文本不变；不得硬编码函数名/偏移、不得关闭其它 pass、不得改
     夹具期望值凑数、不得修既有语义缺陷、不得移动带标记池字、不得
     改动既有 `.Llit_lp_*` 布局。
4. **测试与 pin**：
   - `tests/run_tidy_tests.py`：按实测刷新 `ON_PIN`（预期
     `(4848, 11952, 199323)`）、`GOAL`（≤ 11,952 B）、`saved`
     （预期 `240`）；`OFF_PIN` 必须不变；`CHANGED` 仅刷新 `rcc` 的
     ON 元组与 sha256（预期 `(714, 1800, 25964, sha 744e...)`），
     `dma` 及其余各行保持原值；仍为 15 个文本变化 / 14 个代码变化
     单元；`SHAPE` 追加 `rcc` 的 R28 形状计数（新标签
     `.Llit_lp_3:`..`.Llit_lp_8:` 各 0→1；改指后的
     `LDR r2, .Llit_lp_3` 0→3、`LDR r2, .Llit_lp_4` 0→3、
     `LDR r5, .Llit_lp_5`/`LDR r5, .Llit_lp_6`/`LDR r5, .Llit_lp_7`/
     `LDR r7, .Llit_lp_8` 各 0→1；旧站点 `LDR r2, .Llit_ps_1`
     6→3、`LDR r2, .Llit_ps_2` 5→2、`LDR r5, .Llit_ps_3` 1→0、
     `LDR r5, .Llit_ps_4` 1→0、`LDR r5, .Llit_ps_6` 1→0、
     `LDR r7, .Llit_ps_9` 1→0；清空源字
     `.word 0x42470000`/`0x42470e80`/`0x40023840`/`0x42470060`
     各 1→0）；`NEG_EXTRA_FIXTURES` 新增 R28 负夹具，覆盖：
     高寄存器宽站不动；`nother > 0` 且 `nsites < 3`（含 1 宽站 + 1
     其它引用、2 宽站 + 1 其它引用两种形状）不搬；带
     `.arkdataw`/`.arkdatasymw` 标记的池字不搬；函数最后一条指令
     非 terminal 时跳过；净 0 候选（站点收益被 `.align 4` 补齐吸收）
     被拒、文本与代码不变；两臂（`-fno-opt-tidy` / `-O2`）文本与
     返回值一致（有 unicorn 时执行）。断言逻辑不改。
   - `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
     `tests/run_chainpred_tests.py`：若含 tidy 的臂受影响，按其 pin
     实测值刷新（预期 `rcc` 主导的 −12 B 代码 / +131 文本等），不改
     断言逻辑。
5. **局部回归（全量 `make test` 须另行请示）**：
   `tests/run_tidy_tests.py`、`tests/run_o2preset_tests.py`、
   `tests/run_opreset_tests.py`、`tests/run_chainpred_tests.py`、
   `tests/run_reload_tests.py`、`tests/run_install_tests.py
   --arkcc ./arkcc.exe`、`tests/run_linkage_tests.py`、
   `tests/run_partiallink_tests.py`、`tests/run_reloc_text_tests.py`；
   其余脚本若因同一变换失败，只允许按其 pin 实测值刷新且不得改断言
   逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自对齐吸收或保守
   检查跳过；必须：总代码严格低于 11,964 B、仅 §3.2 预期表内 TU
   变化（或如实记录新增变化并归因）、在 §6 如实报偏差与归因；不得
   回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告（既有 2 个警告保持）；工作区
   既有未提交 WIP 文件保持原样（不提交、不回滚、不删除）；不删任何
   文件；不新建分支；逐文件 `git add`，不用 `git add -A`；文档不暴露
   本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段（`ark_tidy_text`
   之后）新增 `static void ark_locpool_text(AsmBuffer *b)`，并用
   `df_lines_split` / `df_lines_join` / `df_lines_clone` 维护行数组：
   - 解析 TU 内全部 `.Llit_ps_<N>:` 池项（标签行、可选 `.arkdata*`
     标记行、`.word` 行与值；标记取标签前一个非空行的 `.arkdata*` 或
     标签与 `.word` 之间的标记），同时求 TU 现有 `.Llit_lp_<N>:` 的
     最大编号。
   - 扫描 `.cfi_startproc`..`.cfi_endproc` 函数区间（自底向上处理，
     使已接受函数的行号偏移不影响更早函数）；对每个函数先看是否含
     低寄存器 `.Llit_ps_*` 的 `LDR`（`tlf_ldr_lab_parse` +
     `df_is_low`），无则跳过。
   - 用 `df_layout_text` 得当前 `rec` 与 `code` 总量；收集
     `rec == 4`、池项无标记且值合法的宽站，按源标签分组；统计全 TU
     其它引用行数 `nother`；按 `nother == 0 || nsites >= 3` 选组。
   - 校验函数最后一条指令为 terminal（`df_ins_match` +
     `df_is_terminal_p`），否则跳过。
   - 在 `df_lines_clone` 的候选行数组上：按源标签字典序分配
     `maxlp+1...` 新标签；改指站点行（保留前缀+新标签）；在最后一条
     指令行之后插入 `    .align 4` 与 `<newlab>:` / `    .word 0x%08x`；
     清空 `nother == 0` 的源 `.word` 行。
   - `df_layout_text` 重算候选：候选 code 严格小于当前且每个改指站点
     行 `rec == 2` 才接受（替换当前行数组），否则丢弃候选；处理完
     写回 `AsmBuffer`（字节相同则不动）。
   - 内存分配失败安全放弃本次 pass，不留半改；输出写回方式与
     `ark_tidy_text`/`ark_deepfold_text` 一致（`asmbuf_reserve` +
     `memcpy` + `b->buf[olen] = 0`）。
2. 宿主构建 `arkcc.exe`（0 新警告）→ 用 95 TU 测量脚本重测 ON/OFF：
   核对 ON `(4848, 11952, 199323)`、rcc 文本/sha、dma 不变、其余 94
   TU 逐字节不变 → 刷新 `tests/run_tidy_tests.py` 的
   pin/GOAL/saved/CHANGED/SHAPE/负夹具与文档头，刷新受影响的
   o2preset/opreset/chainpred pin → 跑 §3.5 局部回归 → 回填
   §5/§6/§7 → 逐文件提交、推送 → 交付体积对比（GCC 13.2.1 / armcc）。

---

## 5. 实现记录与实测读数

### 5.1 源码改动

- 只改 `src/backend/arm/backend_arm.c`（净 +469 行），未改
  config/main/预设/`Makefile` 旗标表，未新增旗标/开关：
  - `ark_tidy_text` 前向声明旁新增
    `static void ark_locpool_text(AsmBuffer *b);`；在 `codegen_arm` 中
    `ark_tidy_text(&buf)` 之后以同一 `ARKCC_FEATURE_OPT_TIDY &&
    ARKCC_FEATURE_OPT_TAILFOLD` 守卫和同一
    `enable_opt_tidy && buf.len > 0` 条件调用 `ark_locpool_text(&buf)`。
  - 定义放在 `ark_tidy_text` 之后、`#endif /* ARKCC_FEATURE_OPT_TIDY */`
    之前（约 62085–62555 行）。内部辅助：`LplEntry` / `LplGroup`，
    `lpl_prefix_ps` / `lpl_parse_label` / `lpl_parse_word` /
    `lpl_scan_pool`（解析 `.Llit_ps_*` 池项、`.word` 值与
    `.arkdata*` 标记，并求既有 `.Llit_lp_*` 最大编号）、
    `lpl_find_entry` / `lpl_group_add` / `lpl_cmp_group`（分组并按
    源标签字典序排序）、`lpl_count_other`（`nother`）、
    `lpl_quick_screen`（函数内是否有低寄存器 `.Llit_ps_*` 宽站）、
    `lpl_try_function`（资格、terminal 锚点、新标签分配、插入与
    `df_layout_text` 接受条件）、`lpl_replace_label` / `lpl_push_dup`。
  - 函数区间按 `.cfi_startproc`..`.cfi_endproc` 配对自底向上处理；
    候选接受后替换行数组并置脏，下一函数重算布局；写回方式与
    `ark_tidy_text` 一致（`asmbuf_reserve` + `memcpy` + 结尾 0，
    字节相同则不动）。
- 宿主构建通过（0 error）；S228 新增区间（62085–62555 行）0 条
  编译警告，既有源码警告保持（口径见 §6.3）。
- 未硬编码函数名或偏移；内存分配失败时直接放弃本次 pass，不留
  半改。

### 5.2 实测读数（95 TU，`-O2`，`-target arm -mcpu Cortex-M4 --reloc-data`）

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 82 显式旗标 + `-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |
| ON（`-O2`，S228） | **4,848** | **11,952** | **199,323** |
| S227 ON（对照） | 4,848 | 11,964 | 199,192 |

- OFF 与 S227 逐字节一致（off-is-off ✓）；ON 较 S227：0 指令 /
  −12 B / +131 文本字节。
- 对照：GCC 13.2.1 12,220 B（少 268 B，0.9781×）；armcc 5.06u7
  13,920 B（0.8586×）。
- 相对 S227 只有 `stm32f4xx_hal_rcc.c` 变化（其余 94 个 TU 的 `-S`
  文本与 `-c` 对象逐字节相同）：

| TU | S227 ON 指令/代码/文本 | S228 ON 指令/代码/文本 | ON 文本 sha256 |
| --- | --- | --- | --- |
| `stm32f4xx_hal_rcc.c` | 714 / 1,812 / 25,833 | 714 / 1,800 / 25,964 | `744eb14a7879cca4224e9a2d473ca04c92bc54fb7290f64fb4e778c25001cfef` |

- `rcc` 命中 = §2.3 表的 6 个资格组、10 个站点：`ps_1`→
  `.Llit_lp_3`（3 站）、`ps_2`→`.Llit_lp_4`（3 站）、`ps_3`→
  `.Llit_lp_5`、`ps_4`→`.Llit_lp_6`、`ps_6`→`.Llit_lp_7`、
  `ps_9`→`.Llit_lp_8`；新增 6 个池字（`0x40023808` / `0x40023804`
  / `0x42470000` / `0x42470e80` / `0x40023840` / `0x42470060`），清空
  `ps_3`/`ps_4`/`ps_6`/`ps_9` 的源 `.word` 行（保留源标签行）；
  `ps_1`/`ps_2` 因 `nother > 0` 保留源字；`ps_5`/`ps_8` 因
  `nother > 0 && nsites < 3` 跳过；3 条高寄存器宽站不动。10 站
  4→2 B（−20 B）+ 池字 6 新 4 清（净 +2 字 = +8 B）= **−12 B**；
  未见额外补齐；指令数不变，除宽度 4→2 与目标标签外无指令改写。
- `dma` 的 `ps_0` 候选净 0 被拒，ON 保持 `(836, 1864, 27792)`、
  sha256
  `6d29ffb051e1896b2ac20b8d4bba42d79c4805ed503209227c09107bf12282ee`；
  其余 93 个 TU 不变。

### 5.3 测试与 pin

- `tests/run_tidy_tests.py`：`ON_PIN=(4848, 11952, 199323)`；
  `OFF_PIN` 不变；`saved == 240`；`GOAL = 11952`；`CHANGED` 仅刷新
  `rcc` 的 ON 元组与 sha256（仍 15 个文本变化 / 14 个代码变化
  单元）；`SHAPE` 追加 `rcc` 的 28 条 R28 形状（新标签
  `.Llit_lp_3:`..`.Llit_lp_8:` 各 0→1、改指站点与旧站点计数、6 个
  新池字、4 个清空源字）；`NEG_EXTRA_FIXTURES` 新增 6 个 R28 负夹具
  （均为两臂逐字节相同且 unicorn 返回值一致）：

| 夹具 | 覆盖规则 | 两臂 text / code (B) |
| --- | --- | ---: |
| `neg_r28_high` | 高寄存器宽站不搬 | 1,734 / 1,308 |
| `neg_r28_other1` | `nother > 0 && nsites < 3`（1 宽站 + 1 其它引用） | 1,725 / 1,278 |
| `neg_r28_other2` | `nother > 0 && nsites < 3`（2 宽站 + 1 其它引用） | 1,768 / 1,282 |
| `neg_r28_marked` | `.arkdataw`/`.arkdatasymw` 标记池字不搬 | 1,920 / 1,284 |
| `neg_r28_nonterm` | 函数末指令非 terminal 跳过 | 1,446 / 72 |
| `neg_r28_net0` | 净 0 候选被拒 | 1,373 / 1,266 |

  断言逻辑未改；主 `NEG_FIXTURE` 的加性维护见 §6.1。
- `tests/run_o2preset_tests.py`：按实测刷新
  `OFF_PIN=(4955,12184,204891)`、`ON_PIN=(4848,11952,199323)`、
  `O2NOFOLD_PIN=(5600,14208,225314)`、
  `NOINLINE1_PIN=(4891,12040,203074)`、
  `NODEADLOAD_PIN=(4875,12016,200418)`、
  `NORELOAD_PIN=(4885,12032,200073)`（`O2NOALL_PIN` 不变）；`CHANGED`
  刷新 `rcc` 两臂（OFF `715/1,804/25,984`，ON
  `714/1,800/25,964`）与 `dma` OFF 臂（`850/1,892/28,095`；ON
  不变）；变化单元仍 9 个。
- `tests/run_opreset_tests.py`：刷新 `O2/O3=(4848,11952,199323)`、
  `O2nofold=(5600,14208,225314)`、`O1all=(5032,12424,208250)`；
  `O0/O1/O2noall` 不变。
- `tests/run_chainpred_tests.py`：`CROP_PIN=(4989,12256,214021)`（裁剪
  构建 tidy 仍开，受 R28 影响）；`OFF_PIN`/`ON_PIN`（tidy 关）不变。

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
| `tests/run_partiallink_tests.py` | all checks passed（0 skipped） |
| `tests/run_reloc_text_tests.py` | all --reloc-text checks passed |

未跑全量 `make test`（按约定须另行请示）。

---

## 6. 判据修订与偏差说明

### 6.1 主负夹具的加性维护（非判据修改）

- `NEG_FIXTURE` 原先让 `helper_big` 的 `LDR r1, .Llit_ps_2`
  （值 `0x20000300`、低寄存器、unmarked、`nother == 0`、末指令
  `B .Ltailfold_0` 为 terminal）成为 R28 的合法正例：首跑
  `run_tidy_tests.py` 报
  `the declining fixture builds in both arms (fixture code bytes changed 1936 -> 1932)`
  （ON 臂源字清空并插入 `.Llit_lp_1`）。
- 按「不改断言逻辑、不改夹具期望值凑数」的约定，未改断言、未改
  期望值；在 `NEG_FIXTURE` 中加性新增同常量（`0x20000300`）的外部
  引用函数 `helper_ref2`，使 `helper_big` 的该池字 `nother == 1` 且
  `nsites == 1`，R28 依资格条件拒绝，夹具恢复两臂逐字节相同
  （text 22,987 B / code 1,944 B），断言逻辑与期望值未变。

### 6.2 含 tidy 臂的 pin 刷新（按 §3.4 允许）

- 本次实测与 §3.2 硬读数完全一致：ON 4,848 / 11,952 / 199,323、
  `rcc` ON (714 / 1,800 / 25,964, sha `744e...`)、`dma` 与其余 93 TU
  不变、OFF 不变。无 §3.2 偏差、无 §3.6 触发项。
- 含 `-fopt-tidy` 的其它臂随 R28 变化，按 §3.4 只刷新 pin，不改
  断言逻辑：o2preset 的 OFF / ON / O2nofold / noinline1 / nodeadload
  / noreload 及 `CHANGED` 的 `rcc` 两臂与 `dma` OFF 臂；opreset 的
  O2/O3/O2nofold/O1all；chainpred 的 `CROP_PIN`。其中 o2preset OFF
  臂的 `dma`（1,896/28,069 → 1,892/28,095）与 `rcc`
  （1,812/25,853 → 1,804/25,984）也因该臂含 tidy 而变化，属预期。
- 无其它脚本因同一变换失败；无未冻结的规则外改写。

### 6.3 构建警告口径

- §3.7 括号内「既有 2 个警告保持」与本次宿主构建日志不符：本轮
  `cc -Wall -Wextra ...` 构建成功 0 error，既有源码警告为
  `backend_arm.c` 101 条、`preproc.c` 1 条、`backend_c.c` 1 条（均为
  未改动的既有代码）；S228 新增区间（62085–62555 行）0 条新警告。
  按「不追溯修改冻结判据」保留原文，如实记录实际口径。

---

## 7. 未做与限制

- 未纳入（规则明确排除或留作后续批次）：
  1. 高寄存器宽 literal `LDR` 9 条（16 位 `LDR (literal)` 只支持
     `r0..r7`）。
  2. 带 `.arkdata*` 标记的池字。
  3. `nother > 0 && nsites < 3` 的分组（`rcc` 的 `ps_5`、`ps_8`）。
  4. 净收益为 0 的候选（`dma`）；清理既有空 `.Llit_lp_0`/`.Llit_lp_1`
     标签、跨函数共享新池、把池移出函数末尾以外的位置。
  5. S227 遗留：R27 非相邻对 / `BL` liveness 复核、
     `AND rD,rS,#M ; CMP rD,#x`（13 处）、R21 multi `rt == rs` 链、
     R22/R16 调用顺序重排。
- 限制：
  - 结论只对 95 TU / 这组旗标 / 当前 codegen 成立。
  - R28 只处理 `.Llit_ps_*` 源池、低寄存器、无标记、`nother == 0 ||
    nsites >= 3` 且锚点函数末指令为 terminal 的站点；候选必须整体
    严格变小且站点 `rec == 2`，净 0 或 `.align 4` 吸收益的候选被拒；
    清空源 `.word` 行时保留源标签行（不删行）。
  - 全量 `make test` 未跑（须另行请示）。
