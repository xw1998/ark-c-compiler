# S200：公共尾合并与位测试折叠（`-fopt-tailfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S199 `-fopt-slimarm` 之后，95 TU 代码字节为 **12,916 B**（5,237 指令 /
229,069 文本字符；armcc `-O2` 基线 13,920 B，已低于 armcc 1,004 B）。本批按
用户指示：**继续推进，下一批再找新的通道，从 12,916 B 继续往下压**。本批寻找
新的通道——以**跨函数公共尾合并**与**调用实参感知的位测试折叠**为主，并配套
六类此前未用的局部/池化规则，实现为一个新的 TU 级文本层 pass
`ark_tailfold_text`（中文名「尾折叠」），在 `codegen_arm` 文本链末尾、
`ark_slimarm_text` 之后单点调用，统一由旗标 `-fopt-tailfold` 打开。

### 1.0 动机（S199 ON 95 TU 实测）

S199 只处理分段高→低寄存器重命名与零散短形式，仍有四块此前未动过的浪费：

- **跨函数公共尾**：同一 TU 内多个函数以完全相同的 4–24 字节指令序列收尾
  （如 `LDR; CMP; ITE; MOV; RET` 一类返回路径）。由于最后一条总是 `RET`
  （2 B 或 4 B），每个重复尾可共享一次：在一个函数尾首插标签，其余函数尾
  换成 `B .Ltailfold_N`（2 B 相对 4 B 尾即省 2 B；更长的尾省得更多）。语料
  中 9 个单元共有 20 组合并、63 个函数参与。
- **调用实参感知的位测试折叠**：`AND(S) rD, rA, #(1<<k)` 后接
  `CBZ/CBNZ`、`BEQ/BNE` 或 `CMP rD, #0|#mask` + `BEQ/BNE`，可用
  `LSLS rD, rA, #(31-k)` + `BPL/BMI` 替代。S199 的 R2 只因 LDR 后状态与
  flags 检查错过了若干站点；更关键的是：`AND` 与分支之间的 `BL HAL_GetTick`
  等**无参调用**在保守活跃分析里被当作读写 `r0–r3/r12/lr`，把 `rD` 或
  flags 误判为活跃而阻断折叠。后端在 BL 发射点知道真实实参寄存器，把这一
  事实传给 pass 即可多折 40 个站点。
- **栈重载消除**：同一函数内 `LDR rD, [sp, #off]` 连续两次且期间无写回
  `[sp, #off]`、无 `rD` 重定义、无调用/`PUSH/POP`/sp 调整，第二次是冗余
  加载，可删。
- **局部短形式与池化**：逻辑 2-op 窄化（`ORR rD,rD,rS` → `ORRS rD,rS`）、
  三操作数临时折叠（`OP t,a,b; MOV d,t` → `OPS d,other`）、
  `Bcc Lx; B Ly; Lx:` 反转（→ `B!cc Ly`）、低源 `MOV` 拷贝消除、零值
  字面池词改 `MOV #0`、重复字面池词合并。

### 1.1 公共分析模型

- **函数边界 / 语法项 / 寄存器读写模型 / CFG 与数据流 / 宽窄判定**：沿用
  S199 §1.1 的模型（`.cfi_startproc`/`.cfi_endproc` 划函数、标签映射与引用
  记录、16 位寄存器掩码、读/写/flags 读写/控制流类型、后继表、活跃、
  must-def-in、支配集合、宽度镜像）。含 `IT` 的函数整体原样不改；未知助记符
  或解析失败函数保守放弃。
- **RET 活跃出口**：本批活跃分析的 RET 节点 live-out 固定含 `r0` 与 `sp`
  （S199 未加，本批明确加上）。
- **调用实参感知活跃（仅 R4 使用）**：后端在 `RM_CALL` 的直接 `BL name` 发射
  点，当 `ARKCC_FEATURE_OPT_TAILFOLD && g_config.enable_opt_tailfold` 时，把
  本次调用的实参寄存器掩码（按调用约定落在寄存器 home 的实参，由实参个数与
  home 寄存器分配得到）并入 TU 级表 `callee name -> mask`；默认关时不记录，
  零影响。pass 重算活跃时：直接 `BL name` 的读集 = 该 `name` 的掩码并集；
  表里没有的 `name`、其它 BL 发射路径、以及一切 `BLX` 保守读 `r0–r3`；RET
  live-out 含 `r0/sp`。该重算活跃只用于 R4；R1–R3、R5–R9 仍用 S199 保守
  活跃（`BL/BLX` 读 `r0–r3/r12/lr`）。
- **字面池信息**：扫描 TU 文本中 `.Llit*:` 标签及其后一条 `.word <val>`；
  若该 `.word` 的下一行以 `.arkdata` 开头（重定位占位）则记为不可池化条目。

### 1.2 规则（固定相序）

按 **R1 → R2 → R3 → R4 → R5 → R6 → R7 → R8 → R9** 顺序在同一文本上执行；
所有规则共享“已编辑行”集合：已被前序规则编辑或清空的行不再被后续规则改写，
且池规则跳过与已编辑行重叠的条目/引用。所有规则只做预注册允许的改写/删行/
插入，不删除、不改名任何既有标签、伪指令或函数；未命中行逐字节保留。
所有规则的站点都要求当前行文本（空白归一化后）与解析所得指令一致，否则放弃。

1. **R1 栈重载消除**：每函数做前向数据流，状态跟踪 `寄存器 -> 其值来自的
   sp 偏移`：
   - `LDR rD, [sp, #off]`：若已有记录 `rD -> off` 且指令为 2 B 窄形式，则该行
     冗余、清空；随后 `rD` 记为 `off`，清除其它被该指令写且非 `rD` 的寄存器
     记录（`LDR` 只写 `rD`，等价于只保留 `rD`）；
   - `STR* [sp, #off]`：清除所有记录为 `off` 的寄存器（写回使缓存失效）；
   - 调用：清除 `r0–r3/r12/lr`；`PUSH`/`POP` 或改变 `sp` 的指令：清空；
   - `MOV d, src`：`src` 有记录则继承，否则清除 `d`；其它写指令清除被写
     寄存器的记录；
   - 合并规则：所有前驱 `OUT` 取交集，`IN` 至不动点。只在命中节点清空该行。
2. **R2 逻辑 2-op 窄化**：行文本精确为 4 B 形式：
   - `ORR/AND/BIC/EOR rD, rD, rS`（`rD/rS` 低寄存器、非立即数），且 flags 在
     该指令后死亡（`flo` 假）→ `ORRS/ANDS/BICS/EORS rD, rS`（2 B）；
   - `ANDS/ORRS/BICS/EORS rD, rD, rS`（同为 4 B 三操作数形式、低寄存器）→
     `ANDS/ORRS/BICS/EORS rD, rS`（2 B，flags 语义不变，不要求 flags 死亡）。
3. **R3 三操作数临时折叠**：`OP t, a, b`（`OP ∈ {ORR,AND,BIC,EOR,LSL,LSR,ASR}`，
   3 操作数，`b` 非立即数；临时 `t` 可为高寄存器）后紧跟（仅允许隔空行、
   `@` 注释与 `.L*` 标签；遇到非 `.L` 标签放弃）一条 `MOV d, t`，且
   `d ∈ {a, b}`、`d` 与另一个源 `other` 均为低寄存器；要求 flags 在 `MOV`
   后死亡且 `t` 在 `MOV` 后死亡。改写：`OP t,a,b` 行 → `OPS d, other`，
   删除 `MOV` 行。
4. **R4 位测试折叠**：要求 `AND(S) rD, rA, #mask`（`rD/rA` 低寄存器，
   `mask = 1<<k` 且 `0 ≤ k ≤ 30`），使用 §1.1 的**调用实参感知活跃**：
   - 紧跟 `CBZ/CBNZ Ltgt`（仅 `AND`）→ `LSLS rD, rA, #(31-k)` + `BPL/BMI Ltgt`
     （`CBZ→BPL`、`CBNZ→BMI`）；
   - 紧跟 `BEQ/BNE Ltgt`（仅 `ANDS`）→ `LSLS` + `BPL/BMI`（`BEQ→BPL`、
     `BNE→BMI`）；
   - 紧跟 `CMP rD, #0` 或 `CMP rD, #mask`（`AND` 或 `ANDS` 均可）且其后紧跟
     `BEQ/BNE Ltgt`：`AND` 行 → `LSLS`，删除 `CMP` 行，分支映射
     （`CMP #0`：`BEQ→BPL`、`BNE→BMI`；`CMP #mask`：`BEQ→BMI`、
     `BNE→BPL`）。
   - 上述“紧跟”允许跳过空行与在全文本中仅出现一次（未被引用）的 `.L` 标签
     行（标签行保留）；要求 `flo` 在分支后为假且 `rD` 在分支后死亡。
5. **R5 Bcc-over-B 反转**：函数内 `Bcc Lx` 后紧跟 `B Ly`，且 `Lx` 恰为
   `B` 的下一条指令（函数标签映射到指令索引 `ii+2`）；`Bcc` 属于可反转对
   （`BEQ↔BNE`、`BHS↔BLO`、`BCS↔BCC`、`BHI↔BLS`、`BGE↔BLT`、`BGT↔BLE`、
   `BMI↔BPL`、`BVS↔BVC`）。改写：`Bcc Lx` → `B!cc Ly`，删除 `B Ly` 行，
   标签 `Lx` 保留。
6. **R6 低源 MOV 拷贝消除**：站点 `MOV d, src`（`d≠src`，均为低寄存器，
   flags 在该指令后死亡）。沿 CFG 从后继出发，只沿 `d ∈ live_in` 的节点扩散，
   得到区域 `region`（仅 `d` 活跃且沿所有 `d` 活跃后继可达的节点）；要求：
   - 区域内任一节点写 `src` 或写 `d` → 放弃；
   - 区域内任一节点为 `RET` → 放弃；
   - 区域内任一节点为调用且 `src ∈ {r0,r1,r2,r3,r12,lr}` → 放弃；
   - 任一区域节点的后继 `s2 ∉ region` 满足 `d ∈ live_in[s2]` → 放弃；
   - 任一区域节点所在行已被编辑或文本不匹配 → 放弃。
   改写：区域内每个节点行的操作数部分（助记符之后）用整词匹配把 `d` 替换为
   `src`（其它字节保留），删除 `MOV` 行。
7. **R7 零值字面池词转 `MOV #0`**：对字面池中值为 0 的非重定位条目 `lab`，
   要求至少有一条 `LDR rD, lab` 引用、所有引用行都是 2 B 窄 `LDR` 且 flags 在
   该指令后死亡，且标签/`.word`/引用行均未被前序规则编辑。改写：各引用行 →
   `MOV rD, #0`；删除该条目的 `.word` 行（`.Llit_*` 标签行保留，标签集合
   不变）。
8. **R8 重复字面池词合并**：对字面池中非重定位条目按值分组；同值多个条目时
   保留行号最大的条目 `keep`，其余条目 `lab`：把所有 `LDR ..., lab` 引用行
   重定向为 `keep`（改标签记号，其余字节保留），删除被并条目的 `.word` 行
   （标签行保留）。跳过 `.word`/标签行或引用行已被前序规则编辑的条目。
9. **R9 跨函数公共尾合并**：每个函数（跳过含 `IT` 的函数）若最后一条指令为
   `RET` 且指令数 ≥2，从末尾向前取长度 `k = 1..min(8, n-1)` 的后缀作为候选
   尾：
   - 尾内部（不含最后 `RET`）不得含 `B/Bcc/CBZ/CALL/RET/BAR` 类指令，且尾
     内部任何指令（不含尾首 `s`）不得是函数内分支目标；满足时把该尾加入
     分组（键 = 尾各指令的空白归一化文本）；
   - 仅考虑总字节 `sz > 2` 的分组；按 `sav = (n_occ-1) × (sz-2)` 降序贪心：
     过滤掉已使用函数与任一尾行已被前序规则编辑的函数，可用函数仍 ≥2 时取
     其中一个为 canonical，在其尾首行前插入新标签 `.Ltailfold_N:`；其余每个
     可用函数的尾首指令行替换为 `B .Ltailfold_N`，尾部其余指令行清空（这些
     行上原有标签行保留）；这些函数标记为已使用，互斥参与后续组。

**安全边界**：函数集合不变；既有标签集合不变（允许新增 `.Ltailfold_*` 尾
标签，先例 S199 `.Llit_s199_*`）；不删除任何标签/伪指令/函数；未命中行逐
字节保留；IT 函数跳过；未知助记符/解析失败函数跳过；所有改写均以活跃/
数据流/调用实参元数据为据。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S199 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold -fopt-thinfold -fopt-microfold -fopt-guardfold -fopt-guardarm
-fopt-slimarm`）为 **OFF 臂**（**5,237 指令 / 12,916 代码字节 / 229,069 文本
字符**）；**ON 臂** = OFF 臂 + `-fopt-tailfold`。主口径为 `-c` 功能对象
`ARKOBJ2` 偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过
   门槛（相对 12,916 B 需降至 **≤12,716 B**）；无论是否通过，本批按既有约定以
   **opt-in、默认关**交付，不改既有测试 pin 与推荐配置列表。任何单元代码字节
   不得增长；**函数集合不变**；**既有标签集合不变**（仅允许新增 `.Ltailfold_*`）；
   ON 指令数不得多于 OFF（≤5,237）。预注册预期 95 TU 代码字节 12,916 →
   **12,664 B**（净省 **252 B**，1.9511%），指令 5,237 → **5,172**（−65），
   文本字符 229,069 → **227,944**（−1,125）；12,664 / 13,920 = **0.90977×**
   （RATIO 9098），**低于 armcc 13,920 B 1,256 B**。**若实测 <200 B 如实记录
   未达门槛、不放松判据凑数**；若实测与预注册有差异（例如调用实参元数据覆盖
   不足导致 R4 少折），按实际回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-tailfold` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S199 ON 臂 pin（5,237 / 12,916 / 229,069）
   逐单元逐字节相同。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.2 九类改写：
   R1 清空冗余 `LDR` 行；R2 改短形式逻辑指令；R3 `OP+MOV` 两行改为 `OPS` 一行
   （删 `MOV`）；R4 `AND→LSLS`、删 `CMP`（若）、`BEQ/BNE/CBZ/CBNZ→BMI/BPL`；
   R5 `Bcc→B!cc`、删 `B`；R6 区域内操作数 `d→src`、删 `MOV`；R7 `LDR→MOV #0`、
   删 `.word`（保留 `.Llit_*` 标签行）；R8 重定向 `LDR` 池标签、删被并 `.word`
   （保留标签行）；R9 前插 `.Ltailfold_N:`、其余尾首改 `B .Ltailfold_N` 并清空
   余行（保留原有标签行）。不得删除/改名任何既有标签、指令伪指令或函数；
   未命中行逐字节保留；既有指令数不增。
4. **语义**：可执行夹具覆盖正例与关键负例（两臂返回值、512 字节 SRAM 快照、
   sp 一致；ON 代码不增长；95 TU 全部编译通过）：
   - R1 正例：同函数重复 `LDR rD, [sp, #off]` 且无写回，ON 删除冗余加载、结果
     一致；负例：期间有 `STR` 写回/调用/`rD` 重定义/`sp` 调整则不改；
   - R2 正例：`ORR rD,rD,rS` 变 `ORRS rD,rS`；负例：flags 在之后仍被读（无 `S`
     形式）不改；
   - R3 正例：`OP t,a,b; MOV d,t` 折成 `OPS d,other` 且结果一致；负例：`t` 或
     flags 在 `MOV` 后仍活跃不改；
   - R4 正例（含调用实参感知）：`AND #mask; CMP; BEQ/BNE`、`ANDS; BEQ/BNE`、
     `AND; CBZ/CBNZ` 折叠为 `LSLS; BMI/BPL`，其中夹有 0 参调用（如
     `HAL_GetTick` 型空参函数）时仍可折叠；负例：`rD` 分支后活跃、flags 分支后
     活跃、调用传入 `rD`（实参掩码含 `rD`）时均不折；
   - R5 正例：`Bcc Lx; B Ly; Lx:` 变 `B!cc Ly`；负例：`Lx` 不指向 `B` 的下一条
     不改；
   - R6 正例：`MOV d,src` 后 `d` 仅作使用、区域后 `d` 死亡，改写后结果一致；
     负例：区域内写 `src`/写 `d`/有调用传参 `src` 在 r0–r3/lr/区域外 `d` 活跃
     不改；
   - R7 正例：零值池词改 `MOV #0` 且 `.word` 删除、结果一致；负例：flags 在
     `LDR` 后活跃不改；
   - R8 正例：同值两池词合并、引用重定向到保留标签且结果一致；
   - R9 正例：两个函数同尾合并为 `B .Ltailfold_N` 且返回值/调用者寄存器保持；
     负例：尾内部有分支目标或调用不合并。
5. **裁剪**：`-DARKCC_FEATURE_OPT_TAILFOLD=0` 时 `-fopt-tailfold` 按名拒绝
   （`C3900U`），`-fno-opt-tailfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S199 ON 95 TU 产物文本 + 规则改写后重新汇编）

在 S199 ON 95 TU 文本上按 §1.1/§1.2 改写（工作副本测量，旗标与 OFF 臂一致），
以完整汇编旗标重新汇编并读 `ARKOBJ2` `code_len`；95/95 汇编成功。基线总和精确
等于 **12,916 B**（与 S199 ON pin 逐字节一致）。原型对阻塞 R4 站点的调用目标
按 HAL 源码核实实参个数（`HAL_GetTick`、`FLASH_FlushCaches`、
`FLASH_SetErrorCode`、`HAL_RCC_GetSysClockFreq` 均 0 参；`HAL_DMA_Abort` 1 参，
阻塞站点 `d=r2` 不受影响）；正式实现改为后端元数据，读数以实测为准。

| 规则 | 命中 | 单规则实测净省 |
|---|---:|---:|
| R1 栈重载消除 | 3 条 `LDR` / 1 单元（`gpio`） | 8 B |
| R2 逻辑 2-op 窄化 | 1 站点 / 1 单元（`gpio`） | 4 B |
| R3 三操作数临时折叠 | 3 站点 / 1 单元（`gpio`） | 12 B |
| R4 位测试折叠 | 40 站点 / 5 单元（`dma` 5、`flash` 3、`pwr_ex` 5、`rcc` 15、`rcc_ex` 12） | 88 B |
| R5 Bcc-over-B 反转 | 3 站点 / 1 单元（`dma_ex`） | 8 B |
| R6 低源 MOV 拷贝消除 | 5 站点 / 4 单元（`dma` 1、`flash_ex` 1、`gpio` 2、`rcc` 1） | 8 B |
| R7 零值池词转 `MOV #0` | 5 池词 / 8 引用 / 4 单元（`dma`、`flash_ex`、`rcc`、`rcc_ex`） | 20 B |
| R8 重复池词合并 | 11 组 / 3 单元（`dma_ex` 7、`rcc` 2、`ll_utils` 1；组合中在 R7 之后为 10 组） | 12 B |
| R9 跨函数公共尾合并 | 20 组 / 63 函数 / 9 单元 | 96 B |
| **合计（按相序组合、重新汇编实测）** | — | **12,916 → 12,664 B（−252 B）**，5,237 → 5,172 指令（−65），229,069 → 227,944 字符（−1,125） |

- 逐单元组合代码字节（OFF→ON，仅列出变化的 12 个单元）：
  `stm32f4xx_hal.c` 532→508；`stm32f4xx_hal_cortex.c` 824→820；
  `stm32f4xx_hal_dma.c` 1908→1892；`stm32f4xx_hal_dma_ex.c` 1496→1480；
  `stm32f4xx_hal_flash.c` 840→828；`stm32f4xx_hal_flash_ex.c` 1012→996；
  `stm32f4xx_hal_gpio.c` 900→872；`stm32f4xx_hal_pwr.c` 408→392；
  `stm32f4xx_hal_pwr_ex.c` 340→312；`stm32f4xx_hal_rcc.c` 1872→1828；
  `stm32f4xx_hal_rcc_ex.c` 952→924；`stm32f4xx_ll_utils.c` 744→724；
  其余 83 单元代码字节不变（其中 `stm32f4xx_hal_exti.c` 文本变化、代码字节
  不变）。
- 逐单元指令数变化（组合）：`hal` −13、`cortex` −2、`dma` −1、`dma_ex` −3、
  `exti` −1、`flash` −2、`flash_ex` −6、`gpio` −8、`pwr` −9、`pwr_ex` −8、
  `rcc` −4、`rcc_ex` 0、`ll_utils` −8；总 −65，无单元指令数增长。
- 文本变化单元共 13 个（字符数 OFF→ON）：`hal` −16；`cortex` +20；`dma` −55；
  `dma_ex` −294；`exti` +9；`flash` 0；`flash_ex` −109；`gpio` −145；
  `pwr` −24；`pwr_ex` −63；`rcc` −242；`rcc_ex` −112；`ll_utils` −94；
  总 229,069 → 227,944（−1,125）。个别单元文本字符增长来自 R9 插入
  `.Ltailfold_*` 标签与远端 `B`，其代码字节与指令数均不增长。
- 组合 252 B ≥ 200 B 门槛，余量 52 B；12,664 / 13,920 = 0.90977×，低于 armcc
  1,256 B。
- 已评估否决：尾长上限增大（k>8）不增收益（总尾合并恒为 96 B）；R8 进一步
  优化（`dma_ex` 函数局部池与尾部共享池合并）受 LDR literal 前向 0..1020 范围
  约束会放宽 LDR 宽度，收益为负，放弃；R6 放宽保守条件的剩余站点无可证安全
  的放宽方式，放弃；R4 对 `BLX` 站点保持保守，不折。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_TAILFOLD` 段，
实现独立文本层分析（复用/仿照 S199 的 `S199Item`/`s199_parse_func`/`s199_rw`/
`s199_width`/`DfLines` 与 `df_lines_*` 辅助）：

- 解析 `AsmBuffer` 文本为行数组，按 `.cfi_startproc`/`.cfi_endproc` 划函数；
  每函数建立指令项、标签映射、引用计数、读写集合与 flags 读写，跳过含 IT 的
  函数；计算 CFG 后继、保守活跃（RET 加 `r0/sp`）、must-def-in、支配集合；
  实现 R1–R9 与固定相序；生成编辑列表（替换/删除/前置插入），保留既有标签行，
  写回 `AsmBuffer`。在 `codegen_arm` 文本链末尾、`ark_slimarm_text` 之后单点
  调用（`g_config.enable_opt_tailfold && buf.len > 0`）；前向声明同 S199。
- **调用实参元数据**：在 `RM_CALL` 直接 `BL name` 发射点，当
  `ARKCC_FEATURE_OPT_TAILFOLD && g_config.enable_opt_tailfold` 时记录
  `name -> 实参寄存器掩码`（由 `nreal` 与 `rm_call_home` 的 home 寄存器得到，
  同 target 多次调用取并集）；表在 `codegen_arm` 开头重置；其它 BL 发射点与
  `BLX` 不记录，pass 中保守按 `r0–r3`。R4 使用该元数据重算的活跃（仅 R4），
  其余规则使用保守活跃。
- 配置接线（照 S199 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_TAILFOLD`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 或 `!ARKCC_FEATURE_OPT_SLIMARM` 时为 0，其余为 1）；
  `include/config.h` 新增 `enable_opt_tailfold`（默认 0）；`src/config.c`
  默认关、解析 `-fopt-tailfold`/`-fno-opt-tailfold`/`tailfold`、日志打印；
  `src/main.c` 裁剪（`!ARKCC_FEATURE_OPT_TAILFOLD`）时按名拒绝
  `-fopt-tailfold` 并报 `C3900U`，`-fno-opt-tailfold` 仍接受；`Makefile` 新增
  `test-tailfold` 目标调用 `tests/run_tailfold_tests.py` 并入 `test` 列表。
- 测试 `tests/run_tailfold_tests.py`：仿 `run_slimarm_tests.py`——OFF IS OFF
  95 单元 pin（5,237 / 12,916 / 229,069）、ON 总 pin（5,172 / 12,664 /
  227,944）、200 B 门槛与 armcc 比值如实断言、逐单元代码 pin 与无增长、函数/
  既有标签集合不变（允许新增 `.Ltailfold_*`）、行级形态分类、正负例夹具执行、
  裁剪构建 `C3900U` 与无旗标一致。
- 汇编器侧：本批无汇编器改动。

## 5. 实测结果（实现后回填，不改 §2 判据）

（待实现完成后回填。）

## 6. 门禁与回归（实现后回填）

（待实现完成后回填。）
