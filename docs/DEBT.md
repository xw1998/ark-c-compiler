# 欠账盘点（2026-12-10）

只记录**本机复现过**的缺口：每一条都写了怎么看见它。没验过的、只是"觉得可能有问题"的
不进来——这个项目最怕的失败模式是"看起来对"。

复现环境见 `docs/BUILD.md` §2.1（gcc 16.2 / GNU Make 4.4.1 / venv + unicorn 2.1.4，
全部在 `D:\AItools`）。

---

## 1. `-c` 的行号在头文件或死区之后是错的（**最贵的一条**）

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

**为什么没顺手修**：要修得同时动三处架构——词法器认识 `#line` 并改自己的行号、
`Token` 带上文件名、`diag` 能回显任意文件（现在 `src/diag.c` 明写 "Only the main file
is echoable"）。这是一条设计改动，不是补丁，需要单独一轮。

**已经做了一半**：`-E` 的输出契约（§2）解决了"文本可定位"，内部流水线仍未解决。

## 2. `#line` 指令与 `__FILE__`（与 §1 同根）

- `#line 100 "x.c"` 仍然"接受并忽略"（`src/preproc.c` 里那行注释）。
- 头文件里的 `__FILE__` 展开成**主文件名**：

  ```
  $ cat fh.h     ->  static const char *hn = __FILE__;
  $ arkcc -E fmain.c | grep hn
  static const char *hn = "fmain.c";   /* C99 要求 "fh.h" */
  ```

两条都等 §1 的 `Token` 文件名机制。

## 3. `-E` 的行标记（**已修，见 docs/PP_MARKERS.md**）

进文件 / 返回父文件 / 死区 ≥6 行三处发 `#line N "f"`，`make test-ppmark` 11 项断言。
`#if 0` 8 行死区现在输出 `#line 10` 而不是塌成 2 个空行。

## 4. 代码密度对 armcc 停在 1.309×

语料 95 TU、`-O2`、推荐管线：**7,362 条指令 / 287,353 B**，armcc `-O2` 同语料
**5,625 条**，比值 **1.309×**（`docs/EXPR_MODEL.md` §113）。S110–S115 已经把文本层
的四个机械浪费（常量物化、死块/死帧、分支、桶形移位）吃掉；剩下的
`MOV +790 / LDR +728 / STR +308 / PUSH+POP +486` 是**同一个根因**：每个值写一次帧单元、
每次使用都读回来。再往下要的是 alpha-5 全量寄存器分配器（重设计三条 RMIR 形式），
不是再加一个 peephole。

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
