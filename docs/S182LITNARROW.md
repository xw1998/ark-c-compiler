# S182：字面量池装载窄编码（`-fopt-litnarrow`）

**状态**：已实现、默认关闭（opt-in）、已加门禁；95 TU 代码字节从 **17,256 B 压到 16,672 B**
（**−584 B，−3.38%**），仍为 armcc 13,920 B 的 **1.1977×**，未超过 armcc。

## 1. 冻结判据（实现前，读数后不改）

在 95 TU 语料、`COMMON + BASE + COMBO + -fopt-poolshare` 基线上，以 `-c` 功能对象
`ARKOBJ2` 偏移 8..12 的 LE u32 `code_len` 为主口径（指令数、`-S` 文本字节为参考）：

1. **门槛**：`-fopt-litnarrow` 相对关闭臂总代码字节至少省 **200 B**，无单元增长、
   单元指令数不变（指令数不变，只是编码宽度变化）、函数集合不变；否则不采纳。
2. **OFF IS OFF**：不加旗标与加 `-fno-opt-litnarrow` 的 `-c` 代码字节及 `-S` 文本
   逐单元逐字节相同；`-S` 文本与 S181 ON 臂文本逐字节相同（本通道只改汇编器编码宽度，
   不改后端文本）。
3. **形态**：对象中只允许“原来 4 字节的 `LDR rX,<label>` 变成 2 字节 `LDR rX,<label>`
   （r0–r7、目标 4 字节对齐、对齐 PC 正向 `0..1020 B`）”，其余指令字节与重定位内容不变；
   生效站点必须满足上述范围，超出范围的站点保持 32 位 `LDR.W`。
4. **语义**：可执行夹具（含常驻字面量、3 个函数共享池、跨 `>4,095 B` 超距回退）两臂
   返回值、SRAM 快照、sp 一致；对 95 TU 的每个生效站点用 unicorn 验证装载值与 32 位
   基线一致。
5. **裁剪**：`-DARKCC_FEATURE_OPT_LITNARROW=0` 时 `-fopt-litnarrow` 按名拒绝
   （`C3900U`），不带旗标产物与全量构建逐字节一致。

## 2. 为什么是它

S181 之后 95 TU 的代码字节为 17,256 B（armcc `-O2` 13,920 B，仍差 3,336 B）。
在 ON 臂（`COMBO + -fopt-poolshare`）的 `out.s`/`out.o` 上统计：

- 380 条 `LDR rX, .Llit_*` **全部是 32 位 `LDR.W`**（`df f8 .. ..` / `f8d0|f`），
  即使字面量池就在 16 位可达范围内；Thumb 有 16 位 LDR literal（`01001 Rt imm8`，
  r0–r7，PC 对齐后正向 `0..1020 B`、4 字节步长），每条可省 2 B。
- 本通道只改编码宽度、不改指令、不改文本，是当时可量化收益最大、语义风险最小的一项。

## 3. 实现

- **开关与裁剪**：`include/arkcc_config.h` 新增 `ARKCC_FEATURE_OPT_LITNARROW`
  （`ARKCC_PROFILE_STM32_MIN` 时为 0，其余 1）；`include/config.h` 加
  `int enable_opt_litnarrow;`；`src/config.c` 解析 `-fopt-litnarrow` / `-fno-opt-litnarrow`；
  `src/main.c` 在裁剪构建里按名报 `C3900U`；`Makefile` 增加 `test-litnarrow`。
- **汇编器松弛**（`src/backend/arm/backend_arm.c`）：新增 `AsmLitNarrow {pc, rd, name, shrink}`，
  `ArmAsm` 增加 `lits / lit_count / lit_cap / lit_decided / plan_litnarrow / lit_ord`，
  并与 `-fopt-branch` 共用 `align_pcs`（仅 `ARKCC_FEATURE_OPT_BRANCH || ARKCC_FEATURE_OPT_LITNARROW`
  时保留）。
  - pass1：带 `plan_litnarrow` 时，`LDR rd,<label>`（非 `[` 形式）、`rd` 为 r0–r7 且按
    指令序号记录 `AsmLitNarrow`；若该序号此前已裁定 `shrink` 则按 2 字节推进 PC，否则 4 字节。
    `.align` 在 branch 或 litnarrow 规划时记录到 `align_pcs`。
  - `arm_decide_litnarrow()`：要求 `rd` r0–r7、目标 4 字节对齐、
    `pbase=(pc+4)&~3`、`off=target-pbase` 在 `0..1020` 且 `(off & 3)==0`，
    且站点与目标之间存在至少一个 `.align`（缩短 2 字节由对齐 padding 吸收，避免后续站点
    失对齐）；逐站点按 ordinal 保留上一轮 shrink 决策，返回本轮变化数。
  - pass2：仅当 `plan_litnarrow && is_load && kind==0 && rd r0–r7` 时按 `lit_ord`
    在 `lits[]` 中取决策；`shrink` 且偏移合法时发射 T1
    `0x4800 | ((rd&7)<<8) | ((off>>2)&0xFF)`，否则按原 32 位 `LDR.W` 发射。
  - `arm_assemble()`：`planning = plan_branches || plan_litnarrow` 时，先 `pass1_a`，
    再最多 32 轮交替调用 `arm_decide_branches` / `arm_decide_litnarrow`，有变化就重跑
    pass1，直到 `changed == 0`（固定点）。
- 本通道**不改 `-S` 文本**，只在汇编器里选择宽度，因此所有后端 pass 的文本 pin 不受影响；
  默认关闭时 `OFF IS OFF` 逐字节成立。

## 4. 95 TU 实测（16 线程，0 编译错误）

| 臂 | 指令 | 代码字节（95 TU） | 文本字节（参考） |
|---|---:|---:|---:|
| OFF（默认，COMBO + `-fopt-poolshare`） | 6,155 | 17,256 | 247,934 |
| `-fno-opt-litnarrow` | 6,155 | 17,256 | 247,934（与 OFF 逐字节同） |
| `-fopt-litnarrow` | 6,155 | **16,672** | 247,934（与 OFF 逐字节同） |
| Δ | 0 | **−584（−3.38%）** | 0 |

- 17 个 TU 代码字节下降（见下表），其余 78 个 TU 代码字节逐字节不变；
  **无单元增长、无单元指令数变化、函数集合不变、全部 95 TU 的 `-S` 文本逐字节不变。**
- 站点形态：ON 臂 380 个字面量 `LDR` 中 **289 个窄化为 16 位 T1**；51 个 r0–r7 站点目标距离
  超过 1020 B（全部 `>1020`），40 个使用 r8+ 保持 32 位。对象/文本 walker 验证 289 个站点
  全部为合法的 4→2 字节、目标 4 字节对齐、`imm8 == dist/4`、新旧池 word 值相同（0 异常）。

| 单元 | OFF B | ON B | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 1,060 | 996 | −64 |
| `stm32f4xx_hal_rcc_ex.c` | 1,140 | 1,076 | −64 |
| `stm32f4xx_hal.c` | 688 | 636 | −52 |
| `stm32f4xx_hal_flash.c` | 1,020 | 968 | −52 |
| `stm32f4xx_hal_pwr.c` | 488 | 440 | −48 |
| `stm32f4xx_hal_rcc.c` | 2,396 | 2,352 | −44 |
| `stm32f4xx_ll_utils.c` | 1,004 | 960 | −44 |
| `stm32f4xx_hal_dma_ex.c` | 2,964 | 2,924 | −40 |
| `stm32f4xx_hal_exti.c` | 700 | 660 | −40 |
| `stm32f4xx_hal_flash_ex.c` | 1,192 | 1,152 | −40 |
| `stm32f4xx_hal_gpio.c` | 1,248 | 1,212 | −36 |
| `stm32f4xx_hal_pwr_ex.c` | 428 | 396 | −32 |
| `system_stm32f4xx.c` | 324 | 312 | −12 |
| `gpio.c` | 100 | 96 | −4 |
| `main.c` | 208 | 204 | −4 |
| `stm32f4xx_hal_msp.c` | 44 | 40 | −4 |
| `stm32f4xx_hal_dma.c` | 2,228 | 2,224 | −4 |

### 与 armcc 对照

- 代码字节：arkc 95 TU（COMBO + `-fopt-poolshare` + `-fopt-litnarrow`）= **16,672 B**
  vs armcc 13,920 B，**1.1977×**（多 2,752 B），**仍未追上 armcc**；相对 S181 的
  17,256 B（1.2397×）又缩小一步，相对 S180 的 18,206 B 累计 −1,534 B。
- 指令数：**6,155 vs 5,625 = 1.0942×**（+530），本轮不变（只改编码宽度，不删指令）。
- 门槛：−584 B ≥ 200 B，无单元增长，判据通过；开关仍为 opt-in，默认关闭，不带旗标保持
  17,256 B 基线。

## 5. 门禁与回归

`tests/run_litnarrow_tests.py`（`make test-litnarrow`）固定：OFF IS OFF（`-fno-` 逐字节同）、
OFF/ON 总量 pin（6,155 / 17,256 / 247,934 与 6,155 / 16,672 / 247,934）、200 B 门槛、
17 个单元逐单元 pin、无增长、无指令变化、`-S` 文本 95 单元逐字节相同、其余 78 单元代码
逐字节相同、函数集合、17 个变化单元的冻结编码形态、289 个窄化站点 pin、289 站点 unicorn
逐站点单指令装载值与 32 位基线一致、`FIRE` 共享池夹具（4 个窄化站点，值 61、快照与 sp 一致）、
`reach` 超距夹具（150 窄化 + 151 宽装载保留，值 48、快照与 sp 一致）、裁剪构建 `C3900U`
与关闭时文本一致。全部 22 项检查通过。

相关回归 `test-poolshare`、`test-branch`、`test-litpool`、`test-optcombo`、`test-fullopt` 全过；
全量 `make test -j16` 完成 `MAKE_RC=0`（日志中唯一 `FAIL selftest` 为既有反例，非退出失败）。
默认关闭，不改既有测试 pin。

## 6. 限性与保留

- 只处理 `LDR rd,<label>` 字面量装载；不处理 `MOVW/MOVT`、池布局或寄存器选择。
- 站点与目标之间必须存在 `.align`（否则缩短 2 字节会使后续代码失对齐）；在 95 TU 语料上
  没有“在范围内但无对齐”的站点，因此实际未漏掉可达站点。
- 51 个超距（`>1020 B`）与 40 个 r8+ 站点保持 32 位；进一步收益需要池布局分段或
  减少 r12/高寄存器使用等其它方向，不属于本开关。
- 仍未超过 armcc（16,672 B vs 13,920 B）。
