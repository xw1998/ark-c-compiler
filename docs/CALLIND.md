# S151：`-fopt-callind` —— 值形态发射器支持间接调用（`BLX r12`）：实现齐全、语料收益 0，按门槛撤回

**结论**：值形态 RM 发射器原先把 `RM_CALL` 且 `name[0]=='?'`（间接调用）整体拒绝
（`rme_no("call_indirect")`），含函数指针调用的函数只能回退 stack machine。S151 把这
条路打通并实测：功能正确、straight-line 与 1–4 实参间接调用都显著变短，**但 95 TU 语料
里没有任何间接调用函数，收益为 0**。按「低于 200 条门槛的收益不进管线推荐、如实记录并
撤回代码」的既定规则，撤回实现，只留本文记录。

## 1. 收益

六臂量测（95 TU，`-O2`，见 `docs/SPLIT.md` §3 同款基线）：

| 臂 | 指令 |
|---|---|
| 基线（BEST 12 开关） | 7,172 |
| +`-fopt-split -fopt-arghint -fopt-widepool` | 6,937 |
| +上一行 +`-fopt-callind` | **6,937** |

增量 = **0**。原因直接：`-fopt-callind` 只对含 `?indirect` 调用的函数生效，而语料里
一个都没有（`ARKCC_RMEMIT_STATS` 的 `why=call_indirect` 计数为 0）。所以差别只可能来自
专门写间接调用的夹具，不来自这 95 个真实单元。

## 2. 实现要点（如需复活，照此重做）

改动分布在 5 个文件（已撤回，完整补丁见临时目录 `s151_callind_reverted.diff`）：

1. **开关**：`-fopt-callind`，默认关、可裁剪（`-DARKCC_FEATURE_OPT_CALLIND=0` 时按名
   拒绝 `C3900U`），沿用 `-fopt-split` 的接线方式（`config.h` / `arkcc_config.h` /
   `config.c` / `main.c`）。
2. **`rme_eligible`**：`RM_CALL` 的 `name[0]=='?'` 从一律拒绝改为受开关控制；间接调用
   的实参上限放宽到 5（多一个 callee 在 `args[0]`）。
3. **void 栈口径对齐**：`src/irgen.c` 的 `irgen_discard_result()` 对**间接** void 调用
   仍发 `IR_POP`（stack machine 一律 push r0），而 RM 构建侧原先只按 bit33 判断是否
   push，间接 void 调用后 POP 下溢、整函数被拒。改为「间接调用无条件 push 一个死值」——
   死值不分配寄存器，零成本。
4. **callee 落 r12**：callee 是 `args[0]`，最终要进 r12（池永不含 r12）。若 callee 恰好
   在 r0–r3（会被实参搬移覆盖），先 `MOV r12, rX` 并让并行拷贝用 **lr** 破环（lr 在非叶
   函数 prologue 已保存）；否则实参搬完再 `MOV r12, rX`。随后 `ORR r12, r12, #1`
   （Thumb bit，输出 `.thumb`）→ `BLX r12`。直接调用仍走 `BL name`。
5. **`rme_parcopy`**：抽出带 `tmp` 参数的 `rme_parcopy_t`，破环寄存器由调用方给（r12 被
   callee 占用时改用 lr），原 `rme_parcopy` 保留为 `..._t(...,12)` 的包装。

夹具验证（`unicorn`，`-fopt-bot2` 全套 + split/arghint/wide + callind）：void/swap/three/
four 全部答对且大幅变短（如 138→79、88→51、107→59、87→61 条）；5 实参被拒回退（符合
预期）；循环内间接调用一度错码，根因见下。

## 3. 顺带修掉的 S149 健全性缺陷（**保留**）

调试「循环内间接调用错码」时定位到：`-fopt-split` 的 `bmask` 漏记「活跃穿透块」，导致
分配器把循环承载的 callee 地址寄存器分给了边拷贝（`MOV r4, r5` 覆盖 callee）。这不是
callind 的问题，而是 S149 的独立健全性缺陷，**用纯 split 即可错编**（`tests/run_split_tests.py`
新增的 `sp_carry` 夹具：循环外取数组指针、循环内 `q[i]`）。修正是 10 行
`RME_BSET(F->bmask + b*W, j)`，已保留、已进 split 门禁。细节与数字见
`docs/SPLIT.md` §6。这一修正把 split 真实收益从 6,927（−245）校正为 6,937（−235）。

## 4. 结论与后续

- `-fopt-callind` 代码**已撤回**（0 收益 < 200 门槛）。
- 真正需要它的是**含函数表/回调/状态机**的代码，STM32 HAL 这批单元几乎不用函数指针。
  若要复活，建议先补一个含函数指针的语料子集（例如事件回调、命令分派表），再按同一
  六臂口径重测，届时 `sp_*` 式夹具外还要有真实函数指针调用。
- 与 S149 修正无关的「间接调用 + 并行拷贝破环」思路本身是对的，补丁保留在临时目录。
