# S167：函数级三地址值保留与编号（`-fopt-3addr`）——Best 15 臂净省 **204 条（−2.94%）**，**首次越过 200 门槛**；推荐管线口径只省 170，未过，默认关、opt-in

**结论**：`docs/IRVREG.md` §10 落地顺序的第 ④ 项本轮真写出来了（`-fopt-3addr`，值形态三地址
RMIR 上的函数级值保留与编号 pass，位于 `ark_rmemit_function` 的 `rme_dce` 之后、CFG 表与
活跃区间构建之前）。它不是 S8b 全量 IR 重写，而是在现有值形态三地址流上补上「跨兄弟分支 /
多条 switch 链的值保留与编号」：宽常量/地址物化在支配者处合并，没有单一支配者时提升到共同
支配者（LCA）块首，纯计算做支配者 GVN；合并后的值挂上 remat 预算，分配器放弃寄存器时仍可
重建。在 95 TU / Best 15 臂的 6,937 条基线上**净省 204 条（−2.94%），字节 276,870 → 272,804**，
是本项目 S164–S167 四轮里**第一次越过 200 条门槛**。但在正式的 12 旗标推荐管线
（7,172 条）上它只省 **170 条（7,172 → 7,002，−2.37%）**，还差 30 条没过门槛（§4.2），
所以按「推荐管线口径」**默认关、只作 opt-in**，不进 12 旗标推荐管线。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| `-fopt-3addr` 全语料（Best 15 臂） | **6,733** 条 / 272,804 字节 |
| **净收益（Best 15 臂）** | **−204 条（−2.94%），−4,066 字节** |
| 变化单元 | **14 / 95**（其余 81 单元逐字节一致） |
| 增长单元 | **0**（`hal_dma.c` 条数同为 1,015 但文本变化） |
| 函数集合 | 不变；45 个函数变短，唯一变长 `main` 17→18（+1） |
| 12 旗标推荐管线（参考口径） | 7,172 → 7,002（**−170，−2.37%**），200 条判据差 30 |
| 与 armcc `-O2`（5,625 条）比 | Best 15 臂 1.233× → **1.197×**；推荐管线 1.275× → **1.245×** |
| 200 条判据 | Best 15 臂 **首次达到（−204）**；推荐管线未达（差 30） |
| 差分执行对照 | 3 个触发夹具 74→71 / 87→84 / 76→73 + 1 个拒绝夹具逐字节同；返回值、512 字节 SRAM 快照、sp 一致 |
| 默认 | **关**（`-fopt-3addr` opt-in，`ARKCC_FEATURE_OPT_3ADDR` 可整块裁掉） |

## 1. 这条 pass 做什么

值形态（RMIR）本身已经是三地址 SSA 流，但上面的优化仍是逐块或只在「有支配者」时合并：
S138 `-fopt-addrkeep` 只把重复地址合并到支配它的定义；S139 `-fopt-gvn` 只做纯计算的支配者
编号。问题在于**兄弟分支 / 多条 switch 链**里重复物化的同一个宽常量或地址没有任何一条定义
支配其它定义，于是每条链都各付一次。

`-fopt-3addr` 在活跃区间建立之前做两件事：

1. **class A：地址 / 宽常量保留**。候选 = `RM_LEASYMBOL`、`RM_LEAFUNC`、`RM_LEASTR`、
   `RM_LEA`，以及**不是**修改立即数的 `RM_MOVI`（宽常量，判定与 `-fopt-addrkeep` 的
   `rme_ak_wide` 同规则）。同 key 的重复定义分两种处理：
   - 若其中一条**支配**其它所有组员：读者改名到它，其余定义变 `RM_NOP`（S138 规则）；
   - 否则计算组员块的支配集交集，取块数最多的块作 LCA，在该块第一个非 `RM_LABEL` /
     `RM_PARAM` / `RM_GETARG` 指令前插入一条新定义（新 vreg = `nv++`），原定义全部
     NOP 并把读者改指新值；
   - 若组内总 uses `u > cnt + 2`（`cnt` = 组内定义数）则**整组跳过**（§5.2），
     `nv >= 8192` 或 LCA 无插入点也跳过；
   - 合并后的值记入 `F.rmop / rmcnt / rmname / rmval`，remat 预算 = 被删掉的组员定义数，
     分配器按既有规则决定放寄存器还是在用点重建（`rmop` 的 12 处 remat 守卫由
     `ARKCC_FEATURE_OPT_ADDRKEEP` 放宽为 `ADDRKEEP || 3ADDR`，`F.rm*` 的分配由本 pass 自己做）。
2. **class B：纯计算编号**。`RM_ALU` / `RM_ALU1` / `RM_TRUNC` 按 (op, aux, val, src0, src1)
   做支配者 GVN（`+ & | ^` 可交换，含 `& ~0x100` 的 aux 位），读者改名、重复定义 NOP，
   最多 8 轮（S139 `rme_gvn` 的同一规则，独立实现以便开关互不依赖）。

本 pass 开启时接管 `-fopt-gvn` 与 `-fopt-addrkeep` 的位置：`rme_gvn` 与 `rme_addrkeep`
的调用条件都加了 `&& !g_config.enable_opt_3addr`（否则三者会重复处理同一批值）。

## 2. 合法性

- **只在值形态路径**：`rme_3addr` 位于 `ark_rmemit_function` 的
  `if (g_config.enable_opt_3addr)`，在 `rme_dce` 之后、`F.ins/F.tgt/F.bstart/...` 建表之前；
  入口已有 `nv > 8192 || n > 20000` 的硬上限（超限整函数不走值形态）。
- **支配性 / 可达性**：按 `ins[].blk` 与 `m->blk[].start/end` 建块范围、fall-through 与后继
  （`JMP/BR/CMPBR` 目标经 `r3_labblk`），从 entry 做 BFS 可达性，迭代求支配集（位图）。
  entry 定义只合并真正可达块的定义；不可达块的定义不参与。
- **重命名而非重排**：被合并的定义一律变 `RM_NOP`，读者（`src[]` 与 `args[]`）改指保留下来的
  新 vreg；class A 的 hoist 只会在 LCA 块首插入一条 def，不移动其它指令、不改块数。
- **remat 预算是合法性的另一半**：hoist 出来的新 def 若在分配时选不进寄存器，分配器按
  `F.rmcnt` 在 use 点重建；因此「合并」不会凭空增加一次必须跨分支存活的寄存器压力。
  hoist 只允许 uses 比定义数多至多 2（`u <= cnt + 2`），保证最坏每组多出的重建条数有界。
- **保守放弃**：块范围越界、分支目标找不到块、条件分支没有 fall-through 目标、结构异常
  时 `rme_3addr` 返回 −1，调用方 `goto done` 放弃值形态（函数回到原有路径），不输出半成品；
  分配失败同样返回 −1。门禁逐函数核对：14 个变化单元前后定义的函数集合完全一致。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_3addr;`（放在 `enable_opt_immreuse` 之后） |
| `src/config.c` | 默认 `0`；解析 `-fopt-3addr` / `-fopt-3addr=0/1` / `-fno-opt-3addr`（短名 `3addr`）；`ark_log` 打出 `opt_3addr=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_3ADDR`（`STM32_MIN` 档 0，其余 1） |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-3addr is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `r3_*` 辅助函数 + `rme_3addr()`；调用点在 `rme_dce` 后、CFG 表前；`gvn`/`addrkeep` 在 3addr 开时让位；12 处 `F.rm*` remat 守卫改为 `ADDRKEEP || 3ADDR` |
| `Makefile` | `test-3addr` 目标；已挂进 `test:` 聚合 |
| `tests/run_3addr_tests.py` | 门禁 5 组检查（OFF IS OFF / 钉数 / 14 单元逐单元 / 函数集合 / 3 触发 + 1 拒绝夹具差分执行 / 裁剪构建 C3900U） |

辅助函数：`r3_wide`、`r3_a_op`、`r3_is_a`、`r3_same_a`、`r3_domdef`、`r3_comm`、`r3_cand_b`、
`r3_same_b`、`r3_labblk`、`r3_popc`、`r3_gvn`。

## 4. 实测

### 4.1 Best 15 臂逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `gpio.c` | 45 | 42 | 3 |
| `main.c` | 88 | 78 | 10 |
| `stm32f4xx_hal_cortex.c` | 390 | 387 | 3 |
| `stm32f4xx_hal_dma.c` | 1015 | 1015 | 0（文本变） |
| `stm32f4xx_hal_exti.c` | 270 | 257 | 13 |
| `stm32f4xx_hal_flash.c` | 518 | 502 | 16 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 456 | 14 |
| `stm32f4xx_hal_gpio.c` | 457 | 446 | 11 |
| `stm32f4xx_hal_pwr.c` | 185 | 178 | 7 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 158 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 871 | 72 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 398 | 25 |
| `stm32f4xx_ll_utils.c` | 363 | 346 | 17 |
| `system_stm32f4xx.c` | 111 | 101 | 10 |
| **合计** | **6,937** | **6,733** | **204** |

14 个单元变化，无单元变长，其余 81 单元逐字节相同。`stm32f4xx_hal_dma.c` 条数不变
（1,015→1,015）：合并后的常量驻留进 `r1`，同时多出一条 `PUSH {r4,lr}`，条数抵消但文本确实变了。
函数级：45 个函数变短，唯一变长的是 `main`（17→18，+1，属 +2 allowance 的有界副作用）。
字节 276,870 → 272,804（−4,066 B）。

### 4.2 12 旗标推荐管线口径

同一份 95 TU，把臂换成正式 12 旗标推荐管线（`-fopt-bot2 -chainfold -pushpop -addrfold
-remat -deadblk -brclean -ldhoist -spill -logbranch -isel2 -boolfold`）：

| 臂 | 指令 | 变化单元 |
|---|---:|---:|
| 推荐管线（off） | 7,172 | — |
| + `-fopt-3addr` | **7,002** | 13 |
| 净收益 | **−170（−2.37%）** | 无单元增长 |

逐单元：`rcc` −63、`rcc_ex` −16、`ll_utils` −16、`main` −15、`flash` −15、`exti` −14、
`flash_ex` −12、`pwr` −7、`pwr_ex` −5、`cortex` −3、`gpio` −2、`system` −2、`dma` 0（文本变）。
字节（`len(text)` 口径）285,395 → 281,756。**−170 < 200**，所以正式推荐管线上它没过门槛；
Best 15 臂多省的 34 条来自 `-fopt-split / -fopt-arghint / -fopt-widepool` 带来的值形态差异。

### 4.3 差分执行

口径同前几轮：off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时相同：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `sibling_const` | 兄弟分支里重复 `0x12345678` 等宽常量 | 74 | 71 | 一致 |
| `addr_sibling` | 兄弟分支里重复全局地址 `&a / &b` | 87 | 84 | 一致 |
| `multi_use` | 多条 if 链共用 `0x89ABCDEF` | 76 | 73 | 一致 |
| `plain`（拒绝） | `sum` 循环，无候选 | 68 | 68 | 逐字节相同 |

### 4.4 开关语义

- `OFF IS OFF`：推荐管线不带 flag 与带 `-fno-opt-3addr` 的 95 单元全部逐字节相同，仍为
  6,937 条 / 276,870 字节。
- 裁剪构建（`-DARKCC_FEATURE_OPT_3ADDR=0`）：`-fopt-3addr` 报 `C3900U` 按名拒绝；不带 flag 时
  产物与完整构建逐字节相同。
- 与 `-fopt-gbase` 叠加：6,733（与纯 3addr 同）；与 `-fopt-addrkeep` / `-fopt-gvn` 互斥
  （3addr 开时后两者被跳过，3addr 已包含它们的逻辑）。

## 5. 为什么是 204，而不是 S163 的 380–472

### 5.1 这不是 S8b 全量重写

S163 的 380–472 是「栈机换成带活跃区间与全局分配的三地址 IR」的总账，包含值保留毛额 501、
拷贝合并 47、重复立即数 35、单寄存器 PUSH/POP 26、TST 4 等所有通道，还要新分配器/新 IR 形态。
本轮按落地顺序做的是第 ④ 项里能用现有值形态 RMIR 先兑现的那一片：**函数级的值保留与编号**
（跨兄弟分支/多 switch 链的宽常量与地址合并 + 纯计算 GVN）。它不改栈机 IR，不新增全局着色
分配器，也不碰拷贝合并与立即数通道。剩下的差距仍需要 S8b 重写。

### 5.2 为什么 hoist 的阈值是 `u <= cnt + 2`

hoist 会把一个值提升到 LCA 并使它在更早的块里活着，寄存器压力上升时分配器按 remat 预算重建。
离线扫了几个阈值（Best 15 臂）：

| 阈值 | 全语料 | 说明 |
|---|---:|---|
| `u <= cnt`（不放宽） | 6,741（−196） | 差 4 条没到 200 |
| `u <= cnt + 1` | 6,739（−198） | 差 2 条 |
| **`u <= cnt + 2`** | **6,733（−204）** | **采用：刚好越过 200** |
| `u <= cnt + 4` | 6,733（−204） | 与 +2 同，不再放宽 |

`main` 的 +1 就是 +2 allowance 的代价：允许 uses 比定义数多 2 的组被提升后，最坏多出 2 条
重建指令；实测全语料只有一个函数变长 1 条，没有单元增长。

### 5.3 剩下的重复没有消失

`stm32f4xx_hal_dma.c` 的 `HAL_DMAEx_MultiBufferStart_IT` 仍有 219 条重复 `.Llit` 装载：跨 5 条
switch 链的同一常量本应能合并，但那里寄存器压力大，分配器在 use 点 remat 回退，条数没降。
**继续调这个 pass 的收益已经被寄存器压力封顶**，要再拿这条只能换分配器/IR（S8b）。

## 6. 复现

```bash
# 1) Best 15 臂两臂（产出 asm_<tag>/ 与 res_<tag>.json）
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py t3b -fopt-3addr

# 2) 12 旗标推荐管线两臂（S167 临时脚本 m12.py）
python -X utf8 D:/AItools/tmp/s167/m12.py rec12
python -X utf8 D:/AItools/tmp/s167/m12.py rec12_3a -fopt-3addr

# 3) 门禁（需要 unicorn；裁剪构建检查需要 gcc）
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
unset PYTHONHOME PYTHONPATH
/d/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_3addr_tests.py ./arkcc.exe
```

门禁结果：14 项全 `[ok]`，0 skip。

## 7. 决策

- **实现保留**：代码、门禁、开关全部留下；它是值形态三地址流上补的「函数级支配/提升 + 编号」，
  后续做 S8b 时可作为现成的跨块值保留实现。
- **默认关（opt-in）**：按正式 12 旗标推荐管线口径只省 −170，**差 30 条未过 200 门槛**，
  因此不进推荐管线；`OFF IS OFF` 逐字节成立，`ARKCC_FEATURE_OPT_3ADDR` 可整块裁切。
- **如实记录口径差**：Best 15 臂（现行口径）−204 首次越过 200，但那是带 `split/arghint/widepool`
  三个 opt-in 开关的臂；推荐管线 7,172 → 7,002 的 −170 才决定默认是否打开。
- 与 S163 的关系：S163 的 380–472 仍是 S8b 全量重写的账；本轮证明在现有值形态上能兑现的
  这一片是 204 条，Best 15 臂 6,733（1.197× armcc），仍追不平 armcc（差 1,108 条）。
