# S182: Narrow literal-pool loads (`-fopt-litnarrow`)

**Status**: pre-registered (criteria frozen before implementation; not revised after measurement).

## 0. Background

After S181 the 95-TU code byte count is 17,256 B (armcc `-O2` 13,920 B; gap 3,336 B).
A census of the ON arm (`COMBO + -fopt-poolshare`) `out.s` / `out.o` shows:

- All 380 `LDR rX, .Llit_*` sites are 32-bit `LDR.W` (`df f8 .. ..` / `f8d0|f`),
  even when the pool is within the 16-bit reach; Thumb has a 16-bit LDR literal
  (`01001 Rt imm8`, r0-r7, forward `0..1020 B` from the aligned PC, step 4) that would
  save 2 B at each site.
- Reach: OFF arm 338/380, ON arm 284/380 are inside the 16-bit range.

## 1. Frozen criteria (before implementation; not revised after measurement)

On the 95-TU corpus, baseline `COMMON + BASE + COMBO + -fopt-poolshare`, primary metric is the
LE u32 `code_len` at offset 8..12 of the `-c` `ARKOBJ2` object (instruction count and `-S` text
bytes are reference only):

1. **Threshold**: `-fopt-litnarrow` saves at least **200 B** of total code bytes vs. the OFF
   arm, with no unit growth, no change in per-unit instruction count (only encoding width
   changes) and the same function set; otherwise it is not adopted.
2. **OFF IS OFF**: without the flag and with `-fno-opt-litnarrow`, the `-c` code bytes and `-S`
   text are byte-identical per unit; `-S` text is byte-identical to the S181 ON arm (this
   channel changes only assembler encoding width, not backend text).
3. **Shape**: inside the object only "an original 4-byte `LDR rX,<label>` becomes a 2-byte
   `LDR rX,<label>` (r0-r7, 4-byte-aligned target, forward `0..1020 B` from the aligned PC)"
   is allowed; all other instruction bytes and relocation contents are unchanged; sites that
   select it must satisfy the range above, out-of-range sites stay 32-bit `LDR.W`.
4. **Semantics**: executable fixtures (resident literal, 3 functions sharing a pool, `>4,095 B`
   far-site fallback) give identical return values, SRAM snapshots and sp in both arms; for the
   95 TU every selected site is checked with unicorn to load the same value as the 32-bit
   baseline.
5. **Crop**: with `-DARKCC_FEATURE_OPT_LITNARROW=0`, `-fopt-litnarrow` is rejected by name
   (`C3900U`), and the no-flag product is byte-identical to the full build.

## 2. Expected gain (pre-implementation estimate, not a criterion)

284 reachable sites in the ON arm × 2 B ≈ **568 B**, expected 17,256 → **about 16,688 B**
(about 1.199× of armcc 13,920 B; still above armcc).
