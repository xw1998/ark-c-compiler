#!/usr/bin/env python3
"""Gate for the SSA register-machine emitter (-fopt-ssaemit, 0.9.1, S76).

This slice swaps the emission form rather than tuning the old one.  The
alpha5 register machine (-fopt-rmemit) still reads the stack machine's slot
model; S76 feeds the same RMIR layer in *value* form (ark_rmir_val, values
merged across blocks through RM_PHI) and then runs a small value-level
optimiser (sse_opt: copy propagation, constant folding, CSE, intra-block
redundant-load removal, dead-definition sweep) before reusing the alpha5
allocation and emission.  The text the emitter writes is then handed to the
shared text passes exactly as stack-machine text is -- eight passes that are
specific to the stack shape (vstack/regalloc/vreg/slotreg/frame/exit/ldhoist/
stackframe) stand down via g_rm_text.

HONEST HEADLINE: at S76 this slice was a measured LOSS in instruction count,
pinned rather than praised, and the pre-registered criterion in
docs/EXPR_MODEL.md S76.5 is recorded as NOT PASSED.  The S80 fixes (builtin
inlining, the far-offset guard, save-list padding) and the S81 slot-width
normalisation moved the same switch to 9,502 / 345,265: 95 instructions and
9,837 bytes below the stack machine.  The switch still stays out of the
default chain; -fopt-bot2 is the opt-in route that uses it.

What this gate pins:

  1. THE SWITCH ABSENT CHANGES NOTHING.  -fno-opt-ssaemit writes byte for
     byte the switch-off text: 9,597 instructions / 355,102 bytes on the
     95-unit corpus (the S17 stack the whole alpha series measured on).
  2. THE SWITCH IS WIRED -- AND A SMALL WIN IN COUNT.  The same line with
     -fopt-ssaemit is 9,502 instructions / 345,265 bytes: 95 instructions and
     9,837 bytes fewer.  144 of 212 functions are taken (the slice also
     admits volatile index loads/stores, which alpha5 refused); inside them
     the value optimiser and the shared text passes run.  Pinned so the
     number cannot drift silently and the next slice starts from the truth.
     The other 68 functions -- any whose value form ends in a join, i.e. an
     RM_PHI -- are refused outright *here*: the edge copy is wired for
     -fopt-bot2 only (S80), and a phi that names a register nobody writes is
     a miscompile, so the whole function falls back to the stack machine.
  3. THE EMITTER ACCOUNTS FOR ITSELF.  ARKCC_RMEMIT_STATS=1 must print one
     line per function and the corpus totals are pinned at 144 taken /
     68 left / 212 seen / 17,540 IR / 3,381 RMIR.  taken + left == seen.
  4. SEMANTICS DO NOT MOVE.  Eighteen fixtures run on the emulator in both
     arms; each arm must return what the C source says and both arms must
     leave the same RAM, so "equal and wrong" cannot pass.
  5. WHAT IT STILL DOES NOT MODEL IS UNTOUCHED.  Six shapes the emitter
     refuses by construction -- more than four parameters, varargs, floating
     point, a struct return, a user label, an indirect call -- must have their
     function's text byte-identical with and without the switch.  Three shapes
     it does model (a two-parameter leaf, a volatile index load on a
     plain-value base, and -- newly admitted by the S81 slot-width
     normalisation -- a volatile load through a pointer parameter) must
     differ, so the section comparison cannot pass by comparing nothing.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_SSA_EMIT=0 links and
     refuses -fopt-ssaemit by name (C3900U) instead of accepting and ignoring
     it, and that same build writes the fixture text the full build writes.

Usage: run_ssaemit_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H        # the shared corpus harness

FLAG = ['-fopt-ssaemit']
NOFLAG = ['-fno-opt-ssaemit']
STACK = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

# 1. the switch absent: the pinned stack.
# S108: the bitmask sweep runs before remat now, so the fold no longer masks
# one remat site on the stack (9,400 -> 9,374).
# S134: -fopt-litpool is part of H.BASE, and it now pools the link-time
# address constants instead of leaving every MOVW/MOVT pair in the
# stream, so both pins move (9,374 -> 9,280 instructions, 352,130 ->
# 351,951 bytes off; the switch-on arm shifts by the same pass).
WANT_OFF_INSNS = 9280
WANT_OFF_BYTES = 351951

# 2. the switch given: the pinned (worse) measurement.
WANT_ON_INSNS = 8731
WANT_ON_BYTES = 330471

# 3. the emitter's own accounting over the corpus.
WANT_TAKEN = 147
WANT_LEFT = 65
WANT_SEEN = 212
WANT_IR = 16697
WANT_RMIR = 3405

REFUSED_RE = re.compile(r'C3900U: (\S+) is not compiled into this build')

PRELUDE = r'''
typedef volatile int *OUTP;
#define OUT ((OUTP)0x20010000u)
'''

HELPER = 'void __arkcc_init_globals(void){}\n'

GLOBALS = r'''
int g_a, g_b;
int garr[8];
'''

# name, body, expected return value at the C level
PROGS = [
    ('leaf', 'int f(int a,int b,int c){int t=a+b;int u=t*c;return u-t;} '
             'int main(void){return f(3,4,5);}', 28),
    ('nested', 'int main(void){int a=2,b=3,c=4,d=5;'
               'return (a+b)*(c-d)+((a*b)-(c/d));}', 1),
    ('switch', 'int k(int x){switch(x){case 0:return 7;case 1:return 9;'
               'case 2:return 11;default:return 13;}} '
               'int main(void){return k(0)+k(1)*2+k(2)*3+k(9)*4;}', 110),
    ('bitfield', 'struct S{unsigned a:3;unsigned b:5;int c:4;}; '
                 'int main(void){struct S s; s.a=5;s.b=17;s.c=-3; '
                 'return (int)s.a+(int)s.b+s.c;}', 19),
    ('multiexit', 'int f(int x){if(x>10)return 1;if(x>5)return 2;'
                  'if(x>0)return 3;return 4;} '
                  'int main(void){return f(20)+f(7)*2+f(1)*3+f(-1)*4;}', 30),
    ('array', 'int main(void){int i,s=0;for(i=0;i<8;i++)garr[i]=i*3;'
              'for(i=0;i<8;i++)s+=garr[i];return s;}', 84),
    ('globals', 'int main(void){g_a=11;g_b=g_a*2;g_a=g_b+1;'
                'return g_a+g_b;}', 45),
    ('trunc', 'int main(void){int x=0x1FF; signed char c=(signed char)x; '
              'unsigned char u=(unsigned char)x; short sh=(short)0x12345678; '
              'return (int)c+(int)u+(int)(sh&0xFF);}', 374),
    ('postinc', 'int main(void){int i=0;OUT[0]=5;OUT[1]=6;'
                'return OUT[i++]+OUT[i++]*10;}', 65),
    ('loop', 'int main(void){int i=0,s=0;while(i<10){s+=i;i++;}return s;}', 45),
    ('dup', 'int main(void){int a,b;a=b=7;return a+b;}', 14),
    ('unary', 'int main(void){int a=5;'
              'return (-a)+(!a)+(!0)+(~a)+1;}', -9),
    ('charidx', 'int main(void){char buf[4];buf[0]=1;buf[1]=2;buf[2]=3;'
                'buf[3]=4;return buf[0]+buf[1]*2+buf[2]*3+buf[3]*4;}', 30),
    ('cond', 'int f(int a,int b){return a>b?a-b:b-a;} '
             'int main(void){return f(9,4)+f(2,7)*2;}', 15),
    ('voidret', 'int g; void set(int v){g=v+1;} '
                'int main(void){set(41);return g;}', 42),
    ('bitops', 'int main(void){int a=6,b=3;return (a&b)+(a|b)+(a^b);}', 14),
    ('cmpset', 'int f(int a,int b){return a<b;} '
               'int main(void){return f(1,2)*10+f(2,1);}', 10),
    ('volptr', 'int vp; int f(volatile int *p){return *p;} '
               'int main(void){vp=7;return f(&vp);}', 7),
    # S106: arguments past the fourth are homed from the caller's stack, so a
    # five-, six- and seven-parameter function is now modelled.  The shapes
    # below cover the three places a stacked word can land: straight into its
    # own register (p5), into the pool of a function that also makes a call and
    # so pushes ten words before reading it (p6call), and into a spill slot when
    # the value form runs out of registers (p5spill).
    ('p5', 'int f(int a,int b,int c,int d,int e){return a+2*b+3*c+4*d+5*e;} '
           'int main(void){return f(1,2,3,4,5);}', 55),
    ('p6call', 'int h(int x){return x*2;} '
               'int f(int a,int b,int c,int d,int e,int f6)'
               '{return h(a)+b+c+d+e+f6;} '
               'int main(void){return f(1,2,3,4,5,6);}', 22),
    ('p7', 'int f(int a,int b,int c,int d,int e,int g,int h2)'
           '{return a+b+c+d+e+g+h2;} '
           'int main(void){return f(10,20,30,40,50,60,70);}', 280),
    ('p5spill', 'int f(int a,int b,int c,int d,int e){int t=a;t=t*b;t=t+c;t=t*d;'
                't=t+e;t=t*a;t=t-b;t=t+c;t=t-d;t=t+e;return t;} '
                'int main(void){return f(1,2,3,4,5);}', 27),
]

# Shapes the emitter refuses by construction: (tag, function, body).
REFUSED = [
    ('variadic', 'f', 'int f(int n,...){return n;} '
                      'int main(void){return f(1,2,3);}'),
    ('floats', 'g', 'float g(float a){return a*2.0f;} '
                    'int main(void){return (int)g(3.0f);}'),
    ('structret', 'mk', 'struct S{int a,b;}; '
                        'struct S mk(int x){struct S s;s.a=x;s.b=x+1;'
                        'return s;} '
                        'int main(void){struct S s=mk(4);'
                        'return s.a+s.b;}'),
    ('userlabel', 'f', 'int f(int x){int r=0;'
                       'again: if(x>0){r+=x;x--;goto again;} return r;} '
                       'int main(void){return f(4);}'),
    ('indirect', 'main', 'int f(int x){return x+1;} '
                         'int main(void){int (*p)(int)=f;return p(41);}'),
]

# Positive control: a shape the emitter does model, so the section comparison
# above cannot pass by comparing nothing.
TAKEN_SHAPE = ('twoparams', 'f',
               'int f(int a,int b){return a*b+1;} '
               'int main(void){return f(6,7);}')

# The second positive control is the shape alpha5 refused and this slice
# admits: a volatile indexed load must now be taken, i.e. its text must
# differ.  The load goes through an array whose base and index are both
# plain values, which is exactly the case g_rme_admit_vol opens.
VOL_SHAPE = ('volarr', 'f',
             'volatile int arr[4]; int f(int i){return arr[i];} '
             'int main(void){arr[2]=7;return f(2);}')

# The third positive control was a negative control until S81: a volatile load
# through a pointer *parameter*.  It used to fall out because the parameter's
# frame slot carried width 0 and the slot test read width 0 as "not this
# form's business", so the address stayed a slot and the function was left to
# the stack machine.  Normalising width 0 to a word (which is what every other
# reader of that field already does) makes the parameter a value and admits
# the shape -- so it is now pinned as taken *and* executed below.  If the
# emitted text were wrong, the execution fixture fails, not just a text diff.
VOLPTR_SHAPE = ('volptr', 'f',
                'int v; int f(volatile int *p){return *p;} '
                'int main(void){v=7;return f(&v);}')

SMALL = r'''
int leaf(int a, int b) { return a * 3 + b; }
int pick(int a, int b) { return a > b ? a - b : b - a; }
'''

failures, skips = [], []

def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)

def count(res):
    """Instructions and bytes over a corpus_build() result."""
    insns = size = 0
    for txt in res.values():
        if not txt:
            continue
        size += len(txt.encode('utf-8'))
        for ln in txt.splitlines():
            if H.insn(ln)[0]:
                insns += 1
    return insns, size

def compile_to(arkcc, work, src, flags, tag):
    """-S a source with exactly `flags` (the harness BASE is not added)."""
    out = os.path.join(work, '%s.s' % tag)
    cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-S', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    rc, log = H.run(cmd, work)
    if rc != 0:
        return None, rc, log
    return H.read_text(out), rc, log

def sections(txt):
    """Split an assembly text into {function name: its text}."""
    out, cur, buf = {}, None, []
    for ln in txt.splitlines():
        if ln.startswith('.global '):
            if cur is not None:
                out[cur] = '\n'.join(buf)
            cur = ln.split()[1]
            buf = [ln]
            continue
        if cur is not None:
            buf.append(ln)
    if cur is not None:
        out[cur] = '\n'.join(buf)
    return out

def stats_of(arkcc, work, src, flags, tag):
    """Run one TU with ARKCC_RMEMIT_STATS=1 and sum the rmemit lines."""
    import subprocess
    out = os.path.join(work, '%s.s' % tag)
    cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-S', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(flags)
    env = dict(os.environ)
    env['ARKCC_RMEMIT_STATS'] = '1'
    p = subprocess.run(cmd, cwd=work, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        return None
    tot = {'taken': 0, 'left': 0, 'ir': 0, 'rmir': 0}
    seen_lines = 0
    for ln in p.stderr.splitlines():
        if not ln.startswith('rmemit '):
            continue
        w = ln.split()
        seen_lines += 1
        verdict = w[1]
        if verdict == 'taken':
            tot['taken'] += 1
        elif verdict == 'left':
            tot['left'] += 1
        else:
            return None
        for kv in w[3:]:
            k, _, v = kv.partition('=')
            if k == 'ir':
                tot['ir'] += int(v)
            elif k == 'rmir':
                tot['rmir'] += int(v)
    tot['seen'] = seen_lines
    return tot

def run_fixture(arkcc, work, tag, body):
    src = os.path.join(work, 're_%s.c' % tag)
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + HELPER + PRELUDE + GLOBALS + body)
    img, err = H.build_image(arkcc, work, src, list(H.BASE) + STACK,
                             're_a_' + tag)
    if img is None:
        return None, 'off arm: %s' % err
    st, ret_a, snap_a, det = H.run_image(img, snap_len=0x10200)
    if st != 'returned':
        return None, 'off arm %s %s' % (st, det)
    img, err = H.build_image(arkcc, work, src,
                             list(H.BASE) + STACK + FLAG, 're_b_' + tag)
    if img is None:
        return None, 'on arm: %s' % err
    st, ret_b, snap_b, det = H.run_image(img, snap_len=0x10200)
    if st != 'returned':
        return None, 'on arm %s %s' % (st, det)
    return (ret_a, snap_a, ret_b, snap_b), ''

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_ssaemit_')
    try:
        units = H.corpus_units()
        if len(units) < 90:
            print('FAIL  corpus too small: %d units' % len(units))
            return 2

        # --- 1 and 2: the switch absent and given, both pinned ------------
        print('--- the corpus, switch absent and switch given')
        off, errs = H.corpus_build(arkcc, work, STACK, 're_off', units)
        check(not errs, 'the 95-unit corpus builds without the switch',
              '%d failed' % len(errs))
        insns_off, bytes_off = count(off)
        check((insns_off, bytes_off) == (WANT_OFF_INSNS, WANT_OFF_BYTES),
              'without -fopt-ssaemit the stack is the pinned one',
              '%d insns / %d bytes (want %d / %d)'
              % (insns_off, bytes_off, WANT_OFF_INSNS, WANT_OFF_BYTES))

        noflag, errs = H.corpus_build(arkcc, work, STACK + NOFLAG,
                                      're_noflag', units)
        check(not errs and noflag == off,
              '-fno-opt-ssaemit writes byte for byte the switch-off text',
              '%d units differ' % sum(1 for k in off if off[k] != noflag.get(k)))

        on, errs = H.corpus_build(arkcc, work, STACK + FLAG, 're_on', units)
        check(not errs, 'the 95-unit corpus builds with the switch',
              '%d failed' % len(errs))
        insns_on, bytes_on = count(on)
        check((insns_on, bytes_on) == (WANT_ON_INSNS, WANT_ON_BYTES),
              'with -fopt-ssaemit the corpus is the pinned measurement '
              '(%+d insns: coverage is %d of %d functions)'
              % (WANT_ON_INSNS - WANT_OFF_INSNS, WANT_TAKEN, WANT_SEEN),
              '%d insns / %d bytes (want %d / %d)'
              % (insns_on, bytes_on, WANT_ON_INSNS, WANT_ON_BYTES))

        diff_units = [k for k in on if on[k] != off[k]]
        check(len(diff_units) > 0,
              'the switch really changes the text of some unit',
              '%d units differ' % len(diff_units))

        # --- 3: the emitter's own accounting ------------------------------
        print('--- accounting (ARKCC_RMEMIT_STATS=1)')
        tot = {'taken': 0, 'left': 0, 'ir': 0, 'rmir': 0, 'seen': 0}
        missing = 0
        for src in units:
            d = stats_of(arkcc, work, src, list(H.BASE) + STACK + FLAG, 're_st')
            if d is None:
                missing += 1
                continue
            for k in tot:
                tot[k] += d[k]
        check(missing == 0, 'every unit reports its rmemit lines',
              '%d silent' % missing)
        check((tot['taken'], tot['left'], tot['seen']) ==
              (WANT_TAKEN, WANT_LEFT, WANT_SEEN),
              'the corpus routing census is the pinned one',
              'taken=%d left=%d seen=%d (want %d / %d / %d)'
              % (tot['taken'], tot['left'], tot['seen'],
                 WANT_TAKEN, WANT_LEFT, WANT_SEEN))
        check(tot['taken'] + tot['left'] == tot['seen'],
              'taken + left == seen (every function is accounted for)',
              '%d + %d == %d' % (tot['taken'], tot['left'], tot['seen']))
        check((tot['ir'], tot['rmir']) == (WANT_IR, WANT_RMIR),
              'the corpus IR/RMIR totals are the pinned ones',
              'ir=%d rmir=%d (want %d / %d)'
              % (tot['ir'], tot['rmir'], WANT_IR, WANT_RMIR))
        # the report must be per-TU, not a counter left running across TUs
        small = os.path.join(work, 're_small.c')
        with open(small, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(SMALL)
        d1 = stats_of(arkcc, work, small, list(H.BASE) + STACK + FLAG, 're_s1')
        d2 = stats_of(arkcc, work, small, list(H.BASE) + STACK + FLAG, 're_s2')
        check(d1 is not None and d2 is not None and d1 == d2,
              'the report is per translation unit, not cumulative',
              '%s vs %s' % (d1, d2))
        check(d1 is not None and d1.get('seen', 0) > 0 and
              d1.get('taken', 0) > 0,
              'a leaf fixture is taken by the emitter', str(d1))

        # --- 4: semantics, both arms, against the C level -----------------
        print('--- semantics on %d fixtures' % len(PROGS))
        for name, body, want in PROGS:
            got, why = run_fixture(arkcc, work, name, body)
            if got is None:
                check(False, '%s: both arms run' % name, why)
                continue
            ret_a, snap_a, ret_b, snap_b = got
            want32 = want & 0xFFFFFFFF
            check(ret_a == want32,
                  '%s: the arm without the switch returns what C says' % name,
                  '%d' % ret_a if ret_a == want32 else
                  'got %d want %d' % (ret_a, want32))
            check(ret_b == want32,
                  '%s: the arm with the switch returns what C says' % name,
                  '%d' % ret_b if ret_b == want32 else
                  'got %d want %d' % (ret_b, want32))
            check(snap_a == snap_b,
                  '%s: both arms leave the same RAM' % name)

        # the comparator is not a rubber stamp: a wrong `want` must fail
        got, why = run_fixture(arkcc, work, 'dup', PROGS[10][1])
        check(got is not None and
              got[2] != ((PROGS[10][2] + 1) & 0xFFFFFFFF),
              'the semantic comparator rejects a wrong expectation')

        # --- 5: what the emitter does not model is untouched ---------------
        print('--- refused shapes leave their function byte-identical')
        for tag, fn, body in REFUSED:
            src = os.path.join(work, 'rx_%s.c' % tag)
            with open(src, 'w', newline='\n', encoding='utf-8') as fh:
                fh.write(H.STARTUP + HELPER + body)
            a, rc, log = compile_to(arkcc, work, src, STACK, 'rx_a_' + tag)
            b, rc2, log2 = compile_to(arkcc, work, src, STACK + FLAG,
                                      'rx_b_' + tag)
            if a is None or b is None:
                check(False, '%s: both arms compile' % tag,
                      (log or log2 or '?').strip().splitlines()[0][:120])
                continue
            check(sections(a).get(fn) == sections(b).get(fn),
                  '%s: %s() is untouched by the switch' % (tag, fn))

        tag, fn, body = TAKEN_SHAPE
        src = os.path.join(work, 'rx_%s.c' % tag)
        with open(src, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + HELPER + body)
        a, rc, log = compile_to(arkcc, work, src, STACK, 'rx_a_' + tag)
        b, rc2, log2 = compile_to(arkcc, work, src, STACK + FLAG,
                                  'rx_b_' + tag)
        ok = a is not None and b is not None
        check(ok and sections(a).get(fn) != sections(b).get(fn),
              'a shape the emitter does model does change (positive control)')

        tag, fn, body = VOL_SHAPE
        src = os.path.join(work, 'rx_%s.c' % tag)
        with open(src, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + HELPER + body)
        a, rc, log = compile_to(arkcc, work, src, STACK, 'rx_a_' + tag)
        b, rc2, log2 = compile_to(arkcc, work, src, STACK + FLAG,
                                  'rx_b_' + tag)
        ok = a is not None and b is not None
        check(ok and sections(a).get(fn) != sections(b).get(fn),
              'a volatile index load is now taken (newly admitted shape)')

        tag, fn, body = VOLPTR_SHAPE
        src = os.path.join(work, 'rx_%s.c' % tag)
        with open(src, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + HELPER + body)
        a, rc, log = compile_to(arkcc, work, src, STACK, 'rx_a_' + tag)
        b, rc2, log2 = compile_to(arkcc, work, src, STACK + FLAG,
                                  'rx_b_' + tag)
        ok = a is not None and b is not None
        check(ok and sections(a).get(fn) != sections(b).get(fn),
              'a volatile load through a pointer parameter is now taken')

        # --- 5b: the stacked-parameter path really fires (S106) ---------
        # The four fixtures above only prove the answers agree; a refusal
        # would agree too.  This one reads the 6-parameter function's text:
        # it must differ from the incumbent -- and the value form must load
        # its fifth word from the frame the prologue built: the offset must be
        # four bytes per pushed word (S113 let r0/r1 join the pool, so two
        # parameters now stay where they arrive and the push list is shorter).
        import re as _re
        body = ('int h(int x){return x*2;} '
                'int f(int a,int b,int c,int d,int e,int f6)'
                '{return h(a)+b+c+d+e+f6;} '
                'int main(void){return f(1,2,3,4,5,6);}')
        src = os.path.join(work, 'rx_stackarg.c')
        with open(src, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + HELPER + body)
        a, _, _ = compile_to(arkcc, work, src, STACK, 'rx_sa_a')
        b, _, _ = compile_to(arkcc, work, src, STACK + FLAG, 'rx_sa_b')
        fa = sections(a).get('f', '') if a else ''
        fb = sections(b).get('f', '') if b else ''
        check(bool(fa) and bool(fb) and fa != fb,
              'a five-argument function is now taken by the value form')
        _m = _re.search(r'PUSH \{([^}]*)\}', fb)
        _pushed = len([x for x in _m.group(1).split(',') if x.strip()]) if _m else 0
        check(_pushed > 0 and
              bool(_re.search(r'LDR r\d+, \[sp, #%d\]' % (4 * _pushed), fb)),
              'the fifth word is homed from the caller stack at [sp, #%d]'
              % (4 * _pushed))

        # --- 6: cropped out, refused -------------------------------------
        print('--- crop -DARKCC_FEATURE_SSA_EMIT=0')
        trimmed, why = H.build_arkcc(work, ['-DARKCC_FEATURE_SSA_EMIT=0'],
                                     'arkcc_no_ssaemit')
        check(trimmed is not None, 'the rmemit crop links into a working arkcc',
              why)
        if trimmed is not None:
            _, rc, log = compile_to(trimmed, work, small, FLAG, 're_refuse')
            check(rc != 0 and 'C3900U' in log and '-fopt-ssaemit' in log,
                  'the crop refuses -fopt-ssaemit by name', 'rc=%d' % rc)

            fx, rc, log = compile_to(trimmed, work, small, STACK,
                                     're_crop_small')
            full, rc2, _ = compile_to(arkcc, work, small, STACK,
                                      're_full_small')
            check(fx is not None and fx == full,
                  'the cropped build writes the same fixture text')
            real = units[0]
            fx, rc, log = compile_to(trimmed, work, real, STACK,
                                     're_crop_real')
            full, rc2, _ = compile_to(arkcc, work, real, STACK,
                                      're_full_real')
            check(fx is not None and fx == full,
                  'the cropped build writes the same %s text'
                  % os.path.basename(real))
            # not a rubber stamp: the full build accepts the switch
            txt, rc, log = compile_to(arkcc, work, small, STACK + FLAG,
                                      're_full_take')
            check(rc == 0 and txt is not None,
                  'the full build accepts -fopt-ssaemit', 'rc=%d' % rc)
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)

    print()
    if failures:
        print('FAILED %d check(s):' % len(failures))
        for f in failures:
            print('  - %s' % f)
        return 1
    print('all checks passed')
    return 0

if __name__ == '__main__':
    sys.exit(main())
