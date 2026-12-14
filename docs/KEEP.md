# S164：字面量/基址保留——真做出来只省 60 条（0.86%），**远不到 300 的判据**，默认关

**结论**：`docs/IRVREG.md` §10 落地顺序的第 ① 项本轮真写出来了（`-fopt-keep`，文本层 pass，
位于 `ark_orphanframe_function` 之后、整个文本管线最后），在 95 TU / Best 15 臂的 6,937 条基线上
**净省 60 条（−0.86%），字节 276,870 → 275,807**。S163 对这一项的预言是「毛额 501、区间着色
K=5 时 343」，本轮实测只有 60 —— 差的不是实现，是**合法集合塌缩**（§6）。因为低于项目
「收益超 200 条才进推荐管线」的门槛，**默认关，只作 opt-in**。

| 量 | 值 |
|---|---:|
| 基线（Best 15 臂、95 TU、`-O2`） | **6,937** 条 / 276,870 字节 |
| `-fopt-keep` 全语料 | **6,877** 条 / 275,807 字节 |
| **净收益** | **−60 条（−0.86%）** |
| 变化单元 | **11 / 95**（其余 84 单元逐字节一致） |
| 增长单元 | **0** |
| S163 的 K=5 判据 | 300 条 → **未达（差 240）** |
| 差分执行对照 | 4 个触发夹具 + 2 个拒绝夹具 + 40 个随机程序，off/on 值与 512 字节 SRAM 快照全部一致 |
| 默认 | **关**（`-fopt-keep` opt-in，`ARKCC_FEATURE_OPT_KEEP` 可整块裁掉） |

## 1. 这条 pass 做什么

默认代码生成是栈机文本：值从 r0 出生，字面量每次用到都 `LDR rX, .Llit_k`，局部变量丢了寄存器就
从帧里 `LDR rX, [sp,#n]` / `[r6,#n]` 重读。S163 把这类重复装载叫「key 的重复装载」，key 有三种：

```
.Llit_<n>          常量池字
[sp, #<n>]         帧槽
[r6, #<n>]         帧槽（有帧指针时）
```

`-fopt-keep` 把一个 key 的**第一次**装载留在 callee-saved 寄存器里，把同一 key 后续的装载
整行删掉、把它读的寄存器改指到保留寄存器。改动只有四种形态（门禁逐行校验）：

1. 删除 `LDR rD, <key>`，且该 key 在同一函数里此前已装载过；
2. 单行 1:1 换名（同助记符、同操作数个数、最多一个寄存器 token 变）；
3. `PUSH`/`POP` 寄存器表加宽（末尾 token 不变：入口仍是 lr、出口仍是 pc）；
4. `SUB sp, sp, #n` / `ADD sp, sp, #n` 立即数变小（每个新保留寄存器减 4 字节）——这就是
   「加宽不花指令」的实现：`PUSH {r5..r11,lr}` + `SUB #32` 变成 `PUSH {r4..r11,lr}` + `SUB #28`，
   函数体看到的帧位置一字不变。没有帧的叶子函数则两边同时加 8 字节（16 → 24），仍然 8 字节对齐。

拒绝的形态一条都不改：key 只有一次装载、值跨块后不再支配、装载点不在支配位置、装载在块尾要跨分支、
值被后续语句重写、装载处在 `IT` 块里、没有空闲的 callee-saved 寄存器可持有。

## 2. 实现与开关

| 位置 | 改动 |
|---|---|
| `include/config.h` | `int enable_opt_keep;`（放在 `enable_opt_remat` 与 `enable_opt_deadblk` 之间） |
| `src/config.c` | 默认 `0`；解析 `-fopt-keep` / `-fopt-keep=0/1` / `-fno-opt-keep`；`ark_log` 里打出 `opt_keep=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_KEEP`（`STM32_MIN` 档 0，其余 1），并挂进 `ARKCC_NEED_LV` 条件列表 |
| `src/main.c` | 编进 0 时按名拒绝：`Fatal error: C3900U: -fopt-keep is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | helper + `ark_keep_function()`，调用点在 `ark_orphanframe_function` 之后、`arm_skip_frame_opts:` 之前 |
| `Makefile` | `test-keep` 目标；已挂进 `test:` |
| `tests/run_keep_tests.py` | 门禁（OFF IS OFF / 钉数 / 改动形态 / 帧平衡 / 差分执行 / 裁剪拒绝） |

pass 本身骑在既有的文本 IR 上：`pp_split_lines` / `cp_parse` / `cp_reads` / `cp_writes` /
`cp_dest_only` / `lv_pass(...)`。**判断读/写集合必须用 `cp_reads/cp_writes/cp_dest_only`，
不能信 `cp_reg` 的保守读集合**（`lv_rw` 对所有寄存器都算读，会把几乎所有候选判成「值被重写」）。
容量上限：`KEEP_MAX_KEYS 192`、`KEEP_MAX_PER 32`、`KEEP_KEY_LEN 44`。

## 3. 实测

### 3.1 逐单元

| 单元 | off | on | 省 |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 218 | 215 | 3 |
| `stm32f4xx_hal_cortex.c` | 390 | 389 | 1 |
| `stm32f4xx_hal_exti.c` | 270 | 267 | 3 |
| `stm32f4xx_hal_flash.c` | 518 | 515 | 3 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 458 | 12 |
| `stm32f4xx_hal_gpio.c` | 457 | 448 | 9 |
| `stm32f4xx_hal_pwr.c` | 185 | 180 | 5 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 160 | 1 |
| `stm32f4xx_hal_rcc.c` | 943 | 938 | 5 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 415 | 8 |
| `stm32f4xx_ll_utils.c` | 363 | 353 | 10 |
| **合计** | **4,398** | **4,338** | **60** |

28 个函数变化，无一个增长；其余 84 单元逐字节相同。

### 3.2 差分执行

夹具与随机程序的检查口径是「off/on 返回值相同 + 512 字节 SRAM 快照相同 + 返回时 sp 与进入时相同」：

| 夹具 | off | on | 结果 |
|---|---:|---:|---|
| `lit`（同一字面量反复装载） | 54 | 50 | 一致 |
| `frame`（帧槽反复读） | 121 | 118 | 一致 |
| `many`（多 key 竞争寄存器） | 81 | 78 | 一致 |
| `branch`（跨块支配） | 69 | 68 | 一致 |
| `spill`（拒绝：溢出循环） | 196 | 196 | 逐字节相同 |
| `mix`（拒绝：混合形态） | 122 | 122 | 逐字节相同 |

另跑了 40 个随机生成的小程序，其中 10 个真的触发保留、30 个不触发，**全部 off/on 一致**。
夹具地址一律用 `0x2000F0xx` 段——unicorn 对 `0x40000000`（外设区）任何 `mem_map` 后的写入都会
`UC_ERR_WRITE_UNMAPPED`，这是上一轮踩过的坑。

## 4. 本轮修掉的严重 bug

第一版收尾把 POP 写成 `keep_emit_list(&out, "POP", newmask)`，而 `newmask` 里带着 lr（它是同一个
PUSH 掩码），于是发出 `PUSH {...,lr}` → `POP {...,r9,lr}`：函数不返回，直接落进后面的常量池执行。
现象是「能编译、能看、跑起来飞掉」，差分执行第一轮就抓住了。正确写法是出口永远 `pc`：

```c
/* the epilogue restores pc, never lr: the mask carries lr only
 * because it is the same mask the prologue pushes behavior from */
if (kd[i] == 1 && kpop[i]) {
    keep_emit_list(&out, "POP", (newmask & ~lv_bit(14)) | lv_bit(15));
    continue;
}
```

修好后 60 条收益不变，文本变成 `PUSH {r4..r11,lr}` / `POP {r4..r11,pc}`。

## 5. 为什么只有 60 条

pass 每遇到一个 key 都记了拒绝原因（同一 key 可多次计数）：

| 拒绝原因 | 次数 | 含义 |
|---|---:|---|
| `consumer/dom` | 80 | 读者不在保留寄存器的支配范围内 |
| `livepastblock` | 54 | 值活过了块尾，块尾不能带出寄存器 |
| `nodom` | 49 | 装载点不支配任何后续读者 |
| `blockend` | 21 | 装载在块尾，跨分支无法安全删除 |
| `rewritten` | 6 | 寄存器/值在中间被重写 |
| `no holder` | 4 | 没有空闲 callee-saved 寄存器 |
| `itbranch` | 1 | 装载在 `IT` 块里 |
| **有 key 但零收益的函数** | **167** | 绝大多数 key 只装载一次，或读者紧跟装载点 |

再往下的放宽（例如允许「领导者不是该 key 的首个装载」）估算只能再得 10–30 条，而每放宽一条规则
都要重新证明差分等价，**收益/风险不划算，本轮停止调优**。

## 6. 与 S163 预言的差距

S163 的 501（K=5 时净 343）是**不含支配性约束的毛额**：它数的是「同一 key 的重复装载共 846 次 /
388 个符号」，并假设所有第二次及以后的装载都能删掉。真实现时合法集合塌缩成三件事：

1. **大部分 key 只有一次装载**：388 个符号里绝大多数在函数内只出现一次，删不掉；
2. **值必须跨块存活**：栈机的值生命周期基本就是一个语句，跨块后要重新装载——这不是缺陷，
   是文本 IR 的形态；
3. **非支配后续装载**：即便同一 key 装载两次，第二次也可能在第一次不支配的分支里。

换句话说：S163 的上限是「如果 IR 有 def/use 并且分配是全局的，能拿多少」；本轮是「在今天的
栈机文本上，不引入 IR 重写能拿多少」。60 与 343 的差就是 S8b 重写值的那部分钱，本轮把它量实了。

## 7. 旁证：`-fopt-split` + `-fopt-bot2` 的既有误编译（未修，只记录）

调试夹具时发现一个与 keep 无关的既有缺陷：`-fopt-split` 与 `-fopt-bot2` 同时开时，下面这种
循环会被写坏循环变量（`MOV r0, r2` 覆盖了 `i`）从而死循环：

```c
unsigned i;
for (i = 0; i < 8; i++) sum += i;
```

单独任一个开关、或基线管线都正常。两个开关都是 opt-in、且都不在默认推荐管线里，属 S149 的
范围，**本轮不修**，只在这里留证（夹具因此改用其它形态）。复现：`D:/AItools/tmp/s164/dr/k_loop.c`。

## 8. 复现

```bash
# 1) 两臂实测（Base + Best15，产出 asm_<tag>/ 与 res_<tag>.json）
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py keep -fopt-keep

# 2) 差分执行（4 个触发夹具 + 2 个拒绝夹具 + 40 个随机程序）
python -X utf8 D:/AItools/tmp/s164/fix2.py
python -X utf8 D:/AItools/tmp/s164/probe.py
python -X utf8 D:/AItools/tmp/s164/fuzz.py

# 3) 门禁（需要 unicorn；裁剪构建检查需要 gcc）
make test-keep
#    或
D:/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_keep_tests.py ./arkcc.exe
```

门禁的最后两项（`C3900U` 拒绝 + 裁剪后产物一致）需要 `gcc`，而 gcc 在 msys2 环境里必须让
`TMP`/`TEMP`/`TMPDIR` 真的传进子进程，否则报 `Cannot create temporary file in C:\Windows\`。
给它的写法：

```bash
PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH" \
python -X utf8 -c "
import os,sys,runpy
for k in ('TMP','TEMP','TMPDIR'): os.environ[k]=r'D:\AItools\tmp'
sys.argv=['tests/run_keep_tests.py','./arkcc.exe']
runpy.run_path('tests/run_keep_tests.py', run_name='__main__')"
```

## 9. 决策

- **实现保留**：代码、门禁、开关全部留下来，它是一条真通道，后面接三地址 IR 时可以直接复用判定逻辑。
- **默认关**：`−60` 远低于 200 条门槛，进推荐管线不值；`-fopt-keep` 保持 opt-in，`OFF IS OFF`
  逐字节成立。
- **停止调优**：拒绝统计说明这条通道在今天的文本 IR 上已到顶，继续放宽规则只能换来 10–30 条。
- 与 S163 的关系：S163 的 380–472 依旧需要 S8b 重写；本轮证明「不重写 IR 只做文本保留」能拿的就是 60。
