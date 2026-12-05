import os, re, sys
ROOT = r"D:\工作\git_project\ark c compiler"
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H
BEST = H.BASE + ['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
                 '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']
ARM = ['-target','arm','-O2','-mcpu','Cortex-M4','-S']
FN = re.compile(r'^\s*(\w+):\s*$')
def per_fn(text):
    out = {}
    cur = None
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and re.match(r'^[A-Za-z_][\w.]*:$', s):
            cur = s[:-1]
            out.setdefault(cur, 0)
            continue
        if cur and s and not s.startswith('@') and not s.startswith('.'):
            m = re.match(r'^[A-Za-z][\w.]*', s)
            if m and m.group(0).upper() in ('PUSH','POP','MOV','LDR','STR','ADD','SUB','CMP','B','BL','BX','LSL','LSR','ASR','AND','ORR','EOR','MUL','UMLAL','SVC','RSB','MVN','BIC','ADDS','SUBS','MOVS','MOVW','MOVT','MRS','MSR','DSB','ISB','DMB','NOP','CBZ','CBNZ','BEQ','BNE','BLT','BGE','BGT','BLE','BHI','BLS','BLX','TEQ','TST','SMULL','UMULL','LDMIA','STMIA','LDM','STM'):
                out[cur] += 1
    return out
def build(tag, flags):
    work = os.path.join(os.environ['TEMP'], 'pf')
    os.makedirs(work, exist_ok=True)
    txt, errs = H.corpus_build('./arkcc.exe', work, ARM + H.COMMON + flags, tag, H.corpus_units())
    return txt, errs
a, e1 = build('stack', BEST + ['-fno-opt-bot2'])
b, e2 = build('value', BEST + ['-fopt-ssaemit'])
rows = []
for tu in a:
    if a[tu] is None or b.get(tu) is None: continue
    fa, fb = per_fn(a[tu]), per_fn(b[tu])
    for fn in fa:
        if fn in fb:
            rows.append((fb[fn] - fa[fn], tu, fn, fa[fn], fb[fn]))
rows.sort()
print('worst for value form (value - stack):')
for d, tu, fn, x, y in rows[:15]:
    print('  %+4d  %-40s %-34s stack=%d value=%d' % (d, tu, fn, x, y))
print('best for value form:')
for d, tu, fn, x, y in rows[-8:]:
    print('  %+4d  %-40s %-34s stack=%d value=%d' % (d, tu, fn, x, y))
print('functions compared:', len(rows), 'sum delta:', sum(r[0] for r in rows))
