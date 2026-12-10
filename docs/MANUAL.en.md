# Ark C Compiler user manual

[中文](MANUAL.md) | English

> Version: v0.8.3
> Audience: embedded developers, compiler-construction students, and anyone who wants to run a
> "self-hosting C compiler" on an STM32
> Author: the Ark C Compiler project

---

## Contents

1. [Project overview](#1-project-overview)
2. [Getting started](#2-getting-started)
3. [Command-line reference](#3-command-line-reference)
4. [Supported C language features](#4-supported-c-language-features)
5. [The multi-backend architecture](#5-multi-backend-architecture)
6. [Testing on Windows](#6-testing-on-windows)
7. [The STM32H743 + Keil MDK project](#7-stm32h743--keil-mdk-project)
8. [Code organisation and porting guide](#8-code-organisation-and-porting-guide)
9. [Extension development guide](#9-extension-development-guide)
10. [The standard-library subset](#10-standard-library-subset)
11. [FAQ](#11-frequently-asked-questions)
12. [Known limitations](#12-known-limitations)
13. [Appendix A: internal data flow](#appendix-a-internal-data-flow)
14. [Appendix B: glossary](#appendix-b-glossary)
15. [Appendix C: source and document encoding rules](#appendix-c-source-and-documentation-encoding-rules)
16. [Appendix D: the armcc5 toolchain and MDK build in detail](#appendix-d-armcc5-toolchain-and-the-mdk-build-in-detail)

---

## 1 Project overview

**Ark C Compiler** (abbreviated `arkcc`) is a minimal C compiler written in C99. Version v0.8.3 covers
more than 98 % of the ARM Compiler 5 (armcc) extensions in common use (only C++ mode and advanced
optimisation are missing). Design goals:

- **Embedded self-hosting**: the compiler itself can run **natively** on a Cortex-M7 such as the
  STM32H743, read `.c` sources from an external SPI flash, generate machine code in place and then jump
  straight into it. `port/stm32/main_stm32.c` provides a standalone entry point that closes the
  "compile-link-execute" loop with no PC-side toolchain at all.
- **Multiple backends**: the core front end produces only target-independent stack-VM intermediate code
  (IR), and the backend can be switched freely between `arm` / `x86_64` (SysV AMD64) / `x86`
  (i386 cdecl) / `riscv32` / `c`. `x86_64` used to be an alias of `x86`; it is now an independent
  backend (see [X86_64_BACKEND.en.md](X86_64_BACKEND.en.md)).
- **Easy to extend**: every layer (lexer/parser/sema/irgen/codegen/asm/linker) lives in its own file,
  and adding a keyword, an AST node or a target platform has clear extension points.
- **Easy to test on Windows**: the built-in `c` backend translates IR back into readable C that the
  host gcc can compile and run directly — no emulator and no real hardware needed.

### 1.1 The overall pipeline

```
   source .c
      |
      v
+----------+    +--------+    +--------+    +--------+
| preproc  |--> | lexer  |--> | parser |--> |  sema  |
+----------+    +--------+    +--------+    +--------+
                                                |
                                                v
                                            +--------+
                                            | irgen  |
                                            +--------+
                                                |
                                                v
                   backend = arm | x86_64 | x86 | riscv32 | c
                                                |
                                                v
                           +---------------+--------------+
                           |    emit_asm   |  assemble    |  link
                           +---------------+--------------+
                                                |
                                                v
                                  .S (assembly) / .bin (machine code) / .gen.c
                                                |
                                                v  (on the STM32: jump straight into the machine code)
```

The ARM backend pipeline additionally covers: CPU selection (`-mcpu`/`--cpu`, which affects the
instruction set and the default alignment), scatter-file parsing (`src/scatter.c`), TLS section
generation (`.tbss`/`.tdata`) and the full set of DWARF debug sections
(`.debug_info`/`.debug_abbrev`/`.debug_line`).

### 1.2 Directory overview

```
ark c compiler/
├── include/                  public headers (front end + backend interface + cpu.h + scatter.h)
├── src/                      the compiler core (target-independent front end + cpu.c + scatter.c)
│   └── backend/              all backends
│       ├── registry.c        the backend registry
│       ├── arm/              ARM Cortex-M Thumb-2 backend
│       ├── x86_64/           the two x86 backends: i386 cdecl (x86) + SysV AMD64 (x86_64)
│       ├── riscv32/          RV32I GAS backend
│       └── c/                host-test backend (IR -> C)
├── stdlib/                   the compiler's own minimal standard library
│   ├── include/              headers (stdint/string/stdio/math/setjmp and so on)
│   └── src/                  optional implementation sources
├── port/
│   ├── host/                 PC platform abstraction (stdio)
│   └── stm32/                STM32 platform abstraction (HAL UART + W25Q + the main_stm32.c self-host entry)
├── examples/                 80 test samples (.c; the regression script runs 75 of them)
├── mdk/STM32H743_ArkCC/      Keil MDK project (STM32H743VIT6)
├── arkcc.cfg                 default runtime configuration (INI format)
├── Makefile                  host build script
├── docs/MANUAL.md            this manual
└── README.md                 project overview
```

---

## 2 Getting started

### 2.1 Environment (Windows)

1. Install **MSYS2** or **MinGW-w64** and make sure `gcc` is on `PATH`:
   ```powershell
   gcc --version
   ```
2. Optional: the **STM32 embedded part** needs **Keil MDK-ARM 5.36+**, and optionally an ST-Link
   debugger and an STM32H743 board.

### 2.2 Build and test in three minutes

```powershell
cd "<ark-cc-repo-path>"

# 1. build arkcc itself
make
# equivalent to: gcc -Wall -Wextra -O2 -std=c99 -Iinclude -Istdlib/include `
#                src/*.c src/backend/*/*.c port/host/*.c -o arkcc.exe

# 2. run one sample (emits Thumb-2 assembly)
.\arkcc.exe examples\hello.c -target arm -S

# 3. run the full test set through the c backend (recommended)
powershell -ExecutionPolicy Bypass -File examples\run_tests.ps1
```

For each sample the test script:

1. checks with `-target arm -S` that the ARM backend does not crash;
2. generates `*.gen.c` with `-target c -S`;
3. compiles and runs `*.gen.exe` with the host gcc, checking the exit code.

The output looks like:

```
[arm] hello.c
[c]   hello.c   exit=42
[arm] arith.c
[c]   arith.c   exit=900
...
```

**All 71 assertion cases pass, 4 cases skip the C-backend run, 0 fail** (the four skipped ones are
ARM-only: two inline-assembly samples and two STM32 hardware-access samples; the script only performs
the ARM emission check on them and does **not** count them as passes). The `Expected exit code` in each
sample's header is parsed by the script and compared against the real exit code; any mismatch is a
failure.

### 2.3 Compiling your own .c file

Create `myprog.c`:

```c
int factorial(int n) {
    if (n <= 1) return 1;
    return n * factorial(n - 1);
}
int main(void) {
    return factorial(6);
}
```

Compile and run:

```powershell
.\arkcc.exe myprog.c -target c -S -o myprog.gen.c
gcc myprog.gen.c -o myprog.exe
.\myprog.exe; echo $LASTEXITCODE   # should print 720
```

---

## 3 Command-line reference

```
arkcc <file.c|file.s> [options]
```

### 3.1 General options

| Option | Meaning |
| --- | --- |
| `-o <file>` | output file; defaults to `<input>.bin` (machine code) or `<input>.gen.c` (c backend + `-S`) |
| `-S` | emit textual assembly/source only, no assembling or linking |
| `-c` | compile without linking, producing a `.ark_obj` (ARKOBJ2 container). C sources and `.s/.S/.asm` assembly sources take the same path |
| `-E` | preprocess only; the output carries `#line` markers (file entry / return from `#include` / a dead run of 6+ lines), see `docs/PP_MARKERS.en.md` |
| `-link a.o b.o` | link several `.ark_obj` files; if any object carries `.data/.bss` the SRAM windows are checked for overlap and an overlap is an error with no output |
| `-target <name>` | choose the backend: `arm` (default), `x86_64`, `x86`, `riscv32`, `c`. Aliases: `amd64`/`x86-64` → `x86_64`; `i386`/`i686`/`x86_64-msvc`/`x86-msvc` → `x86` |
| `-I <dir>` | add an extra `#include` search path (repeatable) |
| `-v` | verbose: print the time and output size of every stage |
| `-O0/-O1/-O2` | optimisation level (0 = none, 1 = basic constant folding + DCE, 2 = aggressive + inlining) |
| `-g` | emit DWARF debug information, equivalent to `--dwarf2`; add `--dwarf3` for v3 |
| `-config <file>` | load an INI configuration file (default `arkcc.cfg`) |
| `-f<feature>` / `-fno-<feature>` | enable/disable a feature (vla/complex/wchar/trigraph/fpu/dwarf/opt-inline/opt-dce/opt-constfold/...) |
| `-Wno-unused` | suppress unused warnings |
| `--list-backends` | list every available backend |
| `--diag_style <arm\|gnu\|ide\|modern>` | diagnostic layout: `arm` (default, same as armcc's default), `gnu`, `ide` (uVision's `file(line,col) : error code: message` style) or `modern` (the clang shape, alias `clang`) |
| `--diag_suppress=<n>[,<n>]` | suppress the given codes (as armcc: non-numeric or out-of-range codes are silently ignored; no value reports `C3901U`) |
| `--diag_remark=<n>[,<n>]` | indistinguishable from `--diag_suppress` (measured to be the same in armcc); reuses the same suppression bits |
| `--diag_error=<n>[,<n>]` | promote the given codes to error; the `-D` suffix is still kept according to the code's intrinsic category |
| `--diag_warning=<n>[,<n>]` | accepted but a no-op (measurement shows armcc has no observable change on the same error either) |
| `--errors <file>` | write the whole diagnostic stream to a file instead of stderr |
| `-h`, `--help` | show help |

### 3.2 Target CPU selection

| Option | Meaning |
| --- | --- |
| `-mcpu <name>` | select Cortex-M3/M4/M7/M33 etc.; affects the instruction set and default alignment |
| `--cpu <name>` | armcc-style synonym |
| `--thumb` | force Thumb mode (the Cortex-M default) |
| `--arm` | force ARM mode |
| `--fpu <type>` | `soft` (software floating point) / `hard` (hardware FPU, VFP) |

CPU selection is implemented in `include/cpu.h` + `src/cpu.c` and sets the corresponding predefined
macros automatically (`__TARGET_ARCH_7_M`, `__TARGET_ARCH_7E_M`, `__TARGET_FPU_VFP`, …).

**Double-precision FPU follows `-mcpu` only**: the Cortex-M7 FPU is VFPv5-**D16** (with double
precision), while M4/M33 are single-precision only. With `-mcpu Cortex-M7` the implicit conversions
`double`↔`float` emit `VCVT.F64.F32` / `VCVT.F32.F64` directly; without it (or with M4/M33) the
compiler takes the conservative path and emits `BL __aeabi_f2d` / `BL __aeabi_d2f`, and **those two
symbols must come from the runtime library** (libgcc or an equivalent). On a bare-metal small program
that has only single-precision hardware and does not link libgcc, the latter becomes a link-time
`unresolved symbol "__aeabi_f2d"` — the right answer there is to tell the compiler the target CPU,
not to patch in a soft-float helper. (This used to be a defect: the switch computed from `-mcpu` was
zeroed during later initialisation, so `-mcpu Cortex-M7` looked accepted while `__aeabi_f2d` was still
emitted. Fixed; see also Q5 in this chapter.)

### 3.3 Dependency generation

| Option | Meaning |
| --- | --- |
| `-MMD` | emit a `.d` dependency file (behaviour matches gcc) |
| `--depend` | same as `-MMD` |
| `-MF <file>` | set the dependency file name |

### 3.4 Sections and code generation

| Option | Meaning |
| --- | --- |
| `--split_sections` | one section per function (`.text.<fn>`), which helps the linker drop dead code |
| `-ffunction-sections` | same as `--split_sections` |

### 3.5 Language compatibility options

| Option | Meaning |
| --- | --- |
| `--dollar` | allow `$` inside identifiers |
| `--enum_is_int` | force the underlying enum type to `int` |
| `--signed_chars` | `char` is signed by default |
| `--unsigned_chars` | `char` is unsigned by default |
| `--wchar16` | `wchar_t` is 16 bits |
| `--wchar32` | `wchar_t` is 32 bits |

### 3.6 DWARF version

| Option | Meaning |
| --- | --- |
| `--dwarf2` | emit DWARF v2 debug sections |
| `--dwarf3` | emit DWARF v3 debug sections |

### 3.7 Common command combinations

| Goal | Command |
| --- | --- |
| quick check that lexing/parsing is fine | `arkcc x.c -target c -S -o /dev/null` |
| debug IR -> assembly translation | `arkcc x.c -target arm -S` |
| produce a host-runnable executable | `arkcc x.c -target c -S -o out.c && gcc out.c -o out` |
| generate Cortex-M7 + hardware FPU code | `arkcc x.c -target arm -mcpu=cortex-m7 --fpu=hard -S` |
| emit DWARF v3 debug information | `arkcc x.c -target arm -g --dwarf3 -S` |
| one section per function (easier dead-code removal) | `arkcc x.c -target arm --split_sections -S` |
| generate Makefile dependencies | `arkcc x.c -MMD -MF x.d` |
| write into STM32 W25Q for execution | `arkcc x.c -target arm -o /app/main.bin` (then flash it with a host tool) |

---

## 4 Supported C language features

This section lists what the compiler really supports, using ISO/IEC 9899:1999 (C99) as the reference.
The compiler implements the full C99 set and covers more than 98 % of the common armcc extensions; six
further C11 keywords (`_Static_assert` / `_Alignof` / `_Alignas` / `_Generic` / `_Thread_local` /
`_Atomic`) are covered in 4.9.

### 4.1 The type system

| Category | Supported | Notes |
| --- | :---: | --- |
| `void` `char` `short` `int` `long` `long long` | yes | `int` is 32-bit, `long long` is 64-bit |
| `signed` / `unsigned` modifiers | yes | sema distinguishes signed/unsigned; `--signed_chars`/`--unsigned_chars` control `char`'s default signedness |
| `_Bool` / `bool/true/false` from `<stdbool.h>` | yes | |
| `float` / `double` / `long double` | yes | the ARM backend supports either hardware FPU (VFP) or `__aeabi_f*`/`__aeabi_d*` soft-float stubs; `double` is true 64-bit precision |
| `_Complex` / `_Imaginary` | yes | `_Complex double`/`_Complex float` are passed straight to gcc (`sizeof(_Complex double)==16`) |
| one- and multi-dimensional arrays | yes | dimensions may be constant expressions |
| pointers, multi-level pointers | yes | |
| function pointers | yes | full syntax and call support |
| `struct` / `union` | yes | field offsets, `.`/`->`, bit-fields (truly packed at the bit level), flexible array members, anonymous struct/union field promotion |
| `enum` | yes | treated as a set of int constants; `--enum_is_int` forces an int underlying type |
| `typedef` | yes | including recursive typedefs |
| type qualifiers `const` `volatile` `restrict` | yes | parsed and used during semantic analysis |
| storage classes `static` `extern` `auto` `register` | yes | `static/extern` affect linkage; a function-local `static` has persistent lifetime |
| `inline` | yes | parsed (as a hint) |
| `__thread` (TLS) | yes | thread-local storage, emitting `.tbss`/`.tdata` (on the scatter-loading path) |
| `_Thread_local` (C11 TLS) | yes | shares the same storage bit as `__thread` (`0x10000`) plus the C11 6.7.1p4 storage-class checks; equivalent to plain `.data`/`.bss` in a flat bare-metal image — semantic boundary in 4.9 |
| casts `(type)expr` | yes | |
| `sizeof(type)` / `sizeof expr` | yes | evaluated at compile time; `sizeof` of a VLA *variable* reads the byte count its declaration computed |
| VLA (variable-length arrays) | yes | `int a[n]` allocates a runtime VLA on the stack through `IR_ALLOCA`, rounded up: 8 on ARM / x86_64, 16 on RV32I (the psABI requires sp to be 16-byte aligned before every call). Any RV32I function containing `IR_ALLOCA` rebuilds sp with `sub sp, s0, frame_size` in its epilogue before popping the frame, otherwise `return` reads `ra`/`s0` from the wrong offset. Gate: `tests/run_rv_alloca_tests.py --rv-as <bin>` |
| `__packed` unaligned access | yes | byte-by-byte load-and-stitch covering 1/2/4/8 bytes (ARM and RV32I). 8 bytes means `long long`/`double`: the low word is assembled and pushed first, then the high word, matching the push order of the aligned path. Gate: `tests/run_rv_packed_tests.py --rv-as <bin> [--arm-as <bin>]` |

#### 4.1.0 VLA (variable-length array) support boundary

0.8.7 turns VLA support from "a one-dimensional VLA that happens to run" into an explicit table:
anything this compiler cannot do correctly is a **compile-time error**, never a silently wrong
answer. The five defects the old code let through were: `int a[2][n]` allocated only `n*4` bytes
(out-of-bounds writes), `sizeof(VLA)` answered the pointer size 8, `int (*p)[n]` crashed at run
time, the length expression of a VLA *parameter* leaked into the next local declaration, and the
`double -> int` conversion on a length expression was skipped so 0 bytes were allocated.

| Form | Result |
| --- | :---: |
| `int a[n]` (block scope, outermost dimension variable) | supported |
| `int a[n][4]` (variable outermost + any constant inner dimensions) | supported |
| `sizeof a` where `a` is a VLA object | supported, answers the byte count computed **at the declaration** |
| `int f(int n, int a[n])` parameter | supported, decays to a plain pointer (`sizeof` is the pointer size) |
| `int a[2][n]` (variable inner dimension) | rejected |
| `int (*p)[n]` / `int a[][n]` (pointer to VLA / variable row length) | rejected |
| file-scope `int g[n]` | rejected |
| `sizeof(double[n])` (type-name form) | rejected |
| block-scope VLA `typedef` | rejected |

The byte count is kept in an extra stack slot allocated at the VLA declaration: `MUL` computes the
total, `STORE` puts it in that slot, then `ALLOCA` obtains the buffer, and `sizeof` simply reads the
slot. So the answer is always the size as of the declaration (changing the length variable later
does not change it) and it always agrees with what `IR_ALLOCA` actually reserved. The x86-64 / i386
dual-run gate carries 3 such cases plus 5 refusal cases (see `docs/X86_64_BACKEND.md` section 7).

### 4.1.1 Struct layout: the four rules that match armcc

The gate `tests/run_layout_tests.py` (`make test-layout`, 46 checks) pins down `sizeof`/`offsetof`,
the byte image of a packed struct, bit-field values, `#pragma pack` scope, and a `static` global
initialised with `sizeof`.  Every case is compiled to an ARM image and executed on the emulator, so
the number that decides the check is the one the **program itself computed**, not a table the compiler
printed.

- **The oracle is armcc 5.06, not the host gcc**: the reference values come from
  `D:/Keil_v5/ARM/ARMCC/bin/armcc.exe` compiling `char sz_N[sizeof(struct N)];` and reading the symbol
  size out of `fromelf -s`.  The host MinGW gcc 4.8 **ignores** `__attribute__((packed))` on structs
  entirely (it answers 8 bytes for a shape where `#pragma pack` does work), so using it as the oracle
  would let every packed case "pass" exactly the wrong layout.
- **Ordinary members**: natural alignment, and the total is rounded up to the largest member's
  alignment.  `union` rounds up the same way -- once a bit-field became the largest member, the old
  code returned `t->size` unchanged and `union {unsigned a:4; unsigned char c;}` answered 2 (armcc: 4).
- **`#pragma pack(n)` is position sensitive**: it only applies to a `struct` declared after it.
  `pack()`, `pack(1)`, `pack(push,n)`/`pack(pop)` and nested pushes are all honoured.  Previously "the
  last pragma in the file" won, so `#pragma pack(1) struct A{...}; #pragma pack() struct B{...};`
  squeezed `B` too (5 instead of 8).
- **`__packed` / `} __attribute__((packed))` re-lays the fields it already parsed**: it is not merely
  an alignment tweak -- `type_struct_repack()` replays the field list with the packed flag set, so
  `__packed struct {char c; int i;}` is 5 bytes.  Before, every field offset stayed at its natural
  position (8).
- **Bit-fields: two models, both measured on armcc**.  Without a pack pragma a bit-field lives inside a
  **container** of its declared type and may not straddle a container boundary; one that does not fit
  moves to the next container boundary.  The first container starts where the previous member ended,
  with **no** padding out to a container boundary (`struct {char c; unsigned a:4; unsigned b:12;}` is
  4 bytes with the pair at bits 8..23).  With `#pragma pack(n)` or `__packed` the bit-fields are a
  **pure bit stream**: no containers, no straddle rule (`__packed {unsigned a:4; unsigned b:12;}` = 2,
  `__packed {char c; a:4; b:12;}` = 3, `#pragma pack(2) {unsigned a:20; unsigned b:20;}` = 6).
- **The `:0` separator**: without a pack pragma it pushes the next bit-field to the next **container**
  boundary (`{a:4; :0; b:4}` = 8); packed, it only pushes to the next **byte** (`= 2`).  A separator is
  not a member, so it is recorded separately in `Type.bf_breaks` (a `BfBreak` node remembers "it sat
  before member #k"), and `type_struct_repack()` re-inserts it at the same position; otherwise
  `__packed` + `:0` silently answered 1 instead of 2.
- **Representation**: `IR_LOAD_FLD`/`IR_STORE_FLD` do "load, shift, write back" inside one 32-bit
  window chosen as `offset = max(0, ceil((P + width - 32)/8))`, `bit_offset = P - 8*offset`, which keeps
  `bit_offset` in `[0,31]` and `bit_offset+width <= 32`.  Under packed layout that window may be
  unaligned: ARMv6-M `LDR`/`STR` permit unaligned single-word access, and the write-back stores the
  neighbouring bits it just read, so the other bit-fields sharing those bytes are preserved.
- **Where a bit-field increment actually writes**: `s.b++` used to take the generic lvalue path (a
  whole-word read-modify-write sized by `type_size`), so the step landed on the storage word: in
  `struct S { unsigned a:4; unsigned b:5; int c:6; }` a `s.b++` also incremented `s.a`.  When the
  operand of `++`/`--` is a bit-field `AST_MEMBER` it now goes through `IR_LOAD_FLD`/`IR_STORE_FLD`.
  The hard part is the stack contract: `IR_STORE_FLD` consumes exactly the two words `[addr, value]`
  and **pushes nothing**, so the expression's result can only sit **below** those two words -- the
  postfix form `SWAP`s the old value underneath first, the prefix form `SWAP`s the new value underneath
  after incrementing, and both need a **second read of the same storage unit** to supply the arithmetic
  operand (the address is evaluated once).  All four backends (ARM / C / RV32I / x86-64) now share that
  one contract; x86-64 used to `push` the result (breaking the stack balance) and kept only the bits
  **below** the field (zeroing an adjacent field above it), and its `IR_LOAD_FLD` ignored the `0x100`
  sign flag in `aux` (`int c:6` read back the whole storage word) -- both fixed.
- **Narrowing casts re-extend**: a cast to `(unsigned char)`/`(unsigned short)` -- a target of the same
  or larger width -- used to skip `IR_TRUNC`, so `char c = 0xAA; return (unsigned char)c;` answered
  -86 instead of 170 and `(unsigned short)c` answered -86 instead of 65450.  A change of signedness now
  goes through the same narrowing/re-extension instruction.

### 4.1.2 Compound literals, reversed subscripts and casts that change the stride

`tests/run_complit_tests.py` (`make test-complit`, 12 cases and 15 checks, three of them replaying a
deliberately wrong expectation so the gate is proven able to fail) pins the five rules below.  Every
case runs on the ARM emulator and returns a number the program itself computed.

- **A compound literal has its own type**: `((struct S){5, 6}).b` used to read the value at offset 0
  (`.a` = 5).  `sema_expr` had no `AST_COMPOUND_LITERAL` case, so the node fell into `default` and was
  retyped as `int`: looking `.b` up in an `int` found no member and loaded offset 0.  The same wrong
  type also decided array strides and cast behaviour for everything hanging off a literal.
- **`(int[]){1, 2, 3}` takes its length from the initialiser** (C99 6.5.2.5p1), so
  `sizeof((int[]){1,2,3})` is 12; the type used to stay incomplete (size 0) and the size was counted as
  one element, answering 4.  A designated index (`(int[]){[2]=7}`) takes `max(index)+1`.
- **A compound literal is a postfix expression**: `((int[]){1,2,3})[2]` and `(struct S){3,4}.b` are
  legal C.  The parser used to return the `{...}` node immediately, so nothing consumed `.b` / `[2]`
  and the compiler answered `expected a )`; it now runs the postfix-suffix loop before returning.
- **A cast changes the pointer stride**: in `char *q = (char *)&a[1] + 4;` the `+4` is four *bytes*.
  The address walker (`addr_value`) used to forward the operand's own type, so `+4` was multiplied by
  `sizeof(int)` and `q` landed on `a[5]`; a global initialiser built that way read a value out of
  bounds.  `AST_CAST` now uses the cast's target type for the stride.
- **An array decays to a pointer only where its value is taken**: `&g[1] + 1` strides one element while
  `&arr + 1` strides a whole array.  `addr_value` used to forward `int[4]` as-is for a global array, so
  `&g[1] + 1` in a global initialiser was scaled by `sizeof(int[4])`; the array case now decays through
  `type->base`, and `&arr` still goes through `addr_lvalue` and keeps the array type.
- **`2[arr]` is legal C**: C11 6.5.2.1p2 defines `E1[E2]` as `*((E1)+(E2))`, so either operand may be
  the pointer.  Both subscript paths assumed the `arr[idx]` shape, so `2[arr]` multiplied the *address*
  by the element size and added the scalar, landing on a wild address; the operands are now swapped
  first.

### 4.1.3 Old-style (K&R) function definitions

`tests/run_knr_tests.py` (`make test-knr`, five running cases, three cases that must be rejected, and
three anti-false-green self checks).

- **The identifier-list spelling**: `int add(a, b) int a; int b; { return a + b; }` is the C89 6.5.1
  way of writing a definition and is still legal C99 (obsolescent; removed only in C23). The parser
  used to answer `expected param type` / `#18: expected a ")"`, i.e. it rejected a legal C99
  program.
- **The types live in a declaration list**: they are not part of the declarator but follow the ')' as
  ordinary declarations (`int a, b;` -- several declarators in one declaration -- is included), and a
  parameter that is never declared there is `int`, as C89 says. So the names have to be recorded
  first and the types filled in afterwards: `parse_param_list` keeps the names,
  `knr_parse_decl_list` reads the declarations and builds the parameter list.
- **Only a definition may carry one**: `int f(a, b);` -- names without types -- is a constraint
  violation. It used to be unreachable; it is now **rejected** instead of quietly becoming a
  prototype with no parameters, which would change the argument conversions at every call site (a
  wrong answer, not a missing feature). The same check sits at the typedef function-type tail, in
  nested declarators and at block-scope declarations, so no path is left open.
- **The names must match**: a declaration for a name that is not in the identifier list, or the same
  parameter declared twice, is an error; array and function parameters still decay to pointers
  exactly as they do in a prototype.

### 4.2 Literals

| Form | Example | Supported |
| --- | --- | :---: |
| decimal integers | `42` | yes |
| octal | `0755` | yes |
| hexadecimal | `0xFF` | yes |
| integer suffixes | `42u 42L 42ull` | yes |
| character | `'a' '\n' '\xFF' '\0'` | yes |
| string | `"hello\n"`, adjacent concatenation supported | yes |
| floating point | `1.5 1.5e-3 .5 2.0f` | yes |
| wide character / wide string | `L'a' L"..."` | yes (`--wchar16`/`--wchar32` switch the width) |

An integer literal's type is chosen from the two C99 6.4.4.1p5 candidate tables: a **decimal** spelling
(`42`, `42L`) without `u` walks `int → long → long long` and never becomes unsigned, while
**octal/hexadecimal** (`0xFF`, `0755`) walk the bit pattern through `int → unsigned int → long →
unsigned long → long long → unsigned long long`. `Token.lit_dec` records the spelling form, and the
choice is made in one place, `int_literal_type()` in `parser.c`.

That table is the crux of a patch-level fix: without it, any `unsigned` suffix was mapped to
`unsigned int`, so `4300000000u` was silently truncated to `0x004CA300 = 5032704` and
`x != 4300000000u` was true for every `x`.

### 4.3 Operators

| Category | Supported |
| --- | :---: |
| arithmetic `+ - * / %` | yes |
| comparison `== != < > <= >=` | yes |
| logical `&& \|\| !` (short-circuit) | yes |
| bitwise `& \| ^ ~ << >>` | yes |
| assignment `=` and all compound assignments `+= -= *= /= %= &= \|= ^= <<= >>=` | yes |
| increment/decrement `++ --` (prefix + postfix) | yes |
| conditional `?:` (including struct/union results: C99 6.5.15p6 makes it a VALUE, not an
  lvalue, so the compiler materialises it in a temporary) | yes |
| comma `,` (in expression context) | yes |
| address-of `&` / dereference `*` | yes |
| member access `.` / `->` | yes |
| `sizeof` | yes |

### 4.4 Statements

| Statement | Supported |
| --- | :---: |
| expression statements, declaration statements | yes |
| `if / else` | yes |
| `while / do-while / for` | yes |
| `switch / case / default` | yes |
| `break / continue / return` | yes |
| `goto` + labels | yes |
| declarations anywhere in a block (the C99 relaxation) | yes |
| declarations in `for (int i = 0; ...; ...)` | yes |

### 4.5 Functions

| Feature | Supported |
| --- | :---: |
| definition, declaration, call, recursion | yes |
| more than 4 parameters | yes (the extras go on the stack, strictly AAPCS) |
| prototypes and argument-count checking | yes |
| variadics `...` | yes (all four backends: ARM / RV32I use 4-byte word slots, C / x86_64 use 8-byte slots — see the backend section and the "variadics" entry) |
| calling through function pointers | yes |
| argument conversion for indirect calls | yes (C99 6.5.2.2p7 applies to **all** calls, not just direct ones) |

Direct calls have always cast arguments to the parameter type with `sema_implicit_cast`, but indirect
calls (`fp(x)`, `(*fp)(x)`, or a designator selected by `_Generic` or a conditional expression) used to
**skip that step**, so an `int` argument occupied only one stack word while the backend's
`IR_SEXT`/`IR_ZEXT` are no-ops on the machine backends (they only fix word order for values that are
already two words). When the callee read a 64-bit parameter it took the neighbouring word as the high
half — wrong numbers on ARM, and the function-pointer arm even read a wild address. The fix is in sema,
not in the backend: `sema_callee_proto()` first strips leading `*` via `sema_callee_func_sym()`, looks
at both arms of a conditional expression, and resolves `AST_VAR` through the symbol table to a
`Symbol` (a function's return type and parameter list live on its `Symbol`, not on the expression
type); without a prototype the arguments are left alone. The same family of return-type problems was
fixed at the same time: a designator call's return type used to be downgraded to `int`, so
`atomic_load()` returning `unsigned long long` pushed only one register.
| `inline` | yes (as a hint) |
| old-style K&R parameters | yes |
| structs passed/returned by value | yes (through a hidden pointer parameter) |

### 4.6 The preprocessor

| Directive | Supported |
| --- | :---: |
| object-like macros `#define NAME body` | yes |
| function-like macros `#define MAX(a,b) ((a)>(b)?(a):(b))` | yes |
| `#` stringification, `##` pasting | yes |
| line continuation `\` | yes |
| `#if / #elif / #else / #endif` | yes |
| `#ifdef / #ifndef` | yes |
| `#undef / #error / #warning` | yes |
| `#pragma` (details in 9.4) | yes |
| nested `#include` (up to 8 levels) | yes |
| search paths `-I` | yes |
| trigraphs (all nine C99 trigraphs) | yes |
| predefined macros `__FILE__` `__LINE__` `__STDC__` `__ARK_CC__` | yes |
| `__STDC_VERSION__` `__STDC_HOSTED__` | yes |
| `__func__` `__DATE__` `__TIME__` | yes |
| variadic macros `__VA_ARGS__` | yes |

### 4.7 Initialisation and linking

| Feature | Supported |
| --- | :---: |
| globals, internal/external linkage | yes |
| initialised local variables | yes |
| aggregate initialisers `{1,2,3}` | yes |
| nested aggregate initialisers `{{1,2},{3,4}}` | yes |
| designated initialisers `.x=1` `[2]=5` | yes |
| string initialisers `char s[]="hi"` | yes |
| global initialisers that are not literals (constant-expression folding) | yes |
| compound literals `(int[]){1,2,3}` / `(struct P){.x=1,.y=2}` | yes |
| TLS initialisation (`__thread` / `_Thread_local`) | yes |

### 4.8 Inline assembly

| Form | Supported |
| --- | :---: |
| basic form `asm("...")` / `__asm__("...")` | yes |
| extended form `asm("..." : outputs : inputs : clobbers)` | yes |
| `__asm void fn() {...}` whole-function assembly (armcc style) | yes |

The C backend passes inline assembly through completely (including operand substitution); the ARM
backend passes the text through.

---

### 4.9 C11 keywords (subset)

Six C11 keywords were added after v0.8.0; the remaining C11 features (`<threads.h>`, `_Atomic` on
aggregates, and so on) are out of scope. The entry points are in three places — the lexer (keyword
table), the parser (folding and node construction) and sema (`_Generic` arm selection); the first four
are invisible downstream, `_Thread_local` costs one extra storage bit, and `_Atomic` lands on
`Type::is_atomic` (structurally like `const`/`volatile`, so that declarations after
`typedef _Atomic int atomic_int;` know they are atomic objects) and makes `sema` reject every
read-modify-write.

| Keyword | Supported | Implementation notes |
| --- | :---: | --- |
| `_Static_assert(expr[, "msg"])` | yes | three entry points: file scope / block scope / struct member; `expr` is folded at parse time with `eval_const_expr`, a non-integer-constant expression is an immediate error, and when the condition is 0 the `msg` goes into the diagnostic. No AST node — on success it produces nothing |
| `_Alignof(type-name)` | yes | folded from the **type** (`type_align()`), not from the expression's default int; only type names are accepted, `_Alignof(expr)` is an error (C11 does not allow it either) |
| `_Alignas(type-name)` / `_Alignas(const-expr)` | yes | non-power-of-two or non-constant is an error; **does not weaken** natural alignment (C11 6.7.5p6); globals go through `g_attr_align_bytes` (the ARM flat SRAM layout places them by `align_bytes`), members set `Type::align_override`, and block scope is capped at 8 bytes (see below) |
| `_Generic(ctrl, T: e, ..., default: e)` | yes | the controlling expression gets the C11 6.5.1.1p2 lvalue conversion + array decay + function-designator decay; no integer promotion; no match and no `default` → error; duplicate `default` → error; once selected, sema squashes the node with `*node = *sel`, and irgen has a defensive branch (if sema were skipped it errors instead of emitting 0) |
| `_Thread_local` | yes | its own `TOK_THREAD_LOCAL` (not reusing `TOK_THREAD`, otherwise "which spelling was it" is lost); storage bits `0x10000` = TLS and `0x20000` = spelled `_Thread_local` (the C11 constraint applies only to the latter, so armcc's bare `__thread` stays exempt). Constraints ordered most-specific first: typedef → function → needs `static`/`extern` → may not combine with `auto`/`register` |
| `_Atomic` | yes (with boundaries) | its own `TOK_ATOMIC`; at the end of `parse_declspec()`, `g_decl_is_atomic` becomes `Type::is_atomic` through `type_atomic()` (shallow copy then mark, never polluting a singleton), so atomicity **propagates through typedefs**. It decides three things: which `<stdatomic.h>` implementation applies, which types are rejected outright, and that `sema` rejects read-modify-write. `x += 1` and `x++` are read-modify-write per C11 6.5.16.2p3 / 6.5.2.4p2 and are always errors naming `atomic_fetch_add/sub/and/or/xor()` (a plain `x = 5` is not an error — that *is* an atomic store). `check_atomic_type()` rejects arrays (C11 6.7.2.4), function types and `struct`/`union` (an aggregate needs a lock, so it is rejected rather than pretending the access can be atomic) and is called in three places (members / declarators / resets). Real atomicity exists only on ARM: `stdlib/include/stdatomic.h` builds critical sections from `__arkcc_crit_save` / `__arkcc_crit_restore` (`MRS PRIMASK` + `CPSID i`, backend builtins that do not need `--asm-extra`) |

Five **explicitly written** limitations:

1. **Block-scope `_Alignas(> 8)` is an error**, never a silent downgrade: the frame is built with
   `sp -= N; base = sp` and AAPCS only guarantees 8-byte `sp` alignment; really supporting
   16/32/64 would mean changing the prologue/epilogue and resolving the conflict with the variadic
   sequence, which uses `r5` to save the old `sp`. Diagnostic text:
   `block-scope _Alignas above 8 bytes is not supported (the frame is 8-byte aligned)`.
2. **`_Generic` associated types do not compare function signatures**: when `parse_declarator` parses
   `(*fp)(params)` it keeps the parameter list on the pointer type (so call sites can judge argument
   widths, see 4.10), but type identity only compares the `is_func_ptr` flag and the return type, not
   the parameter list. So `int (*)(int)` and `int (*)(double)` still cannot be distinguished in an
   association list. For that reason `_Generic` matching additionally requires the `is_func_ptr` flag
   to agree (otherwise a plain `int *` matches a function designator — a wrong-arm selection this
   repository really hit).
3. **Function-designator decay for the controlling expression only covers "identifier / unary `*` /
   unary `&`"**: sema parses shallowly and the symbol table only stores a function's return type, so
   the decay logic is completed inside the `_Generic` branch by symbol kind; more complex
   function-designator expressions (for example a conditional expression with functions on both arms)
   are out of scope and fall back to the ordinary expression type.
4. **`_Thread_local` only reaches "the storage class is TLS and the checks follow C11"; there is no
   thread-pointer relocation**: only the scatter-loading path (`ARKCC_FEATURE_ARMCC_KEYWORDS`) emits
   `.tbss`/`.tdata`; in a flat bare-metal image (`--vector-table`) it is ordinary `.data`/`.bss`, placed
   in SRAM and zeroed by `__arkcc_init_globals()`, which is the correct value semantics on a
   single-threaded bare machine. The C backend emits `__thread` verbatim for the host compiler.
   Execution-level evidence: `tls_static_init` (8), `tls_block_static` (6) and `tls_reject` (four
   diagnostics + no image left behind) in `tests/arm_exec/run_arm_exec.py`.
5. **`_Atomic` has a real atomic path only on ARM; the other four targets fail at compile time**: this is
   deliberate — expanding `atomic_store(p, v)` into `*p = v` "looks right" on a single core, and becomes
   a silent wrong answer the moment there are interrupts or a second core. In the non-ARM branch every
   name expands to the undeclared identifier
   `__arkcc_atomic_<op>_not_supported_on_this_target_use_a_mutex`, so the error text is itself the
   manual. To be precise about `Type`: atomicity **has** landed on `Type::is_atomic` (otherwise
   `atomic_int x; x += 1;` after `typedef _Atomic int atomic_int;` could not be caught), but
   "participating in type identity" is still not implemented — this compiler compares `kind` / width /
   `is_const` and the other existing flags, and `is_atomic` takes no part. Three more explicitly
   written gaps: `int *_Atomic p` (qualifier after the `*`) is unsupported; read-modify-write through a
   pointer such as `*p += 1` is not intercepted (`is_atomic` does not propagate through dereference —
   use `atomic_fetch_add(p, 1)`); and `lock xadd` / `cmpxchg16b` are not wired into `x86_64`. Memory
   ordering is always `seq_cst` (critical section + the `__memory_changed()` compiler barrier) and is
   **single-core interrupt-level mutual exclusion**; cross-core / cross-DMA visibility is outside it.
   Execution-level evidence: `atomic_rmw` (10), `atomic_nested_mask` (6: the nested saved value must be
   0,1,1,0), `atomic_wide` (6) and `atomic_reject` (three diagnostics + no image left behind); the
   cross-target matrix is `tests/run_atomic_tests.py` and `docs/ATOMIC.en.md`.

Gate: `python tests/run_c11_keywords_tests.py --arm-as <bin> [--rv-as <bin>]` — 30 items across the ARM
and RV32I targets (11 runtime cases × 2 targets + 8 diagnostic cases), plus three self-checks (a
true/false static-assert contrast, `_Alignof` must not equal the default 4, and a mismatched expectation
must go red).

### 4.10 Complex types (`_Complex`)

`_Complex float` is 8 bytes and `_Complex double` is 16 bytes. Inside an **object** the real part comes
first and the imaginary part second, each stored byte-for-byte at its own floating-point width (little
endian, so the real part of a `double` is its four bytes `[lo, hi]` first):

| Type | Offset 0 | Offset 4 | Offset 8 | Offset 12 |
| --- | --- | --- | --- | --- |
| `_Complex float` (8 B) | `re_f32` | `im_f32` | — | — |
| `_Complex double` (16 B) | `re_lo` | `re_hi` | `im_lo` | `im_hi` |

`sizeof`/`_Alignof` match gcc (8/16, alignment 4/8); a static initial value (such as
`double _Complex g = 3.0 - 2.0i;`) is constant-folded by the front end and written into `.data`, and both
machine backends share the same filling implementation.

**IR value-stack shape**: inside a machine backend a complex value occupies 4 IR words, with the stack top
at the low address, `sp+0 = re_hi, sp+4 = re_lo, sp+8 = im_hi, sp+12 = im_lo` (`_Complex float` only uses
the re/im slots). Taking the real or imaginary part, widening `float <-> double`, and complex conjugation
are all encoded inside a single IR instruction by the `IR_AUX_COMPLEX` aux family, without going through a
function call.

**Return-value ABI**: a 16-byte `_Complex double` does **not** go through sret; it uses the return-value
registers directly:

| Target | `_Complex float` (8 B) | `_Complex double` (16 B) |
| --- | --- | --- |
| ARM (Thumb-2, soft float) | `r0 = re_f32`, `r1 = im_f32` | `r0:r1 = re(lo,hi)`, `r2:r3 = im(lo,hi)` |
| RV32I | `a0 = re_f32`, `a1 = im_f32` | `a0..a3 = re_lo, re_hi, im_lo, im_hi` |
| x86_64 / C backend | rejected (see below) | rejected (see below) |

This matches the soft-float AAPCS of arm-none-eabi-gcc (under soft float a 16-byte composite type is just
two register pairs), so functions compiled by arkc can call library functions compiled by gcc and vice
versa. **sret is used only for struct/union (size > 8)**. The direct reason for choosing return-value
registers instead of sret for complex numbers: the caller does not have to prepare a buffer for the return
value, so all three shapes — "call through a declaration", "call through a function pointer", "call across
translation units" — work automatically. Under sret each of the three needs its own bookkeeping, and
missing any one of them is a silently wrong value (struct/union used to leak exactly like that; see the
passage below).

**Argument ABI**: C99 6.5.2.2 requires arguments to be converted to the parameter type first. If the
converted value is a 16-byte complex value, `irgen` materialises it into a temporary object and pushes
**a single address word**; the callee's `IR_GETARG` sees the size marked on `aux` (> 8) and `memcpy`s it
into the frame from that address. Two notes:

- An 8-byte `_Complex float` travels as a "two-word value", not an address word (same shape as `long
  long`);
- Function-pointer calls are covered too: `parse_declarator` now keeps the parameter types of
  `(*fp)(parameter list)` on the pointer type, so a call through
  `double _Complex (*fp)(double _Complex);` knows the parameter is 16 bytes (earlier versions skipped the
  parameter list as balanced parentheses, so such calls were honestly rejected).

**Explicitly rejected (better an error than a wrong answer)**:

- The x86_64 backend rejects complex global objects and complex operations outright (`_Complex value not
  supported by the x86 backend`) and produces no image; the C backend prints the initial value as-is into C
  source and hands it to the host gcc.
- Passing a complex value through `...`: `va_arg` can only walk consecutive argument **words** and the
  callee has no type information, so the call site reports
  `passing a _Complex value without a _Complex parameter type ...` instead of materialising only half of
  it.
- Global address-constant initial values (function pointers, object pointers, array/member addresses) are
  supported, see the section "Global address-constant initialisers (C11 6.6p9)" below; any initialiser not
  in that form is an error, never a silent zero.

**Function-type typedefs (`typedef Ret F(args);`)**

A typedef name records the real `TYPE_FUNC` type (C99 6.7.1 + 6.7.5: the declared type is "a function
returning Ret"), not a function. Therefore:

- `F *p` is an ordinary pointer to that function type, and `sizeof(F *)` is the target pointer size;
- `F name;` is a function **declaration** — return type, parameter list, the `...` marker, block-scope
  linkage (C99 6.2.2p5), and argument conversion at call sites all behave exactly as if the prototype had
  been written out;
- `F name { ... }` is not valid C (6.9.1 requires an identifier declarator in a definition); it is an error
  rather than a guess;
- `sizeof(F)` / `_Alignof(F)` are errors (6.5.3.4p1 forbids sizeof / alignment of a function type) instead
  of returning a default of 4.

Older versions handed the `(` after the name of `typedef Ret F(args);` to the "function definition /
declaration" branch, discarded the typedef and registered the name as a function; the symptoms were
`sizeof(F *)` reporting `expected an expression`, `F *p;` reporting `expected declaration at top level`,
and `sizeof(F)` silently returning 4. Regression gate: `tests/run_func_typedef_tests.py` (10 runtime cases
per machine backend + 2 "must be rejected" cases).

**Global address-constant initialisers (C11 6.6p9)**

A file-scope pointer object may be initialised with "address of an object with static storage duration ±
integer constant" or with a function address. The implementation does not bake the address into bytes (a
function address does not even exist before linking); it records a `(symbol, byte offset)` triple
(`IrGlobal.init_sym / init_sym_off / init_sym_is_func`) and each backend emits its own symbol reference:

| Initialiser form | ARM (Thumb-2) | RV32I | Note |
| --- | --- | --- | --- |
| `int (*p)(int,int) = add;` | `LDR r0,=add` | `.word add` | function designator |
| `int (*p)(int,int) = &add;` | same | same | `&` does not change function-address semantics |
| `typedef int binop(int,int); binop *p = sub;` | same | same | both the `TYPE_FUNC` and the `is_func_ptr` forms of a typedef are recognised |
| `int gv; int *p = &gv;` | `MOVW/MOVT addr` | `.word gv` | object in this TU |
| `int a[4]; int *p = &a[2];` | `addr + 8` | `.word a + 8` | element stride applied |
| `int *p = &a[1] + 2;` | `addr + 12` | `.word a + 12` | address ± integer constant |
| `int *p = a;` | `addr` | `.word a` | array decays to the first element |
| `char c[8]; char *p = &c[1];` | `addr + 1` | `.word c + 1` | stride from the element type (1 for char) |
| `struct S{int k,j;} s; int *p = &s.j;` | `addr + 4` | `.word s + 4` | member address |
| `int *p = (int*)&a[3];` | `addr + 12` | `.word a + 12` | a cast does not change the address value |
| `int *p=&gv; int **pp=&p;` | `addr` | `.word p` | address of the pointer object itself |
| `static int sv; int *p=&sv;` | `addr` | `.word sv` | static object |
| `static int h(void); int (*q)(void)=h;` | `LDR r0,=h` | `.word h` | static function |

**Forms that must be rejected (implemented; each reports an error and produces no image):**

- `int (*p)(int,int) = add + 1;` — a function type has no stride (C11 6.5.6p2 requires the pointer to
  point at a complete object type); reports `is an address that is not a constant expression (C11 6.6p9)`;
- `int x = f();` — a function call is not a constant expression; reports `the initialiser of the global
  '...' is not a constant expression this build can place in data` (older versions silently wrote 0);
- **ARM object address across translation units** (`extern int other; int *p = &other;`) — ARM global
  objects are not in an ELF symbol table; the data section is laid out sequentially from the fixed base
  `0x20000000`, so another unit's object cannot be named before linking; reports `another unit's object
  cannot be named here`. Cross-TU **function** addresses are exempt (they go through an `R_ARM_ABS32`
  relocation).
- **RV32I object mode "relocation + non-zero offset"** — the ARKOBJ2 relocation table has no addend field,
  so under `-c`, `.word ext + 4` reports `ARKOBJ2 relocation carries no addend; define the symbol in this
  translation unit`; assembly/flat mode (`.s`/`-S`/direct `.bin`) is not restricted, and a cross-TU `.word
  ext` itself works.

Regression gate: `tests/run_func_ptr_global_tests.py` (16 runtime cases × 2 backends, cross-checked against
the host gcc + 3 "must be rejected" cases + 2 groups of cross-TU `-c`/`-link`).

**Address elements inside aggregate initialisers (C11 6.6p9)**

Aggregate initial values may also hold address constants, as long as **the braces are written out level by
level**:

| Form | ARM (Thumb-2) | RV32I |
| --- | --- | --- |
| `int (*tab[2])(int,int) = { add, sub };` | `LDR r0,=add` then `STR` per element | `.word add` / `.word sub` |
| `int gv; int *pa[2] = { &gv, &gv };` | same (`MOVW/MOVT`) | `.word gv` |
| `struct S{int n; int (*f)(int,int); int *p;} s = {3, add, &gv};` | written at member offsets | segmented `.byte` / `.word` at member offsets |
| `struct C t[2] = { {1, add}, {2, sub} };` | same | same |
| `char c[8]; char *cs[2] = { &c[1], &c[2] };` | stride from the element type (1 for char) | same as left |

The implementation is a **cross-check of two independently derived walks**, not duplicated work:

1. `src/irgen.c` walks the AST again (`IrGlobal.init_refs`, one `(byte offset, symbol, addend, is_func)`
   per entry), with offsets computed from the type tree;
2. `src/agginit.c` still fills bytes from "text + type"; for any element where no number can be read but
   the type is a pointer or a function, it asks a backend hook (the `addr_hook` of `ark_agg_fill_ex()`),
   and the backend looks the offset up in `init_refs`: if found it writes a zero placeholder and later
   overwrites it with the real address; if not found it rejects
   (`cannot turn the initialiser ... into data`) instead of silently writing the address as 0.

**Designators and `union` are supported too** (`int *pa[2] = { [1] = &gv };`,
`struct S s = { .a = 3, .p = &gv };`, `union U u = { .p = &gv };`): the walk (`irgen_agg_addr_walk`) drives
offsets with **two cursors** — one `cur` for arrays (`[k]=` sets `cur=k` directly, and each placed value
does `cur++`) and one `f` for structs (walked in declaration order, `.name` repositions to that member) —
and its semantics are exactly those of `ark_agg_fill()`, which fills the bytes. If the two cursors ever
disagree, the hook fails to find an entry at the offset the byte-filling side asks about,
`ark_agg_fill_ex()` returns -1 and rejects, so **the offset reconciliation is itself the safety net** and
nothing is silently zeroed. `union` allows only one active member (more than one is still rejected) because
it has only one offset.

A designator subscript must be an **integer constant expression** (C99 6.6p6), so `[0 + 1]` and
`[1 << 2]` fold; `[i]` (variable), `[]` (empty) and `[-1]` (negative) report
`a designator index must be an integer constant expression` / the same / `a designator index must not be
negative`. This used to accept only a bare literal (`lexer_peek(...).kind == TOK_NUM`); with a non-literal
it left `has_index` at 0 yet still did `expect "]"`, then recursed repeatedly on the misplaced token and
finally ended in `[arkcc] FATAL: memory pool exhausted` — a crash-level failure that violates "better an
error". The current `parse_designator_index()` reports one clear error when constant folding fails, skips
tokens up to the `]`, lets initialiser parsing continue, and fails the build via `error_count`.

**Chained designators (`.f[1].g = v`, `[i][j] = v`) are supported**

C allows a chain of any depth: `.p[1].y = 7` enters member `p` with `.p`, its element 1 with `[1]`, and
finally names a member of that element with `.y`. The old parser accepted exactly **one** sub-designator
and reported `unexpected token in expression` from the third link on.

Each link of the chain is one `AST_INIT_FIELD` whose `value` is either the initialiser of the last link or
a **one-element brace level holding the next link** -- exactly the shape `{ .f = { .g = 1 } }` already
folds to. So nothing downstream changed (`irgen.c`'s address walk, `agginit.c`'s byte filling): the
existing "recurse one level deeper + reconcile two offset cursors" machinery walks the chain as-is.
`parse_designator_item()` is that recursion: read `.name` or `[constant index]`; if the next token is
still `.`/`[` recurse for the next link and wrap it in a one-element `AST_INIT_LIST`, otherwise read
`= initialiser`.

| Form | Result |
| --- | --- |
| `struct R r = { .p[1].y = 7, .tag = 5, .p[0].x = 3 };` | each value lands in its own slot, neighbours stay 0 |
| `static struct R g = { .p[1].y = 7, ... };` | same, on the static-data side |
| `int m[2][3] = { [1][2] = 4, [0][1] = 6 };` | `[i][j]` is a two-link subscript chain |
| `struct R q = { .p[0] = { 9, 8 }, .tag = 2 };` | a link may be followed by a **braced** initialiser, not just a scalar |

An index that does not fold (`[i]`, `[]`, `[-1]`) still reports its existing error at the link where it
appears and skips tokens up to the `]` (inside `parse_designator_index()`); the whole chain is then
abandoned and parsing skips to the next `,` or `}` of this level, so one bad index yields one diagnostic
instead of a cascade.

**Forms that must be rejected (implemented; each reports an error and produces no image):**

- **Address of an automatic variable**: `static int *pa[2] = { &local, &gv };` — reports `is an address
  that is not a constant expression (C11 6.6p9)` (the object name in that message is the internal symbol
  name, e.g. `ark_sl_main_pa`);
- **Function + offset**: `int (*t[2])(int,int) = { add + 1, sub };` — same.

**String-literal elements are supported too** (`char *cs[2] = { "xy", "cd" };`): an element stores the
literal's **address**, not its characters. Each element needs an **independent** pooled-literal label named
after the element's byte offset — otherwise two elements point at the same string (`cs[1][0]` reads `'x'`
instead of `'c'`), a mistake that compiles, runs, and is only numerically wrong.

| Target | Label name | Data side |
| --- | --- | --- |
| ARM (Thumb-2) | `.L_gstr_<global id>_<offset>` | `LDR r0,=.L_gstr_<gi>_<off>` then `STR` |
| RV32I | `.Lgstr_<object name>_<offset>` | `.word .Lgstr_<name>_<off>` |

Note that the label naming follows each backend's **existing** prefixes (`.L_gstr_` with an underscore on
ARM, `.Lgstr_` without on RV); do not unify them — each shares its prefix with the scalar pooled literal of
`char *p = "hi";`, and renaming would collide.

**Narrow strings only**: `char *cs[2] = { L"xy", "cd" };` reports `is a wide string literal; only narrow
string literals can be pooled as address constants here` — a wide literal would have to be widened
byte-by-byte and the initialiser text does not carry that information. The designator form
(`{ [1] = "x" }`) works too, and **the label offset follows the designator**:
`char *cs[2] = { [1] = "x" };` pools to `.L_gstr_<gi>_4` / `.Lgstr_cs_4` (offset 4), not `_0` — writing
`_0` would still assemble and run, but `cs[1][0]` would read the wrong byte, which is why the RV assembly
assertion pins this case.

In the implementation, string elements and symbol elements **share the same `init_refs` table**: each entry
has either a `sym` or a `str` (`IrSymRef.str`), and the backend dispatches on lookup by offset. No parallel
table is needed and the offset reconciliation mechanism is reused unchanged.

**Function-pointer array declarators** are supported as well: in `int (*tab[2])(int,int);` the `[2]` sits
inside the parentheses (`(*tab[2])`), and the old parser did `expect ")"` directly after the name, reporting
`#18: expected a ")"`; now the array dimension inside the parentheses is parsed first (an integer constant
dimension only, else `the dimension of an array of function pointers must be an integer constant
expression`) and then the outer parameter list is attached to the pointer type.

Regression gate: `tests/run_agg_addr_tests.py` (32 runtime cases × 2 backends, cross-checked against the
host gcc, 9 of them brace elision; 8 "must be rejected" cases; 3 RV assembly assertions: `.word` `add` /
`.word sub`, the string case must contain two `.asciz` and two different `.word .Lgstr_cs_<off>`, and the
designator case must be `.word .Lgstr_cs_4` — guarding against three false greens that run but are wrong:
"folding the address into a number", "two elements sharing one label", "the subscript read but never
applied to the offset"). The trailing SELFCHECK verifies once each for `fp_array` (46), `str_ptr_array`
(240), `ptr_designator` (0) and `ptr_designator_gap` (17) that a wrong answer would be caught.

**Brace elision (C99 6.7.9p20) is supported**

Inner braces may be omitted; values fill the flattened layout in order:

| Form | Result |
| --- | --- |
| `int a[2][2] = {1, 2, 3, 4};` | `a[1][1] == 4` (the cursor must wrap to the next row once one is full) |
| `struct T { int a, b; } t[1] = { 1, 2 };` | `t[0].b == 2` |
| `struct T { int *p, *q; } t[1] = { &gv, &gv };` | each member gets an address |
| `char m[2][6] = { "ab", "cd" };` | one string per row (a string is itself one element) |
| `int x = { 5 };` | redundant braces around a scalar (C99 6.7.9p11) |
| `int a[][2] = { 1, 2, 3, 4 };` | infers 2 rows (from "values per element", not from the item count) |
| `struct B { int a:3, b:5; } x = { 1, 2 };` (block scope) | `a==1`, `b==2` (bitfields go through `IR_STORE_FLD`) |

Three walks must change together; miss one and you get "some forms work, some report an error":

- `src/agginit.c` (global data, text driven) and the two AST walks in `src/irgen.c` (global address
  elements `AaggWalk`, block scope `LocalAggWalk`) are all **one cursor per level, handing leftover values
  back to the caller once a subobject is full**: full means `return` (not an error), and the level that
  owns the closing brace checks for "values not consumed". Writing `return -1` would make
  `int a[2][2] = {1,2,3,4}` fail at the second row; writing "keep consuming the next level's values" would
  write 3 and 4 into `a[0]`.
- The struct branch `if (!f) return;` (a non-braced run hands back to the caller) and the block-scope
  `if (!braced) return;` are two spellings of the same rule; changing the local side to continue with
  `w->i++` would eat the caller's values and leave `t[0].b` at 0.
- In `ark_agg_object()` a string counts as "carrying its own level of braces" only when the **element type
  is an array**; an unconditional shortcut would make `struct S { char n[4]; } s[] = {"ab"}` fail with
  "missing braces".
- `walk` must **skip but not bail** on a string element (the bytes belong to `ark_agg_fill`), otherwise the
  case "the same aggregate has both strings and addresses" would never record the address.
- A block-scope string initialisation expands into a `memcpy` call, so the gate start-up (`ARM_START` /
  `RV_START` in `examples/run_va_gate.py`) must provide `memcpy` — without it such cases fail at link time,
  which amounts to never having tested them.

Boundaries still rejected (error, no image):

- **Designator + elided braces**: array top level `int a[2] = { [0] = 1, 2 };` (gcc rejects it too);
- **A string mixed with bare scalars in the same struct element, with the array dimension unspecified**:
  `struct S { char n[4]; int *p; } s[] = {"ab", &gv};` — how many values one element consumes depends on
  which member the string lands in, and guessing wrong means a wrong `sizeof`; better an error;
- **More than one value for a scalar**: `int x = { 5, 6 };` reports
  `has too many values: a scalar takes exactly one` (same at block scope);
  `double _Complex z = {3.0, 4.0};` reports `is a scalar; '{re, im}' is not a brace-elided form` — a scalar
  initial value can only be one expression, and GCC merely warns and drops the imaginary part, a wrong
  answer we do not copy;
- **Extra values for an array or struct**: block scope used to **silently discard** extra elements with no
  diagnostic at all; it now emits a GCC-style warning
  `excess elements in the initialiser are ignored: the array holds only 2` (`the object holds only N` for a
  struct), warns once, stays at `rc=0`, and **leaves the bytes written unchanged** (official accounting for
  the new diagnostic: host `text 556 740 → 557 100`, H743 firmware `text 438 812 → 439 060`). The global
  `int a[2] = {1,2,3}` still reports `cannot turn the initialiser ... into data` (a correct but not the most
  apt wording; a known item).

**struct/union (8 bytes or less) return values and whole-aggregate copies: store the object's real width**

A small aggregate comes back in registers (ARM `r0`/`r1`, low word first) with only **`ceil(sz/4)` words** on
the caller's stack -- one word for a 1-byte struct, two for an 8-byte one. So "always two words / always store
8 bytes" cannot receive it: the store width has to be the object's real width, and there is no 3/5/6/7-byte
store, so those widths are composed from a word duplicated with `IR_DUP`:

| Width | How it lands |
| --- | --- |
| 1 / 2 / 4 | one `STRB` / `STRH` / `STR` |
| 3 | low 2 bytes `STRH` to +0; the remaining word **shifted right by 16** then `STRB` to +2 |
| 5 / 6 | high word to +4 (1 / 2 bytes), drop the high word, low word to +0 |
| 7 | high word to +4 (2 bytes), shifted right by 16 then `STRB` to +6, low word to +0 |
| 8 | one 8-byte store (two words) |

Two silent wrong answers used to live here -- both compiled fine and were only slightly wrong at run time:

- **Declaration-initialisation `struct T b = a;` copied just the first word**: `irgen_expr()` on an aggregate
  lvalue pushes only its first word, and storing that as an 8-byte value made the second half of the object
  read an unrelated stack slot. Lvalues now copy through "take the address + `IR_MEMCPY`", byte-exact.
- **Whole-aggregate assignment stored 4 or 8 bytes**: 1/2/3/5/6/7-byte structs were rounded up and
  **clobbered the neighbouring object** (measured: `v[1] = t` inside `struct S3 v[3]` wrote into `v[2]`).
  Anything with an address now goes through `IR_MEMCPY`; only register returns use the width table above.
- **When the right-hand side is a struct-returning call, the assignment expression's value width disagreed
  with its consumers**: `v[1] = f3();` used to yield the *destination address* (one word), while
  `irgen_discard_result` pops two words for a 5..8-byte aggregate -- so every such statement lost one IR-stack
  word and moved the frame cursor into slot 0, where **the next `PUSH` overwrote the first local** (measured:
  `{struct S5 z[3]; z[1] = f5();} if (0) {}` returned 0 instead of 5, and `if (1) s += 0;` turned `s` into 1).
  The assignment expression now yields the aggregate value itself (one word for 3 bytes, a low/high pair for
  5..8), which is the same shape every other aggregate expression produces.

Gates: `struct_narrow_return` in `tests/arm_exec/run_arm_exec.py` (1..8-byte returns one by one, expected
values computed by the host compiler), `struct_narrow_copy` (declaration-initialisation and whole-aggregate
assignment for 1..8 bytes, with SRAM pre-filled with `0xAA` and the neighbours inside a struct array checked,
so an over-wide store cannot slip through), and `struct_narrow_call_assign` (whole-aggregate assignment whose
right-hand side is a 3- or 5-byte struct return, followed by stack-pushing statements, so both the stack drift
and an over-wide store are caught).

**Compound literals `(T){...}`: they are lvalues, and `irgen_expr()` hands out the ADDRESS**

`(struct S){...}` is an **lvalue** (C99 6.5.2.5), so for an aggregate type `irgen_expr()` pushes the
**address** of its storage. That is exactly right for taking an address, decaying to a pointer or
selecting a member, and exactly wrong wherever a *value* is wanted: the address of a stack slot went out
as if it were the data. There is a second layer under it -- `sema_expr()` has no `AST_COMPOUND_LITERAL`
case, so its default arm leaves the node typed `int`, and every consumer that decides "aggregate or
scalar" by looking at `expr->type` (argument classification, `return`, an element of an initialiser
list, whole-aggregate assignment) then took the scalar road.

The fix has two halves: `irgen_expr_type()` answers `lit_type` for a compound literal (the only honest
type), and every value context reads the object back through its address at its own width instead of
calling `irgen_expr()` directly:

| Context | Before (measured) | After |
| --- | --- | --- |
| `f((struct S1){7})`, 1-byte struct argument | `-48` (a stack address) | `7` |
| `f((struct S5){1,2,3,4,5})`, 5-byte argument | `-143` (a stack address) | `16` |
| `return (struct S1){7};` | `-72` (a stack address) | `7` |
| `struct S1 a[2] = {(struct S1){4}, (struct S1){9}};` | element held an address, rest zero | `4` / `9` |
| `struct S1 s; s = (struct S1){6};` | stored an address | `6` |

The other half was hidden behind the first and had to be fixed with it: AAPCS passes a 5..8-byte
aggregate as **two words**, but the backends' `IR_GETARG` tested `st_sz == 8`, so a 5/6/7-byte struct
parameter only ever received the low four bytes (measured: `struct S5{char a,b,c,d,e;}` passed by value
read `s.e` as 0 and answered 1 instead of 16). ARM and RV32I carried the same mistake and are fixed the
same way (the test is now `st_sz > 4`); every frame slot is rounded up to 8 bytes by `alloc_local()`, so
the extra word cannot reach a neighbour.

**struct/union (larger than 8 bytes) return values: both machine backends use sret (a hidden buffer pointer)**

| Target | Who allocates the buffer | In / out | First argument | Stack arguments |
| --- | --- | --- | --- | --- |
| ARM (Thumb-2, soft float) | caller frame (`r6`-relative offset) | passed in `r0`, returned in `r0` | `r1` | not shifted |
| RV32I (psABI) | caller frame | passed in `a0`, returned in `a0` | `a1` | shifted by one word |

The buffer is **one per call site**, not one per function and not one shared: `f(mk(1), mk(2))`,
`struct S a = f(), b = g();` and `mk(1).field` all require several results to be alive at once; sharing one
buffer would let the later overwrite the earlier, and putting the buffer below `sp` would let the callee's
own frame clobber it. Each buffer is **8-byte aligned** — the callee may use `STRD` to store `double` /
`long long` members, and an unaligned address faults outright on ARMv7-M.

**Whether a call site is sret is decided by bits in the `val` field of `IR_CALL`**: bit 36 = this call
returns a struct/union with `size > 8`; bits 37..52 = payload byte count (> 0xFFFF is an error in `irgen`,
never silently truncated). These bits are stamped by `irgen` from **the type of the call expression** (C99
6.5.2.2: the type of a call expression is the return type of the called function), so all three shapes
"visible at the call site, invisible in the definition" are automatically right:

- only declared, defined in **another translation unit**;
- called through **a function pointer** (the callee's name does not exist at the call site at all);
- appearing only in a forward declaration, never defined in this unit.

This path replaces the ARM backend's earlier approach of "scan this translation unit's function
definitions, build a name table, look up by name". The table lookup missed all three shapes above, so they
were emitted as the AAPCS default (**without** the hidden pointer) while the callee wrote through `r0` as
sret — measured in a cross-TU `tu1.s`, `BL mk` has no `ADD r0, r6, #N` in front of it and `r0` holds the
first argument `3`. RV32I's earlier approach was even more subtle: it put **an address inside the callee's
frame** into `a0`. Single-threaded, the caller `memcpy`s out immediately afterwards and the callee's stack
has not been reused yet, so it measured correctly (returning `struct S{a,b,c}` gives 345, 89 after
masking); but after the callee's `ret` that address is dead, and **an interrupt or signal reusing the same
stack reads stale data**. This debt has been implemented per psABI and retired.

Limit and diagnostics: each function has at most 64 sret call sites (`sret_call_buf_off[64]`); beyond that
it reports `sret call sites ... at most 64` instead of quietly allocating one buffer too few. Complex values
do not take this path (they return directly in `r0/r1/(r2/r3)` or `a0..a3`).

Gates:
- `python tests/run_rv_sret_tests.py --rv-as <bin>` — 13 RV32I cases actually executed (0/4/9 arguments,
  a by-value parameter, `f().m`, `f(g(),k())`, recursion, variadic, function pointer, same-depth stack
  reuse, a 160-byte payload) plus an expected-value self-check;
- `python tests/arm_exec/run_arm_exec.py --selfcheck` — ARM actually executed, where
  `sret_cross_tu` / `sret_indirect` / `sret_live_results` / `sret_recur` target the table above. Every case
  is recompiled once more with `--reg-top`, and the value must not change with the code path.

Gate: `python tests/run_complex_tests.py --arm-as <bin> --arm-libgcc <libgcc.a> --rv-as <bin>`, 38 cases × 2
targets (ARM and RV32I each assemble → link → really run under unicorn, comparing the **run exit code**
rather than "did it report an error"). The soft-float helpers (ARM `__aeabi_f2d`/`__aeabi_d2f`, RV
`__extendsfdf2`/`__truncdfsf2`) come from libgcc, so **the runtime library must be linked**.
Trimmed-build gate:
`python tests/run_complex_gate.py --arkcc <full binary> --arkcc-off <ARKCC_FEATURE_COMPLEX=0 binary>` —
verifies at once that "the full build accepts / the trimmed build rejects with a reason / the trimmed build
still accepts ordinary C / a source without `_Complex` assembles byte-for-byte identically in both builds /
`-fno-complex` reports an error".

## 5 Multi-backend architecture

### 5.1 Backend interface

File: [include/backend.h](../include/backend.h)

```c
typedef struct ArkBackend {
    const char *name;
    const char *triple;
    int pointer_size;
    int (*emit_asm)(IrProgram *m, char *out, int cap);
    int (*assemble)(const char *asm_text, unsigned char *out, int cap);
    int (*link)(unsigned char *code, int size, struct LinkContext *lc);
} ArkBackend;
```

- `emit_asm`: translates IR into textual assembly (or target C code), writes it into `out`, and returns the
  byte count.
- `assemble`: encodes textual assembly into machine code. The `c` backend passes the assembly text through
  to the host toolchain; `riscv32` emits GAS text and encodes it with its own flat-image assembler; `x86` /
  `x86_64` use their own encoders (`%N` operands are rejected, and an unknown mnemonic with a `rep` prefix
  likewise reports an error instead of emitting a bare prefix).
- `link`: relocates cross-function symbols (the ARM backend uses it to backfill `BL` offsets).

### 5.2 Implemented backends

| Backend | Directory | Entry symbol | Main purpose |
| --- | --- | --- | --- |
| `arm` | [src/backend/arm/](../src/backend/arm) | `ark_backend_arm()` | STM32 Cortex-M3/M4/M7/M33 (Thumb-2), full DWARF + TLS + Scatter |
| `x86_64` | [src/backend/x86_64/](../src/backend/x86_64) | `ark_backend_amd64()` | SysV AMD64: 8-byte pointers, `rdi rsi rdx rcx r8 r9` + `xmm0-7` + 8-byte stack slots, 0x400000 flat image; carries its own 64-bit encoder. Aliases `amd64`/`x86-64` |
| `x86` | [src/backend/x86_64/](../src/backend/x86_64) | `ark_backend_x86_64()` | i386 (32-bit, cdecl) GAS assembly; aliases `i386`/`i686`/`x86_64-msvc`/`x86-msvc` |
| `riscv32` | [src/backend/riscv32/](../src/backend/riscv32) | `ark_backend_riscv32()` | Emits RV32I assembly (GAS) |
| `c` | [src/backend/c/](../src/backend/c) | `ark_backend_c()` | IR -> readable C source (the main host-testing path) |

Registry: [src/backend/registry.c](../src/backend/registry.c).
Adding a backend means adding one registration line there. Aliases (`g_backend_aliases[]`) are resolved
only as a fallback after an exact match fails and do not occupy extra registration slots, so
`--list-backends` still shows each backend once and prints its aliases on the `aliases:` line.

### 5.3 Choosing a backend

```powershell
.\arkcc.exe --list-backends
.\arkcc.exe foo.c -target x86 -S -o foo.s
.\arkcc.exe foo.c -target x86_64 -S -o foo.s      # alias, equivalent to the line above
.\arkcc.exe foo.c -target riscv32 -S -o foo.s
.\arkcc.exe foo.c -target c -S -o foo.gen.c
```

`--list-backends` also prints each backend's aliases, for example:

```
Available targets:
  arm        armv7m-thumb2-eabi
    aliases: thumb, thumb2, cortex-m
  x86        i386-pc-linux-cdecl
    aliases: x86_64-msvc, x86-msvc, i386, i686
  x86_64     x86_64-unknown-linux-gnu
    aliases: amd64, x86-64
  riscv32    riscv32-unknown-elf
  c          host-c-source
```

An unknown backend name does `exit 1` directly and prints `[arkcc] unknown target '...'`.

### 5.4 CPU selection

The ARM backend can switch instruction set and default alignment by CPU name:

```powershell
.\arkcc.exe foo.c -target arm -mcpu=cortex-m7 --fpu=hard -S
.\arkcc.exe foo.c -target arm --cpu=Cortex-M4 --thumb -S
```

CPU selection lives in `include/cpu.h` + `src/cpu.c` and sets the corresponding predefined macros
automatically (see 9.5 for details).

### 5.5 Scatter description files

The ARM backend can parse armcc-style Scatter files (`.sct`); the implementation is in `include/scatter.h`
+ `src/scatter.c`. A Scatter file describes the physical and execution addresses of each section
(`.text`/`.data`/`.bss`/`.ark_heap`/`.ark_code` and so on), and is commonly used in embedded systems with
several memory regions (for example the DTCM / AXI SRAM / Flash partitions of an STM32H7).

**Currently supported**:
- ✅ Parsing `.sct` (`scatter_parse_file`) and GNU `.ld` (`linker_script_parse_file`)
- ✅ Conversion both ways: `.sct` ↔ `.ld` (in `-S` mode)
- ✅ Looking up an execution address by section name (`scatter_lookup_addr`,
  `scatter_get_er_base_for_section`)
- ✅ **Scatter-aware linking**: in `-link` mode it parses `.sct`/`.ld` → extracts flash_base/initial_sp →
  generates a 256-entry Cortex-M vector table → moves the code → adjusts symbol/relocation offsets
- ✅ Single-file `.bin` mode: `arm_link()` performs vector-table generation and offset adjustment
- Command line: `--scatter <file>`, `-T <file>`, `--linker-script <file>`, `--script <file>`,
  `--uvprojx <file>`

**Who actually places the sections?** On the armcc5 path armlink does it (through the `--scatter=<sct>`
option) and arkCC only emits assembly/object code. On the self-hosted path (arkCC running on an STM32
board, in `-link` mode or single-file `-c`/`-o .bin`), arkCC's own `arm_link()` parses the scatter file,
generates the Cortex-M vector table and performs the symbol/relocation offset adjustment, with the machine
code placed in `.ark_code` and routed to AXI SRAM by the scatter file.

### 5.6 Assembly files (`.s`/`.S`/`.asm`) as input

arkCC can compile `.s`/`.S`/`.asm` assembly files directly into machine code; the ARM backend has a full
Thumb-2 textual assembler (`arm_assemble()`):

```powershell
.\arkcc.exe startup.s -target arm -o startup.bin
.\arkcc.exe myfunc.S -target arm -c -o myfunc.ark_obj
.\arkcc.exe main_asm.asm -target arm -o main_asm.bin   # armasm / MSVC spelling, equivalent
```

**Trigger rule**: decided by file extension, accepting `.s`, `.S` (the traditional spelling) and `.asm`,
`.ASM` (the armasm / MSVC spelling), case-insensitively; the decision is centralised in `is_asm_input()`
(`src/compiler.c`). On a hit the front-end pipeline (preproc/lex/parse/sema/irgen) is skipped and
`be->assemble()` is called directly.

**Assembler capability**: two-pass assembly plus relocation, recognising
`.thumb`/`.thumb_func`/`.global`/`.section`/`.text`/`.data`/`.bss`/`.type`/`.size`/`.word` and similar
directives, and encoding Thumb-2 instructions as 16/32-bit binary.

**How it differs from `-S`**: `-S` is an **output** mode (generate assembly text), whereas a `.s` file
input is an "assembly → machine code" path. If `-S` is also given for a `.s` input, the assembly text is
emitted as-is (equivalent to a copy).

**Assembly errors are not silent**: on an unknown mnemonic, an illegal register operand, or an immediate
that cannot be encoded, the assembler prints `[asm-arm] error: ...` and exits non-zero, **writing no
output at all** (it internally emits NOP placeholders only to keep scanning subsequent lines, so one run
reports more than one error). That way "the assembly passed" is never an empty claim.

### 5.7 Object format (`-c` / `-link`)

`-c` produces an ARKOBJ2 container: `"ARKOBJ2\n"`(8B) + u32 code length + code body + u32 symbol count +
symbols (name_len/name/offset/type/weak) + u32 relocation count + relocations. Both C sources and assembly
sources go through this one writer, so the object format is identical on both paths.

Objects produced by `-c` from `.c` and `.s` inputs can be mixed and handed to `-link` directly:

```powershell
.\arkcc.exe a.c     -target arm -c -o a.ark_obj
.\arkcc.exe b.s     -target arm -c -o b.ark_obj
.\arkcc.exe -link a.ark_obj b.ark_obj -target arm -o ab.bin
```

Three rules at link time:

1. **Each translation unit places its own `.data`/`.bss`**, and the object declares the SRAM window it
   occupies using the reserved symbols `__arkcc_ram_start`/`__arkcc_ram_end` (`type=2`, value is an
   absolute address) at the tail of its symbol table. An older reader can simply ignore those last two
   entries; the header format is unchanged.
2. **Two objects that both carry a RAM window are an immediate error**: the data area does not participate
   in relocation, so as soon as `[start,end)` overlaps it prints
   `[link] error: SRAM overlap between objects #i and #j` and does `exit -8`, producing no image — because
   silently producing an image would give a broken binary with "two sets of globals stacked on the same
   address". With only one object carrying RAM (or none) linking proceeds normally.
3. **Duplicate definitions of compiler-private runtime symbols (names starting with `__`, such as
   `__aeabi_*`) are merged silently**, followed by one line
   `[link] note: N duplicate compiler-runtime symbols merged`; a user symbol with a duplicate strong
   definition is still warned about individually.

### 5.8 Base-address contract for multi-object linking (`--reloc-data` / `--reloc-text`)

arkc bakes the **absolute addresses** of `.data`/`.bss`/`.rodata` into the instruction stream
(`MOVW`+`MOVT`), so an object is only valid for the layout it assumed at compile time. The correct way to
link several objects is therefore not "compile ad hoc and let the linker sort it out":

```sh
# compile every object against the same .sct (data base = that .sct's +RW region)
.\arkcc.exe a.c -target arm --scatter app.sct --reloc-data --reloc-text --vector-table -c -o a.obj
.\arkcc.exe b.c -target arm --scatter app.sct --reloc-data --reloc-text -c -o b.obj
# link: --reloc-data moves b's data window after a and rewrites b's addresses;
#       --reloc-text fixes intra-section absolute addresses (string literals, etc.) object by object
.\arkcc.exe -link a.obj b.obj -target arm --scatter app.sct --reloc-data --reloc-text --vector-table -o app.bin
```

Both switches mean "**record the sites at compile time + rewrite by delta at link time**"; with them off,
the output is byte-for-byte unchanged (that is, the old behaviour).

- `--reloc-data`: makes **the second and later** objects each occupy their own SRAM range (8-byte aligned,
  placed after the previous one) and changes their `.data`/`.bss` addresses to the new base; at the same
  time it **chains the `__arkcc_init_globals` of all objects together** — otherwise duplicate-symbol
  merging keeps only the first copy and the later objects' initial values are never written (the symptom is
  globals stuck at 0 and a wrong answer with no error reported).
- `--reloc-text`: fixes, object by object, the absolute addresses inside the code section that point at
  **this object's own code / read-only data**. The first object keeps its original base, so single-object
  linking is unaffected.

**Base-address consistency is guarded**: if an object's declared SRAM window falls outside the scatter
file's `+RW` region — typically because `--scatter` was forgotten at compile time and the default
`0x20000000` is still in effect — `-link` no longer produces an image and instead reports

```
object #0 puts .data/.bss at 0x20000000 but the scatter file puts RW at 0x24072000: ...
```

That error is valuable: the corresponding bad image shows up on hardware as `CFSR=0x82` (`DACCVIOL`) and
`MMFAR=0x20000000` on the first write to a global. **It is only caught when exactly one object carries
RAM** (when both do, the overlap check already fails first), which is precisely the easiest case to miss.

On the arkcc command line both switches default to **off** (with them off the output is byte-identical to
the old behaviour), so the example above must spell them out; `--no-reloc-data` / `--no-reloc-text` only
turn an already enabled switch back off. Forgetting one does not make the linker guess -- the addresses
stay where they were compiled for:

- with `--reloc-text` off and an object placed at a non-zero base, `-link` prints
  `[link] warning: N object(s) are placed at a different address than they were compiled for ...`
  (new in 0.8.7). The measured wrong answer behind that warning: two objects where the second holds
  `const char *a = "abc"; return a[0] - 80;` returns -22 without `--reloc-text` and the correct 17 with
  it, with no other diagnostic in between. Read the warning as "the linker cannot check this", not
  as "the address is certainly wrong": objects compiled with the same `--scatter` the link uses already
  hold the right addresses, and the warning only says the linker has no evidence either way.
- the on-board `cc`'s `build` / `run` subcommands turn `--reloc-text` on themselves (see
  `mdk/STM32H743_ArkCC/User/main.c`), so that path needs no flag; the host tool has no such default.

### 5.9 Intra-procedural memory lint (`--warn-mem`)

One pass over the AST after semantic analysis. It reports four things:

- **returning the address of an automatic object**: `return &x;`, `return local_array;`,
  `return &local.field;`, `return (T){...};`;
- **double free / use-after-free inside one function**: only for a pointer that came directly from
  `malloc`/`calloc`/`realloc`/`strdup`, never escaped and never reassigned;
- **an automatic object's address stored into static storage**: `g = &x;`, `g = local_array;`,
  `g = (T){...};` (new in v0.8.4; `g = "abc"`, `g = 0`, and a local pointer to a local array stay
  silent);
- **a constant subscript outside a known array bound**: `int a[4]; a[4];`, `a[-1];` (new in
  v0.8.4; only named array objects -- `p[8]`, `a[i]` and `"ab"[5]` stay silent).

Neighbouring shapes stay silent (`realloc` revival, `free(p + 1)`, a single-sided `if (c) free(p)`,
ownership handed to another function, any function containing `goto`/`asm`, any function whose
tracking table overflowed). **What is reported can be proven; what is not reported is not thereby
safe** — ownership is not in C's type system, so this pass gives no Rust-style guarantee. See
[MEMLINT.en.md](MEMLINT.en.md) for the full boundary.

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--warn-mem` / `--no-warn-mem` | off | the last one on the command line wins |
| `warn_mem=1` under `[features]` | off | the config-file spelling; the command line wins |
| `ARKCC_FEATURE_MEMLINT` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | at `0` the pass is not compiled in at all, and both `--warn-mem` and `warn_mem=1` are refused with `C3900U` instead of pretending the check ran |

The diagnostics carry **no armcc code** (codes are used only for measured armcc behaviour), so
`--diag_suppress` cannot target them; turning them off means turning `--warn-mem` off. Measured
cost: `+6,584 B` text at `-O2` and `+5,516 B` at `-Os` on host x86-64 (all four checks, measured
with `ARKCC_FEATURE_ENUMCHECK=0` to isolate), zero `data`/`bss`; with the
pass off the 12 target objects are byte-identical to the previous release. Gate:
`tests/run_memlint_tests.py` (`make test-memlint`).

### 5.10 A `switch` that misses an enumerator (`--warn-enum`)

A separate pass over the AST after semantic analysis. It does one thing: **when the controlling
expression has enum type, the `switch` has no `default:` label, and its `case` labels do not cover
every enumerator of that enum, issue one warning.**

```c
enum Color { RED, GREEN, BLUE };
switch (c) { case RED: break; case BLUE: break; }   /* Warning: ... missing: GREEN */
```

- **Values decide coverage, not names**: `case 0:` and `case RED:` cover the same enumerator, and
  two enumerators sharing a value are covered together -- matching the runtime `switch`.
- **Only `switch` on an enum type**: `switch (int_var)` over enum constants is not checked (the
  type is what says "this value comes from that set").
- **Nested switches are judged independently**: collecting `case` labels never descends into an
  inner `switch`.
- **More than 64 enumerators or 64 case labels: skipped entirely** -- a truncated comparison could
  claim a value is missing when it is merely beyond the table.

**This is a lint, not a guarantee that the switch handles every value**: in C an enum variable may
legally hold a value no enumerator names (an `int` converted to the enum type). It only answers
whether every enumerator the source itself declared is named here. See
[ENUMCHECK.en.md](ENUMCHECK.en.md).

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--warn-enum` / `--no-warn-enum` | off | the last one on the command line wins |
| `warn_enum=1` under `[features]` | off | the config-file spelling; the command line wins |
| `ARKCC_FEATURE_ENUMCHECK` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | at `0` the pass is not compiled in, and both `--warn-enum` and `warn_enum=1` are refused with `C3900U` |

Measured cost: `+1,852 B` text at `-O2` and `+1,548 B` at `-Os` on host x86-64, zero
`data`/`bss`. Gate: `tests/run_enumcheck_tests.py` (`make test-enumcheck`).

### 5.11 The configurable pass pipeline (`--pipeline` / `--print-pipeline`)

The optimization and lint stages no longer live in `opt_run()`'s `#if`/`if` ladders and in every
call site; they are **declared once in a table and executed by one loop** (`src/pipeline.c`).
Each row says: the stage name, the profile it belongs to, the shape of its `-O` gate, its own
switch, and how to explain a skip.

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--pipeline=full` | yes | every stage still follows its own switch and `-O` level, i.e. the historical behaviour; **byte-identical to not writing the option** |
| `--pipeline=lite` | | only `ast.memlint`, `ast.enumcheck`, `ir.constfold`, `ir.dce` may run; `ir.dce-cfg`/`ir.inline`/`ir.vectorize` are skipped with a recorded reason |
| `--print-pipeline` | | print the resolved stage table (`run`/`skip` plus reason) and then compile |
| `pipeline=lite` under `[opt]` | `full` | the config-file spelling; **an unknown value warns and keeps the previous value**, it never falls back |
| `ARKCC_FEATURE_PIPELINE_DUMP` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | trims only the stage names and reason strings; at `0` `--print-pipeline` refuses with `C3900U` (an empty table would read as "nothing runs") |

Three rules:

- **A skipped stage must say why**, and the reason is the gate that actually failed
  (`off (-fno-opt-dce)` is never reported as `needs a higher -O level`); a stage that was trimmed
  out of the build says `not compiled into this build`, which is reported separately from
  "the user turned it off".
- **There is no `none` profile**: turning everything off is already spelled `-O0` with no lint
  flags, and a second spelling would give one image two generation paths.
- **This layer does not change semantics**: under the default `--pipeline=full`, all 480 `-S`
  outputs (80 example sources × `-O0/-O1/-O2` × `arm/x86-64`) are byte-identical to 0.8.4, and
  the x86-64 self-host object digest is unchanged.

A defect fixed on the way: `-fno-opt-constfold` / `-fno-opt-dce` were **accepted but did
nothing** up to 0.8.4 (the old `opt_run()` only looked at the `-O` level); `GATE_FLAG_AND_LEVEL`
makes them work.

Known limit: `ir.vectorize` uses the OR gate, so it also runs at host `-O0` (historical
behaviour; changing it would move `-O0` output), and `lite` is a stage ceiling rather than `-O0`
-- `--pipeline=lite -O2` still runs folding and DCE. See [PASS_PIPELINE.en.md](PASS_PIPELINE.en.md);
gate: `tests/run_pipeline_tests.py` (`make test-pipeline`, 27 assertions).

### 5.12 Discarded return value (`--warn-unused-result`)

If a function is declared `__attribute__((warn_unused_result))` (or glibc's
`__warn_unused_result__`, or the `__must_check__` that the kernel's
`__must_check` macro expands to) and does not return `void`, then using its call
as a whole statement -- discarding the value -- is reported:

```c
extern int __attribute__((warn_unused_result)) f(void);
void g(void) { f(); (void)f(); }     /* the first warns, the second is silent */
```

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--warn-unused-result` | off | turn the check on; `--no-warn-unused-result` turns it off |
| `warn_unused_result=1` in `[features]` | `0` | the config-file spelling |
| `ARKCC_FEATURE_UNUSEDRESULT` (compile time) | `1` on the host, `0` in `ARKCC_PROFILE_STM32_MIN` | where the feature is absent both the command line and the config file are refused with `C3900U` plus the rebuild hint |

Boundary:

- `(void)f();` is the one recognised explicit discard (same as GNU / clang);
- a call through a function pointer has no declaration to read, so it is silent;
- an annotated function returning `void` is silent (there is no value to lose);
- the attribute sticks by name: declared with it in a header, defined without it
  elsewhere, still warns;
- more than 256 annotated functions in one translation unit produces one warning
  saying the check is incomplete instead of quietly checking 256;
- the diagnostic carries **no armcc code**, so `--diag_suppress` cannot target it.

In the pipeline it is `ast.unusedresult` (a `lite` stage, no `-O` gate) and
`--print-pipeline` prints it. See [UNUSEDRESULT.en.md](UNUSEDRESULT.en.md); the
gate is `tests/run_unusedresult_tests.py` (`make test-unusedresult`, 19
assertions).

---

### 5.13 The three middle-end checks (`--warn-unreachable` / `--warn-unused-static` / `--warn-recursion`)

The three checks that need a **graph** share one substrate (`src/mir.c` builds
the basic-block graph and the call graph). They only read the IR and modify no
instruction, so the object file is byte-identical with them on or off. All are
**off** by default:

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--warn-unreachable` | off | unreachable code: each maximal run of unreachable blocks is reported once |
| `--warn-unused-static` | off | a `static` function with no caller and no taken address |
| `--warn-recursion` | off | one report per cyclic SCC of the call graph (self recursion included) |
| `warn_unreachable` / `warn_unused_static` / `warn_recursion` in `[features]` | `0` | the config-file spelling |
| `ARKCC_FEATURE_MIR` (compile time) | `1` on the host, `0` in `ARKCC_PROFILE_STM32_MIN` | where absent, all three options and keys are refused with `C3900U` |

Boundaries (deliberate trade-offs, not missing code):

- "phantom" blocks made only of pushes / `JMP` / `RETURN` / labels are never
  reported -- irgen writes them itself after every `if` arm and at the end of
  every function, so reporting them would fire in every function; a lone
  `return 2;` is the accepted miss (asserted in the gate as `registered miss`);
- `inline` / `__forceinline` statics are silent, matching GCC's
  `-Wunused-function` (the `_Generic` helpers in `<stdarg.h>` have that shape);
- a unit containing inline asm silences `unused-static` entirely: symbols inside
  asm text are invisible to the graph;
- function-pointer calls can only hide an edge, so they cause misses, never
  false positives;
- all three run **first** in the IR stage table, before `constfold`: a lint must
  describe the source, and what is unreachable after folding is the optimiser's
  product.

In the pipeline they are `ir.unreachable` / `ir.unused-static` / `ir.recursion`
(all `lite`, no `-O` gate). See [MIR_CFG.en.md](MIR_CFG.en.md); the gate is
`tests/run_mir_tests.py` (`make test-mir`).

---

### 5.x Flat images must link their own 64-bit/AEABI runtime

The backend inlines 64-bit add/sub as `ADDS`/`ADC` and `SUBS`/`SBC` (no runtime dependency); the remaining
64-bit operations (`*`, `/`, `%`, `<<`, `>>`, comparisons) emit the standard AEABI symbols
(`__aeabi_lmul`, `__aeabi_ldivmod`, `__aeabi_uldivmod`, `__aeabi_llsl`, `__aeabi_llsr`, `__aeabi_lasr`,
`__aeabi_lcmp`, `__aeabi_ulcmp`). **The compiler will not implicitly pack those implementations into the
image**, so a flat image must link them itself:

```sh
./arkcc -target arm -c stdlib/src/arm/aeabi.c          -o aeabi.obj
./arkcc -target arm -c stdlib/src/arm/aeabi_divmod.s   -o aeabi_div.obj
./arkcc -target arm -c stdlib/src/arm/aeabi_float.c    -o aeabi_float.obj   # soft float
./arkcc app.c -target arm -c --vector-table -o app.obj
./arkcc -link app.obj aeabi.obj aeabi_div.obj aeabi_float.obj \
        --reloc-data --reloc-text --vector-table -o app.bin
```

`stdlib/src/arm/aeabi_float.c` is the soft-float half: 30 entry points (`__aeabi_f*`/`__aeabi_d*`
add/sub/mul/div, `f2iz`/`f2uiz`/`f2lz`/`f2ulz`, `i2f`/`i2d`, `f2d`/`d2f`, compares and negation),
all integer arithmetic, one rounding site, and **no call to any other AEABI helper** (the gate checks
that statically). It is not part of the compiler: do not link it and nothing enters the image (zero
size cost); link it and it behaves per AEABI. Both gates must pass — the host differential
`tests/softfloat_ref.c` (the host's IEEE double is the oracle; `-msse2 -mfpmath=sse` is mandatory
because x87 double rounding would judge a correct implementation wrong) and the ARM execution gate
`tests/run_arm_softfloat_tests.py` (the case table built into a real image and run on an ARM core
model: 217 entry-point rows plus 17 plain-C expression steps).

`aeabi_divmod.s` must be assembly: `__aeabi_ldivmod`/`__aeabi_uldivmod` must return four registers
(quotient `r0:r1`, remainder `r2:r3`), and `__value_in_regs` is only parsed by this compiler, not honoured
in codegen. Division by zero returns 0; a shift count ≥ 64 returns 0 (arithmetic right shift fills with the
sign bit) — all explicit conventions, never random values.

Cost profile: `udivmod64` is a 64-iteration restoring division; measured, **one 64-bit division is about
12.8k instructions** (the whole `shift64` case is 9.26M instructions). That is a "correctness first"
choice, not a defect; where performance matters, avoid 64-bit division in inner loops.

---

### 5.14 Loop optimisations (`--licm` / `--unroll`)

Two loop-level transforms. Both default off, both need `-O1` or higher, and neither is part of the MCU
minimal profile:

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--licm` / `--no-licm` | off | hoist loop-invariant computation into a frame temporary; the store stays where it is |
| `--unroll` / `--no-unroll` | off | completely unroll a canonical constant-bound `for` (limit `ARK_UNROLL_MAX`, default 8) |
| `licm` / `unroll` in `[features]` | `0` | the config-file spelling |
| `ARKCC_FEATURE_LICM` / `ARKCC_FEATURE_UNROLL` (compile time) | `1` on the host, `0` under `ARKCC_PROFILE_STM32_MIN` and `ARKCC_FEATURE_MIR=0` | where absent the positive option is refused with `C3900U` |

Trade-offs:

- LICM moves **only the computation, never the store**, so a loop that runs zero times never writes a
  variable the unoptimised program never wrote;
- the whitelist is 32-bit word-shaped arithmetic only: `/` and `%` are out (they can trap), as are
  volatile / complex / 64-bit forms and every access through a pointer (no alias analysis);
- `--unroll` accepts only a single-level `for` with constant start/end, step 1 and a straight-line body;
  `break` / `continue` / `goto` and any non-canonical shape are left untouched;
- both run after `ir.dce` and before `ir.dce-cfg` (`ir.licm` / `ir.unroll`).

See [LOOPS.en.md](LOOPS.en.md); the gate is `tests/run_loop_tests.py` (`make test-loop`).

### 5.15 The modern diagnostic style (`--diag_style=modern`)

A third layout, and **presentation only**: no decision, count, error limit or exit code changes -- only
the bytes do.

```
$ arkcc -c err.c --diag_style=modern
err.c:4:9: error: identifier "y" is undefined [#20]
    4 | 	return y + x;
      | 	       ^
1 error generated.
```

| Shape | MODERN |
| --- | --- |
| frontend diagnostic | `f.c:4:9: error: <message> [#20]` |
| file and line only | `f.c:4: error: <message> [#67]` |
| no source | `no source: error: <message> [#5]` |
| command line | `no source: error: command-line: <message> [#992]` |
| driver / fatal | `arkcc: fatal error: <message> [C3900U]` (optionally followed by one `note:` line) |
| summary | `1 error generated.` / `1 warning and 2 errors generated.` (a zero count is never spelled out) |

Trade-offs:

- **the armcc code is kept**, but moved after the message as `[#20]`, because it is the lookup key;
  dropping it would lose the ability to search the manual;
- the echo block is a **right-aligned 5-column line number plus ` | `**, and the caret line repeats the
  same width; the column convention is exactly the arm style's (tab is 1 column, CJK is 2);
- armcc's `At end of source:` is not printed (the line number is already in the header);
- the `note:` line exists only in modern; today it is used in the two "unknown option" paths to point at
  `arkcc --help`;
- `--diag_style=clang` is an alias; `arm` / `gnu` / `ide` output is **byte-identical** to before;
- in a cropped build (`-DARKCC_FEATURE_DIAG=0`) `diag_note()` is a no-op, so linking is unaffected.

This is the **only style that does not promise byte compatibility with armcc**. See
[DIAGNOSTICS.en.md](DIAGNOSTICS.en.md) section 4.1; the gate is `tests/run_modern_diag_tests.py`
(`make test-modern`, 35 checks).

### 5.16 Whole-program compilation (`--ipo` / `-flto`)

One invocation takes several `.c` files, optimises across them inside **one IR program**, and generates
code once.

```bash
arkcc --ipo main.c util.c -target arm --cpu Cortex-M7 -O2 --vector-table -o app.bin
```

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--ipo` / `-flto` | off | whole-program compile; `-o` is required |
| `ARKCC_FEATURE_IPO` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | when absent, `--ipo` is refused as "not compiled into this build" |

Rules:

- each file goes through the **frontend on its own** (a `static` stays that file's), and its IR is
  **appended** to one program;
- file-scope symbols are renamed to `__ipo<unit>f_/g__<name>` and checked against the whole program
  (another `_` if taken, a diagnostic if that fails);
- external names follow the linker's rules: weak loses to strong, **two strong functions are an error**,
  two `int g;` merge into one object, two `int g = 1;` are an error, a definition beats an `extern`;
- the pipeline runs **once**, so cross-file inlining works at `-O2` (`ir.inline` is already
  whole-program scoped);
- after inlining, unreferenced `static` functions/objects are pruned; **any inline assembly in the
  program disables pruning entirely**.

Refused: `-c` (an object carries no IR), `-E` (per file by definition), `-g` (a merged program has one
`source_file`, so every line would be labelled with the first file's name), `-link` (takes objects), a
missing `-o`, and `.s` / `.o` inputs. A single file through `--ipo` is **byte-identical** to a plain
compile.

See [IPO_LTO.en.md](IPO_LTO.en.md); the gate is `tests/run_ipo_tests.py` (`make test-ipo`, 19 checks).

### 5.17 Cross-TU constant propagation (`--const-global`)

Folds a load of a `const` object into an immediate.  `--ipo` puts cross-file
definitions and readers in one program so the pass has information to work with;
but a `static const` in a **single file folds too**.

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--const-global` / `--no-const-global` | off | `-O1` and above; `--no-` turns it back off when an ini enables it by default |
| `ARKCC_FEATURE_CONST_GLOBAL` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | when absent the option is refused as "not compiled into this build" |

An object folds only when all of the following hold; otherwise the load stays:

- `const` with a scalar integer initialiser, and **not** `extern`;
- no `IR_STORE_GLOBAL` / `IR_PUSH_GLOBAL_ADDR` in the whole program names it, and it does not
  appear in another object's `init_sym` / `init_refs[]` (once the address escapes, who writes
  through the pointer cannot be proven);
- not `volatile`, not an array / `struct` / `union` / function, `type_size == 4`
  (`long long` / `double` take two words and `IR_PUSH_INT` pushes one);
- no `__at`, no `section`, not `__thread`, not `__global_reg`.

`--print-pipeline` prints `run   ir.const-global` (`skip ... off (--const-global)` when off).
With the flag off, **size and emitted code are byte-identical**.

See [IPO_LTO.en.md](IPO_LTO.en.md) §8; the gate is `tests/run_constglobal_tests.py`
(`make test-constglobal`, 15 checks).

### 5.18 An IR payload in the object, and link-time recompilation (`--obj-ir` / `-link --lto`)

`-c --obj-ir` serialises the whole pre-pipeline program and appends it to the
`ARKOBJ2` object; `-link --lto` reads it back, merges, runs the pipeline once and emits
again.  The result is **byte-identical** to `--ipo` (same pipeline, same IR, same pool
layout).

```bash
arkcc -c --obj-ir -O2 -target arm main.c -o main.o
arkcc -c --obj-ir -O2 -target arm util.c -o util.o
arkcc --lto -link main.o util.o -O2 -target arm --vector-table -o app.bin
```

| Switch | Default | Meaning |
| --- | :---: | --- |
| `--obj-ir` / `--no-obj-ir` | off | only under `-c`; an assembly input or a text backend (`-target c`) is refused |
| `--lto` | off | only under `-link`; **must be written before `-link`**, otherwise it truncates the object collection |
| `ARKCC_FEATURE_OBJ_IR` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | when absent both options are refused as "not compiled into this build" |

Rules:

- the payload is **unoptimised** IR: the hook sits before `pipeline_run_ir()`, so
  `--lto` and `--ipo` feed the same pipeline the same input -- that is where
  "byte-identical" comes from;
- the payload is **appended after the relocation table**: an old reader stops at the
  table, so a payload-carrying object still links under plain `-link` and gives the
  **same image** as a payload-free one;
- the merge appends the four pools in command-line order and remaps the indices
  (`IR_PUSH_STR.val` / `IR_PUSH_FLOAT.val` / `IR_CALL.aux2`); pools are not
  deduplicated -- that is exactly `--ipo`'s layout, so the machine code reproduces;
- a same-named `static` is still `__ipo<unit>f_/g__<name>` after the round trip, so
  two units never merge into one;
- a missing / corrupt / mis-versioned payload is always a **named error with no output
  file** (dropping a unit is a wrong answer, far more dangerous than a failed link).

Refused: `--lto` with `-c` / `-E` / `-g` / no `-o` / no inputs; `--obj-ir` with an
assembly input or a text backend.  Version compatibility is strict equality, with no
forward compatibility.

See [OBJ_IR.en.md](OBJ_IR.en.md); the gate is `tests/run_objir_tests.py`
(`make test-objir`, 26 checks).

### 5.19 Partial link (`-r`): merging objects

`-r` is a modifier for `-link`: it reads N `ARKOBJ2` objects and merges machine code,
symbol table and relocation table into a **new `ARKOBJ2` object** (not an image).  It
must be a substitutable middle step -- linking an `-r` product gives the **same bytes**
as linking those N objects directly.

```bash
arkcc -c -O2 -target arm a.c -o a.o
arkcc -c -O2 -target arm b.c -o b.o
arkcc -r -link a.o b.o -o ab.o
arkcc -link ab.o --vector-table -o app.bin
```

| Switch | Default | Meaning |
| --- | :---: | --- |
| `-r` | off | must accompany `-link` (before or after it); `-o` is required |
| `ARKCC_FEATURE_PARTIAL_LINK` (compile time) | host `1`, `ARKCC_PROFILE_STM32_MIN` `0` | when absent `-r` is refused with `C3900U` |

Rules:

- **machine code wins**: the merge takes machine code, not the IR payload, so an object
  carrying `--obj-ir` is **refused by name** (and pointed at `-link --lto`) -- silently
  dropping the payload would make "LTO still works later" a lie;
- code is concatenated in command-line order and symbols get `offset += base`; a
  `riscv32` object is padded to 16 bytes once an ISA tag has been seen (same as `-link`);
- a global object (`OBJ_SYM_TYPE_DATA`) keeps its **absolute address** and data is never
  moved; `X86_RELOC_SELF_BASE` is resolved in place and dropped, byte-for-byte what
  `-link` does;
- the `__arkcc_ram_start/end` descriptor is kept as-is, hence **one `-r` merges at most
  one RAM-owning object**;
- mixing riscv32 with non-riscv32, a non-object file, a truncated table, stray bytes
  after the tables, the same strong symbol at different addresses, disagreeing
  `--reloc-text` bases -- all are **named errors with no output file written**;
- no symbol pruning, no vector table, no ISA conversion; a referenced-but-undefined name
  may be left for the final `-link`.

Refused: `-r` without `-link` / with `--lto` / with `-c`, `-S`, `-E`, `-MMD` / without
`-o` / with no objects after `-link`.

See [PARTIAL_LINK.en.md](PARTIAL_LINK.en.md); the gate is
`tests/run_partiallink_tests.py` (`make test-partiallink`, 27 checks).

### 5.20 An unreferenced `static` function is no longer emitted

A `static` function can only be called from its own translation unit (C11 6.2.2p3). If this unit
never mentions it, it cannot run -- its body is just bytes sitting in the object file. ARK used
to emit code for **every** function body, so the most common shape, "the header is included but
the helper is never called", dragged dead code along; and once that dead code referenced an
external object it only declares (the classic case: CMSIS's `ITM_SendChar()` reading the
debugger-provided `ITM_RxBuffer`), the object writer refused:

```
Error: reference to the global 'ITM_RxBuffer', which this translation unit only declares; ...
```

`ir_drop_unused_static()` now removes unreachable `static` functions at the IR level
(`static inline`, `__STATIC_INLINE` and plain `static` alike). It hangs off
`ark_emit_program()`, the single choke point, so the single-file path, `--ipo`,
`-link --lto` and `-S` all take the same route, and `-O0` is covered too.

- **Liveness**: reachability from every kept function (`IR_CALL` and an `IR_PUSH_FUNC` that
  takes a function's address are both edges), plus any symbol named by a global initializer
  (`init_sym` / `init_refs`), any `alias` target, and any candidate **named in raw assembly
  text** (`IR_ASM` statements and whole-function `__asm` bodies are substring-searched; when
  the text cannot be read the link reports an undefined symbol -- a loud failure, never a
  wrong image);
- **Never dropped**: `__attribute__((used))`, `unused`, `weak`, `constructor`, `destructor`,
  `interrupt`, `naked`, `alias` targets, `main`, and the entry-point names
  (`Reset_Handler`, `HardFault_Handler`, `SysTick_Handler`, ... which a linker script or the
  vector table may reference by name);
- on by default, no switch (this is a correctness fix, not an optimisation); `-v` prints
  how many functions were dropped;
- two escape hatches: `__attribute__((used))` keeps a `static` with no C reference, and
  `--warn-unused-static` runs earlier in the pipeline, so the author still hears about an
  unused static function even though its body no longer reaches the image.

95-TU HAL corpus (`-O2`, Cortex-M4): 18,151 -> **16,414 instructions (-1,737 / -9.57%)**, all
95 TUs smaller, none bigger; with `-fopt-vreg`: 18,151 -> **15,613 (-2,538 / -13.98%)**. A TU
that includes a pile of headers and uses none of the helpers drops to zero. Details in
[DEADSTATIC.en.md](DEADSTATIC.en.md).

The gate is `tests/run_deadinline_tests.py` (`make test-deadinline`, 24 checks): both dropped
shapes, every shape that must be kept (including the anti-false-green cases for an entry-point
name and for `used`), `-S` agreeing with `-c`, and "named by asm is kept / not named is still
dropped".

## 6 Testing on Windows

### 6.1 Recommended flow: the C backend

The `c` backend translates IR into standard C source. This is the test channel **furthest from the
hardware and fastest to give feedback**, and it is strongly recommended for day-to-day development:

```powershell
.\arkcc.exe examples\struct_test.c -target c -S -o out.gen.c
gcc out.gen.c -o out.exe
.\out.exe
echo $LASTEXITCODE
```

`examples\run_tests.ps1` automates the steps above:

```powershell
powershell -ExecutionPolicy Bypass -File examples\run_tests.ps1
```

**Gate scripts in the repository** (all are directly re-runnable and exit non-zero on failure; the numbers
are measured values from 2026-11-02):

| Gate | What it covers | Criterion | Measured |
| --- | --- | --- | --- |
| `run_full_test.ps1` | 73 samples: ARM emit + C-backend execution | the exit code of each sample must not be negative (a crash), plus an IR-generation gate self-check; a sample that by design cannot be emitted as one object must be recorded as `EXPECTED-FAIL` with the reason written out | `PASS=73 FAIL=0 CRASH=0` (the ARM side of `c99_armcc5_compat_test.c` is `EXPECTED-FAIL`: `errno`'s storage is defined in `stdlib/src/errno.c`, and a single-object image has no channel that carries another compilation unit's data address), `SELFCHECK irgen-gate: OK` |
| `examples\run_tests.ps1` | 75 samples: ARM emit + C-backend execution | the exit code must equal the sample's header `Expected exit code: N`; skips and passes are counted separately | `asserted pass 71 / failed 0 / skipped 4` |
| `run_asm_test.ps1` | the `.s/.asm` input path | artefact size + ARKOBJ2 header + byte-for-byte identity with the armasm golden bytes (28 instructions, including `BKPT`, three-operand `MUL` and six **low-register** extend forms) + an unknown mnemonic and a three-register `MUL` must both fail | `pass=18 fail=0` |
| `run_tests_x86.ps1` | the `x86` / `x86_64` backends | emit succeeds, GAS accepts the syntax, the real aliases of `x86` (`i386`/`i686`/`*-msvc`) are byte-equivalent, `x86_64` **must not** be an alias of `x86` and its output must contain 64-bit registers, plus three negative controls | `pass=85 fail=0 skip=2` (the two SKIPs when `gcc` is not on PATH) |
| `tests/run_x86_64_image_tests.py` | `x86_64` execution level | the `main` return value of 39 single-file programs equals a constant computed outside the program (including the three **static absolute addressing** anchors — initialised global arrays / string pointers / static function pointer table — three anchors only exposed during self-hosting: `sizeof` of a member array, an `sret` copy, and pointer-array initialisation, and the two `[symbol+disp]` anchors, single-TU and cross-TU); three two-object `-c` + `-link` cross-TU cases; an unresolved symbol must be refused with no image left behind; an expected value of +1 must be judged DIFF | `44 passed, 0 failed, 0 skipped` (`make test-x86-64`), see 6.3.1 for details |
| `tests/run_x86_64_selfhost.py` | `x86_64` **self-hosting** | the compiler compiles its own 34 TUs into objects, links them into a flat image, runs it under unicorn, has it compile one more payload, and the artefact must be **byte-identical** to the host object (length + fnv-1a); the assembly text of the same payload is compared separately, to attribute any difference to code generation versus the assembler | `PASS self-host: byte-identical object` (2130 B / `fnv=28c333dc`), `make test-x86-64-selfhost`, see [X86_64_BACKEND.md](X86_64_BACKEND.md) §7.1 |
| `run_link_test.ps1` | `-c` + `-link` with several objects | ARKOBJ2 header, RAM descriptor, **the output is not a raw concatenation of objects**, image length == the sum of the two objects' code lengths, overlap must be reported with no artefact left behind | `pass=17 fail=0` |
| `run_arm_exec_test.ps1` | ARM **execution level** (compile → link → really run under QEMU) | the vector table SP/reset vector are legal (the reset vector must carry the Thumb bit), two different payloads return 8 and 3 respectively, and the negative control must be rejected; `exit 2` when QEMU is missing | `pass=13 fail=0` |

### 6.2 Verifying the ARM backend without hardware

**What is available on this machine** (the development box has no `arm-none-eabi-*`, WSL is disabled too,
and QEMU must be installed separately — see layer 4), so the ARM side relies on the following four layers,
all of which are re-runnable gates inside the repository:

1. **Assembly-level smoke test**: `examples/run_tests.ps1` runs `-target arm -S` on every sample, and any
   sample the backend cannot emit assembly for counts as a failure.
2. **Byte-exact evidence for the assembly encoding**: `run_asm_test.ps1` embeds a **golden byte string**
   obtained from armcc5 `armasm` for 28 instructions (TST/CLZ/SXTB/SXTH/UXTB/UXTH/SVC/MOVS/SADD16/BKPT/MUL,
   including high-register forms and six low-register extend forms whose `Rm` is not `r6`) and requires
   arkCC's binary output to match it byte for byte. How the evidence was obtained (reproducible):

```powershell
# Keil is installed in D:\Keil_v5 (not C:\Keil_v5); do not write the THUMB attribute on the AREA line,
# thumb is decided by the command line --thumb, otherwise you get A1221E.
& "D:\Keil_v5\ARM\ARMCC\bin\armasm.exe" --thumb --cpu Cortex-M4 ref.s -o ref.o
& "D:\Keil_v5\ARM\ARMCC\bin\fromelf.exe" -c ref.o    # --bin produces no file for ET_REL
```

   The hex column of the `fromelf -c` disassembly listing is the golden byte (little-endian halfword order).
   The check **does not depend** on whether Keil is installed on the machine, because the golden bytes are
   baked into the script.

   **Why the low-register extend forms have to be listed separately**: the 16-bit T1 base of `UXTH` is
   `0xB280`. It once said `0xB2B0`, and `0xB2B0 = 0xB280 | (6 << 3)`, which pins `Rm` to `r6`. The old
   golden sample only had `UXTH r5, r6` -- `Rm` really was `r6`, so both bases produce the same byte and
   the gate stayed green while `UXTH r0, r0` was silently assembled as `UXTH r0, r6` (measured effect:
   `(uint16_t)0x2000` became `sp & 0xFFFF`, so `GPIOC->BSRR` was written with `0x0FC00000`). The sample
   now contains `UXTH r0,r0`(0xB280), `UXTH r1,r2`(0xB291), `UXTH r7,r7`(0xB2BF), `SXTH r0,r0`(0xB200),
   `SXTB r3,r4`(0xB263) and `UXTB r0,r1`(0xB2C8); all seven extend bytes were measured against
   `armasm 5.06` (and a future regression to `0xB2B0` fails the gate, because `Rm` is no longer `r6`).
3. **Assembly-input gate**: `run_asm_test.ps1` also verifies the artefact size for `.s` inputs, the
   ARKOBJ2 header, and that "an unknown mnemonic must fail loudly" (a negative control).
4. **Execution-level verification**: `run_arm_exec_test.ps1` compiles three objects (C start-up code / an
   assembly semihosting trap / a C workload) with `-c`, links them with `-link --scatter` into a bare
   image, and hands it to `qemu-system-arm` to **actually run**; the workload's result comes back as the
   semihosting exit code. The criteria are a legal vector table (SP=0x20040000, reset vector carrying the
   Thumb bit) plus two **different** payloads returning 8 and 3 respectively (a constant or ignoring the
   exit code cannot pass), plus a negative control (comparing against 9 must be judged a failure). When
   QEMU is missing the script does `exit 2` and prints `SKIP cannot verify`; it never turns green silently.

```powershell
$env:ARKCC_QEMU = 'D:\qemu\mingw64\bin\qemu-system-arm.exe'   # or use the -Qemu argument
powershell -ExecutionPolicy Bypass -File run_arm_exec_test.ps1
```

**Four hard facts about the QEMU side** (measured this round or confirmed from source):

- MSYS2's `qemu` package has **only** `qemu-system-*`, no user-mode `qemu-arm.exe`. Bare-metal execution
  needs system mode anyway, and `-machine mps2-an385` (Cortex-M3, code base 0) is enough:
  `-kernel <raw.bin>` places the bare binary at 0, together with
  `-nographic -semihosting-config enable=on,target=native`.
- **The Cortex-M semihosting trap is `BKPT 0xAB`, not `SVC 0xAB`**: QEMU routes SVC to semihosting only
  when `!ARM_FEATURE_M`, while M-profile goes through `trans_BKPT` with `imm==0xab`
  (`target/arm/tcg/translate.c`). The fixture `tests/arm_exec/sh_call.s` therefore uses `BKPT 0xAB`.
- **Addresses in the vector table must have the Thumb bit set**: exception entry loads EPSR.T from vector
  bit0, and an even address enters INVSTATE UsageFault and locks up immediately. A real STM32 vector table
  also holds odd addresses, so this is fixed in the compiler (`arm_link()` and `ld_build_vector_table()`),
  not in the fixture.
- The exit code uses `SYS_EXIT_EXTENDED(0x20)` + `{reason=0x20026, code}`; `SYS_EXIT(0x18)` degenerates to
  0 on some versions and cannot be used.

**Three compiler defects caught at this layer** (all fixed, with regressions in the corresponding gates):
① the vector table did not set the Thumb bit — no real board would ever boot; ② the assembler silently
encoded `SVC`/`BKPT` as 0 when the immediate had no `#` (`SVC 0xAB`); ③ the assembler parsed only two
operands for `MUL`, so `MUL r2, r2, r1` was encoded as `MUL r2, r2, r2`, making **every integer modulo
compute q\*q** (`308 % 61` returned 27 instead of 3).

**Remaining gap**: there is no STM32 hardware here, so the layer "burn the on-board artefact back into
Flash and jump to it" is unverified; the x86 side still does not run programs (MinGW `gcc -m32` can only
assemble, not link), see 6.3.

### 6.3 Testing the x86 / RISC-V backends

The `x86` backend emits **i386 (32-bit) cdecl** GAS assembly, not x86-64:

```powershell
.\arkcc.exe foo.c -target x86 -S -o foo.s
gcc -m32 -c foo.s -o foo.o    # only checks that GAS accepts it (MinGW here has no 32-bit CRT, so no link/run)
```

`-target x86_64` used to be an alias of the same backend; it is now an **independent SysV AMD64 backend**:
8-byte pointers, `rdi rsi rdx rcx r8 r9` + `xmm0-7` + 8-byte stack slots from right to left, a 0x400000
flat image (data accessed RIP-relative) and its own 64-bit encoder. The two byte outputs are no longer
identical, and there is no such thing as "equivalent" any more.

```powershell
.\arkcc.exe foo.c -target x86_64 -o foo.bin        # flat image, runs directly on a 64-bit core
.\arkcc.exe foo.c -target x86_64 -S -o foo.s       # look at the SysV assembly
```

**Execution-level verification**: `tests/run_x86_64_image_tests.py` (`make test-x86-64`) compiles 39
programs into 0x400000 images, runs `main` on unicorn's 64-bit core and asserts, one by one, a constant
**computed outside the program**; there are also two self-checks — an undefined external symbol must be
refused with no image left behind (otherwise `call foo` degenerates into `call +0`, the image calls itself,
and arkcc still exits 0), and "expected value + 1" must be judged DIFF.

**Self-hosting verification**: `tests/run_x86_64_selfhost.py` (`make test-x86-64-selfhost`) uses the x86-64
backend to compile the compiler's own 24 source files into objects, links them with the probes and a libc
stub into a flat image, **runs that self-hosted compiler** on unicorn's 64-bit core, and has it compile one
payload; the produced object must be **byte-identical** to the host arkcc object (currently 2130 bytes,
`fnv=28c333dc`). What it proves is "the backend covers the entire language subset / IR / assembler syntax
that the compiler itself uses", **not** "a compiler binary that runs directly on a real operating system
was produced" — the flat image has no ELF/PE header and no system-call layer, and both `main` and libc are
supplied by the probes. See [X86_64_BACKEND.md](X86_64_BACKEND.md) §7.1 for details.

**The i386 side has no native link loop, but it does have an execution-level loop**: MinGW's `gcc -m32`
can only assemble, not link (no 32-bit crt, and no `_main`/`_printf` prefixing), so the i386 emit / GAS
syntax / negative controls are still covered by `run_tests_x86.ps1`. At the execution level the x86-64 gate
compiles every program a second time as 32-bit and runs it again, **judged against the same expected
values** — a wrong answer fails the case, while a build or run that cannot happen is recorded as SKIP. It had
four historical defects (float `movq needs an xmm operand`, 64-bit arithmetic `UC_ERR_EXCEPTION`, structs
larger than 8 bytes passed by value giving wrong results, and **a local array subscript reading the wrong
element** — the 32-bit frame mapping was `[ebp-(48+off)]`, where increasing frame offset means decreasing
address while subscripts increase with address); all four were closed in v0.8.2. See
[X86_64_BACKEND.md](X86_64_BACKEND.md) §5.

**`[symbol+disp]` is fixed too (0.8.7)**: `mov eax, [g+4]` — "global symbol + constant offset" — used to be
refused outright (`arkcc: Error: [symbol+disp] is not supported`), and any program holding an 8-byte global
object (`double` / `long long` / a pointer) reads its second half exactly that way, so **no i386 program with
a `double` global could be compiled at all** and that case was stuck on SKIP. The fix is to give the
relocation its **own addend**: 32-bit absolute becomes `X86_RELOC_ABS32_ADDEND`(8) and 64-bit RIP-relative
becomes `X86_RELOC_PC32_ADDEND`(9); the site stores the constant offset and the linker resolves it to
`target + site` (32-bit folds the addend in before adding the image base). The anchors are `x86_sym_plus_disp`
(single TU: reads the `double` field of `struct{int,double}` and an element of `double[2]`) and
`sym_plus_disp_cross_obj` (cross TU: reads `[gd+4]` of `extern double gd` and `[gs+8]` of `extern struct S gs`);
both architectures run them at the execution level. See [X86_64_BACKEND.md](X86_64_BACKEND.md) §5.6.

#### 6.3.1 Image load base, self-base relocation and addend relocations

A flat image (`-target x86_64 -o a.bin`) has no loader, so **the base address is baked in at compile
time**:

| Target | Image load base | Global references in code |
| --- | --- | --- |
| `x86` (i386 cdecl) | `0` | 32-bit absolute addresses (matching the reference arm, which mem_maps the image at 0) |
| `x86_64` (SysV AMD64) | `0x400000` | code/data accesses are RIP-relative (position independent), but **static absolute pointers** (`const char *msg = "hi";`, a static function pointer table, initialisers of the form `&g`) store `0x400000 + offset` |

i386 keeps base 0 so that the behaviour of the 32-bit reference arm stays unchanged in one place; the
`0x400000` of x86_64 is the same constant as `IMAGE_BASE` in `tests/run_x86_64_image_tests.py`. The ARM
side likewise bakes the flash base (`0x08000000`) into the image, with identical semantics — an absolute
address in a static initialiser **cannot** be made position independent, and writing the base down and
documenting it is more honest than leaving behind an illusion of "looks relocatable".

**Object mode (`-c` + `-link`)**: at link time an object body is concatenated after some base, so the
absolute references inside an object cannot be "image base + intra-object offset" but must be "**the
object's own base** + intra-object offset". In the implementation such sites are written with an
object-relative offset at `-c` time and marked with relocation type `X86_RELOC_SELF_BASE` (7); the linker
**when reading the object in** (when the base is known and the body is already in the output buffer) adds
the base in place directly and does not put it in the relocation table — so it is never judged an
"unresolved symbol", and local quantities do not need a global symbol name (naming them would pollute the
namespace and could collide into a duplicate strong symbol). An out-of-range site is `ARK_ERR_LINK` with an
explicit diagnostic and no image.

The three pitfalls hit on this path remain in the gate as anti-false-green anchors: `data_array_init`
(`int g[4]={1,2,3,4}`: `.quad` once wrote the high halfword as 0 ⇒ `{1,0,3,0}`), `rodata_ptr`
(`const char *msg="hello"`: a cross-object reference once left 0), `fptr_table` (a static function pointer
table: all entries once pointed at the image start), and `globals_two_objs` (cross-TU global data + a
string). The common root cause of the first three is that the x86 built-in assembler's **operand
pre-parser swallowed the whole line**, so directives (`.long/.quad/.byte/.word/.zero/.skip/.space/.asciz`)
were parsed starting from the end of the line ⇒ not a single byte was emitted, the label was in the right
place but had 0 bytes behind it; the `-S` text path goes through GAS and shows none of this, so it only
surfaces when an execution-level gate runs on the byte-level artefact of `-o`/`-c`.

**`[symbol+disp]` resolves with the addend carried by the site (types 8 / 9)**: the `disp` in
`mov eax, [g+4]` *is* the addend, but at `-c` time the symbol address is unknown, so this cannot be handled
the way `SELF_BASE`(7) is (adding the base when the object is read in). Instead the relocation carries the
addend: 32-bit absolute uses `X86_RELOC_ABS32_ADDEND`(8), resolved at link time as `target + site` (addend
first, image base second); 64-bit RIP-relative uses `X86_RELOC_PC32_ADDEND`(9), resolved as
`target - (pc + 4) + site`. The assembler writes the constant offset into the site through `xa_add_ref_a()`
(the addend-carrying variant of `xa_add_ref()`), and the no-base/no-index `[symbol]` branch of
`xa_modrm_mem()` no longer rejects `disp != 0`. If a label is still unresolved after assembly and the addend
is non-zero, `resolve_refs_x()` re-types 5→9 and 4→8. The `-S` text path is unaffected because it hands
this to GAS.

```powershell
.\arkcc.exe foo.c -target riscv32 -S -o foo.s
riscv32-unknown-elf-gcc foo.s -o foo.elf    # install the matching toolchain yourself; not installed here
```

### 6.4 CI (continuous integration)

The repository has two pipeline configurations that do exactly the same thing: **build arkcc with the host
gcc → `pip install unicorn` → `make test`**.

| File | Platform |
| --- | --- |
| `.workflow/main-pipeline.yml` | Gitee Go (the `build@gcc` plugin, Ubuntu image) — the main line lives on Gitee, so this is the one that really runs |
| `.github/workflows/ci.yml` | GitHub Actions (`ubuntu-latest`), active only once mirrored to GitHub |

CI covers everything in `make test`: emit smoke tests for the four backends + four execution-level gates
(stdlib on unicorn ARM; build and run against the installation tree after `make install`; `--reloc-text`;
the x86-64 flat image). It does **not** cover: the PowerShell gates (Windows only), the cross-checks
requiring `arm-none-eabi-as` / `riscv32-unknown-elf-gcc` / `libgcc.a`, the byte-level diagnostic comparison
against a real armcc, `make stm32`, or on-board self-hosting. Any gate missing its toolchain prints
`SKIP: <measured reason>` itself; there is no `|| true` in the pipeline configuration, so a missing
dependency never becomes a green light. See [CI.md](CI.md) for details.

To that end nine `-o nul` occurrences in the Makefile became `-o $(NULLDEV)` (`nul` on Windows, `/dev/null`
elsewhere), and `test-x86` / `test-riscv` were hooked into `test` as well.

---

## 7 STM32H743 + Keil MDK project

The project lives in [mdk/STM32H743_ArkCC/](../mdk/STM32H743_ArkCC).

### 7.1 Project overview

| Item | Value |
| --- | --- |
| Chip | STM32H743VIT6 (Cortex-M7, 2 MB Flash, 1 MB SRAM, 480 MHz) |
| Compiler | **ARM Compiler 5 (armcc 5.06 update 7, build 960)**; armclang also works |
| Scatter | [Linker/STM32H743VITx_FLASH.sct](../mdk/STM32H743_ArkCC/Linker/STM32H743VITx_FLASH.sct) |
| Start-up file | [Startup/startup_stm32h743xx.s](../mdk/STM32H743_ArkCC/Startup/startup_stm32h743xx.s) |
| User program | [User/main.c](../mdk/STM32H743_ArkCC/User/main.c) |
| STM32 self-hosting entry | [port/stm32/main_stm32.c](../port/stm32/main_stm32.c) |
| Flash region | `0x08000000 0x00200000` |
| DTCM region | `0x20000000 0x00020000` (128 KB) |
| AXI SRAM | `0x24000000 0x00080000` (512 KB), holding `.ark_heap` + `.ark_code` + `.ark_buf` |
| armcc5 build script | [build_stm32_armcc.ps1](../build_stm32_armcc.ps1) |
| ARM backend only | to save Flash |

#### 7.1.1 Key armcc5 command-line options

`build_stm32_armcc.ps1` uses the following armcc5 options:

| Option | Meaning |
| --- | --- |
| `--cpu=Cortex-M7` | target CPU selection |
| `--thumb` | Thumb-2 mode |
| `-O0` | optimisations off (easier debugging) |
| `-g` | generate debug information |
| `--c99` | C99 mode (armcc5 defaults to C90; the arkCC sources need C99 mixed declarations) |
| `--apcs=interwork` | ARM/Thumb interworking ABI |
| `-DARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN` | enable the minimal STM32 profile |

Key armlink option: `--scatter=<sct>`, with semihosting dependencies removed by the
`__user_initial_stackheap` redirection in `system_stm32h7xx.c`.

Project file list (organised as Keil "Source Groups"):

- **Application/User**: `main.c` `stm32h7xx_it.c` `stm32h7xx_hal_msp.c` `system_stm32h7xx.c` `bsp_w25q.c`
- **Application/Startup**: `startup_stm32h743xx.s`
- **ArkCC/Core**: `..\..\src\compiler.c` `lexer.c` `parser.c` `sema.c` `ir.c` `irgen.c` `ast.c` `type.c` `symtab.c` `memory.c` `preproc.c` `codegen_common.c` `cpu.c` `scatter.c` `config.c` `opt.c` `diag.c` `diag_msg_table.c`
- **ArkCC/Backend**: `..\..\src\backend\registry.c` `..\..\src\backend\arm\backend_arm.c`
- **ArkCC/Port**: `..\..\port\stm32\platform_stm32.c` `..\..\port\stm32\flash_fs_stm32.c`
- **Drivers/HAL**: placeholder headers live in `Drivers/CMSIS/Device/ST/STM32H7xx/Include/`

> Note: on the armcc5 path `port/stm32/main_stm32.c` does not take part in the build; MDK's
> `User/main.c` provides its own `main()`, which calls `ark_compile()` and then writes the generated
> machine code to the UART through `arkcc_on_output()`.

### 7.2 Five-step start-up

#### Route A: build from the armcc5 command line (recommended)

No Keil IDE needed; one PowerShell script does the whole build:

1. **Install Keil MDK 5.x (with armcc 5.06 update 7)**
   Make sure `D:\Keil_v5\ARM\ARMCC\bin\armcc.exe`, `armlink.exe`, `fromelf.exe` and `armasm.exe` exist and
   are on PATH (the script also probes that path automatically).
2. **Run the build script**
   ```powershell
   cd "<ark-cc-repo-path>"
   powershell -ExecutionPolicy Bypass -File build_stm32_armcc.ps1
   ```
   The script compiles 16 core `.c` files + 2 ARM backend + 2 STM32 port + 5 MDK user `.c` files + 1
   start-up `.s`, and links into:
   - `bootstrap_x86\armcc_objs\arkcc_stm32.elf`
   - `bootstrap_x86\armcc_objs\arkcc_stm32.hex`
   - `bootstrap_x86\armcc_objs\arkcc_stm32.bin`
3. **Flash the firmware**: use ST-Link Utility / Keil FlashTool / openocd to burn `arkcc_stm32.hex` to
   0x08000000.
4. **Prepare the source files on W25Q** (see [7.3 Burning files to W25Q](#73-burning-files-to-w25q)).
5. **Watch the output on the serial port**: connect PA9/PA10 at 115200 baud and you should see:
   ```
   === Ark C Compiler on STM32H743 ===
   Compiling /app/main.c from W25Q...
   Exit code: <int>
   ```

#### Route B: build in the Keil MDK IDE

1. **Drop in the official CMSIS / HAL**
   Overwrite the project's placeholder files with `Drivers/CMSIS/**` and `Drivers/STM32H7xx_HAL_Driver/**`
   from STM32CubeH7; then add the `stm32h7xx_hal_*.c` files you need to the `Drivers/HAL` group in Keil.
2. **Complete the initialisation code**
   Generate it with STM32CubeMX, or write the following functions by hand (under `User/`):
   - `SystemClock_Config` (480 MHz PLL)
   - `MX_GPIO_Init`
   - `MX_USART1_UART_Init` (115200 8N1, PA9/PA10)
   - `MX_SPI1_Init` (SCK PA5, MISO PA6, MOSI PA7, CS PA4)
   - add the MSP hooks in `stm32h7xx_hal_msp.c`.
3. **Prepare the source files on W25Q**
   See [7.3 Burning files to W25Q](#73-burning-files-to-w25q).
4. **Build and flash**
   Open `mdk/STM32H743_ArkCC/ArkCC.uvprojx` in Keil, Build -> Download.
5. **Watch the output on the serial port**
   Connect PA9/PA10 at 115200 baud and you should see:
   ```
   === Ark C Compiler on STM32H743 ===
   Compiling /app/main.c from W25Q...
   Exit code: <int>
   ```

### 7.3 Burning files to W25Q

W25Q128 needs a very small file index table + file data:

```text
0x000000   FileEntry[32]   each entry 32 B = char name[24] + uint32 offset + uint32 size
0x010000   /app/main.c     user source code
0x050000   /app/lib.h      ...
```

The `FileEntry` structure is in
[port/stm32/flash_fs_stm32.c](../port/stm32/flash_fs_stm32.c).

A minimal host-side script (Python, extend it as you like):

```python
import struct
def make_image(files):
    table = bytearray(32 * 32)
    body = bytearray()
    base = 0x010000
    for i, (name, data) in enumerate(files):
        n = name.encode()[:24].ljust(24, b'\0')
        struct.pack_into('<24sII', table, i*32, n, base, len(data))
        body += data
        base += (len(data) + 4095) & ~4095
    return bytes(table) + bytes(0x10000 - len(table)) + bytes(body)
```

Then write the image into W25Q through ST-Link / the serial port (remember 4 KB sector erases).

### 7.4 Memory and buffers

arkCC uses three memory regions on the STM32:

| Section | Region | Size | Purpose |
| --- | --- | --- | --- |
| `.text` (with `.rodata`) | Flash @ 0x08000000 | ~148 KB | code (about 7.3% of Flash) |
| `.data` + `.bss` (DTCM) | DTCM @ 0x20000000 | ~19 KB | globals, stack (about 15% of DTCM) |
| `.ark_buf` + `.ark_code` + `.ark_heap` | AXI SRAM @ 0x24000000 | ~440 KB | large static buffers, code buffer, memory pool |

**Detailed AXI SRAM layout** (512 KB total, ~440 KB used, 72 KB left):

| Section | Size | Contents |
| --- | --- | --- |
| `.ark_buf` (compiler.o) | 160 KB | `g_src`(32K) + `g_asm`(64K) + `g_code`(32K) + `dep/ld/sct`(24K) + other(8K) |
| `.ark_buf` (memory.o) | 64 KB | the `g_pool` memory pool (originally 128K, halved to fit 512KB) |
| `.ark_buf` (preproc.o) | 64 KB | `g_inc_bufs`(4×8K=32K) + `out_buf`(32K) (reduced from 8×16K=128K) |
| `.ark_buf` (backend_arm.o) | 24 KB | `g_arm_syms`(12K) + `g_arm_relocs`(12K) |
| `.ark_code` | 32 KB | buffer for generated Thumb-2 machine code |
| `.ark_heap` | 32 KB | armcc5 C library heap (redirected via `__user_initial_stackheap`) |

**Key design: eliminating semihosting**
- Every semihosting dependency in the arkCC sources (`fopen/fread/fclose/vsnprintf/snprintf/getenv`, ...)
  has been removed or redirected:
  - `scatter.c` uses the `fs_read_file()` abstraction instead of `fopen/fread`
  - `irgen.c` has a custom `sb_putf` instead of `snprintf("%.17g")`
  - `scatter.c` has a custom `put_fmt` instead of `vsnprintf`
  - `backend_arm.c` uses the global flag `g_arm_dump_syms` instead of `getenv("ARKCC_DUMP_SYMS")`
- `system_stm32h7xx.c` provides the `__user_initial_stackheap` redirection that points the C library heap
  at `ark_heap_buffer`

**Buffer sizes adapt automatically**: [include/arkcc_config.h](../include/arkcc_config.h)
distinguishes `ARKCC_PROFILE_STM32_MIN` and `ARKCC_PROFILE_HOST_FULL` through the `ARKCC_PROFILE` macro, and
every large buffer size is chosen per profile. Adding `-DARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN` on the
command line enables the STM32 configuration.

Before jumping to the generated code you must call `SCB_CleanDCache_by_Addr` + `SCB_InvalidateICache` (a
call template is in [User/main.c](../mdk/STM32H743_ArkCC/User/main.c)).

### 7.5 Debugger and serial port

- Debugger: ST-Link (Keil option `Debug -> ST-Link Debugger`)
- Serial port: USART1, 115200, 8N1, PA9-TX / PA10-RX
- Recommended tools: MobaXterm, Tabby, or any serial terminal

---

### 7.6 The ark_test project on a NUCLEO-F401RE: execution-level parity with armcc

[examples/ark_test](../examples/ark_test) targets a NUCLEO-F401RE (STM32F401RE, 512 KB flash / 96 KB RAM).
It folds every HAL source it needs, `Core/Src/main.c`, `arkcc_stubs.c` and its own `ark_startup.c`
into a **single translation unit** `ark_test_all.c` (24 `#include` lines), so there is no link-time library
resolution to worry about: one object in, one flat image out.
`main()` does exactly four things - `HAL_Init()`, `SystemClock_Config()` (HSI 16 MHz, no PLL),
`MX_GPIO_Init()`, then toggles PC13 forever: the **user LED blinks at 1 Hz**.

| image | how it is produced | size |
| --- | --- | --- |
| arkcc | run `examples/ark_test/build_ark_test_fw.ps1` from the repo root -> `examples/ark_test/ark_test_fw.bin` | 153 064 B |
| armcc | Keil `examples/ark_test/MDK-ARM/ark_test.uvprojx` (AC5 5.06u7, `-O0`) -> `MDK-ARM/ark_test/ark_test.hex` | 3 564 B |

The ~43x size gap is **expected**: arkcc still emits the whole TU (no section GC / function-level pruning),
while armlink drops unused sections by default.

#### 7.6.1 Why "execution-level" parity

"It looks similar in assembly" is not evidence of equivalence. What is compared here is the
**observable side effects after both images boot from the reset vector**: each one runs the real
reset path (`__main` / `ark_startup` doing the `.data` copy and `.bss` clear), and then we compare
the peripheral write sequence, the number of `HAL_Delay` polls, and the behaviour of the SysTick
vector entry, item by item. Only a full match is called equivalent; the first difference is printed
otherwise.

#### 7.6.2 The tool

```powershell
# needs unicorn; the armcc side can be read straight from .hex (or fromelf --bin first)
python tools/compare_ark_test_armcc.py --self-check
```

Measured output (2026-11-19):

```
== boot from reset ==
  arkcc SP=0x20018000 reset=0x080254AB writes=38 bsrr=6 ticks=2009 stopped
  armcc SP=0x20000670 reset=0x08000235 writes=38 bsrr=6 ticks=2009 stopped

== equivalence ==
  PASS  peripheral write sequence    38 entries
  PASS  GPIO BSRR count              6
  PASS  uwTick poll count            2009
  PASS  stopped cleanly              True

== SysTick vector entry ==
  PASS  arkcc handler=0x08024AF7 uwTick 2009 -> 2010
  PASS  armcc handler=0x08000CAD uwTick 2009 -> 2010

RESULT: EQUIVALENT
```

Criteria (all must hold):

1. **The peripheral + PPB write sequence matches value by value** (38 writes): FPU enable `0xE000ED88`,
   three `FLASH_ACR` steps, `AIRCR/VTOR`, SysTick `LOAD/VAL/CTRL` and priority, six intermediate
   `RCC_CR`/`RCC_CFGR` values, five GPIOC configuration writes, and the alternating
   `BSRR = 0x20000000 / 0x00002000`.
2. **BSRR count = 6** (three complete blink periods).
3. **Identical `uwTick` poll count** (2009): both sides wait the same number of iterations in
   `HAL_Delay(500)`, i.e. the delay logic and the generated code agree.
4. **Both stop exactly at the 6th BSRR write** (not on the instruction budget).
5. **Calling the SysTick vector entry (`vector[15]`) bumps `uwTick` by exactly 1**, on both sides.
6. Self-check (`--self-check`): a pair that *must* differ has to be reported as FAIL, and the two
   images must not be the same build (different SP and size) - otherwise "equal" means nothing.

Regenerate the armcc oracle with `UV4 -r examples/ark_test/MDK-ARM/ark_test.uvprojx`; the product is
`MDK-ARM/ark_test/ark_test.hex` (`fromelf --text -c` shows the scatter table: `.data` 16 B @0x20000000,
ZI 1632 B @0x20000010, consistent with `RW_IRAM1 0x20000000 0x00018000` in the `.sct`).

#### 7.6.3 Two traps (both look like "the compiler is broken")

- **unicorn 2.1.4 corrupts `STM`/`LDM` when a global write hook is installed**: a `UC_HOOK_MEM_WRITE`
  hook **without** a `begin`/`end` range (even a callback body of `pass`) makes the Keil image's
  `__scatterload_zeroinit` count down with a garbage `r2` and zero RAM until it walks off the mapped
  region (symptom: "it writes exactly as far as you mapped" + `Invalid memory write`). That is a hook
  artefact, not an image defect. **Always range-limit hooks**; this tool does, and
  [tests/arm_exec/run_arm_exec.py](../tests/arm_exec/run_arm_exec.py) only installs a fetch-unmapped
  hook so it is unaffected.
- **`uwTick` is incremented by a *read* hook**: the emulator has no SysTick hardware, so every read of
  `uwTick` bumps the counter (which is what lets `HAL_Delay` return). Both sides get the same treatment,
  so the poll counts stay comparable; but the injection must be switched off before calling the SysTick
  ISR directly, otherwise the read-modify-write inside the handler is recorded as +2.

#### 7.6.4 On-hardware measurement (NUCLEO-F401RE + CMSIS-DAP)

The emulator has neither SysTick counting hardware nor a real pin: **that the interrupt is really taken**
and **that PC13 really blinks** can only be observed on a board. This section records what was measured on
real silicon (probe `Arm DAPLink CMSIS-DAP`, Unique ID `D9763DF4...`; the chip reports DEV_ID `0x10016433`,
i.e. STM32F401xD/E).

- **Back up first**: pull the whole 512 KB Flash back with `savemem 0x08000000 0x80000 backup.bin`
  (driven by `pyocd cmd -t stm32f401re -x save.txt`), and confirm the file is complete before flashing.
- **Flash**: `pyocd flash -t stm32f401re --base-address 0x08000000 examples/ark_test/ark_test_fw.bin`;
  for the armcc reference flash `examples/ark_test/MDK-ARM/ark_test/ark_test.hex` without `--base-address`.
- **Vector table read back**: arkcc gives `0x08000000 = 0x20018000`, `0x08000004 = 0x080254AB`; armcc gives
  `0x20000670 / 0x08000235` - bit for bit the `SP/reset` values compared in §7.6.2, so the images on the
  chip are exactly the ones that were compared.
- **SysTick really runs**: two reads of `uwTick` (`0x2000004C` for arkcc, `0x20000008` for armcc) 2000 ms
  apart grow by 2009/2010 (arkcc) and 2009/1998 (armcc), i.e. a 1 kHz tick.
- **PC13 really blinks**: sampling bit 13 of `GPIOC->ODR` (`0x40020814`) every 100 ms shows a square wave
  with a half period of about 480-510 ms on both images, i.e. 1 Hz.
- **Conclusion**: the emulator-side parity (38 peripheral writes / 6 BSRR pulses / 2009 `uwTick` polls /
  clean stop) reproduces on the board as "1 Hz blink + 1 kHz tick" on both images, so the `ark_test`
  project built by arkcc runs normally.

(Restore the original firmware with `pyocd flash -t stm32f401re --base-address 0x08000000 <backup.bin>`.)

### 7.7 The self-hosted loop on the H743: compile, link, load, execute (on hardware)

In the USART1 shell of `mdk/STM32H743_ArkCC`, `build` and `run <file>` are no
longer "print a placeholder": they perform four real steps **on the chip** --
compile the sources into `ARKOBJ2` objects, link them with the `app.sct`
layout, load the image into AXI SRAM at `0x24070000` and call its reset vector.
Captured on USART1 (PA9/PA10, 115200 8N1):

```
arkcc> build
[arkcc] cc -c hello.c -o hello.o
[arkcc] wrote object 'hello.o' (1290 bytes code, 3 syms, 3 relocs)
[arkcc] cc -c crt.c -o crt.o
[arkcc] wrote object 'crt.o' (146 bytes code, 3 syms, 2 relocs)
[arkcc] cc -link hello.o crt.o -o app.bin --scatter app.sct
[link] object 0: base 0x0, 1290 bytes
[link] object 1: base 0x50A, 146 bytes
[link] vector table written into the 1024-byte hole the first object reserved (SP=0x2407C000, entry=0x24070560)
[arkcc] linked 2 objects -> app.bin (1436 bytes, 5 syms, 5 relocs)
[arkcc] image loaded at 24070000, 1436 bytes

--- program output -------------------------------------------
hello, world
written by arkcc running on the STM32H743 itself

--------------------------------------------------------------
[arkcc] program returned 0
```

`run hello.c` goes through the same three stages (`run.o` + `crt.o`) and prints
the same two lines, so `returned 0` is a real `main()` return value. Four
defects had to be fixed for that chain to hold; each of them looked like "the
compiler is broken":

1. **Uninitialised struct fields.** `ArkOptions` grew fields in 0.8.7
   (`ipo_mode`, `ipo_inputs[]`, `object_ir`, `lto_link`, `partial_link`, ...)
   while the shell's `opts_reset()` still listed the fields by hand and missed
   the new ones. The struct lives on the stack, so a leftover non-zero
   `ipo_mode` made `build` answer `--ipo is not compiled into this build`.
   `opts_reset()` now starts with `memset(o, 0, sizeof(*o))` (host
   `reset_opts()` likewise), and `cmd_compile()` calls `opts_reset()` instead of
   carrying its own copy of the field list.
2. **Objects compiled without the layout.** `build_object()` did not pass
   `--scatter app.sct`, so the objects baked in the default data window
   (`0x20000000`) and the linker rejected them. Each object is now compiled with
   the same scatter file it is later linked with, and only the *first* object
   gets `--vector-table` -- the 1 KB hole belongs to the image, not to every
   translation unit.
3. **No RESET selector in the embedded scatter text.** `--vector-table` is
   refused when the layout defines no `RESET` section (`scatter_validate()` ->
   `er_holds_reset()`); the demo text had none. It now carries
   `*.o (RESET, +First)`, the canonical shape used by
   `tests/run_reloc_text_tests.py`.
4. **Initial SP pointed at executable memory.** With a single region
   (`ER_APP 0x24070000 0x0000F000 ... +RW +ZI`) the linker derived
   `initial_sp = 0x2407F000` -- the address of the console trampoline -- so the
   image started with SP pointing at code. The text is now split into
   `ER_APP 0x24070000 0x0000B000 (+RO)` and
   `ER_IRAM1 0x2407B000 0x00001000 (+RW +ZI)`, giving `SP = 0x2407C000`.

**Flashing channel** (both findings look like firmware bugs but are tool
behaviour): `pyocd` cannot drive this part -- CoreSight ROM-table discovery
fails before any flash access (`no cores found`) for every clock/connect mode
tried. `UV4 -f -j0 <project>` does flash correctly (`Erase Done.Programming
Done.Verify OK`; vector table reads back `0x08000000 = 0x20020000`,
`0x08000004 = 0x08000085`, `CFSR = HFSR = 0`) but leaves the core halted and
USART1 silent. The reliable sequence is `UV4 -d <project> -j0` with an init file
whose only command is `EXIT` (MCP side:
`batch_debug_script(commands=["EXIT"])`): download, verify, leave debug mode,
and only then does the target actually run.

**One layout per call.** `g_config` outlives a single `ark_compile()`, and the
shell compiles several images per power cycle. The `--scatter`/`-T` bridge used
to install a layout only when `g_config.scatter_file` was still empty, so `build`
followed by `compile hello.c` parsed `app.sct` for a request that never
mentioned it (a stray `[scatter] parsed app.sct` line). The bridge is now
re-evaluated on every call and remembers by pointer which value it installed
itself: a caller writing `g_config` directly still works, while a value
installed by an earlier call is dropped. Verified on the board -- after `build`
and `run hello.c`, `compile hello.c` / `compile crt.c` print no scatter line and
still report the expected
`2 reference(s) cannot be resolved in a single-file image`.

## 8 Code organisation and porting guide

### 8.1 File list

| Path | Purpose |
| --- | --- |
| [include/common.h](../include/common.h) | the main TokenKind / AstKind / IrOp enums |
| [include/platform.h](../include/platform.h) | `ark_log` / `ark_logf` / `ark_abort` |
| [include/flash_fs.h](../include/flash_fs.h) | `fs_read_file(path, buf, cap)` |
| [include/memory.h](../include/memory.h) | bump allocator |
| [include/lexer.h](../include/lexer.h) | lexical analysis |
| [include/ast.h](../include/ast.h) | AST nodes |
| [include/type.h](../include/type.h) | type system |
| [include/symtab.h](../include/symtab.h) | symbol table |
| [include/parser.h](../include/parser.h) | syntax analysis |
| [include/sema.h](../include/sema.h) | semantic analysis |
| [include/ir.h](../include/ir.h) | IR data structures |
| [include/irgen.h](../include/irgen.h) | AST -> IR |
| [include/backend.h](../include/backend.h) | backend interface |
| [include/preproc.h](../include/preproc.h) | preprocessor |
| [include/compiler.h](../include/compiler.h) | top-level entry `ark_compile` / `ark_compile_and_run` |
| [include/arkcc_config.h](../include/arkcc_config.h) | compile-time feature switches |
| [include/config.h](../include/config.h) | runtime configuration structures |
| [include/opt.h](../include/opt.h) | optimisation pass interface |
| [include/cpu.h](../include/cpu.h) | CPU selection (Cortex-M3/M4/M7/M33) |
| [include/scatter.h](../include/scatter.h) | Scatter description file parser |
| [src/main.c](../src/main.c) | PC command-line entry |
| [src/compiler.c](../src/compiler.c) | pipeline scheduling |
| [src/config.c](../src/config.c) | INI configuration loading |
| [src/opt.c](../src/opt.c) | IR optimisation passes (constant folding + DCE + inlining) |
| [src/cpu.c](../src/cpu.c) | CPU selection implementation |
| [src/scatter.c](../src/scatter.c) | Scatter file parser implementation |
| [include/diag.h](../include/diag.h) | diagnostics-layer interface (each stage includes only this header) |
| [src/diag.c](../src/diag.c) | diagnostic layout: style / source echo / caret / summary / suppression / limit |
| [src/diag_msg_table.c](../src/diag_msg_table.c) | code -> message template table (**generated**, see `tools/gen_diag_table.py`) |
| [src/backend/registry.c](../src/backend/registry.c) | backend registry |
| [port/stm32/main_stm32.c](../port/stm32/main_stm32.c) | STM32 self-hosting entry (replaces the PC `main.c`) |

### 8.2 Platform abstraction layer

Each target platform only has to implement two interfaces:

```c
/* platform.h */
void ark_log(const char *s);
void ark_logf(const char *fmt, ...);
void ark_abort(const char *msg);

/* flash_fs.h */
int fs_read_file(const char *path, char *buf, int cap);
```

Host side: [port/host/platform_host.c](../port/host/platform_host.c) / [port/host/flash_fs_host.c](../port/host/flash_fs_host.c); STM32 side: [port/stm32/](../port/stm32).

### 8.3 The STM32 self-hosting entry

`port/stm32/main_stm32.c` is the stand-alone entry on the STM32 side (replacing the PC's `src/main.c`).
It does three things:

1. reads the source file `/app/main.c` from the external W25Q Flash into a memory buffer;
2. calls `ark_compile()` to compile it into Thumb-2 machine code in the `.ark_code` section;
3. jumps to the generated machine code and writes its return value to the UART.

This entry needs no PC toolchain at all — once the Keil project has been built and downloaded, the user can
edit the `.c` file in W25Q and immediately recompile and run it.

### 8.4 Porting to another platform

Porting the compiler to Linux / an ESP32 / a RISC-V board only needs:

1. copy [port/host/](../port/host) to `port/<myplat>/`
2. change the output implementation in `platform_<myplat>.c` to the target's UART/syscalls
3. change the file-reading implementation in `flash_fs_<myplat>.c` to a local file system / SD card / network
4. write a `main_<myplat>.c` entry (model it on `main_stm32.c`)
5. add `port/<myplat>/*.c` to the build script

No file under `src/` has to be touched.

---

## 9 Extension development guide

### 9.1 Adding a keyword / token

In [include/common.h](../include/common.h):
1. add `TOK_XXX` to the `TokenKind` enum.
2. associate the string with `TOK_XXX` in `check_keyword()` in
   [src/lexer.c](../src/lexer.c).
3. if necessary, handle the token in
   [src/parser.c](../src/parser.c).

### 9.2 Adding an AST node

1. add `AST_XXX` in [include/common.h](../include/common.h).
2. add a field to the `AstNode.u` union in
   [include/ast.h](../include/ast.h).
3. implement the `ast_xxx_new(...)` constructor in
   [src/ast.c](../src/ast.c).
4. call the constructor from the corresponding production in
   [src/parser.c](../src/parser.c).
5. add the type checking in [src/sema.c](../src/sema.c).
6. translate it into IR in [src/irgen.c](../src/irgen.c).

### 9.3 Adding an IR instruction

1. add `IR_XXX` in [include/common.h](../include/common.h).
2. extend the switch case in each backend's `emit_asm`.

### 9.4 Adding a backend (mips as the example)

A 5-step template:

1. `mkdir src/backend/mips`
2. create `src/backend/mips/backend_mips.c`:
   ```c
   #include "backend.h"
   static int mips_emit_asm(IrProgram *m, char *out, int cap) { /* ... */ }
   static int mips_assemble(const char *s, unsigned char *o, int c) { /* ... */ }
   static int mips_link(unsigned char *c, int s, struct LinkContext *l) { return 0; }
   static const ArkBackend g_mips_backend = {
       "mips", "mips32-elf", 4, mips_emit_asm, mips_assemble, mips_link
   };
   const ArkBackend *ark_backend_mips(void) { return &g_mips_backend; }
   ```
3. declare `ark_backend_mips()` in [include/backend.h](../include/backend.h).
4. register it in [src/backend/registry.c](../src/backend/registry.c).
5. `make` picks it up automatically (the Makefile uses a wildcard).

Done: `arkcc foo.c -target mips -S`.

### 9.5 armcc compatibility extensions (the full v0.8.0 list)

v0.8.0 covers more than 98% of the commonly used armcc 5 extensions. The tables below list every supported
item.

#### 9.5.1 armcc keywords

| Keyword | Behaviour |
| --- | --- |
| `__svc(n)` | emits `SVC #n` |
| `__irq` | interrupt prologue `PUSH {r0-r3,r12,lr}` / epilogue `POP {r0-r3,r12,pc}` |
| `__weak` | `.weak <name>` |
| `__naked` | no prologue and no epilogue |
| `__packed` | the stand-alone keyword form + `__attribute__((packed))` + unaligned access through a `__packed` pointer |
| `__align(n)` | genuinely effective alignment control |
| `__at(addr)` | absolute address (same as `__attribute__((at(addr)))` / `#pragma location=`) |
| `__forceinline` | parsed (forced-inlining hint) |
| `__asm void fn() {...}` | whole-function assembly body (armcc style) |
| `__value_in_regs` | parsed (struct-return-in-registers hint) |
| `__pure` | parsed (side-effect-free pure-function hint) |
| `__interwork` | parsed (ARM/Thumb interworking hint) |
| `__thread` | thread-local storage (`.tbss`/`.tdata` sections) |
| `__global_reg` | parsed (global register variable hint) |
| `__smc` | parsed (SMC secure monitor call hint) |
| `__int64` / `__int32` / `__int16` / `__int8` | fixed-width integer aliases |
| `__typedef` | parsed (typedef-compatible prefix) |
| `__args` / `__return` | parsed (argument/return register binding hints) |
| `__tp_soft` | parsed (software thread pointer hint) |
| `__nothrow` | parsed (function does not throw hint) |
| `__deprecated` | parsed (deprecation marker) |
| `__may_alias` | parsed (alias-safe type hint) |
| `__softfp` | parsed (soft-float ABI hint) |

#### 9.5.2 `__attribute__` attributes

| Attribute | Behaviour |
| --- | --- |
| `section("name")` | emits a `.section` directive |
| `aligned(n)` / `packed` / `noreturn` | genuinely effective |
| `used` / `unused` | prevents trimming / suppresses the warning |
| `alias("target")` | function alias |
| `constructor` / `destructor` | emits `.init_array` / `.fini_array` |
| `deprecated` / `format(printf, ...)` | passed through |
| `may_alias` / `nothrow` | parsed (passed through to the backend) |
| `pure` / `const` | parsed (pure-function hint) |
| `visibility("default/hidden")` | parsed (visibility hint) |
| `nonnull` | parsed (non-null pointer argument hint) |
| `warn_unused_result` | parsed (the result must be used hint) |
| `sentinel` | parsed (trailing NULL sentinel on variadics hint) |
| `malloc` | parsed (allocation function hint) |
| `fastcall` / `stdcall` / `cdecl` | parsed (calling convention hints) |

#### 9.5.3 `#pragma`

| pragma | Behaviour |
| --- | --- |
| `#pragma pack(n)` | struct alignment control |
| `#pragma anon_unions` | anonymous union compatibility |
| `#pragma location=addr` | absolute address |
| `#pragma diag_suppress` | diagnostic suppression |
| `#pragma arm` / `#pragma thumb` | instruction-set switch hint |
| `#pragma import(__use_no_semihosting)` | disable semihosting |
| `#pragma push` / `#pragma pop` | compile-option stack |
| `#pragma O0` / `O2` / `O3`, `#pragma optimize` | optimisation-level hints |

#### 9.5.4 Predefined macros

| Macro | Value / meaning |
| --- | --- |
| `__ARMCC_VERSION` | armcc version number |
| `__arm__` / `__thumb__` | ARM/Thumb mode flags |
| `__arm` / `__thumb` | the underscore-less forms (armcc compatible) |
| `__TARGET_ARCH_7_M` / `__TARGET_ARCH_7E_M` | Cortex-M architecture flags (set by `-mcpu`/`--cpu`) |
| `__TARGET_FPU_VFP` | VFP flag (set by `--fpu=hard`) |
| `__BIG_ENDIAN` / `__LITTLE_ENDIAN__` | endianness |
| `__sizeof_int` / `__sizeof_ptr` | type sizes |
| `__STDC_VERSION__` | `199901L` |
| `__STDC_HOSTED__` | `1` (host) / `0` (embedded) |
| `__SIZE_TYPE__` / `__PTRDIFF_TYPE__` / `__WCHAR_TYPE__` | GCC-style type-size macros |
| `__EDG__` | EDG front-end compatibility flag |
| `__APCS_INTERWORK` | APCS interworking flag |
| `__FILE__` / `__LINE__` / `__func__` / `__DATE__` / `__TIME__` / `__STDC__` / `__ARK_CC__` | standard and project macros |

#### 9.5.5 Command-line options

| Option | armcc/gcc equivalent | Behaviour |
| --- | --- | --- |
| `-mcpu <name>` | gcc `-mcpu` | Cortex-M3/M4/M7/M33 and so on |
| `--cpu <name>` | armcc `--cpu` | same as `-mcpu` |
| `--thumb` / `--arm` | armcc | force Thumb / ARM mode |
| `--fpu <type>` | armcc `--fpu` | `soft` / `hard` |
| `-MMD` / `--depend` / `-MF <file>` | gcc | generate a `.d` dependency file |
| `--split_sections` / `-ffunction-sections` | armcc `--split_sections` | one section per function |
| `--dollar` | armcc `--dollar` | identifiers may contain `$` |
| `--enum_is_int` | armcc `--enum_is_int` | enum underlying type is int |
| `--signed_chars` / `--unsigned_chars` | armcc | default signedness of char |
| `--wchar16` / `--wchar32` | armcc | `wchar_t` width |
| `--dwarf2` / `--dwarf3` | armcc `--dwarf2`/`--dwarf3` | DWARF debug version |

---

## 10 Standard library subset

Directory: [stdlib/include/](../stdlib/include)

| Header | Provides |
| --- | --- |
| `stdint.h` | `int8_t..int64_t / uint8_t..uint64_t / intptr_t / uintptr_t` |
| `stdbool.h` | `bool true false` |
| `stddef.h` | `size_t NULL ptrdiff_t offsetof` |
| `stdarg.h` | `va_list va_start va_arg va_end va_copy ark_va_arg_d`. The two walking schemes are chosen by macros injected by the driver: C / x86_64 use 8-byte slots (`long long *`, indexed by argument number); ARM / RV32I use 4-byte word slots (`unsigned int *`, indexed by AAPCS argument words), where ARM rounds the pointer up to 8 bytes before a 64-bit argument to swallow the alignment hole, while RV32I (`__ARK_VA_PACKED_WORDS`) has no hole and therefore does no rounding. `_ark_va_ptr` is not defined as a variable on either backend; the frame address is computed directly at the point of reference |
| `string.h` | `strlen strcmp strcpy strncpy memset memcpy memmove` |
| `stdio.h` | `printf puts putchar` |
| `stdlib.h` | `abort exit malloc free` (declarations) |
| `math.h` | `sin cos sqrt pow fabs floor ceil fmod` + constants such as `M_PI` (implemented in `stdlib/src/math.c`) |
| `setjmp.h` | `jmp_buf setjmp longjmp` (the ARM implementation is `stdlib/src/arm/setjmp.s`: a real Thumb-2 function with `jmp_buf[0..7]=r4-r11`, `[8]=sp`, `[9]=lr`; a C wrapper cannot do it, because the sp/lr it sees belong to its own frame. `stdlib/src/setjmp.c` is only a portable simplified implementation for host testing, forwarding to the host `<setjmp.h>`) |

> With the `c` backend these functions route straight to the host libc; with the `arm` backend you have to
> provide implementations in the STM32 user code, link newlib-nano, or use the sources under `stdlib/src/`
> directly.

---

## 11 Frequently asked questions

**Q1: Why is the `.gen.c` emitted by `-target c` not nice human-readable code?**
A: the C backend translates from IR, not from the AST; it aims at "semantic equivalence", not "pretty
style". It is very well suited to regression testing.

**Q2: Can arkcc still run on Windows without gcc?**
A: building arkcc itself needs gcc / MinGW / MSVC. With MSVC you have to change the Makefile to use
`cl.exe`. VS Code + clangd is also a common choice.

**Q3: Can it compile an STM32 project written for Keil/MDK?**
A: v0.8.0 covers more than 98% of the common armcc extensions. The `__attribute__`, `__packed`, `__align`,
inline assembly, `#pragma pack/anon_unions/location/...`, `__irq`/`__weak`/`__naked` and the like found in
HAL/CMSIS are all supported. **The armcc5 path is fully wired up**: `build_stm32_armcc.ps1` can use armcc
5.06 to compile the arkCC sources directly into `arkcc_stm32.hex/.bin` for burning into an STM32H743 (see
[Appendix D](#appendix-d-armcc5-toolchain-and-the-mdk-build-in-detail)). A few extreme macro tricks and the
C++ mode are still unsupported; the recommendation is to compile HAL/CMSIS with the official compiler
first and then compile the application layer with arkcc.

**Q3.1: Can arkCC parse MDK `.sct` files?**
A: it can parse them, convert them both ways (`.sct` ↔ `.ld`) and **take part in actual section placement /
linking**. On the armcc5 path section placement is done by armlink from the `.sct` (see
[5.5](#55-scatter-description-files) and [Appendix D.5](#d5-sct-files-and-armlink)). On the self-hosted path
(arkCC running on an STM32, `-link` mode or single-file `-c`/`-o .bin`), `arm_link()` parses the scatter
file, extracts flash_base/initial_sp, generates the Cortex-M vector table and adjusts the
symbol/relocation offsets (see [5.5](#55-scatter-description-files)).

**Q3.2: Can arkCC compile `.s` assembly files?**
A: yes. The ARM backend has a full Thumb-2 textual assembler (`arm_assemble()`). It is triggered by file
extension: `.s`/`.S`/`.asm`/`.ASM` are all recognised as assembly input, skipping the front end and
assembling straight to machine code (see [5.6](#56-assembly-files-ssasm-as-input) for details).

**Q4: How do I make a compiled program call HAL on the STM32?**
A: through an external declaration + link relocation. The compiled code declares
`extern void HAL_Delay(uint32_t)`; at runtime the ARM backend linker backfills the target address of
`BL HAL_Delay` with the real address of the HAL function (an address table is required). A simpler approach:
hard-code those function addresses into an array and let arkcc call them through function pointers.

**Q5: Does the ARM backend use the FPU?**
A: yes. With `--fpu=hard`, or `fpu_hw=1` in `arkcc.cfg`, the ARM backend emits VFP instructions
(`VADD/VMUL/VCVT/VCMP`) directly instead of the `__aeabi_f*`/`__aeabi_d*` soft-float stubs; by default the
soft-float stubs are used for compatibility with Cortex-M3 parts without an FPU. `double` is always true
64-bit precision.

**The `double`↔`float` conversion is controlled separately by `-mcpu`** (independent of `--fpu`):
`-mcpu Cortex-M7` says the target has VFPv5-D16 and the conversion emits `VCVT.F64.F32`/`VCVT.F32.F64`
directly; with no CPU specified it emits `BL __aeabi_f2d`/`BL __aeabi_d2f`, which requires the runtime
library to provide those two symbols. On a bare-metal small program that does not link libgcc, the latter
reports `unresolved symbol "__aeabi_f2d"` at link time — add `-mcpu` rather than adding a soft-float helper
(see [3.2](#32-target-cpu-selection)).

**Q6: What do I do about "out of memory" when compiling a large file?**
A: the bump allocator defaults to 256 KB. You can raise `ARK_POOL_SIZE` in
[include/memory.h](../include/memory.h); or on the
STM32 side enlarge the `.ark_heap` section to 128 KB+ (note that the H743 AXI SRAM is 512 KB in total).

**Q7: Can it link across translation units like GCC?**
A: yes, only the object format is its own ARKOBJ2 rather than ELF. `-c` produces objects and
`-link a.obj b.obj` performs symbol merging, cross-object branch backfilling, the address rewriting of
`--reloc-text`/`--reloc-data` and the multi-object SRAM overlap check; RV32I has `-c`/`-link` too. What is
still unsupported: feeding ELF `.o` files directly (that would go through `arm-none-eabi-ld`), and, on
RV32I, cross-object branches and cross-TU function-pointer global initialisers (both report an error
clearly). See 5.7 / 5.8 and [12 Known limitations](#12-known-limitations) for details.

**Q8: Can GDB/LLDB read the DWARF debug information?**
A: v0.8.0 emits the full set of DWARF sections (`.debug_info`/`.debug_abbrev`/`.debug_line` +
`.file/.loc/.cfi_startproc/.size`), with the version selectable via `--dwarf2` or `--dwarf3`. Basic
line-level debugging is recognised by GDB; inspecting variable values (`-print var`) is not fully supported
yet.

**Q9: Does a `__packed` pointer really do unaligned accesses?**
A: yes. A `__packed` pointer (such as `__packed int *p`) generates byte-by-byte load-and-stitch code that
handles unaligned addresses correctly, covering 1/2/4/8 bytes (both ARM and RV32I handle all 8 bytes —
earlier ARM moved only the low 4 bytes of an 8-byte value, a silent short value, now fixed). An ordinary
pointer that violates alignment is undefined behaviour.

**Q10: How do I verify the compiler by self-hosting?**
A: the project provides the `bootstrap_build.ps1` self-hosting script: it uses arkcc to compile its own 24
source files into `.gen.c`, then gcc to compile those into `.o` and link `arkcc_bootstrap.exe`; you can then
compile arkcc with `arkcc_bootstrap.exe` once more, reaching a stable three-generation bootstrap
(bootstrap13/14/15). v0.8.0 has passed the full three-generation bootstrap verification.

The x86-64 side has an additional **execution-level** self-hosting gate: `make test-x86-64-selfhost`
(`tests/run_x86_64_selfhost.py`). It borrows no host C compiler: arkcc uses `-target x86_64 -c` to compile
its own 34 TUs into objects, `-link`s them into a flat image, runs **that self-hosted compiler** on
unicorn's 64-bit core, and has it compile one payload; only if the artefact is byte-identical to the host
arkcc object (2130 bytes, `fnv=28c333dc`) does it pass. It also compares the assembly text generated by the
self-hosted compiler line by line against the host `-S`, to tell "the difference is in code generation"
from "the difference is in the assembler" — the eleventh silent wrong answer of 2026-11-12 (`sizeof` of a
member array folded to 4) was narrowed from a 221-byte difference down to three characters of a symbol name
exactly by this comparison. Boundary: the image has no ELF/PE header and no system-call layer, so this gate
proves "the backend covers the compiler itself", not "a directly executable compiler binary was produced".

---

## 12 Known limitations

v0.8.0 implements the complete C99 set plus more than 98% of the common armcc extensions; only the
limitations below remain:

### Not supported at all

- **C++ mode** (`--cpp`): this project is a C99 compiler and does not parse C++ syntax such as
  `class`/templates/exceptions. That switch exists only to report `C++ (--cpp) is not supported` as an
  **error** and make the exit code non-zero — "telling you it is not done" and then exiting 0 is exactly
  the kind of silent wrong answer this project's diagnostics layer exists to eliminate.
- **ELF `.o` as link input**: `-c` produces its own ARKOBJ2 and `-link` only understands that format (to
  feed ELF you have to go through `arm-none-eabi-ld`).

> Auto-vectorisation is **not** in this table: it really is implemented, under `--vectorize` /
> `--no_vectorize` (on by default on the host, off in the board profile), it just covers only one loop
> shape — see "the two boundaries of auto-vectorisation" under "partially supported" below. Loops outside
> that shape simply get scalar code generation, not an error.

### Experimental (off by default)

- **Register allocation**: the stack IR currently gives every variable one stack slot by default; an
  experimental linear-scan register allocator can be enabled with `opt_regalloc=1`, and is off by default to
  keep things stable. Two frame rules on the ARM side: the save block is the anchor of the frame geometry —
  when the save block gets wider, the immediate of `[r6, #N]` (N ≥ the local-area upper bound) and of
  `MOVW/ADD r6` must shift together, and the save block width must stay a multiple of 8 (an odd count gains
  one spare `r8-r11` at zero byte cost), otherwise a variadic function reading the `r0-r3` mirror and the
  caller's stack arguments is shifted as a whole; `examples/run_va_gate.py --opt-suite` runs all five switch
  positions once and summarises the verdicts.

### Partially supported

- **The runtime library must be linked (soft float / 64-bit multiply-divide)**: the backend **no longer
  ships its own** AEABI helper routines such as `__aeabi_f*`/`__aeabi_d*`,
  `__aeabi_ldivmod`/`__aeabi_uldivmod` and `__aeabi_llsl` (there is a line-by-line note in
  [src/backend/arm/backend_arm.c](../src/backend/arm/backend_arm.c):
  the five home-grown versions `__aeabi_f2iz`, `__aeabi_fdiv`, `__aeabi_uldivmod`, `__aeabi_ldivmod`,
  `__aeabi_dadd` all measured as silently wrong). By the AEABI definition they belong to the target runtime
  library — `libgcc.a` in `arm-none-eabi-gcc`, `armlib` in armcc. Therefore: **an image that uses floating
  point, 64-bit division or 64-bit↔float conversion must link the runtime library**, otherwise linking fails
  with `undefined reference to __aeabi_...` (deliberately so, turning "computes it wrong" into "will not
  link"). RV32I is the same: soft float uses the `__adddf3`/`__muldf3`/`__divdf3`/`__eqdf2` family and
  64-bit multiply-divide uses `__muldi3`/`__divdi3`, and `libgcc` must be linked there too. This repository
  ships a soft-float implementation that honours that contract, `stdlib/src/arm/aeabi_float.c` (30 entry
  points, all integer, one rounding site; see 5.x) — whether to link it is your call, and **the compiler
  still never links it implicitly**. Still built in:
  `__aeabi_memcpy` (struct assignment/argument passing/array initialisation all use it, and a freestanding
  target has no libc `memcpy`); 64-bit **add/sub** is inlined (ARM `ADDS/ADCS`, RV `sltu` carry chain) and
  needs no library. 0.8.7 closed the one path that bypassed it: a block-scope `char a[] = "..."` and a
  string literal filling a char-array *member* of a local aggregate used to emit a real `BL memcpy`, which
  links on the host and fails on a freestanding target with `unresolved symbol "memcpy"`; both now go
  through `IR_MEMCPY` (gate: `tests/run_str_init_tests.py`, which links with no runtime object at all). Hardware FPU mode (ARM `--fpu=hard`) replaces soft float with
  `VADD/VMUL/VCVT/VCMP`, and that dependency disappears as well.
- **RV32I inline assembly, `__svc`/`__smc`, and packed-lane arithmetic**: `asm("...")` is emitted as-is, and
  in the extended form (`asm("t" : outs : ins : clobbers)`) `%0..%3` become `a0..a3` (`r0..r3` on ARM) —
  neither backend **has an operand allocator**, so outs/ins/clobbers are discarded and operands have to be
  named explicitly in the template. `__svc(n)`/`__smc(n)` both compile to `li a7, n` + `ecall` on RV32I:
  the RV base instruction set has only one trap instruction and its number goes into `a7` per the RISC-V
  syscall ABI / SBI convention, so the two are indistinguishable on RV (on ARM they remain `SVC #n` /
  `SMC #n`). The `IR_SIMD_ADD16/SUB16/ADD8/SUB8` produced by auto-vectorisation is emulated exactly with SWAR
  on RV (per-lane signed wraparound, no saturation), at the cost of about 10 base instructions per lane
  operation. Gate: `python tests/run_rv_misc_ir_tests.py --rv-as <bin> [--arm-as <bin> --arm-libgcc <libgcc.a>]`.
- **The two boundaries of auto-vectorisation**: it only handles loops that are exactly "two `LOAD_IDX` + one
  `+`/`-` + one `STORE_IDX`, 1- or 2-byte elements, a trip count that is an integer multiple of the lane
  count"; `volatile` and `__packed` loops **do not** enter vectorisation. It is on by default on the host
  even at `-O0` (`ARKCC_FEATURE_OPT_VECTORIZE=1`), set to 0 in the board profile, and can be switched
  explicitly with `--vectorize` / `--no_vectorize`. This area once had a silent wrong answer: after
  widening, the element-narrowing `IR_TRUNC` was not removed, so only lane 0 of four survived and
  `char a[8]+b[8]` computed `{2,0,0,0,10,0,0,0}` (exit 0, no warning). Fixed — the target width of adjacent
  `IR_TRUNC`s is raised to 32 (i.e. a no-op). If vectorisation is ever changed again, re-verify with shapes
  other than `examples/test_vectorize.c`.
- **Cross-translation-unit linking (ARKOBJ2, not ELF)**: `-c` produces arkCC's own object container ARKOBJ2
  and `-link` only understands that format (`ELF .o` is unsupported). `-link` does symbol merging +
  relocation backfilling + a multi-object SRAM overlap check; data sections are by default **not** moved —
  so each object's `.data/.bss` must fall inside its own window, and when two objects both carry globals it
  reports an SRAM overlap and produces nothing rather than quietly stacking them; to move them, pass
  `--reloc-data` (the on-board `cc` turns it on by default whenever `-link` or `--scatter` appears), which
  places the second and later objects after the previous one at 8-byte alignment and rewrites the
  MOVW/MOVT sites in place, each still keeping one `.data` initialisation body while the images are joined
  into a call chain at the end. See 5.7 / 5.8. RV32I has `-c`/`-link` too (the object body holds already
  assembled machine code, not assembly text): everything inside an object is PC-relative, so it can sit at
  any image offset, and the linker merely concatenates at 16-byte alignment and backfills `RV_RELOC_AUIPC`
  (13) / `RV_RELOC_ABS32` (14); export boundaries are decided by `.globl`/`.weak`, and cross-object branches
  and cross-TU function-pointer global initialisers still report an error directly (see "RV32I object mode"
  in the README).
- **`%N` operands in x86 inline assembly are rejected**: the ARM backend roughly maps `%0..%3` to `r0..r3`,
  and x86 cdecl has no corresponding operand→register convention, so a rough mapping would silently produce
  wrong values; therefore the x86 backend reports an error and produces nothing when it finds `%0..%9` in the
  assembly text (`test_asm_operand.c` is the expected failure for this).
- **Incomplete IR generation counts as failure**: `irgen` accumulates `g_irgen_errors` when it meets an
  assignment target it cannot lower, and the driver sees a non-zero count, returns `ARK_ERR_IRGEN` and
  produces no image (previously it logged one line and pushed a 0, producing a silently wrong binary).
- **`sizeof(long double)` is 8**: this compiler uses the LLP64 data model (the same as the armcc default),
  so `long double` is 8 bytes like `double`, whereas it is 12 on a 32-bit x86 host GCC. Code that relies on
  `sizeof(long double)` to distinguish precision is not portable, and when comparing `sizeof` results across
  platforms you must judge by the target model, not the host model.
- **`double` really is 64-bit -- storage and arithmetic are binary64**: `0.1` is stored as
  `0x3FB999999999999A` and `1.0/3.0` as `0x3FD5555555555555`; `d*3.0*1000000.0` with
  `d = 1.0/3.0` is exactly `1000000` (the intermediate `d*3.0` rounds to 1.0, nearest-even);
  `1e300 < 1e301` holds and `1e-60` stays a normalised positive number. The gate
  `tests/run_arm_double_precision_tests.py` (`make test-dblprec`, 8 cases / 11 checks) pins the
  bit patterns and those derived values, and the x86-64 gate has `double_precision_bits` /
  `double_precision_arith`. **Watch the host when diffing**: the MinGW gcc 4.8 in this workspace
  is built `--with-arch=i686`, so it defaults to x87 with `FLT_EVAL_METHOD == 2` and keeps
  80-bit intermediates -- the same expression answers `999999`. That is not a compiler bug; a
  host gcc used as a floating-point oracle must be given `-msse2 -mfpmath=sse`.
- **Bitfield width is capped at 32 bits**: `IR_LOAD_FLD`/`IR_STORE_FLD` read and write a 32-bit container,
  and `long long x:40` would read back a wrong value. So parsing reports an error directly
  (`bit-field width 40 exceeds 32`) and generates no code, never a silent truncation.
- **Aggregate initialisers only accept things that can become bytes (both machine backends share one
  implementation)**: global aggregate initialisation goes through `ark_agg_fill()` in
  [include/agginit.h](../include/agginit.h), which
  writes bytes in a type-driven way at the declared offsets, so it supports integer/character constants,
  string filling of `char` arrays (including row-wise forms like `char m[2][6] = {"ab","cd"}`), nested
  `{}`, `.field=` and `[idx]=` designators, and **address-constant elements**
  (`int (*tab[2])(int,int) = {add,sub};`, `char *cs[2] = {"xy","cd"};` — elements from which no number can be
  read and whose type is a pointer/function are handed to a backend hook and reconciled by offset against
  `IrGlobal.init_refs`, with string elements additionally getting one label per element offset in
  `.rodata`; see the section "Address elements inside aggregate initialisers"). **Any initial value that
  cannot be turned into bytes is an explicit error**: an initialiser not representable as a literal (for
  example `int g = (int)1e30;`, a floating-point to integer cast) reports
  `the ... backend cannot turn the initialiser of the global 'g' into data ...` and is never replaced by a
  zero. **Floating-point initialisers, including nested ones, are supported**:
  `struct S{double d;} s = {1.5};`, `double a[3] = {1.0, 2.5, -3.75};`,
  `struct T{float f; struct I in;} t = { .in = {0.5, 0.25}, .f = 1.25f };`,
  `struct V{int n; double d[2];} v[2] = { {1,{0.5,0.25}}, {2,{1.5,-2.5}} };` and hexadecimal floats such as
  `0x1.8p+3` all land as exact binary32/binary64 bytes (`ark_agg_fill_ex()` writes the bit pattern). `union` is supported: per C99 6.7.8p10 only
  **one** active member is taken (the first without a designator, `.f=` selects another, more than one
  member is still an error), and the member itself may be a pointer (`union U u = { .p = &gv };`) or a
  character array (`union U u = { .b = "abc" };`); bitfields are supported too
  (`struct B{int a:3; int b:5;} b = {1,2};` lands bit by bit, and arrays of bitfields likewise). Both
  backends call the same implementation, so ARM and RV32I produce the same bytes here — ARM's own earlier
  "walk by commas" parser skipped string elements and stored 0, turning every member of
  `struct Q gq = {3, "abcd", 9}` into NUL.
  A local aggregate initialiser carried a second silent wrong answer, fixed in 0.8.7: the element value was
  not converted to the element type first, so the int constant in `long long a[3] = {7,8,9}` pushed one
  word while the 8-byte `IR_STORE` popped two and all three elements read back 0 (same for
  `double a[2] = {1,2}`). Every element now goes through the very same conversion matrix an assignment
  uses (`int -> long long` widening, `int -> double`, `_Bool` normalisation); the cases
  `llong_local_init` / `double_local_init_from_int` / `ptr_local_init_null` pin the three shapes.
- **Block-scope `_Alignas` is capped at 8 bytes**: 16/32/64 are all errors
  (`block-scope _Alignas above 8 bytes is not supported`), because the frame only guarantees 8-byte
  alignment of `sp`; file scope and struct members have no such limit.
- **`va_arg` assumes a little-endian target**: the `va_arg` in `stdlib/include/stdarg.h` fetches values by
  "reinterpreting the slot address" (`*(type *)(...)`), which handles integers/pointers/`double` alike, but
  requires a little-endian target. ARM Thumb-2 and every host satisfy this; a big-endian target needs
  type-dispatched handling.
- **The two variadic mirror shapes cannot be mixed**: C/x86_64 use one 8-byte slot per argument (starting at
  `frame+8000`, the prologue mirrors a0..a7 into them, and `g_ir_va_slot_region` in `irgen` reserves 8064
  bytes); ARM / RV32I (and i386 cdecl) use 4-byte word slots and **do not mirror**: ARM pushes in the
  prologue the registers that "may still hold variadic arguments" `r_k..r3` (`k = NCRN` rounded down to an
  even number) so that they land exactly below the caller's stack argument block (word j in the region
  follows word j of the stack block, naturally contiguous), costing 16 / 8 / 0 bytes depending on the
  signature; RV32I drops a0..a7 into the 32 bytes at the bottom of the frame (using the slack `sp_size`
  already reserved), at address `s0 - sp_size + 4*k`. i386 cdecl (`-target x86`) is a third kind: the call
  site pushes every argument as one 4-byte word from right to left, and `_ark_va_ptr` is
  `ebp+8+4*param_count`, i.e. **the caller's own stack argument block**, also flat with no holes.
  `stdarg.h` selects the scheme via `__ARK_VA_WORD_SLOTS` and distinguishes "has an alignment hole (ARM)"
  from "flat (RV32I / x86)" via `__ARK_VA_PACKED_WORDS`. x86 was once left out of both, so it fell into the
  8-byte-slot default branch: the cursor advanced by 8 bytes while the region held 4-byte words, and
  `sum(3,10,20,30)` read 10, 30 and ran out of bounds (returning 40 instead of 60) with no diagnostic. It is
  now in the same class as RV32I and integer/pointer variadics measure correctly (the i386 reference arm of
  `tests/run_x86_64_image_tests.py` changed from 40/33/4/36/8 to 60/45/7/78/20). **`double` variadics work on
  i386 as well**: it used to lack an SSE double-precision path (assembly-time `movq needs an xmm operand`),
  which only reached the "reported rejection" tier; once the i386 float path was filled in, the i386 arms of
  `varargs_double` / `varargs_fp_overflow` / `varargs_mixed` give 4 / 45 / 55, identical to x86_64 (they run on
  every `make test-x86-64`).
  **The variadic frames of these two backends must stay small**: `irgen`'s 8064-byte reservation is turned
  off by the driver per backend (`g_ir_va_slot_region`), because a small program's task stack on the board
  is only 4 KB — an 8 KB mirror region was all green on the host and guaranteed to overflow on the board.
  `examples/run_va_gate.py` now asserts the frame size for every case (`FRAME_CAP = 1024`) and gives the same
  source to both gcc and arkcc→as→unicorn, comparing the **run result** rather than "did it report an
  error".
- **`_ark_va_ptr` is only meaningful inside a variadic function**: both backends report an error when it is
  referenced in a non-variadic function (it used to take the pointer from address 0 and silently produce a
  wrong answer).
- **ARM stack arguments have no count limit**: the va region is simply the caller's own argument mirror, so
  `va_arg` just walks up the stack arguments and no "are 28 words enough" check is needed. The cost is tiered
  by signature: one named argument word pushes 4 words (16 B, plus one `ADD sp, sp, #16` before returning),
  two or three push `{r2,r3}` (8 B), four or more named words push 0 bytes (the epilogue returns to an
  ordinary `POP {..,pc}`). A non-zero tier needs `POP {r5,r6,r7,lr}` followed by `BX lr`, because nothing can
  adjust the stack after `POP {.., pc}`. In `run_va_gate.py`, `arm/many_stack` uses 34 argument words (30 on
  the stack) to pin "no limit", four `asm/region` cases pin "which registers get pushed", and
  `arm/s2_ll` / `arm/s3_ll` / `arm/s4_int` pin that 64-bit and 32-bit reads are both right in the slimmed
  region.
- **Why `k` must be even**: the number of pushed bytes must be a multiple of 8, otherwise the top of the
  frame becomes 4 mod 8 and 8-byte locals or a GCC-compiled callee may go wrong. Note that "an odd k makes
  the region traversal wrong" is **false** — word j in the region is at `base+4j`, which is 8-aligned iff
  `(j-k)` is even, exactly AAPCS's "argument word is even", and that holds for any k. The gate's
  `frame_align_problems` turns this into a static assertion (the prologue's PUSH+SUB total must be a multiple
  of 8).
- **`float` arguments are promoted to `double`** (C99 6.5.2.2p6, `irgen` emits `IR_F2F`), so a variadic
  call's parameter width counts as 8 bytes; `irgen` sets the corresponding 8-byte bit in `argmask` as well.
- **RV32I's own boundaries**: it passes arguments only in a0-a7 and has no two-word value model, so calls
  with more than 8 argument words and 64-bit arguments are explicitly rejected instead of leaving a wrong
  value.
- **Structs passed through `...` are inlined word by word**: a struct larger than 8 bytes among the named
  parameters is passed as **an address word** (the callee's `IR_GETARG` memcpys using the size in the high
  bits of `aux`), but variadics differ — the callee has no types and `va_arg` only walks consecutive
  argument words, so the payload must be on the wire. The call site pushes `ceil(size/4)` words (word 0
  topmost), `aapcs_assign()` allocates word by word for arguments longer than two words (fitting into the
  remaining registers, the rest onto the stack), and the address is computed once with `IR_DUP`/`IR_SWAP`
  and finally discarded with `IR_POP`. Structs of 5..8 bytes still follow the old two-word rule. **ARM only**;
  the other three backends make `irgen` report an error
  (`passing a N-byte structure through '...' is implemented for the arm target only`).
- **Composites passed through `...` are made even by *alignment*, and 8-byte align-4 composites may be
  split**: the AAPCS32 even condition for NCRN is the argument **type's 8-byte alignment**, not its size.
  Measurement on `arm-none-eabi-gcc 12.3` gives decisive evidence: `struct A8{long long v;}` (8 B/align 8)
  starts at r2:r3, `struct A4{int a,b;}` (8 B/align 4) starts at r1:r2 without rounding, `struct
  B8{double;int;}` (16 B/align 8) rounds, `struct B4{4×int}` (16 B/align 4) does not, and `_Complex float`
  (8 B/align 4) does not. `irgen` therefore sets **bit 16** in `wires[i]` to mean "this argument needs
  8-byte alignment" (the low 16 bits are still the byte count); a variadic `float` has already been promoted
  to `double`, so this is judged by 8 rather than by `float`'s 4. `aapcs_assign()` consumes the alignment
  array `aligns[]` shared by caller and callee, and rounding is decided only by it (without that array it
  falls back to the old `size == 8` semantics). An 8-byte align-4 composite **is split** when only one
  register remains (word 0 → that register, word 1 → the stack), not all-or-nothing: the caller uses
  `POP {r7}; POP {r<reg>}; PUSH {r7}` to lift word 0 off the stack top while word 1 stays there, and the
  block copy then moves only word 1 to the stack slot per `asplit[]`.
  `stdarg.h`'s `ark_va__take` therefore now uses **`_Alignof(type) >= 8`** to decide "does this slot sit at an
  8-aligned position" (the old code used `sizeof(type) == 8`, which skips an extra slot for a type like A4
  that is 8 B/align 4, shifting everything when mixed with a gcc callee). Interoperability is pinned by
  `tests/run_arm_abi_mix_tests.py`: arkcc and `arm-none-eabi-gcc` each hold one side, unicorn runs the same
  image, and 16 cases (`a8/a4/b4/b8` × odd/even within three words, the `a4_split` split, and `b8_hole`
  holes between registers and the stack) pass in both directions, with a `SELFCHECK` — a deliberately wrong
  expected value must fail, otherwise the harness is declared unable to see a difference. `_Complex` through
  `...` is still rejected (see the next item), so there are no cases for that family.
- **Complex values do not go through sret and may not pass through `...`**: a 16-byte `_Complex double` uses
  the return registers (ARM `r0-r3`, RV32I `a0-a3`), and sret is reserved for struct/union with size > 8;
  passing a complex value through `...` is an error at the call site, because `va_arg` can only walk
  consecutive argument words and the callee has no type information. The full matrix is in 4.10.
- **`_Complex` really can be trimmed now** (`ARKCC_FEATURE_COMPLEX=0`): in the earlier `+15 560 B` board
  delta, the machine backends' four-word value path was compiled in unconditionally and only one bit flag,
  `IR_AUX_COMPLEX`, marked it; that bit is now stitched per build — with the gate off, `IR_AUX_COMPLEX`
  expands to the constant `0`, so every `I->aux & IR_AUX_COMPLEX` folds to `if (0)` and the whole block,
  together with the `arm_cplx_*` static helpers it calls, is discarded. Likewise `ARK_IS_CX(t)` expands to
  the constant `0` with the gate off, folding the `kind == TYPE_COMPLEX` comparisons in the 1700-line
  `irgen_expr` and the 3500-line `codegen_arm` away, without inserting 40 `#if`s. The remaining value-driven
  paths (the complex constant pool, the complex return shape `cplx_ret`, complex global initial values,
  `eval_const_cexpr`, `irgen_try_complex_init`) are wrapped directly in `#if`. With the gate off the parser
  **hard-errors** on `_Complex` (`is not available in this build: it was configured out`), so "TYPE_COMPLEX
  cannot occur with the gate off" is closed, and the folded blocks were unreachable anyway.
  - Measured (H743 firmware, `ARKRTOS_TEST`, `-DARKCC_FEATURE_COMPLEX=0` through `OPTFLAGS`, all other
    compile options unchanged): `text 438 812 → 424 988` (**−13 824 B**, FLASH 84.13% → 81.49%),
    `data 2 260`/`bss 463 532` unchanged.
  - Host x86-64 (all four backends compiled): `text 556 740 → 535 484` (−21 256 B).
  - ARM target set (same `STM32_CFLAGS` as the firmware, per-file `-c` then summing `size`):
    `246 554 → 232 926` (−13 628 B); per target `backend_arm.o −8 664`, `irgen.o −4 264`, `sema.o −608`,
    `parser.o −92`.
  - The difference against the historical `+15 560 B` (about 1.7 KB) is the **shared double-precision path
    and constant serialisation** — they also serve `double`, so the gate cannot remove them — plus the
    wiring of the `init_is_complex` field and the runtime diagnostic added this round (see the next item,
    +88 B). This document does not describe "−13 824" as "−15 560".
  - **Behaviour change**: the run-time `-fno-complex` used to **ignore** the `_Complex` keyword, silently
    turning `double _Complex z` into `double z` (a wrong answer); it now reports
    `` `_Complex` is switched off by the run-time configuration (complex=0) ``. That +88 B is deliberately
    new this round.
  - The default is still **1** (host / cross / board alike). Flipping the default is a behaviour change that
    must be released together with the measured sizes, so only the switch is provided here and the default is
    not changed.
  - Gate: `tests/run_complex_gate.py --arkcc <full> --arkcc-off <trimmed>` pins five things at once — the
    full build accepts `_Complex`, the trimmed build rejects it **with a reason**, the trimmed build still
    accepts ordinary C, a source without `_Complex` assembles **byte-for-byte identically** in both builds,
    and `-fno-complex` errors rather than ignoring (plus a "self-check of the self-check": ordinary source
    must not contain the trimmed build's message).
- **At most 64 arguments per call**: each backend's argument table stops at 64 and the 65th used to be
  silently dropped; now `irgen` reports an error. ARM's total argument-word limit is 192 (beyond that the
  backend reports an error instead of truncating).

### Compatibility notes

### Verification boundaries

- **ARM execution semantics**: verified by `run_arm_exec_test.ps1` on
  `qemu-system-arm -machine mps2-an385` (compile → link → really run → semihosting exit code, two different
  payloads giving 8/3); what is **still unverified** is the layer "burn the on-board artefact back into
  Flash and jump to it" (no hardware). Details in 6.2.
- **x86-64 execution semantics verified**: 35 cases really run `main` on unicorn's 64-bit core and assert
  independently computed constants, see 6.3 and [X86_64_BACKEND.md](X86_64_BACKEND.md).
- **x86-64 execution semantics verified**: 39 single-file cases plus 3 two-object cases really run `main` on
  unicorn's 64-bit core and assert independently computed constants, see 6.3 and [X86_64_BACKEND.md](X86_64_BACKEND.md).
- **i386 execution semantics verified**: the same cases are compiled as 32-bit again and run on the 32-bit
  unicorn core; a wrong expected value fails the case and no SKIP remains. The four historical defects (float,
  64-bit arithmetic, large structs by value, local array subscript) were closed in v0.8.2 and `[symbol+disp]`
  in 0.8.7, see 6.3.
- **`__at` / `__global_reg` degrade to comments in the `c` backend**: both are ARM-specific placement
  semantics, so the C backend emits `__at(addr)` as a comment and merely parses `__global_reg` (a hint
  keyword) without changing the generated code. Use `-target arm` for them to take effect.

- Optimisation is a set of **optional passes that are all off by default** (`-O1` turns on `ir.constfold` / `ir.dce` / `ir.dce-cfg` / `ir.licm` / `ir.unroll` / `ir.inline` / `ir.const-global`; `--print-pipeline` shows which pass ran and why the others were skipped -- see 5.14 and the two vectorisation limits in 5.x). What is **not** done: a register allocator (the backends emit stack slots directly and never promote locals into registers), SSA / PHI construction (this IR is a stack machine with three-address ops, so a PHI node is not an object that exists here), and loop transformations in general (`--licm` only hoists computations out of a single-level loop with a straight-line body, and `--unroll` only fully expands a `for` with constant bounds, step 1 and a trip count within `ARK_UNROLL_MAX` = 8). For performance-sensitive code `__forceinline` is still the manual control.
- A few rare armcc builtins (the `__builtin_*` family) are not covered yet; use `__asm` inline assembly
  instead where needed.

---

## Appendix A: Internal data flow

```
source .c
   |
   v
+--------+      #include expansion, #define replacement, conditional compilation, trigraph replacement
| preproc|
+--------+
   |
   v
+--------+      characters -> tokens, line tracking
| lexer  |
+--------+
   |
   v
+--------+      recursive descent, builds the AST, all nodes allocated from the bump pool
| parser |
+--------+
   |
   v
+--------+      symbol table, type inference, redefinition/undefined detection
|  sema  |
+--------+
   |
   v
+--------+      AST -> stack-machine quadruple IR (target independent)
| irgen  |
+--------+
   |
   v
+--------+      optional: constant folding + dead code elimination + function inlining (src/opt.c)
|  opt   |
+--------+
   |
   v
+-----------+    choose CPU / Scatter / FPU / DWARF version
| backend.* |--- emit_asm  -> textual assembly / .gen.c
|           |--- assemble  -> 16/32-bit machine code (fully implemented for arm)
|           |--- link      -> BL relocation (arm)
+-----------+
   |
   v
.bin / .S / .gen.c / jump and execute directly (jump into the .ark_code section on the STM32)
```

---

## Appendix B: Glossary

| Term | Meaning |
| --- | --- |
| AST | Abstract Syntax Tree |
| IR | Intermediate Representation |
| Bump allocator | pointer-increment allocation, freed all at once, no fragmentation |
| Thumb-2 | the ARM 32-bit mixed-length instruction set, the main instruction set of Cortex-M3/M4/M7 |
| AAPCS | ARM Architecture Procedure Call Standard, the ARM calling convention |
| AXI SRAM | the 512 KB SRAM on the STM32H7 AXI bus, starting at `0x24000000` |
| Scatter file | the ARM Compiler linker script (`.sct`), defining the memory layout |
| TLS | Thread-Local Storage, corresponding to the `.tbss`/`.tdata` sections |
| DWARF | the standard debug information format, v2/v3 chosen by `--dwarf2`/`--dwarf3` |
| MSP | MCU Support Package, the hardware initialisation hooks of the STM32 HAL |
| FileEntry | this project's own minimal Flash file index entry (32 bytes) |
| APCS | ARM Procedure Call Standard, the earlier ARM calling convention |
| EDG | Edison Design Group, the vendor of the early armcc front end; `__EDG__` is the compatibility macro |

---

## Appendix C: Source and documentation encoding rules

To make collaboration across several operating systems and editors easy, this project adopts the following
conventions for file encoding:

### C.1 Documentation files

- All `docs/*.md` and `README.md` use **UTF-8** (without BOM).
- Documentation prose is written in Chinese, while code blocks and command-line examples stay as they are
  (English/ASCII).

### C.2 Source files

- All source files such as `src/**/*.c`, `src/**/*.h`, `include/*.h`, `port/**/*.c` use a
  **GB2312-compatible encoding**, i.e. **pure ASCII content**.
- Since pure ASCII is the common subset of GB2312 and UTF-8, this convention satisfies both kinds of editor
  view at once.
- **No non-ASCII byte may appear in source code** (including Chinese punctuation, full-width spaces, a UTF-8
  BOM, and leftover mojibake bytes).
- All source comments must be **pure English**. A tool check:

  ```powershell
  $files = Get-ChildItem -Recurse -Include *.c,*.h -Path src,include,port
  foreach ($f in $files) {
      $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
      foreach ($b in $bytes) { if ($b -gt 127) { Write-Host "Non-ASCII in $($f.FullName)"; break } }
  }
  ```

### C.3 Why it is specified this way

- The compiler itself, as the v0.8.0 self-hosting target, has to run in embedded environments such as the
  STM32, where the editors/terminals often do not support UTF-8; pure ASCII source guarantees readability
  and editability across platforms.
- Chinese documentation in UTF-8 is the norm for the Markdown ecosystem and for web rendering, so it
  displays correctly in GitHub, VS Code, Obsidian and similar tools.
- Keeping source comments in English avoids an editor mis-detecting the encoding, mangling the comments and
  then polluting merges, diffs, greps and other workflows.

---

## Appendix D: armcc5 toolchain and the MDK build in detail

This appendix explains in detail how to compile the arkCC sources on Windows with ARM Compiler 5 (armcc
5.06) into burnable STM32 firmware, and how to build the MDK project. The full tutorial is in
[docs/STM32_BUILD.md](STM32_BUILD.md).

### D.1 Toolchain preparation

| Tool | Location (default installation) | Purpose |
| --- | --- | --- |
| `armcc.exe` | `D:\Keil_v5\ARM\ARMCC\bin\` | compiling C sources |
| `armlink.exe` | same | linking |
| `fromelf.exe` | same | ELF → hex/bin conversion |
| `armasm.exe` | same | assembling the start-up file `startup_stm32h743xx.s` |

Confirm the armcc5 version:
```powershell
& "D:\Keil_v5\ARM\ARMCC\bin\armcc.exe" --version
# the output should contain "ARM Compiler 5.06 update 7 (build 960)"
```

If the tools are not on the system PATH, `build_stm32_armcc.ps1` probes the default paths above
automatically.

### D.2 One-command build

```powershell
cd "<ark-cc-repo-path>"
powershell -ExecutionPolicy Bypass -File build_stm32_armcc.ps1
```

What the script does:
1. compile the 16 core `.c` files (`src/*.c`)
2. compile the 2 ARM backend files (`src/backend/arm/backend_arm.c` + `src/backend/registry.c`)
3. compile the 2 STM32 port files (`port/stm32/platform_stm32.c` + `port/stm32/flash_fs_stm32.c`)
4. compile the 5 MDK user files (`mdk/STM32H743_ArkCC/User/*.c`)
5. assemble the start-up file (`Startup/startup_stm32h743xx.s`)
6. armlink does the link and fromelf produces the `.hex` / `.bin`

Output directory: `bootstrap_x86\armcc_objs\`

| File | Purpose |
| --- | --- |
| `arkcc_stm32.elf` | full ELF (with the symbol table, for debugging) |
| `arkcc_stm32.hex` | Intel HEX format (for ST-Link Utility) |
| `arkcc_stm32.bin` | raw binary (for openocd) |
| `*.map` | link map file (memory layout analysis) |

### D.3 Building the MDK project (uvprojx)

To use the Keil IDE instead of the script:

1. open `mdk/STM32H743_ArkCC/ArkCC.uvprojx`
2. Project → Options for Target:
   - **Device**: STM32H743VIT6
   - **Target**: ARM Compiler 5 (note: the default may be V5.06; you can switch in Keil → Components →
     Manage → Project Components)
   - **C/C++**: tick C99, add the macro `ARKCC_PROFILE=ARKCC_PROFILE_STM32_MIN`, and add
     `..\..\include;..\..\include\..\stdlib\include` to Include Paths
   - **Link**: point Scatter File at `Linker\STM32H743VITx_FLASH.sct`
3. Build → Build Target (F7)
4. Build → Download (F8) to flash it

### D.4 Common build errors

#### L6915E: The semihosting __user_initial_stackheap cannot reliably set up...

**Cause**: the armcc5 C library initialises heap/stack through semihosting by default, which conflicts with
scatter loading.

**Fix**: `system_stm32h7xx.c` already provides a `__user_initial_stackheap` redirection that points the C
library heap at `ark_heap_buffer` (AXI SRAM). Make sure that file takes part in the build and that it is
compiled with `--c99` rather than C90.

#### L6220E: Load region RW_AXI size exceeds limit

**Cause**: AXI SRAM (512 KB) overflow. The map file shows RW_AXI Size > 0x80000.

**Fix**: reduce the STM32-profile buffer sizes in
[include/arkcc_config.h](../include/arkcc_config.h):
- `ARK_POOL_SIZE` (default 64K)
- `PP_INC_BUF` × `PP_MAX_INC_DEPTH` (default 8K × 4 = 32K)
- `PP_BUF_SIZE` (default 32K)
- `ark_heap_buffer` ([User/main.c](../mdk/STM32H743_ArkCC/User/main.c), default 32K)

#### #268: declaration may not appear after executable statement

**Cause**: armcc5 defaults to C90 mode, which does not allow mixing declarations and statements.

**Fix**: `build_stm32_armcc.ps1` already passes `--c99`. When building in the Keil IDE, choose C99 under
Options → C/C++ → Language.

#### Undefined symbol arkcc_on_output

**Cause**: `flash_fs_stm32.c` calls `arkcc_on_output()` without a definition.

**Fix**: `flash_fs_stm32.c` already provides an `__attribute__((weak))` default implementation, and the user
can override it with a strong definition in `main.c`.

### D.5 .sct files and armlink

arkCC already implements **scatter-aware linking** (see [5.5](#55-scatter-description-files)):
- **armcc5 path**: arkCC itself does not take part in section placement; armlink places the sections from
  the `.sct` file;
- **self-hosted path** (arkCC running on the STM32, `-link` mode or single-file `-c`/`-o .bin`): `arm_link()`
  parses `.sct`/`.ld`, extracts flash_base/initial_sp, generates the 256-entry Cortex-M vector table, moves
  the code and adjusts the symbol/relocation offsets.

A typical `.sct` on the armcc5 path:

```text
LR_IROM1 0x08000000 0x00200000  {
  ER_IROM1 0x08000000 0x00200000 {        /* Flash: code + read-only data */
    *.o (RESET, +First)
    *(InRoot$$Sections)
    .ANY (+RO)
    .ANY (+XO)
  }
  RW_IRAM1 0x20000000 0x00020000 {        /* DTCM 128K: globals */
    .ANY (+RW +ZI)
  }
  RW_AXI 0x24000000 0x00080000 {          /* AXI SRAM 512K: large buffers */
    *(.ark_heap)
    *(.ark_code)
    *(.ark_buf)
  }
}
```

**Section-to-region mapping**:
- `.text` + `.rodata` → ER_IROM1 (Flash)
- `.data` + `.bss` → RW_IRAM1 (DTCM)
- `.ark_heap` + `.ark_code` + `.ark_buf` → RW_AXI (AXI SRAM)

arkCC marks section membership with `.section` directives when it generates assembly/objects; armlink routes
the contents to the right memory region based on those section names.

### D.6 Self-hosting verification: compiling an STM32 program on the STM32

Once the arkCC firmware is flashed, the target board reads `/app/main.c` from the W25Q Flash and compiles and
executes it in place. Verification steps:

1. prepare a test program, for example `/app/main.c`:
   ```c
   int main(void) {
       volatile int *led = (int *)0x48000014;  /* GPIOA ODR */
       *led = 1;  /* light the LED */
       return 42;
   }
   ```
2. use the host-side tool to write that `.c` into W25Q Flash (see [7.3](#73-burning-files-to-w25q)).
3. reset the STM32; the serial port should print:
   ```
   === Ark C Compiler on STM32H743 ===
   Compiling /app/main.c from W25Q...
   Exit code: 42
   ```
4. check whether the LED lights up.

---

For questions about this manual or the code, reading the sources one by one is welcome. By design no file
exceeds 1000 lines and the stages are independent, which makes "pick one module and read it on its own"
easy.

