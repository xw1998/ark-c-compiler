# S205: Compiling the Ark RTOS MPS2-AN386 default tier with arkcc and running it on QEMU (pre-registered criteria)

**Status**: complete (criteria were frozen first; §4 readings and §5
conclusions are back-filled after measurement). This batch tests arkcc itself only: every C source of the
Ark RTOS `example/qemu_mps2_an386` default minimal tier (Cortex-M4, soft
float) is compiled by arkcc, linked into a bootable image, and run under
QEMU `mps2-an386`; the serial output is compared item by item against the
GNU cross-toolchain baseline. The Ark RTOS repository is read-only.

S204 §4 stated that the QEMU carrier images were compiled by GNU toolchains
and are not arkcc products; this batch switches the whole compile chain to
arkcc at the user's request, so the execution readings are readings of "a
program compiled by arkcc".

## 1. Scope

- Input: the 78 C sources listed by the Ark RTOS `example/qemu_mps2_an386`
  default Makefile (same source files, same `-D`/`-I`/`-include` macros),
  plus `kernelsrc/port/arm/cortex-m4/arkrtos_context_gcc.s` (GNU-preprocessed
  before being fed to the arkcc assembler).
- Target flags: `-target arm -mcpu Cortex-M4 --fpu none -O2 -ffreestanding
  -fno-common -nostdlib -fno-builtin -ffunction-sections -fdata-sections`,
  memory layout by scatter: `RW` base `0x20002000`, size `0x003FE000`
  (initial SP = `0x20400000`, matching the GNU gate's `EXPECT_SP`).
- Compile contract: each TU is compiled with `-c --reloc-data --reloc-text
  --scatter` into an ARKOBJ2 object; the startup object adds `--vector-table`;
  linking uses `-link ... --reloc-data --reloc-text --vector-table
  --scatter -o <bin>` to produce a flat raw image.
- Startup convention: the arkcc linker does not define GNU ld symbols such as
  `_stack_top`/`__bss_start`, so the GNU startup code in `start.S` is not
  used; a small C startup file provides `Reset_Handler`, `NMI_Handler`,
  `DebugMon_Handler`, `Default_Handler`, and each object's own
  `__arkcc_init_globals` is chained/trampolined by the linker to initialise
  globals.
- Target machine: `qemu-system-arm -M mps2-an386 -cpu cortex-m4 -nographic
  -kernel <bin> -serial file:<log>`.
- Out of scope: no Ark RTOS file change, no replacement of Ark RTOS gate
  criteria, no full-gate run; real boards are out of scope.

## 2. Pre-registered criteria (frozen before readings)

| ID | Criterion | Pass condition |
|---|---|---|
| P1 | 78 C sources compile | 78/78 exit code 0, no compile failure |
| P2 | Assembly and startup objects | the preprocessed `arkrtos_context_gcc.s` and the C startup file both exit 0 and produce objects |
| P3 | Link of 80 objects | `-link` exits 0 and produces the image; no `not a MOVW/MOVT pair` / `declares data but carries no relocatable address` errors |
| P4 | Static image self-check | vector entry0 = 0x20400000; entry1 points at the Reset entry (or init trampoline); no all-zero vectors |
| P5 | QEMU serial gate | every sub-check of Ark RTOS `tools/qemu_m4_gate.py` `judge()` passes: unique banner, params line `task_a=1 task_b=2 sem=0x01300000 sysclk=25000000 tick_us=500`, ≥6 `[A] round=` rounds numbered contiguously from 0, all `svc_ok`, steady-state `d_tick∈[990,1010]`, `d_ms∈[490,515]`, `ms==tick*500/1000`, `[B] woke` monotonic and non-repeating with count ≥ rounds-2, no unknown `[` noise lines |
| P6 | Comparison with GNU baseline | banner and params lines are character-identical to the GNU baseline; round line format and `d_tick`/`d_ms`/`[B] woke` semantics agree |

- **Red line**: criteria are frozen and not adjusted after readings; if the
  image fails P4–P6, record the actual log and failure point and fix arkcc
  at the true cause rather than adapting the criteria (no edit to Ark RTOS
  gates, no dropped checks).
- Negative control: recompiling a data-carrying object without
  `--reloc-data` and linking should be rejected by the linker with a
  "not a MOVW/MOVT pair / compiled without --reloc-data" style error,
  confirming that the batch fixed arkcc rather than the criteria.

## 3. Expected arkcc fixes in scope (scope declaration)

Fixes are allowed only for GNU as/link contract defects in arkcc itself, and
each needs a minimal reproduction plus zero new warnings:

1. deepfold (`-fopt-deepfold`) must not rewrite a MOVW/MOVT pair tagged with
   `.arkdata`/`.arkdatasym` (it currently folds the MOVW half into a
   literal-pool LDR, breaking the paired form the linker requires).
2. Assembler GNU as gaps: `CMN` immediate/register encoding and width,
   `TST` immediate encoding, conditional `MRS/MSR` width and emit,
   `BMI`/`BPL` width accounting.
3. If linking/startup exposes other arkcc defects, fix them by the same
   principle and record each in §5; never change Ark RTOS sources to pass.

## 4. Readings (filled in after measurement)

| ID | Measured | Result |
|---|---|---|
| P1 | 78/78 sources compile with exit code 0 (`results.txt` all `0`) | PASS |
| P2 | preprocessed `arkrtos_context_gcc.s` (`--asm-extra --scatter`) and the C startup file both produce objects | PASS |
| P3 | link exits 0: 78 C objects + startup + context + 4 runtime objects (`aeabi`, `aeabi_divmod`, `aeabi_float`, `mdk_trace_stub`) = 84 objects; 33 duplicate runtime symbols merged; image 294276 B, sha256 `878e59a50548dc653660ee5a16b8e1cb6db506f10cd628f8426e671ab978aa7f` | PASS |
| P4 | vector entry0 = `0x20400000`, entry1 = `0x00047d21` (odd, points at the Reset entry in the image); none of the first 64 entries is zero | PASS |
| P5 | feeding the serial log straight to `tools/qemu_m4_gate.py` `judge()` passes every sub-check: unique banner, correct params line, 11 `svc_ok` rounds numbered 0..10, steady `d_tick=1000..1001`, `d_ms=500..501`, `ms==tick*500/1000`, 11 monotonic non-repeating B wakes | PASS |
| P6 | banner and params lines are character-identical to the GNU baseline; round / `svc_ok` / `[B] woke` line formats and semantics agree | PASS |

- Negative control: recompiling `example/qemu_mps2_an386/main.c` without
  `--reloc-data` and substituting it into the same link makes the linker fail:
  `object #76 declares data but carries no relocatable address (compiled
  without --reloc-data); its globals would still point at the previous
  object's window` (`libc_shim.c` has no data relocations and still links
  without the flag; it is not a counter-example).
- Clock readings: QEMU monitor reads `SysTick` `CTRL=0x00010007`,
  `LOAD=0x000030d3` (same as GNU baseline, i.e. 12499 reloads at 25 MHz /
  500 us); `SCB->CFSR=0`, `HFSR=0`, no fault.
- Serial excerpt (13 s run, head and tail):

  ```
  [ark] mps2-an386 cortex-m4 bring-up
  [ark] task_a=1 task_b=2 sem=19922944 sysclk=25000000 tick_us=500
  [A] round=0 tick=2 d_tick=2 ms=1 d_ms=1 ms_svc=1 svc_ok
  [B] woke, round=1 tick=4
  [A] round=1 tick=1003 d_tick=1001 ms=501 d_ms=500 ms_svc=501 svc_ok
  ...
  [A] round=10 tick=10005 d_tick=1000 ms=5002 d_ms=500 ms_svc=5002 svc_ok
  [B] woke, round=11 tick=10005
  ```

- The only difference from the GNU baseline is the tick count origin: QEMU's
  SysTick follows host wall-clock time while arkcc `-O2` code is slower than
  GNU, so 0–2 more ticks elapse before the first round prints. Every invariant
  (`d_tick≈1000`, `d_ms≈500`, `ms==tick*500/1000`, `svc_ok`, `sem=19922944`,
  contiguous rounds, B wakes) matches item by item, with no fault and no
  unknown lines.
- Compiler self-build: `make` exits 0 with 103 warnings, identical to the
  pre-change baseline (0 new warnings).

### 4.1 arkcc defects fixed in this batch (all in the compiler repo)

1. Optimiser rewrites of `.arkdata`/`.arkdatasym`-tagged MOVW/MOVT pairs:
   deepfold, thinfold constpair and tailfold tail splitting now guard against
   `.arkdata`, preserving the paired form the linker requires.
2. Assembler GNU as compatibility gaps: `CMN Rn,#imm` always encoded in the
   32-bit/register form with matching width accounting, `TST` immediate
   encoding, conditional `MRS/MSR` (e.g. `MRSEQ/MRSNE`) width and emission,
   `BMI/BPL` width accounting; the MRS/MSR special-register number table
   fixed against GNU as measurements (APSR/XPSR/IPSR/EPSR/BASEPRI_MAX/
   FAULTMASK etc.).
3. armcc exclusive-access intrinsics `__ldrex/__strex/__clrex`: builtin
   recognition plus Thumb-2 T1 encodings.
4. `__svc(n)` operand now accepts an integer constant expression (macro
   expansion `__svc((0x10))` previously failed because only a bare literal
   was accepted).
5. Full-pipeline CMSIS `register T x __asm("reg")` support: parser captures
   the register name -> AST/Symbol stores it -> irgen lowers reads/writes to
   `__arkcc_sreg_get/set_<reg>` -> backend emits `MRS/MSR`.
6. GNU varargs builtin spellings `__builtin_va_list/__builtin_va_arg/
   __builtin_va_start/__builtin_va_end`, restore `_ark_va_ptr`, wire
   `--preinclude` into `preproc_set_preinclude`, and have `--fpu none`
   undefine `__TARGET_FPU_VFP` (avoids the `#error` in CMSIS core_cm4.h).
7. thinfold/tailfold liveness: 64-bit/struct returns may occupy r0–r3 (return
   path liveness now includes `0xFu`). Before the fix `__aeabi_lmul` lost the
   high 32 bits, so `(SystemCoreClock * tick_us) / 1000000` used only the low
   32 bits and SysTick `LOAD=0x0f45`; after the fix `LOAD=0x30d3` matches the
   baseline.
8. Assembly-only input path now calls `arm_scatter_load()`: `.s` inputs
   previously kept the hardcoded 0x08000000 base for absolute addresses
   (PendSV `blx r2` jumped to a wrong address, UsageFault INVSTATE).
9. Unresolved cross-object `ldr =sym` is always registered as type 11: the
   link-time symbol table only holds code labels, and type 11 makes the
   linker set the Thumb bit so `BLX` enters Thumb state.

## 5. Conclusions and limitations

- Conclusion: arkcc compiles and links all 78 C sources of the Ark RTOS
  MPS2-AN386 default minimal tier plus the assembly context object, and the
  resulting image boots and runs under QEMU `mps2-an386` (Cortex-M4, soft
  float). The serial output passes every sub-check of the existing Ark RTOS
  `qemu_m4_gate.py` `judge()` and agrees with the GNU baseline item by item.
  Execution readings now come from an arkcc-built program, no longer from a
  GNU-toolchain product.
- Limitations:
  - Verified on the QEMU model only, not on real silicon; timing is QEMU's.
  - Only the default minimal tier (FS/MPU/FPU/PRIV all off), not the
    full-feature tier.
  - The C startup file replaces GNU `start.S` (the arkcc linker does not
    provide GNU ld symbols `_stack_top`/`__bss_start`); the vector table is
    synthesised by `--vector-table`.
  - arkcc code is slower than GNU code; with SysTick following host wall
    clock the tick origin drifts by 0–2. Invariants match, but no
    instruction-level cycle comparison was done.
  - No full Ark RTOS gate run; no Ark RTOS file was modified.
