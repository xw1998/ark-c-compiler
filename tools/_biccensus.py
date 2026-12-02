import os, re, sys, tempfile
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT,'tests'))
import run_chainfold_tests as H
BEST=['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
      '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']
REG=re.compile(r'\br(1[0-5]|[0-9])\b')
OP=re.compile(r'^([A-Z]+[A-Z0-9.]*)\s+(.*)$')
def analyze(text):
    """Return (mvn_sites, candidates) for one unit."""
    mvn=0; cand=0; rows=[]
    # split per function
    funcs=[]; cur=None
    for ln in text.splitlines():
        s=ln.split('@')[0].rstrip()
        if not s.strip():
            continue
        if re.match(r'^[A-Za-z_.$][\w.$]*:', s.strip()) and not s.strip().startswith('.L'):
            pass
        funcs.append(s)
    # simpler: walk linearly, reset at any `.size`/label that ends a function is hard;
    # use the fact that MVN dead-after must hold to the end of the enclosing routine.
    # Approximate the enclosing routine by splitting on lines starting with a
    # non-.L label (function entry).
    blocks=[]; buf=[]
    for s in funcs:
        t=s.strip()
        if re.match(r'^[A-Za-z_][\w.$]*:$', t) and not t.startswith('.L'):
            if buf: blocks.append(buf)
            buf=[]
        buf.append(s)
    if buf: blocks.append(buf)
    for body in blocks:
        lines=body
        for i,s in enumerate(lines):
            t=s.strip()
            m=OP.match(t)
            if not m or m.group(1)!='MVN': continue
            ops=[o.strip() for o in m.group(2).split(',')]
            if len(ops)!=2: continue
            td, src = ops
            if not re.match(r'^r\d+$', td): continue
            srcm=REG.match(src)
            if not srcm: continue           # MVN t, #imm: out of scope for the ceiling
            mvn+=1
            # find next mention of td
            j=i+1; site=None; ok=True
            while j<len(lines):
                tj=lines[j].split('@')[0].strip()
                if not tj: j+=1; continue
                if re.match(r'^[A-Za-z_.$][\w.$]*:$', tj):
                    ok=False; break
                mm=OP.match(tj)
                if not mm: j+=1; continue
                if td in [x.strip() for x in mm.group(2).split(',')]:
                    site=j; break
                j+=1
            if not ok or site is None: continue
            tj=lines[site].split('@')[0].strip()
            mm=OP.match(tj)
            if mm.group(1) not in ('AND','ANDS'): continue
            ops2=[x.strip() for x in mm.group(2).split(',')]
            if len(ops2)!=3: continue
            if not (ops2[2]==td or ops2[1]==td): continue
            # td must not be mentioned after the AND
            dead=False
            for k in range(site+1, len(lines)):
                tk=lines[k].split('@')[0].strip()
                mmk=OP.match(tk)
                if not mmk: continue
                o=[x.strip() for x in mmk.group(2).split(',')]
                if td not in o: continue
                # first mention after the AND: dead iff it is a definition only
                dead = (o[0]==td and o.count(td)==1)
                break
            if dead:
                cand+=1
                rows.append((td, tj))
    return mvn, cand, rows
arkcc=os.path.join(ROOT,'arkcc.exe'); units=H.corpus_units()
work=tempfile.mkdtemp(prefix='bic_')
texts,errs=H.corpus_build(arkcc,work,BEST,'bic',units)
print('units=%d errs=%d' % (len(texts), len(errs)))
tm=tc=0
for k in sorted(texts):
    m,c,_=analyze(texts[k])
    tm+=m; tc+=c
    if c: print('  %-40s MVN=%3d cand=%3d' % (os.path.basename(k), m, c))
print('TOTAL MVN(reg form)=%d  BIC candidates=%d' % (tm, tc))
