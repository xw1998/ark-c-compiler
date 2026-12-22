# S205：用 arkcc 编译 Ark RTOS MPS2-AN386 默认档并在 QEMU 上运行（预注册判据）

**状态**：预注册判据（实现前冻结，读数待回填）。本批只检验 arkcc 本身：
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

## 4. 读数（待回填）

（本批首次 QEMU 读数前冻结本判据；读数、日志摘要、arkcc 修订清单在测量
完成后回填到本节，中英文同步。）

## 5. 结论与限制（待回填）
