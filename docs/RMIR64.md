# S152：64 位混合值形态 —— 实测 −79（3 个函数 161→82），RCC 反而更慢，低于 200 门槛，不实现

**结论**：值形态（RMIR）发射器今天对任何带 64 位值的函数整体拒绝（`rme_eligible` 命中
`rm_reason` 的 `RM_R_64="64-bit"`），这些函数退回 stack machine。95 TU 语料里只有 4 个函数
受此影响，全在 STM32F4 HAL 的 flash/rcc 单元（合计 373 条 IR）。S152 用「lo/hi 两字」的 C
结构等价物把这条路的收益量了出来：3 个 DoubleWord 函数 161→82（**−79**），
`HAL_RCC_GetSysClockFreq` 的结构等价版 84→109（**更慢**）。合计在 −54～−79 之间，**低于
200 条门槛**，按既定规则（低于门槛不进管线推荐、如实记录并撤回代码）**不实现、不改
`src/backend/arm/backend_arm.c`**，只留本文与 `docs/DEBT.md` 的读数。

## 1. 收益（95 TU，BASE 12 开关）

基线 = 7,172 条（`-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat
-fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch -fopt-isel2
-fopt-boolfold`，与 `docs/SPLIT.md` §3 同款）。四个函数当前都在 stack machine 上
（汇编里是 `PUSH`/`POP` 成对），条数为：

| 函数 | 当前（stack machine） | lo/hi 字对等价 | 差 |
|---|---:|---:|---:|
| `HAL_FLASH_Program` | 66 | 42 | **−24** |
| `HAL_FLASH_Program_IT` | 51 | 31 | **−20** |
| `FLASH_Program_DoubleWord` | 44 | 9 | **−35** |
| 小计（3 个） | **161** | **82** | **−79** |
| `HAL_RCC_GetSysClockFreq` | 84 | 109 | **+25** |
| 合计（4 个） | 245 | 191 | −54 |

两点说明：

- **「lo/hi 字对等价」是什么**：把该函数改写成数据拆成 `Dlo,Dhi` 两个 32 位量的等价 C
  （`FLASH_Program_DoubleWord32(a, dlo, dhi)`），用**同一套 BASE 开关**编译。这样量出来的
  差值就是「64 位形态」相对今天多付的成本，是收益的**上界估计**：真正的值形态还要把
  lo/hi 合成一对送进 `r2:r3`（多一次 `ARG_SKIP` 的对齐），所以真实收益不会超过 −79。
- **RCC 是负收益**：`HAL_RCC_GetSysClockFreq` 有 4 个局部变量，一旦进值形态就大量 spill、
  prologue 变成 `PUSH {r4-r12, lr}`，从 84 涨到 109。它不是 DoubleWord 这种「寄存器写序列」，
  而是常量 PLL 计算，堆栈机反而更省。

所以整批能在 −54（4 个全进值形态）到 −79（RCC 仍留在 stack machine）之间，**两种口径都
小于 200**。全语料从 7,172 最多降到 7,093（−1.1%），不带 split 也仍是 1.26×。

## 2. 为什么只涉及这 4 个函数

`ARKCC_RMEMIT_STATS` 在这 4 个函数上都是 `why=64-bit`。看 IR（`ARKCC_DUMP_IR=1`）：

- **`HAL_FLASH_Program` / `_IT`**：`GETARG val=16 aux=0x802`（`aux>>8=8` 是宽度，Data 是
  64 位；`&0xFF=2` 是首寄存器号，成对偶数），`PUSH_VAR val=16 aux=0x108`（宽度 8），
  `CDECL64`（no-op 标记），末尾 `CALL aux=0x8`（argmask 的 bit3=1 表示第 2 个实参占 8 字节，
  按 AAPCS 落在 `r2:r3`）。除此之外函数体全是普通 32 位代码——**64 位只出现在形参和一次
  调用**。
- **`FLASH_Program_DoubleWord`**：`PUSH_VAR aux=0x108` 取 Data → `64BINARY aux=0x123`
  （`SHR`，移位量 32 本身也是 64 位两字）→ `POP` → `TRUNC val=32`（丢高字，零指令）→
  `STORE_IDX`。高字写入那条序列一旦按字对处理就退化成两条普通 `STR`，这正是 −35 的来源。
- **`HAL_RCC_GetSysClockFreq`**：两对 `64BINARY aux=0x111/0x112`（`MUL`/`DIV`）+ 两次
  `TRUNC 32`，即 `HSE/2 * PLLN / PLLP` 的 64 位中间值。64 位除法要 `__aeabi_uldivmod`，
  函数又是 4 个局部变量，值形态的寄存器压力比堆栈机大。

## 3. 若实现：字对模型要点（如需复活，照此重做）

改动面比 S151 大，涉及 plan/build/发射三个层次：

1. **`rm_plan_step` / `ark_rmir_build` 的宽度推进**：栈宽度从「1 字」改成「1 或 2 字」，
   维护 `wstk`/`wout` 宽度图；64 位值 = 两个栈字，**低字先入栈、高字在栈顶**（与今天的
   `IR_PUSH_VAR` 顺序一致）。
2. **`IR_GETARG`**：`aux>>8==8` 时推两字，首寄存器 `aux&0xFF` 是配对偶数；`val/4` 是槽号
   的两倍关系要跟着改。
3. **`IR_PUSH_VAR`**：`aux&0xFF==8` 推两字。
4. **`IR_CALL` 的字数**：真实字数 = `na`（C 实参个数）+ `popcount(argmask)`，不是
   `val&0x1FFFFFFF`。`argmask` 的 bit(2k+1) 表示第 k 个实参 8 字节；AAPCS 里 `(uint32
   Address, uint64 Data)` 会跳过 `r1`（Address→r0、Data→r2:r3），需要一个
   `ARG_SKIP=1<<30` 之类的机制告诉并行拷贝留空洞。
5. **`IR_64BINARY`**：`ADDC`/`ADC` 序列 + 移位计数两字；helper（`__aeabi_lmul`、
   `__aeabi_uldivmod`）返回 `r0:r1`，调用后要处理「返回值寄存器与实参搬移重叠」和
   `r12` 被破坏；若 callee-saved 不够还要借 `lr` 破环。
6. **`IR_TRUNC val=32`**：零指令（丢高字）；`val=8/16` 才需要窄化。
7. **`rme_eligible` / `rme_pure_def` / `rme_dce`**：放开 `ret_type`/`paramtype_kind` 的
   `LLONG`、`call_nargs`、`argmask` 判定，并让 64 位值参与活跃性。
8. **prologue 参数 homing**：`r->aux>>8` 是宽度、`&0xFF` 是首寄存器，两字要成对回填槽。

工作量估计 2–2.5 小时（含全量 `make test`），换 −79。风险点集中在 helper 返回 `r0:r1`
的寄存器覆盖与并行拷贝破环——S151 刚在间接调用上撞过同类问题。

## 4. 结论与后续

- **不实现**。−79 < 200 门槛；RCC 那 25 条是实打实的负收益，靠「只对 DoubleWord 开」的
  特判去拿 −79 不值得把 plan/build 的宽度模型改一遍。
- 语料里 64 位只出现在 4 个 HAL 单元：3 个是寄存器写序列（收益来自 `TRUNC`+store 折叠成
  两条 `STR`），1 个是常量 PLL 计算（值形态更差）。
- 若后续语料加入 64 位密集单元（定时器 64 位计数、DMA 64 位搬运、`printf("%lld")`、
  `aeabi_ldivmod` 重的代码），先按同一 BASE 口径重测；过 200 再按 §3 起实现。
- 复现：`D:/AItools/tmp/s152_measure.py`（基线 7,172 与逐函数条数）、
  `D:/AItools/tmp/s152/dw32.c`、`rcc32.c`（lo/hi 等价物）、`hf.ir`/`hr.ir`（`ARKCC_DUMP_IR`）。
