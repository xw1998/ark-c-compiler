# 欠账盘点（2026-12-10）

只记录**本机复现过**的缺口：每一条都写了怎么看见它。没验过的、只是"觉得可能有问题"的
不进来——这个项目最怕的失败模式是"看起来对"。

复现环境见 `docs/BUILD.md` §2.1（gcc 16.2 / GNU Make 4.4.1 / venv + unicorn 2.1.4，
全部在 `D:\AItools`）。

---

## 1. `-c` 的行号在头文件或死区之后是错的（**已修，见 docs/SOURCE_POSITIONS.md**）

```c
/* m.c */                       /* h.h 有 3 行 */
#include "h.h"
int ok = 1;
int bad = undefined_thing;     /* 真实行号 3 */
```

```
$ arkcc -c m.c -o m.o
"m.c", line 6: Error:  #20: identifier "undefined_thing" is undefined
```

报 `line 6`。原因：预处理把头的 3 行内联进缓冲区，词法器数的是**缓冲区**的行号。
`#if 0` 同理（整段塌成 2 个空行）。后果不是"没写好看"，是**用户按报的行号找不到错误**。

**已修（2026-12-10）**：不是当初设想的"词法器认 `#line` + `Token` 带文件名 + diag 回显任意
文件"，而是**带外行号映射**——预处理器在输出缓冲之外记下每一行来自哪个文件的哪一行
（`include/srcmap.h`、`src/srcmap.c`），诊断层打印时把缓冲区行号翻译成用户写的位置，回显
仍按缓冲区行号从预处理文本里取。`Token`/AST/`.loc`/目标字节/`-E` 输出一个都没动，所以新旧
产物的字节完全一致；`make test-srcmap` 14 项断言覆盖两个方向。为什么换路线见
`docs/SOURCE_POSITIONS.md` §3。

## 2. `#line` 指令与 `__FILE__`（**已修，见 docs/SOURCE_POSITIONS.md**）

- `#line 100 "x.c"` 仍然"接受并忽略"（`src/preproc.c` 里那行注释）。
- 头文件里的 `__FILE__` 展开成**主文件名**：

  ```
  $ cat fh.h     ->  static const char *hn = __FILE__;
  $ arkcc -E fmain.c | grep hn
  static const char *hn = "fmain.c";   /* C99 要求 "fh.h" */
  ```

**已修（2026-12-10）**：`#line N ["file"]` 在预处理器里按 C99 6.10.4 真正生效（下一条源行
是 N；文件名成为其后 `__FILE__` 与诊断的文件名），`__FILE__` 改为展开"当前文件"而不是
`g_main_file`。`make test-srcmap` 断言 `__LINE__==100`、`__FILE__=="virt.c"`、`#line` 之后的
诊断报 `"virt.c", line 102`。

## 3. `-E` 的行标记（**已修，见 docs/PP_MARKERS.md**）

进文件 / 返回父文件 / 死区 ≥6 行三处发 `#line N "f"`，`make test-ppmark` 11 项断言。
`#if 0` 8 行死区现在输出 `#line 10` 而不是塌成 2 个空行。

## 4. 代码密度对 armcc 停在 1.275×（文本层已穷尽，差在发射器不拥有局部变量）

语料 95 TU、`-O2`、推荐管线（S137 起 12 个旗标，含 `-fopt-boolfold`）：
**7,172 条指令 / 285,395 B**；同一语料 armcc `-O2` **5,625 条**，比值 **1.275×**
（`docs/EXPR_MODEL.md` §137）。S137 之前是 7,269 / 288,636（1.292×），§113 记的 1.309×
是 S134 之前的 `-fopt-litpool` 口径；S142 之前是 7,176 / 286,276。

S110–S137 已经把文本层的机械浪费（常量物化、死块/死帧、分支、桶形移位、布尔物化、
逻辑条件、就地选指）全部吃掉，而且这一层**已经量尽**：把 `BASE` 的 33 个 pass 逐个
加在值形态上实测全部 `+0`；剩下的 peephole 上界只有 `UBFX` 29、`MOVW`/`MOVT` 15、
`MOV r0,rX` 109、同块槽前向 19，都低于项目 200 条的落地门槛（§122–§129）。

`-fopt-addrkeep`（S138）把「同一函数内一个地址只物化一次」从文本层搬到值形态、让分配器
决定是否占寄存器，实测 **7,176 → 7,025**（−151 条 / −3,305 字节，12 个单元、无增长），
**低于 200 条判据，因此默认关、不进推荐管线**（`docs/EXPR_MODEL.md` §138）。它确认了这
条路的语义是对的，但 `-fopt-litpool` 已把每次合并压成 1 条，剩下的额度只能靠发射器重写
兑现。若启用该开关，比值是 7,025 / 5,625 = 1.249×。

S141/S142 之后又落了三个默认关的值形态开关，都低于 200 条门槛、都在各自文档里如实
记录：`-fopt-gbase`（S141，跨调用保留数据段基址，−11 条，`docs/GBASE.md`）、
`-fopt-ubfx`（S142，`(x & M) >> n` 合成 UBFX，−21 条，`docs/UBFX.md`）、
`-fopt-arghint`（S143，参数/实参寄存器提示 + 区间加宽收紧，−31 条，`docs/ARGHINT.md`）。
S143 顺带量清了额度：非叶子函数的池只有 `r0/r1` 可承载提示，`r2/r3` 是发射器的临时
寄存器——要让四个参数寄存器都能兑现，得把借 `r2/r3` 的发射序列改走 `r12`，属于
alpha-5 的发射器重写，不是再加一个提示。

S144（无开关，纯修错）修掉了值形态的帧塌缩：S88 按"剩下的本地访问"重算帧，但 `&a`
是 `RM_LEA` 而不是 LOAD/STORE，`int a[2]` 被算成 0 字节，帧缩到零、对象压在保存寄存器
上，`POP {r4, pc}` 把 `pc` 从 `a[1]` 恢复（模拟器报 `fetch from unmapped`）。语料里
没有这种函数，所以总数一个字节都没动。`docs/FRAMELEA.md`。

差额的根因是**发射器不拥有局部变量**：armcc 在函数入口把全局基址一次进 `r9` 再派生
`r10/r11/lr`，C 局部常驻寄存器、用 `UBFX`；值形态把每个 C 局部当内存槽
（`STR r0,[sp,#24]` / `LDR r7,[sp,#24]` 成对反复），全局基址每次使用都重装。
跨过 1.0× 要做的是 alpha-5 全量寄存器分配 / mem2reg 级重写（重设计三条 RMIR 形式），
不是再加一个 peephole。**尚未超过 armcc。**

## 5. 板端欠账（`docs/BOARD_VALIDATION.md` §8，仍然成立）

| 欠账 | 现状 |
| --- | --- |
| 每语句约 1.3 KB 的 arena | 大函数在板上仍受 RAM 限制 |
| 串口 RX 偶发丢字节 / 板子偶发失联 | 门禁自动复位兜底，寄存器级根因未定位 |
| 板端没有上传 `aeabi_float.c` | 板端用例走 VFP 或整型路径，软浮由宿主 `test-softfloat` 覆盖 |
| `pyocd -m` 需要固定 cwd | 已修（`reset_board()` 固定） |

**本机无法复验**：探针/板子未接入时，上述四条一条也测不了；`make stm32-check` 需要
armclang，本机没有（见 §7）。

## 6. 门禁的外部依赖只有一个，已写进构建文档

`test-arm-exec` / `test-softfloat` 的 ARM 侧需要 Python 包 **unicorn**（QEMU 核心）。
没有它时那两个门禁打印 `skipped` 并退出 0——**编译器本身不依赖它**，但"全绿"的含义
会因此不同。装法与版本钉在 `docs/BUILD.md` §2.1。

## 7. 本机缺的工具链（不是代码欠账，是环境欠账）

| 缺什么 | 影响 |
| --- | --- |
| armclang / armlink（Keil MDK-ARM） | `make stm32-check` 的两种 scatter 布局核验跑不了；H743 镜像体积/内存核算无法复现 |
| `arm-none-eabi-gcc` / 任一交叉 gcc | 无 |
| Linux / WSL 发行版 | `docs/BUILD.md` §3 的 Linux 宿主一栏只能是静态核对，不是"跑过" |
| `D:/Keil_v5/UV4/UV4.exe` | 板端固件编译/烧录命令在本机跑不了（文档里那条命令保留，路径按各人安装位置） |

规则：这些都装 `D:\AItools` 下的子目录，仓库只放脚本。

## 8. 仓库里的 `arkcc.exe` 是未跟踪的本地产物

`.gitignore` 第 55 行忽略 `arkcc.exe`，所以它是**每台机器自己构建**的。2026-12-10 之前
仓库根目录那份是旧工具链的 32 位产物，行为与源码不一致（已用 gcc 16.2 重建并备份旧件
到 `D:\AItools\tmp\objir\`）。`docs/BUILD.md` §2.1 已把"必须用同一工具链重建"写成规则。

## 9. `--vectorize` 接受但什么也不做

`--vectorize` / `--no_vectorize` 按 armcc 兼容接受（`src/config.c`），但 arkcc 没有
向量化器，`-fopt-*` 里也没有对应开关。与 armcc 的行为差异是真实的：armcc 会向量化。
保留它的理由是不让既有 MDK 工程因为一个无害旗标而编不过。
