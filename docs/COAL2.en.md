# S165: real copy coalescing — built for real it saves 20 instructions (0.29%), **far below the 200 bar**, off by default

**Conclusion**: item ② of the landing order in `docs/IRVREG.md` §10 is now built for real
(`-fopt-coal2`, a whole-function text-layer pass placed after `ark_orphanframe_function`(S86)
and before `ark_keep_function`(S164), among the last steps of the text pipeline). On the
95 TU / Best 15 arm baseline of 6,937 instructions it **saves 20 instructions (0.29%), bytes
276,870 → 276,572**. S163 projected this item as "289 candidates, 47 after removing ABI moves";
the real implementation gets 20 — the gap is not the implementation but the fact that the
**legal set is even smaller than 47** (§6). Since that is below the project's
"over 200 instructions to enter the recommended pipeline" bar, the pass is **off by default,
opt-in only**.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arm, 95 TU, `-O2`) | **6,937** insns / 276,870 bytes |
| `-fopt-coal2` full corpus | **6,917** insns / 276,572 bytes |
| **Net gain** | **-20 insns (0.29%)** |
| Changed units | **4 / 95** (the other 91 are byte-identical) |
| Growing units | **0** |
| vs armcc `-O2` (5,625 insns) | 1.233x → **1.230x** |
| 200-instruction bar | **not reached (180 short)** |
| Additivity with `-fopt-keep` | `coal2 + keep` = **6,857** insns (6,937 - 20 - 60, no interference) |
| Differential execution | 3 firing fixtures + 1 declining fixture: return value, 512-byte SRAM snapshot and sp all agree |
| Default | **off** (`-fopt-coal2` opt-in, `ARKCC_FEATURE_OPT_COAL2` crop-able) |

## 1. What the pass does

The default code generator emits stack-machine text, and the **register allocator runs after
the live pass**: the final text therefore carries many `MOV rD, rS` instructions the live pass
never saw. Some of them are pure waste (the allocator picked a second register for a value that
nothing reads afterwards), and some can be folded away by renaming one side of the copy into the
other over the straight-line stretch in which the two registers are interchangeable:

```
forward    MOV rD, rS ; <reads of rD>                        -> reads use rS, drop the MOV
backward   <the only producer of rS> ; <reads of rS> ; MOV rD, rS -> producer writes rD, drop the MOV
```

`-fopt-coal2` does this on the **finished text**, **inside one basic block**, in both
directions. Only two shapes of change are allowed (checked line by line by the gate):

1. delete a `MOV rD, rS` (both operands plain registers, `d != s`, both in r0–r12 and not r6
   the frame pointer);
2. a retained line in which only register names changed: mnemonic, operand count and every
   non-register part (immediates, offsets, labels) are identical, and at most two register
   tokens were renamed (a forward rename and a later backward retarget can land on one line).

No instruction is inserted and no line moves. In particular the pass **never touches
`PUSH`/`POP` lists, `SUB/ADD sp, sp, #n`, frame slots or the pool**: for every function of
every changed unit the prologue, epilogue and frame adjustment are byte-identical to the
switch-off arm.

## 2. Implementation and switches

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_coal2;` (after `enable_opt_coalesce`) |
| `src/config.c` | default `0`; parses `-fopt-coal2` / `-fopt-coal2=0/1` / `-fno-opt-coal2`; logs `opt_coal2=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_COAL2` (`STM32_MIN` profile 0, otherwise 1), hooked into `ARKCC_NEED_LV` |
| `src/main.c` | when compiled out, refuses by name: `Fatal error: C3900U: -fopt-coal2 is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | `ark_coal2_function()` with a new `lv_pass(..., keep_only=2)` mode; pipeline order `ark_orphanframe_function`(S86) → **`ark_coal2_function`(S165)** → `ark_keep_function`(S164) → `arm_skip_frame_opts:` |
| `Makefile` | `test-coal2` target; hooked into `test:` |
| `tests/run_coal2_tests.py` | gate (OFF IS OFF / pinned totals / change shapes / frame balance / differential execution / cropped refusal) |

The pass rides on the same text IR as S164: `lv_pass` gives `ls[]/ll[]/iv[]/kd[]/it[]/la[]`
(live-after) and `bof[]/blk[]` (with `use/def/in/out/succ/first/last`), plus `cp_reg`,
`lv_bit`, `lv_rw`, `lv_has_writeback`, `lv_same`, `lv_repl_reg`, `lv_rebuild`, `pp_split_lines`,
`pp_copy_line`, `pp_splice` and `asmbuf_*`. Candidate filter and legality:

- **candidate**: `MOV` with `nops==2`, `kd==1` (ordinary in-block instruction), not in an `IT`
  block, no writeback, both operands plain registers, `d != s`, `d,s ∈ [0,12]`,
  `d != 6 && s != 6` (r6 is the frame pointer).
- **rule 0 (dead copy)**: `!(la[i] & lv_bit(d))` — nobody reads `rD` for the rest of the block
  after the copy; delete it, no rename needed.
- **forward**: scan down to "a write of `rD`" or block end/barrier; rewrite every read of `rD`
  on the way to `rS`, requiring `s` not written on the way and `rD` not read+written by the
  same instruction. After the write point, check `rD` is not live (`la[]`).
- **backward (def-retarget)**: scan up to the producer `b0` of `rS`, requiring `rS` dead after
  the copy (`!(la[i] & lv_bit(s))`) and `rD` not live-in at the entry of the rename region
  (`!(blk[bof[b0]].in & lv_bit(d))`); retarget the producer to write `rD`, region `[b0, i-1]`.
- **hard barriers refuse**: renaming into a write of `s` (forward) or `d` (backward)
  stops/rejects; `{...}` register lists, writeback addressing, `BL/BLX` (r0–r3 are argument
  registers) and `IT` blocks are never crossed.
- **cross-candidate staleness**: within one round `la[]` reflects only the state before the
  round, so once a candidate is accepted no other candidate in the same round may reuse those
  `d/s` registers (`usedreg` bitmap); an outer fixed-point loop (up to 128 rounds) recovers the
  rest.
- **two-phase check**: every rewritten line is round-tripped through `lv_same` before emission;
  emission goes through `lv_repl_reg` + `lv_rebuild`, then `pp_splice` drops the `cdrop` lines
  in one pass.

## 3. Measurements

### 3.1 Per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `stm32f4xx_hal_gpio.c` | 45 | 44 | 1 |
| `stm32f4xx_hal_dma_ex.c` | 1,239 | 1,236 | 3 |
| `stm32f4xx_hal_flash.c` | 518 | 506 | 12 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 466 | 4 |
| **Total** | **2,272** | **2,252** | **20** |

20 copies deleted, 19 lines renamed; no unit grows; the other 91 units are byte-identical.
Bytes 276,870 → 276,572 (-298 B including instruction words and alignment).

### 3.2 Differential execution

Checked as "same return value off/on + same 512-byte SRAM snapshot + sp restored on return":

| Fixture | Shape | off | on | Result |
|---|---|---:|---:|---|
| `four_args` | 4 argument moves, triggers forward rename | 81 | 77 | agree |
| `loop_args` | `MOV` into argument registers in a loop, multi-round fixed point | 61 | 58 | agree |
| `chain_args` | chained `MOV`, backward retarget of the producer | 61 | 59 | agree |
| `spill` (declined) | spilled loop, candidates refused by barrier/write point | 196 | 196 | byte-identical |

Fixture addresses use the `0x2000F0xx` RAM range (peripheral space triggers
`UC_ERR_WRITE_UNMAPPED` under unicorn).

### 3.3 Switch semantics

- `OFF IS OFF`: the recommended pipeline without the flag and with `-fno-opt-coal2` are
  byte-identical across all 95 units, still 6,937 insns / 276,870 bytes.
- Cropped build (`-DARKCC_FEATURE_OPT_COAL2=0`): `-fopt-coal2` is refused by name (`C3900U`);
  without the flag the output is byte-identical to the full build.

## 4. Why only 20

The 95 units were re-analyzed offline (fixing 5 bugs in the offline library: labels swallowed by
the `.` prefix, `POP {...,pc}` implicit uses, `BL/BLX` r0–r3 argument uses, conditional branch
targets and fallthrough, and functions concatenated at `.type`/`.size`; the corrected baseline
is 6,860 rather than 6,937, see §6). The main refusal reasons among legal copy coalescing:

| Refusal reason | Count | Meaning |
|---|---:|---|
| nobody in the block reads `rD` after the copy (mostly entry/arg/return ABI moves) | 176 | copied straight into ABI argument/return positions; argument registers cannot be renamed |
| `rD` rewritten inside the rename region and read by the same instruction | 80 | e.g. `UXTB r5, r0` reading the old dest |
| hard barrier | 59 | `IT` block / register list / writeback / `BL` argument registers |
| no producer of `s` in the block (backward has nothing to retarget) | 310 | truly cross-block definitions, out of reach for single-block text |

In other words, what remains movable among the candidates is only a handful to a dozen or so.
The C implementation gets 20, consistent with the offline recount of "legal total ≈ 20–24
(2–4 dead copies, cross-block forward rename **0**)".

## 5. Why not cross-block

Offline specifically estimated "propagate the rename across block boundaries downwards" under
strict checks (no register reuse in the rename region + value liveness): **0 instructions** —
the text layer has no cross-block def/use facts, and the stack machine spills back to `sp` or
ABI locations at every block entry/exit, so both ends of a cross-block `MOV` are already
redefined at the boundary. Cross-block coalescing belongs to the S163 three-address IR
(the S8b rewrite) and is not touched this round.

## 6. The gap to S163's 47

S163 estimated "47" as: 289 candidates minus the entry/argument/return/return-prep ABI moves
(74+74+74+30). That only checked "src dies after the copy + dest is not live-in in the rename
region" — it did **not** check register reuse inside the rename region, hard barriers, or
same-instruction read-modify-write. Checking all of those collapses 47 to 20:

1. many of the 47 have argument registers consumed by `BL` (a hard barrier), or the other of
   `rD/rS` is written again in the rename region;
2. some backward candidates have no producer of `s` in the same block (310 cases), invisible to
   a single-block text pass;
3. some forward candidates still need the old value of `rD` after the write point
   (same-instruction read-modify-write, 80 cases).

In addition, 5 bugs in the offline library were fixed (§4) — S163's simulated projection also
used this library, so "47" should itself be treated as an optimistic estimate, not a measurement.

## 7. Reproducing

```bash
# 1) the two arms (Base + Best15, writes asm_<tag>/ and res_<tag>.json)
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py coal2 -fopt-coal2

# 2) additivity (coal2 + keep)
python -X utf8 D:/AItools/tmp/s163/arm.py finalk -fopt-coal2 -fopt-keep

# 3) the gate (needs unicorn; the cropped-build checks need gcc)
make test-coal2
#    or (gcc needs TMP/TEMP/TMPDIR to really reach the child; do not wrap with env -u)
export PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH"
export TMP='D:\AItools\tmp' TEMP='D:\AItools\tmp' TMPDIR='D:\AItools\tmp'
unset PYTHONHOME PYTHONPATH
/d/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_coal2_tests.py ./arkcc.exe
```

Gate result: all 16 checks `[ok]`, 0 skipped.

## 8. Decision

- **Keep the implementation**: code, gate and switches stay; it is additive with S164
  `-fopt-keep` (6,857) and its rename-legality check can be reused when the three-address IR
  lands.
- **Default off**: `-20` is far below the 200-instruction bar (180 short), so it does not enter
  the recommended pipeline; `-fopt-coal2` stays opt-in, `OFF IS OFF` is byte-exact, and
  `ARKCC_FEATURE_OPT_COAL2` can crop it out.
- **Stop tuning**: the refusal counts show single-block coalescing on today's text is at its
  ceiling; loosening more rules buys single-digit instructions for a fresh equivalence proof.
- Relation to S163: S163's 380–472 still needs the S8b rewrite; this round shows that
  "no IR rewrite, only finished-text copy coalescing" is worth 20 instructions.
