# S166: duplicate immediate materialisation — actually built, saves only 17 instructions (0.245%), **far below the 200 bar**, off by default

**Conclusion**: item 3 of the landing order in `docs/IRVREG.md` §10 is now real code
(`-fopt-immreuse`, a whole-function text-layer CFG must-analysis pass, placed after
`ark_coal2_function` (S165) and before `ark_keep_function` (S164)).  On the 95 TU / Best 15
baseline of 6,937 instructions it saves a net **17 instructions (0.245%)**, bytes
276,870 → 276,490.  S163 estimated "duplicate immediate materialisation 35"; the real pass
gets 17 — the difference is not the implementation: S163's linear scan ignored basic blocks
and branch arms, and `-fopt-remat` has already eaten most straight-line repeats in the final
text (§5).  Below this project's "more than 200 instructions to enter the recommended
pipeline" bar, so **off by default, opt-in only**.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arms, 95 TU, `-O2`) | **6,937** insns / 276,870 bytes |
| `-fopt-immreuse` corpus | **6,920** insns / 276,490 bytes |
| **Net gain** | **-17 insns (-0.245%)** |
| Deletions | **4 `MOV #imm` + 13 `LDR .Llit*`** |
| Changed units | **9 / 95** (other 86 units byte-identical) |
| Growing units | **0** |
| vs armcc `-O2` (5,625 insns) | 1.233× → **1.230×** |
| 200-instruction bar | **not met (183 short)** |
| Differential execution | 3 firing fixtures + 1 declining fixture: values, 512-byte SRAM snapshot and sp all agree |
| Default | **off** (`-fopt-immreuse` opt-in, `ARKCC_FEATURE_OPT_IMMREUSE` croppable) |

## 1. What the pass does

`-fopt-remat` (S21) already deletes repeated constant materialisations inside a straight-line
run, but it stops at every label a branch names and at every block boundary: some labels are
still referenced by redundant jumps when remat runs (they are deleted only later by
`-fopt-deadblk` / `-fopt-brclean`), and some constants genuinely survive a branch.
`-fopt-immreuse` lifts remat's rule onto the **CFG** with a must-analysis:

```
state: register rX -> id of the constant it currently holds (-1 unknown, -2 TOP/unconstrained)
IN[b] = intersection of OUT[p] over every predecessor p (entry open)
transfer: MOV/MOVW rD, #imm or LDR rD, .Llit* sets rD to its id;
          any other instruction kills written registers per lv_rw's write set;
          an IT and everything under it kills every register (it may not execute)
```

If `rD` already holds the same id where a materialisation sits, the instruction writes back
the value already in the register, so the whole line is deleted.  The only change shape
(line-checked by the gate) is deletion of a `MOV/MOVW rD, #imm` (plain numeric immediate) or
`LDR rD, .Llit*`.  Nothing is inserted, rewritten or moved.  In particular the pass never
touches `PUSH`/`POP` lists, `SUB/ADD sp, sp, #n`, frame slots or the pool: every function of
every changed unit keeps its prologue, epilogue and frame adjustment byte-identical to the
off arm.

The constant identity matches `-fopt-remat`: the mnemonic is part of the key (`MOV` and
`MOVW` never mix), immediates must be plain numeric (symbols/expressions are declined), and
`LDR` must load a `.Llit*` pool symbol.

## 2. Legality

- **must-analysis**: IN for a non-entry block is the intersection of every predecessor's OUT;
  a block with no predecessors is unreachable and left alone; only blocks reachable from the
  entry through successors are rewritten.
- **Write kills**: every non-materialisation kills written registers through `lv_rw`'s write
  set; a materialisation checks its hit first, then resets its register to its own id.
- **IT / conditional execution**: an IT and the instructions it covers may not execute, so
  the transfer clears every register and makes no assumption.
- **Conservative whole-function refusals**:
  - an unresolved branch target (`bsx[i] == 2`);
  - any operand containing `!`, a `[` operand that is not the last (post-index), or
    `lv_has_writeback`;
  - `BX` with a target other than `lr` (computed jump), and any instruction writing pc
    except `POP`;
  - more keys than `IK_MAX_KEYS` (1024).
- **Delete only**: every round rebuilds the CFG from the final text; `lv_pass(..., keep_only=3)`
  emits by skipping the lines marked in `idel[]` and splices once with `pp_splice`;
  `ark_immreuse_function` loops at most 4 rounds.

## 3. Implementation and switches

| Place | Change |
|---|---|
| `include/config.h` | `int enable_opt_immreuse;` (after `enable_opt_coal2`) |
| `src/config.c` | default `0`; parses `-fopt-immreuse` / `-fopt-immreuse=0/1` / `-fno-opt-immreuse`; `ark_log` prints `opt_immreuse=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_IMMREUSE` (0 in `STM32_MIN`, 1 otherwise), added to the `ARKCC_NEED_LV` condition list |
| `src/main.c` | when compiled out, refuses by name: `Fatal error: C3900U: -fopt-immreuse is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `ik_ident()`, `lv_pass(..., keep_only=3)` mode, `ark_immreuse_function()`; pipeline order `ark_coal2_function` (S165) → **`ark_immreuse_function` (S166)** → `ark_keep_function` (S164) → `arm_skip_frame_opts:` |
| `Makefile` | `test-immreuse` target; hooked into `test:` |
| `tests/run_immreuse_tests.py` | gate (OFF IS OFF / pinned totals / deletion shape / frame intact / differential execution / cropped refusal) |

The pass reuses the text IR ridden by S164/S165: `ls[]/ll[]/iv[]/kd[]/it[]/bsx[]` and
`blk[]` (`succ/first/last`) from `lv_pass`, plus `cp_reg`, `lv_bit`, `lv_rw`,
`lv_has_writeback`, `pp_copy_line`, `pp_splice`, `asmbuf_*`.

## 4. Measurements

### 4.1 Per unit

| Unit | off | on | Saved | Deleted shape |
|---|---:|---:|---:|---|
| `gpio.c` | 45 | 44 | 1 | 1 LDR |
| `main.c` | 88 | 87 | 1 | 1 LDR |
| `stm32f4xx_hal.c` | 218 | 217 | 1 | 1 LDR |
| `stm32f4xx_hal_cortex.c` | 390 | 388 | 2 | 2 MOV |
| `stm32f4xx_hal_flash.c` | 518 | 513 | 5 | 2 MOV + 3 LDR |
| `stm32f4xx_hal_flash_ex.c` | 470 | 468 | 2 | 2 LDR |
| `stm32f4xx_hal_pwr.c` | 185 | 183 | 2 | 2 LDR |
| `stm32f4xx_ll_utils.c` | 363 | 361 | 2 | 2 LDR |
| `system_stm32f4xx.c` | 111 | 110 | 1 | 1 LDR |
| **Total** | **2,388** | **2,371** | **17** | **4 MOV + 13 LDR** |

17 materialisations deleted; no unit grows; the other 86 units are byte-identical.
Bytes 276,870 → 276,490 (-380 B including instruction words and alignment).

### 4.2 Differential execution

Fixtures and random programs are checked for "off/on return the same value + same 512-byte
SRAM snapshot + sp back where it started":

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `priority` | `NVIC_EncodePriority` shape, keeps `MOV #4/#7` across blocks | 79 | 78 | agree (returns 112) |
| `priority_sink` | same, plus a global `sink = SubPriorityBits` to keep it live | 79 | 78 | agree (returns 112) |
| `ram_loop` | `0x20000100` SRAM loop repeatedly loading `R` | 71 | 69 | agree (returns 5) |
| `copy` (declined) | two volatile arrays copied in a loop, no deletion | 75 | 75 | byte-identical |

Every fixture needs a `volatile` global (otherwise the single-file image has no
`__arkcc_init_globals` to link); addresses stay in `0x20000100` SRAM, never the peripheral
range.

### 4.3 Switch semantics

- `OFF IS OFF`: the recommended pipeline without the flag and with `-fno-opt-immreuse` are
  byte-identical on all 95 units, still 6,937 instructions / 276,870 bytes.
- Cropped build (`-DARKCC_FEATURE_OPT_IMMREUSE=0`): `-fopt-immreuse` is refused by name as
  `C3900U`; without the flag the output is byte-identical to the full build.

## 5. Why only 17

### 5.1 Why S163 said 35

S163's "35" came from a function-level **linear scan** of the final text: no basic blocks, no
branch arms, so two materialisations of the same register and immediate on opposite branch
arms were counted as candidates.  With the exact CFG must-analysis run on the final text
*after* `-fopt-remat`, only **17** are deletable (13 LDR + 4 MOV).

Also, `-fopt-remat` has already eaten many straight-line repeats: the baseline with remat
disabled (`-fno-opt-remat`) is **7,045** instructions, i.e. remat contributes **108** on the
baseline.  Some "duplicate immediates" S163 saw were already deleted by remat.  The repeated
`MOV r0, #0` in `stm32f4xx_hal_flash.c`'s `HAL_FLASH_IRQHandler` was missed by remat because
a redundant `B .Lnext`, when remat ran, still sat between the two copies: it kept the label
referenced and broke the straight-line run; only the later `-fopt-deadblk` deletes that `B`.
`-fopt-immreuse` runs after deadblk/brclean and is CFG-based, so it keeps the known constant
across labels/branches and picks these up.

### 5.2 Why `-fopt-constcache`'s `CC_MIN_COUNT` was not changed

`docs/IRVREG.md` §10 item 3 originally said "relax `CC_MIN_COUNT` from 5 to 2 and put
`MOV rD,#imm` into the same cache".  The offline check of that route:

1. The existing constcache caches `MOVW+MOVT` 32-bit constant pairs.  Repeated pairs are
   nearly nonexistent in the baseline: about 15 `MOVW/MOVT` pairs across the corpus, only 2
   keys appear ≥2 times; and at `c = 2`, 2 setup instructions at the entry + 2 register
   copies = 4 instructions vs two materialisations of 2 instructions each = 4 instructions,
   so **net 0 instructions** — no gain in instruction count.
2. Putting `MOV rD, #imm` in the cache does not save instructions either: copying from the
   cache register to the destination is a `MOV rD, rS`, the same one instruction as the
   direct `MOV rD, #imm` — it saves bytes, not instruction count.

So `CC_MIN_COUNT` was left unchanged, and the form that actually pays in instruction count
was implemented instead: **deleting duplicate materialisations through cross-block available
constant dataflow** (the CFG generalisation of remat, `-fopt-immreuse`).

### 5.3 Overlap with S164 `-fopt-keep`

`-fopt-keep` keeps the first load in a callee-saved register, deletes later loads and
retargets readers, so it consumes part of the duplicate `.Llit` loads first.  An offline
estimate on the `keep` arm leaves about **2 MOV + 4 LDR (6 instructions)** for
`-fopt-immreuse`, the rest already handled by keep.  That is an estimate, not a cumulative
measurement; the gate pins only the 17 on the baseline arm.

## 6. Reproduce

```bash
# 1) both arms (Base + Best15, writes asm_<tag>/ and res_<tag>.json)
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py immreuse -fopt-immreuse

# 2) remat-off control
python -X utf8 D:/AItools/tmp/s163/arm.py norem -fno-opt-remat

# 3) gate (needs unicorn; the cropped-build check needs gcc)
make test-immreuse
#    or (gcc needs TMP/TEMP/TMPDIR actually passed to the child; do not wrap with env -u)
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
unset PYTHONHOME PYTHONPATH
/d/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_immreuse_tests.py ./arkcc.exe
```

Gate result: 16 checks all `[ok]`, 0 skipped.

## 7. Decision

- **Keep the implementation**: code, gate and switches stay; it is remat's generalisation to
  the CFG, and its available-constant check can be reused when the three-address IR lands.
- **Off by default**: -17 is far below the 200-instruction bar (183 short), so it does not
  enter the recommended pipeline; `-fopt-immreuse` stays opt-in, `OFF IS OFF` holds
  byte-for-byte, and `ARKCC_FEATURE_OPT_IMMREUSE` can be cropped out entirely.
- **Stop tuning**: of the 17, 13 are LDR and 4 are MOV; that is essentially all the
  cross-block immediate reuse the text layer can see.  Relaxing further buys single-digit
  gains at the cost of re-proving differential equivalence.
- Relation to S163: S163's 380–472 still needs the S8b rewrite; this round shows that
  `docs/IRVREG.md` §10 item 3 as a real text-channel pass is 17 instructions, and with
  S164 (-60) and S165 (-20) it still does not catch armcc.
