# S187：宽比较立即数提升与比较链偏移归一化（`-fopt-cmphoist`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S186 `-fopt-reg16b` 之后，95 TU 代码字节为 **15,820 B**（6,095 指令；armcc `-O2`
13,920 B，仍差 1,900 B / 1.1365×）。语料中最大的单一宽指令区块来自
`stm32f4xx_hal_dma_ex.c` 的 `HAL_DMAEx_MultiBufferStart_IT`：HAL 宏展开出大量
指针范围比较链，每条链先 `SUB r7, r4, r9/r6` 再做 4 个立即数相等比较：
`CMP r7,#0 / #1024 / #96 / #1120`（`#0`/`#96` 已是 2 B 窄形态）以及
`SUB r7,r4,r9` 后的 `CMP r7,#48 / #1072 / #144 / #1168`。其中
`#1024`×40、`#1120`×40、`#1072`×20、`#1168`×18 共 118 条宽 `CMP r7,#imm`
（472 B），立即数只有 4 个不同取值。

Thumb 编码里 `CMP rD, rX`（`rD` 为低寄存器 r0..r7，`rX` 为任意寄存器）是 2 B；
把频繁出现的宽比较立即数常驻到一个闲置寄存器，站点 `CMP rD,#imm`（4 B）即可改为
`CMP rD,rX`（2 B），每站省 2 B，初始化只需一条 `MOVW`（4 B）。为用最少的空闲
寄存器覆盖全部 4 个常数，先把 `#48` 链首比较归一化为 `SUBS r7,r7,#48`（与
`CMP` 同宽 2 B、除零标志外的条件标志完全一致），链内常数全部平移 −48，于是
`#1072/#1168` 变成 `#1024/#1120`，只需 2 个常驻寄存器。

本批新增一个文本层 pass（`-fopt-cmphoist`），固定顺序执行 N（比较链偏移归一化）
与 H（宽比较立即数提升），继续把 95 TU 代码字节向 13,920 B 压。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、`ASM_ARM + COMMON + BASE + COMBO + -fopt-poolshare +
-fopt-litnarrow + -fopt-lowtmp + -fopt-boolbr + -fopt-reg16 + -fopt-reg16b`
为 **OFF 臂**（S186 ON 臂：6,095 指令 / 15,820 代码字节 / 245,993 文本字节）；
**ON 臂** = OFF 臂 + `-fopt-cmphoist`。主口径为 `-c` 功能对象 `ARKOBJ2`
偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与
   推荐配置列表。任何臂都不允许出现单元代码字节增长；函数集合不变；N 不改变
   指令条数与站点宽度，H 只增加常驻寄存器的 `MOVW` 初始化指令（每个常数 +1 条），
   预注册预期 95 TU 指令数以三臂实测为准，目标是 6,095→6,097。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-cmphoist` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S186 ON 臂（6,095 / 15,820 / 245,993）逐字节
   相同；不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下两类改写（固定顺序 N→H），
   未命中行逐字节保留：
   - **N 比较链偏移归一化**：识别同一低寄存器 `rD` 的相等比较链——相邻指令模式
     `CMP rD,#k` 紧跟 `BEQ/BNE`（CMP 与分支位于同一基本块、中间无标签），下一条
     指令仍是同一 `rD` 的 `CMP rD,#k'`，且分支与下一条 CMP 之间的标签都**不被
     本函数任何分支引用**；链长 ≥2，首项 `1 ≤ k1 ≤ 255`，后续所有 `k_i ≥ k1`。
     要求链中每条分支之后 `rD` 不活跃（`rg_analyse` 的 `la` 位不置位）。改写为：
     首站 `CMP rD,#k1` → `SUBS rD, rD, #k1`（2 B；减法结果与标志与 CMP 完全
     相同），后续各站 `CMP rD,#k_i` → `CMP rD, #(k_i-k1)`。
   - **H 宽比较立即数提升**：只对满足以下条件的函数生效——函数首条指令是唯一的
     `PUSH {..., lr}` 帧保存；所有返回都是 `POP {..., pc}`；函数中不含 `IT*`、
     `BX` 或写 pc 的 `MOV`/`LDM`。候选常驻寄存器为 r4..r11 中：
     * 已在帧 PUSH 与所有 `POP-pc` 中出现、且不出现在任何其他指令中的（已保存未用）；
     * 或整个函数完全不出现、可加入帧 PUSH 与所有 `POP-pc` 的（加入后经
       `rg_width` 确认 PUSH/POP 宽度不增长）。
     统计函数内 4 B 宽 `CMP rD,#k`（`rD` 为低寄存器，`0 ≤ k ≤ 65535`）按常数
     分组的站点数 c；收益 `2c-4>0` 的常数按收益降序、常数升序贪心选入空闲寄存器，
     最多选满空闲寄存器个数。被选站点改为 `CMP rD, rX`（2 B）；在帧 PUSH 之后
     插入 `MOVW rX, #k`（4 B，不改标志）；新增寄存器在帧 PUSH 的 `lr` 前与所有
     `POP-pc` 的 `pc` 前加入。
4. **语义**：可执行夹具覆盖两类规则的正例与负例：
   - N 正例：`CMP rD,#48` 链后接 `#1072/#144/#1168`，链后 `rD` 不活跃，改写后
     各次相等命中分支与原结果相同；`#0` 开头的链（k1=0）不被改写；
   - N 负例：链后 `rD` 仍活跃、链中有被引用的标签、首项 >255、分支条件非
     `BEQ/BNE`；
   - H 正例：函数有已保存未用/可加保存的空闲寄存器，重复宽比较立即数被提升，
     返回值不变；
   - H 负例：空闲寄存器在正文被使用、PUSH/POP 宽度会增长、函数含 `BX` 返回、
     常数只出现 1 次（收益 ≤0）时不改写；
   两臂（OFF/ON）返回值、512 字节 SRAM 快照、sp 一致；95 TU 全部编译通过。
5. **裁剪**：`-DARKCC_FEATURE_OPT_CMPHOIST=0` 时 `-fopt-cmphoist` 按名拒绝
   （`C3900U`），不带旗标产物与全量构建的 `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S186 ON 产物 `out.s` 模拟 + 真实汇编复核）

在 S186 ON 的 95 单元 `out.s` 上按上述 N→H 规则做文本模拟，并用与 `-c` 相同的
完整旗标重新汇编核对 `code_len`：

| 规则 | 命中 | 说明 | 预期 |
|---|---:|---|---:|
| N 比较链归一化 | 19 条链 | 全部在 `HAL_DMAEx_MultiBufferStart_IT`：17 条完整 `48/1072/144/1168` + 2 条截断链；`48/1072/144/1168` → `SUBS #48 / 1024 / 96 / 1120` | 0 B（同宽，使 H 只需 2 个寄存器） |
| H 宽比较提升 | 116 站点 | 常数 `1024` 59 站（r10）、`1120` 57 站（r11）；`1072`、`1168` 各 1 站留存 | −116×2 + 2×4 = −224 B |
| **组合（N→H）** | 1 函数 / 1 单元 | `stm32f4xx_hal_dma_ex.c` 重新汇编 `code_len` 2,916 → 2,688 B（含 4 B 对齐差） | **−228 B** |

其余 94 单元没有任何函数的宽 `CMP` 常数收益（2c−4）>0，模拟逐字节不变。
按模拟口径，ON 为 **15,592 B**（6,097 指令 / 疑似 245,903 文本字节），相对
armcc 13,920 B = **1.1201×**（+1,672 B），仍**未超过 armcc**；以三臂实测为准。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_CMPHOIST` 自包含
文本层 pass `ark_cmphoist_function(AsmBuffer *b, int from)`，仿 S185/S186 的函数
行切片/重建结构。共享分析工具守卫 `#if ARKCC_FEATURE_OPT_REG16 ||
ARKCC_FEATURE_OPT_REG16B` 扩展为 `|| ARKCC_FEATURE_OPT_CMPHOIST`，S185/S186 自身
实现守卫不变。

- `cmph_apply_N(&L, &changed)`：`rg_analyse` 后按上述链模式筛选并改写首站
  `SUBS` 与后续常数平移；需要引用标签集合（遍历全函数分支经 `rg_target_label`
  收集目标名），只允许跨越未被引用的 `.L` 标签；
- `cmph_apply_H(&L, &changed)`：重新 `rg_analyse`，按函数约束挑选空闲寄存器与
  常数，替换命中站点并构造新行数组（在帧 PUSH 后插入 `MOVW` 行、改写帧 PUSH/
  `POP-pc` 列表），重建函数文本；
- 仅在 `changed` 时重建该函数文本 buffer，未命中行原样搬运。

配置接线（照 S186 范本）：`ARKCC_FEATURE_OPT_CMPHOIST`（`ARKCC_PROFILE_STM32_MIN`
或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、`enable_opt_cmphoist`（默认 0）、
`-fopt-cmphoist`/`-fno-opt-cmphoist`（`src/config.c` 的 `opt-cmphoist`/`cmphoist`）、
`src/main.c` 裁剪 `C3900U` 按名拒绝、`Makefile` 的 `test-cmphoist`
（`tests/run_cmphoist_tests.py`）并入 `test` 列表；默认关。

调用点：`codegen_arm` 文本 pass 链中 `ark_reg16b_function` 之后
（`g_config.enable_opt_cmphoist && !fn_user_asm`），`ark_cbz_prune_function` 之前。

## 5. 实测结果

待实现后回填。

## 6. 门禁与回归

待实现后回填。
