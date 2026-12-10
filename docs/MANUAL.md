# Ark C Compiler 使用手册

[English](MANUAL.en.md) | 中文

> 版本：v0.8.3
> 读者：嵌入式开发者、编译原理学习者，以及任何希望在 STM32 上运行"自举 C 编译器"的人
> 作者：Ark C Compiler 项目组

---

## 目录

1. [项目概述](#1-项目概述)
2. [快速上手](#2-快速上手)
3. [命令行参考](#3-命令行参考)
4. [支持的 C 语言特性](#4-支持的-c-语言特性)
5. [多后端架构](#5-多后端架构)
6. [在 Windows 上测试](#6-在-windows-上测试)
7. [STM32H743 + Keil MDK 工程](#7-stm32h743--keil-mdk-工程)
8. [代码组织与移植指南](#8-代码组织与移植指南)
9. [扩展开发指南](#9-扩展开发指南)
10. [标准库子集](#10-标准库子集)
11. [常见问题](#11-常见问题)
12. [已知限制](#12-已知限制)
13. [附录 A：内部数据流](#附录-a内部数据流)
14. [附录 B：术语表](#附录-b术语表)
15. [附录 C：源码与文档编码规范](#附录-c源码与文档编码规范)
16. [附录 D：armcc5 工具链与 MDK 构建详解](#附录-darmcc5-工具链与-mdk-构建详解)

---

## 1 项目概述

**Ark C Compiler**（简称 `arkcc`）是一款用 C99 编写的极简 C 语言编译器。当前版本 v0.8.3 覆盖了 ARM Compiler 5（armcc）常用扩展中的 98% 以上（仅缺 C++ 模式与高级优化）。设计目标：

- **嵌入式自举**：编译器本身能在 STM32H743 等 Cortex-M7 微控制器上 **原生** 运行，从外部 SPI Flash 读取 `.c` 源码，就地生成机器码，然后直接跳转执行。`port/stm32/main_stm32.c` 提供了独立入口，构成"编译-链接-执行"的完整闭环，无需任何 PC 侧工具链。
- **多后端**：核心前端只产生与目标无关的栈式虚拟机中间代码（IR），后端可以在 `arm` / `x86_64`（SysV AMD64）/ `x86`（i386 cdecl）/ `riscv32` / `c` 之间自由切换。`x86_64` 曾经只是 `x86` 的别名，现在是独立后端（详见 [X86_64_BACKEND.md](X86_64_BACKEND.md)）。
- **易于扩展**：各层（lexer/parser/sema/irgen/codegen/asm/linker）独立成文件，添加关键字、AST 节点或目标平台都有清晰的扩展点。
- **易于在 Windows 上测试**：内置的 `c` 后端把 IR 翻译回可读的 C 代码，可直接用主机 gcc 编译执行，无需模拟器或真实硬件。

### 1.1 整体流水线

```
   source .c
      |
      v
+----------+    +--------+    +--------+    +--------+
| preproc  |--> | lexer  |--> | parser |--> |  sema  |
+----------+    +--------+    +--------+    +--------+
                                                |
                                                v
                                            +--------+
                                            | irgen  |
                                            +--------+
                                                |
                                                v
                   backend = arm | x86_64 | x86 | riscv32 | c
                                                |
                                                v
                           +---------------+--------------+
                           |    emit_asm   |  assemble    |  link
                           +---------------+--------------+
                                                |
                                                v
                                  .S(汇编)/.bin(机器码)/.gen.c
                                                |
                                                v （STM32 上：直接跳转到机器码执行）
```

ARM 后端流水线还包括：CPU 选择（`-mcpu`/`--cpu`，影响指令集与默认对齐）、Scatter 描述文件解析（`src/scatter.c`）、TLS 段生成（`.tbss`/`.tdata`）以及完整的 DWARF 调试段输出（`.debug_info`/`.debug_abbrev`/`.debug_line`）。

### 1.2 目录一览

```
ark c compiler/
├── include/                  公开头文件（前端 + 后端接口 + cpu.h + scatter.h）
├── src/                      编译器核心（与目标无关的前端 + cpu.c + scatter.c）
│   └── backend/              所有后端
│       ├── registry.c        后端注册表
│       ├── arm/              ARM Cortex-M Thumb-2 后端
│       ├── x86_64/           两个 x86 后端：i386 cdecl（x86）+ SysV AMD64（x86_64）
│       ├── riscv32/          RV32I GAS 后端
│       └── c/                主机测试后端（IR -> C）
├── stdlib/                   编译器自带的极简标准库
│   ├── include/              头文件（stdint/string/stdio/math/setjmp 等）
│   └── src/                  可选的实现源码
├── port/
│   ├── host/                 PC 平台抽象（stdio）
│   └── stm32/                STM32 平台抽象（HAL UART + W25Q + main_stm32.c 自举入口）
├── examples/                 80 个测试样例（.c；回归脚本运行其中 75 个）
├── mdk/STM32H743_ArkCC/      Keil MDK 工程（STM32H743VIT6）
├── arkcc.cfg                 默认运行时配置（INI 格式）
├── Makefile                  主机构建脚本
├── docs/MANUAL.md            本手册
└── README.md                 项目简介
```

---

## 2 快速上手

### 2.1 环境准备（Windows）

1. 安装 **MSYS2** 或 **MinGW-w64**，确保 `gcc` 在 PATH 中：
   ```powershell
   gcc --version
   ```
2. 可选：**STM32 嵌入式部分** 需要 **Keil MDK-ARM 5.36+**，可选 ST-Link 调试器与 STM32H743 开发板。

### 2.2 三分钟构建 + 测试

```powershell
cd "<ark-cc-repo-path>"

# 1. 构建 arkcc 本身
make
# 等价于：gcc -Wall -Wextra -O2 -std=c99 -Iinclude -Istdlib/include `
#         src/*.c src/backend/*/*.c port/host/*.c -o arkcc.exe

# 2. 运行一个样例（输出 Thumb-2 汇编）
.\arkcc.exe examples\hello.c -target arm -S

# 3. 使用 c 后端跑完整测试集（推荐）
powershell -ExecutionPolicy Bypass -File examples\run_tests.ps1
```

运行测试脚本时，每个样例会：
1. 用 `-target arm -S` 检查 ARM 后端不崩溃；
2. 用 `-target c -S` 生成 `*.gen.c`；
3. 用主机 gcc 编译并运行 `*.gen.exe`，检查退出码。

输出形如：
```
[arm] hello.c
[c]   hello.c   exit=42
[arm] arith.c
[c]   arith.c   exit=900
...
```

**71 个断言用例全部通过、4 个用例跳过 C 后端运行、0 失败**（跳过的 4 个是 ARM 专属：内联汇编 2 个、STM32 硬件访问 2 个；脚本只对它们做 ARM 发射检查，**不计入 pass**）。每个样例头部的 `Expected exit code` 由脚本解析后与真实退出码比对，不匹配即判失败。

### 2.3 编译自己的 .c 文件

新建 `myprog.c`：
```c
int factorial(int n) {
    if (n <= 1) return 1;
    return n * factorial(n - 1);
}
int main(void) {
    return factorial(6);
}
```

编译并运行：
```powershell
.\arkcc.exe myprog.c -target c -S -o myprog.gen.c
gcc myprog.gen.c -o myprog.exe
.\myprog.exe; echo $LASTEXITCODE   # 应输出 720
```

---

## 3 命令行参考

```
arkcc <file.c|file.s> [options]
```

### 3.1 通用选项

| 选项 | 说明 |
| --- | --- |
| `-o <file>` | 输出文件；未指定时默认为 `<input>.bin`（机器码）或 `<input>.gen.c`（c 后端 + `-S`） |
| `-S` | 只输出文本汇编/源码，不做汇编与链接 |
| `-c` | 只编译不链接，产出 `.ark_obj`（ARKOBJ2 容器）。C 源与 `.s/.S/.asm` 汇编源走同一条路径 |
| `-E` | 只做预处理；输出带 `#line` 行标记（进文件 / 返回父文件 / 死区 ≥6 行时各一处），见 `docs/PP_MARKERS.md` |
| `-link a.o b.o` | 链接多个 `.ark_obj`；任一对象带 `.data/.bss` 时做 SRAM 窗口重叠检查，重叠即报错不产出 |
| `-target <name>` | 选择后端：`arm`（默认）、`x86_64`、`x86`、`riscv32`、`c`。别名：`amd64`/`x86-64` → `x86_64`；`i386`/`i686`/`x86_64-msvc`/`x86-msvc` → `x86` |
| `-I <dir>` | 添加额外的 `#include` 搜索路径（可多次使用） |
| `-v` | 详细模式：打印每一阶段耗时与输出大小 |
| `-O0/-O1/-O2` | 优化等级（0=无，1=基本常量折叠 + DCE，2=激进优化 + 内联） |
| `-g` | 输出 DWARF 调试信息，等价 `--dwarf2`；要 v3 需再加 `--dwarf3` |
| `-config <file>` | 加载 INI 配置文件（默认 `arkcc.cfg`） |
| `-f<feature>` / `-fno-<feature>` | 启用/关闭特性（vla/complex/wchar/trigraph/fpu/dwarf/opt-inline/opt-dce/opt-constfold/...） |
| `-Wno-unused` | 抑制未使用警告 |
| `--list-backends` | 列出所有可用后端 |
| `--diag_style <arm\|gnu\|ide\|modern>` | 诊断排版：`arm`（默认，同 armcc 默认）、`gnu`、`ide`（uVision 的 `文件(行,列) : error 码: 消息` 风格）或 `modern`（clang 形状，别名 `clang`） |
| `--diag_suppress=<n>[,<n>]` | 抑制指定码的诊断（同 armcc：非数字或越界码静默忽略；无值时报 `C3901U`） |
| `--diag_remark=<n>[,<n>]` | 与 `--diag_suppress` 不可区分（实测 armcc 亦然），复用同一套抑制位 |
| `--diag_error=<n>[,<n>]` | 把指定码升级为 error；`-D` 后缀仍按该码的内在类别保留 |
| `--diag_warning=<n>[,<n>]` | 接受但无操作（实测 armcc 对同一条 error 也无任何可观察变化） |
| `--errors <file>` | 把整条诊断流写入文件，而不是 stderr |
| `-h`, `--help` | 显示帮助 |

### 3.2 目标 CPU 选择

| 选项 | 说明 |
| --- | --- |
| `-mcpu <name>` | 选择 Cortex-M3/M4/M7/M33 等；影响指令集与默认对齐 |
| `--cpu <name>` | armcc 风格的同义词 |
| `--thumb` | 强制 Thumb 模式（Cortex-M 默认） |
| `--arm` | 强制 ARM 模式 |
| `--fpu <type>` | `soft`（软浮点）/ `hard`（硬件 FPU，VFP） |

CPU 选择的实现位于 `include/cpu.h` + `src/cpu.c`，会根据 CPU 名字自动设置相应预定义宏（如 `__TARGET_ARCH_7_M`、`__TARGET_ARCH_7E_M`、`__TARGET_FPU_VFP`）。

**双精度 FPU 只跟 `-mcpu` 走**：`Cortex-M7` 的 FPU 是 VFPv5-**D16**（有双精度），
M4/M33 只有单精度。传 `-mcpu Cortex-M7` 时，`double`↔`float` 的隐式转换直接发
`VCVT.F64.F32` / `VCVT.F32.F64`；不传（或传 M4/M33）时编译器走保守路径，发
`BL __aeabi_f2d` / `BL __aeabi_d2f`，**这两个符号必须由运行库提供**（libgcc 或等价实现）。
在只有单精度硬件、又没有链接 libgcc 的裸机小程序里，后者就是链接期的
`unresolved symbol "__aeabi_f2d"`——此时正确做法是明确告诉编译器目标 CPU，而不是去补软浮 helper。
（这一条曾经是缺陷：`-mcpu` 算出的开关在后续初始化里被清零，`-mcpu Cortex-M7` 看着被接受、
实际仍发 `__aeabi_f2d`。已修复，另见本章 Q5。）

### 3.3 依赖生成

| 选项 | 说明 |
| --- | --- |
| `-MMD` | 生成 `.d` 依赖文件（行为与 gcc 一致） |
| `--depend` | 同 `-MMD` |
| `-MF <file>` | 指定依赖文件名 |

### 3.4 分段与代码生成

| 选项 | 说明 |
| --- | --- |
| `--split_sections` | 每函数一段（`.text.<fn>`），有助于链接器剔除死代码 |
| `-ffunction-sections` | 同 `--split_sections` |

### 3.5 语言兼容性选项

| 选项 | 说明 |
| --- | --- |
| `--dollar` | 允许标识符中包含 `$` |
| `--enum_is_int` | 强制枚举底层类型为 `int` |
| `--signed_chars` | `char` 默认有符号 |
| `--unsigned_chars` | `char` 默认无符号 |
| `--wchar16` | `wchar_t` 为 16 位 |
| `--wchar32` | `wchar_t` 为 32 位 |

### 3.6 DWARF 调试版本

| 选项 | 说明 |
| --- | --- |
| `--dwarf2` | 输出 DWARF v2 调试段 |
| `--dwarf3` | 输出 DWARF v3 调试段 |

### 3.7 常见命令组合

| 目标 | 命令 |
| --- | --- |
| 快速检查词法/语法是否正确 | `arkcc x.c -target c -S -o /dev/null` |
| 调试 IR -> 汇编翻译 | `arkcc x.c -target arm -S` |
| 生成主机可运行的可执行文件 | `arkcc x.c -target c -S -o out.c && gcc out.c -o out` |
| 生成 Cortex-M7 + 硬件 FPU 代码 | `arkcc x.c -target arm -mcpu=cortex-m7 --fpu=hard -S` |
| 输出 DWARF v3 调试信息 | `arkcc x.c -target arm -g --dwarf3 -S` |
| 每函数一段（便于死代码剔除） | `arkcc x.c -target arm --split_sections -S` |
| 生成 Makefile 依赖 | `arkcc x.c -MMD -MF x.d` |
| 写入 STM32 W25Q 供执行 | `arkcc x.c -target arm -o /app/main.bin`（再用主机工具写入 Flash） |

---

## 4 支持的 C 语言特性

本节以 ISO/IEC 9899:1999（C99）为参照，列出 v0.8.0 编译器实际支持的内容。编译器实现了完整的 C99 集合，并覆盖了 98% 以上的常用 armcc 扩展；另有六个 C11 关键字
（`_Static_assert` / `_Alignof` / `_Alignas` / `_Generic` / `_Thread_local` / `_Atomic`）见 4.9。

### 4.1 类型系统

| 分类 | 支持 | 备注 |
| --- | :---: | --- |
| `void` `char` `short` `int` `long` `long long` | 是 | `int` 为 32 位，`long long` 为 64 位 |
| `signed` / `unsigned` 修饰符 | 是 | sema 会区分有符号/无符号；`--signed_chars`/`--unsigned_chars` 控制 `char` 默认符号性 |
| `_Bool` / `<stdbool.h>` 中的 `bool/true/false` | 是 | |
| `float` / `double` / `long double` | 是 | ARM 后端支持硬件 FPU（VFP）或 `__aeabi_f*`/`__aeabi_d*` 软浮点桩；`double` 为真正的 64 位精度 |
| `_Complex` / `_Imaginary` | 是 | `_Complex double`/`_Complex float` 直传给 gcc（`sizeof(_Complex double)==16`） |
| 一维/多维数组 | 是 | 维度允许常量表达式 |
| 指针、多级指针 | 是 | |
| 函数指针 | 是 | 完整的语法与调用支持 |
| `struct` / `union` | 是 | 字段偏移、`.`/`->`、位域（真正按位打包）、柔性数组成员、匿名 struct/union 字段提升 |
| `enum` | 是 | 视为一组 int 常量；`--enum_is_int` 强制 int 底层类型 |
| `typedef` | 是 | 包含递归 typedef |
| 类型限定符 `const` `volatile` `restrict` | 是 | 解析并用于语义分析 |
| 存储类 `static` `extern` `auto` `register` | 是 | `static/extern` 影响链接；函数内 `static` 具有持久生命周期 |
| `inline` | 是 | 解析（作为提示） |
| `__thread`（TLS） | 是 | 线程本地存储，输出 `.tbss`/`.tdata` 段（散列加载路径） |
| `_Thread_local`（C11 TLS） | 是 | 与 `__thread` 同一套存储位（`0x10000`），另加 C11 6.7.1p4 的存储类校验；平铺裸镜像里等价于普通 `.data`/`.bss`，语义边界见 4.9 |
| 强制类型转换 `(type)expr` | 是 | |
| `sizeof(type)` / `sizeof expr` | 是 | 编译期求值；`sizeof` 作用在 VLA 变量上时改为运行期读声明处的字节数 |
| VLA 可变长度数组 | 是 | `int a[n]` 运行期 VLA，通过 `IR_ALLOCA` 在栈上分配；向上取整对齐：ARM / x86_64 取 8，RV32I 取 16（psABI 要求每次调用前 sp 16 字节对齐）。RV32I 的函数只要含 `IR_ALLOCA`，尾声就先 `sub sp, s0, frame_size` 把 sp 重建回固定帧底再弹帧，否则 `return` 会从错位处读 `ra`/`s0`。门禁：`tests/run_rv_alloca_tests.py --rv-as <bin>` |
| `__packed` 非对齐访问 | 是 | 逐字节 load-and-stitch，1/2/4/8 字节全覆盖（ARM 与 RV32I）。8 字节即 `long long`/`double`：先装配低字压栈、再装配高字压栈，与对齐路径的入栈顺序一致。门禁：`tests/run_rv_packed_tests.py --rv-as <bin> [--arm-as <bin>]` |

#### 4.1.0 VLA（可变长度数组）支持边界

0.8.7 把 VLA 从"一维能跑就行"收成一张明确的支持表：凡是做不到的形态一律**编译期报错**，
不给静默错答案。旧版本放过去的 5 类缺陷是：`int a[2][n]` 只按 `n*4` 分配（越界写）、
`sizeof(VLA)` 答指针大小 8、`int (*p)[n]` 运行期崩、VLA 形参的长度表达式泄漏到下一个局部
声明、长度表达式的 `double -> int` 转换被跳过导致分配 0 字节。

| 形态 | 结果 |
| --- | :---: |
| `int a[n]`（块作用域，最外层维变长） | 支持 |
| `int a[n][4]`（外层变长 + 任意内层常量维） | 支持 |
| `sizeof a`（`a` 是 VLA 变量） | 支持，取**声明处**算出的字节数 |
| `int f(int n, int a[n])` 形参 | 支持，退化为普通指针（`sizeof` 为指针大小） |
| `int a[2][n]`（内层维变长） | 拒绝 |
| `int (*p)[n]` / `int a[][n]`（指向 VLA 的指针 / 行变长） | 拒绝 |
| 文件作用域 `int g[n]` | 拒绝 |
| `sizeof(double[n])`（类型名形式） | 拒绝 |
| 块作用域 VLA `typedef` | 拒绝 |

运行时字节数保存在 VLA 声明时额外分配的栈槽里：`MUL` 算出总数后先 `STORE` 进该槽，
再 `ALLOCA` 拿缓冲，`sizeof` 直接读这个槽。因此它回答的永远是"声明那一刻的字节数"，
即使长度变量之后被改也不再变，并且与 `IR_ALLOCA` 实际拿到的量一致。
x86-64 / i386 双跑门禁有 3 条用例与 5 条拒绝用例（`docs/X86_64_BACKEND.md` §7）。

### 4.1.1 结构体布局：与 armcc 对齐的四条口径

门禁 `tests/run_layout_tests.py`（`make test-layout`，46 个检查）把 `sizeof`/`offsetof`、打包后的
字节镜像、位域取值、`#pragma pack` 作用域、`static` 全局用 `sizeof` 初始化的值一次性钉住：每个用例
都编译成 ARM 镜像在模拟器上跑，返回的是**程序自己算出来的数字**，不是编译器打印的对照表。

- **oracle 是 armcc 5.06，不是宿主 gcc**：判据来自 `D:/Keil_v5/ARM/ARMCC/bin/armcc.exe` 编译
  `char sz_N[sizeof(struct N)];` 后用 `fromelf -s` 读出的符号尺寸。宿主 MinGW gcc 4.8 **完全忽略**
  `struct` 上的 `__attribute__((packed))`（同型例子里仍给 8 字节，而 `#pragma pack` 生效），拿它当
  参照会让每一个打包用例都"通过"一个错布局。
- **普通成员**：自然对齐 + 末尾按最大成员对齐上取整。`union` 也按最大成员对齐上取整——位域成为
  最大成员之后旧实现直接返回 `t->size`，`union {unsigned a:4; unsigned char c;}` 会答 2（armcc 是 4）。
- **`#pragma pack(n)` 位置敏感**：只有出现在 `struct` 之前才作用于它；`pack()` 恢复、`pack(1)` 直接设、
  `pack(push,n)`/`pack(pop)` 与嵌套 push 都支持。此前是"整份文件最后一次 pragma 说了算"，
  `#pragma pack(1) struct A{...}; #pragma pack() struct B{...};` 会把 B 也压紧（5 而不是 8）。
- **`__packed` 前缀与 `} __attribute__((packed))` 会重排已解析的字段**：不只是改对齐值，
  `type_struct_repack()` 把字段列表按当前 packed 状态**重放**一遍，`__packed struct {char c; int i;}`
  因此是 5；此前每个字段偏移都停在自然位置（8）。
- **位域两套模型（armcc 实测）**：没有 pack 时位域落在**声明类型的容器**里且不得跨容器边界，放不下
  就移到下一个容器边界；容器起点是上一个成员的结束处，**不**填充到容器边界
  （`struct {char c; unsigned a:4; unsigned b:12;}` 是 4 字节，位域在 bit 8..23）。有 `#pragma pack(n)`
  或 `__packed` 时位域是**纯位流**：无容器、无跨边界限制
  （`__packed {unsigned a:4; unsigned b:12;}` = 2，`__packed {char c; a:4; b:12;}` = 3，
  `#pragma pack(2) {unsigned a:20; unsigned b:20;}` = 6）。
- **`:0` 分隔符**：无 pack 时把下一个位域推到下一个**容器**边界（`{a:4; :0; b:4}` = 8），packed 时
  只推到下一个**字节**（`= 2`）。分隔符不在字段列表里，所以它被单独记在 `Type.bf_breaks`
  （`BfBreak` 节点记"它出现在第几个成员之前"）里，`type_struct_repack()` 重放时按同样的位置补回去；
  否则 `__packed` + `:0` 会静默算出 1 而不是 2。
- **表示方式**：`IR_LOAD_FLD`/`IR_STORE_FLD` 都在一个 32 位窗口里做"读-移位-写回"，窗口取
  `offset = max(0, ceil((P + width - 32)/8))`、`bit_offset = P - 8*offset`，保证
  `bit_offset∈[0,31]` 且 `bit_offset+width≤32`。packed 布局下这个窗口可以非对齐：ARMv6-M 的
  `LDR`/`STR` 允许非对齐单字访问，写回时把刚读到的邻位原样写回，因此不会破坏同字节的其它位域。
- **位域的具体读写落点**：`s.b++` 曾经走通用左值路径（按 `type_size` 整字读改写），步长加在
  整个存储字上，`struct S { unsigned a:4; unsigned b:5; int c:6; }` 里 `s.b++` 会**同时**把 `s.a`
  加 1。现在 `++`/`--` 的操作数是位域 `AST_MEMBER` 时改走 `IR_LOAD_FLD`/`IR_STORE_FLD`。难点在
  栈契约：`IR_STORE_FLD` 恰好消费 `[addr, value]` 两个字且**不压栈**，所以表达式结果只能垫在这两个
  字**之下**——后缀式先 `SWAP` 把旧值垫底，前缀式自增后再 `SWAP` 垫新值；两条路都要**第二次读同一
  存储单元**补上算术操作数（地址只求值一次）。四个后端（ARM / C / RV32I / x86-64）现在共用同一份
  契约；x86-64 原来既 `push` 结果（破坏栈平衡）又只保留字段**下方**的位（把上方邻接字段清零），
  `IR_LOAD_FLD` 还忽略了 `aux` 的 `0x100` 符号标志（`int c:6` 读回整个存储字），一并修掉。
- **窄化转换会重新扩展**：`(unsigned char)`/`(unsigned short)` 这类**同宽或更宽的目标类型**以前不进
  `IR_TRUNC`，于是 `char c = 0xAA; return (unsigned char)c;` 答 −86（应为 170）、
  `(unsigned short)c` 答 −86（应为 65450）。现在只要符号性变了就走同一条窄化/重扩展指令。

### 4.1.2 复合字面量、逆序下标与转型改变步长

门禁 `tests/run_complit_tests.py`（`make test-complit`，12 个用例 15 个检查，其中 3 个是"故意写错期望必须
被拒"的防假绿自检）钉住下面六条，每个用例都在 ARM 模拟器上跑、返回程序自己算出来的数字。

- **复合字面量有自己的类型**：`((struct S){5, 6}).b` 以前读 offset 0 的值（`.a` = 5）。sema 没有
  `AST_COMPOUND_LITERAL` 分支，落到 default 里把节点重新标成 `int`，于是 `.b` 在"int"里查成员查不到、
  按 offset 0 读；同一类错答案还波及数组步长与转型判定。
- **`(int[]){1, 2, 3}` 从初始化器补齐尺寸**：C99 6.5.2.5p1 规定不写长度的数组由初始化器定长，
  `sizeof((int[]){1,2,3})` 因此是 12；此前类型停在 incomplete（size 0），尺寸按 1 个元素算，答 4。
  带指定下标（`(int[]){[2]=7}`）时取 `max(index)+1`。
- **复合字面量是后缀表达式**：C99 里它是 postfix-expression，所以 `((int[]){1,2,3})[2]`、
  `(struct S){3,4}.b` 是合法的。以前解析器拿到 `{...}` 就直接返回，`.b` / `[2]` 没人消费，
  报 `expected a )`；现在返回前先走一遍后缀算符循环。
- **转型改变指针步长**：`char *q = (char *)&a[1] + 4;` 的 `+4` 是 4 个**字节**。地址计算器
  （`addr_value`）以前把操作数自己的类型原样往上抛，`+4` 被乘成 `4*sizeof(int)`，`q` 落到 `a[5]`；
  全局初始化器因此读回越界的值。现在 `AST_CAST` 用转换后的目标类型做步长。
- **数组只在取值处退化成指针**：`&g[1] + 1` 的步长是一个元素、`&arr + 1` 的步长是**整个数组**。以前
  `addr_value` 对全局数组把 `int[4]` 原样转发，`&g[1] + 1` 这类全局初始化器被按 `sizeof(int[4])`
  放大；现在数组走 `type->base` 退化，`&arr` 仍经 `addr_lvalue` 保留数组类型。
- **`2[arr]` 是合法写法**：C11 6.5.2.1p2 把 `E1[E2]` 定义为 `*((E1)+(E2))`，两个操作数哪个是指针都行。
  两条下标生成路径以前直接假定 `arr[idx]` 的形状，`2[arr]` 会把**地址**乘上元素大小再加标量，
  落到野地址；现在先交换再算。

### 4.1.3 K&R 老式函数定义

门禁 `tests/run_knr_tests.py`（`make test-knr`，5 个运行用例 + 3 个「必须被拒」的用例 + 3 个防假绿自检）。

- **标识符列表形式**：`int add(a, b) int a; int b; { return a + b; }` 是 C89 6.5.1 的定义写法，
  C99 里仍合法（obsolescent，C23 才删除）。以前解析器在这里报 `expected param type` /
  `expected a ")"`，等于把一个合法的 C99 程序拒之门外。
- **形参类型在声明列表里**：类型不在声明符中，而是跟在 `)` 之后的一组普通声明里（`int a, b;`
  这种多个声明符也算）；列表里没被声明的形参按 C89 就是 `int`。所以参数名只能先记下来，等读到
  声明再补类型——`parse_param_list` 记名字，`knr_parse_decl_list` 读声明并定类型。
- **只在定义里合法**：`int f(a, b);` 这种「有名字没类型」的原型是约束违例。以前不会走到这里，
  现在**报错**而不是悄悄变成无参原型——后者会改变每个调用点的实参转换，是错答案而不是少特性。
  同一判断放在 typedef 的函数类型尾、嵌套声明符与块作用域声明三处，一处不漏。
- **名字必须对得上**：声明列表里出现不在标识符列表里的名字、或同一个形参声明两次，都报错；
  数组/函数形参照样退化成指针（与原型一致）。

### 4.2 字面量

| 形式 | 示例 | 支持 |
| --- | --- | :---: |
| 十进制整数 | `42` | 是 |
| 八进制 | `0755` | 是 |
| 十六进制 | `0xFF` | 是 |
| 整数后缀 | `42u 42L 42ull` | 是 |
| 字符 | `'a' '\n' '\xFF' '\0'` | 是 |
| 字符串 | `"hello\n"` 支持相邻拼接 | 是 |
| 浮点 | `1.5 1.5e-3 .5 2.0f` | 是 |
| 宽字符 / 宽字符串 | `L'a' L"..."` | 是（`--wchar16`/`--wchar32` 切换宽度） |

整数字面量的类型按 C99 6.4.4.1p5 的两张候选表选：**十进制**拼写（`42`、`42L`）不带 `u` 时逐级
取 `int → long → long long`，永不变成无符号；**八进制/十六进制**（`0xFF`、`0755`）按位模式
取 `int → unsigned int → long → unsigned long → long long → unsigned long long`。`Token.lit_dec`
记录拼写形态，选型在 `parser.c` 的 `int_literal_type()` 一处完成。

这条表是补丁级别的关键：没有它，`unsigned` 后缀被一律映射成 `unsigned int`，于是
`4300000000u` 被静默截成 `0x004CA300 = 5032704`，`x != 4300000000u` 对任何 `x` 都为真。

### 4.3 运算符

| 分类 | 支持 |
| --- | :---: |
| 算术 `+ - * / %` | 是 |
| 比较 `== != < > <= >=` | 是 |
| 逻辑 `&& \|\| !`（短路求值） | 是 |
| 位运算 `& \| ^ ~ << >>` | 是 |
| 赋值 `=` 及全部复合赋值 `+= -= *= /= %= &= \|= ^= <<= >>=` | 是 |
| 自增自减 `++ --`（前缀 + 后缀） | 是 |
| 三目 `?:`（含结构体/联合体结果：C99 6.5.15p6 说它是**值**不是左值，编译器把它物化到一个临时对象） | 是 |
| 逗号 `,`（表达式上下文中） | 是 |
| 取地址 `&` / 解引用 `*` | 是 |
| 成员访问 `.` / `->` | 是 |
| `sizeof` | 是 |

### 4.4 语句

| 语句 | 支持 |
| --- | :---: |
| 表达式语句、声明语句 | 是 |
| `if / else` | 是 |
| `while / do-while / for` | 是 |
| `switch / case / default` | 是 |
| `break / continue / return` | 是 |
| `goto` + 标签 | 是 |
| 块内任意位置声明（C99 放宽） | 是 |
| `for (int i = 0; ...; ...)` 中声明 | 是 |

### 4.5 函数

| 特性 | 支持 |
| --- | :---: |
| 定义、声明、调用、递归 | 是 |
| 参数超过 4 个 | 是（多余的进栈，严格 AAPCS） |
| 函数原型与参数个数检查 | 是 |
| 变参 `...` | 是（四个后端都支持：ARM / RV32I 用 4 字节字槽，C / x86_64 用 8 字节槽位，见 §后端与「变参」条目） |
| 函数指针调用 | 是 |
| 间接调用的实参转换 | 是（C99 6.5.2.2p7 对**所有**调用生效，不只是直接调用） |

直接调用一直把实参 `sema_implicit_cast` 到形参类型，间接调用（`fp(x)`、`(*fp)(x)`、`_Generic`
或条件表达式选出的设计符）曾经**跳过这一步**，于是 `int` 实参只占一个栈字，而后端的
`IR_SEXT`/`IR_ZEXT` 在机器后端是 no-op（它们只负责把已经是两个字的值在栈上摆对字序），
callee 读 64 位形参时把旁边的字当作高半——ARM 上直接给出错数字，函数指针臂甚至读野地址。
修在 sema 而不是后端：`sema_callee_proto()` 先经 `sema_callee_func_sym()` 剥掉前导 `*`、
看条件表达式两臂、把 `AST_VAR` 查表得到 `Symbol`（函数的返回类型与参数表都在 `Symbol` 上，
不在表达式类型上），拿不到原型就不动实参。同一族形状的返回类型问题一并修掉：设计符调用
的返回类型曾被降级成 `int`，`atomic_load()` 返回 `unsigned long long` 时只 push 一个寄存器。
| `inline` | 是（作为提示） |
| K&R 风格旧式参数 | 是 |
| 结构体按值传递/返回 | 是（通过隐藏指针参数） |

### 4.6 预处理器

| 指令 | 支持 |
| --- | :---: |
| 对象宏 `#define NAME body` | 是 |
| 函数宏 `#define MAX(a,b) ((a)>(b)?(a):(b))` | 是 |
| `#` 字符串化，`##` 拼接 | 是 |
| 续行符 `\` | 是 |
| `#if / #elif / #else / #endif` | 是 |
| `#ifdef / #ifndef` | 是 |
| `#undef / #error / #warning` | 是 |
| `#pragma`（详见 9.4） | 是 |
| 嵌套 `#include`（<=8 层） | 是 |
| 搜索路径 `-I` | 是 |
| 三字符组（C99 全部 9 种） | 是 |
| 预定义宏 `__FILE__` `__LINE__` `__STDC__` `__ARK_CC__` | 是 |
| `__STDC_VERSION__` `__STDC_HOSTED__` | 是 |
| `__func__` `__DATE__` `__TIME__` | 是 |
| 变参宏 `__VA_ARGS__` | 是 |

### 4.7 初始化与链接

| 特性 | 支持 |
| --- | :---: |
| 全局变量、内部/外部链接 | 是 |
| 带初始化的局部变量 | 是 |
| 聚合数组初始化 `{1,2,3}` | 是 |
| 嵌套聚合初始化 `{{1,2},{3,4}}` | 是 |
| 指派初始化 `.x=1` `[2]=5` | 是 |
| 字符串初始化 `char s[]="hi"` | 是 |
| 全局非字面量初始化（常量表达式折叠） | 是 |
| 复合字面量 `(int[]){1,2,3}` / `(struct P){.x=1,.y=2}` | 是 |
| TLS 初始化（`__thread` / `_Thread_local`） | 是 |

### 4.8 内联汇编

| 形式 | 支持 |
| --- | :---: |
| 基本形式 `asm("...")` / `__asm__("...")` | 是 |
| 扩展形式 `asm("..." : outputs : inputs : clobbers)` | 是 |
| `__asm void fn() {...}` 整函数体汇编（armcc 风格） | 是 |

C 后端完整透传内联汇编（含操作数替换）；ARM 后端做文本透传。

---

### 4.9 C11 关键字（子集）

v0.8.0 之后补上六个 C11 关键字，其余 C11 特性（`<threads.h>` 线程库、`_Atomic` 修饰复合体、
匿名结构体之外的写法等）不在范围内。入口分别在 lexer（关键字表）、parser（折叠与建节点）、sema
（`_Generic` 选支）三处；前四个下游完全看不到，`_Thread_local` 只多占一个存储位，`_Atomic`
落到 `Type::is_atomic`（与 `const`/`volatile` 同构，这样 `typedef _Atomic int atomic_int;` 之后的声明才知道自己是原子对象），并让 `sema` 拒绝一切读-改-写。

| 关键字 | 支持 | 实现要点 |
| --- | :---: | --- |
| `_Static_assert(expr[, "msg"])` | 是 | 文件作用域 / 块作用域 / 结构体成员三处入口；`expr` 在解析期用 `eval_const_expr` 折叠，折不出整数常量表达式直接报错，条件为 0 时把 `msg` 打进诊断。没有 AST 节点——成功时什么也不产 |
| `_Alignof(type-name)` | 是 | 从**类型**折叠（`type_align()`），不是从表达式的默认 int；只接受类型名，`_Alignof(expr)` 报错（C11 本来也不允许） |
| `_Alignas(type-name)` / `_Alignas(const-expr)` | 是 | 非 2 的幂、非常量报错；**不弱化**自然对齐（C11 6.7.5p6）；全局走 `g_attr_align_bytes` 通路（ARM 平铺 SRAM 布局按 `align_bytes` 落位），成员改 `Type::align_override`，块作用域上限 8 字节（见下） |
| `_Generic(ctrl, T: e, ..., default: e)` | 是 | 控制表达式按 C11 6.5.1.1p2 做左值转换 + 数组退化 + 函数指示符退化；不做整型提升；无匹配无 `default` → 报错；重复 `default` → 报错；选中后 sema 里 `*node = *sel` squash 成普通表达式，irgen 另有防御分支（万一 sema 被跳过会报错而不是吐 0） |
| `_Thread_local` | 是 | 独立 `TOK_THREAD_LOCAL`（不复用 `TOK_THREAD`，否则丢失"是哪个拼写"）；存储位 `0x10000` = TLS、`0x20000` = 拼写为 `_Thread_local`（C11 约束只对后者生效，armcc 的裸 `__thread` 保持豁免）。约束按更具体优先排序：typedef → 函数 → 需要 `static`/`extern` → 不能与 `auto`/`register` 同用 |
| `_Atomic` | 是（带边界） | 独立 `TOK_ATOMIC`；`g_decl_is_atomic` 在 `parse_declspec()` 末尾经 `type_atomic()` 落成 `Type::is_atomic`（浅拷贝后打标记，不污染单例），因此原子性**沿 typedef 传播**。它决定三件事：`<stdatomic.h>` 走哪条实现、哪些类型当场拒绝、以及 `sema` 拒绝读-改-写。`x += 1` 与 `x++` 按 C11 6.5.16.2p3 / 6.5.2.4p2 是 read-modify-write，一律报错并点名 `atomic_fetch_add/sub/and/or/xor()`（普通赋值 `x = 5` 不报错，那就是一次原子 store）。`check_atomic_type()` 拒绝数组（C11 6.7.2.4）、函数类型、`struct`/`union`（复合体要锁，拒绝而不是假装能原子访问），并在三处（成员 / 声明符 / 复位）调用。真正的原子性只在 ARM 上：`stdlib/include/stdatomic.h` 用 `__arkcc_crit_save` / `__arkcc_crit_restore`（`MRS PRIMASK` + `CPSID i`，后端内建，不需要 `--asm-extra`）做临界区 |

五条**明写的限制**：

1. **块作用域 `_Alignas(> 8)` 报错**，不静默降级：帧是 `sp -= N; base = sp` 建的，AAPCS 只保证
   `sp` 8 字节对齐；要真支持 16/32/64 得改 prologue/epilogue 并处理变参序列占用 `r5` 存旧 `sp`
   的冲突。诊断文本：`block-scope _Alignas above 8 bytes is not supported (the frame is 8-byte aligned)`。
2. **`_Generic` 的关联类型不比较函数签名**：`parse_declarator` 解析 `(*fp)(params)` 时会把参数表
   保留在指针类型上（供调用点判断实参宽度，见 4.10），但类型同一性判定只比 `is_func_ptr` 标志与
   返回类型，不比参数列表。因此 `int (*)(int)` 与 `int (*)(double)` 在关联表里仍无法区分。
   `_Generic` 的匹配为此额外要求 `is_func_ptr` 标志一致（否则普通 `int *` 会匹配到函数指示符——
   这是本仓真踩过的错支）。
3. **控制表达式只对"标识符 / 一元 `*` / 一元 `&`"做函数指示符退化**：sema 是浅层解析，
   符号表里函数只存返回类型，所以退化逻辑在 `_Generic` 分支里按符号种类补做；更复杂的
   函数指示符表达式（如条件表达式两支都是函数）不在覆盖范围，会落到普通表达式类型上。
4. **`_Thread_local` 只做到"存储类是 TLS 且校验按 C11"，没有线程指针重定位**：散列加载路径
   （`ARKCC_FEATURE_ARMCC_KEYWORDS`）才发射 `.tbss`/`.tdata`；平铺裸镜像（`--vector-table`）里
   它就是普通 `.data`/`.bss`，落在 SRAM 并由 `__arkcc_init_globals()` 清零，单线程裸机上值语义
   正确。C 后端原样输出 `__thread` 交给宿主编译器。执行级证据：`tests/arm_exec/run_arm_exec.py`
   的 `tls_static_init`（8）、`tls_block_static`（6）、`tls_reject`（四条诊断 + 不许留镜像）。
5. **`_Atomic` 只有 ARM 有真原子路径，其余四个目标一律编译期失败**：这是刻意的——把
   `atomic_store(p, v)` 展开成 `*p = v` 在单核上"看起来对"，一旦有中断或第二个核就是静默错答案。
   非 ARM 分支里每个名字都展开成未声明标识符 `__arkcc_atomic_<op>_not_supported_on_this_target_use_a_mutex`，
   报错文本本身就是说明书。关于 `Type` 要说准：原子性**已经**落在 `Type::is_atomic` 上（否则 `typedef _Atomic int
   atomic_int;` 之后 `atomic_int x; x += 1;` 拦不住），但"参与类型同一性"仍未实现——本编译器比的是
   `kind` / 宽度 / `is_const` 等既有标志，`is_atomic` 不参与。另外三条明写的缺口：`int *_Atomic p`
   （限定符在 `*` 之后）不支持；`*p += 1` 这类经指针的读-改-写不拦（`is_atomic` 不沿解引用传播，
   请用 `atomic_fetch_add(p, 1)`）；`x86_64` 上的 `lock xadd` / `cmpxchg16b` 未接。内存序一律 `seq_cst`（临界区 + `__memory_changed()` 编译器屏障），
   **属于单核中断级互斥**，跨核/跨 DMA 可见性不在其内。执行级证据：`atomic_rmw`（10）、
   `atomic_nested_mask`（6：嵌套保存值必须是 0,1,1,0）、`atomic_wide`（6）、`atomic_reject`（三条诊断 +
   不许留镜像）；跨目标矩阵见 `tests/run_atomic_tests.py` 与 `docs/ATOMIC.md`。

门禁：`python tests/run_c11_keywords_tests.py --arm-as <bin> [--rv-as <bin>]`，ARM + RV32I 双目标
共 30 项（11 个运行时用例 × 2 目标 + 8 个诊断用例），另含三条自检（静态断言真/假对照、
`_Alignof` 不得等于默认 4、期望值错配必须判红）。

### 4.10 复数类型（`_Complex`）

`_Complex float` 是 8 字节、`_Complex double` 是 16 字节，两者在**对象里**都是实部在前、虚部在后，
每部分按各自的浮点宽度逐字节存放（小端，所以 `double` 的实部是 `[lo, hi]` 四个字节在前）：

| 类型 | 偏移 0 | 偏移 4 | 偏移 8 | 偏移 12 |
| --- | --- | --- | --- | --- |
| `_Complex float` (8 B) | `re_f32` | `im_f32` | — | — |
| `_Complex double` (16 B) | `re_lo` | `re_hi` | `im_lo` | `im_hi` |

`sizeof`/`_Alignof` 与 gcc 一致（8/16，对齐 4/8）；静态初值（如 `double _Complex g = 3.0 - 2.0i;`）由前端
常量折叠求值后写进 `.data`，两个机器后端共用同一份填充实现。

**IR 值栈形状**：机器后端里一个复数值占 4 个 IR 字，栈顶在低地址，
`sp+0 = re_hi, sp+4 = re_lo, sp+8 = im_hi, sp+12 = im_lo`（`_Complex float` 只用其中的 re/im 槽）。
取实部/虚部、`float <-> double` 加宽、复共轭等由 `IR_AUX_COMPLEX` 系列 aux 编码在单条 IR 内完成，
不经过函数调用。

**返回值 ABI**：16 字节的 `_Complex double` **不进 sret**，直接用返回值寄存器：

| 目标 | `_Complex float` (8 B) | `_Complex double` (16 B) |
| --- | --- | --- |
| ARM (Thumb-2, 软浮点) | `r0 = re_f32`, `r1 = im_f32` | `r0:r1 = re(lo,hi)`, `r2:r3 = im(lo,hi)` |
| RV32I | `a0 = re_f32`, `a1 = im_f32` | `a0..a3 = re_lo, re_hi, im_lo, im_hi` |
| x86_64 / C 后端 | 拒绝（见下） | 拒绝（见下） |

这与 arm-none-eabi-gcc 的软浮点 AAPCS 一致（软浮点下 16 字节复合类型就是两个寄存器对），所以 arkc
编的函数与 gcc 编的库函数可以互相调用。**sret 只用于 struct/union（size > 8）**。复数选返回值
寄存器而不选 sret 的直接理由：不需要调用者为返回值准备缓冲区，于是"通过声明调用""通过函数指针
调用""跨翻译单元调用"三种形态自动全部可用——sret 下这三条都要各自的簿记，任何一条漏了就是静默
错值（struct/union 原先正是这样漏的，见下面那段）。

**实参 ABI**：C99 6.5.2.2 要求先把实参转换成形参类型。转换后若是 16 字节复数值，`irgen` 把它物化进
临时对象、只压**一个地址字**，被调方 `IR_GETARG` 见 `aux` 上标的尺寸（> 8）就按地址 `memcpy` 进帧。
两点注意：

- 8 字节的 `_Complex float` 走"两字值"，不是地址字（与 `long long` 同形）；
- 函数指针调用同样适用：`parse_declarator` 现在把 `(*fp)(参数表)` 的参数类型保留在指针类型上，
  所以 `double _Complex (*fp)(double _Complex);` 的调用知道形参是 16 字节（更早的版本把参数表当
  平衡括号跳过，这类调用会被诚实拒绝）。

**明确拒绝（宁可报错，不给错答案）**：

- x86_64 后端对复数全局对象与复数操作一律报错（`_Complex value not supported by the x86 backend`），
  不产镜像；C 后端把初值原样输出成 C 源码，交给宿主 gcc。
- 穿过 `...` 传复数：`va_arg` 只能按连续参数**字**走、被调方没有类型信息，所以调用点直接报
  `passing a _Complex value without a _Complex parameter type ...`，而不是只物化一半。
- 全局地址常量初值（函数指针、对象指针、数组/成员地址）已支持，见下面「全局地址常量初值（C11 6.6p9）」
  一节；不具该形式的初值一律报错，不写零充数。

**函数类型 typedef（`typedef Ret F(args);`）**

typedef 名记录的是真正的 `TYPE_FUNC` 类型（C99 6.7.1 + 6.7.5：声明出来的类型是"返回 Ret 的函数"），
不是一个函数。于是：

- `F *p` 是指向该函数类型的普通指针，`sizeof(F *)` 是目标指针大小；
- `F name;` 是函数**声明**——返回类型、形参表、`...` 标记、块作用域链接（C99 6.2.2p5）与调用点的
  实参转换，全都和把原型写全一样；
- `F name { ... }` 不是合法 C（6.9.1 要求定义里出现标识符声明符），报错而不是猜；
- `sizeof(F)` / `_Alignof(F)` 报错（6.5.3.4p1 禁止对函数类型取 sizeof / 对齐），不再返回默认的 4。

旧版本把 `typedef Ret F(args);` 名字后面的 `(` 交给"函数定义/声明"分支，typedef 被丢弃、名字被
登记成函数，症状是 `sizeof(F *)` 报 `expected an expression`、`F *p;` 报 `expected declaration at
top level`、`sizeof(F)` 静默返回 4。回归门禁：`tests/run_func_typedef_tests.py`（每个机器后端 10 例运行时 + 2 例"必须报错"）。


**全局地址常量初值（C11 6.6p9）**

文件作用域的指针对象可以用「静态存储期对象的地址 ± 整型常量」或函数地址初始化。实现上不把地址
烘成字节（函数地址在链接前根本不存在），而是记成 `(symbol, 字节偏移)` 三元组
（`IrGlobal.init_sym / init_sym_off / init_sym_is_func`），由后端各自发符号引用：

| 初值形态 | ARM (Thumb-2) | RV32I | 说明 |
| --- | --- | --- | --- |
| `int (*p)(int,int) = add;` | `LDR r0,=add` | `.word add` | 函数设计符 |
| `int (*p)(int,int) = &add;` | 同上 | 同上 | `&` 不改变函数地址语义 |
| `typedef int binop(int,int); binop *p = sub;` | 同上 | 同上 | typedef 的 `TYPE_FUNC` 与 `is_func_ptr` 两种表示都认 |
| `int gv; int *p = &gv;` | `MOVW/MOVT addr` | `.word gv` | 本 TU 对象 |
| `int a[4]; int *p = &a[2];` | `addr + 8` | `.word a + 8` | 按元素步长 |
| `int *p = &a[1] + 2;` | `addr + 12` | `.word a + 12` | 地址 ± 整型常量 |
| `int *p = a;` | `addr` | `.word a` | 数组退化到首元素 |
| `char c[8]; char *p = &c[1];` | `addr + 1` | `.word c + 1` | 步长按元素类型（char 为 1） |
| `struct S{int k,j;} s; int *p = &s.j;` | `addr + 4` | `.word s + 4` | 成员地址 |
| `int *p = (int*)&a[3];` | `addr + 12` | `.word a + 12` | cast 不改变地址值 |
| `int *p=&gv; int **pp=&p;` | `addr` | `.word p` | 指针对象自身的地址 |
| `static int sv; int *p=&sv;` | `addr` | `.word sv` | 静态对象 |
| `static int h(void); int (*q)(void)=h;` | `LDR r0,=h` | `.word h` | 静态函数 |

**必须拒绝的形态（已实现，均报错不产镜像）：**

- `int (*p)(int,int) = add + 1;` —— 函数类型没有步长（C11 6.5.6p2 要求指针指向完整对象类型），报
  `is an address that is not a constant expression (C11 6.6p9)`；
- `int x = f();` —— 函数调用不是常量表达式，报 `the initialiser of the global '...' is not a constant
  expression this build can place in data`（旧版会静默写 0）；
- **ARM 跨翻译单元的对象地址**（`extern int other; int *p = &other;`）——ARM 全局对象不在 ELF 符号表里，
  数据段按固定基址 `0x20000000` 顺序分配，另一个单元的对象在链接前无法命名，报 `another unit's object
  cannot be named here`。跨 TU 的**函数**地址不受此限（走 `R_ARM_ABS32` 重定位）。
- **RV32I 对象模式的「重定位 + 非零偏移」**——ARKOBJ2 的重定位表没有 addend 字段，`-c` 下
  `.word ext + 4` 报 `ARKOBJ2 relocation carries no addend; define the symbol in this translation unit`；
  汇编/flat 模式（`.s`/`-S`/直出 `.bin`）不受限，跨 TU 的 `.word ext` 本身可用。

回归门禁：`tests/run_func_ptr_global_tests.py`（16 例运行时 × 2 后端，与宿主 gcc 双校验 + 3 例"必须
报错" + 2 组跨 TU `-c`/`-link`）。

**聚合初始化器里的地址元素（C11 6.6p9）**

聚合初值里也可以放地址常量，只要**花括号逐层写全**：

| 形态 | ARM (Thumb-2) | RV32I |
| --- | --- | --- |
| `int (*tab[2])(int,int) = { add, sub };` | 每元素 `LDR r0,=add` 再 `STR` | `.word add` / `.word sub` |
| `int gv; int *pa[2] = { &gv, &gv };` | 同上（`MOVW/MOVT`） | `.word gv` |
| `struct S{int n; int (*f)(int,int); int *p;} s = {3, add, &gv};` | 按成员偏移写 | 按成员偏移分段 `.byte` / `.word` |
| `struct C t[2] = { {1, add}, {2, sub} };` | 同上 | 同上 |
| `char c[8]; char *cs[2] = { &c[1], &c[2] };` | 步长按元素类型（char 为 1） | 同左 |

实现是**两条独立推导的交叉校验**，不是重复劳动：

1. `src/irgen.c` 再走一遍 AST（`IrGlobal.init_refs`，每项 `(字节偏移, 符号, 加数, 是否函数)`），
   偏移由类型树算出；
2. `src/agginit.c` 仍按「文本 + 类型」填字节；凡读不出数字、而类型是指针或函数的元素，问后端
   hook（`ark_agg_fill_ex()` 的 `addr_hook`），后端按偏移在 `init_refs` 里查：查到就写零占位、
   随后由后端覆盖成真地址；查不到就拒绝（`cannot turn the initialiser ... into data`），
   不会把地址静默写成 0。

**指派器与 `union` 也支持**（`int *pa[2] = { [1] = &gv };`、`struct S s = { .a = 3, .p = &gv };`、
`union U u = { .p = &gv };`）：走查（`irgen_agg_addr_walk`）是**两个游标**在推偏移——数组一个
`cur`（`[k]=` 直接设 `cur=k`，每放一个值 `cur++`），结构一个 `f`（按声明顺序走，`.name` 时重定位到
该成员）——语义与填字节用的 `ark_agg_fill()` 完全一致。两处游标只要有一处不同步，hook 就会在
填字节方问到的偏移上查不到，`ark_agg_fill_ex()` 返回 -1 并拒绝，所以**偏移对账本身就是安全网**，
不会静默写零。`union` 只允许一个活跃成员（多于一个仍是拒绝），因为它只有一个偏移。

指派器的下标必须是**整型常量表达式**（C99 6.6p6），`[0 + 1]`、`[1 << 2]` 这类可以折常量；
`[i]`（变量）、`[]`（空）、`[-1]`（负）分别报 `a designator index must be an integer constant
expression` / 同上 / `a designator index must not be negative`。此处曾经只认裸字面量
（`lexer_peek(...).kind == TOK_NUM`），非字面量时 `has_index` 留 0 却仍然 `expect "]"`，
接着在错位的 token 上反复递归，最后以 `[arkcc] FATAL: memory pool exhausted` 收场——那是
崩溃级失败，违反"宁可报错"；现在的 `parse_designator_index()` 折常量失败就报一条清晰错误、
把 token 跳到 `]` 为止，初始值解析继续走，构建按 `error_count` 失败。

**链式指派器（`.f[1].g = v`、`[i][j] = v`）已支持**

C 允许任意深度的链：`.p[1].y = 7` 先用 `.p` 进到成员 `p`、再用 `[1]` 进到它的第 1 个元素、最后
用 `.y` 指定该元素里的成员。旧解析器只吃**一层**子指派器，从第三层起直接报
`unexpected token in expression`。

实现上，链上每一环就是一个 `AST_INIT_FIELD`，它的 `value` 要么是最后一环的初值，要么是一个
**只含下一环的单元素花括号层**——这正是 `{ .f = { .g = 1 } }` 本来就折叠成的形状。于是下游
（`irgen.c` 的地址走查、`agginit.c` 的填字节）一行都不用改，靠既有的"逐层递归 + 两份偏移对账"
把链走完。`parse_designator_item()` 就是那个递归：读 `.name` 或 `[常量下标]`，若下一个 token 还是
`.`/`[` 就递归取下一环、包成单元素 `AST_INIT_LIST`，否则读 `= 初值`。

| 形态 | 结果 |
| --- | --- |
| `struct R r = { .p[1].y = 7, .tag = 5, .p[0].x = 3 };` | 三个值各落其位，邻接成员保持 0 |
| `static struct R g = { .p[1].y = 7, ... };` | 同上（静态数据侧） |
| `int m[2][3] = { [1][2] = 4, [0][1] = 6 };` | `[i][j]` 就是两层下标链 |
| `struct R q = { .p[0] = { 9, 8 }, .tag = 2 };` | 链的一环后面可以接**花括号初值**而不只是标量 |

下标折不出来（`[i]`、`[]`、`[-1]`）仍在出错的那一环报原有错误、把 token 跳到 `]`
（`parse_designator_index()` 内部完成），随后整条链被放弃、解析跳到本层的下一个 `,` 或 `}`，
所以一次坏下标只产出一条诊断，不会连锁崩。

**必须拒绝的形态（已实现，均报错不产镜像）：**

- **自动变量的地址**：`static int *pa[2] = { &local, &gv };` —— 报 `is an address that is not a
  constant expression (C11 6.6p9)`（该信息里的对象名是内部符号名，例如 `ark_sl_main_pa`）；
- **函数 + 偏移**：`int (*t[2])(int,int) = { add + 1, sub };` —— 同上。

**字符串字面量元素也支持**（`char *cs[2] = { "xy", "cd" };`）：元素存的是字面量的**地址**，
不是它的字符。每个元素需要一个**独立**的池化字面量标签，按元素字节偏移命名——否则两个元素会
指向同一个字符串（`cs[1][0]` 读出 `'x'` 而不是 `'c'`），这种错能编译能跑、只在数值上错。

| 目标 | 标签名 | 数据侧 |
| --- | --- | --- |
| ARM (Thumb-2) | `.L_gstr_<全局号>_<偏移>` | `LDR r0,=.L_gstr_<gi>_<off>` 再 `STR` |
| RV32I | `.Lgstr_<对象名>_<偏移>` | `.word .Lgstr_<name>_<off>` |

注意标签命名沿用各后端**既有**的两套前缀（ARM 是 `.L_gstr_` 带下划线，RV 是 `.Lgstr_` 不带），
不要统一——它们分别与 `char *p = "hi";` 的标量池化字面量共用前缀，改名会撞标号。

**只收窄字符串**：`char *cs[2] = { L"xy", "cd" };` 报 `is a wide string literal; only narrow
string literals can be pooled as address constants here`——宽字面量要逐字节展宽，初值文本不携带该信息。
指派器形态（`{ [1] = "x" }`）同样支持，且**标签偏移跟着指派器走**：`char *cs[2] = { [1] = "x" };`
的池化标签是 `.L_gstr_<gi>_4` / `.Lgstr_cs_4`（偏移 4），不是 `_0`——写成 `_0` 也能汇编也能跑，
只是 `cs[1][0]` 读出错的字节，所以 RV 汇编断言专门钉了这一条。

实现上字符串元素与符号元素**共用同一张 `init_refs` 表**：每一项要么有 `sym`，要么有 `str`
（`IrSymRef.str`），后端按偏移查表时分派。这样不必新增并行表，偏移对账机制原样复用。

**函数指针数组声明符**也一并支持：`int (*tab[2])(int,int);` 的 `[2]` 写在括号内层（`(*tab[2])`），
旧版解析器在名字后直接 `expect ")"`，报 `#18: expected a ")"`；现在先解析括号内的数组维度
（只接受整型常量维，否则报 `the dimension of an array of function pointers must be an integer
constant expression`），再把外层形参表挂到指针类型上。

回归门禁：`tests/run_agg_addr_tests.py`（32 例运行时 × 2 后端，与宿主 gcc 双校验，其中 9 例是花括号省略；
8 例"必须报错"；
3 例 RV 汇编断言：`.word add`/`.word sub`、字符串例必须同时出现两个 `.asciz` 与两条不同的
`.word .Lgstr_cs_<off>`、指派器例必须是 `.word .Lgstr_cs_4`——防"把地址折成数字"、"两个元素共用
一个标签"、"下标读了却没落到偏移上"这三种能跑但错的假绿。末尾 SELFCHECK 对 `fp_array`（46）、
`str_ptr_array`（240）、`ptr_designator`（0）、`ptr_designator_gap`（17）各验一次"错答案会被判据逮住"）。

**花括号省略（brace elision，C99 6.7.9p20）已支持**

内层的花括号可以省，值按展平后的布局依次填：

| 形态 | 结果 |
| --- | --- |
| `int a[2][2] = {1, 2, 3, 4};` | `a[1][1] == 4`（放满一行后游标要回卷到下一行） |
| `struct T { int a, b; } t[1] = { 1, 2 };` | `t[0].b == 2` |
| `struct T { int *p, *q; } t[1] = { &gv, &gv };` | 两个成员各得一个地址 |
| `char m[2][6] = { "ab", "cd" };` | 一行一个字符串（字符串本身就是一个元素） |
| `int x = { 5 };` | 标量的冗余花括号（C99 6.7.9p11） |
| `int a[][2] = { 1, 2, 3, 4 };` | 推出 2 行（按"每个元素几个值"推，不是按 item 个数） |
| `struct B { int a:3, b:5; } x = { 1, 2 };`（块作用域） | `a==1`、`b==2`（位域走 `IR_STORE_FLD`） |

三处走查必须同时改，缺一处就变成"某些形态能过、某些报错"：

- `src/agginit.c`（全局数据，文本驱动）、`src/irgen.c` 的两条 AST 走查（全局地址元素 `AaggWalk`、
  块作用域 `LocalAggWalk`）都是**每层一个游标 + 子对象填满就把剩余值交还调用方**：满了 `return`
  （不是报错），由拥有右花括号的那一层检查"没吃完的值"。写成 `return -1` 会让
  `int a[2][2] = {1,2,3,4}` 在第二行处误报；写成"继续吃下一层的值"则会把 3、4 写进 `a[0]`。
- 结构分支 `if (!f) return;`（非花括号的 run 交还调用方）与块作用域
  `if (!braced) return;` 是同一条规则的两种写法；局部侧此处若改成 `w->i++` 继续，就会把调用方的
  值吃掉，`t[0].b` 得 0。
- `ark_agg_object()` 里字符串只在**元素类型是数组**时才当作"自带一层花括号"；无条件短路会让
  `struct S { char n[4]; } s[] = {"ab"}` 以"缺花括号"失败。
- `walk` 里遇到字符串元素要**跳过但不 bail**（字节归 `ark_agg_fill`），否则"同一聚合里既有字符串
  又有地址"的用例就记录不到地址。
- 块作用域的字符串初始化展开成 `memcpy` 调用，所以门禁启动（`examples/run_va_gate.py` 的
  `ARM_START` / `RV_START`）必须提供 `memcpy`——缺它这类用例在链接期就失败，等于从来没被测过。

仍拒绝的边界（报错不产镜像）：

- **指派器 + 省略花括号**：数组顶层 `int a[2] = { [0] = 1, 2 };`（gcc 也拒）；
- **字符串与裸标量混在同一 struct 元素、且数组维度未给**：`struct S { char n[4]; int *p; } s[] =
  {"ab", &gv};` —— 一个元素消耗几个值取决于字符串落在哪个成员，猜错就是 `sizeof` 错，宁可报错；
- **标量给了多个值**：`int x = { 5, 6 };` 报 `has too many values: a scalar takes exactly one`
  （块作用域同）；`double _Complex z = {3.0, 4.0};` 报 `is a scalar; '{re, im}' is not a
  brace-elided form` —— 标量初值只能是一个表达式，GCC 只警告并丢掉虚部，这个错答案不照抄；
- **数组／结构给了多余的值**：块作用域以前**静默丢弃**多余元素、没有任何诊断；现已改为
  GCC 风格的警告 `excess elements in the initialiser are ignored: the array holds only 2`
  （结构体为 `the object holds only N`），只警告一次、`rc=0`，**写入的字节不变**（新增诊断代价
  官方计账：宿主 `text 556 740 → 557 100`，H743 固件 `text 438 812 → 439 060`）。
  全局 `int a[2] = {1,2,3}` 仍报 `cannot turn the initialiser ... into data`
  （诊断正确但不是最贴切的文案，属已知项）。

**struct/union（≤ 8 字节）返回值与整体复制：按对象的真实字节数**

小聚合体走寄存器返回（ARM `r0`/`r1`，低字在下），调用方栈上只有 **`ceil(sz/4)` 个字**——1 字节结构体
一个字、8 字节两个字。所以不能用「固定 2 个字 / 固定按 8 字节存」去接：宽度必须是对象的真实宽度，
而 3/5/6/7 字节没有对应的存储形式，要先用 `IR_DUP` 复制一份再拼：

| 宽度 | 落地方式 |
| --- | --- |
| 1 / 2 / 4 | 一条 `STRB` / `STRH` / `STR` |
| 3 | 低 2 字节 `STRH` 到 +0；剩下的字**右移 16 位**再 `STRB` 到 +2 |
| 5 / 6 | 高字写 +4（1 / 2 字节），丢弃高字，低字写 +0 |
| 7 | 高字写 +4（2 字节），右移 16 位后 `STRB` 到 +6，低字写 +0 |
| 8 | 一条 8 字节存储（两个字） |

这里曾经有两个「能编译、结果只错一点点」的静默错答案：

- **声明初始化 `struct T b = a;` 只拷了首字**：聚合左值经 `irgen_expr()` 只推第一个字，再按 8 字节存，
  后半个对象读的是无关栈槽。现在左值一律走「取地址 + `IR_MEMCPY`」，逐字节精确。
- **整体赋值按 4 或 8 字节写**：1/2/3/5/6/7 字节结构体被向上取整，**越界写坏相邻对象**
  （实测 `struct S3 v[3]` 里 `v[1] = t` 会改到 `v[2]`）。现在能取地址就走 `IR_MEMCPY`，
  只有寄存器返回值才用上表的宽度组合。
- **右值是「返回结构体的调用」时，赋值表达式的值宽度与消费者不一致**：`v[1] = f3();` 的表达式值曾是
  「目标地址」这一个字，而 `irgen_discard_result` 对 5..8 字节聚合要弹两个字，于是每执行一条这样的语句
  IR 栈就少一个字、帧游标偏进 slot 0，**下一条 `PUSH` 正好盖掉第一个局部变量**（实测
  `{struct S5 z[3]; z[1] = f5();} if (0) {}` 返回 0 而不是 5，`if (1) s += 0;` 把 `s` 变成 1）。
  现在赋值表达式给出的是聚合值本体（3 字节 1 个字、5..8 字节 lo/hi 一对），与其它聚合表达式同构。

门禁：`tests/arm_exec/run_arm_exec.py` 的 `struct_narrow_return`（1..8 字节逐个返回，期望值由宿主编译器
算出）、`struct_narrow_copy`（1..8 字节的声明初始化与整体赋值，SRAM 预填 `0xAA` 并检查结构体数组里的
邻居，越界写不可能蒙混过关）与 `struct_narrow_call_assign`（右值是 3/5 字节结构体返回值的整体赋值，
后面紧跟 `if` 等会压栈的语句，栈漂移与越界写都会被抓到）。

**复合字面量 `(T){...}`：它是左值，`irgen_expr()` 给的是「地址」**

`(struct S){...}` 是一个**左值**（C99 6.5.2.5），`irgen_expr()` 对聚合类型压的是它那块存储的
**地址**——在取地址、转指针、成员访问里这正好对，但在**要值**的地方就是静默错答案：调用方把一个
栈地址当数据传了出去。这背后还有第二层：`sema_expr()` 没有 `AST_COMPOUND_LITERAL` 分支，节点的
`type` 被默认臂改成了 `int`，于是所有"看 `expr->type` 判断是不是聚合"的消费者（实参分类、
`return`、初始化列表的元素、整体赋值）都把它当标量走。

统一修法有两条：`irgen_expr_type()` 对复合字面量返回 `lit_type`（唯一诚实的类型）；要值的地方
一律「取地址 + 按对象自身宽度读回」，不再直接用 `irgen_expr()`：

| 上下文 | 修前（实测返回） | 修后 |
| --- | --- | --- |
| `f((struct S1){7})`，1 字节结构体实参 | `-48`（栈地址） | `7` |
| `f((struct S5){1,2,3,4,5})`，5 字节实参 | `-143`（栈地址） | `16` |
| `return (struct S1){7};` | `-72`（栈地址） | `7` |
| `struct S1 a[2] = {(struct S1){4}, (struct S1){9}};` | 元素存了地址、其余字节为 0 | `4` / `9` |
| `struct S1 s; s = (struct S1){6};` | 存了地址 | `6` |

另一半缺陷被上面这条掩盖着、也要一起修：AAPCS 把 5..8 字节聚合按**两个字**传，但后端
`IR_GETARG` 的宽度判据写的是 `st_sz == 8`，于是 5/6/7 字节的结构体参数只接了低四字节
（实测 `struct S5{char a,b,c,d,e;}` 按值传参时 `s.e` 读成 0，答案 1 而不是 16）。ARM 与 RV32I
两个后端同错同修（判据改成 `st_sz > 4`）；帧槽由 `alloc_local()` 一律按 8 字节取整，多写一个字
不会碰到相邻对象。

**struct/union（> 8 字节）返回值：两个机器后端都走 sret（隐藏缓冲指针）**

| 目标 | 谁开缓冲 | 传入 / 回传 | 实参起点 | 栈上实参 |
| --- | --- | --- | --- | --- |
| ARM (Thumb-2, 软浮点) | 调用者帧（`r6` 相对偏移） | `r0` 传入、`r0` 回传 | `r1` | 不移位 |
| RV32I (psABI) | 调用者帧 | `a0` 传入、`a0` 回传 | `a1` | 整体后移一个字 |

缓冲**每个调用站点一块**，不是每函数一块、也不是一块共用：`f(mk(1), mk(2))`、
`struct S a = f(), b = g();`、`mk(1).field` 都要求同时有多个结果活着；共用一块会让后一个
覆盖前一个，而把缓冲放在 `sp` 以下又会被被调方自己的帧踩掉。每块按 **8 字节对齐**——被调方
可能用 `STRD` 存 `double`/`long long` 成员，未对齐地址在 ARMv7-M 上直接 fault。

**调用站点是不是 sret，由 `IR_CALL` 的 `val` 位决定**：bit 36 = 该调用返回 struct/union 且
`size > 8`；bits 37..52 = 载荷字节数（> 0xFFFF 在 `irgen` 报错，不静默截断）。这些位是 `irgen`
从**调用表达式的类型**盖的（C99 6.5.2.2：调用表达式的类型就是被调函数的返回类型），所以
三种"调用点看得见、定义看不见"的形态自动都对：

- 只有声明、定义在**另一个翻译单元**；
- 通过**函数指针**调用（被调方名字在调用点根本不存在）；
- 只在前向声明里出现过、从未在本单元定义。

这条通路取代了 ARM 后端原先"扫描本翻译单元的函数定义、建名字表、按名字查"的做法。查表对上面
三种形态全部落空，于是它们被当作 AAPCS 默认（**不带**隐藏指针）发出去，而被调方按 sret 往 `r0`
写——实测跨 TU 的 `tu1.s` 里 `BL mk` 前面没有任何 `ADD r0, r6, #N`，`r0` 里装的是第一个实参 `3`。
RV32I 早先的做法更隐蔽：把**被调方帧里的地址**放进 `a0`。单线程下调用者紧接着就 `memcpy`
出去，被调方那段栈还没被复用，实测能对（`struct S{a,b,c}` 返回 345，掩码后 89）；但被调方
`ret` 之后这个地址已经失效，**一旦有中断/信号复用同一段栈就读到脏值**。这条欠账已按 psABI
实现并撤账。

上限与诊断：每个函数最多 64 个 sret 调用站点（`sret_call_buf_off[64]`），超了报
`sret call sites ... at most 64` 而不是悄悄少开一块缓冲。复数不走这条通路（它用返回寄存器
`r0/r1/(r2/r3)` 或 `a0..a3` 直接回传）。

门禁：
- `python tests/run_rv_sret_tests.py --rv-as <bin>` —— 13 例 RV32I 真跑（0/4/9 个实参、
  by-value 入参、`f().m`、`f(g(),k())`、递归、变参、函数指针、同深度栈复用、160 字节载荷）
  + 期望值自检；
- `python tests/arm_exec/run_arm_exec.py --selfcheck` —— ARM 真跑，其中
  `sret_cross_tu` / `sret_indirect` / `sret_live_results` / `sret_recur` 四例专盯上表。
  每个用例都会再用 `--reg-top` 重编一遍，值必须不随代码路径变。

门禁：`python tests/run_complex_tests.py --arm-as <bin> --arm-libgcc <libgcc.a> --rv-as <bin>`，
38 个用例 × 2 目标（ARM 与 RV32I 各自 as→链接→unicorn 真跑，比的是**运行退出码**而不是"有没有报错"）。
软浮 helper（ARM `__aeabi_f2d`/`__aeabi_d2f`，RV `__extendsfdf2`/`__truncdfsf2`）来自 libgcc，**必须链运行库**。
裁剪档门禁：`python tests/run_complex_gate.py --arkcc <全量二进制> --arkcc-off <ARKCC_FEATURE_COMPLEX=0 的二进制>` ——
同时验"全量接受 / 裁剪档带原因地拒绝 / 裁剪档照收普通 C / 不含 `_Complex` 的源两档汇编逐字节相同 / `-fno-complex` 报错"。

## 5 多后端架构

### 5.1 后端接口

文件：[include/backend.h](../include/backend.h)

```c
typedef struct ArkBackend {
    const char *name;
    const char *triple;
    int pointer_size;
    int (*emit_asm)(IrProgram *m, char *out, int cap);
    int (*assemble)(const char *asm_text, unsigned char *out, int cap);
    int (*link)(unsigned char *code, int size, struct LinkContext *lc);
} ArkBackend;
```

- `emit_asm`：把 IR 翻译成文本汇编（或目标 C 代码），写入 `out`，返回字节数。
- `assemble`：把文本汇编编码为机器码。c 后端透传汇编文本交给主机工具链；`riscv32` 输出 GAS 文本、由它自带的扁平镜像汇编器编码；`x86` / `x86_64` 走自己的编码器（`%N` 操作数会被拒绝，`rep` 前缀的未知助记符同样报错而不是发裸前缀）。
- `link`：跨函数符号重定位（ARM 后端用它回填 `BL` 偏移）。

### 5.2 已实现的后端

| 后端 | 目录 | 入口符号 | 主要用途 |
| --- | --- | --- | --- |
| `arm` | [src/backend/arm/](../src/backend/arm) | `ark_backend_arm()` | STM32 Cortex-M3/M4/M7/M33（Thumb-2），完整 DWARF + TLS + Scatter |
| `x86_64` | [src/backend/x86_64/](../src/backend/x86_64) | `ark_backend_amd64()` | SysV AMD64：8 字节指针、`rdi rsi rdx rcx r8 r9` + `xmm0-7` + 8 字节栈槽、0x400000 平铺镜像；自带 64 位编码器。别名 `amd64`/`x86-64` |
| `x86` | [src/backend/x86_64/](../src/backend/x86_64) | `ark_backend_x86_64()` | i386（32 位、cdecl）GAS 汇编；别名 `i386`/`i686`/`x86_64-msvc`/`x86-msvc` |
| `riscv32` | [src/backend/riscv32/](../src/backend/riscv32) | `ark_backend_riscv32()` | 生成 RV32I 汇编（GAS） |
| `c` | [src/backend/c/](../src/backend/c) | `ark_backend_c()` | IR -> 可读 C 源码（主机测试主路径） |

注册表：[src/backend/registry.c](../src/backend/registry.c)。新增后端只需在此增加一行注册。别名（`g_backend_aliases[]`）只在精确匹配失败后回退解析，不额外占用注册位，因此 `--list-backends` 每个后端仍只出现一次，并把该后端的别名打在 `aliases:` 行里。

### 5.3 选择后端

```powershell
.\arkcc.exe --list-backends
.\arkcc.exe foo.c -target x86 -S -o foo.s
.\arkcc.exe foo.c -target x86_64 -S -o foo.s      # 别名，等价上一行
.\arkcc.exe foo.c -target riscv32 -S -o foo.s
.\arkcc.exe foo.c -target c -S -o foo.gen.c
```

`--list-backends` 同时打印每个后端的别名，例如：

```
Available targets:
  arm        armv7m-thumb2-eabi
    aliases: thumb, thumb2, cortex-m
  x86        i386-pc-linux-cdecl
    aliases: x86_64-msvc, x86-msvc, i386, i686
  x86_64     x86_64-unknown-linux-gnu
    aliases: amd64, x86-64
  riscv32    riscv32-unknown-elf
  c          host-c-source
```

未知后端名直接 `exit 1` 并打印 `[arkcc] unknown target '...'`。

### 5.4 CPU 选择

ARM 后端可按 CPU 名字切换指令集与默认对齐：

```powershell
.\arkcc.exe foo.c -target arm -mcpu=cortex-m7 --fpu=hard -S
.\arkcc.exe foo.c -target arm --cpu=Cortex-M4 --thumb -S
```

CPU 选择在 `include/cpu.h` + `src/cpu.c` 中实现，会自动设置相应预定义宏（详见 9.5）。

### 5.5 Scatter 描述文件

ARM 后端可解析 armcc 风格的 Scatter 文件（`.sct`），实现位于 `include/scatter.h` + `src/scatter.c`。Scatter 文件描述各段（`.text`/`.data`/`.bss`/`.ark_heap`/`.ark_code` 等）的物理与执行地址，常用于多存储区域嵌入式系统（例如 STM32H7 的 DTCM/AXI SRAM/Flash 分区）。

**当前支持范围**：
- ✅ 解析 `.sct`（`scatter_parse_file`）和 GNU `.ld`（`linker_script_parse_file`）
- ✅ 互转：`.sct` ↔ `.ld`（在 `-S` 模式下）
- ✅ 按段名查找执行地址（`scatter_lookup_addr`、`scatter_get_er_base_for_section`）
- ✅ **scatter 感知链接**：`-link` 模式解析 `.sct`/`.ld` → 提取 flash_base/initial_sp → 生成 256 条目 Cortex-M 向量表 → 移动代码 → 调整符号/重定位偏移
- ✅ 单文件 `.bin` 模式：`arm_link()` 实现向量表生成与偏移调整
- 命令行：`--scatter <file>`、`-T <file>`、`--linker-script <file>`、`--script <file>`、`--uvprojx <file>`

**实际段放置由谁负责？** 在 armcc5 路径下由 armlink 负责（通过 `--scatter=<sct>` 选项），arkCC 只输出汇编/对象代码。在自托管路径下（STM32 板上运行 arkCC，`-link` 模式或单文件 `-c`/`-o .bin`），arkCC 自身的 `arm_link()` 解析 scatter 文件，生成 Cortex-M 向量表并完成符号/重定位偏移调整，机器码放入 `.ark_code` 段由 scatter 文件路由到 AXI SRAM。

### 5.6 汇编文件（`.s`/`.S`/`.asm`）输入

arkCC 可直接编译 `.s`/`.S`/`.asm` 汇编文件为机器码，ARM 后端有完整的 Thumb-2 文本汇编器（`arm_assemble()`）：

```powershell
.\arkcc.exe startup.s -target arm -o startup.bin
.\arkcc.exe myfunc.S -target arm -c -o myfunc.ark_obj
.\arkcc.exe main_asm.asm -target arm -o main_asm.bin   # armasm / MSVC 写法，等价
```

**触发规则**：由文件扩展名决定，接受 `.s`、`.S`（传统写法）以及 `.asm`、`.ASM`（armasm / MSVC 写法），扩展名大小写不敏感，判定逻辑集中在 `is_asm_input()`（`src/compiler.c`）。命中后跳过前端流程（preproc/lex/parse/sema/irgen），直接调用 `be->assemble()`。

**汇编器能力**：两遍汇编 + 重定位，识别 `.thumb`/`.thumb_func`/`.global`/`.section`/`.text`/`.data`/`.bss`/`.type`/`.size`/`.word` 等伪指令，并把 Thumb-2 指令编码为 16/32 位二进制。

**与 `-S` 的区别**：`-S` 是**输出**模式（生成汇编文本），而 `.s` 文件输入是"汇编→机器码"路径。若同时给 `.s` 输入加 `-S`，则原样输出汇编文本（相当于 copy）。

**汇编错误不静默**：遇到未知助记符、非法寄存器操作数、无法编码的立即数时，汇编器打印 `[asm-arm] error: ...` 并以非 0 退出，**不写出任何产物**（仅内部发 NOP 占位以继续扫描后续行，避免一次只报一个错）。这样"汇编通过"不会变成一句空话。

### 5.7 对象格式（`-c` / `-link`）

`-c` 产出 ARKOBJ2 容器：`"ARKOBJ2\n"`(8B) + u32 代码长度 + 代码体 + u32 符号数 + 符号（name_len/name/offset/type/weak）+ u32 重定位数 + 重定位。C 源和汇编源都走这一个写出函数，因此两条路径的对象格式完全一致。

`.c` 与 `.s` 两种输入在 `-c` 下产出的对象可直接混合交给 `-link`：

```powershell
.\arkcc.exe a.c     -target arm -c -o a.ark_obj
.\arkcc.exe b.s     -target arm -c -o b.ark_obj
.\arkcc.exe -link a.ark_obj b.ark_obj -target arm -o ab.bin
```

链接期三条口径：

1. **每个翻译单元各自放置自己的 `.data`/`.bss`**，对象尾部用保留符号 `__arkcc_ram_start`/`__arkcc_ram_end`（`type=2`，值是绝对地址）声明本单元占用的 SRAM 窗口。旧读者忽略符号表尾部这两条即可，头部格式不变。
2. **两个对象都带 RAM 窗口时直接报错**：数据区不参与重定位，`[start,end)` 一旦重叠就打印 `[link] error: SRAM overlap between objects #i and #j` 并 `exit -8`，不产出镜像——因为静默出图会得到一个"两套全局变量压在同一个地址"的错误二进制。只有一个对象带 RAM（或都不带）时可以正常链接。
3. **编译器私有运行时符号（名字以 `__` 开头，如 `__aeabi_*`）的重复定义静默合并**，链接结束打印一行 `[link] note: N duplicate compiler-runtime symbols merged`；用户符号的同名强定义仍逐条告警。

### 5.8 多对象链接的基址契约（`--reloc-data` / `--reloc-text`）

arkc 把 `.data`/`.bss`/`.rodata` 的**绝对地址烤进指令流**（`MOVW`+`MOVT`），所以一个
对象只对它编译时假定的那份布局成立。多对象链接的正确姿势因此不是"随手编、链接器搞定"：

```sh
# 每个对象都按同一份 .sct 编（数据基址 = 该 .sct 的 +RW 区）
.rkcc.exe a.c -target arm --scatter app.sct --reloc-data --reloc-text --vector-table -c -o a.obj
.rkcc.exe b.c -target arm --scatter app.sct --reloc-data --reloc-text -c -o b.obj
# 链接：--reloc-data 把 b 的数据窗口挪到 a 之后并改写 b 的地址；
#       --reloc-text 逐个对象修正段内绝对地址（字符串字面量等）
.rkcc.exe -link a.obj b.obj -target arm --scatter app.sct --reloc-data --reloc-text --vector-table -o app.bin
```

两条开关都是"**编译期记录站点 + 链接期按 delta 改写**"，关掉时产物逐字节不变（即旧行为）。

- `--reloc-data`：让**第二个及以后**的对象各自占一段 SRAM（8 字节对齐接在前一个之后），
  把它的 `.data`/`.bss` 地址改成新基址；同时把各对象的 `__arkcc_init_globals` **串成一条链**
  ——否则同名符号合并只留第一份，后面对象的初值永远不会被写进去（症状是全局变量停在 0，
  程序算出一个错答案却不报错）。
- `--reloc-text`：逐个对象修正在代码段内部、指向**自己这段代码/只读数据**的绝对地址。
  第一个对象保持原基址，所以单对象链接不受影响。

**基址一致是有守卫的**：如果对象声明的 SRAM 窗口落在 scatter 的 `+RW` 区之外——典型情形是
编译时忘了带 `--scatter`，还停在默认的 `0x20000000`——`-link` 不再出图，而是报

```
object #0 puts .data/.bss at 0x20000000 but the scatter file puts RW at 0x24072000: ...
```

这条错误值钱：它对应的坏镜像在实机上表现为第一次写全局就 `CFSR=0x82`（`DACCVIOL`）、
`MMFAR=0x20000000`。**只在只有一个对象带 RAM 时**它才抓得到（两个对象都带时，重叠检查
本来就会先报错），恰好是最容易漏的一种。

这两个开关在 arkcc 命令行上默认**关闭**（关掉时产物逐字节不变，即旧行为），上面的例子里必须
显式写上；`--no-reloc-data` / `--no-reloc-text` 只是把已经打开的开关再关回去。忘带的后果
不是「链接器替你猜」，而是地址留在编译期那个位置：

- `--reloc-text` 没带、而某个对象又被放到非 0 基址时，`-link` 会打印
  `[link] warning: N object(s) are placed at a different address than they were compiled for ...`
  （0.8.7 新增）。这条警告对应的实测坏答案：两个对象链接、其中第二个写着
  `const char *a = "abc"; return a[0] - 80;`，不带 `--reloc-text` 返回 -22，带上返回正确的 17 —— 
  中间没有任何别的诊断。这条警告读作「链接器无法核对」而不是「地址一定错」：如果每个对象本来就是
  按链接时那份 `--scatter` 编的，它们烤进去的地址已经是对的，警告只是说链接器没有依据去证明这一点。
- 板端 `cc` 的 `build` / `run` 子命令自己会把 `--reloc-text` 打开（见
  `mdk/STM32H743_ArkCC/User/main.c`），所以板上那条路不需要手敲；宿主机上没有这个默认。

### 5.9 函数内内存 lint（`--warn-mem`）

语义分析通过之后在 AST 上跑的一遍检查，报四类：

- **返回自动存储期对象的地址**：`return &x;`、`return local_array;`、`return &local.field;`、
  `return (T){...};`；
- **同一函数内的 double free / use-after-free**：对象必须是直接来自
  `malloc`/`calloc`/`realloc`/`strdup`、从未逃逸、从未重赋值的裸指针；
- **自动对象的地址存进静态存储期对象**：`g = &x;`、`g = local_array;`、`g = (T){...};`
  （v0.8.4 新增；`g = "abc"`、`g = 0`、局部指针指局部数组沉默）；
- **常量下标越界**：`int a[4]; a[4];`、`a[-1];`（v0.8.4 新增；只判具名数组对象，
  `p[8]`、`a[i]`、`"ab"[5]` 沉默）。

邻居形状一律沉默（`realloc` 复活、`free(p + 1)`、`if (c) free(p)` 单侧释放、所有权传给别的函数、
含 `goto`/`asm` 的整个函数、跟踪表满的整个函数）。**报出来的都是能证实的，没报的不代表安全**
——C 里所有权不在类型系统内，这一遍不会给你 Rust 式保证。详见 [MEMLINT.md](MEMLINT.md)。

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--warn-mem` / `--no-warn-mem` | 关 | 后出现的那个生效 |
| `[features]` 节 `warn_mem=1` | 关 | 配置文件等效写法，命令行优先 |
| `ARKCC_FEATURE_MEMLINT`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` `0` | 为 `0` 时整个 pass 不编进来；此时 `--warn-mem` 与 `warn_mem=1` 都以 `C3900U` 拒绝，不会假装检查过 |

诊断**不带 armcc 编号**（只对实测过的 armcc 行为用编号），所以 `--diag_suppress` 无法定向关闭；
要关就整体关掉 `--warn-mem`。代价实测：宿主 x86-64 上 `-O2` `+6,584 B` text、`-Os` `+5,516 B`（v0.8.4 四类检查一起量，`ARKCC_FEATURE_ENUMCHECK=0` 隔离），
`data`/`bss` 为零；默认关时 12 个目标产物与旧版逐字节相同。门禁 `tests/run_memlint_tests.py`
（`make test-memlint`）。

### 5.10 `switch` 漏掉枚举值（`--warn-enum`）

语义分析通过之后在 AST 上跑的另一遍检查，只做一件事：**控制表达式的类型是枚举、这个
`switch` 没有 `default:`、而 `case` 标签没有覆盖该枚举的全部枚举值时告警。**

```c
enum Color { RED, GREEN, BLUE };
switch (c) { case RED: break; case BLUE: break; }   /* Warning: ... missing: GREEN */
```

- **按值比对不按名**：`case 0:` 与 `case RED:` 覆盖同一个枚举值；两个枚举值相同时一个
  `case` 覆盖两个 —— 与运行期语义一致。
- **只看类型是枚举的 `switch`**：`switch (int_var)` 即使标签是枚举常量也不查（类型才是
  "这个值来自那个集合"的凭据）。
- **嵌套 `switch` 各自独立判定**：收集 `case` 时不下潜内层。
- **超过 64 个枚举值或 64 个 `case` 整条沉默**：截断比较会把"表外的值"说成"没写"。

**这是 lint，不是"switch 处理了所有取值"的保证**：C 里枚举变量可以合法持有枚举值之外的
值（`int` 强转），这一遍只回答"源码自己声明的枚举值是不是都写了名字"。详见
[ENUMCHECK.md](ENUMCHECK.md)。

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--warn-enum` / `--no-warn-enum` | 关 | 后出现的那个生效 |
| `[features]` 节 `warn_enum=1` | 关 | 配置文件等效写法，命令行优先 |
| `ARKCC_FEATURE_ENUMCHECK`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` `0` | 为 `0` 时整个 pass 不编进来；此时 `--warn-enum` 与 `warn_enum=1` 都以 `C3900U` 拒绝 |

代价实测：宿主 x86-64 上 `-O2` `+1,852 B` text、`-Os` `+1,548 B`，`data`/`bss` 为零。
门禁 `tests/run_enumcheck_tests.py`（`make test-enumcheck`）。

### 5.11 可配置 Pass 管线（`--pipeline` / `--print-pipeline`）

优化与 lint 阶段不再散在 `opt_run()` 的 `#if`/`if` 阶梯和各个调用点里，而是**在一张表里
声明一次、由一个循环执行**（`src/pipeline.c`）。表里的每一行是：阶段名、允许的剖面、`-O`
门槛的形状、自己的开关、以及"没跑时怎么解释"。

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--pipeline=full` | 是 | 每个阶段仍由自己的开关与 `-O` 级别决定，即历史行为；**与不写该选项逐字节相同** |
| `--pipeline=lite` | || 只有 `ast.memlint`、`ast.enumcheck`、`ir.constfold`、`ir.dce` 允许跑，`ir.dce-cfg`/`ir.inline`/`ir.vectorize` 被跳过并留下理由 |
| `--print-pipeline` | || 打印解析后的阶段表（`run`/`skip` + 理由）后继续编译 |
| `[opt]` 节 `pipeline=lite` | `full` | 配置文件等效写法；**非法值报 warning 并保留原值**，不回退 |
| `ARKCC_FEATURE_PIPELINE_DUMP`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` `0` | 只裁掉阶段名与理由字符串；为 `0` 时 `--print-pipeline` 以 `C3900U` 拒绝（空表会被读成"什么都不跑"） |

三条口径：

- **跳过的阶段必须说明理由**，理由必须是实际失败的那一条门槛（`off (-fno-opt-dce)` 不会
  写成 `needs a higher -O level`）；被裁掉的阶段写成 `not compiled into this build`，
  与"用户关了它"分开报。
- **没有 `none` 剖面**：全部关掉就是 `-O0` 且不开 lint 开关，再造一个拼写等于给同一个
  镜像两条生成路径。
- **这一层不改变语义**：`--pipeline=full`（默认）下 80 个 examples 源 × `-O0/-O1/-O2` ×
  `arm/x86-64` 共 480 份 `-S` 产物与 0.8.4 逐字节相同，x86-64 自举的对象哈希基准不变。

顺带修掉的缺陷：`-fno-opt-constfold` / `-fno-opt-dce` 在 0.8.4 及之前**被接受但完全无效**
（旧 `opt_run()` 只看 `-O` 级别），现在由 `GATE_FLAG_AND_LEVEL` 真正生效。

已知局限：`ir.vectorize` 用的是 OR 门，所以宿主 `-O0` 也会跑（历史行为，改它会动 `-O0`
产物）；`lite` 是"阶段上界"而不是 `-O0`，`--pipeline=lite -O2` 仍然跑折叠与 DCE。
详见 [PASS_PIPELINE.md](PASS_PIPELINE.md)，门禁 `tests/run_pipeline_tests.py`
（`make test-pipeline`，27 条断言）。

### 5.12 丢弃返回值（`--warn-unused-result`）

如果一个函数用 `__attribute__((warn_unused_result))`（或 glibc 的
`__warn_unused_result__`、内核 `__must_check` 宏展开出的 `__must_check__`）声明，
并且返回类型不是 `void`，那么把它的调用当成整条语句、值被丢掉时告警：

```c
extern int __attribute__((warn_unused_result)) f(void);
void g(void) { f(); (void)f(); }     /* 前一条告警，后一条沉默 */
```

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--warn-unused-result` | 关 | 打开检查；`--no-warn-unused-result` 显式关 |
| `[features]` 节 `warn_unused_result=1` | `0` | 配置文件等效写法 |
| `ARKCC_FEATURE_UNUSEDRESULT`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` `0` | 特性不在时命令行与配置文件都以 `C3900U` 拒绝并给出重建方法 |

边界：

- `(void)f();` 是唯一被认可的显式丢弃写法（GNU / clang 同义）；
- 通过函数指针调用没有说话的对象（属性不在任何声明上），沉默；
- `void` 返回的被标注函数沉默（没有值可丢）；
- 属性按函数名粘住：头文件里声明带属性、定义不带，仍然告警；
- 一个翻译单元里超过 256 个被标注函数时，报一条 warning 说明检查不完整，
  不静默只查前 256 个；
- 本诊断**不带 armcc 编号**，因此不受 `--diag_suppress` 控制。

它在管线里是 `ast.unusedresult`（`lite` 剖面，无 `-O` 门），`--print-pipeline`
会把它打出来。详见 [UNUSEDRESULT.md](UNUSEDRESULT.md)，门禁
`tests/run_unusedresult_tests.py`（`make test-unusedresult`，19 条断言）。

### 5.x 平铺镜像的 64 位/AEABI 运行时要自己链

后端把 64 位加/减内联成 `ADDS`/`ADC`、`SUBS`/`SBC`（不依赖运行库），其余 64 位运算（`*`、`/`、`%`、`<<`、`>>`、比较）发射标准 AEABI 符号（`__aeabi_lmul`、`__aeabi_ldivmod`、`__aeabi_uldivmod`、`__aeabi_llsl`、`__aeabi_llsr`、`__aeabi_lasr`、`__aeabi_lcmp`、`__aeabi_ulcmp`）。**编译器不会隐式把这些实现塞进镜像**，平铺镜像要自己链：

```sh
./arkcc -target arm -c stdlib/src/arm/aeabi.c          -o aeabi.obj
./arkcc -target arm -c stdlib/src/arm/aeabi_divmod.s   -o aeabi_div.obj
./arkcc -target arm -c stdlib/src/arm/aeabi_float.c    -o aeabi_float.obj   # 软浮点
./arkcc app.c -target arm -c --vector-table -o app.obj
./arkcc -link app.obj aeabi.obj aeabi_div.obj aeabi_float.obj \
        --reloc-data --reloc-text --vector-table -o app.bin
```

`stdlib/src/arm/aeabi_float.c` 是软浮点那一半：`__aeabi_f*`/`__aeabi_d*` 共 30 个入口
（加/减/乘/除、`f2iz`/`f2uiz`/`f2lz`/`f2ulz`、`i2f`/`i2d`、`f2d`/`d2f`、比较与取负），纯整数
实现、单一舍入点、**不调用任何别的 AEABI helper**（`run_arm_softfloat_tests.py` 会静态检查
这一点）。它不是编译器的一部分：不链就不进镜像（体积零代价），链了就按 AEABI 语义工作。
两道门禁都要求通过——主机差分 `tests/softfloat_ref.c`（宿主用 IEEE 双精度当 oracle，
**必须 `-msse2 -mfpmath=sse`**，x87 的双重舍入会把正确实现判成错的）与 ARM 执行门禁
`tests/run_arm_softfloat_tests.py`（用例表编成真实镜像在 ARM 核模型上跑，217 行入口 + 17 步
普通 C 表达式）。

`aeabi_divmod.s` 必须是汇编：`__aeabi_ldivmod`/`__aeabi_uldivmod` 要返回四个寄存器（商 `r0:r1`、余 `r2:r3`），而 `__value_in_regs` 在本编译器里只做解析、不参与 codegen。除零返回 0；移位计数 ≥ 64 返回 0（算术右移按符号填充）——都是显式约定，不会给出随机值。

代价口径：`udivmod64` 是 64 次 restoring 除法，实测**一次 64 位除法约 12.8k 条指令**（`shift64` 整例 9.26M 条）。这是"正确优先"的选择，不是缺陷；需要性能时应避免在内层循环里做 64 位除。

---

### 5.13 中端三检查（`--warn-unreachable` / `--warn-unused-static` / `--warn-recursion`）

三条需要**图**的检查共用一份中端基底（`src/mir.c` 建基本块图与调用图），
只读 IR、不改一条指令，所以开与不开产出的 `.o` 逐字节相同。默认全关：

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--warn-unreachable` | 关 | 不可达代码：无路径可达的极大连续块段报一次 |
| `--warn-unused-static` | 关 | `static` 函数无人调用、地址未被取时报一次 |
| `--warn-recursion` | 关 | 调用图每个成环 SCC 报一次（含自递归） |
| `[features]` 节 `warn_unreachable` / `warn_unused_static` / `warn_recursion` | `0` | 配置文件等效写法 |
| `ARKCC_FEATURE_MIR`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` `0` | 特性不在时三个正选项与 INI key 都以 `C3900U` 拒绝 |

边界（都是刻意的取舍，不是漏实现）：

- 只含 push / `JMP` / `RETURN` / 标签的"phantom 块"不报——irgen 自己在每个
  `if` 分支后和每个函数末尾都会写这种块，报它会让检查在每个函数都响；
  代价是孤立的 `return 2;` 不报（门禁里作为 `registered miss` 断言）；
- `inline` / `__forceinline` 的 static 函数不报（对齐 GCC 的 `-Wunused-function`，
  `<stdarg.h>` 的 `_Generic` 助手就是这种形态）；
- 整份 TU 出现 inline asm 时 `unused-static` 整体沉默：asm 文本里的符号对图不可见；
- 函数指针调用只让环"少看见一条边"，因此只漏报、不误报；
- 三条都排在管线 IR 表**最前**（`constfold` 之前）：lint 必须描述源码，
  折叠之后看到的"不可达"是优化器的产物。

它们在管线里是 `ir.unreachable` / `ir.unused-static` / `ir.recursion`
（都是 `lite` 剖面，无 `-O` 门）。详见 [MIR_CFG.md](MIR_CFG.md)，门禁
`tests/run_mir_tests.py`（`make test-mir`）。

---

### 5.14 循环优化（`--licm` / `--unroll`）

两个循环级变换，都默认关、都要求 `-O1` 以上、都不在 MCU 最小剖面里：

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--licm` / `--no-licm` | 关 | 循环不变量外提：把计算搬进帧临时量，store 留在原地 |
| `--unroll` / `--no-unroll` | 关 | 常量边界的规范 `for` 完全展开（上限 `ARK_UNROLL_MAX`，默认 8） |
| `[features]` 节 `licm` / `unroll` | `0` | 配置文件等效写法 |
| `ARKCC_FEATURE_LICM` / `ARKCC_FEATURE_UNROLL`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` 与 `ARKCC_FEATURE_MIR=0` 为 `0` | 特性不在时正选项以 `C3900U` 拒绝 |

取舍：

- LICM **只搬计算不搬 store**，所以"零次迭代"的循环不会被写入原本不写的变量；
- 白名单只认 32 位字形状的算术，排除 `/` `%`（可陷入）、volatile / complex / 64 位、
  以及一切指针访存（无别名分析）；
- `--unroll` 只接受常量起止、步长 1、直线 body 的单层 `for`；
  `break`/`continue`/`goto`/非规范形状一律不动；
- 两者都排在 `ir.dce` 之后、`ir.dce-cfg` 之前（`ir.licm` / `ir.unroll`）。

详见 [LOOPS.md](LOOPS.md)，门禁 `tests/run_loop_tests.py`（`make test-loop`）。

### 5.15 现代化诊断风格（`--diag_style=modern`）

第三种排版，**纯表现层**：判定、计数、错误上限、退出码一律不变，只有字节形状变了。

```
$ arkcc -c err.c --diag_style=modern
err.c:4:9: error: identifier "y" is undefined [#20]
    4 | 	return y + x;
      | 	       ^
1 error generated.
```

| 形状 | MODERN |
| --- | --- |
| 前端诊断 | `f.c:4:9: error: <消息> [#20]` |
| 只有文件/行 | `f.c:4: error: <消息> [#67]` |
| 无源文件 | `no source: error: <消息> [#5]` |
| 命令行 | `no source: error: command-line: <消息> [#992]` |
| 驱动 / 致命 | `arkcc: fatal error: <消息> [C3900U]`（后面可跟一行 `note:`） |
| 汇总 | `1 error generated.` / `1 warning and 2 errors generated.`（0 的项不写出来） |

取舍：

- **armcc 码保留**，但放到消息之后 `[#20]`，因为它是查表依据；去掉它就把可检索性丢了。
- 回显块用**右对齐 5 列行号 + ` | `**，caret 行同宽；列号口径与 arm 风格完全相同
  （tab 记 1 列、CJK 记 2 列）。
- 不打 `At end of source:`（行号已经在头行里了）。
- `note:` 行只有 modern 有；目前只用在"未知选项"两处提示 `arkcc --help`。
- `--diag_style=clang` 是同一个风格的别名；`arm` / `gnu` / `ide` 的输出**逐字节不变**。
- 裁剪构建（`-DARKCC_FEATURE_DIAG=0`）里 `diag_note()` 是空实现，链接不受影响。

这是**唯一不要求与 armcc 逐字节一致**的风格。详见 [DIAGNOSTICS.md](DIAGNOSTICS.md) §4.1，
门禁 `tests/run_modern_diag_tests.py`（`make test-modern`，35 项检查）。

### 5.16 全程序编译（`--ipo` / `-flto`）

一次调用吃多个 `.c`，在**同一个 IR program** 上做跨文件优化，最后只生成一次代码。

```bash
arkcc --ipo main.c util.c -target arm --cpu Cortex-M7 -O2 --vector-table -o app.bin
```

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--ipo` / `-flto` | 关 | 全程序编译；必须给 `-o` |
| `ARKCC_FEATURE_IPO`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` 为 `0` | 不在时 `--ipo` 以"未编入此构建"拒绝 |

规则：

- 每个文件**独立走前端**（`static` 仍是本文件的），IR **追加**进同一个 program；
- 文件作用域符号改名为 `__ipo<单元>f_/g__<名字>` 并全程序查重（撞了就再加 `_`，
  加不出来就报错）；
- 外部名按链接器规则裁定：weak 输给 strong、两个 strong 函数**报错**、
  `int g;` 两次合并为一个对象、`int g = 1;` 两次报错、`extern` 被定义覆盖；
- 跑**一次**管线，因此 `-O2` 下跨文件内联直接可用（`ir.inline` 本来就是全程序 scope）；
- 内联后无引用的 `static` 函数/对象被剪掉；**程序里出现任何内联汇编就整段跳过剪枝**。

拒绝：`-c`（对象里没有 IR）、`-E`（按文件做）、`-g`（一个 program 只有一个
`source_file`，硬塞会把所有行号挂到第一个文件名下）、`-link`（吃对象）、缺 `-o`、
输入是 `.s` / `.o`。单文件用 `--ipo` 与普通编译**逐字节相同**。

详见 [IPO_LTO.md](IPO_LTO.md)，门禁 `tests/run_ipo_tests.py`（`make test-ipo`，19 项检查）。

### 5.17 跨 TU 常量传播（`--const-global`）

把"读一个 `const` 对象"折成立即数。`--ipo` 让跨文件的定义与读者处在同一个 program 里，
这条 pass 才有信息可用；但**单文件里的 `static const` 同样折**。

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--const-global` / `--no-const-global` | 关 | `-O1` 及以上；`--no-` 用于 ini 里默认打开时按次关掉 |
| `ARKCC_FEATURE_CONST_GLOBAL`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` 为 `0` | 不在时选项以"未编入此构建"拒绝 |

只有同时满足下列条件的对象才折，任何一条不满足就保留 load：

- `const` 且有标量整型初值、**不是** `extern`；
- 全程序 IR 里没有任何 `IR_STORE_GLOBAL` / `IR_PUSH_GLOBAL_ADDR` 命中它，也没有出现在
  别的对象的 `init_sym` / `init_refs[]` 里（地址外泄就无法证明谁经指针写它）；
- 不是 `volatile`、不是数组 / `struct` / `union` / 函数、`type_size == 4`
  （`long long` / `double` 占两个字，`IR_PUSH_INT` 只压一个字）；
- 没有 `__at`、没有 `section`、不是 `__thread`、不是 `__global_reg`。

`--print-pipeline` 会打出 `run   ir.const-global`（关时 `skip ... off (--const-global)`）。
默认关时**体积与代码逐字节不变**。

详见 [IPO_LTO.md](IPO_LTO.md) §8，门禁 `tests/run_constglobal_tests.py`
（`make test-constglobal`，15 项检查）。

### 5.18 对象里的 IR 载荷与链接期重编（`--obj-ir` / `-link --lto`）

`-c --obj-ir` 把"管线之前"的整个程序序列化后追加在 `ARKOBJ2` 对象末尾；
`-link --lto` 读回来、合并、跑一遍管线、重新出码。结果与 `--ipo` **逐字节相同**
（同一条管线、同一份 IR、同一套池布局）。

```bash
arkcc -c --obj-ir -O2 -target arm main.c -o main.o
arkcc -c --obj-ir -O2 -target arm util.c -o util.o
arkcc --lto -link main.o util.o -O2 -target arm --vector-table -o app.bin
```

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `--obj-ir` / `--no-obj-ir` | 关 | 只在 `-c` 下有效；汇编输入与文本后端（`-target c`）拒绝 |
| `--lto` | 关 | 只在 `-link` 下有效；**必须写在 `-link` 之前**，否则会被当成对象名截断收集 |
| `ARKCC_FEATURE_OBJ_IR`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` 为 `0` | 不在时两选项以"未编入此构建"拒绝 |

规则：

- 载荷是**未优化**的 IR：钩子在 `pipeline_run_ir()` 之前，所以 `--lto` 与 `--ipo`
  走的是同一条管线、同一份输入，这是"逐字节相同"的来源；
- 载荷**追加在重定位表之后**：老读者读到表就停，因此带载荷对象照样能被 plain
  `-link` 链接，产出与不带载荷**同一镜像**；
- 合并按命令行顺序追加四个池并 remap 索引（`IR_PUSH_STR.val` / `IR_PUSH_FLOAT.val`
  / `IR_CALL.aux2`），池不去重——这正是 `--ipo` 的布局，所以机器码能复现；
- 同名 `static` 经往返仍是 `__ipo<单元>f_/g__<名字>`，两个单元不会互相并掉；
- 载荷缺失 / 损坏 / 版本不符一律**具名报错且不写输出文件**（少合并一个单元等于
  错答案，比链接失败危险得多）。

拒绝：`--lto` 与 `-c` / `-E` / `-g` / 缺 `-o` / 无输入；`--obj-ir` 与汇编输入、
文本后端。版本兼容取硬相等，不向前兼容。

详见 [OBJ_IR.md](OBJ_IR.md)，门禁 `tests/run_objir_tests.py`（`make test-objir`，
26 项检查）。

### 5.19 部分链接（`-r`）：合并多个对象

`-r` 是 `-link` 的修饰符：读 N 个 `ARKOBJ2` 对象，把机器码、符号表、重定位表各合并
一份，写出一个**新的 `ARKOBJ2` 对象**（不是镜像）。它必须是一个"可替换"的中间步骤
——`-link` 一个 `-r` 产物与直接 `-link` 那 N 个对象**逐字节相同**。

```bash
arkcc -c -O2 -target arm a.c -o a.o
arkcc -c -O2 -target arm b.c -o b.o
arkcc -r -link a.o b.o -o ab.o
arkcc -link ab.o --vector-table -o app.bin
```

| 开关 | 默认 | 说明 |
| --- | :---: | --- |
| `-r` | 关 | 必须与 `-link` 同时出现，写在 `-link` 前后都可以；必须给 `-o` |
| `ARKCC_FEATURE_PARTIAL_LINK`（编译期） | 宿主 `1`、`ARKCC_PROFILE_STM32_MIN` 为 `0` | 不在时 `-r` 以 `C3900U` 拒绝 |

规则：

- **机器码作准**：合并的是机器码而非 IR 载荷，因此**带 `--obj-ir` 载荷的对象被具名
  拒绝**（并提示改用 `-link --lto`）——静默丢载荷会让"之后还能 LTO"变成假话；
- 代码按命令行顺序首尾相接，符号 `offset += base`；`riscv32` 对象在已见过 ISA 标签
  之后按 16 字节对齐（与 `-link` 一致）；
- 全局对象（`OBJ_SYM_TYPE_DATA`）的**绝对地址不变**，数据段不搬；
  `X86_RELOC_SELF_BASE` 就地加 base 后丢弃，与 `-link` 逐字一致；
- `__arkcc_ram_start/end` 描述符原样保留，因此**一次 `-r` 最多合并一个拥有 RAM 的对象**；
- 混用 riscv32 与非 riscv32、非对象文件、表被截断、表后有多余字节、同名强定义地址
  不同、`--reloc-text` 基址不一致，一律**具名报错且不写输出文件**；
- 不裁剪符号、不生成向量表、不做 ISA 转换；被引用但未定义的名字允许留到最终 `-link`。

拒绝：`-r` 缺 `-link` / 与 `--lto` 同用 / 与 `-c`、`-S`、`-E`、`-MMD` 同用 /
缺 `-o` / `-link` 后没有对象。

详见 [PARTIAL_LINK.md](PARTIAL_LINK.md)，门禁 `tests/run_partiallink_tests.py`
（`make test-partiallink`，27 项检查）。

### 5.20 未被引用的 `static` 函数不再发射

`static` 函数只有本翻译单元能叫到（C11 6.2.2p3）。本单元从未提到它，它就不可能运行，
函数体只是躺在对象文件里的字节。ARK 过去对**每个**函数体都发射代码，于是「包含了头文件
但没调用」这种最常见的形态会带出死代码；一旦这段死代码引用了「只声明未定义」的外部对象
（典型例子：CMSIS 的 `ITM_SendChar()` 引用调试器提供 RAM 的 `ITM_RxBuffer`），对象写出
阶段就会拒绝：

```
Error: reference to the global 'ITM_RxBuffer', which this translation unit only declares; ...
```

现在 `ir_drop_unused_static()` 在 IR 层删掉不可达的 `static` 函数（`static inline`、
`__STATIC_INLINE` 与普通 `static` 一视同仁）。它挂在 `ark_emit_program()` 这个唯一收口处，
所以单文件、`--ipo`、`-link --lto`、`-S` 走的是同一条路径，`-O0` 同样生效。

- **存活判据**：从被保留的函数出发（`IR_CALL` 与 `IR_PUSH_FUNC` 的函数地址被取用都算一条边），
  再加上全局初始器里出现的符号（`init_sym` / `init_refs`）、`alias` 目标，以及**原始汇编
  文本里点到名**的候选（`IR_ASM` 语句与 `__asm` 整函数体都做子串搜索；读不出来时由链接期
  报 undefined，是响亮失败而不是错镜像）；
- **不删**：`__attribute__((used))`、`unused`、`weak`、`constructor`、`destructor`、
  `interrupt`、`naked`、`alias` 目标、`main`，以及入口点名（`Reset_Handler`、
  `HardFault_Handler`、`SysTick_Handler` 等，链接脚本与向量表可能按名字引用）；
- 默认生效、无开关（这是正确性修复，不是优化）；`-v` 时打印删掉了几个函数；
- 作者的两条逃生门：`__attribute__((used))` 保住一个没有 C 引用的 `static`；
  `--warn-unused-static` 在 pipeline 更早处运行，所以函数体不进镜像了仍然会告知。

95 个 TU 的 HAL 语料（`-O2`，Cortex-M4）：18,151 → **16,414 条（−1,737 / −9.57%）**，
95 个 TU 全部变小、无一变大；叠 `-fopt-vreg` 时 18,151 → **15,613 条（−2,538 / −13.98%）**。
「包含一堆头文件、函数体一个都不用」的 TU 直接归零。细节见 [DEADSTATIC.md](DEADSTATIC.md)。

门禁 `tests/run_deadinline_tests.py`（`make test-deadinline`，24 项检查）：删掉的两种形态、
每一种"必须保留"的形态（含入口点名与 `used` 的反假通过）、`-S` 与 `-c` 行为一致、
asm 点名则保留 / 未点名则照删。

## 6 在 Windows 上测试

### 6.1 推荐流程：c 后端

`c` 后端把 IR 翻译成标准 C 源码。这是**离硬件最远、反馈最快**的测试通道，日常开发强烈推荐：

```powershell
.\arkcc.exe examples\struct_test.c -target c -S -o out.gen.c
gcc out.gen.c -o out.exe
.\out.exe
echo $LASTEXITCODE
```

`examples\run_tests.ps1` 已把上述步骤自动化：

```powershell
powershell -ExecutionPolicy Bypass -File examples\run_tests.ps1
```

**仓库里的门禁脚本**（都是可直接重跑、失败即非 0 退出的脚本；数字是 2026-11-02 的实测值）：

| 门禁 | 覆盖什么 | 判据 | 实测 |
| --- | --- | --- | --- |
| `run_full_test.ps1` | 73 个样例 ARM 发射 + C 后端执行 | 每个样例的退出码不得为负（崩溃），并自检 IR 生成门；某样例若按设计无法单对象 emit，必须记成 `EXPECTED-FAIL` 并写清理由 | `PASS=73 FAIL=0 CRASH=0`（`c99_armcc5_compat_test.c` 的 ARM 侧记 `EXPECTED-FAIL`：`errno` 的存储定义在 `stdlib/src/errno.c`，单对象镜像没有通道带另一个编译单元的数据地址），`SELFCHECK irgen-gate: OK` |
| `examples\run_tests.ps1` | 75 个样例的 ARM 发射 + C 后端执行 | 退出码必须等于样例头部 `Expected exit code: N`；skip 与 pass 分开计数 | `asserted pass 71 / failed 0 / skipped 4` |
| `run_asm_test.ps1` | `.s/.asm` 输入路径 | 产物尺寸 + ARKOBJ2 头 + 与 armasm 黄金字节逐字节相同（28 条指令，含 `BKPT`、三操作数 `MUL`、6 条**低寄存器** extend 形式）+ 未知助记符与三寄存器 `MUL` 都必须失败 | `pass=18 fail=0` |
| `run_tests_x86.ps1` | `x86` / `x86_64` 后端 | emit 成功、GAS 语法接受、`x86` 的真别名（`i386`/`i686`/`*-msvc`）字节等价、`x86_64` **必须不是** `x86` 的别名且产物含 64 位寄存器、三条负向对照 | `pass=85 fail=0 skip=2`（`gcc` 不在 PATH 时两项 SKIP） |
| `tests/run_x86_64_image_tests.py` | `x86_64` 执行级 | 39 个单文件用例的 `main` 返回值 == 程序之外算出的常量（含初始化全局数组 / 字符串指针 / 静态函数指针表三个**静态绝对寻址**锚点，`sizeof` 成员数组、`sret` 拷贝、指针数组初始化三个自举期才暴露的锚点，以及 `[symbol+disp]` 的单 TU / 跨 TU 两条锚点）；三个双对象 `-c` + `-link` 跨 TU 用例；未解析符号必须被拒且不留镜像；期望值 +1 必须判 DIFF | `44 passed, 0 failed, 0 skipped`（`make test-x86-64`），详见 6.3.1 |
| `tests/run_x86_64_selfhost.py` | `x86_64` **自举** | 编译器把自己 34 个 TU 编成对象、链成平铺镜像、在 unicorn 上跑起来，再编一份 payload，产物必须与宿主对象**逐字节**相同（长度 + fnv-1a）；同一 payload 的汇编文本另行对比，用来把差异定位到代码生成还是汇编器 | `PASS self-host: byte-identical object`（2130 B / `fnv=28c333dc`），`make test-x86-64-selfhost`，详见 [X86_64_BACKEND.md](X86_64_BACKEND.md) §7.1 |
| `run_link_test.ps1` | `-c` + `-link` 多对象 | ARKOBJ2 头、RAM 描述符、**输出不是原始对象拼接**、镜像长度 == 两对象代码长度之和、重叠必须报错且不留产物 | `pass=17 fail=0` |
| `run_arm_exec_test.ps1` | ARM **执行级**（编译→链接→QEMU 真跑） | 向量表 SP/reset 向量合法（reset 向量必须带 Thumb 位）、两个不同负载分别返回 8 与 3、负向对照必须被拒；QEMU 缺失时 `exit 2` | `pass=13 fail=0` |

### 6.2 无硬件情况下验证 ARM 后端

**本机可用的验证手段**（开发机上没有 `arm-none-eabi-*`，WSL 也被禁用；QEMU 需另行安装，见第 4 层），所以 ARM 侧靠以下四层，全部是仓库内可重跑的门禁：

1. **汇编层冒烟**：`examples/run_tests.ps1` 对每个样例跑 `-target arm -S`，只要后端发不出汇编就算失败。
2. **汇编码逐字节取证**：`run_asm_test.ps1` 里内置一段 28 条指令（TST/CLZ/SXTB/SXTH/UXTB/UXTH/SVC/MOVS/SADD16/BKPT/MUL，含高寄存器形式，以及 6 条 `Rm != r6` 的低寄存器 extend 形式）在 armcc5 `armasm` 上取到的**黄金字节串**，要求 arkCC 的二进制输出与之逐字节相同。取证方法（可复现）：

```powershell
# Keil 装在 D:\Keil_v5（不是 C:\Keil_v5）；AREA 行不要写 THUMB 属性，
# thumb 由命令行 --thumb 决定，否则报 A1221E。
& "D:\Keil_v5\ARM\ARMCC\bin\armasm.exe" --thumb --cpu Cortex-M4 ref.s -o ref.o
& "D:\Keil_v5\ARM\ARMCC\bin\fromelf.exe" -c ref.o    # --bin 对 ET_REL 不产出文件
```

   `fromelf -c` 反汇编清单的 hex 列就是黄金字节（小端半字序）。该校验**不依赖**本机是否装 Keil，因为黄金字节已固化在脚本里。

   **为什么低寄存器 extend 形式必须单独列出**：`UXTH` 的 16 位 T1 基址是 `0xB280`，
   早期写成了 `0xB2B0`，而 `0xB2B0 = 0xB280 | (6 << 3)`，等于把 `Rm` 恒置成 `r6`。
   原来的黄金样例只有 `UXTH r5, r6`——`Rm` 正好是 `r6`，两种基址给出同一字节，
   所以门禁全绿而 `UXTH r0, r0` 被静默编成 `UXTH r0, r6`（实测后果：
   `(uint16_t)0x2000` 变成 `sp & 0xFFFF`，`GPIOC->BSRR` 被写成 `0x0FC00000`）。
   现在样例里有 `UXTH r0,r0`(0xB280)、`UXTH r1,r2`(0xB291)、`UXTH r7,r7`(0xB2BF)、
   `SXTH r0,r0`(0xB200)、`SXTB r3,r4`(0xB263)、`UXTB r0,r1`(0xB2C8)，
   七条 extend 字节都与 `armasm 5.06` 实测一致。
3. **汇编输入门禁**：`run_asm_test.ps1` 同时验证 `.s` 输入的产物尺寸、ARKOBJ2 头、以及"未知助记符必须大声失败"（负向对照）。
4. **执行级验证**：`run_arm_exec_test.ps1` 把三个对象（C 启动代码 / 汇编 semihosting 陷门 / C 工作负载）用 `-c` 编译、`-link --scatter` 链接成裸镜像，再交给 `qemu-system-arm` **真的跑起来**，工作负载结果由 semihosting 退出码取回。判据是向量表合法（SP=0x20040000、reset 向量带 Thumb 位）加两个**不同**负载分别返回 8 与 3（常数或忽略退出码都过不了），外加一条负向对照（拿 9 去比必须被判失败）。QEMU 缺失时脚本 `exit 2` 并打印 `SKIP cannot verify`，不会静默变绿。

```powershell
$env:ARKCC_QEMU = 'D:\qemu\mingw64\bin\qemu-system-arm.exe'   # 或者用 -Qemu 参数
powershell -ExecutionPolicy Bypass -File run_arm_exec_test.ps1
```

**QEMU 侧的四个硬事实**（本轮实测或查源码确认）：

- MSYS2 的 `qemu` 包**只有** `qemu-system-*`，没有用户态 `qemu-arm.exe`。裸机执行级验证本来就要 system 模式，`-machine mps2-an385`（Cortex-M3，代码基址 0）足够：`-kernel <raw.bin>` 把裸二进制放到 0，配 `-nographic -semihosting-config enable=on,target=native`。
- **Cortex-M 的 semihosting 陷阱是 `BKPT 0xAB`，不是 `SVC 0xAB`**：QEMU 只在 `!ARM_FEATURE_M` 时把 SVC 交给 semihosting，M-profile 走 `trans_BKPT` 的 `imm==0xab`（`target/arm/tcg/translate.c`）。夹具 `tests/arm_exec/sh_call.s` 因此用 `BKPT 0xAB`。
- **向量表里的地址必须置 Thumb 位**：异常入口从向量 bit0 装载 EPSR.T，偶数地址进 INVSTATE UsageFault 直接 lockup。真实 STM32 的向量表本来也是奇数地址，所以这条修在编译器里（`arm_link()` 与 `ld_build_vector_table()` 两处），不是修在夹具里。
- 退出码用 `SYS_EXIT_EXTENDED(0x20)` + `{reason=0x20026, code}`；`SYS_EXIT(0x18)` 在部分版本上会退化成 0，不能用。

**这一层抓到的三个编译器缺陷**（都已修复，回归已进对应门禁）：① 向量表未置 Thumb 位——任何真实板子都启动不了；② 汇编器 `SVC`/`BKPT` 遇到不带 `#` 的立即数（`SVC 0xAB`）静默编成 0；③ 汇编器 `MUL` 只解析两个操作数，`MUL r2, r2, r1` 被编成 `MUL r2, r2, r2`，使**所有整数取模都算成 q\*q**（`308 % 61` 返回 27 而不是 3）。

**仍是缺口**：没有 STM32 硬件，所以"板载产物烧回 Flash 再跳转执行"这一层未验；x86 侧仍不跑程序（MinGW `gcc -m32` 只能汇编不能链接），见 6.3。

### 6.3 测试 x86 / RISC-V 后端

`x86` 后端产出的是 **i386（32 位）cdecl** GAS 汇编，不是 x86-64：

```powershell
.\arkcc.exe foo.c -target x86 -S -o foo.s
gcc -m32 -c foo.s -o foo.o    # 只校验 GAS 是否接受（本机 MinGW 没有 32 位 CRT，无法链接执行）
```

`-target x86_64` 曾经是同一后端的别名，现在是**独立的 SysV AMD64 后端**：8 字节指针、
`rdi rsi rdx rcx r8 r9` + `xmm0-7` + 右到左 8 字节栈槽、0x400000 平铺镜像（数据 RIP 相对）、
自带 64 位编码器。两边的字节输出不再相同，也没有"等价"这回事。

```powershell
.\arkcc.exe foo.c -target x86_64 -o foo.bin        # 平铺镜像，可直接在 64 位核上跑
.\arkcc.exe foo.c -target x86_64 -S -o foo.s       # 看 SysV 汇编
```

**执行级验证**：`tests/run_x86_64_image_tests.py`（`make test-x86-64`）把 39 个程序编成
0x400000 的镜像、在 unicorn 的 64 位核上跑 `main`，逐个断言一个**在程序之外算出来的常量**；
另有两段自检——未定义的外部符号必须被拒绝且不留镜像（否则 `call foo` 退化成 `call +0`，
镜像自己调自己而 arkcc 退出 0），以及「期望值 +1」必须被判成 DIFF。

**自举验证**：`tests/run_x86_64_selfhost.py`（`make test-x86-64-selfhost`）用 x86-64 后端把编译器
自身 24 个源文件编成对象、与探针和 libc stub 链成平铺镜像，在 unicorn 的 64 位核上**跑那份自举编译器**，
再让它编一份 payload；产出对象必须与宿主 arkcc 的对象**逐字节相同**（当前 2130 字节、
`fnv=28c333dc`）。它证明的是「后端覆盖了编译器自己用到的全部语言子集/IR/汇编语法」，
**不**证明「产出了一个能在真实操作系统上直接执行的编译器二进制」——平铺镜像没有 ELF/PE 头、
没有系统调用层，`main` 与 libc 都是探针供的。详见 [X86_64_BACKEND.md](X86_64_BACKEND.md) §7.1。

**i386 侧没有本机链接环，但有执行级回路**：MinGW 的 `gcc -m32` 只能汇编不能链接（缺 32 位 crt 与
`_main`/`_printf` 前缀），所以 i386 的 emit / GAS 语法 / 负向对照仍由 `run_tests_x86.ps1` 覆盖。
执行级则在 x86-64 门禁里给每个程序再编一次 32 位、再跑一遍，**用同一套期望值判定**——
不符即判 FAIL，而不可编译或跑不起来按 SKIP 记。它曾有四处历史缺陷（浮点 `movq needs an xmm operand`、64 位算术
`UC_ERR_EXCEPTION`、>8 字节结构体按值传参结果错、**本地数组下标读到错的元素**——32 位帧映射
原先写成 `[ebp-(48+off)]`，帧偏移递增对应地址递减，而下标按地址递增），v0.8.2 已全部修完。
详见 [X86_64_BACKEND.md](X86_64_BACKEND.md) §5。

**`[symbol+disp]` 也已修好（0.8.7）**：`mov eax, [g+4]` 这种"全局符号 + 常量偏移"过去直接被拒
（`arkcc: Error: [symbol+disp] is not supported`），而只要程序里有 8 字节全局对象
（`double` / `long long` / 指针），读它的第二块就是这个形态，所以**任何带 `double` 全局变量的
i386 程序都编不出来**，那条用例长期只能标 SKIP。修法是让重定位**自带 addend**：32 位绝对记
`X86_RELOC_ABS32_ADDEND`(8)、64 位 RIP 相对记 `X86_RELOC_PC32_ADDEND`(9)，站点里存常量偏移，
链接期结算成 `target + site`（32 位先折 addend 再加镜像基址）。门禁锚点为 `x86_sym_plus_disp`
（单 TU 读 `struct{int,double}` 的 `double` 字段与 `double[2]` 的元素）与 `sym_plus_disp_cross_obj`
（跨 TU 读 `extern double gd` 的 `[gd+4]` 与 `extern struct S gs` 的 `[gs+8]`），x86_64 与 i386
两侧都跑执行级。详见 [X86_64_BACKEND.md](X86_64_BACKEND.md) §5.6。

#### 6.3.1 镜像加载基址、对象自基址与 addend 重定位

平铺镜像（`-target x86_64 -o a.bin`）没有加载器，所以**基址是编译期烘死的**：

| 目标 | 镜像加载基址 | 代码里的全局引用 |
| --- | --- | --- |
| `x86`（i386 cdecl） | `0` | 32 位绝对地址（与参考臂把镜像 mem_map 到 0 一致） |
| `x86_64`（SysV AMD64） | `0x400000` | 代码/数据访问 RIP 相对（与位置无关），但**静态绝对指针**（`const char *msg = "hi";`、静态函数指针表、`&g` 形式的初始化器）写的是 `0x400000 + 偏移` |

i386 保持基址 0 是为了让 32 位参考臂的行为一处不变；x86_64 的 `0x400000` 与
`tests/run_x86_64_image_tests.py` 的 `IMAGE_BASE` 是同一个常量。ARM 侧同理把
flash base（`0x08000000`）烘进镜像，语义一致——静态初始化器里的绝对地址**做不到**
位置无关，把基址写死并写进文档，比留一个"看起来能重定位"的假象更诚实。

**对象模式（`-c` + `-link`）**：对象体在链接时会被拼到某个 base 之后，所以对象里的
绝对引用不能是"镜像基址 + 对象内偏移"，而必须是"**对象自身 base** + 对象内偏移"。
实现上这类站点在 `-c` 时按对象相对偏移写好，并标成重定位类型 `X86_RELOC_SELF_BASE`（7）；
链接器**读入对象时**（此时 base 已知、对象体已在输出缓冲里）直接就地加上 base，
不进重定位表——所以它不会被判成"未解析符号"，也不需要给局部量取一个全局符号名
（取名字会污染命名空间，并可能撞出 duplicate strong symbol）。站点越界即
`ARK_ERR_LINK` 并打印明确诊断，不产出镜像。

这条路径上踩过的三个坑都留在门禁里当防假绿锚点：`data_array_init`
（`int g[4]={1,2,3,4}`：`.quad` 曾把高半字写成 0 ⇒ `{1,0,3,0}`）、`rodata_ptr`
（`const char *msg="hello"`：跨对象引用曾留 0）、`fptr_table`（静态函数指针表：
曾全部指向镜像起点），以及 `globals_two_objs`（跨 TU 全局数据 + 字符串）。前三个的
共同根因是 x86 内置汇编器**操作数预解析把整行吃掉了**，伪指令
（`.long/.quad/.byte/.word/.zero/.skip/.space/.asciz`）于是从行尾开始解析 ⇒ 一个字节都不发射，
标签位置正确但身后 0 字节；`-S` 文本路径走的是 GAS，看不出这类问题，
只有在 `-o`/`-c` 的字节级产物上跑执行级门禁才会暴露。

**`[symbol+disp]` 用站点自带的 addend 结算（类型 8 / 9）**：`mov eax, [g+4]` 里那个 `disp`
就是 addend，但 `-c` 时符号地址还不知道，所以它不能像 `SELF_BASE`(7) 那样在对象读入时补 base。
做法是让重定位自带 addend：32 位绝对用 `X86_RELOC_ABS32_ADDEND`(8)，链接期算成 `target + site`
（先折 addend、再加镜像基址）；64 位 RIP 相对用 `X86_RELOC_PC32_ADDEND`(9)，链接期算成
`target - (pc + 4) + site`。汇编期由 `xa_add_ref_a()`（`xa_add_ref()` 的带 addend 版本）把常量
偏移写在站点上，`xa_modrm_mem()` 的 `[symbol]` 无 base/index 分支不再对 `disp != 0` 报错；
`resolve_refs_x()` 在汇编结束后若标签仍未解析且 addend 非零，就把 5→9、4→8 重定型。
`-S` 文本路径不受影响，因为它把这件事交给 GAS。

```powershell
.\arkcc.exe foo.c -target riscv32 -S -o foo.s
riscv32-unknown-elf-gcc foo.s -o foo.elf    # 需自行安装对应工具链，本机未装
```

### 6.4 CI（持续集成）

仓库里有两份流水线配置，做的事完全一样：**宿主 gcc 构建 arkcc → `pip install unicorn` → `make test`**。

| 文件 | 平台 |
| --- | --- |
| `.workflow/main-pipeline.yml` | Gitee Go（`build@gcc` 插件，Ubuntu 镜像）——仓库主线在 Gitee，这是真正会跑的那条 |
| `.github/workflows/ci.yml` | GitHub Actions（`ubuntu-latest`），镜像到 GitHub 时才生效 |

CI 覆盖的是 `make test` 的全部内容：四个后端的 emit 冒烟 + 四个执行级门禁
（stdlib on unicorn ARM、install 后按安装树构建并运行、`--reloc-text`、x86-64 平铺镜像）。
它**不**覆盖：PowerShell 门禁（Windows 专用）、需要 `arm-none-eabi-as` / `riscv32-unknown-elf-gcc` /
`libgcc.a` 的交叉对拍、需要真实 armcc 的诊断逐字节比对、`make stm32`、以及板载自托管。
缺工具链的门禁一律自己打印 `SKIP: <实测原因>`；流水线配置里没有 `|| true`，不会把缺依赖变成绿灯。
细节见 [CI.md](CI.md)。

为此把 Makefile 里九处 `-o nul` 改成 `-o $(NULLDEV)`（Windows 仍是 `nul`，其他平台是 `/dev/null`），
并把 `test-x86` / `test-riscv` 也挂进 `test`。

---

## 7 STM32H743 + Keil MDK 工程

工程位于 [mdk/STM32H743_ArkCC/](../mdk/STM32H743_ArkCC)。

### 7.1 工程概览

| 项目 | 取值 |
| --- | --- |
| 芯片 | STM32H743VIT6（Cortex-M7，2 MB Flash，1 MB SRAM，480 MHz） |
| 编译器 | **ARM Compiler 5（armcc 5.06 update 7，build 960）**；亦可使用 armclang |
| Scatter | [Linker/STM32H743VITx_FLASH.sct](../mdk/STM32H743_ArkCC/Linker/STM32H743VITx_FLASH.sct) |
| 启动文件 | [Startup/startup_stm32h743xx.s](../mdk/STM32H743_ArkCC/Startup/startup_stm32h743xx.s) |
| 用户程序 | [User/main.c](../mdk/STM32H743_ArkCC/User/main.c) |
| STM32 自举入口 | [port/stm32/main_stm32.c](../port/stm32/main_stm32.c) |
| Flash 区域 | `0x08000000 0x00200000` |
| DTCM 区域 | `0x20000000 0x00020000`（128 KB） |
| AXI SRAM | `0x24000000 0x00080000`（512 KB），用于放置 `.ark_heap` + `.ark_code` + `.ark_buf` |
| armcc5 构建脚本 | [build_stm32_armcc.ps1](../build_stm32_armcc.ps1) |
| 仅集成 ARM 后端 | 为节省 Flash |

#### 7.1.1 armcc5 命令行关键参数

`build_stm32_armcc.ps1` 使用以下 armcc5 编译选项：

| 选项 | 说明 |
| --- | --- |
| `--cpu=Cortex-M7` | 目标 CPU 选择 |
| `--thumb` | Thumb-2 模式 |
| `-O0` | 关闭优化（便于调试） |
| `-g` | 生成调试信息 |
| `--c99` | C99 模式（armcc5 默认 C90，arkCC 源码需要 C99 的混合声明） |
| `--apcs=interwork` | ARM/Thumb 互操作 ABI |
| `-DARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN` | 启用 STM32 最小配置 profile |

armlink 关键选项：`--scatter=<sct>`，并通过 `system_stm32h7xx.c` 中的 `__user_initial_stackheap` 重定向消除 semihosting 依赖。

工程文件列表（按 Keil "Source Group" 组织）：

- **Application/User**：`main.c` `stm32h7xx_it.c` `stm32h7xx_hal_msp.c` `system_stm32h7xx.c` `bsp_w25q.c`
- **Application/Startup**：`startup_stm32h743xx.s`
- **ArkCC/Core**：`..\..\src\compiler.c` `lexer.c` `parser.c` `sema.c` `ir.c` `irgen.c` `ast.c` `type.c` `symtab.c` `memory.c` `preproc.c` `codegen_common.c` `cpu.c` `scatter.c` `config.c` `opt.c` `diag.c` `diag_msg_table.c`
- **ArkCC/Backend**：`..\..\src\backend\registry.c` `..\..\src\backend\arm\backend_arm.c`
- **ArkCC/Port**：`..\..\port\stm32\platform_stm32.c` `..\..\port\stm32\flash_fs_stm32.c`
- **Drivers/HAL**：占位头文件位于 `Drivers/CMSIS/Device/ST/STM32H7xx/Include/`

> 注意：在 armcc5 路径下，`port/stm32/main_stm32.c` 不参与编译；MDK `User/main.c` 提供独立的 `main()`，调用 `ark_compile()` 后把生成的机器码通过 `arkcc_on_output()` 输出到 UART。

### 7.2 五步启动

#### 方式 A：用 armcc5 命令行构建（推荐）

无需 Keil IDE，一行 PowerShell 脚本即可完成全部构建：

1. **安装 Keil MDK 5.x（含 armcc 5.06 update 7）**
   确认 `D:\Keil_v5\ARM\ARMCC\bin\armcc.exe`、`armlink.exe`、`fromelf.exe`、`armasm.exe` 存在，并加入 PATH（脚本支持自动探测该路径）。
2. **运行构建脚本**
   ```powershell
   cd "<ark-cc-repo-path>"
   powershell -ExecutionPolicy Bypass -File build_stm32_armcc.ps1
   ```
   脚本会：编译 16 个核心 `.c` + 2 个 ARM 后端 + 2 个 STM32 port + 5 个 MDK 用户 `.c` + 1 个启动 `.s`，链接生成：
   - `bootstrap_x86\armcc_objs\arkcc_stm32.elf`
   - `bootstrap_x86\armcc_objs\arkcc_stm32.hex`
   - `bootstrap_x86\armcc_objs\arkcc_stm32.bin`
3. **烧录固件**：用 ST-Link Utility / Keil FlashTool / openocd 把 `arkcc_stm32.hex` 烧到 0x08000000。
4. **准备 W25Q 上的源文件**（参见 [7.3 烧录文件到 W25Q](#73-烧录文件到-w25q)）。
5. **在串口查看输出**：连接 PA9/PA10，115200 波特率，应看到：
   ```
   === Ark C Compiler on STM32H743 ===
   Compiling /app/main.c from W25Q...
   Exit code: <int>
   ```

#### 方式 B：用 Keil MDK IDE 构建

1. **填入官方 CMSIS / HAL**
   将 STM32CubeH7 中的 `Drivers/CMSIS/**` 与 `Drivers/STM32H7xx_HAL_Driver/**` 覆盖工程占位文件；随后在 Keil 中将需要使用的 `stm32h7xx_hal_*.c` 加入 `Drivers/HAL` 分组。
2. **完成初始化代码**
   使用 STM32CubeMX 生成，或手写以下函数（位于 `User/`）：
   - `SystemClock_Config`（480 MHz PLL）
   - `MX_GPIO_Init`
   - `MX_USART1_UART_Init`（115200 8N1，PA9/PA10）
   - `MX_SPI1_Init`（SCK PA5，MISO PA6，MOSI PA7，CS PA4）
   - 在 `stm32h7xx_hal_msp.c` 中添加 MSP 钩子。
3. **准备 W25Q 上的源文件**
   参见 [7.3 烧录文件到 W25Q](#73-烧录文件到-w25q)。
4. **构建并烧录**
   用 Keil 打开 `mdk/STM32H743_ArkCC/ArkCC.uvprojx`，Build -> Download。
5. **在串口查看输出**
   连接 PA9/PA10，115200 波特率，应看到：
   ```
   === Ark C Compiler on STM32H743 ===
   Compiling /app/main.c from W25Q...
   Exit code: <int>
   ```

### 7.3 烧录文件到 W25Q

W25Q128 需要一个极简文件索引表 + 文件数据：

```text
0x000000   FileEntry[32]   每项 32 B = char name[24] + uint32 offset + uint32 size
0x010000   /app/main.c     用户源代码
0x050000   /app/lib.h      ...
```

`FileEntry` 结构位于 [port/stm32/flash_fs_stm32.c](../port/stm32/flash_fs_stm32.c)。

主机侧极简脚本（Python，可自行扩展）：

```python
import struct
def make_image(files):
    table = bytearray(32 * 32)
    body = bytearray()
    base = 0x010000
    for i, (name, data) in enumerate(files):
        n = name.encode()[:24].ljust(24, b'\0')
        struct.pack_into('<24sII', table, i*32, n, base, len(data))
        body += data
        base += (len(data) + 4095) & ~4095
    return bytes(table) + bytes(0x10000 - len(table)) + bytes(body)
```

然后通过 ST-Link/串口把镜像写入 W25Q（注意 4 KB 扇区擦除）。

### 7.4 内存与缓冲区

arkCC 在 STM32 上使用三层内存区域：

| 段 | 区域 | 大小 | 用途 |
| --- | --- | --- | --- |
| `.text` (含 `.rodata`) | Flash @ 0x08000000 | ~148 KB | 代码段（约 7.3% Flash 占用） |
| `.data` + `.bss` (DTCM) | DTCM @ 0x20000000 | ~19 KB | 全局变量、栈（约 15% DTCM 占用） |
| `.ark_buf` + `.ark_code` + `.ark_heap` | AXI SRAM @ 0x24000000 | ~440 KB | 大型静态缓冲区、代码缓冲、内存池 |

**AXI SRAM 详细布局**（512 KB 总容量，当前占用 ~440 KB，余 72 KB）：

| 段 | 大小 | 内容 |
| --- | --- | --- |
| `.ark_buf`（compiler.o） | 160 KB | `g_src`(32K) + `g_asm`(64K) + `g_code`(32K) + `dep/ld/sct`(24K) + 其他(8K) |
| `.ark_buf`（memory.o） | 64 KB | `g_pool` 内存池（原 128K，为适配 512KB 已减半） |
| `.ark_buf`（preproc.o） | 64 KB | `g_inc_bufs`(4×8K=32K) + `out_buf`(32K)（原 8×16K=128K 已减） |
| `.ark_buf`（backend_arm.o） | 24 KB | `g_arm_syms`(12K) + `g_arm_relocs`(12K) |
| `.ark_code` | 32 KB | 生成的 Thumb-2 机器码缓冲 |
| `.ark_heap` | 32 KB | armcc5 C 库堆（通过 `__user_initial_stackheap` 重定向） |

**关键设计：semihosting 消除**
- arkCC 源码中所有 `fopen/fread/fclose/vsnprintf/snprintf/getenv` 等 semihosting 依赖均已被移除或重定向：
   - `scatter.c` 使用 `fs_read_file()` 抽象层替代 `fopen/fread`
   - `irgen.c` 自定义 `sb_putf` 替代 `snprintf("%.17g")`
   - `scatter.c` 自定义 `put_fmt` 替代 `vsnprintf`
   - `backend_arm.c` 用 `g_arm_dump_syms` 全局标志替代 `getenv("ARKCC_DUMP_SYMS")`
- `system_stm32h7xx.c` 提供 `__user_initial_stackheap` 重定向，将 C 库堆指向 `ark_heap_buffer`

**缓冲区尺寸自适应**：[include/arkcc_config.h](../include/arkcc_config.h) 通过 `ARKCC_PROFILE` 宏区分 `ARKCC_PROFILE_STM32_MIN` 与 `ARKCC_PROFILE_HOST_FULL`，所有大型缓冲区尺寸都按 profile 自动选择。命令行加 `-DARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN` 即启用 STM32 配置。

跳转执行前需调用 `SCB_CleanDCache_by_Addr` + `SCB_InvalidateICache`（[User/main.c](../mdk/STM32H743_ArkCC/User/main.c) 中有调用模板）。

### 7.5 调试器与串口

- 调试器：ST-Link（Keil 选项 `Debug -> ST-Link Debugger`）
- 串口：USART1，115200，8N1，PA9-TX / PA10-RX
- 推荐工具：MobaXterm、Tabby、各种串口助手

---

### 7.6 F401 NUCLEO 的 ark_test 工程：与 armcc 的执行级对拍

[examples/ark_test](../examples/ark_test) 是 NUCLEO-F401RE（STM32F401RE，512 KB Flash / 96 KB RAM）工程。
它把全部用到的 HAL 源、`Core/Src/main.c`、`arkcc_stubs.c` 和自带的 `ark_startup.c` 合并成**单 TU** `ark_test_all.c`
（24 行 `#include`），因此不依赖链接期的库解析：一个对象、一张平铺镜像就够。
`main()` 只有四步——`HAL_Init()` → `SystemClock_Config()`（HSI 16 MHz，无 PLL）→ `MX_GPIO_Init()` → 死循环翻转 PC13，
也就是**用户 LED 1 Hz 闪烁**。

| 镜像 | 生成方式 | 体积 |
| --- | --- | --- |
| arkcc | 仓库根执行 `examples/ark_test/build_ark_test_fw.ps1` → `examples/ark_test/ark_test_fw.bin` | 153 064 B |
| armcc | Keil `examples/ark_test/MDK-ARM/ark_test.uvprojx`（AC5 5.06u7，`-O0`）→ `MDK-ARM/ark_test/ark_test.hex` | 3 564 B |

体积差约 43 倍属于**预期**：arkcc 目前整 TU 全量发射（没有 section GC / 函数级裁剪），armcc 侧 armlink 默认删未用段。

#### 7.6.1 为什么要做"执行级"对拍

"汇编看起来差不多"不能当等价证据。这里比对的是**从复位向量启动之后的可观测副作用**：
两条镜像各自跑一遍真实的复位路径（`__main`/`ark_startup` 的 `.data` 拷贝与 `.bss` 清零），
然后逐条比较外设写序列、`HAL_Delay` 的轮询次数、以及 SysTick 向量入口的行为。
只有全部一致才判等价；任一条不等即判 MISMATCH 并打印第一处差异。

#### 7.6.2 工具

```powershell
# 依赖 unicorn；armcc 侧可以直接读 .hex（也可先 fromelf --bin 出 .bin）
python tools/compare_ark_test_armcc.py --self-check
```

实测输出（2026-11-19，HEAD 之上）：

```
== boot from reset ==
  arkcc SP=0x20018000 reset=0x080254AB writes=38 bsrr=6 ticks=2009 stopped
  armcc SP=0x20000670 reset=0x08000235 writes=38 bsrr=6 ticks=2009 stopped

== equivalence ==
  PASS  peripheral write sequence    38 entries
  PASS  GPIO BSRR count              6
  PASS  uwTick poll count            2009
  PASS  stopped cleanly              True

== SysTick vector entry ==
  PASS  arkcc handler=0x08024AF7 uwTick 2009 -> 2010
  PASS  armcc handler=0x08000CAD uwTick 2009 -> 2010

RESULT: EQUIVALENT
```

判据（全部成立才算等价）：

1. **外设 + PPB 写序列逐条逐值一致**（38 条）：FPU 使能 `0xE000ED88`、`FLASH_ACR` 三档、
   `AIRCR/VTOR`、SysTick `LOAD/VAL/CTRL` 与优先级、`RCC_CR`/`RCC_CFGR` 六个中间值、
   GPIOC 五条配置、以及交替的 `BSRR = 0x20000000 / 0x00002000`。
2. **BSRR 计数 = 6**（3 个完整闪烁周期）。
3. **`uwTick` 轮询次数一致**（2009）：两边 `HAL_Delay(500)` 的等待循环次数相同 ⇒ 延时逻辑与代码生成等价。
4. **都恰好在第 6 次 BSRR 处停下**（不是撞预算上限）。
5. **SysTick 向量项（`vector[15]`）直接调用后 `uwTick` 恰好 +1**，两侧都通过。
6. 自检（`--self-check`）：故意喂一对"应当不等"的值，检测器必须报 FAIL；
   同时要求两侧镜像不是同一个构建（SP 与体积不同），否则"相等"没有意义。

重新生成 armcc 侧 oracle：`UV4 -r examples/ark_test/MDK-ARM/ark_test.uvprojx`，
产物 `MDK-ARM/ark_test/ark_test.hex`（`fromelf --text -c` 可核对 scatter 表：`.data` 16 B @0x20000000、
ZI 1632 B @0x20000010，与 `.sct` 的 `RW_IRAM1 0x20000000 0x00018000` 一致）。

#### 7.6.3 两个坑（都会给出"看起来像编译器坏了"的假象）

- **unicorn 2.1.4 的全局写钩子会破坏 `STM`/`LDM`**：只要装一个**不限定地址范围**的
  `UC_HOOK_MEM_WRITE`（哪怕回调体是 `pass`），Keil 镜像的 `__scatterload_zeroinit` 就会拿一个垃圾 `r2`
  把 RAM 一路清零到映射末端（现象是"映射多大就写到多大" + `Invalid memory write`）。
  这不是镜像的问题，而是钩子实现的问题。**所有钩子一律用 `begin`/`end` 限定范围**，本工具已如此；
  仓库内 [tests/arm_exec/run_arm_exec.py](../tests/arm_exec/run_arm_exec.py) 只挂 fetch-unmapped 钩子，不受影响。
- **`uwTick` 由"读钩子"自增**：模拟器没有 SysTick 硬件，所以每次读 `uwTick` 就让计数器 +1（让 `HAL_Delay` 能返回）。
  两侧施加同等待遇，因此**轮询次数可比**；但在直接调用 SysTick ISR 之前必须先关掉这个注入，
  否则处理函数内部那次 read-modify-write 会被记成 +2。

#### 7.6.4 真机实测（NUCLEO-F401RE + CMSIS-DAP）

模拟器没有 SysTick 计数硬件，也没有真实引脚：**中断真被硬件触发**以及**PC13 真的在闪**只能在板子上看。
下面是真板上的实测读数（探针 `Arm DAPLink CMSIS-DAP`，Unique ID `D9763DF4…`；芯片实读 DEV_ID `0x10016433`，
即 STM32F401xD/E）。

- **先备份**：用 `savemem 0x08000000 0x80000 backup.bin`（由 `pyocd cmd -t stm32f401re -x save.txt` 驱动）
  把整片 512 KB Flash 读回保存，确认文件完整后再烧。
- **烧录**：`pyocd flash -t stm32f401re --base-address 0x08000000 examples/ark_test/ark_test_fw.bin`；
  armcc 对照侧烧 `examples/ark_test/MDK-ARM/ark_test/ark_test.hex`（不给 `--base-address`）。
- **向量表实读**：arkcc 侧 `0x08000000 = 0x20018000`、`0x08000004 = 0x080254AB`；armcc 侧
  `0x20000670 / 0x08000235` —— 与 §7.6.2 的 `SP/reset` 逐位一致，说明板上跑的就是被对拍的那两个镜像。
- **SysTick 真在跑**：间隔 2000 ms 两次读 `uwTick`（arkcc `0x2000004C`、armcc `0x20000008`），
  增量分别为 2009/2010（arkcc）与 2009/1998（armcc），即 1 kHz 节拍。
- **PC13 真在闪**：每 100 ms 采样 `GPIOC->ODR`（`0x40020814`）位 13，两侧都出现半周期约 480–510 ms
  的方波，即 1 Hz。
- **结论**：模拟器层面的等价（38 条外设写 / 6 次 BSRR / 2009 次 `uwTick` 轮询 / 干净停机）在真板上
  复现为「1 Hz 闪烁 + 1 kHz 节拍」，两侧一致 ⇒ arkcc 产出的 `ark_test` 工程可以正常运行。

（恢复原固件：`pyocd flash -t stm32f401re --base-address 0x08000000 <backup.bin>`。）

### 7.7 H743 上的自举闭环：编译、链接、装载、执行（真机）

`mdk/STM32H743_ArkCC` 的 USART1 shell 里，`build` 与 `run <file>` 已经从
"print 一段占位文字" 变成真正在芯片上完成的四步：编译源文件得到 `ARKOBJ2`
对象、按 `app.sct` 布局链接、把镜像装到 AXI SRAM `0x24070000`、调用它的
复位向量。串口（PA9/PA10，115200 8N1）实测输出：

```
arkcc> build
[arkcc] cc -c hello.c -o hello.o
[arkcc] wrote object 'hello.o' (1290 bytes code, 3 syms, 3 relocs)
[arkcc] cc -c crt.c -o crt.o
[arkcc] wrote object 'crt.o' (146 bytes code, 3 syms, 2 relocs)
[arkcc] cc -link hello.o crt.o -o app.bin --scatter app.sct
[link] object 0: base 0x0, 1290 bytes
[link] object 1: base 0x50A, 146 bytes
[link] vector table written into the 1024-byte hole the first object reserved (SP=0x2407C000, entry=0x24070560)
[arkcc] linked 2 objects -> app.bin (1436 bytes, 5 syms, 5 relocs)
[arkcc] image loaded at 24070000, 1436 bytes

--- program output -------------------------------------------
hello, world
written by arkcc running on the STM32H743 itself

--------------------------------------------------------------
[arkcc] program returned 0
```

`run hello.c` 走同一三段（`run.o` + `crt.o`），输出相同，`returned 0` 是
真的 `main()` 返回值。要让这条链成立，修掉了四个缺陷，它们原本都只给出
"看起来像编译器坏了" 的假象：

1. **结构体字段未初始化**：`ArkOptions` 在 0.8.7 新增了 `ipo_mode`、
   `ipo_inputs[]`、`object_ir`、`lto_link`、`partial_link` 等字段，而板上
   `opts_reset()` 是手写清单，漏了新字段；结构体在栈上，残留值非 0 时
   `build` 直接答 `--ipo is not compiled into this build`。现在 `opts_reset()`
   开头 `memset(o, 0, sizeof(*o))`（宿主 `reset_opts()` 同改），`cmd_compile()`
   也改为调用 `opts_reset()` 而不再自带一份字段清单。
2. **对象编译没带布局**：`build_object()` 没传 `--scatter app.sct`，对象把默认
   数据窗口 `0x20000000` 烘进指令流，链接期被拒。现在对象与链接用同一份
   scatter 编译，且只有**第一个**对象拿 `--vector-table`（那 1 KB 洞属于镜像，
   不属于每个编译单元）。
3. **内嵌 scatter 文本缺 RESET 选择器**：`--vector-table` 要求布局里有
   `RESET` 段（`scatter_validate()` → `er_holds_reset()`），demo 文本没有。
   现在带 `*.o (RESET, +First)`，与 `tests/run_reloc_text_tests.py` 的
   canonical 形状一致。
4. **初始 SP 落在可执行内存上**：单区 `ER_APP 0x24070000 0x0000F000 … +RW +ZI`
   使链接器推出 `initial_sp = 0x2407F000`，那正是控制台 trampoline 的地址——
   镜像一开始 SP 就指向代码。现在拆成 `ER_APP 0x24070000 0x0000B000 (+RO)` 与
   `ER_IRAM1 0x2407B000 0x00001000 (+RW +ZI)`，`SP = 0x2407C000`。

**烧写通道**（两条都像是固件 bug，其实是工具行为）：`pyocd` 在 H743 上
CoreSight ROM 表发现失败（各时钟/连接模式都试过，Flash 操作之前就报
`no cores found`），不可用；`UV4 -f -j0 <工程>` 能烧成功
（`Erase Done.Programming Done.Verify OK`，向量表回读
`0x08000000 = 0x20020000`、`0x08000004 = 0x08000085`、`CFSR = HFSR = 0`），
但烧完核心停在 halt、串口静默。可靠做法是 `UV4 -d <工程> -j0` 配一个内容
只有 `EXIT` 的初始化文件（MCP 侧即 `batch_debug_script(commands=["EXIT"])`）：
下载、校验、退出调试，目标才真的开始跑。

**一次调用一份布局**：`g_config` 活过一次 `ark_compile()`，板上一个上电周期
里会编译多个镜像。`--scatter`/`-T` 的桥接原本"只在为空时才赋值"，于是
`build` 之后再 `compile hello.c` 会莫名解析 `app.sct`（日志里凭空出现
`[scatter] parsed app.sct`）。现在桥接每次调用都重算，并按指针记住"这个值
是自己装的"——调用方直接写 `g_config` 仍然有效，而上一次装的布局会被清掉。
板上实测：`build`、`run hello.c` 之后再 `compile hello.c` / `compile crt.c`，
日志里不再出现 scatter 行，且仍按预期报
`2 reference(s) cannot be resolved in a single-file image`。

## 8 代码组织与移植指南

### 8.1 文件清单

| 路径 | 作用 |
| --- | --- |
| [include/common.h](../include/common.h) | TokenKind / AstKind / IrOp 主枚举 |
| [include/platform.h](../include/platform.h) | `ark_log` / `ark_logf` / `ark_abort` |
| [include/flash_fs.h](../include/flash_fs.h) | `fs_read_file(path, buf, cap)` |
| [include/memory.h](../include/memory.h) | Bump 分配器 |
| [include/lexer.h](../include/lexer.h) | 词法分析 |
| [include/ast.h](../include/ast.h) | AST 节点 |
| [include/type.h](../include/type.h) | 类型系统 |
| [include/symtab.h](../include/symtab.h) | 符号表 |
| [include/parser.h](../include/parser.h) | 语法分析 |
| [include/sema.h](../include/sema.h) | 语义分析 |
| [include/ir.h](../include/ir.h) | IR 数据结构 |
| [include/irgen.h](../include/irgen.h) | AST -> IR |
| [include/backend.h](../include/backend.h) | 后端接口 |
| [include/preproc.h](../include/preproc.h) | 预处理器 |
| [include/compiler.h](../include/compiler.h) | 顶层入口 `ark_compile` / `ark_compile_and_run` |
| [include/arkcc_config.h](../include/arkcc_config.h) | 编译期特性开关宏 |
| [include/config.h](../include/config.h) | 运行时配置结构 |
| [include/opt.h](../include/opt.h) | 优化 pass 接口 |
| [include/cpu.h](../include/cpu.h) | CPU 选择（Cortex-M3/M4/M7/M33） |
| [include/scatter.h](../include/scatter.h) | Scatter 描述文件解析器 |
| [src/main.c](../src/main.c) | PC 命令行入口 |
| [src/compiler.c](../src/compiler.c) | 流水线调度 |
| [src/config.c](../src/config.c) | INI 配置加载 |
| [src/opt.c](../src/opt.c) | IR 优化 pass（常量折叠 + DCE + 内联） |
| [src/cpu.c](../src/cpu.c) | CPU 选择实现 |
| [src/scatter.c](../src/scatter.c) | Scatter 文件解析实现 |
| [include/diag.h](../include/diag.h) | 诊断层接口（各阶段只 include 这一个头） |
| [src/diag.c](../src/diag.c) | 诊断排版：风格 / 源码回显 / caret / 汇总 / 抑制 / 上限 |
| [src/diag_msg_table.c](../src/diag_msg_table.c) | 码 → 消息模板表（**生成物**，见 `tools/gen_diag_table.py`） |
| [src/backend/registry.c](../src/backend/registry.c) | 后端注册表 |
| [port/stm32/main_stm32.c](../port/stm32/main_stm32.c) | STM32 自举入口（替代 PC 的 `main.c`） |

### 8.2 平台抽象层

每个目标平台只需实现两个接口：

```c
/* platform.h */
void ark_log(const char *s);
void ark_logf(const char *fmt, ...);
void ark_abort(const char *msg);

/* flash_fs.h */
int fs_read_file(const char *path, char *buf, int cap);
```

PC 侧：[port/host/platform_host.c](../port/host/platform_host.c) / [port/host/flash_fs_host.c](../port/host/flash_fs_host.c)；STM32 侧：[port/stm32/](../port/stm32)。

### 8.3 STM32 自举入口

`port/stm32/main_stm32.c` 是 STM32 侧的独立入口（替代 PC 的 `src/main.c`）。它完成三件事：

1. 从 W25Q 外部 Flash 把 `/app/main.c` 源文件读入内存缓冲区；
2. 调用 `ark_compile()` 编译为 `.ark_code` 段中的 Thumb-2 机器码；
3. 跳转执行生成的机器码，并把返回值通过 UART 输出。

该入口无需任何 PC 工具链——Keil 工程构建下载完成后，用户只需修改 W25Q 中的 `.c` 文件即可立即重新编译并执行。

### 8.4 移植到其他平台

将编译器移植到 Linux/ESP32/RISC-V 开发板，只需：

1. 复制 [port/host/](../port/host) 到 `port/<myplat>/`
2. 修改 `platform_<myplat>.c` 中的输出实现，改为目标平台的 UART/syscall
3. 修改 `flash_fs_<myplat>.c` 中的文件读取实现，改为本地文件系统/SD 卡/网络
4. 编写 `main_<myplat>.c` 入口（参考 `main_stm32.c`）
5. 把 `port/<myplat>/*.c` 加入构建脚本

无需触碰 `src/` 中的任何文件。

---

## 9 扩展开发指南

### 9.1 增加关键字/Token

文件 [include/common.h](../include/common.h)：
1. 在 `TokenKind` 枚举中增加 `TOK_XXX`。
2. 在 [src/lexer.c](../src/lexer.c) 的 `check_keyword()` 中把字符串关联到 `TOK_XXX`。
3. 如有必要，在 [src/parser.c](../src/parser.c) 中处理该 token。

### 9.2 增加 AST 节点

1. 在 [include/common.h](../include/common.h) 中新增 `AST_XXX`。
2. 在 [include/ast.h](../include/ast.h) 的 `AstNode.u` 联合中新增字段。
3. 在 [src/ast.c](../src/ast.c) 中实现 `ast_xxx_new(...)` 构造器。
4. 在 [src/parser.c](../src/parser.c) 的相应产生式中调用构造器。
5. 在 [src/sema.c](../src/sema.c) 中增加类型检查。
6. 在 [src/irgen.c](../src/irgen.c) 中翻译为 IR。

### 9.3 增加 IR 指令

1. 在 [include/common.h](../include/common.h) 中新增 `IR_XXX`。
2. 修改各后端 `emit_asm` 中的 switch case。

### 9.4 增加后端（以 mips 为例）

5 步模板：

1. `mkdir src/backend/mips`
2. 新建 `src/backend/mips/backend_mips.c`：
   ```c
   #include "backend.h"
   static int mips_emit_asm(IrProgram *m, char *out, int cap) { /* ... */ }
   static int mips_assemble(const char *s, unsigned char *o, int c) { /* ... */ }
   static int mips_link(unsigned char *c, int s, struct LinkContext *l) { return 0; }
   static const ArkBackend g_mips_backend = {
       "mips", "mips32-elf", 4, mips_emit_asm, mips_assemble, mips_link
   };
   const ArkBackend *ark_backend_mips(void) { return &g_mips_backend; }
   ```
3. 在 [include/backend.h](../include/backend.h) 中声明 `ark_backend_mips()`。
4. 在 [src/backend/registry.c](../src/backend/registry.c) 中注册。
5. `make` 会自动纳入（Makefile 使用通配符）。

完成后：`arkcc foo.c -target mips -S`。

### 9.5 armcc 兼容扩展（v0.8.0 完整清单）

v0.8.0 覆盖了 armcc 5 常用扩展的 98% 以上。下表列出全部支持项。

#### 9.5.1 armcc 关键字

| 关键字 | 行为 |
| --- | --- |
| `__svc(n)` | 输出 `SVC #n` |
| `__irq` | 中断序言 `PUSH {r0-r3,r12,lr}` / 尾声 `POP {r0-r3,r12,pc}` |
| `__weak` | `.weak <name>` |
| `__naked` | 无序言与尾声 |
| `__packed` | 独立关键字形式 + `__attribute__((packed))` + `__packed` 指针的非对齐访问 |
| `__align(n)` | 真正生效的对齐控制 |
| `__at(addr)` | 绝对地址（同 `__attribute__((at(addr)))` / `#pragma location=`） |
| `__forceinline` | 解析（强制内联提示） |
| `__asm void fn() {...}` | 整函数体汇编（armcc 风格） |
| `__value_in_regs` | 解析（结构体寄存器返回提示） |
| `__pure` | 解析（无副作用纯函数提示） |
| `__interwork` | 解析（ARM/Thumb 互通提示） |
| `__thread` | 线程本地存储（`.tbss`/`.tdata` 段） |
| `__global_reg` | 解析（全局寄存器变量提示） |
| `__smc` | 解析（SMC 安全监视器调用提示） |
| `__int64` / `__int32` / `__int16` / `__int8` | 定宽整型别名 |
| `__typedef` | 解析（typedef 兼容前缀） |
| `__args` / `__return` | 解析（参数/返回寄存器绑定提示） |
| `__tp_soft` | 解析（软件线程指针提示） |
| `__nothrow` | 解析（函数不抛异常提示） |
| `__deprecated` | 解析（废弃标记） |
| `__may_alias` | 解析（别名安全类型提示） |
| `__softfp` | 解析（软浮点 ABI 提示） |

#### 9.5.2 `__attribute__` 属性

| 属性 | 行为 |
| --- | --- |
| `section("name")` | 输出 `.section` 指令 |
| `aligned(n)` / `packed` / `noreturn` | 真正生效 |
| `used` / `unused` | 防止裁剪 / 抑制警告 |
| `alias("target")` | 函数别名 |
| `constructor` / `destructor` | 输出 `.init_array` / `.fini_array` |
| `deprecated` / `format(printf, ...)` | 透传 |
| `may_alias` / `nothrow` | 解析（透传至后端） |
| `pure` / `const` | 解析（纯函数提示） |
| `visibility("default/hidden")` | 解析（可见性提示） |
| `nonnull` | 解析（非空指针参数提示） |
| `warn_unused_result` | 解析（返回值必须使用提示） |
| `sentinel` | 解析（变参末尾 NULL 哨兵提示） |
| `malloc` | 解析（分配函数提示） |
| `fastcall` / `stdcall` / `cdecl` | 解析（调用约定提示） |

#### 9.5.3 `#pragma`

| pragma | 行为 |
| --- | --- |
| `#pragma pack(n)` | struct 对齐控制 |
| `#pragma anon_unions` | 匿名 union 兼容 |
| `#pragma location=addr` | 绝对地址 |
| `#pragma diag_suppress` | 诊断抑制 |
| `#pragma arm` / `#pragma thumb` | 指令集切换提示 |
| `#pragma import(__use_no_semihosting)` | 禁用 semihosting |
| `#pragma push` / `#pragma pop` | 编译选项栈 |
| `#pragma O0` / `O2` / `O3`、`#pragma optimize` | 优化级别提示 |

#### 9.5.4 预定义宏

| 宏 | 取值/含义 |
| --- | --- |
| `__ARMCC_VERSION` | armcc 版本号 |
| `__arm__` / `__thumb__` | ARM/Thumb 模式标志 |
| `__arm` / `__thumb` | 无下划线形式（armcc 兼容） |
| `__TARGET_ARCH_7_M` / `__TARGET_ARCH_7E_M` | Cortex-M 架构标志（由 `-mcpu`/`--cpu` 设置） |
| `__TARGET_FPU_VFP` | VFP 标志（由 `--fpu=hard` 设置） |
| `__BIG_ENDIAN` / `__LITTLE_ENDIAN__` | 字节序 |
| `__sizeof_int` / `__sizeof_ptr` | 类型大小 |
| `__STDC_VERSION__` | `199901L` |
| `__STDC_HOSTED__` | `1`（主机）/ `0`（嵌入式） |
| `__SIZE_TYPE__` / `__PTRDIFF_TYPE__` / `__WCHAR_TYPE__` | GCC 风格类型大小宏 |
| `__EDG__` | EDG 前端兼容标志 |
| `__APCS_INTERWORK` | APCS 互通标志 |
| `__FILE__` / `__LINE__` / `__func__` / `__DATE__` / `__TIME__` / `__STDC__` / `__ARK_CC__` | 标准与项目宏 |

#### 9.5.5 命令行选项

| 选项 | armcc/gcc 对应 | 行为 |
| --- | --- | --- |
| `-mcpu <name>` | gcc `-mcpu` | Cortex-M3/M4/M7/M33 等 |
| `--cpu <name>` | armcc `--cpu` | 同 `-mcpu` |
| `--thumb` / `--arm` | armcc | 强制 Thumb / ARM 模式 |
| `--fpu <type>` | armcc `--fpu` | `soft` / `hard` |
| `-MMD` / `--depend` / `-MF <file>` | gcc | 生成 `.d` 依赖文件 |
| `--split_sections` / `-ffunction-sections` | armcc `--split_sections` | 每函数一段 |
| `--dollar` | armcc `--dollar` | 标识符可含 `$` |
| `--enum_is_int` | armcc `--enum_is_int` | 枚举底层类型为 int |
| `--signed_chars` / `--unsigned_chars` | armcc | char 默认符号性 |
| `--wchar16` / `--wchar32` | armcc | `wchar_t` 宽度 |
| `--dwarf2` / `--dwarf3` | armcc `--dwarf2`/`--dwarf3` | DWARF 调试版本 |

---

## 10 标准库子集

目录：[stdlib/include/](../stdlib/include)

| 头文件 | 提供 |
| --- | --- |
| `stdint.h` | `int8_t..int64_t / uint8_t..uint64_t / intptr_t / uintptr_t` |
| `stdbool.h` | `bool true false` |
| `stddef.h` | `size_t NULL ptrdiff_t offsetof` |
| `stdarg.h` | `va_list va_start va_arg va_end va_copy ark_va_arg_d`。两套走法由驱动注入的宏选择：C / x86_64 是 8 字节槽位（`long long *`，按实参序号）；ARM / RV32I 是 4 字节字槽（`unsigned int *`，按 AAPCS 参数字），其中 ARM 在 64 位实参前把指针取整到 8 字节吃掉对齐空洞，RV32I（`__ARK_VA_PACKED_WORDS`）没有空洞所以不取整。`_ark_va_ptr` 这两个后端都不定义成变量，而是在引用处直接算帧地址 |
| `string.h` | `strlen strcmp strcpy strncpy memset memcpy memmove` |
| `stdio.h` | `printf puts putchar` |
| `stdlib.h` | `abort exit malloc free`（声明） |
| `math.h` | `sin cos sqrt pow fabs floor ceil fmod` + `M_PI` 等常量（实现在 `stdlib/src/math.c`） |
| `setjmp.h` | `jmp_buf setjmp longjmp`（ARM 实现是 `stdlib/src/arm/setjmp.s`：真 Thumb-2 函数，`jmp_buf[0..7]=r4-r11`、`[8]=sp`、`[9]=lr`；C 包装做不到，因为包装里拿到的 sp/lr 是自己那一帧。`stdlib/src/setjmp.c` 只是宿主测试的可移植简化实现，转发给宿主 `<setjmp.h>`） |

> `c` 后端下，这些函数直接路由到主机 libc；`arm` 后端下，需要在 STM32 用户代码中提供实现，或链接 newlib-nano，或直接使用 `stdlib/src/` 中的实现源码。

---

## 11 常见问题

**Q1：为什么 `-target c` 输出的 `.gen.c` 不是好看的人类代码？**
A：c 后端是从 IR 翻译，而不是从 AST；它追求的是"语义等价"，而不是"美观风格"。它非常适合做回归测试。

**Q2：Windows 上没有 gcc，还能运行 arkcc 吗？**
A：构建 arkcc 本身需要 gcc / MinGW / MSVC。若使用 MSVC，需修改 Makefile 使用 `cl.exe`。VS Code + clangd 也是常见选择。

**Q3：能编译用 Keil/MDK 写的 STM32 工程吗？**
A：v0.8.0 已覆盖 armcc 常用扩展的 98% 以上。HAL/CMSIS 中常见的 `__attribute__`、`__packed`、`__align`、内联汇编、`#pragma pack/anon_unions/location/...`、`__irq`/`__weak`/`__naked` 等均已支持。**armcc5 路径已打通**：`build_stm32_armcc.ps1` 可用 armcc 5.06 直接编译 arkCC 源码生成 `arkcc_stm32.hex/.bin` 烧录到 STM32H743（见 [附录 D](#附录-darmcc5-工具链与-mdk-构建详解)）。少数极端的宏戏法或 C++ 模式仍不支持；建议先用官方编译器编译 HAL/CMSIS，再用 arkcc 编译应用层代码。

**Q3.1：arkCC 能解析 MDK 的 .sct 文件吗？**
A：能解析、互转（`.sct` ↔ `.ld`）并**参与实际段放置/链接**。在 armcc5 路径下，段放置由 armlink 根据 `.sct` 完成（见 [5.5](#55-scatter-描述文件) 与 [附录 D.5](#d5-sct-文件与-armlink)）。在自托管路径下（STM32 上跑 arkCC，`-link` 模式或单文件 `-c`/`-o .bin`），`arm_link()` 解析 scatter 文件，提取 flash_base/initial_sp，生成 Cortex-M 向量表并调整符号/重定位偏移（见 [5.5](#55-scatter-描述文件)）。

**Q3.2：arkCC 能编译 .s 汇编文件吗？**
A：能。ARM 后端有完整的 Thumb-2 文本汇编器（`arm_assemble()`）。由文件扩展名触发：`.s`/`.S`/`.asm`/`.ASM` 都会被识别为汇编输入，跳过前端流程直接汇编为机器码（详见 [5.6](#56-汇编文件ssasm输入)）。

**Q4：如何让编译出的程序在 STM32 上调用 HAL？**
A：通过外部声明 + 链接重定位。编译后的代码声明 `extern void HAL_Delay(uint32_t)`；运行时 ARM 后端链接器把 `BL HAL_Delay` 的目标地址回填为 HAL 函数的实际地址（需要提供地址表）。更简单的做法：把这些函数地址硬编码到一个数组里，让 arkcc 通过函数指针调用。

**Q5：ARM 后端会使用 FPU 吗？**
A：会。使用 `--fpu=hard`，或在 `arkcc.cfg` 中设置 `fpu_hw=1`，ARM 后端会直接输出 VFP 指令（`VADD/VMUL/VCVT/VCMP`），替代 `__aeabi_f*`/`__aeabi_d*` 软浮点桩；默认情况下使用软浮点桩以兼容不带 FPU 的 Cortex-M3。`double` 始终为真正的 64 位精度。

**双精度的 `double`↔`float` 转换另受 `-mcpu` 控制**（与 `--fpu` 无关）：`-mcpu Cortex-M7` 说明目标有 VFPv5-D16，转换直接发 `VCVT.F64.F32`/`VCVT.F32.F64`；不说明 CPU 时发 `BL __aeabi_f2d`/`BL __aeabi_d2f`，需要运行库提供这两个符号。在没链 libgcc 的裸机小程序上，后者会在链接期报 `unresolved symbol "__aeabi_f2d"`——补 `-mcpu` 而不是补软浮 helper（见 [3.2](#32-目标-cpu-选择)）。

**Q6：编译大文件时报 "out of memory" 怎么办？**
A：Bump 分配器默认 256 KB。可增大 [include/memory.h](../include/memory.h) 中的 `ARK_POOL_SIZE`；或在 STM32 侧把 `.ark_heap` 段扩大到 128 KB+（注意 H743 AXI SRAM 总容量为 512 KB）。

**Q7：能像 GCC 一样跨翻译单元链接吗？**
A：能，只是对象格式是自有 ARKOBJ2，不是 ELF。`-c` 出对象，`-link a.obj b.obj` 做符号合并、跨对象分支回填、`--reloc-text`/`--reloc-data` 的地址改写与多对象 SRAM 重叠检查；RV32I 侧同样有 `-c`/`-link`。仍不支持的是直接喂 ELF `.o`（那要走 `arm-none-eabi-ld`），以及 RV32I 的跨对象分支与跨 TU 函数指针全局初始化器（会明确报错）。详见 5.7 / 5.8 与 [12 已知限制](#12-已知限制)。

**Q8：DWARF 调试信息能被 GDB/LLDB 识别吗？**
A：v0.8.0 已输出完整的 DWARF 段（`.debug_info`/`.debug_abbrev`/`.debug_line` + `.file/.loc/.cfi_startproc/.size`），可通过 `--dwarf2` 或 `--dwarf3` 选择版本。基本的行级调试可被 GDB 识别；变量值查看（`-print var`）暂未完全支持。

**Q9：`__packed` 指针真的做非对齐访问吗？**
A：是的。`__packed` 指针（如 `__packed int *p`）会生成逐字节 load-and-stitch 代码，正确处理非对齐地址，1/2/4/8 字节都覆盖（ARM 与 RV32I 都做全 8 字节——早先 ARM 对 8 字节只搬低 4 字节，是静默短值，已修）。违反对齐的普通指针属未定义行为。

**Q10：如何自举验证编译器？**
A：项目提供 `bootstrap_build.ps1` 自举脚本：用 arkcc 编译自身 24 个源文件为 `.gen.c`，再用 gcc 编译为 `.o` 并链接得到 `arkcc_bootstrap.exe`；随后可继续用 `arkcc_bootstrap.exe` 编译一次自身，形成 bootstrap13/14/15 三代稳定自举。v0.8.0 已通过完整三代自举验证。

x86-64 侧另有一条**执行级**自举门禁：`make test-x86-64-selfhost`（`tests/run_x86_64_selfhost.py`）。
它不借宿主 C 编译器：arkcc 用 `-target x86_64 -c` 把自身 34 个 TU 编成对象、`-link` 成平铺镜像，
在 unicorn 的 64 位核上跑那份**自举出来的编译器**，再让它编一份 payload；产物与宿主 arkcc 的对象
逐字节相同（2130 字节、`fnv=28c333dc`）才算过。它同时把自举编译器生成的汇编文本与宿主 `-S` 逐行对比，
用来区分"差异在代码生成"还是"差异在汇编器"——2026-11-12 的第 11 条静默错答案（`sizeof` 一个成员数组被折成 4）
就是靠这条对比从 221 字节差异缩到 3 个字符的符号名上的。边界：镜像没有 ELF/PE 头与系统调用层，
所以这条门禁证明的是"后端能覆盖编译器自己"，不是"产出了可直接执行的编译器二进制"。

---

## 12 已知限制

v0.8.0 已实现完整的 C99 集合 + 98% 以上的 armcc 常用扩展，仅剩以下限制：

### 完全不支持

- **C++ 模式**（`--cpp`）：本项目是 C99 编译器，不解析 `class`/模板/异常等 C++ 语法。这个开关只负责把
   `C++ (--cpp) is not supported` 当**错误**报出来并让退出码非零——"告诉你没做"然后退 0，正是本项目的
   诊断层要消灭的那种静默错答案。
- **ELF `.o` 作为链接输入**：`-c` 产出的是自有 ARKOBJ2，`-link` 只认这个格式（要喂 ELF 得走
   `arm-none-eabi-ld`）。

> 自动向量化**不在这张表里**：它在 `--vectorize` / `--no_vectorize` 控制下真的实现了（宿主默认开、
> 板端 profile 关），只是只覆盖一种循环形状，见下面「部分支持」的「自动向量化的两条边界」。
> 超出形状的循环照常做标量代码生成，不是报错。

### 实验性（默认关闭）

- **寄存器分配**：栈式 IR 目前默认为每个变量一个栈槽；实验性线性扫描寄存器分配器可通过 `opt_regalloc=1` 启用，默认关闭以保稳定。；ARM 侧的两条帧规则：保存块是帧几何的锚点——保存块变宽时 `[r6, #N]`（N ≥ 局部区上界）与 `MOVW/ADD r6` 的立即数必须同步平移，且保存块宽度保持 8 的倍数（奇数个自动补一个空闲 `r8-r11`，零字节代价），否则变参函数读 `r0-r3` 镜像与调用者栈参数会整体错位；`examples/run_va_gate.py --opt-suite` 一次跑完五档开关并汇总判词

### 部分支持

- **必须链运行库（软浮 / 64 位乘除）**：后端**不再自带**`__aeabi_f*`/`__aeabi_d*`、`__aeabi_ldivmod`/`__aeabi_uldivmod`、`__aeabi_llsl` 这些 AEABI 辅助例程（[src/backend/arm/backend_arm.c](../src/backend/arm/backend_arm.c) 里有逐条说明：`__aeabi_f2iz`、`__aeabi_fdiv`、`__aeabi_uldivmod`、`__aeabi_ldivmod`、`__aeabi_dadd` 五个自实现版本实测都是静默错值）。它们按 AEABI 的定义属于目标运行库——`arm-none-eabi-gcc` 的 `libgcc.a`、armcc 的 `armlib`。所以：**用到浮点、64 位除法或 64 位↔浮点转换的镜像必须链运行库**，否则链接期以 `undefined reference to __aeabi_...` 失败（刻意如此，把"算错"变成"链不上"）。RV32I 同理，软浮用 `__adddf3`/`__muldf3`/`__divdf3`/`__eqdf2` 一族、64 位乘除用 `__muldi3`/`__divdi3`，同样要链 `libgcc`。本仓库自带符合这份契约的软浮实现 `stdlib/src/arm/aeabi_float.c`（30 个入口、纯整数、单一舍入点，见 5.x），要不要链由你决定——**编译器仍然不会替你隐式链接**。仍然自带的是 `__aeabi_memcpy`（结构体赋值/传参/数组初始化都用它，freestanding 目标没有 libc 的 `memcpy`）。0.8.7 补上了绕过它的那一条：块作用域的 `char a[] = "..."` 与局部聚合里填 char 数组**成员**的字符串字面量，此前发的是真正的 `BL memcpy`——宿主上链得上 libc，freestanding 目标上以 `unresolved symbol "memcpy"` 失败；现在两处都走 `IR_MEMCPY`（门禁 `tests/run_str_init_tests.py`，链接行上不放任何运行库对象）。；64 位**加减**是内联的（ARM `ADDS/ADCS`，RV `sltu` 进位链），不需要库。硬件 FPU 模式（ARM `--fpu=hard`）把软浮换成 `VADD/VMUL/VCVT/VCMP`，那份依赖也就没了。
- **RV32I 的内联汇编、`__svc`/`__smc` 与打包车道运算**：`asm("...")` 原样输出，扩展形式（`asm("t" : outs : ins : clobbers)`）的 `%0..%3` 换成 `a0..a3`（ARM 是 `r0..r3`）——两个后端都**没有操作数分配器**，outs/ins/clobbers 被丢弃，操作数需要自己在模板里点名。`__svc(n)`/`__smc(n)` 在 RV32I 上都编成 `li a7, n` + `ecall`：RV 基础指令集只有一条 trap 指令，编号按 RISC-V syscall ABI / SBI 的约定进 `a7`，所以二者在 RV 上不可区分（ARM 侧仍是 `SVC #n` / `SMC #n`）。自动向量化产生的 `IR_SIMD_ADD16/SUB16/ADD8/SUB8` 在 RV 上用 SWAR 精确模拟（逐车道有符号回绕，不饱和），代价是每条车道运算要 10 条左右基础指令。门禁：`python tests/run_rv_misc_ir_tests.py --rv-as <bin> [--arm-as <bin> --arm-libgcc <libgcc.a>]`。
- **自动向量化的两条边界**：只处理"恰好两次 `LOAD_IDX` + 一次 `+`/`-` + 一次 `STORE_IDX`、元素 1 或 2 字节、循环次数是车道数整数倍"的循环；`volatile` 与 `__packed` 的循环**不进**向量化。宿主默认 `-O0` 也开（`ARKCC_FEATURE_OPT_VECTORIZE=1`），板端 profile 置 0，`--vectorize` / `--no_vectorize` 可显式开关。这一段曾经有静默错答案：宽度提升后元素窄化的 `IR_TRUNC` 没撤掉，四个车道只剩 lane 0，`char a[8]+b[8]` 算出 `{2,0,0,0,10,0,0,0}`（exit 0、无警告）。已修——相邻 `IR_TRUNC` 的目标位宽提到 32（即 no-op）。若日后改向量化，务必用 `examples/test_vectorize.c` 之外的形状再验一遍。
- **跨翻译单元链接（ARKOBJ2，不是 ELF）**：`-c` 产出 arkCC 自有对象容器 ARKOBJ2，`-link` 只认这个格式（`ELF .o` 不支持）。`-link` 做的是符号合并 + 重定位回填 + 多对象 SRAM 重叠检查，数据段默认**不**搬迁——因此每个对象的 `.data/.bss` 必须落在自己的窗口里，两个对象都带全局变量时直接报 SRAM 重叠并不产出，而不是悄悄叠在一起；要搬就给 `--reloc-data`（板端 `cc` 只要出现 `-link` 或 `--scatter` 就默认打开），它把第二个及以后的对象按 8 字节对齐接在前一个之后并就地改写 MOVW/MOVT 站点，各自仍留一条 `.data` 初始化体、镜像末尾拼成调用链。详见 5.7 / 5.8。RV32I 侧同样有 `-c`/`-link`（对象体装的是已汇编好的机器码，不是汇编文本）：对象内部全走 PC 相对量，因此可落在镜像任意偏移，链接器只按 16 字节对齐串联并回填 `RV_RELOC_AUIPC`(13) / `RV_RELOC_ABS32`(14)；导出边界由 `.globl`/`.weak` 决定，跨对象分支与跨 TU 的函数指针全局初始化器仍直接报错（详见 README 的「RV32I 的对象模式」）。
- **x86 内联汇编的 `%N` 操作数被拒绝**：ARM 后端把 `%0..%3` 粗映射到 `r0..r3`，x86 cdecl 没有对应的操作数→寄存器约定，粗映射会静默给出错值，所以 x86 后端在汇编文本里发现 `%0..%9` 时直接报错、不产出（`test_asm_operand.c` 就是这条的预期失败项）。
- **IR 生成不完整即失败**：`irgen` 遇到无法降级的赋值目标时会累计 `g_irgen_errors`，驱动看到非 0 就 `return ARK_ERR_IRGEN` 并不产出镜像（原先只打一行日志再 push 一个 0，会得到静默算错的二进制）。
- **`sizeof(long double)` 为 8**：本编译器采用 LLP64 数据模型（与 armcc 默认一致），`long double` 与 `double` 同为 8 字节，而 32 位 x86 宿主 GCC 上是 12。依赖 `sizeof(long double)` 区分精度的代码不可移植，跨平台比对 `sizeof` 结果时须按目标模型而非宿主模型来判断。
- **`double` 是真 64 位，存储与运算都是 binary64**：`0.1` 落盘为 `0x3FB999999999999A`、`1.0/3.0` 为
  `0x3FD5555555555555`，`d*3.0*1000000.0`（`d = 1.0/3.0`）严格等于 `1000000`（中间结果 `d*3.0` 按
  就近偶数舍入成 1.0），`1e300 < 1e301` 成立、`1e-60` 是有符号的规格化数。门禁
  `tests/run_arm_double_precision_tests.py`（`make test-dblprec`，8 用例 11 检查）把位模式与这些
  派生值钉死，x86-64 侧另有 `double_precision_bits` / `double_precision_arith` 两例。
  **差分时注意宿主口径**：本机 MinGW gcc 4.8 是 `--with-arch=i686` 构建，默认走 x87、
  `FLT_EVAL_METHOD == 2`，同样的表达式会保留 80 位中间量并给出 `999999`；这不是编译器错，
  比对浮点结果时宿主 gcc 必须加 `-msse2 -mfpmath=sse`。
- **位域宽度上限 32 位**：`IR_LOAD_FLD`/`IR_STORE_FLD` 按 32 位容器读写，`long long x:40` 会读回错值。因此语法分析阶段直接报错（`bit-field width 40 exceeds 32`）、不生成代码，不做静默截断。
- **聚合初始化器只认能变成字节的东西（两个机器后端共用一份实现）**：全局聚合初始化走 [include/agginit.h](../include/agginit.h) 的 `ark_agg_fill()`，类型驱动地按声明偏移写字节，所以支持整数/字符常量、字符串填充 `char` 数组（含 `char m[2][6] = {"ab","cd"}` 这种按行的）、嵌套 `{}`、`.field=` 与 `[idx]=` 指派器，以及**地址常量元素**（`int (*tab[2])(int,int) = {add,sub};`、`char *cs[2] = {"xy","cd"};`——文本里读不出数字、类型是指针/函数的元素交给后端 hook，按 `IrGlobal.init_refs` 的偏移对账，字符串元素额外在 `.rodata` 里按元素偏移各开一个标签，见「聚合初始化器里的地址元素」一节）。**读不出字节的初值一律显式报错**：不能用字面量表示的初值（例如 `int g = (int)1e30;` 这种把浮点
转成整数的强制转换）会报 `the ... backend cannot turn the initialiser of the global 'g' into data ...`，
绝不写零充数。**浮点（含嵌套）初值是支持的**：`struct S{double d;} s = {1.5};`、
`double a[3] = {1.0, 2.5, -3.75};`、`struct T{float f; struct I in;} t = { .in = {0.5, 0.25}, .f = 1.25f };`、
`struct V{int n; double d[2];} v[2] = { {1,{0.5,0.25}}, {2,{1.5,-2.5}} };` 与十六进制浮点 `0x1.8p+3`
都按 binary32/binary64 精确舍入落字节（`ark_agg_fill_ex()` 直接写位模式），不再报错。`union` 已支持：按 C99 6.7.8p10 只取**一个**活跃成员（无指派时取第一个，`.f=` 另指，
多于一个成员仍报错），成员本身既可以是指针（`union U u = { .p = &gv };`）也可以是字符数组
（`union U u = { .b = "abc" };`）；位域也支持（`struct B{int a:3; int b:5;} b = {1,2};` 按位落，位域数组同理）。两个后端调同一份实现，所以 ARM 与 RV32I 在这里给出的是同一组字节——曾经 ARM 自己那份"按逗号走"的解析器把字符串元素跳过存 0，`struct Q gq = {3, "abcd", 9}` 的成员全成了 NUL。
  局部聚合初始化器另有一条 0.8.7 修掉的静默错答案：元素初值没有先转换成元素的类型，
  `long long a[3] = {7,8,9}` 的 int 常量只压一个字、而 8 字节的 `IR_STORE` 弹两个字，
  于是三个元素全读成 0（`double a[2] = {1,2}` 同理）。现在每个元素都先走与赋值完全相同的
  转换矩阵（`int -> long long` 加宽、`int -> double` 转换、`_Bool` 归一），
  门禁 `llong_local_init` / `double_local_init_from_int` / `ptr_local_init_null` 钉住这三条。
- **块作用域 `_Alignas` 上限 8 字节**：16/32/64 一律报错（`block-scope _Alignas above 8 bytes is not supported`），
   因为帧只保证 `sp` 8 字节对齐；文件作用域与结构体成员没有这个限制。
- **`va_arg` 依赖小端目标**：`stdlib/include/stdarg.h` 的 `va_arg` 按"槽位地址重解释"取值（`*(type *)(...)`），整数/指针/`double` 通吃，但要求目标为小端。ARM Thumb-2 与全部宿主均满足；大端目标需改为按类型分派。
- **变参的两种镜像形状不能混用**：C/x86_64 每个实参一个 8 字节槽位（`frame+8000` 起，
   序言里把 a0..a7 镜像进去，`irgen` 的 `g_ir_va_slot_region` 负责预留 8064 字节）；
   ARM / RV32I（以及 i386 cdecl）用 4 字节字槽，而且**不镜像**：ARM 在序言里把"还可能装变参的寄存器"
   `r_k..r3` 压栈（`k = NCRN` 向下取偶数），让它们正好落在调用方栈参数块下方
   （区里 word j 接着栈块第 j 字，天然连续），代价随签名是 16 / 8 / 0 字节；
   RV32I 把 a0..a7 落到帧底那 32 字节里（用 `sp_size` 本来就留的余量），地址是
   `s0 - sp_size + 4*k`。i386 cdecl（`-target x86`）是第三种：调用点把每个实参按
   4 字节一个字从右往左压栈，`_ark_va_ptr` 就是 `ebp+8+4*param_count`，即
   **调用方自己的栈参数块**，同样平铺无空洞。`stdarg.h` 靠 `__ARK_VA_WORD_SLOTS`
   选走法，靠 `__ARK_VA_PACKED_WORDS` 区分"有对齐空洞（ARM）"与"平铺（RV32I / x86）"。
   x86 曾被漏在这两处之外，于是它掉进 8 字节槽的默认分支：游标按 8 字节推进，
   而区里是 4 字节一个字，`sum(3,10,20,30)` 读成 10、30、越界（返回 40 而不是 60），
   没有任何诊断。现在它与 RV32I 同一档，整数/指针变参实测正确
   （`tests/run_x86_64_image_tests.py` 的 i386 参考臂从 40/33/4/36/8 变成 60/45/7/78/20）；
   **double 变参在 i386 上也已经能跑**：早先它缺 SSE 双精度通路（汇编期
   `movq needs an xmm operand`），只到"报错拒绝"这一档；i386 浮点通路补齐之后，
   `varargs_double` / `varargs_fp_overflow` / `varargs_mixed` 三条用例的 i386 臂各给 4 / 45 / 55，
   与 x86_64 完全一致（`make test-x86-64` 的每次运行都在跑）。
   **这两个后端的变参帧必须保持小**：`irgen` 的 8064 字节预留由驱动按后端关掉
   （`g_ir_va_slot_region`），因为板上的小程序任务栈只有 4 KB——曾经 8 KB 的镜像区
   在宿主上全绿、到板上必然溢出。`examples/run_va_gate.py` 现在为每个用例断言帧大小
   （`FRAME_CAP = 1024`），并把同一份源码分别交给 gcc 和 arkcc→as→unicorn，比的是
   **运行结果**而不是"有没有报错"。
- **`_ark_va_ptr` 只在变参函数里有意义**：两个后端在非变参函数里引用它时直接报错
   （过去会从地址 0 取指针，静默给出错答案）。
- **ARM 的栈参数没有条数上限**：va 区就是调用方自己的参数镜像，`va_arg` 顺着栈参数往
   上走即可，不需要"够不够 28 个字"这类检查。代价按签名分档：一个命名参数字压 4 个字
   （16 B，返回前多一条 `ADD sp, sp, #16`）、两个或三个压 `{r2,r3}`（8 B）、四个命名字
   压 0 字节（尾声回到普通 `POP {..,pc}`）。非零档位要用 `POP {r5,r6,r7,lr}` 之后
   `BX lr`，因为 `POP {.., pc}` 后面没法再调栈。`run_va_gate.py` 里 `arm/many_stack`
   用 34 个参数字（30 个在栈上）钉住"没有上限"，`asm/region` 四条钉住"压哪几个寄存器"，
   `arm/s2_ll` / `arm/s3_ll` / `arm/s4_int` 钉住瘦身后的区里 64 位与 32 位读都对。
- **`k` 为什么必须取偶数**：压栈字节数要是 8 的倍数，否则帧顶变成 4 mod 8，8 字节局部量
   或 GCC 编译的被调方可能出错。注意"奇数 k 会让区遍历错"是**不成立**的——区里 word j 在
   `base+4j`，8 对齐当且仅当 `(j-k)` 为偶，正是 AAPCS 的"参数字为偶"，对任何 k 都成立。
   门禁的 `frame_align_problems` 把这条做成静态断言（序言的 PUSH+SUB 合计必须是 8 的倍数）。
- **float 实参会被提升成 double**（C99 6.5.2.2p6，`irgen` 发 `IR_F2F`），所以变参调用的
   形参宽度按 8 字节算；`argmask` 的 8 字节位由 `irgen` 一并置上。
- **RV32I 自己的边界**：只从 a0-a7 传参、没有两字值模型，所以超过 8 个参数字的调用与
   64 位实参都被明确拒绝，而不是留下错值。
- **穿过 `...` 的结构体按字内联**：命名形参里超过 8 字节的结构体压的是**地址字**
   （被调方 `IR_GETARG` 按 `aux` 高位的尺寸 memcpy），但变参不同——被调方没有类型，
   `va_arg` 只按连续参数字走，所以载荷必须在线上。调用点按 `ceil(size/4)` 个字压栈
   （word 0 在最上面），`aapcs_assign()` 对超过两个字的实参逐字分配（装得下进剩余寄存器，
   其余进栈）；地址用 `IR_DUP`/`IR_SWAP` 只算一次，最后 `IR_POP` 丢掉。
   5..8 字节的结构体仍是原来的两字规则。**只有 ARM 实现**，另外三个后端由 `irgen`
   报错拒绝（`passing a N-byte structure through '...' is implemented for the arm
   target only`）。
- **穿过 `...` 的复合体按 *alignment* 取偶，8 字节 align-4 复合体可拆分**：AAPCS32 的 NCRN
   取偶条件是实参**类型的 8 字节对齐**，不是 size。实测 `arm-none-eabi-gcc 12.3` 给出决定性
   证据：`struct A8{long long v;}`（8 B/align 8）从 r2:r3 起、`struct A4{int a,b;}`（8 B/align 4）
   从 r1:r2 起不取偶、`struct B8{double;int;}`（16 B/align 8）取偶、`struct B4{4×int}`
   （16 B/align 4）不取偶、`_Complex float`（8 B/align 4）不取偶。因此 `irgen` 在 `wires[i]`
   里额外置 **bit 16** 表示"该实参需 8 字节对齐"（低 16 位仍是字节数）；变参 `float` 已被
   提升成 `double`，所以这里按 8 判而不是按 `float` 的 4 判。`aapcs_assign()` 吃的是调用方与
   被调方共用的对齐数组 `aligns[]`，取偶只由它决定（不传该数组时退回旧的 `size == 8` 语义）。
   8 字节 align-4 复合体在只剩一个寄存器时**会拆分**（word 0 → 该寄存器、word 1 → 栈），
   不是 all-or-nothing：调用方用 `POP {r7}; POP {r<reg>}; PUSH {r7}` 把 word 0 从栈顶抽走、
   word 1 留在栈顶，块拷贝再按 `asplit[]` 只搬 word 1 到栈槽。
   `stdarg.h` 的 `ark_va__take` 因此改用 **`_Alignof(type) >= 8`** 判"这个槽是否落在 8 对齐
   位置"（旧代码用 `sizeof(type) == 8`，遇 A4 这种 8 B/align 4 的类型会多跳一格，与 gcc
   被调方混用时整体错位）。互操作由 `tests/run_arm_abi_mix_tests.py` 钉住：arkcc 与
   `arm-none-eabi-gcc` 各持一侧、unicorn 跑同一镜像，16 例（`a8/a4/b4/b8` × 三字内的奇偶、
   `a4_split` 拆分、`b8_hole` 寄存器/栈之间的空位）双向全通，并带 `SELFCHECK`——故意把期望值
   写错必须报错，否则判 harness 看不见差异。`_Complex` 穿 `...` 仍然拒绝（见下一条），
   所以这一族没有对应用例。
- **复数不走 sret、也不许穿过 `...`**：16 字节的 `_Complex double` 用返回值寄存器（ARM `r0-r3`、
   RV32I `a0-a3`），sret 只留给 size > 8 的 struct/union；穿过 `...` 传复数在调用点直接报错，
   因为 `va_arg` 只能按连续参数字走、被调方没有类型信息。完整矩阵见 4.10。
- **`_Complex` 现在是真的可以裁掉的**（`ARKCC_FEATURE_COMPLEX=0`）：
   早先 `+15 560 B` 的板端增量里，机器后端的四字值通路是无条件编入的，只有一个位标
   `IR_AUX_COMPLEX` 在标记它；那个位现在按档拼接——闸门关时 `IR_AUX_COMPLEX` 展开成
   常量 `0`，于是每一处 `I->aux & IR_AUX_COMPLEX` 都折成 `if (0)`，整块连同它调用的
   `arm_cplx_*` 静态辅助函数一起被丢弃。同理 `ARK_IS_CX(t)` 在闸门关时展开成常量 `0`，
   把 1700 行的 `irgen_expr` 与 3500 行的 `codegen_arm` 里 `kind == TYPE_COMPLEX` 的比较
   折掉，不必插 40 处 `#if`。剩下的 value 驱动路径（复数常量池、复数返回形状 `cplx_ret`、
   复数全局初值、`eval_const_cexpr`、`irgen_try_complex_init`）用 `#if` 直接包裹。
   闸门关时 parser 对 `_Complex` **硬报错**（`is not available in this build: it was
   configured out`），所以"闸门关时不可能出现 TYPE_COMPLEX"是闭合的，被折掉的块本来
   就不可达。
   - 实测（H743 固件，`ARKRTOS_TEST`，`-DARKCC_FEATURE_COMPLEX=0` 走 `OPTFLAGS`，
    其余编译选项逐字不变）：`text 438 812 → 424 988`（**−13 824 B**，FLASH 84.13% → 81.49%），
    `data 2 260`/`bss 463 532` 均不变。
   - 宿主 x86-64（四个后端全编）：`text 556 740 → 535 484`（−21 256 B）。
   - ARM 目标集（与固件同一套 `STM32_CFLAGS`，逐文件 `-c` 后 `size` 求和）：
    `246 554 → 232 926`（−13 628 B）；逐目标 `backend_arm.o −8 664`、`irgen.o −4 264`、
    `sema.o −608`、`parser.o −92`。
   - 与历史 `+15 560 B` 的差额（约 1.7 KB）是**共用的双精度通路与常量序列化**——
    它们同时服务 `double`，闸门关不掉；再加上 `init_is_complex` 字段的接线、
    以及本轮新增的运行期诊断（见下一条，+88 B）。这里不把"−13 824"说成"−15 560"。
   - **行为变化**：运行期 `-fno-complex` 以前是**忽略** `_Complex` 关键字，
    `double _Complex z` 静默变成 `double z`（错答案）；现在报
    `` `_Complex` is switched off by the run-time configuration (complex=0) ``。
    这 +88 B 是本轮有意新增的。
   - 默认值仍是 **1**（宿主 / 交叉 / 板端一致）。翻转默认属于行为变更，
    要与实测体积一起发布，所以这里只提供开关、不改默认。
   - 门禁：`tests/run_complex_gate.py --arkcc <全量> --arkcc-off <裁剪>` 同时钉住
    五件事——全量接受 `_Complex`、裁剪档**带原因地**拒绝、裁剪档照收普通 C、
    不含 `_Complex` 的源在两档下汇编文本**逐字节相同**、`-fno-complex` 报错而非忽略
    （另带一条"自检的自检"：普通源不得出现裁剪档的那句文案）。
- **一次调用的实参上限 64 个**：各后端的实参表停在 64，第 65 个起过去是静默丢弃，
   现在 `irgen` 直接报错；ARM 的总参数字上限 192（超过由后端报错，不截断）。

### 兼容性说明

### 验证边界

- **ARM 执行语义**：已由 `run_arm_exec_test.ps1` 在 `qemu-system-arm -machine mps2-an385` 上验证（编译→链接→真跑→semihosting 退出码，两个不同负载 8/3）；**仍未验**的是"板载产物烧回 Flash 再跳转"这一层（无硬件）。细节见 6.2。
- **x86-64 执行语义已验证**：39 个单文件用例 + 3 个双对象用例在 unicorn 64 位核上真跑 `main` 并断言独立算出的常量，见 6.3 与 [X86_64_BACKEND.md](X86_64_BACKEND.md)。
- **i386 执行语义已验证**：同一批用例再编 32 位、在 unicorn 的 32 位核上跑，期望值不符即 FAIL，不再有 SKIP；浮点、64 位算术、大结构体按值传参、本地数组下标四类历史缺陷 v0.8.2 清零，`[symbol+disp]` 0.8.7 清零，见 6.3。
- **`__at` / `__global_reg` 在 `c` 后端降级为注释**：这两个是 ARM 特有的放置语义，C 后端只把 `__at(addr)` 输出成一条注释，`__global_reg` 仅做解析（提示性关键字），不改变生成代码。要它们真正生效请用 `-target arm`。

- 优化是一套**可选、默认全关**的小 pass（`-O1` 起启用 `ir.constfold` / `ir.dce` / `ir.dce-cfg` / `ir.licm` / `ir.unroll` / `ir.inline` / `ir.const-global`，`--print-pipeline` 可看每个 pass 跑没跑、被跳过的理由是什么；详见 5.14 与 5.x 的自动向量化两条边界）。**没做**的是：寄存器分配器（后端直接按栈槽生成，不把局部量提到寄存器）、SSA / PHI 构造（这套 IR 是栈式三地址，本来就没有 PHI 这个对象）、以及一般意义上的循环变换（`--licm` 只在外提单层循环直线 body 的计算，`--unroll` 只展开常量边界、步长 1、`ARK_UNROLL_MAX`=8 以内的 `for`）。对性能敏感的代码仍建议 `__forceinline` 手动控制。
- 少数罕见的 armcc 内建函数（`__builtin_*` 系列）尚未覆盖；如需要可用 `__asm` 内联汇编替代。

---

## 附录 A：内部数据流

```
source .c
   |
   v
+--------+      #include 展开、#define 替换、条件编译、三字符组替换
| preproc|
+--------+
   |
   v
+--------+      字符 -> token，行号跟踪
| lexer  |
+--------+
   |
   v
+--------+      递归下降，构建 AST，所有节点从 bump 池分配
| parser |
+--------+
   |
   v
+--------+      符号表、类型推断、重定义/未定义检测
|  sema  |
+--------+
   |
   v
+--------+      AST -> 栈式虚拟机四元组 IR（与目标无关）
| irgen  |
+--------+
   |
   v
+--------+      可选：常量折叠 + 死代码剔除 + 函数内联（src/opt.c）
|  opt   |
+--------+
   |
   v
+-----------+    选择 CPU/Scatter/FPU/DWARF 版本
| backend.* |--- emit_asm  -> 文本汇编 / .gen.c
|           |--- assemble  -> 16/32 位机器码（arm 完整实现）
|           |--- link      -> BL 重定位（arm）
+-----------+
   |
   v
.bin / .S / .gen.c / 直接跳转执行（STM32 上跳转到 .ark_code 段）
```

---

## 附录 B：术语表

| 术语 | 含义 |
| --- | --- |
| AST | 抽象语法树（Abstract Syntax Tree） |
| IR | 中间表示（Intermediate Representation） |
| Bump 分配器 | 指针递增式分配，一次性释放，无碎片 |
| Thumb-2 | ARM 32 位混长指令集，Cortex-M3/M4/M7 主指令集 |
| AAPCS | ARM 架构过程调用标准，ARM 调用约定 |
| AXI SRAM | STM32H7 AXI 总线上 512 KB SRAM，起始 `0x24000000` |
| Scatter 文件 | ARM Compiler 链接脚本（`.sct`），定义内存布局 |
| TLS | 线程本地存储（Thread-Local Storage），对应 `.tbss`/`.tdata` 段 |
| DWARF | 调试信息格式标准，v2/v3 由 `--dwarf2`/`--dwarf3` 选择 |
| MSP | MCU 支持包（MCU Support Package），STM32 HAL 的硬件初始化钩子 |
| FileEntry | 本项目自定义的极简 Flash 文件索引项（32 字节） |
| APCS | ARM 过程调用标准，早期 ARM 调用约定 |
| EDG | Edison Design Group，早期 armcc 前端厂商；`__EDG__` 为兼容宏 |

---

## 附录 C：源码与文档编码规范

为便于在多操作系统与多编辑器之间协作，本项目对文件编码做如下约定：

### C.1 文档文件

- 所有 `docs/*.md` 与 `README.md` 使用 **UTF-8**（无 BOM）编码。
- 文档正文用中文编写，代码块与命令行示例保持原样（英文/ASCII）。

### C.2 源代码文件

- 所有 `src/**/*.c`、`src/**/*.h`、`include/*.h`、`port/**/*.c` 等源码文件使用 **GB2312 兼容编码**，即**纯 ASCII 内容**。
- 由于纯 ASCII 是 GB2312 与 UTF-8 的公共子集，此约定同时满足两种编辑器视图。
- **禁止在源代码中出现任何非 ASCII 字节**（含中文标点、全角空格、UTF-8 BOM、以及乱码遗留字节）。
- 所有源码注释必须使用**纯英文**。可用工具校验：
   ```powershell
   $files = Get-ChildItem -Recurse -Include *.c,*.h -Path src,include,port
   foreach ($f in $files) {
      $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
      foreach ($b in $bytes) { if ($b -gt 127) { Write-Host "Non-ASCII in $($f.FullName)"; break } }
   }
   ```

### C.3 为什么这样规定

- 编译器本身作为 v0.8.0 的自举目标，需要在 STM32 等嵌入式环境中运行，那里的编辑器/终端往往不支持 UTF-8；纯 ASCII 源码保证了跨平台可读性与可编辑性。
- 中文文档采用 UTF-8 是 Markdown 生态与 Web 渲染的通行做法，便于在 GitHub、VS Code、Obsidian 等工具中正常显示。
- 源码注释坚持英文，避免因编辑器编码识别错误导致注释乱码进而污染合并、diff、grep 等工作流。

---

## 附录 D：armcc5 工具链与 MDK 构建详解

本附录详细说明如何在 Windows 上使用 ARM Compiler 5（armcc 5.06）编译 arkCC 源码生成可烧录的 STM32 固件，以及如何编译 MDK 工程。完整教程见 [docs/STM32_BUILD.md](STM32_BUILD.md)。

### D.1 工具链准备

| 工具 | 位置（默认安装） | 用途 |
| --- | --- | --- |
| `armcc.exe` | `D:\Keil_v5\ARM\ARMCC\bin\` | C 源码编译 |
| `armlink.exe` | 同上 | 链接 |
| `fromelf.exe` | 同上 | ELF → hex/bin 转换 |
| `armasm.exe` | 同上 | 启动汇编 `startup_stm32h743xx.s` |

确认 armcc5 版本：
```powershell
& "D:\Keil_v5\ARM\ARMCC\bin\armcc.exe" --version
# 输出应包含 "ARM Compiler 5.06 update 7 (build 960)"
```

如未加入系统 PATH，`build_stm32_armcc.ps1` 会自动探测上述默认路径。

### D.2 一键构建

```powershell
cd "<ark-cc-repo-path>"
powershell -ExecutionPolicy Bypass -File build_stm32_armcc.ps1
```

脚本执行流程：
1. 编译 16 个核心 `.c`（`src/*.c`）
2. 编译 2 个 ARM 后端（`src/backend/arm/backend_arm.c` + `src/backend/registry.c`）
3. 编译 2 个 STM32 port（`port/stm32/platform_stm32.c` + `port/stm32/flash_fs_stm32.c`）
4. 编译 5 个 MDK 用户文件（`mdk/STM32H743_ArkCC/User/*.c`）
5. 汇编启动文件（`Startup/startup_stm32h743xx.s`）
6. armlink 链接 + fromelf 生成 `.hex` / `.bin`

输出目录：`bootstrap_x86\armcc_objs\`

| 文件 | 用途 |
| --- | --- |
| `arkcc_stm32.elf` | 完整 ELF（含符号表，调试用） |
| `arkcc_stm32.hex` | Intel HEX 格式（ST-Link Utility 烧录用） |
| `arkcc_stm32.bin` | 纯二进制（openocd 烧录用） |
| `*.map` | 链接 map 文件（内存布局分析） |

### D.3 编译 MDK 工程（uvprojx）

若要使用 Keil IDE 而非脚本：

1. 打开 `mdk/STM32H743_ArkCC/ArkCC.uvprojx`
2. Project → Options for Target：
   - **Device**：STM32H743VIT6
   - **Target**：ARM Compiler 5（注意：默认可能是 V5.06，可在 Keil → Components → Manage → Project Components 切换）
   - **C/C++**：勾选 C99，添加宏 `ARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN`，Include Paths 添加 `..\..\include;..\..\include\..\stdlib\include`
   - **Link**：Scatter File 指向 `Linker\STM32H743VITx_FLASH.sct`
3. Build → Build Target（F7）
4. Build → Download（F8）烧录到 Flash

### D.4 常见构建错误

#### L6915E: The semihosting __user_initial_stackheap cannot reliably set up...

**原因**：armcc5 C 库默认使用 semihosting 初始化堆/栈，与 scatter loading 冲突。

**解决**：`system_stm32h7xx.c` 已提供 `__user_initial_stackheap` 重定向实现，把 C 库堆指向 `ark_heap_buffer`（AXI SRAM）。确认该文件参与编译，并使用 `--c99` 而非 C90 编译。

#### L6220E: Load region RW_AXI size exceeds limit

**原因**：AXI SRAM（512 KB）溢出。map 文件会显示 RW_AXI Size > 0x80000。

**解决**：减小 [include/arkcc_config.h](../include/arkcc_config.h) 中的 STM32 profile 缓冲区尺寸：
- `ARK_POOL_SIZE`（默认 64K）
- `PP_INC_BUF` × `PP_MAX_INC_DEPTH`（默认 8K × 4 = 32K）
- `PP_BUF_SIZE`（默认 32K）
- `ark_heap_buffer`（[User/main.c](../mdk/STM32H743_ArkCC/User/main.c)，默认 32K）

#### #268: declaration may not appear after executable statement

**原因**：armcc5 默认 C90 模式，不允许混合声明与语句。

**解决**：`build_stm32_armcc.ps1` 已加 `--c99`。若在 Keil IDE 中构建，需在 Options → C/C++ → Language 选 C99。

#### Undefined symbol arkcc_on_output

**原因**：`flash_fs_stm32.c` 调用 `arkcc_on_output()` 但未提供定义。

**解决**：已在 `flash_fs_stm32.c` 提供 `__attribute__((weak))` 默认实现，用户可在 `main.c` 中提供强定义覆盖。

### D.5 .sct 文件与 armlink

arkCC 已实现 **scatter 感知链接**（见 [5.5](#55-scatter-描述文件)）：
- **armcc5 路径**：arkCC 自身不参与段放置，段放置由 armlink 根据 `.sct` 文件完成；
- **自托管路径**（STM32 上跑 arkCC，`-link` 模式或单文件 `-c`/`-o .bin`）：`arm_link()` 解析 `.sct`/`.ld`，提取 flash_base/initial_sp，生成 256 条目 Cortex-M 向量表，移动代码并调整符号/重定位偏移。

armcc5 路径下的典型 `.sct` 示例：

```text
LR_IROM1 0x08000000 0x00200000  {
   ER_IROM1 0x08000000 0x00200000 {        /* Flash: 代码 + 只读数据 */
    *.o (RESET, +First)
    *(InRoot$$Sections)
    .ANY (+RO)
    .ANY (+XO)
   }
   RW_IRAM1 0x20000000 0x00020000 {        /* DTCM 128K: 全局变量 */
    .ANY (+RW +ZI)
   }
   RW_AXI 0x24000000 0x00080000 {          /* AXI SRAM 512K: 大缓冲区 */
    *(.ark_heap)
    *(.ark_code)
    *(.ark_buf)
   }
}
```

**段到区域的映射**：
- `.text` + `.rodata` → ER_IROM1（Flash）
- `.data` + `.bss` → RW_IRAM1（DTCM）
- `.ark_heap` + `.ark_code` + `.ark_buf` → RW_AXI（AXI SRAM）

arkCC 在生成汇编/对象时使用 `.section` 指令标记段归属；armlink 根据这些段名将内容路由到正确的内存区域。

### D.6 自托管验证：在 STM32 上编译 STM32 程序

arkCC 固件烧录后，目标板会自动从 W25Q Flash 读取 `/app/main.c` 并就地编译执行。验证步骤：

1. 准备一个测试程序，例如 `/app/main.c`：
   ```c
   int main(void) {
       volatile int *led = (int *)0x48000014;  /* GPIOA ODR */
       *led = 1;  /* 点亮 LED */
       return 42;
   }
   ```
2. 用主机端工具把该 `.c` 写入 W25Q Flash（见 [7.3](#73-烧录文件到-w25q)）。
3. 复位 STM32，串口应输出：
   ```
   === Ark C Compiler on STM32H743 ===
   Compiling /app/main.c from W25Q...
   Exit code: 42
   ```
4. 验证 LED 是否点亮。

---

有关手册或代码的问题，欢迎逐一阅读源码。按照设计，任何文件都不超过 1000 行，各阶段互相独立，方便"挑一个模块单独看"。
