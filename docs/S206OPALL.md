# S206：把全部推荐链 `-fopt-*` 合并为按 `-O` 档位的预设

**状态**：预注册（实现前冻结判据）——本文档先于实现单独提交；实现、实测
与镜像复跑结果在后续提交回填 §5。S206 是 S203 配置收口的续批：S203 只把
11 个 fold pass 收进 `-O` 预设，其余 66 个推荐链旗标仍要逐个拼出；本批把
推荐链上全部 **77 个** `-fopt-*` 收进 `-O` 预设，再核对默认 `-O2` 管线下的
95 TU 体积，并用默认 `-O2` 重编 S205 的 Ark RTOS MPS2-AN386 镜像、复跑
QEMU 判据。本批不修改任何 pass 的规则。

## 1. 目标与范围

用户指示：「QEMU 这档跑通了，接着做旗标精简：把那些 `-fopt-*` 合并成按
`-O` 档位的预设，再看默认管线下的体积和这份镜像还对不对得上」。

范围：
1. `-O` 预设扩到推荐链全部 77 个 `-fopt-*`（§1.1、§1.2）；
2. 新增全预设总开关 `-fopt-all` / `-fno-opt-all`（§1.3）；
3. 裁剪宏相与与手工模式语义保持（§1.3）；
4. 既有 `-O` 测试的全预设隔离（§1.4）；
5. 改写 `tests/run_opreset_tests.py` 为新预设门禁（§1.5）；
6. 默认 `-O2` 下重编 Ark RTOS MPS2-AN386 镜像并复跑 QEMU 判据（§2.7）。

### 1.1 纳入预设的 77 个旗标

**A 组：S16 基础链（33 个）**

coalesce、addr、branch、cbranch、cbz、constcache、copyprop、deadpush、
imm、live、peep、prop、slotreg、strength、vstack、vreg、cmat、pair、
litpool、frame、voldmb、constcond、boolmat、exit、bitmask、spill、ldhoist、
stackframe、deadins、ladderload、ladderstage、birthdest、basefold。

**B 组：S202 推荐链（44 个，其中 2 个与 A 组重复）**

- B1 密度链（13 个新增）：bot2、chainfold、pushpop、addrfold、remat、
  deadblk、brclean、logbranch、isel2、boolfold、split、arghint、widepool；
  （BEST 里的 ldhoist、spill 已在 A 组）
- B2 值形态链（9 个）：vregir、3addr、keep、coal2、immreuse、fullir、
  mem2reg、poolreload、cmpbase；
- B3 中途折叠链（11 个）：poolshare、litnarrow、lowtmp、boolbr、reg16、
  reg16b、cmphoist、epimerge、latefold、widthfold、bytefold；
- B4 fold 链（11 个）：slimfold、deepfold、dupfold、thinfold、microfold、
  guardfold、guardarm、slimarm、tailfold、lastfold、trimfold。

合计：A 33 + B 44 = **77 个**（与 S202 收口时
「S16 基础链 33 + 推荐链 44」逐项一致）。

**不纳入预设的 19 个 `-fopt-*`**（保持显式 opt-in，语义不变）：

| 类别 | 旗标 | 原因 |
|---|---|---|
| 已默认开 | constfold、dce | `config_init` 已按裁剪宏默认置 1 |
| `-O` 单独管理 | inline、vectorize | 沿用既有 `-O2` 分支语义 |
| 实验/替代后端开关 | regalloc、regalloc-near、volbar、basekeep、bittest、addrkeep、gvn、gbase、ubfx、vregemit、alloc、rstack、vemit、rmemit、ssaemit | 默认关、非推荐链配置项 |

### 1.2 `-O` 档位表

| 档位 | A 组 33 | B1–B3 33 | fold 11 | 合计 77 |
|---|:-:|:-:|:-:|:-:|
| `-O0` | 0 | 0 | 0 | 0 |
| `-O1` | 1 | 0 | 仅 slimfold、deepfold、dupfold、thinfold、microfold（5） | 38 |
| `-O2` | 1 | 1 | 1 | 77 |
| `-O3` | 1 | 1 | 1 | 77 |

- `-O3` 与 `-O2` 相同（沿用既有 `opt_level > 2` 钳到 2 的行为）。
- `-O1` 保留 S203 的「前 5 个 fold」并在其上补 A 组 33 个基础旗标。
- 所有预设位仍与编译期裁剪宏 `ARKCC_FEATURE_OPT_<MACRO>` 相与；裁剪掉
  的 pass 在预设中保持 0，**不得**因 `-O1/-O2` 报错。映射：birthdest 与
  basefold 共用 `REGBIRTH`，ladderload 与 ladderstage 共用 `LADDER`，其余
  按大写旗标名对应。
- 不改 `-O` 对 inline/vectorize/constfold/dce 的既有语义。

### 1.3 手工模式与两个总开关

- **手工模式**（沿用 S203）：命令行上出现任意显式 `-fopt-*` /
  `-fno-opt-*`（两个总开关除外）即进入手工模式，`-O` 不展开任何预设。
- **fold 总开关**（沿用 S203）：`-fopt-fold` / `-fno-opt-fold` 只控制 11
  个 fold pass，按位置生效，不算手工模式。
- **全预设总开关**（新增）：`-fopt-all` / `-fno-opt-all` 控制全部 77 个
  预设旗标（同样按裁剪宏过滤），按位置生效，不算手工模式。
  - `-O2 -fno-opt-all` = 只带 `-O2` 而不带任何预设旗标的旧基线；
  - `-O1 -fopt-all` = `-O1` 下打开全部 77 个；
  - `-O2 -fno-opt-all -fopt-boolbr` = 仅 `boolbr=1`（其余 76 个为 0）。

### 1.4 既有 `-O` 测试的全预设隔离

S203 曾在 20 个测试文件里给 `-O1/-O2` 调用加 `-fno-opt-fold` 以恢复「无
fold 基线」。本批 `-O2` 会再带上 A/B1–B3 共 66 个旗标，因此把这 20 个文件
（`run_addr_tests.py`、`run_addrkeep_tests.py`、`run_arghint_tests.py`、
`run_boolmat_tests.py`、`run_branch_tests.py`、`run_cbz_tests.py`、
`run_framelea_tests.py`、`run_gbase_tests.py`、`run_gvn_tests.py`、
`run_movimm_tests.py`、`run_objir_tests.py`、`run_pipeline_tests.py`、
`run_sizeweight_tests.py`、`run_strength_tests.py`、
`run_tailcall_tests.py`、`run_tailmerge_tests.py`、`run_ubfx_tests.py`、
`run_userasm_tests.py`、`run_vstack_tests.py`、`run_widepool_tests.py`）
中的 `-fno-opt-fold` 换成 `-fno-opt-all`（等价于原「无预设基线」输入），
**不改任何断言与 pin**；`run_opreset_tests.py` 按 §1.5 重写。

### 1.5 新门禁 `tests/run_opreset_tests.py`

重写为 S206 门禁：77 位预设矩阵、裁剪构建、95 TU 冻结 pin、`-O2`/`-O1`
与显式旗标集合逐单元 sha256 等价、关键 TU、运行时语义。加入 `Makefile`
的既有 `test-opreset` 目标不变。

## 2. 冻结判据（实现前，读数后不改）

1. **预设矩阵（`-v`，逐位检查 77 个 `opt_*` 字段）**：
   - `-O0`：77 个全 0；
   - `-O1`：A 组 33 + 前 5 个 fold 为 1，其余 39 个为 0；
   - `-O2`、`-O3`、`-O2 -fopt-fold`：77 个全 1；
   - `-O1 -fopt-fold`：A 组 33 + 全部 11 个 fold 为 1，B1–B3 33 个为 0；
   - `-O1 -fopt-all`：77 个全 1；
   - `-O2 -fno-opt-all`：77 个全 0；
   - `-O2 -fno-opt-fold`：除 11 个 fold 为 0 外，其余 66 个为 1；
   - 手工模式探针：`-O2 -fopt-boolbr`、`-O2 -fopt-thinfold` 均只有该位
     为 1、其余 76 个为 0；`-O2 -fno-opt-all -fopt-boolbr` 仅 `boolbr=1`。
2. **裁剪构建**：用 `-DARKCC_FEATURE_OPT_BOOLBR=0
   -DARKCC_FEATURE_OPT_TRIMFOLD=0` 构建裁剪版 arkcc：
   - `-O2` 成功，`-v` 中 `boolbr=0`、`trimfold=0`、其余 75 个为 1；
   - 显式 `-fopt-boolbr`、`-fopt-trimfold` 仍按名拒绝（`C3900U`）；
   - `-O2 -fopt-all` 成功且掩码相同；
   - 不带旗标时 `-S` 与 `-c` 产物与全量构建逐字节一致。
3. **95 TU 冻结 pin**（`-target arm -mcpu Cortex-M4` 语料，无其它旗标；
   指令数按 `-S` 统计，代码字节为 `ARKOBJ2` 偏移 8..12 的 `code_len` 求和，
   文本字符为 `-S` 字符总数）：

   | 臂 | 指令 | 代码字节 | 文本字符 |
   |---|---:|---:|---:|
   | `-O0` | 67,368 | 148,076 | 1,204,625 |
   | `-O1` | 8,656 | 22,694 | 350,261 |
   | `-O2` | 5,169 | 12,688 | 227,922 |
   | `-O3` | 5,169 | 12,688 | 227,922 |
   | `-O2 -fno-opt-all` | 47,386 | 106,620 | 902,025 |
   | `-O2 -fno-opt-fold` | 5,878 | 14,900 | 241,135 |
   | `-O1 -fopt-all` | 5,244 | 12,916 | 231,248 |

   所有 95 单元在每个臂都必须 `-S` 与 `-c` 成功（rc=0）。
4. **等价性**：全部 95 TU 上，`-O2` 与 `-O2` + 77 个显式 `-fopt-*` 的 `-S`
   输出 sha256 逐单元相同；`-O1` 与 `-O1` + 38 个显式旗标（A 33 + 前 5
   fold）同样逐单元相同。
5. **关键 TU**：`stm32f4xx_hal_dma.c`、`stm32f4xx_hal_dma_ex.c`、
   `stm32f4xx_hal_rcc.c`、`stm32f4xx_hal_rcc_ex.c`、`stm32f4xx_ll_utils.c`
   在 `-O1` 与 `-O2` 下 `-c` 均 rc=0。
6. **运行时语义**：Unicorn/`run_image` 跑 `FRAMED`（`ex_framed(2,3)`）返回
   16，`BIG_STRUCT`（`big(t).q[2]`）返回 5（`-O2 --vector-table`）。
7. **Ark RTOS MPS2-AN386 镜像复跑**：用新默认 `-O2` 重编 78 个 C 源、
   `aeabi`/`aeabi_float`、`mdk_trace_stub`、`context_pp.s`、`aeabi_divmod.s`
   并链接 84 对象；QEMU `mps2-an386`（`-cpu cortex-m4`）运行把串口日志喂给
   Ark RTOS 的 `tools/qemu_m4_gate.py::judge()`，6 项判据（boot-banner、
   boot-params、svc、rounds、tick-delta、sem-wake）全过；SysTick `LOAD`
   仍为 `0x30d3`，`CFSR/HFSR` 为 0；记录新镜像大小与 sha256。
8. **既有测试隔离回归**：§1.4 的 20 个隔离测试与重写的
   `run_opreset_tests.py` 通过（不跑全量 `make test`，遵照统一门禁约束）。
9. **构建**：arkcc 宿主 `gcc -Wall -O2` 构建 0 个新增警告，警告总数保持
   基线 103。
10. **不放松**：不修改任何 pass 的规则判定、不删除任何测试断言、不更新
    §2.3 之外的代码字节 pin；未达标项如实记录。

## 3. 实现方案

- `src/config.c`：新增 77 位预设展开函数（`-O` 档位，38/77）与
  `config_apply_opt_all(enable)`；`config_has_explicit_opt_flag` 跳过
  `opt-all` 与 `opt-fold` 两个总开关；`-f` 解析分支最前处理 `opt-all`；
  `-v` 继续打印 77 个 `opt_*` 字段。
- `tests/run_opreset_tests.py`：按 §1.5 重写；§1.4 的 20 个文件加全预设
  隔离。
- 文档：`docs/S206OPALL.md` / `docs/S206OPALL.en.md`。

## 4. 边界

- 不把 §1.1 的 19 个排除旗标并入预设；不改这些旗标的既有开关语义。
- 不新增/修改任何优化 pass；`-O2` 产物变化只来自预设集合扩大。
- 不修改 Ark RTOS 工作区任何文件；QEMU 复跑只读取其 `judge()`。

## 5. 实测结果（实现后回填，不改 §2 判据）
