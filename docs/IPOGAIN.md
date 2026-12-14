# S160：跨函数 IPO/LTO 侧——整程序最省只到 −6 条，内联反而 +30 ~ +188 条，不能突破 200 门槛（不实现）

**结论**：`--ipo`（等价 `-flto`）这条路在 95 TU 语料上**一条也省不出来**，把内联开到最大反而更长。

- **能力已经在**：`--ipo` 整程序编译、跨 TU 内联（`ir.inline` 本来就是全程序 scope）、
  跨 TU 常量传播（`--const-global`）、静态函数/对象剪枝、`--split_sections`、
  对象级 IR 载荷 + `-link --lto`、部分链接 `-r`，全部已实现并有门禁（见
  [IPO_LTO.md](IPO_LTO.md)、[OBJ_IR.md](OBJ_IR.md)、[PARTIAL_LINK.md](PARTIAL_LINK.md)）。
  本轮不是补功能，是量「整程序还能比 95 个单 TU 加起来省多少」。
- **实测六臂（同一 95 TU、同一 BASE+Best 15 开关、`-O2`）**：

  | 臂 | 指令数 | 相对 6,937 |
  |---|---:|---:|
  | 单 TU 逐文件（现行口径） | 6,937 | — |
  | `--ipo --no_autoinline`（只合并 + 静态剪枝） | **6,931** | **−6** |
  | `--ipo`（默认内联，IR ≤12） | 6,967 | +30 |
  | `--ipo --const-global` | 6,967 | +30（与上一臂**逐字节相同**） |
  | `--ipo --size-weight=0`（内联 ≤28） | 7,125 | +188 |
  | `--ipo --size-weight=9`（内联 ≤4） | 6,972 | +35 |

  最好的一臂是「只合并、别内联」的 **−6 条**；只要让内联动起来，任何阈值都是净增。
- **为什么内联在这份语料上必亏**：Thumb 下一次调用就是 **1 条 `BL`**，而跨 TU 被调方最小的
  也有 3 条（`HAL_GetTick`）。把 3 条体复制到 68 个调用点 = 204 条，换掉 68 条 `BL`，净 **+136**。
  98 条跨 TU 调用边只指向 **16 个**被调方，其中 68 条边（69%）是 `HAL_GetTick`（见 §4）。
  唯一能赚的是**单点被调方**的序言/尾声：9 个单点被调方的 `PUSH/POP/SUB sp/ADD sp` 合计
  **24 条**（§5），这是这一维度的理论上限，离 200 差一个数量级。
- **跨 TU 常量传播＝0**：这份语料文件作用域的 `const` 只有 `AHBPrescTable[16]` 与
  `APBPrescTable[8]` 两个**数组**，`--const-global` 的判据（标量、`type_size==4`、非数组）
  一个都不收，所以 `--ipo --const-global` 与 `--ipo` 产物逐字节相同。
- **死函数消除：`--ipo` 只剪 `static`**（§3.3，设计如此），语料里被内联腾空的静态函数
  当时是 **16 个 / 95 条**，但内联本身让调用方长了 131 条，合计还是 +30。全程序可达性扫描
  显示 179 个函数 / 5,679 条（82%）从 `main` 与各 `*_Handler` 到不了（其中 8 个是 `__NVIC_*` 运行时桩）——**但这不能算收益**，
  理由见 §6：两套编译器的「按 TU 文本」口径都含它们，真固件由链接器 `--remove` 两边同样剔除，
  编译器剪外部符号不健全。
- 因此**不能突破 200 门槛**，`--ipo` 侧已封闭，不实现、不改代码，只留本文与 `.en.md`。

## 1. 这一维度是什么、已有的部分在哪

「跨函数 IPO/LTO 侧」= 不局限在单个 `.c` 里做优化：把多个 TU 放进同一个程序视图，做
**跨 TU 内联**、**跨 TU 常量传播**、**死函数/死对象消除**，以及它们的连锁反应（内联后才能做的
折叠、剪枝后才能删的数据）。

这些在本项目里不是待办，是**已经兑现的功能**：

| 能力 | 开关/入口 | 文档 |
|---|---|---|
| 整程序编译（多 `.c` → 一个镜像） | `--ipo` / `-flto` | [IPO_LTO.md](IPO_LTO.md) |
| 跨 TU 内联 | 随 `--ipo` 自动生效（`ir.inline` 全程序 scope） | 同上 §4 |
| 跨 TU 常量传播 | `--const-global`（`-O1` 起） | 同上 §8 |
| 静态函数/对象剪枝 | 随 `--ipo` | 同上 §3.3 |
| 对象级 IR 载荷 + 链接期重编 | `-c --obj-ir`、`-link --lto` | [OBJ_IR.md](OBJ_IR.md) |
| 部分链接 | `-r` | [PARTIAL_LINK.md](PARTIAL_LINK.md) |
| 每函数一段（便于外部链接器剔死码） | `--split_sections` | [MANUAL.md](MANUAL.md) § |

所以本轮的问题只有一个：**在这份 95 TU 语料上，整程序还能量出多少条**。

## 2. 语料与口径

- 语料：`examples/ark_test/{Core/Src, Drivers/STM32F4xx_HAL_Driver/Src}` 下 95 个 `.c`，
  与 S149–S159 同一份（`tests/run_chainfold_tests.py` 的 `corpus_units()`）。
- 开关：`BASE`（33 个 `-fopt-*`）+ Best 15 臂（`-fopt-bot2 -fopt-chainfold -fopt-pushpop
  -fopt-addrfold -fopt-remat -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill
  -fopt-logbranch -fopt-isel2 -fopt-boolfold -fopt-split -fopt-arghint -fopt-widepool`），
  `-target arm -O2 -mcpu Cortex-M4`，`-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`，
  6 个 include 目录。
- **单 TU 基线 6,937 条**（S158/S159 一直在用的数）；armcc `-O2` 同语料 **5,625 条**。
- 整程序构建的**内存**：宿主默认池 256 MB，95 个 TU 的 IR 同时驻留会
  `FATAL: memory pool exhausted`。本轮为测量单独构建了一个 `-DARK_POOL_SIZE=1GB` 的二进制
  （纯测量件，放在 `D:/AItools/tmp/s160/`，**不改仓库默认值**，也不进 `docs/` 之外的任何位置）。
- **armcc 侧没有对应臂**：armcc 5.06 update 7 不支持 `--lto`（`--help` 里没有这项），
  所以「跨 TU 内联」在 armcc 侧根本不存在。这一维度不是「我们缺、它有」，而是「我们有、它没有」。

## 3. 六臂实测

```
单 TU 逐文件（现行）                     6,937
--ipo --no_autoinline                    6,931   -6
--ipo                                    6,967   +30
--ipo --const-global                     6,967   +30   （与上一行逐字节相同）
--ipo --size-weight=0                    7,125   +188
--ipo --size-weight=9 --const-global     6,972   +35
```

读法：

- **合并本身 −6**：`--ipo` 把两个 weak 同名定义（`HAL_MspInit`、`HAL_RCC_DeInit` 各在两个
  TU 里定义）裁定成一个，加上 57 个静态函数改名后统一编排，净省 6 条。这是整程序唯一的
  正收益，量级 0.09%。
- **内联把 BL 从 220 条压到 114 条**（默认阈值）、99 条（≤28）、138 条（≤4），
  但总条数分别 +30 / +188 / +35。少掉的调用开销抵不过复制出去的函数体。
- **`--const-global` 精确为 0**：`ipo_plain.s` 与 `ipo_cg.s` `diff` 为空。

## 4. 跨 TU 调用的形态：这才是内联必亏的原因

从 95 份单 TU 汇编统计（`BL` 目标落在别的 TU 里）：

| 被调方 | 函数体（asm 指令） | 调用点 |
|---|---:|---:|
| `HAL_GetTick` | 3 | **68** |
| `FLASH_WaitForLastOperation` | 37 | 9 |
| `HAL_GPIO_WritePin` | 6 | 3 |
| `HAL_GPIO_Init` | 232 | 3 |
| `HAL_Delay` | 15 | 2 |
| `FLASH_FlushCaches` | 35 | 2 |
| `HAL_InitTick` | 28 | 2 |
| `HAL_Init` | 17 | 1 |
| `MX_GPIO_Init` | 45 | 1 |
| `HAL_RCC_OscConfig` | 450 | 1 |
| `HAL_RCC_ClockConfig` | 155 | 1 |
| `HAL_NVIC_SetPriorityGrouping` | 3 | 1 |
| `HAL_SYSTICK_Config` | 5 | 1 |
| `HAL_NVIC_SetPriority` | 12 | 1 |
| `FLASH_Erase_Sector` | 35 | 1 |
| `HAL_IncTick` | 8 | 1 |
| **合计** | | **98** |

- 98 条跨 TU 调用边（同 TU 内另有 70 条，其余 14 条指向库/未定义符号）只指向 **16 个**被调方，
  也就是**每个被调方平均被 6 个点调用**——这是「重复复制」最坏的形状。
- **算术**：Thumb 上一次调用 = 1 条 `BL`（参数已经在 `r0-r3`，返回值在 `r0`，没有额外搬运）。
  把体长 `n` 的函数内联到 `k` 个点，静态条数变化 ≈ `(n−1)·k`。所以 `n=3` 的 `HAL_GetTick`
  内联到 68 个点 = **+136**；全部 16 个被调方都内联 = 约 **+1,294**（见下），与实测
  `--size-weight=0` 的 +188（只内联了其中一部分）方向一致。
- 内联唯一能赚的情形是 `k=1`：函数体搬一次、省掉它自己的序言/尾声。

## 5. 单点被调方：这一维度的理论上限

9 个 `k=1` 的被调方，各数它们的序言（`PUSH`/`SUB sp`/`MOV …,sp`）与尾声
（`POP`/`ADD sp`/`BX lr`/`LDM`）：

| 被调方 | 体长 | 序言 | 尾声 |
|---|---:|---:|---:|
| `FLASH_Erase_Sector` | 35 | 1 | 1 |
| `HAL_IncTick` | 8 | 0 | 1 |
| `HAL_Init` | 17 | 1 | 1 |
| `HAL_NVIC_SetPriority` | 12 | 1 | 1 |
| `HAL_NVIC_SetPriorityGrouping` | 3 | 1 | 1 |
| `HAL_RCC_ClockConfig` | 155 | 1 | 1 |
| `HAL_RCC_OscConfig` | 450 | 2 | 2 |
| `HAL_SYSTICK_Config` | 5 | 2 | 2 |
| `MX_GPIO_Init` | 45 | 3 | 2 |
| **合计** | | 12 | 12 |

**上限 = 24 条**（24 条序言/尾声全部省掉、且调用方不需要为内联多存一个寄存器——这已经
偏乐观）。再加上「多点的被调方全部亏」，这一维度的天花板就是**几十条**，与 200 差一个数量级。

## 6. 死函数消除：数字很大，但不能算收益

`--ipo` 的剪枝只删 **`static`**（[IPO_LTO.md](IPO_LTO.md) §3.3），理由写在源码里：
外部链接符号可能被语料之外的 `.o` / 汇编 / 第三方库引用，编译器没有那个视野。
在这份语料上：

- 内联腾空、被剪掉的静态函数 **16 个 / 95 条**——但它们是被**内联**进调用方之后才腾空的，
  内联本身让调用方长了 131 条，所以这一对合计仍是净增。
- 全程序可达性扫描（根 = `main` + 全部 `*_Handler` + `SystemInit`，边 = 静态 `BL`，
  语料里没有任何函数取址的 `.word` 表）显示：**179 个函数 / 5,679 条（82%）不可达**（从 `main` + 全部 `*_Handler` 只能到 31 个函数 / 1,255 条），
  主要是整块没用到的 HAL 模块（`HAL_DMAEx_MultiBufferStart_IT` 1,175 条、
  `HAL_DMA_PollForTransfer` 164、`HAL_GPIO_DeInit` 154、`HAL_RCCEx_PeriphCLKConfig` 153…）。

**为什么这 5,569 条不算**（三条理由，缺一不可）：

1. **口径不对等**：armcc 的 5,625 也是「按 TU 文本」求和，同样含着这些死函数；把 6,937
   减掉这 5,679 条再跟 5,625 比，是拿「裁剪后的整程序」比「未裁剪的逐 TU 文本」，属于假绿。
2. **责任在链接器不在编译器**：真固件里这些函数由链接器按 `--remove` / `--gc-sections`
   剔除，`--split_sections` 已经把每函数分成独立段交给它了；arkcc 与 armcc 在这一步用的是
   同一条路径，不是编译器差距。
3. **不健全**：编译器删外部函数必须证明「语料之外没人引用它」，`--ipo` 拿不到这个证明。

所以这一节只作为「语料里有多少死码」的事实记录，不进入任何收益结论。

## 7. 为什么不能突破 200

要够 5,625 得砍 **1,312 条（18.9%）**。这一维度的量证：

1. **最好的一臂是 −6 条**（只合并、不内联），占 1,312 的 0.46%。
2. **内联在这份语料上是净增**：+30（默认）/ +188（≤28）/ +35（≤4）；BL 少 106 条也换不回来。
   机制是算术性的：调用开销 1 条 `BL`，被调方最小 3 条，68 个调用点全在 `HAL_GetTick` 上。
3. **理论上限 24 条**（9 个单点被调方的序言/尾声），偏乐观估计。
4. **跨 TU 常量传播 0 条**：语料的 `const` 全是数组，判据一条都不收。
5. **死函数 5,679 条不可算**（§6），它既不属编译器，也不对等口径。

结论：**跨函数 IPO/LTO 侧不能突破 200 门槛；`--ipo` 能力已完整（含对象级 LTO 与部分链接），
在这份语料上量到的最好结果是 −6 条。不实现、不改代码。**

## 8. 复现

```bash
# 测量用的 1GB 池编译器（不改仓库默认 256 MB）
gcc -Wall -O2 -std=c99 -Iinclude -DARK_POOL_SIZE="(1024ULL*1024*1024)" \
    src/*.c src/backend/*/*.c src/backend/registry.c \
    port/host/*.c -o D:/AItools/tmp/s160/arkcc_bigpool.exe

# 六臂（脚本里已固化 BASE+Best15、COMMON、6 个 include）
python D:/AItools/tmp/s160/ipoarms.py plain noinline cg sw0 sw0cg sw9cg
python D:/AItools/tmp/s160/count.py D:/AItools/tmp/s160/ipo_*.s

# 跨 TU 调用形态 / 死函数 / 可达性
python D:/AItools/tmp/s160/graph2.py     # 98 条跨 TU 边、16 个被调方、max size
python D:/AItools/tmp/s160/reach.py      # 31 可达 / 179 不可达 / 5,679 条
```

- `--ipo` 要求 `-o`；`-c`/`-E`/`-g`/`-link` 与 `.s`/`.o` 输入会被点名拒绝（§5）。
- `--size-weight=N` 的四个门槛见 [SIZEWEIGHT.md](SIZEWEIGHT.md)：0 → 内联 ≤28 IR，5 → ≤12，
  9 → ≤4。
- `--const-global` 要求 `-O1` 起，默认关；裁剪构建 `ARKCC_FEATURE_CONST_GLOBAL=0`（[IPO_LTO.md](IPO_LTO.md) §8）。
- armcc：`D:/MDK/core/ARM/ARMCC/bin/armcc.exe --cpu Cortex-M4 --c99 -O2 -c` + `fromelf -c`，
  必须设 `TMP=TEMP=TMPDIR=D:/AItools/tmp`；`--vsn` = ARM Compiler 5.06 update 7 (build 960)，
  `--help` 无 `--lto`。

## 9. 决策与后续

- **决策**：S160 不实现、不改代码。`--ipo`/`-flto`/`--const-global` 保持现状（默认关、可裁剪）。
- **对后续的意义**：单条指令级（S149–S157）、IR/表达式物化（S158）、调用约定/ABI（S159）、
  跨函数 IPO/LTO（S160）四条路都量到 <200。**文本层、ABI 层、整程序层都已封闭**；
  剩下能动的只有「每个函数自己生成的代码还是太长」——即 S158 那条 0.418 条汇编/IR 操作
  的展开率，或者接受 6,937 / 5,625 = **1.233×** 的现状。
