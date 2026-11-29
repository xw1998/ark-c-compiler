#!/usr/bin/env python3
"""Optimistic lower bound on a one-to-one RMIR emitter (S59 paper reading).

Section 59 asks one question before any emitter is written: if every RMIR
instruction were mapped to the cheapest possible ARM instruction, would the
result beat today's text?  The model is deliberately generous to the emitter:

  * a MOVI whose only use is an ALU/CMPBR/STORE folds into an immediate for
    free (no range check is made, which is where the model is optimistic);
  * a LOADIDX/STOREIDX whose index is a single-use MOVI folds into one scaled
    addressing mode;
  * a JMP that targets the next block in id order falls through for free;
  * the four-instruction epilogue is charged once per function, not per RET;
  * call arguments are assumed to already sit in r0..r3;
  * no value spills (alpha-3's C5 admits up to four).

With ARKCC_RMIR_VAL=1 the same tool walks the corpus a second time under the
value form and prints a second reading prefixed `val `, over exactly the same
functions the first walk kept: RM_PHI and RM_PARAM are free, because a phi is
the same value under a different name and a parameter is already in a register.

Usage:
    python tools/measure_rmir_emit_floor.py [path/to/arkcc.exe]

Prints the op census of the emitted set (the 206 functions section 58 routes:
translated by alpha-2b and within four 8-pool spills) and the lower bound.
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
SPILL_BUDGET = 4

# Cheapest believable ARM cost of one RMIR op.  MOVI, LOADIDX/STOREIDX, JMP
# are lowered further below when the folding conditions hold.  The value form
# adds two ops that cost nothing: a phi is a copy the allocator is expected to
# coalesce away, and a parameter is the incoming register itself.
COST = {'NOP': 0, 'MOVI': 1, 'LOAD': 1, 'STORE': 1, 'LEA': 2, 'LOADSYM': 2,
        'LEASYMBOL': 2, 'LEAFUNC': 2, 'LEASTR': 2, 'ALU': 1, 'ALU1': 1,
        'TRUNC': 1, 'LOADIDX': 2, 'STOREIDX': 2, 'BFLDL': 2, 'BFLDS': 2,
        'CALL': 1, 'RET': 1, 'BR': 1, 'CMPBR': 1, 'JMP': 1, 'LABEL': 0,
        'GETARG': 1, 'DIV': 6, 'MOD': 6, 'PEDGE': 1, 'PHI': 0, 'PARAM': 0}

LINE = re.compile(r'^\s*(\d+) (\S+) ([A-Z0-9_]+)\s+(\S+) (\S+) '
                  r'val=(-?\d+) aux=(-?\d+)')

def read_fn(log):
    """Yield (name, ops) for every function dump in the log."""
    cur, ops = None, []
    for ln in log.splitlines():
        m = re.match(r'^rmir (\S+) n=(\d+)$', ln.strip())
        if m:
            if cur is not None:
                yield cur, ops
            cur, ops = m.group(1), []
            continue
        if cur is None:
            continue
        m = LINE.match(ln.strip())
        if m:
            ops.append({'dst': m.group(2), 'op': m.group(3),
                        's0': m.group(4), 's1': m.group(5)})
    if cur is not None:
        yield cur, ops

def walk(arkcc, work, env_extra, keep_only):
    """Compile the corpus, then price the dumps of the kept functions."""
    census = collections.Counter()
    cost = collections.Counter()
    nfn = 0
    keep = set()
    for src in H.corpus_units():
        out = os.path.join(work, 'o.s')
        cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-S', '-o', out, src]
        for d in H.INC_DIRS:
            cmd += ['-I', d]
        cmd += list(H.BASE) + STACK
        env = dict(os.environ)
        env.update({'ARKCC_RMIR_COV': '1', 'ARKCC_RMIR_PHI': '1',
                    'ARKCC_RMIR_LS': '1', 'ARKCC_RMIR_DUMP': '1'})
        env.pop('ARKCC_RMIR_VAL', None)
        env.pop('ARKCC_RMIR_SSA', None)
        if os.environ.get('ARKCC_RMIR_SSA'):
            env['ARKCC_RMIR_SSA'] = os.environ['ARKCC_RMIR_SSA']
        env.update(env_extra)
        log = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT,
                             env=env).stdout.decode('utf-8', 'replace')
        if keep_only is None:
            local_keep = set()
            for ln in log.splitlines():
                if ln.startswith('rmir-ls ') and ': values=' in ln:
                    nm, rest = ln[len('rmir-ls '):].split(': ', 1)
                    dd = dict((k, int(v)) for k, v in
                              (kv.split('=') for kv in rest.split()))
                    if dd['spills8'] <= SPILL_BUDGET:
                        local_keep.add(nm)
            keep |= local_keep
            kept = local_keep
        else:
            kept = keep_only
        for nm, ops in read_fn(log):
            if nm not in kept:
                continue
            nfn += 1
            uses = collections.Counter()
            for o in ops:
                for s in (o['s0'], o['s1']):
                    if s.startswith('v'):
                        uses[s] += 1
            for i, o in enumerate(ops):
                if o['op'] not in COST:
                    continue
                census[o['op']] += 1
                c = COST[o['op']]
                if o['op'] == 'MOVI':
                    c = 0 if uses.get(o['dst'], 0) == 1 else 1
                elif o['op'] in ('LOADIDX', 'STOREIDX'):
                    idx = o['s1']
                    c = 1 if idx.startswith('v') and uses.get(idx, 0) == 1 \
                        else 2
                elif o['op'] == 'JMP':
                    nxt = ops[i + 1] if i + 1 < len(ops) else None
                    c = 0 if (nxt is not None and nxt['op'] == 'LABEL') else 1
                cost[o['op']] += c
            cost['EPILOGUE'] += 4
    return nfn, census, cost, keep

def report(prefix, nfn, census, cost):
    print('%semitted functions        %d' % (prefix, nfn))
    print('%sRMIR ops                 %d' % (prefix, sum(census.values())))
    for k, v in census.most_common():
        print('%s   %-10s %5d -> floor %d' % (prefix, k, v, cost[k]))
    print('%soptimistic floor         %d' % (prefix, sum(cost.values())))

def main():
    arkcc = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                            else os.path.join(ROOT, 'arkcc.exe'))
    work = tempfile.mkdtemp(prefix='rmir_floor_')
    nfn, census, cost, keep = walk(arkcc, work, {}, None)
    report('', nfn, census, cost)
    if os.environ.get('ARKCC_RMIR_VAL'):
        nfn2, census2, cost2, _ = walk(arkcc, work, {'ARKCC_RMIR_VAL': '1'},
                                       keep)
        report('val ', nfn2, census2, cost2)
    return 0

if __name__ == '__main__':
    sys.exit(main())
