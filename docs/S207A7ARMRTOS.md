# S207：用 arkcc 全量编译 Cortex-A7 的 Ark RTOS 并在 QEMU 上跑镜像验证编译准确性

**状态**：§2 判据在实现前冻结，读数后未改；§5 已回填实现、缺陷修复与实测读数。
S206 收口了 `-O` 预设，本批换一档更重的目标：把 Ark RTOS 的 Cortex-A7
（i.MX6ULL，QEMU `mcimx6ul-evk`）整机交给 arkcc 编译、链接成镜像，在 QEMU
里跑起来，用 Ark RTOS 仓既有的 A7 内核门禁判据 `judge()` 逐条核对。本批的
产物是「arkcc 编出来的镜像能通过判据」，发现的问题一律先修 arkcc 缺陷或
做平台适配，不改判据。

## 1. 目标与范围

用户指示：「下一步用 arkcc 全量的编译 A7 的 Ark RTOS 并在 QEMU 上跑编译的
镜像以验证编译的准确性，然后不许操作 Ark RTOS 的仓库和代码，要编译的话
复制一份 Ark RTOS 的代码到你的工作目录」。

范围：
1. 在编译器仓工作目录内复制一份 Ark RTOS（副本目录 `.tmp_scan/arkrtos_a7`，
   `.tmp_scan/` 已被 gitignore），**原 Ark RTOS 仓只读、不改一行**；
2. 用 arkcc（`-target arm -mcpu Cortex-M7 -O2 -c --reloc-data --reloc-text
   -ffunction-sections -fdata-sections`，与 S205/S206 相同的调用形状）编译
   89 个 C 源，汇编由 `arkcc -link` 链接成镜像；
3. 在 QEMU 11.1.4 `mcimx6ul-evk -cpu cortex-a7 -icount shift=3` 上运行，
   串口日志喂给 Ark RTOS 的 `tools/qemu_a7_kernel_gate.py::judge()`；
4. 发现缺陷时修 arkcc（或只在副本里做 Thumb/QEMU/arkcc 平台适配），
   判据保持原样；
5. 清理副本中的临时调试代码与临时产物，确认删除调试块后重建 arkcc 不引入
   回归（全量重编 + 重链 + 重跑 + judge）。

## 2. 冻结判据（实现前，读数后不改）

判据直接取 Ark RTOS 仓 `tools/qemu_a7_kernel_gate.py::judge(text)`，返回的
问题列表必须为空：

1. **启动横幅**：日志含 `[ark] mcimx6ul-evk cortex-a7 bring-up`；不含
   `[A7 FATAL]`、不含 `[STK]`；
2. **A 任务轮转**：`[A] round=(\d+)` 至少 6 轮；
3. **B 任务唤醒**：`[B] woke, round=(\d+)` 至少 5 次；
4. **SVC 路径**：`SVC_MISMATCH` 计数为 0，`svc_ok` 至少 5 次；
5. **节拍与毫秒**：`d_tick` 非零值至少 5 个且全部在 900–1100；`d_ms`
   非零值至少 5 个且全部在 470–530；
6. **异常栈**：`[ark] tstack a=.. b=.. idle=..` 至少 3 块、非零、8 字节
   对齐、相邻间距 ≥4096（`TRAP_STACK_BYTES`）、互不重复。

补充约束（本批自定，与判据同性质冻结）：

7. **全量编译**：89 个 C 源全部 `-c` 成功（rc=0），0 fail；链接 rc=0；
8. **构建**：arkcc 宿主构建 0 新增警告，警告总数保持基线 103；
9. **运行窗口**：QEMU 连续运行 ≥60 秒（覆盖 6 轮 A / 5 次 B 所需时间）；
10. **不放松**：不修改 `judge()` 任何一条、不修改 Ark RTOS 原仓任何文件。

## 3. 实现

### 3.1 arkcc 缺陷修复（编译器仓）

| # | 现象 | 根因 | 修复位置 |
|---|---|---|---|
| 1 | `-O2` 下全局 store 被丢（`s_switch_ready = 1` 从切换使能路径消失） | `rme_constprep()` 的 liveness 折叠只排除 `leafplan` 的 `RM_STORE`，但 wide pool（S145）同样只有一个 scratch，非叶函数也能进该池，发射期拒绝折叠时 store 已无寄存器可读 | `src/backend/arm/backend_arm.c`：折叠条件加 `|| g_config.enable_opt_widepool` |
| 2 | 两个不同符号的池字被合并成一个（调度器 `next` 读到错误符号） | `-fopt-poolreload` / `-fopt-cmpbase` 的「池标签下一行 `.word <number>`」按数值分组，带 `.arkdatasymw <name>` 标记（值恒 0）的两个符号池字被当成同一常量 | `src/backend/arm/backend_arm.c`：两处池标签扫描先向上找最近非空非注释行，若以 `.arkdata` 开头则跳过该标签 |
| 3 | `#if` 里字符常量恒为 0：`(defined(__ARM_ARCH_PROFILE) && (__ARM_ARCH_PROFILE == 'A'))` 整条判假，`arkrtos_svc_call.h` 选错分支，SVC 包装丢掉 `lr` 保存 | `parse_primary()` 无字符常量分支，`'A'` 读成 0 且不消费引号（C99 6.10.1 要求支持） | `src/preproc.c`：`parse_primary()` 增加字符常量分支（`\n \t \r \a \b \f \v`、`\x`、八进制、转义；多字符取最后字节） |
| 4 | 扩展内联汇编只写模板：`mrs/mrc/ldrex` 的输出没写回变量、输入没装载，`%0..%3` 只做文本替换 | `IR_ASM` 的 `outputs/inputs` 从未被求值，ARM 后端直接丢弃操作数 | `include/ast.h`、`src/parser.c`、`include/irgen.h`、`src/irgen.c`、`src/compiler.c`、`src/backend/arm/backend_arm.c`：解析 `"constraint"(expr)` 操作数；ARM 后端开启时 irgen 装载输入、写回输出（`+` 读写）；ARM 后端按 `rN` 绑定弹出输入、执行模板、压回输出；其它后端保持原文本路径逐字节不变 |
| 5 | A-profile 系统指令无法汇编：`MRS/MSR CPSR/SPSR`、`MRC/MCR p15`、`MRRC/MCRR p15`、`CPS #mode`、`SRSDB/SRSIA`、`RFEIA/RFEDB`、`YIELD` | 汇编器只有 M-profile 编码 | `src/backend/arm/backend_arm.c`：补 Thumb-2 编码（对照 GNU as 逐条核对），并登记为 32 位指令 |

### 3.2 副本里的平台适配（只在副本改，原仓不动）

1. **Thumb SVC 解码**：arkcc ARM 后端只发 Thumb-2，SVC 为 16 位 `0xDFxx`
   （或 32 位 `0xF7F0 0xA0xx`）；副本 `arkrtos_port_syscall_num()` 按帧
   CPSR 的 T 位分档解码，A32 路径保留；
2. **CPSR T 位**：QEMU `mrs` 在 Thumb 态回读 CPSR 不含 T 位，副本
   `a7_cpsr_read()` 返回值或上 `0x20`；构造/恢复帧的 CPSR 同样带 T 位，
   否则首次切换后任务落入 ARM 态；
3. **A-profile 分支选择**：`arkrtos_svc_call.h` 的 A-profile 条件加
   `|| defined(__ARK_CC__)`（配合缺陷 3 修复后 `#if` 才能正确求值）；
   `arkrtos_def.h` 中 21 处 SVC 号宏去括号，使 `svc #` 后是纯数字字面量；
4. **汇编入口**：副本新增 `arkrtos_context_arkcc.s`、`start_arkcc.s`
   （Thumb 入口与向量表 `a7_vectors`），`arkrtos_a7_platform.c` 引用之。

## 4. 边界

- 判据只覆盖 Ark RTOS A7 内核门禁的 6 类可观测行为，不等价于全部
  内核功能回归；
- 汇编器只补了本镜像实际用到的 A-profile 指令形状（`CPSR/SPSR` 的
  `_fields` 拼写、`p15` 的 `MRC/MCR/MRRC/MCRR`、`CPS #mode`、`SRSDB/SRSIA
  sp!, #mode`、`RFEIA/RFEDB`、`YIELD`），其余协处理器/寻址形状仍按旧规则
  报错；
- 副本调试打印会显著拖慢启动（串口忙等 × `-icount shift=3`），本批已全部
  删除后再做最终读数。

## 5. 实测结果（实现后回填，不改 §2 判据）

### 5.1 全量编译与链接

- 89 个 C 源全部 `-c` rc=0（0 fail），汇编 `start_arkcc.s` /
  `arkrtos_context_arkcc.s` 由 arkcc 汇编；
- 链接 94 个对象（89 C + 2 汇编 + `aeabi` / `aeabi_divmod` / `aeabi_float`）
  rc=0，`[link] note: 35 duplicate compiler-runtime symbols merged`；
- 镜像 `a7_image.bin` 123,896 字节（sha256 `1106f40388df2d54da0a7b00c386126908e68c8c790c43020ab2b3d6a929caa2`），
  ELF `a7.elf` 127,992 字节（sha256 `6674d11b6040c650c486674459c6bcfc138fa3ab2f4c3d876e2703fea00f477c`），入口 `0x80000001`。

### 5.2 QEMU 运行与 judge 读数

QEMU 11.1.4，`-M mcimx6ul-evk -cpu cortex-a7 -m 512M -icount shift=3`，
运行 70 秒（超时退出，退出码 124 为预期）：

| 项 | 读数 |
|---|---|
| 启动横幅 | `[ark] mcimx6ul-evk cortex-a7 bring-up` |
| `[A] round` | 51 轮（round=0..50） |
| `[B] woke` | 51 次 |
| `svc_ok` / `SVC_MISMATCH` | 51 / 0 |
| `d_tick` | 首轮 0，其后全为 1000 |
| `d_ms` | 首轮 0，其后全为 500 |
| `tstack` | a=80206538 b=80207538 idle=80226538（8 字节对齐，相邻间距 4096、126976，均 ≥4096） |
| `[A7 FATAL]` / `[STK]` | 0 / 0 |
| **`judge()` 返回** | **空列表（全部通过）** |

### 5.3 清理与回归复核

- 删除副本中全部临时调试打印（端口入口/出口帧、切换落地帧、任务 `dbg`、
  主程序 `dbg`）后重编 port/task/main、重链、重跑，judge 仍全过（首轮
  `tick=0 d_tick=0 ms=0 d_ms=0`，非零值全部落区间）；
- 删除 `backend_arm.c` 中临时 `ARKCC_RME_DBG` 调试转储块后重建 arkcc：
  宿主构建 EXIT=0，警告 103（基线，无新增）；再用新 arkcc 全量重编 89 源
  （全 0）、重链、跑 70 秒、judge 返回空列表（§5.2 即此次读数）；
- 清理副本根目录误写的临时 `.s`/`.ld` 产物。

### 5.4 未达标 / 未做项

- 未跑全量 `make test`（遵照统一门禁约束，须用户许可）；
- 判据只覆盖 A7 内核门禁；SMP、FPU、分页等 A7 其它配置未在本批启用。
