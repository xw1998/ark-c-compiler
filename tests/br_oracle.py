"""Independent reconstruction of the S85 branch-to-the-next-label removal.

Nothing here shares code or constants with the compiler: it reads the `-S`
text, and for every `B .Lx` / `Bcc .Lx` decides whether the first thing
executed after the branch is that very label.  `tests/run_brclean_tests.py`
asserts that the switch-on text is exactly the switch-off text minus the
lines this module names.

Mirrored rules (docs/EXPR_MODEL.md S85.3):
  - the branch must have exactly one operand and it must be a local label
    that exists in the same function;
  - the search forward skips blank lines, comments, `.loc`/`.cfi_*` and the
    transparent directives, and collects every label it passes; the branch is
    removable when the target is one of them;
  - a real instruction, a data directive or an unknown directive stops the
    search;
  - a branch inside an IT block is never removable.
"""
import re

DATA = ('.word', '.byte', '.short', '.int', '.long', '.ascii', '.asciz',
        '.string', '.hword', '.quad', '.4byte', '.2byte', '.1byte', '.space',
        '.zero', '.fill')
THRU = ('.loc', '.cfi_', '.align', '.p2align', '.balign', '.thumb_func',
        '.global', '.globl', '.type', '.file', '.section', '.text', '.syntax',
        '.arch', '.fpu', '.eabi_attribute', '.code', '.thumb', '.arm',
        '.weak', '.equ', '.set', '.skip', '.ident', '.symver',
        '.bss', '.data', '.arkdata', '.arktext', '.ark_buf',
        '.init_array', '.fini_array')
MARK = '.arkdatasym'
COND = ('BNE', 'BEQ', 'BLS', 'BHI', 'BCC', 'BCS', 'BLO', 'BHS',
        'BMI', 'BPL', 'BGT', 'BGE', 'BLT', 'BLE', 'BVS', 'BVC')

INSN = re.compile(r'^([A-Za-z.][A-Za-z0-9.]*)\s*(.*)$')


def _it_count(mn):
    if not mn.startswith('IT'):
        return -1
    body = mn[2:]
    if any(ch not in 'IT' for ch in body):
        return -1
    return len(body)


def _regions(lines):
    """[(start, end)] line ranges of one function each, end exclusive."""
    out, start = [], None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if start is None and s.startswith('.type ') and '%function' in s:
            start = i
        elif start is not None and s.startswith('.size '):
            out.append((start, i + 1))
            start = None
    return out


def dead_lines(lines):
    """Line indices (0-based, whole file) the rule says are removable."""
    dead = []
    for b, e in _regions(lines):
        labels = set()
        for i in range(b, e):
            s = lines[i].strip()
            if s and s.endswith(':') and s[0] not in ';@':
                labels.add(s[:-1])
        itleft = 0
        for i in range(b, e):
            s = lines[i].strip()
            if not s or s[0] in ';@':
                continue
            if s.startswith('.'):
                continue
            if s.endswith(':'):
                continue
            m = INSN.match(s)
            if not m:
                continue
            mn, rest = m.group(1), m.group(2).strip()
            c = _it_count(mn)
            if c >= 0:
                itleft = c
                continue
            if itleft > 0:
                itleft -= 1
                continue
            if mn != 'B' and mn not in COND:
                continue
            ops = [x.strip() for x in rest.split(',')] if rest else []
            if len(ops) != 1 or not ops[0].startswith('.'):
                continue
            tgt = ops[0]
            if tgt not in labels:
                continue
            hit = False
            for j in range(i + 1, e):
                t = lines[j].strip()
                if not t or t[0] in ';@':
                    continue
                if t.endswith(':'):
                    if t[:-1] == tgt:
                        hit = True
                        break
                    continue
                if t.startswith('.'):
                    if t.startswith(MARK) or any(t.startswith(d) for d in THRU):
                        continue
                    break
                break
            if hit:
                dead.append(i)
    return dead


def apply(text):
    """(new_text, count) -- text with the removable lines dropped."""
    lines = text.split('\n')
    dead = set(dead_lines(lines))
    keep = [ln for i, ln in enumerate(lines) if i not in dead]
    return keep, len(dead)
