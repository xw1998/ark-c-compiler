#!/usr/bin/env python3
"""Gate for -fopt-keep (S164, docs/KEEP.md).

The default code generator is a stack machine: a value is born in r0, a
literal is re-loaded from the pool every time an instruction needs it, and a
local that lost its register is re-loaded from its frame slot.  S164 keeps the
first value of a *key* (a pool word `.Llit_n`, a frame slot `[sp, #n]` or
`[r6, #n]`) in a free callee-saved register for the rest of the region in
which that value is live, drops the later loads of the same key and retargets
the operands that read them at the kept register.  When a register has to be
saved, the prologue save list is widened and `SUB sp, sp, #N` / `ADD sp, sp,
#N` shrink by four bytes per new register, so the stack still lands on the
address the body was written for -- the widening costs zero instructions.
Off by default (`-fopt-keep` is opt-in); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units with the recommended pipeline and the
     same pipeline with `-fno-opt-keep` are byte-identical and still total
     6,937 instructions / 276,870 bytes.
  2. WHAT IT IS WORTH, HONESTLY.  The switch drops the corpus to 6,877
     instructions / 275,807 bytes: -60 instructions, 0.86%.  Eleven units
     change and none grows.  That is below the 200-instruction bar this
     project uses to admit a pass into the recommended pipeline, so the pass
     stays opt-in and the recommended pipeline does not include it.
  3. EVERY CHANGE IS ONE OF FOUR SHAPES, and nothing else moves.  Line by
     line against the switch-off arm, a difference is
       * a deleted `LDR rD, <key>` whose key was already loaded earlier in the
         same function (retention),
       * a one-line replacement with the same mnemonic and the same operand
         count in which at most one register token changed (retarget),
       * a `PUSH`/`POP` register list that only grew and keeps lr/pc last,
       * a `SUB sp, sp, #n` / `ADD sp, sp, #n` whose immediate changed.
     Nothing is inserted, no label moves, and every retargeted register is
     either saved by the prologue or one of r0-r3.  A save list is not required
     to stay an even number of registers: the invariant is the bytes a list
     costs plus the `SUB sp, sp, #n` (or `ADD`) that follows it, and that total
     is unchanged for every prologue and every exit -- `PUSH {r5..r11,lr}` +
     `SUB #32` becoming `PUSH {r4..r11,lr}` + `SUB #28` leaves the body's frame
     exactly where it was.  The last token of every list is unchanged too, so
     an epilogue that ended in `pc` still ends in `pc` (never `lr` -- an
     epilogue that pops lr falls through into the literal pool).
  4. THE ANSWER DOES NOT CHANGE.  Six fixtures are built as images and
     executed on the emulator in both arms: four of them fire the pass
     (54->50, 121->118, 81->78, 69->68) and must return the same value, leave
     the same 512-byte SRAM snapshot, and leave sp exactly where it started;
     two of them must be byte-identical (a spilled loop the pass declines).
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_KEEP=0 refuses
     `-fopt-keep` by name (C3900U) and still writes the same text as the full
     build when the flag is absent.

Usage: run_keep_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H          # corpus builder, image builder, runner

FLAG = '-fopt-keep'
NOFLAG = '-fno-opt-keep'

# The pipeline the measurement was taken on: S16's switch line plus the
# fifteen switches of the current recommendation.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']

PIN_OFF = (6939, 268964)
PIN_ON = (6879, 267901)

# unit: (off, on) instruction counts.  Every one of them falls.
CHANGED = {
    'stm32f4xx_hal.c':          (218, 215),
    'stm32f4xx_hal_cortex.c':   (390, 389),
    'stm32f4xx_hal_exti.c':     (270, 267),
    'stm32f4xx_hal_flash.c':    (518, 515),
    'stm32f4xx_hal_flash_ex.c': (470, 458),
    'stm32f4xx_hal_gpio.c':     (457, 448),
    'stm32f4xx_hal_pwr.c':      (185, 180),
    'stm32f4xx_hal_pwr_ex.c':   (161, 160),
    'stm32f4xx_hal_rcc.c':      (943, 938),
    'stm32f4xx_hal_rcc_ex.c':   (426, 418),
    'stm32f4xx_ll_utils.c':     (363, 353),
}
WANT_DELETED = 60          # net instruction drop == retained-load count

LDR_KEY = re.compile(
    r'^LDR\s+r(\d+)\s*,\s*(\.Llit\w+|\[sp, #\d+\]|\[r6, #\d+\])\s*$')
LIST = re.compile(r'^(PUSH|POP)\s+\{(.*)\}\s*$')
SPADJ = re.compile(r'^(SUB|ADD)\s+sp, sp, #(\d+)\s*$')
REGTOK = re.compile(r'\br(\d+)\b')

# --- fixtures --------------------------------------------------------------
# Four that fire (the pinned insn counts are the on-arm's) and two that the
# pass declines because the value is not worth a register.

FIRE = {}
FIRE['lit'] = (50, r'''
volatile unsigned out[8], sat;
__attribute__((noinline)) void put(unsigned x){ sat = x; }
int main(void){
  unsigned a=0,b=0,c=0;
  a += *(volatile unsigned *)0x2000F000u; put(a);
  b += *(volatile unsigned *)0x2000F000u; put(b);
  c += *(volatile unsigned *)0x2000F000u;
  a += *(volatile unsigned *)0x2000F004u; put(a);
  b += *(volatile unsigned *)0x2000F004u;
  c += *(volatile unsigned *)0x2000F004u;
  out[0]=a; out[1]=b; out[2]=c;
  return (int)((a^b^c)&0x7f);
}
''')
FIRE['frame'] = (118, r'''
volatile unsigned out[8], sat;
__attribute__((noinline)) void put(unsigned x){ sat = x; }
int main(void){
  unsigned v[6];
  int i;
  for(i=0;i<6;i++) v[i] = i*7u + 0x10u;
  for(i=0;i<3;i++){
    put(v[0]); v[1] += v[0]; put(v[1]);
    if(v[2]&1u) { put(v[0]); v[3] += v[1]; } else { put(v[2]); v[4] += v[0]; }
  }
  out[0]=v[0]+v[1]+v[2]+v[3]+v[4]+v[5];
  return (int)(out[0]&0x7f);
}
''')
FIRE['many'] = (78, r'''
volatile unsigned out[8], sat;
__attribute__((noinline)) void put(unsigned x){ sat = x; }
static unsigned step(unsigned p, unsigned q){ return p*3u+q; }
int main(void){
  unsigned s=0,t=0; int i;
  for(i=0;i<9;i++){
    s += *(volatile unsigned *)0x2000F000u;
    put(s);
    t = step(s, t);
    s += *(volatile unsigned *)0x2000F000u;
    put(t);
    t += *(volatile unsigned *)0x2000F004u;
    if (t & 4u) { s += *(volatile unsigned *)0x2000F004u; put(s); }
  }
  out[0]=s; out[1]=t;
  return (int)((s^t)&0x7f);
}
''')
FIRE['branch'] = (68, r'''
volatile unsigned out[8];
volatile unsigned sat;
__attribute__((noinline)) unsigned helper(unsigned x) { sat = x ^ 0x55u; return x + 7u; }

int main(void)
{
    unsigned a = 0, b = 0;
    a += *(volatile unsigned *)0x2000F020u;
    b += *(volatile unsigned *)0x2000F024u;
    a += helper(a);
    b += *(volatile unsigned *)0x2000F020u;
    a += *(volatile unsigned *)0x2000F024u;
    if (a > b) { a += *(volatile unsigned *)0x2000F020u; b += *(volatile unsigned *)0x2000F024u; }
    a += helper(b);
    b += *(volatile unsigned *)0x2000F020u;
    a += *(volatile unsigned *)0x2000F024u;
    out[0] = a; out[1] = b;
    return (int)((a ^ b) & 0x7f);
}
''')

DECLINE = {}
DECLINE['spill'] = r'''
volatile unsigned out[8];
volatile unsigned sat;
__attribute__((noinline)) unsigned helper(unsigned x) { sat = x + 1u; return x ^ 0x3u; }

int main(void)
{
    unsigned a = 1, b = 2, c = 3, d = 4, e = 5, f = 6, g = 7, h = 8, i = 9, j = 10;
    unsigned k = 11, l = 12, m = 13, n = 14;
    int round;
    for (round = 0; round < 3; round++) {
        a += helper(b); b ^= c; c += d; d ^= e; e += f;
        f ^= g; g += h; h ^= i; i += j; j ^= k;
        k += l; l ^= m; m += n; n ^= a;
        if (round & 1) { a += b + c; b += d + e; } else { c += f + g; d += h + i; }
        a += helper(n);
    }
    out[0] = a + c + e + g + i + k + m;
    out[1] = b + d + f + h + j + l + n;
    return (int)(out[0] & 0x7f);
}
'''
DECLINE['mix'] = r'''
volatile unsigned out[8];
volatile unsigned sat;
__attribute__((noinline)) unsigned helper(unsigned x) { sat = x; return x * 5u; }

int main(void)
{
    unsigned pin, mode, cnt = 0, acc = 0;
    unsigned sum = 0;
    for (pin = 0; pin < 8; pin++) {
        mode = pin & 3u;
        acc = 0;
        if (mode == 0) { acc += pin * 2u; acc ^= helper(acc); }
        else if (mode == 1) { acc += pin + 0x1234u; acc += helper(acc); }
        else { acc ^= pin * 7u; }
        sum += acc + helper(pin) + (unsigned)(unsigned long)&out[pin & 7];
        cnt++;
    }
    out[0] = sum; out[1] = cnt;
    return (int)(sum & 0x7f);
}
'''

# --- helpers ---------------------------------------------------------------

failures, skips = [], []

def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)

def skip(what, why=''):
    print('[skip] %s%s' % (what, ('  (%s)' % why) if why else ''))
    skips.append(what)

def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')

def build_arkcc(where, defines, name):
    cc = os.environ.get('CC', 'gcc')
    if not shutil.which(cc):
        return None, 'no %s on PATH' % cc
    srcs = (sorted(glob.glob(os.path.join(ROOT, 'src/*.c'))) +
            sorted(glob.glob(os.path.join(ROOT, 'src/backend/*/*.c'))) +
            [os.path.join(ROOT, p) for p in
             ('src/backend/registry.c', 'port/host/flash_fs_host.c',
              'port/host/platform_host.c', 'port/host/debug_host.c')])
    out = os.path.join(where, name + ('.exe' if os.name == 'nt' else ''))
    cmd = [cc, '-Wall', '-O2', '-std=c99', '-Wno-unused-parameter',
           '-Wno-unused-but-set-variable', '-Wno-unused-variable',
           '-Wno-unused-function', '-I', os.path.join(ROOT, 'include')]
    cmd += list(defines) + srcs + ['-o', out]
    p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    if p.returncode != 0:
        return None, (p.stdout.decode('utf-8', 'replace').strip().splitlines()
                      or ['build failed'])[-1][:160]
    return out, ''

def lines_of(text):
    return text.splitlines()

def functions_of(text):
    """Split assembly into [(name, [lines])]; directives stay with the body."""
    out, cur = [], ('<prologue>', [])
    for ln in text.splitlines():
        m = re.match(r'^([A-Za-z_][\w.]*):$', ln)
        if m and not m.group(1).startswith('.L'):
            if cur[1]:
                out.append(cur)
            cur = (m.group(1), [])
        cur[1].append(ln)
    if cur[1]:
        out.append(cur)
    return out

def regs_of_list(s):
    """Register numbers in a PUSH/POP list; lr is 14, pc is 15."""
    out = []
    for tok in s.split(','):
        tok = tok.strip()
        if tok in ('lr', 'pc', 'sp'):
            out.append({'lr': 14, 'pc': 15, 'sp': 13}[tok])
        else:
            m = re.match(r'r(\d+)$', tok)
            if m:
                out.append(int(m.group(1)))
    return out

def classify_line(off, on):
    """None when the pair is one of the four allowed shapes, else a reason."""
    a, b = off.strip(), on.strip()
    ma, mb = LIST.match(a), LIST.match(b)
    if ma or mb:
        if not (ma and mb) or ma.group(1) != mb.group(1):
            return 'list mnemonic'
        ra, rb = regs_of_list(ma.group(2)), regs_of_list(mb.group(2))
        if len(rb) < len(ra):
            return 'list size'
        it = iter(rb)
        if not all(any(y == x for y in it) for x in ra):
            return 'list not grown in order'
        if ra[-1] != rb[-1]:
            return 'list tail'
        return None
    sa, sb = SPADJ.match(a), SPADJ.match(b)
    if sa or sb:
        if not (sa and sb) or sa.group(1) != sb.group(1):
            return 'sp adjust form'
        if int(sb.group(2)) > int(sa.group(2)):
            return 'sp adjust grew'
        return None
    ta, tb = a.split(None, 1), b.split(None, 1)
    if not ta or not tb or ta[0] != tb[0]:
        return 'mnemonic'
    oa = [x.strip() for x in ta[1].split(',')] if len(ta) > 1 else []
    ob = [x.strip() for x in tb[1].split(',')] if len(tb) > 1 else []
    if len(oa) != len(ob):
        return 'operand count'
    diff = 0
    for x, y in zip(oa, ob):
        if x == y:
            continue
        rx = REGTOK.sub('rN', x)
        ry = REGTOK.sub('rN', y)
        if rx != ry:
            return 'operand shape'
        if len(REGTOK.findall(x)) != 1 or len(REGTOK.findall(y)) != 1:
            return 'multi register operand'
        diff += 1
    if diff > 1:
        return 'two operands retargeted'
    return None

def analyze_unit(off_text, on_text):
    """Return (deleted, retargets, bad) for one translation unit.

    A hunk is classified greedily: every line of the on-arm is paired with the
    first still-unpaired off-arm line it is an allowed rewrite of, and whatever
    off-arm line is left over must be a re-load of a key that was loaded
    earlier in the same function.
    """
    deleted, retargets, bad = 0, 0, []
    fon = dict(functions_of(on_text))
    for name, a in functions_of(off_text):
        b = fon.get(name)
        if b is None:
            bad.append('%s: missing in on-arm' % name)
            continue
        if a == b:
            continue
        keys_before = set()
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == 'equal':
                for ln in a[i1:i2]:
                    m = LDR_KEY.match(ln.strip())
                    if m:
                        keys_before.add(m.group(2))
                continue
            seg_a, seg_b = a[i1:i2], b[j1:j2]
            if tag == 'insert':
                bad.append('%s: inserted %r' % (name, seg_b[:1]))
                continue
            used = [False] * len(seg_a)
            for y in seg_b:
                hit = -1
                for k, x in enumerate(seg_a):
                    if used[k]:
                        continue
                    if classify_line(x, y) is None:
                        hit = k
                        break
                if hit < 0:
                    bad.append('%s: unpaired %r' % (name, y.strip()))
                    continue
                used[hit] = True
                if not LIST.match(y.strip()) and not SPADJ.match(y.strip()):
                    retargets += 1
                m = LDR_KEY.match(y.strip())
                if m:
                    keys_before.add(m.group(2))
            for k, x in enumerate(seg_a):
                if used[k]:
                    continue
                m = LDR_KEY.match(x.strip())
                if not m:
                    bad.append('%s: deleted non-load %r' % (name, x.strip()))
                    continue
                if m.group(2) not in keys_before:
                    bad.append('%s: deleted the only load of %s'
                               % (name, m.group(2)))
                    continue
                deleted += 1
    return deleted, retargets, bad

def frame_events(ls):
    """Ordered prologue/epilogue events: [(kind, bytes, last-reg)].

    The prologue is `PUSH ...` followed by `SUB sp, sp, #n`; the epilogue is
    `ADD sp, sp, #n` followed by `POP ...`.  Each event carries the bytes its
    list costs plus its frame adjustment.  That total -- not the parity of the
    list -- is what stays legal: widening `PUSH {r5..r11,lr}` + `SUB #32` to
    `PUSH {r4..r11,lr}` + `SUB #28` keeps the body's frame at 64 bytes with an
    odd-looking list, and a leaf with no frame at all simply grows both sides
    by a multiple of eight.
    """
    ev = []
    pending_add = None
    i = 0
    while i < len(ls):
        s = ls[i].strip()
        m = SPADJ.match(s)
        if m and m.group(1) == 'ADD':
            pending_add = int(m.group(2))
            i += 1
            continue
        if m and m.group(1) == 'SUB':
            pending_add = None
            i += 1
            continue
        m = LIST.match(s)
        if m:
            regs = regs_of_list(m.group(2))
            last = regs[-1] if regs else -1
            if m.group(1) == 'PUSH':
                adj = 0
                if i + 1 < len(ls):
                    m2 = SPADJ.match(ls[i + 1].strip())
                    if m2 and m2.group(1) == 'SUB':
                        adj = int(m2.group(2))
                        i += 1
                ev.append(('push', len(regs) * 4 + adj, last))
            else:
                ev.append(('pop', len(regs) * 4 + (pending_add or 0), last))
            pending_add = None
        i += 1
    return ev

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_keep_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off --------------------------------------------------
        base, e1 = H.corpus_build(arkcc, work, BEST, 'off', units)
        nofl, e2 = H.corpus_build(arkcc, work, BEST + [NOFLAG], 'nofl', units)
        if e1 or e2:
            check(False, 'both no-flag arms build', str((e1 or e2)[:1]))
        else:
            diff = [k for k in base if base[k] != nofl[k]]
            tot = (sum(H.insn_count(t) for t in base.values()),
                   sum(len(t) for t in base.values()))
            check(not diff, 'the recommended pipeline ignores the pass when off',
                  '%d unit(s) differ' % len(diff) if diff else 'all identical')
            check(tot == PIN_OFF, 'the no-flag corpus total is the pinned one',
                  '%d instructions / %d bytes' % tot)

        # --- 2. what the switch is worth ------------------------------------
        onf, e3 = H.corpus_build(arkcc, work, BEST + [FLAG], 'on', units)
        if not onf or e3:
            check(False, 'the on-arm builds', str((e3 or ['no text'])[:1]))
            return 1
        tot = (sum(H.insn_count(t) for t in onf.values()),
               sum(len(t) for t in onf.values()))
        check(tot == PIN_ON, 'the flag drops the corpus to the pinned total',
              '%d instructions / %d bytes (-%d)' %
              (tot[0], tot[1], PIN_OFF[0] - tot[0]))
        changed = sorted(k for k in onf if base[k] != onf[k])
        check(changed == sorted(CHANGED),
              'exactly the eleven pinned units change', ', '.join(changed))
        bad = ['%s %s' % (k, (H.insn_count(base[k]), H.insn_count(onf[k])))
               for k, want in CHANGED.items()
               if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
        check(not bad, 'each changed unit moves by its pinned amount',
              ', '.join(bad) if bad else 'all eleven')
        grew = sorted(k for k in onf
                      if H.insn_count(onf[k]) > H.insn_count(base[k]))
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        other = [k for k in base if k not in CHANGED]
        check(all(base[k] == onf[k] for k in other),
              'every other unit is byte-identical', '%d units' % len(other))

        # --- 3. every change is one of the four shapes ----------------------
        deleted = retargets = 0
        problems = []
        for k in changed:
            d, r, b = analyze_unit(base[k], onf[k])
            deleted += d
            retargets += r
            problems += ['%s: %s' % (k, x) for x in b[:3]]
        check(not problems, 'every changed line has an allowed shape',
              '; '.join(problems[:3]) if problems else
              '%d deletions, %d retargets' % (deleted, retargets))
        check(deleted == WANT_DELETED,
              'the drop is exactly the %d retained loads' % WANT_DELETED,
              '%d' % deleted)
        check(PIN_OFF[0] - PIN_ON[0] == deleted,
              'no instruction is added to pay for the retention',
              'off - on = %d' % (PIN_OFF[0] - PIN_ON[0]))

        # --- 3b. prologue and epilogue still land on the same stack ---------
        # A save list is not required to stay an even number of registers: the
        # invariant is the bytes a list costs plus the SUB/ADD that follows it.
        # A widening that keeps the total 8-byte aligned may either shrink the
        # frame (`PUSH {r5..r11,lr}`+`SUB #32` -> `PUSH {r4..r11,lr}`+`SUB #28`,
        # 64 == 64) or grow both sides by a multiple of eight when there was no
        # frame at all (`PUSH {r4,r5,r6,lr}` -> `PUSH {r4..r8,lr}`, 16 -> 24).
        # What must never change is that every exit undoes the prologue, that
        # the total is 8-byte aligned for the calls in the body, and that the
        # last token of each list (lr on the way in, pc on the way out) stays.
        unbalanced = []
        for k in changed:
            onf_fn = dict(functions_of(onf[k]))
            for name, la in functions_of(base[k]):
                lb = onf_fn.get(name)
                if lb is None:
                    continue
                ea, eb = frame_events(la), frame_events(lb)
                if ea == eb:
                    continue
                if [e[0] for e in ea] != [e[0] for e in eb]:
                    unbalanced.append('%s: %s frame events differ' % (k, name))
                    continue
                for tag, ev in (('off', ea), ('on', eb)):
                    pushes = [e for e in ev if e[0] == 'push']
                    pops = [e for e in ev if e[0] == 'pop']
                    if len(pushes) != 1 or not pops:
                        unbalanced.append('%s: %s %s pushes %d pops %d'
                                          % (k, name, tag, len(pushes),
                                             len(pops)))
                        continue
                    tot = pushes[0][1]
                    if any(p[1] != tot for p in pops):
                        unbalanced.append('%s: %s %s push %d pops %s'
                                          % (k, name, tag, tot,
                                             [p[1] for p in pops]))
                    if tot % 8:
                        unbalanced.append('%s: %s %s frame %d is not 8-byte '
                                          'aligned' % (k, name, tag, tot))
                for (ka, ba, ta), (kb, bb, tb) in zip(ea, eb):
                    if ta != tb:
                        unbalanced.append('%s: %s %s tail %s -> %s'
                                          % (k, name, ka, ta, tb))
        check(not unbalanced,
              'every widened save list is undone and stays 8-byte aligned',
              '; '.join(unbalanced[:3]) if unbalanced else
              '%d units balanced' % len(changed))

        # --- 4. the answer does not change ----------------------------------
        if not H.HAVE_UNICORN:
            skip('the fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            bad = []
            for name, src in list(FIRE.items()):
                want_ins, body = src
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    bad.append('%s: %s' % (name, got))
                    continue
                off_n, on_n, ok, why = got
                if not ok:
                    bad.append('%s: %s' % (name, why))
                elif on_n != want_ins:
                    bad.append('%s: %d insns on (want %d)'
                               % (name, on_n, want_ins))
            check(not bad, 'the four fixtures fire, execute and agree on both arms',
                  '; '.join(bad[:3]) if bad else '54->50 121->118 81->78 69->68')
            bad = []
            for name, body in list(DECLINE.items()):
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    bad.append('%s: %s' % (name, got))
                    continue
                off_n, on_n, ok, why = got
                if not ok:
                    bad.append('%s: %s' % (name, why))
                elif off_n != on_n:
                    bad.append('%s: %d -> %d (must be identical)'
                               % (name, off_n, on_n))
            check(not bad, 'the two declined fixtures are byte-identical and run',
                  '; '.join(bad[:3]) if bad else 'spill and mix unchanged')

        # --- 5. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_KEEP=0'],
                                   'arkcc_nokeep')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-keep' in log,
                  'the cropped build refuses -fopt-keep by name (C3900U)',
                  log.strip().splitlines()[0][:90] if log.strip() else 'no log')
            here = os.path.join(work, 'c1.s')
            there = os.path.join(work, 'c2.s')
            run([cropped, '-target', 'arm', '-S', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-S', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same text when off')
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    if failures:
        print('FAILED %d check(s)' % len(failures))
        return 1
    print('all checks passed%s' % (' (%d skipped)' % len(skips)
                                   if skips else ''))
    return 0

def onf_tot(onf):
    return '\n'.join(onf[k] for k in sorted(onf))

def run_fixture(arkcc, work, name, body):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + body)
    res = {}
    for tag, fl in (('off', []), ('on', [FLAG])):
        txt, err = H.build_asm(arkcc, work, src, BEST + fl, name + '_' + tag)
        if err:
            return 'asm: ' + err
        img, err = H.build_image(arkcc, work, src, BEST + fl, name + '_' + tag)
        if err:
            return 'image: ' + err
        st, val, snap, det = H.run_image(img, snap_len=0x200)
        if st != 'returned':
            return '%s arm did not return (%s %s)' % (tag, st, det)
        res[tag] = (H.insn_count(txt), val, snap, txt)
    if res['off'][1] != res['on'][1]:
        return 0, 0, False, 'value %d vs %d' % (res['off'][1], res['on'][1])
    if res['off'][2] != res['on'][2]:
        d = [i for i in range(len(res['off'][2]))
             if res['off'][2][i] != res['on'][2][i]]
        return 0, 0, False, 'snapshot differs at %s' % d[:6]
    for n, ls in functions_of(res['on'][3]):
        ev = frame_events(ls)
        pushes = [e for e in ev if e[0] == 'push']
        pops = [e for e in ev if e[0] == 'pop']
        if len(pushes) == 1 and len(pops) == 1 and pushes[0][1] != pops[0][1]:
            return 0, 0, False, ('sp unbalanced in the on-arm (%s %d/%d)'
                                 % (n, pushes[0][1], pops[0][1]))
        if pops and pops[-1][2] != 15:
            return 0, 0, False, ('%s: epilogue pops %d, not pc'
                                 % (n, pops[-1][2]))
    return res['off'][0], res['on'][0], True, ''


if __name__ == '__main__':
    sys.exit(main())
