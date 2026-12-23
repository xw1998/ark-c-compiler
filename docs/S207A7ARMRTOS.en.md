# S207: Full arkcc build of Cortex-A7 Ark RTOS and QEMU run to verify compilation accuracy

**Status**: the §2 criteria were frozen before implementation and were not
changed after reading results; §5 is backfilled with implementation, defect
fixes and measurements. S206 closed the `-O` presets; this batch takes a much
heavier target: hand the whole Cortex-A7 (i.MX6ULL, QEMU `mcimx6ul-evk`)
Ark RTOS to arkcc, compile and link it into an image, run it in QEMU, and
check the serial log against Ark RTOS's existing A7 kernel gate
`judge()`. The deliverable is "an image built by arkcc passes the gate";
every problem found is fixed in arkcc or adapted in the copy, never by
relaxing the criteria.

## 1. Goal and scope

User direction: "Next, use arkcc to fully compile the A7 Ark RTOS and run the
compiled image on QEMU to verify compilation accuracy; do not touch the Ark
RTOS repository or its code — copy Ark RTOS into your working directory if
you need to build."

Scope:
1. Copy Ark RTOS into the compiler repo's working directory (copy directory
   `.tmp_scan/arkrtos_a7`, ignored by git); the original Ark RTOS repository
   is **read-only and untouched**;
2. Compile 89 C sources with arkcc (`-target arm -mcpu Cortex-M7 -O2 -c
   --reloc-data --reloc-text -ffunction-sections -fdata-sections`, the same
   invocation shape as S205/S206); assembly is linked by `arkcc -link`;
3. Run on QEMU 11.1.4 `mcimx6ul-evk -cpu cortex-a7 -icount shift=3` and feed
   the serial log to Ark RTOS's `tools/qemu_a7_kernel_gate.py::judge()`;
4. When a defect is found, fix arkcc (or adapt only the copy for
   Thumb/QEMU/arkcc); keep the criteria unchanged;
5. Remove all temporary debug code and stray artifacts from the copy, then
   rebuild arkcc without the temporary dump block and confirm no regression
   (full recompile + relink + rerun + judge).

## 2. Frozen criteria (before implementation; not changed after reading)

The criteria are exactly Ark RTOS's `tools/qemu_a7_kernel_gate.py::judge(text)`;
its problem list must be empty:

1. **Boot banner**: the log contains `[ark] mcimx6ul-evk cortex-a7 bring-up`;
   no `[A7 FATAL]`, no `[STK]`;
2. **Task A rounds**: at least 6 `[A] round=(\d+)`;
3. **Task B wake-ups**: at least 5 `[B] woke, round=(\d+)`;
4. **SVC path**: `SVC_MISMATCH` count is 0 and `svc_ok` at least 5;
5. **Tick and millisecond deltas**: at least 5 non-zero `d_tick` values,
   all within 900–1100; at least 5 non-zero `d_ms` values, all within
   470–530;
6. **Trap stacks**: at least 3 `[ark] tstack a=.. b=.. idle=..` blocks,
   non-zero, 8-byte aligned, adjacent spacing ≥4096 (`TRAP_STACK_BYTES`),
   all distinct.

Additional constraints (self-imposed, frozen with the criteria):

7. **Full compile**: all 89 C sources `-c` rc=0, zero failures; link rc=0;
8. **Build**: arkcc host build adds 0 warnings; total stays at the 103
   baseline;
9. **Run window**: QEMU runs continuously for ≥60 s (enough for 6 A rounds /
   5 B wake-ups);
10. **No relaxation**: do not modify any rule of `judge()`, do not modify any
    file of the original Ark RTOS repository.

## 3. Implementation

### 3.1 arkcc defects fixed (compiler repo)

| # | Symptom | Root cause | Fix |
|---|---|---|---|
| 1 | Global store dropped at `-O2` (`s_switch_ready = 1` vanished from the switch-enable path) | `rme_constprep()`'s liveness fold only excluded `RM_STORE` for `leafplan`, but the wide pool (S145) also has one scratch and non-leaf functions can enter it; when emission later refuses the fold, the store has no register left | `src/backend/arm/backend_arm.c`: fold condition also checks `g_config.enable_opt_widepool` |
| 2 | Pool words of two different symbols merged into one (scheduler `next` read the wrong symbol) | `-fopt-poolreload` / `-fopt-cmpbase` grouped "pool label followed by `.word <number>`" by value; two symbol pool words carrying `.arkdatasymw <name>` (value always 0) were treated as the same constant | `src/backend/arm/backend_arm.c`: both pool-label scans look upward for the nearest non-empty, non-comment line and skip the label if it starts with `.arkdata` |
| 3 | Character constants in `#if` always 0: `(defined(__ARM_ARCH_PROFILE) && (__ARM_ARCH_PROFILE == 'A'))` evaluated false, `arkrtos_svc_call.h` picked the wrong branch and the SVC wrapper lost its `lr` save | `parse_primary()` had no character-constant branch; `'A'` read as 0 and did not consume the quote (C99 6.10.1 requires support) | `src/preproc.c`: character-constant branch in `parse_primary()` (`\n \t \r \a \b \f \v`, `\x`, octal, escapes; multi-char takes last byte) |
| 4 | Extended inline asm wrote only the template: `mrs/mrc/ldrex` outputs were not stored back, inputs were not loaded, `%0..%3` was plain text substitution | `IR_ASM` `outputs/inputs` were never evaluated; the ARM backend dropped every operand | `include/ast.h`, `src/parser.c`, `include/irgen.h`, `src/irgen.c`, `src/compiler.c`, `src/backend/arm/backend_arm.c`: parse `"constraint"(expr)` operands; when the ARM backend is selected irgen loads inputs and stores outputs (`+` read-write); the ARM backend pops inputs into `rN`, runs the template, pushes outputs back; other backends keep the old text path byte-identical |
| 5 | A-profile system instructions could not be assembled: `MRS/MSR CPSR/SPSR`, `MRC/MCR p15`, `MRRC/MCRR p15`, `CPS #mode`, `SRSDB/SRSIA`, `RFEIA/RFEDB`, `YIELD` | Assembler only had M-profile encodings | `src/backend/arm/backend_arm.c`: Thumb-2 encodings added (each checked against GNU as) and registered as 32-bit |

### 3.2 Platform adaptation in the copy (copy only; original repo untouched)

1. **Thumb SVC decoding**: arkcc's ARM backend emits Thumb-2 only; SVC is the
   16-bit `0xDFxx` (or 32-bit `0xF7F0 0xA0xx`). The copy's
   `arkrtos_port_syscall_num()` decodes by the frame CPSR T bit, keeping the
   A32 path;
2. **CPSR T bit**: QEMU's `mrs` reads back CPSR without the T bit in Thumb
   state; the copy's `a7_cpsr_read()` ORs `0x20`; constructed/restored frames
   also carry the T bit, otherwise a task lands in ARM state after the first
   switch;
3. **A-profile branch selection**: the A-profile condition in
   `arkrtos_svc_call.h` adds `|| defined(__ARK_CC__)` (needed with fix 3 for
   `#if` to evaluate correctly); 21 SVC-number macros in `arkrtos_def.h` drop
   their parentheses so `svc #` sees a plain numeric literal;
4. **Assembly entry**: the copy adds `arkrtos_context_arkcc.s` and
   `start_arkcc.s` (Thumb entry and `a7_vectors`), referenced by
   `arkrtos_a7_platform.c`.

## 4. Boundaries

- The criteria cover the 6 observable behaviours of the A7 kernel gate only;
  they are not a full kernel regression;
- The assembler only gained the A-profile instruction shapes this image uses
  (`CPSR/SPSR` with `_fields`, `p15` `MRC/MCR/MRRC/MCRR`, `CPS #mode`,
  `SRSDB/SRSIA sp!, #mode`, `RFEIA/RFEDB`, `YIELD`); other coprocessors and
  addressing shapes still error as before;
- Debug prints in the copy slow boot significantly (serial busy-wait under
  `-icount shift=3`); all were removed before the final reading.

## 5. Measurements (backfilled after implementation; §2 unchanged)

### 5.1 Full compile and link

- All 89 C sources `-c` rc=0 (0 failures); `start_arkcc.s` /
  `arkrtos_context_arkcc.s` assembled by arkcc;
- 94 objects linked (89 C + 2 asm + `aeabi` / `aeabi_divmod` / `aeabi_float`),
  rc=0, `[link] note: 35 duplicate compiler-runtime symbols merged`;
- Image `a7_image.bin` 123,896 bytes (sha256
  `1106f40388df2d54da0a7b00c386126908e68c8c790c43020ab2b3d6a929caa2`), ELF
  `a7.elf` 127,992 bytes (sha256
  `6674d11b6040c650c486674459c6bcfc138fa3ab2f4c3d876e2703fea00f477c`),
  entry `0x80000001`.

### 5.2 QEMU run and judge reading

QEMU 11.1.4, `-M mcimx6ul-evk -cpu cortex-a7 -m 512M -icount shift=3`,
70 s wall clock (timeout exit 124 is expected):

| Item | Reading |
|---|---|
| Boot banner | `[ark] mcimx6ul-evk cortex-a7 bring-up` |
| `[A] round` | 51 rounds (round=0..50) |
| `[B] woke` | 51 |
| `svc_ok` / `SVC_MISMATCH` | 51 / 0 |
| `d_tick` | 0 on the first round, then 1000 throughout |
| `d_ms` | 0 on the first round, then 500 throughout |
| `tstack` | a=80206538 b=80207538 idle=80226538 (8-byte aligned, spacings 4096 and 126976, both ≥4096) |
| `[A7 FATAL]` / `[STK]` | 0 / 0 |
| **`judge()` result** | **empty list (all pass)** |

### 5.3 Cleanup and regression re-check

- After removing all temporary debug prints from the copy (port entry/exit
  frames, switch-landing frame, task `dbg`, main `dbg`), port/task/main were
  recompiled, relinked and rerun; judge still passes (first round
  `tick=0 d_tick=0 ms=0 d_ms=0`; all non-zero values fall in range);
- After removing the temporary `ARKCC_RME_DBG` dump block from
  `backend_arm.c`, arkcc was rebuilt: host build EXIT=0, 103 warnings (the
  baseline, none new); the new arkcc recompiled all 89 sources (all 0),
  relinked, ran 70 s, and judge returned an empty list (§5.2 is this run);
- Stray `.s`/`.ld` artifacts mistakenly written to the copy root were
  cleaned up.

### 5.4 Unmet / not done

- Full `make test` was not run (per the unified-gate rule; needs user
  permission);
- The criteria cover the A7 kernel gate only; SMP, FPU, paging and other A7
  configurations were not enabled in this batch.
