"""Independent reconstruction of the S96 bit-test fusion.

Nothing here shares code or constants with the compiler.  It reads the `-S`
text and, for every `AND rX, rY, #M` whose flags are consumed by a
`CMP rX, #C` / `BEQ|BNE .Lx` pair two instructions later, decides whether
`docs/EXPR_MODEL.md` S96 says the CMP may go and the AND may become `ANDS`.
`tests/run_bittest_tests.py` asserts that the switch-on text is exactly the
switch-off text rewritten by this module, nothing else.

Mirrored rules (docs/EXPR_MODEL.md 96.1):
  - `AND rX, rY, #M`, all three operands plain, rX and rY both <= r12, M a
    literal and non-zero;
  - the next real instruction is `CMP rX, #C` naming the same rX, and the one
    after it is a single-operand `BEQ` / `BNE` to a local label;
  - `C == 0` keeps the branch direction, `C == M` inverts it, anything else is
    left alone;
  - a multi-bit mask is left alone (Z alone cannot separate the values);
  - nothing inside an IT block is touched.

The rewrite is `ANDS rX, rY, #M` in place of the AND, the CMP line deleted and
the branch line re-emitted with the (possibly inverted) mnemonic.
"""
import re

DATA = ('.word', '.byte', '.short', '.int', '.long', '.ascii', '.asciz',
        '.string', '.hword', '.quad', '.4byte', '.2byte', '.1byte', '.space',
        '.zero', '.fill', '.syntax', '.cpu', '.fpu', '.eabi_attribute',
        '.arch', '.code', '.thumb', '.arm', '.section', '.text', '.data',
        '.bss', '.global', '.globl', '.file', '.ident', '.type_size')
THRU = ('.loc', '.cfi_', '.align', '.p2align', '.balign', '.thumb_func',
        '.global', '.globl', '.type', '.file', '.section', '.text', '.syntax',
        '.arch', '.fpu', '.eabi_attribute', '.code', '.thumb', '.arm',
        '.weak', '.equ', '.set', '.skip', '.ident', '.symver',
        '.bss', '.data', '.arkdata', '.arktext', '.ark_buf',
        '.init_array', '.fini_array')
LABEL = re.compile(r'^\.[A-Za-z0-9_.$]+:\s*$')
INSN = re.compile(r'^([A-Za-z][A-Za-z0-9.]*)\s*(.*)$')
REG = re.compile(r'^r(\d+)$')


def _imm(s):
    s = s.strip()
    if not s.startswith('#'):
        return None
    body = s[1:]
    try:
        if body[:2].lower() == '0x':
            return int(body[2:], 16)
        return int(body, 10)
    except ValueError:
        return None


def _reg(s):
    m = REG.match(s.strip())
    if not m:
        return None
    n = int(m.group(1))
    return n if n <= 12 else None


def _it_len(mn):
    if not mn.startswith('IT'):
        return -1
    body = mn[2:]
    if any(ch not in 'IT' for ch in body):
        return -1
    return len(body)


def _split(ln):
    """(mnemonic, [operands]) for an instruction line, else (None, [])."""
    s = ln.strip()
    if not s or s.startswith('@') or s.startswith(';'):
        return None, []
    m = INSN.match(s)
    if not m:
        return None, []
    mn = m.group(1)
    rest = m.group(2).strip()
    ops = [o.strip() for o in rest.split(',')] if rest else []
    return mn, ops


def _next_real(lines, i, end):
    """Index of the next instruction line, or -1 if a label/data stops us."""
    for j in range(i + 1, end):
        s = lines[j].strip()
        if not s or s.startswith('@') or s.startswith(';'):
            continue
        if LABEL.match(s):
            return -1
        if s.startswith('.'):
            word = s.split()[0]
            if word.startswith(THRU):
                continue
            return -1
        return j
    return -1


def apply(text):
    """Return (rewritten_lines, number_of_fusions)."""
    lines = text.split('\n')
    out = list(lines)
    deleted = set()
    n = 0
    start = None
    end = len(lines)
    # one function at a time: `.type X,%function` .. `.size X,`
    regions = []
    cur = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith('.type') and '%function' in s:
            cur = i
        elif cur is not None and s.startswith('.size'):
            regions.append((cur, i))
            cur = None
    itleft = 0
    for (start, end) in regions:
        itleft = 0
        i = start
        while i < end:
            mn, ops = _split(lines[i])
            if mn is None:
                i += 1
                continue
            ic = _it_len(mn)
            if ic >= 0:
                itleft = ic
                i += 1
                continue
            if itleft > 0:
                itleft -= 1
                i += 1
                continue
            if mn != 'AND' or len(ops) != 3:
                i += 1
                continue
            dx = _reg(ops[0])
            sy = _reg(ops[1])
            m = _imm(ops[2])
            if dx is None or sy is None or m in (None, 0):
                i += 1
                continue
            j = _next_real(lines, i, end)
            if j < 0:
                i += 1
                continue
            cmn, cops = _split(lines[j])
            if cmn != 'CMP' or len(cops) != 2:
                i += 1
                continue
            if _reg(cops[0]) != dx:
                i += 1
                continue
            c = _imm(cops[1])
            if c is None:
                i += 1
                continue
            k = _next_real(lines, j, end)
            if k < 0:
                i += 1
                continue
            bmn, bops = _split(lines[k])
            if len(bops) != 1 or bmn not in ('BEQ', 'BNE'):
                i += 1
                continue
            if m & (m - 1):
                i += 1
                continue
            if c == 0:
                newmn = bmn
            elif c == m:
                newmn = 'BNE' if bmn == 'BEQ' else 'BEQ'
            else:
                i += 1
                continue
            out[i] = '    ANDS %s, %s, %s' % (ops[0], ops[1], ops[2])
            deleted.add(j)
            out[k] = '    %s %s' % (newmn, bops[0])
            n += 1
            i = k + 1
    kept = [ln for idx, ln in enumerate(out) if idx not in deleted]
    return kept, n
