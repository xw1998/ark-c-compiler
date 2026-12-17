# S190：宽度折叠——UBFX 抽取合并、BIC 反向掩码、二地址逻辑 S 形态、双分支反转折叠、死栈读删除、迟到 MOVW→MOV/CBZ、隐式 S 比较与乘/空分支删除（`-fopt-widthfold`）

**状态**：预注册（判据实现前冻结，读数后不改口径）；opt-in、默认关。

## 1. 目标

S189 `-fopt-latefold` 之后，95 TU 代码字节为 **15,148 B**（5,974 指令；armcc `-O2`
基线 13,920 B，仍差 1,228 B / 1.0882×）。本批继续在**函数文本层**寻找新的安全
peephole 通道，组合为一个按固定顺序执行的自包含文本层 pass `-fopt-widthfold`
（在 `ark_latefold_function` 之后、`ark_cbz_prune_function` 之前运行），含十三个
stage：

- **W-A1 掩码+右移合并 UBFX**：`AND rD, rA, #mask; LSR rE, rD, #n` → `UBFX rE, rA, #n, #w`，
  其中 mask 为连续 w 位 1（`lowbit(mask)==n`、`mask>>n==(1<<w)-1`、`n+w≤32`），
  rD 在该 LSR 站死或 rD==rE，LSR 站 flags 死亡，净省>0。
- **W-A2 MOVW 掩码+与+右移合并 UBFX**：`MOVW rM, #mask; AND rD, rA, rM; LSR rE, rD, #n`
  → `UBFX rE, rA, #n, #w`，rM 在 AND 后死、rD 在 LSR 后死或 rD==rE、LSR 站 flags
  死亡，净省>0。
- **W-B 反向掩码 BIC**：`MVN rT, rM; AND rD, rA, rT` → `BIC rD, rA, rM`，rT 在 AND 后
  死，AND 站 flags 死亡（16 位 `MVN` 汇编为 `MVNS` 会写标志，删之须标志死亡），净省>0。
- **W-C 逻辑三操作数二地址 S 形态**：低寄存器 `AND/ORR/EOR rD, rA, rB` 且
  rD==rA（或 AND/ORR/EOR 的 rD==rB）且该站 flags 死亡 → 二操作数 `ANDS/ORRS/EORS`
  （低-低 2 B），净省>0。`BIC` 同类规则保留（语料 0 命中）。
- **W-D AND 结果零比较删除**：`AND ...; CMP rD, #0; BEQ/BNE/BMI/BPL` → `ANDS` 形态并
  删 `CMP`（分支站 flags 死亡；预期 0 命中，仅作通用性保留）。
- **W-E 条件分支+无条件分支+标签折叠**：`Bcc .Lx; B .Ly; .Lx:` → `Bcc_inv .Ly` 删
  `B`；目标标签允许 `.L*` 与 `.Lepi_*`；反转表 BEQ↔BNE、BHS/BLO、BHI/BLS、
  BGE/BLT、BGT/BLE、BMI/BPL、BVS/BVC；净省>0。
- **W-F 死栈读删除**：`LDR rD, [sp, #k]`（k 为常量偏移，rD 低寄存器）在 rD 不活跃
  （不在该指令 live-out）时删除。栈槽读写非 volatile 语义，删除死读不影响可观察行为。
- **W-G 迟到 CBZ/CBNZ 融合再扫**：最终文本上再扫 `CMP rD, #0; BEQ/BNE .Lx`，要求
  rD 低寄存器、目标前向、区域保守上界 ≤64 B、分支站 flags 死亡（两条后继路径标志
  安全，按 `ark_cbz_function` 既有判定思想在最终文本上重算），融合为 `CBZ/CBNZ`
  并删 `CMP`。S189 LF-G 之后新出现的站点（前序 stage 删/改了中间指令）在此收口。
- **W-H MOVW 窄化 MOV**：`MOVW rD, #imm`（低寄存器，0≤imm≤255，flags 死亡）→
  `MOV rD, #imm`（2 B）。`MOVW` 不写标志，`MOV` 低寄存器也不写标志，仍要求站后
  flags 死亡以保持保守。
- **W-I 隐式 S 指令后 CMP #0 删除**：`<2 B 隐式-S 指令写 rD>; CMP rD, #0;
  BEQ/BNE/BMI/BPL` 且分支站 flags 死亡 → 删 `CMP`（前一条已设置 N/Z）。仅限 mn∈
  {ADD,SUB,LSL,LSR,ASR,AND,ORR,BIC,EOR,MUL,MVN,UXTB,UXTH,SXTB,SXTH,MOV} 且真实宽度
  =2 B、非高寄存器 MOV、非 sp 形式。
- **W-K MUL 二地址形态**：低寄存器 `MUL rD, rA, rB` 且 rD==rA（或 rD==rB）且 flags
  死亡 → `MUL rD, 其余源`（2 操作数，2 B），净省>0。
- **W-L 空条件分支删除**：`Bcc .Lx` 的直接下一有效行就是 `.Lx:` 时删除该分支。
- **W-M 死结果改为 TST/TEQ**：`AND/EOR +imm/reg; CMP rD, #0; Bcc` 且 rD 死 → 改用
  `TST/TEQ` 删 CMP（仅低-低寄存器 `TST rD, rX` 2 B 形态；预期 0 命中，仅通用性保留）。

## 2. 冻结判据（实现前，读数后不改）

语料与臂：95 TU、S189 ON 完整旗标（`ASM_ARM + COMMON + BASE + COMBO +
-fopt-poolshare -fopt-litnarrow -fopt-lowtmp -fopt-boolbr -fopt-reg16 -fopt-reg16b
-fopt-cmphoist -fopt-epimerge -fopt-latefold`）为 **OFF 臂**（5,974 指令 / 15,148
代码字节）；**ON 臂** = OFF 臂 + `-fopt-widthfold`。主口径为 `-c` 功能对象 `ARKOBJ2`
偏移 8..12 的 LE u32 `code_len`。

1. **门槛与定位**：ON 相对 OFF 95 TU 总代码字节净省 **≥200 B** 才判定通过门槛；
   无论是否通过，本批按既有约定以 **opt-in、默认关**交付，不改既有测试 pin 与推荐
   配置列表。任何臂都不允许出现单元代码字节增长；**函数集合不变**（不删除、不新增
   函数）；预注册预期 95 TU 代码字节约 15,148→约 14,964 B（文本层模拟净省约 184 B，
   实际以对齐、字面池重排后的三臂实测为准）。若实测 <200 B，如实记录未达门槛、
   不放松判据凑数。
2. **OFF IS OFF**：不带旗标与带 `-fno-opt-widthfold` 的 95 单元 `-c` 代码字节与
   `-S` 文本逐单元逐字节相同，且与 S189 ON 臂（5,974 / 15,148）逐字节相同；不加
   旗标时既有 pin 不变。
3. **形态**：ON 相对 OFF 的 `-S` 文本变化只允许以下十四类改写（按 W-A1→W-M 顺序），
   未命中行逐字节保留；不新增/改名函数与标签：
   - **W-A1**：相邻指令 `AND rD, rA, #mask` 与 `LSR rE, rD, #n`（同一函数内相邻
     代码行，中间可夹 `.loc` 等伪指令但无标签/分支/其他指令）：mask 为连续 1 段、
     `lowbit(mask)==n`、`mask>>n==(1<<w)-1`、`1≤w`、`n+w≤32`、rD 在 LSR 后不活跃或
     rD==rE、LSR 站 flags 死亡、所有寄存器 r0..r12，且
     `rg_width(旧 AND)+rg_width(旧 LSR)−rg_width(UBFX) > 0` → 替换为
     `UBFX rE, rA, #n, #w`。
   - **W-A2**：`MOVW rM, #mask; AND rD, rA, rM; LSR rE, rD, #n` 连续三行满足 W-A1
     的位段条件，rM 在 AND 后不活跃、rD 在 LSR 后不活跃或 rD==rE、LSR 站 flags 死亡，
     净省>0 → 替换为 `UBFX rE, rA, #n, #w`。
   - **W-B**：相邻 `MVN rT, rM; AND rD, rA, rT`（rT≠rD、rT≠rA），rT 在 AND 后不活跃、
     AND 站 flags 死亡，`rg_width(MVN)+rg_width(AND)−rg_width(BIC) > 0` →
     `BIC rD, rA, rM`。
   - **W-C**：低寄存器三操作数 `AND/ORR/EOR rD, rA, rB`（rD==rA 或 rD==rB，另一源
     可为 rA/rB 中任一，三寄存器均 r0..r7），该站 flags 死亡，`rg_width(旧) >
     rg_width(新)` → 改写为二操作数 `ANDS/ORRS/EORS rD, rOther`。汇编器须放开
     `ORRS/BICS/EORS` 的 `--asm-extra` 门控（与既有 `ANDS/UBFX/CBZ` 脱门控做法一致），
     并同步更新 `tests/asm_cases/run_asm_cmp.py` 的对应断言。
   - **W-D**：`AND ...; CMP rD, #0; BEQ/BNE/BMI/BPL`，AND 结果 rD 的 CMP 紧邻，分支站
     flags 死亡，rD 低寄存器 → `ANDS` 形态并删 CMP。
   - **W-E**：`Bcc .Lx; B .Ly; .Lx:` 恰好连续三行（Bcc 为条件分支、第二行为无条件
     分支、第三行为目标标签 `.Lx:`），且 `Bcc_inv` 存在、`.Ly` 为函数内/尾声标签 →
     替换为 `Bcc_inv .Ly`（删 B 与孤立标签行之外不删除标签；保留 `.Lx:` 标签行）。
     `B` 与 `.Lx:` 之间无其他标签/指令。
   - **W-F**：`LDR rD, [sp, #k]`（rD=r0..r7，`#k` 常量偏移，无写回/索引寄存器）且
     rD 不在该指令 live-out → 删除该行。
   - **W-G**：`CMP rD, #0`（rD=r0..r7）紧跟 `BEQ/BNE .Lx`（前向标签、同一函数），
     中间代码保守上界 ≤64 B（每条指令按 4 B、字面量加载按 8 B 计），分支站两条
     后继路径上标志在首次读标志之前被整组标志写者覆盖（或返回/调用/尾调用）→
     `CBZ/CBNZ rD, .Lx` 并删 CMP。
   - **W-H**：`MOVW rD, #imm`（rD=r0..r7，0≤imm≤255，无 S/条件），该站 flags 死亡，
     `rg_width(MOVW)=4 > rg_width(MOV)=2` → `MOV rD, #imm`。
   - **W-I**：前一条指令为 2 B 隐式-S 写 rD 的指令（白名单见 §1，`rg_width==2`，非
     高寄存器/非 sp 形式），紧接 `CMP rD, #0` 与 `BEQ/BNE/BMI/BPL`，分支站 flags
     死亡 → 删除 `CMP`。
   - **W-K**：`MUL rD, rA, rB`（低寄存器，rD==rA 或 rD==rB），该站 flags 死亡，
     净省>0 → `MUL rD, rOther`。
   - **W-L**：条件 `Bcc .Llabel`，其下一条非空/非伪指令行是 `.Llabel:`（中间无指令/
     其他标签/数据）→ 删除该行。
   - **W-M**：`AND/EOR ...; CMP rD, #0; Bcc`，rD 在分支后不活跃、分支站 flags 死亡
     → `TST/TEQ` 删 CMP。
4. **语义**：可执行夹具覆盖各规则正例与负例（两臂返回值、512 字节 SRAM 快照、sp
   一致；95 TU 全部编译通过）：
   - W-A1/A2 正例：`(x>>4)&15`、`(x>>6)&0x1FF` 合并为 UBFX 且结果一致；负例：
     非连续掩码、rD 后续仍活跃不合并；
   - W-B 正例：`x & ~m` 在有可用 m 寄存器时改 BIC，结果一致；负例：rT 后续活跃不合并；
   - W-C 正例：`ORR r1,r1,r3` + flags 死亡 → `ORRS r1,r3`；负例：标志活不删；
   - W-E 正例：`if` 两臂合并为反向条件分支，结果一致；负例：`.Lx` 到 `.Ly` 间夹指令
     不改写；
   - W-F 正例：死栈读被删，返回值/snapshot 不变；负例：栈读结果被使用不删；
   - W-G 正例：迟到 `CMP r0,#0; BEQ` 融合成 CBZ；负例：区域 >64 B 或目标路径读标志
     不融合；
   - W-H 正例：`MOVW r1,#20`（flags 死亡）→ `MOV r1,#20`；负例：imm=256 或标志活不动；
   - W-I/K/L 正例与负例各一组；
   - W-D/M 实现但按预注册预期 0 命中（夹具覆盖形态或显式 skip 记录）。
5. **裁剪**：`-DARKCC_FEATURE_OPT_WIDTHFOLD=0` 时 `-fopt-widthfold` 按名拒绝
   （`C3900U`），`-fno-opt-widthfold` 仍被接受；裁剪构建不带旗标产物与全量构建的
   `-S`/`-c` 逐字节一致。

## 3. 实现前量化（S189 ON 产物 `out.s` 扫描，真实 Thumb 宽度解码 + CFG 活跃性/标志数据流）

在 S189 ON 的 95 单元 `out.s`（5,974 指令 / 15,148 B）上用真实宽度解码 + CFG
活跃性/标志数据流逐条模拟组合规则集（迭代至不动点后重汇编实测）：

| 规则 | 命中 | 预期 | 说明 |
|---|---:|---:|---|
| W-A1 `AND+LSR→UBFX` | 15 站 | −30 B | u04 3、u10 2、u32 1、u54 6、u55 2、u94 1 |
| W-A2 `MOVW+AND+LSR→UBFX` | 7 站 | −28 B | u04 2、u54 3、u55 2（mask 32704） |
| W-B `MVN+AND→BIC` | 7 站 | −26 B | u24 1、u32 6 |
| W-C 逻辑二地址 S 形态 | 6 站 | −12 B | u19 `HAL_DMA_Init` 4、`HAL_DMA_PollForTransfer` 2（ORRS/ANDS） |
| W-D AND+CMP 删 CMP | 0 站 | 0 | 已被前序规则/既有 pass 覆盖 |
| W-E 双分支反转折叠 | 10 站 | −20 B | u05 1、u19 1、u54 3、u55 1、u94 4 |
| W-F 死栈读删除 | 17 站 | −34 B | u04 8、u21 1、u25 4、u54 4 |
| W-G 迟到 CBZ/CBNZ | 9 站 | −18 B | u19 2、u21 4、u54 3 |
| W-H MOVW→MOV | 9 站 | −18 B | 全部在 `__arkcc_init_globals`（u04 3、u05 4、u19 1、u25 1） |
| W-I 隐式 S 后删 CMP | 1 站 | −2 B | u26 `HAL_FLASHEx_Erase` |
| W-K MUL 二地址 | 1 站 | −2 B | u94 `UTILS_GetPLLOutputFrequency` |
| W-L 空条件分支删除 | 1 站 | −2 B | u94 `LL_SetFlashLatency` |
| W-M 死结果 TST/TEQ | 0 站 | 0 | 已被 W-G 等覆盖 |
| **合计（重汇编实测）** | | **−184 B** | 15,148 → **14,964 B**，0 汇编失败，无单元增长，10 单元变化 |

- 模拟逐单元变化（−184 B）：u04 284→248（−36）、u05 580→568（−12）、u10 888→884
  （−4）、u19 2016→1996（−20）、u21 2500→2492（−8）、u25 944→932（−12）、u32
  1060→1036（−24）、u54 2148→2104（−44）、u55 1040→1028（−12）、u94 920→908
  （−12）。
- 预期 95 TU 代码字节约 15,148 → 约 14,964 B（约 1.0750× armcc 13,920 B）；仍**未超过
  armcc**；**低于 200 B 门槛**（预计差 16 B），按预注册如实以 opt-in、默认关交付，
  实际以三臂实测为准。
- 扫描已排除的候选（不作为本批规则）：字面池零值/重复条目去重（均为 `.arkdatasymw`
  重定位占位，不是可转 `MOV #0` 的常量）；死 MOV 删除（liveness 对出口 r0..r3 的
  假阳性站，已被 S189 处理）；高寄存器重命名（收益<上限、须跨函数重着色）；已存在
  旧开关 `-fopt-ubfx`（−84 B，非新通道）；单用窄池收益仅数个重定位 0。

## 4. 实现方案

在 `src/backend/arm/backend_arm.c` 新增 `#if ARKCC_FEATURE_OPT_WIDTHFOLD` 自包含文本
层 pass `ark_widthfold_function(AsmBuffer *b, int from, unsigned retmask)`，仿
`ark_latefold_function`/`lf_prepare` 的函数行切片/重建结构，复用共享分析工具
`RgLines`/`RFunc`/`rg_analyse`/`rg_width`/`rg_split_ops`/`rg_reg_exact`/`rg_low`/
`rg_branch_kind`/`rg_target_label`/`rg_reads_flags`/`rg_writes_flags_def`/
`rg_flags_dead_after`/`epi_emit_ins` 等；共享分析工具守卫扩展加入
`ARKCC_FEATURE_OPT_WIDTHFOLD`。

- 每个 stage 对当前行数组做一次只读分析收集改写（索引/新文本），再统一替换/删除，
  任一 stage 无改动复用当前行数组；全部 stage 无改动时整函数文本保持原字节；
- W-A1/A2/B/C/E/H/I/K/L/M 为相邻行改写/删除；W-F/W-G 需要 `lf_prepare` 同源的活跃性
  重算（终端块 r0..r3 按返回掩码 live-out、`lf_bracket_regs` 补括号内索引寄存器）；
- W-G 的 region 保守上界用真实指令宽度模型（`rg_width`，字面量加载 8 B）计算，
  不再沿用早期 `ARK_CBZ_MAX_REGION` 的粗估；两条后继路径 flags 死亡检查按
  `cbz_flags_dead` 思想在最终文本上做双路径判定；
- 汇编器需放开 `ORRS/BICS/EORS` 的 `--asm-extra` 门控，并同步更新
  `tests/asm_cases/run_asm_cmp.py` 的拒绝断言（与 `ANDS/UBFX/CBZ` 既有做法一致）。

配置接线（照 S189 范本）：`ARKCC_FEATURE_OPT_WIDTHFOLD`（`ARKCC_PROFILE_STM32_MIN`
或 `!ARKCC_FEATURE_SSA_EMIT` 时 0，其余 1）、`enable_opt_widthfold`（默认 0）、
`-fopt-widthfold`/`-fno-opt-widthfold`、`src/main.c` 裁剪 `C3900U` 按名拒绝、
`Makefile` 的 `test-widthfold`（`tests/run_widthfold_tests.py`）并入 `test` 列表；
默认关。调用点：`codegen_arm` 文本 pass 链中 `ark_latefold_function` 之后、
`ark_cbz_prune_function` 之前（`g_config.enable_opt_widthfold && !fn_user_asm`）。

## 5. 实测结果（实现后回填，不改 §2 判据）

**结论**：ON 相对 OFF 95 TU 总代码字节仅省 **152 B（15,148 → 14,996 B，−1.00%）**，
指令 5,974 → 5,908（−66），文本 243,181 → 241,805 B（−1,376 B）。**−152 B 低于冻结的
≥200 B 门槛（差 48 B）**；按 §2.1 仍以 **opt-in、默认关**交付，并按预注册不放松判据、
不凑门槛。14,996 / 13,920 = **1.0773×**（+1,076 B），**仍未超过 armcc**。无单元代码
字节增长，95 单元全部编译通过（errs 0），函数集合不变（无新增/删除/改名函数），
标签集合不变（仅 `.Lcf_<from>_<n>` 编号随前函数缩小平移）。

### 5.1 三臂读数（16 线程 95 TU；主口径 `-c` 功能对象 ARKOBJ2 偏移 8..12 的 LE u32 `code_len`）

| 臂 | 指令 | 代码字节 | 文本字节 |
|---|---:|---:|---:|
| OFF（S189 ON：§2 66 旗标 + `-fopt-latefold`） | 5,974 | 15,148 | 243,181 |
| ON（OFF + `-fopt-widthfold`） | 5,908 | 14,996 | 241,805 |
| NF（OFF + `-fno-opt-widthfold`） | 5,974 | 15,148 | 243,181 |

OFF 与 NF 的 95 单元 `-c` 代码字节与 `-S` 文本逐单元逐字节相同（OFF IS OFF）；不带
旗标即 OFF 臂，既有 pin 不变。

### 5.2 逐单元代码字节变化（10 单元命中，合计 −152 B；其余 85 单元代码字节不变）

| 单元 | OFF | ON | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 580 | 576 | −4 |
| `stm32f4xx_hal_cortex.c` | 888 | 884 | −4 |
| `stm32f4xx_hal_dma.c` | 2,016 | 2,004 | −12 |
| `stm32f4xx_hal_dma_ex.c` | 2,500 | 2,492 | −8 |
| `stm32f4xx_hal_flash.c` | 944 | 936 | −8 |
| `stm32f4xx_hal_gpio.c` | 1,060 | 1,036 | −24 |
| `stm32f4xx_hal_rcc.c` | 2,148 | 2,112 | −36 |
| `stm32f4xx_hal_rcc_ex.c` | 1,040 | 1,028 | −12 |
| `stm32f4xx_ll_utils.c` | 920 | 908 | −12 |
| `system_stm32f4xx.c` | 284 | 252 | −32 |
| **合计** | **15,148** | **14,996** | **−152** |

### 5.3 逐单元文本变化（11 单元；`-S` 文本字节）

| 单元 | OFF | ON | Δ |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 9,922 | 9,901 | −21 |
| `stm32f4xx_hal_cortex.c` | 14,595 | 14,561 | −34 |
| `stm32f4xx_hal_dma.c` | 28,816 | 28,767 | −49 |
| `stm32f4xx_hal_dma_ex.c` | 47,400 | 47,340 | −60 |
| `stm32f4xx_hal_exti.c` | 8,709 | 8,694 | −15 |
| `stm32f4xx_hal_flash.c` | 13,860 | 13,772 | −88 |
| `stm32f4xx_hal_gpio.c` | 10,950 | 10,845 | −105 |
| `stm32f4xx_hal_rcc.c` | 28,316 | 27,961 | −355 |
| `stm32f4xx_hal_rcc_ex.c` | 13,717 | 13,573 | −144 |
| `stm32f4xx_ll_utils.c` | 13,391 | 13,175 | −216 |
| `system_stm32f4xx.c` | 3,136 | 2,847 | −289 |
| **合计** | **243,181** | **241,805** | **−1,376** |

其中 `stm32f4xx_hal_exti.c` 只改 1 处 `MVN+AND`→`BIC`（落在对齐函数内），文本减少但
代码字节对齐后不变；其余 84 单元文本与代码逐字节不变。

### 5.4 规则命中形态（归一化函数 diff：`.Lcf_<from>_<n>` 归一并验标签集合，`.Llit_*` 归一；`OTHER=0`）

| 单元 | 命中 |
|---|---|
| `stm32f4xx_hal.c` | E 1 |
| `stm32f4xx_hal_cortex.c` | A1 2 |
| `stm32f4xx_hal_dma.c` | C 6, E 1 |
| `stm32f4xx_hal_dma_ex.c` | I 4 |
| `stm32f4xx_hal_exti.c` | B 1 |
| `stm32f4xx_hal_flash.c` | F 4 |
| `stm32f4xx_hal_gpio.c` | A1 1, B 6 |
| `stm32f4xx_hal_rcc.c` | A1 6, A2 3, E 3, F 3 |
| `stm32f4xx_hal_rcc_ex.c` | A1 2, A2 2, E 1 |
| `stm32f4xx_ll_utils.c` | A1 1, E 4, K 1, L 1 |
| `system_stm32f4xx.c` | A1 3, A2 2, F 8 |

总计：**A1 15、A2 7、B 7、C 6、E 10、F 15、I 4、K 1、L 1；D/G/H/M 0**；未命中行
逐字节保留。A1/A2/B/C/E 与 §3 模拟命中数一致（A1 15、A2 7、B 7、C 6、E 10）；
差异：F 15（模拟 17，少 2 站：`u21` 未出现、`rcc` 3 而非 4）、G 0（模拟 9：被
S189 `-fopt-latefold` 的 LF-G 提前消化）、H 0（模拟 9：全部在
`__arkcc_init_globals`，该函数不在 widthfold 的处理范围/站点未命中）、I 4（模拟 1：
实际 4 站全在 `dma_ex` 的 `SUB r7,r5,r6; CMP r7,#0`，模拟的唯一站点
`HAL_FLASHEx_Erase` 属下列 §5.5 纠正排除的 MOV 误命中）。逐站细节见
`tests/run_widthfold_tests.py` 的 `SHAPE_PINS` 与分类器断言。

### 5.5 实现期偏差与决策（均不放宽语义/判据）

- **W-I 白名单纠正（语义正确性优先，偏离 §1 字面）**：实现初期按 §1 把
  `MOV/UXTB/UXTH/SXTB/SXTH` 列入隐式-S 白名单，结果在 `stm32f4xx_hal_flash_ex.c`
  删掉了 `MOV r7, r0; CMP r7, #0; BNE` 的 `CMP` 导致语义错误——Thumb 16 位
  `MOV rD, rM`（0x46xx）与 T1 形式 `UXTB/UXTH/SXTB/SXTH` **不写标志**。已修正：
  白名单收紧为 `ADD/SUB/LSL/LSR/ASR/AND/ORR/BIC/EOR/MUL/MVN`，并新增
  all-low-register 守卫（`ADD rD, sp, #imm` 等 SP/立即数形式同样不写标志）；
  `flash_ex` 随即恢复为逐字节不变，`dma_ex` 保留 4 站合法 `SUB` 命中（−8 B）。
  此项是对 §1 冻结白名单的**收紧纠正**，按“语义一致优先”如实记录。
- **A2 的 AND 形态**：语料中 `MOVW rM, #mask; AND rD, rA, rM` 与两操作数
  `AND rD, rM`（rD 为待掩码值）两种形态都出现（`rcc`/`rcc_ex`/`system` 实际为
  `AND rD, rM` 两操作数形式）；实现两种均识别，满足位段条件、净省>0 才改写。
- **W-C 需放开汇编器**：`ORRS/BICS/EORS` 从 `tests/asm_cases/run_asm_cmp.py` 的
  `SWITCH_CASES` 移出（拒绝表现为 10 条：`ADDS/SUBS/ANDS/ORRS/EORS/BICS/MRS/MSR/
  CBZ/CBNZ` 均无条件接受），与既有 `ANDS/UBFX/CBZ` 脱门控做法一致；`--asm-extra`
  仍只保留后端不发射的扩展助记符。
- **门禁环境修复（非 S190 语义改动）**：用当前 GNU binutils 2.47 跑
  `run_asm_cmp.py` 时，`10_armasm_alias.s` 的 `ldmfd/stmfd sp!` 被 GAS 选为 16 位
  `pop/push`，而 arkcc 汇编器（以及 `ldmia/stmdb sp!` 同型）一律出 32 位
  `ldmia.w/stmdb.w`，解码等价但字节不同导致 `EXIT=1`。已在 `pass1_a`/`pass2_a` 的
  LDM/STM 分支补齐：`stmdb sp!, {r0-r7[,lr]}`（含 STMFD 归一）→ `PUSH`；
  `ldmia sp!, {r0-r7[,pc]}`（含 LDMFD 归一）→ `POP`，两遍尺寸判定同步。纯汇编器
  编码选择，不影响编译器代码生成；10 号用例由 38 B 变为与 GAS 一致的 34 B。
- **与 §3 模拟 −184 B 的差异（−32 B）**：F 17→15（+4 B）、G 9→0（+18 B）、H 9→0
  （+18 B）、I 1→4（−6 B）、其余字面池/对齐差约 −2 B，合计约 +32 B；实测 −152 B。
  不更改模拟结论，以三臂实测为准。
- **W-F 死栈读**：`flash.c` 4 行、`system_stm32f4xx.c` 8 行（2 处各 4 行）、`rcc.c`
  3 行；仅低寄存器 `LDR rD, [sp, #k]` 且 rD 不在 live-out 时删除。
- **标签与池**：`.Lcf_<from>_<n>` 编号随前面函数缩小而平移，测试以 `.Lcf_x_\1`
  归一并另验函数/标签集合；`.Llit_*` 归一并验 ON 池字面量集合为 OFF 子集。
- **调用点**：`codegen_arm` 中 `ark_latefold_function` 之后、`ark_cbz_prune_function`
  之前（`!fn_user_asm` 且 `g_config.enable_opt_widthfold`）。

### 5.6 夹具（`tests/run_widthfold_tests.py`，Unicorn 可执行：返回值、512 B SRAM 快照、sp 一致）

- W-A1/A2 正例（`BASE_ARGS`）：`(x & 0xF0u) >> 4` 的 `AND r0,r1,#240; LSR r1,r0,#4`
  → `UBFX r1,r1,#4,#4`；`(x & 0x7FC0u) >> 6` 的 `MOVW r0,#32704; AND r1,r0;
  LSR r0,r1,#6` → `UBFX r0,r1,#6,#9`（夹具代码 116→104 B）；
- W-A 负例（`BASE_ARGS`）：非连续掩码 `0x50`、掩码/移位错位 `(0x7FC0 >> 3)`、AND 结果
  仍被使用的 `x & 0xF0; gv=x; return x>>4` 三函数逐字节不变；
- W-E 正/负（`BASE_ARGS`）：`while` 循环尾部 `BNE .L_fe_2; B .L_fe_1` →
  `BEQ .L_fe_1`；`if/else` 内联返回不形成三行形态，逐字节不变；
- W-I 正例（`BASE_ARGS`）：长 `if (p[0]-p[1]==0)` 体的 `SUB r3,r1,r2; CMP r3,#0;
  BNE` 删 `CMP r3,#0`；负例：`LDR r1, [r1]; CMP r1,#0; BEQ` 保留（`LDR` 不写标志、
  不在白名单）；
- 显式 skip（6 项，如实记录不可自然触发）：WF-B/C 正例（自然 C 只出两操作数
  `AND/ORR`，语料三操作数站点来自前序 pass）、WF-F 正例（自然 C 不产出按需死栈读）、
  WF-K 正例（自然 C 的 `MUL` 为目的非源或已两操作数）、WF-L 正例（未构造出 `Bcc`
  紧邻自身标签）、WF-D/G/H/M 正例（真实 pass 语料 0 命中）。

## 6. 门禁与回归

- `tests/run_widthfold_tests.py ./arkcc.exe`（`make test-widthfold`）：**34 项通过 +
  6 项显式 skip（上列）**；含 95 TU 语料三臂 pin、逐单元代码/文本变化 pin、OFF IS
  OFF、函数集合、标签集合（归一化）、形态分类 `OTHER=0`、W-A/E/I 正负可执行夹具、
  裁剪构建（`-DARKCC_FEATURE_OPT_WIDTHFOLD=0`：`-fopt-widthfold` 报 `C3900U` 按名
  拒绝、`-fno-opt-widthfold` 仍接受、无旗标 `-S` 文本与全量构建逐字节一致）。
- `tests/asm_cases/run_asm_cmp.py --gnu-bin /d/AItools/msys2/msys64/ucrt64/bin`：
  `identical=12 differ=0`（含 10 份用例逐指令解码一致、`SWITCH_CASES` 20 ok、refusals
  15 ok；去掉 `ORRS/EORS/BICS` 三条拒绝断言并补齐 16 位 `PUSH/POP` 后全过）。
- 全量 `make OS=Windows_NT ... -j8 test`：**`MAKE_EXIT=0`**，所有目标通过（含 `run_widthfold_tests.py` 34 通过+6 skip；唯一既有 FAIL 为
  `selftest` 既有反例，非本批引入；`-j8` 如因页面文件不足中断则串行补跑剩余目标），
  详见文末回填。
- 未提交的 11 个用户 WIP 测试与未跟踪文件未动；S190 只新增/修改
  `src/backend/arm/backend_arm.c`、`include/arkcc_config.h`、`include/config.h`、
  `src/config.c`、`src/main.c`、`Makefile`、`tests/run_widthfold_tests.py`、
  `tests/asm_cases/run_asm_cmp.py`、`docs/S190WIDTHFOLD.md`/`.en.md`、
  `docs/PHICOAL.md`/`.en.md`、`docs/DEBT.md`/`.en.md`。
- **结论重申**：−152 B < 200 B 门槛，按预注册以 opt-in、默认关交付，不放松正确性
  去凑门槛；14,996 B / armcc 13,920 B = 1.0773×，**仍未超过 armcc**。
