# S175: value-form allocator, addressing modes and ABI materialisation — criteria frozen first, then ceilings measured

**Bottom line**: after the structural line (S174) closed, the gap was split into three
channels in the agreed order and re-measured on top of the current best combo of **6,156
instructions** (post-S173 stack combo). Criteria were frozen first (§2), then ceilings measured:

- **Channel 1, allocator**: only **one value** in the whole value-form corpus spills (one
  function, `HAL_RCC_OscConfig`; it was 0 at S156); the one remaining stack-machine function is
  the 64-bit account already closed by S174; the text-layer upper bound for coalescable
  `MOV reg,reg` is **155** (source dead, readers renamable; dest r0–r3 70 / dest callee-saved
  85), while armcc's same-metric `mov_reg` difference is only **+69**; the `PUSH/POP` gap is not
  spill (the 15 pairs without `lr` are leaf callee-saved frames) → **155 < 200, not
  implemented**.
- **Channel 2, addressing modes**: strict remaining ceilings are address fold **8** + in-block
  load CSE **11** + same-function `.Llit` reloads **35** + shifted index **4** + single-use
  immediate fold **21** = **79 instructions** (58–79 if the 7 entry-copy `MOV rD,rB→[rD]` are
  listed separately), all below 200 → **not implemented**.
- **Channel 3, ABI materialisation**: over the 184 common functions, reclaimable **63**
  (armcc 29, net +34); call-site marshalling suffix **270** (armcc 157, +113); epilogue-merge
  ceiling **87** (armcc 23, net +64; 29 functions, largest `HAL_RCC_OscConfig` 17 and
  `HAL_DMAEx_MultiBufferStart_IT` 16); the largest single arm is 63 + 87 = **150 < 200**, and
  the S147 `CALLKEEP` attempt at the same mechanism measured only **+3** → **not implemented**.

Each channel is below the 200 bar on its own, and even an **optimistic union** of all ceilings
(155 + 79 + 87 = 303, without subtracting overlaps or the historical collapse rate) lands at
6,156 − 303 = **5,853**, still **228 instructions** above armcc 5,625 (1.041×) → these three
channels cannot beat armcc. Past implementations of the same kind also delivered far less than
their static ceilings: `-fopt-coal2` static 47 → −20, `-fopt-keep` −60, `-fopt-immreuse` static
35 → −17, `-fopt-poolreload` −64, `-fopt-gvn` constant normalisation even +19; S163's full IR
rewrite ceiling of 380–472 landed at only 6,465–6,557 (1.149×–1.166×). **This round changes no
compiler source and adds no switch**; the three lines are recorded honestly and closed;
**armcc is still not beaten** (6,156 / 5,625 = **1.094×**, 531 more, +9.4%).

| Quantity | Value |
|---|---:|
| Current best combo (post-S173, stack, 95 TU, `-O2`) | **6,156 insns** / 257,636 bytes |
| armcc `-O2` 5,625 (incl. 468 helper-body insns; real bodies 5,157) | **5,625** |
| Ratio / gap | **1.094×** / **+531 (+9.4%)** |
| Value-form spills (COMBO) | **1 value / 1 function** (`HAL_RCC_OscConfig`) |
| Channel 1 allocator ceiling | **≤ 155** (coalescable `MOV`; net diff +69), < 200 |
| Channel 2 addressing ceiling | **≤ 79** (strict 8+11+35+4+21), < 200 |
| Channel 3 ABI ceiling | **≤ 150** (reclaimable 63 + epilogue 87; marshalling 270), < 200 |
| Optimistic union of the three | **303** → 5,853, still 228 more (1.041×) |
| Default / source state | No new switch, no source change; temporary spill probe reverted and clean rebuild done |

## 1. Baseline check

- HEAD `209dcb6` (S174 docs only); 95 TU, `-O2`, best combo
  `COMBO = BEST15 + vregir/3addr/keep/coal2/immreuse/fullir/mem2reg/poolreload/cmpbase`.
- 95 TU assembly matches S174: **6,156 instructions**, 257,636 bytes; 212 functions parsed
  (duplicate names `HAL_MspInit`×2 and `HAL_RCC_DeInit`×2 kept in the list, not de-duplicated).
- armcc side `D:/AItools/tmp/s159/asm_arm/*.s` (fromelf -c text; after filtering `__asm__*`
  helper bodies **5,157 instructions**; the family table below attributes 5,147 plus 10
  miscellaneous).
- Value-form census (`ARKCC_RMEMIT_STATS=1`): `taken 211 / left 1`, the only `left` is
  `stm32f4xx_hal_rcc.c:HAL_RCC_GetSysClockFreq` (`why=64-bit`). A temporary `nspill` probe in
  `backend_arm.c` (reverted from a whole-file backup and rebuilt cleanly) reported
  **`spill_vals 1 / spill_fns 1`**, i.e. one value in `HAL_RCC_OscConfig`; it was 0 at S156.

### 1.1 Family difference (ark 6,156 vs arm 5,147 attributed)

| Family | ark | arm | Diff |
|---|---:|---:|---:|
| load | 1,271 | 1,117 | **+154** |
| store | 637 | 572 | +65 |
| mov (imm 583/389, reg 283/214) | 866 | 603 | **+263** (imm +194, reg **+69**) |
| movw/movt | 94 | 0 | metric artefact: armcc `MOV r4,#0x2000` is a MOVW alias, not a real gap |
| push/pop | 311 | 154 | **+157** |
| logic | 600 | 390 | **+210** |
| add/sub | 231 | 302 | −71 |
| shift | 195 | 231 | −36 |
| cmp | 508 | 479 | +29 |
| cbz | 159 | 56 | **+103** |
| call | 181 | 153 | +28 |
| bx | 113 | 121 | −8 |
| bitfield | 72 | 47 | +25 |
| mvn | 26 | 4 | +22 |
| it | 26 | 0 | +26 |
| mul/div | 18 | 18 | 0 |
| branch | 813 | 873 | −60 |

## 2. Frozen criteria (pre-registered before implementation)

Any pass/change entering the recommended pipeline must satisfy all of (unchanged from
S139–S174):

1. **Gain bar**: corpus-wide net saving **> 200 instructions** over 95 TU; ≤200 and >0 means
   off-by-default opt-in or honestly not done; ≤0 means record the negative result and revert.
2. **OFF IS OFF**: with the switch off, all 95 TU outputs are **byte-identical** to the original.
3. **No growth**: no unit may grow (pinned per unit).
4. **Semantics**: differential execution (ARM interpreter/execution harness) must agree on
   return value, 512-byte SRAM snapshot and `sp` byte-for-byte; any failure declines the whole
   function.
5. **Croppable**: new switches must be croppable via `ARKCC_FEATURE_OPT_*` and refused by name
   as `C3900U` when compiled out.
6. **No overstating**: gains <200 or failing to beat armcc must be stated honestly; never infer
   from old numbers.
7. **Baseline**: S173 best combo 6,156 (`COMBO` above).

## 3. Channel 1: allocator inside the value form

### 3.1 Spills and frames

- Real register spills: **1 value in 1 function** (`HAL_RCC_OscConfig`) — the current allocator
  is one slot short only there; all other 211 value-form functions have zero spills. A graph
  colourer or wider pool could save at most the materialisation of that one value (1–2 insns).
- The remaining stack-machine account (`HAL_RCC_GetSysClockFreq`) was closed separately in S174
  (≤23, not implemented).
- `PUSH/POP` is not spill: function-level `PUSH` 120 / `POP` 191 in ark (71 surplus `POP`s)
  vs 66 / 88 in arm; the frame split is `PUSH` 105 + 15 leaf frames without `lr` and `POP`
  176 + 15 (arm 65 / 87). The 15 `lr`-less pairs are leaf functions saving callee-saved
  registers, a normal frame.
- Non-zero `sp` accesses belong to local arrays/struct slots, not spill; not counted here.

### 3.2 Coalescable `MOV reg,reg`

Current `MOV reg,reg` totals **283**. Upper bound in the S156 style ("source dies after this
use, readers can be renamed"):

| Class | Count |
|---|---:|
| Total `MOV reg,reg` | 283 |
| Context: entry arg copy / return move / arg move / pool copy / other | 75 / 60 / 51 / 17 / 17 (by dest: r0–r3 70 / callee-saved 85) |
| **Coalescable upper bound (source dead after use)** | **155** |
| of which dest r0–r3 ("arg") / dest callee-saved ("pool") | 70 / 85 |
| by context: r0–r3 other / pool copy / entry copy | 70 / 84 / 1 |
| armcc `mov_reg` | 214 (**+69** difference) |

155 < 200; of those, 70 (dest r0–r3) are ABI-facing and 85 (callee-saved) conflict with
epilogue/residency below. Past realisations of the same mechanism: `-fopt-coal2` static 47 →
−20 (`docs/COAL2.md`), `-fopt-keep` −60 (`docs/KEEP.md`). **Not implemented; channel closed.**

## 4. Channel 2: addressing modes

### 4.1 Access shapes (ark vs arm)

| Shape | ark | arm |
|---|---:|---:|
| `ld_lit` (literal pool) | 380 | 391 |
| `ld_off0` / `ld_offd` | 554 / 258 | 469 / 240 |
| `ld_regoff` / `ld_regoff_shift` | 9 / 17 | 6 / 0 |
| `ld_spoff` / `ld_spoff0` | 53 / 0 | 2 / 4 |
| `st_off0` / `st_offd` | 375 / 226 | 268 / 264 |
| `st_spoff` / `st_spoff0` | 32 / 2 | 13 / 21 |
| `st_regoff` / `st_regoff_shift` | 1 / 1 | 0 / 0 |
| LDRD / STRD / LDM / STM | 0 / 0 / 0 / 0 | 5 / 6 / 2 |

Shape differences are mainly frame-offset `sp` accesses (`ld_spoff` 53 vs 2) and two-/multi-
register loads/stores (armcc LDRD 5, STRD 6, LDM/STM 2; arkcc 0), but those are constrained by
register-pair alignment and writeback legality, and their static counts are tiny.

### 4.2 Strict remaining ceilings

| Item | Count | Metric |
|---|---:|---|
| `ADD/SUB rD,rB,#imm → [rD]` address fold | **8** | strict: `rD` single-use, offset encodable; detail `HAL_DMA_Init` 1, `HAL_DMAEx_MultiBufferStart_IT` 2, `HAL_FLASHEx_OBGetConfig` 1, `HAL_RCC_OscConfig` 3, `HAL_RCC_GetOscConfig` 1 |
| `MOV rD,rB → [rD]` | 7 | mostly entry arg copies, an ABI account |
| `LSL rT,rI,#n → [rB,rT]` shifted index | **4** | all in `HAL_DMAEx_MultiBufferStart_IT` |
| In-block strict load CSE | **11** | same block, same base, no alias/volatile barrier |
| Same-function `.Llit` reloads | **35** | 380 loads / 321 symbols once, 16×2, 5×3, 3×4 |
| Single-use `MOV #imm` fold | **21** | mem_use 80, other 19, multi 17 not counted |
| **Total counted toward the bar** | **79** | 8 + 4 + 11 + 35 + 21 (excludes `MOV rD,rB` 7 and mem_use/other) |

79 < 200. Past counter-evidence: `-fopt-poolreload` same-value reload residency −64
(`docs/POOLRELOAD.md`), `-fopt-immreuse` static 35 → −17 (`docs/IMMREUSE.md`), S174 load-CSE
prototype −3 (`docs/STRUCTLINE.md`). **Not implemented; channel closed.**

## 5. Channel 3: ABI materialisation

### 5.1 Headroom (184 common functions, ark 5,673 vs arm 5,026)

| Item | ark | arm | Diff |
|---|---:|---:|---:|
| calls | 163 | 142 | +21 |
| Call-site `setup_insns` | 270 | 157 | **+113** |
| 　of which `LDR` / `MOV` / `ALU` / `imm` / `stack` | 58 / 69 / 95 / 38 / 10 | 33 / 56 / 24 / 20 / 24 | — |
| 　average per call / text share | 1.49 / 4.4% | 1.03 / 3.0% | — |
| 　calls with setup / ≥4 setup insns | 122 / 17 | 67 / 9 | — |
| Arg-side `arg_reg` / `arg_reg_src_dead` | 77 / 32 | 57 / 22 | +20 / +10 |
| Entry arg moves `prologue_param_mov` / `_notlive` | 61 / 12 | 51 / 5 | +10 / +7 |
| Return-side `ret_mov` | 54 | 33 | +21 |
| 　`ret_mov_keepable` / `ret_mov_dead` | 13 / 3 | 0 / 2 | +13 / +1 |
| 　`ret_str_sp` / `ret_spill_reload` | 2 / 1 | 0 / 0 | +2 / +1 |
| **Reclaimable total** | **63** | **29** | **+34** |

### 5.2 Epilogue-merge ceiling

Repeated clean epilogues in one function (`POP {...}` or `ADD sp,#n; POP {...}`), summed as
(copies − 1):

| | ark | arm |
|---|---:|---:|
| Functions | 212 | 186 |
| Epilogue-merge ceiling (sum of copies − 1) | **87** (29 functions) | 23 (21 functions) |
| Top functions | `HAL_RCC_OscConfig` 17, `HAL_DMAEx_MultiBufferStart_IT` 16 | — |

### 5.3 Verdict

Reclaimable 63 + epilogue 87 = **150 < 200** (the bulk of the 270 marshalling suffix is
"compute into a temporary then move", an S158 addressing/expression account, not double
counted). Historically S147 "keep r0–r3 across calls" measured **+3** (a regression), and
`-fopt-basekeep` fires 0 times on the current combo (`docs/BASEKEEP.md`). **Not implemented;
channel closed.**

## 6. Summary: how far this can catch up

| Channel | Strict/measured ceiling | Note |
|---|---:|---|
| Allocator (coalescable `MOV`) | **≤ 155** | plus 1 spilled value; S174 64-bit account already closed |
| Addressing modes | **≤ 79** | 8 + 11 + 35 + 4 + 21 |
| ABI materialisation | **≤ 150** | 63 + 87 (marshalling 270 belongs elsewhere) |
| **Optimistic union** | **≤ 303** | without overlap deduction; 6,156 − 303 = **5,853** (still 228 more than armcc, 1.041×) |
| Historical realisation | −60 / −64 / −20 / −17 / +19 | keep / poolreload / coal2 / immreuse / gvn const-norm |
| Full IR rewrite (S163) | 6,465–6,557 | 1.149×–1.166×; ceiling 380–472 still cannot beat armcc |

Conclusion: each of the three lines is below the 200 bar and even their union cannot reach
5,625; per the frozen criteria **none is implemented**, and this round closes "value-form
allocator / addressing modes / ABI materialisation" as a quantified residual account. Getting
closer to armcc needs a different materialisation/allocation model, not these three local
mechanisms (costs already quantified in S158/S162/S163).

## 7. Reproduction

```bash
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
unset PYTHONHOME PYTHONPATH
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
# Baseline assembly: COMBO flags over 95 TU into D:/AItools/tmp/s174/base_combo/*.s
# (H.insn_count verifies 6,156; armcc side D:/AItools/tmp/s159/asm_arm/*.s)
# All measurement scripts for this round live in D:/AItools/tmp/s175/ (temp, not committed):
#   census.py/census2.py/mn.py/memforms.py    family and access-shape tables
#   bounds.py/foldstrict.py/loose.py          MOV classes, address fold, in-block load CSE
#   movw.py/immfold.py                        MOVW/MOVT, single-use immediate fold
#   rmemit_stats.py/rmemit_spill.py           RMEMIT census and temporary nspill probe
#   abi2.py/abi4.py/abi_final.py              184 common-function ABI headroom and marshalling
#   epi.py/epibound.py                        PUSH/POP frames and epilogue-merge ceiling
```

## 8. Red lines and not done

- No compiler source changed and no switch added; the temporary `nspill` probe in
  `backend_arm.c` was restored from the whole-file backup `backend_arm.c.orig`,
  `git status --porcelain src/ include/` is empty, and `arkcc.exe` was rebuilt cleanly. Relative
  to `209dcb6` the tree only adds this document and the bilingual `DEBT`/`PHICOAL` entries.
- No user WIP files under `tests/` are touched; unrelated changes are not committed.
- Full `make test` was not run: no compiler source changed this round, so the "gates only after
  source changes" and "no full gate every batch" conventions apply; `OFF IS OFF` follows
  directly from unchanged source.
- Honest report: **armcc still not beaten** (6,156 / 5,625 = 1.094×, 531 more, +9.4%).
