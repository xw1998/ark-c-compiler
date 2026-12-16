# S173: compare-chain constant base subtraction (`-fopt-cmpbase`) — Best 15 arm **6,764 (-173, -2.49%)**, Best 15 + fullir + mem2reg arm **6,430 (-173, -2.62%)**, best stack **6,167 (-173, 1.096x armcc)**; below the 200 bar, off by default (opt-in); armcc still not beaten

**Conclusion**: a compare chain `LDR rD, .Llit_v; CMP rX, rD; BEQ/BNE` reloads the same 32-bit
constant into the same scratch register at every site.  `-fopt-cmpbase` is a text-layer
whole-function pass that merges adjacent sites with the same source/destination and the same
target into runs; if the function's PUSH list already saves a callee-saved register that the
body never mentions, it becomes the holder: one base constant `B` is loaded after the prologue
PUSH, the first site's load becomes `SUB rD, rX, rH`, later site loads are deleted, and every
site compare is rewritten to `CMP rD, #(v - B)`.  Modulo 2^32 the Z flag is unchanged, so only
`BEQ`/`BNE` are rewritten; `BLS` etc. stay untouched.  PUSH/POP lists, the stack frame and `sp`
offsets never change.

All four arms save exactly **173 instructions**, and only
`HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c` changes: Best 15
**6,937 → 6,764 (-173, -2.49%)**, bytes **276,870 → 272,801 (-4,069)**; Best 15 + fullir +
mem2reg **6,603 → 6,430 (-173, -2.62%)**, bytes **266,933 → 262,864 (-4,069)**; 12-switch
recommended pipeline **7,172 → 6,999 (-173)**, bytes **285,395 → 281,326 (-4,069)**; best stack
**6,340 → 6,167 (-173)**, bytes **261,705 → 257,636 (-4,069)**.  Gain **173 < 200 bar** →
off by default (opt-in); **armcc `-O2` (5,625) still not beaten**: best stack **6,167 / 5,625 =
1.096x, 542 instructions (+9.6%) over**.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TU, `-O2`) | **6,937** instructions / 276,870 bytes |
| Best 15 + `-fopt-cmpbase` | **6,764** / 272,801 (-173, -4,069 bytes) |
| Best 15 + fullir + mem2reg (off) | **6,603** / 266,933 |
| Above + `-fopt-cmpbase` | **6,430** / 262,864 (-173, -4,069 bytes) |
| 12-switch recommended pipeline | 7,172 → **6,999** (-173, -4,069 bytes) |
| Best stack (off) | **6,340** / 261,705 |
| Above + `-fopt-cmpbase` | **6,167** / 257,636 (-173, -4,069 bytes) |
| **Largest net gain** | **-173 instructions (-2.62%), -4,069 bytes** |
| Changed units | **1 / 95** on every arm (only `stm32f4xx_hal_dma_ex.c`) |
| Growing units | **0** (all arms) |
| Against armcc `-O2` (5,625) | Best 15 1.202x; fullir+mem2reg 1.143x; recommended 1.244x; best stack **1.096x** |
| Still short of armcc | best stack is still **542 instructions (+9.6%)** over |
| Differential execution | firing fixture 94→91 (fullmem/stack 89→86): return value 20, 512-byte SRAM snapshot and sp agree; two-site fixture 62→62 byte-identical |
| Default | **off** (`-fopt-cmpbase` opt-in, `ARKCC_FEATURE_OPT_CMPBASE` croppable; gain 173 below the 200 bar) |

## 1. What this pass does

`-fopt-cmpbase` is a text-layer whole-function pass reusing the `lv_pass` infrastructure
(`keep_only == 5`).  The wrapper `ark_cmpbase_function` runs up to 4 rounds of `lv_pass`,
called before `ark_poolreload_function` when `g_config.enable_opt_cmpbase && !fn_user_asm`:

1. **Legality prefix**: the same whole-function legality checks as `-fopt-poolreload` — no `!`
   writeback, `BX` only `BX lr`, instructions writing bit 15 must be `POP`, `bsx != 2`; the first
   instruction must be `PUSH {..., lr}`, every `POP` with `pc` matches `pushmask & ~bit(lr)`;
   label names longer than 39 characters decline the function.
2. **Free holder**: pick from `{9,6,10,11,4,5,7,8} ∩ pushmask ∩ ~usedmask` (at most 4),
   where `usedmask` covers every explicit/implicit register in the body; PUSH/POP, the frame and
   `[sp, #off]` are never modified.
3. **Pool values and sites**: scan `.Llit*` labels whose next line is `.word <number>` into a
   value table and count references to each label on token boundaries; recognise adjacent
   `LDR rD, .Llit_*; CMP rX, rD; BEQ/BNE` triples with no instruction or referenced label in
   between, `CMP` line class A (`la[CMP] & bit(dest) == 0`), `sr != d`, and all three lines
   verified by `lv_same`.
4. **Runs**: adjacent sites with the same `dest`/`src` separated only by non-instructions and
   unreferenced labels (`cbref == 0`) form a run; a candidate base label must be after the
   prologue and PC-relative reachable within
   `(cnt+2)*4 + 8 + 4*(CB_MAX_HOLD+1) <= 3900`; every site's `v - base` must be an 8-bit
   rotated immediate (`cb_modimm_ok`); base selection is greedy by uncovered `Σ(len-1)` and
   requires `gain >= 2`.
5. **Rewrite**: insert one `LDR rH, <lab>` after the prologue PUSH per base; change each run's
   first `LDR rD, .Llit` to `SUB rD, rX, rH`, delete later site `LDR`s, and change every site
   `CMP rX, rD` to `CMP rD, #(v - B)`; `BEQ`/`BNE` are kept as-is.  Splice via `pp_splice`, set
   `g_bk_longlist = 1`, return the change count.

## 2. Legality and boundaries

- **Only `BEQ`/`BNE` are rewritten**: `SUB rD, rX, rH` computes the difference mod 2^32;
  equality of `CMP rD, #diff` matches `CMP rX, #v` (same Z).  Unsigned ordering comparisons
  (`BLS`/`BHS` etc.) do not preserve order under borrow and are never rewritten; site scanning
  accepts only `BEQ`/`BNE`.
- **The holder never clobbers a live value**: candidates come only from saved callee-saved
  registers the body does not mention; with none available the function is declined.  PUSH/POP,
  `SUB/ADD sp` and in-frame offsets are untouched.
- **Immediates must be encodable**: `cb_modimm_ok` verifies each `v - B` is an ARM 8-bit
  rotated immediate, otherwise that base does not cover the run.
- **Fail-closed**: any legality/reparse/`lv_same` failure returns 0 and leaves the function
  byte-identical.
- **OFF IS OFF**: all 95 units on the Best 15 / fullir+mem2reg / recommended-12 / best-stack
  arms are byte-identical with and without `-fno-opt-cmpbase`, pinning 6,937 / 6,603 / 7,172 /
  6,340.

## 3. Implementation and switches

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_cmpbase;` (`-fopt-cmpbase`) |
| `src/config.c` | default `0`; parses `-fopt-cmpbase` / `cmpbase` (`=0/1` / `-fno-`); `ark_log` prints `opt_cmpbase=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_CMPBASE`: 0 for `STM32_MIN` or when `SSA_EMIT` is cropped, else 1; `ARKCC_NEED_LV` includes the macro |
| `src/main.c` | when compiled out, refused by name: `Fatal error: C3900U: -fopt-cmpbase is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | new `lv_pass(..., keep_only == 5)` branch; `cb_modimm_ok`; free-holder selection, pool-value table/reference counts, site/run detection, greedy base choice, prologue base loads and `SUB`/`CMP #imm` rewrite; `ark_cmpbase_function` wrapper (up to 4 rounds); `LV_LAB_CAP`/`cp_parse` conditions and keep helper guards widened to `POOLRELOAD \|\| CMPBASE` |
| `Makefile` | `test-cmpbase` target, wired into the `test:` aggregate |
| `tests/run_cmpbase_tests.py` | 6 gate groups (OFF IS OFF four arms / pins and per-unit / function set / rewrite-shape invariants / 2 fixtures differential execution / cropped build C3900U) |

## 4. Measurements

### 4.1 Per unit and per arm

Only `HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c` changes; the other 94 units
are byte-identical, no unit grows, and the function set is unchanged:

| Arm | unit off | unit on | corpus off | corpus on | bytes off → on |
|---|---:|---:|---:|---:|---:|
| Best 15 | 1,239 | 1,066 | 6,937 | **6,764** | 276,870 → 272,801 |
| 12-switch recommended pipeline | 1,245 | 1,072 | 7,172 | **6,999** | 285,395 → 281,326 |
| Best 15 + fullir + mem2reg | 1,239 | 1,066 | 6,603 | **6,430** | 266,933 → 262,864 |
| Best stack | 1,236 | 1,063 | 6,340 | **6,167** | 261,705 → 257,636 |

All four arms save **173 instructions**, **below the 200 bar** → off by default (opt-in), not
added to the recommended pipeline.

### 4.2 Rewrite-shape invariants

On every arm the changed unit satisfies:

- PUSH/POP lists, `SUB/ADD sp` immediates, label set, branch lines and `.word` literals are
  identical;
- after dropping the four rewritten line kinds (pool `LDR`, 3-register `SUB`, `CMP #imm`,
  `CMP reg,reg`), the residual body multiset with masked register names is identical;
- pool `LDR` **291 → 58**, 3-register `SUB` **0 → 60**, immediate `CMP` **5 → 240**,
  register `CMP` **260 → 25**; all 235 new immediate `CMP`s are encodable modified immediates;
- two base loads appear after PUSH (`LDR r9, .Llit_3_0_2`, `LDR r6, .Llit_3_0_6`); `r9`/`r6`
  appear nowhere in the off body outside PUSH/POP, exactly the spare slots pushpop pads in for
  8-byte alignment.

Combined with `-fopt-poolreload`, MultiBuffer on the stack arm goes from 1,236 to 1,063 with
cmpbase alone and **1,059** with poolreload added on top (-4 more).

### 4.3 Differential execution

Same methodology as before: identical off/on return value + 512-byte SRAM snapshot + sp equal
at return:

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `compare_runs` | real call forces a PUSH spare; two runs of three same-result compares (`0x4002004x..68`) | 94 (fullmem/stack 89) | 91 (fullmem/stack 86) | agree (return value 20) |
| `two_site_pair` (declining) | only a 2-site run, gain 1 below the bar of 2 | 62 | 62 | byte-identical |

### 4.4 Switch semantics

- `OFF IS OFF`: all 95 units on the four arms (6,937, 6,603, 7,172, 6,340) are byte-identical
  without the flag and with `-fno-opt-cmpbase`.
- Cropped build (`-DARKCC_FEATURE_OPT_CMPBASE=0`): `-fopt-cmpbase` is refused by name
  (`C3900U`); without the flag output is byte-identical to the full build.

## 5. Why armcc is still ahead

1. **The gain comes from one function**: only `HAL_DMAEx_MultiBufferStart_IT` satisfies all three
   conditions at once — a spare callee-saved slot in PUSH (pushpop alignment padding), a
   contiguous run of >=3 same-source/same-destination/same-result compares, and differences
   from some base that are all 8-bit rotated immediates; it contributes -173 while the other 94
   units are 0.
2. **The holder condition is tight**: keeping the frame untouched means only "saved but idle"
   registers qualify; in ordinary functions every pushed register is used by the body and the
   function is declined.  Allowing frame widening with matching `SUB/ADD sp` shrinking would
   cover more functions but needs the frame/parity handling poolreload has; left for later.
3. **Same-result grouping limit**: only adjacent compares with the same true target form runs
   of >=3 sites; if-else chains returning different values are split by the compiler into
   separate `MOV`/`B` blocks, so sites are not contiguous and cannot merge.
4. **The remaining gap is structural**: MOV/LOAD shapes in the hottest functions
   `HAL_RCC_OscConfig` and `HAL_DMA_IRQHandler`, address-taken local objects, and the 64-bit
   local in `HAL_RCC_GetSysClockFreq` need larger structural work.
5. **The best arm is still 542 instructions (+9.6%) over**: 6,167 / 5,625 = 1.096x; beating
   armcc still needs further structural and allocation-model changes.

## 6. Reproduce

```bash
# Gate (four-arm 95 TU comparisons, rewrite-shape checks, differential execution, cropped build)
make test-cmpbase
# Four-arm measurement script (local temp dir)
python D:/AItools/tmp/s173/measure_cmp.py
```

## 7. Conclusion

- `-fopt-cmpbase` implements compare-chain constant base subtraction: a saved-but-unused
  register from PUSH holds a base, the first site becomes `SUB`, later site loads disappear and
  compares become immediates; all four arms save **173 instructions (-4,069 bytes)**, Best 15
  **6,937 → 6,764 (-2.49%)**, Best 15 + fullir + mem2reg **6,603 → 6,430 (-2.62%)**,
  recommended pipeline **7,172 → 6,999**, best stack **6,340 → 6,167**.
- Gain 173 < 200 bar → **off by default (opt-in)**; `OFF IS OFF` holds byte-for-byte, cropped
  builds refuse by name (`C3900U`), `test-cmpbase` is green, and no unit grows.
- **armcc still not beaten**: best stack 6,167 / 5,625 = **1.096x**, 542 instructions (+9.6%)
  over; Best 15 + fullir + mem2reg + cmpbase 1.143x, recommended pipeline 1.244x.
