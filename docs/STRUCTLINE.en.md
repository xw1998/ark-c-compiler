# S174: structural-line pre-registration and ceiling measurement — remaining stack-machine functions, hot value-form functions (`HAL_DMA_IRQHandler` / `HAL_RCC_OscConfig`), load-CSE prototype

**Bottom line**: this round first corrects a premise — the "remaining 8 stack-machine functions"
from S155 have already been absorbed into the value form by S169 `-fopt-fullir` (IRQ / indirect
call / 64-bit subset) and S170 `-fopt-mem2reg`.  A sweep of all 95 TUs with
`ARKCC_RMEMIT_STATS=1` leaves exactly **one** `rmemit left`:
`stm32f4xx_hal_rcc.c:HAL_RCC_GetSysClockFreq` (`ir=113 rmir=0 why=64-bit`, 79 instructions).
`HAL_DMA_IRQHandler` and `HAL_RCC_OscConfig` have long been value form (`rmemit taken`), so the
structural line is not about "bringing them into the value form" but about the residual
structural gap inside the value form: a design for the last 64-bit stack-machine function and
load-CSE / addressing quality in hot value-form functions.

Criteria were frozen first (§2, unchanged from S139–S173), then measured:

- **Option A (64-bit value form)**: affects only `HAL_RCC_GetSysClockFreq`; the itemised ceiling is
  **≤ 23 instructions** (4 dead initial stores + 15 `sp` frame/slot ops + ~8 helper shuffle moves;
  conservative 15–23), far below the 200 bar → **not implemented**; only the design, ceiling and
  historical counter-evidence (S152 mixed 64-bit made this function 84→109) are recorded.
- **Option B (load-CSE prototype)**: reusing S139 `-fopt-gvn` opt-in, a temporary prototype in
  `rme_gvn` / `rme_gvn_loads` (constant-valued operand normalisation, volatile *load* does not
  kill, post-GVN `rme_dce`) gave corpus **6,156 → 6,153 (−3)**, `HAL_DMA_IRQHandler`
  **240 → 237 (−3)**, `HAL_RCC_OscConfig` **414 → 421 (+7, worse)**.  Far below 200 → **not
  integrated; source fully reverted** (no new switch, `OFF IS OFF` holds byte-for-byte).
- **How much can this line catch up**: current best combo 6,156 / armcc 5,625 = **1.094×
  (+531 instructions)**; the whole structural line ceiling is ≈ 3 + 23 = **26 instructions
  (~5% of the gap)**; even taking all of it lands at ~6,130 (still 1.090×, ~505 behind) →
  **the structural line is closed**; the gap lives in register pressure, addressing modes and ABI
  materialisation inside the value form, not in "remaining stack functions" or "hot functions
  not yet value form".

| Quantity | Value |
|---|---:|
| Current best combo (post-S173, stack, 95 TU, `-O2`) | **6,156 insns** / 257,636 bytes (with `-fopt-poolreload`) |
| armcc `-O2` 5,625 (incl. 468 helper-body insns) | **5,625** |
| Ratio / gap | **1.094×** / **+531 (+9.4%)** |
| Value-form census (`ARKCC_RMEMIT_STATS`) | **taken 211 / left 1 / why=64-bit** |
| Option A ceiling (one function) | ≤ **23** (conservative 15–23), **not implemented** |
| Option B measured (whole corpus) | **−3** (6,156→6,153), **not integrated, reverted** |
| Structural-line total ceiling | ≤ **26** (~5% of gap), **below the 200 bar** |
| Growing units (Option B prototype) | `stm32f4xx_hal_exti.c` **+15**, `stm32f4xx_hal_rcc.c` +1 (net still −3) |
| Default / source state | No new switch; prototype reverted to the `02cbe3d` tree |

## 1. Fact check: not 8 stack-machine functions remain

S155 (`docs/RMECOV.md`) counted 8 stack-machine functions by `MOV r6, sp`, including
`HAL_DMA_IRQHandler` and the IRQ / 64-bit functions.  After S169 `-fopt-fullir` admitted IRQ,
indirect calls and mixed 64-bit values, and S170 moved `rme_slotize` earlier, on the S173 best combo:

- **No function in the corpus has a `MOV r6, sp` stack frame** (per-TU asm grep = 0);
- `ARKCC_RMEMIT_STATS=1` over 95 TU: `taken 211 / left 1`; the only `left` is
  `HAL_RCC_GetSysClockFreq`, `why=64-bit` (`IR_64BINARY aux=0x111` 64-bit mul, `aux=0x112`
  64-bit div and `TRUNC 32`; the `:64BINARY` branch of `ark_rmir_build` admits only constant
  `TOK_SHR`);
- `HAL_DMA_IRQHandler` and `HAL_RCC_OscConfig` are both `rmemit taken` — already value form.

| Function (S173 best combo) | Now | armcc | Gap | Form |
|---|---:|---:|---:|---|
| `HAL_DMA_IRQHandler` | 240 | 171 | +69 | value form (`rmemit taken`) |
| `HAL_RCC_OscConfig` | 414 | 336 | +78 | value form (`rmemit taken`) |
| `HAL_RCC_GetSysClockFreq` | 79 | — | — | stack machine (`rmemit left why=64-bit`) |

## 2. Frozen criteria (pre-registered before implementation)

Any structural pass / change enters the recommended pipeline only if all hold (as in S139–S173):

1. **Gain bar**: net corpus saving **> 200 instructions** across 95 TU; ≤ 200 and > 0 → off by
   default opt-in or honestly not implemented; ≤ 0 → record negative result and revert.
2. **OFF IS OFF**: with the switch off, all 95 TU outputs are **byte-identical** to baseline.
3. **No growth**: no unit may grow (per-unit pinned counts).
4. **Semantics**: differential execution (ARM interpreter) return value, 512-byte SRAM snapshot
   and `sp` identical; fall back to the stack machine per function on failure.
5. **Croppable**: new switches gated by `ARKCC_FEATURE_OPT_*`; when compiled out, refused by name
   with `C3900U`.
6. **No inflation**: gains < 200 or not beating armcc must be stated; no inferring from old numbers.
7. **Baseline**: S173 best combo 6,156 (`COMBO = BEST15 + vregir/3addr/keep/coal2/immreuse/fullir/mem2reg/poolreload/cmpbase`).

## 3. Option A: moving the last 64-bit stack-machine function into value form

### 3.1 Design

Extend `ark_rmir_build` / `rme_eligible` for 64-bit value-form IR:

- `IR_64BINARY` `TOK_MUL` / `TOK_DIV` / `TOK_MOD` (`aux=0x111/0x112`) map to a pair of 32-bit
  vregs (lo/hi) plus helper call sequences `__aeabi_lmul` (2-word in → 2-word out) and
  `__aeabi_uldivmod` (4-word in lo/hi/d0/d1 → `{quot_lo, quot_hi, rem_lo, rem_hi}`; this function
  only uses `r0` quot_lo); `TRUNC 32` takes lo;
- 64-bit local slots (`IR_AUX_SLOT64`) need splitting into two 32-bit values (or a slot pair) on
  the `mem2reg` path;
- helper call ABI layout in `r0..r3` and returns in `r0/r1` must be counted in `RM_CALL` `args`
  via `rm_call_words`; double-word returns claim the `(val >> 32) & 1` bit (currently rejected
  outright in `IR_CALL`).

### 3.2 Itemised ceiling

Current `HAL_RCC_GetSysClockFreq` (79 instructions), value-form-relevant items:

| Item | Count | Note |
|---|---:|---|
| Dead initialisation `MOV r0,#0; STR [sp,#8/#16/#24]` | 4 | three locals never read before overwrite |
| `sp` frame/slots (incl. `SUB/ADD sp,#36` and 3 stores + 3 loads) | 15 | 8 `STR r0`, 2 `STR r11`, 3 `LDR`, 1 `SUB`, 1 `ADD`; value form can drop slots/frame (some spills may remain) |
| Helper shuffle moves `MOV r5,r0; MOV r7,r1` + reload `MOV r0,r5; MOV r1,r7` | 8 | 2 helper sites × 4 moves; `__aeabi_lmul` already returns `r0/r1` usable as the next call's args |
| **Total ceiling** | **≤ 23 (conservative 15–23)** | one function only, two orders below the 200 bar |

Historical counter-evidence: S152 (`docs/RMIR64.md`) implemented mixed 64-bit value form for
**−79** corpus-wide, but this function regressed **84 → 109 (+25)** because of helper ABI
expansion and was reverted.  The model-completion cost exceeds this function's saving → **not
implemented**.

## 4. Option B: load-CSE prototype in hot value-form functions

### 4.1 Current shape

- `HAL_DMA_IRQHandler` (240): `LDR 77 / MOV 30 / STR 23 / AND 15 / CBZ 14 / LSL 11 / ORR 11 /
  CMP 10`; **8** callback call sites of the form
  `LDR r0,[r4,#off]; CBZ r0,L; LDR r12,[r4,#off]; MOV r0,r4; ORR r12,r12,#1; BLX r12` — the
  second field load repeats the first address; static same-block duplicate field loads (base
  unchanged): **8**.
- `HAL_RCC_OscConfig` (414): `LDR 89 / MOV 35 / CMP 34 / AND 28 / B 25 / STR 25 / BL 24`; the
  repeated loads (`[r11,#0]`×16, `[r2,#0]`×10, ...) are almost all `IR_AUX_VOLATILE` MMIO
  `RCC->CR/CFGR/PLLCFGR` accesses that C semantics forbid merging; static same-block duplicate
  field loads: **0**.

### 4.2 Prototype change (temporary, reverted)

In `src/backend/arm/backend_arm.c` (CRLF, whole-file backup first), reusing existing opt-in
`-fopt-gvn`:

1. `rme_gvn` / `rme_gvn_loads` build an `RM_MOVI` constant table; `rme_gv_veq` compares constant
   operands by **value** instead of vreg id (fixes cross-block `ALU(base, #off)` and `LOADIDX`
   index constants having distinct vregs per block, so `rme_gv_lsame` never matched);
2. `rme_gv_kmask`: `IR_AUX_VOLATILE` counts as a kill only for writes
   (`RM_STORE*`/`RM_CALL`/`RM_BFLDS`); volatile **reads** no longer kill non-volatile loads
   (volatile loads are already excluded from `rme_gv_lcand`);
3. run `rme_dce` once after `rme_gvn`/`rme_gvn_loads` (dead `MOVI`s left by folded loads).

### 4.3 Measurements (95 TU, best combo ± `-fopt-gvn`)

| Arm | Corpus insns | vs S173 baseline | `HAL_DMA_IRQHandler` | `HAL_RCC_OscConfig` | `HAL_RCC_GetSysClockFreq` |
|---|---:|---:|---:|---:|---:|
| S173 baseline `COMBO` | **6,156** | — | 240 | 414 | 79 |
| Prototype `COMBO` (no gvn; const-norm + DCE only) | 6,175 | **+19** | 240 | 425 (+11) | 79 |
| Prototype `COMBO + -fopt-gvn` | **6,153** | **−3** | **237 (−3)** | **421 (+7)** | 79 |

Why only −3:

- DMA's 8 callback double loads are indeed folded (second `LDR r12,[r4,#off]` becomes
  `MOV r12,r0`), exactly offset by 8 moves; plus residual index constants (`MOV r1,#17`) and
  longer cross-block live ranges → net **−3**.
- On OscConfig, cross-block load folding stretches addresses/values across arms and raises
  register pressure → **+7**.
- Constant normalisation alone in `rme_gvn` (no gvn) already costs **+19** (`hal_exti` +15,
  `hal_rcc` +9, `hal_dma` +6): cross-block sharing extends live ranges more than it saves.

### 4.4 Verdict

Prototype best **−3 < 200**, with growing units → per §2 **not integrated**, source and config
fully reverted; no new `-fopt-*` switch, nothing added to the `make test` aggregate gate.

## 5. "How much can we catch up" summary

| Structural channel | Measured / ceiling | Basis |
|---|---:|---|
| Option B load CSE + constant norm (corpus) | **−3 (measured)** | §4.3 |
| Option A last 64-bit stack-machine function | **≤ −23 (estimate)** | §3.2 |
| Migration of the old 8 stack-machine functions | **already delivered (S169/S170)** | §1 |
| Register pressure / addressing / ABI materialisation in value form | not reachable by a structural pass; needs allocator rework | S156/S158/S162 |
| **Structural-line total** | **≤ ~26** | 6,156 → ~6,130 (1.090×, still ~505 behind) |

Conclusion: **the structural line has hit its boundary**; closing in on armcc 5,625 requires deep
allocator / addressing-mode / ABI materialisation work inside the value form (quantified in
S156/S158/S162), not more stack-machine migration or load CSE.

## 6. Reproduction

```bash
# Baseline (best combo, nine opt-in flags)
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
unset PYTHONHOME PYTHONPATH
# Measurement: tests/run_chainfold_tests.py corpus_units()/insn_count()
# Function count: non-.loc/.cfi instruction lines between label and .size
# Form census: ARKCC_RMEMIT_STATS=1 arkcc.exe <flags> -S <tu.c>, count rmemit taken/left
```

## 7. Red lines and non-actions

- No user WIP files under `tests/` touched; no unrelated changes committed.
- Option A not implemented; no new switches; the tree changes relative to `02cbe3d` are only this
  doc pair plus the bilingual `docs/DEBT.*` / `docs/PHICOAL.*` records.
- Full `make test` not run: no compiler source changed this round (prototype reverted), so the
  "gate on change" and "no per-batch full gate" rules apply; `OFF IS OFF` is guaranteed by exact
  source revert.
- Reported honestly: **armcc still not beaten** (6,156 / 5,625 = 1.094×).
