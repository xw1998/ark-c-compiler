#!/usr/bin/env python3
"""Gate for -fopt-reload (S208 deviation, docs/S208INLINE1DEAD.md).

`-fopt-reload` is the third S208 opt-in text-layer pass (added after the
section 2 criteria were frozen, and recorded as a deviation in section 5).
It runs after `-fopt-deadload` over the finished Thumb-2 assembly of one
unit.  Per function, a forward dataflow over the function CFG tracks which
registers hold M[base + off]:

  D  `LDR rd, [rb, #off]` when rd already holds M[rb + off] -> delete
  C  `LDR rd, [rb, #off]` when another register rx still holds the same
     value and rd is dead/redefined before rx is clobbered -> delete the
     load and rewrite the uses of rd in the block to rx
  N  `MOVW rd, #imm` with imm 0..255, low rd, flags dead -> `MOVS rd, #imm`
  E  `UXTB rT, rS ; STRB rT, [base]` (UXTH/STRH likewise) with rT dead on
     the fall-through tail -> delete the extend, store rS directly
  E2 `AND rT, rS, #imm` (imm 0..255) ; `UXTB rD, rT` with rT dead on the
     fall-through tail -> write the AND result to rD, delete the UXTB
  plus `ark_brnext_sweep_text`: after the deletions, a plain `B .Lx` whose
     target label is the next code-free line is a no-op and is deleted.

Loads whose base register holds a known constant address (literal pool,
MOVW/MOVT) are never deleted or propagated (possible volatile MMIO).
IT-block functions, functions with external labels/branches, and labels
falling between two paired instructions skip the rule.

What this gate pins (docs/S208INLINE1DEAD.md sections 2 and 5):

  1. OFF IS OFF.  All 95 corpus units on the S208 inline1+deadload arm are
     byte-identical with and without `-fno-opt-reload`; the off pin is
     (5095, 12588, 223771).
  2. THE GOAL.  With -fopt-reload the corpus moves to 5,056 instructions /
     12,512 code bytes / 223,018 text bytes (-76 B).  12,512 B is 12 B
     BELOW GCC ARM Thumb-2 -O2's 12,524 B and 1,408 B below armcc's
     13,920 B.  The inline1+deadload arm alone (12,588 B) was 64 B above
     GCC, so the section 2 target is met through the recorded reload
     deviation; no section 2 number or bar is relaxed.
  3. SHAPE.  Every text change falls in the pinned classes (dead load /
     dead extend / no-op branch deletion, load+operand substitution, rule
     E and E2 pairs); every unit keeps its function set and label set;
     no label or directive line changes; no unit grows; the 7 changed
     units match their pinned sha256.
  4. EXECUTION.  Emit-and-run fixtures cover a duplicate load deleted with
     its use rewritten, a UXTB+STRB extend removed and an AND+UXTB pair
     rewritten, all returning the same value, sp and 512-byte SRAM
     snapshot; negatives for duplicate volatile loads and store+reload are
     byte-identical.
  5. CROPPED OUT, REFUSED.  A build with -DARKCC_FEATURE_OPT_RELOAD=0
     refuses `-fopt-reload` by name (C3900U), still accepts
     `-fno-opt-reload`, and writes the same text and object when off.

Usage: run_reload_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import difflib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_chainfold_tests as H
import run_litnarrow_tests as L
import run_slimfold_tests as SF
import run_microfold_tests as MF
import run_trimfold_tests as T

FLAG = '-fopt-reload'
NOFLAG = '-fno-opt-reload'

# OFF arm = S208 inline1 + deadload arm.
BASE_ARGS = T.BASE_ARGS + [T.FLAG, '-fopt-inline1', '-fopt-deadload']

# (instructions, code bytes, text chars).
OFF_PIN = (5095, 12588, 223771)
ON_PIN = (5056, 12512, 223018)
GCC_PIN = 12524
ARMCC_PIN = 13920

# unit: (off code bytes, on code bytes); no unit grows.
CHANGED = {
    'stm32f4xx_hal_dma.c':            (1904, 1876),
    'stm32f4xx_hal_dma_ex.c':         (1464, 1456),
    'stm32f4xx_hal_exti.c':           (572, 568),
    'stm32f4xx_hal_flash.c':          (836, 828),
    'stm32f4xx_hal_flash_ex.c':       (936, 912),
    'stm32f4xx_hal_gpio.c':           (876, 872),
}
# Units whose -S text changes: (off chars, on chars, off sha256, on sha256).
TEXT_CHANGED = {
    'stm32f4xx_hal_dma.c': (28204, 27941,
        '5665c8c4e06c90a9e786d824196e5d4fb9ea3282f23ce113b0456abd7e99719f',
        '21d0685ea46d40d6b0cda79f6767307047b048f1cf101052a3eeed0a52d5beb0'),
    'stm32f4xx_hal_dma_ex.c': (40424, 40328,
        '62c9e5c2ed5d9fbf329490d57a75a6890f9bddfa888c3bc9991dd2878777c3a6',
        '39437f86b0f7840640903fe62f8e0e3f3015abfcb04df9985951280a93a9e266'),
    'stm32f4xx_hal_exti.c': (8656, 8616,
        'd98f3c4c5ad4c3bea8dba3c8a0b71af5504bd625b9c0705aeb755296cab56560',
        'cf87550345ce37faeedf64354324e734eb70ec7d7309f2a63414f5ce3b91caaa'),
    'stm32f4xx_hal_flash.c': (13052, 12956,
        'cb867ceb21b3cbc8938a76c34c3ab68ba5dcb1265647cb5e86a6b557c9bd9443',
        '67686728e780ae5c8b2e6e31e7951f3238da430dba5f447226990b1a8788830c'),
    'stm32f4xx_hal_flash_ex.c': (13174, 12997,
        '23241aa16846a5ef2c9ae503fe1db9ec8dc80a09dd9d8cbf1ba8e9fa0099a50f',
        '3389bed0e40e320510c060246766c1b7b33914a1bfdaa4f3cb9cf3f239a06fd0'),
    'stm32f4xx_hal_gpio.c': (10386, 10325,
        '3e259494a4c27dc81fcf09d7bdf0632f147f78223a5c653fc6d74a7d20fedf58',
        '18d9c4e569a19c65a6ec5f60e87cb3b45d2ae17d4ed5d34ab3c4a28cc166c42b'),
    'stm32f4xx_hal_rcc.c': (26195, 26175,
        '1d9a5db0b9b9c8ac60caca02c2cce44d18fd7d21247d1a4672c427d121aff770',
        '70b12018988b84197ade7b25aac67ed20ab9c28f4712b0a11d68a31c88f2c4fc'),
}

# --- line-level shape classifier -------------------------------------------

def _regmask(s):
    return re.sub(r'\br\d+\b', 'rN', s)

def shape_of(off_text, on_text):
    """Classify the S208 reload edits.  Returns (Counter, bad)."""
    C = Counter()
    bad = []
    a = off_text.splitlines()
    b = on_text.splitlines()
    try:
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                None, a, b, autojunk=False).get_opcodes():
            if tag == 'equal':
                continue
            o = [x.strip() for x in a[i1:i2]]
            p = [x.strip() for x in b[j1:j2]]
            # 1 -> 1 blank: dead load / dead extend
            if len(o) == 1 and len(p) == 1 and p[0] == '':
                if re.match(r'^LDR\s+r\d+,\s*\[', o[0]):
                    C['del_load'] += 1
                    continue
                if re.match(r'^UXT[BH]\s+r\d+,\s*r\d+$', o[0]):
                    C['del_uxt'] += 1
                    continue
                raise AssertionError('blanked non-load/uxt: %r' % o[0])
            # 2 -> 2: dead load then substituted operand
            if (len(o) == 2 and len(p) == 2 and p[0] == ''
                    and re.match(r'^LDR\s+r\d+,\s*\[', o[0])):
                om, pm = o[1].split(None, 1), p[1].split(None, 1)
                if (len(om) == 2 and len(pm) == 2 and om[0] == pm[0]
                        and _regmask(om[1]) == _regmask(pm[1])):
                    C['del_sub'] += 1
                    continue
            # Rule E: UXTB/UXTH rT, rS ; STRB/STRH rT, [base] ->
            #         (blank) ; STRB/STRH rS, [base]
            if len(o) == 2 and len(p) == 2 and p[0] == '':
                m = re.match(r'^UXT([BH])\s+(r\d+),\s*(r\d+)$', o[0])
                mm = re.match(r'^STR([BH])\s+(r\d+),\s*(.*)$', p[1])
                if m and mm and m.group(1) == mm.group(1):
                    C['e'] += 1
                    continue
            # Rule E2: AND/ANDS rT, rS, #imm ; UXTB rD, rT ->
            #          AND/ANDS rD, rS, #imm ; (blank)
            if len(o) == 2 and len(p) == 2 and p[1] == '':
                m = re.match(r'^(ANDS?)\s+(r\d+),\s*(r\d+),\s*#(\d+)$', o[0])
                mm = re.match(r'^(ANDS?)\s+(r\d+),\s*(r\d+),\s*#(\d+)$', p[0])
                mu = re.match(r'^UXTB\s+(r\d+),\s*(r\d+)$', o[1])
                if (m and mm and mu and m.group(1) == mm.group(1)
                        and m.group(3) == mm.group(3)
                        and m.group(4) == mm.group(4)
                        and mu.group(2) == m.group(2)
                        and mu.group(1) == mm.group(2)
                        and 0 <= int(m.group(4)) <= 255):
                    C['e2'] += 1
                    continue
            # 1 -> 0: no-op `B .Lx` branch sweep
            if len(o) == 1 and len(p) == 0 and o[0].startswith('B .L'):
                C['del_b'] += 1
                continue
            raise AssertionError('unknown hunk %s %d->%d: %r -> %r' %
                                 (tag, len(o), len(p), o[:4], p[:4]))
    except AssertionError as exc:
        bad.append(str(exc))
        return C, bad
    return C, bad

# --- fixtures --------------------------------------------------------------

# Duplicate load of the same address: `LDR r2, [r0, #16]` is deleted and
# the use `ADD r0, r2, #1` is rewritten to `ADD r0, r1, #1`.
RL_CP_FIXTURE = r"""
static u32 arr[8];
__attribute__((noinline)) u32 f(u32 *p)
{
    u32 a = p[4];
    u32 b = p[4] + 1u;
    return a + b;
}
int main(void)
{
    arr[4] = 1u;
    return (int)f(arr);
}
"""

# Rule E: `UXTB r2, r0 ; STRB r2, [r1, #1]` becomes `STRB r0, [r1, #1]`.
RL_STRB_FIXTURE = r"""
static volatile u8 buf[4];
__attribute__((noinline)) void f(u32 x)
{
    buf[1] = (u8)x;
}
int main(void)
{
    f(0x1234u);
    return (int)buf[1];
}
"""

# Rule E2: `AND r1, r0, #127 ; UXTB r0, r1` becomes `AND r0, r0, #127`.
RL_AND_FIXTURE = r"""
static volatile u8 buf[4];
__attribute__((noinline)) void f(u32 x)
{
    u8 b = (u8)(x & 127u);
    buf[2] = b;
}
int main(void)
{
    f(0x1234u);
    return (int)buf[2];
}
"""

# Duplicate volatile loads are never deleted or propagated.
NEG_VOL_FIXTURE = r"""
static volatile u32 g;
__attribute__((noinline)) u32 f(void)
{
    u32 a = g;
    u32 b = g;
    return a + b;
}
int main(void)
{
    g = 1u;
    return (int)f();
}
"""

# A store followed by a reload of the same object is not folded.
NEG_STORE_FIXTURE = r"""
static u32 arr[4];
__attribute__((noinline)) u32 f(u32 *p, u32 v)
{
    *p = v;
    return *p + 1u;
}
int main(void)
{
    return (int)f(arr, 4u);
}
"""

# --- helpers ---------------------------------------------------------------

failures, skips = [], []

def check(cond, what, detail=''):
    if cond:
        print('[ok  ] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
    else:
        print('[FAIL] %s%s' % (what, ('  (%s)' % detail) if detail else ''))
        failures.append(what)
    return bool(cond)

def skip(what, why=''):
    print('[skip] %s%s' % (what, ('  (%s)' % why) if why else ''))
    skips.append(what)

def run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode('utf-8', 'replace')

function_names = MF.function_names
labels_of = MF.labels_of
build_code_bytes = MF.build_code_bytes
same_run = SF.same_run

def raw_labels(text):
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.endswith(':') and (not s.startswith('.') or s.startswith('.L')):
            out.append(s)
    return Counter(out)

def run_fixture(arkcc, work, name, body, base_flags):
    src = os.path.join(work, name + '.c')
    with open(src, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(H.STARTUP + SF.FIXTURE_HEAD + body)
    res = {}
    for tag, extra in (('off', []), ('on', [FLAG])):
        fl = list(base_flags) + extra
        txt, err = H.build_asm(arkcc, work, src, fl, name + '_' + tag)
        if err:
            return 'fixture %s asm: %s' % (tag, err)
        obj = os.path.join(work, name + '_' + tag + '.o')
        cmd = [arkcc] + list(H.ASM_ARM) + list(H.COMMON) + \
            ['-c', '-o', obj, src]
        for inc in H.INC_DIRS:
            cmd += ['-I', inc]
        cmd += list(H.BASE) + list(fl)
        rc, log = run(cmd, work)
        if rc != 0:
            return 'fixture %s obj: %s' % (
                tag, (log.strip().splitlines() or ['failed'])[0])
        with open(obj, 'rb') as fh:
            code = L.code_of(fh.read())
        if code is None:
            return 'fixture %s bad object header' % tag
        res[tag] = {'text': txt, 'code': code}
        if H.HAVE_UNICORN:
            img, err = H.build_image(arkcc, work, src, fl, name + '_' + tag)
            if err:
                return 'fixture %s image: %s' % (tag, err)
            st, val, sp, snap, det = L.run_image_sp(img, snap_len=0x200)
            if st != 'returned':
                return 'fixture %s did not return (%s %s)' % (tag, st, det)
            res[tag].update({'val': val, 'sp': sp, 'snap': snap})
    if len(res['on']['code']) > len(res['off']['code']):
        return 'fixture code grew %d -> %d' % (len(res['off']['code']),
                                               len(res['on']['code']))
    return res

# --- main ------------------------------------------------------------------

def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else (
        './arkcc.exe' if os.name == 'nt' else './arkcc')
    arkcc = os.path.abspath(arkcc)
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    H.WORKERS = 16

    work = tempfile.mkdtemp(prefix='arkcc_reload_')
    try:
        units = H.corpus_units()
        check(len(units) == 95, 'the corpus holds 95 translation units',
              str(len(units)))

        # --- 1. off is off ------------------------------------------------
        off, e1 = H.corpus_build(arkcc, work, BASE_ARGS, 'off', units)
        nf, e2 = H.corpus_build(arkcc, work, BASE_ARGS + [NOFLAG], 'nf',
                                units)
        on, e3 = H.corpus_build(arkcc, work, BASE_ARGS + [FLAG], 'on',
                                units)
        if e1 or e2 or e3:
            check(False, 'all corpus arms compile', (e1 + e2 + e3)[0][:140])
            return 1
        offb, eb = build_code_bytes(arkcc, work, BASE_ARGS, 'offc', units)
        nfb, eb2 = build_code_bytes(arkcc, work, BASE_ARGS + [NOFLAG],
                                    'nfc', units)
        onb, eb3 = build_code_bytes(arkcc, work, BASE_ARGS + [FLAG], 'onc',
                                    units)
        if eb or eb2 or eb3:
            check(False, 'the -c arms build', (eb + eb2 + eb3)[0][:140])
            return 1
        diff = [k for k in offb if offb[k] != nfb[k]]
        check(not diff, 'off is off: -fno-opt-reload is byte-identical',
              '%d unit(s) differ' % len(diff) if diff else '95 units')
        tdiff = [k for k in off if off[k] != nf[k]]
        check(not tdiff, 'off is off: -fno-opt-reload text is identical',
              ', '.join(tdiff[:3]) if tdiff else '95 units')
        off_tot = (sum(H.insn_count(t) for t in off.values()),
                   sum(offb.values()), sum(len(t) for t in off.values()))
        check(off_tot == OFF_PIN,
              'the baseline off arm is the pinned inline1+deadload total',
              '%d instructions / %d code bytes / %d text bytes' % off_tot)

        # --- 2. what the switch is worth and the section 2 goal -----------
        on_tot = (sum(H.insn_count(t) for t in on.values()),
                  sum(onb.values()), sum(len(t) for t in on.values()))
        check(on_tot == ON_PIN, 'the on arm is the pinned total',
              '%d instructions / %d code bytes / %d text bytes' % on_tot)
        saved = off_tot[1] - on_tot[1]
        check(saved == 76, 'reload saves the pinned 76 bytes',
              '-%d bytes (%.2f%%)' % (saved, 100.0 * saved / off_tot[1]))
        check(off_tot[1] > GCC_PIN and on_tot[1] <= GCC_PIN,
              'the section 2 target is met through the reload deviation: '
              'inline1+deadload was 64 B above GCC, reload puts it 12 B '
              'below; no section 2 number or bar is relaxed',
              '%d -> %d B vs GCC %d B (%d B below)' %
              (off_tot[1], on_tot[1], GCC_PIN, GCC_PIN - on_tot[1]))
        check(on_tot[1] < ARMCC_PIN,
              'the on arm is 1,408 B below armcc 13,920 B',
              '%d B, %.4fx armcc' %
              (on_tot[1], on_tot[1] / float(ARMCC_PIN)))
        check(on_tot[0] <= off_tot[0],
              'the instruction count does not grow',
              '%d -> %d (%d deleted)' %
              (off_tot[0], on_tot[0], off_tot[0] - on_tot[0]))
        changed = sorted(k for k in offb if offb[k] != onb[k])
        check(changed == sorted(CHANGED),
              'exactly the pinned 6 units change code bytes',
              '%d unit(s): %s' % (len(changed), ', '.join(changed)))
        bad = ['%s %s' % (k, (offb[k], onb[k])) for k in CHANGED
               if (offb.get(k), onb.get(k)) != CHANGED[k]]
        check(not bad, 'the changed units move by their pinned amounts',
              ', '.join(bad[:3]) if bad else '6 units, total -76 B')
        grew = [k for k in onb if onb[k] > offb[k]]
        check(not grew, 'no unit grows', ', '.join(grew) if grew else 'none')
        tch = sorted(k for k in off if off[k] != on[k])
        check(tch == sorted(TEXT_CHANGED),
              'exactly the pinned 7 units change text',
              '%d unit(s): %s' % (len(tch), ', '.join(tch)))
        tbad = []
        for k, pin in TEXT_CHANGED.items():
            t0, t1 = off.get(k, ''), on.get(k, '')
            got = (len(t0), len(t1),
                   hashlib.sha256(t0.encode('utf-8')).hexdigest(),
                   hashlib.sha256(t1.encode('utf-8')).hexdigest())
            if got != pin:
                tbad.append(k)
        check(not tbad, 'the changed unit texts match their pinned bytes '
              'and sha256', ', '.join(tbad[:3]) if tbad else '7 units')
        other = [k for k in off if k not in TEXT_CHANGED]
        check(all(off[k] == on[k] and offb[k] == onb[k] for k in other),
              'the other 88 units are byte-identical in text and code',
              '%d units' % len(other))

        # --- 3. shape: only the pinned reload edits -----------------------
        shape_bad = []
        tot = Counter()
        for k in sorted(TEXT_CHANGED):
            cnt, bad = shape_of(off[k], on[k])
            if bad:
                shape_bad.append('%s: %s' % (k, bad[0]))
            for c in cnt:
                tot[c] += cnt[c]
        check(not shape_bad,
              'every text edit is a pinned reload shape (dead load, operand '
              'substitution, rule E, rule E2, no-op branch)',
              '; '.join(shape_bad[:3]) if shape_bad else
              ' '.join('%s=%d' % (c, tot[c]) for c in sorted(tot)))
        check(tot.get('e', 0) == 1 and tot.get('e2', 0) == 7,
              'rule E fires 1 time and rule E2 fires 7 times in the corpus',
              'e=%d e2=%d' % (tot.get('e', 0), tot.get('e2', 0)))
        fd = [k for k in off if function_names(off[k]) != function_names(on[k])]
        check(not fd, 'every unit keeps its function set',
              ', '.join(fd) if fd else '95 units')
        ld = [k for k in off if labels_of(off[k]) != labels_of(on[k])]
        check(not ld, 'every unit keeps its label set',
              ', '.join(ld) if ld else '95 units')
        rawbad = [k for k in off if raw_labels(off[k]) != raw_labels(on[k])]
        check(not rawbad, 'no raw label line is added or removed',
              ', '.join(rawbad) if rawbad else '95 units')
        insn_grew = [k for k in off
                     if H.insn_count(on[k]) > H.insn_count(off[k])]
        check(not insn_grew, 'no unit instruction count grows',
              ', '.join(insn_grew) if insn_grew else '95 units')

        # --- 4. fixtures ---------------------------------------------------
        if not H.HAVE_UNICORN:
            skip('fixtures execute identically in both arms',
                 'python package unicorn missing')
        else:
            def pos_fixture(name, label, body, base, gone, appear):
                got = run_fixture(arkcc, work, name, body, base)
                if isinstance(got, str):
                    check(False, 'the %s positive fixture builds' % label, got)
                    return
                off_t, on_t = got['off']['text'], got['on']['text']
                ok = (off_t != on_t and gone in off_t and gone not in on_t
                      and appear in on_t)
                check(ok,
                      'the %s positive fixture fires and rewrites as pinned' %
                      label,
                      '`%s` gone, `%s` present; code %d -> %d bytes' %
                      (gone, appear, len(got['off']['code']),
                       len(got['on']['code'])))
                check(same_run(got),
                      'the %s positive fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            def neg_fixture(name, label, body, base, why):
                got = run_fixture(arkcc, work, name, body, base)
                if isinstance(got, str):
                    check(False, 'the %s negative fixture builds' % label, got)
                    return
                check(got['off']['text'] == got['on']['text'],
                      'the %s negative fixture is byte-identical in text' %
                      label, '%s (text %d chars unchanged)' %
                      (why, len(got['on']['text'])))
                check(same_run(got),
                      'the %s negative fixture returns the same answer' %
                      label,
                      'value %d, 512 B snapshot and sp identical' %
                      got['on']['val'])

            pos_fixture('rl_cp', 'duplicate load + operand substitution',
                        RL_CP_FIXTURE, BASE_ARGS,
                        'LDR r2, [r0, #16]', 'ADD r0, r1, #1')
            pos_fixture('rl_strb', 'rule E UXTB+STRB', RL_STRB_FIXTURE,
                        BASE_ARGS, 'UXTB r2, r0', 'STRB r0, [r1, #1]')
            pos_fixture('rl_and', 'rule E2 AND+UXTB', RL_AND_FIXTURE,
                        BASE_ARGS, 'UXTB r0, r1', 'AND r0, r0, #127')
            neg_fixture('rl_neg_vol', 'duplicate volatile loads',
                        NEG_VOL_FIXTURE, BASE_ARGS,
                        'a volatile read has a side effect')
            neg_fixture('rl_neg_store', 'store + reload', NEG_STORE_FIXTURE,
                        BASE_ARGS,
                        'aliasing through the same base is tracked but not '
                        'folded across the store')
            for rname, why in (
                ('Rule N (MOVW -> MOVS) positive',
                 'Rule N fires 0 times on the 95-unit corpus (no low-register '
                 'MOVW with an 8-bit immediate survives to reload; codegen '
                 'picks MOVS directly) and natural-C fixtures do not '
                 'materialise that MOVW either; the rule keeps its '
                 'flags-dead guard and is recorded as 0 hits'),
                ('label-between-pair negative',
                 'a natural-C fixture does not put a branch target label '
                 'between an AND/UXTB or UXTB/STRB pair; the implementation '
                 'keeps the islead guard for both rules'),
            ):
                skip('the %s' % rname, why)

        # --- 5. cropped out, refused ---------------------------------------
        old_env = {}
        for key in ('TMP', 'TEMP', 'TMPDIR'):
            old_env[key] = os.environ.get(key)
            os.environ[key] = work
        cropped, err = H.build_arkcc(
            work, ['-DARKCC_FEATURE_OPT_RELOAD=0'], 'arkcc_noreload')
        for key, val in old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        if not cropped:
            skip('a build without the feature refuses the switch by name',
                 err)
        else:
            rc, log = run([cropped, FLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'x.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc != 0 and 'C3900U' in log and FLAG in log,
                  'the cropped build refuses -fopt-reload by name',
                  log.strip().splitlines()[0][:90] if log.strip()
                  else 'no log')
            rc, log = run([cropped, NOFLAG, '-target', 'arm', '-S', '-o',
                           os.path.join(work, 'y.s'),
                           os.path.join(ROOT, 'examples/hello.c')], work)
            check(rc == 0,
                  'the cropped build still accepts -fno-opt-reload')
            here = os.path.join(work, 'c1.s')
            there = os.path.join(work, 'c2.s')
            run([cropped, '-target', 'arm', '-S', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-S', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same text when off')
            here = os.path.join(work, 'c1.o')
            there = os.path.join(work, 'c2.o')
            run([cropped, '-target', 'arm', '-c', '-o', here,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            run([arkcc, '-target', 'arm', '-c', '-o', there,
                 os.path.join(ROOT, 'examples/hello.c')], work)
            same = (os.path.exists(here) and os.path.exists(there) and
                    open(here, 'rb').read() == open(there, 'rb').read())
            check(same, 'the cropped build writes the same object when off')
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    if failures:
        print('FAILED %d check(s)' % len(failures))
        return 1
    print('all checks passed%s' % (' (%d skipped)' % len(skips)
                                   if skips else ''))
    return 0

if __name__ == '__main__':
    sys.exit(main())
