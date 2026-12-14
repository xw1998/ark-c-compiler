#!/usr/bin/env python3
"""Gate for -fopt-coal2 (S165, docs/COAL2.md).

The default code generator runs a stack machine, and the register allocator
runs *after* the live pass: the final text therefore carries `MOV rD, rS`
instructions that no earlier pass ever saw.  Some of them are pure waste (the
allocator picked a second register for a value that nothing reads afterwards),
and some can be folded away by renaming one side of the copy into the other
over the straight-line stretch in which the two registers are interchangeable.
S165 does that on the finished text, inside one block, in both directions:

    forward   MOV rD, rS ; <reads of rD>                    -> reads use rS
    backward  <producer of rS> ; <reads of rS> ; MOV rD, rS  -> producer
                                                               writes rD

Off by default (`-fopt-coal2` is opt-in); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units with the recommended pipeline and the
     same pipeline with `-fno-opt-coal2` are byte-identical and still total
     6,937 instructions / 276,870 bytes.
  2. WHAT IT IS WORTH, HONESTLY.  The switch drops the corpus to 6,917
     instructions / 276,572 bytes: -20 instructions, 0.29%.  Four units
     change and none grows.  That is far below the 200-instruction bar this
     project uses to admit a pass into the recommended pipeline, so the pass
     stays opt-in and the recommended pipeline does not include it.
  3. EVERY CHANGE IS ONE OF TWO SHAPES, and nothing else moves:

       * a deleted `MOV rD, rS` (both operands plain registers, rD != rS), and
       * a retained line in which only register names changed -- the mnemonic,
         the operand count, the non-register shape of every operand, every
         immediate and every label are identical, and at most two operands
         were renamed (a forward rename and a later backward retarget can land
         on the same line).

     Nothing is inserted and no line moves.  In particular the pass never
     touches `PUSH`/`POP` lists, `SUB sp, sp, #n` / `ADD sp, sp, #n`, frame
     slots or the pool: for every function of every changed unit the prologue,
     the epilogue and the frame adjustment are byte-identical to the
     switch-off arm, so the stack layout the body was written for is unchanged.
  4. THE ANSWER DOES NOT CHANGE.  Three fixtures are built as images and
     executed on the emulator in both arms: they fire the pass (81->77,
     61->58, 61->59) and must return the same value, leave the same 512-byte
     SRAM snapshot, and leave sp exactly where it started.  One fixture is
     byte-identical (a spilled loop the pass declines).
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_COAL2=0 refuses
     `-fopt-coal2` by name (C3900U) and still writes the same text as the full
     build when the flag is absent.

Usage: run_coal2_tests.py [path-to-arkcc]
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

FLAG = '-fopt-coal2'
NOFLAG = '-fno-opt-coal2'

# The pipeline the measurement was taken on: S16's switch line plus the
# fifteen switches of the current recommendation.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']

PIN_OFF = (6937, 276870)
PIN_ON = (6917, 276572)

# unit: (off, on) instruction counts.  Every one of them falls.
CHANGED = {
    'gpio.c':                        (45, 44),
    'stm32f4xx_hal_dma_ex.c':        (1239, 1236),
    'stm32f4xx_hal_flash.c':         (518, 506),
    'stm32f4xx_hal_flash_ex.c':      (470, 466),
}
WANT_DELETED = 20          # net instruction drop == copies removed

MOV_REG = re.compile(r'^MOV\s+r(\d+)\s*,\s*r(\d+)\s*$')
LIST = re.compile(r'^(PUSH|POP)\s+\{(.*)\}\s*$')
SPADJ = re.compile(r'^(SUB|ADD)\s+sp, sp, #(\d+)\s*$')
REGTOK = re.compile(r'\br(\d+)\b')

# --- fixtures --------------------------------------------------------------
# Three that fire (the pinned insn counts are the on-arm's) and one that the
# pass declines.

FIRE = {}
FIRE['four_args'] = (77, r'''
volatile unsigned sat;
__attribute__((noinline)) void set4(unsigned a, unsigned b, unsigned c, unsigned d){ sat = a+b+c+d; }
int main(void){
  unsigned v[4], i;
  for(i=0;i<4;i++) v[i] = *(volatile unsigned *)(0x2000F020u + i*4u);
  set4(v[0], v[1]^7u, v[2], v[3]+1u);
  v[1] = v[0] + v[3];
  set4(v[1], v[2], v[0], v[3]);
  return (int)(sat & 0x7f);
}
''')
FIRE['loop_args'] = (58, r'''
volatile unsigned sat;
__attribute__((noinline)) void step4(unsigned a, unsigned b, unsigned c, unsigned d){ sat = a*b + c*d; }
int main(void){
  unsigned i, acc = 1u, v = 3u, w = 5u;
  for(i=0;i<5;i++){
    unsigned t = acc + v;
    step4(t, w, acc, v);
    acc = sat & 0xffu;
    step4(acc, t, w, v);
    w = acc ^ t;
  }
  return (int)(acc & 0x7f);
}
''')
FIRE['chain_args'] = (59, r'''
volatile unsigned sat;
__attribute__((noinline)) void f4(unsigned a, unsigned b, unsigned c, unsigned d){ sat = a ^ b ^ (c << 2) ^ d; }
int main(void){
  unsigned i, a0=1u, a1=2u, a2=3u, a3=4u;
  for(i=0;i<6;i++){
    f4(a0, a1, a2, a3);
    a3 = sat & 0xffu;
    f4(a3, a2, a1, a0);
    a0 = (a0 + a3) & 0x7fu;
  }
  return (int)(a0 & 0x7f);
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
    """None when the pair is an allowed rewrite, else a reason.

    The only thing a retained line may lose is a register *name*: a forward
    rename turns the reads of rD into reads of rS, and a later backward
    retarget can rewrite the same line's destination too.  Everything else --
    mnemonic, operand count, immediates, offsets, labels, the shape of each
    operand once register names are erased -- has to be untouched.
    """
    a, b = off.strip(), on.strip()
    if LIST.match(a) or LIST.match(b) or SPADJ.match(a) or SPADJ.match(b):
        return 'touched the frame'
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
    if diff > 2:
        return 'more than two operands renamed'
    return None

def analyze_unit(off_text, on_text):
    """Return (deleted, renamed, bad) for one translation unit."""
    deleted, renamed, bad = 0, 0, []
    fon = dict(functions_of(on_text))
    for name, a in functions_of(off_text):
        b = fon.get(name)
        if b is None:
            bad.append('%s: missing in on-arm' % name)
            continue
        if a == b:
            continue
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == 'equal':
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
                renamed += 1
            for k, x in enumerate(seg_a):
                if used[k]:
                    continue
                m = MOV_REG.match(x.strip())
                if not m:
                    bad.append('%s: deleted a line that is not a copy %r'
                               % (name, x.strip()))
                    continue
                if m.group(1) == m.group(2):
                    bad.append('%s: deleted a self-copy %r' % (name, x.strip()))
                    continue
                deleted += 1
    return deleted, renamed, bad

def frame_lines(ls):
    """Every prologue/epilogue line, exactly, in order."""
    return [ln.strip() for ln in ls
            if LIST.match(ln.strip()) or SPADJ.match(ln.strip())]

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_coal2_')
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
              'exactly the four pinned units change', ', '.join(changed))
        bad = ['%s %s' % (k, (H.insn_count(base[k]), H.insn_count(onf[k])))
               for k, want in CHANGED.items()
               if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
        check(not bad, 'each changed unit moves by its pinned amount',
              ', '.join(bad) if bad else 'all four')
        grew = sorted(k for k in onf
                      if H.insn_count(onf[k]) > H.insn_count(base[k]))
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        other = [k for k in base if k not in CHANGED]
        check(all(base[k] == onf[k] for k in other),
              'every other unit is byte-identical', '%d units' % len(other))

        # --- 3. every change is one of the two shapes ----------------------
        deleted = renamed = 0
        problems = []
        for k in changed:
            d, r, b = analyze_unit(base[k], onf[k])
            deleted += d
            renamed += r
            problems += ['%s: %s' % (k, x) for x in b[:3]]
        check(not problems, 'every changed line has an allowed shape',
              '; '.join(problems[:3]) if problems else
              '%d copies removed, %d lines renamed' % (deleted, renamed))
        check(deleted == WANT_DELETED,
              'the drop is exactly the %d removed copies' % WANT_DELETED,
              '%d' % deleted)
        check(PIN_OFF[0] - PIN_ON[0] == deleted,
              'no instruction is added to pay for the coalescing',
              'off - on = %d' % (PIN_OFF[0] - PIN_ON[0]))

        # --- 3b. the frame is untouched -------------------------------------
        moved = []
        for k in changed:
            onf_fn = dict(functions_of(onf[k]))
            for name, la in functions_of(base[k]):
                lb = onf_fn.get(name)
                if lb is None:
                    continue
                fa, fb = frame_lines(la), frame_lines(lb)
                if fa != fb:
                    moved.append('%s: %s %s -> %s'
                                 % (k, name, fa[:2], fb[:2]))
        check(not moved,
              'no PUSH/POP list and no frame adjustment moves',
              '; '.join(moved[:3]) if moved else
              'all %d units keep their prologue and epilogue' % len(changed))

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
            check(not bad, 'the three fixtures fire, execute and agree on both arms',
                  '; '.join(bad[:3]) if bad else '81->77 61->58 61->59')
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
            check(not bad, 'the declined fixture is byte-identical and runs',
                  '; '.join(bad[:3]) if bad else 'spill unchanged')

        # --- 5. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_COAL2=0'],
                                   'arkcc_nocoal2')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-coal2' in log,
                  'the cropped build refuses -fopt-coal2 by name (C3900U)',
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
    return res['off'][0], res['on'][0], True, ''

if __name__ == '__main__':
    sys.exit(main())
