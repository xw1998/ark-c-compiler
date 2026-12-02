"""How many stack frames are allocated but never touched? (S87 candidate)"""
import os, re, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H
BEST = ['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
        '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']

SUB = re.compile(r'^SUB\s+sp\s*,\s*sp\s*,\s*#(\d+)$')
ADD = re.compile(r'^ADD\s+sp\s*,\s*sp\s*,\s*#(\d+)$')
USE = re.compile(r'\[\s*(sp|r\d+)\s*(?:,[^\]]*)?\]')
MOVSP = re.compile(r'^MOV\s+(r\d+)\s*,\s*sp$')

def scan(text):
    fns = 0; empty = 0; wasted = 0; sized = 0
    lines = text.split('\n')
    i = 0
    n = len(lines)
    while i < n:
        s = lines[i].split('@')[0].strip()
        if s.endswith(':') and not s.startswith('.L') and not s.startswith('.'):
            # function start: collect until .size or next top label
            j = i + 1
            body = []
            while j < n:
                t = lines[j].split('@')[0].strip()
                if t.startswith('.size') and t.endswith(s[:-1].partition('.')[-1] if False else ''):
                    pass
                if t.startswith('.size'):
                    break
                body.append((t, lines[j]))
                j += 1
            fns += 1
            fpr = None
            fr = 0
            uses = False
            for t, _ in body:
                m = MOVSP.match(t)
                if m:
                    fpr = m.group(1)
                    continue
                m = SUB.match(t)
                if m:
                    fr = int(m.group(1)); continue
                if t.startswith('RESERVE') or t.startswith('.space'):
                    continue
                m = USE.search(t)
                if m:
                    b = m.group(1)
                    if b == 'sp' or (fpr and b == fpr):
                        uses = True
            if fr:
                sized += 1
                if not uses:
                    empty += 1
                    wasted += 2
            i = j
            continue
        i += 1
    return fns, sized, empty, wasted

work = tempfile.mkdtemp(prefix='frc_')
arkcc = os.path.join(ROOT, 'arkcc.exe')
units = H.corpus_units()
def one(it):
    i, src = it
    txt, err = H.build_asm(arkcc, work, src, BEST, 'f%03d' % i)
    return (0, 0, 0, 0) if err else scan(txt)
T = [0, 0, 0, 0]
with ThreadPoolExecutor(max_workers=8) as ex:
    for r in ex.map(one, enumerate(units)):
        for k in range(4):
            T[k] += r[k]
print('functions=%d  with frame=%d  frame-unused=%d  deletable insns=%d'
      % tuple(T))
