# A data-section base kept across calls in the value form (`-fopt-gbase`)

English | [中文](GBASE.md)

> S141. One line: **materialise this unit's `.data/.bss` base into a pool
> register the allocation did not use -- a callee-saved one when the function is
> not a leaf -- then reach the globals of that window by `[rB, #off]` instead of
> a fresh `MOVW`/`MOVT` pair each.**
>
> Where: `src/backend/arm/backend_arm.c` (inside `ark_rmemit_function()`, after
> allocation, before emission; `gbase_window_ok()` next to the data-window
> helpers)
> Gate: `tests/run_gbase_tests.py` (`make test-gbase`)
> Switch: `-fopt-gbase` / `-fno-opt-gbase`, INI `opt-gbase=` / `gbase=`
> Crop: `-DARKCC_FEATURE_OPT_GBASE=0` refuses the flag by name (`C3900U`)
> **Default OFF** (`enable_opt_gbase = 0`); turn it on explicitly.

---

## 1. Where it sits

After `rme_alloc()` has placed the values and before `rme_emit()` writes the
text, the value form (`-fopt-ssaemit` / `-fopt-bot2`) makes one decision from a
scan of the value list:

1. Recognise three kinds of access: `RM_LOADSYM` (read a global), `RM_STORE`
   with `r->name` (write a global), `RM_LEASYMBOL` (take a global's address;
   skip when `spill[dst] == -2`).
2. Accept only globals with `gvar_kind(name) == 1` (defined in this unit) **and**
   `addr_in_own_data(addr)` (inside this unit's `.data/.bss` window). External
   symbols, `__at` objects and custom sections have link-time offsets and stay
   out.
3. Guard with `gbase_window_ok()`: require `g_bss_sram_start == g_data_sram_end`
   (a scatter file may give `.bss` its own `+ZI` region, in which case `.data`
   and `.bss` are not contiguous and offsets stop being stable) and that the
   address really is in the own window.
4. Pick the window's **lowest** address as the base, so every offset is
   non-negative and as small as possible; cap offsets at 12 bits (<= 4095).
5. Profit rule: a first pass counts the reusable accesses `win` and the yield
   `gain` (`RM_LOADSYM`/`RM_STORE` count 2 each -- one `MOVW`/`MOVT` pair saved;
   `RM_LEASYMBOL` counts 0 -- under litpool, taking an address costs no
   instruction), subtract the two-instruction setup, and require
   `win >= 2 && gain >= 3`.
6. Take the first slot in `F.pool[]` (`{4,5,6,7,8,9,10,11,0,1}`) that is **> 3
   and not in the used mask**. No free slot (high register pressure) means no
   pass.

On a hit:

- after the prologue, one `MOVW`/`MOVT` (`emit_mov_addr32`; still a `.arkdata`
  relocation under `--reloc-data`) loads the base into that register;
- **the register's bit joins the prologue/epilogue mask** (`rme_used_mask_gb()`),
  so `rme_save_list()` naturally `PUSH`es and `POP`s it -- which is exactly what
  "kept across calls" means: the register is a callee-saved pool slot, and once
  it is in the save list, a callee returns with the value intact;
- emission changes three places: `RM_STORE` -> `STR rA, [rB, #off]`,
  `RM_LOADSYM` -> `LDR rD, [rB, #off]`, `RM_LEASYMBOL` -> `MOV rD, rB` (off==0)
  or `ADD rD, rB, #off`.

A single access whose offset exceeds 12 bits, or whose address is outside the
window, falls back to the original `MOVW`/`MOVT` path without disturbing the
rest.

## 2. Why it holds across calls

Pool slots above 3 (r4-r11) are callee-saved under AAPCS: a function pushes the
ones it uses and pops them on exit. The pass takes a pool slot the allocator did
**not** use, so:

- on entry the function pushes the old value and loads the base; inside the body
  the base never changes (no call can clobber it, because the save list already
  contains it and any callee saves and restores it);
- on exit the pop restores it.

The base is therefore valid for the whole function lifetime, **including after
any `BL`**. That is also why it only applies to `!F.leaf`: a leaf uses
`r0`-`r3`/`r12`, "across a call" does not exist, and loading a base would only
move the `MOVW`/`MOVT` from each access into the prologue without saving a
single instruction, so it never fires.

## 3. Why the yield is small (the honest part)

On the STM32 HAL corpus, peripheral access is dominated by **`RM_LOADIDX`**:
the peripheral base is loaded into a local pointer first, then reached as
`[rPtr, #off]`. Those accesses never emit `MOVW`/`MOVT` in the value form to
begin with and never go through a named global load, so this pass cannot see
them. What it can save is **named global** access, and the HAL has little of it.

Measured on 95 translation units (recommended pipeline + switch):

| | instructions | bytes |
| --- | --- | --- |
| off | 7,172 | 285,395 |
| on | 7,161 | 285,080 |
| net | **-11** | **-315** |

Only two units change, both large functions with denser named-global access:

| unit | off -> on (instructions) |
| --- | --- |
| `stm32f4xx_hal.c` | 223 -> 217 (-6) |
| `system_stm32f4xx.c` | 112 -> 107 (-5) |

Small but always positive, `OFF IS OFF` byte-identical. Following project
convention it ships default-off with its gate and the numbers written down;
whether to turn it on is the user's call, and code with dense named globals
pays off much more clearly.

## 4. What the gate pins

`make test-gbase`, 17 checks:

1. **OFF IS OFF**: the recommended pipeline and `+ -fno-opt-gbase` are
   byte-identical on all 95 units, total pinned at 7,172 / 285,395.
2. **IT FIRES, THE NET DOES NOT GROW**: with the switch the total is pinned at
   7,161 / 285,080, the changed set is exactly the two pinned units, each by its
   pinned amount, the other 93 units are byte-identical, and the net does not
   grow.
3. **Fixtures**:
   - `trigger`: `helper` is external and cannot inline, so `work` is not a leaf
     and touches four globals -> the `MOVW`/`MOVT` pairs go and the globals ride
     `[r5, #off]`; both arms return 19 on the emulator;
   - `leaf`: `helper` is `static` and inlines, so `work` is a leaf -> both arms
     byte-identical;
   - `far`: `char hole[4200]` pushes `high_v` past the 12-bit window -> the text
     carries both `[r5, #...]` (near) and `MOVW` (far, per-access fallback), and
     both arms return 11 on the emulator.
4. **CROPPED OUT, REFUSED**: a build with `-DARKCC_FEATURE_OPT_GBASE=0` refuses
   the flag by name (`C3900U`) and writes the same text as the full build when
   the flag is absent.

## 5. Relation to the other passes

- It decides **after** `rme_alloc()`, so it only takes slots the allocator left
  free; no free slot means no pass, and it never spills anything.
- It overlaps `-fopt-addrkeep` but at another level: addrkeep merges address
  **materialisations** inside a function, this one reuses **one base** across
  the whole function and changes the addressing shape. Both can be on together
  and neither rewrites the other's result (gate items 1 and 2 are pinned on the
  full recommended pipeline).
- Default off, so the recommended pipeline's output is unaffected.
