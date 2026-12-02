import os, re, sys, tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H
import _armcc_corpus as A
BEST = ['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
        '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']

def arm_hist(text):
    c = Counter(); code = False
    for line in text.splitlines():
        if line.startswith('** Section #'):
            code = 'SHF_EXECINSTR' in line; continue
        if not code: continue
        m = A.LINE.match(line)
        if not m or m.group(3).upper() in A.SKIP: continue
        w = m.group(3).upper()
        base = re.match(r'^([A-Z]+?)(S|W|\.N|\.W)?$', w)
        c[base.group(1) if base else w] += 1
    return c

def ours_hist(text):
    c = Counter()
    for line in text.splitlines():
        s = line.split('@')[0].strip()
        if not s or s.endswith(':') or s[0] in '.#;': continue
        w = s.split(None, 1)[0].upper()
        c[w] += 1
    return c

work = tempfile.mkdtemp(prefix='mnc_')
arkcc = os.path.join(ROOT, 'arkcc.exe')
units = H.corpus_units()
def one(it):
    i, src = it
    t, e1 = A.build(work, src, 'a%03d' % i)
    o, e2 = H.build_asm(arkcc, work, src, BEST, 'o%03d' % i)
    return (arm_hist(t) if t else Counter()), (ours_hist(o) if o else Counter())
A_ = Counter(); O_ = Counter()
with ThreadPoolExecutor(max_workers=8) as ex:
    for a, o in ex.map(one, enumerate(units)):
        A_.update(a); O_.update(o)
print('%-10s %7s %7s %7s' % ('mnemonic', 'armcc', 'ours', 'delta'))
for k in sorted(set(A_) | set(O_), key=lambda k: -(O_.get(k, 0) - A_.get(k, 0))):
    d = O_.get(k, 0) - A_.get(k, 0)
    if abs(d) < 40: continue
    print('%-10s %7d %7d %+7d' % (k, A_.get(k, 0), O_.get(k, 0), d))
print('TOTAL armcc=%d ours=%d' % (sum(A_.values()), sum(O_.values())))
print('ours top:', O_.most_common(12))
print('armcc top:', A_.most_common(12))
