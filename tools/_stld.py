import os, re, sys, tempfile
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT,'tests'))
import run_chainfold_tests as H
BEST=['-fopt-bot2','-fopt-chainfold','-fopt-pushpop','-fopt-addrfold',
      '-fopt-remat','-fopt-deadblk','-fopt-brclean','-fopt-ldhoist','-fopt-spill']
arkcc=os.path.join(ROOT,'arkcc.exe'); units=H.corpus_units()
work=tempfile.mkdtemp(prefix='st_')
texts,errs=H.corpus_build(arkcc,work,BEST,'st',units)
STR=re.compile(r'^STR\s+(r\d+),\s*\[sp,\s*#(\d+)\]$')
LDR=re.compile(r'^LDR\s+(r\d+),\s*\[sp,\s*#(\d+)\]$')
def split_blocks(lines):
    blocks=[]; blk=[]
    for s in lines:
        if not s: continue
        op=s.split(None,1)[0]
        if re.match(r'^[A-Za-z_.$][\w.$]*:$', s) or op in ('B','BL','BLX','BX','POP','LDM','LDMIA','RET','ITE','IT'):
            blocks.append(blk); blk=[]
            continue
        blk.append(s)
    blocks.append(blk)
    return blocks
tot_str=0; cand=0; ex=[]
for t in texts.values():
    lines=[l.split('@')[0].strip() for l in t.splitlines()]
    for b in split_blocks(lines):
        for i,s in enumerate(b):
            ms=STR.match(s)
            if not ms: continue
            tot_str+=1
            r,off=ms.group(1),ms.group(2)
            for j in range(i+1,len(b)):
                t2=b[j]
                ml=LDR.match(t2)
                if ml and ml.group(1)==r and ml.group(2)==off:
                    cand+=1
                    if len(ex)<5: ex.append('%s | %s' % (s,t2))
                    break
                m2=STR.match(t2)
                if m2 and m2.group(2)==off: break
                dst=t2.split(',',1)[0].strip()
                if dst==r: break
print('units=%d STR[sp]=%d  same-reg reload candidates=%d' % (len(texts),tot_str,cand))
for e in ex: print('  ',e)
