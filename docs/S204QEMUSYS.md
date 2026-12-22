# S204：QEMU system 模式跑 Ark RTOS 全载体（B 批实测记录）

**状态**：实测记录（B 批）。本批不改编译器、不改 Ark RTOS 仓库，只对
Ark RTOS 的 QEMU 目标板载体做 clean 重建、跑既有门禁并记录读数。
S203 文档 §4 写明「本批不做 QEMU/实机测试；后续批次按用户指示用 QEMU
system 模式跑 Ark RTOS 目标板」，B 批即该后续批次。第一批覆盖 RV32/LA64
全功能档（用户选定的首落载体），第二批按同一口径补齐 ARM 侧两个载体
（MPS2-AN386、i.MX6ULL），凑齐 QEMU 全载体读数。

## 1. 范围

- 载体与构建链（均由 GNU 交叉工具链编译，**不调用 arkcc**）：
  - `example/qemu_riscv32`（`qemu-system-riscv32 -machine virt -cpu rv32
    -bios none`，`riscv64-unknown-elf-`）与 `example/qemu_loongarch64`
    （`qemu-system-loongarch64 -M virt -m 128M -nographic`，
    `loongarch64-newlib-elf-`）；两者默认构建即全功能档。
  - `example/qemu_mps2_an386`（`qemu-system-arm -M mps2-an386 -cpu
    cortex-m4`，`arm-none-eabi-`）；默认档为最小档（FPU/MPU/PRIV/FS/SHELL
    等显式 0）。
  - `example/qemu_imx6ull_ark`（`qemu-system-arm -M mcimx6ul-evk`，Cortex-A7，
    `arm-none-eabi-`）；同一份源码按 `PRIV`/`IRQ`/`PAGING`/`LX` 编出多档。
- 动作：对每个档做一次 `clean` + 全量重建，核对编译警告数，再跑各自既有
  门禁；记录 ELF 体积、段大小、sha256 与门禁结论。
- 不做：不改编译器、不改 Ark RTOS 任何文件、不新增门禁、不跑全量门禁；
  实机板不在范围内。

## 2. 复现命令

在 Ark RTOS 仓库根目录执行（工具链路径取各 Makefile 默认值；构建机使用
MSYS2 GNU Make 4.4.1，`TMP`/`TEMP`/`TMPDIR` 指向临时目录，`-j4` 避免
Windows 下高并发句柄错误）：

```sh
# RV32 / LA64 全功能档
make -f example/qemu_riscv32/Makefile clean
make -f example/qemu_riscv32/Makefile -j4
make -f example/qemu_loongarch64/Makefile clean
make -f example/qemu_loongarch64/Makefile -j4
python example/qemu_riscv32/shell_check.py
python example/qemu_riscv32/uart_irq_check.py
python example/qemu_loongarch64/shell_check.py

# ARM 侧：MPS2-AN386（默认档）
make -f example/qemu_mps2_an386/Makefile clean
make -f example/qemu_mps2_an386/Makefile -j4
python tools/qemu_m4_gate.py

# ARM 侧：i.MX6ULL 五档
make -f example/qemu_imx6ull_ark/Makefile clean
make -f example/qemu_imx6ull_ark/Makefile clean BUILD=build/qemu_imx6ull_ark_priv
make -f example/qemu_imx6ull_ark/Makefile clean BUILD=build/qemu_imx6ull_ark_irq
make -f example/qemu_imx6ull_ark/Makefile clean BUILD=build/qemu_imx6ull_ark_pg
make -f example/qemu_imx6ull_ark/Makefile clean BUILD=build/qemu_imx6ull_ark_lx
make -f example/qemu_imx6ull_ark/Makefile -j4
make -f example/qemu_imx6ull_ark/Makefile -j4 PRIV=1 BUILD=build/qemu_imx6ull_ark_priv
make -f example/qemu_imx6ull_ark/Makefile -j4 IRQ=1 BUILD=build/qemu_imx6ull_ark_irq
make -f example/qemu_imx6ull_ark/Makefile -j4 PRIV=1 PAGING=1 BUILD=build/qemu_imx6ull_ark_pg
make -f example/qemu_imx6ull_ark/Makefile -j4 PRIV=1 PAGING=1 LX=1 BUILD=build/qemu_imx6ull_ark_lx
python tools/qemu_a7_gate.py
python tools/qemu_a7_boot_gate.py
python tools/qemu_a7_kernel_gate.py
python tools/qemu_a7_paging_gate.py
python tools/qemu_a7_linux_gate.py
```

## 3. 实测读数（2026-12-22）

先记录 clean 前已存在的旧 ELF，再 clean 全量重建以确认读数来自当前源码
树。下表「旧 ELF」指 clean 前残留，「重建 ELF」指 clean 重建的产物。

### 3.1 RV32 / LA64 全功能档

| 载体 | 旧 ELF 体积 (B) | 重建 ELF 体积 (B) | 变化 (B) | text | data | bss | 警告 | 门禁 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| RV32 全功能档 | 2,067,316 | 2,040,176 | -27,140 | 253,224 | 144 | 631,300 | 0 | PASS |
| LA64 全功能档 | 4,620,584 | 4,591,624 | -28,960 | 724,512 | 920 | 5,309,348 | 0 | PASS |

重建 ELF sha256：

- RV32：`25a1f78156254ce820873dfc01583273fafe1b75545f82ae885c3f084d6de90b`
- LA64：`e9a0231cba8ae758c4bb35a2bd6753f2e936c05adabb89be571cf7abb6237d4b`

门禁输出（退出码均为 0）：

- RV32 `example/qemu_riscv32/shell_check.py`：`PASS: 内核 Shell 端到端通`。
- RV32 `example/qemu_riscv32/uart_irq_check.py`：`PASS: 中断驱动串口端到端通`，
  `wake=1 isr=1 rx=6 drop=0 (console owned by shell)`。
- LA64 `example/qemu_loongarch64/shell_check.py`：`PASS: LA64 内核 Shell
  端到端通`。

### 3.2 ARM 侧：MPS2-AN386（Cortex-M4，默认最小档）

| 载体 | 旧 ELF 体积 (B) | 重建 ELF 体积 (B) | text | data | bss | 警告 | 门禁 |
|---|---:|---:|---:|---:|---:|---:|---|
| MPS2-AN386 | 1,217,928 | 527,152 | 39,585 | 48 | 15,584 | 1 | PASS |

重建 ELF sha256：`e67ccc912c2c30d4e130261b562e2ad46057e1b175eb333cb25e52e4835167d4`

- 门禁 `tools/qemu_m4_gate.py`：`13 passed, 0 failed`，
  `QEMU-M4-GATE OK (linker pin + image head + 20 s QEMU run + parser self-check)`。
- 旧 ELF 与默认档不一致：旧产物 text 159,640 / bss 131,936（1.2 MB），
  是 `USE_ARKVM=1` 档在同一构建目录残留的产物（`tools/arkvm_gate.py` 的 MCU
  档共用 `build/qemu_mps2_an386`）；clean 重建后的默认档 text 为 39,585。
- 警告 1 条为既有 `-Wcomment`：`example/qemu_mps2_an386/kernel_stubs.c:39`
  的注释里出现 `/*`；i.MX6ULL 五档共用该文件，各档同样各 1 条。

### 3.3 ARM 侧：i.MX6ULL（Cortex-A7，五档）

| 档 | 重建 ELF 体积 (B) | text | data | bss | sha256（前 16 位） |
|---|---:|---:|---:|---:|---|
| 默认（PRIV=0） | 518,324 | 60,500 | 48 | 154,384 | `771aa20dcc1c0d89` |
| PRIV=1 | 556,312 | 67,444 | 64 | 796,752 | `1be65d3fd133deb5` |
| IRQ=1 | 540,164 | 64,592 | 48 | 159,584 | `1584d090f2d2ed28` |
| PRIV=1 PAGING=1 | 586,736 | 69,008 | 64 | 305,232 | `7676c244c5dcafb8` |
| PRIV=1 PAGING=1 LX=1 | 1,891,996 | 312,771 | 80 | 1,556,560 | `14dd3798f7fe022b` |

- 五档 clean 重建后的 sha256 与 clean 前旧产物逐字节相同（可复现），警告
  各 1 条（同 §3.2 的 `kernel_stubs.c:39`）。
- 门禁输出（退出码均为 0）：
  - `tools/qemu_a7_gate.py`：`imx6ul-a7` 载体（机器/CPU 存在、探针构建、
    6 s QEMU 输出 3 行 UART）。
  - `tools/qemu_a7_boot_gate.py`：`imx6ul-boot` 平台层（MMU 开 + GIC 投递
    PPI 29 + 1 kHz tick 62500±64 + GPT 计数）。
  - `tools/qemu_a7_kernel_gate.py`：`imx6ul-kernel` / `imx6ul-user` /
    `imx6ul-irq` 三个子项全过（节拍/切换/SVC、用户态 + 每任务页表 + 故障
    回收 + VFP 上下文、GIC 160 线 + SGI 4/4 + orphan 1 且应答）。
  - `tools/qemu_a7_paging_gate.py`：`imx6ul-paging`（窗口隔离、帧池
    2048/4096、释放重激活 1024/2048 清零、512 pairs、S=4）。
  - `tools/qemu_a7_linux_gate.py`：`imx6ul-linux`（ELF exec len=6028 →
    绑定空间 → 用户态 SVC → exit 回收；信号夹具 len=7432，21 项检查 +
    嵌套深度 2 + 默认动作 exit=138）。

## 4. 结论与限制

- 四类 QEMU 载体（RV32、LA64、MPS2-AN386、i.MX6ULL 五档）都能从当前源码树
  clean 重建并通过各自既有门禁；RV32/LA64 为 0 警告，MPS2 与 i.MX6ULL 各档
  为 1 条既有 `-Wcomment`（`kernel_stubs.c:39`，非本批引入）。
- **两个旧产物与当前源码树不同步**：RV32/LA64 的旧 ELF 与重建产物 sha256
  和体积都不同（旧产物大 ~28 KB）；MPS2 旧 ELF 是 arkvm 档残留（1.2 MB vs
  默认档 0.5 MB）。i.MX6ULL 五档重建前后逐字节相同。
- Ark RTOS 仓库未做任何修改：原有未提交改动与未跟踪文件保持原样，本批只写
  了被忽略的 `build/` 下产物，也没有提交 Ark RTOS 仓库。
- **与 arkcc 的边界**：本轮所有载体镜像都由 GNU 交叉工具链
  （`arm-none-eabi-gcc` / `riscv64-unknown-elf-gcc` /
  `loongarch64-newlib-elf-gcc`）编译，Makefile 与门禁脚本都没有调用 arkcc；
  这些 QEMU 门禁验证的是 Ark RTOS 内核与平台层行为，不是 arkcc 产物。
  arkcc 的执行级验证走编译器仓自己的通道（unicorn 执行门禁、实机板端
  直跑），不在本批范围内。
- 未覆盖：实机板；未跑全量门禁（`ci_gate`）。
