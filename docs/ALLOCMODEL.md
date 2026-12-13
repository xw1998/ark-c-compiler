# S156：分配模型——换掉线性扫描的上界是 200（值形态零溢出、95 条溢出全在栈机函数，不能突破 200 门槛，不实现）

**结论**：把「换掉线性扫描、改用图着色/合并」当成下一条收益线去量，量完的结果是
**这条线今天能兑现的余量为零，收益上界恰好卡在 200、对 armcc 的净值只有 120**：

- 现行分配模型**已经在全语料零溢出**：给值形态发射器（`ark_rmemit_function`）的
  统计行临时加上 `spill=%d`（`F->nspill`）后，官方口径 `BASE+BEST` 跑全部 95 TU 得到
  `taken=189 / left=23 / spill_vals=0`——212 个函数里被值形态接管的 189 个、拒收的 23 个，
  **没有任何一个值被溢出到栈**（§2）。分配器在「本次要装的值放不下」这个意义上没有余量。
- 保守到 5/8 个寄存器、并按线性扫描模拟的 alpha-2 压力（`ARKCC_RMIR_LS=1`）确实量出
  `spills=37`（28 个函数），但那是**故意把寄存器供给压到 5 个**、并**用线性扫描的分配顺序**
  才会溢出；只要给到 8 个，`spills8=0`（§2.2）。它证明的是「线性扫描本身不溢出」，不是
  「换算法能省指令」。
- 真正还落在栈上的 95 条溢出（`PUSH`/`POP` 里不含 `lr`/`pc` 的那部分）**全部集中在 9 个
  栈机函数**，一条也不在值形态函数里（§4）：这些函数被 `rme_eligible` 拒收、走的是另一套
  栈机发射器，换分配模型动不到它们；它们的账在 S155 已量（IRQ 放行 −78，`docs/RMECOV.md`）。
- 唯一还能从分配模型里榨出的是「两个寄存器间的冗余 `MOV`」的合并。文本层可重命名
  （源寄存器在下一次读之前被写或块结束、停在分支处）的 `MOV` 上界实测 **200 条**（§5），
  其中「池目的」——也就是真正靠分配模型消除的那一半——只有 58 条，另外 142 条是**参数目的**
  （`MOV r0, rX` 之类 ABI 半强制搬运，armcc 自身也有 191 条同类）。即便把乐观的 200 全算上，
  对 armcc 的净值也只有 `311−191 = 120`。
- 所以：**不实现、不改 `src/backend/arm/backend_arm.c`**，只留本文与 `docs/DEBT.md` 的读数，
  并在 `docs/PHICOAL.md` 候选表补一行收口。

## 1. 口径与基线

- 语料：`tests/run_chainfold_tests.py` 的 `corpus_units()`（95 TU、212 个函数）、
  `insn_count()`；`armcc.exe -O2` 口径 `ASM_ARM=['-target','arm','-O2','-mcpu','Cortex-M4']`、
  `COMMON=['-D','STM32F401xE','-D','USE_HAL_DRIVER','--reloc-data']`。
- 基线：最好一臂 `6,937` 条（`BASE` 31 + `S16` 2 个必带开关 + BEST 12 + `-fopt-split`
  `-fopt-arghint` `-fopt-widepool`），armcc `-O2` `5,625` 条，比值 `1.233×`。
- 分配模型现状：值形态发射器先 build value form，再跑 `ark_rmir_lscan`（线性扫描），
  池是 `r4-r11`（`RME_NPOOL 10`，r11 自 S101 起入池），`-fopt-widepool` 再把 r0-r3 加进池
  到 12 个；溢出按 `uses/live` 密度选 victim 落在 C 局部之后的字上
  （`F->spill[v] = local_size + 4*F->nspill++`）。分配后还有 `rme_split_merge`
  （`-fopt-split`）与发射后文本 pass `-fopt-regalloc`（把 ≤4 个热点局部槽搬进 r8-r11）。
- 本文只问一件事：把线性扫描换成更强的分配（图着色 / 拷贝合并 / 更宽的池），
  还能往下掉多少条、能不能一次跨过 200 的门槛。

## 2. 值形态分配器实测：全语料零溢出

### 2.1 给发射器加一段临时插桩

在 `ark_rmemit_function` 的统计行（`ARKCC_RMEMIT_STATS=1` 打印的 `rmemit taken|left …`）
临时追加 `spill=%d`（`F->nspill`），只打印、不改分配逻辑。用 `cwd=work` + `H.BASE+BEST`
的官方命令跑全部 95 TU（注意：手工复刻时必须照 `H.build_asm` 用临时目录做 cwd，配上
绝对 `-I`，否则会得到完全不同、全栈机、47 KB 的产物）：

```
taken=189  left=23  spill_vals=0
```

- `taken` 189 / `left` 23 = 212，正是全部函数。被值形态接管、且**一个值都没有溢出**。
- 也就是说：**在正规配置下，溢出从来不是分配器的产出**。分配器「装不下就落栈」这条路径
  在全语料上没有触发过，换分配模型在这一项上省不到任何指令。

### 2.2 alpha-2 线性扫描压力（`ARKCC_RMIR_LS=1`）

为了确认「零溢出」不是「池够大到掩盖问题」，把寄存器供给压到保守区间再模拟线性扫描：

```
rmir-ls: functions=181  values=3,722  peak_max=96  peak_sum=658
         spills=37  spill_fns=28   spills8=0  spill8_fns=0  across_call=51
rmir-ls-peak-hist: …
```

- 给 5 个寄存器（`RM_LS_REGS=5`）：同时活跃值上限 `peak_max=96`，37 处溢出散在 28 个函数；
- 给 8 个寄存器（`RM_LS_REGS8=8`）：**`spills8=0`**；
- `across_call=51` 表示跨调用存活值共 51 处——这是「池再大也压不下去」的部分（调用破坏
  caller-saved，必须落栈或落 callee-saved）。

结论：线性扫描在 8 个寄存器下就不溢出了；37 处溢出是「供给不足 + 线性顺序」才出现的，
最多说明「如果哪天把池砍到 5 个、换更强算法能省」，但现行配置池是 10/12 个，
这条路没有实际收益。

## 3. 与 armcc 的家族账（找差在哪）

把 95 TU 的指令按家族对齐统计（arkcc 取最好一臂 6,937，armcc 取 `-O2` 5,625）：

| 家族 | arkcc | armcc | 差（ark−armcc） | 口径 |
| --- | ---: | ---: | ---: | --- |
| `MOV` 寄存器间（`movr`） | 311 | 191 | **+120** | 操作数都是寄存器、mnemonic 为 `MOV`/`MOVS`；再分 args 117/92、cap（函数内拷贝）138/78、other 56/21 |
| `PUSH`/`POP` 无 `lr`/`pc`（`pp_spill`） | 95 | 2 | +93 | 纯溢出搬运 |
| `PUSH`/`POP` 含 `lr`/`pc`（`pp_frame`） | 303 | 152 | +151 | 帧/尾声，含被调用者保存 |
| 帧访存（`frame`） | 191 | 129 | +62 | r6 47/45、r7 9/38、sp 135/46 |
| 访存总量（`mem`） | 2,276 | 1,560 | +716 | 含 frame / 常量 / 全局 / 指针 |
| 常量池装载（`pool`） | 846 | 391 | +455 | arkcc 用符号形式的字面量池 `LDR rX, .Llit_N`；S157 重数（见下条脚注） |

- **MOV 是分配模型最直接相关的家族**，差 120 条。
- > **脚注（S157 修正）**：本表早先记 `pool` 为 `arkcc 0 / armcc 391`，是分类器只认
  > `LDR rX, [pc, #imm]` 直写形式、漏认 arkcc 的符号形式 `LDR rX, .Llit_N` 所致。按符号形式
  > 重数为 **arkcc 846 / armcc 391**（arkcc 多 455）；池化已兑现 −1,422（关 `-fopt-litpool`
  > 6,937→8,359），详见 `docs/POOL.md`（S157）。`mem` 一行的 +716 里含这 846 条池装载，
  > 家族间不可直接相加比较。
- `pp_spill` 差 93、`frame` 差 62 看似是分配模型的事（溢出与帧），但 §4 会证明它们**全部
  来自 9 个栈机函数**，换值形态的分配模型碰不到。

逐函数配对（186 对有效配对，POS-ONLY/双向都算）给出的超额方向一致：
`MOVR` 正超额 130、`spill` 95、`frame` 117；`TOTAL` 聚合数（2,064）含未配对/函数拆分差异，
口径不稳，不作判据，只看家族与配对方向。

MOV 超额最大的几个函数（说明差在哪类代码）：

| 函数 | arkcc−armcc（MOV） | 备注 |
| --- | ---: | --- |
| `HAL_RCC_GetSysClockFreq` | +14 | 多路 select 的物化搬运 |
| `HAL_FLASH_Program_IT` | +10 | 状态/参数在臂间反复搬 |
| `HAL_DMA_PollForTransfer` | +9 | 轮询循环里的值搬运 |
| `HAL_NVIC_GetPriority` | +8 | 总条数反而 −20（其他家族补回） |

## 4. 95 条溢出全在 9 个栈机函数——不是分配器余量

把 `pp_spill`（95 条）按函数归位，**只落在 9 个函数，全部是栈机函数**（用 `MOV r6, sp`
判定，见 `docs/RMECOV.md` §1）：

| 函数 | 溢出条数 | 说明 |
| --- | ---: | --- |
| `HAL_DMA_IRQHandler` | 52 | 333 条、IR 汇合栈深不一致 + 8 处 `BLX ip`，按 `EXPR_MODEL` §57.5 拒绝 |
| `HAL_DMAEx_MultiBufferStart_IT` | 30 | 1,175 条，长函数、栈机 |
| `HAL_FLASH_IRQHandler` | 5 | IRQ |
| `FLASH_Program_DoubleWord` | 2 | 64 位（S152 已账） |
| `HAL_EXTI_IRQHandler` | 2 | IRQ |
| `HAL_GPIO_EXTI_IRQHandler` | 1 | IRQ |
| `HAL_RCC_NMI_IRQHandler` | 1 | IRQ |
| `HAL_PWR_PVD_IRQHandler` | 1 | IRQ |
| `HAL_SYSTICK_IRQHandler` | 1 | IRQ |

这 9 个函数的溢出是**栈机发射器**（`PUSH {r5,r6,r7,lr}` + `SUB sp` + `MOV r6, sp`）的产物，
和值形态的线性扫描分配器是两套代码。换掉值形态的分配模型，一条也碰不到它们；它们的账
S155 已在 `docs/RMECOV.md` 量过：IRQ 放行整批 **−78**（< 200，不实现），
`HAL_DMA_IRQHandler` 按定论保持拒绝，`FLASH_Program_DoubleWord` 属 64 位（S152 −35）。

所以把「`pp_spill` 差 93」记到分配模型头上是错的：它是**栈机覆盖率**的账，不是分配器的账。

## 5. 可合并 MOV 的上界：200（其中真正靠分配模型的只有 58）

对最好一臂的文本做块内前向扫描：一段 `MOV rd, rs` 若能满足「rs 在下一次被读之前被写，
或块结束、或遇到分支」，则可把它搬到后续使用点、与那条指令合并/重命名掉。全语料满足
条件、可消除的 `MOV` 上界：

| 来源 | 可合并条数 | 其中参数目的 | 其中池目的 |
| --- | ---: | ---: | ---: |
| 栈机函数 | 22 | 17 | 5 |
| 值形态函数 | 178 | 125 | 53 |
| **合计** | **200** | **142** | **58** |

- **200 恰好等于门槛**，是「乐观上界」：它假设每一次可重命名都能真的变成零条指令
  （实际合并后仍可能留下一条、或触发 ROBUST 重放），真实收益只会更小。
- 其中**参数目的 142 条**（`MOV r0, rX`、`MOV r1, …` 之类）是 ABI 半强制的搬运——armcc
  自身也有 191 条同类 `MOV`。这部分不是「分配模型不够聪明」，换图着色也消不掉，除非改调用
  约定（超出本线范围）。
- 真正属于**池目的**（`MOV rX, rY` 在两个通用值寄存器间，纯分配器产物）的保守子集只有
  **58 条**。
- 对 armcc 的净值：`MOV` 家族差 `311−191 = 120`。即便乐观取 200，也覆盖不了「换分配模型
  一次跨过 200 门槛」——因为门槛是「相对 armcc 再降 ≥200」，而这里全语料相对 armcc 的 MOV
  净差只有 120。

## 6. 结论：上界 ≤200、净值 120，不能突破门槛，不实现

把四条证据拼起来：

1. **值形态零溢出**（§2）：分配器「装不下落栈」路径全语料未触发，换算法在这一项省 0。
2. **95 条溢出全在 9 个栈机函数**（§4）：属栈机覆盖率（S155 −78），不是分配器余量。
3. **MOV 可合并上界 200、净对 armcc 120**（§5）：池目的保守子集仅 58，参数目的 142 是
   ABI 半强制。
4. **alpha-2 压力显示 8 寄存器即零溢出**（§2.2）：现行池 10/12，无供给缺口。

因此「换掉线性扫描分配模型（图着色 / 拷贝合并 / 更宽池）」的余量上界是 **200（乐观、且
恰好等于门槛）**、对 armcc 的净值 **120（< 200）**，**不能突破门槛**。按既定规则
（低于 200 的收益不进管线推荐），**不实现、不改代码**，只留本文与 `docs/DEBT.md` 的读数，
`docs/PHICOAL.md` 候选表补一行收口。

## 7. 复现

- 脚本目录 `D:/AItools/tmp/s156/`：
  - `meas.py`：armcc + arkcc 逐函数家族统计（`fromelf -c` 解析，注意函数名 4 空格缩进、
    指令 8 空格；`parse_armcc` 按 `^    ([A-Za-z_.$][\w.$]*)\s*$` 抓函数名）。
  - `pairs.json`：186 对函数明细。
  - `backend_arm.c.orig`：插桩前源码备份（本次插桩已用 `git checkout --` 还原）。
- 插桩说明：`ark_rmemit_function` 统计行临时加 `spill=%d`（`F->nspill`），只在
  `ARKCC_RMEMIT_STATS=1` 下打印，不改分配逻辑；测量完已还原、源码 `git status --short
  src/ include/` 为空。
- 命令口径：
  - 值形态统计：`ARKCC_RMEMIT_STATS=1`，官方 `cwd=work` + 绝对 `-I` + `H.BASE+BEST`，
    `taken=189 / left=23 / spill=0`。
  - 线性扫描压力：`ARKCC_RMIR_LS=1 ARKCC_RMIR_COV=1`，`rmir-ls:` 行；`RM_LS_REGS=5` 与
    `RM_LS_REGS8=8` 两档。
  - 家族统计与可合并 MOV 上界：`meas.py` 扫最好一臂文本（块内前向、分支截止）。

## 8. 决策与后续

- **决策**：S156 不实现、不改 `src/backend/arm/backend_arm.c`；只新增本文与 `.en.md`，
  在 `docs/DEBT.md` / `.en.md` 各加一段，`docs/PHICOAL.md` / `.en.md` 候选表各加一行。
- **对后续的意义**：`-fopt-regalloc` / `-fopt-split` / `-fopt-widepool` 这一族分配相关
  开关已经到顶（S149 的 split 已拿 −235、S145 的 widepool 已拿 −90），剩下的 MOV 余量是
  ABI 搬运 + 池合并，净值 120。要真正跨过 200，需要换维度（例如整个 IR/表达式物化模型、
  常量池常驻寄存器 `185`、64 位混合值形态），而不是继续在分配器里找。
