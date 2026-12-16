# S180：修复 `stm32f4xx_hal_dma.c` 在 COMBO 下 `-c` 的 CBZ 不可编码缺陷，并重测 95 TU 字节口径

**状态**：已修复、已加回归、已用 16 核并行重测 95 TU 字节口径与全量链接镜像。

## 1. 缺陷根因

`-fopt-cbz` 在融合 `CMP rX, #0` + `BEQ/BNE .L` 时要求 CBZ 目标区间至少有一条指令
（`ninstr >= 1`），但后续文本 pass 可以把该区间删空。最常见的是 `-fopt-brclean`：

```
    CBZ  r1, .L2
    B    .L3
.L2:
.L3:
```

brclean 删除 `B .L3`（其后紧邻 `.L3`）后，`CBZ r1, .L2` 的目标变成紧随其后的下一标签
（即下一条执行位置）。Thumb T1 的 CBZ 以 `Align(PC+4, 4)` 为基准，只能向前跳 0..62 字节，
指向下一条指令的偏移为 −2，无法编码。汇编器报：

```
arkcc: Error: CBZ/CBNZ target ".L_HAL_DMA_Init_2" is out of the 16-bit forward range (0..62 bytes, even)
arkcc: Error: assembler size pass disagrees with the emit pass (2444 bytes laid out, 2440 emitted)
```

`-S` 能成功，`-c` 失败；去掉 `-fopt-brclean` 可绕开。S179 记录该缺陷时 95 TU 的代码字节
主口径因此只能统计其余 94 个 TU。

## 2. 修复

在 `src/backend/arm/backend_arm.c` 新增最终文本清理 pass `ark_cbz_prune_function()`：

- 只在 `ARKCC_FEATURE_OPT_CBZ` 且 `g_config.enable_opt_cbz && !fn_user_asm` 时启用，
  保持 `OFF IS OFF` 与裁剪构建 `C3900U` 语义不变；不改汇编器对显式手写 CBZ 的拒绝行为。
- 放在最后（`-fopt-keep` 之后、`arm_skip_frame_opts:` 之前），此时所有可能删除指令的
  文本 pass（brclean、deadblk、coal2、keep 等）都已结束。
- 规则保守：CBZ/CBNZ 只有一个局部标签目标，向后扫描跳过空行、注释、标签串、透明/标记
  指令；目标标签是 fall-through 的第一条执行路径上的标签时，该分支无论跳不跳都落到同一
  位置，是无意义的 2 字节分支，删除之；遇到真实指令或数据指令即停止；IT 块内跳过。
- 同时把大条件编译守卫与 `#endif` 注释加上 `ARKCC_FEATURE_OPT_CBZ`，保证只开 cbz 的
  裁剪构建也能用到 `ld_*` 扫描助手。

修复后 `stm32f4xx_hal_dma.c` 在 COMBO 下 `-c` 成功，DMA 代码字节 **2,230 B**、指令 **922 条**
（修复前无法编码时 923 条）。4 字节 size/emit 差是报错跳过 CBZ 后 `.align 4` 级联 2 字节
的派生现象，CBZ 被正确删除后不再出现，未额外改汇编器。

### 回归测试

`tests/run_cbz_tests.py` 新增 `cbzreg` 夹具（空 `if` 体 + 后续语句，生成
`CBZ / B / .L0 / .L1` 形态），用 `-fopt-vstack -fopt-addr -fopt-cbz -fopt-brclean` 编译：
断言文本中 CBZ 数为 0、`-c` 返回 0、模拟器返回 2。该测试与原有 cbz 门禁一起通过。

## 3. 95 TU 字节口径重测（判据沿用 S179 §0 冻结口径，未改）

语料同一 95 TU、同一 `BASE + COMBO`（24 个 `-fopt-*`）。用 16 线程并行跑完 95 TU ×
`--size-weight=0..9`（共 950 次 `-S` + `-c`，0 个编译错误，约 58 s）。代码字节取 `-c` 的
ARKOBJ2 头 `code_len` 之和；armcc 95 对象 ELF `SHF_EXECINSTR` 合计 **13,920 B**。

| 权重 | 指令 | 代码字节（95 TU） | asm 文本字节（参考） | Δ代码字节 vs w5 | Δ指令 vs w5 | 代码字节增长单元 | 指令增长单元 |
|---|---:|---:|---:|---:|---:|---|---|
| 0 | 6,121 | 18,110 | 255,141 | −96 | −34 | `flash_ex` | 无 |
| 1 | 6,133 | 18,146 | 255,893 | −60 | −22 | `flash_ex` | 无 |
| 2 | 6,147 | 18,166 | 257,324 | −40 | −8 | `flash_ex` | `flash_ex` |
| 3 | 6,139 | 18,138 | 256,706 | −68 | −16 | `flash_ex` | `flash_ex` |
| 4 | 6,138 | 18,130 | 256,843 | −76 | −17 | 无 | 无 |
| 5（默认） | 6,155 | 18,206 | 258,157 | 0 | 0 | 0 | 0 |
| 6 | 6,158 | 18,222 | 258,431 | +16 | +3 | `ll_utils` | `ll_utils` |
| 7 | 6,169 | 18,270 | 260,011 | +64 | +14 | `flash_ex`, `ll_utils` | `flash_ex`, `ll_utils` |
| 8 | 6,177 | 18,278 | 260,354 | +72 | +22 | `hal_cortex`, `flash_ex`, `ll_utils` | 同左 |
| 9 | 6,184 | 18,302 | 261,122 | +96 | +29 | `hal_cortex`, `flash_ex`, `ll_utils` | 同左 |

DMA 在各权重下均为 922 条 / 2,230 B，无增长。

**门槛判定**（沿用 S179：相对 w5 净省 ≥200 B 且无单元增长、指令不增）：最大净省 w0 **−96 B**
< 200 B；w4 无增长但仅 −76 B / −17 条；w0–w3、w6–w9 均有单单元增长。**0..9 无档满足门槛
→ 不采纳，默认仍为 5。**

### 与 armcc 对照

- **代码字节**：arkc 95 TU w5 = **18,206 B** vs armcc 95 TU = **13,920 B**，
  **1.3078×**（多 4,286 B），未追上 armcc。
- **指令数**：arkc 95 TU w5 = **6,155 条** vs armcc 5,625 条，**1.0942×**（多 530 条），
  未追上 armcc。
- 最佳字节档 w0 = 18,110 B，仍大于 armcc 的 13,920 B。

## 4. 全量链接镜像（95 个 COMBO 对象）

DMA `-c` 修复后可集齐 95 个 COMBO 对象，不再需要 S179 的「DMA 去 brclean」退路：

- 95 个 COMBO 对象 + `stdlib/src/arm/aeabi.c` 对象 + `aeabi_divmod.s` 对象，
  `arkcc -link --reloc-data --reloc-text -mcpu Cortex-M4`：成功，镜像 **29,680 B**（旧退路口径
  29,780 B）；链接日志 `[link] note: 3 duplicate compiler-runtime symbols merged (first definition kept)`。
- 加 `--vector-table` 结果同为 **29,680 B**（语料无 `Reset_Handler`，向量表仍未触发）。
- 该镜像是「95 TU 全量入链 + 两个运行时对象」，不含启动文件/链接脚本，不与 armcc 13,920 B
  代码字节直接比较。

## 5. 全量测试与 pin 更新

修复后删除 1 条无意义 CBZ，使 23 个测试脚本的固定语料 pin 需要更新（不涉及用户 WIP 的
oracle 文件；`tests/br_oracle.py` 未改动，`run_brclean_tests.py` 在比较前追加了与编译器等价
的 CBZ 清理镜像规则，只对本轮修复后的最终文本生效）：

- `run_framelea_tests.py`、`run_addrkeep_tests.py`、`run_ubfx_tests.py`、`run_boolfold_tests.py`、
  `run_gvn_tests.py`、`run_gbase_tests.py`、`run_arghint_tests.py`、`run_widepool_tests.py`、
  `run_bittest_tests.py`、`run_logbranch_tests.py`、`run_orphanframe_tests.py`、
  `run_fullopt_tests.py`、`run_basekeep_tests.py`、`run_poolreload_tests.py`、
  `run_cmpbase_tests.py`、`run_brclean_tests.py`、`run_3addr_tests.py`、`run_coal2_tests.py`、
  `run_fullir_tests.py`、`run_immreuse_tests.py`、`run_keep_tests.py`、`run_mem2reg_tests.py`、
  `run_vregir_tests.py` 的 pin/逐单元表/SHA 按新测量更新；
- 所有更新只反映删除 1 条无意义 CBZ（1 条指令）以及由此引起的受影响单元计数、
  汇编文本字节与固定 SHA 变化；各 pass 的删减差值（如 logbranch 184、
  brclean 192→193、bittest 50/50 等）保持原义。

全量 `make OS=Windows_NT ... -j16 test` 并行执行结果见下方[§6](#6-全量测试结果)。

## 6. 全量测试结果

- 16 核并行全量：`make OS=Windows_NT TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp'
  TMPDIR='D:\AItools\tmp' PYTHON=/d/AItools/venv/arkcc/Scripts/python.exe -j16 test`。
  全量 116 个 `test-*` 目标全部启动执行。
- 首轮有 7 个脚本因固定语料 pin 仍指向修复前基线而失败：`test-keep`、`test-coal2`、
  `test-immreuse`、`test-3addr`、`test-vregir`、`test-fullir`、`test-mem2reg`；按实测更新
  pin/逐单元表后以 `-j7` 复跑，7 个全部通过（`MAKE_EXIT=0`）。`test-rmir` 单独复跑通过
  （`MAKE_EXIT=0`）；其余目标首轮即通过。
- 日志中的 `FAIL selftest a=...` 是 softfloat host 差分测试故意植入的反例自检（紧随
  `self check: comparator rejects a wrong answer (ok)`，整体
  `PASS: soft-float runtime matches the host on 7609386 checks`），不是测试失败。
- 受影响测试共 23 个脚本更新 pin/单元表/SHA，`run_brclean_tests.py` 增加 CBZ 清理镜像规则，
  `run_cbz_tests.py` 增加 `cbzreg` 回归；本轮重新验证的 17 个相关脚本与其余全量目标均通过。
