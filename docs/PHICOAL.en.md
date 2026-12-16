# `-fopt-phicoal`: sharing a register between a phi edge copy and its source (S148, measured negative, reverted)

> Status: **measured negative, code reverted**. No option is left behind and it is not part of
> the recommended pipeline. Alone it saves **20 instructions** (7,172 -> 7,152), 53 with
> `-fopt-arghint` and 90 with `-fopt-arghint -fopt-widepool`, far below the 200-instruction bar.
> Recorded here under the same rule as S138/S141–S147.

## 1. What it tried to fix

S148 started from the DEBT line "the emitter does not own local variables" -- the repeated
`STR rX,[sp,#N]` / `LDR rY,[sp,#N]` pairs. The first census measured that claim and found that
**frame cells are not where the cost is**:

| Measurement | Reading |
| --- | ---: |
| `[sp,#N]` accesses in recommended-pipeline asm, whole corpus | 202 (105 `LDR` + 97 `STR`) out of 7,172 |
| of those, forward-foldable store->load pairs at the same offset | 31 |
| `MOV` in the same text | 1,063, of which **478 are reg,reg** |
| `RM_PEDGE` (phi edge copies) | 933, of which **837 have a source used only by edge copies** |

In other words the value form's real "local variable cost" is in **edge copies and phi
materialisation**, not in frame cells. The armcc comparison agrees: `stm32f4xx_hal_dma.c` is 707
instructions against our 1,082, and the gap is concentrated in `MOV` (+126), branches (+48),
`CMP` (+18) and `ADD` (+45); per function, `HAL_DMA_IRQHandler` 171 vs 332,
`DMA_CheckFifoParam` 40 vs 92, `HAL_DMA_UnRegisterCallback` 39 vs 67 -- each assignment arm
carries one or two extra `MOV rX,rY`.

So the goal was: **let a phi edge copy share a register with its source**, which turns the copy
into `MOV r4,r4` and the RM emitter already refuses to print that (`a == d`). All that was
missing was for the allocator to put both in the same home.

## 2. What changed (now reverted)

| Location | Change |
| --- | --- |
| `RmeFn` / `rme_alloc` | added `realuse[]`: the last *true* read of each vreg, as opposed to the `lastuse` that `rme_liveness` widens to block ends |
| tail of `rme_alloc` | one pass over RM_PEDGE after allocation: if the source dies at the copy and both sides are allocated, move the join value's home onto the source's register |
| conflict test | the new home must be free across the join value's whole live range: no other vreg in that register may overlap it (the source itself is exempt, at the copy its value *is* the join value); a `cross` join value refuses r0–r3 |
| `config.h` / `arkcc_config.h` / `config.c` / `main.c` | `-fopt-phicoal`, off by default, `C3900U` when cropped out |

### 2.1 The first version was a hint, and it failed instructively

The first version pushed "the source's register" through the allocator's existing `hint[]`
channel (the one S143 `-fopt-arghint` uses) and ran the allocation twice: pass one learns where
each source landed, pass two hands that to the join value. Measured:

```
hint=651  acc=275  coal=0
```

651 hints, 275 accepted, **not one edge copy coalesced**. A hint is a guess made before the
pass: the source itself is re-allocated in pass two, so the join value lands on the source's
*old* register and the two are apart again; by pass three they chase each other
(`pass=3 coal=0`) and never converge. That reading is what killed "implement coalescing as a
hint".

### 2.2 The second version rewrote homes after the scan

The version that shipped was a deterministic, checkable rewrite of the homes after the linear
scan: the source truly dies at the copy (`realuse[ps] == i`), both sides are allocated, and the
new home has no other tenant over the join value's range. Its census:

| Counter | Value |
| --- | ---: |
| candidate edges (source dies here + both allocated) | 413 |
| rejected by interval conflict | **379** |
| rejected because `cross` (join value spans a call, new home in r0–r3) | 13 |
| actually coalesced | **21** |

21 coalesced copies is about 21 `MOV`s, and the measured drop is 20 instructions. The arithmetic
lines up.

## 3. Four arms (95 TUs, `-O2`, 12 recommended-pipeline flags)

| arm | insns | bytes |
| --- | ---: | ---: |
| off | 7,172 | 285,395 |
| `-fopt-arghint` | 7,141 | 284,583 |
| **`-fopt-phicoal`** | **7,152** | — (only instruction counts were captured that run) |
| **`arghint + phicoal`** | **7,119** | 284,195 |
| `widepool + arghint` | 7,106 | 282,626 |
| **`arghint + widepool + phicoal`** | **7,082** | 282,184 |

## 4. Root cause: not too many copies, too few registers

379 of 413 candidates died on the interval conflict. A join value's live range runs **from the
first predecessor's edge copy to its last read after the join**, and across that stretch r4–r11
are long since taken; the source's register only becomes free *after* the copy, while the join
value needs it *from* the copy onwards. That is:

> the edge-copy `MOV`s are real (413 of them), but removing one needs a home that is free across
> the **whole join range**, not at the instant of the copy. The pool has ten registers (twelve
> with the wide pool) and cannot supply one.

`-fopt-widepool`'s two extra registers lift the result from 20 to 90 instructions, which is the
same point from the other side: every two extra registers coalesce another batch. It also
explains why armcc wins on this family of functions -- it does not materialise one value per
arm, its C locals stay in registers and a join simply lands on a register that already exists.

Reverted under "criteria not met, revert"; the numbers stay here and in `docs/DEBT.md`.

## 5. Next candidates (all measured, none shipped)

| Candidate | Upper bound | Note |
| --- | ---: | --- |
| RM emitter support for indirect calls (`BLX r12`) + aligning plan/build's void-call stack rule | ~80–120 | exactly one function in the corpus benefits (`HAL_DMA_IRQHandler` 171 vs 332); `rme_eligible` refuses `call_indirect` outright today; **measured 0 (S151, `docs/CALLIND.md`), reverted** |
| 64-bit mixed value form | < 100 | 4 functions, 373 IR instructions; **measured -79 (S152, `docs/RMIR64.md`), reverted** |
| **splitting** the join value's live range at the edge | ceiling 199 | **already shipped in S149 and made sound in S151** (`-fopt-split`, measured -235, see `docs/SPLIT.md`); S153 measured what is left: only **199** edge `MOV`s corpus-wide, so any edge mechanism caps below 200 — **no new mechanism** (`docs/EDGESPLIT.md`) |
| frame / spill policy (fold the frame into `PUSH` + shared epilogue) | ceiling 59 | the recommended configuration has `nspill=0` on 187/187 functions, i.e. zero spill headroom; on the frame side `PUSH`/`POP` are at the floor, folding the frame into `PUSH` is pinned by the ascending register encoding to the 7 frames of at most 16 B (14), and a shared epilogue caps at 45 — 59 < 200, **no new mechanism** (`docs/FRAMESPILL.md`, S154) |
| rme coverage (admit `is_irq` / join depth / 64-bit) | ceiling 78 | only **8 functions / 620 instructions** of stack machine are left (tested by `MOV r6, sp`; a `[r6/r7]` access is not a frame access); admitting `is_irq` measures **-78** (6,937 -> 6,859) with semantics checked per function and nothing longer; `MX_GPIO_Init` is +2 in the value form, `FLASH_Program_DoubleWord` is S152's, and `HAL_DMA_IRQHandler` stays rejected per `EXPR_MODEL` 57.5 -> 78 < 200, **not implemented** (`docs/RMECOV.md`, S155) |
| Replace the linear-scan allocator (graph colouring / coalescing / wider pool) | ceiling 200 (net 120) | the value form spills **nothing** across the corpus (`taken 189 / left 23 / spill 0`), alpha-2 is `spills8=0` at 8 registers; all 95 `pp_spill` lines sit in 9 stack-machine functions (stack-machine account, S155 -78, unreachable by the value-form allocator); text-level coalescable `MOV` ceiling 200 (142 ABI-forced argument dest, pool conservative subset only 58), `MOV` net gap vs armcc 120 -> <=200 and net <200, **not implemented** (`docs/ALLOCMODEL.md`, S156) |

| constant pool / constants resident in registers (S157) | ceiling 185 (+15 pairs = 200) | "`pool 0 vs 391`" was the S156 classifier only recognising `[pc`: arkcc uses the symbol form `LDR rX,.Llit_N`, the truth is **846 vs 391** (455 more); `-fopt-litpool` is in `BASE`, turning it off takes 6,937 -> 8,359, i.e. **-1,422 already delivered**; `-fopt-constcache` delivers 0 (candidates already pooled plus `--reloc-data` poison); the 15 remaining `MOVW/MOVT` pairs are `.arkdata` linker patch values; 458 repeated loads / 181 sites / 62 functions, 219 of them in `HAL_DMAEx_MultiBufferStart_IT` (stack-machine account, S155); keeping constants in r8-r11 caps at 185 (per-constant PUSH/POP) / 149 (per-function shared), and 15+185=200 is exactly the bar -> **not implemented** (`docs/POOL.md`) |

| whole IR/expression materialisation model (S158) | strictly 60 / loosely 176 (true ceiling ~115) | 95 TUs / 212 functions = **16,588 IR operations** collapsing into **6,937** (0.418 per op; 0.480 after removing `LABEL`/`FUNC_*`); reaching 5,625 needs a further **19.0%** off the expansion rate, not a peephole-sized quantity; on the final text, "single materialisation then foldable" gives **strictly 60** (address 11, load CSE 38, shift 2, ITE branch 9) / **loosely 176** (address 46, load CSE 38, shift 28, ITE 36, slot reload 28); address 46->11 and shift 28->2 mean "value shared", not waste; the cross-block residency levers (185/149, 120, 59, 78) contend for the same r8-r11 set and cannot be added -> **not implemented** (`docs/EXPRMAT.md`) |
| calling-convention/ABI argument & return materialisation (S159) | reclaimable 69 (net +40) | call-site marshalling suffix **290** (armcc 157), 4.2% of the text (armcc 2.8%), 1.59 per call (armcc 1.03); most of the `LDR` 63/33 and `ALU` 94/24 gaps is "compute into a temp then move", the S158 account; over 184 common functions **69 reclaimable**: argument `arg_reg_src_dead` 34/22 + `prologue_param_notlive` 12/5, return `ret_mov_keepable` 10/0 + `ret_mov_dead` 3/2 + `ret_str_sp` 7/0 + `ret_spill_reload` 3/0; armcc 29 under the same metric, net +40; only 5.3% of the 1,312 to cut, and cashing it needs "resident in r0-r3" = the S147 +3 regression -> **not implemented** (`docs/ABIMAT.md`) |
| cross-function IPO/LTO (S160) | a whole-program build saves at most −6 (inlining is negative) | six arms over the 95 TUs: single TU 6,937 / `--ipo --no_autoinline` **6,931 (−6)** / `--ipo` 6,967 (+30) / `--const-global` the same 6,967 (0 folds) / `--size-weight=0` 7,125 (+188) / `=9` 6,972 (+35); 98 cross-TU edges point at only 16 callees, 68 into `HAL_GetTick` (3-instruction body) so copying it to 68 sites nets +136, while the call overhead is a single `BL`; the only positive is single-site callees prologue/epilogue, **24** in total; 179 functions / 5,679 instructions (82%) are dead but that is not a compiler-side metric; armcc 5.06 has no `--lto` -> **not implemented** (`docs/IPOGAIN.md`) |
| per-function code generation (S161) | strictly removable 50 (removable 42) | 6,937 instructions / 16,588 IR ops = **0.418**; 184 paired functions: 6,570 vs 5,157 = **+1,413** (102 longer +1,559, 29 shorter −146, 53 equal); metric fixes: armcc's 5,625 includes **468 `__rev16/__revsh/__rrx` helper instructions** (compare `.text` 5,157), and arkcc keeps **26 functions out of line, 367 instructions** (all with real `BL` sites); overspend head `HAL_DMAEx_MultiBufferStart_IT` +192, `HAL_DMA_IRQHandler` +161, `HAL_RCC_OscConfig` +114; strict liveness dead writes drop from a loose 411 to **50** (168 return-value placeholders, 20 `IT` paired assignments, 15 `MOVW/MOVT` pairs and ~60 merged-block artefacts excluded; 8 of them are MMIO volatile reads that must stay) → removable **42**; the best implemented arm is nine-in-one `bt2` **−36** (`ubfx` −22, `gvn` −13; `deadins/deadpush/copyprop/live/peep/bitmask` all 0 since already in the default pipeline) → ceiling 42 sits on top of measured 36 -> **not implemented** (`docs/CODEGEN.en.md`) |
| IR model rework (S162) | 240 gross / 51 safe redeemable | 0.418 → 0.339 needs **1,312** = **92.9%** of the paired gap **+1,413** (186 pairs); class diff: **address/constant re-materialisation +709 (50.2%)** (`ldrlit` +415, `immmov` +206, `MOVW/MOVT` +88), `pushpop` +220 (stack temporaries 95/2), `load`+`spill_load` +183, `logic` +179, `movreg` +117, `store`+`spill_store` +93, negative items −111; shapes: **846 literal loads over only 388 symbols (2.18×, armcc 391)**, an indirect call in 9 instructions vs 5, **only 16 of 450 same-block duplicate field loads legal** (339 destination does not survive a statement, 95 real aliasing); oracle ceilings total **1,636** (1.25× the target) → strict legality leaves **240 gross**, ≈190–210 de-duplicated, only **51** allocation-free; `pushpop` already takes 141→95 and `gvn` −13 moves none of the 77 literal reloads → 1,312 requires replacing the stack IR plus global allocation (a rewrite), **not implemented** (`docs/IRMODEL.en.md`) |
| virtual-register / three-address IR (S163) | net 380–472 (gross 501) | all five text channels are inert on 6,937: `vreg`/`vstack`/`slotreg`/`coalesce`/`constcache` **±0** (first four byte-identical), `regalloc-near`/`vreg+ra` **+6**, `gvn` **−13**, `ssaemit`/`rmemit` **+489**; real material: value retention **501 gross** (literal **458** over 846 loads / **388 symbols**, frame 40, field 3; interval colouring K=3/5/7/8 nets **302/343/377/394**, minus 34 for 17 functions that had no PUSH), copy **289→47** (entry 74 + argument 74 + return 74 + return-prep 30, all ABI), duplicate immediate **35**, single-register `PUSH/POP` **26**, `AND#imm`+`CMP#0`→`TST` **4**, block-entry `MOV` **0**; four tiers land at **6,465–6,557** = **1.149x–1.166x** armcc, still **840–932** behind; **clears the 200 bar but not armcc**, cashing it needs the S8b rewrite and RA_MODEL 4.1a's freeze still holds → **not implemented** (`docs/IRVREG.en.md`) |
| literal/base retention implemented (S164) | net **-60** (0.86%) | `-fopt-keep` text-layer pass (after `ark_orphanframe_function`): key = `.Llit_n` / `[sp,#n]` / `[r6,#n]`, keep the first load, delete later ones and retarget readers; widening PUSH/POP also shrinks `SUB/ADD sp,#n` by four bytes per register, so widening costs nothing; 95 TU / Best15 **6,937 → 6,877**, bytes **276,870 → 275,807**; eleven units change (`hal_flash_ex` -12, `ll_utils` -10, `gpio` -9, `rcc_ex` -8, `pwr` -5, `rcc` -5, `hal/exti/flash` -3 each, `cortex/pwr_ex` -1 each), 28 functions, none grows, 84 units byte-identical; differential execution 4 firing fixtures 54→50/121→118/81→78/69→68 + 2 declining fixtures byte-identical + 40 random programs all agree; rejections dom80/livepastblock54/nodom49/blockend21/rewritten6/no-holder4/itbranch1, 167 functions with keys but zero gain; **far below the 200 bar → off by default (opt-in)**; fixes the `POP {...lr}`-into-pool bug; records the pre-existing `split+bot2` miscompile (S149, not fixed) (`docs/KEEP.en.md`) |
| real copy coalescing implemented (S165) | net **-20** (0.29%) | `-fopt-coal2` whole-function text-layer pass (after `ark_orphanframe_function`, before `ark_keep_function`): in-block `MOV rD,rS` coalesced both ways (forward retargets readers up to the write point, backward retargets the single producer of `rS`) + rule-0 dead-copy deletion; refuses `IT`/register lists/writeback/`BL` arguments/r6; 95 TU / Best15 **6,937 → 6,917**, bytes **276,870 → 276,572**; four units change (`hal_flash` -12, `hal_flash_ex` -4, `dma_ex` -3, `gpio` -1), 20 copies deleted / 19 lines renamed, none grows, 91 units byte-identical; additive with `keep` at **6,857**; differential execution 3 firing fixtures 81→77/61→58/61→59 + 1 declining fixture byte-identical; S163's "47" skipped register reuse / hard barriers / read-modify-write, so the real pass collapses to 20 (refusals: 176 ABI moves, 80 same-instruction read-modify-write, 59 hard barriers, 310 no producer of s in block; cross-block forward rename 0); **far below the 200 bar → off by default (opt-in)** (`docs/COAL2.en.md`) |
| duplicate immediate materialisation implemented (S166) | net **-17** (0.245%) | `-fopt-immreuse` text-layer CFG must-analysis pass (after `coal2`, before `keep`): remat's rule generalised to the CFG, IN = intersection of predecessor OUTs, a materialisation whose register already holds the same id is deleted whole; only numeric `MOV/MOVW #imm` and `LDR .Llit*` accepted, delete only, no rewrite/insertion; refuses unresolved branches/`!`/post-index/writeback/non-lr `BX`/pc writes/keys > 1024; 95 TU / Best15 **6,937 → 6,920**, bytes **276,870 → 276,490**; 4 MOV + 13 LDR, nine units change (`hal_flash` -5, `hal_cortex`/`hal_flash_ex`/`hal_pwr`/`ll_utils` -2 each, `gpio`/`main`/`hal`/`system` -1 each), none grows, 86 units byte-identical; differential execution 3 firing fixtures 79→78/79→78/71→69 + 1 declining fixture byte-identical; S163's "35" was a linear scan ignoring CFG/branch arms, remat already eats 108; the `CC_MIN_COUNT` 5→2 route nets 0 instructions and was not enabled; **far below the 200 bar → off by default (opt-in)** (`docs/IMMREUSE.en.md`) |
| function-wide three-address value retention and numbering (S167) | Best 15 net **-204** (-2.94%) / recommended pipeline **-170** | `-fopt-3addr` function-wide pass on the value-form three-address RMIR (after `rme_dce`, before the CFG tables): class A merges wide constants/addresses of one key (non-modified-immediate `MOVI`, `LEASYMBOL/LEAFUNC/LEASTR/LEA`), renaming onto a dominator if one exists, otherwise hoisting one new def before the first instruction of the LCA block from the intersection of member dominator sets, skipping whole groups with `u > cnt+2`; class B dominating GVN on pure `ALU/ALU1/TRUNC`; remat budget = `cnt`, 12 `F.rm*` guards widened to `ADDRKEEP\|\|3ADDR`; `gvn`/`addrkeep` yield when 3addr is on; structural failure returns -1 and abandons the value form. Best 15 arm **6,937 → 6,733**, bytes **276,870 → 272,804**; 14 units change (`hal_rcc` -72, `rcc_ex` -25, `ll_utils` -17, `flash` -16, `flash_ex` -14, `exti` -13, `hal_gpio` -11, `main`/`system` -10, `pwr` -7, `gpio`/`cortex`/`pwr_ex` -3, `dma` same 1,015 count but text differs), none grows, 81 units byte-identical; function set unchanged, 45 shorter and 1 longer (`main` 17→18); threshold sweep `u<=cnt` -196 / `+1` -198 / **`+2` -204** / `+4` same; **12-switch recommended pipeline 7,172 → 7,002 (-170), 30 short of the 200 bar → off by default (opt-in)**; differential execution 3 firing 74→71/87→84/76→73 + 1 declining byte-identical; S163's 380–472 remains the S8b full-rewrite account (`docs/3ADDR.en.md`) |
| virtual-register form of the value-form IR rewrite (S168) | Best 15 net **-213** (-3.07%) / **-9** increment over 3addr | `-fopt-vregir` virtual-register pass on the value-form three-address RMIR, a superset of S167: class A use gate opened for vregir (`u > cnt+2` no longer skips whole groups); new `r3_gvn_hoist` hoists identical pure computations (`ALU` non-DIV/MOD, `ALU1`, `TRUNC`) with no dominance relation from sibling blocks to their deepest common dominator (LCA) and rewrites readers; S139 `rme_gvn`/`rme_gvn_loads` wired back in (load CSE **0 hits**); narrow-constant merging was negative and reverted (7,253/7,244/7,190); `addrkeep` yields; failure returns -1 and falls back. Best 15 arm **6,937 → 6,724**, bytes **276,870 → 272,621**; 14 units change (`hal_rcc` 867, `hal_flash` 497, -5/-4 further vs 3addr), none grows, 81 units byte-identical; stacked with `3addr+keep+coal2+immreuse` **6,688 → 6,677** (increment -11); **12-switch recommended pipeline 7,172 → 7,000 (-172), only -2 over 3addr, far below the 200 bar → off by default (opt-in)**; differential execution 4 firing 74→71/87→84/76→73/71→70 + 1 declining byte-identical; all 7 switches 6,677 / 5,625 = 1.187x, **armcc still not beaten** (`docs/VREGIR.en.md`) |
| full-coverage value-form IR rewrite (S169) | Best 15 net **-222** (-3.20%) / recommended pipeline **-201** | `-fopt-fullir` admits IRQ handlers, indirect calls (callee as args[0], parked in r12, Thumb bit set, `BLX r12`; void indirect keeps one placeholder word) and 64-bit values (pairs of 32-bit vregs: `IR_GETARG` w8 recomputes pairing via `aapcs_assign` + two `RM_PARAM`, `IR_PUSH_VAR`/`IR_STORE` w8 push/clear a pair, `IR_CALL` counts 2/1 words by argmask via `rm_call_words`/`rm_call_home`, `IR_64BINARY` constant `SHR` decomposed via `rm_const_eval` into 32-bit sequences); capacity 8x gated; 64-bit boundaries constant SHR only, no 64-bit return/float/w8 store. Best 15 arm **6,937 → 6,715 (-222, -3.20%)**, bytes **276,870 → 269,958**; 9 units change (`hal_flash` -94, `dma` -83, `hal_gpio` -13, `exti` -9, `stm32f4xx_it` -8, `cortex`/`pwr`/`rcc` -5 each, `main` text-only), none grows, 86 units byte-identical; flash functions 66→53/51→39/44→17; stacked with `vregir+3addr+keep+coal2+immreuse` 6,677 → **6,443** (-234); **12-switch recommended pipeline 7,172 → 6,971 (-201, clears the 200 bar)**; differential execution 5 firing 285→269/219→200/87→82/87→85/59→58 + 1 declining byte-identical; all 8 switches 6,443 / 5,625 = 1.145x, **armcc still not beaten** (`docs/FULLIR.en.md`) |
| mem2reg-level locals (S170) | Best 15+fullir net **-112** (-1.67%) / recommended pipeline **-76** | `-fopt-mem2reg` does only two things: when on, relax non-address-taken `volatile` local slots (`COMPLEX`/`SLOT64` still refused, peripheral volatile `IR_LOAD_IDX` and volatile globals stay in memory), and run `rme_slotize` before `rme_eligible` (negative-slot operands no longer decline whole functions); w==4 signedness relaxation tried and reverted (+40 overall, negative result). Best 15+fullir arm **6,715 → 6,603 (-112, -1.67%)**, bytes **269,958 → 266,933**; 10 units change (`hal_gpio` -21, `hal_rcc` -18, `pwr_ex` -18, `rcc_ex` -12, `main`/`hal_msp` -11, `gpio` -9, `pwr` -8, `flash_ex` -3, `dma` -1), none grows, 85 units byte-identical; switch alone 6,866 (-71), recommended pipeline 6,895 (-76), best stack 6,443 → **6,340 (-103)**; rmemit 211/212 (only 64-bit `HAL_RCC_GetSysClockFreq` declined), 8 addr-taken slots left; **below the 200 bar → off by default (opt-in)**; differential execution 4 firing 70→59/83→82/72→68/118→115 + 1 declining byte-identical; best stack 6,340 / 5,625 = **1.127x**, **armcc still not beaten** (`docs/MEM2REG.en.md`) |
| cross-call global-base / wide-constant residency (S171) | Best 15 net **-90** (-1.30%) / Best 15+fullir+mem2reg **-112** (-1.70%) / recommended pipeline **-53** | `-fopt-basekeep` value-form `ark_rmemit_function` pass: on non-leaf functions with `RM_CALL`, single-definition candidates (wide `MOVI`, `LEASYMBOL`/`LEAFUNC`/`LEASTR`) are grouped by key, cost `oldsum` (`reg>=0: mat`; `spill==-2: uc*mat`; `spill>=0: mat+1+uc`) against `mat+add` (`add` charges the per-use `MOV` for call arguments/returns); positive-gain groups descending take only r4-r11 slots unused in both `rme_used_mask` and `g_gb_slot` (no eviction), definitions become NOPs and one materialisation runs after the prologue PUSH, at most 16 groups; found and scoped-fixed `cp_ins op[4][40]` truncating 10-register PUSH/POP lists (47 chars, losing `pc`, deleting the early-exit `MOV r0,#1` in `HAL_RCC_OscConfig`), widened to `op[4][96]` with `cp_parse` at 95 only when `enable_opt_basekeep && g_bk_longlist`, switch-off/non-matching byte-identical (latent miscompile not fixed globally); Best 15 **6,937 → 6,847 (-90)**, bytes **276,870 → 275,590**; Best 15+fullir+mem2reg **6,603 → 6,491 (-112, -1.70%)**, bytes **266,933 → 265,241**; 12-switch recommended pipeline **7,172 → 7,119 (-53)**; best stack 6,340 → 6,340 (0, byte-identical); changed units 11/12/10/0, growing units 0; differential execution 2 firing 175→162, 187→166 + 1 declining byte-identical; **below the 200 bar → off by default (opt-in)**; best stack 6,340 / 5,625 = **1.127x**, **armcc still not beaten** (`docs/BASEKEEP.en.md`) |
The conclusion is unchanged: **armcc is not beaten yet** (best arm 6,340 / 5,625 = **1.127x**, S170 all 8 switches + `-fopt-mem2reg` `vregir+3addr+keep+coal2+immreuse+fullir+mem2reg`; S171 `-fopt-basekeep` does not fire on that stack; opt-in; recommended pipeline 7,119 / 5,625 = 1.266x; best single pair `-fopt-fullir -fopt-mem2reg -fopt-basekeep` 6,491 = 1.154x).
