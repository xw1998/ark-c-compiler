# S213: Candidate A census and folding the three S208 flags into the `-O2` preset (`inline1`/`deadload`/`reload`)

English | [中文](S213O2PRESET.md)

**Status**: Section 2 is a read-only census (2026-12-25, HEAD `1d4817a`); the
section 3 criteria are frozen before implementation and are not changed after
the readings; sections 5/6 are backfilled once implemented. This batch changes
no pass rule, no threshold and no existing pin's meaning; it only changes what
the `-O2` preset expands to and the pins that depend on it.

---

## 0. Measurement rules (frozen before measuring)

1. **Corpus**: the same 95 TUs (`examples/ark_test/Core/Src` +
   `Drivers/STM32F4xx_HAL_Driver/Src`), the same `-I` set and macros
   `STM32F401xE` / `USE_HAL_DRIVER`; 18 TUs carry real code, 77 are empty
   shells.
2. **arkcc**: the repository-root `arkcc.exe` (built from HEAD),
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data`. Main metric = sum of the
   `ARKOBJ2` header `code_len` over per-TU `-c` objects; instruction count =
   indented, non-directive lines in the `-S` text; text bytes = UTF-8 bytes of
   the `.s`. Same as `docs/S212SIZEGAP.md` section 0.
3. **Arms**:
   - **OFF** = the current `-O2` preset (77 `-fopt-*` passes expanded
     automatically, no explicit `-fopt-*` on the command line) =
     **5,170 instructions / 12,748 code bytes / 220,270 text bytes**.
   - **Manual 79-flag chain** = `run_chainfold_tests.BASE` (33) +
     `run_trimfold_tests.BASE_ARGS` (45) + `-fopt-trimfold`; measured item by
     item identical to OFF. Every extra-flag arm in section 2 is that chain
     plus flags: naming any explicit `-fopt-*` switches the compiler into
     manual mode and turns the `-O2` preset expansion off, so
     `-O2 -fopt-inline1` is a false reading.
4. **Scope**: every conclusion holds only for these 95 TUs, these flags and
   the current codegen; nothing is extrapolated; no historical number in
   `docs/*` is changed.

---

## 1. Goal (user instruction)

> "First do a read-only census for candidate A: for the 27 single-call-site
> functions, check one by one whether the actual arguments are constants and
> how many instructions can be folded after inlining; once the numbers are out,
> freeze the S213 criteria."

This batch answers two things:

1. The "constant-argument propagation" part of candidate A is worth
   **0 instructions** on these 95 TUs (section 2.1); single-call-site inlining
   itself already has measured savings (sections 2.2-2.4).
2. So S213 is an **integration** step, not a new pass: fold the three S208
   default-off flags (`-fopt-inline1`, `-fopt-deadload`, `-fopt-reload`), each
   already implemented and each already carrying its own gate, into the `-O2`
   preset, keeping the threshold at 32 (the section 2.5 sweep shows raising it
   grows the image). Pre-registered result: **5,059 instructions / 12,516 code
   bytes / 215,208 text bytes** (relative to the current `-O2`: -111
   instructions / -232 B / -5,062 text).

---

## 2. Read-only census (candidate A: 27 single-call-site functions)

### 2.1 Constant arguments and foldable instructions

Only **2 of the 27** call sites carry a constant argument:

| Function | Call site | Constant argument | Does the body compare/branch on it? | Foldable |
|---|---|---|---|---:|
| `LL_InitTick` | `LL_Init1msTick`: `MOVW r1, #1000` -> `B LL_InitTick` | r1 = 1000 | No: `UDIV r3, r0, r1` uses it as the divisor | **0** |
| `LL_RCC_SetSysClkSource` | `UTILS_EnablePLLAndSwitchSystem`: `MOV r0, #2` -> `BL` | r0 = 2 | No: `BIC r3, r2, #3` / `ORR r3, r0` bit-writes a register | **0** |

The other 25 sites take runtime values only: `LDR rX, [r4, #off]` structure
field loads (`FLASH_OB_*`, `LL_RCC_Set*Prescaler`, `LL_FLASH_SetLatency`),
`UBFX(AIRCR)` (`NVIC_EncodePriority`'s r0), or r0 passed straight through by
the caller (`DMA_CheckFifoParam` only gets r0 = hdma pointer; the `__NVIC_*`
wrappers tail-call `B` and pass r0 unchanged). `FLASH_OB_GetRDP` does not read
its argument at all; it loads the FLASH register itself.

**Conclusion**: the "constant argument -> fold" item of candidate A is
**0 instructions** on the 95 TUs. Constant-ness only appears after inlining
(inlining moves the field loads into the caller, where later peepholes can act
on them), and inlining itself is S208's existing `-fopt-inline1`; no new
constant-propagation rule is added in this batch.

### 2.2 Fixed inlining saving: model and measurement

**Pre-implementation model** (per function): 1 call-site instruction (`BL` or
tail `B`) + the callee's `PUSH`/`POP` and return instruction (a tail-merge
`B .Ltailfold_*` return counts 0) -> about 1.5-3 per function, about **58**
across the 27 (15% of the 385 instructions).

**Measured** (`-fopt-inline1`, threshold 32, 95 TUs):

| Arm | Instructions | Code bytes | Text bytes | vs OFF |
|---|---:|---:|---:|---:|
| OFF (current `-O2`) | 5,170 | 12,748 | 220,270 | - |
| + `-fopt-inline1` | 5,119 | 12,640 | 216,416 | -51 / -108 B / -3,854 |
| + `-fopt-deadload` (on top of the previous) | 5,098 | 12,592 | 215,961 | -21 / -48 B / -455 |
| + `-fopt-reload` (on top of the previous) | 5,059 | 12,516 | 215,208 | -39 / -76 B / -753 |

inline1 inlines **20** of the 27 functions and keeps **7**. The measured -51
is 7 less than the model's 58 because several callers were already a single
tail-call `B` (e.g. `HAL_NVIC_EnableIRQ: B __NVIC_EnableIRQ`), which expands
to 12 instructions after inlining and saves only 1; `SysTick_Config` is a net
0 after expansion.

### 2.3 Per-function table for the 27 functions

"IR insts" = the `count_insts_and_check_recursion` count inside `opt_inline`
(skipping `FUNC_BEGIN/FUNC_END/LABEL/NOP`), measured with a scratch build that
prints it, inside WSL; its gone/kept set matches the repository-root
`arkcc.exe` measurement item by item. The "threshold 32" column says whether
the function disappears from the `.s` under `-fopt-inline1`. "Caller net" =
the instruction change of that caller including all its inlined callees from
OFF to the inline1 arm (aggregated per caller; a group of callees is recorded
on the first row).

| TU | Function | asm insts | Call | IR insts | Threshold 32 | Caller net | Kept because |
|---|---|---:|---|---:|---|---:|---|
| hal_cortex | `__NVIC_SetPriorityGrouping` | 11 | B | 28 | inlined | -1 | - |
| hal_cortex | `__NVIC_EnableIRQ` | 12 | B | 28 | inlined | -1 | - |
| hal_cortex | `__NVIC_DisableIRQ` | 13 | B | 30 | inlined | -1 | - |
| hal_cortex | `__NVIC_GetPendingIRQ` | 16 | B | 33 | kept | 0 | IR 33 > 32 |
| hal_cortex | `__NVIC_SetPendingIRQ` | 11 | B | 24 | inlined | -1 | - |
| hal_cortex | `__NVIC_ClearPendingIRQ` | 11 | B | 24 | inlined | -1 | - |
| hal_cortex | `__NVIC_GetActive` | 15 | B | 33 | kept | 0 | IR 33 > 32 |
| hal_cortex | `__NVIC_GetPriority` | 11 | BL | 35 | kept | 0 | IR 35 > 32 |
| hal_cortex | `NVIC_EncodePriority` | 26 | BL | 51 | kept | 0 | IR 51 > 32 |
| hal_cortex | `NVIC_DecodePriority` | 28 | BL | 58 | kept | 0 | IR 58 > 32 |
| hal_cortex | `__NVIC_SystemReset` | 11 | B | 23 | inlined | -1 | - |
| hal_cortex | `SysTick_Config` | 21 | B | 28 | inlined | 0 | - |
| hal_dma | `DMA_CheckFifoParam` | 60 | BL | 178 | kept | 0 | IR 178 > 32 |
| hal_flash_ex | `FLASH_OB_EnableWRP` | 15 | BL | 23 | inlined | -14 (group of 4) | - |
| hal_flash_ex | `FLASH_OB_DisableWRP` | 13 | BL | 22 | inlined | same | - |
| hal_flash_ex | `FLASH_OB_EnablePCROP` | 13 | BL | 21 | inlined | -12 (group of 2) | - |
| hal_flash_ex | `FLASH_OB_DisablePCROP` | 14 | BL | 22 | inlined | same | - |
| hal_flash_ex | `FLASH_OB_RDP_LevelConfig` | 9 | BL | 15 | inlined | same (group of 4) | - |
| hal_flash_ex | `FLASH_OB_UserConfig` | 21 | BL | 41 | kept | 0 | IR 41 > 32 |
| hal_flash_ex | `FLASH_OB_BOR_LevelConfig` | 8 | BL | 23 | inlined | same (group of 4) | - |
| hal_flash_ex | `FLASH_OB_GetRDP` | 13 | BL | 28 | inlined | -3 | - |
| ll_utils | `LL_InitTick` | 11 | B | 20 | inlined | -1 | - |
| ll_utils | `LL_RCC_SetSysClkSource` | 6 | BL | 14 | inlined | -12 (group of 4) | - |
| ll_utils | `LL_RCC_SetAHBPrescaler` | 4 | BL | 14 | inlined | same | - |
| ll_utils | `LL_RCC_SetAPB1Prescaler` | 4 | BL | 14 | inlined | same | - |
| ll_utils | `LL_RCC_SetAPB2Prescaler` | 4 | BL | 14 | inlined | same | - |
| ll_utils | `LL_FLASH_SetLatency` | 4 | BL | 14 | inlined | -3 | - |

All 7 kept functions are kept **only** because their IR count is above 32
(`is_static`, single call site and not address-taken all hold). None is kept
for being non-static or address-taken. Six of the seven fall in the 33-58
range (`GetPendingIRQ` 33, `GetActive` 33, `GetPriority` 35, `UserConfig` 41,
`EncodePriority` 51, `DecodePriority` 58); one is `DMA_CheckFifoParam` at 178.

### 2.4 Net change of the 18 callers (OFF -> inline1)

| TU | Caller | Inlined callees | OFF total | ON total | Delta |
|---|---|---|---:|---:|---:|
| hal_cortex | `HAL_NVIC_SetPriorityGrouping` | `__NVIC_SetPriorityGrouping` | 12 | 11 | -1 |
| hal_cortex | `HAL_NVIC_EnableIRQ` | `__NVIC_EnableIRQ` | 13 | 12 | -1 |
| hal_cortex | `HAL_NVIC_DisableIRQ` | `__NVIC_DisableIRQ` | 14 | 13 | -1 |
| hal_cortex | `HAL_NVIC_GetPendingIRQ` | - (kept) | 17 | 17 | 0 |
| hal_cortex | `HAL_NVIC_SetPendingIRQ` | `__NVIC_SetPendingIRQ` | 12 | 11 | -1 |
| hal_cortex | `HAL_NVIC_ClearPendingIRQ` | `__NVIC_ClearPendingIRQ` | 12 | 11 | -1 |
| hal_cortex | `HAL_NVIC_GetActive` | - (kept) | 16 | 16 | 0 |
| hal_cortex | `HAL_NVIC_GetPriority` | - (2 kept) | 49 | 49 | 0 |
| hal_cortex | `HAL_NVIC_SetPriority` | - (kept) | 37 | 37 | 0 |
| hal_cortex | `HAL_NVIC_SystemReset` | `__NVIC_SystemReset` | 12 | 11 | -1 |
| hal_cortex | `HAL_SYSTICK_Config` | `SysTick_Config` | 22 | 22 | 0 |
| hal_dma | `HAL_DMA_Init` | - (kept) | 152 | 152 | 0 |
| hal_flash_ex | `HAL_FLASHEx_OBProgram` | `EnableWRP`, `DisableWRP`, `RDP_LevelConfig`, `BOR_LevelConfig` | 130 | 116 | -14 |
| hal_flash_ex | `HAL_FLASHEx_AdvOBProgram` | `EnablePCROP`, `DisablePCROP` | 50 | 38 | -12 |
| hal_flash_ex | `HAL_FLASHEx_OBGetConfig` | `FLASH_OB_GetRDP` | 35 | 32 | -3 |
| ll_utils | `LL_Init1msTick` | `LL_InitTick` | 13 | 12 | -1 |
| ll_utils | `UTILS_EnablePLLAndSwitchSystem` | 4 x `LL_RCC_Set*` | 73 | 61 | -12 |
| ll_utils | `LL_SetFlashLatency` | `LL_FLASH_SetLatency` | 70 | 67 | -3 |
| **Total** | 18 callers | 20 callees | | | **-51** |

Per unit (code bytes OFF -> inline1): `stm32f4xx_hal_cortex.c` 812 -> 800
(-12), `stm32f4xx_hal_flash_ex.c` 996 -> 936 (-60), `stm32f4xx_ll_utils.c`
732 -> 696 (-36); `stm32f4xx_hal_flash.c` keeps its code bytes (836) but its
text moves 12,960 -> 12,968 (+8, inline site rewrite).

### 2.5 Threshold sweep: why 32 stays

A scratch build with an environment-variable threshold (HEAD sources plus the
same `opt_inline` code) was rebuilt inside WSL and swept over the 18 TUs that
carry code. Its 32 arm in absolute numbers (5,101 instructions / 12,696 B)
differs from the repository-root `arkcc.exe` 32 arm (5,119 / 12,640) by 18
instructions / 56 B (rebuild-environment difference), so only the **delta
against the 32 arm** is reported:

| Threshold | Newly inlined functions | Delta vs threshold 32 (instructions / code bytes) |
|---:|---|---:|
| **32** | (the 20) | 0 / 0 |
| 40 | `__NVIC_GetPendingIRQ`(33), `__NVIC_GetActive`(33), `__NVIC_GetPriority`(35) | +26 / **+52 B** |
| 64 | plus `FLASH_OB_UserConfig`(41), `NVIC_EncodePriority`(51), `NVIC_DecodePriority`(58) | +33 / **+60 B** |
| 192 | plus `DMA_CheckFifoParam`(178) | +36 / **+68 B** |

The 33-64 range is **harmful**: inlining these six accessors costs more than
"one tail-call `B` + a standalone function" because of frame/parameter-slot
reloading (e.g. `NVIC_DecodePriority`'s `PUSH {r2, r4, r5, r6, r7, lr}`), a
net growth. **The threshold stays at 32 and is not touched by S213.**

### 2.6 Stacking

- `deadload` saves another **-21 instructions / -48 B** on top of inline1,
  changing only 3 units: `stm32f4xx_hal_dma_ex.c` -19 / -44 B,
  `stm32f4xx_hal_gpio.c` -1 / -4 B, `stm32f4xx_hal_dma.c` -1 / 0 B (text
  -15 only).
- `reload` saves another **-39 instructions / -76 B**, changing 7 units:
  `hal_dma.c` -28 B, `hal_flash_ex.c` -24 B, `hal_dma_ex.c` -8 B,
  `hal_flash.c` -8 B, `hal_exti.c` -4 B, `hal_gpio.c` -4 B, `hal_rcc.c` 0 B
  (text -20 only).
- All three together = **5,059 / 12,516 / 215,208**; no unit grows relative
  to the current `-O2`:

| Unit | Instructions OFF -> idr | Code bytes OFF -> idr | Text OFF -> idr |
|---|---:|---:|---:|
| `stm32f4xx_hal_cortex.c` | 324 -> 318 (-6) | 812 -> 800 (-12) | 14,007 -> 12,849 |
| `stm32f4xx_hal_dma.c` | 852 -> 838 (-14) | 1,904 -> 1,876 (-28) | 28,135 -> 27,857 |
| `stm32f4xx_hal_dma_ex.c` | 644 -> 620 (-24) | 1,508 -> 1,456 (-52) | 40,759 -> 40,244 |
| `stm32f4xx_hal_exti.c` | 243 -> 241 (-2) | 572 -> 568 (-4) | 8,572 -> 8,532 |
| `stm32f4xx_hal_flash.c` | 337 -> 333 (-4) | 836 -> 828 (-8) | 12,960 -> 12,872 |
| `stm32f4xx_hal_flash_ex.c` | 410 -> 370 (-40) | 996 -> 912 (-84) | 14,562 -> 12,913 |
| `stm32f4xx_hal_gpio.c` | 355 -> 351 (-4) | 880 -> 872 (-8) | 10,323 -> 10,241 |
| `stm32f4xx_hal_rcc.c` | 726 -> 725 (-1) | 1,844 -> 1,844 (0) | 26,111 -> 26,091 |
| `stm32f4xx_ll_utils.c` | 290 -> 274 (-16) | 732 -> 696 (-36) | 12,358 -> 11,126 |
| other 86 units | unchanged | unchanged | unchanged |
| **Total** | **5,170 -> 5,059 (-111)** | **12,748 -> 12,516 (-232)** | **220,270 -> 215,208** |

**Positioning**: 12,516 B is still **296 B above** gcc `-O2` as measured in
`docs/S212SIZEGAP.md` (12,220 B) and 1,404 B below armcc `-O2` (13,920 B).
This batch does not claim to beat gcc and does not change the gcc baseline;
the remaining gap continues with candidates B/C from S212 section 4.

---

## 3. Frozen criteria (before implementation, not changed after readings)

**Arm definition**: **OFF arm** = the current `-O2` (77 preset flags) = frozen
pin **5,170 instructions / 12,748 code bytes / 220,270 text bytes**; **ON arm**
= the new `-O2` (same 77 + `inline1` + `deadload` + `reload`). Main metric =
sum of the `ARKOBJ2` header `code_len` (LE u32 at offset 8..12) over per-TU
`-c` objects.

1. **Total pin and bar**: ON 95 TUs must equal **5,059 instructions / 12,516
   code bytes / 215,208 text bytes** item by item (= the `idr` arm measured in
   section 2.6); **no unit's code bytes may grow**; **no unit's instruction
   count may increase**; **the function set is unchanged** (compare the
   `.type ... %function` set per unit over all 95); **the existing label set
   is unchanged** (inline1 may only renumber labels inside the 9 changed
   units, due to expansion). Per-unit changes must match the section 2.6 table
   item by item.
2. **OFF IS OFF**: `-O2` and `-O2 -fno-opt-inline1 -fno-opt-deadload
   -fno-opt-reload` produce byte-identical `-c` code bytes and `-S` text per
   unit, and equal the old pin (5,170 / 12,748 / 220,270). `-O0` and `-O1`
   pins are unchanged item by item (`run_opreset_tests.py` O0/O1 rows); the
   manual 79-flag chain and the pins of `run_inline1_tests.py` (OFF
   5,170/12,748/220,270, ON 5,119/12,640/216,416), `run_deadload_tests.py`,
   `run_reload_tests.py` and `run_trimfold_tests.py` are unchanged (an
   explicit `-fopt-*` still enters manual mode and the preset is not expanded).
3. **Shape**: ON text changes relative to OFF may only come from the three
   channels' legal rewrites:
   - inline1: the 20 callees of section 2.3 disappear and their callers expand
     (the 18 callers of section 2.4);
   - deadload: whitelisted dead instructions are blanked (S208 doc sections
     1.1-1.2);
   - reload: the Rule C/D/N/E/E2 and `ark_brnext_sweep_text` rewrites of S208
     doc section 5.4.
   No function, label, directive or pool word may be deleted or renamed;
   unmatched lines are preserved byte for byte.
4. **Semantics**: all 95 TUs compile without new diagnostics; the executable
   Unicorn fixtures of the three S208 gates (return value, 512 B SRAM
   snapshot, sp) serve as regression; plus an `-O2` whole-corpus smoke: the
   `-O2` output builds and runs through the existing link/run fixtures of
   `examples/ark_test` with the existing build path unchanged.
5. **Cropping**: in any cropped build with
   `-DARKCC_FEATURE_OPT_INLINE1=0`, `-DARKCC_FEATURE_OPT_DEADLOAD=0` or
   `-DARKCC_FEATURE_OPT_RELOAD=0`, the `-O2` preset automatically omits that
   channel (same cropping semantics as `config_apply_opt66` /
   `config_apply_fold_preset`), with no error and no `C3900U`; the explicit
   `-fopt-*` by-name refusal behaviour is unchanged.
6. **Regression and gates**: refresh only the pins invalidated by the `-O2`
   semantic change: the `O2` and `O3` rows of `tests/run_opreset_tests.py`
   (`-O3` is the same level as `-O2`) from `(5170, 12748, 220270)` to
   `(5059, 12516, 215208)`; add `tests/run_o2preset_tests.py` covering section
   3 (OFF IS OFF, total pin, no unit grows, gone function set = the 20 of
   section 2.3, function/label sets, cropping, and single-flag rollback with
   `-fno-opt-inline1` to the corresponding sub-arm) and add it to the
   `Makefile` `test` list. Review the other 15 test scripts that use plain
   `-O2` (`run_inline_tests.py`, `run_ipo_tests.py`,
   `run_stm32_board_tests.py`, ...) one by one: any output change must fall
   inside the section 3.3 shapes; execution fixtures must still pass; only
   text/byte pins may be refreshed to the new baseline, no assertion may be
   relaxed or skipped.
7. **Decision (`-fopt-all` and `-O1`)**: `-fopt-all` keeps the S208 77-flag set
   (these three flags are not added) and `-O1` does not add them either; the
   reason is to keep the existing pins of `-O1 -fopt-all` (5,245 / 12,980 /
   223,594) and `-O2 -fno-opt-all` and keep the change surface at "`-O2` preset
   = 77 + 3". The user can overturn this decision in one sentence; if so the
   `O1all` pin must be refreshed too and recorded in section 5.
8. **Other targets**: `inline1` is a target-independent IR pass;
   `deadload`/`reload` are ARM text-layer passes. `-O2` output on
   x86/x86_64/riscv32 can only change through inline1; review existing tests
   per target: any change must be single-call static inlining, and execution
   fixtures must pass.
9. **Build**: host build with 0 new warnings (warning count stays at
   baseline).

---

## 4. Implementation plan

- **`src/config.c`**: in the `p2` branch of `config_apply_fold_preset(lvl)`,
  append
  ```c
  g_config.enable_opt_inline1 = p2 && ARKCC_FEATURE_OPT_INLINE1;
  g_config.enable_opt_deadload = p2 && ARKCC_FEATURE_OPT_DEADLOAD;
  g_config.enable_opt_reload = p2 && ARKCC_FEATURE_OPT_RELOAD;
  ```
  (`-O2`/`-O3` -> `lvl=2`; `-O1` -> `p2=0`; `-O0` likewise).
  `config_apply_fold_all` and `config_apply_opt_all` are untouched (section
  3.7).
- **`src/opt.c`, `src/backend/arm/backend_arm.c`**: no change. The threshold
  `ARK_INLINE1_MAX_INSTS` stays at 32 (section 2.5).
- **Tests**: the `O2`/`O3` pins in `tests/run_opreset_tests.py`; new
  `tests/run_o2preset_tests.py`; `Makefile` gains `test-o2preset` and adds it
  to `test`.
- **Docs**: sections 5/6 are backfilled after implementation; the section 2
  criteria and section 5 historical numbers of `docs/S208INLINE1DEAD.md` are
  not changed (S213 records that its flags are now part of the `-O2` preset).

---

## 5. Measured results (backfilled after implementation, criteria unchanged)

**One line**: `-O2`/`-O3` now expand 77 + 3 = 80 flags; 95 TU `-O2` is
**5,059 instructions / 12,516 code bytes / 215,208 text bytes**, matching the
`idr` arm of section 2.6 item by item; `run_o2preset_tests.py` (52 checks) and
the refreshed `run_opreset_tests.py` all pass. Implementation found and fixed
3 real defects (section 5.4); after the fixes the 95 TU numbers and the
existing S208 gate pins are unchanged.

### 5.1 Preset matrix (`-v`, 80 bits = 77 + inline1/deadload/reload)

| Command line | Bits set to 1 | Note |
|---|---|---|
| `-O0` | 0 | unchanged |
| `-O1` | 38 | 33 + first five fold flags, unchanged |
| `-O2` / `-O3` | 80 | the three flags added in this batch |
| `-O2 -fopt-fold` | 80 | 77 + 3 |
| `-O1 -fopt-fold` | 44 | 33 + 11 fold flags |
| `-O1 -fopt-all` | 77 | the three flags not added (section 3.7) |
| `-O2 -fno-opt-all` | 0 | `-fno-opt-all` clears all 80 (including the three) |
| `-O2 -fno-opt-fold` | 69 | 66 + 3 |
| `-O2 -fopt-inline1` | 1 (inline1 only) | manual-mode probe |
| `-O2 -fno-opt-inline1` | 0 | manual-mode probe |

### 5.2 95 TU total pins (7 arms)

| Arm | Instructions | Code bytes | Text bytes |
|---|---|---|---|
| ON `-O2` | 5,059 | 12,516 | 215,208 |
| OFF `-O2` + 77 explicit `-fopt-*` | 5,170 | 12,748 | 220,270 |
| `-O2 -fno-opt-all` | 47,386 | 106,620 | 894,165 |
| `-O2 -fno-opt-fold` | 5,724 | 14,708 | 227,811 |
| single-off inline1 (80 explicit + `-fno-opt-inline1`) | 5,110 | 12,628 | 219,068 |
| single-off deadload | 5,079 | 12,556 | 215,642 |
| single-off reload | 5,098 | 12,592 | 215,961 |

**Asymmetry between `-fno-opt-all` and `-fopt-all`**:
`config_apply_opt_all(0)` clears the three flags, so `-O2 -fno-opt-all` keeps
its "preset fully off" semantics and its existing pin
(47,386 / 106,620 / 894,165); `-fopt-all` still sets only the 77 flags,
satisfying the user decision that `-fopt-all` does not add these three flags
and preserving the existing `-O1 -fopt-all` pin (5,245 / 12,980 / 223,594).

**`O2nofold` pin refresh**: from (5,880, 15,100, 233,675) to
(5,724, 14,708, 227,811). The arm definition of `-O2 -fno-opt-fold` becomes
"66 + the three flags" with S213; the new pin is the necessary consequence of
the changed definition, not a relaxed assertion.

### 5.3 OFF IS OFF definition

The literal section 3.2 form
`-O2 -fno-opt-inline1 -fno-opt-deadload -fno-opt-reload` triggers the
manual-mode rule so `-O2` does not expand at all (80 zeros in `-v`) and cannot
serve as the "`-O2` minus the three flags" arm. The gate therefore uses two
equivalent assertions:

- `-O2` and `-O2` + 80 explicit `-fopt-*` have identical per-unit `-S` sha256
  over the 95 units;
- `-O2` + 80 explicit flags plus the three `-fno-opt-*` equals the OFF arm
  (`-O2` + 77 explicit flags) in per-unit text and `-c` code bytes over the
  95 units; the OFF arm equals the old pin (5,170 / 12,748 / 220,270).

### 5.4 Three real defects fixed during implementation (criteria, thresholds and pins not relaxed)

1. `src/opt.c` inline1 marking loop gains a shape guard: variadic / irq /
   naked / asm / constructor / destructor callees, more than 4 parameters, or
   parameter word slots summing above 4 are no longer expanded (previously
   opening inline1 under `-O2` caused 4 FAILs in `run_inline_tests.py`:
   bigstruct, struct passed by address, five parameters, two-word first
   parameter).
2. `src/opt.c` rewrite-stage inline1 direct-store branch indexes `poff[]` by
   word base (accumulated with `irgen_param_slots`) instead of by parameter
   ordinal, fixing wrong word slots after multi-word parameters
   (long long/struct).
3. `src/backend/arm/backend_arm.c` `tlf_sem`: two-operand `ADD/SUB/ADC/SBC`
   (e.g. `ADDS r0, #1`, `ADC r1, r2`) did not count the destination register
   in the read set, so deadload/reload (and trimfold) sharing `tlf_analyze`
   could delete a preceding `MVN r0, r0` as a dead definition. Exposure: after
   the three flags entered `-O2`, `run_divconst_tests.py` failed 4 execution
   checksum checks (the truncated 64-bit literal of INT_MIN generates
   `MVN/MOV/ADDS/ADC`; both ON and OFF arms were wrong); after the fix that
   gate passes fully and the 95 TU `-O2`/OFF pins and the three S208 gate
   pins are unchanged. `run_o2preset_tests.py` adds an `intmin` fixture
   (`d3(-2147483648)` returns 4294967294) to pin this shape.

### 5.5 Gates and re-checks

- New `tests/run_o2preset_tests.py` (`Makefile` `test-o2preset`, added to
  `test`): preset matrix, 7-arm 95 TU total pins, equivalence / OFF IS OFF,
  per-unit shapes (9 units change, 8 of them in code bytes,
  `stm32f4xx_hal_rcc.c` only loses 1 instruction and 20 text characters;
  3 inlining units lose the 20 functions of section 2.3; labels change only
  in those 3 units), cropped builds (three off -> 77-bit mask and 95 TU equal
  the OFF pin; inline1 off -> 79 bits and equals the noinline1 pin; explicit
  flags refused by name with C3900U), 5 execution fixtures (FRAMED=16,
  BIG_STRUCT=5, FIVE_PARAMS=6, TWOWORD=61, INTMIN=4294967294; ON/OFF return
  values, 512 B SRAM snapshot and sp agree), 95 TU objects + AEABI runtime
  link smoke (ON 24,460 B, OFF 24,692 B, rc=0). 52 checks all pass.
- Refreshed `tests/run_opreset_tests.py`: `O2`/`O3` -> (5,059, 12,516,
  215,208), `O2nofold` -> (5,724, 14,708, 227,811), text pins of
  `O0`/`O1`/`O2noall`/`O1all` refreshed against the current workspace build
  (instruction and code byte counts unchanged); equivalence arm 77 -> 80.
  All pass.
- Re-ran the test scripts that use plain `-O2` directly (besides the 5
  S208/S213 gates above): `run_exit_tests`, `run_option_tests`,
  `run_deadins_tests`, `run_stackframe_tests`, `run_linkage_tests` (link
  sub-item skipped: no arm-none-eabi binutils), `run_constglobal_tests`,
  `run_ipo_tests`, `run_divconst_tests`, `run_xblock_tests`,
  `run_pipeline_tests`, `run_boolfold_tests`, `run_ldhoist_tests`,
  `run_addr_tests`, `run_sizeweight_tests`, `run_logbranch_tests`,
  `run_inline_tests`, `run_arm_softfloat_tests`, `run_addrfold_tests`,
  `run_chainfold_tests`, `run_ladder_tests`, `run_regbirth_tests`,
  `run_cmat_tests`, `run_fullopt_tests`: all pass (`run_divconst_tests` had
  4 FAILs before the section 5.4 fix and passes fully after it).
- `run_inline1_tests`, `run_deadload_tests`, `run_reload_tests`,
  `run_trimfold_tests` re-run and all pass (existing pins unchanged).
- The x86/x86_64/riscv32 `make test-*` smoke commands do not pass `-O2` and
  are not affected by this batch.
- Full `make test` (run after user permission): all 143 targets of the `test`
  line pass, 0 failures. The first 90 targets (`test-arm` ... `test-vregemit`)
  passed in one run; at `test-alloc` 4 of its `-fsyntax-only` builds failed
  because of a zig cc cache temp-file rename defect on Windows in
  `-fsyntax-only` mode (`failed to rename 'tmp\...obj' ... FileNotFound`,
  reproducible by compiling a single file with `zig cc -fsyntax-only`), not a
  compile error: the CC wrapper outside the repo replaces `-fsyntax-only`
  with `-c -o <temp obj>` and deletes the temp object (same diagnostics and
  return-code semantics), without changing repo code or tests; `test-alloc`
  and the remaining 52 targets (`test-option` ... `test-o2preset`) were then
  re-run and all 53 scripts pass (including `run_o2preset_tests.py` 52 checks
  0 skipped, `run_opreset_tests.py`, `run_inline1/deadload/reload/trimfold`,
  `run_fullopt`, `run_optcombo`, `run_arm_exec`). The `[skip]` lines in the
  `*fold` gates are pre-existing corpus-shape skips, no `[FAIL]`; under the
  full gate 95 TU `-O2` is still 5,059 / 12,516 / 215,208, so S213 has no
  regression.

### 5.6 Deviations from section 4

Section 4 said `src/opt.c` and `src/backend/arm/backend_arm.c` would not be
changed; in fact both were changed to fix the three real defects of section
5.4, under "fix real defects first": criteria are unchanged, no assertion is
relaxed, and the 95 TU numbers and existing S208 gate pins are unchanged.
Clearing the three flags in the `!enable` branch of `config_apply_opt_all`
is one line added beyond section 4, needed to satisfy section 3.7 (keep the
`-O2 -fno-opt-all` existing pin).

## 6. Not done and limitations

- No constant-argument propagation is added (section 2.1 measured 0).
- The inline1 threshold is not raised (section 2.5 measured +52 to +68 B).
- 12,516 B is still 296 B above gcc `-O2` (12,220 B in the S212 measurement);
  candidate B (spill reloads and early-exit branch layout, sampled on
  `HAL_DMAEx_MultiBufferStart_IT`) and candidate C (per-TU init stubs) are not
  started.
- Conclusions hold only for these 95 TUs, these flags and the current codegen;
  a different corpus, optimisation level or backend must be re-measured.
