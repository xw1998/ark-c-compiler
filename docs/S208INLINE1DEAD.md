# S208：单调用 static 内联直接存参与文本层死加载/死定义消除（`-fopt-inline1`、`-fopt-deadload`）

**状态**：§2 判据在实现前冻结，读数后不改；§5/§6 待实现后回填。本批新增两个
默认关、可按名裁剪的旗标，目标是把 95 TU 代码字节压到 **GCC ARM Thumb-2 `-O2`
同口径（12,524 B）或以下**，同时保持低于 armcc `-O2`（13,920 B）。

## 1. 目标

用户指示：「继续优化 arkcc，争取 gcc 和 armcc 都能打过」。

S207 ON 链（79 个 `-fopt-*`：`run_chainfold_tests.py::BASE` 33 个 +
`run_trimfold_tests.py::BASE_ARGS` 45 个 + `-fopt-trimfold`）在 95 TU 语料上实测
**5,167 指令 / 12,748 代码字节 / 228,080 文本字符**（S206 的 5 处缺陷修复后
读数）；同语料 GCC ARM Thumb-2 `-O2` 的 `.text*` 合计 **12,524 B**（差 224 B），
armcc `-O2` 基线 13,920 B（已低 1,172 B）。本批不动既有判据与 pin，只加两个
新通道：

1. `-fopt-inline1`：单调用 static 函数内联 + 参数直接存到 callee 参数槽
   （IR 层，`opt_inline` 内）；
2. `-fopt-deadload`：文本层死加载/死定义消除（目的寄存器或 flags 在指令后
   不活跃的纯指令整行删除）。

两个旗标默认关、不纳入 `-O2` 预设与 `-fopt-all`（77 旗标预设保持原样），
不改变任何既有 `-O` 档位 pin。

### 1.0 动机（实现前测量）

- **基线差**：12,748 − 12,524 = **224 B**（0.95 个指令/字节口径的约 1.8%）。
- **已排除的通道**（全部基于 S207 ON 95 TU 实测，不加规则）：
  - 池常量冗余加载：块内同寄存器重复池加载 0 条；跨块 CFG 数据流
    same-reg 0 条、other-reg 3 条（需改寄存器分配，收益 <6 B）→ 否决；
  - 常见 peephole：`B` 跳下一条 0、`MOV rX, rX` 0、块内重复 `LDR` 3、
    `MOV`+`MOV` 6 → 已被既有 79 旗标清完；
  - 旗标消融：13 个旗标逐个 `-fno-` 均为正 delta（coalesce +520、addr +568、
    branch +1522、cbranch +528、cbz +32、constcache +0、copyprop +12、
    deadpush +16、imm +532、live +666、peep +464、prop +8、slotreg +0），
    无负收益旗标可删；
  - 指令直方图（ark 5,167 vs GCC 4,434）：mov 690/208、ldr 1205/953、
    b 336/145、bne 153/46、sub 108/19、bls 59/13、cbz 69/24、push 85/51、
    bl 161/130——差距集中在调用/内联（bl、push/pop、mov、ldr）而非编码宽度。
- **新通道 A：单调用 static 内联（`-fopt-inline1`）**。既有 `opt_inline` 只按
  指令数阈值（默认 12）内联；语料里有一批「只被调用一次、不被取地址」的
  static 函数被阈值挡在外面。单调用内联后原函数体可由 `ir_drop_unused_static`
  丢弃，调用点不再需要 `BL`、参数搬运与 prologue/epilogue。原型（阈值 32，
  见 §3）实测 95 TU 从 12,748 B 降到 **12,644 B（−104 B）**，指令
  5,167 → 5,116（−51），文本 228,080 → 224,226。
- **新通道 B：文本层死加载/死定义消除（`-fopt-deadload`）**。S207 ON 95 TU
  文本上按精确活跃静态扫描，存在 43 条死池加载（`LDR rX, .Llit_*`，86 B）+
  7 条死栈加载（`LDR rX, [sp, #off]`，14 B）= **50 条 ≈ 100 B**，另有一批
  目的寄存器在指令后不活跃、flags 也死的 `MOV/MOVW/ADR/ALU` 类纯指令。这些
  指令在既有 pass 后仍残留（多为跨基本块的数据流死角），删除不影响语义。

### 1.1 公共分析模型

- **函数边界 / 语法项 / 寄存器读写模型 / CFG 与活跃 / 实际编码宽度**：沿用
  S200/S201/S202 §1.1 的模型（`TlfItem`/`TlfFn`/`tlf_parse_fn`/`tlf_analyze`：
  `.cfi_startproc`/`.cfi_endproc` 划函数、标签映射、读写/标志/控制流类型、
  后继表、精确寄存器与 flags 活跃 `li/lo/fli/flo`、`df_layout_text` 给出的
  实际编码宽度 `sz`）。含 `IT` 的函数整体不改；未知助记符或解析失败函数保守
  放弃。
- **删指令判定**（单条指令 `x` 可删，须全部成立）：
  1. `x` 是纯指令（`kind == 0`，不改控制流），不写内存、不写 `sp`/`pc`/`lr`；
  2. `x` 的白名单助记符属于 §1.2 三类；
  3. `W(x)` 非空且 `(W(x) & lo[i]) == 0`（`x` 写的每个寄存器在 live-out 不活跃）；
  4. `x.wf` 为真时 `flo[i] == 0`（flags 在 `x` 之后不活跃）；
  5. `x` 行不是任何标签的目标（`fn->labs` 中无 `idx == i`）；
  6. 所在函数解析成功、无 `IT`、无跨函数共享尾（`tf_fn_has_ext_branch` /
     `tf_lab_cross_referred` 守卫沿用 S202）。
- **改写**：命中行清空（与 S202 删指令的表示一致：空行，由 `df_layout_text`/
  汇编器重新布局）；标签、`.loc` 行、池字行、未命中行逐字节保留。
- **单轮、不迭代**：删一条指令后不重新计算活跃，避免放大误删面；实测以
  最终代码字节为准。

### 1.2 规则（固定相序）

1. **`-fopt-inline1`（IR 层，`opt_inline` 内；位于既有候选标记之后、展开
   之前）**：
   - 候选条件：`f->is_static`、非 `is_used`/`is_unused`/`is_weak`、
     `alias_target == 0`、非递归自调用（IR_CALL 出现在自己 body）、IR_CALL
     引用恰 1 处、IR_PUSH_FUNC 引用 0 处、`inst_count <= 32`、且不在既有
     `can_inline` 集合；
   - 展开：沿用既有内联路径；参数 STORE 直接写入 callee 参数槽
     `L1 + poff[j]`（先扫 body 的 IR_GETARG 建 arg→off 映射，不唯一或缺失时
     回退既有「临时槽 + GETARG 拷贝」路径）；`IR_GETARG` 改为 `IR_NOP`；
     `IR_RETURN` → `IR_JMP(end_label)`；标签偏移 `+caller->label_count`；
   - 门控：`g_config.enable_opt_inline1`；内联管线本身仍由 `-O2` /
     `--autoinline` 打开（单独 `-fopt-inline1` 不隐式打开内联管线，无害）。
2. **`-fopt-deadload`（文本层，`ark_deadload_text`，在 `ark_trimfold_text`
   之后调用）**：对每个满足 §1.1 条件的函数单轮扫描，按 §1.1 判定清空命中行。
   第一版白名单（保守）：
   - **A 类（池加载）**：`LDR rX, .L...`（`ops.n == 2`，源操作数以 `.L` 开头且
     非 `[`，即 `.Llit_*` 池字加载）；
   - **B 类（栈加载）**：`LDR rX, [sp]` 或 `LDR rX, [sp, #off]`；
   - **C 类（纯寄存器写）**：`MOV/MOVS/MOVW/MOVT/MVN/MVNS/ADR/ADD/ADDS/SUB/
     SUBS/AND/ANDS/ORR/ORRS/BIC/BICS/EOR/EORS/LSL/LSLS/LSR/LSRS/ASR/ASRS/
     MUL/MULS/RSB/RSBS/NEG/NEGS/UXTB/UXTH/SXTB/SXTH/CLZ/REV/REV16/REVSH/
     UBFX/SBFX`（目的寄存器为 `W` 中唯一寄存器且非 `sp`/`pc`）。
   - **不删**：`LDR rX, [rB, #off]`（可能 volatile/MMIO，读有副作用风险）、
     `STR/PUSH/POP/LDM/STM`、`BL/BX`、条件指令、`IT` 块内指令、写
     `sp`/`pc`/`lr` 的指令、标签目标行。

**安全边界**：函数集合不变；既有标签集合不变（本批不新增标签）；不删除任何
标签/伪指令/函数/池字；未命中行逐字节保留；IT 函数跳过；未知助记符/解析失败
函数跳过；所有删除以精确活跃（寄存器或 flags 死亡）与标签目标检查为据。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU（`run_chainfold_tests.py::corpus_units()`）；**OFF 臂** =
S207 ON 完整旗标链（`BASE` 33 个 + `BASE_ARGS` 45 个 + `-fopt-trimfold`，共
79 个），冻结 pin **5,167 指令 / 12,748 代码字节 / 228,080 文本字符**；
**ON 臂** = OFF 臂 + `-fopt-inline1` + `-fopt-deadload`。主口径为 `-c` 功能
对象 `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len` 求和。

1. **门槛与定位**：ON 95 TU 总代码字节 **≤ 12,524 B**（GCC ARM Thumb-2 `-O2`
   同语料 `.text*` 合计），且低于 armcc 13,920 B；**任何单元代码字节不得
   增长**；ON 指令数不得多于 OFF（≤5,167）；**函数集合不变**；**既有标签
   集合不变**。预注册预期 ON ≈ **12,51x–12,54x B**（inline1 原型实测
   −104 B → 12,644；deadload 静态估算 −100~−130 B → 约 12,514–12,544）。
   若实测未达 12,524 B，按既有先例如实记录、**不放松判据**，两旗标以
   opt-in、默认关交付。
2. **OFF IS OFF**：不带两旗标与带 `-fno-opt-inline1 -fno-opt-deadload` 的
   95 单元 `-c` 代码字节与 `-S` 文本逐单元逐字节相同，且与 OFF 臂 pin
   （5,167 / 12,748 / 228,080）逐单元逐字节相同。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.2 两类改写：inline1 的
   调用点内联展开（调用点消失、callee body 复制、参数直接存 callee 槽、原
   未被引用的 static 函数体被丢弃）；deadload 的 §1.1 白名单死指令行清空。
   不得删除/改名任何既有标签、指示符或函数；未命中行逐字节保留。
4. **语义**：可执行夹具（Unicorn 运行镜像，两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - inline1 正例：单调用 static 函数（0 参、1 参、多参、含返回）内联后结果
     一致；负例：两处调用、取地址（IR_PUSH_FUNC）、递归、超阈值不内联；
   - deadload 正例：死池加载、死栈加载、死 `MOV`/ALU 写（flags 死）删除后
     结果一致；负例：寄存器后续活跃、flags 后续活跃、指令是标签目标、写内存
     指令（`STR`/`LDR [rB]`）不删。
5. **裁剪**：`-DARKCC_FEATURE_OPT_INLINE1=0` 时 `-fopt-inline1` 按名拒绝
   （`C3900U`），`-fno-opt-inline1` 仍接受；`-DARKCC_FEATURE_OPT_DEADLOAD=0`
   时 `-fopt-deadload` 同理；裁剪构建不带旗标产物与全量构建的 `-S`/`-c`
   逐字节一致。
6. **回归与门禁**：不放松任何既有测试 pin；新增 `tests/run_inline1_tests.py`
   与 `tests/run_deadload_tests.py`（覆盖 §2 各项），`Makefile` 新增
   `test-inline1` / `test-deadload` 并入 `test` 列表；`-O2`/`-O1`/`-O0` 与
   `-fopt-all` 的既有 pin 不变（两旗标不纳入预设）。
7. **构建**：宿主构建 0 新增警告（警告总数保持基线 103）。

## 3. 实现前量化

### 3.1 inline1 阈值扫描（原型实测，95 TU 总代码字节）

| `ARK_INLINE1_MAX`（原型环境变量） | 0/12 | 16 | 24 | **32** | 48 | 400 |
|---|---:|---:|---:|---:|---:|---:|
| 代码字节 | 12,748 | 12,720 | 12,660 | **12,644** | 12,704 | 12,720 |

阈值 33–48 区间有害（`stm32f4xx_hal_cortex.c` 内联 `__NVIC_GetPendingIRQ`/
`GetActive`/`GetPriority` 等小访问器后，内联体比独立函数多 prologue/帧/
参数槽重载，+52 B）→ 正式阈值取 **32**。阈值 32 逐单元变化（OFF → ON）：

| 单元 | OFF | ON | 变化 |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 812 | 800 | −12 |
| `stm32f4xx_hal_flash_ex.c` | 996 | 936 | −60 |
| `stm32f4xx_ll_utils.c` | 724 | 692 | −32 |
| 其余 92 单元 | — | — | 0 |
| **合计** | **12,748** | **12,644** | **−104** |

### 3.2 deadload 静态扫描（S207 ON 95 TU 文本，未改旗标）

| 类别 | 命中 | 估算净省 |
|---|---:|---:|
| A 类池加载 `LDR rX, .Llit_*` | 43 条 | 86 B |
| B 类栈加载 `LDR rX, [sp, #off]` | 7 条 | 14 B |
| C 类纯寄存器写（flags 死） | 若干 | 预计 0~30 B |
| **合计** | ≥50 条 | **100~130 B** |

逐单元（A+B）：`stm32f4xx_hal.c` 6、`cortex.c` 1、`dma_ex.c` 21+4、
`exti.c` 1、`flash.c` 1、`flash_ex.c` 0+1、`gpio.c` 0+1、`pwr.c` 2、
`pwr_ex.c` 5、`rcc.c` 4+1、`ll_utils.c` 2。C 类按 §1.1 精确活跃与 flags
死亡判定实现后实测；删指令后分支松弛可能再省或回吐 2 B，以 §5 实测为准。

### 3.3 组合预期

12,748 − 104（inline1）− 100~130（deadload）= **12,514–12,544 B**；12,524 B
门槛落在区间内，预注册预期 **勉强达标或差 ≤20 B**，按 §2.1 如实回填。

## 4. 实现方案

- **`src/opt.c`**：`opt_inline` 内新增 inline1 候选标记与直接存参（阈值常量
  32，删除原型的环境变量/`<stdlib.h>` 调试代码）；仅当
  `g_config.enable_opt_inline1` 时启用；未启用时 `opt_inline` 逐字节保持
  原行为（OFF IS OFF）。
- **`src/backend/arm/backend_arm.c`**：新增 `#if ARKCC_FEATURE_OPT_DEADLOAD`
  段（置于 `#if ARKCC_FEATURE_OPT_TRIMFOLD` 块之后、`#endif /*
  ARKCC_FEATURE_OPT_SLIMARM */` 之前，复用 `TlfCtx`/`TlfFn`/`tlf_parse_fn`/
  `tlf_analyze`/`df_layout_text`/`tf_fn_has_ext_branch`/
  `tf_lab_cross_referred`），实现 `ark_deadload_text(AsmBuffer *b)`；在
  `codegen_arm` 文本链末尾、`ark_trimfold_text` 之后单点调用
  （`g_config.enable_opt_deadload && buf.len > 0`）；前向声明同 S202。
- **配置接线（照 S201/S202 范本）**：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_INLINE1` 与 `ARKCC_FEATURE_OPT_DEADLOAD`（在
  `ARKCC_PROFILE_STM32_MIN` 或 `!ARKCC_FEATURE_SSA_EMIT` 或
  `!ARKCC_FEATURE_OPT_DEEPFOLD` 或 `!ARKCC_FEATURE_OPT_SLIMARM` 或
  `!ARKCC_FEATURE_OPT_TAILFOLD` 或 `!ARKCC_FEATURE_OPT_LASTFOLD` 或
  `!ARKCC_FEATURE_OPT_TRIMFOLD` 时为 0，其余为 1）；`include/config.h` 新增
  `enable_opt_inline1`、`enable_opt_deadload`（默认 0）；`src/config.c`
  默认关、解析 `-fopt-inline1`/`-fno-opt-inline1`/`inline1` 与
  `-fopt-deadload`/`-fno-opt-deadload`/`deadload`、日志打印；`src/main.c`
  裁剪时按名拒绝并报 `C3900U`，`-fno-opt-*` 仍接受；`Makefile` 新增
  `test-inline1`、`test-deadload` 并入 `test`。
- **测试**：`tests/run_inline1_tests.py`、`tests/run_deadload_tests.py`
  （仿 `run_trimfold_tests.py`：OFF IS OFF、ON 总 pin、门槛如实断言、逐单元
  pin 与无增长、函数/标签集合不变、行级形态分类、正负例可执行夹具、裁剪
  `C3900U` 与无旗标一致）。
- 汇编器侧：本批无汇编器改动。

## 5. 实测结果（实现后回填，不改 §2 判据）

待实现后回填。

## 6. 门禁与回归（实现后回填）

待实现后回填。

## 7. 收尾总结（实现后回填）

待实现后回填。
