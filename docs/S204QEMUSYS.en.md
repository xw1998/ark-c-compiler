# S204: Running all Ark RTOS QEMU carriers under QEMU system mode (batch B measurement record)

**Status**: measurement record (batch B). This batch changes neither the
compiler nor the Ark RTOS repository; it clean-rebuilds the QEMU target-board
carriers of Ark RTOS, runs their existing gates, and records the readings.
S203 §4 stated that QEMU/hardware testing is deferred to a later batch
directed by the user; batch B is that later batch. The first pass covered the
RV32/LA64 full-feature carriers (the carrier the user chose first); the second
pass covers the two ARM carriers (MPS2-AN386, i.MX6ULL) under the same
protocol, completing the QEMU carrier readings.

## 1. Scope

- Carriers and build chains (all compiled by GNU cross toolchains; **none
  invokes arkcc**):
  - `example/qemu_riscv32` (`qemu-system-riscv32 -machine virt -cpu rv32
    -bios none`, `riscv64-unknown-elf-`) and `example/qemu_loongarch64`
    (`qemu-system-loongarch64 -M virt -m 128M -nographic`,
    `loongarch64-newlib-elf-`); their default build is the full-feature
    configuration.
  - `example/qemu_mps2_an386` (`qemu-system-arm -M mps2-an386 -cpu
    cortex-m4`, `arm-none-eabi-`); its default build is the minimal tier
    (FPU/MPU/PRIV/FS/SHELL explicitly 0).
  - `example/qemu_imx6ull_ark` (`qemu-system-arm -M mcimx6ul-evk`, Cortex-A7,
    `arm-none-eabi-`); the same sources build several tiers via
    `PRIV`/`IRQ`/`PAGING`/`LX`.
- Actions: one `clean` plus full rebuild per tier, count compiler warnings,
  then run each tier's existing gates; record ELF size, section sizes, sha256
  and gate verdicts.
- Out of scope: no compiler change, no Ark RTOS file change, no new gate, no
  full gate run; real boards are not covered.

## 2. Reproduction commands

Run from the Ark RTOS repository root (toolchain paths come from each
Makefile's defaults; the build host used MSYS2 GNU Make 4.4.1 with
`TMP`/`TEMP`/`TMPDIR` pointed at a temp directory, and `-j4` to avoid Windows
high-concurrency handle errors):

```sh
# RV32 / LA64 full-feature
make -f example/qemu_riscv32/Makefile clean
make -f example/qemu_riscv32/Makefile -j4
make -f example/qemu_loongarch64/Makefile clean
make -f example/qemu_loongarch64/Makefile -j4
python example/qemu_riscv32/shell_check.py
python example/qemu_riscv32/uart_irq_check.py
python example/qemu_loongarch64/shell_check.py

# ARM: MPS2-AN386 (default tier)
make -f example/qemu_mps2_an386/Makefile clean
make -f example/qemu_mps2_an386/Makefile -j4
python tools/qemu_m4_gate.py

# ARM: i.MX6ULL five tiers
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

## 3. Measured readings (2026-12-22)

The pre-clean ELF files were recorded first, then all build directories were
cleaned and fully rebuilt so that the readings come from the current source
tree. "Old ELF" below is the pre-clean leftover; "rebuilt ELF" is this
batch's clean rebuild.

### 3.1 RV32 / LA64 full-feature

| Carrier | Old ELF size (B) | Rebuilt ELF size (B) | Delta (B) | text | data | bss | Warnings | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| RV32 full-feature | 2,067,316 | 2,040,176 | -27,140 | 253,224 | 144 | 631,300 | 0 | PASS |
| LA64 full-feature | 4,620,584 | 4,591,624 | -28,960 | 724,512 | 920 | 5,309,348 | 0 | PASS |

sha256 of rebuilt ELFs:

- RV32: `25a1f78156254ce820873dfc01583273fafe1b75545f82ae885c3f084d6de90b`
- LA64: `e9a0231cba8ae758c4bb35a2bd6753f2e936c05adabb89be571cf7abb6237d4b`

Gate output (all exit code 0):

- RV32 `example/qemu_riscv32/shell_check.py`: `PASS`.
- RV32 `example/qemu_riscv32/uart_irq_check.py`: `PASS`, reading
  `wake=1 isr=1 rx=6 drop=0 (console owned by shell)`.
- LA64 `example/qemu_loongarch64/shell_check.py`: `PASS`.

### 3.2 ARM: MPS2-AN386 (Cortex-M4, default minimal tier)

| Carrier | Old ELF size (B) | Rebuilt ELF size (B) | text | data | bss | Warnings | Gate |
|---|---:|---:|---:|---:|---:|---:|---|
| MPS2-AN386 | 1,217,928 | 527,152 | 39,585 | 48 | 15,584 | 1 | PASS |

sha256 of rebuilt ELF:
`e67ccc912c2c30d4e130261b562e2ad46057e1b175eb333cb25e52e4835167d4`

- `tools/qemu_m4_gate.py`: `13 passed, 0 failed`,
  `QEMU-M4-GATE OK (linker pin + image head + 20 s QEMU run + parser self-check)`.
- The old ELF did not match the default tier: text 159,640 / bss 131,936
  (1.2 MB) was an `USE_ARKVM=1`-tier leftover in the same build directory
  (`tools/arkvm_gate.py`'s MCU tier shares `build/qemu_mps2_an386`); the
  clean-rebuilt default tier has text 39,585.
- The single warning is a pre-existing `-Wcomment` at
  `example/qemu_mps2_an386/kernel_stubs.c:39` (`/*` inside a comment); the
  five i.MX6ULL tiers share that file and each also has 1 such warning.

### 3.3 ARM: i.MX6ULL (Cortex-A7, five tiers)

| Tier | Rebuilt ELF size (B) | text | data | bss | sha256 (first 16) |
|---|---:|---:|---:|---:|---|
| default (PRIV=0) | 518,324 | 60,500 | 48 | 154,384 | `771aa20dcc1c0d89` |
| PRIV=1 | 556,312 | 67,444 | 64 | 796,752 | `1be65d3fd133deb5` |
| IRQ=1 | 540,164 | 64,592 | 48 | 159,584 | `1584d090f2d2ed28` |
| PRIV=1 PAGING=1 | 586,736 | 69,008 | 64 | 305,232 | `7676c244c5dcafb8` |
| PRIV=1 PAGING=1 LX=1 | 1,891,996 | 312,771 | 80 | 1,556,560 | `14dd3798f7fe022b` |

- All five tiers are byte-identical to their pre-clean artifacts (sha256
  unchanged after clean rebuild), and each has 1 warning (the same
  `kernel_stubs.c:39` above).
- Gate output (all exit code 0):
  - `tools/qemu_a7_gate.py`: `imx6ul-a7` carrier (machine/CPU offered, probe
    builds, 6 s QEMU run prints 3 UART lines).
  - `tools/qemu_a7_boot_gate.py`: `imx6ul-boot` platform layer (MMU on + GIC
    delivers PPI 29 + 1 kHz tick 62500±64 + GPT runs).
  - `tools/qemu_a7_kernel_gate.py`: `imx6ul-kernel` / `imx6ul-user` /
    `imx6ul-irq` all pass (tick/switch/SVC; user mode + per-task page tables
    + fault recovery + VFP context; GIC 160 lines + SGI 4/4 + orphan 1 and
    acknowledged).
  - `tools/qemu_a7_paging_gate.py`: `imx6ul-paging` (window isolation, frame
    pool 2048/4096, release/re-activate 1024/2048 zeroed, 512 pairs, S=4).
  - `tools/qemu_a7_linux_gate.py`: `imx6ul-linux` (ELF exec len=6028 -> bind
    space -> user-mode SVC -> exit reclaimed; signal fixture len=7432, 21
    checks + nesting depth 2 + default action exit=138).

## 4. Conclusion and limits

- All four QEMU carrier families (RV32, LA64, MPS2-AN386, i.MX6ULL five tiers)
  clean-rebuild from the current source tree and pass their existing gates.
  RV32/LA64 have 0 warnings; MPS2 and each i.MX6ULL tier have 1 pre-existing
  `-Wcomment` (`kernel_stubs.c:39`, not introduced by this batch).
- **Two old artifacts were out of sync with the current source tree**:
  RV32/LA64 old ELFs differ from the rebuilds in sha256 and size (old ones
  ~28 KB larger); the MPS2 old ELF was an arkvm-tier leftover (1.2 MB vs
  0.5 MB default). All five i.MX6ULL tiers were byte-identical before and
  after the clean rebuild.
- The Ark RTOS repository was not modified: its pre-existing uncommitted
  changes and untracked files are left untouched; this batch only wrote build
  outputs under the ignored `build/` directory, and nothing was committed to
  the Ark RTOS repository.
- **Boundary with arkcc**: every carrier image here is compiled by GNU cross
  toolchains (`arm-none-eabi-gcc` / `riscv64-unknown-elf-gcc` /
  `loongarch64-newlib-elf-gcc`); neither the Makefiles nor the gate scripts
  invoke arkcc. These QEMU gates validate Ark RTOS kernel and platform
  behavior, not arkcc output. arkcc execution-level validation runs through
  the compiler repository's own channels (unicorn execution gate, on-board
  direct run), outside this batch.
- Not covered: real boards; no full gate run (`ci_gate`).
