# S175：值形态内分配器、寻址模式与 ABI 物化——先冻结判据，再量上限

**结论先行**：结构线（S174）关闭后，按既定顺序把缺口拆成三条通道，在当前最佳组合
**6,156 条**（S173 后 stack 组合）基线上逐条重测，先冻结判据（§2），再量上界：

- **通道 1 分配器**：值形态全语料只剩 **1 个值**溢出（1 个函数，`HAL_RCC_OscConfig`；
  S156 当时是 0）；剩余 1 个栈机函数是 S174 已关闭的 64 位账；文本层可合并 `MOV reg,reg`
  上界 **155 条**（源死后可重命名；dest r0–r3 70 / dest callee-saved 85），而 armcc 同口径
  `mov_reg` 差仅 **+69**；`PUSH/POP` 差不是溢出（无 `lr` 的 15 对是叶函数 callee-saved 帧）
  → **155 < 200，不实现**。
- **通道 2 寻址模式**：严格剩余上界逐项为 地址折叠 **8** + 块内装载 CSE **11** + `.Llit`
  同函数重载 **35** + 移位下标 **4** + 单用立即数折叠 **21** = **79 条**（若把入口参数拷贝
  的 `MOV rD,rB→[rD]` 7 条单列则 58–79），全部低于 200 → **不实现**。
- **通道 3 ABI 物化**：184 个共有函数上可回收 **63 条**（armcc 29，净 +34）；调用点
  marshalling 后缀 **270 条**（armcc 157，+113）；尾声合并上界 **87 条**（armcc 23，净 +64；
  29 函数，最大 `HAL_RCC_OscConfig` 17、`HAL_DMAEx_MultiBufferStart_IT` 16）；单臂最大
  63 + 87 = **150 < 200**，且 S147 `CALLKEEP` 同机制实测只 **+3** → **不实现**。

三条通道**各自**低于 200 门槛；即使把所有通道的**乐观上界直接相加**（155 + 79 + 87 = 303，
未扣通道间重叠与历史塌缩率），6,156 − 303 = **5,853**，仍比 armcc 5,625 多 **228 条**（1.041×）
→ 不可能靠这三条通道追上 armcc。历史实现在同类机制上的兑现率也远低于静态上界：
`-fopt-coal2` 静态 47 实得 −20、`-fopt-keep` −60、`-fopt-immreuse` 静态 35 实得 −17、
`-fopt-poolreload` −64、`-fopt-gvn` 常量归一反而 +19；S163 估的整 IR 重写上界 380–472
落地也只有 6,465–6,557（1.149×–1.166×）。**本轮不改编译器源码、不新增开关**，把三条线
如实记录并关闭；**仍未超过 armcc**（6,156 / 5,625 = **1.094×**，差 531 条，+9.4%）。

| 量 | 值 |
|---|---:|
| 当前最佳组合（S173 后，stack，95 TU，`-O2`） | **6,156 条** / 257,636 字节 |
| armcc `-O2` 5,625（含 468 助手体；实体 5,157） | **5,625 条** |
| 比值 / 缺口 | **1.094×** / **+531 条（+9.4%）** |
| 值形态溢出（COMBO） | **1 值 / 1 函数**（`HAL_RCC_OscConfig`） |
| 通道 1 分配器上界 | **≤ 155**（可合并 `MOV`；净差 +69），< 200 |
| 通道 2 寻址模式上界 | **≤ 79**（严格逐项 8+11+35+4+21），< 200 |
| 通道 3 ABI 物化上界 | **≤ 150**（可回收 63 + 尾声 87；marshalling 270），< 200 |
| 三通道乐观并集 | **303** → 5,853，仍多 228 条（1.041×） |
| 默认 / 源码状态 | 无新开关、无源码改动；临时溢出插桩已还原并干净重建 |

## 1. 基线核对

- HEAD `209dcb6`（S174 docs only）；95 TU、`-O2`、最佳组合
  `COMBO = BEST15 + vregir/3addr/keep/coal2/immreuse/fullir/mem2reg/poolreload/cmpbase`。
- 95 TU 汇编与 S174 一致：合计 **6,156 条**、257,636 字节；解析出 212 个函数（重名
  `HAL_MspInit`×2、`HAL_RCC_DeInit`×2 保留在列表里，不按名称去重）。
- armcc 侧 `D:/AItools/tmp/s159/asm_arm/*.s`（fromelf -c 文本；过滤 `__asm__*` 助手体后
  **5,157 条**；家族归属表另 10 条杂项计 5,147）。
- 值形态普查（`ARKCC_RMEMIT_STATS=1`）：`taken 211 / left 1`，唯一 `left` 是
  `stm32f4xx_hal_rcc.c:HAL_RCC_GetSysClockFreq`（`why=64-bit`）。临时在 `backend_arm.c`
  插桩统计 `nspill` 后（已由整文件备份还原并干净重建）得到 **`spill_vals 1 / spill_fns 1`**，
  即 `HAL_RCC_OscConfig` 的 1 个值，S156 时该数为 0。

### 1.1 家族差（ark 6,156 vs arm 5,147 家族归属）

| 家族 | ark | arm | 差 |
|---|---:|---:|---:|
| load | 1,271 | 1,117 | **+154** |
| store | 637 | 572 | +65 |
| mov（imm 583/389、reg 283/214） | 866 | 603 | **+263**（imm +194、reg **+69**） |
| movw/movt | 94 | 0 | 口径差：armcc `MOV r4,#0x2000` 是 MOVW 别名，非真差 |
| push/pop | 311 | 154 | **+157** |
| logic | 600 | 390 | **+210** |
| add/sub | 231 | 302 | −71 |
| shift | 195 | 231 | −36 |
| cmp | 508 | 479 | +29 |
| cbz | 159 | 56 | **+103** |
| call | 181 | 153 | +28 |
| bx | 113 | 121 | −8 |
| bitfield | 72 | 47 | +25 |
| mvn | 26 | 4 | +22 |
| it | 26 | 0 | +26 |
| mul/div | 18 | 18 | 0 |
| branch | 813 | 873 | −60 |

## 2. 冻结判据（预注册，先于实现）

任一 pass / 改动进入推荐管线，必须同时满足（沿用 S139–S174 全部轮次的口径）：

1. **收益门槛**：95 TU 全语料净省 **> 200 条**；≤200 且 >0 时默认关 opt-in 或如实不做；
   ≤0 则记录负结论并还原。
2. **OFF IS OFF**：默认关时所有 95 TU 产物与原版**逐字节一致**。
3. **无增长**：任意单元条数不得增加（逐单元 pinned）。
4. **语义**：差分执行（ARM 解释/执行夹具）返回值、512 字节 SRAM 快照、`sp` 逐字节一致；
   失败整函数回退。
5. **可裁剪**：新开关须能由 `ARKCC_FEATURE_OPT_*` 裁剪，编进 0 时按名拒绝 `C3900U`。
6. **不虚报**：收益 <200 或未超 armcc 必须如实写；不根据旧数字推断。
7. **基线**：S173 最佳组合 6,156（`COMBO` 如上）。

## 3. 通道 1：值形态内分配器

### 3.1 溢出与帧

- 真实寄存器溢出：**1 个值在 1 个函数**（`HAL_RCC_OscConfig`）——当前分配模型在该函数上
  只差 1 个槽，其余 211 个值形态函数溢出为 0；换图着色/更多寄存器也最多省这 1 个值的
  物化（1–2 条）。
- 剩余的栈机账（`HAL_RCC_GetSysClockFreq`）已由 S174 单独关闭（≤23 条，不实现）。
- `PUSH/POP` 不是溢出：ark 函数级 `PUSH` 120 / `POP` 191（多余 `POP` 71），arm 66 / 88；
  帧拆分为 `PUSH` 105 + 无 `lr` 的叶帧 15、`POP` 176 + 15（arm 65 / 87）。无 `lr` 的 15 对
  是叶函数保存 callee-saved 寄存器，属正常帧。
- 局部 `sp` 非零访问来自局部数组/结构体槽，不是溢出账；未纳入本条上界。

### 3.2 可合并 `MOV reg,reg`

当前 `MOV reg,reg` 共 **283 条**。按 S156 式「源寄存器在此后死亡、可改读者重命名」上界：

| 分类 | 条数 |
|---|---:|
| 总计 `MOV reg,reg` | 283 |
| 上下文：入口参数拷贝 / 返回搬运 / 参数搬运 / 池拷贝 / 其他 | 75 / 60 / 51 / 17 / 17（另一维按 dest：r0–r3 70 / callee-saved 85） |
| **可合并上界（源死后可重命名）** | **155** |
| 其中 dest r0–r3（"arg"）/ dest callee-saved（"pool"） | 70 / 85 |
| 按上下文：r0–r3 其它 / pool 拷贝 / 入口拷贝 | 70 / 84 / 1 |
| armcc `mov_reg` | 214（差 **+69**） |

155 < 200；且其中 70 条 dest r0–r3 属 ABI 面、85 条 callee-saved 与下文尾声/常驻冲突。
历史实测同机制兑现：`-fopt-coal2` 静态 47 实得 −20（`docs/COAL2.md`），
`-fopt-keep` −60（`docs/KEEP.md`）。**不实现，通道关闭。**

## 4. 通道 2：寻址模式

### 4.1 访存形态（ark vs arm）

| 形态 | ark | arm |
|---|---:|---:|
| `ld_lit`（字面量池） | 380 | 391 |
| `ld_off0` / `ld_offd` | 554 / 258 | 469 / 240 |
| `ld_regoff` / `ld_regoff_shift` | 9 / 17 | 6 / 0 |
| `ld_spoff` / `ld_spoff0` | 53 / 0 | 2 / 4 |
| `st_off0` / `st_offd` | 375 / 226 | 268 / 264 |
| `st_spoff` / `st_spoff0` | 32 / 2 | 13 / 21 |
| `st_regoff` / `st_regoff_shift` | 1 / 1 | 0 / 0 |
| LDRD / STRD / LDM / STM | 0 / 0 / 0 / 0 | 5 / 6 / 2 |

形态差主要是帧偏移 `sp` 访问（`ld_spoff` 53 vs 2）与两寄存器/多寄存器装存（armcc
LDRD 5、STRD 6、LDM/STM 2，arkcc 0），但它们都受寄存器对对齐与回写合法性约束，静态
条数极小。

### 4.2 严格剩余上界

| 项 | 条数 | 口径 |
|---|---:|---|
| `ADD/SUB rD,rB,#imm → [rD]` 地址折叠 | **8** | 严格：`rD` 单用、偏移可编码；明细 `HAL_DMA_Init` 1、`HAL_DMAEx_MultiBufferStart_IT` 2、`HAL_FLASHEx_OBGetConfig` 1、`HAL_RCC_OscConfig` 3、`HAL_RCC_GetOscConfig` 1 |
| `MOV rD,rB → [rD]` | 7 | 多为入口参数拷贝，属 ABI |
| `LSL rT,rI,#n → [rB,rT]` 移位下标 | **4** | 全部在 `HAL_DMAEx_MultiBufferStart_IT` |
| 块内严格 load CSE | **11** | 同块、基址不变、无别名/易失屏障 |
| `.Llit` 同符号函数内重复装载 | **35** | 380 次装载 / 321 符号一次、16×2、5×3、3×4 |
| `MOV #imm` 单用可折叠 | **21** | 另 mem_use 80、other 19、multi 17 不计 |
| **计入门槛合计** | **79** | 8 + 4 + 11 + 35 + 21（不含 `MOV rD,rB` 7 与 mem_use/other） |

79 < 200。历史反证：`-fopt-poolreload` 同值重载常驻实得 −64（`docs/POOLRELOAD.md`），
`-fopt-immreuse` 静态 35 实得 −17（`docs/IMMREUSE.md`），S174 装载 CSE 原型 −3
（`docs/STRUCTLINE.md`）。**不实现，通道关闭。**

## 5. 通道 3：ABI 物化

### 5.1 余量（184 个共有函数，ark 5,673 vs arm 5,026）

| 项 | ark | arm | 差 |
|---|---:|---:|---:|
| calls | 163 | 142 | +21 |
| 调用点 `setup_insns` | 270 | 157 | **+113** |
| 　其中 `LDR` / `MOV` / `ALU` / `imm` / `stack` | 58 / 69 / 95 / 38 / 10 | 33 / 56 / 24 / 20 / 24 | — |
| 　平均每条调用 / 占文本 | 1.49 / 4.4% | 1.03 / 3.0% | — |
| 　有 setup 的调用 / ≥4 条 setup | 122 / 17 | 67 / 9 | — |
| 参数侧 `arg_reg` / `arg_reg_src_dead` | 77 / 32 | 57 / 22 | +20 / +10 |
| 入口参数搬运 `prologue_param_mov` / `_notlive` | 61 / 12 | 51 / 5 | +10 / +7 |
| 返回侧 `ret_mov` | 54 | 33 | +21 |
| 　`ret_mov_keepable` / `ret_mov_dead` | 13 / 3 | 0 / 2 | +13 / +1 |
| 　`ret_str_sp` / `ret_spill_reload` | 2 / 1 | 0 / 0 | +2 / +1 |
| **可回收合计** | **63** | **29** | **+34** |

### 5.2 尾声合并上界

同一函数内重复的干净尾声（`POP {...}` 或 `ADD sp,#n; POP {...}`）按（份数−1）求和：

| | ark | arm |
|---|---:|---:|
| 函数数 | 212 | 186 |
| 尾声合并上界（份数−1 求和） | **87**（29 函数） | 23（21 函数） |
| 头部函数 | `HAL_RCC_OscConfig` 17、`HAL_DMAEx_MultiBufferStart_IT` 16 | — |

### 5.3 判定

可回收 63 + 尾声 87 = **150 < 200**（marshalling 的 270 条大头是「先算进临时再搬」，
属 S158 寻址/表达式账，不重复计入）。历史上 S147 尝试「跨调用保留 r0–r3」实测 **+3**
（负收益），`-fopt-basekeep` 在当前组合上 0 触发（`docs/BASEKEEP.md`）。**不实现，通道关闭。**

## 6. 汇总：能追到多少

| 通道 | 严格/实测上界 | 说明 |
|---|---:|---|
| 分配器（可合并 MOV） | **≤ 155** | 另有溢出 1 值、S174 64 位账已关 |
| 寻址模式 | **≤ 79** | 8 + 11 + 35 + 4 + 21 |
| ABI 物化 | **≤ 150** | 63 + 87（marshalling 270 属他账） |
| **乐观并集** | **≤ 303** | 未扣重叠；6,156 − 303 = **5,853**（比 armcc 仍多 228，1.041×） |
| 历史实测对照 | −60 / −64 / −20 / −17 / +19 | keep / poolreload / coal2 / immreuse / gvn 常量归一 |
| 整 IR 重写（S163） | 6,465–6,557 | 1.149×–1.166×，上界 380–472 仍破不了 armcc |

结论：三条线**各自** < 200 门槛且并集也碰不到 5,625；依冻结判据**全部不实现**，这轮把
「值形态内分配器/寻址模式/ABI 物化」作为可量化的残余账关闭。要再逼近 armcc，需要换的
不是这三项局部机制，而是整套物化/分配模型（S158/S162/S163 已多次量化其成本）。

## 7. 复现

```bash
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
unset PYTHONHOME PYTHONPATH
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
# 基线汇编：COMPO 旗标跑 95 TU 输出到 D:/AItools/tmp/s174/base_combo/*.s
# （H.insn_count 核验合计 6,156；armcc 侧 D:/AItools/tmp/s159/asm_arm/*.s）
# 本轮全部测量脚本在 D:/AItools/tmp/s175/（临时目录，不提交）：
#   census.py/census2.py/mn.py/memforms.py    家族与访存形态表
#   bounds.py/foldstrict.py/loose.py          MOV 分类、地址折叠、块内 load CSE
#   movw.py/immfold.py                        MOVW/MOVT、单用立即数折叠
#   rmemit_stats.py/rmemit_spill.py           RMEMIT 普查与临时 nspill 插桩统计
#   abi2.py/abi4.py/abi_final.py              184 共有函数 ABI 余量与 marshalling
#   epi.py/epibound.py                        PUSH/POP 帧与尾声合并上界
```

## 8. 红线与未做事项

- 未修改编译器源码、未新增任何开关；临时 `backend_arm.c` `nspill` 插桩已从整文件备份
  `backend_arm.c.orig` 还原，`git status --porcelain src/ include/` 为空，并已干净重建
  `arkcc.exe`。工作树相对 `209dcb6` 只增加本文件与 `DEBT`/`PHICOAL` 的双语记录。
- 不修改 `tests/` 下任何用户 WIP 文件；不提交无关改动。
- 未运行全量 `make test`：本轮没有编译器源码改动，按「门禁只在改动后跑」与「不每批跑全量」
  的约定跳过；`OFF IS OFF` 由源码未改直接保证。
- 如实报告：**仍未超过 armcc**（6,156 / 5,625 = 1.094×，差 531 条，+9.4%）。
