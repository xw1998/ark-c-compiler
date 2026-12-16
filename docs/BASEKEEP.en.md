# S171: cross-call global-base residency (`-fopt-basekeep`) — Best 15 + fullir + mem2reg arm **6,491 (-112, -1.70%)**, Best 15 arm **6,847 (-90, -1.30%)**, below the 200 bar, off by default (opt-in); armcc still not beaten

**Conclusion**: in the value-form IR the same wide constant / global address / function
address / string address is materialised once per call or per basic block (`LDR rX, .Llit`,
`MOVW/MOVT` pairs, or per-site rebuilding of a shared address).  `-fopt-basekeep` groups those
definitions by key, takes the groups with the largest payback, gives each a **completely free**
callee-saved pool register (r4-r11) left unused by the allocator, turns the group's defining
instructions into NOPs, and materialises the constant once in the prologue after the `PUSH`, so
it survives every `BL` in the function.  Best 15 arm **6,937 → 6,847 instructions (-90, -1.30%)**,
bytes **276,870 → 275,590 (-1,280)**; Best 15 + fullir + mem2reg arm **6,603 → 6,491 (-112,
-1.70%)**, bytes **266,933 → 265,241 (-1,692)**; 12-switch recommended pipeline **7,172 → 7,119
(-53)**; best stack (`vregir+3addr+keep+coal2+immreuse+fullir+mem2reg`) **6,340 → 6,340 (0,
byte-identical)**.  The gain of **112 < 200 bar** keeps the switch off by default (opt-in).
**armcc `-O2` (5,625) is still not beaten**: Best 15 + fullir + mem2reg is 1.154x, best stack
**6,340 / 5,625 = 1.127x, 715 instructions over**.

| Metric | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TUs, `-O2`) | **6,937** insns / 276,870 bytes |
| Best 15 + `-fopt-basekeep` | **6,847** insns / 275,590 bytes (-90, -1,280 bytes) |
| Best 15 + fullir + mem2reg (off) | **6,603** insns / 266,933 bytes |
| plus `-fopt-basekeep` | **6,491** insns / 265,241 bytes (-112, -1,692 bytes) |
| 12-switch recommended pipeline | 7,172 → **7,119** (-53, -745 bytes) |
| Best stack | 6,340 → **6,340** (0, byte-identical) |
| **Largest net gain** | **-112 instructions (-1.70%), -1,692 bytes** |
| Changed units | Best 15: 11 / 95; fullir+mem2reg: 12 / 95; recommended: 10 / 95; stack: 0 |
| Growing units | **0** (all arms) |
| vs armcc `-O2` (5,625) | Best 15+basekeep 1.217x; fullir+mem2reg+basekeep 1.154x; best stack **1.127x** |
| Gap to armcc | best stack still **715 instructions (+12.7%)** over |
| Differential execution | 2 firing fixtures 175→162, 187→166 + 1 single-use byte-identical; same return value, 512-byte SRAM snapshot and sp |
| Default | **off** (`-fopt-basekeep` opt-in, `ARKCC_FEATURE_OPT_BASEKEEP` croppable; gain 112 below the 200 bar) |

## 1. What the pass does

`-fopt-basekeep` runs in `ark_rmemit_function` on the value-form RMIR (after the gbase decision,
before emission) only when `g_config.enable_opt_basekeep` is on, calling `rme_basekeep_pass`:

1. **When it runs**: the function is non-leaf (`!F->leaf`) and contains at least one `RM_CALL`;
   only cross-call residency pays for a callee-saved register.
2. **Candidates**: single-definition vregs (`multi[v] == 0`), not `skip[d]`, valid
   `defpos/lastuse`, whose defining instruction is:
   - `RM_MOVI` with a wide immediate (not encodable as a Thumb modified immediate, `> 0xFFFF`);
   - `RM_LEASYMBOL` (global address), `RM_LEAFUNC` (function address), `RM_LEASTR` (string
     address).
3. **Grouping by key**: vregs with one key form a group -- `RM_LEASYMBOL`/`RM_LEAFUNC` compare
   symbol names by `strcmp`, `RM_LEASTR`/`RM_MOVI` by value.  The value form often has one
   definition per call/branch side, each paying its own materialisation; merging them into one
   resident value is what saves.
4. **Cost model**: let `mat` be one materialisation cost (with `litpool` on, wide `MOVI` and
   `LEASYMBOL` cost 1, `LEAFUNC`/`LEASTR` cost 1; with `litpool` off, wide `MOVI`/`LEASYMBOL`
   cost 2).  Old cost per v:
   - `F->reg[v] >= 0` (already in a register): `mat`;
   - `F->spill[v] == -2 && F->rmop[v]` (address rebuilt per site): `uc[v] * mat`;
   - `F->spill[v] >= 0` (spill slot): `mat + 1 + uc[v]`.
   New cost is `mat + add`, where `add` sums the **constrained uses** `cc[v]` of every v in the
   group: a `RM_CALL` argument (`args[]`) or `RM_RET` return value still needs one `MOV` from
   the resident register into r0-r3.  Only groups with `oldsum > mat + add` are eligible; they
   are taken greedily in descending `oldsum - mat - add`.
5. **Register choice**: only a free slot `F->pool[j] > 3 && !(used & (1 << j))` (an r4-r11
   register unused in both `rme_used_mask` and `g_gb_slot`); **no existing value is evicted**.
   The prologue emits one `rme_bk_emit` per group after `rme_prologue` (PUSH) and after the gbase
   materialisation; the PUSH/POP save list widens automatically through `rme_used_mask_gb`.
6. **Rewrite**: for every v in a picked group set `F.reg[v] = slot`, `F.spill[v] = -1`, turn
   the defining instruction into `RM_NOP` and clear its operands; later emission reads the
   resident register directly.
7. **Limits**: at most 16 groups (`g_bk_items[16]`); stop when no slot is free or the gain
   drops to `<= 0`.

Difference from S141 `-fopt-gbase`: gbase keeps one data-window base and folds global accesses
into `[base, #off]`; basekeep is the value-form generalisation, keeping several arbitrary wide
constants/addresses at once without changing access shapes, only merging duplicate
materialisations into one prologue definition.

## 2. Soundness and boundaries

- **Value-form path only**: still `rme_*` → `rme_alloc` → `rme_emit`; with the switch off the
  pass is not even called, and output is byte-identical.
- **No eviction**: with no free callee-saved pool register the whole group is dropped; the
  allocator never falls back or spills more.
- **Single-definition groups**: a multiply-defined v is not a candidate, so no non-dominating
  definition is rewritten.
- **Call/return constrained uses counted**: `cc[v]` charges one `MOV` for a call argument or
  return value, removing the earlier +1 fake gain on main.c.
- **`cp_parse` long register-list truncation fix (scoped)**: while implementing this pass we
  found the pre-existing `cp_ins` operand buffer `char op[4][40]` truncated 10-register
  PUSH/POP lists (`{r4,...,r12,pc}` is 47 characters), lost `pc`, made `lv_ends_block` misjudge
  the return, and the live pass then deleted an early-exit `MOV r0,#1` (reproduced on
  `HAL_RCC_OscConfig`).  The buffer is now `op[4][96]`, but `cp_parse` only widens its operand
  window to 95 when `enable_opt_basekeep && g_bk_longlist`; `g_bk_longlist` is a file-level
  static cleared before each function parse, cleared at the start of `rme_basekeep_pass`, and
  set only when at least one group is picked.  Thus switch-off and non-matching functions parse
  byte-identically to before, and the existing 6,937 / 7,172 / 6,340 pins are untouched.
  **The truncation is a pre-existing latent miscompile and was not fixed globally** (a global
  widening changes several existing pinned texts); it only applies to functions basekeep hits,
  and a global fix should be evaluated separately.
- **OFF IS OFF**: Best 15 / fullir+mem2reg / recommended-12 / best-stack arms are byte-identical
  with and without `-fno-opt-basekeep` across all 95 units, pinning 6,937 / 6,603 / 7,172 / 6,340.

## 3. Implementation and switch

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_basekeep;` (`-fopt-basekeep`) |
| `src/config.c` | default `0`; parses `-fopt-basekeep` / `-fopt-basekeep=0/1` / `-fno-opt-basekeep` (short name `basekeep`); `ark_log` prints `opt_basekeep=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_BASEKEEP`: 0 in `STM32_MIN` or when `SSA_EMIT` is cropped, else 1 |
| `src/main.c` | when compiled to 0 refuses by name: `Fatal error: C3900U: -fopt-basekeep is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `g_bk_items/g_bk_n/g_bk_longlist`; `rme_bk_imm_wide`/`rme_bk_mat`/`rme_bk_same`/`rme_bk_emit`/`rme_basekeep_pass`; `ark_rmemit_function` calls the pass after gbase and emits per group after the prologue; `cp_ins` operand buffer 40→96 and conditional `cp_parse` widening |
| `Makefile` | `test-basekeep` target; wired into `test:` |
| `tests/run_basekeep_tests.py` | 5 gate groups (OFF IS OFF on four arms / pins and per-unit / function set / 2 firing + 1 declining fixture execution / cropped C3900U) |

## 4. Measurements

### 4.1 Best 15 arm per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `gpio.c` | 45 | 45 | 0 (text differs) |
| `main.c` | 88 | 86 | 2 |
| `stm32f4xx_hal.c` | 218 | 218 | 0 (text differs) |
| `stm32f4xx_hal_cortex.c` | 390 | 389 | 1 |
| `stm32f4xx_hal_flash.c` | 518 | 515 | 3 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 465 | 5 |
| `stm32f4xx_hal_pwr.c` | 185 | 183 | 2 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 158 | 3 |
| `stm32f4xx_hal_rcc.c` | 943 | 899 | 44 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 404 | 19 |
| `stm32f4xx_ll_utils.c` | 363 | 352 | 11 |
| **Total (95 TUs)** | **6,937** | **6,847** | **90** |

11 units change, none grows, the other 84 units are byte-identical; the function set of every
changed unit is unchanged.

### 4.2 Combined arms and recommended pipeline

| Arm | off | on | saved | bytes off → on |
|---|---:|---:|---:|---:|
| Best 15 | 6,937 | **6,847** | -90 | 276,870 → 275,590 (-1,280) |
| 12-switch recommended pipeline | 7,172 | **7,119** | -53 | 285,395 → 284,650 (-745) |
| Best 15 + fullir + mem2reg | 6,603 | **6,491** | -112 | 266,933 → 265,241 (-1,692) |
| Best stack | 6,340 | **6,340** | 0 | 261,705 → 261,705 (byte-identical) |

All arms gain 0-112 instructions, **below the 200 bar** → default off (opt-in), not added to the
recommended pipeline.  On the best stack the pass does not fire at all (addrkeep/3addr/keep/
coal2/immreuse already absorbed those duplicate materialisations).  The 12 changed units on
Best 15 + fullir + mem2reg are `gpio.c` 36→34, `main.c` 77→75, `stm32f4xx_hal.c` 218→218,
`cortex` 385→384, `exti` 261→260, `flash` 424→401, `flash_ex` 467→459, `pwr` 172→170,
`pwr_ex` 143→140, `rcc` 920→879, `rcc_ex` 411→393, `ll_utils` 363→352; none grows.  The `.s`
text bytes of `hal_pwr_ex.c` may rise slightly from the wider PUSH/POP list (Best 15 arm
8,004→8,034 while instructions 161→158), but total bytes still drop.

### 4.3 Differential execution

Same metric as previous rounds: both arms return the same value, leave the same 512-byte SRAM
snapshot, and sp equals the entry sp:

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `wide_const` | wide address constant repeated at call-separated sites | 175 | 162 | agree |
| `global_addr` | global array address (`RM_LEASYMBOL`) repeated across calls | 187 | 166 | agree |
| `single_use` (declining) | one use of a wide constant, does not pay back | 77 | 77 | byte-identical |

### 4.4 Switch semantics

- `OFF IS OFF`: all four arms (6,937, 6,603, 7,172, 6,340) are byte-identical without a flag
  and with `-fno-opt-basekeep` across the 95 units.
- Cropped build (`-DARKCC_FEATURE_OPT_BASEKEEP=0`): `-fopt-basekeep` is refused by name with
  `C3900U`; without the flag the output is byte-identical to the full build.

## 5. Why armcc is still ahead

1. **basekeep is worth only 90-112 instructions**: the value-form allocator and litpool already
   absorb most duplicate constants into one materialisation; what remains are cross-call,
   cross-branch duplicate definitions, and each resident constant also costs a callee-saved
   register plus PUSH/POP overhead.
2. **The best stack does not fire at all**: `vregir+3addr+keep+coal2+immreuse+fullir+mem2reg`
   already has text and value-layer retention, so none of its 6,340 instructions is reachable by
   basekeep.
3. **The remaining gap is structural**: address-taken locals, the 64-bit local in
   `HAL_RCC_GetSysClockFreq`, constant-pool reloads, and the MOV/LOAD shapes of the hottest
   functions `HAL_DMAEx_MultiBufferStart_IT`, `HAL_RCC_OscConfig`, `HAL_DMA_IRQHandler` need
   later structural work.
4. **The best arm is still 715 instructions (+12.7%) over**: 6,340 / 5,625 = 1.127x; beating
   armcc needs a larger structural change.

## 6. Reproduce

```bash
# gate (8-arm 95-TU comparison, differential execution and cropped build included)
make test-basekeep
# 8-arm measurement script (local temp directory)
python D:/AItools/tmp/s171/measure_bk.py
```

## 7. Conclusion

- `-fopt-basekeep` delivers cross-call global-base / wide-constant residency: value-form IR
  grouping by key, free callee-saved pool registers only, one prologue materialisation; Best 15
  **6,937 → 6,847 (-90, -1.30%)**, Best 15 + fullir + mem2reg **6,603 → 6,491 (-112, -1.70%)**,
  recommended pipeline **7,172 → 7,119 (-53)**, best stack 6,340 unchanged.
- Gain 112 < 200 bar → **off by default (opt-in)**; `OFF IS OFF` byte-for-byte, cropped build
  refuses by name (C3900U), gate `test-basekeep` all green.
- **armcc still not beaten**: best stack 6,340 / 5,625 = **1.127x**, **715 instructions
  (+12.7%)** over; Best 15 + fullir + mem2reg + basekeep 1.154x, recommended pipeline 1.266x.
