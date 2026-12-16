# S177: full SSA/value-form rewrite (S8b) — criteria frozen first, then ceiling (strict union ≤402, widest gross ≤536, still 1 above 5,619; not started, no source change)

**Bottom line**: after S176 closed the ceilings of both the local-channel line and the whole
materialisation/allocation model, this round formally evaluates whether to fall back to an
**S8b-style full SSA/value-form rewrite** (historical frozen criterion: **only start if it can
reach 5,619**). On the current best combo baseline of **6,156** instructions, using the same
CFG + backward-liveness method, the possible savings are split into the S176 whole-model buckets
and the new S8b buckets (branch simplification, value numbering/CSE, forwarding, TST selection,
last-resort immediate folding, frame elimination), deduplicated per instruction:

- **Strict union (no frame elimination, including the widest raw single-use `MOV#imm` 14)**:
  **402** → 6,156 − 402 = **5,754**, still **129** more than armcc 5,625 (135 more than 5,619);
  without the raw single-use immediate set it is **398** → 5,758 (133 / 139 more).
- **Widest gross (additionally counting all 140 `[sp]` accesses / SP frame adjusts at zero cost,
  minus only the 2 mandatory AAPCS stack-argument loads)**: **536** → 6,156 − 536 = **5,620**,
  still **1** more than the historical S8b target 5,619; it is 5 below the official 5,625 only
  because 138 stack operations are treated as free and no new callee-saved save/spill cost is
  charged.
- **Verdict**: under the frozen S8b criterion (reach 5,619 = net saving **537**), even the widest
  gross 536 is 1 short; under S176's official bar (5,625 = net saving **531**), the strict legal
  union 398/402 is 129/133 short, and only the kitchen-sink gross 536—already declared "not a
  legal model" in S176—barely crosses by 5, with zero margin for any failed item or 1–5 extra
  save instructions. **S8b stays closed: not started, not implemented, `-fopt-ra-model` not added,
  no source change.**
- **armcc still not beaten**: 6,156 / 5,625 = **1.094×** (531 more, +9.4%). No source change
  this round, full `make test` not run.

| Quantity | Value |
|---|---:|
| Baseline (S173 best combo, 95 TU, `-O2`) | **6,156 insns** / 257,636 bytes |
| armcc `-O2` (official incl. 468 helper bodies; entities 5,157) | **5,625 insns** |
| S8b historical frozen target (old 5,619) | net saving **537** |
| S176 whole-model dedup union (no frame) | **302** (core 281 + epilogue 21) |
| S177 strict union (no frame) | **398 / 402** → 5,758 / 5,754, still 133 / 129 more |
| Widest gross (138 stack ops free) | **536** → 5,620, still 1 above 5,619 |
| Verdict | **5,619 bar not reached; S8b not started, no source change** |

## 1. Frozen criteria (fixed before measurement, carried over from S176 and RA_MODEL §5)

No criterion is changed this round; two frozen lines apply:

1. **S8b historical frozen criterion (`docs/RA_MODEL.md` §4.1a / §5)**: only start if it can reach
   **5,619**, i.e. the static ceiling must prove net saving **≥ 537** (6,156 − 5,619) with no byte
   increase. On the old model S8a already ruled `ceiling_insufficient` (ceiling 1,785 = 15.2% on
   11,766; eating all of it still leaves 1.78×); S163's net 380–472 only reached 6,465–6,557,
   still 840–932 short.
2. **S176 current bar (`docs/WHOLEMODEL.md` §2)**: to reach armcc 5,625 the static ceiling must
   prove net saving **≥ 531** (6,156 − 5,625) before starting; OFF IS OFF, no growth,
   differential execution, croppable `C3900U`, honest reporting and baseline 6,156 unchanged.
3. If S8b were ever started, the 5% / 10% realisation lines of `RA_MODEL.md` §5, the five
   correctness gates and three anti-false-green controls still apply.

**Boundary**: the numbers below are a **static measurement ceiling on the current 6,156
assembly corpus**, not a general impossibility proof. Every rule is relaxed (no alias/global
soundness, no register-pressure/spill charge) and is meant to decide whether an S8b full rewrite
is worth funding. All definitions and scripts are listed for reproduction.

## 2. Method

- 95 TU assembly `D:/AItools/tmp/s174/base_combo/*.s` (6,156 insns / 216 functions), parsed with
  S176's `D:/AItools/tmp/s176/m176.py` (label-index bug fixed with `idx += 1`).
- Each `(function, instruction index)` is an element; bucket union = deduped ceiling; a separate
  gross sum ignores overlap. New buckets use strict local rules wherever possible; relaxation is
  only used in explicitly labelled gross/sensitivity rows.
- `CMP #0 + BEQ/BNE → CBZ/CBNZ` counts only adjacent sites with compare register r0–r7, a forward
  target ≤63 instructions away and dead flags after the branch (CBZ is 16-bit only); backward,
  far and flag-live sites are rejected. Frame elimination is a separate "kitchen-sink sensitivity"
  and subtracts the **2 mandatory stack-argument loads**.

Reproduction (read-only scripts, not committed): `D:/AItools/tmp/s177/survey177.py`,
`eval177.py` (new buckets and union), `strict177.py` (strict CBZ/ALU and stack cost), `extras.py`
(forwarding/TST/constants), `mandsp.py` (mandatory stack-argument loads), `final177.py` (final
strict/gross union and sensitivity).

## 3. Bucket readings

### 3.1 S176 registered buckets (unchanged)

| Bucket | Count | Notes |
|---|---:|---|
| Dead pure writes | 3 | `HAL_DMA_PollForTransfer` ×2, `HAL_DMAEx_MultiBufferStart_IT` ×1 |
| Coalescable `MOV reg,reg` | 191 | of 283; strict local; only 11 conflict-free |
| Value retention gross (`.Llit` + in-block load) | 44 | `.Llit` 35 + in-block 9 |
| Address/immediate folding | 40 | addr 8 + lsl 4 + movmem 7 (5 overlap 191) + single-use `MOV#imm` 21 |
| Single-register empty `PUSH/POP` | 10 | 5 pairs, all in `HAL_DMAEx_MultiBufferStart_IT` |
| Epilogue merge net | 21 | after paying `B shared_tail` |
| **S176 dedup union** | **281** | instruction-level union, excluding epilogue scalar 21 |
| **+ epilogue net** | **302** | matches S176's 302 |

### 3.2 S177 new buckets (covered by full value-form SSA)

| Bucket | Count | Rule / notes |
|---|---:|---|
| `CMP #0 + BEQ/BNE → CBZ/CBNZ` | **56** | from 68 raw: high reg 3, far 8, backward 1, flag-live 17 etc. removed; deleting CMP saves 1 |
| Branch to next instruction (`B`/`Bcc` to `i+1`) | **4** | `B` 3 + `Bcc` 1 |
| In-block duplicate load CSE (no barrier) | **12** | same block/key `(opcode, base, off)`, no store/call/branch/base write; **volatile/MMIO not distinguishable at asm level** |
| In-block redundant `MOV rD,#imm` (same reg still holds value) | **6** | no dest write between; delete second |
| In-block pure ALU duplicate CSE | **20** | no `S`, no `cond`, no `IT`; same `(op, operands)`, delete/rename second (may conceptually overlap other buckets; union dedups per instruction) |
| `AND/ORR/EOR/BIC` + `CMP rd,#0` → `TST` | **7 sites / 7 saved** | `rd` dead after CMP; convert and delete CMP |
| In-block `STR`→`LDR` same-slot forwarding | **7** | stored value unchanged, no call/barrier; optimistically 1 LDR removed assuming coalescing (direct same-reg count is 0) |
| Multi-use `MOV#imm` all-folded | **0** | no site where all uses accept an encodable immediate |
| Raw single-use `MOV#imm` scan | **14** | 10 overlap S176 `imm_fold` 21 at instruction level; **only 4 new**; included as sensitivity |
| Unreachable instructions | **0** | CFG reachability over 216 functions |

New buckets overlap the S176 core union by 22 instructions; **net new = 100** (including raw
single-use immediates 14). Strict union (no stack accesses): **281 + 100 + epilogue 21 = 402**;
without the raw single-use immediate set it is **398** → **6,156 − 398 = 5,758** (still **133**
more than armcc 5,625).

### 3.3 Frame elimination (kitchen-sink sensitivity, not a legal model ceiling)

Current stack use: `[sp,#N]` accesses **87** (LDR 53 + STR 34) + `SUB/ADD sp` frame adjusts **53**
= **140**, spread over 17 functions (largest `HAL_DMAEx_MultiBufferStart_IT` 995 insns, 12
accesses, 5 adjusts). **2 loads are AAPCS stack-passed arguments**
(`HAL_DMAEx_MultiBufferStart` `[sp,#24]`, `HAL_DMAEx_MultiBufferStart_IT` `[sp,#72]`); register
allocation cannot remove them, at least one load each must remain:

- Legal-looking upper limit = **140 − 2 = 138**;
- Overlap with strict union 402 gives gross **536** (532 without the raw single-use immediates);
- Mistakenly counting the 2 mandatory stack-argument loads gives **538** (**illegal**).

**Why 138 cannot be treated as a legal model**: it assumes all locals and parameters in 17
functions—including the 995-insn `HAL_DMAEx_MultiBufferStart_IT` and 414-insn
`HAL_RCC_OscConfig`—stay in registers across calls with zero frame and zero spills, while
charging **no** new callee-saved saves, call-boundary spills or register-pressure cost. S163's
colouring experiment already showed K=3/5/7/8 and 17 previously PUSH-free functions gaining
`PUSH/POP` −34. The kitchen sink is sensitivity only; it cannot be used to declare "ceiling ≥531".

## 4. Summary and verdict

| View | Ceiling | 6,156 − ceiling | vs 5,625 | vs 5,619 | Nature |
|---|---:|---:|---:|---:|---|
| S176 whole-model union | 302 | 5,854 | +229 | +235 | closed |
| S177 strict union (no frame, no raw imm) | **398** | **5,758** | **+133** | **+139** | legal relaxed ceiling |
| S177 strict union (with raw single-use imm) | **402** | **5,754** | **+129** | **+135** | widest strict |
| Kitchen-sink gross (138 stack ops free, no raw imm) | **532** | **5,624** | −1 | +5 | not a legal model |
| Kitchen-sink gross (138 stack ops free + raw imm) | **536** | **5,620** | −5 | **+1** | not legal, no save cost charged |
| Mistakenly including 2 mandatory stack-arg loads | 538 | 5,618 | −7 | −1 | **illegal** (stack args cannot vanish) |

Verdict chain:

1. Under the historical S8b criterion **reach 5,619 to start**, net saving must be ≥ **537**.
   Even the widest kitchen sink 536 (all 138 stack ops free + raw single-use immediates) only
   reaches 5,620, **still 1 above, not reached**.
2. Under S176's official bar (5,625 needs ≥531), the strict legal ceiling 398/402 is **129/133**
   short; only the gross 536 that treats 138 stack operations as free crosses by 5, and that is
   explicitly not a legal model. If any listed item fails (any volatile/MMIO among the 12 load
   CSEs, any unrenameable ALU CSE among 19–20, any `STR→LDR` requiring a move, any raw single-use
   fold) or ≥6 new save/spill instructions appear, the gross falls below 531.
3. Historical realisation ratios also argue against optimism: S163 predicted net 380–472 for
   S8b, while implemented relatives delivered 30%–60% of predictions (`coal2` 47→20, `immreuse`
   35→17, `keep` −60, `poolreload` −64). S8b would need to clear almost 100% of the current
   531/537 gap with no margin for a single loss.
4. Therefore **S8b stays closed**: not started, no code, no `-fopt-ra-model`, zero changes in
   `src/` and `tests/`; full `make test` not run (no source change). **armcc still not beaten**:
   6,156 / 5,625 = 1.094× (531 more, +9.4%).

## 5. Red lines and follow-up

- Do not use the gross 536 or the historical ceiling 1,785 to claim "S8b can pass"; gross is a
  sensitivity, not a model.
- Do not count the 2 AAPCS stack-argument loads as removable, and do not treat unclassified
  load CSE as proven non-volatile.
- Any future full-rewrite attempt must first present a **net ceiling ≥537 after charging register
  saves/spills** and re-register the criteria; the 5%/10% realisation lines, five correctness
  gates and three anti-false-green controls of `docs/RA_MODEL.md` §5 remain in force.
- The static ceilings of all four lines—structural, local channels, whole materialisation/
  allocation model, and S8b full rewrite—are now closed; under the current IR/backend model no
  channel has been measured at ≥531, and **armcc remains unbeaten**.
