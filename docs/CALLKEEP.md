# `-fopt-callkeep`：让跨调用的值住进 r0–r3（S147，实测为负，已撤回）

> 状态：**实测为负，代码已还原**，不留开关、不进推荐管线。
> 两轮实测都是 **+3 条**（`-fopt-arghint` 7,141 → 7,144，`-fopt-arghint -fopt-widepool`
> 7,106 → 7,109），远低于 200 条的落地门槛。按 S138/S141–S146 的同一口径如实记录。

## 1. 想解决的是什么

值形态（RMIR）的分配器有一条 S113 起就写死的规则（`rme_pick_reg` 的 `cross` 分支）：

```
跨调用的值（live range 跨过 RM_CALL）只能住 callee-saved   pool[j] > 3
```

理由是 r0–r3 是 caller-saved：一个跨调用的值住在 r0，每次调用都要在调用前存、调用后取，
一对 `STR`/`LDR`。所以池里的 r0/r1（S145 的 r2/r3）一直是**非跨调用值**的便宜座位。

S147 想验证的是反面：如果 callee-saved 用光了，**让跨调用值落到 r0–r3 上、由发射器在调用点
存/取**，会不会比把它溢出到栈上划算？按这个设想，每个这样的值占一个 frame word（`kslot`，
排在溢出区之后），每次跨过调用付 2 条指令。

## 2. 改了什么（已还原）

| 位置 | 改动 |
| --- | --- |
| `RmeFn` | 新增 `int *xc; int *kslot; int nkeep; int keep;` |
| `rme_pick_reg` | 新增 `kallow` 参数；`cross` 分支、`nspill>0` 触发的兜底分支都放行 r0–r3 |
| `rme_alloc` | `cross` 从本地算出改成复用 `F->xc`；三处 `rme_pick_reg` 调用带 `kallow`；victim 守卫加 `!kallow` |
| `ark_rmemit_function` | 一次 RM_CALL 扫描填 `F.xc`；`kslot` 分配与 `F.frame` 计入 |
| RM_CALL 分支 | 调用前 `STR` 每个跨调用值、取回后 `LDR` |
| `config.h` / `arkcc_config.h` / `config.c` / `main.c` | `-fopt-callkeep`，默认关，裁掉时 `C3900U` 拒绝 |

## 3. 两轮实测（95 TU、`-O2`、推荐管线 12 旗标）

### 3.1 第一轮：+228，被参数提示放大成灾难

| arm | insns | bytes |
| --- | ---: | ---: |
| off | 7,172 | 285,395 |
| `-fopt-callkeep` | 7,172 | 285,395 |
| `-fopt-arghint` | 7,141 | 284,583 |
| **`arghint + callkeep`** | **7,400** | 290,441 |
| `-fopt-widepool` | 7,169 | 284,053 |
| `widepool + callkeep` | 7,169 | 284,053 |
| `arghint + widepool` | 7,106 | 282,626 |
| **`arghint + widepool + callkeep`** | **7,383** | 289,067 |

`ah+ck` 的 13 个单元全部变长：`hal_rcc.c` +95、`hal_dma` +35、`hal_flash_ex`/`hal_rcc_ex` 各 +31、
`ll_utils` +26、`hal_flash` +12…… 根因是 `-fopt-arghint` 把**入参**提示到 r0–r3，而 `kallow`
让**跨调用的入参也接受该提示**——本该一落地就搬进 callee-saved 的跨调用参数留在 r0，
每个调用点多出一对 `STR`/`LDR`。提示与 `cross` 规则在这里是同一个决策的两面。

### 3.2 第二轮：把提示从 kallow 里摘出去，回到 +3

修了两处：① 提示分支不再接受 `kallow`（跨调用值不接 r0–r3 的提示）；② 放开 victim 守卫，
`kallow` 下允许把非跨调用值从 r0/r1 上挤掉。

| arm | insns | bytes | vs 父 |
| --- | ---: | ---: | ---: |
| off | 7,172 | 285,395 | — |
| `callkeep` | 7,175 | 285,454 | **+3** |
| `arghint` | 7,141 | 284,583 | — |
| `arghint + callkeep` | 7,144 | 284,642 | **+3** |
| `widepool` | 7,169 | 284,053 | — |
| `widepool + callkeep` | 7,172 | 284,112 | **+3** |
| `arghint + widepool` | 7,106 | 282,626 | — |
| `arghint + widepool + callkeep` | 7,109 | 282,685 | **+3** |

四组配对**一律 +3**，且来源只有一个单元：`stm32f4xx_hal_rcc.c` 988 → 991。

## 4. 为什么必然是 +3 而不是 −N

`kallow` 只在一种时刻生效：**r4–r11 全部被占用**，跨调用值才会被放进 r0–r3。整份语料里
满足这个条件的函数只有一个（`hal_rcc.c` 里那个），而在它身上，凭空多出的一对 `STR`/`LDR`
并没有换回任何东西——那个函数本来就不溢出，跨调用值住 r4–r11 是 0 代价，搬到 r0 反而贵。

这不是实现没做到位，而是这条路的算术本身不允许收益：

- 跨调用值住 **callee-saved**：每次调用 **0** 条（prologue 一次 `PUSH` 摊薄到整个函数）。
- 跨调用值住 **r0–r3**：每次调用 **≥2** 条（`STR` + `LDR`）。
- 所以只有「本来会被溢出」的跨调用值才有账可算：溢出是**每次使用**一对 `LDR`/`STR`，
  而 r0–r3 是**每次调用**一对。当且仅当「调用次数 < 使用次数」时才可能赚。

语料里同时活跃 9 个以上跨调用值的函数不存在（S145 记的 `HAL_DMAEx_MultiBufferStart_IT`
溢的是 70 个值，但其中绝大多数不跨调用），所以这个「当且仅当」一次也没触发。

## 5. 结论

- 「给跨调用值换住所」这条路在本语料**不划算**，且原因不是实现缺陷，是寄存器数量的算术：
  8 个 callee-saved 够用，换到 caller-saved 只增加指令。
- 与 S146 合起来看，r0–r3 的定位清楚了：**它们是"非跨调用值"的便宜座位，也是发射器的
  临时寄存器，但不是跨调用值的家**。S143/S145/S146/S147 四次尝试从不同角度撞到同一堵墙。
- 真正的额度和之前判断一致，仍在**发射器不拥有局部变量**：跨调用值的数量本身才是要压的东西
  （mem2reg / 重物化 / 区间切分），而不是给它们找新座位——那是 alpha-5 的分配器重写。

读数全部如上；代码已 `git checkout` 还原，`arkcc.exe` 用还原后的源码重建，全量 `make test` 通过。
