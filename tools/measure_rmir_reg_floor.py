#!/usr/bin/env python3
"""Optimistic lower bound on a register machine built from the same IR (S62).

Section 61 measured a value-stack emitter at a floor of 7,387 while armcc
sits at 5,619, and closed that line.  This tool asks the next question the
same way: if the emitter became a *register machine* -- SSA values that
live in registers, parameters that arrive in r0..r3, joins expressed as a
phi over registers rather than a store to memory -- what would the floor be?

The answer is not a new scan over the corpus.  It is the section-59/61
census with four costs taken to zero, because each of those four operations
is memory traffic that only exists *because* the current model is a value
stack:

    LOAD     frame-slot read        -> the value lives in a register  (0)
    STORE    frame-slot write       -> same                            (0)
    PEDGE    phi slot store on edge -> a phi is a register, not a cell (0)
    GETARG   parameter homing       -> the argument is already in rN   (0)

Everything else keeps the section-59 cost (MOVI folding, indexed addressing
folding, JMP fallthrough and the four-instruction epilogue are all still
granted).  Two variants are printed:

    ideal        every phi coalesces away                     (5,937)
    one-copy     one MOV per phi slot survives (397 slots)     (6,334)

Neither is a promise.  Both are upper bounds on what a register machine can
do with *this* IR, and both are above armcc's 5,619 -- which is the point of
section 62: the model can be fixed, and fixing it still does not by itself
beat armcc's instruction selection.

The two numbers in brackets are the section-63 scale: section 63.2 records
that this tool's input used to drop every dump line ending in `[args]` or
`name=...`, which undercounted the floor by 145 (the 59/61/62 scale read
5,805 / 6,202 here).

Usage:
    python tools/measure_rmir_reg_floor.py [path/to/arkcc.exe] [--ssa]
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLOOR = os.path.join(ROOT, 'tools', 'measure_rmir_emit_floor.py')

# The four operations a register machine does not have.  Reading them off
# the floor tool's own census keeps the two models on one corpus and one
# set of routing rules.
VANISH = ('LOAD', 'STORE', 'PEDGE', 'GETARG')
ROW = re.compile(r'^\s+([A-Z0-9_]+)\s+(\d+) -> floor (\d+)$')
PHI_SLOTS = 397          # alpha-2b allocation, docs/EXPR_MODEL.md 57


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    arkcc = os.path.abspath(args[0] if args else
                            os.path.join(ROOT, 'arkcc.exe'))
    env = dict(os.environ)
    if '--ssa' in sys.argv:
        env['ARKCC_RMIR_SSA'] = '1'
    p = subprocess.run([sys.executable, FLOOR, arkcc],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=env)
    log = p.stdout.decode('utf-8', 'replace')
    if p.returncode != 0:
        sys.stdout.write(log)
        return 1

    ops = {}
    floor = None
    for ln in log.splitlines():
        m = re.match(r'RMIR ops\s+(\d+)', ln.strip())
        if m:
            ops['__total__'] = int(m.group(1))
            continue
        m = re.match(r'optimistic floor\s+(\d+)', ln.strip())
        if m:
            floor = int(m.group(1))
            continue
        m = ROW.match(ln)
        if m:
            ops[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    if floor is None or '__total__' not in ops:
        sys.stdout.write(log)
        sys.exit('the floor tool printed no census')

    gone = sum(ops[k][1] for k in VANISH if k in ops)
    reg = floor - gone
    print('value-stack floor        %d' % floor)
    print('   removed by the model  %d' % gone)
    for k in VANISH:
        if k in ops:
            print('   %-10s %5d ops -> floor %d' % (k, ops[k][0], ops[k][1]))
    print('register machine floor   %d   (ideal: every phi coalesces)'
          % reg)
    print('register machine floor   %d   (one MOV per phi slot, %d slots)'
          % (reg + PHI_SLOTS, PHI_SLOTS))
    print('armcc -O2 for reference  5619')
    return 0


if __name__ == '__main__':
    sys.exit(main())
