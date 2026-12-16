# S179：字节口径审计、`--size-weight` 扫描与链接后镜像大小

**状态**：判据已冻结并测完；本轮无源码改动（只做只读测量与文档）。**（S180 已修复 DMA 的 CBZ 不可编码缺陷并重测 95 TU；本文件的历史 94 TU 数字与冻结判据保持不变，后续结论见 `docs/S180CBZ.md`。）**

## 0. 冻结判据（测量前写死，测量后不改口径）

1. **语料与基线**：同一 95 TU（`examples/ark_test/Core/Src` + `STM32F4xx_HAL_Driver/Src`），
   `-target arm -O2 -mcpu Cortex-M4 -D STM32F401xE -D USE_HAL_DRIVER --reloc-data`，
   现行 `BASE` + 最佳组合 `COMBO`（S173 后 6,156 条那 24 个 `-fopt-*`）。基线必须复核为
   **6,156 条**；`--size-weight=5` 必须与不写该项的既有产物逐字节相同（OFF IS OFF / 默认不变）。
2. **字节口径（主口径）**：
   - arkc 代码字节 = 95 个 TU 各自 `-c` 产生的 `ARKOBJ2` 头 `code_len` 之和（不是 `.s` 文本长度）；
   - armcc 对照 = 同一 95 TU、同一头路径与宏的 `-O2` 对象（`D:/AItools/tmp/s159/work_arm/*.o`）
     中 ELF `SHF_EXECINSTR` 段 Size 之和，并核对与 `docs/COMPARISON.md` 记录的 13,920 B 是否一致；
   - `.s` UTF-8 文本字节（历史 257,636 口径）只作参考列，**不用于判定**。
3. **`--size-weight` 扫描**：权重 0..9 全扫，每档测：总指令数（`.s` 计数）、总代码字节
   （ARKOBJ2 `code_len` 之和）、总 asm 文本字节、逐单元指令/字节是否相对 w=5 增长。
   进入推荐配置的接纳门槛（任一档）：相对 w=5 总代码字节净省 **≥200 B**，且**无单单元代码字节
   增长、总指令数不增**；任一条件不满足即不采纳，默认权重仍为 5，不改编译器默认值。
4. **追平 armcc 的判定**：需同时满足代码字节 ≤ armcc 同口径字节、指令数 ≤ 5,625；任一不达
   即如实报告「未追上 armcc」。若最佳 `--size-weight` 仍远高于 armcc，则字节方向也如实写结论，
   不把「相对自己默认省了几千字节」混写成「超过 armcc」。
5. **链接后镜像大小**：把 95 个 TU 用同一 `COMBO` 编成 `-c` 对象，用 `arkcc -link --vector-table
   --reloc-text` 链接成一个 ARM 镜像，记录镜像文件字节数与链接日志；同时对照加
   `--split_sections` 的对象链接。若 95 TU 全量链接因未解析符号/多定义失败，则记录确切失败
   原因，并退到「可成功链接的最大闭包（从 `main`/向量表可达的对象）」测量，同时明确标注口径，
   不伪称全量链接。链接期死代码剔除若需新增链接器能力，不在本轮顺手改，只报告中否有必要。
6. **正确性与不变性**：本轮只读测量、无源码改动；不做全量 `make test`（无源码变化），但需核对
   6,156 基线、w=5 与基线一致、以及所有测量脚本只读、不修改仓库文件。
7. **边界**：所有结论只对这 95 TU 语料与上述旗标成立，不外推为一般性结论；不修改任何既有
   `docs/*` 的历史数字。

## 1. 待测项

1. 字节口径复核：arkc 95 TU 的 ARKOBJ2 `code_len` 之和 vs `.s` 文本字节 vs armcc 13,920 B。
2. `--size-weight=0..9` 扫描（最佳组合上）。
3. 95 TU 链接镜像大小与 `--split_sections` 对照。

## 2. 测量结果

### 2.1 基线与 w=5 不变性

- 95 TU 在同一 `BASE + COMBO` 下：不写 `--size-weight` 与写 `--size-weight=5` 的 95 个 `.s`
  **逐字节完全相同**（0 个文件有差异）；两者也与 S173 既有基线
  `D:/AItools/tmp/s174/base_combo/*.s` 逐字节相同（0 个文件有差异）。
- 基线指令数复核为 **6,156 条**；`.s` 原始 UTF-8 字节合计 **257,427 B**
  （历史记录的 257,636 B 相差 209 B，仅作参考列、不用于判定；差异来源未再追查，
  可能来自当时串/行尾统计方式，历史数字不改）。

### 2.2 真实代码字节口径与 `--size-weight=0..9`

`-c` 产出 `ARKOBJ2` 头 `code_len` 作为代码字节。`stm32f4xx_hal_dma.c` 在 `COMBO` 下 `-c`
失败（见 §2.3），下表为**其余 94 个 TU** 的合计（94 单元 w=5 指令 5,233 = 6,156 − DMA 的 923，
说明其余 94 单元与基线一致）：

| 权重 | 总指令（94 TU） | 总代码字节（94 TU） | asm 文本字节（94 TU，参考） | Δ代码字节 vs w5 | Δ指令 vs w5 | 代码字节增长单元 | 指令增长单元 |
|---|---:|---:|---:|---:|---:|---|---|
| 0 | 5,199 | 15,880 | 225,502 | −96 | −34 | 1 | 0 |
| 1 | 5,211 | 15,916 | 226,254 | −60 | −22 | 1 | 0 |
| 2 | 5,225 | 15,936 | 227,685 | −40 | −8 | 1 | 1 |
| 3 | 5,217 | 15,908 | 227,067 | −68 | −16 | 1 | 1 |
| 4 | 5,216 | 15,900 | 227,204 | −76 | −17 | 0 | 0 |
| 5（默认） | 5,233 | 15,976 | 228,518 | 0 | 0 | 0 | 0 |
| 6 | 5,236 | 15,992 | 228,792 | +16 | +3 | 1 | 1 |
| 7 | 5,247 | 16,040 | 230,372 | +64 | +14 | 2 | 2 |
| 8 | 5,255 | 16,048 | 230,715 | +72 | +22 | 3 | 3 |
| 9 | 5,262 | 16,072 | 231,483 | +96 | +29 | 3 | 3 |

逐单元增长明细（相对 w=5）：w0 只有 `stm32f4xx_hal_flash_ex.c` +4 B；w1 同单元 +12 B；
w2/w3 同单元 +8 B 且 +1 条指令；w4 无任何单元增长；w6 只有 `stm32f4xx_ll_utils.c` +16 B / +3 条；
w7 为 `flash_ex` +4 B、`ll_utils` +60 B；w8 为 `hal_cortex` +4 B、`flash_ex` +8 B、`ll_utils` +60 B；
w9 为 `hal_cortex` +4 B、`flash_ex` +8 B、`ll_utils` +84 B。

**门槛判定**：最大净省是 w0 的 **−96 B**（< 200 B 门槛）；w4 虽无单单元增长（−76 B、−17 条）
也不到 200 B；w0–w3 有单元增长，w6–w9 既增长又变多。**0..9 没有任何一档满足冻结门槛
→ 不采纳、默认权重仍为 5、不改编译器默认值。**

### 2.3 `stm32f4xx_hal_dma.c` 的 `-c` 失败（事实记录，本轮不改源码）

在 `BASE + COMBO` 下，`stm32f4xx_hal_dma.c` 的 `-S` 成功（产出 923 条指令的完整 `.s`），
但 `-c` 失败：

```
arkcc: Error: CBZ/CBNZ target ".L_HAL_DMA_Init_2" is out of the 16-bit forward range (0..62 bytes, even)
arkcc: Error: assembler size pass disagrees with the emit pass (2234 bytes laid out, 2230 emitted):
       some line is encoded at a different width than pass 1 counted
```

- 生成的 `.s` 第 21 行为 `CBZ r1, .L_HAL_DMA_Init_2`，第 22 行紧接 `.L_HAL_DMA_Init_2:`；
  Thumb CBZ 以 `Align(PC+4, 4)` 为基准只能向前跳 0..62 字节，目标就在下一条指令（PC+2）
  对应偏移 −2，属于不可编码形态；同时 size pass 与 emit pass 相差 4 字节。
- 单独去掉 `COMBO` 中任一旗标仍失败，只有去掉 `-fopt-brclean` 时 `-c` 成功（未继续深二分为
  多旗标交集）。
- 影响：95 TU 的 ARKOBJ2 真实代码字节主口径**缺该单元**，本轮只得 94 TU 合计；这也是一个
  汇编器/代码生成正确性缺陷，按冻结判据本轮不改源码、只如实记录，留待单独修复。
- `.s` 文本合计 257,427 B = 94 单元 228,518 B + DMA 的 28,909 B，自洽。

### 2.4 与 armcc 对照

- armcc 95 个对象 ELF `SHF_EXECINSTR` 段合计 **13,920 B**，与 `docs/COMPARISON.md` 记录一致；
  同一 94 TU 子集（去掉 `stm32f4xx_hal_dma.c`，其 armcc 对象为 1,718 B）为 **12,202 B**。
- arkc w=5 的 94 TU 代码字节 **15,976 B** vs armcc 同 94 TU **12,202 B** = **1.309×**
  （多 3,774 B）；即使拿 arkc 的 94 TU（不含 DMA）去对 armcc 的全部 95 TU（13,920 B），
  也仍多 2,056 B；最佳字节档 w0 的 94 TU（15,880 B）同样大于 armcc 全 95 TU。
- 指令口径：基线 95 TU 6,156 条 > armcc `-O2` 5,625 条（文档历史口径 5,619）。
- **结论：代码字节与指令数两个方向都未追上 armcc**（字节方向连「94 单元对 95 单元」也更大）。

### 2.5 链接后镜像大小

按判据顺序实测：

1. 95 个 TU 用同一 `COMBO` 编 `-c`：`stm32f4xx_hal_dma.c` 失败（§2.3），**无法集齐 95 个
   基线对象**，因此无法按原口径对 95 个基线对象全量链接。
2. 用 94 个 `COMBO` 对象执行 `arkcc -link --vector-table --reloc-text -o img`：失败 —
   `16 reference(s) to globals defined in another object need --reloc-data, which is off`。
3. 再加 `--reloc-data`：失败 — `unresolved symbol "__aeabi_lmul"`、`"__aeabi_uldivmod"`（各 2 处）；
   加入 `stdlib/src/arm/aeabi.c` 的 `-O2` 对象后仍缺 `__aeabi_uldivmod`（2 处），
   再加入 `stdlib/src/arm/aeabi_divmod.s` 的对象后才链接成功。
4. **可成功链接的最大闭包（按 §0.5 退路，明确标注为退路口径，非 95 TU 基线口径）**：
   94 个 `COMBO` 对象 + 1 个 `stm32f4xx_hal_dma.c` 对象（`COMBO` 去掉 `-fopt-brclean`，仅为绕开
   §2.3 的 `-c` 失败；该单元旗标与基线不同）+ `aeabi.o` + `aeabi_divmod.o`，链接参数
   `-link --reloc-data --reloc-text --vector-table`：成功，镜像文件 **29,780 B**。
   - `--vector-table` 加与不加得到相同大小（29,780 B）与相同开头字节：语料中没有
     `Reset_Handler` 符号（链接器仅在存在 `Reset_Handler` 时才写/校验向量表），也未用
     `--vector-table` 编译过对象，故该项在本语料上没有产生向量表。
   - `--split_sections` 对照：95 个对象（DMA 同样用去 `-fopt-brclean` 的退路）以
     `--split_sections` 编译（94 个 `COMBO` 成功、DMA 仍报同一 CBZ 错误），同样 + `aeabi.o`
     + `aeabi_divmod.o` 链接成功，镜像仍为 **29,780 B**，与不分子节相同。链接器未做
     section 级死代码剔除，故 `--split_sections` 对镜像大小无影响；若需要链接期死代码剔除，
     属于新增链接器能力，按 §0.5 本轮不实现、只如实报告。
   - 该 29,780 B 是「95 TU 全量入链 + 两个运行时对象」的退路口径镜像，不含启动文件/链接脚本，
     不能与 armcc 的 13,920 B 代码字节直接比较，也不冒充 95 TU 基线口径镜像。

### 2.6 正确性与不变性自查

- 测量脚本与临时产物全部在仓库外 `D:/AItools/tmp/s179/`，仓库内无源码改动、仅有本任务文档变更。
- 基线复核 6,156 条；w=5 与不写选项 95 个 `.s` 逐字节相同（并等于 S173 基线）。
- 无源码变化，按 §0.6 未跑全量 `make test`。
- 边界：以上结论只对这 95 TU 与 `BASE + COMBO` 旗标成立，不外推。

## 3. 结论

1. **字节口径未追上 armcc**：arkc 94 TU（w5）15,976 B vs armcc 同 94 TU 12,202 B（1.309×）；
   94 TU 也大于 armcc 全 95 TU 的 13,920 B；w0 最小 94 TU 15,880 B 仍大于 13,920 B。
   指令口径 6,156 > 5,625（历史 5,619）。
2. **`--size-weight` 0..9 全部不采纳**：相对 w5 最大净省仅 −96 B（<200 B），且除 w4/w5 外
   均有单单元字节增长；默认权重保持 5，不改默认值。
3. **链接后镜像**：95 个 `COMBO` 对象因 DMA `-c` 失败不可得；退路口径（94 COMBO + DMA 去
   `-fopt-brclean` + aeabi 运行时）镜像 29,780 B；`--split_sections` 不改变镜像大小；
   `--vector-table` 因语料无 `Reset_Handler` 未触发。
4. **新发现缺陷**：`stm32f4xx_hal_dma.c` 在 `COMBO` 下 `-c` 触发 CBZ 不可编码（目标为下一条
   指令）及 size/emit 4 字节不一致；只去掉 `-fopt-brclean` 可绕开。本轮不改源码，留单独修复。
