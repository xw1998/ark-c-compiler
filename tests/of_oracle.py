"""Independent rebuild of the -fopt-stackframe orphan-frame delete set (S86).

Rule, read off the final text alone:

  A function region (a `.type NAME, %function` line up to the following
  `.size NAME,` line) whose instructions mention `sp` ONLY in

      - one `SUB sp, sp, #N`                                   and
      - one or more `ADD sp, sp, #N` with the same N

  has an orphan frame: the `SUB` takes a frame nothing addresses any more and
  every `ADD` gives it back.  Delete all of them.

Extra conditions, in the same "rather refuse than miscompile" spirit as the
compiler: N > 0, N % 4 == 0, and N % 8 == 0 when the region contains BL/BLX
(so that sp stays 8-byte aligned at every call).  Any other operand that
mentions sp -- an addressing mode `[sp, #k]`, `MOV rX, sp`, `ADD rX, sp, #k`,
a second `SUB sp`, a differing amount -- disqualifies the whole region.
"""
import re

SPINS = re.compile(r'^(SUB|ADD)\s+sp\s*,\s*sp\s*,\s*#(\d+)$')


def _clean(raw):
    s = raw.split('@')[0].strip()
    if not s:
        return None
    if s.endswith(':'):
        return s
    if s[0] in '.#;':
        return s
    return s


def _mentions_sp(t):
    for tok in re.findall(r'[A-Za-z][A-Za-z0-9_]*', t):
        if tok == 'sp':
            return True
    return False


def _regions(lines):
    """[(start, end, [insn line indexes])] for every function in the text."""
    out = []
    i, n = 0, len(lines)
    while i < n:
        s = lines[i].strip()
        m = re.match(r'^\.type\s+(\S+),\s*%function', s)
        if not m:
            i += 1
            continue
        name = m.group(1)
        j = i + 1
        body = []
        while j < n:
            t = lines[j].strip()
            if t.startswith('.size %s,' % name):
                break
            c = _clean(lines[j])
            if c and not c.endswith(':') and not c.startswith('.') and c[0] != ';':
                body.append(j)
            j += 1
        out.append((i, j, body))
        i = j
    return out


def analyze(lines):
    """Return {line index: None} for every line the rule deletes."""
    ds = {}
    for _a, _b, body in _regions(lines):
        sub_at = None
        sub_amt = None
        adds = []
        add_amt = None
        ok = True
        has_bl = False
        for i in body:
            t = _clean(lines[i])
            m = SPINS.match(t)
            if m:
                if m.group(1) == 'SUB':
                    if sub_at is not None:
                        ok = False
                        break
                    sub_at = i
                    sub_amt = int(m.group(2))
                else:
                    v = int(m.group(2))
                    if add_amt is None:
                        add_amt = v
                    elif v != add_amt:
                        ok = False
                        break
                    adds.append(i)
                continue
            if re.match(r'^(BL|BLX)\s', t):
                has_bl = True
            if _mentions_sp(t):
                ok = False
                break
        if not ok or sub_at is None or not adds:
            continue
        if sub_amt is None or add_amt != sub_amt:
            continue
        if sub_amt <= 0 or sub_amt % 4:
            continue
        if has_bl and sub_amt % 8:
            continue
        ds[sub_at] = None
        for i in adds:
            ds[i] = None
    return ds


def apply(text):
    lines = text.split('\n')
    ds = analyze(lines)
    out = []
    n = 0
    for i, ln in enumerate(lines):
        if i in ds:
            n += 1
            continue
        out.append(ln)
    return out, n


if __name__ == '__main__':
    import sys
    total = 0
    for p in sys.argv[1:]:
        with open(p, encoding='utf-8', errors='replace') as fh:
            _, n = apply(fh.read())
        total += n
        print('%4d %s' % (n, p))
    print('total %d' % total)
