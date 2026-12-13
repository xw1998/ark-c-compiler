# S155: rme coverage — the 8 functions still on the stack machine, five rejection reasons, and what admitting IRQ handlers is worth (−78, below the 200 bar, not implemented)

**Conclusion**: measuring "how do we move the last few functions onto the value form" ends with
**only 78 instructions of headroom, and the biggest one (`HAL_DMA_IRQHandler`, 333 insns) cannot
be measured at all today**:

- Of the 95 TUs and 212 functions, the **real stack-machine population is 8 functions / 620
  instructions** (8.9%). The pre-S155 belief of "10 functions still on `r6/r7` frames" was a
  **counting artefact**: 5 of the `[r6]`/`[r7]` hits are the value-form / value-resident emitters
  using r6/r7 as **value registers** (`LDR r0, [r6]` through a pointer), not as a frame pointer
  (§1).
- Those 8 split into three groups (§2, §3):
  - **5 are interrupt handlers** (`is_irq` is rejected wholesale by `rme_eligible`). Admitting
    them measures **−78** (6,937 → 6,859); the emitted text returns exactly the way the stack
    machine does (`POP {…, pc}` / `BX lr`), so the change is **semantically sound** — but
    78 < 200, so by the standing rule it **does not enter the pipeline** (§4);
  - **2 have an existing account**: `FLASH_Program_DoubleWord` is 64-bit (S152 already priced
    it at −35) and `MX_GPIO_Init` is where the value form is **2 instructions worse** (bot2
    correctly keeps the stack text) — no new upside;
  - **1 (`HAL_DMA_IRQHandler`, 333 insns) stays rejected per an existing verdict**: at a
    control-flow join the **machine stack depth of its two arms differs** (one arm leaves an
    intermediate value on the machine stack), so the min-depth plan finds the stack empty at the
    other arm's `POP` (`RM_R_STACK`). `docs/EXPR_MODEL.md` §57.5 already ruled that raising min to
    max "is the wrong answer" and **pins this function by name** in the gate; it also has 8
    `BLX ip` callbacks (a second gate, `call_indirect`). S155 leaves that verdict alone (§5).
- Therefore: **no code change**, only this document plus a `docs/DEBT.md` entry and one row in
  the `docs/PHICOAL.md` candidate table.

## 1. Counting fix: `[r6]/[r7]` is not the stack frame

S154's ledger counts `[r6/r7]` accesses (56 in the best arm) and S155 initially read that as
"functions still on an `r6/r7` frame". arkcc actually emits **three** final text shapes, and the
last two use r6/r7 as ordinary value registers:

| Shape | Prologue | Frame base | Role of r6/r7 |
| --- | --- | --- | --- |
| stack machine | `PUSH {r5, r6, r7[, …], lr}` + `SUB sp` + **`MOV r6, sp`** | `r6` | frame pointer |
| rmemit value form | `PUSH {r4[, …], lr}` + `SUB sp`, **no `MOV r6, sp`** | `sp` | value register |
| value-resident emitter (V-6) | `PUSH {r4[, …], lr}` + `SUB sp` + `MOV r8, r0`, **no `MOV r6, sp`** | `sp` | value register |

**`MOV r6, sp` is the only reliable stack-machine test.** Recounted that way, of the 10
functions that touch `[r6]/[r7]`, only 5 are on a stack frame (`HAL_DMA_IRQHandler`,
`HAL_FLASH_IRQHandler`, `MX_GPIO_Init`, `FLASH_Program_DoubleWord`,
`HAL_GPIO_EXTI_IRQHandler`); the other 5 (`HAL_DMAEx_MultiBufferStart_IT`, `HAL_GPIO_Init`,
`HAL_GPIO_DeInit`, `LL_PLL_ConfigSystemClock_HSE` and the `HAL_GPIO_LockPin` family) were already
on a value-resident text.

## 2. The 8 stack-machine functions (95 TU, best arm)

Best arm = BEST 12 + `-fopt-split -fopt-arghint -fopt-widepool`: **6,937 instructions**, 212
functions by the official counter. Stack-machine population: **8 functions / 620 instructions**:

| Function | insns | `[r6/r7]` | Rejection (`why=`) | After migration |
| --- | ---: | ---: | --- | ---: |
| `HAL_DMA_IRQHandler` | 333 | 12 | `plan` (join depth mismatch, §5) | unmeasurable |
| `HAL_FLASH_IRQHandler` | 140 | 10 | `variadic/naked/irq/asm` (`is_irq`) | **98 (−42)** |
| `MX_GPIO_Init` | 46 | 11 | value form 47 > stack 45, bot2 keeps stack | 47 (worse) |
| `FLASH_Program_DoubleWord` | 45 | 6 | `plan` (`64BINARY`, 64-bit) | S152: −35 |
| `HAL_GPIO_EXTI_IRQHandler` | 21 | 6 | `variadic/naked/irq/asm` (`is_irq`) | **8 (−13)** |
| `HAL_PWR_PVD_IRQHandler` | 14 | 0 | same (`is_irq`) | **9 (−5)** |
| `HAL_RCC_NMI_IRQHandler` | 14 | 0 | same (`is_irq`) | **9 (−5)** |
| `HAL_SYSTICK_IRQHandler` | 7 | 0 | same (`is_irq`) | **2 (−5)** |
| **total** | **620** | | | |

Source of the counts: the `rmemit taken|left … why=` lines under `ARKCC_RMEMIT_STATS=1`. **Only
the `why=` on `left` lines means anything** — `s_rme_why` is a static that is never reset, so a
`taken` line carries the previous call's string.

## 3. Five rejection reasons

1. **`is_irq` (5 functions, 196 insns)**: `rme_eligible()` rejects interrupt entry alongside
   variadic / naked / `__asm`. The rule is **conservative, not necessary**: the stack machine's
   IRQ prologue and epilogue are **byte-identical** to a normal function's
   (`PUSH {r5, r6, r7, lr}` / `POP {…, pc}`, both `is_irq` branches in `emit_prologue` line
   21939 and `emit_epilogue_return` line 21979 emit the same text), and the value form touches no
   special register other than `lr`. §4 confirms this empirically.
2. **Join depth mismatch (`HAL_DMA_IRQHandler`, 333 insns)**: see §5.
3. **64-bit (`FLASH_Program_DoubleWord`, 45 insns)**: `rm_plan_step` refuses `64BINARY` /
   `CDECL64`. S152 priced this line with lo/hi word-pair equivalents (−79, of which −35 is this
   function); not double-counted here.
4. **The value form is simply worse (`MX_GPIO_Init`, 46 insns)**: 47 > 45, bot2 keeps the stack
   text. No upside to mine — this is not a coverage hole.
5. **Already taken by another emitter**: `HAL_FLASH_Program` / `_IT`, `HAL_GPIO_LockPin` and
   `HAL_FLASHEx_Erase` are `left` in rmemit (`plan` / `idx_srcneg` / `call_argneg`), but their
   final text is the value-resident emitter's (`PUSH {r5, r6, r7, r8, lr}` + `MOV r8, r0`, no
   frame pointer). They are **covered**, not owed.

## 4. Admitting IRQ handlers: −78 instructions, sound, below the bar

Method (temporary instrumentation, since reverted): gate the `is_irq` test in `rme_eligible()`
behind `ARKCC_S155I`, change nothing else, rerun the 95 TUs with the same best-arm switches:

| | 6,937 → | delta |
| --- | ---: | ---: |
| whole corpus | **6,859** | **−78** |

Per function (`insn_count()` of `tests/run_chainfold_tests.py`, identical before deadblk and in
the final text):

| Function | stack | value form | delta |
| --- | ---: | ---: | ---: |
| `HAL_FLASH_IRQHandler` | 140 | 98 | −42 |
| `HAL_GPIO_EXTI_IRQHandler` | 21 | 8 | −13 |
| `HAL_PWR_PVD_IRQHandler` | 14 | 9 | −5 |
| `HAL_RCC_NMI_IRQHandler` | 14 | 9 | −5 |
| `HAL_SYSTICK_IRQHandler` | 7 | 2 | −5 |
| 8 weak handlers in `stm32f4xx_it.c` | 3 | 2 | −1 ×8 |
| **total** | | | **−78** |

**Semantics checked** (the gate that must pass before "fewer instructions" counts as a win):

- `HAL_GPIO_EXTI_IRQHandler` uses only r1/r2 (hardware already saved r0–r3/r12/lr on exception
  entry) and ends in `BX lr`, where `lr` holds `EXC_RETURN` — that *is* the exception return on
  M-profile. No `PUSH` at all, 13 instructions below the stack text;
- `HAL_FLASH_IRQHandler` uses r0–r3/r4–r8/r12, so it opens with
  `PUSH {r4, r5, r6, r7, r8, lr}` and closes with `POP {r4, r5, r6, r7, r8, pc}` — **every
  callee-saved register it uses is saved**, r0–r3/r12 are covered by hardware, and the return is
  again `pc ← EXC_RETURN`;
- no function in the corpus got longer under this arm (per-function diff: zero regressions).

So this is a **real, correct, one-line −78**; it is under the 200 bar, so by the standing rule
(low-yield mechanisms are recorded and the code is reverted) it is **not implemented**. This
document keeps it as a known, semantics-checked option in case the bar changes.

## 5. `HAL_DMA_IRQHandler` (333 insns): why it cannot move today

`ARKCC_RMIR_JOINDBG=1` reports the failure at `blk=64 op=POP`; letting `IR_POP` through when
`d < 1` only moves the failure to `ark_rmir_build`'s own check (`RM_R_STACK`, line 4943).
Symbolically replaying the IR with `rm_plan_step`'s rules, the underflow is instruction 100:

```
  47 JMP   -> L5                   ; one arm of a  cond ? A : B
  48 LABEL L4                      ; the other arm
  49..59  …                        ; leaves one more value on the machine stack
  60 LABEL L5                      ; join
  63 JZ    -> L2                   ; consumes the condition
  71 DUP / 77 STORE_IDX / 78 POP    ; an  x = (x & ~m) | …  shape
 100 POP                           ; abstract stack already empty — RM_R_STACK
```

The two arms of the join **disagree on machine-stack depth**: one leaves an intermediate value
on the machine stack (perfectly legal for the stack machine, which emits a physical `PUSH`), and
`ark_rmir_plan` takes `min(depth)` at the join, so the other arm's later `POP` underflows.
**This already has a verdict**: `docs/EXPR_MODEL.md` §57.2 classes it as "the two predecessors
disagree on depth" (class B) and §57.5 rules that raising min to max "only makes the other
predecessor read a word that does not exist — that is the wrong answer", so the function stays
rejected and the `join` rejection set is **pinned by name** in the gate to exactly
`{HAL_DMA_IRQHandler}`. S155 does not overturn that verdict; it adds two facts:

- the function also has a **second gate**: its 8 callback calls are `BLX ip` (indirect), which
  `rme_eligible` rejects with `call_indirect`. S151 implemented and measured indirect calls at
  "0 corpus benefit", but that zero only counted functions that **reached `rme_eligible`** —
  this one exits at `plan` and was never counted (see `docs/CALLIND.md`);
- its final text is already the shortest of the three emitters (333 insns), while armcc's version
  of the same function is 171 (`docs/EXPR_MODEL.md` §57 α1 census), so the gap is in the emitter
  shape itself, not in "value form or not".

The upside is also **unmeasurable**: a function the value form refuses has no second text to
compare against. Bucketing every function bot2 saw by stack size (`rm/stack` ratio):

| stack insns | functions | value wins | median ratio | range |
| --- | ---: | ---: | ---: | ---: |
| 0–20 | 105 | 99 | 0.80 | 0.25–1.38 |
| 20–50 | 48 | 45 | 0.71 | 0.38–1.27 |
| 50–100 | 24 | 24 | 0.76 | 0.45–0.98 |
| 100–200 | 7 | 7 | 0.89 | 0.63–0.94 |
| 200–400 | 3 | 3 | 0.64 | 0.63–0.91 |
| ≥400 | 2 | 1 | 1.00 | 0.59–**1.40** |

333 insns sits in the 200–400 bucket (median 0.64, i.e. about −120), but that bucket has only
three samples and they are straight-line RCC clock configuration; a **branch-heavy** large
function like `HAL_DMAEx_MultiBufferStart_IT` is 1.40× (the value form loses). `HAL_DMA_IRQHandler`
is of the latter kind, so **even the sign is unknown** and it is not counted into the ceiling.

## 6. De-duplication against existing readings

| line already measured | reading | relation to this document |
| --- | ---: | --- |
| S151 indirect calls (`BLX r12`) | 0 (only functions that reached `rme_eligible`) | `HAL_DMA_IRQHandler` exits at `plan` and was never counted; its 8 callbacks are `BLX ip` (§5) |
| S152 64-bit mixed value form | −79 (this function −35) | `FLASH_Program_DoubleWord`'s 45 insns are already in that account |
| S149/S151 `-fopt-split` | −235 | already in the pipeline; none of these 8 functions is split-sensitive any more |
| S153 edge-copy ceiling | 199 | edge level, not function level |
| S154 frame / spill | 59 | the 8 functions' PUSH/POP are already counted there |
| EXPR_MODEL §57.5 (class-B join) | rejected | the depth mismatch is already diagnosed and pinned in the gate; this document only adds its second gate (`call_indirect`) and the IR line numbers |
| **S155 (this document)** | **−78 (IRQ)** | the only new reading |

## 7. Reproduce

```sh
# 1) stack-machine list (MOV r6, sp test)
python D:/AItools/tmp/s155/census2.py <dir of best-arm *.s>

# 2) per-file rmemit state (use the why= on left lines only)
ARKCC_RMEMIT_STATS=1 arkcc.exe <best-arm switches> -S -o out.s src.c

# 3) the exact IR op where the plan fails
ARKCC_RMEMIT_STATS=1 ARKCC_RMIR_JOINDBG=1 arkcc.exe <same> ...

# 4) IRQ admission experiment (needs temporary instrumentation)
#    gate the is_irq test in rme_eligible behind ARKCC_S155I, rerun the 95 TUs, take insn_count
```

Corpus settings match `tests/run_chainfold_tests.py`: `-target arm -O2 -mcpu Cortex-M4`,
`-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`, 31+2 base switches + BEST 12 +
`-fopt-split -fopt-arghint -fopt-widepool`. Scripts live in `D:/AItools/tmp/s155/`
(`census2.py`, `per10.py`, `plan.py`, `meas.py`, `allbot2.py`); the instrumentation has been
reverted with `git checkout -- src/backend/arm/backend_arm.c`.

## 8. Decision

- **No code change**: IRQ admission −78, `MX_GPIO_Init` 0, `FLASH_Program_DoubleWord` already in
  S152, `HAL_DMA_IRQHandler` unmeasurable and structurally blocked — **measurable headroom
  78 < 200**.
- **Recorded**: IRQ admission is a semantics-checked one-line change that can be revived if the
  bar moves; `HAL_DMA_IRQHandler`'s failure shape (join depth mismatch) is the first piece of
  evidence for the "per-path stack shape" line.
- **Counting rule from now on**: "stack-machine function" means `MOV r6, sp`; a `[r6/r7]` access
  count is **not** a frame-access count (that column in S154's table should be read as "pointer
  accesses that may go through a value register").
