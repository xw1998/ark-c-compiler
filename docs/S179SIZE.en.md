# S179: byte-metric audit, `--size-weight` sweep and linked-image size

**Status**: criteria frozen and measurement complete; no source changes this round (read-only measurement and docs only). **(S180 has fixed the unencodable-DMA-CBZ defect and re-measured all 95 TUs; the historical 94-TU numbers and frozen criteria here are unchanged — see `docs/S180CBZ.en.md` for the follow-up conclusion.)**

## 0. Frozen criteria (written before measurement, unchanged afterwards)

1. **Corpus and baseline**: the same 95 TUs (`examples/ark_test/Core/Src` + `STM32F4xx_HAL_Driver/Src`),
   `-target arm -O2 -mcpu Cortex-M4 -D STM32F401xE -D USE_HAL_DRIVER --reloc-data`,
   current `BASE` + best combo `COMBO` (the 24 `-fopt-*` flags of 6,156 after S173). The baseline must
   re-measure as **6,156 instructions**; `--size-weight=5` must be byte-identical to the existing output
   without the flag (OFF IS OFF / default unchanged).
2. **Byte metric (primary)**:
   - arkc code bytes = sum of the `ARKOBJ2` header `code_len` from 95 TUs compiled each with `-c`
     (not the `.s` text length);
   - armcc comparison = sum of ELF `SHF_EXECINSTR` section sizes in the 95 `-O2` objects built with the
     same include paths and macros (`D:/AItools/tmp/s159/work_arm/*.o`), checked against the 13,920 B
     recorded in `docs/COMPARISON.md`;
   - `.s` UTF-8 text bytes (the historical 257,636 figure) is a reference column only, **not used for
     the decision**.
3. **`--size-weight` sweep**: weights 0..9 all swept; each weight measures total instruction count
   (`.s` count), total code bytes (sum of ARKOBJ2 `code_len`), total asm text bytes, and whether any
   single unit grows in instructions/bytes versus w=5. Admission bar for the recommended configuration
   (any weight): net code-byte saving versus w=5 of **>=200 B**, with **no unit growing in code bytes and
   no growth in total instruction count**; otherwise not adopted, default weight stays 5 and the compiler
   default is not changed.
4. **Beating armcc**: must satisfy both code bytes <= armcc in the same metric and instruction count
   <= 5,625; if either misses, report honestly that armcc is not beaten. If the best `--size-weight`
   is still far above armcc, state the byte-direction conclusion honestly and do not mix "a few thousand
   bytes saved against our own default" into "beats armcc".
5. **Linked image size**: compile the 95 TUs with the same `COMBO` to `-c` objects, link with
   `arkcc -link --vector-table --reloc-text` into one ARM image, record image file bytes and link log;
   also compare linking objects built with `--split_sections`. If the full 95-TU link fails due to
   unresolved symbols/duplicate definitions, record the exact failure and fall back to the "largest
   linkable closure (objects reachable from `main`/vector table)", clearly labelling the metric rather
   than pretending it is the full link. Link-time dead-code elimination would be a new linker capability;
   do not add it this round, only report whether it is necessary.
6. **Correctness/invariance**: read-only measurement, no source changes; no full `make test` (no source
   change), but verify the 6,156 baseline, w=5 equivalence with baseline, and that all measurement
   scripts are read-only and do not modify repository files.
7. **Boundary**: all conclusions hold only for this 95-TU corpus and the flags above, not generalised;
   do not alter any historical numbers in existing `docs/*`.

## 1. Items to measure

1. Byte-metric check: arkc 95-TU ARKOBJ2 `code_len` sum vs `.s` text bytes vs armcc 13,920 B.
2. `--size-weight=0..9` sweep on the best combo.
3. Linked image size for the 95 TUs and `--split_sections` comparison.

## 2. Results

### 2.1 Baseline and w=5 invariance

- On 95 TUs under the same `BASE + COMBO`: the 95 `.s` files with no `--size-weight` and with
  `--size-weight=5` are **byte-for-byte identical** (0 differing files); both also equal the S173
  baseline `D:/AItools/tmp/s174/base_combo/*.s` byte for byte (0 differing files).
- Instruction count re-measured as **6,156**; raw `.s` UTF-8 bytes total **257,427 B**
  (the historical 257,636 B differs by 209 B; reference column only, not used for decisions; the
  discrepancy source was not investigated further, likely a historical string/line-ending counting
  difference, and historical numbers are unchanged).

### 2.2 Real code-byte metric and `--size-weight=0..9`

`-c` emits an `ARKOBJ2` header whose `code_len` is the code bytes. `stm32f4xx_hal_dma.c` fails
`-c` under `COMBO` (see §2.3), so the table below is the total for the **other 94 TUs** (w=5
94-unit instructions 5,233 = 6,156 − DMA's 923, confirming the other 94 units match the baseline):

| weight | total insns (94 TU) | total code bytes (94 TU) | asm text bytes (94 TU, ref) | delta code bytes vs w5 | delta insns vs w5 | byte-growing units | insn-growing units |
|---|---:|---:|---:|---:|---:|---|---|
| 0 | 5,199 | 15,880 | 225,502 | -96 | -34 | 1 | 0 |
| 1 | 5,211 | 15,916 | 226,254 | -60 | -22 | 1 | 0 |
| 2 | 5,225 | 15,936 | 227,685 | -40 | -8 | 1 | 1 |
| 3 | 5,217 | 15,908 | 227,067 | -68 | -16 | 1 | 1 |
| 4 | 5,216 | 15,900 | 227,204 | -76 | -17 | 0 | 0 |
| 5 (default) | 5,233 | 15,976 | 228,518 | 0 | 0 | 0 | 0 |
| 6 | 5,236 | 15,992 | 228,792 | +16 | +3 | 1 | 1 |
| 7 | 5,247 | 16,040 | 230,372 | +64 | +14 | 2 | 2 |
| 8 | 5,255 | 16,048 | 230,715 | +72 | +22 | 3 | 3 |
| 9 | 5,262 | 16,072 | 231,483 | +96 | +29 | 3 | 3 |

Per-unit growth detail (versus w=5): w0 grows only `stm32f4xx_hal_flash_ex.c` +4 B; w1 same unit
+12 B; w2/w3 same unit +8 B and +1 instruction; w4 no unit grows; w6 only `stm32f4xx_ll_utils.c`
+16 B / +3 insns; w7 `flash_ex` +4 B and `ll_utils` +60 B; w8 `hal_cortex` +4 B, `flash_ex` +8 B,
`ll_utils` +60 B; w9 `hal_cortex` +4 B, `flash_ex` +8 B, `ll_utils` +84 B.

**Bar check**: the largest net saving is w0's **-96 B** (< the 200 B bar); w4 has no unit growth
(-76 B, -17 insns) but also misses 200 B; w0–w3 have unit growth; w6–w9 both grow and get larger.
**No weight in 0..9 satisfies the frozen bar -> none adopted, default stays 5, compiler default
unchanged.**

### 2.3 `stm32f4xx_hal_dma.c` `-c` failure (factual record, no source change this round)

Under `BASE + COMBO`, `stm32f4xx_hal_dma.c` succeeds with `-S` (produces a full `.s` with 923
instructions) but fails with `-c`:

```
arkcc: Error: CBZ/CBNZ target ".L_HAL_DMA_Init_2" is out of the 16-bit forward range (0..62 bytes, even)
arkcc: Error: assembler size pass disagrees with the emit pass (2234 bytes laid out, 2230 emitted):
       some line is encoded at a different width than pass 1 counted
```

- In the generated `.s`, line 21 is `CBZ r1, .L_HAL_DMA_Init_2` and line 22 is immediately
  `.L_HAL_DMA_Init_2:`. Thumb CBZ uses `Align(PC+4, 4)` as base and only reaches 0..62 bytes forward;
  a target at the next instruction (PC+2) is offset -2, an unencodable shape. The size and emit
  passes also disagree by 4 bytes.
- Dropping any single `COMBO` flag still fails; only dropping `-fopt-brclean` makes `-c` succeed
  (no further bisect of multi-flag interactions).
- Impact: the primary 95-TU ARKOBJ2 code-byte metric **lacks this unit**; only the 94-TU total is
  available this round. It is also an assembler/codegen correctness defect; per the frozen criteria
  no source change this round, recorded for a separate fix.
- `.s` text total 257,427 B = 94-unit 228,518 B + DMA's 28,909 B, self-consistent.

### 2.4 Comparison with armcc

- armcc 95 objects' ELF `SHF_EXECINSTR` total **13,920 B**, matching `docs/COMPARISON.md`; the same
  94-TU subset (excluding `stm32f4xx_hal_dma.c`, whose armcc object is 1,718 B) is **12,202 B**.
- arkc w=5 94-TU code bytes **15,976 B** vs armcc same 94 TUs **12,202 B** = **1.309x**
  (+3,774 B); even arkc's 94 TUs (without DMA) compared with armcc's full 95 TUs (13,920 B) is still
  2,056 B larger; the best byte weight w0's 94 TUs (15,880 B) is also larger than armcc's full 95 TUs.
- Instruction metric: baseline 95 TU 6,156 > armcc `-O2` 5,625 (historical docs figure 5,619).
- **Conclusion: neither code bytes nor instruction count beats armcc** (in bytes even 94 units
  versus 95 units is larger).

### 2.5 Linked image size

Measured in criteria order:

1. Compiling 95 TUs with the same `COMBO` to `-c`: `stm32f4xx_hal_dma.c` fails (§2.3), so **the 95
   baseline objects cannot be assembled** and the full 95-object baseline link cannot be formed.
2. Linking the 94 `COMBO` objects with `arkcc -link --vector-table --reloc-text -o img`: fails —
   `16 reference(s) to globals defined in another object need --reloc-data, which is off`.
3. Adding `--reloc-data`: fails — `unresolved symbol "__aeabi_lmul"`, `"__aeabi_uldivmod"` (2 each);
   adding the `stdlib/src/arm/aeabi.c` `-O2` object still lacks `__aeabi_uldivmod` (2); adding the
   `stdlib/src/arm/aeabi_divmod.s` object makes the link succeed.
4. **Largest linkable closure (per §0.5 fallback, explicitly labelled fallback metric, not the 95-TU
   baseline metric)**: 94 `COMBO` objects + 1 `stm32f4xx_hal_dma.c` object compiled with `COMBO`
   minus `-fopt-brclean` (only to bypass the §2.3 `-c` failure; that unit's flags differ from the
   baseline) + `aeabi.o` + `aeabi_divmod.o`, linked with `-link --reloc-data --reloc-text
   --vector-table`: succeeds, image **29,780 B**.
   - `--vector-table` on/off gives the same size (29,780 B) and same leading bytes: the corpus has
     no `Reset_Handler` symbol (the linker only writes/checks the vector table when `Reset_Handler`
     exists), and no object was compiled with `--vector-table`, so the flag produced no vector table
     on this corpus.
   - `--split_sections` comparison: compiling all 95 objects (DMA again using the minus-brclean
     fallback) with `--split_sections` (94 `COMBO` succeed; DMA fails with the same CBZ error) and
     linking with `aeabi.o` + `aeabi_divmod.o` succeeds at the same **29,780 B**, identical to the
     non-split link. The linker performs no section-level dead-code elimination, so `--split_sections`
     does not change image size; linker-side dead-code elimination would be a new linker capability,
     not implemented this round per §0.5, only reported.
   - The 29,780 B is a fallback-metric image containing all 95 TUs plus two runtime objects, no
     startup file / linker script; it is not directly comparable with armcc's 13,920 code bytes and is
     not presented as the 95-TU baseline-metric image.

### 2.6 Correctness/invariance self-check

- Measurement scripts and temporary outputs all live outside the repo in `D:/AItools/tmp/s179/`;
  no source changes in the repo, only this task's docs changed.
- Baseline re-checked at 6,156 instructions; w=5 and no-flag 95 `.s` files byte-identical (and equal
  to the S173 baseline).
- No source change, so per §0.6 no full `make test`.
- Boundary: conclusions hold only for these 95 TUs and the `BASE + COMBO` flags, not generalised.

## 3. Conclusion

1. **Byte metric does not beat armcc**: arkc 94 TU (w5) 15,976 B vs armcc same 94 TU 12,202 B
   (1.309x); the 94 TU alone also exceed armcc's full 95 TU 13,920 B; w0's smallest 94-TU figure
   15,880 B is still above 13,920 B. Instruction metric 6,156 > 5,625 (historical 5,619).
2. **No `--size-weight` 0..9 admitted**: largest net saving vs w5 is only -96 B (<200 B), and every
   weight except w4/w5 has a unit growing in bytes; default stays 5, default value unchanged.
3. **Linked image**: the 95 `COMBO` objects are unavailable because of the DMA `-c` failure; the
   fallback metric (94 COMBO + DMA minus `-fopt-brclean` + aeabi runtime) image is 29,780 B;
   `--split_sections` does not change image size; `--vector-table` did not fire because the corpus
   has no `Reset_Handler`.
4. **New defect found**: `stm32f4xx_hal_dma.c` under `COMBO` fails `-c` with an unencodable CBZ
   (target is the next instruction) and a 4-byte size/emit pass disagreement; dropping only
   `-fopt-brclean` bypasses it. No source change this round; left for a separate fix.
