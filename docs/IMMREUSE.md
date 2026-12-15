# S166：重复立即数物化——真做出来只省 17 条（0.245%），**远远不到 200 的门槛**，默认关

**结论**：`docs/IRVREG.md` §10 落地顺序的第 ③ 项本轮真写出来了（`-fopt-immreuse`，文本层整函数
CFG must-analysis pass，位于 `ark_coal2_function`(S165) 之后、`ark_keep_function`(S164) 之前），
在 95 TU / Best 15 臂的 6,937 条基线上**净省 17 条（−0.245%），字节 276,870 → 276,490**。
S163 对这一项的估算是「重复立即数物化 35 条」，本轮真做出来只有 17——差的不是实现，而是
S163 的线性扫描忽略基本块/分支臂，且 `-fopt-remat` 在最终文本上已经吃掉了直线段里的大部分重复
（§5）。因为低于项目「收益超 200 条才进推荐管线」的门槛，**默认关，只作 opt-in**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| `-fopt-immreuse` 全语料 | **6,920** 条 / 276,490 字节 |
| **净收益** | **−17 条（−0.245%）** |
| 删除构成 | **4 条 `MOV #imm` + 13 条 `LDR .Llit*`** |
| 变化单元 | **9 / 95**（其余 86 单元逐字节一致） |
| 增长单元 | **0** |
| 与 armcc `-O2`（5,625 条）比 | 1.233× → **1.230×** |
| 200 条判据 | **未达（差 183）** |
| 差分执行对照 | 3 个触发夹具 + 1 个拒绝夹具，off/on 返回值、512 字节 SRAM 快照、sp 全部一致 |
| 默认 | **关**（`-fopt-immreuse` opt-in，`ARKCC_FEATURE_OPT_IMMREUSE` 可整块裁掉） |

## 1. 这条 pass 做什么

`-fopt-remat`（S21）已经在**直线段**里删掉重复的常量物化，但它停在每一个被分支引用的标签和
每个基本块边界：有些标签在 remat 运行时还挂着冗余跳转（`-fopt-deadblk` / `-fopt-brclean` 之后
才删掉），有些常量则是真的跨分支存活。`-fopt-immreuse` 把 remat 同一条规则搬到 **CFG** 上，
用 must-analysis 做跨块常量复用：

```
状态：寄存器 rX -> 它当前持有的常量 id（-1 未知，-2 TOP/未约束）
IN[b] = 所有前驱 OUT[p] 的交集（entry 为全未知）
转移：MOV/MOVW rD, #imm 或 LDR rD, .Llit* 把 rD 设为对应 id；
      其它指令按 lv_rw 的写集合 kill 被写寄存器；
      IT 及其覆盖的指令 kill 全部寄存器（该指令可能根本不执行）
```

物化指令所在位置若 `rD` 已经等于同一个 id，这条指令写回家的就是寄存器里已有的值，**整条删掉**。
改动只有一种形态（门禁逐行校验）：删除一条 `MOV/MOVW rD, #imm`（纯数字立即数）或
`LDR rD, .Llit*`。不插入任何指令、不改写/不移动任何保留行。特别地，本 pass 从不碰
`PUSH`/`POP` 寄存器表、`SUB/ADD sp, sp, #n`、帧槽和常量池：9 个变化单元的每个函数的
前后序与帧调整都与关闭臂逐字节一致。

常量身份与 `-fopt-remat` 相同：`MOV`/`MOVW` 的助记符算进 key（两者不混用），立即数只接受纯数字
（符号或表达式拒绝），`LDR` 只接受 `.Llit*` 常量池符号。

## 2. 合法性

- **must-analysis**：非 entry 块的 IN 是所有前驱 OUT 的交集；没有前驱的块视为不可达、不处理；
  只有从 entry 经后继 BFS 可达的块才会删行。
- **写 kill**：任何非物化指令按 `lv_rw` 的写集合清掉被写寄存器；物化自身先看是否命中再重设。
- **IT/条件执行**：IT 及其覆盖的指令可能不执行，转移时清空所有寄存器状态，不做任何假设。
- **保守拒绝（整个函数不动）**：
  - 分支目标未解析（`bsx[i] == 2`）；
  - 操作数含 `!`、`[` 操作数不是最后一个（post-index 寻址）、`lv_has_writeback`；
  - `BX` 非 `lr`（计算跳转），及除 `POP` 外任何写 pc 的指令；
  - key 数超过 `IK_MAX_KEYS`（1024）。
- **只删不增**：每轮从最终文本重建 CFG，`lv_pass(..., keep_only=3)` 只输出 `idel[]` 标记的跳过行，
  用 `pp_splice` 一次性拼接；`ark_immreuse_function` 最多循环 4 轮。

## 3. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_immreuse;`（放在 `enable_opt_coal2` 之后） |
| `src/config.c` | 默认 `0`；解析 `-fopt-immreuse` / `-fopt-immreuse=0/1` / `-fno-opt-immreuse`；`ark_log` 里打出 `opt_immreuse=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_IMMREUSE`（`STM32_MIN` 档 0，其余 1），并挂进 `ARKCC_NEED_LV` 条件列表 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-immreuse is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `ik_ident()`、`lv_pass(..., keep_only=3)` 新模式、`ark_immreuse_function()`；管线顺序 `ark_coal2_function`(S165) → **`ark_immreuse_function`(S166)** → `ark_keep_function`(S164) → `arm_skip_frame_opts:` |
| `Makefile` | `test-immreuse` 目标；已挂进 `test:` |
| `tests/run_immreuse_tests.py` | 门禁（OFF IS OFF / 钉数 / 删除形态 / 帧平衡 / 差分执行 / 裁剪拒绝） |

pass 直接复用 S164/S165 骑的文本 IR：`lv_pass` 提供的 `ls[]/ll[]/iv[]/kd[]/it[]/bsx[]`、
`blk[]`（含 `succ/first/last`），以及 `cp_reg`、`lv_bit`、`lv_rw`、`lv_has_writeback`、
`pp_copy_line`、`pp_splice`、`asmbuf_*`。

## 4. 实测

### 4.1 逐单元

| 单元 | off | on | 省 | 删除形态 |
|---|---:|---:|---:|---|
| `gpio.c` | 45 | 44 | 1 | 1 LDR |
| `main.c` | 88 | 87 | 1 | 1 LDR |
| `stm32f4xx_hal.c` | 218 | 217 | 1 | 1 LDR |
| `stm32f4xx_hal_cortex.c` | 390 | 388 | 2 | 2 MOV |
| `stm32f4xx_hal_flash.c` | 518 | 513 | 5 | 2 MOV + 3 LDR |
| `stm32f4xx_hal_flash_ex.c` | 470 | 468 | 2 | 2 LDR |
| `stm32f4xx_hal_pwr.c` | 185 | 183 | 2 | 2 LDR |
| `stm32f4xx_ll_utils.c` | 363 | 361 | 2 | 2 LDR |
| `system_stm32f4xx.c` | 111 | 110 | 1 | 1 LDR |
| **合计** | **2,388** | **2,371** | **17** | **4 MOV + 13 LDR** |

共删 17 条物化；无一个单元增长；其余 86 单元逐字节相同。
字节数 276,870 → 276,490（−380 B，含指令字与对齐）。

### 4.2 差分执行

夹具与随机程序的检查口径是「off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时相同」：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `priority` | `NVIC_EncodePriority` 形状，跨块保留 `MOV #4/#7` | 79 | 78 | 一致（返回值 112） |
| `priority_sink` | 同上，另写全局 `sink = SubPriorityBits` 保活 | 79 | 78 | 一致（返回值 112） |
| `ram_loop` | `0x20000100` 的 SRAM 循环，`R` 反复装载 | 71 | 69 | 一致（返回值 5） |
| `copy`（拒绝） | 两个 volatile 数组拷贝循环，无删除 | 75 | 75 | 逐字节相同 |

夹具一律带 `volatile` 全局变量（否则单文件镜像没有 `__arkcc_init_globals` 可链接）；
地址用 `0x20000100` SRAM 段，不访问外设区。

### 4.3 开关语义

- `OFF IS OFF`：推荐管线不带 flag 与带 `-fno-opt-immreuse` 的 95 单元全部逐字节相同，仍为 6,937 条 / 276,870 字节。
- 裁剪构建（`-DARKCC_FEATURE_OPT_IMMREUSE=0`）：`-fopt-immreuse` 报 `C3900U` 按名拒绝；不带 flag 时产物与完整构建逐字节相同。

## 5. 为什么只有 17 条

### 5.1 与 S163「35」的差异

S163 的「35」是在最终文本上做**函数级线性扫描**估的：它不建基本块、不区分分支臂，把不同分支臂里
同寄存器同立即数的两次物化也算成候选。本轮按 CFG must-analysis 精确计算，且运行在 `-fopt-remat`
之后的最终文本上，真正可删的只有 **17** 条（13 LDR + 4 MOV）。

另外 `-fopt-remat` 已经在直线段吃掉了大量重复装载：关闭 remat（`-fno-opt-remat`）的基线是
**7,045** 条，即 remat 在基线里贡献 **108** 条。S163 看到的一些「重复立即数」假设其实已经被
remat 删掉了。`stm32f4xx_hal_flash.c` 的 `HAL_FLASH_IRQHandler` 里两次 `MOV r0, #0` 之所以被
remat 漏掉，是因为 remat 运行时两段之间还存在一条冗余 `B .Lnext`（跳到下一标签），remat 认为
标签被引用、直线段中断；之后 `-fopt-deadblk` 才删掉该 `B`。`-fopt-immreuse` 在 deadblk/brclean
之后运行且基于 CFG，跨标签/分支保留已知常量，于是把这类动作补上。

### 5.2 为什么没有改 `-fopt-constcache` 的 `CC_MIN_COUNT`

`docs/IRVREG.md` §10 对第 ③ 项的原话是「把 `CC_MIN_COUNT` 从 5 放宽到 2、并把 `MOV rD,#imm`
纳入同一个缓存」。离线检查了这条路线：

1. 现有 constcache 缓存的是 `MOVW+MOVT` 32 位常量对。基线里成对重复几乎没有：全语料约 15 处
   `MOVW/MOVT` 对，只有 2 个 key 出现 ≥2 次；且 `c = 2` 时入口建立 2 条 + 两次寄存器拷贝 2 条
   = 4 条，与两次物化各 2 条 = 4 条相比**净 0 指令**，指令数口径上没有收益。
2. 把 `MOV rD, #imm` 纳入缓存也不省指令：从缓存寄存器拷到目标寄存器是一条 `MOV rD, rS`，
   与直接 `MOV rD, #imm` 同为 1 条指令，只省字节不省条数。

所以本轮没有改 `CC_MIN_COUNT`，而是实现了指令数口径上真正有效的形态：**跨块可用常量数据流删除
重复物化**（即 remat 的 CFG 推广，`-fopt-immreuse`）。

### 5.3 与 S164 `-fopt-keep` 的重叠

`-fopt-keep` 把首次装载保留在 callee-saved 寄存器里、删掉后续装载并改读者，会先一步处理掉一部分
`.Llit` 重复。离线在 `keep` 臂上估算 `-fopt-immreuse` 剩余可用候选约 **2 MOV + 4 LDR（6 条）**，
其余 LDR 点已被 keep 处理；这是估算，门禁只钉基线臂上的 17 条，两者未做叠加实测。

## 6. 复现

```bash
# 1) 两臂实测（Base + Best15，产出 asm_<tag>/ 与 res_<tag>.json）
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py immreuse -fopt-immreuse

# 2) remat 关闭对照
python -X utf8 D:/AItools/tmp/s163/arm.py norem -fno-opt-remat

# 3) 门禁（需要 unicorn；裁剪构建检查需要 gcc）
make test-immreuse
#    或（gcc 需要 TMP/TEMP/TMPDIR 真的传进子进程，不能用 env -u 包一层）
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
unset PYTHONHOME PYTHONPATH
/d/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_immreuse_tests.py ./arkcc.exe
```

门禁结果：16 项全 `[ok]`，0 skip。

## 7. 决策

- **实现保留**：代码、门禁、开关全部留下来；它是 remat 在 CFG 上的推广，后续接三地址 IR 时
  可直接复用其可用常量判定。
- **默认关**：`−17` 远低于 200 条门槛（差 183），不进推荐管线；`-fopt-immreuse` 保持 opt-in，
  `OFF IS OFF` 逐字节成立，`ARKCC_FEATURE_OPT_IMMREUSE` 可整块裁切。
- **停止调优**：17 条里 13 条是 LDR、4 条是 MOV，文本层能看到的跨块立即数复用基本就这些；
  再放宽只能换来个位数收益，却要重新证明差分等价。
- 与 S163 的关系：S163 的 380–472 依旧需要 S8b 重写；本轮证明 `docs/IRVREG.md` §10 第 ③ 项
  这条文本通道真做出来就是 17 条，加上 S164（−60）、S165（−20）仍追不平 armcc。
