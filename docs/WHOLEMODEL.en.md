# S176: whole materialisation/allocation model — criteria frozen first, then the combined ceiling (upper bound ≤305, still 226 short, cannot reach armcc; not started, no source change)

**Bottom line**: after S175 closed the three local channels (value-form allocator / addressing
modes / ABI materialisation), this round follows "freeze the criteria first, then measure the
ceiling of a **whole materialisation/allocation model** change". On the current best combo
baseline (**6,156 insns**), using CFG + backward liveness per instruction, the model is defined
as: value-form IR + global allocation with copy coalescing + value retention (literal and
in-block load residency) + target instruction selection (addressing/immediate folding) + ABI
materialisation/epilogue merging + dead pure-write and single-register empty stack-op removal,
and the buckets are summed after de-duplication:

- **Union ceiling (strict rules, overlaps deducted)**: **300 insns** (**302** including the 7
  `MOV rD,rB→[rD]`, **305** adding 3 non-`MOV` ABI items) → 6,156 − 305 = **5,851**, still
  **226 insns** above armcc 5,625 (**1.040×**), with **42.6%** of the gap left.
- **Gross channel sum without de-duplication**: 191 (coalescable `MOV reg,reg`) + 63 (ABI
  reclaimable) + 44 (value retention) + 40 (addressing/immediate) + 3 (dead writes) + 10 (empty
  PUSH/POP) + 21 (epilogue net) = **372** → 6,156 − 372 = **5,784**, still **159** more (1.028×).
- **Kitchen-sink ceiling** (also counting all 87 `[sp,#N]` accesses and all 53 `SP` frame
  adjustments as removable): **440** → 6,156 − 440 = **5,716**, still **91** more (1.016×).
- Even adding on top of that all 116 `MOV #imm` that S175 explicitly **did not** count
  (`mem_use` 80 + `other` 19 + `multi` 17) as foldable gives 556 → 5,600, only 25 below armcc —
  and that assumes multi-use/memory-use immediates are all free, which is not a legal model.
- One S175 correction: the epilogue "copies−1 = 87" is the **gross duplicated copy count**. When
  a clean tail is a single `POP`, replacing the copy by `B shared_tail` saves no instruction;
  only `ADD sp,#n; POP` (2 insns) saves 1 net per copy. So epilogue merging yields **21 net**
  (`HAL_RCC_OscConfig` 17, `HAL_DMAEx_MultiBufferStart_IT` 3, `HAL_FLASHEx_Erase` 1), not 87.
  Also, the measurement script had a label-index bug (see §3.1); the old 21 dead-writes / 135
  coalescable readings are void and the numbers in this document supersede them.

| Metric | Value |
|---|---:|
| Current best combo (post-S173, stack, 95 TU, `-O2`) | **6,156 insns** / 257,636 bytes |
| armcc `-O2` (includes 468 helper bodies; 5,157 real bodies) | **5,625 insns** |
| Ratio / gap | **1.094×** / **+531 insns (+9.4%)** |
| Functions/insns parsed (including 4 global functions without `.type`) | 216 functions / 6,156 insns |
| Name-paired with armcc | 186 pairs: ark 5,722 vs arm 5,157 (diff **+565**) |
| Whole-model union ceiling (deduped) | **≤ 305** → 5,851, still **226** more (1.040×) |
| Gross channel sum / kitchen sink (with stack slots and frame adjusts) | **372** / **440** → still 159 / 91 more |
| Verdict | **Cannot reach 5,625; not started, not implemented, no source change** |

## 1. Baseline check

- HEAD `4adb3eb` (S175 docs only); 95 TU, `-O2`, best combo
  `COMBO = BEST15 + vregir/3addr/keep/coal2/immreuse/fullir/mem2reg/poolreload/cmpbase`.
- 95 TU assembly directory `D:/AItools/tmp/s174/base_combo/*.s`: **216 functions / 6,156
  instructions** parsed (212 `.type` functions + 4 non-local label functions without `.type`
  such as `__arkcc_init_globals`; duplicate names are kept, not deduplicated by name).
- armcc side `D:/AItools/tmp/s159/asm_arm/*.s` (fromelf -c text; after filtering `__asm__*`
  helper bodies **5,157 insns**; the official 5,625 includes 468 helper bodies).
- S175's three channel readings came from local text-block statistics; this round switches to
  full CFG + backward liveness per instruction (`B/Bcc/CBZ/CBNZ/BL/BX/POP{pc}` edges, exit live
  set `r0–r3`, `BL/BLX` implicitly reading `r0–r3`, `IT`-block defs also used, `MOVT` half-write
  as def+use), which is more conservative and auditable.

## 2. Frozen criteria (pre-registered, before implementation)

Any pass / change entering the recommended pipeline must satisfy all of the following
(same rules as S139–S175):

1. **Gain bar**: net saving **> 200 insns** over the 95-TU corpus to enter the recommended
   pipeline; but if the point is to "reach armcc", the static upper bound must also prove a net
   saving of **≥ 531 insns** (6,156 − 5,625), otherwise the work is not started.
2. **OFF IS OFF**: when off by default, all 95 TU outputs are **byte-identical** to the original.
3. **No growth**: no unit may grow (pinned per unit).
4. **Semantics**: differential execution (ARM interpreter/exec harness) must match on return
   value, 512-byte SRAM snapshot and `sp` byte-for-byte; whole-function fallback on failure.
5. **Croppable**: new switches must be croppable via `ARKCC_FEATURE_OPT_*`; when compiled out,
   reject by name with `C3900U`.
6. **No overclaiming**: insufficient gain or not beating armcc must be reported honestly;
   never infer from old numbers.
7. **Baseline**: S173 best combo 6,156 (`COMBO` above).

## 3. Model definition and measurement method

The "whole materialisation/allocation model" is not one pass; it computes these six items
together in one global model:

1. **Value-form IR**: each value has its own definition and live range; renaming and reordering
   are allowed (not a stack machine).
2. **Global allocation with copy coalescing**: graph colouring/global allocation + `MOV reg,reg`
   coalescing (reuse the source register once it is dead).
3. **Value retention**: merge same-function `.Llit` reloads and same-basic-block reloads with
   unchanged base into one resident value.
4. **Target instruction selection**: `ADD/SUB#imm→[rD]`, `LSL→[rB,rT]`, `MOV rD,rB→[rD]`,
   single-use `MOV #imm` folded into the consumer.
5. **ABI materialisation and epilogue merging**: call-site/entry/return moves accounted for in
   global allocation; duplicated clean epilogues merged into a shared tail.
6. **Cleanup**: pure dead writes (all defs dead, no side effect, flags untouched) and
   same-register single-instruction empty `PUSH/POP` pairs.

Method: parse 95 TU assembly → build CFG per function (label table + branch edges,
`POP {..,pc}`/`BX` as exits) → iterate backward liveness for `lin/lout` → classify each
instruction by mutually exclusive rules and record `(function, insn index)` sets → union the
sets for the de-duplicated ceiling, and separately compute the gross channel sum and the
kitchen-sink ceiling that also counts stack slots/frame adjusts. All rules are deliberately
**loose** (no alias/global checks, no allocation-pressure deduction, no new register-save cost),
so the result is an upper bound, not an estimate.

### 3.1 Measurement bug fixed (readings below supersede)

The first version of `m176.py`'s `analyze_func` **forgot `idx += 1`** when collecting
instructions, so every branch-target label mapped to 0; the CFG was broken and liveness wrong,
producing `DEAD_PURE 21` and `COALESCABLE 135`. After adding `idx += 1`: `DEAD_PURE 21 → 3`,
coalescable `MOV reg,reg 135 → 191`, value-retention gross `43 → 44`. `union176.py`'s
union/dedup/cost sensitivity are all recomputed on the fixed CFG.

## 4. Bucket ceilings (after the fix)

### 4.1 Dead pure writes and empty stack ops

| Item | Count | Notes |
|---|---:|---|
| Pure dead writes (all defs dead, no side effect, not conditional/IT) | **3** | `HAL_DMA_PollForTransfer` `MOV r6,r11` ×2, `HAL_DMAEx_MultiBufferStart_IT` `MOV r0,r5` ×1 (both successors redefine the destination first) |
| Single-register empty `PUSH {r0} … POP {r0}` pairs | **5 pairs / 10 insns** | all in `HAL_DMAEx_MultiBufferStart_IT` (target not written between, no control flow) |

### 4.2 Coalescable `MOV reg,reg` (optimistic global-allocation bound)

There are **283** `MOV reg,reg` in total. Under the strict local criterion "destination not
live before the def + source not live after the def" there are **191** (context: entry 26 /
call arg 20 / return 15 / to callee-saved 74 / other 56). Requiring additionally "same physical
register with no other conflicting value anywhere" leaves **11**. These correspond to "global
re-allocation, possibly with spill/rewrite cost" and "safe home coalescing only", respectively;
this document takes the optimistic **191** as the ceiling.

### 4.3 Value retention (literal and in-block loads)

| Item | Count | K=4 | K=6/8 |
|---|---:|---:|---:|
| Same-symbol `.Llit` reloads (keep one, drop later) | **35** | — | — |
| Same-block same-base/offset loads with no barrier | **9** | — | — |
| Gross saving (first load remains) | **44** | keys kept 26 | keys kept 30 |
| Net saving (drop reloads) | **44** | **38** | **42** |
| New callee-saved `PUSH/POP` cost | — | 0 | 0 |

At K=6/8, 30 keys are kept and 0 dropped; a real implementation extends live ranges and may add
register saves/spills, which this table does not charge for (optimistic).

### 4.4 Target instruction selection

| Item | Count | Notes |
|---|---:|---|
| `ADD/SUB rD,rB,#imm → [rD]` address fold | **8** | strict: `rD` single use, offset encodable |
| `LSL rT,rI,#n → [rB,rT]` shifted index | **4** | all in `HAL_DMAEx_MultiBufferStart_IT` |
| `MOV rD,rB → [rD]` | **7** | 5 overlap the 4.2 coalescable set, only 2 are new |
| Single-use `MOV #imm` foldable | **21** | `mem_use` 80, `other` 19, `multi` 17 not in the main rule |
| Total | **40** | only 2 net-new after dedup (rest already in 191/value retention) |

### 4.5 ABI materialisation and epilogue merging

- S175's ABI reclaimable **63** (`arg_reg_src_dead` 32, `prologue_param_notlive` 12,
  `ret_mov_keepable` 13, `ret_mov_dead` 3, `ret_str_sp` 2, `ret_spill_reload` 1) are almost all
  `MOV reg,reg` and already inside the 191 of 4.2, so they are not added again; only **3** are
  non-`MOV` (`ret_str_sp` 2 + `ret_spill_reload` 1, the latter touching two memory ops).
- Epilogue merging: duplicated clean tails (`POP {...}` or `ADD sp,#n; POP {...}`) total **87
  gross copies** (29 functions). But merging each copy into a shared tail needs a `B shared_tail`:
  - repeated single-`POP` tails: 1→1, **0 net**;
  - repeated two-insn `ADD sp,#n; POP` tails: 2→1, **1 net per copy**.
  Only three functions have repeated two-insn tails: `HAL_RCC_OscConfig` 18 copies→**17**,
  `HAL_DMAEx_MultiBufferStart_IT` 4→**3**, `HAL_FLASHEx_Erase` 2→**1**, total **21 net**. So
  S175's "epilogue 87" is corrected to **21 net** (87 gross only holds with a free shared tail,
  which is not legal).

## 5. Summary: can it reach armcc

| Basis | Insns | After 6,156 − x | vs armcc 5,625 |
|---|---:|---:|---:|
| Union (strict, deduped, incl. 3 non-MOV ABI) | **305** | 5,851 | **226 more (1.040×)** |
| Union (without the 3 ABI) | 302 | 5,854 | 229 more |
| Gross channel sum (no dedup: 191 + 63 + 44 + 40 + 3 + 10 + 21) | **372** | 5,784 | **159 more (1.028×)** |
| Kitchen sink (union 302 + 87 `[sp]` accesses/85 after overlap + 53 `SP` adjusts) | **440** | 5,716 | **91 more (1.016×)** |
| Extreme (kitchen sink + assume all 116 uncounted `MOV #imm` foldable) | 556 | 5,600 | 25 fewer (**but the assumption is illegal**) |

The table makes it clear: any **legal, cost-aware** whole model has an upper bound between 300
and 372; even counting all stack slots and frame adjusts as removable only reaches 440, still 91
short of the 531 gap. The only combination crossing armcc requires treating every single-use,
multi-use and memory-use `MOV #imm` as free to fold, which directly conflicts with addressing
encodings and multi-use live ranges and cannot be a legal bound. **So this "whole
materialisation/allocation model" line also cannot reach armcc.**

### 5.1 Costs not charged (making realisation even lower)

- Value retention promotes loads to cross-block residency, extending live ranges; K=6/8 shows
  42 net can be coloured within the existing callee-saved set with `newpush_cost=0`, but this
  assumes no extra saved registers and no spills.
- The 191 coalescing count assumes the most optimistic global re-allocation; real pressure may
  add `PUSH/POP` or `STR/LDR [sp]`, which must be deducted from the gain.
- The epilogue `B` cost is already deducted in the 21 net; if a shared tail needs a trampoline,
  the cost is higher.
- Historical realisation of the same mechanisms is far below the static ceilings: `-fopt-coal2`
  static 47 realised −20, `-fopt-keep` −60, `-fopt-immreuse` static 35 realised −17,
  `-fopt-poolreload` −64, `-fopt-gvn` const-normalisation actually +19; S163's full IR rewrite
  was estimated at 380–472 and landed only at 6,465–6,557 (1.149×–1.166×). Applying the same
  realisation ratio to this round's 305 union ceiling leaves the corpus around 6,000 or higher,
  even further from 5,625.

## 6. Verdict

- The **static ceiling of a whole materialisation/allocation model change is ≤ 305 insns**
  (loosest gross 372, kitchen sink with stack slots 440), all below the **531** needed to reach
  armcc; **it cannot reach armcc**.
- Per frozen criterion 1 ("to reach armcc the static ceiling must prove ≥531"), **not started,
  not implemented, no new switch, no source change**.
- Honest report: **armcc is still not beaten** (6,156 / 5,625 = **1.094×**, 531 more, +9.4%).
- Consistent with S163/S175: getting closer to armcc needs a per-function true SSA/value-form
  rewrite + target-level instruction selection at S8b scale (frozen criterion "only start when
  it can hit 5,619"), not more local channels on top of the current linear scan + text passes.
  This round closes the "whole model" line with an auditable upper bound as well.

## 7. Reproduce

```bash
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
unset PYTHONHOME PYTHONPATH
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
# baseline asm: run 95 TU with COMBO flags into D:/AItools/tmp/s174/base_combo/*.s
# armcc side: D:/AItools/tmp/s159/asm_arm/*.s
# scripts (temporary, not committed):
#   D:/AItools/tmp/s176/m176.py        parse/CFG/liveness/dead writes/coalescing/value retention/empty PUSH-POP
#   D:/AItools/tmp/s176/union176.py    union dedup, gross channel sum, kitchen-sink sensitivity
#   D:/AItools/tmp/s176/spunion.py     merge [sp] accesses and SP frame adjusts
#   D:/AItools/tmp/s176/sp176.py       stack-slot breakdown
#   D:/AItools/tmp/s175/foldstrict.py / immfold.py / epibound.py / abi_final.py
```

## 8. Red lines and not-done items

- No compiler source modified, no new switch; all temporary measurement scripts live under
  `D:/AItools/tmp/`; relative to `4adb3eb` the work tree only adds this file,
  `WHOLEMODEL.en.md` and the bilingual `DEBT`/`PHICOAL` records.
- No user WIP files under `tests/` touched; only this task's files staged.
- Full `make test` not run: no compiler source change this round, skipped per "gates only after
  changes" and "do not run full gates every batch"; `OFF IS OFF` holds directly because the
  source is unchanged.
- Honest report: **armcc not beaten** (6,156 / 5,625 = 1.094×, 531 more, +9.4%).
