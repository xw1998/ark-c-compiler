# 值形态：取过地址的帧对象必须留住帧（S144）

[English](FRAMELEA.en.md) | 中文

> S144，**修一个错译的帧**。一句话：**S88 按"剩下的本地访问"重算值形态的
> 帧大小，但 `&a`（以及一切把聚合体地址传出去的写法）在 RMIR 里是一条
> `RM_LEA`，不是 `RM_LOAD`/`RM_STORE`——`int a[2]` 因此被算成 0 个字节，帧缩到
> 零，对象直接压在保存寄存器上，`POP {r4, pc}` 把 `pc` 从 `a[1]` 里恢复出来。**
>
> 实现位置：`src/backend/arm/backend_arm.c`，`ark_rmemit_function()` 里 S88 的
> 帧足迹重算（`if (valform) { ... }`）
> 门禁：`tests/run_framelea_tests.py`（`make test-framelea`）
> 没有开关：这是修错，不是新特性；关掉它的构建和不带它一样是错的。

---

## 1. 复现

```c
int sum(int *p, int n) { int s = 0; int i; for (i = 0; i < n; i++) s += p[i]; return s; }
int main(void) { int a[2]; a[0] = 1; a[1] = 2; return sum(a, 2); }
```

`-fopt-bot2`（值形态）编译出的 `main`：

```asm
main:
    PUSH {r4, lr}
    ADD r0, sp, #0        @ a 的地址 —— 但 sp 下面根本没有 8 字节的帧
    MOV r1, #1
    STR r1, [r0]          @ 写 a[0] = 保存的 r4
    ADD r0, sp, #0
    MOV r1, #2
    STR r1, [r0, #4]      @ 写 a[1] = 保存的 lr
    ...
    POP {r4, pc}          @ pc 从 a[1] 恢复 = 2
```

模拟器上的结果是 `fetch from unmapped 0x00000002`——求和是对的（3），返回地址
是错的。这条路径**只在值形态**出现；栈机形态自己算帧，是对的。

## 2. 为什么是 S88

S88 让值形态只给"还留在内存里的本地单元"留帧：帧足迹从指令流本身读，
`RM_LOAD`/`RM_STORE` 的 `val` 就是字节偏移，没访问的单元不占字节。这条规则对
标量是精确的（被提升的标量根本不碰内存，取过地址的标量保留 LOAD/STORE），但
**聚合体取地址不产生 LOAD/STORE**：`IR_PUSH_ADDR` 翻译成 `RM_LEA`，对象名和
大小都不在流里。于是 `int a[2]` 在偏移 0 处只"看到" 0 字节，帧被缩到 0。

## 3. 修法

S88 的收缩前面加一条前提：**只要指令流里出现任何 `RM_LEA`，就不收缩**，保留栈机
算好的 `local_size`。

```c
if (r2->op == RM_LEA) { lea = 1; break; }
...
if (!lea && hi < local_size) local_size = hi;
```

保守但正确：有 `RM_LEA` 的函数按原帧留，没有的函数仍然享受 S88 的收缩。语料
95 个单元里没有"值形态 + 取过帧地址"的函数（所以这个错才会活这么久），因此
**推荐管线的总数一个字节都没变**：7,172 条 / 285,395 字节。

## 4. 门禁说了什么

`make test-framelea`，7 项：

1. **复现件在值形态与推荐管线下都留帧**：`main` 里有 `SUB sp`/`ADD sp`，
   模拟器返回 3、状态 `returned`，不再是 0x2 取指错；
2. **经指针写、按数组名读回**（`fill(a, 4); return a[0] + a[1];`）返回 9；
3. **标量单元的收缩没有被一刀切掉**：`int t = n; t *= 3; return t + 1;`
   仍然正确返回 13；
4. **语料不变**：推荐管线总数仍钉在 7,172 / 285,395。
