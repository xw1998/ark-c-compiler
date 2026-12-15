# S169: full-coverage value-form IR rewrite (`-fopt-fullir`) — Best 15 arm **6,715 (-222, -3.20%)**, clears the 200 bar; still short of armcc (1,090 behind)

**Conclusion**: S168's `-fopt-vregir` already covered most functions with the value-form
three-address RMIR, but a whole class of functions was still refused whole by `rme_eligible`
and fell back to the stack machine: **interrupt handlers (`is_irq`)**, **indirect calls
(`BLX r12`)** and **functions with 64-bit values**.  This round's `-fopt-fullir` adds those
three into the same RMIR + global linear-scan allocator (`rme_alloc`) pipeline: IRQ
functions are admitted along their `EXC_RETURN` path, indirect calls carry the callee as
`args[0]` (parked in r12, Thumb bit set, `BLX r12`), and 64-bit values are represented as
**pairs of two 32-bit vregs (lo, hi)** without adding a new RMIR opcode.

On the 95 TU / Best 15 arm baseline of 6,937 instructions, `-fopt-fullir` alone lands at
**6,715 instructions / 269,958 bytes, net -222 (-3.20%)**, **the first Best 15 result to
clear the 200-instruction bar with 222** (the 12-switch recommended pipeline also clears it:
7,172 → 6,971, -201).  Stacked with `vregir+3addr+keep+coal2+immreuse` it reaches **6,443
(-234)**.  But **armcc `-O2` is still not beaten**: all 8 switches 6,443 / 5,625 = **1.145x**,
still **818 instructions** ahead.

| Measure | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TU, `-O2`) | **6,937** instructions / 276,870 bytes |
| `-fopt-fullir` (Best 15 arm) | **6,715** instructions / 269,958 bytes |
| **Net gain (Best 15 arm)** | **-222 instructions (-3.20%), -6,912 bytes** |
| Changed units (vs baseline) | **9 / 95** (the other 86 byte-identical), none grows |
| `vregir + 3addr + keep + coal2 + immreuse` (no fullir) | 6,677 instructions / 271,741 bytes |
| above + `-fopt-fullir` | **6,443** instructions / 264,528 bytes (-234) |
| 12-switch recommended pipeline | 7,172 → **6,971** (-201, -2.80%); + `-fopt-vregir` 7,000 → **6,781** (-219) |
| vs armcc `-O2` (5,625 instructions) | Best 15 single switch 1.194x; all 8 switches **6,443 = 1.145x**; recommended pipeline 6,971 = 1.239x |
| Gap to armcc | all 8 switches still **818 instructions (+14.5%)** ahead |
| Differential execution | 5 firing fixtures 285→269 / 219→200 / 87→82 / 87→85 / 59→58 + 1 declining fixture byte-identical; return value, 512-byte SRAM snapshot and sp agree |
| Default | **off** (`-fopt-fullir` opt-in, croppable via `ARKCC_FEATURE_OPT_FULLIR`; at -222 on Best 15 and -201 on the recommended pipeline it clears the 200 bar and qualifies as a recommended-pipeline candidate, but the switch default stays 0) |

## 1. What this pass does

`-fopt-fullir` introduces no new intermediate form: the IR still becomes value-form
three-address RMIR and is still allocated by the global linear-scan allocator (`rme_alloc`)
from S168.  It **admits the three refused function classes and adds pair-vreg representation
for 64-bit values**.  Every behaviour is gated on `g_config.enable_opt_fullir`; with the
switch off the output is byte-identical.

1. **Interrupt handlers (`is_irq`) admitted**: the `f->is_irq && !fullir` refusal in
   `rme_eligible` is opened by the switch.  Every M-profile return goes through the
   `EXC_RETURN` value in lr, and both epilogues (leaf `BX lr`, non-leaf `POP {..., pc}`)
   branch exactly that path; the prologue's save/restore of lr is harmless (gate fixture
   `irq_body` 59→58 verifies equal return value and SRAM snapshot).
2. **Indirect calls admitted**: `name[0]=='?'` on `RM_CALL` marks an indirect call; the
   callee is `args[0]` and real arguments start at `args[1]`, parked in r12 with the Thumb
   bit set and called via `BLX r12`.  A **void indirect call** is followed by an `IR_POP`
   from irgen, so the value form keeps one word of return placeholder too, matching the
   stack machine.
3. **64-bit values = pairs of 32-bit vregs (lo, hi)**:
   - **64-bit parameters (`IR_GETARG` width 8)**: `rm_getarg_aren` recomputes the AAPCS
     register pairing from `param_types` (`aapcs_assign` gives map/soff; an 8-byte argument
     aligns to an even register, ncrn odd → +1; the low 8 bits of `aux` are a word-slot key,
     **not the argument index**), emits two `RM_PARAM` and pushes two words.  In
     `HAL_FLASH_Program`, `Data` (uint64) lands in r2:r3 after `address` takes r0.
   - **64-bit stack slots (`IR_PUSH_VAR` / `IR_STORE` width 8)**: push/clear a word pair;
     `IR_STORE` width 8 refuses the whole pair (not needed by this round's target functions).
   - **64-bit call arguments (`IR_CALL`)**: `rm_call_words` counts 2/1 words from the argmask
     bits of `aux` (refusing float/double bits and `aux2 != 0`), `rm_call_home` produces the
     word→physical-register home table (with even alignment) and refuses calls beyond r3.
   - **Constant 64-bit right shifts (`IR_64BINARY` SHR)**: only when the shift amount can be
     evaluated by `rm_const_eval` (through `RM_MOVI`/unary/binary pure ALU, depth limit 12)
     and `bh==0 && 0<=ksh<=63`; decomposed into 32-bit vreg-pair sequences: `k=0` emits
     nothing; `k=32` special-cases `lo=ahi`, `hi=0` or `ASR #31`; `1..31` gives
     `(alo LSR k)|(ahi LSL 32-k)` and `ahi SHR`; `33..63` gives `ahi SHR(s)` and `0/ASR #31`.
     Unsigned shifts use `LSR`, signed use `rm_ashr32` (arithmetic right shift).
   - `IR_CDECL64` is a no-op under fullir; `IR_64BINARY` is removed from the old `RM_R_64`
     refusal group.
4. **Capacity raised on demand**: `ark_rmemit_function` capacity multiplier
   `code_count * (fullir ? 8 : 3) + 16 + plan.nstores`; `ark_rmir_census` uses
   `(fullir ? 8 : 2)` (also gated).

## 2. Legality and boundaries

- **Value-form path only**: still `rme_*` → `rme_alloc` → `rme_emit`; under fullir `RM_CALL`
  argument count is `nargs <= 8` and must fit r0–r3 per `rm_call_home`.
- **64-bit boundaries (explicitly not done this round)**: `IR_64BINARY` supports constant `SHR`
  only; no ADD/SUB/MUL/DIV/MOD/BAND/BOR/BXOR; no 64-bit return value (`ret_type` LLONG is
  still refused by `rme_eligible`); no float/double; `IR_STORE` w8 still refused;
  `IR_PUSH_VAR`/`IR_GETARG` support width 8 only (w>8 still refused); mixed register
  cases beyond 4 words are refused by `rm_call_words`/`rm_call_home`.
- **Indirect call**: callee parked in r12 with Thumb bit or'd 1; void indirect calls keep a
  one-word stack placeholder.
- **Conservative give-up**: any failed check in `rme_eligible` or RMIR build returns a
  refusal and the caller falls back to the stack machine.
- **OFF IS OFF**: all new behaviour, including the capacity multipliers and the signed SHR fix
  in `sse_const_alu`, is enabled only when `enable_opt_fullir` is true; with the default off,
  all 95 TUs are byte-identical to HEAD.

## 3. Implementation and switch

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_fullir;` (`-fopt-fullir`) |
| `src/config.c` | default `0`; parses `-fopt-fullir` / `-fopt-fullir=0/1` / `-fno-opt-fullir` (short `fullir`); `ark_log` prints `opt_fullir=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_FULLIR`: 0 when `STM32_MIN` profile or `SSA_EMIT` is cropped, else 1 |
| `src/main.c` | when compiled out, refuses by name: `Fatal error: C3900U: -fopt-fullir is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | added `rm_call_words`, `rm_call_home`, `rm_ashr32`, `rm_const_eval`, `rm_getarg_aren`; `rm_plan_step` takes `ncode` and handles 64-bit push/store/getarg/call; `ark_rmir_slot_ok` w8 branch; `ark_rmir_build` w8 construction, indirect call flattening, constant-SHR decomposition for `IR_64BINARY`; `rme_eligible` admits IRQ/LLONG params/indirect calls; `rme_arghint` and `RM_CALL` emission use the home table; `sse_const_alu` signed SHR; capacity 8× |
| `Makefile` | `test-fullir` target; hooked into the `test:` aggregate |
| `tests/run_fullir_tests.py` | 5 gate groups (OFF IS OFF / pinned totals / 9 per-unit pins / function set / 5 firing + 1 declining differential-execution fixtures / cropped build C3900U) |

Helpers: `rm_call_words`, `rm_call_home`, `rm_ashr32`, `rm_const_eval`, `rm_getarg_aren`.

## 4. Measurements

### 4.1 Best 15 arm per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `main.c` | 88 | 88 | 0 (text changes) |
| `stm32f4xx_hal_cortex.c` | 390 | 385 | 5 |
| `stm32f4xx_hal_dma.c` | 1015 | 932 | 83 |
| `stm32f4xx_hal_exti.c` | 270 | 261 | 9 |
| `stm32f4xx_hal_flash.c` | 518 | 424 | 94 |
| `stm32f4xx_hal_gpio.c` | 457 | 444 | 13 |
| `stm32f4xx_hal_pwr.c` | 185 | 180 | 5 |
| `stm32f4xx_hal_rcc.c` | 943 | 938 | 5 |
| `stm32f4xx_it.c` | 19 | 11 | 8 |
| **Total** | **6,937** | **6,715** | **222** |

All 9 changed units, none grows, the other 86 units are byte-identical.

64-bit function gains (`stm32f4xx_hal_flash.c`):

| Function | Best 15 off | Best 15 + fullir | vregir combo off | vregir combo + fullir |
|---|---:|---:|---:|---:|
| `HAL_FLASH_Program` | 66 | **53** | 58 | **50** |
| `HAL_FLASH_Program_IT` | 51 | **39** | 45 | **39** |
| `FLASH_Program_DoubleWord` | 44 | **17** | 44 | **17** |

All three functions are `rmemit taken` (`HAL_FLASH_Program` rmir=77, IT rmir=51, DoubleWord
rmir=35); disassembly of `FLASH_Program_DoubleWord`'s 17 instructions confirms
`STR r2,[r4]`, `ISB SY`, `STR r5,[r4,#4]` with correct return; `HAL_FLASH_Program` calls
DoubleWord with `MOV r0,r5; MOV r2,r6; MOV r3,r7` (leaving r1 free for even alignment), and
Byte/HalfWord/Word paths use `UXTB/UXTH/MOV` correctly.

### 4.2 Combination arms and recommended pipeline

| Arm | Instructions | vs previous row |
|---|---:|---:|
| Best 15 arm | 6,937 | — |
| + `-fopt-fullir` | **6,715** | **-222** |
| Best 15 + `vregir 3addr keep coal2 immreuse` | 6,677 | — |
| above + `-fopt-fullir` | **6,443** | **-234** |
| 12-switch recommended pipeline | 7,172 | — |
| + `-fopt-fullir` | 6,971 | -201 |
| + `-fopt-fullir -fopt-vregir` | 6,781 | -219 |

Both the Best 15 (-222) and recommended-pipeline (-201) figures clear the 200 bar, so the
switch qualifies as a recommended-pipeline candidate; its default stays 0 (OFF IS OFF keeps
the baseline unchanged).

### 4.3 Differential execution

Same metric as previous rounds: off/on return the same value + same 512-byte SRAM snapshot
+ sp restored on return:

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `shr64` | 64-bit constant shifts `v>>7`, `v>>32`, `v>>9` + 64-bit add | 285 | 269 | agree |
| `u64call` | 64-bit parameter call (`take(int, u64)` aligned to r2:r3) | 219 | 200 | agree |
| `indirect2` | function-pointer call (2 arguments) | 87 | 82 | agree |
| `indirect_void` | void indirect call | 87 | 85 | agree |
| `irq_body` | `SysTick_Handler` interrupt handler | 59 | 58 | agree |
| `plain` (declining) | plain two-argument function, no candidate | 38 | 38 | byte-identical |

Note: `shr64`/`u64call` define 32-bit implementations of `__aeabi_llsl`/`__aeabi_llsr` inside
the fixture (the off arm's stack machine calls them; the on arm inlines constant shifts).

### 4.4 Switch semantics

- `OFF IS OFF`: all 95 units with the Best 15 arm and with `-fno-opt-fullir` are
  byte-identical, still 6,937 instructions / 276,870 bytes.
- Cropped build (`-DARKCC_FEATURE_OPT_FULLIR=0`): `-fopt-fullir` is refused by name
  (`C3900U`); without the flag the output is byte-identical to the full build.

## 5. Why armcc is still ahead

1. **The bulk of the S8b rewrite is cashed; the rest is structural**: S164–S169 (value
   retention, copy coalescing, duplicate immediates, three-address numbering, virtual-register
   hoisting, 64-bit/IRQ/indirect coverage) took 6,937 to 6,443, still 818 instructions
   (+14.5%) ahead of armcc.
2. **64-bit coverage is constant SHR only**: other 64-bit operations (add/sub/mul/bit ops,
   64-bit returns, unaligned, float) still fall back whole to the stack machine; merely
   enabling constant SHR already gave the three flash functions 66→50 / 51→39 / 44→17.
3. **Per-function hot spots are structural**: the overspend heads (`HAL_DMAEx_MultiBufferStart_IT`,
   `HAL_DMA_IRQHandler`, `HAL_RCC_OscConfig`) come from sharing/re-materialisation beyond
   "fold a single materialisation"; continuing the structural line (mem2reg-level locals,
   cross-call global base retention, constant-pool reloads) remains.

## 6. Reproduce

```bash
# Best 15 arm: baseline / fullir / vregir combo
python -X utf8 D:/AItools/tmp/s163/arm.py s169_base
python -X utf8 D:/AItools/tmp/s163/arm.py s169_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s163/arm.py s169_f7full -fopt-vregir -fopt-3addr -fopt-keep -fopt-coal2 -fopt-immreuse -fopt-fullir
# 12-switch recommended pipeline
python -X utf8 D:/AItools/tmp/s167/m12.py s169_rec12_full -fopt-fullir
python -X utf8 D:/AItools/tmp/s167/m12.py s169_rec12_vfull -fopt-vregir -fopt-fullir
# gate
make test-fullir
```

## 7. Conclusion

- The last refused class of functions for S8b value-form IR (IRQ, indirect calls, 64-bit pair
  vregs) is now covered by `-fopt-fullir`: Best 15 arm **6,715 (-222, -3.20%, clears 200)**;
  recommended pipeline **7,172 → 6,971 (-201)**; stacked with
  `vregir+3addr+keep+coal2+immreuse` it reaches **6,443 (-234)**.
- **armcc is still not beaten**: all 8 switches 6,443 / 5,625 = **1.145x**, still **818
  instructions** ahead; recommended pipeline 6,971 / 5,625 = **1.239x**.
- `OFF IS OFF` holds byte-for-byte, the cropped build refuses by name (C3900U), and the
  `test-fullir` gate is green.
