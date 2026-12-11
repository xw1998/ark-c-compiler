# 值形态的公共子表达式/装载冗余消除（`-fopt-gvn`）

[English](GVN.en.md) | 中文

> S139。一句话：**在值形态（RMIR）上给纯运算和装载编号，支配的重复定义改写到
> 第一处，尾部那条留一个 `NOP`。**
>
> 实现位置：`src/backend/arm/backend_arm.c`，`rme_gvn()` + `rme_gvn_loads()`
> 门禁：`tests/run_gvn_tests.py`（`make test-gvn`）
> 开关：`-fopt-gvn` / `-fno-opt-gvn`，INI `opt-gvn=` / `gvn=`
> 裁切：`-DARKCC_FEATURE_OPT_GVN=0` 时按名拒绝（`C3900U`）
> **默认关**（`enable_opt_gvn = 0`），要显式打开。

---

## 1. 做在哪一层

值形态已经把函数变成「值 = 定义」的列表，所以 CSE 只是给**相同算子 + 相同源值**
的定义分配同一个编号，再把后来的使用改指向第一处定义。放在 `rme_gvn` 阶段
（`rme_dce` 之后、建 CFG 之前），因此它只管**块内**的重复；跨块的装载冗余由
`rme_gvn_loads` 在 CFG 上做一次 must 分析处理：

- `in[b] = AND out[p]`（所有前驱都可用才算可用），`out[b] = in[b] && !kill[b]`；
- `kill` 按写集合算：普通帧写只杀帧装载，全局写只杀全局装载，`RM_CALL` /
  `RM_STOREIDX` / `RM_BFLDS` / 任何 `volatile` 标记杀全部；
- 命中就重命名 + 尾部 `NOP`。

候选运算符：`RM_ALU`、`RM_ALU1`、`RM_TRUNC`（纯运算），`RM_LOAD`、`RM_LOADSYM`、
`RM_LOADIDX`（装载）。`volatile`、`IR_AUX_SLOT64`、`IR_AUX_COMPLEX` 一律不进候选。

## 2. 为什么收益很小（诚实的结论）

STM32 HAL 语料里，重复最多的装载是**外设寄存器读**——`RM_LOADIDX` 带
`aux = 0x10000`（volatile）。这类读必须每次真的读硬件，任何 CSE 都是错的，
候选规则直接排除。剩下能合并的只有重复的算术比较，以及少量非 volatile 的
局部装载。

实测（95 个 TU，推荐管线 + 开关）：

| 量 | 数值 |
| --- | --- |
| 关 | 7,172 条 / 285,395 字节 |
| 开 | 7,170 条 / 285,252 字节 |
| 净差 | **-2 条 / -143 字节** |

四个单元变化，其中两个还**变大**：`stm32f4xx_hal_gpio.c` +1、
`stm32f4xx_ll_utils.c` +2——把一个被两处使用的比较物化成布尔值
（`ITE` + `MOVNE #1` + `MOVEQ #0`）比两边各发一次 `CMP`+分支更贵。这是
「CSE 省定义、布尔化多一条」的常见权衡，不是缺陷。

按项目惯例，收益不达判据的 pass 默认关、保留开关与门禁、文档写清数字。
这条的结论是：**值形态上还有冗余，但主体不是可 CSE 的普通装载**。

## 3. 门禁说了什么

`make test-gvn`，11 项：

1. **OFF IS OFF**：推荐管线与 `+ -fno-opt-gvn` 在 95 个单元上逐字节相同，
   总数钉在 7,172 / 285,395。
2. **触发且净不增长**：开开关后总数钉在 7,170 / 285,252，变化集恰为四个钉住的
   单元、各按钉住的条数移动，其余 91 个单元逐字节相同，语料净不增长。
3. **支配是规则**：夹具里 `a + b` 在支配块内重算 → 少一条 `ADD`；`volatile`
   读放在 `if` 的两臂 → 两臂逐字节相同（不跨支配合并、不动 volatile）。
   两臂在模拟器上返回值相同。
4. **裁掉就拒绝**：`-DARKCC_FEATURE_OPT_GVN=0` 的构建按名拒绝该开关
   （`C3900U`），不带开关时输出与完整构建逐字节相同。

## 4. 与其它 pass 的关系

- `rme_gvn` 在 `rme_dce` 之后跑，删掉的重复定义由 `rme_dce` 的下一轮或发射前的
  `NOP` 清掉；`rme_gvn_loads` 在 `rme_addrkeep` 之前跑，先合并装载、再合并地址。
- 与 `-fopt-addrkeep` 正交：addrkeep 合并的是地址**物化**（`MOVI`/`LEA` 家族），
  这里合并的是**读和算**。
- 默认关，所以推荐管线的输出不受影响（门禁第 1 条即为此钉的）。
