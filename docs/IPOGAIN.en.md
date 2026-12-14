# S160: the cross-function IPO/LTO side — a whole-program build saves at most 6 instructions, inlining actually costs +30 to +188; it cannot clear the 200 bar (not implemented)

**Conclusion**: on the 95-TU corpus, `--ipo` (same as `-flto`) saves **nothing**: turning inlining up
makes the text longer.

- **The capability is already there**: whole-program compilation (`--ipo`), cross-TU inlining
  (`ir.inline` is already whole-program scope), cross-TU constant propagation (`--const-global`),
  static function/object pruning, `--split_sections`, object IR payloads plus `-link --lto`, and
  partial linking `-r` are all implemented and gated (see [IPO_LTO.md](IPO_LTO.md),
  [OBJ_IR.md](OBJ_IR.md), [PARTIAL_LINK.md](PARTIAL_LINK.md)). This round adds no feature; it
  measures how much a whole-program build can save over the sum of 95 single TUs.
- **Six measured arms (same 95 TUs, same BASE+Best-15 switches, `-O2`)**:

  | Arm | Instructions | vs 6,937 |
  |---|---:|---:|
  | single TU per file (the standing metric) | 6,937 | — |
  | `--ipo --no_autoinline` (merge + static prune only) | **6,931** | **−6** |
  | `--ipo` (default inlining, IR ≤12) | 6,967 | +30 |
  | `--ipo --const-global` | 6,967 | +30 (byte-identical to the arm above) |
  | `--ipo --size-weight=0` (inline ≤28) | 7,125 | +188 |
  | `--ipo --size-weight=9` (inline ≤4) | 6,972 | +35 |

  The best arm is "merge, don't inline" at **−6**; as soon as inlining runs, every threshold is a net loss.
- **Why inlining must lose on this corpus**: a Thumb call is **one `BL`**, while the smallest cross-TU
  callee still has 3 instructions (`HAL_GetTick`). Copying that 3-instruction body to 68 call sites
  costs 204 instructions to remove 68 `BL`s: net **+136**. The 98 cross-TU call edges point at only
  **16** callees, and 68 of the 98 edges (69%) are `HAL_GetTick` (§4). The only profitable case is a
  **single-site** callee's prologue/epilogue: across the 9 single-site callees the
  `PUSH/POP/SUB sp/ADD sp` instructions sum to **24** (§5) — that is this dimension's theoretical
  ceiling, an order of magnitude below 200.
- **Cross-TU constant propagation = 0**: the only file-scope `const` objects in the corpus are
  `AHBPrescTable[16]` and `APBPrescTable[8]`, both **arrays**, which `--const-global`'s criteria
  (scalar, `type_size==4`, non-array) never accept; `--ipo --const-global` is byte-identical to `--ipo`.
- **Dead-function elimination: `--ipo` prunes `static` only** (by design, §3.3). Inlining freed
  **16 statics / 95 instructions**, but inlining grew the callers by 131, so the pair still nets +30.
  A whole-program reachability scan finds **179 functions / 5,679 instructions (82%) unreachable**
  from `main` and the `*_Handler`s — **but that cannot be counted as a gain**, for the reasons in §6:
  both compilers' "per-TU text" metric includes them, a real firmware link removes them for both
  sides alike, and pruning external symbols inside the compiler is unsound.
- Therefore it **cannot clear the 200 bar**; the `--ipo` road is closed, not implemented, no code change,
  only this document and `.en.md`.

## 1. What this dimension is, and where the existing parts live

"The cross-function IPO/LTO side" means optimizing beyond one `.c` file: putting several TUs into one
program view and doing **cross-TU inlining**, **cross-TU constant propagation**, **dead function/object
elimination**, and the follow-on effects (folds that only become visible after inlining, data that only
becomes dead after pruning).

None of this is a to-do item in this project; it is **delivered functionality**:

| Capability | Switch / entry | Document |
|---|---|---|
| Whole-program compile (many `.c` → one image) | `--ipo` / `-flto` | [IPO_LTO.md](IPO_LTO.md) |
| Cross-TU inlining | automatic with `--ipo` (`ir.inline` is whole-program) | §4 there |
| Cross-TU constant propagation | `--const-global` (from `-O1`) | §8 there |
| Static function/object pruning | automatic with `--ipo` | §3.3 there |
| Object IR payload + link-time recompile | `-c --obj-ir`, `-link --lto` | [OBJ_IR.md](OBJ_IR.md) |
| Partial linking | `-r` | [PARTIAL_LINK.md](PARTIAL_LINK.md) |
| One section per function (lets an external linker drop dead code) | `--split_sections` | [MANUAL.md](MANUAL.md) |

So the only question this round is: **how many instructions can a whole-program build still measure on
this 95-TU corpus**.

## 2. Corpus and metric

- Corpus: the 95 `.c` files under `examples/ark_test/{Core/Src, Drivers/STM32F4xx_HAL_Driver/Src}`, the
  same set as S149–S159 (`corpus_units()` in `tests/run_chainfold_tests.py`).
- Switches: `BASE` (33 `-fopt-*`) + the Best-15 arm (`-fopt-bot2 -fopt-chainfold -fopt-pushpop
  -fopt-addrfold -fopt-remat -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch
  -fopt-isel2 -fopt-boolfold -fopt-split -fopt-arghint -fopt-widepool`), `-target arm -O2 -mcpu
  Cortex-M4`, `-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`, 6 include directories.
- **Single-TU baseline: 6,937 instructions** (the number S158/S159 used all along); armcc `-O2` on the
  same corpus: **5,625**.
- **Memory for a whole-program build**: the host default pool is 256 MB and holding 95 TUs of IR at
  once aborts with `FATAL: memory pool exhausted`. For this measurement a separate
  `-DARK_POOL_SIZE=1GB` binary was built (a measurement-only artifact under `D:/AItools/tmp/s160/`;
  **the repository default is unchanged**).
- **No matching arm on the armcc side**: ARM Compiler 5.06 update 7 has no `--lto` (absent from
  `--help`), so cross-TU inlining does not exist there at all. This dimension is not "we lack what it
  has"; it is "we have what it cannot do".

## 3. The six arms

```
single TU per file (standing)             6,937
--ipo --no_autoinline                     6,931   -6
--ipo                                     6,967   +30
--ipo --const-global                      6,967   +30   (byte-identical to the row above)
--ipo --size-weight=0                     7,125   +188
--ipo --size-weight=9 --const-global      6,972   +35
```

- **Merging alone is −6**: `--ipo` resolves two weak same-name definitions (`HAL_MspInit` and
  `HAL_RCC_DeInit` each defined in two TUs) into one, and re-lays-out 57 renamed statics; net 6
  instructions saved, 0.09%.
- **Inlining cuts `BL`s from 220 to 114** (default), 99 (≤28) and 138 (≤4), yet the totals are +30,
  +188 and +35: the saved call overhead does not pay for the copied bodies.
- **`--const-global` is exactly 0**: `diff ipo_plain.s ipo_cg.s` is empty.

## 4. The shape of cross-TU calls — why inlining must lose

Measured from the 95 single-TU asm files (a `BL` whose target lives in another TU):

| Callee | Body (asm insns) | Call sites |
|---|---:|---:|
| `HAL_GetTick` | 3 | **68** |
| `FLASH_WaitForLastOperation` | 37 | 9 |
| `HAL_GPIO_WritePin` | 6 | 3 |
| `HAL_GPIO_Init` | 232 | 3 |
| `HAL_Delay` | 15 | 2 |
| `FLASH_FlushCaches` | 35 | 2 |
| `HAL_InitTick` | 28 | 2 |
| `HAL_Init` | 17 | 1 |
| `MX_GPIO_Init` | 45 | 1 |
| `HAL_RCC_OscConfig` | 450 | 1 |
| `HAL_RCC_ClockConfig` | 155 | 1 |
| `HAL_NVIC_SetPriorityGrouping` | 3 | 1 |
| `HAL_SYSTICK_Config` | 5 | 1 |
| `HAL_NVIC_SetPriority` | 12 | 1 |
| `FLASH_Erase_Sector` | 35 | 1 |
| `HAL_IncTick` | 8 | 1 |
| **total** | | **98** |

- The 98 cross-TU edges (plus 70 intra-TU edges and 14 edges to library/undefined symbols) point at
  only **16** callees: **6 call sites per callee on average**, the worst possible shape for duplication.
- **Arithmetic**: a Thumb call is one `BL` (arguments are already in `r0-r3`, the result in `r0` — no
  extra moves). Inlining a callee of `n` instructions into `k` sites changes the static count by about
  `(n−1)·k`. So `HAL_GetTick` (`n=3`) into 68 sites = **+136**; inlining all 16 callees ≈ **+1,294**
  (see below), consistent in direction with the measured +188 at `--size-weight=0` (only some of them
  inlined).
- The only profitable case is `k=1`: the body moves once and its prologue/epilogue disappears.

## 5. Single-site callees: the theoretical ceiling of this dimension

For the 9 `k=1` callees, count their prologue (`PUSH`/`SUB sp`/`MOV …,sp`) and epilogue
(`POP`/`ADD sp`/`BX lr`/`LDM`):

| Callee | Body | Prologue | Epilogue |
|---|---:|---:|---:|
| `FLASH_Erase_Sector` | 35 | 1 | 1 |
| `HAL_IncTick` | 8 | 0 | 1 |
| `HAL_Init` | 17 | 1 | 1 |
| `HAL_NVIC_SetPriority` | 12 | 1 | 1 |
| `HAL_NVIC_SetPriorityGrouping` | 3 | 1 | 1 |
| `HAL_RCC_ClockConfig` | 155 | 1 | 1 |
| `HAL_RCC_OscConfig` | 450 | 2 | 2 |
| `HAL_SYSTICK_Config` | 5 | 2 | 2 |
| `MX_GPIO_Init` | 45 | 3 | 2 |
| **total** | | 12 | 12 |

**Ceiling = 24 instructions** (all 24 prologue/epilogue instructions removed, and the caller never has
to save one more register because of the inlining — already optimistic). Add "every multi-site callee
loses", and this dimension's ceiling is **a few dozen**, an order of magnitude below 200.

## 6. Dead-function elimination: the number is big, but it cannot be counted

`--ipo`'s pruning removes **`static` only** ([IPO_LTO.md](IPO_LTO.md) §3.3), because an externally
linked symbol may be referenced from an `.o`/assembly/third-party library outside the corpus, and the
compiler has no such view. On this corpus:

- Inlining freed **16 statics / 95 instructions** — but only *because* their bodies were copied into
  callers, which grew those callers by 131; the pair is still a net increase.
- A whole-program reachability scan (roots = `main` + every `*_Handler` + `SystemInit`; edges = static
  `BL`s; the corpus contains no `.word` tables taking function addresses) finds **179 functions /
  5,679 instructions (82%) unreachable** (from the 31 reachable functions / 1,255 instructions). Most
  are whole unused HAL modules (`HAL_DMAEx_MultiBufferStart_IT` 1,175, `HAL_DMA_PollForTransfer` 164,
  `HAL_GPIO_DeInit` 154, `HAL_RCCEx_PeriphCLKConfig` 153, …).

**Why those 5,679 do not count** (all three reasons matter):

1. **Wrong metric**: armcc's 5,625 is also a per-TU text sum and includes the same dead functions;
   subtracting 5,679 from 6,937 and comparing the result to 5,625 would be comparing a pruned image to
   unpruned per-TU text — a fake green.
2. **It is the linker's job, not the compiler's**: in a real firmware those functions are removed by
   the linker's `--remove` / `--gc-sections`; `--split_sections` already hands it one section per
   function. arkcc and armcc use that same path, so it is not a compiler gap.
3. **It is unsound**: to delete an external function the compiler must prove nobody outside the corpus
   references it; `--ipo` cannot obtain that proof.

So this section is a factual note on how much dead code the corpus contains; it enters no gain
conclusion.

## 7. Why it cannot clear the 200 bar

Reaching 5,625 means cutting **1,312 (18.9%)**. The evidence on this dimension:

1. **The best arm is −6** (merge, no inlining), i.e. 0.46% of 1,312.
2. **Inlining is a net increase here**: +30 (default) / +188 (≤28) / +35 (≤4); saving 106 `BL`s does
   not pay for it. The mechanism is arithmetic: call overhead is one `BL`, the smallest callee is 3
   instructions, and 68 of the call sites are `HAL_GetTick`.
3. **The theoretical ceiling is 24** (prologues/epilogues of the 9 single-site callees), optimistically
   estimated.
4. **Cross-TU constant propagation is 0**: every `const` in the corpus is an array, which the criteria
   reject.
5. **The 5,679 dead instructions cannot be counted** (§6): they are neither the compiler's nor a
   like-for-like metric.

Conclusion: **the cross-function IPO/LTO side cannot clear the 200 bar; `--ipo` is complete (including
object-level LTO and partial linking) and the best measured result on this corpus is −6. Not
implemented, no code change.**

## 8. Reproduce

```bash
# measurement-only 1GB-pool compiler (repository default 256 MB untouched)
gcc -Wall -O2 -std=c99 -Iinclude -DARK_POOL_SIZE="(1024ULL*1024*1024)" \
    src/*.c src/backend/*/*.c src/backend/registry.c \
    port/host/*.c -o D:/AItools/tmp/s160/arkcc_bigpool.exe

# six arms (BASE+Best15, COMMON and the 6 include dirs are baked into the script)
python D:/AItools/tmp/s160/ipoarms.py plain noinline cg sw0 sw0cg sw9cg
python D:/AItools/tmp/s160/count.py D:/AItools/tmp/s160/ipo_*.s

# cross-TU call shape / dead functions / reachability
python D:/AItools/tmp/s160/graph2.py     # 98 cross-TU edges, 16 callees, sizes
python D:/AItools/tmp/s160/reach.py      # 31 reachable / 179 unreachable / 5,679 insns
```

- `--ipo` requires `-o`; `-c`/`-E`/`-g`/`-link` and `.s`/`.o` inputs are refused by name (§5 there).
- The four `--size-weight=N` thresholds are in [SIZEWEIGHT.md](SIZEWEIGHT.md): 0 → inline ≤28 IR,
  5 → ≤12, 9 → ≤4.
- `--const-global` requires `-O1` and is off by default; cropped builds use
  `ARKCC_FEATURE_CONST_GLOBAL=0` ([IPO_LTO.md](IPO_LTO.md) §8).
- armcc: `D:/MDK/core/ARM/ARMCC/bin/armcc.exe --cpu Cortex-M4 --c99 -O2 -c` + `fromelf -c`; set
  `TMP=TEMP=TMPDIR=D:/AItools/tmp`; `--vsn` = ARM Compiler 5.06 update 7 (build 960), and `--help`
  has no `--lto`.

## 9. Decision and follow-up

- **Decision**: S160 does not implement, does not change code. `--ipo`/`-flto`/`--const-global` stay as
  they are (off by default, croppable).
- **Meaning for follow-up**: single-instruction level (S149–S157), IR/expression materialisation
  (S158), calling-convention/ABI (S159) and cross-function IPO/LTO (S160) are all measured below 200.
  **The text layer, the ABI layer and the whole-program layer are closed.** The only thing left is
  "each function still generates too much code" — S158's 0.418 asm instructions per IR operation — or
  accepting 6,937 / 5,625 = **1.233×**.
