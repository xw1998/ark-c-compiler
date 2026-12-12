# S151: `-fopt-callind` -- value-form emitter support for indirect calls (`BLX r12`): implemented, 0 corpus gain, reverted per threshold

**Conclusion**: the value-form RM emitter used to reject any `RM_CALL` whose
`name[0]=='?'` (an indirect call) up front (`rme_no("call_indirect")`), so a function
containing a function-pointer call fell back to the stack machine. S151 opened this path and
measured it: it is correct and makes straight-line and 1--4 argument indirect calls much
shorter, **but none of the 95 corpus TUs contains an indirect call, so the corpus gain is 0**.
Per the standing rule ("a gain below the 200-instruction bar does not enter the recommended
pipeline, record it honestly and revert the code") the implementation is reverted; only this
note remains.

## 1. Gain

Six-arm measurement (95 TU, `-O2`, same baseline as `docs/SPLIT.md` §3):

| arm | instructions |
|---|---|
| baseline (BEST 12 switches) | 7,172 |
| +`-fopt-split -fopt-arghint -fopt-widepool` | 6,937 |
| +previous +`-fopt-callind` | **6,937** |

Increment = **0**. The reason is direct: `-fopt-callind` only fires on functions that contain
a `?indirect` call, and the corpus has none (`ARKCC_RMEMIT_STATS` reports `why=call_indirect`
zero times). The only differences would come from hand-written indirect-call fixtures, not from
these 95 real units.

## 2. Implementation notes (to resurrect)

Five files were touched (all reverted; full patch saved as `s151_callind_reverted.diff`):

1. **Flag**: `-fopt-callind`, off by default, cuttable (`-DARKCC_FEATURE_OPT_CALLIND=0` makes
   the driver refuse it by name with `C3900U`), wired exactly like `-fopt-split`
   (`config.h` / `arkcc_config.h` / `config.c` / `main.c`).
2. **`rme_eligible`**: the `name[0]=='?'` case stops being an unconditional `rme_no`, gated by
   the switch; an indirect call may carry up to 5 args (the callee is `args[0]`).
3. **void stack balance**: `irgen_discard_result()` in `src/irgen.c` still emits `IR_POP` for an
   **indirect** void call (the stack machine always pushes r0), while the RM builder only tested
   bit33 and did not push, so the POP underflowed and the whole function was refused. Fixed by
   "an indirect call always pushes one dead value" -- the dead value takes no register, zero cost.
4. **callee into r12**: the callee is `args[0]` and must end in r12 (the pool never holds r12).
   If the callee already sits in r0--r3 (which the argument moves will overwrite), first
   `MOV r12, rX` and let the parallel copy break its cycle with **lr** (saved by any non-leaf
   prologue); otherwise copy the args first, then `MOV r12, rX`. Then `ORR r12, r12, #1` (Thumb
   bit, `.thumb` output) and `BLX r12`. Direct calls still use `BL name`.
5. **`rme_parcopy`**: extracted `rme_parcopy_t(b,dst,src,n,tmp)` so the caller passes the
   cycle-breaking temp (lr when r12 is taken by the callee); the old `rme_parcopy` is kept as a
   `..._t(...,12)` wrapper.

Fixture check (unicorn, `-fopt-bot2` full set + split/arghint/wide + callind): void/swap/three/
four all answer correctly and shrink a lot (138→79, 88→51, 107→59, 87→61); a 5-arg call is
refused and falls back (as expected); an indirect call inside a loop miscompiled at first --
root cause below.

## 3. An independent S149 soundness bug found and **kept fixed**

Debugging the loop miscompile traced it to `-fopt-split`'s `bmask` omitting "live-through"
blocks, which let the allocator hand the loop-carried callee-address register to an edge copy
(`MOV r4, r5` over the callee). This is not a callind problem -- it miscompiles under plain
split, reproduced by the new `sp_carry` fixture in `tests/run_split_tests.py` (array pointer
taken before the loop, `q[i]` inside). The fix is ten lines, `RME_BSET(F->bmask + b*W, j)`,
kept and wired into the split gate. Details and numbers in `docs/SPLIT.md` §6. It corrects the
real split gain from 6,927 (−245) to 6,937 (−235).

## 4. Conclusion and follow-up

- The `-fopt-callind` code is **reverted** (0 gain, below the 200 bar).
- What actually needs it is code with function tables / callbacks / state machines; the STM32
  HAL units barely use function pointers. To resurrect, first add a function-pointer corpus
  subset (event callbacks, command dispatch tables) and re-measure with the same six-arm
  protocol -- the `sp_*`-style fixtures alone are not enough, it must be real indirect calls.
- The "indirect call + cycle-breaking parallel copy" idea is sound; the patch is kept in the
  temp directory for a future attempt.
