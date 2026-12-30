# S226：局部 peephole 清理第六批（修正版：R16 扩展 + R25 `.arkdata` 地址对池化）

[English](S226TIDY.en.md) | 中文

**状态**：本批是**体积优化批**（2026-12-30，HEAD `0b99d23` + 当前工作区未
提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。承接 S224（ON 4,858
指令 / 12,004 代码字节 / 199,390 文本字节）与 S225（门禁环境修复，不改
编译器产物）之后用户的「接着开下一批，继续收窄和 GCC 的差距，先冻判据
文档推 gitee 再实现」。

**本文件是修正版**：`0b99d23` 提交的旧版判据把「三指令往返折叠」命名为
R25，其 24 处候选来自对 `-S` 文本的粗略扫描与错误的 `-O1` 汇编调研，
在真实 `-O2` 语料（以 `-c` 对象反汇编的 16/32 位指令宽度为准）上 **0
命中**；该规则与旧版判据在实现前已撤回，旧版文档与本版冲突处以本版为准。
本版在真实 `-O2` 语料上重新调研，只保留实测有命中且语义可证的两类：
**R16 扩展**（既有 R16 增加 `UBFX` 生产者，并允许生产者与 `MOV` 之间
隔最多 3 条同基本块普通指令）与**重新定义的 R25**（`.arkdata` 标记的
`MOVW`/`MOVT` 地址对改写为 `LDR` 已有 `.arkdataw` 池字 + `ADD`/`SUB`
立即数差）。§3 的冻结判据在**改动任何源码之前**写死并先单独提交、推送；
§5 / §6 / §7 在实现与局部验证后回填。不跑全量 `make test`（须另行请示），
不删除任何文件。

---

## 0. 口径（测量前写死）

1. **语料**：与 `docs/S212SIZEGAP.md` / `docs/S213O2PRESET.md` /
   `docs/S216NEXTCAND.md` / `docs/S217CMPHOISTLATE.md` /
   `docs/S218CHAINPRED.md` / `docs/S219TIDY.md` / `docs/S220TIDY.md` /
   `docs/S221TIDY.md` / `docs/S222TIDY.md` / `docs/S224TIDY.md` 相同的
   95 个 TU，同一组 `-I` 与宏 `STM32F401xE` / `USE_HAL_DRIVER`。
2. **arkcc**：当前工作区构建，`-target arm -O2 -mcpu Cortex-M4
   --reloc-data`。当前 pin 复核（S224 / S225 后）：ON 臂 **4,858 指令 /
   12,004 代码字节 / 199,390 文本字节**；OFF 臂（`-O2` + 82 显式旗标 +
   `-fno-opt-tidy`）**4,923 / 12,192 / 200,519**。
3. **字节口径**：`-c` 对象的 `ARKOBJ2` 头偏移 8..12 的 LE u32 `code_len`
   （含字面量池字，不含数据段）；文本口径为 `-S` 输出字节数。
4. **指令宽度口径（本批关键）**：所有候选判定、收益与对齐吸收一律以
   `-c` 对象经 capstone 顺序反汇编得到的真实 16/32 位指令宽度为准，不用
   `-S` 文本回汇编或按助记符估计的宽度（`-S` 文本重新汇编时字面量 `LDR`
   与分支取保守编码，`ADD rD, rD, #imm` 之类还可能是窄/宽两种）。已核：
   95 TU 的指令字节总长 E 满足 `E % 4 == 0`，各 TU 的 `.align 4` 只在
   末尾字面量池之前（`pad = (4 - E % 4) % 4`，
   `code = E + pad + 4 * 池字数`），删去 d 字节（d 为偶）后的净变化为
   `d` 加上 `pad` 的变化：`d = 2` 时若原 `pad = 2` 则 `pad` 变 0、净减
   4 B，若原 `pad = 0` 则 `pad` 变 2、净减 0 B。
5. **对照基线**：GCC 13.2.1 `-O2` 95 TU 代码 **12,220 B**
   （`docs/GCC_BASELINE.md`），armcc 5.06u7 **13,920 B**；当前 arkcc
   12,004 B 已低于 GCC 216 B（0.9823×）。
6. **边界**：所有结论只对这 95 TU、这组旗标与当前 codegen 成立。

---

## 1. 目标（用户指示）

> 「撤回 R25，按真实 -O2 重做调研并重冻判据（推荐）……目标字节数按新
> 调研的真实命中重新给出，不照搬 92 B。」

**硬目标**：95 TU `-O2` 代码字节严格低于 S224 的 12,004 B，且 ≤
**11,984 B**（至少再省 20 B）；按 §2 实测预期 **11,980 B**（较 GCC
13.2.1 少 240 B，0.9804×）。指令数预期 4,858 → **4,851**（−7）；文本
字节以实测回填。若个别候选中因保守检查被跳过，允许按 §3.6 偏差规则
记录，但总代码必须严格低于 12,004 B。

---

## 2. 只读调研（写判据前已确认的事实，全部来自真实 `-O2`）

### 2.1 方法与语料

- 对 95 TU 分别编译 `-S` 与 `-c`，用 capstone 顺序反汇编 `.o` 的代码段
  并与 `-S` 指令行逐条对齐（`rel`、`line`、`size`、`addr`、`mn`、`op`），
  得到 4,858 条指令、12,004 代码字节的真实宽度映射（总指令/代码与 pin
  完全吻合）。所有「可省字节」「可窄化」「对齐吸收」均在该映射上判定。
- 逐 TU 建 CFG 与寄存器/标志活跃性，并按 `.type NAME, %function`、
  `.global NAME`、`.thumb_func` 定义的全部符号作为入口做可达性分析。

### 2.2 已确认 0 命中或作废的方向（负结论）

以下方向均已在真实 `-O2` 语料上核查，**0 命中或收益为 0，本批不做**，
并在此记录以免后续重复调研：

1. **原 R25 三指令往返折叠**（`MOV rT,rX`; `OP rT,rS`; `MOV rX,rT`）：
   0 命中（原 24 处来自旧版错误调研，真实 `-O2` 下不存在）。
2. **全局不可达代码**：以全部 `.type %function` / `.global` /
   `.thumb_func` 符号为入口做 CFG 可达性，**死指令 0 条**。早先只认
   `.type` 得到的「57 条不可达」是入口漏报的假阳性，无可删死代码。
3. **`CMP rX,#-1` → `CMN rX,#1`**：无效。本后端的 `CMN` 没有 16 位
   立即数形式（后端编码器明文规定 `CMN r0,#4` 恒为 32 位），改写后仍
   4 B；语料中唯一的 `CMP r6,#4294967295` 所在 TU 末尾 `pad = 0`，即使
   省 2 B 也会被对齐吸收，净收益 0。
4. **宽非 S 运算窄化为 S 形且标志 dead**：0 候选（例如 `ADD r7,r2,#1`
   的 `-S` 文本在 `-c` 里本来就是 2 B 的 `ADDS`）。
5. **分支化简**：无 fallthrough 的 `B`；无 `Bcc` 跳过紧跟 `B` 可删的
   形状；`Bcc`+`B`、`B`→`B` 均为双远端目标或同宽不省字节；`Bcc` 跳过
   一条指令是 `CBZ`/`BNE` 语义，不可删。
6. **`MOV rD,rS` + 单次消费传播**：0 命中（40 处目标是调用参数、返回
   拷贝、`POP`/`BX`）。
7. **其余局部形状**：相邻重复指令仅 1 处且保留；宽 3 操作数 ALU/shift
   且 `rD==rS` 低寄存器 0 命中；16 位无立即数 `ORR/AND/BIC/EOR`；无
   16 位 SP 相对 `LDRB`；宽 `LDR` literal 均因偏移 > 1020 或目标为高
   寄存器不可窄化；字面量池去重 0 收益；死 `MOV` 0；死纯指令 0。
8. **`MOVW`/`MOVT` 非 `.arkdata` 场景**：纯 `MOVW` 单用、同值两次
   （如 8192×2、500×2、5000×2）池化净收益 0 或更差；`.arkdatasymw` 对
   不在候选。
9. **`MOVS #0; CMP #0; BNE`** 等 join 后重复比较属全局改造，不在本批。

### 2.3 候选一：R16 扩展（`UBFX` 生产者 + 允许中间隔 1–4 条指令）

现有 R16（`tdy_rule_r16`）只处理紧邻的 `OP ... rT` ; `MOV rX,rT`
（`rT` 在 `MOV` 后 dead），支持 `UXTB/UXTH/UDIV/LDR` 与可交换 2 操作数
ALU。真实 `-O2` 中有 5 处命中需要两类扩展：

- **新增 `UBFX rT, rS, #l, #w` 生产者**：改写目的为 `rX`
  （`UBFX rX, rS, #l, #w`），其余操作数不变；`UBFX` 是 32 位编码，
  改目的寄存器不改变宽度（仍 4 B）；删除 2 B 的 `MOV`，净 −2 B。
  语义：原序列先算 `rT = field(rS)` 再 `rX = rT`；改写后直接
  `rX = field(rS)`，因为 `rS` 不被改写，且 `rT` 在 `MOV` 后 dead。
- **生产者与 `MOV` 之间允许隔 1–4 条普通指令**（即 `MOV` 在生产者之后
  第 2 至第 4 条指令位置，最多 3 条中间指令）：所有中间指令必须同属
  一个基本块且为普通数据/访存指令（`kind == 0`，非分支/调用/返回），
  不读也不写 `rT`、不读也不写 `rX`（改写后生产者提前写 `rX`，且不再
  写 `rT`，故中间指令不得依赖二者的旧值或新值），中间位置及 `MOV`
  行均不得挂被引用标签，所有涉及行均未被先前规则删除或编辑；生产者
  行同样做标签与编辑检查；`rT` 在 `MOV` 之后 dead（沿用
  `tdy_live_after2`）。
- 真实命中（经活跃性与上下文逐条核对，5 处 / 3 个 TU）：
  - `55_stm32f4xx_hal_rcc_ex.c:261-262`：
    `UBFX r3,r3,#28,#3` ; `MOV r1,r3` → `UBFX r1,r3,#28,#3`。
  - `25_stm32f4xx_hal_flash.c:178,180`：
    `LDR r7,[r6,#12]` ; `LDRB r1,[r6,#8]` ; `MOV r0,r7` →
    `LDR r0,[r6,#12]`（中间 `LDRB` 不触碰 `r0`/`r7`，`r7` dead）。
  - `54_stm32f4xx_hal_rcc.c:859,863`：
    `LDR r5,.Llit_ps_19` ; `LDR r4,[r6]` ; `UBFX r4,r4,#6,#9` ;
    `MOV r3,#0` ; `MOV r0,r5` → `LDR r0,.Llit_ps_19`（中间不触碰
    `r0`/`r5`，`r5` 在该路径 dead；同一函数另一路径上读 `r5` 的是更早
    一次 `LDR r5`，不受影响）。
  - `54_stm32f4xx_hal_rcc.c:861,865`：
    `UBFX r4,r4,#6,#9` … `MOV r2,r4` → `UBFX r2,r4,#6,#9`（中间
    `MOV r3,#0` / `MOV r0,r5` / `MOV r1,#0` 不触碰 `r2`/`r4`，`r4` dead）。
  - `54_stm32f4xx_hal_rcc.c:875,879`：同形状重复块
    `UBFX r4,r4,#6,#9` … `MOV r2,r4` → `UBFX r2,r4,#6,#9`。

  | TU | 命中行 | S224 指令 / 代码 | 代码净变 |
  | --- | --- | --- | ---: |
  | `stm32f4xx_hal_rcc_ex.c` | 261-262 | 343 / 920 | −4 B（920 → 916） |
  | `stm32f4xx_hal_flash.c` | 178,180 | 331 / 816 | −4 B（816 → 812） |
  | `stm32f4xx_hal_rcc.c` | 859,863 / 861,865 / 875,879 | 719 / 1,828 | −8 B（1,828 → 1,820） |

  说明：`rcc_ex` 与 `flash` 各删 1 条 2 B 指令、原 `pad = 2` 变 0，
  故净 −4 B；`rcc` 删 3 条共 6 B、原 `pad = 2` 变 0，故净 −8 B。
  合计 **−16 B / −5 指令**。

### 2.4 候选二：R25（重定义）`.arkdata` 地址对 → `.arkdataw` 池字 `LDR` + 立即数差

- **目标形状**（整 TU 行级，覆盖无 `.cfi_startproc` 的初始化 stub）：
  连续的 `.arkdata` 行、`MOVW rD,#lo` 行、`MOVT rD,#hi` 行（`rD` 为低
  寄存器 0..7，`lo`/`hi` 解析后拼成 32 位目标值 `T = (hi << 16) | lo`）。
  这是后端 `emit_mov_addr32` 物化 `.arkdata` 地址的固定配对。
- **语义依据（链接器源码核实）**：`--reloc-data` 下，`.arkdata` 的
  `MOVW/MOVT` 对记为类型 6 重定位（`arm_patch_movw_movt`），
  `.arkdataw` 池字记为类型 16（`ARM_RELOC_DATA_WORD`，
  `arm_patch_word32`），二者在 `ld_relocate_data` 中加的是**同一个**
  每对象数据段增量 `g_ld_data_delta[obj]`。因此若已有 `.arkdataw` 池字
  初值 `V` 满足 `diff = T − V`、`|diff| ≤ 4095`，则把地址对改写为
  `LDR rD, .Llit_X`（加载 `V + delta`，2 B 窄编码）+ `ADD rD, rD, #diff`
  （或 `diff < 0` 时 `SUB rD, rD, #abs(diff)`，保守使用 4 B 非 S 的宽
  编码以免触碰标志）后，结果恒为 `T + delta`，与原 `MOVW/MOVT` 等价。
  `diff == 0` 时只需 `LDR` 并删去两行。原 `MOVW`/`MOVT` 行改写后
  `.arkdata` 标记行删除；改写对象的其余 `.arkdataw`/`.arkdatasymw` 池字
  仍在（两处命中所在对象均另有数据重定位词），需在局部回归中用
  `--reloc-data` 链接路径确认不触发 `patched == 0` 类错误。
- **保守条件**：优先选择 `|diff|` 最小的既有 `.arkdataw` 池字（同值
  优先）；`LDR` 必须为 16 位窄编码（以改写后的布局计算 PC 相对偏移，
  4 字节对齐且在 0..1020）；目标 `rD` 低寄存器；改写后 `-S` 文本与
  `-c` 对象布局均需重算；不碰 `.arkdatasymw`、`.arkdata` 符号对与
  有 `.cfi` 函数内的其他行；不改动任何未被匹配的行。
- 真实命中（`.arkdata` 在 95 TU 中仅 2 处，均在无 `.cfi` 初始化 stub）：

  | TU / 行 | 原序列 | 目标值 | 选用池字 | diff | 改写 | 原 end / pad | 改后 end / pad | 代码净变 |
  | --- | --- | --- | --- | ---: | --- | --- | --- | ---: |
  | `system_stm32f4xx.c:95-97` | `.arkdata`; `MOVW r1,#20`; `MOVT r1,#8192` | `0x20000014` | `.Llit_ps_6 = 0x20000004`（`.arkdataw`） | +16 | `LDR r1,.Llit_ps_6`; `ADD r1,r1,#16` | 170 / 2 | 168 / 0 | −4 B（208 → 204） |
  | `stm32f4xx_hal.c:396-398` | `.arkdata`; `MOVW r1,#12`; `MOVT r1,#8192` | `0x2000000c` | `.Llit_ps_12 = 0x20000008`（`.arkdataw`） | +4 | `LDR r1,.Llit_ps_12`; `ADD r1,r1,#4` | 410 / 2 | 408 / 0 | −4 B（496 → 492） |

  两处原 `MOVW+MOVT` 共 8 B，改为 `LDR`（2 B）+ `ADD`（4 B）共 6 B，
  且末尾 `pad` 由 2 变 0，故各净 −4 B。`LDR` 偏移经布局重算后分别为
  36（`system`）与 68（`hal`），4 字节对齐且远小于 1020。合计
  **−8 B / −2 指令**。

### 2.5 规则未纳入的相邻方向

- `19_dma:432/438` 的 `LSL r0,r1; MOV r8,r0` 目标为高寄存器 `r8`，
  即使改窄生产者也无字节收益；`24_exti:321` 的 2 操作数 `LSRS` 目标
  即其源，语义不可改目的；其余 `MOV` 邻近点均为调用参数或返回拷贝。
- 其余大量宽 `ORR/AND/BIC/LDR/UBFX/MOVW` 均无局部可省形状（见 §2.2）。

### 2.6 预期合计（实现后以实测复核）

| TU | S224 指令 / 代码 | S226 预期指令 / 代码 | Δ 指令 / Δ 代码 |
| --- | --- | --- | ---: |
| `stm32f4xx_hal_rcc.c` | 719 / 1,828 | 716 / 1,820 | −3 / −8 B |
| `stm32f4xx_hal_rcc_ex.c` | 343 / 920 | 342 / 916 | −1 / −4 B |
| `stm32f4xx_hal_flash.c` | 331 / 816 | 330 / 812 | −1 / −4 B |
| `system_stm32f4xx.c` | 73 / 208 | 72 / 204 | −1 / −4 B |
| `stm32f4xx_hal.c` | 184 / 496 | 183 / 492 | −1 / −4 B |
| 合计 | 4,858 / 12,004 | **4,851 / 11,980** | **−7 / −24 B** |

其余 90 个 TU 预期 `-c` 对象与 `-S` 文本逐字节不变。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **旗标与接入**：**不新增旗标、不新增开关**，两类规则都并入既有
   `-fopt-tidy`（`g_config.enable_opt_tidy`、`ARKCC_FEATURE_OPT_TIDY`），
   运行位置仍为 `ark_tidy_text`。
   - **R16 扩展**：直接改造现有 `tdy_rule_r16`（保持其在函数内规则链中
     的位置），加入 `UBFX` 生产者分支与“生产者后最多第 4 条指令处的
     `MOV`”搜索；含 `IT` 函数仍只跑 R2/R6b，不进入 R16。
   - **R25（重定义）**：新增整 TU 行级规则（与 R19/R5_stub 同层的全 TU
     行扫描，覆盖无 `.cfi` 的初始化 stub），在 `ark_tidy_text` 的全局
     阶段运行，按 §2.4 的形状与保守条件改写。
   - `-fno-opt-tidy` 仍保证 **off-is-off**：与 S224 OFF 臂逐字节相同
     （4,923 / 12,192 / 200,519）。
   - 只改 `src/backend/arm/backend_arm.c`、`tests/run_tidy_tests.py`、
     受影响的 pin 脚本、`docs/S226TIDY*.md` 及根 `arkcc.exe` 构建产物；
     不改 config/main/预设/`Makefile` 旗标表。
2. **硬读数（期望值，实测以本表为准；偏差按 §3.6 规则处理）**：
   - 95 TU `-O2` ON 臂：预期 **4,851 指令 / 11,980 代码字节 / 文本实测
     回填**；硬目标 **代码 ≤ 11,984 B 且严格小于 12,004 B**。
   - 仅 §2.6 表列 5 个 TU 变化（允许 ±4 B/单元的保守跳过偏差，须在 §6
     记录）；其余 90 个 TU 的 `-c` 对象与 `-S` 文本逐字节不变。
   - 逐 TU 预期（ON 指令 / 代码字节，基线为 S224）：

   | TU | S224 指令 / 代码 | S226 预期指令 / 代码 | Δ 代码 |
   | --- | --- | --- | ---: |
   | `stm32f4xx_hal_rcc.c` | 719 / 1,828 | 716 / 1,820 | −8 B |
   | `stm32f4xx_hal_rcc_ex.c` | 343 / 920 | 342 / 916 | −4 B |
   | `stm32f4xx_hal_flash.c` | 331 / 816 | 330 / 812 | −4 B |
   | `system_stm32f4xx.c` | 73 / 208 | 72 / 204 | −4 B |
   | `stm32f4xx_hal.c` | 184 / 496 | 183 / 492 | −4 B |

   - 每处变换只允许 §2.3 / §2.4 所列规则形状的行变化，不得出现规则外
     的指令改写、寄存器重编号、池字新增或新常量。
3. **语义**：两类规则每条都做 §2.3 / §2.4 的保守合法性检查，不满足即
   放弃；R25 依赖链接器同一数据增量的论证必须在局部回归里经
   `--reloc-data` 链接路径实测（见 §3.5）；不得改地址、硬编码函数名/
   偏移、关闭其它 pass、改夹具期望值凑数；不修既有语义缺陷。
4. **测试与 pin**：`tests/run_tidy_tests.py` 按实测刷新 `ON_PIN`、
   `GOAL`（≤ 11,984 B）、`saved`（212 B）、变化单元表（新增
   `stm32f4xx_hal.c` / `stm32f4xx_hal_flash.c` / `stm32f4xx_hal_rcc.c` /
   `stm32f4xx_hal_rcc_ex.c` / `system_stm32f4xx.c` 的 ON 元组与 sha256）、
   `SHAPE`（追加 R16 扩展与 R25 形状）及文档头注释；OFF pin 必须不变；
   断言逻辑不改。负夹具新增：R16 的 `UBFX` 生产者但 `rT` 之后仍活、
   中间指令读/写 `rX` 或 `rT`、中间有分支、超过 4 条指令距离；R25 的
   `diff > 4095`、无 `.arkdataw` 池字、`.arkdata` 对不连续、非低寄存器、
   `LDR` 偏移超范围；两臂文本与返回值相同（有 unicorn 时执行）。
5. **局部回归（全量 `make test` 须另行请示）**：`tests/run_tidy_tests.py`、
   `tests/run_o2preset_tests.py`、`tests/run_opreset_tests.py`、
   `tests/run_chainpred_tests.py`、`tests/run_reload_tests.py`，以及覆盖
   `--reloc-data` 链接/重定位路径的局部测试（如 `tests/run_install_tests.py`
   与 `tests/run_reloc*`，以 `tests/` 实际存在的脚本为准）；其余脚本若因
   同一变换失败，只允许按其 pin 实测值刷新且不得改断言逻辑。
6. **偏差规则**：若实测与 §3.2 期望有差，只允许来自对齐吸收、保守检查
   跳过或链接器约束导致某站点放弃；必须：总代码严格低于 12,004 B、仅
   §3.2 表内 5 个 TU 变化、在 §6 如实报偏差与归因；不得回头改 §3.2
   期望值。
7. **构建与工作区**：宿主构建 0 新增警告；工作区既有未提交 WIP 文件保持
   原样（不提交、不回滚、不删除）；不删任何文件；不新建分支；逐文件
   `git add`，不用 `git add -A`；文档不暴露本机路径。

---

## 4. 实现计划

1. 在 `backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段改造
   `tdy_rule_r16`：新增 `UBFX` 生产者分支（改目的 `ops.v[0]` 为 `rx`）；
   将“紧邻”放宽为对 `d = 1..4` 的 `MOV` 搜索，检查中间指令为普通
   非控制流指令、其读/写掩码不触碰 `rT`/`rX`、所有相关标签无引用、未被
   编辑/删除；保持原有 `tdy_live_after2` 与宽度检查。
2. 新增 `tdy_rule_r25`：全 TU 行级扫描 `.arkdata` + `MOVW rD,#lo` +
   `MOVT rD,#hi`，从前方池中找带 `.arkdataw` 标记的 `.word`，按
   `|diff|` 最小选取，重算行位置使 `LDR` 偏移落在 0..1020 且 4 对齐；
   用 `tlf_set_line` 改写 `MOVW` 行、`MOVT` 行与 `.arkdata` 行（置空），
   标记 `c->edited`；在 `ark_tidy_text` 全局阶段调用。
3. 宿主构建 → 用 95 TU 测量脚本重测 ON/OFF（逐 TU 核对预测与对齐）→
   刷新 `tests/run_tidy_tests.py` 的 pin/shape/负夹具 → 局部回归（含
   `--reloc-data` 链接路径）→ 回填 §5/§6/§7 → 逐文件提交、推送 →
   交付体积对比（GCC 13.2.1 / armcc）。

---

## 5. 实现记录与实测读数

### 5.1 源码改动

只改 `src/backend/arm/backend_arm.c` 的 `#if ARKCC_FEATURE_OPT_TIDY` 段，
未新增旗标/开关（仍由 `-fopt-tidy` 控制）：

- **`tdy_rule_r16`（扩展）**：新增 `UBFX` 生产者分支（改目的为 `rX`）；
  把紧邻 `MOV` 放宽为 `d = 1..4` 的搜索（`MOV` 在生产者的后第 1 至第 4
  条指令位置，即最多 3 条中间指令）。中间项要求：同基本块、普通数据/
  访存指令（`kind == 0`）、行未编辑且标签无引用、读/写掩码不触碰
  `rT`/`rX`，并且所有中间项之间读/写掩码两两不相交（含已被更早
  R16/R17 折叠删除的 `del[k]` 项）。生产者行标签不要求无引用（沿用
  基线行为，例如 `hal.c` 的 `.Ltailfold_1` 是跳入点，改写后仍成立）。
  `rT` 在消费者之后 dead 的检查用局部按写回分析的 `tdy_r16_live_after`。
  除 `MOV rX,rT` 外，同时接受 pre-R23 形态
  `UBFX rT,rS,#l,#w ; AND rX,rT,#imm`（`imm` 的低 `w` 位全为 1 时
  `AND` 是纯拷贝），直接改写 `UBFX` 的目的寄存器为 `rX`。
- **新增 `tdy_rule_r25`（整 TU 行级）**：识别无 `.cfi` 函数内
  （`ln_fn < 0`）的 `.arkdata` + `MOVW rD,#lo` + `MOVT rD,#hi`
  （`rD` 为 `r0..r7`，`MOVW`/`MOVT` 之间只允许空行与 `.loc`/`.file`），
  向前搜索带 `.arkdataw` 标记的 `.Llit` 池字 `.word`（只认类型 16 池字，
  不碰 `.arkdatasymw`），取 `|diff| ≤ 4095` 的最小者（同值优先）；
  把 `MOVW` 行改写为 `LDR rD,.Llit_X`，`MOVT` 行改写为
  `ADD rD,rD,#diff` / `SUB rD,rD,#|diff|`（`diff == 0` 时置空），
  `.arkdata` 行置空；用 `tlf_cur_pos` 重算布局，若 `LDR` 的 PC 相对
  偏移不在 0..1020 或非 4 字节对齐则整组行回滚（不标记 edited）。
  在 `ark_tidy_text` 的全局阶段调用，顺序为
  `r5_stub, r4, r25, r19`。

### 5.2 95 TU 实测

`-target arm -O2 -mcpu Cortex-M4 --reloc-data`，同一组 `-I` 与宏：

| 臂 | 指令 | 代码字节 | 文本字节 |
| --- | ---: | ---: | ---: |
| OFF（`-O2` + 82 显式 + `-fno-opt-tidy`） | 4,923 | 12,192 | 200,519 |
| ON（`-O2`） | 4,853 | 11,984 | 199,310 |
| 差（ON − OFF） | −70 | −208 B（−1.71%） | −1,209 |

- OFF 与 S224 逐字节相同，off-is-off 成立；相对 S224 的 ON
  （4,858 / 12,004 / 199,390）本批为 **−5 指令 / −20 代码字节 /
  −80 文本字节**。
- 硬目标（代码 ≤ 11,984 B 且严格小于 12,004 B）**恰好达标**
  （11,984 B）；距 GCC 13.2.1（12,220 B）少 236 B（0.9807×），
  相对 armcc 5.06u7（13,920 B）为 0.8609×；未达 §1 的 11,980 B 预期
  （差 4 B，见 §6）。

逐 TU 实测（ON 臂，基线为 S224；只有 §2.6 的 5 个 TU 变化，其余 90 个
TU 的 `-c` 代码字节与 `-S` 文本逐字节不变）：

| TU | S224 指令 / 代码 | S226 实测指令 / 代码 | Δ 指令 / Δ 代码 | §2.6 预期 | 归因 |
| --- | --- | --- | ---: | ---: | --- |
| `stm32f4xx_hal_rcc.c` | 719 / 1,828 | 716 / 1,820 | −3 / −8 B | −8 B | R16 扩展 3 处命中 |
| `stm32f4xx_hal_rcc_ex.c` | 343 / 920 | 342 / 916 | −1 / −4 B | −4 B | R16 扩展 1 处（`UBFX; AND` 形态） |
| `stm32f4xx_hal_flash.c` | 331 / 816 | 330 / 816 | −1 / 0 B | −4 B | R16 扩展 1 处，删 2 B 被对齐吸收 |
| `system_stm32f4xx.c` | 73 / 208 | 73 / 204 | 0 / −4 B | −4 B | R25 1 处（2 条 → 2 条） |
| `stm32f4xx_hal.c` | 184 / 496 | 184 / 492 | 0 / −4 B | −4 B | R25 1 处（2 条 → 2 条） |
| 合计 | 4,858 / 12,004 | 4,853 / 11,984 | −5 / −20 B | −7 / −24 B | 见 §6 |

命中明细（与 §2.3 / §2.4 对应）：

- R16 扩展 5 处 / 3 个 TU：`rcc_ex` 1 处（`UBFX r3,r3,#28,#3 ;
  AND r1,r3,#7` → `UBFX r1,r3,#28,#3`）；`flash` 1 处
  （`LDR r7,[r6,#12] ; LDRB r1,[r6,#8] ; MOV r0,r7` →
  `LDR r0,[r6,#12]`）；`rcc` 3 处（`LDR r5,.Llit_ps_19 … MOV r0,r5`
  → `LDR r0,.Llit_ps_19`，以及两处 `UBFX r4,r4,#6,#9 … MOV r2,r4`
  → `UBFX r2,r4,#6,#9`）。
- R25 2 处 / 2 个 TU：`system_stm32f4xx.c`（`.arkdata`; `MOVW r1,#20`;
  `MOVT r1,#8192` → `LDR r1,.Llit_ps_6` ; `ADD r1,r1,#16`，池字
  `.Llit_ps_6 = 0x20000004`，diff +16）与 `stm32f4xx_hal.c`
  （`.arkdata`; `MOVW r1,#12`; `MOVT r1,#8192` → `LDR r1,.Llit_ps_12` ;
  `ADD r1,r1,#4`，池字 `.Llit_ps_12 = 0x20000008`，diff +4）。
- 与 tidy 关闭臂（OFF）相比，15 个 TU 的 `-S` 文本变化（`main.c` 及
  14 个 HAL TU，含 `pwr_ex` 只变文本不变代码），14 个 TU 代码字节变化；
  这是 R1–R24 既有规则与本批 R16 扩展/R25 的累计效果。

### 5.3 测试与负夹具

- `tests/run_tidy_tests.py` 按实测刷新：`ON_PIN = (4853, 11984, 199310)`、
  `GOAL = 11984`、15 单元 `CHANGED` 表（off/on 三元组与 ON 文本 sha256，
  新增 `stm32f4xx_hal.c` 与 `system_stm32f4xx.c`）、`SHAPE`（追加 R16
  扩展与 R25 的 `UBFX`/`LDR .Llit_ps_*`/`ADD`/`.arkdata`/`MOVW`/`MOVT`
  计数）、文档头；断言逻辑未改。全部检查通过（含裁剪构建 95 TU `-O2`
  等于 OFF pin 4,923 / 12,192 / 200,519）。
- 负夹具（两臂 tidy 关/开，逐项检查 `-S` 文本与代码字节一致、函数块
  不变、unicorn 返回值 / 512 B 快照 / sp 一致）：
  - `NEG_FIXTURE` 内嵌 `r25_far`（池字与两处绝对地址 stub 的差
    4,100 / 4,104 > 4,095，拒绝）；以及 6 个 naked 内联汇编 R16 否定
    函数：`r16_asm_tlive`（`MOV` 后 `rT` 仍活）、`r16_asm_mreadt` /
    `r16_asm_mreadx`（中间指令读 `rT` / `rX`）、`r16_asm_mwritet`
    （中间指令写 `rT`）、`r16_asm_mbranch`（中间有分支）、
    `r16_asm_far`（5 条中间指令，超 3 条上限）。正对照
    `r16_asm_pos` 被折叠，证明否定函数是由各自守卫拒绝。
  - `NEG_EXTRA_FIXTURES`：`neg_r25_nopool`（无 `.arkdataw` 池字）、
    `neg_r25_off`（`LDR` 偏移约 1,600 B > 1020）、`neg_r25_shape`
    （地址对用高寄存器 `r8`；`MOVW`/`MOVT` 不连续）。

### 5.4 局部回归（未跑全量 `make test`）

- `tests/run_tidy_tests.py` → rc=0，all checks passed。
- `tests/run_o2preset_tests.py` → rc=0，all checks passed；其中第 7 步
  把 95 个 ON / OFF 对象加 AEABI 以 `--reloc-data` 链接成单一镜像成功
  （ON 23,928 B ≤ OFF 24,160 B），覆盖 R25 改写对象后续的类型 6/16
  数据重定位。
- `tests/run_opreset_tests.py` → rc=0，all checks passed。
- `tests/run_chainpred_tests.py` → rc=0，all checks passed（裁剪臂
  `CROP_PIN` 刷新为 4,994 / 12,288 / 214,008）。
- `tests/run_reload_tests.py` → rc=0，all checks passed（2 个既有 skip）。
- `tests/run_install_tests.py --arkcc ./arkcc.exe` → rc=0（含
  `--reloc-data` 链接与模拟器运行）。
- `tests/run_linkage_tests.py`（rc=0，1 个因缺外部 arm-none-eabi binutils
  的既有 skip）、`tests/run_partiallink_tests.py`（rc=0）、
  `tests/run_reloc_text_tests.py`（rc=0，all `--reloc-text` checks passed）。
- 刷新的 pin：`run_o2preset_tests.py`（ON 4,853/11,984/199,310；
  OFF 4,960/12,216/204,852；O2nofold 5,602/14,228/225,226；
  noinline1 4,896/12,072/203,061；nodeadload 4,880/12,052/200,377；
  noreload 4,890/12,064/200,034；CHANGED 表 flash 与 rcc 两行；
  O2noall 不变）；`run_opreset_tests.py`（O2/O3 4,853/11,984/199,310；
  O2nofold 5,602/14,228/225,226；O1all 5,037/12,456/208,211；
  O0/O1/O2noall 不变）；`run_chainpred_tests.py`（仅 CROP_PIN）。
  均只改 pin 与注释，未改断言逻辑。

---

## 6. 判据修订与偏差说明

均为实测与 §2/§3 期望的差异或实现细节澄清，按 §3.6 如实记录，不回头
修改冻结期望值：

1. **R25 指令数不变（预期 −1 指令/处，实测 0）**：§2.6 把 `system` 与
   `hal` 记为各 −1 指令，但改写是 `MOVW`+`MOVT`（2 条）→ `LDR`+`ADD`
   （仍 2 条），指令数不变；代码字节各仍 −4 B（8 B → 6 B，且 `pad`
   2 → 0）。合计指令 +2（预期 4,851，实测 4,853）。
2. **`flash` 对齐吸收（预期 −4 B，实测 0 B）**：`flash` 删 1 条 2 B
   的 `MOV` 后，原 `pad = 0`、新 `pad = 2`，代码字节 816 → 816
   （指令 331 → 330）。合计代码 +4 B（预期 11,980，实测 11,984）。
   总代码仍严格小于 12,004 B 且满足硬目标上限 11,984 B。
3. **`saved` 数字**：§3.4 写 `saved（212 B）`；实测 OFF 与 ON 之差为
   **208 B**（S224 为 188 B，本批净省 20 B）。测试 pin 按实测 208 刷新。
4. **`rcc_ex` 命中形态**：§2.3 记为 `UBFX r3,r3,#28,#3 ; MOV r1,r3`；
   真实 `-O2` 在该处为 pre-R23 形态 `UBFX r3,r3,#28,#3 ;
   AND r1,r3,#7`（`AND` 低 3 位全 1，即纯拷贝）。实现同时接受
   `MOV rX,rT` 与满足低 `w` 位全 1 的 `AND rX,rT,#imm`，改写结果与
   §2.3 相同：`UBFX r1,r3,#28,#3`。
5. **中间被删项**：允许中间位置存在已被更早 R16/R17 折叠删除的项
   （`del[k]`），条件是这些项的读/写掩码两两不相交，且不与当前
   `rT`/`rX` 及生产者/消费者相交；这是对 §2.3「中间指令为普通数据/
   访存指令」的放宽（被删项已无独立代码），用于 `rcc` 相邻折叠共享
   中间项的场景；不满足时保守跳过。
6. **生产者行标签**：§2.3 要求生产者行也做标签检查；实现沿用基线
   R16 的做法，不要求生产者行标签无引用（例如 `hal.c` 的
   `.Ltailfold_1` 是跳入点，改写后入口语义仍成立），消费者行与中间行
   仍要求标签无引用。负夹具的 6 个 `r16_asm_*` 覆盖实际生效的守卫。
7. **中间距离表述**：§2.3 写「隔 1–4 条普通指令（…最多 3 条中间
   指令）」，两句不一致；实现与 §3.1 一致：`MOV` 在生产者的后第 1 至
   第 4 条指令位置，中间最多 3 条指令（含 0 条）。
8. **负夹具可达性**：R25 的四类否定形状无法用单一 C 夹具同时构造，
   除内嵌 `NEG_FIXTURE` 的 `r25_far`（`diff > 4095`）外，另设
   `NEG_EXTRA_FIXTURES` 三个独立小夹具（无池字、`LDR` 偏移超限、非低
   寄存器/不连续对）；R16 否定形状用 naked 内联汇编精确合成，避免被
   后端提前删死指令或被 R24 等其它规则改写，并配正对照
   `r16_asm_pos`。
9. **链接器路径实测**：§2.4 的同一数据增量论证由 `run_o2preset_tests.py`
   第 7 步（95 TU ON/OFF 对象 + AEABI 以 `--reloc-data` 链接成单一
   镜像，ON 23,928 B ≤ OFF 24,160 B）与 `run_install_tests.py`
   （`--reloc-data` 链接 + 模拟器运行）覆盖，均通过，未出现
   `patched == 0` 类重定位失败。

§2 其余负结论与 §3 其它判据（不新增旗标、off-is-off OFF pin 不变、
无规则外改写、不删文件、逐文件 add、不暴露本机路径）均满足。

---

## 7. 未做与限制

1. **未跑全量 `make test`**（按约定须另行请示）；本批只跑了 §5.4 列出
   的局部门禁与链接/重定位回归。
2. **适用范围**：所有读数只对这 95 个 TU、这组 `-I`/宏、`-target arm
   -O2/-O3 -mcpu Cortex-M4 --reloc-data` 与当前 codegen 成立；
   `-O1`、其它 MCU/架构（RV32 等）与裁剪构建组合未逐一重测。
3. **R25 覆盖范围**：只匹配无 `.cfi` 函数内、`MOVW`/`MOVT` 之间只有
   空行/`.loc`/`.file` 的 `.arkdata` 地址对，只使用向前扫描到的
   `.arkdataw` 类型 16 池字；函数内同类地址对、`.arkdatasymw` 与
   偏移超 1020 / 非 4 对齐情形保守跳过。
4. **R16 扩展的保守边界**：含 `IT` 的函数仍只跑 R2/R6b，不进入 R16；
   中间项与 `MOV` 的合法性按基本块与寄存器读/写掩码保守判断，不做
   内存别名分析；`rT` 在消费者之后 dead 由局部活跃性判定。
5. **距离目标**：实测 11,984 B 恰好等于硬目标上限，比 §1 的 11,980 B
   预期多 4 B（§6 第 1、2 条）；相对 GCC 13.2.1 少 236 B（0.9807×）。
6. **未改既有语义缺陷、未删任何文件**；`arkcc.exe` 构建产物按惯例不
   提交；既有未提交 WIP 保持原样。
