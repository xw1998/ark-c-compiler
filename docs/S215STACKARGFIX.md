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

- 待实现后回填。

---

## 6. 未做与限制（实现后回填）

- 待实现后回填。
