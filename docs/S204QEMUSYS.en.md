# S204: Running Ark RTOS RV32/LA64 full-feature images under QEMU system mode (batch B measurement record)

**Status**: measurement record (batch B). This batch changes neither the
compiler nor the Ark RTOS repository; it clean-rebuilds the two QEMU
full-feature carriers of Ark RTOS, runs their existing gates, and records the
readings. S203 §4 stated that QEMU/hardware testing is deferred to a later
batch directed by the user; batch B is that later batch. Among three candidate
carriers (MPS2-AN386 M4 board / a new STM32F4 carrier / RV32+LA64
full-feature), the user selected **RV32/LA64 full-feature**.

## 1. Scope

- Carriers: `example/qemu_riscv32` (`qemu-system-riscv32 -machine virt -cpu
  rv32 -bios none`) and `example/qemu_loongarch64` (`qemu-system-loongarch64
  -M virt -m 128M -nographic`) in the Ark RTOS repository. Their default build
  is the full-feature configuration (kernel + FS + SHELL + softbus +
  AUDIT/CRASH_LOG/MDK_TRACE, etc.).
- Actions: one `clean` plus full rebuild per carrier, count compiler warnings,
  then run each carrier's existing gates; record ELF size, section sizes,
  sha256, and gate verdicts.
- Out of scope: no compiler change, no Ark RTOS file change, no new gate, no
  full gate run; ARM carriers (MPS2-AN386, i.MX6ULL) are not covered here.

## 2. Reproduction commands

Run from the Ark RTOS repository root (toolchain paths come from each
Makefile's defaults; the build host used MSYS2 GNU Make 4.4.1 with
`TMP`/`TEMP`/`TMPDIR` pointed at a temp directory, and `-j4` to avoid Windows
high-concurrency handle errors):

```sh
make -f example/qemu_riscv32/Makefile clean
make -f example/qemu_riscv32/Makefile -j4
make -f example/qemu_loongarch64/Makefile clean
make -f example/qemu_loongarch64/Makefile -j4

python example/qemu_riscv32/shell_check.py
python example/qemu_riscv32/uart_irq_check.py
python example/qemu_loongarch64/shell_check.py
```

## 3. Measured readings (2026-12-22)

Before the rebuild the build directories held stale ELF files dated 12-22
11:30. To ensure the readings come from the current source tree, the build
directories were cleaned and fully rebuilt. "Old ELF" below is the pre-clean
artifact; "rebuilt ELF" is this batch's clean rebuild.

| Carrier | Old ELF size (B) | Rebuilt ELF size (B) | Delta (B) | text | data | bss | Warnings | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| RV32 full-feature | 2,067,316 | 2,040,176 | -27,140 | 253,224 | 144 | 631,300 | 0 | PASS |
| LA64 full-feature | 4,620,584 | 4,591,624 | -28,960 | 724,512 | 920 | 5,309,348 | 0 | PASS |

sha256 of the rebuilt ELFs:

- RV32: `25a1f78156254ce820873dfc01583273fafe1b75545f82ae885c3f084d6de90b`
- LA64: `e9a0231cba8ae758c4bb35a2bd6753f2e936c05adabb89be571cf7abb6237d4b`

Gate output (all exit code 0):

- `example/qemu_riscv32/shell_check.py`: `PASS: kernel Shell end-to-end
  works (banner/help/uname/dt/ls/cat/task/utest all passed)`.
- `example/qemu_riscv32/uart_irq_check.py`: `PASS: interrupt-driven UART
  end-to-end works`, reading `wake=1 isr=1 rx=6 drop=0 (console owned by
  shell)`.
- `example/qemu_loongarch64/shell_check.py`: `PASS: LA64 kernel Shell
  end-to-end works (banner/help/uname/dt/ls/cat/stack/utest all passed)`.

## 4. Conclusion and limits

- Both full-feature images clean-rebuild from the current source tree with 0
  warnings and pass their existing Shell gates under QEMU system mode; RV32
  also passes the interrupt-driven UART gate.
- **The old ELFs were out of sync with the current source tree**: the
  pre-clean artifacts differ from this batch's rebuilds in both sha256 and
  size (old artifacts are ~28 KB larger, same direction on both targets).
  Running the old ELF only proves the old artifact works, not the current
  source tree; this record uses the clean-rebuild readings.
- The Ark RTOS repository was not modified: its pre-existing uncommitted
  changes and untracked files are left untouched, and this batch only wrote
  build outputs under the ignored `build/` directory. Nothing was committed
  to the Ark RTOS repository.
- Not covered: ARM carriers (MPS2-AN386, i.MX6ULL) and real boards; no full
  gate run.
