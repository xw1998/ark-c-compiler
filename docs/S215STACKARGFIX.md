# S215：修复 -O1/-O2 栈参数装载覆盖入参与 deepfold 删槽偏移失效的误编译

[English](S215STACKARGFIX.en.md) | 中文

**状态**：本批是**缺陷修复批**（2026-12-26，HEAD `b5e6dd6` + 当前工作区未提交
WIP 的构建；HEAD 单独不能编译，因 `src/compiler.c` 使用了只在 WIP
`include/compiler.h` 里的 `opts->preinclude` 字段）。§3 的冻结判据在**改动
任何源码之前**写死并先单独提交、推送；§5/§6 在实现与局部验证后回填。
本批只修 `src/backend/arm/backend_arm.c` 两处已二分到函数/行号的根因，另在
`tests/run_o2preset_tests.py` 增加对应执行夹具；不跑全量 `make test`（须另
行请示）。

---

## 0. 口径（测量前写死）

1. **复现夹具**：`stk2.c`（来自 `docs/S214CANDIDATEB.md` §2.8，正确值 **61**）：

   ```c
   void __arkcc_init_globals(void) {}
   int Reset_Handler(void) { __arkcc_init_globals(); return main(); }
   int g(int a, int b, int c, int d) { return a + b + c + d; }
   int f3(int a, int b, int c, int d, int e) {
       int v1 = a * 3, v2 = b * 5, v3 = c * 7;
       int t1 = g(v1, v2, v1, v2);
       int t2 = g(v1, v2, v1, v2);
       return t1 + t2 + e;
   }
   int main(void) { return f3(1, 2, 3, 4, 9) & 0x7f; }
   ```

   正确性推导：`v1=3`、`v2=10`、`v3=21`；`t1 = t2 = g(3,10,3,10) = 26`；
   `26+26+9 = 61`（`& 0x7f` 后仍 61）。结果由 `tests/arm_exec/run_arm_exec.py`
   的 `run_image` 取返回值，编译命令：
   `arkcc.exe stk2.c -target arm -mcpu Cortex-M4 --vector-table -o X.bin <臂>`。
2. **旗标链**：**ALL80 链** = `['-O2']` + 80 个显式 `-fopt-*`（77 个预设旗标 +
   `inline1`/`deadload`/`reload`）。单旗标关闭 = ALL80 链末尾追加一个
   `-fno-opt-<pass>`。**不能**用 `-O2 -fno-opt-<pass>` 做归因：显式 `-fno-opt-*`
   会使驱动进入手动模式（`config_has_explicit_opt_flag()=1`，`opt_level` 归零，
   `-O2` 预设不展开），读数不可归因。
3. **编译器**：工作区构建的 `arkcc.exe`（源码未改）。§2.4 的 RMIR 读数是
   **仓库外**的插桩副本（只加打印）编译的诊断程序上取得，仓库 `src/` 未动。
4. **语料 pin 口径**：与 `docs/S213O2PRESET.md` §0 相同的 95 TU
   （`examples/ark_test/Core/Src` + `Drivers/STM32F4xx_HAL_Driver/Src`），
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data`，主口径为 `-c` 功能对象
   `ARKOBJ2` 偏移 8..12 的 LE u32 `code_len` 求和；文本口径为 `-S` 文本字节。
5. **边界**：§2 的所有读数只对这个夹具、这组旗标链与当前 codegen 成立，不外推。

---

## 1. 目标（用户指示）

> 「先单独立项修这个 -O1/-O2 栈参数覆盖入参的误编译，把根因二分到具体 pass，先写冻结判据文档再动源码」。

拆成三步：① 只读把根因二分到具体 pass / 函数 / 行（§2）；② 先冻结判据并
单独提交推送（§3–§4，先于任何源码改动）；③ 改源码、局部验证、回填（§5–§6）。

---

## 2. 只读根因二分

### 2.1 臂矩阵（复现读数，写判据前复核）

| 臂 | 返回值 | 判定 |
|---|---:|---|
| `-O0` | 61 | 正确 |
| `-O1` | 52 | **错** |
| `-O2` | 73 | **错** |
| `-O3` | 73 | **错** |
| `-O2 --pipeline=lite` | 61 | 正确（值形式/RMIR 发射不走） |
| `-O1 -fno-opt-all -fopt-vreg -fopt-vstack` | 61 | 正确 |
| `-O1 -fno-opt-all -fopt-vreg -fopt-vstack -fopt-deepfold` | 55 | **错** |
| 同上去 `-fopt-deepfold` 再加 `-fopt-dce` | 55 | **错** |
| `-O2` + 77 显式 `-fopt-*`（手动模式，`opt_level=0`） | 61 | 正确 |
| `-O2` + 80 显式 `-fopt-*`（ALL80 链） | 73 | **错** |
| ALL80 链 + `-fno-opt-inline` | 61 | 正确 |
| ALL80 链 + `-fno-opt-bot2` | 52 | **错** |

### 2.2 ALL80 单旗标关闭 census（80 臂，逐个关闭一个旗标）

- 只有 **`-fno-opt-bot2`** 改变结果：73 → 52（仍错，错值变了）；
- 其余 79 个头保持 73；其中 **`-fno-opt-inline`** 实测为 61（见 §2.1 末尾），
  说明 `inline` 改变的是缺陷②的触发形态，不消除缺陷本身。
- 由此得到：73 与 52 是**两个相对独立的错值**，各自对应一处根因；
  `-O1`（52）与 `-O1` 极简臂 + deepfold（55）把第一条根因指到 **deepfold**，
  ALL80 的 73 指到 **值形式（RMIR）发射器**。

### 2.3 缺陷②：RMIR 发射器 prologue 的栈参数 LDR 先于并行拷贝

- 位置：`src/backend/arm/backend_arm.c` 的 RMIR 发射块
  **13486–13569**（`home the incoming argument registers before anything
  reads them`）：
  - 13503–13567 的单个 `for (i = 0; i < n; i++)` 循环里，对
    `aren >= 4` 的 `RM_PARAM`/`RM_GETARG`（13511）**当场**发
    `rme_ldr_off(&tb, "LDR", rd, off)`（13519）或经暂存 `t2` 的
    `LDR`+`STR`（13521）；
  - 而 `aren < 4` 的 register parameter 到各自 home 的拷贝全部收集进
    `mv_d/mv_s`，**循环结束后**才 `if (nmv > 0) rme_parcopy(...)`（13568）。
- 插桩读数（仓库外插桩副本，ALL80 臂，`f3` 的 RMIR：24 条指令 / 19 个值，
  `leaf=0 wide=1 np=12 frame=0 nspill=0`，pool `{r4,r5,r6,r7,r8,r9,r10,r11,
  r0,r1,r2,r3}`）：
  - `i0 PARAM d=0 aren=0 reg=8→pool[8]=r0`；`i1 PARAM d=1 aren=1 reg=11→pool[11]=r3`
    （b 的 home 是 r3，incoming 在 r1）；`i4 PARAM/GETARG d=4 aren=4
    reg=9→pool[9]=r1`（e）；`i5 MOVI 3`；`i6 MUL(a,3)`；`i7 MOVI 5`；
    `i8 MUL(b,5)`（s0=1 即 b）；`i11..i13 ADD`；`i21/i22 ADD`（+e）；`i23 RET`。
  - **分配本身正确**：e→r1、b→r3。发射结果：`LDR r1, [sp, #16]`（e，来自
    i4）先发出，随后 `rme_parcopy` 发 `MOV r3, r1`，此时 r1 已是 e（9），
    b 的 home 被拷成 e；后续文本层 copyprop 把 `r3` 折叠成 `r1`，`MUL r0,
    r1, r4` 拿 e 当 b → `201 & 0x7f = 73`。
- 同类隐患（同一循环、同一代码形态）：`aren >= 4` 且目标未分配寄存器时暂存
  寄存器取 `t2 = (F.leaf || F.wide) ? F.tp : 2`（13516），非 leaf 非 wide 时
  `t2 = r2` 会破坏尚未 homing 的 incoming `r2`。本批一并核查。

### 2.4 缺陷①：deepfold stage H 删 PUSH/POP 高寄存器槽后不补偿栈参数偏移

- 位置：`src/backend/arm/backend_arm.c` 的 `df_stage_h`，**44739–44763**：
  对 `hi = 8..12`，当该高寄存器在函数 body 不再出现（`rem == 0`，44753）时，
  44754–44762 对函数所有 `PUSH`/`POP` 调 `df_filter_pushpop(NL.v[li], H)`
  删掉该寄存器槽——**没有**对栈上 caller 参数/va 区的偏移做 -4 补偿。
- 汇编读数（同一夹具 `f3`）：

  | 臂 | `f3` prologue 用量 | 期望参数偏移 | 实际 `LDR` | 返回值 |
  |---|---|---:|---:|---:|---:|
  | `-O1 -fno-opt-all -fopt-vreg -fopt-vstack` | PUSH 7（28 B）+ SUB 84 | 112 | `[r6, #112]` | 61（对） |
  | 同上 + `-fopt-deepfold` | PUSH 6（24 B）+ SUB 84 | 108 | `[r6, #112]` | 55（偏 +4） |
  | `-O1` | PUSH 5（20 B）+ SUB 88 | 108 | `[sp, #112]` | 52（偏 +4） |
  | ALL80 + `-fno-opt-bot2` | PUSH 5（20 B）+ SUB 184 | 204 | `[sp, #208]` | 52（偏 +4） |

  每次 `df_filter_pushpop` 把 PUSH 用量减 4 B，而 `sp` 相对函数入口少下移
  4 B，于是所有指向 caller 栈参数（偏移 ≥ frame 大小）的 `[r6, #N]` /
  `[sp, #N]` 读数按旧偏移读就高出 +4。
- 现有移位设施：`ra_shift_line`（15185）只在 regalloc / vreg 两条路径上处理
  `[r6, #N]` 与 `MOVW rX, #N` + `ADD rX, r6, rX` 形态；**不覆盖 `[sp, #N]`**
  （`-O1` 与 `bot2 off` 臂正是 sp 形式），其调用方传入的 `delta` 为正，
  `ra_num_out`（15098）只输出非负数，不能直接处理 -4。

### 2.5 与 S214 §2.8 的对应

- S214 §2.8 记录：`-O1` 52、`-O2` 73、`-O3` 73；`opt_level=0` 手动旗标臂 61；
  `--pipeline=lite` 61。本批把两处错值分别归因到 ②（RMIR 发射次序，73）与
  ①（deepfold stage H，52 / 55），两条根因都与 95 TU 的 pin 无关（§2.1 全
  语料 pin 仍为 S213 ON pin），但都属于真实语义错误。

---

## 3. 冻结判据（实现前写死，读数后不改）

1. **夹具语义**：`stk2.c` 在下列**全部**臂必须返回 **61**：
   `-O0`、`-O1`、`-O2`、`-O3`；`-O1 -fno-opt-all -fopt-vreg -fopt-vstack`
   （已 61）、同上加 `-fopt-deepfold`；`-O1 -fno-opt-all` 下含 `deepfold`
   的 55 臂；ALL80 链；ALL80 + `-fno-opt-bot2`；ALL80 + `-fno-opt-inline`；
   ALL80 + `-fno-opt-inline1` / `-fno-opt-deadload` / `-fno-opt-reload` 各臂；
   `-O2` + 77 显式旗标（保持 61）；`-O2 --pipeline=lite`（保持 61）。
2. **禁松弛**：不得改 §0 口径、不得删改现有断言、不得改夹具源码或期望值；
   **不得**用「关掉 deepfold 的删槽」「关掉 stacking 参数路径」「禁止
   `aren >= 4` 的 LDR 在 live 参数存在时发射」等规避方式修，修法只能是补
   偏移（①）与调序/换暂存（②）。两处修复必须对 `-O0`（不含 deepfold、
   RMIR 值形式）输出**逐字节不变**。
3. **pin 不变**：
   - 95 TU `-O2`：**5,059 指令 / 12,516 代码字节 / 215,208 文本字节**；
   - 95 TU OFF 臂（`-O2` + 77 显式旗标）：**5,170 / 12,748 / 220,270**；
   - S213 §3 的单关臂 pin 逐项不变：`noinline1` 5,110/12,628/219,068、
     `nodeadload` 5,079/12,556/215,642、`noreload` 5,098/12,592/215,961、
     `-O2 -fno-opt-all` 47,386/106,620/894,165、`-O2 -fno-opt-fold`
     5,724/14,708/227,811；
   - `tests/run_deepfold_tests.py` 的 `OFF_PIN`（5,862 / 14,940 / 233,393）、
     `ON_PIN`（5,857 / 14,696 / 234,062）与 `CHANGED` / `TEXT_CHANGED` 逐单元
     表不变；`tests/run_opreset_tests.py` 的 O0/O1/O2/O3 行不变。
   - **允许的唯一例外**：若某 `-S` 文本 pin 仅因偏移立即数位数变化（如
     `#112` → `#108`、`#100` → `#96`）而变，且**代码字节与指令数逐项不变**，
     则在 §5 逐项记录并按新基线刷新**该文本 pin**，不得放松任何断言；发生
     在其它形态上的 pin 变化一律视为失败。
4. **形态**：
   - 修复②只允许在 RMIR 发射器 prologue 内**调整指令次序**与暂存寄存器选择，
     不得改变指令集合、条数或寄存器分配结果；`-O1` 不走该路径，文本应逐字节
     不变。
   - 修复①只允许在 `df_stage_h` 删高寄存器槽时把 `[r6, #N]` / `[sp, #N]`
     （偏移 ≥ 当前帧大小）及 `MOVW`+`ADD r6` 地址对的立即数减小 4·删槽数，
     行形态与指令数不变。
   - 其它目标（x86/x86_64/riscv32）与 `-O0` 输出不变（修复只在 ARM 文本/
     发射层，且由 `-O` 档位或显式旗标门控）。
5. **裁剪与配置**：`-DARKCC_FEATURE_OPT_DEEPFOLD=0` 的裁剪构建仍拒绝
   `-fopt-deepfold`（C3900U）；既有各 `-fno-opt-*` 语义不变。
6. **回归与门禁（局部，须许可才全量）**：
   - `tests/run_o2preset_tests.py` 增执行夹具：`stk2.c` 在 `-O1`、`-O2`、
     `-O3`、ALL80 链、ALL80 + `-fno-opt-bot2`、`-O1 -fno-opt-all -fopt-vreg
     -fopt-vstack -fopt-deepfold` 下返回 61（用既有 `run_arm_exec` 口径，缺
     unicorn 时按既有规则跳过）；
   - 复核 `tests/run_o2preset_tests.py`、`tests/run_deepfold_tests.py`、
     `tests/run_opreset_tests.py` 与 §3.3 的 pin；
   - 新增的夹具不改任何既有断言。
   - **全量 `make test` 不在本批自行运行**，局部验证完成后请示。
7. **构建**：宿主构建 0 新增警告；只允许改动 `src/backend/arm/backend_arm.c`、
   `tests/run_o2preset_tests.py`，以及新增 `docs/S215STACKARGFIX*.md`；工作区
   既有未提交 WIP 文件保持原样（不提交、不回滚、不删除）；不新建分支；逐文件
   `git add`，不用 `git add -A`。

---

## 4. 实现计划

- **修复②（RMIR prologue，13486–13569）**：把 homing 循环拆成两趟：
  - 第一趟仍按 `i` 顺序处理 `aren < 4` 的 `RM_PARAM`/`RM_GETARG`（收集
    `mv_d/mv_s`、以及既有的 spill store 与 value-slot store 逻辑，这些 store
    读 incoming 原始寄存器，必须在 parcopy 之前）；
  - 发出 `rme_parcopy`；
  - 第二趟再发 `aren >= 4` 的 `LDR`（含 `rd >= 0` 与暂存 `t2` 两条分路）。
  - 同时核查 `t2` 暂存路径：若 `t2` 可能命中尚未 homing 的 incoming `r0–r3`
    （非 leaf 非 wide 时 `t2 = r2`），在 `parcopy` 之后发 `aren >= 4` 的装载时
    incoming 已被消费，但仍需确认 `r2` 不是其它参数 home 的活值（parcopy 后
    的活值由分配器记录；若存在冲突，改用 `r3`/`r12` 或先判断 `F.reg` 是否
    占用 `t2` 再选可用 call-clobbered 寄存器）。具体方案与读数在 §5 记录。
- **修复①（deepfold stage H，44739–44763）**：
  - 在 `df_stage_h` 删 H 时累计本函数删槽数 `ndel`；
  - 删完所有 H 后，若 `ndel > 0`：从函数 prologue 的 `SUB sp, sp, #N` 解析
    帧大小（局部偏移 `< frame`，caller 参数/va 区 `>= frame`），扫描函数文本
    body 行，对 `[r6, #N]`、`[sp, #N]`（`N >= frame`）做 `N - 4*ndel`；
    对 `MOVW rX, #N` 且下一行是 `ADD rX, r6, rX` 的地址对同样处理；
    `PUSH`/`POP`、`SUB/ADD sp, sp, #N`、`MOV r6, sp` 等行不动。
  - 复用 `ra_shift_line` 的形态匹配思路（新写局部 helper 支持 `[sp, #`、
    `frame` 阈值与负 `delta`；不改动既有 `ra_shift_line` 的 regalloc 路径）。
- **验证**：按 §3.1 臂矩阵逐臂复测；复核 §3.3 pin；运行 §3.6 局部测试；
  全量 `make test` 留待请示。
- **提交**：先提交本冻结判据文档（中文/英文各一份，逐文件 `git add`、commit、
  push origin master），再改源码；实现后回填 §5/§6 并再次提交推送。

---

## 5. 实测结果（实现后回填，不改 §3 判据）

### 5.1 实现摘要

- **改动范围**：`src/backend/arm/backend_arm.c`（两处）、
  `tests/run_o2preset_tests.py`（新增夹具 + 一处文本 sha 刷新，见 §5.5）、
  本批两份文档。其它源码、其它后端未动。
- **修复②（RMIR prologue）**：`aren >= 4` 的 `RM_PARAM`/`RM_GETARG` 装载从
  homing 循环中拆出，挪到 `rme_parcopy` 之后；指令集合、条数与寄存器分配
  不变，只调次序。`t2` 暂存路径（非 leaf 非 wide 时 `t2 = r2`）在内联
  `aren < 4` 的拷贝发出之后才使用，此时 incoming `r0–r3` 已被消费；与
  §4 的核查点一致。
- **修复①（deepfold stage H）**：`df_stage_h` 累计删槽数 `ndel`，删完后以
  prologue 的 `SUB sp, sp, #N` 解析帧大小 `frame`，用新增局部 helper
  `df_num_out`、`df_line_adds_r6`、`df_shift_stack_line` 把 `[r6, #N]`
  / `[sp, #N]`（`N >= frame`）与 `MOVW rX, #N`+`ADD rX, r6, rX` 地址对
  的立即数减去 `4*ndel`；`PUSH`/`POP`、`SUB/ADD sp, sp, #N`、
  `MOV r6, sp` 行不动，`@` 之后的注释原样保留。
- **构建**：工作区源码 + host gcc `-Wall -Wextra -O2 -std=c99`（四个
  `-Wno-*`）编译 `build_rc=0`；归一化后的 104 条警告与改动前逐条相同，
  改动行范围内无警告（0 新增警告）。

### 5.2 臂矩阵（全部 = 61）

| 臂 | 读数 | 臂 | 读数 |
|---|---:|---|---:|
| `-O0` | 61 | ALL80 | 61 |
| `-O1` | 61 | ALL80 + `-fno-opt-bot2` | 61 |
| `-O2` | 61 | ALL80 + `-fno-opt-inline` | 61 |
| `-O3` | 61 | ALL80 + `-fno-opt-inline1` | 61 |
| `-O1 -fno-opt-all -fopt-vreg -fopt-vstack` | 61 | ALL80 + `-fno-opt-deadload` | 61 |
| 同上 + `-fopt-deepfold` | 61 | ALL80 + `-fno-opt-reload` | 61 |
| 同上 + `-fopt-deepfold -fopt-dce` | 61 | `-O2` + 77 显式旗标 | 61 |
| `-O1 -fno-opt-all` 下 55 臂（含 deepfold） | 61 | `-O2 --pipeline=lite` | 61 |

### 5.3 语料 pin（全部不变）

| 臂 | 旧 pin (insns/code/text) | 新 pin | 判定 |
|---|---|---|---|
| `-O2`（ON） | 5,059 / 12,516 / 215,208 | 同左 | SAME |
| `-O2` + 77 显式旗标（OFF） | 5,170 / 12,748 / 220,270 | 同左 | SAME |
| OFF + `-fno-opt-inline1` | 5,110 / 12,628 / 219,068 | 同左 | SAME |
| OFF + `-fno-opt-deadload` | 5,079 / 12,556 / 215,642 | 同左 | SAME |
| OFF + `-fno-opt-reload` | 5,098 / 12,592 / 215,961 | 同左 | SAME |
| `-O2 -fno-opt-all` | 47,386 / 106,620 / 894,165 | 同左 | SAME |
| `-O2 -fno-opt-fold` | 5,724 / 14,708 / 227,811 | 同左 | SAME |
| `-O0` | 67,368 / 148,076 / 1,196,765 | 同左 | SAME |
| `-O1` | 8,656 / 22,694 / 342,401 | 同左 | SAME |
| `-O3` | 5,059 / 12,516 / 215,208 | 同左 | SAME |

`-O0` 与 `-O2 -fno-opt-all` 两臂 95/95 单元文本与代码逐字节相同。

### 5.4 逐单元形状

- 仅 `stm32f4xx_hal_dma_ex.c` 的 `-S` 文本变化，其余 94 单元逐字节不变；
  指令数与代码字节数在所有单元逐项不变。
- `-O1`：`LDR r0, [sp, #72]` → `[sp, #64]`（deepfold 删 2 个高寄存器槽
  `4*ndel=8`），1590 / 3902 / 71253 不变。
- `-O2`、`-O3`、OFF、`noinline1`、`nodeadload`、`noreload`、`fnooptfold`
  共 7 臂：`HAL_DMAEx_MultiBufferStart` 入口两行次序由
  `LDR r0, [sp, #24]; MOV r4, r0` 改为 `MOV r4, r0; LDR r0, [sp, #24]`；
  该函数 5 个参数，`DataLength` 在栈上 `[sp, #24]`，旧次序把第 5 参装进
  r0 后再拷给 r4，使 r4 成为 `DataLength` 而非 `hdma`——这是修复②消除的
  真实误编译；两条指令宽度相同，故字节数与文本长度不变。

### 5.5 偏差记录（仅一处文本 pin 刷新，不放松断言）

冻结 §3.3 的例外字面只列了「偏移立即数位数变化」；§3.4 明确允许修复②
「调整指令次序」，而调序必然改变 `-S` 文本 sha256。实测唯一受影响者是
`stm32f4xx_hal_dma_ex.c` 的 ON 文本 sha256（旧 `34f910da…` → 新
`7bcce024…`），该函数的指令数 620、代码字节 1,456、文本长度 40,244 与
冻结值逐项相同；其余 8 个变化单元的 sha256 与 86 个不变单元均未刷新。
据此在 `tests/run_o2preset_tests.py` 的 `CHANGED` 表只刷新这一条文本
sha256，不改任何断言、不删断言、不放松阈值，并把该口径缺口如实记录在
此。

### 5.6 局部测试

- `tests/run_o2preset_tests.py`（用新构建）：**all checks passed（2 skipped）**；
  新增 `stk2` 夹具 6 臂（`-O1`、`-O2`、`-O3`、ALL80、ALL80 + `-fno-opt-bot2`、
  `-O1 -fno-opt-all -fopt-vreg -fopt-vstack -fopt-deepfold`）全部返回 61；
  两个 skipped 是 gcc 裁剪构建项（宿主 shell 内 64 位 gcc 无法启动，见 §6）。
- `tests/run_opreset_tests.py`（用新构建）：**all checks passed（1 skipped）**；
  skipped 是既有的 gcc 裁剪构建项（no gcc on PATH，与本批改动无关）。
- `tests/run_deepfold_tests.py`（用新构建）：**all checks passed（6 skipped）**；
  5 个为自然 C 未产生的负例（既有行为），1 个为 gcc 裁剪构建项。§3.5 的
  deepfold 裁剪要求另行用 32 位 host gcc
  `-DARKCC_FEATURE_OPT_DEEPFOLD=0` 实测：build rc=0；显式 `-fopt-deepfold`
  被按名拒绝 `C3900U`（rc=1），`-O1`/`-O2` 仍可通过且 `stk2` 返回 61。
- **全量 `make test` 未运行**（按约定须另行请示）。

---

## 6. 未做与限制（实现后回填）

- 全量 `make test` / `ci_gate` 未运行，等用户明确许可。
- 宿主 shell（灵犀进程树内）的 64 位 host gcc 起不来（退出码 127），
  `run_o2preset_tests.py` 的 2 个裁剪构建检查与 `run_opreset_tests.py` 的
  1 个已按既有规则 skip；`run_deepfold_tests.py` 的裁剪检查用 32 位 gcc
  手工补验（§5.6）。若之后在真 Git Bash 外重跑，可补跑这些项。
- `df_shift_stack_line` 只识别 `[r6, #N]`、`[sp, #N]` 与 `MOVW rX, #N` +
  `ADD rX, r6, rX` 地址对；其它地址形态（例如 `ADD rX, sp, #imm`）不在
  本次移位范围。当前 codegen 未观察到该形态，但后续批次若新增须先核实
  并扩展；否则 deepfold 删槽时这类偏移仍会漂移。
- 修复②只作用于 RMIR prologue（值形式发射器），`--pipeline=lite` 与其它
  后端未改；修复①只作用于 deepfold stage H 的 ARM 文本层；两处都只在
  相应优化档位/显式旗标下生效。
- 本批的 95 TU pin 对这类语义缺陷不敏感（`dma_ex` 修复前后指令/代码/文本
  长度完全相同），执行夹具 `stk2` 才是这项修复的判据；以后新增此类修复
  需保留执行证据。
- 工作区中存在与本批无关的未提交 WIP（含其它源码与测试修改），本批未
  触碰、未提交、未回滚。
