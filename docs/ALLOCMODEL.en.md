# S156: Allocator model — replacing linear scan has a ceiling of 200 (value form spills nothing, all 95 spill lines sit in stack-machine functions, cannot clear the 200 bar, not implemented)

**Conclusion**: measuring "replace linear scan with graph colouring / coalescing" as the next
gain line ends at **zero realisable headroom today, a ceiling that lands exactly on 200, and a
net of only 120 against armcc**:

- The current allocator is **already spill-free across the whole corpus**: adding a temporary
  `spill=%d` (`F->nspill`) to the value emitter (`ark_rmemit_function`) statistics line and
  running all 95 TUs in the official `BASE+BEST` configuration yields
  `taken=189 / left=23 / spill_vals=0` — of 212 functions, 189 are taken by the value form and
  23 are rejected, and **no value is ever spilled to the stack** (§2). In the "value does not
  fit" sense the allocator has no headroom.
- An alpha-2 pressure count (`ARKCC_RMIR_LS=1`) that throttles the register supply to 5/8 and
  simulates the linear-scan order does show `spills=37` (28 functions), but only because it is
  **deliberately starved to 5 registers and ordered the linear-scan way**; at 8 registers
  `spills8=0` (§2.2). It proves the linear scan does not overflow, not that another algorithm
  saves instructions.
- The 95 spill lines that truly stay on the stack (the `PUSH`/`POP` without `lr`/`pc`) **all sit
  in 9 stack-machine functions**, none in any value-form function (§4). Those functions are
  rejected by `rme_eligible` and go through the other, stack-machine emitter, so swapping the
  value-form allocator cannot touch them; their account was measured in S155 (IRQ admission -78,
  `docs/RMECOV.md`).
- The only thing an allocator model can still squeeze out is coalescing redundant register-to-
  register `MOV`s. A forward in-block scan of the best arm finds a ceiling of **200** renamable
  `MOV`s (§5), of which the **pool-destination** subset — the half that is really the
  allocator's product — is only 58; the other 142 are **argument destinations** (`MOV r0, rX` and
  the like, ABI-forced moves armcc also keeps 191 of). Even taking the optimistic 200, the net
  against armcc is only `311 - 191 = 120`.
- So: **not implemented, no change to `src/backend/arm/backend_arm.c`**; only this write-up and the
  `docs/DEBT.md` readings, plus one closing row in the `docs/PHICOAL.md` candidate table.

## 1. Scope and baseline

- Corpus: `corpus_units()` of `tests/run_chainfold_tests.py` (95 TUs, 212 functions), `insn_count()`;
  armcc `-O2` scope `ASM_ARM=['-target','arm','-O2','-mcpu','Cortex-M4']`,
  `COMMON=['-D','STM32F401xE','-D','USE_HAL_DRIVER','--reloc-data']`.
- Baseline: best arm `6,937` (the 31 `BASE` + 2 mandatory `S16` switches + BEST 12 + `-fopt-split`
  `-fopt-arghint` `-fopt-widepool`), armcc `-O2` `5,625`, ratio `1.233x`.
- Allocator today: the value emitter builds the value form, then runs `ark_rmir_lscan` (linear
  scan); the pool is `r4-r11` (`RME_NPOOL 10`, r11 since S101), and `-fopt-widepool` adds r0-r3 up
  to 12. Spills pick a victim by `uses/live` density and land on words past the C locals
  (`F->spill[v] = local_size + 4*F->nspill++`). After allocation come `rme_split_merge`
  (`-fopt-split`) and the post-emission text pass `-fopt-regalloc` (moves up to 4 hot local slots
  into r8-r11).
- This document asks one thing: if linear scan is replaced by a stronger allocator (graph
  colouring / copy coalescing / a wider pool), how many more instructions fall, and can it clear
  200 in one go.

## 2. The value-form allocator measured: spill-free across the corpus

### 2.1 A temporary probe in the emitter

Append `spill=%d` (`F->nspill`) to the emitter's statistics line (the one
`ARKCC_RMEMIT_STATS=1` prints as `rmemit taken|left …`); print only, no allocation change. Run
all 95 TUs with the official command (`cwd=work` + absolute `-I` + `H.BASE+BEST`; note: a manual
replay must use a temp directory as cwd exactly like `H.build_asm`, otherwise it produces a wholly
different, all-stack-machine, 47 KB output):

```
taken=189  left=23  spill_vals=0
```

- `taken` 189 + `left` 23 = 212, exactly every function. 189 are taken by the value form and
  **not one value spills**.
- In other words: **under the normal configuration spill is never an allocator product**. The
  "no room, spill to stack" path never fires on the corpus, so a different allocator saves
  nothing here.

### 2.2 alpha-2 linear-scan pressure (`ARKCC_RMIR_LS=1`)

To confirm "zero spill" is not "the pool is just big enough to hide it", throttle the supply to
the conservative band and simulate linear scan:

```
rmir-ls: functions=181  values=3,722  peak_max=96  peak_sum=658
         spills=37  spill_fns=28   spills8=0  spill8_fns=0  across_call=51
rmir-ls-peak-hist: …
```

- With 5 registers (`RM_LS_REGS=5`): peak concurrent values `peak_max=96`, 37 spills over 28
  functions;
- With 8 registers (`RM_LS_REGS8=8`): **`spills8=0`**;
- `across_call=51` is the part no pool can remove (calls clobber caller-saved, those values must
  spill or go to callee-saved).

Conclusion: the linear scan stops spilling at 8 registers; the 37 spills appear only under
"starved supply + linear order". They at most say "if the pool were cut to 5, a stronger
algorithm could save something", but the current pool is 10/12, so this path has no real gain.

## 3. Family ledger against armcc (where the gap is)

Instruction families over 95 TUs (arkcc best arm 6,937, armcc `-O2` 5,625):

| Family | arkcc | armcc | diff (ark-armcc) | scope |
| --- | ---: | ---: | ---: | --- |
| register-to-register `MOV` (`movr`) | 311 | 191 | **+120** | both operands registers, mnemonic `MOV`/`MOVS`; split args 117/92, cap (in-function copies) 138/78, other 56/21 |
| `PUSH`/`POP` without `lr`/`pc` (`pp_spill`) | 95 | 2 | +93 | pure spill traffic |
| `PUSH`/`POP` with `lr`/`pc` (`pp_frame`) | 303 | 152 | +151 | frame/epilogue incl. callee-saved |
| frame access (`frame`) | 191 | 129 | +62 | r6 47/45, r7 9/38, sp 135/46 |
| total memory (`mem`) | 2,276 | 1,560 | +716 | frame / constant / global / pointer |
| literal-pool loads (`pool`) | 0 | 391 | -391 | armcc uses a literal pool, arkcc goes `MOVW/MOVT` |

- **`MOV` is the family the allocator model is most directly about**, gap 120.
- > **Footnote (S157 correction)**: this table earlier said `pool` = `arkcc 0 / armcc 391`;
  > that was the classifier only recognising the direct `LDR rX, [pc, #imm]` form and missing
  > arkcc's symbol form `LDR rX, .Llit_N`. Recounted by symbol form: **arkcc 846 / armcc 391**
  > (arkcc 455 more); pooling already delivers -1,422 (turn off `-fopt-litpool`: 6,937 -> 8,359),
  > see `docs/POOL.md` (S157). The `mem` row's +716 includes these 846 pool loads, so families
  > must not be summed across.
- `pp_spill` 93 and `frame` 62 look like allocator business (spill and frame), but §4 shows they
  **all come from 9 stack-machine functions**, which the value-form allocator never touches.

Per-function pairing (186 valid pairs, POS-ONLY and both-directions) trends the same way: `MOVR`
positive excess 130, `spill` 95, `frame` 117; the aggregate `TOTAL` number (2,064) includes
unpaired/split differences and is not a criterion — only the family and pairing direction count.

Functions with the largest `MOV` excess (where the gap lives):

| Function | arkcc-armcc (MOV) | note |
| --- | ---: | --- |
| `HAL_RCC_GetSysClockFreq` | +14 | materialised moves in a multi-way select |
| `HAL_FLASH_Program_IT` | +10 | status/args bounced across arms |
| `HAL_DMA_PollForTransfer` | +9 | moves inside a polling loop |
| `HAL_NVIC_GetPriority` | +8 | total count is actually -20 (other families make it back) |

## 4. All 95 spill lines sit in 9 stack-machine functions — not allocator headroom

Grouping `pp_spill` (95 lines) by function, they land **in only 9 functions, all stack-machine**
(tested by `MOV r6, sp`, see `docs/RMECOV.md` §1):

| Function | spill lines | note |
| --- | ---: | --- |
| `HAL_DMA_IRQHandler` | 52 | 333 insns, IR join depth mismatch + 8 `BLX ip`, rejected per `EXPR_MODEL` 57.5 |
| `HAL_DMAEx_MultiBufferStart_IT` | 30 | 1,175 insns, long stack-machine function |
| `HAL_FLASH_IRQHandler` | 5 | IRQ |
| `FLASH_Program_DoubleWord` | 2 | 64-bit (booked S152) |
| `HAL_EXTI_IRQHandler` | 2 | IRQ |
| `HAL_GPIO_EXTI_IRQHandler` | 1 | IRQ |
| `HAL_RCC_NMI_IRQHandler` | 1 | IRQ |
| `HAL_PWR_PVD_IRQHandler` | 1 | IRQ |
| `HAL_SYSTICK_IRQHandler` | 1 | IRQ |

These 9 functions' spills are products of the **stack-machine emitter**
(`PUSH {r5,r6,r7,lr}` + `SUB sp` + `MOV r6, sp`), a different code path from the value form's
linear-scan allocator. Swapping the value-form allocator touches none of them; S155 already
measured their account (`docs/RMECOV.md`): IRQ admission -78 overall (< 200, not implemented),
`HAL_DMA_IRQHandler` stays rejected, `FLASH_Program_DoubleWord` is 64-bit (S152 -35).

So booking "`pp_spill` gap 93" to the allocator model is wrong: it is **stack-machine coverage**,
not the allocator.

## 5. Coalescable MOV ceiling: 200 (only 58 are the allocator's)

A forward in-block scan of the best arm's text: a `MOV rd, rs` can be coalesced/renamed onto a
later use if `rs` is overwritten before its next read, or the block ends, or a branch is hit.
Across the corpus the ceiling on removable `MOV`s:

| Source | coalescable | argument dest | pool dest |
| --- | ---: | ---: | ---: |
| stack-machine functions | 22 | 17 | 5 |
| value-form functions | 178 | 125 | 53 |
| **total** | **200** | **142** | **58** |

- **200 is exactly the bar**, and it is an optimistic ceiling: it assumes every renamable move
  becomes zero instructions (a merge may still leave one, or trigger a ROBUST replay); the real
  gain can only be smaller.
- The **142 argument-destination** moves (`MOV r0, rX`, `MOV r1, …`) are ABI-forced — armcc keeps
  191 of the same. That is not "the allocator is not smart enough" and graph colouring will not
  remove it without changing the calling convention (out of this line's scope).
- The genuinely **pool-destination** subset (a `MOV rX, rY` between two general value registers,
  purely the allocator's product) is only **58**.
- Net against armcc: `MOV` family gap `311 - 191 = 120`. Even the optimistic 200 cannot make
  "replace the allocator" clear the 200 bar, because the bar is "drop ≥200 relative to armcc" and
  the whole-corpus MOV net gap is only 120.

## 6. Conclusion: ceiling ≤200, net 120, cannot clear the bar, not implemented

Putting the four pieces together:

1. **Value form spills nothing** (§2): the "no room, spill" path never fires; a different
   algorithm saves 0 here.
2. **95 spill lines all in 9 stack-machine functions** (§4): stack-machine coverage (S155 -78),
   not allocator headroom.
3. **MOV coalescing ceiling 200, net 120 against armcc** (§5): pool-dest conservative subset only
   58, argument-dest 142 is ABI-forced.
4. **alpha-2 pressure shows 8 registers already spill-free** (§2.2): current pool 10/12, no supply
   gap.

So "replace the linear-scan allocator (graph colouring / copy coalescing / wider pool)" has a
ceiling of **200 (optimistic, and equal to the bar)** and a net of **120 (< 200)** against armcc:
**it cannot clear the bar**. Per the standing rule (gains below 200 do not enter the pipeline
recommendation), **not implemented, no code change**; this write-up and the `docs/DEBT.md`
readings are kept, and `docs/PHICOAL.md` gets one closing row.

## 7. Reproduction

- Scripts in `D:/AItools/tmp/s156/`:
  - `meas.py`: per-function family stats for armcc + arkcc (`fromelf -c` parse; function names are
    4-space indented, instructions 8; `parse_armcc` matches `^    ([A-Za-z_.$][\w.$]*)\s*$`).
  - `pairs.json`: 186 function pairs.
  - `backend_arm.c.orig`: pre-probe source backup (the probe was undone with `git checkout --`).
- Probe: `ark_rmemit_function`'s statistics line got a temporary `spill=%d` (`F->nspill`), printed
  only under `ARKCC_RMEMIT_STATS=1`, no allocation change; undone afterwards, `git status --short
  src/ include/` is empty.
- Commands:
  - value-form stats: `ARKCC_RMEMIT_STATS=1`, official `cwd=work` + absolute `-I` + `H.BASE+BEST`,
    `taken=189 / left=23 / spill=0`.
  - linear-scan pressure: `ARKCC_RMIR_LS=1 ARKCC_RMIR_COV=1`, the `rmir-ls:` line, with
    `RM_LS_REGS=5` and `RM_LS_REGS8=8`.
  - family stats and coalescable-MOV ceiling: `meas.py` over the best arm's text (in-block
    forward, stop at branches).

## 8. Decision and follow-up

- **Decision**: S156 does not implement and does not change `src/backend/arm/backend_arm.c`; it
  adds this document and its `.en.md`, one section each in `docs/DEBT.md` / `.en.md`, and one row
  each in the `docs/PHICOAL.md` / `.en.md` candidate table.
- **What it means for later**: the allocator-line switches (`-fopt-regalloc` / `-fopt-split` /
  `-fopt-widepool`) are maxed out (S149 split took -235, S145 widepool -90); the remaining MOV
  headroom is ABI moves + pool coalescing, net 120. To genuinely clear 200 the dimension must
  change (whole IR / expression materialisation model, constant-in-register `185`, 64-bit mixed value form), not more searching inside the allocator.
