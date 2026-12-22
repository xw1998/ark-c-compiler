# S204：QEMU system 模式跑 Ark RTOS RV32/LA64 全功能档（B 批实测记录）

**状态**：实测记录（B 批）。本批不改编译器、不改 Ark RTOS 仓库，只对
Ark RTOS 的两个 QEMU 全功能档载体做 clean 重建、跑既有门禁并记录读数。
S203 文档 §4 写明「本批不做 QEMU/实机测试；后续批次按用户指示用 QEMU
system 模式跑 Ark RTOS 目标板」，B 批即该后续批次；载体由用户在三个候选
（MPS2-AN386 M4 目标板 / 新增 STM32F4 载体 / RV32+LA64 全功能档）中选定为
**RV32/LA64 全功能档**。

## 1. 范围

- 载体：Ark RTOS 仓库的 `example/qemu_riscv32`（`qemu-system-riscv32
  -machine virt -cpu rv32 -bios none`）与 `example/qemu_loongarch64`
  （`qemu-system-loongarch64 -M virt -m 128M -nographic`），两者默认构建
  即全功能档（内核 + FS + SHELL + softbus + AUDIT/CRASH_LOG/MDK_TRACE 等）。
- 动作：对两个载体各做一次 `clean` + 全量重建，核对编译警告数，再跑各自
  既有门禁；记录 ELF 体积、段大小、sha256 与门禁结论。
- 不做：不改编译器、不改 Ark RTOS 任何文件、不新增门禁、不跑全量门禁；
  ARM 侧载体（MPS2-AN386、i.MX6ULL）本轮不在范围内。

## 2. 复现命令

在 Ark RTOS 仓库根目录执行（工具链路径取各 Makefile 默认值；构建机使用
MSYS2 GNU Make 4.4.1，`TMP`/`TEMP`/`TMPDIR` 指向临时目录，`-j4` 避免
Windows 下高并发句柄错误）：

```sh
make -f example/qemu_riscv32/Makefile clean
make -f example/qemu_riscv32/Makefile -j4
make -f example/qemu_loongarch64/Makefile clean
make -f example/qemu_loongarch64/Makefile -j4

python example/qemu_riscv32/shell_check.py
python example/qemu_riscv32/uart_irq_check.py
python example/qemu_loongarch64/shell_check.py
```

## 3. 实测读数（2026-12-22）

重建前构建目录里已有 12-22 11:30 的旧 ELF；为确认读数来自当前源码树，
先 `clean` 再全量重建。下表「旧 ELF」指 clean 前已存在的产物，「重建 ELF」
指本批 clean 重建的产物。

| 载体 | 旧 ELF 体积 (B) | 重建 ELF 体积 (B) | 变化 (B) | text | data | bss | 警告 | 门禁 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| RV32 全功能档 | 2,067,316 | 2,040,176 | -27,140 | 253,224 | 144 | 631,300 | 0 | PASS |
| LA64 全功能档 | 4,620,584 | 4,591,624 | -28,960 | 724,512 | 920 | 5,309,348 | 0 | PASS |

重建 ELF 的 sha256：

- RV32：`25a1f78156254ce820873dfc01583273fafe1b75545f82ae885c3f084d6de90b`
- LA64：`e9a0231cba8ae758c4bb35a2bd6753f2e936c05adabb89be571cf7abb6237d4b`

门禁输出（均为退出码 0）：

- `example/qemu_riscv32/shell_check.py`：`PASS: 内核 Shell 端到端通
  （横幅/help/uname/dt/ls/cat/task/utest 全部通过）`。
- `example/qemu_riscv32/uart_irq_check.py`：`PASS: 中断驱动串口端到端通`，
  读数 `wake=1 isr=1 rx=6 drop=0 (console owned by shell)`。
- `example/qemu_loongarch64/shell_check.py`：`PASS: LA64 内核 Shell 端到端通
  （横幅/help/uname/dt/ls/cat/stack/utest 全部通过）`。

## 4. 结论与限制

- 两个全功能档镜像都能从当前源码树 clean 重建（0 警告），并在 QEMU system
  模式下通过各自既有 Shell 门禁；RV32 另过中断驱动串口门禁。
- **旧 ELF 与当前源码树不同步**：clean 前的旧产物与本批重建产物的 sha256
  与体积都不同（旧产物比重建产物大 ~28 KB，两个目标同趋势）。直接跑旧
  ELF 只能证明旧产物能跑，不能代表当前源码树；本批以 clean 重建后的读数
  为准。
- Ark RTOS 仓库未做任何修改：工作区原有未提交改动与未跟踪文件保持原样，
  本批只写构建产物（位于被忽略的 `build/` 下）。本批也没有提交 Ark RTOS
  仓库。
- 未覆盖：ARM 侧载体（MPS2-AN386、i.MX6ULL）与实机板；未跑全量门禁。
