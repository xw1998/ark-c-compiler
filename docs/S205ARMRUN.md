# S205：用 arkcc 编译 Ark RTOS MPS2-AN386 默认档并在 QEMU 上运行（预注册判据）

**状态**：已完成（判据先冻结；§4 读数与 §5 结论已在测量后回填）。本批只检验 arkcc 本身：
把 Ark RTOS `example/qemu_mps2_an386` 默认最小档（Cortex-M4、软浮点）的
全部 C 源用 arkcc 编译、链接成可启动镜像，再放进 QEMU `mps2-an386` 运行，
用串口输出与 GNU 交叉工具链基线逐项对照。Ark RTOS 仓库只读不改。

S204 §4 已写明 QEMU 载体镜像由 GNU 工具链编译，不是 arkcc 产物；本批
按用户要求把编译链路整体换到 arkcc，使执行级读数成为「arkcc 编译出来的
程序」的读数。

## 1. 范围

- 输入：Ark RTOS `example/qemu_mps2_an386` 默认档 Makefile 列出的 78 个
  C 源（同一份源文件、同一组 `-D`/`-I`/`-include` 宏），以及
  `kernelsrc/port/arm/cortex-m4/arkrtos_context_gcc.s`（GNU 预处理后送入
  arkcc 汇编器）。
- 目标参数：`-target arm -mcpu Cortex-M4 --fpu none -O2 -ffreestanding
  -fno-common -nostdlib -fno-builtin -ffunction-sections -fdata-sections`，
  内存布局用 scatter：`RW` 基址 `0x20002000`、大小 `0x003FE000`（初始
  SP=`0x20400000`，与 GNU 门禁期望的 `EXPECT_SP` 一致）。
- 编译契约：每个 TU 用 `-c --reloc-data --reloc-text --scatter` 产出
  ARKOBJ2 对象；启动对象加 `--vector-table`；链接用
  `-link ... --reloc-data --reloc-text --vector-table --scatter -o <bin>`
  产出 flat raw 镜像。
- 启动约定：arkcc 链接器不定义 GNU ld 的 `_stack_top`/`__bss_start` 等
  符号，因此不用 `start.S` 的 GNU 启动代码，改用一个小的 C 启动文件提供
  `Reset_Handler`、`NMI_Handler`、`DebugMon_Handler`、`Default_Handler`；
  各对象自带的 `__arkcc_init_globals` 由链接器串接/跳板完成全局初值写入。
- 目标机：`qemu-system-arm -M mps2-an386 -cpu cortex-m4 -nographic
  -kernel <bin> -serial file:<log>`。
- 不做：不改 Ark RTOS 任何文件、不替换 Ark RTOS 门禁判据、不跑全量门禁；
  实机板不在范围内。

## 2. 预注册判据（读数前冻结）

| 编号 | 判据 | 通过条件 |
|---|---|---|
| P1 | 78 个 C 源编译 | 78/78 退出码 0，无编译失败 |
| P2 | 汇编与启动对象 | `arkrtos_context_gcc.s` 预处理件、C 启动文件均退出码 0 产出对象 |
| P3 | 80 对象链接 | `-link` 退出码 0，产出镜像；无 `not a MOVW/MOVT pair`、`declares data but carries no relocatable address` 等报错 |
| P4 | 镜像静态自检 | 向量表 entry0 = 0x20400000；entry1 指向 Reset 入口（或初始化跳板），无全 0 向量 |
| P5 | QEMU 串口门禁 | 复用 Ark RTOS `tools/qemu_m4_gate.py` 的 `judge()` 全部子项通过：banner 唯一、params 行 `task_a=1 task_b=2 sem=0x01300000 sysclk=25000000 tick_us=500`、≥6 轮 `[A] round=` 轮号自 0 连续、svc 全 `svc_ok`、稳态 `d_tick∈[990,1010]`、`d_ms∈[490,515]`、`ms==tick*500/1000`、`[B] woke` 单调不重复且次数 ≥ rounds-2、无未知 `[` 噪声行 |
| P6 | 与 GNU 基线对照 | 串口日志的 banner 与 params 行与 GNU 基线逐字符一致；round 行格式与 `d_tick`/`d_ms`/`[B] woke` 语义一致 |

- **红线**：判据冻结后不改口径；若镜像不达 P4–P6，记录实际日志与失败点，
  按真因修 arkcc，不迁就（不修改 Ark RTOS 门禁、不删判据项）。
- 负控制：若故意剥离 `--reloc-data` 重编任一含数据对象再链接，链接器应以
  「not a MOVW/MOVT pair / compilated without --reloc-data」类错误拒绝，
  用于确认本批修的不是判据本身。

## 3. 本批预期涉及的 arkcc 修复（范围声明）

修复只允许落在 arkcc 自身的 GNU as/链接契约缺陷上，且每条要有最小复现
与 0 新警告：

1. deepfold（`-fopt-deepfold`）不得改写 `.arkdata`/`.arkdatasym` 标记的
   MOVW/MOVT 对（当前会把 MOVW 折成 literal-pool LDR，破坏链接器要求
   的成对形态）。
2. 汇编器补齐 GNU as 兼容缺口：`CMN` 立即数/寄存器编码与宽度、
   `TST` 立即数编码、条件后缀 `MRS/MSR` 的宽度与 emit、`BMI`/`BPL`
   宽度统计。
3. 若链接/启动链路再暴露其他 arkcc 缺陷，按同一原则修复并逐条记入本文件
   §5；不为通过判据改动 Ark RTOS 源码。

## 4. 读数（测量后回填）

| 判据 | 实测 | 结果 |
|---|---|---|
| P1 | 78/78 源编译退出码 0（`results.txt` 全为 `0`） | PASS |
| P2 | 预处理后的 `arkrtos_context_gcc.s`（`--asm-extra --scatter`）与 C 启动文件均产出对象 | PASS |
| P3 | 链接退出码 0：78 C 对象 + 启动 + 上下文 + 4 个运行库对象（`aeabi`、`aeabi_divmod`、`aeabi_float`、`mdk_trace_stub`）共 84 个对象；合并 33 个重复运行库符号；镜像 294276 B，sha256 `878e59a50548dc653660ee5a16b8e1cb6db506f10cd628f8426e671ab978aa7f` | PASS |
| P4 | 向量表 entry0 = `0x20400000`，entry1 = `0x00047d21`（奇数，指向镜像内 Reset 入口）；前 64 项无 0 项 | PASS |
| P5 | 直接把串口日志喂给 `tools/qemu_m4_gate.py` 的 `judge()`，全部子项 PASS：banner 唯一、params 行对、11 轮 `svc_ok` 且轮号 0..10 连续、稳态 `d_tick=1000..1001`、`d_ms=500..501`、`ms==tick*500/1000`、B 唤醒 11 次单调不重复 | PASS |
| P6 | banner 与 params 行与 GNU 基线逐字符一致；round / `svc_ok` / `[B] woke` 行格式与语义一致 | PASS |

- 负控制：把 `example/qemu_mps2_an386/main.c` 去掉 `--reloc-data` 重编后
  替换进同一条链接命令，链接器报错退出：
  `object #76 declares data but carries no relocatable address (compiled
  without --reloc-data); its globals would still point at the previous
  object's window`（`libc_shim.c` 无数据重定位，去掉该旗标仍可链接，不构成
  反例）。
- 时钟读数：QEMU monitor 读 `SysTick` 为 `CTRL=0x00010007`、`LOAD=0x000030d3`
  （与 GNU 基线相同，即 25 MHz / 500 us 的 12499 次重装）；
  `SCB->CFSR=0`、`HFSR=0`，无 fault。
- 串口摘要（13 s 运行，取头尾）：

  ```
  [ark] mps2-an386 cortex-m4 bring-up
  [ark] task_a=1 task_b=2 sem=19922944 sysclk=25000000 tick_us=500
  [A] round=0 tick=2 d_tick=2 ms=1 d_ms=1 ms_svc=1 svc_ok
  [B] woke, round=1 tick=4
  [A] round=1 tick=1003 d_tick=1001 ms=501 d_ms=500 ms_svc=501 svc_ok
  ...
  [A] round=10 tick=10005 d_tick=1000 ms=5002 d_ms=500 ms_svc=5002 svc_ok
  [B] woke, round=11 tick=10005
  ```

- 与 GNU 基线的差异只体现在 tick 计数起点：QEMU 的 SysTick 跟宿主墙钟走，
  而 arkcc `-O2` 生成代码比 GNU 慢，启动到首轮打印之间多走了 0–2 个 tick；
  所有不变量（`d_tick≈1000`、`d_ms≈500`、`ms==tick*500/1000`、`svc_ok`、
  `sem=19922944`、round 连续、B 唤醒）逐项一致，无 fault、无未知行。
- 编译器自身构建：`make` 退出码 0，警告数 103，与改动前基线相同（0 新警告）。

### 4.1 本批修掉的 arkcc 缺陷（均落在编译器仓）

1. 汇编优化改写 `.arkdata`/`.arkdatasym` 标记的 MOVW/MOVT 对：deepfold、
   thinfold constpair、tailfold 尾段切分三处加 `.arkdata` 守卫，保住链接器
   要求的成对形态。
2. 汇编器 GNU as 兼容缺口：`CMN Rn,#imm` 恒为 32 位/寄存器形态编码与宽度
   统计、`TST` 立即数编码、条件后缀 `MRS/MSR`（如 `MRSEQ/MRSNE`）的
   宽度与发射、`BMI/BPL` 宽度统计；MRS/MSR 专用寄存器编号表按 GNU as
   实测修正（APSR/XPSR/IPSR/EPSR/BASEPRI_MAX/FAULTMASK 等）。
3. armcc 互斥访问内建 `__ldrex/__strex/__clrex`：内建识别 + Thumb-2 T1
   编码。
4. `__svc(n)` 的操作数改为整数常量表达式（宏展开成 `__svc((0x10))` 时
   原先只收字面量导致声明解析失败）。
5. CMSIS `register T x __asm("reg")` 全链路支持：parser 捕获寄存器名 →
   AST/Symbol 保存 → irgen 降级为 `__arkcc_sreg_get/set_<reg>` →
   后端展开 `MRS/MSR`。
6. GNU 内建变参拼写 `__builtin_va_list/__builtin_va_arg/__builtin_va_start/
   __builtin_va_end` 与 `_ark_va_ptr` 恢复；`--preinclude` 接入
   `preproc_set_preinclude`；`--fpu none` 去定义 `__TARGET_FPU_VFP`（避免
   CMSIS core_cm4.h 的 `#error`）。
7. thinfold/tailfold 活跃性：64 位/结构体返回值会占 r0–r3（返回路径
   liveness 补 `0xFu`）。修复前 `__aeabi_lmul` 高 32 位丢失，导致
   `(SystemCoreClock * tick_us) / 1000000` 只按低 32 位算，SysTick
   `LOAD=0x0f45`；修复后 `LOAD=0x30d3` 与基线一致。
8. 汇编输入路径补调 `arm_scatter_load()`：原先 `.s` 输入不加载 scatter
   基址，绝对地址仍按 0x08000000 生成（PendSV 里 `blx r2` 跳到错误地址，
   UsageFault INVSTATE）。
9. 未解析的跨对象 `ldr =sym` 统一按 type 11 登记：链接期符号表只含代码
   标签，type 11 让链接器置 Thumb 位，`BLX` 才进入 Thumb 状态。

## 5. 结论与限制

- 结论：arkcc 可以把 Ark RTOS MPS2-AN386 默认最小档 78 个 C 源 + 汇编
  上下文对象完成编译、链接，并在 QEMU `mps2-an386`（Cortex-M4、软浮点）
  上启动运行；串口输出通过 Ark RTOS 现有 `qemu_m4_gate.py` 的 `judge()`
  全部子项，且与 GNU 基线语义逐项一致。执行级读数现在来自 arkcc 编译的
  程序，不再借用 GNU 工具链产物。
- 限制：
  - 仍只在 QEMU 模型上验证，不等于真硅；时序只代表 QEMU。
  - 只覆盖默认最小档（FS/MPU/FPU/PRIV 全关），不代表全功能档。
  - 启动代码用 C 启动文件替代 GNU `start.S`（arkcc 链接器不提供 GNU ld
    的 `_stack_top`/`__bss_start` 符号），向量表由 `--vector-table` 生成。
  - arkcc 生成代码比 GNU 慢，SysTick 跟宿主墙钟走时 tick 起点会漂 0–2；
    不变量均对，但未做逐指令周期对照。
  - 未跑 Ark RTOS 全量门禁，未改 Ark RTOS 任何文件。
