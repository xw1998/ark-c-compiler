# 在 Windows / Linux / STM32H743 上构建 arkcc

[English](BUILD.en.md) | 中文

> 一句话：编译器核心只有 C99 + `stdio/string/stdlib`，所以同一份源码在三个地方都能编；
> 真正的差别是**内存预算**——主机上 arena 是 256 MB，H743 上要么用 32 MB SDRAM，
> 要么裁到 508 KB AXI 里。这两条路都有门禁实测，不是注释里的承诺。

---

## 1. 三个目标、四条构建路径

| 目标 | 命令 | 工具链 | 产物 |
|------|------|--------|------|
| Windows 宿主 | `make` | UCRT64 gcc 16.2（§2.1） | `arkcc.exe` |
| Linux 宿主 | `make CC=gcc` | 系统 gcc | `arkcc` |
| H743 独立镜像（无 SDRAM） | `make stm32-check` | armclang + armlink | 体积/内存核算 |
| H743 板级固件 | Keil `mdk/STM32H743_ArkCC/ArkCC.uvprojx` | ARM Compiler 6 | `.hex` |

前两条是**编译器本身**（前端 + 全部后端）；后两条是**裁切档**（`ARKCC_PROFILE_STM32_MIN`：
只有 ARM 后端，没有 x86_64 / riscv32 / C 后端，没有 1.5 MB 的活跃性表，
`-fopt-live` 被编掉）。

---

## 2. Windows 宿主

```sh
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"   # 见 BUILD §2.1
make -j4
./arkcc.exe examples/hello.c -target arm -S -o hello.s
```

`Makefile` 在 `OS=Windows_NT` 时把产物名切成 `arkcc.exe`、`RM` 切成 `del /Q`；
其余部分与 POSIX 完全一致。门禁：

```sh
make test          # 95 个门禁目标，最后一个是 test-optcombo
```

`make` 与 `make test` 里的 Python 步骤用 `$(PYTHON)`，默认 `python`；
本机需要显式清掉 PYTHONPATH/PYTHONHOME 时用
`make PYTHON="C:/.../python.exe -X utf8"`。

### 2.1 本机工具链（`D:\AItools`，不往 C 盘装）

本机所有工具、SDK、编译器一律装在 `D:\AItools`，仓库里只放脚本；
`source /d/AItools/env.sh` 会把 `AITOOLS`、`TMP`/`TEMP`/`TMPDIR` 等指到 D 盘。
arkcc 只依赖 **gcc + make + python + pip 包 unicorn**，本机这四样的位置是：

| 用途 | 路径 |
|------|------|
| gcc 16.2（x86_64 + UCRT，能写中文开头路径） | `D:/AItools/msys2/msys64/ucrt64/bin/gcc.exe` |
| GNU make 4.4.1 | `D:/AItools/msys2/msys64/usr/bin/make.exe` |
| 门禁用 Python（venv） | `D:/AItools/venv/arkcc/Scripts/python.exe` |
| 门禁唯一外部包 | `unicorn 2.1.4`（装在上述 venv 里） |

完整一行（`TMP` 三项必须作为 make 变量给，见下）：

```sh
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
make test CC=gcc PYTHON="D:/AItools/venv/arkcc/Scripts/python.exe -X utf8" \
     ARKCC=arkcc.exe EXE=.exe \
     TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
```

两条实测出来的坑，写在这里是因为它们都表现为**看起来像代码 bug 的失败**：

1. **MSYS2 的 make 会把 `TMP`/`TEMP`/`TMPDIR` 从子进程环境里摘掉**（shell 里
   `export` 了也没用），于是 gcc 与 Python 的 `tempfile` 退回 `C:\Windows\` 并报
   `Cannot create temporary file`。当作 make 的**命令行变量**传（上例）才会进子进程。
2. **`make` 在 Git Bash 里看不到 `OS=Windows_NT`**，所以 `$(ARKCC)` 仍是 `arkcc` 而不是
   `arkcc.exe`，直接 `make test` 会在 `test-stdlib` 报 "arkcc not found"。
   显式给 `ARKCC=arkcc.exe EXE=.exe` 即可（产物名只是名字，不改变判据）。

另外，门禁里 `-DARKCC_FEATURE_*=0` 的裁剪版是用 **PATH 上的 `gcc`** 现场编译的，
所以仓库里那份 `arkcc.exe` 必须由**同一个** gcc 构建；用别的工具链（例如旧的 32 位
MinGW）编出来的 `arkcc.exe` 会让 “OFF IS OFF 逐字节一致” 这类比对出现无意义的差异。
换工具链后先重建 `arkcc.exe` 再跑门禁。

---

## 3. Linux 宿主

```sh
make CC=gcc -j4
./arkcc examples/hello.c -target arm -S -o hello.s
```

不需要改任何源码。三条依据，按强度排列：

1. `src/`、`include/`、`port/host/` 里**没有任何** `windows.h` / `_WIN32` /
   `unistd.h` / `dirent.h` / `sys/stat.h`，也没有 `mkdir`、`fork`、`dlopen`
   这类平台 API——取文件、打印、退出全部走 `stdio`（`port/host/*.c` 一共 154 行）。
2. `Makefile` 在非 Windows 分支下产物名、`RM`、空设备都换成 POSIX 形式，
   `install` 走 `tools/install.py`（纯 Python，逐字节校验拷贝结果）。
3. 同一份源码在 MinGW gcc 与 armclang 两套完全不同的头文件/ABI 上都编过，
   说明它用的不是"某个 libc 的扩展"，而是 C99 的交集。

**验证状态要如实说：本机没有可用的 Linux 环境**（WSL 未安装发行版，也没有
arm-none-eabi-gcc / clang / docker），所以上面第 1、3 条是**静态核对 + 真实编译**
的结论，不是"在 Linux 上跑过一次"。要在 Linux 上确认，只需 `make && make test`，
预期与 Windows 相同（测试里没有平台分支）。

---

## 4. H743：两种内存布局

板子：STM32H743（2 MB Flash / 128 KB DTCM / 512 KB AXI / 32 MB SDRAM）。
编译器是自举的，要放进板子的东西是**一个 C 编译器**：arena、源码缓冲、汇编文本缓冲、
机器码缓冲、RAM 文件槽、链接符号表。这些全在 `.ark_buf` 段，由 scatter 文件决定放哪。

`make stm32-check` 把同一个源码集编出来，再用**编码了真实板级内存的 scatter**
链接一次，让 armlink 自己回答"装不装得下"：

```sh
make stm32-check
# toolchain: D:/Keil_v5/ARM/ARMCLANG/bin/armclang.exe
# --- layout: sram ---
# PASS  every STM32 profile source compiles  [34 file(s), 0 failed]
# PASS  .ark_buf fits its sram region  [475192 / 520192 bytes (91%)]
# PASS  code + rodata fits the 2 MB flash  [378796 / 2097152 bytes (18.1%)]
# PASS  ordinary .data/.bss fits SRAM1-3 (288 KB)  [30944 / 294912 bytes (10%)]
# --- layout: sdram ---
# PASS  .ark_buf fits its sdram region  [29434192 / 33554432 bytes (88%)]
# ...
# all checks passed (2 layout(s))
```

| 布局 | `.ark_buf` 放哪 | 实测 | 说明 |
|------|-----------------|------|------|
| `sdram`（部署档） | `0xC0000000` UNINIT 32 MB | 29,434,192 B（88%） | 15 项实测覆盖（§5.1），profile 默认尺寸远不够；SDRAM 由 `SystemInit()` 起 |
| `sram`（无 SDRAM 回退档） | `0x24000000` 起 508 KB | 475,192 B（91%） | 必须裁，见 §5 |

代码 + 只读数据 **378,768（sdram）–378,796 B（sram）/ 18.1%**，两种布局几乎一样——因为裁的是**零初始化的
工作区**，不是代码。`.ark_buf` 在 SDRAM 布局里是 `UNINIT`，所以 29.4 MB 的工作区
**不进 flash 镜像**；这一条也在门禁里（`the arena is not loaded as initialised data`）。

### 4.1 板级固件（Keil）

```
mdk/STM32H743_ArkCC/ArkCC.uvprojx
```

- `Linker/STM32H743VITx_FLASH.sct`：`.ark_buf` 进 32 MB SDRAM（默认）
- `Linker/STM32H743VITx_FLASH_sram.sct`：`.ark_buf` 进 AXI（回退）
- 两把开关必须**一起**掰：scatter 与 `system_stm32h7xx.c` 的 `ARK_SDRAM_BUFS`

---

## 5. 裁切阶梯

`include/arkcc_config.h` 给的是一个档，`-D` 可以逐项覆盖。下面三列是三个真实配置：
主机默认、STM32 档默认、无 SDRAM 回退档（门禁里用的就是最后一列）。

| 宏 | 宿主 | STM32 默认 | 无 SDRAM 回退 | 它是什么 |
|----|------|-----------|--------------|----------|
| `ARK_POOL_SIZE` | 256 MB | 64 KB | 64 KB | bump arena（`-link` 从中切两块 link buffer） |
| `ARK_SRC_BUF_SIZE` | 4 MB | 32 KB | 32 KB | 源文本（AEABI runtime 17.8 KB，16 KB 时实测不够；宿主档要装下 `backend_arm.c` 的 1.49 MB） |
| `ARK_ASM_BUF_SIZE` | 16 MB | 256 KB | 96 KB | 汇编文本（AEABI `-O0` 实测 92,259 B；x86-64 编 `backend_arm.c` 实测 11,629,818 B） |
| `ARK_CODE_BUF_SIZE` | 24 MB | 32 KB | 32 KB | 机器码（x86-64 编 `backend_arm.c` 实测 16,885,468 B） |
| `ARK_OBJ_BUF_SIZE` | 24 MB+2 MB | 16 KB | 16 KB | 单个目标文件镜像（= 代码 + 符号/重定位表） |
| `ARK_LINK_BUF_SIZE` | 64 MB | 16 KB | 16 KB | 最大输入对象 / 链接输出（`arena ≥ 2×`） |
| `RAMFS_SLOTS` × `RAMFS_SLOT_SIZE` | — | 12 × 32 KB | 2 × 16 KB | 板上 RAM 文件槽 |
| `ARK_LINK_MAX_SYMS` / `_RELOCS` | 16384 | 512 | 128 / 128 | 链接符号/重定位表（每项 136/140 B） |
| `PP_BUF_SIZE` | 4 MB | 64 KB | 24 KB | 预处理输出 |
| `PP_INC_BUF` × `PP_MAX_INC_DEPTH` | 1 MB × 32 | 16 KB × 8 | 8 KB × 4 | 每层 include 缓冲 |

宿主档这四项在 S135 才按实测抬上来：编译器要能编自己，而它自己的
`src/backend/arm/backend_arm.c` 一份就占 1.49 MB 源码 / 11.6 MB 汇编文本 /
16.9 MB 机器码。缓冲不够以前是**静默截断**（`xa_emit()` 只夹住写入、仍然计入
`pc`），现在 x86-64 汇编器在 pass1 算出总长后直接返回 `ARK_ASM_BUF_TOO_SMALL`(-2)，
`compiler.c` 把它报成"后端编码装不下 N 字节代码缓冲，请抬 `ARK_CODE_BUF_SIZE`"。
目标文件的两个表（符号、重定位）以前一个字节都不检查，现在也先算长度再拒绝。

三条不能乱动的硬墙：

- **`ARK_ASM_BUF_SIZE` ≥ 96 KB**：板上要自己编 `stdlib/src/arm/aeabi.c`，它的 `-O0`
  汇编是 92,259 B。缓冲不够时旧版本是**静默截断**（汇编器答 "unknown mnemonic P"），
  现在 `*_emit` 直接拒绝。
- **`ARK_SRC_BUF_SIZE` ≥ 32 KB**：同一份 `aeabi.c` 是 17,847 B，16 KB 档的回答是
  "input file is 17847 bytes, larger than the 16384-byte source buffer"。
- **`PP_BUF_SIZE` 必须装得下预处理后的整个 TU**：它以前溢出时**静默丢字节**（真实事故：
  `stm32f4xx_hal_gpio.c` 只产出 537 B 汇编、退出码 0），现在直接报
  "preprocessed output does not fit the N-byte PP_BUF_SIZE; ... refused" 并失败。

`RAMFS_SLOTS` / `RAMFS_SLOT_SIZE` 本轮才变成可覆盖的宏（原来写死在
`port/stm32/flash_fs_stm32.c` 里），这样 AXI 档才有得裁。

### 5.1 SDRAM 部署档（实测）

SDRAM 档不是"默认尺寸就够"，而是**必须显式给齐**：STM32 默认档是按 64 KB arena 定的，
连一个 HAL 单元都编不动。`tools/stm32_build_check.py` 的 `LAYOUTS["sdram"]` 里这 15 项
都是量出来的，不是向上取整：

| 宏 | 部署档 | 依据（实测） |
|----|--------|--------------|
| `ARK_POOL_SIZE` | 8 MB | 95 个 HAL/Core TU 的 arena peak 7,664 – 4,292,040 B；最贵 `stm32f4xx_ll_utils.c` 4.29 MB |
| `ARK_SRC_BUF_SIZE` | 512 KB | 最大源文件 `stm32f4xx_hal_fmpi2c.c` 267,050 B |
| `ARK_ASM_BUF_SIZE` | 1 MB | 单个 TU 的汇编文本 |
| `ARK_CODE_BUF_SIZE` | 256 KB | 机器码缓冲 |
| `ARK_OBJ_BUF_SIZE` | 64 KB | 单目标文件镜像 |
| `ARK_LINK_BUF_SIZE` | 64 KB | 链接输入（arena ≥ 2×） |
| `PP_BUF_SIZE` | 4 MB | `stm32f4xx_hal_gpio.c` 预处理后远超 256 KB（汇编 44,888 B） |
| `PP_INC_BUF` | 768 KB | `stm32f4xx.h` 预处理后 644,303 B |
| `PP_MAX_INC_DEPTH` | 16 | CMSIS 头链超过 8 层 |
| `ARK_LINK_MAX_SYMS` / `_RELOCS` | 4096 / 4096 | 链接符号/重定位表 |
| `ARM_MAX_SYMBOLS` / `_RELOCS` / `_GVARS` | 4096 / 4096 / 2048 | ARM 后端符号表 |
| `ARKCC_FEATURE_OPT_INLINE` | 1 | **保留内联**：裁掉它后 95 个 TU 里有 8 个与宿主 `-O2` 不同 |

`.ark_buf` 合计 **29,434,192 / 33,554,432 B（88%）**，代码 + 只读 378,768 B（18.1%），
普通 RW/ZI 86,244 B（29%，在另一块 288 KB SRAM1-3 上）。

arena 取 8 MB 而不是 4.5 MB：peak 4.29 MB 之外还要给 `--ipo` 这类"一次装多个 TU"的
用法留头；SDRAM 有 32 MB，把 arena 压到 4.5 MB 只能让 `.ark_buf` 从 88% 降到 76%，这点收益抵不上一次重量的风险。

**逐字节一致性**：用这套尺寸编出的宿主可执行文件（`-DARKCC_PROFILE_STM32_MIN` + 上表）
对 **95 个 HAL/Core TU** 做 `-O2` 对拍，去掉 `.file/.loc/.type/.size/.cfi_*` 行后
**95/95 完全相同**，最大 arena peak 4,292,040 B。板上编出来的汇编与工作站一致，
板端 bug 能在工作站复现。

### 5.2 裁掉的东西必须**拒绝**，不能静默降级（27/27 实测）

裁切的风险不是"编不过"——是"编得过但行为变了"。所以剖面裁掉的每一个优化都必须
**按名字拒绝**（诊断码 `C3900U`），而不是收下旗标然后悄悄什么都不做。

做法：拿同一份源码用**宿主 gcc** 加 `-DARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN`
（外加 `-DARKCC_BACKEND_X86_64=0 -DARKCC_BACKEND_RISCV32=0 -DARKCC_BACKEND_C=0`）
编出一个真二进制，然后逐个旗标试：

| 检查 | 结果 |
| --- | --- |
| `make` 全量宿主构建（默认档） | 0 error |
| STM32_MIN 剖面宿主构建 | 0 error，二进制可执行 |
| 27 个 `-fopt-*`（addr/bitmask/boolmat/branch/cbranch/cbz/cmat/coalesce/constcache/constcond/copyprop/deadpush/exit/frame/imm/litpool/live/pair/peep/prop/slotreg/**spill**/strength/volbar/voldmb/vreg/vstack） | **27/27 全部 `C3900U` 且报出旗标名** |
| 反过来：`constfold` / `dce` / `inline` / `regalloc` / `vectorize` 五个开关在剖面里**保留**（不在裁切表里） | 带旗标 `rc=0` |
| 同一个源文件，不带任何 `-fopt-*` | 退出码 0，正常产出 Thumb-2 汇编 |
| `make stm32-check`（armclang + 真实 scatter，两种布局） | 见 §4，全 PASS |

最后两行合起来才有意义：**旗标被拒 ≠ 编译器坏了**，不带旗标它照样把 `stm32f4xx` 那样的
代码编成正确的汇编。剖面构建顺带证明了一件与本轮缺陷相关的事：裁掉 `-fopt-live` 之后
后端仍会发高寄存器形态（`ADDS`/`SUBS` 的 32 位 `adds.w`/`subs.w`），这条编码路径与宿主
完全相同，所以 §16.3（`docs/VREG.md`）那条装配器两遍尺寸自检在三个平台上守的是同一件事。`tests/run_vreg_tests.py` 的第 6 项把其中 `-fopt-vreg` 这一条
固化成常规门禁（`-DARKCC_FEATURE_OPT_VREG=0` 构建必须拒绝该旗标、无旗标仍可编）。

#### 5.2.1 拼写错误同样必须报错（0.9.1-wip）

上面说的是"剖面里有、但被裁掉了"；反过来的情形过去是错的：**一个根本不存在的名字**被
静默收下、丢掉、照样编过（`./arkcc -fopt-bogus hello.c` 返回 0，产物与不带该旗标逐字节
相同）。`-fopt-*` 是本编译器自有家族——gcc 没有这种拼写——所以在这个家族里匹配不上任何
pass 的名字是**拼写错误**，不是外来旗标。

现在的行为：

| 输入 | 结果 |
| --- | --- |
| `-fopt-bogus` / `-fno-opt-bogus` / 光秃秃的 `-fopt-` | `C3900U`，回显用户原样写的那个 token，退出码 1，**不产出任何输出文件** |
| `-fopt-vreg -fopt-bogus`（好坏混着写） | 报的是 `-fopt-bogus`，不会把旁边那个合法旗标顶出来 |
| `-fbogus` / `-fvreg` / `-fno-strict-aliasing`（gcc 风格裸 `-fxxx`） | 仍然静默容忍，汇编与镜像**逐字节不变** |
| 27 个真 `-fopt-*` 逐个单用 | 全部 `rc=0`（反假阳性：表里打错一个字就会变成 `C3900U`） |

两条必须一起成立：**拒绝只针对本家族的拼写错误，不是把 gcc 命令行打回来**。实现上把
"记录未识别名"放在 `config_apply_args()`（配置层），"拒绝"放在 `main.c` 的 `-f` 兜底分支
（驾驶层），避免把名字表复制第二份。门禁 `tests/run_option_tests.py`（`make test-option`）
钉住上表全部四行，并自带反假绿：同一份测试跑旧二进制必须红（本轮实测 9 项 FAILED、新二进制
全绿）。顺带订正一处文档错拼：除法常数那条旗标是 `--divconst`，过去在 `IMM_FOLD` 与
`STRENGTH` 里被写成了 `-fopt-divconst`——按新规则那个拼写现在会被拒。

#### 5.2.2 单特性裁切必须自洽（0.9.1-wip，S52）

STM32_MIN 剖面是一整套裁切；`-DARKCC_FEATURE_OPT_<X>=0` 则是**只裁一个**。后者过去
是坏的，而且坏得安静：

| 裁切 | 修前的链接错误 |
| --- | --- |
| `-DARKCC_FEATURE_OPT_LIVE=0` | `undefined reference to lv_bit / lv_regs / lv_rw / lv_branch_kind / lv_ends_block` |
| `-DARKCC_FEATURE_OPT_SPILL=0` | `undefined reference to sp_reglist` |

根因是同一个错误：**辅助函数写在它"所属 pass"的 `#if` 里，调用者却写在别处**。
活跃性引擎 `lv_*` 的调用者不止 `-fopt-live`——`-fopt-remat`、`-fopt-ldhoist`、
`-fopt-stackframe`、`-fopt-deadins`、`-fopt-pushpop` 都在用；`sp_reglist` 是
`-fopt-spill` **和** `-fopt-pushpop` 共用的寄存器表读取器，而 pushpop 在 spill 被裁掉时
仍然在场。

**为什么没被早发现**：各个 pass 门禁里，「裁切构建」那一段写的是
`build_arkcc(...)` 失败就 `skip()`。于是一个编不过的配置被记成"不适用"，而不是红色。
本轮先修洞、再把这类检查改成硬失败。

修法用**派生宏**，不用"强制依赖"（后者会让"裁切后按名拒绝该旗标"失效，违背一键一义）：

| 派生宏 | 定义（`include/arkcc_config.h`） |
| --- | --- |
| `ARKCC_NEED_LV` | `PEEP \|\| COPYPROP \|\| LIVE \|\| ADDRFOLD \|\| REMAT \|\| LDHOIST \|\| STACKFRAME \|\| DEADINS \|\| PUSHPOP` |
| `ARKCC_NEED_SP` | `(SPILL && LIVE) \|\| PUSHPOP` |

`backend_arm.c` 里凡是**定义**被多个 pass 共享的辅助块（活跃性引擎 1615 行起、
`sp_popcount`/`sp_reglist`）的 `#if` 改成派生宏；`sp_reglist` 那一小块从 spill 块里
**搬出来**，独立包在 `#if ARKCC_NEED_SP` 里（搬移而不是扩大 spill 守卫：pushpop-only
构建不该把整段 spill pass 编进去）。

实测：

| 检查 | 结果 |
| --- | --- |
| 宿主 `make all`（默认档） | 0 error |
| **66 个** `ARKCC_FEATURE_*` 逐个 `-DX=0` 用 gcc 编译链接 | **66/66 OK**（OPT_* 全量 + IPO/MIR/OBJ_IR/PARTIAL_LINK/DWARF/MEMLINT/VLA/COMPLEX/FPU_HW/SIZEWEIGHT/TAILCALL/TAILMERGE/UNROLL/LICM/TRIGRAPH/UNUSEDRESULT/CONST_GLOBAL/SCATTER/WCHAR） |
| `make test-crop`（`tests/run_crop_tests.py`） | 全绿 |

门禁钉住四件事：①裁切构建**链接成功**（不再 `skip`）；②被裁掉的旗标**按名拒绝**
（`C3900U`，且回显旗标名）——注意 live 裁切会级联带走 `-fopt-spill` 与
`-fopt-coalesce`（配置里这两个本来就定义在 live 之上），三条都断言；③**OFF IS OFF**：
不带旗标时裁切构建与完整构建对同一份源码写出**逐字节相同**的汇编（合成夹具 + 一个真实
HAL TU），共享旗标集先"按名剔除"——裁切构建拒绝的旗标在两侧都不给，比较才落在裁切
构建真正拥有的开关上；④反假绿：完整构建**接受**这四个旗标。

### 5.3 三个平台的验证状态（如实）

| 平台 | 怎么验的 | 状态 |
| --- | --- | --- |
| Windows 宿主（UCRT64 gcc 16.2，见 §2.1） | `make` + 95 个门禁目标 + 95 TU 对拍 | **已验**（2026-12-10 全量退出码 0，仅 conv_strtod 跳过） |
| STM32H743（armclang + armlink + 真实 scatter） | `make stm32-check`，sram / sdram 两种布局 | **已验**（§4） |
| Linux 宿主 | 本机没有可用的 Linux 环境（WSL 无发行版、无 clang/docker/`arm-none-eabi-gcc`） | **未验**，只做了 §3 的三条静态核对 |

Linux 那一格不写成"应该能跑"：`port/host/*.c` 共 154 行、只 `#include <stdio.h>` 系的
头，`Makefile` 非 Windows 分支只换产物名/RM/空设备，所以**预期**与 Windows 相同；
但"预期"不是"跑过"，拿到 Linux 机器时请 `make && make test` 复核。

---

## 6. 门禁在防什么

`tools/stm32_build_check.py` 的两类检查，都是"能编译 ≠ 跑得起来"：

1. **每个 TU 都编过**（34 个文件，`armcc`/`armclang` 的方言差异会在这里暴露——
   本轮就抓到一个：`port/stm32/platform_stm32.c` 用的是 `__value_in_regs` 关键字，
   armclang 与 gcc 都不认，现在按编译器分三支展开）。
2. **链接进真实内存**：scatter 里写死 region 大小，超了 armlink 直接报
   `L6220E ... exceeds limit`。这就是"板子装不下"的机器判定，而不是注释。

另外两条断言容易被忽略：

- `the arena is not loaded as initialised data`：`.ark_buf` 的零字节不许进 flash 镜像
  （在 SDRAM 布局里靠 `UNINIT`）。
- `ordinary .data/.bss fits SRAM1-3`：真正的 RW/ZI 在无 SDRAM 回退档只有 30,944 B（SDRAM 档 86,244 B），但它在
  **另一块** 288 KB 的 SRAM1-3 上，不能拿 AXI 的余量去抵。

`tests/run_buffer_tests.py` 现在也盯 `PP_BUF_SIZE`（4 KB 档必须**拒绝**而不是截断），
加上原有的 arena/源/汇编/链接缓冲案例共 10 项。

工具链不存在时门禁打印 `SKIP` 并返回 0——**"没有交叉工具链"不是"通过"**，
所以它把结论写在屏幕上，而不是悄悄过关。要指定路径：

```sh
python tools/stm32_build_check.py --layout both \
    --armclang /path/to/armclang --armlink /path/to/armlink --fromelf /path/to/fromelf
```

---

## 7. 没做的

- `make stm32`（arm-none-eabi-gcc 路径）仍然保留，但**本机没装 gcc 交叉工具链**，
  本轮没有验证过；已验证的是 armclang 路径。两者源码集相同，差别只在链接器脚本
  （`.sct` vs `.ld`）。
- 无 SDRAM 档能编多大的 TU，现在有定量答案：它**编不动任何 HAL 单元**。第一道墙是
  `ARK_SRC_BUF_SIZE`（32 KB vs `stm32f4xx_ll_adc.c` 的 42,704 B）和 `PP_INC_BUF`
  （8 KB vs `stm32f4xx_hal_gpio.c` 触到的 12,683 B 头文件），过了这两道还有 arena 墙
  （95 个 TU 的 peak 7,664–4,292,040 B，多数远超 64 KB）。它能编的是 ≤1 KB 的纯应用 TU：
  `examples/hello.c`（162 B 源）peak 10,816 B、`tests/stm32_board/tmp_pai.c`（422 B）
  peak 63,344 B（几乎顶满 64 KB）。**AEABI 自举必须走 SDRAM 档**：
  `stdlib/src/arm/aeabi.c`（17,351 B 源）需要 495,728（`-O0`）/ 496,032（`-O2`）B arena。
- AXI 档没有把 `.ark_buf` 拆到 SRAM1-3 的富余空间（那里只用了 10%）。真要更宽，
  应该按访问频率分段，而不是继续挤 AXI。
