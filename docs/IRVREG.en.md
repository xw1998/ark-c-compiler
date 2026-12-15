# S163: virtual-register IR — turning the stack machine into a three-address IR with live ranges and global allocation buys 380–472 instructions (**clears the 200 bar**, but lands at 1.15x armcc, not implemented)

**Verdict**: this dimension is different from the previous seven rounds: **it is the first one that
clears the 200-instruction bar**. Re-running the 95-TU Best-15 output through CFG + liveness and
asking what may *legally* not be emitted gives **501 gross** across five classes; after the
register-pressure rejections (K=3/5/8), the cost of newly used callee-saved registers in the 17
functions that had no `PUSH` at all, and three small classes that only exist once "a value is a
value", the net is **380–472 (5.5%–6.8%)**. That lands at **6,465–6,557 = 1.149x–1.166x armcc**,
still **840–932** away from beating armcc.

So the verdict has two sentences, both measured:

1. **The 200 bar: cleared.** The bulk is literal/base retention (394 ceiling, 343 at K=5) plus real
   copy coalescing (47).
2. **The only delivery path is the S8b rewrite**: `IrOp` in `include/common.h` is pure stack
   semantics (`IR_PUSH_*` / `IR_BINARY`, whose own comment reads "pop right operand r1, left
   operand r0"), so a three-address IR means irgen / ir / mir / four backends.
   `docs/RA_MODEL.md` §4.1a already froze "S8b does not start" against the 5,619 target. This
   round touches no `src/` or `include/` file.

| Quantity | Value |
|---|---:|
| Current reading (Best 15 arms, 95 TU, `-O2`) | **6,937** |
| armcc `-O2`, same corpus | **5,625** (1.233x) |
| Per-function paired gap (186 pairs) | **+1,413** |
| Gross value retention (literal 458 + frame 40 + field 3) | **501** |
| After pressure colouring (K=3 / K=5 / K=8) | **302 / 343 / 394** (K=7 practical top 377) |
| Copy coalescing (after removing entry/argument/return moves) | **47** (289 candidates, ABI eats 242) |
| Duplicate immediate / push-pop idle / mask-to-TST | **35 / 26 / 4** |
| Cost of new callee-saved use (17 functions with no `PUSH` x 2) | **-34** |
| **Net deliverable** | **380–472** (5.5%–6.8%, K=3..K=8) |
| Projected total | **6,465–6,557** = 1.149x–1.166x armcc |
| Existing five text-layer channels on today's baseline | **all 0** (byte-identical for `vreg`/`vstack`/`slotreg`/`coalesce`, same instruction count otherwise) |

## 1. What this dimension is

The previous seven rounds (S156 allocation model, S157 text shape and constant pool, S158
expression materialisation, S159 ABI, S160 cross-function, S161 per-function code generation,
S162 structural layer) all assumed **the IR is fixed** and looked for wins *after* it. S162 closed
that line: pushing the expansion ratio from 0.418 to 0.339 means removing 1,312 instructions =
92.9% of the 1,413 paired gap, and **strict legality only delivers 240 gross, 51 of which do not
depend on register allocation**.

This round asks the other half of the same question: **if every value in the IR has a name and a
live range, and allocation is global, how much of the 1,413 can be legally recovered?**

```
IR today:   PUSH_VAR x ; PUSH_INT 1 ; IR_BINARY ADD ; STORE y
            a value has no name between two statements; it lives on the machine stack
Target IR:  t3 = add t1, t2        ; t1/t2/t3 have a def and a [def, last_use] range
            allocation: linear scan / graph colouring, solved per CFG, callee-saved across calls
```

This line has history and the readings must be aligned: `docs/VREG.md` (S6, IR-level vreg
allocation), `docs/VSTACK_CFG.md` (S7, per-block solving, S7a shadow solve **net = 220**),
`docs/RA_MODEL.md` (S8, **ceiling 1,785 = 15.2%, verdict "S8b does not start"**). All three were
measured on the old 26-switch / 11,766 baseline; **this round re-measures on Best 15 / 6,937**,
because five more arms (`pushpop`, `remat`, `ldhoist`, `spill`, `addrfold`) have eaten part of
that old ceiling since.

## 2. Corpus and conventions

| Item | Convention |
|---|---|
| Corpus | 95 TU (`examples/ark_test` Core/Src + HAL Src), same batch as S156–S162 |
| Baseline | Best 15 arms (`bot2 chainfold pushpop addrfold remat deadblk brclean ldhoist spill logbranch isel2 boolfold split arghint widepool`), **6,937** |
| Reference | armcc `-O2`, same corpus, **5,625**; 186 paired functions **6,570 vs 5,157 = +1,413** |
| Parsing | 95 `.s` files -> 212 functions, 6,937 instructions (all instruction lines, `.loc`/labels excluded) |
| Dataflow | CFG per function (labels split blocks, `B/Bcc/CBZ/CBNZ` two successors, `BX/B` terminal), def/use per instruction, backward fixpoint to live-in/live-out |
| Legality rule | A candidate counts only if the value really is still in a register when needed and that register has no other owner over the interval; anything uncertain is treated as not removable |

Key readings (all 212 functions):

| Form | Count |
|---|---:|
| `LDR` (literal pool / field / frame) | 846 / 838 / 91 |
| `STR` (field / frame) | 601 / 91 |
| `PUSH` + `POP` | 170 + 228 = 398 |
| `MOV rD, rS` (real copies) | 327 |
| `MOV rD, #imm` | 630; `MOVW`+`MOVT` 80+15 |
| `MOV` (all) | 957 |

## 3. Why the emitter still births every value in r0

`src/backend/arm/backend_arm.c` still evaluates expressions on a value stack: the left operand is
computed, `PUSH {r0}`, the right operand is computed, `POP` back. Best-15 output shows it plainly:

```
    LDR r0, [r8, #92]          @ fetch hdma->Instance (every intermediate goes through r0)
    MOV r9, r0
    LDR r0, [r0, #0]
    STR r0, [r6, #8]           @ intermediate goes to a frame slot
    LDR r5, [r6, #8]           @ read back (same value, no alias, no call)
    MOV r7, #8
    LDR r0, [r8, #96]          @ same field loaded a second time
    LSL r7, r0
```

S162 §4 already quantified these three leaks: address/constant re-materialisation (+709), stack
temporaries (+220), values not kept (450 duplicate field loads, only 16 legal). This round asks how
much of that flips from "16 legal" to "legal at scale" once live ranges and global allocation exist.

## 4. The five existing text-layer channels are inert on today's baseline (measured)

This is the round's main negative evidence. The repository already contains a set of switches that
move values into registers on the emitted text; all of them are accepted by the driver, yet on the
Best-15 baseline they produce nothing:

| Arm | Result |
|---|---:|
| `-fopt-vreg` (S6a, slot promotion to callee-saved) | 6,937 (**±0**) |
| `-fopt-vreg -fopt-regalloc` / `-fopt-vreg -fopt-regalloc-near` | 6,937 / 6,943 |
| `-fopt-vstack` (S7, per-block value stack) | 6,937 (±0) |
| `-fopt-slotreg` (S2, delete redundant frame accesses) | 6,937 (±0) |
| `-fopt-coalesce` (S1, local copy coalescing) | 6,937 (±0) |
| `-fopt-constcache` (S3a, function-level 32-bit constant cache) | 6,937 (±0) |
| `-fopt-litpool` / `-fopt-imm` | 6,937 / 6,937 |
| `-fopt-regalloc` (alone) | 6,937 (±0) |
| `-fopt-regalloc-near` (alone) | 6,943 (**+6, backwards**) |
| `-fopt-gvn` | 6,924 (**-13**, and none of the 77 literal reloads moves, matching S162) |
| `-fopt-ssaemit` / `-fopt-rmemit` (existing SSA/RM emitters) | 7,426 (**+489, backwards**) |

Two readings define the state of this dimension:

- **Renaming is exhausted**: whatever duplicates the text layer can see have been deleted; what
  remains is not "one extra instruction" but "this value should never have gone through memory/r0".
- **The existing SSA/RM emitter is backwards** (+489): changing the emission shape is not the same
  as getting shorter — without global allocation and value retention, a three-address shape only
  adds.

## 5. Dataflow-based legality: the five classes

### 5.1 Value retention (repeated loads of one key): 501 gross

Rule: key a value (`.Llit_*` symbol / `[frame base, #off]` / `[base, #off]`); if one register holds
it from the first to the last load site in a function, every later load disappears. Legality:

- Literals: pool reads, **no store can clobber them**; across calls the register must be
  callee-saved (`r4–r11`) — 98 keys have a `BL` inside their interval.
- Frame slots: the slot must not be rewritten inside the interval; `r6` is `MOV r6, sp`, stable.
- Fields: the base register must not be redefined, no `BL` (memory may change), and **no store at
  all** in between.

| Key class | Keys (>=2 uses) | Gross | Note |
|---|---:|---:|---|
| Literal `.Llit_*` | 181 | **458** | 846 loads over only 388 distinct symbols — exactly S162 §4.1 |
| Frame slot `[r6,#off]` | 15 | **40** | only 91 loads / 91 stores in the whole corpus |
| Field `[rB,#off]` | 2 | **3** | almost never legal under the strict rule (16 under S162's looser one) |
| **Total** | 198 | **501** | |

Repeat distribution (literals): 2 uses **89** keys, 3 uses 30, 4 uses 12, 5 uses 20, 6 uses 24,
the rest longer.

**Can they all be held?** Interval-graph colouring over K available registers (`r6` is taken by the
frame base, so `r4`/`r5`/`r7`/`r8–r11` is K<=7 in practice; K=8/10 only holds if a value sits in
`r0–r3` with an interval that never crosses a call, so they are theoretical bounds only):

| K (usable callee-saved) | Retention deliverable | Keys rejected by pressure |
|---:|---:|---:|
| 3 (`r4`, `r5`, `r7`) | **302** | 68 |
| 4 | 319 | 59 |
| 5 | **343** | 50 |
| 6 | 360 | 45 |
| 7 (`r4`,`r5`,`r7`,`r8–r11`) | 377 | 40 |
| 8 (theoretical) | **394** | 35 |
| 10 (theoretical) | 430 | 26 |

Pressure is concentrated in two places: `HAL_DMAEx_MultiBufferStart_IT` (17 keys alive at once, 66
candidates — not even K=8 fits) and `SystemCoreClockUpdate` (9). The other 63 functions with keys
never hold more than 5 at a time — **which is why K=3 already yields 302**.

### 5.2 Copy coalescing: 289 candidates, 47 real

Rule: `MOV rD, rS` where `rS` dies here (not in live-out) and `rD` is not live before (not in
live-in). 289 copies qualify, but **most are forced by the ABI**:

| Context | Count | Removable |
|---|---:|---|
| Argument setup into `r0–r3` before a call | 74 | no, calling convention |
| Entry move of an incoming argument into callee-saved | 74 | no, value lives across calls |
| Return value moved out of `r0` after a call | 64 | no, return is fixed in r0 |
| Everything else | 77 | 30 are return-value setups (`MOV r0, rX` + `POP`/`BX`), **47 removable** |

47 matches `docs/PHICOAL.md` (S148): 413 phi-edge candidates, 379 rejected by interference. **The
copy family is simply small**; S162's 117 (the armcc difference) was inflated.

### 5.3 Duplicate immediate materialisation: 35

Two `MOV rD, #imm` of the same value into the same register inside a block, no write, no call: 35.
`-fopt-constcache` only handles `MOVW`+`MOVT` pairs that occur at least `CC_MIN_COUNT` (5) times, so
these 35 fall outside its rule.

### 5.4 Single-register `PUSH`/`POP` idle: 13 pairs = 26

`PUSH {rX}` … `POP {rX}` with no sp operation in between: 13 pairs. `-fopt-pushpop` already took
141 to 95 (S162); these 13 are the ones it cannot delete where blocks and calls obscure the range.

### 5.5 Mask + `CMP #0` -> `TST`: 4

`AND rD, rS, #imm` immediately followed by `CMP rD, #0`: only 4 left (`-fopt-boolfold` /
`-fopt-boolmat` already ate the rest).

## 6. Legal total and projection

| Item | Conservative (K=3) | Middle (K=5) | Practical top (K=7) | Theoretical (K=8) |
|---|---:|---:|---:|---:|
| Value retention (literal + frame + field) | 302 | 343 | 377 | 394 |
| Cost of new callee-saved (17 functions without `PUSH` x 2) | -34 | -34 | -34 | -34 |
| Copy coalescing | 47 | 47 | 47 | 47 |
| Duplicate immediate | 35 | 35 | 35 | 35 |
| `PUSH`/`POP` idle | 26 | 26 | 26 | 26 |
| Mask -> `TST` | 4 | 4 | 4 | 4 |
| **Net** | **380** | **421** | **455** | **472** |
| Projected total | 6,557 | 6,516 | 6,482 | 6,465 |
| vs armcc 5,625 | 1.166x | 1.158x | 1.152x | 1.149x |
| Still behind | 932 | 891 | 857 | 840 |

**The 200 bar is cleared**: even the most conservative column (three callee-saved registers, every
uncertain case treated as not removable) gives 380.

**The 1.233x line is not**: fully delivered it only reaches 1.149x–1.166x, still 840–932 short.
This is the dual of S162 — S162 said "79% of the 240 gross depends on allocation"; this round says
"that allocation-dependent part is 380–472 in total, and giving all of it still lands at 1.15x".

## 7. Costs were measured too; no hidden additions

| Cost | Reading | Judgement |
|---|---|---|
| Three-address -> two-address legalisation | our `movreg` 327 vs armcc 218 | **not new**: armcc pays its own 218; copy rates are 4.0% vs 3.9%, the difference is already inside the 47 |
| Join / phi edge copies | `MOV rD, rS` as the first instruction of a block: **0** | today's emitter avoids join copies by duplicating blocks; a per-block IR may even reduce duplication |
| Wider `PUSH` for more callee-saved registers | `PUSH {r4–r11, lr}` is still one instruction | only the 17 functions with no `PUSH` at all pay +2 (already counted as -34) |
| A retained register's definition must dominate all uses | materialise at function entry (the argument S3a already uses) | already counted: the first load was there anyway |

## 8. Why it is still not implemented

Four reasons, all checkable:

1. **The delivery path is the S8b rewrite.** The IR has no vreg field (`IrOp` in
   `include/common.h`) and no liveness; getting 380–472 means touching irgen / ir / mir / four
   backends — the same "high-risk change inside a 10k-line backend" that `docs/RA_MODEL.md` §3
   describes.
2. **The S8 criterion is frozen**: `docs/RA_MODEL.md` §4.1a already judged "S8b does not start"
   against the 5,619 target. Re-measured on today's baseline, the same direction holds: 1.15x is
   not beating armcc.
3. **It invalidates five channels**: `pushpop` / `remat` / `ldhoist` / `spill` / `gvn` were all
   written against "values must go to the stack and through r0". After the IR change those five
   must be re-measured and the S156–S162 per-class tables recomputed — not a one-round job.
4. **The existing SSA/RM emitter is backwards** (+489): it shows that "shape first, allocation
   later" passes through a state worse than today, and any full gate run in that window reads
   negative.

## 9. Reproduction

```bash
# 1) rebuild the baseline (6937) and each arm
python -X utf8 D:/AItools/tmp/s163/arm.py base
python -X utf8 D:/AItools/tmp/s163/arm.py vreg   -fopt-vreg
python -X utf8 D:/AItools/tmp/s163/arm.py vstack -fopt-vstack
python -X utf8 D:/AItools/tmp/s163/arm.py slotreg -fopt-slotreg
python -X utf8 D:/AItools/tmp/s163/arm.py coal   -fopt-coalesce
python -X utf8 D:/AItools/tmp/s163/arm.py cc     -fopt-constcache
python -X utf8 D:/AItools/tmp/s163/arm.py rg     -fopt-regalloc
python -X utf8 D:/AItools/tmp/s163/arm.py rgn    -fopt-regalloc-near
python -X utf8 D:/AItools/tmp/s163/arm.py ssa    -fopt-ssaemit
python -X utf8 D:/AItools/tmp/s163/arm.py rm     -fopt-rmemit

# 2) CFG + liveness, retention candidates, K sweep, copy contexts
python -X utf8 D:/AItools/tmp/s163/vf.py
```

`vf.py` builds the CFG (two successors for `B/Bcc/CBZ/CBNZ`, terminal `BX/B`), per-instruction
def/use, backward fixpoint live-in/live-out, keyed retention candidates with interval colouring
(K sweep), four copy contexts (entry / before call / after call / other), and the block-entry `MOV`
count.

## 10. Decision and next steps

This round delivers a measurement, **no code change**. But it surfaces a genuine conflict of
criteria that must be written down:

- The landing bar is "a gain above 200 instructions enters the pipeline" — **this round clears it**
  (380 conservative).
- The frozen criterion is `docs/RA_MODEL.md` §4.1a "the ceiling cannot reach 5,619, S8b does not
  start" — **this round cannot reach it either**.

Both are true because they measure different things: the first asks "is it worth landing", the
second asks "can it beat armcc". On this dimension the answer is "worth landing, but it is a
stepping stone, not the destination".

If it is started, the order follows this round's readings (each slice independently archivable and
revertible):

1. **Literal/base retention (largest: 458 ceiling, 343 at K=5)**: implement only "materialise at
   entry + interval colouring" first; criterion is >=300 at K=5 with `make test` green, and it does
   not need a full three-address IR, only def/use on the IR.
2. **Real copy coalescing (47)**: ride S148's `realuse[]`; the criterion is exactly the 47 in §5.2.
3. **Duplicate immediate materialisation (35)**: relax `CC_MIN_COUNT` from 5 to 2 and fold
   `MOV rD, #imm` into the same cache (S3a already carries the dominance argument).
4. **Only then three-address**: after the first three land, look at what is left — by this round's
   reading that is the 840–932 behind 1.15x, and it is the one-off "IR shape + global allocation +
   re-measure five channels" job.

**S164–S167 measured follow-up**: items 1–3 landed as `-fopt-keep` (-60), `-fopt-coal2` (-20) and
`-fopt-immreuse` (-17), all below the 200 bar, default off.  Item 4, S167 `-fopt-3addr`,
implements function-wide value retention and numbering on the existing value-form three-address
RMIR (merging/hoisting wide constants and addresses across sibling branches and switch chains +
pure-computation GVN); it is **not** this section's full S8b rewrite.  Best 15 arm net **-204
(6,937 → 6,733, 2.94%)**, clearing 200 for the first time, but only **-170 (7,172 → 7,002)** on
the 12-switch recommended pipeline, below the bar → default off, opt-in.  The S8b 380–472
account and `RA_MODEL.md` §4.1a's freeze still stand (see `docs/3ADDR.en.md`, `docs/DEBT.en.md` §4).

**S168 measured follow-up**: item 5 (the S8b virtual-register form of the value-form IR rewrite)
landed as `-fopt-vregir`, a superset of S167: the class A use gate is opened for vregir (-8 when
the gate is removed on 3addr alone); new `r3_gvn_hoist` hoists identical pure computations without
a dominance relation from sibling blocks to the LCA (only -1 more on real code); S139
`rme_gvn`/`rme_gvn_loads` are wired back in (load CSE **0 hits**); narrow-constant merging was
negative and reverted.  Best 15 arm **6,937 → 6,724 (-213, 3.07%)**, **-9** over `-fopt-3addr`;
stacked with 3addr+keep+coal2+immreuse **6,677 (-260)**; 12-switch recommended pipeline
7,172 → 7,000 (-172, only -2 over 3addr), far below the 200 bar → **off by default, opt-in**.
All 7 switches 6,677 / 5,625 = **1.187x armcc**, still **+1,052**.  The S8b 380–472 account has
been redeemed item by item by S164–S168 as 301 (keep 60 + coal2 20 + immreuse 17 + 3addr 204)
plus the vregir increment of 9–11, still short of armcc (see `docs/VREGIR.en.md`,
`docs/DEBT.en.md` §4).
