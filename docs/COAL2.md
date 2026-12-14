# S165：真拷贝合并——真做出来只省 20 条（0.29%），**远远不到 200 的门槛**，默认关

**结论**：`docs/IRVREG.md` §10 落地顺序的第 ② 项本轮真写出来了（`-fopt-coal2`，文本层整函数 pass，
位于 `ark_orphanframe_function`(S86) 之后、`ark_keep_function`(S164) 之前，管线末段最后几步之一），在 95 TU / Best 15 臂的 6,937 条基线上**净省 20 条（−0.29%），字节 276,870 →
276,572**。S163 对这一项的估算是「候选 289、剔除 ABI 后 47」，本轮真做出来只有 20 —— 差的不是
实现，是**合法集合比 47 还要小**（§6）。因为低于项目「收益超 200 条才进推荐管线」的门槛，
**默认关，只作 opt-in**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| `-fopt-coal2` 全语料 | **6,917** 条 / 276,572 字节 |
| **净收益** | **−20 条（−0.29%）** |
| 变化单元 | **4 / 95**（其余 91 单元逐字节一致） |
| 增长单元 | **0** |
| 与 armcc `-O2`（5,625 条）比 | 1.233× → **1.230×** |
| 200 条判据 | **未达（差 180）** |
| 与 `-fopt-keep` 可加性 | `coal2 + keep` = **6,857** 条（6,937 − 20 − 60，无相互干扰） |
| 差分执行对照 | 3 个触发夹具 + 1 个拒绝夹具，off/on 返回值、512 字节 SRAM 快照、sp 全部一致 |
| 默认 | **关**（`-fopt-coal2` opt-in，`ARKCC_FEATURE_OPT_COAL2` 可整块裁掉） |

## 1. 这条 pass 做什么

默认代码生成是栈机文本，而**寄存器分配器跑在活跃性分析之后**：最终文本里有大量 regalloc 造出来的
`MOV rD, rS`，活跃性 pass 从没看见过它们。其中一部分是纯粹的浪费（分配器给一个之后再没人读的值
另选了个寄存器），另一部分可以在「两个寄存器完全等价」的直线段里把一侧改名到另一侧、把拷贝整条删掉：

```
forward    MOV rD, rS ; <读 rD 的指令>                        -> 读 rD 改成读 rS，删掉 MOV
backward   <唯一产出 rS 的指令> ; <卖 rS 的指令> ; MOV rD, rS  -> 产出直接写 rD，删掉 MOV
```

`-fopt-coal2` 在**最终文本**上、**单个基本块内**、沿两个方向做这件事。改动只有两种形态
（门禁逐行校验）：

1. 删除一条 `MOV rD, rS`（两个操作数都是普通寄存器，`d != s`，且 `d/s` 都在 r0–r12 且不是 r6 帧指针）；
2. 保留行的 1:1 换名：助记符、操作数个数、非寄存器部分（立即数、偏移、标签）全不变，
   最多两个寄存器 token 改名（forward 改名与 backward 回改可以落在同一行上）。

不插入任何指令、不移动任何行。特别地，本 pass **从不碰 `PUSH`/`POP` 寄存器表、`SUB/ADD sp, sp, #n`、
帧槽和常量池**：4 个变化单元的每个函数的前后序与帧调整都与关闭臂逐字节一致。

## 2. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_coal2;`（放在 `enable_opt_coalesce` 之后） |
| `src/config.c` | 默认 `0`；解析 `-fopt-coal2` / `-fopt-coal2=0/1` / `-fno-opt-coal2`；`ark_log` 里打出 `opt_coal2=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_COAL2`（`STM32_MIN` 档 0，其余 1），并挂进 `ARKCC_NEED_LV` 条件列表 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-coal2 is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `ark_coal2_function()`，`lv_pass(..., keep_only=2)` 新模式；管线顺序 `ark_orphanframe_function`(S86) → **`ark_coal2_function`(S165)** → `ark_keep_function`(S164) → `arm_skip_frame_opts:` |
| `Makefile` | `test-coal2` 目标；已挂进 `test:` |
| `tests/run_coal2_tests.py` | 门禁（OFF IS OFF / 钉数 / 改动形态 / 帧平衡 / 差分执行 / 裁剪拒绝） |

pass 直接复用 S164 骑的文本 IR：`lv_pass` 提供的 `ls[]/ll[]/iv[]/kd[]/it[]/la[]`（live-after）、
`bof[]/blk[]`（含 `use/def/in/out/succ/first/last`），以及 `cp_reg`、`lv_bit`、`lv_rw`、
`lv_has_writeback`、`lv_same`、`lv_repl_reg`、`lv_rebuild`、`pp_split_lines`、`pp_copy_line`、
`pp_splice`、`asmbuf_*`。候选过滤与合法性：

- **候选**：`MOV` 且 `nops==2`、`kd==1`（普通块内指令）、不在 `IT` 块里、无 writeback、两操作数为普通寄存器、
  `d != s`、`d,s ∈ [0,12]`、`d != 6 && s != 6`（r6 是帧指针）。
- **rule 0（死拷贝）**：`!(la[i] & lv_bit(d))` —— 拷贝之后本块内再也没有人读 `rD`，直接删。无需改名。
- **forward**：向下扫到「`rD` 被写」或块结束/屏障；途中每一处读 `rD` 都改成 `rS`，要求 `s` 在途中不被写、
  `rD` 不在中途被同指令读+写。到写点后校验删除点之后 `rD` 不再活（`la[]`）。
- **backward（def-retarget）**：向上找 `rS` 的产出 `b0`，要求拷贝处之后 `rS` 已死
  （`!(la[i] & lv_bit(s))`）、且改名区入口 `rD` 不活（`!(blk[bof[b0]].in & lv_bit(d))`），
  把产出改成写 `rD`，region = `[b0, i-1]`。
- **硬屏障一律拒收**：改名为写 `s`（forward）或 `d`（backward）停下/拒绝；`{...}` 寄存器列表、
  writeback 寻址、`BL/BLX`（`r0–r3` 是实参寄存器）、`IT` 块都不会被穿过去。
- **跨候选 staleness**：同一轮里 `la[]` 只反映本轮之前的状态，所以接受一个候选后，同轮其它候选
  不得再用该 `d/s` 寄存器（`usedreg` 位图），外层用固定点迭代（最多 128 轮）补足收益。
- **双相校验**：每条改写行在发射前先 `lv_same` 往返校验（改名后再解析回来必须与原文一致），
  发射走 `lv_repl_reg` + `lv_rebuild`；最后 `pp_splice` 一次性剪掉 `cdrop` 行。

## 3. 实测

### 3.1 逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `stm32f4xx_hal_gpio.c` | 45 | 44 | 1 |
| `stm32f4xx_hal_dma_ex.c` | 1,239 | 1,236 | 3 |
| `stm32f4xx_hal_flash.c` | 518 | 506 | 12 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 466 | 4 |
| **合计** | **2,272** | **2,252** | **20** |

共删 20 条拷贝、19 行改名；无一个单元增长；其余 91 单元逐字节相同。
字节数 276,870 → 276,572（−298 B，含指令字与对齐）。

### 3.2 差分执行

夹具与随机程序的检查口径是「off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时相同」：

| 夹具 | 形态 | off | on | 结果 |
|---|---|---:|---:|---|
| `four_args` | 4 个实参搬运，触发 forward 改名 | 81 | 77 | 一致 |
| `loop_args` | 循环里反复 `MOV` 给实参寄存器，多轮固定点 | 61 | 58 | 一致 |
| `chain_args` | 连串 `MOV`，backward 回改产出 | 61 | 59 | 一致 |
| `spill`（拒绝） | 溢出循环，候选被屏障/写点拒收 | 196 | 196 | 逐字节相同 |

夹具地址一律用 `0x2000F0xx` 段（外设区在 unicorn 里会被 `UC_ERR_WRITE_UNMAPPED`）。

### 3.3 开关语义

- `OFF IS OFF`：推荐管线不带 flag 与带 `-fno-opt-coal2` 的 95 单元全部逐字节相同，仍为 6,937 条 / 276,870 字节。
- 裁剪构建（`-DARKCC_FEATURE_OPT_COAL2=0`）：`-fopt-coal2` 报 `C3900U` 按名拒绝；不带 flag 时产物与完整构建逐字节相同。

## 4. 为什么只有 20 条

离线把 95 单元重新复算了一遍（顺带修正了离线分析库的 5 个 bug：标签被 `.` 提前吞掉、`POP {...,pc}`
无隐式使用、`BL/BLX` 的 r0–r3 实参未计入 use、条件跳转的地址与 fallthrough、多函数串接；
修正后基线是 6,860 而不是 6,937，见 §6）。合法做得到的拷贝合并中，被拒的主要原因是：

| 拒绝原因 | 次数 | 含义 |
|---|---:|---|
| 拷贝之后本块内没人再读 `rD`（多为 entry/arg/return 的 ABI 搬运） | 176 | 拷贝完就送走 ABI 参数/返回值，实参寄存器不可改名 |
| 改名区内 `rD` 被重写且同指令同时读 `rD` | 80 | 如 `UXTB r5, r0` 这类读旧 dest 的指令 |
| 硬屏障 | 59 | `IT` 块 / 寄存器列表 / writeback / `BL` 参数寄存器 |
| 块内找不到 `s` 的产出（backward 无源可回改） | 310 | 真正的交叉块定义，文本层单块拿不到 |

换句话说：候选里剩下能动的，本来就只有个位数到十几条。最终 C 实现拿到 20 条，与离线复算的
「合法总量 ≈ 20–24（含死拷贝 2–4、跨块前向改名 **0**）」一致。

## 5. 跨块为什么不做

离线专门估了「允许把改名跨过基本块边界向下传播」的收益：在严格校验（改名区内寄存器不复用 +
值活跃性）下**是 0 条**——文本层缺少跨块的 def/use 事实，栈机在每个块入口/出口都会重新落回
`sp` 或 ABI 位置，跨块 `MOV` 的两端基本都已在块边界被重新定义。跨块合并属于 S163 的三地址 IR
（S8b 重写）的范畴，本轮不碰。

## 6. 与 S163「47」的差异原因

S163 的「47」是这样估的：289 个候选里剔掉入口/参数/返回/返回准备的 ABI 搬运（74+74+74+30）后
剩下 47。那只校验了「src 在拷贝后死亡 + dest 在改名区内不 live-in」，**没有校验改名区里
寄存器复用、硬屏障和同指令读改写**。本轮把这两件事都校验了以后，47 塌缩到 20：

1. 47 里仍有相当一部分实参寄存器是被 `BL` 当参数用的（硬屏障），或改名区里 `rD/rS` 另一个方向又被写；
2. 一部分 backward 候选的 `s` 产出根本不在同一块内（310 例），单块文本层追不到；
3. 一部分 forward 候选在写点之后仍需要 `rD` 的旧值（同指令读改写，80 例）。

另外顺带修正了离线分析库的 5 个 bug（见 §4），此前 S163 的模拟结论里也用了这个库，
「47」这个数本身也应视为偏乐观的估计，不是实测。

## 7. 复现

```bash
# 1) 两臂实测（Base + Best15，产出 asm_<tag>/ 与 res_<tag>.json）
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py coal2 -fopt-coal2

# 2) 可加性（coal2 + keep）
python -X utf8 D:/AItools/tmp/s163/arm.py finalk -fopt-coal2 -fopt-keep

# 3) 门禁（需要 unicorn；裁剪构建检查需要 gcc）
make test-coal2
#    或（gcc 需要 TMP/TEMP/TMPDIR 真的传进子进程，不能用 env -u 包一层）
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
unset PYTHONHOME PYTHONPATH
/d/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_coal2_tests.py ./arkcc.exe
```

门禁结果：16 项全 `[ok]`，0 skip。

## 8. 决策

- **实现保留**：代码、门禁、开关全部留下来；它与 S164 `-fopt-keep` 可加（6,857），后续接三地址 IR 时
  可直接复用改名合法性判定。
- **默认关**：`−20` 远低于 200 条门槛（差 180），不进推荐管线；`-fopt-coal2` 保持 opt-in，
  `OFF IS OFF` 逐字节成立，`ARKCC_FEATURE_OPT_COAL2` 可整块裁切。
- **停止调优**：拒绝统计说明文本层单块拷贝合并已到顶；再放宽只能换来个位数收益，却要重新证明差分等价。
- 与 S163 的关系：S163 的 380–472 依旧需要 S8b 重写；本轮证明「不重写 IR 只做最终文本拷贝合并」
  能拿的就是 20 条。
