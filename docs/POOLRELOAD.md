# S172：常量池同值装载常驻（`-fopt-poolreload`）——Best 15 臂 **6,811（−126，−1.82%）**，Best 15 + fullir + mem2reg 臂 **6,491（−112，−1.70%）**，最佳组合 **6,276（−64，1.116× armcc）**；低于 200 门槛、默认关（opt-in）；仍未追上 armcc

**结论**：常量池里同一个 `.word` 数值会在函数内多个访问点各装一次，且不同访问点往往挂着
不同的 `.Llit_*` 符号（MultiBuffer 场景下尤其明显：`LDR rD, .Llit_*` 的符号不同、值相同）。
本轮 `-fopt-poolreload` 在文本层把函数内所有字面量装载站点按加载的**数值**归组，对至少
两个合法站点、能付出代价的组分配一个空闲寄存器，在站点共同支配者（LCA）处插入一次新的
`.Llit` 装载，删掉站点装载并把读者改写为常驻寄存器；若常驻寄存器原本不在 PUSH/POP 里，
就加宽保存列表并把 `SUB/ADD sp` 立即数缩小 4×新增寄存器数，保持帧内偏移不变。
Best 15 臂 **6,937 → 6,811 条（−126，−1.82%）**、字节 **276,870 → 274,165（−2,705）**；
Best 15 + fullir + mem2reg 臂 **6,603 → 6,491 条（−112，−1.70%）**、字节 **266,933 →
264,506（−2,427）**；12 旗标推荐管线 **7,172 → 7,053（−119）**；最佳组合（stack）
**6,340 → 6,276（−64）**、字节 **261,705 → 260,284（−1,421）**。收益 **126 < 200 门槛**，
按规则默认关、opt-in；**仍未追上 armcc `-O2`（5,625 条）**：最佳组合 **6,276 / 5,625 =
1.116×，还多 651 条**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| Best 15 + `-fopt-poolreload` | **6,811** 条 / 274,165 字节（−126，−2,705 字节） |
| Best 15 + fullir + mem2reg（off） | **6,603** 条 / 266,933 字节 |
| 上者 + `-fopt-poolreload` | **6,491** 条 / 264,506 字节（−112，−2,427 字节） |
| 12 旗标推荐管线 | 7,172 → **7,053**（−119，−2,629 字节） |
| 最佳组合（stack，off） | **6,340** 条 / 261,705 字节 |
| 上者 + `-fopt-poolreload` | **6,276** 条 / 260,284 字节（−64，−1,421 字节） |
| **最大净收益** | **−126 条（−1.82%），−2,705 字节** |
| 变化单元 | Best 15：11 / 95；fullir+mem2reg：12 / 95；推荐管线：12 / 95；stack：2 / 95 |
| 增长单元 | **0**（所有臂） |
| 与 armcc `-O2`（5,625 条）比 | Best 15 1.211×；fullir+mem2reg 1.154×；推荐管线 1.254×；最佳组合 **1.116×** |
| 距 armcc 还差 | 最佳组合仍多 **651 条（+11.6%）** |
| 差分执行对照 | 触发夹具 123→120：返回值、512 字节 SRAM 快照、sp 一致；单次使用夹具逐字节同 |
| 默认 | **关**（`-fopt-poolreload` opt-in，`ARKCC_FEATURE_OPT_POOLRELOAD` 可整块裁掉；收益 126 未过 200 门槛） |

## 1. 这条 pass 做什么

`-fopt-poolreload` 是文本层整函数 pass，复用 `lv_pass` 基础设施（`keep_only == 4`）。
入口 `ark_poolreload_function` 最多跑 16 轮 `lv_pass`，直到不再变化；调用点在
`ark_keep_function` / `arm_skip_frame_opts` 之前，条件为
`g_config.enable_opt_poolreload && !fn_user_asm`：

1. **池值表**：扫描 `.Llit*` 标签及其下一行 `.word`，建立符号 → 数值表；新插入的装载
   也挂到已有同值符号或新建符号上。
2. **站点识别**：函数内 `LDR rD, .Llit_*` 站点（目标 `rD` 为 r0–r12 且不为 r6，无
   writeback、无分支/IT 约束），按 `.word` **数值**归组——不同符号只要值相同即同组。
3. **合法性与支配关系**：对每个站点做可达块 BFS 与逐行合法性扫描（`rdd`/branch/占用/
   `itwmask`/live 结束条件），不做跨分支的非法提升；支配关系迭代至多 128 轮。
4. **LCA 与插入点**：按组内合法点数降序处理；LCA 取各站点支配集的交集里最深的可达块。
   插入行 `insl` 取 LCA 块内最早的合法站点行（或块尾 `blk[lca].last`，须非 IT）。
5. **新 `.Llit` 标签**：`labpick` 只选标签行位于 `insl` 之后、且标签数不超
   `(cnt+1)*4+8+4*(nins+1) <= 3900` 的可用 `.Llit`；`LV_LAB_CAP=1024` 仅在本 pass 打开时
   放大，溢出即放弃整函数。
6. **常驻寄存器**：候选顺序 `pord = {4,5,7,8,9,10,11,12,0,1,2,3}`，`usedmask` 严格——
   body 中所有显式/隐式使用到的寄存器都排除，绝不破坏既有活跃值。若选中的是
   callee-saved 里尚未保存的寄存器：`fbytes > 0` 时要求 `cur_extra < max_extra`，
   `max_extra = (fbytes - max_end) / 4`；`fbytes == 0` 时要求
   `((npr2 + cur_extra) & 1) == 0`（栈 8 字节对齐奇偶规则），否则拒绝。
7. **改写**：在 `insl` 插入 `LDR rH, <lab>`；删除各站点装载（`pdrop`）；经 `prwn/prwf/
   prwt/prwo` 记录并在重解析后把读者改为 `rH`。帧收尾把新寄存器并进 PUSH/POP 保存列表
   （`newmask2 = pushmask2 | calmask`），`newfb2 = fbytes - 4 * nnew` 须不小于 `max_end`，
   否则检查 `((npr2 + nnew) * 4) % 8 == 0`；`SUB/ADD sp` 立即数按 4×新增寄存器数缩小。
8. **一致性校验**：改写后走 `lv_same` + `keep_swap_reg` + `lv_rebuild` 重建，任何一步
   失败即 `return 0` 放弃整函数；成功经 `pp_splice` 写回，置 `g_bk_longlist = 1` 并返回
   `changed2`。

与 S164 `-fopt-keep` 的区别：keep 按 `.Llit_n` **符号**保留首次装载、删后续同符号装载，
不跨符号、不跨块、不扩帧；poolreload 按 `.word` **数值**归组，可跨符号、可跨块提升到
LCA，代价是占用一个寄存器并可能加宽 PUSH/POP。

## 2. 合法性与边界

- **只在基址保留 / 常量池 pass 链中生效**：关开关时函数完全不调用该 pass，输出逐字节
  不变。
- **严格 usedmask**：body 内任何被使用（含隐式读）的寄存器都不会被选为 holder，
  绝不驱逐或覆盖已有值；没有空闲寄存器时整组放弃。
- **插入点必须在站点之前**：`labpick` 要求新标签行在 `insl` 之后；LCA 块内找不到合法
  插入点时拒绝。
- **帧偏移守恒**：常驻寄存器若需 push，`SUB/ADD sp` 立即数同步缩小 4 字节/寄存器，
  且新帧大小不得小于 `max_end`；`fbytes == 0` 时按奇偶规则拒绝，保证 `sp` 对齐。
- **失败即回退**：重解析/重建任一检查不过整函数不改。
- **解析缓冲修复**：既有 `slab` 标签索引由 `signed char` 改为 `short`（大函数 660 标签
  溢出会截断）；`cp_parse` 操作数窗口在 `(enable_opt_basekeep || enable_opt_poolreload)
  && g_bk_longlist` 时放宽到 95，`LV_LAB_CAP` 仅在 `keep_only == 4` 放大。未命中函数的
  解析与原先逐字节一致，既有 pin 不受影响。
- **OFF IS OFF**：Best 15 / fullir+mem2reg / 推荐 12 / best-stack 四个臂不带 flag 与带
  `-fno-opt-poolreload` 的 95 单元全部逐字节一致，并分别钉住 6,937 / 6,603 / 7,172 / 6,340。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_poolreload;`（`-fopt-poolreload`） |
| `src/config.c` | 默认 `0`；解析 `-fopt-poolreload` / `-fopt-poolreload=0/1` / `-fno-opt-poolreload`（短名 `poolreload`）；`ark_log` 打出 `opt_poolreload=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_POOLRELOAD`：`STM32_MIN` 档或 `SSA_EMIT` 被裁时 0，否则 1；`ARKCC_NEED_LV` 纳入该宏 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-poolreload is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `lv_pass(..., keep_only == 4)` 新分支；`ark_poolreload_function` 包装（最多 16 轮）；pool 值表/站点扫描/支配迭代/LCA/`labpick`/holder 选择/帧收尾/读者改写；`slab` 索引 `short`；`LV_LAB_CAP` 与 `cp_parse` 条件放宽；keep 辅助守卫扩为 `KEEP \|\| POOLRELOAD` |
| `Makefile` | `test-poolreload` 目标；已挂进 `test:` 聚合 |
| `tests/run_poolreload_tests.py` | 门禁 6 组检查（OFF IS OFF 四口径 / 钉数与逐单元 / 函数集合 / 改写形态不变量 / 2 夹具差分执行 / 裁剪构建 C3900U） |

## 4. 实测

### 4.1 Best 15 臂逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 390 | 389 | 1 |
| `stm32f4xx_hal_dma_ex.c` | 1,239 | 1,182 | 57 |
| `stm32f4xx_hal_exti.c` | 270 | 266 | 4 |
| `stm32f4xx_hal_flash.c` | 518 | 497 | 21 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 464 | 6 |
| `stm32f4xx_hal_gpio.c` | 457 | 454 | 3 |
| `stm32f4xx_hal_pwr.c` | 185 | 182 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 929 | 14 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 419 | 4 |
| `stm32f4xx_ll_utils.c` | 363 | 356 | 7 |
| `system_stm32f4xx.c` | 111 | 105 | 6 |
| **合计（95 TU）** | **6,937** | **6,811** | **126** |

11 个单元变化，无单元增长，其余 84 单元逐字节相同；变化单元函数集合不变。

### 4.2 组合臂与推荐管线

| 臂 | off | on | 省 | 字节 off → on |
|---|---:|---:|---:|---:|
| Best 15 | 6,937 | **6,811** | −126 | 276,870 → 274,165（−2,705） |
| 12 旗标推荐管线 | 7,172 | **7,053** | −119 | 285,395 → 282,766（−2,629） |
| Best 15 + fullir + mem2reg | 6,603 | **6,491** | −112 | 266,933 → 264,506（−2,427） |
| 最佳组合（stack） | 6,340 | **6,276** | −64 | 261,705 → 260,284（−1,421） |

所有口径收益在 64–126 条，**低于 200 门槛** → 默认关（opt-in），不进入推荐管线。

- fullir+mem2reg 臂 12 个变化单元：`gpio.c` 36→34、`main.c` 77→76、`cortex` 385→384、
  `dma_ex` 1239→1182、`exti` 261→257、`flash` 424→414、`flash_ex` 467→461、
  `hal_gpio` 423→422、`pwr` 172→170、`rcc` 920→905、`ll_utils` 363→356、
  `system` 111→105。
- 推荐管线 12 个变化单元：`hal.c` 223→222、`cortex` 409→408、`dma_ex` 1245→1188、
  `exti` 274→270、`flash` 524→503、`flash_ex` 486→483、`hal_gpio` 495→493、
  `pwr` 186→181、`rcc` 988→980、`rcc_ex` 425→422、`ll_utils` 384→380、
  `system` 112→102。
- 最佳组合（stack）2 个变化单元：`dma_ex` 1236→1179、`rcc` 848→841；其余 93 单元
  逐字节相同。

### 4.3 改写形态不变量

每个变化单元都通过：去掉 `LDR rD, .Llit*` 行并屏蔽寄存器名后，剩余行多重集完全相同
（body 逻辑不变）；只少了池装载行；PUSH/POP 保存列表行数不变、寄存器集合是原集合的超集；
`SUB/ADD sp` 立即数非增且差值都是 4 的倍数。

### 4.4 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时一致：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `const_chains` | 两条 if-else 链比较同一组 4 个 `0x2000F0xx` 常量 | 123 | 120 | 一致 |
| `single_use`（拒绝） | 单次池装载，入不敷出 | 54 | 54 | 逐字节相同 |

### 4.5 开关语义

- `OFF IS OFF`：四个臂（6,937、6,603、7,172、6,340）不带 flag 与带 `-fno-opt-poolreload`
  的 95 单元全部逐字节相同。
- 裁剪构建（`-DARKCC_FEATURE_OPT_POOLRELOAD=0`）：`-fopt-poolreload` 报 `C3900U` 按名拒绝；
  不带 flag 时产物与完整构建逐字节相同。

## 5. 为什么还追不上 armcc

1. **收益只有 64–126 条**：litpool、keep、immreuse 已经把同符号重复装载吸收掉，poolreload
   能拿到的跨符号同值重装剩得不多；每组提升还要付一个寄存器（可能加宽 PUSH/POP）和一次
   LCA 处的新装载。
2. **收紧的 usedmask 和帧规则很保守**：大量站点组因为 LCA 处寄存器都被占用或帧没有余量
   而拒绝；收益主要在 `dma_ex`（−57）、`flash`（−21）、`rcc`（−14）这几个大函数。
3. **剩余缺口在结构线**：最热函数 `HAL_RCC_OscConfig`、`HAL_DMA_IRQHandler` 的 MOV/LOAD
   形态，地址被取的局部对象，`HAL_RCC_GetSysClockFreq` 的 64 位局部，需要后续结构优化。
4. **最佳臂仍多 651 条（+11.6%）**：6,276 / 5,625 = 1.116×，超过 armcc 仍需更大的结构
   改动。

## 6. 复现

```bash
# 门禁（含 8 组 95 TU 对照测量、改写形态检查、差分执行与裁剪构建）
make test-poolreload
# 四臂测量脚本（本机临时目录）
python D:/AItools/tmp/s172/measure_pool.py
```

## 7. 结论

- `-fopt-poolreload` 完成常量池同值装载常驻：按 `.word` 数值归组、LCA 处插入一次新
  `.Llit` 装载、严格 usedmask 选 holder、加宽 PUSH/POP 并同步缩小 `SUB/ADD sp`；Best 15
  **6,937 → 6,811（−126，−1.82%）**，Best 15 + fullir + mem2reg **6,603 → 6,491
  （−112，−1.70%）**，推荐管线 **7,172 → 7,053（−119）**，最佳组合 **6,340 → 6,276
  （−64）**。
- 收益 126 < 200 门槛 → **默认关（opt-in）**；`OFF IS OFF` 逐字节成立，裁剪构建按名拒绝
  （C3900U），门禁 `test-poolreload` 全绿。
- **仍未超过 armcc**：最佳组合 6,276 / 5,625 = **1.116×**，还多 **651 条（+11.6%）**；
  Best 15 + fullir + mem2reg + poolreload 1.154×，推荐管线 1.254×。
