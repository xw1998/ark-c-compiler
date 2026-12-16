# S181：TU 级字面量池共享（`-fopt-poolshare`）

**状态**：已实现、默认关闭（opt-in）、已加门禁；95 TU 字节口径从 **18,206 B 压到 17,256 B**
（**−950 B，−5.22%**），仍为 armcc 13,920 B 的 **1.2397×**，未超过 armcc。

## 1. 冻结判据（实现前，读数后不改）

在 95 TU 语料、`BASE + COMBO`（`-c` 代码字节为主口径，指令数、文本字节为参考）上：

1. **门槛**：`-fopt-poolshare` 相对关闭臂总代码字节至少省 **200 B**，且无单元增长、
   指令数不变、函数集合不变；否则不采纳。
2. **OFF IS OFF**：不加旗标与加 `-fno-opt-poolshare` 逐字节相同，并与 S180 基线
   18,206 B / 6,155 条 / 257,397 文本字节一致。
3. **形态**：只允许旧池块删除/保留、`LDR rX, .Llit_*` 改写为共享池标签、文末追加共享池；
   正文其余行逐行不变，每站点寄存器不变，值/链接标记（`.arkdataw` / `.arkdatasymw NAME`）
   必须一致，共享池无重复身份，旧块要么整块保留且其站点不变，要么整块删除无悬挂引用。
4. **语义**：可执行夹具两臂返回值、512 B SRAM 快照、sp 一致；含 marker 的字面量保持等价；
   >4,095 B 的 TU 确实有超距站点保留旧块并仍正确运行。
5. **裁剪**：`-DARKCC_FEATURE_OPT_POOLSHARE=0` 时 `-fopt-poolshare` 按名拒绝（`C3900U`），
   不带旗标产物与全量构建逐字节一致。

## 2. 为什么是它

S181 对 11 个旗标变体做了去一测量（95 TU `-c` 字节）：`no_mem2reg` 18,470、`no_cmpbase` 18,482、
`no_widepool` 18,636 抖动最大，说明常量物化/池化仍是最大宗；而 `-fopt-litpool` 只做**函数/分组级**池，
同一 32 位常量（外设基址、掩码、全局地址）在每个函数各存一份：原 17 个 TU 共 388 个池词，按
`(值, marker 类型, marker 符号)` 去重后仅 190 个身份，重复约 198 词。池词 4 B/个，合并直接省代码字节，
且不改任何指令。Python 原型先验证了方向（17 TU、0 增长），才开始写 C。

## 3. 实现

`src/backend/arm/backend_arm.c` 新增文本层 TU 级 pass `ark_poolshare_text(AsmBuffer *)`，
在 `codegen_arm()` 所有函数/文本 pass 结束后、`return buf.buf;` 前调用（仅
`g_config.enable_opt_poolshare && buf.len > 0`）：

- **门槛与裁剪**：`ARKCC_FEATURE_OPT_POOLSHARE`（默认 1，STM32 profile 或未开 `-fopt-litpool`
  时裁成 0）；`include/config.h`、`src/config.c`（`-fopt-poolshare` / `-fno-opt-poolshare`）、
  `src/main.c`（裁剪构建报 `C3900U`）、`Makefile` 加 `test-poolshare`。
- **识别**：逐行解析 TU 文本；旧池块由 `.align 4` + 可选 marker（`.arkdataw` kind 6 /
  `.arkdatasymw NAME` kind 15）+ `.Llit_*:` + `.word 0x........` 组成；引用是 `LDR rX, .Llit_*`。
  遇到 `.section` / `.data` / `.bss` / `.rodata`、未知指令/指示符、异常 `LDR`、重复 `.Llit_`
  符号或残留 `.Llit_ps_` 一律放弃并保持原文不动。
- **去重身份**：`(value, marker kind, marker name)`。不同 `.arkdatasymw` 名字即使烘焙值都是 0
  也绝不合并；marker 随词一起搬到共享池并保留原顺序种类。
- **可达性固定点**：对每个站点用保守上界估计 PC 相对距离（普通指令 4 B，`LDR rX, =sym`
  8 B，`.align n` 上界 n，`.word` 4 B×数量等；下界 2 B/指令），超过 `PS_REACH = 4090`
  的站点不移动，并将其原**整块**旧池标记保留；随后重算共享池大小与布局直到不再有站点被剔除。
  全部剔除（无可移动站点）或没有池时原样返回。
- **重建**：保留行原样输出；可移动 `LDR` 改写为 `LDR rX, .Llit_ps_<k>`；所有被改写的旧池块删除；
  文末追加一个 `.align 4` 共享池，仅包含仍被使用的身份（marker + `.Llit_ps_<k>:` + `.word`）。
  失败路径全部释放临时内存，原文逐字节不变。

## 4. 95 TU 实测（COMBO，16 线程，0 编译错误）

| 臂 | 指令 | 代码字节（95 TU） | 文本字节（参考） |
|---|---:|---:|---:|
| OFF（默认） | 6,155 | 18,206 | 257,397 |
| `-fno-opt-poolshare` | 6,155 | 18,206 | 257,397（与 OFF 逐字节同） |
| `-fopt-poolshare` | 6,155 | **17,256** | 247,934（−9,463） |
| Δ | 0 | **−950（−5.22%）** | −9,463 |

17 个 TU 文本发生变化，其中 15 个代码字节下降（表见下）；另 2 个（`gpio.c` 100→100、
`stm32f4xx_hal_msp.c` 44→44）仅标签重定向与对齐抵消，代码字节中性。其余 78 个 TU 文本逐字节不变，
80 个 TU 代码字节逐字节不变。**无单元增长、无单元指令数变化、函数集合不变。**

| 单元 | OFF B | ON B | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal_dma_ex.c` | 3,156 | 2,964 | −192 |
| `stm32f4xx_hal.c` | 794 | 688 | −106 |
| `stm32f4xx_hal_rcc.c` | 2,482 | 2,396 | −86 |
| `stm32f4xx_hal_flash.c` | 1,100 | 1,020 | −80 |
| `stm32f4xx_hal_flash_ex.c` | 1,268 | 1,192 | −76 |
| `stm32f4xx_hal_pwr.c` | 564 | 488 | −76 |
| `stm32f4xx_hal_cortex.c` | 1,132 | 1,060 | −72 |
| `stm32f4xx_hal_rcc_ex.c` | 1,200 | 1,140 | −60 |
| `stm32f4xx_ll_utils.c` | 1,064 | 1,004 | −60 |
| `stm32f4xx_hal_exti.c` | 748 | 700 | −48 |
| `stm32f4xx_hal_pwr_ex.c` | 472 | 428 | −44 |
| `stm32f4xx_hal_gpio.c` | 1,290 | 1,248 | −42 |
| `system_stm32f4xx.c` | 328 | 324 | −4 |
| `main.c` | 210 | 208 | −2 |
| `stm32f4xx_hal_dma.c` | 2,230 | 2,228 | −2 |

### 与 armcc 对照

- 代码字节：arkc 95 TU（COMBO + `-fopt-poolshare`）= **17,256 B** vs armcc 13,920 B，
  **1.2397×**（多 3,336 B），**仍未追上 armcc**（比 S180 的 18,206 B / 1.3078× 缩小了差距）。
- 指令数：**6,155 vs 5,625 = 1.0942×**（+530），本轮不变（池共享只用既有 LDR，不删指令）。
- 门槛：−950 B ≥ 200 B，无单元增长，判据通过；开关仍为 opt-in，默认关闭，不带旗标保持
  18,206 B 基线。

## 5. 门禁与回归

`tests/run_poolshare_tests.py`（`make test-poolshare`）固定：OFF IS OFF（含 `-fno-` 逐字节同）、
OFF/ON 总量 pin 与 15 单元逐单元 pin、无增长/无指令变化、函数集合、全部 95 单元的改写形态
（正文 mask 一致、LDR 寄存器/值/marker 一致、共享池居文末且无重复、无悬挂旧标签、保留块完整）、
共享常量夹具与 marker 夹具执行一致、>4,095 B 距离夹具保留旧块且执行一致（151 个保留块）、
裁剪构建 `C3900U` 与关闭时文本一致。全部 21 项检查通过。
本轮只新增该测试目标；默认关闭，不改既有测试 pin。

## 6. 限性与保留

- 只处理纯 `.text` TU；含其他 `.section`/数据/调试段的 TU 保守跳过（实现上拒绝并返回原文）。
- 可达性用保守上界，站点距文末共享词超过 4090 B 时保留原块，因此长 TU 不能全部共享；
  固定点迭代保证不做错误移动。
- 池共享不改指令数，也不做跨函数常量物化消除；仍未超过 armcc。
