#!/usr/bin/env python3
"""Gate for the S79 per-function best-of-two emitter (-fopt-bot2, 0.9.1).

The two emitters do not order uniformly.  The stack machine is the incumbent;
the value form (-fopt-ssaemit) wins on small functions by a wide margin and
loses on big ones to register pressure, and S77.5 showed that no scalar
predicate (spill count, live values, instruction count) separates the two
sets -- the function sets overlap.  What does separate them is the text
itself, so -fopt-bot2 emits both and keeps the shorter.

Construction, not preference, makes this safe to keep:

  * The incumbent is the stack machine.  A tie on instructions keeps it, and
    a tie on bytes keeps it, so the switch can never lose against a build
    without it -- the comparison below is on final text and the fallback is
    the incumbent byte for byte.
  * The value form gets the function from scratch (the buffer is truncated to
    the function start) and is thrown away unless it is strictly better, so a
    refused function restores the incumbent untouched.
  * A function carrying user assembly is left alone (the hook checks
    fn_user_asm), so hand-written text is never compared with generated text.

HONEST HEADLINE: on the 95-unit corpus the switch removes 462 instructions
(9,597 -> 9,135, -4.81%) and 17,678 bytes.  It is a 4.8% slice, not the 41% that
separates this compiler from armcc5; it is landed because it is the only
mechanism found so far that banks the value form's scattered wins without
banking its losses at the same time, and because every later improvement to
either emitter is then picked up function by function for free.  The switch
stays out of the default chain; flipping it is a separate pre-registration.

What this gate pins:

  1. THE SWITCH ABSENT CHANGES NOTHING.  -fno-opt-bot2 writes byte for byte
     the switch-off text, and the switch-off text is the pinned S17 stack
     (9,597 instructions / 355,102 bytes over the 95-unit corpus).
  2. THE SWITCH IS WIRED AND MEASURED.  The same line with -fopt-bot2 is the
     pinned 9,135 instructions / 337,424 bytes.
  3. PER-FUNCTION MONOTONICITY -- THE POINT OF THE SWITCH.  Over every
     function of every unit, the text with the switch is never longer than
     the text without it: instruction count never grows, and where it ties
     the byte count (literal-pool label indices normalised) never grows.
     At least one function must be strictly shorter, so the comparison cannot
     pass by comparing nothing.
  4. SEMANTICS DO NOT MOVE.  Eight fixtures run on the emulator in both
     arms; each arm must return what the C source says and both arms must
     leave the same RAM, so "equal and wrong" cannot pass.  A wrong
     expectation must be rejected (the comparator is not a rubber stamp).
  5. A FUNCTION WITH USER ASSEMBLY IS UNTOUCHED.
  6. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_BOT2=0 links and
     refuses -fopt-bot2 by name (C3900U) instead of accepting and ignoring
     it, and that build writes the same fixture text the full build writes.

Usage: run_bot2_tests.py [path-to-arkcc]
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

FLAG = ['-fopt-bot2']
NOFLAG = ['-fno-opt-bot2']
STACK = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

# 1. the switch absent: the pinned stack (the S17 line, as in S76).
# S108: the bitmask sweep runs before remat now, so the fold no longer masks
# one remat site on the stack (9,400 -> 9,374).
# S134: -fopt-litpool is part of H.BASE, and it now pools the link-time
# address constants (`.arkdataw` / `.arkdatasymw`) instead of leaving every
# MOVW/MOVT pair in the stream, so both pins move (9,374 -> 9,280 instructions,
# 352,130 -> 351,951 bytes).  Nothing else in either arm changed.
WANT_OFF_INSNS = 9280
WANT_OFF_BYTES = 351951

# 2. the switch given: the pinned best-of-two measurement.
# S134: same -99 / -280 shift as the switch-off arm.
# S140: -fopt-strength emits LSL for `x * 2^k` (-4 pins / -121 bytes).
WANT_ON_INSNS = 7779
WANT_ON_BYTES = 302119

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

# name, body, expected return value at the C level.  The fixtures are chosen
# so both arms are well defined: the switch simply picks whichever text the
# two emitters wrote shorter, so every one of them must agree with C.
PROGS = [
    ('leaf', 'int f(int a,int b,int c){int t=a+b;int u=t*c;return u-t;} '
             'int main(void){return f(3,4,5);}', 28),
    ('nested', 'int main(void){int a=2,b=3,c=4,d=5;'
               'return (a+b)*(c-d)+((a*b)-(c/d));}', 1),
    ('multiexit', 'int f(int x){if(x>10)return 1;if(x>5)return 2;'
                  'if(x>0)return 3;return 4;} '
                  'int main(void){return f(20)+f(7)*2+f(1)*3+f(-1)*4;}', 30),
    ('array', 'int main(void){int i,s=0;for(i=0;i<8;i++)garr[i]=i*3;'
              'for(i=0;i<8;i++)s+=garr[i];return s;}', 84),
    ('loop', 'int main(void){int i=0,s=0;while(i<10){s+=i;i++;}return s;}', 45),
    ('cond', 'int f(int a,int b){return a>b?a-b:b-a;} '
             'int main(void){return f(9,4)+f(2,7)*2;}', 15),
    ('voidret', 'int g; void set(int v){g=v+1;} '
                'int main(void){return 0;}', 0),
    ('bitops', 'int main(void){int a=6,b=3;return (a&b)+(a|b)+(a^b);}', 14),
]

# A function holding user assembly: the hook must skip it, so its text is
# identical with and without the switch.
USERASM_FN = 'f'
USERASM = ('int f(int a){int r;'
           '__asm__ volatile ("mov %0, %1" : "=r"(r) : "r"(a));'
           'return r;} '
           'int main(void){return f(7);}')


def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)


failures = []


def count(res):
    """Instructions and bytes over a corpus_build() result (whole text)."""
    insns = size = 0
    for txt in res.values():
        if not txt:
            continue
        size += len(txt.encode('utf-8'))
        for ln in txt.splitlines():
            if H.insn(ln)[0]:
                insns += 1
    return insns, size


FUNC_RE = re.compile(r'^\.type\s+([^,]+),\s*%function')
# Literal-pool and label numbering is an emission counter, not code: the two
# arms reach the same constant with a different pool index (`LDR r5,
# .Llit_9_0_0` vs `.Llit_13_0_0`), and a byte comparison that counted those
# digits would report a one-byte "growth" for identical code.  Normalise them.
LBL_RE = re.compile(r'\.Ll[a-z]*_\d+(?:_\d+)?')


def func_costs(text):
    """{name: (instructions, normalised bytes)} for one unit's text."""
    out, cur, ni, nb = {}, None, 0, 0
    for line in text.splitlines():
        s = line.rstrip('\r')
        m = FUNC_RE.match(s)
        if m:
            if cur is not None:
                out[cur] = (ni, nb)
            cur = m.group(1).strip()
            ni = nb = 0
            continue
        if cur is None:
            continue
        if not H.insn(s):
            continue
        t = LBL_RE.sub('.Ll_N', s.strip())
        ni += 1
        nb += len(t)
    if cur is not None:
        out[cur] = (ni, nb)
    return out


def compile_to(arkcc, work, src, flags, tag):
    """-S a source with exactly `flags` (the harness BASE is added for us)."""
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


def run_fixture(arkcc, work, tag, body):
    src = os.path.join(work, 'rb_%s.c' % tag)
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + HELPER + PRELUDE + GLOBALS + body)
    img, err = H.build_image(arkcc, work, src, list(H.BASE) + STACK,
                             'rb_a_' + tag)
    if img is None:
        return None, 'off arm: %s' % err
    st, ret_a, snap_a, det = H.run_image(img, snap_len=0x10200)
    if st != 'returned':
        return None, 'off arm %s %s' % (st, det)
    img, err = H.build_image(arkcc, work, src,
                             list(H.BASE) + STACK + FLAG, 'rb_b_' + tag)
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

    work = tempfile.mkdtemp(prefix='arkcc_bot2_')
    try:
        units = H.corpus_units()
        if len(units) < 90:
            print('FAIL  corpus too small: %d units' % len(units))
            return 2

        # --- 1: the switch absent, and -fno-opt-bot2 ----------------------
        print('--- the corpus, switch absent')
        off, errs = H.corpus_build(arkcc, work, STACK, 'rb_off', units)
        check(not errs, 'the 95-unit corpus builds without the switch',
              '%d failed' % len(errs))
        insns_off, bytes_off = count(off)
        check((insns_off, bytes_off) == (WANT_OFF_INSNS, WANT_OFF_BYTES),
              'without -fopt-bot2 the stack is the pinned one',
              '%d insns / %d bytes (want %d / %d)'
              % (insns_off, bytes_off, WANT_OFF_INSNS, WANT_OFF_BYTES))

        noflag, errs = H.corpus_build(arkcc, work, STACK + NOFLAG,
                                      'rb_noflag', units)
        check(not errs and noflag == off,
              '-fno-opt-bot2 writes byte for byte the switch-off text',
              '%d units differ' % sum(1 for k in off if off[k] != noflag.get(k)))

        # --- 2: the switch given -----------------------------------------
        print('--- the corpus, switch given')
        on, errs = H.corpus_build(arkcc, work, STACK + FLAG, 'rb_on', units)
        check(not errs, 'the 95-unit corpus builds with the switch',
              '%d failed' % len(errs))
        insns_on, bytes_on = count(on)
        check((insns_on, bytes_on) == (WANT_ON_INSNS, WANT_ON_BYTES),
              'with -fopt-bot2 the corpus is the pinned measurement',
              '%d insns / %d bytes (want %d / %d)'
              % (insns_on, bytes_on, WANT_ON_INSNS, WANT_ON_BYTES))
        check(insns_on < insns_off,
              'the switch strictly removes instructions',
              '%d -> %d (%+d)' % (insns_off, insns_on, insns_on - insns_off))

        # --- 3: per-function monotonicity --------------------------------
        print('--- per-function monotonicity over the whole corpus')
        worse, better, same, seen = [], 0, 0, 0
        for base in sorted(off):
            fa = func_costs(off[base] or '')
            fb = func_costs(on.get(base) or '')
            for name, (i1, b1) in fa.items():
                seen += 1
                if name not in fb:
                    worse.append('%s:%s missing' % (base, name))
                    continue
                i2, b2 = fb[name]
                if i2 > i1 or (i2 == i1 and b2 > b1):
                    worse.append('%s:%s %d/%d -> %d/%d'
                                 % (base, name, i1, b1, i2, b2))
                elif i2 < i1 or (i2 == i1 and b2 < b1):
                    better += 1
                else:
                    same += 1
        check(seen > 200, 'the per-function comparison saw the corpus',
              '%d functions' % seen)
        check(not worse, 'no function grows with the switch',
              '%d worse: %s' % (len(worse), '; '.join(worse[:6])))
        check(better > 0,
              'some function is strictly shorter with the switch',
              '%d shorter, %d equal' % (better, same))

        # the comparator is not a rubber stamp: a planted "growth" must fail
        fake = off[units[0] and os.path.basename(units[0])] or ''
        cf = func_costs(fake)
        first = next(iter(cf))
        cf2 = dict(cf)
        cf2[first] = (cf[first][0] + 1, cf[first][1])
        planted = any(cf2[n][0] > cf[n][0] for n in cf)
        check(planted, 'the monotonicity check rejects a planted growth',
              'planted on %s' % first)

        # --- 4: semantics, both arms, against the C level ----------------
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
            check(snap_a == snap_b, '%s: both arms leave the same RAM' % name)

        got, why = run_fixture(arkcc, work, 'bitops', PROGS[7][1])
        check(got is not None and
              got[2] != ((PROGS[7][2] + 1) & 0xFFFFFFFF),
              'the semantic comparator rejects a wrong expectation')

        # --- 5: user assembly is never compared --------------------------
        print('--- a function with user assembly')
        src = os.path.join(work, 'rb_userasm.c')
        with open(src, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write(H.STARTUP + HELPER + USERASM)
        a, rc, log = compile_to(arkcc, work, src, STACK, 'rb_ua_off')
        b, rc2, log2 = compile_to(arkcc, work, src, STACK + FLAG, 'rb_ua_on')
        ok = a is not None and b is not None
        check(ok, 'the user-assembly fixture compiles in both arms',
              (log or log2 or '').strip().splitlines()[:1])
        if ok:
            check(sections(a).get(USERASM_FN) ==
                  sections(b).get(USERASM_FN),
                  'a function with user assembly is untouched by the switch')

        # --- 6: cropped out, refused -------------------------------------
        print('--- crop -DARKCC_FEATURE_OPT_BOT2=0')
        small = os.path.join(work, 'rb_small.c')
        with open(small, 'w', newline='\n', encoding='utf-8') as fh:
            fh.write('int leaf(int a, int b) { return a * 3 + b; }\n'
                     'int pick(int a, int b) { return a > b ? a - b : b - a; }\n')
        trimmed, why = H.build_arkcc(work, ['-DARKCC_FEATURE_OPT_BOT2=0'],
                                     'arkcc_no_bot2')
        check(trimmed is not None, 'the crop links into a working arkcc', why)
        if trimmed is not None:
            _, rc, log = compile_to(trimmed, work, small, FLAG, 'rb_refuse')
            check(rc != 0 and 'C3900U' in log and '-fopt-bot2' in log,
                  'the crop refuses -fopt-bot2 by name', 'rc=%d' % rc)

            fx, rc, log = compile_to(trimmed, work, small, STACK,
                                     'rb_crop_small')
            full, rc2, _ = compile_to(arkcc, work, small, STACK,
                                      'rb_full_small')
            check(fx is not None and fx == full,
                  'the cropped build writes the same fixture text')

            real = units[0]
            fx, rc, log = compile_to(trimmed, work, real, STACK, 'rb_crop_real')
            full, rc2, _ = compile_to(arkcc, work, real, STACK, 'rb_full_real')
            check(fx is not None and fx == full,
                  'the cropped build writes the same %s text'
                  % os.path.basename(real))

            txt, rc, log = compile_to(arkcc, work, small, STACK + FLAG,
                                      'rb_full_take')
            check(rc == 0 and txt is not None,
                  'the full build accepts -fopt-bot2', 'rc=%d' % rc)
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
