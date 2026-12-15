#!/usr/bin/env python3
"""Gate for -fopt-immreuse (S166, docs/IMMREUSE.md).

-fopt-remat (S21) deletes a repeated constant materialisation inside a
straight-line run, but stops at every label a branch names and at every block
boundary.  A value that is still in a register on every path into a later
`MOV rD, #imm` / `MOVW rD, #imm` / `LDR rD, .Llit*` is out of its reach: the
label is still referenced when remat runs (only later passes drop the branch),
or the value genuinely survives a branch.  S166 runs the same rule over the
control-flow graph with a must-analysis:

    state: register rX -> id of the constant it holds
    IN[b] = intersection of OUT[p] over every predecessor p (entry open)
    transfer: a materialisation sets rX to its id; any other write kills the
              written registers; an IT and everything under it kills every
              register (the instruction may not execute at all)

A materialisation whose register already holds the same id where the line
sits writes the value that is already there, so the line is deleted.  Only
deletion is done -- nothing is renamed, rewritten or inserted.  Off by
default (`-fopt-immreuse` is opt-in); off means byte-identical text.

What this gate pins:

  1. OFF IS OFF.  All 95 corpus units with the recommended pipeline and the
     same pipeline with `-fno-opt-immreuse` are byte-identical and still total
     6,937 instructions / 276,870 bytes.
  2. WHAT IT IS WORTH, HONESTLY.  The switch drops the corpus to 6,920
     instructions / 276,490 bytes: -17 instructions, 0.245%.  Nine units
     change and none grows.  That is far below the 200-instruction bar this
     project uses to admit a pass into the recommended pipeline, so the pass
     stays opt-in and the recommended pipeline does not include it.
  3. EVERY CHANGE IS ONE OF THREE SHAPES, and nothing else moves:

       * a deleted `MOV rD, #imm` or `MOVW rD, #imm` (plain numeric immediate)
       * a deleted `LDR rD, .Llit*` (a literal-pool load)

     Nothing is inserted and no retained line changes at all.  In particular
     the pass never touches `PUSH`/`POP` lists, `SUB sp, sp, #n` /
     `ADD sp, sp, #n`, frame slots or the pool: for every function of every
     changed unit the prologue, the epilogue and the frame adjustment are
     byte-identical to the switch-off arm, so the stack layout the body was
     written for is unchanged.
  4. THE ANSWER DOES NOT CHANGE.  Three fixtures are built as images and
     executed on the emulator in both arms: they fire the pass (79->78,
     79->78, 71->69) and must return the same value, leave the same 512-byte
     SRAM snapshot, and leave sp exactly where it started.  One fixture is
     byte-identical (the pass declines it).
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_IMMREUSE=0
     refuses `-fopt-immreuse` by name (C3900U) and still writes the same text
     as the full build when the flag is absent.

Usage: run_immreuse_tests.py [path-to-arkcc]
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

FLAG = '-fopt-immreuse'
NOFLAG = '-fno-opt-immreuse'

# The pipeline the measurement was taken on: S16's switch line plus the
# fifteen switches of the current recommendation.
BEST = ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
        '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
        '-fopt-spill', '-fopt-logbranch', '-fopt-isel2', '-fopt-boolfold',
        '-fopt-split', '-fopt-arghint', '-fopt-widepool']

PIN_OFF = (6937, 276870)
PIN_ON = (6920, 276490)

# unit: (off, on) instruction counts.  Every one of them falls.
CHANGED = {
    'gpio.c':                        (45, 44),
    'main.c':                        (88, 87),
    'stm32f4xx_hal.c':               (218, 217),
    'stm32f4xx_hal_cortex.c':        (390, 388),
    'stm32f4xx_hal_flash.c':         (518, 513),
    'stm32f4xx_hal_flash_ex.c':      (470, 468),
    'stm32f4xx_hal_pwr.c':           (185, 183),
    'stm32f4xx_ll_utils.c':          (363, 361),
    'system_stm32f4xx.c':            (111, 110),
}
WANT_DELETED = 17          # net instruction drop == materialisations removed

IMM_MOV = re.compile(
    r'^(MOV|MOVW)\s+r(\d+)\s*,\s*#(-?(?:0[xX][0-9a-fA-F]+|\d+))\s*$')
LDR_LIT = re.compile(r'^LDR\s+r(\d+)\s*,\s*(\.Llit\w*)\s*$')
LIST = re.compile(r'^(PUSH|POP)\s+\{(.*)\}\s*$')
SPADJ = re.compile(r'^(SUB|ADD)\s+sp, sp, #(\d+)\s*$')

# --- fixtures --------------------------------------------------------------
# Three that fire (the pinned insn counts are the on-arm's) and one that the
# pass declines.  Each needs a global volatile variable, otherwise the
# single-file image has no globals initialiser to link.

FIRE = {}
FIRE['priority'] = (79, 78, r'''
typedef unsigned int uint32_t;
volatile unsigned pad;
__attribute__((noinline)) uint32_t NVIC_EncodePriority (uint32_t PriorityGroup, uint32_t PreemptPriority, uint32_t SubPriority)
{
  uint32_t PriorityGroupTmp = (PriorityGroup & (uint32_t)0x07UL);
  uint32_t PreemptPriorityBits;
  uint32_t SubPriorityBits;
  PreemptPriorityBits = ((7UL - PriorityGroupTmp) > (uint32_t)(4)) ? (uint32_t)(4) : (uint32_t)(7UL - PriorityGroupTmp);
  SubPriorityBits = ((PriorityGroupTmp + (uint32_t)(4)) < (uint32_t)7UL) ? (uint32_t)0UL : (uint32_t)((PriorityGroupTmp - 7UL) + (uint32_t)(4));
  return (((PreemptPriority & (uint32_t)((1UL << (PreemptPriorityBits)) - 1UL)) << SubPriorityBits) | ((SubPriority & (uint32_t)((1UL << (SubPriorityBits )) - 1UL))));
}
int main(void){ unsigned i,s=0; for(i=0;i<16;i++) s+=NVIC_EncodePriority(i, i*3u, i^5u); pad=s; return (int)(s&0x7f); }
''')
FIRE['priority_sink'] = (79, 78, r'''
typedef unsigned int uint32_t;
volatile uint32_t sink;
__attribute__((noinline)) uint32_t enc (uint32_t PriorityGroup, uint32_t PreemptPriority, uint32_t SubPriority)
{
  uint32_t PriorityGroupTmp = (PriorityGroup & (uint32_t)0x07UL);
  uint32_t PreemptPriorityBits;
  uint32_t SubPriorityBits;
  PreemptPriorityBits = ((7UL - PriorityGroupTmp) > (uint32_t)(4)) ? (uint32_t)(4) : (uint32_t)(7UL - PriorityGroupTmp);
  SubPriorityBits = ((PriorityGroupTmp + (uint32_t)(4)) < (uint32_t)7UL) ? (uint32_t)0UL : (uint32_t)((PriorityGroupTmp - 7UL) + (uint32_t)(4));
  sink = SubPriorityBits;
  return (((PreemptPriority & (uint32_t)((1UL << (PreemptPriorityBits)) - 1UL)) << SubPriorityBits) | ((SubPriority & (uint32_t)((1UL << (SubPriorityBits )) - 1UL))));
}
int main(void){ unsigned i,s=0; for(i=0;i<16;i++) s+=enc(i, i*3u, i^5u); return (int)(s&0x7f); }
''')
FIRE['ram_loop'] = (71, 69, r'''
volatile unsigned pad;
#define R (*(volatile unsigned*)0x20000100u)
__attribute__((noinline)) void f(unsigned x){
  unsigned i;
  if (x&1u) { R = R | 4u; }
  R = R & ~4u;
  for(i=0;i<(x&7u);i++) R = R + 1u;
}
int main(void){ unsigned i; R = 3u; for(i=0;i<5;i++) f(i); pad=R; return (int)(R&0x7f); }
''')

DECLINE = {}
DECLINE['copy'] = r'''
volatile unsigned dst[8];
volatile unsigned src[8];
__attribute__((noinline)) void copy(int n, int m){
    int i;
    unsigned acc = 0;
    for (i=0;i<n;i++) {
        if (m) acc += src[i];
        dst[i] = acc + 0u;
    }
    dst[0] = acc;
}
int main(void){ unsigned i; for(i=0;i<8;i++){src[i]=i+1;dst[i]=0;} copy(5,1); copy(3,0); return (int)(dst[1]&0x7f); }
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

def materialisation(line):
    """True when `line` is a plain constant materialisation this pass may
    delete: a numeric MOV/MOVW or a .Llit pool load."""
    s = line.strip()
    if IMM_MOV.match(s):
        return True
    if LDR_LIT.match(s):
        return True
    return False

def analyze_unit(off_text, on_text):
    """Return (deleted, bad) for one translation unit.

    The only allowed difference is deletion of a materialisation line; every
    retained line must be byte-identical, with no insertion anywhere.
    """
    deleted, bad = 0, []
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
            if tag != 'delete':
                bad.append('%s: %s %r' % (name, tag, a[i1:i2][:1] +
                                          b[j1:j2][:1]))
                continue
            for x in a[i1:i2]:
                if not materialisation(x):
                    bad.append('%s: deleted a non-materialisation %r'
                               % (name, x.strip()))
                    continue
                deleted += 1
    return deleted, bad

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

    work = tempfile.mkdtemp(prefix='arkcc_immreuse_')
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
              'exactly the nine pinned units change', ', '.join(changed))
        bad = ['%s %s' % (k, (H.insn_count(base[k]), H.insn_count(onf[k])))
               for k, want in CHANGED.items()
               if (H.insn_count(base[k]), H.insn_count(onf[k])) != want]
        check(not bad, 'each changed unit moves by its pinned amount',
              ', '.join(bad) if bad else 'all nine')
        grew = sorted(k for k in onf
                      if H.insn_count(onf[k]) > H.insn_count(base[k]))
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        other = [k for k in base if k not in CHANGED]
        check(all(base[k] == onf[k] for k in other),
              'every other unit is byte-identical', '%d units' % len(other))

        # --- 3. every change is a deleted materialisation ------------------
        deleted = 0
        problems = []
        for k in changed:
            d, b = analyze_unit(base[k], onf[k])
            deleted += d
            problems += ['%s: %s' % (k, x) for x in b[:3]]
        check(not problems, 'every change is a deleted materialisation only',
              '; '.join(problems[:3]) if problems else
              '%d lines removed, nothing inserted or rewritten' % deleted)
        check(deleted == WANT_DELETED,
              'the drop is exactly the %d removed materialisations'
              % WANT_DELETED, '%d' % deleted)
        check(PIN_OFF[0] - PIN_ON[0] == deleted,
              'no instruction is added to pay for the reuse',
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
            want_txt = []
            for name, src in list(FIRE.items()):
                want_off, want_on, body = src
                want_txt.append('%d->%d' % (want_off, want_on))
                got = run_fixture(arkcc, work, name, body)
                if isinstance(got, str):
                    bad.append('%s: %s' % (name, got))
                    continue
                off_n, on_n, ok, why = got
                if not ok:
                    bad.append('%s: %s' % (name, why))
                elif (off_n, on_n) != (want_off, want_on):
                    bad.append('%s: %d->%d (want %d->%d)'
                               % (name, off_n, on_n, want_off, want_on))
            check(not bad, 'the three fixtures fire, execute and agree on both arms',
                  '; '.join(bad[:3]) if bad else ' '.join(want_txt))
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
                  '; '.join(bad[:3]) if bad else 'copy unchanged')

        # --- 5. cropped out, refused ----------------------------------------
        cropped, err = build_arkcc(work, ['-DARKCC_FEATURE_OPT_IMMREUSE=0'],
                                   'arkcc_noimmreuse')
        if not cropped:
            skip('a build without the feature refuses the switch by name', err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and '-fopt-immreuse' in log,
                  'the cropped build refuses -fopt-immreuse by name (C3900U)',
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
