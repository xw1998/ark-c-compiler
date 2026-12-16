# S173：比较链常量基址减法（`-fopt-cmpbase`）——Best 15 臂 **6,764（−173，−2.49%）**，Best 15 + fullir + mem2reg 臂 **6,430（−173，−2.62%）**，最佳组合 **6,167（−173，1.096× armcc）**；低于 200 门槛、默认关（opt-in）；仍未追上 armcc

**结论**：比较链 `LDR rD, .Llit_v; CMP rX, rD; BEQ/BNE` 会在每个站点重新把同一个 32 位常量
装进同一个临时寄存器。本轮 `-fopt-cmpbase` 在文本层把地址相邻、源/目的寄存器相同、目标相同的
站点合并成段；若函数 PUSH 列表里已保存了一个 body 从未引用的 callee-saved 寄存器，就选它作
holder，在 prologue 的 PUSH 后装入一个基址常量 `B`，段首站点改为
`SUB rD, rX, rH`，后续站点删掉装载，所有站点的 `CMP` 改写为 `CMP rD, #(v − B)`。
模 2^32 下 Z 标志等价，因此只改写 `BEQ`/`BNE`；`BLS` 等保持原样。PUSH/POP 列表、栈帧与
`sp` 偏移完全不动。

四个口径全部净省 **173 条**，只有 `stm32f4xx_hal_dma_ex.c` 的
`HAL_DMAEx_MultiBufferStart_IT` 变化：Best 15 **6,937 → 6,764 条（−173，−2.49%）**、字节
**276,870 → 272,801（−4,069）**；Best 15 + fullir + mem2reg **6,603 → 6,430 条（−173，
−2.62%）**、字节 **266,933 → 262,864（−4,069）**；12 旗标推荐管线 **7,172 → 6,999（−173）**、
字节 **285,395 → 281,326（−4,069）**；最佳组合（stack）**6,340 → 6,167（−173）**、字节
**261,705 → 257,636（−4,069）**。收益 **173 < 200 门槛**，按规则默认关、opt-in；**仍未追上
armcc `-O2`（5,625 条）**：最佳组合 **6,167 / 5,625 = 1.096×，还多 542 条（+9.6%）**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| Best 15 + `-fopt-cmpbase` | **6,764** 条 / 272,801 字节（−173，−4,069 字节） |
| Best 15 + fullir + mem2reg（off） | **6,603** 条 / 266,933 字节 |
| 上者 + `-fopt-cmpbase` | **6,430** 条 / 262,864 字节（−173，−4,069 字节） |
| 12 旗标推荐管线 | 7,172 → **6,999**（−173，−4,069 字节） |
| 最佳组合（stack，off） | **6,340** 条 / 261,705 字节 |
| 上者 + `-fopt-cmpbase` | **6,167** 条 / 257,636 字节（−173，−4,069 字节） |
| **最大净收益** | **−173 条（−2.62%），−4,069 字节** |
| 变化单元 | 四个臂均为 **1 / 95**（仅 `stm32f4xx_hal_dma_ex.c`） |
| 增长单元 | **0**（所有臂） |
| 与 armcc `-O2`（5,625 条）比 | Best 15 1.202×；fullir+mem2reg 1.143×；推荐管线 1.244×；最佳组合 **1.096×** |
| 距 armcc 还差 | 最佳组合仍多 **542 条（+9.6%）** |
| 差分执行对照 | 触发夹具 94→91（fullmem/stack 89→86）：返回值 20、512 字节 SRAM 快照、sp 一致；两站点夹具 62→62 逐字节同 |
| 默认 | **关**（`-fopt-cmpbase` opt-in，`ARKCC_FEATURE_OPT_CMPBASE` 可整块裁掉；收益 173 未过 200 门槛） |

## 1. 这条 pass 做什么

`-fopt-cmpbase` 是文本层整函数 pass，复用 `lv_pass` 基础设施（`keep_only == 5`）。入口
`ark_cmpbase_function` 最多跑 4 轮 `lv_pass`，调用点在 `ark_poolreload_function` 之前，
条件为 `g_config.enable_opt_cmpbase && !fn_user_asm`：

1. **合法性前缀**：与 `-fopt-poolreload` 相同的整函数合法性检查——无 `!` 写回、`BX` 只能
   是 `BX lr`、写 bit15 的指令只能是 `POP`、`bsx != 2`；第一条指令必须是 `PUSH {..., lr}`，
   每个带 `pc` 的 `POP` 保存掩码必须等于 `pushmask & ~bit(lr)`；汇编标签名长度超过 39
   直接放弃。
2. **空闲 holder**：从 `{9,6,10,11,4,5,7,8} ∩ pushmask ∩ ~usedmask` 取候选（最多 4 个），
   `usedmask` 覆盖 body 所有显式/隐式寄存器；不改 PUSH/POP、不改栈帧与 `[sp,#off]`。
3. **池值与站点识别**：扫描 `.Llit*` 标签下一行 `.word <数字>` 建立数值表，并按 token
   边界统计每个标签的引用次数；识别地址相邻的三连站点
   `LDR rD, .Llit_*; CMP rX, rD; BEQ/BNE`，要求中间没有别的指令、`CMP` 后没有标签夹入、
   `CMP` 行是 `class A`（`la[CMP] & bit(dest) == 0`）、`sr != d`，三行都通过
   `lv_same` 逐行校验。
4. **合并段**：同 `dest`、同 `src` 且段间只有非指令、无引用标签（`cbref == 0`）的相邻
   站点合并成段；候选基址标签必须位于 prologue 之后且 PC 相对可达
   `(cnt+2)*4 + 8 + 4*(CB_MAX_HOLD+1) <= 3900`；对段内每个站点检查
   `cb_modimm_ok(v − base)`（8-bit 旋转立即数）；按未覆盖段的 `Σ(len−1)` 贪心选基址，
   `gain >= 2` 才采纳。
5. **改写**：prologue 的 PUSH 之后插入每个基址一条 `LDR rH, <lab>`；每段首站点
   `LDR rD, .Llit` 改成 `SUB rD, rX, rH`，后续站点 `LDR` 删除，各站点 `CMP rX, rD`
   改成 `CMP rD, #(v − B)`；`BEQ`/`BNE` 原样保留。经 `pp_splice` 写回，置
   `g_bk_longlist = 1` 返回改动数。

## 2. 合法性与边界

- **只改 `BEQ`/`BNE`**：`SUB rD, rX, rH` 计算模 2^32 的差，`CMP rD, #diff` 的相等性与
  `CMP rX, #v` 等价（Z 相同）；无符号大小比较（`BLS`/`BHS` 等）会因借位不保持顺序，绝不
  改写，站点扫描阶段只接受 `BEQ`/`BNE`。
- **holder 绝不覆盖活值**：候选只来自已保存且 body 未引用的 callee-saved 寄存器；没有则
  整函数放弃。PUSH/POP、`SUB/ADD sp` 与帧内偏移一字不改。
- **立即数必须可编码**：`cb_modimm_ok` 逐个验证 `v − B` 是 ARM 8-bit 旋转立即数，否则该
  基址不覆盖此段。
- **失败即回退**：任一合法性/重解析/`lv_same` 检查不通过返回 0，整函数逐字节不变。
- **OFF IS OFF**：Best 15 / fullir+mem2reg / 推荐 12 / best-stack 四个臂不带 flag 与带
  `-fno-opt-cmpbase` 的 95 单元全部逐字节一致，并分别钉住 6,937 / 6,603 / 7,172 / 6,340。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_cmpbase;`（`-fopt-cmpbase`） |
| `src/config.c` | 默认 `0`；解析 `-fopt-cmpbase` / `cmpbase`（含 `=0/1` / `-fno-`）；`ark_log` 打出 `opt_cmpbase=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_CMPBASE`：`STM32_MIN` 档或 `SSA_EMIT` 被裁时 0，否则 1；`ARKCC_NEED_LV` 纳入该宏 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-cmpbase is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `lv_pass(..., keep_only == 5)` 新分支；`cb_modimm_ok`；空闲 holder 选择、池值表/引用计数、站点与段识别、贪心基址选择、prologue 基址装载与 `SUB`/`CMP #imm` 改写；`ark_cmpbase_function` 包装（最多 4 轮）；`LV_LAB_CAP`/`cp_parse` 条件与 keep 辅助守卫扩为 `POOLRELOAD \|\| CMPBASE` |
| `Makefile` | `test-cmpbase` 目标；已挂进 `test:` 聚合 |
| `tests/run_cmpbase_tests.py` | 门禁 6 组检查（OFF IS OFF 四口径 / 钉数与逐单元 / 函数集合 / 改写形态不变量 / 2 夹具差分执行 / 裁剪构建 C3900U） |

## 4. 实测

### 4.1 逐单元与逐臂

只有 `stm32f4xx_hal_dma_ex.c` 的 `HAL_DMAEx_MultiBufferStart_IT` 变化，其余 94 个单元
逐字节相同，无单元增长，函数集合不变：

| 臂 | 该单元 off | 该单元 on | 全语料 off | 全语料 on | 字节 off → on |
|---|---:|---:|---:|---:|---:|
| Best 15 | 1,239 | 1,066 | 6,937 | **6,764** | 276,870 → 272,801 |
| 12 旗标推荐管线 | 1,245 | 1,072 | 7,172 | **6,999** | 285,395 → 281,326 |
| Best 15 + fullir + mem2reg | 1,239 | 1,066 | 6,603 | **6,430** | 266,933 → 262,864 |
| 最佳组合（stack） | 1,236 | 1,063 | 6,340 | **6,167** | 261,705 → 257,636 |

四个口径的净收益都是 −173，**低于 200 门槛** → 默认关（opt-in），不进入推荐管线。

### 4.2 改写形态不变量

变化单元在每个臂都满足：

- PUSH/POP 列表、`SUB/ADD sp` 立即数、标签集合、分支行、`.word` 常量完全不变；
- 去掉被改写的四类行（池 `LDR`、三寄存器 `SUB`、`CMP #imm`、`CMP reg,reg`）后，屏蔽寄存器
  名剩余 body 多重集完全相同；
- 池 `LDR` **291 → 58**，三寄存器 `SUB` **0 → 60**，立即数 `CMP` **5 → 240**，寄存器
  `CMP` **260 → 25**；新增的 235 个立即数 `CMP` 全部是可编码 modified immediate；
- PUSH 后新增两条基址装载（`LDR r9, .Llit_3_0_2`、`LDR r6, .Llit_3_0_6`），`r9`/`r6`
  在原 off body 中除 PUSH/POP 外从未出现，正是 pushpop 为 8 字节对齐补入的空闲槽。

与 `-fopt-poolreload` 组合时，stack 臂 MultiBuffer 从 1,236 降到 1,063（单独 cmpbase），
再叠加 poolreload 为 **1,059**（多 −4）。

### 4.3 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时一致：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `compare_runs` | 真实调用迫使 PUSH 有空闲槽；两组各 3 个同结果比较（`0x4002004x..68`） | 94（fullmem/stack 89） | 91（fullmem/stack 86） | 一致（返回值 20） |
| `two_site_pair`（拒绝） | 只有一段 2 站点，收益 1 低于门槛 2 | 62 | 62 | 逐字节相同 |

### 4.4 开关语义

- `OFF IS OFF`：四个臂（6,937、6,603、7,172、6,340）不带 flag 与带 `-fno-opt-cmpbase` 的
  95 单元全部逐字节相同。
- 裁剪构建（`-DARKCC_FEATURE_OPT_CMPBASE=0`）：`-fopt-cmpbase` 报 `C3900U` 按名拒绝；
  不带 flag 时产物与完整构建逐字节相同。

## 5. 为什么还追不上 armcc

1. **收益集中在单个函数**：全语料只有 `HAL_DMAEx_MultiBufferStart_IT` 同时具备三个条件——
   PUSH 里有 body 未用的 callee-saved 槽（pushpop 对齐补位）、连续 ≥3 个同源同目的同结果
   比较站点、各站点与某个基址的差都是 8-bit 旋转立即数；它一个函数贡献 −173，其余 94 个
   单元为 0。
2. **holder 条件很紧**：不改帧意味着只能用“已保存但闲置”的寄存器；普通函数 PUSH 里的每个
   寄存器几乎都被 body 使用，只能放弃。若允许扩帧并同步缩小 `SUB/ADD sp`，覆盖会变广，
   但需要像 poolreload 一样处理帧/奇偶校验，当前按保守路线留作后续。
3. **同结果分组限制**：只有相邻且真值目标相同的三连比较才能形成 ≥3 站点段；返回不同值的
   if-else 链被编译器拆成独立 `MOV`/`B` 块，站点不连续，无法合并。
4. **剩余缺口在结构线**：最热函数 `HAL_RCC_OscConfig`、`HAL_DMA_IRQHandler` 的 MOV/LOAD
   形态，地址被取的局部对象，`HAL_RCC_GetSysClockFreq` 的 64 位局部，仍需更大的结构改动。
5. **最佳臂仍多 542 条（+9.6%）**：6,167 / 5,625 = 1.096×，超过 armcc 仍需结构与分配模型
   的进一步变化。

## 6. 复现

```bash
# 门禁（四臂 95 TU 对照测量、改写形态检查、差分执行与裁剪构建）
make test-cmpbase
# 四臂测量脚本（本机临时目录）
python D:/AItools/tmp/s173/measure_cmp.py
```

## 7. 结论

- `-fopt-cmpbase` 完成比较链常量基址减法：利用 PUSH 中已保存且 body 未用的寄存器常驻
  基址，段首 `SUB`、后续站点删 `LDR`、`CMP` 改成立即数；四个口径均净省 **173 条（−4,069
  字节）**，Best 15 **6,937 → 6,764（−2.49%）**，Best 15 + fullir + mem2reg **6,603 →
  6,430（−2.62%）**，推荐管线 **7,172 → 6,999**，最佳组合 **6,340 → 6,167**。
- 收益 173 < 200 门槛 → **默认关（opt-in）**；`OFF IS OFF` 逐字节成立，裁剪构建按名拒绝
  （C3900U），门禁 `test-cmpbase` 全绿，无单元增长。
- **仍未超过 armcc**：最佳组合 6,167 / 5,625 = **1.096×**，还多 **542 条（+9.6%）**；
  Best 15 + fullir + mem2reg + cmpbase 1.143×，推荐管线 1.244×。
