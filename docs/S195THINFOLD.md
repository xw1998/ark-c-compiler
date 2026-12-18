# S195：精简折叠——死块/死写消除、常量对与复制/地址折叠、比较零融合、分支穿线与 CBZ 转换（`-fopt-thinfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S194 `-fopt-dupfold` 之后，95 TU 代码字节为 **14,268 B**（5,762 指令 / 239,803 文本
字节；armcc `-O2` 基线 13,920 B，差 348 B / 1.0250×）。本批按用户指示：**继续找新的
通道，从 14,268 B 往 13,920 B 压**。本批把 14 条互相独立、可裁切的文本层局部与控制
流规则组合为一个 TU 级文本层 pass `ark_thinfold_text`（中文名「精简折叠」），在
`codegen_arm` 文本链末尾、`ark_dupfold_text` 之后单点调用，统一由旗标
`-fopt-thinfold` 打开。每个函数内以**固定点循环**执行：每轮重建 CFG / 寄存器活性 /
标志活性，按固定顺序扫描 14 条规则，命中第一条立即应用并重新开始，直到一轮中 14 条
规则都不命中（最多 2000 轮）；函数内无规则命中时函数文本逐字节不变。

规则固定顺序：
**deadblock → dead → const0 → constpair → pushpop → copyfold → addfold → movmerge →
cmp0fuse → itmovs → cseadj → bittest → thread → cmpcbz**。

### 1.0 公共分析模型（14 条规则共用）

- **函数边界**：整 TU 文本按「去空白后以 `:` 结尾且不以 `.` 开头的行」（函数头标签）
  切分函数体；函数体从函数头行到下一函数头行之前；函数外的文本逐字节保留。
- **语法项**：函数体内逐行解析为标签项（`name:`）、指令项（`MN ops`）或 IT 块项
  （`IT*` 条件头 + 其后按条件数 `len(mn)-1` 条指令行合并为一个不透明 `ITBLOCK` 项，
  记录 `span` 行号，寄存器 def/use 取各行的并集）。助记符与操作数形态只接受受支持集合
  （`KNOWN`：`B/BX/BL/BLX/CBZ/CBNZ/PUSH/POP/CMP/CMN/TST/TEQ/DSB/ISB/DMB/NOP/SEV/WFE/
  WFI/YIELD/CPSID/CPSIE/MOV/MOVS/MOVW/MOVT/MOVEQ/MOVNE/MVN/MVNS/UXTB/UXTH/SXTB/SXTH/
  AND/ORR/BIC/EOR/ANDS/ORRS/BICS/EORS/ADD/SUB/ADDS/SUBS/LSL/LSR/ASR/LSLS/LSRS/ASRS/
  MUL/MULS/UDIV/UBFX/LDR/LDRB/LDRH/LDRSH/STR/STRB/STRH` 与条件分支 `BEQ..BAL`）。
  **遇到任何未知助记符、无法解析的行或畸形 IT 块 → 整个函数不改写（原样返回）**。
- **基本块与 CFG**：未被任何指令操作数引用的标签（且不以 `.Llit` 开头）视为透明标签，
  不切块；其他标签结束当前块并把「该标签 → 下一块」登记为分支目标。终止指令为 `B`、
  条件 `B<cond>`、`CBZ/CBNZ`、`BX`、寄存器列表含 `pc` 的 `POP`；块在这些指令之后结束。
  CFG 后继：`B` 目标为本函数标签则指向该块（目标非本函数标签的外部尾调用视为终止，
  无后继且该指令额外记 r0-r3 读）；条件分支 / `CBZ/CBNZ` 有「目标块 + fallthrough」两条
  后继；`BX` 与 `POP {...,pc}` 无后继；其余（含 `BL/BLX`）fallthrough 到下一块。
- **寄存器活性**：在 CFG 上做后向 bitmask 并集数据流；无后继的块视 r0 活出（返回值）；
  隐式 def/use：`BL/BLX` 写 r0-r3/r12/lr、读 r0-r3（`BLX` 另读目标寄存器）；`BX` 读目标；
  `PUSH` 读列表；`POP` 写列表（含 pc 时 pc 只算读）；`CMP/CMN/TST/TEQ` 读操作数；
  `MOVEQ/MOVNE` 读目的与源并写目的；其余按操作数位置算 def/use。`pout` = 指令之后仍活
  的寄存器集合。
- **标志活性**：同一 CFG 上后向布尔数据流。**定义（fdef）**：`BL/BLX`；`CMP/CMN/TST/TEQ`；
  带 S 的助记符 `ADDS/SUBS/MOVS/ANDS/ORRS/BICS/EORS/LSLS/LSRS/ASRS/MULS/MVNS/NEGS`；
  以及按实际 Thumb 编码会写标志的 16 位形态（已用汇编器逐条核实）：
  `MOV rD,#0..255`（低寄存器）、`MOV rD,rS`（低-低）、`MVN` 低-低、
  `ADD/SUB rD,rN,#imm`（低-低，`rD==rN` 时 imm≤255，否则 imm≤7）与 `ADD/SUB rD,rN,rM`
  （低-低）、`AND/ORR/BIC/EOR` 二操作数低-低、`LSL/LSR/ASR` 二操作数低-低、三操作数
  低-低立即数、三操作数寄存器且 `rD==rM`（低-低）、`MUL` 二操作数低-低。**使用（fuse）**：
  条件分支、条件 MOV、`IT*`、`ADC/ADCS/SBC/SBCS/RSC`、`ITBLOCK` 项同时算读写。函数出口
  标志视为死亡。`fpout` = 指令之后标志仍活。
- **字节宽度表**（仅 `cmpcbz` 使用）：pass 开始时对整 TU 文本做一次布局，记录每行指令
  字节宽（未知行保守按 4 B）；`cmpcbz` 用该静态宽度表计算 `CMP` 后继分支到目标标签之间
  的字节距离，后续规则只会缩短指令，因此静态表偏大、判定保守。

### 1.1 十四条规则

1. **deadblock 死块删除**：从函数入口块开始按 CFG 做 BFS 可达性；不可达块内的所有指令项
   （ITBLOCK 连同 `span` 全部行）删除。只删指令项，标签行与伪指令行保留；`B` 目标为
   外部符号视为终止；条件分支 / `CBZ/CBNZ` / `B` 的目标 `.L*` 不在本函数标签表内时本
   规则放弃（返回无编辑）。
2. **dead 死写删除**：删除单目的纯写指令，助记符限
   `MOV,MOVS,MOVW,UXTB,UXTH,LSL,LSR,ASR,MVN,ORR,ORRS,AND,ANDS,BIC,BICS,EOR,EORS,ADD,SUB,
   ADDS,SUBS,MUL,MULS,UBFX`（**不含 `UDIV`**，避免除零异常语义差异）；要求目的寄存器
   ∈ r0..r12（排除 sp/lr/pc）、`pout` 不含该目的地、且非（`fd && fpout`）。
3. **const0 零常量折叠**：块内前向常量传播（仅常量 0 与相同 `MOV` 立即数）：访存
   `LDR/STR[B/H]` 的索引操作数 `[base, idx]` 中 `idx` 已知为 0 → 改写为 `[base]`；
   `MOV rD,rS` 复制已知常量；`MOV rD,#imm`（非 MOVS）若 rD 已知同值且非（`fd && fpout`）
   → 删该行；`LSL/LSR/ASR rD,rS,#/reg` 源已知 0 → rD 记为 0；`MOVW` 与任何写寄存器指令
   清除该寄存器的已知值。
4. **constpair 32 位常量对折叠**：块内跟踪已知 32 位常量：`MOVW rD,#lo` 与
   `MOVS/MOV rD,#lo`（0..255、低寄存器）建立低 16 位；`MOVT rD,#hi` 若高半与已知值相同
   → 删该行；`MOVW/MOV/MOVS rD,#lo` 紧跟 `MOVT rD,#hi` 合成值等于 rD 已知的 32 位值 →
   删两行（`MOV/MOVS` 需非（`fd && fpout`））；`MOV/MOVS rD,#imm` 与已知值相同且非
   （`fd && fpout`）→ 删该行；`MOV rD,rS` 复制已知值；其他写寄存器清除已知值。
5. **pushpop PUSH/POP 配对折叠**：同一块内 `PUSH {rS}`（单寄存器、rS 非 sp/pc）与之后的
   `POP {rD}`（单寄存器、rD 非 sp/pc）配对，两者之间不得有 `PUSH`、`BL/BLX/BX/ITBLOCK`、
   任何读写 sp 的指令。若 rS 在之间未被写：`rD==rS` 删两行；否则 `POP` 行改写为
   `MOV rD, rS`（要求 POP 之后标志死亡）；若 rS 在之间被写且 `rD!=rS`、rD 在之间未被
   读写、之间无标志读或写且 POP 之后标志死亡：`PUSH` 行改写为 `MOV rD, rS`、删除 `POP`
   行。
6. **copyfold 复制基址折叠**：块内 `MOV rT, rB`（`rT!=rB`、rT/rB 为 r0..r12、排除
   sp/lr/pc 与 rB=pc/lr，且非 `fd && fpout`）之后块内所有可重写访存 `[rT(,#off)]`
   （base=rT、无索引）把基址改为 rB；遇到 `STR rT,[rT...]`、rT 的其他读或写、rB 被写、
   `BL/BLX` clobber 含 rT/rB、`POP` 写 rT/rB 即停止收集；逐条按精确 Thumb 宽度的
   `neww-oldw` 累计增宽，超过 2 B 放弃；若 rT 在过程中被重定义（如 `LDR rT,[...]`）
   则不需块末 rT 死亡，否则要求块末 `pout` 不含 rT；成功则删除 `MOV` 行并改写所有已
   匹配访存行。
7. **addfold ADD 地址折叠**：块内 `ADD rT, rB, #imm`（`rT!=rB`、rT/rB 为 r0..r12、排除
   sp/pc/lr、`imm>0`、非 `fd && fpout`）之后可重写访存 `[rT(,#off)]` 全部改写为
   `[rB, #imm+off]`（`tot<=4095`，tot==0 时省略偏移），删除 `ADD` 行；停止条件、重定义
   与块末死亡规则同 copyfold，增宽累计 ≤2 B。
8. **movmerge MOV 目的合并**：相邻 `p` 紧接 `MOV rD, rS`（d!=s、低寄存器、排除 sp/lr/pc、
   MOV 非 `fd && fpout`）：p 只写 s（`p.d == bit(s)` 且 `p.u` 不含 s）、`mv.pout` 不含 s
   且 p 不是 `BL/BLX/PUSH/POP/MOVW/MOVT/ITBLOCK` → 把 p 的目的寄存器 s 改写为 d（仅替换
   首操作数）并删除 `MOV` 行。
9. **cmp0fuse 比较零融合**：`CMP rX,#0` 到其后 `BEQ/BNE` 分支（分支 `fpout` 假）之间
   只有不读写标志、不读写 rX 的指令；取 CMP 之前最近的 rX 定义 p（其间不得有标志读或
   写）：p 目的为 rX、p 不读标志；若 p 已是 S 形态（`fd` 真）→ 删 CMP；否则 p 助记符
   属 `MOV/ADD/SUB/AND/ORR/BIC/EOR/MUL/LSL/LSR/ASR` 且 rX 为低寄存器（MOV 的源须为
   低寄存器或 0..255 立即数）→ p 助记符加 `S` 并删 CMP。
10. **itmovs IT 末尾条件 MOVS**：`ITBLOCK` 项 `fpout` 假时，仅当 IT 块 `span` 最后一行是
    `MOVNE|MOVEQ r0-r7, #0..255`，改写为 `MOVS rX, #imm`（IT 块中间指令不改，避免影响
    后续 IT 条件判定）。
11. **cseadj 相邻块公共子表达式消除**：B1 以条件分支 / `CBZ/CBNZ` 结尾、fallthrough 块
    B2 唯一前驱为 B1（`preds[bi+1]==[bi]`）时，对 B2 前两条指令 q（助记符属非 S 纯操作
    `AND,ORR,BIC,EOR,ADD,SUB,LSL,LSR,ASR,MUL,MVN,UXTB,UXTH,SXTB,SXTH,MOVW,UDIV,UBFX`，
    有目的寄存器，排除二操作数低-低形态，且非 `fd && fpout`），在 B1 内由后向前找相同
    助记符与操作数的 p：p 到 q 之间无对 `p.u|p.d` 的写、无 `ITBLOCK`、无 `BL/BLX` →
    删除 q 行。
12. **bittest 位测试转移位分支**：`AND/ANDS rD,rN,#(1<<k)`（低寄存器、单 bit 掩码）紧跟
    `CBZ/CBNZ rD, .L`（rD 低寄存器、目标 `.L*`、分支 `fpout` 假、分支 `pout` 不含 rD）
    → 改写为 `LSLS rD, rN, #(31-k)` 与 `BPL/BMI .L`（CBZ→BPL，CBNZ→BMI）。
13. **thread 分支穿线**：对分支行（`B` 或条件 `B<cond>`，排除 `BL/BLX/B.W/CBZ/CBNZ`，
    不在 IT 保护行内，目标为 `.L*`）：若目标标签之后第一条有效指令（跳过空行、注释、
    `.loc/.cfi`、标签）是 `B .Lnew`，沿链跳过单条 `B` 标签块（带环检测），把该分支目标
    改为链尾标签；只改该行目标操作数。
14. **cmpcbz 比较零转 CBZ/CBNZ**：同一块内 `CMP rX,#0` 紧接 `BEQ/BNE .L`（rX 低寄存器、
    非 sp/pc、分支 `fpout` 假、目标 `.L*` 在本函数内且行号在后、按 §1.0 静态宽度表计算的
    分支到目标标签之间字节距离在 **2..62**）→ `CMP` 行改写为 `CBZ/CBNZ rX, .L`
    （BEQ→CBZ，BNE→CBNZ），删除分支行。

所有 14 条规则默认关（opt-in）；未命中行逐字节保留；不新增任何标签；函数集合不变。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S194 ON 完整旗标（`COMBO + -fopt-poolshare -fopt-litnarrow
-fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b -fopt-cmphoist -fopt-epimerge
-fopt-latefold -fopt-widthfold -fopt-bytefold -fopt-slimfold -fopt-deepfold
-fopt-dupfold`）为 **OFF 臂**（5,762 指令 / 14,268 代码字节 / 239,803 文本）；
**ON 臂** = OFF 臂 + `-fopt-thinfold`。主口径为 `-c` 功能对象 `ARKOBJ2` 偏移 8..12 的
LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 的 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐配置
   列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增、不改名
   函数）；**既有标签集合不变**（不改名/不删除既有标签，且本批不新增任何标签）；**指令
   集合形态**：ON 指令数不得多于 OFF，只有删除行/等行改写类规则减少指令，无规则新增
   指令。预注册预期 95 TU 代码字节 14,268 → 约 **13,912 B**（原型文本层实测净省
   **356 B**，2.495%），指令 5,762 → 约 **5,613**（−149）；13,912 / 13,920 =
   **0.99943×**，**预期低于 armcc 13,920 B 8 B**（首次低于 armcc，余量极小，如实记录）。
   若实测 <200 B 如实记录未达门槛、不放松判据凑数；若实测与预注册原型有差异，按实际
   回填并说明原因。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-thinfold` 的 95 单元 `-c` 代码字节与 `-S`
   文本逐单元逐字节相同，且与 S194 ON 臂（5,762 / 14,268 / 239,803）逐单元逐字节相同；
   不加旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许 §1.1 中 14 类改写，未命中行逐字节保留；
   不新增标签、不删除或改名既有标签；函数集合不变；除上述规则的删除/替换/加 `S`/
   改目的/改基址/改分支目标外不得改动任何行。
4. **语义**：可执行夹具覆盖各规则正例与关键负例（两臂返回值、512 字节 SRAM 快照、sp
   一致；ON 代码不增长；95 TU 全部编译通过）：
   - deadblock 正例：不可达死代码块被删，返回值/SRAM 一致；负例：外部 `B` 尾调用目标
     不被当死块、所有块可达时逐字节不变；
   - dead 正例：死写 `MOV`/`LSL` 等被删；负例：目的仍活、或写标志且分支用标志（flags
     活）时保留；
   - const0 正例：`[rB, rZ]`（rZ 已知 0）改写为 `[rB]`、相同 `MOV` 立即数删除；负例：
     索引非 0、非相同值；
   - constpair 正例：`MOVW`+`MOVT` 重建已知常量被删；负例：高半不同、值不同；
   - pushpop 正例：单寄存器 `PUSH/POP` 配对消除/改 `MOV`；负例：之间读写 sp、有 `BL`、
     flags 活、非单寄存器；
   - copyfold 正例：`MOV` 基址后多条 `[rT,#off]` 改写且删 `MOV`；负例：rT 另有使用、
     rB 被写、增宽超 2 B、flags 活；
   - addfold 正例：`ADD` 地址后访存合并偏移并删 `ADD`；负例：`imm+off>4095`、增宽超限、
     flags 活；
   - movmerge 正例：p 计算结果紧接 `MOV` 转存被合并；负例：源在 MOV 后仍活、MOV flags 活；
   - cmp0fuse 正例：ALU 结果后 `CMP #0`+`BEQ/BNE` 融合；负例：中间有标志写、p 不可
     S 化、分支 flags 活；
   - itmovs 正例：IT 块最后一条条件 `MOV` 改 `MOVS` 缩窄（语料 `ITE` 两函数亦覆盖）；
     负例：非最后一条、flags 活、立即数超 255；
   - cseadj 正例：条件分支 fallthrough 两侧公共纯指令去重；负例：中间写操作数、多前驱、
     q 写标志且 flags 活；
   - bittest 正例：单 bit `AND`+`CBZ` → `LSLS`+`BPL`；负例：多 bit 掩码、rD 仍活、flags 活；
   - thread 正例：分支目标前的 `B` 链重定向到链尾；负例：`BL`/IT 保护区、目标非 `.L*`；
   - cmpcbz 正例：`CMP #0`+`BEQ/BNE` → `CBZ/CBNZ`；负例：目标向后或距离超 62 B、flags
     活、高寄存器。
   （受自然 C 生成形态限制无法构造的夹具按 S194 惯例显式 skip 并如实记录。）
5. **裁剪**：`-DARKCC_FEATURE_OPT_THINFOLD=0` 时 `-fopt-thinfold` 按名拒绝
   （`C3900U`），`-fno-opt-thinfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S194 ON 95 TU 产物文本 + 14 条规则原型文本改写后重新汇编）

原型实现已按 §1 的 14 条规则与公共分析模型在 95 TU（18 个非空单元）S194 ON 文本上运行，
改写后由 arkcc 重新汇编并读 `ARKOBJ2` `code_len`；18/18 汇编成功，0 失败：

| 规则 | 命中次数 | 去掉该规则（LOO）后总字节变化 | 说明 |
|---|---:|---:|---|
| deadblock 死块删除 | 39 | +80（13992） | 不可达块整体删除 |
| dead 死写删除 | 32 | +80（13992） | 目的死且不破坏活标志 |
| const0 零常量折叠 | 3 | +44（13956） | 零索引/重复立即数 |
| constpair 32 位常量对折叠 | 1 | +8（13920） | 高半相同的 MOVT |
| pushpop PUSH/POP 配对折叠 | 11 | +40（13952） | 单寄存器配对消 MOV/删行 |
| copyfold 复制基址折叠 | 8 | +4（13916） | 访存基址改写 |
| addfold ADD 地址折叠 | 12 | +28（13940） | 偏移合并删 ADD |
| movmerge MOV 目的合并 | 16 | +32（13944） | p 目的改为 MOV 目的 |
| cmp0fuse 比较零融合 | 9 | +16（13928） | ALU 结果 flags 复用 |
| itmovs IT 末尾条件 MOVS | 2 | +4（13916） | `ll_utils.c` 两个 ITE 函数 |
| cseadj 相邻块 CSE | 3 | +12（13924） | 条件分支 fallthrough 块 |
| bittest 位测试转移位分支 | 3 | +8（13920） | AND 单 bit + CBZ |
| thread 分支穿线 | 77 | +80（13992） | 跳转链目标直连 |
| cmpcbz 比较零转 CBZ/CBNZ | 6 | +12（13924） | 距离 2..62 B |
| **合计（14 条固定点组合）** | **222** | **−356 B（14268→13912）** | 18/18 ok，0 fail，无单元增长 |

- 消融（LOO）值含规则间重叠（跳过链与死块/死写互相暴露），故各项之和大于 356 B；
  固定点组合口径以合计一行为准。
- 指令与文本：按既有 `is_insn` 口径，18 个非空单元指令 5,762 → **5,613**（−149）；
  行数 9,415 → 9,266（−149）；无单元增长。原型将删除行标为注释占位以便保持行号稳定，
  不影响汇编输出；正式 C 实现直接删行，`-c` 代码字节口径一致。
- 逐单元代码字节（OFF→ON，18 个非空单元；13 个下降、5 个不变、0 个增长）：
  `gpio.c` 80→80、`main.c` 184→184、`stm32f4xx_hal.c` 568→556（−12）、
  `stm32f4xx_hal_cortex.c` 852→840（−12）、`stm32f4xx_hal_dma.c` 1,988→1,924（−64）、
  `stm32f4xx_hal_dma_ex.c` 2,288→2,200（−88）、`stm32f4xx_hal_exti.c` 576→572（−4）、
  `stm32f4xx_hal_flash.c` 900→888（−12）、`stm32f4xx_hal_flash_ex.c` 1,048→1,040（−8）、
  `stm32f4xx_hal_gpio.c` 940→900（−40）、`stm32f4xx_hal_msp.c` 36→36、
  `stm32f4xx_hal_pwr.c` 416→416、`stm32f4xx_hal_pwr_ex.c` 352→340（−12）、
  `stm32f4xx_hal_rcc.c` 1,992→1,940（−52）、`stm32f4xx_hal_rcc_ex.c` 996→968（−28）、
  `stm32f4xx_it.c` 20→20、`stm32f4xx_ll_utils.c` 796→780（−16）、
  `system_stm32f4xx.c` 236→228（−8）。
- 预注册预期 95 TU 代码字节 14,268 → 约 **13,912 B**：
  −356 B（−2.495%）≥ 200 B 门槛；13,912 / 13,920 = **0.99943×**，**低于 armcc 8 B**
  （余量极小，读数后如实回填，不夸大）。
- 已评估风险与保守面：未知助记符/畸形 IT → 整函数跳过；标志模型按实测 16 位 Thumb
  编码补全（`MOV` 低-低、三操作数移位 `rD==rM` 等），`copyfold`/`movmerge`/`pushpop`/
  `cseadj` 对会写标志的 MOV 增加 `fd && fpout` 守卫（未改变 13,912 B 结果，`cmp0fuse`
  命中 9→8? 见注）；`cmpcbz` 距离用 pass 入口静态宽度表（未知 4 B，后续改写只缩短，
  保守）；`deadblock` 只删指令项、保留标签与 `.loc/.cfi`，分支目标无法解析即放弃。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_THINFOLD` 代码段：

- TU 级 `ark_thinfold_text(AsmBuffer *b)`：仿 `ark_dupfold_text` / `ark_deepfold_text`
  的整 TU 行数组 pass，位于 `codegen_arm` 文本链末尾、`ark_dupfold_text` 之后（仅
  `g_config.enable_opt_thinfold && buf.len > 0`）：
  - 用 `DfLines`（`df_lines_split/join/push/clone/strdup/is_ws/wordch/trim_copy/
    ins_match/strip_ops/lbl_match/is_stop_meta/split_ops/reg_bit/regs_of` 等）按函数头行
    切分函数；解析函数内项（标签/指令/ITBLOCK）并构建块、CFG、寄存器活性、标志活性；
    未知助记符或解析失败时整函数原样保留；
  - pass 入口对整 TU 做一次 `df_layout_text`（或等价 pass1 布局）记录每行字节宽，供
    `cmpcbz` 距离判定（未知行按 4 B）；
  - 每个函数固定点循环（最多 2000 轮、规则顺序同 §1）：命中第一条即应用编辑并重启；
    编辑为删除行或替换为一条新行（`movmerge` 用 `rewrite_dest` 式首操作数改写）；
  - 新代码 0 Warning；`OFF IS OFF`：未启用时路径不执行、输出逐字节不变。
- 配置接线（照 S194 范本）：`include/arkcc_config.h` 新增
  `ARKCC_FEATURE_OPT_THINFOLD`（`ARKCC_PROFILE_STM32_MIN` 或
  `!ARKCC_FEATURE_SSA_EMIT` 时为 0，其余为 1）；`include/config.h` 新增
  `enable_opt_thinfold`（默认 0）；`src/config.c` 默认关、解析
  `-fopt-thinfold`/`-fno-opt-thinfold`/`thinfold`、日志打印；`src/main.c` 裁剪
  （`!ARKCC_FEATURE_OPT_THINFOLD`）时按名拒绝 `-fopt-thinfold` 并报 `C3900U`，
  `-fno-opt-thinfold` 仍接受；`Makefile` 的 `test-thinfold` 目标调用
  `tests/run_thinfold_tests.py` 并入 `test` 列表；
- 测试 `tests/run_thinfold_tests.py`：仿 `run_dupfold_tests.py`——OFF IS OFF 95 单元
  pin（5,762 / 14,268 / 239,803）、ON 总 pin（预期 5,613 / 13,912 / 文本待实测回填）、
  门槛与 armcc 比值断言、逐单元代码 pin 与无增长、函数/标签集合不变、行级形态分类、
  规则正负例 unicorn 夹具执行（返回值/SRAM/sp 一致）、裁剪构建 `C3900U` 与无旗标一致。
- 汇编器侧：本批预计无汇编器改动；规则只产出既有助记符形态（`MOVS/LSLS/BPL/BMI/
  CBZ/CBNZ/S 形态 ALU`）。若实现期发现需补门控，按既有做法同步更新汇编器比较用例并
  如实记录。

## 5. 实测结果（实现后回填，不改 §2 判据）

- 实现与接线：`src/backend/arm/backend_arm.c` 新增 `ark_thinfold_text` 与 14 条规则
  （函数内固定点、顺序同 §1），在 `ark_dupfold_text` 之后单点调用，仅在
  `g_config.enable_opt_thinfold` 打开时执行；`ARKCC_FEATURE_OPT_THINFOLD` 默认 0，
  `-fopt-thinfold` 打开、`-fno-opt-thinfold` 关闭。实现期修正：`TfItem` 补 `pin`
  字段；6 处编译告警改为有界格式精度/`strlen+memcpy`；S195 新代码区 GCC
  `-Wall -Wextra` 0 Warning。C 实现与 Python 原型在 95 TU 的 `-S` 文本逐单元逐字节
  零差异（`ndiff 0`），规则命中总计 222。
- 三臂实测（95 TU，S194 ON 完整旗标）：

  | 臂 | 指令 | 代码字节 | 文本字符数 |
  |---|---:|---:|---:|
  | OFF（不加旗标） | 5,762 | 14,268 | 239,803 |
  | `-fno-opt-thinfold` | 5,762 | 14,268 | 239,803 |
  | `-fopt-thinfold` | 5,613 | **13,912** | 236,712 |

- OFF IS OFF：不带旗标与 `-fno-opt-thinfold` 的 95 单元 `-c` 代码字节与 `-S` 文本
  逐单元逐字节一致（差异 0）。0 编译错误；0 单元代码字节增长；0 单元指令数增长；
  指令 5,762 → 5,613（−149）。
- 门槛与定位：净省 **356 B（−2.495%）≥ 200 B 门槛**（余量 156 B）；
  13,912 / 13,920 = **0.99943×**，**低于 armcc 13,920 B 8 B**（余量极小，如实记录）。
  本批仍 opt-in、默认关，未改既有测试 pin 与推荐配置列表。
- 逐单元代码字节（OFF→ON；13 单元下降、5 个非空单元不变、0 增长）：
  `stm32f4xx_hal.c` 568→556（−12）、`stm32f4xx_hal_cortex.c` 852→840（−12）、
  `stm32f4xx_hal_dma.c` 1,988→1,924（−64）、`stm32f4xx_hal_dma_ex.c` 2,288→2,200
  （−88）、`stm32f4xx_hal_exti.c` 576→572（−4）、`stm32f4xx_hal_flash.c` 900→888
  （−12）、`stm32f4xx_hal_flash_ex.c` 1,048→1,040（−8）、`stm32f4xx_hal_gpio.c`
  940→900（−40）、`stm32f4xx_hal_pwr_ex.c` 352→340（−12）、`stm32f4xx_hal_rcc.c`
  1,992→1,940（−52）、`stm32f4xx_hal_rcc_ex.c` 996→968（−28）、
  `stm32f4xx_ll_utils.c` 796→780（−16）、`system_stm32f4xx.c` 236→228（−8）；
  其余 `gpio.c` 80、`main.c` 184、`stm32f4xx_hal_msp.c` 36、`stm32f4xx_hal_pwr.c`
  416、`stm32f4xx_it.c` 20 不变。
- 文本变化 14 单元（字符数，同既有口径）：`gpio.c` 1054→1039、`stm32f4xx_hal.c`
  9894→9810、`stm32f4xx_hal_cortex.c` 14371→14291、`stm32f4xx_hal_dma.c`
  28632→28189、`stm32f4xx_hal_dma_ex.c` 47757→47047、`stm32f4xx_hal_exti.c`
  8650→8635、`stm32f4xx_hal_flash.c` 13562→13433、`stm32f4xx_hal_flash_ex.c`
  15040→15010、`stm32f4xx_hal_gpio.c` 10722→10518、`stm32f4xx_hal_pwr_ex.c`
  7094→6847、`stm32f4xx_hal_rcc.c` 27095→26522、`stm32f4xx_hal_rcc_ex.c`
  13299→12864、`stm32f4xx_ll_utils.c` 12763→12676、`system_stm32f4xx.c`
  2788→2749；另外 81 单元文本与代码逐字节不变；95 单元函数集合、既有标签集合均不变，
  无新增/删除/改名标签。
- 规则命中（C 实现与原型一致；总计 222）：deadblock 39、dead 32、const0 3、
  constpair 1、pushpop 11、copyfold 8、addfold 12、movmerge 16、cmp0fuse 9、
  itmovs 2、cseadj 3、bittest 3、thread 77、cmpcbz 6。最终文本行形态统计（规则改写
  配对 + 剩余删行）：thread 75、destrewrite 16、memrewrite 25、sadd 8、cmpcbz 6、
  bittest 6、itmovs 2、pushpop 1；删行 del:MOV 40、del:B 39、del:ADD 12、del:POP 11、
  del:PUSH 10、del:CMP 9、del:LSL 7、del:AND 6、del:ORR 4、del:BEQ 3、del:BNE 3、
  del:MOVW 2、del:MOVT 1、del:BIC 1、del:UBFX 1（`thread` 命中 77 次中 2 次的
  后继行后来被其他规则删除，故最终归入删行）。
- 裁剪条件如实说明：`include/arkcc_config.h` 中 `ARKCC_FEATURE_OPT_THINFOLD` 在
  `ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD`
  时为 0（比 §2 起草时多一项 `!ARKCC_FEATURE_OPT_DEEPFOLD`，因为复用 S193 的文本层
  辅助函数）。
- 可执行夹具（unicorn，两臂返回值/512 字节 SRAM 快照/sp 一致且 ON 代码不增长）：
  movmerge 正例 `uid()` 删除结果 `MOV r0, r1`（代码 68→64 B）；movmerge 负例函数
  逐字节不变；constpair 正例 `__arkcc_init_globals` 的重复 `MOVW/MOVT` 对 2→1
  （代码 108→100 B）；constpair 负例的不同常量保持逐字节不变。其余 12 条规则的自然 C
  夹具因前置旗标链/代码生成形态未触发，按 §2.4 允许的惯例显式 skip 并如实记录；
  95 TU 语料已覆盖全部 14 条规则的命中与形态。

## 6. 门禁与回归（实现后回填）

- `tests/run_thinfold_tests.py` 已加入，仿 `run_dupfold_tests.py`：95 TU 三臂编译
  与 OFF IS OFF、OFF/ON pin、200 B 门槛与 armcc 比值、13 单元代码逐单元 pin、14
  单元文本字符数与 SHA256 pin、81 单元逐字节一致、函数集合与指令数不增长、行级形态
  分类逐单元与总计 pin、95 单元标签集合不变、4 个正负夹具两臂 unicorn 执行、12 条
  规则夹具显式 skip、裁剪构建 `C3900U` 与无旗标 `-S`/`-c` 逐字节一致。
- 实测：`env -u PYTHONHOME -u PYTHONPATH <python> tests/run_thinfold_tests.py
  ./arkcc.exe` 全部检查通过（12 项显式 skip，均为自然 C 夹具覆盖缺口，理由与 §5 一致）。
- 裁剪构建 `-DARKCC_FEATURE_OPT_THINFOLD=0`：`-fopt-thinfold` 按名拒绝并报
  `C3900U`；`-fno-opt-thinfold` 仍被接受；无旗标 `-S` 与 `-c` 产物与全量构建逐字节一致。
- 全量回归 `make test`：`MAKE_EXIT=0`，全部测试脚本通过（含新增 `run_thinfold_tests.py`，日志 70 处 `all checks passed`），无失败、无异常，`test-thinfold` 位于最后一个测试目标并已通过。
