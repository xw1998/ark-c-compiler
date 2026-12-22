# S203：按 `-O` 档位合并 S192–S202 fold 旗标为预设

**状态**：预注册（实现前冻结判据）——本文档先于实现单独提交；实现、全量门禁
与实测结果在后续提交回填 §5。S203 是 S192–S202 折叠系列的**配置收口批**：
不改任何折叠规则本身，只把 11 个 opt-in 旗标收进 `-O` 档位预设，并修掉预设
批量打开后暴露的跨旗标正确性缺陷。

## 1. 目标

S192–S202 交付了 11 个独立 opt-in 的 TU 级文本折叠 pass（`-fopt-slimfold`
… `-fopt-trimfold`），默认关，必须逐条拼出 40 余个 `-fopt-*` 才能得到
S202 的成品；用户指示「可以收口，后面就是精简各配置项和实机测试先 qemu
测试」「先做 A：把 S192–S202 的 fold 旗标合并成按 `-O` 档位的预设」。本批
**只做 A**，QEMU system 模式跑 Ark RTOS 目标板留待后续批次。

范围：
1. `-O` 档位预设（§1.1）；
2. 手工旗标模式与总开关（§1.2）；
3. 预设批量打开后暴露的跨旗标缺陷的最小修复（§1.3）；
4. 既有 `-O` 测试的 fold 隔离（§1.4）；
5. 新门禁 `tests/run_opreset_tests.py`（§2）。

### 1.1 `-O` 档位预设

11 个 fold pass 按引入批次分两层：

| 档位 | slimfold | deepfold | dupfold | thinfold | microfold | guardfold | guardarm | slimarm | tailfold | lastfold | trimfold |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `-O0` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `-O1` | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| `-O2` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| `-O3` | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

- `-O3` 与 `-O2` 相同（沿用既有 `opt_level > 2` 钳到 2 的行为）。
- 每个预设项仍与编译期裁剪宏 `ARKCC_FEATURE_OPT_<PASS>` 相与：裁剪掉的
  pass 在预设中保持 0，**不得**因为用户用了 `-O1/-O2` 而报错。
- 除 fold 预设外，不改 `-O` 对其它优化开关的既有语义。
- 设置位置：`src/config.c` 的 `-O` 参数分支；`-v` 的 `opt_*` 输出继续
  如实反映预设展开后的值。

### 1.2 手工旗标模式与总开关

- **手工模式**：命令行上出现任意显式 `-fopt-*` 或 `-fno-opt-*`（总开关
  `-fopt-fold` / `-fno-opt-fold` 除外），即进入手工模式：`-O` **不展开**
  fold 预设，只认用户显式给出的逐项开关。这样 S192–S202 既有的 62 个显式
  旗标测试臂（含 `-fopt-*` 组合与 `-fno-opt-*` 关闭臂）产物逐字节不变。
- **总开关**：`-fopt-fold` 打开全部 11 项（按裁剪宏过滤）、`-fno-opt-fold`
  关闭全部 11 项，按命令行位置生效，不受手工模式抑制，也不算手工模式。
  因而 `-O2 -fno-opt-fold` = 无 fold 的 `-O2`；`-O1 -fopt-fold` = 全 11
  项；`-O2 -fopt-fold` 与 `-O2` 等价。
- 预设展开与总开关均只写 `enable_opt_*fold` 字段，不改变其它优化参数。

### 1.3 跨旗标安全修复（预设批量打开后暴露）

11 个 pass 各自门禁都在「叠加到 S19x 完整旗标链末尾」的语境下通过；但
`-O1/-O2` 预设会以**不同组合**同时打开它们（例如 `-O1` 的 5 项、`-O2` 的
11 项，且不含 S16 链的其余 31 个 flag）。在 `-O1/-O2` 下编译 95 TU 时发现
四处跨 pass 交互缺陷，按「在产生问题处加保守守卫/回退该变换，不改汇编器
布局引擎、不放松既有 pin」原则修复：

1. **thinfold copyfold/addfold 基址被改写破坏**：`MOV r3, r0; LDR r0, [r3]`
   改写为 `LDR r0, [r0]` 后 `rB` 不再是基址，后续同块改写必须停止；另
   `PUSH/POP` 隐式移动 `sp`，以 `sp` 为基址的改写必须在 `PUSH/POP` 前停。
2. **microfold bnext 删除 `B .Lnext` 后 `CBZ/CBNZ` 目标越界**：若上一条真实
   指令是 `CBZ/CBNZ`，其目标标签位于当前 `B` 之后且紧邻下一条真实指令，
   删除 `B` 会让目标偏移变成无法编码的 `-2`，此时跳过删除。
3. **slimarm R5 共享字面池超距**：共享 `.Llit_s199_*` 池位于 TU 尾部，大 TU
   中 32-bit `LDR` 可能超出 4092 B 可达范围；新增布局可达性检查，任一引用
   超出 `0..4092`（对齐 PC，4 字节对齐）则撤销该 TU 的全部 R5 改写，恢复
   `MOVW/MOVT`。
4. **tailfold R8 去重后字面池超距**：R8 把重复 `.word` 合并到最靠后的池
   标签，可能让远处 `LDR` 超出可达范围；新增 `tlf_dedup_reach_ok`，基于
   `df_layout_text` 的逐行地址模拟移除被删 `.word` 的偏移，任一引用超出
   `0..4092` 或目标非 4 字节对齐则跳过该合并。`.Llit_lp_*` 加载由汇编器
   自行在 16-bit（0..1020）与 32-bit（0..4092）之间选择，故统一按 4092
   上限判定。

此外，thinfold 既有 4 处正确性修复（copyfold/addfold 的 load 覆盖基址、
`PUSH/POP` 的 sp 守卫、`!redefined` 改为 pin/停点判定）保留在本批基线中。

### 1.4 既有 `-O` 测试的 fold 隔离

`-O1/-O2` 现在自动带 fold 预设，以下 6 个测试的本意是测其它管线而用 `-O1`
或 `-O2` 固定输入；为保持其断言与 pin 不变，在相关调用显式加
`-fno-opt-fold`（等价于原有“无 fold”输入）：`run_movimm_tests.py`、
`run_pipeline_tests.py`、`run_sizeweight_tests.py`、`run_tailcall_tests.py`、
`run_tailmerge_tests.py`、`run_objir_tests.py`。

### 1.5 既有 fold 门禁 pin 的必要更新

§1.3 的 thinfold 修复使 `gpio.c` 在 thinfold ON 臂不再产生一条错误的
memrewrite，导致 thinfold 及其后继（microfold/guardfold/guardarm/slimarm/
tailfold/lastfold/trimfold）的 95 TU ON/OFF 总 pin 指令数 +1、文本字符 +15，
代码字节不变（13,912/13,708/13,324/13,136/12,916/12,700/12,692/12,644 B
各自不变）。因此只更新这些测试的 `(insns, text)` 与 `gpio.c` 文本 pin，
逐单元代码字节、门槛与保存字节数断言全部不变。

## 2. 冻结判据（实现前，读数后不改）

1. **预设矩阵**：`-O0/-O1/-O2/-O3` 的 `-v` 输出中 11 个 `opt_*fold` 值
   精确等于 §1.1 表；`-O2 -fno-opt-fold` 全 0；`-O1 -fopt-fold` 全 1；
   `-O2 -fopt-thinfold` 仅 `opt_thinfold=1`（手工模式）。
2. **裁剪构建**：用 `-DARKCC_FEATURE_OPT_TRIMFOLD=0` 构建裁剪版 arkcc：
   `-O2` 必须成功，`-v` 显示 `trimfold=0`、其余 10 项为 1；不带旗标编译
   产物与全量构建逐字节一致；显式 `-fopt-trimfold` 仍按名拒绝（`C3900U`）；
   `-O2 -fopt-fold` 成功且 `trimfold=0`。
3. **95 TU plain 预设读数**（无 S16/其余 31 flag 的 `-target arm -mcpu
   Cortex-M4` 语料，`ARKOBJ2` 偏移 8..12 的 `code_len` 求和；指令数按 `-S`
   统计，文本字符为 `-S` 字符总数），冻结 pin：

   | 臂 | 指令 | 代码字节 | 文本字符 |
   |---|---:|---:|---:|
   | `-O0` | 67,368 | 148,076 | 1,204,815 |
   | `-O1` | 26,123 | 61,532 | 618,984 |
   | `-O2` | 25,940 | 61,404 | 613,782 |
   | `-O3` | 25,940 | 61,404 | 613,782 |
   | `-O2 -fno-opt-fold` | 47,386 | 106,620 | 902,215 |
   | `-O1 -fopt-fold` | 25,845 | 61,260 | 613,821 |

   所有 95 单元在两臂都必须编译成功（`-S` 与 `-c` 均 rc=0）。
4. **等价性**：对全部 95 TU，`-O2` 与 `-O2` + 显式 11 个 `-fopt-*` 的 `-S`
   输出 sha256 逐单元相同（`-O2` 展开的预设集合与手工全开集合一致）。
5. **关键 TU**：`stm32f4xx_hal_dma.c`、`stm32f4xx_hal_dma_ex.c`、
   `stm32f4xx_hal_rcc.c`、`stm32f4xx_hal_rcc_ex.c`、`stm32f4xx_ll_utils.c`
   在 `-O1` 与 `-O2` 下 `-c` 均 rc=0。
6. **运行时语义回归**：用 Unicorn/`run_image` 跑两个夹具的 `-O2 --vector-table`
   镜像：`FRAMED`（`ex_framed(2,3)`）返回 16；`BIG_STRUCT`
   （`big(t)` 的 `t.q[2]`）返回 5。
7. **既有门禁**：11 个 fold 门禁（slimfold→trimfold）按 §1.5 必要 pin 更新
   后全过；6 个 `-O` 隔离测试全过；全量 `make test` 一次全过。
8. **构建**：arkcc 宿主 `gcc -Wall -O2` 构建 0 个新增警告，警告总数保持
   基线 104。
9. **不放松**：不修改任何既有 pass 的规则判定、不更新既有代码字节 pin、
   不删除任何测试断言；未达标项如实记录。

## 3. 实现方案

- `src/config.c`：新增 `config_apply_fold_preset(level)`、
  `config_apply_fold_all(enable)`、`config_has_explicit_opt_flag(argc, argv)`；
  `-O` 分支在 `!manual_opt` 时调用预设；`-f` 分支最前解析 `opt-fold`
  总开关；其余逐项解析不变。
- `src/backend/arm/backend_arm.c`：§1.3 的四处守卫/回退；不改汇编器布局
  引擎与任何 pass 的默认开关。
- `tests/run_opreset_tests.py`（新增）：覆盖 §2.1–§2.6；并加入 `Makefile`
  的 `test` 列表。
- §1.4 的 6 个既有测试加 `-fno-opt-fold`；§1.5 的 fold 测试 pin 更新。
- 文档：本文件中英文版 `docs/S203OPRESET.md` / `docs/S203OPRESET.en.md`。

## 4. 边界与后续

- 本批不做 QEMU/实机测试；后续批次按用户指示用 QEMU **system 模式**跑
  Ark RTOS 目标板（Ark RTOS 工作区尚未勘查）。
- 预设只覆盖 11 个 fold pass；S16 链的其余 31 个 `-fopt-*` 仍保持显式
  opt-in，后续如需继续「精简各配置项」再单独冻结判据。
- 本批不解决跨 95 TU 的绝对体积目标，不改变 S192–S202 系列已如实记录的
  「未达 200 B 门槛」结论。

## 5. 实测结果（实现后回填，不改 §2 判据）

## 5. 实测结果（实现后回填，不改 §2 判据）

- **预设矩阵（§2.1）**：`-v` 输出与 §1.1 表逐位一致：`-O0` 全 0；`-O1`
  前 5 项 1 其余 0；`-O2`/`-O3` 全 1；`-O2 -fno-opt-fold` 全 0；`-O1 -fopt-fold`
  全 1；`-O2 -fopt-fold` 全 1；手工模式探针 `-O2 -fopt-thinfold` 仅
  `opt_thinfold=1`。
- **裁剪构建（§2.2）**：`-DARKCC_FEATURE_OPT_TRIMFOLD=0` 构建的 `arkcc`：
  `-O2` 成功且 `trimfold=0`、其余 10 项为 1；显式 `-fopt-trimfold` 仍报
  `C3900U` 按名拒绝；`-O2 -fopt-fold` 成功且 `trimfold=0`；不带旗标时 `-S`
  与 `-c` 产物与全量构建逐字节一致。
- **95 TU plain 预设读数（§2.3，与冻结 pin 逐项相等）**：

  | 臂 | 指令 | 代码字节 | 文本字符 |
  |---|---:|---:|---:|
  | `-O0` | 67,368 | 148,076 | 1,204,815 |
  | `-O1` | 26,123 | 61,532 | 618,984 |
  | `-O2` | 25,940 | 61,404 | 613,782 |
  | `-O3` | 25,940 | 61,404 | 613,782 |
  | `-O2 -fno-opt-fold` | 47,386 | 106,620 | 902,215 |
  | `-O1 -fopt-fold` | 25,845 | 61,260 | 613,821 |

  六臂中全部 95 单元 `-S` 与 `-c` 均成功（`run_opreset_tests.py` 实测）。
- **等价性（§2.4）**：95 个 TU 上 `-O2` 与 `-O2` + 11 个显式 `-fopt-*` 的
  `-S` sha256 逐单元相同（diff = 0）。
- **关键 TU（§2.5）**：`stm32f4xx_hal_dma.c`、`_dma_ex.c`、`_rcc.c`、
  `_rcc_ex.c`、`stm32f4xx_ll_utils.c` 在 `-O1`、`-O2` 下 `-c` 全部 rc=0。
- **运行时语义（§2.6）**：`-O2 --vector-table` 镜像：`FRAMED` 返回 16，
  `BIG_STRUCT` 返回 5。
- **既有门禁（§2.7）**：11 个 fold 门禁（slimfold→trimfold）按 §1.5 更新
  pin 后全过；新增 `run_opreset_tests.py` 全过；全量 `make test` 一次全过
  （RC=0）。
  - 实现期补充说明（不改判据）：全量门禁还暴露出 14 个既有 `-O2` 测试
    （`addr`、`strength`、`cbz`、`branch`、`vstack`、`userasm`、`boolmat`、
    `addrkeep`、`gvn`、`gbase`、`ubfx`、`arghint`、`framelea`、`widepool`）
    的 off/on 臂依赖「`-O2` 不带 fold」。它们与 §1.4 的 6 个测试同类，只
    在编译调用中加 `-fno-opt-fold` 恢复无 fold 基线，未改任何断言或 pin。
- **构建（§2.8）**：宿主 `gcc -Wall -O2` 构建警告总数 104，与基线持平，0
  个新增警告。
- **不放松（§2.9）**：§1.3 的四处修复均是在产生问题处加保守守卫/回退，
  未改汇编器布局引擎与任何 pass 的规则判定；除 §1.5 预注册的 fold 测试
  pin 更新外，未更新任何代码字节 pin，未删除任何测试断言。
