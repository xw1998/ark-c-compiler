# S159：调用约定/ABI 侧——参数与返回值物化可回收 69 条（净值 +40），远低于 200 门槛（不实现）

**结论**：把「调用约定/ABI 侧」单独当成一个维度量死，它拿不出 200 条。

- **调用点物化开销的规模**：全语料 212 函数、Best 一臂 6,937 条里，紧贴在 `BL` 之前、连续写 `r0-r3`
  或压栈的「marshalling 后缀」共 **290 条**（armcc 同口径 157 条），占文本 **4.2%**（armcc 2.8%），
  平均每次调用 **1.59 条**（armcc 1.03 条）。这是这一维度的**总盘子**，但其中大头是「参数值本来就得算出来」，
  不是可回收浪费（§2）。
- **真正可回收的子类**（源/结果在调用后已死或不再跨调用），在 **184 个共有函数**上逐条数：
  arkcc **69 条**，armcc 同口径 **29 条**，**净值 +40**。分项：参数搬运源已死 34、被调方入口参数拷贝
  12、返回值搬运 10、返回值即刻落栈 7、返回落栈又装回 3、返回值搬运但已死 3（§3、§4）。
- **69 与 40 都远低于 200**，而 6,937 要够 5,625 得砍 **1,312 条（18.9%）**：69 只占 5.3%。而且这条路上
  最关键的一步——让值在调用前后常住 `r0-r3`——`docs/CALLKEEP.md`（S147）已经实测 **+3 条（负收益）并撤回**。
  参数寄存器提示 `docs/ARGHINT.md`（S143）已实现，尾调用 `docs/TAILCALL.md` 已实现，间接调用 `docs/CALLIND.md`
  （S151）实测 0。低垂果实都摘过了，残余量级就是这 69 条（§5）。
- 因此**不能突破 200 门槛**，按既定规则**不实现、不改代码**，只留本文与 `.en.md`（§7）。

## 1. 这一维度是什么、为什么 arghint/callkeep/tailcall 已摘过

「调用约定/ABI 侧」指两件事：**调用点把实参摆进 `r0-r3`（或栈）的开销**，和**返回点把结果从 `r0`
摆到真正使用位置的 `MOV` 开销**。在 ARM AAPCS 下，参数走 `r0-r3`、返回值走 `r0`，编译器若能让值
「恰好在它已经在的地方」，就省掉一次搬运；否则就得插 `MOV`。

这层在此之前已被三轮啃过，且都落在 200 以下或负收益：

| 方向 | 文档 | 结论 |
|---|---|---|
| 参数寄存器提示（让值优先落在 `r0-r3`） | `docs/ARGHINT.md`（S143） | 已实现（`-fopt-arghint`） |
| 跨调用让值常住 `r0-r3` | `docs/CALLKEEP.md`（S147） | 实测 **+3**，负收益，已撤回 |
| 尾调用 | `docs/TAILCALL.md` | 已实现 |
| 间接调用 | `docs/CALLIND.md`（S151） | 实测 **0** |

所以本轮不再问「要不要做寄存器提示」，而是问剩下的**残余搬运**还有多少条：调用点的 marshalling
后缀里，有多少条 MOV 是「源已经死了、纯属白搬」；返回点有多少条 `MOV rD,r0` 是「结果马上就用、
或干脆没用」。这两个子类才是可回收量（§3、§4）。

## 2. 调用点物化开销的规模（全语料）

用「连续 marshalling 后缀」定义度量（`abi4.py`）：从 `BL` 往前扫，直到遇到非「写 `r0-r3` 或 `PUSH`/
经 `sp` 的 `STR`」的指令为止，这段连续指令即该调用的参数装载：

| 指标 | arkcc | armcc |
|---|---:|---:|
| `BL` 调用数（全语料 212/186 函数） | 182 | 153 |
| marshalling 后缀指令总数 | **290** | **157** |
| 其中 `LDR`（从内存装参） | 63 | 33 |
| 其中 `MOV #imm`（立即数装参） | 43 | 20 |
| 其中 `MOV reg`（寄存器搬运） | 80 | 56 |
| 其中 `ALU`（算出来直接进 `r0-r3`） | 94 | 24 |
| 其中 压栈（`PUSH`/`STR [sp]`） | 10 | 24 |
| 平均每次调用 | 1.59 | 1.03 |
| 占文本（/6,937、/5,625） | 4.2% | 2.8% |
| 有后缀的调用数 | 124 | 67 |
| 后缀 ≥4 条的调用数 | 27 | 9 |

读法：
- **总差额 133 条（290 vs 157）不等于可回收**。`LDR`（63 vs 33）和 `ALU`（94 vs 24）的差额，主体是
  「同一条参数值 arkcc 先算进临时寄存器再 `MOV r0,x`，armcc 直接算进 `r0`」——这是**发射器落寄存器**
  的问题，属 S158（IR/表达式物化模型）那笔账，不是 ABI 层单独能拿的。真正属于 ABI 搬运的是
  `MOV reg` 那 80 条里源已死的部分（§3）。
- `setup_stack` 反而 armcc 更多（24 vs 10）：armcc 更倾向把第 5+ 个参数压栈，arkcc 更多落在寄存器，
  这是两侧风格差、不是浪费。
- 注意 `calls` 在这里是 182 vs 153，与 §3 交集口径（164 vs 142）不同：§3 只统计 184 个**共有函数**，
  保证 apples-to-apples；§2 用全部函数量规模。两个口径不混用。

## 3. 参数侧可回收（184 个共有函数）

「共有函数」= armcc 有、arkcc 也有的 184 个函数（armcc 实测 186 个真实函数，减去 `__asm___*` helper
后与 arkcc 取交集；arkcc 独有 28 个如 `LL_*`、`FLASH_OB_*`、`__arkcc_init_globals` 不计入对比）。
在这 184 个函数上，arkcc 6,424 条 / armcc 5,026 条，逐类统计：

| 类别 | 含义 | arkcc | armcc | delta |
|---|---|---:|---:|---:|
| `calls` | `BL` 调用 | 164 | 142 | 22 |
| `arg_reg` | 调用点前 8 条内 `MOV rA,x` 且 `rA∈r0-r3`（装参搬运） | 95 | 57 | 38 |
| **`arg_reg_src_dead`** | 其中源 `x` 在调用后已死（可合并，白搬） | **34** | **22** | 12 |
| `prologue_param_mov` | 函数入口前 12 条内 `MOV rSaved,rArg`（`rArg∈r0-r3`） | 62 | 51 | 11 |
| **`prologue_param_notlive`** | 其中被调方参数不跨调用（可留在 `r0-r3` 原地） | **12** | **5** | 7 |

**参数侧可回收 = `arg_reg_src_dead` + `prologue_param_notlive` = 34 + 12 = 46 条**（armcc 22 + 5 = 27，
净值 +19）。

`arg_reg_src_dead` 的真实形态（已看源码核对）：
- `FLASH_Program_DoubleWord` 调用点前 `MOV r3,r0; MOV r0,r5; MOV r1,r7; MOV r2,r4`：`r0`/`r5`/`r7`/`r4`
  在 `BL` 之后全部不再被读，这 4 条 MOV 是纯赋值。armcc 同函数用更少的搬运完成。
- `HAL_NVIC_SetPriority` / `HAL_NVIC_GetPriority` 一对里 `MOV r1,r0; MOV r0,r1` 这种「进进出出」
  也可合并成一次。
- `HAL_FLASH_Program_IT` 一次调用前 `MOV r1,r5; MOV r0,r8; MOV r2,r9; MOV r3,r7` 4 条。

`prologue_param_notlive` 的真实形态：
- `HAL_DMA_DeInit` 入口 `PUSH {r4,lr}; MOV r4,r0; CBNZ r4,...`：`r0` 拷到 `r4` 后立即被 `CBNZ r4`
  用，而 `r4` 之后也没有跨调用活——`CBNZ r0` 直接读 `r0` 即可，省一条 `MOV`。
- `HAL_RCC_ClockConfig` / `HAL_RCC_OscConfig` / `HAL_SetTickFreq` / `LL_mDelay` 同形。
- 反面样本：`FLASH_Program_DoubleWord` 入口是 `PUSH {...}; SUB sp,sp,#24; MOV r6,sp; STR r0,[r6,#0]`
  ——参数**直接落栈**而非 `MOV` 拷贝，这一形态不属于可回收（`abi4.py` 里归到参数装载开销，非 `MOV` 级）。

## 4. 返回值侧可回收

| 类别 | 含义 | arkcc | armcc | delta |
|---|---|---:|---:|---:|
| `ret_mov` | `BL` 后紧接 `MOV rD,r0`（`rD≠r0`） | 49 | 33 | 16 |
| **`ret_mov_keepable`** | 结果在下次调用前被用、但不必搬（可留 `r0`） | **10** | **0** | 10 |
| `ret_mov_dead` | `MOV rD,r0` 后 `rD` 再没被用（死搬运） | 3 | 2 | 1 |
| **`ret_str_sp`** | 返回值 `r0` 立刻 `STR [sp]`（落栈） | **7** | **0** | 7 |
| **`ret_spill_reload`** | 落栈后同一偏移又被 `LDR` 装回（可省） | **3** | **0** | 3 |

**返回值侧可回收 = `ret_mov_keepable` + `ret_mov_dead` + `ret_str_sp` + `ret_spill_reload`
= 10 + 3 + 7 + 3 = 23 条**（armcc 0 + 2 + 0 + 0 = 2，净值 +21）。

`ret_mov_keepable` 的判据：`BL` 之后 `MOV rD,r0`，其后到下一次 `BL`/`POP`/`BX` 之前 `rD` 至少被用一次、
但 `r0` 期间未被改写也无调用——即结果一直住在 `r0`、这条搬运是多余的。样本：`HAL_FLASHEx_Erase`、
`HAL_FLASH_Program`、`HAL_RCC_GetSysClockFreq` 里的 `STR r0,[sp,#N] → LDR rX,[sp,#N]` 往返（3 条），
以及 10 条「结果马上被下一条指令消费」的 `MOV rD,r0`。

`ret_str_sp` 7 条、`ret_spill_reload` 3 条说明：返回值有时因为「`r0` 随后要做别的」而被落栈，
落栈后马上又装回，是可省的，但只 3 条。armcc 这三格是 0——它的返回值从不落栈。

## 5. 为什么不能突破 200

要够到 5,625，得从 6,937 砍 **1,312 条（18.9%）**。这一维度的量证：

1. **可回收合计 69 条 = 1,312 的 5.3%**。参数侧 46 + 返回值侧 23。即便全部实现（把每一次
   `MOV rD,r0`、每一条源已死的装参 MOV 都消掉），也只有 69 条，连 200 的三分之一都不到。
2. **净值只有 +40**（69 arkcc − 29 armcc 同口径）。armcc 本来也在这条路上做搬运，可回收空间
   被它占掉了一部分，真正能拉开差距的只有 40 条。
3. **关键机制已被实证为负收益**。要拿满 `arg_reg_src_dead` 和 `ret_mov_keepable`，本质是「让值
   在调用前后优先常住 `r0-r3`」——这正是 `docs/CALLKEEP.md`（S147）做的，实测 **+3 条（更差）**，
   已撤回。也就是说这条路的天花板不是「能不能写出来」，而是「写出来会更差」。
4. **marshalling 总盘子 290 里的大头不可回收**：`LDR`/`ALU` 差额（63−33、94−24）是「值先算进临时再搬」
   的落寄存器问题，属 S158 的 IR 物化账；`setup_mov` 56（armcc）本身也是 armcc 在做的搬运。
   可回收的 `arg_reg_src_dead` 只占 290 的 34/290 = 11.7%。

结论：**调用约定/ABI 侧的可回收量是 69 条（净值 +40），远低于 200；且最关键的「常住 r0-r3」机制
在 S147 已被证伪为 +3。不能突破 200 门槛，不实现、不改代码。**

## 6. 复现

```
# 0) 两侧语料（95 TU；asm_ark 来自 S158 最好一臂，asm_arm 来自 armcc -O2 + fromelf）
#    arkcc 侧：Best 一臂 6,937 条；armcc 侧：5,625 条（armbuild.py dump）
python D:/AItools/tmp/s159/armbuild.py     # armcc 侧 dump（units 95 errs 0）

# 1) 交集口径的逐类计数（文档主表，以它为准）
python D:/AItools/tmp/s159/abi_final.py    # common funcs 184  insns ark 6424 arm 5026

# 2) 调用点 marshalling 后缀（全语料，§2）
python D:/AItools/tmp/s159/abi4.py         # setup_insns 290 vs 157  avg 1.59 vs 1.03

# 3) 帧 / 叶子函数（辅助）
python D:/AItools/tmp/s159/abi5.py         # leaf 150 vs 142  PUSH 170 vs 66  spill_store 61 vs 40
```

- 口径：`corpus_build`，Best 一臂 `BASE + BEST`（`-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold
  -fopt-remat -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch -fopt-isel2 -fopt-boolfold
  -fopt-split -fopt-arghint -fopt-widepool`），`COMMON=['-D','STM32F401xE','-D','USE_HAL_DRIVER','--reloc-data']`，
  `H.INC_DIRS` 6 个 include 目录。
- `CALL` 判定用 `^BL(X)?(EQ|NE|CS|CC|MI|PL|VS|VC|HI|LS|GE|LT|GT|LE|AL)?$`（**不能**用 `startswith('BL')`，
  否则会把 `BLS`/`BLE` 条件分支算成调用）。
- 操作数切分需方括号感知（`ops_split`），目的寄存器**不算**源（否则 `ret_mov` 恒 0、`arg_self_mov` 虚高）。
- armcc 侧需过滤 `__asm___*` helper（每 TU 都生成 `REV16`/`REVSH`/`RRX` 等内联汇编桩），否则函数数虚高到 420。
- armcc：`D:/MDK/core/ARM/ARMCC/bin/armcc.exe --cpu Cortex-M4 --c99 -O2 -c` + `fromelf -c`，
  **必须设 `TMP=TEMP=TMPDIR=D:/AItools/tmp`**，否则静默给出 4,575 的错总数。

## 7. 决策与后续

- **决策**：S159 不实现、不改代码；新增本文与 `.en.md`，`docs/DEBT.md`/`.en.md` 各一段，
  `docs/PHICOAL.md`/`.en.md` 候选表各一行。
- **对后续的意义**：单条指令级（S149–S157）、整个 IR/表达式物化层（S158）、调用约定/ABI 侧（S159）
  三轮都量到 < 200。要继续追 5,625，剩下未量的维度是**跨函数 IPO/LTO**（内联小块、跨 TU 常量传播 /
  死函数消除），或接受 6,937 / 5,625 = 1.233× 的现状。ABI 侧这条路（含 CALLKEEP）已可认为封闭。
