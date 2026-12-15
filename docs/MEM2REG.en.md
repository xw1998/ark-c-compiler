# S170: mem2reg-level locals (`-fopt-mem2reg`) — Best 15 + fullir arm **6,603 (-112, -1.67%)**, below the 200 bar, off by default (opt-in); armcc still not beaten

**Conclusion**: The value-form IR rewrite of S167-S169 already puts most functions through
RMIR + the global allocator, but two classes of ordinary C locals were still locked out:
**non-address-taken `volatile` locals**, and **negative slot operands** (before
`rme_slotize` renames them, the operand still holds the old slot number, so the shape check
declined the whole function back to the stack machine).  `-fopt-mem2reg` does only these
two things: promote non-address-taken volatile local slots to registers, and run
`rme_slotize` before `rme_eligible`.  On the Best 15 + fullir arm the corpus goes
**6,715 → 6,603 instructions (-112, -1.67%)**, bytes **269,958 → 266,933 (-3,025)**.
The gain is **112 < the 200 bar**, so by rule the switch stays off by default (opt-in) and
does not enter the recommended pipeline.  Stacked with
`vregir+3addr+keep+coal2+immreuse+fullir`, the best arm goes **6,443 → 6,340** (-103), but
**armcc `-O2` (5,625) is still not beaten**: 6,340 / 5,625 = **1.127x**, 715 instructions
more.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TUs, `-O2`) | **6,937** insns / 276,870 bytes |
| Best 15 + `-fopt-fullir` (off baseline) | **6,715** insns / 269,958 bytes |
| Above + `-fopt-mem2reg` | **6,603** insns / 266,933 bytes |
| **Net gain (Best 15 + fullir arm)** | **-112 insns (-1.67%), -3,025 bytes** |
| `-fopt-mem2reg` alone (Best 15 arm) | 6,937 → **6,866** (-71) |
| 12-switch recommended pipeline + fullir | 6,971 → **6,895** (-76) |
| Best stack `vregir+3addr+keep+coal2+immreuse+fullir` | 6,443 → **6,340** (-103) |
| Units changed (Best 15 + fullir off→on) | **10 / 95** (other 85 byte-identical), none grows |
| rmemit coverage | **211 / 212** functions enter the value form (only `HAL_RCC_GetSysClockFreq` declined for 64-bit) |
| vs armcc `-O2` (5,625) | Best 15+fullir+mem2reg 1.174x; recommended pipeline 1.226x; best stack **1.127x** |
| Distance to armcc | best stack still **715 instructions more (+12.7%)** |
| Differential execution | 4 firing fixtures 70→59 / 83→82 / 72→68 / 118→115 + 1 declining byte-identical; same return value, 512-byte SRAM snapshot, sp |
| Default | **off** (`-fopt-mem2reg` opt-in, `ARKCC_FEATURE_OPT_MEM2REG` croppable; gain 112 below the 200 bar) |

## 1. What the pass does

`-fopt-mem2reg` introduces no new IR form; it relaxes two admission points in the
value-form path, all gated by `g_config.enable_opt_mem2reg` (byte-identical when off).

1. **Promote non-address-taken `volatile` local slots**:
   - the `IR_AUX_VOLATILE` refusal in `ark_rmir_slot_ok` applies only when the switch is off
     (`COMPLEX` / `SLOT64` still refused);
   - the `IR_AUX_VOLATILE` guards on `IR_PUSH_VAR` and `IR_STORE` in `rm_plan_step` likewise
     apply only when off.
   - Semantics: the local volatile object's address is never taken, so no outside code or
     hardware can observe it; other passes (`rme_dce`, etc.) may delete dead writes to it
     (it is a local object).  **Peripheral volatile reads are not touched**: `IR_LOAD_IDX`
     with `IR_AUX_VOLATILE` (e.g. `LDR r12,[r0]` in `HAL_PWR_EnableBkUpAccess`) stays on
     memory; volatile globals stay in memory too.
2. **Run `rme_slotize` before `rme_eligible`**: when the switch is on, both the valform
   branch and the else branch of `ark_rmemit_function` call `rme_slotize` then
   `rme_eligible` (the original order is kept when off).  Negative slot operands (snapshots
   about to be renamed) used to be refused whole-function by `call_argneg` / `store_srcneg`
   / `idx_srcneg`; renaming first admits those functions.  Negative slots that slotize cannot
   rewrite remain in negatives and are still refused by `rme_eligible`.

## 2. Legality and boundaries

- **Value-form path only**: still `rme_*` → `rme_alloc` → `rme_emit`; on refusal the caller
  falls back to the stack machine.
- **Address-taken locals are not promoted**: `ARKCC_RMIR_SLOTDBG` leaves only 8
  `addr-taken` slots (`SystemClock_Config` s0/s1/s12/s13, `MX_GPIO_Init` s0/s1,
  `HAL_RCC_MCOConfig` s6/s7; local structs passed by pointer); SROA / copy-in-out is out of
  scope for this round.
- **64-bit locals stay refused**: `HAL_RCC_GetSysClockFreq` has `64BINARY` + `PUSH_VAR pllm`
  + `POP` + `TRUNC 32` and is declined by `rme_eligible` as 64-bit (the only gap in rmemit
  212→211).
- **w==4 signedness relaxation was tried and reverted (negative result)**: w==4 signedness is
  an empty constraint in principle, but relaxing it made the value shape of `HAL_GPIO_Init` /
  `HAL_GPIO_DeInit` worse and `bot2` fell back to the stack machine, ending about 40
  instructions worse than the volatile change alone (Best 15 + fullir: vol+reorder 6,603 vs
  6,643 with signedness).  The code keeps the original signedness check.
- **OFF IS OFF**: default 0; both the Best 15 and Best 15+fullir arms are byte-identical
  across all 95 units with and without `-fno-opt-mem2reg`.

## 3. Implementation and switch

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_mem2reg;` (`-fopt-mem2reg`) |
| `src/config.c` | default `0`; parse `-fopt-mem2reg` / `-fopt-mem2reg=0/1` / `-fno-opt-mem2reg` (short name `mem2reg`); `ark_log` prints `opt_mem2reg=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_MEM2REG`: 0 for `STM32_MIN` profile or when `SSA_EMIT` is cropped, else 1 |
| `src/main.c` | when compiled to 0, refuses by name: `Fatal error: C3900U: -fopt-mem2reg is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `IR_AUX_VOLATILE` gate in `ark_rmir_slot_ok`; `IR_PUSH_VAR`/`IR_STORE` gate in `rm_plan_step`; `rme_slotize`/`rme_eligible` order in both branches of `ark_rmemit_function` |
| `Makefile` | `test-mem2reg` target, wired into the `test:` aggregate |
| `tests/run_mem2reg_tests.py` | 5 check groups (OFF IS OFF both arms / pinned totals / 10 units / function set / 4 firing + 1 declining differential fixtures / cropped build C3900U) |

## 4. Measurements

### 4.1 Best 15 + fullir arm per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `gpio.c` | 45 | 36 | 9 |
| `main.c` | 88 | 77 | 11 |
| `stm32f4xx_hal_dma.c` | 932 | 931 | 1 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 467 | 3 |
| `stm32f4xx_hal_gpio.c` | 444 | 423 | 21 |
| `stm32f4xx_hal_msp.c` | 22 | 11 | 11 |
| `stm32f4xx_hal_pwr.c` | 180 | 172 | 8 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 143 | 18 |
| `stm32f4xx_hal_rcc.c` | 938 | 920 | 18 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 411 | 12 |
| **Total (95 TUs)** | **6,715** | **6,603** | **112** |

10 units change, none grows, the other 85 are byte-identical; function sets unchanged.

### 4.2 Combined arms and recommended pipeline

| Arm | Insns | Delta |
|---|---:|---:|
| Best 15 arm | 6,937 | — |
| + `-fopt-mem2reg` | **6,866** | **-71** |
| Best 15 + `-fopt-fullir` | 6,715 | — |
| + `-fopt-mem2reg` | **6,603** | **-112** |
| 12-switch recommended pipeline + `-fopt-fullir` | 6,971 | — |
| + `-fopt-mem2reg` | **6,895** | **-76** |
| `vregir+3addr+keep+coal2+immreuse+fullir` | 6,443 | — |
| + `-fopt-mem2reg` | **6,340** | **-103** |

All arms land at 71-112 instructions, **below the 200 bar** → off by default (opt-in).

### 4.3 Differential execution

Same metric as previous rounds (same return value + same 512-byte SRAM snapshot + same sp):

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `vol_local` | non-address-taken `volatile u32 t` | 70 | 59 | agree |
| `idx_a` | indexed source negative slot (`idx_srcneg`) | 83 | 82 | agree |
| `call_b` | stored value negative slot (`store_srcneg`) | 72 | 68 | agree |
| `call_arg` | call argument negative slot (`call_argneg`) | 118 | 115 | agree |
| `addr_taken` (declined) | address-taken local struct | 64 | 64 | byte-identical |

### 4.4 Switch semantics

- `OFF IS OFF`: all 95 units byte-identical with and without `-fno-opt-mem2reg` on both the
  Best 15 arm (6,937 / 276,870) and Best 15 + fullir arm (6,715 / 269,958).
- Cropped build (`-DARKCC_FEATURE_OPT_MEM2REG=0`): `-fopt-mem2reg` is refused by name (C3900U);
  without the flag the output matches the full build byte for byte.

## 5. Why armcc is still ahead

1. **The mem2reg-level local gain is only 112 instructions**: over 90% of functions were
   already allocated in registers by the S167-S169 value-form IR; only non-address-taken
   volatile slots and a few negative-slot operands were left.
2. **The remaining gap is structural**: address-taken locals (8 slots), the 64-bit locals in
   `HAL_RCC_GetSysClockFreq`, cross-call global base residency, constant-pool reloads, and
   the MOV/LOAD shapes of the hottest `HAL_DMAEx_MultiBufferStart_IT`, `HAL_RCC_OscConfig`
   and `HAL_DMA_IRQHandler` need the next structural round.
3. **Best arm still 715 instructions more (+12.7%)**: 6,340 / 5,625 = 1.127x.

## 6. Reproduce

```bash
python -X utf8 D:/AItools/tmp/s163/arm.py s170_base
python -X utf8 D:/AItools/tmp/s163/arm.py s170_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s163/arm.py s170_fullmem -fopt-fullir -fopt-mem2reg
python -X utf8 D:/AItools/tmp/s167/m12.py s170_rec12_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s167/m12.py s170_rec12_fullmem -fopt-fullir -fopt-mem2reg
make test-mem2reg
```

## 7. Conclusion

- `-fopt-mem2reg` delivers mem2reg-level locals: non-address-taken volatile local slots are
  promoted and `rme_slotize` runs before `rme_eligible`; Best 15 + fullir **6,715 → 6,603
  (-112, -1.67%)**, bytes **269,958 → 266,933 (-3,025)**.
- Gain 112 < 200 bar → **off by default (opt-in)**; `OFF IS OFF` holds byte for byte, the
  cropped build refuses the switch by name (C3900U), and `test-mem2reg` is green.
- **armcc is still not beaten**: best stack 6,340 / 5,625 = **1.127x**, 715 instructions more
  (+12.7%); Best 15 + fullir + mem2reg 1.174x, recommended pipeline 1.226x.
