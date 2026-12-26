# S214: Read-only census of candidate B (spill reloads and early-exit branch layout)

English | [中文](S214CANDIDATEB.md)

**Status**: this batch is a **read-only census** (2026-12-26, HEAD `79757d7`
plus the uncommitted working-tree WIP; HEAD alone cannot build because
`src/compiler.c` uses the `opts->preinclude` field that exists only in the WIP
`include/compiler.h`). Apart from adding the two versions of this document
(Chinese/English), nothing in source, tests or pins changes, and the full
gate is not run. Section 2 holds every reading; section 3 freezes the verdict
from the readings: **candidate B is not funded as defined**, and records a
real miscompilation found on the way (to be fixed in a separate batch).

---

## 0. Measurement rules (frozen before measuring)

1. **Corpus**: the same 95 TUs as `docs/S212SIZEGAP.md` /
   `docs/S213O2PRESET.md` section 0 (`examples/ark_test/Core/Src` +
   `Drivers/STM32F4xx_HAL_Driver/Src`), the same `-I` set and macros
   `STM32F401xE` / `USE_HAL_DRIVER`.
2. **arkcc**: the `arkcc.exe` built from the current working tree,
   `-target arm -O2 -mcpu Cortex-M4 --reloc-data`. **The existing pin is
   re-checked first**: the 95 TU total is **5,059 instructions / 12,516 code
   bytes / 215,208 text bytes**, item-by-item identical to the S213 section 3
   ON pin (section 2.6).
3. **Byte rules**:
   - The sample function is measured per instruction from disassembly
     (objdump); **`.word` pool words and `nop` padding are listed separately**
     and are not counted as "instruction bytes".
   - **GNU as treats `.align 4` as 16-byte alignment**, so assembling the
     `-S` text with GNU as inserts nop artifacts: 31 instructions / 102 B in
     the sample function, 35 / 116 B in the whole TU. The built-in assembler
     of arkcc reads `.align 4` as 4 bytes (`docs/LITPOOL.md`), so that padding
     is **not attributed to arkcc codegen** and only appears as its own line.
   - Primary comparison = instruction bytes + pool words: sample function
     arkcc 1,360 + 52 = 1,412 B, gcc 784 + 32 = 816 B. The `-c` object
     `ARKOBJ2` header LE u32 `code_len` at offset 8..12 is also given: this TU
     is 1,456 B.
4. **Stack-slot rule**: encoding width of `ldr/str [sp, #n]` is 2 B when the
   base register is r0-r7, there is no `.w`, the offset is <= 1020 and 4-byte
   aligned; otherwise 4 B. This matches objdump for the sample function item
   by item (all 12 references are 2 B). A "reload site" = a `ldr` from a slot
   that had a `str` earlier in the same function. The corpus figure is read by
   text rule (limitation in section 6).
5. **Early-exit rule**: an "early-exit site" is a `B .Lepi_<fn>` whose `B` is
   not the fall-through instruction right before the epilogue label (checked
   by hand for the sample and for every corpus hit).
6. **Scope**: every conclusion holds only for these 95 TUs, these flags and
   the current codegen; nothing is extrapolated; no historical number in
   `docs/*` is changed.

---

## 1. Goal (user instruction)

> "Do a read-only census of candidate B (spill reloads and early-exit branch
> layout) first; freeze the criteria once the numbers are out."

This batch answers two things:

1. What is the **upper bound of the saving** of candidate B's two channels
   (spill reloads, early-exit branch layout) on the sample function
   `HAL_DMAEx_MultiBufferStart_IT` and on the 95 TU corpus;
2. Whether those numbers can carry a project. Verdict: **no** (section 3):
   spill reloads top out at 28 B on the sample (4.9% of the 576 B gap to
   gcc) and at 188 B on the corpus (1.5% of 12,516 B); early-exit branch
   layout ties gcc (18 B vs 18 B) and saves **0 B** on the corpus. The big
   gap lives elsewhere (section 2.7).

---

## 2. Read-only census

### 2.1 Sample function totals

Sample function = `HAL_DMAEx_MultiBufferStart_IT` in
`stm32f4xx_hal_dma_ex.c` (one of the largest functions in the corpus; five
expansions of the `HAL_DMA_CLEAR_FLAG` compare chain live in it).

| Metric | arkcc `-O2` | gcc `-O2` |
|---|---:|---:|
| Instructions (excluding nop / `.word`) | 557 | 292 |
| Instruction bytes | 1,360 | 784 |
| `.word` pool words | 13 / 52 B | 8 / 32 B |
| Instructions + pool | 1,412 | 816 |
| nop padding from GNU as `.align 4` (external semantics, excluded) | 31 / 102 B | 0 |
| objdump function size (with padding; nm size `0x5ea`) | 1,514 | 816 |

Prologue `stmdb sp!, {r4-r11, lr}` (4 B) and epilogue
`ldmia.w sp!, {..., pc}` (4 B) are shared once; gcc uses `push {r4, r5, r6}`
plus three copies of `pop; bx lr`.

### 2.2 Channel one: spill reloads (sample function)

**Stack-slot detail** (12 references / 24 B, all 2 B encodings):

| Slot | `str` | `ldr` | Bytes | Note |
|---|---|---|---:|---|
| `[sp, #8]` | 1 (`str r1`) | 1 (`ldr r1`) | 4 | argument r1 spilled, reloaded before `BL` |
| `[sp, #16]` | 1 (`str r2`) | 1 (`ldr r2`) | 4 | argument r2 spilled, reloaded before `BL` |
| `[sp, #24]` | 1 (`str r3`) | 1 (`ldr r0`) | 4 | argument r3 spilled, reloaded before `BL` |
| `[sp, #32]` | 1 (`str r0`) | 1 (`ldr r3`) | 4 | r0 parked inside the compare chain |
| `[sp, #40]` | 2 | 1 | 6 | status value 0 stored and reloaded at the end |
| `[sp, #72]` | 0 | 1 | 2 | incoming argument `DataLength` (5th), not a spill |
| **Total** | **6** | **6** | **24** | of which 5 reload sites / 10 B |

- **Duplicate reload of the same slot into the same register = 0**: after
  each `ldr` the register is overwritten with a different value; there is no
  second load to save.
- **Frame**: `sub sp, #52` (2 B) + `add sp, #52` (2 B) = 4 B; it only goes
  away if every slot goes away.
- **Full elimination upper bound = 24 B + 4 B = 28 B** (plus 2 B if the
  status init `mov.w` narrows to `movs`, but that is section 2.5's narrowing
  channel, not spill reload) = **2.1%** of the function's 1,360 B and **4.9%**
  of the 576 B gap to gcc.
- Why it cannot go away: all five slots span a single `BL`
  (`DMA_MultiBufferSetConfig`), while r4-r11 are already saturated by the
  compare chains of five `__HAL_DMA_CLEAR_FLAG` expansions (the prologue
  pushes nine registers, then `sub sp, #52`). Keeping those slots in
  registers means redoing register allocation / cross-call allocation: a big
  change for less than 5%.

### 2.3 Channel one, corpus amplification (95 TU)

Scanned per function from the `-S` text (`ldr/str [sp, #n]`, reload sites,
`sub/add sp` frames):

| TU | Function | Slots | Slot reference bytes (ld+st) | Reload sites / bytes | Frame bytes (sub+add) |
|---|---|---:|---:|---:|---:|
| `stm32f4xx_hal_dma_ex.c` | `HAL_DMAEx_MultiBufferStart_IT` | 6 | 24 | 5 / 10 | 4 |
| `stm32f4xx_hal_rcc.c` | `HAL_RCC_GetSysClockFreq` | 3 | 24 | 3 / 6 | 4 |
| `stm32f4xx_hal_gpio.c` | `HAL_GPIO_Init` | 1 | 22 | 9 / 18 | 4 |
| `stm32f4xx_hal_gpio.c` | `HAL_GPIO_DeInit` | 1 | 22 | 8 / 18 | 4 |
| `stm32f4xx_hal_flash_ex.c` | `HAL_FLASHEx_Erase` | 1 | 14 | 4 / 8 | 4 |
| `main.c` | `SystemClock_Config` | 4 | 8 | 0 / 0 | 4 |
| `stm32f4xx_ll_utils.c` | `LL_SetFlashLatency` | 1 | 8 | 2 / 4 | 4 |
| `stm32f4xx_hal_flash_ex.c` | `HAL_FLASHEx_OBProgram` | 3 | 6 | 0 / 0 | 4 |
| `gpio.c` | `MX_GPIO_Init` | 2 | 4 | 0 / 0 | 4 |
| `stm32f4xx_hal_rcc.c` | `HAL_RCC_OscConfig` | 1 | 4 | 0 / 0 | 4 |
| `stm32f4xx_hal_dma_ex.c` | `HAL_DMAEx_MultiBufferStart` | 1 | 2 | 0 / 0 | 0 |
| `stm32f4xx_ll_utils.c` | `LL_mDelay` | 1 | 2 | 0 / 0 | 4 |
| **Total (12 functions / 8 TU)** | | **25** | **140** (ld 70 + st 70) | **31 / 64** | **48** |

- One more function has a frame but no slots (`HAL_RCC_MCOConfig`, 4 B); it
  is included in the 48 B frame total (= 12 functions x 4 B).
- Corpus `ldr [sp]` 34 + `str [sp]` 35 = **69 references / 140 B**; reload
  sites 31 / 64 B.
- **Spill channel full-elimination upper bound = 140 B (slots) + 48 B
  (frames) = 188 B** = **1.5%** of 12,516 B, present in only 12 of 192
  functions (6%).
- **gcc on the same corpus**: 85 `[sp]` references (ld 28 + st 57) spread
  over 12 TU files -- **gcc stores to the stack 22 references more than
  arkcc**. Spill reloads are therefore not a systematic arkcc weakness
  against gcc; the 28 B on the sample function is one instance, not a trend.

### 2.4 Channel two: early-exit branch layout

**Sample function branch shapes**:

| Shape | Count / bytes |
|---|---:|
| Unconditional `B` (all 2 B) | 80 / 160 |
| -- true early exits to the epilogue (`mov.w r0,#1/2; b.n epilogue`) | 2 / 4 |
| -- compare-arm tails `mov r0,#const; b join` (jump-to-join, not early exit) | 78 / 156 |
| Conditional branches + `cbz/cbnz` | 98 / 198 |
| `B` direction | forward 79 / backward 1 |
| Dead `B -> next`, `B -> B` threading, invertible cond+`B` pattern | 0 / 0 / 0 |

**Early-exit layout bytes** (sample, 2 early exits):

| Layout | Byte computation | Total |
|---|---|---:|
| arkcc: shared epilogue + `mov.w` + `B` | `add sp,#52` 2 + `ldmia.w` 4 + 2 x (`mov.w` 4 + `b.n` 2) | **18 B** |
| gcc: inline copy per return | 3 x (movs 2 + `pop` 2 + `bx lr` 2) | **18 B** |

**Tie, saving 0 B** (turning the two `mov.w` into `movs` saves 4 B, but that
is section 2.5's narrowing channel, not layout reordering). Of the 80 `B`,
78 are compare-chain arm tails: compute a constant result, then merge at one
join point -- not early exits. Inverting/sinking/reordering at best turns an
unconditional `B` into a forward conditional branch; count and bytes stay the
same.

**Corpus early exits**: 21 sites across 11 functions, one 2 B `B` each, 42 B
total; arkcc shares one epilogue per function. On the same corpus gcc has 161
`bx lr` + 98 `pop` (one inline epilogue copy per return, 2 B + 2 B or
4 B + 2 B) -- **arkcc's shared epilogue + `B` early exit is already cheaper
than gcc's inline epilogue**, and reordering removes no branch and saves no
byte.

### 2.5 Semantic class table (sample function, arkcc vs gcc)

| Semantic class | arkcc instructions / bytes | gcc instructions / bytes |
|---|---:|---:|
| Unconditional `B` | 80 / 160 | 17 / 34 |
| Conditional branches (incl. `cbz/cbnz`) | 98 / 198 | 23 / 60 |
| `BL` | 1 / 4 | 0 |
| `CMP` | 76 / 188 | 21 / 42 |
| `SUB`/`SUBS` | 80 / 242 | 0 |
| `ADD`/`ADDS` | 4 / 14 | 9 / 20 |
| Literal pool load `LDR` (PC-relative) | 92 / 212 | 20 / 40 |
| `LDR` register base | 23 / 46 | 14 / 32 |
| `LDR [sp]` | 6 / 12 | 1 / 2 |
| `STR` register base | 31 / 66 | 81 / 216 |
| `STR [sp]` | 6 / 12 | 0 |
| `MOV.W`/`MOVW` immediate (4 B) | 36 / 144 | 58 / 232 |
| `MOVS` (2 B) | 0 | 31 / 62 |
| `MOV` register | 9 / 18 | 0 |
| `ORR` | 5 / 20 | 5 / 20 |
| `PUSH`/save and `POP` | 4 + 4 | 1 + 3 |

**Narrowing candidates seen on the side**: the sample function has **34
`mov.w r0-r7, #imm<=255` (68 B saveable)** (by operand: `r0,#1` 6, `r0,#64`
5, `r0,#32`/`#16`/`#8`/`#4`/`#2` 4 each, `r0,#0` 3, `r5,#1` 1); plus
`movw fp,#1024` and `movw r0,#256` (256 cannot be `movs`). **Corpus: 425
instruction / 850 B** (6.8% of 12,516 B; `MOV rX,#imm<=255` with target
r0-r7; the text count matches the sample objdump count of 34 item by item).
That is only a candidate count: `MOV` -> `MOVS` rewrites the condition flags,
so flag-liveness analysis must come first (separate batch; the number cannot
be spent as-is).

### 2.6 Existing pin re-check (this build, 2026-12-26)

| Arm | Instructions | Code bytes (sum of `ARKOBJ2` `code_len`) | Text bytes |
|---|---:|---:|---:|
| `-O2` (current working-tree build) | 5,059 | 12,516 | 215,208 |
| Expected (S213 ON pin) | 5,059 | 12,516 | 215,208 |

All 95 TUs compile, 0 failures; item-by-item identical to the pin in
`docs/S213O2PRESET.md` section 3, so the build used for this census does not
drift the pin.

### 2.7 Where the gap really is (sample function, per class)

The sample function is **+265 instructions / +576 B** over gcc (1,360 - 784).
The main causes are neither spill reloads nor early-exit branches:

| Source | Instruction delta | Byte delta | Note |
|---|---:|---:|---|
| Five `__HAL_DMA_CLEAR_FLAG` re-expanding a 16-way Stream compare chain -> branches | +138 | +264 | all 80 vs 17 `B` are compare-arm tails |
| Same -> `CMP` + `SUB`/`SUBS` | +126 | +368 | arkcc `subs r7, r4, r2; cmp.w r7,#1120; bne` ~8 B/arm; gcc `adds r3,#24; cmp r4,r3` ~6 B/arm incremental addressing |
| Same -> literal pool loads | +72 | +172 | gcc instead has 50 more register-base `STR` / +150 B and 22 more constant `MOV.W` / +88 B |
| Spill slots + frame (candidate B, channel one) | -- | bound 28 | section 2.2 |
| Early-exit layout (candidate B, channel two) | -- | 0 | section 2.4 |

The two existing compare-chain flags `-fopt-cmpbase` (S173) and
`-fopt-cmphoist` are already inside the 77 flags of `-O2`; `-fopt-litnarrow`
(S182) only changes object encoding width, not the `.s` text. Pool reloads
are cross-block: the sample has 92 pool loads / 212 B / 24 distinct targets,
of which 21 repeated targets carry 89 loads / 200 B; **same-block
same-register duplicate loads = 0** (`-fopt-poolreload` already ate the
in-block duplicates).

### 2.8 Real miscompilation found on the side (read-only probe, not fixed)

`-O1`/`-O2`/`-O3` miscompile a function with 5+ arguments whose entry loads
a stack argument (`ldr r1, [sp, ...]`) before r1-r3 are consumed as incoming
arguments: the stack argument (5th) lands in r1 and clobbers incoming `b`
(originally r1), which later is still used as `b`.

Minimal reproduction (expected 61):

```c
void __arkcc_init_globals(void) {}
int Reset_Handler(void) { __arkcc_init_globals(); return main(); }
int g(int a, int b, int c, int d) { return a + b + c + d; }
int f3(int a, int b, int c, int d, int e) {
    int v1 = a * 3, v2 = b * 5, v3 = c * 7;
    int t1 = g(v1, v2, v1, v2);
    int t2 = g(v1, v2, v1, v2);
    return t1 + t2 + e;
}
int main(void) { return f3(1, 2, 3, 4, 9) & 0x7f; }
```

`arkcc.exe repro.c -target arm -mcpu Cortex-M4 --vector-table -o X.bin <level>`,
return value read with `run_image` from `tests/arm_exec/run_arm_exec.py`:

| Level | Return value | Verdict |
|---|---:|---|
| `-O0` | 61 | correct |
| `-O1` | 52 | **wrong** |
| `-O2` | 73 | **wrong** |
| `-O3` | 73 | **wrong** |
| no `-O*` + 77 explicit `-fopt-*` (`opt_level=0`) | 61 | correct |
| no `-O*` + 80 explicit flags (incl. inline1/deadload/reload) | 61 | correct |
| `-O2` + 77 explicit flags | 73 | **wrong** |
| `-O2` + 80 explicit flags | 73 | **wrong** |
| `-O2 -fno-opt-inline1` / `-fno-opt-deadload` / `-fno-opt-reload` | 61 each (but this is the manual flag chain: `-O` is off, `opt_level=0`) | correct |

**Mechanism**: a `-v` diff shows the only difference between the passing and
failing arms is `opt_level`. In `src/pipeline.c`, `GATE_FLAG_AND_LEVEL`
requires `min_level >= 1`, and `opt_level` (from `-O1` up) lets a set of
min_level=1 IR passes actually run inside `pipeline_run_ir(ir, lvl, ...)`
(they do not run in the `opt_level=0` explicit-flag arms). The defect thus
sits in "some IR pass gated by the `-O` level", not in the three flags S213
added; `-O1` and `-O2` give different wrong values (52 / 73), which points at
more than one pass or the same pass taking an extra step per level. **This
batch is read-only; source is untouched**; pinning the root cause to one pass
is left for the next batch (section 3.4).

The sample function `HAL_DMAEx_MultiBufferStart_IT` itself stores r1/r2/r3 to
the stack before `ldr r0`, so it does not hit this; the 95 TU pin is
therefore unaffected (only that 5+ argument shape triggers it).

---

## 3. Frozen criteria (written after the readings, before implementation)

**This batch is a read-only census: section 3 records the verdict from the
numbers and the boundaries for follow-ups; it does not enter
implementation.**

1. **Candidate B is not funded as defined**:
   - Spill reloads: sample full-elimination upper bound 28 B (4.9% of the
     gap), corpus 188 B (1.5% of the total), and it needs redoing register
     allocation / cross-call allocation; on the corpus gcc even has more `[sp]`
     references (85 vs 69). **Recorded as "not implemented, source
     unchanged"**.
   - Early-exit branch layout: sample 18 B vs 18 B tie, corpus saving 0 B
     (the 21 sites / 42 B of `B` cannot be removed by reordering), and the
     shared epilogue is already better than gcc's inline style.
     **Recorded as "not implemented, source unchanged"**.
2. **Zero-change guarantee**: at the end of this batch
   - 95 TU `-O2` is still **5,059 instructions / 12,516 code bytes /
     215,208 text bytes** (section 2.6);
   - no change to any of `src/`, `include/`, `tests/`, `Makefile` (the
     pre-existing uncommitted WIP files in the tree stay as they are: not
     committed, not reverted);
   - only `docs/S214CANDIDATEB.md` and `docs/S214CANDIDATEB.en.md` are added
     and committed/pushed.
   - Verified afterwards with `git show --stat <commit>` showing only those
     two files.
3. **Redirect rule**: if the section 2.5 `MOV` -> `MOVS` narrowing (candidate
   count 425 / 850 B) or the section 2.7 compare-chain / base-increment
   addressing is to become an implementation batch, it **must open S215 and
   freeze its criteria first**; it cannot ride on this batch; a flag-liveness
   census (`MOVS` rewrites NZCV) must precede implementation.
4. **The miscompilation goes first as its own item**: the section 2.8
   "stack-argument load clobbers incoming argument register at
   `-O1`/`-O2`/`-O3`" is a real semantic error and, by the user's rule
   "fix real defects first", should rank ahead of any size optimization; but
   this batch is read-only, so source is not changed here. Minimum criteria
   for its own batch (pre-announced, frozen in that document once the user
   confirms): the `f3` fixture returns 61 under `-O0`/`-O1`/`-O2`/`-O3` and
   the explicit-flag arms; the 95 TU `-O2` pin and the existing S208/S213
   gate pins stay unchanged; `tests/run_o2preset_tests.py` gains the matching
   executable fixture.
5. **Full gate**: not run in this batch; only the section 2.6 pin re-check.
6. **Self-declared limits**: every item in section 6 bounds the conclusions
   of this batch; nothing is extrapolated.

---

## 4. Implementation plan

- **This batch (read-only)**:
  - add `docs/S214CANDIDATEB.md` and `docs/S214CANDIDATEB.en.md`;
  - change no `src/`, `include/`, `tests/`, `Makefile`, pin;
  - the commit contains only those two documents (per-file `git add`, not
    `git add -A`).
- **If the user redirects (separate batch)**: see sections 3.3 / 3.4; open a
  new document and freeze its criteria first.

---

## 5. Measured results (record for the read-only batch)

- **No implementation in this batch**: source, tests and pins are unchanged;
  `git show --stat` lists only the two documents.
- **Pin re-check** (section 2.6): 95 TU `-O2` = 5,059 instructions / 12,516
  code bytes / 215,208 text bytes, 0 compile failures; item-by-item identical
  to the S213 ON pin.
- **Census readings**: sample function (557 instructions / 1,360 B) has 12
  spill slot references / 24 B, full-elimination bound 28 B; early-exit
  layout 18 B vs 18 B tie; corpus spill slots 12 functions / 140 B + frame
  48 B = 188 B, early exits 11 functions 21 sites / 42 B, `MOV` -> `MOVS`
  candidates 425 / 850 B.
- **Defect found on the side** (section 2.8): `f3` fixture correct value 61;
  `-O0` 61, `-O1` 52, `-O2` 73, `-O3` 73, `opt_level=0` explicit-flag arms
  61; source untouched in this batch.

---

## 6. Not done and limitations

- **Corpus not disassembled**: slot/reload/early-exit numbers for the 95 TUs
  come from scanning the `-S` text under the rules of sections 0.4/0.5; only
  the sample function was cross-checked item by item against objdump (all 12
  `[sp]` references are 2 B; slots and reload sites agree). The text width
  rule assumes "no `.w`, low register, offset <= 1020"; an isolated 32-bit
  encoding could be estimated as 2 B (<= 2 B per item error).
- **The bound is ideal**: section 2.2/2.3 "full elimination" assumes every
  slot and frame disappears, with no register pressure, ABI or calling
  convention constraint; the real saving can only be smaller.
- **850 B `MOV` -> `MOVS` is a candidate count only**: no flag-liveness
  analysis yet; the 850 B cannot be promised as a saving.
- **Root cause of the miscompilation is not pinned to one pass**: it is
  isolated to "IR passes gated by min_level >= 1 under `-O`" (`-O0` and the
  `opt_level=0` explicit-flag arms are correct), not bisected to a single
  pass; left for a separate batch (section 3.4).
- **Corpus scope**: conclusions hold only for these 95 TUs, these flags, the
  current codegen and the current working-tree build; a different corpus,
  optimization level, backend or gcc version requires a re-measurement.
