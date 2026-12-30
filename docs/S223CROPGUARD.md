# S223：裁剪构建条件编译守卫修复（7 个门禁子检查）

[English](S223CROPGUARD.en.md) | 中文

**状态**：本批是**裁剪构建缺陷修复批**（2026-12-30，HEAD `01baa11` + 当前
工作区未提交 WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在
WIP `include/compiler.h` 里的 `opts->preinclude` 字段）。承接上一轮同源
工具链全量 `make test`（145/145 PASS），其中 7 个测试的裁剪构建子检查因
`-DARKCC_FEATURE_OPT_*=0` 裁剪版编译/链接失败而被 skip。§3 的冻结判据在
**改动任何源码之前**写死并先单独提交、推送；§5 / §6 / §7 在实现与局部验证
后回填。不跑全量 `make test`（须另行请示），不删除任何文件，不改断言逻辑。

---

## 0. 口径（测量前写死）

1. **对象测试**：`test-addrkeep`、`test-copyprop`、`test-lastfold`、
   `test-o2preset`、`test-opreset`、`test-reload`、`test-trimfold`
   （脚本 `tests/run_*_tests.py`）。
2. **裁剪构建方式**：各脚本共享 `build_arkcc(where, defines, name)`，命令为
   `$CC -Wall -O2 -std=c99 -Wno-unused-parameter -Wno-unused-but-set-variable
   -Wno-unused-variable -Wno-unused-function -I include <defines> <sources> -o <exe>`；
   `CC` 取环境变量，局部验证沿用上一轮同源原生 32 位 mingw gcc（工具链
   版本 16.2.0）与临时包装器（仅用于中文输出路径与 cc1 查找，不落仓库）。
3. **8 组裁剪宏组合**（写判据前逐组只读诊断确认）：
   - `ADDRKEEP=0`
   - `COPYPROP=0`
   - `LASTFOLD=0`
   - `TRIMFOLD=0`
   - `BOOLBR=0 + TRIMFOLD=0`
   - `RELOAD=0`
   - `INLINE1=0 + DEADLOAD=0 + RELOAD=0`
   - `INLINE1=0`（对照，当前即可构建）
4. **默认构建基线**：S222 后 95 TU `-O2` ON 臂 4,873 指令 / 12,048 代码字节 /
   199,597 文本字节；OFF 臂（`-fno-opt-tidy`）4,923 / 12,192 / 200,519；
   由 `tests/run_tidy_tests.py` 的 pin 承载。
5. **结论边界**：所有结论只对这 8 组宏组合、当前工具链与当前 codegen 成立；
   改变宏集合或后端版本须重测。

---

## 1. 目标（用户指示）

> 「把那 7 个因裁剪构建缺陷被 skip 的子检查修掉，先冻判据文档推 gitee 再实现」

**硬目标**：8 组裁剪配置全部编译并链接成功（0 error、0 新增 warning）；
7 个测试的裁剪构建子检查不再 skip 且全部断言通过；断言逻辑与夹具期望值
不改；默认（全部特性开启）构建的产物与行为不变。

---

## 2. 只读调研（写判据前已确认的事实）

### 2.1 7 个测试的当前状态与 skip 计数

| 测试 | 裁剪宏组合 | 当前结果 | 修复前 skip | 其中裁剪子检查 |
| --- | --- | --- | ---: | --- |
| `test-addrkeep` | `ADDRKEEP=0` | PASS | 1 | `crop` |
| `test-copyprop` | `COPYPROP=0` | PASS | 1 | `a cropped build refuses -fopt-copyprop` |
| `test-lastfold` | `LASTFOLD=0` | PASS | 4 | `a build without the feature refuses the switch by name` |
| `test-o2preset` | `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | PASS | 1 | `a build without the three passes keeps -O2 at the 79-flag mask` |
| `test-opreset` | `BOOLBR=0 + TRIMFOLD=0` | PASS | 1 | `a build without boolbr/trimfold keeps the preset clamped` |
| `test-reload` | `RELOAD=0` | PASS | 3 | `a build without the feature refuses the switch by name` |
| `test-trimfold` | `TRIMFOLD=0` | PASS | 4 | `a build without the feature refuses the switch by name` |

说明：`test-lastfold` / `test-reload` / `test-trimfold` 的其余 skip 是既有的
“结构性不可达负夹具”（自然 C 无法在当前流水线构造出对应形状），与裁剪构建
无关，修复后应保持原样；`test-o2preset` 的另一裁剪配置 `INLINE1=0`（crop1）
当前即可构建并已通过，作为对照不得回退。

### 2.2 8 组裁剪配置的失败形态（逐组诊断）

| 宏组合 | 失败形态 | 缺失符号 / 报错 |
| --- | --- | --- |
| `ADDRKEEP=0` | 编译错误 ×1 | `implicit declaration of function 'rme_ak_first'` |
| `COPYPROP=0` | 链接错误 ×2 | `undefined reference to 'cp_writes'`（两处引用） |
| `LASTFOLD=0` | 编译错误 ×7 | `rl_regnum`、`tf_line_ok`、`tf_fmt`、`rl_rw`、`rl_parse_mem`、`rl_mn_in`、`ark_brnext_sweep_text` 隐式声明 |
| `TRIMFOLD=0` | 编译错误 ×7 | 同上（`LASTFOLD` 未关，`TRIMFOLD=0` 仍使 `RELOAD` 回落为 0） |
| `BOOLBR=0 + TRIMFOLD=0` | 编译错误 ×7 | 同上 |
| `RELOAD=0` | 编译错误 ×5 | `rl_regnum`、`rl_rw`、`rl_parse_mem`、`rl_mn_in`、`ark_brnext_sweep_text` 隐式声明 |
| `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | 编译错误 ×5 | 同上 |
| `INLINE1=0` | 无错误 | 对照，构建成功 |

### 2.3 根因归类（三类条件编译守卫缺陷）

1. **GVN 调用 ADDRKEEP 块的辅助函数**：`rme_ak_first`（判断定义 a 是否在
   所有路径先于定义 b）定义在 `#if ARKCC_FEATURE_OPT_ADDRKEEP` 块内，但
   `#if ARKCC_FEATURE_OPT_GVN` 的 GVN 在两处调用它（重复定义合并与重复
   load 合并的支配判断）。`ADDRKEEP=0`、`GVN=1` 时无声明。
2. **NEED_LV 公共读取判断调用 COPYPROP 块的 `cp_writes`**：`cp_writes`
   定义在 `#if ARKCC_FEATURE_OPT_COPYPROP`（规则区）内，但有前向声明；
   `cp_reads`（`#if ARKCC_NEED_LV`）与 KEEP 块（`NEED_LV` 且 `KEEP`）都引用
   它。`COPYPROP=0` 且 `NEED_LV=1` 时链接失败。
3. **TIDY 依赖 TRIMFOLD / RELOAD 块的辅助函数**：`ark_tidy_text` 在
   `#if ARKCC_FEATURE_OPT_TIDY` 下调用
   - TRIMFOLD 块内的 `tf_line_ok`、`tf_fmt`（行是否未被编辑且规范形式匹配、
     格式化汇编行）；
   - RELOAD 块内的 `rl_regnum`、`rl_parse_mem`、`rl_mn_in`、`rl_rw`、
     `ark_brnext_sweep_text`；其中 `rl_rw` 还传递依赖 RELOAD 块内的
     `rl_is_unary`、`rl_is_alu`，`rl_parse_mem` 依赖 `rl_regnum`。
   而 `ARKCC_FEATURE_OPT_TIDY` 的默认依赖只含
   `DEEPFOLD/SLIMARM/TAILFOLD/POOLSHARE`，不含 `TRIMFOLD/RELOAD`；
   `LASTFOLD=0` 或 `TRIMFOLD=0` 会使 `TRIMFOLD`、`RELOAD` 默认回落为 0，
   `RELOAD=0` 直接使 `RELOAD=0`，而 `TIDY` 仍为 1，于是出现 5 或 7 个
   隐式声明。

### 2.4 约束推论（决定修法边界）

- **不能**通过“让 TIDY 默认依赖 TRIMFOLD/RELOAD”来消除错误：那会在
  `TRIMFOLD=0` 或 `RELOAD=0` 时把 `TIDY` 也置 0，改变裁剪版 `-O2` 的旗标
  掩码，与 `test-opreset`（须保留 77 个旗标）和 `test-o2preset`（须保留
  79 个旗标）的冻结期望冲突。
- **不能**简单把整段 TRIMFOLD / RELOAD 块的守卫扩成 `|| TIDY`：那样裁剪
  掉 TRIMFOLD/RELOAD 时其整段 pass 仍被编译进产物，裁剪语义被削弱，且
  在未加 `-Wno-unused-function` 的构建下可能产生未使用函数警告。
- 应采用**最小共享辅助函数**方案：只把被跨特性复用的辅助函数移出专属块
  或扩其守卫到 `A || B`，各 pass 主体仍严格留在原专属宏下。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **改动范围**：只改 `src/backend/arm/backend_arm.c` 的条件编译守卫与函数
   位置（以及 `docs/S223CROPGUARD*.md`）；不改 `tests/` 任何文件、不改
   `include/arkcc_config.h` 的默认值、不改旗标表/预设/`Makefile`/`main`。
   不改写任何函数体语义；不硬编码函数名特判或偏移；不修既有语义缺陷。
2. **三类缺陷的修复形状**：
   - `rme_ak_first`：其定义在 `ARKCC_FEATURE_OPT_ADDRKEEP || ARKCC_FEATURE_OPT_GVN`
     时均可见，函数体逐字不变；`rme_addrkeep` 等 ADDRKEEP 专属内容仍仅在
     `ARKCC_FEATURE_OPT_ADDRKEEP` 下。
   - `cp_writes`：定义移出 `#if ARKCC_FEATURE_OPT_COPYPROP`、仍处于
     `#if ARKCC_NEED_LV` 内，函数体逐字不变；`cp_is_boundary`、`cp_op_ok`、
     `cp_pass` 等 COPYPROP 专属规则仍仅在 `ARKCC_FEATURE_OPT_COPYPROP` 下。
   - TIDY 共享辅助函数：`tf_line_ok`、`tf_fmt` 在
     `ARKCC_FEATURE_OPT_TRIMFOLD || ARKCC_FEATURE_OPT_TIDY` 下可见；
     `rl_regnum`、`rl_parse_mem`、`rl_mn_in`、`rl_is_unary`、`rl_is_alu`、
     `rl_rw`、`ark_brnext_sweep_text` 在
     `ARKCC_FEATURE_OPT_RELOAD || ARKCC_FEATURE_OPT_TIDY` 下可见；函数体
     逐字不变。其余 TRIMFOLD/RELOAD 专属代码（含 `ark_trimfold_text`、
     `ark_reload_text`、`rl_is_pure_nf` 与 reload 数据流实现）仍严格处于
     原专属宏下。
   - 允许在不违反上述“专属 pass 主体不被带进裁剪产物、共享辅助函数不缺失”
     的前提下微调守卫边界，但**不得**改变 `arkcc_config.h` 的特性默认值与
     依赖关系。
3. **构建判据**：§2.2 全部 8 组宏组合以 §0.2 命令编译并链接 exit 0，
   0 error；用 `-Wall`（不放宽到忽略未使用函数）诊断时相对 HEAD 不新增
   warning；默认全开配置的宿主构建不新增 warning。
4. **测试判据**：7 个脚本在 §0.2 同源环境重跑，全部 PASS，且：
   - 原本 skip 的裁剪子检查**确实执行并通过**，skip 计数等于：
     `test-addrkeep` 0、`test-copyprop` 0、`test-lastfold` 3、
     `test-o2preset` 0、`test-opreset` 0、`test-reload` 2、
     `test-trimfold` 3（后三个剩余项为 §2.1 所述结构性不可达负夹具）。
   - 各脚本原有断言全部保持：裁剪版按名拒绝 `-fopt-*`（`C3900U`）、接受
     `-fno-opt-*`、off 时 `.s`/`.o` 与完整构建 off 逐字节一致；`test-opreset`
     裁剪版 `-O2` 掩码为除 `boolbr`/`trimfold` 外的 77 个旗标；`test-o2preset`
     crop3 保持 79 旗标掩码与 95 TU 合计等于 `OFF_PIN`，crop1 保持 81 旗标
     与 `NOINLINE1_PIN`。
   - `tests/` 目录相对本批开始时不产生任何变更。
5. **默认行为不回归**：`tests/run_tidy_tests.py` 原样通过，ON/OFF pin
   （4,873/12,048/199,597 与 4,923/12,192/200,519）不变；默认全开配置下
   8 个目标测试的既有 pin 不变。
6. **局部验证边界**：本批只跑上述 7 个脚本与 `tests/run_tidy_tests.py`；
   全量 `make test` / `ci_gate` 须另行请示。同一目标连续 3 次失败即停止
   请示。
7. **工作区与交付**：既有未提交 WIP 文件保持原样（不提交、不回滚、不删除）；
   不删任何文件；不新建分支；逐文件 `git add`，不用 `git add -A`；只推
   `origin master`；文档 LF 换行、不暴露本机路径、不用 ASCII 图、中英文
   同步；讲方法并写明前提与失效条件，不写绝对化结论。

---

## 4. 实现计划

1. 按 §3.2 修改 `src/backend/arm/backend_arm.c` 的守卫边界与 `cp_writes`
   位置。
2. 用 8 组宏组合做只读诊断构建（先 `-fsyntax-only` 快检，再完整链接），
   确认 0 error；以 `-Wall` 检查 0 新增 warning。
3. 用同源工具链环境逐个运行 7 个测试，记录修复前后 skip 计数与结果、
   关键子检查输出。
4. 运行 `tests/run_tidy_tests.py` 确认默认 ON/OFF pin 不变。
5. 回填 §5/§6/§7，逐文件提交并推送 `origin master`；汇报改动、验证读数与
   剩余风险。

---

## 5. 实现记录与实测读数

### 5.1 改动清单

只改 `src/backend/arm/backend_arm.c`（相对 `01baa11` 为 +41 / −19 行），并回填中英文文档。未改 `tests/`、`include/arkcc_config.h`、旗标表、预设、`Makefile` 与 `main`；未删任何文件；未改写任何函数体语义。

| 辅助函数 | 守卫 / 位置调整 | 函数体 |
| --- | --- | --- |
| `rme_ak_first` | 移出 `#if ARKCC_FEATURE_OPT_ADDRKEEP` 块，单独用 `#if ARKCC_FEATURE_OPT_ADDRKEEP \|\| ARKCC_FEATURE_OPT_GVN` 包住；`rme_ak_wide`、`rme_addrkeep` 仍在 ADDRKEEP 块内 | 逐字未变 |
| `cp_writes` | 定义从 `#if ARKCC_FEATURE_OPT_COPYPROP` 规则块移到 `#if ARKCC_NEED_LV` 区内 `cp_dest_only` / `cp_reads` 之前，并删去原前向声明；COPYPROP 规则函数仍在 COPYPROP 块内 | 逐字未变 |
| `tf_line_ok`、`tf_fmt` | 守卫改为 `#if ARKCC_FEATURE_OPT_TRIMFOLD \|\| ARKCC_FEATURE_OPT_TIDY`；`tf_is_target`、`tf_item_regs` 等仍在 TRIMFOLD 块内 | 逐字未变 |
| `rl_regnum`、`rl_parse_mem`、`rl_mn_in`、`rl_is_unary`、`rl_is_alu` | 共享块守卫 `#if ARKCC_FEATURE_OPT_RELOAD \|\| ARKCC_FEATURE_OPT_TIDY`；`rl_is_pure_nf` 仍仅在 `ARKCC_FEATURE_OPT_RELOAD` 下 | 逐字未变 |
| `rl_rw`、`ark_brnext_sweep_text` | 各自共享块守卫 `#if ARKCC_FEATURE_OPT_RELOAD \|\| ARKCC_FEATURE_OPT_TIDY`；reload 数据流实现与 `ark_reload_text`、`ark_trimfold_text` 仍在原专属宏下 | 逐字未变 |

守卫 `#if` / `#endif` 全部平衡；`arkcc_config.h` 的特性默认值与依赖关系未改。

### 5.2 诊断构建

同源 32 位 mingw gcc 16.2.0，按 §0.2 的源文件集合与参数完整编译并链接；诊断时**未传**
`-Wno-unused-function`（比 §0.2 脚本命令更严），以确认共享辅助函数在裁剪配置下不产生未使用函数告警。

| 宏组合 | 退出码 | error | warning 总数 | 共享辅助函数未使用 / 隐式声明告警 |
| --- | ---: | ---: | ---: | ---: |
| `ADDRKEEP=0` | 0 | 0 | 118 | 0 |
| `COPYPROP=0` | 0 | 0 | 118 | 0 |
| `LASTFOLD=0` | 0 | 0 | 119 | 0 |
| `TRIMFOLD=0` | 0 | 0 | 119 | 0 |
| `BOOLBR=0 + TRIMFOLD=0` | 0 | 0 | 119 | 0 |
| `RELOAD=0` | 0 | 0 | 119 | 0 |
| `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | 0 | 0 | 119 | 0 |
| `INLINE1=0`（对照） | 0 | 0 | 119 | 0 |
| 默认（全开） | 0 | 0 | 119 | 0 |

118 / 119 条为既有代码告警。默认全开构建 `arkcc.exe` 重建后 103 条 warning，与 S222 §5.2 记录的基线一致（0 新增）。

### 5.3 测试结果与 skip 计数

按 §0.2 同源工具链环境逐脚本运行 `tests/run_*_tests.py ./arkcc.exe`。

| 测试 | 裁剪宏 | 修复前 skip | 修复后 skip | 结果 | 原 skip 子检查实测 |
| --- | --- | ---: | ---: | --- | --- |
| `test-addrkeep` | `ADDRKEEP=0` | 1 | 0 | PASS | 裁剪版按名拒绝 `-fopt-addrkeep`；off 文本与完整构建逐字节一致（1506/1506 bytes） |
| `test-copyprop` | `COPYPROP=0` | 1 | 0 | PASS | 裁剪版按名拒绝 `-fopt-copyprop`（rc=1）；不带该旗标时编译通过（rc=0） |
| `test-lastfold` | `LASTFOLD=0` | 4 | 3 | PASS | 裁剪版按名拒绝 `-fopt-lastfold`、接受 `-fno-opt-lastfold`、off 时 `.s` / `.o` 与完整构建一致 |
| `test-o2preset` | `INLINE1=0 + DEADLOAD=0 + RELOAD=0` | 1 | 0 | PASS | crop3 `-O2` 保留 79 旗标掩码，95 TU 等于 OFF pin（4,980 / 12,276 / 205,139）；crop1 保留 81 旗标，等于 noinline1 pin（4,916 / 12,132 / 203,348） |
| `test-opreset` | `BOOLBR=0 + TRIMFOLD=0` | 1 | 0 | PASS | 裁剪版 `-O2` 为除 `boolbr` / `trimfold` 外的 77 旗标，`-O2 -fopt-all` 掩码相同 |
| `test-reload` | `RELOAD=0` | 3 | 2 | PASS | 裁剪版按名拒绝 `-fopt-reload`、接受 `-fno-opt-reload`、off 时文本与对象一致 |
| `test-trimfold` | `TRIMFOLD=0` | 4 | 3 | PASS | 裁剪版按名拒绝 `-fopt-trimfold`、接受 `-fno-opt-trimfold`、off 时文本与对象一致 |
| `test-tidy`（回归） | 默认 | 0 | 0 | PASS | ON pin 4,873 / 12,048 / 199,597，OFF pin 4,923 / 12,192 / 200,519；裁剪版 95 TU 等于 OFF pin |

剩余 skip（`test-lastfold` 3、`test-reload` 2、`test-trimfold` 3）与 §2.1 预计一致，均为既有结构性不可达负夹具，不属于本批范围。

---

## 6. 判据修订与偏差说明

1. **无判据修订**：§3 冻结判据在实现后未改动，§5 读数逐条满足。
2. **诊断构建比 §0.2 更严**：诊断时省略了 `-Wno-unused-function`，以便直接看到共享辅助函数产生的未使用函数告警；7 个测试脚本内部的裁剪构建仍按各脚本自带的 `build_arkcc` 参数执行。
3. **未走 `tools/gate_resume.py`**：本轮环境（Git Bash）下 make 收不到 `OS=Windows_NT`，`ifeq ($(OS),Windows_NT)` 失效导致 `gate_resume` 内部的 make 走非 Windows 分支；未改 `Makefile`、`gate_resume.py` 或任何测试脚本，改为在上一轮同源工具链包装环境中直接逐脚本运行 python 测试入口。
4. **`test-o2preset` 耗时增加**：修复后新增执行原被 skip 的 crop3（95 TU 汇总）测量，脚本运行时间比修复前更长，属预期。
5. **命令输出中的注入提示**：测试日志中的 `[inject] ... continuing without delete protection` 来自同源工具链测试包装器，与本批改动无关，不影响 rc 与断言结果。

---

## 7. 未做与限制

- **未跑全量 `make test` / `ci_gate`**：按 §3.6 须另行请示；本批只跑 7 个目标脚本与 `tests/run_tidy_tests.py`，全部 PASS。全量 145 项是否仍全绿待另行验证。
- **未改 `tests/`**：本批未编辑 `tests/` 下任何文件；工作区中 `tests/` 的既有未提交修改属于本批开始前的 WIP，保持原样且未纳入提交。
- **未改特性依赖**：`ARKCC_FEATURE_OPT_TIDY` 仍不默认依赖 `TRIMFOLD` / `RELOAD`，共享辅助函数只靠 `A || B` 守卫编译进需要的配置；各专属 pass 主体仍在原宏下。
- **结论边界**：结果只适用于 §0.3 的 8 组裁剪宏组合、当前同源工具链与当前 codegen；新增或改变宏组合、或后端实现变动后须重测。
- **未处理剩余结构性 skip**：`test-lastfold` 3、`test-reload` 2、`test-trimfold` 3 项为既有负夹具，本批未动。
- **构建产物未提交**：仓库根的 `arkcc.exe` 为本地构建产物，未随本批提交（`01baa11` 同样未包含）。
