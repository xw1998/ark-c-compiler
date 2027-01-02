# 发射汇编文本契约（`.s`）

`arkcc -S` 的输出是**给人和其他工具读的文本**，编译器自己的对象路径（`-c`，ARKOBJ2）
从头到尾不读这份文本，因此文本层的错误不会被任何既有门禁发现。本文记录 S129 度量并修复
的两条承诺，以及仍然存在的诚实边界。

## 1. 为什么需要单独的门禁

内部路径上，符号信息走对象符号表、指令走二进制编码。文本路径是另一条腿：

- 用户会拿 `.s` 交给 `arm-none-eabi-as`、Keil 的 `armasm`，或贴进 issue；
- 别人读 `.s` 判断「这个函数是导出还是文件私有」;
- 切片/裁剪构建只生成 `.s` 交给外部工具链时，编译器不参与。

所以「`.s` 里写了什么」本身就是契约，必须有自己的断言，不能靠「内部路径能跑」推断。

## 2. 承诺一：符号可见性是源码语义的直接函数

| 源码形态 | 期望的 `.s` | 修复前 |
| --- | --- | --- |
| `int f(void)` | `.global f` + `.type f, %function` | 一致 |
| `static int f(void)` | `.local f` + `.type f, %function`，**无 `.global`** | 每个函数都写 `.global` |
| `__attribute__((weak)) int f(void)` | `.global f` + `.weak f` | 一致 |
| `__attribute__((used)) static int f(void)` | 仍无 `.global`，改写 `.local f`，`@ __attribute__((used))` 注释保留 | 有 `.global` |

修复前 ARM 后端是三个后端里唯一的例外：`riscv32`（`backend_riscv32.c:938`）与
`x86_64`（`backend_x86_64.c:592`）早就按 `!is_static` 门控 `.globl`。后果不是风格问题：
每个 HAL 翻译单元都 include `core_cm4.h`，里面是 `static inline` 的 `NVIC_*`、
`SysTick_Config` 等。这些内联体一旦没被内联掉就成了函数，被无条件导出，两个单元一起
链接就是 `multiple definition`——一个源码里根本不存在的错误。

实测（两个各含 `static int helper(int)` 的单元）：

```
修复前: b.o: in function `helper': multiple definition of `helper'; a.o:... first defined here
S129:   汇编文本不再导出 static，`.s` 可被 as 接受
S130:   对象符号表里两个私有体各有其名 -> nm ab.o -> t helper$$<hash>, t helper$$<hash>, fa/fb = T, wfun = W
```

S130 补齐的是文本层之外的最后一公里：汇编器把 `.local` 记进 `AsmLabel.is_local`，对象
写出层再给每个单元私有符号加 `$$<FNV-1a(输入路径) 低 8 位十六进制>` 后缀。**对象格式没变**
（仍是 `name_len(4)+name+offset(4)+type(1)+is_weak(1)`），变的是名字：`ld_add_sym()` 按名字
建表，只加一位 local 标志仍会让 b.o 的 `helper` 解析到 a.o 的那一份。

弱符号的跨单元重复是**合法**的，不能一起收掉：旧语料里 `HAL_MspInit`、`HAL_RCC_DeInit`
各被 2 个单元定义，正是 `__weak` 的用途，它们必须保留 `.global` + `.weak`。

## 3. 承诺二：文本能被真正的汇编器接受

修复前头部是：

```asm
; Ark C Compiler - generated Thumb-2 assembly
.thumb
.text
```

两处都不合法：

1. GNU as 把 `;` 当**语句分隔符**（ARM 语法里行注释是 `@`），于是第一行被当成一条空语句
   后面跟垃圾，报 `bad instruction`。
2. 缺 `.syntax unified`。函数体里已经在用 `IT` 块和 `MOVGT`/`MOVLE` 这类条件后缀，
   统一语法是它们成立的前提；不声明时 as 报
   `Thumb does not support conditional execution`。

修复后：

```asm
@ arkcc
.syntax unified
.thumb
.text
```

`@ arkcc` 是 `-O2`（`-fopt-tidy`）下的横幅（S231）：tidy 文本 pass 把原来的长横幅
`@ Ark C Compiler - generated Thumb-2 assembly` 缩成这一行，并在整份文本没有 `.loc` 行时
删掉 `.file 1 "<unit>"` 声明；不开 tidy 的构建仍是长横幅并总是带 `.file`。`@` 同时被
GNU as 和 armasm 接受为注释起始符，是两种工具链唯一的交集，因此头部改成 `@`
不需要按目标分叉。S232 起，tidy 文本 pass 还会删除未被引用的 `.L*` 局部标签行
（名字在整份文本按词边界只出现 1 次）与空行（0 字节行）；非 `.L` 标签、被引用
标签与含空格/tab 的行不动，指令与对象字节不变。

## 4. 边界（诚实写明，未修）

**4.1 `--reloc-data` 的 `.arkdata*` 伪指令**

95 个语料单元里有 **87** 个能被 `arm-none-eabi-as` 直接汇编。剩下 **8** 个
（`a4/a5/a19/a25/a26/a54/...`，即使用 `--reloc-data` 的单元）仍然不行：它们用
`.arkdata` / `.arkdatasym` 这类**内部伪指令**表达「这里要放一个需要重定位的数据符号」，
属于 arkcc 自己的对象格式方言，GNU as 不认识。这不是缺陷，是格式选择；要支持外部汇编
需要把这两条伪指令改写成标准的 `.section` + `.long sym` 序列，属于另一项工作。

**4.2 每个 TU 一个 `__arkcc_init_globals` 强符号**

后端在「本单元有 .data/.bss 全局量」时无条件发射

```
.global __arkcc_init_globals
```

这**不是**缺陷：同名是设计，链接器按对象顺序把每一份串成一条链，全部执行
（`src/compiler.c:2859` 起，「chain every object's `__arkcc_init_globals`」）。完整镜像
链接（`--reloc-data`，多对象唯一被支持的成图模式）下，`ld_add_sym` 保留第一份定义之后，
链把其余 body 依次 `BL` 进来，`PUSH {lr}` 保存返回地址，最后 `POP {pc}` 交回
`Reset_Handler`，所以四个单元的全局量都会初始化。

`ld_add_sym` 对 `__` 开头的重复强符号只计数、不逐条告警（避免每个对象重复报同一批私有
运行时 helper），因此这条链在 `-v` 之外是静默的。

真正的缺口只剩 `-r -link` **部分链接**（把多个对象合并成一个对象、不成图）：这一遍没有
还在上面那条链，同名 body 会被合并成第一份。这与 §129.5 的 `static` 问题同源——对象
符号表没有 «文件私有» 这一位，`obj_put_sym()`（`src/compiler.c:861`）写不出「local」。
修法在 §130 预注册；在那之前，`-r -link` 的多单元 `.data/.bss` 初始化语义应以
「不成图、不初始化」理解，而不是「键接成功即正确」。

## 5. 门禁

`tests/run_linkage_tests.py`（`make test-linkage`），13 项，每项都有反证：

| # | 断言 |
| --- | --- |
| 1 | `static` 函数不出现在 `.global` |
| 2 | 普通函数仍有 `.global` |
| 3 | `__weak` 同时有 `.global` 和 `.weak` |
| 4 | 头部首行以 `@` 开头 |
| 5 | 头部声明 `.syntax unified` |
| 6–7 | 两个夹具的 `.s` 都能被 `arm-none-eabi-as` 汇编 |
| 8 | 删掉 `.syntax unified` 必须失败（`rc=1`），证明该指令不是摆设 |
| 9 | 两个含同名 `static` 的单元 `ld -r` 合并成功 |
| 10 | 合并对象里 `nm` 显示 2 个 `t helper`（小写 t = local） |
| 11 | `fa`/`fb` 仍为 `T`，`wfun` 为 `W` |
| 12–13 | **反证**：把 `.global helper` 塞回去，同一链接必须报 `multiple definition` |

第 8 与第 12–13 项是「门禁真能失败」的证明；没有它们，前两项可以在指令完全失效时仍通过。

查找汇编器的顺序：`$ARKCC_ARM_AS` → `D:/tools/mdk_agent_toolchains/*/bin` →
`~/armgnu-extract/*/bin` → `which arm-none-eabi-as`，且**必须真正产出 > 64 字节的目标文件**
才采信——本机 `armgnu-extract` 下全是 0 字节 stub（`as --version` 输出空、`rc=0`、
不生成文件），只按退出码判断会得到假绿灯。

## 6. 裁剪成本

这两处修复是纯修正，无开关、无运行时开销、无代码体积增量（头部多了 1 行
`.syntax unified`，`static` 函数少了 1 行 `.global`）。任何裁剪构建自动继承，
不需要 `ARKCC_FEATURE_*` 门控。
## 7. 对既有钉值的影响（逐条已复测）

文本字节钉值（`tests/run_*.py` 里以 `len(text.encode('utf-8'))` 计的那种）在 95 个语料单元上
整体平移 **+335 B**：每个单元多一行 `.syntax unified`（18 B × 95 = 1,710），减去不再发射的
`.global <name>` 行（`static` 函数每个一行），净 +335。指令条数**一条不变**——这两处改动
只碰可见性与注释，不动指令。

| 钉值 | 旧 | 新 |
| --- | ---: | ---: |
| `run_chainfold` / `addrfold` / `brclean` / `deadblk` / `pushpop` / `remat` / `movtpair` / `regbirth` 的 unoptimised 语料 | 367,376 | 367,711 |
| `run_chainfold` ON | 353,318 | 353,653 |
| `run_addrfold` 的 `S17+S19-a` / son | 353,031 / 352,281 | 353,366 / 352,616 |
| `run_brclean` / `run_deadblk` 的 ON | 361,204 / 359,826 | 361,539 / 360,161 |
| `run_pushpop` ON | 367,089 | 367,424 |
| `run_remat` ON / son | 365,020 / 350,651 | 365,355 / 350,986 |
| `run_movtpair` 的 `-fno-opt-birthdest` | 369,671 | 370,006 |
| `run_regbirth` OFF | 369,994 | 370,329 |
| 350,651 家族（`alloc` / `bot2` / `isel2` / `rmir` / `rmemit` / `ssaemit` / `vemit` / `vregemit`） | 350,651 | 350,986 |
| `run_bot2` ON | 301,041 | 301,376 |
| `run_isel2` ON | 348,696 | 349,031 |
| `run_logbranch` ON | 287,567 | 287,902 |
| `run_bittest` OFF / ON | 293,346 / 292,502 | 293,681 / 292,837 |
| `run_fullopt` 四臂 | 293,346 / 288,459 / 292,288 / 287,353 | 293,681 / 288,794 / 292,623 / 287,688 |
| `run_ssaemit` / `run_vemit` / `run_rmemit` ON | 329,290 / 363,389 / 349,912 | 329,625 / 363,724 / 350,247 |
| `run_chainfold` 的 `stm32f4xx_hal_dma_ex.c` | 1,671/70,245 → 1,315/56,187 | 1,671/70,228 → 1,315/56,170 |

`run_orphanframe_tests.py` 钉的是文本 SHA-256 前 16 位，两臂都换：
`off 0bca65e5758fc4ba → 77842cf6d60776c5`、`on 0d3e43b139ceaeb9 → eaa128c50a5ed5d2`。
它同时钉的 `WANT_ON_BYTES = 30484` 是 `4 × 7621`（每指令 4 字节的图像口径），**不变**。

这轮刷新没有改任何判据：`0 个单元变长`、`OFF IS OFF`（现在比的是同版本两种开关，仍逐字节）、
`每个单元的指令增量仍是旧钉值` 全部照旧通过；刷新的只有「文本含头部指令」这一项数字。