# Value form: a frame object whose address is taken keeps its frame (S144)

English | [中文](FRAMELEA.md)

> S144, **fixing a mis-sized frame**.  In one sentence: **S88 re-derives the
> value form's frame from the local accesses that are left, but `&a` -- and
> every aggregate whose address is passed on -- is an `RM_LEA`, not an
> `RM_LOAD`/`RM_STORE`.  `int a[2]` therefore measured as zero bytes, the frame
> collapsed to nothing, the object sat on top of the saved registers, and
> `POP {r4, pc}` restored `pc` from `a[1]`.**
>
> Where: `src/backend/arm/backend_arm.c`, the S88 footprint recomputation in
> `ark_rmemit_function()` (`if (valform) { ... }`)
> Gate: `tests/run_framelea_tests.py` (`make test-framelea`)
> No switch: this is a fix, not a feature -- a build without it is as wrong as
> before.

---

## 1. Reproducer

```c
int sum(int *p, int n) { int s = 0; int i; for (i = 0; i < n; i++) s += p[i]; return s; }
int main(void) { int a[2]; a[0] = 1; a[1] = 2; return sum(a, 2); }
```

Compiled with `-fopt-bot2` (the value form), `main` comes out as:

```asm
main:
    PUSH {r4, lr}
    ADD r0, sp, #0        @ address of a -- but no 8-byte frame is reserved
    MOV r1, #1
    STR r1, [r0]          @ writes a[0] = saved r4
    ADD r0, sp, #0
    MOV r1, #2
    STR r1, [r0, #4]      @ writes a[1] = saved lr
    ...
    POP {r4, pc}          @ pc restored from a[1] = 2
```

On the emulator that is `fetch from unmapped 0x00000002`: the sum is right (3),
the return address is not.  Only the value form is affected; the stack machine
computes its own frame and is correct.

## 2. Why S88

S88 gives the value form a frame that only covers the local cells that still
live in memory: the footprint is read off the stream itself, `RM_LOAD`/
`RM_STORE` carry the byte offset in `val`, and a cell with no access left needs
no bytes.  That rule is exact for scalars (a promoted scalar never touches
memory; an address-taken scalar keeps its LOAD/STORE), but **taking the address
of an aggregate produces no LOAD/STORE at all**: `IR_PUSH_ADDR` becomes
`RM_LEA`, which carries neither the object's name nor its size.  So `int a[2]`
at offset 0 "measured" zero bytes and the frame dropped to zero.

## 3. Fix

One precondition in front of S88's shrink: **if the stream contains any
`RM_LEA`, do not shrink** -- keep the `local_size` the stack machine asked for.

```c
if (r2->op == RM_LEA) { lea = 1; break; }
...
if (!lea && hi < local_size) local_size = hi;
```

Conservative but correct: a function with an `RM_LEA` keeps its old frame, a
function without one still gets S88's shrink.  No corpus unit (95 TUs) has an
escaping frame address in the value form -- which is why the bug lived this
long -- so the recommended pipeline's total does not move by a byte:
**7,172 instructions / 285,395 bytes**.

## 4. What the gate pins

`make test-framelea`, 7 checks:

1. **The reproducer reserves a frame** in the value form and under the full
   recommended pipeline (`SUB sp`/`ADD sp` in `main`), and returns 3 with
   status `returned` instead of faulting at 0x2;
2. **written through a pointer, read back by name**
   (`fill(a, 4); return a[0] + a[1];`) returns 9;
3. **the scalar shrink is not disabled outright**: `int t = n; t *= 3; return t + 1;`
   still returns 13;
4. **the corpus is unchanged**: the recommended pipeline still totals
   7,172 / 285,395.
