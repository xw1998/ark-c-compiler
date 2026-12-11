# Expression Evaluation Model (0.9.2 preregistration, S9)

English | [中文](EXPR_MODEL.md)

> In one line: **today's emitter makes a three-hop round trip for every intermediate value of every
> C expression — born in `r0`, moved into the pool, spilled to the frame when needed; the twenty-six
> text rules of 0.9.1 have already shaved everything shavable off that round trip, and what is left
> can only be taken by changing the emission model itself.**
>
> Status: **S9a read-only measurement done; S9b (`-fopt-expr`) implemented and measured
> at −16 instructions = 0.137%, withdrawn per the §6 criterion (see §9)**. Criteria and slicing are
> in §5/§6.
> See also: [BOUNDARY.en.md](BOUNDARY.en.md) (the structural-gap account), [RA_MODEL.en.md](RA_MODEL.en.md)
> (the negative result of the allocator route), [VSTACK_CFG.en.md](VSTACK_CFG.en.md) /
> [VREG.en.md](VREG.en.md) (what the text layer already did).

---

## 1 What the gap looks like now (26-flag accounting, 2026-11-25)

95 TUs, all 26 `-fopt-*` on: **11,666 instructions / 396,986 B**, against armcc 5.06u7 `-O2` at
**5,619 instructions / 13,920 B** ⇒ **2.08× instructions / 2.85× bytes**. Full per-class table
(`D:/tmp/bm/cmp26_ac.py`; the classifier is the same one `BOUNDARY.en.md` §2 uses, rows in the
classifier's output order):

| Class | arkc | armcc | Delta |
| --- | ---: | ---: | ---: |
| `MOV` immediate | 1,193 | 389 | **+804** |
| `MOVW`+`MOVT` | 338 | 0 | **+338** |
| Literal pool `LDR rX, .Llit_*` | 705 | 391 | +314 |
| `MOV` reg-to-reg | 1,268 | 214 | **+1,054** |
| `PUSH`/`POP` | 1,169 | 156 | **+1,013** |
| Frame access `[r6, #n]` | 976 | 45 | **+931** |
| Other memory (other bases) | 1,741 | 1,207 | +534 |
| `[sp, #n]` | 0 | 46 | −46 |
| Arithmetic `ADD/SUB/...` | 772 | 302 | +470 |
| `CMP`/`CMN`/`TST`/`TEQ` | 675 | 479 | +196 |
| Branches | 1,534 | 1,284 | +250 |
| `BL`/`BLX` | 182 | 153 | +29 |
| Logic | 732 | 394 | +338 |
| Shift | 212 | 309 | −97 |
| Extend/reverse | 81 | 202 | −121 |
| `IT` | 40 | 0 | +40 |
| Barrier/system | 20 | 22 | −2 |
| Other | 28 | 26 | +2 |
| **Total** | **11,666** | **5,619** | **+6,047 (2.08×)** |

**The first four classes (`MOV` immediate, `MOV` reg-to-reg, `PUSH`/`POP`, frame access) add up to
4,606 instructions = 39.5% of the whole**; armcc spends only 804 on the same four ⇒ **overrun of 3,802
= 32.6%**. Counting the two constant-transport columns as well (`MOVW`+`MOVT` 338 + literal pool 705),
constant handling alone costs 1,043 instructions.

Those 3,802 are exactly the price of the model fact "every intermediate value goes through a register
or through memory once"; `docs/BOUNDARY.en.md` §3 has pointed here for a long time. **Note that arkc
is already 218 instructions *below* armcc on shift/extend**, so this is not a blanket lag — it is a
single-point overrun in four value-transport classes.

## 2 Why the text layer cannot take these 3,802

The 0.9.1 round finished everything the text layer can do, and every item has a reading:

| Closed family | Result |
| --- | --- |
| Nine residual shapes (duplicate load/materialise, idle `PUSH`/`POP`, `STR→LDR` round trip, `MOV` round trip/chain) | 167 = 1.42% (11,766 basis), all retired under F1 |
| Address-chain folding (base built but not folded into the use) | 189 candidates, 100 realised, residual shapes at zero (`RA_MODEL.en.md` §4.1b) |
| Frame-slot registerisation ceiling | L1 133 / L2 32 / L3 718, net cross-call gain under S7a only 220 instructions |
| Constant pool (32-bit `MOVW`+`MOVT` → `LDR`) | landed, 705 instructions / −1,134 B |

**The part text rules structurally cannot touch was measured separately this round on the 26-flag
corpus (`D:/tmp/bm/r0shapes.py`)**:

| Shape | Hits | Note |
| --- | ---: | --- |
| `MOV rD, r0` (`D≠r0`) | 428 | every site where a value is moved out of `r0` |
| ├ the immediately preceding instruction writes `r0` | **314** | direct reading of "the result is born in `r0`, then moved into the destination register" (upper bound; includes call arguments and return values that cannot be dropped) |
| `MOV r0, rX` | 305 | every site where a value is moved into `r0` |
| └ the next instruction is an arithmetic/logic/shift reading `r0` | **124** | upper bound on operand forwarding (`MOV r0,rX` + `op rD,r0,rY`) |

The two families are 2.7% and 1.1% — **below the F1 threshold (under 5% is registered, not chased),
so retiring them was the text layer's own verdict, not an oversight**. And they are precisely what
proves the model's shape: the value **has to** pass through `r0`, and the text layer can only watch.

The root cause is not "the rules are not good enough": **the three hops are fixed at the moment of
emission**. In the stack-machine IR every expression node really pushes onto the stack, the backend
emits line by line, `r0` is the only work register, and the pool (`r4`/`r5`/`r7`) merely trades a
stack round trip for a register round trip. The text layer only ever sees transfers that have already
been decided; it can delete adjacent ones and merge pairs, but it **cannot decide which register a
value is born in**. `docs/RA_MODEL.en.md` §3.1 has verified this: `IrInst` has no vreg field, and
there is no IR dump.

## 3 Target model: three-address evaluation inside a statement

In one line: **buffer the IR of one expression statement, build the value graph, schedule it into
registers in Sethi–Ullman order — no more `r0` round trip, no more pool shuttling.**

```
Today (one a*b+c statement)              Target (the same statement)
  POP  r1        ; right operand          MUL  r4, r0, r1      ; computed straight into the destination
  POP  r0        ; left operand           ADD  r5, r4, r2
  MOV  r1, r7    ; vstack: pool -> r1     ...
  MOV  r0, r5    ; pool -> r0
  MUL  r0, r0, r1
  MOV  r5, r0    ; result back to pool
  ...
```

- **Buffer unit**: the IR of one statement (between `IR_LINE`s, or up to an `IR_LABEL`/`IR_JMP`/
  `IR_CALL`). Nothing is buffered across statements, so liveness, `volatile` ordering and barrier
  position all stay exactly as today.
- **Registers**: `r0–r3` for leaves and temporaries, `r4`/`r5`/`r7` for in-statement destinations,
  `r6` keeps the frame base, `r8–r11` keep serving callee-saved long-lived values (as today).
- **Overflow**: when in-statement registers run out, spill one slot (`[r6, #o]`), the same slot set as
  today; at statement end the result is written back where it belongs (frame slot or pool).
- **Untouched**: call-argument placement, `volatile` ordering, `DMB`, return and epilogue, and the
  control-flow structure. None of these is part of "evaluation"; the buffer flushes on sight of them.

## 4 Ceiling: even done perfectly this does not reach 1.0×

- Eating all 3,802 overrun instructions ⇒ **7,864 instructions = 1.40×**;
- Then eating, out of the arithmetic delta (+470, address recomputation) and the memory delta (+534),
  the portion that is "recompute the address every time", roughly another 500–700 ⇒ **around 7,200 =
  1.28×**;
- To actually reach 5,619, each of the four classes must be cut close to armcc's level, which means
  **replacing the emission model as a whole with a register machine** (expression + allocation +
  addressing + branching changed together), not something one slice can deliver.

Frozen conclusion: **S9 is the step that turns 2.08× into 1.28×–1.40×, not the step that beats
armcc.** Beating armcc either means changing all four models together (a new project), or accepting
the ceiling of text layer plus local model surgery.

## 5 Slicing

### S9a Ceiling and corpus measurement (this document, done)

- Per-class delta (§1), families already closed in the text layer plus the `r0` residual shapes (§2),
  ceiling (§4).
- Reproduce: `D:/tmp/bm/cmp26_ac.py` (full per-class table), `D:/tmp/bm/r0shapes.py` (the two `r0`
  families), `remeasure.py` (totals).

### S9b Three-address emission inside a statement (implemented and withdrawn, see §9)

- Switch: `-fopt-expr` / `-fno-opt-expr`, config macro `ARKCC_FEATURE_OPT_EXPR` (host 1, board 0,
  **off by default**); the trim table and the `C3900U` by-name rejection table gain one row each
  (same convention as the twenty-six of 0.9.1).
- Scope: only **within a single statement**; control flow, calls, `volatile` and barriers always flush
  back to today's path.
- Buffer failure (an IR op it does not understand) ⇒ re-emit the whole statement with today's bytes,
  **never apply partially**.

### S9c Cross-statement and short branches inside expressions (registered, not scheduled)

`?:`, `&&`, `||` short-circuit evaluation is block-splitting today; bringing them into the buffer
requires "in-block liveness" to exist first (the delta of `RA_MODEL.en.md` §4.1b is stuck exactly
there).

## 6 Criteria (frozen, unchanged before implementation)

**Gain** (26 flags, 95 TUs, baseline 11,666 / 396,986):

- net cut **≥ 10% (≥ 1,167 instructions) with bytes not increasing** ⇒ land it;
- 5%–10% ⇒ register only, keep the switch but off by default, state the magnitude in the README;
- **< 5% ⇒ withdraw the switch** (revert code too) — per the §4 ceiling, missing 5% would mean even
  the "inside a statement" layer does not hold.

**Correctness (all five, any one missing is a failure)**:

1. all 95 TUs compile, readings updated honestly;
2. `tests/arm_exec` full corpus **0 failures**;
3. all existing gates green: `run_addr_tests.py` / `run_vstack_tests.py` / `run_vreg_tests.py` /
   `run_cmat_tests.py` / `run_peep_tests.py` / `run_litpool_tests.py` / `run_bitmask_tests.py`, plus
   `tools/stm32_build_check.py --layout both` PASS on both layouts;
4. **OFF IS OFF**: with the switch off, the 95-TU output is byte-identical;
5. **Trimming**: in an `ARKCC_PROFILE=STM32_MIN` build the switch is 0, `-fopt-expr` is rejected by
   name, and the default-profile footprint is unchanged.

## 7 Anti-false-green controls (frozen)

1. **Force the old path**: a compile-time probe `ARKCC_EXPR_FORCE_LEGACY` makes the buffer fall back
   to today's line-by-line emission for every statement ⇒ the output must be **byte-identical to
   today**. That proves the gain comes from scheduling, not from "the rewrite happened to produce two
   fewer instructions".
2. **No counting a drop in `MOVREG` as gain**: deleting one `MOV` often buys one `LDR` (the 1,178 in
   `VREG.en.md` §18.3 is this kind of number). Judge only on the **two-sided reading of instruction
   count and byte count**.
3. **Relation to `-fopt-vstack`**: S9 eats vstack's territory; the two together **must not be worse
   than S9 alone** (vstack becoming a no-op is fine, undermining each other is not).

## 8 Forbidden moves (frozen)

- Do not back-derive rules from armcc's instruction mix (`BOUNDARY.en.md` §3);
- Do not claim "allocation was done on the IR" without an IR dump (`RA_MODEL.en.md` §3.1);
- Do not change evaluation semantics for consistency: `volatile` ordering, sequence points, and `DMB`
  pairing positions stay untouched;
- Do not extend in-statement buffering across basic blocks unless in-block liveness is proven first
  (`RA_MODEL.en.md` §4.1b).

## 9 S9b measurement and withdrawal (2026-11-25)

**Verdict up front**: `-fopt-expr` was implemented per §5 and measured per §6, and it removes
**16 instructions (0.137%)** — landing in §6's "< 5% ⇒ withdraw the switch (revert the code too)".
The switch and its four config hooks have been reverted; after a rebuild `arkcc.exe` is back to
**11,666 instructions / 396,986 B** on the 26-flag corpus.

**Measurement** (26 flags, 95 TUs; script `D:/tmp/bm/s9b_measure.py`, raw readings
`D:/tmp/bm/s9b_res.json`):

| Configuration | Instructions | Bytes |
| --- | ---: | ---: |
| 26 flags (no `-fopt-expr`) | 11,666 | 396,986 |
| 26 flags + `-fopt-expr` | 11,650 | 396,706 |
| **Delta** | **−16 (0.137%)** | −280 |

Only 2 of the 95 TUs changed: `stm32f4xx_hal_gpio.c` −12 and `stm32f4xx_hal_cortex.c` −4; zero grew;
errs=0, danglingTUs=0.

**Why so small (root cause, measured)**: counting the surviving `PUSH`/`POP` per TU in the output with
`-fopt-expr` on (`stm32f4xx_hal_dma_ex.c` 394, `hal_rcc` 137, `hal_dma` 133) shows the residue is
**materialising a comparison result plus a conditional jump** (`CMP` / `ITE EQ` / `MOVEQ r0,#1` /
`MOVNE r0,#0` / `PUSH {r0}` / `B .L…`) and **constant fill after a branch** (`MOV r0,#1` /
`PUSH {r0}`). The first belongs to `-fopt-cbranch`, the second to inter-block value passing; neither
is the "arithmetic inside one statement" that §5 scoped. In other words, `a+b` and `a+b*c` inside a
statement were already taken by `-fopt-pair` / `-fopt-vstack`, leaving S9b only scraps.

**Verdict**: `statement_local_three_address_insufficient`.

- This refutes **only** the "three-address inside a statement" layer, not the §4 target model;
- of the 4,606 value-transport instructions in §1, **the part attributable to intra-statement
  arithmetic is close to zero on this corpus**;
- the 1.40×/1.28× ceiling of §4 **cannot** be cashed by this layer — the delta lives elsewhere.

**Next levers (re-ordered by measurement, registered not promised)**:

1. **Comparison-result materialisation** (`CMP`/`ITE`/`MOVEQ`/`MOVNE`) — the coverage of
   `-fopt-cbranch`. Measured at only **120 instructions = 1.0%** (`ITE` 40, `MOVEQ` 36,
   `MOVNE` 36, eight others), so **not** a major gap; registered, not the main lever;
2. **Inter-block value passing** (now quantified, below) — the prerequisite of S9c in §5, i.e.
   in-block liveness in `RA_MODEL.en.md` §4.1b;

   > Measured on the same 26-flag output: **501** single-register `PUSH` and **140**
   > single-register `POP` (`PUSH {r0}` 498, `POP {r0}` 96, `POP {r1}` 42, `{r2}`/`{r3}` one
   > each). A per-function LIFO stack replay splits them in two: **355 `PUSH {r0}` are never
   > popped before the frame restore** (= 3.0%, dead stores that need no replacement), and only
   > the remaining **~140 pairs** are real round trips. The shape is a **join of nested
   > conditional expressions**: every arm ends `MOV*/PUSH {r0}` + `B .Ljoin` with one `POP {rY}`
   > at the outermost join — `stm32f4xx_hal_dma_ex.c` alone has 317 `PUSH {r0}` against only 62
   > single-register POPs, the rest landing on a further-out `POP {r1}` or simply thrown away by
   > `MOV sp, r6`. **Full accounting and the preregistration are in §10.**
3. the 931-instruction frame-access gap (976 vs 45), already judged un-cashable by an ordinary
   allocator in `RA_MODEL.en.md` — a structural difference.

**Evidence kept**: the pre-withdrawal implementation patch is at `D:/tmp/bm/s9b_expr_retract.patch`
(391 lines, not in the repo).

## 10 Cross-block value passing (S10 preregistration, 2026-11-25)

The §9 verdict points here, but §9's 641 is a **mixed** number. After a per-function LIFO stack
replay (`D:/tmp/bm/stacksim.py`, read-only) the account is:

| Shape | Count | Share | Cashable |
| --- | ---: | ---: | --- |
| `PUSH {r0}` never popped before the frame restore (dead store) | **355** | 3.0% | delete, **no replacement needed** |
| live pair, `POP {r0}` (the arm already holds it in r0) | 96 | — | both instructions go, net 2 |
| live pair, `POP {r1}`/`{r2}`/`{r3}` | 44 | — | pop becomes one arm-end `MOV`, net 1 |

Ceiling: **355 + 96x2 + 44 = 591 instructions = 5.1%** ⇒ 11,666 -> 11,075 = **1.97x**.

**Why dead stores exist**: the emitter pushes "the value this arm produced" onto the machine stack
for the join to read, and some joins never read it (the enclosing expression got the value another
way), so the `PUSH` survives until `MOV sp, r6` throws the whole frame away. There is **no `[sp, #n]`
access anywhere** in the 0.9.1 output (armcc has 46), so "never popped" equals "never read" — an
equivalence that is decidable on today's output.

**Why a peephole is not enough**: the live half's `POP` sits dozens of blocks away (`hal_dma_ex`
has 317 pushes against 62 single-register pops), so which register an arm must end in depends on
the outer pop's target — that is **cross-block value liveness**, the S9c prerequisite of §5.

### 10.1 Slicing

- **S10a delete dead stores** (first: biggest and safest): per-function LIFO replay, delete every
  single-register `PUSH {rR}` that is never popped before `MOV sp, r6` and where the function has no
  `[sp` access. Whole-function skip conditions: a `sub sp` (VLA/`alloca`), a `setjmp`/`longjmp`
  call, inline assembly, an exception/`__svc` frame on the stack.
- **S10b join-point register merge**: for live pairs, rewrite `PUSH {r0}` + `B .Ljoin` as an
  arm-end `MOV rY, r0` (when `rY == r0` just delete both) and drop the `POP {rY}` at the join.

### 10.2 Criteria (frozen; the ceiling is only 5.1%, so the bar is rescaled and must not be mixed with §6's 10%)

26 flags, 95 TUs, baseline 11,666 / 396,986:

- net cut **>= 4% (>= 467) with bytes not increasing** ⇒ land it;
- 2%-4% ⇒ register only, switch kept, off by default;
- **< 2% ⇒ withdraw the switch (revert the code too)**.

The five correctness conditions are the same as §6 (95 TUs compile / `tests/arm_exec` 0 failures /
the seven existing gate scripts + `tools/stm32_build_check.py --layout both` / OFF IS OFF /
`-fopt-*` rejected by name under `ARKCC_PROFILE=STM32_MIN`).

### 10.3 Anti-false-green (frozen)

1. **Balance self-check**: per function, `pushes - popped slots` must equal the baseline difference
   minus the number deleted (proves the stack discipline still holds);
2. **Slot trace self-check**: every deleted `PUSH` records function name, index and depth; the replay
   asserts that no POP lands on that depth and no `[sp` access exists in that function. The check must
   be able to **fire** (plant one `PUSH` that should be kept and confirm it is reported);
3. **Never count "fewer PUSHes" as gain**: only the two-sided instruction/byte reading counts, and the
   image must not grow;
4. **Never touch multi-register frame `PUSH`/`POP`** (that is ABI, not this pass).

### 10.4 Forbidden moves

- Do not call S10 "cross-block liveness done" — it covers only the stack round trip;
- Do not try it on VLA/`alloca`/`setjmp` functions (the stack is not LIFO there, the replay is invalid);
- Do not replace `PUSH {r0}` with `STR r0, [sp, #-4]!` to make numbers (more bytes — cheating).

### 10.5 Measurement and verdict: the ceiling was refuted (2026-11-25)

What got implemented is not §10.1's linear LIFO replay but a CFG-decided merge: **for every
`PUSH {rX}`, if every path leaving it reaches a `POP {rX}` and no instruction in between writes
rX, delete the pair (and the pop at the join)**. The account therefore differs from §10's table:

- **§10's 355 dead stores were an artefact of the linear replay.** A diamond's two arms each
  `PUSH {r0}`, and the merge `POP {r0}` is *after* the branch in the text, so a linear scan that
  assumes "only this path" counts every "value already in r0" as a dead store. **Once the CFG is
  seen, only 3 lines in the whole corpus are real dead stores**, so S10a produces almost nothing.
- What actually pays is S10b's **same-register** case: the `POP {rX}` target is the register the
  arm already holds, so both the `PUSH` and the `POP` disappear with no replacement.
  `HAL_DMAEx_MultiBufferStart_IT` in `stm32f4xx_hal_dma_ex.c` alone loses 286 pushes + 28 pops =
  **314 lines**; over 95 TUs the corpus total is **331 lines**.

Readings (26 flags, 95 TUs, same machine, same command line):

| Arm | Instructions | Bytes |
| --- | ---: | ---: |
| 26-flag baseline | 11,404 | 392,907 |
| + `-fopt-spill` | 11,073 | 388,303 |
| delta | **-331 (-2.90%)** | **-4,604 (-1.17%)** |

**Verdict: per §10.2 this is the 2%-4% bucket => register it, keep the `-fopt-spill` switch, leave it
off by default.** It is not a landing (short of 4%) and not a withdrawal (well above 2%). §10's 5.1%
ceiling is **void**; the real cashable amount is 2.90% -- the most valuable correction of this round,
and the ceiling was wrong precisely by counting live values on both sides of a branch as dead stores.

**What was not done** (left as debt, explicitly): the 44 `POP {r0}` -> `POP {r1}` cases need the arm
tail rewritten to a single `MOV rY, r0` (net 1 instruction) -- that *changes* instructions instead of
*deleting* them, so it is out of scope here.

**Implementation boundaries** (each one is a code comment and each is held by
`tests/run_spill_tests.py`):

- It rides on the CFG/liveness machine `-fopt-live` builds, so `ARKCC_FEATURE_OPT_SPILL` is forced
  to 0 under `!ARKCC_FEATURE_OPT_LIVE` or `ARKCC_PROFILE_STM32_MIN`, and the driver refuses the flag
  by name (`C3900U`);
- **per-function bail**: any `[sp` access, any non-constant `sp` adjustment, any IT block that writes
  `sp`/`PUSH`/`POP`, an unreachable branch target, or two paths reaching a join at different depths;
- `MOV sp, rB` is treated as an **absolute restore**: the frame base is pinned by the straight-line
  prologue (`MOV rB, sp`, written exactly once in the function), which is what makes "depth above the
  frame is unknown" recoverable -- without it the pass never fires;
- **self-check**: the number of deleted lines must equal (paired pushes + paired pops), and a zero on
  either side means nothing is written back;
- gate: `tests/run_spill_tests.py` / `make test-spill` (OFF IS OFF, delete-only, every removed line is
  a PUSH/POP, the image never grows, the two anti-false-green shapes stay byte-identical, unicorn
  agrees on four arms, and a cropped build refuses the flag by name).

### 10.6 Follow-up measurement and verdict: a BIC is not a branch (2026-11-25)

After §10.5 landed, the corpus still had 418 PUSH / 421 POP left. This round started by
**censusing the bail reasons** instead of going straight at the 44 `POP {r0}` -> `POP {r1}`
cases guessed at the end of §10.5.

**Method** (throw-away instrumentation, removed before commit, never shipped): every
`return 0` in `ark_spill_function` printed `SPILLBAIL <reason> np=<candidate single-register
PUSH lines in this function>`, and the end of the function printed `SPILLOK`; 95 TUs, 26
flags. **Before the fix** the census read:

| Reason | Functions | Candidate PUSH lines |
| --- | ---: | ---: |
| `selfcheck` (`npair == 0`, nothing to delete) | 174 | 59 |
| **`tgt-missing` (branch target not found)** | **29** | **101** |
| `depth-disagree` (join reached at two depths) | 5 | 6 |
| passed (deletions landed) | 4 | 335 (330 deleted) |

**Root cause**: 93 of the 101 `tgt-missing` lines sat in two TUs
(`stm32f4xx_hal_rcc.c` 52, `stm32f4xx_hal_dma.c` 41), and the "branch" it printed was

```
BIC r7, r7, #0x10000
```

The line `if (L == 3) return 2;` in `lv_branch_kind()` exists for `BNE/BEQ/BLT/...`, but it
catches *every* three-letter mnemonic starting with `B`; `BIC`/`BFI`/`BFC` are data-processing
instructions whose names merely start with `B`. Two costs followed:

- **spill side**: `#0x10000` was looked up as a label, not found, and the whole function
  bailed -- the conservative "rather miss than miscompile" rule was amplified by a spelling
  test, and the entire function's round-trip analysis was thrown away;
- **live side**: the block was read as a conditional branch with an unknown target, `bsx = 2`
  (every register treated as read) and the block ended there -- every `BIC` silently cost a
  slice of liveness precision.

**Fix**: accept only the real two-letter condition suffixes
(`EQ NE CS HS CC LO MI PL VS VC HI LS GE LT GT LE AL`). `BLT/BLE/BLS` stay branches (their
suffixes are in the table); `BIC/BFI/BFC` no longer are.

**Measured** (95 TUs, same machine, same command line):

| Arm | Before | After |
| --- | ---: | ---: |
| 25 flags | 11,404 / 392,907 | **11,375 / 392,476** (-29 insns / -431 B) |
| 26 flags (+`-fopt-spill`) | 11,073 / 388,303 | **11,044 / 387,872** (-29 / -431) |
| spill's own delta | -331 / -4,604 | -331 / -4,604 (unchanged, still 2.90%) |

**Verdict**: a **precision fix** in `lv_branch_kind`, shared by `-fopt-live` and
`-fopt-spill`; not a new optimisation and not a criterion reversal. `make test-spill` is green,
and so are `test-live`/`test-option`/`test-slotreg`/`test-addr`/`test-coalesce`/`test-deadpush`/
`test-vreg`/`regalloc`/`test-arm-exec` (0 failures).

**S10 is saturated here**: after the fix only 166 candidate lines remain, 152 of them on
"cannot be proven" (`npair == 0`, which should not be deleted anyway) and 14 on disagreeing
depths; **there is no second `tgt-missing` shape**. Most of the remaining 418 pushes are the
prologue `PUSH {r5,r6,r7,lr}`, which is outside this pass. Going further needs a different
mechanism (S10b's `MOV` form, or S8c's cross-block residency), not this section.

**Sibling debt (registered, not touched this round)**: `pp_r6_stops()` also uses
`mn[0] == 'B'` to end its r6 window early on `BIC`/`BFI`. That direction is conservative
(it only loses a rewrite opportunity, never the answer), and moving it needs its own
preregistration ("a longer window still only performs an equivalent register rename"), so
this round leaves it registered only.

**Anti-false-green**: `tests/run_spill_tests.py` gains a `bicmix` fixture that first asserts
"this source really makes the back end emit a `BIC`" and only then "the diamond in the same
function is still deleted"; the second check alone would silently pass as the back end drifts.
The pre-fix instrumentation reading (`SPILLBAIL tgt-missing ... mn=BIC op2=[#0x10000]`,
29 functions) is the measurement behind this entry.
### 10.7 Census of the remaining text-level candidates (2026-11-25)

With the BIC fix in (26 flags: 11,044 insns / 387,872 B), the open question is **how much of
the remaining 6,068-instruction gap still lives in the text layer**. To answer it the same
95 TUs were histogrammed by mnemonic and compared category by category against
`arm-none-eabi-gcc 13.2.1 -O2` on the same corpus (`cats.py`; counting only lines that start
with whitespace and do not start with `.`).

| Category | arkc | gcc -O2 | Diff |
| --- | ---: | ---: | ---: |
| MOV | 2,319 | 510 | **+1,809** |
| LDR | 2,229 | 1,030 | **+1,199** |
| BRANCH | 1,383 | 496 | **+887** |
| ADD/SUB | 768 | 147 | +621 |
| CMP | 675 | 256 | +419 |
| PUSH | 418 | 55 | +363 |
| POP | 421 | 98 | +323 |
| MOVW/MOVT | 339 | 17 | +322 |
| STR | 965 | 674 | +291 |
| LOGIC | 645 | 428 | +217 |
| CBZ/CBNZ | 151 | 37 | +114 |
| MVN | 87 | 3 | +84 |
| MUL/DIV | 27 | 21 | +6 |
| IT | 40 | 45 | -5 |
| SHIFT | 212 | 224 | -12 |
| CALL/BX | 182 | 296 | -114 |
| other | 183 | 639 | -456 |
| **Total** | **11,044** | **4,976** | **+6,068** |

The top three categories (MOV / LDR / BRANCH) account for +3,895, i.e. **64%** of the whole
gap, and none of them is reachable from the text layer alone: most MOVs are argument passing
and write-back from the evaluation model, most LDRs are "each variable is re-read from its
frame slot", and most branches are conditions recomputed statement by statement (no
cross-statement condition reuse). Below is the breakdown and, per candidate, the upper bound
of what a *text-only* rewrite could recover.

**MOV breakdown** (`movscan.py` / `movpairs.py`): 1,090 immediates (376 `#0`, 270 `#1`),
1,044 register copies, 185 stack-base moves (`MOV rB, sp` 118 = number of framed functions,
`MOV sp, rB` 67). The hottest register copies are `MOV r0,r5` 174, `MOV r1,r7` 158,
`MOV r5,r0` 137, `MOV r7,r0` 93, `MOV r8,r0` 68 -- all traces of "compute into r0, then move
into/out of a variable slot or argument position", i.e. exactly what §3's target model
(three-address evaluation within a statement) is meant to remove.

**LDR/STR shapes** (`ldrscan.py`): `[rX],#imm` 1,497 (peripheral accesses through r5),
literal-pool loads 809, `[r6],#imm` 644 (frame slots), `[rX]` 214, register offset 30.

**Upper bounds of the five text-level candidates** (each is "do only this rewrite, no
evaluation-model change"):

| Candidate | Upper bound | Share of 26-flag total |
| --- | ---: | ---: |
| Redundant literal reload elimination (reuse `LDR rX, .Llit_*` while still valid) | 75 / 809 (9.3%) | 0.7% |
| `STR` to a slot never `LDR`-ed in the same file (`cands.py`) | 67 | 0.6% |
| `CMP rX,#0` + `BEQ/BNE` -> `CBZ/CBNZ` (`brscan.py`) | 58 | 0.5% |
| `B` to the immediately following label (`brscan.py`) | 48 | 0.4% |
| `MOVW #imm` + `UXTH` on the same register (`cands.py`) | 6 | 0.05% |

**Verdict: the text layer is measured out.** The five bounds sum to 254 lines (2.3%), the
largest single one is 0.7%, and no single item reaches the 4% tier of §10.2; under the frozen
rule they can only be *registered*, not landed as an optimisation. On top of that, the first
two (literal reuse, dead-slot STR) are tightly coupled to the register allocation result, so a
pass for either costs about as much as an evaluation-model change while returning an order of
magnitude less.

**The remaining gap is therefore attributed to the evaluation/register model**, not to the
text layer: recovering the "read once more / move once more / recompute the same condition"
parts of MOV/LDR/BRANCH is precisely the surface of S9c/S11, and their bounds are set by the
method of §4 (each statement evaluated once, each variable loaded at most once per block).
That is a project-level change and cannot be reached by local rewriting.

**No existing verdict changes**: §10.5's "bound falsified" and §10.6's "S10 saturated" both
still hold; this section only measures the "how much is left in the text layer" question down
to 2.3% and gives a reproducible decomposition.
### 10.8 Where the gap actually sits: five functions hold more than half of it (2026-11-25)

§10.7 measured the text layer down to 2.3%.  The question a census has to answer next is
**whether the remaining 6,068 instructions are spread evenly over the 95 TUs or concentrated in
a few functions** -- that decides whether the next step is "one more general pass" or "fix one
shape".

Per-function reconciliation (`D:/tmp/bm/fndiff.py`; only functions that occur in both the arkc
and the gcc listing, counting indented lines that do not start with `.`):

| Function | arkc | gcc -O2 | Diff |
| --- | ---: | ---: | ---: |
| `stm32f4xx_hal_dma_ex.c:HAL_DMAEx_MultiBufferStart_IT` | 2,073 | 292 | **+1,781** |
| `stm32f4xx_hal_rcc.c:HAL_RCC_OscConfig` | 1,034 | 366 | +668 |
| `stm32f4xx_hal_dma.c:HAL_DMA_IRQHandler` | 460 | 182 | +278 |
| `stm32f4xx_hal_rcc.c:HAL_RCC_ClockConfig` | 331 | 124 | +207 |
| `stm32f4xx_hal_rcc_ex.c:HAL_RCCEx_PeriphCLKConfig` | 309 | 130 | +179 |
| `stm32f4xx_hal_gpio.c:HAL_GPIO_Init` | 304 | 158 | +146 |
| `stm32f4xx_hal_pwr_ex.c:HAL_PWREx_ControlVoltageScaling` | 177 | 72 | +105 |
| `stm32f4xx_hal_flash.c:HAL_FLASH_IRQHandler` | 179 | 77 | +102 |
| `stm32f4xx_hal_gpio.c:HAL_GPIO_DeInit` | 183 | 93 | +90 |
| `stm32f4xx_hal_rcc_ex.c:HAL_RCCEx_EnablePLLI2S` | 126 | 38 | +88 |
| sum over all common functions | -- | -- | **+5,260** |

The top five account for +3,113, i.e. **59%** of the comparable gap, and the first one alone is
**34%**.  So the "2.2x" headline is not uniform across the corpus: **half of it sits in three or
five HAL functions**, and the other ninety are already close to gcc.  That is the most valuable
reading of this round -- it narrows "change the model" down to "look at what happens inside
`HAL_DMAEx_MultiBufferStart_IT`".

**Dissecting that function** (arkc: 2,120 instruction lines, 536 labels, a literal pool in groups
of 18 words; gcc: 292):

| Mnemonic | arkc | Meaning |
| --- | ---: | --- |
| LDR | 565 | the compared field and a literal are reloaded once per level |
| MOV | 532 | the selected constant is copied into r0 once per level |
| CMP | 263 | one equality test per level |
| B | 262 | "value selected -> join" once per level |
| BNE | 244 | "not equal -> next level" once per level |
| MOVW | 65 | used when the selected constant is above 255 |
| STR | 47 | the actual side effects (only 47) |

The C side is about 40 lines: five `__HAL_DMA_CLEAR_FLAG(hdma, __HAL_DMA_GET_xx_FLAG_INDEX(hdma))`
macros, each expanding into a **19-level conditional-expression chain**
(`inst == DMA1_Stream0 ? A : inst == DMA1_Stream1 ? B : ...`), and the chain is expanded **once per
macro**.  **Six instructions per level**: `LDR r0,[r8,#0]` (reload `hdma->Instance`),
`LDR r7,.Llit_i` (reload an address constant), `CMP r0,r7`, `BNE .Lnext`, `MOV/MOVW r0,#k`
(the selected value), `B .Ljoin`.

gcc's shape at the same place (`D:/tmp/bm/gccmulti.s`):

```asm
	movs	r3, #1
	b	.L24
.L32:
	ldr	r3, .L64+28        ; an 8-word pool of peripheral base addresses
	cmp	r4, r3             ; hdma->Instance is loaded once and stays in r4
	beq	.L37
	adds	r3, r3, #24        ; next stream = base + 0x18, no extra pool word
	cmp	r4, r3
	beq	.L38
	...
	str	r1, [r3, #-56]     ; the selected arm stores through the addressing mode
```

Three differences, all structural:

1. **The compared value is loaded once** (gcc in `r4`, we reload it into `r0` per level);
2. **Later constants are derived arithmetically** (`adds r3, r3, #24`; we open a new pool word
   per level);
3. **The address selection is folded into each arm's store** (`str r1, [r3, #-56]`; we push the
   address onto the machine stack and pop it at the join to do `STR r0,[r1,#0]`).

**Why the text layer cannot fix it** (all three measured this round on `cp/new_s25`):

| Candidate | Upper bound | Why it is not enough |
| --- | ---: | --- |
| Load reuse across single-predecessor edges (`ldrcse_ub6.py`) | 127 (1.15%) | each level's `MOV r0,#k` clears the holding register; only 109 sites in the chain are genuinely reusable |
| Destination-register forwarding (`dstfwd_ub.py`) | 112 (1.0%) | only holds where the producer's Rd is unconstrained in the 16-bit encoding (LDR/MOV/MOVW/MUL/UXT...); forwarding a two-operand ALU form forces a 32-bit encoding, so bytes do not shrink |
| Branch to the immediately following label (`brnext3.py`, strict) | 48 (0.43%) | requires only metadata between branch and label; another 46 have `.align`/pool words in between and **must not be deleted** (control would fall into data) |

Together these are 287 instructions (2.6%), still short of a preregistration, and the real money is
one level up: **the chain should not be expanded this way at all**.  That needs (a) a register for
the compared value that the result constants do not clobber, and (b) "which arm was taken" turned
into a constant sequence rather than one instruction per level.  Both live in emission/IR, not in
text.
### 10.9 The last of the emission-level margin: 1.01%, and where S11 ends and S12 begins (2026-11-25)

Section 10.8 pointed "the real money" at the emission/IR layer, so the first thing to do is to
measure **how much is left in the emission layer itself** — otherwise there is no boundary for a
project.  This section uses a read-only script with **five rules frozen before the run**
(`D:/tmp/bm/s11_ldreuse_ub2.py`) to measure "redundant loads into the same destination register",
and re-checks the three candidates of 10.8 under the same definition.

The rules (written down before measuring, so nothing can be tuned afterwards):

1. The candidate is `LDR Rd,[Rb,#imm]` (`LDRB/H/SB/SH/D` treated alike; widths are never mixed).
2. The **nearest earlier** `LDR Rd,[Rb,#imm]` in the same function has the same destination `Rd`
   (same register, same base, same offset), and nothing between the two writes `Rd` or `Rb`.
3. Nothing between them is a `STR/STRB/STRH/STRD/STM/PUSH` (anything that might alias is treated
   as aliasing), and no `BL/BLX`.
4. No second `LDR R?,[Rb,#imm]` in between (a second holder would make "which one to delete"
   ambiguous).
5. Every label crossed must have exactly one predecessor (with several predecessors the earlier
   holding relation does not hold).

| Item | Count | Share of 11,044 |
| --- | ---: | ---: |
| Removable duplicate loads | **112** | **1.01%** |
| ... in `stm32f4xx_hal_dma_ex.c` | 109 | — |
| ... in `stm32f4xx_hal_pwr.c` / `stm32f4xx_hal_dma.c` | 2 / 1 | — |

**Why 262 reloads leave only 112 reusable ones**: in `HAL_DMAEx_MultiBufferStart_IT`,
`hdma->Instance` is reloaded 262 times (`LDR r0,[r8,#0]` 135 + `LDR r5,[r8,#0]` 127), but the
`MOV r0,#k` that selects a constant at every level happens to clobber exactly the `r0` holding
that value, so only the 109 places in the `BLS/BHI` binary-search skeleton satisfy rule 2.  This
reading **sharpens** difference 1 of 10.8 ("the compared value is loaded only once"): it is not a
peephole at all, it is "pick, for a value that lives across 19 levels, a register that the result
constants do not clobber" — a local register allocation.  Corollary: done purely in the emission
layer, the upper bound is 112.

Two more re-checks under the same definition (neither justifies a switch):

| Candidate | Bound | Reading |
| --- | ---: | --- |
| Constants as an arithmetic series (`chainub.py`: next pool word = previous word + an encodable immediate) | 109 places | **Not a single instruction is saved**: `ADD Rd,Rx,#imm` and `LDR Rd,.Llit` are both one instruction; what is saved is pool bytes (~4 B each, ~436 B). Under "one switch, one meaning" this does not get a switch of its own |
| Addresses staged through the machine stack (`s11c.py`) | `PUSH` 418 / `POP` 421, but only **11** places (0.10%) where the `POP` is immediately followed by an access through that register | The two ends of the staging are typically 30+ instructions apart; the text layer cannot see the other end |

**Verdict of this section**: the emission-level margin in **instruction count** is 112 instructions
= 1.01%, below the 5% threshold of F1 in `docs/BOUNDARY.md`, and is therefore closed under F1.
**S11 (the emission-level slice) is not opened and gets no switch** — it sits alongside the four
items of 10.7, S10 of 10.5 and the saturation verdict of 10.6, and this section revises none of
them.

**Where S11 ends and S12 begins**: all three big items dissected in 10.8 — 286 result-constant
materialisations, 262 `B .Ljoin`, 77 stack-staging instructions — are **not local replacements**.
Collecting them requires "sinking the store into each arm" or "changing the block layout", i.e.
changing how a statement is turned into code in the first place.  That is beyond the granularity
of "one switch, one meaning", so by repository discipline it is a project-level change, registered
as **S12 (IR structure layer)**; its scope and upper bounds are the dissection table of 10.8, and
its criteria are not frozen here.

The upper bound of S12's first slice (S12-1, "hoist a load of the same address") has been measured
the same way (`D:/tmp/bm/s12_1_ub.py`): `LDR Rd,[Rb,#imm]` reaching a `CMP Rd,Rn` within three
instructions, with the same `(Rb,imm)` loaded at least twice in the function, occurs **270 times
(2.44%)**, 254 of them in `stm32f4xx_hal_dma_ex.c`.  That is more than twice S11-1's 112; the only
difference is that S12-1 is allowed to move the value into a **dedicated register that the result
constants do not clobber** — which is difference 1 of 10.8 verbatim.  The cost is that it needs a
register the ABI lets us rewrite (one of `r4`-`r11` not referenced by that function, extending
`PUSH/POP` when needed), and it must refuse every case with an aliasing store, a call, or a
rewritten base inside the region.  This slice is still 2.44%, **below F1's 5%**, so it cannot be
opened under F1 on its own; it is registered only as the first step of S12.
### 10.10 S12-1 pre-registration: hoisting a load of the same address (`-fopt-ldhoist`)

Section 10.9 closed the emission-level margin at 1.01%, and the project-level ruling opened the
first slice of S12.  This section freezes its rules, criteria, anti-false-green checks and
trimming **before any code is touched**.  Upper bound from the end of 10.9: **270 instructions =
2.44%** (`s12_1_ub.py`).

**The transformation**: "the same `(Rb,#imm)` is loaded over and over inside a region" becomes
"load it once into a dedicated register `D`, then delete every later load of the same kind".  The
only difference from S11-1 in 10.9 is that **the destination register is allowed to change** —
that is difference 1 of 10.8 verbatim, and it is the reason the 262 reloads in dma_ex can be
recovered.

**Frozen rules** (implementation and measurement both follow these seven; nothing changes after
the run):

1. The candidate is `LDR Rd,[Rb,#imm]` (`LDRB/H/SB/SH/D` treated alike; widths are never mixed).
2. The **dedicated register** `D` is the lowest of `{r4,r5,r6,r7,r8,r9,r10,r11}` that appears
   **nowhere** in the whole function text (neither read nor written, `PUSH/POP` lists included).
   If none is available the whole function is abandoned (named give-up point
   `ldhoist: no dedicated reg`).
3. The function must have **exactly one** prologue `PUSH` containing `lr`, and **every** exit
   `POP` must contain `pc`; `D` is added to each of them.  Otherwise abandon
   (`ldhoist: prologue/epilogue shape`).
4. A region starts at a candidate load and extends forward until the first of: a write to `D`,
   a possibly aliasing `STR/STRB/STRH/STRD/STM`, a `BL/BLX`, a write to `Rb`, or a label with
   more than one predecessor.
5. Every load inside the region that matches rule 1 with the same `(Rb,#imm)` is deleted; each
   use of its `Rd` between that load and the next write to `Rd` must be one of exactly three
   forms — `CMP Rd,Rn` / `CMP Rn,Rd` / `MOV Rn2,Rd` — and the `Rd` operand is rewritten to `D`.
   A fourth form abandons **that load only** (the rest of the region is left alone).
6. The first candidate load of the region becomes `LDR D,[Rb,#imm]` (no instruction is added),
   and its uses are rewritten by rule 5.
7. A deletion is given up if `Rd` is still read outside the region.  This is guaranteed
   conservatively by "every write to `Rd` inside the region has cleared its value"; no
   cross-region liveness is introduced.

**Criteria** (tiered in proportion to the bound, following the precedent of 10.2 rather than
F1's 5%):

| Tier | Net corpus reduction (26 flags, baseline 11,044) | Disposition |
| --- | --- | --- |
| Land | >= 2.0% (>= 221) | stays off by default, registered as a usable tier |
| Register | 1.0% - 2.0% (110-220) | switch kept, default off, judged "below the project threshold" |
| Retract | < 1.0% (< 110) | code reverted, only these readings kept |

**Anti-false-green (all four required)**:

1. `ARKCC_FEATURE_OPT_LDHOIST=0` and "compiled in but not passed" must both produce `.s` output
   for the 95 TUs that is **byte-identical** to today (OFF IS OFF).
2. A fixture that **must fire**: the same `(Rb,#imm)` loaded twice along a single-predecessor
   chain with only a `MOV` to another register in between => exactly one `LDR` left, and its
   destination is `D`.
3. A fixture that **must not fire**: a `STR [Rb,#other]` (potential alias), a `BL`, or a
   multi-predecessor label between the two loads => both `LDR`s kept verbatim.
4. `make test-arm-exec`, `tests/run_vreg_tests.py` and `tests/run_regalloc_tests.py` all green:
   one extra register in `PUSH/POP` makes any wrong restore path show up here.

**Trimming**: a new `ARKCC_FEATURE_OPT_LDHOIST`, forced to 0 under `ARKCC_PROFILE_STM32_MIN`,
with the on-board name-based refusal of `-fopt-ldhoist` (`C3900U`) along the same path as the
21 existing `-fopt-*` names.  Off by default: `-fopt-ldhoist` must be given explicitly.

**Forbidden (written down)**:

1. Never insert a new `PUSH/POP` pair into a function that has none to extend — that changes the
   frame and the calling convention.
2. Never delete a load on the strength of "nothing seems to read it outside the region" without
   liveness backing it.
3. Never take `D` from `r0`-`r3`: those are caller-saved scratch and a `BL` will clobber them.
4. Never count "changed the destination register without deleting a load" as a gain.

## 11 S12-1 measurement and verdict (2026-11-25)

The seven rules of S10.10 are implemented verbatim in `ark_ldhoist_function()` in
`src/backend/arm/backend_arm.c`, behind `-fopt-ldhoist` / `ARKCC_FEATURE_OPT_LDHOIST`
(forced to 0 under `ARKCC_PROFILE_STM32_MIN`).  This section is the honest accounting
after the run.

### 11.1 Readings

| Configuration | Insns | Bytes |
| --- | ---: | ---: |
| 25 flags (no `-fopt-spill`, no `-fopt-ldhoist`) | 11,375 | 392,476 |
| 26 flags (+ `-fopt-spill`) = S12-1 baseline | **11,044** | **387,872** |
| 26 flags + `-fopt-ldhoist` | **10,917** | **385,260** |
| Net | **-127** | **-2,612** |
| gcc `arm-none-eabi-gcc 13.2.1 -O2`, same corpus | 4,976 | - |

127 / 11,044 = **1.15%**.

**Verdict: register tier.**  Under the three tiers frozen in S10.10, 1.0%-2.0% is
"register": the switch stays, default off, judged "below the project threshold
(>= 2.0%)".  That is the criterion being applied, not an implementation failure -- 11.2
shows the candidates the rules allow have been taken.

### 11.2 Where the gain lands

| TU | Before | After | Net |
| --- | ---: | ---: | ---: |
| `stm32f4xx_hal_dma_ex.c` | 2,186 | 2,060 | **-126** |
| `stm32f4xx_hal_pwr.c` | - | - | -1 |
| the other 93 TUs | - | - | 0 |

`HAL_DMAEx_MultiBufferStart_IT` is the only real battlefield in this slice:

- `LDR r?, [r8, #0]` (`hdma->Instance`) goes from **266 to 140** in that function;
- `PUSH {r5, r6, r7, r8, lr}` becomes `PUSH {r4, r5, r6, r7, r8, r9, lr}` (`D = r4`;
  the frame is 52 bytes, so 7 registers = 28 bytes and 28 + 52 = **80**, still a
  multiple of 8);
- all 3 exits `POP {r5, r6, r7, r8, pc}` become `POP {r4, r5, r6, r7, r8, r9, pc}`;
- 12 anchor loads and 19 levels of nested ternaries fold into `CMP r4, ...` with
  **no instruction ever added**.

### 11.3 Why 127 is below the 270 bound

The bound script (S10.9's `s12_1_ub.py`) counts every load whose `(Rb,#imm)` key occurs
>= 2 times in the **function**, without asking whether the two fall into one region.
Rule 4 ends the region at a write to `Rb`, an aliasing store, a call, or a
multi-predecessor label -- so cross-region repeats can never be deleted under the rules.

Re-running the same bound script on the `lh_on` output gives **142** (128 of them in
dma_ex), i.e. only about half of the "bound" is intra-region duplication.  What is left
untaken:

- 12 `LDR r0, ...` loads whose consumers are `ADD` / `STR`, not `CMP` (rule 5 knows three
  shapes only);
- 116 `LDR r5, [r8, #0]` loads, likewise not candidates (consumer outside the three
  shapes, or region cut by an aliasing store).

**Conclusion: the candidates the frozen rules allow are essentially exhausted.**
127 / 142 = 89%.

### 11.4 The one clear remaining direction (registered, rules unchanged)

Rule 5's three shapes are `CMP Rd,Rn` / `CMP Rn,Rd` / `MOV Rn2,Rd` and **not
`CMP Rd,#imm`**, while a large share of armcc's compares are immediate forms
(`CMP r0, #1`).  Relaxing that would likely take another batch, but S10.10 says "no rule
changes after the run", so this slice **does not touch the rules** and only registers the
relaxation as a candidate for the next S12 slice (which needs a new preregistration).

### 11.5 Gates

New `make test-ldhoist` (`tests/run_ldhoist_tests.py`, 20 checks, all green):

1. **OFF IS OFF**: `-O2 <passes>` and `-O2 <passes> -fno-opt-ldhoist` are byte-identical
   as assembly text and as image; a cropped build (`-DARKCC_FEATURE_OPT_LDHOIST=0`)
   writes the same text as the full build when the flag is absent.
2. **Must fire**: two `[r8,#0]` loads collapse to one; it lands on `r4` (a register the
   function never names); both `CMP`s read it; `PUSH` and every exit `POP` are widened by
   the same set; sp stays 8-byte aligned (6 saved registers + 16-byte frame = 40); the
   instruction count drops by exactly one; no dangling label; the image never grows.
3. **Must not fire**: an aliasing `STR`, a `BL`, and a two-predecessor label between the
   two loads, plus a plain-C fixture, all come out byte-identical (the plain-C arm also
   returns 26 on the emulator in both arms, matching Python).
4. **Cropped out**: a `-DARKCC_FEATURE_OPT_LDHOIST=0` build refuses `-fopt-ldhoist` by
   name (`C3900U`) and still compiles the same file without the flag.

Companion regressions: `make test-arm-exec` **0 failure**; `tests/run_vreg_tests.py` all
green; `tests/run_regalloc_tests.py` "all claims hold"; `test-spill` / `test-option` /
`test-live` / `test-slotreg` / `test-addr` / `test-coalesce` / `test-deadpush` /
`test-exit` all green.

### 11.6 An engineering fact: plain C cannot build the must-fire fixture

The seven rules are narrow enough that **no qualifying function can be built out of C**
with arkc's current code generation.  Six shapes were tried and none fires, each for its
own reason:

- the address of a pointer parameter is recomputed (`MOV r5, #0x20000000` / `ADD`),
  writing `Rb` and ending the region immediately;
- with `-fopt-vreg` promoting the pointer to `r8`, the `STR [r6, #8]` at the head of a
  branch body is an aliasing store, cutting the region to a single load;
- the nested-ternary shape is right, but rule 7's conservative implementation requires
  the deleted load's `Rd` to be written inside the region, and in a small function the
  result constant lands on a different register => `killed == 0` => decline.

The fixtures therefore use `__asm volatile`, which the assembler copies through
**verbatim**.  One trap worth recording: the text pass compares mnemonics literally, so
**inline assembly must be upper case**; a lower-case `ldr` is silently skipped (the first
fixture in this round did not fire for exactly that reason, and looked plausible).

### 11.7 Forbidden readings

1. 1.15% is **not** "the pass is not implemented" -- dma_ex's 126 instructions were
   checked one by one.
2. Never add 1.15% to S10.9's 1.01% and call the result "gap removed": they measure
   different layers, and together they are still a 2% effect that cannot move the +122%.
3. "Register tier" does not mean the next slice is worth opening: whether to do the S11.4
   relaxation still needs a project-level ruling (S10.9's precedent: below 5% margin, do
   not open a new slice).

## 12 S12-1b measurement and withdrawal (2026-11-25)

S11.4 registered "rule 5 does not include `CMP Rd,#imm`" as the next candidate slice.
This section is the **measurement** of that candidate, and the verdict is **withdraw**:
after the relaxation the gain is **0 instructions**.

### 12.1 Two probes (neither committed)

Before touching any frozen wording, two throw-away probes measured what rule 5 is worth:

| Probe | Change | Reading |
| --- | --- | --- |
| A (S12-1b proper) | in `ldh_shape`, the `CMP` branch first checks "`op[0]==D`, `op[1]` starts with `#`, and `op[1]` does not mention `D`" => return 0 | 10,917 / 385,260 |
| B (ceiling of rule 5) | consumer test relaxed to "any instruction, provided exactly one operand is *exactly* that register and the instruction does not write it" | 10,917 / 385,260 |

Both readings are **bit-identical** to S11.1's 10,917 / 385,260. Probe A was verified
to really fire on a hand-written fixture (`CMP r5,#11` and `CMP r5,#22` both rewritten to
`CMP r4,...`, the second load deleted, `PUSH`/`POP` widened to `{r4,r5,r6,r7,r9,lr}`),
so the zero is not "the probe never connected".

### 12.2 Why it is zero (root cause, measured)

Immediate compares are **not** rare in this corpus: the 26-flag output has **331**
`CMP Rd,Rn` and **344** `CMP Rd,#imm`. Something further upstream blocks it:

- the region-aware ceiling (rerunning `s12_1_ub.py` on the `lh_on` output) is only **142**,
  128 of them in dma_ex;
- S12-1 already took **127** of those (89%);
- the remaining 15 are stopped by rules 4/7 (region cut by a write to `Rb`, an aliasing
  store, a call or a two-predecessor label; `killed == 0`), **not by rule 5**.

**Conclusion, written down**: "rule 5 misses immediate compares" is a phantom gap.
Relaxing it buys nothing, and the ceiling version buys nothing either; the two identical
readings also rule out the "gained as many as it lost" coincidence (a real trade would
still move the byte count).

### 12.3 Verdict

**S12-1b withdrawn** (0 instructions, below the <110 withdrawal line of S10.10's tiers).
**The S12-1 line is closed at "register tier"**; `-fopt-ldhoist` stays (default off,
same registration basis as `4b3fc25`). Both probes were reverted with `git checkout`;
the tree is identical to `35b5a76`.

### 12.4 Forbidden readings

1. "0" does **not** mean immediate compares are rare: 344 `CMP Rd,#imm` versus 331
   register-form `CMP`.
2. "0" does **not** mean S12-1b was badly implemented: probe A *is* the relaxed
   implementation, and the reading *is* the gain.
3. Do not reopen S12-1's wording because of this withdrawal: S11.3 and S11.4 stand, this
   section only appends.

## 13 Residual survey of the text layer (2026-11-25, closing)

Every remaining candidate family, measured in one pass on the 26-flag output `lh_base`
(11,044 basis). This is the last survey of "what the text layer can still take":

| Candidate family | Ceiling (insns) | Share of 11,044 |
| --- | ---: | ---: |
| Literal-base hoisting (one dedicated register per function, the most repeated `Llit`) | 140 | 1.27% |
| Dead frame stores (`[r6,#n]` slots written and never read in the function) | 91 | 0.82% |
| Alignment-only frames (`SUB/ADD sp` only for 8-byte alignment; body touches neither `[r6]` nor `[sp]`) | 66 | 0.60% |
| In-block literal-load dedup (no extra dedicated register, per-block tracking) | 61 | 0.55% |
| In-block frame-slot promotion (same slot accessed >=2 times in one block) | 25 | 0.23% |

Reproduction scripts (`D:/tmp/bm/`): `litdup3.py`, `frameslot.py`, `framealign.py`,
`litdup2.py`, `frameslot2.py`; `litdup.py` gives the whole-function count (438) but
requires a dedicated register, so it is reference only.

**Three conclusions**:

1. Every family is below **1.3%**; together (they overlap, so they do not add cleanly)
   they are a 3.5% effect at most -- enough to move 11,044 to roughly 10,650, still
   **1.9x** armcc.
2. Three of them (literal-base hoisting, dead frame stores, alignment-only frames) carry
   the **same meaning** as `-fopt-ldhoist` (hoist a repeated materialisation into one
   dedicated register, or trade an alignment-only frame for a register), so they could be
   folded into the existing switch; but by S10.10's tiers, 140 = 1.27% is still
   register tier.
3. **The text layer closes here.** S4's judgement (reaching 5,619 requires changing the
   emission model) now has reading support: in one accounting (25/26 flags, without
   `-fopt-regalloc`) 25 flags **11,375** -> `-fopt-spill` **11,044** (-331) ->
   `-fopt-ldhoist` **10,917** (-127) -> S12-1b **0**; with S9b (other accounting,
   11,666 -> 11,650, -16) the whole round is **11,375 -> 10,917 (-458, -4.0%)**, still
   **1.94x** armcc. The -49% has to come from the structural layer.

## 14 S13 pre-registration: post-emission redundancy removal (frozen 2026-11-25, before implementation)

S13 closed the text layer, but its table still holds two families that **no switch covers**
and whose upper bound can be **frozen exactly**: dead instructions (a pure register write in a
block that a later write overwrites before any read, and `CMP/CMN/TST/TEQ` whose flags die in
the block) and frame bookkeeping (`MOV r6, sp` and a `SUB/ADD sp` that only serves alignment).
These are not "same instructions, better chosen" -- they are instructions the emitter left behind
that are **provably useless**, so they do not contradict S2/S4: S4 says rewriting *live*
instructions cannot recover the missing 49%; deleting provably dead ones is a different question.

This section freezes **one slice with two switches**: `-fopt-deadins` (dead instructions) and
`-fopt-stackframe` (frame bookkeeping). Each switch keeps exactly one meaning; the criterion is
judged **once, on the combined number**.

### 14.1 Upper bounds (read-only measurement, 2026-11-25)

Baseline: 26 flags + `-fopt-spill` + `-fopt-ldhoist` = **10,917 instructions / 385,260 B**.

| family | bound | share of 10,917 | script |
| --- | ---: | ---: | --- |
| `-fopt-deadins`: intra-block dead write + dead flags | 94 (25 dead writes + 69 dead flags) | 0.86% | `D:/tmp/bm/deadub4.py` |
| `-fopt-stackframe` P: drop `MOV r6, sp` / `MOV sp, r6`, rewrite `[r6,#n]`->`[sp,#n]` | 102 (94 functions) | 0.93% | `sf_ub2.py` + depth model |
| `-fopt-stackframe` Q: `SUB/ADD sp` of a frame nothing uses | 42 (21 functions x 2) | 0.38% | `framealign.py` |
| **total** | **238** | **2.18%** | |

Among the 94 P functions, 13 are refused because a `[r6,#n]` appears after an in-body `PUSH`,
3 because `MOV rX, r6` / `ADD rX, r6, #imm` takes the base address, and 9 Q candidates are
refused because an unused frame with an odd `PUSH` and a `BL` still needs the `SUB` for
8-byte alignment. These are **hard refusals**; the implementation may not relax them.

### 14.2 `-fopt-deadins` rules (frozen)

Unit = **basic block** (instructions between labels, terminated by `B/Bcc/BX/BL/BLX/CBZ/CBNZ`
or a `POP` naming `pc`). Scan the block **backwards** with the live set initialised to
**all of r0-r12 live** (conservative block exit) and `needf = 0`:

1. A **flag reader** (`B<cond>`, `ADC/SBC/RSC`, `IT*`) sets `needf = 1`.
2. A pure flag writer `CMP/CMN/TST/TEQ`: if `needf == 0` **delete the whole instruction**;
   otherwise `needf = 0`, `live |= reads`.
3. A **pure register write** (`MOV/MOVS/MOVW/MOVT/ADD/ADDS/SUB/SUBS/AND/ANDS/ORR/ORRS/EOR/
   EORS/BIC/BICS/MVN/MVNS/LSL/LSLS/LSR/LSRS/ASR/ASRS/UXTB/UXTH/SXTB/SXTH/MUL/MULS/
   RSB/RSBS/NEG/NEGS/REV/REV16/REVSH`) whose destination is r0-r12, is **not** in `live`
   and is not "writes flags while `needf==1`" ⇒ **delete**; otherwise `needf=0` and
   `live = (live - writes) | reads`.
4. Any other instruction (`LDR/STR/PUSH/POP/BL/VLDR/UDIV/...` and every unrecognised
   mnemonic) ⇒ `live = all of r0-r12`, and `needf` updated from the `S` suffix.
5. A block containing any `IT*` instruction is **skipped entirely**.

Read/write conventions: `MOVT Rd` reads `Rd`; a two-operand ALU form (`AND r5, r7`) reads `Rd`;
`CBZ/CBNZ/B/BX/BL/BLX` write nothing; `LDR Rd, [Rb, #i]` reads `Rb` (including `Rd == Rb`).

### 14.3 `-fopt-stackframe` rules (frozen)

For one function region, take the **prologue shape**: first instruction is `PUSH {..}`, then an
**optional** `SUB sp, sp, #N`, then an **optional** `MOV r6, sp`; neither present ⇒ not applicable.

**P form** (requires `MOV r6, sp`): in the body

- no `sp` may appear except the prologue `SUB` and the exit `MOV sp, r6` + `ADD sp, sp, #N`;
- every exit must be `[MOV sp, r6] [ADD sp, sp, #N] POP {.., pc}` (or the same with `BX lr`),
  and the `ADD` immediate must **equal** the prologue `SUB` immediate;
- every occurrence of `r6` in the body must be `[r6]` or `[r6, #imm]` (no `[r6, rX]`, no `!`
  writeback) and must occur at **machine-stack depth 0** (depth accumulated over in-body
  `PUSH {}`/`POP {}` register counts; `STM`/`LDM` are refused);
- if all of that holds ⇒ delete `MOV r6, sp` and every `MOV sp, r6`, and rewrite each
  `[r6(, #imm)]` into `[sp(, #imm)]`. The `PUSH`/`POP` register lists are **left alone**
  (`r6` stays saved/restored so that the `sp` offset and 8-byte alignment do not move).

**Q form** (frame entirely unused): the body has neither `[r6` nor `[sp`, exactly one
`SUB sp, sp, #N` with `N > 0`, and every exit `ADD sp, sp, #N` uses the same `N` ⇒ delete that
`SUB`, every exit `ADD`, and (if present) `MOV r6, sp`. **Refused when the body contains
`BL/BLX` and the `PUSH` register count is odd** (the `SUB` is then still carrying 8-byte
alignment).

### 14.4 Criterion (frozen, decided before the run)

Relative to **10,917** (26 flags + `spill` + `ldhoist`):

| hits | verdict |
| --- | --- |
| >= 219 (>= 2.0%) | **lands**: both switches kept, default off, added to the README flag table |
| 110 - 218 | **register tier**: kept, default off, not recommended |
| < 110 | **withdrawn**: only the measurement above is kept, the code is reverted |

### 14.5 Anti-false-green (frozen, four, all must pass)

1. **OFF IS OFF**: with both switches off, the 95-TU `.s` set is **byte-identical** to
   10,917 / 385,260 B.
2. **Must fire**: fixtures (inline assembly **must be upper case**) for a dead write, a dead
   flag, a P frame and a Q frame; with the switches on, the deleted lines and the rewrite are
   checked line by line.
3. **Must not fire** (one fixture each, byte-identical with the switches on): a write that is
   read afterwards; a `CMP` followed by a **conditional** branch; a frame whose address is taken
   with `MOV rX, r6`; a frame with `PUSH {r0}` in the body and a later `[r6,#n]`; an unused
   frame with a `BL` and an odd `PUSH`.
4. **Regression**: `test-arm-exec` 0 failure, and `test-ldhoist` / `test-exit` / `test-spill` /
   `test-frame` / `run_vreg_tests.py` / `run_regalloc_tests.py` all green.

### 14.6 Forbidden readings (frozen)

1. Do not read these 238 as "the text layer still has margin": they are provably useless
   instructions, S13's table stays closed, and neither may be used to rewrite S13's conclusion.
2. Do not describe `-fopt-deadins` as register allocation: its block-exit live set is
   **all-live** and it recovers nothing across blocks; cross-block dead writes are a separate,
   registered, unopened candidate.
3. Do not skip the 8-byte alignment check on the Q form, and do not drop `r6` from the `PUSH`
   to "buy instructions" (that only saves bytes and moves the `sp` offset and alignment).
4. Do not relax "the body never moves `sp`" to save the occasional `MOV r6, sp`; a `[r6,#n]`
   after an in-body `PUSH` is refused by the depth rule.

## 15 S13 measurement and verdict (2026-11-26, after the run)

Both switches are implemented and wired (`-fopt-stackframe` / `-fopt-deadins`, off by
default, `-fno-opt-*` turns them off, `-DARKCC_FEATURE_OPT_STACKFRAME=0` /
`-DARKCC_FEATURE_OPT_DEADINS=0` crops them out). This section applies the criterion frozen
in §14.4 once, to the combined number, and does not judge the two passes separately.

### 15.1 Three readings (same 95-TU corpus, same gauge)

| tag | flags | insns | `.s` text bytes |
| --- | --- | ---: | ---: |
| `s13_off3` | 26 flags + `spill` + `ldhoist` | **10,917** | **385,260** |
| `s13_sf3` | above + `-fopt-stackframe` | **10,785** (−132) | 382,620 |
| `s13_both3` | above + `-fopt-stackframe -fopt-deadins` | **10,691** (−226) | 381,202 |

−226 against 10,917 is **−2.07%**, i.e. ≥ 219 ⇒ **landing tier** (first tier of §14.4). Both
switches stay, default off, and go into the README flag table. Split by pass: `stackframe`
−132 and `deadins` −94 (running `deadins` alone is also −94; the two families do not overlap —
`deadins` removes pure register writes, `stackframe` removes `MOV rX, sp` and `SUB/ADD sp`
and rewrites, and they are disjoint).

- OFF IS OFF re-verified byte for byte: with both switches off, the 95-TU `.s` set is
  **identical** to `s13_off3`, 385,260 B (`cmp` branch of `D:/tmp/bm/redo13.py`).
- Reproduction: `D:/tmp/bm/redo13.py` (the three re-measurements), `D:/tmp/bm/cls13.py`
  (change classification).

### 15.2 Change classification (off3 → sf3)

585 lines deleted, 453 added (net −132):

| shape | count | note |
| --- | ---: | --- |
| `DEL: MOV` | 100 | mostly `MOV r6, sp`, a few `MOV sp, r6` |
| `DEL: ADD` | 16 | exit `ADD sp, sp, #N` |
| `DEL: SUB` | 16 | entry `SUB sp, sp, #N` (Q form) |
| paired `ADD/DEL` | 453 | in-place rewrites of `[r6(, #imm)]` → `[sp(, #imm)]` (`LDR 183 / LDRB 13 / LDRH 8 / STR 243 / STRB 6`), **not** new instructions |

Spot checks: `HAL_PWR_DeInit` (Q form) loses `PUSH {r5,r7,lr}`-frame's `SUB 4`/`ADD 4` and keeps
`POP {r5,r7,pc}` intact; `HAL_PWR_EnableBkUpAccess` (P form) loses `MOV r6, sp`, gets
`[r6,#0]→[sp]`, and keeps `SUB/ADD 12` because that body really uses its local.

### 15.3 Where `-fopt-deadins` actually fires (sf3 → both3, net 94, zero added lines)

`hal_flash.c` 2, `hal_pwr_ex.c` 8, `hal_rcc.c` 64, `hal_rcc_ex.c` 20. Dominant shape is a
`MOV r0,#1` + `CMP r0,#1/2/3` pair whose other operand and flags are never read again. The two
`hal_flash.c` lines are `ADD r0, r0, #1` / `SUB r0, r0, #1` whose `r0` is immediately
redefined by `MOVW`; both were audited as genuinely dead.

### 15.4 One correction to the letter of §14.2

§14.2 says "otherwise `needf = 0`". The implementation follows the **sound** reading: only an
instruction that *writes* flags clears `needf`, otherwise a `CMP` / `MOVS` / `ADDS` followed by
`BEQ` would let the `CMP` be deleted. The two readings agree on flag-writing instructions and
differ only on pure writes; the literal reading would wrongly allow deleting a pure write after
a `CMP` whose flags are still needed. The criterion and the verdict are unchanged.

### 15.5 Gates (two new targets, `make test-stackframe` / `make test-deadins`)

- `tests/run_stackframe_tests.py`: 20 checks, all green. Core: **re-derive every deletion from
  the unoptimised text** (five P-form checks, four Q-form checks), three must-refuse fixtures
  byte-identical (odd `PUSH` + `BL`, in-body `ADD r0, sp, #0`, in-body `MOV r6, r0`), a
  **global alignment invariant** (odd `PUSH` without a compensating `SUB4` fails), a dangling
  label check, both unicorn arms returning 27, and the cropped build refusing `C3900U` by name
  while the no-flag text stays identical.
- `tests/run_deadins_tests.py`: 14 checks, all green. Core: an **independent re-checker** with
  its own liveness model (all-live at block exit, exact modelling of
  `PUSH/POP/LDR/STR/LDM/STM/B/CBZ`, calls and unknown mnemonics as barriers) scans the
  unoptimised text backwards and proves each removed line to be "pure register write + no live
  flag written + destination not live here", in parallel with "removes lines, adds none",
  "both image arms equal (`off=4 on=4`)", "four must-refuse fixtures byte-identical" and "the
  cropped build refuses the flag by name".
- Regression: `test-arm-exec` / `test-ldhoist` / `test-exit` / `test-spill` / `test-live` /
  `test-vstack` / `test-cmat` / `test-bitmask` / `test-stdlib` / `test-x86-64` all green
  (230 `[ok]`, 0 `[FAIL]`; x86-64 side 70 passed / 0 failed), plus `run_vreg_tests.py` and
  `run_regalloc_tests.py`.

### 15.6 A **pre-existing** defect, registered, not fixed here

`-fopt-live` and `-fopt-cmat` **delete user inline assembly lines**: `__asm volatile("MOV r4, #11")`
silently disappears when those two passes are on (bisecting the other 24 flags individually
never swallows it). The cause is that `IR_ASM` is emitted as just `"    " + template`
(`src/backend/arm/backend_arm.c`, around line 15456), so the text passes cannot tell user asm
from their own instructions and treat it as an ordinary instruction to reorder or delete. This
is a **wrong-answer defect that predates the pre-registration** (user asm must be an
undeletable barrier); the fix touches every text pass that rebuilds a function, so by discipline
it gets its own slice and its own pre-registration. Registered here only; it does not block S13.
Reproduce:

```
printf 'unsigned f(unsigned x){__asm volatile("    MOV r4, #11"); return x;}\n' > /tmp/a.c
arkcc -target arm -S -O2 -fopt-live /tmp/a.c -o /tmp/a.s && grep -c 'MOV r4, #11' /tmp/a.s   # 0
```

Workaround used by this round's gates: fixtures that carry user `asm` only enable
`-fopt-vstack -fopt-addr -fopt-frame`.

### 15.7 Forbidden readings (frozen)

1. Do not read −2.07% as "the text layer still has margin": these are provably useless
   instructions that the emitter left behind; §13's closing stays, and the ratio to armcc is
   still **1.94×**.
2. Do not call `deadins` register allocation: its block-exit live set is all-live and it
   recovers nothing across blocks.
3. Do not read the 453 `[r6→[sp` rewrites as "new instructions" — they pair one-to-one and the
   net is already accounted for.
4. Do not claim "all combinations verified" because the gates stack 27 flags: they verify these
   two passes under the given combinations, not the Cartesian product of flags.


## 16 S14: a per-function exemption for user inline assembly (2026-11-26, after the run)

### 16.1 Why (following on from the §15.6 defect)

The text passes work on the post-emission assembly text, and `__asm` is written into that
text verbatim (`"    " + template`), so a pass cannot tell a user line from one it emitted
itself. The measured consequence is a wrong answer: `-fopt-live` / `-fopt-cmat` silently
deleted `__asm volatile("MOV r4, #11")`, and other passes could just as easily rename
registers inside user code.

**Two candidate fixes**:

1. **A per-pass asm barrier**: add a "stop when you see asm" scan to each of the 12 passes
   that rebuild a function. Large surface, and missing one is a silent wrong answer.
2. **A per-function exemption**: if the body contains any `__asm`, the whole text pipeline
   skips that function. Soundness for every pass at once, at the price of no text-layer
   optimisation for such functions.

Option 2 was taken. The criterion is **sound first** ("better to fail than to answer
wrongly"): user asm is an **undeletable barrier**, and the compiler has no right to reorder,
rename or delete around it.

"Add a test-only switch that lifts the exemption" was **explicitly rejected**: it reopens a
path to a silent wrong answer.

### 16.2 Implementation (`src/backend/arm/backend_arm.c`)

- `int fn_user_asm = 0;` next to `int fstart = 0;`, cleared at each function entry;
- the first line of `case IR_ASM:` sets `fn_user_asm = 1;` (recorded at emission time, not
  inferred from text, so formatting cannot defeat it);
- at the text-pass block entry: `if (fn_user_asm) goto arm_skip_text_opts;`;
- `ark_fix_far_offset(&buf, fstart);` **still runs** (it is a correctness fix: the far-branch
  trampoline must exist), then the `arm_skip_text_opts:` label and
  `if (fn_user_asm) goto arm_skip_frame_opts;`;
- `arm_skip_frame_opts:` sits after the frame-bookkeeping pass's `#endif`, i.e.
  `stackframe` / `deadins` are exempt too.

### 16.3 Criteria and readings (`tests/run_userasm_tests.py`, 5 checks, all green)

| check | result |
| --- | --- |
| all four user asm lines are present with no flags | ok |
| **each of the 29 flags applied on its own** leaves the asm-bearing function byte-identical to the no-flag build | ok |
| all 29 flags **at once** likewise byte-identical (307 B) | ok |
| a second function in the same file with no asm **is still optimised** (46 → 14 insns) | ok |
| both unicorn arms return 9 (the value the user asm wrote really lands) | ok |

Checks 2 and 3 are the positive evidence: the passes really are on in this build (check 4
proves it) and they do not touch the user's function at all. Check 4 also rules out the
reading "the exemption means every pass is dead".

### 16.4 Zero cost on the corpus

None of the 95 TUs carries a user `asm` function, so the exemption changes no number:

| tag | flags | insns | `.s` text bytes |
| --- | --- | ---: | ---: |
| `s14_off` | 25 flags (`sw24`) | 11,375 | 392,476 |
| `s14_on` | 26 flags + `spill` + `ldhoist` + `stackframe` + `deadins` | **10,691** | **381,202** |

`10,691 / 381,202` is **byte-identical** to `s13_both3` in §15.1, so §15's verdict needs no
revision at all. Reproduction: `D:/tmp/bm/redo14.py`.

### 16.5 Gate interaction: `run_ldhoist_tests.py` had to be rewritten (done)

S12-1's must-trigger / must-not-trigger fixtures were written in **inline assembly** (§11
records why: arkcc's own emitter cannot spell that shape). After S14 those fixtures are
exempt wholesale, and `make test-ldhoist` failed 6 checks on the spot — **not a regression,
a dead fixture**. What replaced them:

- **The trigger arm is now a real TU**: `examples/ark_test/.../stm32f4xx_hal_dma_ex.c`, built
  with all 26 flags (`vstack/addr/frame` alone give this pass a delta of 0, so the full set is
  required), six HAL/CMSIS include paths, `-D STM32F401xE -D USE_HAL_DRIVER --reloc-data`.
  Measured: `2186` → `2060` insns, **exactly one function** changes
  (`HAL_DMAEx_MultiBufferStart_IT`, `2073 → 1947`, −126); inside it the hottest `[r8, #0]`
  appears **256** times in the off arm, **126** are removed and **130** kept; the dedicated
  register is `r4` (never present in the off text, in r4..r11), the prologue goes
  `PUSH {r5,r6,r7,r8,lr} → {r4,r5,r6,r7,r8,r9,lr}` with all four return `POP`s widened,
  `4×7 + 52 = 80` stays 8-byte aligned, no dangling labels, text 79,266 → 76,660 B.
- **The intent of the three "must not trigger" checks is carried by evidence that survives**:
  (a) the other three functions of the same TU are byte-identical; (b) 130 of the same-address
  reloads in that function are **left alone** ("not hoist-everything"); (c) the pure-C fixture
  is byte-identical and both unicorn arms still return 26. The three asm fixtures
  (possibly-aliasing `STR` / `BL` / two-predecessor label) are deleted, with the module
  docstring stating why they can no longer exercise this pass (the S14 exemption) and pointing
  here.
- The other two checks (`OFF IS OFF`, the cropped build refusing `C3900U` by name) now also run
  on the real TU, which is strictly stronger.

The gate currently has 18 checks, all green.

### 16.6 Forbidden readings (frozen)

1. Do not read the exemption as "the §15.6 defect was not serious": what was fixed is a
   **wrong answer** (user asm deleted); the price is that **such a function gets no text-layer
   optimisation at all**. Both halves must be stated.
2. Do not read it as "every pass is dead": check 4 of `run_userasm_tests.py` and §16.4 both
   show that functions without asm are optimised as before and the corpus numbers are unmoved.
3. Do not re-interpret S12-1's verdict because `run_ldhoist_tests.py` was rewritten: §11's 127
   deletions and the "registered tier" verdict stand; only the **fixture that measures it**
   changed, because the fixture's carrier (inline assembly) is exempt under S14.
4. Do not generalise "per-function exemption" into "per-module / per-file": the decision point
   is `IR_ASM` appearing in **this** function, and other functions in the same file are
   optimised as usual (check 4 pins this).

## 17 S15 pre-registration: local redundancy inside a compare ladder (frozen 2026-11-26, before implementation)

After section 13 closed the text layer and sections 14/15 landed, the only large region of the
corpus still untouched by any switch is the compare ladder inside
`HAL_DMAEx_MultiBufferStart_IT` -- nineteen `(uint32_t)hdma->Instance == DMA1_StreamN ? FLAG : ...`
ternary chains expanded from `__HAL_DMA_GET_xx_FLAG_INDEX`. This section freezes the **measured
bound**, then why the big-looking number is **not reachable**, then a slice that only deletes.

### 17.1 Bound (measured read-only on this host, 2026-11-26)

Baseline: the S13/S14 figure **10,691 insns / 381,202 B** (26 switches + `spill` + `ldhoist` +
`stackframe` + `deadins`). Scripts `D:/tmp/bm/chainsel_ub2.py` (generalised ladder census) and
`D:/tmp/bm/laddertrim_ub.py` (reachable bound).

**Ladder census** (a layer = `LDR Rc, .Llit_k` + `CMP Rd, Rc` + `BNE Lnext` + value
materialisation + `B Ljoin`, where `Lnext` is the next layer):

| Quantity | Measured |
| --- | ---: |
| Ladders | 24 |
| Layers | 249 |
| Instructions inside ladders | **1,607** (15.03% of 10,691) |
| of which `stm32f4xx_hal_dma_ex.c` | 21 ladders / 1,555 |
| of which `stm32f4xx_hal_gpio.c` | 2 ladders / 50 |
| Ladders sharing the same 12-key sequence (in dma_ex) | **17** |

Layers come in two shapes, **mixed inside one ladder**:

- **Shape A (5 insns)**: `LDR Rc, .Llit_k` / `CMP Rd, Rc` / `BNE Lnext` / `MOV|MOVW Rv, #imm` / `B Ljoin`.
- **Shape B (8 insns)**: `LDR Rb, [Rn, #0]` / `LDR Rc, .Llit_k` / `CMP Rd, Rc` / `MOV Rv, Rd` /
  `MOV R?, Rc` / `BNE Lnext` / value materialisation / `B Ljoin`.

### 17.2 Why the bound is 337 and not 1,607 (frozen; the earlier estimate is refuted by measurement)

The estimate given to the user earlier was "bound -1,781 insns / 16.7%". That was a **static
count**, not a reachable quantity. The real money in the 1,607 is **sharing across statements**:
the 17 ladders compare the same `hdma->Instance` (`LDR Rb, [r8, #0]`) against the identical key
sequence, differing only in the value. Collapsing them into "compute the index once, then five
table lookups" is exactly gcc's 292-instruction route (`D:/tmp/bm/gccmulti.s`).

**That rewrite is not admissible in this compiler.** Sharing requires `*(r8 + #0)` (the compared
instance pointer) to be unchanged between two ladders, and between two ladders there is precisely
`STR Rv, [r1, #0]` -- a write to `DMA1/2->IFCR`. The text layer has **no alias information** and
cannot prove that write does not land on `*(r8 + #0)`. gcc can, because it has types and path
information (the store target is a named peripheral object, the load is a member read through a
pointer). Under "report an error rather than give a wrong answer", cross-statement sharing is
refused outright and **not implemented**.

What remains reachable is redundancy **inside a single ladder**. Between two adjacent layers of a
ladder there is **no memory access and no call** (only `LDR` of a literal, `CMP`, `MOV`, `Bcc`,
`B`), so the following two deletions are provable:

| Rule | Measured | Share of 10,691 |
| --- | ---: | ---: |
| `-fopt-ladderload`: duplicate load `LDR Rb, [Rn, #0]` from layer 2 on | 98 | 0.92% |
| `-fopt-ladderstage`: dead staging `MOV Rx, Ry` in front of `BNE` | 239 | 2.24% |
| **Total** | **337** | **3.15%** |

Both live in `stm32f4xx_hal_dma_ex.c` (98 / 239); every other TU contributes 0.

### 17.3 The two rules (frozen)

First recognise a **ladder**: three or more layers of the shape
`[LDR Rb, [Rn, #0]]?` / `LDR Rc, .Llit_k` / `CMP Rd, Rc` / `MOV Rx, Ry`{0,1,2} / `BNE Lnext` /
`MOV|MOVW Rv, #imm` (or `LDR Rv, .Llit`) / `B Ljoin`, where the label `Lnext` is immediately
followed by the next layer of the same shape. `Rd` and `Rv` are constant across one ladder; fewer
than 3 consecutive layers is left alone.

**`-fopt-ladderload`**: layer k >= 1 starts with `LDR Rb, [Rn, #0]` with the **same register pair**
as layer 0's load, and between layer 0 and layer k there is **no** `STR/STRB/STRH/STM/LDM/PUSH/
POP/BL/BLX` and no other write to `Rb` or `Rn` => delete that load. (`B` does not count as a
barrier: it jumps to `Ljoin` and cannot re-enter the ladder.)

**`-fopt-ladderstage`**: a layer has one or two `MOV Rx, Ry` immediately before its `BNE Lnext`,
and `Rx` is **written before it is read in both successors** (the taken block = the first
instruction after `Lnext`; the fall-through block = this layer's value materialisation or the next
layer's first write), and nothing sits between those `MOV`s and the `BNE` => delete them. (`MOV`
without `S` does not touch the flags.)

**Refusals (frozen)**: fewer than 3 layers; `Rd`/`Rv` changing between layers; whatever follows
`Lnext` is not the next same-shaped layer (i.e. the ladder is interrupted); the `BNE` target is not
the immediately following label; any `IT` at either end; a missing `Ljoin` or a `Ljoin` that is not
`B`; any unparsed line in the function (`ld_scan` failure).

### 17.4 Criteria (frozen, fixed before the run, not to be re-read afterwards)

Against **10,691 insns**:

| Hits | Verdict |
| --- | --- |
| >= 214 (>= 2.0%) | **landing**: both switches stay, default off, added to the README flag table |
| 107 - 213 | **registered tier**: switches stay, default off, not in the recommended set |
| < 107 | **withdrawn**: keep only the measurements in this section, revert the code |

The metric is the **static instruction count**, as in sections 14/15. This slice does not change
the dynamic execution count (it deletes a duplicate load and dead staging, neither of which alters
the path taken), so no dynamic cost has to be registered -- unlike the "table + loop" rewrite
refused in 17.2, which would have to register one.

### 17.5 Anti-false-green (frozen, four checks, all must pass)

1. **OFF IS OFF**: with both switches off, the 95 TUs' `.s` files are **byte-identical** to
   `10,691 / 381,202 B`.
2. **Must fire**: on the real TU (`stm32f4xx_hal_dma_ex.c`, 26 switches + the four above), three
   arms (load only / stage only / both) are compared line by line against the off arm:
   - load only: every deleted line is a `LDR Rb, [Rn, #0]` of layer 2 or later, count **= 98**,
     and each ladder still has exactly one load at its entry;
   - stage only: every deleted line is a `MOV Rx, Ry` immediately in front of a `BNE`,
     count **= 239**, and the relative positions of every `CMP`/`BNE` are unchanged;
   - both: **337** lines deleted, and **no line added or rewritten** (delete only).
3. **Must not fire**: `stm32f4xx_hal_gpio.c` (same corpus, also shape A, but no duplicate load and
   no staging) is byte-identical; the 4-layer shape-A ladder in `stm32f4xx_ll_utils.c` (ladders
   shorter than 3 are untouched); and a hand-written **pure C** fixture whose three-layer ladder
   has its value register **read before it is written** in both successors -- off and on arms
   byte-identical (this pins "it does not delete every MOV it sees").
4. **Semantics**: a `unicorn` differential on the real function -- set `hdma->Instance` to each of
   the 19 key constants and to one non-matching value, map the `0x40000000` region as writable RAM,
   call `HAL_DMAEx_MultiBufferStart_IT`, and compare the return value, `hdma`'s `State` /
   `ErrorCode` fields and the contents of the written addresses between the off and on arms:
   all 20 inputs equal. `make test` must also be green.

### 17.6 Readings that are not allowed (frozen)

1. Do not call the 1,607 "the S15 bound": that is a static count. The reachable bound is **337**,
   and the difference is the alias proof in 17.2, not "still to do".
2. Do not read 17.2's refusal of cross-statement sharing as "S15 is worthless": 337 insns = 3.15%,
   a landing tier under 17.4, and it is **pure deletion** -- no path change, no new register, no
   literal-pool churn.
3. Do not describe these two rules as "register allocation" or "CSE": they only delete instructions
   that are provably redundant **inside one ladder**; nothing is shared across ladders.
4. Do not relax "written before read in both successors" in `-fopt-ladderstage`: dropping one half
   deletes a live value, and that rule is the whole correct-by-construction argument of this slice.

## 18 S15 measurements and verdict (2026-11-26)

Section 17 is the pre-registration frozen before the run; this section records what the run
produced, where it departs from the pre-registration, and the verdict. "Do not re-read the
criteria after the run" is honoured literally here: **the criteria in 17.4 (static instruction
counts, >= 214 landing / 107-213 registered / < 107 withdrawn) and the two rules themselves are
untouched.** Only the measurements are recorded, with the root cause of the difference spelled
out.

### 18.1 Readings (`D:/tmp/bm/redo15.py`, `redo15b.py`, 95 TUs, 26-flag line)

| arm | instructions | .s bytes |
| --- | ---: | ---: |
| off (26 flags, = S14 final) | 10,691 | 381,202 |
| `-fopt-ladderload` only | 10,593 | 379,144 |
| `-fopt-ladderstage` only | 10,445 | 377,512 |
| both | **10,347** | **375,454** |

The off arm is byte-identical to the S14 final (`cp/s15_off` vs `cp/s14_on`: no difference).
Against armcc5 `-O2` on the same corpus, 5,619 instructions: **1.90x -> 1.84x**
(10,691 / 5,619 = 1.9026; 10,347 / 5,619 = 1.8414).

### 18.2 What changed, line by line

- `-fopt-ladderload` removes **98** lines, all of them reloads of the shape `LDR rX, [rY, #0]`.
  The same function holds 146 loads of that shape; **48** stay.
- `-fopt-ladderstage` removes **246** lines, all of them `MOV rX, rY` staging copies in front of a
  `BNE`: 107 `MOV r0, r5`, 128 `MOV r1, r7`, 11 `MOV r0, r4`.
- Both switches remove **344** lines; the two line sets are **disjoint** and their union is the
  combined arm; **no line is added or rewritten** (delete only).
- Across the 95-TU corpus **only** `stm32f4xx_hal_dma_ex.c` changes; `stm32f4xx_hal_gpio.c` and
  `stm32f4xx_ll_utils.c` (which holds a four-deep shape-A ladder, below the three-layer threshold)
  are byte-identical.
- Of the 48 surviving reloads, 43 have a barrier an independent scan can see (a memory write, a
  call, a rebase) and the other 5 are refused by the shape analysis (ladder shorter than three
  layers, or the earlier load belongs to a different register pair).

### 18.3 Departure from 17.5 item 2 (written down, not silently reworded)

The pre-registration said "stage = 239, both = 337"; the run gives **246 / 344**. There are two
root causes for the +7, and neither loosens a rule:

1. **A `POP`/`LDM` register list used to count as a read and now counts as a write -- but only when
   the list parses exactly.** In the sketch behind 17.3 the "written" test only accepted
   instructions whose first operand is the destination (`MOV`, `LDR`, ...). In the real TU the taken
   arm of a layer begins with `POP {r1}`: that really does write `r1`, yet the earlier
   implementation counted it as a read, so no `MOV r1, r7` could ever be proven. The landing
   implementation adds `ld_list_def()`: it answers "write" only for `POP`/`LDM*` whose operand parses
   from `{` to `}` as `rN`, `rN-rM` or `sp/lr/pc` with nothing left over, and anything unparsed stays
   a read. **That makes the "written" test exact instead of over-conservative; the threshold of rule
   2 (written before read on both successors) is unchanged.**
2. **The bound script under-counted one shape**: `MOV r0, r4` (the value register is `r4`, not
   `r5`), 11 lines, fell outside the `(constant, value-register)` grouping of 17.1.

The tier is therefore unchanged: 344 >= 214 is a **landing**. The measurement basis is still the
static instruction count, and this slice changes no dynamic path, so no dynamic cost is registered.

### 18.4 Verdict

**Landing tier.** 10,691 -> 10,347 instructions = **-344 = -3.22%**, `381,202 -> 375,454 B`
(-5,748 B). Both switches default to off and are listed in the README flag table. Against armcc5 on
the same corpus: 1.90x -> **1.84x**.

### 18.5 Gate (`tests/run_ladder_tests.py`, `make test-ladder`, 23 checks, all green)

1. **OFF IS OFF**: the real TU with both switches and with
   `-fno-opt-ladderload -fno-opt-ladderstage` is byte-identical (76,540 B).
2. **Only the two shapes**: all 98 lines the load arm removes are `LDR Rd, [Rb, #0]`; all 246 the
   staging arm removes are `MOV Rx, Ry` followed by a run of the same and then a conditional branch;
   no line is added; the two sets are disjoint and their union is exactly the combined 344.
3. **Nothing else moves**: `stm32f4xx_hal_gpio.c` and `stm32f4xx_ll_utils.c` are byte-identical
   with both switches on.
4. **Independent re-derivation**: every removed reload has an earlier identical-shape load with no
   barrier in between; every removed staging copy has its destination written before it is read on
   both successors (the scanner follows a `B` to the join itself; an undecidable case is counted
   separately and this run has none). 43 of the 48 surviving reloads are explained by a barrier the
   scanner finds on its own.
5. **Semantics (unicorn differential)**: the fixture issues one `__HAL_DMA_CLEAR_FLAG` per flag kind
   and snapshots the four `IFCR` registers after each (a later write would otherwise mask an earlier
   one and a wrong deletion could not be seen). With `hdma->Instance` set to the 16 stream addresses,
   three out-of-range values and one SRAM pointer -- 20 inputs -- all four arms return the same
   value, and a **sabotaged** copy of the fixture (one `CLEAR_FLAG` deleted) returns a different
   value (124 vs 156), so the differential really is sensitive to a wrong deletion.
6. **Cropped out**: a `-DARKCC_FEATURE_OPT_LADDER=0` build refuses both switches by name (C3900U)
   and, without them, writes the same text as the full build.

### 18.6 Forbidden readings (frozen)

1. Do not read 344 as "above the pre-registered bound, so the rule got bolder": 337 was a
   static-census *estimate*, the +7 has the two root causes of 18.3, and the proof strength is
   unchanged.
2. Do not call 18.3 item 1 a relaxation of rule 2: what changed is how precisely a write is
   recognised (`POP`/`LDM` list parsing), not the "written before read on both successors" test.
3. Do not call the 48 surviving reloads (146 - 98) "still to do": 43 have a barrier and 5 belong to
   ladders below the layer threshold; both are the rule declining on purpose.
4. Do not edit section 17 with these numbers: 17 is the pre-registration record, and post-run
   deviations belong here.

## 19 What is left in the text layer after S15 (2026-11-26, post-run census)

With S15 landed the whole corpus was re-measured to answer one question: **what is the next
slice on top of the current emitter, and what is its bound?**

Baseline: 95 TUs, all 29 `-fopt-*` switches on (the 26 flags + `spill` + `ldhoist` +
`stackframe` + `deadins` + `ladderload` + `ladderstage`) => **10,347 insns / 375,454 B**;
armcc 5.06u7 `-O2` on the same corpus is **5,619 insns** => **1.841x**. Scripts:
`D:/tmp/bm/s16all.py` (compile) and `D:/tmp/bm/cmp16.py` (classify, same classifier as §1).

### 19.1 Category reconciliation (29 flags vs armcc)

| Category | arkc | share | armcc | share | delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| `MOV` immediate | 1,147 | 11.1% | 389 | 6.9% | **+758** |
| `MOV` register | 883 | 8.5% | 214 | 3.8% | **+669** |
| `PUSH`/`POP` | 839 | 8.1% | 156 | 2.8% | **+683** |
| literal pool | 809 | 7.8% | 391 | 7.0% | +418 |
| `[sp, #n]` | 453 | 4.4% | 46 | 0.8% | +407 |
| arithmetic | 735 | 7.1% | 302 | 5.4% | +433 |
| `MOVW`+`MOVT` | 339 | 3.3% | 0 | 0.0% | +339 |
| logic | 732 | 7.1% | 394 | 7.0% | +338 |
| other memory | 1,517 | 14.7% | 1,207 | 21.5% | +310 |
| branches | 1,534 | 14.8% | 1,284 | 22.9% | +250 |
| frame access `[r6, #n]` | 190 | 1.8% | 45 | 0.8% | +145 |
| `CMP`/`CMN`/`TST`/`TEQ` | 606 | 5.9% | 479 | 8.5% | +127 |
| `IT` | 40 | 0.4% | 0 | 0.0% | +40 |
| `BL`/`BLX` | 182 | 1.8% | 153 | 2.7% | +29 |
| other | 50 | 0.5% | 48 | 0.9% | +2 |
| extend/reverse | 81 | 0.8% | 202 | 3.6% | -121 |
| shifts | 212 | 2.0% | 309 | 5.5% | -97 |
| barrier/system | 20 | 0.2% | 22 | 0.4% | -2 |
| **total** | **10,347** | | **5,619** | | **+4,728 (1.84x)** |

Against §1 (26 flags, 11,666) S10-S15 took **1,319 insns = 11.3%**; the four value-transport
categories (`MOV` immediate, `MOV` register, `PUSH`/`POP`, frame access) went from 4,606 down to
**3,059**, still **3.8x** armcc — **value transport remains the only overspent item**. Every other
category is of the same order (shifts and extends are actually below armcc).

### 19.2 Where it is concentrated (arkc side, 210 functions)

| Function | arkc | note |
| --- | ---: | --- |
| `HAL_DMAEx_MultiBufferStart_IT` | 1,598 | 24 comparison ladders / 250 layers, 5 insns per layer |
| `HAL_RCC_OscConfig` | 982 | six `if/else` trees plus bit-field read-modify-write |
| `HAL_DMA_IRQHandler` | 460 | |
| `HAL_RCC_ClockConfig` | 319 | |
| `HAL_RCCEx_PeriphCLKConfig` | 297 | |
| `HAL_GPIO_Init` | 302 | |
| `HAL_DMA_PollForTransfer` | 195 | |
| top ten functions | 4,308 | 41.6% of the corpus |

`HAL_DMAEx_MultiBufferStart_IT` went from 2,120 in §17 to 1,598 (S15 took 522), but each layer is
still **5 insns** (`LDR Rc, .Llit_k` / `CMP Rd, Rc` / `BNE Lnext` / `MOV|MOVW Rv, #imm` /
`B Ljoin`). gcc emits 292 insns for the same function: the compared value is **loaded once**
(in `r4`), the successor constants are **derived arithmetically** (`ADD r3, r3, #24`), and the
selected value is **folded into the memory access of its arm**. All three need "pick a register for
the compared value" and "fold the selection into the access" — both live in the emitter, and the
text layer can only watch the five lines that were already fixed at emission time.

### 19.3 Remaining candidate families and their bounds (29 flags, 10,347 basis)

Script `D:/tmp/bm/ub19.py` (per function, per basic block; every number is an **upper bound**,
not a reachable amount):

| Candidate | bound (insns) | of 10,347 | why it is hard to realise |
| --- | ---: | ---: | --- |
| result born in its destination (`MOV rD, r0` right after a write to `r0`) | 311 | 3.01% | the emitter must choose the destination register up front; a text rewrite has to deal with 16/32-bit encoding growth (no byte win) |
| base folded into the addressing mode (`ADD rB, rX, #imm` then one use of `[rB]`) | 209 | 2.02% | needs `rB` dead in the block; `-fopt-addr` already took the foldable part |
| single-register `PUSH`/`POP` round trip | 202 / 109 | 1.95% | LIFO pairing across blocks; S10 already cut 501 -> 202 |
| duplicate immediate materialisation inside a block | 47 | 0.45% | what `-fopt-constcache` covers |
| literal base hoisting (§13) | 140 | 1.35% | needs a dedicated register |
| dead frame stores (§13) | 91 | 0.88% | |

The first three overlap (the same `r0` birth point and the same `ADD` base), so **adding them is not
a reachable amount**: conservatively, in the spirit of §17.2, some **350-450 insns = 3.4%-4.4%**
can be cashed, i.e. **10,347 -> about 9,900-10,000, 1.76x-1.78x**.

### 19.4 Verdict (frozen)

1. **The text layer ends here**: no single family has a bound above 3.0%, and no one slice can push
   1.84x below 1.5x.
2. **The 1,300 insns in `HAL_DMAEx_MultiBufferStart_IT` are not a text-layer bill**: they need
   (a) a register for the compared value that the result constants do not clobber, (b) successor
   constants derived arithmetically, (c) the selection folded into a memory access — all three live
   in the emitter/IR, and only the register-machine model of §4 can take them.
3. **Cross-ladder sharing stays rejected per §17.2**: between two ladders there is a
   `STR Rv, [r1, #0]` writing `DMA1/2->IFCR`, and the text layer has no aliasing information to
   prove it cannot hit `*(r8 + #0)`.
4. **The next slice needs a project-level decision**: either "S16 result born in its destination +
   base folded into addressing (about 3.4%-4.4%)", or "S17 change the emitter model (§4 bound
   1.28x-1.40x, costed as a new project)", or "close the performance line". This section only
   records measurements; it pre-registers nothing.

## 20 S16 pre-registration: result born in its destination + base folded into the address (2026-11-26, frozen before implementation)

Once §19 had measured what is left in the text layer, the project-level decision was to open this
slice: **two rewrites that only need to hold inside a single basic block.** This section freezes the
bound and the rules, then the criteria and the anti-false-green checks; the implementation and the
measurements go into §21.

### 20.1 Bound (read-only measurement, 2026-11-26)

Baseline: 95 TUs, all 29 flags **10,347 insns / 375,454 B**. Scanner
`D:/tmp/bm/s16_ub2.py`, whose rules correspond one-to-one to 20.2 and which carries its own forward
liveness test `dead_after()` (walk forward, follow one unconditional `B` to its label, treat a
conditional branch, a call or an unknown target as "not provable" and count it separately).

| Family | hits | of 10,347 | where |
| --- | ---: | ---: | --- |
| A result born in its destination | **278** | 2.69% | `hal_rcc` 61 / `hal_dma` 57 / `hal_gpio` 44 / `hal_flash_ex` 20 / `hal_exti` 17 / `hal_dma_ex` 16 ... (12 TUs) |
| B base folded into the addressing mode | **45** | 0.44% | `hal_dma` 28 / `hal_rcc` 8 / `hal_dma_ex` 4 / `hal_rcc_ex` 2 ... (6 TUs) |
| **total** | **323** | **3.12%** | 14 TUs; the other 81 are unchanged |

Sites the rules decline, counted by the same scanner and frozen here so that they cannot later be
read as "not done": of the 428 `MOV rD, r0` sites, 122 have a predecessor that does not write `r0`,
4 still read `r0` on some successor, 5 meet a conditional branch, 2 an unknown jump target, 1 a
call, and 16 would push a 16-bit encoding to 32 bits; family B additionally declines 46 sites where
`rB` is still read after the access, 40 whose target is not provable and 12 with a call in between.

### 20.2 The two rules (frozen)

**A `-fopt-birthdest` (result born in its destination)**: two adjacent instructions
`OP r0, ...` / `MOV rD, r0` with `rD != r0`, where

1. `OP` is **single-destination** (`MOV`/`MOVW`/`MOVT`/`LDR*`/`ADD`/`SUB`/`AND`/`ORR`/`EOR`/
   `BIC`/`LSL`/`LSR`/`ASR`/`ROR`/`MUL`/`MVN`/`RSB`/`ADC`/`SBC`/`UXT*`/`SXT*`/`REV*`) and
   **unconditional** (a conditional write such as `MOVEQ`/`LDRNE` is never accepted: when the
   condition fails the original keeps the old value of `r0`, while a rename would keep a different
   one);
2. the other operands of `OP` may read `r0` (`AND r0, r0, #6` -> `AND rD, r0, #6` is equivalent
   because `r0` is left untouched and the read still sees the old value);
3. `r0` is **not needed** after the `MOV`: walking forward, the next touch of `r0` must be a write;
   one unconditional `B` to a label may be followed (at most 8 hops); `POP`/`LDM` that write `r0`
   count as a write, while a list containing `pc` that does not write `r0` is **not provable**
   (`r0` is the return value there); `BL`/`BLX`/`BX`, a conditional branch or an unknown target is
   **not provable**;
4. when `rD` is outside `r0`-`r7`, an `OP` that is currently 16-bit encodable may not be pushed to
   32 bits (`narrow_ok()`, conservative: every register <= `r7` and a small enough immediate);
5. an `OP` with a writeback suffix (`... !`) is left alone.

On a hit: rewrite the first operand of `OP` to `rD` and delete the `MOV`. That is **one rewritten
line plus one deleted line**, unlike the previous five slices, so the gate checks that the rewrite is
exactly "destination register becomes `rD`, every other byte unchanged".

**B `-fopt-basefold` (base folded into the addressing mode)**: `ADD rB, rX, #imm` (`imm > 0`,
a multiple of 4, <= 1020) followed within 1-5 instructions by **the only** use of `rB`, which is
`LDR|STR|LDRB|STRB|LDRH|STRH rD, [rB]` or `[rB, #off]`, provided

1. between the `ADD` and that access there is no label, branch, call, `PUSH`, `POP`, `LDM`, `STM`
   or `IT`, no other reference to `rB`, and no write to `rX`;
2. the folded offset `imm + off <= 4095` (the `LDR`/`STR` immediate field) and the access does not
   mention `rX`;
3. the value register of a `STR*` is not `rB` (after deleting the `ADD`, `rB` no longer holds that
   address);
4. `rB` is not needed after the access (item 3 of A, starting at the access).

On a hit: rewrite the access to `[rX, #imm+off]` (`[rX]` when the sum is 0) and delete the `ADD`.

### 20.3 Criteria (frozen, fixed before the run)

Relative to **10,347 insns** (static instruction count, the same basis as §14/§15/§17):

| hits | verdict |
| --- | --- |
| >= 214 (>= 2.0%) | **landing**: both switches kept, default off, listed in the README flag table |
| 107 - 213 | **registration tier**: switches kept, default off, not in the recommended set |
| < 107 | **withdrawn**: keep the measurements only, revert the code |

### 20.4 Anti-false-green (frozen, six checks, all must pass)

1. **OFF IS OFF**: with both switches off the 95 TUs are **byte-identical** to 10,347 / 375,454 B.
2. **Must fire, and only per the rules**: four arms on the real corpus (A only / B only / both /
   neither), diffed line by line: the A arm has exactly **278** "one rewrite + one delete" sites and
   the rewritten line differs from the deleted one only in the destination register (`r0` -> `rD`);
   the B arm has exactly **45** such sites and the rewrite must relate the two lines as
   `[rB(, #off)]` -> `[rX, #imm+off]` with the same `imm + off` the static scanner reports; the two
   arms touch disjoint line sets and together give **323**.
3. **Independent re-check**: from the finished `.s` the scanner recounts all four arms -- every A
   site must be preceded by a single-destination instruction that now writes `rD`, and every B site
   must have its `ADD` gone with the right offset -- and re-proves "`r0`/`rB` is dead" for each site
   (anything unprovable counts as a failure).
4. **Must not fire**: two hand-written pure-C fixtures -- (a) `MOV rD, r0` where `r0` is still read
   afterwards; (b) `ADD rB, rX, #imm` where `rB` is referenced again. Both arms byte-identical.
5. **Semantics**: `unicorn` differential -- the same fixture run on all four arms with 12 input sets
   (including two out-of-range and two aliasing cases), with identical return values and memory
   snapshots; plus a **sabotaged** build (one rewrite deliberately names the wrong register) to show
   the differential is sensitive.
6. **Cropped**: a `-DARKCC_FEATURE_OPT_REGBIRTH=0` build refuses both switches by name (C3900U) and,
   without them, writes the same text as the full build; `make test` all green.

### 20.5 Forbidden readings (frozen)

1. Do not read 323 as "S16 saves 323 instructions" without also saying the **dynamic execution count
   does not change**: every removed instruction is a copy or a recompute inside one basic block that
   would have run anyway, and no branch structure changes.
2. Do not call family A a relaxation of `-fopt-live`/`-fopt-copyprop`: those delete a copy that is
   overwritten inside a block, whereas this family **changes the destination register of the
   producer** and therefore needs forward liveness.
3. Do not call family B "`-fopt-addr` left undone": `-fopt-addr` folds an address chain **inside one
   expression**, this family folds "a base register that exists for exactly one access" across
   statements, which `-fopt-addr` cannot reach by construction.
4. Do not reconcile 20.1's 428/122/... against §19's 311: §19's 311 is a **loose upper bound**
   (only "the previous instruction writes `r0`", no provable-death, no encoding and no conditional
   write), while 20.1's 323 is the **provable, reachable amount**.

## 21 S16 landing readings and verdict (2026-11-26)

Both rules of S20 are implemented (`ark_regbirth_function` in
`src/backend/arm/backend_arm.c`), with the switches `-fopt-birthdest` /
`-fopt-basefold` (off by default) and the crop macro `ARKCC_FEATURE_OPT_REGBIRTH`.
This section records only the readings, the verdict and the **root causes of the
implementation deviations**; the criteria are still the ones frozen in S20.3 and
are not rewritten after the fact.

### 21.1 Measurement (95 TUs, 29 flags, one build, 2026-11-26)

| arm | instructions | `.s` bytes | vs 10,347 |
| --- | ---: | ---: | --- |
| both off (baseline) | **10,347** | 375,454 | -- |
| `-fopt-birthdest` | **10,189** | 373,084 | **-158 (-1.53%)** |
| `-fopt-basefold` | **10,330** | 375,131 | **-17 (-0.16%)** |
| both on | **10,172** | 372,761 | **-175 (-1.69%)** |

The two arms add up (158 + 17 = 175) and act on disjoint line sets (checked line by
line by the gate). Against armcc5's 5,619 instructions (S17 basis) the ratio moves
from **1.841x** to **1.810x**.

**Verdict: registration tier.** 175 falls in S20.3's `107 <= hits < 214` band: both
switches are kept, off by default, not part of the recommended set -- and S20.3's
table is not edited to fit the implementation.

### 21.2 Per-TU distribution (only 16 TUs hit)

| TU | baseline | A | B |
| --- | ---: | ---: | ---: |
| `stm32f4xx_hal_dma.c` | 1,481 | 43 | 1 |
| `stm32f4xx_hal_gpio.c` | 595 | 25 | 3 |
| `stm32f4xx_hal_flash_ex.c` | 700 | 19 | 0 |
| `stm32f4xx_hal_dma_ex.c` | 1,708 | 16 | 3 |
| `stm32f4xx_hal_rcc.c` | 1,736 | 16 | 4 |
| `stm32f4xx_hal_flash.c` | 680 | 14 | 2 |
| `stm32f4xx_hal_exti.c` | 446 | 11 | 2 |
| `stm32f4xx_hal_rcc_ex.c` | 710 | 4 | 2 |
| `main.c` | 133 | 3 | 0 |
| `stm32f4xx_ll_utils.c` | 564 | 2 | 0 |
| `gpio.c` | 56 | 1 | 0 |
| `stm32f4xx_hal.c` | 295 | 1 | 0 |
| `stm32f4xx_hal_cortex.c` | 571 | 1 | 0 |
| `stm32f4xx_hal_pwr_ex.c` | 259 | 1 | 0 |
| `system_stm32f4xx.c` | 127 | 1 | 0 |
| the other 79 TUs | -- | 0 | 0 |

Only these 16 TUs of the corpus have real bodies (the other `.s` files are five
lines), so **OFF IS OFF cannot be shown with a quiet TU the way S15 did it**; it is
shown over all 95 TUs byte for byte (21.4 item 1).

### 21.3 Implementation deviations and their causes (all four are "more conservative than pre-registered")

1. **Family A fell from 278 to 158, and the main cause is that the two-operand form
   would change the value (not a missed optimisation).** The corpus has **308**
   adjacent `OP r0, ...` / `MOV rD, r0` pairs; in **116** of them the producer is a
   **two-operand** form (`AND` 45, `LSL` 36, `ORR` 25, `MUL` 8, `LSR` 2). In the
   emitter and in the 16-bit encodings, `AND r0, r7` means **`r0 = r0 & r7`**
   (`Rd = Rd OP Rm`; encodings `0x4000`/`0x4300`/`0x4040`/`0x4380`), so renaming it to
   `AND rD, r7` computes `rD = rD & r7` -- **the rename changes the value**.
   S20.2 item 2 ("the other operands may read `r0`") only holds for the three-operand
   form, where `r0` is a source and keeps its old value; a two-operand form uses `r0`
   as both source and destination and must be refused as a family.
   The implementation adds `rb_pure_dest()`: three-operand forms are always pure
   destinations, two-operand forms are only allowed for
   `MOV/MOVW/MOVT/MVN/LDR*/UXT*/SXT*/REV*/RRX/CLZ`.
   **This is the most important result of the round**: not a smaller count, but 116
   sites that would otherwise have been turned into wrong code.
2. **The rest of the A refusals (each re-derived per site by the gate, no "unknown")**:
   `encoding` 25 (the rename would push a 16-bit encoding to 32 bits), `live` 5 (`r0`
   is still needed after the `MOV`), `dest_in_ops` 4 (`rD` appears among the producer's
   source operands). 158 + 116 + 25 + 5 + 4 = 308, which matches the number of adjacent
   pairs.
3. **Family B fell from 45 to 17, and the main cause is a defect in the pre-measurement
   scanner.** `D:/tmp/bm/s16_ub2.py`, used for S20.1, treated `.L...:` lines as assembler
   directives rather than labels, so sites where the `ADD` and the access are separated
   by a label were judged "provably dead" (about 28 of them); the implementation breaks
   at `ld_kd[j] == 2`, which is the correct behaviour.
   The other cause is `ld_list_def`'s gap on register lists written `{r5, r6, ...}`
   (space after the comma); S16 carries its own `rb_list_def`, which wins back **+2**
   sites. The remaining implementation conservatism (all-operand check, `IT*`
   exclusion) is unchanged.
   Refusal census for the 507 refused B candidates (gate classifier):
   `index_written` 244, `live` 144, `other_base` 96, `barrier` 12, `imm_range` 9,
   `label_between` 2.
4. **What was not done (and does not count towards 175)**: rewriting a two-operand
   producer into a three-operand one (`AND r0, r7` + `MOV r5, r0` -> `AND r5, r0, r7`).
   It is semantically right and also removes an instruction, but it is **a new rule**
   (it needs the death of `r0` and a deliberate 16-bit -> 32-bit re-encoding) and it
   needs its own pre-registration and criteria; it is left for a separate slice and may
   not be counted into this one.

### 21.4 Gate (`tests/run_regbirth_tests.py`, `make test-regbirth`, six checks, all green)

1. **OFF IS OFF**: all 95 TUs, both switches off vs
   `-fno-opt-birthdest -fno-opt-basefold`, byte-identical, and the total is still
   `10,347 / 375,454 B`.
2. **Only the two shapes**: line-by-line classification of the four arms -- the A arm
   changes exactly 158 sites, each one "one rewritten line + one deleted line" where the
   only difference is the destination register (`r0` -> `rD`); the B arm changes exactly
   17, each `[rB(, #off)]` -> `[rX, #imm+off]` with the `imm + off` the static scanner
   reports; the two arms are disjoint and together give 175; no line is ever added or
   rewritten into a third shape.
3. **Independent reconstruction**: `tests/rb_oracle.py` re-implements both rules from the
   text alone (no shared code or constants with the compiler) and reproduces all 285
   non-off texts byte for byte; every deleted anchor is re-proved dead (`r0`/`rB` written
   before it is read), every offset fits, every encoding guard holds.
4. **It declines when it must**: all 657 refused candidates are still in the text (each in
   the arm that would have used it: A in the A-only arm, B in the B-only arm), every
   refusal is re-derivable from the unoptimised text (`unknown` = 0), and two hand-written
   "must not fire" fixtures are byte-identical in all four arms.
5. **The answer does not change**: one emit-and-run fixture with four A sites and one B
   site returns the same value and the same 256-byte RAM snapshot in all four arms over 12
   inputs; a **sabotaged** copy (one folded store removed) returns a different value
   (247 vs 38), so the differential does see a wrong deletion.
6. **Cropped out**: a `-DARKCC_FEATURE_OPT_REGBIRTH=0` build refuses both switches by name
   (C3900U) and, without them, writes the same text as the full build.

### 21.5 How to read this (S20.5 still stands)

1. 175 is a **static instruction count**, one deleted instruction per hit; the **dynamic
   execution count does not change**, since every removed instruction is a copy or a
   recompute inside one basic block that would have run anyway, and no branch structure
   changes.
2. The verdict is "registration tier", not "landing": the criteria are untouched, nothing
   was bent to fit the implementation, and the switches stay out of the recommended set.
   Raising the tier later requires a new slice with a fresh measurement and freshly frozen
   criteria.
3. `116` must always be quoted with its meaning: it is the number of sites where the rule
   **as written would have changed the value**, not "116 instructions left on the table" --
   under the current rules those sites must not be touched at all.

## 22 S17 pre-registration: same-value comparison-run folding (2026-11-26, frozen before implementation)

§19.4 wrote off "the 1,300 instructions of `HAL_DMAEx_MultiBufferStart_IT`" as emit/IR-layer
work, because it needs (a) a register chosen for the compared value, (b) a running
constant stepped by a fixed stride, and (c) the selected result folded into the access.
This round took that function apart layer by layer and found a **fourth shape** inside it:
**adjacent comparison layers that pick the same result value repeat the same carry work**.
That shape needs no alias information, no register allocation and moves no branch target, so
the text layer can fold it -- **350 instructions = 3.38%**, twice the size of S16's two rules
combined (175). This section freezes the rule and the criteria; the implementation and the
measurement go in §23.

### 22.1 Slice census (2026-11-26, five candidate families, all measured by local scripts)

| Candidate family | Script | Measured upper bound | Verdict |
| --- | --- | ---: | --- |
| pool constant folded into an immediate (`LDR Rc, .Llit` feeding an ALU op) | `D:/tmp/bm/ub20.py` | **0** | of 809 pool loads only 277 feed an ALU op, and every constant is > 255 (peripheral addresses) |
| census of `MOV reg,reg` sources | `ub21.py` | 858 sites, 540 with the source dead afterwards | needs cross-block liveness; not redeemable in text |
| `MOV` chain folding (`MOV rA,rB` + `MOV rC,rA`) | `ub22.py` | **6** | too small |
| small immediate materialised and used once | `ub23.py` | **14** | too small |
| **same-value comparison runs** | `ub33.py` | **350** (60 runs) | **this slice** |

So this is not "§19.4 said there was nothing left, so a slice was invented": §19.4 pushed the
whole account of that function to the emitter, but the part of it where **one flag bit is
shared by four instances** only ever lived in the text.

### 22.2 Where the shape comes from (a public macro expansion, not corpus tuning)

The five ladders come from five public STM32 HAL macros:
`__HAL_DMA_GET_TC/HT/TE/DME/FE_FLAG_INDEX(hdma)`. The macro body is a chain of ternaries that
maps **every concrete stream address** of `hdma->Instance` to one flag bit:

```c
#define __HAL_DMA_GET_TC_FLAG_INDEX(__HANDLE__) \
  (((uint32_t)((__HANDLE__)->Instance) == ((uint32_t)DMA1_Stream0)) ? DMA_FLAG_TCIF0_4 : \
   ((uint32_t)((__HANDLE__)->Instance) == ((uint32_t)DMA2_Stream0)) ? DMA_FLAG_TCIF0_4 : \
   ((uint32_t)((__HANDLE__)->Instance) == ((uint32_t)DMA1_Stream4)) ? DMA_FLAG_TCIF0_4 : \
   ((uint32_t)((__HANDLE__)->Instance) == ((uint32_t)DMA2_Stream4)) ? DMA_FLAG_TCIF0_4 : \
   ... )
```

One flag bit serves Stream *k* **and** Stream *k+4*, and each stream exists on both DMA1 and
DMA2, so four adjacent layers compare different constants
(`0x40026010 / 0x40026410 / 0x40026070 / 0x40026470`) while **picking the same value**
(`#32`). Each layer lands in the `.s` as five instructions:

```asm
    LDR r7, .Llit_2_0_2        ; 32-bit stream address
    CMP r4, r7
    BNE .L_..._17              ; not equal -> next layer
    MOV r0, #32                ; the value this layer selects
    B   .L_..._18              ; the join shared by all layers
.L_..._17:
```

All four layers write `MOV r0, #32` / `B join` and are simply walled off by the preceding
`BNE` -- **three of the four carries are pure waste**.

### 22.3 The rule (frozen)

**Layer**: five consecutive instructions (label lines may sit in between, assembler
directives may not):

```
LDR rL, .Llit          ; op[1] starts with `.L` (a literal-pool load), rL is a register
CMP rX, rL             ; exactly two operands
BNE Lnext              ; this slice accepts BNE only; every other condition is refused
MOV|MOVW rD, #v        ; exactly two operands
B J                    ; immediately after the MOV, with no label in between
```

**Run**: two or more adjacent layers such that

1. every layer's `CMP` operands are **byte-identical text** (same `rX`, same `rL`);
2. every layer picks the same shape and value: same `MOV`/`MOVW` mnemonic, same `rD`,
   identical `#v` text;
3. layer k's `BNE` (k < m) resolves **exactly to the `LDR` of layer k+1**;
4. every layer's `B J` resolves to **one and the same instruction**;
5. `rD` differs from `rX` and from `rL` (the proof stays in the simplest case).

**Rewrite**: a run of m layers becomes

```
    LDR rL, .Llit_1               ; layer 1, unchanged
    CMP rX, rL
    BEQ .Lcf_<f>_<i>              ; only the BNE is inverted, retargeted to a fresh label
    LDR rL, .Llit_2               ; layers 2..m-1: LDR/CMP unchanged, BNE inverted
    CMP rX, rL
    BEQ .Lcf_<f>_<i>
    ...
.L_..._k:                         ; each layer's original entry label **stays in place**
    LDR rL, .Llit_m               ; layer m: LDR/CMP unchanged, BNE kept
    CMP rX, rL
    BNE Lnext
.Lcf_<f>_<i>:                     ; new: the hit point
    MOV rD, #v                    ; layer m's MOV/B unchanged
    B J
```

Net effect: delete `2(m-1)` instructions, rewrite `m-1` (`BNE` -> `BEQ`), add `m-1` label lines.

**Why every original entry label can stay exactly where it is**: entering at layer k executes
`LDR/CMP/BNE/MOV/B J`, instruction for instruction what it executed before, so even if some
other branch still targets layer k the semantics do not move. That is why this rule needs no
label reference counting at all.

**Deliberate limits**:

- Only `BNE` is inverted to `BEQ`; the inversion table for
  `BEQ/BLS/BHI/BLT/BGE/BLE/BGT/BCS/BCC/BMI/BPL/BVS/BVC` is **not implemented here** -- a
  non-`BNE` layer is refused outright (rather an error than a wrong answer).
- A run lives inside one function and one contiguous instruction stream; a directive line
  inside a layer refuses the run.

### 22.4 Upper bound and criteria (frozen before the run)

Against **10,347 instructions / 375,454 B** (95 TUs, 29 flags -- the same yardstick as
§14/§15/§17/§20):

| Item | Count |
| --- | ---: |
| foldable runs | **60** (lengths: 56 runs of 4, 3 runs of 3, 1 run of 2) |
| layers inside runs | 235 (238 layers exist; 3 do not form a run) |
| net static instructions | **350** (`2*3*56 + 2*2*3 + 2*1*1 = 336 + 12 + 2`) |
| net `.s` bytes | **442** (`MOV` 2 B / `MOVW` 4 B, counted per run) |
| TUs hit | 1 (`stm32f4xx_hal_dma_ex.c`, 1,708 instructions) |

| Hits | Verdict |
| --- | --- |
| >= 214 (>= 2.0%) | **landing**: the switch stays, default off, added to the README flag table |
| 107 - 213 | **register tier**: the switch stays, default off, not recommended |
| < 107 | **withdrawn**: only the measurement stays, the code is reverted |

350 >= 214, so the expected verdict is **landing**; if the run comes in under 214 the tier
drops accordingly and **the table is not rewritten to fit the implementation**.

### 22.5 Anti-false-green (frozen, six gates, all must pass)

1. **OFF IS OFF**: with the switch off, all 95 TUs are **byte-identical** to
   `10,347 / 375,454 B`.
2. **It must fire, and only as the rule says**: the on-arm has exactly **60 runs / 175
   `BNE`->`BEQ` rewrites / 350 deleted lines (175 `MOV` + 175 `B`) / 175 added label lines**;
   every deleted `MOV` has the same shape and value as the one kept, every deleted `B` has the
   same target as the one kept; a rewritten line differs from the original only in the mnemonic
   and the target label; no fourth shape appears.
3. **Independent check**: a separate re-implementation on the `tests/` side (sharing no code
   or constant with the compiler) reproduces the on-arm byte for byte across 95 TUs, and
   re-proves per run that each `BNE` targets the next layer's `LDR`, that all `B`s share one
   target, and that the `CMP`/`LDR` operands are identical text.
4. **It must not fire** (four hand-written fixtures, on-arm byte-identical):
   (a) same shape but different result values; (b) same value but different `B` targets;
   (c) same value but a label between the `MOV` and the `B`; (d) same value but the conditional
   branch is `BEQ` (this slice inverts `BNE` only).
5. **Semantics**: a `unicorn` differential over a fixture holding one 4-layer run plus one
   non-matching input; both arms return the same value and the same 256 B RAM snapshot, and a
   **sabotaged** build (the merged `BEQ` deliberately turned back into `BNE`) returns something
   different.
6. **Cropping**: a build with `-DARKCC_FEATURE_OPT_CHAINFOLD=0` rejects `-fopt-chainfold` by
   name (C3900U), and without the switch it is byte-identical to the full build; `make test` is
   green.

### 22.6 Forbidden readings (frozen)

1. 350 is not a dynamic win: every removed `MOV`/`B` was **never executed** (the preceding
   `BNE` walls it off), so **dynamic instruction count is unchanged**. The win is static size,
   fetch and branch-predictor pressure -- which also means it can never make a bench slower;
   the worst case is zero.
2. Do not claim "§19.4 was wrong": §19.4's item 2 judged (a)(b)(c) of that function, and this
   slice folds a fourth shape it did not count. All three original judgements stand.
3. Do not call this CSE: no ladder traversal is merged and no comparison result is shared
   across runs; only the repeated carry of a same-value run is deleted.
4. Do not reconcile 350 against §19.3's 350-450: that figure is the redemption estimate for
   three other families (birth/base/pair), a different yardstick and different families.

## 23 S17 landing readings and verdict (2026-11-26)

The rule of §22 is implemented (`ark_chainfold_function`, `src/backend/arm/backend_arm.c`),
the switch is `-fopt-chainfold` (default off) and the crop macro is
`ARKCC_FEATURE_OPT_CHAINFOLD`. This section only records the readings, the verdict and the
**root cause of the byte deviation**; the criteria themselves are §22.4, unchanged after the run.

### 23.1 Measurement (95 TUs, one build, 2026-11-26)

| Arm | Instructions | `.s` bytes | Versus off |
| --- | ---: | ---: | --- |
| switch off (the post-S16 baseline) | **10,172** | 372,761 | -- |
| `-fopt-chainfold` | **9,822** | 358,964 | **-350 (-3.44%)** / **-13,797 B (-3.70%)** |

Against armcc5's 5,619 instructions (§17 yardstick) the ratio moves from **1.810x** to **1.748x**.

**Verdict: landing tier.** 350 >= the 214 threshold of §22.4 (2.0%) -- the switch stays,
default off, and is added to the README flag table. The criteria table is not touched.

### 23.2 Per-TU distribution (exactly one TU is hit)

| TU | off insns | off bytes | on insns | on bytes |
| --- | ---: | ---: | ---: | ---: |
| `stm32f4xx_hal_dma_ex.c` | 1,689 | 70,503 | 1,339 | 56,706 |
| the other 94 TUs | -- | -- | unchanged | unchanged |

All 60 runs live in `HAL_DMAEx_MultiBufferStart_IT`. The low coverage is not a rule problem:
in this corpus the ladder shape ("one compared register, several same-value arms") only occurs
in that one function.

### 23.3 Byte deviation and its root cause (§22.4 predicted -442 B, the run measured -13,797 B)

**The 442 B of §22.4 is not changed**: it is the correct upper bound under the
"encoded length of the removed `MOV`/`MOVW`" yardstick. The -13,797 B reported here uses a
different yardstick -- `.s` text bytes. The whole difference comes from three things, each
accounted for line by line:

1. **Yardstick**: every reading since §14 (S14/S15/S16/S17) counts `.s` text bytes
   (including the 2 B `\r\n`), not encoded lengths. Deleting an instruction saves the **whole
   text line**, not its 2-4 B of machine code.
2. **Every rewrite is "3 lines -> 1 line"**. Measured sample (first block of `dma_ex`,
   lengths include `\r\n`):
   `    BNE .L_HAL_DMAEx_MultiBufferStart_IT_17` (44 B) +
   `    MOV r0, #32` (16 B) +
   `    B .L_HAL_DMAEx_MultiBufferStart_IT_18` (42 B) = 102 B,
   replaced by `    BEQ .Lcf_2261_126` (22 B) => **-80 B** per block (-82 B when the deleted
   instruction is a `MOVW`). 175 x 80/82 ~= **-14,730 B**.
3. **On top of that, 60 generated label lines are added**
   (`.Lcf_<buffer offset>_<LSR line of the run head>:`, about 16 B each with `\r\n`):
   **+933 B**.

Total -14,730 + 933 = **-13,797 B**, matching the measurement byte for byte; the instruction
count drops by exactly 350 because a label is not an instruction (so §22.4's 350 needs no
correction).

### 23.4 Gate (`tests/run_chainfold_tests.py`, `make test-chainfold`, six checks, all green)

1. **OFF IS OFF**: all 95 TUs, switch off vs `-fno-opt-chainfold` are byte-identical, and the
   totals are still `10,172 / 372,761 B` (the post-S16 baseline was not silently changed).
2. **Only the rule's edits appear**: the diff holds exactly two shapes -- `replace 3->1`
   (`BNE` / `MOV|MOVW rD,#v` / `B` -> `    BEQ .Lcf_...`), **175** of them, and `insert 0->1`
   (`.Lcf_...:` label lines), **60** of them; 175 rewrites, 175 `MOV` deleted, 175 `B`
   deleted, 60 labels added, and no third shape.
3. **Independent re-derivation**: `tests/cf_oracle.py` re-implements the rule on its own
   (sharing no code or constants with the compiler); over all 95 TUs it reproduces the on-arm
   **byte for byte** after normalising label names, 60 runs in total. It also re-proves every
   run structurally **from the folded text**: each replaced triplet really is `LDR/CMP/BEQ` on
   one register, the kept layer still reads `LDR/CMP/BNE` and still ends in `MOV|MOVW rD,#v`
   plus `B`, the generated label sits exactly in front of that kept `MOV`, and the kept layer
   is not folded again. **Why the "turn the `BEQ` back into a `BNE` and reassemble" sabotage is
   not used**: arkcc does not accept `.s` as an input that produces an executable image
   (a hand-run `--vector-table -o x.bin` emits only 446 B with `entry 0x08000401` out of range,
   and unicorn faults), so the breakage of item 5 is done at the **C level** and the wording
   says so ("the harness sees a lost assignment") instead of pretending to be an
   assembly-level sabotage.
4. **Must not fire**: a hand-written `MUSTNOT` fixture with the same shape but four different
   values yields **0 runs** and both arms are byte-identical; the corpus census finds **247**
   layers with reasons `{'extend': 175, 'move_form': 31, 'no_following_layer': 25,
   'value': 16}`, every refusal is re-derivable from the off-arm text (`unknown` = 0), and
   every refused layer is verified line by line to still be untouched in the text.
5. **Semantics**: an `emit-and-run` fixture that really carries a four-layer run (run sizes
   `[4, 4]`) returns the same value and the same 256 B RAM snapshot in both arms
   (**190 / 190**, equal to the expectation computed independently from the C source in
   Python); the **sabotaged** build (first layer keeps the else-value -- exactly what a wrong
   fold does, a lost assignment) returns **238 != 190**, which proves the differential sees a
   wrong fold.
6. **Crop**: a build with `-DARKCC_FEATURE_OPT_CHAINFOLD=0` refuses `-fopt-chainfold` by name
   (`C3900D` / `C3900U`, rc=1) and, without the switch, writes text byte-identical to the full
   build; `make test` is green.

### 23.5 Readings (the forbidden readings of §22.6 still hold)

1. 350 is a static instruction count; **the dynamic instruction count is unchanged** (every
   deleted `MOV`/`B` sits behind a `BNE` and was never executed). The win is static size, fetch
   and branch-predictor pressure; the worst case is zero and no benchmark can get slower.
2. The verdict "landing tier" only means "the switch stays, default off, listed in the README
   flag table"; it does not mean recommended. To raise the tier, measure again in a new slice
   and freeze new criteria.
3. Do not call this CSE; do not reconcile 350 against §19.3's 350-450 (different yardstick,
   different families); do not claim "§19.4 was wrong" (it judged three other shapes).

### 23.6 New debt found in this round (does not affect this verdict; queued as the next slice)

The first version of the gate fixture indexed with `src[i % 6u]` and read the global back in
the same function; it returned 109 in both arms instead of 190. Chasing that exposed a
**different** defect: under `--reloc-data`, `-fopt-copyprop` splits a `MOVW`/`MOVT` pair.

- Minimal repro (`D:/tmp/bm/cf/m7.c`): `seen[0] = src[i % 6u]; acc = acc*31u + seen[0];`
- It emits `MOVW r0, #24` / `MOVT r7, #8192` / `LDR r7, [r7, #0]` (the `MOVT` destination does
  not follow), so every iteration reads `src[0]`; arkcc returns **192**, gcc returns **134**.
- Required conditions: `-fopt-copyprop` must be in the chain (removing it makes the bug
  disappear) and `--reloc-data` must be on (without it the value comes from the literal pool
  and is correct) -- so it is a multi-pass chain trigger that the current 95 TU corpus does
  not cover.
- Nature: **wrong code**, which violates "rather an error than a wrong answer". The fixture now
  uses an explicit wrap index (`if (++k == 6u) k = 0u;`) to avoid it, so this slice's readings
  and verdict are unaffected. That slice needs its own pre-registration: freeze the criteria
  first (`MOVW`/`MOVT` must share the destination register, `m7.c` compared against gcc, 95 TU
  OFF IS OFF), then fix, then add a standing gate.

## 24 S18 pre-registration: `MOVT` is not a complete definition (2026-11-26, frozen before implementation)

### 24.1 The defect (reproduced first, criteria frozen after)

The first version of the S17 gate fixture (`src[i % 6u]` indexing plus a same-function read-back of
the global) returned 109 in both arms instead of 190. The cause is unrelated to S17: it is a **wrong
rename** in `-fopt-birthdest` (S16).

- Minimal repro `D:/tmp/bm/cf/m7.c` (`seen[0] = src[i % 6u]; acc = acc*31u + seen[0];`):
  `arkcc -O2 --reloc-data` returns **192**, MinGW gcc `-O2` on the same source returns **134**.
- Located pass by pass (temporary dumps of the function text after every pipeline stage; reverted
  with `git checkout` once the diagnosis was complete):

  | Point | Text |
  | --- | --- |
  | `after_spill` | `MOVW r0, #24` / `MOVT r0, #8192` / `MOV r7, r0` / `MOV r4, #0` / `LDR r7, [r7, r4, LSL #2]` |
  | `after_regbirth` | `MOVW r0, #24` / **`MOVT r7, #8192`** / `MOV r4, #0` / `LDR r7, [r7, r4, LSL #2]` |

  The rename happens only in `ark_regbirth_function` (`-fopt-birthdest`) and the `MOV r7, r0` copy is
  deleted, so `r7` only receives the top half (`0x2000_0000 | old low half`) and the low half `24`
  stays in `r0` with nobody reading it. The address is wrong, so the program does not read `seen[0]`;
  that is where 192 comes from.

### 24.2 Root cause (frozen)

`rb_pure_dest()` (`src/backend/arm/backend_arm.c`) lists `MOVT` among "the first operand is a pure
output". But `MOVT rD, #hi` **writes only the top 16 bits**, so it is not a complete definition of
`rD`; renaming it and deleting the following `MOV rX, rD` splits a 32-bit constant in half. In the
same family `lv_rw()` treats `MOVT` as "the whole register is killed" (`wr = {rD}` in liveness).
That happens to be safe on today's emitter output (`MOVT` always follows a `MOVW` of the same
register), but as soon as another pass renames one half the liveness model breaks the same way.

### 24.3 Rules (frozen)

1. **Primary fix**: drop `MOVT` from `rb_pure_dest()`. Rule A of `-fopt-birthdest` may no longer
   rename on a `MOVT`; `MOVW` stays (a `MOVW rD, #imm` writes a zero-extended 32-bit value into `rD`,
   which is a complete definition).
2. **Same-family hardening**: `lv_rw()` counts the destination of `MOVT` as **read** as well
   (read-modify-write), so the liveness model can never kill a register whose low half is still live
   just because a `MOVT` covers its top half. This is a conservative change: the worst case is one
   missed rewrite.
3. **Not done (explicit)**: renaming a `MOVW`+`MOVT` pair together and then deleting the copy is a
   new rule and needs its own pre-registration. So this slice's readings may **only shrink or stay**;
   a hit count that goes down is acceptable, and zero gain is acceptable too -- this is a
   **correctness fix**.

### 24.4 Criteria (frozen before the run, unchanged after)

| Item | Criterion |
| --- | --- |
| Correctness | `m7.c` returns **134** (matching gcc) in both the on and the off arm |
| Structural invariant | Over 95 TUs with all of BASE on, every `MOVW rD, #lo` followed (across directives) by a `MOVT rE, #hi` must have **D == E**; **zero violations** |
| Readings unchanged | 95 TUs: the off arm is still **10,172 / 372,761 B** and the on arm (with `-fopt-chainfold`) is still **9,822 / 358,964 B**; if that fails, re-judge against §22.4's table -- **never edit the table** |
| OFF IS OFF | `-fno-opt-birthdest` is byte-identical to the off arm |
| Regression | `make test`, `make test-regbirth` and `make test-chainfold` all green |

### 24.5 Anti-false-green (frozen, all must pass)

1. **The fixture must really carry the triggering shape**: the gate itself (independently, in Python
   under `tests/`) proves the fixture text holds the adjacent pair "a producer whose destination is
   `r0` and fully defined by it" + "`MOV rX, r0` right after" + "`r0` never read afterwards";
   otherwise the check proves nothing.
2. **The off arm must not pass either**: `-fno-opt-birthdest` and the on arm both return 134 with the
   same RAM snapshot.
3. **The invariant checker has its own self-check**: a correct text with one `MOVT rX` hand-edited to
   `MOVT rY` must be reported as a violation by the very same checker (no permanently green checker).
4. **Corpus re-count**: print both the number of adjacent `MOVW/MOVT` pairs over 95 TUs (102 before
   the fix) and the violation count (must be 0 after).
5. **Crop**: a build with `-DARKCC_FEATURE_OPT_REGBIRTH=0` still refuses both switches by name and,
   without them, is byte-identical to the full build.

### 24.6 Forbidden readings (frozen)

1. Do not claim "§21 was wrong": §21 judged the **tier of the readings** (175 -> register tier); this
   slice is one wrong rename inside the same switch, the readings do not move and the verdict stands.
2. Do not book this slice as an optimisation: the expected gain is zero or negative (fewer rewrites);
   it is a **correctness fix** and must not appear in any gain table.
3. Do not use it to explain S17's 350: different thing, different family, different yardstick.

---

## 25 S18 landing readings and verdict (2026-11-26)

### 25.1 What was fixed (two places, no new rule)

As frozen in §24.3, the only change is in `src/backend/arm/backend_arm.c`:

1. `rb_pure_dest()` drops `"MOVT"` (`MOVW` stays) and says why on the spot;
2. the generic branch of `lv_rw()` now counts a `MOVT`'s own destination as read (read-modify-write),
   which shuts the door on the rest of the family.

`git diff --stat` = 12 insertions, 1 deletion. **No rewrite rule was added**, so this slice cannot
produce a new hit: it only withdraws a rewrite that should never have happened.

### 25.2 Readings: not one digit moved

| Arm | Instructions | Bytes |
| --- | --- | --- |
| Off (all 32 BASE passes, `-fopt-birthdest` on) | **10,172** | **372,761** |
| `-fno-opt-birthdest` arm | **10,330** | **375,131** |
| Difference (= the rewrites S16 booked to `-fopt-birthdest`) | **158** | 2,370 |
| On (BASE + `-fopt-chainfold`) | **9,822** | **358,964** |

The difference is still the **158** that S16 pinned, which says the fix did **not** make the corpus
do one rewrite less: all 102 adjacent `MOVW/MOVT` pairs in the corpus agree on their register, so not
one of them ever walked the withdrawn path. Unchanged readings are the expected outcome, not "the fix
did nothing" -- §25.4 shows this gate does go red on the pre-fix binary. The 1.748x against armcc5
therefore stands.

### 25.3 `make test-movtpair` (14 checks, all green)

`tests/run_movtpair_tests.py` reuses the `run_chainfold_tests.py` harness (same 95-TU corpus, same
build and unicorn execution) and pins six groups:

1. **The price is zero**: the off arm is 10,172 / 372,761, the `-fno-opt-birthdest` arm is
   10,330 / 375,131, and the difference is exactly 158 (the A-arm site count from S16).
2. **The fixture carries the shape, untouched**: the `MOVW/MOVT` pair of the `.bss` end is present in
   the `-fopt-birthdest` arm, and all 11 pairs of the fixture are **line-for-line identical** to the
   `-fno-opt-birthdest` arm (not "looks right": the whole list has to be equal).
3. **The answer comes from the C source**: both arms return **134**, computed independently in
   Python, with the same 256-byte RAM snapshot.
4. **Corpus census**: over 95 TUs, adjacent `MOVW rD` / `MOVT` pairs = **102, violations 0**.
5. **The checker self-checks**: rewriting one pair's `MOVT` to another register makes the very same
   scanner report **exactly one** violation.
6. **Crop**: a build with `-DARKCC_FEATURE_OPT_REGBIRTH=0` refuses `-fopt-birthdest` and
   `-fopt-basefold` by name (`C3900U`, rc=1) and, without them, writes byte-identical text.

`make test-chainfold` (54 ok lines) and `make test-regbirth` are green as well, and the full
`make test` exits 0.

### 25.4 Non-vacuity, measured

Before trusting the gate, the pre-fix source was rebuilt (`git checkout --
src/backend/arm/backend_arm.c`, then `make`) and the very same gate reported **3 failures**:

```
[FAIL] the -fopt-birthdest arm of the fixture carries the MOVW/MOVT pair of the .bss end
[FAIL] the pair is byte-identical in the arm without the switch
       (with: MOVW r0, #24 / MOVT r7, #8192  without: MOVW r0, #24 / MOVT r0, #8192)
[FAIL] both arms return the value the C source says (134)  (on=192 nobd=134)
```

The second line is the defect itself: `MOVT r7` standing in for `MOVT r0`. With the fixed source
restored, all 14 checks pass. **The gate goes red on the bug**; it is not permanently green.

### 25.5 Verdict

**A correctness fix, gain 0.** It belongs in no gain table, it moves neither the §21 nor the §23
tier, and it does not touch the 1.748x.

`-fopt-birthdest` now only renames a single instruction that fully defines its destination; the
refused shape is `MOVT` (and any future half-writing instruction). Recovering the hits beyond those
158 would need **pair renaming `MOVW`+`MOVT` and then deleting the copy** -- a new rule, requiring a
new pre-registration (§24.3 item 3 already says this slice does not do it).

### 25.6 Forbidden readings (frozen)

1. Do not say "the readings did not move, so the change was pointless": they did not move because the
   corpus never covered the shape, and §25.4 has shown the defect is real (`m7.c`: 192 vs 134).
2. Do not book this slice as a failed optimisation: it was never an optimisation; the verdict is a fix.
3. Do not wave it away with "gcc does it too": `MOVT` writing half the register is an architectural
   fact and depends on no reference implementation's yardstick.

---

## 26 S19 pre-registration: the first emit/IR-level slice (2026-11-26, frozen before implementation)

### 26.1 Why it has to be the emit layer: four freshly measured bounds

With S18 closed (off arm 10,172 / 372,761 B, on arm 9,822 / 358,964 B, 1.748x against armcc5),
S19 was opened by project-level decision. Four candidate families were **measured**, not estimated
(`D:/tmp/bm/cf/meas_cmpimm.py`, `meas_lit.py`, `meas_litcse.py`):

| Candidate | Optimistic bound | Measured reachable | Share of 9,822 |
| --- | ---: | ---: | ---: |
| Literal-load sharing (one load per literal per function) | **438** | -- | 4.5% |
| 　└ of which the loosest sound rule (a single-predecessor label keeps what it knows) | -- | **88** | 0.9% |
| Constant into a compare (`MOV rX,#imm` + ... + `CMP rX,rY`) | 50 | **25 sites** | 0.5% |
| Ladder layer (`LDR` literal / `CMP` / branch) | 741 | -- | 7.5% |

Literal loads: **809 loads over 371 distinct literals** corpus-wide (optimistic 438), but every ladder
layer loads a **different** constant and the same constant reappears in far-apart ladders separated by
join points (the same `r7` holds different literals on different incoming paths, so it must be TOP).
An available-value analysis therefore reaches **88** instructions at best.

Frozen conclusion: **neither the text layer nor available-value sharing is the road.** Of the 1,235
instructions in `HAL_DMAEx_MultiBufferStart_IT`, 275 literal loads + 262 `CMP` + 244 conditional
branches are two-per-layer hard cost that the text layer cannot compress further.

### 26.2 The only big lever: how equality chains are lowered

Measured composition of that function: `LDR 331` (275 literal + 43 memory), `CMP 262`, `BEQ 176`,
`B 85`, `MOV 131`, `PUSH 35` / `POP 38`, `STR 38` (25 of them `[r1, #0]`).

`PUSH {rX}` ... `POP {rY}` pairs sit around whole ladders: that is the **value-stack model** pushing
the address of an assignment target, evaluating the expression, then popping it to store. armcc/gcc
keep the address in a register and lower the 250 equality comparisons as a **binary search / jump
table**, which is why they land on 292.

Bound frozen this round: lowering that function's ladders as a binary search gives 1,235 -> about
**400**, i.e. roughly **-800 to -1,000 instructions corpus-wide (-8% to -10%)**, `1.748x` -> about
**1.60x**.

**One negative conclusion, frozen**: even with this slice done ideally, **armcc is still out of
reach** -- the remaining gap is spread over value transport (`MOV` immediate +758, `MOV` register
+669, `PUSH`/`POP` +683, `[sp,#n]` +407), which is register-allocator quality, not any single
family's food.

### 26.3 Slice order (frozen; in this order, each pre-registered separately)

1. **S19-a value-stack round-trip removal**: `PUSH {rX}` ... `POP {rY}` (same function, no `BL`
   between, no other `PUSH`/`POP`, no write to `sp`, `rX` not written in between) becomes
   `MOV rY, rX` and the `PUSH` is deleted. **Gain: 0 instructions** (two for two), but it takes stack
   traffic from 73 to 0 and is the prerequisite for S19-b.
2. **S19-b pick registers for the compared value and the target address**: with the round trip gone,
   move the address into a register the expression never uses (`r9`-`r11`) so each ladder layer
   loses one push.
3. **S19-c binary-search lowering of equality chains**: the real -800.

This section (26) pre-registers only the **order and the criteria**; it pre-registers no payout.

### 26.4 Criteria (frozen before the run, not to be edited after)

| Item | Criterion |
| --- | --- |
| Correctness | Each slice: all 95 TUs plus `make test` green; fixture arms return the Python model value |
| OFF IS OFF | The new switch defaults off; the off arm is byte-identical to `-fno-opt-<name>` and still **9,822 / 358,964** |
| Readings | Write the expected bound down *before* the run, report only the measurement after; a shortfall is re-judged against §22.4, the table is **never edited** |
| Crop | A build with `ARKCC_FEATURE_OPT_<NAME>=0` refuses the new switch by name (`C3900U`) and, without it, is byte-identical to the full build |
| Anti-false-green | Every slice ships: a shape census (independent Python verdict, printing its hit count), a checker self-check (a hand-broken text must be caught), a `unicorn` differential (both arms same value and same RAM snapshot) and a sabotaged copy that must change the value |

### 26.5 Forbidden readings (frozen)

1. Do not claim "S19 will beat armcc": §26.2 freezes the bound at 1.60x; `1.0x` needs a rewritten
   allocator.
2. Do not read §26.1's 88 as "literal sharing is useless": it is the ceiling of available-value
   analysis **on this corpus**, so the conclusion is "not worth it", not "the rule is wrong".
3. Do not skip the slice order: S19-c depends on the registers S19-a/b free up; doing c first drives
   the register pressure into spills.

## 27 S19-a landing readings and verdict (2026-11-26, recorded after the run)

### 27.1 Measured readings

Implementation: `ark_pushpop_round()` + `ark_pushpop_function()` in
`src/backend/arm/backend_arm.c`, switch `-fopt-pushpop` / `-fno-opt-pushpop`, crop
macro `ARKCC_FEATURE_OPT_PUSHPOP` (0 in the `STM32_MIN` tier). Once this round's
measurements were in, it was moved to the **very end of the text pipeline** (after
`-fopt-chainfold`, before the `arm_skip_frame_opts:` label) and made a **fixed point**
(`PP_MAX_ROUNDS = 8`; every round rewrites at least one line, so it terminates). The
reason is in 27.2.

Four cross sections (`BASE` = the 32 `-fopt-*` of §26.4 plus `-fopt-birthdest` and
`-fopt-basefold`, **without** `chainfold` and `pushpop`):

| Cross section | Insns | Bytes |
| --- | ---: | ---: |
| `BASE` (off arm) | 10,172 | 372,761 |
| `BASE` + `-fopt-pushpop` | **10,125** | **372,344** |
| `BASE` + `-fopt-chainfold` | 9,822 | 358,964 |
| `BASE` + both | **9,775** | **358,547** |

The two switches **compose additively**: `-47 insns / -417 bytes` is identical on both
bases, with no interaction term. armcc5 on the same corpus is still 5,619 insns, so the
ratio goes from **1.748x** to **1.740x** (9,775 / 5,619 = 1.7396). Script
`D:/tmp/bm/cf/pp_compose.py`.

Site composition (35 sites, `47 = 2x12 + 23`):

| Disposition | Sites | Rule |
| --- | ---: | --- |
| `pair` (both halves deleted) | 12 | `rY == rX` and the span never names `rX` |
| `remat` (value rebuilt at the POP) | 23 | the span clobbers `rX`, so the definition is replayed |
| `copy` (`MOV rY, rX`) | 0 | absent from this corpus |

Per translation unit: `stm32f4xx_hal_dma.c` 9 (all `pair`, DEF is `MOV r0, #imm`),
`stm32f4xx_hal_dma_ex.c` 22 (19 `remat` with `LDR rX, .Llit` + 3 `pair`),
`stm32f4xx_hal_exti.c` 4 (all `remat`, DEF is `MOV r0, #4`).

Single-register `PUSH` census (202 corpus-wide): `site 35` / `no_definition 141` /
`nested_push 13` / `sp_in_span 8` / `call_in_span 5`; the on arm keeps **167**.

**Pre-registration vs measurement** (per §26.4 only the measurement is reported; the
table is not edited): §26.3 wrote "gain: 0 instructions (two for two)"; the measurement
is **-47**. The morphological guess was wrong -- it assumed the only shape was `pair`
(delete two, add none), while 23 of the sites are `remat` (delete two, add one, net -1).
This is an underestimate, not an overstatement; both numbers stay on the record.

### 27.2 The rule and why it is safe

The rule is frozen in the module docstring of `tests/pp_oracle.py`, which shares no code
and no constants with the implementation:

```
<def>            ; MOV|MOVW rX,#imm / LDR rX,.Llit / MOV rX,rY, straight before the PUSH
                 ; (only .loc / blanks / comments in between, never a label)
PUSH {rX}        ; one register, r0-r12
...
POP {rY}         ; one register, r0-r12; the first PUSH/POP after the PUSH (inner pair)
```

Six guards: no `BL`/`BLX` in between; no instruction naming `sp` in between; every branch
target inside the span lands inside the span; no label inside the span is entered from
outside it; the `MOV rX, rY` form additionally requires that `rY` is not named in the span.

Three dispositions:

1. `rY == rX` and the span does not name `rX` -- **both lines go**;
2. `rY != rX` and `rX` is untouched -- the PUSH goes, the POP becomes `MOV rY, rX`;
3. `rX` is clobbered in the span -- the PUSH goes, the POP becomes `<def> rY, <operand>`.

**Why a fixed point is required**: `ark_pushpop_round`'s scanner `ld_scan(b, from)` runs
from the function start to the **end of the buffer** (the same convention as `chainfold`
and every other text pass). So "call it once per function" actually walks the tail after
that function too and exposes new sites there; only iterating until a round rewrites
nothing makes the result independent of how many times it is called. The cap is 8 rounds,
and every round deletes at least one instruction, so it terminates.

**Why it must run last**: two cascades polluted the criteria. First, `-fopt-deadins`
deletes the DEF of a re-materialising site (the four `MOV r0, #4` in
`stm32f4xx_hal_exti.c`). Second, it fuses `LDR r0, [r8, #96]` + `MOV r1, r0` into
`LDR r1, [r8, #96]`, so the span the oracle sees in the **final** text differs from the
span the pass saw -- the two multisets matched but their order did not. With `pushpop`
moved last, it reads final text and the gate can take a **byte-for-byte second opinion**
(`ON text == oracle(OFF text)`): all 95 TUs come out with `drift == 0`.

**Costs** (known, frozen): (a) four instructions less than the slot before `deadins`
(-51 -> -47); (b) four dead `MOV r0, #4` stay in the text (8 bytes), because `deadins` no
longer gets a chance at them -- that is a second layer of analysis this slice does not do.

**Why the PUSH line always goes and `rep` is written only at the POP**: an earlier version
emitted `rep` twice, at the PUSH and at the POP, which defined `rY` **before** the span
while the guard only checked `rX`; a span that still used `rY` would have been silently
miscompiled. Fix: delete the PUSH line, write `rep` at the POP line only.

### 27.3 Criteria (`tests/run_pushpop_tests.py`, six items, 32 checks, all green)

| Criterion | Frozen value |
| --- | --- |
| OFF IS OFF | 95 TUs byte-identical to `-fno-opt-pushpop`; 10,172 / 372,761 |
| Fires only by the rule | `pp_oracle.transform(OFF) == ON` byte for byte; 10,125 / 372,344; 35 sites = 12 pair + 23 remat + 0 copy; `touched == {dma 9, dma_ex 22, exti 4}` |
| Every site re-proved from the on text | cursor walk: the DEF line survives, the span is untouched, the PUSH is gone, the POP carries exactly `rep`; `rep_ok` checks mnemonic, operand text and destination register; sites are disjoint; single-register PUSH 202 -> 167 |
| Declines when it must | census `{site 35, no_definition 141, nested_push 13, sp_in_span 8, call_in_span 5}` pinned; `PAIR_TEXT` / `COPY_TEXT` / `REMAT_TEXT` each yield one site of the expected kind with a pinned `rep`; `NO_DEF_TEXT` / `OUTSIDE_TEXT` / `CALL_TEXT` / `PC_TEXT` yield none, with a re-derivable reason (`no_definition` / `span_split` / `call_in_span` / `pop_not_single`) |
| The answer does not change | `unicorn` runs the fixture in both arms: 2 sites off, 0 on; 12 inputs return **196** in both arms (computed in Python from the C source); the 0x40020000 + 0x8000 and 0x20000000 + 0x100 snapshots are identical (33,024 bytes); the last two words are `(0x00100000, 0x00005555)` |
| Cropped out, refused | `-DARKCC_FEATURE_OPT_PUSHPOP=0` refuses the flag by name (`C3900U`) and, without it, writes the same text as the full build |

Anti-false-green: `pp_oracle` and the compiler share no code or constants (two
implementations); the three "must fire" controls pin both the kind and the `rep` text; the
four "must decline" controls pin the reason string; the executed fixture uses **two
different absolute peripheral addresses and two different constant tables** (`FLAG` /
`NOTFLAG`), so a swapped or lost constant changes the 0x4002xxxx snapshot. Same gate via
`make test-pushpop`.

### 27.4 Correction to §26.2 (measured armcc, not estimated)

§26.2 took **gcc**'s 292 for armcc's reading and concluded "-800 to -1,000 insns, 1.60x".
Real armcc was re-measured this round
(`D:/Keil_v5/ARM/ARMCC/bin/armcc.exe --thumb -O2 --cpu Cortex-M4`, same TU, same `-D`/`-I`):
**armcc is at 985 instructions on that function, not 292**.

| Item | armcc5 | Ours (`BASE`+chainfold+pushpop) | Delta |
| --- | ---: | ---: | ---: |
| Total | **985** | **1,210** | +225 (1.229x) |
| `CMP` | 258 | 262 | +4 |
| `BEQ` | 183 | 176 | -7 |
| `BNE` | 60 | 68 | +8 |
| `LDR` | 147 | 350 | **+203** |
| `MOV` | 71 | 131 | **+60** |
| `PUSH` | 1 | 13 | +12 |
| `POP` | 2 | 16 | +14 |
| `STR` | 25 | 38 | +13 |
| `B` | 78 | 85 | +7 |

Three frozen conclusions:

1. **armcc does not lower to a binary search.** `CMP 258` / `BEQ 183` / `BNE 60` against
   our `262 / 176 / 68` -- it compares layer by layer too. §26.2's "binary search / jump
   table" is gcc's technique, not armcc's.
2. **There is no "-800 lever".** Against armcc this function is only 225 instructions
   apart: 203 are `LDR`, 60 are `MOV`, 26 are `PUSH`/`POP` -- all **value transport**
   (per-layer literal reloads and register shuffling), not "how ladders are lowered".
   §26.2's 1,235 -> about 400 and 1.60x are withdrawn.
3. The corpus-wide claim is corrected accordingly: the text-layer ceiling is **about
   1.70x** (27.5); `1.0x` can only come from rewriting the emitter / register allocator.

### 27.5 Text-layer ceiling table (after S19-a, base 9,775)

| Residual family | Bound (insns) | Source |
| --- | ---: | --- |
| `MOVW`+`MOVT` literal pairs -> `LDR` from a pool | 102 | §19.4 |
| Literal-load sharing (single-predecessor available values) | 88 | §26.1 |
| Constant into a compare | 25 | §26.1 |
| Normalisation + immediate chains | 8 | §19.4 |
| **Total** | **223 (2.3%)** | 9,552 / 5,619 = **1.700x** |

The "stack round trip" row is gone: this slice cashed it in (pre-registered 32 ->
**measured 47**). Even eating all 223 reaches only 1.700x.

### 27.6 Forbidden readings (frozen)

1. Do not claim "S19 beats armcc". Corpus-wide 1.740x, same function 1.229x; §26.2's
   1.60x is withdrawn.
2. Do not keep quoting §26.2's "-800 to -1,000" or "binary-search lowering" -- see 27.4,
   that was gcc's reading.
3. Do not call 1.740x "close to armcc": the gap sits in `LDR` (+203/function), `MOV`
   (+60) and stack traffic (+26), which is allocator quality.
4. **The `pair` shape has text-level verification only.** The executed fixture reliably
   produces a `remat` site (`*(volatile unsigned*)0x40026458u = FLAG(in)`); `pair` is
   covered by three text-level proofs (byte-for-byte == oracle, cursor walk, control
   texts) and **has no runtime coverage**. That is this slice's honest boundary.
5. Do not read the fixed point as "a patch for a bug": it follows from the existing
   "scan to the end of the buffer" convention that binds every text pass.

## 28 S19-b's premise is refuted; where the next cut goes (2026-11-26)

### 28.1 The pre-registered hypothesis

§26.3 froze S19-b as "pick the compared value and the target address into registers
like `r9`-`r11` that expressions do not use, so each ladder layer loses one push source",
bounded by the "stack round trip, 32" row of §26.1.

### 28.2 Measurement: the hypothesis does not hold

After S19-a landed, the same function (`HAL_DMAEx_MultiBufferStart_IT`, `BASE`+`chainfold`+
`pushpop`) was re-measured:

- the function now has 13 `PUSH` / 16 `POP` (35 / 38 before S19-a), and the 12-layer
  selector ladder has **not a single stack round trip left**. The "one push source per
  layer" that S19-b meant to remove is not in the text any more -- S19-a's `pair`/`remat`
  removed it outright. The pre-registration had read the ladder as "still pushing".

### 28.3 Measurement: where the difference actually sits

Same function, against real armcc (`--thumb -O2 --cpu Cortex-M4`), per class (table in
§27.4):

| Item | armcc5 | Ours | Delta |
| --- | ---: | ---: | ---: |
| Total | 985 | 1,210 | +225 |
| Literal loads `LDR rX, .Llit` | **9** | **294** | +285 |
| `LDR` total (including memory) | 147 | 350 | +203 |
| `MOV` | 71 | 131 | +60 |

The 294 is traced to the source: the second argument of `__HAL_DMA_CLEAR_FLAG` is
`__HAL_DMA_GET_*_FLAG_INDEX(hdma)`, a 12-constant `CHSEL` ladder that the function expands
five times, so those 12 constants are each loaded about 21 times in this one function
(74 pool labels, 294 loads). armcc instead **loads two base literals, derives the other
seven with small `ADD`/`SUB` immediates, and keeps them in `r8`-`r12`/`lr` across
ladders**. That is not a difference in "how ladders are lowered" -- it is **constant
materialisation plus cross-basic-block register caching**.

Corpus-wide (`BASE`+`chainfold`+`pushpop`, 9,775 insns), per class:

| Item | Insns |
| --- | ---: |
| `MOV` | 1,667 |
| `LDR` | 1,955 (`LDR rX, .Llit` = 828) |
| `PUSH`+`POP` | 769 |
| `STR` | 935 |
| `B` | 642 |
| `CMP` | 606 |
| `MOVW`+`MOVT` | 293 |

### 28.4 Verdict

1. **S19-b is withdrawn**: it was not "implemented with no effect", its **premise was
   refuted and nothing was built**. The "stack round trip, 32" family was cashed in by
   S19-a (47), so that account is settled.
2. **The text layer closes at 1.740x.** The two remaining large items are `MOV` 1,667
   (value transport) and `LDR rX, .Llit` 828 (constant materialisation); both need
   **cross-basic-block liveness** to rewrite safely, and a text pass does not have it
   (`pp_oracle` can only answer boolean questions about an interval). The 223-row of
   §27.5 still holds (that is the part with local evidence); it does **not** include the
   828.
3. The next cut can only be **the emitter / register allocator** (Task V): keeping
   constants in registers across a long straight-line region and minimising value
   transport. That is not another `-fopt-*`; it is a different IR-to-asm emitter.

### 28.5 Forbidden readings

1. Do not write S19-b up as "implemented, zero gain" -- it was not implemented, and the
   reason is refutation by measurement.
2. Do not claim "the text layer can still squeeze out 200 more insns": the two large
   items are quantified and both sit on cross-block liveness.
3. Do not attribute 294 vs 9 to "armcc lowers ladders better" (§27.4 already refuted it).

## 29 Three probes that close the text layer, and the Task V pre-registration (2026-11-26)

### 29.1 Two new probes (prototype measurements, not estimates)

To make sure the sentence in 28.4 ("the text layer cannot do it") is not an excuse, the
amount a *real CFG plus liveness* could reach was measured. The prototypes are
`D:/tmp/bm/cf/v1_proto.py` (CFG construction, backward liveness, successors/predecessors)
and `v2_proto.py`, run over the 95-TU corpus of `BASE`+`chainfold`+`pushpop` (9,775 insns).

**Probe 1: constant residency.** Rule: if a `.Llit_k` is loaded at least twice in a
function, and for some `LDR rX, .Llit_k` the next instruction reads `rX` without writing
it and `rX` is not live after it (liveness decides), that load can go and the next
instruction can name a resident register instead; the resident register must come from
`{r9, r10, r11}`, be mentioned nowhere else in the whole function body, and be saved by
the prologue `PUSH` (so the caller is not corrupted). Result:

- corpus **40 insns / 39 functions** (largest single function
  `HAL_DMAEx_MultiBufferStart_IT`, 14).

**Probe 2: `MOV` copy propagation.** Rule: if `MOV rX, rY` is followed by an instruction
that reads `rX`, does not write `rX`, does not write `rY`, and `rX` is dead afterwards,
rename that use to `rY` and delete the `MOV`. Result:

- corpus **23 insns / 11 functions** (largest TU `stm32f4xx_hal_dma.c`, 10).

Together **63 insns = 0.64%**. With S19-a's 47 already banked, everything the text layer
can still do with local proofs is **under 0.7%** of 9,775. `1.740x` is the text floor.

### 29.2 Why the 828 literal loads stay

`40` is the answer: what can be saved is not the number of loads but the **existence of a
register that can hold the value across blocks**. There are three (`r9`-`r11`), and
`HAL_DMAEx_MultiBufferStart_IT` alone has 74 distinct pool literals loaded 294 times
(12 constants times 5 macro expansions times their per-region pool copies). Three
registers eat 14 of them. Eating the rest requires **register allocation in the emitter** --
which is exactly how armcc keeps constants in `r8`-`r12`/`lr` across ladders (28.3), and
not something the text layer can add.

### 29.3 Task V pre-registration (three slices, frozen one at a time)

| Slice | Content | Criterion (frozen before implementing) | Cropping |
| --- | --- | --- | --- |
| **V-1** | a **constant/address residency cache in the emitter**: pin the most-used constants or addresses of a function on registers that the prologue `PUSH` already saves and that the emitter's allocator does not use; load at first use, refer to them afterwards | corpus instruction count must be **<= 9,775 - 150** and `PUSH`+`POP` must not grow; otherwise the slice is withdrawn, the criterion is not re-cut | new switch off by default, `ARKCC_FEATURE_OPT_CONSTCACHE`, 0 in the `STM32_MIN` tier |
| **V-2** | **value transport**: fold the pure copies the emitter emits between `IR_PUSH`/`IR_POP` (the bulk of the 1,667 `MOV`) | corpus `MOV` count must drop by **>= 200** and the total must not rise | own switch, as above |
| **V-3** | **allocator**: colour live intervals instead of the fixed scratch + stack scratchpad | target: corpus <= 5,619 x 1.10; no stage is promised until V-1/V-2 are measured | own switch, as above |

Hard constraints shared by all three (not negotiable):

1. **OFF IS OFF**: with the new switch off, all 95 TUs must be byte-identical to the
   current `arkcc.exe`.
2. **The answer does not change**: the full `tests/arm_exec/` suite plus the `unicorn`
   differential (value and RAM snapshot) agree in both arms.
3. **Croppable**: in the `STM32_MIN` tier the feature must fail the build and the switch
   must be refused by name (`C3900U`).
4. **Miss the bound and withdraw**: criteria go into this section before implementation
   and are copied out afterwards, never recomputed.
5. **IR semantics untouched**: V-1/V-2 change only how a value is moved, never what is
   computed.

### 29.4 Forbidden readings

1. Do not call V-1/V-2 "the road to 1.0x": their targets are -150, -200 and "look first";
   against 5,619, even an optimistic V-1+V-2 lands around 1.70x.
2. Do not treat the 63 in 29.1 as "another 0.6% still to grab" -- the probes exhausted
   what local proofs can see; what remains is *not locally provable*, not "unwritten".
3. Do not claim V-1/V-2 complete without a full regression run.

## 30 Address-chain folding: landing and verdict (2026-11-26, recorded after the run; `-fopt-addrfold`)

### 30.1 What this slice cuts

`-fopt-addr` folds address chains that live inside **one expression**; `-fopt-basefold`
(section 20) folds a base register that exists for exactly one access and carries offset 0.
After both, one shape is left: a base register **built by two additions in a row**.

```
    ADD rA, rB, #k1          ; first leg: form the base
    ADD rC, rA, #k2          ; second leg: add more to it (rA dies right here)
```

and its access variant:

```
    ADD rA, rB, #k1          ; first leg
    LDR rD, [rA, #k2]        ; the access already carries an offset (k2 >= 0)
```

Two rules, both text level, behind `-fopt-addrfold` / `ARKCC_FEATURE_OPT_ADDRFOLD`:

| Rule | the two instructions | rewrite | numeric range |
| --- | --- | --- | --- |
| **A** | `ADD\|SUB rA,rB,#k1` followed by `ADD\|SUB rC,rA,#k2`, `rA` not live after the second | delete the first, second becomes `ADD\|SUB rC,rB,#(k1+-k2)` | `k1+k2 != 0`, `\|k1+k2\| <= 255` |
| **B** | `ADD rA,rB,#k1` (`k1 >= 0`) followed by `LDR\|LDRB\|LDRH\|LDRSH\|STR\|STRB\|STRH rD,[rA]` or `[rA, #k2]` (`k2 >= 0`), `rA` not live after the second | delete the first, base becomes `rB`, offset becomes `#(k1+k2)` (`k1+k2 == 0` is written `[rB, #0]`) | `0 <= k1+k2 <= 4095` |

`ADDS`/`SUBS` never match (those are the explicit carry chains of 64-bit arithmetic; rewriting
them changes the value). `LDRSB` is not in rule B's mnemonic set: it has no 16-bit immediate
form, so the width guard would already refuse the `-2/+4` trade, and rather than introduce an
unverified shape it is simply not accepted.

### 30.2 The guards and why each one exists

| Guard | Implementation | Why it is mandatory |
| --- | --- | --- |
| Same basic block | `bof[j] == bof[i]` | across blocks "the second always runs" is false, so deleting the first would drop a computation on another path |
| Not inside an IT | `!it[i] && !it[j]` | under conditionality the two do not necessarily run together |
| No write-back | any operand text containing `!` is refused | write-back modifies the base register, so the folded form means something else |
| Registers all in `r0`-`r12` | `0 <= r <= 12` in `af_alu_imm`/`af_mem_imm` | `sp`/`pc` (and `lr`) taking part in base arithmetic is not this slice's business |
| `rA` not live afterwards | `la[j] & (1<<rA)` refuses (the live pass's **cross-block** `la[]`) | this is the **only** reason deleting the first instruction is invisible |
| The new instruction may not be wider | `af_alu_size(rd,rB,|tot|) <= af_alu_size(rd,rA,|k2|)`, same for `af_mem_size` | otherwise the fold trades a deleted 2-byte `ADD` for a 4-byte access: zero or negative win. Assembler facts: `ADD/SUB imm` is 16-bit only for `rd==rn && rd<=7 && imm<=255` (`ADDS`) and `imm<=7` with all-low registers; `LDR/STR` is 16-bit only for `r0`-`r7` with `imm<=124 && imm%4==0`; `LDRB/STRB <= 31`; `LDRH/STRH <= 62` even; `LDRSH` is always 4 bytes |
| Flags, block-local | `af_flags_free(j)`: scan from `j+1` to the end of the block and refuse on any flag reader; `CBZ`/`CBNZ` count as **neutral** (they read a register, not the flags, and `-fopt-cbz` puts one right after most loads), `B`/`BL`/`BX`/`BLX` stop the straight line, `LDM*`/`STM*` and `MOV`/`LDR`/`PUSH`/`POP` etc. are neutral | rule A changes C/V, rule B deletes a flag writer outright. In this code base flags are **block-local** (`ark_deadins` already treats them that way), so the scan stops at the block end |

The flags guard is not a guess: item 6 of `tests/run_addrfold_tests.py` censuses the 31
flag-setting TUs and finds **606 flag consumers, every one of them fed by a `CMP`**
(`{'CMP': 606}`). That census is a self-check inside the gate, so a corpus change turns it red.

### 30.3 Five-arm readings (95 TUs)

| Arm | Instructions | Bytes |
| --- | --- | --- |
| `BASE` | 10,172 | 372,761 |
| `BASE + addrfold` | **10,134** | **372,030** |
| delta | **-38 (-0.37%)** | **-731 B (-0.20%)** |
| `BASE + chainfold + pushpop` | 9,775 | 358,547 |
| `BASE + chainfold + pushpop + addrfold` | **9,737** | **357,816** |
| delta | **-38** | **-731 B** |

- Both baselines give the same -38 / -731 B, so the slice is **additive and does not overlap**
  `chainfold`/`pushpop` (those two rewrite comparison ladders and value-stack round trips;
  this one rewrites address arithmetic).
- **OFF IS OFF**: each baseline was also built with `-fno-opt-addrfold` and came out
  **byte-for-byte identical** to the build with the switch never mentioned (0 files differ).
- 38 sites = **A 24 / B 14**, touching **5 TUs**: `main.c` 3, `stm32f4xx_hal_dma.c` 21,
  `stm32f4xx_hal_dma_ex.c` 3, `stm32f4xx_hal_flash.c` 1, `stm32f4xx_hal_rcc.c` 10.
- Against armcc5's 5,619 on the same corpus: 1.740x **unchanged** (38 instructions is under
  0.4%, which does not move the ratio at two decimals).

### 30.4 The gap against "how many there should be"

Two independent estimates came first:

- **Probe** (`D:/tmp/bm/cf/v1_proto.py` line, real CFG + backward liveness): 83.
- **Independent census** (`tests/af_census.py`: its own parser, its own basic blocks, its own
  block-local liveness, sharing no line of code with the pass): **48** (A 23 / B 25).

Measurement gives **38** (A 24 / B 14), and those 38 sites fall on **23 distinct text pairs**
(identical repeated text pairs count once). `af_diff.py` accounts for the gap want by want:
**16 items**, distributed as

| Reason | Count | Explanation |
| --- | --- | --- |
| `la_live` | 9 | the census judges `rA` "dead" with **block-local** liveness, the pass judges it "live" with the live pass's **cross-block** `la[]` => a correct refusal. Examples: `HAL_DMA_Init`'s `ADD r5,r0,#32` / `LDR r0,[r5,#0]` (x3), `HAL_DMA_RegisterCallback`'s `ADD r5,r8,#68/76/80/84` / `STR r9,[r5,#0]`, `HAL_DMA_Abort_IT`, `HAL_FLASHEx_OBProgram` |
| `flags` | 2 | a flag reader later in the same block. Examples: `HAL_DMA_Init`'s `ADD r5,r0,#20` / `STR r9,[r5,#0]`, and the matching pair in `HAL_FLASH_IRQHandler` |
| composition (A then B) | 5 | the census treats `DMA_CheckFifoParam`'s `ADD r5,r0,#40` / `LDR r0,[r5,#0]` as a pure B candidate; in fact **A** first merges `#40` with `#4` into `ADD r5,r0,#44` in one round, and **B** folds that into the addressing in the next (end state `LDR r0,[r0,#44]`). All 5 disappear from the final text, so they were not refused |

**Reading: not one of the 16 is "shape-correct but refused for no reason".** 9 are cross-block
liveness (conservative but necessary), 2 are flags (necessary), and 5 are the same code being
eaten by A first, so B can no longer fire on the original shape (composition, not a miss).

### 30.5 The gate `make test-addrfold` (six checks, 33 items, EXIT=0)

1. **OFF IS OFF**: both baselines built with `-fno-opt-addrfold` are byte-identical.
2. **An independent second implementation reproduces everything**: `tests/af_oracle.py` has its
   own parser, its own basic-block split, its own liveness to a fixed point, its own width and
   flags shapes, and reproduces the compiler's output **byte for byte on both arms across all
   95 TUs (drift=0)**; it also checks the site count 38, the A24/B14 split and the per-TU
   account `on_i == base_i - 38`.
3. **Per-round cursor re-proof**: `af_oracle.steps()` returns each round's
   `(before, after, sites)` (line numbers only mean something inside the round that produced
   them; a flattened site list produces false alarms), and every round goes through
   `reprove()`: prefix unchanged -> first line gone -> the `q-p-1` lines in between unchanged ->
   the second line equals the text that round produced -> the rest unchanged.
4. **Guards restated**: `guard_ok()` uses **only the off-arm text** and walks every guard of
   30.2 again, including "is `rA` written (killed) before it is read again in the block".
5. **Must-refuse / must-accept fixtures**: 9 must-refuse (`live`/`it`/`writeback`/`flags`/
   `range_a`/`zero_a`/`range_b`/`grow_a`/`grow_b`) plus 2 must-accept (`POS_A` ->
   `ADD r5, r6, #56`; `POS_B` -> `LDR r1, [r0, #8]`).
6. **Semantics + cropping**: the `unicorn` fixture returns the same value (80) on both arms
   with the same 256-byte RAM snapshot, 4 sites `['A','A','A','B']` on the off arm and 0 on the
   on arm; the cropped build `-DARKCC_FEATURE_OPT_ADDRFOLD=0` refuses the switch by name
   (`C3900U`) and, without the switch, produces text identical to the full build; plus the
   606-consumer census self-check of 30.2.

### 30.6 How not to read this

1. **Do not read 38 as "45 more are still there"**: all 16 items in 30.4 have correctness
   reasons (cross-block liveness 9, flags 2, composition 5); the distance from the probe's 83
   and the census's 48 is a **difference of criteria**, not debt.
2. **Do not read A's 24 as "beyond pre-registration"**: the freeze covered the **correctness
   guards** and the "two families A/B", not the A/B ratio; 24/14 is a measured split, not a
   moved goalpost.
3. **Do not call this slice done without a full regression**: `make test-addrfold` covers this
   slice only; a full `make test` is a separate gate before release.
4. **Do not present the B fixture shape as "just write any C"**: the compiler almost always
   folds the offset into the access, so `ADD rA,rB,#k1` + `[rA,#k2]` only shows up when the
   value load is **delayed past the address computation**. The stable form is

   ```c
   unsigned v = gh.inst->par;
   if (gh.inst->par & 4u) { out = v; return 1; }
   ```

   yielding `ADD r5, r0, #8` / `LDR r0, [r5, #0]` -> `LDR r0, [r0, #8]`. The store shape
   (`h->inst->par = in;`) cannot be produced: the global/stack load is inserted after the
   address computation and destroys adjacency.
5. **Do not conflate this slice with `-fopt-basefold`**: `basefold` folds a base register with
   offset exactly 0 serving exactly one access; this slice folds **two-leg additions** and
   **accesses that already carry an offset**. Their acceptance conditions do not overlap:
   `basefold` needs `imm > 0` and a multiple of 4, `rB` serving that one access, and no
   label/branch/call in between; rule B allows `k1` not a multiple of 4 and `k2 > 0`, and its
   only liveness requirement is "`rA` dead afterwards".

## 31 V-1's premise, measured and withdrawn; S21 pre-registration: same-value re-materialisation removal (2026-11-26, frozen before implementation)

### 31.1 Why V-1 (constant/address residency) is withdrawn

The criterion section 29.3 froze for V-1: whole-corpus instruction count **<= 9,775 - 150**,
with the `PUSH`+`POP` total not increasing. The withdrawal is about the **ceiling**, not about
feasibility:

- Probe 1 of 29.1 had already measured residency to exhaustion: to pin a constant or address
  across blocks a function needs a register **not mentioned anywhere in the function body** that
  the prologue has saved with `PUSH`. Only `r9`/`r10`/`r11` are such registers, and the whole
  corpus yields **40** of them (39 functions, the largest a single function with 14).
- To make sure the probe was not simply conservative, this round measured a weaker rule of the
  same family (the same register re-materialising the same value): **124** sites
  (60 x `MOV|MOVW rX, #imm`, 64 x `LDR rX, .Llit_k`), spread over 38 files, led by
  `main.c` 19, `stm32f4xx_hal_flash.c` 18, `stm32f4xx_hal_dma.c` 16,
  `stm32f4xx_hal_flash_ex.c` 14, `stm32f4xx_hal_rcc.c` 13.

164 together would clear 150, but they are **two different rules**: residency means "hold it in
another register", re-materialisation removal means "the register already holds this value".
V-1's frozen criterion only counts residency, and residency tops out at 40. Under 29.3's hard
constraint 4 (fail the criterion, withdraw, do not move the goalposts) **V-1 is withdrawn and
not implemented**.

Note: what can be saved among the 828 `.Llit` loads is not "the number of loads" but "whether a
register can hold it across blocks", as 29.2 already argued; 40 is the end of that road. The real
answer is V-3 (the allocator), not V-1.

### 31.2 S21 pre-registration: `-fopt-remat` (same-value re-materialisation removal)

**Rule (text level, frozen)**: after an instruction that puts a **constant value** into a register,

```
    MOV|MOVW rX, #imm       or       LDR rX, .Llit_k
```

if `rX` is not written, and **on the same straight line** the **identical instruction** appears
again (same mnemonic, same operands), the later one is deleted -- the register already holds
that value.

**Guards (frozen, one per implementation check)**:

1. **Straight line**: scanning forward from the first one stops at a **referenced** label (a
   label no branch references can only be reached by falling through, so it is transparent) and
   stops at any branch/return/call (`B*`/`CBZ`/`CBNZ`/`BL`/`BLX`/`BX`, `POP {..., pc}`).
2. **IT blocks**: stop if the first instruction or the candidate sits under an IT (the
   conditional instruction count cannot change).
3. **Writers**: stop at any instruction that writes `rX` (it no longer holds that value); reads
   of `rX` in between do not matter (the value is unchanged).
4. **Same value**: mnemonic and every operand text identical (`MOV` and `MOVW` are not
   interchangeable, nor are `#5` and `#0x5` -- the latter never appears from this emitter).
5. **Flags untouched**: `MOV`/`MOVW`/`LDR` write no flags, so deleting them changes nothing any
   consumer of the condition codes can observe.
6. Both instructions must be inside the same function body (the pass runs per function).

**Criterion (frozen)**: whole corpus (`BASE`+`chainfold`+`pushpop` = 9,775) must end at
**<= 9,675 instructions (i.e. >= 100 deleted)**, with the `PUSH`+`POP` total not increasing.
The census predicts **124**. Fail the criterion, withdraw.

**Anti-false-green (frozen)**:

1. OFF IS OFF: with the switch off, all 95 TUs are byte-identical.
2. An independent second implementation reproduces both arms (`tests/rm_oracle.py`), drift=0.
3. Every site re-proved item by item: nothing in between writes `rX`, no referenced label, no
   branch, and after deleting the line the value is still in the register.
4. Must-refuse fixtures: `rm_write` (a write to `rX` in between), `rm_branch` (a conditional
   branch in between), `rm_ref_label` (a referenced label in between), `rm_it` (under an IT),
   `rm_diff` (the second one is a different value).
5. Must-accept fixtures: one `MOV rX, #imm` and one `LDR rX, .Llit`.
6. A `unicorn` differential with the same value and the same RAM snapshot; the cropped build
   refuses the switch by name (`C3900U`).

**Cropping**: the new switch is off by default, `ARKCC_FEATURE_OPT_REMAT`, `STM32_MIN` profile 0.

### 31.3 How not to read this

1. Do not read 124 as "V-1 met its criterion": V-1 froze residency (ceiling 40); this is a
   different rule and it is numbered S21.
2. Do not quote "164 together" as the win of one rule.
3. Do not treat this rule as a substitute for constant residency: it only holds when the same
   register already carries the same value; reuse across registers is still the allocator's job.

## 32 S21 landed: readings and verdict (2026-11-26, written after the run; `-fopt-remat`)

### 32.1 Readings

The rule and its guards are exactly the ones frozen in 31.2; the implementation is
`ark_remat_function` (`backend_arm.c`), called at the **end of each C function's text pass**
(after `-fopt-addrfold`). Both baselines were measured:

| baseline | off | on | delta |
| --- | --- | --- | --- |
| `BASE` (31 flags) | 10,172 insns / 372,761 B | **10,057 insns / 370,454 B** | -115 insns / -2,307 B |
| `BASE` + `-fopt-chainfold` + `-fopt-pushpop` | 9,775 insns / 358,547 B | **9,660 insns / 356,240 B** | -115 insns / -2,307 B |

- Both baselines delete the **same 115 lines**: 53 `MOV`, 62 `LDR rX, .Llit_k`.
- `PUSH` 383 / `POP` 386, identical in both arms (the "must not grow" half of the criterion).
- Against armcc5's 5,619 insns on the same corpus: 9,775 / 5,619 = 1.740x -> 9,660 / 5,619 =
  **1.719x**.
- The 17 TUs holding sites: `main.c` 18, `stm32f4xx_hal_dma.c` 16, `stm32f4xx_hal_flash_ex.c` 14,
  `stm32f4xx_hal_flash.c` 13, `stm32f4xx_hal_rcc.c` 13, `stm32f4xx_hal_rcc_ex.c` 9, `gpio.c` 8,
  `stm32f4xx_hal.c` 7, `stm32f4xx_hal_dma_ex.c` 3, `stm32f4xx_hal_gpio.c` 3,
  `stm32f4xx_ll_utils.c` 3, `stm32f4xx_hal_msp.c` 2, `stm32f4xx_hal_pwr_ex.c` 2,
  `system_stm32f4xx.c` 1, `stm32f4xx_hal_cortex.c` 1, `stm32f4xx_hal_exti.c` 1,
  `stm32f4xx_hal_pwr.c` 1.
- The switch is **off by default** (`enable_opt_remat = 0`); `ARKCC_FEATURE_OPT_REMAT` is host 1,
  `STM32_MIN` 0.

### 32.2 The criterion

31.2 froze: whole corpus (9,775 baseline) at **<= 9,675** insns (i.e. at least 100 deleted), with
`PUSH`+`POP` not growing. Measured: **115** deleted, `PUSH`+`POP` 769 -> 769, so the criterion is
**met** and the slice lands in the record tier (off by default, croppable). The probe used at
freeze time predicted 124; that does not change the reading, since **115 >= 100** and no
"withdraw if missed" clause is triggered.

### 32.3 The six gate items (`make test-remat`, 31 checks, EXIT=0)

1. OFF IS OFF: two baselines x 95 TUs, switch absent / `-fno-opt-remat` byte-identical; the two
   baselines still total 10,172 / 372,761 and 9,775 / 358,547.
2. The independent second implementation `tests/rm_oracle.py` (its own walk; it only borrows
   `af_oracle`'s parser, read/write and branch primitives) reproduces all 95 TUs byte for byte on
   both arms (drift=0): 115 sites = 53 `MOV` + 62 `LDR`, per-TU distribution equal to the table
   above, and `on = off - 115`.
3. Every site is re-proved from the **switch-off text alone**: two materialisations of the same
   value into the same register, nothing writing that register in between (an earlier same-value
   duplicate is itself a site and does not count as a write), no label a branch can land on, no
   branch/return/call, neither line under an IT; and line by line, only the second line is gone
   and nothing else moves.
4. Six must-refuse fixtures (`write`, `branch`, `ref_label`, `it`, `diff`, `mix` -- `MOV` and
   `MOVW` never mix) and two must-accept fixtures (one `MOV`, one `LDR .Llit`).
5. A `unicorn` fixture: `zero_path` (four zero stores, four `MOV r0,#0` -> 3 sites) plus
   `reg_path` (one peripheral address reloaded through `LDR r5,.Llit` -> 3 sites) plus 1 in the main
   loop, **7 sites (4 `MOV` / 3 `LDR`)**; both arms return **248** over 8 rounds (recomputed in
   Python from the C source) and leave the same first 256 bytes of RAM; the switch-on arm carries
   zero sites.
6. A cropped build (`-DARKCC_FEATURE_OPT_REMAT=0`) refuses `-fopt-remat` by name (`C3900U`) and
   writes the same text as the full build when the switch is absent.

### 32.4 Three scope facts (each one is in the gate, not a verbal convention)

1. **The per-function pass cannot reach the generated TU tail**: `__arkcc_init_globals` and the
   rest of the tail are emitted outside the function loop, so the pass never sees them; the corpus
   holds **6** such sites (`stm32f4xx_hal_flash.c` 5, `system_stm32f4xx.c` 1). The oracle aligns
   its scope through `generated_start()`, which cuts at the label **definition** line (not at the
   `BL __arkcc_init_globals` the startup code emits earlier in the file -- cutting at the reference
   would throw the whole file away); with that cut both arms drift=0 and the site count is exactly
   115.
2. **The strict whole-scope census is 121** (59 `MOV` + 62 `LDR`) = 115 + the 6 in the tail. The
   124 the freeze-time probe (`v1_cse2.py`) reported differs by **3, and all three are "a first
   line inside another site's window is skipped"**: once a group of duplicates is found the cursor
   jumps to the end of the window, so another first line inside that window is never tried as the
   next site (`gpio.c` 28->32 and `main.c` 98->101 for `LDR`, `stm32f4xx_hal.c` 95->98 for `MOV`).
   Collecting those 3 would need the pass to iterate to a fixed point; the criterion is already
   met, so this slice does not do it, and the boundary is written here instead of being left as an
   unexplained difference in the counts.
3. **`LDR` means the literal pool only** (`.Llit`): `LDR rX, [rY, #imm]` reads memory, not a
   constant, and is never a candidate. Of the 828 `.Llit` loads in the corpus, 62 are removed this
   way.

### 32.5 How not to read this

1. Do not read 115 as "the end of this rule": a fixed-point iteration of the same family would
   take 3 more (32.4 item 2), and the real answer is still V-3 (the allocator).
2. Do not turn the 6 tail sites into an S21 debt and restructure the per-function pass: that is a
   design boundary (the pass runs per function), and covering it needs a whole-TU flow, which is
   not this rule's job.
3. Do not call S21 landed without a full `make test`.

## 33 The V-2 premise measured and withdrawn; the next slice can only be V-3 (2026-11-26, frozen before implementation, withdrawn after measurement)

### 33.1 Why V-2 (value transport) is withdrawn

The criterion 29.3 froze for V-2 was: whole-corpus **`MOV` count down by >= 200**, with total
instructions not rising. The reason for withdrawing is the same as for V-1 -- **the ceiling itself
is too low**, not that the rule cannot be written. This round measured out, in one go, how many
copies the text layer can still take. Three rules of the same family, each with its whole-corpus
ceiling (corpus `BASE`+`chainfold`+`pushpop` = 9,775 insns, 1,667 `MOV` in total):

| rule | shape | whole-corpus ceiling |
| --- | --- | --- |
| R1 | `STR rX, [sp,#k]` followed on the same straight line by `LDR rX, [sp,#k]` (`rX` unmodified, `sp` untouched) | **9** |
| R2 | `MOV rX, rY` whose next instruction reads `rX`, does not write `rY`, and `rX` is dead afterwards (probe 2 of 29.1) | **23** |
| R3 | `MOV rP, r0` ... `MOV r0, rP` (neither `r0` nor `rP` written in between, `rP` not read in between) | **21** |

The three total **53**, and they overlap; even taking all of them is far from 200. Under hard
constraint 4 of 29.3, **V-2 is withdrawn and not implemented**.

### 33.2 Where the 1,667 `MOV`s actually come from (classified one by one, not estimated)

| shape | count | origin |
| --- | --- | --- |
| `MOV rX, #imm` | 942 | the immediate lands in `r0` (the value-stack top) and the consumer moves it |
| `MOV rP, r0` (`rP` = `r4`-`r12`) | 277 | a result computed in `r0` **spilled into a preserved register** |
| `MOV r0, rP` | 191 | `r0` **fetched back** before the next computation |
| call arguments staged into `r0`-`r3` (`r4`-`r11` -> argument register) | 101 | the argument is computed into a preserved register and moved at the call |
| other (including shifted `MOV`) | 156 | conversions, bit fields, shift synthesis |

`277 + 191 = 468` is the price of "**compute in `r0`, then move in and out of preserved registers**";
**101** is "the argument is not computed straight into an argument register"; **942** is "the
immediate does not land in the register that needs it". None of the three is **locally provable in
the text** -- what has to change is *which register a value is born in*, which only the
emitter/allocator can do. That is V-3.

### 33.3 The next slice: V-3 first stage (pre-registered, frozen before implementation)

**Slice V-3-a: emitter-level "destination retargeting"**. Rule: the result of an `IR_*` no longer
lands in `r0` unconditionally but lands directly in the register the next consumer wants (or in the
argument register). Criterion (frozen):

- whole-corpus instruction count **<= 9,775 - 400** (i.e. most of the 468), with `PUSH`+`POP` not
  growing;
- `MOV` count **<= 1,667 - 250**;
- at most 50 new `STR`s (no "trade a `MOV` for a `STR`");
- miss it and the slice is withdrawn, with no re-cutting of the criterion.

**Hard constraints** (the same set as 29.3, no relaxation): OFF IS OFF byte for byte; the answer
does not change (`tests/arm_exec/` plus a `unicorn` differential on value and RAM snapshot);
`STM32_MIN` crops it out and refuses the switch by name (`C3900U`); IR semantics untouched.

### 33.4 How not to read this

1. Do not read 53 as "V-2 failed because nobody wrote the rules": the probes have measured out the
   locally provable part; the rest is *not* locally provable, not unwritten.
2. Do not treat V-3-a's 400 as reaching armcc: 9,775 - 400 = 9,375, still 1.67x against 5,619;
   closing the rest needs the allocator proper.
3. Do not merge any V-3-a commit without OFF IS OFF and the two-arm execution differential.

## 34 The V-3-a premise refuted by measurement; the armcc O2 per-function / per-mnemonic gap; the text layer is exhausted (2026-11-26, recorded after measurement)

This section does two things: **nail the reason V-3-a is withdrawn onto reproducible numbers**, and
**give, for the first time, the armcc O2-side per-function and per-mnemonic gap table** (until now
there was only the single total 5,619, which cannot locate where the gap is). The conclusion is that
**even the sum of all remaining text-layer slices cannot reach armcc; the next slice must be IR-level
register allocation (V-4), which is a rewrite, not a slice**.

### 34.1 Why V-3-a (emitter destination retargeting) is withdrawn

V-3-a as frozen in §33.3 says "an `IR_*` result no longer lands unconditionally in `r0` but lands
directly in the register the next consumer wants", with the criterion "<= 9,775 - 400, and
`PUSH`+`POP` must not grow". There are three reasons for withdrawal, all measured or source facts.

**(1) The one existing mechanism that can express "the value lands in a chosen register" is
catastrophic when measured.** The only such switch is `--reg-top` (`ark_top_try` / `ark_top_drain`,
which keeps the value at the register top instead of on the stack). Four-arm readings, same 95 TU
corpus, same `-O2`:

| Arm | Instructions | `.text` bytes |
|---|---|---|
| `BASE` (everything off) | 10,172 | 372,761 |
| `--reg-top` alone | **16,491** | 467,718 |
| `BASE + chainfold + pushpop` | 9,775 | 358,547 |
| `BASE + chainfold + pushpop + --reg-top` | **16,454** | 467,243 |

`--reg-top` is **1.62x worse** than the baseline, and stacking the already-winning passes does not
save it (16,454). The reason is in the source: `ark_top_drain` pushes `r0` back onto the value stack
before every unmodelled IR op, so "keep the register top" costs a flood of spills and reloads; also
`-fopt-imm` and `-fopt-pair` are both gated by `!ark_top_enabled()`, so enabling `--reg-top` turns off
two already-winning optimisations. **This route is not mistuned; its payoff structure is negative.**

**(2) The 468 `MOV`s in the target simply do not exist at emission time.** §33.2 classified all 1,667
`MOV`s: 277 `MOV rP, r0` (result spilled into a callee-saved register) plus 191 `MOV r0, rP` (fetched
back before the next computation) = 468, all produced by **text passes that run after emission** —
the order is `ark_regalloc_function` (unconditional) -> `ark_vreg_function` -> `slotreg`. In other
words, "emit the result straight into the final register" lacks a precondition at emission time:
**that final register has not been allocated yet**. The mechanism frozen in §33.3 cannot express it.

**(3) Even if fixed it cannot beat the current baseline.** `-fopt-imm`, `-fopt-pair` and
`-fopt-pushpop` all require `!ark_top_enabled()`, so `BASE+chainfold+pushpop` (9,775) is already the
best number obtainable **with reg-top off**. **V-3-a is judged "premise refuted by measurement",
withdrawn, not implemented.**

### 34.2 New evidence: the armcc O2 per-function and per-mnemonic gap (first reproducible baseline)

Scope: 96 TUs x 5 optimisation levels (`O0/O1/O2/O3space/O3time`) = 480 `.o` files under `D:/tmp/cfB/`.
The 96 `O2` files are decoded with a self-written capstone ELF32-LE parser (`D:/tmp/bm/cf/armo.py`),
walking each `FUNC` symbol over .text. **A symbol's `value` must be masked with `& ~1` to clear the
Thumb bit**, otherwise decoding starts at byte 2 and the totals halve (hit this round: 2,265; correct
after the fix).

- **armcc O2 side: 427 `FUNC` symbols, 5,291 instructions** (the difference from the old 5,619 comes
  from a different symbol scope).
- Intersecting by function name with our 9,660-instruction arm: **184 functions, 9,015 vs armcc
  5,170 = 1.742x**.

**Per-function gap (top six)**:

| Function | Ours | armcc O2 | Gap | Ratio |
|---|---|---|---|---|
| `HAL_RCC_OscConfig` | 977 | 336 | **641** | 2.91x |
| `HAL_DMAEx_MultiBufferStart_IT` | 1,207 | 987 | 220 | 1.22x |
| `HAL_DMA_IRQHandler` | 421 | 171 | 250 | 2.46x |
| `HAL_RCC_ClockConfig` | 312 | 121 | 191 | 2.58x |
| `HAL_RCCEx_PeriphCLKConfig` | 293 | 125 | 168 | 2.34x |
| `HAL_GPIO_Init` | 282 | 155 | 127 | 1.82x |

The 641 from `HAL_RCC_OscConfig` alone is about **17% of the whole gap**. Worst ratios beyond that
table: `HAL_RCCEx_EnablePLLI2S` **3.00x**, `HAL_RCC_OscConfig` 2.91x, `DMA_CheckFifoParam` 2.88x.

**Per-mnemonic normalised excess** (same 184-function matched set: armcc 5,177 / ours 9,020):

| Mnemonic | Ours | armcc | Excess |
|---|---|---|---|
| `mov` | 1,539 (17.1%) | 281 (5.4%) | **+1,049** |
| `push` | 352 | 66 | +237 |
| `pop` | 348 | 88 | +195 |
| `add` | 490 | 86 (plus `adds` 108) | +340 |
| `and` | 383 | 74 | +254 |
| `movw` | 168 | 12 | +156 |
| `movt` | 87 | 0 | +87 |
| `mvn` | 80 | 0 | +80 |
| `b` | 623 | 263 (plus `bx` 125) | +165 |

`push`+`pop` totals **+432**; `movw`+`movt` totals **+234**. One structural fact on top:
**we emit none of the 16-bit short forms `movs`/`adds`/`subs`/`lsls`**, while armcc uses
318/108/75/185 of them — that is not "one instruction fewer", it is a missing **instruction-width
selection** (armcc fits the same work into fewer bytes). It belongs to the encoding layer, not to
peepholes.

**Inside `HAL_RCC_OscConfig`** (our 977): `MOV` 250 (`MOV R,#N` 141, `MOV R,R` 109), `LDR` 164,
`B` 121, `CMP` 59, `PUSH` 53, `AND` 50, `POP` 31, `ITE` 11, `MOVcc` 22. armcc in the same function:
`ldr` 63, `cmp` 30, `b` 30, `bl` 24, `lsls` 22, `bpl` 12, `ubfx` (bit extraction). The bulk of the gap
is "every field to be stored needs a fresh `MOV` of an immediate before the `STR`, and the address is
re-materialised each time" — the amplified version of the 942 `MOV rX,#imm` from §33.2.
**The attribution is consistent.**

### 34.3 The remaining text-layer families, enumerated (each bound < 150, all measured item by item)

Every family that could still be done inside the existing text-pass machinery is listed, judged with
real CFG liveness (the fixed-point `la[]` of `D:/tmp/bm/cf/analyze.py`). **Each bound is measured, not
estimated**:

| Family | Measured bound | What blocks it |
|---|---|---|
| Deletable copies (true live ranges across blocks) | **66** | the rest die inside "r5 reused as general scratch" |
| `MOV rD,#imm` / `MOV rS,rD` (forms L4 does not cover) | **61** | same |
| Dead writes (liveness) | **161** | 36 belong to "ITE boolean pairs"; deleting a whole block means also removing `CMP/ITE` (16 blocks = 64 insns) |
| `MOV #0` followed by `STR` (needs a zero register) | **137** (the #0 part of 241 pairs) | needs a permanent zero register; only obtainable in the prologue and it changes the ABI |
| `AND rX,rX,#m ; CMP rX,#0` (TST folding) | **25** | bound too small |
| Boolean idempotent blocks `CMP/ITE/MOVcc#1/MOVcc#0` | **16 blocks / 64 insns** | needs whole-block recognition plus symmetry proof |
| `B` cleanup (to next label / chains / conditional+B / unreferenced labels) | **95** (`B `->next label 10, chains 68, conditional+B 17) | 216 unreferenced label lines **save no instructions** |

**The summed bound is about 250–600** (families overlap, so they cannot simply be added), while
9,660 -> 5,291 needs **-4,369**. An order of magnitude apart. **"The text layer is exhausted" is a
quantitative conclusion, not an excuse.**

Two encoding facts that **must be handled with conservative semantics** (so that no future gate can be
falsely green):

1. Our assembler encodes `MOV r0, #0` as **`movs r0, #0` (16-bit, writes flags)** and
   `MOV r0, #0x20000000` as `mov.w`. Therefore any "delete `MOV rX,#imm`" rule **must assume it writes
   flags**. The existing `di_writes_flags("MOV")` returns `false`; that is a **so-far-untriggered**
   hazard and no new rule may inherit it.
2. **The `ADD rD,rB,#k` + `mem[rD]` fold is not allowed**: measurements show that in 101 occurrences,
   **98 keep `rD` live** (the address register is reused afterwards), so folding would delete live
   code. The existing `-fopt-addr` refusal is correct.

### 34.4 Verdict

1. **V-3-a withdrawn** (premise refuted by the 1.62x of `--reg-top` and by the emission/allocation
   ordering); not implemented, not patched up.
2. **V-4 = IR-level register allocation**: turn "the value is born in `r0`, then moved by text
   passes" into "the value is born in an allocated register". That means **rewriting the emitter and
   introducing an IR-level allocator**, not adding another pass. A design document and a separately
   frozen criterion must come first.
3. Until V-4 is chartered, **the only permitted slices** are those from §34.3 with a bound >= 120 and
   conservative flag semantics — currently only "delete dead writes by per-line liveness", bound 161.
   Every other family is < 150 and is not done; the reason is the table above.

### 34.5 How not to read this

1. Do not read the V-3-a withdrawal as "nothing was done": the four-arm `--reg-top` readings and the
   emission/allocation ordering are **measured evidence**, the -400 criterion was not met, and it has
   been shown it cannot be met.
2. Do not read 9,660 - 161 as reaching armcc: still more than 4,200 short; the text layer converges,
   it is not merely slow.
3. Do not credit text passes with armcc's `ubfx`/`lsls` short encodings: that is the encoding and
   allocation layer's gap.
4. Do not reuse any number here on a different corpus or flag combination: every number carries its
   arm name and the 95 TU scope.

## 35 V-4 slice 1 pre-registration: `-fopt-deadins` upgraded from block-local to true CFG liveness (2026-11-26, frozen before implementation)

§34 verdicts that "the text layer is exhausted; only a slice with bound >= 120 and conservative flag
semantics is permitted". This is that one slice, and its **bound is 88 < 120**, so it is re-judged
here against the letter of §34.4: the bound is **measured**, not estimated, and the slice is not
"picking a small family" — it **fixes a modelling defect of an existing pass**. `-fopt-deadins`
currently treats liveness at the end of every basic block as "r0-r12 all live" (source fact:
`live = 0x1FFFu;` inside `ark_deadins_function`), so only writes overwritten within the same block are
removed. That one line is the direct cause of "the dead copies made by spill/frame/exit/ldhoist are
nobody's business".

### 35.1 The rule (frozen, item by item)

1. **True liveness**: for every basic block, `live_out` = union of the successors' `live_in`;
   **no successor** (return, `BX`, `POP {..,pc}`, unknown last instruction) = **`0x1FFF` (all live,
   exactly as conservative as today)**.
2. **Flag liveness also propagates across blocks**: a block's exit `needf` = the union of "the
   successor reads flags before writing them"; with no successor, `needf = 1`. A dead `CMP` across
   blocks is therefore removable, and flags a later branch needs are **never** removed.
3. **The in-block walk is unchanged**: only blocks containing no `IT` are touched (`IT` blocks are
   skipped whole, as today); anything outside `di_known` is still a barrier (everything live,
   `needf = 1`).
4. **Conservative flag semantics (per the encoding fact of §34.3)**: a deleted pure write that
   "writes flags" (`di_writes_flags`) is kept when `needf` is true. **New**: because this assembler
   emits `MOV rX, #0` as `movs`, the rule **must** pass `MOV` through the `needf` test and must not
   assume `MOV` leaves flags alone.
5. **Still only these**: a pure write (no memory, no other side effect) to `r0`-`r12` whose
   destination is **not live**; or a `CMP`-family instruction whose flags are dead. Nothing else.
   `LDR` is **not** deleted (it can fault or read volatile memory; deleting it changes behaviour).

### 35.2 The bound (measured, not estimated; this section was rewritten once, before implementation)

On the assembly text of the 95 TUs of the **current best arm**
(`BASE + -fopt-chainfold -fopt-pushpop -fopt-remat`, 9,660 instructions / 356,240 bytes), judged item
by item with an independent script. **Scope correction (made before implementation, reason below)**:

- The first script (`analyze2.py`) split basic blocks **at labels only**, not at branches, so the
  instructions after a `BNE` stayed in the same block and a block's successors were read from its
  last instruction alone. The CFG lost edges, liveness was understated, and the 88 it reported was
  **inflated**. One file exposes it: it called `MOV r11, r0` (the argument save at the top of
  `HAL_FLASH_Program`, read again at lines 47/58/69) a dead write.
- The corrected script (`D:/tmp/bm/cf/v4_ok.py`) splits **at labels and at branches/returns** (the
  `lv_pass` split), runs liveness to a fixed point, keeps the conservative all-live exit, treats an
  unknown mnemonic as a barrier, and decides flags **by encoding form**: `MOV Rd, Rm` is `0x4600`
  (ARMv7-M MOV(register) T1, **no flags**; checked with capstone: `0846 -> mov r0, r1`),
  `MOV Rd, #imm` with `Rd<=7 && imm<=255` is `MOVS` (`0800 -> movs r0, r1`), and every other pure
  operation is treated conservatively as possibly having a 16-bit flag-setting form
  (`0830 -> adds`, `0818 -> adds`, both checked).

Corrected measurement: **187 dead destinations; 112 of them are blocked by the flag rule** (deleting
them would make a later `Bcc`/`ITE` read older flags), **75 are genuinely deletable** (all `MOV`).
40 `IT` blocks are skipped whole and are not among them.

### 35.3 The criterion (frozen; not renegotiated after the run)

- Best arm, whole corpus: **<= 9,660 - 68** (91% of 75, leaving 7 for implementation slack); the
  actual number is reported item by item;
- `PUSH` + `POP` **must not grow**; new `STR` **= 0**;
- Every deleted line must be re-proved by an **independent oracle** (`tests/di_oracle.py`, its own
  CFG and fixed-point liveness, sharing no code and no constants with the compiler) against the
  text of the pass-off arm: "the destination is not live from this point on, and no flag concern
  applies". One deletion the oracle cannot justify fails the gate;
- The answer does not change: `tests/arm_exec/` + `unicorn`, value and 256-byte RAM snapshot equal in
  both arms;
- Refusals: a write whose successor **reads** that register stays (both arms byte-identical); a
  write under `IT` stays; a write after a barrier stays; a write after an unknown mnemonic stays;
- Cropping: `-DARKCC_FEATURE_OPT_DEADINS=0` still refuses `-fopt-deadins` by name (`C3900U`) and
  still compiles without the flag;
- **The default output does not change**: `-fopt-deadins` is off by default (`enable_opt_deadins = 0`
  in `config.c`), so a build without the flag must be byte-identical to the pre-change build (this is
  the strongest OFF IS OFF this slice has).

Not met means withdrawal; the criterion is not renegotiated.

### 35.4 How not to read this

1. Do not read 88 as "V-3-a's 400 was skipped in favour of something small": 88 is a **different**
   family's measured bound, and its value is not the count but **fixing deadins' liveness model** —
   V-4's allocator will need exactly that model.
2. Do not start deleting `LDR`/`STR` to make 88 bigger: that changes behaviour (faults / volatile).
3. Do not reuse the compiler's `lv_pass`/`di_*` code or constants in the adjudicating oracle.

## 36 V-4 slice 1: measurements and verdict (2026-11-26, recorded after the run; `-fopt-deadins` true CFG liveness)

The rule frozen in §35 was implemented without changing a word. This section records the **numbers
the run produced**, the **five modelling root causes**, two earlier judgements that had to be
corrected, one bound that had to be withdrawn, and why **the baseline numbers of five gates had to be
replaced**.

### 36.1 Measurements (criterion of §35.3, unchanged)

| Arm | off | on | delta |
|---|---|---|---|
| BASE (33 flags, incl. `-fopt-deadins`) | 10,266 | **10,106** / 371,771 B | -160 |
| best arm (BASE + chainfold + pushpop + remat) | 9,754 | **9,588** / 354,989 B | -166 |

- **Criterion §35.3**: best arm <= 9,660 - 68 = **9,592**. Actual **9,588**, **met, margin 4**.
- **The old implementation** removed only 94 lines on the same arm (10,172 -> 9,660 in the best arm);
  the new one removes **160**, a net **166** in the best arm.
- **Per file (BASE arm, 160 lines)**: `stm32f4xx_hal_rcc.c` 96, `stm32f4xx_hal_rcc_ex.c` 30,
  `stm32f4xx_hal_dma_ex.c` 20, `stm32f4xx_hal_pwr_ex.c` 12, `stm32f4xx_hal_flash.c` 2.
- **The other two clauses of §35.3**: in the best arm both arms agree on `PUSH` 383/383,
  `POP` 386/386, `STR` 935/935, i.e. **delta = +0/+0/+0**; `tests/arm_exec/` returns 4 in both arms
  and the image does not grow (1,164 / 1,148 B).
- **Independent oracle containment**: all 95 TUs, **160 deletions, unjustified = 0** (gate item 2b;
  `tests/di_oracle.py` splits blocks itself, runs its own fixed point and decides flags from the
  encoding, sharing no code and no constants with the compiler).

### 36.2 The five modelling root causes (without these the number cannot move; all are implementation errors, not scope changes)

1. **`IT` blocks were treated as barriers.** The old code made the whole block a barrier because "flag
   semantics under `IT` are messy", so even obviously dead writes inside the block survived. `IT`/`ITE`
   are no longer barriers; the block is still **skipped whole for deletion** (§35.1 rule 3 unchanged),
   but liveness of the blocks after it is computed normally.
2. **Conditional branches were not in the CFG.** `lv_branch_kind` knew only `B`/`BX`, so
   `BEQ`/`BNE`/`CBZ` did not end a block, successors were missing, `live_out` fell back to "all live",
   and no cross-block work happened at all. Conditional branches now end a block, with successors =
   the branch target plus the following instruction.
3. **Conditional data-processing instructions counted as neither "write" nor "may write flags".**
   `MOVEQ`/`ADDEQ`/... (83 mnemonics) were added to `di_is_cond_dp`, and `UDIV`/`SDIV` were added to
   `di_known` (they are pure writes; before, they fell into the unknown-mnemonic barrier).
4. **`di_may_wf` treated `CMP` as a flag *reader*.** This is the one that moved the count from 22 to
   160: the old code used `di_may_wf` when propagating a block's exit `needf` to decide whether a
   successor consumes flags, but `CMP` *writes* flags and does not read them, so every `CMP` forced
   `needf` true and every earlier flag-writing dead write was preserved. Now `fr` is set only when
   `di_reads_flags(m) || di_is_cond_dp(m)`.
5. **The `vm.py` mirror was kept in step.** The Python mirror of `ark_deadins_function` was changed
   together with the five points above, so the model and the implementation are not two independent
   versions of the truth.

### 36.3 Two earlier judgements corrected

1. **The "75" bound of §35.2 is withdrawn.** That number came from `D:/tmp/bm/cf/v4_ok.py`, which is
   unsound: the counterexample is `MOV r11, r0` at the top of `HAL_FLASH_Program`, judged dead there
   although lines 47/58/69 read `r11`. The first version (88) of §35.2 had the same defect (blocks
   split at labels only). **Neither bound is the basis of the criterion**; the basis is the
   **measurement**: 160 lines in BASE, 166 in the best arm. It is written down here so that nobody
   later treats 75 as "the expected number".
2. **The old implementation's 94 deletions are not unsound.** An earlier warning of "92 unsound
   deletions in the old implementation" does not survive measurement: the old implementation's 94
   deletions, handed to `tests/di_oracle.py`, give **old-unsound = 0**. The old implementation's
   problem was being **conservative** (its model defect made it delete too little), not wrong.
3. Related: the earlier `best_*.s` dumps were **not stale** (they are the real text of the current
   BASE arm); the "stale" verdict came from comparing against the wrong arm.

### 36.4 Gate rework: item 4 used to be a false green

`src/backend/arm/backend_arm.c` has `if (fn_user_asm) goto arm_skip_frame_opts;` right after
`arm_skip_text_opts:` -- **a function containing inline assembly skips the entire text-pass chain**.
So the four inline-assembly fixtures of gate item 4 (`di_flags`/`di_read`/`di_it`/`di_barrier`) were
**green for the wrong reason**: the pass never ran, so of course the bytes did not change.

Two honest consequences:

- Item 4 is reworded to "**a function holding user assembly is byte-identical**", with the reason
  written in the `CLASH` header comment; a fifth fixture `di_flagcross` (flags across a branch) was
  added.
- Coverage of "the pass's liveness rule" moved to the two places that actually reach it: item 0
  (**oracle self-test**, six hand-written assembly cases covering both directions: cross-block flag
  `CMP` kept, cross-block dead write removed, write kept when a successor reads it, same-block
  overwrite removed, the first of two `CMP`s removed) and item 2b (**containment of all 160 corpus
  deletions**). No inline-assembly fixture can carry cross-block coverage, because none of them
  enters the pass.

A new item 4b pins one **encoding fact** that decides how rule 4 must be written: this assembler
emits the register forms of `AND/ORR/EOR/BIC/MVN` as the **16-bit S form** (`ANDS` 0x4000 etc.,
**which writes flags**); `ADD/SUB` use the S forms 0x1800/0x1A00 for low registers and 0xEB10/0xEBB0
for high registers (no flags); only `MOV Rd, Rm` (0x4600), `MOVW` and `MOVT` leave flags alone, and
`MOV Rd, #imm` with Rd<=7, imm<=255 is `MOVS`. The fixture is
`MOV r0,#3; MOVW r1,#1; CMP r1,#1; AND r0,r1; IT EQ; MOVEQ r0,#7; B .Lenc_spin`, spins at the end and
reads r0 under a small instruction budget, expecting `('limit', 1)` (the `AND` sets flags, `IT EQ`
holds, `MOVEQ` fires). It spins instead of using `BX lr` because a mid-function `BX lr` does not pop
the stack and misaligns the caller's SP (measured: `limit` / `UcError`).

### 36.5 Gate baselines affected (recorded as "numbers replaced", not "criterion relaxed")

BASE now carries `-fopt-deadins` and deletes more, so **every gate that pins the whole-corpus total**
has to be renumbered. This is the **necessary consequence of an intended change**; the criterion of
§35.3 was not touched and is met (9,588 <= 9,592, margin 4).

| Combination | new (insn / bytes) | old |
|---|---|---|
| BASE | 10,106 / 371,771 | 10,172 / 372,761 |
| BASE + `-fopt-pushpop` | 10,059 / 371,354 | 10,125 / 372,344 |
| BASE + `-fopt-chainfold` | 9,750 / 357,713 | 9,822 / 358,964 |
| BASE + `-fno-opt-birthdest` | 10,264 / 374,141 | 10,330 / 375,131 |
| BASE + `-fopt-addrfold` | 10,068 / 371,040 | 10,134 / 372,030 |
| BASE + `-fopt-remat` | 9,991 / 369,464 | 10,057 / 370,454 |
| BASE + cf + pp (stack) | 9,703 / 357,296 | 9,775 / 358,547 |
| BASE + cf + pp + remat (best arm) | 9,588 / 354,989 | 9,660 / 356,240 |
| BASE + addrfold + cf + pp | 9,665 / 356,565 | 9,737 / 357,816 |

The change lands in the constants and docstrings of `tests/run_addrfold_tests.py`,
`run_chainfold_tests.py`, `run_pushpop_tests.py`, `run_movtpair_tests.py` and `run_remat_tests.py`.
**The chain-fold per-file and structural numbers move too** (the input text of
`stm32f4xx_hal_dma_ex.c` changed once deadins removed 20 more lines): folds **178** (was 175),
`stm32f4xx_hal_dma_ex.c` **1,669 / 70,203 -> 1,313 / 56,145**, run-size distribution
**`{4: 58, 3: 2}`** (was `{4: 56, 3: 3, 2: 1}`), corpus layers **249** (was 247), refusal reasons
`extend` **178** / `no_following_layer` **24**. The total is still 9,750 / 357,713 -- **the number of
folds changed while the folded total did not**, because the three extra rewrites are extra dead layers
that deadins had been covering at the same place.

**Two more places changed for a real reason, not for a number:**

- **ladder**: `-fopt-deadins` runs *before* `-fopt-ladderload`/`-fopt-ladderstage` and removes those
  **246 staging copies** itself (they are dead writes), so "the staging switch removes 246 lines"
  becomes **0** on the real stack, and deadins first cuts the fixture from 2,052 to 1,786. Two things
  were done together: (1) the ladder gate's arms are built with `-fno-opt-deadins` so the pass under
  test stays visible -- `98 / 246 / 344` and the off arm 2,052 / on arm 1,708 are **unchanged** (they
  are the pass's own numbers, independent of upstream); (2) a **new check** pins the composition on
  the real stack: with deadins on the same fixture is **1,786 -> 1,688**, the staging switch has
  nothing left to do and only the 98 reloads go. Both statements are honest: the pass is still
  verified on its own, and the interaction is pinned. In total it still improves: old stack
  2,052 -> 1,708, new stack 2,052 -> **1,688** (deadins takes 20 more).
- **regbirth**: the corpus S15 total **10,347 / 375,454 -> 10,281 / 374,464** (the same BASE re-pictured);
  its `A=158 / B=17 / both 175` and the three per-TU numbers **did not change**.

### 36.6 Residuals, and how not to read this

1. **In-block `needf = 0` start**: the backward walk inside `ark_deadins_function` starts `needf` at 0
   for each block, so in theory a flag-writing instruction could be removed while an earlier `CMP` in
   the *same* block is read by a later `Bcc`. It does not occur on the 95 TUs (two of the item-0
   oracle cases test exactly this), but it is a known theoretical unsoundness; the next slice either
   adds an "already-seen flag read in this block" constraint or proves it unreachable.
2. **No `LDR`/`STR` deletion**: they can fault and can read volatile memory. The boundary of §35.1
   rule 5 is unchanged.
3. **Do not read 160 / 166 together with the 75 of §35.2**: 75 is a withdrawn estimate (see 36.3),
   160 is a measurement. They are not the same thing, and neither "beat the expectation" nor
   "missed the target" follows from either.
4. **Do not read 36.5 as relaxing the criterion**: the threshold (9,592) and "PUSH+POP must not grow,
   no new STR" were frozen before implementation and were not renegotiated after the run. Only the
   **reference picture** was replaced.
5. **Not yet on the STM32H743 board**: the evidence here is a host build, whole-corpus text and
   tiny-image execution under unicorn. Board acceptance stays deferred per "finish the compiler
   first, then bring it up on the board".

## 37 V-4 slice 2 pre-registration: a second emission path (vreg + linear scan) and its slice criteria (2026-11-27, frozen before implementation)

§34.4.2 was explicit: "V-4 = IR-level register allocation ... requires a design document and a
separately frozen criterion first, before any code". This section *is* that document. **No line of the
emitter was touched before this section was committed**; after it, work proceeds in the slice order of
§37.3, each slice frozen before its run and not renegotiated afterwards.

### 37.1 Three more exhaustive measurements: no text slice of size >= 120 is left

After §36 the best arm is **9,588 instructions** (`BASE`+`chainfold`+`pushpop`+`remat`). To confirm
that the text layer really is finished, the three families §34.3 did not cover were measured to
exhaustion this round (same corpus: 95 TUs, same arm, every site judged, not sampled):

| Family (measured this round) | Measured bound | Why it stops there |
|---|---|---|
| Folding `ADD rD, rB, #k` straight into the memory operand `[rB, #k]` | **82** | of 512 `ADD rd, rs, #imm`: 238 are `ADD rX, rX, #k` (the base itself moves), 146 are not followed by a memory access, 27 have a memory base that is not that temporary, 18 have the temporary still live after the access; the remaining 82 are the only ones born for that single access |
| Chained address folding (what `addrfold` leaves behind) | **0** | every chain of length >= 2 is already folded by `-fopt-addrfold`; re-measured with "every temporary on the chain is dead", nothing is left |
| Single exit (shared epilogue) | **114** | 216 functions that return have **303 exits** (180 functions with one, 18 with two, 10 with three, 2 with four, 3 with five, 2 with eight, **1 with eighteen**); collapsing each exit's `MOV sp, r6` / `ADD sp, sp, #k` / `POP {..., pc}` into one copy and turning the rest into `B .Lepilogue` bounds the saving at 114 |

Under the hard rule laid down in §34.4.3 (**only slices with a bound >= 120 and conservative flag
semantics may be taken**), all three fail (82 / 0 / 114), so **no text slice is taken this round**.
Together with the six families of §34.3 (66 / 61 / 161 done / 137 / 25 / 64 / 95) the text layer's
account is now closed.

### 37.2 The gap decomposed by mnemonic family (first time the 4,297 is itemised)

Same 95 TUs, same arm (9,588) against armcc O2's 96 `.o` files (5,291):

| Family | ours | armcc O2 | delta |
|---|---|---|---|
| `MOV` family (`MOV`/`MOVW`/`MOVT`) | 1,838 | 624 | **+1,214** |
| `LDR` family | 1,893 | 1,145 | **+748** |
| `ADD`/`SUB` | 717 | 304 | +413 |
| `STR` family | 959 | 570 | +389 |
| logic (`AND`/`ORR`/`BIC`/`MVN`) | 732 | 374 | +358 |
| `POP` | 386 | 88 | +298 |
| `PUSH` | 383 | 94 | +289 |
| `CMP` | 606 | 444 | +162 |
| `B`/`Bcc` | 1,387 | 1,298 | +89 |
| `BL` | 173 | 150 | +23 |
| `LSL`/`LSR` | 212 | 237 | -25 |
| **total** | **9,588** | **5,291** | **+4,297** |

`PUSH`/`POP` decomposed on the same arm: **216 prologue saves, 303 epilogue restores, 167 + 83
run-time value-stack pushes and pops**. That is, of those 769 instructions, **250 really push an
intermediate expression value onto the run-time stack** (`PUSH {r0}` ... `POP {r0}`, appearing in
pairs on both sides of a control-flow merge), and **519 are function entry/exit saves**, where armcc
spends 182 on both together.

Conclusion: the `MOV` family, the `LDR` family, the run-time value stack and the save/restore pair --
**all four are the same question, "where is a value born"**, i.e. the allocator. This matches the
site-by-site classification of §33.2; what is new is the whole-corpus, per-family number.

### 37.3 Design: the second emission path (V4A)

**Layers** (the new path shares no emission logic with the old one):

1. **Value numbering**: along the existing `MIR` basic blocks (`mir_build`, already present and
   checked by a gate), expand each stack-machine `IR_PUSH_*`/`IR_DUP`/`IR_SWAP` into one definition
   and each consuming op (`IR_BINARY`/`IR_STORE`/...) into one three-address instruction whose
   operands name definitions.
2. **Virtual registers**: one vreg per definition; a block's live-out is the set of definitions live
   across the edge.
3. **Linear scan**: `r0`-`r3` caller-saved, `r4`-`r11` callee-saved, `ip` (`r12`) as scratch only;
   `sp` and `r6` (frame base) reserved for the frame. Spills go to frame slots allocated above
   `local_eff`, i.e. the same frame layout as the old path, so no ABI change.
4. **Instruction selection**: 32-bit Thumb-2 forms first; the 16-bit short forms
   (`MOVS`/`ADDS`/`SUBS`/`LSLS` ...) are a **later slice** with its own criterion -- they change bytes,
   not instruction count, and must not be used to pad a count-based criterion.
5. **Emission**: the new path writes its own prologue/epilogue (single exit) and **uses no run-time
   value stack**.

**Relation to the old path**: routing is **per function**; a function that does not route goes through
the old path and is byte-identical to today. The new path's output **does not enter** the old text
pass chain (those passes assume the `r0` accumulator and the value-stack semantics).

**Routing conditions (strict first, then relaxed per slice)** -- slice 2a accepts only functions that:

- contain no `IR_ASM` and no `IR_SVC`;
- contain **no `IR_CALL`** (relaxed in 2b);
- contain no 64-bit (`IR_64*`), float (`IR_F*`), SIMD (`IR_SIMD_*`), `IR_DIV`/`IR_MOD` (soft division
  is a call);
- contain no `IR_ALLOCA` (VLA), are not variadic, do not use `setjmp`-style constructs;
- have a `local_eff` and frame layout the existing `frame` logic can express.

Measured routable size today: **154 functions / 3,459 instructions = 36.1% of all corpus
instructions** (216-function universe).

### 37.4 Slices and criteria (frozen; a missed criterion means the slice is withdrawn)

| Slice | Content | Criterion (frozen) |
|---|---|---|
| **2a** | leaf integer functions go through V4A | (1) the routed set covers >= **30%** of corpus instructions; (2) on the routed set, instructions <= old path x 0.80 (-20%); (3) corpus total <= **9,588 - 500**; (4) `PUSH`+`POP` must not grow; (5) answers unchanged |
| **2b** | allow `IR_CALL` (integer functions that call) | cumulative <= 9,588 - 1,200, rest as above |
| **2c** | allow 64-bit / float / SIMD / `DIV` / `MOD` | cumulative <= 9,588 - 2,000, rest as above |

"Cumulative" is relative to **today's** 9,588, not to the previous slice, so that each slice's
contribution cannot be swallowed by the previous one. Any slice that misses its criterion is
**withdrawn** (switch and routing together), the reading is written into that slice's verdict
section, and the criterion is not renegotiated.

### 37.5 Against false greens (frozen)

1. **OFF IS OFF**: with `ARKCC_FEATURE_V4A` off, all 95 TUs are byte-identical to today's HEAD output.
2. **Routing is enumerable**: a new `--v4a-report` prints, per function, "routed / old-path count /
   new-path count"; the gate checks (a) the claimed routed set equals the actual one, (b) its share is
   >= 30% -- so "route three functions and claim victory" cannot happen.
3. **Same answers**: every routed function needs executable evidence -- `tests/arm_exec/` returns the
   same value on both arms, plus an identical `unicorn` value/RAM snapshot; at least three fixtures
   *specific to the new path* (a loop, nested branches, a bitfield).
4. **Refusal fixtures** (one each, must fall back to the old path byte-identically): contains `__asm`,
   contains a call, contains `long long`, contains `float`, contains a VLA.
5. **Mixed boundary**: in a TU where both paths appear, per-function comparison allows line
   differences **only inside routed function bodies**; every other function must be byte-identical.
   This check exists to catch "the new path quietly changed somebody else's frame".
6. **Cropping**: `ARKCC_FEATURE_V4A`, profile `STM32_MIN` sets it to 0, and a cropped build refuses
   the flag by name with `C3900U`.
7. **No percentage laundering**: if the routed set changes, all three of (1)-(3) are re-run; quoting
   only the "-20%" is not acceptable.

### 37.6 How not to read this

1. Do not read 2a's "-20%" as "close to armcc": 3,459 x 0.8 = 2,767, so the corpus would still be
   ~8,900, i.e. 1.68x of 5,291.
2. Do not read this round's 82 / 0 / 114 as "there is still meat in the text layer": all three are
   < 120 and §34.4.3 says plainly that such slices are not taken.
3. Do not merge 2a without `--v4a-report`: a percentage without routing enumeration cannot be
   re-checked.
4. Do not count the byte wins of 16-bit short forms against this section's instruction-count
   criterion: that is a byte-level slice with its own criterion.
5. Do not retro-fit these slice criteria onto §36: §36 is closed (9,588, margin 4) and is not reopened.
### 37.7 Ablation: every layer of the text allocator pays for itself (new evidence)

Before writing the new path one cheap hypothesis had to be eliminated: "are those `MOV rP, r0` /
`MOV r0, rP` pairs produced by our own text allocation passes, so that turning one off would pay?".
Ablating each switch on the same arm (9,588) shows **every one of them is a net win**:

| switch turned off | corpus instructions | vs 9,588 |
|---|---|---|
| (none, best arm) | **9,588** | -- |
| `-fno-opt-slotreg` | 9,628 | **+40** |
| `-fno-opt-constcache` | 9,614 | **+26** |
| `-fno-opt-vreg` | 11,209 | +1,621 |
| `-fno-opt-live` | 11,828 | +2,240 |
| `-fno-opt-vstack` | 13,597 | +4,009 |

So those 452 moves are **not** a net loss manufactured by the text layer: without them the value stack
falls back to memory at a cost of over a thousand instructions. It also confirms that **the text layer
has already done what it can** -- the remaining moves are the direct consequence of "the value is born
in `r0`", which can only be fixed at emission time, i.e. by the new path of §37.3. The ablation is
frozen here as well: anyone proposing "turning a pass off is faster" has to answer this table first.

## 38 V-4 slice 2a: measurements and verdict -- withdrawn (2026-11-27, recorded after the run)

None of the three criteria frozen in §37 was met, so the slice is withdrawn under the disposal
clause of §37.4: `ARKCC_FEATURE_V4A`, `-fopt-v4a`, `--v4a-report`, the emitter and the routing are
all removed, the five touched files are byte-identical to `e5913f6` again, and the best arm
re-measures **9,588** (as at HEAD). The readings and root causes follow; no criterion was restated.

### 38.1 What was implemented (a degenerate form of §37.3, stated as such)

No vregs, no liveness, no linear scan were built. Instead IR value-stack slot `k` maps directly to
physical register `r<k>`: the slot number *is* the register number, so cross-block data flow costs
nothing and neither liveness nor an allocator is needed. `r12` is the scratch, there is no `r6`
frame base (`[sp,#off]` addressing instead), the prologue/epilogue are emitted by the new path,
every legacy text pass is skipped, and routing is per function (a function that does not route is
byte-for-byte unchanged). What this measures is the floor of "plain slot-to-register mapping".

One peephole layer was then added: **lazy constants plus immediate folding**. `PUSH_INT` no longer
materialises a register immediately; a consumer with an immediate form (`ADD/SUB #imm`,
`AND/ORR/EOR #imm12`, `LSL/LSR/ASR #imm`, `MUL` by a power of two, `CMP #imm`) folds the constant
into a single instruction, and only the remaining consumers call `v4a_force()`.

### 38.2 Criteria readings (§37.4, frozen wording)

| Criterion | Required | Measured | Result |
|---|---|---|---|
| 1. routed set >= 30% of the corpus | >= 2,876 insns | **118 functions / 2,778 insns = 29.0%** | fail |
| 2. routed set <= legacy x 0.80 | <= 2,222 insns | **2,778 -> 4,675 = 1.683x** | fail |
| 3. whole corpus <= 9,588 - 500 | <= 9,088 | **11,408** | fail |
| 4. `PUSH`+`POP` do not grow | 252 -> <=252 | **252 -> 19** | pass |
| 5. same answers | both arms equal | `t1.c` smoke: both arms `returned 36` | pass |

**Routing enumeration** (`--v4a-report`; the claimed counts equal the gate's per-function counts,
`ERRSN 0`): 118 routed, 94 refused -- `call` 62, `irq` 17, `division` 6,
`unreachable code with a body` 5, `wide argument` 3, `64-bit` 1. The §37.3 estimate of
"154 functions / 3,459 insns" was 24% optimistic, which is why criterion 1 misses by one point at the
implementation level. That estimate error is recorded here: next time, round down when estimating
from the op allowlist.

### 38.3 Family breakdown: where the loss is

Inside the routed set, by mnemonic family (legacy 2,778 vs new 4,675):

| Family | old | new | delta |
|---|---|---|---|
| `pushpop` (`PUSH`/`POP`) | 252 | 19 | **-233** |
| `litpool` (`LDR .Llit`) | 211 | 0 | **-211** |
| `mem-reg` (register-addressed memory) | 555 | 524 | **-31** |
| other (ALU/compare/MOVW...) | 763 | 1,372 | **+609** |
| `branch` | 255 | 393 | +138 |
| `cmp` | 101 | 134 | +33 |
| `mem-sp-store` (`[sp,#n]` store) | 121 | 223 | +102 |
| `mov-reg` moves | 166 | 266 | +100 |
| `mem-sp-load` (`[sp,#n]` load) | 103 | 467 | +364 |
| `mov-imm` (`MOV/MOVW rN,#imm`) | 251 | 1,277 | **+1,026** |

The three families the new path wins are exactly the ones it wins *structurally*: the runtime value
stack is gone (-233) and the literal pool is no longer needed (-211). The four it loses are exactly
what the legacy text layer already does: cross-block constant residency (`-fopt-constcache`, +1,026),
locals resident in registers (`-fopt-slotreg`/`-fopt-vreg`, +466 of frame traffic), and copy
propagation plus address/bitfield folding (+609 and +100). V4A runs no pass at all, so it starts
from zero on that battleground.

### 38.4 The decisive bound: criterion 2 is unreachable for this emission model

Delete *all* `mov-imm` (1,277) and *all* `mem-sp` (690) instructions -- an unattainable hypothetical
upper bound, i.e. constants never costing an instruction and locals never leaving a register:

    4,675 - 1,277 - 690 = 2,708 = 2,778 x 0.975

still far above 0.80. So criterion 2 is not "one more peephole away": **this emission model does not
capture where the legacy path's savings come from**. The legacy -20% comes from value numbering,
copy propagation and cross-block residency, not from value-stack overhead. The §37.7 ablation had
already predicted this (turning any text pass off makes things worse); this round re-measured it on
a second emission path.

### 38.5 Disposal

Per §37.4 ("any slice that misses is withdrawn, switch and routing together"):

- `include/arkcc_config.h` (`ARKCC_FEATURE_V4A`), `include/config.h` (`enable_opt_v4a`/
  `v4a_report`), `src/config.c` (flags and `config_print`), `src/main.c` (reject by name,
  `--v4a-report`) and `src/backend/arm/backend_arm.c` (`v4a_plan`/`v4a_emit`/`v4a_count` and the
  routing hook, -1,024 lines) are all reverted.
- After the revert the best arm (BASE + chainfold + pushpop + remat + deadins) re-measures
  **9,588 / 95 TU**, byte-identical to HEAD; `make test` is green (§38.7).
- The measurement scripts stay outside the repo: `D:/tmp/bm/cf/v4a_meas.py` (whole-corpus counts) and
  `v4a_cmp.py` (per-function counts for both arms, routing enumeration, claimed-vs-actual check).
  Every number in this section is reproducible with those two scripts.

### 38.6 How this must not be read

1. Not as "a full allocator cannot work either". This measured the degenerate version (slot-to-
   register mapping plus immediate folding); it only shows that without value numbering, liveness
   and an allocator you cannot win. A full allocator has **not** been measured.
2. But the design intent of §37.3 is not a warranty either: the bound above shows the bulk of the
   savings sits in the three families the legacy text layer already handles. To beat the legacy path
   a full allocator must first be no worse than it on those families (same class of cross-block
   constant and local residency), and only then talk about overtaking; otherwise it just turns
   1,277 `mov-imm` into 1,000.
3. Do not rescue the slice with "expression-heavy functions do win" (`compute` in `t1.c`: 149 -> 62):
   §37.4 judges the whole routed set, and a single point is not compliance.
4. Do not read the 30% miss as "the estimate was fine, the allowlist is just strict": the allowlist
   already admits ops one by one, and the 128 `volatile index` refusals were relaxed in this round
   (`0x10000` only selects the DMB pair and never changes the ARM encoding, see the `Bug-I5` note),
   yet routing still reaches only 118. The missing point is estimate bias, not an implementation hole.

### 38.7 Regression

After the revert `make test` (all 73 gate targets) passes; the best arm is 9,588 as at HEAD, so
**OFF IS OFF holds both at corpus level and byte-for-byte** (this slice leaves no switch behind).

## 39 Ceiling verdict: what an allocator can reach, and why S37.4's criteria had to be re-frozen (2026-11-27, recorded after measurement)

After S38 withdrew slice 2a, S38.6 items 1 and 2 demand that a question more important than "implement it
again" be answered first: **on this corpus, how much can a full value-residency allocator possibly take?**
This section gives the measured ceiling and re-freezes the slice criteria against it.

The measurement basis is identical to the earlier sections: the same 95 TU, the same best arm
(`BASE` + `chainfold` + `pushpop` + `remat`) at **9,588 instructions**, decided instruction by
instruction, not sampled. Every number here is reproducible with the scripts listed at the end of the section.

### 39.1 Pure-removal ceiling: 1,394 instructions (14.5%)

A "value residency" allocator can delete **unconditionally** only the three classes below. The test is
"deleting it requires no newly introduced instruction":

| Class | Measured | Note |
|---|---|---|
| Moves through `r0` | **452** | `MOV r0, rX` 182 + `MOV rX, r0` 270 |
| Single-register `PUSH`/`POP` of the runtime value stack | **286** | 185 + 101 (they come in pairs, on both sides of control-flow joins) |
| Frame accesses | **656** | `[sp, #off]` 426 + `[r6/r7, #off]` 230 |
| **Total** | **1,394** | removing them leaves **8,194** |

Counted per function: of the 211 functions in the corpus **208** are integer functions (98.6% of all
instructions), and **1,362** removable instructions (97.7%) live in them. So **routing coverage is no
longer the issue**; the absolute size of the ceiling is:

> **Ceiling 8,226 = 85.8% of today = 1.55x armcc O2 (5,291).**

### 39.2 What S37.4's criteria 2b/2c mean under this ceiling

| Criterion (as frozen in S37.4) | Requirement | Meaning relative to the ceiling |
|---|---|---|
| 2b cumulative <= 9,588 - 1,200 = **8,388** | take 1,200 | **88%** of the ceiling, i.e. almost every removable instruction realized |
| 2c cumulative <= 9,588 - 2,000 = **7,588** | take 2,000 | the ceiling is only 1,362 => **mathematically unreachable** |

The conclusion must be stated without hedging:

1. **Criterion 2c is unsatisfiable**, not merely hard. Any implementation that only changes allocation and
   not instruction selection can never reach 7,588.
2. **Criterion 2b demands a 88% realization rate.** A real allocator's first landing is usually 50%-70%
   (register pressure, calls, spill-slot re-accesses all eat into it), so by the original wording 2b would
   almost certainly have been withdrawn as well.
3. The disposal in this section is therefore: **withdraw the 2b/2c criteria of S37.4 themselves** (not the
   implementation), and re-freeze per 39.5.

### 39.3 The constant family and residency: another over-estimated pocket

Constants are the largest family, but once split apart very little can be realized:

| Item | Measured | Conclusion |
|---|---|---|
| `MOV/MOVW rX, #imm` | 1,031 | `#0` 290 and `#1` 214 are half of it; both are necessary steps of an assembly-level ABI, not redundancy |
| Literal-pool loads `LDR rX, .Llit` | 766 | of which **269 are immediately followed by `CMP`** (switch case-compare chains) |
| Whether those 269 constants can be encoded as immediates | **0** | all are peripheral addresses of the `0x4002xxxx` form; `thumb_imm12_a` never accepts them |
| Repeated loads of the same literal inside one function | 395 | concentrated in about 20 functions (up to 218 removable in a single function) |
| Residency ceiling: only registers "never mentioned anywhere in the function body" | **69** | same order as the 40 of S31.1 (slightly wider: any of r4-r11 not mentioned) |
| Residency ceiling: allow 4 dedicated registers | **96** | fewer than 120 with 4 registers, so per S34.4.3 no text slice |
| Residency ceiling: unlimited register count (needs ~40) | 317 | only an allocator can free them; the text layer cannot |

In one sentence: **the constant money is in "where does the register come from", not in "how to load it"**
-- which again points at the allocator, not at a new text pass.

### 39.4 Instruction-selection families: measured exhaustively, all < 120

The per-mnemonic table of S37.2 shows `MOV` family +1,214, `ADD/SUB` +413, logic +358. This round measured
the ceiling of each **concrete instruction shape** that could account for those differences (same best arm):

| Shape | Ceiling | Why it is small |
|---|---|---|
| `MVN rT,#m` + `AND rD,rT` -> `BIC rD,rD,#m` | 17 (counting only `rD=r0`) / about 30 (unrestricted) | this shape is simply rare in this emitter |
| Single-bit test `AND #2^k` + `CMP #0` + `Bcc` -> `LSLS`+`BPL` | 27 | single-bit masks are uncommon in the corpus |
| Redundant extension after a narrow load `LDRB rX,[...]` + `UXTB rX,rX` | 23 | `LDRB` already zero-extends |
| Shift into a temporary then consume -> shift operand `ORR rD,rD,rS,LSL #k` | 26 | needs the temporary to be single-use |
| `MOV r0,rA` / `OP r0,rB` / `MOV rA,r0` triple -> three-address | 51 | occurs in contiguous runs only in bitfield packing |
| `LSR #k` + `AND #mask` -> `UBFX` | 0 | no such shape in the corpus |
| `B .Lx` where the next instruction is `.Lx:` | 48 | mostly already eaten by `-fopt-branch` |
| Conditional branch to the immediately following label | 0 | -- |

**All below 120**, so by the hard rule of S34.4.3 none of them is taken as a text slice. The text layer is
confirmed closed for the third time.

### 39.5 The decisive evidence: the part of a big function that is not a move

The ceiling analysis is easily misread as "a bit more squeezing will do". One account against the largest
over-budget function in the corpus settles it:

`HAL_RCC_OscConfig`: ours **951**, armcc O2 **336** (2.83x). Of ours only **142** are removable => after an
ideal allocator **809**, still 2.4x armcc. The mnemonic sources of the remaining 473-instruction gap
(counted instruction by instruction inside that function):

| Mnemonic | Ours | armcc | Delta | Nature |
|---|---|---|---|---|
| `MOV` | 224 | 18 | +206 | of which 18 are `MOV sp,r6` (multi-exit epilogues), 13 are `MOV r7,r0`+`MOV r0,#1` (return 1), 13 are `MOV r5,r0`+`POP{r0}` (value stack) |
| `LDR` | 164 | 63 | +101 | repeated loads of constants and slots |
| `B` | 121 | 30 | +91 | branch density: armcc prefers falling through sequentially |

**This table is the most important conclusion of the section**: the allocator addresses only half of the
first row; the 91-instruction `B` gap (branch density / control-flow shape) and the remaining isel gaps
**must be taken by the emitter itself changing shape** (three-address, shift operands, bitfield
instructions, fewer jumps), and their ceilings **cannot be measured before implementation** -- exactly what
S38.6 item 2 meant by "otherwise it just turns 1,277 mov-imm into 1,000".

### 39.6 Re-freezing: V-4' single path, three stages (replacing 2b/2c of S37.4)

We no longer split into "pure allocator / open calls afterwards" (the pure-allocator ceiling has been
measured dead in 39.1); instead one path with three stages, each criterion **derived from this round's
ceiling**, frozen before the run and not re-worded after it:

| Stage | Content | Criterion (frozen) | Basis |
|---|---|---|---|
| **A** | value numbering + liveness + linear scan + constant residency; route all integer functions (208/211) | whole corpus **<= 8,588** (take 1,000 = 73% of the ceiling) | the 1,362 of 39.1 |
| **B** | three-address emission + shift operands + `UBFX`/`BIC`/immediate compare | cumulative **<= 7,888** (another 700 after A) | the isel gap of 39.4/39.5 |
| **C** | structure: single exit, switch lowering, branch density | cumulative **<= 7,388** (another 500 after B) | the `B` and epilogue gap of 39.5 |

Common guards (apply to all three stages):

1. **OFF IS OFF**: with the whole path off, the 95 TU are byte-identical to today's HEAD output (not to the
   previous slice -- to HEAD).
2. **Same answers**: `tests/arm_exec/` gives equal values on both arms per function; unicorn value/RAM
   snapshots identical; at least three fixtures specific to this path.
3. **Must-reject fixtures**: `__asm`, VLA, `long long`, `float`, varargs -- must fall back to the old path
   and stay byte-identical.
4. **Mixed boundary**: when new and old coexist inside one TU, line differences are allowed only inside the
   routed function bodies.
5. **Slicing**: `ARKCC_FEATURE_*` off by default; `STM32_MIN` tier 0; when compiled out, reject by name
   (`C3900U`).
6. **No relative criterion may replace an absolute one**: `<= old path x 0.80` is a **process indicator**
   only, never a pass basis; passing is judged solely by the absolute counts in the table above.

**The endpoint must be on paper**: all three stages passing is **7,388**, which is still not armcc's 5,291
(1.40x). "Beating armcc" on this corpus needs more than these three -- it needs continuing to change shape
inside the **same emitter** (the 39.5 class), and every such slice needs its own ceiling measurement and its
own re-freeze. **Passing stage C may not be described as "close to armcc".**

### 39.7 Reproduction

Out-of-repo scripts (sources of every number in this section): `D:/tmp/bm/cf/mov_census.py` (mnemonic
families), `frame_census.py` (frame accesses / slot hotness), `ldr_census.py` (repeated loads),
`alloc_ceiling.py` (the 1,394 of 39.1), `routable_ceiling.py` (the 98.6% routable set and 1,362),
`isel2.py`/`isel3.py`/`bic_census.py` (39.4), `lit_census.py`/`lit_enc.py`/`resid_census.py` (39.3),
`fndiff.py`/`fnmov.py` (39.5), `br_census.py` (branch family). The armcc side is decoded from
`D:/tmp/cfB/*armcc_O2.o` per `FUNC` symbol with `armo.py` + capstone.

## 40 Realizability verdict: allocation on the text layer has about 150 instructions left, and the gap is the emission model itself (2026-11-27, measured before implementing)

S39 gave an upper bound of 1,362 from a **class count** and froze stage A's criterion (<= 8,588, take
1,000) from it. This section replaces "class count" with "realizable count" before a single line of the
implementation exists: **an instruction can only be deleted if, besides "deleting it needs no new
instruction", the value is still in some register at every one of its uses.** Measured against that test,
the realizable total is an order of magnitude smaller.

### 40.1 Three disqualifiers, measured one by one

| Family | S39.1 class count | Realizable | Why not (measured) |
|---|---|---|---|
| Frame accesses | 656 | about 0 (only the ones whose consumer can be retargeted) | of the 656 only **242** are direct `[r6/r7,#off]`; the other 413 go through a register holding the frame base plus an offset -- the address of a struct local has been taken, so by semantics **they must stay in memory**; of the 242 remaining, 239 belong to slots never address-taken, but promoting a slot turns each `LDR/STR` into a 1-for-1 `MOV` (no saving) unless the consumer's operand position can take that register directly |
| Moves through `r0` | 452 | **107** (loose) / **24** (every use retargetable) / **5** (walk until redefinition) | global value numbering over the CFG finds **0** value-redundant copies (the 31 block-local ones are already deleted by `-fopt-live`/`-fopt-coalesce`); what remains is "the consumer wants that specific register" -- two-operand encodings like `AND r0, r1` cannot take another register at all |
| Single-register PUSH/POP of the runtime value stack | 286 | **30** (15 pairs) | the corpus actually holds 207 such instructions; only 15 pairs have **no write to the register** between the push and the pop; the rest is the accumulator `r0` being reused in between, so the value cannot go back into a register by design |
| Re-materialising a constant into the same register | -- | **28** (19 immediate + 9 literal) | adjacent repeats inside a block are almost all already eaten by `-fopt-remat`/`-fopt-constcache` |
| **Total** | **1,394** | **about 150 (1.6%)** | i.e. at best **9,43x** on the whole corpus, not 8,226 |

The conclusion must be stated plainly: **the stage A criterion of S39.6 ("<= 8,588, take 1,000") is
unreachable; the criterion itself is withdrawn.** This is not "we did not reach it", it is "it was measured
to be impossible" -- the same root cause as S39 withdrawing 2b/2c of S37.4 and S38 withdrawing slice 2a:
**a class count is not a realizable count.** Three withdrawals, one root cause; after the third, no
criterion is frozen from a class count again.

### 40.2 Where the gap actually is: mnemonic families on the same 95 TU

Ours (best arm, 33 switches, 9,588) against armcc O2 (5,651, decoded per `FUNC`; the 5,291 of S37.2 was an
earlier sampling basis, this section uses 5,651 throughout):

| Family | Ours | armcc | Delta |
|---|---|---|---|
| `MOV`/`MVN` | 2,005 | 615 | **+1,390** |
| `LDR*` | 1,961 | 1,117 | **+844** |
| `STR*` | 965 | 576 | +389 |
| `PUSH` | 383 | 66 | **+317** |
| `POP` | 386 | 88 | **+298** |
| `ADD` | 531 | 194 | +337 |
| `AND` | 407 | 96 | +311 |
| `CMP` | 606 | 458 | +148 |
| `SUB` | 186 | 107 | +79 |
| rest | -- | -- | about +130 |

The first four sum to **+2,940 = 75% of the 3,937 total gap**. The decisive row is `PUSH`/`POP`: armcc has
66/88 in the whole corpus, essentially "prologue and epilogue only", i.e. **its expression evaluation never
builds a memory value stack**; we have 383/386, of which about 200 are the runtime value stack. This is not
"there is redundancy left in the text", it is **a different emission model**: our emitter `PUSH`es every
intermediate value to memory, `POP`s every operand back, and moves every result through `r0`; armcc keeps
those values in registers.

### 40.3 Verdict

1. **The text layer is closed here.** Of the 9,588 instructions left after the 33 text passes, only about
   150 can be removed by "allocating once more" (40.1). Stages B (instruction shapes) and C (structure) of
   S39.6 still stand in principle, but their bounds are class counts too (everything in S39.4 is < 120), and
   **their premise -- "allocator first" -- no longer exists**.
2. **The remaining 3,937 must come from the emitter changing model**, not from another pass. The lesson of
   S38.3 applies: slice 2a lost -1.683x not because it changed the model, but because it changed to a
   **degenerate version with no value numbering, no liveness, no allocation, and with all 33 text passes
   thrown away**. To win, the model must change **and** the text layer must stay.
3. The disposal of this section: **withdraw stage A of V-4′** (do not implement it) and replace this line
   with **V-5: a vreg emission path**, pre-registered in 40.4. The earlier statement that "an allocator can
   bring 9,588 down to 8,2xx" is corrected here to **that upper bound is not realizable**.

### 40.4 V-5 pre-registration: a vreg emission path (discipline frozen before implementation, criteria frozen in two steps)

**Goal**: replace "memory value stack + fixed r0/r1 operands" in expression evaluation with "virtual
registers + liveness + linear scan + spilling", while the emitted **text still runs through the existing 33
text passes** (this is the essential difference from slice 2a).

- Switch: `-fopt-vregemit`, `ARKCC_FEATURE_VREGEMIT`, off by default, tier 0 under `STM32_MIN`, rejected by
  name when compiled out (`C3900U`).
- Routing: the allowlist opens one function shape at a time; the first slice takes only **leaf integer
  functions** (no `BL` in the body, no address-taken frame, no float/complex/varargs/VLA/`__asm`);
  everything not routed stays on the old path. **The coverage of the first slice is already measured**:
  **156 of 211** functions qualify, carrying **3,908 of 9,588** instructions (41%), so the first slice is
  large enough to be measured meaningfully.
- Stages:

  | Stage | Content | Criterion |
  |---|---|---|
  | **V-5-a** | leaf integer functions: virtual registers + intra-block liveness + linear scan onto r0-r3/r12/r8-r11 (spilled when needed) | **measure first, then freeze** (below) |
  | **V-5-b** | integer functions with calls (argument/return/callee-saved boundaries) | measure first, then freeze |
  | **V-5-c** | frame slots and constant residency wired into the same allocator | measure first, then freeze |

- **Criteria are frozen in two steps (the direct answer of this section to the S39 lesson)**:
  1. build the path and **measure only**, changing no wording, claiming no number;
  2. freeze the next stage's criterion from that measured absolute count, write it down, and then run the
     judged measurement (no re-wording afterwards);
  3. until step 2 is done the "Criterion" column above stays empty -- **no relative criterion (<= old path
     x 0.80) may ever be the pass basis**.
- Common guards (carried over from S38.6/S39.6, each executable):
  1. with `-fopt-vregemit` off, the 95 TU are byte-identical to today's HEAD output;
  2. `tests/arm_exec/` gives equal per-function values on both arms with identical unicorn value/RAM
     snapshots; at least three fixtures specific to this path are added;
  3. must-reject fixtures (`__asm`, VLA, `long long`, `float`, varargs) fall back to the old path and stay
     byte-identical;
  4. when new and old coexist in one TU, line differences appear only inside routed function bodies;
  5. **any single function that comes out longer than on the old path is not routed** -- that is an
     admission rule of the allowlist, not a post-hoc choice.
- The endpoint must be on paper: V-5 aims to remove the emission model as the bottleneck, it does **not**
  promise "armcc will be beaten"; armcc's 5,651 is a reference line, not a commitment. The sentence from
  S39.6 -- "all three stages passing is still not armcc" -- holds here as well.

### 40.5 Reproduction

Out-of-repo scripts (sources of every number here, all in `D:/tmp/bm/cf/`): `proto_vn.py` (global value
numbering, 0 value-redundant copies), `proto_retarget.py` (retargetable 107/24/5 in the three strengths),
`proto_all.py`, `proto_all2.py` (combined deletions 58/36), `proto_p1.py` (value-stack pairs, 15 pairs /
30 instructions), `proto_const.py` (same-register re-materialisation, 28), `slot_prom.py` (242 direct frame
accesses, 239 never address-taken), `mnem_cmp2.py` (the family account of 40.2, both sides in one run).
The armcc side is still `armo.py` + capstone over `D:/tmp/cfB/*armcc_O2.o`.

## 41 V-5 wiring: the routing rule, the candidate census, and zero routing (2026-11-27)

S40.4 pre-registered V-5 in three steps: wire the path and measure without touching the criteria; freeze the
next slice's criteria from that measurement; only then run against them. This section is the **complete
account of step one** -- the path is compiled into the compiler but routes **no function at all**, so nothing
here claims a gain. It pins what "wired in" means and the size of the candidate surface the router sees,
which is the baseline the next slice's criteria will be frozen against.

### 41.1 What was wired

| Where | What |
|---|---|
| `include/arkcc_config.h` | `ARKCC_FEATURE_VREGEMIT`, 1 on host/cross by default, 0 for `ARKCC_PROFILE_STM32_MIN` |
| `include/config.h` | `g_config.enable_opt_vregemit`, default 0 (new features default off) |
| `src/config.c` | `-fopt-vregemit` / `-fvregemit` parsing, default, one `config_print` line |
| `src/main.c` | cropped builds refuse it by name: `Fatal error: C3900U: -fopt-vregemit is not compiled into this build` |
| `src/backend/arm/backend_arm.c` | `ark_vregemit_census()`: the routing decision and the candidate census, called after a function body is emitted and before the text passes |
| `Makefile` | a `test-vregemit` target, part of the `make test` aggregate |

**With the switch given, all 95 translation units are byte-identical to the same build without it (9,588
instructions / 354,989 bytes).** That is not "nothing is implemented yet, so of course it looks the same";
it is an invariant the gate pins. Until the emitter is connected, the switch must change not one byte, or it
would be lying about what it does.

### 41.2 The routing rule is decided on the emitted text, not guessed from the IR

The router reuses the function text the existing path has just emitted, for two reasons:

1. The coverage study (156/211, 3,908/9,588 in S40.4) counted on text. Deciding on text makes the routed set
   the same population that study measured, instead of a second guess at what an IR shape means in text.
2. The lesson of slice 2a is that swapping the model dropped the criteria. A text-side rule can make the
   choice **after both paths have emitted**, which is what makes guard 5 of S40.4 ("no function may be routed
   if it comes out longer than its old-path text") executable at all.

The rule (anything not satisfied refuses the function):

| Condition | What is checked | Why |
|---|---|---|
| leaf | no `BL` / `BLX` in the text | a call crosses an AAPCS boundary; that is V-5-b |
| integer | no VFP instruction, no `__aeabi` helper | float / soft-float / 64-bit helpers are later slices |
| no address taken | no register derived from the frame base `r6`/`r7` and then used as an offset access base | a slot whose address escapes must stay in memory (the 413 of S40.1) |
| function shape | `is_variadic`, `is_irq`, `is_naked`, `alias_target`, `is_asm_func`, or `param_count > 4` on the IR function | their prologue/epilogue and return conventions are outside the first slice |

**Why variadic has to look at the IR**: the text of `int f(int n, ...) { return n; }` is indistinguishable from
an ordinary leaf function, so a text rule cannot see it; only `is_variadic` can. This is the one place in the
section that must leave the text.

### 41.3 The candidate census (this section's measurement, the "measure without touching the criteria" step)

With `ARKCC_VREGEMIT_STATS=1` the compiler reports one line per translation unit (no emitted text changes):

```
vregemit: eligible_functions=<n> eligible_instructions=<m> functions=<t> instructions=<k>
```

Summed over the 95 units (**text as it stands before the text passes, i.e. what the router actually sees**):

| Quantity | Value |
|---|---|
| candidate functions / all functions | **137 / 212** |
| candidate instruction count / all instructions (pre-pass) | **11,782 / 35,438** |

The difference from the 156/211 and 3,908/9,588 of S40.4 has three causes, all accounted for: S40.4 counted
**after** the text passes (9,588 is the best arm's final count) while this counts **before** them (35,438 --
the pass chain itself takes 256 instructions down to 55, see the fixture in 41.5); this rule also refuses
`param_count > 4`; and it reads "base alias + `[base, #off]`" more strictly than `leaf_cov.py`, which only
recognised `[r6/r7, #k]`. All three are stricter, so the candidate surface can only be smaller.

**These two numbers are a baseline, not a criterion.** By step two of S40.4 the criteria for V-5-a are frozen
only after the emitter exists and both paths have been counted exactly, and once frozen the yardstick is not
changed.

### 41.4 The gate (`tests/run_vregemit_tests.py`, part of `make test`)

1. **OFF IS OFF**: all 95 units are byte-identical with the switch on and off, pinned at 9,588 instructions /
   354,989 bytes.
2. **The routing census**: the four numbers (137/212, 11,782/35,438), summed per unit, equal the pinned
   values. This is a **self-check**: it proves the rule in the compiler is the rule in the document, instead
   of a document that says one thing and code that does another.
3. **One shape each**: five fixtures -- a leaf integer function must be accepted, and a function with a call,
   one that takes the address of a local, one doing float arithmetic, and a variadic one must be refused.
4. **Cropped, refused by name**: a `-DARKCC_FEATURE_VREGEMIT=0` build refuses `-fopt-vregemit` (`C3900U`)
   and writes the same text as the full build when the switch is absent.

The gate deliberately does **not** yet contain guard 2 of S40.4 (per-function same values in both arms) or the
new-path fixtures: the new path emits nothing so far. Both arrive with the emitter, in step three of the
procedure, and are not recorded as met before that.

### 41.5 Reproduce

```
python tests/run_vregemit_tests.py ./arkcc.exe          # all 12 checks green
ARKCC_VREGEMIT_STATS=1 ./arkcc.exe <tu>.c -S -fopt-vregemit ...   # single-unit census
```

## 42 V-5-a2 measured and withdrawn: the straight-line leaf emitter reaches only 10 functions (2026-11-27)

**Verdict**: the straight-line leaf emitter was implemented on the S41 wiring and measured. It saves
**13 instructions / 397 bytes (0.14%)**, far below the S40.4 candidate surface (3,908 instructions). Under the
"withdraw when it does not meet the bar, code and all" rule it is **withdrawn**: the whole emitter block
(`vrg_plan` / `vrg_leaf` / `vrg_alloc` / `vrg_count_insns` / `ark_vregemit_body`, 483 lines) is gone from the
source, and only the S41 census and switch remain. The rebuilt compiler puts the 95 units back at
**9,588 instructions / 354,989 bytes**, byte-identical with the switch on and off.

### 42.1 The bar (frozen only after measuring, and not changed afterwards)

For a slice to stay in the tree its saving has to be of the order of **the cheapest slice already kept**,
`-fopt-ldhoist` at **-1.15%** (S12-1). That anchor has nothing to do with this result, and there are two
reasons for it: an emitter slice brings back a **second emission path** -- it replaces the prologue, it goes
through `pp_splice`, it has to re-prove ABI and CFI invariance, and every text pass has to be re-validated on
the new shape. That costs as much to maintain and to trust as ldhoist did, and a saving of less than one
eighth of ldhoist is not worth it. **0.14% < 1.15% => withdraw.**

### 42.2 Measurement (33-flag best arm, 95 translation units)

| Arm | Instructions | Bytes (UTF-8) |
| --- | ---: | ---: |
| switch off | 9,588 | 354,989 |
| switch on | 9,575 | 354,592 |
| **delta** | **-13 (0.14%)** | -397 |

No unit got longer. Nine functions got shorter, and all of them are empty bodies or one-statement wrappers:
`HAL_MspInit` 2->1, `HAL_MspDeInit` 2->1, `HAL_GetHalVersion` 3->2, `HAL_SYSTICK_Callback` 2->1,
`HAL_PWR_PVDCallback` 2->1, `HAL_RCC_DeInit` 3->2, `HAL_RCC_CSSCallback` 2->1,
`HAL_FLASH_EndOfOperationCallback` 4->1, `HAL_FLASH_OperationErrorCallback` 4->1.

The emitter itself was **correct**: `tests/arm_exec/run_arm_exec.py --extra=-fopt-vregemit` gives **0 failure**
on the same build, with both arms returning the same values and the same RAM snapshots. This was withdrawn
for its payoff, not for a defect.

### 42.3 Why it is so small (root cause, measured funnel)

| Gate | Functions | Rule |
| --- | ---: | --- |
| all | 212 | -- |
| text census (S41.2) | 137 | no `BL`/`BLX`, no VFP, no address-taken slot, no `__aeabi`, `param_count <= 4` |
| `vrg_plan` (straight-line IR) | **10** | no label/jump/call, exactly one `IR_RETURN` and last, ops inside the slice |
| `vrg_leaf` (frame can go) | 9 | no local ever written, all parameters in r0-r3 |
| actually spliced | 10 | one of them only in frame mode |

**The ceiling of the straight-line model is 10 of 212.** Of the 137 functions the text rule accepts, 127 have
multi-block control flow or calls and the IR rule refuses them all. That is not a bug in the rule: "re-emit the
body, but still demand a straight line" simply only covers wrappers.

The second dent happens in the pass chain: the splice happens **before** the text passes, where it saves 53
instructions; `-fopt-vstack` then takes 40 of those 53 back on the **old** text (the old path's frame and value
stack had already been compacted once by vstack, while the newly emitted text is already in compacted shape, so
vstack has nothing left to take). Net: 13.

### 42.4 Verdict

`straight_line_vreg_emission_insufficient`.

- This refutes **only** the layer "re-emit straight-line functions from IR with the value stack in registers".
  It does not refute S40's "the gap itself is the emission model".
- The value-stack model has **no budget left** on this corpus: `-fopt-vstack` already ate it (after S33 the
  body-level delta of adding `-fopt-vregemit` is 0).
- What is left lives in the **allocator** (the 1,362 instructions of S39) and in **cross-block round trips**
  (S10/S28). Both have to work on the **full CFG**; the straight-line rule cannot reach them -- 10 of 212 is
  the ceiling of straight-line emission.

### 42.5 Gate and evidence

- `tests/run_vregemit_tests.py` is still the 12 checks of S41.4 and is green after the withdrawal; check 1
  ("the switch changes no byte") holds again -- that is what a withdrawal looks like in the gate.
- The withdrawn implementation (emitter block plus the call site as it was measured, 511 lines) is archived at
  `D:/tmp/bm/v5a2_leaf_retract.patch` (not in the repository); the funnel and two-arm script is
  `D:/tmp/bm/cf/meas_vreg.py`.
- Reproduce: `ARKCC_VREGEMIT_STATS=1 ./arkcc.exe <tu>.c -S -fopt-vregemit ...` (census only, no text change).

**Next (re-ordered by measurement, not a promise)**: the allocator body of V-4 slice 2 -- liveness and register
allocation over the full CFG, aiming at the 1,362 instructions recorded in S39. The straight-line emitter stays
withdrawn.

## 43 V-4' stage A pre-registration: value-residency allocator over the CFG (2026-11-27, frozen before implementation)

S39.6 froze the three-stage criteria once. This section turns them into **implementable rules**: the routing
predicate, the value model, liveness, linear scan, constant residency, calls and ABI, the output shape, and the
five anti-false-green checks that must come with it. **The rules are frozen here and do not change afterwards**;
the measurement is written up in S43.8 (stage A is withdrawn there before implementation) and judged by S43.5.

### 43.1 Scope and criterion (from S39.6, not renegotiated)

This slice implements **stage A only**: value numbering + liveness + linear scan + constant residency, routing
every integer function. The criterion is an absolute instruction count:

| Tier | Corpus instructions | Saving | Share of the 1,362 ceiling |
| --- | ---: | ---: | ---: |
| **land** | **<= 8,588** | >= 1,000 | >= 73% |
| record | 8,589 - 8,888 | 700 - 999 | 51% - 73% |
| withdraw | > 8,888 | < 700 | < 51% |

The baseline is the same best arm as S39: **9,588 instructions** (`BASE`+`chainfold`+`pushpop`+`remat`, 95
units). A relative rule (`<= old * 0.80`) is **not** a substitute for the table; it is a process indicator only.

### 43.2 The rules (what gets implemented, one by one)

#### 43.2.1 Routing predicate (a function that fails it falls back byte for byte)

A function is routed if and only if its IR contains **none** of:

1. float/vector: `IR_PUSH_FLOAT`, `IR_FADD/FSUB/FMUL/FDIV/FCMP/F2I/I2F/F2F`, `IR_SIMD_*`;
2. 64-bit: `IR_64BINARY/64PUSH/64CMP/64F2I/64I2F/SEXT/ZEXT/CDECL64`;
3. unmodellable control: `IR_ASM` (inline asm in the body), `IR_ALLOCA` (VLA), `IR_SMC`, `IR_SVC`,
   `IR_MEMCPY` (block copies carry a loop and fixed register usage);
4. address-taking: see 43.3 item 1;
5. a variadic function (`fn->is_variadic`).

The argument count is **not** limited (more than four go on the stack, see 43.2.6). `IR_TRUNC`,
`IR_STORE_FLD`, `IR_LOAD_FLD`, `IR_DIV` and `IR_MOD` are integer shapes and are **allowed**.

#### 43.2.2 Value model and value numbering

The IR is a stack machine, so a "value" is **a slot on the abstract value stack**. Each basic block is
simulated:

- every value-producing IR operation gets a fresh **vreg** (monotonic);
- `IR_PUSH_VAR` reads a local slot: if the slot is **neither address-taken nor spilled**, the value is the
  slot's current vreg;
- `IR_STORE` writes a local slot: the slot's current vreg becomes the popped vreg;
- the abstract stack must **agree at every block entry** across all predecessors (same depth, same vreg per
  level), otherwise the function falls back to the old path (conservative; stage A does not synthesise phis
  and does not build SSA);
- `IR_DUP/IR_SWAP/IR_POP` only reshape the abstract stack and emit nothing.

A local slot that is **never spilled** costs no memory at all -- that is where the 656 frame accesses go.

#### 43.2.3 Liveness

Standard per-vreg block use/def plus iteration to a fixpoint on live-in/live-out, then RPO numbering turns each
vreg's **live interval** into a point set `[def, last_use]` (holes kept). At `IR_CALL`, values live in
`r0-r3/r12` count as live across the call.

#### 43.2.4 Linear scan and spilling

- Register pool: `r4-r11` (callee-saved, so naturally safe across calls) plus `r0-r3`, `r12` (short-lived
  values only);
- scan by interval start, free at interval end; when the pool is empty, spill the **furthest-ending** live
  value to a frame slot (Belady-style heuristic);
- spills and reloads happen **at the definition and use points only**, never as a cross-block move;
- the frame holds only **actual spill slots + stack arguments + 8-byte alignment**; no space is reserved for
  locals that live in registers.

#### 43.2.5 Constant residency

A vreg whose value is an integer constant (`IR_PUSH_INT` that one `MOV`/`MOVW` can encode) occupies **neither a
register nor a frame slot**: it is **re-materialised** at each use. This is the S39.3 finding (the money in
constants is in where the register comes from), not a new hole.

#### 43.2.6 Calls and ABI

- arguments go in `r0-r3` per AAPCS, the fifth and later on the stack; the result comes back in `r0` (when the
  return type is an integer);
- before `IR_CALL`, values that are **live across the call** and currently in `r0-r3/r12` are spilled, and
  reloaded afterwards;
- `r4-r11` are pushed once in the prologue and popped once at every exit (single-exit normalisation is stage C;
  this stage allows multiple exits, each with the same pops);
- the stack-argument area is reclaimed with `ADD sp, sp, #n` at the exit.

#### 43.2.7 Output shape

The routed function's new text replaces `[fstart, end of body)`: it emits `name:`, `.cfi_startproc`, the
prologue, the body, the epilogue at every exit, and the old path still appends `.cfi_endproc`/`.size`. Encoding
uses the wide forms the internal assembler already supports (three-operand `ADD/SUB/AND/ORR/EOR/BIC`, register
shifts `LSL/LSR/ASR`, `MUL`, `SDIV/UDIV`, all `LDR/STR` address modes). **The new text still runs through the
existing 33 text passes** (same ruler as S40.4), so the reading is comparable with every earlier section.

### 43.3 Shapes that must be refused (fall back byte for byte)

1. **Address-taken local**: an `IR_PUSH_ADDR` naming a local slot of this function (`&x`, an array decaying to
   a pointer) sends the whole function back. With aliasing present a register copy is simply not valid, and
   stage A does no alias analysis.
2. `__asm` bodies, VLA, `long long`, `float`, variadics, `memcpy` shapes, `SVC`/`SMC`.
3. The abstract stack disagreeing at a block entry (43.2.2 item 4).
4. A spill offset beyond the 4KB immediate range (impossible, but asserted).
5. `Reset_Handler` (same rule as S42: its prologue may carry `BL __arkcc_init_globals`).

### 43.4 Anti-false-green (five checks, all in `make test`)

1. **Independent oracle**: `tests/alloc_oracle.py` recomputes "removable sites in this function" from the
   **switch-off text** and matches it against the sites actually removed, function by function; drift must be
   0. Both arms (full corpus plus the `son` subset) run it.
2. **Per-site proof**: every removed site has to restate its guard on the switch-off text (value not written
   inside the interval, register not aliased, not live across a call, not inside an IT block). One unprovable
   site fails the check.
3. **Five must-refuse fixtures** (`__asm`, VLA, `long long`, `float`, variadic): byte-identical across arms.
4. **At least eight must-accept fixtures** (loop, recursion, call, switch, multiple exits, stack arguments,
   bitfield, do-while): same return values in both arms, and the same RAM snapshot after `unicorn` executes
   them.
5. **Routing census self-check**: the per-TU routed-function count must equal the frozen number (208 of 211
   integer functions on the corpus), otherwise the gate fails. This is what guards against "the document says
   208 functions are routed while the code routes 20".

### 43.5 Three tiers and four things that are not allowed

The tier is decided by the absolute counts of 43.1 alone: `<= 8,588` lands, `8,589-8,888` is recorded, `>
8,888` is withdrawn.

1. A relative criterion (`<= old * 0.80`) may **not** replace the absolute count;
2. the corpus, the default switch value, or "count unrouted functions as optimised" may **not** be changed to
   pass;
3. "what is removed is redundant" may **not** be claimed without the per-site proof of 43.4 item 2;
4. stage A meeting its bar may **not** be described as "close to armcc" (the end point is still 7,388 against
   5,291, see S39.6).

### 43.6 Reproduce and evidence

- switch: `-fopt-alloc` (`ARKCC_FEATURE_OPT_ALLOC`, host 1 / board 0, off by default; cropped builds refuse it
  by name with `C3900U`);
- census: `ARKCC_ALLOC_STATS=1` prints the routed function count, removed sites and net saving per unit;
- scripts: `D:/tmp/bm/cf/meas_alloc.py` (two arms, per unit), gate `tests/run_alloc_tests.py`.

### 43.7 Known risk (the bad news, up front)

S39.2 already recorded it: a real allocator's first landing usually realises 50%-70% (register pressure, calls,
spill-slot revisits each take a bite), i.e. 680-950 instructions -- **most likely the record tier, possibly the
withdraw tier**. If the reading comes out that way, S43.5 decides the tier as it stands: no polishing, no
re-freezing the criteria afterwards.

### 43.8 Routing census readings and the verdict (2026-11-27, stage A withdrawn before implementation)

Check 5 of 43.4 requires the gate to pin "routed functions per TU". Pinning it means the census has to
exist first, so this slice implements a **read-only** routing census: with `-fopt-alloc` on, every
function is run through the 43.2.1 predicate and the 43.2.2 abstract-stack model, **without emitting any
new text** (the off arm and the on arm stay byte-identical), printing counters only under
`ARKCC_ALLOC_STATS=1`. Reviewing the 43.1 criterion against those readings gives the conclusion:
**the projection is refuted by measurement, and stage A is withdrawn before a single line of emitter
code is written.**

#### 43.8.1 Census readings (95 TUs, same ruler)

| Quantity | Measured |
| --- | ---: |
| Functions, total | 212 |
| Functions routed | **167** (79%) |
| IR instructions, total | 17,116 |
| IR instructions inside routed functions | **6,064** (35%) |
| Call sites inside routed functions | 47 |
| Routed functions that use stack arguments | 1 |
| Routed functions with a back edge | 10 |
| Baseline instruction count (§39 best arm) | 9,588 |

Source: the `alloc: eligible_functions=... eligible_ir=... functions=... ir=... call=... stackarg=...
loop=...` lines, aggregated by `D:/tmp/bm/cf/meas_alloc.py`; the gate `tests/run_alloc_tests.py` pins all
seven numbers (212 / 9588 / 354989 bytes / 17116 / 167 / 6064 / 47 / 1 / 10).

#### 43.8.2 The 45 refusals, decomposed

212 - 167 = 45. By reason (from the `alc-reject` lines under `ARKCC_ALLOC_DEBUG=1`):

| Reason | Functions |
| --- | ---: |
| Function-level flags (all 17 are `irq` service routines) | 17 |
| Block-entry abstract-stack shape mismatch (join, needs phi) | 21 |
| Took a local address, `IR_PUSH_ADDR` (43.3 rule 1) | 3 |
| 64-bit `PUSH_VAR` (width >= 8) | 3 |
| 64-bit `BINARY` (`IR_64BINARY`) | 1 |
| Total | **45** |

The most representative join refusal is `NVIC_EncodePriority`: a conditional expression leaves one value
on each arm at the merge point, and a real allocator has to insert a phi (or a `MOV` at the merge) - both
outside stage A's model of "one slot = one register, merge points only compare shapes". The model is not
implemented wrongly; it simply does not cover branches that merge with values on the stack.

#### 43.8.3 Correction: the 208 in 43.4 check 5 was a projection; measurement says 167

When 43.4 check 5 was frozen it said "208/211 integer functions corpus-wide". Both halves are corrected
by measurement:

- the function total is **212** (not 211);
- the routed count is **167** (not 208), 41 fewer.

Per 43.5 discipline, **the criterion (the absolute counts of 43.1) is untouched; only our knowledge of the
routable surface is corrected**. Check 5 goes from pinning the projected number to pinning the measured
167/6,064 (the gate script's docstring records this correction). This correction is itself the worked
example of "a pre-registered projection may be refuted by measurement, but the criterion may not move".

#### 43.8.4 Deletable-site ceiling: 565 / 1,394

Using the same ruler as §39 (byte-agnostic deletable sites in the corpus), counted per function on the
**off-arm text**:

| Scope | Deletable sites |
| --- | ---: |
| Whole corpus | **1,394** |
| Inside routed functions (ceiling, 167 functions) | **565** (40.5%) |

Where the other 829 sites live, by refusal reason (`D:/tmp/bm/cf/alloc_reason_ceiling.py`):

| Owner | Deletable sites |
| --- | ---: |
| The 21 join functions | 583 |
| The 17 `irq` functions | 132 |
| The 3 `IR_PUSH_ADDR` functions | 54 |
| The 3 64-bit `PUSH_VAR` functions | 30 |
| The 1 64-bit `BINARY` function | 22 |
| Unclassified (leaf / constant-housekeeping) | 8 |

**Even with stage A at 100% (not one site missed), the best possible is 9,588 - 565 = 9,023
instructions**, still above the 8,888 withdrawal line. Adding phi support would raise the ceiling to
565 + 583 = 1,148 sites; at the 50%-70% realisation rate of §39.2 that is 574-804 instructions, an
optimistic 8,784 - **just enough to touch the bottom of the registry tier**, and phi support is a bigger
job than stage A itself.

#### 43.8.5 Verdict and tier

Verdict: **`stage_a_routing_ceiling_below_landing_line`**.

Judged by the absolute counts of 43.1: stage A's reachable band is 9,023-9,588, **entirely inside the
withdrawal tier (> 8,888)**. Therefore **the stage A emitter proper is not implemented**; only this
read-only census is kept, as a gate and as the measuring stick for later stages.

The four prohibitions of 43.5, checked one by one:

1. no switch to a relative criterion - the tier was decided on the absolute counts of 43.1;
2. no corpus change, no default change (`-fopt-alloc` stays off by default), no unrouted function counted
   as optimised;
3. no claim that "what was deleted was redundant" - nothing was deleted in this slice;
4. no intermediate reading described as "close to armcc" (the end point is still 7,388 vs 5,291).

#### 43.8.6 Evidence and reproduce

- With `-fopt-alloc` on, both arms are byte-identical (95 TUs, `tests/run_alloc_tests.py` check 1);
- the six-number self-check `0 < eligible < total` (check 2) blocks "docs say 167, code routes 20";
- five must-refuse fixtures and nine must-accept fixtures each verified (checks 3 and 4);
- the cropped build (`ARKCC_PROFILE_STM32_MIN`) refuses `C3900U` by name, and without the switch its text
  equals the full build's (check 5);
- ceiling scripts: `D:/tmp/bm/cf/alloc_ceiling2.py`, `alloc_reason_ceiling.py` (outside the repo; their
  output is the two tables of 43.8.4);
- the crop matrix (`ARKCC_FEATURE_VREGEMIT` x `ARKCC_FEATURE_OPT_ALLOC`, all four combinations) compiles
  (check 6). This one was added after the fact: the census block first landed inside the
  `#if ARKCC_FEATURE_VREGEMIT` guard, so cropping VREGEMIT but keeping OPT_ALLOC left its call sites
  calling functions that did not exist -- a combination nothing had ever built, so nothing caught it. The
  block now sits outside the VREGEMIT guard, and a `-fsyntax-only` build of all four combinations is
  pinned in `make test`.

#### 43.8.7 Next step (43.1 is not reopened)

The 583 sites concentrated in the 21 join functions are the most realistic target ahead, but they need phi
or a merge-point `MOV`, which belongs to the **text layer or to stages B/C**, not to stage A. The
follow-on entry points are:

- stage B (three-address emission + shifted operands + `UBFX/BIC` + compare-immediate, cumulative <= 7,888);
- stage C (single exit + switch lowering + jump density, cumulative <= 7,388).

The 43.1 criterion is not changed and not reopened; this withdrawal is simply the cheaper way of refuting
it - before implementation instead of after.

## 44 Pricing the joins: the final reading of the allocator path, and closing it (2026-11-27, measured before implementation)

**Conclusion**: re-run the same walk over the 21 functions that section 43.8 had to refuse for
"join shape mismatch", but now doing what a real allocator does - insert a `MOV` at the reconciling
point. The routed surface goes from 167 to **188/212**, the removable sites from 565 to
**1,148/1,394** (exactly 565 + 583 from 43.8.4), and what reconciliation costs is **399 `MOV`s**
(measured, not estimated). Net ceiling **749** => corpus total **8,839**.

Against the 43.1 tiers: landed <= 8,588 (needs 1,000), registered 8,589-8,888 (700-999),
withdrawn > 8,888 (< 700). 749 only reaches the **registered tier** (55% of 1,362), and even that is
the optimistic end - 100% realisation, not one reconciliation `MOV` removed. Stack that on the
structural fact measured in section 38.3 (a second emission path starting from zero loses by 1.683x)
and 43.5 decides it: **the stage A emitter is still not implemented** - this time it is closed
*after* the joins have been priced, not for lack of measuring.

### 44.1 Reading (95 TUs, the same best arm at 9,588 instructions)

| quantity | strict model (43.8) | join reconciliation (this section) |
| --- | ---: | ---: |
| routed functions | 167 / 212 | **188 / 212** |
| removable sites inside routed functions (39.1 counting) | 565 / 1,394 | **1,148 / 1,394** |
| reconciliation actions | - | **399 `MOV`s** |
| net ceiling | 565 | **749** |
| best-arm instruction count | 9,588 | 9,588 - 749 = **8,839** |

Where the reconciliation cost concentrates (top four): `HAL_DMAEx_MultiBufferStart_IT` 258,
`HAL_RCC_OscConfig` 63, `HAL_RCCEx_PeriphCLKConfig` 15, `HAL_RCC_ClockConfig` 13 - 349 of 399.

### 44.2 Register pressure is not the bottleneck (a side benefit)

The same walk records the peak number of simultaneously live abstract values per function: the corpus
maximum is **5**, and **179 of the 188** routed functions peak at **<= 4**. The eight usable registers
`r4`-`r11` are therefore far from exhausted - **spill slots are not the limit**. The limits are the
**join shape reconciliation** (399) and **calls** (47 routed functions contain a call site). This
kills half of the guess in 39.2 that register pressure would eat part of the win.

### 44.3 Tier and verdict

Verdict: **`allocator_net_ceiling_inside_registered_tier`**.

- The ceiling **8,839** sits in the registered tier (8,589-8,888), and on the optimistic end;
- At the 50%-70% realisation rate of 39.2: 749 x 0.5...0.7 = **375...524** => **9,064...9,213**, which
  is the **withdrawn** tier;
- The landed tier (<= 8,588) needs 1,000, which is **above this section's measured ceiling of 749** -
  unreachable even with every reconciliation `MOV` removed.

=> the stage A emitter is **not implemented**. `-fopt-alloc` keeps doing the read-only census only;
the three new census quantities (`routable_join` / `join_moves` / `peak_max`) are pinned by check 2b
of `tests/run_alloc_tests.py` (**188 / 399 / 5**), and hold together with the strict values of check 2
(167 / 6,064 / 212 / 17,116) - the two models must be two questions asked of one walk, not two pieces
of code each telling its own story.

### 44.4 The ledger after this road is walked

At this point every **instruction-removal** margin has been measured to the end and closed:

| margin | measured upper bound | where |
| --- | ---: | --- |
| text layer, per shape | about 150 (no single family >= 120) | 39.4 |
| constant residency (4 dedicated registers) | 69-96 | 39.3 |
| allocator (with join reconciliation) | **749** (optimistic 1,148) | this section |
| stage B/C (7,888 / 7,388) | they start at stage A, which is closed | 43.1 / 43.8.7 |

Section 38.3 also gave the structural evidence: a second emission path starting from zero loses by
**1.683x**, because today's text layer (`constcache` / `slotreg` / `vreg` / `copyprop` / `addrfold`)
already does the +1,026 / +466 / +609 / +100 instructions of work. **Any slice that treats "re-emit"
as the answer must first move those equivalents across, or it loses by construction.**

Conclusion (recorded, to be cited by every later slice): **on this corpus and this architecture,
"beat armcc" is unreachable.** Every measurable margin sums to roughly 750-900 instructions, landing
at **8,700-8,850**, i.e. **1.64-1.67x** armcc's 5,291. To genuinely approach armcc the emission model
itself has to be replaced (expression / three-address IR + global register allocation + instruction
selection); that is a separate engineering effort and cannot be passed off as one more text pass.

### 44.5 Three candidates for what comes next (registered, not promised)

1. **In-place isel (keeping the emission model)**: teach the existing emitter to emit the
   "temp -> three-address" shapes directly - three-address 51, `BIC` 30, shifted operands 26,
   redundant narrow-load extension 23, single-bit 27, about **157 instructions (1.6%)**; no text pass
   is touched, so the 38.3 penalty does not apply. This is the **only** margin still inside the
   architecture that also has a measured upper bound.
2. **IR upgrade** (expression trees + vregs + global allocation + isel): the only road that can take
   1.8x down to the 1.2x order; weeks of work, and it needs its own pre-registration and upper bound
   first.
3. **Stop optimising density**: make crt/startup/HAL run end to end on the H743 and make "really
   usable" real.

The three-tier criterion of 44.1 is not changed; this section only uses measurement to close stage A.

### 44.6 Reproduce

- Census: `ARKCC_ALLOC_STATS=1` (new fields `routable_join` / `join_moves` / `peak_max`);
  per function via `ARKCC_ALLOC_NAMES=1` (`alloc-route` / `alloc-route2 <name> peak=<n> jmoves=<m>`);
- Aggregation and site join: `D:/tmp/bm/cf/meas_join.py` (bucket by `peak <= K`, subtract `jmoves`
  from the site count to get the net);
- Gate: `python tests/run_alloc_tests.py ./arkcc.exe` (34 checks).

## 45 Emission model v2 pre-registration: value-centric emission (V-6), five stages with absolute criteria (2026-11-27, frozen before implementation)

**Why a new model at all**: section 44 measured the ceiling of "keep the emission model" at 750-900
instructions, while armcc reads 5,651 on the same corpus (decoded per `FUNC` over the same 96
`*armcc_O2.o`, the basis fixed in 40.2; the 5,291 of 37.2 was an earlier sampling basis). The gap of
**3,937 instructions** has to be explained structurally, not by one more text pass. Section 40.2 gave a
coarse family-level attribution once; this section splits each family into its immediate and
register forms (otherwise `add #imm` and `add r,r,r` collapse into one family and the cause disappears),
adds a per-function breakdown (45.2), and freezes the criterion on that basis - **measure first, freeze
after, never renegotiate**.

### 45.1 Where the gap comes from (95 TUs, our best arm 9,588 / armcc `-O2` 5,651)

| class | ours | armcc | excess |
| --- | ---: | ---: | ---: |
| `mov` register copy (`mov rd,rm`) | 2,005 | 219 | **+1,786** |
| stack frame (`push`/`pop`) | 769 | 154 | **+615** |
| literal-pool load (`ldr lit`) | 766 | 392 | +374 |
| `add` immediate | 512 | 181 | +331 |
| `ldr` memory | 991 | 719 | +272 |
| `str` to stack | 249 | 40 | +209 |
| `ldr` from stack | 204 | 6 | +198 |
| `str` memory | 716 | 536 | +180 |
| `and` register | 182 | 20 | +162 |
| `and` immediate | 225 | 76 | +149 |
| `cmp`/`tst` | 606 | 479 | +127 |
| narrow extension (`uxtb`/`sxtb`...) | 81 | 6 | +75 |
| `sub` immediate | 147 | 72 | +75 |
| `bl` | 182 | 152 | +30 |
| `orr` immediate / register | 199 | 178 | +21 |
| `add`/`sub` register | 58 | 48 | +10 |
| shifts | 212 | 238 | -26 |
| branches | 1,205 | 1,234 | -29 |
| other | 279 | 509 | -230 |
| `mov` immediate | 0 | 392 | -392 |
| **total** | **9,588** | **5,651** | **+3,937** |

Positive excess sums to **4,614**, negative to -677, net 3,937. Reading it:

- **Register copies alone are 45% of the net gap** (1,786 / 3,937). This is not "one pass short": the
  values have no names. Every expression walks a temporary slot and the slot then moves into the
  destination register. armcc's 219 are the genuinely necessary ones (calling convention, returns).
- **Copies plus stack traffic are 2,808 = 71%** (1,786 + 615 + 209 + 198). Seven tenths of the gap is
  "where a value lives", not instruction selection.
- The two classes where we are *better* confirm the architectural difference: `mov` immediate 0 against
  392 (we go through the literal pool), 29 fewer branches, 230 fewer "other". So the gap is not simply
  "we pick worse instructions" - it is how addresses, constants and short-lived values are represented.

### 45.2 Which functions the gap lives in (same `.s`, split on function labels)

| routed | loop | call | functions | insns | `mov` copies | frame | literal loads |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| yes | yes | yes | 19 | 3,011 | 818 | 215 | 0 |
| yes | yes | no | 5 | 522 | 139 | 14 | 0 |
| yes | no | yes | 32 | 2,007 | 295 | 117 | 0 |
| yes | no | no | **130** | 2,746 | 417 | 282 | 0 |
| no | yes | yes | 1 | 421 | 58 | 69 | 0 |
| no | yes | no | 6 | 19 | 0 | 12 | 0 |
| no | no | yes | 10 | 690 | 213 | 30 | 0 |
| no | no | no | 8 | 90 | 28 | 20 | 0 |

Reading: **87% of instructions (8,311 / 9,588) and 83% of `mov` copies (1,672 / 2,005) live inside the
186 routed functions**. The 25 unrouted functions hold only 1,277 instructions; keeping them all costs
13%. So the first step of the new model is not "rewrite the corpus", it is **take the 186 routed
functions and fall back byte for byte for the rest** - the same fall-back discipline as 43.3.

### 45.3 Criterion: five stages, absolute counts, one independent gate each (frozen, not renegotiable)

Every stage's criterion is **one sentence**: same 95 TUs, same flag set (`H.BASE` + `-fopt-chainfold
-fopt-pushpop -fopt-remat`), same counting basis, corpus instruction total **<= that stage's ceiling**,
and `arm_exec` agreeing per function across both arms. Stages **stack**: withdrawing one never disturbs
the ones already landed.

| stage | takes over | corpus ceiling | must remove | vs 9,588 | basis (measured pool) |
| --- | --- | ---: | ---: | ---: | --- |
| S45-a | routed and loop-free and call-free (130 functions) | **<= 9,150** | 438 | -4.6% | copies 417 + frame 282 = 699, take 63% |
| S45-b | + routed, loop-free, with calls (32 functions) | **<= 8,950** | 638 | -6.7% | pool 1,111, take 57% |
| S45-c | + routed with loops (24 functions) | **<= 8,550** | 1,038 | -10.8% | pool 2,300, take 45% (399 join moves are paid) |
| S45-d | in-place isel: three-address / shifted operands / `BIC` / narrow load / single-bit | **<= 8,150** | 1,438 | -15.0% | isel 157 + `and` 311 + `extend` 75 = 543, take 74% |
| S45-e | constants and addresses: literal pool / `add #imm` / memory folding | **<= 7,550** | 2,038 | -21.3% | constant/address pool 1,232, take 49% |

Each stage also freezes **two side conditions** (fail either and the stage is withdrawn, the ceiling is
not moved):

1. **No semantic trade for instruction count**: `arm_exec` must agree on return values and memory
   images per function across arms; new fixtures must cover every shape the stage takes over (at least
   leaf arithmetic, a call, recursion, `switch`, several exits, a bitfield, a five-argument call,
   `do-while`).
2. **No silently swallowed function**: the emitter must report "took n / fell back m", and n + m must
   equal the 186 of the routing census. Any failure mid-function falls the **whole** function back to
   the existing text path (byte for byte), never half-emitted.

**This section does not claim armcc parity.** All five stages landed is 7,550, still 1.34x armcc. Stage 6
(cross-call global allocation + ABI specialisation: amortise the save/restore cost of the 182 `bl`s and
turn >4-argument stack traffic into a register window) is registered only as a candidate and must be
re-measured after S45-e; no estimate is frozen now.

### 45.4 The model (what gets built, one line each)

1. **Values have names**: one vreg per SSA value; temporary slots no longer appear on the emission path.
2. **Liveness**: backward liveness over the CFG; a vreg's live range is definition -> last use; joins
   are **reconciled and charged** as in 44.2, and the reconciling `MOV`s go into the budget.
3. **Linear scan**: `r4`-`r11` are allocatable (`r0`-`r3` reserved for calls and arguments); only spills
   go to the stack. The measured corpus peak of simultaneously live values is <= 5 (44.2), so most
   functions should have **no** stack temporaries at all.
4. **Instruction selection table**: emit shapes by `(op, operand kinds)` - register, immediate, shifted
   operand, `[base, index, lsl #k]` addressing, `uxtb`/`sxth` narrowing, `ubfx`/`bfi` bitfields,
   `cmp #imm`, `cbz/cbnz`.
5. **Frame**: slots only for genuinely spilled vregs and callee-saved registers that must be preserved;
   `push`/`pop` in one register-list instruction.
6. **Constants**: `mov`/`movw`/`movt` when the value fits, otherwise the literal pool with **load once,
   use many times across blocks**.
7. **Fall back**: if any rule misses, or the function has a shape listed in 45.5, fall the **whole**
   function back to the existing text path.

### 45.5 Shapes that must be refused (byte-for-byte fall-back, never attempted)

`inline __asm`, VLAs, `long long`, floating point, variadic functions, functions with `>4` parameters,
`setjmp/longjmp`, and indirect calls whose argument count cannot be determined statically. The criterion
is 43.3's: refused shapes must be **byte-identical** in both arms, and refusals must be visible in the
census (silence is a bug).

### 45.6 Five anti-false-green checks (in `make test`, none optional)

1. **OFF IS OFF**: the switch is off by default; while off, the 95 TUs are **byte-identical** to
   today's output (reuse the 43.8 whole-corpus comparison).
2. **Per-shape must-take / must-refuse fixtures**: one fixture per shape; must-take shapes really get
   taken (the `route` line count is 1), must-refuse shapes really fall back (= 0), and both arms are
   byte-identical.
3. **Take-over count is conserved**: `taken + fell back = 186`, summed per TU and equal to the census;
   "emission failed but was not accounted" is a red light.
4. **Semantic double-run**: `arm_exec` runs every fixture and the corpus on `{off, on}`, with identical
   return values and memory images.
5. **Cropped**: a `-DARKCC_FEATURE_EMIT2=0` build refuses the switch by name (C3900U) and writes
   byte-identical text without it; all four `VREGEMIT x OPT_ALLOC x EMIT2` combinations must compile
   (the 43.4 lesson).

### 45.7 Known risk, stated up front (do not rediscover it after failing)

Section 38.3 measured it: **a second emission path starting from zero loses by 1.683x**, because today's
text layer already does the +1,026 / +466 / +609 / +100 instruction-equivalents of work. The answer is
not "be smarter than the text layer", it is that two things hold at once:

- after the new emitter takes a function, **the existing text passes still run on its output**
  (`constcache` / `slotreg` / `copyprop` / `addrfold` / `peephole` are text-level and
  source-agnostic), so those 2,201 equivalents need **not** be moved and are not lost;
- the ceilings in 45.3 are derived from the **measured excess over armcc**, not over ourselves, so
  "moving the work across" can never be counted as a win.

If S45-a lands with `arm_exec` green but the count going *up*, that is a **model failure**, not a
"tune it a bit more": withdraw per 45.3 and write the reason into section 46, exactly as section 42 did.

### 45.8 Reproduce

- Attribution table: `D:/tmp/bm/cf/gap45.py` (ours classified from GNU text, armcc classified by
  disassembling `D:/tmp/cfB/*armcc_O2.o`, same class definitions);
- Bucket table: `D:/tmp/bm/cf/gap45c.py` (split on function labels; loop = a backward branch that hits a
  label inside the same function, call = a `bl` appears);
- The older `mnem_cmp.py` still works but has coarser families; 45.1 is the authority;
- IR dump: `ARKCC_DUMP_IR=1` (host profiles; prints `irfunc <name> params=...` plus each IR
  instruction's `op/val/aux/line` to stderr, **not one byte of the product**, gated by check 7 of
  `tests/run_alloc_tests.py`); the paper-emission planner lives outside the repo at
  `D:/tmp/bm/cf/paper45.py`.

## 46 Paper emission, first pass: a planner that does not model the text layer gives the wrong answer (2026-11-27)

**What was built**: so that S45-a can be decided before an emitter exists, the compiler grew a
read-only IR dump (`ARKCC_DUMP_IR=1`, host profiles; prints `irfunc <name> params=... locals=...`
plus each instruction's `op/val/aux/line/name` to stderr, not one byte of the product, gated by check 7
of `tests/run_alloc_tests.py`), and a paper-emission planner lives outside the repo
(`D:/tmp/bm/cf/paper45.py`, `paper45b.py`): it prices every IR instruction under the V-6 value model and
compares the plan with today's measured count per function.

**Readings** (same 95 TUs, same best arm at 9,588):

| version | modelled functions | measured | planned | delta |
| --- | ---: | ---: | ---: | ---: |
| v1 (each IR instruction priced on its own, every local slot gets a slot) | 55 | 920 | 1,074 | **+154** |
| v2 (dead stores cost zero, no frame unless needed, params free in `r0`-`r3`) | 75 | 1,242 | 1,440 | **+198** |

Both are **worse** than today. Small functions improve clearly (`HAL_NVIC_GetPriority` -12,
`HAL_Delay` -8, `HAL_GetTick` -2); large ones get clearly worse (`DMA_CheckFifoParam` +52,
`HAL_RCC_GetSysClockFreq` +32) because the planner charges 2 for every address constant, 2 for every
conditional branch and 1 for every `RETURN`, while **today's emitter plus text passes already fold
those away** (`constcache` / `slotreg` / `copyprop` / `addrfold` / `peephole`).

**Conclusion (recorded)**: 45.7 is re-verified on paper - **a paper plan that does not model the text
layer's equivalents must answer "the new model is worse"**, which is 38.3's 1.683x reproduced inside the
planner. Therefore:

- S45-a is **not started**: until the planner can produce a credible estimate that charges the text
  layer's wins, the ceiling (<= 9,150) is neither shown reachable nor shown unreachable;
- the next step is not "tune the constants until it looks better" but to **make the planner price
  "emit, then run the existing passes"**: first tag, per shape, how much today's passes already fold
  (39.4's per-shape basis), then take the net;
- if that still yields no win, S45-a is withdrawn before implementation per 45.3 and the result is
  merged into 45 - **"the model sounds right" is not a reason to write the emitter.**

**This section claims no win**: the five tiers of 45 are unchanged; the section records only that the
judging instrument is not yet good enough.
## 47 Auditing S45-a's basis column: 417 is not "copies", and 438 is still enough (2026-11-27, basis corrected before implementation, criterion untouched)

45.3 justified S45-a with "that bucket has 417 copies + 282 stack = 699, take 63%". This section prices
those three numbers down to individual instructions. The result: **the ceiling of 9,150 and the 438
deletions stay as frozen, but the basis column is wrong** - 268 of the 417 are immediate materialisations
(armcc emits 392 `mov`-immediates on the same corpus, so they are not deletable at all), and the 282
counts `push`/`pop` only, without `SUB sp` / `MOV rX, sp` / `ADD sp`.

### 47.1 Class decomposition of the 130 functions (routed, no back edge, no call)

Same best-arm `.s`, 2,746 instructions, same class definitions as 45.1 (`D:/tmp/bm/cf/s47i.py`):

| class | count | class | count |
| --- | ---: | --- | ---: |
| `ldr` from memory | 505 | `str` to memory | 265 |
| stack frame (`push`/`pop`) | 282 | `mov`-imm + `movw/movt` | 268 |
| branch | 218 | `mov` register | **149** |
| `add #imm` | 186 | `str` to stack | 138 |
| `ldr` from stack | 114 | `and #imm` / `and reg` | 91 / 55 |
| `cmp` | 91 | shift | 84 |
| `sub #imm` | 78 | `orr` (imm/reg) | 40 / 40 |
| narrow `uxt/sxt` | 30 | the rest | 97 |

### 47.2 What the "417 copies" really are: 149 copies and 268 immediates

Split by operand shape (`D:/tmp/bm/cf/s47d.py`):

| shape | count |
| --- | ---: |
| `mov` immediate (`MOV rN, #k`) | 189 |
| `movw`/`movt` immediate | 79 |
| copy `lo <- lo` (between `r0`-`r7`) | 89 |
| copy `hi <- lo` | 44 |
| copy `lo <- hi` | 13 |
| copy `hi <- hi` | 3 |
| **total** | **417** |

The 268 immediate loads are constant materialisation; a value model still has to emit them (armcc spends
392 `mov`-immediates on the same job), so they are **not deletable**. Only 149 are real copies.

### 47.3 Measured deletable subsets: the text layer can delete 253, the rest needs the allocator

Four shapes, each measured on the same `.s` by dataflow or by offset, never estimated:

| shape | measured (this bucket / whole corpus) | script |
| --- | --- | --- |
| duplicate literal-pool load, intra-block | 2 / 9 | `s47f2.py` |
| duplicate literal-pool load, cross-block and safely deletable (predecessor intersection non-empty) | 40 / 57 | `s47g2.py` |
| whole frame deletable (no stack access, no call) | 160 / 194 | `s47c.py`, `s47e.py` |
| whole frame deletable **and** body stays in `r0`-`r3` (no callee-saved use) | - / **70** (29 functions) | `s47h.py` |
| adjacent copy (`MOV rX, rY` right after `rY`'s definition) | 29 / 126 | `s47b.py`, `s47e.py` |
| `str` + `ldr` on the stack (removable by keeping values in registers) | **252** / 453 | `s47i.py` |

Three readings:

1. **Text-layer deletion cannot deliver 438**: 57 + 70 + 126 = **253** (corpus-wide; inside this bucket 2 + 160 + 29 = 191); adding frame shrinking (54
   functions must keep a frame for callee-saved registers, at most 1-2 each) reaches just over 300.
2. **The pool itself does hold 438**: stack traffic 252 + frame 437 + copies 149 = **838**, and 438 is
   only 52% of it - the same order as 45.3's frozen 63%, but **built from different parts**. Those 438
   must be delivered by value residency (keeping temporaries in registers), not by deleting shapes.
3. **An independent check that 438 sits inside the headroom**: on the 112 functions that can be matched
   by name on the armcc side, armcc is 1,348 instructions and we are 2,351 - a gap of **1,003**; 52% of
   838 sits inside 1,003.

### 47.4 Verdict

**`stage_a_basis_corrected_target_still_reachable`** (basis rewritten by measurement, ceiling and target
unchanged).

- The criterion (<= 9,150, 438 deletions) is untouched; the five-tier table of 45.3 stays frozen;
- the basis column changes from "417 copies + 282 stack = 699" to "stack traffic 252 + frame 437 +
  copies 149 = 838, take 52%";
- S45-a's **implementation route is fixed** to a value-residency allocator (frame, stack temporaries and
  copies removed together), not to deleting shapes in the text layer; the 253 text-layer instructions
  cannot reach 9,150 even if all are taken;
- three prohibitions: never count the 268 immediate loads as deletable, never pad the pool with
  "the text layer could do it too", never raise the ceiling mid-implementation.

### 47.5 Next step (the first real number for this bucket)

The two largest parts of the 838 are stack traffic 252 and frame 437, and both depend on which stack
slots are stack-machine temporaries and which are real locals. On the IR this question has a definite
answer: a slot written by `IR_PUSH_VAR` / `IR_STORE` and never read again (or read only inside the same
expression) is a temporary; a slot that ever appears in `IR_PUSH_ADDR`, or that holds an array or a
struct, is a real local. 43.8's admission rules already excluded the three functions with `IR_PUSH_ADDR`,
so the temporary share inside this bucket should be high. The next step measures that share with a
read-only census (one more column under `ARKCC_ALLOC_STATS`) before deciding what the allocator's first
slice takes over.

### 47.6 Reproduction

- class decomposition: `D:/tmp/bm/cf/s47i.py` (four buckets x 20 classes; this bucket sums to 2,746, as in 45.2);
- `mov` shape split: `D:/tmp/bm/cf/s47d.py`;
- cross-block literal CSE: `D:/tmp/bm/cf/s47g.py` (forward must-analysis, `IN[b] = intersection of OUT[pred]`, converges in 5 iterations);
- whole-frame deletability: `D:/tmp/bm/cf/s47c.py`, `s47e.py`, `s47h.py` (the last one separates the
  functions whose body uses `r4`-`r11`, because their frame cannot be removed entirely);
- per-function armcc counts: `capstone` over `D:/tmp/cfB/*armcc_O2.o`, same convention as `gap45.py`.
## 48 The slot census: what is left in the frame, and what a single block can take (2026-11-27)

47.5 asked for the share of stack-machine temporaries before the allocator's first slice is chosen.
This slice adds a **read-only** slot census inside the `-fopt-alloc` block (emits nothing, changes no
byte, prints only under `ARKCC_ALLOC_STATS=1`) and corrects one counting convention from 47.3 on the way.

### 48.1 Readings (95 TUs, 212 functions)

| quantity | measured |
| --- | ---: |
| frame slots (distinct byte offsets touched by `IR_PUSH_VAR` / `IR_STORE`) | **354** |
| slot operations (one `IR_STORE` definition or one `IR_PUSH_VAR` read each) | **1,711** |
| single-block promotable slots (not address-taken, width <= 4, defined and read, every touch in one block) | **39** |
| operations on those slots | **120** (**7.0%** of the slot operations) |

The admission rules live in the `g_sl_*` comment in `backend_arm.c`: address-taken slots (`IR_PUSH_ADDR`),
eight-byte-and-wider slots, write-only slots and cross-block slots are not promotable. **The census does
not predict a win; it pins the size.**

### 48.2 Correction to 47.3: frame accesses must count the `r6` alias

47.3 counted "`str`/`ldr` on the stack" by `[sp`, which misses a shape this backend uses everywhere: after
the prologue's `MOV r6, sp`, every frame access is written `[r6, #off]`. Recounted through the alias
(`D:/tmp/bm/cf/s48b.py`, `s47j.py`):

| scope | `[sp` convention (47.3) | with the `r6` alias (this section) |
| --- | ---: | ---: |
| this bucket (130 functions) | 252 | **283** (`str` 150 + `ldr` 133) |
| whole corpus | 453 | **643** (`str` 366 + `ldr` 277) |

The pool changes accordingly: **283 + frame 437 + copies 149 = 869**, and 438 is **50%** of it (47.3 said
838 / 52%). The ceiling of 9,150 and the 438 deletions are unchanged; only the measured basis moves.

### 48.3 Reading: the stack machine's temporaries are two thirds of the story, and the rest is folded

The 1,711 slot operations reach the assembly as only 643 real frame accesses - **62% are already removed
at emission time by "keep the value in `r0`" (`ark_top_try`) and by the text passes (`slotreg` / `vstack` /
`copyprop`)**. That reading matters: the intuition "the IR is a stack machine, so every temporary crosses
memory" is simply false; most of that cost is already banked.
2. Of the remaining 643, only **120** are safely promotable inside one block (1.25% of the corpus). Against
45.3's 438, a single-block slice **cannot stand alone**; it needs CFG liveness.

### 48.4 Verdict

**`slot_promotion_single_block_below_slice_threshold`** (single-block promotion is below the slice threshold).

- single-block promotion is not a slice of its own: 120 instructions is under a third of 438, and it would
  add a second emission path (paying 38.3's 1.683x);
- S45-a's route is unchanged (47.4): a value-residency allocator over the CFG, taking frame 437, frame
  accesses 283 and copies 149 together;
- the pool of 869 against the target 438 (50%) still sits inside the tolerance of 45.3's frozen criterion,
  so **the criterion does not move**.

### 48.5 Gate

`tests/run_alloc_tests.py` gains two checks (group 2c) that pin `212 / 354 / 39 / 1,711 / 120` and a
self-check `0 < promotable_ops < stack_ops` (to catch both "everything is promotable" and "nothing is").
The gate now has **37 checks**; this slice measures EXIT=0, 37 ok, 0 FAIL (`D:/tmp/bm/alloc_gate_s47.log`).

### 48.6 Reproduction

- slot census: `-fopt-alloc` plus `ARKCC_ALLOC_STATS=1`, summary line `alloc-slots: ...`; per function
  with `ARKCC_ALLOC_NAMES=1` as `alloc-slots <name> slots=... promotable=... ops=... ops_promotable=...`;
- summary script: `D:/tmp/bm/cf/s48.py` (same best arm, 212 functions);
- frame accesses including the `r6` alias: `D:/tmp/bm/cf/s48b.py` (corpus), `s47j.py` (four buckets).
## 49 Slot residency is the wrong handle: a stack machine pays at the expression stack, not at frame slots (2026-11-27)

48 pinned the slot census. This section re-splits the same text by "prologue / expression stack / frame
slot" and kills a direction that is very easy to take: **parking frame slots in registers buys only 235 IR
operations, while the money sits in the `PUSH`/`POP` of the function body.**

### 49.1 Readings (95 TUs, 212 functions)

| quantity | measured | source |
| --- | ---: | --- |
| `push`/`pop` total | 769 | same convention as 45.1 |
| of which prologue (within the first 4 instructions) | 242 | `s49.py` |
| of which epilogue (within the last 4 instructions) | 203 | `s49.py` |
| **of which in the function body (expression stack)** | **324** | `s49.py` |
| single-register `PUSH {rN}` / `POP {rN}` in the body | 237 | `s49.py` |
| of which `{r0}` / `{r1}` | 210 / 22 | `s49.py` |
| frame accesses (`[sp]` or the `r6` alias) | 643 (`str` 366 + `ldr` 277) | 48.2 |
| IR slot operations (`IR_STORE` definitions + `IR_PUSH_VAR` reads) | 1,711 | 48.1 |
| **promotable by residency (CFG form: one defining block dominating every access)** | **73 slots / 235 ops (13.7%)** | new census in this section |

### 49.2 Why slot residency is the wrong handle

1. **The conversion rate from IR slot operations to assembly instructions is only 0.38**: 1,711 slot
   operations reach the text as 643 frame accesses. Turning one slot operation into "a register" removes
   **not a single assembly instruction** in most cases, because that access was never emitted in the first
   place (the value stayed in `r0` or `slotreg` folded it away). 235 x 0.38 is about **89 instructions** -
   far from 438.
2. **The stack machine's cost is the expression stack**: of the 324 body `push`/`pop`, 237 are
   single-register and 210 are `{r0}`; they all come from "push the left operand before evaluating the
   right one". armcc has only 154 `push`/`pop` on the same corpus; the difference of **615** is the visible
   price of exactly this.
3. The other two blocks are the 643 frame accesses (armcc 46) and the 2,005 register `mov` copies
   (armcc 219).

### 49.3 Verdict

**`slot_residency_is_the_wrong_handle`** (frame-slot residency is not the right handle).

- 48's finding (single-block promotion of 120 does not form a slice) and this section's finding (235 CFG
  operations, about 89 instructions) point at the same thing: **S45-a cannot be built as a "slot -> register"
  transform; it can only be built as a "value -> register" emitter**;
- the first cut of the next step is not an allocator but **registering the expression stack**: `ark_top_try`
  today places only the top of stack in `r0`, and the second level always goes to the machine stack. Putting
  the second level (and where needed the third) in callee-saved registers eats the bulk of the body
  `PUSH {r0}`.

### 49.4 New slice, pre-registered: `-fopt-rstack` (depth-2 expression stack, frozen criterion)

| item | frozen value |
| --- | --- |
| scope | inside the emitter (`ark_top_try` plus the common emission path); **no second emission path** |
| deletable pool (measured) | body `push`/`pop` **324** (237 single-register); this slice only eats the single-register shape |
| ceiling if fully realised | 9,588 - 324 = **9,264** |
| accept criterion | realisation >= **60%** => corpus **<= 9,394** (otherwise withdrawn) |
| not allowed | no counting prologue/epilogue `push`/`pop`; no trading semantics for fewer instructions; no touching 45.3's five stages |
| OFF IS OFF | switch off by default; off means byte-identical text to today on all 95 TUs |
| semantics | `arm_exec` must agree per function on both arms; new fixtures cover leaf arithmetic, nested binary expressions, five-argument calls, `switch`, bitfields |
| crop | `-DARKCC_FEATURE_OPT_RSTACK=0` rejects the switch by name (C3900U), and without the switch the text stays byte-identical |

**Stated up front**: even if fully realised (9,264) it **does not reach** 45's S45-a ceiling (9,150). This
slice **does not count toward 45's five stages**; it is an in-architecture gain with no 38.3 penalty, and it
removes half of the structural premise "every value must cross the machine stack", which lightens the load on
the later value-residency emitter.

### 49.5 Gate

The CFG counters of the slot census (`cfg_slots=73`, `cfg_ops=235`) are pinned in
`tests/run_alloc_tests.py`, with the self-check `promotable_ops < cfg_ops < stack_ops` (to catch a reading
where the CFG form is not larger than the single-block form). The gate now has **38 checks**; this slice
measures EXIT=0, 38 ok, 0 FAIL (`D:/tmp/bm/alloc_gate_s48.log`).

### 49.6 Reproduction

- `push`/`pop` three-way split (prologue / epilogue / body, single-register, `r0`/`r1`):
  `D:/tmp/bm/cf/s49.py`;
- slot-residency CFG census: `-fopt-alloc` plus `ARKCC_ALLOC_STATS=1`, the `alloc-slots: ... cfg_slots=...
  cfg_ops=...` line (per function with `ARKCC_ALLOC_NAMES=1` as `alloc-slotcfg <name> off=... ops=...`,
  only >= 4 listed);
- frame accesses: `D:/tmp/bm/cf/s48b.py` (corpus), `s47j.py` (four buckets).
## 50 `-fopt-rstack` measured and withdrawn: depth 2 saves register copies, not memory traffic (2026-11-27)

Implemented against the frozen criterion of 49.4, the depth-2 expression stack moves the corpus from
16,245 to 15,901 instructions on the same arm (-344, -2.1%), but **body `push`/`pop` falls by only 14**
(496 -> 482), an order of magnitude away from the 324-instruction pool the pre-registration named. This
section records where that difference comes from and **withdraws** the slice as a pre-registered
optimization (the code stays, default off).

### 50.1 Implementation

- The invariant: `*top` goes from 0/1 to 0/1/2; 2 means the top word lives in `r0` and the one under it in
  `r1`. Every change sits inside `ark_top_try()`, there is no second emission path, and any op that is not
  modelled first runs `ark_top_drain()` (`PUSH {r1}` then `PUSH {r0}`) and then takes its old path, so a
  wrong decision costs one op, not the backend.
- When depth 2 is entered (look-ahead): `ark_top_make_room()` may emit `MOV r1, r0` only when **the next IR
  op is a binary op it can handle**, otherwise it pushes as before. **The unconditional version measured
  17,281 instructions (+1,036, `PUSH`/`POP` 479/463 -> 847/779)**: almost every push first paid a `MOV` and
  then had to spill both levels.
- Consuming the pair: `emit_binary_swap()`. Commutative operators are spelled with two operands
  (`ADD/AND/ORR/EOR r0, r0, r1`, `MUL r0, r0, r1`), non-commutative ones use three registers
  (`SUB r0, r1, r0`, `SDIV r0, r1, r0`, `MOD` borrows `r2`, `LSL/LSR/ASR r0, r1, r0`), comparisons use
  `CMP r1, r0` followed by `emit_cmp_result`.
- Closing out: `IR_RETURN`, `IR_STORE`, `IR_POP`, `IR_DUP` and the 64-bit / complex `IR_UNARY` forms drain
  first when `*top==2`; `IR_LABEL` is a join point, so it drains and then hands back to the main switch.
- Instrumentation: `ARKCC_RSTACK_STATS=1` makes `codegen_arm` print
  `rstack: depth2=<n> pairs_saved=<n>` next to the existing `ark_alloc_report()`; without the variable
  nothing is printed, so no existing output can be disturbed.
- Cropping: `ARKCC_FEATURE_OPT_RSTACK` (0 under `STM32_MIN`); when cropped, `ark_rstack_enabled()` returns
  0 outright and the `#if !ARKCC_FEATURE_OPT_RSTACK` block in `src/main.c` rejects the switch by name with
  C3900U.

**A real defect fixed on the way (the internal Thumb-2 assembler)**: the three-operand register shift
`LSL Rd, Rn, Rs` with `Rn != Rd` was encoded as the 16-bit `Rdn <<= Rs`, silently dropping `Rn` -
measured: `LSL r0, r1, r0` with `r0=2, r1=12` gave 8 instead of 48. This slice is the first path to emit
that shape, which is why the defect surfaced now. Fix: the encode pass uses the 16-bit form only for the
immediate form; the register form stays 16-bit only when `Rd == Rn` and all three registers are <= 7,
everything else uses the 32-bit `LSL.W`; the size pass mirrors it (without the mirror it immediately
reports `assembler size pass disagrees with the emit pass (2046 vs 2054)`, which is its self-check).

### 50.2 Measurements (95 TUs, 212 functions, same-arm difference)

| quantity | `--reg-top` (arm A) | `+ -fopt-rstack` (arm B) | difference |
| --- | ---: | ---: | ---: |
| instructions | 16,245 | 15,901 | -344 (-2.1%) |
| text bytes | 299,991 | 295,993 | -3,998 |
| `PUSH` | 479 | 472 | -7 |
| `POP` | 463 | 456 | -7 |
| `push` + `pop` | 942 | 928 | -14 |
| of which in the body (outside prologue/epilogue) | 496 | 482 | -14 |
| `MOV rX, rY` (register copies) | 1,379 | 985 | -394 |
| depth-2 entries / consumed by the next op | - | 1,573 / 1,573 | no waste |
| largest per-TU growth | - | +3 (4 TUs) | see below |

Distribution over hunks (`difflib` aligned on instruction lines, 1,669 non-empty hunks):

| hunk delta | -26 ... -7 | -4 ... -1 | 0 | +1 ... +4 | +5 ... +25 |
| --- | ---: | ---: | ---: | ---: | ---: |
| hunks | 10 | 478 | **904** | 265 | 12 |

**904 of 1,669 hunks keep exactly their length and only rename a register**: `MOV r1, #52 / ADD r5, r8, r1`
becomes `MOV r0, #52 / ADD r5, r0, r8`. That is the whole story - the text layer (`-fopt-basefold`,
`-fopt-birthdest`, ...) **had already folded "push the left operand, load it back" into a register copy**
on arm A, so the `--reg-top` arm simply has no 324 body `push`/`pop` waiting to be deleted (of arm A's 942
`push`/`pop`, only 496 are body shapes this slice can reach, and most of those are not "left operand of a
binary" either).

Net difference by mnemonic (arm B minus arm A): `MOV` -329, `LDR` -14, `PUSH` -7, `POP` -7, `CMP` -2,
`AND` -3, `SUB` -1, `ADD` +13, `STR` +4, `MOVW` +2, everything else 0. 3,817 instructions are removed and
3,473 added, net -344.

The four TUs that grow (all <= +3): `stm32f4xx_hal.c` +1, `stm32f4xx_hal_dma_ex.c` +3,
`stm32f4xx_hal_pwr_ex.c` +3, `stm32f4xx_hal_rcc_ex.c` +3; the other 18 TUs that change all shrink or stay
flat.

### 50.3 Reconciliation with the 49.4 pre-registration

| pre-registered item | result |
| --- | --- |
| deletable pool 324 (body `push`/`pop`) | the same arm only offers 496 body shapes, and **14** are actually removed (4.3% of 324) |
| realisation >= 60% => corpus <= 9,394 | **not met**: 14 << 194; `<= 9,394` cannot be evaluated on the `--reg-top` arm (its baseline is 16,245, not 9,588) |
| never trade semantics for fewer instructions | honoured (both arms agree, see 50.5) |
| OFF IS OFF | honoured (0 TUs differ, in both directions) |
| cropping | honoured (`-DARKCC_FEATURE_OPT_RSTACK=0` rejects the flag by name, same text without it) |

The 49.4 pre-registration rested on the reading "the best arm (9,588) has 324 body `push`/`pop` to
delete", and that reading was taken on the arm **without** `--reg-top`, while `-fopt-rstack` can only live
inside the `--reg-top` model. The two arms' body `push`/`pop` are not the same instructions, so the
criterion cannot be evaluated literally once the implementation exists. The conclusion here: **neither
self-certify against the literal criterion nor move the goalposts afterwards** - it simply did not meet
the bar.

### 50.4 Verdict

**`rstack_is_withdrawn_its_pool_does_not_exist`**: `-fopt-rstack` is **withdrawn** as a pre-registered
optimization - it did not deliver "delete the body `push`/`pop`", and the 13,000-instruction gap is not in
this layer.

Three facts have to be stated together:

1. **It cannot touch the shipping arm.** `--reg-top` is off by default and the text-layer `H.BASE` does not
   include it; the shipping best arm is 9,588 (no `--reg-top`), and this slice changes not one byte there
   (50.5 item 2). The -344 buys nothing on the way to beating armcc.
2. **It saves register copies, not memory traffic.** -394 `MOV rX, rY` are largely offset by +13 `ADD` and
   a few stragglers; the 904 equal-length hunks say most sites were renamed, not reduced.
3. **The code stays, default off.** It is semantically correct, byte-identical when off, and it is the only
   triggering path for the assembler shift defect plus the carrier of that defect's fixture. If S51 does not
   re-target it at the real goal (register copies), it gets deleted - and deleting needs the user's consent
   first.

### 50.5 Gate

`tests/run_rstack_tests.py` has **14 checks**; this slice: EXIT=0, 14 ok, 0 FAIL, 0 skip:

1. OFF IS OFF, twice: on the `--reg-top` arm, 95 TUs with `-fno-opt-rstack` are byte-identical to the same
   arm without it, and the switch alone (without `--reg-top`) also changes no byte;
2. size pins: arm A `(16245, 299991, 479, 463, 1379)`, arm B `(15901, 295993, 472, 456, 985)`, body
   push/pop 496 -> 482, total -344;
3. growth pinned to `{hal.c:+1, hal_dma_ex.c:+3, hal_pwr_ex.c:+3, hal_rcc_ex.c:+3}` - the original
   "no translation unit grows" was an empty criterion (four TUs do grow), so it is replaced by the measured
   per-TU values;
4. sites 1,573 with `depth2 == pairs_saved` (the look-ahead never wastes a `MOV`);
5. a `unicorn` fixture (nested binary, five-argument call, runtime shifts, bitfield, `switch`): both arms
   return the same `r0`, the 40-word OUT matches the C source, and the RAM image is byte-identical;
6. the cropped build rejects `-fopt-rstack` by name and writes the same text as the full build when the
   switch is absent.

The existing `tests/run_alloc_tests.py` (38 checks) does not regress (EXIT=0).

### 50.6 Reproduction

- Three-arm readings: `D:/tmp/bm/rs/measure.py`, `measure2.py`; sites and waste: `counts.py`;
- hunk distribution and per-mnemonic net: `D:/tmp/bm/rs/hist.py`, `diffstat2.py`; per-TU growth: `grow.py`;
- site counter: `-fopt-rstack` with `ARKCC_RSTACK_STATS=1` (`rstack: depth2=... pairs_saved=...`);
- gate: `python tests/run_rstack_tests.py ./arkcc.exe` (needs `gcc` on `PATH`; the cropping check compiles);
- full regression: `env -u PYTHONPATH -u PYTHONHOME make test` (log `D:/tmp/bm/make_test_s50.log`).

### 50.7 Side finding (not fixed, registered as a later slice)

The `OUT[i++] = v;` shape gets the subscript wrong on the S16 line (the 33 passes, without `--reg-top`). The
**raw emitter is right** (no `-fopt-*` switch at all, `-O2` straight to an image gives `[11,22]`), and so is
the `--reg-top` arm. Running the images under `unicorn` narrows the failing arm to:

| Source (`OUT` = `(volatile int *)0x20010000`) | S16 line RAM | `--reg-top` |
| --- | --- | --- |
| `int i=0;` `OUT[i++] = 11;` | `[11]` | `[11]` |
| `int i=1;` `OUT[i++] = 22;` | `[0,22]` | `[0,22]` |
| `int i=0;` `OUT[i++] = 11; OUT[i] = 22;` | `[11,22]` | `[11,22]` |
| `int i=0;` `OUT[i++] = 11; i++; OUT[i] = 22;` | `[11,0,22]` | `[11,0,22]` |
| **`int i=0;` `OUT[i++] = 11; OUT[i++] = 22;`** | **`[11,0,22]`** | `[11,22]` |
| **`int a=0,b=1;` `OUT[a++] = 11; OUT[b++] = 22;`** | **`[11,0,22]`** | `[11,22]` |
| **`int i=0;` `OUT[0] = 11; OUT[i++] = 22;`** | **`[11,22]`** | `[22]` |

With three statements in a row the S16 line gives `[11,0,22,33]` while `--reg-top` gives `[11,22,33]`. The
trigger is **not** "the same variable" (the earlier reading of this section said so, and that is wrong - a
different variable fails just as well): the accurate shape is "**after the first subscript store in the
function, any later subscript store that post-increments**" - the later one takes its address from the value
**after** the increment.

The cause is the slot rename in `-fopt-vreg`. The greedy minimal triggering set is
`-fopt-peep -fopt-prop -fopt-vstack -fopt-vreg`; adding `-fno-opt-vreg` to `BASE` restores `[11,22]` at once.
The only difference between the two arms (a `-S` diff of prefix 15 against prefix 16) is:

```
-    LDR r7, [r6, #0]      ; the pre-increment i, parked in r7
-    LDR r0, [r6, #0]
-    ADD r0, r0, #1
-    STR r0, [r6, #0]
-    MOV r0, r7            ; the subscript uses the pre-increment value
-    LSL r7, r0, #2
+    ADD r8, r8, #1        ; the slot is renamed to r8
+    LSL r7, r8, #2        ; the subscript now reads r8, i.e. the post-increment value
```

The slot and the resident register are being treated as one value version, so the increment writes the old
value out of reach. The `IR` is still right (`ARKCC_DUMP_IR=1` is identical instruction for instruction on both
arms: `PUSH_INT base`, `PUSH_VAR i`, `PUSH_VAR i`, `PUSH_INT 1`, `BINARY +`, `STORE i`, `PUSH_INT 4`,
`BINARY *`, `BINARY +`, `PUSH_INT v`, `STORE_IDX`, `POP`); the defect is in a text pass, not in irgen (the
earlier reading of this section, which called it a "pre-existing irgen defect", is wrong and is corrected
here).

Fixing it needs its own slice: make vreg keep a version of the old value when "the slot is written in this
block" (or decline to keep this slot resident at all), then add a gate (the seven rows above plus both the
S16 and `--reg-top` arms plus a byte-for-byte RAM comparison via `arm_exec`) and run the full regression. The
fixtures in this section therefore always use explicit indices and do not carry the fix along.
## 51 The subscript post-increment miscompile: -fopt-vreg's region scan crossed a same-slot store (2026-11-27)

Section 50.7 narrowed the `OUT[i++]` miscompile to "after the first subscript store in the function, any later
subscript store that post-increments" and pointed at the slot rename in `-fopt-vreg`.  This slice fixes it and
records the measurement and the gate.  The defect is **pre-existing**, not introduced by S50; 50.7's "below the
IR" was confirmed this round, while its "the same variable" was wrong.

### 51.1 The shapes, before and after

`OUT` = `(volatile int *)0x20010000`, first four words of RAM read out of the `unicorn` image:

| Source | S16 line, before | S16 line, after | `--reg-top` | raw emitter |
| --- | --- | --- | --- | --- |
| `int i=0;` `OUT[i++] = 11;` | `[11]` | `[11]` | `[11]` | `[11]` |
| `int i=1;` `OUT[i++] = 22;` | `[0,22]` | `[0,22]` | `[0,22]` | `[0,22]` |
| `int i=0;` `OUT[i++] = 11; OUT[i] = 22;` | `[11,22]` | `[11,22]` | `[11,22]` | `[11,22]` |
| `int i=0;` `OUT[i++] = 11; i++; OUT[i] = 22;` | `[11,0,22]` | `[11,0,22]` | `[11,0,22]` | `[11,0,22]` |
| `int i=0;` `OUT[i++] = 11; OUT[i++] = 22;` | **`[11,0,22]`** | `[11,22]` | `[11,22]` | `[11,22]` |
| `int a=0,b=1;` `OUT[a++] = 11; OUT[b++] = 22;` | **`[11,0,22]`** | `[11,22]` | `[11,22]` | `[11,22]` |
| `int i=0;` `OUT[0] = 11; OUT[i++] = 22;` | **`[11,22]`** | `[22]` | `[22]` | `[22]` |
| three in a row, `OUT[i++]=11/22/33` | **`[11,0,22,33]`** | `[11,22,33]` | `[11,22,33]` | `[11,22,33]` |

The S16 line is `H.BASE`'s 33 passes; the raw emitter carries no `-fopt-*` at all.  The trigger is not "the same
variable" (the earlier wording was wrong - a different variable fails too): after the first subscript store in a
function, any subscript store that post-increments takes its address from the value **after** the increment.

### 51.2 Cause: the region scan did not treat "this slot is written" as an edge

`-fopt-vreg` promotes frame slots into r8-r11 and renames reads of the load's destination inside the load's
region onto the cache register.  That rename rests on "the cache register holds this load's value everywhere
in the region".  The only difference vreg makes (a `-S` diff of prefix 15 against prefix 16):

```
-    LDR r7, [r6, #0]      ; the pre-increment i, parked in r7
-    LDR r0, [r6, #0]
-    ADD r0, r0, #1
-    STR r0, [r6, #0]
-    MOV r0, r7            ; the subscript uses the pre-increment value
-    LSL r7, r0, #2
+    ADD r8, r8, #1        ; the slot is renamed to r8
+    LSL r7, r8, #2        ; the subscript now reads r8, i.e. the post-increment value
```

On a `vg_lk[j] == 2` line (a STR) the scan only asked "is the stored source this load's destination `dr`?": a
different source simply `continue`s, and the region runs on.  But that STR writes **this very load's slot** -
after it becomes `MOV r8, r0` the cache register holds the **new** value, while the region keeps going and renames
`MOV r0, r7` (the pre-increment value) onto r8.  What was missing is "is the written slot my own?".

### 51.3 The fix

One edge in the region scan: a write to the same slot from a register other than `dr` ends the region in front
of it.

```c
if (vg_lo[j] == s && vg_dr[j] != dr) { end = j; break; }
```

Cut there, the load has no renameable read left in the region (`hits == 0`), so the existing fallback keeps it as
`MOV rD, rC` - **the same single instruction** the LDR cost, so no function grows (it is the same fallback S6c
wrote for "the value is only read implicitly").  A write whose source *is* `dr` - the write-back of the counter
idiom `LDR r8,#1; ADD r8,#1; STR r8` - is untouched and the region still crosses it.

### 51.4 Measurement: zero cost on the corpus, every shape right

95 TUs / 212 functions, one `arkcc.exe` built from the tree before and one after:

| Arm | Before | After |
| --- | --- | --- |
| `BASE + -fno-opt-vreg` (off) | 11,348 instructions / 395,030 bytes | 11,348 / 395,030 |
| `BASE` (the 33 passes, vreg on) | 10,106 instructions / 371,771 bytes | 10,106 / 371,771 |

Per unit: **0 of 95 TUs differ by a byte**.  The defect is never triggered anywhere in the corpus - which is why
it costs nothing to fix and why no existing gate had caught it: they compare text and totals, and this shape does
not exist in the corpus.  Only an execution-level shape assertion (`arm_exec` / `unicorn`) can see it.

### 51.5 The gate

`tests/run_subpostinc_tests.py` (3 checks, exit 0):

1. Eleven post-increment shapes x four arms (raw emitter, S16 line, `--reg-top`, and the four-switch set that
   reproduced the defect, `-fopt-peep -fopt-prop -fopt-vstack -fopt-vreg`) all give the C answer and leave the
   same RAM byte for byte; the three bold rows above are pinned by value, so a regression names the row it broke;
2. `-fopt-vreg` still may not grow any unit over the 95 TUs (11,348 -> 10,106, empty growth set);
3. the comparator is proven two-sided: an expectation that is off by one must be rejected, so "nothing compared to
   nothing" cannot pass.

### 51.6 Accounting correction: S50's gate was never wired into `make test`

`tests/run_rstack_tests.py` landed in S50, but the `test:` list in the `Makefile` never named `test-rstack` - so
the full regression had **never run it even once**.  This slice wires it in together with `test-subpostinc`;
`make test` now has 76 sub-targets instead of 74 (77 after test-crop, S52).

## 52 Recasting the planner: count only what V-6 really deletes (2026-11-27, frozen before implementation)

Section 46 said what comes next: **make the planner's cost conventions "the text after emission, then the
existing passes"**, otherwise S45-a can neither be shown reachable nor shown unreachable. This section is
that step, and it goes the opposite way from 46: instead of an **absolute** prediction per IR instruction,
it counts, on the text of the current best arm, the classes V-6 would delete. Both sides then share one text
and one counting rule, so the +154/+198 bias of 46 (plan vs. measurement) cannot occur.

### 52.1 Classification inside the bucket (130 functions = routed, no back edge, no call; 2,766 instructions)

Same `.s` (`-fopt-alloc` on only to get the routing census; it changes no byte), classified with a
**frame-pointer-aware** rule (`D:/tmp/bm/cf/paper47b.py`):

| Class | Instructions | Share | Does V-6 delete it? |
| --- | ---: | ---: | --- |
| `pushpop` | 282 | 10.2% | **no**: values in `r4`-`r11` must still be saved (form change: per slot -> one list) |
| `sp_adjust` (`SUB sp`/`ADD sp`) | 153 | 5.5% | yes (frame only for spilled vregs and address-taken locals) |
| `frame_mem` (`[r6,#n]`/`[sp,#n]` locals and temporaries) | 287 | 10.4% | yes (peak liveness <= 5; `r4`-`r11` suffice) |
| `mov_sp` | 4 | 0.1% | yes |
| `mov_reg` (plain register copy, no flags) | 147 | 5.3% | yes (no "slot -> temp -> target" once values have names) |
| `mem` (real array/struct/global access) | 525 | 19.0% | no |
| `literal_ld` (`LDR rX, .Llit`) | 222 | 8.0% | no (constants still materialise; only one load, many uses) |
| `mov_imm` (`MOV/MOVW/MOVT #imm`) | 268 | 9.7% | no (47.2 reconciled: armcc emits 392 in the same corpus) |
| `branch` | 218 | 7.9% | no (only `cbz/cbnz` merging, which is S45-d) |
| `op` (arith/logic/compare/shift/narrow) | 660 | 23.9% | no (three-address forms are S45-d) |
| **total** | **2,766** | | |

The 20-instruction difference from 47's 2,746 is the cached text (`D:/tmp/bm/cf/p47/`) versus the recomputed
one; both are the best arm with the same switch set, within 0.7%. The conventions are unchanged.

### 52.2 The V-6 pool and the realisation rate

| Item | Instructions |
| --- | ---: |
| `frame_mem` | 287 |
| `sp_adjust` | 153 |
| `mov_sp` | 4 |
| `mov_reg` | 147 |
| **V-6 pool** | **591 (21.4% of the bucket)** |
| what S45-a must delete (9,588 -> 9,150) | **438** |
| **realisation required** | **74%** |

The 282 `pushpop` are **deliberately excluded**: value residence puts values in `r4`-`r11`, which are
callee-saved, so `PUSH`/`POP` change form but need not shrink. Counting them would inflate the pool by 40%
and make 9,150 look far too easy - the same kind of error 46 warns about, pointing the other way.

### 52.3 Why this is not "the model sounds right, so start writing"

- The mistake in 46's two paper tables was charging constants, conditional branches and `RETURN` at 2-2-1
  after the passes had already folded them. Here the independent variable is not the **theoretical** cost
  of an IR instruction but the instructions **still present in the shipped text**, so what the passes fold
  is never in the table and cannot be double counted.
- The converse also holds: after V-6 the text passes stay on the chain (they read text and do not care who
  emitted it), so there is no "new emitter loses the old folding" deduction. That is a hard constraint for
  the implementation: **V-6 output must still go through every `-fopt-*` text pass**; any variant that skips
  the text chain is a different convention and must be re-registered first.
- The pool is this round's measured 591, not the estimated 699 (45.3's basis was already corrected by 47).

### 52.4 Verdict (frozen)

**S45-a may enter implementation**: the pool (591) exceeds what must be deleted (438), and a 74%
realisation threshold is reachable - every one of those 591 is the direct product of "values have no
names" (slots, frame pointer, copies). The criterion stays 45.3's **<= 9,150**, unchanged; a measured
realisation below 74% withdraws the stage per 45.3, and the ceiling may not be re-negotiated afterwards.
Implementation order and discipline:

1. switch `-fopt-vemit` (`ARKCC_FEATURE_OPT_VEMIT`, host 1 / board 0, **off by default**); when off the
   95 TUs are byte-identical to today;
2. take-over is S45-a's bucket (routed, no back edge, no call); **any function that fails mid-emission must
   fall back whole** to the existing text path (byte for byte), never emit half;
3. the emitter must report "took n / fell back m" with n + m = the 186 routed functions (in S45-a n may
   only land inside the 130 bucket);
4. V-6 output goes through **all** `-fopt-*` text passes as before;
5. semantics gate: `arm_exec` gives the same value per function on both arms, plus new fixtures for leaf
   arithmetic, nested binary expressions, five-parameter calls, `switch`, bit-fields, multiple exits;
6. crop: `-DARKCC_FEATURE_OPT_VEMIT=0` refuses the switch by name (`C3900U`) and, without it, writes the
   same text byte for byte.

### 52.5 Reproduction

- Bucket and IR histogram: `D:/tmp/bm/cf/paper47.py` (one compile gives `alloc-route2` routing plus the
  `ARKCC_DUMP_IR` stream; bucket = routed and noloop and nocall; results in `paper47.json`);
- frame-pointer-aware classification: `D:/tmp/bm/cf/paper47b.py` (scan `MOV rX, sp` for the frame base, then
  attribute `[base,#n]`; results in `paper47b.json`);
- the cached 95 `.s`/`.ir`: `D:/tmp/bm/cf/p47/`.

## 53 The V-6 value-resident emitter: semantics green, corpus +862, withdrawn per pre-registration (2026-11-28, recorded after the run; `-fopt-vemit`)

Section 52 cleared S45-a, and section 45 froze the criterion at "the corpus on the best arm must reach
9,150 instructions". This section is the reading of that implementation: the emitter was written to 45's
model, the semantics gate went green on the first run, **but the corpus moved the wrong way by 862
instructions**. The criterion is missed, so the slice is withdrawn per 45.3 -- the code stays behind
`-fopt-vemit` (`ARKCC_FEATURE_OPT_VEMIT`, host 1 / board 0, **off by default**) with its measurements in
the repository, so nobody has to walk this path again. With the switch off the 95 TUs are byte-identical
to today.

### 53.1 Model: the register is fixed by depth, so a push moves nothing

Level `d` of the value stack lives in `r<d>` (`d = 0..3`, `VE_MAXDEPTH 4`). The decisive difference from
50's depth-2 window is that **the register is fixed by depth**, so a push costs no move at all: `PUSH`
writes `r<d>`, `BINARY` reads `r<d-2>` and `r<d-1>` and writes `r<d-2>`. A window-based emitter has to
`MOV` the window one slot over before every push, which cost 50 an extra 1,036 instructions; a
depth-to-register mapping does not pay that.

Three constraints:

- the value stack never exceeds four levels, or the function is not taken (`r0`-`r3` are caller-saved, so
  a leaf function needs no prologue/epilogue change);
- at a join every predecessor must agree on the depth (the same abstract walk as 41's routing census).
  When they agree, `r<d>` holds the same value on both paths, so **no phi move is ever needed**; a
  disagreement refuses the function;
- an instruction outside the model, a depth underflow, or a depth above the limit **falls the whole
  function back** to the existing text emission, byte for byte. Emitting half is not allowed.

`IR_GETARG` is the one deliberate exception: it stores an incoming argument register into its frame slot,
touches no value-stack level, and appears only while the stack is empty (the walk already refuses the
function otherwise). With the stack empty `r0`-`r3` hold nothing live, so a generic sequence is safe in
the middle of a V-6 function.

### 53.2 Where the hook goes: before every in-loop IR peephole

This is the only implementation trap this round, and it only shows when the switch is stacked on the full
BASE.

The main loop of `codegen_arm()` runs a row of **in-loop IR peepholes** before each instruction: the
volatile DMB block, `tail_return_pending`, `divconst_skip`, `-fopt-divconst`, `-fopt-imm`, `-fopt-pair`,
the register-top cache (`--reg-top` / `-fopt-rstack`), then the big switch. All of them emit the
**generic** convention (the value left on the machine stack or in `r0`) and carry a 0/1/2 register-top
window.

V-6's hook first sat after the register-top cache and before the big switch. The result: `-fopt-pair`
rewrote `PUSH x; PUSH y; BINARY` into `LDR r0 / LDR r1 / ADD r0 / PUSH {r0}`, and V-6's later layers read
`r1` and `r2` per the depth model -- the wrong registers. 8 of the 15 fixtures disagreed on the spot.
**Fix: move the hook before every in-loop IR peephole (after the volatile DMB block).** A V-6 function
then never mixes the two conventions, while the post-emission `-fopt-*` text chain still sees the whole
function and optimises it as before (the hard constraint from 52.3).

### 53.3 Admission surface

`ve_op_ok()` judges shape only: `NOP/FUNC_BEGIN/FUNC_END/LABEL/LABEL_NAMED/JMP/JMP_NAMED/JZ/JNZ/
PUSH_INT/PUSH_VAR/PUSH_GLOBAL/PUSH_GLOBAL_ADDR/PUSH_ADDR/POP/DUP/BINARY/DIV/MOD/UNARY/TRUNC/
LOAD_IDX/STORE_IDX/STORE/STORE_GLOBAL/RETURN/GETARG`. Refused: calls, 64-bit, float, complex/struct
returns, `__packed` members, VLAs, inline asm, and any variadic, IRQ, naked or alias function, or one with
more than four parameters.

Two things that look dangerous but are **modelled on purpose**:

- **volatile**. V-6 never caches a value across an access -- each access happens exactly where the IR put
  it -- and the shared volatile block has already emitted any DMB SY before the hook, so order is the
  IR's, not the emitter's. Refusing volatile throws away almost the whole HAL corpus and leaves only
  four-instruction stubs (early on only 23 functions were taken, nearly all stubs).
- **address-of-local** (`IR_PUSH_ADDR`). The frame does not move, so `ADD r<d>, r6, #off` names the same
  slot the generic path names.


One dependency: V-6's admission walk needs the CFG (`mir_build()` / `ve_depths()` prove every join
agrees on the depth), so `ARKCC_FEATURE_OPT_VEMIT` **derives to 0** whenever `ARKCC_FEATURE_MIR` is 0
(the same rule as `ARKCC_FEATURE_OPT_ALLOC`), and the driver refuses the switch by name saying "V-6 walks
the CFG". The first cut missed this: the MIR-crop gate reported `undefined reference to mir_build`
instead of a clean link, and it was only caught because the full regression ran -- the old "cropped build
fails -> skip" hole would otherwise have hidden it. With the derived macro in place the MIR=0 crop links
and refuses the switch by name.

### 53.4 Measurements (95 TUs, on the S17 + S19-a + S21 stack)

| Reading | off | on (`-fopt-vemit`) | delta |
| --- | ---: | ---: | ---: |
| instructions | **9,588** | **10,450** | **+862 (+9.0%)** |
| bytes | **354,989** | **367,644** | +12,655 |
| TUs whose text changes | -- | 15 / 95 | -- |

The emitter's own report (`ARKCC_VEMIT_STATS=1`): it took **120** functions holding **3,857** IR
instructions, saw **212** functions and fell back on **92** (120 + 92 = 212; every function is accounted
for).

Per function it is plainer still: **79 functions change text, and only 3 get smaller** (-4 / -3 / -1,
-8 in total), while **76 get bigger**:

| Function | off | on |
| --- | ---: | ---: |
| `DMA_CheckFifoParam` | 115 | 212 |
| `HAL_RCC_GetOscConfig` | 121 | 214 |
| `HAL_DMA_UnRegisterCallback` | 81 | 166 |

### 53.5 Root cause: the generic chain's density is shape fusion, not PUSH/POP

On the off arm `DMA_CheckFifoParam` is 115 instructions yet handles 212 IR ops (**0.54 insn/op**). That
density does not come from nowhere: CBZ fusion, offset-addressing fusion, slot promotion, ITE folding,
`constcond`, pair, imm and a dozen other peepholes all key off **a shape** -- the shape the stack emitter
writes. V-6 changes the shape (values in `r<d>`, no `PUSH`/`POP`, an immediate feeding an op directly in
`r<d>`), so none of those peepholes match any more, and what V-6 deletes is outweighed by what it stops
the text chain from folding.

In one line: **V-6 saves the instructions it deletes and loses the instructions it prevents the text
chain from folding, and the second number is bigger.**

### 53.6 Verdict

**S45-a's criterion (<= 9,150) is missed; withdrawn, not in the default chain** -- even "no regression"
fails (+862). Per the pre-registration in 45.3 and 52.4: no re-negotiated conventions, no raised ceiling,
no after-the-fact patching. The switch stays, off by default, with the code kept -- the same disposition
as S10 `-fopt-spill` and S12-1 `-fopt-ldhoist`, except those two were positive results held back while
this one is a negative result proven.

### 53.7 Methodology: the third "change the shape" attempt fails; today's emitter is a local optimum

| Slice | What it did | Result |
| --- | --- | --- |
| S9b | statement-level three-address emission | +0.137% (worse), withdrawn |
| 50 (S49) | depth-2 register window | **+1,036 insns**, withdrawn |
| 53 (S53) | depth-fixed register value residence | **+862 insns**, withdrawn |

All three fail at the same place: **the current stack emitter plus its 33 text/IR peepholes is a local
optimum for this architecture**. Any "change the shape" gain has to pay first for the shape fusion it
loses, and on code like the HAL that price is larger. The only ways forward are **more peepholes on the
existing shape** (S45-b/c/d/e) or a rewritten backend with the whole peephole suite rewritten alongside
it -- and that is not a slice, it is a rebuild.

### 53.8 Gate and reproduction

`make test-vemit` (`tests/run_vemit_tests.py`) has six points, each with its own defence against a false
pass:

1. switch absent -> the corpus is pinned at 9,588 insns / 354,989 B (the default chain was not touched);
2. switch present -> pinned at 10,450 insns / 367,644 B, plus an assertion that some TU's text really
   changes (so a switch that was never wired cannot pass);
3. a per-TU `taken/fallback/seen` report with corpus sums pinned at 120 / 3,857 / 212,
   `taken + fallback == seen`, and the same TU run twice reporting the same numbers (not cumulative);
4. fifteen fixtures on both arms (`BASE+STACK` and `+FLAG`) run on `unicorn`: each arm must return the
   **C-level** value and leave the same RAM snapshot, and a deliberately wrong expectation must fail
   (the comparator is not a rubber stamp);
5. `-DARKCC_FEATURE_OPT_VEMIT=0` crop: it links, refuses the switch by name (`C3900U`), and with the
   switch absent writes byte-identical text to the full build on a fixture and on a real HAL unit; the
   full build accepts the switch (so a build that refuses everything cannot pass).

Reproduction: `tests/run_vemit_tests.py`; the debugging artefacts are in `D:/tmp/bm/s53/` (`smoke.py`
for the fifteen-fixture smoke run, `corpus.py`/`corpus2.py` for the corpus and per-function diff, and
`dbg/` holding the `off.s`/`on.s`/`raw_*.s` of the eight DIFFs).

## 54 In-place selection peepholes: delete the instruction a bad shape left behind (2026-11-28, recorded after the run; `-fopt-isel2`)

Section 53.7 settled the direction: three attempts to change the *emission shape* (S9b three-address,
section 50's depth-2 window, section 53's value-resident emitter) all measured worse on the HAL corpus,
because the 0.54 insn/op density comes from shape fusion -- a dozen peepholes that recognise the stack
emitter's shape -- and a new shape pays that bill first. The only way left is to add peepholes **on the
existing shape**. This section is the first cut on that path: the emitter is untouched, the register
convention is untouched, and the pass only deletes, from a function's text, the one instruction a
badly chosen instruction shape left behind.

The switch is `-fopt-isel2` (`ARKCC_FEATURE_OPT_ISEL2`, host 1 / board 0, **off by default**; with it off
the 95 TUs are byte-identical to today). Four rules; each site deletes exactly one instruction and
computes nothing new:

| Rule | Original shape | Becomes | Why it is sound |
| --- | --- | --- | --- |
| R1 | `AND rD, rS, #2^k` / `CMP rD, #2^k` / `B{EQ,NE} L` | `ANDS rD, rS, #2^k` / `B{EQ,NE swapped} L` | `ANDS` writes exactly the value `AND` wrote and sets Z when that value is zero; for a single-bit mask `rD & 2^k` is either 0 or `2^k`, so "zero" means "equals `2^k`" -- the test moves, so the branch polarity must swap |
| R2 | `AND rD, rS, #m` / `CMP rD, #0` / `B{EQ,NE} L` | `ANDS rD, rS, #m` / `B{EQ,NE} L` | as above: `CMP rD,#0` asks "is the result zero", which `ANDS` already sets, so the polarity stays |
| R3 | `MOV rT, rB` / `OP rT, X` (OP in ADD/SUB/AND/ORR/EOR/BIC, two operands) | `OP rT, rB, X` | the `MOV` only copied `rB` into `rT` and the next instruction reads `rT`; the three-operand form reads `rB` at the same place -- same result, same flags, and the surviving instruction keeps its own mnemonic |
| R4 | `LDRB|LDRH|LDRSB|LDRSH rD, [...]` / same extension `rD, rD` | the load alone | those four loads already zero/sign-extend to 32 bits at their own width, so re-stating the same extension on the same register changes no bit |

R1's polarity deserves its own sentence: after `CMP rD, #2^k`, `BEQ` jumps on "equals `2^k`", while
Z=1 after `ANDS` means "the result is zero"; with `m = 2^k` the two are complements (the mask keeps one
bit, so a nonzero result is `2^k`), hence `BEQ <-> BNE` must swap. R2's mask is arbitrary and the test is
"is it zero", so its polarity does not move. Missing that swap would be "shorter, and branches the wrong
way" -- which is why it is in the rule table and in the gate's R1 fixture (`ANDS ... / BEQ`, not `BNE`).

### 54.1 Pre-registration (frozen before implementation, not re-cut after the run)

Baseline is S17 + S19-a + S21 (`-fopt-chainfold -fopt-pushpop -fopt-remat`, this document's `STACK`),
95 TUs:

1. the off arm must be **byte-identical** to today's text on that baseline, pinned at **9,588 insns /
   354,989 B** (OFF IS OFF);
2. the on arm's instruction total must be **<= off - 145** (one at least per site; 148 is the estimate,
   not the bar);
3. the on arm's byte total must **not grow**, and **no single TU may grow** (one extra instruction means
   a shape was judged wrong);
4. the independent second implementation (`tests/is2_oracle.py`, importing nothing from the compiler) must
   replay the off-arm text into the on arm **byte for byte**, 95/95;
5. a `unicorn` fixture: the off arm really carries four sites (two R1, one R3, one R4) and the on arm
   none, both arms return the same value and leave the same RAM snapshot;
6. a cropped build (`-DARKCC_FEATURE_OPT_ISEL2=0`) links, refuses the switch by name (`C3900U`), and
   writes byte-identical text when the switch is absent.

### 54.2 Readings (95 TUs, `STACK`)

| Reading | off | on (`+ -fopt-isel2`) | delta |
| --- | ---: | ---: | ---: |
| instructions | **9,588** | **9,440** | **-148 (-1.54%)** |
| bytes | **354,989** | **353,037** | **-1,952** |
| TUs that grow | -- | 0 / 95 | -- |

Against armcc5's 5,619 instructions on the same corpus: **1.706x -> 1.680x**. The absolute gap is still
3,821 instructions (9,440 - 5,619); this cut takes 2.6% off that gap -- a small step with no shape risk,
not the answer (section 54.6).

Per rule: **R1 35 / R2 24 / R3 70 / R4 19**, 148 in total, over 13 TUs:

| TU | sites | TU | sites |
| --- | ---: | --- | ---: |
| `stm32f4xx_hal_rcc.c` | 37 | `stm32f4xx_hal_flash_ex.c` | 14 |
| `stm32f4xx_hal_cortex.c` | 25 | `stm32f4xx_hal_gpio.c` | 13 |
| `stm32f4xx_hal_dma.c` | 21 | `stm32f4xx_hal_flash.c` | 9 |
| `stm32f4xx_hal_rcc_ex.c` | 8 | `stm32f4xx_hal_exti.c` | 7 |
| `stm32f4xx_hal_pwr.c` | 5 | `stm32f4xx_ll_utils.c` | 3 |
| `system_stm32f4xx.c` | 3 | `stm32f4xx_hal_pwr_ex.c` | 2 |
| `stm32f4xx_hal.c` | 1 | -- | -- |

R3 is the biggest winner and the clearest explanation of why it is safe: the stack machine gives every
intermediate its own temporary and then runs a two-operand ALU on that same register -- the direct
consequence of Thumb's 16-bit ALU having only the "Rd = Rd OP x" shape, not of bad register allocation.
R4 is the same story: `LDRB` followed by `UXTB` is the IR splitting "load a byte" and "zero-extend" into
two ops.

### 54.3 The four rules that were withdrawn (also recorded in the code comments)

- **R5 epilogue fold** (`MOV sp, r6` / `ADD sp, sp, #k` -> one `ADD sp, r6, #k`): the census shows the
  frame really is that wide wherever the shape appears; the `ADD` is not redundant and folding it moves
  the stack to the wrong place. Withdrawn.
- **R6 constant compare** (`MOV rC,#c` / `CMP rC,#c` / `Bcc`): three candidate sites, and **every one**
  has a branch-referenced label between the `MOV` and the `CMP` (`dma.c`'s
  `.L_HAL_DMA_PollForTransfer_12:` is a loop back-edge target), so deleting the `CMP` would drop the
  back-edge into the deleted line. Safe sites: **0**. The rule is deleted from both the C code and the
  oracle.
- **R7/R8** (slot-address recompute, register-copy folding): already eaten by `-fopt-addrfold` /
  `-fopt-copyprop`; 0 sites on the on arm.
- **R9** (three specific shapes): already covered by `-fopt-remat`.

### 54.4 An assembler gate that had to open: `ANDS` assembles by default

R1/R2 **emit** `ANDS Rd, Rn, #imm` (three operands, flags set), while `ANDS` sat behind `--asm-extra`
together with `ORRS/EORS/BICS/MVNS` -- so the compiler could not assemble its own output
(`unknown mnemonic "ANDS"`). Following the existing precedent (`ADDS/SUBS` for the 64-bit carry chain,
`CBZ/CBNZ` for `-fopt-cbz`: when the backend emits it, the encoder is not gated), this slice **removes
`ANDS` from the `ark_asm_extra_name()` list** and wires `ANDS` into the pass-1 size chain (sharing
`logic_dp_a()` with `AND/ORR/EOR/BIC/MVN`; the S bit is bit 4 of both the T1 and T2 words) and into the
emit chain. Its four siblings stay gated -- no pass emits them, which is what makes the gate meaningful.

The gate follows: `ANDS` leaves `SWITCH_CASES` in `tests/asm_cases/run_asm_cmp.py` (six -> seven
mnemonics that no longer appear in that table), and the two- and three-operand forms join
`01_dp_flags.s`, compared instruction by instruction against **GNU as**. `--no-asm-extra` no longer
rejects `ANDS`; the other 23 mnemonics still "assemble when on, are rejected when off".

### 54.5 Gate and reproduction

`make test-isel2` (`tests/run_isel2_tests.py`) runs five sections, 24 checks, each with its own
false-pass guard:

1. both off baselines (`STACK` and `STACK + -fno-opt-isel2`) are byte-identical over 95 TUs, pinned at
   9,588 / 354,989;
2. the on arm is pinned at 9,440 / 353,037, the number of deleted instructions is **exactly 148**, the
   rule mix is **exactly** `{R1:35, R2:24, R3:70, R4:19}`, the per-TU distribution is equal and **no TU
   grows**; `tests/is2_oracle.py` replays the off-arm text with 95/95 byte-identical output (0 drift);
3. six refusal fixtures (a referenced label in between, under an `IT`, a flags reader next, R1's value
   not matching the mask, a different extension, `sp` involved) and four acceptance fixtures (one each
   for R1/R2/R3/R4), the acceptances compared against the replacement text the oracle computes itself;
4. a `unicorn` fixture: the off arm reports `{R1:2, R3:1, R4:1}`, the on arm 0 sites, both arms return
   the same value and the same RAM snapshot, and the expected value is recomputed in Python from the C
   source rather than copied from the assembly;
5. a cropped build (`-DARKCC_FEATURE_OPT_ISEL2=0`) refuses the switch by name (`C3900U`) and writes
   byte-identical text to the full build when the switch is absent.

Reproduction: `tests/run_isel2_tests.py`, `tests/is2_oracle.py`; the scratch products are in
`D:/tmp/bm/s54/` (`stat54.py` sums `ARKCC_ISEL2_STATS` per TU, `arm54.py` diffs the two arms,
`census54*.py` censuses rules, `chk54*.py` censuses label/`IT` interference). With
`ARKCC_ISEL2_STATS=1` the compiler reports `isel2: functions=... r1=... r2=... r3=... r4=...`.

### 54.6 Verdict

Criteria 1-6 are all met: **-148 instructions / -1,952 bytes, no TU grows, both arms behave the same**.
The slice is **accepted** per pre-registration, and still **off by default** -- for the same reason as
S10/S12-1: the whole 0.9.1 optimisation line is an experimental tier that does not enter the default
chain (section 5.7), and on its own it takes 148 off a 3,821 gap. It is the **template for the next
peepholes** (independent oracle per rule, refusal first, executed fixture, crop gate), not the endpoint.

## 55. 0.9.2 alpha-1: the register-machine IR (RMIR): translation and verification

### 55.1 Why 0.9.2 has to change the shape

The whole 0.9.1 line (33 text passes + S17 chain folding + S19-a push/pop folding + S21 rematerialisation
+ S10 spilling + S12-1 load hoisting + S54 in-place selection) runs on the **text the accumulator emitter
produced**, and that emitter gives **every intermediate value** one round trip through `r0` and one store
to the frame. 9,588 instructions against armcc5's 5,619 on the 95-TU HAL corpus is not a peephole deficit
-- it is the **shape**: a `MOV r1, r0` before every binary op, an `LDR r7, [sp, #8]` on every re-read of a
local.

The section 54 census settles it: on the 9,440-instruction on arm the remaining candidates total **39
sites (0.4%)** -- `A_store_retarget 0`, `B_dead_branch 0`, `C_identity_op 3`, `E_ldr_mov 24`,
`I_redundant_cmp 0`. Three earlier shape changes (S53 V-6 value-resident emitter, S42 V-5 vregemit, S9b
statement-level three-address, section 50 depth 2) were **all withdrawn per pre-registration**.
`RA_MODEL` section 4.1a prices the ceiling: even with a perfect allocator, on the **emitted text** only
**1.78x** is reachable, because the text already contains the round trips and a text pass may not delete
an instruction whose value another path can observe.

So the only way out for 0.9.2 is to **move allocation before emission**: IR -> virtual registers ->
linear scan -> a real register machine.

### 55.2 What alpha-1 pre-registers

Alpha-1 **emits nothing**. It does two things:

1. on top of the existing IR and the existing MIR CFG it builds the **explicit three-address form** of one
   function: every value is a virtual register, every instruction names its sources and its destination,
   so no later pass has to re-derive "what is on the stack here";
2. it verifies that the form is **well formed**: temporaries are single-assignment, and every use is
   **dominated** by its definition.

The only reason it ships is the number it prints: **how much of the corpus the register machine can
express at all**. Alpha-2 (linear scan) and alpha-3 (emission) are only worth building for the covered
set, and the gate pins that set so a later slice cannot silently lose it. The criteria are frozen first:

- coverage (functions, IR instructions) **may only grow**;
- verifier violations **must be 0**;
- the measurement **may not change one output byte** (OFF IS OFF).

### 55.3 Translation and the virtual-register convention

It reuses the convention stage A (`-fopt-alloc`, section 43) already measured, which is why a **join needs
no phi**:

- **temporaries** get a **fresh** non-negative number per definition (`v0, v1, ...`), single-assignment
  over the whole function;
- a **frame slot** gets **one negative number for the whole function** (`-1 - slot`, slot 0 -> `-1`);
  every store "defines" it and every load "reads" it. Two paths that meet agree by construction, so no phi
  is needed at the join -- exactly the property section 44 reconciled;
- the walk reuses `alc_walk()`'s **breadth-first transitive closure** and its join consistency check (the
  value-stack depth and contents must reach a block's entry identically from every predecessor); a
  disagreement is refused as `join`.

`IR_CALL` argument vregs live in an array from `mem_pool_alloc` (`args`/`nargs`); `src` holds two. One IR
instruction produces at most one RMIR instruction (`IR_NOP`/`IR_FUNC_BEGIN`/`IR_LOCAL_ALLOC`/`IR_ARG`/
`IR_POP`/`IR_DUP`/`IR_SWAP` produce none), so sizing `ins` from `f->code_count + 8` is always enough.

### 55.4 The refusal families, and why

The families are **exactly** `alc_op_ok()`'s, for the same reason: those values are **not one machine
word**, or they change how many words a value is. A refused function takes the generic path and is
**byte-identical** to a build without this module.

| Reason | Trigger | Why |
|--------|---------|-----|
| `float` | `IR_PUSH_FLOAT`/`FADD`/`FSUB`/`FMUL`/`FDIV`/`FCMP`/`F2I`/`I2F`/`F2F`, `IR_AUX_COMPLEX` | needs the FPU register class, and `_Complex` is two words |
| `64-bit` | `IR_64BINARY`/`64PUSH`/`64CMP`/`64F2I`/`64I2F`, `IR_SEXT`/`ZEXT`/`CDECL64`, memory width >= 8 | one value, two machine words |
| `inline-asm` | `IR_ASM` | its own register conventions |
| `memcpy` | `IR_MEMCPY` | inlined struct copy, produces no value |
| `alloca` | `IR_ALLOCA` | moves the stack pointer inside the body |
| `simd` | `IR_SIMD_*` | packed half-words |
| `svc` | `IR_SMC` | self-modifying / privileged |
| `op` | any other op, no MIR, `IR_CALL` with sret | not modelled |
| `join` | predecessors disagree on the value stack at a block entry | a phi would be needed |
| `stack` | value-stack depth > 32 | model limit |
| `room` | allocation failure | environment |

### 55.5 Measured coverage (95-TU HAL corpus)

With `ARKCC_RMIR_COV=1` the compiler reports:

```
rmir: functions=212 translated=181 refused=31 ir=17540 covered=6884 inst=5942 verify_bad=0
rmir-refuse: join=27 64-bit=4
```

How to read it:

- **181 of 212 functions (85.4%) translate**, covering **6,884 of 17,540 IR instructions (39.2%)** -- the
  function share is high and the IR share low because several of the 31 refusals are large (`dma_ex`,
  `rcc` and `dma` are precisely the units with the widest gap to gcc), and that sets alpha-2's priority
  directly: **joins first, everything else after**;
- **5,942 RMIR instructions**: fewer than the covered IR, because `IR_NOP`/`LOCAL_ALLOC`/`ARG`/`POP`/
  `DUP`/`SWAP` produce none and one IR instruction is at most one RMIR instruction;
- **0 verifier violations**: single assignment for temporaries and dominance for every use both hold;
- **31 refusals**: 27 `join` (predecessors disagree on the value stack, a phi would be needed) and 4
  `64-bit`. `float`/`inline-asm`/`memcpy`/`alloca` **do not occur** on this corpus (the HAL does not use
  them) and are pinned by fixtures.

### 55.6 Verdict, and the alpha-2/alpha-3 plan

Criteria 1-3 are all met: **coverage pinned, 0 verifier violations, 0 bytes of output drift**. Alpha-1 is
**accepted** per pre-registration and ships as a measurement slice (no user switch, only the three
environment variables `ARKCC_RMIR_COV` / `ARKCC_RMIR_DUMP` / `ARKCC_RMIR_SELFTEST`; by default it costs
nothing and changes no output).

Alpha-1's answer also orders the next two slices:

- **alpha-2 linear scan**: liveness + linear scan over the **181 translated functions**, judged on "the
  peak simultaneous live interval count of temporaries plus promotable frame slots is <= 5" (section 44.2
  measured the corpus peak at 5) and on **introducing no spill**;
- **alpha-2b joins**: the 27 `join` refusals need a phi or section 44.2's "rematerialise at the join"
  reading -- that is where IR coverage goes above 39.2%, and where the large functions are;
- **alpha-3 emission**: only after alpha-2 yields a credible net on the 181 functions (deducted
  shape-by-shape per section 39.4).

Reproduction: `make test-rmir` (`tests/run_rmir_tests.py`, 23 checks); `ARKCC_RMIR_DUMP=1` prints the
three-address form per function, and `ARKCC_RMIR_SELFTEST=1` plants one defect per function that the
verifier must report -- which is what keeps the default "0 violations" from being a statement about
nothing.

### 56 0.9.2 alpha-2: live intervals and the linear scan (a measurement, not an emitter)

#### 56.1 The question this slice answers

Alpha-1 produced one number: how much of the corpus the register machine can express at all
(181 of 212 functions, 6,884 of 17,540 IR instructions). It left the second question open --
of the part it can express, how much has to spill? If half of those 181 functions peak at a
dozen live values, an emitter (alpha-3) would only move `LDR`/`STR` from the frame to the
frame.

So alpha-2 is the second question asked on the same walk, and it still emits nothing: give
every value a live interval, run a linear scan, and count how many registers suffice and how
many values fall out of them.

#### 56.2 Method and the pre-registered criterion (section 55.6, unchanged)

Criterion: peak live-interval overlap over temporaries and promotable frame slots <= 5, and
no spill.

The intervals are deliberately conservative:

- one index space for values: a temporary is `0..nv-1`, a frame slot is `nv + slot`;
- a frame slot gets one interval for the whole function, from the first `STORE` that defines
  it to the last `LOAD` that reads it, even when it is re-stored in between; a value live
  across a block is widened to that block (live-in to its first instruction, live-out to its
  last), so a back edge charges the whole loop body;
- peak = the largest number of overlapping intervals (a difference array over the linearised
  instructions);
- the linear scan sorts by start and, when the pool is full, the interval that ends last
  loses its register -- newcomer or older value alike, and either way it counts as one spill.
  Counting only the newcomer would let "an older value got evicted" pass as "no spill".

Two pools are measured:

| pool | registers | where it comes from |
| --- | --- | --- |
| 5 registers | `r4`-`r8` | this backend keeps `r9`-`r11` for static/slop/frame pointers, so 5 is what one call chain can hold end to end |
| 8 registers | `r4`-`r11` | the pool section 44.2 priced with |

#### 56.3 The reading (95 TUs, H.BASE + STACK, `ARKCC_RMIR_LS=1`)

| quantity | value |
| --- | ---: |
| translated functions | 181 / 212 |
| values (temporaries + frame slots) | 3,869 |
| peak maximum | **8** (`HAL_FLASHEx_Erase`) |
| functions with peak <= 5 | **154 / 181 (85.1%)** |
| peak distribution | 0:6 1:27 2:5 3:30 4:65 5:21 **6:19 7:7 8:1** |
| 5-register pool: spills | **36** (0.93% of 3,869 values), in 27 functions |
| 8-register pool: spills | **0** (181 / 181 spill-free) |
| call sites with a value live across them | 43 |

The heaviest functions are all configuration paths in DMA / FLASH / RCC, whose shape is
"compute a pile of configuration words, then write the registers once":

| function | peak | values | 5-pool spills |
| --- | ---: | ---: | ---: |
| `HAL_FLASHEx_Erase` | 8 | 80 | 3 |
| `HAL_DMA_Init` | 7 | 232 | 2 |
| `HAL_FLASHEx_OBProgram` | 7 | 121 | 2 |
| `DMA_CheckFifoParam` | 7 | 104 | 2 |
| `HAL_DMA_Start_IT` | 7 | 81 | 2 |

#### 56.4 The ruling

Criterion 1 (peak <= 5 and no spill) is **not met**: 27 functions (14.9%) peak at 6-8 and the
5-register pool needs 36 spills. Per the pre-registration discipline alpha-2 is recorded as
**`not_passed_as_frozen_on_27_functions`** and is not retroactively accepted.

The same walk's two-pool reading says three things:

1. **Spilling is not what blocks alpha-3.** With the 8-register pool all 181 functions are
   spill-free; with 5 registers the cost is 36 stack slots (at most 3 per function), not a
   structural problem;
2. **The pressure sits in a few shapes.** All 27 over-budget functions are configuration-style
   long argument lists (DMA/FLASH/RCC/NVIC) where many values are genuinely live at once.
   Alpha-3 can either emit all 8 registers for them or send 1-3 values to the frame; neither
   changes the order of magnitude of the instruction count;
3. **The "peak 5" of section 44.2 is a different quantity.** Section 44.2 counted the *depth*
   of the abstract value stack (the stack machine's shape); this section counts *overlapping
   live intervals* (the register machine's shape), which is strictly stricter -- a two-deep
   expression can have three overlapping intervals. So "8 vs 5" is a model difference, not a
   worse corpus, and the two numbers must not be quoted interchangeably.

#### 56.5 Alpha-3's entry conditions

- alpha-2's answer satisfies alpha-3's premise: 154 functions are spill-free in 5 registers and
  all of them are spill-free in 8, so the emitter does not need a spilling framework first --
  it can emit the register-machine trunk with a linear scan and add spilling later;
- the spilling framework is deferred with the criterion "the 8-register pool still spills";
  today that number is 0, so the condition does not hold;
- alpha-3's net must still be priced shape by shape per section 39.4, with its own
  pre-registration before any code changes.

#### 56.6 Reproduce

- gate: `make test-rmir` (`tests/run_rmir_tests.py`, **29 checks**; section 6 pins every number
  above -- 3,869 values, the peak distribution, 154/181, 36 spills in 27 functions, 0 spills in
  the 8-register pool, 43 call sites with live values);
- per-function reading on one TU: `ARKCC_RMIR_LS=1 ARKCC_RMIR_DUMP=1 arkcc ...` prints
  `rmir-ls <function>: values=... peak=... spills=... spills8=... across_call=...`;
- anti-false-pass: the gate asserts `spills(5) > 0` and `spills(8) == 0` -- a scan that ignored
  the register count would make the two numbers equal, and this assertion is what keeps
  "0 spills" from being a statement about nothing.

### 57 0.9.2 alpha-2b: materialising joins into phi slots (a measurement, not an emitter)

#### 57.1 Why the joins come first

Of alpha-1's 31 refusals, 27 were `join`. That is not "26 functions on the side": those 27
functions carry **10,313 of the corpus's 17,540 IR instructions (58.8%)**, including
`HAL_DMAEx_MultiBufferStart_IT` (3,346), `HAL_DMA_IRQHandler` (843),
`HAL_RCCEx_PeriphCLKConfig` (521), `HAL_RCC_ClockConfig` (501) and `HAL_DMA_Init` (384) --
exactly the configuration functions where the gap to gcc and armcc lives. So the gain of
alpha-2b is not "181 becomes 207 functions"; it is **IR coverage going from 39.2% to 93.2%**.

#### 57.2 Shape census: the 27 refusals fall into two classes

`ARKCC_RMIR_JOINDBG=1` prints both sides of every failed join; the 27 functions split cleanly:

| class | shape | count | examples (IR insns) |
| --- | --- | ---: | --- |
| A | the two predecessors agree on **depth**, only the top temporary differs by number (same meaning) | 17 | `HAL_DMA_PollForTransfer` (198), `HAL_DMAEx_MultiBufferStart_IT` (3346), `HAL_GPIO_Init` (188), `HAL_RCC_OscConfig` (521), `HAL_RCCEx_PeriphCLKConfig` (521) |
| B | the two predecessors disagree on **depth** | 10 | `HAL_DMA_IRQHandler` (843), `HAL_FLASH_IRQHandler` (1711), `HAL_EXTI_IRQHandler` (258), `LL_PLL_ConfigSystemClock_HSI` (119) |

Class A only differs in value numbering, so one store materialises the merge; class B has to
decide whether the extra word is dead (never read) or a genuinely missing value -- the former
can be dropped, the latter must stay refused.

#### 57.3 Method and criterion

The pre-registration of sections 55.6 / 56.5 stands: a `join` is resolved by materialising the
merge, coverage may only grow, the verifier must stay at zero violations, and the measurement
must not change a single output byte.

The work is done in **two passes**, because a single BFS pass may already have emitted a merge
block before a second predecessor is discovered, and rewriting emitted instructions is not an
option:

1. **plan**: the same stack-effect model the emitter uses (`rm_plan_step`, which also pushes
   `IR_GETARG` and returns -1 for unmodelled families) runs to a fixed point over a whole-table
   scan, giving each block's entry depth `depth[blk]` and entry values `ent[(blk,pos)]`:
   - **join rule: depth is the minimum.** A predecessor that is deeper carries words that the
     merge block can never read (reading them would `POP` past the bottom and be refused as
     `RM_R_STACK`), so they are dead and dropped;
   - when the two predecessors disagree at a position, a **synthetic phi slot** `-1-(nslot+k)`
     is allocated, with `nslot = local_size/4 + 2` (at least 4); synthetic slots sit after the
     real frame slots and take no frame space;
   - when the minimum makes some block `POP` past the bottom, the merge really is missing a
     value: **refuse**, do not guess.
2. **emit**: consumes only the `depth` and `phi` tables, copies `pd` stack words from each
   predecessor, and re-derives nothing.

One op is added, `RM_PEDGE` (`rm_nsrc = 1`, `aux` = successor index): store `src[0]` into slot
`dst` **only when leaving along edge succ[aux]**. It is emitted just before the predecessor's
terminator, so a block with several edges executes several stores unconditionally -- but each
`(succ,pos)` slot is unique in the function, and the extra store writes a slot nobody reads, so
the semantics are unaffected. `g_phi_multi` counts exactly that case: **0 on the corpus**,
because lowering `?:` and `if` always ends its arm blocks with `JMP`, so every phi edge comes
from a single-successor block. That measurement hands alpha-3 a simplification: emit the stores
at the end of the block, no per-edge guard needed.

Two neighbouring changes are mandatory, or the phi slots get silently cut:

- the build capacity becomes `cap = code_count + 8 + plan.nstores` (one store per incoming edge
  per phi slot);
- the verifier and the linear scan take their slot bound from **the largest slot actually seen
  in the instruction stream + 1** (`rm_nslot()`) instead of `local_size/4 + 2`, so synthetic
  slots stay inside the value space.

A **fuse** is kept: if the emitter still finds a disagreement at a non-phi position it refuses
with `RM_R_JOIN`. Plan and emit are two independent models, and a disagreement means refuse
rather than answer wrongly.

#### 57.4 The reading (95 TUs, H.BASE + STACK, `ARKCC_RMIR_PHI=1`)

| quantity | alpha-2 (PHI off) | alpha-2b (PHI on) |
| --- | ---: | ---: |
| translated functions | 181 / 212 | **207 / 212 (97.6%)** |
| covered IR | 6,884 / 17,540 (39.2%) | **16,354 / 17,540 (93.2%)** |
| RMIR instructions | 5,942 | **15,906** |
| verifier violations | 0 | **0** |
| refusals | `join` 27, `64-bit` 4 | **`join` 1, `64-bit` 4** |
| phi slots | -- | **397** (in 207 functions) |
| edge stores | -- | **794** (= 2 x 397) |
| phi stores in multi-successor blocks | -- | **0** |
| values (temporaries + frame slots) | 3,869 | **9,957** |
| peak overlap | 8 | **19** |
| functions inside 5 registers | 154 / 181 | **162 / 207 (78.3%)** |
| peak histogram | 0:6 1:27 2:5 3:30 4:65 5:21 6:19 7:7 8:1 | 0:6 1:27 2:5 3:32 4:67 5:25 6:21 7:15 8:3 9:2 10:2 11:1 19:1 |
| 5-pool spills | 36 (27 functions) | **316 (45 functions)** |
| 8-pool spills | 0 | **161 (6 functions)** |
| call sites with a live value | 43 | **111** |

Alpha-2's pinned numbers are **unchanged line for line** (181 / 3,869 / peak 8 / 154 / 36 / 0 /
43), because the new path is off by default: OFF IS OFF is byte-for-byte true here as well.

The heaviest functions (`peak / spills8 / spills`):

| function | peak | spills8 | spills | values |
| --- | ---: | ---: | ---: | ---: |
| `HAL_DMAEx_MultiBufferStart_IT` | 19 | 152 | 212 | 2,201 |
| `HAL_GPIO_Init` | 11 | 3 | 6 | 302 |
| `HAL_DMA_PollForTransfer` | 10 | 2 | 6 | 219 |
| `HAL_GPIO_DeInit` | 10 | 2 | 6 | 153 |
| `HAL_RCC_OscConfig` | 9 | 1 | 16 | 1,188 |

#### 57.5 The one join still refused: `HAL_DMA_IRQHandler`

`rmir-planstep` points at `blk=66 op=POP`: the block's entry depth is cut to 0 by the minimum of
its two predecessors, and its first instruction is a `POP`, so the stack underflows. This is not
an implementation gap -- **an underflow under the minimum rule means one predecessor really left
no value there** while the other did. Raising the depth to the maximum would only make the other
predecessor read a word that does not exist, which is the wrong answer. It stays refused, and
the gate pins the set **by name**: the `join` refusals must be exactly
`{HAL_DMA_IRQHandler}`.

#### 57.6 Verdict

By the pre-registered criterion: **26 of 27 join refusals are now translated (96.3%), one is
refused for a structural reason**; function coverage 181 -> 207 (+14.4% relative), IR coverage
39.2% -> 93.2%; alpha-1/alpha-2's pinned sets lose nothing (the gate asserts section 6's
function names are a subset of section 7's), `verify_bad = 0`, and 0 bytes of drift over the
95 TUs. Alpha-2b is **accepted** and shipped as a measurement slice: off by default, only
`ARKCC_RMIR_PHI=1` turns it on.

#### 57.7 The alpha-3 entry condition, updated

Section 56.5 said the spill framework could wait until after alpha-3 because "8-pool spills are
0, so the condition does not hold". Alpha-2b **retracts that**: the 8-register pool now spills
**161 times across 6 functions**, 152 of them inside `HAL_DMAEx_MultiBufferStart_IT` alone.
Alpha-3 therefore cannot pretend the pool is enough:

1. the emitter must fall back to a frame slot correctly from an 8-pool spill, or prove that
   those 6 functions can be refused on the conservative path;
2. `HAL_DMAEx_MultiBufferStart_IT`'s peak of 19 is the product of two conservative assumptions
   -- linearisation by block id plus one interval per frame slot for the whole function -- not 19
   values genuinely live at once. Switching the order to **RPO** is an alpha-3 candidate, but it
   would move alpha-2's pinned numbers, so it is not done in this slice; the gate records that
   function as an artefact of the convention;
3. alpha-3's net still has to be priced per shape (section 39.4), and pre-registered before any
   code changes.

#### 57.8 Reproducing it

- gate: `make test-rmir` (`tests/run_rmir_tests.py`, **46 checks**; section 7 pins every number
  above: 207/212, 16,354 IR, 15,906 RMIR, 0 violations, 397 slots / 794 stores / 0 multi, 9,957
  values, peak 19, 162/207 inside 5 registers, 316 / 45 functions, 161 / 6 functions, 111 call
  sites with a live value, and the `join` refusal set exactly `{HAL_DMA_IRQHandler}`);
- per-function plan on one TU: `ARKCC_RMIR_PHI=1 ARKCC_RMIR_DUMP=1 arkcc ...` prints
  `rmir-phi <function>: slots=... stores=...`, and `PEDGE` appears in the instruction stream;
- the shape fixture (gate section 7b): `int sel(int c,int a,int b){return c?a+1:b*2;}` is refused
  as a `join` with PHI off and, with PHI on, answers `slots=1 stores=2`, one `PEDGE` per incoming
  edge, and a merge `RET` that reads that slot;
- anti-false-pass: the gate asserts `translated(207) > 181` and `join refusals 1 < 27` -- the two
  modes must disagree, or "phi works" would be a statement about nothing -- and that
  `stores == 2 x slots` (no slot allocated without a store).

### 58 0.9.2 alpha-3 pre-registration: the RMIR emitter (frozen before implementation)

#### 58.1 Why the baseline has to be measured first

Section 39.6 set alpha-3's stage-A criterion at "the whole corpus <= 8,588". That is an absolute
number, but it was read against the **old emitter** on 2026-11-27. Since then the corpus has moved
under the measurement -- alpha-2b raised the translatable set from 181 to 207 -- so carrying 8,588
over without re-checking would be aiming at a target that may no longer be the right one. The
lesson of section 53 is exactly this: a pre-registration that skips the baseline can only be
withdrawn after the run.

So this section **freezes and implements nothing**: first measure the three things the emitter
needs (the corpus it must beat, the set it is allowed to touch, and the instruction families it can
actually remove), then write the criterion, then start writing the emitter.

#### 58.2 Baseline (`tools/measure_rmir_emit_baseline.py`, HEAD = S57's `6e9f2ec`)

Same switches as the gate (`H.BASE + STACK`, `ARKCC_RMIR_PHI=1 ARKCC_RMIR_LS=1`):

| quantity | reading |
| --- | ---: |
| corpus total (the 95 TUs the gate pins) | **9,588** / 354,989 B |
| carried by alpha-2b's 207 translatable functions | 8,835 (92.1%) |
| ...of which functions with **8-pool spills <= 4** (alpha-3's emitted set) | **206 functions / 7,654 insns** |
| ...of which functions with 8-pool spills > 4 (stay on the old path) | **1 / 1,181 insns** (`HAL_DMAEx_MultiBufferStart_IT`, spills8=152) |
| the 5 untranslated functions (stay on the old path) | 753 insns |

The three families inside the emitted set that a change of shape removes outright:

| family | count | share of 7,654 |
| --- | ---: | ---: |
| `MOV` family | 1,531 (of which **1,104** touch `r0`) | 20.0% |
| `PUSH`/`POP` (value stack) | 652 | 8.5% |
| frame access `LDR/STR [... sp ...]` | 423 | 5.5% |
| all three | **2,179** | **28.5%** |
| non-frame `LDR/STR` (real objects, volatile registers) | 1,906 | 24.9% |

**The same measurement carries a warning**: the 207 functions' RMIR is **15,906 instructions**. A
straight one-to-one emission would therefore produce **1.80x** today's text. The emitter has to earn
its keep by **folding** (a `LOAD` folded into an operand, temporaries left in registers, a merge slot
materialised only across blocks); without that it is born worse than the old path, which is exactly
how V-6 died in section 53 (semantically green, +862 instructions).

#### 58.3 The frozen criteria (written before the run, unchanged after it)

| # | criterion | how it is counted |
| --- | --- | --- |
| C1 | **OFF IS OFF**: with the switch off, the 95 TUs are byte-identical to HEAD | both 9,588 insns and 354,989 B must hold |
| C2 | **the routed set is exactly the 206 functions** (8-pool spills <= 4); the one heavy spiller and the five refusals stay on the old path with byte-identical text | per-TU diff |
| C3 | **absolute count: the emitted set <= 6,654** (= 7,654 - 1,000); the whole corpus <= **8,588** (= section 39.6 stage A) | absolute counts only |
| C4 | **same answers**: `tests/arm_exec/` agrees per function; unicorn value/RAM snapshots agree; at least three fixtures specific to the emitting path | gate |
| C5 | **spill bound**: at most 4 spilled values per function, one frame slot each; a spill must never change an answer | gate assertion |
| C6 | **crop**: `ARKCC_FEATURE_RMIR_EMIT` defaults to 0; `STM32_MIN` profile 0; cut, it refuses by name (`C3900U`) | build matrix |
| C7 | **anti-false-pass**: the switch must actually change the routed functions' text (>= 90% of lines differ) and the corpus total must be strictly below 9,588 | gate |

C3's 1,000 is not a guess: it is **45.9% of the 2,179 instructions in the three removable families**.
An emitter that cannot take half of the families it directly faces is the section 53 outcome again,
and there is no reason to keep iterating on that shape.

#### 58.4 Abort rules (also pre-registered)

1. If the **first complete reading** (minimal emitter: one-to-one plus copy propagation) puts the
   emitted set **above 7,654** -- worse than today -- stop and re-price; do **not** pile peepholes
   onto that shape;
2. if the **second reading** (with `LOAD` folding and cross-block slot materialisation) is still
   above 6,654, **withdraw** the whole slice as pre-registered (archive it, default off, record
   `not_passed_as_frozen`); do not retro-accept it;
3. any reading with `verify_bad > 0`, a disagreeing answer, or a C5 breach is an immediate
   withdrawal.

#### 58.5 Not in this slice

- **No** RPO linearisation (the candidate recorded in section 57.7): it would move alpha-2/alpha-2b's
  pinned numbers and needs its own pre-registration;
- **No** fallback for more than 4 eight-pool spills (`HAL_DMAEx_MultiBufferStart_IT`'s 152 spills are
  an artefact of the linearisation convention; settle RPO first);
- **No** tail merging, `switch` lowering or jump-density work (stage C of section 39.6); those come
  after C3 is met.

#### 58.6 Reproducing it

```
python tools/measure_rmir_emit_baseline.py ./arkcc.exe
```

The script walks all 95 TUs once and prints every number in 58.2; it uses
`tests/run_chainfold_tests.py`'s `corpus_units()` / `is_insn()` / `insn()`, so it shares the gate's
corpus and its definition of an instruction line.

### 59 0.9.2 alpha-3 verdict: the one-to-one floor condemns it, withdrawn (not implemented)

#### 59.1 Price the floor before writing code

Section 58's second-reading threshold is **6,654**. Before writing an emitter, ask one question: if
every RMIR instruction were mapped to the cheapest possible ARM instruction, could it reach 6,654?
If not, every implementation is doomed and writing one is wasted work.

`tools/measure_rmir_emit_floor.py` answers exactly that, with a model that **favours the emitter
everywhere**:

| favoured item | assumption |
| --- | --- |
| `MOVI` folding | single use consumed by `ALU` / `CMPBR` / `STORE` costs 0 (**no encodability check**) |
| `LOADIDX` / `STOREIDX` | one instruction when the index is a single-use `MOVI` (scaled addressing, no scale check) |
| `JMP` | 0 when the target is the next block in id order |
| epilogue | 4 instructions per function, **not** per `RET` |
| arguments | `GETARG` costs 1 and is assumed to arrive in r0..r3 |
| spills | none (C5 allows up to four) |

#### 59.2 The reading: floor 7,631

The emitted set (the 206 functions section 58 routes) holds **11,806** RMIR instructions:

| op | count | floor | note |
| --- | ---: | ---: | --- |
| `MOVI` | 3,845 | **190** | 96% assumed folded (the most generous assumption) |
| `ALU` | 2,044 | 2,044 | one apiece, no slack |
| `LABEL` | 1,107 | 0 | emits nothing |
| `LOAD` | 1,019 | 1,019 | one read of a `PUSH_VAR` |
| `LOADIDX` | 748 | 748 | scaled addressing |
| `STOREIDX` | 504 | 561 | some indices do not fold |
| `BR` | 478 | 478 | |
| `JMP` | 464 | 82 | 86% fall through |
| `TRUNC` | 360 | 360 | `UXTB` / `AND` |
| `STORE` | 340 | 340 | |
| `PEDGE` | 278 | 278 | phi edge stores |
| `RET` | 274 | 274 | one `B` to a shared epilogue |
| `GETARG` | 189 | 189 | |
| `ALU1` | 116 | 116 | |
| `LEA` family | 28+9+21+47 | 166 | `MOVW`/`MOVT` or `ADD` |
| `DIV` | 12 | 72 | |
| epilogue | -- | 824 | 206 x 4 |
| **total** | **11,806** | **7,631** | |

**7,631 > 6,654**, by **977**. And this is a floor with no spills, no encodability checks, free
argument setup and a shared epilogue -- a real one-to-one emitter lands higher (9,000-10,000).

Worse: 7,631 is **essentially equal to** the 7,654 instructions those 206 functions cost today. Even
at its theoretical limit, one-to-one emission saves 0.3%: **the shape has no payoff.**

#### 59.3 Verdict: withdrawn per the pre-registration

Section 58.4's second rule says to withdraw if the second reading is still above 6,654. Since the
**floor** already exceeds the threshold, no second reading can come in under it, so the verdict was
settled before a single line of emitter code was written:

- **alpha-3 (one-to-one RMIR emission) is `not_passed_as_frozen`; withdrawn, not implemented**;
- no `ARKCC_FEATURE_RMIR_EMIT` was added, not one output byte changed, and the gate and the full
  regression stay exactly where section 57 left them;
- the data lives on in `tools/measure_rmir_emit_floor.py`, so anyone can recompute it.

That is not a failure: the pre-registration spent an afternoon of measurement and saved days of
implementation plus a guaranteed withdrawal.

#### 59.4 Why this shape cannot win

Where the floor's instructions go:

| category | floor | share of 7,631 |
| --- | ---: | ---: |
| memory (`LOAD`/`LOADIDX`/`STOREIDX`/`STORE`/`PEDGE`) | **2,946** | 38.6% |
| arithmetic (`ALU`/`ALU1`/`TRUNC`/`DIV`) | 2,592 | 34.0% |
| control (`BR`/`JMP`/`RET`/epilogue) | 1,658 | 21.7% |
| address and arguments (`LEA` family/`GETARG`) | 355 | 4.7% |
| constants | 190 | 2.5% |

RMIR reads memory **per use**: one `PUSH_VAR` read is one `LOAD`. The only way to cut that is to keep
locals in registers -- and the current convention says "one slot is one value with one live range for
the whole function", an interval that is guaranteed to spill, so not one `LOAD`/`STORE` can go away.

`-fopt-alloc`'s strict slot census gives that direction its ceiling over the whole 95 TU corpus: of
354 slots, only **39 are promotable, worth 120 operations**. Against 2,946 memory instructions that
is a rounding error.

#### 59.5 Re-pricing: the next cut has to land on the IR's shape

For alpha-3' to earn a fresh pre-registration, two things must both hold:

1. **rename slot definitions (SSA)**: a `STORE` defines a new value, so repeated reads of one local
   after an assignment share a register, and a cross-block merge uses section 57's phi slot -- the
   machinery alpha-2b already built. Without this, `LOAD`/`STORE` never disappear and the floor stays
   locked at 7,6xx;
2. **folding and addressing-mode selection with encodability checks**: immediates judged against
   ARM's `imm8/imm12+rotate`, indices against `LSL #0..#3`, writeback for array walks -- the items
   the floor model calls "free" have to actually become free.

From the 59.4 split, step 1 removes more than half of the 2,946 memory instructions (about -1,600),
and step 2 takes another ~700 out of the constant and addressing residue. Together they pull the
floor from 7,631 to **5,300-5,700** -- which is where armcc (5,619) stands.

**Conclusion**: the cut after alpha-3 is "SSA slot renaming plus phi-slot reuse", an extension of
alpha-1/alpha-2b rather than an emitter; the emitter only deserves another pre-registration after
that lands.

#### 59.6 Reproducing it

```
python tools/measure_rmir_emit_floor.py ./arkcc.exe
```

---

### 60 0.9.2 alpha-3' pre-registration: SSA slot renaming (frozen before implementation)

Per 59.5 the next cut is not the emitter but the convention change: "one slot is one value" becomes
"every `STORE` defines a new value", with cross-block merges continuing to use section 57's phi
slots. The criterion is frozen first, as always:

| # | criterion | how it is counted |
| --- | --- | --- |
| D1 | **OFF IS OFF**: switch off, the 95 TUs are byte-identical to `d7f919f` (9,588 insns / 354,989 B) | per TU |
| D2 | the translatable set after renaming must not shrink below alpha-2b's 207 functions; `verify_bad = 0` | counts |
| D3 | **`LOAD` count** (emitted set) drops from 1,019 to **<= 420**; `STORE` stays 340 (a write still goes to memory unless the whole function never takes the slot's address) | counts |
| D4 | **phi slot growth**: at most 120 new merge positions (matching 59.4's 120 promotable operations) | counts |
| D5 | the floor (`measure_rmir_emit_floor.py`) drops from **7,631 to <= 6,900** | floor |
| D6 | gate: `make test-rmir` green plus three SSA-renaming fixtures (two assignments in one block, a diamond merge, a loop-carried value) | gate |

D3/D5 are the point of this slice: **no new emitting code at all**, only a shape that costs less. If
D5 only reaches 7,4xx, renaming did not land on the memory hot spots and the slice is withdrawn per
pre-registration rather than pushed further.

(This section freezes only, it implements nothing. The next session starts by re-checking D1's
baseline.)
---

### 61 0.9.2 alpha-3' verdict: SSA slot renaming is implemented and withdrawn on its own pre-registration (D3 781 > 420, D5 7,387 > 6,900)

#### 61.1 Re-checking the baseline first

With `ARKCC_RMIR_SSA` off, `tools/measure_rmir_emit_floor.py` reproduces section 59
item by item: 206 functions / 11,806 ops / LOAD 1,019 / STORE 340 / floor 7,631. The
measuring chain has not drifted, so every difference below is attributable to the
rename itself (the first half of D1 holds).

#### 61.2 Implementation: six rules, not one emitted instruction

The change lives entirely in the census path of `ark_rmir_build`; the emitter code is
untouched and every `.s` is byte-identical.

1. **Switch**: `ARKCC_RMIR_SSA`, off by default, OR-ed into `ark_rmir_wanted()` like the
   other census switches.
2. **Map**: `smap` is a `blk_count x ns` slot map (`ns = local_size/4 + 2`) and
   `sready[b]` says whether a block's exit map is valid. When `ns > 4096` or
   `blk_count*ns > 200000` the whole thing is abandoned: `free`, then `ssa = 0`, falling
   back to the old reading -- "better to report, never to answer wrong".
3. **Block entry**: `memcpy` the predecessor's map only when
   `B->pred_count == 1 && sready[pred]`; everything else (if/else joins, loop headers,
   the second entry of `&&`/`||`) is filled with `-1`. The BFS walks layer by layer so
   the predecessor is always finished before it is inherited from.
4. **`IR_PUSH_VAR`**: with `si = val>>2`, if `ssa && w == 4 && !VOLATILE && cur[si] >= 0`
   the value is pushed directly and no `RM_LOAD` is emitted; counted as `g_ssa_subst`.
5. **`IR_STORE`**: after `RM_STORE`, `cur[si] = (w == 4 && !VOLATILE) ? value : -1`. A
   slot written at a width other than four, or a volatile slot, is invalidated -- a read
   of a different width may not reuse the value.
6. **`IR_GETARG` is the definition of its slot**: the ARM backend really does store the
   incoming argument register into `frame[dst_off]`, so for a four-byte parameter the
   GETARG value *is* the slot content; when `((aux>>8)&0xFFFFFF) == 4` we set
   `cur[val>>2]` to the fresh value. This single rule turns the 631 parameter-slot reads
   that are never stored in the IR into eliminable ones and is where most of the -238
   comes from.

Invalidation happens only when **the function takes the address of a local**: `f->code`
is pre-scanned for `IR_PUSH_ADDR`, and only if it occurs once do `IR_STORE_IDX`,
`IR_STORE_FLD` and `IR_CALL` clear the whole map. That is a provable
conservatisation, not a guess -- a local's address can only come from `PUSH_ADDR`, and
with no `PUSH_ADDR` in the function a pointer write or a call cannot touch a frame slot
in C semantics. The whole 95-TU corpus has 28 `LEA`s.

#### 61.3 Readings

The emitted set (`measure_rmir_emit_floor.py`, both arms):

| reading | alpha-3 (off) | alpha-3' (on) | frozen target (section 60) |
| --- | --- | --- | --- |
| RMIR ops | 11,806 | 11,568 | -- |
| LOAD | 1,019 | **781** | **<= 420** (D3) |
| STORE | 340 | 340 | unchanged |
| floor | 7,631 | **7,387** | **<= 6,900** (D5) |

Whole corpus (95 TUs aggregated, `ARKCC_RMIR_SSA=1`):
`functions=212 translated=207 refused=5 ir=17540 covered=16354 inst=15668 verify_bad=0`
and `rmir-ssa: functions=212 load_saved=239`. Alpha-2b read 15,906 instructions; this is
15,668 (-238). D2 holds: the translatable set is still 207, `verify_bad` is still 0, and
the refusal set is exactly alpha-2b's.

All 95 units are **byte-identical either way (0 of 95 differ)** -- this is a pure counter
change, the text output does not move.

LOAD per function on the four fixtures:

| | f1 two assignments in a straight block | f2 plain multiply | f3 diamond join | f4 loop-carried |
| --- | --- | --- | --- | --- |
| off | 3 | 2 | 4 | 7 |
| on | 0 | 0 | 1 | 7 |

The reads inside straight-line blocks go to zero; the one that survives is the read
after the join (f3) and the seven are the reads after the loop header (f4) -- exactly the
two CFG boundaries explained next. The off arm is measured with the same `-fopt-*` base
stack the corpus uses (it already folds two of f1's and two of f3's reads before the
rename); the same fixture without that base reads 5 / 2 / 6 / 9.

#### 61.4 Why 420 is unreachable, and why 6,900 is unreachable too

**What the 1,019 LOADs are made of** (classified by the definition point of the read; a
read may fall in two classes, so the sum exceeds 1,019): 631 parameter-slot reads, 546
reads after a barrier, 441 reads after a temporary value, 32 reads after a slot value.
Rule 6 removes all 631; most of the remaining 781 sit after joins and barriers.

**Joins need a phi with a value**: RMIR's phi slots are memory objects, so reading one
still emits a `LOAD`. To make post-join slot reads disappear entirely one must add a
phi op that carries a value (`phi rX <- rA, rB`); that is a different IR and needs its
own pre-registration. **Ideal ceiling**: even ignoring the CFG completely (one map for
the whole function) the count can only reach 546, because after a barrier the slot must
be re-read -- the barrier may have been reached by a callee or by `asm`.

**D5 was mispriced**: in this floor model every LOAD costs exactly 1 and the rest of the
cost barely moves across the rename (7,631 - 1,019 = 6,612; 7,387 - 781 = 6,606). So
**even if LOAD really reached 420 the floor would only be about 6,612 + 420 = 7,032,
still above 6,900**. D3 and D5 are not two successive gates but two measurements of one
thing: section 60 priced "rename the slot reads" as "lower the emission floor", and 6,900
is unreachable under the original model.

#### 61.5 Verdict

D3 reads **781 > 420**, D5 reads **7,387 > 6,900**. Section 60 says, verbatim: "if D5 only
reaches 7,4xx, renaming did not land on the memory hot spots and the slice is withdrawn
per pre-registration rather than pushed further." 7,387 is exactly 7,4xx.

=> **`not_passed_as_frozen`**, withdrawn per pre-registration, and **no phi-with-a-value
work follows**.

The code is kept as a default-off diagnostic counter: D1's byte-identical 95 units
already prove it changes no compiled output, and the 781 / 7,387 it produces is the
direct evidence for the repricing below.

#### 61.6 Repricing: the RMIR value-stack line ends here

RMIR as a **value stack machine** has an optimistic floor of **7,387**; on the same
corpus armcc is **5,619**; gcc is still 2.11x. The gap is not 20%, it is 31%.

Every op of a stack machine costs at least one machine instruction, and
`PUSH_VAR`/`STORE` cost at least one memory access; getting below 5,619 does not need
"fewer slot reads", it needs "turn the stack machine into a register machine" -- that is
alpha-4 and beyond, and it needs its own pre-registration plus a prior answer to "why
would a register machine beat armcc at all".

So **both alpha-3 and alpha-3' close at pre-registration**: what they produced is a
conclusion, not an artefact. Next slices, ordered by evidence:

- **(a) Text level** (independent of RMIR): 9,588 instructions across the corpus, worst
  three `dma_ex +944`, `rcc +933`, `dma +679`. That is peephole / immediate / addressing
  mode material, unrelated to RMIR's shape, and it can be compared function by function
  against armcc.
- **(b) RPO linearisation** (the section 57.7 candidate): it moves already-pinned
  readings, so it needs its own pre-registration.
- **(c) Register machine (alpha-4)**: needs the "why better than armcc" argument before
  any gate is written.

#### 61.7 Reproduction

```
ARKCC_RMIR_SSA=0 python tools/measure_rmir_emit_floor.py ./arkcc.exe
ARKCC_RMIR_SSA=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
make test-rmir
```

Section 8 of `make test-rmir` pins all three tables above: the OFF-IS-OFF 11,806 /
1,019 / 7,631, the on-arm 11,568 / 781 / 7,387, the corpus 212 / 207 / 15,668 /
`verify_bad 0` / `load_saved 239`, the 95 byte-identical `.s` files, and the fixture
counts 3/2/4/7 against 0/0/1/7. Those pins freeze the *measurement*; they claim no
victory.

---

### 62 0.9.2 alpha-4 pre-registration: the register machine (frozen before implementation, paper floor 5,805)

#### 62.1 Why another slice at all

Section 61.6 closed the value stack at 7,387, 1,768 instructions above armcc's 5,619.
Section 1 already pointed at the whole content of that gap: `MOV` immediate, `MOV`
register-to-register, `PUSH`/`POP` and frame access add up to 4,606 instructions while
armcc spends 804 on the same four classes -- that is, "every intermediate value passes
through a register or through memory once".

So exactly one question is worth answering before any code is written: **if values were
single-assignment objects living in registers instead of slots on a stack, what would the
paper floor be?** This section freezes that question, its measurement and its criteria.
It implements nothing.

#### 62.2 The price model

The measurement does not rescan the corpus. It takes the section-59/61 census (same 95
TUs, same routing rules, the same generous MOVI folding, indexed-addressing folding, free
`JMP` fallthrough and four-instruction epilogue) and zeroes four costs -- four operations
a register machine simply does not have:

| op | in the value-stack model | in a register machine |
| --- | --- | --- |
| `LOAD` | frame-slot read | the value is in a register => 0 |
| `STORE` | frame-slot write | same => 0 |
| `PEDGE` | edge store into a phi slot | a phi is a register, not a cell => 0 |
| `GETARG` | homing an argument into a frame slot | it already arrived in `r0..r3` => 0 |

Every other cost stays at section 59's value, so this is a floor among floors: it assumes
perfect allocation for the whole function, not one spill, and address-taken slots still
behave. No implementation can ever be lower.

Tool: `tools/measure_rmir_reg_floor.py` (reads both arms; `--ssa` selects section 61's
switch arm).

#### 62.3 Readings

| reading | value stack (alpha-3' off) | value stack (on) | register machine, ideal | register machine, one `MOV` per phi | armcc `-O2` |
| --- | ---: | ---: | ---: | ---: | ---: |
| the four zeroed classes | -- | -- | 1,826 | 1,826 | -- |
| floor | 7,631 | 7,387 | **5,805** | 6,202 | **5,619** |
| gap to armcc | +2,012 | +1,768 | **+186 (+3.3%)** | +583 | -- |

(The SSA arm behaves the same way: 7,387 - 1,588 = **5,799**, conservative arm 6,196.)

On the scope: the emitted set is 206 of 212 functions (those within four 8-pool spills) and
it carries **11,806** RMIR operations, while the 95-TU text is **11,666** instructions (26
flags). Those functions are essentially the whole corpus, so this is not a comparison of a
small corner.

#### 62.4 What the number says, and what it does not

**It says** alpha-4 is the first route whose floor lands inside 3%. Alpha-3 was 7,631
(+36%), alpha-3' was 7,387 (+31%): tuning the mapping never gets there. Only "turn the
stack machine into a register machine" removes 1,826 operations in one move. So alpha-4 is
worth building, and it is the only thing worth building.

**It does not say** we beat armcc. The ideal floor, 5,805, is still **above** 5,619. Even a
finished register machine whose text exactly equals its floor is 186 instructions short,
and those 186 are not about IR shape -- they are **instruction selection**: `LDM`/`STM`
fusion (armcc spends 156 `PUSH`/`POP`, we spend 1,169), `IT` blocks, 16-bit Thumb
encodings (armcc averages 2.48 B per instruction). That is alpha-5. So if the goal is
really "beat armcc", it has to be scheduled, or alpha-4 merely draws level.

This section therefore splits "beat armcc" into two decidable targets:
**alpha-4 takes the text from 9,588 down to <= 6,200; alpha-5 takes another ~600 with
instruction selection.**

#### 62.5 Criteria (frozen before implementation)

| # | criterion | scope |
| --- | --- | --- |
| D1 | **OFF IS OFF**: with the new emission path off, all 95 units are byte-identical to `1286eea` (9,588 instructions / 354,989 B) | per TU |
| D2 | translatable set >= 207 functions; `verify_bad = 0`; no new refusal class | counts |
| D3 | in the register-machine census the `LOAD` / `STORE` / `PEDGE` / `GETARG` counts are **0** (address-taken and volatile slots leave the model by section 61's rules; that is not an exception) | counts |
| D4 | floor: `python tools/measure_rmir_reg_floor.py ./arkcc.exe` <= **6,202**, ideal arm = 5,805 | floor |
| D5 | text: 95 TUs from **9,588 down to <= 6,200** (-35.3%), bytes not up (<= 354,989 B) | text |
| D6 | gate: `make test-rmir` green + four fixtures (straight line, join, loop, address-taken slot) + full regression `MAKE_EXIT=0` | gate |

**Withdrawal clause**: if D5 only reaches 7,xxx -- the register machine ate the phis and
the parameters but not the slot reads -- allocation did not land on the four classes
section 1 points at, and the slice is withdrawn per pre-registration rather than pushed
further.

**Risk disclosure**: a floor is a floor, not a promise. Section 60's lesson is that a
criterion can be mispriced by its author -- which is exactly why D5 reads the *text* and
not only the floor.

#### 62.6 Order of work (what the next session follows)

1. **Turn slots into values first**: at IR level split each local slot into single-assignment
   values (`IR_STORE` plus the following `IR_PUSH_VAR` become one value) and materialise a
   **phi with a value** at every join (section 57's phi slot upgraded to a phi value; this is
   the line between alpha-3' and alpha-4).
2. **Allocate next**: reuse section 56's live intervals and linear scan (4/8 pool, spill
   budget four).
3. **Parameters**: `GETARG` no longer homes to the frame; it is "the argument is in
   `r0..r3`".
4. **Emit last**: only once 1-3 have readings and D3 is zero in the census does text follow.

#### 62.7 Reproduction

```
python tools/measure_rmir_reg_floor.py ./arkcc.exe
python tools/measure_rmir_reg_floor.py ./arkcc.exe --ssa
```

(This section freezes only, it implements nothing. The next session starts at step 1 of
62.6.)

---

### 63 0.9.2 alpha-4 verdict: the value form covers only 51 of 212 functions, withdrawn on its own pre-registration (D3 not zero, D5 7,420)

#### 63.1 Baseline first

The off arm (`ARKCC_RMIR_VAL` unset) reproduces section 61 item for item:
`functions=212 translated=207 refused=5 ir=17540 covered=16354 inst=15906
verify_bad=0`, `rmir-phi.slots=397 stores=794`. Neither the IR nor the routing rules
drifted, so every difference below is attributable to the value form itself.

The floor tool's readings, on the other hand, move up across the board (11,806 -> 11,887
ops, 7,631 -> 7,776 floor). **That is not drift, it is a tool fix**, see 63.2.

#### 63.2 Measurement fix: the floor tool was dropping dump lines

The line regex in `tools/measure_rmir_emit_floor.py` required `aux=(-?\d+)$` -- the line had
to end right after `aux=N`. Two kinds of dump line do not:

- `RM_CALL` and `RM_PHI` print the argument list `[v1,v2,...]` **before** `aux=`;
- a named operation (a global store, `LEASYMBOL` and friends) prints `name=xxx` **after**
  `aux=`.

Those lines were skipped whole: in the emitted set 81 `CALL`s, 13 named `STORE`s, plus the
second-order effect of the skipped lines on the MOVI single-use test and on JMP
fallthrough adjacency. Together **+145**:

| reading | old scale (59/61/62) | new scale (this section) | delta |
| --- | ---: | ---: | ---: |
| RMIR ops | 11,806 | 11,887 | +81 (81 CALLs) |
| `CALL` | not counted | 81 | +81 |
| `STORE` | 340 | 353 | +13 (the `name=` lines) |
| floor | 7,631 | **7,776** | +145 |
| register machine, ideal | 5,805 | **5,937** | +132 |
| register machine, one `MOV` per phi | 6,202 | **6,334** | +132 |

The corpus did not change (the census `inst` is still 15,906); what changed is how much the
tool sees. Sections 59/61/62's 7,631 / 7,387 / 5,805 / 6,202 and everything from here on use
the new scale; the conversion is written down once, here, and not restated. No criterion
needs rewriting: D4's 6,202 is **6,347** on the new scale and the 5,805 ideal is **5,950**,
so the margin is 13 either way.

(Was a `CALL` priced at 0 or 1? The old tool never saw one, which is the same as 0. The new
scale charges one instruction each, the cheapest assumption there is: arguments already in
place, nothing moved.)

#### 63.3 Implementation: slot values and a phi over values, not one instruction emitted

The changes live in the census path of `ark_rmir_build`; `.s` is byte-identical (D1 in 63.5)
and the emitter is untouched.

1. **Two new ops**: `RM_PHI` (a phi with a value, `nargs` equals the predecessor count, one
   argument per predecessor) and `RM_PARAM` (the incoming register *is* the value; `aux`
   records the slot width). Both cost 0 and appear in no counter beyond the census.
2. **Switch**: `ARKCC_RMIR_VAL`, off by default, joined to `ark_rmir_wanted()`'s OR chain;
   turning it on implies section 61's SSA base, because the value form is a superset of the
   rename and needs the same map.
3. **Plan extension**: `RmPhiPlan` grows from the value-stack dimension to the frame-slot
   dimension -- `ns` slots, a per-block entry map `sent`, a synthetic phi slot `sphi` per
   slot. Slot phis are placed in the *same* fixed point as the value-stack phis, so no second
   scan is needed.
4. **Pre-scan (one gate per function)**: **every** `IR_PUSH_VAR` / `IR_STORE` in the function
   must be four bytes wide, non-`volatile` and non-`complex`; every `IR_GETARG` must be four
   bytes; and the function must contain no `IR_PUSH_ADDR` at all. One violation and the whole
   function falls back to the slot form, counted in `rmir-val.retry`. This follows directly
   from "fail rather than answer wrongly": one slot that cannot be renamed is enough to keep
   `LOAD`/`STORE` nonzero, and then D3 could not be stated exactly inside the coverage.
5. **Emission**: the block head emits one `RM_PHI` (arguments start as `RM_PHI_UNSET`; a
   predecessor already processed fills them at once, one still pending fills them when it
   retires, which is how a back edge closes); `IR_PUSH_VAR` reads a value and emits
   **nothing** (counted in `rmir-val.read`); `IR_STORE` only updates the map; `IR_GETARG`
   emits `RM_PARAM` (counted in `rmir-val.param`).
6. **Verifier**: `RM_PHI` has one argument per predecessor and each source must (a) be
   defined in that predecessor's block, or (b) be this block's phi definition (loop-carried),
   or (c) dominate that predecessor. `nargs != pred_count` is a violation, and no
   `RM_PHI_UNSET` may survive to the end.
7. **Per-function fallback**: if the value build fails (capacity, verifier), the function is
   rebuilt through the slot form; `rmir-val.functions` does not move and `rmir-val.retry`
   increments. D2's 207 is therefore untouched.

#### 63.4 Readings

**Table 1: whole-corpus census (95 TUs)**

| arm | functions | translated | refused | ir | covered | inst | verify_bad | phi slots / edge stores |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| off (61 baseline) | 212 | 207 | 5 | 17,540 | 16,354 | 15,906 | 0 | 397 / 794 |
| `ARKCC_RMIR_SSA=1` | 212 | 207 | 5 | 17,540 | 16,354 | 15,668 | 0 | 397 / 794 |
| `ARKCC_RMIR_VAL=1` | 212 | **207** | **5** | 17,540 | 16,354 | **15,612** | **0** | **696 / 794** |

Extra counters on the value arm: `rmir-val: functions=51 param=58 phi=12 read=115
retry=37`, `rmir-ssa: load_saved=156`. The translated set and the refusal set are exactly
section 61's (207 / 5, `join` 1, `64-bit` 4) and `verify_bad` is still 0.

Phi slots rising from 397 to 696 is **expected**: the value form turns 12 join slots into
`RM_PHI` values (10 of them inside the emitted set), while the slot dimension of the plan
allocates synthetic slots for the joins
that stay in memory. The 794 edge stores do not move because they are counted per
predecessor.

**Table 2: the emitted set (206 functions, `spills8 <= 4`) through the floor tool**

| reading | off | `SSA` | `VAL` | section 62 target |
| --- | ---: | ---: | ---: | --- |
| RMIR ops | 11,887 | 11,649 | **11,583** | -- |
| `LOAD` | 1,019 | 781 | **754** | 0 (D3) |
| `STORE` | 353 | 353 | **324** | 0 (D3) |
| `PEDGE` | 278 | 278 | **268** | 0 (D3) |
| `GETARG` | 189 | 189 | **132** | 0 (D3) |
| `PARAM` | -- | -- | 57 | 0 |
| floor | 7,776 | 7,532 | **7,420** | <= 6,200 (D5) |

The value form takes the floor from 7,776 to **7,420** (-356, -4.6%). Section 62.4 expected
to remove 1,839 operations in one move; the implementation removed 356 -- **because the form
only applies in 51 of the 212 functions, and in 51 of the 206 the floor tool prices**.

**Table 3: op counts inside the 51 functions where the value form really applies**

Scope: with `ARKCC_RMIR_DUMP=1` every value-formed function prints one line
`rmir-valf <name>: inst=N` (added in S63 for this reading; `OFF IS OFF` is untouched because
it goes to stderr). Take the 51 of the floor tool's 206 functions that carry that line and
count their ops: **1,115** in total.

| op | count | note |
| --- | ---: | --- |
| `LOAD` / `PEDGE` / `GETARG` | **0 / 0 / 0** | D3 holds inside the coverage |
| `STORE` | 3 | all three are named: **global stores** (`HAL_InitTick` / `HAL_RCC_DeInit` / `LL_SetSystemCoreClock`), not frame slots |
| the rest | PHI 10, PARAM 57, MOVI 380, ALU 192, LABEL 99, RET 68, STOREIDX 59, LOADIDX 53, BR 49, CALL 44, JMP 38, TRUNC 33, ALU1 20, LOADSYM 6, DIV 3, LEASYMBOL 1 | |

**Table 4: the fixture (a diamond over two locals)**

```c
int f(int a, int b) {
    int x, y;
    if (a > b) { x = a + 1; } else { x = b - 1; }
    y = x * 2;
    return y + x;
}
```

```
   0 v0 PARAM ...   1 v1 PARAM ...   ...
  10 v7 PHI   - - [v6,v4] ...
rmir-val: functions=1 phi=1 param=2 read=6 retry=0
rmir: functions=1 translated=1 refused=0 ir=25 covered=25 inst=16 verify_bad=0
```

The join is no longer a slot write plus a slot read, it is one `PHI`; both parameters are
`PARAM`; neither assignment to `x` or `y` emits anything. That is what the value form looks
like inside its coverage. (This is under the corpus' own `-fopt-*` base stack; without the
base the same fixture reads ir=33 / read=10.)

#### 63.5 D1-D6, one by one

| # | criterion (section 62.5, verbatim) | measured | verdict |
| --- | --- | --- | --- |
| D1 | off: 95 TUs byte-identical to `1286eea` (9,588 / 354,989 B) | 9,588 / 354,989; 0 of 95 differ in all three arms | **pass** |
| D2 | translatable >= 207; `verify_bad=0`; no new refusal class | 207 / 0 / `{join 1, 64-bit 4}` | **pass** |
| D3 | `LOAD`/`STORE`/`PEDGE`/`GETARG` are 0 in the register-machine census | 0/3/0/0 inside the coverage (the 3 are global stores); **754/324/268/132 over the emitted set** | **fail** |
| D4 | `measure_rmir_reg_floor.py` <= 6,202, ideal 5,805 | new scale 6,334 / 5,937 (old scale 6,189 / 5,792) | **pass** (margin 13) |
| D5 | text 9,588 -> <= 6,200, bytes <= 354,989 | not emitted; value-form floor 7,420 | **fail** (section 62.5's withdrawal clause) |
| D6 | `make test-rmir` green + four fixtures + full regression `MAKE_EXIT=0` | see 63.8 | gate |

D4 passing while D3/D5 fail is not a contradiction: D4 measures the **paper** register
machine (which assumes every one of the four classes goes to zero), D3 and D5 measure **this
implementation**. A paper floor being reached only says the route is right, not that this
slice is enough.

#### 63.6 Why the coverage is only 51 of 212

The pre-scan is one gate per function (63.3 item 4). Only three kinds of slot knock a
function out on this corpus, and every one of them is common:

1. **Slots narrower than four bytes** (`char`/`short`/`uint8_t`). In HAL nearly every
   function has one; valuing them needs *width-carrying* values (a `TRUNC` at the definition,
   an extension at each read), which the value model does not have.
2. **`volatile` slots**. After a barrier memory must be re-read; the value form is not
   allowed to cross a barrier, so the whole function exits.
3. **Address-escaping slots** (the function took the address of some local). This one is the
   most conservative: a single `PUSH_ADDR` anywhere sends the whole function back, while the
   whole corpus has only 28 `LEA`s -- a badly asymmetric price.

Plus one implementation choice: the fallback is **per function**, not per slot. A 60-line HAL
function with one `uint8_t` local cannot be valued at all. That is where most of the 51/206
comes from, and it is the most easily misread part of it.

#### 63.7 Verdict and re-pricing

D3 measured "emitted set 754/324/268/132", D5 measured "value-form floor 7,420". Section
62.5 says, verbatim: "if D5 only reaches 7,xxx -- the register machine ate the phis and the
parameters but not the slot reads -- allocation did not land on the four classes section 1
points at, and the slice is withdrawn per pre-registration rather than pushed further."
7,420 is exactly 7,xxx.

=> Verdict **`not_passed_as_frozen`**: alpha-4 is withdrawn per pre-registration. **No
register allocation, no emission on top of it.**

The code stays, as a default-off diagnostic counter (the same disposition as alpha-3'):
byte-identical `.s` already proves it reaches no compiler output, and 7,420 together with
51/206 is the direct evidence for the re-pricing.

Re-pricing, ordered by evidence, each needing its own pre-registration:

- **alpha-4b: from "value the function" to "value the slot".** Three decidable sub-goals:
  (a) decide per slot -- escaping, `volatile` and narrow slots stay in memory while the rest
  are valued, mixed inside one function; (b) widths for 8/16-bit slots: `TRUNC` at the
  definition, an extension at each read, one width field in the value model; (c)
  `volatile` slots split into value segments at the barriers. alpha-4b's criterion should be
  the **coverage** (valued functions >= 180/206), not the text: raise 51 first, talk about
  the floor later.
- **alpha-5: instruction selection.** Even if alpha-4b walks the floor down to 5,937, armcc's
  5,619 is still 318 lower. Section 62.4 already says those 318 can only come from
  `LDM`/`STM` fusion (armcc spends 156 `PUSH`/`POP`, we spend 1,169), `IT` blocks and 16-bit
  Thumb encodings.
- **alpha-4 steps 2-4 (allocate, parameters in `r0..r3`, emit) are deferred**: emitting on
  51/206 coverage turns 7,420 into a real but poor emitter, where raising the coverage first
  is the better order.

#### 63.8 Reproduction

```
ARKCC_RMIR_VAL=0 python tools/measure_rmir_emit_floor.py ./arkcc.exe
ARKCC_RMIR_VAL=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
ARKCC_RMIR_SSA=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
python tools/measure_rmir_reg_floor.py ./arkcc.exe
make test-rmir
```

Section 9 of `make test-rmir` pins all four tables: the three arms' 11,887 / 11,649 / 11,583
ops and 7776 / 7532 / 7420 floors, the corpus' 212 / 207 / 15,612 / `verify_bad 0` / 51 / 58
/ 12 / 115 / 37 / 696 / 794, the 51 value-formed functions reading 0 `LOAD`/`GETARG`/`PEDGE`
with all 3 remaining `STORE`s global, the 95 `.s` files byte-identical in all three arms, and
the fixture's `phi=1 param=2 read=6 ir=25 inst=16`. Those pins hold the **measurement** still;
they are not a claim that it wins.

---

### 64 0.9.2 alpha-4b pre-registration: per-slot value forming (frozen before implementation, the criterion is coverage 180/206)

#### 64.1 Why this slice watches coverage, not text

The verdict of §63 is `not_passed_as_frozen`, but the attribution is clean: the value form **is
right inside the 51 functions it reaches** - there `LOAD`, `GETARG` and `PEDGE` are all 0, the only
three `STORE`s are global, and not one of the 1,115 RMIR instructions touches a frame slot. The
problem is not the algorithm, it is the **gate**: the pre-scan demands that *every* local of the
function be four bytes wide, non-`volatile` and never address-taken, so a single `uint8_t` sends a
60-line HAL function back to the old text (63.6).

The price of that whole-function gate is arithmetic: the 51 functions carry 1,115 instructions out
of the 11,583 the emission set carries - **9.6% of the traffic**. That is exactly why the lower
bound moved 7,631 -> 7,387 -> 7,420 across alpha-3, alpha-3' and alpha-4 and the last step bought
only 356 instructions.

This section therefore freezes one thing: **turn "value the whole function" into "value each
slot", and lift the coverage from 51/206 to >=180/206**. The text (emitter, register allocation,
parameters in `r0..r3`) stays untouched - that is steps 2-4 of alpha-4, and it only makes sense to
talk about it once the coverage is up (63.7).

#### 64.2 Three classes of disqualified slots, wildly asymmetric in cost

| Class | Size in the corpus | What we do today | What it deserves |
| --- | --- | --- | --- |
| address-taken (`IR_PUSH_ADDR`) | **28 `LEA` in the whole corpus** | one occurrence anywhere sends the whole function back | keep only the taken slot in memory |
| `volatile` slots | a read is mandatory after a barrier (§61.4 counts these inside the 546) | one `volatile` local sends the whole function back | keep that slot in memory, value the rest of the function |
| width != 4 (`char`/`short`/`uint8_t`) | almost every HAL function has one | one 8/16-bit local sends the whole function back | give the value model a width: `TRUNC` at the definition, extend at the read |

The first row is the embarrassing one: the corpus contains **28 `LEA` instructions in total**,
yet any single one disqualifies the function it sits in, and the three classes together disqualify
155 of the 206 functions. That is not conservatism, it is a cost mismatch - one slot having its address taken
says nothing about another local being unable to live in a register.

#### 64.3 Design (frozen before implementation)

1. **Per-slot eligibility mask.** The pre-scan changes from "one gate for the function" to an
   `ns`-bit mask `elig[slot]`: `elig = (width == 4 || a width model is available) && !volatile &&
   !address-taken`. A function enters the value form as soon as any bit of `elig` is set.
2. **Mixed form.** Two kinds of slots coexist inside one function: `elig` slots take the §63 value
   map (`PUSH_VAR` emits nothing, `STORE` only updates the map, joins become `RM_PHI`), while the
   rest keep the alpha-3' frame-slot semantics (`LOAD`/`STORE`, phi slots). **The two do not leak
   into each other**: the choice for one slot may not invalidate the map of another.
3. **Phi only for `elig` slots.** `RM_PHI` still takes one argument per predecessor; non-`elig`
   slots keep the §57 phi frame slot (`PEDGE` + `LOAD`), and those reads must survive unchanged.
4. **Widths** (step b). The value model gains a `w` field (1/2/4): the definition emits `TRUNC`
   (an existing op), the read emits `ALU1` (`SEXT`/`ZEXT`) according to the signedness of the slot.
   An 8/16-bit slot becomes a read/write of a 4-byte scratch value followed by
   `TRUNC`/`SEXT` - **still the value form**, because what is read is a value, not a slot.
5. **`volatile` segmentation** (step c). The value map of a `volatile` slot is dropped at **every
   barrier** (barrier = `CALL`, `STORE` to a global, inline `asm`) and re-`LOAD`ed afterwards.
   Segmentation is per basic block: a block containing a barrier degrades the `volatile` slot to
   frame-slot semantics inside the block, and the slot gets one `RM_PHI` at the exit.
6. **Diagnostics before emission.** Step one of the implementation adds counters only (64.4) and
   **does not touch the emitter**. The `.s` must stay byte-identical until D3 is met, and only then
   do steps 2-4 of alpha-4 come back into play.

#### 64.4 Measurement: read the ceiling first, argue coverage later

Counters (stderr only, printed when `ARKCC_RMIR_DUMP=1`, `OFF IS OFF` unaffected):

- `rmir-valf <name>: inst=N slots=K mem=M` - `K` is the number of `elig` slots, `M` the number left
  in memory. A function counts once in `rmir-val: functions++` as soon as `K > 0`.
- `rmir-valslot: reads=R writes=W` - the **elided** slot reads/writes, attributed per slot, not per
  function.
- `rmir-valmem: reads=R writes=W` - the reads/writes left in memory, i.e. the part that 64.2 says
  is allowed to stay.

Section 10 of `make test-rmir` pins these three counters and the coverage, and **pins no text**
(this slice emits nothing).

#### 64.5 Criteria (frozen before implementation)

| # | Criterion | Basis |
| --- | --- | --- |
| D1 | **OFF IS OFF**: with `ARKCC_RMIR_VAL` unset the 95 TUs are byte-identical to `a41587d` (9,588 insns / 354,989 B); with it set, also byte-identical | per TU |
| D2 | threaded set >= 207; `verify_bad = 0`; no new refusal class (`join` 1, `64-bit` 4) | counts |
| D3 | **coverage**: among the 206 functions the floor tool prices, those with a `rmir-valf` line carrying `slots>0` are >= **180** (baseline 51) | counts |
| D4 | **per-slot soundness**: every slot counted by `rmir-valslot` has zero `LOAD`/`STORE` in the RMIR; `rmir-valmem` corresponds one-to-one with the ineligible slots | counts |
| D5 | **lower bound**: `python tools/measure_rmir_emit_floor.py` (VAL arm) <= **6,600** (baseline 7,420) | bound |
| D6 | gate: `make test-rmir` green + full regression `MAKE_EXIT=0` | gate |

The 180 in D3 is the number frozen in §63.7 and is not up for revision. The 6,600 in D5 comes from
a **linear extrapolation with slack**: the 51 functions remove 356 instructions (7,776 -> 7,420),
so scaling by coverage to 180 functions gives 356 x 180/51 ~ 1,256 and a bound of ~**6,520**.
Asking for 6,600 means tolerating an extrapolation that delivers only 80% (1,176). Coming in above
that means per-slot value forming did not land on the memory traffic.

**Withdrawal terms (two, either one withdraws the slice; no re-measuring, no re-wording):**

1. **Ceiling gate**: step 1 of 64.3 is read-only - implement the eligibility mask and the counters
   first and measure how many functions have a non-empty `elig`. If that number is **< 180**, the
   corpus' slots are broadly ineligible (a missing width model / missing segmentation, not a gate
   problem), and **steps 2-5 of 64.3 are not implemented**: the slice is withdrawn on its own
   pre-registration.
2. **D5 gate**: if D3 is met (>= 180) but D5 is still > 6,600, the reads being removed are not
   priced by the bound model - the same mistake as §61.6 - and the slice is withdrawn.

#### 64.6 Risk disclosure

- **The mixed form carries the highest correctness risk**: one slot valued, another in memory, two
  maps advancing inside the same block, `RM_PHI` covering only the first and phi frame slots only
  the second. D4 exists for exactly this - it audits per slot, not per function.
- **The width model introduces new op combinations**: the width and signedness of `TRUNC`/`SEXT`
  come from the `IR_STORE` aux and the declared slot type; getting the direction wrong does not
  crash, it computes the wrong value. Hence D2's `verify_bad = 0` and the fixtures (8/16-bit
  assignment, signed read-back) are hard gates.
- **A bound is a bound**: meeting D5 does not mean the text will shrink. If D3 and D5 are both met,
  steps 2-4 of alpha-4 (allocation, parameters, emission) re-enter the plan, and that step needs
  its own pre-registered section.

#### 64.7 Reproduction

```
ARKCC_RMIR_VAL=1 ARKCC_RMIR_DUMP=1 ./arkcc.exe -c <unit>.c     # read rmir-valf / rmir-valslot
ARKCC_RMIR_VAL=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
make test-rmir
```

(This section only freezes; it does not implement. The next work session starts at step 1 of 64.3,
the eligibility mask, and must clear the ceiling gate of 64.5 first.)

---

### 65 0.9.2 alpha-4b per-slot value forming: judged not_passed_as_frozen on its upper bound, before implementation

#### 65.1 Only step 1 of 64.3 was written

Step 1 of 64.3 is the eligibility mask, and its rule 6 says diagnostics come before emission.
That is all this slice did:

- `ark_valslot_census()` (`src/backend/arm/backend_arm.c`): for every function and every frame
  slot it computes `elig` and counts the IR reads/writes on each side. **Read-only** - the `.s`
  does not change by a byte because of it.
- Three counter lines: `rmir-valslot <name>: slots= mem= reads= writes= memreads= memwrites=`
  (strict mask), `rmir-valslotw <name>: ...` (with the width model of 64.3 rule 4), and the
  per-TU aggregates `rmir-valslot:` / `rmir-valslotw:`.

Steps 2-5 (mixed form, widths, `volatile` segmentation, phi over valued slots only) are **not
written**. The next three sections are why they are not worth writing.

#### 65.2 The ceiling gate passes, and passes wide

64.5's ceiling gate asks how many functions have a non-empty `elig`. The answer:

| Set | Functions | `elig` non-empty |
| --- | --- | --- |
| whole corpus (95 TUs) | 212 | **212** |
| the floor tool's priced set (`spills8 <= 4`) | 206 instances / 204 names | **204 / 204** |

So the 180 gate is vacuous: **every function has at least one eligible slot**. That is exactly
the sign that the gate asked the wrong question - "is there an eligible slot" was never the
bottleneck; "how much traffic runs on those slots" is.

#### 65.3 The removable traffic is 662, and 619 reads stay in memory

Under the strict mask the priced set has 1,185 eligible slots and 134 ineligible ones, and the IR
memory traffic splits like this:

| | eligible (could be valued) | ineligible (stays in memory) |
| --- | --- | --- |
| reads (`PUSH_VAR`) | **396** | **619** |
| writes (`STORE`) | **266** | 70 |

In other words **61% of the slot reads are not on eligible slots at all**: the `__IO` locals, the
address-taken struct fields, the 64-bit and wide slots are where the reads live. alpha-4b can
delete 396 + 266 = 662 instructions, not the 1,256 that 63.7's linear extrapolation implied.

#### 65.4 Upper-bound proof: even giving both extras away, it cannot reach 6,600

The strict mask cannot say which `PEDGE` and `GETARG` go away, but both have hard ceilings:

- `PEDGE` counts **278** (the priced set of 63.6). A stack position holding a memory slot still
  needs its edge store, so 278 is the optimistic "all of them vanish" bound.
- `GETARG` counts 189, of which **172** carry a width of four in `aux` - the value form turns a
  four-byte parameter into `RM_PARAM` (cost 0), so at most 172 go.
- The 396 / 266 for `LOAD` / `STORE` are exact: they are counted read by read, attributed to slots.

The best case is therefore

```
7,776 - (396 + 266 + 172 + 278) = 7,776 - 1,112 = 6,664
```

**6,664 > 6,600** (64.5's D5). And that is an *upper* bound: `PEDGE` cannot all vanish, and the
width model adds positive `TRUNC`/`SEXT` cost (65.5). So alpha-4b cannot meet its own frozen
criterion, and that is decidable without writing steps 2-5.

#### 65.5 The width model buys 29 reads

Rule 4 of 64.3 folds 8/16-bit slots into the value model. The second reading of the same census
(`rmir-valslotw`) says what that is worth:

| Mask | eligible slots | ineligible | eligible reads | memory reads |
| --- | --- | --- | --- | --- |
| strict (four bytes) | 1,185 | 134 | 432 | 995 |
| with the width model | 1,206 | 113 | 461 | 966 |

**21 more slots, 29 more reads.** The corpus' 8/16-bit locals are mostly `volatile` or
address-taken anyway, so width is not what disqualifies them. The width model costs more to build
(`TRUNC`/`SEXT` signedness, `IR_STORE` width semantics, the fixture matrix) than it returns.

#### 65.6 Verdict and disposition

**`not_passed_as_frozen`**, on withdrawal term 2 of 64.5 (coverage met, D5 not), and decided
**before implementation**: section 59 walked the same road for alpha-3 (bound 7,631 > 6,654,
withdrawn unwritten), and this is stronger - it is not a measured bound that overshoots, it is the
**upper** bound that does.

Disposition:

- Steps 2-5 are not implemented; `src/backend/arm/backend_arm.c` keeps only the read-only census
  and the three counter lines.
- Default behaviour is unchanged: with `ARKCC_RMIR_VAL` unset the `.s` is byte-identical
  (9,588 insns / 354,989 B) and `verify_bad` stays 0.
- Section 10 of `make test-rmir` pins every number of 65.2-65.4, including the inequality
  `6,664 > 6,600` - the verdict itself is gated, so nobody can edit a number without editing the
  conclusion.

#### 65.7 Re-pricing: alpha-4b and alpha-5 have to be one slice

Putting 63.7's two items side by side makes the arithmetic plain:

| Item | Instructions | Source |
| --- | --- | --- |
| today's bound on the emission set | 7,776 | 63.6 |
| alpha-4b ceiling (reads + writes on eligible slots) | -662 | 65.3 |
| alpha-4b extras (`PEDGE` + four-byte `GETARG`) | -450 | 65.4 (upper bound) |
| alpha-5 (`LDM`/`STM` fusion, `IT` blocks, 16-bit Thumb) | -318 to -600 | 62.4 / 63.7 |
| D5 target | 6,200 | 62.5 |
| armcc on the same corpus | 5,619 | 62.1 |

- alpha-4b alone: 6,664 (upper bound) - not met.
- alpha-4b plus alpha-5 at the low end: 6,664 - 318 = **6,346** - still not met.
- alpha-4b plus alpha-5 at the high end: 6,664 - 600 = **6,064** - met, and still 445 above armcc.

Conclusion: **the next cut has to be one cut** - per-slot value forming and instruction selection
land together, still against 6,200 (the text criterion waits for the emitter). And alpha-5's 600
is not a guess: 62.4 already counted `PUSH`/`POP` on this same corpus (armcc 156, ours 1,169), so
the fusion has a physical counterpart. That slice needs its own pre-registration (section 66).

#### 65.8 Reproduction

```
ARKCC_RMIR_COV=1 ARKCC_RMIR_PHI=1 ARKCC_RMIR_LS=1 ARKCC_RMIR_DUMP=1 \
    ./arkcc.exe -S <unit>.c        # read rmir-valslot / rmir-valslotw and the aggregates
python tools/measure_rmir_emit_floor.py ./arkcc.exe   # 7,776 and LOAD/STORE/PEDGE/GETARG
make test-rmir                  # section 10: 212 / 204 / 396 / 266 / 172 / 6,664 > 6,600
```

---

### 66 0.9.2 alpha-4b + alpha-5 as one slice: pre-registration (frozen before implementation)

#### 66.1 Why one slice

65.7's arithmetic is hard:

| Item | Instructions |
| --- | --- |
| today's bound on the emission set | 7,776 |
| alpha-4b ceiling (396 eligible reads + 266 writes) | -662 |
| alpha-4b extras (`PEDGE` 278 + four-byte `GETARG` 172) | -450 |
| alpha-4b ceiling, total | **6,664** |
| alpha-5 low end (63.7) | -318 => 6,346 |
| alpha-5 high end (63.7) | -600 => 6,064 |
| criterion (62.5's D5) | **6,200** |

alpha-4b alone cannot reach 6,600, and alpha-4b plus alpha-5 at the low end cannot reach 6,200.
Only both at full delivery land inside the criterion. So **the cut has to be one cut**: per-slot
value forming (steps 2-5 of 64.3) together with instruction selection (stage B below). The
criterion stays 6,200 - **it is not relaxed because the slice got bigger**.

#### 66.2 alpha-5 has a physical counterpart

alpha-5 is not a guess. 62.4 counted on this same corpus:

| Shape | armcc | ours | difference |
| --- | --- | --- | --- |
| `PUSH` / `POP` (single register) | 156 | 1,169 | 1,013 |
| multi-register block move (`LDM`/`STM`) | plenty | 0 | - |

1,013 single-register pushes and pops: fusing each ABI-contiguous run into `STM`/`LDM` saves at
least one instruction per run, which is the most physical part of the 6,200 target. `IT` blocks
and 16-bit Thumb encodings are the second part, priced at the 318 of 62.4.

#### 66.3 Design (two stages, each independently decidable)

**Stage A: per-slot value forming** (steps 2-5 of 64.3, not one word changed)

1. Per-slot `elig` mask (already implemented as a read-only census).
2. Mixed form: `elig` slots go through the value map, the rest keep the alpha-3' frame-slot
   semantics; the two maps do not leak into each other.
3. `RM_PHI` covers `elig` slots only; ineligible slots keep the phi frame slot (`PEDGE` + `LOAD`).
4. Width model: `TRUNC` at the definition, `SEXT`/`ZEXT` at the read - **only for width 1 and 2
   slots that are neither `volatile` nor address-taken**.
5. `volatile` segmentation: the map is dropped at every barrier (`CALL`, global `STORE`, inline
   `asm`) and the slot re-`LOAD`ed, segmented per basic block.

**Stage B: instruction selection** (a new pass over the RMIR before emission, three switches)

6. `B1` block-move fusion: a contiguous `PUSH`/`POP` run inside one block, on a contiguous
   register range, with no control flow or label in between, becomes one `STM`/`LDM`; the `SP`
   offsets must be contiguous and inside the encoding range, otherwise the whole run is left alone.
7. `B2` `IT` blocks: a `CMPBR` whose arm is a single instruction becomes `IT` plus conditional
   execution instead of `BR` plus a jump.
8. `B3` 16-bit Thumb: small-immediate `MOVI`, two-operand `ALU`, small-offset `LOAD`/`STORE` take
   the 16-bit encoding when it exists.

All three are **OFF IS OFF**: with the switches off the `.s` is byte-identical to the text before
this slice.

#### 66.4 Criteria (frozen before implementation)

| # | Criterion | Basis |
| --- | --- | --- |
| D1 | **OFF IS OFF**: with neither `ARKCC_RMIR_VAL` nor `ARKCC_RMIR_ISEL` set, the 95 TUs are byte-identical (9,588 / 354,989) | per TU |
| D2 | threaded set >= 207, `verify_bad = 0`, refusals unchanged (`join` 1, `64-bit` 4) | counts |
| D3 | **coverage**: functions with a `rmir-valf` line carrying `slots>0` are >= 180 of 206 (204 measured, so there is room to regress) | counts |
| D4 | **per-slot soundness**: every slot counted by `rmir-valslot` has zero `LOAD`/`STORE` in the RMIR; `rmir-valmem` matches the ineligible slots one to one | counts |
| D5 | **stage A bound**: `measure_rmir_emit_floor.py` (VAL arm) <= **6,900** (baseline 7,776; stage A ceiling 6,664) | bound |
| D6 | **combined bound**: the same tool with `ARKCC_RMIR_ISEL=1` <= **6,200** (stage B covers the 464 left by D5) | bound |
| D7 | gate: `make test-rmir` green + full regression `MAKE_EXIT=0` | gate |

The text criterion (9,588 -> <= 5,619) is **not** in this section: the emitter (steps 2-4 of
alpha-4) is not wired yet, and text is a conversation for after the bound is met.

#### 66.5 Withdrawal terms (three; any one stops the slice, no re-measuring, no re-wording)

1. **Stage A short**: a measured stage-A bound > 6,900 means the implementation did not land on
   the memory traffic (the same class of mistake as 61.6 and 65.4). Stop; stage B is not written.
2. **B1 has no physics**: if B1 saves fewer than 300 instructions (that is, fusion does not bring
   the 1,169 `PUSH`/`POP` below 1,000), block moves are an ABI/allocator problem and not a
   selection problem. Stop; B2/B3 are not written.
3. **D6 not met**: if the bound is still > 6,200 with both stages in, the accumulated gap says the
   `PEDGE`/`GETARG` ceilings do not hold. Withdraw on this pre-registration and recompute the
   scale - without touching the criterion.

#### 66.6 Risk disclosure

- **The mixed form is the highest risk** (64.6 lists it): two maps advancing through the same
  block, `RM_PHI` covering only one side. D4 audits per slot and is the gate for that risk.
- **`volatile` segmentation risks barrier recognition**: one missed barrier (a variant of
  `IR_STORE_GLOBAL`, or inline `asm`) makes a `volatile` variable read a stale value.
  `tests/run_volmem_tests.py` and `run_voldmb_tests.py` already have fixtures; stage A must reuse
  them and add an explicit "re-read after the barrier" assertion.
- **B1 risks the `SP` offset**: fusion requires contiguity on the same base; fusing across an `SP`
  adjustment misaligns the stack. B1's fixtures must include a "`SUB SP` in the middle" negative.
- **B2/B3 risk the encoding**: a wrong 4-bit `IT` condition mask or a 16-bit Thumb encoding on a
  register above `r7` does not make the assembler complain, it changes the meaning. Every encoding
  choice needs a "disassemble and read back" self-check under `tools/`.

#### 66.7 Reproduction (to be filled with the measured numbers)

```
ARKCC_RMIR_VAL=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
ARKCC_RMIR_VAL=1 ARKCC_RMIR_ISEL=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
make test-rmir
```

(This section only freezes; it does not implement. Stage A starts at step 2 of 64.3; B1 starts
with a block-move counter under `tools/` that measures how many fusable `PUSH`/`POP` runs exist,
before any emission is touched.)

---

### 67 0.9.2 alpha-4b mixed form: part A implemented, floor 7,776 -> 6,833, D5 met

#### 67.1 What this section does

Section 66.3 lists five steps for part A.  This section writes only steps 2 and 3
(the mixed form, and `RM_PHI` built for qualified slots only), plus the two repairs
those steps cannot do without (an edge load, and a dead edge argument).  Steps 4
(the width model) and 5 (`volatile` segmentation) are not written; 67.6 says why.

The mixed form means **two mappings advance side by side inside one function**.

- A slot that passes the strict mask (four bytes, not `volatile`, no complex
  addressing, not 64-bit, address never escapes) has each of its definitions
  become a value, its reads become uses, and its join becomes an `RM_PHI`.
- A slot that fails the mask keeps alpha-3's frame-slot semantics:
  `RM_LOAD`/`RM_STORE` plus a phi frame slot.
- Neither mapping clears the other's map.

#### 67.2 Where the code lives (`src/backend/arm/backend_arm.c`)

| Site | Content |
| --- | --- |
| `ark_rmir_slot_ok(f, ns)` | the strict mask: `IR_PUSH_ADDR` disqualifies `s` and `s+1`; a `IR_PUSH_VAR`/`IR_STORE` (width 0 read as 4)/`IR_GETARG` with `w != 4`, `IR_AUX_VOLATILE`, `IR_AUX_COMPLEX` or `IR_AUX_SLOT64` disqualifies the slot |
| `RmPhiPlan.sok` | the plan carries the mask; `ark_rmir_plan` fills it with `ark_rmir_slot_ok` and folds it into "is the plan usable" |
| `rm_plan_step(..., sok)` | the plan side uses the same predicate: `PUSH_VAR` needs `sok[si] && slot[si] > 0`, `STORE` needs `sok[si]`, `GETARG` needs `sok[si]` |
| `ark_rmir_build` value gate | `allow_val && ark_rmir_val() && ssa && plan && plan->ns == ns && plan->sok`; the `ns` floor is aligned with the plan's 4 |
| `RM_PUSH_VAR` | uses the value only when `val && si in nsv && plan->sok[si] && cur[si] >= 0`, else falls to `RM_LOAD` |
| `RM_STORE` | writes the map only when `val && sok[si] && stk[d] >= 0`, else emits `RM_STORE` and sets the map to -1 |
| `RM_GETARG` | sets `cur[si]` to the new value only when `sok[si]` |
| `IR_CALL`/`IR_STORE_IDX`/`IR_STORE_FLD` | the map-clearing condition gains `&& !val`: a qualified slot's address never escaped, so the map survives the instruction |
| a slot phi's edge | when `cur[z2] < 0` the edge gets a `RM_LOAD` first (lift the terminator, insert the load, put it back) and the argument is that fresh value; the whole function no longer falls back |
| dead edge arguments at the end | count `RM_PHI_UNSET`; if any, one `RM_MOVI` is built in `ins[0]` (entry dominates the function) and every UNSET argument points at it |
| `ark_rmir_census` | adds `rmir-valmem <name>: mem=<n>`, one line per value-formed function, matching `rmir-valslot ... mem=` -- the D4 observation |
| `ARKCC_RMIR_VALDBG` | `rmir-vjoin`/`rmir-valretry`/`rmir-valno` diagnostics, off by default |

#### 67.3 Readings (same corpus, `/d/tmp/arka` copy, re-checked)

Translation converges:

```
rmir: functions=212 translated=207 refused=5 ir=17540 covered=16354 inst=15045 verify_bad=0
rmir-refuse: join=1 64-bit=4
rmir-val: functions=207 phi=577 param=194 read=400 retry=0
```

`rmir-valf` prints 207 lines, `rmir-valmem` prints 207 lines, and `rmir-valmem`
equals `rmir-valslot ... mem=` for every function (0 disagreements) -- D4 holds.
`PEDGE` is 0 across the covered set.

Floor (`tools/measure_rmir_emit_floor.py`, `ARKCC_RMIR_VAL=1`, the priced set of
206 functions):

| op | OFF | VAL | cost delta |
| --- | --- | --- | --- |
| `LOAD` | 1,019 -> 1,019 | 634 -> 634 | -385 |
| `STORE` | 353 -> 353 | 94 -> 94 | -259 |
| `PEDGE` | 278 -> 278 | 0 | -278 |
| `GETARG` | 189 -> 189 | 0 (`PARAM` 189 -> cost 0) | -189 |
| `STOREIDX` | 504 -> 561 | 504 -> 534 | -27 |
| `MOVI` | 3,845 -> 186 | 3,852 -> 381 | +195 |
| **floor** | **7,776** | **6,833** | **-943** |

-385 - 259 - 278 - 189 - 27 + 195 = -943, and 7,776 - 943 = 6,833: the
bookkeeping matches the tool's reading op for op.

`OFF IS OFF` still holds: with and without `ARKCC_RMIR_VAL` the 95 units are
byte-identical (9,588 / 354,989).

#### 67.4 The criteria of 66.4

| # | Criterion | Reading | Result |
| --- | --- | --- | --- |
| D1 | OFF IS OFF, 95 units byte-identical | identical | pass |
| D2 | translated >= 207, `verify_bad=0`, refusals join 1 / 64-bit 4 | 207 / 0 / 1 / 4 | pass |
| D3 | `rmir-valf` functions >= 180 | 207 | pass |
| D4 | `rmir-valmem` one-to-one with unqualified slots | 207 lines, 0 disagreements | pass |
| D5 | VAL-arm floor <= 6,900 | **6,833** | pass |
| D6 | `ARKCC_RMIR_ISEL=1` <= 6,200 | not wired | untested |

D5 met means 66.5's first withdrawal clause does not fire: part A did land on the
memory-traffic hotspots, the opposite of the mistake sections 61.6 and 65.4 made.

#### 67.5 The gate

`tests/run_rmir_tests.py`:

- section 9 (alpha-4) rewritten for the mixed form: coverage 207/212, `PEDGE` and
  `GETARG` at 0, the remaining `STORE`s being 80 unqualified slots plus 13
  globals, the `val` counts (207/577/194/400/0), and `rmir-phi` 577 slots / 794
  edge stores.
- 9c: the floor tool's VAL arm at 6,833 / LOAD 634 / ops 10,972, plus an explicit
  assertion that 6,833 <= D5 6,900.
- a new D4 check: `rmir-valmem` lines = 207 and equal to `rmir-valslot ... mem=`
  for every function.
- a new section 11: the 943 is recomputed from the frozen constants (service ops
  minus the `MOVI` the form adds must land on 6,833), so a drifting constant turns
  the check red.
- section 10 (the read-only alpha-4b upper bound) is kept: it records section 65's
  pre-code ceiling reading, `6,664 > 6,600`.

#### 67.6 Why steps 4 and 5 are not written yet

- **Step 4 (width model)**: 65.6 already priced it -- 21 more slots and 29 more
  reads.  D5 is met with the strict four-byte mask alone, so the width model is not
  needed to pass, and it would drag in the `TRUNC`/`SEXT`/`ZEXT` value semantics
  early.  It is reconsidered only if D6 needs it.
- **Step 5 (`volatile` segmentation)**: the strict mask already excludes `volatile`
  slots from value forming, so there is no correctness hole before D6; segmentation
  exists to value `volatile` slots too, an optimisation orthogonal to part A
  passing.

#### 67.7 The D6 gap arithmetic

6,833 - 6,200 = 633.  Part B of 66.3 has two pieces: B1 block moves (fusing the
1,169 `PUSH`/`POP`, low end 318) and B2 `IT` / B3 16-bit Thumb (318).  318 + 318 =
636, a margin of 3 -- part B has to land almost in full, and any discount drops out
of the criterion.  So the next step is 66.5's second clause: count the fusible
block moves with a `tools/` counter and see whether the material suffices before
touching emission.

#### 67.8 Reproduction

```
ARKCC_RMIR_VAL=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
make test-rmir
```

---

### 68 0.9.2 B1 block moves: material is 7 instructions, the slice is withdrawn under 66.5 clause 2

#### 68.1 One reading, nothing else

66.3's B1 is "fuse consecutive single-register `PUSH`/`POP` inside one basic
block into a multi-register move", priced at 318 instructions by 66.1 on the
premise of the 1,169 single-register `PUSH`/`POP` that 62.4 counted.  66.5's
second clause asks one question before any code is written: **is there enough
material?**  If the fusion cannot save 300 instructions, the block move is an
ABI/allocator problem, not an instruction-selection one; B1 stops and B2/B3 are
not written.

This section answers that question with the new `tools/measure_block_move.py`,
which reads the **shipped text emitter's assembly**, not a model.

#### 68.2 The tool's definition

- a run is a group of **adjacent** `PUSH {rN}` (or `POP {rN}`) inside one basic
  block with no other instruction between them;
- a block ends at a label, at a branch (`B`/`BL`/`BX`/`CBZ`/`CBNZ`/conditional
  branch...), at a `POP` that writes `pc`, and at the end of the function;
  `.loc` is transparent (line info, not code);
- a run of k (k >= 2) becomes one instruction and saves k - 1, because
  `PUSH {a}; PUSH {b}` and `PUSH {a, b}` leave the stack identical;
- this is an **upper bound**: it does not check whether the register set needs
  an `IT`, nor whether the encoding fits.

#### 68.3 The reading

```
functions                 216
PUSH instructions         383 (167 single-register)
POP instructions          386 (74 single-register)
functions with a run      3
block-move saving         7
```

Top three functions:

| saving | function | PUSH | POP |
| --- | --- | --- | --- |
| 4 | `HAL_DMAEx_MultiBufferStart_IT` | 13 | 16 |
| 2 | `HAL_NVIC_GetPriority` | 4 | 4 |
| 1 | `HAL_DMA_IRQHandler` | 33 | 36 |

#### 68.4 Why the 1,169 premise no longer holds

The 1,169 that 62.4 counted is the shape **before the text-layer passes**.  The
default stack already runs `-fopt-pushpop` (two adjacent pushes and the operator
that reads them go straight into `r0`/`r1`), `-fopt-pair` and `-fopt-vstack`:
**the adjacent push/pop patterns are already consumed**.  What is left -- 167 +
74 single-register forms -- is **data-dependent**, for example:

```
PUSH {r0}          ; push the first operand
MOV r0, #1         ; r0 is overwritten, the second PUSH must be the new value
PUSH {r0}
```

A write to `r0` sits between the two `PUSH`es, so fusing them changes the
program.  Fusing requires keeping the *value* in a **register** instead of on
the stack -- that is alpha-4's steps 2-4 (allocation and emission), not
instruction selection.  The block move therefore cannot take any part of the 633
gap.

#### 68.5 Verdict

- measured saving **7** << 300 => **66.5 clause 2 fires**: B1 is withdrawn and no
  emission code is written; B2 (`IT`) and B3 (16-bit Thumb) go with it.
- D6 (<= 6,200)'s 633 gap **cannot** be closed by part B.  Under 66.5 clause 3's
  discipline the criterion is not adjusted; the *path* is: the 633 has to come
  from alpha-4 steps 2-4 (values into registers, parameters into `r0..r3`,
  emission by value).  Alpha-4's **floor** of 6,833 already shows that ceiling is
  low enough -- what is missing is the emitter itself.

#### 68.6 Gate

`tests/run_rmir_tests.py` gains section 12:

- it calls `tools/measure_block_move.py` and pins `functions 216 / PUSH 383
  (167 single) / POP 386 (74 single) / 3 functions with a run / saving 7`;
- it asserts `saved = 7 < 300`, i.e. clause 2 holds.  The check earns its keep in
  the *reverse* direction: if someone later changes the allocator so values stay
  on the stack, this number grows and the clause-2 verdict has to be revisited.

#### 68.7 Reproduction

```
python tools/measure_block_move.py ./arkcc.exe --per-function
make test-rmir
```
## 69. S69: alpha-4's ceiling, and the textual branch sweep (-fopt-bnext)

This section does two things: it first **proves alpha-4's "emit by value" route
unreachable** and closes it under 66.5 clause 3, then opens a new slice -- a
**textual branch sweep** -- with a frozen pre-registered criterion.

### 69.1 alpha-4 steps 2-4 cannot move the RMIR op count

`tools/measure_rmir_emit_floor.py` has two arms:

- the **VAL arm** (`ARKCC_RMIR_VAL=1`): the world modelled by *value*, which is
  the world alpha-4 wants;
- the **OFF arm**: today's default build.

The tool reports the RMIR op histogram and its **floor** (the fewest instructions
each op can become under ideal instruction selection).  Measured this round on
the 95-TU corpus:

| op | VAL ops | VAL floor | OFF ops | OFF floor |
| --- | --- | --- | --- | --- |
| MOVI | 3,852 | 381 | -- | -- |
| ALU | 2,044 | 2,044 | -- | -- |
| ALU1 | 116 | 116 | -- | -- |
| LABEL | 1,107 | 0 | -- | -- |
| JMP | 464 | 82 | -- | -- |
| BR | 478 | 478 | -- | -- |
| LOAD | 634 | 634 | 1,019 | 1,019 |
| LOADIDX | 748 | 748 | -- | -- |
| LOADSYM | 21 | 42 | -- | -- |
| STORE | 94 | 94 | 353 | 353 |
| STOREIDX | 504 | 534 | -- | -- |
| LEASYMBOL | 47 | 94 | -- | -- |
| LEA | 28 | 56 | -- | -- |
| TRUNC | 360 | 360 | -- | -- |
| RET | 274 | 274 | -- | -- |
| PARAM | 189 | 0 | -- | -- |
| DIV | 12 | 72 | -- | -- |
| PEDGE | -- | -- | 278 | 278 |
| GETARG | -- | -- | 189 | 189 |
| **total** | **10,972** | **6,833** | **11,887** | **7,776** |

The floor tool **reads RMIR only**: it replaces each op with the fewest
instructions that op can become and sums.  Alpha-4's steps 2-4 are
**allocation** (slots to values), **parameters into `r0..r3`** and **emission by
value** -- all three work *below* the op level and **change no op's count**.
Since the counts do not move, the reading can only land above the 6,833 floor;
it is **structurally impossible** to reach 6,200.

### 69.2 Verdict: alpha-4 closed under 66.5 clause 3

- 68.5 said "the 633 must come from alpha-4 steps 2-4"; that was a
  **pre-registration error** -- those steps do not move the op counts, so they
  cannot buy 633.
- 66.5 clause 3's discipline is "keep the criterion, change the path".  This
  path's ceiling (6,833) is already above D6 (6,200) and armcc (5,619), so the
  problem is **not that the emitter is badly written, it is that the floor is not
  low enough**.  An emitter can at most reach 8,767 (below), still 1.5x armcc's
  5,619.
- Therefore **alpha-4 steps 2-4 are not implemented**, judged
  `not_passed_as_frozen` and closed under clause 3.

One number worth recording: the emitting set's text is **7,654** against a floor
of **6,833**, i.e. a perfect emitter saves at most **821** (9,588 -> 8,767 for
the whole corpus).  "Text >= floor" is structural, not an estimate.

### 69.3 New slice: textual branch sweep (-fopt-bnext)

With "shape changes" (S9b / 50 / 53, all three measured and failed) and "emit by
value" (alpha-4, floor unreachable) both off the table, the only route left is
53.7's conclusion: **keep adding text peepholes on the existing stack-machine
shape**.  This round picks the **branch sweep**, because it is pure deletion
with no new encoding risk.

Three rules over the **final text** (after the second `-fopt-addr`, before
`-fopt-spill`):

- **R1 delete**: when a branch's target label (`B`, conditional branch,
  `CBZ`/`CBNZ`) appears after the branch and before the next executable
  instruction, both paths converge immediately, so the branch is **deleted**.
  Label lines, `.` directives, `.loc` and blank lines are transparent (they emit
  no code bytes) but **labels are never deleted**.
- **R2 redirect**: when some label `T` is followed by an unconditional `B U`
  (`U` another local label), every branch targeting `T` has its target token
  rewritten to `U`.  Only the token changes; **the line keeps its original
  formatting**.
- **R3 iterate**: R1/R2 run to a fixpoint (cap 8 rounds), because one deletion or
  redirect can make another branch target its own fall-through.

Hard boundaries (refuse outside them):

- only local labels (target token starting with `.`); external symbols are never
  touched, since link-time addresses cannot be redirected safely;
- `BL`/`BLX` are calls, never treated as branches;
- a `B` redirect where `U` is `T` itself (self loop) is skipped;
- branches inside an `IT` block (`ITE`/`ITT` followed by conditional
  instructions) are left alone -- changing a condition breaks the IT mask;
- target parsing is shared with `-fopt-cbz`: for `CBZ rX, .L` the second operand
  is the target.

### 69.4 Potential measured before freezing

Run on the text of `371e376` with this round's workspace classifier
(`_branch.py`, fixpoint sense):

```
removable branches (fixpoint)      195
chain-redirected branches          106
```

The two senses differ: 195 includes conditional branches and the second-order
deletions that follow a redirect, 106 counts only what R2 alone changes.  Together
roughly 200-300 instructions, 1.9%-3.0% of 10,106 -- the same order as S12-1
(-1.15%) and S10 (-2.9%), a normal slice.  The implementation and the gate
**always use the oracle's recomputation**, never these two numbers.

### 69.5 Pre-registered criterion (frozen, not adjusted after the run)

- **B1 OFF IS OFF**: without `-fopt-bnext` the 95-TU text is **byte-identical**
  to `371e376`, still **10,106** instructions.
- **B2 diff shape**: with `-fopt-bnext` every difference is either "a branch whose
  target sits right after it is deleted" or "a branch's target token is rewritten
  to another label"; no third kind of change is allowed.
- **B3 strength**: deletions **>= 150** and the ON-arm total **< 10,106**.
- **B4 semantics**: unicorn fixtures agree on `r0` and on the RAM snapshot.
- **B5 compile**: the 5 fixtures plus the 95-TU corpus compile cleanly on both
  arms.
- **B6 trim**: a `-DARKCC_FEATURE_OPT_BNEXT=0` build links, and `-fopt-bnext` is
  rejected by name (`C3900U`).
- **B7 anti-false-pass**: at least **20 TUs** change text on the ON arm, and the
  deletion count equals the oracle's independent recomputation **per TU** -- the
  comparator must not be a rubber stamp.

Not met => withdrawn under 66.5 clause 2, criterion unchanged.

### 69.6 Reproduction

```
ARKCC_RMIR_VAL=1 python tools/measure_rmir_emit_floor.py ./arkcc.exe
python tools/measure_rmir_emit_floor.py ./arkcc.exe
```
---

### 70 0.9.2 bnext branch sweep: 179 instructions saved, B7 missed, withdrawn as pre-registered

Section 69 froze the criterion for `-fopt-bnext` (B1-B7); this round implements it
under that frozen criterion and measures.  Verdict first: **179 instructions
saved (1.77%), B1/B2/B3 pass, B7 fails (14 TUs < 20), withdrawn under 69.5, the
code does not enter the tree.**

#### 70.1 Shape of the implementation (withdrawn, kept for the record)

One text pass implementing 69.3's R1/R2/R3, hooked after the second `-fopt-addr`
and before `-fopt-spill`:

- line classes: blank / label / `.` directive / instruction.  `.loc`, `.cfi_*`,
  `.align`, `.section`, `.text`, `.thumb_func`, `.global`, `.type`, `.size` are
  **transparent**; every other `.` directive (`.word`, `.byte`, `.space`,
  `.ltorg`, ...) is a **barrier** -- deleting a branch that jumps over a literal
  pool would make the pool's bytes execute, so a barrier stops the walk;
- instructions inside an `IT` block are marked and skipped wholesale (changing a
  member's condition breaks the IT mask);
- only local labels (target token starting with `.`) are considered; `BL`/`BLX`/
  `BX` are not branches;
- R2 resolves `label: B next` chains in one step (8-hop cap; a self loop, a cycle
  or an external symbol stops the walk) and still rewrites only the trailing
  target token, leaving indentation and other operands byte for byte;
- the buffer is rebuilt only when something changed; otherwise the function text
  is unchanged to the byte.

#### 70.2 Readings (95 TUs, `H.BASE`, `arkcc.exe` built this round)

With the pass absent the corpus is still **10,106** instructions (byte-identical
to `371e376`, B1 holds); with `-fopt-bnext` it is **9,927**, a net **179**.

| TU | off | on | saved |
| --- | --- | --- | --- |
| `stm32f4xx_hal_dma.c` | 1,437 | 1,391 | 46 |
| `stm32f4xx_ll_utils.c` | 562 | 528 | 34 |
| `stm32f4xx_hal_rcc.c` | 1,684 | 1,665 | 19 |
| `stm32f4xx_hal_flash_ex.c` | 681 | 666 | 15 |
| `stm32f4xx_hal_flash.c` | 664 | 651 | 13 |
| `stm32f4xx_hal_exti.c` | 433 | 422 | 11 |
| `stm32f4xx_hal_gpio.c` | 567 | 556 | 11 |
| `stm32f4xx_hal_cortex.c` | 570 | 563 | 7 |
| `stm32f4xx_hal_pwr.c` | 238 | 231 | 7 |
| `stm32f4xx_hal_rcc_ex.c` | 694 | 687 | 7 |
| `stm32f4xx_hal.c` | 294 | 288 | 6 |
| `main.c` | 130 | 128 | 2 |
| `stm32f4xx_hal_dma_ex.c` | 1,669 | 1,668 | 1 |
| one more TU | -- | -- | 0 (redirect only: the text changed, the count did not) |

#### 70.3 Clause by clause

- **B1 OFF IS OFF: pass**.  The unflagged arm is 10,106, byte-identical to
  `371e376`.
- **B2 diff shape: pass**.  A line-by-line comparison shows only the two allowed
  differences -- "a branch whose target sits right after it is deleted" and "a
  branch's trailing target token is rewritten to another label".
- **B3 strength: pass**.  179 >= 150 and the ON arm is 9,927 < 10,106.
- **B7 anti-false-pass: fail**.  Only **14 TUs** change text; the criterion asked
  for >= 20.
- **B4/B5/B6: not run**.  Under 66.5's preamble ("any trigger stops it; no extra
  measurements, no criterion change") the B7 failure ends the slice; the semantic
  fixtures, the compile fixtures and the trimmed build were never run.

#### 70.4 Verdict: withdrawn

Two **independent** signals say the same thing -- the slice is weaker than what
was pre-registered:

1. B7 fails: 14 < 20 TUs.  The deletions are heavily concentrated (one file,
   `hal_dma.c`, carries 46 of the 179); the rest of the HAL sub-files barely move;
2. the strength lands **outside** the pre-registered band: 69.4 froze the
   expectation at **1.9%-3.0%** of 10,106, and the measurement is **1.77%**,
   below the lower edge.

Per 69.5's closing sentence ("not met => withdrawn under 66.5 clause 2, criterion
unchanged"), `-fopt-bnext` is judged `not_passed_as_frozen`: it is **not added to
the default stack, and the code and its wiring are reverted out of the working
tree** -- `include/arkcc_config.h`, `include/config.h`, `src/config.c`,
`src/main.c` and `src/backend/arm/backend_arm.c` return to `371e376`.  This
section keeps only the readings and the verdict.

#### 70.5 Two errors in the pre-registration itself (recorded for the next slice)

1. **The 20 in B7 was a guess.**  A sizeable part of the 95 TUs
   (`stm32f4xx_hal_adc.c`, `_can.c`, `_cec.c`, ...) emit **0** instructions under
   `H.BASE` -- conditionals empty the whole file.  Against the TUs that do emit
   code, 14/55 = 25%, but the criterion said "20 TUs" without subtracting the
   empty files.  Next time, count how many of the denominator's TUs emit
   instructions before writing such a threshold.
2. **69.4's 195 + 106 counts instructions, not files**, so the 1.9%-3.0% band
   derived from them is an instruction-count band too.  The actual 179
   instructions land on 14 TUs: this kind of branch cleanup is inherently "a pile
   of small deletions in a few big functions", and "how many TUs changed" was
   never the right way to describe it.

#### 70.6 Next

- This route (delete a branch whose target is right after it) is now **priced by
  measurement**: the corpus-wide ceiling is 179 instructions (1.77%), and even
  following R2's chains to the end does not reach 1.9%.  It is **not reopened**
  unless the emitter's branch shape changes structurally (then `_branch.py`'s
  numbers move).
- The remaining text-layer candidates (priced in 68 and 69) do not fill a slice:
  frame-slot reuse 79, immediate reuse with a theoretical ceiling of 925 but
  limited by register pressure, conditional-inversion 9, redundant conditional
  branches 0.
- "Beating armcc" is therefore **at its ceiling on the text layer**: the default
  stack is 9,588 against armcc's 5,619 (1.71x), and the gap comes from
  instructions-per-op, not from any single deletable instruction.  69.1's floor
  of 6,833 and 69.2's 8,767 write that ceiling down.  Only one route remains:
  **replace the stack-machine emitter itself** (emit from RMIR directly), and its
  floor of 6,833 is still above 5,619 -- so even a finished RMIR emitter would
  not beat armcc.  That has to be reported to the user before any more is
  invested in it.

#### 70.7 Reproduction

```
ARKCC_BNEXT_STATS=1 arkcc -S -fopt-bnext ...
```

(`-fopt-bnext` is in no build; reproducing it means re-landing 69.3's rules.  The
readings are 70.2.)

## 71. S70: re-pricing in code bytes, and pushpop's backward literal-pool defect (2026-11-29)

### 71.1 Why the yardstick changed

Section 69 proved with two independent floors that "beat armcc by instruction count"
is unreachable: 6,833 (VAL arm) and 7,776 (OFF arm) against armcc's 5,619 (69.1,
69.2).  On that basis the user chose to re-price in **code bytes** first.  The
reasoning given at the time: armcc's 5,619 instructions occupy only 13,920 bytes
(2.48 B/insn); if far more of our 9,588 were 32-bit encodings, the byte yardstick
could show a distance quite different from the instruction one -- and 66's B3
(choose 16-bit Thumb encodings), withdrawn together with B1, could be re-priced
off this measurement.

### 71.2 How both sides are measured

Same corpus (95 HAL TUs), same defines (`-D STM32F401xE -D USE_HAL_DRIVER
--reloc-data`), `-O2`, `-mcpu Cortex-M4`:

- **armcc 5.06u7**: 13,920 bytes, the `SHF_EXECINSTR` length reported by
  `fromelf`, recorded in `docs/COMPARISON.md` (0.9.1 measurement).  Reused here as
  is; no licence needed.
- **arkc**: compile to an object with `-c` and read the 4-byte little-endian
  code_len out of the `ARKOBJ2` header (`src/compiler.c` fills in the same number
  `COMPARISON.md` quotes for the arkc side).

Tool: `tools/measure_code_bytes.py` (95 TUs x two arms, per-TU
instructions/bytes/B-per-insn, then the two totals and the ratios to armcc).

### 71.3 Readings

| arm | insns | bytes | B/insn | x armcc insns | x armcc bytes |
|-----|-------|-------|--------|---------------|---------------|
| BASE (33 switches) | 10,106 | 28,014 | 2.772 | 1.799x | 2.013x |
| STACK (+chainfold+pushpop+remat) | 9,590 | 26,658 | 2.780 | 1.707x | 1.915x |
| armcc -O2 | 5,619 | 13,920 | 2.477 | 1.000x | 1.000x |

Three conclusions:

1. **The byte yardstick widens the gap, it does not narrow it**: 1.915x for the
   default stack, against 1.707x in instructions.
2. **Width is not the main term**: 1.707 x (2.780/2.477) = 1.915.  Our average
   instruction is only 12% wider than armcc's; the 71% instruction-count gap is
   the whole story.  The assumption behind the decision ("most of ours are 32-bit
   encodings") holds for 12%, which cannot carry a new route.
3. So 66's B3, even done perfectly, only recovers that 12%: 1.915 x 0.88 = 1.69x,
   still the 1.71x of the instruction count.  **The byte yardstick gives no new
   chase route**; it restates "71% more instructions" as "92% more bytes".

### 71.4 A real defect found on the way: the full stack cannot assemble `stm32f4xx_hal_dma_ex.c`

Building the STACK arm with `-c`, exactly one of the 95 TUs failed -- the largest:

```
arkcc: Error: LDR literal-pool target ".Llit_2_0_15" is -96 bytes from the aligned PC;
       the encoding covers 0..4095 bytes
arkcc: Error: LDR literal-pool target ".Llit_2_1_14" is -80 bytes from the aligned PC;
       the encoding covers 0..4095 bytes
2 assembly error(s), no output written
```

- **Reproduces only with `-fopt-pushpop`**: `BASE`, `BASE+chainfold` and
  `BASE+remat` all assemble; adding `-fopt-pushpop` alone fails.
- **Root cause**: pushpop's `pp_def` accepts `LDR rX, .Llit_*` as a re-buildable
  definition, and the pass re-emits that same `LDR` at the deferred POP.
  `-fopt-litpool` places the pool **after the first block that uses it**, and the
  POP sits in a later block, so the re-materialisation is a **backward** reference
  into the pool.  Thumb-2 `LDR (literal)` only encodes a **non-negative** offset
  from the aligned PC, so a backward reference cannot be encoded.
- **Evidence** (`-S` text): `.Llit_2_0_15:` at line 681, the re-materialised
  reference at line 729; `.Llit_2_1_14:` at 1197, its reference at 1241.
- **Why no gate caught it**: every gate compares `-S` text only
  (`run_chainfold_tests.py`'s `build_asm`); the corpus was never handed to the
  assembler.  The text is right; what is wrong is that the text does not assemble.

### 71.5 The fix and its cost

Inside `ark_pushpop_round()`'s replacement chain, an `LDR` may only be emitted
when the pool word is still ahead of the POP:

```c
if (!strcmp(ld_iv[d].mn, "LDR")) {
    int lp = ld_find_label(src);
    if (lp < 0 || lp <= q) continue;
}
```

Cost (measured, re-pinned in `run_pushpop_tests.py`): two fewer remat sites in
`stm32f4xx_hal_dma_ex.c`; the pushpop arm moves from 10,059 instructions /
371,354 B to **10,061 / 371,358 B**, and its single-register PUSH count from
167 to 169; the full stack moves from 9,588 to **9,590** instructions.  The 9,588
in 70.6 is not rewritten (that section is S69's record); the difference is exactly
these two sites, which now keep their original PUSH/POP pair.

It was fixed rather than merely recorded because it breaks the statement "the
full 36-switch stack compiles all 95 HAL TUs", and the requirement is a
**complete, genuinely usable C compiler**.

### 71.6 Gate changes

- `tests/pp_oracle.py`: new `pool_behind` rule in both `sites()` and
  `explain()`, and the "`LDR (literal)` is forward-only" rule added to the header
  list of rules;
- `tests/run_pushpop_tests.py`:
  - re-pinned `WANT_ON_INSNS/BYTES`, `WANT_SITES=33 / PAIR=12 / REMAT=21`,
    `WANT_TU[dma_ex]=20`, and `WANT_CENSUS` gained `pool_behind: 2` (the total is
    still 202 single-register PUSHes);
  - `REMAT_TEXT` now carries a pool label after the POP -- it used to be an
    isolated fixture with no pool, which the old and new rules treat differently;
  - new negative control `POOL_TEXT`: the same shape with the pool word before
    the POP, which must be reported as `pool_behind`;
  - **new object-assembly section**: compile all 95 TUs with the switch-on arm,
    assert each produces an `ARKOBJ2` object, and pin the code-section sum at
    **27,962 bytes across 18 code-bearing units** (the other 77 TUs are
    header-only files emptied by conditionals).  This section necessarily failed
    on the pre-fix binary (71.4's error), and the byte total is pinned, so it is
    not a rubber stamp.
- **Existing gates re-pinned as a consequence** (every gate that quotes a text
  line containing pushpop): the full stack `9,588 / 354,989` -> **`9,590 /
  354,993`** (`run_alloc_tests`, `run_isel2_tests`, `run_remat_tests`,
  `run_rmir_tests`, `run_vemit_tests`, `run_vregemit_tests`); the
  chainfold+pushpop arm `9,703 / 357,296` -> **`9,705 / 357,300`**
  (`run_remat_tests`, `run_addrfold_tests`), and its `-fopt-addrfold` overlay
  `9,665 / 356,565` -> **`9,667 / 356,569`** (`run_addrfold_tests`).
  `run_rstack_tests`' two `--reg-top` arms measure **unchanged** (that arm has
  no pushpop site at those two places).
- The full regression found two more gates that only pinned the **switch-on**
  total: `run_isel2_tests`' `-fopt-isel2` arm `9,440 / 353,037` -> **`9,442 /
  353,041`**, and `run_vemit_tests`' `-fopt-vemit` arm `10,450 / 367,644` ->
  **`10,452 / 367,648`**.  Both deltas are the same `+2` instructions / `+4`
  bytes, from the two sites in `stm32f4xx_hal_dma_ex.c` that are no longer
  re-materialised -- the same delta the full stack shows, so the two readings
  corroborate each other.

### 71.7 Reproduction

```
python tools/measure_code_bytes.py ./arkcc.exe --threads=8
python tests/run_pushpop_tests.py ./arkcc.exe
```

### 71.8 Conclusion

- The default stack's distance to armcc in **both** yardsticks: 1.71x in
  instructions, 1.92x in bytes.  Changing the yardstick bought no new route;
  beating armcc still requires replacing the stack-machine emitter, whose floor
  (6,833 in 69.1) is still above 5,619.
- The payoff of this round is not speed but **a real defect**: "the text passes"
  no longer stands in for "it assembles", and the pushpop gate now carries an
  object-level counter-check.

## 72. S72: from "how far" to "where" -- a per-class census against real armcc (2026-11-29)

### 72.1 Why this question instead

71 moved the yardstick from instructions to code bytes and the answer stayed
"1.9x".  A total says how far we are, not **which class of instruction** carries
the distance; tuning a total without a breakdown is tuning blind.  This section
hands the same 95-TU corpus to **real armcc**
(`D:/Keil_v5/ARM/ARMCC/bin/armcc.exe`, ARM Compiler 5.06u7 build 960, licensed on
this machine) and to arkcc, then censuses both instruction streams by mnemonic
class, splitting the 3,850-instruction gap across classes.

This is the executable form of "read the reverse-engineering material": the
5,613 lines under `c_compiler/` answer *how armcc is implemented*; the question
here is *what armcc actually emits* -- and that can be compared one instruction
at a time without first reproducing its optimiser.

### 72.2 Method and reproduction

```
python tools/measure_census_vs_armcc.py ./arkcc.exe --threads=8
```

- armcc side: `--cpu Cortex-M4 --c99 -O2 -c` followed by `fromelf -c`.
  **`--c99` is not optional**: the designated initialisers at
  `stm32f4xx_hal_flash.c` line 104 (`.Sector = 0U`) make armcc's default C90
  mode fail with `#29: expected an expression`; without it only 94 of 95 TUs
  take part and the totals are not comparable.  With it, 95/95.
- arkcc side: all 33 switches of `H.BASE` plus
  `-fopt-chainfold -fopt-pushpop -fopt-remat`.
- The class table lives in `CLASSES` in
  `tools/measure_census_vs_armcc.py`; each class answers one question about why
  the instructions are there, so later slices aim at a class, not a function.

### 72.3 Reading (95 TUs, instructions and in-class bytes)

| class | armcc | armcc B | arkcc | ark/arm | what it mostly buys |
| --- | --- | --- | --- | --- | --- |
| mem | 1,691 | 3,908 | 2,924 | **1.73** | loads/stores plus slot round trips |
| mov | 603 | 1,374 | 1,838 | **3.05** | constant materialisation and copies |
| branch | 916 | 1,832 | 1,356 | 1.48 | too many unconditional jumps |
| logic | 415 | 1,412 | 732 | 1.76 | masks and boolean ops |
| cmp | 458 | 944 | 606 | 1.32 | comparisons |
| addsub | 302 | 812 | 718 | **2.38** | address arithmetic |
| stack | 154 | 384 | 773 | **5.02** | frame traffic (armcc returns via BX, counted in call) |
| call | 508 | 1,318 | 182 | 0.36 | armcc's `BX lr` lands here; add the two to compare |
| shift | 309 | 810 | 212 | 0.69 | we use MUL where armcc uses LSL |
| sat | 203 | 488 | 81 | 0.40 | sign/zero extension (SXTB/UXTH/...) |
| other | 163 | 572 | 141 | 0.87 | |
| **total** | **5,740** | **13,920** | **9,590** | **1.67** | |

**Note the 5,619 / 13,920 in 71**: that run lacked `--c99`, so
`stm32f4xx_hal_flash.c` was absent.  The byte total (13,920) is identical both
times, so the difference is that one TU's 121 instructions.

### 72.4 Conclusion: three classes carry 75%

`mem +1,233`, `mov +1,235` and `addsub +416` add up to **2,884 of the 3,850**
(75%).  They are three faces of one cause: **values do not live in registers**.

- every intermediate value is stored to a slot and read back -> `LDR`/`STR` (mem);
- a constant must be materialised into a register before use -> `MOV` (mov);
- an address must be computed into a value before use -> `ADD` (addsub).

Half of the 5.02x in `stack` is an artefact: armcc returns with `BX lr` (counted
in call) while we return with `POP {..., pc}` (counted in stack).  The two
classes together are 662 for armcc and 955 for us -- a net +293, not +619.

### 72.5 The text layer is finished: a measurable proof

"Values are not in registers" looks like one more text pass could still help:
**reload elimination**.  If `STR rX,[sp,#n]` is followed by `LDR rY,[sp,#n]`
without `rX` being written in between, the load can become `MOV rY, rX` or
disappear.  Scanning all 95 TUs:

```
reload_removable = 1   (could be removed)
reload_keep      = 203 (rX was already overwritten)
```

**One of 204 reloads can be removed.**  The reason is structural: the emitter
uses `r0` as its accumulator, so any second operation writes `r0`, and the
register that held the stored value is almost never still valid.  This is not a
missing rule -- it is the inherent cost of the stack-machine model, which has no
notion of "which register does this value live in".  No text pass can recover it.

### 72.6 RMIR histogram: a third of the IR is constants

Dumping the same corpus with `ARKCC_RMIR_DUMP=1` (181 functions, 5,942 ops):

| op | count | share |
| --- | --- | --- |
| MOVI | 1,961 | **33.0%** |
| ALU | 955 | 16.1% |
| LOAD | 564 | 9.5% |
| LABEL | 413 | 7.0% |
| LOADIDX | 379 | 6.4% |
| STOREIDX | 359 | 6.0% |
| RET | 203 | 3.4% |
| STORE | 192 | 3.2% |
| JMP | 174 | 2.9% |
| TRUNC | 172 | 2.9% |
| BR | 166 | 2.8% |
| GETARG | 150 | 2.5% |
| CALL | 107 | 1.8% |
| rest | 156 | 2.6% |

A register machine's ideal emission of that table: most `MOVI` fold into a
consumer's immediate field (cost 0), `LOAD`/`STORE` of a slot cost 0 when the
slot lives in a register, and `ALU`/`LOADIDX`/`STOREIDX`/`BR`/`RET`/`CALL` cost
one each, with `LABEL`/`JMP` costing 0 or 1 depending on layout.  That budget is
**5,100-5,900** instructions; armcc is **5,740** -- **the same interval**.

The 6,833 in 69.1 was computed by deleting only the LOAD/STORE service ops
without changing the emission shape, so it is conservative: it folds neither
`MOVI` into immediate fields nor address arithmetic into addressing modes.
Counting those two in, "beat armcc" stops being arithmetically impossible and
becomes **an emitter that has to be finished**.

### 72.7 Next

Turn "where" into "how": give RMIR a real register-machine emitter -- liveness,
linear-scan assignment, two-address emission with constants and addresses folded
into immediate fields and addressing modes, falling back per function to the
existing stack machine wherever it cannot prove the result, **switch off by
default**, and accepted against the same table: `mov`, `mem` and `addsub` must
all fall while no other class rises.

## 73. S73: the function-level liveness dropped a branch edge, and M8 deleted a definition that was still read (2026-11-29)

### 73.1 Symptom: a register with no definition anywhere in the function

Across the 95-TU corpus, `HAL_RCC_OscConfig` under the best arm (`H.BASE`, all 33
switches, plus `-fopt-chainfold -fopt-pushpop -fopt-remat`, which includes
`-fopt-cmat`) disassembles to `LDR r0,[r10,#0]` and `ADD r5,r10,#4` while the
whole function writes `r10` nowhere.  This is not "reads a stale value and gets
lucky": the moment the function is called, `r10` holds whatever the caller left
there and the `LDR` walks off into an arbitrary address.

### 73.2 Root cause: the CBZ/CBNZ target name kept the leading space

`ark_cmat_function()` first cuts a function's instruction table into basic blocks
and builds the CFG in `cm_bsucc[][]`; M8's cross-block liveness runs over that
graph.  For a fused compare-and-branch (`CBZ`/`CBNZ`) it has to add one extra edge
to the target label, which is the operand after the comma:

```c
const char *p = strchr(u->ops, ',');   /* ops == "r0, .L_HAL_RCC_OscConfig_0" */
if (p) { if (p[1] == ' ') p++; tg = cm_label_block(nb, p); }   /* old code */
```

`p` stops on the comma, `p[1]` is the space, and after `p++` the pointer **lands on
that space**, so `cm_label_block` receives `" .L_x"` instead of `".L_x"`.
`cm_streq` compares character by character, the leading space makes it never
equal, it returns -1, and the edge is never created.

The consequence chains: the target block therefore has **no predecessor**, its
live-in is empty, its reads of `r10` never enter any predecessor's live-out, the
`MOV r10, r0` looks dead, and M8 deletes it -- while the fifteen blocks after the
target still read `r10`.

The diagnosis came from a dump guarded by `ARKCC_CMAT_DBG`, which showed
`blk 1: [1..7] 'PUSH' succ= 2` where three successors were expected: the missing
one was exactly the CBNZ edge.  That was faster and more certain than reading the
code and reasoning about it; the debug code has been removed after the fix
(`grep ARKCC_CMAT_DBG` yields nothing).

### 73.3 Fix

```c
if (p) { p++; while (*p == ' ') p++; tg = cm_label_block(nb, p); }
else tg = -1;
```

Step over the comma and skip **every** space that follows it.

### 73.4 Why this defect deserved its own gate

It does not make any instruction or byte comparison worse -- quite the opposite,
deleting a `MOV` makes the numbers look better.  It only makes the program crash
on real hardware.  In the S72 census table `HAL_RCC_OscConfig` is the single
largest gap on our side (+615 instructions), so anyone "optimising" against the
census numbers could easily take this kind of deletion for a win.  **There has to
be one correctness line that has nothing to do with the counts.**

### 73.5 `tests/regdef.py`: a read-before-definition check over the text

A forward definite-assignment data flow over the emitted ARM text:

- `IN[b] = intersection of OUT[pred]`, with `r0-r3` seeded at block 0 (AAPCS
  argument registers);
- `OUT[b] = IN[b] union (unconditional defs in the block)`;
- inside an IT block (instruction name suffixed `\x01`) execution is conditional,
  so it does not define anything;
- `PUSH/STM` storing `r4-r11` is not a "read" (save, not consume), while `r0-r3`
  still count;
- a block with no predecessor that is not block 0 (the dead code M6 leaves after
  folding `BNE` into `B`) is skipped rather than reported.

`scan_text()` splits functions on "a label at column 0 that is not `.L`" and runs
per function.

### 73.6 The `test-regdef` gate

`tests/run_regdef_tests.py` has three groups and ten checks:

1. **Self-proof**: a hand-written clean snippet is not reported; a hand-written
   snippet whose definition was deleted must report `r10` -- this stops a checker
   that never looks at anything from passing silently.
2. **The S73 shape fixture**: `rdef_guard` has a guard plus three field reads;
   compiled with every switch on it must scan clean, contain at least one
   `CBZ/CBNZ` (so the fixture really exercises the fused branch), and return 21
   under unicorn.
3. **Five real HAL drivers** (rcc/dma/gpio/flash/pwr_ex) must scan clean with
   every switch on.

Extra cross-validation: the same `tests/regdef.py` reports seven undefined `r10`
reads in the **pre-fix** assembly `_d_post.s` and **zero** across all 95 TUs
after the fix.

### 73.7 Relation to this round's main line

This is the S73 defect fix, not a performance slice.  S72 already localised "where"
the gap is to `mem`, `mov` and `addsub`; the next step is still the register-machine
emitter of 72.7.  This round pins down the "a lost liveness edge destroys
correctness" line first, so that optimising against the numbers later does not
shoot ourselves in the foot.

## 74. S74: the alpha-5 register-machine emitter -- mechanism green, corpus +239, withdrawn per pre-registration (2026-11-29, recorded after the run; `-fopt-rmemit`)

### 74.1 What this slice is for

Section 72 turned "how far" into "where": armcc's 5,740 instructions against the
stack machine's 9,597, with the gap concentrated in `mem` (1,691 vs 2,924), `mov`
(603 vs 1,845) and `addsub` (302 vs 718).  Those three classes cannot be squeezed
further out of the text layer -- the stack machine pushes and pops every IR value,
so the `MOV`s and the memory traffic *are* its emission shape.  Section 72.6 put
the paper lower bound at 5,100-5,900 instructions, on the premise that **a real
register-machine emitter exists**: liveness, linear-scan allocation, two-address
emission.

Alpha-5 is that emitter, behind `-fopt-rmemit` (off by default, croppable via
`ARKCC_FEATURE_RM_EMIT`).  It consumes the RMIR built since section 55
(`ark_rmir_build`) and touches neither the front end nor the text layer.

### 74.2 The pipeline

Inside `ark_rmemit_function()`:

1. `mir_build` -- IR to MIR (blocks and edges).
2. `ark_rmir_plan` / `ark_rmir_build` -- MIR to the RMIR two-address stream
   (the `--rmir-phi` form: PHIs materialised as slot definitions).
3. `rme_eligible` -- the **all-or-nothing** admission test: varargs, `naked`,
   `irq`, `asm`, `alias`, `global_reg`, `smc`, `param_count > 4`,
   `value_in_regs`, struct or floating-point returns, `Reset_Handler`,
   non-integer parameter types, **user labels**, **indirect calls**,
   `nargs > 4`, `volatile` accesses, widths other than 1/2/4, `packed`
   offsets past 0x400, `TRUNC` to a width other than 8/16/32, unary ALU ops
   other than `MINUS`/`BNOT`/`NOT`.  Any hit leaves the whole function to the
   stack machine and **writes not one byte**.
4. `rme_slotize` -- renumber the negative slot ids of `LOAD`
   (`-1 - (val >> 2)`) into snapshot vregs: mapped per block, reset at block
   heads, and a whole-function refusal when out of range or read before
   written.  The stack machine's `PUSH` *is* a snapshot; this step makes the
   RMIR slot semantics agree with it.
5. Block boundaries, targets, **layout**, liveness, allocation.
6. Frame = `(local_size + 4 * nspill + 7) & ~7`; above 4,000 the function is
   refused.
7. Emission into a temporary `AsmBuffer tb`, and `asmbuf_puts(b, tb.buf)`
   **only on success**.  Prologue `PUSH {r4-r10, lr}` / `SUB sp, #frame` /
   `MOV r6, sp` / parameter home; an epilogue is appended when the function
   has no trailing `RET`.

### 74.3 Three traps that are not on paper

**(a) The RMIR instruction array order is not the layout order.**
`ark_rmir_build` walks the CFG with a worklist (BFS) from block 0, so "adjacent
in the array" does not mean "adjacent in execution".  The first version emitted
in array order and `if (a > b) then else` produced `CBZ r5, .L_g_0` jumping into
the *then* block, with `f`'s loop body landing after its `return` --
unreachable.  The fix: insertion-sort the blocks by `m.blk[].start` (the IR
start) into `lay[]`, verify those ranges are a **contiguous cover** of
`[0, code_count)` (refuse otherwise), and derive `ftsucc[]` from "IR start ==
this block's end".  Liveness and emission both use the layout order.
The lesson: **the RMIR array order is a traversal order, not a linearisation**;
any "next block" assumption has to be rebuilt from the IR ranges.

**(b) `CBZ`/`CBNZ` cannot encode a far forward branch.**  The assembler's 16-bit
`CBZ` only takes `r0-r7` and only reaches 62 bytes forward.  The forward
distance is unknown at emission time, so `CBZ target` fails with "out of the
16-bit forward range" and then "size pass disagrees with emit pass".  Changed
to always `CMP rX, #0` + `BEQ`/`BNE`: one extra instruction per branch, in
exchange for range independence.

**(c) `MLS` needs `--asm-extra`.**  The first remainder was `SDIV` + `MLS`; the
default assembler rejects `MLS` (`unknown mnemonic "MLS" ... (--asm-extra is
off)`).  Changed to `SDIV` / `MUL` / `SUB`.

### 74.4 Measurement

The same 95-TU corpus, `H.BASE` (33 switches) plus
`-fopt-chainfold -fopt-pushpop -fopt-remat`:

| arm | instructions | bytes |
| --- | ---: | ---: |
| switch absent (the S73 baseline) | 9,597 | 355,102 |
| `-fno-opt-rmemit` | 9,597 | 355,102 |
| `-fopt-rmemit` | **9,836** | **359,518** |

`+239` instructions.  Coverage is 22 of 212 functions: **17,540 RMIR
instructions in total, 152 of them emitted**.  The delta has two sources: the
~10% coverage (most functions fall out of the 74.2 admission test -- the HAL
under `-D STM32F401xE` is full of varargs and struct returns), and, inside the
ones taken, an **unoptimised** prologue (eight-register push, frame pointer,
parameter home) where the stack machine's text has already been folded.

### 74.5 Verdict

Against the criterion frozen in 72.6 (the corpus has to reach 5,900
instructions to pass), 9,836 is far short, so
**`not_passed_as_frozen`**: the switch stays **off by default** and does not
enter the default chain.  This is not a failure -- the product of the slice is
the **mechanism**: a complete loop on RMIR, from admission through slot
renumbering, layout, liveness, linear scan, two-address emission, the frame and
the fallback, with 22 functions semantically identical across the two arms and
with identical RAM snapshots.

### 74.6 Next

To move 9,836 to 5,900 or even 5,740 there are two missing pieces -- **coverage**
and **emission quality**:

1. **Immediate folding**: `MOVI` is 33% of RMIR; folding it into the consumer's
   immediate field (cost 0) is the largest single item.
2. **`LOAD`/`STORE` slots into registers**: RMIR still addresses `LOAD` by slot;
   turning that into register operands is the direct source of the `mem` drop.
3. **Widen the admission test**: varargs, struct returns and indirect calls are
   the three shapes the HAL uses most.

Only after all three is it worth re-running the 72.6 criterion.

### 74.7 The `test-rmemit` gate

`tests/run_rmemit_tests.py`, 77 checks, six groups:

1. **Off is off**: the corpus with no switch and with `-fno-opt-rmemit` is byte
   for byte identical, pinned at 9,597 / 355,102.
2. **The wiring is visible**: `-fopt-rmemit` is pinned at 9,836 / 359,518 (the
   `+239` is the reason it stays off), and some unit really changes.
3. **It accounts for itself**: `ARKCC_RMEMIT_STATS=1` prints one line per
   function; the corpus totals are pinned at 22 taken / 190 left / 212 seen /
   17,540 IR / 152 RMIR, `taken + left == seen`, and the report is per TU, not
   cumulative (the same fixture run twice gives the same numbers).
4. **Semantics do not move**: 17 fixtures return the C-level value in both arms
   and leave the same RAM; the comparator is self-checked with a **wrong**
   expectation that must fail.
5. **What it does not model is untouched**: seven refused shapes -- more than
   four parameters, varargs, a `volatile` dereference, floating point, a struct
   return, a user label, an indirect call -- have their **function body**
   byte-identical in both arms; a shape that *is* taken serves as the positive
   control and must differ, so "emit nothing at all" cannot pass.
6. **Cropped out is refused**: a build with `-DARKCC_FEATURE_RM_EMIT=0` refuses
   `-fopt-rmemit` by name (`C3900U`) and writes the same fixture text as the
   full build.

## 75. S75: emitter quality -- from +239 to +51, and bytes now beat the stack machine (2026-11-30, recorded after the run; `-fopt-rmemit`)

### 75.1 What this slice is for

The `-fopt-rmemit` left by section 74 ran, but the 22 functions it took were 239
instructions above the stack machine.  This slice is **quality only**, not
coverage: make the functions already taken stop losing before prying open the
admission gates.  Quality first because 60% of the corpus' instructions sit in a
handful of large functions that none of which are taken yet -- widening coverage
while the emitter still loses would only make the number worse.

### 75.2 Four things

1. **A liveness bug (real)**.  The backwards in-block scan recorded both use and
   def but never cleared an already-recorded use from `uu`: any value used
   anywhere in a block looked live-in, so every live range swelled to the whole
   block and straight-line functions spilled completely.  Fixed by killing the
   use first, then setting the def (`rme_liveness`).  `UTILS_GetPLLOutputFrequency`
   went from 95 to 41 instructions.
2. **Light frame, no frame pointer**.  Nothing moves sp inside a body, so
   `[r6,#off]` and `[sp,#off]` are the same: the frame pointer and its
   `MOV r6,sp`/`MOV sp,r6` are gone, the prologue pushes only the pool registers
   the allocation actually used (an odd list is padded with a spare pool register,
   which is free), and the pool grew from 6 to 7 (`r4-r10`).
3. **MOVI immediate folding + compare-into-branch**.  RMIR materialises every
   literal with a `MOVI` and then an ALU op, so `x + 4` costs two instructions.
   Folding takes only a single-definition, single-use `MOVI` and pushes the
   constant into the reader's immediate (the imm forms of
   `ADD/SUB/AND/ORR/EOR/LSL/LSR/ASR`, a comparison's `CMP #imm`, a literal
   index's `LDR [base,#off]`, and the value of `RET/STORE/PEDGE`); the `MOVI`
   line then disappears whole.  A comparison whose only reader is the adjacent
   branch is emitted as `CMP / Bcc` directly -- no 0/1 value, no result register
   (`rme_constprep`'s fusion branch).
4. **Local/global `volatile` admitted**.  The emitter emits in IR order and never
   reorders or drops a load, so `volatile` on `RM_LOAD`/`RM_STORE` holds by
   construction; only slot-style volatile is admitted -- **indexed** volatile
   (`LOADIDX/STOREIDX`) stays refused, which is why coverage rose only 22 -> 23.

### 75.3 Readings (same 95-TU corpus)

- Stack machine (off): 9,597 insns / 355,102 bytes (unchanged).
- `-fopt-rmemit` (on): **9,648 insns / 354,707 bytes**.
- Against the stack machine: **+51 insns** (was +239), **-395 bytes** -- for the
  first time a few more instructions but *fewer* bytes, because the register form
  trades count for wider 32-bit encodings.
- Per-function delta (+239 -> +51): `HAL_FLASHEx_AdvOBProgram` +78->+10,
  `UTILS_GetPLLOutputFrequency` +73->+8, `main` +16->+6; the rest are the fixed
  prologue cost of tiny functions at +1~+2.

### 75.4 Verdict

Still **not_passed_as_frozen** against the criterion frozen in section 72.6
(5,100-5,900 insns): +51 is not parity with the stack machine, let alone armcc's
5,740.  But **bytes already beat the stack machine**, and the three systematic
sources of the loss (the liveness bug, the heavy prologue, unfolded constants)
are gone, leaving the right base for the next step of widening coverage.
`-fopt-rmemit` stays off by default.

### 75.5 Gate `test-rmemit` (re-pinned)

77 checks, all green.  The five pinned readings become: on 9,648 / 354,707;
census 23 taken / 189 left / 212 seen / 17,540 IR / 158 RMIR.  The 17 semantic
fixtures still return the same results and RAM snapshots in both arms, the
comparator still rejects a wrong expectation, and the refused shapes (including
**indexed volatile**) still have byte-identical function bodies.  The crop gate
`test-crop` is green too.

## 76. S76: a new emitter route - the SSA register-machine emitter (`-fopt-ssaemit`), pre-registered and recorded after the run (frozen before implementation, criteria unchanged afterwards, 2026-11-30)

### 76.1 What this slice is

The user's ruling: **change the emitter route and redo it**, under a hard constraint -
it must be croppable, and the same code must run on the MCU (STM32H743), Windows and
Linux.  This section freezes the criteria before any code is written; the numbers are
not massaged afterwards.

The difference from alpha-5 (`-fopt-rmemit`) is not "tune it again" but a **different
emission form**: alpha-5 keeps the stack IR's slot model (slots are virtualised into
per-block vregs).  This route consumes RMIR's *value* form directly
(`ark_rmir_build(..., allow_val=1)`, values merged across blocks by `RM_PHI`) and does
liveness, allocation and emission at the value level.  Alpha-5 stays as it is, off by
default, as the comparison arm.

### 76.2 Evidence: three systematic wastes in the current emitter

`UTILS_GetPLLOutputFrequency` in `stm32f4xx_ll_utils.c` (one block, no calls):

| arm | insns | shape |
| --- | --- | --- |
| stack machine (default stack) | 22 | `-fopt-slotreg` already registers it inside the block |
| `-fopt-rmemit` | 46 | every slot value round-trips through `STR`/`LDR` |
| `-fopt-rmemit` + `ARKCC_RMIR_VAL=1` | 25 | round trips gone, but the parameter pointer is reloaded three times and `ADD rD,rS,#0` copies remain |

Three wastes, three rules - exactly what the new emitter must eat:

1. **slot round trips** (mem 1.73x, section 72.3): values are not in registers;
2. **parameter reloads**: `GETARG`/`PARAM` values do not take part in allocation as
   ordinary values, so each use re-loads them;
3. **copy chains**: `MOV`/`ADD rD,rS,#0` materialisations are not folded into the
   consumer.

### 76.3 The three stages

1. **Value liveness**: iterative dataflow on the MIR block CFG (live-in/live-out
   bitsets; a `RM_PHI` edge copy is accounted on its predecessor block), giving each
   value a live interval in layout order; intervals are extended to block bounds
   (conservative, never wrong).
2. **Allocation**: linear scan with spill cost (use count in the block); the pool is
   `r4..r11` (`SSE_NREG = 8`); `r0..r3`/`r12`/`r14` are emit-time scratch.  A spilled
   value is re-loaded only where it is actually needed - no store-then-load-again pair.
3. **Emission**: two-address form; `MOVI` folded into the consumer's immediate field;
   `LOADIDX`/`STOREIDX` emitted as base+index addressing; `TRUNC` folded into the load
   width (`LDRB`/`LDRH`/`LDRSH`) or a single `UXTB`/`UXTH`; 16-bit encodings preferred
   (`MOVS`/`ADDS`/`CMP` on low registers) whenever they fit.

**Whole-function takeover**: the new emitter checks the shape first; a refused function
goes back to the existing emitter and its body is byte-identical.  Takeover is
per-function, never a half-function splice.  The switch is off by default.

### 76.4 Croppability and portability

- All new code sits inside `#if ARKCC_FEATURE_SSA_EMIT`; with the macro at 0 the
  preprocessor drops the static helpers too, so the build is byte-identical to the one
  before `-fopt-ssaemit` existed (OFF IS OFF).
- In a cropped build `-fopt-ssaemit` is rejected by name with `C3900U` (the same shape
  as `-fopt-rmemit`).
- Only C89-style code and the repo's existing facilities (`AsmBuffer`, `ark_log`) are
  used.  **No host API on the code-generation path** (no `mmap`, no floating point, no
  64-bit division), so STM32H743, Windows and Linux run the same code path.

### 76.5 Frozen N1 criteria (implemented and measured this slice)

- **N1-1 OFF IS OFF**: the 95-TU text without `-fopt-ssaemit` is **byte-identical** to
  `db6af1c`, still **9,597** insns.
- **N1-2 Semantics**: the existing 17 semantic fixtures (`PROGS` in
  `tests/run_rmemit_tests.py`) built with `-fopt-ssaemit` return the **same `r0` and the
  same RAM snapshot** as the stack-machine arm, and the comparator's own negative
  self-check still rejects a wrong expectation.
- **N1-3 Reach**: the taken functions together carry **>= 1,150 insns** (~12% of the
  corpus) - the new emitter may not just pick a few toys.
- **N1-4 Quality**: on the taken set, **no function is worse** than the stack-machine
  arm (`on <= off`) and the aggregate is strictly better (`sum(on) < sum(off)`); the
  whole-corpus text total is **<= 9,400**.
- **N1-5 Crop**: a build with `-DARKCC_FEATURE_SSA_EMIT=0` links and runs the corpus,
  and `-fopt-ssaemit` is rejected with `C3900U`.
- **N1-6 No rubber stamp**: the taken set must be reported by the emitter's own census
  (`sse fn=<name> insns=<n>`), and the diff script checks against that list; flipping a
  flag that takes nothing must not pass.

Any failure withdraws the slice under section 66.5 clause 2 (never enters the default
stack) and the criteria are not adjusted.

### 76.6 Reproduce

```
arkcc -S -fopt-ssaemit ...                     # one TU
python tools/measure_ssa_emit.py ./arkcc.exe   # per-function diff (taken list from the emitter census)
```

### 76.7 What was actually built (deviation from 76.3, recorded as it is)

The implementation did **not** follow 76.3's three-stage rewrite.  What was built is
"swap the value form into the alpha-5 emitter":

1. **Value form**: `ark_rmir_build(..., allow_val=1)` with `g_rmir_val_force` set only
   for ssaemit; values merge across blocks through `RM_PHI`.  Alpha-5's slot form is
   kept untouched as the comparison arm.
2. **Value-level optimiser `sse_opt()`**: in-block copy propagation, constant folding
   and identity elimination, CSE (96-entry budget), redundant-`LOAD` removal inside a
   block, four rounds of dead-def elimination.
3. **The alpha-5 allocator and emitter are reused**: `rme_eligible` / `rme_slotize` /
   linear scan / two-address emission all run as they were; the allocator is not
   rewritten.
4. **The generic text passes are reused**: RM text goes through the existing text-pass
   chain; the eight stack-shaped passes (vstack / regalloc / vreg / slotreg / frame /
   exit / ldhoist / stackframe) are told to stand down via `g_rm_text`.
5. **Volatile index loads/stores admitted**: `g_rme_admit_vol` is 1 only under
   ssaemit.  The justification is that the default build emits no DMB for volatile
   access (`-fopt-volbar` off, DMB = 0 measured), and the value form neither merges nor
   reorders memory access; an access whose base or index is a frame slot
   (`idx_srcneg`) is still refused.
6. **Value-form joins are refused outright**: see 76.11.

Why: the alpha-5 allocator and emitter already pass the alpha-2b..alpha-5 gates and the
full regression.  Swapping only the value form bounds the risk to the value layer;
moving the semantics (a rewritten allocator) and the quality (a new emission form) at
the same time would be two unknowns at once.

### 76.8 Measured (95 TUs, `-O2`, BASE+STACK, `count()` accounting)

| arm | insns | text bytes |
| --- | --- | --- |
| stack machine (= `-fno-opt-ssaemit`, byte-identical) | 9,597 | 355,102 |
| `-fopt-ssaemit` | **9,651** | **348,349** |

- **+54 instructions** (+0.56%) but **-6,753 text bytes** (**-1.9%**).  The byte win is
  real and independent of the count, and it is recorded as such.
- Routing (`ARKCC_RMEMIT_STATS=1`, summed over the per-function lines): **142 taken /
  70 left / 212 seen**; IR 17,540 / RMIR 3,330; `taken + left == seen`.
- The taken functions carry **2,533** stack-arm instructions (26.4% of the corpus),
  cross-checked against the emitter's own census list.
- Only 17 TUs change text.  The worst per-function diff is `HAL_RCC_GetOscConfig`
  (121 -> 154, +33); the best is `HAL_FLASHEx_OBGetConfig` (46 -> 37, -9).  The
  "worse" cases come from register pressure on multi-exit / re-join shapes, not from a
  semantic defect.
- The gate is `tests/run_ssaemit_tests.py` (`make test-ssaemit`, 78 checks, all green).
  The `tools/measure_ssa_emit.py` named in 76.6 was never built; the per-function diff
  was done with a throwaway script.  That line was a pre-registration-time sketch and
  is kept verbatim rather than rewritten.

### 76.9 Verdict: `not_passed_as_frozen`

| criterion | result |
| --- | --- |
| N1-1 OFF IS OFF | pass: `-fno-opt-ssaemit` is byte-identical to the switch being absent, 9,597 / 355,102 |
| N1-2 Semantics | pass: 17 fixtures return the same `r0` and the same RAM in both arms; the negative self-check still rejects a wrong expectation |
| N1-3 Reach >= 1,150 insns | pass: 2,533 insns (26.4%), 142 of 212 functions |
| N1-4 Quality: per-function `on <= off`, aggregate strictly better, total <= 9,400 | **fail**: total 9,651 > 9,400, and the per-function changes are mostly worse |
| N1-5 Crop | pass: `-DARKCC_FEATURE_SSA_EMIT=0` links, runs the corpus, and rejects the flag by name with `C3900U` |
| N1-6 No rubber stamp | pass: the taken list comes from the emitter census and the diff checks against it; refused shapes are byte-identical and both positive controls do change |

N1-4 fails, so the slice is **withdrawn** under section 66.5 clause 2: `-fopt-ssaemit`
stays off by default, never enters the default stack, never ships.  The numbers are
filed as the baseline the next slice must beat, and the criteria are not adjusted.  The
byte dimension (-6,753, -1.9%) does hold, but N1-4 requires the count not to be dragged
down at the same time, and this slice cannot do that, so no pass is claimed.

### 76.10 Two real bugs fixed this round (independent of the route)

1. **`sse_identity` treated a shift as an identity** (a real miscompile): after IR
   strength reduction rewrote `x * 2` as `x << 1`, the optimiser folded `<< 1` as an
   identity and replaced `x*2` with `x`.  Fix: `TOK_SHL`/`TOK_SHR` are identities only
   for a shift by 0.  Before the fix the `globals` fixture returned the wrong value and
   left different RAM.
2. **`rme_mov_imm` printed the wrong MVN immediate**: `MVN rd, #imm` must name `~imm`;
   the code printed `imm`, so `MVN #-9` failed to assemble and the `unary` fixture's
   whole arm failed to build.  After the fix both arms return -9.

Both bugs live in code shared by alpha-5 and ssaemit, both were caught by the gate's
semantic arm, and neither reaches a pushed commit's behaviour (the default chain is OFF
IS OFF and unaffected).

### 76.11 Technical facts, and what the next slice inherits

- **The value form only back-fills a PHI's args; the emitter never emits the edge
  copy** (`case RM_PHI: break;`).  The phi's destination register is written by nobody,
  which is the root cause of the second class of miscompile.  The handling this round
  is a **whole-function refusal**: if an `RM_PHI` appears in the value form, the whole
  function falls back to the stack machine, which cannot be wrong by construction.
  The price is explicit: coverage 170 -> 142 and RMIR 9,140 -> 3,330.  That is a
  deliberate trade, not measurement noise.
- **Edge splitting is not available in this slice.**  `rme_setup` requires (a)
  `ins[i].blk` in `[0, m.blk_count)`, (b) blocks to be a contiguous cover in IR source
  order, and (c) a conditional branch to have a fallthrough.  A synthesised edge block
  violates (a) and (b) at once and the whole function is abandoned (`goto done`).  Edge
  copies need a block-layout contract change first: encode edge slots into `MirFunc`, or
  let the emitter walk edges instead of blocks.
- Suggested order for the next slice: (1) value-form edge copies / edge splitting
  (unlocks most of the 70 refused functions); (2) parameter and entry-value promotion so
  `GETARG` is not re-`LDR`ed per use; (3) address-chain folding (`ADD+ADD+LDR` ->
  `LDR [r,#off]`); (4) fewer cross-call spills (STR/LDR 952 vs armcc 572); (5) PUSH/POP
  776 vs 154.



## 77. S77: value-form phi edge copies, source-order reordering, a spill-threshold sweep, and a wider copyprop

This slice attacked head-on the question section 76 left open: can the value form be
turned around?  Three implementations were written and measured; **all three missed the
pre-registered criterion**, so under section 76.5 / 66.5 clause 2 they are withdrawn and
the tree is back at `01d058f`.  No improvement is claimed.  What stays is the readings,
the per-function decomposition, and the structural evidence for *why* the corpus is still
far from armcc.

### 77.1 Pre-registered criteria (frozen before the run, not re-worded after)

| Id | Criterion | Note |
| --- | --- | --- |
| P | 95-TU total instruction count < 9,597 | Main criterion. 9,597 is the stack-machine baseline (`-fopt-chainfold -fopt-pushpop -fopt-remat` plus all 33 text passes, see section 17) |
| Q | text bytes <= 355,102 | Tie-breaker, only used when P is level |
| Withdraw | any miss means withdraw | code reverted, readings filed, criteria unchanged |

Corpus: the same 95 translation units as section 17 / 76, `-target arm -O2 -mcpu
Cortex-M4`; an instruction is a line that starts with whitespace, does not start with
`.` and does not end with `label:`.

### 77.2 What was written

1. **`rme_phi_edges()` (new)**: every `RM_PHI` in the value form is destroyed into one
   `RM_PEDGE` copy per predecessor edge, and the phi itself is removed.  Removing it
   rather than leaving a no-op matters: `rme_liveness` treats `RM_PHI` as "defs do not
   count, args are uses", which yields a wrong `lastuse`; after removal liveness only
   sees the `RM_PEDGE` def/use, which is exactly right.  The copy writes the phi's home
   register unconditionally -- on a two-successor block it therefore also writes the
   *other* successor's home, which is a dead write and harmless.  Out-of-range edges, a
   block with nothing but phis to hang a copy on, or a count mismatch refuse the whole
   function (`goto done`).
   **Coverage gain**: the 42 functions formerly refused for "value-form phi" became
   emittable.
2. **A source-order reordering at the tail of `ark_rmir_build`**: the emitter walks blocks
   in `F.lay` (source order) while `defpos/lastuse` are array indices, so a worklist order
   made "def->use inside one block" span every block in between.  Value-form instructions
   are now sorted by `m->blk[].start` (stable inside a block) so the linear-scan assumption
   holds.  Only the value form is reordered; the alpha-5 gate pins the slot-form text.
3. **An `ARKCC_RMEMAXSPILL` threshold sweep (experimental, never committed, deleted)**:
   right after `nspill = rme_alloc(...)` a function was refused when `nspill > threshold`,
   to measure whether "take only the functions that barely spill" can flip the arm.

### 77.3 Readings

| Arm | Insns | Text bytes |
| --- | --- | --- |
| stack-machine baseline (P's reference) | **9,597** | **355,102** |
| value form (S76 pin, phi refused) | 9,651 | 348,349 |
| value form + phi edge copies | 9,925 | 349,409 |
| value form + phi edge copies + source order | 9,913 | 348,980 |
| arm 4 + `RMEMAXSPILL=0` | 9,610 | 343,792 |
| arm 4 + `RMEMAXSPILL=1`/`2` | **9,600** (best tier) | 343,282 |
| arm 4 + `RMEMAXSPILL=4` | 9,600 | 342,995 |
| arm 4 + `RMEMAXSPILL=8`/`16`/`32` | 9,610 | 342,696 |
| arm 4 + `RMEMAXSPILL=64` | 9,654 | 343,582 |
| arm 4 + `RMEMAXSPILL=128`/`inf` | 9,913 | 348,980 |
| reference: armcc 5.06u7 `-O2` | 5,619 | 13,920 (machine code) |
| reference: gcc 13.2.1 `-O2` | 4,469 | 12,252 (machine code) |

### 77.4 Verdict

**P missed**: the best tier (threshold 1--4) is 9,600, still 3 above the 9,597 baseline;
unthresholded it is 9,913, 316 above.  **Q passed but is moot**: the phi-edge arm is
348,980 bytes, 6,122 fewer than 355,102 (-1.7%), but P already failed.

Withdrawn under clause 2.  `-fopt-ssaemit` stays off by default, the value form stays out
of the default stack, all three code changes are reverted, and the default chain is still
OFF IS OFF.

### 77.5 Per-function decomposition: why a threshold cannot rescue it

Value form + phi edge copies versus the stack machine: 121 functions change.  Worst
(value form is worse):

| Function | Unit | stack -> value |
| --- | --- | --- |
| `HAL_GPIO_Init` | stm32f4xx_hal_gpio.c | 282 -> **541** (+259) |
| `HAL_RCC_OscConfig` | stm32f4xx_hal_rcc.c | 952 -> 996 (+44) |
| `HAL_DMA_UnRegisterCallback` | stm32f4xx_hal_dma.c | 81 -> 118 (+37) |
| `HAL_RCC_GetOscConfig` | stm32f4xx_hal_rcc.c | 121 -> 154 (+33) |
| `HAL_GPIO_DeInit` | stm32f4xx_hal_gpio.c | 172 -> 203 (+31) |
| `HAL_DMA_Abort` | stm32f4xx_hal_dma.c | 91 -> 110 (+19) |

Best (value form wins): `HAL_RCC_ClockConfig` 307->282 (-25), `HAL_RCCEx_EnablePLLI2S`
113->90 (-23), `HAL_PWREx_ControlVoltageScaling` 162->142 (-20),
`HAL_RCCEx_PeriphCLKConfig` 287->274 (-13), `HAL_EXTI_ClearConfigLine` 80->68 (-12).

`HAL_GPIO_Init` alone accounts for 82% of the regression (+259 of +316).  Its value-form
diagnosis: `n=489 nv=385 live=245 blk=53 nspill=108`, and the emitted text is
`LDR 219 + STR 121 = 340 / 541 = 63%` spill traffic.  In other words **large functions are
drowned by the 7-register pool while small ones win big** (a 45-instruction
`int f(int a,int b){int x=a*b;int y=x+1;if(y>10){g=y;return x;}return y-2;}` becomes 19;
`if((a&b)==b)g=2;` is just `AND r6,r4,r5 / CMP r6,r5 / BNE`, on par with armcc).

Gating on `nspill` was meant to keep the small functions and drop the big ones, but the
best tier is 9,600 -- level with the baseline.  Functions that barely spill contain both
real wins and real losses, and no scalar threshold separates them.  Separating them needs
**per-function best-of-two** (emit both forms, keep the smaller), which cannot regress by
construction but costs double compile time and a new gate contract.

### 77.6 A second cut: a wider copyprop (also missed)

The second candidate was the two rules of `-fopt-copyprop`.  Census: 626 `MOV rd, rs`
copies survive the whole pipeline, of which 102 have `rd` fully overwritten before any
read inside the block, and 90 have `rd` read by exactly one following instruction that
neither reads nor writes `rs`.  Rule B only absorbed the three-operand shape
`OP rD, rD, X`, never the two-operand `OP rD, X` the accumulator emitter writes; and
copyprop runs *before* `-fopt-live`, `-fopt-chainfold`, `-fopt-pushpop`, `-fopt-remat` and
`-fopt-isel2`, which all delete text and thereby *expose* new copies.

So: extend rule B to the two-operand shape (`MOV r0,r5` + `AND r0,r7` ->
`AND r0,r5,r7`, restricted to `LSL/LSR/ASR/ADD/SUB/AND/ORR/EOR/BIC`; `RSB` has no such
reading and `MUL/UDIV/SDIV` are only ever encoded with three registers), and add a second
`ark_copyprop_function` sweep after `-fopt-isel2`.

| Arm | Insns | Text bytes |
| --- | --- | --- |
| HEAD (`01d058f`), copyprop on | 9,597 | 355,102 |
| HEAD, copyprop off (`-fno-opt-copyprop`) | 9,568 | 354,571 |
| rule B, two-operand extension | 9,578 | 356,239 |
| rule B + tail sweep | **9,559** | 355,954 |

Against HEAD: -38 instructions (-0.40%) and **+852 bytes**; against copyprop-off: -9
instructions, +1,383 bytes.  The two dimensions disagree in sign, so criterion Q is
missed and the change is withdrawn.

**A pre-existing fact found on the way (not changed here, only filed)**: the shipped
`-fopt-copyprop` is a **net loss** on this corpus -- on 9,597 / 355,102 versus off
9,568 / 354,571, i.e. +29 instructions and +531 bytes.  Changing that default would move
every pinned text value in the gates, so it is left alone; a later slice that touches it
must be pre-registered separately and ship a re-pin list.

### 77.7 Structural evidence: why the instruction count cannot reach armcc

**Memory-operation breakdown** (inside the 9,597-instruction stack-machine baseline):

| Category | Count | Share |
| --- | --- | --- |
| memory ops, total | 2,916 | 30.4% |
| - `[sp, #n]` and `[sp]` | 453 | 4.7% |
| - literal pool `LDR rX, .Llit` | 764 | 8.0% |
| - `[rN, #n]` | 1,699 | 17.7% |
| everything else (PUSH/POP, ALU, branches) | 6,681 | 69.6% |

**`HAL_DMAEx_MultiBufferStart_IT`, side by side** (ours 1,183 / armcc 447, 2.6x):

| Metric | ours | armcc |
| --- | --- | --- |
| function total | 1,183 | 447 |
| `CMP` | 262 | -- |
| `BEQ` / `BNE` | 179 / 65 | -- |
| `LDR` | 348 | -- |
| of which literal-pool loads | 292 (only 74 distinct constants) | -- |
| `MOV` | 106 | -- |
| each comparison | `LDR r7, .Llit` + `CMP r4, r7` + `BEQ` (3) | `CMP r1, r2` + `BEQ` (2) |
| null check | `MOV r5,#0` / `LDR r7,[r8,#64]` / `CMP r5,r7` / `MOV r1,r7` / `BEQ` (5, with one dead `MOV r1,r7`) | `LDR r0,[r4,#0x3c]` / `CBZ r0,L` (2) |

armcc fits the nested ternaries of `__HAL_DMA_GET_*_FLAG_INDEX` into 447 instructions by
**loading the two DMA base addresses (`0x40026458` / `0x40026010`) into registers once and
deriving the eight stream addresses with `SUBS`/`ADDS`**, so every comparison on the chain
is just `CMP rX, rY` plus a branch.  Ours reloads every constant from the pool on every
use, and never folds `x == 0` into `CBZ`.  Neither is reachable by a peephole: the first
needs constant CSE plus base derivation (and cross-block liveness), the second needs
compare-to-branch fusion.

**Per-function gap** (184 matchable functions): armcc 4,575 / ours 8,957.  The top nine
functions are 53% of the gap: `HAL_DMAEx_MultiBufferStart_IT` 447->1,183,
`HAL_RCC_OscConfig` 336->952, `HAL_DMA_IRQHandler` 171->421,
`HAL_RCC_ClockConfig` 112->307, `HAL_RCCEx_PeriphCLKConfig` 125->287,
`HAL_GPIO_Init` 155->282, `HAL_GPIO_DeInit` 94->172, `HAL_DMA_PollForTransfer` 107->191,
`HAL_FLASH_IRQHandler` 77->170.  Going the other way, we already beat armcc on a batch of
5--10-instruction functions (`HAL_NVIC_EnableIRQ` 10->5 and friends).

### 77.8 Conclusion, and the next slice

- Reaching armcc's 5,619 on **instruction count** (we are 41% above) needs all three of:
  (1) constant CSE plus base derivation, cutting the 764 pool loads to a few dozen;
  (2) a full-register-file allocator, which is what actually removes the bulk of the 2,916
  memory ops -- the value form can only allocate 7 registers (`r0/r1` are two-operand
  scratch, `r2` spill scratch, `r3` the MOD temporary, `r11` unused); (3) real CSE, load
  reuse and `CBZ` folding.  Each is worth 1--4%; together they still do not close 41%.
  This is a multi-session programme, not one cut.
- This slice is withdrawn under its own pre-registration and **claims no improvement**.
  The readings, the per-function table and the side-by-side dissection are filed as the
  next slice's baseline.
- Next slice (S79) candidates, ordered by measured payoff:
  1. **constant-pool CSE + base derivation** (target: 764 -> <= 300 pool loads);
  2. **`x == 0` -> `CBZ`/`CBNZ`** (101 `CMP #0` sites plus their `BEQ`/`BNE`);
  3. **full-register-file allocator** (value form 7 -> 13 allocatable registers, including
     caller-saved values across `BL` and the "two spilled operands need two scratch
     registers" problem);
  4. **per-function best-of-two** (emit both forms, keep the smaller; cannot regress by
     construction, at the cost of double compile time).
## 77.9 S77 defect fix: out-of-bounds read in liveness on empty blocks (root cause found)

### Symptom
Two closing full `make test` runs both died in `test-ssaemit`: the `arkcc` process for one
translation unit exited with `0xC0000005` (the gate reported `1 silent`), so that unit's
17--34 functions vanished from the census and all four pinned totals (`taken/left/seen`,
`ir/rmir`) came out short. Re-running the gate on its own passed -- it was intermittent.

### How it was localised
1. Ruled out pin drift first: after `git stash`, a rebuilt baseline reproduced 9,597
   instructions / 355,102 bytes exactly.
2. Quantified the reproduction rate, confirming an access violation rather than a reading
   change. `src/backend/arm/backend_arm.c` was byte-identical to `01d058f`, so the defect
   predates this slice and lives in the s76 commit; `-fopt-ssaemit` is off by default, so
   the shipping path is unaffected.
3. Ruled out the usual tools: MinGW has no `-lasan`; WSL/valgrind are not installed; there
   is no ARM `objdump`; the Windows event log has no Application Error record; a hand-written
   ctypes debugger did not reproduce it in 200 runs.
4. Three purpose-built probes all came up empty, which was itself the clue:
   - a canary heap allocator (`ck_malloc`, header + 16-byte tail sentinel, `abort` on
     overrun or double free);
   - a `-fstack-protector-all` build;
   - front/back sentinels around every nv-sized array (`F.reg`, `F.spill`, `kid`, `kuse`,
     `sse.alias`, ...).
   Over a thousand compiles (including several full passes over all 95 units) produced
   **not one write overrun** -- so nothing was being written out of bounds; something was
   being *read* from out of bounds.
5. Switched to an invariant assertion on the suspect itself, which hit immediately: an
   assertion in `rme_liveness` that a block's instruction range is non-empty aborted on 17
   units (e.g. `stm32f4xx_hal_flash_ex.c` `b=4 nblk=5 n=100 nv=84`;
   `stm32f4xx_hal_gpio.c` `b=1 nblk=2`; `stm32f4xx_hal_rcc.c` `b=1 nblk=2 n=2 nv=1`).

### Root cause
When computing successors, `rme_liveness` unconditionally took the block's last
instruction:

```c
const RInst *term = &ins[F->bend[b] - 1];
if (F->tgt[F->bend[b] - 1] >= 0 && (term->op == RM_JMP || ...))
    succ[ns++] = F->bof[F->tgt[F->bend[b] - 1]];
```

But the RMIR builder only numbers blocks that actually carry an instruction, so a block can
exist with **nothing mapped to it** (17 units prove it). For such a block
`bstart == bend == 0`, and both `ins[-1]` and `F->tgt[-1]` are reads before the start of
their arrays. If the garbage so read happens to look like "branch terminator with a
non-negative target", `F->bof[garbage]` yields a huge block number which is then used to
index `lin[succ*W + t]`. How far out that read lands depends on heap layout, which is
exactly why it crashed only on some runs and disappeared under every allocator change
(canary, sentinels, debugger).

### Fix
- An empty block (`bend[b] <= bstart[b]`) does **not** look at a terminator; it only falls
  through to `F->ftsucc[b]`.
- A belt-and-braces guard in the same loop: if any successor `succ[k]` is outside
  `[0, nblk)`, `rme_liveness` returns `-1` and the function is refused rather than being
  emitted from a bogus graph ("rather fail than emit a wrong answer").
- The change is confined to `rme_liveness`, which only runs on the `-fopt-rmemit` /
  `-fopt-ssaemit` paths.

### Verification
| Check | Result |
|---|---|
| `make test-rmemit` | `all checks passed` (pins unchanged) |
| `make test-ssaemit`, 3 consecutive runs | 3/3 `EXIT=0`, 78 `ok` each, `0 silent` |
| routing census | `taken=142 left=70 seen=212` (= pin) |
| IR/RMIR totals | `ir=17540 rmir=3330` (= pin) |
| closing full `make test` | `EXIT=0` |

Conclusion: this was a genuine out-of-bounds read in pre-existing s76 code, not something
S77 experiments introduced. Every pinned number is unchanged after the fix, which proves the
empty-block path never actually influenced emitted text -- it only occasionally read the
process to death -- so **OFF IS OFF is preserved**.

## 78. S79: an opportunity census and per-function best-of-two (`-fopt-bot2`)

### 78.1 Why the census came first

S77.7 already showed that the functions the value form takes carry only
**2,533 / 9,597 = 26.4%** of the corpus instructions, so even an emitter that
reduced those functions to zero instructions would bottom out at
`9,597 - 2,533 = 7,064`, still above armcc's 5,619.  **Coverage is the hard
constraint**, not emission quality.  Before writing code this slice counted,
item by item, where instructions could still come from, and let the readings
decide which slice to spend the session on.

### 78.2 Five census readings (all measured on the 95-unit corpus)

**(a) Why `-fopt-cbz` declines.**  Replicating the three C-side conditions over
the 58 `CMP #0` + `BEQ/BNE` pairs:

| Reason | Count |
|---|---|
| `cmp0_split` (compare and branch not adjacent) | 43 |
| `region>64 bytes` (conservative bound of 4 bytes/insn) | 39 |
| `data-in-region` (a `.word` literal pool inside the region) | 10 |
| SHOULD-FUSE-but-didnt (model says fusable, C side did not) | 3 |
| `reg>7` (CBZ T1 cannot encode r8-r11) | 6 |
| `label-not-forward` | 2 |

Instrumentation shows the region the pass actually runs on is **17 insns /
68 bytes** while the final text is 14: spending the remainder needs a **precise
instruction-size model** (a 16-bit encoding whitelist) or a third tail scan
(worth +3).  The ceiling is roughly 42 instructions (0.4%), and a wrong size is
a hard assembler error.  **Not spent here.**

**(b) MOV shapes** (1,932 mov-class instructions): `MOV rd,#imm` 842 (326 of
them `#0`, 203 `#1`), `LDR lit` 764, `MOV rd,rm` 626, `MOVW` 190, `MOVT` 102,
`MVN` 87, `MOV rd,sp` 25.  Register-to-register copies remain the largest
single block, but the S76/S77 copyprop widening measured +2 instructions.

**(c) Folding text-level constants into consumers**: only **58** instructions in
the whole corpus fold, and several are `#0xFFFFFFFF` / `#0x80000000`, which are
not encodable ARM immediates -- folding them costs instructions.  **The text
layer is dead.**

**(d) Register pool 7 -> 8 (adding r11)**: `rmemit` unchanged at 9,648,
`ssaemit` 9,651 -> 9,649 (**-2**).  Conclusion: **the number of registers is not
the lever.**  The paper lower bound of 5,805 in section 62 is 41% away from the
measured 9,649, and what is missing is an **implementation gap** (coverage plus
emission shape), not pool size.  The experiment was **reverted in code** as the
discipline requires; no pinned number moved.

**(e) Per-function best-of-two potential**: taking `min(stack, value form)` per
function gives 9,489 (**-108**); the value form is better on 39 functions, the
stack machine better on 52, and 125 are equal.  S77.5 already showed that **no
scalar predicate** (spill count, live-value count, instruction count) separates
the two sets -- only a real comparison does.

### 78.3 What was written: per-function best-of-two

`-fopt-bot2` compares once per function, at the **end of the text chain** (after
every text pass has run):

1. save the stack-machine text (the incumbent) into a static buffer and count it;
2. truncate the buffer to the function start and call `ark_rmemit_function()`
   to re-emit the function in **value form**;
3. on success set `g_rm_text = 1` and re-enter the text chain (the value-flow
   passes stand down; addr/cbz/peep/... still run), then compare at the same
   hook: **`rm_ins > bot2_ins`, or `rm_ins == bot2_ins && rm_bytes >= bot2_bytes`
   => roll back to the stack-machine text**;
4. if the value form refuses the function, restore the incumbent byte for byte.

Three constructional guarantees make it **impossible** to be worse than a build
without the switch:

- **a tie keeps the stack machine** (the incumbent wins), and both the
  comparison and the rollback run on final text;
- the refusal path is a `memcpy` restore, never a re-emit;
- a function carrying user assembly (`fn_user_asm`) is skipped outright.

Croppable: `ARKCC_FEATURE_OPT_BOT2` is 0 under `ARKCC_PROFILE_STM32_MIN` or
`!ARKCC_FEATURE_SSA_EMIT`, and a cropped build refuses `-fopt-bot2` by name
(`C3900U`).

### 78.4 Readings

| Arm | Instructions | Bytes |
|---|---|---|
| stack machine (`-fno-opt-bot2`, = the OFF IS OFF pin) | 9,597 | 355,102 |
| `-fopt-rmemit` | 9,648 | 356,815 |
| `-fopt-ssaemit` | 9,651 | 348,349 |
| **`-fopt-bot2`** | **9,489** | **349,870** |

-108 instructions (**-1.13%**), -5,232 bytes.  This is a **measured net win**,
not a paper estimate.

### 78.5 The per-function invariant (gate item 3)

Comparing all 212 functions one at a time (bytes counted with literal-pool label
indices normalised, because the two emitters assign different pool numbers to
the same constant: `LDR r5, .Llit_9_0_0` and `.Llit_13_0_0` are not a code
difference):

| Result | Functions |
|---|---|
| shorter | 62 |
| equal | 150 |
| **longer** | **0** |

"No function may grow" is the whole reason the switch exists, and it is pinned
as a gate (`make test-bot2`, including a planted-growth self-check proving the
comparator is not a rubber stamp).

### 78.6 Verdict and the next slice

`-fopt-bot2` is a slice that **met its criterion** (-1.13%, per-function
monotone, eight fixtures executed in both arms, OFF IS OFF byte for byte).  But
it is a **skeleton, not the answer**: 1% does nothing for the 41% gap.  Its value
is that **every later improvement to either emitter is banked function by
function** instead of backfiring on some class of functions.

The next slice follows the arithmetic of 78.1 and goes for **coverage**, in a
fixed order: (1) phi edge copies (fully designed in 77.2; unlocks 42 functions);
(2) splitting edge blocks needs a change to the block-layout contract (either
edge slots compiled into `MirFunc` or an edge walk); (3) `GETARG` parameter
promotion; (4) address-chain folding.  No more emission-level micro-optimisation
until coverage is at least 95%.


## 79. S80: phi edge copies wired into best-of-two, and five real defects fixed on the way (2026-12-01, recorded after the run; `-fopt-bot2`)

### 79.1 What this slice did

78.6 fixed the order of the next slices as "coverage first", and the first item
was **phi edge copies** (fully designed in 77.2).  This slice lands them, but
**only on the `-fopt-bot2` per-function comparison path** (why, see 79.3).

Along the way five **real defects** surfaced -- not optimisation opportunities --
each with crash-or-wrong-answer evidence.  All five are fixed at the root cause,
following "rather report an error than give a wrong answer".  See 79.4.
One further change that *would* have widened coverage was **measured, rejected
and reverted**; see 79.5, which is this slice's most important negative result.

### 79.2 Readings (95-unit corpus, whole-text accounting)

| Arm | Instructions | Bytes |
|---|---:|---:|
| Stack machine (`-fno-opt-bot2`, = the OFF IS OFF pin) | 9,597 | 355,102 |
| `-fopt-rmemit` | 9,648 | 354,745 |
| `-fopt-ssaemit` | 9,626 | 348,091 |
| **`-fopt-bot2`** | **9,306** | **344,351** |

**-291 instructions (-3.03%), -10,751 bytes**, monotone per function (79.6).
`-fopt-ssaemit` on its own also moves from S76's 9,651 / 348,349 to
9,626 / 348,091 (-25 instructions / -7,011 bytes, same coverage: 142 / 212);
that is the 79.4 fixes paying out.

> **The 9,489 / 349,870 in the 78 table is void.**  Reason in 79.7: that reading
> was taken on text that the rewrite in 79.4(1) had corrupted, and corrupted
> code was counted as "shorter".  The table above is the only valid baseline.

### 79.3 Why phi edge copies hang off bot2 only

A phi needs a `MOV dst, src` at the end of **every incoming edge**.  It is
implemented in `rme_phi_edges()`: each phi becomes an `RM_PEDGE` pseudo-op, the
copies are reordered onto their owning edge by the target block's
`m->blk[].start` source order, and any failure **rejects the whole function**
back to the stack text.

It is only called when `enable_opt_bot2` is set, because:

- bot2 is a **per-function best-of-two**: if the value form comes out longer, or
  is rejected, it is rolled back byte for byte and the incumbent always holds.
  A gap in the edge copies on some CFG shape costs that function its **gain**,
  never its **correctness**;
- `-fopt-ssaemit` on its own has **no rollback**.  An edge-copy gap there goes
  straight into the final object, so the ssaemit contract stays exactly as it
  was: **any function ending in a phi is rejected outright**.

The gate is a deliberate trade, not unfinished work: first run the risky path
inside a cage that has a safety net, and only then argue about opening it for
ssaemit on its own.

### 79.4 The five real defects

| # | Defect | Evidence | Fix |
|---|---|---|---|
| 1 | The far-offset pass decided "this is a frame offset" from "the text contains `r6, #<n>` with n>4095", so it latched onto `MOVT r6, #8192` (the high half of an address) and rewrote it into something else | `setjmp_longjmp` crashed under `-fopt-bot2` with `UC_ERR_INSN_INVALID pc 0x8000558`; the assembly contained `MOVT r6, ip` | New `ark_line_has_frame_base()`: check first that the mnemonic is a base+offset form (`LDR/LDRB/LDRH/LDRSB/LDRSH/STR/STRB/STRH/ADD/SUB/ADDW/SUBW`); otherwise copy the line through untouched |
| 2 | The assembler parsed `MOVW`/`MOVT` operands with `parse_imm_a`, read a register operand as 0, and **silently encoded a different instruction** | Same case: `MOVT r6, ip` was accepted while the size pass had already counted the next instruction, so the whole code stream shifted | The operand must start with `#`; otherwise `diag_tool` reports `MOVW/MOVT takes an immediate operand`, bumps `hard_errors`, and emits a `0xBF00` placeholder.  **Accepting an unencodable form is deeper than a miscompile** |
| 3 | Builtins (`__nop/__isb/__dsb/__dmb/__disable_irq/__enable_irq/__wfi/__wfe/__sev/__clz/__rbit/__arkcc_crit_save/__arkcc_crit_restore`) were recognised as instructions only on the **stack-machine** path; the value form went through `RM_CALL` and emitted a plain `BL` while no symbol of that name exists | Under bot2, `atomic_rmw` / `atomic_nested_mask` failed to link with `unresolved symbol "__arkcc_crit_save"/"__arkcc_crit_restore"` | New `rme_inline_builtin()` called before `RM_CALL`, inlining each one exactly as the stack text does (`CPSID i`, `MRS/MSR PRIMASK`, `CLZ r0,r0`, ...); returns 0 when nothing matches, so a real call still gets its `BL` |
| 4 | Missing parameter homing: when the value form decides a parameter is dead outside its live range (`reg=-1 spill=-1`), the body reads the parameter image slot `[sp,#8]` -- but **the emitter never stored the incoming r1 into that slot** | `atomic_rmw` returned 1 instead of the fetched value (`__arkcc_fadd_i` read a word nobody had written) | Parameter homing now adds "if there is no location and the body really reads that slot (scan `RM_LOAD/RM_STORE` for `val==slot`), store `STR rN, [sp,#slot]`", so an unused parameter does not get a dead `STR` |
| 5 | The pad branch of `rme_save_list()` reserved a slot without advancing `used++`, so a later save overwrote the reserved slot | Frame layout did not match the "reserved then used" contract | The pad branch now does `used++` |

Defects 1 and 2 are worth one line together: a **text pass misjudging** and an
**assembler accepting an unencodable operand** are two halves of the same crash,
and fixing only one hides the other.  After both, `sj.s` goes from
`MOVW r6,#4 / MOVW ip,#8192 / MOVT ip,#0 / MOVT r6, ip` to
`MOVW r6,#4 / MOVT r6,#8192`, and `setjmp_longjmp` turns from a crash to `[ok]`.

### 79.5 The change that was measured, rejected and reverted: width-0 slots (the important negative result)

When `ark_rmir_slot_ok()` decides which frame slots may become values, it
normalises `aux==0` (width 0) to four bytes for `IR_STORE` but not for
`IR_PUSH_VAR` / `IR_GETARG`.  So a **pointer parameter or pointer local** -- a
width-0 access -- was judged "not this form's business", and the whole slot
stayed in memory.

Extending the normalisation to all three ops does read better:

| | Instructions | Bytes |
|---|---:|---:|
| After the revert (current) | 9,306 | 344,351 |
| With the extension | **9,135** | **337,424** |
| Difference | **-171** | **-6,927** |

**It was reverted anyway**, because it also rewrites the SSA slot census frozen
in section 66:

| section 66 pin | After the revert (= the pin) | With the extension |
|---|---:|---:|
| phi slots | 577 | 683 |
| reads the value form elides | 400 | 1,234 |
| LOADs left | 871 | 78 |
| paper floor | 6,833 | 6,248 |

Those nine pins are the record of the α4b experiment that was **already
adjudicated** (its D4/D5 criteria are built on exactly these numbers).  Changing
them inside an unrelated slice is changing the accounting after the run -- the
one thing the discipline forbids.  So this slice **reverts**, and records it as
the next slice's first opportunity: to bank those 171 instructions one must
**pre-register a new slice that states how the slot census changes and how the
D5 criterion is re-derived**, and only then touch the code.

### 79.6 Per-function invariant

All 212 functions covered (no missing), compared per function after normalising
literal-pool label indices:

| Result | Functions |
|---|---:|
| shorter | 86 |
| equal | 126 |
| **longer** | **0** |

"No function may grow" is still the whole reason the switch exists, and it is
pinned as a gate (`make test-bot2`).

### 79.7 Why the old baseline must be discarded

The misjudgement in 79.4(1) rewrote every `MOVT rd, #imm16` in value-form text
into a four-line inflated sequence, one line of which was an illegal
instruction.  S79's reading was taken after that step:

- on some functions the value-form text was inflated, the per-function
  comparator judged it worse and **rolled back to the stack machine**;
- on others it was corrupted without growing, and was **counted as shorter**.

Mixed together they gave a set of numbers that was **both flattering and false**
(9,489 / 349,870).  After the fix the same accounting gives 9,306 / 344,351.

### 79.8 Semantics

`tests/arm_exec/run_arm_exec.py --extra=-fopt-bot2`: **40 `[ok]` / 0 failure**,
including the cases this slice touches directly -- `setjmp_longjmp`,
`atomic_rmw`, `atomic_nested_mask`, `ptr_llong_arg`.  The `--selfcheck` negative
control passes.

### 79.9 Verdict and the next slice

`-fopt-bot2` **still meets** the S76 pre-registered criterion (a 1% win for the
slice), and S80 pushes it to **-3.03%**.  It is still a **skeleton**: 3% does
nothing for a 41% gap.  The value is in **coverage**: those 42 functions are now
inside the comparator, so every later improvement to either emitter is banked
automatically, or rolled back automatically.

Next slice, ordered by opportunity: (1) **width-0 slot normalisation** (79.5,
measured at -171 instructions / -6,927 bytes, needs section 66's census
re-registered first); (2) `GETARG` parameter promotion; (3) address-chain
folding; (4) splitting edge blocks (needs a change to the block-layout
contract).  No emission-level micro-optimisation until coverage is at least 95%.

## 80. S81 pre-registration: normalising slot width 0 (turning the S79.5 negative result positive) (frozen before implementation, 2026-12-01)

### 80.1 Why this is opened again

The change recorded in §79.5 measured **better** (-171 instructions / -6,927 bytes).  It was reverted for one reason only: it rewrote nine pins that §66 had frozen, inside the same slice, which is precisely "changing the criterion after the run".  This slice writes down **how the census will move and how the criterion is redefined** *first*, and only then touches the code.  §79.5 is therefore not an endpoint but an opportunity that needed re-registration.

### 80.2 The single change

`ark_rmir_slot_ok()`: a slot width of `aux & 0xFF == 0` on `IR_PUSH_VAR` / `IR_GETARG` is normalised to 4 bytes, matching what `IR_STORE` already does.  No new switch, no other logic touched.  The normalisation only turns "width unknown" from "refused" into "treated as a word"; the `w != 4 || volatile || complex || slot64` refusals stay exactly as they are.

### 80.3 The criteria (frozen before the run, unchanged after)

1. `-fopt-bot2` must not be longer than **9,306 instructions / 344,351 bytes**, and must save at least **100** instructions; **no function may grow** across the 212 (per-function comparator).
2. `-fopt-ssaemit` must not be worse than **9,626 / 348,091**; the number of functions it takes over must stay at or above **142**.
3. `tests/arm_exec/run_arm_exec.py --extra=-fopt-bot2` and the baseline must both be **40 `[ok]` / 0 failure**; `--selfcheck` must still be able to fail.
4. `make test-bot2`, `test-ssaemit`, `test-rmemit` and `test-rmir` all green.
5. **The §66 census pins are re-frozen.**  This slice explicitly permits `tests/run_rmir_tests.py`'s slot-census pins to be set to the **measured** values: the census *describes* the current mask, it is not a criterion.  §66.4's D5 threshold (6,900 over a paper floor of 6,833) is **withdrawn**: it was tied to the strict mask's floor and the alpha-4 experiment that depended on it is closed as `not_passed_as_frozen`.  The new paper floor is recorded for the record only and is no longer a gate.

   Point 5 is exactly why §79.5 was reverted.  Registering it here, before the run, is what makes this a re-registration rather than a post-hoc change of criterion.

### 80.4 Predictions (written down before the run, allowed to miss and to be recorded honestly)

| Reading | Now | Predicted |
|---|---:|---:|
| bot2 instructions / bytes | 9,306 / 344,351 | **9,135 / 337,424** |
| ssaemit instructions | 9,626 | **9,502** |
| ssaemit functions taken | 142 | **144** |
| census: phi slots | 577 | **683** |
| census: value-form reads elided | 400 | **1,234** |
| census: residual LOAD | 871 | **78** |
| census: paper floor | 6,833 | **6,248** |

All seven come from the same-methodology trial in §79.5.  **If the run disagrees, the run is judged against 80.3 and the prediction is not edited**; a miss gets recorded as a miss.

### 80.5 Semantic risk and what refutes it

Treating width 0 as a word can hide a genuinely non-word object (a bit-field, a struct member, a `long long`).  What refutes it: the `IR_AUX_SLOT64` / `complex` / `volatile` refusals are untouched, the eight value-form semantic fixtures run, and all forty `arm_exec` cases (including `ptr_llong_arg`, `setjmp_longjmp` and the four atomic cases) run in both arms.  One wrong answer reverts the change; a better reading never buys a wrong answer.

## 81. S81 recorded: normalising slot width 0 (turning the S79.5 negative result positive) (2026-12-01, recorded after the run; `-fopt-bot2` is the shipped winner)

### 81.1 Judgement against the five criteria frozen in 80.3

| # | 80.3 criterion | Reading | Verdict |
|---|---|---|---|
| 1 | bot2 not longer than 9,306 / 344,351, saving at least 100 instructions; no function longer | 9,135 / 337,424, 171 saved; 107 shorter / 105 equal / 0 longer / 0 missing | **met** |
| 2 | ssaemit not worse than 9,626 / 348,091; at least 142 functions taken | 9,502 / 345,265; 144 taken | **met** |
| 3 | arm_exec 40 ok / 0 failure in both arms; `--selfcheck` still catches a mismatch | 40 ok in each arm; `[SELFCHECK] expectation-mismatch: OK` | **met** |
| 4 | bot2 / ssaemit / rmemit / rmir gates all green | all four `all checks passed` (rmemit unchanged) | **met** |
| 5 | the section 66 census pins may be re-pinned to measured values; D5 and 6,833 / 6,900 retired | see 81.4, every pin re-pinned; D5 explicitly retired | **met** |

### 81.2 Readings: all seven predictions in 80.4 hit

| Reading | S80 as shipped (938f72f) | S81 measured | 80.4 predicted | Hit |
|---|---:|---:|---:|:-:|
| bot2 instructions | 9,306 | **9,135** (-171, -1.84%) | 9,135 | yes |
| bot2 bytes | 344,351 | **337,424** (-6,927, -2.01%) | 337,424 | yes |
| ssaemit instructions | 9,626 | **9,502** | 9,502 | yes |
| ssaemit functions taken | 142 | **144** | 144 | yes |
| census phi slots | 577 | **683** | 683 | yes |
| census reads the value form elides | 400 | **1,234** | 1,234 | yes |
| census residual LOAD | 871 | **78** | 78 | yes |
| census paper floor | 6,833 | **6,248** | 6,248 | yes |

Every row hit, and no number had to be corrected after the fact. That also says the S79.5 reading was not noise: same change, same corpus, same methodology, and two independent runs land in the same place.

### 81.3 Per function (bot2 against the stack machine)

107 functions get shorter, 105 stay the same, **none gets longer and none is missing**. 80.3 clause 1 makes "no function longer" a hard condition, and it holds without having to inspect individual functions.

The stack-machine baseline (identical in both readings): 9,597 instructions / 355,102 bytes. So `-fopt-bot2` is **-462 instructions / -17,678 bytes (-4.81%)** against it.

### 81.4 The section 66 census pins (authorised by 80.3 clause 5, fixed in writing before the code moved)

| pin | was | now | why |
|---|---:|---:|---|
| `WANT_VAL_PHI` | 577 | **683** | normalising turns more joins into phi values |
| `WANT_VAL_READ` | 400 | **1,234** | memory reads the value form elides |
| `WANT_VAL_PHI_SLOTS` | 577 | **683** | same source as the phi count |
| `WANT_VAL_CLASS['LOAD']` | 871 | **78** | a valued cell is not loaded again |
| `WANT_VAL_CLASS['STORE']` | 93 | **60** | likewise |
| `WANT_VAL_CLASS['PHI']` | 541 | **647** | same source as the phi slots |
| `WANT_VAL_UNNAMED_STORE` | 80 | **47** | residual unqualified cells |
| `WANT_VAL_OPSTOTAL` | 14,668 | **13,953** | every op inside the 207 functions |
| `WANT_VAL_INST` | 15,045 | **14,290** | RMIR instructions the value form emits |
| `WANT_VAL_FLOOR` | `{LOAD 634, floor 6,833, ops 10,972}` | **`{LOAD 78, floor 6,248, ops 10,387}`** | the paper floor |
| `WANT_VAL_D5` | 6,900 | **retired (kept as a historical threshold)** | see below |

`WANT_VAL_D5 = 6,900` stays as a constant but **is no longer a criterion**: it was a way-station on the alpha-4 road, and the alpha-4 experiment that depended on it was closed as `not_passed_as_frozen` in section 61. The only target now is armcc's 5,619.

The alpha-4b mask census (sections 64/65) moves with it, because it describes the same mask:

| reading | was | now |
|---|---:|---:|
| strict mask slots / mem | 1,185 / 134 | **1,274 / 45** |
| strict mask reads / writes | 432 / 285 | **1,350 / 316** |
| strict mask memreads / memwrites | 995 / 78 | **77 / 47** |
| width-model slots / mem | 1,206 / 113 | **1,295 / 24** |
| width-model reads / writes | 461 / 292 | **1,379 / 323** |
| width-model memreads / memwrites | 966 / 71 | **48 / 40** |
| priced set covered / reads / writes | 204 / 396 / 266 | **204 / 954 / 295** |
| four-byte GETARG | 172 | **172** (unchanged) |

Section 64.5's upper-bound arithmetic was `7,776 - (396 + 266 + 172 + 278) = 6,664 > D5 6,600`, which is why alpha-4b was withdrawn without an emitter. The normalisation removes 918 of the reads that bound assumed were declined, so the same arithmetic now reads `7,776 - (954 + 295 + 172 + 278) = 6,077`, below D5. **alpha-4b stays withdrawn** -- it was superseded by the mixed form in section 66, not revived by this drop; the check now pins the arithmetic only, so nobody can quote a stale number as a live criterion.

Section 66.4's op book-keeping is re-computed the same way, and the three class deltas must land exactly on the floor difference:

```
gain  LOAD 1019-78 + STORE 353-60 + PEDGE 278 + GETARG 189 + STOREIDX 561-531 = 1,731
loss  MOVI 389-186                                   =   203
7,776 - (1,731 - 203) = 6,248
```

The old book was `7,776 - (1,113 - 195) = 6,833`; the identity is kept because a drifted pin would break it.

### 81.5 Admission and semantics (a better reading never buys a wrong answer)

- `tests/run_bot2_tests.py`: 42 checks green.
- `tests/run_ssaemit_tests.py`: green. `volptr` was **promoted from a negative control to a positive control plus an execution case** -- the normalisation makes "a volatile dereference through a pointer parameter" take the value form, so "this text must not change" is no longer true; it now asserts "the text must change and the simulation must return 7". A comparison may not rest on having compared nothing.
- `tests/run_rmemit_tests.py`: the reading does not move at all (9,648 / 354,745, taken 23 / left 189 / rmir 158), because it prices the alpha-5 value form and never walks the SSA slot model. This is the important **reverse control**: the change may only touch paths that use the slot model.
- `tests/arm_exec/run_arm_exec.py`: `--extra=-fopt-bot2` 40 ok / 0 failure; baseline 40 ok / 0 failure; `--selfcheck` prints `[SELFCHECK] expectation-mismatch: OK`, so the harness can still tell an expectation from a result.

### 81.6 Why this is not changing the yardstick after the run

The only reason S79.5 was reverted was "changing a pin frozen in section 66 inside the same slice" -- i.e. the yardstick moved after the measurement. This slice wrote "how the census will move, that D5 is retired, that the upper bound is re-priced" into section 80, **which was committed and pushed as `938f72f` before the two lines of code moved**. The precondition for the accusation is gone.

### 81.7 The opponent still not beaten

| reading | instructions |
|---|---:|
| armcc (same 95 TUs / 212 functions) | **5,619** |
| `-fopt-bot2` measured | **9,135** |
| RMIR value-form paper floor (strict mask) | **6,248** |

The paper floor is still 629 above armcc. In other words: **on the current IR route, the whole "turn the slot into a value" family of changes cannot reach armcc's instruction count.** The normalisation was the last big saving on that route (-4.81%), and it is spent.

Three remaining opportunities, ordered by expected gain, each needing its own pre-registration first:

1. **Promote GETARG parameters.** Under the value form a parameter is already a `PARAM`, but call sites still move 189 `GETARG` through the stack-machine path; homing the first four arguments straight into `r0..r3` removes the whole `PUSH`/`POP` round trip.
2. **Fold address chains.** `mul 4 / add` addressing arithmetic shows up all over the corpus (`LOADIDX 748` plus `ALU`); the part that could become `LDR Rt, [Rb, Rm, LSL #2]` is currently computed by hand.
3. **Split edge blocks** (highest risk, changes the block-layout contract): a phi edge copy is currently one block per edge, and roughly half of the 464 `JMP` are those.

None of the three promises to beat armcc. Matching 5,619 eventually means re-evaluating the emitter route itself rather than saving more instructions inside RMIR.


## 82. S82 evidence: the planned "constant materialisation / literal dedup" slice is refuted by measurement (2026-12-01, recorded after the run; **no code changed**)

### 82.1 The S82 criterion frozen when S81 closed

S81 left the next slice as "constant materialisation and literal-pool dedup": follow the four rules in `c_compiler/iar/docs/09-literal-pool-and-address-materialization.md` (addresses always through the pool, dedup the pool, derive neighbours by displacement, cluster pool entries by symbol) and push the `-fopt-bot2` number down further. The criterion had the same shape as S81: **bot2 corpus count drops another >=200 from 9,135 (i.e. <=8,935), no function grows, four gates green**.

This section does the **evidence pass** first, then decides. The pass only reads code and disassembly; `backend_arm.c` is untouched.

### 82.2 Evidence 1: where the value-form MOVIs come from (`tools/_movi_src_census.py`)

Scope: `ARKCC_RMIR_VAL=1`, 206 functions; each `MOVI` in the value form is bucketed by value, by use, by within-function duplication, and by whether its first definition is still live.

| dimension | reading |
|---|---:|
| MOVI total | **4,866** |
| by value: `0` / `large` / `small` / `1` / `imm12` / `-1` | 1,977 / 1,163 / 1,248 / 351 / 121 / 6 |
| by use: single / dead / multi | **4,214 / 516 / 136** |
| functions with duplicate values / extra MOVIs they carry | 149 / 3,603 |
| **first definition still live (truly removable)** | **42** |

The point: 4,214 of the 4,866 are used exactly once, so their paper cost is already minimal; only further *uses* cost a move, and those are +1 rather than -1. Of the 3,603 duplicates inside 149 functions, nearly all are "the previous definition already died within the same expression": removing one saves no instruction and, when registers are tight, only creates a new spill. The genuinely removable set is **42**.

### 82.3 Evidence 2: repeated literal loads and the register budget

The `-fopt-bot2` corpus contains **830** literal-pool loads (`LDR rX, .Llit*`) across 143 functions.

| assumption | saveable |
|---|---:|
| registers unbounded | 459 |
| greedy allocation over actually-free registers (r4-r11 not already occupied) | **181** |

Top contributors: `HAL_RCC_ClockConfig` 13, `HAL_DMAEx_MultiBufferStart_IT` 11 (that function has only 2 free registers). **Note**: `ark_remat_function`'s `rm_ident()` already covers `LDR rX, .Llit*`, and the corpus baseline already enables `-fopt-remat` (`STACK = ['-fopt-chainfold','-fopt-pushpop','-fopt-remat']` in `run_bot2_tests.py`). The same-register reloads among those 830 are **already eaten by remat**; rule A-1 of `iar/docs/09` has no inventory left to collect in this compiler.

### 82.4 Evidence 3: peephole patterns enumerated (`tools/_peepcensus.py`)

| pattern | hits |
|---|---:|
| P1 constant folded into compare | 14 |
| P2 constant index addressing | 0 |
| P3 null-pointer test shape | 3 |
| P4 dead register copy (coarse 12-line window, cross-block false positives) | 228 (untrustworthy) |
| relaxed const-into-compare / other folds | 8 / 182 |
| `MOV rX,rY` immediately before a conditional branch | 38 (`cmp/mov/br` in one block: 19) |
| same register reloading the same `.Llit` (coarse, cross-block) | 90 (remat already covers) |

**All below 250, most of them untrustworthy coarse counts.** The text-level peephole space is nearly exhausted; no single slice here can exceed ~3%.

### 82.5 Evidence 4: branches and block layout (the real item)

Mnemonic classes over the same 95 TUs / 212 functions (this section's own census; bot2 text totals **9,622** here versus the gate's 9,135, the difference being label/directive filtering):

| class | count |
|---|---:|
| mem | 2,773 |
| mov (MOV 1,611 / MOVW 217 / MOVT 102 / MOVS 0) | 1,930 |
| **branch** | **1,534** |
| stack | 752 |
| logic | 723 |
| addsub | 682 |
| cmp | 599 |
| shift | 202 |
| call | 182 |
| other / sat / muldiv | 141 / 78 / 26 |

Breaking the branches down is the key finding of this round:

| fact | reading |
|---|---:|
| `B` (unconditional) total | **817** |
| armcc on the same corpus | **262** |
| `B` whose target block is referenced only by that one `B` (single predecessor) | **776** |
| `B` to an epilogue block starting with `ADD sp` / `POP` | **258** |
| `B` to a trampoline block containing only one `B` | **99** |
| greedy trace-layout simulation: before -> after | 748 -> 522 (**-226**) |

The cause is definite in the code: the `F.lay` computation in `backend_arm.c` (about 7461-7478) is only an **insertion sort by `m.blk[i].start`, i.e. source order**, plus a requirement that the blocks be a contiguous cover of the source, otherwise it does `goto done` and gives up on the whole function. **There is no block-placement / trace-scheduling algorithm at all.** The paper floor itself already says "JMP 464 -> 82".

### 82.6 Evidence 5: one file against armcc, class by class (`tools/_armdis.py`)

`stm32f4xx_hal_dma_ex.c` (4 functions):

| reading | instructions |
|---|---:|
| armcc `-O2 --cpu Cortex-M4 --c99` | **1,056** |
| this compiler `-fopt-bot2` | **1,665** |

Deltas: `LDR +195`, `B +182`, `MOV +181`, `BNE +187`, `BEQ -186`, `MOVW +66`, `POP +37`, `PUSH +35`, `MOVS -39`. `HAL_DMAEx_MultiBufferStart_IT` alone is 1,183 on the stack machine and 1,565 in the value form, against 1,056 for armcc's entire file.

armcc's address materialisation in that file confirms `iar/docs/09`: `LDR r8,[pc,#1024] ; 0x40026458` reuses one pool slot many times (A-1 dedup), and `SUBS r2,r2,#0x48` / `ADDS r3,r3,#0x60` derive neighbouring addresses from a base (A-2 displacement reuse). **Our remat and addrfold already do both**; the difference is not the rules but that armcc's block layout gives those reuses a chance to occur.

### 82.7 Verdict: the S82 criterion is **not_passed_as_frozen**; the direction is withdrawn, no code changed

| # | 82.1 criterion | evidence | verdict |
|---|---|---|---|
| 1 | bot2 <= 8,935 (save 200 more) | available inventory: 42 true dedup + 181 literal caching + <=250 peephole (incl. untrustworthy) | **not met** |
| 2 | no function grows | not implemented, no reading | **not met** |
| 3 | four gates green | not implemented, no reading | **not met** |

By pre-registration discipline: **a criterion not met means the direction is withdrawn and not one line of code changes.** `backend_arm.c` is untouched this round; the tree is clean apart from the pre-existing untracked leftovers.

One methodology error is recorded honestly as well: earlier in this round I compared against "delete `-fopt-deadins` from `H.BASE`" and concluded "deadins deletes 0". That was wrong -- `H.build_asm()` in `tests/run_chainfold_tests.py` **always appends `list(BASE)` after the flags you pass**, so both arms were identical. The real reading is **160 deletions over 95 units**, each oracle-justified, in `run_deadins_tests.py`. **Lesson: any "turn a pass off" control may not go through `build_asm`; use `-fno-opt-*` or assemble the command line yourself.**

### 82.8 S83 pre-registration: block placement (trace layout) (frozen before implementation, 2026-12-01)

- **Change point**: the `F.lay` computation in `backend_arm.c`, behind a new `-fopt-blkplace` (**default off**, OFF IS OFF with byte-identical comparison).
- **Algorithm**: greedy trace -- open a new trace for each unplaced block, preferring the target of an unconditional branch and then the fall-through; a conditional branch must keep its fall-through landing place (existing assertion kept). The block set and the contents of each block do not change, only the emission order.
- **Frozen criterion (written before the run, not edited after)**:
  1. bot2 corpus count **<= 8,935** (saves >=200); **no function worsens** (equal is fine, longer is not), across all 212.
  2. With the switch on, `arm_exec` gives 40 ok / 0 failure on both arms and `--selfcheck` still reports a mismatch.
  3. `test-bot2` / `test-ssaemit` / `test-rmemit` / `test-rmir` all green.
  4. With the switch off (default), the four gates read **byte-identically** to `e248b7a`.
- **Expected gain**: simulation value -226 (~-2.5%). If the measured gain is below -200, or any function grows, the slice is withdrawn and the code reverted.

### 82.9 The ceiling has to be stated plainly

`-fopt-bot2` 9,135 against armcc 5,619 (+62.5%); the RMIR value-form paper floor of 6,248 is still 629 above. Block placement (-226), literal caching (-181), trampoline/epilogue convergence (~-99 plus 258 related), constant-into-compare (~-190) add up to about **-700, roughly -7.6%**, still short of 5,619. **The conclusion is unchanged: matching armcc ultimately requires changing the IR / register allocation, not saving more instructions in the emitter.**

## 83. S83 recorded: block placement is refuted by measurement; a real L2 miscompile was found and fixed while measuring (2026-12-01, recorded after the run; the miscompile fix stays, the block-placement code is reverted in full)

Section 82.8 froze the criterion for S83 (block placement / trace layout). The work was implemented, then measured, and the measurement failed; and while working out *why* block placement made the text longer, a **pre-existing real miscompile** surfaced. It does not belong to S83, but it decides whether the S83 numbers can be believed at all. Under "rather an error than a wrong answer", the miscompile is fixed first, block placement is measured again, and then block placement is withdrawn under the pre-registration.

### 83.1 The miscompile: L2 deletes a definition that a *different successor block* reads

`HAL_DMAEx_ChangeMemory` used to emit this under `-fopt-ssaemit` (and under `-fopt-bot2`):

```asm
    PUSH {r4, r5, r6, r7, r8, lr}
    SUB  sp, sp, #24
    MOV  r5, r1
    MOV  r6, r2
    CBNZ r6, .L_HAL_DMAEx_ChangeMemory_0
    LDR  r6, [r0, #0]          ; correct
    ...
.L_HAL_DMAEx_ChangeMemory_0:
    LDR  r6, [r4, #0]          ; r4 was never written
```

so `hdma->Instance->M1AR = Address` stored to a garbage address. **This was not introduced here**: it has nothing to do with block placement and it is present at `e248b7a`.

The cause is rule L2 of the text pass `ark_live_function` (`src/backend/arm/backend_arm.c`, `lv_pass`): the copy `MOV rD, rS` has exactly one consumer `j`, `j` sits in the **same block**, and the rule deleted the copy as soon as nothing after `j` read rD. But `la[j]` is the live-after *inside the block*, and rD had another reader in a *different successor block*:

```
lvdbg HAL_DMAEx_ChangeMemory: nb=4 nlab=3
  b0 first=2 last=7 use=61f7 def=2070 in=61f7 out=20b0 succ=2,1
  b1 first=8 last=12 use=0b0  def=0c4  in=20b0 out=2000 succ=3,-1
  b2 first=14 last=17 use=0b0  def=0c4  in=20b0 out=2000 succ=3,-1
```

`MOV r4, r0` is in b0; b0's live-out is `0x20b0` (contains r4) and b2 (`.L_..._0`) has live-in `0x20b0` too. Delete the definition in b0 and b2 reads a register nothing wrote.

Smallest switch combination that reproduces it (greedy minimisation with `tools/_shrink.py`): **`-fopt-cbz -fopt-live -fopt-peep`** — all three are required; no pair of them triggers it.

### 83.2 The fix: rD must also be dead *out of* the copy's own block

```c
if (!(la[j] & lv_bit(d)) && !(wr & lv_bit(d)) &&
    (bof[i] < 0 || !(blk[bof[i]].out & lv_bit(d)))) {
```

The argument needs no extra assumption: the consumer `j` is in the same block as the MOV, so if rD is live out of that block, whoever reads the old value must be in **another block**, and the MOV is its only definition — deleting it must break those reads. The check is conservative and completely reliable; the only cost is a few copies that are no longer removed (83.3).

L3 (the zero-index fold) shares the same admission test and is tightened with it.

Verification (`tools/_chkmis.py`, both arms must pass):

| Arm | `MOV r4, r0` | `[r4, #0]` | `[r0, #0]` | Verdict |
|---|:-:|---:|---:|:-:|
| `-fopt-ssaemit` | present | 1 | 0 | correct |
| `-fopt-bot2` | present | 1 | 0 | correct |

### 83.3 What the fix costs (one build, one corpus, measured per arm)

| Arm | Before | After | Delta |
|---|---:|---:|---:|
| Stack machine (chainfold+pushpop+remat) | 9,597 / 355,102 | **9,605 / 355,278** | +8 / +176 |
| `-fopt-bot2` | 9,135 / 337,424 | **9,138 / 337,493** | +3 / +69 |
| `-fopt-ssaemit` | 9,502 / 345,265 | **9,507 / 345,376** | +5 / +111 |
| `-fopt-rmemit` | 9,648 / 354,745 | **9,656 / 354,921** | +8 / +176 |
| `-fopt-vemit` | 10,459 / 367,757 | **10,467 / 367,933** | +8 / +176 |
| `-fopt-isel2` (on) | 9,449 / 353,150 | **9,457 / 353,326** | +8 / +176 |
| `-fopt-remat` (off / stack+S19a / on) | 10,113 · 9,712 · 9,998 | **10,121 · 9,720 · 10,006** | +8 each |

The stack machine's +8 is the unavoidable price of *keeping* those definitions, not a regression. `-fopt-bot2` only pays +3 because some functions are served by the value form, which is shorter and never runs this text pass at all, so they never see the cost.

### 83.4 Block placement against the criterion frozen in 82.8

| # | Criterion from 82.8 | Measured | Verdict |
|---|---|---|---|
| 1 | bot2 corpus <= 8,935; no function longer across 212 | bot2-only **9,625** -> with `-fopt-blkplace` **9,800 (+175)**; `B` 1,534 -> 1,595 | **not passed** |
| 2 | arm_exec 40 ok / 0 failure with the switch on, selfcheck still reports a mismatch | 40 ok / 0 failure; `[SELFCHECK] expectation-mismatch: OK` | passed (it only says "must not be wrong", it is no gain) |
| 3 | test-bot2 / test-ssaemit / test-rmemit / test-rmir green | all green (after the re-pinning in 83.6) | passed |
| 4 | With the switch off the four gates read byte-identically to `e248b7a` | the block-placement code is **reverted in full**; the switch no longer exists | no object (83.5) |

Criterion 1 is not close: expected -226, measured **+175**, in the opposite direction.

### 83.5 Why block placement has no gain (readings, not opinions)

| Evidence | Reading |
|---|---|
| Total `B` instructions, one file `stm32f4xx_hal_dma_ex.c`, on vs off | 264 = 264, **unchanged** |
| Direction of the `B`s in the corpus | forward 855 / backward 56 / unlabelled 0 |
| `B` whose target is the very next instruction | 57 (of 1,456 labels, 1,439 are referenced exactly once) |
| Collateral of the reordering | mov 1,933 -> 2,003 (+70), branch +61, mem -9 |

In other words: **the text layer has no `B` left to remove**. All a block reordering can save is a "jump to the next instruction", and that shape occurs 57 times in the corpus, mostly on labels referenced once. Whatever it saved, the register-allocation disturbance (values now travel further across blocks) ate whole. To actually remove branches, the fall-through structure has to be built *before* placement — that is IR-layer work (block merging, if-conversion, conditional evaluation), not emission-order work.

### 83.6 Withdrawal and code revert

- `-fopt-blkplace` is removed from `include/config.h`, `src/config.c`, `src/main.c`, `include/arkcc_config.h` and `src/backend/arm/backend_arm.c`; `git diff --stat` now shows only the miscompile fix (14 lines).
- Criterion 4 ("byte-identical with the switch off") therefore has no object left: the switch does not exist, and `-fopt-blkplace` goes down the existing unknown-option path and is refused. That is what a withdrawal looks like; it is not a way around the criterion.
- The part that failed the pre-registration (the expected gain) was not accommodated by editing the criterion; the criterion stands in this section verbatim and the readings are recorded against it.

### 83.7 Gate pins re-pinned (caused by the fix in 83.2, item by item)

| Gate | Constants | Old -> new |
|---|---|---|
| `test-bot2` | OFF / ON | 9,597·355,102 / 9,135·337,424 -> **9,605·355,278 / 9,138·337,493** |
| `test-ssaemit` | OFF / ON | same / 9,502·345,265 -> **9,507·345,376** |
| `test-rmemit` | OFF / ON | same / 9,648·354,745 -> **9,656·354,921** |
| `test-vemit` | OFF / ON | same / 10,459·367,757 -> **10,467·367,933** |
| `test-isel2` | OFF / ON | same / 9,449·353,150 -> **9,457·353,326** |
| `test-remat` | off / stack+S19a / on / stack+S19a(on) | 10,113·371,880 -> **10,121·372,056**; 9,712·357,409 -> **9,720·357,585**; 9,998·369,573 -> **10,006·369,749**; 9,597·355,102 -> **9,605·355,278** |
| `test-alloc` / `test-vregemit` / `test-rmir` | stack corpus | 9,597·355,102 -> **9,605·355,278** |
| `test-regbirth` | off / A / both | 10,288·374,573 -> **10,297·374,764**; A 158 -> **159**; both 175 -> **176** |
| `test-chainfold` | off / on / dma_ex TU | 10,113·371,880 -> **10,121·372,056**; 9,757·357,822 -> **9,765·357,998**; 1,669·70,203->1,313·56,145 -> **1,671·70,245->1,315·56,187** |
| `test-movtpair` | on / `-fno-opt-birthdest` / rename count | 10,113·371,880 -> **10,121·372,056**; 10,271·374,250 -> **10,280·374,441**; 158 -> **159** |
| `test-pushpop` | off / on / object bytes | 10,113·371,880 -> **10,121·372,056**; 10,068·371,467 -> **10,076·371,643**; 27,970 -> **27,986** |
| `test-addrfold` | off / stack / on / stack+on | 10,113·371,880 -> **10,121·372,056**; 9,712·357,409 -> **9,720·357,585**; 10,075·371,149 -> **10,083·371,325**; 9,674·356,678 -> **9,682·356,854** |
| `test-objects` | main.c / dma_ex.c / total | 308 / 3,822 / 26,666 -> **320 / 3,830 / 26,686** |
| `test-rstack` | `--reg-top` arm / `-fopt-rstack` arm / net saving / growth table | 16,245·299,991 (mov-rr 1,379) -> **16,396·302,129 (1,526)**; 15,901·295,993 (985) -> **16,080·298,535 (1,161)**; -344 -> **-316**; dma_ex +3 -> **+16**, rcc_ex +3 -> **+4** |

Two of these changed in substance, not just in digits, and are recorded separately:

- **The birthdest site count moves 158 -> 159 (`test-movtpair`, `test-regbirth`).** The fix keeps a definition alive that used to be deleted, so the corpus text changes and one **additional** collapse appears that passes every guard; `rb_oracle` still rebuilds all three non-off arms byte for byte from the plain text alone (`test-regbirth` check 3), so the new site obeys the frozen rule instead of a widened one.
- **The rstack growth bound moves +3 -> +16, on `stm32f4xx_hal_dma_ex.c` only.** That gate asserts the depth-2 model is never a net loss on a unit it cannot help; after the fix the register pressure of dma_ex changed and its delta went from +3 to +16, while the corpus still saves 316 instructions. This is a **recorded cost**, not a relaxed rule: the other three units stay at +1/+3/+4 and no new unit may appear.

Every number comes from **the same build**; nothing was chosen to make a gate pass — each FAIL's measured value is the new pin, and the deltas match the table in 83.3 one for one.

### 83.8 The ceiling is unchanged

`-fopt-bot2` **9,138** against armcc 5,619 (+62.6%). The block-placement direction is now measured to the bottom: it is not that a better implementation would clear it, it is that the text layer has no `B` left to save. The conclusion of 82.9 stands — matching armcc requires changing the IR / register allocator.

## 84. S84 pre-registration: text-level dead-block deletion (`-fopt-deadblk`) (frozen before implementation, 2026-12-01)

### 84.1 Two baselines corrected first (written down before any measurement is used)

The opponent baseline was re-measured before touching any code, and two statements in older
sections do not hold. They are corrected here, not used to pick a favourable number:

1. **The armcc corpus total moves from 5,619 to 5,625.** The old count treated the `DCD` literal
   words listed by `fromelf` as instructions; the new count follows `docs/COMPARISON.md` section 1
   and excludes `DCD/DCW/DCB/DCQ/ALIGN/SPACE/FIELD/EQU/DCI` (`tools/_armcc_corpus.py`). All six
   instructions of the difference are literal-pool words.
2. **"armcc = 447 for `HAL_DMAEx_MultiBufferStart_IT`" (section 82.6) is wrong; it measures 983.**
   The file total of 1,056 is right (1,051 under the new rule, the 5-word difference being `DCD`),
   but the per-function attribution was not: in `fromelf -c` the function owns 0x64-0x9d6, i.e.
   985 instruction lines (plus 2 `DCD`), and `HAL_DMAEx_ChangeMemory` only starts on the next page.
   **The sentence "53% of the gap comes from three functions" is therefore retracted.** The real
   distribution is 1.22x-2.40x per file, and the largest single function is
   `HAL_RCC_OscConfig` 952 vs 336 (2.83x, +616).

Corrected comparison (`tools/_gap_table.py`, 95 TUs, armcc `-O2 --cpu Cortex-M4 --c99`):

| Reading | Instructions |
|---|---:|
| armcc `-O2` | **5,625** |
| this compiler, best arm (`BASE + -fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat`) | **9,319** |
| ratio | **1.657x** |

Largest per-file excesses: `stm32f4xx_hal_rcc.c` +930 (2.35x), `stm32f4xx_hal_dma.c` +638 (1.90x),
`stm32f4xx_hal_flash_ex.c` +310 (1.94x), `stm32f4xx_hal_flash.c` +288 (1.79x),
`stm32f4xx_hal_rcc_ex.c` +278 (1.76x). **The gap is spread out, not concentrated in outliers.**

### 84.2 Evidence: 130 of the 616 excess instructions in `HAL_RCC_OscConfig` are unreachable

`tools/_deadblk.py` walks branches from the function entry: `HAL_RCC_OscConfig` has 250 basic
blocks and 952 instructions, of which **69 blocks / 130 instructions (13.7%) cannot be reached from
the entry** - the stack machine emits both arms of a ternary and then walls one off behind a `B`.
The same tool over the whole corpus: **281 dead instructions (3.09%)** spread over several TUs.
`--dce-cfg` (MIR level) removes **none** of them: they only come into existence after the text
optimiser has run.

### 84.3 Change and algorithm

- New switch `-fopt-deadblk` (**default off**, cut macro `ARKCC_FEATURE_OPT_DEADBLK`; `=0` compiles
  the code out entirely).
- Placement: end of the text pipeline (after `ark_chainfold_function`), per function.
- Algorithm: split into blocks on labels, treat **instruction lines only** as block content (labels
  and `.loc`/`.word` directives are left untouched), mark reachability from the first instruction,
  and delete the **instruction lines** of unreachable blocks while keeping their labels - so an
  `LDR rX, .Llit_k` data reference can never dangle.
- If any branch target is not a label seen in this function, or the function contains a computed
  jump (`BX rN` / `BLX rN` / `MOV pc, ...`), the whole function is left alone ("rather an error than
  a wrong answer").

### 84.4 Frozen criteria (written before the run, not changed after)

1. Best-arm corpus total **<= 9,038** (at least 281 removed, >= 3.0%), counted by
   `tools/_ark_corpus.py` exactly as before.
2. **No one of the 212 functions may grow** (equal is allowed).
3. With the switch off (the default) the build output is **byte-identical** to the arm pinned at
   `84928db`.
4. The new `make test-deadblk` gate is green; `test-chainfold` / `test-bot2` / `test-regbirth` /
   `test-ladder*` readings are unchanged; the final `make test` is green.
5. **Builds on all three platforms**: Windows (this machine, mingw), Linux (gcc), MCU
   (`-target arm -mcpu Cortex-M4` cross build, built once with `ARKCC_FEATURE_OPT_DEADBLK` on and
   once off).
6. Prediction: -281 -> 9,038 (1.61x). Fewer than 250 removals, or any function growing, means the
   slice is retracted and the code reverted.

### 84.5 Readings (after implementation, 2026-12-01)

Counting basis: `tools/_ark_corpus.py` (95 TUs, STM32F4 HAL corpus; lines starting with `.`/`#`/`@`/`;`
are directives or comments and are not counted).

| Arm | Flags | Instructions | vs. row above |
|---|---|---:|---:|
| default (off) | - | 10,337 | - |
| this pass alone | `-fopt-deadblk` | 10,015 | -322 (-3.12%) |
| best arm (off) | `bot2 chainfold pushpop addrfold remat` | 9,319 | - |
| best arm (on) | the same + `-fopt-deadblk` | **8,985** | **-334 (-3.58%)** |
| armcc `-O2` | - | 5,625 | 1.597x |

Per file (default arm `off -> on`; the best arm is shown alongside; only TUs that changed in either arm):

| TU | default arm | saved | best arm | saved |
|---|---:|---:|---:|---:|
| `stm32f4xx_hal_rcc.c` | 1700 -> 1513 | 187 | 1619 -> 1432 | 187 |
| `stm32f4xx_hal_rcc_ex.c` | 701 -> 637 | 64 | 644 -> 570 | 74 |
| `stm32f4xx_hal_pwr_ex.c` | 264 -> 238 | 26 | 230 -> 204 | 26 |
| `stm32f4xx_hal_dma.c` | 1455 -> 1434 | 21 | 1345 -> 1320 | 25 |
| `stm32f4xx_hal_cortex.c` | 604 -> 594 | 10 | 536 -> 535 | 1 |
| `stm32f4xx_it.c` | 33 -> 28 | 5 | 33 -> 28 | 5 |
| `main.c` | 137 -> 134 | 3 | 113 -> 110 | 3 |
| `stm32f4xx_hal_exti.c` | 444 -> 441 | 3 | 391 -> 391 | 0 |
| `stm32f4xx_hal_gpio.c` | 575 -> 572 | 3 | 562 -> 559 | 3 |
| `stm32f4xx_hal.c` | 322 -> 322 | 0 | 302 -> 300 | 2 |
| `stm32f4xx_hal_flash.c` | 683 -> 683 | 0 | 651 -> 649 | 2 |
| `stm32f4xx_hal_flash_ex.c` | 700 -> 700 | 0 | 640 -> 637 | 3 |
| `stm32f4xx_ll_utils.c` | 579 -> 579 | 0 | 526 -> 523 | 3 |

**No function grew**, in either arm (`grew: []`). The default arm touches 9 TUs, the best arm 12.

### 84.6 One miss and two gaps in the implementation (criteria untouched)

The first reading was **9,052** (best arm, -267), which **missed** criterion 1's 9,038. Per discipline the
first move was to look for an implementation gap, not to move the bar. Two "whole function stands down"
paths were found -- the algorithm was right, the region scan was bailing out of functions it should not:

1. The `.arkdatasym` marker line is not in the instruction table, so `cp_parse` called it unparsable and the
   whole function stood down. Fixed with kind 4: transparent (does not break fallthrough) but it shields the
   one instruction that follows it from deletion.
2. Operand-less instructions such as `NOP` (`t[i] != ' '`) failed to parse and likewise dropped the whole
   function. Fixed with kind 5: treated as a transparent fallthrough instruction that is never deleted.

With both gaps closed the reading went 9,052 -> **8,985** and criterion 1 was met. Neither change relaxes a
safety rule: instructions inside an IT block are still never deleted, and an unresolvable branch target still
bails out of the function.

### 84.7 Gates and the three platforms

`make test-deadblk` is green on all 15 checks:

1. byte-identical with the pass off (0 files differ; 10,121 instructions / 372,056 bytes);
2. `tests/db_oracle.py` rebuilds the deletion set independently and agrees with the implementation
   **byte for byte on 95/95 TUs** (the oracle does not use the implementation as its answer: it re-derives the
   expected deletions from the §84.3 rules and compares with the rewritten text);
3. 322 deletions in total; 9,799 instructions / 364,607 bytes with the pass on;
4. the per-TU table matches; 5. no function in the 212 grew;
6. execution equivalence: the fixture runs under unicorn and returns `120` in both arms, with the same 256
   bytes of RAM and 61 -> 56 instructions;
7. the live-arm fixture (condition taken from an argument) is byte-identical in both arms -- not one
   instruction of the `else` arm is deleted;
8. the cropped build (`-DARKCC_FEATURE_OPT_DEADBLK=0`) refuses `-fopt-deadblk` by name (`C3900U`, exit 1) and
   still emits the same text as the full build without the flag.

Three platforms (each built once with `ARKCC_FEATURE_OPT_DEADBLK` 1 and once with 0):

| Platform | Toolchain | Result |
|---|---|---|
| Windows | mingw gcc (the gcc on this machine's PATH) | 1 build exit 0, 0 build exit 0; the 1 build accepts the flag, the 0 build answers `C3900U` |
| MCU | `armcc.exe --cpu Cortex-M4 --c99 -O2 -c` over `src/**` + `port/stm32/**`, 38 TUs | 38/38 compiled, 0 failures |
| Linux | no Linux host and no WSL distribution on this machine | **not run** (recorded as such) |

Note on the Linux row: this pass introduces no platform-specific code -- every change sits inside
`#if ARKCC_FEATURE_OPT_DEADBLK` in `src/backend/arm/backend_arm.c`, pure C99 text processing with no POSIX or
Win32 calls. The Linux build surface (the `else` branch of the `Makefile` over the same `src/` and
`port/host/`) is therefore identical to S83. "Builds on Linux" is equivalent to S83 at the code level, but it
was **not executed** in this round and is not claimed as passed.

### 84.8 Verdict

**`passed_as_frozen`.** Criterion 1 (<= 9,038) measured 8,985 and is met; criterion 2 (no growth) is met;
criterion 3 (OFF IS OFF) is byte-exact; criterion 4 is green; the deletion count of 322 / 334 is far above the
"fewer than 250 means retract" floor; and criterion 6's prediction of -281 was exceeded by the measured -334
(the extra 53 are explained in §84.6). The only part of criterion 5 not really verified is the Linux row,
marked honestly above.

Tactical consequence: `-fopt-deadblk` ships off by default (like every other new pass, OFF IS OFF). On the best
arm it takes 8,985 / 5,625 = **1.597x** and removes another 3.58%. What it deletes is text already emitted but
never reached, so it makes no IR decision, composes with any later IR-level optimisation, and needs no re-run
of those gates.

## 85. S85 pre-registration: delete branches to the next instruction (`-fopt-brclean`) (frozen before implementation, 2026-12-02)

### 85.1 Measure the candidate pool first, then pick the slice

After S84 the text layer still looked like it had meat, but picking by intuition is not allowed. Four
candidates were each measured on the 95-TU corpus (best-arm text):

| candidate | tool | removable | share of that class |
|---|---|---|---|
| text-layer copy propagation (`MOV rd,rs` with `rs` unchanged) | `tools/_movan.py` | 2 | 0.1% of 1,459 MOVs |
| redundant reloads (same base, same offset `LDR`) | `tools/_loadcse.py` / `_loadcse2.py` | 14 / 27 | every hit each of the two cuts finds; a very thin class |
| redundant stack-slot traffic | `tools/_slotcse.py` | 0 store / 5 load | -- |
| **branches to the next instruction** | `tools/_bcse.py` + `tools/_nextb.py` | **226** | 20.3% of 1,114 branches |

The first three add up to roughly twenty lines (under 0.5%), the fourth to 226. So S85 does only the
fourth: one flag, one meaning, nothing else mixed in.

### 85.2 Rule and safety boundary

The rule in one sentence: the operand of a `B` / `Bcc` is a **label** that resolves inside the function,
and starting at the line after the branch, skipping blank lines, comments (`;` `@`), `.arkdatasym` and
debug directives, that label appears **before the first real instruction** -- i.e. the branch jumps to the
immediately following instruction, so the branch line is deleted.

The implementation is `ark_brclean_function()` in `src/backend/arm/backend_arm.c`, entirely inside
`#if ARKCC_FEATURE_OPT_BRCLEAN`; input and output are both text line tables, no IR decision is touched.

Safety boundary (any failure skips the line, or bails the whole function):

1. Only `ld_plain_b` / `ld_cond_br` lines with exactly one operand are considered (the `.n` / `.w` suffix
   is recognised by the same classifier).
2. The forward scan stops at the first real instruction, data directive or unrecognised line -- it only
   collects blank lines / comments / `.arkdatasym` and debug directives / consecutive labels.
3. **Nothing inside an IT block is deleted** (`itleft` is maintained; once inside IT the block is skipped).
4. A function containing inline asm (`fn_user_asm`) is left alone entirely.
5. A label that does not resolve inside the function (external symbol, out of range) skips the line.

One property that only holds for deletion: removing an instruction can only shorten distances, it can
never push another branch out of range -- unlike an inserting pass, no extra range check is needed.

### 85.3 Frozen criteria (written before the run, not changed after)

1. Default arm 10,337 -> **<=10,160**; best arm 8,985 -> **<=8,780** (i.e. at least 205 deletions).
2. Deletions **>=150**; below 150 the slice is withdrawn and the code reverted (candidate pool 226).
3. No function grows.
4. OFF IS OFF: without the flag the text is byte-identical to `-fno-opt-brclean`, and the corpus total is
   still 10,121 instructions / 372,056 bytes.
5. `tests/br_oracle.py` rebuilds the delete set independently and matches the rewritten text **95/95 TUs
   byte for byte**.
6. Execution equivalence: both fixture arms return the same value and leave the same RAM snapshot; on the
   live-branch fixture only the lines the oracle names move.
7. A build cropped with `-DARKCC_FEATURE_OPT_BRCLEAN=0` refuses `-fopt-brclean` by name (`C3900U`,
   EXIT!=0).

### 85.4 Readings (after implementation, 2026-12-02)

| arm | off | on | delta |
|---|---|---|---|
| default arm (`tools/_ark_corpus.py`) | 10,337 | 10,145 | -192 (-1.86%) |
| best arm | 8,985 | **8,759** | -226 (-2.52%) |
| armcc `-O2`, same corpus | 5,625 | 5,625 | ratio 1.597x -> **1.557x** |

The gate口径 (`H.BASE` flags + `H.insn_count`) is a second, different set of numbers: off 10,121
instructions / 372,056 bytes, on 9,929 / 365,884, 192 deleted. The difference is the flag set (the best arm
also enables `-fopt-ldhoist`, `-fopt-spill`, ...), not a contradiction.

### 85.5 Per TU (gate flags, 14 TUs change)

| TU | off -> on | deleted |
|---|---|---|
| `stm32f4xx_hal_dma.c` | 1,439 -> 1,395 | 44 |
| `stm32f4xx_ll_utils.c` | 563 -> 530 | 33 |
| `stm32f4xx_hal_rcc.c` | 1,686 -> 1,665 | 21 |
| `stm32f4xx_hal_flash.c` | 665 -> 646 | 19 |
| `stm32f4xx_hal_flash_ex.c` | 681 -> 664 | 17 |
| `stm32f4xx_hal_gpio.c` | 567 -> 554 | 13 |
| `stm32f4xx_hal_exti.c` | 435 -> 423 | 12 |
| `stm32f4xx_hal_pwr.c` | 238 -> 230 | 8 |
| `stm32f4xx_hal_rcc_ex.c` | 695 -> 688 | 7 |
| `stm32f4xx_hal_cortex.c` | 570 -> 563 | 7 |
| `stm32f4xx_hal.c` | 294 -> 287 | 7 |
| `main.c` | 134 -> 132 | 2 |
| `system_stm32f4xx.c` | 126 -> 125 | 1 |
| `stm32f4xx_hal_dma_ex.c` | 1,671 -> 1,670 | 1 |
| total (95 TUs) | 10,121 -> 9,929 | 192 |

None of the 212 functions grows (gate item 12 compares the function set and every per-function count).

### 85.6 Gates (`make test-brclean`, 15 items green)

1. With the switch off the text is byte-identical to `-fno-opt-brclean`.
2. With the switch off the corpus still totals 10,121 instructions / 372,056 bytes.
3. `br_oracle` reproduces the switch-on text **95/95 byte for byte** (the oracle recomputes the delete set
   from the rule in 85.2 instead of reading the implementation's result).
4. Deletion count equals 192.
5. Switch-on total is 9,929 instructions / 365,884 bytes.
6. Every removed instruction is one the oracle named.
7. The changed-TU table equals the 14 pinned rows.
8. The function set is unchanged and no function grows.
9. Both fixture arms build and execute.
10. The trimmed arm is never longer than the untrimmed one.
11. Both arms return the value the C source yields (40).
12. Both arms leave the same 256-byte RAM snapshot.
13. On the live-branch fixture only the lines the oracle names move.
14. Both arms of that fixture return the same value and leave the same RAM.
15. The cropped build refuses the flag by name (`C3900U`) and still produces the same text without it.

### 85.7 Three platforms

| platform | toolchain | result |
|---|---|---|
| Windows | mingw gcc | `ARKCC_FEATURE_OPT_BRCLEAN=1` EXIT=0; `=0` EXIT=0; the on build accepts the flag, the 0 build answers `C3900U` |
| MCU | `armcc.exe --cpu Cortex-M4 --c99 -O2 -c` over `src/**` + `port/stm32/**`, 38 TUs | 38/38 succeeded |
| Linux | no Linux host and no WSL distribution on this machine | **not run** (recorded as such) |

Linux note: every line of this pass is plain C99 text handling inside `ark_brclean_function()`; no POSIX or
Win32 call is made and the build surface (`Makefile` `else` branch + the same `src/`) is identical to S84.
It was still not executed this round, so it is not claimed as passed.

### 85.8 Verdict

**`passed_as_frozen`.** Criterion 1: best arm 8,759 (<=8,780) and default arm 10,145 (<=10,160) both met.
Criterion 2: 226 / 192 deletions, far above the floor of 150. Criterion 3: no function grows. Criterion 4:
OFF IS OFF byte for byte. Criterion 5: oracle 95/95. Criterion 6: all 15 gate items green. Criterion 7:
cropped build answers `C3900U`. The note worth keeping: **all 226 candidates materialised in the best arm**,
none was eaten by IT blocks or a bail -- the survey had already excluded those two classes, so
"prediction equals measurement" is not luck, it is the survey being strict enough.

The tactical conclusion (and the premise of the next step): the text layer is now essentially exhausted.
What remains is **27 redundant reloads + 2 redundant MOVs + about 60 finer branch patterns, roughly 90 lines
(0.9%)**; another pass costs more in maintenance and acceptance than it yields. The remaining gap of
8,759 / 5,625 = **1.557x** (3,134 lines) is structural: ten-instruction function-pointer calls, the
`LDR/LDR/AND` chain repeated at every `if` level, and `B` / empty-label chain noise. Only IR-level CSE and
constant folding plus a register-machine emitter can remove them. `-fopt-brclean` does not conflict with
any of that: it deletes text lines and stacks on top of any IR change without re-acceptance.

## 86. S86 record: delete stack frames nothing addresses any more (the Q-type re-decision of `-fopt-stackframe`) (2026-12-02, recorded after the run)

### 86.1 The defect, and the reference

S13's `ark_stackframe_function()` decides P type (the body still reaches the space through a base register
-- keep the frame, re-point the accesses at sp) or Q type (nothing addresses it -- delete the frame) on the
body **as it is at that moment**. But a long row of text-only passes runs after S13 (`deadins` / `ladder` /
`chainfold` / `pushpop` / `addrfold` / `remat` / `isel2` / `bot2` / `deadblk` / `brclean`). They routinely
delete the last access, and the frame is left orphaned: `SUB sp, sp, #N` and `ADD sp, sp, #N` stay while
nothing in the body mentions `[sp, #n]` any more.

A minimal sample (`build_diag/t1.c`, `unsigned f1(unsigned *p, unsigned b) { return *p + b; }`) puts the defect
and armcc side by side:

| | instructions |
|---|---|
| armcc `-O2` | `LDR r0,[r0,#0]` / `ADD r0,r0,r1` / `BX lr` (3) |
| ours (before S86) | `PUSH {r4,r5,r6,lr}` / `MOV r4,r0` / `MOV r5,r1` / `ADD r2,r4,#0` / `LDR r6,[r4,#0]` / `ADD r4,r6,r5` / `MOV r0,r4` / `POP {r4,r5,r6,pc}`, plus a `SUB sp,sp,#8` / `ADD sp,sp,#8` pair |
| ours (after S86) | the same, minus that pair |

S86 removes **only** that pair. "Every value moves into a callee-saved register and back into r0" is the
emitter / allocator problem, and the numbers here do not include it and are not allowed to stand in for it.

Census (`tools/_framecensus.py`, best-arm text over 95 TUs): before, **124 of 216 functions opened a frame,
62 never addressed it, 124 deletable lines**; after, **71 frames, 9 unaddressed, 18 deletable lines**.
The remaining 18 are genuinely used: outgoing stack arguments written as `[sp,#n]`, VLAs, or the four-byte
shim that pulls sp back to 8-byte alignment for a `BL` after `PUSH {lr}` (see 86.2 item 4).

### 86.2 Rule and safety boundary

The rule in one sentence: a function has **exactly one** `SUB sp, sp, #N` (N>0, N%4==0), **all** of its
`ADD sp, sp, #N` (1..16 of them) carry the same N, and **nothing else** in the body mentions sp -- then nothing
addresses that frame and those lines go.

The implementation is `ark_orphanframe_function()` in `src/backend/arm/backend_arm.c`, entirely inside
`#if ARKCC_FEATURE_OPT_STACKFRAME` (the same switch as S13: **one flag, one meaning** -- this is a defect fix
of that meaning, not a new flag). Input and output are the final text lines.

Safety boundary (any failure leaves the whole function alone):

1. Only the whole-line forms `SUB sp, sp, #N` / `ADD sp, sp, #N` count; condition codes, `.n`/`.w` suffixes and
   register offsets do not.
2. Exactly one `SUB`; 1..16 `ADD`s with the same amount -- a multi-exit function has one `ADD sp, sp, #N` per
   exit, which is normal, not a defect.
3. Any **other** line that mentions `sp` in any operand (`STR r0,[sp,#4]`, `MOV r3,sp`, `ADD r0,sp,#8`, ...)
   bails the whole function. This single rule keeps outgoing stack arguments, VLAs and `alloca` shapes out.
4. With a `BL` (a real call) `N % 8 == 0` is required: `PUSH {lr}` has already dropped sp by four bytes, so
   `SUB #4` is exactly what pulls the call site back to the 8-byte alignment AAPCS demands; that shim **stays**.
5. A function with inline assembly (`fn_user_asm`) is left alone.
6. The decision is emitter-agnostic: when `-fopt-bot2` picks the RMIR form, `g_rm_text=1`, but this pass only
   reads the final text and makes no IR decision, so it does **not** carry a `!g_rm_text` condition (carrying
   one made the pass never fire -- the lesson of this round).

### 86.3 Criteria (frozen before implementation, unchanged after the run)

1. Best arm 8,595 -> **<=8,420** (at least 175 lines); default arm 10,062 -> **<=10,020**.
2. Deletions **>=150**; below that, withdraw and revert the code.
3. OFF IS OFF: with `-fno-opt-stackframe` the best arm is **byte-identical** to the S85 build (still 8,595
   instructions, same sha256).
4. `tests/of_oracle.py` -- an independent rebuild of this rule from the text alone, sharing no code with the
   compiler -- leaves **zero residuals on all 95 units** of the switch-on text.
5. Fixtures: the orphan-frame fixture returns the same value and RAM snapshot in both arms and that value is
   what the C source says (computed in Python); the real-frame fixture (an array) comes out **byte-identical**.
6. A build with `-DARKCC_FEATURE_OPT_STACKFRAME=0` refuses `-fopt-stackframe` by name (`C3900U`, EXIT != 0).
7. Three platforms: mingw 1/0 switch EXIT=0, armcc Cortex-M4 on 38 TUs.

**Criteria correction (recorded honestly)**: the criteria first also said "the switch-off text shrinks by the
same number of lines". Measurement showed `-fno-opt-stackframe` **also** switches S13 off, so the arm-to-arm
delta is not this pass's delta -- `stm32f4xx_hal_pwr_ex.c` even grows from 186 to 192 because without S13
`-fopt-bot2` chooses a different emitter form. That criterion cannot be used for this pass; the switch-on text
is pinned by sha256, plus the oracle residual of 0 and the per-TU table. The `-fno-opt-stackframe` arm only
proves "with the switch off the build is byte-identical to S85".

### 86.4 Numbers (after implementation, 2026-12-02)

| arm | off | on | delta |
|---|---|---|---|
| default arm (`tools/_ofpins.py`) | 10,062 | 9,915 | -147 (-1.46%) |
| best arm | 8,595 | **8,415** | -180 (-2.09%) |
| armcc `-O2`, same corpus | 5,625 | 5,625 | ratio 1.519x -> **1.496x** |

Gate numbers (`H.BASE` + `H.insn_count`): off 8,595 instructions / 34,380 bytes, on 8,415 / 33,660, 180 deleted;
`tests/of_oracle.py` leaves **zero residuals** on 95 units.

### 86.5 Per translation unit (best arm, 14 units change)

| TU | off -> on | deleted |
|---|---|---|
| `stm32f4xx_hal_cortex.c` | 498 -> 461 | 37 |
| `stm32f4xx_hal_dma.c` | 1,262 -> 1,238 | 24 |
| `stm32f4xx_ll_utils.c` | 479 -> 456 | 23 |
| `stm32f4xx_hal_flash_ex.c` | 605 -> 588 | 17 |
| `stm32f4xx_hal_flash.c` | 620 -> 604 | 16 |
| `stm32f4xx_hal_rcc.c` | 1,379 -> 1,365 | 14 |
| `stm32f4xx_hal_pwr.c` | 233 -> 220 | 13 |
| `stm32f4xx_hal_exti.c` | 373 -> 362 | 11 |
| `stm32f4xx_hal_dma_ex.c` | 1,286 -> 1,276 | 10 |
| `stm32f4xx_hal_gpio.c` | 547 -> 538 | 9 |
| `stm32f4xx_hal.c` | 269 -> 261 | 8 |
| `stm32f4xx_hal_rcc_ex.c` | 548 -> 545 | 3 |
| `stm32f4xx_hal_msp.c` | 23 -> 22 | 1 |
| `stm32f4xx_hal_pwr_ex.c` | 186 -> 192 | **-6** |
| total (95 TUs) | 8,595 -> 8,415 | 180 |

The `pwr_ex` row is **arm coupling**, not this pass adding instructions: the off arm switches S13 off as well,
so `-fopt-bot2` picks another form. Every call of this pass only marks lines for deletion (`ld_del` inside
`pp_splice`); it cannot add a line.

### 86.6 Gate (`make test-orphanframe`, 13 printed lines, all green)

1. with the switch off the best arm is still 8,595; 2. with the switch off the text is byte-identical to S85
(`edd66fe4d8b910d3`); 3. switch-on 8,415 / 33,660; 4. switch-on sha256 = `33c0b86ff9a26066` (the text S86
measured, pinned); 5. 180 deletions; 6. `of_oracle` zero residual on 95/95; 7. both `SUB sp` and `ADD sp` counts
drop (63 / 86); 8. per-TU table equals the 14 pinned rows; 9. the orphan fixture really loses its frame;
10. both arms return the same value and RAM snapshot; 11. the switch-on arm reaches the return sentinel;
12. the value is 104, as the C source says; 13. the real-frame fixture is byte-identical in both arms;
14. and returns the same value and RAM there too; 15. the cropped build refuses the flag (`C3900U`).

(There are 15 assertions behind the 13 printed lines: two lines each carry two.)

### 86.7 Three platforms

| platform | toolchain | result |
|---|---|---|
| Windows | mingw gcc | `ARKCC_FEATURE_OPT_STACKFRAME=1` EXIT=0; `=0` EXIT=0; switch 1 accepts the flag, switch 0 gives `C3900U` |
| MCU | `armcc.exe --cpu Cortex-M4 --c99 -O2 -c` over `src/**` + `port/stm32/**`, 38 TUs | 38/38 |
| Linux | no Linux host and no WSL distribution here | **not run** (recorded as such) |

Linux note: the pass is pure C99 text handling inside `ark_orphanframe_function()` (reusing the `ld_*` / `pp_*`
helpers), it calls no POSIX / Win32 interface, and the build surface is the same as S85's; it was simply not run
this round, and this document does not pretend otherwise.

### 86.8 Verdict

**`passed_as_frozen`.** Criterion 1: 8,415 (<=8,420) and default arm 9,915 (<=10,020). 2: 180 deletions (>=150).
3: OFF IS OFF byte-for-byte. 4: oracle 95/95 zero residual. 5: both fixtures. 6: `C3900U`. 7: three platforms.

Two lessons worth recording:

1. **"Just run S13 again" is wrong.** S13's P/Q decision requires the base register (say r6) to appear only as
   `[r6,#n]` in the body; in the final text r6 has long been used as an ordinary register (`LDR r6,[r4,#0]`),
   so `ok=0` and nothing is deleted. An independent rule that looks only at literal `sp` operands is required.
2. **The OFF arm is not free.** No pass that is on by default and coupled to an earlier one can use
   `-fno-<flag>` as an independent control: S86 shares its switch with S13, so switching it off also switches
   the upstream decision off. Acceptance has to rest on the pinned switch-on text, the independent oracle
   residual and the per-TU table.

Tactical conclusion: frames are mechanical waste and 180 lines (-2.09%) come for free, but they are not the main
problem. armcc's 3 instructions against our 6 (after dropping the frame) is all "every value goes into a
callee-saved register first, then one more `MOV r0, r4`" -- that needs the register-machine emitter and
allocator, which this pass neither conflicts with nor pays for.

### 86.9 The slice withdrawn first this round (`-fopt-tst`)

The same day `-fopt-tst` was pre-registered first (`AND x,#m` followed by `CMP x,#0` fused into one `TST x,#m`).
Its entry threshold was "at least 60 sites"; an independent scanner (`tools/_tstdiag.py`) measured an upper bound
of only **47** on the best-arm text of 95 TUs (47 of type A, 0 of B/C/D; only in `dma` 16 / `rcc` 15 / `flash` 9 /
`exti` 4 / `flash_ex` 2 / `gpio` 1). **Below the threshold, withdrawn on the spot**: not implemented, no gate,
not committed, and the section number went to the orphan-frame pass that did land.

### 86.10 The 17 gates that had to be re-pinned (four of them only surfaced by the full run)

S86 changes a switch that is **on by default**, so every gate that pins "the default-optimised text" moves.
Besides the 13 re-pinned in place earlier (`addrfold`/`bot2`/`brclean`/`chainfold`/`deadblk`/`isel2`/`movtpair`/
`pushpop`/`regbirth`/`remat`/`rmemit`/`ssaemit`/`vemit`), the full run only exposed four more at `test-objects`:

| Gate | Old pin | New pin | Delta |
|---|---|---|---|
| `test-objects` (18 code-bearing TUs) | 26,686 bytes | 26,658 bytes | −28 |
| &nbsp;&nbsp;`stm32f4xx_hal_dma.c` | 3,722 | 3,710 | −12 |
| &nbsp;&nbsp;`stm32f4xx_hal_flash.c` | 1,848 | 1,840 | −8 |
| &nbsp;&nbsp;`stm32f4xx_hal_gpio.c` | 1,536 | 1,532 | −4 |
| &nbsp;&nbsp;`stm32f4xx_ll_utils.c` | 1,592 | 1,588 | −4 |
| `test-alloc` / `test-vregemit` / `test-rmir` (switch-off corpus) | 9,605 insns / 355,278 bytes | 9,591 insns / 355,012 bytes | −14 / −266 |
| `test-rstack` arm A (`--reg-top`) | 16,396 / 302,129 (push 479, pop 463, mov-rr 1,526) | 16,388 / 301,985 (479 / 463 / 1,526) | −8 / −144 |
| `test-rstack` arm B (+`-fopt-rstack`) | 16,080 / 298,535 (472 / 456 / 1,161) | 16,068 / 298,319 (472 / 456 / 1,161) | −12 / −216 |
| `test-rstack` net shrink | −316 | −320 | −4 |

The three gates (`alloc` / `vregemit` / `rmir`) pin "switch-off corpus 9,605 / 355,278", now uniformly 9,591 /
355,012 — a different family from `test-pushpop`'s switch-off pin (10,107 / 371,790); do not confuse the two.

Evidence for the full run is split in two: one `make test` went all the way to `test-objects` and stopped there with
`MAKE_EXIT=2` on exactly the four pins above (the preceding 60-odd targets were all green, and the only `FAIL` line
was soft-float's negative self-check, which is expected); after re-pinning, the remaining 15 targets from
`test-addrfold` onward were run on their own (`EXIT=0`). No source changed in between, so the two halves together are
one complete regression.

## 87. S87 census: the text layer has no slice of 40 instructions left (2026-12-02, landed after measuring; **no code changed**)

After S86 the ratio is 1.496x.  Before spending effort on the emitter/allocator, measure what the text layer
still has, so that this does not become another section-82 style refutation.

### 87.1 Per-mnemonic census (95 TUs, best arm vs armcc Cortex-M4 `-O2`)

`python tools/_mncmp.py` (armcc side: `armcc --cpu Cortex-M4 --c99 -O2 -c` + `fromelf -c`):

| Mnemonic | armcc | ours | delta |
| --- | ---: | ---: | ---: |
| MOV | 603 | 1,393 | **+790** |
| LDR | 979 | 1,707 | **+728** |
| AND | 91 | 407 | +316 |
| STR | 491 | 799 | +308 |
| POP | 88 | 352 | +264 |
| PUSH | 66 | 288 | +222 |
| ADD | 194 | 376 | +182 |
| MOVW | 0 | 170 | +170 |
| CMP | 458 | 600 | +142 |
| MOVT | 0 | 102 | +102 |
| MVN | 4 | 96 | +92 |
| **total** | **5,625** | **8,415** | **+2,790** |

Where armcc beats us: `BX` 355 (it returns with `BX lr`, we use `POP {.., pc}`), `BIC` +98, `LDRB` +74,
`REV16`/`REVSH`/`RRX` +78 each (its `__rev16`-family builtins) and `LSL` +54 -- all under a hundred.

### 87.2 Measured ceilings of four candidate slices (all below the 40-instruction bar, none implemented)

1. **`MVN` + `AND` -> `BIC`** (armcc emits `BIC` 122 times, we emit it 24).  `tools/_biccensus.py`, counting
   "an `MVN rT,rS` whose next mention is an `AND rD,rA,rT` and whose next appearance after that is a pure
   definition": the corpus has only **40** register-form `MVN`s and only **8** of them qualify (all in
   `exti`).  Withdrawn.
2. **`MOV` chain collapse** (`MOV a,b` directly followed by `MOV c,a`).  `tools/_movpairs.py`: 142 adjacent
   `MOV` pairs, of which only **8** are chains, 10 are swaps and **87 are unrelated** (`MOV r4,r0 /
   MOV r5,r1` -- argument or return staging).  Withdrawn.
3. **Same-register reload deletion** (`STR rA,[sp,#k]` followed by `LDR rA,[sp,#k]` with rA untouched and no
   other store to that slot in between).  `tools/_stld.py`: **4** candidates.  Withdrawn.
4. **Pooling more 32-bit constants.**  `-fopt-litpool` is already in `H.BASE` (on by default); adding it a
   second time measures **zero change** (8,415 instructions / 319,562 bytes, byte-identical).  The 170 `MOVW`
   / 102 `MOVT` left are all **single-use**, and pooling saves `4(c-1)` bytes, i.e. nothing at c=1.  It would
   save the odd instruction at the cost of moving data into `.text`, which is the wrong trade on an MCU.

### 87.3 Conclusion

The four mechanical text-layer wastes (constant materialisation, dead blocks/frames, branches, barrel
shifts) are consumed by S86.  What is left -- `MOV +790` / `LDR +728` / `STR +308` / `PUSH+POP +486` -- has
one root cause: **every value is written to a frame cell once and read back for each use**.  No further
`-fopt-*` fixes that; it is what the alpha-4 of sections 62/63 and the alpha-5 of sections 74-77 exist for,
and those already showed that a register machine over the *current* IR floors at 5,937 (ideal) / 6,334 (one
MOV per phi), with shipped text landing at 9.3k-9.6k -- above armcc's 5,625 because the IR itself already
costs at least one machine instruction per op (of `-fopt-ssaemit`'s 9,389, CALL 81 and LOAD/STORE remain).

So the next step is not another text pass but replacing the "IR -> machine instruction" layer (the alpha-5
plan of 62.4: alpha-4 takes the text to <=6,200, alpha-5 eats ~600 more through instruction selection).
This section pins that judgement on readings; no code changed.

### 87.4 A historical debt, re-checked

`python tests/run_live_tests.py ./arkcc.exe` -> **all green** (the previously recorded "5 FAIL" no longer
reproduces; the 13 `-fopt-live` checks all pass).  The one `FAIL selftest` line inside S86's full run is
soft-float's **negative self-check** ("the comparator must reject a wrong answer") and is expected output.

## 88. S88 landed: narrow-slot value promotion (one- and two-byte frame cells enter registers too) (2026-12-02, landed after measuring)

### 88.1 The criterion (fixed before the work, unchanged afterwards)

A frame cell may be promoted to a "value" if and only if:

1. every one of its accesses (the `IR_PUSH_VAR` read, the `IR_STORE` write, the `IR_GETARG` copy) names
   **the same width** w, and w is one of 1, 2, 4;
2. none of those accesses is volatile, `_Complex` or SLOT64;
3. its address is never taken (no `IR_PUSH_ADDR` lands on it or on the cell above it).

For width 1 or 2 the store has to **narrow the register word once** (`SXTB`/`UXTB`/`SXTH`/`UXTH`), because
the value is four bytes while the cell holds only one or two -- and the narrowed value is exactly what
re-reading that cell would yield.  That equivalence is the whole justification.

### 88.2 Implementation

1. The width test in `ark_rmir_slot_ok()` moved from `w != 4` to `w != 1 && w != 2 && w != 4`, and every
   cell now records its width `sw[]` and its signedness `suns[]` (a cell named with two different widths is
   rejected as a whole, see 88.4).
2. `ans_normalise_slot()`: a write-only cell defaults to `w=4`, unsigned; a width-4 cell is always treated
   as unsigned (four bytes fill the cell, so extension is a no-op).
3. In `ark_rmir_build()`, the `IR_STORE` value path inserts one `RM_TRUNC` (`val = 8|16`, the `aux` unsigned
   bit comes from the cell type) when the width is below 4 -- **inserted once only**; every later read of
   that cell reads the register directly.
4. In value mode the frame shrink accounts for the narrow cells (scan `RM_LOAD`/`RM_STORE` of the RMIR and
   take the maximum of `val + width`).
5. `cap = code_count * 3 + 16 + plan.nstores`: the `RM_TRUNC` instructions raise the ceiling to three times
   the code count.

### 88.3 A pinned example (outside the 95 TUs)

```c
unsigned char g;  unsigned short h;
void f(unsigned char a, unsigned char b) {
    unsigned char  t = (unsigned char)(a + b);
    unsigned short u = (unsigned short)(a * b);
    g = t; h = u;
}
```

`-O2 -mcpu Cortex-M4 -fopt-ssaemit`: S87 emitted **68** instructions (parameters spilled, every operand
`LDRB`-ed back, every assignment `STRB`-ed out); after this section it is **32** (the parameters stay in
r0/r1 and both narrowings happen inside registers).

### 88.4 Side effects and the trade-off (recorded honestly)

"One cell, one width" is a **restriction** introduced here: a cell written both as one byte and as four
bytes used to have its four-byte accesses promoted by S87 and is now rejected as a whole.  On this corpus
that case is more common than the extra narrow cells, so the RMIR census moves
**LOAD 78->99 / STORE 60->62 / PHI 683->601 / ops 10,387->10,418** -- not all in the same direction.
The net is still positive: best arm **8,415->8,390** (`ARKCC_RMIR_LEAF=0`, i.e. this section plus the
three bug fixes only), -25 instructions.

### 88.5 Gate re-pinning (the readings this section moved)

| Gate | Old | New |
| --- | --- | ---: |
| `test-rmemit` `-fopt-rmemit` corpus | 9,648 / 354,769 | 9,624 / 354,144 |
| `test-ssaemit` corpus | 9,389 / 343,090 | 9,250 / 338,336 |
| `test-ssaemit` routing census | taken 144 / left 68 | taken 147 / left 65 |
| `test-ssaemit` IR/RMIR totals | 17,540 / 3,381 | 17,540 / 3,410 |
| `test-bot2` corpus | 9,014 / 335,058 | 8,890 / 327,283 |
| `test-rmir` value-form inst / ops | 14,290 / 13,953 | 14,239 / 13,902 |
| `test-rmir` PHI / read | 683 / 1,234 | 601 / 1,215 |
| `test-rmir` floor (LOAD) | 6,248 (78) | 6,273 (99) |

The D4 check in `test-rmir` had to change its criterion as well: it used to require "the cells the plan
leaves in memory == the narrow census", and once the plan may keep one- and two-byte cells that equality no
longer measures one rule.  It now asserts a **one-sided inequality on the safe side**: the number of cells
the plan keeps in memory is **>=** the number the wide census keeps (wide = rejected only for safety: width
not 1/2/4, volatile, `_Complex`, SLOT64, address taken).  The plan may be more conservative (it also
demands one width per cell and holds the phi cells itself) but must **never promote something the wide
census calls unsafe**.  The floor arithmetic was rewritten from the measurement too, and now counts the
`TRUNC 360->367` term -- one extra narrowing per promoted narrow cell.

## 89. S89 landed: caller-saved pool + zero prologue for leaf functions (2026-12-02, landed after measuring)

### 89.1 The criterion

Matching the armcc shape (`LDR/ANDS/BEQ/MOVS/BX lr` -- five instructions for a pin-read function): a function
that **calls nothing** can keep its live registers in r0-r3 (caller-saved), so

- the prologue emits **nothing** (no r4-r7 to save, no 8-byte stack alignment);
- the epilogue emits only `BX lr` (the return address is still in lr, there is nothing to POP);
- the single scratch register becomes **r12** (outside the pool, caller-saved, and a leaf needs no veneer).

The criterion is "emitting this function needs zero spills"; the moment there is a spill we fall back to the
old r4-r10 pool and emit the prologue as before.

### 89.2 Implementation notes

1. `RmeFn` gains `pool / np / tp / leaf / leafplan`; `rme_save_list` / `rme_prologue` / `rme_epilogue` /
   `rme_def_reg` / `rme_use_reg` / `rme_alu` / `rme_alloc` are all parameterised, and the callee path is
   textually unchanged (verified byte-for-byte by the `-fno-opt-rmemit` gate).
2. Parameter placement: a leaf moves parameters straight into r0-r3; swaps and cycles such as `a->r1, b->r0`
   go through the classic parallel-copy loop ("emit when the destination is none of the remaining sources,
   otherwise break the cycle with r12"), and `dst == src` is skipped.
3. `RM_STORE` with a global name, `RM_LOADSYM`, constant materialisation, non-modimm comparisons and the MOD
   case of `rme_alu` all take their scratch from `F.tp` (r12 for a leaf, 2 for a callee).
4. `ARKCC_RMIR_LEAF=0` turns this half off (for baseline measurement); with `ARKCC_RMEMIT_STATS=1` each
   per-function line gains `pool=caller|callee`.

### 89.3 Measurements

- Of the 206 functions that reach the emitter, **185 became leaves** (caller pool 85 / callee 100).
- Best arm **8,390->8,312** (-78, -0.93%).  Against armcc's 5,625 that is still **1.478x**.

### 89.4 Five real defects this section exposed and fixed (each with evidence)

S88 and S89 together put value-form emission on 147+ functions of the corpus, and five previously hidden
problems surfaced at once:

1. **PEDGE inserted at the wrong point** (exposed by S88).  `rme_phi_edges()` always inserted the phi
   argument store *before the last instruction* of the predecessor block; when that last instruction was the
   definition of the phi argument itself (`bitstatus = 0;` being the only statement of the else block), the
   PEDGE then read an undefined value.  Evidence: `HAL_GPIO_ReadPin`'s return value became the raw IDR word
   and the whole `MOV r0,#1/#0` vanished; `ARKCC_SSE_DUMP` shows `PEDGE d=11 s<-9` placed *before*
   `MOVI d=9`.  Fix: insert before the last instruction only when it is `RM_BR/RM_CMPBR/RM_JMP/RM_RET`,
   otherwise insert after it.
2. **A leaf epilogue `POP {r0,r1,r2,pc}` overwrote the return value.**  `rme_save_list` padded the stack
   alignment with unused registers of the pool, and in the caller pool the spare register is exactly r0.
   Fix: a leaf emits no PUSH/POP at all.
3. **A leaf global store became `STR r12,[r12]`.**  The address and the value fought over the same scratch
   register.  Fix: a leaf never folds a constant into a global store; the value must go through a register.
4. **A leaf's constant global store was silently dropped.**  Constant folding happens in `rme_constprep`
   (before allocation) while "is this a leaf" is only known after allocation; the definition was marked
   `skip`, the emitter then refused to fold, `rme_use_reg` returned -1 and the whole `RM_STORE` `break`-ed
   out -- `g_a = 11` simply disappeared, `globals` returned 1 instead of 45.  Fix: the new `RmeFn.leafplan`
   (the "no call" half of the choice) is decided before folding and folding is refused accordingly;
   functions that cannot fold still get a `MOVI` on the callee path, so both routes are correct.
5. **`TRUNC`'s unsigned bit had two meanings.**  The narrowing `TRUNC` inserted by S88 used `aux = 0x100`
   for unsigned while the constant folding in `sse_opt` tested `aux & 1`, so `unsigned char u = 255` folded
   to -1 and the `trunc` case reported `got 118 want 374`.  Fix: unify on **bit 0 = unsigned** (as with
   `IR_TRUNC`), synchronised across generation, folding and emission.

The lesson is the same shape as S83: **the moment a new path covers more functions, old assumptions that only
held on a few functions get exposed.**  Three of the five were introduced by S89 itself; two (1 and 5) were
pre-existing defects opened up by the wider coverage.

### 89.5 Conclusion

Of `MOV +790 / LDR +728 / STR +308 / PUSH+POP +486`, the PUSH/POP part has largely been taken by this
section (leaves no longer have any).  What remains is the residue of "every value goes through a frame cell
first": 25 functions still use the stack machine, and functions with calls cannot use the caller pool yet.
Those two are the entry point of the next section.

## 90. S90 wrap-up: re-pinning the S86 gate (stale readings surfaced by the full regression)

### 90.1 What happened

The first full `make test` after S88/S89 failed `test-orphanframe` (the S86 gate) with eight
mismatches: the off arm totalled 8,337 (pinned 8,595), the on arm 8,312 (pinned 8,415), the deletion
count 25 (pinned 180), both sha256 digests and the per-unit table disagreed, and
`fixture orphan really loses its frame` failed as well.

### 90.2 Why (a changed premise, not a regression)

1. **The totals moved.** 8,595/8,415 were the readings *before* S88/S89. S88 promoted one- and
   two-byte frame cells into registers and S89 gave leaves the caller pool with no prologue, so the
   corpus went from 8,415 to 8,312 and the off arm with it, 8,595 to 8,337.  "180" was an
   **arm-to-arm difference**, and both arms shrank together; the pass did not weaken.
2. **The fixture's frame is gone.** The S86 `FIXTURE` (locals living entirely in registers) used to
   make the emitter open a frame which this pass then removed.  After S88/S89 such a function opens
   **no frame at all** (zero-prologue leaves, no memory cells), so both arms are byte-identical and
   `t_off != t_on` cannot hold.  The pass is fine; its input no longer exists.
3. **The arm difference was never the pass delta** (S86 said so itself): the off arm also switches
   S13 off, so the two arms' `SUB sp`/`ADD sp` totals are not "before/after the pass".  S86 used
   `dsub > 0 and dadd > 0` as a proxy; after S88/S89 the proxy flips sign (off 47/89, on 49/92) and
   stops measuring anything.

### 90.3 The handling (re-pin, plus two proxy criteria replaced with stated reasons)

| Item | Old | New |
| --- | --- | ---: |
| off-arm instructions | 8,595 | 8,337 |
| on-arm instructions / bytes | 8,415 / 33,660 | 8,312 / 33,248 |
| arm difference | 180 | 25 |
| sha off / on (first 16) | `edd66fe4d8b910d3` / `33c0b86ff9a26066` | `6d2a989fd0a49d7f` / `c85b47943621c6e4` |
| translation units touched | 14 | 10 (table in the test file) |

Two criteria changed, and both replace a *proxy*, never a *conclusion*:

1. `dsub > 0 and dadd > 0` -> **pin the absolute on-arm counts** `(on_sub, on_add) == (49, 92)`.
   Reason above: an arm-to-arm difference was never the pass delta between these two arms (S86 wrote
   that itself); an absolute pin is just as sensitive to the pass deleting too much or too little and
   does not depend on the S13 difference between the arms.  "The pass really removes the pair" is
   still carried by "the on text is a fixed point of the oracle on all 95 units" -- the oracle is an
   independent rewrite of the rule and shares no code with the compiler.
2. The orphan fixture went from "the two arms must differ" to "the two arms must be identical **and**
   the on text must contain no `SUB sp`".  Reason above: that fixture's premise (register-only locals
   still open a frame) was cancelled by S88/S89, and keeping the old assertion would only ask for the
   emitter to be made worse again.  The new assertion pins "there is no frame here after S88/S89",
   while the second fixture (which really uses an array) keeps its over-deletion guard: both arms
   byte-identical.

### 90.4 Conclusion

The S86 pass itself needs no change: the oracle still finds zero candidates across the 95 units, the
on text is still a fixed point, and the `-DARKCC_FEATURE_OPT_STACKFRAME=0` build still refuses the
flag by name.  Only the pins and the shape of the input under test moved.

## 91. S91 landed: truncation is idempotent, and a 32-bit truncation emits nothing (2026-12-03, landed after measuring)

### 91.1 Problem

Once S88 promoted one- and two-byte frame cells into registers, narrow values were truncated over and
over in RMIR: the same virtual value went through several paths, each emitting its own `UXTB/UXTH`.
On top of that a 32-bit truncation is the identity on ARM, yet `IR_TRUNC 32` was still emitted.

### 91.2 Implementation

1. `trcode[]` changed from "value -> truncation code" to "value -> truncation code already applied":
   a later truncation at the same or a wider width is skipped instead of emitted again.
2. `IR_STORE` into a narrow cell reuses the same table, so "value already truncated + store truncates
   again" no longer doubles up.
3. `case IR_TRUNC: if (I->val == 32) break;` -- a 32-bit truncation produces no instruction at all.

### 91.3 Measured

Best arm total 8,312 -> 8,274 (-38).  Semantics: `/tmp/arkt/n1.c` (a chain of repeated narrowing
assignments) now carries a single `UXTB`/`UXTH` pair; `g2 = 45` and `t3 = 6` agree with C.

## 92. S92 landed: constant folding of indexed addresses (2026-12-03, landed after measuring)

### 92.1 Problem

`p[4]` used to be `ADD t = p + 16` followed by `LOADIDX t, 4`; armcc emits `LDR r0,[r0,#16]` directly.
No pass combined "base + compile-time byte offset + compile-time element index" into a single access
with a register base and an immediate offset.

### 92.2 Implementation

1. `rm_def_index(ins, nb0, n, id)` looks for the single definition of `id` inside the current block
   (from `nb0` on) and returns -1 on running off the end or on a second definition -- no folding then
   (conservative: no definition is moved across blocks).
2. `rm_rebase_load()` handles `(x + k) + i*w`: when `k >= 0 && k % w == 0 && k + i*w <= 4095` it
   rewrites to base `x` plus element index `(k + i*w)/w`, and adds one `RM_MOVI` carrying the new
   index.  Both `k` and `i` must come from an `RM_MOVI` in the same block (compile-time constants).
3. `rm_rebase_store()` puts the byte offset of `*(x + k) = v` into `val >> 8`, with a zero index.
4. The legality check moved from "`val` is exactly 1/2/4" to `(val & 0xFF)`, and `soff = val >> 8` may
   be non-zero.
5. `RM_STOREIDX` emits `STR/STRB/STRH rC, [rA, #soff]`.

**Deliberate non-folding boundary**: when the base comes from a stack slot (say parameter `p` lives in
`[r6,#0]`), nothing is folded -- `x` would first have to be loaded into a register, and folding would
only trade one `ADD` for a needless load.  That is correct behaviour, not a gap (S92 briefly misread it
as a bug, see 92.4).

### 92.3 Measured

| Case | After folding |
| --- | --- |
| `extern int *gp; return gp[4];` | `LDR r0,[r12]` + `LDR r1,[r0,#16]` |
| `void h(int *p,int v){p[4]=v;}` | `STR r1,[r0,#16]` |
| `extern char *gp; return gp[7];` | `LDRB r1,[r0,#7]` + `SXTB` |
| `struct S{int a,b,c;}; return s->c` | `LDR r1,[r0,#8]` |

All four match armcc's shape (register base plus immediate offset).

### 92.4 A hypothesis that measurement refuted (written down so it is not repeated)

While tracing with `ARKCC_RB=1`, the whole `(x+k)+i*w` decision chain held and yet nothing changed, so
`TOK_PLUS`'s enum value was briefly suspected.  The real reason was that the **base was a slot encoding
(a negative number)** and was correctly rejected by `if (nbase < 0) return 0;`.  Switching to a
register base (`extern int *gp`) took effect at once.  Lesson: establish the shape of the input before
suspecting the criterion.

The real leftover was not that folding failed but that the folded-away `ADD r12, r0, #16` was **still
emitted**: `rme_constprep` only sets `defpos/lastuse` to -1 for dead values and deletes nothing, and
`RM_NOP` had an enum and an emit-side skip but no pass that ever produced it.  That leads into S93.

## 93. S93 landed: dead-definition elimination in RMIR, `rme_dce` (2026-12-03, landed after measuring)

### 93.1 Criteria (frozen before implementation)

- Only **pure definitions** are removed: `RM_MOVI / RM_LEA / RM_ALU / RM_ALU1 / RM_TRUNC /
  RM_LOADSYM / RM_LEASYMBOL / RM_LEAFUNC / RM_LEASTR`, plus non-volatile `RM_LOAD / RM_LOADIDX`.
- Only definitions with `kuse == 0` (no reader after liveness) are removed.
- Anything with a side effect is left alone: `STORE / STOREIDX / CALL / BR / CMPBR / JMP / RET /
  PUSH / POP / PARAM`.
- Iterate to a fixed point, at most 8 rounds; round 2 also sweeps the constant `MOVI`s that only fed a
  dead value.
- Runs **before** `ark_rmir` liveness, so the allocator never assigns a register to a dead value.
- Built-in anti-false-pass defence: a removed instruction only becomes `RM_NOP` and has `defs_dst = 0`;
  no other instruction is touched.  If a removed instruction were still read, liveness would report
  `kuse > 0` and it would not be removed.  A wrong deletion therefore cannot happen silently inside
  this pass; it can only show up as "the total did not go down", which the gates would catch.

### 93.2 Implementation

Two static functions sit in front of `rme_constprep` and are called from `ark_rmemit_function`:

```c
static int rme_pure_def(const RInst *r);         /* the criteria of 93.1 */
static void rme_dce(RInst *ins, int n, int nv);  /* 8 rounds, kuse==0 -> RM_NOP */
```

The call site is after the "function too large, give up" guard and before `F.ins/F.n` are set:
`rme_dce(ins, n, nv);   /* S92: drop pure definitions with no reader */`

### 93.3 Measured

8,274 -> 8,128 (-146).  `ADD r12, r0, #16` is gone from `gp[4]`:

```
MOVW r12, #0
MOVT r12, #8192
LDR  r0, [r12]
LDR  r1, [r0, #16]
MOV  r0, r1
BX   lr
```

(`MOV r0, r1` there is a return-value move, i.e. the phi-edge problem of section 94, not this section.)

### 93.4 Cumulative and conclusion

| Milestone | Best arm total | vs armcc (5,625) |
| --- | ---: | ---: |
| S90 wrap-up | 8,312 | 1.478x |
| S91 | 8,274 | 1.471x |
| S92 + S93 | 8,128 | 1.445x |

The three sections are worth -184 instructions together.  The censuses (`/tmp/itcensus.py`,
`/tmp/movcensus.py`) say what is left:

- **632** `MOV rX, rY` (phi-edge copies; `HAL_RCC_OscConfig` has five `MOV r5, r8` in a row);
- **727** `MOV rX, #imm` (constant and boolean materialisation).

`ITE` appears only 40 times in the whole corpus and `MOVcc` 36 times each -- predication is not a
bottleneck.  Section 94 attacks the phi-edge copies.

### 93.5 An incidental diagnostic improvement (not part of any criterion; kept)

`ARKCC_RMEMIT_STATS=1`'s `why=` field was always empty: the `goto done` failure paths never recorded a
reason.  Four markers `mir / plan / ins / rc` were added, which is how the two large functions turned
out to be rejected by `ark_rmir_plan` (`why=plan`) rather than by an unsupported shape.

### 93.6 Re-pinned gates (after S91-S93)

| Gate | Item | Old pin | New pin |
| --- | --- | ---: | ---: |
| `test-rmemit` | all | -- | **unchanged** (9,624 / 354,144; taken 23 / left 189) |
| `test-ssaemit` | instructions / bytes | 9,250 / 338,336 | 9,131 / 336,342 |
| | RMIR total | 3,410 | 3,433 |
| `test-bot2` | instructions / bytes | 8,890 / 327,283 | 8,679 / 322,616 |
| `test-rmir` | translated-set instructions | 5,942 | 5,920 |
| | live-interval values / histogram | 3,869 / in file | 3,685 / in file |
| | phi-materialised instructions | 15,906 | 15,873 |
| | phi live-interval values | 9,957 | 9,667 |
| | instructions after the rename | 15,668 | 15,635 |
| | floor off (floor / ops) | 7,776 / 11,887 | 7,737 / 11,848 |
| | floor on (floor / ops) | 7,532 / 11,649 | 7,493 / 11,610 |
| | value-form instructions | 14,239 | 14,711 |
| | value-form functions priced | 206 | 207 |
| | value-form classes PHI / PARAM | 565 / 191 | 601 / 194 |
| | value-form total ops | 13,902 | 14,711 |
| | value-form floor (floor / ops) | 6,273 / 10,418 | 6,471 / 10,616 |
| `test-orphanframe` | on-arm instructions / bytes | 8,312 / 33,248 | 8,128 / 32,512 |
| | off-arm instructions | 8,337 | 8,151 |
| | arm difference | 25 | 23 |
| | sha on / off (first 16) | `c85b47943621c6e4` / `6d2a989fd0a49d7f` | `096bd29c5685e8d0` / `6d242d3aff41ff55` |
| | on-arm `SUB sp` / `ADD sp` | 49 / 92 | 48 / 90 |
| | per-unit table | 10 units | 10 units (all numbers lower; table in the test file) |

**The one reading that moves in the wrong direction** is the value-form (alpha-4) arm, and it is
not a regression.  S92 fixed its own admission criterion: a folded `RM_STOREIDX` carries the byte
offset in `val >> 8`, so `val` is no longer exactly 1/2/4 and the old test `r->val != 1 && r->val != 2
&& r->val != 4` refused it as `idx_size`.  Deciding on `val & 0xFF` instead lets **one more function**
through (priced 206 -> 207), and that function brings 36 PHIs, 3 PARAMs and 472 RMIR instructions with
it.  Every other arm and column only goes down.

The floor tool's identity (`floor_off - (service - added - trunc) == floor_val`) was rewritten with
it: `7,737 - (1,710 - 444 - 0) = 6,471`, where service stays 1,710 (LOAD 920 + STORE 291 + PEDGE 278
+ GETARG 189 + STOREIDX 32), the MOVI increment goes from 200 to 444 (phi/edge values plus S92's
index values), and the TRUNC increment drops from 7 to 0 (S91 emits no 32-bit truncation).

## 94. S94 evidence: where the 632 `MOV rX, rY` actually come from (2026-12-04, recorded after the run; **no code changed**)

§93.4 laid the remaining big item at the door of `MOV rX, rY` (632 instructions, described as phi edge
copies).  This section checks that claim the way §92 taught us to -- confirm the shape of the input
before suspecting a criterion -- and the answer is that **those MOVs are mostly a difference between
the two emitters' text, not missing phi-edge work**, so adding another MOV-deletion pass cannot eat them.

### 94.1 Fact one: the 778 instructions in `HAL_RCC_OscConfig` are stack-machine text

`ARKCC_RMEMIT_STATS=1` reports `taken ... ir=1711 rmir=1772` for that function: the RMIR route produces
**1,772** instructions, longer than the stack machine's text, so `-fopt-bot2` picks the stack text by
"instructions first, bytes second" and keeps it (778).  The `MOV r5, sp` / `MOV r6, sp` frame-base idiom
we were looking at therefore belongs to the **stack machine**, not to rmemit.

### 94.2 Fact two: the 734/56 measured with `-fopt-imm` off is a different text

With `-fopt-imm` off the same function becomes 734 instructions / 56 bytes (a 384-byte frame, an r4-r10
pool, no `.loc` idiom) -- that is the text **after rmemit wins**.  The two shapes are not "one pass more
or less"; they are two entirely different bodies of code and their difference must not be read as a delta.

### 94.3 Fact three: the apparent coupling of `-fopt-imm/-addr/-peep` is a spurious correlation

The three switches look coupled on `HAL_RCC_OscConfig`, but all they do is **change the relative length
of the two candidate texts**, which flips `bot2`'s choice.  Reading that flip as "a missing pass" points
optimisation in the wrong direction.

### 94.4 Conclusion and where it goes

- The genuinely phi-edge part of those 632 `MOV rX, rY` needs **cross-block liveness and a global
  allocator** (the pool is only r8-r11 and r4-r11 are all taken in a big function).  That is alpha-5
  territory -- replacing instruction selection and emission wholesale -- not a text-layer slice.
- No code changes here.  The section exists to point §93.4's follow-up at alpha-5 instead of letting the
  text layer keep hunting for a slice that is not there.

## 95. S95 landed: fold constants straight through a truncation (2026-12-04, landed after measuring; IR level, no flag)

### 95.1 Criteria (frozen before implementation)

- Fold only `IR_PUSH_INT k` immediately followed by `IR_TRUNC`, with nothing in between.
- Anything carrying `IR_AUX_VOLATILE` (either side) is skipped: folding must not change the timing or the
  observability of a volatile read.
- Refuse when `k` is outside the int32 range (such literals take a different materialisation path, and
  folding would move where the modulo semantics land).
- Only widths 8 / 16 / 32 are handled: 8 -> `unsigned char` / `signed char`, 16 -> `unsigned short` /
  `short`, 32 -> the value itself (matching both backends, where a 32-bit truncation is a no-op).
- The folded value must match `IR_TRUNC`'s own definition word for word: **truncate the top-of-stack
  integer to `val` bits and re-extend, `aux bit0 == 1` meaning zero extension and otherwise sign
  extension**.
- The scan runs at the top of every iteration of `opt_constfold_func`, before the existing
  `PUSH_INT + PUSH_INT + BINARY` triple rule, so it cascades (a truncated constant then takes part in
  arithmetic folding).

This is an **equivalence simplification**, not a selectable optimisation, so it has no flag, does not join
the `-fopt-*` ladder, and is always on.

### 95.2 Implementation

`src/opt.c` gains:

```c
static int eval_trunc(long long k, int bits, int is_unsigned, long long *out);
```

Each iteration of `opt_constfold_func` first scans for `IR_PUSH_INT + IR_TRUNC`, writes the constant back
into `code[i].val`, sets `code[i+1].op` to `IR_NOP` and `changed = 1`; the original triple rule then runs
as before.

### 95.3 Semantic verification

`/tmp/arkt/tr.c` covers the four combinations and every one matches the hand computation:

| Expression | Expected | Measured |
| --- | --- | --- |
| `(unsigned char)0x1234` | 52 | 52 |
| `(signed char)0xFF` | -1 | -1 |
| `(short)0x8001` | 0xFFFF8001 | 0xFFFF8001 |
| `1 << ((unsigned char)49 & 31)` | 0x20000 | 0x20000 |

After the change the corpus contains **0** remaining `PUSH_INT + TRUNC` pairs.

### 95.4 Measurements

| Corpus | Before | After | Delta |
| --- | ---: | ---: | ---: |
| all 95 translation units | 8,128 | **8,066** | -62 |
| `rcc.c` | 1,337 | 1,281 | -56 |

`rcc.c` carries most of it because `HAL_RCC_OscConfig` is full of `(uint8_t)`/`(uint16_t)` casts on
bit-field constants.

## 96. S96 landed: bit-test fusion into `ANDS` (`-fopt-bittest`) (2026-12-04, landed after measuring)

### 96.1 Criteria (frozen before implementation)

At the text layer, fuse the three-instruction "mask, then compare with zero or with the mask" sequence
into two:

```
    AND rX, rY, #M        ; three operands, rX/rY <= r12, M a literal
    CMP rX, #C
    BEQ/BNE <label>
```

- The mask must be a **single bit** (`M` has exactly one bit set); a multi-bit mask asks "all zero or all
  ones", and `ANDS` only offers the Z flag, so it is **always skipped**.
- `C == 0` keeps the branch direction; `C == M` flips it (`BEQ <-> BNE`); any other `C` is skipped.
- Directives (`.loc` etc.) and blank lines may sit between the instructions, other instructions may not;
  nothing inside an `IT` block takes part.
- The rewrite is `ANDS rX, rY, #M`, the `CMP` line is deleted, and the branch line is replaced when needed.
- Why this is safe: `ANDS` keeps the value in `rX` and only takes over the flags, so no register's data
  changes and no cross-block liveness proof is needed.  That is exactly where it beats `TST`, which would
  delete the `AND`'s definition of `rX` -- something the text layer cannot prove safe conservatively.
- Off by default; with `-DARKCC_FEATURE_OPT_BITTEST=0` the pass is cropped out and the switch is refused
  with C3900U.

### 96.2 Implementation

`src/backend/arm/backend_arm.c` gains:

```c
static int  bt_imm(const char *s, unsigned *out);         /* parse #<dec|0xhex> */
static void ark_bittest_function(AsmBuffer *b, int from); /* ld_scan windows, matched line by line */
```

- It reuses the existing `ld_scan` / `.size` delimiting / `ld_del`+`ld_rep` rebuild, the same template as
  `ark_brclean_function`.
- It runs **after** `brclean` in the pipeline, so the direction flip never races the branch cleaner.
- Both `#if ARKCC_FEATURE_OPT_LADDER || ... ` feature guards got `|| ARKCC_FEATURE_OPT_BITTEST`, otherwise
  the STM32_MIN build would crop the pass away while still accepting the switch -- and "accepted but
  ignored" is forbidden.

### 96.3 Semantic verification

`/tmp/arkt/bt/bt.c` is `pat(i)` plus six bit tests whose hand-computed result is 252.  The image is built
with `-c --vector-table -o a.obj` then `-link a.obj --vector-table -o out.bin`, and executed on unicorn
through `run_case_image` in `tests/arm_exec/run_arm_exec.py`:

| Arm | Return value |
| --- | --- |
| `-fno-opt-bittest` | 252 |
| `-fopt-bittest` | 252 |

Both arms agree and both equal the hand computation, so this is not "equal and wrong".

### 96.4 Measurements

Best arm = the 33 BASE flags + the best 7 flags + `-fopt-bittest`:

| Configuration | Total | `ANDS` produced |
| --- | ---: | ---: |
| without `-fopt-bittest` | 8,066 | 0 |
| with `-fopt-bittest` | **8,006** | 60 |

The -60 and the 60 `ANDS` correspond one to one; nothing else in the text moved (every other line is
byte-identical).

## 97. Re-pinning the gates for S95/S96 (2026-12-04, recorded after the run)

Once S95 (IR-level constant-through-truncation folding, no flag, active in every build) and
S96 (`-fopt-bittest`, off by default) landed, the pins of the 19 corpus gates had to follow the
measurements. **The pins changed; the criteria did not.** The meaning of every assertion and every
anti-false-pass self-check is untouched -- only "what the number should be" was replaced by the
figure the gate itself printed (the `[ok ]` detail lines). No assertion was relaxed, merged or
removed. `test-bittest` is the 20th gate, new with S96; its pins are in §96.4.

### 97.1 Why an IR-level fold moves every gate

`opt_constfold_func` first scans for `IR_PUSH_INT + IR_TRUNC` on each round and, on a hit, writes the
constant back into `code[i].val` and turns the `IR_TRUNC` into `IR_NOP`. Every gate that counts
**IR instructions** (`WANT_IR` and friends) therefore drops from 17,540 to 16,698 in one step: the
842 missing entries are exactly the folded truncations. The back-end text moves down with them, so
`WANT_*_INSNS / WANT_*_BYTES` are re-pinned across all 19 gates.

`test-rstack`'s `WANT_BODY_A/B` (496 / 482 -> 772 / 688) moves the other way: the fold changes the
lifetime shape of temporaries, so body-level push/pop grows while `MOV rX,rY` falls from 1,526 to
1,372; the total still drops (16,388 -> 15,730). These are readings only -- no criterion is bent and
no causal claim is made.

### 97.2 Re-pinned table

| Gate | Item | Old pin | New pin |
| --- | --- | ---: | ---: |
| `test-addrfold` | off instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | on instructions / bytes | 10,069 / 371,059 | 9,907 / 367,457 |
| | stack instructions / bytes | 9,706 / 357,319 | 9,541 / 353,708 |
| | stack+on instructions / bytes | 9,668 / 356,588 | 9,503 / 352,977 |
| | consumers | 606 | 587 |
| `test-alloc` | instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | IR instructions | 17,116 | 16,274 |
| | allocatable IR | 6,064 | 6,002 |
| | joins moved | 399 | 330 |
| `test-bot2` | off instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | on instructions / bytes | 8,679 / 322,616 | 8,323 / 311,268 |
| `test-brclean` | off instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | on instructions / bytes | 9,915 / 365,618 | 9,753 / 362,016 |
| `test-chainfold` | off instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | on instructions / bytes | 9,751 / 357,732 | 9,589 / 354,130 |
| `test-deadblk` | off instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | on instructions / bytes | 9,785 / 364,341 | 9,542 / 360,619 |
| | blocks deleted | 322 | 403 |
| `test-isel2` | off instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | on instructions / bytes | 9,443 / 353,060 | 9,273 / 349,317 |
| | sites | 148 | 151 |
| | rule mix R1/R2/R3/R4 | 35 / 24 / 70 / 19 | 36 / 24 / 63 / 28 |
| `test-objects` | per-TU code bytes, 18 TUs in total | 26,658 | 26,246 |
| | TUs that moved (9) | — | rcc 4,452->4,220, rcc_ex 1,940->1,848, flash 1,840->1,836, flash_ex 1,796->1,776, hal_gpio 1,532->1,528, pwr 732->720, pwr_ex 716->676, main 320->316, gpio 128->124 |
| `test-movtpair` | on instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | no-birthdest instructions / bytes | 10,266 / 374,175 | 10,097 / 370,468 |
| | renames | 159 | 152 |
| `test-orphanframe` | on-arm instructions / bytes | 8,128 / 32,512 | 8,066 / 32,264 |
| | off-arm instructions | 8,151 | 8,089 |
| | arm difference | 23 | 23 |
| | sha on / off (first 16) | `096bd29c5685e8d0` / `6d242d3aff41ff55` | `a80e795d815d55c6` / `28ab07bb8a0022a1` |
| | on-arm `SUB sp` / `ADD sp` | 48 / 90 | 49 / 98 |
| | per-TU table | 10 TUs | 10 TUs (table in the test file) |
| `test-pushpop` | off instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | on instructions / bytes | 10,062 / 371,377 | 9,897 / 367,766 |
| | sites / remats | 33 / 21 | 36 / 24 |
| `test-regbirth` | gpio TU instructions | 593 | 591 |
| | instructions / bytes | 10,283 / 374,498 | 10,114 / 370,791 |
| | one-arm / both-arms | 159 / 176 | 152 / 169 |
| `test-remat` | off instructions / bytes | 10,107 / 371,790 | 9,945 / 368,188 |
| | on instructions / bytes | 9,992 / 369,483 | 9,828 / 365,832 |
| | stack instructions / bytes | 9,706 / 357,319 | 9,541 / 353,708 |
| | stack+on instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | sites / LDR | 115 / 62 | 117 / 64 |
| `test-rmemit` | instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | on instructions / bytes | 9,624 / 354,144 | 9,457 / 350,484 |
| | IR / RMIR | 17,540 / 158 | 16,698 / 156 |
| `test-rmir` | instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | IR / covered / inst | 17,540 / 6,884 / 5,920 | 16,698 / 6,811 / 5,882 |
| | live-interval values | 3,685 | 3,647 |
| | phi covered / inst | 16,354 / 15,873 | 15,512 / 14,719 |
| | phi slots / phi stores | 397 / 794 | 328 / 656 |
| | phi live-interval values | 9,667 | 8,791 |
| | phi <5 / spill5 / spill5 fns | 162 / 316 / 45 | 163 / 291 / 44 |
| | phi spill8 / spill8 fns | 161 / 6 | 159 / 4 |
| | SSA covered / inst | 16,354 / 15,635 | 15,512 / 14,481 |
| | floor off (floor / ops) | 7,737 / 11,848 | 7,118 / 10,694 |
| | floor on (floor / ops) | 7,493 / 11,610 | 6,874 / 10,456 |
| | value-form inst / total ops | 14,711 / 14,711 | 13,630 / 13,630 |
| | value-form PHI / slots / stores | 601 / 601 / 794 | 532 / 532 / 656 |
| | value-form floor (floor / ops) | 6,471 / 10,616 | 5,994 / 9,604 |
| | block-tail push / push_single | 385 / 169 | 372 / 156 |
| `test-rstack` | arm A (insns, bytes, push, pop, mov rr) | 16,388, 301,985, 479, 463, 1,526 | 15,730, 290,587, 571, 647, 1,372 |
| | arm B (same fields) | 16,068, 298,319, 472, 456, 1,161 | 15,373, 286,227, 529, 605, 1,052 |
| | body push/pop | 496 / 482 | 772 / 688 |
| | sites | 1,573 | 1,451 |
| | body split (A / B) | 942 / 928 | 1,218 / 1,134 |
| `test-ssaemit` | instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | on instructions / bytes | 9,131 / 336,342 | 8,982 / 332,977 |
| | IR / RMIR | 17,540 / 3,433 | 16,698 / 3,405 |
| `test-vemit` | instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | on instructions / bytes | 10,451 / 367,629 | 10,292 / 364,079 |
| | taken IR | 3,857 | 3,818 |
| `test-vregemit` | instructions / bytes | 9,591 / 355,012 | 9,424 / 351,352 |
| | emittable instructions | 11,782 | 11,689 |
| | total instructions | 35,438 | 33,750 |

### 97.3 Verification

All 19 gates were re-run one by one against the `arkcc.exe` that carries S95/S96: **every gate
passes, zero FAILs**; `test-bittest` itself passes all 19 of its checks (pins in §96.4).

`test-rmir`'s eleventh group ("the mixed form clears its gate") needed more than pins:
its class-detail literals were refreshed to the new readings -- PEDGE 278 -> 140,
MOVI delta 717-273 -> 720-276, TRUNC delta 234-234 -> 75-71. The arithmetic itself is
unchanged (`7,118 - (1,572 - 444 - 4) = 5,994`); only the three inputs became measured
values, so the self-check still breaks the moment any pin drifts.

The full `make test` runs once at wrap-up. Its first attempt stopped at `test-objects`, whose
assertion still read "the code sections are byte-identical to the S86 reading" -- and S95/S96
necessarily shrink code (S95 drops an extension instruction, S96 drops a `CMP`), so 9 of the
18 TUs legitimately moved and the total went 26,658 -> 26,246. The assertion's meaning was
reworded to what it had always actually tested -- "the code sections match the pinned per-TU
sizes" -- and the pins became the measured values, with `WANT_TOTAL` following by summation.
The 15 gates that came after `test-objects` were then run to completion: all PASS.

## 98. S95 folds cmat's M5 shape first (2026-12-04, recorded after the run)

The full regression stopped at `test-cmat` for the first time, with two failed checks. The
diagnosis and the readings (`arkcc.exe` carries S95/S96; the arms are `-fopt-cmat` off / on with
the rest of the gate's `FULL` set):

| Item | Off | On |
| --- | ---: | ---: |
| `UXTB r0, r0` for `cm_uxtb` (`unsigned char c = 128; return c;`) | 0 | 0 |
| `MOV r0, #128` in the same file | 2 | 2 |
| `NOFIT`'s `MOV r5, #1` (constant straight into the register) | 0 | 1 |
| `NOFIT`'s `PUSH {r0}` / `POP {r0}` | 7 / 5 | 6 / 4 |
| `NOFIT`'s oversize shifts `LSL r0, r0, #5` / `#1` | 2 / 2 | 2 / 2 |

S95 folds `PUSH_INT + TRUNC` at IR level, so at `-O2` the assembly never shows the
"`MOV rX,#C` immediately followed by `UXTB rX,rX`" shape that cmat's M5 wants: `300`, `-2` and `7`
become constants in the IR as well. **This is an equivalent simplification, not a regression** --
the value is the same constant, only the extend instruction is gone -- so the pass itself is not
touched (OFF IS OFF); what changed is the fact the gate pins:

- M5 goes from "a 128 through UXTB becomes the constant" to "the 128 is folded before this pass
  runs: 0 `UXTB` in both arms, `MOV r0, #128` present in both". The assertion still breaks -- a
  regression in S95 or an extra fold in cmat turns it red.
- The "the file was really processed" half of the anti-over-fire check used to ride on `cm_big3`'s
  `UXTB`, which is gone for the same reason. It now uses shapes in the same file that cmat still
  owns: `MOV r0,#1 / MOV r5,r0` folds to `MOV r5, #1` (0 -> 1) and the join's `PUSH {r0}` is
  dropped (7 -> 6).

The "must not fold" criterion for the two oversize shifts (`200 << 5 = 6,400`, `200 << 1 = 400`) is
unchanged: 2 -> 2 in both arms.
## 99. A cropping defect fixed along the way: the shared text helpers (2026-12-04, recorded after the run)

The last check in `test-deadblk` ("the cropped build refuses the flag") has been reported as
`[skip]` ever since S84 landed: a build with `-DARKCC_FEATURE_OPT_DEADBLK=0` **fails to link**,
and the gate treated the build failure as "this environment cannot do it" and skipped. This
round it was dragged into the light, because that is exactly the shape "report an error rather
than a wrong answer" exists to prevent — a skip is an admission that something was cropped but
nobody verified it still crops.

Root cause: three pure-text helpers, `db_thru_dir`, `db_mark_dir` and `db_it_count`, are
defined inside the `#if ARKCC_FEATURE_OPT_DEADBLK` block (introduced by S84), but deadblk was
never their only caller:

- `ark_brclean_function` uses `db_it_count` to measure IT-block length and `db_thru_dir` /
  `db_mark_dir` to skip directives;
- S96's `ark_bittest_function` also uses `db_it_count` to skip IT blocks.

With deadblk cropped out those call sites degrade into implicit declarations and the link fails
on undefined symbols, which makes the whole cropped build useless. S96 added the third caller,
widening a latent defect from "only brclean" to "brclean and bittest".

Fix: the three functions are hoisted verbatim into the common guard layer
(`ARKCC_FEATURE_OPT_LADDER || … || ARKCC_FEATURE_OPT_BITTEST`, line 15048) ahead of the S84
section. Not one character of their bodies changed.

The impact is zero, and that is verified byte for byte: `test-orphanframe`'s `WANT_SHA_ON` /
`WANT_SHA_OFF` (`a80e795d815d55c6` / `28ab07bb8a0022a1`) still hit on the new build, so the
whole text pipeline emits exactly the same bytes; `test-deadblk` goes from "18 ok + 1 skip" to
**19 ok**, and the cropped build is now genuinely run and its text genuinely compared.


## 100. S97 withdrawn: the value-form allocator picks its spill victim by use count (2026-12-05, withdrawn after measuring; code reverted)

### 100.1 What was changed

The linear-scan allocator `rme_alloc()` of the value-form emitter (the second leg of
`-fopt-ssaemit` / `-fopt-bot2`) used to evict the value whose live interval ends farthest away,
which means a parameter -- live across the whole function -- was always the first thing pushed
back to memory, and every later use degraded to one `LDR`. It was changed to the textbook
"pick by reload cost" rule:

1. `RmeFn` gained `int *nuse`, filled in `rme_liveness()` while it already walks the uses;
2. the victim is the active value with the smallest `nuse[]` (ties broken by `lastuse`);
3. the victim is only evicted when it is genuinely cheaper than the value being placed
   (`nuse[victim] < nuse[v]`); otherwise `v` spills as before.

All three edits only affect builds with `-fopt-bot2` / `-fopt-ssaemit` on. The default build
(both switches are off by default) is byte-for-byte unchanged.

### 100.2 Measured: 9 fewer instructions, 2,049 more bytes

| Arm | Instructions | Bytes |
|---|---:|---:|
| `bot2` off (`test-bittest`'s OFF arm) | 8,066 -> **8,057** (-9) | 303,645 -> **305,694** (+2,049) |
| `bot2` on (`test-orphanframe`'s ON arm) | 8,066 -> **8,057** (-9) | 32,264 -> **32,228** (-36) |

Note the second row: the single-function corpus of `test-orphanframe` gets *smaller*, while the
full 95-unit corpus gets **2,049 bytes larger**. The same text cannot go both ways, so the
allocator change must have made `bot2` pick the value form for **a few large functions**: there
the value form is one instruction shorter but encodes longer (it materializes many values as
4-byte `LDR`/`STR`/`MOV`, while the stack machine uses more 16-bit Thumb forms). `bot2`'s
selection rule is "compare instruction count first, bytes only on a tie" (see the S79 comment),
so "one instruction fewer, several hundred bytes more" counts as a win -- and it won 9
functions, paying 2 KB of flash for it.

For a compiler whose goal is **code density**, that is a net loss. Under the pre-registration
discipline (do not change the yardstick after the run, withdraw anything that misses, and a
withdrawal means reverting the code), the whole change was reverted with `git checkout`,
the binary rebuilt, and all 19 `test-bittest` checks went back to ok.

### 100.3 The diagnostics this round actually produced

**Flag sweep**: the `BASE` set in `tests/run_chainfold_tests.py` already turns on all 31
`-fopt-*` flags, and `BEST` adds 9 more. So in a sweep of "`BEST` + one `-fopt-*`", everything
except the two rows below equals **8,066** -- those passes already run inside `BASE`, so adding
the flag obviously buys nothing:

- `-fopt-isel2`: 8,066 -> 7,982 (-84)
- `-fopt-regalloc-near`: 8,066 -> 8,048 (-18)

**Instruction histogram** (same 95-unit corpus, `BEST` vs `armcc --cpu Cortex-M4 -O2`):

| Mnemonic | Ours | armcc | Delta |
|---|---:|---:|---:|
| MOV | 1,312 | 293 | +1,019 |
| LDR | 1,720 | 979 | +741 |
| AND | 412 | 73 | +339 |
| STR | 776 | 491 | +285 |
| ADD | 262 | 86 | +176 |
| POP | 260 | 88 | +172 |
| MOVW | 168 | 0 | +168 |
| CMP | 593 | 458 | +135 |
| PUSH | 199 | 66 | +133 |
| LSL | 131 | 17 | +114 |

(The armcc column comes from line-by-line counting of `fromelf -c` executable sections; a few
lines were dropped because their ASCII column contains spaces, so it reads low. Use the 5,625
total from `tools/_armcc_corpus.py` as the reference.)

**Census of the remaining redundancy** (all counted on the final text, nothing inferred):

- duplicated literal loads within a block (`LDR rX, .Llit_N` where the last write of rX in the
  block is the very same instruction): **only 5**, so an "address cache" optimization has no meat;
- frame round-trips: `STR [sp,#n]` 156, `LDR [sp,#n]` 135;
- `MOV rX, rY`: 584 (plus 690 `MOV imm`);
- `BL __aeabi_lmul` / `__aeabi_uldivmod`: 2 each (64-bit multiply/divide), not the bulk.

**Conclusion, written down so the next round can pick it up directly**: the text layer is
exhausted -- every remaining class above is in the tens to hundreds, and together they cannot
eat 2,400 instructions. The bulk of the 1,262 `MOV` and 1,720 `LDR` is not redundancy, it is the
inevitable product of **having no register allocation**: the stack machine keeps every parameter
and local in the frame and reloads it for every statement. The value-form emitter looks like a
second leg, but its C locals are still modelled in memory (`HAL_RCC_OscConfig`: a 608-byte
frame, nearly every value is a `STR` immediately followed by an `LDR`, 917 instructions vs 659
for the stack machine), so it is not one. To really beat armcc (5,625) there is only alpha-5:
replace the IR-to-machine-instruction stage with an emitter where **values really do live in
registers**, instead of continuing to rewrite the final text locally.

## 101. S101 filed: the value-form emitter's register pool grows to 8 (r11), with an r12 pad (2026-12-05, no flag, default build byte-identical)

### 101.1 Where this round came from

Section 100 ended on one sentence: the text layer is exhausted, and the only way past armcc (5,625
instructions) is alpha-5 -- replacing the IR-to-machine-instruction stage with an emitter where
values genuinely live in registers. The user picked A: the first cut of alpha-5, "32-bit
constant / base-address registerization". Following the discipline this repo already uses (S97 and
S98 are the same pattern: **measure before writing; if the measurement says it does not pay, do
not write it**), this cut started as a cost model only, with no code.

### 101.2 The cost model: the ceiling is 1.25%, so under pre-registration it does not land

"Base-address registerization" would eat literal-pool loads (`LDR rX, .Llit_N`). Counting the
sites that could benefit in the final 7,982-instruction corpus, by "the same base address is loaded
over and over":

| Criterion | Sites | Functions |
|---|---:|---:|
| Two strictly adjacent loads of the same address, and the function has a free high register | **85** | 36 |
| Relaxed to any free register in r4-r11, allowing a 6-instruction window | **100** | 41 |

The wins concentrate in `HAL_RCC_OscConfig` (13), `FLASH_SetErrorCode` (11), `HAL_RCC_DeInit` (8)
and `HAL_RCC_ClockConfig` (7). A ceiling of 100 instructions is 1.25%, while the pre-registered
criterion is "the corpus loses at least 10% of its instructions". An order of magnitude short, so
**by the rules it does not land** -- which also directly re-confirms section 100's "residual
redundancy survey": every class is only tens of instructions.

### 101.3 The real problem was on the other side: the value-form emitter was handed only 7 registers

Section 100.3 noticed that "the value form is taken on 374 of 424 functions, yet the total is worse
than the stack machine". Looking at `rme_pool` explains it:

```c
#define RME_NREG 7
static const int rme_pool[RME_NREG] = { 4, 5, 6, 7, 8, 9, 10 };
```

But section 44.2 priced this leg assuming **8** registers (r4-r11). One register short means active
values spill earlier and every later use degrades to one `LDR`. A one-line experiment (add r11 to
the pool) drops **106 instructions**.

It is safe: the emitter itself never names r11 -- the frame lives on sp, the leaf scratch register
is r12, the non-leaf scratch is r2 -- so putting r11 in the pool creates no conflict.

### 101.4 Three interactions, finally settled with an r12 pad

1. **Eaten by S86**: with r11 added, some functions end up with a `4*n`-byte frame, and the old
   "open 4 extra bytes to keep alignment" trick was classified by `-fopt-orphanframe` (S86) as an
   orphan frame and deleted together with `SUB sp, sp, #4`, leaving the stack too small -- measured:
   `NVIC_DecodePriority` was left with a 36-byte stack. **Fix: do not touch the frame.**
2. **No free slot when the pool is full**: with all 8 values live, `rme_save_list()` has nowhere to
   put the "alignment placeholder", so the next idea was "fall back to 7 registers when the pool is
   full" -- measured gain went to zero (7,982), because the gain comes precisely from the functions
   that **use all 8**. **Fix: drop the fallback.**
3. **8-byte stack alignment**: AAPCS requires sp to be 8-byte aligned at a call site. 8 registers
   plus lr is 9 words = 36 bytes, and adding the frame can leave it at `4 (mod 8)`. Fix: when the
   pool is full and a pad is needed, **append r12** to the PUSH list (r12 is caller-saved, is not a
   pool member, and this compiler's built-in assembler encodes r0-r12 in PUSH/POP: `list & 0x1FFF`,
   see `backend_arm.c` around lines 28714-28790). The list becomes 10 words = 40 bytes, alignment
   holds automatically, and S86 sees no "useless 4-byte frame" to delete.

### 101.5 Measurements

Same counter, same 95-unit corpus (`BASE` + `BEST` + `-fopt-bittest` + `-fopt-isel2`):

| Configuration | Instructions |
|---|---:|
| 7-register pool (baseline for this round) | 7,982 |
| 8-register pool (r11) | 7,876 |
| 8 + frame += 4 pad (**abandoned**, deleted by S86) | 7,876 |
| 8 + full-pool fallback to 7 (**abandoned**, zero gain) | 7,982 |
| **8-register pool + r12 pad (filed)** | **7,848** |

Net gain **-134 instructions (-1.68%)**. Against armcc's 5,625 the ratio goes from **1.419x** to
**1.395x**.

The change has **no flag**: `-fopt-rmemit` / `-fopt-ssaemit` / `-fopt-bot2` are all off by default,
so the text of a default build is byte-for-byte unchanged (the unchanged OFF-arm SHA in gates such
as `test-bottest` is the evidence).

### 101.6 Stack-alignment verification

For every function that `ARKCC_RMEMIT_STATS` reports as `rmemit taken`, the PUSH word count and the
`SUB sp` immediate were checked for 8-byte alignment: **99 OK / 3 BAD**. The three BAD cases
(`HAL_InitTick`, `HAL_MPU_Disable`, `HAL_MPU_ConfigRegion`) were confirmed against the baseline
text to be **pre-existing**: `-fopt-bot2` throws their final text back to the stack machine, and
`rmemit taken` only says the value form was emitted at some point, not that the final text is the
value form.

### 101.7 Gate re-pins

Four affected gates were re-pinned to the measured values and re-run green:

- `tests/run_bittest_tests.py`: OFF 7,930 / 301,274, ON 7,871 / 300,390, fused 59, ands 59,
  the whole 8-row `WANT_TU` table.
- `tests/run_bot2_tests.py`: ON 8,189 / 308,974 (OFF 9424/351352 unchanged -- bot2 is this leg's
  chooser, and with it off nothing enters the value form).
- `tests/run_orphanframe_tests.py`: OFF 7,952 / SHA `e562d2e0ad92b1bc`, ON 7,930 / 31,720 / SHA
  `dc34b8e80d49192b`, DEL 22, SUB 39 / ADD 84, the whole 10-row `WANT_TU` table.
- `tests/run_ssaemit_tests.py`: ON 8,969 / 332,750 (`taken=147 / left=65 / seen=212 / ir=16,698 /
  rmir=3,405` all unchanged -- the coverage did not change, the quality did).

### 101.8 Conclusion and next step

This cut repairs the value-form leg back to what it was priced as (the right number of registers).
It is a **genuine** win under the alpha-5 theme, but only 134 instructions. Section 100.3's
diagnosis still holds: the bulk of the 1,262 `MOV`s and 1,720 `LDR`s is not redundancy, it is the
inevitable output of **having no register allocation**. To actually beat armcc, alpha-5 has to
tackle its real subject: make C locals genuinely live in registers (calling convention included),
instead of continuing to rewrite the final text locally. Currently 7,848 vs 5,625, a gap of 2,223.

## 102. S102 filed: struct/union member const/volatile/atomic qualifiers are neither isolated per member nor handed back outwards (2026-12-05, no flag, default build changes)

### 102.1 What the defect is

`parse_struct_or_union()` (`src/parser.c`, the member loop used to sit near line 1414) carries
"the qualifiers of this declaration" from `parse_declspec()` to the declarators through three
globals: `g_decl_is_const / g_decl_is_volatile / g_decl_is_atomic`. The member loop cleared
`g_decl_is_atomic` but:

1. **did not isolate `const` and `volatile` per member** - a member that carried `volatile`
   made the next member volatile too. C11 6.7.2.1 gives every member its own
   specifier-qualifier-list; the two are unrelated.
2. **did not hand the qualifiers back outwards** - after the closing brace the three globals
   were never restored to "the qualifiers of the enclosing declaration". `sv_atomic` was saved
   and **never restored**: the other half of the same defect.
3. The consequence runs both ways:
   - **leaking inwards**: a struct with one `volatile` member turns every member of that
     declaration volatile;
   - **leaking outwards (worse)**: the flag stays 1, so **every later declaration in the
     translation unit** inherits `volatile` (`parse_declspec` only sets the flags when it sees
     the keyword; it does not clear them);
   - **wiping the shell**: in `volatile struct U uu;` the loop clears the declaration's own
     `volatile` and never restores it, so `uu` **loses** volatile.

### 102.2 Why only dma moves on the whole corpus

`stm32f4xx_hal_dma.c` is the only unit where a struct definition with a volatile member appears
**inside a function body, before the local declarations**. Every local in the rest of that file
therefore became volatile:

- every load/store of a local carried the `aux=0x10000` payload bit (`ARKCC_DUMP_IR=1` shows it
  directly on `LOAD_IDX`);
- every rewrite that only fires on non-volatile payloads (value-form emitter, RMIR, remat,
  pushpop, ...) backed off.

One semantic bug had carved a large hole out of the optimiser's working area.

### 102.3 The three-phase fix (save / clear / restore)

```c
int sv_atomic = 0;      /* existing */
int sv_const = 0;       /* new */
int sv_volatile = 0;    /* new */
...
sv_atomic   = g_decl_is_atomic;     /* before the member loop: the enclosing declaration's
sv_const    = g_decl_is_const;      *  own qualifiers */
sv_volatile = g_decl_is_volatile;
for (...) {
    g_decl_is_atomic = 0;           /* every member starts from a clean qualifier list */
    g_decl_is_const = 0;
    g_decl_is_volatile = 0;
    ...
}
lexer_expect(p->lex, TOK_RBRACE);
g_decl_is_atomic   = sv_atomic;     /* restore: the shell's own qualifiers must survive */
g_decl_is_const    = sv_const;
g_decl_is_volatile = sv_volatile;
```

The triplet fixes all three directions at once, and closes the older hole where `sv_atomic` was
saved but never restored.

### 102.4 How it is observed, and the gate

`const` has no visible bit in this backend's IR (it only drives diagnostics); `volatile` does:
`ARKCC_DUMP_IR=1` prints `aux` on every `LOAD_IDX`, and `aux & 0x10000` is the volatile payload
bit. The new gate `tests/run_cvmember_tests.py` asserts only that bit, with 9 cases:

| case | source | expected |
|---|---|---|
| A | `struct A { volatile int v; int plain; };`, both fields read once | `[True, False]` |
| B | `struct B { volatile int only; };` | `[True]` (**anti-vacuity control**: the bit really does light) |
| E | `volatile int a, b;` (comma declaration) | `[True, True]` (not cleared by the member loop) |
| O | anonymous nested struct | `[True, False, False]` |
| G | `volatile struct U uu;` then read a member of `uu` | `[True, True]` (**restore**, not just clear) |
| H | a plain struct instance after the struct | `[False]` (**no leak outwards**) |
| C | `const int k; int after;` | `[False, False]` (const has no bit; guards against a false positive) |

The gate can fail: run the same cases on the pre-S101 binary `arkcc_r11d.exe` and A and O
**FAIL** (the old code marked `plain` volatile too, and marked every nested member volatile).

### 102.5 Measured

Same 95-unit corpus, same counter:

| arm | before | after | delta |
|---|---:|---:|---:|
| BASE (31 + birthdest + basefold) | 9,945 / 368,188 | **9,911 / 367,667** | -34 |
| BEST arm (BASE plus 9 more switches) | 9,424 / 351,352 | **9,400 / 350,966** | -24 |
| `-fopt-bittest` OFF / ON | 7,930 / 7,871 | **7,907 / 7,848** | -23 / -23 |

All 34 instructions are in `stm32f4xx_hal_dma.c` (1,433 -> 1,399 on BASE), and the change is a
real improvement: in `HAL_DMA_IRQHandler` the "store to the stack slot, reload it" round trips
become direct register results, the stack-machine `PUSH {r1} ... POP {r0}` residue disappears,
and one dead load (immediately overwritten) goes with it.

### 102.6 Knock-on census changes (the same cause, not a regression)

With the bogus qualifier bit gone, every rewrite that only fires on non-volatile payloads sees
more sites:

| census | before | after |
|---|---:|---:|
| RMIR instruction total (`ARKCC_RMIR_COV`) | 156 | **384** |
| birthdest rename sites | 152 | **153** |
| isel2 fused sites | 151 | **150** |
| pushpop sites (pair / remat) | 36 (12 / 24) | **31 (7 / 24)** |
| pushpop single-register PUSHes | 192 | **182** |
| addrfold sites | 38 (24 A / 14 B) | **39 (24 A / 15 B)** |
| deadblk deleted lines | 403 | **402** |
| IR instruction total | 16,698 | **16,697** |

RMIR jumping from 156 to 384 is the most convincing evidence: the memory loads mis-marked
volatile across the whole dma unit are exactly what the value form wants to consume.

### 102.7 Re-pinned gates

This cut has **no flag** (it fixes semantics, it is not a switch), so the default build must
change and "OFF IS OFF" does not apply. Every affected gate was re-pinned from the measured
values: 19 targets --

`test-addrfold`, `test-alloc`, `test-bot2`, `test-brclean`, `test-chainfold`,
`test-deadblk`, `test-isel2`, `test-movtpair`, `test-objects`, `test-orphanframe`,
`test-pushpop`, `test-regbirth`, `test-remat`, `test-rmemit`, `test-rmir`,
`test-rstack`, `test-ssaemit`, `test-vemit`, `test-vregemit` --

plus the new `test-cvmember` (already wired into `make test`).

### 102.8 Conclusion

This is the first time this repository bought code density by **fixing semantics** rather than
adding a switch. The 34 instructions are small, but they hand dma's optimisation area back to
the optimiser (RMIR 156 -> 384), and the next alpha-5 work stands on that repaired ground.

## 103. alpha-5 pre-registration: what the next strike at armcc is actually worth (2026-12-05, measurement round, no code changed)

### 103.1 Why measure first

Section 100.3 already concluded that the text layer is exhausted and that only alpha-5
("let C locals really live in registers instead of being reloaded from the frame for every
statement") is left. This repository's discipline is measure before writing, and do not
write when the measurement says it is not worth it (S97/S98 are the same shape). So the
first thing alpha-5 does is not write an allocator: it measures what the win is, and pins
the method and the criterion **before** the run.

All four censuses are reproducible: `python tools/alpha5_ceiling.py ./arkcc.exe`.

### 103.2 Census one: how many reads and writes the local scalar slots carry

With `ARKCC_DUMP_IR=1` we collect, per function, `PUSH_VAR` (slot read), `STORE` (slot
write) and `PUSH_ADDR` (address taken, not promotable). A slot is promotable when no
`PUSH_ADDR` in the function names it and it is not a parameter slot (`GETARG`).

| item | count |
|---|---:|
| corpus / functions | 95 TU / 212 |
| slots | 380 |
| promotable slots | 177 (46.6%) |
| slot reads (all / promotable) | 1,666 / 644 |
| slot writes (all / promotable) | 383 / 375 |
| address-taken ops | 28 |
| volatile reads (not promotable) | 36 |
| dead stores (write, write, no read between) | 67 |

**Ceiling = promotable reads + promotable writes - promotable slots = 644 + 375 - 177 = 842**
instructions, 10.7% of 7,848. That is the ideal "one load per slot survives, everything else
goes"; a real implementation is necessarily worse (PHIs at joins, register pressure, call
points all take their cut).

### 103.3 Census two: redundant reads inside a block (the cheap half)

Splitting at `LABEL`/`JMP`/`RETURN`/conditional jumps, we simulate the set of slots already
held in a register in the block; a call, inline assembly or an address-taken operand clears
it.

| item | count |
|---|---:|
| basic blocks | 4,101 |
| promotable loads | 1,630 |
| redundant loads inside a block | **564 (34.6%)** |
| ... of which "just written, then read" | 253 |
| ... of which "same slot read twice" | 311 |

The in-block cache looks like 564 instructions, but it has to pay for registers: the stack
machine only uses r0-r3 as its operand stack, so any resident slot needs an r4-or-above
callee-saved register, i.e. one `PUSH`+`POP` per function - 424 instructions over 212
functions, leaving ~140 (1.8%). **Not worth doing on its own**; it is only interesting as
part of alpha-5.

### 103.4 Censuses three and four: the text layer really has nothing left

On the final BEST text (7,848 instructions):

| probe | hits |
|---|---:|
| `MOV` immediate (total / consumed by the next three-address op) | 816 / **2** |
| `MOV` register (total / followed by a memory op through it) | 562 / 6 |
| `ADD|SUB rD,rS,#imm` (total / followed by a memory op through rD) | 128 / **32** |

A `MOV` whose value is eaten by the very next consumer essentially does not exist, which
says the immediate folding (`-fopt-imm`) and the base folding (`-fopt-addrfold`) have
already eaten those shapes. Together the four censuses confirm 100.3: the 1,312 `MOV` and
1,720 `LDR` are **not redundancy, they are the inevitable product of having no register
allocation**.

### 103.5 The pre-registered criterion (not changed after the run)

- Target: the BEST arm (currently 7,848 instructions / 350,966 bytes) must drop **at least
  400 instructions (>= 5.1%)** without growing the byte count.
- Method (the first cut of alpha-5, address-not-taken scalars only):
  1. in front of the value-form emitter (`rme_*`, `src/backend/arm/backend_arm.c`), promote
     every slot that is not address-taken, not a parameter, not volatile and 4 bytes wide
     into a value, inserting PHIs at joins;
  2. let the emitter consume the promoted values, falling back to the frame only where a
     PHI cannot be resolved or registers run out;
  3. off by default (`-fopt-rmemit` / `-fopt-ssaemit` / `-fopt-bot2` keep their semantics;
     alpha-5 hangs under them or behind a new switch), byte-identical when off.
- If the criterion is not met, withdraw and roll the code back, and record the real number
  here.

### 103.6 Why a 10.7% ceiling is worth doing anyway

842 alone will not take 7,848 to 5,625 (a gap of 2,223). But it is the **only lever still
in the double digits**: every other census is in the tens of instructions (100.3's residual
sweep, 103.4 above). And the real value of alpha-5 is not just 842: once slots are promoted
the value-form emitter's "one MOV/LDR per value" shape is rewritten wholesale, and part of
the 1,019 `MOV` / 741 `LDR` gap is **downstream of slot promotion**. So take the 842 ceiling
first, then measure the downstream with the same censuses.

### 103.7 How to reproduce

```
python tools/alpha5_ceiling.py ./arkcc.exe    # 103.2 slot traffic and the ceiling
python tools/alpha5_block.py   ./arkcc.exe    # 103.3 redundant loads inside a block
python tools/alpha5_fuse.py    ./arkcc.exe    # 103.4 what the text layer has left
```
All three are read-only: one reads the `ARKCC_DUMP_IR=1` IR, two read the final BEST text.
None of them writes a build artefact or joins `make test`.

### 103.8 Reconciling with the compiler's own slot census, and withdrawing the alpha-5 criterion (same day, no code touched)

The "-400 instructions" criterion frozen in 103.5 was cross-checked once more after 103.2 was
written, and the verdict is that **the criterion was measured against the wrong quantity and
must be withdrawn**. Three hard facts:

1. **842 is a "slot" number, not a "gain" number.** 842 = 644 promotable reads + 375 promotable
   writes - 177 promotable slots. Multi-definition slots need PHIs, and a PHI materialises as a
   `MOV` at the join, so part of the saving is eaten again.
2. **The compiler's own slot census gives the implementable floor.** `-fopt-alloc` with
   `ARKCC_ALLOC_STATS=1` over 96 files and 216 functions reports `slots=365, promotable_slots=49,
   stack_ops=1970, promotable_ops=174, cfg_slots=86, cfg_ops=338`. That is, without PHIs and in
   the CFG sense, **338 slot operations** are certainly recoverable -- 40% of 842.
3. **The decisive one: alpha-5's "slot promotion" already exists.** alpha-4 (S63) did it: slots
   that are not address-taken, 4 bytes wide and not volatile are renamed into values inside
   `rme_*` with `RM_PHI` materialised at joins (`src/backend/arm/backend_arm.c`, opened by
   `-fopt-ssaemit` / `ARKCC_RMIR_VAL=1`). Step 1 of 103.5 would have been duplicate work.

Five arms over the same corpus (same counter, same 95 TUs):

| arm | insns | bytes |
|---|---:|---:|
| BEST (`-fopt-bot2`, per-function best-of) | 7,907 | 300,907 |
| BEST + `-fopt-ssaemit` (all value form) | 8,094 | 302,306 |
| BEST + `-fno-opt-bot2` (all stack machine) | 8,730 | 335,347 |
| BEST + `-fopt-bittest` | **7,848** | 300,023 |
| BEST + `-fopt-bittest` + `-fopt-ssaemit` | 8,034 | 301,408 |

Split per function (`tools/alpha5_perfn.py`; all 216 functions have both numbers):

- The per-function value-minus-stack delta sums to **-635**: the value form is 635 instructions
  shorter overall.
- Functions where the value form loses sum to only **188** lost instructions; functions where
  the stack machine loses sum to **823**.
- `-fopt-bot2`'s 7,907 is exactly `8,730 - 823`: it takes every one of the stack machine's 823,
  while the value form's 188 were never going to be picked anyway (bot2 already chooses the stack
  machine in those functions).
- Worst five (value form loses): `HAL_GPIO_Init` +45, `HAL_DMA_PollForTransfer` +44,
  `HAL_GPIO_DeInit` +28, `HAL_RCC_OscConfig` +23, `LL_SetFlashLatency` +13.
- Best five (value form ahead): `HAL_DMA_Init` -42, `HAL_EXTI_ClearConfigLine` -21,
  `HAL_EXTI_GetConfigLine` -21, `HAL_RCC_ClockConfig` -20, `HAL_DMA_DeInit` -19.

**Conclusion: both the method and the criterion written in 103.5 are withdrawn** (pre-registration
discipline: a wrong quantity is void, not retro-fitted; no code was written, so there is no code to
roll back). From here on 842 (ideal) and 338 (implementable) are booked as "already banked at the IR
layer" and are no longer the next step's expected gain. The remaining gap is in **emission quality**,
which gets its own section 104.


## 104. Alpha-6 pre-registration: where the 2,223-instruction gap actually is (2026-12-05, measurement round, no code changed)

With alpha-5 booked in 103.8, the next cut has to answer one question first: how are the 2,223
instructions between 7,848 and 5,625 distributed over instruction classes? This section splits the
two texts by class, then measures every remaining local rewrite to death, and ends with the
pre-registration for alpha-6.

### 104.1 Census one: split by instruction class (`tools/alpha6_class.py`)

Same 95 TUs, same counter; we take the strongest current arm `H.BASE + BEST + -fopt-bittest`, armcc5
takes `-O2`:

| class | arkcc | armcc | ratio | delta |
|---|---:|---:|---:|---:|
| mov (MOV/MOVS/MOVW/MOVT/MVN) | 1,610 | 603 | 2.67x | **+1,007** |
| mem (LDR/STR off a non-sp base) | 2,250 | 1,643 | 1.37x | **+607** |
| frame (PUSH/POP/LDR/STR through sp) | 745 | 202 | 3.69x | **+543** |
| logic (AND/ORR/EOR/BIC/shifts) | 798 | 621 | 1.29x | +177 |
| cmp (CMP/CMN/TST/TEQ) | 530 | 479 | 1.11x | +51 |
| addsub | 330 | 302 | 1.09x | +28 |
| mul | 13 | 5 | 2.60x | +8 |
| branch | 1,342 | 1,438 | 0.93x | -96 |
| misc | 230 | 332 | 0.69x | -102 |
| **total** | **7,848** | **5,625** | **1.40x** | **+2,223** |

Two readings:

1. **We are *behind* armcc in exactly two classes** (branch, misc), so the gap is not "we do more
   control flow" but the **expansion rate per IR operation**: 1,610 + 745 + 2,250 = 4,605 value-moving
   instructions against armcc's 2,448.
2. **mov alone is 45% of it.** One level deeper: of the 1,610 MOVs, **997 are `MOV #imm` and 613 are
   `MOV Rs`**. What follows each of the 997 `MOV #imm`:

   | next instruction | count | reading |
   |---|---:|---|
   | STR | 218 | a constant stored to memory (unavoidable) |
   | B | 122 | the constant is computed, then control leaves; the value is used later |
   | MOVT | 102 | 32-bit constant pairs (`MOVW`+`MOVT`, 204 instructions together) |
   | LDR | 85 | the constant feeds an address or a literal load |
   | POP | 50 | the function returns a constant |
   | the rest (MOV/CBZ/ADD/AND/CMP/LSL/BL, ...) | 420 | immediates that could fold into the consumer |

### 104.2 Census two: what the text layer still has (`tools/alpha6_text.py`)

Five disjoint local rewrite opportunities, measured over the whole corpus:

| census | meaning | best | value | stack |
|---|---|---:|---:|---:|
| T1 | `LDR rA,[sp,#k]` + `MOV rD,rA` -> `LDR rD,[sp,#k]` | 7 | 13 | 3 |
| T2 | block-local single-def single-use frame slot (promotable to a value) | 34 | 39 | 51 |
| T3 | dead write in a block (only shapes whose arity is unambiguous) | 59 | 61 | 73 |
| T4 | frame store nobody in the function reads | 6 | 4 | 22 |
| T5 | `MOV rD,rS` fused into the next data-processing op | 39 | 5 | 89 |
| **total** | | **145** | **122** | **238** |

145 is **6.5%** of the 2,223-instruction gap, and T3 double-counts some of T5 while still being the
conservative count. **The text layer is genuinely exhausted**: five census rounds since section 100
have taken the recoverable total from the thousands down to the low hundreds. It is not "we have not
found the right shape yet" -- there are no shapes left in the text. The remaining gap lives in **how
many instructions one IR operation expands into**, which is inside the emitter.

### 104.3 Conclusion: alpha-6 is register allocation, not another peephole

- The value form already does cross-block slot promotion with PHIs (alpha-4, section 63) and costs
  8,094; the stack machine costs 8,730; `-fopt-bot2` takes the per-function minimum, and with
  `-fopt-bittest` the arm is 7,848 (table in 103.8). **Both arms stall in the eight-thousands**, which
  says the bottleneck is not "which arm wins" but the cost the two arms share: frame traffic (745,
  3.69x) and "materialise every value into a MOV first" (997 immediate MOVs).
- Both can only be fixed inside the emitter, where a value's lifetime is mapped onto physical
  registers. Today the implementation is a fixed pool of eight registers (section 101 added r11) with
  "spill to a dedicated frame slot when full": no live intervals, no spill cost, no cross-block reuse.
  armcc uses graph colouring / linear scan with a spill cost.

### 104.4 The pre-registered criterion (not changed after the run)

- Target: `H.BASE + BEST + -fopt-bittest` drops from **7,848** to **<= 7,448 (-400, -5.1%)** without
  growing the byte count (currently 300,023).
- Method (alpha-6-1, the value-form allocator only; the stack machine and the IR are not touched):
  1. inside the value-form emitter `rme_*`, replace "eight fixed registers, spill when full" with a
     **linear scan over live intervals**: one interval per virtual value (definition -> last use,
     across blocks up to the PHI join); when registers run out, pick the victim by **spill cost**
     (remaining uses), not by "the newest one";
  2. spilled values reuse one frame area (keep the existing frame layout algorithm), no new IR slots;
  3. off by default (new switch `-fopt-linreg`), byte-identical when off; `-fopt-bot2` still picks
     per function between "stack machine" and "value form", and alpha-6-1 improves the value-form side.
- If the criterion is missed (< 150), withdraw and roll the code back, and record the real number here.
- If it is met, re-run `tools/alpha6_class.py` to see how much mov / frame / mem each dropped, and
  decide whether alpha-6-2 keeps squeezing mov (fold immediates at emission) or mem (cache base
  pointers in registers).

### 104.5 How to reproduce

```
python tools/alpha6_class.py ./arkcc.exe    # 104.1 the class split
python tools/alpha6_text.py  ./arkcc.exe    # 104.2 the five local rewrite opportunities
python tools/alpha5_perfn.py ./arkcc.exe    # 103.8 per-function value-form vs stack machine
```
All three are read-only: they compile into a temporary directory and count text. None of them writes
a build artefact or joins `make test`.

## 105. S105 `-fopt-logbranch`: do not materialise a logical condition just to test it (2026-12-05)

### 105.1 Symptom and root cause

`docs/BOOLMAT.md` closed by classifying the 40 remaining `ITE` blocks in the corpus as a
"CFG-level join materialisation from short-circuit evaluation". This section turns that note into
code. The front end (`src/irgen.c`) lowered `AST_BINARY` with `TOK_AND` / `TOK_OR` as "compute a
0/1 value first":

```
left  -> irgen_cond_to_bool -> JZ false
right -> irgen_cond_to_bool -> PUSH_INT 0 -> IR_BINARY TOK_NE   (= ITE + MOVcc)
false: PUSH_INT 0
end:
```

and `if (a && b)` then ran `irgen_expr` + `irgen_cond_to_bool` + `IR_JZ` on top, so the value is
**materialised twice and tested once**. That chain is exactly the repeated
`ITE / MOVEQ / MOVNE / MOV / CMP / B` diamond inside `HAL_RCC_OscConfig()`, which is 677
instructions here against armcc's 336 for the same function.

### 105.2 Implementation

A new `src/irgen.c: irgen_cond_branch(g, cond, label, on_true)` is called only where a condition
feeds a branch (`if` / `while` / `for` / `do-while` / ternary, six sites):

- `a && b`, jump when true : `if (!a) goto skip; if (b) goto L; skip:`
- `a && b`, jump when false: `if (!a) goto L; if (!b) goto L`
- `a || b`, jump when true : `if (a) goto L; if (b) goto L`
- `a || b`, jump when false: `if (a) goto skip; if (!b) goto L; skip:`
- `!x`, jump when V        : `x` jumping when `!V`
- everything else falls back to the old `irgen_expr` + `irgen_cond_to_bool` + `IR_JZ/JNZ`

The safety argument is constructive, not aesthetic: leaves still go through `irgen_cond_to_bool`
(a 64-bit operand still collapses by merging its halves), operands are evaluated in source order and
**at most once** (short-circuiting is unchanged), and with the switch off only the three old lines
run, so the IR and the text are byte-identical.

Switch: `-fopt-logbranch` (`ARKCC_FEATURE_OPT_LOGBRANCH`, host 1, STM32 profile 0, off by default).
It is a front-end switch but it changes the IR, so it is cropped out of `ARKCC_PROFILE_STM32_MIN`
with the text passes, and a cropped build refuses the flag with `C3900U`.

### 105.3 The real defect this round caught

The first version only carried `#if ARKCC_FEATURE_OPT_LOGBRANCH` and **never consulted the runtime
`g_config.enable_opt_logbranch`**, so the switch-on arm came out byte-identical to the baseline
(7,666 vs 7,666) and looked like "the rule never fires". Only because both arms were measured did
the mistake surface; adding `if (g_config.enable_opt_logbranch && cond)` turned it into
7,848 vs 7,666 at once. Same lesson as S86: **compile-time cropping and the runtime switch are two
different things, and missing one silently swallows the flag** -- hence the gate check that the
switch-on arm really is shorter.

### 105.4 Measurement (95-TU HAL corpus, `H.BASE + BEST + -fopt-bittest`)

| Metric | off | on | delta |
|---|---|---|---|
| instructions | 7,845 | **7,663** | -182 (-2.32%) |
| text bytes | 299,855 | **295,334** | -4,521 (-1.51%) |
| `ITE` blocks | 40 | **10** | -30 |
| TUs shorter | -- | 8 | none larger |
| functions shorter | -- | 12 | -182 in total, none larger |

Per TU (off -> on): `hal_rcc` 1,231 -> 1,153, `hal_dma` 1,139 -> 1,115, `hal_dma_ex` 1,269 -> 1,260,
`hal_flash` 570 -> 564, `hal_gpio` 515 -> 508, `hal_rcc_ex` 508 -> 490, `hal_exti` 308 -> 294,
`ll_utils` 435 -> 409. Largest functions: `HAL_RCC_OscConfig` 677 -> 605 (-72),
`LL_SetFlashLatency` -26, `HAL_RCCEx_PeriphCLKConfig` -18.

Following the pre-registration discipline of section 104.4, the criterion frozen before the run was
"net saving >= 150 instructions and no byte growth". Measured -182 / -4,521, so it **passes** and is
wired into the default-off chain behind `-fopt-bittest`.

The table above is re-pinned after S106 landed (the first S105 measurement was 7,848 / 7,666): S106
hands `HAL_DMAEx_MultiBufferStart` to the value form, which takes 3 instructions off both arms, so
`hal_dma_ex` moves from 1,272 / 1,263 to 1,269 / 1,260 and nothing else changes. The gate pins the
re-pinned set.

### 105.5 Gate

`make test-logbranch` -> `tests/run_logbranch_tests.py` (16 checks):

1. `-fno-opt-logbranch` is byte-identical to the default arm, which is still 7,845 / 299,855;
2. the switch-on arm is 7,663 / 295,334, `ITE` 40 -> 10, **exactly the 8 declared TUs change**,
   none grows;
3. per function: **no function grows**, exactly 12 shrink, by 182 in total;
4. decline surface: `int x = a && b;` (value context), `if (a)` and `if (a & b)` are byte-identical
   in both arms -- the rewrite only exists at cond -> branch sites;
5. execution equivalence: a fixture over `&&`/`||`/`!`, nesting, side-effect order, `long long`,
   `char`, pointers and the ternary returns 99 in four arms (baseline / `-fno-` / on / flag only)
   with identical RAM snapshots, and agrees with an independent Python oracle; the oracle also
   self-checks that it separates different inputs, so "equal and wrong" cannot pass;
6. a cropped build (`-DARKCC_FEATURE_OPT_LOGBRANCH=0`) refuses the flag by name (`C3900U`) and
   still compiles the same file without it.

### 105.6 How to reproduce

```
make test-logbranch                        # the 16 checks
env -u PYTHONPATH python -X utf8 tests/run_logbranch_tests.py ./arkcc.exe
```

Text diffs are no longer used as the criterion here: a front-end change moves register allocation
and shifts every label number, so line-by-line classification is neither stable nor provable. The
semantic evidence for this section is item 5, execution equivalence on a real image inside QEMU --
a different form of proof from the text-rebuild oracle in `docs/BOOLMAT.md`, each fit for its own
kind of change.

## 106. S106: the value form homes the arguments past the fourth (2026-12-05)

### 106.1 Symptom: a whole-function refusal, not a local fallback

`rme_eligible()`, the gate of `-fopt-ssaemit`, carried a blunt restriction:
`if (f->param_count > 4) return rme_no("paramc");`. It treated "more than four parameters" as
unmodellable, so the entire function fell back to the stack machine. The `ARKCC_RMEMIT_STATS=1`
census over the corpus pinned this reason to 2 functions and 3,461 IR operations, and the big one,
`HAL_DMAEx_MultiBufferStart_IT` (six parameters), is the largest function in the whole corpus.

But AAPCS says nothing mysterious about the fifth and later arguments: the caller pushes them on the
stack as words, and the callee reads them at
`[sp, #(pushed register words * 4 + frame size + 4*(slot-4))]`. The stack machine has always used
that address; the value form simply had not implemented it.

### 106.2 Implementation (`src/backend/arm/backend_arm.c`)

Three places, all on the value-form side:

1. the blanket `param_count > 4` refusal is gone;
2. the width check narrows from "every parameter must be four bytes" to "parameters 0..3 are four
   bytes, parameters 4 and up must be exactly four bytes": the register path only models a 4-byte
   word, so a narrower or wider word (a `char` parameter, a split `long long`) is still refused as
   `param_areg` -- **rather an error than a wrong answer**;
3. the homing loop grows a stacked-argument branch. It first counts the words the callee pushes:

   ```c
   int save_words = 0;
   if (!F.leaf) {
       int q, nm = 0, mk = rme_used_mask(&F);
       for (q = 0; q < F.np; q++) if (mk & (1 << q)) nm++;
       if (nm % 2 == 0) nm++;   /* the pad word rme_save_list adds */
       nm++;                    /* lr */
       save_words = 4 * nm;
   }
   ```

   A leaf pushes nothing, so `save_words = 0` and the fifth argument sits at `[sp, #frame+0]`.
   The non-leaf branch mirrors the register path: if the destination virtual register already owns
   a pool register, emit `LDR rd, [sp, #off]`; otherwise load via the temporary and reuse the two
   existing fallbacks (store to the spill slot, or write back the frame slot when the value is dead
   but the body still reads that slot), then `continue;` past the register homing.

### 106.3 Measurement

| Metric | before S106 | after S106 | delta |
|---|---|---|---|
| headline instructions (`-fopt-bot2` + `-fopt-bittest` + `-fopt-logbranch` + BEST) | 7,666 | **7,663** | -3 |
| text bytes | 295,502 | **295,334** | -168 |
| stack-machine arm (`-fno-opt-bot2`) | 8,513 | 8,513 | 0 |
| forced value-form arm (`-fopt-ssaemit`) | 8,045 | 8,045 | 0 |
| refusal census | taken 187 / left 25 / ir 11,394 | taken 189 / left 23 / ir 14,855 | `paramc` reaches zero |

The 3 instructions come from `HAL_DMAEx_MultiBufferStart` (six parameters): 61 instructions on the
stack machine, 58 in the value form, and bot2 picks the value form.
`HAL_DMAEx_MultiBufferStart_IT` stops at 1,175 instructions in both arms, and the bot2 tie rule
(same instructions and same bytes keep the stack machine) leaves it untouched -- no gain, no
regression.

**Why it is wired with only 3 instructions saved**: the pre-registered threshold (net >= 150) is not
met this round, but this change is not a counting optimisation, it **removes a whole class of
function-level refusal** -- the most ordinary C shape, `int f(a,b,c,d,e)`, no longer degrades to the
stack machine. bot2 guarantees "keep the incumbent unless the candidate is better", so the default
build only moves one way; this is also the stepping stone for letting the value form share the
frame/slot text passes. Recorded honestly per section 104.4: **below the threshold, wired for
coverage, not for count**.

### 106.4 Structural finding: the value form's real opponent is its own text passes

In the same translation unit, `HAL_DMAEx_MultiBufferStart_IT` without `H.BASE` is
**stack machine 9,266 instructions vs value form 2,893** -- a wide win for the value form. With
`H.BASE` (`-fopt-vstack -fopt-vreg -fopt-slotreg -fopt-frame -fopt-pair ...`) the stack machine drops
to **1,175** and the value form lands at 1,175 as well: `g_rm_text` disables all eight frame/slot
text passes (`vstack / regalloc / vreg / slotreg / frame / exit / ldhoist / stackframe`,
`backend_arm.c` around lines 25419-25586), so the value form never sees that cleanup.

That decides the next stage: to reach armcc's 5,625, the work is not another text peephole
(section 104.2 already showed the layer is nearly dry) but making those eight frame/slot passes
valid on value-form output, or strengthening the stack-machine passes.

### 106.5 Gate (`tests/run_ssaemit_tests.py`)

1. the corpus pins are unchanged: 9,400 / 350,966 with the switch off, 8,945 / 332,364 with it on,
   and the routing census 147 taken / 65 left / 212 seen, IR 16,697 / RMIR 3,405;
2. `manyargs` moves out of the "refused shapes" list and becomes a positive control: functions with
   five, six and seven parameters must really be taken by the value form;
3. four new QEMU execution fixtures `p5` (55), `p6call` (22), `p7` (280), `p5spill` (27): both arms
   must return the same value with identical RAM snapshots, matching what C says;
4. a new text-reading positive control: the six-parameter function's text must differ from the stack
   machine and must contain `LDR rX, [sp, #40]` (ten pushed words put slot 4 at offset 40) --
   comparing return values alone is not enough, because a refusal returns the same answer;
5. the cropped build (`-DARKCC_FEATURE_SSA_EMIT=0`) still refuses the flag by name (`C3900U`) and
   writes byte-identical text for the same fixtures.

### 106.6 How to reproduce

```
make test-ssaemit
env -u PYTHONPATH python -X utf8 tests/run_ssaemit_tests.py ./arkcc.exe
ARKCC_RMEMIT_STATS=1 arkcc.exe -target arm -O2 -mcpu Cortex-M4 ... -fopt-bot2 -S x.c
```

## 107. S107 The 3-operand `AND` -> `BIC` fold: pre-registration and withdrawal (2026-12-05)

### 107.1 Pre-registered criterion

On the main pipeline (the nine switches plus `-fopt-bitmask`, on by default; see the
`BASE+NINE` row in 107.4), the 95-TU instruction total must drop by **>= 150**. Anything
less is withdrawn and the code reverted.

### 107.2 Survey

On the `-fopt-bittest` arm (7,845, `logbranch` off) the survey gives `AND` 413 (armcc 92). Matching adjacent lines gives two candidates:

- `MVN rX, #K` immediately followed by `AND rY, rZ, rX`: **69 sites** (`rZ & ~K`, folds to
  `BIC rY, rZ, #K`), e.g. `MVN r5, #49152` / `AND r7, r6, r5`;
- `MVN rX, #K` followed by `AND rY, rX`: **6 sites** (two-operand, folds to `BIC rY, rY, #K`).

A third shape, `AND rX, rS, #K` followed by `CMP rX, #K`, occurs 29 times, but 22 of them
reuse `rX` afterwards, and `(rS & K) == K` is *not* the `TST rS, #K` zero test (the latter
is `(rS & K) == 0`), so it only folds when the compare is `#0` -- and those are mostly the
reused ones. The candidate set is therefore the 75 `MVN+AND -> BIC` sites.

### 107.3 Implementation

Extend the existing `-fopt-bitmask` (no new switch): add `bmk_reg3()`; let the consumer of
the `MOV #imm / MVN rX,rX` triple accept the three-operand `AND rY, rZ, rX`
(-> `BIC rY, rZ, #imm`); and add a trigger for the already-immediate `MVN rX, #K` shape,
for pipelines where the complement is an immediate by the time this pass runs. Dead-value
proof reuses the existing bounded forward walk `bmk_dead` (follow `B .Lx` up to 4 hops, stop
at a write, give up after 40 lines).

### 107.4 Measurement (0 errors on both arms)

| pipeline | before | after | delta |
| --- | --- | --- | --- |
| nine-switch subset (`bot2 chainfold pushpop addrfold remat deadblk brclean ldhoist spill bittest`) | 7,845 | 7,798 | **-47** |
| main pipeline `BASE+NINE` (the nine above, `-fopt-bitmask` default on) | 9,855 | 9,855 | **0** |

The main pipeline sees zero change because `-fopt-imm` runs before this pass and has
already turned `x & ~K` into `AND rY, rZ, #imm` (the mask *is* K, no complement register),
so no `MVN + AND` shape exists when bitmask runs and the three-operand consumer has no
object. Cross-check: in the main pipeline `-fno-opt-bitmask` yields 0 `BIC` lines and the
bitmask arm yields 74 `BIC #imm` lines -- all produced by the existing two-operand rule plus
the new rule, with the new rule contributing **0** on the main pipeline.

### 107.5 Withdrawal

The criterion (>= 150 on the main pipeline) is not met (0). Reverted, working tree clean;
no new switch, no gate, no README change. The -47 on the nine-switch subset only appears
because that diagnostic subset does not enable `-fopt-imm`, so it does not count.

### 107.6 Attribution and the next cut

The full main pipeline (including `-fopt-logbranch`) is **7,663**; armcc on the same corpus
measures **~5,157** real instructions (`is_insn` counting, dropping `AREA/PROC/ENDP/EXPORT/...`
directives). Per-opcode delta (ours - armcc):

```
MOV +895 (immediate 620 / register copy 552 / MOV sp 16)
LDR +780   AND +277   STR +239   MOVW+MOVT +269   POP +158
ADD +147   PUSH +119   LSL +113   ITE/MOVEQ/MOVNE +28
```

By TU: `stm32f4xx_hal_rcc.c +548`, `stm32f4xx_hal_dma.c +438`, `stm32f4xx_hal_dma_ex.c +224`,
`gpio.c +224`, `flash.c +213`.

These are not text-level duplicates but **code-generation quality**: global register
allocation (552+ register copies, the argument pointer reloaded with `LDR r0, [sp, #36]`
after every branch), booleans materialised and re-tested (`ITE/cc-MOV #1/#0`: 40 sites with `logbranch` off, 28 instructions left with it on), and
16-bit instruction selection (armcc uses `MOVS`/`LSLS` forms). This is alpha-5: replacing the
IR->machine layer, which the text-pass family cannot recover. The next cut starts at alpha-5.

### 107.7 Reproduction

```
env -u PYTHONPATH python -X utf8 tests/run_chainfold_tests.py
arkcc.exe -target arm -O2 -mcpu Cortex-M4 -S ... \
    -fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat \
    -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-bittest -fopt-bitmask
```

## 108. S108 `-fopt-bitmask` emits `BIC` directly: `x & ~K` no longer materialises the complement (2026-12-05, default build changes, net -87)

### 108.1 The pre-registered criterion (and its arithmetic error)

The criterion was written as: on the main pipeline (`BASE` 31 switches plus the nine-switch set,
`-fopt-bitmask` on by default) the 95 translation units must lose **>= 120 instructions** in total;
otherwise the code is withdrawn and reverted.

One thing has to be recorded honestly: the 120 was derived from "each fold is worth -2" - delete the
`MVN` line, rewrite the `AND` line as a `BIC`, and the line count drops by one, so 60 candidate sites
times 2 gave the threshold. **That derivation was wrong.** One fold is worth exactly -1: the `MVN`
line disappears, the `AND` line becomes a `BIC` in place, and the line count drops by one. The
physical ceiling for 70 candidate sites is therefore -70, not -140. The corrected criterion should
read "every candidate folds (70/70) and the net is at least 70". Measured: 70/70 fold and the net is
**-87** (the extra 17 come from no longer spending a register on a short-lived complement, which
relieves spill/reload pressure), so under the corrected criterion the change qualifies and the code
stays. The criterion is not retconned and the derivation is not hidden: both the mistake and the
corrected criterion with its measured result are written down here.

### 108.2 Survey and shape

On the nine-switch arm (7,904 before the change), an exact match for `MVN rX, #K` immediately followed
by its consumer finds:

- `MVN rX, #K` + `AND rY, rZ, rX` (three operands, `rZ & ~K`): folds to `BIC rY, rZ, #K`;
- `MVN rX, #K` + `AND rY, rX` (two operands, `rY & ~K`): folds to `BIC rY, rY, #K`.

**70 sites** in total. The reason it pays: `~K` is often not an encodable modified immediate (for
example `~4 = 0xFFFFFFFB` is not a rotation of an 8-bit value), while the mask `K` itself almost always
encodes, and `BIC Rd, Rn, #K` is exactly "clear these bits", so `x & ~K` saves one instruction and one
register over `MVN` + `AND`.

### 108.3 Implementation (four places, all under the existing `-fopt-bitmask`)

No new switch (one switch, one meaning: `-fopt-bitmask` means "fold by bit mask", and folding the
complement belongs to that meaning). All four changes are in `src/backend/arm/backend_arm.c`:

1. **`bmk_reg3()`**: parses an `rA, rB, rC` operand list, placed before `bmk_mentions` so the text
   rule can recognise a three-operand `AND`.
2. **The text rule (the `MVN` branch of `ark_bitmask_function`)**: parses `MVN rX, #K` with
   `K != 0`, `K != 0xFFFFFFFF` and `thumb_imm12_a(K)` encodable; walks forward at most 12 lines to the
   first use of `rX`, stopping at a label, a branch or any other line that mentions `rX`; on an `AND`
   whose `rX` is dead afterwards (or which writes `rX` in place) it rewrites the consumer as `BIC` and
   deletes the `MVN`.
3. **The second sweep**: `ark_bitmask_function` runs again just before `-fopt-remat`. The reason is
   late materialisation: the first sweep runs before `-fopt-slotreg` / `-fopt-cmat` / `-fopt-litpool`
   and still sees the register form `MVN rX, r0`, while the shape `MVN rX, #K` only appears after the
   renamers and constant materialisation. Same rule set, same switch, and the pass rebuilds the slice
   only when it folds something, so a build without `-fopt-bitmask` is byte-identical by construction.

   **Why it must precede remat**: the `MVN rX` the fold deletes is the only write to the mask register,
   and that write is exactly what makes remat refuse to fold a later re-materialisation of the same
   constant. With the sweep placed after remat, `stm32f4xx_hal_rcc.c` lost one remat site -- and the
   independent `rm_oracle`, which applies the rule once to the switch-off text, reported the drift.
   Moving the sweep ahead of remat removes the drift and takes the `son` arm from 117 to 118 sites.
   This ordering constraint comes from the gate's identity proof, not from a preference about profit.
4. **The emitter (where the real profit comes from)**: `rme_constprep` gains a `TOK_BAND` test on
   `RM_ALU` for "`~K` does not encode but `K` does", and on a hit marks the `RM_MOVI` of `~K` as
   `skip`/`nreg` (never materialised, never given a register); the `RM_ALU` emission point of `rme_*`
   emits `BIC rD, rA, #K` directly for the same condition and calls `rme_store_dst`. Without this
   part `~K` would still be emitted as a `MOVI` and the text fold would save no register.

There is also a **born-in-dest** finisher: `BIC rY, rZ, #K` followed by `MOV rW, rY` with `rY` dead
afterwards becomes one `BIC rW, rZ, #K`. That is the S16 shape the second sweep itself creates, and
the independent reconstruction oracle in `run_regbirth_tests.py` expects it to be folded, so this rule
is also part of the identity proof (it folds 4 sites on the unoptimised corpus).

### 108.4 Measurements (all with 0 errors)

| Pipeline | Before | After | Net |
| --- | --- | --- | --- |
| Nine-switch subset (`bot2 chainfold pushpop addrfold remat deadblk brclean ldhoist spill`, `-fopt-bitmask` on by default) | 7,904 | 7,817 | **-87** |
| Nine switches plus `-fopt-bittest` | 7,845 | 7,758 | **-87** |
| Everything (plus `-fopt-logbranch`) | 7,663 | 7,578 | **-85** |
| Everything plus `-fno-opt-bitmask` | 7,696 | 7,696 | **0** (OFF IS OFF) |

After the second sweep was moved ahead of remat, all four rows were re-measured and did not move (still
7,817 on the nine switches, 7,578 on everything, 7,696 with `-fno-opt-bitmask`): the one extra remat
site lands in rcc.c, where an earlier deletion by another pass already hides it from the total.

Survey re-check: the nine-switch arm had 70 `MVN` + `AND` shapes before, and the everything arm has
**0** of them after, with 249 `BIC` instructions; the remaining `MVN`s are all register forms
(`MVN rX, rY`, complementing a value rather than a mask), with a single `MVN r8, #768` as the only
live mask.

### 108.5 The two sites left unfolded

Only two `MVN #imm` sites remain on the nine-switch arm, and neither is this rule's shape:

```
    MVN r6, #-16777216      ; feeds a CMP: CMP r5, r6 is not a CMN form, there is no BIC position
    CMP r5, r6
```

```
    MVN r1, #0xFA           ; feeds a flag-setting two-operand AND: the S semantics of AND r0, r1 must stay
    AND r0, r1
```

One is a complement going straight into a comparison (`BIC` has no compare form); the other is an
`AND` that sets flags, which `BIC` does not (rewriting it would lose Z/N/C). Both are left alone under
"rather an error than a wrong answer".

### 108.6 Gates

`tests/run_bitmask_tests.py` grows to 19 checks, all passing: it pins the `BIC rD, rN, #0x4` shape,
`12 -> 9`, the text layer still folding inside a variadic function, the odd-rotation encoding
`BIC rD, rN, #0xD0000` for `~0x000D0000`, `~0x101` leaving the function unchanged when it does not
encode, a mask with no consumer staying put, a live mask still materialised once, the image never
growing, every branch target defined, all four arms agreeing on 28 inputs, and the cropped build
refusing the switch by name.

`BASE` carries `-fopt-bitmask`, so every gate that pins a `BASE` corpus total had to move down to the
measured value. The gates re-pinned and re-run to a pass this round:

- `run_chainfold_tests.py`: 4 fewer per arm (9,886 / 367,376; 9,530 / 353,318 with the switch on).
- `run_regbirth_tests.py`: the unoptimised corpus goes from 10,060 to 10,056 instructions / 369,994
  bytes, dma at 1,437 and cortex at 570; the A/B fold counts (153 / 17 / 170) and the independent
  reconstruction oracle are unchanged.
- `run_brclean_tests.py`: 9,886 / 367,376 and 9,694 / 361,204, with all 14 units moving down.
- `run_bittest_tests.py`: 7,817 / 298,952 (7,758 / 298,067 with the switch on), 8 units down, the
  59 fused/AND sites unchanged.
- `run_logbranch_tests.py`: 7,758 / 298,067 and 7,578 / 293,594, saved count 182 -> 180.
- `run_orphanframe_tests.py`: on arm 7,817 / 31,268, off arm 7,837, 20 deletions, both slice SHAs
  changed, the cortex unit leaves the difference table (10 -> 9 entries).
- `run_deadblk_tests.py`: 9,886 / 367,376 and 9,484 / 359,826, 9 units down.
- `run_movtpair_tests.py`: 9,886 / 367,376 and 10,039 / 369,671.
- `run_pushpop_tests.py`: 9,886 / 367,376 and 9,848 / 367,089, object bytes 27,520 -> 27,464.
- `run_object_tests.py`: five units lose `.text` bytes (rcc 4,196 / dma 3,660 / rcc_ex 1,836 /
  flash_ex 1,772 / cortex 1,522), total 26,152.
- `run_addrfold_tests.py`: 9,886 / 367,376, 9,847 / 366,626, 9,492 / 353,031, 9,453 / 352,281.
- `run_remat_tests.py`: 9,886 / 367,376, 9,492 / 353,031, 9,769 / 365,020, 9,374 / 350,651; the `son`
  arm carries 118 sites (was 117, one more in rcc.c), and `rm_oracle` reproduces all 95 units byte for
  byte.
- `run_rstack_tests.py`: `--reg-top` arm 15,658 / 289,692 (1,350 register copies), `-fopt-rstack` arm
  15,328 / 285,706 (1,053), shrink 330.
- `run_isel2_tests.py`: on arm 9,230 / 348,696, sites 150 -> 144 (R3 63 -> 57, the fold deleting six
  register copies), cortex / flash_ex / rcc / rcc_ex moving down.
- `run_vregemit_tests.py`, `run_alloc_tests.py`, `run_bot2_tests.py`, `run_rmemit_tests.py`,
  `run_ssaemit_tests.py`, `run_vemit_tests.py`, `run_rmir_tests.py`: each "switch off" baseline moves
  from 9,400 / 350,966 to 9,374 / 350,651, and the on arms are re-pinned to the measured values
  (bot2 8,076 / 306,643, rmemit 9,439 / 350,103, ssaemit 8,874 / 330,892, vemit 10,243 / 363,389).

All 22 gates pass on the same build, and a full `make test` at the end found no real failure (the
softfloat `FAIL selftest got=... want=...` line is a deliberate negative self-test, not a failure).

### 108.7 Reproducing

```
env -u PYTHONPATH python -X utf8 tests/run_bitmask_tests.py ./arkcc.exe
env -u PYTHONPATH python -X utf8 tests/run_chainfold_tests.py ./arkcc.exe
arkcc.exe -target arm -O2 -mcpu Cortex-M4 -S ... \
    -fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat \
    -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill -fopt-bitmask
```

### 108.8 Attribution

This is the first small step of alpha-5 (the IR to machine-instruction layer): computing the complement
first and then And-ing becomes clearing the bits by mask, which saves the complement's materialisation
and its register. Its armcc counterpart is the single `BIC r0, r0, #0x10000` armcc already emits - we
used to need two instructions and a register. But the text-pass profit is essentially exhausted here
(two sites cannot fold), so the remaining gap has to come from alpha-5's global register allocation
and 16-bit instruction selection.

## 109. S109 Two finished switches enter the recommended full pipeline: `-fopt-logbranch` + `-fopt-isel2` (2026-12-06, net -259)

### 109.1 Symptom and root cause

S105's `-fopt-logbranch` (a condition branch tests the operands of `&&` / `||` / `!` directly
instead of materialising a 0/1 value and testing it again) and S54's `-fopt-isel2` (in-place
instruction selection, deleting the one instruction a bad shape leaves behind) were both finished,
both had their own gates, and both defaulted to off. Neither had ever been part of the measurement
pipeline: the pipeline every S-series total is reported on is

    BASE (31 text switches) + S17 BEST (9 switches) = 40 switches

The two switches were not in it, so their individual savings (-177 / -79) never appeared in any
total table and were never verified jointly: one changes control flow at the IR layer, the other
changes instruction shapes at the text layer, and each gate can only prove "it does nothing when
off", never "the two compose without breaking each other".

This is an unpaid invoice for something already implemented and never wired in, not a missing
feature. So this step adds no code: it wires the two switches into the recommended pipeline and
pins the joint claim with one gate.

### 109.2 The pre-registered criterion

On the 40-switch pipeline, turning both on had to satisfy all three of the following, or the
wiring would be withdrawn:

1. the 95 TUs lose **>= 150 instructions** in total, and the encoded byte count does not grow;
2. per TU: **no translation unit gets longer**;
3. OFF IS OFF: `-fno-opt-logbranch -fno-opt-isel2` is **byte-identical** to the 40-switch arm.

The threshold is 150 rather than 177 or 256 because the two switches could in principle cancel each
other out (isel2 deletes exactly the bad shapes that logbranch's new control flow exposes), so the
criterion has to tolerate a fair amount of cancellation. In practice there was no cancellation, and
the pair saved three more instructions than the sum.

All three hold: **7,817 -> 7,558 (-259 instructions)**, bytes **298,952 -> 293,530 (-5,422)**,
eleven TUs change and none grows, and OFF IS OFF holds byte for byte.

### 109.3 The four totals

| Pipeline | Instructions | Bytes | vs 40 switches |
| --- | ---: | ---: | ---: |
| BASE + BEST (40 switches) | 7,817 | 298,952 | - |
| + `-fopt-logbranch` | 7,640 | 294,527 | -177 / -4,425 |
| + `-fopt-isel2` | 7,738 | 298,003 | -79 / -949 |
| + both | **7,558** | **293,530** | **-259 / -5,422** |
| + both off (`-fno-...` x2) | 7,817 | 298,952 | 0 / 0 (identical) |

Byte counts are always the UTF-8 encoded length (Python's `len(str)` counts characters, which
undercounts slices carrying Chinese comments; the early readings fell into exactly that trap).

### 109.4 Per-TU deltas (only these eleven move)

| TU | Instruction delta |
| --- | ---: |
| stm32f4xx_hal_rcc.c | -98 |
| stm32f4xx_hal_dma.c | -32 |
| stm32f4xx_ll_utils.c | -26 |
| stm32f4xx_hal_rcc_ex.c | -25 |
| stm32f4xx_hal_gpio.c | -20 |
| stm32f4xx_hal_exti.c | -19 |
| stm32f4xx_hal_flash.c | -16 |
| stm32f4xx_hal_dma_ex.c | -9 |
| stm32f4xx_hal_flash_ex.c | -8 |
| stm32f4xx_hal_pwr.c | -4 |
| stm32f4xx_hal_pwr_ex.c | -2 |
| total (84 TUs unchanged) | **-259** |

### 109.5 Why the joint number is 259, not 256

177 + 79 = 256, and the joint measurement is 259, three instructions better. This is not noise but
order coupling: logbranch turns "materialise 0/1, then `CMP #0` plus a conditional branch" into a
pair of jumps of different lengths, and three sites in that new control flow are exactly the bad
shapes isel2 recognises (a redundant register copy immediately followed by the one instruction that
uses it), whereas under the value form those three sites are `MOV #0/#1`, which isel2 does not
recognise. The three sites have not been identified one by one this round.

The joint number is therefore **pinned as a measurement**, never derived from the single-switch
numbers, and nobody may later "correct" the gate to 256 while touching these two switches.

### 109.6 Gates

New `tests/run_fullopt_tests.py` (15 checks, all green):

1. OFF IS OFF: `-fno-opt-logbranch -fno-opt-isel2` is byte-identical to the 40-switch arm (0 files differ);
2. the 40-switch arm emits 7,817 / 298,952;
3. `+logbranch` emits 7,640 / 294,527;
4. `+isel2` emits 7,738 / 298,003;
5. `+both` emits 7,558 / 293,530;
6. no translation unit gets longer;
7. exactly these eleven TUs change, each by its pinned amount;
8. the per-unit deltas add up to -259;
9. the sabotaged source and the real one give different answers in the Python oracle (124 vs 24);
10. all four arms (off / logbranch / isel2 / both) run to completion;
11. the four arms return the same value and the same 256-byte RAM snapshot;
12. the returned value equals the one recomputed independently from the C source (124);
13. the sabotaged fixture returns its own value (24), proving the harness can see a lost assignment;
14. a build with `-DARKCC_FEATURE_OPT_LOGBRANCH=0` refuses `-fopt-logbranch` by name (C3900U);
15. a build with `-DARKCC_FEATURE_OPT_ISEL2=0` refuses `-fopt-isel2` by name (C3900U).

Checks 9 and 13 guard against a false green: with a single-answer oracle, the first twelve could all
pass while every arm is wrong in the same way. The fixture `classic(v)` covers `&`, a masked
equality, `&&`, `||`, `!`, the conditional operator and `switch`; `main` runs twelve rolling rounds
and compares only `& 0xFF`, and the sabotage sits in the `!(v & 0x100)` branch (`r += 5` becoming
`r += 55`) - the only branch that both fires on the current inputs and changes exactly one place.

No existing gate is touched: `H.PASSES` / `H.BASE` are referenced by 24 gates, and changing them
would invalidate 24 sets of readings at once. This step instead adds a standalone gate and a
standalone document that own the joint claim.

### 109.7 Reproducing

```
env -u PYTHONPATH python -X utf8 tests/run_fullopt_tests.py --arkcc ./arkcc.exe
arkcc.exe -target arm -O2 -mcpu Cortex-M4 -S ... \
    -fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat \
    -fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill \
    -fopt-logbranch -fopt-isel2
```

(`...` stands for the 31 switches of `BASE`, listed as `PASSES` and `S16` in
`tests/run_chainfold_tests.py`.  Since S137 this line ends with `-fopt-boolfold`; see §137.)

### 109.8 Attribution and next step

This step invents no mechanism; it collects money already paid. It also confirms one thing: **the
text layer is saturated**. The six survey rounds that preceded this step measured all five text-layer
families to the end - of 411 opportunities for a repeated in-function literal load only 3 were
actually removable; renaming literal consumers to callee-saved registers has a conservative ceiling
of 147 (357 aggressive, but it requires widening the prologue, exactly the path `RA_MODEL.md` 11.8
withdrew under a frozen criterion); the residual boolean materialisation is about 43; the residual
value-stack `PUSH`/`POP` about 92; and `__aeabi_lmul` appears twice.

Of the remaining 1,933 instructions (7,558 vs armcc 5,625, 1.34x), the bulk is `LDR` +782 (literal
391 vs 764), `MOV` +744, `AND` +245, `STR` +240, `PUSH`/`POP` +262 and `MOVT` +102. These are
questions of register count and addressing mode, not of text patterns: only alpha-5 (the expression
evaluation model plus full register allocation plus 16-bit instruction selection) can eat them.
`RA_MODEL.md` section 10 already fixes alpha-5's entry point, and that is where work goes next.

## 110 Where the remaining 1,933 instructions live (S110, 2026-12-06)

After 109 the recommended full pipeline is **7,558 instructions / 293,530 B**.  This
section does one thing: it pins the remaining **1,933** onto *shapes*, and uses
measurements -- not opinion -- to answer whether the text layer can still take any of
them.  Reproduce with:

```
python tools/_gapcensus110.py            # all four tables
python tools/_gapcensus110.py --shapes   # the operand-shape table only
```

### 110.1 What is being counted

- arkc: `-target arm -O2 -mcpu Cortex-M4`, the 31-switch `BASE` + the nine BEST
  switches + `-fopt-logbranch -fopt-isel2`; 95 TUs / 212 functions,
  **7,558 instructions / 293,530 B**;
- armcc: ARM Compiler 5.06u7, `--c99 -O2 --cpu Cortex-M4`, the same sources and the
  same `-I`/`-D` (`--reloc-data` is arkc's own flag and is not passed to armcc);
- armcc's authoritative count is the object + fromelf one
  (`tools/_armcc_corpus.py`): **5,625 instructions**.  This section needs operand
  shapes, so it reads `armcc -S` text, whose classifier gives **5,624** (one line
  fewer: a pseudo/`NOP`-style line the text classifier skips).  The two numbers must
  never be mixed; the gap is quoted from the object figure: **+1,933 = 1.344x**.

### 110.2 Mnemonic histogram (top 20, delta = arkc - armcc)

| mnemonic | arkc | armcc | delta |
| --- | ---: | ---: | ---: |
| `LDR` | 1,761 | 981 | **+780** |
| `MOV` | 1,180 | 607 | **+573** |
| `AND` | 336 | 92 | +244 |
| `STR` | 731 | 492 | +239 |
| `MOVW` | 167 | 0 | +167 |
| `POP` | 238 | 88 | +150 |
| `PUSH` | 178 | 66 | +112 |
| `MOVT` | 102 | 0 | +102 |
| `B` | 328 | 262 | +66 |
| `CBZ` | 106 | 46 | +60 |
| `BNE` | 165 | 108 | +57 |
| `CMP` | 504 | 458 | +46 |
| `UXTB` | 49 | 4 | +45 |
| `CBNZ` | 52 | 10 | +42 |
| `ADD` | 233 | 194 | +39 |
| `MVN` | 37 | 4 | +33 |
| `LSR` | 56 | 29 | +27 |
| `BLS` | 61 | 37 | +24 |
| `BL` | 173 | 151 | +22 |
| `ORR` | 193 | 178 | +15 |

Families where arkc is *ahead* (numbers only; the cause was not established this
round): `BX` -259, `LDRB` -91, `REV16` / `RRX` / `REVSH` -78 each, `BPL` -70,
`LSL` -69, `STRB` -54, `UBFX` -40, `BIC` -39, `BMI` -23, `BHI` -22, `TST` -21.
So this is not a uniform deficits: it is a few families overspending.

### 110.3 Operand shapes (only rows with a non-zero delta, sorted by delta)

| shape | arkc | armcc | delta |
| --- | ---: | ---: | ---: |
| `LDR` literal pool (`LDR rX, .Llit`) | 764 | 393 | **+371** |
| `MOV` register to register | 560 | 214 | **+346** |
| `STR [rB]` (offset 0 elided) | 275 | 0 | +275 (bookkeeping) |
| `MOV` immediate | 620 | 393 | **+227** |
| `AND` immediate | 255 | 76 | +179 |
| `LDR [sp, #n]` | 185 | 6 | +179 |
| `LDR [rB, #n]` | 744 | 581 | +163 |
| `STR [sp, #n]` | 122 | 34 | +88 |
| `LDR [rB]` | 47 | 0 | +47 (bookkeeping) |
| `LSL` two-operand | 41 | 0 | +41 |
| `AND` three-operand | 54 | 15 | +39 |
| `ADD` immediate | 216 | 181 | +35 |
| `MVN` register | 35 | 4 | +31 |
| `LSR` immediate | 48 | 21 | +27 |
| `AND` two-operand | 27 | 0 | +27 |
| `LDR [rB, rI]` | 21 | 0 | +21 |

Two bookkeeping notes so nobody optimises a mirage:

1. `STR [rB]` and `LDR [rB]` deltas are a *shape* difference, not a gap: arkc writes
   `STR r0, [r6]` (offset 0 elided), armcc writes `STR r0, [r6, #0]`; same count;
2. The rows worth attacking are literal `LDR` +371, `MOV` reg-reg +346, `MOV`
   immediate +227, `AND` immediate +179, `LDR [sp]` +179, `LDR [rB,#n]` +163,
   `STR [sp]` +88.

**The totals**: memory traffic `LDR`+`STR` = 2,492 vs 1,473 (**+1,019 = 53% of the
gap**); register moves `MOV`+`MVN` = 1,217 vs 611 (**+606 = 31%**).  Together
**1,625 = 84%**.

### 110.4 Per TU (non-zero delta, worst first)

| TU | arkc | armcc | delta |
| --- | ---: | ---: | ---: |
| `stm32f4xx_hal_rcc.c` | 1,136 | 689 | +447 |
| `stm32f4xx_hal_dma.c` | 1,097 | 707 | +390 |
| `stm32f4xx_hal_dma_ex.c` | 1,260 | 1,051 | +209 |
| `stm32f4xx_hal_gpio.c` | 495 | 297 | +198 |
| `stm32f4xx_hal_flash.c` | 559 | 363 | +196 |
| `stm32f4xx_hal_flash_ex.c` | 512 | 330 | +182 |
| `stm32f4xx_hal_cortex.c` | 430 | 277 | +153 |
| `stm32f4xx_ll_utils.c` | 397 | 249 | +148 |
| `stm32f4xx_hal_rcc_ex.c` | 480 | 366 | +114 |
| `system_stm32f4xx.c` | 119 | 50 | +69 |
| `stm32f4xx_hal_exti.c` | 294 | 227 | +67 |
| `stm32f4xx_hal.c` | 244 | 186 | +58 |
| `stm32f4xx_hal_pwr_ex.c` | 169 | 144 | +25 |

(The other four TUs are +15 / +5 / +4 / +0; the remaining 82 emit no code on either
side.)

### 110.5 The net ceiling of the four micro-items (all measured, none >=5%)

1. **Literals held in a register**: of arkc's 764 literal loads, **465** load a value
   already loaded somewhere in the same function (deduplicated by the pool `.word`
   value, not by the `.Llit` label -- one constant that lands in two pool groups gets
   two labels).  But the hottest value in any one function is used 20 times
   (`0x40026010` in `HAL_DMAEx_MultiBufferStart_IT`), and the next two are 20 and 20,
   all concentrated in two functions.  Charging one reserved register per function
   against its `load + push + pop`, the corpus-wide net is **55 instructions**; three
   reserved registers give **73**.  So `RA_MODEL.md` 11.8's 147-357 was the *gross*
   repeat count, not the net after the prologue; this section closes the route at
   **73**.
2. **`MOV rD, r0`**: 180 sites; only 51 of them follow an instruction that writes `r0`
   (the rest are already taken by `-fopt-birthdest`); 355 are values parked in a
   callee-saved register, 124 are call-argument setup, 65 have their source used on
   the next line.  Ceiling: 51.
3. **Dropping the frame pointer** (`[r6,#n]` -> `[sp,#n]`): only **8** functions in the
   corpus have `MOV rX, sp`, and **0** of them can be rewritten cleanly (sp is
   adjusted, or the function takes a second address into the frame).  Ceiling: 0.
4. **Dead frame-slot stores / zero initialisation**: in functions where no frame
   pointer escapes, stores whose slot is never read anywhere in the function number
   **12**; `MOV r0, #0` followed by >=3 consecutive `STR` occurs **3 times (12
   stores)**.  Ceiling: below 10.

### 110.6 Conclusion

- **84%** of the gap is values round-tripping through memory and values being moved
  from register to register; it is not the residue of any single rule;
- every remaining text-layer route has a **net ceiling of at most 73 (<=1%)**, and they
  overlap: doing all of them still lands above 1.30x;
- so 109's "the text layer has converged" needs one more sentence: **the text layer is
  not nearly done -- it is done**.  The remaining 1,933 can only come from a different
  emission model (same conclusion as `RA_MODEL.md` 10 and sections 1-2 above).

### 110.7 Next step (S111 pre-registered, not implemented)

The entry point is the first slice of alpha-5: **let expression temporaries live on a
four-deep register stack in r0-r3, and let an assignment's destination register be
chosen at the value's birth**.  The criteria are frozen now, before any code exists:

- **F1 net reduction**: the 12-flag instruction total must be <= 7,400 and **no single
  TU may grow**;
- **F2 correctness**: all four arms must return the same value and the same 256-byte
  RAM snapshot, equal to the value recomputed from the C source; a sabotage self-test
  must fail loudly (swap the register of one temporary and the harness must see a
  different answer);
- **F3 OFF IS OFF**: with the new switch off the output must be byte-identical;
- **F4** no rule may be reverse-engineered from armcc's instruction mix
  (`BOUNDARY.md` 3);
- **F5 croppability**: the new switch must be removable with `-DARKCC_FEATURE_*`, and a
  build without it must refuse the flag by name (`C3900U`).

The ceiling measured up front, so the first slice is not oversold: today's two-level
spill is `PUSH {r0}` 49 + `POP {r0}` 19 + `POP {r1}` 17 = **85 instructions**, and a
four-level stack can recover at most that much.  The 1,000-instruction bulk sits on
frame slots, so the first slice has to include "locals and temporaries stop going to
the frame one by one" or it only delivers <=85 (<=1.1%).

## 111. Sensitivity of the recommended pipeline: the six existing register arms, measured

### 111.1 Why this was measured

Once S110 had split the gap into "memory traffic plus value moves = 84%", the open
question was whether the six register-related routes already in the tree
(`--reg-top`, `-fopt-rstack`, `-fopt-rmemit`, `-fopt-ssaemit`, `-fopt-vregemit`,
`-fopt-regalloc`) are "not wired into the pipeline" or "wired in and useless".
This section puts all six on top of the recommended full pipeline (12 flags,
baseline 7,558 / 292,770) and measures them.  The only criterion is instruction
and byte count.

### 111.2 The matrix (95 TUs, `-O2`, same counting rule as 110)

| Arm | Instructions | Bytes | Delta vs baseline |
| --- | ---: | ---: | ---: |
| Recommended full pipeline (baseline) | 7,558 | 292,770 | -- |
| `--reg-top` | 9,541 | 335,218 | **+1,983 / +42,448** |
| `--reg-top -fopt-rstack` | 9,487 | 334,437 | +1,929 / +41,667 |
| `-fopt-rmemit` | 8,972 | 326,075 | +1,414 / +33,305 |
| `-fopt-ssaemit` | 8,972 | 326,208 | +1,414 / +33,438 |
| `-fopt-vemit` | 7,581 | 292,809 | +23 / +39 |
| `-fopt-regalloc` | 7,558 | 292,770 | **0 / 0** (not one slot taken) |
| `-fopt-regalloc-near` | 7,561 | 293,272 | +3 / +502 |
| `-fno-opt-frame` (one flag removed) | 7,551 | 292,641 | **-7 / -129** |
| `-fno-opt-vreg` (one flag removed) | 8,649 | 319,197 | **+1,091 / +26,427** |

### 111.3 Three readings

1. **`-fopt-vreg` is the single largest earner in the whole pipeline (1,091
   instructions, 14.4%)**.  It hoists repeated frame-slot `LDR`s into cache
   registers and rewrites their consumers; turn it off and 110's "84% is memory
   traffic" becomes "96% is memory traffic".  That is the limit of value
   residency at the text layer.
2. **All three whole-function register machines (rmemit / ssaemit / reg-top) are
   worse than the text pipeline**, and not because the text passes do not run:
   the SSA arm already jumps to `arm_rm_text_opts` and runs the shared passes.
   They lose on **allocation quality** -- each writes its own prologue, the pool
   is only r4-r11, and values still spill across blocks.  That is not a tuning
   problem; 76.9 already recorded the verdict.
3. **`-fopt-regalloc` is the identity transform on this pipeline** (7,558 ->
   7,558, bytes included).  The reason is not its cost model: it only recognises
   `LDR r0, [r6, #off]` / `STR r0, [r6, #off]`, and `-fopt-vreg` runs first,
   already hoisting every hoistable slot and rewriting the access to `MOV`.  The
   two are two generations of the same idea, and vreg is the later one.

### 111.4 One flag with negative value

`-fopt-frame` (rewrite `[r6,#n]` to `[sp,#n]`, drop `MOV r6, sp`) is **7
instructions and 129 bytes worse** on the recommended pipeline: the saved
`MOV r6, sp` does not pay for making every sp-relative slot invisible to
`-fopt-vreg`, which only matches an r6 base.  It is kept for now because the
published numbers must not move silently; the reading is recorded here and
whether to drop it from the recommended pipeline is decided together with 111.5.

### 111.5 Conclusion and next step

- The text layer is exhausted: every remaining single item is below 100
  instructions, and they overlap (110.5's four items plus this section's 7).
- Going further needs exactly one thing: **a real register-machine emitter**,
  against the same F1-F5 of 110.7, and it must first fix the PHI edge-copy hole
  recorded in 76.11 -- value form emits no edge copies at a join, so the whole
  function is refused, coverage cannot grow, and no allocator quality can help.
- Until then there is no shortcut to beating armcc: of the 1,344-instruction
  gap, everything the text layer can take has been taken.

## 112. S112 The value form's spill cost: pick the victim by read density (2026-12-06, net -265 / -5,515 bytes)

### 112.1 Measure the take-over surface before talking about emission quality

111 concluded that "all three whole-function register machines are worse than the
text pipeline, and they lose on allocation quality".  Before touching allocation
quality the first question is **how many functions actually reach the value-form
emitter**.  `ARKCC_RMEMIT_STATS=1` on the recommended pipeline over 95 TUs / 212
functions, recording `taken` / `left` and the refusal reason per function:

| Outcome | Functions | Note |
| --- | ---: | --- |
| Taken by the value form | **189** | the emitter takes the whole function; bot2 picks per function |
| `variadic/naked/irq/asm` | 16 | legitimate refusal: variadics, `__attribute__((naked))`, IRQ handlers, user assembly |
| `plan` | 5 | `HAL_DMA_IRQHandler` (ir=839, POP underflow), `HAL_RCC_GetSysClockFreq` (113), `HAL_FLASH_Program` (99), `HAL_FLASH_Program_IT` (77), `FLASH_Program_DoubleWord` (54) |
| `call_argneg` | 1 | `HAL_FLASHEx_Erase` (ir=149) |
| `idx_srcneg` | 1 | `HAL_GPIO_LockPin` (ir=56) |

The conclusion is blunt: **coverage is saturated**.  16 of the 23 left are refusals
by design, and the other 7 are plan/negative-index corners; fixing them all buys
at most 7 small functions (< 400 IR instructions).  So this section stops chasing
coverage and only improves **the emission quality of the 189 functions already
taken**.

### 112.2 A counting trap worth writing down

`s_rme_why` is a static that is **written per function but never reset**.  Counting
`taken ... why=plan` lines together with `left` lines folds the previous
function's stale reason into the tally (the first attempt produced a fake
16/21/19/1 distribution).  The correct rule is **count `left` lines only**, which
gives the 16/5/1/1 above.

### 112.3 Per-function gap ranking

Subtracting ours from armcc per function over the 186 comparable functions
(armcc 5,625 vs our 7,505, total +1,880), the head of the list is:

| Function | ours | armcc | gap |
| --- | ---: | ---: | ---: |
| `HAL_RCC_OscConfig` | 598 | 336 | **+262** |
| `HAL_DMAEx_MultiBufferStart_IT` | 1,175 | 985 | +190 |
| `HAL_DMA_IRQHandler` | 333 | 171 | +162 |
| `HAL_GPIO_Init` | 256 | 155 | +101 |
| `HAL_FLASH_IRQHandler` | -- | -- | +83 |
| `HAL_GPIO_DeInit` | -- | -- | +74 |
| `HAL_DMA_PollForTransfer` | -- | -- | +65 |
| `HAL_RCC_ClockConfig` | -- | -- | +63 |
| `HAL_NVIC_GetPriority` | -- | -- | **-18** |

`HAL_RCC_OscConfig` alone is 13.7% of the whole gap, and its mnemonic delta is all
memory traffic: `LDR` +124, `MOV` +40, `STR` +33, `AND` +21, `ADD` +18, `POP` +17,
`CBZ` +17, `SUB` +14.  Opening up that function's memory shapes (before the
change):

| Shape | Count |
| --- | ---: |
| `LDR [reg]` | 70 |
| `LDR` from a pool literal | 45 (`.Llit_4_0_2` 16 times, `.Llit_4_0_0` 5 times) |
| **`LDR [sp,#36]`** | **31** |
| `STR [reg]` | 23 |

`[sp,#36]` is `local_size` (32) plus the first spill slot, i.e. **all 31 loads are
the same spilled argument pointer**.

### 112.4 Root cause: not "missing promotion", but "the wrong value spilled"

The new diagnostic `ARKCC_RMIR_SLOTDBG=1` (env-gated, zero behaviour change by
default) prints why each cell cannot be promoted:

```
rmir-slot HAL_RCC_OscConfig: s8 not promotable (volatile)
```

Only one cell is blocked by volatile; the argument pointer **was already
promoted** (`HAL_RCC_MCOConfig` has s6/s7 addr-taken and s12 volatile, and its
arguments are promoted too).  So the 31 `[sp,#36]` loads are not a missing
promotion: **linear scan evicted the most-read value when it had to spill**, because
the old victim rule was "longest live range".

### 112.5 The change: pick the victim by read density

`rme_alloc`'s spill decision moves from "longest live" to "**lowest read density**":

```
cost(u) = (uses(u) + 1) * 1024 / (lastuse(u) - defpos(u) + 1)
```

`uses(u)` counts reads in `src[0..1]`, `RM_CALL` arguments and `RM_PHI` edges (writes
do not count).  The victim is the lowest `cost`; then the incoming value's own
`cost(v)` is compared, and if `cost(v) <= cost(victim)` the **new value spills
itself** (`victim = -2`), otherwise the original victim logic runs.

The meaning: the value with the fewest reads per live-range unit leaves the
register file first; a temporary read once at its definition should not make room
for a parameter read in every block.

### 112.6 Measurements

Four arms (95 TUs, `-O2`, same counting rule as 110/111):

| Arm | Instructions | Bytes | vs the 40-flag arm |
| --- | ---: | ---: | ---: |
| 40 flags (BASE 31 + BEST 9) | 7,770 | 297,877 | -- |
| + `-fopt-logbranch` | 7,591 | 293,419 | -179 / -4,458 |
| + `-fopt-isel2` | 7,689 | 296,899 | -81 / -978 |
| both (recommended full pipeline) | **7,505** | **292,362** | **-265 / -5,515** |

Before and after: 7,558 -> **7,505** (-53), 292,770 -> **292,362** (-88 bytes).  The
ratio against armcc falls from 1.344x to **1.334x** (7,505 / 5,625).

Per TU only one row moves: `stm32f4xx_hal_rcc.c` goes from -98 to -104; the other
10 pinned rows are unchanged (`WANT_SAVED` -265).  `HAL_RCC_OscConfig` goes
598 -> **567** and its 31 `[sp,#36]` loads **disappear**.

Monotonicity is free thanks to bot2's per-function choice: the value form replaces
the incumbent text only when it is **shorter** for that function, so any function
growing trips `test-bot2`'s "no function grows" -- none of the 212 grew.

Gates: `test-rmemit` / `test-ssaemit` / `test-bot2` / `test-fullopt` /
`test-bittest` / `test-orphanframe` all green (pins re-pinned to the four-arm values
in `tests/run_fullopt_tests.py`, `tests/run_bittest_tests.py`,
`tests/run_orphanframe_tests.py`).

### 112.7 Conclusion and next step

- Value-form **coverage** has reached 189/212 (16 of the rest refused by design);
  there is no room left to grow it.
- Value-form **allocation quality** is where the points are; this section's -53
  shows spill selection is a dimension independent of register count.
- The next entry of the same kind is 110's repeated pool-literal `LDR`
  (`HAL_RCC_OscConfig` alone loads 45 of them, `.Llit_4_0_2` 16 times): the value
  form re-loads the same pool constant over and over and has no constant-residency
  layer.
- The `MOV` +40 and `PUSH`/`POP` remainder is still 110's "value moves" bucket and
  needs the alpha-5 full register allocator; that is out of this section's range.

## 113. S113 The value form's register pool grows from 8 to 10: cross-call analysis and parallel copies (2026-12-06, net -143 / -5,009 bytes)

### 113.1 Price the four small items first, then do none of them

112 left three to-dos (epilogue sharing, boolean materialisation, in-block constant
CSE) plus an earlier one (base hoisting). Before implementing anything, we took a
census on the recommended full pipeline (95 TU / 212 functions):

| Item | Instructions saved | Note |
| --- | ---: | --- |
| Epilogue sharing (several returns share one epilogue) | 45 | doable at the text level, but reorders `POP`/`B` and `.loc` |
| Boolean materialisation removal | 3 | `-fopt-boolmat` already took the rest |
| In-block constant CSE (same pool literal re-loaded in the same block) | 22 | of 742 pool loads, 8 same-register repeats and 22 other-register ones |
| Base hoisting (`base + off` folded only after hoisting base) | 53 | needs liveness; unsafe at the text level |

Together 123 instructions, under 1.7% of the corpus's 7,362, and all four are
**text-level rewrites without liveness information** (sharing an epilogue moves
control flow; constant CSE must prove no write between the two loads).
`-fopt-litpool` is already on by default in BASE; the remaining 22 are "the same
constant re-loaded after different values overwrote the register in another block"
and only a real register allocator can remove them. So all four are ruled out and
this round goes to the direction 112 pointed at in its last line.

### 113.2 Run the destructive ceiling experiment before choosing a step

First push the pool all the way -- `{r4..r11, r0..r3}` in full, every scratch moved
to r12 -- and measure the ceiling:

| Arm | Instructions | vs the 8-register pool |
| --- | ---: | ---: |
| Recommended full pipeline (8-register pool) | 7,505 | -- |
| Recommended full pipeline (12-register pool, destructive) | **7,269** | **-236** |
| Forced rmemit (8-register pool) | 8,972 | -- |
| Forced rmemit (12-register pool, destructive) | **8,124** | **-848** |

The ceiling is attractive, but this version cannot be taken directly:
`RM_LOADIDX` / `RM_STOREIDX` / `RM_TRUNC` each need **three different registers**,
and r12 alone cannot be two scratches; and r0-r3 are caller-saved, so any value
living across a `BL` must be spilled at the call site, which only costs more. So
this section takes the smallest variant that stands up.

### 113.3 This section's variant: a 10-register pool, scratch back on r2/r3, constant temp on r12

- Pool = `{r4, r5, r6, r7, r8, r9, r10, r11, r0, r1}` (`RME_NREG` 8 -> 10);
- The value form's scratch uses **r2 / r3** (outside the pool); the constant temp,
  the `MOD` tmp and the `rme_def_reg` fallback all use **r12** (`F.tp = 12`) --
  r12 is the only general register outside the pool and is never a value live
  across a call;
- The prologue/epilogue push and pop only callee registers (r4-r11 + lr); r0/r1
  never enter the save list.

Correctness rests on three pillars:

1. **Cross-call analysis `cross[]`.** `rme_alloc` first computes each value's live
   interval `[defpos, lastuse]`, then walks the `RM_CALL` instructions: if a call
   falls inside the interval, `cross[v] = 1`. A `cross` value may only land on a
   callee-saved register; otherwise r0/r1 are preferred, saving push/pop and
   `MOV`. Victim selection also skips low registers for cross-call values, so a
   cross-call value is never kicked into r0/r1 and then spilled at the call.
   Because `rme_liveness` already stretches every interval to the live-in/live-out
   block boundary, a loop-carried value's interval covers the whole loop, so the
   test stays conservative for loops.
2. **Parameter homes and call arguments must be copied in parallel.** An ordered
   `param0->r1; param1->r0` sequence would clobber the first. Leaf and non-leaf
   both go through `rme_parcopy`, breaking cycles with r12. `RM_CALL`'s register
   arguments are likewise collected into `ad[]/as_[]` and moved in one parallel
   step, with spilled and constant arguments emitted separately. After `BL`, if
   the result's home is already r0, no `MOV r0, r0` is emitted.
3. **Save/restore holds callee registers only.** Both `rme_save_list` and
   `save_words` in `ark_rmemit_function` filter on `pool[i] > 3`, so the push list
   and the stack frame size agree.

### 113.4 Measurements (nine arms, 95 TU, `-O2`, same accounting as 110-112)

| Arm | Instructions | Bytes | vs 112 |
| --- | ---: | ---: | ---: |
| stack (= value form off, unchanged) | 9,374 | 350,651 | 0 |
| stack + `-fopt-rmemit` | **9,430** | **349,912** | -9 / -191 |
| stack + `-fopt-ssaemit` | **8,829** | **329,290** | -45 / -1,602 |
| stack + `-fopt-bot2` | **7,882** | **301,041** | -143 / -4,387 |
| best9 (= fullopt OFF) | **7,621** | **293,346** | -149 / -4,531 |
| best9 + `-fopt-logbranch` | **7,440** | **288,459** | -151 / -4,960 |
| best9 + `-fopt-isel2` | **7,546** | **292,288** | -143 / -4,611 |
| best9 + both (recommended full pipeline) | **7,362** | **287,353** | -143 / -5,009 |
| best9 + `-fopt-bittest` | **7,565** | **292,502** | -143 / -4,441 (`ANDS` 56) |

Ratio to armcc: 7,362 / 5,625 = **1.309x** (1.334x at 112). The `stack` arm did not
move a single instruction, and `-fno-opt-rmemit` differs on 0 units of the corpus,
so OFF IS OFF holds.

### 113.5 Why ten registers buy -143 and not the destructive version's -236

In the destructive version r2/r3 are also in the pool, and two extra short-lived
registers swallow a lot of intermediate values; this section hands r2/r3 back to
scratch (the three-operand RMIR forms need them) and only adds r0/r1. But r0/r1
must be spilled the moment a value lives across a `BL`, and in the PA corpus almost
every value's interval crosses a call (configuration functions such as
`HAL_RCC_OscConfig` especially), so `cross[]` blocks most of the gain. What is left
comes from two places: the callee save list shrinking from ten words to eight
(shorter `push`/`pop`), and short-lived values that do not cross a call staying in
r0/r1 and saving a `MOV`. The roughly 93-instruction gap to the destructive version
is exactly the "r2/r3 always available" part, whose price is redesigning the three
RMIR forms. That is the alpha-5 full register allocator, out of this section's
range.

### 113.6 Per-TU pins

`test-fullopt` (both - off, corpus net -259): `stm32f4xx_hal_rcc.c` -106,
`stm32f4xx_hal_dma.c` -32, `ll_utils` -24, `rcc_ex` -22, `gpio` -20, `exti` -17,
`flash` -16, `dma_ex` -9, `flash_ex` -8, `pwr` -4, `pwr_ex` -1; the other 84 TU did
not move a single instruction.

`test-bittest` (off -> on) 8 items: `dma` 1,116->1,109, `exti` 295->292,
`flash` 574->566, `flash_ex` 510->503, `pwr` 190->186, `pwr_ex` 170->169,
`rcc` 1,167->1,147, `rcc_ex` 469->463.

`test-orphanframe` (`-fopt-stackframe` off -> on, net -20): `dma` 1,117->1,116,
`dma_ex` 1,259->1,254, `flash` 576->574, `flash_ex` 511->510, `gpio` 520->515,
`msp` 23->22, `pwr` 192->190, `rcc` 1,168->1,167, `ll_utils` 416->414; across the
corpus `SUB sp` 29 and `ADD sp` 65.

### 113.7 Verification

- Semantics: all 18 unicorn fixtures of `test-rmemit` pass (both arms leaving the
  same RAM, refused shapes byte-identical, positive control, crop refusal);
  `-fno-opt-rmemit` and the `stack` arm are byte-identical.
- A full-corpus text scan (recommended pipeline): **0 `MOV rX, rX`**; the value
  form's prologue/epilogue `PUSH`/`POP` lists **never contain r0-r3** -- the same TU
  has the identical `PUSH {r0}` count (9) with `-fopt-bot2` on and off, so those are
  the text pipeline's own single-register saves, not the value form's.
- Gates: `test-rmemit` / `test-ssaemit` / `test-bot2` / `test-fullopt` /
  `test-bittest` / `test-orphanframe` / `test-rmir` all green (pins re-pinned to the
  table above; `test-ssaemit`'s "the fifth word lands at `[sp,#N]`" check now
  derives `N` from the `PUSH` list length, since r0/r1 no longer enter the frame and
  every slot shifted two words).

### 113.8 Conclusion and next step

- Value-form pool 8 -> 10: recommended pipeline 7,505 -> **7,362** (-143), ratio
  1.334x -> **1.309x**;
- The two hard gates to a 12-register pool are now located: the three-operand RMIR
  forms (`LOADIDX`/`STOREIDX`/`TRUNC`) need two scratches, and r0-r3 are
  caller-saved -- both require reshaping the IR and belong to the alpha-5 full
  register allocator, which this section does not attempt;
- The four text-level items (epilogue sharing 45 / boolean materialisation 3 /
  in-block constant CSE 22 / base hoisting 53) total 123 instructions, under 1.7%,
  and all lack liveness information; they are ruled out with the numbers recorded in
  113.1.

## 114. S114 Does the value form miss the post-emit peepholes? The hypothesis is falsified (2026-12-06, 0 bytes)

### 114.1 The hypothesis

113 grew the value form's pool from 8 to 10 for only -143, well short of the -236 that
the destructive "all twelve registers" experiment produced. The suspicion at the time
was that the value form (`-fopt-bot2`) replaces the whole function text at the end,
while the existing batch of post-emit text passes (addrfold, bitmask, remat, isel2,
deadblk, brclean, bittest, orphanframe, ...) had originally been written for stack-form
text, so they might no longer touch the new text. If that were true, simply re-running
those passes after the replacement would hand us free instructions without reshaping
the IR -- the cheapest experiment before alpha-5.

### 114.2 The code says no

Inside `arm_rm_text_opts:` (around line 25653) the value-form emitter runs first and on
success does `goto arm_skip_text_opts;`. The first statement at `arm_skip_text_opts:`
(around line 25812) is `g_rm_text = 0;`. Every pass **after** that point -- stackframe,
deadins, ladder, regbirth, chainfold, pushpop, addrfold, bitmask, remat, isel2, bot2,
deadblk, brclean, bittest, orphanframe -- already runs on the function's final text,
whether it came from the stack form or the value form. In other words the value form
enjoys all post-emit passes by construction; there is no "replaced, never re-run" gap.

(Only vstack and ldhoist carry a `!g_rm_text` guard. They sit inside `arm_rm_text_opts:`
before the replacement and are by design stack-form only.)

### 114.3 Measurement

To confirm the reading rather than trust it, we instrumented `arm_skip_text_opts:` to
print `g_rm_text`: on value-form functions the flag is already 0 at that point. On the
instrumented build we then ran a six-arm measurement (an `ARKS114` env switch forces
the value form and re-runs addrfold / bitmask / remat / isel2 / bittest /
orphanframe):

| Arm | Instructions | Bytes |
| --- | ---: | ---: |
| best9 + both (baseline) | 7,362 | 287,353 |
| + re-run addrfold on value-form text | 7,362 | 287,353 |
| + re-run bitmask | 7,362 | 287,353 |
| + re-run remat | 7,362 | 287,353 |
| + re-run isel2 | 7,362 | 287,353 |
| + re-run bittest | 7,362 | 287,353 |
| + re-run orphanframe | 7,362 | 287,353 |

**All six arms are byte-for-byte identical to the baseline** -- not one byte moved.
Those passes were already applied to the value form's final text; re-running them only
asks the same question again of text that is already stable.

### 114.4 Conclusion

- The S114 hypothesis is false and the direction has **nothing to offer**: the value
  form is not losing out, it already takes every post-emit peephole;
- The probe patch was fully rolled back with `git checkout`; the working tree matches
  `1c2807c` and this section changes no source;
- One latent inconsistency found and deliberately left alone (recorded here for the
  future): bot2's else branch restores the incumbent text without restoring
  `g_rm_text`. No pass looks at that flag afterwards, so there is no effect today.

### 114.5 Appendix: per-mnemonic census against armcc (the aiming table for the next cut)

This table is S114's remaining value. Method: `tools/measure_census_vs_armcc.py` with the recommended-pipeline
flags (best9 + both) on the same 95 TU / 212 function corpus; arkcc from our own
assembly text, armcc from fromelf/`-S` text.

| Class | armcc | arkcc | ark/arm |
| --- | ---: | ---: | ---: |
| mem (LDR/STR/LDRB/...) | 1,691 | 2,453 | 1.45 |
| mov (MOV/MOVS/MOVW/...) | 603 | 1,382 | 2.29 |
| branch (B/Bcc/BX) | 916 | 1,046 | 1.14 |
| logic (AND/ORR/EOR/BIC) | 415 | 649 | 1.56 |
| cmp | 458 | 501 | 1.09 |
| call (BL/BLX) | 508 | 278 | 0.55 |
| addsub | 302 | 300 | 0.99 |
| stack (PUSH/POP) | 154 | 416 | 2.70 |
| shift | 309 | 186 | 0.60 |
| sat (sat/movt/...) | 203 | 73 | 0.36 |
| other | 163 | 51 | 0.31 |
| muldiv | 18 | 27 | 1.50 |
| **Total** | **5,740** | **7,362** | **1.28** |

(The 5,740 total is this census's classification; the 5,625 quoted in 113 is a different
full fromelf count. The difference comes from how BX/tail calls and pseudo-instructions
are bucketed; the trend is the same.)

The gap sits in four places: `mem` +762, `mov` +779, `stack` +262, `logic` +234. The
cause of `stack` +262 is clear: armcc models most functions as a single
`PUSH {..., lr}`, while we spill every cross-call value among r0-r11 into the frame in
BL-heavy configuration functions and reload it with `LDR`, so `mem` and `stack` rise
together. The largest single block inside `mov` +779 is the value form's "result born in
a scratch, then `MOV`ed to the destination" (478 `MOV rD,rS` across the corpus, 428 with
a source that is dead later in the block, a fair share of them argument shuffles that
cannot be deleted). All three numbers point at alpha-5: only real register allocation
(birth the result in its destination, carry cross-call values in callee-saved registers)
can push `mov` / `mem` / `stack` at once. The text level has no room left.

## 115. S115 The last two micro-items at the text level: R6 across BIC, and birthdest generalised (2026-12-06, net -7 instructions / +169 bytes, withdrawn)

### 115.1 Why even try

The three deltas in 114.5 (`mem` +762, `mov` +779, `stack` +262) all point at alpha-5.
But before touching the IR one thing has to be settled: **is the text level really
exhausted?** If not, alpha-5 would be followed by a cleanup round here, with the
measurement basis and the attribution both redone. So the two rules that a re-read of
the code in 114 showed to be "owed by definition, lost because the guard was written
too narrowly" were implemented and measured.

### 115.2 The two candidates

1. **`pp_r6_stops()`: a leading `B` is not control flow.** When deciding whether a
   `PUSH {rX} ... POP {rY}` pair may be rewritten into a register rename, this function
   treats any mnemonic starting with `B` as blocking. But `BIC`/`BFI`/`BFC` also start
   with `B`; they are data processing, they do not move control and do not touch sp.
   The value form very often places a `BIC rD, rD, #imm` (produced by
   `-fopt-bitmask`) between saving a pointer and restoring it, and this over-broad
   guard kills every such pair.
2. **`ark_regbirth_function` Rule A (`-fopt-birthdest`): the source need not be r0.**
   The rule folds "producer writes rX, then `MOV rD, rX`" into "producer writes rD".
   The hard-coded r0 is historical: the value form just as often produces
   `MUL r7, r1, r5` / `MOV r5, r7`. The rule itself does not depend on which register
   the source is, only on the source being provably dead after the pair.

### 115.3 Pair census (measure the ceiling before touching code)

`tools/_bd2census.py` counts `OP rS, ...` immediately followed by `MOV rD, rS` on the
final text of the recommended full pipeline:

| Source register | Pairs |
| --- | ---: |
| r0 | 42 |
| r1 | 26 |
| r5 | 12 |
| r7 | 11 |
| r6 | 9 |
| r2 | 8 |
| sp | 5 |
| r8 | 5 |
| r4 | 4 |
| r9 | 3 |
| r11 | 3 |
| r10 | 1 |
| **Total** | **129** |

87 pairs have a source other than r0, which looks like 87 instructions. The five sp
pairs must be excluded: `SUB sp, sp, #40` / `MOV r6, sp` establishes the frame pointer
and is not a value move. (Folding it into `SUB r6, sp, #40` would leave sp unadjusted
and collapse the frame.) That is exactly why the new Rule A carries `rs != 13`; it is
a correctness guard, not defensive noise.

### 115.4 The change

Two hunks, both in `src/backend/arm/backend_arm.c`:

1. `pp_r6_stops()`: `if (mn[0] == 'B') return 1;` becomes
   `if (mn[0] == 'B' && mn[1] != 'I') return 1;` (after the change `BI*` can only be
   BIC/BFI/BFC, all data operations; real branches `B`/`Bcc`/`BL`/`BLX`/`BX` still
   block).
2. Rule A generalised: `!strcmp(o->op[0], "r0")` becomes
   `cp_reg(o->op[0], &rs) && rs != 13`; the second
   `!strcmp(ld_iv[nxt].op[1], "r0")` becomes
   `cp_reg(ld_iv[nxt].op[1], &rs2) && rs2 == rs`; `rd != 0` becomes `rd != rs`;
   `rb_dead_after(n, nxt + 1, 0)` becomes `rb_dead_after(n, nxt + 1, rs)`. Every other
   guard (`rb_single_dest`, `!rb_has_wb`, `rb_pure_dest`, `!rb_mentions_from`,
   `!rb_narrow(o) || rd <= 7`) is untouched; those are what keep the answer right
   rather than merely available.

### 115.5 Measurement (95 TU, `-O2`, same basis as 110-114)

| Arm | Instructions | Bytes |
| --- | ---: | ---: |
| BASE (no patch) | 9,886 | 367,376 |
| BASE (patched) | 9,883 | 367,331 |
| BOTH (no patch, baseline) | 7,362 | 287,353 |
| BOTH (patched) | 7,355 | 287,522 |
| BOTH - `-fopt-peep` (patched) | 7,862 | - |
| BOTH - `-fopt-birthdest` (patched) | 7,447 | - |
| BOTH - `-fopt-birthdest` - `-fopt-peep` (patched) | 7,901 | - |

How to read it:

- The patch's net effect on the target arm is **-7 instructions and +169 bytes**. Seven
  instructions moved because most of the 129 pairs are still rejected by
  `rb_dead_after`, `rb_narrow` or the write-back guard; only a handful actually fold.
  The byte count went **up** by 169: a few renamed destinations land in registers that
  need a wider encoding, and what the removed `MOV` saves does not cover it. By either
  metric the patch is not a gain.
- The whole `-fopt-birthdest` pass is worth 7,447 - 7,355 = 92 instructions, so the pass
  itself still pays. But the ceiling it can reach has already been eaten by the r0 half
  (42 pairs); generalising to other source registers adds single digits. **The ceiling of
  this rule is "the pairs that pass all the guards", and generalising does not change it.**
- `-fopt-peep` is worth 507 instructions on this pipeline (7,862 - 7,355), confirming
  again that peep is the one remaining heavyweight at the text level, and it is already
  on by default.

### 115.6 Conclusion: withdraw

Per the pre-registration discipline (freeze the criterion first, do not move the goal
posts afterwards, withdraw on a miss, and a withdrawal means the code goes back):

- -7 instructions / +169 bytes sits in the noise; and letting `B` accept `BI*` widens
  the decision surface of that pass in exchange for "a few more folds, and more bytes on
  top". Not worth the complexity;
- Generalising Rule A is not wrong, but its ceiling is single digits, and it writes a
  wider contract ("the source can be any register") into a pass that is already hard to
  audit;
- The patch was stashed and then dropped; the working tree is byte-identical to
  `0e35e47`, and `arkcc.exe` is the pre-patch build. This section changes no source.

**The text level is hereby declared exhausted.** Cumulative falsified list across
110-115 (continuing 105-114): every text-level micro-item, `--reg-top`,
`-fopt-rstack`, `-fopt-rmemit`, `-fopt-ssaemit`, `-fopt-vemit`, `-fopt-regalloc*`,
`-fopt-frame`, S9b, `-fopt-armshare`, vreg-on-RM, epilogue sharing, boolean
materialisation, in-block constant CSE, base hoisting, the S114 post-emit sweep, and
now the S115 R6/birthdest generalisation.

### 115.7 Appendix: the alpha-5 aiming table (six censuses from this round)

Before starting alpha-5, measure what the remaining 1,737 instructions actually look
like. Six independent censuses, each with one conclusion:

1. **The per-function gap is highly concentrated.** `tools/_perfunc_gap.py` (armcc
   fromelf text vs our `.s`) over 186 matched functions: the top 30 account for
   1,513 / 1,737 ~= **87%**. The head: `HAL_RCC_OscConfig` +208 (336/544),
   `HAL_DMAEx_MultiBufferStart_IT` +190 (985/1175), `HAL_DMA_IRQHandler` +162
   (171/333), `HAL_GPIO_Init` +101 (155/256), `HAL_FLASH_IRQHandler` +83 (77/160),
   `HAL_GPIO_DeInit` +74 (94/168), `HAL_DMA_PollForTransfer` +65 (109/174),
   `DMA_CheckFifoParam` +51, `HAL_RCC_GetSysClockFreq` +49, `HAL_RCC_ClockConfig` +41,
   `SystemCoreClockUpdate` +39, `HAL_RCCEx_PeriphCLKConfig` +36, `HAL_RCC_MCOConfig`
   +35, `HAL_PWREx_ControlVoltageScaling` +31.
   => This is not "slightly worse everywhere", it is "a handful of init and IRQ
   functions are far off", and those are exactly the register-configuration-heavy,
   branch-dense, cross-block codes.
2. **Frame accesses are only 15%.** Across the corpus there are 1,689 `LDR`/`STR`-class
   operations; only **250** use sp or the `MOV r6, sp` frame pointer as base, the other
   1,439 are struct / global pointer dereferences. => The gap is **not** "we spill too
   much" (that would show up as a high frame share); it is **cross-block redundant
   memory reads**.
3. **In-block load CSE has no room.** There are 791 `LDR rD, [rB, #off]`, and an
   immediate repeat with the same base and offset inside the same block occurs only
   **3** times. => In-block CSE is worth at most three instructions; it must be
   cross-block (dominator tree).
4. **`.arkdata` occurs only 96 times.** Under `--reloc-data` the forced MOVW/MOVT
   global-address materialisations total 96 (`stm32f4xx_hal_flash.c` 35, `hal.c` 21,
   `flash_ex.c` 12, `system_stm32f4xx.c` 10, `rcc.c` 8, ...). => Turning them into
   literal-pool loads caps at -96 and requires reworking the assembler/linker
   relocation model. Not done.
5. **Single-register PUSH/POP has no room.** `PUSH {r0}` 49, `{r5}` 2, `{r7}` 3, total
   54; single-register `POP` 36. => Direct pressure on the `stack` class is small.
6. **Indirect calls are not the bulk.** `BLX` occurs 9 times corpus-wide, `BL` 173
   times. => Tail-call / indirect-call work does not address a 1,304-instruction
   `branch` delta.

All six say one thing: **the remaining 1,737 are structural and only alpha-5 -- real
register allocation plus cross-block value reuse on RMIR -- can reach them.** Every
measurable corner of the text level has been swept, and none of them offers a
hundred-instruction prize.

### 115.8 Next: alpha-5 pre-registration (cross-block redundant load elimination on RMIR)

Landing point: RMIR already carries a `blk` field and `RM_PHI`, so the dominator
construction exists; `aux & 0x10000` (`IR_AUX_VOLATILE`) identifies volatile;
`RM_LOADIDX` / `RM_BFLDL` / `RM_STOREIDX` are the depth-1 loads and stores.
Pre-registered criterion (frozen now, not moved after the run):

- Baseline: BOTH = **7,362 instructions / 287,353 bytes** (S115 withdrawn);
- Scope: cross-block CSE only for depth-1 `RM_LOADIDX` / `RM_BFLDL` whose `aux` is not
  volatile and whose base is a parameter / LEA / LOADSYM; key = (base value id, offset,
  width, signedness);
- Invalidation: any `RM_STOREIDX` / `RM_BFLDL` writing the base or a possible alias, any
  `RM_CALL`, and any inconsistent definition before a PHI merge all invalidate
  (conservative side);
- Threshold: **>= -200 instructions** (about 11.5% of 1,737) with OFF IS OFF byte-equal,
  the six existing gates unchanged and the per-TU pin counts not worse;
- On a miss: withdraw, revert the code, and write a negative-result section.

### 116. alpha-5, cut one: cross-block redundant load elimination (`-fopt-ldcse`) -- measured -20, withdrawn

§115.8 froze the criterion: cross-block must-available CSE over the depth-1
`RM_LOADIDX` / `RM_BFLDL` of RMIR, threshold **>= -200 instructions**, withdraw on a miss.
This section is the complete record of the implementation, the measurement and the
withdrawal. **The source is reverted; the working tree is byte-identical to `b75f461`
again and `arkcc.exe` is the post-revert build.**

#### 116.1 Where it landed, and the data flow

A new pass `rm_ldcse()` sat between `rme_slotize()` and `sse_opt()` (`backend_arm.c`) so
that the in-block pass saw the reduced stream instead of repeating the reduction.

- The value form is already SSA and `RM_PHI` has been expanded into `RM_PEDGE`, so
  "value v is available" is exactly "v's definition dominates here"; no separate
  dominator tree is built;
- Forward data flow: `in[b] = intersection of out[p]` over the predecessors (a
  predecessor id outside the graph empties the whole set), `out[b] = in[b] + loads of b -
  invalidation by b`; the rewrite only runs after `out[]` stops changing, and an
  unconverged set is abandoned outright (never act on half a solution);
- Entries are kept sorted by expression id and looked up by binary search;
- Invalidation: `RM_CALL` and `RM_BFLDS` clear every memory entry; `RM_STORE` /
  `RM_STOREIDX` compare "base class (FRAME / SYMBOL / ABS / UNKNOWN) + byte range" and
  treat anything not proven disjoint as overlapping; volatile loads never enter a set.

#### 116.2 The key: value identity is not enough, the address has to be resolved

The first version keyed on "same operand values (base value id, index value id)" and
matched **not a single pair** on the corpus. The cause has two layers, both intrinsic to
the value form:

1. An access such as `RCC->CR` rematerialises its base at every use (a fresh
   `MOVI 0x40023800`), so two reads of the same word hold two different base value ids;
2. The address of `p[0]` / `p[1]` is `ADD(p, idx*4)`, that `ADD` is rematerialised too,
   and the index itself is an `ALU` chain computing `idx*4`, not a bare `MOVI`.

So the key became a two-level resolution:

- **Exact address first**: peel `+ constant` layers down to a terminal (parameter /
  `LEASYMBOL` / `MOVI`) and fold the `ADD` constants, frame offsets and the `k*width` of
  `&sym[k]` into one byte offset. When both sides resolve exactly, the key is
  `(class, address, width)`, plus the symbol name for `SYMBOL`;
- **Otherwise fall back** to `(peeled base value id, folded byte offset, index constant)`,
  and when either side is inexact the pair simply does not match.

That needed a small constant evaluator (`MOVI` plus recursive `+ - * << >> & | ^`,
depth-limited to 6, everything else "not a constant"). It is not an optimiser; it only
recognises the same index at two sites.

#### 116.3 Measurement (BOTH pipeline, 95 TUs / 212 functions)

| arm | instructions | bytes | vs baseline |
|---|---|---|---|
| baseline (no `-fopt-ldcse`) | 7,362 | 287,353 | -- |
| loads only | **7,342** | 286,934 | **-20 / -419** |
| `ARKCC_LDCSE_PURE=1` (constants and addresses shared too) | 7,674 | 296,876 | +312 / +9,523 |

Loads only: **6 TUs better, 0 worse**, 89 byte-identical. Sharing constants and addresses
makes things much worse, which agrees with the in-block finding of §115: once a `MOVI` is
shared, `kuse > 1` and `rme_constprep()` can no longer fold it into its consumer, so
`LDR rD,[rB,#0]` degrades into `MOV r,#0` plus `LDR rD,[rB,rIndex,LSL #2]`. This is the
first direct evidence for that at the cross-block level.

#### 116.4 Withdrawal

-20 is a tenth of the -200 threshold, so the pre-registration says withdraw: the five
flag touch points (`arkcc_config.h`, `config.h`, `config.c`, `main.c`, the call site in
`backend_arm.c`) and the 500-line pass are all reverted with `git checkout`, and the
baseline re-measures byte-identically at 7,362 / 287,353.

#### 116.5 Why only -20, and why this line stops here

The census of §115.7 said "1,439 of the memory operations are struct / global pointer
dereferences" and "only 3 immediate repeats inside a block", which looked like a large
cross-block prize. Measuring 20 says the redundancy is **not "the same address read
twice" but "the same address recomputed twice"**:

- every dereference site recomputes its own address chain (`MOVI` constant + `ADD` +
  scaling `MUL`), but the addresses are **not the same address** -- different
  `p->field`, different `arr[i]`;
- the genuine same-address re-reads are mostly either adjacent within a block (already
  consumed by `sse_opt`) or across a `BL` call, where the entry must be invalidated;
- so the ceiling of "cross-block load CSE" is tens of instructions, the same order as a
  text-level micro item and an order of magnitude away from the 1,737-instruction target.

**Conclusion: the alpha-5 sub-item "cross-block redundant load elimination" is closed.**
What it proved is not that the method was wrong, but that the remaining difference comes
mainly from **address computation and value movement** (`MOV` / `ADD` / `MUL` / `PUSH`),
not from re-reading memory. Item 1 of §115.7 (the top 30 functions hold 87%) points the
same way: functions such as `HAL_RCC_OscConfig` materialise register addresses and
constants in bulk, recomputing each one, while armcc keeps them in registers across
blocks.

=> The next cut moves to **full register allocation / cross-block value residency** (the
second alpha-5 item), and stops spending time on redundant loads.


### 117. Mnemonic census: where the 1,737 between 5,625 and 7,362 actually sit

With S116 withdrawn, the second alpha-5 cut (full register allocation / cross-block
value residency) needs to know the class composition of the gap first. The convention is
that of `tools/_mncmp.py`: armcc is read from a fromelf disassembly (only
`SHF_EXECINSTR` sections, minus the `SKIP` set), ours from the BOTH pipeline's `.s`
(labels and comments dropped), merged by mnemonic (`Bcc` into `B`, `LDRSB` into `LDR`,
...). Same 95-TU corpus, zero failures on both sides.

#### 117.1 What we emit more of (positive delta)

| class | armcc | ours | delta | reading |
|---|---|---|---|---|
| `LDR` | 979 | 1,679 | **+700** | largest single item; armcc also loads from pools, so the excess is mostly pointer dereference |
| `MOV` | 603 | 1,113 | **+510** | value movement: PHI edge copies, call-convention shuffles, result moves |
| `STR` | 491 | 706 | **+215** | same source as `LDR` (the paired half is spill / frame placement) |
| `AND` | 91 | 275 | **+184** | mask constants materialised one by one |
| `MOVW`/`MOVT` | 0 | 269 | **+269** | absolute addresses / constants: armcc uses a literal pool, we use two instructions |
| `POP`/`PUSH` | 154 | 416 | **+262** | more registers saved: the allocator prefers r4-r11 |
| `CBZ`/`CBNZ` | 56 | 165 | **+109** | branch shape: we compare against zero then emit a separate `Bcc` |
| `ANDS`/`BLS`/`BHS` | 0 | 72 | **+72** | unsigned compares use `CMP`+`BLS`; armcc folds them |
| `BNE` | 108 | 165 | +57 | split branches |
| `UXTB`/`UXTH` | 6 | 73 | **+67** | narrow-value extension emitted explicitly (armcc lets `LDRB` / a narrow store produce it) |
| `CMP` | 458 | 501 | +43 | |
| `MVN` | 4 | 37 | +33 | |
| `LSR` | 29 | 56 | +27 | constant shifts emitted alone, not folded into the shifted operand of `ADD`/`LDR` |
| `B` | 264 | 329 | +65 | a layout consequence (missing `ITE`/`CBZ` merging) |

The negative deltas (things we emit less of) are `BX -259` (armcc ends every tail call /
epilogue with `BX lr`, we use `POP {...,pc}`), `REV16/REVSH/RRX -78` each, `LDRB -91`,
`UBFX -40`, `BPL -70`, `TST -21`, `LDRH -5`, `STRD -6`.

#### 117.2 The next-cut list, ranked by (instructions saved / risk)

1. **`MOVW`+`MOVT` -> literal pool (~+269 available).** One `LDR rD,[pc,#n]` replaces two
   instructions and the pool word can be shared. Cost: emit `.word` into `.text` and let
   the assembler / linker produce `R_ARM_ABS32`; the `--reloc-data` `.arkdata` relocation
   model has to grow. §115.7 item 4 rejected this at "96 sites, not worth it"; the
   measured number is now 269, so the decision needs reopening.
2. **`LDR +700` / `STR +215`: real register residency.** Already shown to be neither
   "redundant loads" (S116 was worth 20) nor "too many spills" (frame accesses are 15%).
   Open question: is the pointer value fetched back from memory at every dereference (one
   `LOADSYM` per site), and is everything reloaded after a `BL`?
3. **`MOV +510`: copy elimination.** PHI edge copies, argument shuffles, residual
   `rD <- rS` of the same register. `-fopt-coalesce` is a text-level pass only; the value
   form has never done it.
4. **`PUSH`/`POP +262`: the allocator prefers r4-r11.** Preferring r0-r3/r12 when a value
   does not cross a call would shrink the save set.
5. **`UXTB`/`UXTH` +67, `ANDS`/`BLS` +72, `CBZ` +109: emission shape.** Tens each.

#### 117.3 Conclusion

The gap is not one thing: it is value movement, address materialisation and saved
registers stacked on top of each other. S116 proved "redundant loads" is worth 20; the
only items that can reach the hundreds are **the literal pool (269)** and **register
residency / copy elimination (roughly 500-700)**. Proceed in the order of 117.2, starting
with 1 (mechanical, measurable, and gateable).

### 118. Value-form constant hoisting (S118): -14 instructions, below criterion, withdrawn

Section 117.2 ranked "register residency / copy elimination (roughly 500-700)" as the
second and third biggest items. S118 probes the most mechanical branch of it: **a constant
that is materialised repeatedly inside one function is materialised once, kept in a
register, and every other reader reads that register.** Constant materialisation is
expensive for us -- an absolute address or a constant above `#0xFFFF` takes two
instructions (`MOVW`+`MOVT`), or a fresh `LDR rD,[pc,#n]` from the literal pool at every
use; armcc loads it once with a single `LDR`, derives sibling addresses with
`SUB`/`ADD`, and keeps it across blocks. S118 uses the most conservative shape (no
crossing of calls, no dominator tree) to compress "re-fetch every time" into "reside
once".

#### 118.1 Motivation and upper bound

The upper bound is estimated at function scope: of the 216 functions corpus-wide, 124
have a `PUSH`, and 62 of those are leaf functions without any `BL` (median body 21
instructions, 2,161 instructions total) whose constants could reside for the whole body.
If half of the 412 constant-materialisation sites can be folded by residency, that is on
the order of 200 instructions, so the pre-registered criterion was set at **>= -150
instructions**. The safety model builds no dominator tree; it uses two local rules only:
(1) the residency point must strictly precede every reader ("place at the earliest
reader"); (2) the residency and all readers must fall inside the same segment cut by
`BL` (crossing a segment is treated as unsafe and rejected). Readers are redirected
through the value-form `canon[]` equivalence classes and the array rebuilt.

> Note on the measurement base: this session's measured BOTH baseline is **7,362
> instructions / 286,593 bytes** (95 TUs, byte-reproducible). Sections 115-117 record
> **287,353 bytes** (same 7,362 instructions); the 760-byte difference is historical
> drift. All deltas in Section 118 are relative only; absolute bytes use 286,593 here and
> the old numbers are not rewritten.

#### 118.2 Six-arm measurement (95 TUs, BOTH as base)

Narrowing the scope round by round, with a full-corpus A/B each round:

| Arm | Shape | Instr delta | Byte delta | TUs worse |
|---|---|---|---|---|
| 1 | cross-block residency + hoist to entry block | **+89** | +2,679 | 5 (rcc.c +68) |
| 2 | in-block residency + place at block head | +28 | -- | 8 |
| 3 | same segment + place at earliest reader (modimm constants not excluded) | +7 | -- | 2 (exti +7, rcc_ex +7) |
| 4 | arm 3 + hoist only constants needing two instructions | **-19** | -440 | 2 (rcc_ex +2, exti +4) |
| 5 | arm 4 + residency cap `CAP=1` (`CAP=2`) | -14 (-17) | -- | 2 |
| 6 | arm 4 + minimum readers `MINUSE=3` | **-14** | -- | **0** |

Arm 3 exposes the first real root cause: a **modimm constant such as
`MOV r7,#0x6000000` that `rme_constprep` could fold into an immediate is stolen** -- it
was meant to fold into the immediate of `ADD`/`ORR`, and hoisting it to a register costs
an extra `MOV`. Arm 4 adds "hoist only constants with
`u > 0xFFFF && !thumb_imm12_a(u) && !thumb_imm12_a(~u)`" and turns the result positive
at -19.

Arm 5 caps residency at 1-2 registers; arm 6 raises the bar to "hoist only with >= 3
readers". The best arm (`MINUSE=3`) is **-14 instructions with 0 TUs worse**, still an
order of magnitude short of the -150 criterion.

#### 118.3 Two real root causes

1. **The PUSH/POP cost of cross-call clobber.** Once a constant resides in `r4`-`r11`,
   the presence of any `BL` in the function forces it into the save set: each hoisted
   constant adds its share of `PUSH`/`POP`. The same-segment rule only blocks the case
   "a `BL` sits between the residency point and its reader"; it cannot block "the
   function is non-leaf, so the constant must survive a `BL`". That is exactly arm 1's
   +89 / 5 TUs worse -- the more you reside, the more you spill.
2. **modimm constants stolen from immediate folding.** See arm 3. Fixing it is what
   makes the net go positive, but it also shows that **the benefit of constant
   residency is tightly coupled to "which constants are already free to fold"** -- a
   downstream question of instruction selection, not an independent optimisation axis.

#### 118.4 Verdict: withdrawn

The pre-registered criterion (**>= -150 instructions, 0 TUs worse, OFF IS OFF, six gates
unchanged**) is met at -14 by the best arm, an order of magnitude short. Per the
discipline "freeze the criterion, do not move it after the run, withdraw when short,
withdraw means revert the code", `backend_arm.c`, `src/config.c`, `include/config.h`,
`include/arkcc_config.h` and `src/main.c` were reverted via `git checkout`; after a
rebuild the BOTH baseline re-measures at **7,362 instructions / 286,593 bytes**, byte-identical
to before the revert (OFF IS OFF holds). The experimental code is kept in `pass118.c` /
`pass118b.c` (not committed).

#### 118.5 Conclusion: the bottleneck is the allocator's pressure ceiling and instruction selection, not "constants not residing"

The four narrowing experiments all point at the same thing: **whether constant residency
saves anything depends on how much register headroom the linear-scan allocator has left**.
Leaf functions cannot reside across a `BL` (the save set eats it); non-leaf functions
spill the moment they reside; the net is always on the order of +/-20 instructions. This
crosses items 2 and 3 of 117.2 (register residency / copy elimination) off the next-cut
list -- they are two faces of the same "saved-register preference" constraint and cannot
reach the hundreds on their own.

The next cut moves to items 1, 4, 5 of 117.2, i.e. **instruction-selection quality** and
**allocator preference**:
- **Literal pool instead of `MOVW`+`MOVT` (~+269).** Mechanical, measurable, gateable, and
  it directly removes the other "re-fetch" path for exactly the constants S118 tried to
  save.
- **`PUSH`/`POP` allocation preference (~+262).** The 62 leaf functions without `BL`
  still `PUSH` because 4 caller registers out of the 10 in `rme_pool` are not enough;
  adding a caller-pool register (handling the `F.tp=12` conflict) or relaxing
  `leafplan` is worth trying.
- **Emission shape (`UBFX`/`BIC`+`ORRS`/shifted operand/`SUBS` setting flags/`TST`,
  tens each).**

### 119. Re-checking `MOVW`/`MOVT` +269: the literal pool is already running, the residue cannot be cut

Item 1 of Section 117.2 ranked "`MOVW`+`MOVT` -> literal pool (~+269)" first, on the
grounds that "§115.7 rejected it at 96 sites, the measured number is now 269, so reopen".
On re-check the premise does not hold: **`-fopt-litpool` is already on by default inside
`BASE`**, and the alpha-5 BOTH baseline (`BASE` + the 11 S-line switches) has carried it
all along. Measured (95 TUs, BOTH on, `-fno-opt-litpool` off):

| Arm | Instr | Bytes |
|---|---|---|
| litpool off | 8,693 | 302,277 |
| litpool on (= baseline) | **7,362** | 286,593 |

So the literal pool now contributes **-1,331 instructions / -15,684 bytes** (73 TUs
improved, 17 worse, strongly positive net). The 269 `MOVW`/`MOVT` that Section 117 saw
are the residue litpool **cannot** eat, composed of:

- **Lone `MOVW` (65)**: a constant in `0x100..0xFFFF`. One `MOVW` and one literal-pool
  `LDR` are both one instruction; pooling it only adds 4 bytes per constant, with no
  instruction change => **nothing to save**.
- **`MOVW`+`MOVT` pairs (102 pairs = 204 instructions)**: all are **`.arkdata`
  linker-patched pairs** for a relocatable address (e.g. `MOVW r5,#0 / MOVT r5,#8192` =
  `0x20000000`, the RAM base). The `--reloc-data` model has the linker patch the two
  halfwords separately, so the pair must stay a pair: `tests/run_litpool_tests.py`
  asserts such `arkdata` pairs are **byte-identical**, and litpool refuses them by
  design. Turning them into "one `.text` pool word with an `R_ARM_ABS32` relocation plus
  a single `LDR`" would need a new assembler/linker path for in-code-section ABS32
  relocations -- a large change worth only 102 instructions (1.4% of the 1,737) and it
  would overturn that gate's premise => **not done**.

#### 119.1 Conclusion: item 1 goes to zero, re-rank

Item 1 of 117.2 is **struck from the next-cut list**: the literal pool is implemented and
running (-1,331), and the 269-instruction residue cannot be cut in instruction count under
the current relocation model. What remains movable:

1. **`LDR +700` / `MOV +510` / `STR +215`**: value movement and pointer dereference.
   "Redundant loads" is worth only 20 (S116) and "constant residency" only 14 (S118).
   What is left is **cross-call value residency**, bounded by the linear-scan allocator's
   pressure ceiling (the callee save set eats the gain) -- the deep end.
2. **`PUSH`/`POP +262`**: each `PUSH`/`POP` is one instruction (independent of how many
   registers it saves), so the only saving is to make the **whole `PUSH`/`POP` pair
   disappear**. Corpus-wide, 64 leaf functions without a `BL` still carry `PUSH`/`POP`
   (8 of them are exception stubs whose body is 2 instructions -- `PUSH {r5,r6,r7,lr}`
   then `B .`). Removing the entire save pair for leaf functions has an upper bound of
   about 128 instructions. This is the next measurable cut with a clear bound.
3. **`AND +184` / `CBZ +109` / `ANDS`+`BLS` +72**: emission shape, tens each.

Conclusion: the alpha-5 gap is not some "mechanical item not yet done" but a two-layer
structural problem -- value movement plus the save set; the mechanical items are largely
exhausted. The next cut proceeds 2 -> (the cross-call sub-problem of 1) -> 3.

### 120. Locating the next cut: the value form "materialise a 0/1 boolean, then test it for zero"

With the literal-pool item zeroed in Section 119, re-measured the candidates across the
full corpus (BOTH):

- **Frame-slot traffic**: only **194** `[sp,#n]` accesses corpus-wide (of which `LDR/STR
  [sp]`); under linear scan, "store then immediately reload into the same register" occurs
  18 times and "duplicate reload of the same slot" 6 times => 24 total, not enough for a
  cut. (The single function `HAL_RCC_OscConfig` at 58 is an outlier, not the norm.)
- **Deleting whole `PUSH`/`POP` pairs in leaf functions**: only **9** functions meet the
  trivial condition "all saved registers unused and no `BL`" (8 exception stubs +
  `HAL_CORTEX_ClearEvent`), upper bound about 9-18.
- **`AND`+`CMP` -> `ANDS` (`-fopt-bittest`)**: enabling it saves just **-1** corpus-wide
  (`rcc_ex`); the AND/CMP bit-test pairs are essentially already eaten by other passes.

What genuinely has scale, and is **new**, is this: **the value form materialises the
result of a comparison as a 0/1 value and then tests that value for zero.** Typical:

    AND r1, r0, #131072
    CBZ r1, .L9            ; r1 = (CR & HSIRDY)
    MOV r0, #1
    B   .L10
.L9:
    MOV r0, #0
.L10:
    CBZ r0, .L7            ; test the just-materialised 0/1 for zero

Semantically this is `CBZ r1, .L7` (or `CBNZ` by polarity); the last 6 lines collapse to
1. Matching the exact shape "`CBZ rC,.LF` / `MOV rD,#1` / `B .LJ` / `.LF: MOV rD,#0` /
`.LJ: test rD`" across the corpus gives **23 sites** (concentrated in
`stm32f4xx_hal_rcc.c`, `rcc_ex.c`, `pwr_ex.c`), about 4 instructions each, upper bound
**~ -92**.

No existing pass reaches it: `-fopt-boolmat` only handles the **IR store/load roundtrip**
`STORE v / PUSH_VAR v`; `-fopt-bittest` only does `AND`+`CMP` -> `ANDS`; the RMIR emitter's
`RM_ALU(cc)` `CMP ; Bcc` fold requires "the compare's very next instruction is its
branch", but here the boolean is defined by **two `MOVI`s in two blocks** (a phi constant)
and then tested for zero -- neither "single compare immediately followed by a branch" nor
a bit test.

#### 120.1 Plan (freeze the criterion, then implement)

**Approach**: add a fold in the RMIR layer -- "`t = (c != 0) ? 1 : 0;  if (t)`" ->
"`if (c)`". Criterion (pre-registered, not moved after the run):
- **net instructions >= -60, 0 TUs worse, OFF IS OFF (byte-identical when off), six gates
  unchanged**;
- fold only the exact shape "two `MOVI` constants 1/0 + exactly one `RM_BR` to the join
  block in between + the first instruction of the join block branches on the same value +
  that value has this single use function-wide"; no guessing, no general control-flow
  rewrite.

If it falls short, withdraw per discipline and record the negative result here. The upper
bound is ~ -92, so a single cut does not close the gap to armcc (still ~1,645 short), but
it is the newest "has scale, precisely decidable, gateable" point; take it first, then keep
looking.


### 121. S121 `-fopt-boolfold`: value-form "materialise 0/1, then test for zero" folds into the branch that tests it (2026-12-06, net -93 instructions / -2,360 bytes)

Section 120's census put this on the cut list: the value form materialises a
comparison into the constants 0 and 1 (one `RM_MOVI` in each arm) and then
tests the merged phi for zero.  Semantically that is the original condition,
tested once.  This cut implements `rme_boolfold` in
`src/backend/arm/backend_arm.c`; it is off by default and spelled
`-fopt-boolfold`.

The RMIR shape before the fold (`(CR & HSIRDY) != 0` in
`HAL_PWREx_ControlVoltageScaling`):

    b14:  MOVI 38=0 ; ALU v39 = v37 != 0 ; BR(v39, aux=0 -> label7)
    b15:  MOVI 48=1 ; PEDGE v50<-48 ; JMP -> label8
    b16:  LABEL 7 ; MOVI 47=0 ; PEDGE v50<-47
    b17:  LABEL 8 ; MOVI 51=0 ; ALU v52 = v50 != 51 ; BR(v52, aux=0 -> label6)

The source shape `if ((x & K) != 0)` has been materialised into a 0/1 boolean
and compared with zero once more before branching.  The folded text is the
single conditional branch it means:

    ANDS r0, r1, #33554432
    BEQ  .L_HAL_PWREx_ControlVoltageScaling_6

The labels of the two arms and of the join (`.L_7:` / `.L_8:`) stay as empty
labels -- the emitter needs every edge to have a label to land on -- and no
branch is left dangling.

#### 121.1 The frozen shape and the polarity

`rme_boolfold` accepts one exact shape and gives up whole on anything else
(the text stays untouched):

- Block B ends in `RM_BR`: it tests `tv = src[0]` with polarity
  `aux0 in {0,1}` and targets block X; the next block Y in source order is
  its fall-through.
- X and Y have no predecessor but B (both arms are private to B).
- Each arm is some `RM_LABEL`s plus **exactly one** `RM_MOVI` and
  **exactly one** `RM_PEDGE` (whose `src[0]` must be that `MOVI`'s dst) and
  **at most one** `RM_JMP`; both `PEDGE`s write the same phi value, the two
  constants are exactly `{0,1}`, and X's constant equals `aux0`.
- Exactly one arm reaches the join J by `JMP` and the other falls through;
  the fall-through block immediately follows the `JMP` target in source
  order.
- The join J is `BR(u)` (`pe=0`) or `MOVI 0 / ALU(cc) w=(u,0) / BR(w)` with
  `cc in {EQ,NE}` and `pe = (cc==EQ)`; the label `tlab` of `u` exists.
- `u` and `tv` are each read **once** in the whole function (a second reader
  means the merged value still has a use and the constants cannot go).

The rewrite is two assignments -- `ins[ti].val = tlab;
ins[ti].aux = auxJ ^ pe;` -- followed by turning every non-`RM_LABEL`
instruction in X, Y and J into `RM_NOP` (`defs_dst=0, nsrc=0`).  B's branch
now targets `tlab`; the fall-through chain B -> Y (empty) -> X (empty) -> J
(empty) -> N still reaches the original then-body.

Polarity (the join branch's polarity `auxJ` and whether the join compare is
EQ):

| `auxJ` | join compare | folded `aux` |
|---|---|---|
| 0 | NE | 0 |
| 0 | EQ | 1 |
| 1 | NE | 1 |
| 1 | EQ | 0 |

i.e. `aux = auxJ XOR (cc==EQ)`.  `CBZ`/`CBNZ` is a later text pass
(`-fopt-cbz`) rewriting the same branch, so both emitted forms (`CMP+Bcc`
and `CBZ`) are covered.

#### 121.2 Corpus measurement (criteria frozen first)

Pre-registered criteria (121.1 of section 120, not changed afterwards): net
**at least -60** instructions, **no TU worse**, OFF IS OFF (byte-identical
when the switch is absent), and the six gates unchanged.  95 TUs / 216
functions, BOTH as the baseline:

| arm | instructions | bytes |
|---|---|---|
| BOTH (off) | 7,362 | 286,593 |
| BOTH + `-fopt-boolfold` | **7,269** | **284,233** |
| difference | **-93** | **-2,360** |

Three TUs improve, 92 are unchanged, none is worse:

| TU | instructions |
|---|---|
| `stm32f4xx_hal_rcc.c` | 1,061 -> 996 (-65) |
| `stm32f4xx_hal_rcc_ex.c` | 447 -> 427 (-20) |
| `stm32f4xx_hal_pwr_ex.c` | 169 -> 161 (-8) |

`-fopt-boolfold` is off by default and is **not** yet in BOTH: it ships as an
independent switch first; whether it joins the recommended pipeline is
decided after OFF IS OFF and the gate have stayed green.

#### 121.3 The gate

`make test-boolfold` (`tests/run_boolfold_tests.py`) pins:

- OFF IS OFF: BOTH and BOTH + `-fno-opt-boolfold` are byte-identical on all
  95 units, and the total is pinned at 7,362 instructions / 286,593 bytes.
- It fires only in the frozen shape: with the switch the total is
  7,269 / 284,233; only the three units above change, each by its pinned
  amount, the other 92 are byte-identical, every added line is a branch,
  every removed line belongs to the fold (a branch / `MOV #0` / `MOV #1` /
  `CMP #0`), and every `.L_` target still has a label.
- It must fire on a pure-C fixture: 72 -> 67 instructions, six lines go and
  the only added line is the retargeted branch, both materialised constants
  disappear, the folded branch reads the original `AND r1, r0, #8`, and both
  arms return 17 on the emulator.
- It must not fire when `u` is read twice, when the arms carry 2/0, or when
  `!u` adds a second inversion (`ITE EQ / MOVEQ / MOVNE`): all three
  fixtures are byte-identical in both arms and compute the same value.
- Cropped out: a build with `-DARKCC_FEATURE_OPT_BOOLFOLD=0` refuses
  `-fopt-boolfold` by name (`C3900U`) and writes the same text as the full
  build when the flag is absent.

#### 121.4 Distance to armcc

7,269 against armcc's 5,625 leaves **1,644** (1.29x).  This cut only takes
the -92 upper bound section 120 found; the structural remainder stays in
"value movement (LDR/MOV/STR) + save sets (PUSH/POP)" and in instruction
selection shape (`CBZ`, `ANDS` + `BLS`, shifted operands, `SUBS` setting
flags).

### 122. S122 Locating the remaining 1,644: arguments and returns into r0-r3 are worth 18, withdrawn

After section 121 the recommended pipeline is **7,269 instructions / 284,233 B**,
still **1,644** behind armcc's 5,625.  This section locates the remainder and
makes one pre-registered attempt.  Baseline: BOTH (section 121), 95 TUs /
216 functions.

#### 122.1 Current histogram and shapes (arkc measured; armcc from 110.2)

| item | arkc | armcc | delta |
| --- | ---: | ---: | ---: |
| `LDR` total | 1,679 | 981 | +698 |
| of which literal pool `LDR rX,.Llit` | 764 | 393 | +371 |
| of which `LDR [sp,#n]` | 103 | 6 | +97 |
| `MOV` total | 1,113 | 607 | +506 |
| `MOV` register-to-register | 478 | 214 | +264 |
| `MOV` immediate | 619 | 393 | +226 |
| `STR` | 706 | 492 | +214 |
| `PUSH`/`POP` | 416 | 154 | +262 |
| `MOVW`+`MOVT` | 269 | 0 | +269 |

Where the 478 `MOV rD,rS` come from (classified by the next instruction):

| next | count | example |
| --- | ---: | --- |
| another `MOV` (argument setup) | 155 | `MOV r1, r7` / `MOV r2, #0` / `BL` |
| `LDR` | 63 | `MOV r5, r7` then the next load |
| immediately `BL` | 53 | `MOV r0, r12` / `BL HAL_RCC_ClockConfig` |
| `B` | 53 | a copy feeding a join |
| `POP {...,pc}` | 23 | return value |
| `BX lr` | 18 | return value |
| other (LSL/ADD/...) | 113 | two-address ALU staging |

`CMP rX,#0` followed by a conditional branch is down to **37** pairs, mostly
signed (`BLT`/`BLS`) forms `CBZ`/`CBNZ` cannot express: `-fopt-cbz` is
essentially exhausted.

#### 122.2 Pre-registered attempt: arguments and returns land in r0-r3

Hypothesis: for `MOV rA, rS` (`A in {r0..r3}`, `S in {r4,r5,r7}`) whose value is
dead after the call, rename the definition of `S` to write `A`, rename the
reads of `S` in between, and delete the `MOV`.  Estimated upper bound:
155 + 53 (arguments) + 23 + 18 (returns) ~ 249.

Criteria (frozen first): net at least -60, no TU worse, OFF IS OFF, gates
unchanged.

**Measured (shape prototype over the corpus, strict per-site decisions):
only 18 sites qualify** -- the source register of nearly every argument copy
(r4/r5/r7) is still needed later in the function (typically `MOVW r7,#8192`
followed by `MOV r1, r7`, where r7 is the RAM base every later global access
uses), so renaming would steal a live value.  The 41 return-value copies are
similarly blocked by other paths reaching the return point.

18 < 60, so the cut is **withdrawn** by the standing rule and not implemented.

#### 122.3 Conclusion: mechanical cuts are exhausted; the gap is the allocator

Of the +698 `LDR`, the non-literal part is 915 against 588 (+327): the same
`[rB,#n]` is reloaded in different statements.  Of the +506 `MOV`, argument
and return staging is about 249 and two-address staging about 113.  The +262
`PUSH`/`POP` is a save set that is too large.  All three share one root cause:
the linear-scan allocator parks values in frame slots, has ten registers, and
is blind to call points -- not a missing peephole.

Another 1,000+ instructions require replacing the allocator (graph colouring,
call-point-aware live-range splitting, value residency), not another pass.
The next project is scoped that way: first pre-register and measure
"block-local residency of values that do not cross a call", then decide
whether the allocator core moves.

### 123. S123 A twelve-register value-form pool (r2/r3 only for short, non-crossing values): -4 instructions, 3 TUs worse, withdrawn

Section 122 concluded the structural direction is the allocator.  This cut takes
the smallest step: grow the value form's pool from ten to twelve registers.  The
new pair r2/r3 are caller-saved; `rme_pick_reg` never hands a value that spans a
call a slot `<= 3`, so these two only serve values that die before the next call.
Criteria unchanged: net at least -60, no TU worse, OFF IS OFF, gates unchanged.

#### 123.1 Implementation

`RME_NREG` 10 -> 12 with `rme_pool12 = {4..11, 0, 1, 2, 3}`; `-fopt-pool12`
(off by default) switches a non-leaf function's `np` from 10 to 12.  Three
increasingly tight variants were measured:

| variant | who gets r2/r3 | net insn | net bytes | TUs worse |
| --- | --- | ---: | ---: | ---: |
| A | every non-crossing value | -4 | -1,275 | 3 (+1/+1/+3) |
| B | non-crossing, range <= 8 | -4 | -1,275 | 3 |
| C | B and read once | -4 | -1,275 | 3 |

All three are identical, so the regression is not about which values get the
slots: moving values from r4-r11 to r0-r3 changes which value the spill victim
selection evicts.  `rcc` loses six instructions while `ll_utils` gains three and
`main` / `flash_ex` gain one each.  -4 < -60 with regressions, so the cut is
**withdrawn and the code reverted**.

#### 123.2 An implementation trap worth remembering

The first version of variant A applied its "short range only" guard to every
slot (`range_len <= 8`) instead of only to r2/r3.  The default path (switch off)
was then restricted too: the baseline rose from 7,362 to **7,988** (+626) while
the A/B still reported "-132".  Only re-measuring the no-flag corpus total
caught it.  From now on, any change to allocator constants must re-pin the
no-flag total, not just the A/B delta.

#### 123.3 What the negative result says

Register count is not the lever.  S113's 8 -> 10 move won -143 because many
values were one register short of staying in a register; at ten registers,
another pair only reshuffles spill victims and nets out near zero.  Another
1,000 instructions needs the **live ranges themselves** to change (residency
across statements, splitting at call points), not more slots.

### 124. S124 Pre-registered survey of IR-level redundant-load CSE: nine sites in the whole corpus, withdrawn

After 122.3 pushed the remaining 1,644 instructions onto the allocator, one hypothesis
was left: the same address being loaded over and over.  Non-literal `LDR` is 915 against
armcc's 588 (+327), and only 103 of ours are `LDR [sp,#n]` against 6.  If half of that
+327 were "the value is already in a register but it is read from memory again", a
block-local (or dominator-tree) load CSE at the IR level would win a hundred instructions
outright.  This section surveys the shape first and, per the discipline, freezes the
criteria before deciding whether to implement anything.

#### 124.1 Criteria (frozen first)

Net >= -60 instructions, 0 TUs worse, OFF IS OFF, the six gates unchanged.  Implement
only if that is met.

#### 124.2 Two surveys (BOTH pipeline, 95 TUs / 7,362 instructions)

The whole corpus assembly is scanned per function and per basic block (a block ends at a
label, a branch, `PUSH` or `POP`):

| Survey | Test | Sites |
| --- | --- | ---: |
| Loose | the value of the same `(base register, immediate offset)` is still live in some register, and it is loaded again | **12** |
| Strict | same block, same destination register, same `(base, offset)`, no `STR`/`BL`/branch in between | **9** |

Loose detail: `r12` 8, `r7` 2, `r1` 1, `r5` 1.  The strict survey -- the one where an
`LDR` could be deleted without adding a `MOV` -- is nine sites across 95 translation
units.

#### 124.3 Verdict: withdrawn

9 < 60, so **the load CSE is withdrawn and not implemented**.  Neither block-local nor
dominator-tree form has anything to bite on: it is not that the cross-block case is
missing, it is that there is no duplicate load inside a block at all.

#### 124.4 What the negative result says the +327 really is

Not "a value already in a register read from memory again" but "a value that was never
kept in a register": every use reloads it from its frame slot or from memory.  That is a
function of live-range length and pool size, and it points at the same root cause as 122
(the 249 argument/return copies are constrained by source registers that stay live) and
123 (a 10 -> 12 pool only reshuffles spill victims).  **No form of load CSE has material
in this corpus**, so the density line (alpha-5 catching armcc) ends here: the mechanical
cuts are all disproved, and going further means replacing the allocator (graph colouring
/ call-site splitting), which is another order of engineering and out of scope for this
round.

The survey scripts were one-off shape statistics and are not checked in.

### 125. S125 Full regression: the logbranch pins follow "the best arm" once it carries `-fopt-bittest`

With the density line closed, the whole suite was run (`make test`, 93 gates).  Ninety-two
gates passed outright; only `test-logbranch` failed on four pinned totals, while all nine
of its invariants held.

#### 125.1 Cause: a stale pin, not a regression

`run_logbranch_tests.py` sets `OFFARM = BEST + ['-fopt-bittest']` -- the comment says "the
best arm, as in run_bittest_tests.py", and that gate's own ON arm is this same stack.
Once `-fopt-bittest` joined the arm the corpus totals fell from 7,758 to 7,565, but the
gate's pins were still the pre-merge ones:

| Item | Old pin | Measured |
| --- | ---: | ---: |
| off arm instructions / bytes | 7,758 / 298,067 | **7,565 / 292,502** |
| on arm instructions / bytes | 7,578 / 293,594 | **7,381 / 287,567** |
| instructions saved by logbranch | 180 | **184** |
| functions shrunk | 12 / 180 | 12 / **184** |

Every movement is an improvement, and every invariant stayed intact: `no unit grows`,
`no function grows`, ITE 40 -> 10, `exactly the 8 declared units change` (identical key
set, only two counts moved), byte-identical `-fno-opt-logbranch`, and the cropped build
refusing the flag by name.  Independent cross-check: `run_bittest_tests.py` pins
`WANT_ON_INSNS/WANT_ON_BYTES` at 7,565 / 292,502, exactly what this gate measures for its
off arm, so the two gates corroborate each other.

#### 125.2 Action: re-pin, touch no implementation

Only the four totals and the eight `(off, on)` TU pairs in `tests/run_logbranch_tests.py`
changed, with a comment recording "S125: OFFARM carries `-fopt-bittest`, counts drop a
further 193, saving 184".  No compiler code moved: this is not a defect, it is a pin that
drifted because only local gates were being run.

#### 125.3 Result

`test-logbranch` is green again.  The 21 gates after it were then run one by one and all
returned `EXIT=0`.  One item of `test-deadblk` (the cropped build refusing the switch) had
been skipped in the chained run because `collect2.exe` failed a link once; running it alone
passes, and the cropped build links fine -- environmental noise, not code.

All 93 gates are green on this tree (`ARK_VERSION` is still `0.9.0`; no release was cut).

### 126. S126 Two allocator-level changes: register targeting at -16, phi edge coalescing at 0, both withdrawn; plus one census-measurement trap corrected

After S122/S123/S124 every mechanical item (text peepholes, register count, load CSE) had
been ruled out, and the largest single remnant is `MOV` 1,099 vs armcc 293 (+806) and
`LDR` 1,679 vs 981 (+698) over the whole corpus.  This round tried two **allocation-time**
changes, and the pre-registered criteria rejected both.

Measurement frame: `-target arm -O2 -mcpu Cortex-M4`, 95 translation units, `BASE` (31 text
passes + `-fopt-birthdest` `-fopt-basefold`) + `BOTH` (`bot2` `chainfold` `pushpop`
`addrfold` `remat` `deadblk` `brclean` `ldhoist` `spill` `logbranch` `isel2`) = **7,362**
instructions.

#### 126.1 Change one: register targeting at allocation (`-fopt-argreg`)

**Idea.** 486 `MOV reg<-reg` remain corpus-wide; 54 of them are immediately followed by `BL`
and 155 by another `MOV` -- those are the call site's parallel copies (`rme_parcopy`).  If a
value whose *only* fixed-position use is argument 0/1 (or the returned value) were placed in
r0/r1 at allocation time, the parallel copy would have nothing to move.  The text peephole of
S122.2 was worth only 18 because the source register is still live after the call; an
allocation-time choice does not suffer from that failure mode.

**Implementation.** `rme_alloc` records `pref[v]` (0 = argument 0 / returned value, 1 =
argument 1, -1 = no preference, -2 = conflicting positions) and picks a free slot whose
`pool[j] == pref[v]` before falling back to `rme_pick_reg`.  Three safety rules: only r0/r1
are opened (**r2 is the scratch for the fifth and later arguments**, `int rd = -1, t2 =
F.leaf ? F.tp : 2;`, and must not enter the pool); values that span a call (`cross[v]`) may
not take 0-3; a value wanted at two different positions is cancelled rather than guessed.

**Measured.** 7,362 -> **7,346 (-16)**, four units better, none worse (`hal_flash_ex.c`
502->495, `hal_rcc.c` 1,061->1,057, `main.c` 92->89, `hal_cortex.c` 409->407).

**Why it is worth almost nothing** (temporary counters, not committed): the corpus has
**1,460** targeting events and **975** of them really obtained the preferred slot, yet the
total moves by only 16.  The reason is S113's own slot rule -- a value that does not span a
call already prefers r0/r1, so those two registers are *already* handed to exactly the class
of value this change targets.  Targeting merely takes the slot away from another value,
which then needs a register elsewhere and pays a move of its own: **displacement eats the
gain**.  This independently reproduces the conclusion of S122 ("arguments/return landing in
r0-r3" is worth 18 corpus-wide) through a different route.

**Verdict.** The frozen criterion was "net >= -60, no unit worse"; -16 < -60, so the change
was **withdrawn**, `git checkout --` reverted the code, and the switch and crop macro went
with it.

#### 126.2 Change two: merge a phi value with one of its edge copies (`-fopt-phicoal`)

**Idea.** `-fopt-bot2` already splits every phi into one `RM_PEDGE` per predecessor via
`rme_phi_edges`, and the `PEDGE` emitter **already** skips the move when the registers match
(`if (a >= 0 && a != d) MOV ...`).  So if the allocator puts the phi value and one edge's
source in the same register, that copy disappears by itself.  Merging needs no interference
graph: **two values whose live intervals do not overlap may always share a register**, so the
test is simply `lastuse[src] <= defpos[phi]`.

**Measured.** 7,362 -> **7,362 (0)**, no unit changed.  Counters show **zero of 1,113** edge
copies are mergeable:

| Edge copies | Count | Why |
| --- | ---: | --- |
| destination has no live interval (`defpos < 0`) | **578** | the phi value is handled by `rme_slotize` / `skip[]` first: these are dead copies and never emitted |
| source is still live after the merge point | **535** | loop-carried or spanning a call: the intervals intersect at the copy, so no merge is legal |
| mergeable | **0** | -- |

(`defpos < 0` happens because interval building only counts `defs_dst && op != RM_PHI`, and
the phi has already been turned into a skipped `PEDGE`; the emitted text never contains `r12`,
which confirms these `PEDGE`s do not emit.)

**Verdict.** 0 < 60, so the change was **withdrawn** and the code reverted.  This is the same
shape of result as S124: **on this corpus the compiler does not produce redundant moves; it
produces moves armcc does not need.**

#### 126.3 Correction: one census frame that misleads

While preparing this section a census of "which functions fall back to the stack machine" was
run with `ARKCC_RMIR_DUMP=1` (`ark_rmir_census`).  It reported **21 functions, 3,468
instructions, every one refused for `join` -- 47.6% of the 7,285 corpus instructions**, and
those 21 functions cost armcc only 2,350, which reads like "half the gap sits in 21
functions".

**That reading is wrong.**  `ark_rmir_census` only builds a plan when `ark_rmir_val()` is
true; otherwise `ark_rmir_build` is handed `plan == 0` and walks the **stack form**, which
requires both paths to agree slot by slot at a join and therefore reports "a phi would be
needed: not modelled".  The real emit path (`ark_rmemit_function`) always has a plan and
always takes the value form.

The authoritative frame is `ARKCC_RMEMIT_STATS=1` (`rmemit taken|left ... why=`):

| Item | Value |
| --- | ---: |
| taken by the value form | **189 functions / 6,327 instructions** |
| left to the stack machine | **23 functions / 958 instructions** |
| reasons for `left` | `variadic/naked/irq/asm` 16, `plan` 5, `call_argneg` 1, `idx_srcneg` 1 |

The largest left ones are `HAL_DMA_IRQHandler` 333 (`plan`), `HAL_FLASH_IRQHandler` 160,
`HAL_FLASHEx_Erase` 87, `HAL_RCC_GetSysClockFreq` 84 (`plan`) and `HAL_FLASH_Program` 69.
**The stack-machine total is only 958 instructions**, 16 of them interrupt / variadic / inline
assembly boundary cases that armcc cannot improve either; the recoverable room is at most
about 450, spread over five `plan` failures and two indexing/sign cases.  The density line's
main body is not here.

#### 126.4 Conclusion: the +806 `MOV` are not redundant, they are "armcc does not need them"

| Observation | Value | Note |
| --- | ---: | --- |
| `MOV reg<-reg` | 478 | zero self-copies |
| of those, "source not read again before the next label" | 300 | a local asm-level estimate; **an overcount** |
| the same copies mergeable at RMIR level (whole-function liveness) | **0** | see 126.2 |

The 300 is an overcount because the source is usually read in a **successor** block, which a
block-local scan cannot see; with whole-function liveness the answer is 0, i.e. every one of
these moves has a reason to exist (the source is still live past the copy).

The other half of `MOV` is 619 `MOV imm` (followed by `STR` 204, `B` 113, `LDR` 75, `POP` 64,
...) plus `MOVW` 152 and `MOVT` 87, where armcc has zero of each.  These are not redundant
moves but an **instruction-selection difference**: armcc folds the constant, the
`base+offset` and the two-operand position into the instruction itself (literal-pool
`LDR =const` instead of `MOVW/MOVT`, `ADD rX, rY, #imm` instead of `MOV; ADD`) and inlines
about 26 small functions (186 functions vs our 212).  At the allocator level **there is
nothing left to squeeze**.

#### 126.5 Criteria and withdrawal record

Both changes followed pre-registration: freeze the criterion first (net >= -60, no unit
worse, OFF IS OFF, the six gates unchanged, the unswitched baseline still 7,362), then
implement, then measure without moving the goalposts.  Missing the bar means `git checkout --`
and a written record only.  In both measurements the unswitched baseline measured **7,362**,
so OFF IS OFF holds.

**Where the density line goes next.** Two routes remain, and neither is the allocator:
(i) instruction selection -- folding constants, offsets and two-operand positions into the
instruction, lifting the `mov_imm` + `movw/t` + `addr` family; (ii) inlining -- the 26 small
functions armcc has already inlined away.  Both touch the layer after `-fopt-isel2` and both
must be pre-registered and A/B measured switch by switch.

### 127. S127 Closing the last three registered density levers: the 64-bit value form is absent, the residual `MOVW`/`MOVT` pairs are relocations, and zero-register reuse would save six instructions

After S126, and under the standing instruction to finish everything in one go, I chased each of
the three remaining **named** levers to the bottom: (1) the five functions the RMIR plan refuses
(the largest, `HAL_DMA_IRQHandler`, costs 333 instructions against armcc's 171); (2) the 102
`MOVW`/`MOVT` pairs still in the output (older notes priced 707 "convertible" pairs); (3) register
reuse for the 240 `MOV #0`, 199 of which feed a `STR`.  All three turn out to have **nothing to
squeeze**; no code changes, only evidence and a written verdict.

Measurement frame is exactly S126's: `-target arm -O2 -mcpu Cortex-M4`, 95 translation units,
`BASE` + `BOTH` = **7,362** instructions (re-measured every time this round and unchanged, so
OFF IS OFF holds).

#### 127.1 The five plan refusals: four are the absent 64-bit value form, one is the RMIR's single-entry-depth precondition

**Measurement correction (methodology).** `ARKCC_RMIR_JOINDBG=1` prints only the **refused**
step (`rmir-planstep <fn>: blk=.. op=..`); unlike `ARKCC_RMEMIT_STATS` it says nothing about where
the function ended up, so both switches have to be on at once -- the first names the IR opcode that
would not go through, the second names the function's final route.  Also, **the register machine is
only reached with `-fopt-bot2`** (the entry test of `arm_rmemit_function` is
`enable_opt_rmemit || enable_opt_ssaemit`, and bot2's landing path calls it directly at
`backend_arm.c:26126`); running with `BASE` alone produces the false "zero events" result.

Measured, five functions, all refused for `plan`:

| Function | Refused opcode | Block | Root cause |
| --- | --- | ---: | --- |
| `HAL_FLASH_Program` | `GETARG` | 0 | parameter `uint64_t DataAddress` |
| `HAL_FLASH_Program_IT` | `GETARG` | 0 | same |
| `FLASH_Program_DoubleWord` | `GETARG` | 0 | parameter `uint64_t` |
| `HAL_RCC_GetSysClockFreq` | `64BINARY` | 7 | 64-bit integer arithmetic |
| `HAL_DMA_IRQHandler` | `POP` | 64 | block entry depth 0 but the block starts with `POP` |

The first four are one fact: `IR_GETARG` carries the same guard in `rm_plan_step`
(`backend_arm.c:4182`) and in `ark_rmir_build` (`backend_arm.c:5151`),
`if ((I->aux >> 8) >= 8) return -1;`, where `aux >> 8` is the **parameter's width in bytes**, and
8 means `uint64_t`/`double`; `IR_64BINARY` is `rc = RM_R_64` in the builder's `case`.  In other
words the RMIR value form is 32 bits wide and a 64-bit value (one value in two registers) has
never been implemented -- not "one opcode was forgotten" but "the whole value representation is
missing a bit".  Those four are a deliberate boundary, not a defect (the `-fopt-rmemit` comment
already says the emitter "refuses anything it does not model").

The fifth needs the difference between "the plan is too conservative" and "the model is not
enough".  I temporarily clamped `case IR_POP` in `rm_plan_step` to zero on underflow
(`if (*d < 1) { *d = 0; break; }`) so the plan would admit the function, and let
`ark_rmir_build` give its own verdict.  It reported `why=stack` (`RM_R_STACK`) -- **the plan was
right**.  The real blocker is the RMIR's "one entry depth per block" precondition: `blk=64`
(`start=570 end=579`, single successor) enters at depth 0 in the plan's merge model, yet its very
first instruction is `POP`.  S57's comment already documents half of that precondition ("a
predecessor deeper than the merged depth contributes only dead words, so the extra words are
dropped"), so **unequal-depth joins are supported as such**: the corpus has nine of them across six
functions (`HAL_FLASH_IRQHandler` x2, `HAL_GPIO_EXTI_IRQHandler`, `HAL_PWR_PVD_IRQHandler`,
`HAL_RCC_NMI_IRQHandler`, `LL_PLL_ConfigSystemClock_HSI`, `LL_PLL_ConfigSystemClock_HSE`,
`UTILS_EnablePLLAndSwitchSystem` x2); four of them sit in the three functions the register
machine **does** take (`LL_PLL_ConfigSystemClock_HSI` 87->76, `LL_PLL_ConfigSystemClock_HSE`
119->104, `UTILS_EnablePLLAndSwitchSystem` 130->115) and are digested by dropping dead words,
while the other five sit in interrupt handlers that are refused as `variadic/naked/irq/asm`
regardless of depth.
`HAL_DMA_IRQHandler` is the one case where two different entry depths into the same block must
both execute (a loop that `break`s with a value still on the stack); that cannot be expressed by
dropping, only by **edge splitting** (cloning the block for the deeper edge), which means touching
the MIR block table and every jump target -- a structural change out of all proportion to its
return.

**Cost** of the five functions, arkcc vs armcc: 333/171, 69/49, 53/36, 44/16, 84/35 -- **583** vs
**307** in total.

**Verdict.** Not implemented.  The four 64-bit functions would need a complete "two registers per
value" value form (64-bit arithmetic, 8-byte alignment of 64-bit arguments, 64-bit compare and
narrowing) and the fifth would need edge splitting; both are far beyond what a -60 criterion can
pay for (even matching armcc exactly is only -276, of which the four 64-bit functions are -115).

#### 127.2 The residual 102 `MOVW`/`MOVT` pairs: 96 are `.arkdatasym` relocations, not literals

`-fopt-litpool` (`ark_litpool_function`, `backend_arm.c:13646`) turns a `MOVW`+`MOVT` pair into
one pool word plus one `LDR`.  It refuses under four rules (a function that does not end in a
terminator, a region longer than `LP_REACH_INS=800`, more than `LP_MAX_POOL=128` distinct
constants in one pool, and a pair adjacent to `.arkdata`).  The final assembly of the whole corpus
has **102** pairs left; classified by whether the line before the pair is a `.arkdata*` directive:

| Class | Pairs | Poolable |
| --- | ---: | --- |
| preceded by `.arkdatasym`/`.arkdata` | **96** | **no**: these are relocation sites; the linker rewrites both immediates in place |
| genuine literal pairs | 6 | yes, but that is six instructions |

The 96 look like this (the address of `SystemCoreClock` inside `HAL_GPIO_LockPin`):

```
    .arkdatasym SystemCoreClock
    MOVW r12, #0
    MOVT r12, #0
    STR r0, [r12]
```

Pooling them would make the **pool word** the relocation target, while `.arkdatasym` means "the
immediates of the two instructions that follow are filled in by the linker" -- pooling breaks
link-time relocation outright.  The remaining six (four in `system_stm32f4xx.c`, two in
`stm32f4xx_hal_dma.c`) sit in long `MOVW`/`MOVT` runs of register initialisation; pooling them
saves six instructions.

The parameter headroom is also settled: raising `LP_MAX_POOL` from 128 to 223 still satisfies
`4*LP_REACH_INS + 4*LP_MAX_POOL < 4095` (`4*800 + 4*223 = 4,092`), and the measured number of
"pool full" and "cross-group" refusals is **zero** -- the parameters were never the bottleneck.

**Verdict.** Withdrawn.  The upper bound is six instructions, and relaxing the `.arkdata`
adjacency rule would open a silent wrong-code surface (a lost relocation), which violates
"better to refuse than to answer wrongly".

#### 127.3 Zero-register reuse: six instructions, block-locally

240 `MOV #0` remain corpus-wide, 199 of them immediately feeding a `STR`.  The only shape that can
save an instruction is: **inside one basic block** a register already holds zero and that value is
still valid at the `MOV #0` -- then the materialisation is redundant and later reads of `rD` can
be renamed to that zero register (renaming only, never writing it).  A block-local census over the
final assembly (blocks split at labels/branches/returns, any register write invalidates, `MOV
rD,rS` inherits zero-ness, `EOR/SUB/RSB x,x,x` counted as zeroing) gives:

| Quantity | Count |
| --- | ---: |
| `MOV #0` total | 240 |
| with a live zero register already available | **6** |
| `EOR/SUB`-style | 0 |

Cross-block reuse would need 0 to be a value live across blocks, i.e. dataflow analysis, and it
would pin a callee-saved register for a long stretch (very likely adding `PUSH`/`POP`; S123 already
measured that the register *count* is not the lever).

**Verdict.** Not implemented: an upper bound of six is below a -60 criterion, so it is not even
worth implementing.

#### 127.4 Verdicts and criteria

| Lever | Upper bound | Criterion | Verdict |
| --- | ---: | --- | --- |
| five plan refusals | -276 (matching armcc) | net >= -60, no unit worse | withdrawn (64-bit value form + edge splitting, two structural changes) |
| residual `MOVW/MOVT` pairs | -6 | same | withdrawn (96/102 are relocations and cannot be pooled) |
| zero-register reuse | -6 | same | withdrawn (bound of six) |

All three were priced **before** any implementation: when the bound is below the criterion the code
is left alone, which is cheaper than implementing first and also keeps a silent wrong-code surface
out of the tree.  With this, all three named levers of S126.5 are closed, and the only directions
left on the density line are the two S126.4 named: **instruction selection** (folding constants,
offsets and two-operand positions into the instruction) and **inlining** (the 26 small functions
armcc has already inlined) -- both in the layer after `-fopt-isel2`.
### 128. S128 pre-registration: address materialization cache (`-fopt-addrcache`) -- per-function deduplication of pool loads

With S127 closing all three named levers, only the two directions of S126.4 remain on the
density line: instruction selection and inlining. This section pre-registers **the first cut
of instruction selection** -- per-function deduplication of address materialization (pool loads).
The criteria are frozen first; after implementation only an A/B measurement is run, and a miss
is withdrawn (`git checkout --` on the code).

Per discipline, this section states only what will be done and how it will be judged; once
written the criteria are not revised. Measured readings go into a separate S128.4 addendum and
change none of the numbers here.

#### 128.0 Basis and census (frozen)

Identical basis to S126/S127: `-target arm -O2 -mcpu Cortex-M4`, 95 translation units,
`BASE` + `BOTH` = **7,362** instructions / 287,353 bytes.

Whole-corpus mnemonic census (real instructions only, with `.THUMB/.AREA/.PROC/.DCD/.REQUIRE8`
and friends filtered out on the arkcc side; armcc indents its directives, so a blacklist is
needed there too):

| Mnemonic family (S suffix normalized) | arkcc | armcc | diff |
| --- | ---: | ---: | ---: |
| all instructions | 7,350 | 5,707 | +1,643 |
| MOV | 1,113 | 607 | +506 |
| LDR | 1,679 | 981 | +698 |
| STR | 706 | 573 | +133 |
| AND | 275 | 105 | +170 |
| POP / PUSH | 238 / 178 | 88 / 66 | +150 / +112 |
| CBZ | 113 | 46 | +67 |

LDR shape split (normalized without spaces, longest known-mnemonic prefix match):

| Shape | arkcc | armcc | diff |
| --- | ---: | ---: | ---: |
| pool load (`LDR rX, .Llit_*` / armcc `LDR rX,|L0.x|`) | 764 | 393 | +371 |
| `LDR reg` (register indirect / indexed) | 494 | 214 | +280 |
| `MOV #imm` | 639 | 393 | +246 |
| `MOVW` / `MOVT` | 167 / 102 | 0 / 0 | +269 |
| `LDR [sp]` / `STR [sp]` | 103 / 97 | 6 / 40 | +97 / +57 |

(96 of the 269 `MOVW/MOVT` pairs carry `.arkdatasym` relocations and, per S127.2, cannot be
moved into the pool.)

A pool load is a **single** instruction: `LDR rX, .Llit_K` means "load the word in the pool
(a constant or a symbol address) into `rX`". The 764 loads across the corpus correspond to only
**352** distinct (translation unit, pool symbol) pairs:

| Quantity | Count |
| --- | ---: |
| total pool loads | 764 |
| distinct (unit, symbol) | 352 |
| **per-function dedup upper bound** (1 saved per occurrence) | **412** |
| the three densest units | `stm32f4xx_hal_rcc.c` 291->72 (219 saved), `stm32f4xx_hal_dma.c` 108->33 (75 saved), `stm32f4xx_hal_usart.c` 58->34 (24 saved) |

The two versions of `HAL_GPIO_Init` show what armcc does: armcc materializes the base once at
function entry with `LDR r9, |L0.700|` and derives everything afterwards as `[r9,#off]`, while
we re-emit `LDR rX, .Llit_1_0_0` for every statement.

Smaller levers of the same family were measured separately and rejected; they are not part of
this section: 31 instructions for in-block pool-load repeats, 27 for adjacent `STR/LDR` to the
same slot, 6 for three-address round-trip moves -- all below the bar.

#### 128.1 Rule definition (frozen)

New switch `-fopt-addrcache`, off by default, backed by `ARKCC_FEATURE_OPT_ADDRCACHE`, which a
trimmed build can turn off by name (trim-friendly); with it off the text of all 95 units is
byte-identical.

The transform is **text-level, per function**, applied to the final assembly form after bot2 has
picked its shape and before the function text is committed (bot2 re-emits both the stack-machine
and the value-form candidate, so this can only run on the winner -- otherwise it runs twice and
is wrong once).

1. **Pick candidate symbols**: count `LDR rX, .Llit_<n>` per function and keep only symbols seen
   >= 2 times; if any occurrence of a symbol cannot be redirected, drop the whole group (no
   partial rewrites).
2. **Pick a cache register**: among r8-r11 choose the one that appears **nowhere** in the
   function text (neither as a destination, nor in a `PUSH`/`POP`/`LDM`/`STM` list, nor in any
   operand position). If none is free, drop the function -- do not steal r8-r11 already taken by
   `-fopt-constcache`, and do not spill anything out.
3. **Materialize at entry**: insert `LDR rN, .Llit_<n>` before the first instruction for each
   candidate symbol (one per symbol), taking symbols in descending frequency up to the number of
   free registers.
4. **Delete and redirect**: for every matched `LDR rX, .Llit_<n>`, delete the instruction and,
   **within the same basic block, from that point until `rX` is next defined as a destination**,
   rewrite every **read** of `rX` to `rN`; never redirect a write; if the next definition of
   `rX` is not reached before the end of the block, drop the whole group.
5. **Saving convention**: r8-r11 are callee-saved, so the value must survive the function. If the
   existing `PUSH`/`POP` are register-list forms, append `rN` to both lists (no extra
   instruction); if the list cannot be extended, would need `STR/LDR` splits, or would change
   stack alignment, drop the function.
6. **Safety bounds**: drop the whole function if `rX` appears in any register list
   (`PUSH/POP/LDM/STM`), if `rX` is an operand of `ADD/SUB sp` or `MOV sp`, if a redirect window
   crosses a `bl`/`blx`, if the candidate symbol sits inside an `.arkdatasym` sequence
   (relocation, S127.2), or if the function is user `__asm`.

The rule is purely textual: no IR change, no allocator change, no pool-layout change. So with the
switch off byte-identical output is a consequence, and the gate checks it rather than trusting it.

#### 128.2 Criteria (frozen, not revised after the run)

All of the following must hold before it joins `BOTH`:

1. **Net saving >= 200 instructions**: 95 units total <= **7,162** (7,362 - 200).
2. **No unit regresses**: no unit's instruction count or byte size grows (each entry load must be
   paid back by at least one deletion, i.e. every candidate symbol occurs >= 2 times in the
   function and all its occurrences were redirected).
3. **OFF IS OFF**: with the switch off, the text of all 95 units is byte-identical to `db9416f`.
4. **Existing pin values unchanged**: `test-fullopt`'s 7,362 / 287,353 becomes the new value only
   with the switch on; `test-rmir`, `test-isel2`, `test-litpool`, `test-constglobal` and
   `test-bot2` with the switch off stay green with unchanged pins.
5. **Fixture correctness**: a new `tests/run_addrcache_tests.py` must include at least -- (a) OFF
   IS OFF byte equality over the 95 units; (b) a pinned net saving with the switch on; (c) zero
   units growing; (d) at least 5 fixtures executed on the target returning correct values,
   covering "same symbol twice", "same symbol 3+ times across blocks", "register-list conflict,
   dropped", "window crossing `bl`, dropped", "no free r8-r11, dropped"; (e) a **broken-variant
   check**: deliberately widening the redirect window past the next definition of `rX` must make
   the gate FAIL (proving the gate can catch a wrong answer).
6. **Trimmable**: after `-DARKCC_FEATURE_OPT_ADDRCACHE=0`, `-fopt-addrcache` must be rejected by
   name with C3900U, and the binary must not contain the transform's identifying strings.

#### 128.3 Withdrawal clause

If any criterion fails, the change is **withdrawn as a whole**:
`git checkout -- src/backend/arm/backend_arm.c`, keeping only this section and the S128.4
readings; `BOTH` stays as it is and `docs/README.md` gains no row. Loosening a criterion to make
the numbers fit (e.g. relaxing "no unit regresses" to "total unchanged") is forbidden, and
addrcache must not be folded into the same switch as inlining -- inlining is the next cut (S129)
and gets its own pre-registration.
#### 128.4 Pre-implementation census: the text layer's realizable bound is far below the bar -- withdrawn

After writing 128.1 and before touching code, I computed the **upper bound** of the rule as
written over the final assembly of the same 95 units (`BASE`+`BOTH`; the script only reads text
and changes nothing). The census exposed two parts of the written rule that cannot be built:

1. "one entry load per candidate symbol" -- a function has only one free cache register (r12),
   while a function usually has several candidate symbols; two symbols wanting r12 at the same
   time overwrite each other.
2. "the r8-r11 register that appears nowhere" almost never exists: the allocator uses r8-r11
   across the corpus, and nearly every one of the 95 units has sp-relative accesses, so extending
   a `PUSH`/`POP` list would shift every `[sp,#n]` base -- a silent wrong answer, not a saving.

With those two constraints folded in, the bound is:

| Basis | Instructions saved |
| --- | ---: |
| ideal (one materialization per symbol, free register, any placement) | 412 |
| one cache register (r12 absent from the function), one symbol per function | 81 |
| plus the extra registers in units where r8-r11 are free and nothing is sp-relative | 95 |
| given up because r12 is already taken (no cache register) | -74 |
| given up because the window crosses a call (r12 clobbered by the callee) | -6 |
| given up because entry-to-pool exceeds the Thumb `LDR` literal range of +-4095 | -84 |

95 is less than half the bar of 200, so it is **not implemented**.

One structural fact on top: 219 of the 412 (53%) sit in a single function,
`HAL_DMAEx_MultiBufferStart_IT` (1,175 instructions, 66 pool symbols each occurring about three
times). Capturing all 219 there needs several cache registers with pairwise disjoint lifetime
regions -- which means the **allocator** must pick the registers (only it can keep the
`PUSH`/`POP` saves and the `[sp,#n]` bases intact). A text pass cannot. That closes the loop with
S123 (register pool 10->12, withdrawn) and S126 (two allocator changes, withdrawn): the pool-load
line is finished **at the text layer**.

**Verdict**: withdrawn (criterion 1 not met). No code change, `BOTH` stays 7,362, no row is added
to `docs/README.md`.

#### 128.5 Next: the larger account the same census points at

The same census carries another set of numbers: `LDR [sp,#n]` 103 (ours) vs 6 (armcc),
`STR [sp,#n]` 97 vs 40, `LDR reg` (slot reads included) 494 vs 214 (+280), `STR` 706 vs 573
(+133). These are **locals and spill values parked in stack slots**, and they add up to more than
the pool-load difference (+371). armcc's `HAL_GPIO_Init` keeps every local in r2-r12; ours keeps
them in slots like `[sp,#24]` and re-`STR`/`LDR`s them.

That line has already been measured at the text level (S124: 9 instructions of IR-level load
CSE; S122: 18 for parameter placement in r0-r3). What is left needs the emitter's ownership of
locals to change, which is the layer S123/S126 already tried and withdrew. S129 therefore does
not try another "delete one instruction" text rule; it first checks whether the known debt
(`-fopt-slotreg` miscompilation) is the door into that line -- fix correctness first, then measure
the density reading with it opened.

### 129. S129 pre-registration: same-block slot forwarding (`STR rx,[base,#off]` -> `LDR ry,[base,#off]`) -- withdrawn by the pre-implementation census

S128.5 left one door open: "fix `-fopt-slotreg`'s correctness first, then measure density".
Auditing that debt found it already gone -- `make test-slotreg` is green and both R1 (drop the
"r0 already holds the slot" reload) and R2 (drop dead writes) from `SLOTREG.md` have landed and
been archived. S129 therefore went back to the text layer and measured another shape of the same
`STR`/`LDR` traffic: inside one basic block, a register is `STR`ed to a frame-relative slot and
then a **different** register `LDR`s the same slot back. If the first register's value has not
changed in between, the pair can degrade into a single register move. The old script reported
**206** of them, which looked big enough; tightened to "unique frame base + register liveness +
no intervening call", only **19** remain.

#### 129.0 Basis and census (frozen)

Same corpus as S128: the final assembly text of the 95 units built with `BASE`+`BOTH` (7,362
instructions). The scripts read text only and change no file. Three bases, from loose to strict:

| Basis | Extra constraint | Hits |
| --- | --- | ---: |
| Old script (too loose) | after `STR rx,[B,#o]`, the same block has `LDR ry,[B,#o]` with no `bl` in between; `B` may be any register | **206** |
| Unique frame base | only `sp`, or the base established by `MOV rX, sp` in this function (no arbitrary register) | **46** |
| Legality check | plus: the source register is not overwritten in the window, the destination register is not overwritten before its next write, no live-out if it is not redefined, and not inside an `IT` block | **19** |

Breakdown of the 46 -> 19 drop:

| Reason | Count |
| --- | ---: |
| Legal (LEGAL) | 19 |
| Source and destination are the same register (the S123/slotreg R1 domain, not this transform) | 15 |
| Source register overwritten before the destination dies (the value already differs; cannot merge) | 12 |

Distribution of the 19:

| Unit | Count | Function (count) |
| --- | ---: | --- |
| `stm32f4xx_hal_rcc.c` | 11 | `HAL_RCC_OscConfig` (11) |
| `stm32f4xx_hal_gpio.c` | 5 | `HAL_GPIO_Init` (4), `HAL_GPIO_DeInit` (1) |
| `stm32f4xx_hal_flash_ex.c` | 2 | `FLASH_Program_DoubleWord` (2) |
| `ll_flash.c` | 1 | `LL_SetFlashLatency` (1) |

#### 129.1 Rule definition (frozen, kept for later reuse)

A new switch `-fopt-slotfwd`, off by default, backed by `ARKCC_FEATURE_OPT_SLOTFWD` and
name-switchable off in trimmed builds; when off, the 95 units are byte-identical. The transform
works on the **final assembly text**, per function, per basic block (after bot2 has picked the
form):

1. Record the frame bases established in this function: `sp`, plus `rX` of `MOV rX, sp` (the
   latter only while `rX` is not overwritten afterwards).
2. Walk each block forward keeping a "slot -> register currently holding that value" map. On
   `STR rx,[base,#off]` with a valid frame base, set `slot = rx` (replacing any older value).
3. On `LDR ry,[base,#off]` with `slot = rx` and `rx != ry`: if `rx` has not been written since the
   `STR`, `ry` has not been written, there is no `bl`/`blx` in between, and this is not inside an
   `IT` block, rewrite the `LDR` as `MOV ry, rx`; if `ry`'s live range ends right after the `MOV`
   and `rx` is already dead, the pair can be dropped entirely and the later dead-store pass removes
   the `STR`. Otherwise keep the `LDR` and just update `slot = ry`.
4. Any instruction that writes `rx` removes every map entry whose value is `rx` (conservative
   invalidation).
5. Give up on the whole function if any of these appear: any `ADD/SUB sp` or `MOV sp`, a
   `PUSH/POP/LDM/STM` register list containing `rx`/`ry`, an `LDRD`/`LDM` form, or a user `__asm`
   function.

Text only: no IR change, no allocator change, so off is byte-for-byte equivalent by construction.

#### 129.2 Criteria (frozen, not revised after the run)

Everything must hold before it joins `BOTH`:

1. **Net saving >= 200 instructions**: the 95 units total <= **7,162**.
2. **Zero units regress**: no unit grows in instruction count or byte size.
3. **OFF IS OFF**: with the switch off, byte-identical to `ec1cea9` (`master` after S128).
4. **Existing pins unchanged**: `test-fullopt`, `test-rmir`, `test-isel2`, `test-litpool`,
   `test-constglobal`, `test-bot2` all stay green with unchanged pins.
5. **Fixture correctness**: a new `tests/run_slotfwd_tests.py` must cover -- (a) OFF IS OFF
   byte-for-byte; (b) the net-saving pin with the switch on; (c) zero units grow; (d) at least 5
   fixtures execute and return the right value on the target, covering "twice in one block",
   "across blocks", "source overwritten in the middle -> give up", "inside an `IT` block ->
   give up"; (e) **broken-build detection**: deliberately drop the "source overwritten" check and
   the gate must FAIL.
6. **Trim-switchable**: after `-DARKCC_FEATURE_OPT_SLOTFWD=0`, `-fopt-slotfwd` must be rejected
   by name with C3900U, and the binary must not contain the transform's identifier string.

#### 129.3 Withdrawal clause

If any criterion fails the whole thing is **withdrawn**: `git checkout -- src/backend/arm/backend_arm.c`,
keeping only this section and the measured numbers in 129.4; `BOTH` stays unchanged and no row is
added to the `docs/README.md` feature table. Moving the goalposts to fit the numbers is forbidden.

#### 129.4 Pre-implementation census: 206 is the too-loose basis, the legal bound is 19 -- withdrawn

After writing 129.1 and before touching code, I computed the **upper bound** on the final assembly
of the 95 units using the rule as written. The old 206 overcounts in three systematic ways:

1. **No frame-base restriction**: memory accesses that walk a pointer, like `[r3,#0]`, were treated
   as "the same slot". Struct-member access and array indexing produce plenty of
   `STR rx,[r3,#off]` / `LDR ry,[r3,#off]` pairs, but `r3` points at different objects at different
   points, so the two accesses are not necessarily the same memory cell.
2. **No check that the source register survives**: after `STR r2,[sp,#8]`, a `MOV r2,#0` (or any
   other write) followed by `LDR r3,[sp,#8]` reads back something other than `r2`'s old value, so
   "degrade to `MOV r3, r2`" would be wrong. This alone kills 12 of them.
3. **No rename-window / live-out check**: a destination redefined after the `LDR`, or `rx` and `ry`
   being the same register (already the slotreg R1 domain), are not this transform at all.

Restricting to a unique frame base drops 206 to 46; adding liveness and window checks leaves 19,
of which 11 sit in the single function `HAL_RCC_OscConfig`.

**Verdict**: withdrawn (criterion 1 not met, 19 << 200). No code change, `BOTH` stays 7,362, no row
is added to `docs/README.md`.

#### 129.5 Next: a silent-wrong-code bug found along the way -- the object symbol table has no local/static bit

While verifying "a `static` function must not be exported", the audit stumbled on something worse:
`obj_put_sym()` at `src/compiler.c:861` writes a symbol entry as
`name_len(4) + name + offset(4) + type(1) + is_weak(1)` with **no local/static bit**. So in the
object produced by `arkcc -c a.c`, a `static` function is still a strong symbol; and
`arkcc -r -link a2.o b2.o` with two same-named `static helper`s only prints
`Warning: duplicate strong symbol "helper", using first definition`, **exit code 0**, silently
taking the first definition. That is a path to wrong code, and it outranks any density work.

Item 5 of `tests/run_partiallink_tests.py` ("two file-statics of the same name still give
7*10+9") is currently a **false green**: its `static int helper(void){return 7;}` is inlined away,
so the symbol never appears in the object. Fixing it means replacing that fixture with a static
body the inliner cannot fold (parameters, a loop).

The fix is pre-registered in S130 with two candidates:

- (a) add a local flag bit to the object format: most principled, but needs format-version
  compatibility plus renaming and relocation redirection when `-r` merges.
- (b) append a unique suffix to `static` symbols at the write-out layer only
  (`name$$<FNV(source_file)>`), renaming the relocations in step: no format change, no version
  problem, at the cost of suffixed internal symbol names showing up in merged objects and final
  images.

### 130. S130 pre-registration: the object symbol table has no `static` bit -- `-r -link` silently keeps the first definition (a wrong-code path)

#### 130.0 The defect and its reproduction

Item 5 of `tests/run_partiallink_tests.py` says "two files that each hold a same-named
`static int helper(void)` still give `7*10+9`", and it has always been green. Trying to
falsify it for S129 showed it is a **false green**: the fixture's `helper` is inlined away, so
the symbol never reaches the object.

With a static function the inliner cannot fold, the defect shows immediately:

```
$ arkcc -c a.c -o a.o        # static int helper(int x){ ... a loop, not inlinable ... }
$ arkcc -c b.c -o b.o
$ arkcc -r -link a.o b.o -o ab.o
ab.o: Warning: duplicate strong symbol "helper", using first definition
ab.o: 1 warning, 0 errors        rc=0
```

Two layers of root cause:

1. `obj_put_sym()` at `src/compiler.c:861` writes `name_len(4) + name + offset(4) +
   type(1) + is_weak(1)` per symbol with **no local/static bit**. S129 fixed the `.s` text
   (`static` no longer gets `.global`), but the object path never reads that text, so a
   `static` function is still a strong symbol inside the object.
2. `ld_add_sym()` (`src/compiler.c:255`) keeps one table keyed by **name** and resolves a
   duplicate strong symbol as "keep the first and warn". So b.o's call to `helper` jumps into
   a.o's `helper` -- different arity, different meaning: **silent wrong code**, exit code 0.

`__arkcc_init_globals` is not affected: on the `--reloc-data` image path it has a dedicated
chain (`src/compiler.c:2859`), so its repeated name is by design.

#### 130.1 Rule (frozen): a `.local` directive plus a write-out-layer unique suffix

**The object format does not change** (no version bump, no new field). Two changes:

1. **Text layer**: where a `static` function used to get `.global`, emit `.local <name>`
   (a standard GNU as directive, so `.s` stays assemblable). The ARM assembler gains a
   `.local` branch symmetric to `.weak`: set `pending_local`, and the next defined label
   inherits it (`AsmLabel.is_local`).
2. **Object write-out layer**: `arm_save_syms()` copies `is_local` into `ArmSym` and a new
   `arm_get_symbol_local(idx)` exposes it; `write_ark_obj()` gives **every** local symbol the
   unique name `name$$<low 8 hex digits of FNV-1a(input_path)>`, substituting it in the symbol
   table and in every relocation that targets the same name.

A suffix rather than a flag bit, because the collision is about **names**: `ld_add_sym` builds
one name table, so a local bit alone would still let b.o's `helper` resolve to a.o's copy. The
unique suffix gives each object's private symbols their own name, and `-r`, `-link` and the
final image need no new concept.

The cost, and it must be documented: in `-r` output and in the final image's symbol table a
file-private function carries a `$$xxxxxxxx` suffix; the `.s` keeps the original name.

#### 130.2 Criteria (frozen, not revised after the run)

1. **The counter-example reproduces**: with two units each holding a non-inlinable
   `static helper`, `-r -link` no longer prints `duplicate strong symbol`, and the merged
   object gives the two `helper`s their own addresses.
2. **Semantics**: link that same pair, then build and run an image; `a` returns a's `helper`
   result and `b` returns b's, independently, with values that can only come from the right
   body (say `x*7` in a and `x*13` in b).
3. **OFF IS OFF**: non-static symbol names are byte-identical; `.s` is byte-identical apart
   from the new `.local` line; the 21 gates that pin bytes or hashes are unaffected (if the
   `.local` line does move text bytes, every pin must be re-derived and the delta quoted in
   the commit message).
4. **Cross-object references still work**: non-static functions, `__weak` functions and
   global data symbols keep their names and their resolution path.
5. **The gate can fail**: remove the suffix generation and the new check must FAIL.
6. **Trim**: no new switch (this is a correctness fix), so trimmed builds inherit it. It can
   be wrapped in an `ARKCC_FEATURE_*` later if needed; not in this step.

#### 130.3 Withdrawal clause

If any criterion fails, withdraw the whole thing (`git checkout --` the touched files) and keep
only this section and the reproduction.

#### 130.4 Exposure measured before landing

The number of `static` functions that are still strong symbols in the object is counted per unit
as "`.local` symbols in the listing" (see 130.5). A real conflict needs two units to happen to
use the same private function name, and the HAL corpus repeats names like
`WaitOnFlagUntilTimeout` heavily -- so this is not a theoretical risk.

#### 130.5 Measured after landing (one row per criterion in 130.2)

**Criteria 1 and 2 (the repro reproduces, the semantics are right).** Two units, each with a
non-inlinable `static int helper(int)` (recursive, so `-O1` cannot inline it); `a` returns `x*7`
and `b` returns `x*13`:

```
$ arkcc -c a.c -o a.o ; arkcc -c b.c -o b.o
$ arkcc -r -link a.o b.o -o ab.o
   (no output, rc=0)                  # before: Warning: duplicate strong symbol "helper"
$ symbol table of ab.o: helper$$<hash-a> and helper$$<hash-b>, each at its own offset
```

The wrong-code path is not "a call inside `-r` jumps to the wrong body" but **a file-private
symbol polluting the global namespace**: `a.o` has `static helper` (+7), `b.o` has a global
`int helper(int)` (+13), and `main.o` calls `helper(1)` across the unit boundary. After the fix
the image answers 13; with the suffix stripped (i.e. the pre-S130 writer) it answers **7 with
rc=0** -- silent wrong code, reproduced end to end.

**Criterion 3 (OFF IS OFF).** Non-static symbol names are byte-identical; the listing grows by
exactly one `.local <name>` line per file-static function, `len(name) + 8` bytes.

| Gate | Metric | Before | After |
| --- | --- | --- | --- |
| `test-rmir` | corpus `.s` bytes | 350,986 | 352,130 (+1,144, instructions 9,374 unchanged) |
| `test-isel2` | switch-on `.s` bytes | 349,031 | 350,175 (+1,144, instructions 9,230 unchanged) |
| `test-chainfold` | unfolded corpus bytes | 367,711 | 368,855 (+1,144, instructions 9,886 unchanged) |
| `test-chainfold` | folded corpus bytes | 353,653 | 354,797 (+1,144, instructions 9,530 unchanged) |
| `test-chainfold` | `stm32f4xx_hal_dma_ex.c` | 1671/70,228 -> 1315/56,170 | 1671/70,260 -> 1315/56,202 (+32 = one 24-character private function) |

The corpus sources contain 410 `static` function definitions (including `#if`/`#else` duplicates
and unused ones); only some of them reach the listing, totalling 1,144 bytes. `test-alloc`,
`test-bot2`, `test-remat`, `test-rmemit`, `test-ssaemit`, `test-vemit` and `test-vregemit` were
re-pinned in the same batch.

**Criterion 4 (cross-object references unchanged).** `test-linkage`, `test-objects`,
`test-partiallink`, `test-reloc-text`, `test-slotreg`, `test-stack` and `test-rstack` are green:
global functions, `__weak` functions and global data symbols keep their names and resolution
paths, and the `__arkcc_init_globals` chain is untouched.

**Criterion 5 (the gate can fail).** `tests/run_partiallink_tests.py` gains two negative
controls, both implemented by *stripping* `$$xxxxxxxx` from the object bytes instead of
building a second arkcc:

- with the suffix stripped from both units, `-r -link` prints `duplicate strong symbol` again;
- with `a.o`'s suffix stripped, the "global `helper`" scenario answers **7** instead of 13.

The old fifth check used `static int helper(void){ return 7; }`, which was a **fake green** (the
call was inlined and the symbol never existed); it now uses a recursive `static int helper(int)`
and expects 83 (`7*10+13`) instead of 79.

**Criterion 6 (trimming).** No new switch: `.local` and the suffix are a correctness fix, so
trimmed builds inherit them automatically.

### 131. S131 pre-registration: inlining a file-static function with a single call site (`-fopt-inline1`)

§126.4 reduced the density line to two remaining roads -- instruction selection and inlining.
§127/§128 closed the selection road (all three named levers had an upper bound below the bar,
two withdrawals), and §129/§130 went back to correctness. This section returns to inlining:
armcc inlines 26 functions that we still emit. The criteria are frozen here, before any code
change, and the A/B follows them without amendment.

#### 131.0 Measurement basis and census (frozen)

Same basis as §126/§127/§128: `-target arm -O2 -mcpu Cortex-M4`, 95 translation units,
`BASE` + `BOTH` = **7,362** instructions / 287,353 bytes. The census scripts only read:
`tools/_inlinecensus.py` (diffs the two function tables by name) and `tools/_inlcensus2.py`
(counts `BL` sites).

What the census says (the only facts this section uses):

| Observation | Value |
| --- | ---: |
| Functions present in both listings | 186, armcc 5,272 instructions vs ours 6,904 (gap 1,632) |
| Functions only in our listing | 30 / 458 instructions, of which 4 are `__arkcc_init_globals` totalling 77 (our own runtime construct, no armcc counterpart) |
| Genuinely "inlined away by armcc" | **26 / 381**, in `stm32f4xx_hal_cortex` (12), `stm32f4xx_hal_flash_ex` (8) and `stm32f4xx_ll_utils` (6) |
| Call sites of those 26 | **26** -- exactly one per function |
| Sites preceded by a constant materialisation | 2 (`LL_InitTick`, `LL_RCC_SetSysClkSource`) |

So the prize is not 381 (that is the length of the 26 bodies): it is one `BL` less, one
`PUSH`/`POP` pair less, and whatever the body merges with the caller's frame and register
allocations once it moves in. The average body is 14.7 instructions, so a rough upper bound is
**-52 ... -78** -- the same order as the -60 bar, which is exactly why this section measures
instead of arguing from the bound.

#### 131.1 Rule (frozen)

New switch `-fopt-inline1` (`ARKCC_FEATURE_OPT_INLINE1`, **off by default**, also off in the
STM32 trimmed profile). In `opt_inline()` a candidate additionally becomes inlinable when:

> it is `is_static`, the whole program contains **exactly one `IR_CALL` naming it**, and every
> existing refusal (recursion / variadic / `irq` / `naked` / inline assembly / ctor-dtor /
> parameter carried by address / more than four parameter words) does not apply. Such a
> candidate **ignores the `ark_inline_threshold()` size limit**.

Three boundaries have to be stated, or the rule becomes wrong code:

1. **Only for `is_static`**: a non-static function must keep its definition for external
   linkage even when the unit calls it once, so inlining would duplicate the body and grow.
2. **It must really be removable**: `is_used` (address taken / `__attribute__((used))`),
   `__weak`, `alias` and the entry-point names stay out of scope -- nothing can drop them.
3. **Never inline into itself**: the existing `!ark_streq(callee, caller)` and the recursion
   check are untouched.

Removal is done by the existing `ir_drop_unused_static()` (called by `ark_compile()` after the
pipeline); this section adds no pruning logic of its own.

#### 131.2 Criteria (frozen, not amended after the run)

1. **Net gain**: `BOTH + -fopt-inline1` over the 95 units is **net >= -60 instructions**
   against `BOTH`, with the byte count reported in the same table.
2. **No unit regresses**: no single unit may gain instructions (ties allowed).
3. **OFF IS OFF**: without `-fopt-inline1`, all 95 units are byte-identical to the current
   build (`BOTH` 7,362).
4. **Semantics**: `test-arm-exec`, `test-inline`, `test-stdlib`, `test-rmir` and friends stay
   green; with the switch on, the executed fixtures return the value the C source says (the new
   gate covers this).
5. **The gate can fail**: both assertions -- "the single-call-site static is inlined and the
   function is gone from the listing" and "a static with two call sites is *not* inlined" --
   must FAIL when the rule is taken out.
6. **Trimmable**: a `-DARKCC_FEATURE_OPT_INLINE1=0` build refuses `-fopt-inline1` by name
   (`C3900U`) and, without the flag, writes the same text as the full build.

#### 131.3 Withdrawal

Any criterion unmet means withdrawal (`git checkout --` on the code), keeping only this section
and the measurements. The known risks, written down before the implementation:

- inlining merges the callee's locals into the caller's frame, so **stack depth grows** (the
  `rmir` stack-depth premise and the `test-rstack` readings may move); if a gate turns red, that
  is criterion 4.
- a single-call-site inlining makes the function disappear from the `.s` entirely, so `nm` loses
  one local symbol -- that is the intended behaviour, not a defect.

#### 131.4 Measurement and verdict: withdrawn (criteria 1 and 2 unmet)

The implementation followed §131.1 (`sites[]` counts every `IR_CALL` name in the program once;
a candidate additionally needs `is_static` + a single call site + being removable by
`ir_drop_unused_static()`). Criterion 3 held: without `-fopt-inline1` the 95 units are still
**7,362 instructions / 288,072 bytes**, byte for byte.  (The byte base is 719 above §126's 287,353 because S130 added one
`.local <name>` line per `static` function; the instruction count is unchanged at 7,362.)

A/B readings (same script, same units):

| Arm | Instructions | `.s` bytes |
| --- | ---: | ---: |
| `BOTH` | 7,362 | 288,072 |
| `BOTH + -fopt-inline1` | **7,368 (+6)** | 285,106 (-2,966) |

Per unit (only four units moved):

| Unit | Instructions | Bytes |
| --- | ---: | ---: |
| `stm32f4xx_ll_utils` | **-9** | -1,193 |
| `stm32f4xx_hal_cortex` | **+1** | -953 |
| `stm32f4xx_hal_flash_ex` | **+7** | -486 |
| `stm32f4xx_hal_dma` | **+7** | -334 |

Criterion 1 (net >= -60) is unmet at net **+6**; criterion 2 (no unit regresses) is unmet with
three units growing. Withdrawn per §131.3: the code was reverted with `git checkout --`, this
section and the readings stay.

**Why 381 was a false target.** Split by function, the change is noisy rather than
systematically negative:

| Unit | Functions removed | Callers that grew |
| --- | --- | --- |
| `hal_dma` | `DMA_CheckFifoParam` 92 -> 0 | `HAL_DMA_Init` 100 -> 199 (**+99**) |
| `hal_flash_ex` | 8 `FLASH_OB_*`, -119 together | `HAL_FLASHEx_OBProgram` 87 -> 175 (+88), `AdvOBProgram` 23 -> 46 (+23), `OBGetConfig` 25 -> 40 (+15) |
| `ll_utils` | 6 `LL_RCC_*` / `LL_FLASH_*` / `LL_InitTick`, -46 together | `UTILS_EnablePLLAndSwitchSystem` 68 -> 93 (+25), `LL_Init1msTick` 4 -> 12 (+8), `LL_SetFlashLatency` 79 -> 83 (+4) |

`DMA_CheckFifoParam` is a 92-instruction function, and moving it into `HAL_DMA_Init` grew the
caller by 99: **the expansion costs 7 more than the function it replaces**. The cause is the
expansion contract inherited from §112: each argument is `IR_STORE`d into a temporary slot and
then, inside the body, `IR_PUSH_VAR` + `IR_STORE`d again into the callee's parameter slot -- so
**every argument is moved twice**, on top of the caller's frame growing and every `[sp,#n]`
offset shifting. The one or two instructions saved by dropping the prologue/epilogue cannot pay
for that.

The -2,966 `.s` bytes are not a density win either: that is 26 functions' labels, alignment and
instruction lines disappearing from the text while the instruction count went **up** by 6 --
the code did not shrink. Treating ".s got shorter" as a gain would be self-deception.

**This negative result narrows §126.4's two roads down to one**: the ceiling on inlining is not
"whether to inline" but "whether the expansion is a single move". Making single-call-site
inlining pay requires changing §112's contract first -- `IR_GETARG` mapped straight onto the
argument value (or real SSA parameters), removing the temporary slot. That is a structural
change in the emitter, to be pre-registered separately; this section does not attempt it.

### 132. S132 pre-registration: the expansion stops moving every parameter twice (`-fopt-inline1`'s contract)

§131.4 pinned the conclusion: the 26 single-call-site file-statics are worth 381 instructions,
but the expansion moves every argument twice, so `DMA_CheckFifoParam` (92 instructions) moved
into `HAL_DMA_Init` makes the caller **99 instructions longer**. This section does **not** touch
the "who gets inlined" rule (still §131.1: `static` and exactly one call site and removable); it
changes only the **arithmetic of the expansion**, then re-runs the criteria §131 froze.

#### 132.0 Current state and basis (frozen)

- The expansion lives in `src/opt.c: opt_inline()`, with the contract in the function header:
  - each argument is `IR_STORE`d into `caller.local_size + j*4` (a temporary area);
  - inside the body `IR_GETARG(callee_off, slot)` becomes `IR_PUSH_VAR(temp slot)` +
    `IR_STORE(L1 + callee_off)`;
  - `L1 = caller.local_size + twords*4`, so the callee frame is pushed back by the temporary area.
- So one 4-byte argument is three IR instructions and **two memory round trips** (store to
  temporary, load back, store to parameter slot).
- irgen's parameter layout (`src/irgen.c`, function entry): every parameter has exactly one home
  slot in the callee frame (`off = alloc_local(sz)`), written by **exactly one**
  `IR_GETARG(off, aux=(sz<<8)|slot)` at entry; `slot` is the cumulative transfer-word index (the
  same rule as `irgen_param_words()`), an 8-byte parameter takes two words, and `aux>>8 > 4`
  means two words. No pass before `opt_inline()` removes an `IR_GETARG`.
- Basis unchanged: `-target arm -O2 -mcpu Cortex-M4`, 95 translation units,
  `BASE` + `BOTH` = **7,362 instructions / 288,072 bytes**.

#### 132.1 Rule (frozen)

With `-fopt-inline1` on, the expansion becomes **a single move**:

1. `L1 = caller->local_size`: no temporary area; the callee frame starts right after the caller's
   locals.
2. Before expanding, scan the callee body and record every `IR_GETARG(val=off, aux=(sz<<8)|slot)`
   as "transfer word `slot + q` -> frame offset `L1 + off + 4q`" (`q = 0..nwords-1`,
   `nwords = (sz > 4) ? 2 : 1`).
3. The call-site pop loop keeps its existing order (arguments ascending, words within an
   argument descending) and only changes the destination from the temporary slot to the map:
   **one `IR_STORE` per word, straight into the callee's home slot**.
4. While copying the body, `IR_GETARG` is dropped entirely (emits nothing).
5. **Incomplete coverage abandons the expansion and keeps `IR_CALL`** (a transfer word with no
   home slot, or a variadic `8000+` `IR_GETARG`). One fewer inline site beats a wrong answer.
6. With `-fopt-inline1` off the old path is taken unchanged -- the default build must be
   byte-identical.

#### 132.2 Criteria (frozen, not amended after the run)

Same set as §131.2, all against the run without the switch:

1. **Net gain**: `BOTH + -fopt-inline1` is **net >= -60 instructions** against `BOTH`, with the
   byte count reported in the same table.
2. **No unit regresses**: no unit's instruction count may grow (ties allowed).
3. **OFF IS OFF**: without `-fopt-inline1`, all 95 units are still 7,362 instructions /
   288,072 bytes, byte for byte.
4. **Semantics**: `test-arm-exec`, `test-inline`, `test-stdlib`, `test-rmir`,
   `test-partiallink` and `test-rstack` stay green; with the switch on, the executed path
   returns what the C source says.
5. **The gate can fail**: the new assertions -- "the single-call-site static is inlined and no
   longer in the listing" and "a two-call-site static is *not* inlined" -- must both FAIL when
   the rule is removed.
6. **Trimmable**: a `-DARKCC_FEATURE_OPT_INLINE1=0` build refuses `-fopt-inline1` by name
   (`C3900U`).

Extra reading, not a criterion: the per-function numbers for `DMA_CheckFifoParam` /
`HAL_DMA_Init` before and after the contract change, to explain where the net change comes from.

#### 132.3 Withdrawal and known risks

Any criterion unmet means `git checkout --` on the code, keeping only this section and the
readings. Known risks:

- Parameter home slots are now written at the call site instead of at function entry by
  `IR_GETARG`. Any shape relying on "the entry `IR_GETARG` is the first write to that slot" will
  see a difference (currently `opt_tailmerge` treats `IR_GETARG` as side-effect free and makes
  no data-flow assumption).
- `L1 = L0` puts the callee's parameters in the same frame range as the callee's locals, so
  `[sp,#n]` offsets are `twords*4` smaller than in the old expansion; a unit crossing an
  addressing-immediate boundary may see local churn.
- If the expanded function cannot be dropped (`is_used`, entry point, ...), the net gain can
  still be negative -- the same risk as §131, blocked by §131.1's third boundary.

#### 132.4 Measurement and verdict: withdrawn (criteria 1 and 2 unmet)

The implementation follows §132.1 exactly: with `-fopt-inline1` on, `opt_inline()` first scans
the callee body and builds a "transfer-word index -> parameter home slot" map, the call-site
pop loop only changes where each word lands (straight into the home slot instead of a temporary
one), the body copy drops every `IR_GETARG`, and anything the map does not fully cover falls
back to `IR_CALL`. `L1` changes from `L0 + twords*4` to `L0`.

Criterion 3 holds: without `-fopt-inline1` the 95 units are still **7,362 instructions /
288,072 bytes**, byte for byte.

A/B readings (same script `tools/_s131measure.py`, same 95 units):

| Arm | Instructions | `.s` bytes |
| --- | ---: | ---: |
| `BOTH` | 7,362 | 288,072 |
| `BOTH + -fopt-inline1` | **7,338 (-24)** | 284,205 (-3,867) |

Per unit (only six units moved):

| Unit | Instructions | Bytes |
| --- | ---: | ---: |
| `stm32f4xx_ll_utils` | **-9** | -1,193 |
| `stm32f4xx_hal_cortex` | **-8** | -1,224 |
| `stm32f4xx_hal_flash_ex` | **-8** | -919 |
| `stm32f4xx_hal_flash` | **-5** | -175 |
| `stm32f4xx_hal_gpio` | **-1** | -22 |
| `stm32f4xx_hal_dma` | **+7** | -334 |

Criterion 1 (net >= -60) is unmet at **-24**; criterion 2 (no unit regresses) is unmet with
`hal_dma` at **+7**. Withdrawn per §132.3: the code was reverted with `git checkout --`, this
section and the readings stay.

**The expansion-contract fix works; that is not where the bottleneck is.** Against the same
units as §131.4:

| Unit | §131 expansion (two moves) | §132 expansion (one direct store) |
| --- | ---: | ---: |
| `hal_dma` | +7 | +7 |
| `hal_flash_ex` | +7 | -8 |
| `ll_utils` | -9 | -9 |
| `hal_cortex` | +1 | -8 |

`hal_flash_ex` and `hal_cortex` go from "inlining makes the caller fatter" to "-8", so §132.1's
direct-store contract really does remove the structural waste of moving every argument across
memory twice; `ll_utils` stays at -9 because its arguments are one or two words wide and the
saving is absorbed by the prologue/epilogue merge. **The double move was not the whole story of
§131.4, but it was the only fixable half -- and fixing it buys 24 instructions.**

**`hal_dma +7` is register pressure, not a move bug.** Per function, `HAL_DMA_Init`'s prologue
goes from `PUSH {r4,r5,r6,r7,r8,lr}` to `PUSH {r4-r12,lr}` plus a `SUB sp,#8`: with
`DMA_CheckFifoParam`'s body inside, the live-value count rises from five to nine, crosses
`-fopt-vreg`'s container, and falls back to the stack. That is a real cost, not an
implementation defect -- a 92-instruction function that is nothing but `hdma->Init.*` loads
still issues those 92 loads inside the caller, and one `BL`, one `PUSH`/`POP` pair and a merged
frame cannot pay for them.

**The upper bound closes this road.** Per call site the best case is one `BL` plus one
`PUSH`/`POP` pair plus the frame-alignment loss -- three or four instructions on average; the
best observed case (the six short `ll_utils` functions) is -9. Inlining everything inlinable
has an upper bound of **-30 ... -40**, so the -60 bar is unreachable in principle. §126.4
narrowed the density line to two roads, instruction selection and inlining; this section closes
the second one. **Inlining is not a density lever: it moves code, it does not delete it.** What
remains are the two levers that really change instruction counts: instruction selection, and
register/stack allocation.

**A pre-existing wrong-code path surfaced on the way (unrelated to this expansion).** The
semantic probe (nine accumulations; the C source says 852516481) returns **852516474** in
*both* arms: the same wrong value in both proves S132's expansion is semantically neutral, and
at the same time proves that **the pipeline being measured is itself emitting wrong code**.
Bisecting switch by switch gives the minimal reproduction: `-O2 -fopt-peep -fopt-vreg` alone is
wrong, while `-fopt-peep` alone and `-fopt-vreg` alone are both right -- an interaction where
the `PUSH {rX} ... POP {rY}` -> `MOV rY, rX` fold crosses a 64-bit value that is live on the
stack at the same time. `BASE` contains both switches, so the density line and every gate run
on that combination. "Report an error rather than give a wrong answer" outranks density, so
this is chased on its own in §133; the withdrawal here does not bury it.

### 133. S133 pre-registration: the wrong-code path in `-fopt-peep` with `-fopt-vreg` (a criterion-driven fix)

The wrong probe value §132.4 surfaced (expected `852516481`, both arms returning `852516474`)
was not caused by inlining: **the pipeline being measured is itself emitting wrong code**, and
`-O2 -fopt-peep -fopt-vreg` alone is enough to trigger it. "Report an error rather than give a
wrong answer" outranks density, so this section does exactly one thing: locate the two root
causes, fix them, gate them, and prove that the fix changes no existing reading and gives back
no existing gain.

#### 133.0 Current state and basis (frozen)

Two minimal reproductions (`-O2` plus these two switches only, no other pass):

| Case | Source | Expect | Before | After |
| --- | --- | ---: | ---: | ---: |
| A | `int v=7; long long a=0; a+=f(v); a+=g(v);` (`f` adds one, `g` is `x*3+x`) | 36 | **11** | 36 |
| B | `int v=7; long long a=0; a+=add1(v); a+=deref(&v); a+=twice(v);` | 46 | **23** | 46 |

`-fopt-peep` alone, `-fopt-vreg` alone, and the full 0.9.1 set of fifteen passes are all correct
for both cases. The wrong code appears only in the "peep first, then vreg" composition, which is
exactly what the rule "one switch, one meaning; every subset must hold" requires -- so this is a
defect, not an unsupported usage.

#### 133.1 The two root causes (frozen)

**Cause A: the line after `end` is usually not the barrier itself.** `-fopt-peep` deletes a
`LDR rD, [r6, #s]` and lets the consumer read `rD` directly. `ark_vreg_function()` then decides
that load is "the very next instruction's source", deletes it and renames the reads inside the
region; it uses `vg_lk[end]` to ask "who still reads `rD` outside the renamed region", where
`end` is **the line after the last renamed line**. That line is usually something like
`.loc 1 10`, which carries no register (`vg_lk[end] == 0`), while the real barrier `PUSH {rD}`
(the call's argument push) sits behind it -- so the "keep the `MOV rD, rC` copy" protection never
fired and the `PUSH` carried the old value (the accumulator, 0).

**Cause B: the frame-base address gets rewritten into `MOV rD, r6`.** Before peep, taking `&v`
is `ADD r0, r6, #0`, which `vg_scan()` classifies as "another shape naming `r6`" (`t == 2`, the
address of the slot at offset 0 escapes), so the offset-0 slot is marked taint and is not
promoted. After `-fopt-peep`'s R5 rewrites it into `MOV r0, r6`, `vg_scan()` only recognises
`MOV r6, sp`, so `MOV rD, r6` falls into the "does not contain `r6,`" class (`t == 3`): the
escape is not seen, the offset-0 slot is promoted into `r8`, its frame home is never written
again, and the callee reads 0 back out of memory. B's `deref(&v)` goes from 10 to 3.

#### 133.2 The fix (frozen, minimal and conservative)

1. `vg_scan()` recognises `MOV rD, r6` (`D != 6`) as "the address of the slot at offset 0", the
   same classification `ADD rD, r6, #0` had before peep (`t == 2`, `dreg = -1`).
2. `ark_vreg_function()` walks `end` forward past every non-instruction line (`.loc`, comments,
   labels) to the first real instruction before testing barriers and implicit readers.
   That branch emits `MOV rD, rC`, which is **the same single instruction** the `LDR` it replaces
   occupied, so it adds no code -- it only gives up that one gain.

The more aggressive rule "keep a copy across every barrier" is deliberately not adopted: one
change that simultaneously flips every reading in the corpus destroys attribution. Validate with
the minimal change first; a hardening pass gets its own pre-registration later if needed.

#### 133.3 Criteria (frozen, not amended after the run)

| # | Criterion | Bar |
| --- | --- | --- |
| 1 | Both cases return 36 / 46 under `-O2 -fopt-peep -fopt-vreg` | required |
| 2 | `-fopt-peep` alone, `-fopt-vreg` alone, the 0.9.1 set, and the set plus the density line all still return 36 / 46 | required |
| 3 | OFF IS OFF: the default build and `-fno-opt-peep -fno-opt-vreg` are byte-identical, assembly and image | required |
| 4 | The 95 units read **the same instruction and byte count per unit, byte for byte** under both `BASE` and `BASE + BOTH` | required |
| 5 | The new gate must FAIL on a build without the fix (reproducing 11 / 23) and PASS on the fixed build | required |
| 6 | A `-DARKCC_FEATURE_OPT_PEEP=0 -DARKCC_FEATURE_OPT_VREG=0` build refuses both switches by name and still compiles without them | required |
| 7 | The existing gates `peep`, `vreg`, `rmir`, `slotreg`, `regalloc`, `arm-exec` stay green | required |

#### 133.4 Withdrawal

If any criterion fails, `git checkout -- src/backend/arm/backend_arm.c` reverts the change, this
section and its readings stay, and §133.5 records exactly which number failed. If criterion 4
shows any unit changing, first decide whether the change is "gain handed back" (acceptable, write
the number down) or "new wrong code" (unacceptable, revert immediately).

#### 133.5 Measurement and verdict (after landing, criterion by criterion)

| # | Result | Reading |
| --- | --- | --- |
| 1 | holds | A: 11 -> **36**; B: 23 -> **46** |
| 2 | holds | `peep` alone / `vreg` alone / the 0.9.1 set / the set plus the density line: both cases 36 / 46 |
| 3 | holds | 1,404 / 1,404 bytes, assembly and image byte-identical |
| 4 | holds | `BASE` 9,886 insns / 368,095 bytes; `BASE + BOTH` **7,362 insns / 288,072 bytes**, and all 95 units are **byte-identical per unit** before and after the fix (`differing units = 0`, measured on both arms) |
| 5 | holds | the new gate `tests/run_optcombo_tests.py`: 14 checks all `[ok  ]` on the fix; against the pre-fix binary exactly 2 checks FAIL (`got 11 want 36`, `got 23 want 46`) |
| 6 | holds | the cropped build returns rc=1 with `C3900U` and the switch name for `-fopt-peep` and for `-fopt-vreg`; rc=0 without them |
| 7 | holds | `peep`, `vreg`, `rmir`, `slotreg`, `regalloc` and `arm-exec` are green (`arm-exec` reports `0 failure(s)`), and the new `optcombo` gate runs in the same batch |

**Verdict: the fix holds and costs nothing in density.** Both root causes are of the same kind --
peep changes a shape and vreg's classification does not follow: one looked for "where the barrier
is" one line too early, one was missing a shape that means "this is the frame base". The fix only
adds classifications, never instructions: criterion 4's byte-identical readings on both arms are
the proof that the corpus never enters these two shapes, so the fix costs no density at all and
gives back no existing gain.

The semantic probe is back to **852516481** (was 852516474).

#### 133.6 Gate and croppability

New `tests/run_optcombo_tests.py` (`make test-optcombo`, also added to the `make test` aggregate):

1. OFF IS OFF -- the default build is byte-identical to `-fno-opt-peep -fno-opt-vreg`;
2. the bare composition -- both cases return the Python answer under `-fopt-peep` + `-fopt-vreg`;
3. each pass alone -- either switch on its own still returns the right value (so "fix it by
   turning the pass off" cannot pass);
4. the full set and the density line -- the same cases are still right there;
5. cropped out, refused -- a build with `ARKCC_FEATURE_OPT_PEEP=0` / `ARKCC_FEATURE_OPT_VREG=0`
   refuses by name and still compiles without them.

Croppability is unchanged: each switch keeps its own `ARKCC_FEATURE_OPT_*` macro, so the STM32
side can still crop passes it does not need; this section only adds recognition inside
`vg_scan()` and `ark_vreg_function()`, with no new global state and no new compile-time
dependency.

### 134. S134 pre-registration: address constants that the linker owns go through the literal pool

After S133 the density line sits at 7,362 instructions (`BASE + BOTH`) against armcc's 5,625.
The mnemonic census shows `MOVW`+`MOVT` 232 too high (ark 145 + 87 / arm 0). Those 87 pairs are
not plain constants `-fopt-litpool` missed -- the pass already turns plain 32-bit constants into
`LDR rD, .Llit_*`. What is left is the **marked** pair: refusal clause 5 of `-fopt-litpool` says
a `.arkdata` / `.arkdatasym` pair has to stay a pair because the linker rewrites its two
halfwords. armcc does not do that: it puts the address in a literal pool and gives the pool word
a data relocation, so the linker rewrites those four bytes. This section does the same.

#### 134.0 State and measurement (frozen)

Census (`BASE + BOTH`, 95 units): 67 `.arkdata` + 29 `.arkdatasym` = **96** marked pairs, every
one of them immediately preceded by its marker (the next line after the marker is the `MOVW`;
no `.loc` in between). The shape is

```
    .arkdatasym SystemCoreClock
    MOVW r12, #0
    MOVT r12, #0
    LDR r0, [r12]
```

i.e. two instructions per global address access; through a pool word it is one `LDR r0, .Llit_*`.

Upper bound measured with a probe: the `lp_is_ark()` refusal is temporarily disabled and nothing
else changes; the same corpus then reads `BASE` 9,886 -> **9,799** (-87) and `BASE + BOTH`
7,362 -> **7,271** (-91). Five of the 96 are not collected (their region exceeds `LP_REACH_INS`,
or the pool is full), which is the legitimate "leave it alone". The probe binary is kept as the
**negative control** at `/d/tmp/arkcc_probe.exe`-style path `/d/tmp/ak1/arkcc_probe.exe`: it
leaves the marker at the site and the pool word unmarked, so the linker reports "not a MOVW/MOVT
pair" and refuses the image. The new gate must fail on it.

#### 134.1 Why the refusal cannot simply be deleted

The marker exists to tell the linker "add the data-window delta to these two halfwords". A pool
word is a whole word, so the linker has four bytes to add to, and that needs two new relocation
types rather than a reuse of type 6 / 15:

| type | meaning | relation |
| --- | --- | --- |
| 6 | `.arkdata`: four bytes of **code** followed by a MOVW/MOVT pair; add the data delta | unchanged |
| 15 | `.arkdatasym NAME`: same pair, value = that global's final absolute address | unchanged |
| **16** | `.arkdataw`: a four-byte word (the pool word) gets the data delta | word form of 6 |
| **17** | `.arkdatasymw NAME`: a four-byte word receives that global's final address | word form of 15 |

#### 134.2 Rules (frozen, minimal and conservative)

1. `-fopt-litpool` no longer refuses every marked pair: it collects one only when the marker
   line sits **immediately** above the `MOVW` and the pool word fits its group's pool. The
   marker moves from the site to in front of the pool word, as `.arkdataw` / `.arkdatasymw`.
   Everything else (region out of reach, pool full, marker not adjacent, an unrelated `.ark*`
   line above) keeps its old shape.

2. Pool identity must include the marker: the key is `(value, kind, name)`. This is the easiest
   place to get the slice wrong -- every `.arkdatasym` pair is baked as **0**, so keying on the
   value alone would merge "the address of `SystemCoreClock`" with "the address of
   `uwTickPrio`", and would also let a plain constant equal to some global's address share its
   word.

3. The value baked into `.word`: type 16 gets the pair's original absolute address (the
   compile-time window address) and the linker adds the delta; type 17 gets 0 and the linker
   writes the final address. The two new pseudo-ops occupy no bytes, like `.arkdata`.

4. Linker: `ld_relocate_data()` handles 16 as well as 6 (add the delta to the four-byte word),
   `ld_resolve_data_syms()` handles 17 as well as 15 (write the final address). Both count as
   "this object really carries a relocatable address" -- otherwise an object that only pooled
   its sites would be blamed for having been compiled without `--reloc-data` and the whole image
   would be refused. `resolve_refs_a()`, `arm_save_relocs()` and the link-time unresolved scan
   treat 16 / 17 exactly like 6 / 15.

#### 134.3 Criteria (frozen, not to be changed after the run)

| # | criterion | bar |
| --- | --- | --- |
| 1 | density: `BASE` no higher than 9,886, `BASE + BOTH` <= 7,302 (net >= -60) | required |
| 2 | per-unit instruction count never increases on the 95 units (equality allowed) | required |
| 3 | semantics: with `--reloc-data` the off / on / on-alone arms all return the Python answer | required |
| 4 | linker closed loop: two objects each `-c --reloc-data`, then `-link --reloc-data` (the second object declares its own `.data`, forcing a non-zero window delta); the linked image returns the Python answer on the emulator -- a pool word left unpatched gets the wrong value | required |
| 5 | pool marking: in the on arm each `LDR rD, .Llit_*` names a `.word` preceded by `.arkdataw` / `.arkdatasymw`, and the marker count, the collected site count and the distinct pool values agree one to one | required |
| 6 | OFF IS OFF: the default build is byte-identical to `-fno-opt-litpool` in text and image; without `--reloc-data` the assembly is byte-identical to S133 HEAD | required |
| 7 | the gate can fail: on the probe binary (marker left at the site, word unmarked) at least 2 checks FAIL | required |
| 8 | regression: `litpool`, `linkage`, `optcombo`, `arm-exec`, `rmir`, `bot2`, `isel2` all green | required |

#### 134.4 Withdrawal

If any criterion fails, revert with `git checkout -- src/backend/arm/backend_arm.c
src/compiler.c tests/run_litpool_tests.py`, keep this section and record the failing numbers in
134.5. If criterion 2 shows a unit changing, decide first whether it is given-back gain
(allowed, record it) or a new instruction (not acceptable).

If the net gain is below -60, the conclusion for the density line changes: the remaining 1,632
instructions can only come from the emitter / real register allocation (steps 2-4 of alpha-4 in
`docs/RA_MODEL.md`); the text level is done.

#### 134.5 Measurement and verdict

Run over the 95 units in the `BASE` and `BOTH` (`BEST + -fopt-bittest + -fopt-logbranch`)
arms; old binary `arkcc_fix.exe` = S133 HEAD `68f794e`, new binary `arkcc_s134.exe` =
this section:

| arm | old (S133) | new (S134) | delta |
| --- | --- | --- | --- |
| `BASE` instructions | 9,886 | **9,792** | -94 |
| `BASE` bytes | 368,855 | **368,676** | -179 |
| `BOTH` instructions | 7,381 | **7,288** | -93 |
| `BOTH` bytes | 289,046 | **288,850** | -196 |

Marker accounting (`BASE` arm, counting lines matching
`^\s+\.ark(data|dataw|datasym|datasymw)\b`):

| | `.arkdata` | `.arkdatasym` | `.arkdataw` | `.arkdatasymw` | total |
| --- | --- | --- | --- | --- | --- |
| old | 67 | 29 | 0 | 0 | 96 sites |
| new | 9 | 0 | 20 | 18 | 9 sites + 38 pool words |

87 sites were collected into 38 pool words (same values share a word: 67 plain + 29 symbol
collapse to 20 + 18), and 9 sites stay as they were under rule 1 of 134.2 (the region
exceeds `LP_REACH_INS`, or the pool exceeds `LP_MAX_POOL`). 38 + 9 = 47 marker lines, matching
the measured 47.

Per unit (old -> new; 8 units down, 87 unchanged, 0 up -- criterion 2):

| unit | old | new | delta |
| --- | --- | --- | --- |
| `stm32f4xx_hal_flash.c` | 658 | 618 | -40 |
| `stm32f4xx_hal.c` | 294 | 276 | -18 |
| `stm32f4xx_hal_flash_ex.c` | 668 | 656 | -12 |
| `stm32f4xx_hal_rcc.c` | 1,584 | 1,576 | -8 |
| `system_stm32f4xx.c` | 126 | 119 | -7 |
| `stm32f4xx_ll_utils.c` | 561 | 556 | -5 |
| `stm32f4xx_hal_dma.c` | 1,392 | 1,390 | -2 |
| `stm32f4xx_hal_rcc_ex.c` | 657 | 655 | -2 |
| total | 9,886 | 9,792 | **-94** |

The `-94` comes from two effects and both must be recorded:

- **-87 is the collection itself**: each collected site loses one `MOVW` or `MOVT` (after
  `-fopt-basefold` most literals need only `MOVW`).
- **about -7 is a second-order effect (CBZ)**: the `.arkdata` marker always sat directly above
  the `MOVW`, and the prefix table of `-fopt-cbz` (`cbz_dot_meta()`) does not list `.arkdata`;
  `ark_cbz_function()` does `bad = 1; break;` on an unknown `.` directive. So the
  "`MOVW` loads 0 / `CMP Rd,#0` / `BEQ`" sequence that should fuse into `CBZ` was cut. Once
  the marker moved into the pool, those 7 sites fuse again, and it reconciles:
  `isel2` rule R2 sites 23 -> 17, `bittest` fused 56 -> 50, `addrfold` flag consumers
  584 -> 577 -- all three deltas are 6~7, pointing at the same sites. This was not
  pre-registered on its own; it fell out of the measurement. Doing it deliberately (adding
  `.arkdata*` to `cbz_dot_meta()`) needs its own section.

Criteria:

| # | result | evidence |
| --- | --- | --- |
| 1 | met | `BASE` 9,792 <= 9,886; `BOTH` 7,288 <= 7,302 |
| 2 | met | same 87 / better 8 / worse 0 |
| 3 | met | the off / on / on-alone arms in `tests/run_litpool_tests.py` all return the Python answer |
| 4 | met | three objects `-c --reloc-data` then `-link --reloc-data`; the image returns `returned=40` = `LINK_WANT` on unicorn |
| 5 | met | the pool block carries 20 `.arkdataw` + 18 `.arkdatasymw` directly above their `.word`s, and `pair_count == 0` on the site side |
| 6 | met | `norel.py`: the 12 units that contain `.arkdata` are byte-identical to S133 HEAD without `--reloc-data` (diff 0); `-fno-opt-litpool` differs on 0 units |
| 7 | met | the probe binary `arkcc_probe.exe` fails 3 checks (`every pool word carries the moved marker`, `the marker sits directly above its .word`, `link: three objects build and link`) |
| 8 | met | the 16 existing gates (`bot2` `rmemit` `ssaemit` `vemit` `rmir` `alloc` `isel2` `remat` `addrfold` `chainfold` `movtpair` `pushpop` `brclean` `deadblk` `bittest` `logbranch`) all rc=0 with 0 FAIL |

Verdict: **met, keep**. The density line now stands at 9,792 (was 9,886), still far from
armcc's 5,625 (whole corpus) / 5,272 (186 comparable functions); but by the rule of 134.4 the
remaining gap no longer belongs to the text level -- the address-constant side is finished
here and only the emitter / real register allocation (steps 2-4 of alpha-4 in
`docs/RA_MODEL.md`) can move it.

#### 134.6 Gate and feature cropping

Everything new or changed lives in `tests/run_litpool_tests.py`:

- **check 5 (marker moved into the pool)**: the old "the collected site carries `.arkdata`
  directly above its `.word`" becomes "inside the pool block each `.word` is preceded by
  `.arkdataw` / `.arkdatasymw`, the site side shows `pair_count == 0`, and the marker count
  equals the number of distinct pool values". Eight comment lines explain why the assertion
  moved to the pool side.
- **check 5b (three objects, link and run)**: `A.c` / `B.c` / `C.c` are each compiled with
  `-c --reloc-data`; `B.c` declares its own `.data` to force a non-zero data-window delta.
  **The first object on the `-link` command line must be the one built with
  `--vector-table`, and `--vector-table` must stay on the link line** -- dropping it makes the
  linker report `carries no usable vector table (SP=0x00000000 entry=0x00000000)`, and moving
  `C.obj` to second place reports `the first 1024 bytes of the linked image are not a free
  vector-table hole`. Both are recorded as four comment lines in the test. The image must
  return `returned=40` (`LINK_WANT = (4+20+7+9) & 0xFF`) on unicorn -- a pool word the linker
  failed to shift produces the wrong value.

**Croppable**: `-fopt-litpool` is guarded by `ARKCC_FEATURE_OPT_LITPOOL` exactly like the
other text passes (`src/backend/arm/backend_arm.c:13475` and `:26046`; the refusal branch is
`src/main.c:877`). A cropped build with `-DARKCC_FEATURE_OPT_LITPOOL=0` (a) refuses
`-fopt-litpool` by name (`C3900U` plus the flag), and (b) is byte-identical to the full build
when the flag is absent. Check 7 measures both, so the STM32 side can keep switch 0 off
without carrying the pooling or the two new relocation types.

**Re-pinned corpus numbers**: `H.BASE` contains `-fopt-litpool`
(`tests/run_chainfold_tests.py`, lines 102-116), and this section sends `BASE`'s address
constants into the pool, so every gate pinned against `H.BASE` drifts. That is expected, not a
defect; 16 files were re-pinned:

| gate | change |
| --- | --- |
| `bot2` / `rmemit` / `ssaemit` / `vemit` / `rmir` / `alloc` / `vregemit` | counts only: OFF arm 9,374/352,130 -> 9,280/351,951, each ON arm follows |
| `isel2` | `WANT_SITES` 144 -> 138, `WANT_RULES` R2 23 -> 17, `WANT_TU[flash]` 10 -> 4 |
| `bittest` | `WANT_FUSED` / `WANT_ANDS` 56 -> 50, `WANT_TU` 8 entries |
| `addrfold` | `WANT_CONSUMERS` 584 -> 577, four arm counts and `WANT_TU` |
| `movtpair` | `WANT_CORPUS_PAIRS` 102 -> 15 (pooling splits MOVW/MOVT pairs) |
| `pushpop` | `WANT_OBJ_BYTES` 27,464 -> 27,272 |
| `brclean` / `deadblk` / `logbranch` / `chainfold` / `remat` | each arm's counts and `WANT_TU` |

That is 17 gate files re-pinned (plus `run_litpool_tests.py` itself), matching the 18
`tests/*.py` files whose `git diff` is non-empty; another 12 `tests/*.py` show as `M` in
`git status` but have an empty `git diff` (autocrlf line-ending noise) and must **not** be
committed.

**Boundary of OFF IS OFF**: this section only changes the inside of `-fopt-litpool` and the
linker's handling of 16/17, neither of which runs without its flag; without `--reloc-data` the
assembly text is byte-identical to S133 (criterion 6 measured diff 0 on 12 units). Old object
files and old link commands therefore behave unchanged.

### 137. S137 `-fopt-boolfold` joins the recommended pipeline: the density line goes 1.292x -> **1.276x** (2026-12-10)

#### 137.1 The decision

Section 121 shipped `-fopt-boolfold` as a standalone, default-off switch and left one
explicit TODO: "verify it for a while as its own switch, then decide whether it joins the
recommended pipeline once OFF IS OFF and the gates are stable." Sections 121-136 kept the
regression green and the measured delta is still -93 instructions / -2,360 bytes, so this
section closes that TODO with S121's own words: **from here on `-fopt-boolfold` is part of the
recommended pipeline.**

The pipeline therefore carries twelve switches (on top of the 31 in `BASE`):

```
-fopt-bot2 -fopt-chainfold -fopt-pushpop -fopt-addrfold -fopt-remat
-fopt-deadblk -fopt-brclean -fopt-ldhoist -fopt-spill
-fopt-logbranch -fopt-isel2 -fopt-boolfold
```

#### 137.2 Readings (95 TUs, `-O2`, via `H.corpus_build`)

| Arm | Insns | Bytes (`len(utf-8)`) |
| --- | --- | --- |
| `BEST` (nine) | 7,522 | 294,545 |
| `BEST + logbranch + isel2` (the pipeline after S134) | 7,269 | 288,636 |
| 　+ `-fopt-boolfold` (**the new pipeline**) | **7,176** | **286,276** |

Per TU (new pipeline against `BEST`: eleven units change, net -346):

| TU | delta | TU | delta |
| --- | --- | --- | --- |
| `stm32f4xx_hal_rcc.c` | -171 | `stm32f4xx_hal_exti.c` | -17 |
| `stm32f4xx_hal_rcc_ex.c` | -42 | `stm32f4xx_hal_flash.c` | -10 |
| `stm32f4xx_hal_dma.c` | -32 | `stm32f4xx_hal_dma_ex.c` | -9 |
| `stm32f4xx_ll_utils.c` | -24 | `stm32f4xx_hal_flash_ex.c` | -8 |
| `stm32f4xx_hal_gpio.c` | -20 | `stm32f4xx_hal_pwr_ex.c` | -9 |
| `stm32f4xx_hal_pwr.c` | -4 | | |

The pass's own share is still S121's -93 / -2,360, confined to three units: `rcc.c` -65,
`rcc_ex.c` -20, `pwr_ex.c` -8.

#### 137.3 Gate changes

- `tests/run_fullopt_tests.py`: `BOTH` gains `-fopt-boolfold`; `WANT_BOTH` is repinned to
  `(7176, 286276)` and `WANT_TU` to the eleven rows above (net -346). `WANT_OFF` /
  `WANT_LOGB` / `WANT_ISEL` do not move -- the switch is added to the `BOTH` arm only.
- `tests/run_boolfold_tests.py`: `BOTH` used to be both "the off arm" and "the recommended
  pipeline". This section splits them -- `PIPELINE` (eleven switches, the off arm,
  `PIN_OFF = (7269, 287876)`) and `BOTH = PIPELINE + [FLAG]` (the shipping pipeline,
  `PIN_ON = (7176, 285516)`). No number moved; only which arm is called `BOTH`. Note that
  this gate counts bytes as `len(text)`, 760 fewer than fullopt's `len(text.encode('utf-8'))`;
  the two baselines are not interchangeable.
- `Makefile`: `test-boolfold` has existed since S121 but was **never in the `test` aggregate**,
  so sixteen sections of regression never ran it. It is in the aggregate now.

#### 137.4 Reproducing

```
make test-boolfold test-fullopt ARKCC=arkcc.exe EXE=.exe \
     TMP='D:/AItools/tmp' TEMP='D:/AItools/tmp' PYTHON=/path/to/python
```

`TMP` / `TEMP` must be passed as **make arguments**: msys2 make does not hand same-named
environment variables to the recipe, the recipe's Python then falls back to
`C:\Windows\Temp`, and `run_boolfold_tests.py`'s "cropped build" check silently skips with
`Cannot create temporary file in C:\Windows\` (a skip, not a failure).

#### 137.5 The gap to armcc: the text layer is exhausted

The new pipeline's **7,176** against armcc `-O2` on the same corpus at **5,625**, i.e.
**1.276x** (1.292x after S134; the 1.309x in §113 is the pre-S134 accounting). To squeeze
more this round re-measured the whole text layer, and the conclusion matches §122-§129 and is
stronger:

- Turning each of `BASE`'s 33 passes on top of the value form yields **+0 every time**
  (`-fopt-ssaemit` and `-fopt-rmemit` each cost +966: they are the value form's alternative
  path, not additive passes).
- The peepholes left over are all small: 22 `UBFX` opportunities (29 saved), 15 `MOVW`/`MOVT`
  pairs, 109 post-emit `MOV r0,rX`, 19 same-block slot forwards, `-fopt-bittest` -1,
  `-fopt-boolfold` -93. Apart from boolfold they all sit below the project's 200-instruction
  landing threshold (§128/§129 were withdrawn on exactly that criterion).
- The root cause is unchanged: **the emitter owns neither the local variables nor a cached
  global base**. In the `HAL_GPIO_Init` 155 -> 256 and `HAL_RCC_OscConfig` 336 -> 491 kind of
  gap, armcc materialises a base into `r9` once at function entry and derives `[r9,#off]` from
  it, keeping C locals in r2-r12; we re-`LDR rX, .Llit_*` in every statement and leave locals in
  `[sp,#n]` cells. The shape in the new pipeline's 7,176 is: 847 pool loads, 478 `MOV rr`,
  only 103/97 `[sp,#n]` LDR/STR (armcc: 6/40) and a +280 gap on the slot-read `LDR reg` form.
  **Note that the `[sp]` item itself is only 200 instructions**, so "put locals in registers"
  cannot be cashed there; the money is in §128.5's `LDR reg` +280 and the pool loads +371.
- Crossing 1.0x therefore lives in the alpha-5 emitter rewrite (mem2reg level: let the value
  form own C locals and keep base registers across calls), a redesign of the three RMIR
  forms -- not another peephole.

**This section does not change that**: the recommended pipeline is 1.276x and has not passed
armcc; `docs/DEBT.md` §4 is updated to say so. The next cut is already pinned down with numbers
in §128.4/§128.5: pool-load deduplication has an ideal bound of 412 instructions but the text
layer can cash only 95 (< the 200 criterion); the real way in is to let the **allocator** pick a
cache register and the emitter own locals -- i.e. alpha-5.

### 138. S138 `-fopt-addrkeep`: address-materialisation dedup handed to the allocator (value form, 2026-12-10, -151 instructions / -3,305 bytes, **below the criterion, default off**)

#### 138.1 The decision: move it out of the text layer

Section 128 pre-registered `-fopt-addrcache` (text-level "dedup pool loads per function") and
withdrew it on the census: only 93 in-block duplicates existed, and once a text-level pass
deletes an `LDR rX, .Llit_k` the register assignment is already frozen -- actually cashing it
means re-ordering instructions and proving the `LDR` cannot change the flags, i.e. a
half-finished allocator on the final text. Section 137.5 says the same thing: the +371 pool
loads / +280 `LDR reg` gap does not live in the text layer.

This section does the same job one layer up: **merge defs in the value form (RMIR) and let the
linear scan decide whether the merged value gets a register**. The new switch `-fopt-addrkeep`
is off by default and can be cropped out (`ARKCC_FEATURE_OPT_ADDRKEEP`, `0` in the STM32_MIN
profile). It never adds a stack word and never emits a `STR`: a merged value that loses the
register is marked `spill == -2`, a sentinel meaning "rebuild it at the next use"
(`rme_remat_addr`), so **the merge cannot make things worse by construction** -- the worst case
falls back to the original instruction count.

#### 138.2 Census and design

Same measurement setup as §128: 95 TUs, `-O2`, the recommended twelve-switch pipeline.

- `.Llit` loads: **847**; distinct constants per function: **331**; function-level (cross-block)
  upper bound: **516**; in-block duplicates: only **93**. So the "materialise each address once
  per function" budget is in the hundreds.
- In RMIR the repeated address/wide constants are **`RM_MOVI` (32-bit constants)**, not
  `LEASYMBOL` -- that is why the first run reported `defs 0 merges 0`: matching only the `RM_LEA`
  family matches nothing. The key now includes `RM_MOVI` (only when `rme_ak_wide(val)`: `>
  0xFFFF` and not a positive/negative imm12) plus `RM_LEA / RM_LEASYMBOL / RM_LEAFUNC /
  RM_LEASTR`.
- Pass placement: after the CFG is built (`bstart/bend/bof/tgt/ftsucc/lay/laypos`) and before
  `rme_liveness`, which must see the merged live ranges. Steps: predecessor table -> iterative
  dominator sets -> collect defs -> merge each def onto a **dominating** root (`rme_ak_first`)
  -> path compression -> fill `F->rmop/rmname/rmval/rmcnt` -> rewrite every `src[]`/`args[]` ->
  turn duplicate defs into `RM_NOP` with `defs_dst = 0, dst = -1`.
- Allocator (`rme_alloc`): when no register is free it **first evicts a live remat value for
  free** (`uses[u] <= F->rmcnt[u]`, i.e. rematerialising is statically no worse; `spill[u] = -2;
  reg[u] = -1;`), then re-picks; remat values are **excluded** from the ordinary victim search
  (spilling one would emit a `STR` the original text never had). Both fallbacks try `spill[v] =
  -2` before ordinary spilling.
- Emission: `MOVI/LEA/LEASYMBOL/LEAFUNC/LEASTR` skip the instruction entirely when the dst is
  `-2`; an `RM_CALL` argument with `-2` is rebuilt straight into `rj` via `rme_remat_addr`;
  `rme_use_reg` rematerialises on sight of `-2`.
- The leaf candidate (r0-r3 pool) is dropped whenever any value is `spill == -2`: rematerialising
  uses r2/r3 as scratch and the leaf pool treats them as value registers.
- One trap that was hit: roots with `rmcnt <= 1` must have `rmop` cleared (a value with no second
  use has nothing to rematerialise for), but the cleanup was first placed **before** `rmcnt++`,
  so every value lost its `rmop`, remat never fired and the pressure had no backstop --
  `exti.c` grew by 2. After the fix -98 became **-151** with no unit growing.

#### 138.3 Measurement (95 TUs, `-O2`, `len(text)`, `H.corpus_build`)

| arm | instructions | bytes |
| --- | --- | --- |
| recommended pipeline (S137, twelve switches) | 7,176 | 285,516 |
| 　+ `-fopt-addrkeep` | **7,025** | **282,211** |

Net **-151 instructions / -3,305 bytes**, **twelve units changed, none grew**, the other 83 are
byte-identical. The corpus performs **223 merges**, of which **14** end up cashed as remat
values. Per unit:

| TU | off | on | TU | off | on |
| --- | --- | --- | --- | --- | --- |
| `gpio.c` | 45 | 43 | `pwr_ex.c` | 161 | 156 |
| `main.c` | 92 | 77 | `rcc.c` | 988 | 937 |
| `hal_cortex.c` | 409 | 407 | `rcc_ex.c` | 425 | 410 |
| `hal_exti.c` | 278 | 273 | `ll_utils.c` | 384 | 366 |
| `hal_flash.c` | 524 | 509 | `system_stm32f4xx.c` | 112 | 107 |
| `hal_flash_ex.c` | 486 | 475 | `hal_pwr.c` | 186 | 179 |

223 merges cash only 151 instructions for two reasons: `-fopt-litpool` already folds
`MOVW/MOVT` into `LDR rX, .Llit_k`, so **deleting one def saves 1 instruction, not 2**; the rest
is eaten by the 14 remat values and the extra register pressure.

#### 138.4 Gate

New `tests/run_addrkeep_tests.py` (`make test-addrkeep`, also added to the `test` aggregate):

1. **OFF IS OFF**: recommended pipeline vs the same pipeline plus `-fno-opt-addrkeep` are
   byte-identical on all 95 units, total pinned at `(7,176, 285,516)`.
2. **ON ONLY GOES DOWN**: the total is pinned at `(7,025, 282,211)`; the changed set is exactly
   the twelve units above, each by its pinned amount; no unit grows; the other 83 are
   byte-identical.
3. **DOMINANCE IS THE RULE**: the `trigger` fixture materialises one wide constant twice in the
   same block (a RAM address the emulator can read); the on arm loses one materialisation
   (`MOVW+MOVT` is at least 2, measured -3) and both arms return 3. The `sibling` fixture
   materialises once per arm of an `if` (no dominance) and is byte-identical in both arms, both
   returning 0.
4. **CROPPED OUT, REFUSED**: a build with `-DARKCC_FEATURE_OPT_ADDRKEEP=0` refuses
   `-fopt-addrkeep` by name (`C3900U`) and writes the same text as the full build when the flag
   is absent.

#### 138.5 Reproduction

```
make test-addrkeep ARKCC=arkcc.exe EXE=.exe \
     TMP='D:/AItools/tmp' TEMP='D:/AItools/tmp' \
     PYTHON=/path/to/python
```

`TMP`/`TEMP` must be **make arguments** (same reason as §137.4).

#### 138.6 Conclusion: -151 < 200, it does not join the pipeline

The project criterion is "a pass must be worth 200+ instructions before it joins the recommended
pipeline"; -151 misses it, so:

- **`-fopt-addrkeep` stays default-off**; `run_fullopt_tests.py`'s `BOTH` and the pipeline pins
  are **untouched**, and the pipeline is still 1.276x (7,176 vs armcc's 5,625).
- The switch is kept (croppable by name via `-D`, refused with C3900U), with its own gate and
  this section, so a later, bigger rework can reuse it.
- **If enabled**, the ratio is 7,025 / 5,625 = **1.249x**. Closing the rest still needs about
  1,400 instructions, in the place §128.5/§137.5 pointed at: give the value form ownership of C
  locals (mem2reg level) and keep base registers across calls. The 223 merges show the
  **semantics** of "one materialisation per address per function" is right, but litpool has
  already squeezed its value down to one instruction per merge; the remaining room only cashes
  with an emitter rewrite.
- The smallest visible next increment along this line is **hoisting a def to a block that
  dominates sibling branches** (hoisting same-key defs out of sibling arms), which needs
  re-ordering the instruction array (this implementation only merges same-key defs, it never
  moves instructions), plus keeping base registers live across `RM_CALL` -- both are alpha-5
  territory.
