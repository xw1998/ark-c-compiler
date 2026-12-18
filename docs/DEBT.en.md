# Known debt (2026-12-10)

Only gaps **reproduced on this machine** are listed, each with how it is seen. Things that were
merely suspected do not belong here -- the failure this project fears most is "it looks right".

Environment: `docs/BUILD.md` §2.1 (gcc 16.2 / GNU Make 4.4.1 / venv + unicorn 2.1.4, all under
`D:\AItools`).

---

## 1. `-c` numbers lines wrongly after a header or a dead region (**done, see docs/SOURCE_POSITIONS.md**)

```c
/* m.c */                       /* h.h is 3 lines */
#include "h.h"
int ok = 1;
int bad = undefined_thing;     /* really line 3 */
```

```
$ arkcc -c m.c -o m.o
"m.c", line 6: Error:  #20: identifier "undefined_thing" is undefined
```

`line 6`. The header's 3 lines are spliced into the buffer and the lexer counts **the buffer**.
`#if 0` fails the same way (the region collapses into two blank lines). The damage is not
cosmetic: the reader is sent to a line that has nothing on it.

**Done (2026-12-10)**: not by the "lexer understands `#line` + `Token` carries a file name +
`diag` echoes any file" route first imagined, but with a **side line map**: the preprocessor
records, beside the output buffer, which file and line produced each line
(`include/srcmap.h`, `src/srcmap.c`); the diagnostic layer translates the buffer line into the
position the user wrote, and the echo still reads its text from the preprocessed buffer at the
buffer line. `Token`, the AST, `.loc`, object bytes and `-E` output are untouched, so old and new
products are byte-identical; `make test-srcmap` asserts both directions with 14 checks. Why the
route changed: `docs/SOURCE_POSITIONS.md` §3.

## 2. The `#line` directive and `__FILE__` (**done, see docs/SOURCE_POSITIONS.md**)

- `#line 100 "x.c"` is still "accepted and ignored" (that comment is still in `src/preproc.c`).
- `__FILE__` inside a header expands to the **main file name**:

  ```
  $ cat fh.h     ->  static const char *hn = __FILE__;
  $ arkcc -E fmain.c | grep hn
  static const char *hn = "fmain.c";   /* C99 requires "fh.h" */
  ```

**Done (2026-12-10)**: `#line N ["file"]` works for real in the preprocessor per C99 6.10.4
(the next source line is N; the name becomes `__FILE__` and the diagnostic file name from then
on), and `__FILE__` expands to "the current file" instead of `g_main_file`. `make test-srcmap`
asserts `__LINE__==100`, `__FILE__=="virt.c"` and a diagnostic after `#line` printing
`"virt.c", line 102`.

## 3. `-E` line markers (**done, see docs/PP_MARKERS.md**)

`#line N "f"` is emitted at three places: file entry, return from `#include`, and the end of a
dead run of 6+ lines. `make test-ppmark` holds 11 assertions. An 8-line `#if 0` now yields
`#line 10` instead of collapsing into two blank lines.

## 4. Code density against armcc is stuck at 1.233x (interval splitting landed; register supply and emitter semantics remain)

95-TU corpus, `-O2`, recommended pipeline (twelve switches since S137, `-fopt-boolfold`
included): **7,172 instructions / 285,395 B** against armcc `-O2` on the same corpus at
**5,625**, i.e. **1.275x** (`docs/EXPR_MODEL.md` §137). Before S137 that was 7,269 / 288,636
(1.292x); the 1.309x in §113 is the pre-`-fopt-litpool` (pre-S134) accounting; before S142 it
was 7,176 / 286,276.

S110-S137 consumed the mechanical text-layer wastes (constant materialisation, dead
blocks/frames, branches, barrel shifts, boolean materialisation, logical conditions, in-place
selection), and that layer is now **measured out**: turning each of `BASE`'s 33 passes on top of
the value form yields `+0` every time, and the peepholes left over cap at 29 (`UBFX`), 15
(`MOVW`/`MOVT`), 109 (`MOV r0,rX`) and 19 (same-block slot forwarding) -- all below the
project's 200-instruction landing threshold (§122-§129).

`-fopt-addrkeep` (S138) moved "materialise each address once per function" out of the text
layer into the value form and lets the allocator decide whether the merged value keeps a
register: **7,176 -> 7,025** (-151 instructions / -3,305 bytes, twelve units, none grew), which
is **below the 200-instruction criterion, so it stays default-off and out of the recommended
pipeline** (`docs/EXPR_MODEL.md` §138). It confirms the semantics of that road are right, but
`-fopt-litpool` has already squeezed each merge down to one instruction, so the remaining budget
only cashes with an emitter rewrite. With the switch on, the ratio is 7,025 / 5,625 = 1.249x.

After S141/S142 three more value-form switches landed, all default-off, all below the
200-instruction threshold and each recorded honestly in its own document: `-fopt-gbase`
(S141, keeps one data-segment base across calls, -11 instructions, `docs/GBASE.md`),
`-fopt-ubfx` (S142, fuses `(x & M) >> n` into `UBFX`, -21 instructions, `docs/UBFX.md`) and
`-fopt-arghint` (S143, parameter/argument register hints plus a tighter interval widening,
-31 instructions, `docs/ARGHINT.md`). S143 also measured the remaining budget: in a
non-leaf function only `r0/r1` in the pool can carry a hint, because `r2/r3` are the emitter's
scratch registers -- making all four argument registers pay off means moving the emit
sequences that borrow `r2/r3` onto `r12`, which is an alpha-5 emitter rewrite, not another
hint.

S144 (no switch, a pure bug fix) repaired the value form's frame collapse: S88 recomputed
the frame from "the local accesses that are left", but `&a` becomes `RM_LEA`, not a LOAD or
STORE, so `int a[2]` was accounted as 0 bytes, the frame shrank to zero, the object sat on
the saved registers and `POP {r4, pc}` restored `pc` from `a[1]` (the simulator reported
`fetch from unmapped`). No function in the corpus looks like that, so the totals did not move
by a single byte. `docs/FRAMELEA.md`.

S145 (`-fopt-widepool`, default off) pushed S143's measured budget one step further: all
four argument registers join the non-leaf pool (`rme_wide_pool`, 12 entries), and every emit
sequence that needs scratch (stack arguments, global address loads, the global-store fold)
uses `r12` under the wide pool. The wide pool is only accepted when `nspill == 0` and no
`spill == -2` shows up; otherwise the old pool is re-run, so the old text stays byte-identical.
The measurement says the road is longer than expected: `-fopt-widepool` alone is only
**7,172 -> 7,169** (-3 instructions), and three units get one extra `MOV r12` (`main.c`
92->93, `stm32f4xx_hal_flash_ex.c` 486->487, `stm32f4xx_ll_utils.c` 384->387); combined with
`-fopt-arghint` it is **7,141 -> 7,106** (-35 instructions, 15 units changed, none longer).
The cost is that the usable pool drops from 8 callee-saved registers to 6, so the five
genuinely spilling functions in the corpus (`HAL_DMAEx_MultiBufferStart_IT` spills 70 values)
still spill with 12 entries and are not rescued; the 1,342-byte shrink is only typography
(`r2` is two characters shorter than `r10`) and is not a code-size measure. Both measurements
are far below the 200-instruction bar, so following precedent the switch is default-off and
stays out of the pipeline (`docs/WIDEPOOL.md`). Its value is that the "all four argument
registers are allocatable" premise is now validated -- the real payoff still waits for an
emitter that no longer borrows `r2/r3` and an allocator that knows who uses them, i.e. alpha-5.

S146 (an experiment, measured and reverted) finished the other half of S145's sentence: the
emitter no longer borrows `r2/r3` by number but picks its scratch per instruction. After
allocation it builds one 13-bit live-register mask per instruction from `defpos..lastuse`, and
each instruction takes its scratch from the registers the mask proves free -- and, when
callee-saved, that the prologue already pushes; if none is left a flag is set and the whole
function is emitted again with the old pool (the old text stays byte-identical). `r2/r3` can
then hold values even in a function that spills or rebuilds an address. On the 95 units the
result is **worse**: `-fopt-widepool -fopt-scratch` alone is 7,169 -> **7,171** (+2), and with
`-fopt-arghint` it is 7,106 -> **7,127** (+21); eight units change, only `stm32f4xx_hal_rcc.c`
(-6) and `stm32f4xx_hal_flash_ex.c` (-1) get shorter, while a call-crossing function such as
`HAL_DMA_Start_IT` grows by two `MOV`s -- the parameters are moved into callee-saved registers
at entry and back into `r2/r3` before the call. The root cause is that a value live across a
call still cannot live in `r2/r3` (the allocator's cross rule is unchanged), so the two extra
registers the wide pool gives a spilling function do not pay for the argument round trip. That
is exactly why S145's "accept the wide pool only when `nspill == 0`" was not caution but the
boundary of this road. The code is reverted under "criteria not met, revert"; the numbers stay
in this section and in `docs/WIDEPOOL.md` section 4.1.

S147 (an experiment, measured and reverted) turned to the **home** of cross-call values: it
opened the allocator's `cross` rule so a cross-call value may also land in r0–r3, with the
emitter storing it before an RM_CALL and loading it back afterwards, one `kslot` frame word per
such value. Round one also let `kallow` into the `-fopt-arghint` hint branch and it was
disastrous: `arghint + callkeep` went 7,141 -> **7,400** (+228, all 13 units grew, `hal_rcc.c`
+95, `hal_dma` +35) -- a cross-call argument that should move into a callee-saved register on
entry stayed in r0 because of the hint, adding one `STR`/`LDR` pair per call site. Round two took
the hint out of `kallow` and relaxed the victim guard, and all four pairs (alone / `arghint` /
`widepool` / `arghint+widepool`) came out at **+3** with exactly one unit changing
(`stm32f4xx_hal_rcc.c` 988 -> 991). The reason is arithmetic, not implementation: `kallow` only
fires when r4–r11 are all occupied, exactly one function in the corpus qualifies, and it does
not spill at all -- callee-saved costs 0 per call while r0–r3 costs at least 2, so only a
cross-call value that would otherwise spill *and* is called fewer times than it is used can pay,
and that condition never fired. Reverted under the same rule; numbers in `docs/CALLKEEP.md`. The
four attempts (S143 hint / S145 wide pool / S146 per-point scratch / S147 new home) hit the same
wall from different angles: r0–r3 are the cheap seat for **non-cross-call** values and the
emitter's scratch, not a home for cross-call values.

S148 (an experiment, measured and reverted) followed "the emitter does not own local variables"
downward and ended up refuting the premise itself: `[sp,#N]` appears only 202 times in
recommended-pipeline asm across the corpus (105 `LDR` + 97 `STR`), with 31 forward-foldable
store->load pairs at the same offset, while the same text holds 1,063 `MOV`s (478 of them reg,reg)
and 933 `RM_PEDGE` copies, 837 of which have a source used by edge copies only. The real "local
variable cost" is therefore in **edge copies and phi materialisation**, not frame cells. S148
tried letting a phi edge copy share a register with its source (the emitter already prints no
`MOV` when `a == d`). Version one expressed that as an allocator hint (reusing S143's `hint[]`
and running the allocation twice): `hint=651 acc=275 coal=0` -- a hint is a guess made before
the pass, the source is itself re-allocated in pass two, the two never meet, and from pass three
they chase each other's registers. Version two rewrote homes after the linear scan, checkably
(the source truly dies at the copy, `realuse == i`, and the new home has no other tenant across
the join range): 413 candidates, 379 rejected on interval conflict, 13 on `cross`, **21**
coalesced. Measured: **-20** alone (7,172 -> 7,152), -53 with `-fopt-arghint` (7,119), -90 with
`-fopt-arghint -fopt-widepool` (7,082). The root cause is register supply: a join value's live
range runs from the predecessor edge to its last read after the join, so the new home must be
free across **all of it**, and ten registers (twelve with the wide pool) cannot supply one -- the
wide pool's two registers lifting -20 to -90 is the same point from the other side. Reverted
under the rule; numbers in `docs/PHICOAL.md`.

S149 (`-fopt-split`, off by default, measured and kept) took S148's root cause apart: the
interval conflict is not a miscalculation, it is that one `[defpos, lastuse]` pair cannot express
"this value stops needing a register at a block edge". Liveness is no longer `free`d right after
use; each value keeps a per-block bitmap `bmask` plus the occupied extent `blo`/`bhi` inside a
block (live-out widened to the block end, live-in to the block start, in-block def/use at the
exact position). The conflict test becomes "same block, both present, and the extents really
overlap", with the single allowed overlap being the edge copy itself (the source ends at the
`RM_PEDGE`, the join value starts at the same instruction). The allocator's `used[]` mask and
eviction candidates therefore stop being blocked by non-overlapping values, and after allocation
a pass over every `RM_PEDGE` moves the join value onto the source's slot whenever no other value
in that slot conflicts with it (cross-call values still stay out of r0–r3). Measured: baseline
7,172 -> **6,984** alone (-188), **6,951** with `-fopt-arghint` (-221), **6,927** with
`-fopt-arghint -fopt-widepool` (-245); per unit 12 shorter, 83 unchanged, **0 longer**. First
density gain above the 200-instruction bar since S143; `make test-split` is all green and the
cropped build refuses the flag by name. Numbers in `docs/SPLIT.md`. (S151 later found and fixed
a soundness bug in this extent build; the corrected, sound figures are 7,008 / 6,978 / **6,937**
+ the 10 illegal shares charged back -- see §S151 below and `docs/SPLIT.md` §6.)

S150 (an experiment, measured and reverted) tried to finish S149's "allowed" into "preferred":
record `phsrc[dst] = src` for every `RM_PEDGE` and, when a join value is allocated after its
source already has a register, offer that register as `rme_pick_reg`'s hint (an S143 ABI hint
still wins). Six arms: `split` 6,984 (-188), `split+arghint` 6,951 (-221), `split+hint`
**6,979 (-193)**, `split+hint+arghint` **6,946 (-226)**, `split+hint+arghint+wide`
**6,924 (-248)** -- the hint is worth 3-5 instructions, far below the 200 bar; per unit 1
shorter, 93 unchanged, 1 longer (`hal_dma.c` 1,017 -> 1,018). The reason is that S149's
**post-allocation merge already is the complete "prefer"**: it reads the final register table
and does not depend on scan order, while the hint only acts at allocation time (a back edge's
source is not allocated yet, or the slot is held by a still-conflicting value; either way the
hint degrades to none). Reverted under the rule; `-fopt-splithint` no longer exists; numbers in
`docs/SPLITHINT.md`.

The root cause is that **the emitter does not own local variables**: armcc loads a global base
into `r9` once at function entry and derives `r10/r11/lr` from it, keeps C locals in registers
and uses `UBFX`, and a join simply lands on a register that already exists; the value form
materialises one value per assignment arm and pays a `MOV` into the join value's home, and
reloads the global base for every use. S148 refined the measurement: frame cells account for
only 202 accesses (31 forward-foldable pairs); the volume is 933 edge copies (837 pure edge
values) and 1,063 `MOV`s (478 reg,reg). S149 then removed part of the "whole live range"
constraint: once the join value's range is split at the block edge, it can share a home that is
free over just one stretch, which lifts -188 to -245 -- but the register count is unchanged, and
twelve registers carry 6,937 instructions over 95 TUs (after the S151 fix), still 1,312 short of
5,625. Crossing 1.0x
needs the alpha-5 full register allocator / the allocator preferring to share / a mem2reg-level
rewrite, not another peephole. **armcc is not beaten yet** (best arm 6,937 / 5,625 = 1.233x, after the S151 fix).

### S151: indirect calls (reverted) + an S149 soundness fix (kept)

S151 taught the value-form emitter to handle indirect calls (`BLX r12`: the callee lands in r12,
`ORR #1` sets the Thumb bit, and an indirect void call always pushes a dead value so the stack
machine's `IR_POP` stays balanced). It is correct and makes straight-line and 1--4 argument
indirect calls much shorter, **but none of the 95 TUs contains an indirect call, so the gain is
0**; the code is reverted under the 200-instruction rule (patch archived, `docs/CALLIND.md`).

Debugging the loop indirect-call miscompile traced it to an **independent S149 soundness bug**:
the per-block extent `bmask` omitted "live-through" blocks (live-in and live-out, no def/use/PEDGE
inside), so the conflict test skipped that block and a loop-carried cross-block invariant shared a
register with an edge copy on the boundary and was clobbered. **Plain split miscompiles it**
(`sp_carry`: array pointer taken before the loop, `q[i]` inside -- the defect build hits
`UC_ERR_READ_UNMAPPED`). Fixed in ten lines, `RME_BSET(bmask, ...)`, kept and wired into
`tests/run_split_tests.py`. It corrects the real split gain from 6,927 (-245) to **6,937 (-235)**:
the ten instructions between them are exactly the illegal shares the defect dropped. Details in
`docs/SPLIT.md` §6.

### S152: 64-bit mixed value form (measured -79, reverted)

S152 measured the path "let the value form handle 64-bit values": `rme_eligible` today rejects
any function containing a 64-bit value (`RM_R_64`), which covers 4 functions and 373 IR ops in the
corpus. With lo/hi word-pair C equivalents under the BASE 12 switches: `HAL_FLASH_Program`
66->42, `_IT` 51->31, `FLASH_Program_DoubleWord` 44->9 (three functions 161->82, **-79**);
`HAL_RCC_GetSysClockFreq` gets *slower*, 84->109 (four locals spill heavily in the value form and
the prologue grows to `PUSH {r4-r12, lr}`). Total -54 to -79, **below the 200 bar**, so it is not
implemented and `backend_arm.c` is untouched; only the numbers and implementation notes in
`docs/RMIR64.md` remain. Reproduce: `D:/AItools/tmp/s152_measure.py`, `s152/dw32.c`, `rcc32.c`.

### S153: headroom of splitting the join value at the edges (ceiling 199, no new mechanism)

"Splitting the join value's live range at the edges" was **already shipped in S149** (`-fopt-split`'s
per-block extents + `rme_split_conflict` + `rme_split_merge`); after S151 fixed its soundness defect
it measures -235 (7,172 -> 6,937). S153 builds no second mechanism and only measures the ceiling:
probes count 566 phi nodes and 1,120 edges corpus-wide, 663 edge `MOV`s in the final text with split
off and only **199** with `split+arghint+wide`. The bound of 199 is below the 200 bar, and part of it
must be paid anyway (spilled sources/joins 34, call-crossing joins in r0-r3 21), while the 96 genuine
conflicts need interval splitting that inserts one copy per split point - net 0. So no new pass and no
code change; only `docs/EDGESPLIT.md` (ledger, skip reasons, reproduction) is added, and the
`docs/PHICOAL.md` candidate row now says "shipped in S149, 199 left" instead of "needs interval
splitting". Reproduce with `D:/AItools/tmp/s153/{measure,stats2,mov,xcheck}.py`; the probes were undone
with `git checkout --`.

### S154: frame / spill headroom (spills already 0, frame ceiling 59, no new mechanism)

The "frame / spill" line turns out to have **no headroom in the recommended configuration**.
Spill side: with `-fopt-split -fopt-arghint -fopt-widepool` all **187 value-form functions report
`nspill = 0`**, and frame bytes drop from 1,076 B to 892 B (i.e. locals only); 110 of the
baseline's 145 spill slots belong to the value-form *candidate* for
`HAL_DMAEx_MultiBufferStart_IT`, which `-fopt-bot2` discards, so the final text never paid it —
the spill gain was already inside S149's -235. Frame side: the best arm has `PUSH` 170 / `POP` 228
/ `SUB` 28 / `ADD` 60, where one `PUSH` per function and one `POP` per return path are the floor;
only the 88 frame adjustments can move — folding the frame into `PUSH` is pinned by Thumb's
ascending register encoding to the 7 frames of at most 16 B (ceiling 14), and a shared epilogue
helps only framed functions (ceiling 45), **59 < 200** in total. So no new pass and no code
change; `docs/FRAMESPILL.md` carries the four-arm measurement, both ledgers, both ceilings and
the reproduction, plus one closing row in the `docs/PHICOAL.md` candidate table. Reproduce with
`D:/AItools/tmp/s154/{batch,fr,tail,fold,spm,s154b}.py`; the probe was undone with
`git checkout --`.

### S155: rme coverage (IRQ admission -78, the rest cannot move or is already booked, not implemented)

Measuring "can the last stack-machine functions move to the value form" ends at **8 functions /
620 instructions of stack machine** (8.9%) out of 95 TUs and 212 functions. Counting fix first:
`[r6]/[r7]` accesses are **not** frame accesses — of the three final text shapes only the stack
machine uses a frame pointer, while both value emitters use r6/r7 as value registers, so the only
reliable test is `MOV r6, sp`. The 8 functions fall into five groups: 5 are `is_irq` rejected
wholesale by `rme_eligible`, and admitting them measures **-78** (6,937 -> 6,859:
`HAL_FLASH_IRQHandler` -42, `HAL_GPIO_EXTI_IRQHandler` -13, PVD/NMI/SYSTICK -5 each, and the 8 weak
handlers in `stm32f4xx_it.c` -1 each). The emitted text returns exactly like the stack machine
(`POP {.., pc}` / `BX lr`, every callee-saved register it uses saved); semantics were checked per
function and nothing got longer, but 78 < 200. `MX_GPIO_Init` is 2 instructions *worse* in the
value form; `FLASH_Program_DoubleWord` is 64-bit (S152 booked -35); `HAL_DMA_IRQHandler` (333
instructions) stays rejected per `docs/EXPR_MODEL.md` 57.5 (join depth mismatch plus 8 `BLX ip`
callbacks). So no implementation and no code change: `docs/RMECOV.md` carries the counting fix,
the 8-function ledger, the five reasons, the IRQ measurement with its semantics check and the
reproduction; the `docs/PHICOAL.md` candidate table gets one closing row. Scripts in
`D:/AItools/tmp/s155/`; the probe was undone with `git checkout --`.

### S156: Allocator model (replacing linear scan has ceiling <=200, net 120 against armcc; value form spills nothing; not implemented)

Measuring "replace linear scan with graph colouring / coalescing" ends at **zero realisable
headroom, a ceiling that lands exactly on 200, and a net of only 120 against armcc**. Adding a
temporary `spill=%d` (`F->nspill`) to the value emitter `ark_rmemit_function` statistics line and
running all 95 TUs in the official `BASE+BEST` gives `taken=189 / left=23 / spill_vals=0` — of 212
functions the 189 taken by the value form **spill not one value**; the alpha-2 pressure
(`ARKCC_RMIR_LS=1`) only spills (`spills=37`, 28 functions) when starved to 5 registers, is
`spills8=0` at 8, and the current 10/12 pool has no supply gap. The 95 `pp_spill` lines that really
stay on the stack **all sit in 9 stack-machine functions** (`HAL_DMA_IRQHandler` 52,
`HAL_DMAEx_MultiBufferStart_IT` 30, `HAL_FLASH_IRQHandler` 5, `FLASH_Program_DoubleWord` 2, four
IRQs 1 each) — the stack-machine emitter's account (S155 IRQ admission -78), which the value-form
allocator cannot touch. The only thing left to squeeze is register-to-register `MOV` coalescing,
whose text-level renamable ceiling is **200** (stack machine 22, value form 178; 142 are
ABI-forced argument destinations, the pool-dest conservative subset only 58); the `MOV` net gap
against armcc is 120 — even the optimistic 200 cannot clear the bar. So not implemented, no code
change: `docs/ALLOCMODEL.md` (four pieces of evidence, family ledger, reproduction) plus one closing
row in the `docs/PHICOAL.md` candidate table; scripts in `D:/AItools/tmp/s156/`, probe undone with
`git checkout --`.

### S157: Constant pool ("pool 0" was a counting artifact; the pool is in use, 846 vs 391; litpool already delivers -1,422; headroom ceiling 185; not implemented)

The starting point "constant pool pool 0 vs 391" is itself a **classifier artifact**: arkcc emits
32-bit constants through a symbol-form literal pool (`LDR rX, .Llit_N` plus trailing `.word`), while
the S156 family classifier only recognised the direct `LDR rX,[pc,#imm]` form and booked 846 pool
loads into `mem`. Recounted by symbol form: **arkcc pool loads 846, armcc 391** — arkcc has 455
more, so "recover 391" is the wrong direction. The pool channel is already harvesting gains:
`-fopt-litpool` lives in `BASE`, and turning it off takes the corpus from **6,937 to 8,359
(+1,422)**; `-fno-opt-constcache` stays at 6,937 (candidate pairs already pooled + `--reloc-data`
poison; 0 gain). Only two pieces remain: the 15 `MOVW/MOVT` pairs all sit in 4
`__arkcc_init_globals` as `.arkdata`/`.arkdatasym` linker patch values (litpool rejects them by
design; rewriting as pool loads is worth only those 15); and the **458 repeated loads of the same
constant / 181 sites / 62 functions**, of which 219 are in `HAL_DMAEx_MultiBufferStart_IT` (1,175 vs
447, S155 stack-machine coverage debt, gap 728). Ceiling for keeping constants resident in a
callee-saved register: per-constant dedicated PUSH/POP (Sigma max(0,c-3), c>=4) **185**, per-function
shared PUSH/POP top-4 **149**; and since `-fopt-regalloc` already uses r8-r11 for hot slots, the
landable figure is nearer 149. Optimistically **15 + 185 = 200, exactly the bar**, with both ends
assuming zero extra MOVs and all high registers free — **it cannot clear the bar**, so by rule no
implementation and no change to `backend_arm.c`; only `docs/POOL.md` / `.en.md`, one row in the
`docs/PHICOAL.md` candidate table, and a footnote under the `docs/ALLOCMODEL.md` §3 family table
(correcting `pool 0`). Script `D:/AItools/tmp/s157/pool.py`; the armcc side must set
`TMP=TEMP=TMPDIR=D:/AItools/tmp` (otherwise it reports a wrong total of 4,575).

### S158: whole IR/expression materialisation model (text-level strictly 60 / loosely 176 foldable; the 19% expansion-rate press lives in register allocation, contending for r8-r11; does not clear 200)

The "whole IR/expression materialisation model" is not a switch but the question "how many instructions each
IR operation expands into". Measured from both ends: **IR side** with `ARKCC_DUMP_IR=1` per TU, 95 TUs /
212 functions / **16,588 IR operations** collapse into **6,937** assembly instructions (0.418 per op, ~2.4
ops fused; minus `LABEL` 1,719 + `FUNC_BEGIN`/`FUNC_END` 424 leaves 14,445 executable, 0.480); the trunk is
`PUSH_INT` 4,946 + `BINARY` 2,615 + `PUSH_VAR` 1,427 + `LOAD_IDX` 1,119, with `PUSH_*`/`POP`/`DUP` already
fused in pairs. Reaching 5,625 needs the expansion rate pressed a further **19.0%** (0.418→0.339), not a
peephole-sized quantity. **Text side**, on the final 6,937, a two-metric census of "single materialisation,
then foldable" shapes gives **strict (single def/single use in the block) only 60** (address 11, in-block
load CSE 38, shift into operand 2, ITE to branch 9) and **loose (consumed within the next 1–2) 176**
(address 46, load CSE 38, shift 28, ITE 36, slot reload 28). The drops 46→11 and 28→2 are exactly "value
shared by several uses" — address materialisation **is already efficient**, not waste; at least 61 of the 176
loose are pseudo-opportunities, leaving a true ceiling of ~115. The other family, cross-block residency
(constants 185/149, `MOV` coalescing 200 net 120, frame spill 59, rme 78), **cannot be added to these 60**:
they contend for the same r8-r11 set, already filled on hot slots by `-fopt-regalloc`. History matches
(`docs/EXPR_MODEL.md` §103.4: only 2 of 816 `MOV #imm` consumed by the next three-address instruction, only
32 of 128 `ADD/SUB rD,rS,#imm` followed by an access; §104.2's five text rewrites total 145 = 6.5% of 2,223).
**Cannot clear 200**; not implemented, no code change; only `docs/EXPRMAT.md` / `.en.md` and one candidate row.
Scripts `D:/AItools/tmp/s158/{build,ircensus,ircensus2,census2,census3}.py`.

### S159: calling-convention/ABI side (reclaimable 69, net +40; marshalling suffix 290 vs 157; does not clear 200)

The "calling-convention/ABI side" is two things: the cost of placing arguments into `r0-r3` (or the stack) at the
call site, and the `MOV` cost of moving the result out of `r0` at the return point. This layer was attacked three
times before, each <200 or a regression: `ARGHINT` (S143, argument-register hints, implemented), `CALLKEEP`
(S147, keep values resident in `r0-r3` across calls, measured **+3 and reverted**), `TAILCALL` (implemented),
`CALLIND` (S151, measured 0). This round measures the residual: **size** via the "contiguous marshalling suffix"
(scan back from each `BL` to the first instruction that neither writes `r0-r3` nor stores to the stack) — across
212 functions and 6,937 instructions it totals **290** (armcc 157), 4.2% of the text (armcc 2.8%), 1.59 per call
(armcc 1.03); breakdown `LDR` 63/33, `MOV #imm` 43/20, `MOV reg` 80/56, `ALU` 94/24, stack 10/24; most of the
`LDR`/`ALU` gap is "compute into a temp then `MOV r0,x`", the S158 register-placement account, not ABI moving.
**Reclaimable**, counted per instruction over 184 common functions (ark 6,424 / arm 5,026): argument side
`arg_reg_src_dead` (source dead after the call, coalescible) **34** vs 22, `prologue_param_notlive` (callee
parameter not live across a call, could stay in place) **12** vs 5; return side `ret_mov_keepable` (result need
not move) **10** vs 0, `ret_mov_dead` 3 vs 2, `ret_str_sp` (return stored straight to stack) **7** vs 0,
`ret_spill_reload` (stored then reloaded) **3** vs 0. **Reclaimable total 69** (argument 46 + return 23), armcc
29 under the same metric, **net +40**. Samples: `FLASH_Program_DoubleWord` has `MOV r3,r0; MOV r0,r5; MOV r1,r7;
MOV r2,r4` before a call with all four sources dead; `HAL_DMA_DeInit` entry `MOV r4,r0; CBNZ r4` where `r4` is not
live across a call, so `CBNZ r0` would do. **Conclusion**: 69 is only 5.3% of the 1,312 to cut — under a third of
200 — and cashing it in needs "resident in r0-r3", the very mechanism S147 disproved as +3. **It cannot clear
200**; not implemented, no code change, only `docs/ABIMAT.md` / `.en.md` and one candidate-table row. Repro
scripts `D:/AItools/tmp/s159/{armbuild,abi_final,abi4,abi5}.py`.

### S160: cross-function IPO/LTO side (whole program saves at most −6; inlining +30/+188/+35; cannot clear 200)

`--ipo`/`-flto`, cross-TU inlining, `--const-global`, static pruning, `--split_sections`,
`-c --obj-ir` + `-link --lto` and partial linking `-r` are all delivered features (`docs/IPO_LTO.md`,
`OBJ_IR.md`, `PARTIAL_LINK.md`); this round only measures how much a whole-program build saves over
the sum of 95 single TUs. Measurement artifact: a temporary `-DARK_POOL_SIZE=1GB` binary (the default
256 MB pool aborts with `memory pool exhausted` holding 95 TUs of IR); the repository default is
untouched. Six arms (same 95 TUs, BASE+Best15, `-O2`): single TU 6,937 / `--ipo --no_autoinline`
**6,931 (−6)** / `--ipo` **6,967 (+30)** / `--ipo --const-global` 6,967 (byte-identical) /
`--ipo --size-weight=0` **7,125 (+188)** / `--ipo --size-weight=9` **6,972 (+35)**. **Arithmetic of the
inlining loss**: a Thumb call is one `BL`, the smallest callee is 3 instructions (`HAL_GetTick`), and the
98 cross-TU edges point at only 16 callees with 68 of them into `HAL_GetTick` — copying a 3-instruction
body to 68 sites nets +136; cutting `BL`s 220 → 114/99/138 does not pay for it. The only profitable case
is a single-site callee's prologue/epilogue, and across the 9 single-site callees that is **24**
instructions (the theoretical ceiling). **Constant propagation is 0**: the corpus's only file-scope
`const` objects are the arrays `AHBPrescTable[16]` and `APBPrescTable[8]`, which the criteria reject.
**Dead functions**: `--ipo` prunes `static` only (by design); inlining freed 16 statics / 95 instructions
but grew callers by 131; a whole-program reachability scan finds 179 functions / 5,679 instructions (82%)
unreachable, but both compilers' per-TU text metric includes them, a real firmware link removes them for
both sides, and pruning externals in the compiler is unsound — so it counts for nothing. armcc 5.06 has
no `--lto`; this dimension is "we have what it cannot do". **Conclusion: cannot clear 200; the `--ipo`
road is closed; not implemented, no code change** — see `docs/IPOGAIN.md`.

### S161: per-function code generation (strictly removable 50, removable 42, nine-in-one arm −36, cannot clear 200)

The previous five layers measured *what the IR looks like*; this one measures whether the same IR can be
made shorter. Metric: Best 15 arm, 95 TUs, `-O2`; 6,937 instructions / 16,588 IR ops = **0.418 asm/op**.
Three lines of evidence: (1) **per-function paired diff** (184 pairs): function-for-function 6,570 vs
armcc 5,157 = **+1,413**, 102 longer (gross +1,559), 29 shorter (gross −146), 53 equal; two metric
corrections first — armcc's 5,625 includes **468 `__rev16/__revsh/__rrx` helper instructions** (arkcc emits
none, so `.text` 5,157 is the like-for-like count), and arkcc keeps **26 functions out of line, 367
instructions** (all have real `BL` sites; armcc inlined everyone away); the overspend head is
`HAL_DMAEx_MultiBufferStart_IT` +192 (1175/983), `HAL_DMA_IRQHandler` +161 (332/171),
`HAL_RCC_OscConfig` +114, `HAL_GPIO_Init` +77, `SystemCoreClockUpdate` +63.
(2) **strict liveness dead writes**: of the loose 411 (353 writes + 58 loads), **168 are return-value
placeholders** (`MOV r0,#k` immediately before `POP {…,pc}`), 20 are `MOVEQ/MOVNE` pairs inside `IT`
blocks, 15 are `MOVW/MOVT` constant pairs and ~60 come from merged blocks at un-split function boundaries /
local labels → after corrections only **50** remain (12 duplicate stack reloads + 14 literal-pool dead
loads + 14 dead register writes + **8 MMIO volatile reads that must not be removed**) → removable **42**,
concentrated in `HAL_DMAEx_MultiBufferStart_IT` 16 and `HAL_DMA_IRQHandler` 15.
(3) **measured switches**: nine-in-one `bt2` **−36** (`ubfx` −22, `gvn` −13, `bittest` −1; `deadins`,
`deadpush`, `copyprop`, `live`, `peep`, `bitmask` all **0** because they already sit in the default
pipeline). The ceiling (42) and the measurement (36) sit close together: this line is out of material, not
unimplemented; closing the gap needs −1,312 (−18.9%), 26× more. **Conclusion: cannot clear 200; not
implemented, no code change**; `-fopt-ubfx` stays off by default — see `docs/CODEGEN.en.md`.

### S162: reworking the IR model (0.339 requires replacing the stack IR; 240 gross / 51 safe; cannot clear 200)

The previous seven rounds worked after the IR was frozen; this is the first round that changes the IR
itself. Going from 0.418 (6,937 / 16,588) to 0.339 (5,625 / 16,588) needs **1,312** saved — 92.9% of
the per-function paired gap against armcc (186 pairs, 6,570 vs 5,157 = **+1,413**). The class-by-class
diff accounts for all of it: **address/constant re-materialisation +709 (50.2%)** (`ldrlit` 806/391
+415, `immmov` 595/389 +206, `MOVW/MOVT` 88/0 +88), `pushpop` +220 (machine-stack temporaries 95/2),
`load`+`spill_load` +183, `logic` +179, `movreg` +117, `store`+`spill_store` +93, with
`shift`/`addsub`/`branch`/`cmp`/`extend`/`other` netting −111. Shapes: **846 literal loads over only
388 distinct symbols (2.18 per symbol, armcc 391)**; a single indirect call in `HAL_DMA_IRQHandler`
degrades to `PUSH {r0} … PUSH {r5}; POP {ip}; ORR ip,ip,#1; POP {r0}; BLX ip` (9 instructions where a
register IR needs 5); of **450 same-block duplicate field loads only 16 are legal** (339 because the
destination register does not survive one statement, 95 blocked by a real aliasing store). Oracle
ceilings sum to **1,636** (1.25× the target, i.e. nearly every item must land at once); strict legality
leaves **240 gross** (literal dedupe 77 + redundant extend 31 + stack temporaries 95 + slot round trip 17
+ field CSE 16 + `MOV` round trip 4), ≈**190–210** after de-duplicating against S161's strict 50, of
which only **51** is allocation-free. Variant arms: `-fopt-pushpop` already takes 141→95 (−30) and
cannot take the remaining 95; `-fopt-gvn` saves 13 but moves no literal reload (77 → 77).
**Conclusion: cannot clear 200; not implemented, no code change.** Getting 1,312 requires replacing the
stack IR with a virtual-register/SSA IR plus a global allocator (a rewrite that re-prices the five
existing channels) — see `docs/IRMODEL.en.md`.

### S163: virtual-register IR (replacing the stack machine with a three-address IR with live ranges and global allocation buys 380–472 — **the first dimension to clear the 200 bar** — but only 1.149x–1.166x armcc, needs the S8b rewrite, not implemented)

The previous eight rounds drove all five text-layer channels to their ceiling; this round measures "replace
the IR itself with three-address form plus global allocation" for the first time. Control arms first:
`-fopt-vreg` / `-fopt-vstack` / `-fopt-slotreg` / `-fopt-coalesce` / `-fopt-constcache` are **all ±0** on Best15
(6,937), the first four byte-identical; `-fopt-regalloc-near` / `-fopt-vreg -fopt-regalloc` **+6**,
`-fopt-gvn` **−13**, `-fopt-ssaemit` / `-fopt-rmemit` **+489** — the rename route is exhausted, and "change the
form before adding allocation" produces a worse intermediate (the +489).

The real material is five legalisations: (1) **value retention 501 gross** (literal **458** over 846 loads /
**388 distinct symbols**, frame 40, field 3 under the strict test; interval-graph colouring by keyed live range
gives **302 / 343 / 377 / 394** at K=3/5/7/8, at the cost of **17 of 65 functions having no PUSH** and needing a
new `PUSH/POP` = −34); (2) **copy coalescing 289 → 47 truly removable** (entry 74 + pre-call argument 74 +
return move-out 64 + return-value prep 30 are all ABI-forced); (3) duplicate immediate materialisation **35**
(`constcache`'s `CC_MIN_COUNT=5` only eats MOVW/MOVT pairs, so it cannot reach these); (4) single-register
`PUSH/POP` idle **13 pairs = 26**; (5) `AND #imm` + `CMP #0` → `TST` **4**; block-entry `MOV rD,rS` **0** (no
join-edge copies — blocks are duplicated).

Four projections: K=3/5/7/8 net **380 / 421 / 455 / 472** → landing at **6,557 / 6,516 / 6,482 / 6,465** =
**1.166x / 1.158x / 1.152x / 1.149x** armcc, still **932 / 891 / 857 / 840** behind. **This is the first
dimension to clear the 200 bar**, but the only path to it is S8b (a full stack-machine replacement plus global
allocation), and `docs/RA_MODEL.md` 4.1a's freeze criterion (a ceiling short of 5,619 → S8b stays shut) still
holds at every tier (the best, 1.149x, still falls short), while the `-fopt-rmemit` +489 already shows the
intermediate is worse. **Conclusion: clears 200, does not beat armcc; not implemented, zero code change**; the
conflict between the 200 bar and the 5,619 target is left to a later decision, see `docs/IRVREG.en.md` 10.

### S164: literal/base retention actually implemented (`-fopt-keep`) — net **60 instructions (0.86%)**, far below the K=5 bar of 300, **default off, opt-in**

Item 1 of the landing order in `docs/IRVREG.md` §10 is now real code, not a projection: a text-layer pass after
`ark_orphanframe_function` keeps the **first** load of a pool word `.Llit_n` or a frame slot `[sp,#n]`/`[r6,#n]`
in a callee-saved register, deletes the later loads of the same key and retargets their readers; the PUSH/POP list
is widened and `SUB/ADD sp, sp, #n` shrinks by four bytes per register, so the widening costs no instruction.
Measured on 95 TU / Best15: **6,937 → 6,877 (-60, -0.86%), bytes 276,870 → 275,807**; eleven units change (largest
`hal_flash_ex` -12, `ll_utils` -10, `gpio` -9), 28 functions change, none grows, the other 84 units are
byte-identical. Differential execution (4 firing fixtures 54→50/121→118/81→78/69→68, 2 declining fixtures
byte-identical, 40 random programs with 10 firing) agrees on values and the 512-byte SRAM snapshot. S163's
501 / 343-at-K=5 is a **gross count with no dominance constraint**; implemented it collapses into "most keys are
loaded once / values do not live across blocks / later loads are not dominated", with rejections `consumer/dom` 80,
`livepastblock` 54, `nodom` 49, `blockend` 21, `rewritten` 6, `no holder` 4, `itbranch` 1 and 167 functions that
had keys but zero gain. **Below the 200 bar → off by default** (`-fopt-keep` opt-in, `ARKCC_FEATURE_OPT_KEEP`
croppable, refused by name as `C3900U` when compiled out). This round also fixes a serious bug (the epilogue
emitted `POP {..., lr}` and the function fell into the literal pool) and records a pre-existing miscompile
(`-fopt-split` + `-fopt-bot2` together clobber a loop variable; S149's area, not fixed). See `docs/KEEP.md`.

### S165: real copy coalescing actually implemented (`-fopt-coal2`) — net **20 instructions (0.29%)**, far below the 200 bar, **default off, opt-in**

Item 2 of the landing order in `docs/IRVREG.md` §10 is now real code: a whole-function text-layer pass
`ark_coal2_function` (after `ark_orphanframe_function`, before `ark_keep_function`) coalesces in-block
`MOV rD,rS` in both directions — forward retargets later reads of `rD` to `rS` up to the next write, backward
retargets the single producer of `rS` to write `rD`; rule 0 deletes dead copies outright; `IT` blocks, register
lists, writeback, `BL/BLX` argument registers and the r6 frame pointer are all refused; every rewritten line
round-trips `lv_same` before `lv_repl_reg`+`lv_rebuild` emission and a final `pp_splice`. Measured on 95 TU /
Best15: **6,937 → 6,917 (-20, -0.29%), bytes 276,870 → 276,572**; four units change (`hal_flash` -12,
`hal_flash_ex` -4, `dma_ex` -3, `gpio` -1), 20 copies deleted and 19 lines renamed, none grows, the other 91
units byte-identical; additive with `-fopt-keep` (6,857). Differential execution: 3 firing fixtures
81→77/61→58/61→59 + 1 declining fixture byte-identical, values, 512-byte SRAM snapshot and sp all agree.
S163's "47" only checked src death + dest not live-in, not register reuse / hard barriers / same-instruction
read-modify-write in the rename region, so the real pass collapses to 20; the offline recount (fixing 5 bugs in
the offline library) gives refusals: 176 ABI moves where nobody reads rD in the block, 80 same-instruction
read-modify-write of rD, 59 hard barriers, 310 no producer of s in the block; cross-block forward rename
ceiling 0. **Far below the 200 bar → off by default** (`-fopt-coal2` opt-in, `ARKCC_FEATURE_OPT_COAL2`
croppable, refused by name as `C3900U` when compiled out). See `docs/COAL2.en.md`.

### S166: duplicate immediate materialisation actually implemented (`-fopt-immreuse`) — net **17 instructions (0.245%)**, far below the 200 bar, **default off, opt-in**

Item 3 of the landing order in `docs/IRVREG.md` §10 is now real code: a whole-function text-layer CFG
must-analysis pass (after `ark_coal2_function`, before `ark_keep_function`) that generalises `-fopt-remat`'s
straight-line rule to the control-flow graph. State is rX -> constant id; IN of a non-entry block is the
intersection of every predecessor's OUT; a materialisation sets its id, any other instruction kills written
registers per `lv_rw`, and an `IT` and everything under it clears every register; a materialisation whose
register already holds the same id is deleted whole. Only numeric `MOV/MOVW rD,#imm` and `LDR rD,.Llit*` are
accepted (`MOV`/`MOVW` never mix); delete only, no rewrite/insertion; functions with unresolved branch targets,
`!`, post-index, writeback, `BX` other than `lr`, pc writes other than `POP`, or more than 1024 keys are left
untouched; only blocks reachable from entry are rewritten. Measured on 95 TU / Best15: **6,937 → 6,920
(-17, -0.245%), bytes 276,870 → 276,490** (4 MOV + 13 LDR); nine units change (`hal_flash` -5,
`hal_cortex`/`hal_flash_ex`/`hal_pwr`/`ll_utils` -2 each, `gpio`/`main`/`hal`/`system` -1 each), none grows,
the other 86 units byte-identical; prologues/epilogues and frame adjustments byte-identical. Differential
execution: 3 firing fixtures 79→78/79→78/71→69 + 1 declining fixture byte-identical, values, 512-byte SRAM
snapshot and sp all agree. S163's "35" was a linear-scan estimate ignoring CFG/branch arms, and remat already
contributes 108 on the baseline (`-fno-opt-remat` 7,045); the `CC_MIN_COUNT` 5→2 constcache route has almost
no repeated pairs and nets 0 instructions at c=2, and caching MOV saves no instructions, so it was not enabled
and the CFG dataflow form was implemented instead. **Far below the 200 bar → off by default**
(`-fopt-immreuse` opt-in, `ARKCC_FEATURE_OPT_IMMREUSE` croppable, refused by name as `C3900U` when compiled
out). See `docs/IMMREUSE.en.md`.

### S167: function-wide three-address value retention and numbering (`-fopt-3addr`) — Best 15 arm net **-204 instructions (2.94%)**, **clears the 200 bar for the first time**; only -170 on the recommended pipeline, below the bar, **off by default, opt-in**

Item 4 of the landing order in `docs/IRVREG.md` §10 is now real code: a function-wide
value-retention and numbering pass on the value-form three-address RMIR (inside
`ark_rmemit_function`, after `rme_dce`, before the CFG tables and live ranges).  It is **not**
the full S8b IR rewrite; it fills in repeated materialisations across sibling branches / multiple
switch chains: class A merges wide constants (non-modified-immediate `RM_MOVI`) and
`RM_LEASYMBOL/LEAFUNC/LEASTR/LEA` of one key — rename onto a dominator if one exists, otherwise
intersect member-block dominator sets, hoist one new def before the first non-`LABEL/PARAM/GETARG`
instruction of the LCA block, NOP the originals and redirect readers; a group with `u > cnt+2`
(uses exceed definitions by more than 2) is skipped whole; class B does dominating GVN on
`RM_ALU/ALU1/TRUNC` (`+ & | ^` commutative, at most 8 rounds).  Merged values are recorded in
`F.rmop/rmcnt` (remat budget = number of dropped member definitions); the 12 `F.rm*` remat guards
were widened to `ADDRKEEP || 3ADDR`; `gvn`/`addrkeep` yield when 3addr is on.  Structural failure
or allocation failure returns -1 and the caller abandons the value form.  Measured on 95 TU /
**Best 15 arm: 6,937 → 6,733 (-204, -2.94%), bytes 276,870 → 272,804**; 14 units change
(`hal_rcc` -72, `hal_rcc_ex` -25, `ll_utils` -17, `hal_flash` -16, `hal_flash_ex` -14, `hal_exti`
-13, `hal_gpio` -11, `main` -10, `system` -10, `hal_pwr` -7, `gpio`/`hal_cortex`/`hal_pwr_ex` -3
each, `hal_dma` same 1,015 count but different text), none grows, the other 81 units
byte-identical; function set unchanged, 45 shorter, the only longer `main` 17→18 (+1, bounded
+2 allowance side effect).  Threshold sweep: `u<=cnt` 6,741 (-196), `+1` 6,739 (-198), **`+2`
6,733 (-204, chosen)**, `+4` same 6,733.  **On the formal 12-switch recommended pipeline (7,172)
it only saves 170 (7,002, -2.37%), 30 short of the 200 bar** → by the recommended-pipeline measure
**off by default** (`-fopt-3addr` opt-in, `ARKCC_FEATURE_OPT_3ADDR` croppable, refused by name as
`C3900U` when compiled out).  Differential execution: 3 firing fixtures 74→71/87→84/76→73 + 1
declining fixture byte-identical, values, 512-byte SRAM snapshot and sp all agree.  S163's
380–472 remains the S8b full-rewrite account; the 219 repeated `.Llit` loads in
`HAL_DMAEx_MultiBufferStart_IT` stay because register pressure makes the allocator remat.  See
`docs/3ADDR.en.md`.

### S168: S8b virtual-register form of the value-form IR rewrite (`-fopt-vregir`) — Best 15 arm net **-213 instructions (-3.07%)**, **-9 more** than 3addr; recommended-pipeline increment only -2, **off by default, opt-in**, still short of armcc

Item 5 of the landing order in `docs/IRVREG.md` §10: a virtual-register pass over the value-form
three-address RMIR, a superset of S167 `-fopt-3addr`.  Inside `rme_3addr` the `vreg` flag branches:
the class A use gate is opened for vregir (`!vreg && u > cnt+2` only skips in 3addr mode; removing
the gate on 3addr alone gave 6,733 → 6,725, -8); new `r3_gvn_hoist` groups by (op, aux, val,
src0, src1) and hoists identical pure computations with no dominance relation (`RM_ALU` excluding
`DIV/MOD`, `RM_ALU1`, `RM_TRUNC`) to the deepest common dominator when operands are available at
the insertion point, writing a fresh vreg and rewriting readers; S139 `rme_gvn`/`rme_gvn_loads`
run when `vregir || (gvn && !3addr)` (**load CSE has 0 hits on the corpus**, recorded honestly);
`addrkeep` yields.  **Narrow-constant merging was a negative result and was reverted** (6,937 →
7,253/7,244/7,190).  Measured on 95 TU / **Best 15 arm: 6,937 → 6,724 (-213, -3.07%), bytes
276,870 → 272,621**; 14 units change (`hal_rcc` 867 and `hal_flash` 497 change further by -5/-4
vs 3addr, the other 12 same as 3addr), none grows, 81 units byte-identical; increment over
`-fopt-3addr` (6,733) is **-9**; stacked with `3addr+keep+coal2+immreuse` 6,688 → **6,677**,
increment **-11**.  **12-switch recommended pipeline 7,172 → 7,000 (-172), only -2 over 3addr's
7,002, far below the 200 bar** → **off by default** (`-fopt-vregir` opt-in,
`ARKCC_FEATURE_OPT_VREGIR` croppable, refused by name as `C3900U` when compiled out).
Differential execution: 4 firing fixtures 74→71/87→84/76→73/71→70 (`pure_hoist` proves
`r3_gvn_hoist`) + 1 declining fixture byte-identical.  `OFF IS OFF` holds byte-for-byte.
**armcc is still not beaten**: all 7 switches 6,677 / 5,625 = 1.187x (+1,052), recommended
pipeline 7,000 / 5,625 = 1.244x.

### S169: full-coverage value-form IR rewrite (`-fopt-fullir`) — Best 15 arm net **-222 instructions (-3.20%)**, **first Best 15 result to clear the 200 bar with 222**; recommended pipeline 7,172 → 6,971 (-201); still short of armcc

S168's value-form three-address RMIR still refused three function classes whole (IRQ,
indirect calls, 64-bit).  `-fopt-fullir` admits all of them on the same RMIR + global
linear-scan allocator (`rme_alloc`) pipeline: `is_irq` functions via their `EXC_RETURN`
path; indirect calls carry the callee as `args[0]` (parked in r12, Thumb bit set,
`BLX r12`; void indirect calls keep a one-word placeholder); 64-bit values become **pairs
of 32-bit vregs (lo, hi)** — `IR_GETARG` width 8 recomputes the AAPCS pairing with
`aapcs_assign` (even alignment; aux low 8 bits are a word-slot key, not arg_idx) + two
`RM_PARAM`; `IR_PUSH_VAR`/`IR_STORE` w8 push/clear a word pair (STORE refuses the pair);
`IR_CALL` counts 2/1 words from the argmask via `rm_call_words`/`rm_call_home`; `IR_64BINARY`
constant `SHR` evaluates the shift amount with `rm_const_eval` and decomposes into 32-bit
`LSR/SHL/ORR/ASR` sequences (`k=32` special-cased); capacity multiplier gated 8x.
**64-bit boundaries**: constant SHR only; no other 64-bit ops/returns, no float/double, no
w8 store, no w>8.
Measured on 95 TU / **Best 15 arm: 6,937 → 6,715 (-222, -3.20%), bytes 276,870 → 269,958**;
9 units change (`hal_flash` -94, `dma` -83, `hal_gpio` -13, `exti` -9, `stm32f4xx_it` -8,
`cortex`/`pwr`/`rcc` -5 each, `main` same count 88 with text change), none grows, 86 units
byte-identical; flash 64-bit functions `HAL_FLASH_Program` 66→53, `HAL_FLASH_Program_IT`
51→39, `FLASH_Program_DoubleWord` 44→17; stacked with `vregir+3addr+keep+coal2+immreuse`
6,677 → **6,443 (-234)**; **12-switch recommended pipeline 7,172 → 6,971 (-201, clears the
200 bar)**, plus `-fopt-vregir` 7,000 → 6,781 (-219); switch default off (`-fopt-fullir`
opt-in, `ARKCC_FEATURE_OPT_FULLIR` croppable, refused by name as `C3900U` when compiled out),
`OFF IS OFF` holds byte-for-byte.  Differential execution: 5 firing fixtures
285→269/219→200/87→82/87→85/59→58 (64-bit shift, 64-bit argument, indirect call, void
indirect call, IRQ function) + 1 declining fixture byte-identical.  **armcc is still not
beaten**: all 8 switches 6,443 / 5,625 = 1.145x (+818), recommended pipeline 6,971 / 5,625
= 1.239x.  See `docs/FULLIR.en.md`.

### S170: mem2reg-level locals (`-fopt-mem2reg`) — Best 15 + fullir arm net **-112 instructions (-1.67%)**, below the 200 bar, off by default (opt-in); armcc still not beaten

The S167-S169 value-form IR covers most functions, but non-address-taken `volatile` local
slots were still refused by `IR_AUX_VOLATILE` in `ark_rmir_slot_ok` and the
`IR_PUSH_VAR`/`IR_STORE` guards in `rm_plan_step`, and negative slot operands were refused
whole-function by `rme_eligible`'s `call_argneg`/`store_srcneg`/`idx_srcneg` before
`rme_slotize` renamed them.  `-fopt-mem2reg` does only two things: when on, relax
non-address-taken volatile local slots (`COMPLEX`/`SLOT64` still refused; peripheral volatile
reads `IR_LOAD_IDX` and volatile globals stay in memory; dead writes to local volatile can be
removed by other passes), and run `rme_slotize` before `rme_eligible` (both the valform and
else branches switch order).  The w==4 signedness relaxation was tried and reverted
(`HAL_GPIO_Init`/`DeInit` value shape got worse, `bot2` fell back, +40 overall).
Measured over 95 TUs / **Best 15 + fullir arm: 6,715 → 6,603 (-112, -1.67%), bytes 269,958
→ 266,933 (-3,025)**; 10 units change (`hal_gpio` -21, `hal_rcc` -18, `pwr_ex` -18,
`rcc_ex` -12, `main` -11, `hal_msp` -11, `gpio` -9, `pwr` -8, `flash_ex` -3, `dma` -1), none
grows, 85 units byte-identical; `-fopt-mem2reg` alone (Best 15) 6,937 → 6,866 (-71);
12-switch recommended pipeline + fullir 6,971 → 6,895 (-76); stacked with
`vregir+3addr+keep+coal2+immreuse+fullir` 6,443 → **6,340 (-103)**; rmemit coverage 211/212
(only `HAL_RCC_GetSysClockFreq` declined for 64-bit), 8 `addr-taken` slots left (local
structs passed by pointer, needs SROA/copy-in-out).  All arms below the 200 bar → **default
off (`-fopt-mem2reg` opt-in, `ARKCC_FEATURE_OPT_MEM2REG` croppable, refused by name as
`C3900U` when compiled out)**, `OFF IS OFF` byte-for-byte.  Differential execution: 4 firing
fixtures 70→59/83→82/72→68/118→115 + 1 declining byte-identical.  **armcc still not beaten**:
best stack 6,340 / 5,625 = **1.127x** (715 more), Best 15+fullir+mem2reg 1.174x,
recommended pipeline 1.226x.  See `docs/MEM2REG.en.md`.

### S171: cross-call global-base residency (`-fopt-basekeep`) — Best 15 + fullir + mem2reg arm net **-112 instructions (-1.70%)**, Best 15 arm -90; below the 200 bar, off by default (opt-in); armcc still not beaten

In the value-form IR the same wide constant / global address / function address / string
address is materialised once per call or per basic block.  `-fopt-basekeep` runs in
`ark_rmemit_function` (after the gbase decision, before emission) on non-leaf functions with an
`RM_CALL`: single-definition candidates (wide `RM_MOVI`, `RM_LEASYMBOL`, `RM_LEAFUNC`,
`RM_LEASTR`) are grouped by key, positive-gain groups (`oldsum > mat + add`) take free r4-r11 pool
registers unused in both `rme_used_mask` and `g_gb_slot` (no existing value evicted), their
defining instructions become NOPs and the constant is materialised once in the prologue after
the PUSH.  The cost model charges the per-use `MOV` for call arguments and return values into
`add`, removing the earlier +1 fake gain on main.c.  While implementing it we found the
pre-existing `cp_ins` `op[4][40]` truncated 10-register PUSH/POP lists (47 characters, losing
`pc`, so the live pass deleted an early-exit `MOV r0,#1` in `HAL_RCC_OscConfig`); the buffer is
now `op[4][96]`, but `cp_parse` only widens to 95 when `enable_opt_basekeep && g_bk_longlist`,
keeping switch-off and non-matching functions byte-identical (the latent miscompile is not fixed
globally and is recorded as such).
Measured over 95 TUs / Best 15 arm **6,937 → 6,847 (-90, -1.30%)**, bytes **276,870 → 275,590
(-1,280)**; Best 15 + fullir + mem2reg **6,603 → 6,491 (-112, -1.70%)**, bytes **266,933 →
265,241 (-1,692)**; 12-switch recommended pipeline **7,172 → 7,119 (-53)**; best stack 6,340 →
6,340 (0, byte-identical); changed units 11 on Best 15 / 12 on fullir+mem2reg / 10 on
recommended / 0 on stack, none grows; differential execution 2 firing fixtures 175→162, 187→166
+ 1 single-use byte-identical.  Gain 112 < 200 bar → **default off (`-fopt-basekeep` opt-in,
`ARKCC_FEATURE_OPT_BASEKEEP` croppable, refused by name as `C3900U` when compiled out)**,
`OFF IS OFF` byte-for-byte.  **armcc still not beaten**: best stack 6,340 / 5,625 = **1.127x**
(715 more), Best 15 + fullir + mem2reg + basekeep 1.154x, recommended pipeline 1.266x.  See
`docs/BASEKEEP.en.md`.

### S172: literal-pool same-value reload residency (`-fopt-poolreload`) — Best 15 arm net **-126 instructions (-1.82%)**, Best 15 + fullir + mem2reg arm -112, best stack -64; below the 200 bar, off by default (opt-in); armcc still not beaten

The same `.word` value in the literal pool is loaded once per access site inside a function, and
different sites often use different `.Llit_*` symbols.  `-fopt-poolreload` is a text-layer
whole-function pass (`lv_pass(..., keep_only == 4)`, wrapper `ark_poolreload_function` up to 16
rounds) running before keep/frame skipping: `LDR rD, .Llit_*` sites are grouped by the loaded
`.word` **value**, with reachable-block BFS, line-level legality scan and dominance iteration
(128 rounds); the LCA is the deepest block in the intersection of the sites' dominator sets and
the insertion line is the earliest legal site line in that block; `labpick` picks a new `.Llit`
whose label line is after the insertion point within the label budget; holder order
`pord={4,5,7,8,9,10,11,12,0,1,2,3}` with a strict `usedmask` excluding every explicitly or
implicitly used register in the body; an unsaved callee-saved holder needs `fbytes>0 &&
cur_extra<max_extra` (`max_extra=(fbytes-max_end)/4`), and `fbytes==0` needs
`((npr2+cur_extra)&1)==0`; the rewrite inserts one `LDR rH, <lab>` at the LCA, drops the site
loads and rewrites readers via `prwn/prwf/prwt/prwo`, closes the frame with
`newmask2=pushmask2|calmask` and `newfb2=fbytes-4*nnew>=max_end`, else `((npr2+nnew)*4)%8==0`,
shrinking `SUB/ADD sp` correspondingly; any `lv_same`+`keep_swap_reg`+`lv_rebuild` failure
declines the function.  Also fixes the `slab` label index `signed char`→`short` (660-label
overflow) and widens `LV_LAB_CAP=1024`/`cp_parse` 95 only under `g_bk_longlist` for matched
functions.
Measured over 95 TU: Best 15 arm **6,937 → 6,811 (-126, -1.82%)**, bytes **276,870 →
274,165**; Best 15+fullir+mem2reg **6,603 → 6,491 (-112, -1.70%)**, bytes **266,933 →
264,506**; 12-switch recommended pipeline **7,172 → 7,053 (-119)**; best stack **6,340 → 6,276
(-64)**, bytes **261,705 → 260,284**; changed units 11/12/12/2, growing units 0; differential
execution firing fixture 123→120 (same return value, 512-byte SRAM, sp) + one-use fixture
byte-identical.  Gain 126 < 200 bar → **default off (`-fopt-poolreload` opt-in,
`ARKCC_FEATURE_OPT_POOLRELOAD` croppable, refused by name as `C3900U` when compiled out)**,
`OFF IS OFF` byte-for-byte.  **armcc still not beaten**: best stack 6,276 / 5,625 = **1.116x**
(651 more), recommended pipeline 1.254x.  See `docs/POOLRELOAD.en.md`.

### S173: compare-chain constant-base subtraction (`-fopt-cmpbase`) — Best 15 arm net **-173 instructions (-2.49%)**, all four arms -173, best stack 6,167 (1.096x armcc); below the 200 bar, off by default (opt-in); armcc still not beaten

A compare chain `LDR rD, .Llit_v; CMP rX, rD; BEQ/BNE` reloads the same 32-bit constant into
the same temporary register at every site.  `-fopt-cmpbase` is a text-layer whole-function
pass (`lv_pass(..., keep_only == 5)`, wrapper `ark_cmpbase_function` up to 4 rounds, run before
`ark_poolreload_function`): it picks a callee-saved register that the function `PUSH` list
already saves but the body never references as holder (`{9,6,10,11,4,5,7,8} ∩ pushmask ∩
~usedmask`, at most 4), inserts `LDR rH, <lab>` after the prologue PUSH to keep base `B`
resident, merges address-adjacent `LDR/CMP/BEQ|BNE` sites with the same source, destination
and same truth target into segments (every site's `v−B` must be an 8-bit rotated immediate;
greedy base selection by uncovered `Σ(len−1)`, accepted only when `gain>=2`), rewrites the
first site of each segment `LDR` to `SUB rD, rX, rH`, drops later site loads, and turns every
site `CMP` into `CMP rD, #(v−B)`; only `BEQ`/`BNE` are rewritten (Z flag equivalence mod
2^32), and PUSH/POP, frame and `sp` are untouched.  Pool values are parsed from `.word
<number>` after `.Llit*` labels, references are counted with token boundaries, lines are
verified with `lv_same`, and any failure declines the whole function.
Measured over 95 TU: Best 15 **6,937 → 6,764 (-173, -2.49%)**, bytes **276,870 → 272,801**;
Best 15+fullir+mem2reg **6,603 → 6,430 (-173, -2.62%)**, bytes **266,933 → 262,864**;
12-switch recommended pipeline **7,172 → 6,999 (-173)**; best stack **6,340 → 6,167 (-173)**,
bytes **261,705 → 257,636**; all four arms change only `stm32f4xx_hal_dma_ex.c` (1/95), zero
growing units, the other 94 units byte-identical; rewrite shape invariants: pool LDR 291→58,
3-register SUB 0→60, immediate CMP 5→240, register CMP 260→25, with PUSH/POP/sp/labels/
branches/`.word` unchanged; differential execution firing fixture 94→91 (fullmem/stack 89→86,
same return value 20, 512-byte SRAM snapshot, sp) + two-site fixture byte-identical; combined
with `-fopt-poolreload` the unit drops another 4 (1,063→1,059).  Gain 173 < 200 bar →
**default off (`-fopt-cmpbase` opt-in, `ARKCC_FEATURE_OPT_CMPBASE` croppable, refused by name
as `C3900U` when compiled out)**, `OFF IS OFF` byte-for-byte.  **armcc still not beaten**:
best stack 6,167 / 5,625 = **1.096x** (542 more, +9.6%), Best 15 + fullir + mem2reg 1.143x,
recommended pipeline 1.244x.  See `docs/CMPBASE.en.md`.

### S174: structural-line pre-registration and ceiling measurement — last 64-bit stack-machine function + hot value-form load-CSE prototype; <=26 insns < 200 bar; not implemented, source reverted; armcc still not beaten

Premise corrected first: S155's 8 stack-machine functions were absorbed by S169 `-fopt-fullir` +
S170 `-fopt-mem2reg`; 95 TU `ARKCC_RMEMIT_STATS=1` census is **taken 211 / left 1**, only
`HAL_RCC_GetSysClockFreq` (`why=64-bit`, 79 insns); no `MOV r6, sp` frame remains; both
`HAL_DMA_IRQHandler` (240 vs armcc 171, +69) and `HAL_RCC_OscConfig` (414 vs 336, +78) are
`rmemit taken`. Frozen criteria unchanged: >200 corpus net to enter the pipeline, OFF IS OFF
byte-for-byte, no growing units, differential execution, croppable `C3900U`, honest reporting.
Option A (64-bit MUL/DIV value form, paired vregs + `__aeabi_lmul`/`__aeabi_uldivmod` ABI) affects
one function only, itemised ceiling <=23 (4 dead initial stores + 15 `sp` frame/slot ops + ~8
helper shuffles; conservative 15–23) < 200, and S152 mixed 64-bit made this function 84→109 →
**not implemented**. Option B prototype (temporary `rme_gvn`/`rme_gvn_loads`: `RM_MOVI` constants
compared by value, volatile reads do not kill non-volatile loads, post-GVN `rme_dce`, reusing
`-fopt-gvn`): best combo corpus **6,156 → 6,153 (-3)**, `HAL_DMA_IRQHandler` **240 → 237 (-3)**
(the 8 callback double loads fold but SSA destruction adds `MOV r12,r0`/`MOV r1,#17`, netting
out), `HAL_RCC_OscConfig` **414 → 421 (+7, worse)** (cross-block live ranges raise register
pressure); const-norm-only arm 6,175 (+19; `hal_exti` +15, `hal_rcc` +9, `hal_dma` +6). −3 < 200
with growing units → **not integrated, prototype fully reverted** (no new switch, `OFF IS OFF`
byte-for-byte; full corpus recheck 6,156 byte-identical to S173 baseline). Total structural-line
ceiling <=~26 (~5% of the gap): 6,156 → ~6,130 still 1.090x, **armcc still not beaten** (best
combo 6,156 / 5,625 = 1.094x, 531 more, +9.4%). See `docs/STRUCTLINE.en.md`.

### S175: value-form allocator, addressing modes and ABI materialisation — criteria frozen first, then ceilings; each channel < 200, optimistic union 303 still 228 short; not implemented, no source change; armcc still not beaten

On the S173 best combo baseline of 6,156, criteria were frozen first (>200 to enter the pipeline,
OFF IS OFF, no growth, differential execution, croppable `C3900U`, honest reporting) and each
channel re-measured.  Allocator: only **1 value** spills in the whole value form (1 function,
`HAL_RCC_OscConfig`; 0 at S156), and the remaining stack account `HAL_RCC_GetSysClockFreq` was
closed by S174; `PUSH/POP` is not spill (ark 120/191 vs arm 66/88; 15 `lr`-less leaf frames);
of 283 `MOV reg,reg`, the coalescable upper bound is **155** (dest r0–r3 70 / callee-saved 85;
by context 70/84/1) while armcc `mov_reg` differs by only +69 → **155 < 200, not implemented**.
Addressing modes: strict ceilings address fold **8** + in-block load CSE **11** + same-function
`.Llit` reloads **35** + shifted index **4** + single-use immediate fold **21** = **79**
(`MOV rD,rB→[rD]` 7 mostly entry arg copies, an ABI account) → **79 < 200, not implemented**.
ABI materialisation (184 common functions, ark 5,673 vs arm 5,026): reclaimable **63** (arm 29,
net +34: `arg_reg_src_dead` 32/22, `prologue_param_notlive` 12/5, `ret_mov_keepable` 13/0,
`ret_mov_dead` 3/2, `ret_str_sp` 2/0, `ret_spill_reload` 1/0); call-site marshalling suffix
**270 vs 157** (+113, 1.49 vs 1.03 insns/call, 4.4% vs 3.0% of text, bulk belongs to the S158
chain); epilogue-merge ceiling **87 (29 functions) vs 23 (21 functions)**, net +64 (largest
`HAL_RCC_OscConfig` 17, `HAL_DMAEx_MultiBufferStart_IT` 16) → largest arm 63+87 = **150 < 200**,
and S147 measured +3 for the same mechanism → **not implemented**.  Optimistic union
155+79+87 = **303** (no overlap deduction); 6,156−303 = **5,853**, still 228 more than armcc
5,625 (1.041×); historical realisation of the same mechanisms is far lower (coal2 47→−20,
immreuse 35→−17, keep −60, poolreload −64, gvn const-norm +19; S163 full IR rewrite ceiling
380–472 landed 6,465–6,557, still 1.149×–1.166×).  All three lines are closed, **no source
change** (temporary `nspill` probe reverted whole-file and rebuilt cleanly), full `make test`
not run (no source change).  **armcc still not beaten**: 6,156 / 5,625 = 1.094× (531 more,
+9.4%).  See `docs/ALLOCABI.en.md`.

### S176: whole materialisation/allocation model — criteria frozen first, then combined ceiling; union ≤305, gross 372, kitchen sink 440 all short of armcc (still 226/159/91 more); not started, no source change; armcc still not beaten

On the S173 best combo baseline 6,156, criteria were frozen first (to reach armcc the static ceiling
must prove >=531; plus OFF IS OFF, no growth, differential execution, croppable `C3900U`, honest
report).  Using CFG + backward liveness per instruction, the whole model (value-form IR +
global allocation/coalescing + value retention + addressing/immediate selection + ABI/epilogue +
cleanup) was summed after bucket de-duplication: dead pure writes **3** (`HAL_DMA_PollForTransfer`
`MOV r6,r11` x2, `HAL_DMAEx_MultiBufferStart_IT` `MOV r0,r5` x1); single-register empty `PUSH/POP`
**5 pairs / 10 insns** (all in `HAL_DMAEx_MultiBufferStart_IT`); coalescable `MOV reg,reg` **191** of
283 (strict local criterion; only 11 if requiring no same-register conflict), contexts entry 26 /
call arg 20 / return 15 / to callee-saved 74 / other 56; value retention gross **44** (`.Llit` reloads
35 + in-block loads 9; K=4/6/8 net 38/42/42, `newpush_cost=0`); addressing/immediate **40** (address
fold 8 + shifted index 4 + `MOV rD,rB→mem` 7 (5 overlap 191) + single-use `MOV#imm` 21); ABI
reclaimable 63 almost all inside 191, only 3 non-`MOV`; epilogue merge has 87 gross duplicated copies
but the shared tail needs a `B`, so net saving is only **21** (`HAL_RCC_OscConfig` 17,
`HAL_DMAEx_MultiBufferStart_IT` 3, `HAL_FLASHEx_Erase` 1) (S175's 87 is corrected to net 21).
Union (deduped) **300/302/305**: 6,156−305 = **5,851**, still **226** more (1.040×); gross channel
sum without dedup 191+63+44+40+3+10+21 = **372** → 5,784 still **159** more; kitchen sink also
counting all 87 `[sp]` accesses and 53 SP frame adjusts = **440** → 5,716 still **91** more (1.016×);
even treating the 116 uncounted `MOV#imm` as foldable only reaches 556 → 5,600, and that assumes
multi-use/memory-use immediates are free, which is illegal.  The first measurement script missed
`idx += 1` and was fixed (old 21 dead / 135 coalescable void).  **Cannot reach armcc → not started,
not implemented, no source change**; full `make test` not run (no source change).  armcc still not
beaten: 6,156 / 5,625 = 1.094× (531 more, +9.4%).  See `docs/WHOLEMODEL.en.md`.

### S177: full SSA/value-form rewrite (S8b) — criteria frozen first, then ceiling; strict union 398/402, widest gross 536 (still 1 above 5,619), not started, no source change; armcc still not beaten

On the S173 best combo baseline 6,156, carrying S8b's historical frozen criterion (reach 5,619 to
start = net saving 537) and S176's official bar (reaching 5,625 needs static ceiling >=531), the
same CFG + backward liveness per-instruction annotation dedups S176's whole model with new S8b
buckets: `CMP#0+BEQ/BNE->CBZ` 56 (68 raw; 3 high reg / 8 far / 1 backward / 17 flag-live excluded),
`B/Bcc` to next 4, in-block duplicate load CSE 12 (volatile/MMIO not distinguished), in-block
redundant `MOV#imm` 6, in-block pure ALU CSE 20, `AND/ORR/EOR/BIC+CMP#0->TST` 7 sites,
`STR->LDR` same-slot forwarding 7, multi-use `MOV#imm` all-folded 0, unreachable 0, raw single-use
`MOV#imm` 14 (10 overlap S176, only 4 new); new buckets overlap S176 core union by 22 and add 100
net -> strict union **398/402** -> 6,156-402 = **5,754** (still **129** above armcc 5,625; without
raw 398 -> 5,758, 133 above). Stack use: 87 `[sp]` accesses + 53 SP frame adjusts = 140 across 17
functions; 2 are mandatory AAPCS stack-argument loads (`HAL_DMAEx_MultiBufferStart` `[sp,#24]`,
`HAL_DMAEx_MultiBufferStart_IT` `[sp,#72]`) and cannot be removed. Counting at most 138 as free
gives gross **536** (532 without raw) -> 6,156-536 = **5,620**, still **1** above historical target
5,619; mistakenly counting the 2 mandatory loads gives 538 (illegal). Gross 536 charges no new
callee-saved save/spill cost and includes unclassified volatile load CSE, clearing the official
5,625 bar by only 5, so any loss drops below 531. **S8b stays closed -> not started, not
implemented, no `-fopt-ra-model`, no source change**; full `make test` not run (no source change).
armcc still not beaten: 6,156 / 5,625 = 1.094× (531 more, +9.4%). See `docs/S8BEVAL.en.md`.

### S178: source-level/IR-level expression evaluation model or codegen-model replacement — criteria frozen first, then net ceiling; extreme gross union 564 -> 5,592 only 33 fewer under zero-cost assumptions, liveness view 5,611 with 14 spare, same-block liveness 5,696 still 71 short; stays closed, no source change; armcc still not beaten

On the S173 best combo baseline 6,156, following the previous recommendation, this round pre-registers
the "source-level/IR-level expression evaluation model or codegen-model replacement" avenue and carries
the frozen criteria (reaching armcc 5,625 needs net saving >=531; historical 5,619 bar >=537; any single
channel <200 does not enter the recommended pipeline). The current IR is still stack-machine form (95 TU,
212 functions / 16,588 ops; `PUSH_INT` 4,946, `BINARY` 2,615, `LABEL` 1,719; value-form coverage 211/212,
only `HAL_RCC_GetSysClockFreq` rejected for 64-bit); per-class gaps vs armcc: `logic` +210, `immmov` +201,
`pushpop` +157, `load` +118, `immconst` +94, `movreg` +90. New S178 buckets deduped per instruction: IT
boolean materialisation folding **51** (14 sites, overlap S177 3, new 48), constant reuse text ceiling
**119** (26 functions / 59 values, new 103), free physical register backed **110** (new 96, 9 with no free
register; point liveness 109, same-block liveness only 17), `MOVW+MOVT->LDR` literal **15** (all in
`__arkcc_init_globals`, byte-neutral and needs 1020B reach), `SHIFT+AND->UBFX` **3**, in-block global
load/ALU CSE new 0. Union: S177 strict 381 + net new 162 = 543, plus epilogue scalar 21 = **564** ->
6,156-564 = **5,592** (only 33 instructions / 0.59% fewer than armcc, an illegal gross that ignores
cross-block liveness, register cost, literal bytes, and keeps S177's loose assumptions); with point
liveness 545 -> **5,611** (14 spare); same-block liveness 460 -> **5,696** (71 short); S177 strict + IT
only 450 -> 5,706 (81 short). Largest single bucket 119 < 200; gross clears 531 by only 33, so any real
cost drops below the bar. **S178 stays closed -> not started, not implemented, no new switch, no source
change**; full `make test` not run (no source change). armcc still not beaten: 6,156 / 5,625 = 1.094x
(531 more, +9.4%). See `docs/S178EVAL.en.md`.

### S179: byte-metric audit, `--size-weight` sweep and linked-image size — criteria frozen first, then measured; neither real code bytes (ARKOBJ2 `code_len`) nor instructions beat armcc; no weight 0..9 clears the 200 B bar, default stays 5; DMA `-c` exposes an unencodable CBZ defect; no source change

On the S173 best combo 6,156, measured per the pre-registration (`docs/S179SIZE.en.md`): across 95 TUs, no `--size-weight` and `--size-weight=5` `.s` files are byte-identical (and equal the S173 baseline); baseline instructions re-checked 6,156; `.s` text measures 257,427 B (historical 257,636 B differs by 209 B, reference column only, not used for decisions). Real code bytes use `-c` ARKOBJ2 `code_len`: `stm32f4xx_hal_dma.c` under `COMBO` succeeds with `-S` (923 insns) but fails `-c` (CBZ target is the next instruction, unencodable, plus a 4-byte size/emit disagreement 2234 vs 2230); dropping only `-fopt-brclean` bypasses it, so the primary metric covers only the other 94 TUs. armcc 95 ELF objects' `SHF_EXECINSTR` total 13,920 B (matches `docs/COMPARISON.md`); the same 94-TU subset is 12,202 B (DMA 1,718 B). arkc w=5 94-TU code bytes **15,976 B** vs armcc same 94 TU 12,202 B = **1.309x** (+3,774 B); even 94 TUs are still larger than armcc's full 95 TU 13,920 B (+2,056 B), and instructions 6,156 > 5,625 -> **neither bytes nor instructions beat armcc**. `--size-weight` 0..9 swept (94 TU): w0 5,199 insns / 15,880 code bytes (-96 B / -34 insns vs w5), w1 15,916 (-60), w2 15,936 (-40), w3 15,908 (-68), w4 15,900 (-76, no unit growth), w5 15,976, w6 15,992 (+16), w7 16,040 (+64), w8 16,048 (+72), w9 16,072 (+96); largest net saving is only **-96 B < 200 B**, and every weight except w4/w5 has a unit growing in bytes (w0/w1 `flash_ex` +4/+12 B, w2/w3 +8 B and +1 insn; w6–w9 `ll_utils`/`hal_cortex`/`flash_ex` grow) -> **no weight adopted, default stays 5, default value unchanged**. Link: the 95 `COMBO` objects are unavailable due to the DMA `-c` failure; 94 objects with `-link --vector-table --reloc-text` first report 16 global refs needing `--reloc-data`, then missing `__aeabi_lmul`/`__aeabi_uldivmod`; adding `aeabi.o` still misses `__aeabi_uldivmod`, adding `aeabi_divmod.o` links. Fallback largest closure (94 COMBO + DMA minus `-fopt-brclean` + `aeabi.o` + `aeabi_divmod.o`, `--reloc-data --reloc-text --vector-table`) = **29,780 B**; `--vector-table` on/off same size (no `Reset_Handler` in the corpus, table not triggered); `--split_sections` objects link to the same **29,780 B** (linker has no section-level dead-code elimination; per criteria not implemented, only reported). Read-only measurement, no source change, no full `make test`; newly found DMA `-c` defect left for a separate fix. armcc still not beaten.

### S180: fix the unencodable CBZ in `stm32f4xx_hal_dma.c` under COMBO `-c` and re-measure 95-TU code bytes — DMA compiles with `-c` under COMBO (2,230 B / 922 insns); 95-TU w5 code bytes 18,206 B vs armcc 13,920 B (1.3078x), insns 6,155 vs 5,625 (1.0942x), armcc still not beaten; no weight w0–w9 clears the 200 B bar, default stays 5; full linked image 29,680 B

Root cause: `-fopt-cbz` fuses `CMP #0 + BEQ/BNE` only with `ninstr >= 1`, but later text passes
(`-fopt-brclean` in the common case) can empty the region, aiming the CBZ at the next instruction
(Thumb T1 offset -2, unencodable); `-S` succeeds while `-c` fails. Fix: `ark_cbz_prune_function()`
in `src/backend/arm/backend_arm.c` (only `ARKCC_FEATURE_OPT_CBZ && enable_opt_cbz && !fn_user_asm`,
runs after `-fopt-keep`; same conservative scanner, deletes a CBZ/CBNZ whose target is the next
fall-through execution position, skips IT blocks, assembler rejection of hand-written CBZ
unchanged), and the big guard/`#endif` gains `ARKCC_FEATURE_OPT_CBZ`. `tests/run_cbz_tests.py`
adds the `cbzreg` fixture. DMA `-c` now succeeds (2,230 B / 922 insns, was 923; the 4-byte
size/emit gap disappeared with the errored CBZ skip and `.align` cascade; assembler unchanged).
16-way parallel re-measure of 95 TU x `--size-weight=0..9` (950 `-S`/`-c` runs, 0 errors, ~58 s):
w0 6,121/18,110, w1 6,133/18,146, w2 6,147/18,166, w3 6,139/18,138, w4 6,138/18,130 (no growth,
-76 B), w5 6,155/**18,206**, w6 6,158/18,222, w7 6,169/18,270, w8 6,177/18,278, w9 6,184/18,302;
largest net saving -96 B < 200 B and all but w4/w5 have a growing unit -> not adopted, default
stays 5. Versus armcc 95 objects' `SHF_EXECINSTR` 13,920 B: **18,206 / 13,920 = 1.3078x (+4,286 B)**
and instructions **6,155 / 5,625 = 1.0942x (+530)** — **armcc still not beaten in either metric**.
All 95 COMBO objects + `aeabi.o` + `aeabi_divmod.o` link (`--reloc-data --reloc-text`) to a
**29,680 B** image (S179 fallback metric 29,780 B), same with or without `--vector-table`.
Deleting 1 CBZ shifted the fixed pins/per-unit tables/SHA of 23 test scripts (no user WIP oracle
touched; `run_brclean_tests.py` mirrors the CBZ prune before comparing). See `docs/S180CBZ.en.md`.

### S181: TU-wide literal pool sharing (`-fopt-poolshare`) — 95-TU code bytes 18,206 -> 17,256 B (-950 B, -5.22%), instructions still 6,155, still 1.2397x armcc's 13,920 B (not beaten)

After a drop-one-flag measurement of 11 variants on the 95-TU corpus, S181 targeted duplicated
literal-pool words: 388 old pool words are only 190 `(value, marker kind, marker name)`
identities. Implemented as the TU-level text pass `ark_poolshare_text()` in
`src/backend/arm/backend_arm.c` (end of `codegen_arm()`, before `return buf.buf;`, only with
`enable_opt_poolshare`): recognizes `.align 4` + marker + `.Llit_*` + `.word` old pool blocks
and `LDR rX, .Llit_*` references, deduplicates by `(value, marker kind, marker name)`, redirects
reachable sites to the tail shared pool `.Llit_ps_<k>`, runs a 4090 B reachability fixed point
with a conservative bound (4 B/insn, n for `.align n`, 8 B for `LDR =sym`), keeps the whole old
block for out-of-reach sites; `.section`/`.data`/`.bss`/unknown directives abort and leave the
text untouched. Adds `ARKCC_FEATURE_OPT_POOLSHARE` (0 on STM32 or without litpool),
`-fopt-poolshare` / `-fno-opt-poolshare`, cropped-build `C3900U`, `test-poolshare`. Re-measured
95 TUs with 16 threads (COMBO): OFF 18,206 B / 6,155 insns / 257,397 text bytes, ON 17,256 B /
6,155 insns / 247,934 (-9,463); 17 units change text, 15 lose code bytes, 0 grow, 0 change
instruction count, function sets unchanged; `dma_ex` 3,156->2,964 (-192) is the largest.
`tests/run_poolshare_tests.py` passes all 21 checks (OFF IS OFF, pins, shape, fixture execution,
reach blocks kept, cropped build). Off by default (opt-in); 17,256 / 13,920 = **1.2397x**
(+3,336 B), instructions 6,155 / 5,625 = 1.0942x — **armcc still not beaten**. See
`docs/S181POOLSHARE.en.md`.

### S182: Narrow literal-pool loads (`-fopt-litnarrow`) — 95-TU code bytes 17,256 -> 16,672 B (-584 B, -3.38%), instructions still 6,155, still 1.1977x armcc's 13,920 B (not beaten)

S182 narrows `LDR r0-r7,<label>` literal loads to the 16-bit Thumb T1 form (`01001 Rt imm8`,
4-byte-aligned target, forward 0..1020 B from the aligned PC) inside the assembler
(`src/backend/arm/backend_arm.c` pass1/pass2 relaxation), sharing the iterative fixed-point
loop (up to 32 rounds) and `align_pcs` with `-fopt-branch`; it requires an `.align` between
the site and the target (the 2-byte shrink is absorbed by padding). It does not change `-S`
text, only object encoding widths. Adds `ARKCC_FEATURE_OPT_LITNARROW` (0 on STM32_MIN),
`-fopt-litnarrow` / `-fno-opt-litnarrow`, cropped-build `C3900U`, `test-litnarrow`.
Re-measured 95 TUs with 16 threads (COMBO + `-fopt-poolshare` baseline): OFF 6,155 insns /
17,256 B / 247,934 text bytes, `-fno-` byte-identical; ON 6,155 insns / 16,672 B / 247,934
(text byte-identical in all 95 TUs), **-584 B (-3.38%)**; 17 units lose code bytes
(`hal_cortex` -64, `rcc_ex` -64, `hal` -52, `flash` -52, `pwr` -48, `rcc` -44, `ll_utils`
-44, `dma_ex` -40, `exti` -40, `flash_ex` -40, `gpio` -36, `pwr_ex` -32, `system` -12,
`gpio.c`/`main.c`/`hal_msp.c`/`hal_dma` -4 each), the other 78 units are byte-identical in
code; 0 grow, 0 instruction change, function sets unchanged. Of 380 literal LDR sites in
the ON arm, 289 narrow (51 r0-r7 sites have targets >1020 B, 40 use r8+ and stay 32-bit);
`tests/run_litnarrow_tests.py` passes all 22 checks (including unicorn single-instruction
loads of all 289 sites, FIRE and reach fixtures matching in value/snapshot/sp, cropped
`C3900U`). Off by default (opt-in); 16,672 / 13,920 = **1.1977x** (+2,752 B), instructions
6,155 / 5,625 = 1.0942x — **armcc still not beaten**. See `docs/S182LITNARROW.en.md`.

### S183: Demote high-register temporaries to low registers (`-fopt-lowtmp`) — 95-TU code bytes 16,672 -> 16,544 B (-128 B, -0.77%), instructions still 6,155, still 1.1885x armcc's 13,920 B (not beaten)

S183 adds a `keep_only == 6` branch to `lv_pass` in `src/backend/arm/backend_arm.c`
(`ark_lowtmp_function`, up to 8 rounds to a fixed point), reusing the CFG, `use/def/in/out`,
`la[]`, `lv_repl_reg`, `lv_rebuild`, `lv_same` and `pp_splice`: only value chains inside one
basic block that start with a pure write of r12 and leave r12 dead at block end are renamed.
Lines reading r12 join the chain (`ORR r12,r12,#1` continues; `BLX r12` ends it; a non-reading
write of r12 or a call clobber ends it), a free r0-r3 is chosen (dead after the def and not
read or written in the chain range), and every instruction is round-trip checked with
`lv_same` before the whole chain is renamed so the assembler picks 16-bit encodings;
PUSH/POP, IT, cross-block values and indirect-call argument registers are skipped
conservatively. Adds `ARKCC_FEATURE_OPT_LOWTMP` (0 on STM32_MIN or !SSA_EMIT, in
`ARKCC_NEED_LV`), `-fopt-lowtmp` / `-fno-opt-lowtmp`, cropped-build `C3900U`, `test-lowtmp`;
off by default. Re-measured 95 TUs with 16 threads (COMBO + `-fopt-poolshare` +
`-fopt-litnarrow` baseline): OFF 6,155 insns / 16,672 B / 247,934 text bytes, `-fno-`
byte-identical; ON 6,155 insns / 16,544 B / 247,870 (-64 text), **-128 B (-0.77%)**; 12 units
lose code bytes (`stm32f4xx_hal.c` -48, `main.c` -16, `gpio.c`/`hal_rcc` -12 each,
`hal_gpio`/`ll_utils` -8 each, `hal_msp`/`hal_flash`/`hal_flash_ex`/`hal_pwr`/`hal_pwr_ex`/
`hal_rcc_ex` -4 each), `stm32f4xx_hal_dma.c` text only -2 (alignment absorbs it, code +0),
the other 82 units are byte-identical in text and code; 13 units change text, 64 lines
renamed, 63 instructions shrink 4->2 bytes, 0 grow, 0 instruction change, function sets
unchanged. `tests/run_lowtmp_tests.py` passes all 25 checks (OFF IS OFF, pins, shape, two
fixtures matching in value/512 B snapshot/sp, `BLX r12` kept conservatively, cropped
`C3900U`). At -128 B it misses the frozen 200 B bar, so per the S172 precedent it is
delivered as **opt-in, off by default** and does not enter the recommended set;
16,544 / 13,920 = **1.1885x** (+2,624 B), instructions 6,155 / 5,625 = 1.0942x —
**armcc still not beaten**. See `docs/S183LOWTMP.en.md`.

### S184: Boolean materialisation fused with its consumer branch (`-fopt-boolbr`) — 95-TU code bytes 16,544 -> 16,340 B (-204 B, -1.23%), instructions 6,155 -> 6,090 (-65), still 1.1739x armcc's 13,920 B (not beaten)

S184 adds a text-level pass `ark_boolbr_function` in `src/backend/arm/backend_arm.c` (in the
`codegen_arm` text-pass chain after `ark_lowtmp_function` and before `ark_cbz_prune_function`,
skipping user inline-assembly functions): a 0/1 boolean materialised by `ITE <C>` +
`MOV<C> rd,#1` / `MOV<!C> rd,#0` after a `CMP` is fused with its consumer branch
(`CMP rd,#0/#1 + BEQ/BNE` or `CBZ/CBNZ rd,label`) into `B<cond> label` on the original flags.
It requires an immediately preceding flag-writing instruction, at most 20 neutral lines in
between (no read/write of `rd`, no flag write or flag read, no branch or label), and `rd` dead on
both successors of the consumer branch (conservative text-level liveness: `BL`/`BLX` clobber
r0-r3 and end the path, r4+ continue; `ITE` + two `MOVcc` writing `rd` counts as an
unconditional write; condition-suffixed or unknown instructions mentioning `rd` decline). Adds
`ARKCC_FEATURE_OPT_BOOLBR` (0 on STM32_MIN or !SSA_EMIT), `-fopt-boolbr` / `-fno-opt-boolbr`,
cropped `C3900U`, `test-boolbr`; off by default. 16-thread 95-TU three arms (OFF = S183 ON:
6,155 / 16,544 B / 247,870 text): `-fno-` byte-identical; ON **6,090 insns / 16,340 B / 246,863
text (-204 B, -1.23%, -65 instructions)**; all 18 pre-registered sites fire (11 `CMP+BEQ/BNE` +
7 `CBZ/CBNZ`), 4 units lose code bytes (`hal_dma` -100, `hal_flash_ex` -12, `hal_gpio` -72,
`hal_pwr_ex` -20), the other 91 units are byte-identical in text and code, 0 growth, function
sets unchanged, 65 lines deleted. `tests/run_boolbr_tests.py` passes all 31 checks (OFF IS OFF,
pins, per-unit text shape, positive/CBZ/live-rd fixtures matching in value/512 B snapshot/sp,
cropped `C3900U`). At -204 B it clears the 200 B bar and per the pre-registration still ships
**opt-in, off by default**; 16,340 / 13,920 = **1.1739x** (+2,420 B), instructions
6,090 / 5,625 = 1.0827x — **armcc still not beaten**. See `docs/S184BOOLBR.en.md`.

### S185: 16-bit register forms and two-address logic rewrites (`-fopt-reg16`) — 95-TU code bytes 16,340 -> 16,044 B (-296 B, -1.81%), instructions 6,090 -> 6,095 (+5), still 1.1526x armcc's 13,920 B (not beaten)

S185 adds a text-level pass `ark_reg16_function` in `src/backend/arm/backend_arm.c` (in the
`codegen_arm` text-pass chain after `ark_lowtmp_function` and `ark_boolbr_function`, before
`ark_cbz_prune_function`, skipping user inline-assembly functions): the function text is split
into lines and rewritten in four stages A->B->C->D; each stage re-parses a label-aware
CFG/reaching-def/liveness model and rewrites only hit lines, copying untouched lines verbatim.
Rule A demotes an entire high-register (r8-r12) reaching-def web to an idle low register
(`L>=4` must be PUSHed and restored by every POP) without widening any instruction and with
dead flags after any widening flag-writing form; rule B rewrites `AND/ORR/BIC/EOR rD,rA,rX`
(low registers, `D!=A`, `A` dead afterwards and flags dead) to the two-address `OP rA,rX` and
renames `D`'s later uses along the CFG (propagation stops at dead/redefined points; `PUSH/POP`,
condition-suffixed instructions or reads/writes of `A` decline; `BL/BLX` handled as clobber);
rule C rewrites `ANDS rD,rA,#(1<<k)` + `BEQ/BNE` (`D` dead and flags dead after) to
`LSLS rD,rA,#(31-k)` and changes the branch to `BPL`/`BMI` (after the shift N is the original
bit k); rule D picks non-overlapping high-register local copy windows (>=2 sites, gain>0,
greedy) and inserts `MOV rL,rH` at the window start while rewriting sites. Implementation-time
corrections: the simulator became label-aware; B's web stops propagating at dead/redefined
points; C changes the branch to `BPL`/`BMI` (keeping Z as pre-registered was mathematically
wrong), and the assembler gained `BMI`/`BPL` encoding for it. Adds
`ARKCC_FEATURE_OPT_REG16` (0 on STM32_MIN or !SSA_EMIT), `-fopt-reg16` / `-fno-opt-reg16`,
cropped `C3900U`, `test-reg16`; off by default. 16-thread 95-TU three arms (OFF = S184 ON:
6,090 / 16,340 B / 246,863 text): `-fno-` byte-identical; ON **6,095 insns / 16,044 B / 246,533
text (-296 B, -1.81%, +5 instructions)**; sites B=62 / C=38 / D=5, renames=133; 12 units lose
code bytes (`hal_rcc` -68, `hal_exti` -44, `hal_gpio` -40, `hal_flash_ex` -32, `hal_dma` -28,
`system` -20, `hal_pwr` -16, `hal_cortex`/`ll_utils` -12 each, `hal`/`dma_ex`/`rcc_ex` -8 each),
the other 83 units are byte-identical in text and code, 0 growth, function sets unchanged.
`tests/run_reg16_tests.py` passes all 23 checks (OFF IS OFF, pins, per-unit shape,
positive/live negative fixtures matching in value/512 B snapshot/sp, cropped `C3900U`). At
-296 B it clears the 200 B bar and per the pre-registration still ships **opt-in, off by
default**; 16,044 / 13,920 = **1.1526x** (+2,124 B), instructions 6,095 / 5,625 = 1.0836x —
**armcc still not beaten**. See `docs/S185REG16.en.md`.

### S186: three-operand two-address extension and single-bit branch fusion (`-fopt-reg16b`) — 95-TU code bytes 16,044 -> 15,820 B (-224 B, -1.40%), instructions stay 6,095, still 1.1365x armcc's 13,920 B (not beaten)

S186 adds a text-level pass `ark_reg16b_function` in `src/backend/arm/backend_arm.c` (after
`ark_reg16_function`, before `ark_cbz_prune_function`, skipping user inline-assembly
functions): fixed order R2->R1, re-running label-aware CFG, register liveness and exact flag
liveness each stage. R2 folds a low-register three-operand
`AND/ORR/EOR/BIC/MUL/LSL/LSR/ASR rD,rA,rX` (`D!=A`, 4 B originally, flags dead, `D` dead and
`S` not live at the site) into the two-address `OP rS,X` (`S=A` for all eight; `S=B` only for
AND/ORR/EOR/MUL) and renames `D`'s subsequent use web along the CFG (exact BFS: rejects
IT/conditional, PUSH/POP mentions, `BL/BLX` rules, conditional `S` writes, both CFG
successors, stops at pure `D` defs); R1 rewrites adjacent same-block
`AND rD,rA,#(1<<k)` + `CBZ/CBNZ rD,L` (no label between) into `LSL rD,rA,#(31-k)` +
`BPL/BMI L` (label only), saving 2 B per site. Implementation-time fixes: the R1 branch now
emits only the label operand (avoiding the mis-encoded `BPL r0`; after the fix 15,876 ->
15,820 B); the 14 B gap between the -238 B simulation and the measurement comes from 3
label-separated R1 sites the simulator over-counted (6 B) and 2 B of `.align 4` literal-pool
padding in each of 4 units (8 B); the implementation follows the pre-registration. Adds
`ARKCC_FEATURE_OPT_REG16B` (0 on STM32_MIN/!SSA_EMIT), `-fopt-reg16b`/`-fno-opt-reg16b`,
cropped `C3900U`, `test-reg16b`; off by default. 16-thread 95-TU three arms (OFF = S185 ON:
6,095 / 16,044 B / 246,533 text): `-fno-` byte-identical; ON **6,095 insns / 15,820 B /
245,993 text (-224 B, -1.40%)**, R2=85 / R1=31 sites, renames=85; 11 units lose code bytes
(`hal_dma` -60, `hal_cortex`/`hal_gpio` -32 each, `hal_rcc` -28, `hal_exti` -24, `hal_flash`
-16, `system`/`hal_rcc_ex`/`ll_utils` -8 each, `hal_flash_ex`/`hal_pwr` -4 each), the other
84 units byte-identical, 0 growth, instruction and function sets unchanged.
`tests/run_reg16b_tests.py` passes all 23 checks (OFF IS OFF, pins, per-line shape,
positive/negative fixtures matching, cropped `C3900U`). At -224 B it clears the 200 B bar
(24 B spare) and per the pre-registration still ships **opt-in, off by default**;
15,820 / 13,920 = **1.1365x** (+1,900 B) - **armcc still not beaten**. See
`docs/S186REG16B.en.md`.

### S187: wide compare-immediate hoisting and compare-chain offset normalisation (`-fopt-cmphoist`) — 95-TU code bytes 15,820 -> 15,588 B (-232 B, -1.47%), instructions 6,095 -> 6,097, still 1.1198x armcc's 13,920 B (not beaten)

S187 adds a text-level pass `ark_cmphoist_function` in `src/backend/arm/backend_arm.c`
(after `ark_reg16b_function`, before `ark_cbz_prune_function`, skipping user inline-assembly
functions): fixed order N->H. N rewrites a low-register equality compare chain (adjacent
`CMP rD,#k` + `BEQ/BNE`, crossed `.L` labels unreferenced, chain length >=2, `1<=k1<=255`,
`k_i>=k1`, `rD` dead at branch targets and chain-end fall-through) to `SUBS rD,rD,#k1` at
the head and shifts later constants by `k_i-k1` (same 2 B width, same flags); H counts
4 B `CMP rD,#k` in frame-shaped functions (single `PUSH {...,lr}` first instruction, all
returns `POP {...,pc}`, no `IT*`/`BX`/pc writes), greedily hoists constants with benefit
`2c-4>0` (descending benefit) into idle callee-saved registers (`r4..r11`, PUSH/POP width
must not grow), rewrites sites to `CMP rD,rX`, inserts `MOVW rX,#k` after the frame `PUSH`
and adds the register to the frame PUSH and all `POP-pc`s. Deviations recorded as-is:
measured -232 B saves 4 B more than the -228 B simulation; 3 units change text
(`system_stm32f4xx.c` 1 chain, `stm32f4xx_hal_dma.c` 3 chains, N shifts only, width and
code unchanged); the 2 `LDR` pool relabels `.Llit_ps_1/2 -> .Llit_3_0_0/1` in `dma_ex` come
from poolshare's conservative layout decision (equal literal values). Adds
`ARKCC_FEATURE_OPT_CMPHOIST` (0 on STM32_MIN/!SSA_EMIT), `-fopt-cmphoist`/`-fno-opt-cmphoist`,
cropped `C3900U`, `test-cmphoist`; off by default. 16-thread 95-TU three arms (OFF = S186
ON: 6,095 / 15,820 B / 245,993 text): `-fno-` byte-identical; ON **6,097 insns / 15,588 B /
245,925 text (-232 B, -1.47%)**, N 23 heads / 30 shifts, H `r10` 59 / `r11` 57, `MOVW` 2 /
`PUSH` 1 / `POP` 4, `dma_ex` 2,916 -> 2,684 B (instructions 1,059 -> 1,061), the other 92
units byte-identical in text and code (2 more text-only), 0 growth, function and label
sets unchanged. `tests/run_cmphoist_tests.py` passes all 25 checks (OFF IS OFF, pins,
per-line shape, positive/negative fixtures matching, cropped `C3900U`). At -232 B it clears
the 200 B bar (32 B spare) and per the pre-registration still ships **opt-in, off by
default**; 15,588 / 13,920 = **1.1198x** (+1,668 B) - **armcc still not beaten**. See
`docs/S187CMPHOIST.en.md`.

### S188: epilogue merge, tail-call folding, zero-compare folding and self-copy deletion (`-fopt-epimerge`) — 95-TU code bytes 15,588 -> 15,280 B (-308 B, -1.98%), instructions 6,097 -> 6,037, still 1.0977x armcc's 13,920 B (not beaten)

S188 adds a text-level pass `ark_epimerge_function` in `src/backend/arm/backend_arm.c`
(after `ark_cmphoist_function`, before `ark_cbz_prune_function`, skipping user
inline-assembly functions), fixed order E -> T -> R -> S: E merges >=2 `POP {...,pc}`
return sites with identical register lists and tail shape in one function (sites with
tail width >= 4 B) into a shared epilogue `.Lepi_<fn>:` + `B .Lepi_<fn>` at the last
return site (46 sites rewritten; `.Lepi_` labels inserted in 12 functions); T folds a
single-`BL` wrapper `PUSH {...,lr}; [pure r0..r3 setup]; BL t; POP {...,pc}` by dropping
PUSH/POP and turning `BL` into `B` (8 wrappers; wrapper symbol and target function both
kept, function set unchanged); R rewrites 4 B wide `SUB/ADD rD,rA,rB; CMP rD,#0; BEQ/BNE`
into `SUBS/ADDS ...; BEQ/BNE` (2 B CMP removed; both successors after the branch must hit
`CMP/CMN/TST/TEQ/ADDS/SUBS` or a return before any flag read; 19 sites); S deletes
`MOV rD,rD` (4 sites). Deviations recorded as-is: R hits 19 sites (simulation 39); the
other 20 low-register `SUB r7,r4,r6` in u21 `HAL_DMAEx_MultiBufferStart_IT` are encoded by
the assembler as 16-bit `SUBS` (`rg_width==2`) and rejected by the frozen criterion
"`rg_width` must be 4", which was not relaxed; measured -308 B saves 36 B more than the
-272 B simulation and 6,037 instructions is 20 more than the simulated 6,017 (20 fewer
sites = +20 insns/+40 B, offset by later text-pass re-optimisation, `.Lcf` renumbering and
`.Llit` reordering/pool sharing making text and bytes smaller); E/T/S counts match the
simulation; text grows in a few units (`exti` +68, `pwr_ex` +83, etc. because `B .Lepi_<fn>`
plus the label line is longer) while code never grows; among negative cases, E 2 B tail
sites (`w2dr`), R low-register 16-bit SUB + `BGE` (`nlt`) and T two calls/store/labels
(`wrap2`/`wrap_save`/`wrap_lab`) are covered by fixtures, while E different register
lists/mixed tail/`BX`/`IT` and R flags read before the writer did not arise naturally; the
implementation still checks all frozen conditions, recorded honestly. Adds
`ARKCC_FEATURE_OPT_EPIMERGE` (0 on STM32_MIN/!SSA_EMIT), `-fopt-epimerge`/
`-fno-opt-epimerge`, cropped `C3900U`, `test-epimerge`; off by default. 16-thread 95-TU
three arms (OFF = S187 ON: 6,097 / 15,588 B / 245,925 text): `-fno-` byte-identical; ON
**6,037 insns / 15,280 B / 244,119 text (-308 B, -1.98%)**, 11 units lose code bytes
(`dma_ex` 2,684 -> 2,560, `rcc` 2,244 -> 2,156, `cortex` 952 -> 912, `dma` 2,036 -> 2,024,
`rcc_ex` 1,056 -> 1,044, `pwr_ex` 372 -> 364, `ll_utils` 932 -> 924, `it` 24 -> 20, `exti`
592 -> 588, `flash` 948 -> 944, `flash_ex` 1,100 -> 1,096), the other 84 units byte-identical
in text and code, 0 growth, function set unchanged, only 12 `.Lepi_` labels added; shapes
E_plain 25 / E_add 21 / T 8 / R 19 / S 4 / lepi 12 / OTHER 0. `tests/run_epimerge_tests.py`
passes all 33 checks (OFF IS OFF, pins, per-function-block shape census, E/R/S/T positive and
negative fixture semantics, cropped `C3900U`). At -308 B it clears the 200 B bar (108 B
spare) and per the pre-registration still ships **opt-in, off by default**; 15,280 / 13,920 =
**1.0977x** (+1,360 B) - **armcc still not beaten**. See `docs/S188EPIMERGE.en.md`. Future
byte channels (not implemented): deleting `CMP` on low-register `SUB/ADD` sites already
assembled as 16-bit `SUBS` (20 sites in u21), redundant `LDRB+UXTB`-style extensions (~31
sites), the assembler gap for `MOV.W` modified immediates, wide-B relaxation in E, and T
multi-call/saved-register shapes; also `-fopt-reg16` is suspected of miscompiling some R
fixture shapes as pre-existing debt to re-verify later.

### S189: late folding - load zero-extension merge, dead MOV/copy propagation, zero-index simplification, constant folding, dual-path-safe CBZ rescan and empty-B deletion (`-fopt-latefold`) - 95-TU code bytes 15,280 -> 15,148 B (-132 B, -0.86%), instructions 6,037 -> 5,974, still 1.0882x armcc's 13,920 B (not beaten; below the 200 B bar)

S189 adds a text-level pass `ark_latefold_function` in `src/backend/arm/backend_arm.c`
(after `ark_epimerge_function`, before `ark_cbz_prune_function`, user inline-asm functions
skipped), fixed order LF-A -> LF-H: A merges `LDRB/LDRH + UXTB/UXTH` (30 sites); B
deletes dead `MOV rD,rS` (0); C dead-MOV copy propagation (0); D `ADD rD,sp,#0` ->
`MOV rD,sp` (2); E1/E2 zero-index access simplification (2 each); F constant folding of
`MOV/MOVW #imm` into `CMP/ADD/SUB/AND/ORR/BIC/EOR` (8); G rescans `CMP rX,#0; BEQ/BNE`
-> `CBZ/CBNZ` on the final text requiring flags overwritten by a full writer before any
flag read on both successor paths (BFS <=256 steps, region <=64 B; 21 sites); H deletes
an empty `B` directly before its label (0). Deviations recorded: `lf_prepare` recomputes
liveness over the CFG after `rg_analyse` (terminal blocks live by
`ark_ret_mask(f->ret_type)`; tail-call `B` to a non-local label and non-`lr` `BX` mark
`0xF` r0..r3 live) so returns/tail-call arguments are never deleted; `lf_bracket_regs`
adds shifted index registers of `[rB,rX,LSL #k]` to the read set (local to latefold,
shared OFF unchanged); `lf_imm_ok_add` is tightened to `v <= 4095` (the assembler only
accepts ADDW/SUBW 0..4095; `ADD r5,r4,#65536` in `rcc` failed assembly during
implementation; stricter than frozen, corpus F3 0 hits); LF-D uses the hard `2<4` width
check (equivalent); LF-G dual-path BFS budget 256, region <=64 B; `.Lcf_<from>_<n>`
numbers shift with smaller preceding functions. Adds `ARKCC_FEATURE_OPT_LATEFOLD`
(trimmed 0 for STM32_MIN/!SSA_EMIT), `-fopt-latefold`/`-fno-opt-latefold`, trimmed
`C3900U`, `test-latefold`; default off. 16-thread 95-TU three arms (OFF arm = S188 ON:
6,037 / 15,280 B / 244,119 text): `-fno-` byte-identical; ON **5,974 insns / 15,148 B /
243,181 text (-132 B, -0.86%)**, 7 units drop code bytes (`dma_ex` 2,560 -> 2,500,
`cortex` 912 -> 888, `flash_ex` 1,096 -> 1,072, `dma` 2,024 -> 2,016, `rcc` 2,156 ->
2,148, `rcc_ex` 1,044 -> 1,040, `ll_utils` 924 -> 920), 11 units change text, the other
84 units byte-identical in text and code, 0 growth, function/label sets unchanged; shape
A 30 / D 2 / E1 2 / E2 2 / F 8 / G 21 / B 0 / C 0 / H 0 / OTHER 0 (simulation
differences: B 36, C 8, H 3 got 0 actual hits, per-site reason not investigated; F 8 is
one more than simulated 7; G 21 is two fewer than simulated 23).
`tests/run_latefold_tests.py` all pass (3 explicit skips: LF-B positive, LF-E2 positive,
LF-G direct-flag-read negative are not naturally triggerable from C; 13 executable
fixtures semantically identical, trimmed `C3900U`). **-132 B misses the frozen 200 B bar
(68 B short)**, so per pre-registration it stays **opt-in, off by default, not in the
recommended list**, without relaxing correctness to chase the bar; 15,148 / 13,920 =
**1.0882x** (+1,228 B) - **armcc still not beaten**. See `docs/S189LATEFOLD.en.md`.
Future byte channels (not implemented): chase each remaining LF-B/LF-C/LF-H candidate
(0 corpus hits in this pipeline, per-site reason not investigated); allow modified
immediates for F3 ADD/SUB (needs assembler support first); relax the LF-G 64 B region
bound and add a negative fixture where the target path directly reads flags; H empty-B
shapes before label normalisation.

### S190: width folding - UBFX/BIC/two-address S-forms/dual-branch inversion/dead stack reads/late MOVW+CBZ/implicit-S/empty branch (`-fopt-widthfold`) - 95-TU code bytes 15,148 -> 14,996 B (-152 B, -1.00%), instructions 5,974 -> 5,908, still 1.0773x armcc's 13,920 B (not beaten; below the 200 B bar)

S190 adds a text-level pass `ark_widthfold_function` in `src/backend/arm/backend_arm.c`
(after `ark_latefold_function`, before `ark_cbz_prune_function`, user inline-asm functions
skipped), fixed order W-A1 -> W-M: A1 `AND #mask; LSR` -> `UBFX` (15 sites); A2
`MOVW #mask; AND; LSR` (2- and 3-operand AND) -> `UBFX` (7); B `MVN; AND` -> `BIC` (7);
C three-operand logic with dead destination -> two-address S form (ORRS/ANDS/BICS/EORS,
6); D `AND+CMP+Bcc` -> `ANDS` (0); E `Bcc .Lx; B .Ly; .Lx:` -> `Bcc_inv .Ly` (10); F
delete dead stack read `LDR rD,[sp,#k]` (15); G late CBZ rescan (0); H `MOVW` -> `MOV`
(0); I delete `CMP rD,#0` after an implicit flag-setting instruction (4); K two-address
`MUL rD,rA,rB` when the destination is not a source (1); L delete an empty conditional
branch (1); M delete dead-result TST/TEQ (0). Deviations recorded: **W-I whitelist
correction** - the pre-registration section 1 whitelist originally included
MOV/UXTB/UXTH/SXTB/SXTH, which deleted the `CMP` in
`MOV r7, r0; CMP r7, #0; BNE` in `stm32f4xx_hal_flash_ex.c`; 16-bit Thumb `MOV rD,rM`
(0x46xx) and T1 extends do not write flags, so the whitelist is now
ADD/SUB/LSL/LSR/ASR/AND/ORR/BIC/EOR/MUL/MVN with an all-low-register guard: `flash_ex`
is byte-identical again and `dma_ex` keeps its 4 valid SUB sites. **W-C**:
`ORRS/BICS/EORS` are ungated from the assembler's `--asm-extra` and their three
rejection assertions removed from `tests/asm_cases/run_asm_cmp.py` (`SWITCH_CASES` has
10 entries; the compiler must assemble its own output, same precedent as
ANDS/UBFX/CBZ). **Gate-environment fix**: GNU binutils 2.47 encodes `ldmfd/stmfd sp!`
as 16-bit pop/push while arkc's assembler only emitted 32-bit `ldmia.w/stmdb.w`; the
assembler's `pass1_a`/`pass2_a` now emit PUSH for `stmdb sp!,{r0-r7[,lr]}` and POP for
`ldmia sp!,{r0-r7[,pc]}` (assembler encoding only, compiler codegen unchanged). A2
supports both corpus AND shapes (3-operand `AND rD,rA,rM` and 2-operand `AND rD,rM`).
`.Lcf_<from>_<n>` numbers shift with smaller preceding functions; tests normalise and
check the sets. Adds `ARKCC_FEATURE_OPT_WIDTHFOLD` (trimmed 0),
`-fopt-widthfold`/`-fno-opt-widthfold`, trimmed `C3900U`, `test-widthfold`; default off.

95-TU three arms (OFF = S189 ON: 5,974 / 15,148 B / 243,181 text): `-fno-`
byte-identical; ON **5,908 insns / 14,996 B / 241,805 text (-152 B, -1.00%)**, 10 units
drop code bytes (`dma_ex` 2,500 -> 2,492, `cortex` 888 -> 884, `flash` 944 -> 936,
`dma` 2,016 -> 2,004, `rcc` 2,148 -> 2,112, `rcc_ex` 1,040 -> 1,028, `ll_utils`
920 -> 908, `hal` 580 -> 576, `system` 284 -> 252, `gpio` 1,060 -> 1,036), 11 units
change text (`exti` text-only 8,709 -> 8,694), the other 84 units unchanged, 0 growth,
function/label sets unchanged; shapes A1 15 / A2 7 / B 7 / C 6 / D 0 / E 10 / F 15 /
G 0 / H 0 / I 4 / K 1 / L 1 / M 0 / OTHER 0 (the pre-implementation simulation was
-184 B, 32 B more: F 17->15, G 9->0, H 9->0, I 1->4, plus about -2 B alignment/pool).
`tests/run_widthfold_tests.py` **34 passed + 6 explicit skips** (WF-B/C, WF-F, WF-K,
WF-L, WF-D/G/H/M are not naturally triggerable from C / 0 corpus hits, recorded
honestly); `tests/asm_cases/run_asm_cmp.py` `identical=12 differ=0`. **-152 B misses the
frozen 200 B bar (48 B short)**, so per pre-registration it stays **opt-in, off by
default, not in the recommended list**; 14,996 / 13,920 = **1.0773x** (+1,076 B) -
**armcc still not beaten**. See `docs/S190WIDTHFOLD.en.md`. Future byte channels (not
implemented): chase the 0-hit D/G/H/M sites and add natural-C fixtures; widen F's
stack-read shapes and E's cross-block shapes; add natural-C positives for WF-B/C/F/K/L;
keep looking for text-level channels that stack and are not defeated by the 48 B gap.

### S191: byte folding - ITE boolean-assignment folding / AND #255 -> UXTB / dead MUL / MOV copy elimination / logic S-form rename (`-fopt-bytefold`) - 95-TU code bytes 14,996 -> 14,900 B (-96 B, -0.64%), instructions 5,908 -> 5,878, still 1.0704x armcc's 13,920 B (not beaten; misses the 200 B bar)

S191 adds a text-level pass `ark_bytefold_function` in `src/backend/arm/backend_arm.c`
(after `ark_widthfold_function` and before `ark_cbz_prune_function`, user inline asm
skipped), fixed order B1->B5: B1 folds `ITE <C>` boolean assignments (`ITE EQ/NE;
MOV<C> rD,#1; MOV<!C> rD,#0` + optional `CMP rD,#1` + `BEQ/BNE`, or `CBZ/CBNZ rD,L`)
into a direct `Bcc` on the original flags, with rD in r0..r12 and CBZ only r0..r7
(6 sites, all in `stm32f4xx_ll_utils.c`); B2 `AND rD,rS,#255` -> `UXTB rD,rS` (flags
dead; 3 sites: `cortex` `__NVIC_SetPriority` x2, `dma` `DMA_CalcBaseAndBitshift` x1);
B3 deletes the dead 4 B `MUL rD,rA,rB` (rD dead; 1 site `system`
`SystemCoreClockUpdate`'s `MUL r6,r2,r3`); B4 `MOV rD,rS` copy elimination plus CFG
web rename (`bf_rename_ok` guard; 7 sites: `cortex` 2, `rcc` 4, `dma_ex` 1); B5 turns
a three-operand logic instruction into its two-address S-form and renames (1 site
`ll_utils` `LL_RCC_PLL_ConfigDomain_SYS` `ORR r0,r6,r5; STR r0,[r4]` -> `ORRS r6,r5;
STR r6,[r4]`). Implementation deviations recorded honestly: **the first
implementation had a soundness bug, now fixed** - the initial B4/B5 copied
`rg16b_rename_ok` without merge-point and exit checks, measured -148 B but wrongly
deleted a `MOV r0,r1; BX lr` return copy and rewrote a merge-point web; `bf_rename_ok`
now checks the `npred` in-degree and `bi0` (rejecting multi-predecessor merge blocks)
plus the terminal `POP {..,pc}`/`BX` `Dlive` check, while `rg16b_rename_ok` is
untouched; after the fix -96 B, all fixture return values and SRAM snapshots match.
Actual B4 sites differ from the pre-implementation simulation: the simulated `dma`
2 sites and `gpio` 3 sites of B4 and `dma` 1 site of B5 are conservatively rejected
because `rD` is live at a merge point / at exit; the real hits fall on `cortex` 2
sites and `rcc` 4 sites (rule pins B1=6/B2=3/B3=1/B4=7/B5=1 unchanged); `gpio` code
and text are both unchanged. B4 renaming leaves 5 residual 2 B self-copies (`cortex` 1
`MOV r0,r0`; `rcc` 4: `MOV r0,r0` x2 / `MOV r1,r1` x2), legal and non-growing; not
deleted under the frozen whitelist, recorded as a follow-up candidate. New
`ARKCC_FEATURE_OPT_BYTEFOLD` (STM32_MIN/!SSA_EMIT cropped 0),
`-fopt-bytefold`/`-fno-opt-bytefold`, cropped `C3900U`, `test-bytefold`; default off.

95 TU three arms (OFF arm = S190 ON: 5,908 / 14,996 B / 241,805 text): `-fno-` is
byte-identical to OFF (OFF IS OFF); ON **5,878 / 14,900 B / 241,325 text (-96 B,
-0.64%)**, 5 units drop in code (`ll_utils` 908->836, `cortex` 884->876, `rcc`
2,112->2,104, `dma` 2,004->2,000, `system` 252->248), 6 units change in text (also
`dma_ex` text-only 47,340->47,325, inside an aligned function so code is unchanged),
the other 89 units are byte-identical in text and code, 0 growth, function and label
sets unchanged; shapes B1 6 / B2 3 / B3 1 / B4 7 / B5 1 / OTHER 0 (8 B short of the
pre-implementation simulation's -104 B, reason above). `tests/run_bytefold_tests.py`
all pass + 4 explicit skips (BF-B3 and BF-B5 not naturally triggerable, BF-B2
flags-live and BF-B4 merge-point not naturally triggerable, recorded honestly);
`tests/asm_cases/run_asm_cmp.py` `identical=12 differ=0`; full `make test`
`MAKE_EXIT=0` (the only FAIL line is the pre-existing `selftest`, not introduced
here). **Build environment note**: `arkcc.exe` must be built with the UCRT gcc
(`ucrt64/bin` ahead of `usr/bin` in PATH); an MSYS-runtime gcc build links
`msys-2.0.dll` and turns argv paths into UTF-8, which makes the pre-existing
gvn/boolfold/chainfold/brclean/bittest/regbirth text pins falsely fail (instruction
counts unchanged, text differs by 2 chars or 6 bytes per TU); not introduced here and
the existing test pins were not touched. **-96 B misses the frozen 200 B bar (104 B
short)**, so per pre-registration it stays **opt-in, off by default, not in the
recommended list**; 14,900 / 13,920 = **1.0704x** (+980 B) - **armcc still not
beaten**. See `docs/S191BYTEFOLD.en.md`. Future byte channels (not implemented):
delete the 5 residual self-copies (`MOV rX,rX`); chase the conservatively rejected
`dma`/`gpio` B4/B5 sites for a more precise CFG/liveness model; add natural-C
fixtures for BF-B2/B3/B4/B5.

### S192: slim folding - self-copy deletion / CMP #0 -> CBZ-CBNZ / zero literal-pool word elimination / whole-function high-register rename / PUSH-POP trimming / dead stack-frame deletion (`-fopt-slimfold`) - 95-TU code bytes 14,900 -> 14,732 B (-168 B, -1.13%), instructions 5,878 -> 5,861, still 1.0583x armcc's 13,920 B (not beaten; misses the 200 B bar)

S192 adds a text-level pass `ark_slimfold_function` in `src/backend/arm/backend_arm.c`
(after `ark_bytefold_function` and before `ark_cbz_prune_function`, user inline asm
skipped), fixed order R1->R6: R1 deletes `MOV rX,rX` (unconditional, no S, r0..r12;
5 sites, cleaning up S191's residual self-copies); R2 folds adjacent
`CMP rX,#0; BEQ/BNE .L` into `CBZ/CBNZ` (rX r0..r7, both paths flags dead, real
forward offset 0..62 B, not in IT; 2 sites, both in `rcc` `HAL_RCC_OscConfig`); R3
zero literal-pool word elimination (checks the previous `.arkdata*` symbol
placeholder marker and refuses it; 0 corpus hits); R4 whole-function high register
H -> unreferenced low register L (H in PUSH/POP, L in r2..r7, H not live at any
BL/BLX when L is r2/r3; 6 functions: `flash` r8->r7, `gpio` r8->r5, `pwr_ex`
r8->r3, `rcc` r9->r3, `ll_utils` r8->r4 and r8->r6); R5 replaces unused high
registers in a matched PUSH/POP pair with low placeholders (only when width drops
4->2 B; 11 functions); R6 deletes a dead unique `SUB sp,#N`/`ADD sp,#N` frame
(N%8==0) or pads `N/4` r4..r7 placeholders and deletes (N%8==4; 5 functions).
Deviations from the pre-registration simulation (-216 B) recorded honestly: R3's
simulated 9 words / 16 refs / -36 B were all `.arkdatasymw` symbol address
placeholders and are refused; `dma` `HAL_DMA_IRQHandler` R4 is rejected by the
save-live check because r8 is live across BLX; the two `dma` R2 sites are
conservatively rejected because the path contains BLX; R5 actually fires 11
functions (`ll_utils` `UTILS_EnablePLLAndSwitchSystem` keeps an unused high
register after R4 and is then hit by R5, an R4+R5 combination). New
`ARKCC_FEATURE_OPT_SLIMFOLD` (STM32_MIN/!SSA_EMIT cropped 0), `-fopt-slimfold`/
`-fno-opt-slimfold`, cropped `C3900U`, `test-slimfold`; default off.

95 TU three arms (OFF arm = S191 ON: 5,878 / 14,900 B / 241,325 text): `-fno-` is
byte-identical to OFF; ON **5,861 / 14,732 B / 241,058 text (-168 B, -1.13%)**,
instructions -17 (R1 5 + R2 2 + R6 10; R4/R5 do not change instruction count), 10
units drop in code (`gpio` 1,036->980, `ll_utils` 836->804, `cortex` 876->860,
`rcc` 2,104->2,088, `flash` 936->924, `exti` 588->580, `flash_ex` 1,072->1,064,
`pwr_ex` 364->356, `system` 248->240, `dma_ex` 2,492->2,488), 10 units change in
text, the other 85 units are byte-identical, 0 growth, function and label sets
unchanged; shapes R1 5 / R2 2 / R3 0 / R4 6 / R5 11 / R6 5 / OTHER 0.
`tests/run_slimfold_tests.py` all pass + 5 explicit skips (R3 positive, R1 MOVS
negative, R2 flags-live/CMP#1/high-reg negatives, R4 caller-saved-only BL-live
negative, R5 unmatched PUSH/POP negative; recorded honestly, not faked); no
assembler change, `run_asm_cmp.py` identical=12 differ=0; full `make test`
`MAKE_EXIT=0` (the one pre-existing `selftest` FAIL line is not introduced here).
**-168 B misses the frozen 200 B bar (32 B short)**, so per pre-registration it
stays **opt-in, off by default, not in the recommended list**; 14,732 / 13,920 =
**1.0583x** (+812 B) - **armcc still not beaten**. See `docs/S192SLIMFOLD.en.md`.
Future byte channels (not implemented): a more precise symbol-pool/path/liveness
model for the refused R3/R4/R2 sites; natural-C negative fixtures for the
unreachable negatives; evaluate remaining high-register / verbose text forms.

### S193: deep folding - high-register web downgrade / PUSH-POP trimming / strict two-address S form / small MOVW constants and ADD address folding / cross-function local constant pool (`-fopt-deepfold`) - 95-TU code bytes 14,732 -> 14,512 B (-220 B, -1.49%), instructions 5,861 -> 5,856, still 1.0425x armcc's 13,920 B (not beaten; clears the 200 B bar by 20 B)

S193 adds a whole-TU text pass `ark_deepfold_text` in
`src/backend/arm/backend_arm.c` (at the end of the `codegen_arm` text chain after
`ark_slimfold_pool_text`, under `enable_opt_deepfold && buf.len > 0`), running
four stages in fixed order: `df_stage_h` (H1 high-register reaching-def web
downgrade + H2 PUSH/POP trimming), `df_stage_t` (strict two-address S form),
`df_stage_f` (F1 small MOVW->MOVS + F2 ADD address folding), `df_stage_p`
(TU-level local constant pool); before and after each stage the text is
re-laid out and re-measured with the assembler's own `pass1_a` width recorder
(`df_layout_text`). P runs up to 6 parity-aware greedy rounds (anchors in text
order, values ascending) and abandons all P rewrites if the final layout has an
out-of-range site imm or a missing pool word. Adds
`ARKCC_FEATURE_OPT_DEEPFOLD` (0 when STM32_MIN/!SSA_EMIT),
`-fopt-deepfold`/`-fno-opt-deepfold`, cropped `C3900U`, `test-deepfold`;
default off. Assembler: `ark_asm_extra_name` lets through the four core Thumb-1
two-address S-form mnemonics `LSLS/LSRS/ASRS/MULS`, and `SWITCH_CASES` in
`tests/asm_cases/run_asm_cmp.py` drops those 4 entries in sync.

95 TU three arms (OFF arm = S192 ON: 5,861 / 14,732 B / 241,058 text): `-fno-`
byte-identical to OFF; ON **5,856 instructions / 14,512 B / 241,721 text
(-220 B, -1.49%)**, instructions -5 (all F2 deleting `ADD`), 10 units drop in
code (`hal` -8, `dma` -4, `dma_ex` -96, `flash` -8, `flash_ex` -12, `gpio` -36,
`rcc` -36, `rcc_ex` -12, `ll_utils` -4, `system` -4), 11 units change text
(plus `stm32f4xx_hal_exti.c`, H1-only r12->r4 rename with unchanged code), the
other 84 units byte-identical, 0 growth, function set unchanged, only new
labels `.Llit_lp_*`; shapes H1=60 / H2=22 (36 items) / T=9 / Tweb=11 / F1=9 /
F2=5 / P=111 (19 anchors, 26 labels/words, 3 pads); 0 differences from the
offline golden model. `tests/run_deepfold_tests.py` all pass + 5 explicit
skips; `run_asm_cmp.py` identical=12 differ=0; full `make test` `MAKE_EXIT=0`.
**-220 B clears the 200 B bar (20 B margin)**, but 14,512 / 13,920 = **1.0425x**
(+592 B), **armcc still not beaten**; per the pre-registration it remains
**opt-in, off by default, not in the recommended list**. See
`docs/S193DEEPFOLD.en.md`. A pre-existing `-fopt-reg16` miscompile on the
loop-shaped multi-live-high-register form was found during implementation (not
introduced here, left unchanged) and needs a separate follow-up.

## 5. Board debt(`docs/BOARD_VALIDATION.md` §8, still open)

| Debt | Status |
| --- | --- |
| about 1.3 KB of arena per statement | large functions stay RAM limited on the board |
| serial RX drops bytes / board occasionally unresponsive | the gate's auto-reset covers it; the register-level root cause is not located |
| `aeabi_float.c` is not uploaded to the board | board cases take the VFP or integer path; soft float is covered by the host `test-softfloat` |
| `pyocd -m` needs a fixed cwd | fixed (`reset_board()` pins it) |

**Not verifiable on this machine**: with no probe/board attached none of the four can be
measured, and `make stm32-check` needs armclang, which is not installed (§7).

## 6. The gate has exactly one external dependency, now documented

The ARM side of `test-arm-exec` / `test-softfloat` needs the Python package **unicorn** (a QEMU
core). Without it those two gates print `skipped` and exit 0 -- the compiler itself never depends
on it, but "all green" then means something slightly different. Install and pinned version are in
`docs/BUILD.md` §2.1.

## 7. Toolchains this machine does not have (environment debt, not code debt)

| Missing | Effect |
| --- | --- |
| armclang / armlink (Keil MDK-ARM) | `make stm32-check` (two scatter layouts) cannot run; the H743 image size and RAM accounting cannot be reproduced |
| `arm-none-eabi-gcc` / any cross gcc | none |
| Linux / a WSL distro | the Linux-host row of `docs/BUILD.md` §3 stays a static review, not "it ran" |
| `D:/Keil_v5/UV4/UV4.exe` | the board firmware build/flash commands cannot run here (kept in the docs; the path follows each machine) |

Rule: all of these go under `D:\AItools`; the repository holds scripts only.

## 8. The `arkcc.exe` in the repository is an untracked local artefact

`.gitignore` line 55 ignores `arkcc.exe`, so every machine builds its own. Before 2026-12-10 the
copy in the repository root was a 32-bit binary from an older toolchain whose behaviour no longer
matched the sources (it has been rebuilt with gcc 16.2 and the old file backed up under
`D:\AItools\tmp\objir\`). `docs/BUILD.md` §2.1 now states "rebuild with the same toolchain" as a
rule.

## 9. `--vectorize` is accepted and does nothing

`--vectorize` / `--no_vectorize` are accepted for armcc compatibility (`src/config.c`), but there
is no vectorizer and no `-fopt-*` switch behind them. The behavioural difference against armcc is
real: armcc vectorises. They are kept so that an existing MDK project does not fail to build over
a harmless flag.
