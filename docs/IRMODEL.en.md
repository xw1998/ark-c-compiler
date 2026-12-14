# S162: reworking the IR model at the structural level — reaching 0.339 means replacing the stack-machine IR; only 240 gross (51 safe) is redeemable (not implemented)

**Conclusion**: Pushing the expansion rate from 0.418 (6,937 / 16,588) to 0.339 (5,625 / 16,588)
needs **1,312 instructions saved** — that is **92.9%** of the per-function paired gap against armcc
(**+1,413**). A class-by-class arithmetic diff accounts for all of the 1,413: **half (+709) is
address/constant re-materialisation**, the rest is temporaries pushed on the machine stack (+93),
mask logic (+179), register-to-register `MOV` (+117), surplus loads (+183) and surplus stores (+93).
The physical ceiling ("reorder freely and dedupe everything") sums to **1,636**, but after strict
legality (same block, destination never clobbered, no intervening possibly-aliasing store) only
**240 gross** survives — **≈190–210** after de-duplicating against S161's five items, and only
**51** of that does not depend on register allocation at all. This **cannot clear the 200 bar**;
no `src/` or `include/` change is made — only this document and its Chinese counterpart.

| Quantity | Value |
|---|---:|
| Current metric (Best 15 arms, 95 TUs, `-O2`) | 6,937 |
| IR ops (212 functions) | 16,588 |
| Current expansion rate | 6,937 / 16,588 = **0.418** |
| Target rate (= armcc 5,625) | 5,625 / 16,588 = **0.339** |
| Instructions to save | **1,312** (−18.9%), **92.9%** of the 1,413 paired gap |
| Sum of per-item oracle ceilings | **1,636** (1.25× the target) |
| Strictly legal redeemable | **240 gross** → ≈190–210 de-duplicated → **51** allocation-free |
| Residual after shipped switches | `pushpop` already takes 141→95 (−30); `gvn` −13 leaves all literal reloads; `ubfx` −22 |

## 1. What this dimension is

The previous six rounds all worked *after* the IR was frozen: text shapes (S157), constant pools
(S157), allocation model (S156), expression materialisation (S158), calling convention (S159),
cross-function IPO/LTO (S160), per-function code generation (S161).
This is the first round that goes back and changes **the IR itself**: arkcc's IR is a **stack
machine** (26 op classes: `PUSH_*`/`POP`/`DUP`/`LOAD_IDX`/`STORE_IDX`). A value has no name between
two statements, so it can only live on the machine stack or in a memory slot. The "expansion rate"
is the invoice for that shape: **0.418 Thumb instructions per IR op on average**.

| Dimension | Round | Result |
|---|---|---|
| Text / constant pools | S157 | part of 455, under 200 |
| Allocation model | S156 | ceiling 120 beyond linear scan |
| IR / expression materialisation (**census only**) | S158 | 0.418 pinned; strict foldable shapes 60 / loose 176 |
| Calling convention / ABI | S159 | redeemable 69 (net 40) |
| Cross-function IPO/LTO | S160 | whole-program best −6 |
| Per-function code generation | S161 | strictly removable 50 (42 removable) |
| **Rework the IR model (this round, S162)** | — | **1,312 requires replacing the stack IR; 51 safely redeemable** |

S158 answered "what does the IR look like and how many text shapes can still fold". This round
answers the other half: **if the stack IR really were replaced by a virtual-register expression tree
or SSA form, how much of the 1,312 comes back, what does it cost, and can it be delivered at all**.

## 2. Corpus and metric

- Corpus: the same 95 `.c` files under `examples/ark_test/{Core/Src, Drivers/STM32F4xx_HAL_Driver/Src}`
  used by S149–S161 (`corpus_units()` in `tests/run_chainfold_tests.py`).
- Build: `-target arm -O2 -mcpu Cortex-M4 -D STM32F401xE -D USE_HAL_DRIVER --reloc-data` plus the
  **Best 15 arms** (`-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat
  -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-logbranch -fopt-isel2
  -fopt-boolfold -fopt-split -fopt-arghint -fopt-widepool`), reproducing 6,937 (`errs 0`).
- Assembly: 95 arkcc outputs = 6,937 instructions / 212 functions; 95 armcc 5.06u7 build 960
  outputs = **5,157** instructions / 186 functions (`fromelf -c` disassembly).
  **186 pairs**: 6,570 vs 5,157 = **+1,413**. The difference in function count is 26 arkcc
  out-of-line functions, 367 instructions, all with real `BL` call sites (established in S161);
  only the paired set is ever compared.
- IR: `ARKCC_DUMP_IR=1` (on stderr) over 95 TUs → 212 functions, 16,588 ops.
- All measurement scripts live in `D:/AItools/tmp/s162/` (`census2.py` class census, `ldst.py`
  load/store shapes, `mech.py` strict redeemable, `oracle.py` ceilings, `fldcse.py` field-load CSE
  legality, `paired.py` paired metric, `mk_var.py` variant arms). **Not committed.**

## 3. Class-by-class arithmetic diff: the 1,413 splits cleanly

One classifier, run over both sides (mnemonic and operand shape only, no estimation), 186 pairs:

| Class | arkcc | armcc | Diff | Meaning |
|---|---:|---:|---:|---|
| `ldrlit` | 806 | 391 | **+415** | literal-pool loads (global addresses, large constants) |
| `pushpop` | 374 | 154 | **+220** | prologue/epilogue + machine-stack temporaries (latter 95 / 2) |
| `immmov` | 595 | 389 | **+206** | `MOV rd,#imm` |
| `logic` | 569 | 390 | **+179** | `AND/ORR/EOR/BIC` (mostly masks) |
| `movreg` | 335 | 218 | **+117** | `MOV rd,rs` |
| `load` | 835 | 720 | **+115** | struct-field loads |
| `immconst` | 88 | 0 | **+88** | `MOVW/MOVT` pairs (armcc uses the pool) |
| `store` | 604 | 532 | **+72** | struct-field stores |
| `spill_load` | 74 | 6 | **+68** | `LDR rd,[sp,#n]` |
| `it_nop` | 24 | 1 | +23 | |
| `spill_store` | 61 | 40 | +21 | |
| `cmp` | 497 | 479 | +18 | |
| `extend` | 54 | 46 | +8 | |
| `branch` | 1209 | 1203 | +6 | |
| `muldiv` | 17 | 16 | +1 | |
| `other` | 17 | 39 | −22 | |
| `shift` | 171 | 231 | −60 | **arkcc better** |
| `addsub` | 240 | 302 | −62 | **arkcc better** |
| **Total** | **6,570** | **5,157** | **+1,413** | |

Regrouped by *why it got bigger*:

| Bucket | arkcc | armcc | Diff | Share of 1,413 |
|---|---:|---:|---:|---:|
| **Address/constant materialisation** (`ldrlit`+`immmov`+`immconst`) | 1,489 | 780 | **+709** | **50.2%** |
| Machine-stack push/pop (`pushpop`) | 374 | 154 | +220 | 15.6% |
| Loads (`load`+`spill_load`) | 909 | 726 | +183 | 12.9% |
| Logic (`logic`) | 569 | 390 | +179 | 12.7% |
| Register-to-register `MOV` (`movreg`) | 335 | 218 | +117 | 8.3% |
| Stores (`store`+`spill_store`) | 665 | 572 | +93 | 6.6% |
| IT / the rest (`it_nop` +23, `shift`/`addsub`/`branch`/`cmp`/`extend`/`muldiv`/`other` −111) | — | — | −88 | −6.2% |

The first row is exactly what the round was looking for: **half the excess is re-assembling an
address or a constant at every use**. `PUSH_GLOBAL_ADDR` + `PUSH_INT` + `LOAD_IDX` is three IR ops;
in a register IR it is one operand field of one instruction.

## 4. Three shapes of the leak (all present in the Best-15 output)

### 4.1 Address constants reloaded: 846 loads, only 388 distinct symbols

Across all 212 functions of the 95 TUs arkcc emits 1,775 `LDR`s — **846 literal**, 841 field, 88 slot;
armcc's 186 functions emit 1,117 — **391** literal, 706 field, 14 slot (the 806/391 in §3 is the
186-pair subset only). **846 / 388 = 2.18 loads per symbol**: the same `.Llit` symbol
is fetched more than twice per function on average.

```
SystemCoreClockUpdate:              ; arkcc 106 insns (armcc 43)
    LDR r0, .Llit_4_0_0             ; 0x40023808 RCC base
    LDR r2, [r0, #0]
    AND r0, r2, #12
    ...
.L_SystemCoreClockUpdate_3:
    LDR r1, .Llit_4_0_4             ; 0x40023804 — 1st use in this function
    LDR r2, [r1, #0]
    ...
    LDR r2, .Llit_4_0_4             ; 2nd
    LDR r4, [r2, #0]
    ...
    LDR r2, .Llit_4_0_4             ; 3rd
    LDR r4, [r2, #0]
    ...
.L_SystemCoreClockUpdate_6:
    LDR r3, .Llit_4_0_4             ; 4th
```

Four loads of one address, because each `PUSH_INT(0x40023804)` materialises it independently;
armcc keeps it in one register across four basic blocks.

### 4.2 Expression temporaries on the machine stack: `PUSH {r0}` … `POP {r1}`

The stack machine has no notion of a second-operand register, so a call site through a function
pointer degrades into a move sequence:

```
; HAL_DMA_IRQHandler (arkcc 332 insns, armcc 171), this shape appears 4×
    MOV r0, r8
    PUSH {r0}                       ; keep argument 1
    MOV r1, #0
    LDR r5, [r8, #68]               ; fetch callback pointer
    PUSH {r5}
    POP {ip}                        ; only to move it into ip
    ORR ip, ip, #1
    POP {r0}
    BLX ip
```

Nine instructions for what a register IR does in five
(`LDR ip,[r8,#68]; ORR ip,ip,#1; MOV r0,r8; MOV r1,#0; BLX ip`).
Non-prologue single-register `PUSH/POP` across the corpus: **95**, of which
`HAL_DMA_IRQHandler` 52 and `HAL_DMAEx_MultiBufferStart_IT` 30.

### 4.3 Values do not survive: 450 duplicate field loads, 16 legal

The same `(base register, offset)` repeats inside one basic block **450 times**. Under strict
conditions (neither the base nor the destination register is written in between, and there is **no**
possibly-aliasing store in between):

| Verdict | Count |
|---|---:|
| Legal, CSE-able | **16** |
| Destination register already clobbered (value cannot be held) | **339** |
| A store in between (aliasing write — MMIO / pointer store) | **95** |

The 339 "cannot be held" cases are the defining consequence of a stack IR: **two or three scratch
registers rotate, and a loaded value does not survive one statement**. That is not a missing
peephole; in this IR there is no such thing as a value.

## 5. Oracle ceilings: sum every "reorder and dedupe freely" account

Each item is the physical in-function ceiling (register availability and aliasing ignored):

| Item | Now | Oracle | Saveable |
|---|---:|---:|---:|
| Literal loads (846 → one per symbol, 388) | 846 | 388 | **458** |
| Field loads (841 → one per (base,offset), 382) | 841 | 382 | **459** |
| Slot loads (88 → 36 distinct) | 88 | 36 | **52** |
| Machine-stack temporaries | 95 | 2 (armcc's level) | **93** |
| Register-to-register `MOV` (armcc 218) | 335 | 218 | **117** |
| `MOV rd,#imm` excess (armcc 389) | 595 | 389 | **206** |
| Logic (armcc 390) | 569 | 390 | **179** |
| Field stores (armcc 532) | 604 | 532 | **72** |
| **Total** | | | **1,636** |

**1,636 is 1.25× the target**: arithmetically enough, but only if *nearly every item lands
simultaneously* — including the 339 loads whose destination register is clobbered, and those are
clobbered precisely because the register model does not exist.

## 6. Strictly legal delivery: 240 gross, 51 safe

Adding legality (same basic block, destination not clobbered, no intervening store):

| Item | Gross | Strict condition | What delivery depends on |
|---|---:|---|---|
| Literal reload dedupe | **77** | same block + first destination register not written in between | that register staying live (= allocation) |
| Redundant extend after a narrow load | **31** | `LDRB/LDRH rd` immediately followed by `UXTB/UXTH rd` | **pure peephole, safe** |
| Machine-stack temporaries | **95** | single register, non-prologue | one free register (= allocation) |
| Slot store then reload | **17** | same slot, destination not written in between | the value staying live (= allocation) |
| Field-load CSE | **16** | same block, base and destination not written, no store in between | **safe (but only 16)** |
| `MOV` round trip (`MOV a,b` then `MOV b,a`) | **4** | adjacent | **pure peephole, safe** |
| **Gross** | **240** | | |
| De-duplicated against S161's strict 50 (12 slot reloads, 14 dead literal loads) | **≈190–210** | | |
| Allocation-free part | **51** (31 + 16 + 4) | | doable today |

In other words: **240 lands almost exactly on the 200 bar**, yet 79% of it (77 + 95 + 17 = 189)
needs "a free register holding that value" — which is the IR change itself, not a new pass.
What is genuinely independent of the IR shape, pure text level, is **51**.

## 7. Residual of the shipped switches (cross-check for "not missing, just nothing there")

Variant arms built on top of / with one arm removed from the Best 15 set (95 TUs, same counters):

| Variant | Total | Literal reloads | Machine-stack temporaries |
|---|---:|---:|---:|
| Best 15 (baseline) | 6,937 | 77 | 95 |
| minus `-fopt-pushpop` | 6,967 (+30) | 77 | **141** |
| Best 15 + `-fopt-gvn` | 6,924 (−13) | **77** | 95 |
| Best 15 + `-fopt-ubfx` (S161) | 6,915 (−22) | — | — |

Two readings matter:

- `-fopt-pushpop` already takes 141 → 95 (−30) and **cannot take the remaining 95** — it needs a
  free register.
- `-fopt-gvn` saves 13 instructions but **moves not one literal reload** (77 → 77), so those 77 are
  not in a shape GVN covers.

This is the same statement as S161's "ceiling 42 vs measured 36": **what can be done has been done**.

## 8. Why 0.339 is unreachable (three independent arguments)

1. **Arithmetically it needs 92.9%**: the target 1,312 is 92.9% of the 1,413 paired gap, while all
   oracle ceilings together are 1,636 (1.25× the target). For 0.339 to hold you must land
   *simultaneously* most of literal 458, field 459, slot 52, push/pop 93, `MOV` 117, constants 206,
   logic 179, stores 72 — there is no "half of it" state.
2. **Legality is 16 of 450**: of the field-load oracle of 459, only 16 are legal; 95 are blocked by
   an intervening store (real aliasing — HAL code writes through MMIO and pointers constantly) and
   339 by "the destination register does not survive one statement". The latter 339 are not an
   optimisation problem; they are the absence of values in the IR.
3. **Register contention is hard**: S158 already measured cross-block residency candidates at
   185 / 149 / 120 / 59 / 78 under five different metrics, all contending for the same r8–r11
   (four registers). The literal ceiling of 458 assumes whole-function residency, and four
   callee-saved registers cannot hold most of 388 symbols; even opening `is_irq` in rme coverage
   measured only −78.

**Getting the 1,312 requires replacing the stack IR with a virtual-register/SSA IR plus a global
allocator** — a rewrite, not a switch. And the rewrite re-prices the existing channels
(`pushpop` / `spill` / `remat` / `ldhoist` / `gvn`), because those −30 / −13 / −22 readings were
measured against the stack shape and would have to be re-measured on the new IR.

## 9. Reproduce

```sh
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export PY="D:/AItools/python/310/python.exe -X utf8"
cd D:/AItools/tmp/s162
env -u PYTHONHOME -u PYTHONPATH $PY census2.py     # class diff (sums to +1,413)
env -u PYTHONHOME -u PYTHONPATH $PY ldst.py        # LDR/STR shapes (literal 846 / 388 distinct)
env -u PYTHONHOME -u PYTHONPATH $PY mech.py        # strict redeemable (240 gross)
env -u PYTHONHOME -u PYTHONPATH $PY oracle.py      # ceilings (458/459/52)
env -u PYTHONHOME -u PYTHONPATH $PY fldcse.py      # field CSE legality (16/450)
env -u PYTHONHOME -u PYTHONPATH $PY paired.py      # paired metric (186 pairs)
env -u PYTHONHOME -u PYTHONPATH $PY mk_var.py nopushpop -fopt-pushpop   # variant 6,967
env -u PYTHONHOME -u PYTHONPATH $PY mk_add.py plusgvn -fopt-gvn         # variant 6,924
```

Assembly inputs are reused from `D:/AItools/tmp/s161/ir/*.s` (arkcc, 6,937) and
`D:/AItools/tmp/s159/asm_arm/*.s` (armcc, 5,157); rebuild with `D:/AItools/tmp/s161/mk.py`.

## 10. Decision and follow-up

- **Not implemented**: the safe subset of 51 (31 redundant extends + 16 field CSE + 4 `MOV` round
  trips) is below the 200 bar, so per the standing rule it does not enter the recommended pipeline
  and no code changes. The 31 redundant extends partly overlap S161's `-fopt-ubfx` (−22); the
  remaining nine do not matter.
- **The 0.339 account is settled**: it is not "optimise another 19%", it is "erase 92.9% of the gap
  to armcc", and the only path is a new IR plus global allocation — a rewrite with far more work and
  risk than the previous seven rounds.
- **If it is ever done**, the order is: (1) virtual registers in the IR (values have names and live
  ranges); (2) memory CSE and address-constant hoisting on that IR (the 458 + 116 account);
  (3) three-address instruction selection (the 95 push/pop and 179 mask instructions); (4) re-measure
  what `pushpop` / `spill` / `remat` / `ldhoist` / `gvn` still deliver on the new IR. Until then,
  1.233× is the real ceiling of this line.
