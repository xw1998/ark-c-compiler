# S180: fix the unencodable CBZ in `stm32f4xx_hal_dma.c` under COMBO `-c`, and re-measure 95-TU code bytes

**Status**: fixed, regression added, 95-TU code-byte metric and full linked image re-measured with 16-way parallelism.

## 1. Root cause

When `-fopt-cbz` fuses `CMP rX, #0` + `BEQ/BNE .L` it requires at least one instruction in the
region before `.L` (`ninstr >= 1`), but a later text pass can delete every instruction in that
region. The common case is `-fopt-brclean`:

```
    CBZ  r1, .L2
    B    .L3
.L2:
.L3:
```

brclean deletes `B .L3` (because `.L3` follows immediately), leaving `CBZ r1, .L2` aimed at the
next label — the very next executed instruction. Thumb T1 CBZ is based on `Align(PC+4, 4)` and can
only branch forward 0..62 bytes; a target at the next instruction is offset -2 and cannot be
encoded. The assembler reports:

```
arkcc: Error: CBZ/CBNZ target ".L_HAL_DMA_Init_2" is out of the 16-bit forward range (0..62 bytes, even)
arkcc: Error: assembler size pass disagrees with the emit pass (2444 bytes laid out, 2440 emitted)
```

`-S` succeeded, `-c` failed; dropping `-fopt-brclean` bypassed it. When S179 recorded the defect,
the primary 95-TU code-byte metric could only cover the other 94 TUs.

## 2. Fix

Add a final text-cleanup pass `ark_cbz_prune_function()` in `src/backend/arm/backend_arm.c`:

- Enabled only under `ARKCC_FEATURE_OPT_CBZ` with `g_config.enable_opt_cbz && !fn_user_asm`,
  preserving `OFF IS OFF` and cropped-build `C3900U` semantics; the assembler's rejection of an
  explicitly written unencodable CBZ is unchanged.
- Runs last (after `-fopt-keep`, before `arm_skip_frame_opts:`), once every text pass that can delete
  an instruction (brclean, deadblk, coal2, keep, ...) is done.
- Conservative rule: a CBZ/CBNZ with one local-label target; scanning forward skips blank lines,
  comments, label runs and transparent/marker directives; when the target label lies on the first
  executed path of the fall-through, the branch goes to the same place whether taken or not — a
  meaningless 2-byte branch — so delete it. A real instruction or data directive stops the scan; IT
  blocks are skipped.
- The big feature guard and its `#endif` comment also gain `ARKCC_FEATURE_OPT_CBZ`, so a cropped
  build with only cbz enabled still has the `ld_*` scan helpers.

After the fix `stm32f4xx_hal_dma.c` compiles with `-c` under COMBO: DMA code bytes **2,230 B**,
**922 instructions** (923 before the fix). The 4-byte size/emit disagreement was a cascade of
`.align 4` after the errored CBZ skip; once the CBZ is deleted it disappears and the assembler was
not changed.

### Regression

`tests/run_cbz_tests.py` adds a `cbzreg` fixture (empty `if` body followed by a statement, producing
`CBZ / B / .L0 / .L1`), compiled with `-fopt-vstack -fopt-addr -fopt-cbz -fopt-brclean`: asserts 0
CBZ in the text, `-c` returns 0, and the emulator returns 2. It passes with the existing cbz gate.

## 3. 95-TU code-byte re-measurement (S179 §0 frozen criteria, unchanged)

Same 95 TUs, same `BASE + COMBO` (24 `-fopt-*` flags), 95 TU × `--size-weight=0..9` run in
parallel on 16 threads (950 `-S` + `-c` runs, 0 errors, ~58 s). Code bytes = sum of ARKOBJ2 header
`code_len` from `-c`; armcc 95 objects' ELF `SHF_EXECINSTR` total **13,920 B**.

| weight | insns | code bytes (95 TU) | asm text bytes (ref) | Δbytes vs w5 | Δinsns vs w5 | byte-growing units | insn-growing units |
|---|---:|---:|---:|---:|---:|---|---|
| 0 | 6,121 | 18,110 | 255,141 | -96 | -34 | `flash_ex` | none |
| 1 | 6,133 | 18,146 | 255,893 | -60 | -22 | `flash_ex` | none |
| 2 | 6,147 | 18,166 | 257,324 | -40 | -8 | `flash_ex` | `flash_ex` |
| 3 | 6,139 | 18,138 | 256,706 | -68 | -16 | `flash_ex` | `flash_ex` |
| 4 | 6,138 | 18,130 | 256,843 | -76 | -17 | none | none |
| 5 (default) | 6,155 | 18,206 | 258,157 | 0 | 0 | 0 | 0 |
| 6 | 6,158 | 18,222 | 258,431 | +16 | +3 | `ll_utils` | `ll_utils` |
| 7 | 6,169 | 18,270 | 260,011 | +64 | +14 | `flash_ex`, `ll_utils` | `flash_ex`, `ll_utils` |
| 8 | 6,177 | 18,278 | 260,354 | +72 | +22 | `hal_cortex`, `flash_ex`, `ll_utils` | same |
| 9 | 6,184 | 18,302 | 261,122 | +96 | +29 | `hal_cortex`, `flash_ex`, `ll_utils` | same |

DMA is 922 insns / 2,230 B at every weight (no growth).

**Bar** (inherited from S179: net saving >=200 B vs w5, no unit growing, no instruction growth):
largest net saving is w0 **-96 B** < 200 B; w4 has no growth but only -76 B / -17 insns; w0–w3 and
w6–w9 each have a growing unit. **No weight 0..9 clears the bar -> none adopted, default stays 5.**

### Versus armcc

- **Code bytes**: arkc 95 TU w5 = **18,206 B** vs armcc 95 TU = **13,920 B**, **1.3078×**
  (+4,286 B) — armcc is not beaten.
- **Instructions**: arkc 95 TU w5 = **6,155** vs armcc 5,625, **1.0942×** (+530) — armcc is not
  beaten.
- The best byte weight w0 = 18,110 B is still larger than armcc's 13,920 B.

## 4. Full linked image (95 COMBO objects)

With the DMA `-c` fix all 95 COMBO objects exist, so S179's "DMA minus brclean" fallback is no
longer needed:

- 95 COMBO objects + `stdlib/src/arm/aeabi.c` object + `aeabi_divmod.s` object, linked with
  `arkcc -link --reloc-data --reloc-text -mcpu Cortex-M4`: succeeds, image **29,680 B** (old
  fallback metric 29,780 B); log `[link] note: 3 duplicate compiler-runtime symbols merged (first definition kept)`.
- Adding `--vector-table` gives the same **29,680 B** (no `Reset_Handler` in the corpus, so the
  vector table is still not triggered).
- This image is "all 95 TUs linked + two runtime objects", without startup file or linker script;
  it is not directly comparable to armcc's 13,920 B code bytes.

## 5. Full test run and pin updates

Deleting 1 meaningless CBZ shifted the fixed corpus pins of 23 test scripts (no user WIP oracle file
was touched; `tests/br_oracle.py` is unchanged and `run_brclean_tests.py` appends a mirror of the
compiler's CBZ pruning rule before comparing the final text):

- `run_framelea_tests.py`, `run_addrkeep_tests.py`, `run_ubfx_tests.py`, `run_boolfold_tests.py`,
  `run_gvn_tests.py`, `run_gbase_tests.py`, `run_arghint_tests.py`, `run_widepool_tests.py`,
  `run_bittest_tests.py`, `run_logbranch_tests.py`, `run_orphanframe_tests.py`,
  `run_fullopt_tests.py`, `run_basekeep_tests.py`, `run_poolreload_tests.py`,
  `run_cmpbase_tests.py`, `run_brclean_tests.py`, `run_3addr_tests.py`, `run_coal2_tests.py`,
  `run_fullir_tests.py`, `run_immreuse_tests.py`, `run_keep_tests.py`, `run_mem2reg_tests.py`,
  `run_vregir_tests.py` pins/per-unit tables/SHA updated to the new measurements;
- Each update reflects only the 1 deleted meaningless CBZ (1 instruction) plus the resulting
  affected-unit counts, assembly text bytes and pinned SHA changes; per-pass deltas (e.g.
  logbranch 184, brclean 192→193, bittest 50/50) keep their meanings.

Full `make OS=Windows_NT ... -j16 test` result is recorded in §6 below.

## 6. Full test result

- 16-way full run: `make OS=Windows_NT TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp'
  TMPDIR='D:\AItools\tmp' PYTHON=/d/AItools/venv/arkcc/Scripts/python.exe -j16 test`;
  all 116 `test-*` targets were launched.
- In the first pass 7 scripts still carried pre-fix corpus pins and failed: `test-keep`,
  `test-coal2`, `test-immreuse`, `test-3addr`, `test-vregir`, `test-fullir`, `test-mem2reg`.
  After updating their pins/per-unit tables to the measured values, all 7 passed on re-run with
  `-j7` (`MAKE_EXIT=0`); `test-rmir` also passed on its standalone re-run (`MAKE_EXIT=0`); every
  other target passed in the first pass.
- The `FAIL selftest a=...` line in the log is the planted negative self-check of the softfloat
  host differential test (immediately followed by `self check: comparator rejects a wrong answer
  (ok)` and `PASS: soft-float runtime matches the host on 7609386 checks`); it is not a failure.
- In total 23 scripts received pin/per-unit/SHA updates, `run_brclean_tests.py` gained the CBZ
  pruning mirror and `run_cbz_tests.py` gained the `cbzreg` regression; the 17 re-verified related
  scripts and all other full-suite targets pass.
