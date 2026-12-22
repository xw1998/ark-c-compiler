# S205: Compiling the Ark RTOS MPS2-AN386 default tier with arkcc and running it on QEMU (pre-registered criteria)

**Status**: pre-registered criteria (frozen before implementation; readings
to be filled in). This batch tests arkcc itself only: every C source of the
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

## 4. Readings (to be filled in)

(The criteria were frozen before the first QEMU reading of this batch;
readings, log excerpts and the arkcc change list are back-filled here after
measurement, in both languages.)

## 5. Conclusions and limitations (to be filled in)
