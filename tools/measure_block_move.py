#!/usr/bin/env python3
"""How many PUSH/POP instructions a block-move fusion could absorb (S68 read).

Section 66.3 step B1 says: fuse consecutive single-register `PUSH`/`POP` in one
basic block into one multi-register `PUSH`/`POP` (`STM`/`LDM`).  Before writing
that pass, section 66.5's second withdrawal clause asks one question -- is there
enough material?  If the fusion cannot save 300 instructions the block move is
an ABI/allocator problem, not an instruction-selection one, and B1 stops.

This tool answers it by reading the *shipped* text emitter's output, not a
model:

  * a run is a maximal sequence of single-register `PUSH {rN}` (or `POP {rN}`)
    with no other instruction between them, inside one basic block;
  * a block ends at a label, at a branch, at a `POP` that writes `pc`, and at
    the end of the function;
  * a run of k >= 2 saves k - 1 instructions once it becomes one `PUSH {..}`,
    because `PUSH {a}; PUSH {b}` and `PUSH {a, b}` leave the stack identical.

The count is an upper bound: it assumes the register set needs no `IT` and the
fused instruction needs no extra encoding.  `.loc` lines are transparent (they
carry line info, not code), which is the right call for a fusion that keeps the
instructions on their original lines.

Usage:
    python tools/measure_block_move.py [path/to/arkcc.exe] [--per-function]
"""
import collections
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H                       # noqa: E402

STACK = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

FUNC = re.compile(r'^([A-Za-z_.$][\w.$]*):$')
LABEL = re.compile(r'^\.?[A-Za-z_$][\w.$]*:$')
SINGLE = re.compile(r'^\s*(PUSH|POP)\s+\{(r\d+)\}\s*$')
MULTI = re.compile(r'^\s*(PUSH|POP)\s+\{([^}]*)\}\s*$')
BRANCH = re.compile(r'^\s*(B|B[A-Z]{1,2}|BL|BLX|BX|CBZ|CBNZ|TBB|TBH)\b')


def blocks(text):
    """Yield (name, [instruction lines]) for every function in one .s file."""
    cur, ins = None, []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith(';') or s.startswith('@'):
            continue
        if s.startswith('.'):
            if s.split()[0] in ('.loc', '.cfi_startproc', '.cfi_endproc',
                                '.fnstart', '.fnend', '.size', '.type',
                                '.global', '.text', '.thumb', '.file',
                                '.section', '.p2align', '.align', '.arch',
                                '.syntax', '.eabi_attribute'):
                continue
            if LABEL.match(s):
                continue
        m = FUNC.match(s)
        if m and not s.startswith('.L'):
            if cur is not None:
                yield cur, ins
            cur, ins = m.group(1), []
            continue
        if cur is not None:
            ins.append(ln)
    if cur is not None:
        yield cur, ins


def fuse_savings(ins):
    """Return (pushes, pops, saved) for one function's instruction lines.

    pushes/pops count *instructions*; pushes_single/pops_single count the
    one-register forms a block move would have to absorb."""
    saved = 0
    n_push = n_pop = n_push1 = n_pop1 = 0
    run_kind, run = None, 0
    for ln in ins:
        s = ln.strip()
        if s.startswith('.loc') or s.startswith('.cfi'):
            continue                      # line info, not code
        m = SINGLE.match(ln)
        kind = m.group(1) if m else None
        if kind is None:
            mm = MULTI.match(ln)
            if mm and mm.group(1) == 'PUSH':
                n_push += 1
            elif mm and mm.group(1) == 'POP':
                n_pop += 1
        elif kind == 'PUSH':
            n_push += 1
            n_push1 += 1
        else:
            n_pop += 1
            n_pop1 += 1
        boundary = kind is None and (LABEL.match(s) or BRANCH.match(s)
                                     or s.startswith('POP {') and 'pc' in s)
        if kind is not None and kind == run_kind and not boundary:
            run += 1
            continue
        if run_kind is not None and run >= 2:
            saved += run - 1
        run_kind = kind
        run = 1 if kind is not None else 0
        if kind is not None and kind == 'POP' and 'pc' in s:
            run_kind, run = None, 0
        if boundary:
            run_kind, run = None, 0
    if run_kind is not None and run >= 2:
        saved += run - 1
    return n_push, n_pop, saved, n_push1, n_pop1


def walk(arkcc, work):
    per = []
    agg = collections.Counter()
    for src in H.corpus_units():
        out = os.path.join(work, 'o.s')
        cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-S', '-o', out, src]
        for d in H.INC_DIRS:
            cmd += ['-I', d]
        cmd += list(H.BASE) + STACK
        p = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        if p.returncode != 0:
            print('skip %s: %s' % (os.path.basename(src),
                                   p.stdout.decode('utf-8', 'replace')
                                   .strip().splitlines()[:1]))
            continue
        with open(out, 'r', encoding='utf-8', errors='replace') as fh:
            text = fh.read()
        for name, ins in blocks(text):
            npush, npop, saved, npush1, npop1 = fuse_savings(ins)
            agg['push'] += npush
            agg['pop'] += npop
            agg['push_single'] += npush1
            agg['pop_single'] += npop1
            agg['saved'] += saved
            agg['functions'] += 1
            if saved:
                agg['functions_with_saving'] += 1
            per.append((saved, name, npush, npop))
    return agg, per


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    arkcc = os.path.abspath(args[0] if args else
                            os.path.join(ROOT, 'arkcc.exe'))
    work = tempfile.mkdtemp(prefix='bm_')
    agg, per = walk(arkcc, work)
    print('functions                 %d' % agg['functions'])
    print('PUSH instructions         %d (%d single-register)'
          % (agg['push'], agg['push_single']))
    print('POP instructions          %d (%d single-register)'
          % (agg['pop'], agg['pop_single']))
    print('functions with a run      %d' % agg['functions_with_saving'])
    print('block-move saving         %d' % agg['saved'])
    if '--per-function' in sys.argv:
        per.sort(reverse=True)
        for saved, name, npush, npop in per[:20]:
            print('  %4d  %-32s push=%d pop=%d'
                  % (saved, name, npush, npop))
    return 0


if __name__ == '__main__':
    sys.exit(main())