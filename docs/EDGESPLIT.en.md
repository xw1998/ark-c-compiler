# S153: splitting a join value's live range at the edges — already shipped by S149; the remaining ceiling is 199 (< the 200 bar, no new mechanism)

**Conclusion**: "split the join value's live range at the edges" is **already implemented** —
it is S149's `-fopt-split` (`rme_liveness`'s per-block extents + `rme_split_conflict` +
`rme_split_merge`, made sound by S151), measured at **−235** (7,172 → 6,937, best arm).
S153 does not build a second mechanism; it measures the **ceiling** of this direction:

- the value form carries **566 phi nodes and 1,120 edges** over the corpus;
- with split off, the final text contains **663** edge copies (`MOV`); with
  `split+arghint+wide` only **199** remain;
- those 199 are the entire population any "edge split / edge merge" mechanism could ever
  touch, so the upper bound is 199 < the 200 bar, and part of it (spilled and call-crossing
  edges) has to be paid under the ABI anyway.

Therefore: **no new pass, no code change**. The measurement and the argument are recorded
here, and the "needs interval splitting" wording in `docs/PHICOAL.md` is corrected.

## 1. Re-measurement: arms and per-unit

95 TUs, `-O2`, the BEST 12 switches as the baseline; `arkcc.exe` built from the `1fe5d9e` sources.

| Arm | Instructions | vs baseline |
| --- | ---: | ---: |
| baseline (BEST 12 switches) | 7,172 | — |
| +`-fopt-split` | 7,008 | −164 |
| +`-fopt-split -fopt-arghint` | 6,978 | −194 |
| +`-fopt-split -fopt-arghint -fopt-widepool` | **6,937** | **−235** |

Per unit (best arm vs baseline): **14 shorter, 81 unchanged, 0 longer**. The biggest drops are
`stm32f4xx_hal_dma.c` −67, `stm32f4xx_hal_rcc.c` −45, `stm32f4xx_hal_gpio.c` −38. Identical
to the table at the top of `docs/SPLIT.md` — S153 reproduces it, it does not add numbers.

## 2. The edge-copy ledger

Temporary instrumentation (not committed):

- `rme_phi_edges()` prints `nphi` / `ncopy` on success — how many edges are **created**;
- the `RM_PEDGE` emit site (`case RM_PEDGE:` in `backend_arm.c`) prints `S153MOV` whenever
  `a >= 0 && a != d` — how many edges actually **emit a `MOV`**;
- `rme_split_merge()` counts why an edge was skipped.

With `ARKCC_S153_STATS=1` over all 95 TUs:

| Quantity | Value |
| --- | ---: |
| phi nodes | 566 |
| phi edges (`RM_PEDGE`) | 1,120 |
| edge `MOV`: baseline (no split) | **663** |
| edge `MOV`: `split+arghint+wide` | **199** |

So split already removes 464 edge `MOV`s while the instruction total drops by only 235: the more
aggressive reuse makes the function pay spill/frame instructions elsewhere (the saving still
exceeds the cost, but not one for one). Cross-check on three units, counting non-immediate
`MOV r*, r*` lines in the final `.s`:

| Unit | text MOV baseline → split | instructions baseline → split |
| --- | ---: | ---: |
| `stm32f4xx_hal_rcc.c` | 183 → 96 (−87) | 1,802 → 1,709 (−93) |
| `stm32f4xx_hal_dma.c` | 351 → 290 (−61) | 2,977 → 2,889 (−88) |
| `stm32f4xx_hal_gpio.c` | 69 → 43 (−26) | 745 → 674 (−71) |

## 3. Why the remaining 199 cannot be taken

Skip reasons inside `rme_split_merge()` (with `-fopt-split -fopt-arghint -fopt-widepool`; the
allocator runs up to three passes and rescans after each, so these counts are summed over the
passes — they show the **shape distribution**, not a per-edge breakdown of 1,120):

| Reason | Count | Could a new mechanism take it? |
| --- | ---: | --- |
| source and join value already share a register (`a == d`, no `MOV` emitted) | 413 | already free |
| already merged (S149's work) | 110 | already banked |
| source is spilled (`reg[s] < 0`) | 23 | no: the join value's register needs an `LDR` first — one `MOV` traded for one `LDR`, net 0 |
| join value is spilled (`reg[d] < 0`) | 11 | same, net 0 |
| join value crosses a call and the source lives in r0–r3 | 21 | no: the ABI keeps r0–r3 caller-saved |
| another value genuinely conflicts in that register | 96 | needs "one value, several homes" interval splitting, but each split point must insert a copy: **save one edge `MOV`, pay one copy, net 0**; the only free case is exactly what `rme_split_merge` already catches |

Three hard constraints pin the number:

1. a phi's join value has one register, so **each edge can remove at most one `MOV`**;
2. a spilled value must be loaded before use, so replacing an edge copy with a load is a
   substitution, not a saving;
3. under this model every linear-scan split costs a copy, so its net gain is 0.

## 4. Reproducing

With an `arkcc.exe` built from the same sources:

```sh
# 1) the four arms (prints insn and the shorter/unchanged/longer per-unit tally)
env -u PYTHONHOME -u PYTHONPATH D:/AItools/python/310/python.exe <measure script>

# 2) phi / edge / edge-MOV counts (needs the S153 probes at the RM_PEDGE emit site and in
#    rme_phi_edges; build to D:/AItools/tmp/s153/arkcc_s153.exe, then git checkout -- to undo)
ARKCC_S153_STATS=1 arkcc_s153.exe -target arm -O2 -mcpu Cortex-M4 ... -S -o x.s src.c
```

The probe scripts live in `D:/AItools/tmp/s153/` (`measure.py`, `stats2.py`, `mov.py`,
`xcheck.py`) and are not committed; `src/backend/arm/backend_arm.c` has been restored with
`git checkout --` to `1fe5d9e`, so the working tree carries no source change.

## 5. Relation to S149 / S150 / S151

- **S149**: the mechanism itself (per-block extents let a value in one branch stop occupying
  a register in the sibling branch), recorded as 6,927 / −245;
- **S151**: fixes the soundness defect where `bmask` missed live-through blocks; the honest
  number is 6,937 / −235;
- **S150**: handing the edge source to the allocator as a hint was worth 3–5 instructions and
  was reverted (`docs/SPLITHINT.md`);
- **S153 (this round)**: only measures the ceiling — 199 left, the direction caps below 200, stop.

## 6. Conclusion and decision

| Question | Answer |
| --- | --- |
| Was "split the join value at the edges" done? | Yes — S149 implemented it, S151 made it sound, −235 |
| How much more can it give? | 199 edge `MOV`s are left corpus-wide; that is the bound for any edge mechanism |
| Does it clear the 200 bar? | No — the bound itself is below 200 |
| Did this round change code? | No. The probes were removed; the tree matches `1fe5d9e` |

Under the standing rule (below 200 instructions is neither recommended nor kept), this
direction is **closed**. The next increment toward armcc has to come from outside the value
form: register supply (12 is the ceiling), the frame/spill policy, or replacing the linear-scan
allocator.
