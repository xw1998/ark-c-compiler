# S158: the whole IR/expression materialisation model — only ~60 strictly foldable shapes left in the text (176 loose); the cross-block residency levers contend for the same callee-saved set; does not clear the 200 bar (not implemented)

**Conclusion**: the "IR/expression materialisation model" is not a switch but one question: **how many
ARM instructions each IR operation expands into**. This round pins that line down from both ends:

- **IR side**: 95 TUs, 212 functions, **16,588 IR operations** collapsing into **6,937** assembly
  instructions (0.418 asm per IR op, i.e. ~2.4 IR ops fused into one). Removing pure bookkeeping
  `LABEL` (1,719) and `FUNC_BEGIN`/`FUNC_END` (212 each) leaves **14,445** executable IR ops, 0.480 asm
  per op. Reaching armcc's 5,625 needs the expansion rate pressed a further **19.0%** (0.418 → 0.339) —
  not a peephole-sized quantity (§2).
- **Text side**: census of "single materialisation, then foldable" shapes on the final 6,937: **the
  strict metric (defined and used once in the whole block) leaves only ~60**: address folding 11,
  in-block load CSE 38, shift folded into operand 2, ITE folded to a branch 9. **The loose metric
  (consumed within the next one or two instructions) gives 176**: address 46, load CSE 38, shift 28,
  ITE 36, slot reload 28 (§3).
- The address cell's drop from 46 loose to 11 strict is itself the finding: an address value is shared
  by ~4 memory accesses on average, so address materialisation **is already efficient**, not waste
  (§3.1). Load CSE 38 is the only cell stable at 38 under both metrics, but it is "same base+offset
  loaded twice", which armcc also does (§5).
- The cross-block residency / register-allocation levers (constant residency 185/149, `MOV`
  coalescing ceiling 200 net 120, frame spill 59, rme coverage 78) **cannot be added to these 60**:
  they all contend for the same r8-r11 set, and `-fopt-regalloc` already occupies the r8-r11 hot slots
  (§4).
- Hence even the optimistic total on this dimension cannot reach 200: strict 60 < 200, loose 176 < 200,
  and 88 of the loose total (address 35 + shift 26 = the loose-minus-strict gap) are precisely evidence
  of "value shared by several uses", not recoverable waste. **It cannot clear the 200 bar**, so by the
  standing rule we **do not implement, do not change code**, and only keep this document and `.en.md` (§7).

## 1. What this dimension is, and why it is not a switch

S149 through S157 measured single-instruction-level gaps: split (−235, implemented), edge copies (199),
`MOV` coalescing (200, net 120), frame/spill (59), rme coverage (78), constant pool (185/149). Every one
of them sits below 200.

"Whole IR/expression materialisation model" points at a different layer: **for the same C expression,
arkcc materialises a fresh value at every IR operation (one `MOV`/`LDR`/`ADD`), and never merges those
materialisation points across operations.** `docs/EXPR_MODEL.md` §104 already split that gap by
instruction class:

| Class | arkcc | armcc | Delta |
|---|---:|---:|---:|
| mov (MOV/MOVS/MOVW/MOVT/MVN) | 1,610 | 603 | **+1,007** |
| mem (LDR/STR with non-sp base) | 2,250 | 1,643 | **+607** |
| frame (PUSH/POP/sp-based LDR/STR) | 745 | 202 | **+543** |
| logic / cmp / addsub / mul | 1,671 | 1,407 | +264 |
| branch / misc | 1,572 | 1,770 | −198 |
| **Total** | **7,848** | **5,625** | **+2,223** |

The gap is not "more control flow" (branch/misc we emit fewer of) but **value shuffling**:
`mov+mem+frame = 4,605` against armcc's 2,448. §104.2 then measured the five non-overlapping local text
rewrites: **145** on the best arm (= 6.5% of 2,223), concluding "the text layer really is squeezed dry;
what is left is how many instructions each IR operation expands into, which lives inside the emitter".

This round asks that question: **treating "per-IR-op expansion rate" itself as a measurable dimension,
how much can it still recover?** Answer: the text shows only 60 foldable shapes (strict), and the 19%
of expansion rate to be pressed is not in any local rewrite (§2, §5).

## 2. IR expansion rate and asm distribution (whole-corpus census, 2026-12-13)

With `ARKCC_DUMP_IR=1`, compile all 95 TUs with the best arm (`BASE + BEST`) and count each function's
`irfunc … ops=NNN` against that function's assembly line count (same include/define/flags as the
6,937 build, via `H.corpus_build`):

| Metric | Value |
|---|---:|
| TUs | 95 (0 failures) |
| Functions | 212 (value form 204 / stack form 8) |
| IR operations | **16,588** |
| Assembly instructions | **6,937** |
| asm per IR op | **0.418** |
| Executable IR ops (minus LABEL 1,719 + FUNC_BEGIN/END 424) | **14,445** |
| asm per executable op | **0.480** |
| Expansion rate needed for 5,625 | **0.339 (−19.0%)** |

IR opcode distribution (whole corpus, 16,588):

| Opcode | Count | Share | | Opcode | Count | Share |
|---|---:|---:|---|---|---:|---:|
| `PUSH_INT` | 4,946 | 29.8% | | `RETURN` | 299 | 1.8% |
| `BINARY` | 2,615 | 15.8% | | `FUNC_BEGIN` / `FUNC_END` | 212 / 212 | 1.3% |
| `LABEL` | 1,719 | 10.4% | | `DUP` | 203 | 1.2% |
| `PUSH_VAR` | 1,427 | 8.6% | | `GETARG` | 203 | 1.2% |
| `LOAD_IDX` | 1,119 | 6.7% | | `CALL` | 201 | 1.2% |
| `JMP` | 741 | 4.5% | | `UNARY` / `TRUNC` | 126 / 126 | 0.8% |
| `JZ` | 659 | 4.0% | | `JNZ` | 56 | 0.3% |
| `POP` | 654 | 3.9% | | `PUSH_GLOBAL_ADDR` | 52 | 0.3% |
| `STORE_IDX` | 571 | 3.4% | | `PUSH_ADDR` | 28 | 0.2% |
| `STORE` | 363 | 2.2% | | `PUSH_GLOBAL` | 22 | 0.1% |

Readings:

1. **The stack-machine IR skeleton is explicit**: `PUSH_INT`+`PUSH_VAR`+`POP`+`DUP` are 43.5%, exactly the
   "materialise a value onto the stack" operations — every intermediate subexpression costs 1–2 IR ops.
   The 0.418 expansion rate means **the emitter already fuses them in pairs** (`PUSH_INT`+`BINARY` →
   `ADD rD,rS,#imm`, `PUSH_VAR`+`LOAD_IDX` → `LDR rD,[rB,#off]`).
2. **`BINARY` 2,615 + `LOAD_IDX` 1,119** are the "one IR op → one instruction" trunk; the remaining
   `PUSH_*`/`POP`/`DUP` are fused intermediates. Pressing 19% out means letting **several IR ops share
   one materialisation** (value resident in a register, address computed once, load done once) — the
   shapes in §3, and the register contention in §4.
3. Per-function expansion varies a lot (`HAL_DMAEx_MultiBufferStart_IT` 3,336 ops → 1,175 asm = 0.35,
   `HAL_GPIO_DeInit` 257 → 154 = 0.60), so the rate is not a constant: it depends on value-reuse density,
   which is the same phenomenon as the 46→11 address drop in §3.

## 3. Text-level foldable-shape census (loose 176 / strict 60)

On the final 6,937, five shape families of "a materialised value consumed exactly once can be folded"
were counted under two metrics. **Loose** only requires the result to be consumed in the next one or two
operand positions with no further use in the next 12 instructions of the same block; **strict** requires
the result to be **used exactly once in the rest of the block** (single definition, single use).

| Shape | Meaning | Loose | Strict |
|---|---|---:|---:|
| Address fold `addr_off` | `ADD rD,rB,#off` followed by a memory access via rD | 46 | **11** |
| In-block load CSE `load_cse` | same base+offset `LDR` repeated in a block | 38 | **38** |
| Shift into operand `shift_alu` | `LSL/LSR rD,rS,#n` then `ADD/ORR …rD…` → shifted operand | 28 | **2** |
| ITE folded to branch `ite_to_branch` | `IT`/`ITE` block replaceable by one conditional branch | 36 | **9** |
| Slot reload `slot_reload` | `STR [sp,#k]` then `LDR [sp,#k]` in the same block, no intervening store | 28 | — (not counted) |
| **Total** | | **176** | **60** |

Strict total = 11 + 38 + 2 + 9 = **60**. `slot_reload` is not counted under the strict metric: it would
require asserting there is no same-address write in between, which the census script does not implement,
so it counts as 0 (conservative, does not inflate the conclusion). 15 further ITE cases (loose) are
single-use but have a store side effect on one side and cannot be folded to a branch, so they are excluded.

### 3.1 Address 46 → 11: address materialisation is already efficient

The loose metric counts "`ADD rD,rB,#off` immediately followed by one access via rD" as 46 opportunities;
strict requires the `ADD` result to be **used only once in the whole block**, leaving 11. The gap of 35 is
exactly "this address value is shared by several accesses":

```asm
    ADD  r5, r6, #12
    STR  r0, [r5, #0]
    LDR  r1, [r5, #4]
    LDR  r2, [r5, #8]      ; r5 shared by 3 accesses: the address is computed once
```

That is **not waste** — compute the address once, use it many times, which is already optimal. Only the
11 "computed, then used once" cases are recoverable (samples: `ADD r5,r6,#12` + `STR r0,[r5,#0]`;
`ADD r1,r4,#4` + `LDR r2,[r1,#32]`). Likewise `shift_alu` drops 28 → 2; the 26 lost cases are "shift
result used in several places". **The loose metric misreads sharing as opportunity**; strict is the
recoverable quantity.

### 3.2 Load CSE 38: the only cell identical under both metrics

`load_cse` is 38 loose and 38 strict — it does not move with the metric, because "the same `[base+offset]`
loaded twice in one block" inherently satisfies "the first load is used once". Samples cluster in
`HAL_DMA_Init` (`[r4,#0]` twice, `[r4,#36]` twice; `HAL_DMA_DeInit` `[r4,#0]` three times) and
`SystemClock_Config` `[sp,#72]`. These 38 are **genuinely recoverable**, but see §5: they must beat armcc
doing the same thing, and 38 is far below 200.

## 4. Cross-block residency and register allocation: the levers do not add

The other four headrooms from S154–S157 all belong to the same family — "keep a value resident across
operations/blocks" — and **contend for the same callee-saved registers (r8-r11)**:

| Source | Ceiling | Mechanism | Contended resource |
|---|---:|---|---|
| Constant residency (S157) | 185 / 149 | keep constants in r8-r11, drop repeated `LDR .Llit` | r8-r11 |
| `MOV` coalescing (S156) | 200 (net 120) | rename away `MOV`, needs a wider pool | any GPR |
| Frame spill / frame fold (S154) | 59 | keep spill slots in registers | GPR + frame |
| rme coverage (S155) | 78 | more functions on the value form | value form fills the pool |

Key fact: `-fopt-regalloc` already uses r8-r11 for hot values (S157 §4: landing constant residency
requires first taking r8-r11 back, so in practice it is closer to 149 than 185). So these four levers are
**not four addable numbers 185+200+59+78** but **four competing plans on one register set**; landing one
evicts another. Adding them to this round's 60 foldable shapes is meaningless; and each one alone is below
200 anyway.

## 5. Why it cannot clear 200

Reaching armcc's 5,625 means removing **1,312 instructions (18.9%)** from 6,937. Three independent
measurements all say this dimension cannot deliver:

1. **Strict 60 = 4.6% of 1,312.** Address 11, load CSE 38, shift 2, ITE branch 9. Even if all 60 are
   realised, that is under a third of 200.
2. **Loose 176 = 13.4% of 1,312, and contains pseudo-opportunities.** 35 of the 46 address cases are
   shared addresses (§3.1) and 26 of the 28 shift cases are shared; at least 61 of the 176 are
   "already efficient" miscounts, leaving a true ceiling of ~115, still < 200.
3. **The 19% expansion-rate press is not in any local rewrite** (§2): outside the `BINARY`+`LOAD_IDX`
   trunk, `PUSH_*`/`POP`/`DUP` are already fused in pairs; pressing a further 19% requires several
   operations sharing one materialisation, whose gains fall back into the register contention of §4,
   where each lever is < 200 and mutually exclusive.

History reproduces the same conclusion independently: `docs/EXPR_MODEL.md` §103.4 counted, on the 7,848
best arm, only **2** `MOV #imm` consumed by the next three-address instruction (out of 816) and only
**32** `ADD/SUB rD,rS,#imm` followed by an access via rD (out of 128); §104.2's five text rewrites total
**145** (= 6.5% of 2,223). Recounted today on 6,937 the magnitude matches (strict 60).

Conclusion: **on the whole IR/expression materialisation model, the text layer recovers strictly 60, loosely
176 (61 of them pseudo-opportunities); the 19% expansion-rate press lives in register allocation and
cross-block residency, whose levers are each < 200 and contend for one register set. It cannot clear the
200 bar; not implemented, no code change.**

## 6. Reproduction

```
# 1) Rebuild the corpus and dump asm (best arm, 6,937)
python D:/AItools/tmp/s158/build.py        # units 95 errs [] / insns 6937

# 2) IR expansion rate and opcode distribution (ARKCC_DUMP_IR=1 per TU)
python D:/AItools/tmp/s158/ircensus.py     # funcs 212 ir_ops 16588 asm 6937 ratio 0.418
python D:/AItools/tmp/s158/ircensus2.py    # opcode distribution

# 3) Text foldable-shape census (reads D:/AItools/tmp/s158/asm/*.s)
python D:/AItools/tmp/s158/census2.py      # loose: addr 46 / load_cse 38 / shift 28 / ite 36 / slot 28
python D:/AItools/tmp/s158/census3.py      # strict: addr 11 / load_cse 38 / shift 2 / ite_branch 9
```

- Metrics: `corpus_build`, best arm `BASE + BEST` (31 + 2 + 12 + split/arghint/widepool),
  `COMMON=['-D','STM32F401xE','-D','USE_HAL_DRIVER','--reloc-data']`, `H.INC_DIRS` 6 include dirs.
- Stack-form test: final text contains `MOV r6, sp` (of 212 functions, 204 value form / 8 stack form,
  612 instructions in stack form).
- IR dump: `ARKCC_DUMP_IR=1 arkcc.exe -S -o out.s src`, take `ops=` from `irfunc NAME … ops=NNN`;
  the script reads stdout via `subprocess` (`H.build_asm` only reads the `-o` file, not stdout).
- Fold metrics: `census2.py` loose (consumed within 1–2 instructions, no reuse in the next 12 in the
  block), `census3.py` strict (`defs`/`uses` separated, `BL` treated as using r0-r3, single def/single
  use in the block).
- armcc side (the 5,625 reference): `D:/MDK/core/ARM/ARMCC/bin/armcc.exe --cpu Cortex-M4 --c99 -O2 -c`
  + `fromelf -c`; **must set `TMP=TEMP=TMPDIR=D:/AItools/tmp`**, otherwise it silently reports a wrong
  4,575 total.

## 7. Decision and follow-up

- **Decision**: S158 does not implement, does not change code; adds this document and `.en.md`, one
  paragraph each in `docs/DEBT.md`/`.en.md`, one row each in `docs/PHICOAL.md`/`.en.md`.
- **What it means for the next step**: both single-instruction level (S149–S157) and the whole
  IR/expression materialisation layer (S158) measure below 200; the text-layer line can be considered
  closed. To keep chasing 5,625, the next dimension must be **above the text, able to remove several
  instructions at once**: the calling-convention/ABI side (argument/return materialisation), cross-function
  IPO/LTO (inline small functions, propagate constants across TUs), or accept 6,937 / 5,625 = 1.233× as
  the current state.
