# S168：S8b 虚拟寄存器版值形态 IR 重写（`-fopt-vregir`）——Best 15 臂 **6,724（−213，−3.07%）**，比 `-fopt-3addr` 再多 **−9**；仍追不上 armcc（差 1,052 条）

**结论**：`docs/IRVREG.md` §10 落地顺序的第 ⑤ 项本轮写出来了（`-fopt-vregir`，值形态
三地址 RMIR 上的虚拟寄存器版 pass，位于 `rme_dce` 之后、CFG 表与活跃区间之前）。它是
S167 `-fopt-3addr` 的超集：在地址/宽常量保留、纯计算编号之上，**为虚拟寄存器层打开
S167 的使用数门槛（`u > cnt+2` 不再整组跳过）**，并新增 **`r3_gvn_hoist`：把没有支配关系、
分居兄弟分支的同一纯计算提升到两者最深的共同支配者（LCA）**，同一层还接回 S139 的
`rme_gvn` 与 `rme_gvn_loads`（装载 CSE 全语料 **0 命中**，如实记录）。

在 95 TU / Best 15 臂的 6,937 条基线上，`-fopt-vregir` 单独 **6,724 条 / 272,621 字节，
净省 213 条（−3.07%）**，比同臂 `-fopt-3addr` 的 6,733 **再多省 9 条**；与
`-fopt-3addr -fopt-keep -fopt-coal2 -fopt-immreuse` 叠加到 **6,677 条（−260，−3.75%）**，
其中 vregir 的增量是 **−11**。**仍是远低于「S163 投影的 380–472」的兑现**，原因见 §4：
S164–S167 已把可兑现通道吃掉大半，窄常量合并是负收益，装载 CSE 0 命中，跨分支纯计算提升
在真实代码里只再省 1 条。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| `-fopt-vregir`（Best 15 臂） | **6,724** 条 / 272,621 字节 |
| **净收益（Best 15 臂）** | **−213 条（−3.07%），−4,249 字节** |
| 同臂 `-fopt-3addr`（S167） | 6,733 条 / 272,804 字节（−204） |
| **vregir 相对 3addr 增量** | **−9 条**（`flash` −5、`rcc` −4，其余单元逐字节同） |
| `vregir + 3addr + keep + coal2 + immreuse` | **6,677** 条（6,688 → 6,677，vregir 增量 **−11**） |
| 变化单元（vs 基线） | **14 / 95**（其余 81 单元逐字节一致），增长单元 0 |
| 12 旗标推荐管线（参考口径） | 7,172 → 7,000（**−172，−2.40%**）；相对 3addr 的 7,002 只再 **−2** |
| 与 armcc `-O2`（5,625 条）比 | Best 15 臂 1.233× → **1.195×**；全 7 开关 6,677 = **1.187×**；推荐管线 1.275× → **1.244×** |
| 距 armcc 还差 | Best 15 臂全 7 开关仍多 **1,052 条（+18.7%）** |
| 差分执行对照 | 4 个触发夹具 74→71 / 87→84 / 76→73 / 71→70 + 1 个拒绝夹具逐字节同；返回值、512 字节 SRAM 快照、sp 一致 |
| 默认 | **关**（`-fopt-vregir` opt-in，`ARKCC_FEATURE_OPT_VREGIR` 可整块裁掉）；推荐管线增量 −2，远未过 200 门槛 |

## 1. 这条 pass 做什么

S167 `-fopt-3addr` 已经在值形态三地址 RMIR 上做了两件事：class A 地址/宽常量保留（有支配者
改名、无支配者提升到 LCA 块首、`u > cnt+2` 整组跳过），class B 纯计算支配者 GVN。
`-fopt-vregir` 在同一个 `rme_3addr` 入口里以 `vreg` 标志分叉：

1. **class A 使用数门槛对 vregir 取消**：`if (!vreg && u > (long long)cnt + 2)` 仍整组跳过；
   vregir 下不再因「uses 比定义多」而放弃提升。S167 的门槛是为了控制文本层 remat 回退，
   而虚拟寄存器层由分配器按 `F.rm*` 预算决定重建，放开的代价由现成 remat 机制承担。
   实测单独把 3addr 的门槛去掉：6,733 → 6,725（−8），vregir 全量 6,724 即这项 −8 再加
   纯计算提升 −1。
2. **新增 `r3_gvn_hoist`（跨分支纯计算提升）**：S139/S167 的编号只把重复计算折到**支配它的**
   定义上；同一计算出现在两个兄弟分支里没有任何一条支配另一条，各付一次。`r3_gvn_hoist`
   在 `r3_gvn` 之后按 (op, aux, val, src0, src1)（`+ & | ^` 可交换）分组，组内若有支配关系则
   交回原规则，否则求所有组员块支配集的交集，取支配者最多的块作 LCA；要求 **操作数在 LCA
   插入点已经可用**（操作数定义的块支配 LCA，或同块且在插入点之前；负 slot 拒绝），然后
   新建一个 vreg（`nv++`，上限 8192）插到 LCA 块首第一个非 `LABEL/PARAM/GETARG/PHI` 指令前，
   原站点全部变 `RM_NOP`，读者改指新值。只移动**纯、不陷落**的操作：`RM_ALU`（排除
   `DIV/MOD`）、`RM_ALU1`、`RM_TRUNC`，不搬访存，所以搬到没算过它的路径上执行也不可观察。
3. **接回 S139 的 GVN 与装载 CSE**：`rme_gvn`、`rme_gvn_loads` 在
   `vregir || (gvn && !3addr)` 时调用（early-return 条件同步放宽）。实测**装载 CSE 全语料
   0 命中**（`dma.c` 的重复装载大多是 `aux=65536`（`IR_AUX_VOLATILE`）或地址 vreg 不同，
   块内重复已由 `sse_opt` 吃掉），保留在虚拟寄存器链路里但不产生收益。
4. **接管 `addrkeep`**：与 3addr 一样，vregir 开时跳过 `rme_addrkeep`（其逻辑已在内）。

## 2. 合法性与边界

- **只在值形态路径**：`rme_3addr` 位于 `ark_rmemit_function` 的
  `if (enable_opt_3addr || enable_opt_vregir)`，在 `rme_dce` 之后、`F.ins/tgt/bstart` 建表前；
  入口有 `nv > 8192 || n > 20000` 的硬上限（超限不走值形态），新 vreg 也守住 8192。
- **支配性、可达性、插入点**：沿用 S167 的块范围、fall-through/后继、BFS 可达性与支配位图；
  不可达块不参与分组；LCA 无插入点（块空）整组跳过。
- **操作数可用性**：`r3_hoist_safe` 只放行纯计算；插入前逐个检查 src0/src1 的定义块支配 LCA
  或同块更早，任一不满足整组回退到「只分组不提升」。
- **调度等价**：新 def 写到独立 vreg，原定义置 `RM_NOP`，读者（`src[]` 与 `args[]`）改指；
  不改块数、不重排其它指令、不删除函数。
- **保守放弃**：块范围越界、分支目标找不到块、条件分支无 fall-through、分配失败时返回 −1，
  调用方放弃值形态回到原有路径。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_vregir;`（放在 `enable_opt_3addr` 之后） |
| `src/config.c` | 默认 `0`；解析 `-fopt-vregir` / `-fopt-vregir=0/1` / `-fno-opt-vregir`（短名 `vregir`）；`ark_log` 打出 `opt_vregir=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_VREGIR`：`STM32_MIN` 档或 `3ADDR/GVN/SSA_EMIT` 任一被裁时 0，否则 1（定义块放在 `ARKCC_FEATURE_OPT_BOT2` 之后，避免引用后定义的宏） |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-vregir is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `R3Hoist` 扩展 aux/nsrc/src0/src1；新增 `r3_hoist_safe`、`r3_gvn_hoist`；`rme_3addr` 内 `vreg` 标志、class A 门槛仅对非 vregir 生效、`r3_gvn` 后调用 `r3_gvn_hoist`、splice 补齐字段；GVN/loads 调用条件与 early-return 放宽；`addrkeep` 让位 |
| `Makefile` | `test-vregir` 目标；已挂进 `test:` 聚合 |
| `tests/run_vregir_tests.py` | 门禁 5 组检查（OFF IS OFF / 钉数 / 14 单元逐单元 / 函数集合 / 4 触发 + 1 拒绝夹具差分执行 / 裁剪构建 C3900U） |

辅助函数：`r3_hoist_safe`、`r3_gvn_hoist`（其余复用 S167 的 `r3_*`）。

## 4. 实测

### 4.1 Best 15 臂逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `gpio.c` | 45 | 42 | 3 |
| `main.c` | 88 | 78 | 10 |
| `stm32f4xx_hal_cortex.c` | 390 | 387 | 3 |
| `stm32f4xx_hal_dma.c` | 1015 | 1015 | 0（文本变） |
| `stm32f4xx_hal_exti.c` | 270 | 257 | 13 |
| `stm32f4xx_hal_flash.c` | 518 | 497 | 21 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 456 | 14 |
| `stm32f4xx_hal_gpio.c` | 457 | 446 | 11 |
| `stm32f4xx_hal_pwr.c` | 185 | 178 | 7 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 158 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 867 | 76 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 398 | 25 |
| `stm32f4xx_ll_utils.c` | 363 | 346 | 17 |
| `system_stm32f4xx.c` | 111 | 101 | 10 |
| **合计** | **6,937** | **6,724** | **213** |

14 个单元变化，无单元增长，其余 81 单元逐字节相同。相对 S167（6,733）只有
`stm32f4xx_hal_flash.c`（502→497）和 `stm32f4xx_hal_rcc.c`（871→867）两个单元再变，
合计再省 9 条。

### 4.2 组合臂与推荐管线

| 臂 | 指令 | 相对上一行 |
|---|---:|---:|
| Best 15 臂 | 6,937 | — |
| + `-fopt-3addr` | 6,733 | −204 |
| + `-fopt-vregir`（单独） | 6,724 | −213（较 3addr −9） |
| Best 15 + `3addr keep coal2 immreuse` | 6,688 | −249 |
| Best 15 + `vregir 3addr keep coal2 immreuse` | **6,677** | **−260**（较 6,688 −11） |
| 12 旗标推荐管线 | 7,172 | — |
| + `-fopt-3addr` | 7,002 | −170 |
| + `-fopt-vregir` | **7,000** | **−172**（较 3addr −2） |

推荐管线口径 vregir 只再省 2 条，仍远低于 200 条门槛，按「收益 >200 才进推荐管线」规则
**默认关、只作 opt-in**。Best 15 全 7 开关 6,677 相对 armcc 5,625 仍多 **1,052 条（1.187×）**，
**没有超过 armcc**。

### 4.3 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时一致：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `sibling_const` | 兄弟分支重复宽常量 | 74 | 71 | 一致 |
| `addr_sibling` | 兄弟分支重复全局地址 | 87 | 84 | 一致 |
| `multi_use` | 多条 if 链共用常量 | 76 | 73 | 一致 |
| `pure_hoist` | 两分支同算 `((x+y)<<3)`、`x+0x1234567` | 71 | 70 | 一致（`r3_gvn_hoist` 触发） |
| `plain`（拒绝） | `sum` 循环，无候选 | 56 | 56 | 逐字节相同 |

### 4.4 开关语义

- `OFF IS OFF`：Best 15 臂不带 flag 与带 `-fno-opt-vregir` 的 95 单元全部逐字节相同，仍为
  6,937 条 / 276,870 字节。
- 裁剪构建（`-DARKCC_FEATURE_OPT_VREGIR=0`）：`-fopt-vregir` 报 `C3900U` 按名拒绝；不带 flag
  时产物与完整构建逐字节相同。
- 与 `-fopt-3addr` 可同时传（结果同 vregir 单独：6,724）；vregir 逻辑上是 3addr 超集。

## 5. 为什么只有 −9，而不是 S163 的 380–472

1. **S164–S167 已经吃掉前几项**：keep（−60）、coal2（−20）、immreuse（−17）、3addr（−204）
   合计 −301，S163 的 380–472 账里能用现有值形态 RMIR 兑现的通道（字面量/基址保留、拷贝、
   重复立即数、部分地址/常量重装）已经落地；vregir 是在 3addr 之上的**增量**，所以只有 −9。
2. **窄常量合并是负收益（已撤销）**：试过让 class A 也接收窄 `RM_MOVI`，Best 15 臂反而
   6,937 → 7,253 / 7,244 / 7,190（不同变体都变差）。原因：窄常量本来单 def 单 use 会被
   `rme_constprep` 折进立即数，合并成共享 vreg 后多 use 无法折叠，反而多占寄存器和 `MOV`。
   最终保持 S167 的「只收宽 `MOVI` 与地址」规则。
3. **装载 CSE 全语料 0 命中**：`rme_gvn_loads` 在 95 TU 上没有一次合并；重复装载要么是易失
   访存（`IR_AUX_VOLATILE`），要么地址 vreg 不同；块内重复已被 `sse_opt` 处理。
4. **跨分支纯计算提升受窄常量 vreg 分裂限制**：`r3_same_b` 比较的是操作数 vreg 编号，兄弟
   分支里同一个窄立即数（如 `MOV #37`）各自物化成不同 vreg，于是同一条计算 key 不相同；
   只有操作数是参数、宽常量（已被 class A 合并）等共享 vreg 时才分组成功。因此真实语料里
   它只再省 1 条（夹具 `pure_hoist` 71→70 能稳定看到它触发）。
5. **bot2 的双形态选择放大局部回退**：值形态不是所有函数都胜出，`bot2` 对每个函数取值形态与
   栈机形态较短者；任何让值形态局部变差的改动都会直接抬高总数（窄常量实验就是这么变差的）。

## 6. 复现

```bash
# Best 15 臂：基线 / 3addr / vregir / 组合
python -X utf8 D:/AItools/tmp/s163/arm.py s168_base
python -X utf8 D:/AItools/tmp/s163/arm.py s168_3     -fopt-3addr
python -X utf8 D:/AItools/tmp/s163/arm.py s168_v     -fopt-vregir
python -X utf8 D:/AItools/tmp/s163/arm.py s168_v5    -fopt-vregir -fopt-3addr -fopt-keep -fopt-coal2 -fopt-immreuse
# 12 旗标推荐管线
python -X utf8 D:/AItools/tmp/s167/m12.py rec12
python -X utf8 D:/AItools/tmp/s167/m12.py rec12_v -fopt-vregir
# 门禁
make test-vregir
```

## 7. 结论

- S8b 虚拟寄存器版 IR 重写已实现为 `-fopt-vregir`：Best 15 臂 **6,724（−213，−3.07%）**，
  相对 S167 再省 **9**；与 keep/coal2/immreuse/3addr 叠加到 **6,677（−260）**。
- **仍未超过 armcc**：全 7 开关 6,677 / 5,625 = **1.187×**，还多 **1,052 条**；推荐管线口径
  7,000 / 5,625 = **1.244×**。
- 推荐管线增量只有 −2，远低于 200 门槛 → **默认关、opt-in**；`OFF IS OFF` 与裁剪构建
  拒绝（C3900U）均成立，门禁 `test-vregir` 全绿。
