"""Produce the numbers the S86 gate pins."""
import os, sys, tempfile, hashlib
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H
import of_oracle as O
BEST = ['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
        '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']
arkcc = os.path.join(ROOT, 'arkcc.exe')
work = tempfile.mkdtemp(prefix='ofp_')
units = H.corpus_units()

def digest(d):
    h = hashlib.sha256()
    for k in sorted(d):
        h.update(k.encode()); h.update(b'\0'); h.update((d[k] or '').encode()); h.update(b'\0')
    return h.hexdigest()

def rpt(tag, flags):
    d, errs = H.corpus_build(arkcc, work, flags, tag, units)
    if errs: print('ERR', tag, errs[:2]); return None
    ins = sum(H.insn_count(t) for t in d.values())
    byt = sum(4 * H.insn_count(t) for t in d.values())
    print('%-10s insns=%d bytes=%d sha=%s' % (tag, ins, byt, digest(d)[:16]))
    return d, ins

base = ['-fopt-brclean']   # default arm (all BASE passes + the S85 switch)
b_on = rpt('base_on', base)
b_off = rpt('base_off', base + ['-fno-opt-stackframe'])
best_on = rpt('best_on', BEST)
best_off = rpt('best_off', BEST + ['-fno-opt-stackframe'])

d = best_on[0]
zero = [k for k in d if O.apply(d[k])[1] != 0]
print('oracle residual candidates in the ON arm:', len(zero), zero[:5])
print('per-TU (off-arm -> on-arm) for the default arm:')
bo, bn = b_off[0], b_on[0]
for k in sorted(bn):
    a, b = H.insn_count(bo[k]), H.insn_count(bn[k])
    if a != b:
        print("    '%s': (%d, %d)," % (k, a, b))
