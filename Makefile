CC      ?= gcc
# Python is only used by the gate scripts under tests/.  Override with
# `make PYTHON=/path/to/python test` if the interpreter is not on PATH.
PYTHON  ?= python
CFLAGS  ?= -Wall -Wextra -O2 -std=c99 -Wno-unused-parameter -Wno-unused-but-set-variable -Wno-unused-variable -Wno-unused-function -Iinclude
LDFLAGS ?=

SRC_CORE := $(wildcard src/*.c)
SRC_BE   := $(wildcard src/backend/*/*.c) src/backend/registry.c
SRC_HOST := port/host/flash_fs_host.c port/host/platform_host.c port/host/debug_host.c
SRC      := $(SRC_CORE) $(SRC_BE) $(SRC_HOST)

ifeq ($(OS),Windows_NT)
ARKCC := arkcc.exe
RM    := del /Q
NULLDEV := nul
EXE   := .exe
else
ARKCC := arkcc
RM    := rm -f
NULLDEV := /dev/null
EXE   :=
endif

.PHONY: all clean test test-arm test-c test-stdlib test-install test-x86 test-x86-64 \
        test-x86-64-selfhost test-riscv test-reloc-text test-memlint \
        test-enumcheck test-cvmember test-pipeline test-unusedresult test-mir \
        test-loop test-modern test-atomic test-ipo test-constglobal \
        test-objir test-partiallink test-deadinline test-softfloat test-tailmerge \
        test-tailcall test-divconst test-xblock test-sizeweight \
        test-inline test-vstack test-addr test-strength test-cbz test-branch \
        test-imm test-peep test-cbranch test-copyprop test-live test-movimm test-pair \
        test-spill test-ldhoist test-stackframe test-deadins test-userasm \
        test-prop test-deadpush test-cmat test-slotreg test-opalloc test-boolmat \
        test-exit test-bitmask test-ladder test-regbirth test-chainfold \
        test-movtpair test-pushpop test-addrfold \
        test-remat \
        test-voldmb test-volmem test-constcond \
        test-litpool test-coalesce test-option test-regdef test-linkage install \
        stm32 stm32-check

all: $(ARKCC)

$(ARKCC): $(SRC) $(wildcard include/*.h)
# Headers are prerequisites too: a header-only change (a size macro, a
# profile default) used to leave the old binary in place, and 'make' said
# "Nothing to be done" while the source tree said otherwise.
	$(CC) $(CFLAGS) $(SRC) -o $(ARKCC) $(LDFLAGS)

# Every backend gets at least an emit smoke test here, so a change that breaks
# one target cannot hide behind the others' gates.  The symbolic targets
# (stdlib / install / reloc-text / x86-64) execute code and memlint checks the
# diagnostics the compiler prints; those are what actually say "this works",
# the rest only say "this still compiles".
test: test-arm test-c test-x86 test-riscv test-stdlib test-install test-reloc-text test-x86-64 test-memlint test-enumcheck test-cvmember test-pipeline test-unusedresult test-mir test-loop test-modern test-atomic test-ipo test-constglobal test-objir test-partiallink test-deadinline test-strinit test-layout test-complit test-knr test-bitfield test-dblprec test-floatlit test-softfloat test-arm-exec test-buffers test-ppmark test-srcmap test-tailmerge test-tailcall test-divconst test-xblock test-sizeweight test-inline test-vstack test-addr test-strength test-cbz test-branch test-imm test-peep test-cbranch test-copyprop test-cmat test-slotreg test-opalloc test-live test-spill test-ldhoist test-pair test-stackframe test-deadins test-userasm test-movimm test-litpool test-coalesce test-voldmb test-volmem test-constcond test-boolmat test-exit test-bitmask test-ladder test-regbirth test-chainfold test-brclean test-bittest test-boolfold test-addrkeep test-gvn test-gbase test-ubfx test-arghint test-framelea test-widepool test-logbranch test-orphanframe test-deadblk test-movtpair test-pushpop test-objects test-addrfold test-remat test-vregemit test-alloc test-option test-rstack test-subpostinc test-crop test-vemit test-rmemit test-ssaemit test-bot2 test-isel2 test-rmir test-regdef test-fullopt test-linkage test-optcombo test-split test-keep test-coal2 test-immreuse test-3addr test-vregir test-fullir test-mem2reg test-basekeep test-poolreload test-cmpbase test-poolshare test-litnarrow test-lowtmp test-boolbr test-reg16 test-reg16b test-cmphoist test-epimerge test-latefold test-widthfold test-bytefold test-slimfold test-deepfold test-dupfold test-thinfold test-microfold test-guardfold test-guardarm test-slimarm test-tailfold test-lastfold test-trimfold test-inline1 test-deadload test-reload test-opreset test-o2preset test-chainpred test-tidy

test-arm: $(ARKCC)
	./$(ARKCC) examples/hello.c -target arm -S -o $(NULLDEV)
	./$(ARKCC) examples/arith.c -target arm -S -o $(NULLDEV)
	./$(ARKCC) examples/func.c  -target arm -S -o $(NULLDEV)

test-c: $(ARKCC)
	./$(ARKCC) examples/hello.c -target c -o hello.gen.c
	./$(ARKCC) examples/arith.c -target c -o arith.gen.c
	./$(ARKCC) examples/func.c  -target c -o func.gen.c

# Gate for --reloc-text: two objects, linked 0x1C070000 away from the base they
# were compiled against, must end up with their string literals pointing at
# themselves -- and with the flag off, at the old (wrong) address.  The second
# object is the point: a global delta passes object #0 and fails object #1.
test-reloc-text: $(ARKCC)
	$(PYTHON) tests/run_reloc_text_tests.py ./$(ARKCC)

# Gate for --warn-mem: the two shapes the pass claims to see must be reported on
# the right line, the legal twin of each must be silent, and a build with
# -DARKCC_FEATURE_MEMLINT=0 must refuse the option instead of ignoring it.
test-memlint: $(ARKCC)
	$(PYTHON) tests/run_memlint_tests.py ./$(ARKCC)

test-enumcheck: $(ARKCC)
	$(PYTHON) tests/run_enumcheck_tests.py ./$(ARKCC)

test-cvmember: $(ARKCC)
	$(PYTHON) tests/run_cvmember_tests.py ./$(ARKCC)

# The emitted listing is a text artefact with two promises the internal object
# path cannot check: a file-scope `static` function is not a link symbol (two
# units that use the same header collided at link), and the text is accepted by
# a real assembler (`@` header comment, `.syntax unified` for the IT blocks).
test-linkage: $(ARKCC)
	$(PYTHON) tests/run_linkage_tests.py ./$(ARKCC)

test-pipeline: $(ARKCC)
	$(PYTHON) tests/run_pipeline_tests.py --arkcc ./$(ARKCC)

# Gate for the recommended full pipeline (S109): the 40-switch text pipeline
# plus -fopt-logbranch and -fopt-isel2 must compose -- byte-identical with both
# off, the four pinned totals, eleven TUs shorter and none longer, the same
# answer from all four arms, and each switch still refused by name.
test-fullopt: $(ARKCC)
	$(PYTHON) tests/run_fullopt_tests.py --arkcc ./$(ARKCC)

# Gate for --warn-unused-result: an annotated call used as a statement warns on
# the call's line, the (void) cast and every value-consuming shape stay silent,
# a call through a pointer is silent, and a build without the feature refuses
# the option instead of pretending to check.
test-unusedresult: $(ARKCC)
	$(PYTHON) tests/run_unusedresult_tests.py ./$(ARKCC)

# Gate for the MIR checks (--warn-unreachable / --warn-unused-static /
# --warn-recursion): every reported shape is located by anchor, every legal
# twin is silent, the image is byte-identical with the checks on and off
# (they are lint, not optimisation), the graph builder re-verifies its own
# invariants on the case sources, and a build without the feature refuses the
# options instead of pretending to analyse control flow.
test-mir: $(ARKCC)
	$(PYTHON) tests/run_mir_tests.py ./$(ARKCC)

# Gate for --licm / --unroll: the invariant really moves out of the loop and
# the counted loop really disappears, both programs still compute the same
# answer on the ARM emulator, both switches off are byte-identical to a build
# without the passes, and a build with the features cropped refuses the
# options instead of pretending to optimise.
test-loop: $(ARKCC)
	$(PYTHON) tests/run_loop_tests.py ./$(ARKCC)

# Gate for --tailmerge: on/off byte identity, negative shapes that must not
# merge, the same program still running to the same result through the ARM
# executor, the byte account (merged image strictly smaller), and the trimmed
# build refusing the option instead of pretending to optimise.
test-tailmerge: $(ARKCC)
	$(PYTHON) tests/run_tailmerge_tests.py ./$(ARKCC)

# Gate for --tailcall: the convertible shapes must branch instead of calling,
# the refused shapes must come out untouched, the same program must return the
# same value through the ARM executor, the pass must be off by default, and a
# cropped build (-DARKCC_FEATURE_TAILCALL=0) must refuse the option by name
# instead of silently ignoring it.
test-tailcall: $(ARKCC)
	$(PYTHON) tests/run_tailcall_tests.py ./$(ARKCC)

# Gate for --divconst: every constant divide must lose its SDIV/UDIV and
# gain the documented sequence, the refused constants must stay byte-identical,
# a table of dividends must agree three ways (switch off / switch on / exact
# Python model) on the ARM executor, --reg-top and --tailcall must not disturb
# it, the pass must be off by default, and a cropped build
# (-DARKCC_FEATURE_DIVCONST=0) must refuse the option by name.
test-divconst: $(ARKCC)
	$(PYTHON) tests/run_divconst_tests.py ./$(ARKCC)

# Gate for --xblock (whole-block cross-jump): the repeated body must survive
# once with every other copy branching to it, every refused shape (conditional
# branch with two fall-throughs, identical bodies leaving to different blocks,
# a body below the length floor, inline asm) must stay byte-identical, the same
# program must return the same value through the ARM executor, the pass must be
# off by default, and a cropped build (-DARKCC_FEATURE_XBLOCK=0) must refuse
# the option by name.
test-xblock: $(ARKCC)
	$(PYTHON) tests/run_xblock_tests.py ./$(ARKCC)

# Gate for --size-weight (0..9, 5 = the 0.9.0 constants): the four threshold
# tables, the "weight 5 and no flag are byte-identical" account over the corpus,
# each threshold reaching real code at 0/5/9, every malformed value refused
# without writing an object, the ini key in both spellings, the same return
# value through the ARM executor, and a cropped build (the four pass macros at
# 0) that refuses the option by name and prints no weight table at all.
test-sizeweight: $(ARKCC)
	$(PYTHON) tests/run_sizeweight_tests.py ./$(ARKCC)

# Gate for inlining functions that take parameters (0.9.1): a small
# parameterised callee is expanded at -O2 and not with --no_autoinline,
# the size rule still refuses it at --size-weight=9, __forceinline still
# bypasses that rule, two-word parameters (long long / double / 5..8-byte
# structs) are copied word-accurately, the refused shapes (>8-byte struct
# by address, five parameters, recursion, "...") keep their calls, the C
# and x86-64 targets keep theirs too, the same program returns the same
# value on the ARM executor, and a cropped build
# (-DARKCC_FEATURE_OPT_INLINE=0) refuses --autoinline by name.
test-inline: $(ARKCC)
	$(PYTHON) tests/run_inline_tests.py ./$(ARKCC)

# Gate for -fopt-vstack: with the flag off the object must be byte-identical to
# the default build; with it on the pushed/popped values must stay in r5/r7,
# no rewritten function may still contain a lone PUSH/POP pair, the image must
# never grow, and the ARM executor must return the same value from the plain,
# the vstack and the vstack+regalloc builds.  A cropped build
# (-DARKCC_FEATURE_OPT_VSTACK=0) refuses the flag by name.
test-vstack: $(ARKCC)
	$(PYTHON) tests/run_vstack_tests.py ./$(ARKCC)

# Gate for -fopt-addr: OFF IS OFF (byte-identical without the flag), the fold
# really happens (instruction count down, index forms appear, no foldable pair
# left behind, image never bigger than the no-flag baseline), every rewritten
# operand is a form the assembler accepts, all four arms compute the same
# answer in the emulator, and a cropped build refuses the flag by name.
test-addr: $(ARKCC)
	$(PYTHON) tests/run_addr_tests.py ./$(ARKCC)

# Gate for -fopt-strength: OFF IS OFF (byte-identical without the flag), a
# multiply by a power of two becomes a left shift (instruction count down,
# MUL count down to the few odd constants, the new "LSL r1, r1, #n" index form
# appears, no foldable PUSH #2^k + MUL pair left behind), a multiply by 3 or 5
# keeps its MUL and costs nothing, the image never grows, the flag still pays
# on top of -fopt-vstack -fopt-addr, and all five arms compute the same answer
# in the emulator.  A cropped build (-DARKCC_FEATURE_OPT_STRENGTH=0) refuses
# the flag by name while still compiling the same program without it.
test-strength: $(ARKCC)
	$(PYTHON) tests/run_strength_tests.py ./$(ARKCC)
# Gate for -fopt-cbz: OFF IS OFF (byte-identical without the flag), `CMP rn,
# #0` + `BEQ/CBNZ` collapses into one CBZ/CBNZ only when the flags are provably
# dead, the CMP+branch pairs are consumed, instruction count drops, the image
# never grows, the pass still pays on top of -fopt-vstack -fopt-addr and runs
# after them, an out-of-range body (upper bound > 64 bytes) is left untouched,
# and all five arms compute the same answer in the emulator.  A cropped build
# (-DARKCC_FEATURE_OPT_CBZ=0) refuses the flag by name while still compiling
# the same program without it.
test-cbz: $(ARKCC)
	$(PYTHON) tests/run_cbz_tests.py ./$(ARKCC)
# Gate for -fopt-branch: OFF IS OFF (byte-identical without the flag), a
# branch that fits the 16-bit range becomes 2 bytes while one that does not
# keeps its 4-byte form, instruction count is unchanged (this is a width
# change, not a rewrite), the image never grows, the pass still pays on top
# of -fopt-vstack/-fopt-addr, alignment-sensitive spans are refused, and all
# five arms compute the same answer in the emulator.  A cropped build
# (-DARKCC_FEATURE_OPT_BRANCH=0) refuses the flag by name.
test-branch: $(ARKCC)
	$(PYTHON) tests/run_branch_tests.py ./$(ARKCC)

# Gate for -fopt-imm: a constant operand pushed by IR_PUSH_INT and consumed by
# the next IR_BINARY is folded into the instruction's immediate field, so the
# value never travels through the value stack.  The gate checks OFF IS OFF
# (byte-identical without the flag), that the immediate really appears and the
# `MOV r0, #k` really disappears, that all four arms compute the same answer in
# the emulator, that a constant the encoding cannot carry (AND 0x12345678,
# ADD 70000, MUL 5, DIV 3) falls back byte-identically and never leaves the
# "; imm fold inconsistent" marker, the combination with --reg-top still works,
# and a cropped build (-DARKCC_FEATURE_OPT_IMM=0) refuses the flag by name.
test-imm: $(ARKCC)
	$(PYTHON) tests/run_imm_tests.py ./$(ARKCC)
# Gate for -fopt-peep: register copies that travel through the value stack are
# removed (PUSH {rX} ... POP {rY} -> MOV rY, rX, and a store followed by a
# reload of the same pool slot keeps only the store).  The gate checks OFF IS
# OFF, that the copy pairs really go to zero, that instruction count and image
# size shrink, that all four arms compute the same answer in the emulator, that
# labels are preserved, and that a cropped build (-DARKCC_FEATURE_OPT_PEEP=0)
# refuses the flag by name.
test-peep: $(ARKCC)
	$(PYTHON) tests/run_peep_tests.py ./$(ARKCC)
# Gate for a bare pass composition (S133): `-fopt-peep` together with
# `-fopt-vreg` must behave the same as it does inside the full set.  Two defects
# lived exactly here -- a load that -fopt-peep elided was elided again by
# -fopt-vreg, which then looked for the barrier one line past the last renamed
# line and missed the argument push behind the trailing `.loc`; and -fopt-peep's
# "ADD rD, r6, #0 -> MOV rD, r6" hid the frame-base address, so an address-taken
# local at offset 0 was promoted while a callee still read its frame home.  The
# gate checks OFF IS OFF, the right answer on the bare composition (11 instead
# of 36, and 3 instead of 46, before the fix), each pass alone, the full and the
# density sets, and a cropped build refusing both flags by name.
test-optcombo: $(ARKCC)
	$(PYTHON) tests/run_optcombo_tests.py ./$(ARKCC)
# Gate for -fopt-cbranch: a comparison whose only consumer is the very next
# conditional jump is branched on directly instead of being materialised as 0/1
# and compared again.  The gate checks OFF IS OFF, that ITE materialisations and
# the redundant "CMP r0, #0" disappear, that instruction count and image size
# shrink while the label set is untouched, that a comparison stored in a
# variable keeps its materialisation, that all four arms compute the expected
# answer in the emulator, that the unsigned and the large-immediate shapes take
# the right path, and that a cropped build (-DARKCC_FEATURE_OPT_CBRANCH=0)
# refuses the flag by name.
test-cbranch: $(ARKCC)
	$(PYTHON) tests/run_cbranch_tests.py ./$(ARKCC)
# Gate for -fopt-copyprop: the IAR "ECT" copy rules reduced to the two that
# are safe without liveness -- a dead register copy inside one straight-line
# block, and a copy forwarded into its only consumer.  The gate checks OFF IS
# OFF, that the four unread barrier arguments vanish while the barriers stay,
# that both pool copies in the fuse fixture fold into their ADD, that a
# control fixture full of *read* copies is left byte-identical (anti-over-
# deletion), that instruction counts and image sizes drop by exactly the
# expected amount, that labels survive, that all three fixtures return the
# Python answer in the emulator, and that a cropped build
# (-DARKCC_FEATURE_OPT_COPYPROP=0) refuses the flag by name.
test-copyprop: $(ARKCC)
	$(PYTHON) tests/run_copyprop_tests.py ./$(ARKCC)

# Gate for the liveness pass: a control-flow graph plus in/out sets per basic
# block, on top of which four rules fire -- dead copies (L1), copies folded into
# a consumer (L2), a staged zero index dropped from an addressing mode (L3), and
# an address materialised straight into its destination (L4).  Each rule owns a
# fixture and must change exactly the lines it claims: instruction deltas, copy
# counts, indexed/plain load counts and label counts are all pinned.  A control
# fixture built around `MOV r0, r5 / LSL r0, r7` -- where the two-operand ALU
# form reads its own destination -- must come out byte-identical, which is the
# anti-over-deletion half.  A cropped build (-DARKCC_FEATURE_OPT_LIVE=0) refuses
# the flag by name (C3900U) and still compiles without it.
# Gate for -fopt-spill: cross-block `PUSH {rX}` / `POP {rX}` round trips are
# deleted once every path out of the push reaches a pop of the same register
# without writing it in between.  OFF IS OFF (byte-identical without the flag),
# the diamond really loses lines and gains none (and every removed line is a
# PUSH/POP), the image never grows, and the two shapes a naive "delete any
# PUSH before a POP" pass gets wrong are byte-identical: a pushed register that
# is written before the pop, and a pop into a different register (a function
# pointer call's `POP {ip}`).  Every fixture returns the Python answer on the
# emulator in the off and on arms, and a cropped build
# (-DARKCC_FEATURE_OPT_SPILL=0) refuses the flag by name (C3900U).
test-spill: $(ARKCC)
	$(PYTHON) tests/run_spill_tests.py ./$(ARKCC)

# Gate for -fopt-ldhoist (S12-1): a reload of the same [Rb,#imm] further down
# one straight chain is deleted by keeping the first value in a register the
# function never names.  The fixtures are inline assembly, because the seven
# frozen rules are narrow enough that arkcc's own code generation cannot build
# a qualifying function out of C.  The gate pins OFF IS OFF, that the two loads
# collapse to one on the register the compares read, that the frame save and
# every return restore are widened by exactly the same set without breaking
# 8-byte alignment, that a store / a call / a two-predecessor label between the
# loads and any plain C leave the text byte-identical, and that a cropped build
# (-DARKCC_FEATURE_OPT_LDHOIST=0) refuses the flag by name (C3900U).
test-ldhoist: $(ARKCC)
	$(PYTHON) tests/run_ldhoist_tests.py ./$(ARKCC)

# Gate for -fopt-stackframe (S13): the two halves of a frame that the address
# of a local forced into existence -- `MOV rX, sp / SUB sp, sp, #N` and the
# matching `ADD sp, sp, #N`/`MOV sp, rX` -- are deleted when nothing inside the
# window touches sp or keeps rX as a live base, and the surviving memory
# operands are rewritten from [rX,#k] to [sp,#k].  The gate re-derives every
# deletion from the unoptimised text, checks the alignment invariant (an odd
# PUSH count without a compensating SUB4), and runs both arms on unicorn.
test-stackframe: $(ARKCC)
	$(PYTHON) tests/run_stackframe_tests.py ./$(ARKCC)

# Gate for -fopt-deadins (S13, V-4 slice 1): a register write or a compare
# that no *reachable path* reads before the next write of it is removed.  The
# gate does not trust the pass: tests/di_oracle.py re-derives the instruction
# tables and the liveness equations from the Thumb encodings and proves every
# removed line dead -- first on hand-written assembly with known answers, then
# on one real file, then on every corpus translation unit (160 deletions).  It
# also requires that the pass never adds a line, that a function holding user
# assembly is left byte-identical, and that the flag is off by default.
test-deadins: $(ARKCC)
	$(PYTHON) tests/run_deadins_tests.py ./$(ARKCC)

# Gate for the user-assembly exemption: `__asm` is emitted as plain text, so
# a text pass cannot tell a user line from one it emitted itself (two of them
# were measured deleting user lines outright -- docs/EXPR_MODEL.md S15.6), and
# a function that holds any `__asm` is therefore skipped by the whole text
# pipeline.  The gate applies every pass flag on its own and requires the
# assembly-bearing function to stay byte-identical, requires the same with all
# flags at once, and requires a second function in the same file with no
# assembly to still get shorter -- so the exemption is per function, not a
# global switch-off.
test-userasm: $(ARKCC)
	$(PYTHON) tests/run_userasm_tests.py ./$(ARKCC)

# Gate for -fopt-ladderload / -fopt-ladderstage (S15): a compare ladder
# (the shape a ternary chain over `(uint32_t)x->Instance` lowers to) is
# rewritten locally -- a reload the ladder never invalidates and a staging
# copy the taken arm overwrites are deleted.  The gate re-derives every
# removed line with its own scan, requires the two untouched translation
# units to stay byte-identical, and executes the ladder (unicorn) in all
# four arms over 20 Instance inputs, plus a sabotaged copy to prove the
# harness can see a wrong deletion.
test-ladder: $(ARKCC)
	$(PYTHON) tests/run_ladder_tests.py ./$(ARKCC)

# Gate for -fopt-birthdest / -fopt-basefold (S16): a result that is born in
# r0 and then copied is renamed into its destination, and the base of a single
# access is folded into the address.  The gate pins OFF IS OFF over all 95
# translation units, that the A arm changes exactly 158 sites and the B arm
# exactly 17 (and only those shapes), that tests/rb_oracle.py -- an independent
# re-implementation of the two rules -- reproduces all 285 non-off texts byte
# for byte and re-proves every deleted anchor dead, that every refused
# candidate is still there for a re-derivable reason, that a fixture exercising
# both shapes returns the same value and the same RAM snapshot in all four arms
# while a sabotaged copy does not, and that a cropped build
# (-DARKCC_FEATURE_OPT_REGBIRTH=0) refuses both flags by name (C3900U).
test-regbirth: $(ARKCC)
	$(PYTHON) tests/run_regbirth_tests.py ./$(ARKCC)

# Gate for -fopt-chainfold (S17): when two or more adjacent comparison
# layers compare the same register against the same value and both land on
# the same join, every layer but the last becomes `BEQ <hit>` and the hit
# label is put in front of the last `MOV`.  The gate pins OFF IS OFF over
# all 95 translation units, that the only changed lines are the
# `BNE`/`MOV`/`B` -> `BEQ` triples and the inserted labels (175 rewrites,
# 60 labels, -350 instructions = -3.44%), that tests/cf_oracle.py -- an
# independent re-implementation -- reproduces all 95 folded texts byte for
# byte and re-proves every run, that every refused layer is re-derived and
# left untouched, that a fixture with a four-layer run returns the same
# value and RAM snapshot in both arms while a copy whose first layer loses
# its value does not, and that a cropped build
# (-DARKCC_FEATURE_OPT_CHAINFOLD=0) refuses the flag by name (C3900U).
test-chainfold: $(ARKCC)
	$(PYTHON) tests/run_chainfold_tests.py ./$(ARKCC)

# Gate for -fopt-boolfold (S121): the value form materialises `t ? 1 : 0`
# into two blocks and then tests the merged value.  The pass folds
# `u = t ? 1 : 0; if (u)` into `if (t)` by retargeting the test branch and
# emptying both arms and the join; nothing is added to the text.  The gate
# pins OFF IS OFF on the 95-unit corpus, the pinned -93 instruction drop in
# exactly three units, that no unit else changes and no branch is left
# dangling, must-trigger and must-not fixtures (a second reader of `u`, arms
# of 2/0, a second inversion) with emulator values, and that a build cropped
# with -DARKCC_FEATURE_OPT_BOOLFOLD=0 refuses the flag by name (C3900U).
test-boolfold: $(ARKCC)
	$(PYTHON) tests/run_boolfold_tests.py ./$(ARKCC)

# Gate for -fopt-addrkeep (S138): the value form merges repeated address
# materialisations (wide RM_MOVI constants and the RM_LEA family) of one
# function onto the first definition whenever it dominates the later one, and
# lets the linear scan decide whether the merged value keeps a register -- a
# value that loses it is rebuilt at its uses with no stack word.  The gate pins
# OFF IS OFF on the 95-unit corpus, the pinned -151 instruction drop in exactly
# twelve units, that no unit grows, dominance fixtures with emulator values,
# and that a build cropped with -DARKCC_FEATURE_OPT_ADDRKEEP=0 refuses the flag
# by name (C3900U).
test-addrkeep: $(ARKCC)
	$(PYTHON) tests/run_addrkeep_tests.py ./$(ARKCC)

# Gate for -fopt-gvn (S139): value-form common-subexpression and load
# redundancy elimination -- see docs/GVN.md.  Pins OFF IS OFF on the 95-unit
# corpus, the pinned -2 instruction net in exactly four units, dominance and
# volatile-load fixtures, and the cropped-out refusal.
test-gvn: $(ARKCC)
	$(PYTHON) tests/run_gvn_tests.py ./$(ARKCC)

# Gate for -fopt-gbase (S141): the value form keeps one data-section base in a
# callee-saved pool register across calls and reaches the window's globals by a
# 12-bit offset -- see docs/GBASE.md.  Pins OFF IS OFF on the 95-unit corpus,
# the pinned instruction net, the fixtures that must NOT fire (a leaf, and a
# window pushed past 4 KiB) and the cropped-out refusal.
test-gbase: $(ARKCC)
	$(PYTHON) tests/run_gbase_tests.py ./$(ARKCC)
# Gate for -fopt-ubfx (S142): `(x & M) >> n`, an AND that keeps a contiguous
# run of bits and a logical shift that brings it to bit 0, becomes one UBFX
# -- see docs/UBFX.md.  Pins OFF IS OFF on the 95-unit corpus, the pinned
# instruction net, the mask that must NOT fuse (bits below n not clear) and
# the cropped-out refusal.
test-ubfx: $(ARKCC)
	$(PYTHON) tests/run_ubfx_tests.py ./$(ARKCC)
# Gate for -fopt-arghint (S143): the allocator honours where the ABI already
# puts a value -- an incoming argument's own register, an outgoing argument
# that dies at its call -- and the interval widening stops at a block end
# unless the value is live out -- see docs/ARGHINT.md.  Pins OFF IS OFF on the
# 95-unit corpus, the pinned instruction net, the fixtures that must NOT move
# and the cropped-out refusal.
test-arghint: $(ARKCC)
	$(PYTHON) tests/run_arghint_tests.py ./$(ARKCC)
# Gate for S144: a taken frame address (RM_LEA) keeps the value form's frame
# instead of letting S88's footprint shrink collapse it to nothing -- see
# docs/FRAMELEA.md.
test-framelea: $(ARKCC)
	$(PYTHON) tests/run_framelea_tests.py ./$(ARKCC)
# Gate for S145: -fopt-widepool puts r2/r3 in the non-leaf value pool when the
# allocation needs no scratch -- see docs/WIDEPOOL.md.
test-widepool: $(ARKCC)
	$(PYTHON) tests/run_widepool_tests.py ./$(ARKCC)

# Gate for value-form register splitting (S149): -fopt-split keeps the
# per-block live extents and lets a phi's join value share its source's
# register where the two never want it at the same instruction.
test-split: $(ARKCC)
	$(PYTHON) tests/run_split_tests.py ./$(ARKCC)

# Gate for text-level dead block deletion (S84): -fopt-deadblk rebuilds the
# control-flow graph on the final text and deletes the arms no path from the
# entry reaches -- see docs/EXPR_MODEL.md section 84.
test-deadblk: $(ARKCC)
	$(PYTHON) tests/run_deadblk_tests.py ./$(ARKCC)

# Gate for text-level branch-to-next deletion (S85): -fopt-brclean deletes a
# B/Bcc whose target label is the first thing after the branch, so the branch
# is a no-op -- see docs/EXPR_MODEL.md section 85.
test-brclean: $(ARKCC)
	$(PYTHON) tests/run_brclean_tests.py ./$(ARKCC)

# Gate for bit-test fusion (S96): -fopt-bittest rewrites
# `AND rX, rY, #M` + `CMP rX, #0|#M` + `BEQ/BNE` as `ANDS rX, rY, #M` plus the
# branch, but only for a single-bit mask and only where an independent oracle
# in tests/bt_oracle.py says so -- see docs/EXPR_MODEL.md section 96.
test-bittest: $(ARKCC)
	$(PYTHON) tests/run_bittest_tests.py ./$(ARKCC)

# Gate for the logical-branch lowering (S105): -fopt-logbranch seeds a branch
# straight from the operands of "&&", "||" and "!" instead of materialising a
# 0/1 value with ITE/MOVcc and testing it again -- see docs/EXPR_MODEL.md
# section 105.  Off by default; off is byte-identical.
test-logbranch: $(ARKCC)
	$(PYTHON) tests/run_logbranch_tests.py ./$(ARKCC)

# Gate for orphan stack-frame removal (S86): -fopt-stackframe re-makes the
# S13 Q-type decision on the final text, so a frame that the later text
# passes left with nothing addressing it loses its SUB sp/ADD sp pair --
# see docs/EXPR_MODEL.md section 86.
test-orphanframe: $(ARKCC)
	$(PYTHON) tests/run_orphanframe_tests.py ./$(ARKCC)

# Gate for the MOVW/MOVT pairing fix (S18): `-fopt-birthdest` may only
# rename a result whose single instruction writes the whole destination,
# and `MOVT` writes the high half only -- renaming it and deleting the
# copy left the destination holding half a constant (m7.c: 192 instead of
# 134).  The gate pins that the fix costs no rename on the corpus (10,172
# insns with the switch, 10,330 without, a difference of the 158 sites S16
# attributed to it), that all 102 adjacent MOVW/MOVT pairs of the corpus
# agree on their register, that a scanner self-test sees a rewritten MOVT,
# that the fixture's pair is byte-identical to the arm without the switch
# and returns the value the C source says in both arms, and that a cropped
# build (-DARKCC_FEATURE_OPT_REGBIRTH=0) refuses both switches by name.
test-movtpair: $(ARKCC)
	$(PYTHON) tests/run_movtpair_tests.py ./$(ARKCC)

# Gate for -fopt-pushpop (S19-a): a value that the expression walker parks on
# the stack because it ran out of registers and reads back a few instructions
# later is not parked at all.  The gate pins OFF IS OFF, that an independent
# second implementation of the rule (tests/pp_oracle.py) rewrites all 95
# translations of the corpus byte for byte (10,106 -> 10,061 instructions,
# 371,771 -> 371,358 B, 33 sites: 12 pairs deleted, 21 re-materialised), that
# every site re-proves from the switch-on text, that the single-register PUSH
# census (202 -> 169) and every refusal reason are pinned -- including
# `pool_behind`, an `LDR (literal)` whose pool word sits at or before the POP
# and therefore cannot be re-materialised as a Thumb-2 literal load (S70) --
# that the switch-on corpus also assembles to objects (27,962 bytes of code in
# 18 units), that the executed fixture returns the same value and leaves the
# same peripheral snapshot in both arms, and that a cropped build
# (-DARKCC_FEATURE_OPT_PUSHPOP=0) refuses the flag by name (C3900U).
test-pushpop: $(ARKCC)
	$(PYTHON) tests/run_pushpop_tests.py ./$(ARKCC)

# Gate for "the text assembles" (S70): every other gate compares `-S` text, so
# a line the assembler rejects is invisible to all of them.  This one compiles
# all 95 corpus translation units with the full optimisation stack
# (-fopt-chainfold -fopt-pushpop -fopt-remat) to objects, insists every one
# produces an ARKOBJ2 object, and pins the code-section bytes per unit
# (18 code-bearing units, 26,658 bytes; the other 77 are header-only).  It is
# the counter-check for the backward literal-pool load S70 fixed.
test-objects: $(ARKCC)
	$(PYTHON) tests/run_object_tests.py ./$(ARKCC)

test-addrfold: $(ARKCC)
	$(PYTHON) tests/run_addrfold_tests.py ./$(ARKCC)

# S21 same-value re-materialisation: two identical constant materialisations
# along one straight line, nothing writing the register in between, keep one.
# The gate pins byte-identical switch-off text on two baselines, an independent
# oracle over both arms (115 sites, 53 MOV / 62 pool LDR), a per-site re-proof,
# six refusals and two acceptances, one executed fixture, and a cropped build
# (-DARKCC_FEATURE_OPT_REMAT=0) refusing the flag by name (C3900U).
test-remat: $(ARKCC)
	$(PYTHON) tests/run_remat_tests.py ./$(ARKCC)

# V-5-a virtual-register emission path: routed leaf integer functions are
# evaluated in virtual registers instead of the in-memory value stack, and the
# text still runs through the 33 passes.  The gate pins OFF IS OFF byte for
# byte on the whole corpus, that a routed function is never longer than its
# old-path text, per-arm same values in the emulator, that the must-refuse
# fixtures (asm / VLA / long long / float / variadic / address-taken frame)
# fall back and stay byte-identical, that inside a mixed TU only routed
# function bodies differ, and that a cropped build
# (-DARKCC_FEATURE_VREGEMIT=0) refuses the flag by name (C3900U).
test-vregemit: $(ARKCC)
	$(PYTHON) tests/run_vregemit_tests.py ./$(ARKCC)

test-alloc: $(ARKCC)
	$(PYTHON) tests/run_alloc_tests.py ./$(ARKCC)

# Gate for the depth-2 expression stack (-fopt-rstack): OFF IS OFF twice, the
# corpus on the --reg-top arm drops 16,245 -> 15,901 with exactly four units
# growing by at most +3, the instrumented site counter matches the pairs it
# saves, the two arms agree under unicorn (including the three-operand
# register shift the internal assembler used to mis-encode), and a cropped
# build (-DARKCC_FEATURE_OPT_RSTACK=0) refuses the flag by name.
test-rstack: $(ARKCC)
	$(PYTHON) tests/run_rstack_tests.py ./$(ARKCC)

# Gate for the subscript post-increment defect: eleven shapes are run on the
# raw emitter, the S16 line, the --reg-top arm and the four-switch set that
# reproduced it, so `OUT[i++]` after an earlier subscript store can never
# take the post-increment value again; the pass must still never grow a
# unit; and the comparator is proven two-sided.
test-subpostinc: $(ARKCC)
	$(PYTHON) tests/run_subpostinc_tests.py ./$(ARKCC)

# Gate for the crop holes: -DARKCC_FEATURE_OPT_LIVE=0 used to lose lv_bit,
# lv_regs, lv_rw, lv_branch_kind and lv_ends_block at link time (their callers
# are remat/ldhoist/stackframe/deadins/pushpop), and
# -DARKCC_FEATURE_OPT_SPILL=0 lost sp_reglist (pushpop calls it).  Each crop
# must link, refuse its switch by name, and -- with the switches absent --
# write the same text as the full build.
test-crop: $(ARKCC)
	$(PYTHON) tests/run_crop_tests.py ./$(ARKCC)

# Gate for the V-6 value-resident emitter (-fopt-vemit, S53).  The emitter
# keeps stack level d in r<d> for a whole function, so no PUSH/POP pair is
# written at all; the corpus then costs 10,450 instructions instead of
# 9,588, and that measurement -- not a preference -- is why the switch is
# off by default.  The gate pins both numbers, the emitter's own census,
# fifteen fixtures on the emulator against their C-level values, and the
# crop that makes the switch a compile-time refusal.
test-vemit: $(ARKCC)
	$(PYTHON) tests/run_vemit_tests.py ./$(ARKCC)

# Gate for -fopt-rmemit (S74): the register-machine emitter.  The switch is
# all-or-nothing per function (a refused function is byte-identical to the
# stack machine) and is off by default; the corpus numbers it pins say why.
test-rmemit: $(ARKCC)
	$(PYTHON) tests/run_rmemit_tests.py ./$(ARKCC)

# Gate for -fopt-ssaemit (S76): the SSA value-form emitter.  Pins that the
# switch absent changes nothing, that the new route is a measured (pinned)
# loss of +54 instructions but 6,753 fewer bytes, the 142/70/212 routing
# census, semantics on 17 fixtures, refused shapes untouched, and the crop.
test-ssaemit: $(ARKCC)
	$(PYTHON) tests/run_ssaemit_tests.py ./$(ARKCC)

# Gate for -fopt-bot2 (S79): per-function best-of-two between the stack
# machine (the incumbent) and the SSA value form.  Emits both, keeps the
# shorter on final text, keeps the incumbent on a tie -- so the switch cannot
# regress a function.  Pins OFF IS OFF byte for byte, the corpus measurement
# (9,597 -> 9,135 instructions, -4.81%), per-function monotonicity over all
# 212 functions, eight executed fixtures in both arms, a user-assembly
# function left untouched, and the crop.
test-bot2: $(ARKCC)
	$(PYTHON) tests/run_bot2_tests.py ./$(ARKCC)

# Gate for -fopt-isel2 (S54): four in-place selection peepholes
# that delete the instruction a bad shape left behind (AND+CMP+Bcc -> ANDS+Bcc,
# MOV+ALU -> three-operand ALU, LDRB+UXTB -> LDRB).  On the 95-unit corpus the
# switch removes exactly 148 instructions (35 R1 / 24 R2 / 70 R3 / 19 R4) and
# 1,952 bytes, no unit grows.  The gate pins OFF IS OFF byte for byte, that an
# independent oracle reproduces all 95 translations byte for byte, the pinned
# rule mix and per-unit distribution, six refusals and four acceptances, one
# executed fixture (four sites, same value and same RAM on the emulator), and
# that a cropped build (-DARKCC_FEATURE_OPT_ISEL2=0) refuses the switch by name
# (C3900U) while writing the same text when the switch is absent.
test-isel2: $(ARKCC)
	$(PYTHON) tests/run_isel2_tests.py ./$(ARKCC)
# Gate for the 0.9.2 alpha-1 register-machine IR (S55): translate a function's
# IR into explicit three-address form (every value a virtual register, every
# instruction naming its sources and destination) and verify it.  It emits
# nothing and changes no output byte; it only measures, and only when
# ARKCC_RMIR_COV / ARKCC_RMIR_DUMP asks.  On the 95-unit corpus 181 of 212
# functions and 6,884 of 17,540 IR instructions translate, producing 5,942
# RMIR instructions with zero verifier violations; the 31 refusals are 27
# joins (a phi would be needed) and 4 64-bit functions.  The gate pins that
# set, OFF IS OFF byte for byte, a self-test that proves the verifier can
# fail, five refusal fixtures, and the RMIR=0/1 crop matrix.
# alpha-2 (S56) adds the live-interval / linear-scan reading on the same
# walk, still without emitting: 3,869 values over the 181 translated
# functions, peak 8, 154 functions inside 5 registers, 36 spills in 27
# functions with the r4-r8 pool and none with r4-r11.  Run with
# ARKCC_RMIR_LS=1 to see it; the gate pins the numbers and asserts that the
# register count actually changes the answer.
# alpha-2b (S57) materialises a join into synthetic phi slots instead of
# refusing it: with ARKCC_RMIR_PHI=1 the same corpus translates 207 of 212
# functions and 16,354 of 17,540 IR instructions, allocating 397 phi slots
# with 794 edge stores (one per predecessor).  One join is still refused on
# purpose (HAL_DMA_IRQHandler: its block-66 POP would underflow once the
# entry depth is cut to the minimum of its predecessors, which means one
# predecessor really left no value there).  The 27 alpha-2 join refusals
# drop to that one; alpha-2's pinned numbers are untouched because the
# switch is off by default.
# alpha-3' (S61) renames slot reads with ARKCC_RMIR_SSA=1: parameters are
# seeded from GETARG, a four-byte non-volatile STORE defines the slot, and a
# single-predecessor block inherits the map (joins keep reading memory).  On
# the emitted set the reads drop 1,019 -> 781 and the floor 7,631 -> 7,387,
# which misses section 60's frozen 420 / 6,900, so the slice is withdrawn as
# not_passed_as_frozen and the switch stays off by default.  Corpus: 207 of
# 212 functions, 15,668 instructions (was 15,906), 239 reads elided, zero
# verifier violations, and all 95 units byte-identical either way.
# alpha-4 (S63) turns a four-byte non-volatile frame slot whose every
# definition the function can name into a value under ARKCC_RMIR_VAL=1, and a
# join into RM_PHI -- a phi over values instead of a store to a phi slot --
# with RM_PARAM for the incoming registers.  It still emits nothing.  The
# coverage is the reading: 51 of 212 functions apply (37 more plan a value
# form and fall back), so the emitted set still prices at a floor of 7,420
# against section 62's D5 target of 6,200 and D3's 754/324/268/132 instead of
# zero.  Section 63 withdraws the slice as not_passed_as_frozen and re-prices
# the line as alpha-4b (per-slot rather than per-function decision) plus
# alpha-5 (instruction selection).  The switch stays off by default.
# Also in S63: the floor tool's dump-line regex required the line to end after
# `aux=N`, so CALL lines (`[args]`) and named lines (`name=...`) were dropped;
# with them counted the same corpus reads 11,887 ops / floor 7,776 (was
# 11,806 / 7,631) and the register machine 6,334 / 5,937 (was 6,202 / 5,805).
# Section 64 pre-registers alpha-4b before any code: one eligibility mask per
# slot (four bytes, non-volatile, never address-taken) instead of one gate for
# the whole function, a mixed form where valued and memory slots coexist, a
# width model, and volatile segmentation per block.  Criteria frozen there:
# coverage >= 180 of 206 with a read-only ceiling gate first (if fewer than
# 180 functions have a non-empty mask the slice is withdrawn without writing
# the emitter), the lower bound <= 6,600, and OFF IS OFF byte-identical both
# with the switch off and with it on.
# Section 65 answers it before the code exists.  The read-only mask census
# (ark_valslot_census, counters rmir-valslot / rmir-valslotw) finds an
# eligible slot in every one of the 212 functions, so the 180 ceiling gate is
# vacuous - and only 396 reads and 266 writes sit on those slots, while 619
# reads stay on slots the form cannot take.  Counting every PEDGE (278) and
# every four-byte GETARG (172) as free, the floor still lands at 6,664, above
# the frozen 6,600, so alpha-4b is withdrawn before steps 2-5 are written.
# The width model is priced in the same place: it buys 21 slots and 29 reads.
# Section 10 of the gate pins the census, the priced-set split and the
# inequality 6,664 > 6,600.  The next cut has to land per-slot value forming
# and instruction selection (alpha-5) together: 6,664 - 318 is still 6,346.
# Section 66 re-cuts the line as one slice -- alpha-4b as a *mixed* form (a
# slot the strict mask qualifies becomes a value, every other slot keeps its
# cell) plus alpha-5 -- and freezes D5 at "whole-corpus floor <= 6,900".
# Section 67 writes the mixed form: ark_rmir_slot_ok builds the strict mask
# (four bytes, not volatile, no complex addressing, no 64-bit, no escaped
# address), the phi plan and the emitter agree on which slots are values, a
# join whose slot has no value on some edge gets a RM_LOAD on that edge, and a
# dead edge argument gets a single entry-block MOVI so the verifier's
# dominance holds.  The reading: 207 of 212 functions value-formed, PEDGE 0,
# retry 0, byte-identical output, and the floor 7,776 -> 6,833, so D5 is met
# and section 66.5 does not withdraw.  Section 11 of the gate pins the
# arithmetic of the 943 saved ops; nothing is emitted yet.
# Section 68 reads part B's material before writing it: a block-move fusion
# (66.3 B1) could absorb only 7 instructions of the shipped text emitter --
# 383 PUSH / 386 POP instructions remain, but only 167 / 74 are single-register
# and the adjacent runs are already eaten by -fopt-pushpop / -fopt-pair /
# -fopt-vstack.  Section 66.5's second clause fires (7 < 300), so B1, B2 and
# B3 are withdrawn and D6's 633 gap has to come from alpha-4 steps 2-4 (the
# emitter), not from instruction selection.  tools/measure_block_move.py is
# the reading; gate section 12 pins it.
test-rmir: $(ARKCC)
	$(PYTHON) tests/run_rmir_tests.py ./$(ARKCC)

test-live: $(ARKCC)
	$(PYTHON) tests/run_live_tests.py ./$(ARKCC)

test-movimm: $(ARKCC)
	$(PYTHON) tests/run_movimm_tests.py ./$(ARKCC)

# Gate for -fopt-coalesce: a `MOV rD, rS` that only exists because a
# two-operand Thumb ALU needs Rd == Rn is deleted once the straight-line run
# after it is renamed onto rS.  The gate pins OFF IS OFF, that the three ALU
# staging copies in a fixture really go (and the result lands in rS), that the
# instruction count never grows, that a two-operand self-source and a staged
# return value are byte-identical, that the emulator returns the Python answer
# in the off / on / on-alone arms, and that a cropped build
# (-DARKCC_FEATURE_OPT_COALESCE=0) refuses the flag by name (C3900U).
test-coalesce: $(ARKCC)
	$(PYTHON) tests/run_coalesce_tests.py ./$(ARKCC)

# Gate for -fopt-pair: two adjacent value-stack pushes and the operator that
# reads them are emitted as two loads straight into r0/r1 instead of a
# PUSH/PUSH/POP/POP round trip.  The gate checks OFF IS OFF, that exactly the
# two staging pairs disappear from a bitwise and, that a folded immediate
# (-fopt-imm) and a comparison feeding a branch (-fopt-cbranch) are left
# byte-identical because those passes are cheaper, that a 64-bit and and a
# volatile read are refused, that the emulator returns the Python answer in
# both arms, and that a cropped build (-DARKCC_FEATURE_OPT_PAIR=0) refuses
# the flag by name (C3900U).
test-pair: $(ARKCC)
	$(PYTHON) tests/run_pair_tests.py ./$(ARKCC)

# Gate for local-slot constant propagation with paired dead-store removal
# (-fopt-prop): that the default build is byte-identical and keeps writing an
# overwritten temp, that the dead store goes while a live one stays, that a
# join point and a taken address end the analysis while a call alone does not,
# that volatile stores are left alone, that `x = 7; y = 1; return x + y;`
# folds with the loads gone, that every fixture returns the Python answer in
# both arms, and that a cropped build (-DARKCC_FEATURE_OPT_PROP=0) refuses the
# flag by name (C3900U).
test-prop: $(ARKCC)
	$(PYTHON) tests/run_prop_tests.py ./$(ARKCC)

# Gate for -fopt-deadpush: a statement assignment stores its value and then
# reloads it for the enclosing expression, which the statement immediately
# pops.  This pass deletes that throw-away push (and the POP after it, or the
# POP chain of a two-word value).  The gate pins OFF IS OFF, that exactly one
# reload goes, that the reload a nested assignment really uses stays, that a
# volatile read stays, that a `long long` statement loses both reloads, that
# every fixture returns the Python answer in both arms, and that a cropped
# build (-DARKCC_FEATURE_OPT_DEADPUSH=0) refuses the flag by name.
test-deadpush: $(ARKCC)
	$(PYTHON) tests/run_deadpush_tests.py ./$(ARKCC)

# Gate for -fopt-cmat: the backend materialises the same constant twice (a copy
# of a known index into the scratch register, then the indexed load) and writes
# the scratch register twice in a row.  The pass cleans that up with three
# rules inside one straight-line block -- a copy of a known 0..255 constant
# becomes an immediate (M1), a known index is folded into the addressing mode
# when the byte offset fits in 0..4095 (M2), and a flag-neutral write that is
# overwritten before any read is dead (M3).  The gate pins OFF IS OFF, each
# rule firing, the instruction/image deltas, that a copy read by STR (a source
# operand) and a MOVW/MOVT pair are left byte-identical, that every fixture
# returns the Python answer in three arms, that labels survive, and that a
# cropped build (-DARKCC_FEATURE_OPT_CMAT=0) refuses the flag by name.
test-cmat: $(ARKCC)
	$(PYTHON) tests/run_cmat_tests.py ./$(ARKCC)

# Gate for read-before-definition in the emitted ARM text (S73).  The
# liveness inside -fopt-cmat runs over a block graph built from the
# instruction table, and one missing edge makes it delete a definition a
# later block still reads -- a wrong answer no instruction count can see.
# The gate proves the checker itself catches a deleted definition, that the
# guard shape which lost `MOV r10, r0` stays clean and still answers right,
# and that five HAL drivers carry no read without a reaching definition
# with every switch on.
test-regdef: $(ARKCC)
	$(PYTHON) tests/run_regdef_tests.py ./$(ARKCC)

# Gate for -fopt-boolmat: OFF IS OFF (byte-identical without the flag), the
# boolean materialisations and the instruction count both drop (and neither
# drop is zero, so a rule that never fires cannot pass), R2 (`!= 0`) and R3
# (`== 0` whose value is used) each fire, R3 steps aside when -fopt-cbranch can
# fold the branch itself, a re-test of a non-comparison value (`(a&3)!=0`, a
# char, a pointer load, a call result, a long long compare) is left
# byte-identical, five arms agree with a Python computation in unicorn, and a
# cropped build (-DARKCC_FEATURE_OPT_BOOLMAT=0) refuses the flag by name.
test-boolmat: $(ARKCC)
	$(PYTHON) tests/run_boolmat_tests.py ./$(ARKCC)

# Gate for -fopt-exit: OFF IS OFF (byte-identical without the flag), `MOV sp,
# <base>` is gone in front of every return of a body that never adjusts sp, the
# prologue `MOV <base>, sp` goes too when the base is never read as a base
# (exactly two lines per function), the epilogue's `ADD sp, sp, #N` and every
# return POP are *kept* (the teardown is not a no-op -- sp has to walk back over
# the frame before the POP), a body that does adjust sp (a VLA, an inline
# `sub sp`) comes out byte-identical, four arms agree with a Python computation
# in unicorn, and a cropped build (-DARKCC_FEATURE_OPT_EXIT=0) refuses the flag
# by name.
test-exit: $(ARKCC)
	$(PYTHON) tests/run_exit_tests.py ./$(ARKCC)

# Gate for -fopt-bitmask: OFF IS OFF (byte-identical without the flag), the
# `MOV rX,#imm / MVN rX,rX / MOV rD,rX` triple folds to one `MVN rD,#imm`, the
# `AND rD,rX` form folds to `BIC rD,rD,#imm`, both folds are asserted to remove
# exactly two lines (a rule that never fires cannot pass), an odd-rotation
# immediate (`~0x000D0000` = 0xD0 ROR 20) still folds, a mask that is not a
# modified immediate (`~0x101u`) and a materialised mask with no adjacent
# consumer are left byte-identical, a mask that stays live is not clobbered,
# four arms agree with a Python computation in unicorn, and a cropped build
# (-DARKCC_FEATURE_OPT_BITMASK=0) refuses the flag by name.
test-bitmask: $(ARKCC)
	$(PYTHON) tests/run_bitmask_tests.py ./$(ARKCC)

# Gate for -fopt-slotreg: the pass only ever deletes lines, never inserts, so
# the gate pins that every dropped line is a frame load/store of r0, that the
# output is a subsequence of the input, that the image never grows, that rule
# R1 (redundant reload) and R2 (dead or overwritten store) each fire, that an
# address-escaping frame and a volatile frame stay byte-identical, that a call
# boundary is never crossed, that all three arms agree on the answer in
# unicorn, and that a cropped build (-DARKCC_FEATURE_OPT_SLOTREG=0) refuses the
# flag by name.
test-slotreg: $(ARKCC)
	$(PYTHON) tests/run_slotreg_tests.py ./$(ARKCC)

# Gate for -fopt-voldmb: a volatile access to a frame slot whose address this
# function never takes has no other observer, so the DMB SY pair is pure
# overhead.  The gate pins OFF IS OFF, that the pair goes (and the function is
# exactly one instruction shorter per deleted barrier), that a leaked `&v` puts
# it back byte for byte, that an unrelated address-of does not blind the pass,
# that a function with no volatile access is untouched, that every arm returns
# the Python answer under unicorn, and that a cropped build
# (-DARKCC_FEATURE_OPT_VOLDBM=0) refuses the flag by name.  See docs/VOLDBM.md.
# Gate for -fopt-* name handling: a name in this compiler's own family that
# matches no pass is a misspelling and is refused by name (C3900U); gcc-style
# -fxxx names stay silently tolerated, as they always were.
test-option: $(ARKCC)
	$(PYTHON) tests/run_option_tests.py ./$(ARKCC)

test-voldmb: $(ARKCC)
	$(PYTHON) tests/run_voldmb_tests.py ./$(ARKCC)

# Gate for volmem: the volatile qualifier has to reach every access (global,
# volatile aggregate member, dereferenced pointer), and the DMB SY pair around
# such an access is a separate, off-by-default decision (-fopt-volbar).  The
# gate pins OFF IS OFF, zero barriers by default, that every load and store
# survives (the IR mark), that the flag adds balanced pairs without moving an
# access, that a plain function is byte-identical either way, that all arms
# agree under unicorn, and that a cropped build
# (-DARKCC_FEATURE_OPT_VOLBAR=0) refuses the flag by name.  See docs/VOLMEM.md.
test-volmem: $(ARKCC)
	$(PYTHON) tests/run_volmem_tests.py ./$(ARKCC)

# Gate for -fopt-constcond: a branch whose condition is a literal is decided at
# compile time.  The front end really hands `if (0)`, `while (0)`, `do {} while
# (0)` (the HAL lock macros) and `assert_param` to the emitter as a PUSH_INT
# plus a JZ/JNZ against it; deciding it is bookkeeping, with no guess, and the
# net stack effect of the pair is zero.  The gate pins OFF IS OFF, that the
# false body and the empty-loop back-edge disappear, that the taken body stays,
# that a parameter branch in the same translation unit is byte-identical, that
# every arm returns the Python answer on the emulator, and that a cropped build
# (-DARKCC_FEATURE_OPT_CONSTCOND=0) refuses the flag by name.  See docs/CONSTCOND.md.
test-constcond: $(ARKCC)
	$(PYTHON) tests/run_constcond_tests.py ./$(ARKCC)

# Gate for the operand-allocation family (slice S3a, -fopt-constcache): a
# 32-bit constant rebuilt at every use is built once at the entry into a
# callee-saved register and copied per use.  The gate pins that it is off
# without the flag, that no fixture gains an instruction or a byte, that the
# reuse really happens (fewer pairs, `MOV rD, rC`, one entry materialisation in
# r8-r11), that a use after an un-inlinable call still reads the register, that
# -fopt-regalloc's slots and this pass's registers never overlap, that the
# caller-argument offsets move by exactly one saved block, that all three arms
# return the Python answer on the emulator, and that a cropped build
# (-DARKCC_FEATURE_OPT_CONSTCACHE=0) refuses the flag by name.
test-opalloc: $(ARKCC)
	$(PYTHON) tests/run_operand_alloc_tests.py ./$(ARKCC)

# Gate for -fopt-litpool: a 32-bit constant costs two instructions
# (MOVW+MOVT); loading it from a literal pool costs one load per site plus one
# word per distinct value.  The pool is PC-relative and reaches 4095 bytes, so
# the text is cut into regions at every terminating instruction and the pools
# follow them.  The gate pins OFF IS OFF, that the instruction count falls by
# one per materialisation, that the image shrinks when a value is shared and
# never grows when it is not, that every pool sits after a terminator and every
# site names a defined word, that a function too big for one load gets several
# pools and still assembles (the reach gate), that .arkdata-marked pairs are
# untouched, that every fixture returns the Python answer in three arms, and
# that a cropped build (-DARKCC_FEATURE_OPT_LITPOOL=0) refuses the flag by name.
test-litpool: $(ARKCC)
	$(PYTHON) tests/run_litpool_tests.py ./$(ARKCC)




# Gate for --diag_style=modern: the header, the framed echo and the caret
# column are checked against the token they point at (by display width, so a
# tab counts one column and a CJK character two), the arm and ide styles must
# stay byte-identical, and the note line must exist in modern only.  The last
# stage builds a cropped compiler (-DARKCC_FEATURE_DIAG=0) and requires it to
# link, so a missing no-op cannot hide behind the full build.
test-modern: $(ARKCC)
	$(PYTHON) tests/run_modern_diag_tests.py ./$(ARKCC)

# Gate for --ipo / -flto: one program built from several sources.  The merge
# rules are checked where a shortcut would change an answer -- each file keeps
# its own static of one name, two strong definitions are an error, two
# tentative ones are one object, an undefined external is still refused -- and
# the cross-file inline at -O2 is read off the assembly.  A build cropped with
# -DARKCC_FEATURE_IPO=0 must refuse the option instead of pretending to merge.
test-ipo: $(ARKCC)
	$(PYTHON) tests/run_ipo_tests.py ./$(ARKCC)

# Constant-object gate: a const global with a scalar initialiser is a constant
# even when the reader sits in another translation unit, so after the IPO
# merge a pass may replace its load with an immediate.  The gate asserts both
# directions (folded / still a load) and every conservative case that must NOT
# fold: address taken, store through a cast, volatile, array, long long.  A
# build cropped with -DARKCC_FEATURE_CONST_GLOBAL=0 must refuse the option.
test-constglobal: $(ARKCC)
	$(PYTHON) tests/run_constglobal_tests.py ./$(ARKCC)

# Object-IR gate: -c --obj-ir appends the pre-pipeline IR to the ARKOBJ2 file
# and -link --lto replays it, so the linked program must be byte-identical to
# --ipo (same pools, same inlining, same constant folding).  The gate also
# corrupts the payload four ways and requires a named error with no output
# file, and a build cropped with -DARKCC_FEATURE_OBJ_IR=0 must refuse both.
test-objir: $(ARKCC)
	$(PYTHON) tests/run_objir_tests.py ./$(ARKCC)

# Partial-link gate: -r merges ARKOBJ2 objects into one object (code, symbols,
# relocations) instead of writing an image, so `-link` of the merged object must
# reproduce the direct link byte for byte and answer the same number.  The gate
# also requires every refusal it advertises -- an IR payload, two objects that
# place .data/.bss, a foreign ISA, a damaged object -- to exit non-zero and
# write nothing, and a build cropped with -DARKCC_FEATURE_PARTIAL_LINK=0 to
# refuse -r while producing byte-identical objects.
test-partiallink: $(ARKCC)
	$(PYTHON) tests/run_partiallink_tests.py ./$(ARKCC)

# Dead-inline gate: an unreferenced `static inline` function no longer reaches
# code generation, so a unit that includes a CMSIS-style header but never calls
# its helper compiles even though that helper references an external object.
# The gate asserts the drop and, equally, every shape that must NOT drop: a
# called inline, `__attribute__((used))`, an address taken by a global
# initializer, main, plain `static` (still reported, not silently removed) and
# any unit containing inline asm (the pass backs off entirely).
test-deadinline: $(ARKCC)
	$(PYTHON) tests/run_deadinline_tests.py ./$(ARKCC)

# A too-small buffer must be named, never silently truncated: the ARM emitter
# used to hand the assembler the prefix of a 92 KB program, which came back as
# the board answered 'unknown mnemonic P'.  The sizes are compile-time,
# so the gate builds cropped copies and requires the diagnostic + no output.
test-buffers: $(ARKCC)
	$(PYTHON) tests/run_buffer_tests.py ./$(ARKCC)

# -E output contract (docs/PP_MARKERS.md): the echoed text has to say which
# file and line every line came from, at the three places armcc puts a marker
# (file entry, return from #include, end of a dead run of 6+ lines).  Without
# it a 3-line header made an error on line 3 print as "line 6" -- text that
# cannot be located sends the reader to the wrong line.
test-ppmark: $(ARKCC)
	$(PYTHON) tests/run_ppmark_tests.py ./$(ARKCC)

# Source positions (docs/SOURCE_POSITIONS.md): a diagnostic names the file and
# line the user wrote, even when the text came from a header or from after an
# #if 0 block, and even after `#line`.  The map is built beside the output, so
# a build with -DARKCC_FEATURE_LINE_MAP=0 must reproduce the old numbering and
# the old bytes exactly -- the gate compares both directions.
test-srcmap: $(ARKCC)
	$(PYTHON) tests/run_srcmap_tests.py ./$(ARKCC)

# The only gate that *executes* the ARM machine code (unicorn, a QEMU core):
# every other ARM target checks that the assembly looks plausible and that it
# assembles, which is exactly the evidence this project does not accept.  The
# script exits 0 with "skipped" when unicorn is not installed -- the compiler
# itself must never depend on a Python package to build -- so this target is
# safe on a bare machine and load-bearing wherever the dependency is present.
test-arm-exec: $(ARKCC)
	$(PYTHON) tests/arm_exec/run_arm_exec.py --arkcc ./$(ARKCC)

# Soft-float runtime gates (stdlib/src/arm/aeabi_float.c).  Two independent
# oracles, because "the algorithm looks right" is not evidence: the host build
# compares the runtime against the host's own IEEE double bit for bit, and the
# ARM gate builds the same table into a real image and executes it on a core
# model.  -mfpmath=sse is load bearing: an x87 host rounds twice and turns the
# very first tie (2^52/DBL_MAX) into a wrong answer, which would blame the
# runtime for a host flag.  Both halves run from one target -- skipping the
# host half because it "obviously passes" is how a wrong runtime ships.
test-softfloat: $(ARKCC)
	$(CC) -std=c99 -O2 -ffp-contract=off -fno-fast-math -msse2 -mfpmath=sse \
	    tests/softfloat_ref.c stdlib/src/arm/aeabi_float.c -o build_softfloat_tests/sf_ref$(EXE)
	./build_softfloat_tests/sf_ref$(EXE)
	$(PYTHON) tests/run_arm_softfloat_tests.py --arkcc ./$(ARKCC)
# Gate for a block-scope string literal initialiser on a freestanding target:
# `char a[] = "hello";` used to lower to a real `IR_CALL "memcpy"`, which links
# on the host (libc) and fails on a freestanding ARM/RV32I target with
# "unresolved symbol memcpy".  The programs here link with no runtime object
# at all, run on the emulator, and a planted libc call proves the detector has
# a positive sample.
test-strinit: $(ARKCC)
	$(PYTHON) tests/run_str_init_tests.py --arkcc ./$(ARKCC)

# Layout gate: sizeof/offsetof of packed structs, bit-fields, `:0` separators and
# #pragma pack scopes, checked against armcc 5.06 (the ABI these targets use).
# The host gcc cannot serve as the oracle: gcc 4.8 (MinGW) ignores
# __attribute__((packed)) on structs entirely, so every packed case would
# "agree" with the wrong layout.  Each case runs on the ARM emulator and
# returns a number the program computed itself.
test-layout: $(ARKCC)
	$(PYTHON) tests/run_layout_tests.py --arkcc ./$(ARKCC)

# Compound-literal / subscript gate: `(struct S){3,4}.b` used to read member 0,
# `2[arr]` used to multiply the *address* by the element size, `(char *)&a[1]+4`
# used to move four ints, and `sizeof((int[]){1,2,3})` answered 4.  Every case
# asserts a number the program itself computes, and three checks replay a
# deliberately wrong expectation to prove the gate can fail.
test-complit: $(ARKCC)
	$(PYTHON) tests/run_complit_tests.py --arkcc ./$(ARKCC)
test-knr: $(ARKCC)
	$(PYTHON) tests/run_knr_tests.py --arkcc ./$(ARKCC)

# Bit-field read-modify-write: `s.b++` must not move `s.a` (ARM run gate).
test-bitfield: $(ARKCC)
	$(PYTHON) tests/run_bitfield_tests.py --arkcc ./$(ARKCC)

# `double` must really be 64-bit, in storage and in arithmetic.  The suite had
# no case that would notice a double degrading to float precision (plausible
# values, nothing diagnosed), so this gate pins bit patterns and the
# strict-binary64 answers of a few derived expressions.
test-dblprec: $(ARKCC)
	$(PYTHON) tests/run_arm_double_precision_tests.py --arkcc ./$(ARKCC)

# Gate for floating literals: the value in the constant pool must be the
# correctly rounded one, for decimal and hex forms, at binary64 and (with an
# `f` suffix) at binary32.  The old lexer accumulated digits in a double and
# was 1 ulp low on long mantissas; every case here is checked bit for bit
# against an independent exact conversion.
test-floatlit: $(ARKCC)
	$(PYTHON) tests/run_floatlit_tests.py ./$(ARKCC)

# Library gate: every stdlib entry point is compiled and run on the ARM
# emulator, and each case asserts a number the program itself computed.  A
# case that needs hardware the emulator does not have (double-precision FPU)
# is reported as SKIP with the measured reason -- never silently passed.
test-stdlib: $(ARKCC)
	$(PYTHON) tests/run_stdlib_tests.py --arkcc ./$(ARKCC)

test-x86: $(ARKCC)
	./$(ARKCC) examples/hello.c -target x86 -S -o $(NULLDEV)
	./$(ARKCC) examples/arith.c -target x86 -S -o $(NULLDEV)
	./$(ARKCC) examples/func.c  -target x86 -S -o $(NULLDEV)

# x86-64 gate: every program is compiled to a flat image and executed on a
# 64-bit core, each asserting a constant computed outside the program.  The
# last two stages are the ones that make the passes mean anything: an external
# symbol the image cannot resolve must be refused (not linked as `call +0`),
# and the harness re-runs a case with a deliberately wrong expectation and
# requires it to fail.  Every program is then compiled a second time for the
# 32-bit `x86` target and run again; an i386 answer that differs from the
# expectation fails the case -- that backend is a verdict, not a reference arm.
test-x86-64: $(ARKCC)
	$(PYTHON) tests/run_x86_64_image_tests.py --arkcc ./$(ARKCC)

# x86-64 self-host gate: arkcc compiles all 24 of its own translation units
# on the target, the self-compiled compiler is linked into a flat image that
# runs on unicorn, and it then has to reproduce the HOST object for a payload
# byte for byte.  Equality of the assembly text alone is not a pass: it only
# says where a difference is, not that there is none.
# Kept out of the default `test` aggregate on purpose -- it shells out to the
# target compiler 26 times (about two minutes) where the other gates take
# seconds.
test-x86-64-selfhost: $(ARKCC)
	$(PYTHON) tests/run_x86_64_selfhost.py --arkcc ./$(ARKCC)

# _Atomic gate: five targets, four checks.  Each target's identity macro must be
# exactly one and must name itself; the eleven atomic operations must be a
# compile error on the four non-ARM targets, must say which operation and what to
# use instead, and must leave no output file behind; atomic_init must compile
# everywhere.  The last stage is the one that makes refusals mean something: the
# same source must NOT be refused on arm, otherwise "refused" has no resolution.
test-atomic: $(ARKCC)
	$(PYTHON) tests/run_atomic_tests.py --arkcc ./$(ARKCC)

test-riscv: $(ARKCC)
	./$(ARKCC) examples/hello.c -target riscv32 -S -o $(NULLDEV)
	./$(ARKCC) examples/arith.c -target riscv32 -S -o $(NULLDEV)
	./$(ARKCC) examples/func.c  -target riscv32 -S -o $(NULLDEV)

# The install gate builds a program *against the installed tree* (malloc + div
# + qsort) and runs it on the emulator, so "the copy is byte-identical" is not
# the only thing it proves.
test-install: $(ARKCC)
	$(PYTHON) tests/run_install_tests.py --arkcc ./$(ARKCC)

# ===== install =====
# Stages the driver, headers and library sources under $(DESTDIR)$(PREFIX).
# DESTDIR is a staging root (package builds) and is empty by default; the
# script refuses to write outside it, never deletes, and reads every installed
# file back byte-for-byte.
PREFIX  ?= /usr/local
DESTDIR ?=

install: $(ARKCC)
	$(PYTHON) tools/install.py --prefix "$(PREFIX)" $(if $(DESTDIR),--destdir "$(DESTDIR)") --arkcc ./$(ARKCC)

# ===== STM32 cross-compilation =====
# Fails if arm-none-eabi-gcc is missing, but Makefile syntax stays valid.
ARM_GCC ?= arm-none-eabi-gcc

STM32_CFLAGS = -mcpu=cortex-m7 -mthumb -mfpu=fpv5-d16 -mfloat-abi=hard \
    -DARKCC_STM32 -DARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN \
    -DARK_POOL_SIZE=262144 \
    -DARK_SRC_BUF_SIZE=32768 -DARK_ASM_BUF_SIZE=131072 -DARK_CODE_BUF_SIZE=65536 \
    -DARK_OBJ_BUF_SIZE=4096 -DARK_LINK_BUF_SIZE=4096 \
    -DARKCC_BACKEND_X86_64=0 -DARKCC_BACKEND_RISCV32=0 -DARKCC_BACKEND_C=0 \
    -Iinclude -Iport/stm32 \
    -Wall -Wextra -O2 -std=c99 -ffreestanding -nostdlib \
    -Wno-unused-parameter -Wno-unused-but-set-variable -Wno-unused-variable -Wno-unused-function

# STM32 builds only the ARM backend + frontend core (excludes main.c; keeps config.c, now using fs_read_file).
# Excludes the C backend (not needed on STM32); x86_64/riscv32 backend files are not compiled,
# and -DARKCC_BACKEND_*=0 keeps registry.c from referencing their symbols.
STM32_SRC := $(wildcard src/*.c)
STM32_SRC := $(filter-out src/main.c, $(STM32_SRC))
STM32_SRC += src/backend/arm/backend_arm.c src/backend/registry.c
STM32_SRC += port/stm32/flash_fs_stm32.c port/stm32/platform_stm32.c port/stm32/main_stm32.c

arkcc_stm32.elf: $(STM32_SRC)
	$(ARM_GCC) $(STM32_CFLAGS) -o $@ $^ -lgcc

stm32: arkcc_stm32.elf

# ===== STM32 trimmed-profile fit check =====
# Gate for literal/frame-slot value retention (S164): -fopt-keep keeps the
# first value of a pool word or a frame slot in a callee-saved register, drops
# the later loads of the same key and retargets their readers; the prologue
# save list is widened and the frame adjustment shrinks by four bytes per new
# register, so the widening costs zero instructions.  Six fixtures are executed
# in both arms.  Off by default and below the 200-instruction bar -- -60 on the
# 95-unit corpus -- see docs/KEEP.md.
test-keep: $(ARKCC)
	$(PYTHON) tests/run_keep_tests.py ./$(ARKCC)

# Gate for whole-function copy coalescing (S165): -fopt-coal2 renames the
# source of a MOV rD,rS to the destination over the region where the rename is
# provably safe and deletes the copy, either forward (until the next write of
# the destination) or backward (retarget the single producer of the source).
# Dead copies, ABI moves, IT blocks, register lists, writeback and BL argument
# registers are all refused.  Off by default and far below the 200-instruction
# bar -- -20 on the 95-unit corpus -- see docs/COAL2.md.
test-coal2: $(ARKCC)
	$(PYTHON) tests/run_coal2_tests.py ./$(ARKCC)

# S166: -fopt-immreuse reuses a constant that is already in a register on every
# path into a later MOV/MOVW #imm or LDR .Llit* -- the -fopt-remat rule run
# over the CFG with a must-analysis, deleting only materialisations (never
# renaming or inserting).  Off by default; saves 17 instructions (0.245%),
# far below the 200-instruction bar -- see docs/IMMREUSE.md.
test-immreuse: $(ARKCC)
	$(PYTHON) tests/run_immreuse_tests.py ./$(ARKCC)

# S167: -fopt-3addr -- function-wide three-address value retention and
# numbering (address/wide-constant hoist across sibling branches + pure
# computation GVN) before the live ranges are built.  Off by default;
# see docs/3ADDR.md.
test-3addr: $(ARKCC)
	$(PYTHON) tests/run_3addr_tests.py ./$(ARKCC)

# S168: -fopt-vregir -- virtual-register form of the value-form IR rewrite:
# S167 retention with the use gate opened, cross-branch hoisting of identical
# pure computations to their deepest common dominator, plus S139 GVN/load CSE.
# Off by default; see docs/VREGIR.md.
test-vregir: $(ARKCC)
	$(PYTHON) tests/run_vregir_tests.py ./$(ARKCC)

# S169: -fopt-fullir -- full coverage of the value-form IR rewrite: IRQ
# handlers, indirect calls and 64-bit values (vreg pairs), so RMIR + the
# global allocator cover the whole corpus.  Off by default; see docs/FULLIR.md.
test-fullir: $(ARKCC)
	$(PYTHON) tests/run_fullir_tests.py ./$(ARKCC)

# S170: -fopt-mem2reg -- mem2reg-level locals: non-address-taken volatile
# slots are promoted, and slotization runs before the shape check so
# negative-slot operands no longer decline the whole function.  The gain is
# 112 instructions (below the 200 bar), so it is opt-in; see docs/MEM2REG.md.
test-mem2reg: $(ARKCC)
	$(PYTHON) tests/run_mem2reg_tests.py ./$(ARKCC)

# S171: -fopt-basekeep -- cross-call global base / wide-constant residency:
# constants of one key share a free callee-saved register materialised once
# in the prologue instead of at every site.  Off by default; see
# docs/BASEKEEP.md.
test-basekeep: $(ARKCC)
	$(PYTHON) tests/run_basekeep_tests.py ./$(ARKCC)
# S172: -fopt-poolreload -- literal-pool value reloads: the same .word value
# loaded through different .Llit_* symbols is kept in one free register at
# the LCA of its sites.  Off by default; see docs/POOLRELOAD.md.
test-poolreload: $(ARKCC)
	$(PYTHON) tests/run_poolreload_tests.py ./$(ARKCC)
# S173: -fopt-cmpbase -- compare-chain constant-base subtraction: a base
# constant lives in a saved-but-unused callee-saved register; segment-first
# sites use SUB, later loads are dropped and CMP gets an immediate.  Off by
# default; see docs/CMPBASE.md.
test-cmpbase: $(ARKCC)
	$(PYTHON) tests/run_cmpbase_tests.py ./$(ARKCC)
# S181: -fopt-poolshare -- TU-wide literal pool sharing: one shared pool at
# the end of the unit, one word per (value, marker kind, marker symbol),
# reach-checked redirects.  Off by default; see docs/S181POOLSHARE.md.
test-poolshare: $(ARKCC)
	$(PYTHON) tests/run_poolshare_tests.py ./$(ARKCC)

# S182: -fopt-litnarrow -- narrow 16-bit literal-pool loads (LDR T1).
# Off by default; see docs/S182LITNARROW.md.
test-litnarrow: $(ARKCC)
	$(PYTHON) tests/run_litnarrow_tests.py ./$(ARKCC)

# S183: -fopt-lowtmp -- demote r12(ip) temporaries to an idle r0-r3 register
# (liveness-checked, same basic block) so the assembler picks 16-bit forms.
# Off by default; below the 200 B bar.  See docs/S183LOWTMP.md.
test-lowtmp: $(ARKCC)
	$(PYTHON) tests/run_lowtmp_tests.py ./$(ARKCC)

# S184: -fopt-boolbr -- fuse ITE + two MOVcc boolean materialization with its
# consumer CMP/CBZ branch.  Off by default; see docs/S184BOOLBR.md.
test-boolbr: $(ARKCC)
	$(PYTHON) tests/run_boolbr_tests.py ./$(ARKCC)

# S185: -fopt-reg16 -- 16-bit register forms and two-address logic rewrite.
# Off by default; see docs/S185REG16.md.
test-reg16: $(ARKCC)
	$(PYTHON) tests/run_reg16_tests.py ./$(ARKCC)

# S186: -fopt-reg16b -- three-operand two-address expansion and single-bit
# branch fusion.  Off by default; see docs/S186REG16B.md.
test-reg16b: $(ARKCC)
	$(PYTHON) tests/run_reg16b_tests.py ./$(ARKCC)
test-cmphoist: $(ARKCC)
	$(PYTHON) tests/run_cmphoist_tests.py ./$(ARKCC)
test-epimerge: $(ARKCC)
	$(PYTHON) tests/run_epimerge_tests.py ./$(ARKCC)

test-latefold: $(ARKCC)
	$(PYTHON) tests/run_latefold_tests.py ./$(ARKCC)

test-widthfold: $(ARKCC)
	$(PYTHON) tests/run_widthfold_tests.py ./$(ARKCC)

test-bytefold: $(ARKCC)
	$(PYTHON) tests/run_bytefold_tests.py ./$(ARKCC)

test-slimfold: $(ARKCC)
	$(PYTHON) tests/run_slimfold_tests.py ./$(ARKCC)

test-deepfold: $(ARKCC)
	$(PYTHON) tests/run_deepfold_tests.py ./$(ARKCC)

test-dupfold: $(ARKCC)
	$(PYTHON) tests/run_dupfold_tests.py ./$(ARKCC)
test-thinfold: $(ARKCC)
	$(PYTHON) tests/run_thinfold_tests.py ./$(ARKCC)
test-microfold: $(ARKCC)
	$(PYTHON) tests/run_microfold_tests.py ./$(ARKCC)
test-guardfold: $(ARKCC)
	$(PYTHON) tests/run_guardfold_tests.py ./$(ARKCC)
test-guardarm: $(ARKCC)
	$(PYTHON) tests/run_guardarm_tests.py ./$(ARKCC)
test-slimarm: $(ARKCC)
	$(PYTHON) tests/run_slimarm_tests.py ./$(ARKCC)
test-tailfold: $(ARKCC)
	$(PYTHON) tests/run_tailfold_tests.py ./$(ARKCC)
test-lastfold: $(ARKCC)
	$(PYTHON) tests/run_lastfold_tests.py ./$(ARKCC)
test-trimfold: $(ARKCC)
	$(PYTHON) tests/run_trimfold_tests.py ./$(ARKCC)
test-inline1: $(ARKCC)
	$(PYTHON) tests/run_inline1_tests.py ./$(ARKCC)
test-deadload: $(ARKCC)
	$(PYTHON) tests/run_deadload_tests.py ./$(ARKCC)
test-reload: $(ARKCC)
	$(PYTHON) tests/run_reload_tests.py ./$(ARKCC)
test-opreset: $(ARKCC)
	$(PYTHON) tests/run_opreset_tests.py ./$(ARKCC)
test-o2preset: $(ARKCC)
	$(PYTHON) tests/run_o2preset_tests.py ./$(ARKCC)
test-chainpred: $(ARKCC)
	$(PYTHON) tests/run_chainpred_tests.py ./$(ARKCC)
test-tidy: $(ARKCC)
	$(PYTHON) tests/run_tidy_tests.py ./$(ARKCC)

# `make stm32` cross-compiles the trimmed profile, but it links a bare ELF with
# no memory layout, so it can only say "it compiles".  This target links the
# same source set through a scatter file that encodes the real STM32H743
# memory -- 512 KB AXI with no SDRAM, and the 32 MB SDRAM layout with it -- and
# asserts that the compiler actually fits.  It skips loudly (and exits 0) when
# no armclang/armlink/fromelf is installed.  See docs/BUILD.md.
stm32-check:
	$(PYTHON) tools/stm32_build_check.py --layout both

clean:
	-$(RM) $(ARKCC) arkcc arkcc.exe *.bin *.gen.c
	-$(RM) arkcc_stm32.elf
