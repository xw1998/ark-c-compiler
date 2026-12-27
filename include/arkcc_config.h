/* Ark C Compiler - arkcc_config.h
 * Compile-time feature switches: decide which features are compiled into arkcc itself.
 * At runtime, g_config.enable_xxx further guards features when compiling user code.
 *
 * === Profile-based trimming ===
 * Define ARKCC_PROFILE to one of:
 *   ARKCC_PROFILE_HOST_FULL      - full host compiler (default): all backends, all features
 *   ARKCC_PROFILE_STM32_MIN     - STM32 self-hosted: only ARM backend, trimmed features
 *   ARKCC_PROFILE_CROSS_COMPILE - Windows cross-compiler for STM32: ARM+C backend, full features
 *
 * If ARKCC_PROFILE is undefined, defaults to ARKCC_PROFILE_HOST_FULL.
 *
 * IMPORTANT: Trimming only affects arkcc's own compilation. The trimmed arkcc still
 *   compiles STM32 user code correctly because core armcc compatibility (keywords,
 *   pragmas, scatter parsing) is always retained. The trim removes unused backends
 *   and optional optimizations, NOT language features needed for STM32 code.
 */
#ifndef ARKCC_CONFIG_H
#define ARKCC_CONFIG_H

/* ===========================================================================
 * 1. Profile selection
 * ========================================================================= */
#ifndef ARKCC_PROFILE
#define ARKCC_PROFILE ARKCC_PROFILE_HOST_FULL
#endif

#define ARKCC_PROFILE_HOST_FULL      0
#define ARKCC_PROFILE_STM32_MIN      1
#define ARKCC_PROFILE_CROSS_COMPILE  2

/* ===========================================================================
 * 2. Backend selection (controlled by profile; overridable via -D)
 *
 * A backend is enabled if its ARKCC_BACKEND_<NAME> macro is 1.
 * The Makefile/MDK project picks the right set via -DARKCC_PROFILE=...
 * or by overriding individual ARKCC_BACKEND_* macros.
 * ========================================================================= */
#ifndef ARKCC_BACKEND_ARM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_BACKEND_ARM      1   /* STM32 self-hosted: ARM backend mandatory */
# elif ARKCC_PROFILE == ARKCC_PROFILE_CROSS_COMPILE
#   define ARKCC_BACKEND_ARM      1   /* Cross-compile to ARM for STM32 */
# else
#   define ARKCC_BACKEND_ARM      1
# endif
#endif
#ifndef ARKCC_BACKEND_X86_64
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_BACKEND_X86_64   0   /* Trim x86_64 on STM32 */
# elif ARKCC_PROFILE == ARKCC_PROFILE_CROSS_COMPILE
#   define ARKCC_BACKEND_X86_64   0
# else
#   define ARKCC_BACKEND_X86_64   1
# endif
#endif
#ifndef ARKCC_BACKEND_RISCV32
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_BACKEND_RISCV32  0   /* Trim RISC-V on STM32 */
# elif ARKCC_PROFILE == ARKCC_PROFILE_CROSS_COMPILE
#   define ARKCC_BACKEND_RISCV32  0
# else
#   define ARKCC_BACKEND_RISCV32  1
# endif
#endif
#ifndef ARKCC_BACKEND_C
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_BACKEND_C        0   /* Trim C backend on STM32 */
# elif ARKCC_PROFILE == ARKCC_PROFILE_CROSS_COMPILE
#   define ARKCC_BACKEND_C        1   /* Keep C backend for host-side debugging */
# else
#   define ARKCC_BACKEND_C        1
# endif
#endif

/* ===========================================================================
 * 3. Frontend language features
 *
 * These are ALWAYS enabled because STM32 user code depends on them.
 * Trimming them would break arkcc's ability to compile STM32 programs.
 * ========================================================================= */
#define ARKCC_FEATURE_VLA          1   /* variable-length array int a[n] */
#define ARKCC_FEATURE_WCHAR        1   /* wide character wchar_t / L"..." */
#define ARKCC_FEATURE_TRIGRAPH     1   /* trigraph ??= etc. */

/* ARKCC_FEATURE_COMPLEX: C99 _Complex.  Overridable with -D because it really
 * is removable: the bit that marks a complex operand is spelled 0 in a
 * no-complex build, every `aux & IR_AUX_COMPLEX` test then folds to a
 * constant, and the four-word value paths (materialise / creal / cimag /
 * widen / return register pair) fall out with it.  `_Complex` is refused by
 * the parser in that build, so the folded blocks were unreachable.
 *
 *   Default 1 everywhere, including STM32_MIN.  Measured on the H743
 *   firmware (example/stm32h743/kernel/ARKRTOS_TEST, -DARKCC_FEATURE_COMPLEX=0
 *   on the compile line, everything else unchanged): text 438812 -> 424988,
 *   i.e. -13824 B and FLASH 84.13% -> 81.49%; data/bss unchanged.
 *   tests/run_complex_gate.py proves both directions (full build accepts,
 *   trimmed build refuses with a reason, and code without _Complex is
 *   byte-identical in the two builds).
 *
 *   The default stays 1 on purpose: flipping a default is a behaviour change,
 *   so it has to be a deliberate decision, not a side effect of adding the
 *   switch.  A board build that wants the 13.8 KB passes the -D itself. */
#ifndef ARKCC_FEATURE_COMPLEX
#   define ARKCC_FEATURE_COMPLEX   1
#endif

/* ===========================================================================
 * 4. Backend code generation features
 * ========================================================================= */
#ifndef ARKCC_FEATURE_FPU_HW
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_FPU_HW    1   /* STM32H743 has VFPv5-D16 FPU */
# else
#   define ARKCC_FEATURE_FPU_HW    1
# endif
#endif
#ifndef ARKCC_FEATURE_DWARF
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_DWARF     0   /* Trim DWARF debug info on STM32 to save Flash */
# else
#   define ARKCC_FEATURE_DWARF     1
# endif
#endif
#ifndef ARKCC_FEATURE_DWARF_FULL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_DWARF_FULL 0   /* No full DWARF tables on STM32 */
# else
#   define ARKCC_FEATURE_DWARF_FULL 1
# endif
#endif

/* ===========================================================================
 * 5. Optimization passes
 * ========================================================================= */
#ifndef ARKCC_FEATURE_OPT_CONSTFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_CONSTFOLD 1   /* Keep constant folding (cheap) */
# else
#   define ARKCC_FEATURE_OPT_CONSTFOLD 1
# endif
#endif
#ifndef ARKCC_FEATURE_OPT_DCE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_DCE       1   /* Keep dead code elimination (cheap) */
# else
#   define ARKCC_FEATURE_OPT_DCE        1
# endif
#endif
#ifndef ARKCC_FEATURE_OPT_REGALLOC
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_REGALLOC   0   /* 板上裁掉：省 Flash，板端本来也跑不到这条路径 */
# else
#   define ARKCC_FEATURE_OPT_REGALLOC   1   /* 宿主/交叉编译：-fopt-regalloc 才有得开 */
# endif
#endif
/* 运行期默认值仍然是 0（config.c: enable_opt_regalloc = ARKCC_FEATURE_...，
 * 但 --regalloc/-fopt-regalloc 才置 1）——见 config.c 的默认值设定 */
#ifndef ARKCC_FEATURE_OPT_ADDR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_ADDR      0   /* 板上裁掉：寻址折叠只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_ADDR      1   /* 宿主/交叉编译：-fopt-addr 才有得开 */
# endif
#endif
#ifndef ARKCC_FEATURE_OPT_VSTACK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_VSTACK    0   /* 板上裁掉：值栈寄存器分配只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_VSTACK    1   /* 宿主/交叉编译：-fopt-vstack 才有得开 */
# endif
#endif
/* ARKCC_FEATURE_OPT_STRENGTH: -fopt-strength, the IR peephole that rewrites a
 * multiplication by a power of two as a left shift (src/opt.c).  No table and no
 * allocation, but it is trimmed from the STM32 profile all the same: a board
 * build ships the behaviour of the default configuration, in which the pass is
 * off, so the code would only ever sit in Flash. */
#ifndef ARKCC_FEATURE_OPT_STRENGTH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_STRENGTH  0   /* 板上裁掉：强度削减只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_STRENGTH  1   /* 宿主/交叉编译：-fopt-strength 才有得开 */
# endif
#endif
/* ARKCC_FEATURE_OPT_CBZ: -fopt-cbz, fusing `CMP rX, #0` + `BEQ/BNE` into a
 * single CBZ/CBNZ (src/backend/arm/backend_arm.c).  Same trimming rule as the
 * other text-level passes: a board build ships the default configuration, in
 * which the pass is off, so the code would only ever sit in Flash. */
#ifndef ARKCC_FEATURE_OPT_CBZ
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_CBZ       0   /* 板上裁掉：条件分支融合只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_CBZ       1   /* 宿主/交叉编译：-fopt-cbz 才有得开 */
# endif
#endif
/* ARKCC_FEATURE_OPT_BRANCH: -fopt-branch, shrinking a B/B<cond> that fits
 * the 16-bit range to its two-byte form (src/backend/arm/backend_arm.c).
 * Same trimming rule as the other text-level passes: a board build ships
 * the default configuration, in which the pass is off. */
#ifndef ARKCC_FEATURE_OPT_BRANCH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_BRANCH     0   /* 板上裁掉：短分支只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_BRANCH     1   /* 宿主/交叉编译：-fopt-branch 才有得开 */
# endif
#endif
/* ARKCC_FEATURE_OPT_BITMASK: -fopt-bitmask, folding `MOV rX,#imm` +
 * `MVN rX,rX` + `AND rY,rX` into `BIC rY,rY,#imm` (and the `MOV rY,rX` variant
 * into `MVN rY,#imm`) (src/backend/arm/backend_arm.c).  Same trimming rule as
 * the other text-level passes: a board build ships the default configuration,
 * in which the pass is off, so the code would only ever sit in Flash. */
#ifndef ARKCC_FEATURE_OPT_BITMASK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_BITMASK  0   /* 板上裁掉：位掩码折叠只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_BITMASK  1   /* 宿主/交叉编译：-fopt-bitmask 才有得开 */
# endif
#endif
/* ARKCC_FEATURE_OPT_IMM: -fopt-imm, folding a constant operand into the
 * instruction's immediate field instead of materialising it through the value
 * stack.  Same trimming rule as the other code-size passes. */
#ifndef ARKCC_FEATURE_OPT_IMM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_IMM        0   /* 板上裁掉：立即数折叠只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_IMM        1
# endif
#endif
/* ARKCC_FEATURE_OPT_PEEP: -fopt-peep, removing register copies that travel
 * through the value stack (PUSH/POP pairs, pool constants, store/reload). */
#ifndef ARKCC_FEATURE_OPT_PEEP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_PEEP       0
# else
#   define ARKCC_FEATURE_OPT_PEEP       1
# endif
#endif
/* ARKCC_FEATURE_OPT_CBRANCH: -fopt-cbranch, feeding a comparison result
 * straight into the conditional branch that consumes it instead of
 * materialising the 0/1 value and testing it again. */
#ifndef ARKCC_FEATURE_OPT_CBRANCH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_CBRANCH    0
# else
#   define ARKCC_FEATURE_OPT_CBRANCH    1
# endif
#endif
/* ARKCC_FEATURE_OPT_PAIR: -fopt-pair, consuming two adjacent one-word
 * value-stack pushes together with the binary op that reads them, so
 * the operands go straight into r0/r1 instead of through the stack.
 * Same trimming rule as the other emitter-side passes. */
#ifndef ARKCC_FEATURE_OPT_PAIR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_PAIR       0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_PAIR       1
# endif
#endif
/* ARKCC_FEATURE_OPT_PROP: -fopt-prop, IR-level local-slot constant
 * propagation (src/opt.c).  It needs a byte map the size of the frame, which
 * is trivially cheap on the host and pointless on a board build that ships the
 * default configuration (in which the pass is off). */
#ifndef ARKCC_FEATURE_OPT_PROP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_PROP      0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_PROP      1
# endif
#endif
/* ARKCC_FEATURE_OPT_DEADPUSH: -fopt-deadpush, IR-level removal of a one-word
 * push that the next IR_POP discards (src/opt.c).  No extra memory at all --
 * a single pass over the instruction list -- but it is still a host-only
 * switch so the board build stays bit-for-bit what it was. */
#ifndef ARKCC_FEATURE_OPT_DEADPUSH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_DEADPUSH   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_DEADPUSH   1
# endif
#endif
/* ARKCC_FEATURE_OPT_CMAT: -fopt-cmat, the constant-materialisation cleanup
 * in src/backend/arm/backend_arm.c (M1 fold a copy of a known constant into an
 * immediate, M2 fold a constant index into the addressing mode, M3 drop a
 * flag-neutral write that is overwritten before a read in the same block).
 * It needs ~4 K-entry tables (~300 KB of static space), so it is off the
 * STM32 profile: a board build that ships the default configuration would
 * never enter the pass anyway. */
#ifndef ARKCC_FEATURE_OPT_CMAT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_CMAT      0   /* 板上裁掉：只在宿主/交叉编译用（静态表约 300 KB BSS） */
# else
#   define ARKCC_FEATURE_OPT_CMAT      1
# endif
#endif
/* ARKCC_FEATURE_OPT_COPYPROP: -fopt-copyprop, the IAR "ECT" family -- drop a
 * register copy whose destination is overwritten before any read, and forward
 * one that feeds a single three-operand ALU consumer. */
/* ARKCC_FEATURE_OPT_SLOTREG: -fopt-slotreg, block-local redundant frame
 * access removal (drop a "LDR r0, [r6,#o]" whose value r0 already holds, and a
 * "STR r0, [r6,#o]" that a later write in the same basic block overwrites --
 * or that nothing in the function ever reads).  See docs/SLOT_REGISTERS.md
 * section 3.  Small tables (~30 KB BSS), kept off the STM32 profile for the
 * same reason as the other text passes. */
#ifndef ARKCC_FEATURE_OPT_SLOTREG
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_SLOTREG   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_SLOTREG   1
# endif
#endif
/* ARKCC_FEATURE_OPT_LDHOIST: -fopt-ldhoist, S12-1 load hoisting -- one
 * `LDR D, [Rb, #imm]` per region instead of one per level of a nested
 * ternary chain (docs/EXPR_MODEL.md S12-1).  It widens the frame
 * PUSH/POP by a dedicated callee-saved register, so it is purely a
 * text rewrite on registers the function never names.  Large tables
 * (8192 parsed lines ~1.4 MB + a 2048-entry label table ~144 KB BSS),
 * so it stays off the STM32 profile for the same reason as the other
 * text passes. */
#ifndef ARKCC_FEATURE_OPT_LDHOIST
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_LDHOIST   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_LDHOIST   1
# endif
#endif
/* ARKCC_FEATURE_OPT_BOOLFOLD: -fopt-boolfold, S121 value-form boolean
 * materialisation -- `u = t ? 1 : 0; if (u)` folds into `if (t)`.  It is a
 * pure rewrite of the value form's RMIR (two constant definitions and a
 * join removed), needs no table, and is off by default; the crop only has to
 * follow the other text switches onto the STM32 profile so a board build
 * can drop the code. */
#ifndef ARKCC_FEATURE_OPT_BOOLFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_BOOLFOLD   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_BOOLFOLD   1
# endif
#endif
/* ARKCC_FEATURE_OPT_ADDRKEEP: -fopt-addrkeep, S138 value-form address
 * materialisation sharing -- repeated `RM_LEASYMBOL / RM_LEAFUNC / RM_LEASTR`
 * definitions of the same symbol inside one function collapse onto the first
 * one when its block dominates the later one, and the allocator (not the text)
 * decides whether the merged value keeps a register.  A value that loses the
 * register is rematerialised at its uses (no stack word, no store), so the
 * worst case costs exactly the text the switch arrived with.  Off by default;
 * the crop follows the other value-form switches onto the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_ADDRKEEP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_ADDRKEEP   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_ADDRKEEP   1
# endif
#endif
/* ARKCC_FEATURE_OPT_STACKFRAME: -fopt-stackframe, S13 frame bookkeeping --
 * delete `MOV r6, sp` / `MOV sp, r6` and address the frame through sp
 * instead, and delete a `SUB sp, sp, #N` / `ADD sp, sp, #N` pair that builds
 * a frame nothing reads (docs/EXPR_MODEL.md section 14.3).  Pure deletion of
 * a proof, plus a base-register rewrite; large tables (8192 parsed lines
 * ~1.4 MB BSS), so it stays off the STM32 profile like the other text
 * passes. */
#ifndef ARKCC_FEATURE_OPT_STACKFRAME
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_STACKFRAME 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_STACKFRAME 1
# endif
#endif

/* ARKCC_FEATURE_OPT_GVN: -fopt-gvn, S139 value-form global value numbering
 * -- a pure computation (RM_ALU / RM_ALU1 / RM_TRUNC) whose operands are the
 * same values as an earlier one in a dominating block is folded onto it, so
 * the duplicate definition and the copies its readers would need disappear.
 * Off by default; the crop follows the other value-form switches onto the
 * STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_GVN
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_GVN   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_GVN   1
# endif
#endif

/* ARKCC_FEATURE_OPT_GBASE: -fopt-gbase, S141 -- the value form materialises
 * one data-section base into a callee-saved pool register the allocation did
 * not use, once per function, and then reaches every global of the window by
 * a 12-bit offset off it instead of a MOVW/MOVT pair each.  Off by default;
 * the crop follows the other value-form switches onto the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_GBASE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_GBASE 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_GBASE 1
# endif
#endif
/* ARKCC_FEATURE_OPT_UBFX: -fopt-ubfx, S142 -- `(x & M) >> n`, an AND
 * that keeps a contiguous run of bits and a logical shift that brings
 * it down to bit 0, becomes one UBFX.  Off by default; the crop follows
 * the other value-form switches onto the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_UBFX
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_UBFX 0   板上裁掉：只在宿主/交叉编译用
# else
#   define ARKCC_FEATURE_OPT_UBFX 1
# endif
#endif
/* ARKCC_FEATURE_OPT_ARGHINT: -fopt-arghint, S143 -- the allocator is told
 * where the ABI already puts a value (an incoming argument's own register, an
 * outgoing argument that dies at its call), so the homing move and the
 * argument move are then idioms for nothing.  With it the live-range widening
 * also stops at a block end unless the value is live OUT of the block: a
 * value read only inside a block does not hold its register past the last
 * read.  Off by default; the crop follows the other value-form switches onto
 * the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_ARGHINT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_ARGHINT 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_ARGHINT 1
# endif
#endif
/* ARKCC_FEATURE_OPT_WIDEPOOL: -fopt-widepool, S145 -- r2/r3 join the
 * non-leaf value pool instead of staying the emitter's scratch, so the
 * allocator has twelve registers and can homing an argument or a parameter
 * straight into the register the ABI already uses.  The pool is only taken by
 * a function whose allocation needs no scratch at all (no spill, no rebuilt
 * address); everything else keeps the old pool and the old text.  Off by
 * default; the crop follows the other value-form switches onto the STM32
 * profile. */
#ifndef ARKCC_FEATURE_OPT_WIDEPOOL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_WIDEPOOL 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_WIDEPOOL 1
# endif
#endif
/* ARKCC_FEATURE_OPT_SPLIT: -fopt-split, S149 -- the join value of a phi is
 * allowed to keep the register of the source it is copied from wherever the
 * two never want that register at the same instruction.  The linear scan
 * cannot express "stops at the block edge", so it sees a clash that is not
 * there; the per-block live extents in rme_liveness can.  Off by default;
 * the crop follows the other value-form switches onto the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_SPLIT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_SPLIT 0    /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_SPLIT 1
# endif
#endif
/* ARKCC_FEATURE_OPT_DEADINS: -fopt-deadins, S13 block-local dead code --
 * delete a dead register write and a CMP/CMN/TST/TEQ whose flags nothing in
 * the same block reads (docs/EXPR_MODEL.md section 14.2).  Same tables as
 * -fopt-stackframe, off the STM32 profile for the same reason. */
#ifndef ARKCC_FEATURE_OPT_DEADINS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_DEADINS   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_DEADINS   1
# endif
#endif
/* ARKCC_FEATURE_OPT_LADDER: -fopt-ladderload / -fopt-ladderstage, S15
 * comparison-ladder redundancy -- delete a `LDR Rb, [Rn, #0]` reloaded from
 * an address the enclosing ladder never writes, and delete a `MOV Rd, Rv`
 * staging copy that the taken arm of a `BNE` overwrites before any read
 * (docs/EXPR_MODEL.md section 17).  Two switches, one shape analysis, one
 * feature macro: the tables are the same as the other text passes (8192
 * parsed lines), so it is off the STM32 profile for the same reason. */
#ifndef ARKCC_FEATURE_OPT_LADDER
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_LADDER    0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_LADDER    1
# endif
#endif
/* ARKCC_FEATURE_OPT_REGBIRTH: -fopt-birthdest / -fopt-basefold, S16 result
 * born in its destination and base folded into the addressing mode -- merge
 * `OP r0, ...` + `MOV rD, r0` into one instruction, and fold a single-use
 * `ADD rB, rX, #imm` into the one access that consumes rB
 * (docs/EXPR_MODEL.md section 20).  Same line tables and the same forward
 * liveness test as the S15 ladder pass, so it shares that guard and is off
 * the STM32 profile for the same reason. */
#ifndef ARKCC_FEATURE_OPT_REGBIRTH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_REGBIRTH 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_REGBIRTH 1
# endif
#endif
/* ARKCC_FEATURE_OPT_CHAINFOLD: -fopt-chainfold, S17 same-value comparison
 * runs -- adjacent ladder layers that pick the same result value and share
 * one join keep only the last `MOV`/`B`; every earlier layer's `BNE` becomes a
 * `BEQ` into one fresh hit label (docs/EXPR_MODEL.md section 22).  Same line
 * tables and the same guard as the S15/S16 text passes, so it is off the
 * STM32 profile for the same reason. */
#ifndef ARKCC_FEATURE_OPT_CHAINFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_CHAINFOLD 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_CHAINFOLD 1
# endif
#endif

/* ARKCC_FEATURE_OPT_DEADBLK: -fopt-deadblk, text-level reachability DCE --
 * after the text passes have run, the stack machine still leaves whole basic
 * blocks that nothing can reach (both arms of a ternary are emitted, then one
 * is walled off behind a `B`).  This pass marks reachability from the first
 * instruction of the function and deletes the instruction lines of the blocks
 * that cannot be reached, keeping their labels so a `LDR rX, .Llit_k` data
 * reference never dangles (docs/EXPR_MODEL.md section 84).  Same line tables
 * as the other text passes, so it is off the STM32 profile for the same
 * reason. */
#ifndef ARKCC_FEATURE_OPT_DEADBLK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_DEADBLK  0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_DEADBLK  1
# endif
#endif

/* ARKCC_FEATURE_OPT_BRCLEAN: -fopt-brclean, text-level removal of branches to
 * the immediately following label -- the stack emitter closes every structured
 * statement with a `B` to its join label and the join label is very often the
 * next thing in the text, so the branch is a no-op (docs/EXPR_MODEL.md
 * section 85).  Same line tables as the other text passes, so it is off the
 * STM32 profile for the same reason. */
#ifndef ARKCC_FEATURE_OPT_BRCLEAN
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_BRCLEAN  0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_BRCLEAN  1
# endif
#endif

/* ARKCC_FEATURE_OPT_BITTEST: -fopt-bittest, text-level fusion of
 * `AND rX, rY, #M ; CMP rX, #C` into `ANDS rX, rY, #M` when the compare only
 * feeds an EQ/NE branch -- the bit test armcc emits (docs/EXPR_MODEL.md
 * section 96).  Same line tables as the other text passes, so it is off the
 * STM32 profile for the same reason. */
/* ARKCC_FEATURE_OPT_LOGBRANCH: -fopt-logbranch, front-end.  `if (a && b)`,
 * `while (a || b)`, `if (!x)` and the conditional operator seed the branch
 * straight from the operands instead of building a 0/1 value with
 * ITE/MOVcc and testing it again (docs/EXPR_MODEL.md section 105).  It is a
 * front-end switch, but it changes the IR the text passes see, so it is kept
 * off the STM32 profile with them. */
#ifndef ARKCC_FEATURE_OPT_LOGBRANCH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_LOGBRANCH  0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_LOGBRANCH  1
# endif
#endif

#ifndef ARKCC_FEATURE_OPT_BITTEST
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_BITTEST  0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_BITTEST  1
# endif
#endif

/* ARKCC_FEATURE_OPT_FRAME: -fopt-frame, callee-saved list trimming.
 * A slot the body never mentions is deleted from PUSH/POP; when that
 * empties the frame the four instructions that build it go too, and the
 * alignment padding is recomputed from the new register count.  Pure
 * deletion -- it never invents an instruction.  Small tables (~64 KB BSS),
 * kept off the STM32 profile for the same reason as the other text
 * passes.  See docs/FRAME_TRIM.md. */
#ifndef ARKCC_FEATURE_OPT_FRAME
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_FRAME   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_FRAME   1
# endif
#endif
/* ARKCC_FEATURE_OPT_PUSHPOP: -fopt-pushpop, S19-a value-stack round trips --
 * a `PUSH {rX}` whose value is a literal-pool load, an immediate or a
 * register copy is deleted and its matching `POP {rY}` re-materialises
 * the value (docs/EXPR_MODEL.md section 27).  Same line tables as the
 * other text passes, so it is off the STM32 profile for the same reason. */
#ifndef ARKCC_FEATURE_OPT_PUSHPOP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_PUSHPOP 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_PUSHPOP 1
# endif
#endif

/* ARKCC_FEATURE_OPT_ADDRFOLD: -fopt-addrfold, S20 address-chain folding --
 * an `ADD rA, rB, #k1` whose result the very next instruction consumes and
 * then leaves dead is deleted, its offset folded into either the next `ADD`
 * or the `[rA, #k2]` of the access that follows (docs/EXPR_MODEL.md
 * section 30).  Needs the live pass' basic blocks and liveness, so it is off
 * the STM32 profile together with it. */
#ifndef ARKCC_FEATURE_OPT_ADDRFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_ADDRFOLD 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_ADDRFOLD 1
# endif
#endif

/* ARKCC_FEATURE_OPT_REMAT: -fopt-remat, S21 same-value re-materialisation --
 * a register that already holds a constant is not made to hold it again
 * (docs/EXPR_MODEL.md section 31).  Text level, no liveness needed, but it
 * only pays off on a real function body, so the board profile drops it. */
#ifndef ARKCC_FEATURE_OPT_REMAT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_REMAT 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_REMAT 1
# endif
#endif

/* ARKCC_FEATURE_OPT_KEEP: -fopt-keep, S164 literal/frame-slot value
 * retention.  A key (a `.Llit_*` pool symbol, or a `[r6, #off]` frame slot
 * nothing writes) that the function loads more than once is loaded once into
 * a callee-saved register and every later load disappears; the consumer of a
 * dropped load reads the kept register instead.  Needs the CFG and liveness
 * the live pass already computes, so it hangs off ARKCC_NEED_LV.  Off by
 * default, and the board profile drops it: it only pays off on a real
 * function body. */
#ifndef ARKCC_FEATURE_OPT_KEEP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_KEEP 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_KEEP 1
# endif
#endif

/* ARKCC_FEATURE_OPT_COAL2: -fopt-coal2, S165 whole-function copy
 * coalescing.  A `MOV rD, rS` on the final text is folded away by renaming
 * one side of the copy into the other over the straight-line stretch in
 * which the two registers are interchangeable; the stretch stops at a label,
 * a block boundary, an IT instruction, a register-list or write-back form, a
 * call that would clobber the surviving register, and at the first write of
 * either register (docs/COAL2.md).  Needs the CFG and liveness the live pass
 * already computes, so it hangs off ARKCC_NEED_LV.  Off by default and the
 * board profile drops it: it only pays off on a real function body. */
#ifndef ARKCC_FEATURE_OPT_COAL2
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_COAL2 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_COAL2 1
# endif
#endif

/* ARKCC_FEATURE_OPT_IMMREUSE: -fopt-immreuse, S166 cross-block constant
 * reuse.  A `MOV|MOVW rD, #imm` or `LDR rD, .Llit*` whose register already
 * holds the same constant on every path into the instruction is deleted; the
 * rule is -fopt-remat's straight-line one run over the CFG with a
 * must-analysis (docs/IMMREUSE.md).  Needs the CFG and liveness the live pass
 * computes, so it hangs off ARKCC_NEED_LV.  Off by default and the board
 * profile drops it: it only pays off on a real function body. */
#ifndef ARKCC_FEATURE_OPT_IMMREUSE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_IMMREUSE 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_IMMREUSE 1
# endif
#endif

/* ARKCC_FEATURE_OPT_3ADDR: -fopt-3addr, S167 function-wide value
 * retention and numbering over the three-address value form.  Runs before
 * the CFG tables and live ranges: repeated wide-constant / address
 * materialisations become one definition (renamed onto a dominator, or
 * hoisted to the common dominator of sibling branches) and pure computations
 * are value-numbered, with the merged value rematerialisable when the
 * allocator gives up its register (docs/3ADDR.md).  Off by default and the
 * board profile drops it. */
#ifndef ARKCC_FEATURE_OPT_3ADDR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_3ADDR 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_3ADDR 1
# endif
#endif

/* ARKCC_FEATURE_OPT_ISEL2: -fopt-isel2, in-place instruction-selection
 * peepholes on the finished text (docs/EXPR_MODEL.md section 54).  Each rule
 * replaces a two- or three-instruction shape with a one-instruction shape and
 * deletes what is left over; a site that fails any safety test keeps its text.
 * Off by default, and the board profile drops it: it only pays off on a real
 * function body. */
#ifndef ARKCC_FEATURE_OPT_ISEL2
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_ISEL2 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_ISEL2 1
# endif
#endif

/* ARKCC_FEATURE_VREGEMIT: -fopt-vregemit, V-5 virtual-register emission
 * path.  The idea was to re-emit a function's body from IR with the value
 * stack held in registers instead of memory.  S42 implemented the straight-line
 * leaf form of it and measured -13 instructions / 0.14% on the 95-TU corpus:
 * `-fopt-vstack` already claims that budget, and a straight-line IR rule only
 * reaches 10 of 212 functions (the other 127 text-eligible ones have
 * multi-block control flow or calls).  The emitter block is therefore gone.
 * What is left is the routing census: the switch changes no byte at all and
 * only prints the candidate count (ARKCC_VREGEMIT_STATS=1).  Cropping it by
 * name still works.  See docs/EXPR_MODEL.md sections 41-42. */
#ifndef ARKCC_FEATURE_VREGEMIT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_VREGEMIT 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_VREGEMIT 1
# endif
#endif

/* ARKCC_FEATURE_OPT_VOLDBM: -fopt-voldmb, elide the DMB SY pair around a
 * volatile access to a frame slot whose address this function never takes.
 * A barrier orders memory transactions as seen by *another* observer; with
 * no address taken no other observer can name the object, so the pair is
 * pure overhead (2 instructions / 8 bytes per volatile local access; the
 * HAL's `__IO uint32_t tmpreg` idiom is the whole population).  armcc,
 * armclang and IAR emit nothing here.  Pure deletion, ~2 KB of BSS for the
 * escaped-name table, so it stays off the STM32 profile like the other text
 * passes.  See docs/VOLDBM.md. */
#ifndef ARKCC_FEATURE_OPT_VOLDBM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_VOLDBM  0
# else
#   define ARKCC_FEATURE_OPT_VOLDBM  1
# endif
#endif
/* ARKCC_FEATURE_OPT_CONSTCOND: -fopt-constcond, resolve a branch whose
 * condition is a compile-time literal at IR level.  `do { ... } while (0U)`
 * (every HAL macro) and `if (const)` (assert_param) currently cost a
 * materialisation plus a compare each -- 157 pairs / 2.6% of the final
 * instruction count on the 95-TU corpus.  Pure deletion, no tables, but kept
 * off the STM32 profile with the rest of the -fopt-* family so the crop table
 * stays one story (see docs/BUILD.md 5.2).  See docs/CONSTCOND.md. */
#ifndef ARKCC_FEATURE_OPT_CONSTCOND
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_CONSTCOND  0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_CONSTCOND  1
# endif
#endif
/* ARKCC_FEATURE_OPT_EXIT: -fopt-exit, drop frame maintenance that provably
 * rewrites a value the register already holds.  A function whose body never
 * touches sp arrives at every return with sp still equal to the frame base, so
 * the `MOV sp, base` in front of its POP is a no-op; and when the base is
 * never used as a base at all, the `MOV base, sp` that built it is dead too.
 * Pure deletion, no tables and no new labels.  Kept off the STM32 profile with
 * the rest of the -fopt-* family so the crop table stays one story (see
 * docs/BUILD.md 5.2).  See docs/EXIT.md. */
#ifndef ARKCC_FEATURE_OPT_EXIT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_EXIT  0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_EXIT  1
# endif
#endif
/* ARKCC_FEATURE_OPT_BOOLMAT: -fopt-boolmat, delete a one-word
 * `STORE v ; PUSH_VAR v` pair.  `int t = (a < b); if (t)` is two statements,
 * so irgen spills the comparison result and reads it back one instruction
 * later; the pair is a frame store plus a frame load that no later pass can
 * remove (-fopt-prop only folds constants, -fopt-live sees the load as a
 * reader, -fopt-deadpush needs an IR_POP).  Deleting it keeps the comparison
 * on the value stack, which is exactly the shape -fopt-cbranch turns into one
 * `CMP` plus one conditional branch.  Pure deletion, no tables, but kept off
 * the STM32 profile with the rest of the -fopt-* family so the crop table stays
 * one story (see docs/BUILD.md 5.2).  See docs/BOOLMAT.md. */
#ifndef ARKCC_FEATURE_OPT_BOOLMAT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_BOOLMAT    0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_BOOLMAT    1
# endif
#endif
/* ARKCC_FEATURE_OPT_VOLBAR: -fopt-volbar, also emit the DMB SY pair around a
 * volatile access to an object that is *not* a frame slot -- a global, a
 * volatile struct member reached through a pointer, or a dereferenced
 * pointer.  Those objects may be named by another observer (DMA engine, a
 * second core, an ISR), so the compiler cannot prove the barrier is
 * redundant.  Default off, because on ARMv7-M a single core never reorders
 * Device/Strongly-ordered accesses (ARM ARM B2.3.7), so armcc, armclang, IAR
 * and GCC(Cortex-M) all emit no barrier at all; forcing the pair costs about
 * +40% instructions on the HAL corpus (12304 -> 17264, 139 -> 2986 DMB).
 * Turn it on only when a second bus master relies on the compiler for
 * ordering.  The volatile qualifier itself is always honoured by the
 * optimizer (IR_AUX_VOLATILE), so this flag is about barriers only.
 * See docs/VOLMEM.md. */
#ifndef ARKCC_FEATURE_OPT_VOLBAR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_VOLBAR  0
# else
#   define ARKCC_FEATURE_OPT_VOLBAR  1
# endif
#endif
/* ARKCC_FEATURE_OPT_VREG: -fopt-vreg (S6a), slot promotion to a callee-saved
 * register.  Loads whose consumer can be renamed are deleted, stores become
 * "MOV rC, r0"; the pass reuses the -fopt-regalloc frame machinery (PUSH/POP
 * widening and the single offset shift), so it is only compiled when that
 * feature is present too.  See docs/VREG.md section 10.5. */
#ifndef ARKCC_FEATURE_OPT_VREG
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_OPT_REGALLOC
#   define ARKCC_FEATURE_OPT_VREG      0   /* 板上裁掉；且必须与 regalloc 同时在场 */
# else
#   define ARKCC_FEATURE_OPT_VREG      1
# endif
#endif
/* ARKCC_FEATURE_OPT_CONSTCACHE: -fopt-constcache (S3a), a function-level cache
 * for 32-bit constants.  A constant materialised c times costs 2c instructions;
 * materialising it once at function entry into a callee-saved register and
 * copying it per use costs 2 + c plus one wider PUSH/POP, so the net gain is
 * c - 4 and the threshold is c >= 5.  It rides on the -fopt-regalloc frame
 * machinery (that pass owns the PUSH/POP widening and the one-and-only offset
 * shift), so it is only compiled when the regalloc feature is present too.
 * See docs/OPERAND_ALLOC.md section 3. */
#ifndef ARKCC_FEATURE_OPT_CONSTCACHE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_OPT_REGALLOC
#   define ARKCC_FEATURE_OPT_CONSTCACHE 0   /* 板上裁掉；且必须与 regalloc 同时在场 */
# else
#   define ARKCC_FEATURE_OPT_CONSTCACHE 1
# endif
#endif
/* ARKCC_FEATURE_OPT_LITPOOL: -fopt-litpool puts 32-bit constants in a
 * literal pool at the end of the function instead of materialising each one
 * with a MOVW/MOVT pair (see docs/LITPOOL.md).  The pass needs one 4096-entry
 * line table (~16 KB BSS) and the assembler learns one instruction form
 * ("LDR rd, <.Llabel>"), so it stays off the STM32 profile for the same reason
 * as the other text passes: a board build that ships the default configuration
 * never enters the pass. */
#ifndef ARKCC_FEATURE_OPT_LITPOOL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_LITPOOL   0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_LITPOOL   1
# endif
#endif
#ifndef ARKCC_FEATURE_OPT_COPYPROP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_COPYPROP   0
# else
#   define ARKCC_FEATURE_OPT_COPYPROP   1
# endif
#endif
/* ARKCC_FEATURE_OPT_LIVE: -fopt-live, liveness-driven register cleanup.  It
 * builds a control-flow graph and a ~1.5 MB static workspace, so it is kept
 * off the STM32 profile; MCU builds simply cannot afford the tables. */
#ifndef ARKCC_FEATURE_OPT_LIVE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_LIVE      0
# else
#   define ARKCC_FEATURE_OPT_LIVE      1
# endif
#endif
/* ARKCC_FEATURE_OPT_COALESCE: -fopt-coalesce, local copy coalescing.  A
 * straight-line `MOV rD, rS` whose uses can all read rS instead is deleted and
 * the uses are renamed; the proof is the liveness the -fopt-live pass already
 * computes (rD must not be live past the last renamed use, rS must not be
 * written inside the run).  No extra tables: it rides on lv_pass(). */
#ifndef ARKCC_FEATURE_OPT_COALESCE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_OPT_LIVE
#   define ARKCC_FEATURE_OPT_COALESCE   0   /* 板上裁掉；且必须与 live 同时在场（骑在 lv_pass 上） */
# else
#   define ARKCC_FEATURE_OPT_COALESCE   1
# endif
#endif
/* ARKCC_FEATURE_OPT_SPILL: -fopt-spill, cross-block stack round trips.  A
 * `PUSH {rX}` whose only reader on every path is a later `POP {rX}` is a
 * copy routed through memory; deleting both halves changes no value and no
 * stack balance.  It rides on the control-flow graph and the liveness
 * helpers -fopt-live builds, so it is trimmed together with them, and it is
 * off by default: measured 2.9% of instructions, below the 4% S10 asked for
 * (docs/EXPR_MODEL.md S10). */
#ifndef ARKCC_FEATURE_OPT_SPILL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_OPT_LIVE
#   define ARKCC_FEATURE_OPT_SPILL     0   /* 板上裁掉；且骑在 live 的 CFG/活跃性辅助上 */
# else
#   define ARKCC_FEATURE_OPT_SPILL     1
# endif
#endif
#ifndef ARKCC_FEATURE_OPT_INLINE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_INLINE    0   /* Trim auto-inline on STM32 (costs Flash) */
# else
#   define ARKCC_FEATURE_OPT_INLINE    1
# endif
#endif
#ifndef ARKCC_FEATURE_OPT_VECTORIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_VECTORIZE 0   /* Trim SIMD vectorization on STM32 */
# else
#   define ARKCC_FEATURE_OPT_VECTORIZE 1
# endif
#endif

/* ARKCC_FEATURE_MEMLINT: the --warn-mem pass (return of an automatic address,
 * double free, use after free). See include/memlint.h and docs/MEMLINT.md.
 *
 * Trimmable by construction: it is a self-contained source file with no table
 * and no dynamic allocation (one ~900-byte stack frame per function analysed),
 * so "off" removes the whole thing from the image and "on" is affordable on a
 * target with a few KB of stack. It is off in the STM32 profile by default
 * because Flash is the scarce resource there (measured delta in docs/MEMLINT.md),
 * not because the pass needs memory; -DARKCC_FEATURE_MEMLINT=1 turns it back on
 * for an on-board build at the cost of that Flash.
 *
 * The runtime switch is separate and defaults to off on every profile, so the
 * shipped behaviour is unchanged even where the code is compiled in. */
#ifndef ARKCC_FEATURE_MEMLINT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_MEMLINT       0   /* Trim on the board: costs Flash */
# else
#   define ARKCC_FEATURE_MEMLINT       1
# endif
#endif

/* ARKCC_FEATURE_ENUMCHECK: the --warn-enum pass (a switch over an enum that
 * does not name every enumerator). See include/enumcheck.h and docs/ENUMCHECK.md.
 *
 * Trimmable by construction: one self-contained source file, no table, no
 * dynamic allocation -- two small arrays on the stack per switch analysed.
 * Off in the STM32 profile because Flash is the scarce resource there, not
 * because the check needs RAM; -DARKCC_FEATURE_ENUMCHECK=1 brings it back.
 *
 * The runtime switch (--warn-enum) is separate and defaults to off on every
 * profile, so the shipped behaviour is unchanged even where the code is
 * compiled in. */
#ifndef ARKCC_FEATURE_ENUMCHECK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_ENUMCHECK     0   /* Trim on the board: costs Flash */
# else
#   define ARKCC_FEATURE_ENUMCHECK     1
# endif
#endif

/* ARKCC_FEATURE_UNUSEDRESULT: the --warn-unused-result pass (a discarded
 * return value of a function declared warn_unused_result / __must_check).
 * See include/unusedresult.h and docs/UNUSEDRESULT.md.
 *
 * Trimmable by construction: one self-contained source file, no heap, one
 * pointer table (256 entries) on the stack. Off in the STM32 profile because
 * Flash is the scarce resource there, not because the check needs RAM;
 * -DARKCC_FEATURE_UNUSEDRESULT=1 brings it back.
 *
 * The runtime switch (--warn-unused-result) is separate and defaults to off on
 * every profile, so the shipped behaviour is unchanged even where the code is
 * compiled in. */
#ifndef ARKCC_FEATURE_UNUSEDRESULT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_UNUSEDRESULT 0   /* Trim on the board: costs Flash */
# else
#   define ARKCC_FEATURE_UNUSEDRESULT 1
# endif
#endif

/* ARKCC_FEATURE_MIR: the MIR checks -- --warn-unreachable,
 * --warn-unused-static and --warn-recursion. See include/mir.h,
 * include/mirpass.h and docs/MIR_CFG.md.
 *
 * One switch for three checks because they share src/mir.c: the graph
 * builders and the three readers are one module. Splitting the switch would
 * let a build carry a graph builder for a check it cannot run, which is the
 * false-alive shape this project keeps refusing.
 *
 * Trimmable by construction: two arrays on the arena per function analysed
 * (a block per leader plus one slot per instruction), no realloc, and the
 * Tarjan pass has an explicit frame stack so deep call graphs cannot blow a
 * 4 KB task stack. Off in the STM32 profile because Flash is the scarce
 * resource there, not because the checks need RAM;
 * -DARKCC_FEATURE_MIR=1 brings all three back.
 *
 * The runtime switches (--warn-unreachable, --warn-unused-static,
 * --warn-recursion) are separate and each defaults to off on every profile,
 * so the shipped behaviour is unchanged even where the code is compiled in. */
#ifndef ARKCC_FEATURE_MIR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_MIR           0   /* Trim on the board: costs Flash */
# else
#   define ARKCC_FEATURE_MIR           1
# endif
#endif
/* ARKCC_FEATURE_OPT_ALLOC: -fopt-alloc, V-4' stage A -- emit a function body
 * from IR through a real CFG allocator (liveness + linear scan + constant
 * residency) instead of the one-shot value stack.  Off by default, and when
 * off it must change not one byte.  It needs the MIR CFG (src/mir.c), so a
 * build without ARKCC_FEATURE_MIR cannot carry it; the driver then refuses
 * -fopt-alloc by name (C3900U) instead of accepting a switch that does
 * nothing.  See docs/EXPR_MODEL.md section 43. */
#ifndef ARKCC_FEATURE_OPT_ALLOC
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_OPT_ALLOC 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_ALLOC 1
# endif
#endif

/* ARKCC_FEATURE_OPT_RSTACK: -fopt-rstack, the depth-2 expression stack
 * (docs/EXPR_MODEL.md section 49).  Extends --reg-top from "the top of the IR
 * stack lives in r0" to "the top two words live in r0/r1", so the left operand
 * of a binary expression no longer has to cross the machine stack.  It is a
 * change to the emitter, not a text pass; off by default, and when off the
 * text must be byte-identical.  Trimmable on its own: -DARKCC_FEATURE_OPT_RSTACK=0
 * makes the driver refuse the switch by name (C3900U) instead of accepting a
 * switch that does nothing. */
#ifndef ARKCC_FEATURE_OPT_RSTACK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_RSTACK 0  /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_RSTACK 1
# endif
#endif

/* ARKCC_FEATURE_OPT_VEMIT: -fopt-vemit, the S53 value-resident emitter.
 *
 * For a function it can model end to end (leaf, no 64-bit/float/complex,
 * value stack never deeper than four levels, joins agreeing on depth) the
 * IR value stack is emitted straight into r0..r3 instead of the machine
 * stack, so the PUSH/POP round trips are never written.  Off by default; off
 * means byte-identical text.  Trimmable on its own: -DARKCC_FEATURE_OPT_VEMIT=0
 * makes the driver refuse the switch by name (C3900U) instead of accepting a
 * switch that does nothing, and the board profile drops it (the census costs
 * a CFG per function).
 *
 * It needs the MIR CFG (src/mir.c): whole-function admission walks the
 * block graph to prove every join agrees on the value-stack depth.  A
 * build without ARKCC_FEATURE_MIR therefore cannot carry it -- and would
 * not link if it tried, since ve_can_take() calls mir_build() -- so the
 * derived default is off whenever MIR is off, on the same rule as
 * ARKCC_FEATURE_OPT_ALLOC above. */
#ifndef ARKCC_FEATURE_OPT_VEMIT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_OPT_VEMIT 0   /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_OPT_VEMIT 1
# endif
#endif

/* ARKCC_FEATURE_RMIR: the 0.9.2 register-machine IR (docs/EXPR_MODEL.md
 * section 55), alpha-1.  Builds the explicit three-address form of a function
 * -- every value a virtual register, every instruction naming its sources and
 * destination -- and verifies it (single assignment for temporaries, every use
 * dominated by its definition).  It emits nothing and changes no output byte;
 * it only measures, and only when ARKCC_RMIR_COV / ARKCC_RMIR_DUMP asks, so a
 * default build pays one getenv() per function and nothing else.
 *
 * It needs the MIR CFG (src/mir.c) to prove joins agree on the value stack, so
 * a build without ARKCC_FEATURE_MIR cannot carry it; the derived default is
 * off whenever MIR is off, on the same rule as ARKCC_FEATURE_OPT_ALLOC and
 * ARKCC_FEATURE_OPT_VEMIT above.  The board profile drops it as well. */
#ifndef ARKCC_FEATURE_RMIR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_RMIR 0        /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_RMIR 1
# endif
#endif

/* ARKCC_FEATURE_RM_EMIT: the 0.9.3 alpha-5 register-machine emitter
 * (-fopt-rmemit, docs/EXPR_MODEL.md section 74).  Takes a whole function
 * from the value form of RMIR and emits register code instead of the stack
 * machine, which is where the 1.67x against armcc lives (75% of the gap is
 * values that never sat in a register).  Off by default; a function it does
 * not model is left to the stack machine and the text is byte-identical to a
 * build without the switch.
 *
 * It reads RMIR, so a build without ARKCC_FEATURE_RMIR cannot carry it; the
 * derived default is off whenever RMIR is off, on the same rule as the rest
 * of the family above.  The board profile drops it as well. */
#ifndef ARKCC_FEATURE_RM_EMIT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_RMIR
#   define ARKCC_FEATURE_RM_EMIT 0     /* 板上裁掉：只在宿主/交叉编译用 */
# else
#   define ARKCC_FEATURE_RM_EMIT 1
# endif
#endif

/* ARKCC_FEATURE_SSA_EMIT: the S76 value-level emitter (-fopt-ssaemit).  It
 * builds on the same RMIR translation as ARKCC_FEATURE_RM_EMIT, takes the
 * value form (cross-block values merged by RM_PHI) and runs a local value
 * optimiser -- copy propagation, constant folding, redundant load removal,
 * common subexpression elimination and dead-definition removal -- over the
 * value form before allocation.  Off by default; a function it does not model
 * is left to the existing emitter and the text is byte-identical to a build
 * without the switch.  Cropped with RM_EMIT: it reuses its helpers. */
#ifndef ARKCC_FEATURE_SSA_EMIT
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_RM_EMIT
#   define ARKCC_FEATURE_SSA_EMIT 0
# else
#   define ARKCC_FEATURE_SSA_EMIT 1
# endif
#endif

/* ARKCC_FEATURE_OPT_BOT2: -fopt-bot2, per-function best-of-two between the
 * stack machine's text and the value form's (src/backend/arm/backend_arm.c).
 * Neither emitter is uniformly better and no scalar predicate separates them
 * (docs/EXPR_MODEL.md 77.5), so this switch emits both and keeps the shorter
 * one per function; by construction it cannot make any function longer.  It
 * builds on the value-form emitter, so it is cropped wherever that is. */
#ifndef ARKCC_FEATURE_OPT_BOT2
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_BOT2 0
# else
#   define ARKCC_FEATURE_OPT_BOT2 1
# endif
#endif

/* ARKCC_FEATURE_OPT_VREGIR: -fopt-vregir, S168 virtual-register form of
 * the value-form IR rewrite.  It builds on S167 (rme_3addr) and S139
 * (rme_gvn) and adds cross-branch hoisting of identical pure computations
 * to their deepest common dominator plus load CSE in the virtual-register
 * layer.  S167's retention gates are relaxed for this switch.  Cropped
 * wherever S167, GVN or SSA emit is cropped. */
#ifndef ARKCC_FEATURE_OPT_VREGIR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || \
     !ARKCC_FEATURE_OPT_3ADDR || !ARKCC_FEATURE_OPT_GVN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_VREGIR 0
# else
#   define ARKCC_FEATURE_OPT_VREGIR 1
# endif
#endif

/* ARKCC_FEATURE_OPT_FULLIR: -fopt-fullir, S169 full-coverage value-form IR
 * rewrite.  It lifts the two admission gates that kept whole functions on the
 * stack machine: interrupt handlers (is_irq) and indirect calls (the callee
 * arrives as args[0], is parked in r12, the Thumb bit is or'd in and the call
 * is BLX r12; an indirect *void* call still leaves one word on the IR stack
 * because irgen emits an IR_POP after it, matching the stack machine).  The
 * rewrite still runs through the same global linear-scan allocator
 * (rme_alloc).  Cropped wherever the value-form emitter is cropped. */
#ifndef ARKCC_FEATURE_OPT_FULLIR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_FULLIR 0
# else
#   define ARKCC_FEATURE_OPT_FULLIR 1
# endif
#endif

/* ARKCC_FEATURE_OPT_MEM2REG: -fopt-mem2reg, S170 mem2reg-level locals.
 * Lifts the two slot-admission rules that kept a C local in its frame:
 * a non-address-taken volatile cell, and negative slot operands that
 * only wait for rme_slotize to rename them (rme_slotize now runs before
 * rme_eligible under this switch).  Cropped wherever the value-form
 * emitter is cropped. */
#ifndef ARKCC_FEATURE_OPT_MEM2REG
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_MEM2REG 0
# else
#   define ARKCC_FEATURE_OPT_MEM2REG 1
# endif
#endif

/* ARKCC_FEATURE_OPT_BASEKEEP: -fopt-basekeep, S171 cross-call global base
 * and wide-constant residency.  Generalises S141 -fopt-gbase into the value
 * form: constants of one key are kept in a free callee-saved pool register
 * and materialised once in the prologue, so they survive the calls the
 * function makes.  Cropped wherever the value-form emitter is cropped. */
#ifndef ARKCC_FEATURE_OPT_BASEKEEP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_BASEKEEP 0
# else
#   define ARKCC_FEATURE_OPT_BASEKEEP 1
# endif
#endif

/* ARKCC_FEATURE_OPT_POOLRELOAD: -fopt-poolreload, S172 literal-pool
 * value residency.  Loads of the same pool constant (grouped by the
 * `.word` value, not the symbol name) are reloaded into one callee-saved
 * holder instead of being re-loaded from the pool on every use; the text
 * pass shares the CFG/liveness helpers (-fopt-keep family) and is cropped
 * wherever the value-form emitter is cropped. */
#ifndef ARKCC_FEATURE_OPT_POOLRELOAD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_POOLRELOAD 0
# else
#   define ARKCC_FEATURE_OPT_POOLRELOAD 1
# endif
#endif

/* ARKCC_FEATURE_OPT_CMPBASE: -fopt-cmpbase, S173 compare-chain constant
 * base subtraction.  `LDR rD, .Llit_v; CMP rX, rD; Bcc` chains sharing a
 * source and destination are rewritten to a single `SUB rD, rX, rBase`
 * (with rBase loaded once from the pool) plus `CMP rD, #(v - base)`.
 * Cropped wherever the value-form emitter is cropped. */
#ifndef ARKCC_FEATURE_OPT_CMPBASE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_CMPBASE 0
# else
#   define ARKCC_FEATURE_OPT_CMPBASE 1
# endif
#endif

/* ARKCC_FEATURE_OPT_LITNARROW: -fopt-litnarrow, S182 16-bit literal-pool
 * loads.  The assembler picks the 16-bit LDR literal T1 (01001 Rt imm8,
 * r0-r7, forward 0..1020 B from the aligned PC, step 4) for `LDR rd, label`
 * sites that fit instead of always emitting the 4-byte LDR.W.  Cropped in
 * the STM32 profile like the other assembler-level encoders. */
#ifndef ARKCC_FEATURE_OPT_LITNARROW
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OPT_LITNARROW 0
# else
#   define ARKCC_FEATURE_OPT_LITNARROW 1
# endif
#endif

/* ARKCC_FEATURE_OPT_LOWTMP: -fopt-lowtmp, S183 demote high-register
 * temporaries.  A backend text pass renames r12(ip) value chains (a pure
 * write of r12 and its uses in one basic block) to an idle r0-r3 register
 * when liveness proves that register dead, so the Thumb assembler can pick
 * the 16-bit encoding of the same instruction.  Cropped in the STM32 profile
 * like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_LOWTMP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_LOWTMP 0
# else
#   define ARKCC_FEATURE_OPT_LOWTMP 1
# endif
#endif
/* ARKCC_FEATURE_OPT_BOOLBR: -fopt-boolbr, S184 fuse ITE + two MOVcc boolean
 * materialization with the consumer CMP/CBZ branch.  A backend text pass
 * deletes the ITE block and consumer test and rewrites the branch onto the
 * original flags when rd is proven dead on both successors.  Cropped in the
 * STM32 profile like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_BOOLBR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_BOOLBR 0
# else
#   define ARKCC_FEATURE_OPT_BOOLBR 1
# endif
#endif
/* ARKCC_FEATURE_OPT_REG16: -fopt-reg16, S185 16-bit register forms and
 * two-address logic rewrite (high-reg demotion, 3-op logic -> 2-op, ANDS+Z
 * branch -> LSL, high-reg copy window).  Cropped in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_REG16
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_REG16 0
# else
#   define ARKCC_FEATURE_OPT_REG16 1
# endif
#endif
/* ARKCC_FEATURE_OPT_REG16B: -fopt-reg16b, S186 three-operand low-register
 * two-address expansion with D-web renaming and single-bit AND+CBZ/CBNZ
 * branch fusion.  Cropped in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_REG16B
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_REG16B 0
# else
#   define ARKCC_FEATURE_OPT_REG16B 1
# endif
#endif
/* ARKCC_FEATURE_OPT_CMPHOIST: -fopt-cmphoist, S187 wide compare-immediate
 * hoisting and compare-chain offset normalization.  Cropped in the STM32
 * profile like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_CMPHOIST
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_CMPHOIST 0
# else
#   define ARKCC_FEATURE_OPT_CMPHOIST 1
# endif
#endif
/* ARKCC_FEATURE_OPT_LATEFOLD: -fopt-latefold, S189 late folding (load zero-
 * extension merge, dead MOV/copy propagation, zero-index simplification,
 * constant folding, double-path safe CBZ re-scan, empty branch deletion).
 * Cropped in the STM32 profile like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_LATEFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_LATEFOLD 0
# else
#   define ARKCC_FEATURE_OPT_LATEFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_WIDTHFOLD: -fopt-widthfold, S190 width folding (UBFX
 * extraction merge, BIC inverted mask, two-address logic S-forms, branch-pair
 * reversal folding, dead stack-read deletion, late MOVW->MOV/CBZ, implicit-S
 * compare deletion, MUL two-operand and empty branch deletion).  Cropped in
 * the STM32 profile like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_WIDTHFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_WIDTHFOLD 0
# else
#   define ARKCC_FEATURE_OPT_WIDTHFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_BYTEFOLD: -fopt-bytefold, S191 byte folding (ITE boolean
 * assignment folding, AND #255 -> UXTB, dead MUL deletion, MOV copy
 * elimination, logic three-operand S-form rename).  Cropped in the STM32
 * profile like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_BYTEFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_BYTEFOLD 0
# else
#   define ARKCC_FEATURE_OPT_BYTEFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_SLIMFOLD: -fopt-slimfold, S192 slim folding (self-copy
 * MOV deletion, CMP #0 -> CBZ/CBNZ, zero literal-pool word elimination,
 * whole-function high-register rename, PUSH/POP high-register trimming,
 * dead stack frame deletion).  Cropped in the STM32 profile like the other
 * text-pass features. */
#ifndef ARKCC_FEATURE_OPT_SLIMFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_SLIMFOLD 0
# else
#   define ARKCC_FEATURE_OPT_SLIMFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_DEEPFOLD: -fopt-deepfold, S193 deep folding (high-register
 * reaching-def web downgrade, PUSH/POP trimming, strict two-address S-form
 * folding, MOVW small-constant and ADD address folding, TU-wide local
 * constant pool).  Cropped in the STM32 profile like the other text-pass
 * features. */
#ifndef ARKCC_FEATURE_OPT_DEEPFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_DEEPFOLD 0
# else
#   define ARKCC_FEATURE_OPT_DEEPFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_DUPFOLD: -fopt-dupfold, S194 duplicate folding (CFG-must
 * redundant LDR elimination, duplicate literal-pool word dedup, strict
 * terminator tail merging).  Reuses the S193 text-pass helpers, so it is
 * cropped together with S193 in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_DUPFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD
#   define ARKCC_FEATURE_OPT_DUPFOLD 0
# else
#   define ARKCC_FEATURE_OPT_DUPFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_THINFOLD: -fopt-thinfold, S195 thin folding (14-rule
 * conservative fixed-point text pass: dead blocks/dead writes/constant and
 * address folding/compare-zero fusion/IT MOVS/CSE/bittest/branch threading/
 * CBZ conversion).  Reuses the S193 text-pass helpers, so it is cropped
 * together with S193 in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_THINFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD
#   define ARKCC_FEATURE_OPT_THINFOLD 0
# else
#   define ARKCC_FEATURE_OPT_THINFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_MICROFOLD: -fopt-microfold, S196 micro folding (5-rule
 * fixed-order text pass: RMW chain merge, dominator redundant load
 * elimination, fallthrough branch elimination, conditional branch
 * inversion, and MOVW/MOVT to pool LDR).  Reuses the S193 text-pass helpers,
 * so it is cropped together with S193 in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_MICROFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD
#   define ARKCC_FEATURE_OPT_MICROFOLD 0
# else
#   define ARKCC_FEATURE_OPT_MICROFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_GUARDFOLD: -fopt-guardfold, S197 range-guarded equality
 * pruning (forward must-constant + unsigned-bounds + affine dataflow; dead
 * BEQ/CBZ deletion).  Reuses the S193 text-pass helpers, so it is cropped
 * together with S193 in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_GUARDFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD
#   define ARKCC_FEATURE_OPT_GUARDFOLD 0
# else
#   define ARKCC_FEATURE_OPT_GUARDFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_GUARDARM: -fopt-guardarm, S198 always-taken guard
 * folding (BNE/CBNZ whose equality is excluded by the S197 bounds dataflow
 * become direct fall-through and the dead arm block is deleted).  Shares
 * the S197 guardfold helpers, so it is cropped with them. */
#ifndef ARKCC_FEATURE_OPT_GUARDARM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD
#   define ARKCC_FEATURE_OPT_GUARDARM 0
# else
#   define ARKCC_FEATURE_OPT_GUARDARM 1
# endif
#endif
/* ARKCC_FEATURE_OPT_SLIMARM: -fopt-slimarm, S199 slim-arm folding (segmented
 * high->low register renaming with dominator-covered windows, bit-test fold,
 * CMP #-1 -> ADDS scratch, thin wrapper tail call, MOVW/MOVT literal pool).
 * Self-contained analysis, reuses only the S193 DfLines text helpers, so it is
 * cropped together with S193 in the STM32 profile. */
#ifndef ARKCC_FEATURE_OPT_SLIMARM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD
#   define ARKCC_FEATURE_OPT_SLIMARM 0
# else
#   define ARKCC_FEATURE_OPT_SLIMARM 1
# endif
#endif
/* ARKCC_FEATURE_OPT_TAILFOLD: -fopt-tailfold, S200 tail folding (stack reload
 * elimination, logical narrowing, temporary fold, bit-test fold, branch
 * inversion, low-source MOV copy elimination, literal pool zero/dup merge,
 * cross-function common tail merge).  Shares the S199 helpers, so it is
 * cropped together with SLIMARM. */
#ifndef ARKCC_FEATURE_OPT_TAILFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM
#   define ARKCC_FEATURE_OPT_TAILFOLD 0
# else
#   define ARKCC_FEATURE_OPT_TAILFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_LASTFOLD: -fopt-lastfold, S201 closing text pass
 * (commutative three-register short form, zero-register inversion fold).
 * Shares the S200 helpers, so it is cropped together with TAILFOLD. */
#ifndef ARKCC_FEATURE_OPT_LASTFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM || !ARKCC_FEATURE_OPT_TAILFOLD
#   define ARKCC_FEATURE_OPT_LASTFOLD 0
# else
#   define ARKCC_FEATURE_OPT_LASTFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_TRIMFOLD: -fopt-trimfold, S202 text pass (result
 * forwarding, copy forwarding, logical-immediate chain merge, leaf-function
 * frame elimination).  Shares the S200 helpers, so it is cropped together
 * with LASTFOLD. */
#ifndef ARKCC_FEATURE_OPT_TRIMFOLD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM || !ARKCC_FEATURE_OPT_TAILFOLD || !ARKCC_FEATURE_OPT_LASTFOLD
#   define ARKCC_FEATURE_OPT_TRIMFOLD 0
# else
#   define ARKCC_FEATURE_OPT_TRIMFOLD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_INLINE1: -fopt-inline1, S208 single-call-site static
 * inlining with direct argument stores into the callee parameter slots (IR
 * layer, inside opt_inline).  Shares the S200/S202 fold chain, so it is
 * cropped together with TRIMFOLD. */
#ifndef ARKCC_FEATURE_OPT_INLINE1
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM || !ARKCC_FEATURE_OPT_TAILFOLD || !ARKCC_FEATURE_OPT_LASTFOLD || !ARKCC_FEATURE_OPT_TRIMFOLD
#   define ARKCC_FEATURE_OPT_INLINE1 0
# else
#   define ARKCC_FEATURE_OPT_INLINE1 1
# endif
#endif
/* ARKCC_FEATURE_OPT_DEADLOAD: -fopt-deadload, S208 text-layer dead
 * load/definition elimination.  Shares the S200 Tlf helpers and the S202
 * guards, so it is cropped together with TRIMFOLD. */
#ifndef ARKCC_FEATURE_OPT_DEADLOAD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM || !ARKCC_FEATURE_OPT_TAILFOLD || !ARKCC_FEATURE_OPT_LASTFOLD || !ARKCC_FEATURE_OPT_TRIMFOLD
#   define ARKCC_FEATURE_OPT_DEADLOAD 0
# else
#   define ARKCC_FEATURE_OPT_DEADLOAD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_RELOAD: -fopt-reload, S208 text-layer redundant reload
 * elimination + copy propagation + MOVW->MOVS narrowing.  Shares the S200
 * Tlf helpers and the S202 guards, so it is cropped together with TRIMFOLD. */
#ifndef ARKCC_FEATURE_OPT_RELOAD
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM || !ARKCC_FEATURE_OPT_TAILFOLD || !ARKCC_FEATURE_OPT_LASTFOLD || !ARKCC_FEATURE_OPT_TRIMFOLD
#   define ARKCC_FEATURE_OPT_RELOAD 0
# else
#   define ARKCC_FEATURE_OPT_RELOAD 1
# endif
#endif
/* ARKCC_FEATURE_OPT_POOLSHARE: -fopt-poolshare, S181 TU-wide literal pool
 * sharing.  One pass over the finished TU text merges every function's
 * literal pool into one shared pool at the end of the unit, one word per
 * (value, linker marker, marker symbol), and redirects every LDR .Llit_*
 * site whose conservative reach bound fits the 4,095-byte literal window.
 * Cropped wherever -fopt-litpool is cropped (STM32 profile). */
#ifndef ARKCC_FEATURE_OPT_POOLSHARE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_OPT_LITPOOL
#   define ARKCC_FEATURE_OPT_POOLSHARE 0
# else
#   define ARKCC_FEATURE_OPT_POOLSHARE 1
# endif
#endif
/* ARKCC_FEATURE_OPT_CHAINPRED: -fopt-chainpred, S218 compare-chain
 * predication and chain-tail cleanup over the finished TU text (needs the
 * poolshare .Llit_ps_* labels, so it is cropped with POOLSHARE). */
#ifndef ARKCC_FEATURE_OPT_CHAINPRED
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_POOLSHARE
#   define ARKCC_FEATURE_OPT_CHAINPRED 0
# else
#   define ARKCC_FEATURE_OPT_CHAINPRED 1
# endif
#endif
/* ARKCC_FEATURE_OPT_TIDY: -fopt-tidy, S219 local peephole cleanup
 * (CMP #0+BEQ/BNE -> CBZ/CBNZ, dead flag setters, LDR+PUSH/POP re-pairing,
 * label tail folding, MOVW->MOVS, duplicate load/ALU deletion).  Built on
 * the S200 Tlf helpers, so it is cropped with DEEPFOLD/SLIMARM/TAILFOLD. */
#ifndef ARKCC_FEATURE_OPT_TIDY
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT || !ARKCC_FEATURE_OPT_POOLSHARE || !ARKCC_FEATURE_OPT_DEEPFOLD || !ARKCC_FEATURE_OPT_SLIMARM || !ARKCC_FEATURE_OPT_TAILFOLD
#   define ARKCC_FEATURE_OPT_TIDY 0
# else
#   define ARKCC_FEATURE_OPT_TIDY 1
# endif
#endif
/* ARKCC_FEATURE_OPT_EPIMERGE: -fopt-epimerge, S188 epilogue merge, tail-call
 * wrapper folding, zero-compare folding and self-copy deletion.  Cropped in
 * the STM32 profile like the other text-pass features. */
#ifndef ARKCC_FEATURE_OPT_EPIMERGE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_SSA_EMIT
#   define ARKCC_FEATURE_OPT_EPIMERGE 0
# else
#   define ARKCC_FEATURE_OPT_EPIMERGE 1
# endif
#endif
/* ARKCC_FEATURE_IPO: --ipo / -flto, whole-program compilation (src/ipo.c).
 *
 * One front end run per input file inside one process, all units' IR
 * accumulated in one program, then a single codegen.  What it buys over
 * one-object-per-file + -link is the only thing the linker cannot do:
 * cross-file optimisation.  An ARKOBJ2 object carries machine code, a symbol
 * table and relocations; the IR is gone by the time -link sees it, so
 * inlining, unused-static removal and constant propagation have no subject
 * there.
 *
 * Trimmable by construction: the code lives in src/ipo.c behind this switch
 * and ark_ipo_compile() keeps its symbol (it refuses with C3900U) when the
 * switch is 0, so a build that cannot do it says so instead of pretending.
 * OFF in the STM32 profile: whole-program mode needs every unit's IR alive at
 * once, and the board's arena is 128 KB for one unit already.
 * -DARKCC_FEATURE_IPO=1 brings it back.
 *
 * The runtime switch is separate and defaults to off, so the shipped
 * behaviour is unchanged even where the code is compiled in. */
#ifndef ARKCC_FEATURE_IPO
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_IPO           0   /* Trim on the board: pool size */
# else
#   define ARKCC_FEATURE_IPO           1
# endif
#endif
/* ARKCC_FEATURE_PIPELINE_DUMP: the strings and the printer behind
 * --print-pipeline.  The stage tables and the execution loop are compiled in
 * unconditionally -- src/pipeline.c is the driver now, not an optional pass --
 * so only the human-readable half is trimmed on the board.  Turning this off
 * makes --print-pipeline refuse with C3900U instead of printing an empty
 * table, which is the only honest behaviour for a query this build cannot
 * answer. */
/* ARKCC_FEATURE_OBJ_IR: the IR payload in an ARKOBJ2 object (`-c --obj-ir`)
 * and link-time optimisation over those payloads (`-link --lto`).
 *
 * What it is: an object normally carries machine code, symbols and
 * relocations, and the IR is consumed by codegen and thrown away.  That is
 * why the linker can only concatenate and patch -- cross-file inlining and
 * constant propagation have no subject there.  --ipo solves it by compiling
 * every file in one process, which requires all the sources at once.  --obj-ir
 * solves the same problem on the object path: the serialised IR rides along
 * in the object (after the relocation table, so older readers are unaffected),
 * and `-link --lto` re-compiles the merged IR instead of patching code.
 *
 * OFF in the STM32 profile: the payload needs a per-unit IR-sized buffer and
 * a whole-program merge, and the board's arena holds one unit already.
 * -DARKCC_FEATURE_OBJ_IR=1 brings it back.
 *
 * Both runtime switches default to off, so a build with the feature compiled
 * in behaves exactly as before unless asked. */
#ifndef ARKCC_FEATURE_OBJ_IR
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_OBJ_IR         0
# else
#   define ARKCC_FEATURE_OBJ_IR         1
# endif
#endif

#ifndef ARKCC_FEATURE_PIPELINE_DUMP
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_PIPELINE_DUMP 0
# else
#   define ARKCC_FEATURE_PIPELINE_DUMP 1
# endif
#endif


/* ===========================================================================
 * 6. ARMCC 5 compatibility
 *
 * These are ALWAYS enabled: STM32 user code (CMSIS, HAL, startup) depends on
 * armcc 5 syntax (__irq, __weak, __packed, __asm, #pragma pack, scatter .sct).
 * Trimming these would break compilation of STM32 programs.
 * ========================================================================= */
#define ARKCC_FEATURE_ARMCC_ASM_FUNC  1   /* __asm function body */
#define ARKCC_FEATURE_ARMCC_PRAGMA    1   /* #pragma compatibility */
#define ARKCC_FEATURE_ARMCC_KEYWORDS  1   /* __irq/__weak/__naked etc. */
#define ARKCC_FEATURE_ENUM_IS_INT     1   /* --enum_is_int / -fenum-is-int */
#define ARKCC_FEATURE_SCATTER         1   /* scatter load description file parsing */

/* ===========================================================================
 * 7. Diagnostics
 *
 * DIAG_SINK is the only part of the diagnostic layer that needs stdio (the
 * --errors=<file> sink). On STM32 there is no stdio, so diagnostics go to
 * ark_log() only and diag_open_sink() reports failure.
 * ========================================================================= */
/* DIAG is the master switch for the diagnostic layer (codes, layout, echo,
 * caret, counting, suppression, --errors sink, the generated message table).
 *
 *   1  the shipped behaviour: armcc-compatible presentation (docs/DIAGNOSTICS.md)
 *   0  minimal last resort for footprint-sensitive builds: every entry point
 *      keeps its signature, but a message is printed as one ark_log() line --
 *      no code, no source echo, no caret, no summary, no suppression, no sink,
 *      and src/diag_msg_table.c compiles to nothing. Errors and warnings are
 *      still counted, so the driver's exit code is unchanged.
 *
 * Default 1. The switch exists so the layer can be measured and removed; it is
 * not a runtime option (a runtime flag would have to keep all the code). */
/* ---------------------------------------------------------------------------
 * 0.8.0 预处理器的三处可配置点
 *
 * 三项都遵守同一条纪律：默认关闭时编译产物与旧行为逐字节相同；打开后必须
 * 有真正走到该分支的用例（见 tests/features/）。
 *
 *  ARKCC_FEATURE_MACRO_REDEF_CHECK  C99 6.10.3p2：同名宏的重定义只有在「形式、
 *                                   形参、替换列表全部相同」时才合法，否则要
 *                                   告警。arkc 之前一律静默覆盖。
 *  ARKCC_FEATURE_MACRO_BODY_DYN     替换文本超过栈缓冲时改为从内存池翻倍扩容，
 *                                   不再截断。硬上限由 ARKCC_MACRO_BODY_MAX 定。
 *  ARKCC_MAX_INC_FILES              -MMD 依赖文件能记录的 #include 个数。之前固定
 *                                   64 且超出后静默丢弃。
 *  ARKCC_FEATURE_CAST_F64F32        float<->double 之间插入 IR_F2F。关掉时恢复
 *                                   旧行为（不插转换节点，两种精度被当成同一表示）。
 *  ARKCC_FEATURE_FCONST_FOLD        浮点常量表达式折叠。关掉时全局浮点初值回到
 *                                   "求不出值就写 0"的旧路径。
 * ------------------------------------------------------------------------- */
/* 0.8.0 的新开关（默认值就是“新行为是否默认生效”的答案）：
 *   ARKCC_FEATURE_OPT_DCE_CFG    基本块级可达性 DCE。默认 0：线性 DCE 已足够，
 *                                CFG 版要用户显式 --dce-cfg 打开。
 *   ARKCC_FEATURE_ARM_RELOC_DATA 多目标文件的数据段可搬迁。默认 0：需要
 *                                --reloc-data，老的单对象流程逐字节不变。
 *   ARKCC_FEATURE_OPT_REG_TOP    栈顶值常驻 r0。默认 0：--reg-top 打开。
 *   ARKCC_FEATURE_RT_LAZY        运行库按需发射。默认 0：--rt-lazy 打开。
 *   ARKCC_FEATURE_ASM_EXTRA      汇编器扩展指令集。默认 0：--asm-extra 打开。 */
/* 编译期：这几段代码是否进入产物。板上（STM32_MIN）默认裁掉以省 Flash；
 * 宿主/交叉编译保留，于是运行时开关 --xxx 才有的可开。
 * 运行时的默认值一律是 0（见 config.c），所以默认行为与旧版本逐字节相同。
 *
 * 例外：ARKCC_FEATURE_ARM_RELOC_DATA 在板上也必须编进去。它不是"省 Flash 的
 * 优化项"，而是"多目标文件能不能链接"的硬条件——板上 build 的最小演示就是
 * 两个 .c 各带 .data 链成一个镜像。裁掉它的后果不是"这个开关无效"，而是
 * 后端不发 .arkdata 站点（emit_mov_addr32 的 marked 分支整个被编译掉），
 * 链接期 ld_relocate_data 于是 patch 到 0 个站点、报 "declares data but
 * carries no relocatable address"，而运行时 --reloc-data 明明已经 on。
 * 当时把它当成"可选优化"裁掉，正是板上 m2-cross-tu-link 反复失败的真因。
 * 代价很小（一个分支 + 标记发射），运行时不打开时输出仍逐字节不变。 */
#ifndef ARKCC_FEATURE_OPT_DCE_CFG
#   if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#       define ARKCC_FEATURE_OPT_DCE_CFG      0
#   else
#       define ARKCC_FEATURE_OPT_DCE_CFG      1
#   endif
#endif
#ifndef ARKCC_FEATURE_ARM_RELOC_DATA
#   define ARKCC_FEATURE_ARM_RELOC_DATA       1
#endif
/* 0.8.0: 段内绝对地址也能交给链接器修正（--reloc-text）。
 *
 * 后端把 g_flash_base + offset 直接编进 MOVW/MOVT，于是"这个对象会被链接到
 * 哪里"在编译期就被写死在指令里。单对象、且基址恰好等于 LR 基址时没问题；
 * 多对象拼接、或镜像被装到别处时那些地址全部偏掉——字符串字面量（.rodata）
 * 最明显，因为它既不是全局变量、也没有跨对象符号可用来解析。
 *
 * 打开后：本地 label 的 LDR rd, =label 记一条 type 12 重定位，对象尾部附一个
 * __arkcc_text_base 符号告诉链接器"我是按哪个基址编的"，链接器再用
 * (它给这个对象的基址 - 那个基址) 去 patch 那对 MOVW/MOVT。
 *
 * 与 ARKCC_FEATURE_ARM_RELOC_DATA 不同，这一项要编进板端产物：板上 build
 * 命令正是靠它把两个对象里的字面量地址纠正过来。代码量很小（一个分支 +
 * 一次 patch 循环），所以 STM32_MIN 也保留；真正的开关是运行时的
 * --reloc-text，默认 0，关掉时一个字节都不变。 */
#ifndef ARKCC_FEATURE_ARM_RELOC_TEXT
#   define ARKCC_FEATURE_ARM_RELOC_TEXT       1
#endif
#ifndef ARKCC_FEATURE_OPT_REG_TOP
#   define ARKCC_FEATURE_OPT_REG_TOP          1
#endif
#ifndef ARKCC_FEATURE_RT_LAZY
#   define ARKCC_FEATURE_RT_LAZY              1
#endif
/* 手写汇编才用得到的形态（VLDM/VSTM/VPUSH/VPOP 多寄存器存取）。后端自己
 * 从来不发射它们，所以板端裁掉只损失"能汇编手写的 .s"，不损失"能编译 .c"；
 * 裁掉时这几条助记符会明确报"not compiled into this build"，而不是变成
 * unknown mnemonic 让人以为拼错了。 */
#ifndef ARKCC_FEATURE_ASM_VFP_LDSTM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_ASM_VFP_LDSTM   0
# else
#   define ARKCC_FEATURE_ASM_VFP_LDSTM   1
# endif
#endif

#ifndef ARKCC_FEATURE_ASM_EXTRA
#   define ARKCC_FEATURE_ASM_EXTRA            1
#endif

#ifndef ARKCC_FEATURE_SCATTER_CHECK
#   define ARKCC_FEATURE_SCATTER_CHECK    1   /* 分散文件布局校验 */
#endif
#ifndef ARKCC_FEATURE_BUILD_TIME
#   define ARKCC_FEATURE_BUILD_TIME       1   /* --build-date/--build-time/--source-date-epoch */
#endif

#ifndef ARKCC_FEATURE_CAST_F64F32
#   define ARKCC_FEATURE_CAST_F64F32      1   /* float<->double 插 IR_F2F */
#endif

#ifndef ARKCC_FEATURE_FCONST_FOLD
#   define ARKCC_FEATURE_FCONST_FOLD      1   /* 浮点常量表达式折叠 */
#endif

#ifndef ARKCC_FEATURE_MACRO_REDEF_CHECK
#   define ARKCC_FEATURE_MACRO_REDEF_CHECK 1
#endif

/* ARKCC_FEATURE_EOF_NL_WARN: armcc's #1-D "last line of file ends without a
 * newline". Default 1 on every profile: a build that reports a different set
 * of warnings than armcc on the same sources is not a drop-in replacement, and
 * this one costs one pass over each file's bytes at read time.
 *
 * Set to 0 to get back the 0.8.6 behaviour exactly (no #1-D, warning counts as
 * before). Both directions are asserted by tests/run_diag_tests.py
 * (eofnewline*), which fails if the warning is missing or misplaced. */
#ifndef ARKCC_FEATURE_EOF_NL_WARN
#   define ARKCC_FEATURE_EOF_NL_WARN      1
#endif

/* ARKCC_FEATURE_LINE_MAP: report a diagnostic at the file and line the user
 * wrote, even when the text the lexer saw came from a header or from after an
 * `#if 0` block: the preprocessor records where each buffer line came from
 * (include/srcmap.h) and the diagnostic layer translates the position when it
 * prints. Nothing the lexer counts moves, so no `.loc` directive and no object
 * byte changes.
 *
 * Set to 0 to get back the old buffer-relative numbering exactly (an error in
 * a header named the main file with a concatenated line number).
 * tests/run_srcmap_tests.py asserts both directions. */
#ifndef ARKCC_FEATURE_LINE_MAP
#   define ARKCC_FEATURE_LINE_MAP         1
#endif

#ifndef ARKCC_FEATURE_MACRO_BODY_DYN
#   define ARKCC_FEATURE_MACRO_BODY_DYN    1
#endif

#ifndef ARKCC_MACRO_BODY_MAX
#   if ARKCC_PROFILE == ARKCC_PROFILE_HOST_FULL || ARKCC_PROFILE == ARKCC_PROFILE_CROSS_COMPILE
#       define ARKCC_MACRO_BODY_MAX (1024 * 1024)   /* 1 MiB：池是 64 MB，够大 */
#   else
#       define ARKCC_MACRO_BODY_MAX 16383           /* 板端池只有 80 KB，守住 16 KB */
#   endif
#endif

#ifndef ARKCC_MAX_INC_FILES
#   if ARKCC_PROFILE == ARKCC_PROFILE_HOST_FULL
#       define ARKCC_MAX_INC_FILES 1024
#   else
#       define ARKCC_MAX_INC_FILES 64
#   endif
#endif

#ifndef ARKCC_FEATURE_DIAG
#   define ARKCC_FEATURE_DIAG 1
#endif

#if !ARKCC_FEATURE_DIAG
#   undef  ARKCC_FEATURE_DIAG_SINK
#   define ARKCC_FEATURE_DIAG_SINK 0
#endif
#ifndef ARKCC_FEATURE_DIAG_SINK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_DIAG_SINK  0   /* no stdio on the target */
# else
#   define ARKCC_FEATURE_DIAG_SINK  1
# endif
#endif

/* ===========================================================================
 * 8. Runtime memory budget (tunable per profile)
 *
 * These are pool/buffer sizes for arkcc's own arena allocator.
 * STM32 profile uses smaller pools to fit in RAM budget.
 * Override via -DARK_POOL_SIZE=... etc. on the command line if needed.
 * ========================================================================= */
#ifndef ARK_POOL_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_POOL_SIZE          (64 * 1024)     /* 64 KB arena for STM32 (was 128K to fit 512KB AXI) */
# else
#   define ARK_POOL_SIZE          (256 * 1024 * 1024) /* 256 MB for host: the
                                                   * -link path carves two
                                                   * ARK_LINK_BUF_SIZE buffers
                                                   * out of this arena, so at
                                                   * 64 MB arena + 64 MB link
                                                   * buffer the first -link
                                                   * aborted with "memory pool
                                                   * exhausted" before reading
                                                   * a single object */
# endif
#endif
/* The host -link path allocates its two image buffers from the arena:
 * they are not static arrays, because 2 x ARK_LINK_BUF_SIZE of zeroed .bss is
 * dead weight in every non-link run.  That makes ARK_LINK_BUF_SIZE a hard
 * constraint on ARK_POOL_SIZE -- and the failure mode was "memory pool
 * exhausted" with no hint of which knob to turn, so it is a build error now. */
#if ARK_POOL_SIZE < 2 * ARK_LINK_BUF_SIZE
#error "ARK_POOL_SIZE must be at least 2 * ARK_LINK_BUF_SIZE (the -link path allocates both image buffers from the arena)"
#endif

#ifndef ARK_SRC_BUF_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_SRC_BUF_SIZE       (32 * 1024)     /* 32 KB source buffer.
                                                   * g_src lives in .ark_buf (SDRAM, UNINIT), so
                                                   * this costs no flash and no AXI RAM.  16 KB was
                                                   * measured short: the AEABI runtime the board has
                                                   * to compile itself (stdlib/src/arm/aeabi.c) is
                                                   * 17.8 KB, and `runtime` answered "input file is
                                                   * 17847 bytes, larger than the 16384-byte source
                                                   * buffer" -- a silent gap, not a compile error. */
# else
#   define ARK_SRC_BUF_SIZE       (4 * 1024 * 1024) /* 4 MB source buffer.
                                                     * 1 MB was measured short: this compiler
                                                     * self-hosts, and src/backend/arm/
                                                     * backend_arm.c passed 1.4 MB, so
                                                     * `make test-x86-64-selfhost` answered
                                                     * "input file is 1489621 bytes, larger
                                                     * than the 1048576-byte source buffer".
                                                     * g_src is a static array (host), so a
                                                     * larger buffer only costs .bss. */
# endif
#endif
#ifndef ARK_ASM_BUF_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_ASM_BUF_SIZE     (256 * 1024)      /* 256 KB asm buffer.
                                                   * g_asm lives in .ark_buf (SDRAM, UNINIT),
                                                   * so the size is not a flash or AXI cost.
                                                   * 64 KB was measured short: -O0 assembly for
                                                   * the AEABI runtime (stdlib/src/arm/aeabi.c,
                                                   * 17.8 KB of source) is 92,259 bytes, and the
                                                   * overflow used to be *silent* -- the text was
                                                   * cut mid-line and the assembler answered
                                                   * "unknown mnemonic P" instead of "buffer too
                                                   * small".  *_emit now refuses (see compiler.c). */
# else
#   define ARK_ASM_BUF_SIZE      (16 * 1024 * 1024) /* 16 MB asm buffer.
                                                      * 8 MB was measured short: the x86_64
                                                      * emission for src/backend/arm/
                                                      * backend_arm.c (1.5 MB of source) is
                                                      * 11,629,818 bytes, so the old 8 MB
                                                      * buffer answered "the x86_64 backend's
                                                      * output is larger than the 8388608-byte
                                                      * assembly buffer".  16 MB leaves 1.4x
                                                      * headroom.  g_asm is a static array, so
                                                      * host RAM is the only cost. */
# endif
#endif
#ifndef ARK_CODE_BUF_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_CODE_BUF_SIZE     (32 * 1024)      /* 32 KB code buffer */
# else
#   define ARK_CODE_BUF_SIZE     (24 * 1024 * 1024) /* 24 MB code buffer.  4 MB was
                                                     * measured short: one TU of this
                                                     * compiler (src/backend/arm/
                                                     * backend_arm.c) encodes to
                                                     * 16,885,468 bytes of x86-64, and
                                                     * the assembler now refuses instead
                                                     * of truncating, so the old 4 MB
                                                     * answered "the 'x86_64' backend's
                                                     * encoding does not fit the
                                                     * 4194304-byte code buffer".
                                                     * g_code is a static array (host),
                                                     * so only .bss grows. */
# endif
#endif
#ifndef ARK_LINK_BUF_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_LINK_BUF_SIZE     (16 * 1024)      /* 16 KB: holds the largest object read
                                                   * and the linked image on the board */
# else
#   define ARK_LINK_BUF_SIZE     (64 * 1024 * 1024) /* 64 MB: a real STM32H743
#                                        * image is 1-2 MB, and this buffer
#                                        * holds both the largest object and
#                                        * the linked image (host only).
                                        * 64 MB because a self-hosted
                                        * arkcc link is 15 MB of
                                        * objects plus a 15 MB image;
                                        * at 8 MB that link failed on
                                        * the buffer, not on the code */
# endif
#endif
#ifndef ARK_OBJ_BUF_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_OBJ_BUF_SIZE      (16 * 1024)      /* 16 KB: a hello-world object is 4.2 KB;
                                                   * at 4 KB the symbol table silently wrote
                                                   * 66 bytes past the end of obj_buf */
# else
#   define ARK_OBJ_BUF_SIZE      (ARK_CODE_BUF_SIZE + 2 * 1024 * 1024)
                                                   /* object = 12 + code + symtab +
                                                    * relocs, so it is bounded by the
                                                    * code buffer, not the asm buffer.
                                                    * Measured on backend_arm.c: 16,885,468
                                                    * code + 101,815 of tables.  A
                                                    * 2 MB margin covers a table-heavy
                                                    * unit and still refuses loudly
                                                    * (write_ark_obj checks). */
# endif
#endif

/* Preprocessor buffer sizes (used by preproc.c). STM32 uses smaller buffers
 * to fit in the AXI SRAM budget. */
#ifndef PP_BUF_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define PP_BUF_SIZE           (64 * 1024)      /* 64 KB preprocessed output */
# else
#   define PP_BUF_SIZE           (4 * 1024 * 1024) /* 4 MB */
# endif
#endif
#ifndef PP_MAX_INC_DEPTH
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define PP_MAX_INC_DEPTH      8                /* 8 levels of #include nesting */
# else
#   define PP_MAX_INC_DEPTH      32
# endif
#endif

/* ARM backend symbol/relocation table sizes. STM32 self-hosted builds only
 * compile small programs, so 1024 entries are plenty. */
#ifndef ARM_MAX_SYMBOLS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARM_MAX_SYMBOLS       1024
# else
#   define ARM_MAX_SYMBOLS       4096
# endif
#endif
#ifndef ARM_MAX_RELOCS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARM_MAX_RELOCS        1024
# else
#   define ARM_MAX_RELOCS        4096
# endif
#endif
#ifndef ARM_MAX_GVARS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARM_MAX_GVARS         512
# else
#   define ARM_MAX_GVARS         2048
# endif
#endif

/* Binary linker tables. A symbol that did not fit used to be dropped without
 * a word, which made -link build an image whose Reset_Handler was missing (no
 * vector table) while still exiting 0; exceeding them is now a hard link
 * error, so the fix is to raise these. LdSym / LdReloc are ~136 bytes each. */
#ifndef ARK_LINK_MAX_SYMS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_LINK_MAX_SYMS     512
# else
#   define ARK_LINK_MAX_SYMS     16384
# endif
#endif
#ifndef ARK_LINK_MAX_RELOCS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_LINK_MAX_RELOCS   512
# else
#   define ARK_LINK_MAX_RELOCS   16384
# endif
#endif

/* Report assembler references that no label in the current translation unit
 * can satisfy. With -c (object) mode this is the NORMAL case: the symbol is
 * cross-object and has been recorded as a relocation for -link, so reporting
 * it as an error only makes noise and sets a failing exit code on a file that
 * produced a perfectly good object. Default 0 = stay quiet, -link reports the
 * symbols that really stay unresolved. Set to 1 to debug a missing *local*
 * label (e.g. a codegen bug that loses a label). */
#ifndef ARK_DIAG_UNRESOLVED_LOCAL
# define ARK_DIAG_UNRESOLVED_LOCAL 0
#endif

/* ===========================================================================
 * 9. 容量上限 -- host is complete, the board trims by configuration
 *
 * 原则：**宿主/交叉编译不许有会挡住真实工程的人为上限**；板端的每一处上限都是
 * 一个可 -D 覆盖的宏，裁剪掉的是"这张板子放不下的量"，不是"语言能力"。
 *
 * 每一项都在越界时**报错并拒绝产出**（不是静默丢弃），所以把数字调小只是
 * 更早失败，不会生成一个看起来成功的错镜像。
 *
 * 覆盖方法（板端裁剪的正式入口）：
 *     make CFLAGS+="-DARK_LINK_MAX_OBJS=32 -DARK_PP_MAX_INC_DIRS=8"
 * ========================================================================= */
/* -link 一次能合并的目标文件个数。宿主 1024（真实 STM32 工程常见 100~300 个），
 * 板端 64。超过就报错，而不是静默跳过按对象的 RAM 处理。 */
#ifndef ARK_LINK_MAX_OBJS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_LINK_MAX_OBJS     64
# else
#   define ARK_LINK_MAX_OBJS     1024
# endif
#endif
/* -I 搜索路径条数。旧实现满 16 条后**静默丢弃**，症状是
 * "cannot open source input file"；宿主给 128。 */
#ifndef ARK_PP_MAX_INC_DIRS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_PP_MAX_INC_DIRS   16
# else
#   define ARK_PP_MAX_INC_DIRS   128
# endif
#endif
/* -D 预定义宏条数。宿主 512（Makefile 驱动的工程常常一次给几十上百个），
 * 板端 64，可 -D 覆盖。 */
#ifndef ARK_MAX_PRE_DEFINES
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_MAX_PRE_DEFINES   64
# else
#   define ARK_MAX_PRE_DEFINES   512
# endif
#endif
/* 一个声明里最多的数组维数（C 标准只要求支持实现定义的上限）。宿主 16 / 板端 8。 */
#ifndef ARK_MAX_ARRAY_DIMS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_MAX_ARRAY_DIMS    8
# else
#   define ARK_MAX_ARRAY_DIMS    16
# endif
#endif
/* 一个函数里“按值返回大结构体（struct/union，size > 8）的调用站点”个数上限。
 * 每个站点在后端要给调用者帧里开一块结果缓冲，所以这是**调用点**计数，
 * 不是函数个数、也不是嵌套深度；超了报错而不是少开一块缓冲。
 * 宿主 256 / 板端 64。 */
#ifndef ARK_MAX_SRET_FUNCS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_MAX_SRET_FUNCS    64
# else
#   define ARK_MAX_SRET_FUNCS    256
# endif
#endif
/* --scatter 里能跟踪的命名段个数（#pragma arm section / __attribute__((section)) 的落点）。 */
#ifndef ARK_MAX_CUSTOM_SECTIONS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_MAX_CUSTOM_SECTIONS 16
# else
#   define ARK_MAX_CUSTOM_SECTIONS 128
# endif
#endif
/* -target c 后端：函数内标签数上限（只影响宿主上的可读性调试输出）。 */
#ifndef ARK_C_MAX_LABELS
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_C_MAX_LABELS      4096
# else
#   define ARK_C_MAX_LABELS      16384
# endif
#endif
/* 符号表哈希桶数。只影响查找速度：128 桶在几千个符号时退化成链表扫描。 */
#ifndef ARK_SYM_HASH_SIZE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARK_SYM_HASH_SIZE     128
# else
#   define ARK_SYM_HASH_SIZE     4096
# endif
#endif
/* ---------------------------------------------------------------------------
 * 0.8.6 循环优化：LICM 与完全展开
 *
 * 两者都靠 MIR 的自然循环检测，所以 MIR 被裁掉时它们也必须跟着裁掉——
 * 没有 CFG 就没有环路可言，留着只会编出一个“开关能开、但永远不动”的假选项。
 *
 * 运行时默认一律关（见 config.c）：不开 --licm / --unroll 时产出的镜像与
 * 不含这个文件的构建逐字节相同。
 * ------------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_LICM
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_LICM          0   /* 板端/无 MIR：裁掉省 Flash */
# else
#   define ARKCC_FEATURE_LICM          1
# endif
#endif
#ifndef ARKCC_FEATURE_UNROLL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_UNROLL        0
# else
#   define ARKCC_FEATURE_UNROLL        1
# endif
#endif
/* 完全展开的规模上限：展开份数由 --size-weight 的表格给出（src/config.c，
 * 默认权重 5 对应历史值 8），被复制的循环体指令数仍由常量决定。超过任何一条
 * 都不展开——宁可保留循环，也不把函数膨胀成看不懂的样子。 */
#ifndef ARK_UNROLL_MAX_BODY
#   define ARK_UNROLL_MAX_BODY        64
#endif
/* ---------------------------------------------------------------------------
 * 0.9.1 块尾合并（块级 cross-jump）
 *
 * 只需要 MIR 的基本块划分，所以 MIR 被裁掉时它也必须跟着裁掉。
 * 运行时默认关：不开 --tailmerge 时产出的镜像与不含这个文件的构建逐字节相同。
 * ------------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_TAILMERGE
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_TAILMERGE     0   /* 板端/无 MIR：裁掉省 Flash */
# else
#   define ARKCC_FEATURE_TAILMERGE     1
# endif
#endif
/* 块尾合并的最短尾部长度（指令条数）由 --size-weight 的表格给出
 * （src/config.c，默认权重 5 对应历史值 3）：太短的尾部合并后省不回字节。 */
/* ---------------------------------------------------------------------------
 * 0.9.1 块级重复块消除（cross-jump 的整块形态，--xblock）
 *
 * 与块尾合并共用深度模型与指令匹配器，只是候选生成器不同：整块指令序列
 * 完全相同就只留一份，其余改成跳过去。同样只需要 MIR，因此 MIR 被裁掉时
 * 也一起裁掉。运行时默认关。
 *
 * 比块尾合并多三条硬条件（见 src/opt_tailmerge.c 顶部）：入口求值栈深度为 0、
 * 块体里不能有标签、块必须以显式终结指令收尾——最后一条是「块体相同 ⇒ 后继
 * 相同」成立的前提，fallthrough 的后继由块在指令表中的位置决定，不在块体里。
 * ------------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_XBLOCK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN || !ARKCC_FEATURE_MIR
#   define ARKCC_FEATURE_XBLOCK        0   /* 板端/无 MIR：裁掉省 Flash */
# else
#   define ARKCC_FEATURE_XBLOCK        1
# endif
#endif
/* 可共享块的最短长度（指令条数）由 --size-weight 的表格给出（src/config.c，
 * 默认权重 5 对应历史值 4）：替换成一条 JMP，太短的块省不回字节。 */
/* ---------------------------------------------------------------------------
 * 0.9.1 体积/速度连续权重（--size-weight=N）
 *
 * 0 = 速度优先（尽量内联、尽量展开），9 = 体积优先（保守），5 = 历史常量。
 * 这个开关只调四个「门槛」数值，不改变任何 pass 的正确性前提；四个门槛都属于
 * 宿主上的优化 pass，所以 STM32_MIN 或没有 MIR 时它们一起被裁掉——留着只会
 * 编出一个「开关能开、但永远不动」的假选项。
 * ------------------------------------------------------------------------- */
#ifdef ARKCC_FEATURE_SIZEWEIGHT
/* 派生开关，不接受 -D 直接设定：单独裁掉它会让访问器没有定义 */
# undef ARKCC_FEATURE_SIZEWEIGHT
#endif
#if ARKCC_FEATURE_OPT_INLINE || ARKCC_FEATURE_UNROLL || \
    ARKCC_FEATURE_TAILMERGE || ARKCC_FEATURE_XBLOCK
#  define ARKCC_FEATURE_SIZEWEIGHT   1
#else
#  define ARKCC_FEATURE_SIZEWEIGHT   0
#endif
/* ---------------------------------------------------------------------------
 * 0.9.1 尾调用 -> 跳转（--tailcall）
 *
 * 只发生在 ARM 后端的发射阶段：IR_CALL 后面紧跟 IR_RETURN，且全部实参都装
 * 进 r0-r3 时，本帧已经没有要保存的东西——恢复调用者的 sp、把返回地址留在
 * lr、直接 B 过去。收益是每处一条指令加一整个栈帧（实测 4 B + 帧大小）。
 *
 * 板端（STM32_MIN）用不到这个优化就不驻留：裁掉后不会引用任何新符号，产物
 * 与不含这段代码的构建逐字节相同。运行时默认关（--tailcall 才开）。
 * ------------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_TAILCALL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_TAILCALL      0
# else
#   define ARKCC_FEATURE_TAILCALL      1
# endif
#endif
/* ---------------------------------------------------------------------------
 * 0.9.1 除以常数 -> 乘魔数 + 移位（--divconst）
 *
 * 发射期优化：IR_PUSH_INT c 紧跟 IR_DIV/IR_MOD 时除数是编译期已知的，于是把
 * 硬件除法换成「乘出高半 + 移位」（c 是 2 的幂时直接移位 / 取掩码）。IR 不变，
 * 产物在开关关闭时逐字节等于上一版。
 *
 * 板端（STM32_MIN）这整段不驻留：裁掉后不引用任何新符号。运行时默认关
 * （--divconst 才开）。
 * ------------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_DIVCONST
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_DIVCONST      0
# else
#   define ARKCC_FEATURE_DIVCONST      1
# endif
#endif
/* -MMD 依赖表的文件名数组：宿主按需翻倍扩容（没有人为条数上限），板端用
 * ARKCC_MAX_INC_FILES 的定长表并在越界时告警一次。 */
#ifndef ARKCC_FEATURE_DEP_FILES_DYN
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_DEP_FILES_DYN 0
# else
#   define ARKCC_FEATURE_DEP_FILES_DYN 1
# endif
#endif

/* ---------------------------------------------------------------------------
 * 0.8.7 全程序常量传播（--const-global）
 *
 * 一个文件作用域的 const 对象在 C 语义下就是常量：任何地方读它都得到初始化
 * 表达式写下的那个值，因为写它是未定义行为。irgen 仍然发 IR_PUSH_GLOBAL
 * （按地址取值），因为它在生成那一刻并不知道定义是否落在本翻译单元里；
 * 等 inlining 之后（--ipo 时则是合并成单一程序之后）答案已知，这次读取可以
 * 直接变成立即数。
 *
 * 代码很小（一次线性扫描），但板端的规矩是「不用的特性不驻留」，所以
 * STM32_MIN 档裁掉它；运行期默认也关，不开 --const-global 时产物逐字节不变。
 * ------------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_CONST_GLOBAL
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_CONST_GLOBAL   0
# else
#   define ARKCC_FEATURE_CONST_GLOBAL   1
# endif
#endif
/* -------------------------------------------------------------------------
 * ARKCC_FEATURE_PARTIAL_LINK: `-r` -- merge objects into one object.
 *
 * -link concatenates code and writes an image, which is a one-way trip: the
 * symbol table is resolved and thrown away.  -r is the same merge one step
 * earlier -- code, symbols and relocations are combined into a new ARKOBJ2
 * object that still names every external reference, so a later -link (with
 * more objects) can finish the job, or another -r can merge again.
 *
 * OFF in the STM32 profile: it is a host-side build-management feature and
 * costs two more passes over the object set.  -DARKCC_FEATURE_PARTIAL_LINK=1
 * brings it back; a build without it refuses -r with C3900U rather than
 * accepting an option it cannot honour.
 *
 * Runtime switch defaults to off: without -r nothing changes.
 * ---------------------------------------------------------------------- */
#ifndef ARKCC_FEATURE_PARTIAL_LINK
# if ARKCC_PROFILE == ARKCC_PROFILE_STM32_MIN
#   define ARKCC_FEATURE_PARTIAL_LINK   0
# else
#   define ARKCC_FEATURE_PARTIAL_LINK   1
# endif
#endif

/* ----------------------------------------------------------------------
 * ARKCC_NEED_LV / ARKCC_NEED_SP: helper families that several text passes
 * share.
 *
 * The live-register helpers (lv_bit / lv_regs / lv_rw / lv_branch_kind /
 * lv_ends_block) and the register-list reader sp_reglist() were born inside
 * one pass each -- -fopt-live and -fopt-spill.  Their definitions therefore
 * sat inside that pass's #if, while the passes that reuse them (remat,
 * ldhoist, stackframe, deadins, pushpop) call them from their own blocks.
 * Cropping the owning feature out and keeping a caller produced a build that
 * did not link at all:
 *
 *   -DARKCC_FEATURE_OPT_LIVE=0  -> lv_bit / lv_regs / lv_rw /
 *                                  lv_branch_kind / lv_ends_block undefined
 *   -DARKCC_FEATURE_OPT_SPILL=0 -> sp_reglist undefined (pushpop calls it)
 *
 * A derived switch fixes that without giving up the crop: a feature that
 * calls the helpers turns them on here, and a build that crops every caller
 * still gets rid of them.  Both are pure functions of the feature macros
 * above, so -D on the command line moves them too.
 * ---------------------------------------------------------------------- */
#if ARKCC_FEATURE_OPT_PEEP || ARKCC_FEATURE_OPT_COPYPROP || \
    ARKCC_FEATURE_OPT_LIVE || ARKCC_FEATURE_OPT_ADDRFOLD || \
    ARKCC_FEATURE_OPT_REMAT || ARKCC_FEATURE_OPT_LDHOIST || \
    ARKCC_FEATURE_OPT_STACKFRAME || ARKCC_FEATURE_OPT_DEADINS || \
    ARKCC_FEATURE_OPT_PUSHPOP || ARKCC_FEATURE_OPT_ISEL2 || \
    ARKCC_FEATURE_OPT_KEEP || ARKCC_FEATURE_OPT_COAL2 || \
    ARKCC_FEATURE_OPT_IMMREUSE || \
    ARKCC_FEATURE_OPT_POOLRELOAD || ARKCC_FEATURE_OPT_CMPBASE || \
    ARKCC_FEATURE_OPT_LOWTMP
#  define ARKCC_NEED_LV     1
#else
#  define ARKCC_NEED_LV     0
#endif

#if (ARKCC_FEATURE_OPT_SPILL && ARKCC_FEATURE_OPT_LIVE) || \
    ARKCC_FEATURE_OPT_PUSHPOP
#  define ARKCC_NEED_SP     1
#else
#  define ARKCC_NEED_SP     0
#endif

#endif /* ARKCC_CONFIG_H */
