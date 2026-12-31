# S229：高寄存器宽 literal LDR 桥接（R29）

[English](S229HIREGLIT.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-31，HEAD `81551aa` + 当前工作区
未提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在
WIP `include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S228
（ON 4,848 指令 / 11,952 代码字节 / 199,323 文本字节）之后用户的
「接着开 S229，处理 9 条高寄存器宽 literal LDR，先冻判据文档推 gitee
再实现」。

本版只做一件事：**R29** 把 95 TU `-O2` 语料里 9 条高寄存器宽 literal
`LDR`（4 B；16 位 `LDR (literal)` T1 只支持低寄存器，无法直接窄化）
逐条桥接为低寄存器窄 `LDR`（2 B）配合拷贝消除 / 紧邻基址加载融合 /
紧邻拷贝交换 / 基址读写块下沉 / 区域交换 + 池岛搬移的等价变换（规则族
R29a–R29f）；其中 7 条被规则覆盖、2 条无安全方案不纳入（`rcc` 29 的
R29c / R29d 候选因池距超出窄 `LDR` 范围被拒）。
§3 的冻结判据在**改动任何源码之前**写死并先单独提交、推送；§5 / §6 /
§7 在实现与局部验证后回填。不跑全量 `make test`（须另行请示），不删除
任何文件。

**实现前修订一次**（`4ce9b23` 冻结之后、改动任何源码之前）：按 §2.3
固定顺序逐站点复核 9 条宽站时，发现 `dma_ex` 156 除 R29c 形状外也满足
**R29d**（1 处拷贝 157 + 两个单条基址块 617/751，scratch r1 在块首
`li` 空闲），且固定顺序中 R29d 先于 R29c 命中；按同一布局模型与真实
重组装复核，`dma_ex` 终态为 **473 / 1,096 / 25,432**（sha256
`d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b`），
95 TU 合计相应改为 **4,847 / 11,920 / 199,346**（较 S228 −1 指令 /
−32 B / +23 文本）。规则 §2.3 文字未改，本版同步修订 §0.5 / §1 /
§2.2 / §2.4 / §2.5 / §2.6 / §3.2 / §3.4 的读数与形状说明。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md` /
   `docs/S221TIDY.md` / `docs/S222TIDY.md` / `docs/S224TIDY.md` /
   `docs/S226TIDY.md` / `docs/S227TIDY.md` / `docs/S228LITPOOL.md`
   相同的 95 个 TU，同一组 `-I` 与宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4
   --reloc-data`。当前 pin 复核（S228 后）：ON 臂 **4,848 指令 /
   11,952 代码字节 / 199,323 文本字节**；OFF 臂（`-O2` + 82 显式旗标 +
   `-fno-opt-tidy`）**4,923 / 12,192 / 200,519**。本轮调研用当前
   `arkcc.exe` 现编的 95 TU `-S`（LF 行尾）与 `-c` 对象；受影响的 5 个
   TU 的原始读数与 S228 ON pin 逐项一致（`dma_ex` 473 / 1,104 / 25,418；
   `flash` 329 / 812 / 12,782；`flash_ex` 357 / 884 / 12,715；`rcc`
   714 / 1,800 / 25,964；`ll_utils` 270 / 684 / 11,064）。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32
   `code_len`（含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **指令宽度与布局口径**：所有候选判定、收益与对齐吸收一律以定稿
   文本的**逐行布局模型**为准（同 S228 §0.4：按 `-S` 行序，指令取该
   TU `-c` 对象经 capstone 顺序反汇编得到的真实 16/32 位宽度，每个
   `.word` 4 B，每处 `.align 4` 补齐到 4 的倍数，`.arkdataw` /
   `.arkdatasymw` 为零字节标记行）。本轮候选文本为 §2.3 规则生成的行
   编辑：被删指令行一律置空行（保留换行）；**唯一例外**是 R29f 池岛
   搬移——原池尾 `<label>:` 与 `.word` 两行整行删除（含换行），并在
   死槽 `.align 4` 行之后插入同两行。预期值由同一布局模型给出并用真实
   汇编器重组装复核（§2.4）。
5. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**
   （`docs/GCC_BASELINE.md`），armcc 5.06u7 **13,920 B**；S228 后
   arkcc 11,952 B 低于 GCC 268 B（0.9781×）；S229 预期 11,920 B，低于
   GCC 300 B（0.9755×），为 armcc 的 0.8563×。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「接着开 S229，处理 9 条高寄存器宽 literal LDR，先冻判据文档推 gitee
> 再实现」

**硬目标**：95 TU `-O2` 代码字节严格低于 S228 的 11,952 B，且 ≤
**11,920 B**（至少再省 32 B）；按 §2 实测预期 **11,920 B**（较 GCC
13.2.1 少 300 B，0.9755×；为 armcc 5.06u7 的 0.8563×）。指令预期
4,847（较 S228 −1）；文本字节以实测回填（预期 199,346）。若个别候选
中因保守检查被跳过，允许按 §3.6 偏差规则记录，但总代码必须严格低于
11,952 B。

---

## 2. 只读调研（写判据前已确认的事实，全部来自真实 `-O2`）

### 2.1 方法与语料

- 用当前工作区构建的 `arkcc.exe` 对 95 TU 现编 `-S`（LF 行尾）与
  `-c`；5 个受影响 TU 的指令数、`code_len`、文本长度与 S228 ON pin
  逐项复核一致（§0.2）；所用文本不是任何缓存副本。
- **9 条高寄存器宽 literal `LDR`**：S228 §2.2 列出的 9 条高寄存器宽站，
  站点寄存器为 `r8`/`r10`/`r11`/`r12`。16 位 `LDR (literal)` T1 只
  支持低寄存器 `r0..r7`，这 9 条只能编码为 4 B `LDR.W`；它们未被 S228
  R28 处理是因为寄存器不是低寄存器，而不是距离原因。
- 逐行布局模型与重组装：候选文本由 §2.3 规则在真实 `-O2` `-S` 文本上
  生成，经布局模型算净变化，并用真实汇编器重组装验证：
  `arkcc.exe -target arm -mcpu Cortex-M4 -D STM32F401xE
  -D USE_HAL_DRIVER --reloc-data -O2 -c -o x.o x.s`。
- **标记行语义**同 S228 §2.1：`.arkdataw` / `.arkdatasymw` 零字节标记
  行属于其后的 label+word。`flash` 的 `ps_0`（`0x20000000`）带
  `.arkdataw` 标记；`ll_utils` 的 `ps_5`（`0x00000000`）带
  `.arkdatasymw SystemCoreClock` 标记；`flash_ex` 的 `ps_1` 不带标记
  （`pFlash` 标记属于它前面的 `ps_0`）。
- **纠正 S228 文档的一处行号**：S228 §2.2 / §7 写 `rcc` 的第三条高寄存器
  宽站为「行 726 `r8`」；实测行 726 是 `HAL_RCC_ClockConfig` 的
  `POP {r4, r5, r6, r7, r8, r9, pc}` 尾指令，宽站位于
  `HAL_RCC_MCOConfig`（行 731–798）的行 **739**（`LDR r8, .Llit_ps_1`，
  同一池项 `ps_1` = `0x40023808`）。本批一律按实测行号 739。

### 2.2 9 条高寄存器宽站清单与负结论

行号为现编 ON `-S` 行号；地址 / 池地址 / 距离来自逐行布局模型；「结论」
是本批 §2.3 规则对其的最终处理。

| # | TU / 函数 | 行 | 指令 | 池项（值 / 标记） | 地址 / 池 / 距 | 函数内其它引用 | 结论 |
| ---: | --- | ---: | --- | --- | --- | --- | --- |
| 1 | `dma_ex` / `HAL_DMAEx_MultiBufferStart_IT` | 69 | `LDR r9, .Llit_ps_0` | `ps_0` `0x40026010` 无 | 92 / 1064 / 972 | 67 PUSH、150 `MOV r2, r9`、902 POP（仅此） | **R29b −4 B** |
| 2 | 同上 | 152 | `LDR r12, .Llit_ps_2` | `ps_2` `0x40026458` 无 | 210 / 1072 / 862 | 155/291/426 `CMP r4, r12`、587/721 `CMP r5, r12`（5 处 CMP） | 未纳入 |
| 3 | 同上 | 156 | `LDR r10, .Llit_ps_3` | `ps_3` `0x4002640c` 无 | 218 / 1076 / 858 | 157 `MOV r5, r10`、617/751 `STR r0, [r10, #0]` | **R29d −4 B**（R29c 单独净 0 被拒） |
| 4 | `flash` / `HAL_FLASH_Program` | 17 | `LDR r8, .Llit_ps_0` | `ps_0` `0x20000000` `.arkdataw` | 12 / 772 / 760 | 18 `LDR r0, [r8, #24]`、25/72 `STR r0, [r8, #24]` | **R29a 型2 −4 B** |
| 5 | `flash_ex` / `HAL_FLASHEx_Erase` | 34 | `LDR r8, .Llit_ps_1` | `ps_1` `0x40023c10` 无 | 40 / 856 / 816 | 42 `MOV r4, r8`、72 `LDR r0, [r8, #0]`、74 `STR r1, [r8]` | **R29d −8 B** |
| 6 | `rcc` / `HAL_RCC_OscConfig` | 29 | `LDR r11, .Llit_ps_0` | `ps_0` `0x40023800` 无 | 18 / 1724 / 1706 | 30/126/182 `MOV r5, r11`；87/108/168/196/411 `LDR r6, [r11, #0]`；449/470 `LDR r5, [r11, #0]` | 未纳入（R29c/R29d 候选被拒） |
| 7 | 同上 | 293 | `LDR r8, .Llit_ps_7` | `ps_7` `0x40007000` 无 | 420 / 1740 / 1320 | 294 `MOV r7, r8`；295/299 `[r7]`；297 BMI→317；300 BL；301 `MOV r7, r0`；303 `[r8]`；305 BMI→317；307 `SUB r1, r0, r7`；309 BHI→epi；312 B→303 | **R29e + R29f −4 B** |
| 8 | `rcc` / `HAL_RCC_MCOConfig` | 739 | `LDR r8, .Llit_ps_1` | `ps_1` `0x40023808` 无 | 1154 / 1728 / 574 | 733 PUSH、748/775 `MOV r6, r8`、796 POP（仅此） | **R29b −4 B** |
| 9 | `ll_utils` / `UTILS_EnablePLLAndSwitchSystem` | 360 | `LDR r10, .Llit_ps_5` | `ps_5` `0x00000000` `.arkdatasymw SystemCoreClock` | 496 / 648 / 152 | 361 `LDR r0, [r10]`、416 `MOV r4, r10` | **R29a 型1 −4 B** |

负结论：

1. **高寄存器宽站不能直接窄化**：16 位 `LDR (literal)` T1 只支持低
   寄存器；要变成 2 B 必须把地址先载入低寄存器再桥接（R29 规则族）。
2. **`dma_ex` 152 / `r12` 不纳入**：`r12` 除站点外只被 5 处 `CMP`
   读取（`CMP r4, r12` / `CMP r5, r12`），分布在函数后半（155–721 行）；
   无低寄存器的单点分解方案（`CMP` 的低/高寄存器编码与 5 处分散分支
   约束），不构造成立候选。
3. **`rcc` 29 / `r11` 不纳入**：`r11` 有 3 处拷贝 + 7 处 `[r11, #0]`
   基址加载，散布整个函数；R29e 因 `BPL` 目标（行 126 `MOV r5, r11`）
   处 `r11` 仍活被拒；R29d 与 R29c 候选新写的 `LDR r5/r0, .Llit_ps_0`
   距池 1,706 B 超过 1020 B（4 B），被通用验证拒绝；无安全方案。
4. **`dma_ex` 156 / `r10` 由 R29d 命中**：形状为 1 处拷贝（157
   `MOV r5, r10`）加 2 个单条基址块（617、751 `STR r0, [r10, #0]`）；
   站点支配为 0，两块块首 `li` 空闲低寄存均含 r1、块内 `STR` 不触及
   r1，故 scratch = r1（见 §2.4）。R29c 紧邻拷贝交换单独模拟为 text
   25,417 B、sha256
   `24703f024858cd929189fb69d3b2cedfdb789759698fc1b8f5a752e69f0e900a`，
   站点 4→2 B 的 −2 B 被对齐消化（code 1,104 → 1,104，+0）而本会被拒；
   但固定顺序中 R29d 先于 R29c，命中 R29d 后该站点不再以 R29c 处理。
5. **`rcc` 293 不带池岛净 0 被拒**：R29e 候选文本 text 25,950 B、sha256
   `ca5b0b4fc01af3e73d2c981dd2f409ed8e8783d1fde7424c70d7548462527736`，
   站点 `LDR r7, .Llit_ps_7` 仍是 4 B（池距 1,316 B > 1020 B），code
   1,800 → 1,800（+0），被拒；须配 R29f 池岛搬移才可得 −4 B。

### 2.3 候选规则族 R29a–R29f（规则设计，冻结于 §3.3）

**通用前置**：

- 只在 `-fopt-tidy` 文本 pass 内运行；函数区间按
  `.cfi_startproc`..`.cfi_endproc` 配对。
- **站点**：函数区间内形如 `LDR rH, .Llit_ps_N` 的行（严格解析同
  `tlf_ldr_lab_parse`：`LDR <reg>, <label>`，行尾只允许空白），`rH` 为
  高寄存器 `r8..r12`；标签以 `.Llit_ps_` 开头、解析到池项、池项有合法
  `.word` 值、当前布局 `rec == 4`。
- 非搬移规则（R29a–R29e）允许源池项带 `.arkdata*` 标记；不删除、不
  清空、不改写源池字（源 `ps_*` 标签与 `.word` 保持原样）。R29f 要求
  源池项无标记。
- **固定尝试顺序**：同一站点依次试 **R29b → R29a（先型1 后型2）→
  R29e（先不带池岛、失败再带 R29f 池岛）→ R29d → R29c**，取第一个
  通过全部候选验证的规则；每轮至多接受一个编辑，整 TU 循环至不动点
  （上限 16 轮）。
- **支配条件**（下文「站点支配」）：删除站点 item 后，从函数入口沿
  CFG（`succ`）不可达 rH 的任何使用 item（使用 = 该 item 的 `R|W`
  含 rH 且不是 PUSH/POP 的寄存器列表）。即每条到 rH 使用的路径都经过
  站点。
- **被删指令行一律置空行**（`""`，保留换行）；新插入行 4 空格缩进；
  改写行保留原缩进与写法，只替换必要的寄存器/标签 token（如
  `LDR r0, [r10]` → `LDR r0, [r0]`，不补 `, #0`）。
- **候选验证（接受条件）**：候选行数组经 `df_layout_text` 重新布局，
  必须同时满足：
  1. 候选 TU 的 code 总量**严格小于**当前 code 总量；
  2. 每个新写或改窄的 literal `LDR` 行（站点改写行、拷贝改写行、
     R29a 型1 基址改写行、R29d 块首插入的 `LDR rS`）与每个改窄的
     基址访问行（base 从高寄存器换为低寄存器）在新布局下 `rec == 2`。
  不满足则丢弃该候选，文本不变。

逐规则：

- **R29b 拷贝消除**：
  - 形状：函数内 rH 的全部引用（PUSH/POP 寄存器列表除外）恰为站点行
    + k ≥ 1 行 `MOV rL, rH`（`rL` 低寄存器、规范行
    `tlf_line_is_norm`），全部位于站点之后、写 rH 的 POP（含 `pc` 或
    寄存器列表含 rH 的 POP）之前；站点支配这些拷贝。
  - 若 rH 在调用破坏集 `{r0, r1, r2, r3, r12, lr}` 内，则站点与每个
    拷贝之间不得有 CALL item；`r8..r11` 为 callee-saved 不受限
    （`dma_ex` 149 行 `BL DMA_MultiBufferSetConfig` 位于 r9 站点 69 与
    拷贝 150 之间，必须允许）。
  - 变换：站点行置空；每个拷贝行改 `    LDR rL, <lit>`。
  - 命中：`dma_ex` 69（1 个拷贝：150）、`rcc` 739（2 个拷贝：748、775）。
- **R29a 紧邻基址加载融合**：
  - 形状：站点下一行物理相邻（行号 +1，必须是指令 item，无标签行 /
    空行 / 注释 / `.loc` 间隔）为 `LDR rD, [rH]` 或
    `LDR rD, [rH, #imm]`，`rD` 低寄存器，`imm` 为 4 的倍数且
    `0 ≤ imm ≤ 124`，该行 rH 只作基址。
  - **型1**（先试）：rH 的全部其它引用（PUSH/POP 除外）恰为 k ≥ 1 行
    `MOV rL, rH` 拷贝（低寄存器、规范行、位于站点之后、写 rH 的 POP
    之前），站点支配这些拷贝；rH 若在破坏集则站点与拷贝间不得有
    CALL。变换：站点行改 `    LDR rD, <lit>`；base 行只把基址寄存器
    rH 换成 rD（`[rH]`→`[rD]`、`[rH, #imm]`→`[rD, #imm]`，写法保持）；
    每个拷贝行改 `    LDR rL, <lit>`。命中：`ll_utils` 360。
  - **型2**（型1 不满足时）：不限制 rH 的其它引用（rH 之后可继续
    被使用）。变换：站点行与 base 行两行改成三行：
    ```
        LDR rD, <lit>
        MOV rH, rD
        LDR rD, [rD] / [rD, #imm]
    ```
    第三行只把 base rH 换成 rD。命中：`flash` 17（rD = r0，rH = r8，
    `[r8, #24]`→`[r0, #24]`）。
- **R29c 紧邻拷贝交换**：
  - 形状：站点下一行物理相邻为 `MOV rL, rH`（`rL` 低寄存器、规范行）。
  - 变换：两行改 `    LDR rL, <lit>` / `    MOV rH, rL`（两行紧邻，
    末态 rL = rH = 常量，与原两行相同；中间状态不可观测）。
  - 不额外限制后续用法；是否接受由通用验证决定。`dma_ex` 156 的 R29c
    单独候选净 0 本会被拒，但固定顺序中 R29d 先命中该站点（§2.2 负结
    论 4、§2.4）。
- **R29d 基址读写块下沉**：
  - 形状：函数内 rH 的全部其它引用（PUSH/POP 与站点行除外）恰为：
    k ≥ 1 行拷贝 `MOV rL, rH`（低寄存器、规范行、站点之后、写 rH 的
    POP 之前），以及 m ≥ 1 行基址访问 `LDR/STR rD, [rH]` 或
    `[rH, #imm]`（`imm` 为 4 的倍数 0..124，rH 只作基址）；无其它 rH
    出现；站点支配这些引用（拷贝与基址访问）。
  - **分块**：按 item 序，相邻（中间只有 kind == 0 的普通 item、这些
    item 的 `R|W` 不提及 rH 与候选 scratch、且中间无标签行）的基址访问
    归同一块；块 = [首, 末] item 区间。
  - **scratch 选择**：每块选 `rS` = `r0..r7` 中**第一个**满足
    （a）块首 item 的 `li` 不含 rS（`fn->li[first] & bit(rS) == 0`）
    且（b）块内所有 item 的 `R|W` 均不含 rS 的寄存器；找不到则整候选
    丢弃。`flash_ex` 得 r2。
  - **变换**：站点行置空；每个拷贝行改 `    LDR rL, <lit>`；每块在
    块首 item 行之前插入 `    LDR rS, <lit>`，并把块内基址访问行的
    base rH 换成 rS（`[r8, #0]`→`[r2, #0]`、`[r8]`→`[r2]`）。
  - 所有块一起构建、一起验证，任一失败整候选丢弃。命中：`flash_ex`
    34、`dma_ex` 156（拷贝 157、块 617 与 751，scratch 均为 r1）。
- **R29e 拷贝消除 + 区域交换**：
  - 形状：站点下一行物理相邻为 `MOV rL, rH`（`rL` 低寄存器、规范行）。
  - `d` = copy 之后第一个写 rL 的 item（`W & bit(rL)`）；要求 d 存在、
    d 的 `R` 不含 rL 与 rH、d 为 kind == 0、d 的行规范且未被编辑。
  - **区间**（copy + 1 .. d − 1）：每个 item 的 `R|W` 不含 rH；不写
    rL；无 PUSH/POP 提及 rL/rH；无 kind 5/6；分支（kind 1/2/3）目标 t
    若在区间外需 `fn->li[t] & bit(rH) == 0`（rL 值不变可仍活），若在
    区间内则只允许 t == d；CALL 若 clobber rL 或 rH 则拒绝（rcc 区间
    295–300 含 300 `BL HAL_GetTick`，r7/r8 不在破坏集，允许）；区间内
    无标签行。
  - **区域**（自 d 起 BFS）：从 d 起沿 `succ` 扩展；节点 x 若
    `fn->li[x] & (bit(rL)|bit(rH))` 非零则纳入并扩展后继。全部区域
    节点拒绝：kind 5/6、PUSH/POP 提及 rL/rH、CALL clobber rL/rH、已编辑
    行。区域边界：区域节点出边目标 t 不在区域内需
    `fn->li[t] & (bit(rL)|bit(rH)) == 0`；区域外前驱进入区域只允许
    `d − 1`（紧邻 d 前的 fallthrough item）；区间内 item 的前驱只允许
    来自 copy 或区间内（无外部跳入中段）。`rcc` 得区域
    `{301, 303, 304, 305, 306, 307, 308, 309, 312}`。
  - **变换**：copy 行置空；站点行 rH → rL（`LDR rH, <lit>` →
    `LDR rL, <lit>`）；区域全部 item 行做 rL ↔ rH 词边界互换（301
    `MOV r7, r0`→`MOV r8, r0`、303 `LDR r0, [r8, #0]`→`[r7, #0]`、
    307 `SUB r1, r0, r7`→`SUB r1, r0, r8` 等；两寄存器互换用临时标识
    分两步替换）。命中：`rcc` 293。
  - 不带池岛的候选因站点行 `rec == 4` 被通用验证拒绝（§2.2 负结论 5），
    随后按 R29f 重试。
- **R29f 池岛搬移（仅配 R29e）**：
  - 触发：**仅当** R29e 候选因站点行 `rec != 2`（池字超出窄 `LDR`
    可达范围）不能通过验证时尝试；其它规则不触发。
  - 源池项要求：有合法 `.word` 值、**无 `.arkdata*` 标记**、且除源
    label 行、源 `.word` 行与该站点行外，全 TU 无任何行按词边界提及该
    标签（`nother == 0`；`rcc` 的 `ps_7` 仅 293 行引用）。
  - **死槽选择**：按 TU 行序**自上而下第一个**满足条件的 `.align 4`
    行：向上跳过空行与标签行后，紧邻的第一条指令是 terminal
    （`df_is_terminal_p`）；该 terminal 与 `.align 4` 之间除空行/标签
    外无其它行；其间所有标签在全 TU 无引用。`rcc` 第一个合格是行 424
    （`B .Ltail_0` 之后的 `.align 4`，422/423 两个标签无引用）；更后的
    533、559 等即使也合格也不选（必须自上而下第一个）。
  - **变换**：在该 `.align 4` 行之后插入两行：`<lab>:`（列 0）与
    `    .word 0x%08x`（4 空格缩进、小写 8 位十六进制，值同源池字）；
    把原池尾的 `<lab>:` 与 `    .word 0x%08x` 两行**整行删除**（含
    换行，真删不是置空）。带岛候选重新 `df_layout_text`，站点行
    `rec == 2` 且 code 严格变小才接受。
  - 命中：`rcc` 293（`ps_7` = `0x40007000` 搬到行 424 `.align 4` 后，
    原池尾 1136–1137 两行删除）。

### 2.4 精确模拟与重组装验证

5 个受影响 TU 的原始文本按 §2.3 规则编辑后，用
`arkcc.exe -target arm -mcpu Cortex-M4 -D STM32F401xE -D USE_HAL_DRIVER
--reloc-data -O2 -c -o x.o x.s` 真实重组装，再用逐行布局模型核算：

| TU | S228 ON 指令 / 代码 / 文本 | S229 模拟指令 / 代码 / 文本 | Δ 指令 / 代码 / 文本 | ON 文本 sha256 |
| --- | --- | --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 473 / 1,104 / 25,418 | **473 / 1,096 / 25,432** | 0 / −8 B / +14 | `d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b` |
| `stm32f4xx_hal_flash.c` | 329 / 812 / 12,782 | **330 / 808 / 12,797** | +1 / −4 B / +15 | `e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec` |
| `stm32f4xx_hal_flash_ex.c` | 357 / 884 / 12,715 | **357 / 876 / 12,724** | 0 / −8 B / +9 | `f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340` |
| `stm32f4xx_hal_rcc.c` | 714 / 1,800 / 25,964 | **712 / 1,792 / 25,944** | −2 / −8 B / −20 | `8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6` |
| `stm32f4xx_ll_utils.c` | 270 / 684 / 11,064 | **270 / 680 / 11,069** | 0 / −4 B / +5 | `e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660` |

逐单元说明：

- **`dma_ex`**（R29b 站点 69 + R29d 站点 156）：
  - R29b：69 行置空；150 `    MOV r2, r9` → `    LDR r2, .Llit_ps_0`。
    仅此一步时 472 / 1,100 / 25,404（sha
    `8584806c4e553f7b9bc7d32329875a2792806da613e3b99ccd084b96604b511f`），
    4 B 指令 29→28、2 B 指令 444 不变、总指令 −1；对齐点
    (904/956)、(971/1048)、(983/1064) → (904/952)、(971/1044)、
    (983/1060)，code −4；文本 −14。
  - R29d：156 行置空；157 `    MOV r5, r10` →
    `    LDR r5, .Llit_ps_3`；两个单条基址块（617、751，scratch r1）
    各在 `    STR r0, [r10, #0]` 前插入 `    LDR r1, .Llit_ps_3` 并
    改写为 `    STR r0, [r1, #0]`。相对仅 R29b 后的文本：4 B 指令
    28→25、2 B 指令 444→448、总指令 +1；对齐点 (904/952)、
    (971/1044)、(983/1060) → (906/948)、(973/1040)、(985/1056)，
    code 1,100→1,096（该步再 −4）；文本 25,404→25,432（+28）。
  - 合并终态：473 / 1,096 / 25,432（Δ 0 / −8 B / +14），sha256
    `d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b`。
- **`flash`**（R29a 型2，站点 17）：17–18 两行 → 三行
  `    LDR r0, .Llit_ps_0` / `    MOV r8, r0` / `    LDR r0, [r0, #24]`。
  4 B 指令 53→51、2 B 指令 276→279、总指令 +1；对齐点 (323/452)、
  (535/772) → (324/448)、(536/768)，code −4；文本 +15（+1 行）。
- **`flash_ex`**（R29d，站点 34）：34 行置空；42 `    MOV r4, r8` →
  `    LDR r4, .Llit_ps_1`；72–74 三行 → 四行 `    LDR r2, .Llit_ps_1`
  / `    LDR r0, [r2, #0]` / `    BIC r1, r0, #250` / `    STR r1, [r2]`
  （块首插入 1 行，3 行 base r8→r2）。4 B 指令 65→62、2 B 指令
  292→295、总指令不变；对齐点 (380/612)、(554/852) → (381/604)、
  (555/844)，code −8；文本 +9。
- **`rcc`**（R29b 站点 739 + R29e/R29f 站点 293；自底向上先遇
  `HAL_RCC_MCOConfig`，再 `HAL_RCC_OscConfig`）：
  - R29b：739 置空；748、775 两处 `    MOV r6, r8` →
    `    LDR r6, .Llit_ps_1`；
  - R29e：293 `LDR r8, .Llit_ps_7` → `LDR r7, .Llit_ps_7`；294 置空；
    区域 301/303/307 做 r7↔r8 互换（`MOV r8, r0`、`LDR r0, [r7, #0]`、
    `SUB r1, r0, r8`）；
  - R29f：死槽行 424 `.align 4` 之后插入 `.Llit_ps_7:` 与
    `    .word 0x40007000` 两行；原池尾行 1136–1137 的 `.Llit_ps_7:`
    与 `    .word 0x40007000` 两行整行删除。
  - 4 B 指令 132→130、2 B 指令 582 不变、总指令 −2；对齐点
    (424/636)、(533/816)、(559/856)、(672/1032)、(1121/1724) →
    (424/632)、(535/816)、(561/856)、(674/1032)、(1123/1720)（岛插入
    使后 4 个对齐点行号 +2）；code 1800→1792（R29b −4 + R29e/R29f −4）；
    文本 −20。
  - 分量复核：仅 R29b（739）→ 713 / 1,796 / 25,958，sha
    `560bb2e269abbed58e7f575d3699c1bf0857337d590ed5a5e362aee609d9ded5`；
    仅 R29e+R29f（293）→ 713 / 1,796 / 25,950，sha
    `fbf6549524df870fbb2be3205ccfb9e3860e84c20b6b88044bcedf32a3f3340e`；
    R29b+R29e 不带池岛 → 712 / 1,796 / 25,944，sha
    `187b7f721e60bfeab2c51c7b214bac17909cc4b4d55234cd87cd3c1eb1bf745c`
    （被拒，见下）；R29b+R29e+R29f = 最终 712 / 1,792 / 25,944，sha
    `8e3ac0d5…`。
- **`ll_utils`**（R29a 型1，站点 360）：360–361 两行 → 两行
  `    LDR r0, .Llit_ps_5` / `    LDR r0, [r0]`；416
  `    MOV r4, r10` → `    LDR r4, .Llit_ps_5`。4 B 指令 44→42、2 B
  指令 226→228、总指令不变；对齐点 (434/628) → (434/624)，code −4；
  文本 +5。

负值（均被接受条件拒绝，文本不变）：

- `dma_ex` R29c 单独（156）：473 / 1,104 / 25,417，sha
  `24703f024858cd929189fb69d3b2cedfdb789759698fc1b8f5a752e69f0e900a`
  （code +0）；E1+R29c 同做则 472 / 1,100 / 25,403，sha
  `bb60d9f115ad656580c2ae9d6cd041226860bc2cbdd333c3a12340a40e80ec866`
  （R29c 不带来额外 code 收益，不满足规则形状的「净变小」验证，拒绝）。
  固定顺序中 R29d 先于 R29c 命中 156，因此这两条仅作 R29c 单独负值记录。
- `rcc` R29e 不带池岛：714→713 指令、code 1,800（+0）、text 25,950，
  sha `ca5b0b4f…`，拒绝；R29b+R29e 不带池岛：712 / 1,796 / 25,944，sha
  `187b7f72…`，拒绝。
- 源池字：所有非搬移规则不动源 `.word`；`rcc` 的 `ps_7` 是唯一被搬
  移的池项（无标记、仅 1 处引用）。

### 2.5 规则未纳入的方向

- `dma_ex` 152 / `r12`（5 处 CMP，§2.2 负结论 2）。
- `rcc` 29 / `r11`（R29e 分支目标处 `r11` 仍活；R29c/R29d 候选池距
  1,706 B 被拒，§2.2 负结论 3）。
- `rcc` 293 不带池岛（净 0 被拒，§2.2 负结论 5）。
- 其它：不清理无引用源池字（原 `ps_*` 标签与 `.word` 保留）；不搬带
  `.arkdata*` 标记的池字；不处理 `.Llit_lp_*` 源；不跨函数；
  不处理零拷贝死 load；不处理低寄存器宽站（S228 R28 已覆盖）。

### 2.6 预期合计（实现后以实测复核）

| TU | S228 ON 指令 / 代码 / 文本 | S229 预期指令 / 代码 / 文本 | Δ | 依据 |
| --- | --- | --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 473 / 1,104 / 25,418 | 473 / 1,096 / 25,432 | 0 / −8 B / +14 | R29b（69）+ R29d（156） |
| `stm32f4xx_hal_flash.c` | 329 / 812 / 12,782 | 330 / 808 / 12,797 | +1 / −4 B / +15 | R29a 型2（17） |
| `stm32f4xx_hal_flash_ex.c` | 357 / 884 / 12,715 | 357 / 876 / 12,724 | 0 / −8 B / +9 | R29d（34） |
| `stm32f4xx_hal_rcc.c` | 714 / 1,800 / 25,964 | 712 / 1,792 / 25,944 | −2 / −8 B / −20 | R29b（739）+ R29e/R29f（293） |
| `stm32f4xx_ll_utils.c` | 270 / 684 / 11,064 | 270 / 680 / 11,069 | 0 / −4 B / +5 | R29a 型1（360） |
| 其余 90 个 TU | — | 不变 | 0 | — |
| 合计 | 4,848 / 11,952 / 199,323 | **4,847 / 11,920 / 199,346** | **−1 / −32 B / +23** | |

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**；R29 并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`）。
   - 新增 `static void ark_hireglit_text(AsmBuffer *b);`，前向声明与
     `ark_locpool_text` / `ark_tidy_text` 同处。
   - 在 `codegen_arm` 中 `ark_locpool_text(&buf)` 调用之后，用同一
     `#if ARKCC_FEATURE_OPT_TIDY && ARKCC_FEATURE_OPT_TAILFOLD` 守卫与
     同一 `enable_opt_tidy && buf.len > 0` 条件调用
     `ark_hireglit_text(&buf);`。
   - 函数定义放在 `ark_locpool_text` 之后、`#endif /* ARKCC_FEATURE_OPT_TIDY */`
     之前。
   - `-fno-opt-tidy` 仍保证 **off-is-off**：OFF 臂逐字节相同
     （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响 pin 脚本、`docs/S229HIREGLIT*.md`；不改 config/main/预设/
     `Makefile` 旗标表；`arkcc.exe` 构建产物按惯例不提交。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,847 指令 / 11,920 代码字节 / 文本
     实测回填**（预期 199,346）；硬目标 **代码 ≤ 11,920 B 且严格
     小于 11,952 B**。
   - 仅 5 个 TU 变化（ON 元组 / ON 文本 sha256）：
     - `stm32f4xx_hal_dma_ex.c`：`(473, 1096, 25432, d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b)`；
     - `stm32f4xx_hal_flash.c`：`(330, 808, 12797, e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec)`；
     - `stm32f4xx_hal_flash_ex.c`：`(357, 876, 12724, f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340)`；
     - `stm32f4xx_hal_rcc.c`：`(712, 1792, 25944, 8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6)`；
     - `stm32f4xx_ll_utils.c`：`(270, 680, 11069, e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660)`。
     它们的 OFF 元组保持原值不变化；其余 90 个 TU 的 ON 文本与 `-c`
     对象逐字节不变；OFF 臂保持 4,923 / 12,192 / 200,519。
   - 每处变换只允许 §2.3 所列规则形状的行变化：站点行置空、拷贝/基址/
     区域行改写（寄存器交换或标签替换）、R29a 型2 的两行→三行、R29d
     块首插入 1 行 `    LDR rS, <lit>`、R29f 死槽 `.align 4` 后插入
     `<lab>:` / `    .word ...` 两行并整行删除原池尾同两行；不得出现
     规则外的指令改写、寄存器重编号、新常量值或其他池字增删。
3. **语义**：规则族 R29a–R29f 严格按 §2.3 全部条件与固定顺序
   （**R29b → R29a（先型1 后型2）→ R29e（先不带池岛、失败再带 R29f）
   → R29d → R29c**）实现；每轮至多一个编辑、整 TU 循环至不动点
   （上限 16 轮）；站点为函数区间内高寄存器 `r8..r12` 的
   `LDR rH, .Llit_ps_N`（严格解析、行尾只允许空白）、池项合法且当前
   `rec == 4`；每条使用规则都要求站点支配 rH 的使用 item；被删指令行
   置空行，R29f 例外地整行删除池尾两行并在死槽 `.align 4` 之后插入
   同两行（死槽按 TU 行序自上而下第一个合格）；R29e 区域交换用词边界
   token 互换；候选须经 `df_layout_text` 验证候选 code 总量严格小于
   当前且所有新写/改窄 literal `LDR` 行与改窄基址访问行在新布局
   `rec == 2`，否则丢弃候选、文本不变；内存分配失败安全放弃不留半改；
   不得硬编码函数名/偏移、不得关闭其它 pass、不得改夹具期望值凑数、
   不得修既有语义缺陷、不得搬带 `.arkdata*` 标记的池字、不得改既有
   `.Llit_lp_*` 布局、不得产生新警告。
4. **测试与 pin**：
   - `tests/run_tidy_tests.py`：按实测刷新 `ON_PIN`（预期
     `(4847, 11920, 199346)`）、`GOAL`（≤ 11,920 B）、`saved`
     （预期 `272`）；`OFF_PIN` 必须不变；`CHANGED` 刷新 5 个单元的 ON
     元组与 sha256（`dma_ex`、`flash`、`flash_ex`、`rcc`、`ll_utils`，
     预期见 §3.2），其余 10 行保持原值；仍为 15 个文本变化 / 14 个代码
     变化单元；`SHAPE` 追加 R29 形状计数（按实测回填：如 `dma_ex`
     `LDR r9, .Llit_ps_0` 1→0、`MOV r2, r9` 1→0、`LDR r2, .Llit_ps_0`
     0→1、`LDR r10, .Llit_ps_3` 1→0、`MOV r5, r10` 1→0、
     `LDR r5, .Llit_ps_3` 0→1、`LDR r1, .Llit_ps_3` 0→2、
     `STR r0, [r10, #0]` 2→0、`STR r0, [r1, #0]` +2（既有行 17→19）；
     `flash` `LDR r8, .Llit_ps_0` 1→0、`LDR r0, .Llit_ps_0` 0→1、
     `MOV r8, r0` 0→1、`LDR r0, [r0, #24]` 0→1；`flash_ex`
     `LDR r8, .Llit_ps_1` 1→0、`MOV r4, r8` 1→0、`LDR r4, .Llit_ps_1`
     0→1、`LDR r2, .Llit_ps_1` 0→1、`LDR r0, [r2, #0]` 0→1、
     `STR r1, [r2]` 0→1；`rcc` `LDR r8, .Llit_ps_7` 1→0、
     `LDR r7, .Llit_ps_7` 0→1、`MOV r7, r8` 1→0、`MOV r8, r0` 0→1、
     `MOV r7, r0` 1→0、`SUB r1, r0, r7` 1→0、`SUB r1, r0, r8` 0→1、
     `LDR r0, [r8, #0]` 若干→若干、`LDR r0, [r7, #0]`、
     `LDR r6, .Llit_ps_1` 0→2、`MOV r6, r8` 2→0，`.Llit_ps_7:` 与
     `.word 0x40007000` 行数不变（搬移）但位置变化；`ll_utils`
     `LDR r10, .Llit_ps_5` 1→0、`LDR r0, .Llit_ps_5` 0→1、
     `LDR r0, [r0]` 0→1、`MOV r4, r10` 1→0、`LDR r4, .Llit_ps_5`
     0→1；精确计数在实现后按实测填，且不得改写已有条目）；`NEG_EXTRA_FIXTURES`
     新增 R29 负夹具，覆盖：R29a 站点与 base 非相邻 / imm 越界（>124
     或非 4 倍数）/ 基址非低目的寄存器；R29b 除拷贝外还有其它 rH 引用 /
     拷贝在站点前 / 破坏集 CALL 在站点与拷贝之间；R29c 非相邻拷贝；
     R29d 无可用 scratch / 块内含标签 / 块内使用 scratch / imm 越界；
     R29e 区间内读 rH 或 rL / 区域外前驱进入区域中段 / 区域出口目标
     处 rH 仍活 / 区间内 CALL clobber / 无 `d`；R29f 带 `.arkdata*`
     标记 / 池项多引用 / 无合格死槽；以及净 0 候选被拒、文本与代码
     不变；两臂（`-fno-opt-tidy` / `-O2`）文本与返回值一致（有 unicorn
     时执行）。断言逻辑不改；docstring 增 R29 说明。
   - `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
     `tests/run_chainpred_tests.py`：若含 tidy 的臂受影响，按其 pin
     实测值刷新（预期 5 单元主导的 −32 B 代码等），不改断言逻辑。
5. **局部回归（全量 `make test` 须另行请示）**：
   `tests/run_tidy_tests.py`、`tests/run_o2preset_tests.py`、
   `tests/run_opreset_tests.py`、`tests/run_chainpred_tests.py`、
   `tests/run_reload_tests.py`、`tests/run_install_tests.py
   --arkcc ./arkcc.exe`、`tests/run_linkage_tests.py`、
   `tests/run_partiallink_tests.py`、`tests/run_reloc_text_tests.py`；
   其余脚本若因同一变换失败，只允许按其 pin 实测值刷新且不得改断言
   逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自对齐吸收或保守
   检查跳过；必须：总代码严格低于 11,952 B、仅 §3.2 预期表内 TU
   变化（或如实记录新增变化并归因）、在 §6 如实报偏差与归因；不得
   回头改 §3.2 期望值。
7. **构建与工作区**：宿主构建 0 新增警告（既有警告保持）；工作区既有
   未提交 WIP 文件保持原样（不提交、不回滚、不删除）；不删任何文件；
   不新建分支；逐文件 `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段
   （`ark_locpool_text` 之后）新增 `static void ark_hireglit_text(AsmBuffer *b)`，
   用 `df_lines_split` / `df_lines_join` / `df_lines_clone` 维护行数组：
   - 文本快筛：存在高寄存器（`r8..r12`）的 `LDR rH, .Llit_ps_N` 行才
     进入（`tlf_ldr_lab_parse` + `df_is_low`）。
   - 外层不动点（上限 16 轮）：dirty 时 join 后 `df_layout_text` 得当前
     `rec` 与 code 总量；按 `.cfi_startproc`..`.cfi_endproc` 收集函数
     区间并自底向上遍历；每函数按行序找站点，按固定顺序
     **R29b → R29a（型1/型2）→ R29e(+R29f) → R29d → R29c** 逐规则
     尝试；候选构建在 `df_lines_clone` 副本上，用 `df_layout_text`
     验证「候选 code 严格小于当前」且「所有新写/改窄 literal `LDR` 行
     与改窄基址访问行 `rec == 2`」；首个通过则回写当前行数组、
     `dirty = 1`、进入下一轮（每轮一编辑）。
   - 复用既有设施：`tlf_parse_fn` / `tlf_analyze` / `tlf_line_is_norm` /
     `tlf_ldr_lab_parse` / `tlf_reg_subst` / `df_replace_reg_in_line` /
     `df_is_low` / `df_is_terminal_p` / `lpl_scan_pool` /
     `lpl_find_entry` / `lpl_count_other` / `df_contains_word` /
     `df_layout_text` / `df_lines_*`；成员/引用集合用 `TlfItem` 的
     `R`/`W`/`li`/`kind`/`tgt`/`succ`；站点支配检查用「删除站点后
     从入口不可达任一 rH 使用 item」的 BFS。
   - R29f 的死槽选择按 TU 行序自上而下扫描 `.align 4` 行，复用
     `df_is_terminal_p` 与 `df_contains_word` 验证标签无引用；池岛插入
     与删除在行数组上进行（删行用搬移/重写方式保持 combine）。
   - 处理完写回 `AsmBuffer`（`asmbuf_reserve` + `memcpy` +
     `b->buf[olen] = 0`，字节相同则不动）；内存分配失败安全放弃本次
     pass，不留半改。
2. 宿主构建 `arkcc.exe`（0 新警告）→ 用 95 TU 测量脚本重测 ON/OFF：
   核对 ON `(4847, 11920, 199346)`、5 个单元元组与 sha256（§2.4）、
   OFF 不变（4,923 / 12,192 / 200,519）、其余 90 TU 逐字节不变 → 刷新
   `tests/run_tidy_tests.py` 的 pin/GOAL/saved/CHANGED/SHAPE/负夹具/
   docstring 与受影响的 o2preset/opreset/chainpred pin → 跑 §3.5 局部
   回归 → 回填 §5/§6/§7 → 逐文件提交、推送 → 交付体积对比。
3. 若实测与 §3.2 期望有差，按 §3.6 记录偏差并归因。

---

## 5. 实现记录与实测读数

### 5.1 源码改动

- 只改 `src/backend/arm/backend_arm.c`（净 +1,040 行），未改
  config/main/预设/`Makefile` 旗标表，未新增旗标/开关：
  - 前向声明 `static void ark_hireglit_text(AsmBuffer *b);` 与
    `ark_locpool_text` / `ark_tidy_text` 同处（行 36679）；在
    `codegen_arm` 中 `ark_locpool_text(&buf)` 调用之后以同一
    `#if ARKCC_FEATURE_OPT_TIDY && ARKCC_FEATURE_OPT_TAILFOLD` 守卫与
    同一 `enable_opt_tidy && buf.len > 0` 条件调用
    `ark_hireglit_text(&buf);`（行 41278）。
  - 定义放在 `ark_locpool_text` 之后、`#endif /* ARKCC_FEATURE_OPT_TIDY */`
    之前（行 62557–63593）。结构 `HrgIns` / `HrgNeed` / `HrgCand` /
    `HrgCtx`；候选行副本与验证 `hrg_cand_init/free/set/del/ins/need/try`
    （经 `df_layout_text` 重布局，要求候选 code 严格小于当前且每个新写/
    改窄 literal `LDR` 行与改窄基址访问行 `rec == 2`）；行改写
    `hrg_set_ldr_lit` / `hrg_ins_ldr` / `hrg_replace_reg`；分析辅助
    `hrg_high_reg` / `hrg_is_pushpop` / `hrg_item_has_reg` /
    `hrg_kill_pop` / `hrg_copy_low` / `hrg_base_item` /
    `hrg_call_between` / `hrg_dominated` / `hrg_swap_regs_line` /
    `hrg_find_dead_slot`；规则 `hrg_r29b`、`hrg_r29a_base` /
    `hrg_r29a_type1` / `hrg_r29a_type2` / `hrg_r29a`、
    `hrg_r29e_build` / `hrg_r29e`（含 R29f 死槽池岛）、`hrg_r29d`、
    `hrg_r29c`；调度 `hrg_try_site`（固定顺序 R29b → R29a 型1/型2 →
    R29e(+R29f) → R29d → R29c）、`hrg_one_round`（每轮至多接受一个
    编辑）、`hrg_quick_screen`（高寄存器 `.Llit_ps_*` 宽站文本快筛）
    与 `ark_hireglit_text`（外层 16 轮不动点，按
    `.cfi_startproc`..`.cfi_endproc` 函数区间自底向上；写回方式与既有
    tidy pass 一致）。
  - 复用 `tlf_parse_fn` / `tlf_analyze` / `tlf_ldr_lab_parse` /
    `df_layout_text` / `df_lines_*` / `lpl_scan_pool` /
    `lpl_find_entry` / `lpl_count_other` / `df_is_terminal_p` /
    `df_contains_word` 等；内存分配失败安全放弃本次 pass，不留半改。
  - 未硬编码函数名或偏移；未改其它 pass、既有 `.Llit_lp_*` 布局、
    源池字与 `.arkdata*` 标记；未新增旗标。
- 宿主构建通过（0 error）；S229 新增区间（行 62557–63593）0 条编译
  警告，既有源码警告保持（口径见 §6.4）。

### 5.2 实测读数（95 TU，`-O2`，`-target arm -mcpu Cortex-M4 --reloc-data`）

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 82 显式旗标 + `-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |
| ON（`-O2`，S229） | **4,847** | **11,920** | **199,346** |
| S228 ON（对照） | 4,848 | 11,952 | 199,323 |

- OFF 与 S228 逐字节一致（off-is-off ✓）；ON 较 S228：−1 指令 /
  −32 B（−0.27%）/ +23 文本字节；命中硬目标 **代码 ≤ 11,920 B** 且
  与 §2.6 / §3.2 预期逐项一致。
- 对照：GCC 13.2.1 12,220 B（少 300 B，0.9755×）；armcc 5.06u7
  13,920 B（0.8563×）。
- 相对 S228 只有 §3.2 预期的 5 个 TU 变化（其余 90 个 TU 的 `-S`
  文本与 `-c` 对象逐字节相同），与 §2.6 预期一致：

| TU | S228 ON 指令 / 代码 / 文本 | S229 ON 指令 / 代码 / 文本 | Δ | 命中规则 | ON 文本 sha256 |
| --- | --- | --- | --- | --- | --- |
| `stm32f4xx_hal_dma_ex.c` | 473 / 1,104 / 25,418 | 473 / 1,096 / 25,432 | 0 / −8 B / +14 | R29b（69）+ R29d（156） | `d7f666ef02ef925a3bc25b7576e6a6e8e7b29562bc9a1c2ab243c84b2990a79b` |
| `stm32f4xx_hal_flash.c` | 329 / 812 / 12,782 | 330 / 808 / 12,797 | +1 / −4 B / +15 | R29a 型2（17） | `e79d4512d3b489cf01231c996977513013ce5e27f3b766d31fd7f8e913a1c7ec` |
| `stm32f4xx_hal_flash_ex.c` | 357 / 884 / 12,715 | 357 / 876 / 12,724 | 0 / −8 B / +9 | R29d（34） | `f6509f6c3663ccf2adec285d82ebe955ecd69246a3e193ece97d5880f1d0d340` |
| `stm32f4xx_hal_rcc.c` | 714 / 1,800 / 25,964 | 712 / 1,792 / 25,944 | −2 / −8 B / −20 | R29b（739）+ R29e/R29f（293） | `8e3ac0d5ae89fd86aa3041396150c19cba28ca303683e04ab539c1c5485609d6` |
| `stm32f4xx_ll_utils.c` | 270 / 684 / 11,064 | 270 / 680 / 11,069 | 0 / −4 B / +5 | R29a 型1（360） | `e25a63b2bb1cdfd73dd476bfb7ca7eace2c7fa8aa9e34146c6014c7240e19660` |

- 规则命中（7 条站，5 个 TU）：R29b `dma_ex` 69（拷贝 150）与
  `rcc` 739（拷贝 748、775）；R29a 型1 `ll_utils` 360；R29a 型2
  `flash` 17；R29e + R29f `rcc` 293（区域
  `{301, 303, 304, 305, 306, 307, 308, 309, 312}`，`ps_7` =
  `0x40007000` 搬到行 424 `.align 4` 之后并删除原池尾两行）；R29d
  `dma_ex` 156（拷贝 157，块 617/751，scratch r1）与 `flash_ex` 34
  （scratch r2）；R29c 无命中（`dma_ex` 156 由固定顺序更早的 R29d
  处理）。`dma_ex` 152（r12）与 `rcc` 29（r11）按 §2.2 负结论不纳入，
  未发生规则外改写或额外池字增删。

### 5.3 测试与 pin

- `tests/run_tidy_tests.py`：`ON_PIN=(4847, 11920, 199346)`；
  `OFF_PIN=(4923, 12192, 200519)` 不变；`saved == 272`；
  `GOAL = 11920`；`CHANGED` 只刷新 5 个单元的 ON 元组与 sha256
  （`dma_ex`、`flash`、`flash_ex`、`rcc`、`ll_utils`，其余 10 行保持
  原值；仍为 15 个文本变化 / 14 个代码变化单元）；`SHAPE` 为这 5 个
  单元追加 R29 形状计数 36 条（`dma_ex` 9、`flash` 4、`flash_ex` 6、
  `rcc` 12、`ll_utils` 5；既有条目未改，含 `rcc` 的
  `.Llit_ps_7:` / `.word 0x40007000` 搬到 `.Llit_lp_0:` 前的 0→1
  位置断言）；`NEG_EXTRA_FIXTURES` 新增 23 个 R29 负夹具（全部两臂
  文本与代码逐字节相同；安装 unicorn 后重跑门禁，每个夹具返回值与
  512 B SRAM 快照 / sp 亦一致）：

| 夹具 | 覆盖规则 / 拒因入口 | 两臂 text / code (B) |
| --- | --- | ---: |
| `neg_r29a_gap` | R29a 站点与 base 非相邻 | 1,588 / 110 |
| `neg_r29a_imm128` | R29a base 偏移 128 越界 | 1,589 / 110 |
| `neg_r29a_imm6` | R29a base 偏移非 4 倍数 | 1,575 / 110 |
| `neg_r29a_highdst` | R29a 目的寄存器非低寄存器 | 1,593 / 110 |
| `neg_r29b_extra` | R29b 除拷贝外还有其它 rH 引用 | 1,402 / 86 |
| `neg_r29b_copybefore` | R29b 拷贝在站点前 | 1,509 / 98 |
| `neg_r29b_call` | R29b 破坏集 CALL 在站点与拷贝之间 | 1,691 / 1,294 |
| `neg_r29c_gap` | R29c 非相邻拷贝 | 1,390 / 86 |
| `neg_r29c_net0` | 净 0 候选被拒（`dma_ex` 156 型 R29c 单候选） | 1,551 / 1,290 |
| `neg_r29d_noscratch` | R29d 无可用 scratch | 1,668 / 114 |
| `neg_r29d_label` | R29d 块间标签断块后第二块无 scratch | 1,684 / 118 |
| `neg_r29d_blkuse` | R29d 块内使用候选 scratch | 1,646 / 114 |
| `neg_r29d_imm128` | R29d 基址偏移 128 越界 | 1,466 / 94 |
| `neg_r29d_imm2` | R29d 基址偏移非 4 倍数 | 1,452 / 94 |
| `neg_r29f_marked` | R29f 源池项带 `.arkdata*` 标记 | 1,974 / 1,310 |
| `neg_r29f_multi` | R29f 源池标签多引用（`nother > 0`） | 1,806 / 1,306 |
| `neg_r29f_noslot` | R29f 无合格死槽 | 1,634 / 1,298 |
| `neg_r29e_intrh` | R29e 区间内读 rH | 1,628 / 1,298 |
| `neg_r29e_rl` | R29e 区间内读 rL（§6.1 第 4 条，叠加 `d` 拒因） | 1,595 / 1,298 |
| `neg_r29e_pred` | R29e 区域外前驱进入区域中段 | 1,683 / 1,306 |
| `neg_r29e_out` | R29e 区域出口目标 rH/rL 仍活（§6.1 第 6 条，BFS 纳入 NOP 块后被拒） | 1,677 / 1,306 |
| `neg_r29e_regcall` | R29e 区域节点 CALL clobber rH/rL | 1,767 / 1,302 |
| `neg_r29e_nod` | R29e 无 `d`（写 rL 的后续 item） | 1,563 / 1,294 |

  docstring 增加 R29 规则说明与负夹具清单；断言逻辑未改。
- `tests/run_o2preset_tests.py`：刷新 `OFF_PIN=(4954, 12160, 204909)`、
  `ON_PIN=(4847, 11920, 199346)`、`O2NOFOLD_PIN=(5601, 14192, 225343)`、
  `NOINLINE1_PIN=(4890, 12016, 203092)`、`NODEADLOAD_PIN=(4874, 11984, 200441)`、
  `NORELOAD_PIN=(4884, 12000, 200096)`（`O2NOALL_PIN` 不变）；`CHANGED`
  刷新 5 个单元的两臂（OFF 侧含 tidy 也随之变化：`dma_ex` 代码
  1,184→1,176 / 文本 26,598→26,612，`flash` 820→816 / 12,870→12,885，
  `flash_ex` 936→932 / 14,180→14,189，`rcc` 1,804→1,796 / 25,984→25,964，
  `ll_utils` 不变 720 / 12,296）与 ON 元组/sha256；详情串改为
  `'insns -107, code -240 B, text -5,563'`。
- `tests/run_opreset_tests.py`：刷新 `O2/O3=(4847, 11920, 199346)`、
  `O2nofold=(5601, 14192, 225343)`、`O1all=(5031, 12400, 208268)`；
  `O0/O1/O2noall` 不变。
- `tests/run_chainpred_tests.py`：`CROP_PIN=(4988, 12232, 214030)`
  （裁剪构建 tidy 仍开）；`OFF_PIN`/`ON_PIN`（tidy 关）不变。

### 5.4 局部回归

| 脚本 | 结果 |
| --- | --- |
| `tests/run_tidy_tests.py` | all checks passed（0 skipped，122 项 ok；含 23 个 R29 负夹具的 unicorn 运行时一致性） |
| `tests/run_o2preset_tests.py` | all checks passed（0 skipped） |
| `tests/run_opreset_tests.py` | all checks passed（0 skipped） |
| `tests/run_chainpred_tests.py` | all checks passed（0 skipped） |
| `tests/run_reload_tests.py` | all checks passed（2 skipped：Rule N 正例 / label-between-pair 负例，与 S228 同） |
| `tests/run_install_tests.py --arkcc ./arkcc.exe` | all checks passed（含 unicorn 运行安装树程序返回 181） |
| `tests/run_linkage_tests.py` | exit 0（1 skip：无 arm-none-eabi binutils） |
| `tests/run_partiallink_tests.py` | all checks passed（0 skipped） |
| `tests/run_reloc_text_tests.py` | all --reloc-text checks passed |

未跑全量 `make test`（按约定须另行请示）。

---

## 6. 判据修订与偏差说明

### 6.1 实现与 §2.3 冻结文字的实现边界（不放松任何规则语义）

1. **R29d scratch 的活跃性集合**：§2.3 写 `fn->li[first]`，实现用
   `fn->li2[first]`（`tlf_R2` 口径：调用参数寄存器计为读，更保守）；
   只可能多拒、不会多收；95 TU 的 `dma_ex`/`flash_ex` 结果不变。
2. **R29e 区域出口目标检查不可达**：§2.3 要求的
   `!inreg[t] && (fn->li[t] & (lbit | hbit)) != 0` 拒绝分支在实现中
   保留为防御性检查，但 BFS 纳入条件同式，凡带 rL/rH 活跃的目标已
   被纳入区域，故该分支不可达；区域出口语义由 BFS 闭包保证。
3. **R29e 区间内 CALL clobber 分支不可达**：区间循环先检查
   `(R | W) & hbit` 与 `W & lbit`；BL 的 `W` 含 r0–r3/r12/lr，破坏
   rL 或 rH 的 CALL 已被前者拒绝，独立 `tlf_call_clobbers_src` 分支
   保留为防御性检查；区域节点内的 CALL clobber 检查可达，由
   `neg_r29e_regcall` 覆盖。
4. **「R29e 区间内读 rL」负夹具**：§3.4 要求覆盖该项，但 §2.3 与
   实现只禁止区间内**写** rL（区间内读 rL 合法，值不变）；以
   `neg_r29e_rl` 在区间内读 rL 并叠加 `d` 的 `R` 含 rL 的拒因覆盖，
   记为边界说明。
5. **「R29d 块内含标签」负夹具**：§3.4 写作块内含标签；实现按标签
   断块（不直接拒绝整个候选），以 `neg_r29d_label`（标签把两个基址
   访问分块、第二块无可用 scratch）覆盖。
6. **「区域出口目标处 rH 仍活」负夹具**：同第 2 条该拒绝分支不可达；
   以 `neg_r29e_out`（区域分支目标为 `NOP`（kind 6），因 rH/rL 活被
   BFS 纳入区域后触发 `e reg-kind`）覆盖。

### 6.2 判据核对（与 §3.2 期望无偏差）

- ON 4,847 / 11,920 / 199,346、5 个变化单元的 ON 元组与 sha256、
  OFF 4,923 / 12,192 / 200,519、其余 90 个 TU 逐字节不变均与 §3.2
  一致；无 §3.6 偏差触发项；硬目标 11,920 B 恰好命中。
- 9 条宽站中 7 条由规则覆盖，`dma_ex` 152 与 `rcc` 29 按 §2.2 负
  结论不纳入；未产生规则外改写、寄存器重编号或语言/常量变化。
- 23 个 R29 负夹具覆盖 §3.4 全部要求项（其中第 4/5/6 项按 §6.1 的
  实现边界以组合拒因或断块后拒因覆盖）。

### 6.3 含 tidy 臂的 pin 刷新（按 §3.4 允许）

- 本次变化全部来自 R29；只按实测刷新 pin，不改断言逻辑：o2preset 的
  OFF / ON / O2nofold / noinline1 / nodeadload / noreload 与 `CHANGED`
  的 5 个单元两臂，opreset 的 O2/O3/O2nofold/O1all，chainpred 的
  `CROP_PIN`。其中 o2preset OFF 臂（79 显式旗标，含 `-fopt-tidy`）同样
  受 R29 影响：4,955 → 4,954 指令（−1）、12,184 → 12,160 B（−24 B）、
  204,891 → 204,909 B（+18），属预期；tidy 门禁的 OFF 臂（82 显式旗标
  + `-fno-opt-tidy`）不含 R29，4,923 / 12,192 / 200,519 不变。
- 其他脚本未因同一变换失败。

### 6.4 构建警告口径

- 宿主构建 0 error；本轮既有源码警告 103 条（`backend_arm.c` 101、
  `preproc.c` 1、`backend_c.c` 1，均为未改动的既有代码）；S229 新增
  区间（行 62557–63593）0 条警告。与 S228 §6.3 口径一致。

### 6.5 测试环境备注

- 测试用 Python 环境原先未安装 `unicorn`，运行时语义段按设计跳过；
  本轮安装 `unicorn 2.1.4` 后重跑 `run_tidy_tests.py` 与
  `run_install_tests.py`，运行时语义段（负夹具返回值/快照/sp、安装树
  程序返回 181）实际执行通过。此前各 pin 脚本的 `(1 skipped)` 均为
  unicorn 未装所致，安装后已重跑确认（见 §5.4）。

---

## 7. 未做与限制

- 未纳入（规则排除或留作后续批次）：
  1. `rcc` 29 / `r11` 与 `dma_ex` 152 / `r12` 两条高寄存器宽站
     （§2.2 负结论 2、3）。
  2. R29f 对带 `.arkdata*` 标记源池字的搬移（R29a–R29e 非搬移规则
     允许标记；R29f 要求无标记）。
  3. R29c 本批 0 命中（`dma_ex` 156 由固定顺序更早的 R29d 处理）；
     净 0 候选按通用验证拒绝。
  4. 保守/不可达分支未专门造夹具：R29e 区域出口 rH/rL 活、区间内
     CALL clobber（§6.1 第 2、3 条）；R29d 块内标签按断块处理
     （§6.1 第 5 条）。
  5. S228 遗留项（带标记池字、`nother > 0 && nsites < 3` 分组、净 0
     候选、空 `.Llit_lp_*` 清理等）保持不变。
- 限制：
  - 结论只对 95 TU / 这组旗标 / 当前 codegen 成立。
  - R29 只在 `-fopt-tidy` 内、函数区间内高寄存器 `r8..r12` 的
    `.Llit_ps_*` 宽站生效；每轮至多一个编辑、16 轮不动点；候选必须
    整体 code 严格变小且新写/改窄 literal `LDR` 与改窄基址访问行
    `rec == 2`，否则拒绝且文本不变。
  - 全量 `make test` 未跑（须另行请示）。
  - `run_linkage_tests.py` 的汇编链接段因无 arm-none-eabi binutils
    跳过 1 项；`run_reload_tests.py` 的 2 个既有夹具跳过与 S228 相同。
