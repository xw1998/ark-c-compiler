# S174：结构线预注册与上限实测——剩余栈机函数、值形态热点（`HAL_DMA_IRQHandler` / `HAL_RCC_OscConfig`）、装载 CSE 原型

**结论先行**：本轮先纠正一个前提——S155 列的「剩余 8 个栈机函数」已被 S169 `-fopt-fullir`
（含 IRQ / 间接调用 / 64 位部分）与 S170 `-fopt-mem2reg` 吸收进值形态；当前 95 TU 上
`ARKCC_RMEMIT_STATS=1` 普查只剩 **1 个** `rmemit left`：
`stm32f4xx_hal_rcc.c:HAL_RCC_GetSysClockFreq`（`ir=113 rmir=0 why=64-bit`，79 条）。
`HAL_DMA_IRQHandler` 与 `HAL_RCC_OscConfig` 早已是值形态（`rmemit taken`），所以结构线
要做的不是「把它们纳入值形态」，而是「值形态内的残余结构差距」：最后 1 个 64 位栈机
函数的方案，以及值形态热点函数的装载 CSE / 寻址质量。

按先冻结判据、再实测的顺序（判据见 §2，冻结值沿用全部既有轮次）：

- **方案 A（64 位值形态）**：只影响 `HAL_RCC_GetSysClockFreq` 一个函数；逐条可省项合计
  **≤ 23 条**（死初始化 4 + `sp` 帧/槽 15 + helper 搬移 ~8，保守 15–23），远低于 200 门槛
  → **不实现**，只把设计、上限与历史反证（S152 混合 64 位实测该函数 84→109）留档。
- **方案 B（值形态装载 CSE 原型）**：复用 S139 `-fopt-gvn` opt-in，在 `rme_gvn` / `rme_gvn_loads`
  上做常量归一、易失读不杀、GVN 后 DCE 的原型：全语料最佳组合 **6,156 → 6,153（−3）**，
  `HAL_DMA_IRQHandler` **240 → 237（−3）**，`HAL_RCC_OscConfig` **414 → 421（+7，反而增）**。
  远低于 200 → **不纳入管线，源码已全部还原**（不新增开关，`OFF IS OFF` 逐字节成立）。
- **量化「能追到多少」**：当前最佳组合 6,156 / armcc 5,625 = **1.094×（差 531 条）**；
  结构线可兑现上界 ≈ 3 + 23 = **26 条（约缺口的 5%）**，即使全部拿到也只有 ~6,130
  （仍 1.090×，差 ~505 条）→ **结构线关闭**，缺口在值形态内的寄存器压力、寻址模式与
  ABI 物化，不在「还有栈机函数」或「热点还没值形态」。

| 量 | 值 |
|---|---:|
| 当前最佳组合（S173 后，stack，95 TU，`-O2`） | **6,156 条** / 257,636 字节（加 `-fopt-poolreload`） |
| armcc `-O2` 5,625（含 468 助手体） | **5,625 条** |
| 比值 / 缺口 | **1.094×** / **+531 条（+9.4%）** |
| 值形态普查（`ARKCC_RMEMIT_STATS`） | **taken 211 / left 1 / why=64-bit** |
| 方案 A 上限（单函数） | ≤ **23 条**（保守 15–23），**不实现** |
| 方案 B 实测（全语料） | **−3 条**（6,156→6,153），**不实现，已还原** |
| 结构线合计上界 | ≤ **26 条**（≈ 缺口的 5%），**低于 200 门槛** |
| 增长单元（方案 B 原型） | `stm32f4xx_hal_exti.c` **+15**、`stm32f4xx_hal_rcc.c` +1（原型净仍 −3） |
| 默认 / 源码状态 | 无新开关；原型代码已还原到 `02cbe3d` 工作树 |

## 1. 事实核对：剩下的不是 8 个栈机函数

S155（`docs/RMECOV.md`）当时的 8 个栈机函数以 `MOV r6, sp` 判定，包含 `HAL_DMA_IRQHandler`
与各 IRQ / 64 位函数。S169 `-fopt-fullir` 放行 IRQ、间接调用、64 位混合值后，S170 又把
`rme_slotize` 提前，随后 S173 的最佳组合上：

- 全语料 **没有任何 `MOV r6, sp` 形式的栈机帧函数**（逐 TU 汇编 grep 为 0）；
- `ARKCC_RMEMIT_STATS=1` 扫 95 TU：`taken 211 / left 1`，唯一 `left` 是
  `HAL_RCC_GetSysClockFreq`，`why=64-bit`（IR 里的 `IR_64BINARY aux=0x111` 64 位乘、
  `aux=0x112` 64 位除与 `TRUNC 32`，见 `ark_rmir_build` 的 `:64BINARY` 分支只放行常量
  `TOK_SHR`）；
- `HAL_DMA_IRQHandler`、`HAL_RCC_OscConfig` 的 `rmemit` 状态都是 `taken`，已经是值形态。

| 函数（S173 最佳组合） | 当前条数 | armcc 对照 | 差距 | 当前形态 |
|---|---:|---:|---:|---|
| `HAL_DMA_IRQHandler` | 240 | 171 | +69 | 值形态（`rmemit taken`） |
| `HAL_RCC_OscConfig` | 414 | 336 | +78 | 值形态（`rmemit taken`） |
| `HAL_RCC_GetSysClockFreq` | 79 | — | — | 栈机（`rmemit left why=64-bit`） |

## 2. 冻结判据（预注册，先于实现）

任一结构 pass / 改动进入推荐管线，必须同时满足（沿用 S139–S173 全部轮次的口径）：

1. **收益门槛**：95 TU 全语料净省 **> 200 条**；≤200 且 >0 时默认关 opt-in 或如实不做；
   ≤0 则记录负结论并还原。
2. **OFF IS OFF**：默认关时所有 95 TU 产物与原版**逐字节一致**。
3. **无增长**：任意单元条数不得增加（逐单元 pinned）。
4. **语义**：差分执行（ARM 解释/执行夹具）返回值、512 字节 SRAM 快照、`sp` 逐字节一致；
   失败整函数回退。
5. **可裁剪**：新开关须能由 `ARKCC_FEATURE_OPT_*` 裁剪，编进 0 时按名拒绝 `C3900U`。
6. **不虚报**：收益 <200 或未超 armcc 必须如实写；不根据旧数字推断。
7. **基线**：S173 最佳组合 6,156（`COMBO = BEST15 + vregir/3addr/keep/coal2/immreuse/fullir/mem2reg/poolreload/cmpbase`）。

## 3. 方案 A：最后 1 个 64 位栈机函数迁入值形态

### 3.1 设计

需要 `ark_rmir_build` 与 `rme_eligible` 补齐 64 位值形态的 IR 建模：

- `IR_64BINARY` 的 `TOK_MUL` / `TOK_DIV` / `TOK_MOD`（`aux=0x111/0x112`）映射为双 vreg 对
  （lo/hi）与 helper 调用序列 `__aeabi_lmul`（2 字入参→2 字返回）与
  `__aeabi_uldivmod`（4 字入参 lo/hi/d d0/d1 → `{quot_lo, quot_hi, rem_lo, rem_hi}`，
  本函数只用 `r0` 商低 32 位）；`TRUNC 32` 取 lo；
- 64 位局部槽（`IR_AUX_SLOT64`）在 `mem2reg` 路径需拆成两个 32 位值或保留一对槽；
- helper 调用的 ABI 参数布局 `r0..r3` 与返回值 `r0/r1` 需在 RM_CALL 的 `args` 中按
  `rm_call_words` 记账，双字返回占 `(val >> 32) & 1` 位（当前 `IR_CALL` 64 位返回位直接拒）。

### 3.2 逐条可省项与上限

当前 `HAL_RCC_GetSysClockFreq`（79 条）中与值形态直接相关的部分：

| 项 | 条数 | 说明 |
|---|---:|---|
| 死初始化 `MOV r0,#0; STR [sp,#8/#16/#24]` | 4 | 3 个局部变量初值从未被读 |
| `sp` 帧/槽（含 `SUB/ADD sp,#36` 与 3 写 3 读槽） | 15 | 槽上共 8 `STR r0`、2 `STR r11`、3 `LDR`、1 `SUB`、1 `ADD`；值形态可去槽与帧（仍可能受寄存器压力保留个别溢出） |
| helper 结果搬移 `MOV r5,r0; MOV r7,r1` + 重装 `MOV r0,r5; MOV r1,r7` | 8 | 2 个 helper 站点 × 每站 4 条；`__aeabi_lmul` 的返回值已在 `r0/r1`，可直接作为下一调用入参 |
| **合计上限** | **≤ 23（保守 15–23）** | 仅 1 个函数，低于 200 门槛两个数量级 |

历史反证：S152（`docs/RMIR64.md`）曾做过混合 64 位值形态，全语料实测 **−79**，但该函数
自身因 helper ABI 展开 **84 → 109（+25，变慢）**，已撤回。本轮估算的收益方向与 S152 一致：
模型补齐的成本大于该函数可省条数，**不实现**。

## 4. 方案 B：值形态热点函数的装载 CSE 原型

### 4.1 现状形态

- `HAL_DMA_IRQHandler`（240）：`LDR 77 / MOV 30 / STR 23 / AND 15 / CBZ 14 / LSL 11 / ORR 11 /
  CMP 10`；有 **8 个**回调调用点呈
  `LDR r0,[r4,#off]; CBZ r0,L; LDR r12,[r4,#off]; MOV r0,r4; ORR r12,r12,#1; BLX r12`，
  第二次字段装载与第一次同址；同块重复字段装载（基址不变）静态计数 **8**。
- `HAL_RCC_OscConfig`（414）：`LDR 89 / MOV 35 / CMP 34 / AND 28 / B 25 / STR 25 / BL 24`；
  重复装载（`[r11,#0]`×16、`[r2,#0]`×10 等）几乎全是 `RCC->CR/CFGR/PLLCFGR` 的
  `IR_AUX_VOLATILE` 外设 MMIO 访问，按 C 语义不能合并；同块重复字段装载静态计数 **0**。

### 4.2 原型改动（临时，已还原）

在 `src/backend/arm/backend_arm.c`（CRLF，先整文件备份）临时打补丁，复用已有 opt-in
`-fopt-gvn`：

1. `rme_gvn` / `rme_gvn_loads` 建立 `RM_MOVI` 常量表，`rme_gv_veq` 让常量操作数按
   **数值**比较而非 vreg 编号（修复跨块 `ALU(base, #off)` 与 `LOADIDX` 索引常量各块
   不同 vreg 导致 `rme_gv_lsame` 永不相等）；
2. `rme_gv_kmask`：`IR_AUX_VOLATILE` 只对写类（`RM_STORE*`/`RM_CALL`/`RM_BFLDS`）算杀，
   易失**读**不再杀非易失装载（候选 `rme_gv_lcand` 本就不含易失装载）；
3. 在 `rme_gvn`/`rme_gvn_loads` 调用后补跑一次 `rme_dce`（折掉重复装载后遗留的死 `MOVI`）。

### 4.3 实测（95 TU，最佳组合 ± `-fopt-gvn`）

| 臂 | 全语料条数 | 相对 S173 基线 | `HAL_DMA_IRQHandler` | `HAL_RCC_OscConfig` | `HAL_RCC_GetSysClockFreq` |
|---|---:|---:|---:|---:|---:|
| S173 基线 `COMBO` | **6,156** | — | 240 | 414 | 79 |
| 原型 `COMBO`（无 gvn，仅常量归一 + DCE） | 6,175 | **+19** | 240 | 425（+11） | 79 |
| 原型 `COMBO + -fopt-gvn` | **6,153** | **−3** | **237（−3）** | **421（+7）** | 79 |

结果解释（为什么只有 −3）：

- DMA 的 8 处回调双重装载确实被折掉了（第二次 `LDR r12,[r4,#off]` 变成 `MOV r12,r0`），
  恰好抵消 8 条；另外产生 `MOV r1,#17` 等索引常量残留与跨块延长活跃区间，净 **−3**。
- OscConfig 上跨块装载折叠把地址/值拉长到多臂，寄存器压力上升，反而 **+7**。
- 仅开常量归一的 `rme_gvn`（无 gvn）就 **+19**（`hal_exti` +15、`hal_rcc` +9、`hal_dma` +6）
  ——跨块共享计算的定义延长 live range 的代价超过节省。

### 4.4 判定

原型最大 **−3 < 200**，且含增长单元，按 §2 判据**不进入推荐管线**，源码与配置全部还原；
本轮不新增 `-fopt-*` 开关，不进入 `make test` 聚合门禁。

## 5. 「能追到多少」汇总

| 结构线通道 | 实测 / 上界 | 依据 |
|---|---:|---|
| 方案 B 装载 CSE + 常量归一（全语料） | **−3（实测）** | §4.3 |
| 方案 A 最后一个 64 位栈机函数值形态 | **≤ −23（估）** | §3.2 |
| 8 个旧栈机函数迁移 | **已兑现（S169/S170，不再是账）** | §1 |
| 值形态热点寄存器压力 / 寻址 / ABI 物化 | 不可由结构 pass 单独拿，需重做分配模型 | S156/S158/S162 |
| **结构线可兑现合计** | **≤ ~26 条** | 6,156 → ~6,130（1.090×，仍差 ~505） |

结论：**结构线已到边界**；要再逼近 armcc 5,625 需要的是值形态内分配器/寻址模式/ABI 物化
的深层改动（S156/S158/S162 已多次量化其成本），不是继续迁移栈机函数或加装载 CSE。

## 6. 复现

```bash
# 基线（最佳组合九旗标 COMBO）
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
unset PYTHONHOME PYTHONPATH
# 测量脚本：tests/run_chainfold_tests.py 提供的 corpus_units()/insn_count()
# 目标函数条数：按 label 到 .size 之间的非 .loc/.cfi  Instruction 行计数
# 形态普查：ARKCC_RMEMIT_STATS=1 arkcc.exe <flags> -S <tu.c>，统计 rmemit taken/left
```

## 7. 红线与未做事项

- 不修改 `tests/` 下任何用户 WIP 文件；不提交无关改动。
- 未实现方案 A（64 位 MUL/DIV 值形态），未新增任何开关；工作树相对 `02cbe3d` 只增加本
  文档与 `docs/DEBT.md` / `docs/PHICOAL.md` 的双语记录。
- 未运行全量 `make test`：本轮没有编译器源码改动（原型已还原），按「门禁只在改动后跑」
  与「不每批跑全量」的约定跳过；`OFF IS OFF` 由源码还原直接保证。
- 如实报告：**仍未超过 armcc**（6,156 / 5,625 = 1.094×）。
