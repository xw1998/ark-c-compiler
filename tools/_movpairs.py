import os, re, sys, tempfile
from collections import Counter
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT,'tests'))
import run_chainfold_tests as H
BEST=['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
      '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']
arkcc=os.path.join(ROOT,'arkcc.exe'); units=H.corpus_units()
work=tempfile.mkdtemp(prefix='mp_')
texts,errs=H.corpus_build(arkcc,work,BEST,'mp',units)
K=Counter(); ex=[]
for t in texts.values():
    lines=[l.split('@')[0].strip() for l in t.splitlines()]
    for i in range(len(lines)-1):
        m1=re.match(r'^MOV\s+(\w+),\s*(\w+)$', lines[i])
        m2=re.match(r'^MOV\s+(\w+),\s*(\w+)$', lines[i+1])
        if not m1 or not m2: continue
        a,b=m1.group(1),m1.group(2); c,d=m2.group(1),m2.group(2)
        if not (a.startswith('r') and b.startswith('r') and c.startswith('r') and d.startswith('r')): continue
        shape=''
        if d==a and c!=a: shape='chain (2nd reads 1st dst)'
        elif b==c: shape='swap-ish'
        elif a==c: shape='same dst (1st dead)'
        else: shape='unrelated'
        K[shape]+=1
        if len(ex)<12: ex.append('%s %s ; %s' % (shape, lines[i], lines[i+1]))
print(K)
for e in ex: print(' ', e)
