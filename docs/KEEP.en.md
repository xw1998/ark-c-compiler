# S164: literal/base retention — built for real it saves 60 instructions (0.86%), **far below the 300 bar**, off by default

**Verdict**: item 1 of the landing order in `docs/IRVREG.md` §10 is now actually implemented
(`-fopt-keep`, a text-layer pass that runs after `ark_orphanframe_function`, last in the text
pipeline). On the 95-TU / Best-15 baseline of 6,937 instructions it saves **60 instructions
(0.86%)**, bytes 276,870 -> 275,807. S163 projected 501 gross / 343 net at K=5 for this item;
the measured 60 is not an implementation shortfall, it is **the legal set collapsing** (§6).
Because it is below this project's "more than 200 instructions to enter the recommended
pipeline" bar, it stays **off by default, opt-in only**.

| Quantity | Value |
|---|---:|
| Baseline (Best 15 arms, 95 TU, `-O2`) | **6,937** insns / 276,870 bytes |
| `-fopt-keep` over the corpus | **6,877** insns / 275,807 bytes |
| **Net gain** | **-60 (-0.86%)** |
| Units changed | **11 / 95** (the other 84 are byte-identical) |
| Units that grow | **0** |
| S163's K=5 bar | 300 -> **not met (240 short)** |
| Differential execution | 4 firing + 2 declining fixtures and 40 random programs: values and 512-byte SRAM snapshots identical in both arms |
| Default | **off** (`-fopt-keep` opt-in; `ARKCC_FEATURE_OPT_KEEP` crops it out) |

## 1. What the pass does

The default code generator is a stack machine over text: values are born in r0, a literal is
re-loaded with `LDR rX, .Llit_k` every time it is used, and a local that lost its register is
re-read from its frame slot as `[sp, #n]` / `[r6, #n]`. S163 calls these repeated loads "loads of
a key"; there are three kinds:

```
.Llit_<n>          a pool word
[sp, #<n>]         a frame slot
[r6, #<n>]         a frame slot (with a frame pointer)
```

`-fopt-keep` keeps the **first** load of a key in a callee-saved register, deletes every later
load of the same key, and retargets the readers at the kept register. Only four shapes appear
(the gate classifies every changed line):

1. a deleted `LDR rD, <key>` whose key was already loaded earlier in the same function;
2. a one-line 1:1 rename (same mnemonic, same operand count, at most one register token changed);
3. a widened `PUSH`/`POP` list whose last token is unchanged (lr on the way in, pc on the way out);
4. a smaller `SUB sp, sp, #n` / `ADD sp, sp, #n` immediate, four bytes per newly kept register --
   this is how the widening costs zero instructions: `PUSH {r5..r11,lr}` + `SUB #32` becomes
   `PUSH {r4..r11,lr}` + `SUB #28` and the body sees exactly the same frame. A leaf with no frame
   at all simply grows both sides by eight bytes (16 -> 24), still 8-byte aligned.

Everything else is declined and left untouched: the key is loaded only once, the value stops
dominating after its block, the load is not in a dominating position, the load sits at a block end
that must survive a branch, the value is rewritten, the load is inside an `IT` block, or there is
no free callee-saved register to hold it.

## 2. Implementation and switches

| Location | Change |
|---|---|
| `include/config.h` | `int enable_opt_keep;` (between `enable_opt_remat` and `enable_opt_deadblk`) |
| `src/config.c` | default `0`; parses `-fopt-keep` / `-fopt-keep=0/1` / `-fno-opt-keep`; logs `opt_keep=` |
| `include/arkcc_config.h` | `ARKCC_FEATURE_OPT_KEEP` (0 in `STM32_MIN`, else 1), added to the `ARKCC_NEED_LV` list |
| `src/main.c` | when compiled out, refuses by name: `Fatal error: C3900U: -fopt-keep is not compiled into this build ...` |
| `src/backend/arm/backend_arm.c` | helpers + `ark_keep_function()`, called after `ark_orphanframe_function`, before `arm_skip_frame_opts:` |
| `Makefile` | `test-keep` target, wired into `test:` |
| `tests/run_keep_tests.py` | the gate (OFF IS OFF / pinned totals / change shapes / frame balance / differential execution / cropped refusal) |

The pass rides on the existing text IR: `pp_split_lines` / `cp_parse` / `cp_reads` / `cp_writes` /
`cp_dest_only` / `lv_pass(...)`. **Read/write sets must be taken from `cp_reads`/`cp_writes`/
`cp_dest_only`, not from `cp_reg`**: `lv_rw` counts every register as read, which would classify
almost every candidate as "value rewritten". Capacity caps: `KEEP_MAX_KEYS 192`,
`KEEP_MAX_PER 32`, `KEEP_KEY_LEN 44`.

## 3. Measurements

### 3.1 Per unit

| Unit | off | on | saved |
|---|---:|---:|---:|
| `stm32f4xx_hal.c` | 218 | 215 | 3 |
| `stm32f4xx_hal_cortex.c` | 390 | 389 | 1 |
| `stm32f4xx_hal_exti.c` | 270 | 267 | 3 |
| `stm32f4xx_hal_flash.c` | 518 | 515 | 3 |
| `stm32f4xx_hal_flash_ex.c` | 470 | 458 | 12 |
| `stm32f4xx_hal_gpio.c` | 457 | 448 | 9 |
| `stm32f4xx_hal_pwr.c` | 185 | 180 | 5 |
| `stm32f4xx_hal_pwr_ex.c` | 161 | 160 | 1 |
| `stm32f4xx_hal_rcc.c` | 943 | 938 | 5 |
| `stm32f4xx_hal_rcc_ex.c` | 423 | 415 | 8 |
| `stm32f4xx_ll_utils.c` | 363 | 353 | 10 |
| **Total** | **4,398** | **4,338** | **60** |

28 functions change, none grows; the other 84 units are byte-identical.

### 3.2 Differential execution

Every fixture and random program must return the same value, leave the same 512-byte SRAM
snapshot, and leave sp where it started:

| Fixture | off | on | Result |
|---|---:|---:|---|
| `lit` (same literal loaded repeatedly) | 54 | 50 | identical |
| `frame` (frame slot read repeatedly) | 121 | 118 | identical |
| `many` (several keys compete for registers) | 81 | 78 | identical |
| `branch` (domination across blocks) | 69 | 68 | identical |
| `spill` (declined: spilled loop) | 196 | 196 | byte-identical |
| `mix` (declined: mixed shapes) | 122 | 122 | byte-identical |

Forty randomly generated small programs were run too: 10 really trigger retention, 30 do not, and
**all agree between the arms**. Fixtures use the `0x2000F0xx` range because unicorn reports
`UC_ERR_WRITE_UNMAPPED` for any write after mapping `0x40000000` (the peripheral window) -- a trap
found in the previous round.

## 4. The serious bug fixed this round

The first version emitted the epilogue as `keep_emit_list(&out, "POP", newmask)`, and `newmask`
carries lr (it is the same mask the prologue pushes), so the text became `PUSH {...,lr}` ->
`POP {...,r9,lr}`: the function never returns and falls into the literal pool behind it. It
compiled, looked fine, and crashed at run time; differential execution caught it on the first run.
The epilogue must always restore pc:

```c
/* the epilogue restores pc, never lr: the mask carries lr only
 * because it is the same mask the prologue pushes behavior from */
if (kd[i] == 1 && kpop[i]) {
    keep_emit_list(&out, "POP", (newmask & ~lv_bit(14)) | lv_bit(15));
    continue;
}
```

After the fix the 60-instruction gain is unchanged and the text reads `PUSH {r4..r11,lr}` /
`POP {r4..r11,pc}`.

## 5. Why only 60

The pass records a reason for every key it declines (a key can be counted more than once):

| Reason | Count | Meaning |
|---|---:|---|
| `consumer/dom` | 80 | the reader is outside the kept register's dominated range |
| `livepastblock` | 54 | the value outlives a block end, which cannot export a register |
| `nodom` | 49 | the load dominates no later reader |
| `blockend` | 21 | the load sits at a block end, unsafe to delete across a branch |
| `rewritten` | 6 | the register/value is rewritten in between |
| `no holder` | 4 | no free callee-saved register |
| `itbranch` | 1 | the load is inside an `IT` block |
| **functions with keys but zero gain** | **167** | most keys are loaded exactly once, or the reader follows the load immediately |

Loosening further (e.g. allowing a leader that is not the key's first load) is estimated at only
10-30 more instructions, and every loosened rule needs its own equivalence proof -- **the
risk/reward is not worth it, so tuning stopped this round**.

## 6. The gap to S163's projection

S163's 501 (net 343 at K=5) is a **gross count with no dominance constraint**: it counted 846
repeated loads over 388 distinct symbols and assumed every load after the first could go. Once
implemented, the legal set collapses into three facts:

1. **Most keys are loaded only once**: the bulk of the 388 symbols appear a single time per
   function and cannot be deleted;
2. **the value has to live across blocks**: a stack-machine value's lifetime is basically one
   statement, and after a block it is re-loaded -- that is not a defect but the shape of a text IR;
3. **later loads are often not dominated**: even with two loads of the same key, the second may
   sit in a branch the first does not dominate.

In other words: S163's number is "what a global allocation over an IR with def/use would buy";
this round is "what a text-level pass on today's stack machine buys without the rewrite". The
difference between 60 and 343 is exactly the part that belongs to the S8b rewrite, now measured.

## 7. Side finding: the existing `-fopt-split` + `-fopt-bot2` miscompile (not fixed, only recorded)

While building fixtures a pre-existing defect showed up that has nothing to do with keep: with both
`-fopt-split` and `-fopt-bot2` on, this loop's induction variable is clobbered (`MOV r0, r2`
overwrites `i`) and the program hangs:

```c
unsigned i;
for (i = 0; i < 8; i++) sum += i;
```

Either switch alone, and the baseline pipeline, are correct. Both switches are opt-in and neither
is in the recommended pipeline, so this belongs to S149; **it is not fixed here**, only recorded
(the fixture was changed to another shape). Reproduce with `D:/AItools/tmp/s164/dr/k_loop.c`.

## 8. Reproducing

```bash
# 1) the two arms (Base + Best15, writes asm_<tag>/ and res_<tag>.json)
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py keep -fopt-keep

# 2) differential execution (4 firing + 2 declining fixtures + 40 random programs)
python -X utf8 D:/AItools/tmp/s164/fix2.py
python -X utf8 D:/AItools/tmp/s164/probe.py
python -X utf8 D:/AItools/tmp/s164/fuzz.py

# 3) the gate (needs unicorn; the cropped-build checks need gcc)
make test-keep
#    or
D:/AItools/venv/arkcc/Scripts/python.exe -X utf8 tests/run_keep_tests.py ./arkcc.exe
```

The last two checks (`C3900U` refusal and cropped-output equality) need `gcc`, and in the msys2
environment `TMP`/`TEMP`/`TMPDIR` must actually reach the child process or gcc reports
`Cannot create temporary file in C:\Windows\`. Use:

```bash
PATH="/d/AItools/msys2/msys64/ucrt64/bin:/d/AItools/msys2/msys64/usr/bin:$PATH" \
python -X utf8 -c "
import os,sys,runpy
for k in ('TMP','TEMP','TMPDIR'): os.environ[k]=r'D:\AItools\tmp'
sys.argv=['tests/run_keep_tests.py','./arkcc.exe']
runpy.run_path('tests/run_keep_tests.py', run_name='__main__')"
```

## 9. Decision

- **Keep the implementation**: code, gate and switch stay; it is a real channel and the decision
  logic can be reused when the three-address IR lands.
- **Off by default**: -60 is far below the 200 bar, so it does not enter the recommended pipeline;
  `-fopt-keep` stays opt-in and `OFF IS OFF` holds byte for byte.
- **Stop tuning**: the rejection census says the channel is exhausted on today's text IR, and
  loosening the rules buys only 10-30 more instructions.
- Relation to S163: its 380-472 still needs the S8b rewrite; this round shows that "retention over
  the text IR without any rewrite" is worth exactly 60.
