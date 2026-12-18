# 欠账盘点（2026-12-10）

只记录**本机复现过**的缺口：每一条都写了怎么看见它。没验过的、只是"觉得可能有问题"的
不进来——这个项目最怕的失败模式是"看起来对"。

复现环境见 `docs/BUILD.md` §2.1（gcc 16.2 / GNU Make 4.4.1 / venv + unicorn 2.1.4，
全部在 `D:\AItools`）。

---

## 1. `-c` 的行号在头文件或死区之后是错的（**已修，见 docs/SOURCE_POSITIONS.md**）

```c
/* m.c */                       /* h.h 有 3 行 */
#include "h.h"
int ok = 1;
int bad = undefined_thing;     /* 真实行号 3 */
```

```
$ arkcc -c m.c -o m.o
"m.c", line 6: Error:  #20: identifier "undefined_thing" is undefined
```

报 `line 6`。原因：预处理把头的 3 行内联进缓冲区，词法器数的是**缓冲区**的行号。
`#if 0` 同理（整段塌成 2 个空行）。后果不是"没写好看"，是**用户按报的行号找不到错误**。

**已修（2026-12-10）**：不是当初设想的"词法器认 `#line` + `Token` 带文件名 + diag 回显任意
文件"，而是**带外行号映射**——预处理器在输出缓冲之外记下每一行来自哪个文件的哪一行
（`include/srcmap.h`、`src/srcmap.c`），诊断层打印时把缓冲区行号翻译成用户写的位置，回显
仍按缓冲区行号从预处理文本里取。`Token`/AST/`.loc`/目标字节/`-E` 输出一个都没动，所以新旧
产物的字节完全一致；`make test-srcmap` 14 项断言覆盖两个方向。为什么换路线见
`docs/SOURCE_POSITIONS.md` §3。

## 2. `#line` 指令与 `__FILE__`（**已修，见 docs/SOURCE_POSITIONS.md**）

- `#line 100 "x.c"` 仍然"接受并忽略"（`src/preproc.c` 里那行注释）。
- 头文件里的 `__FILE__` 展开成**主文件名**：

  ```
  $ cat fh.h     ->  static const char *hn = __FILE__;
  $ arkcc -E fmain.c | grep hn
  static const char *hn = "fmain.c";   /* C99 要求 "fh.h" */
  ```

**已修（2026-12-10）**：`#line N ["file"]` 在预处理器里按 C99 6.10.4 真正生效（下一条源行
是 N；文件名成为其后 `__FILE__` 与诊断的文件名），`__FILE__` 改为展开"当前文件"而不是
`g_main_file`。`make test-srcmap` 断言 `__LINE__==100`、`__FILE__=="virt.c"`、`#line` 之后的
诊断报 `"virt.c", line 102`。

## 3. `-E` 的行标记（**已修，见 docs/PP_MARKERS.md**）

进文件 / 返回父文件 / 死区 ≥6 行三处发 `#line N "f"`，`make test-ppmark` 11 项断言。
`#if 0` 8 行死区现在输出 `#line 10` 而不是塌成 2 个空行。

## 4. 代码密度对 armcc 停在 1.233×（值形态区间切分已落地，差在寄存器供给与发射器语义）

语料 95 TU、`-O2`、推荐管线（S137 起 12 个旗标，含 `-fopt-boolfold`）：
**7,172 条指令 / 285,395 B**；同一语料 armcc `-O2` **5,625 条**，比值 **1.275×**
（`docs/EXPR_MODEL.md` §137）。S137 之前是 7,269 / 288,636（1.292×），§113 记的 1.309×
是 S134 之前的 `-fopt-litpool` 口径；S142 之前是 7,176 / 286,276。

S110–S137 已经把文本层的机械浪费（常量物化、死块/死帧、分支、桶形移位、布尔物化、
逻辑条件、就地选指）全部吃掉，而且这一层**已经量尽**：把 `BASE` 的 33 个 pass 逐个
加在值形态上实测全部 `+0`；剩下的 peephole 上界只有 `UBFX` 29、`MOVW`/`MOVT` 15、
`MOV r0,rX` 109、同块槽前向 19，都低于项目 200 条的落地门槛（§122–§129）。

`-fopt-addrkeep`（S138）把「同一函数内一个地址只物化一次」从文本层搬到值形态、让分配器
决定是否占寄存器，实测 **7,176 → 7,025**（−151 条 / −3,305 字节，12 个单元、无增长），
**低于 200 条判据，因此默认关、不进推荐管线**（`docs/EXPR_MODEL.md` §138）。它确认了这
条路的语义是对的，但 `-fopt-litpool` 已把每次合并压成 1 条，剩下的额度只能靠发射器重写
兑现。若启用该开关，比值是 7,025 / 5,625 = 1.249×。

S141/S142 之后又落了三个默认关的值形态开关，都低于 200 条门槛、都在各自文档里如实
记录：`-fopt-gbase`（S141，跨调用保留数据段基址，−11 条，`docs/GBASE.md`）、
`-fopt-ubfx`（S142，`(x & M) >> n` 合成 UBFX，−21 条，`docs/UBFX.md`）、
`-fopt-arghint`（S143，参数/实参寄存器提示 + 区间加宽收紧，−31 条，`docs/ARGHINT.md`）。
S143 顺带量清了额度：非叶子函数的池只有 `r0/r1` 可承载提示，`r2/r3` 是发射器的临时
寄存器——要让四个参数寄存器都能兑现，得把借 `r2/r3` 的发射序列改走 `r12`，属于
alpha-5 的发射器重写，不是再加一个提示。

S144（无开关，纯修错）修掉了值形态的帧塌缩：S88 按"剩下的本地访问"重算帧，但 `&a`
是 `RM_LEA` 而不是 LOAD/STORE，`int a[2]` 被算成 0 字节，帧缩到零、对象压在保存寄存器
上，`POP {r4, pc}` 把 `pc` 从 `a[1]` 恢复（模拟器报 `fetch from unmapped`）。语料里
没有这种函数，所以总数一个字节都没动。`docs/FRAMELEA.md`。

S145（`-fopt-widepool`，默认关）接着 S143 量出的额度再走一步：把 4 个参数寄存器都放进
非叶子池（`rme_wide_pool` 12 个），凡是发射器要用 scratch 的序列（堆栈参数、全局地址装载、
全局存储折叠）在宽池下一律改走 `r12`，只有 `nspill == 0` 且没有 `spill == -2` 时才接受宽池，
否则用旧池重跑（旧文本逐字节不变）。实测这条路比预想的远：单独 `-fopt-widepool` 只是
**7,172 → 7,169**（−3 条），而且有 3 个单元反而多一条 `MOV r12`（`main.c` 92→93、
`stm32f4xx_hal_flash_ex.c` 486→487、`stm32f4xx_ll_utils.c` 384→387）；配合 `-fopt-arghint`
是 **7,141 → 7,106**（−35 条，15 个单元变化、无变长）。代价是可用池从 8 个 callee-saved
掉到 6 个，语料里 5 个真溢出的函数（`HAL_DMAEx_MultiBufferStart_IT` 溢 70 个值）在 12 池
下照旧溢出，救不回来；字节数少 1,342 只是 `r2` 比 `r10` 少两个字符的排印效应，不能当代码量。
两种口径都低于 200 条判据，按先例默认关、不进推荐管线（`docs/WIDEPOOL.md`）。它的价值是
把「四个参数寄存器都可分配」这条前提先验证掉——真正的收益仍要等发射器不再借 `r2/r3`、
并且分配器知道谁在用，也就是 alpha-5。

S146（实验，实测后撤回）把 S145 剩下的那半句做完：发射器的临时寄存器不再按编号借
`r2/r3`，而是按点选。分配完成后用 `defpos..lastuse` 建一张逐指令的活跃寄存器掩码，每条
指令从"掩码证明空闲、并且（callee-saved 时）prologue 已经保存"的寄存器里取 scratch；取不到
就设一个失败标志，整函数换回旧池重发一遍（旧文本逐字节不变）。这样 `r2/r3` 在有溢出、有
地址重建的函数里也能承载值。95 个单元的实测结果是**变差**：`-fopt-widepool -fopt-scratch`
单独是 7,169 → **7,171**（+2 条），配合 `-fopt-arghint` 是 7,106 → **7,127**（+21 条）；
8 个单元变化，只有 `stm32f4xx_hal_rcc.c`（−6）和 `stm32f4xx_hal_flash_ex.c`（−1）变短，
而 `HAL_DMA_Start_IT` 这类跨调用函数反而各多两条 `MOV`——参数在入口被搬进 callee-saved 寄存器、
调用前再搬回 `r2/r3`。根因是跨调用的值仍然不能住在 `r2/r3`（分配器的 cross 规则没变），
宽池给溢出函数多出的两个寄存器抵不过参数往返搬家的代价。这恰好说明 S145 的
"`nspill == 0` 才接受宽池"不是保守，而是这条路的边界。按"判据不达标即撤回"还原代码，
读数留在本节与 `docs/WIDEPOOL.md` §4.1。

S147（实验，实测后撤回）换到跨调用值的**住所**：放开分配器的 `cross` 规则，让跨调用值也能落到
r0–r3，由发射器在 RM_CALL 前 `STR`、取回后 `LDR`，每个这样的值占一个 `kslot` 帧字。第一轮把
`kallow` 也带进 `-fopt-arghint` 的提示分支，结果是灾难：`arghint + callkeep` 7,141 → **7,400**
（+228，13 个单元全变长，`hal_rcc.c` +95、`hal_dma` +35）——跨调用的入参本该一落地就搬进
callee-saved，被提示留在 r0 后每个调用点多出一对 `STR`/`LDR`。第二轮把提示从 `kallow` 里摘出去、
放开 victim 守卫，四组配对（单独 / `arghint` / `widepool` / `arghint+widepool`）**一律 +3 条**，
且只有 `stm32f4xx_hal_rcc.c` 一个单元变化（988→991）。原因是算术而非实现：`kallow` 只在 r4–r11
全占满时生效，全语料只有一个函数满足，而它本来就不溢出——callee-saved 每次调用 0 条、r0–r3
每次调用 ≥2 条，只有「本来会溢出且调用次数少于使用次数」的跨调用值才可能赚，这个条件一次也没触发。
按判据撤回，读数见 `docs/CALLKEEP.md`。四次尝试（S143 提示 / S145 宽池 / S146 按点 scratch /
S147 换住所）从不同角度撞到同一堵墙：r0–r3 是**非跨调用值**的便宜座位与发射器临时寄存器，
不是跨调用值的家。

S148（实验，实测后撤回）顺着"发射器不拥有局部变量"往下量，先把命题本身量崩了：全语料推荐管线
asm 里 `[sp,#N]` 只有 202 条（105 `LDR` + 97 `STR`），可前向折叠的 store→load 同偏移对 31 对；
而同一个文本里 `MOV` 有 1,063 条（478 条 reg,reg），`RM_PEDGE` 有 933 条、其中 837 条的源只被
边拷贝使用。所以真正的"局部变量代价"在**边拷贝与 phi 物化**，不在帧槽。S148 于是做 phi 边拷贝
与源共用寄存器（发射器 `a == d` 时本来就不打印 `MOV`）。第一版把这当成分配器的提示（复用 S143
的 `hint[]`、跑两遍分配），读数 `hint=651 acc=275 coal=0`：提示是"先猜后跑"，源自己在第二遍也
被重新分配走，两边永远错开、第三遍开始互相追着换寄存器。第二版改成线性扫描之后做一遍可验证的
家改写（源在边拷贝处真的死亡 `realuse==i`、新家在整个 join 区间内无主），读数：
候选 413，区间冲突拒 379，`cross` 拒 13，实际合并 **21**；实测单独 **−20 条**（7,172→7,152），
配 `-fopt-arghint` −53（7,119），再配 `-fopt-widepool` −90（7,082）。根因是寄存器供给：join 值的
live range 从前驱边一直延伸到 join 之后，新家必须**整段**空着，池里 10 个（宽池 12 个）给不出来——
宽池两个寄存器能把 −20 抬到 −90，正是这条的旁证。按判据撤回，读数见 `docs/PHICOAL.md`。

S149（`-fopt-split`，默认关、实测后保留）把 S148 的根因拆开做：区间冲突不是算错，是一对
`[defpos, lastuse]` 表达不了「值在块边界上就不再需要寄存器」。活性分析结果不再用完就 `free`，
每个值留一张按块的 live 位图 `bmask` 与块内占用区间 `blo`/`bhi`（live-out 扩到块末、live-in
扩到块首，块内定义/使用给精确位置）。冲突判定改成「同块、都在、且区间真的相交」，唯一放行的
相交是边拷贝本身（源在 `RM_PEDGE` 处结束、join 值在同一条指令开始）。据此分配器的 `used[]` 掩码
与驱逐候选都不再被不相交的值占位，分配后再扫一遍 `RM_PEDGE`，最终寄存器表里不冲突就把 join 值
搬到源的槽（跨调用值仍不进 r0–r3）。实测：基线 7,172 → 单独 **6,984**（−188），配 `-fopt-arghint`
**6,951**（−221），再配 `-fopt-widepool` **6,927**（−245）；逐单元 12 变短、83 不变、**0 变长**。
这是 S143 以来第一个真过 200 条门槛的密度收益，`make test-split` 五个夹具全绿、裁剪构建按名拒绝。
读数见 `docs/SPLIT.md`。

S150（实验，实测后撤回）把 S149 的「允许共享」补成「优先共享」：给每条 `RM_PEDGE` 记下
`phsrc[dst]=src`，分配 join 值时如果源已经落到某个寄存器，就把它作为 `rme_pick_reg` 的首选
（S143 的 ABI 提示优先）。六臂实测：`split` 6,984（−188）、`split+arghint` 6,951（−221）、
`split+hint` **6,979（−193）**、`split+hint+arghint` **6,946（−226）**、
`split+hint+arghint+wide` **6,924（−248）**——hint 只值 3–5 条，远低于 200 条门槛；
逐单元 1 变短、93 不变、1 变长（`hal_dma.c` 1,017→1,018）。根因是 S149 的**分配后合并已经是
完整的「优先」**：合并看最终寄存器表、不受分配顺序影响，而 hint 只在分配时刻有效（循环回边
的源尚未分配、或槽被仍冲突的值占着，两种情况都退化成无提示）。按判据撤回，`-fopt-splithint`
不再存在，读数见 `docs/SPLITHINT.md`。

差额的根因是**寄存器供给**：S149 证明 join 值的区间可以在边上切分，只要新家在一段内无主，
切分后 12 个寄存器（宽池）把 188 抬到 245，仍离 5,625 还差 1,302 条。再往下要的是
**分配器优先共享**（现在只是允许）、间接调用（`BLX r12`）与 64-bit 混合值形态。

差额的另一半根因是**发射器不拥有局部变量**：armcc 在函数入口把全局基址一次进 `r9` 再派生
`r10/r11/lr`，C 局部常驻寄存器、用 `UBFX`，join 直接落在已有寄存器上；值形态给每个赋值臂
物化一个值、再靠一条 `MOV` 搬进 join 值的家，全局基址每次使用都重装。
S148 把这条量细了：帧槽只占 202 条（31 对可前向折叠），真正的量在 933 条边拷贝 / 837 条纯边值
与 1,063 条 `MOV`（478 条 reg,reg）。S149 又把「整段 live range」这个约束拆掉：join 值的区间
在块边界上切分后，只要新家在一段内无主就能共享，于是 −188 抬到 −245——但寄存器总数不变，
12 个值在 95 个 TU 上撑 6,937 条（S151 修正后，见下），离 5,625 还差 1,312 条。
跨过 1.0× 要做的是 alpha-5 全量寄存器分配 / 分配器优先共享 / mem2reg 级重写（重设计三条
RMIR 形式），不是再加一个 peephole。**尚未超过 armcc**
（最好的一臂 6,937 / 5,625 = 1.233×，S151 修正后）。

### S151：间接调用（撤回）+ S149 健全性修正（保留）

S151 让值形态发射器支持间接调用 `BLX r12`（callee 落 r12、`ORR #1` 置 Thumb 位、间接 void
调用无条件 push 死值以对齐 stack machine 的 `IR_POP`）。功能正确，straight-line 与 1–4 实参
间接调用都大幅变短，**但 95 TU 语料里没有任何间接调用函数，收益 0**，按 200 条门槛撤回代码
（补丁留档，见 `docs/CALLIND.md`）。

调试「循环内间接调用错码」时定位到这是 **S149 的独立健全性缺陷**：per-block extents 的
`bmask` 漏记「活跃穿透块」（值 live-in 且 live-out、块内无 def/use/PEDGE），冲突判定直接
跳过该块，于是循环承载的跨块不变量与边界上的边拷贝被分到同一寄存器、被覆盖。**纯 split
即可错编**（`sp_carry` 夹具：循环外取数组指针、循环内 `q[i]`，缺陷版 `UC_ERR_READ_UNMAPPED`）。
修正为 10 行 `RME_BSET(bmask, ...)`，已保留、已进 `tests/run_split_tests.py`。它把 split 真实
收益从 6,927（−245）校正为 **6,937（−235）**：差出的 10 条正是缺陷错共享掉、必须补回的正确
指令。细节见 `docs/SPLIT.md` §6。

### S152：64 位混合值形态（实测 −79，撤回）

S152 量了「让值形态支持 64 位值」这条路：今天 `rme_eligible` 对带 64 位值的函数整体拒绝
（`RM_R_64`），全语料涉及 4 个函数、373 条 IR。用 lo/hi 两字的 C 结构等价物在 BASE 12 开关
下实测：`HAL_FLASH_Program` 66→42、`_IT` 51→31、`FLASH_Program_DoubleWord` 44→9（3 个
161→82，**−79**）；`HAL_RCC_GetSysClockFreq` 反而 84→109（4 个局部变量在值形态下大量 spill，
prologue 涨到 `PUSH {r4-r12, lr}`）。合计 −54～−79，**低于 200 门槛**，按规则不实现、不动
`backend_arm.c`，只留 `docs/RMIR64.md` 的读数与实现要点。复现：`D:/AItools/tmp/s152_measure.py`、
`s152/dw32.c`、`rcc32.c`。

### S153：join 值的边切分余量（上界 199，不新增机制）

「join 值的 live range 在边处切分」**S149 已经实现**（`-fopt-split` 的 per-block extents +
`rme_split_conflict` + `rme_split_merge`），S151 修健全性缺陷后实测 −235（7,172 → 6,937）。
S153 不造第二套机制，只量天花板：插桩数出全语料 566 个 phi、1,120 条边，不开 split 时最终
文本有 663 条边 `MOV`，开 `split+arghint+wide` 后只剩 **199** 条。上界 199 < 200 门槛，且其中
溢出（34）、跨调用落 r0–r3（21）按 ABI 必须付，真冲突（96）要区间分裂、每次分裂插一条 copy，
净 0。故不新增 pass、不改代码，只留 `docs/EDGESPLIT.md`（含复现与跳过原因表），并把
`docs/PHICOAL.md` 候选表里「需要区间分裂」改成「S149 已实现，剩余上界 199」。复现脚本
`D:/AItools/tmp/s153/{measure,stats2,mov,xcheck}.py`，插桩已 `git checkout --` 还原。

### S154：装帧与溢出策略的余量（溢出已为 0，装帧上界 59，不新增机制）

「装帧/溢出」这条线量下来的结论是**推荐配置下已无余量**。溢出侧：在
`-fopt-split -fopt-arghint -fopt-widepool` 下值形态的 187 个函数**全部 `nspill = 0`**，帧字节
从 1,076 B 降到 892 B（等价「只剩局部变量」）；基线的 145 个溢出槽里 110 个属于
`HAL_DMAEx_MultiBufferStart_IT` 的值形态候选，而该候选本来就被 `-fopt-bot2` 淘汰、最终文本
根本不付这笔，所以溢出收益早已计入 S149 的 −235。装帧侧：最好一臂 `PUSH` 170 / `POP` 228 /
`SUB` 28 / `ADD` 60，`PUSH` 是每函数 1 条、`POP` 是每返回路径 1 条的地板，可动的只有帧调整
88 条——「帧折进 `PUSH`」受 Thumb 寄存器升序编码约束只能覆盖 ≤16 B 的 7 个小帧（上界 14）、
「共享尾声」只对有帧函数有效（上界 45），合计 **59 < 200**。故不新增 pass、不改代码，只留
`docs/FRAMESPILL.md`（四臂实测、溢出/帧两本账、两条路径的上界与复现），并在
`docs/PHICOAL.md` 候选表补一行收口。复现脚本 `D:/AItools/tmp/s154/{batch,fr,tail,fold,spm,s154b}.py`，
插桩已 `git checkout --` 还原。

### S155：rme 覆盖率（IRQ 放行 −78，其余不可迁或已记账，不实现）

「最后几个栈机函数能不能迁到值形态」量下来的结论：95 TU / 212 个函数里**栈机只剩 8 个、
620 条**（8.9%）。先纠正口径：`[r6]/[r7]` 访存**不是**帧访问数——三种最终文本里只有栈机
用帧指针，值形态与值驻留发射器都拿 r6/r7 当值寄存器，判定栈机只能用 `MOV r6, sp`。
这 8 个函数五类去向：5 个是 `is_irq` 被 `rme_eligible` 一刀拒收，放行后实测 **−78**
（6,937 → 6,859，`HAL_FLASH_IRQHandler` −42、`HAL_GPIO_EXTI_IRQHandler` −13、
PVD/NMI/SYSTICK 各 −5、`stm32f4xx_it.c` 8 个弱处理各 −1），发射文本与栈机同款收尾
（`POP {…, pc}` / `BX lr`、用到的 callee-saved 全保存），语义已逐函数核对、无一变长，
但 78 < 200；`MX_GPIO_Init` 值形态反而多 2 条；`FLASH_Program_DoubleWord` 是 64 位
（S152 已量 −35）；`HAL_DMA_IRQHandler`（333 条）按 `docs/EXPR_MODEL.md` §57.5 的定论
保持拒绝（汇合处栈深不一致 + 8 处 `BLX ip`）。故不实现、不改代码，只留
`docs/RMECOV.md`（口径纠正、8 函数账本、五类原因、IRQ 放行实测与语义核对、复现）与
`docs/PHICOAL.md` 候选表一行。脚本 `D:/AItools/tmp/s155/`，插桩已 `git checkout --` 还原。

### S156：分配模型（换掉线性扫描的上界 ≤200、对 armcc 净值 120，值形态零溢出，不实现）

「换掉线性扫描、上图着色/拷贝合并」量下来的结论是**余量为零、上界恰好卡在 200、净对 armcc
只有 120**。给值形态发射器 `ark_rmemit_function` 统计行临时加 `spill=%d`（`F->nspill`）后，
官方 `BASE+BEST` 跑全部 95 TU 得 `taken=189 / left=23 / spill_vals=0`——212 个函数里被值形态
接管的 189 个**一个值都没有溢出**；alpha-2 压力（`ARKCC_RMIR_LS=1`）给 5 个寄存器才出
`spills=37`（28 函数），给 8 个 `spills8=0`，现行池 10/12 无供给缺口。真正还落栈的 95 条
`pp_spill` **全落在 9 个栈机函数**（`HAL_DMA_IRQHandler` 52、`HAL_DMAEx_MultiBufferStart_IT` 30、
`HAL_FLASH_IRQHandler` 5、`FLASH_Program_DoubleWord` 2、其余 IRQ 各 1），是栈机发射器的账
（S155 IRQ 放行 −78），换值形态分配器碰不到。唯一还能榨的寄存器间 `MOV` 合并，文本层可重命名
上界实测 **200**（栈机 22、值形态 178；其中参数目的 142 为 ABI 半强制、池目的保守子集仅 58），
对 armcc 的 `MOV` 净差 120——即便乐观取 200 也跨不过门槛。故不实现、不改代码，只留
`docs/ALLOCMODEL.md`（四证据、家族账、复现）与 `docs/PHICOAL.md` 候选表一行；脚本
`D:/AItools/tmp/s156/`，插桩已 `git checkout --` 还原。

### S157：常量池（「pool 0」是口径错，池已在用 846 vs 391，litpool 已兑现 −1,422，余量上界 185，不实现）

「常量池 pool 0 vs 391」这个起点本身是**分类器口径错**：arkcc 的 32 位常量走符号形式字面量池
（`LDR rX, .Llit_N` + 尾部 `.word`），S156 的家族分类器只认 `LDR rX,[pc,#imm]` 直写形式，把
846 条池装载误记进 `mem`。按符号形式重数：**arkcc 池装载 846、armcc 391**，arkcc 反而多 455，
「补回 391」的方向不存在。池通道也早已在吃收益：`-fopt-litpool` 在 `BASE` 里，关掉它全语料
从 **6,937 涨到 8,359（+1,422）**；`-fno-opt-constcache` 仍是 6,937（候选对已被池化 + `--reloc-data`
poison，0 收益）。剩下只有两块：15 对 `MOVW/MOVT` 全在 4 个 `__arkcc_init_globals`，是
`.arkdata`/`.arkdatasym` 链接器补丁值（litpool 按设计拒收，改写成池只值这 15 条）；同一常量
重复装载 **458 次 / 181 站点 / 62 函数**，其中 219 在 `HAL_DMAEx_MultiBufferStart_IT`（1,175 vs 447，
属 S155 栈机覆盖率账，差 728）。把常量常驻 callee-saved 寄存器的上界：每常量独立 PUSH/POP
（Σmax(0,c−3), c≥4）**185**，每函数共享 PUSH/POP 取 top-4 **149**；且 `-fopt-regalloc` 已占用
r8-r11 热点槽，实际可落地更接近 149。乐观合计 **15 + 185 = 200，正好等于门槛**，两端都是
零额外 MOV、高寄存器全空的理想假设——**不能突破**，按规则不实现、不改 `backend_arm.c`，只留
`docs/POOL.md` / `.en.md`，`docs/PHICOAL.md` 候选表一行，`docs/ALLOCMODEL.md` §3 家族表脚注
（纠正 `pool 0`）。复现脚本 `D:/AItools/tmp/s157/pool.py`；armcc 侧必须设
`TMP=TEMP=TMPDIR=D:/AItools/tmp`（否则得 4,575 的错总数）。

### S158：整个 IR/表达式物化模型（文本层可折叠严格 60 / 宽松 176，展开率要压 19% 在寄存器分配上，争用 r8-r11，不能突破 200）

「整个 IR/表达式物化模型」不是一个开关，而是「每个 IR 操作被展开成几条指令」这件事。两头量死：
**IR 侧** `ARKCC_DUMP_IR=1` 逐 TU 得 95 TU / 212 函数 / **16,588 个 IR 操作**，落到 **6,937 条**汇编
（0.418 条/操作，约 2.4 个操作合一；剔除 `LABEL` 1,719 + `FUNC_BEGIN`/`FUNC_END` 424 后可执行 14,445，
0.480）；`PUSH_INT` 4,946 + `BINARY` 2,615 + `PUSH_VAR` 1,427 + `LOAD_IDX` 1,119 是主干，`PUSH_*`/`POP`/`DUP`
已被成对折叠。要够 5,625 需把展开率再压 **19.0%**（0.418→0.339），不是一条 peephole 的量级。**文本侧**
在最终 6,937 条上按两档口径普查「单次物化即可折叠」的形状：**严格口径（整块单定单用）只剩 60 条**
（地址 11、块内装载 CSE 38、移位并入操作数 2、ITE 折分支 9），**宽松口径（下 1–2 条内被消费）176 条**
（地址 46、装载 CSE 38、移位 28、ITE 36、栈槽重载 28）。地址 46→11 与移位 28→2 的落差正是「值被多处
共享」——地址物化**已经高效**，不是浪费；宽松 176 里至少 61 条是伪机会，真实上限约 115。另一类跨块常驻
（常量 185/149、`MOV` 合并 200 净值 120、帧溢出 59、rme 78）**不能与这 60 条相加**：它们争用同一组
r8-r11，而 `-fopt-regalloc` 已占满热点槽。历史佐证同量级（`docs/EXPR_MODEL.md` §103.4：`MOV #imm` 被
下条三地址消费 816 中仅 2、`ADD/SUB rD,rS,#imm` 后接访存 128 中仅 32；§104.2 五条文本改写合计 145 =
2,223 的 6.5%）。**不能突破 200**，不实现、不改代码，只留 `docs/EXPRMAT.md` / `.en.md` 与候选表一行。
复现脚本 `D:/AItools/tmp/s158/{build,ircensus,ircensus2,census2,census3}.py`。

### S159：调用约定/ABI 侧（可回收 69 条、净值 +40，marshalling 后缀 290 vs 157，不能突破 200）

「调用约定/ABI 侧」指两件事：调用点把实参摆进 `r0-r3`（或栈）的开销、返回点把结果从 `r0` 搬到使用位置的
`MOV` 开销。这一层此前已被三轮啃过且都 <200 或负收益：`ARGHINT`（S143，已实现参数寄存器提示）、
`CALLKEEP`（S147，让值跨调用常住 `r0-r3`，实测 **+3 已撤回**）、`TAILCALL`（已实现）、`CALLIND`（S151，实测 0）。
本轮量残余：**规模**用「连续 marshalling 后缀」（从 `BL` 往前扫到首个非写 `r0-r3`/压栈的指令）——全语料
212 函数 6,937 条里共 **290 条**（armcc 157），占文本 4.2%（armcc 2.8%），均 1.59 条/调用（armcc 1.03）；
分项 `LDR` 63/33、`MOV #imm` 43/20、`MOV reg` 80/56、`ALU` 94/24、压栈 10/24；`LDR`/`ALU` 的大头是「先算进临时再
`MOV r0,x`」，属 S158 的落寄存器账，不是 ABI 搬运。**可回收**在 184 个共有函数（ark 6,424 / arm 5,026）上逐条数：
参数侧 `arg_reg_src_dead`（源调用后已死，可合并）**34** vs 22、`prologue_param_notlive`（被调方参数不跨调用，
可留原地）**12** vs 5；返回值侧 `ret_mov_keepable`（结果不必搬）**10** vs 0、`ret_mov_dead` 3 vs 2、
`ret_str_sp`（返回即落栈）**7** vs 0、`ret_spill_reload`（落栈又装回）**3** vs 0。**可回收合计 69**
（参数 46 + 返回 23），armcc 同口径 29，**净值 +40**。样本：`FLASH_Program_DoubleWord` 调用前 `MOV r3,r0;
MOV r0,r5; MOV r1,r7; MOV r2,r4` 四条源全死；`HAL_DMA_DeInit` 入口 `MOV r4,r0; CBNZ r4` 的 `r4` 不跨调用、
可 `CBNZ r0`。**结论**：69 只占要砍的 1,312 的 5.3%，连 200 三分之一都不到；且拿满这条量所需「常住 r0-r3」
机制正是 S147 实证的 +3 负收益。**不能突破 200**，不实现、不改代码，只留 `docs/ABIMAT.md` / `.en.md`
与候选表一行。复现脚本 `D:/AItools/tmp/s159/{armbuild,abi_final,abi4,abi5}.py`。

### S160：跨函数 IPO/LTO 侧（整程序最省 −6，内联 +30/+188/+35，不能突破 200）

`--ipo`/`-flto`、跨 TU 内联、`--const-global`、静态剪枝、`--split_sections`、`-c --obj-ir` +
`-link --lto`、部分链接 `-r` 都是已完成功能（`docs/IPO_LTO.md`/`OBJ_IR.md`/`PARTIAL_LINK.md`），
本轮只量「整程序比 95 个单 TU 加起来省多少」。测量件：`-DARK_POOL_SIZE=1GB` 的临时二进制
（默认 256 MB 池装 95 个 TU 的 IR 会 `memory pool exhausted`），仓库默认值不动。六臂（同 95 TU、
BASE+Best15、`-O2`）：单 TU 6,937 / `--ipo --no_autoinline` **6,931（−6）** / `--ipo` **6,967（+30）** /
`--ipo --const-global` 6,967（与上一臂逐字节相同）/ `--ipo --size-weight=0` **7,125（+188）** /
`--ipo --size-weight=9` **6,972（+35）**。**内联必亏的算术**：Thumb 调用 = 1 条 `BL`、被调方最小 3 条
（`HAL_GetTick`），98 条跨 TU 边只指向 16 个被调方、其中 68 条是 `HAL_GetTick` → 3 条体复制到 68 点
净 +136；`BL` 从 220 压到 114/99/138 也换不回来。唯一能赚的是单点被调方的序言/尾声，9 个单点被调方
合计 **24 条**（理论上限）。**常量传播 0**：语料文件作用域 `const` 只有 `AHBPrescTable[16]`、
`APBPrescTable[8]` 两个数组，判据全不收。**死函数**：`--ipo` 只剪 `static`（设计），内联腾空 16 个/
95 条但调用方长了 131；全程序可达性 179 个函数/5,679 条（82%）不可达，但两边 per-TU 文本口径都含它、
真固件由链接器同样剔除、编译器剪外部符号不健全 → 不算收益。armcc 5.06 无 `--lto`，这一维度是
「我们有、它没有」。**结论：不能突破 200，`--ipo` 侧已封闭，不实现、不改代码**，见 `docs/IPOGAIN.md`。

### S161：每函数代码生成侧（严格可删 50/可删 42，九合一开关 −36，不能突破 200）

前五层量的是「IR 长什么样」，本轮量「同一份 IR 还能不能变短」。口径：Best 15 臂、95 TU、`-O2`，
6,937 条 / 16,588 IR ops = **0.418 asm/op**。三条证据：① **逐函数配对差分**（184 对）：函数对函数
6,570 vs armcc 5,157 = **+1,413**，102 个更长（毛 +1,559）、29 个更短（毛 −146）、53 个相等；
先做两处口径修正——armcc 5,625 里有 **468 条 `__rev16/__revsh/__rrx` 助手体**（arkcc 一条不带，
按 `.text` 5,157 才对等），arkcc 多出 **26 个 out-of-line 函数 367 条**（都有真实 `BL`，armcc 全内联
不留体）；超额头部 `HAL_DMAEx_MultiBufferStart_IT` +192（1175/983）、`HAL_DMA_IRQHandler` +161
（332/171）、`HAL_RCC_OscConfig` +114、`HAL_GPIO_Init` +77、`SystemCoreClockUpdate` +63。
② **严格活跃性死写**：粗口径 411（353 写 + 58 装）中 **168 条是返回值占位**（`MOV r0,#k` 紧跟
`POP {…,pc}`）、20 条是 `IT` 块内 `MOVEQ/MOVNE` 成对赋值、15 条 `MOVW/MOVT` 常量对、约 60 条是函数
边界/局部标签未分块的合并块 → 修正后只剩 **50**（12 栈槽重复重装 + 14 字面量池死装 + 14 死寄存器写
+ **8 条 MMIO 易失读不可删**）→ 可删 **42**，集中在 `HAL_DMAEx_MultiBufferStart_IT` 16、
`HAL_DMA_IRQHandler` 15。③ **已实现开关实测**：九合一 `bt2` **−36**（`ubfx` −22、`gvn` −13、
`bittest` −1；`deadins/deadpush/copyprop/live/peep/bitmask` 均 **0**，因为已在默认管线内）。
上限 42 与实测 36 贴得很近，说明这条线不是没实现而是没料；要追平需 −1,312（−18.9%），差 26 倍。
**结论：不能突破 200，不实现、不改代码**，`-fopt-ubfx` 保持默认关，见 `docs/CODEGEN.md`。

### S162：结构层重做 IR 模型（压到 0.339 需换掉栈机 IR；可兑现 240 毛额 / 安全 51，不能突破 200）

前七轮都在 IR 定形之后动手，本轮第一次回头改 IR 本身。0.418（6,937 / 16,588）压到 0.339
（5,625 / 16,588）要省 **1,312**，等于消掉与 armcc 逐函数配对差距（186 对 6,570 vs 5,157 =
**+1,413**）的 **92.9%**。逐类算术差分把这 1,413 摊满：**地址/常量反复重装 +709（50.2%）**
（`ldrlit` 806/391 +415、`immmov` 595/389 +206、`MOVW/MOVT` 88/0 +88）、`pushpop` +220（其中栈上临时
95/2）、`load`+`spill_load` +183、`logic` +179、`movreg` +117、`store`+`spill_store` +93，负项
`shift`/`addsub`/`branch`/`cmp`/`extend`/`other` 合计 −111。形态：**846 条字面量装载只有 388 个不同符号
（2.18 次/符号，armcc 391 条）**；`HAL_DMA_IRQHandler` 里一次间接调用退化成
`PUSH {r0} … PUSH {r5}; POP {ip}; ORR ip,ip,#1; POP {r0}; BLX ip`（9 条，寄存器 IR 5 条）；
**450 次同块重复字段装载里合法只有 16 次**（339 次目标寄存器活不过一条语句、95 次被中间存真实别名挡掉）。
oracle 上限逐项加总 **1,636**（目标的 1.25×，即须同时拿满几乎每一项）；严格合法后 **240 毛额**
（字面量去重 77 + 多余零扩展 31 + 栈上临时 95 + 槽往返 17 + 字段 CSE 16 + MOV 往返 4），
扣掉与 S161 严格 50 的重叠约 **190–210**，其中不依赖寄存器分配的安全子集只有 **51**。
变体臂交叉验证：`-fopt-pushpop` 已吃掉 141→95（−30），剩 95 条它吃不掉；`-fopt-gvn` −13 条但
字面量重装 77 一条没动。**结论：不能突破 200，不实现、不改代码**，要拿 1,312 只能把栈机 IR 换成
带虚拟寄存器/SSA 的形态再加全局分配（一次重写，且会重算现有五条通道的收益），见 `docs/IRMODEL.md`。

### S163：虚拟寄存器 IR（换掉栈机、带活跃区间与全局分配的三地址 IR 能兑现 380–472，**本轮首次破 200 门槛**，但只到 1.149×–1.166× armcc，需 S8b 全量重写，不实现）

前八轮的五个文本通道都已走到顶，本轮第一次量「IR 本身换成三地址 + 全局分配」能拿回多少。先做对照臂：
`-fopt-vreg` / `-fopt-vstack` / `-fopt-slotreg` / `-fopt-coalesce` / `-fopt-constcache` 在 Best15（6,937）上
**全部 ±0**（前四个产物逐字节相同），`-fopt-regalloc-near` / `-fopt-vreg -fopt-regalloc` **+6**、
`-fopt-gvn` **−13**、`-fopt-ssaemit` / `-fopt-rmemit` **+489** —— 文本改名这条路已到顶，且「先换形态后补分配」
会出现比今天更差的中间态（+489）。

真正可兑现的是五类合法化：① **值保留毛额 501**（literal **458** / 846 次装载 / **388 个不同符号**，frame 40，
field 3 严格；按 key 化活跃区间着色，K=3/5/7/8 净 **302 / 343 / 377 / 394**，代价是 65 个函数里 **17 个本无
PUSH** 需新增 `PUSH/POP` = −34）；② **拷贝合并 289 → 真可省 47**（entry 74 + 调用前参数 74 + 返回搬出 64 +
返回值准备 30 全被 ABI 逼出来）；③ 重复立即数物化 **35**（`constcache` 的 `CC_MIN_COUNT=5` 且只吃 MOVW/MOVT
对，故覆盖不到）；④ 单寄存器 `PUSH/POP` 空转 **13 对 = 26**；⑤ `AND #imm` + `CMP #0` → `TST` **4**；块入口
`MOV rD,rS` **0**（无 join 边拷贝，靠复制块）。

四档投影：K=3/5/7/8 净 **380 / 421 / 455 / 472** → 落地 **6,557 / 6,516 / 6,482 / 6,465** =
**1.166× / 1.158× / 1.152× / 1.149×** armcc，仍差 **932 / 891 / 857 / 840**。**这是第一处过 200 门槛的维度**，
但兑现路径只有 S8b（换掉栈机 + 全局分配的全量重写），`docs/RA_MODEL.md` §4.1a 的冻结判据（上界够不到 5,619
→ S8b 不开工）在这一档仍成立（最好 1.149× 也够不到），且已有 `-fopt-rmemit` +489 证明中间态更差。
**结论：能破 200、破不了 armcc，不实现、零源码改动**，两条口径（200 门槛 vs 5,619 目标）的冲突交给后续
决策，见 `docs/IRVREG.md` §10。

### S164：字面量/基址保留真实现（`-fopt-keep`）——净省 **60 条（−0.86%）**，远不到 K=5 的 300 判据，**默认关、opt-in**

按 `docs/IRVREG.md` §10 落地顺序第 ① 项真写了代码，不是预算：文本层 pass 跟在 `ark_orphanframe_function`
之后，把一个字面量池字 `.Llit_n` 或帧槽 `[sp,#n]`/`[r6,#n]` 的**首次**装载留在 callee-saved 寄存器，删掉同一
key 的后续装载并把读者改指过去；加宽 PUSH/POP 表、同步把 `SUB/ADD sp, sp, #n` 减 4 字节/寄存器，所以加宽不花
指令。实测 95 TU / Best15：**6,937 → 6,877（−60，−0.86%），字节 276,870 → 275,807**；11 个单元变化（最大
`hal_flash_ex` −12、`ll_utils` −10、`gpio` −9），28 个函数变化，无增长，其余 84 单元逐字节同。差分执行
（4 个触发夹具 54→50/121→118/81→78/69→68、2 个拒绝夹具逐字节同、40 个随机程序 10 个触发）值与 512 字节
SRAM 快照全部一致。S163 的 501/K=5 343 是**不含支配性约束的毛额**，真实现时塌缩成「多数 key 只装载一次 /
值跨块不存活 / 后续装载非支配」，拒绝统计：`consumer/dom` 80、`livepastblock` 54、`nodom` 49、`blockend` 21、
`rewritten` 6、`no holder` 4、`itbranch` 1，167 个函数有 key 但零收益。**低于 200 门槛 → 默认关**
（`-fopt-keep` opt-in，`ARKCC_FEATURE_OPT_KEEP` 可裁掉，编进 0 时按名拒绝 `C3900U`）。本轮同时修掉一个
严重 bug：收尾误发 `POP {..., lr}` 使函数落进常量池；并记录一处既有误编译旁证（`-fopt-split` + `-fopt-bot2`
同开时循环变量被写坏，属 S149，未修）。见 `docs/KEEP.md`。

### S165：真拷贝合并真实现（`-fopt-coal2`）——净省 **20 条（−0.29%）**，远远不到 200 的门槛，**默认关、opt-in**

按 `docs/IRVREG.md` §10 落地顺序第 ② 项真写了代码：文本层整函数 pass（`ark_orphanframe_function` 之后、
`ark_coal2_function` 位于 `ark_keep_function` 之前），在最终文本上对块内 `MOV rD,rS` 做两个方向的合并
——forward 把后续读 `rD` 改指 `rS` 至下一个写点，backward 把 `rS` 的唯一产出回改成写 `rD`；另有 rule 0
直接删死拷贝；`IT` 块、寄存器列表、writeback、`BL/BLX` 的实参寄存器、r6 帧指针一律拒收，每条改写行先过
`lv_same` 往返校验再 `lv_repl_reg`+`lv_rebuild` 发射并 `pp_splice`。实测 95 TU / Best15：**6,937 → 6,917
（−20，−0.29%），字节 276,870 → 276,572**；4 个单元变化（`hal_flash` −12、`hal_flash_ex` −4、`dma_ex` −3、
`gpio` −1），20 条拷贝被删、19 行改名，无增长，其余 91 单元逐字节同；与 `-fopt-keep` 可加（6,857）。差分执行
3 个触发夹具 81→77/61→58/61→59 + 1 个拒绝夹具逐字节同，值、512 字节 SRAM 快照、sp 全一致。S163 的「47」只
校验了 src 死亡 + dest 不 live-in，没校验改名区寄存器复用/硬屏障/同指令读改写，真实现塌缩到 20；离线复算
（顺带修了离线库 5 个 bug）拒绝原因：块内无人再读 rD 的 ABI 搬运 176、改名区 rD 被同指令读改写 80、硬屏障
59、块内找不到 s 产出 310；跨块前向改名上限 0。**远低于 200 门槛 → 默认关**（`-fopt-coal2` opt-in，
`ARKCC_FEATURE_OPT_COAL2` 可裁掉，编进 0 时按名拒绝 `C3900U`）。见 `docs/COAL2.md`。

### S166：重复立即数物化真实现（`-fopt-immreuse`）——净省 **17 条（−0.245%）**，远远不到 200 的门槛，**默认关、opt-in**

按 `docs/IRVREG.md` §10 落地顺序第 ③ 项真写了代码：文本层整函数 CFG must-analysis pass
（`ark_coal2_function` 之后、`ark_keep_function` 之前），把 `-fopt-remat` 的直线段规则推广到控制流图。
状态是 rX → 常量 id，非 entry 块 IN 为所有前驱 OUT 的交集，转移时物化设置 id、其它指令按 `lv_rw` 写集合
kill、`IT` 及其覆盖指令清空全部寄存器；物化位置寄存器已持有同一 id 就删掉整条。只接受纯数字
`MOV/MOVW rD,#imm` 与 `LDR rD,.Llit*`（`MOV`/`MOVW` 不混用），只删不增不改写；未解析分支目标、`!`、
post-index、writeback、非 `lr` 的 `BX`、除 `POP` 外写 pc、key 超过 1024 的函数整函数不动；只有 entry
可达块会被处理。实测 95 TU / Best15：**6,937 → 6,920（−17，−0.245%），字节 276,870 → 276,490**
（4 MOV + 13 LDR）；9 个单元变化（`hal_flash` −5、`hal_cortex`/`hal_flash_ex`/`hal_pwr`/`ll_utils` 各 −2、
`gpio`/`main`/`hal`/`system` 各 −1），无增长，其余 86 单元逐字节同；前后序与帧调整逐字节不变。差分执行
3 个触发夹具 79→78/79→78/71→69 + 1 个拒绝夹具逐字节同，值、512 字节 SRAM 快照、sp 全一致。S163 的「35」
是忽略 CFG/分支臂的线性扫描估计，且 remat 已在基线贡献 108 条（`-fno-opt-remat` 7,045）；`CC_MIN_COUNT`
5→2 的 constcache 路线几乎无重复对且 c=2 净 0 指令、MOV 进缓存不省条数，故未启用而改用 CFG 数据流实现。
**远低于 200 门槛 → 默认关**（`-fopt-immreuse` opt-in，`ARKCC_FEATURE_OPT_IMMREUSE` 可裁掉，编进 0 时按名
拒绝 `C3900U`）。见 `docs/IMMREUSE.md`。

### S167：函数级三地址值保留与编号（`-fopt-3addr`）——Best 15 臂净省 **204 条（−2.94%）**，**首次越过 200 门槛**；推荐管线口径 −170 未过，**默认关、opt-in**

按 `docs/IRVREG.md` §10 落地顺序第 ④ 项真写了代码：值形态三地址 RMIR 上的函数级值保留与编号
pass（`ark_rmemit_function` 内 `rme_dce` 之后、CFG 表与活跃区间之前）。**不是 S8b 全量 IR 重写**，
而是把跨兄弟分支 / 多条 switch 链的重复物化补上：class A 对宽常量（非修改立即数的 `RM_MOVI`）和
`RM_LEASYMBOL/LEAFUNC/LEASTR/LEA` 做同 key 合并——有支配者则改名到支配者，无支配者则取组员块支配集
交集，提升到 LCA 块首个非 `LABEL/PARAM/GETARG` 指令前插入新 def 并 NOP 原定义、改读者；`u > cnt+2`
（uses 超定义数 2 条以上）整组跳过；class B 对 `RM_ALU/ALU1/TRUNC` 做支配者 GVN（`+ & | ^` 可交换，
最多 8 轮）。合并值写进 `F.rmop/rmcnt`（remat 预算 = 被删组员定义数），12 处 `F.rm*` remat 守卫放宽为
`ADDRKEEP || 3ADDR`；3addr 开时跳过 `gvn`/`addrkeep`。结构异常/分配失败返回 −1，调用方放弃值形态回退。
实测 95 TU / **Best 15 臂：6,937 → 6,733（−204，−2.94%），字节 276,870 → 272,804**；14 单元变化
（`hal_rcc` −72、`hal_rcc_ex` −25、`ll_utils` −17、`hal_flash` −16、`hal_flash_ex` −14、`hal_exti` −13、
`hal_gpio` −11、`main` −10、`system` −10、`hal_pwr` −7、`gpio`/`hal_cortex`/`hal_pwr_ex` 各 −3、
`hal_dma` 条数同 1,015 但文本变），无单元增长、其余 81 单元逐字节同；函数集合不变，45 个变短，唯一变长
`main` 17→18（+1，+2 allowance 有界副作用）。阈值扫描：`u<=cnt` 6,741（−196）、`+1` 6,739（−198）、
**`+2` 6,733（−204，采用）**、`+4` 同 6,733。**在正式 12 旗标推荐管线（7,172）上只省 170（7,002，−2.37%），
差 30 条未过 200 门槛** → 按推荐管线口径**默认关**（`-fopt-3addr` opt-in，`ARKCC_FEATURE_OPT_3ADDR`
可裁掉，编进 0 时按名拒绝 `C3900U`）。差分执行 3 触发夹具 74→71/87→84/76→73 + 1 拒绝夹具逐字节同，
值、512 字节 SRAM 快照、sp 全一致。S163 的 380–472 仍是 S8b 全量重写账；`HAL_DMAEx_MultiBufferStart_IT`
的 219 条重复 `.Llit` 因寄存器压力 remat 回退未降。见 `docs/3ADDR.md`。

### S168：S8b 虚拟寄存器版值形态 IR 重写（`-fopt-vregir`）——Best 15 臂净省 **213 条（−3.07%）**，比 3addr 再 **−9**；推荐管线增量仅 −2，**默认关、opt-in**，仍未追上 armcc

按 `docs/IRVREG.md` §10 落地顺序第 ⑤ 项实现：值形态三地址 RMIR 上的虚拟寄存器版 pass，是 S167
`-fopt-3addr` 的超集。在 `rme_3addr` 内以 `vreg` 标志分叉：class A 的使用数门槛对 vregir 取消
（`!vreg && u > cnt+2` 才跳过，单独在 3addr 上去门槛测 6,733 → 6,725，−8）；新增 `r3_gvn_hoist`，
按 (op, aux, val, src0, src1) 分组，无支配关系的同 key 纯计算（`RM_ALU` 非 `DIV/MOD`、`RM_ALU1`、
`RM_TRUNC`）在操作数于 LCA 插入点已可用时提升到所有组员块最深的共同支配者并新建 vreg 改写读者；
S139 `rme_gvn`/`rme_gvn_loads` 在 `vregir || (gvn && !3addr)` 时调用（**装载 CSE 全语料 0 命中**，
如实记录）；`addrkeep` 让位。实验过的**窄常量合并为负收益已撤销**（6,937 → 7,253/7,244/7,190）。
实测 95 TU / **Best 15 臂：6,937 → 6,724（−213，−3.07%），字节 276,870 → 272,621**；14 单元变化
（`hal_rcc` 867、`hal_flash` 497 相对 3addr 再 −5/−4，其余 12 单元与 3addr 相同），无增长，81 单元
逐字节同；相对 `-fopt-3addr`（6,733）增量 **−9**；与 `3addr+keep+coal2+immreuse` 叠加 6,688 → **6,677**，
增量 **−11**。**12 旗标推荐管线 7,172 → 7,000（−172），相对 3addr 的 7,002 只再 −2，远未过 200 门槛**
→ **默认关**（`-fopt-vregir` opt-in，`ARKCC_FEATURE_OPT_VREGIR` 可裁，编进 0 时按名拒绝 `C3900U`）。
差分执行 4 触发夹具 74→71/87→84/76→73/71→70（`pure_hoist` 验证 `r3_gvn_hoist`）+ 1 拒绝夹具逐字节同。
`OFF IS OFF` 逐字节成立。**仍未超过 armcc**：全 7 开关 6,677 / 5,625 = 1.187×（还多 1,052 条），
推荐管线 7,000 / 5,625 = 1.244×。

### S169：S8b 值形态 IR 全量覆盖（`-fopt-fullir`）——Best 15 臂净省 **222 条（−3.20%）**，**首次以 222 条过 200 门槛**；推荐管线 7,172 → 6,971（−201）；仍未追上 armcc

S168 的值形态三地址 RMIR 仍把三类函数整函数拒回栈机（IRQ、间接调用、64 位）。本轮 `-fopt-fullir`
在同一 RMIR + 全局线性扫描分配器（`rme_alloc`）链路上全部放行：`is_irq` 函数按 `EXC_RETURN`
路径放行；间接调用把 callee 作 `args[0]`（停 r12、Thumb 位置 1、`BLX r12`，void 间接调用保留
一字占位）；64 位值用**两个 32 位 vreg 对（lo,hi）**表示——`IR_GETARG` width 8 用 `aapcs_assign`
重算 AAPCS 寄存器配对（偶数对齐；aux 低 8 位是 word-slot key 不是 arg_idx）+ 两条 `RM_PARAM`，
`IR_PUSH_VAR`/`IR_STORE` w8 压/清一对槽（STORE 整对拒绝），`IR_CALL` 按 argmask 以 `rm_call_words`
/`rm_call_home` 数 2/1 字并给 home 表，`IR_64BINARY` 常量 `SHR` 由 `rm_const_eval` 求移位量后
分解为 32 位 `LSR/SHL/ORR/ASR` 序列（`k=32` 特化）；容量乘数门控 8×。**64 位边界**：只支持常量
SHR，不支持其它 64 位运算/返回值、float/double、w8 store、w>8。
实测 95 TU / **Best 15 臂：6,937 → 6,715（−222，−3.20%），字节 276,870 → 269,958**；9 单元变化
（`hal_flash` −94、`dma` −83、`hal_gpio` −13、`exti` −9、`stm32f4xx_it` −8、`cortex`/`pwr`/`rcc`
各 −5、`main` 条数同 88 文本变），无增长，86 单元逐字节同；flash 三函数 64 位收益
`HAL_FLASH_Program` 66→53、`HAL_FLASH_Program_IT` 51→39、`FLASH_Program_DoubleWord` 44→17；
与 `vregir+3addr+keep+coal2+immreuse` 叠加 6,677 → **6,443（−234）**；**12 旗标推荐管线
7,172 → 6,971（−201，过 200 门槛）**，再叠 `-fopt-vregir` 7,000 → 6,781（−219）；开关默认关
（`-fopt-fullir` opt-in，`ARKCC_FEATURE_OPT_FULLIR` 可裁，编进 0 时按名拒绝 `C3900U`），
`OFF IS OFF` 逐字节成立。差分执行 5 触发夹具 285→269/219→200/87→82/87→85/59→58（64 位右移、
64 位传参、间接调用、void 间接调用、IRQ 函数）+ 1 拒绝夹具逐字节同。**仍未超过 armcc**：
全 8 开关 6,443 / 5,625 = 1.145×（还多 818 条），推荐管线 6,971 / 5,625 = 1.239×。
见 `docs/FULLIR.md`。

### S170：mem2reg 级局部变量（`-fopt-mem2reg`）——Best 15 + fullir 臂净省 **112 条（−1.67%）**，低于 200 门槛、默认关（opt-in）；仍未追上 armcc

S167–S169 的值形态 IR 已覆盖绝大多数函数，但非取址 `volatile` 局部槽仍被 `ark_rmir_slot_ok` 的
`IR_AUX_VOLATILE` 与 `rm_plan_step` 的 `IR_PUSH_VAR`/`IR_STORE` 守卫拒绝，负槽号操作数也会在
`rme_slotize` 改名之前被 `rme_eligible` 的 `call_argneg`/`store_srcneg`/`idx_srcneg` 整函数拒绝。
本轮 `-fopt-mem2reg` 只做两件事：开关打开时放宽非取址 volatile 局部槽（`COMPLEX`/`SLOT64` 仍拒；
外设 volatile 读 `IR_LOAD_IDX` 与 volatile 全局仍留内存；局部 volatile 死写可被其它 pass 删），
并把 `rme_slotize` 提前到 `rme_eligible` 之前（valform 与 else 两分支按开关调整顺序）。
w==4 符号性放宽已试并回滚（HAL_GPIO_Init/DeInit 值形态变差、bot2 回退，整体 +40 条）。
实测 95 TU / **Best 15 + fullir 臂：6,715 → 6,603（−112，−1.67%），字节 269,958 → 266,933
（−3,025 字节）**；10 单元变化（`hal_gpio` −21、`hal_rcc` −18、`pwr_ex` −18、`rcc_ex` −12、
`main` −11、`hal_msp` −11、`gpio` −9、`pwr` −8、`flash_ex` −3、`dma` −1），无增长，其余 85 单元
逐字节同；单独 `-fopt-mem2reg`（Best 15）6,937 → 6,866（−71）；12 旗标推荐管线 + fullir
6,971 → 6,895（−76）；与 `vregir+3addr+keep+coal2+immreuse+fullir` 叠加 6,443 → **6,340（−103）**；
rmemit 覆盖 211/212（仅 `HAL_RCC_GetSysClockFreq` 因 64 位被拒），`addr-taken` 槽剩 8 个
（局部 struct 传指针，需 SROA/copy-in-out）。所有口径收益低于 200 门槛 → **默认关（`-fopt-mem2reg`
opt-in，`ARKCC_FEATURE_OPT_MEM2REG` 可裁，编进 0 时按名拒绝 `C3900U`）**，`OFF IS OFF` 逐字节成立。
差分执行 4 触发夹具 70→59/83→82/72→68/118→115 + 1 拒绝夹具逐字节同。**仍未超过 armcc**：
最佳组合 6,340 / 5,625 = **1.127×**（还多 715 条），Best 15+fullir+mem2reg 1.174×，推荐管线 1.226×。
见 `docs/MEM2REG.md`。

### S171：跨调用全局基址常驻（`-fopt-basekeep`）——Best 15 + fullir + mem2reg 臂净省 **112 条（−1.70%）**，Best 15 臂 −90；低于 200 门槛、默认关（opt-in）；仍未追上 armcc

值形态 IR 里同一宽常量 / 全局地址 / 函数地址 / 字符串地址会在每个调用或每个基本块各物化一次。
本轮 `-fopt-basekeep` 在 `ark_rmemit_function`（gbase 决策后、emission 前）对非叶且含 `RM_CALL`
的函数按 key 分组单定义候选（宽 `RM_MOVI`、`RM_LEASYMBOL`、`RM_LEAFUNC`、`RM_LEASTR`），按
`oldsum > mat + add` 取正增益组，只分配 `rme_used_mask` 与 `g_gb_slot` 都空闲的 r4–r11 池寄存器
（不驱逐任何已有值），把定义改为 NOP 并在 prologue 的 PUSH 之后物化一次；成本模型把调用实参/
返回值这些受限使用的每点 `MOV` 计入 `add`，消除 main.c 的 +1 假增益。实现过程中发现既有
`cp_ins` 的 `op[4][40]` 会截断 10 寄存器 PUSH/POP 列表（47 字符，丢 `pc` 导致 `HAL_RCC_OscConfig`
被 live pass 删掉早退 `MOV r0,#1`），本轮扩为 `op[4][96]`，但 `cp_parse` 只在
`enable_opt_basekeep && g_bk_longlist` 时放宽到 95，关开关与未命中函数解析逐字节不变（潜在误编译
未全局修复，已如实记录）。
实测 95 TU / Best 15 臂 **6,937 → 6,847（−90，−1.30%）**、字节 **276,870 → 275,590（−1,280）**；
Best 15 + fullir + mem2reg **6,603 → 6,491（−112，−1.70%）**、字节 **266,933 → 265,241（−1,692）**；
12 旗标推荐管线 **7,172 → 7,119（−53）**；最佳组合 6,340 → 6,340（0，逐字节一致）；变化单元
Best 15 11 个 / fullir+mem2reg 12 个 / 推荐管线 10 个 / stack 0 个，增长单元 0；差分执行 2 触发
夹具 175→162、187→166 + 1 单次使用夹具逐字节同。收益 112 < 200 门槛 → **默认关（`-fopt-basekeep`
opt-in，`ARKCC_FEATURE_OPT_BASEKEEP` 可裁，编进 0 时按名拒绝 `C3900U`）**，`OFF IS OFF` 逐字节
成立。**仍未超过 armcc**：最佳组合 6,340 / 5,625 = **1.127×**（还多 715 条），Best 15 + fullir +
mem2reg + basekeep 1.154×，推荐管线 1.266×。见 `docs/BASEKEEP.md`。

### S172：常量池同值装载常驻（`-fopt-poolreload`）——Best 15 臂净省 **126 条（−1.82%）**，Best 15 + fullir + mem2reg 臂 −112，最佳组合 −64；低于 200 门槛、默认关（opt-in）；仍未追上 armcc

同一 `.word` 数值的池常量会在函数内多个访问点各装一次，不同访问点常挂不同 `.Llit_*` 符号。
本轮 `-fopt-poolreload` 是文本层整函数 pass（`lv_pass(..., keep_only == 4)`，包装
`ark_poolreload_function` 最多 16 轮），在 keep/帧跳过之前调用：按 `.word` **数值**把
`LDR rD, .Llit_*` 站点归组，做可达块 BFS、逐行合法性扫描与支配迭代（128 轮），取站点
支配集交集里最深的 LCA 块，插入点取块内最早合法站点行；`labpick` 选标签行在插入点之后且
标签预算内的新 `.Llit`；holder 顺序 `pord={4,5,7,8,9,10,11,12,0,1,2,3}`、`usedmask` 严格
排除 body 中所有显式/隐式寄存器；未保存 callee-saved holder 须 `fbytes>0 && cur_extra<
max_extra`（`max_extra=(fbytes-max_end)/4`），`fbytes==0` 须满足 `((npr2+cur_extra)&1)==0`；
改写为 LCA 处装一次 `LDR rH, <lab>`、删站点装载、`prwn/prwf/prwt/prwo` 改读者，帧收尾
`newmask2=pushmask2|calmask`、`newfb2=fbytes-4*nnew>=max_end`，否则 `((npr2+nnew)*4)%8==0`，
`SUB/ADD sp` 同步缩小；`lv_same`+`keep_swap_reg`+`lv_rebuild` 失败整函数回退。顺带修
`slab` 标签索引 `signed char`→`short`（660 标签溢出）并 `LV_LAB_CAP=1024`/`cp_parse` 95 仅在
本 pass 命中的 `g_bk_longlist` 下放宽。
实测 95 TU：Best 15 臂 **6,937 → 6,811（−126，−1.82%）**、字节 **276,870 → 274,165**；
Best 15+fullir+mem2reg **6,603 → 6,491（−112，−1.70%）**、字节 **266,933 → 264,506**；
12 旗标推荐管线 **7,172 → 7,053（−119）**；最佳组合（stack）**6,340 → 6,276（−64）**、
字节 **261,705 → 260,284**；变化单元 11/12/12/2，增长单元 0；差分执行触发夹具 123→120
（返回值、512 字节 SRAM、sp 一致）+ 单次使用夹具逐字节同。收益 126 < 200 门槛 → **默认关
（`-fopt-poolreload` opt-in，`ARKCC_FEATURE_OPT_POOLRELOAD` 可裁，编进 0 时按名拒绝
`C3900U`）**，`OFF IS OFF` 逐字节成立。**仍未超过 armcc**：最佳组合 6,276 / 5,625 =
**1.116×**（还多 651 条），推荐管线 1.254×。见 `docs/POOLRELOAD.md`。

### S173：比较链常量基址减法（`-fopt-cmpbase`）——Best 15 臂净省 **173 条（−2.49%）**，全四口径均 −173，最佳组合 6,167（1.096× armcc）；低于 200 门槛、默认关（opt-in）；仍未追上 armcc

比较链 `LDR rD, .Llit_v; CMP rX, rD; BEQ/BNE` 会在每个站点重新把同一个 32 位常量装进
临时寄存器。本轮 `-fopt-cmpbase` 是文本层整函数 pass（`lv_pass(..., keep_only == 5)`，
包装 `ark_cmpbase_function` 最多 4 轮，`ark_poolreload_function` 之前调用）：取函数
`PUSH` 列表里已保存但 body 从未引用的 callee-saved 寄存器作 holder（集合
`{9,6,10,11,4,5,7,8} ∩ pushmask ∩ ~usedmask`，最多 4 个），prologue 的 PUSH 后插入
`LDR rH, <lab>` 常驻基址 `B`；把地址相邻、同源同目的同真值目标的 `LDR/CMP/BEQ|BNE`
站点合并成段（段内每站 `v−B` 须为 8-bit 旋转立即数，按未覆盖段 `Σ(len−1)` 贪心选基址，
`gain>=2` 才采纳）；每段首站 `LDR` 改为 `SUB rD, rX, rH`、后续站删 `LDR`、各站 `CMP`
改为 `CMP rD, #(v−B)`，只改写 `BEQ`/`BNE`（模 2^32 Z 标志等价），PUSH/POP、栈帧与 `sp`
一字不改。池值由 `.Llit` 标签后的 `.word <数值>` 表解析，引用计数按 token 边界统计，
`lv_same` 逐行校验，失败整函数回退。
实测 95 TU：Best 15 臂 **6,937 → 6,764（−173，−2.49%）**、字节 **276,870 → 272,801**；
Best 15+fullir+mem2reg **6,603 → 6,430（−173，−2.62%）**、字节 **266,933 → 262,864**；
12 旗标推荐管线 **7,172 → 6,999（−173）**；最佳组合（stack）**6,340 → 6,167（−173）**、
字节 **261,705 → 257,636**；四臂均只有 `stm32f4xx_hal_dma_ex.c` 变化（1/95）、增长单元 0、
其余 94 单元逐字节同；改写形态不变量：池 LDR 291→58、三寄存器 SUB 0→60、立即数 CMP
5→240、寄存器 CMP 260→25，PUSH/POP/sp/标签/分支/`.word` 不变；差分执行触发夹具 94→91
（fullmem/stack 89→86，返回值 20、512 字节 SRAM 快照、sp 一致）+ 两站点夹具逐字节同；
与 `-fopt-poolreload` 组合时该单元再降 4 条（1,063→1,059）。收益 173 < 200 门槛 →
**默认关（`-fopt-cmpbase` opt-in，`ARKCC_FEATURE_OPT_CMPBASE` 可裁，编进 0 时按名拒绝
`C3900U`）**，`OFF IS OFF` 逐字节成立。**仍未超过 armcc**：最佳组合 6,167 / 5,625 =
**1.096×**（还多 542 条，+9.6%），Best 15 + fullir + mem2reg 1.143×，推荐管线 1.244×。
见 `docs/CMPBASE.md`。

### S174：结构线预注册与上限实测——最后 1 个 64 位栈机函数 + 值形态热点装载 CSE 原型；≤26 条 < 200 门槛；不实现、源码还原；仍未追上 armcc

先纠前提：S155 的 8 个栈机函数已被 S169 `-fopt-fullir` + S170 `-fopt-mem2reg` 吸收，当前
95 TU `ARKCC_RMEMIT_STATS=1` 普查 **taken 211 / left 1**，仅 `HAL_RCC_GetSysClockFreq`
（`why=64-bit`，79 条）；全语料无 `MOV r6, sp` 栈机帧；`HAL_DMA_IRQHandler`（240，armcc
171，+69）与 `HAL_RCC_OscConfig`（414，armcc 336，+78）均已 `rmemit taken` 值形态。冻结判据
沿用：全语料净省 >200 才进推荐管线、OFF IS OFF 逐字节、无单元增长、差分执行、可裁剪
`C3900U`、如实报未超 armcc。方案 A（64 位 MUL/DIV 值形态，双 vreg 对 + `__aeabi_lmul` /
`__aeabi_uldivmod` ABI）只影响该单函数，逐条可省上限 ≤23（死初始化 4 + `sp` 帧/槽 15 +
helper 搬移 ~8，保守 15–23）< 200，且 S152 混合 64 位实测该函数 84→109，**不实现**。
方案 B 原型（临时改 `rme_gvn`/`rme_gvn_loads`：`RM_MOVI` 常量按值比较、易失读不杀非易失
装载、GVN 后 `rme_dce`，复用 `-fopt-gvn`）：最佳组合全语料 **6,156 → 6,153（−3）**，
`HAL_DMA_IRQHandler` **240 → 237（−3）**（8 个回调双重装载折叠后 SSA 析构多出 `MOV r12,r0`/`MOV r1,#17`，
净抵消），`HAL_RCC_OscConfig` **414 → 421（+7 反而增）**（跨块拉长活跃区间抬寄存器压力），
仅常量归一臂 6,175（+19，`hal_exti` +15、`hal_rcc` +9、`hal_dma` +6）。−3 < 200 且含增长
单元 → **不纳入管线，原型全部还原**（无新开关、`OFF IS OFF` 逐字节；全语料复核 6,156 与
S173 基线逐字节一致）。结构线可兑现合计 ≤ ~26 条（约缺口的 5%）：6,156 → ~6,130 仍
1.090×，**仍未超过 armcc**（最佳组合 6,156 / 5,625 = 1.094×，差 531 条，+9.4%）。见
`docs/STRUCTLINE.md`。

### S175：值形态内分配器、寻址模式与 ABI 物化——先冻结判据再量上限；三通道各自 < 200、乐观并集 303 仍多 228 条；不实现、源码无改动；仍未追上 armcc

在 S173 最佳组合 6,156 基线上先冻结判据（>200 进管线、OFF IS OFF、无增长、差分执行、可裁剪
`C3900U`、如实报未超 armcc），再逐通道重测。分配器：值形态仅 **1 个值**溢出（1 函数
`HAL_RCC_OscConfig`，S156 时为 0），剩余栈机账 `HAL_RCC_GetSysClockFreq` 已由 S174 关闭；
`PUSH/POP` 不是溢出（ark 120/191 vs arm 66/88，其中无 `lr` 叶帧 15 对）；`MOV reg,reg` 283 条中
可合并上界 **155**（dest r0–r3 70 / callee-saved 85；按上下文 70/84/1），armcc `mov_reg` 差仅
+69 → **155 < 200，不实现**。寻址模式：严格上界 地址折叠 **8** + 块内 load CSE **11** + `.Llit`
同函数重载 **35** + 移位下标 **4** + 单用立即数折叠 **21** = **79**（`MOV rD,rB→[rD]` 7 多为入口
参数拷贝属 ABI，未计）→ **79 < 200，不实现**。ABI 物化（184 共有函数，ark 5,673 vs arm 5,026）：
可回收 **63**（arm 29，净 +34：`arg_reg_src_dead` 32/22、`prologue_param_notlive` 12/5、
`ret_mov_keepable` 13/0、`ret_mov_dead` 3/2、`ret_str_sp` 2/0、`ret_spill_reload` 1/0）；调用点
marshalling 后缀 **270 vs 157**（+113，1.49 vs 1.03 条/调用，占文本 4.4% vs 3.0%，大头属 S158
链）；尾声合并上界 **87（29 函数）vs 23（21 函数）**，净 +64（最大 `HAL_RCC_OscConfig` 17、
`HAL_DMAEx_MultiBufferStart_IT` 16）→ 单臂最大 63+87 = **150 < 200**，且 S147 同机制实测 +3 →
**不实现**。三通道乐观并集 155+79+87 = **303**（未扣重叠），6,156−303 = **5,853** 仍比 armcc
5,625 多 228 条（1.041×）；同类机制历史兑现率远低（coal2 47→−20、immreuse 35→−17、keep −60、
poolreload −64、gvn 常量归一 +19；S163 整 IR 重写 380–472 上界落地 6,465–6,557 仍 1.149×–1.166×）。
三条线关闭，**无源码改动**（临时 `nspill` 插桩已整文件还原并干净重建），未跑全量 `make test`
（无源码改动）。**仍未超过 armcc**：6,156 / 5,625 = 1.094×（差 531 条，+9.4%）。见
`docs/ALLOCABI.md`。

### S176：整套物化/分配模型——先冻结判据再量综合上限；并集 ≤305、毛额 372、大杂烩 440 均够不到 armcc（仍差 226/159/91 条）；不立项、源码无改动；仍未追上 armcc

在 S173 最佳组合 6,156 基线上先冻结判据（为够到 armcc 须静态上界证明 ≥531，其余同 S175：OFF IS
OFF、无增长、差分执行、可裁剪 `C3900U`、如实报）。用 CFG + 反向活跃性逐指令标注，把整套模型
（值形态 IR + 全局分配/拷贝合并 + 值保留 + 寻址/立即数选择 + ABI/尾声 + 清理）各桶去重后求和：
死纯写 **3**（`HAL_DMA_PollForTransfer` `MOV r6,r11`×2、`HAL_DMAEx_MultiBufferStart_IT` `MOV r0,r5`×1）；
单寄存器空 `PUSH/POP` **5 对 10 条**（全在 `HAL_DMAEx_MultiBufferStart_IT`）；可合并 `MOV reg,reg`
**191**（283 中；严格局部判据；若要求同物理寄存器无冲突仅 11），上下文入口 26/调用参数 20/返回 15/
搬向 callee-saved 74/其他 56；值保留毛额 **44**（`.Llit` 重载 35 + 同块装载 9；K=4/6/8 净 38/42/42，
`newpush_cost=0`）；寻址/立即数 **40**（地址折叠 8 + 移位下标 4 + `MOV rD,rB→mem` 7（5 与 191 重叠）+
单用 `MOV#imm` 21）；ABI 可回收 63 几乎全在 191 内，非 `MOV` 仅 3；尾声合并毛复制 87 份但共享尾部需
`B`，净省只有 **21**（`HAL_RCC_OscConfig` 17、`HAL_DMAEx_MultiBufferStart_IT` 3、`HAL_FLASHEx_Erase` 1）
（S175 的 87 应更正为净 21）。并集（扣重叠）**300/302/305**：6,156−305=**5,851** 仍多 **226**（1.040×）；
不扣重叠通道毛额 191+63+44+40+3+10+21=**372** → 5,784 仍多 **159**；再计入全部 87 条 `[sp]` 访存
与 53 条 SP 帧调整的大杂烩 **440** → 5,716 仍多 **91**（1.016×）；即使再把未计的 116 条 `MOV#imm`
全当可折也仅 556→5,600，且该假设把多用户/内存用途立即数当免费，不合法。测量脚本初版标签索引漏
`idx += 1` 已修正（旧 21 死写/135 合并作废）。**够不到 armcc → 不立项、不实现、无源码改动**，未跑
全量 `make test`（无源码改动）。仍未超过 armcc：6,156 / 5,625 = 1.094×（差 531，+9.4%）。见
`docs/WHOLEMODEL.md`。

### S177：S8b 全量 SSA/值形态重写——先冻结判据再量上界；严格并集 398/402、最宽毛额 536（仍多 5,619 一条），不立项、源码无改动；仍未追上 armcc

在 S173 最佳组合 6,156 基线上沿用 S8b 历史冻结判据（能打到 5,619 才开工 = 需净省 537）与 S176
官方口径（够到 5,625 须静态上界 ≥531），用同一 CFG + 反向活跃性逐指令标注并把 S176 整套模型与
S8b 新增桶去重：严格桶新增 `CMP#0+BEQ/BNE→CBZ` 56（68 原始，剔高寄存器 3/远跳 8/后向 1/标志活 17）、
`B/Bcc` 到下一指令 4、同块重复装载 CSE 12（未区分 volatile/MMIO）、同块冗余 `MOV#imm` 6、同块纯
ALU CSE 20、`AND/ORR/EOR/BIC+CMP#0→TST` 7 站点、`STR→LDR` 同槽转发 7、多用户 `MOV#imm` 全折 0、
不可达 0、raw 单用 `MOV#imm` 14（与 S176 重叠 10，仅新增 4）；新增桶与 S176 核心并集重叠 22、
净新增 100 → 严格并集 **398/402** → 6,156−402=**5,754**（仍多 armcc 5,625 **129** 条；不含 raw 为
398→5,758 多 133）。栈相关 `[sp]` 访存 87 + SP 帧调整 53 = 140（17 函数），其中 2 条是 AAPCS 栈传入
参数装载（`HAL_DMAEx_MultiBufferStart` `[sp,#24]`、`HAL_DMAEx_MultiBufferStart_IT` `[sp,#72]`）不可消，
可省上限 138 零成本算入后毛额 **536**（不含 raw 532）→ 6,156−536=**5,620**，仍比历史目标 5,619
多 **1** 条；若误计 2 条必需栈入参为 538（不合法）。毛额 536 未扣任何新增 callee-saved 保存/溢出
成本、还含未区分 volatile 的 load CSE 等，仅比官方 5,625 门槛过线 5 条，任一折损即跌破 531。
**S8b 维持关闭 → 不立项、不实现、不新增 `-fopt-ra-model`、源码无改动**；未跑全量 `make test`
（无源码改动）。仍未超过 armcc：6,156 / 5,625 = 1.094×（差 531，+9.4%）。见 `docs/S8BEVAL.md`。

### S178：源码级/IR 级表达式求值模型或更换代码生成模型——先冻结判据再量净上界；极致毛额并集 564 → 5,592 仅少 33 条且零成本假设、活跃性口径 5,611 余 14、同块活跃性 5,696 差 71，维持关闭、源码无改动；仍未追上 armcc

在 S173 最佳组合 6,156 基线上按上一轮建议预注册「源码级/IR 级表达式求值模型，或更换代码生成模型」，
沿用冻结判据（够到 armcc 5,625 须净省 ≥531，历史 5,619 口径 ≥537；单项 <200 不进推荐管线）。
当前 IR 仍为栈机形态（95 TU 212 函数 / 16,588 ops，`PUSH_INT` 4,946、`BINARY` 2,615、`LABEL` 1,719；
值形态覆盖 211/212，仅 `HAL_RCC_GetSysClockFreq` 64 位被拒）；与 armcc 按类差分 `logic` +210、
`immmov` +201、`pushpop` +157、`load` +118、`immconst` +94、`movreg` +90。S178 新桶逐指令去重：
IT 布尔物化折叠 **51**（14 站点，与 S177 重叠 3、新 48）、常量复用文本上界 **119**（26 函数 / 59 值，
新 103）、现成空闲物理寄存器支撑 **110**（新 96，9 条无空闲寄存器；逐点活跃性 109，同块活跃性仅 17）、
`MOVW+MOVT→LDR` 字面量 **15**（全在 `__arkcc_init_globals`，字节中性且需 1020B 范围）、
`SHIFT+AND→UBFX` **3**、同块全局装载/ALU CSE 新增 0。并集：S177 严格 381 + 新桶净增 162 = 543，
加尾声标量 21 = **564** → 6,156−564=**5,592**（仅比 armcc 少 33 条 / 0.59%，且是不扣跨块活跃性、
不扣寄存器成本、不扣字面量字节、保留 S177 宽松假设的不合法毛额）；有逐点活跃性时 545 → **5,611**
（余 14）；同块活跃性 460 → **5,696**（差 71）；仅 S177 严格+IT 450 → 5,706（差 81）。单项最大
119 < 200；毛额只多 33 条余量，任一项成本即跌破 531。**S178 维持关闭 → 不立项、不实现、不新增开关、
源码无改动**；未跑全量 `make test`（无源码改动）。仍未超过 armcc：6,156 / 5,625 = 1.094×（差 531，
+9.4%）。见 `docs/S178EVAL.md`。

### S179：字节口径审计、`--size-weight` 扫描与链接后镜像大小——先冻结判据再测量；真实代码字节（ARKOBJ2 `code_len`）与指令两向都未追上 armcc；0..9 无档过 200B 门槛，默认仍 5；DMA `-c` 暴露 CBZ 不可编码缺陷；源码无改动

在 S173 最佳组合 6,156 上按预注册（`docs/S179SIZE.md`）测量：95 TU 不写 `--size-weight` 与写 `=5`
的 `.s` 逐字节相同（并等于 S173 基线），基线指令复核 6,156；`.s` 文本实测 257,427 B（历史 257,636 B
差 209 B，仅参考列，不判定）。真实代码字节用 `-c` 的 ARKOBJ2 `code_len`：`stm32f4xx_hal_dma.c` 在
`COMBO` 下 `-S` 成功（923 条）但 `-c` 失败（CBZ 目标为下一条指令不可编码 + size/emit 差 4 字节：
2234 vs 2230），只去掉 `-fopt-brclean` 可绕开，故主口径仅得其余 94 TU。armcc 95 个 ELF 对象
`SHF_EXECINSTR` 合计 13,920 B（与 `docs/COMPARISON.md` 一致），同 94 TU 为 12,202 B（DMA 1,718 B）。
arkc w=5 94 TU 代码字节 **15,976 B** vs armcc 同 94 TU 12,202 B = **1.309×**（多 3,774 B）；
94 TU 也仍大于 armcc 全 95 TU 13,920 B（多 2,056 B），指令 6,156 > 5,625 → **字节与指令两向均未追上
armcc**。`--size-weight` 0..9 全扫（94 TU）：w0 指令 5,199 / 代码字节 15,880（相对 w5 −96 B / −34 条）、
w1 15,916（−60）、w2 15,936（−40）、w3 15,908（−68）、w4 15,900（−76，无单元增长）、w5 15,976、
w6 15,992（+16）、w7 16,040（+64）、w8 16,048（+72）、w9 16,072（+96）；最大净省仅 **−96 B < 200 B**
且除 w4/w5 外均有单单元字节增长（w0/w1 `flash_ex` +4/+12 B，w2/w3 +8 B 且 +1 条；w6–w9 `ll_utils`/
`hal_cortex`/`flash_ex` 增长）→ **0 档采纳、默认仍为 5、不改默认值**。链接：95 个 `COMBO` 对象因 DMA
`-c` 失败不可得；94 对象 `-link --vector-table --reloc-text` 先报 16 处全局引用需 `--reloc-data`，
加后缺 `__aeabi_lmul`/`__aeabi_uldivmod`，补 `aeabi.o` 仍缺 `__aeabi_uldivmod`，再补 `aeabi_divmod.o`
才可链接；退路口径最大闭包（94 COMBO + DMA 去 `-fopt-brclean` + `aeabi.o` + `aeabi_divmod.o`，
`--reloc-data --reloc-text --vector-table`）= **29,780 B**，加不加 `--vector-table` 同大小（语料无
`Reset_Handler`，向量表未触发），`--split_sections` 对象链接同为 **29,780 B**（链接器无 section 级死代码
剔除，按判据不实现只报告）。本轮只读测量、无源码改动、未跑全量 `make test`；新发现 DMA `-c` 缺陷留待
单独修复。仍未超过 armcc。

### S180：修复 `stm32f4xx_hal_dma.c` COMBO `-c` 的 CBZ 不可编码缺陷并重测 95 TU 字节口径——DMA 可在 COMBO 下 `-c`（2,230 B / 922 条）；95 TU w5 代码字节 18,206 B vs armcc 13,920 B（1.3078×）、指令 6,155 vs 5,625（1.0942×），仍未追上 armcc；w0–w9 无档过 200 B 门槛，默认仍 5；全量链接镜像 29,680 B

缺陷根因：`-fopt-cbz` 融合 `CMP #0 + BEQ/BNE` 时要求区间 `ninstr >= 1`，后续 `-fopt-brclean`
等文本 pass 删空区间后，CBZ 目标变为下一条指令（Thumb T1 偏移 −2 不可编码），`-S` 成功而
`-c` 失败。修复：`src/backend/arm/backend_arm.c` 新增最终文本清理 pass
`ark_cbz_prune_function()`（仅 `ARKCC_FEATURE_OPT_CBZ && enable_opt_cbz && !fn_user_asm`，
在 `-fopt-keep` 之后跑；同一保守标签/指令扫描，删除目标为 fall-through 下一执行位置的
CBZ/CBNZ，IT 块跳过，汇编器对手写 CBZ 的拒绝不变），并把大守卫与 `#endif` 加上
`ARKCC_FEATURE_OPT_CBZ` 保持裁剪构建可用。`tests/run_cbz_tests.py` 新增 `cbzreg` 夹具回归。
修复后 DMA `-c` 成功（2,230 B / 922 条，原 923 条；4 字节 size/emit 差随错误跳过 CBZ 与
`.align` 级联消失，未改汇编器）。16 核并行重测 95 TU × `--size-weight=0..9`（950 次
`-S`/`-c`，0 错，约 58 s）：w0 6,121/18,110、w1 6,133/18,146、w2 6,147/18,166、
w3 6,139/18,138、w4 6,138/18,130（无增长，−76 B）、w5 6,155/**18,206**、
w6 6,158/18,222、w7 6,169/18,270、w8 6,177/18,278、w9 6,184/18,302；最大净省 −96 B < 200 B
且除 w4/w5 外均有单单元增长 → 不采纳、默认仍 5。对照 armcc 95 对象 `SHF_EXECINSTR`
13,920 B：**18,206 / 13,920 = 1.3078×（+4,286 B）**，指令 **6,155 / 5,625 = 1.0942×（+530）**，
**两向均未追上 armcc**。95 个 COMBO 对象 + `aeabi.o` + `aeabi_divmod.o` 全量链接
（`--reloc-data --reloc-text`）镜像 **29,680 B**（S179 退路口径 29,780 B），加不加
`--vector-table` 同 29,680 B。删除 1 条 CBZ 使 23 个测试脚本的固定 pin/逐单元表/SHA 更新
（未改用户 WIP 的 oracle；`run_brclean_tests.py` 比较前追加等价的 CBZ 清理镜像规则）。
见 `docs/S180CBZ.md`。

### S181：TU 级字面量池共享（`-fopt-poolshare`）——95 TU 代码字节 18,206 → 17,256 B（−950 B，−5.22%），指令仍 6,155 条，仍为 armcc 13,920 B 的 1.2397×（未超过）

S181 在 95 TU 的 11 个旗标变体去一测量后锁定字面量池重复：旧池 388 词仅 190 个
`(值, marker 类型, marker 符号)` 身份。实现为 `src/backend/arm/backend_arm.c` 的 TU 级文本 pass
`ark_poolshare_text()`（`codegen_arm()` 末尾、`return buf.buf;` 前，仅 `enable_opt_poolshare`）：
识别 `.align 4` + marker + `.Llit_*` + `.word` 旧池块与 `LDR rX, .Llit_*` 引用，按
`(值, marker 类型, marker 名字)` 去重身份，把可达站点改写为文末共享池 `.Llit_ps_<k>`，用保守上界
（指令 4 B、`.align n` 上界 n、`LDR =sym` 8 B）做 4090 B 可达性固定点，超距站点保留原整块；
`.section`/`.data`/`.bss`/未知指示符等一律放弃并保持原文。新增
`ARKCC_FEATURE_OPT_POOLSHARE`（STM32/无 litpool 裁剪为 0）、`-fopt-poolshare` /
`-fno-opt-poolshare`、裁剪构建 `C3900U`、`test-poolshare`。16 线程重测 95 TU（COMBO）：
OFF 18,206 B / 6,155 条 / 257,397 文本字节，ON 17,256 B / 6,155 条 / 247,934（−9,463），
17 单元文本变化、15 单元代码下降、0 单元增长、0 指令变化、函数集合不变；最大的 `dma_ex`
3,156→2,964（−192）。`tests/run_poolshare_tests.py` 21 项全过（OFF IS OFF、pin、形态、夹具执行、
距离保留块、裁剪构建）。默认关闭 opt-in；17,256 / 13,920 = **1.2397×**（+3,336 B），
指令 6,155 / 5,625 = 1.0942×，**仍未超过 armcc**。见 `docs/S181POOLSHARE.md`。

### S182：字面量池装载窄编码（`-fopt-litnarrow`）——95 TU 代码字节 17,256 → 16,672 B（−584 B，−3.38%），指令仍 6,155 条，仍为 armcc 13,920 B 的 1.1977×（未超过）

S182 在汇编器（`src/backend/arm/backend_arm.c` 的 pass1/pass2 松弛）里把 `LDR r0–r7,<label>`
字面量装载窄化为 16 位 Thumb T1（`01001 Rt imm8`，目标 4 字节对齐、对齐 PC 正向 0..1020 B），
与 `-fopt-branch` 共用迭代固定点循环（最多 32 轮）和 `align_pcs`；要求站点与目标之间存在
`.align`（缩短 2 字节由 padding 吸收）。不改 `-S` 文本，只改对象编码宽度；新增
`ARKCC_FEATURE_OPT_LITNARROW`（STM32_MIN 裁剪为 0）、`-fopt-litnarrow` / `-fno-opt-litnarrow`、
裁剪构建 `C3900U`、`test-litnarrow`。16 线程重测 95 TU（COMBO + `-fopt-poolshare` 基线）：
OFF 6,155 条 / 17,256 B / 247,934 文本字节，`-fno-` 逐字节同；ON 6,155 条 / 16,672 B /
247,934（文本 95 单元逐字节同），**−584 B（−3.38%）**；17 单元代码下降（`hal_cortex` −64、
`rcc_ex` −64、`hal` −52、`flash` −52、`pwr` −48、`rcc` −44、`ll_utils` −44、`dma_ex` −40、
`exti` −40、`flash_ex` −40、`gpio` −36、`pwr_ex` −32、`system` −12、`gpio.c`/`main.c`/
`hal_msp.c`/`hal_dma` 各 −4），其余 78 单元代码逐字节不变；0 增长、0 指令变化、函数集合不变。
ON 臂 380 个字面量 LDR 中 289 个窄化（51 个 r0–r7 目标 >1020 B、40 个 r8+ 保持 32 位）；
`tests/run_litnarrow_tests.py` 22 项全过（含 289 站点 unicorn 单指令装载值一致、FIRE 与 reach
夹具返回值/快照/sp 一致、裁剪 `C3900U`）。默认关闭 opt-in；16,672 / 13,920 = **1.1977×**
（+2,752 B），指令 6,155 / 5,625 = 1.0942×，**仍未超过 armcc**。见 `docs/S182LITNARROW.md`。

### S183：高寄存器临时降级到低寄存器（`-fopt-lowtmp`）——95 TU 代码字节 16,672 → 16,544 B（−128 B，−0.77%），指令仍 6,155 条，仍为 armcc 13,920 B 的 1.1885×（未超过）

S183 在 `src/backend/arm/backend_arm.c` 的 `lv_pass` 增加 `keep_only == 6` 分支（`ark_lowtmp_function`，
最多 8 轮至固定点），复用 CFG / `use/def/in/out` / `la[]` / `lv_repl_reg` / `lv_rebuild` / `lv_same` /
`pp_splice`：只处理同一基本块内以纯写 r12 开头、块结束时 r12 不活跃的值链，顺序并入读 r12 的行
（`ORR r12,r12,#1` 继续；`BLX r12` 作为链尾；遇到不读的写 r12/调用 clobber 结束），从空闲的 r0–r3
中选候选（def 之后不活跃且链区间内不读不写），每条指令 `lv_same` 往返校验后整条链改名，使汇编器
把 `MOV/STR/LDR/ADDS` 等选成 16 位编码；PUSH/POP、IT、跨块值流、间接调用参数保守跳过。新增
`ARKCC_FEATURE_OPT_LOWTMP`（STM32_MIN 或 !SSA_EMIT 裁剪为 0，加入 `ARKCC_NEED_LV`）、`-fopt-lowtmp` /
`-fno-opt-lowtmp`、裁剪构建 `C3900U`、`test-lowtmp`；默认关。16 线程重测 95 TU（COMBO +
`-fopt-poolshare` + `-fopt-litnarrow` 基线）：OFF 6,155 条 / 16,672 B / 247,934 文本字节，`-fno-`
逐字节同；ON 6,155 条 / 16,544 B / 247,870（文本 −64），**−128 B（−0.77%）**；12 单元代码下降
（`stm32f4xx_hal.c` −48、`main.c` −16、`gpio.c`/`hal_rcc` 各 −12、`hal_gpio`/`ll_utils` 各 −8、
`hal_msp`/`hal_flash`/`hal_flash_ex`/`hal_pwr`/`hal_pwr_ex`/`hal_rcc_ex` 各 −4），`stm32f4xx_hal_dma.c`
仅文本 −2（对齐填充吸收，代码 +0），其余 82 单元文本与代码逐字节不变；13 单元文本变化、64 行改名、
63 条指令 4→2 字节，0 增长、0 指令变化、函数集合不变。`tests/run_lowtmp_tests.py` 25 项全过
（OFF IS OFF、pin、形态、两个夹具返回值/512 B 快照/sp 一致、`BLX r12` 保守保留、裁剪 `C3900U`）。
−128 B 未过冻结的 200 B 门槛，按 S172 先例作为 **opt-in、默认关**交付，不进入推荐配置；
16,544 / 13,920 = **1.1885×**（+2,624 B），指令 6,155 / 5,625 = 1.0942×，**仍未超过 armcc**。
见 `docs/S183LOWTMP.md`。

### S184：布尔物化与消费分支融合（`-fopt-boolbr`）——95 TU 代码字节 16,544 → 16,340 B（−204 B，−1.23%），指令 6,155 → 6,090 条（−65），仍为 armcc 13,920 B 的 1.1739×（未超过）

S184 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_boolbr_function`（`codegen_arm` 文本
pass 链中 `ark_lowtmp_function` 之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过）：
把 `CMP` 后由 `ITE <C>` + `MOV<C> rd,#1` / `MOV<!C> rd,#0` 物化的 0/1 布尔值，与其消费分支
`CMP rd,#0/#1 + BEQ/BNE` 或 `CBZ/CBNZ rd,label` 融合为原始标志上的 `B<cond> label`；要求紧邻
前驱改写标志、中间至多 20 行中性行（不读写 `rd`、不改/读标志、无分支/标签）、`rd` 在消费分支
两条后继上都先被写（文本层保守活跃性：`BL`/`BLX` 对 r0–r3 按调用 clobber 视为死、对 r4+ 继续，
`ITE`+两条 `MOVcc` 写 `rd` 视为无条件写，条件后缀/未知指令提及 `rd` 放弃）。新增
`ARKCC_FEATURE_OPT_BOOLBR`（STM32_MIN 或 !SSA_EMIT 裁剪 0）、`-fopt-boolbr`/`-fno-opt-boolbr`、
裁剪 `C3900U`、`test-boolbr`；默认关。16 线程 95 TU 三臂（OFF 臂 = S183 ON：6,155 / 16,544 B /
247,870 文本）：`-fno-` 逐字节同；ON **6,090 条 / 16,340 B / 246,863 文本（−204 B、−1.23%、
−65 指令）**，18 个预注册站点全部命中（11 个 `CMP+BEQ/BNE` + 7 个 `CBZ/CBNZ`），4 单元代码下降
（`hal_dma` −100、`hal_flash_ex` −12、`hal_gpio` −72、`hal_pwr_ex` −20），其余 91 单元文本与代码
逐字节不变，0 增长、函数集合不变；删行 65。`tests/run_boolbr_tests.py` 31 项全过（OFF IS OFF、
pin、逐单元形态比对、正/CBZ/活跃负例夹具语义一致、裁剪 `C3900U`）。−204 B 通过 200 B 门槛，
按预注册仍以 **opt-in、默认关**交付；16,340 / 13,920 = **1.1739×**（+2,420 B），指令
6,090 / 5,625 = 1.0827×，**仍未超过 armcc**。见 `docs/S184BOOLBR.md`。

### S185：16 位寄存器形态与逻辑二地址改写（`-fopt-reg16`）——95 TU 代码字节 16,340 → 16,044 B（−296 B，−1.81%），指令 6,090 → 6,095 条（+5），仍为 armcc 13,920 B 的 1.1526×（未超过）

S185 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_reg16_function`（`codegen_arm`
文本 pass 链中 `ark_lowtmp_function`、`ark_boolbr_function` 之后，`ark_cbz_prune_function`
之前，用户内联汇编函数跳过）：函数文本切行后按 A→B→C→D 四阶段依次改写，每阶段重新解析
标签感知 CFG/reaching-def/liveness，只重写命中行、未命中行原样搬运。规则 A 高寄存器
（r8–r12）reaching-def web 整条降级到空闲低寄存器（`L≥4` 须被 `PUSH` 且所有 `POP` 恢复），
宽度不增大、widening 写标志须标志已死；规则 B `AND/ORR/BIC/EOR rD,rA,rX`（低寄存器、
`D!=A`、`A` 之后不活跃且标志死）改二地址 `OP rA,rX` 并沿 CFG 重命名 `D` 的后续使用
（不活跃/新定义处停止传播，`PUSH/POP`/条件后缀/`A` 被读写拒绝，`BL/BLX` 按 clobber 处理）；
规则 C `ANDS rD,rA,#(1<<k)` + `BEQ/BNE`（之后 `D` 不活跃且标志死）改写为 `LSLS rD,rA,#(31-k)`
并把分支改为 `BPL`/`BMI`（左移后 N 即原 bit k）；规则 D 高寄存器局部拷贝窗口（窗口内 ≥2
站点、gain>0、不重叠贪心）在窗口起点插 `MOV rL,rH` 并改站点。实现期修正：模拟器改为
标签感知；B 的 web 在不活跃/新定义处停止传播；C 的分支改 `BPL`/`BMI`（预注册沿用 Z
有数学错误），并为此在汇编器补齐 `BMI`/`BPL` 编码。新增
`ARKCC_FEATURE_OPT_REG16`（STM32_MIN 或 !SSA_EMIT 裁剪 0）、`-fopt-reg16`/`-fno-opt-reg16`、
裁剪 `C3900U`、`test-reg16`；默认关。16 线程 95 TU 三臂（OFF 臂 = S184 ON：6,090 /
16,340 B / 246,863 文本）：`-fno-` 逐字节同；ON **6,095 条 / 16,044 B / 246,533 文本
（−296 B、−1.81%、+5 指令）**，站点 B=62 / C=38 / D=5、renames=133，12 单元代码下降
（`hal_rcc` −68、`hal_exti` −44、`hal_gpio` −40、`hal_flash_ex` −32、`hal_dma` −28、
`system` −20、`hal_pwr` −16、`hal_cortex`/`ll_utils` 各 −12、`hal`/`dma_ex`/`rcc_ex` 各 −8），
其余 83 单元文本与代码逐字节不变，0 增长、函数集合不变。`tests/run_reg16_tests.py` 23 项
全过（OFF IS OFF、pin、逐单元形态、正例/活跃负例夹具语义一致、裁剪 `C3900U`）。−296 B
通过 200 B 门槛，按预注册仍以 **opt-in、默认关**交付；16,044 / 13,920 = **1.1526×**
（+2,124 B），指令 6,095 / 5,625 = 1.0836×，**仍未超过 armcc**。见 `docs/S185REG16.md`。

### S186：三操作数二地址扩展与单比特分支融合（`-fopt-reg16b`）——95 TU 代码字节 16,044 → 15,820 B（−224 B，−1.40%），指令保持 6,095，仍为 armcc 13,920 B 的 1.1365×（未超过）

S186 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_reg16b_function`（`ark_reg16_function`
之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过）：固定顺序 R2→R1，每阶段重新做
标签感知 CFG/寄存器与精确标志活跃性分析。R2 把低寄存器三操作数 `AND/ORR/EOR/BIC/MUL/LSL/LSR/ASR
rD,rA,rX`（`D!=A`、原宽 4 B、标志死、`D` 不活跃且 `S` 处不活跃）折成二地址 `OP rS,X`
（`S=A` 八种；`S=B` 仅 AND/ORR/EOR/MUL），沿 CFG 重命名 `D` 后续使用（精确 BFS：拒 IT/条件、
PUSH/POP 提及、`BL/BLX` 规则、写 `S` 条件、CFG 双侧后继、纯写 `D` 停止）；R1 把同基本块相邻
`AND rD,rA,#(1<<k)` + `CBZ/CBNZ rD,L`（中间无标签）改为 `LSL rD,rA,#(31-k)` + `BPL/BMI L`
（只带标签），每站净省 2 B。实现期修正：R1 分支只输出标签操作数（避免 `BPL r0` 错误编码，
修后 15,876 → 15,820 B）；−238 B 模拟与实测差 14 B 源于模拟多计 3 个有标签阻隔的 R1 站（6 B）
与 4 单元字面量池前 `.align 4` 填充各 2 B（8 B），实现符合预注册。新增
`ARKCC_FEATURE_OPT_REG16B`（STM32_MIN/!SSA_EMIT 裁剪 0）、`-fopt-reg16b`/`-fno-opt-reg16b`、
裁剪 `C3900U`、`test-reg16b`；默认关。16 线程 95 TU 三臂（OFF 臂 = S185 ON：6,095 / 16,044 B /
246,533 文本）：`-fno-` 逐字节同；ON **6,095 条 / 15,820 B / 245,993 文本（−224 B、−1.40%）**，
R2=85 / R1=31 站点、renames=85，11 单元代码下降（`hal_dma` −60、`hal_cortex`/`hal_gpio` 各 −32、
`hal_rcc` −28、`hal_exti` −24、`hal_flash` −16、`system`/`hal_rcc_ex`/`ll_utils` 各 −8、
`hal_flash_ex`/`hal_pwr` 各 −4），其余 84 单元逐字节不变，0 增长、指令与函数集合不变。
`tests/run_reg16b_tests.py` 23 项全过（OFF IS OFF、pin、逐行形态、正/负例夹具语义一致、裁剪
`C3900U`）。−224 B 过 200 B 门槛（余 24 B），按预注册仍 **opt-in、默认关**；
15,820 / 13,920 = **1.1365×**（+1,900 B），**仍未超过 armcc**。见 `docs/S186REG16B.md`。

### S187：宽比较立即数提升与比较链偏移归一化（`-fopt-cmphoist`）——95 TU 代码字节 15,820 → 15,588 B（−232 B，−1.47%），指令 6,095 → 6,097，仍为 armcc 13,920 B 的 1.1198×（未超过）

S187 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_cmphoist_function`（`ark_reg16b_function`
之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过）：固定顺序 N→H。N 把低寄存器相等
比较链（相邻 `CMP rD,#k` + `BEQ/BNE`，链内跨过的 `.L` 标签不被引用，链长 ≥2、`1≤k1≤255`、
`k_i≥k1`，分支目标与链末 fall-through 处 `rD` 死）首站改为 `SUBS rD,rD,#k1`、后续常数平移
`k_i−k1`（同宽 2 B，标志一致）；H 对帧形函数（唯一 `PUSH {...,lr}` 首指令、返回全为
`POP {...,pc}`、无 `IT*`/`BX`/写 pc）统计 4 B `CMP rD,#k`，收益 `2c−4>0` 的常数按收益降序贪心
选入空闲 callee-saved 寄存器（`r4..r11`，PUSH/POP 宽度不增），站点改 `CMP rD,rX`，帧 `PUSH`
后插 `MOVW rX,#k` 并加入帧 PUSH 与所有 `POP-pc`。偏差如实记录：实测 −232 B 比模拟 −228 B
多省 4 B；文本变化 3 单元（`system_stm32f4xx.c` 1 链、`stm32f4xx_hal_dma.c` 3 链仅 N 平移，
宽度不变、code 不变）；`dma_ex` 2 处 `LDR` 池标签 `.Llit_ps_1/2 → .Llit_3_0_0/1` 为 poolshare
保守布局判定变化所致（字面量值相等）。新增 `ARKCC_FEATURE_OPT_CMPHOIST`
（STM32_MIN/!SSA_EMIT 裁剪 0）、`-fopt-cmphoist`/`-fno-opt-cmphoist`、裁剪 `C3900U`、
`test-cmphoist`；默认关。16 线程 95 TU 三臂（OFF 臂 = S186 ON：6,095 / 15,820 B / 245,993
文本）：`-fno-` 逐字节同；ON **6,097 条 / 15,588 B / 245,925 文本（−232 B、−1.47%）**，
N 首站 23 / 平移 30、H `r10` 59 / `r11` 57、`MOVW` 2 / `PUSH` 1 / `POP` 4，`dma_ex`
2,916 → 2,684 B（指令 1,059 → 1,061），其余 92 单元文本与代码逐字节不变（另 2 单元仅文本
变化），0 增长、函数与标签集合不变。`tests/run_cmphoist_tests.py` 25 项全过（OFF IS OFF、
pin、逐行形态、正/负例夹具语义一致、裁剪 `C3900U`）。−232 B 过 200 B 门槛（余 32 B），
按预注册仍 **opt-in、默认关**；15,588 / 13,920 = **1.1198×**（+1,668 B），**仍未超过 armcc**。
见 `docs/S187CMPHOIST.md`。

### S188：尾声合并、尾调用折叠、零比较折叠与自复制删除（`-fopt-epimerge`）——95 TU 代码字节 15,588 → 15,280 B（−308 B，−1.98%），指令 6,097 → 6,037，仍为 armcc 13,920 B 的 1.0977×（未超过）

S188 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_epimerge_function`
（`ark_cmphoist_function` 之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过），
固定顺序 E→T→R→S：E 把同函数内 ≥2 个寄存器表与尾部形态相同的 `POP {...,pc}` 返回点
（尾宽 ≥4 B 的站点）合并为最后返回点处的共享尾声 `.Lepi_<fn>:` + `B .Lepi_<fn>`
（46 站改写，其余 12 个函数插入 `.Lepi_` 标签）；T 把单 `BL` wrapper
`PUSH {...,lr}; [纯 r0..r3 setup]; BL t; POP {...,pc}` 折叠为删 PUSH/POP、`BL`→`B`
（8 个；wrapper 符号与 target 函数均保留，函数集合不变）；R 把 4 B 宽
`SUB/ADD rD,rA,rB; CMP rD,#0; BEQ/BNE` 改为 `SUBS/ADDS ...; BEQ/BNE`（删 2 B CMP，
要求分支后两条后继路径在任何读标志指令前必遇 `CMP/CMN/TST/TEQ/ADDS/SUBS` 或返回，
19 站）；S 删除 `MOV rD,rD`（4 站）。偏差如实记录：R 实际 19 站（模拟 39 站），u21
`HAL_DMAEx_MultiBufferStart_IT` 另 20 个低寄存器 `SUB r7,r4,r6` 被汇编器编为 16 位
`SUBS`（`rg_width==2`），按冻结判据“`rg_width` 必须为 4”拒收、未放宽；实测 −308 B
比模拟 −272 B 多省 36 B、指令 6,037 比模拟 6,017 多 20 条（少命中 20 站 +20 条/40 B，
后续文本 pass 重优化、`.Lcf` 重编号、`.Llit` 重排/池共享使文本与字节更小）；E/T/S
站数与模拟一致；文本在个别单元变长（`exti` +68、`pwr_ex` +83 等，`B .Lepi_<fn>` 与标签
行文本更长，代码仍不增长）；负例中 E 尾部宽 2 B 站点（`w2dr`）、R 低寄存器 16 位 SUB +
`BGE`（`nlt`）、T 两调用/store/含标签（`wrap2`/`wrap_save`/`wrap_lab`）已用夹具覆盖，
E 寄存器表不同/尾部混合/`BX`/`IT`、R 分支后先读标志未自然产出，规则完整校验、如实记录。
新增 `ARKCC_FEATURE_OPT_EPIMERGE`（STM32_MIN/!SSA_EMIT 裁剪 0）、`-fopt-epimerge`/
`-fno-opt-epimerge`、裁剪 `C3900U`、`test-epimerge`；默认关。16 线程 95 TU 三臂
（OFF 臂 = S187 ON：6,097 / 15,588 B / 245,925 文本）：`-fno-` 逐字节同；ON
**6,037 条 / 15,280 B / 244,119 文本（−308 B、−1.98%）**，11 单元代码下降（`dma_ex`
2,684 → 2,560、`rcc` 2,244 → 2,156、`cortex` 952 → 912、`dma` 2,036 → 2,024、`rcc_ex`
1,056 → 1,044、`pwr_ex` 372 → 364、`ll_utils` 932 → 924、`it` 24 → 20、`exti` 592 → 588、
`flash` 948 → 944、`flash_ex` 1,100 → 1,096），其余 84 单元文本与代码逐字节不变，0 增长、
函数集合不变、仅新增 12 个 `.Lepi_` 标签；形态 E_plain 25 / E_add 21 / T 8 / R 19 /
S 4 / lepi 12 / OTHER 0。`tests/run_epimerge_tests.py` 33 项全过（OFF IS OFF、pin、
逐函数块形态分类、E/R/S/T 正负例夹具语义一致、裁剪 `C3900U`）。−308 B 过 200 B 门槛
（余 108 B），按预注册仍 **opt-in、默认关**；15,280 / 13,920 = **1.0977×**（+1,360 B），
**仍未超过 armcc**。见 `docs/S188EPIMERGE.md`。后续字节通道（未实现）：已汇编为 16 位
`SUBS` 的低寄存器 `SUB/ADD` 站点删 `CMP`（u21 20 站）、`LDRB+UXTB` 等冗余扩展（约 31 站）、
`MOV.W` 修改立即数的汇编器缺口、E 的宽 B 放宽、T 多调用/保存寄存器形态；另 `-fopt-reg16`
在某些 R 夹具形态疑似误编译为既有欠账、需后续复核。

### S189：收尾折叠——装载零扩展合并、死 MOV/拷贝传播、零索引简化、常量折叠、双路径安全 CBZ 再扫与空 B 删除（`-fopt-latefold`）——95 TU 代码字节 15,280 → 15,148 B（−132 B，−0.86%），指令 6,037 → 5,974，仍为 armcc 13,920 B 的 1.0882×（未超过；未达 200 B 门槛）

S189 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_latefold_function`
（`ark_epimerge_function` 之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过），
固定顺序 LF-A→LF-H：A 合并 `LDRB/LDRH + UXTB/UXTH`（30 站）；B 删死 `MOV rD,rS`
（0 站）；C 死 MOV 拷贝传播（0 站）；D `ADD rD,sp,#0`→`MOV rD,sp`（2 站）；E1/E2
零索引访存简化（各 2 站）；F 常量折叠 `MOV/MOVW #imm` 进 `CMP/ADD/SUB/AND/ORR/BIC/EOR`
（8 站）；G 在收尾文本上再扫 `CMP rX,#0; BEQ/BNE` → `CBZ/CBNZ`，要求两条后继路径上
标志在任何读标志指令前被整组写者覆盖（BFS ≤256 步、区域 ≤64 B；21 站）；H 删紧邻空
`B`（0 站）。实现偏差如实记录：`lf_prepare` 在 `rg_analyse` 后按 CFG 重算活跃性
（终端块按 `ark_ret_mask(f->ret_type)`；尾调用 `B` 目标非函数内标签、非 `lr` `BX`
按 `0xF` r0..r3 活跃），保证返回/尾调用实参不被误删；`lf_bracket_regs` 把
`[rB,rX,LSL #k]` 的移位索引寄存器并入读集（仅 latefold 局部，不改共享 OFF）；
`lf_imm_ok_add` 收紧为 `v <= 4095`（汇编器只接受 ADDW/SUBW 0..4095，实现期 `rcc`
的 `ADD r5,r4,#65536` 触发汇编错误发现；比冻结更严格，语料 F3 0 命中）；LF-D 以
`2<4` 硬判定（等价）；LF-G 双路径 BFS 预算 256、区域 ≤64 B；`.Lcf_<from>_<n>` 编号
随前函数缩小平移。新增 `ARKCC_FEATURE_OPT_LATEFOLD`（STM32_MIN/!SSA_EMIT 裁剪 0）、
`-fopt-latefold`/`-fno-opt-latefold`、裁剪 `C3900U`、`test-latefold`；默认关。
16 线程 95 TU 三臂（OFF 臂 = S188 ON：6,037 / 15,280 B / 244,119 文本）：`-fno-`
逐字节同；ON **5,974 条 / 15,148 B / 243,181 文本（−132 B、−0.86%）**，7 单元代码
下降（`dma_ex` 2,560→2,500、`cortex` 912→888、`flash_ex` 1,096→1,072、`dma`
2,024→2,016、`rcc` 2,156→2,148、`rcc_ex` 1,044→1,040、`ll_utils` 924→920），
11 单元文本变化，其余 84 单元文本与代码逐字节不变，0 增长、函数与标签集合不变；
形态 A 30 / D 2 / E1 2 / E2 2 / F 8 / G 21 / B 0 / C 0 / H 0 / OTHER 0（与实现前模拟
差异：B 36、C 8、H 3 实际 0 命中，具体逐站原因未追；F 8 比模拟 7 多 1；G 21 比模拟
23 少 2）。`tests/run_latefold_tests.py` 全部通过（3 项显式 skip：LF-B 正例、LF-E2
正例、LF-G 直接读标志负例无法由自然 C 触发，如实记录；13 组可执行夹具语义一致、
裁剪 `C3900U`）。**−132 B 未达冻结的 200 B 门槛（差 68 B）**，按预注册仍
**opt-in、默认关、不进推荐配置**，不放松正确性去凑门槛；15,148 / 13,920 =
**1.0882×**（+1,228 B），**仍未超过 armcc**。见 `docs/S189LATEFOLD.md`。后续字节通道
（未实现）：把 LF-B/LF-C/LF-H 的剩余候选逐一追查（本管线语料 0 命中，逐站原因未追）；
F3 允许 ADD/SUB 修正立即数（需先补汇编器支持）；LF-G 放宽 64 B 区域上界并补目标路径
直接读标志的负例；H 在标签规范化前的空 B 形态。

### S190：宽度折叠——UBFX/BIC/二地址 S 形态/双分支反转/死栈读/迟到 MOVW·CBZ/隐式 S/空分支（`-fopt-widthfold`）——95 TU 代码字节 15,148 → 14,996 B（−152 B，−1.00%），指令 5,974 → 5,908，仍为 armcc 13,920 B 的 1.0773×（未超过；未达 200 B 门槛）

S190 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_widthfold_function`
（`ark_latefold_function` 之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过），
固定顺序 W-A1→W-M：A1 `AND #mask; LSR` → `UBFX`（15 站）；A2 `MOVW #mask; AND; LSR`
（含 2/3 操作数 AND）→ `UBFX`（7 站）；B `MVN; AND` → `BIC`（7 站）；C 三操作数逻辑
指令目的死时改二地址 S 形态（ORRS/ANDS/BICS/EORS，6 站）；D `AND+CMP+Bcc` → `ANDS`
（0 站）；E `Bcc .Lx; B .Ly; .Lx:` → `Bcc_inv .Ly`（10 站）；F 删死栈读
`LDR rD,[sp,#k]`（15 站）；G 迟到 CBZ 再扫（0 站）；H `MOVW` → `MOV`（0 站）；
I 隐式写标志指令后删 `CMP rD,#0`（4 站）；K `MUL rD,rA,rB` 目的非源时二地址化
（1 站）；L 删空条件分支（1 站）；M 删死结果 TST/TEQ（0 站）。实现偏差如实记录：
**W-I 白名单纠正**——实现初期按预注册 §1 把 MOV/UXTB/UXTH/SXTB/SXTH 列入隐式-S
白名单，在 `stm32f4xx_hal_flash_ex.c` 误删 `MOV r7,r0; CMP r7,#0; BNE` 的 `CMP`，
因为 16 位 `MOV rD,rM`(0x46xx) 与 T1 扩展指令不写标志；已收紧为
ADD/SUB/LSL/LSR/ASR/AND/ORR/BIC/EOR/MUL/MVN 并加 all-low-register 守卫，`flash_ex`
恢复逐字节不变，`dma_ex` 保留 4 站合法 SUB 命中。**W-C**：`ORRS/BICS/EORS` 从汇编器
`--asm-extra` 门控移出并从 `tests/asm_cases/run_asm_cmp.py` 删除三条拒绝断言
（`SWITCH_CASES` 10 条；编译器需能汇编自身输出，与 ANDS/UBFX/CBZ 先例一致）。
**门禁环境修复**：当前 GNU binutils 2.47 把 `ldmfd/stmfd sp!` 编为 16 位 pop/push，
arkcc 汇编器原只出 32 位 `ldmia.w/stmdb.w`，已在 `pass1_a`/`pass2_a` 补齐
`stmdb sp!,{r0-r7[,lr]}`→PUSH、`ldmia sp!,{r0-r7[,pc]}`→POP（仅汇编器编码选择，
不影响编译器代码生成）。A2 语料中两种 AND 形态（3 操作数 `AND rD,rA,rM` 与 2 操作数
`AND rD,rM`）均支持。`.Lcf_<from>_<n>` 编号随前函数缩小平移，测试归一化并另验集合。
新增 `ARKCC_FEATURE_OPT_WIDTHFOLD`（裁剪 0）、`-fopt-widthfold`/`-fno-opt-widthfold`、
裁剪 `C3900U`、`test-widthfold`；默认关。

95 TU 三臂（OFF 臂 = S189 ON：5,974 / 15,148 B / 243,181 文本）：`-fno-` 逐字节同；
ON **5,908 条 / 14,996 B / 241,805 文本（−152 B、−1.00%）**，10 单元代码下降
（`dma_ex` 2,500→2,492、`cortex` 888→884、`flash` 944→936、`dma` 2,016→2,004、
`rcc` 2,148→2,112、`rcc_ex` 1,040→1,028、`ll_utils` 920→908、`hal` 580→576、
`system` 284→252、`gpio` 1,060→1,036），11 单元文本变化（含 `exti` 仅文本
8,709→8,694），其余 84 单元不变，0 增长、函数与标签集合不变；形态 A1 15 / A2 7 /
B 7 / C 6 / D 0 / E 10 / F 15 / G 0 / H 0 / I 4 / K 1 / L 1 / M 0 / OTHER 0（与实现前
模拟 −184 B 差 −32 B：F 17→15、G 9→0、H 9→0、I 1→4、对齐/池约 −2 B）。
`tests/run_widthfold_tests.py` **34 项通过+6 项显式 skip**（WF-B/C、WF-F、WF-K、WF-L、
WF-D/G/H/M 自然 C/语料不可触发，如实记录）；`tests/asm_cases/run_asm_cmp.py`
`identical=12 differ=0`。**−152 B 未达冻结的 200 B 门槛（差 48 B）**，按预注册仍
**opt-in、默认关、不进推荐配置**；14,996 / 13,920 = **1.0773×**（+1,076 B），
**仍未超过 armcc**。见 `docs/S190WIDTHFOLD.md`。后续字节通道（未实现）：把 D/G/H/M
（本管线 0 命中）逐站追因并补自然 C 夹具；放宽 F 的栈读模式与 E 的跨块形态；
补齐 WF-B/C/F/K/L 的自然 C 正例；继续寻找低于 48 B 单价、可叠加的文本层通道。

### S191：字节折叠——ITE 布尔赋值折叠/AND #255→UXTB/死 MUL/MOV 拷贝消除/逻辑 S 形态重命名（`-fopt-bytefold`）——95 TU 代码字节 14,996 → 14,900 B（−96 B，−0.64%），指令 5,908 → 5,878，仍为 armcc 13,920 B 的 1.0704×（未超过；未达 200 B 门槛）

S191 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_bytefold_function`
（`ark_widthfold_function` 之后、`ark_cbz_prune_function` 之前，用户内联汇编函数跳过），
固定顺序 B1→B5：B1 `ITE <C>` 布尔赋值折叠（`ITE EQ/NE; MOV<C> rD,#1; MOV<!C> rD,#0`
+ 可选 `CMP rD,#1` + `BEQ/BNE`，或 `CBZ/CBNZ rD,L`，折叠为原始标志上的直接 `Bcc`；
rD 限 r0..r12，CBZ 仅 r0..r7；6 站全在 `stm32f4xx_ll_utils.c`）；B2
`AND rD,rS,#255` → `UXTB rD,rS`（flags 死；3 站：`cortex` `__NVIC_SetPriority` ×2、
`dma` `DMA_CalcBaseAndBitshift` ×1）；B3 删除死 4 B `MUL rD,rA,rB`（rD 不活跃；1 站
`system` `SystemCoreClockUpdate` 的 `MUL r6,r2,r3`）；B4 `MOV rD,rS` 拷贝消除并沿 CFG
改名 web（`bf_rename_ok` 守卫；7 站：`cortex` 2、`rcc` 4、`dma_ex` 1）；B5 三操作数
逻辑指令→二地址 S 形态并改名（1 站 `ll_utils`
`LL_RCC_PLL_ConfigDomain_SYS` 的 `ORR r0,r6,r5; STR r0,[r4]` → `ORRS r6,r5; STR r6,[r4]`）。
实现偏差如实记录：**首实现语义缺陷已修复**——初版 B4/B5 拷贝自 `rg16b_rename_ok`
缺合并点与出口校验，实测 −148 B 但错误删除 `MOV r0,r1; BX lr` 返回拷贝并改写 merge
点 web；已为 `bf_rename_ok` 补 `npred` 入度与 `bi0` 检查（遇多前驱 merge 块拒绝）以及
终端 `POP {..,pc}`/`BX` 的 `Dlive` 检查，`rg16b_rename_ok` 未动；修复后 −96 B，夹具
返回值与 SRAM 快照全部一致。实际 B4 站点与实现前模拟不同：模拟的 `dma` 2 站、`gpio`
3 站 B4 与 `dma` 1 站 B5 因 merge 点/出口 `rD` 活跃被保守拒绝，实际命中落在 `cortex`
2 站与 `rcc` 4 站（规则计数 pin B1=6/B2=3/B3=1/B4=7/B5=1 不变）；
`gpio` 代码与文本均不变。B4 改名后残留 2 B 自拷贝 5 条（`cortex` 1 条 `MOV r0,r0`、
`rcc` 4 条 `MOV r0,r0` ×2 / `MOV r1,r1` ×2），合法且不增长，按冻结白名单不新增删除
规则，记为后续候选。新增 `ARKCC_FEATURE_OPT_BYTEFOLD`（STM32_MIN/!SSA_EMIT 裁剪 0）、
`-fopt-bytefold`/`-fno-opt-bytefold`、裁剪 `C3900U`、`test-bytefold`；默认关。

95 TU 三臂（OFF 臂 = S190 ON：5,908 / 14,996 B / 241,805 文本）：`-fno-` 与 OFF 逐字节
同（OFF IS OFF）；ON **5,878 条 / 14,900 B / 241,325 文本（−96 B、−0.64%）**，5 单元
代码下降（`ll_utils` 908→836、`cortex` 884→876、`rcc` 2,112→2,104、`dma` 2,004→2,000、
`system` 252→248），6 单元文本变化（另含 `dma_ex` 仅文本 47,340→47,325，落在对齐
函数内 code 不变），其余 89 单元文本与代码逐字节不变，0 增长、函数与标签集合不变；
形态 B1 6 / B2 3 / B3 1 / B4 7 / B5 1 / OTHER 0（与实现前模拟 −104 B 差 8 B，原因见上）。
`tests/run_bytefold_tests.py` 全部通过+4 项显式 skip（BF-B3、BF-B5 自然 C/语料不可触发，
BF-B2 flags-live、BF-B4 merge-point 不可自然触发，如实记录）；`tests/asm_cases/run_asm_cmp.py`
`identical=12 differ=0`；全量 `make test` `MAKE_EXIT=0`（唯一 FAIL 行为既有 `selftest`，
非本批引入）。**构建环境注意**：`arkcc.exe` 必须用 UCRT gcc（PATH 中 `ucrt64/bin` 在
`usr/bin` 前）构建；MSYS 运行时 gcc 产物依赖 `msys-2.0.dll`，argv 路径变 UTF-8，会使
既有 gvn/boolfold/chainfold/brclean/bittest/regbirth 文本 pin 假红（指令数不变、文本
每 TU 差 2 字符或 6 字节），非本批引入，未改既有测试 pin。**−96 B 未达冻结的 200 B
门槛（差 104 B）**，按预注册仍 **opt-in、默认关、不进推荐配置**；14,900 / 13,920 =
**1.0704×**（+980 B），**仍未超过 armcc**。见 `docs/S191BYTEFOLD.md`。后续字节通道
（未实现）：删 5 条残留自拷贝（`MOV rX,rX`）；追查被保守拒绝的 `dma`/`gpio` B4/B5 站点
是否需要更精确的 CFG/活跃性模型；补 BF-B2/B3/B4/B5 的自然 C 夹具。

### S192：瘦身折叠——自拷贝删除/CMP #0→CBZ·CBNZ/零值字面池消除/整函数高寄存器改名/PUSH·POP 裁剪/死栈帧删除（`-fopt-slimfold`）——95 TU 代码字节 14,900 → 14,732 B（−168 B，−1.13%），指令 5,878 → 5,861，仍为 armcc 13,920 B 的 1.0583×（未超过；未达 200 B 门槛）

S192 在 `src/backend/arm/backend_arm.c` 新增文本层 pass `ark_slimfold_function`
（`ark_bytefold_function` 之后、`ark_cbz_prune_function` 之前，用户内联汇编跳过），
固定顺序 R1→R6：R1 删除 `MOV rX,rX`（无条件、无 S、r0..r12；5 站，R1 清理 S191
残留自拷贝）；R2 把相邻 `CMP rX,#0; BEQ/BNE .L` 折为 `CBZ/CBNZ`（rX r0..r7、双路径
flags 死、实际宽度后向偏移 0..62 B、非 IT；2 站均在 `rcc` `HAL_RCC_OscConfig`）；
R3 零值字面池词消除（检查池词前一行 `.arkdata*` 符号占位并拒绝，语料 0 命中）；
R4 整函数高寄存器 H→未引用低寄存器 L（H 在 PUSH/POP、L∈r2..r7、L 为 r2/r3 时 H 在
所有 BL/BLX 处不活跃；6 函数：`flash` r8→r7、`gpio` r8→r5、`pwr_ex` r8→r3、`rcc`
r9→r3、`ll_utils` r8→r4 与 r8→r6）；R5 PUSH/POP 未用高寄存器原位替换为低占位
（仅 4→2 B 宽度下降时；11 函数）；R6 唯一 `SUB sp,#N`/`ADD sp,#N` 死栈帧删除
（N%8==0）或补 `N/4` 个 r4..r7 占位并删除（N%4==0；5 函数）。实现与预注册模拟
（−216 B）的差异如实记录：R3 模拟 9 词/16 引用 −36 B 全是 `.arkdatasymw` 符号地址
占位被拒；`dma` `HAL_DMA_IRQHandler` R4 因 r8 跨 BLX 活跃被 save-live 检查拒绝；
R2 `dma` 两站因路径含 BLX 被保守拒绝；R5 实际 11 函数（`ll_utils`
`UTILS_EnablePLLAndSwitchSystem` 在 R4 后仍留未用高寄存器并被 R5 命中，R4+R5 组合）。
新增 `ARKCC_FEATURE_OPT_SLIMFOLD`（STM32_MIN/!SSA_EMIT 裁剪 0）、`-fopt-slimfold`/
`-fno-opt-slimfold`、裁剪 `C3900U`、`test-slimfold`；默认关。

95 TU 三臂（OFF 臂 = S191 ON：5,878 / 14,900 B / 241,325 文本）：`-fno-` 与 OFF
逐字节同；ON **5,861 条 / 14,732 B / 241,058 文本（−168 B、−1.13%）**，指令 −17
（R1 5 + R2 2 + R6 10；R4/R5 不改条数），10 单元代码下降（`gpio` 1,036→980、
`ll_utils` 836→804、`cortex` 876→860、`rcc` 2,104→2,088、`flash` 936→924、`exti`
588→580、`flash_ex` 1,072→1,064、`pwr_ex` 364→356、`system` 248→240、`dma_ex`
2,492→2,488），10 单元文本变化，其余 85 单元逐字节不变，0 增长、函数与标签集合
不变；形态 R1 5 / R2 2 / R3 0 / R4 6 / R5 11 / R6 5 / OTHER 0。
`tests/run_slimfold_tests.py` 全部通过+5 项显式 skip（R3 正例、R1 MOVS 负例、
R2 flags-live/CMP#1/高寄存器负例、R4 caller-saved-only BL-live 负例、R5 不配对
PUSH/POP 负例，如实记录不伪造）；汇编器无改动，`run_asm_cmp.py` identical=12
differ=0；全量 `make test` `MAKE_EXIT=0`（唯一既有 `selftest` FAIL 行为非本批引入）。
**−168 B 未达冻结的 200 B 门槛（差 32 B）**，按预注册仍 **opt-in、默认关、不进推荐
配置**；14,732 / 13,920 = **1.0583×**（+812 B），**仍未超过 armcc**。见
`docs/S192SLIMFOLD.md`。后续字节通道（未实现）：为 R3/R4/R2 拒绝站点补更精确的
符号池/路径/活跃性模型；补齐无法自然触发的负例夹具；评估剩余高寄存器/冗长文本形态。

### S193：深折叠——高寄存器 web 降级/PUSH·POP 裁剪/严格二地址 S 形态/MOVW 小常量与 ADD 地址折叠/跨函数局部常量池（`-fopt-deepfold`）——95 TU 代码字节 14,732 → 14,512 B（−220 B，−1.49%），指令 5,861 → 5,856，仍为 armcc 13,920 B 的 1.0425×（未超过；达 200 B 门槛，余量 20 B）

S193 在 `src/backend/arm/backend_arm.c` 新增整 TU 文本层 pass `ark_deepfold_text`
（`codegen_arm` 文本链末尾 `ark_slimfold_pool_text` 之后，`enable_opt_deepfold &&
buf.len > 0`），按固定顺序四个 stage：`df_stage_h`（H1 高寄存器 reaching-def web
降级 + H2 PUSH/POP 裁剪）、`df_stage_t`（严格二地址 S 形态）、`df_stage_f`（F1
MOVW 小常量→MOVS + F2 ADD 地址折叠）、`df_stage_p`（TU 级局部常量池）；每 stage 前后
用汇编器自身 `pass1_a` 宽度记录器重新排版测址（`df_layout_text`）。P 为最多 6 轮
parity-aware 贪心（锚点文本顺序、值升序），最终布局任一站点 imm 越界/池词缺失则
整体放弃 P 改写。新增 `ARKCC_FEATURE_OPT_DEEPFOLD`（STM32_MIN/!SSA_EMIT 裁剪 0）、
`-fopt-deepfold`/`-fno-opt-deepfold`、裁剪 `C3900U`、`test-deepfold`；默认关。汇编器
`ark_asm_extra_name` 放开 `LSLS/LSRS/ASRS/MULS` 四个核心 Thumb-1 二地址 S 形态助记符，
`tests/asm_cases/run_asm_cmp.py` 的 `SWITCH_CASES` 同步移除这 4 项。

95 TU 三臂（OFF 臂 = S192 ON：5,861 / 14,732 B / 241,058 文本）：`-fno-` 与 OFF
逐字节同；ON **5,856 条 / 14,512 B / 241,721 文本（−220 B、−1.49%）**，指令 −5
（全为 F2 删 `ADD`），10 单元代码下降（`hal` −8、`dma` −4、`dma_ex` −96、`flash`
−8、`flash_ex` −12、`gpio` −36、`rcc` −36、`rcc_ex` −12、`ll_utils` −4、`system`
−4），文本变化 11 单元（另加 `stm32f4xx_hal_exti.c` 仅 H1 改名 r12→r4，代码不变），
其余 84 单元逐字节不变，0 增长、函数集合不变、标签只新增 `.Llit_lp_*`；形态 H1=60 /
H2=22（36 项）/ T=9 / Tweb=11 / F1=9 / F2=5 / P=111（19 锚点、26 标签/池词、3 pad），
与离线黄金模型 0 差异。`tests/run_deepfold_tests.py` 全部通过 +5 项显式 skip；
`run_asm_cmp.py` identical=12 differ=0；全量 `make test` `MAKE_EXIT=0`。**−220 B 达
200 B 门槛（余量 20 B）**，但 14,512 / 13,920 = **1.0425×**（+592 B），**仍未超过
armcc**；按预注册仍 **opt-in、默认关、不进推荐配置**。见 `docs/S193DEEPFOLD.md`。
实现期发现既有 `-fopt-reg16` 对循环型多活跃高寄存器形态错编（非本批引入，未修改），
后续需单独立项定位。

## 5. 板端欠账（`docs/BOARD_VALIDATION.md` §8，仍然成立）

| 欠账 | 现状 |
| --- | --- |
| 每语句约 1.3 KB 的 arena | 大函数在板上仍受 RAM 限制 |
| 串口 RX 偶发丢字节 / 板子偶发失联 | 门禁自动复位兜底，寄存器级根因未定位 |
| 板端没有上传 `aeabi_float.c` | 板端用例走 VFP 或整型路径，软浮由宿主 `test-softfloat` 覆盖 |
| `pyocd -m` 需要固定 cwd | 已修（`reset_board()` 固定） |

**本机无法复验**：探针/板子未接入时，上述四条一条也测不了；`make stm32-check` 需要
armclang，本机没有（见 §7）。

## 6. 门禁的外部依赖只有一个，已写进构建文档

`test-arm-exec` / `test-softfloat` 的 ARM 侧需要 Python 包 **unicorn**（QEMU 核心）。
没有它时那两个门禁打印 `skipped` 并退出 0——**编译器本身不依赖它**，但"全绿"的含义
会因此不同。装法与版本钉在 `docs/BUILD.md` §2.1。

## 7. 本机缺的工具链（不是代码欠账，是环境欠账）

| 缺什么 | 影响 |
| --- | --- |
| armclang / armlink（Keil MDK-ARM） | `make stm32-check` 的两种 scatter 布局核验跑不了；H743 镜像体积/内存核算无法复现 |
| `arm-none-eabi-gcc` / 任一交叉 gcc | 无 |
| Linux / WSL 发行版 | `docs/BUILD.md` §3 的 Linux 宿主一栏只能是静态核对，不是"跑过" |
| `D:/Keil_v5/UV4/UV4.exe` | 板端固件编译/烧录命令在本机跑不了（文档里那条命令保留，路径按各人安装位置） |

规则：这些都装 `D:\AItools` 下的子目录，仓库只放脚本。

## 8. 仓库里的 `arkcc.exe` 是未跟踪的本地产物

`.gitignore` 第 55 行忽略 `arkcc.exe`，所以它是**每台机器自己构建**的。2026-12-10 之前
仓库根目录那份是旧工具链的 32 位产物，行为与源码不一致（已用 gcc 16.2 重建并备份旧件
到 `D:\AItools\tmp\objir\`）。`docs/BUILD.md` §2.1 已把"必须用同一工具链重建"写成规则。

## 9. `--vectorize` 接受但什么也不做

`--vectorize` / `--no_vectorize` 按 armcc 兼容接受（`src/config.c`），但 arkcc 没有
向量化器，`-fopt-*` 里也没有对应开关。与 armcc 的行为差异是真实的：armcc 会向量化。
保留它的理由是不让既有 MDK 工程因为一个无害旗标而编不过。
