#!/usr/bin/env python3
"""Gate for the 0.9.2 alpha-1 register-machine IR (ARKCC_FEATURE_RMIR, S55).

docs/EXPR_MODEL.md section 55 pre-registered the 0.9.2 line: the text layer is
at its floor (section 54 census left 39 candidate sites, 0.4%), and
docs/RA_MODEL.md 4.1a prices a *perfect* text-layer allocator at 1.78x, so
matching armcc has to move allocation before emission.  Alpha-1 does not emit
anything.  It translates a function's IR into explicit three-address form --
every value a virtual register, every instruction naming its sources and its
destination -- and verifies that the form is well formed.  The single number
it exists to produce is "how much of the corpus the register machine can
express at all", because alpha-2 (linear scan) and alpha-3 (emission) are only
worth building for the covered set.

This gate pins that set, and pins the two properties the whole line rests on:

  1. OFF IS OFF.  All 95 units are byte-identical with and without the
     measurement running, and the corpus still carries the pinned 9,590
     instructions / 354,993 bytes of the S17+S19-a+S21 stack.  A measurement
     may not leak a byte into the emitted text.
  2. THE CENSUS IS PINNED.  Summed over the corpus: 212 functions seen, 181
     translated, 31 refused, 6,884 of 17,540 IR instructions covered, 5,942
     RMIR instructions produced, 0 verifier violations.  The refusals are 27
     joins (a phi would be needed) and 4 64-bit functions; float, inline asm,
     alloca and memcpy do not appear on this corpus but are pinned by the
     fixtures in check 4.  Both directions of the separation are asserted --
     a translation that accepted nothing or everything would pass a
     hand-picked pin, so 0 < translated < functions.
  3. THE VERIFIER CAN FAIL.  ARKCC_RMIR_SELFTEST corrupts one read per
     function to name a virtual register that is never defined; the verifier
     must then report a violation.  Without this check the pinned "0
     violations" would be a guarantee about nothing.  The corruption must
     also leave the emitted text byte-identical, which proves the self-test
     cannot escape the measurement.
  4. REFUSALS BY NAME.  Five shapes -- float, long long, inline __asm,
     struct copy (memcpy) and VLA (alloca) -- must each be refused with the
     reason the stage-A census already gives, and each fixture's text must be
     the same with and without the measurement.
  5. THE CROP MATRIX COMPILES.  backend_arm.c must compile with
     -DARKCC_FEATURE_RMIR=0 and =1 (both with MIR available): the module needs
     the MIR CFG, so a build that drops MIR must drop RMIR with it, and a
     configuration nobody builds is a configuration nobody catches.  Skipped
     only when no C compiler is on PATH.
  9. ALPHA-4 IS PINNED AS A MEASUREMENT, NOT AS A WIN.  ARKCC_RMIR_VAL
     turns a frame slot whose every definition the function can name into a
     value and a join into a phi *over values*; it emits nothing.  Section 63
     first measured it per-function at 51 of 212 and a 7,420 floor and
     withdrew it; section 67 re-opens it per-slot behind the strict mask,
     which is what the numbers below pin: 207 of 212 functions, floor 6,833,
     no join left as an edge store and no function falling back.  Section 81's
     slot-width normalisation widens the strict mask (a zero-width cell reads
     as four bytes), so the same slice now covers 683 joins instead of 577 and
     prices at 6,248 instead of 6,833; section 66.4's D5 (6,900) is retired as
     the yardstick -- it was always a way-station on the road to armcc.
  10. ALPHA-4B IS PRICED BEFORE IT IS WRITTEN, AND THE PRICE IS A NO.
     Section 64 froze a per-slot form and a ceiling gate: if fewer than 180 of
     the priced functions have a non-empty four-byte/non-volatile/not-taken
     mask, withdraw without writing the emitter.  The mask line is the reading:
     every function carries at least one eligible slot, so the ceiling passes -
     and the traffic it can remove was read as 396 reads and 266 writes, with
     619 reads sitting on slots that stay in memory.  Counting every removable
     PEDGE (278, an upper bound: a stack position holding a memory slot keeps
     its edge store) and every four-byte GETARG (172) as free, the floor still
     landed at 7,776 - 1,112 = 6,664, above section 64's 6,600.  That upper
     bound is what the check asserted -- the *per-slot* form could not reach
     its own criterion, so section 65 withdrew it before steps 2-5 were
     written.  Section 81 widens the strict mask, so the same arithmetic now
     reads 954 reads and 295 writes and 7,776 - 1,699 = 6,077; the slice is
     still withdrawn, now because section 66 superseded it, and the bound is
     kept only as a written-down reading rather than a live gate.
     Section 66 then re-cuts the slice as a mixed form (qualified slots
     valued, the rest left in memory) with D5 at 6,900, and section 67
     realizes it (item 11).
  11. THE MIXED FORM CLEARS ITS GATE AND STILL EMITS NOTHING.  With the
     strict mask of section 67 a qualified slot becomes a value and every
     other slot keeps its cell: coverage rises to 207 of 212 functions, PEDGE
     and the four-byte GETARG go to zero, and the value form still changes no
     byte of the 95 units.  Priced over the same 206 functions the floor
     drops 7,776 -> 6,833 (section 81: -> 6,248), meeting section 66.4's D5
     (<= 6,900); the 943 it
     removes book-keep exactly as LOAD -385, STORE -259, PEDGE -278,
     GETARG -189, STOREIDX -27, plus the 195 MOVI the phi and edge values
     now cost.  The slice is a reading that clears its gate, not an emitter.
  12. THE BLOCK MOVE HAS NO MATERIAL.  Section 66.3's B1 proposed fusing
     consecutive single-register PUSH/POP into multi-register moves, priced at
     318 instructions, and 66.5's second clause says withdraw B1 if the fusion
     cannot save 300.  Reading the shipped text emitter (tools/
     measure_block_move.py), the corpus carries 385 PUSH and 388 POP
     instructions, of which only 169 and 76 are single-register, and adjacent
     runs inside one basic block are worth 7 instructions in three functions.
     The premise (1,169 single-register PUSH/POP) is stale because
     -fopt-pushpop/-fopt-pair/-fopt-vstack already ate the adjacent patterns:
     what remains is data-dependent.  B1 is withdrawn, and with it B2/B3.
  8. ALPHA-3' IS PINNED AS A MEASUREMENT, NOT AS A WIN.  ARKCC_RMIR_SSA
     renames a frame slot's definition stream into values (a block with
     one predecessor inherits the map; a parameter starts as its GETARG
     value; a write this IR cannot attribute to a slot clears the map
     only when the function takes an address at all).  Over the corpus it
     elides 239 reads and 238 RMIR instructions, but the frozen target of
     section 60 (LOAD <= 420, floor <= 6,900) is not met -- the reading is
     LOAD 781 / floor 7,387 -- so section 61 withdraws the slice.  Four
     fixtures separate what the rename reaches from what it cannot: a
     join keeps its one LOAD, because RMIR has no phi value.
  6. ALPHA-2 IS PINNED.  ARKCC_RMIR_LS computes conservative live intervals
     for every value (temporaries and frame slots) and runs a linear scan over
     them.  Over the 181 translated functions: 3,869 values, peak 8, 154
     functions inside 5 registers, 27 above them with 36 spills in total; with
     the 8-register pool (r4-r11) the whole set allocates with zero spills.
     The scan must also be load-bearing, so spills(5) > 0 = spills(8) is
     asserted: a constant answer would make both numbers equal.

Usage: run_rmir_tests.py [path-to-arkcc]
Exit 0 = every check passed, 1 = a check failed, 2 = setup problem.
"""
import os
import re
import subprocess
import sys
import tempfile
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import run_chainfold_tests as H        # the shared corpus harness

STACK = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

# 1. OFF IS OFF, pinned on the S17+S19-a+S21 stack.
# S108: the bitmask sweep runs before remat now, so the fold no longer masks
# one remat site on the stack (9,400 -> 9,374).
# S134: -fopt-litpool pools the link-time address constants now, so the
# switch-off stack loses 94 instructions (9,374 -> 9,280) and 179
# bytes (352,130 -> 351,951).
WANT_INSNS = 9280
# S130: every file-static function now starts with `.local <name>` instead of
# nothing (the object writer needs the flag to give it a per-unit symbol name).
# Same instructions, +1,144 bytes of text across the 95 units.
WANT_BYTES = 351951

# 2. the translation census over the 95 units (measured, see 55.5).
WANT_FUNCS = 212
WANT_TRANSLATED = 181
WANT_REFUSED = 31
WANT_IR = 16697
WANT_COVERED = 6811
WANT_INST = 5882
WANT_VERIFY_BAD = 0
WANT_REFUSE = {'join': 27, '64-bit': 4}

# 6. alpha-2: live intervals + linear scan over the translated set.
WANT_LS_VALUES = 3647
WANT_LS_PEAK_MAX = 8
WANT_LS_HIST = {0: 6, 1: 27, 2: 17, 3: 18, 4: 65, 5: 21, 6: 19, 7: 7, 8: 1}
WANT_LS_UNDER5 = 154          # functions whose peak interval overlap is <= 5
WANT_LS_SPILL5 = 36
WANT_LS_SPILL5_FNS = 27
WANT_LS_SPILL8 = 0
WANT_LS_ACROSS_CALL = 43
# alpha-2b (S57): joins whose shapes differ only on a temporary get a
# synthetic phi slot; a join with a genuinely missing word stays refused.
WANT_PHI_FUNCS = 212
WANT_PHI_TRANSLATED = 207
WANT_PHI_REFUSED = 5
WANT_PHI_IR = 16697
WANT_PHI_COVERED = 15512
WANT_PHI_INST = 14719
WANT_PHI_VERIFY_BAD = 0
WANT_PHI_REFUSE = {'join': 1, '64-bit': 4}
WANT_PHI_SLOTS = 328
WANT_PHI_STORES = 656
WANT_PHI_MULTI = 0
WANT_PHI_LS_VALUES = 8791
WANT_PHI_LS_PEAK_MAX = 19
WANT_PHI_LS_UNDER5 = 163
WANT_PHI_LS_SPILL5 = 291
WANT_PHI_LS_SPILL5_FNS = 44
WANT_PHI_LS_SPILL8 = 159
WANT_PHI_LS_SPILL8_FNS = 4
WANT_PHI_LS_ACROSS_CALL = 111
WANT_PHI_JOIN_REFUSED = {'HAL_DMA_IRQHandler'}
# alpha-3' (S61): the slot rename.  The frozen target (docs/EXPR_MODEL.md
# 60, D3/D5) was LOAD <= 420 and floor <= 6,900; the reading below is
# LOAD 781 and floor 7,387, so the slice is withdrawn as not passed.
# These pins hold the *measurement* still, not a claim that it wins.
WANT_SSA_FUNCS = 212
WANT_SSA_TRANSLATED = 207
WANT_SSA_REFUSED = 5
WANT_SSA_IR = 16697
WANT_SSA_COVERED = 15512
WANT_SSA_INST = 14481
WANT_SSA_VERIFY_BAD = 0
WANT_SSA_LOAD_SAVED = 239
# The emitted set (206 functions, spills8 <= 4), read by
# tools/measure_rmir_emit_floor.py in both arms.  The readings moved up by
# 145 between S62 and S63 without the corpus changing: the tool's dump-line
# regex required the line to end after `aux=N`, so every CALL and every PHI
# dump (both print a trailing `[args]`) was silently dropped.  Section 63.2
# records the correction; 145 is exactly the CALL count of the emitted set.
WANT_FLOOR_OFF = {'LOAD': 1019, 'floor': 7118, 'ops': 10694}
WANT_FLOOR_ON = {'LOAD': 781, 'floor': 6874, 'ops': 10456}
# alpha-4 (S63): the value form.  Section 62.6 step 1 is "turn the slot into
# a value, make the join a phi over values"; this is that step at the census
# level, with no emitter behind it.  Whole-corpus census with ARKCC_RMIR_VAL=1.
WANT_VAL_FUNCS = 212
WANT_VAL_TRANSLATED = 207
WANT_VAL_REFUSED = 5
WANT_VAL_IR = 16697
WANT_VAL_COVERED = 15512
WANT_VAL_INST = 13630
WANT_VAL_VERIFY_BAD = 0
WANT_VAL_SSA_LOAD_SAVED = 1
# S67: alpha-4b (the mixed form) raised the coverage from 51 to 207 of the
# 212 functions -- the five that stay out are exactly the refusals.  A slot
# the strict mask qualifies becomes a value; a slot it cannot qualify keeps
# its memory cell, so LOAD and STORE do not vanish -- PEDGE and the four-byte
# GETARG do.  The 80 unnamed STOREs left are those unqualified cells.
WANT_VAL_FNS = 207         # functions the value form actually applies in
WANT_VAL_KEPT = 207        # of those, how many the floor tool also prices
WANT_VAL_CLASS = {'PEDGE': 0, 'GETARG': 0, 'LOAD': 99, 'STORE': 62,
                  'PHI': 532, 'PARAM': 194}
WANT_VAL_OPSTOTAL = 13630  # every op inside those functions, summed
WANT_VAL_PARAM = 194
WANT_VAL_PHI = 532
WANT_VAL_READ = 1215
WANT_VAL_RETRY = 0         # planned a value form, then fell back to the slots
WANT_VAL_PHI_SLOTS = 532
WANT_VAL_PHI_STORES = 656
WANT_VAL_NAMED_STORE = 13  # the STOREs that write a global, not a frame cell
WANT_VAL_UNNAMED_STORE = 49
# The floor tool under the value form, over the same 206 functions.
WANT_VAL_FLOOR = {'LOAD': 99, 'floor': 5994, 'ops': 9604}
# Section 66.4 D5: the whole-corpus mixed-form floor must reach 6,900.
WANT_VAL_D5 = 6900
# Section 68: what a block-move fusion (66.3 step B1) could still absorb from
# the shipped text emitter.  The premise of 66.3 ("1,169 single-register
# PUSH/POP") is stale: -fopt-pushpop/-fopt-pair/-fopt-vstack already consume
# the adjacent patterns, so the single-register forms that remain are
# data-dependent (a value pushed, a MOV, another push) and no block move can
# touch them.  The pinned reading is the answer to 66.5's second clause.
WANT_BM = {'functions': 216, 'push': 367, 'push_single': 151,
           'pop': 461, 'pop_single': 149, 'runs': 8, 'saved': 53}
WANT_BM_CLAUSE = 300        # 66.5 clause 2: below this, B1 is withdrawn
# The fixture: a diamond over two locals, one phi value, two parameters.
# alpha-4b mask census (docs/EXPR_MODEL.md 64.4 / 65, re-pinned in section 81
# after the S81 slot-width normalisation).  Two readings over the same 95
# units: the strict mask and the mask the width model of 64.3 step b would
# allow (one- and two-byte cells too).  S81 made a zero-width cell read as four
# bytes in both `ark_rmir_slot_ok` and the census walk, so the strict mask now
# declines far fewer cells: mem 134 -> 45, memreads 995 -> 77.  These are
# descriptions of the mask, not a gate, so the pins follow the measurement.
WANT_VS_AGG = {'functions': 212, 'slots': 1274, 'mem': 45, 'reads': 1350,
               'writes': 316, 'memreads': 77, 'memwrites': 47}
WANT_VSW_AGG = {'functions': 212, 'slots': 1295, 'mem': 24, 'reads': 1379,
                'writes': 323, 'memreads': 48, 'memwrites': 40}
# The priced set (names the floor tool keeps, spills8 <= 4): 204 distinct names
# over 206 function instances.
WANT_VS_FLOOR = {'covered': 204, 'reads': 954, 'writes': 295}
WANT_GETARG4 = 172          # GETARG whose aux says four bytes: PARAM is free
# Section 64.5 priced the withdrawn alpha-4b slice at
#   7,776 - (396 + 266 + 172 + 278) = 6,664 > D5 6,600
# and so withdrew it without an emitter.  The S81 normalisation changes the two
# inputs the bound was built from (the priced set can now drop 954 reads and
# 295 writes), so the same arithmetic reads 6,077.  alpha-4b was superseded by
# the value form in section 66 regardless; the check below only pins the
# arithmetic so nobody re-quotes a stale number as if it were live.
WANT_VS_UB_FLOOR = 7776 - (954 + 295 + 172 + 278)
WANT_VS_D5 = 6600           # section 64 D5

WANT_VAL_FIXTURE = {'functions': 1, 'phi': 1, 'param': 2, 'read': 6,
                    'retry': 0, 'ir': 25, 'inst': 16, 'slots': 1,
                    'stores': 0}
# The four fixtures of section 8, LOAD per function: the straight block
# and the two parameters lose every read, the diamond keeps exactly the
# one read a join forces, the loop keeps the reads it carries.  The off
# arm is measured with the -fopt-* base stack the corpus also uses (it
# folds three of f1's and two of f3's reads away before the rename);
# the same fixture without BASE reads 5, 2, 6, 9.
WANT_SSA_FIXTURE_OFF = {'f1': 3, 'f2': 2, 'f3': 4, 'f4': 7}
WANT_SSA_FIXTURE_ON = {'f1': 0, 'f2': 0, 'f3': 1, 'f4': 7}

check = H.check
skip = H.skip
read_text = H.read_text
insn_count = H.insn_count
corpus_units = H.corpus_units

ARKCC = None


def run_env(argv, cwd, extra_env=None):
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env=env)
    return p.returncode, p.stdout.decode('utf-8', 'replace')


def unit_argv(arkcc, work, src, extra=(), outname='u.s'):
    out = os.path.join(work, outname)
    cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-S', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    return cmd + list(H.BASE) + list(extra), out


def census_unit(arkcc, work, src, extra_env):
    """Run one unit with the measurement on; return ({counters}, refuse, log)."""
    cmd, out = unit_argv(arkcc, work, src)
    rc, log = run_env(cmd, work, extra_env)
    if rc != 0:
        return None, None, ' '.join(log.strip().splitlines()[:1])
    got, ref = None, {}
    for ln in log.splitlines():
        if ln.startswith('rmir: '):
            got = dict((k, int(v)) for k, v in
                       (kv.split('=') for kv in ln[len('rmir: '):].split()))
        elif ln.startswith('rmir-refuse:'):
            for kv in ln[len('rmir-refuse:'):].split():
                k, v = kv.split('=')
                ref[k] = ref.get(k, 0) + int(v)
    if got is None:
        return None, None, 'no rmir census line'
    return got, ref, log


def main():
    global ARKCC
    ARKCC = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                            else os.path.join(ROOT, 'arkcc.exe'))
    if not os.path.isfile(ARKCC):
        print('setup: %s is not a file' % ARKCC)
        return 2
    work = tempfile.mkdtemp(prefix='rmir_')
    try:
        # --- 1. OFF IS OFF ------------------------------------------------
        off, errs = H.corpus_build(ARKCC, work, list(H.BASE) + STACK,
                                   'off', corpus_units())
        if errs:
            check(False, 'the corpus builds with the measurement off', errs[:1])
            return 1
        # The second arm is the same command with the environment set.  It is
        # built one unit at a time because H.build_asm does not carry extra
        # environment.
        meas, merrs = {}, []
        for src in corpus_units():
            cmd, out = unit_argv(ARKCC, work, src, STACK)
            rc, log = run_env(cmd, work, {'ARKCC_RMIR_COV': '1'})
            if rc != 0:
                merrs.append('%s: %s' % (os.path.basename(src),
                                         ' '.join(log.strip().splitlines()[:1])))
                continue
            meas[os.path.basename(src)] = read_text(out)
        check(not merrs, 'every unit builds with ARKCC_RMIR_COV', merrs[:1])
        diff = [k for k in off if off[k] != meas.get(k)]
        check(not diff,
              'the measurement changes no byte of the 95 units',
              '%d of 95 differ' % len(diff))
        off_text = '\n'.join(off[k] for k in sorted(off))
        check(insn_count(off_text) == WANT_INSNS,
              'the corpus carries the pinned %d instructions' % WANT_INSNS,
              '%d' % insn_count(off_text))
        check(sum(len(off[k].encode('utf-8', 'replace')) for k in off)
              == WANT_BYTES,
              'the corpus carries the pinned %d bytes' % WANT_BYTES,
              '%d' % sum(len(off[k].encode('utf-8', 'replace')) for k in off))

        # --- 2. the translation census ------------------------------------
        agg = dict((k, 0) for k in ('functions', 'translated', 'refused',
                                    'ir', 'covered', 'inst', 'verify_bad'))
        ref = {}
        missing = []
        for src in corpus_units():
            got, r, why = census_unit(ARKCC, work, src, {'ARKCC_RMIR_COV': '1'})
            if got is None:
                missing.append('%s: %s' % (os.path.basename(src), why))
                continue
            for k in agg:
                agg[k] += got.get(k, 0)
            for k, v in r.items():
                ref[k] = ref.get(k, 0) + v
        check(not missing, 'every unit reports an rmir census line', missing[:1])
        want = {'functions': WANT_FUNCS, 'translated': WANT_TRANSLATED,
                'refused': WANT_REFUSED, 'ir': WANT_IR,
                'covered': WANT_COVERED, 'inst': WANT_INST}
        bad = ['%s=%d want %d' % (k, agg[k], want[k])
               for k in want if agg[k] != want[k]]
        check(not bad,
              'the register machine translates %d of %d functions, %d of %d '
              'IR instructions' % (WANT_TRANSLATED, WANT_FUNCS,
                                   WANT_COVERED, WANT_IR), bad)
        check(agg['verify_bad'] == WANT_VERIFY_BAD,
              'the verifier reports %d violations over the corpus'
              % WANT_VERIFY_BAD, '%d' % agg['verify_bad'])
        # The instrument must not be a constant.
        check(0 < agg['translated'] < agg['functions'],
              'the census separates translated from refused functions',
              '%d of %d' % (agg['translated'], agg['functions']))
        check(agg['covered'] <= agg['ir'] and agg['inst'] <= agg['covered'],
              'coverage is a part of the IR and the RMIR is not inflated',
              '%d <= %d, %d <= %d' % (agg['inst'], agg['covered'],
                                      agg['covered'], agg['ir']))
        bad = ['%s=%d want %d' % (k, ref.get(k, 0), v)
               for k, v in sorted(WANT_REFUSE.items())
               if ref.get(k, 0) != v]
        extra = [k for k in ref if k not in WANT_REFUSE and ref[k]]
        bad += ['unexpected %s=%d' % (k, ref[k]) for k in extra]
        check(not bad,
              'the refusals are the pinned ones (join, 64-bit)', bad)

        # --- 3. the verifier can fail -------------------------------------
        leaf = os.path.join(work, 'rm_leaf.c')
        with open(leaf, 'w', encoding='utf-8') as fh:
            fh.write('int add(int a, int b) { return a + b; }\n'
                     'int loop(int n) { int s = 0; int i;\n'
                     '  for (i = 0; i < n; i++) s += i * 3; return s; }\n')
        o1 = os.path.join(work, 'self_off.s')
        o2 = os.path.join(work, 'self_on.s')
        rc1, log1 = run_env([ARKCC] + H.ASM_ARM + H.COMMON +
                            ['-S', '-o', o1, leaf] + list(H.BASE), work)
        rc2, log2 = run_env([ARKCC] + H.ASM_ARM + H.COMMON +
                            ['-S', '-o', o2, leaf] + list(H.BASE), work,
                            {'ARKCC_RMIR_SELFTEST': '1'})
        if rc1 != 0 or rc2 != 0:
            check(False, 'the self-test fixture builds both ways', log1 or log2)
        else:
            lines = [ln for ln in log2.splitlines()
                     if ln.startswith('rmir-selftest ')]
            check(len(lines) == 2 and all(' 0 violation' not in ln
                                          for ln in lines),
                  'the verifier reports the planted defect in both functions',
                  '; '.join(lines[:2]) or 'no rmir-selftest line')
            check(read_text(o1) == read_text(o2),
                  'the self-test changes no byte of the emitted text')

        # --- 4. refusals by name ------------------------------------------
        fixtures = [
            ('flt.c', 'float f(float a, float b) { return a * b + 1.0f; }\n',
             'float'),
            ('llong.c', 'long long f(long long a) { return a + 1; }\n',
             '64-bit'),
            ('asm.c', 'int f(int a) { __asm("nop"); return a; }\n',
             'inline-asm'),
            ('memcpy.c', 'struct S { int a[8]; };\n'
             'void f(struct S *p, struct S *q) { *p = *q; }\n', 'memcpy'),
            ('vla.c', 'int f(int n) { int a[n]; a[0] = n; return a[0]; }\n',
             'alloca'),
        ]
        for name, body, why in fixtures:
            src = os.path.join(work, name)
            with open(src, 'w', encoding='utf-8') as fh:
                fh.write(body)
            got, r, log = census_unit(ARKCC, work, src,
                                      {'ARKCC_RMIR_COV': '1',
                                       'ARKCC_RMIR_DUMP': '1'})
            if got is None:
                check(False, 'the %s fixture reports an rmir census line'
                      % name, log)
                continue
            check(got['translated'] == 0 and r.get(why, 0) == 1,
                  'the %s fixture is refused as %s' % (name, why),
                  'translated=%d %s' % (got['translated'], r))
            a, oa = unit_argv(ARKCC, work, src, STACK, 'fx_off.s')
            rc1, l1 = run_env(a, work)
            b, ob = unit_argv(ARKCC, work, src, STACK, 'fx_on.s')
            rc2, l2 = run_env(b, work, {'ARKCC_RMIR_COV': '1'})
            if rc1 != 0 or rc2 != 0:
                check(False, 'the %s fixture builds both ways' % name, l1 or l2)
            else:
                check(read_text(oa) == read_text(ob),
                      'the %s fixture is byte-identical either way' % name)

        # --- 6. alpha-2: live intervals and linear scan --------------------
        # Section 55.6 pre-registered alpha-2 as "peak live interval <= 5 per
        # function, no spills".  What the corpus answers is pinned here: the
        # 5-register pool (r4-r8) leaves 27 functions over budget with 36
        # spills in all, and the 8-register pool (r4-r11) needs none.
        ls = []
        ls_names = []
        lserrs = []
        lsdiff = []
        for src in corpus_units():
            base = os.path.basename(src)
            cmd, out = unit_argv(ARKCC, work, src, STACK)
            rc, log = run_env(cmd, work, {'ARKCC_RMIR_COV': '1',
                                          'ARKCC_RMIR_LS': '1',
                                          'ARKCC_RMIR_DUMP': '1'})
            if rc != 0:
                lserrs.append('%s: %s' % (base, ' '.join(
                    log.strip().splitlines()[:1])))
                continue
            if base in off and read_text(out) != off[base]:
                lsdiff.append(base)
            for ln in log.splitlines():
                if ln.startswith('rmir-ls ') and ': values=' in ln:
                    _name, rest = ln[len('rmir-ls '):].split(': ', 1)
                    d = dict((k, int(v)) for k, v in
                             (kv.split('=') for kv in rest.split()))
                    ls.append(d)
                    ls_names.append(_name)
        check(not lserrs, 'every unit measures live intervals', lserrs[:1])
        check(not lsdiff, 'the linear scan changes no byte of the 95 units',
              '%d of 95 differ' % len(lsdiff))
        check(len(ls) == WANT_TRANSLATED,
              'all %d translated functions report a live-interval line'
              % WANT_TRANSLATED, '%d' % len(ls))
        if ls:
            hist = {}
            for d in ls:
                hist[d['peak']] = hist.get(d['peak'], 0) + 1
            vals = sum(d['values'] for d in ls)
            peak = max(d['peak'] for d in ls)
            under = sum(1 for d in ls if d['peak'] <= 5)
            sp5 = sum(d['spills'] for d in ls)
            sp5f = sum(1 for d in ls if d['spills'])
            sp8 = sum(d['spills8'] for d in ls)
            across = sum(d['across_call'] for d in ls)
            bad = []
            if vals != WANT_LS_VALUES:
                bad.append('values=%d want %d' % (vals, WANT_LS_VALUES))
            if peak != WANT_LS_PEAK_MAX:
                bad.append('peak_max=%d want %d' % (peak, WANT_LS_PEAK_MAX))
            if hist != WANT_LS_HIST:
                bad.append('hist=%s' % sorted(hist.items()))
            if under != WANT_LS_UNDER5:
                bad.append('under5=%d want %d' % (under, WANT_LS_UNDER5))
            if sp5 != WANT_LS_SPILL5:
                bad.append('spills=%d want %d' % (sp5, WANT_LS_SPILL5))
            if sp5f != WANT_LS_SPILL5_FNS:
                bad.append('spill_fns=%d want %d' % (sp5f, WANT_LS_SPILL5_FNS))
            if sp8 != WANT_LS_SPILL8:
                bad.append('spills8=%d want %d' % (sp8, WANT_LS_SPILL8))
            if across != WANT_LS_ACROSS_CALL:
                bad.append('across_call=%d want %d' % (across,
                                                      WANT_LS_ACROSS_CALL))
            check(not bad,
                  'the live intervals are the pinned ones (%d values, peak %d, '
                  '%d/%d under 5 registers)'
                  % (WANT_LS_VALUES, WANT_LS_PEAK_MAX, WANT_LS_UNDER5,
                     WANT_TRANSLATED), bad)
            # The scan must be load-bearing: if it ignored the register count,
            # the 5- and 8-register answers would be identical.
            check(sp5 > 0 and sp8 == 0,
                  'the register count changes the answer (5 regs spill, 8 do '
                  'not)', 'spills=%d spills8=%d' % (sp5, sp8))
            check(0 < peak <= 32 and under < len(ls),
                  'the pressure reading separates easy from hard functions',
                  'peak=%d under5=%d of %d' % (peak, under, len(ls)))

        # --- 7. alpha-2b: joins materialised into phi slots ----------------
        # Section 57 pre-registered alpha-2b as "a join whose two predecessors
        # agree on depth and differ only on a temporary gets a synthetic phi
        # slot, so the merge is materialised before the branch; a join that is
        # missing a word outright stays refused".  The corpus answers 207 of
        # 212 functions (was 181), 397 slots / 794 stores, and leaves exactly
        # one join refusal: HAL_DMA_IRQHandler, whose blk66 POP underflows once
        # the entry depth is cut to the minimum of its predecessors.  Cutting
        # the depth to the min is what makes the extra words dead, so the
        # underflow means one predecessor really gave no value: refuse, do not
        # guess.
        phi_agg = dict((k, 0) for k in ('functions', 'translated', 'refused',
                                        'ir', 'covered', 'inst',
                                        'verify_bad'))
        phi_ref = {}
        phi_slots = phi_stores = phi_multi = phi_fns = 0
        phi_errs, phi_diff = [], []
        phi_ls, phi_fix, phi_join_refused = [], [], set()
        for src in corpus_units():
            base = os.path.basename(src)
            cmd, out = unit_argv(ARKCC, work, src, STACK)
            rc, log = run_env(cmd, work, {'ARKCC_RMIR_COV': '1',
                                          'ARKCC_RMIR_PHI': '1',
                                          'ARKCC_RMIR_LS': '1',
                                          'ARKCC_RMIR_DUMP': '1'})
            if rc != 0:
                phi_errs.append('%s: %s' % (base, ' '.join(
                    log.strip().splitlines()[:1])))
                continue
            if base in off and read_text(out) != off[base]:
                phi_diff.append(base)
            seen = False
            for ln in log.splitlines():
                if ln.startswith('rmir: '):
                    seen = True
                    for kv in ln[len('rmir: '):].split():
                        k, v = kv.split('=')
                        phi_agg[k] += int(v)
                elif ln.startswith('rmir-refuse:'):
                    for kv in ln[len('rmir-refuse:'):].split():
                        k, v = kv.split('=')
                        phi_ref[k] = phi_ref.get(k, 0) + int(v)
                elif ln.startswith('rmir-refuse ') and ': ' in ln:
                    _n, rest = ln[len('rmir-refuse '):].split(': ', 1)
                    if rest.split(' (')[0].strip() == 'join':
                        phi_join_refused.add(_n)
                elif ln.startswith('rmir-phi: '):
                    for kv in ln[len('rmir-phi: '):].split():
                        k, v = kv.split('=')
                        if k == 'functions':
                            phi_fns += int(v)
                        elif k == 'slots':
                            phi_slots += int(v)
                        elif k == 'stores':
                            phi_stores += int(v)
                        elif k == 'multi':
                            phi_multi += int(v)
                elif ln.startswith('rmir-phi ') and ': slots=' in ln:
                    _n, rest = ln[len('rmir-phi '):].split(': ', 1)
                    d = dict((k, int(v)) for k, v in
                             (kv.split('=') for kv in rest.split()))
                    phi_fix.append((base, _n, d['slots'], d['stores']))
                elif ln.startswith('rmir-ls ') and ': values=' in ln:
                    _n, rest = ln[len('rmir-ls '):].split(': ', 1)
                    phi_ls.append(dict((k, int(v)) for k, v in
                                       (kv.split('=') for kv in rest.split())))
            if not seen:
                phi_errs.append('%s: no rmir census line' % base)
        check(not phi_errs, 'every unit reports an alpha-2b census line',
              phi_errs[:1])
        check(not phi_diff,
              'the phi materialisation changes no byte of the 95 units',
              '%d of 95 differ' % len(phi_diff))
        want = {'functions': WANT_PHI_FUNCS,
                'translated': WANT_PHI_TRANSLATED,
                'refused': WANT_PHI_REFUSED, 'ir': WANT_PHI_IR,
                'covered': WANT_PHI_COVERED, 'inst': WANT_PHI_INST}
        bad = ['%s=%d want %d' % (k, phi_agg[k], want[k])
               for k in want if phi_agg[k] != want[k]]
        check(not bad,
              'the phi materialisation translates %d of %d functions, %d of '
              '%d IR instructions'
              % (WANT_PHI_TRANSLATED, WANT_PHI_FUNCS, WANT_PHI_COVERED,
                 WANT_PHI_IR), bad)
        check(phi_agg['verify_bad'] == WANT_PHI_VERIFY_BAD,
              'the verifier reports %d violations with phi slots'
              % WANT_PHI_VERIFY_BAD, '%d' % phi_agg['verify_bad'])
        bad = ['%s=%d want %d' % (k, phi_ref.get(k, 0), v)
               for k, v in sorted(WANT_PHI_REFUSE.items())
               if phi_ref.get(k, 0) != v]
        bad += ['unexpected %s=%d' % (k, phi_ref[k])
                for k in phi_ref if k not in WANT_PHI_REFUSE and phi_ref[k]]
        check(not bad, 'the alpha-2b refusals are the pinned ones', bad)
        check(phi_join_refused == WANT_PHI_JOIN_REFUSED,
              'the only join left refused is %s'
              % ', '.join(sorted(WANT_PHI_JOIN_REFUSED)),
              ', '.join(sorted(phi_join_refused)) or 'none')
        # The instrument must move when the switch does.
        check(phi_agg['translated'] == WANT_PHI_TRANSLATED
              and phi_agg['translated'] > WANT_TRANSLATED
              and phi_ref.get('join', 0) < WANT_REFUSE['join'],
              'turning the phi slots on translates more than alpha-2 did',
              '%d vs %d functions, %d vs %d join refusals'
              % (phi_agg['translated'], WANT_TRANSLATED,
                 phi_ref.get('join', 0), WANT_REFUSE['join']))
        bad = []
        if phi_slots != WANT_PHI_SLOTS:
            bad.append('slots=%d want %d' % (phi_slots, WANT_PHI_SLOTS))
        if phi_stores != WANT_PHI_STORES:
            bad.append('stores=%d want %d' % (phi_stores, WANT_PHI_STORES))
        if phi_multi != WANT_PHI_MULTI:
            bad.append('multi=%d want %d' % (phi_multi, WANT_PHI_MULTI))
        check(not bad,
              'the plan allocates %d slots and %d edge stores'
              % (WANT_PHI_SLOTS, WANT_PHI_STORES), bad)
        check(phi_fns == WANT_PHI_TRANSLATED and len(phi_fix)
              == WANT_PHI_TRANSLATED,
              'all %d translated functions report a phi plan'
              % WANT_PHI_TRANSLATED,
              'census=%d dump=%d' % (phi_fns, len(phi_fix)))
        # Every slot is written once per predecessor, so stores == 2*slots
        # holds per function only for two-way joins; over the corpus it is
        # exact, which says no slot was allocated and then never stored.
        check(phi_slots > 0 and phi_stores == 2 * phi_slots,
              'each phi slot is stored by both predecessors',
              'slots=%d stores=%d' % (phi_slots, phi_stores))
        # alpha-2's set must not lose a function to alpha-2b.
        gone = sorted(set(ls_names) - set(n for _, n, _, _ in phi_fix))
        check(not gone, 'alpha-2b translates every function alpha-2 did',
              ', '.join(gone[:4]) or 'none lost')
        if phi_ls:
            vals = sum(d['values'] for d in phi_ls)
            peak = max(d['peak'] for d in phi_ls)
            under = sum(1 for d in phi_ls if d['peak'] <= 5)
            sp5 = sum(d['spills'] for d in phi_ls)
            sp5f = sum(1 for d in phi_ls if d['spills'])
            sp8 = sum(d['spills8'] for d in phi_ls)
            sp8f = sum(1 for d in phi_ls if d['spills8'])
            across = sum(d['across_call'] for d in phi_ls)
            bad = []
            if len(phi_ls) != WANT_PHI_TRANSLATED:
                bad.append('lines=%d want %d'
                           % (len(phi_ls), WANT_PHI_TRANSLATED))
            if vals != WANT_PHI_LS_VALUES:
                bad.append('values=%d want %d' % (vals, WANT_PHI_LS_VALUES))
            if peak != WANT_PHI_LS_PEAK_MAX:
                bad.append('peak_max=%d want %d' % (peak, WANT_PHI_LS_PEAK_MAX))
            if under != WANT_PHI_LS_UNDER5:
                bad.append('under5=%d want %d' % (under, WANT_PHI_LS_UNDER5))
            if sp5 != WANT_PHI_LS_SPILL5:
                bad.append('spills=%d want %d' % (sp5, WANT_PHI_LS_SPILL5))
            if sp5f != WANT_PHI_LS_SPILL5_FNS:
                bad.append('spill_fns=%d want %d'
                           % (sp5f, WANT_PHI_LS_SPILL5_FNS))
            if sp8 != WANT_PHI_LS_SPILL8:
                bad.append('spills8=%d want %d' % (sp8, WANT_PHI_LS_SPILL8))
            if sp8f != WANT_PHI_LS_SPILL8_FNS:
                bad.append('spill8_fns=%d want %d'
                           % (sp8f, WANT_PHI_LS_SPILL8_FNS))
            if across != WANT_PHI_LS_ACROSS_CALL:
                bad.append('across_call=%d want %d'
                           % (across, WANT_PHI_LS_ACROSS_CALL))
            check(not bad,
                  'the phi slots cost %d values, peak %d, %d/%d still under 5 '
                  'registers' % (WANT_PHI_LS_VALUES, WANT_PHI_LS_PEAK_MAX,
                                 WANT_PHI_LS_UNDER5, WANT_PHI_TRANSLATED), bad)
            # The 8-register pool still fits 6 functions short of everything:
            # alpha-3's emitter cannot pretend the pool is big enough.
            check(sp8 > 0 and sp8f > 0 and sp8 < sp5,
                  'the 8-register pool spills less but not nothing',
                  'spills8=%d in %d functions vs %d' % (sp8, sp8f, sp5))
        # --- 7b. the fixture has the shape section 57 describes -----------
        sel = os.path.join(work, 'phi_sel.c')
        with open(sel, 'w', encoding='utf-8') as fh:
            fh.write('int sel(int c, int a, int b) { return c ? a + 1 : b * 2; }\n')
        cmd, _ = unit_argv(ARKCC, work, sel, STACK)
        rc1, log1 = run_env(cmd, work, {'ARKCC_RMIR_COV': '1',
                                        'ARKCC_RMIR_DUMP': '1'})
        rc2, log2 = run_env(cmd, work, {'ARKCC_RMIR_COV': '1',
                                        'ARKCC_RMIR_PHI': '1',
                                        'ARKCC_RMIR_DUMP': '1'})
        if rc1 != 0 or rc2 != 0:
            check(False, 'the phi fixture builds both ways', log1 or log2)
        else:
            off_join = [ln for ln in log1.splitlines()
                        if ln.startswith('rmir-refuse sel: join (')]
            check(bool(off_join) and 'rmir-sel' not in log1,
                  'without the phi slots the ternary is refused as a join',
                  '; '.join(log1.splitlines()[:2]))
            plan = [ln for ln in log2.splitlines()
                    if ln.startswith('rmir-phi sel: ')]
            check(len(plan) == 1 and 'slots=1 stores=2' in plan[0],
                  'the ternary join materialises one slot with two stores',
                  '; '.join(plan) or 'no rmir-phi line')
            check(log2.count('PEDGE') >= 2,
                  'both predecessors emit a PEDGE store', '%d'
                  % log2.count('PEDGE'))
            body = [ln for ln in log2.splitlines() if ' RET ' in ln]
            check(bool(body), 'the join block returns the phi slot',
                  '; '.join(body[:1]))

        # --- 8. alpha-3': the slot rename (S61) ---------------------------
        # The rename is off by default and lives in the census only, so the
        # first thing to prove is that it changes no byte of any unit; the
        # second is that the numbers it moves are the ones section 60 froze.
        ssa_agg = dict((k, 0) for k in ('functions', 'translated', 'refused',
                                        'ir', 'covered', 'inst', 'verify_bad'))
        ssa_ref, ssa_diff, ssa_errs = {}, [], []
        ssa_saved = ssa_fns = 0
        for src in corpus_units():
            base = os.path.basename(src)
            got, r, log = census_unit(ARKCC, work, src,
                                      {'ARKCC_RMIR_COV': '1',
                                       'ARKCC_RMIR_PHI': '1',
                                       'ARKCC_RMIR_SSA': '1'})
            if got is None:
                ssa_errs.append('%s: %s' % (base, log))
                continue
            for k in ssa_agg:
                ssa_agg[k] += got.get(k, 0)
            for k, v in r.items():
                ssa_ref[k] = ssa_ref.get(k, 0) + v
            for ln in log.splitlines():
                if ln.startswith('rmir-ssa: '):
                    d = dict((k, int(v)) for k, v in
                             (kv.split('=') for kv in
                              ln[len('rmir-ssa: '):].split()))
                    ssa_fns += d['functions']
                    ssa_saved += d['load_saved']
            cmd, out = unit_argv(ARKCC, work, src, STACK, 'ssa.s')
            rc, l2 = run_env(cmd, work, {'ARKCC_RMIR_COV': '1',
                                         'ARKCC_RMIR_PHI': '1',
                                         'ARKCC_RMIR_SSA': '1'})
            if rc != 0:
                ssa_errs.append('%s: %s' % (base,
                                            ' '.join(l2.splitlines()[:1])))
            elif read_text(out) != off[base]:
                ssa_diff.append(base)
        check(not ssa_errs, 'every unit builds with ARKCC_RMIR_SSA',
              ssa_errs[:1])
        check(not ssa_diff,
              'the slot rename changes no byte of the 95 units',
              '%d of 95 differ' % len(ssa_diff))
        want = {'functions': WANT_SSA_FUNCS,
                'translated': WANT_SSA_TRANSLATED,
                'refused': WANT_SSA_REFUSED, 'ir': WANT_SSA_IR,
                'covered': WANT_SSA_COVERED, 'inst': WANT_SSA_INST}
        bad = ['%s=%d want %d' % (k, ssa_agg[k], want[k])
               for k in want if ssa_agg[k] != want[k]]
        check(not bad,
              'the rename translates %d of %d functions and drops %d RMIR '
              'instructions' % (WANT_SSA_TRANSLATED, WANT_SSA_FUNCS,
                                WANT_PHI_INST - WANT_SSA_INST), bad)
        check(ssa_agg['verify_bad'] == WANT_SSA_VERIFY_BAD,
              'the verifier still reports %d violations' % WANT_SSA_VERIFY_BAD,
              '%d' % ssa_agg['verify_bad'])
        check(ssa_fns == WANT_SSA_FUNCS
              and ssa_saved == WANT_SSA_LOAD_SAVED,
              'the rename elides %d reads over the %d functions it builds'
              % (WANT_SSA_LOAD_SAVED, WANT_SSA_FUNCS),
              'functions=%d saved=%d' % (ssa_fns, ssa_saved))
        check(ssa_agg['translated'] == WANT_PHI_TRANSLATED
              and ssa_agg['inst'] < WANT_PHI_INST,
              'the rename keeps the translated set and shrinks it',
              '%d vs %d functions, %d vs %d insns'
              % (ssa_agg['translated'], WANT_PHI_TRANSLATED,
                 ssa_agg['inst'], WANT_PHI_INST))
        bad = ['%s=%d want %d' % (k, ssa_ref.get(k, 0), v)
               for k, v in sorted(WANT_PHI_REFUSE.items())
               if ssa_ref.get(k, 0) != v]
        check(not bad, 'the rename refuses exactly what alpha-2b refused', bad)

        # 8b. the emitted set, both arms, through the floor tool.  Its output
        # is the reading section 60's D3/D5 were written against, so it is
        # pinned here rather than trusted to a sheet of paper.
        floor_py = os.path.join(ROOT, 'tools', 'measure_rmir_emit_floor.py')
        arms = {}
        for arm in ('off', 'on'):
            env = {'ARKCC_RMIR_SSA': '1'} if arm == 'on' else {}
            rc, log = run_env([sys.executable, floor_py, ARKCC], work, env)
            d = {}
            for ln in log.splitlines():
                m = re.match(r'optimistic floor\s+(\d+)', ln.strip())
                if m:
                    d['floor'] = int(m.group(1))
                    continue
                m = re.match(r'RMIR ops\s+(\d+)', ln.strip())
                if m:
                    d['ops'] = int(m.group(1))
                    continue
                m = re.match(r'LOAD\s+(\d+) -> floor', ln.strip())
                if m:
                    d['LOAD'] = int(m.group(1))
            arms[arm] = d
        want = {'off': WANT_FLOOR_OFF, 'on': WANT_FLOOR_ON}
        bad = []
        for arm in ('off', 'on'):
            for k, v in sorted(want[arm].items()):
                if arms[arm].get(k) != v:
                    bad.append('%s %s=%s want %d'
                               % (arm, k, arms[arm].get(k), v))
        check(not bad,
              'the floor tool reads LOAD %d -> %d and floor %d -> %d'
              % (WANT_FLOOR_OFF['LOAD'], WANT_FLOOR_ON['LOAD'],
                 WANT_FLOOR_OFF['floor'], WANT_FLOOR_ON['floor']), bad)
        check(arms['on'].get('LOAD', 0) < arms['off'].get('LOAD', 1)
              and arms['on'].get('floor', 0) < arms['off'].get('floor', 1)
              and arms['on'].get('ops', 0) < arms['off'].get('ops', 1),
              'the switch moves the three numbers it claims to move',
              'LOAD %s->%s ops %s->%s floor %s->%s'
              % (arms['off'].get('LOAD'), arms['on'].get('LOAD'),
                 arms['off'].get('ops'), arms['on'].get('ops'),
                 arms['off'].get('floor'), arms['on'].get('floor')))

        # 8c. the four fixtures: what the rename can and cannot reach.
        sfix = os.path.join(work, 'ssa_fix.c')
        with open(sfix, 'w', encoding='utf-8') as fh:
            fh.write('int f1(int a) { int x; x = a + 1; x = x * 3; return x; }\n'
                     'int f2(int a, int b) { return a * b; }\n'
                     'int f3(int c, int a, int b) { int x; if (c) x = a + 1; '
                     'else x = b * 2; return x; }\n'
                     'int f4(int n) { int s = 0; int i; for (i = 0; i < n; i++) '
                     's += i; return s; }\n')
        counts = {}
        for arm in ('off', 'on'):
            env = {'ARKCC_RMIR_COV': '1', 'ARKCC_RMIR_PHI': '1',
                   'ARKCC_RMIR_DUMP': '1'}
            if arm == 'on':
                env['ARKCC_RMIR_SSA'] = '1'
            cmd, _o = unit_argv(ARKCC, work, sfix, STACK, 'fx_%s.s' % arm)
            rc, log = run_env(cmd, work, env)
            cur, per = None, {}
            for ln in log.splitlines():
                m = re.match(r'rmir (f\d) n=', ln.strip())
                if m:
                    cur = m.group(1)
                    per.setdefault(cur, 0)
                    continue
                if cur and ' LOAD ' in ln:
                    per[cur] += 1
            counts[arm] = per
        check(counts['off'] == WANT_SSA_FIXTURE_OFF,
              'the fixtures read %s without the rename'
              % ', '.join('%s=%d' % (k, WANT_SSA_FIXTURE_OFF[k])
                          for k in sorted(WANT_SSA_FIXTURE_OFF)),
              '; '.join('%s=%s' % kv for kv in sorted(counts['off'].items())))
        check(counts['on'] == WANT_SSA_FIXTURE_ON,
              'with the rename only the join read and the loop reads survive',
              '; '.join('%s=%s' % kv for kv in sorted(counts['on'].items())))

        # --- 9. alpha-4: the value form (S63) -----------------------------
        # Section 62.6 step 1: a frame slot whose every definition this
        # function can name becomes a value, and a join becomes a phi over
        # values instead of a store to a phi slot.  Nothing is emitted -- the
        # reading is the census, the dump and the floor tool -- and the point
        # of the check is the *coverage*: with the strict mask of S67 the
        # form applies in 207 of 212 functions, and the whole-corpus floor
        # drops to 6,833 -- section 66.4 D5 asked for 6,900.  Nothing is
        # emitted; the byte-identity below is the proof.
        #
        # The dump is read here for one reason: D3 is a statement about the
        # functions the form applies in, and the only per-function evidence
        # is the `rmir-valf` marker plus the op list under it.
        val_agg = dict((k, 0) for k in ('functions', 'translated', 'refused',
                                        'ir', 'covered', 'inst',
                                        'verify_bad'))
        val_ref, val_diff, val_errs = {}, [], []
        val_saved = 0
        val_d = {}
        val_pslots = val_pstores = 0
        valf, kept, classes = set(), set(), {}
        named_store = [0, 0]      # [named, unnamed]
        valmem_n = {}             # rmir-valmem: RM_LOAD left per function
        valsot_mem = {}           # rmir-valslot 'mem' per function
        valsw_mem = {}            # rmir-valslotw 'mem' per function
        n_valmem = 0
        opstotal = 0
        line_re = re.compile(r'^\s*\d+ \S+ ([A-Z0-9_]+)\s+\S+ \S+'
                             r'(?: \[[^\]]*\])? val=-?\d+ aux=-?\d+')
        for src in corpus_units():
            base = os.path.basename(src)
            env = {'ARKCC_RMIR_COV': '1', 'ARKCC_RMIR_PHI': '1',
                   'ARKCC_RMIR_VAL': '1', 'ARKCC_RMIR_LS': '1',
                   'ARKCC_RMIR_DUMP': '1'}
            got, r, log = census_unit(ARKCC, work, src, env)
            if got is None:
                val_errs.append('%s: %s' % (base, log))
                continue
            for k in val_agg:
                val_agg[k] += got.get(k, 0)
            for k, v in r.items():
                val_ref[k] = val_ref.get(k, 0) + v
            local, cur, ops = set(), None, {}
            for ln in log.splitlines():
                if ln.startswith('rmir-ssa: '):
                    d = dict((k, int(v)) for k, v in
                             (kv.split('=') for kv in
                              ln[len('rmir-ssa: '):].split()))
                    val_saved += d['load_saved']
                elif ln.startswith('rmir-val: '):
                    d = dict((k, int(v)) for k, v in
                             (kv.split('=') for kv in
                              ln[len('rmir-val: '):].split()))
                    for k in ('functions', 'phi', 'param', 'read', 'retry'):
                        val_d[k] = val_d.get(k, 0) + d[k]
                elif ln.startswith('rmir-phi: '):
                    for kv in ln[len('rmir-phi: '):].split():
                        k, v = kv.split('=')
                        if k == 'slots':
                            val_pslots += int(v)
                        elif k == 'stores':
                            val_pstores += int(v)
                elif ln.startswith('rmir-ls ') and ': values=' in ln:
                    nm, rest = ln[len('rmir-ls '):].split(': ', 1)
                    dd = dict((k, int(v)) for k, v in
                              (kv.split('=') for kv in rest.split()))
                    if dd['spills8'] <= 4:
                        local.add(nm)
                elif ln.startswith('rmir-valf '):
                    valf.add((base, ln[len('rmir-valf '):].split(':')[0]))
                elif ln.startswith('rmir-valmem '):
                    nm, rest = ln[len('rmir-valmem '):].split(': ', 1)
                    valmem_n[nm] = int(rest.split('=')[1])
                    n_valmem += 1
                elif ln.startswith('rmir-valslot '):
                    nm, rest = ln[len('rmir-valslot '):].split(': ', 1)
                    dd = dict((k, int(v)) for k, v in
                              (kv.split('=') for kv in rest.split()))
                    valsot_mem[nm] = dd['mem']
                elif ln.startswith('rmir-valslotw '):
                    nm, rest = ln[len('rmir-valslotw '):].split(': ', 1)
                    dd = dict((k, int(v)) for k, v in
                              (kv.split('=') for kv in rest.split()))
                    valsw_mem[nm] = dd['mem']
                elif ln.startswith('rmir ') and ' n=' in ln:
                    cur = ln.strip()[len('rmir '):].split(' n=')[0]
                else:
                    m = line_re.match(ln.strip())
                    if m and cur is not None:
                        op = m.group(1)
                        ops.setdefault(cur, []).append(
                            (op, 'name=' in ln))
            for nm, ls in ops.items():
                if nm not in local:
                    continue
                kept.add((base, nm))
                if (base, nm) not in valf:
                    continue
                for op, named in ls:
                    opstotal += 1
                    classes[op] = classes.get(op, 0) + 1
                    if op == 'STORE':
                        named_store[0 if named else 1] += 1
            cmd, out = unit_argv(ARKCC, work, src, STACK, 'val.s')
            rc, l2 = run_env(cmd, work, env)
            if rc != 0:
                val_errs.append('%s: %s'
                                % (base, ' '.join(l2.splitlines()[:1])))
            elif read_text(out) != off[base]:
                val_diff.append(base)
        # S88: the plan now admits one- and two-byte cells, so the census it
        # has to agree with is the wide one (`rmir-valslotw`).  The narrow
        # census keeps counting a byte cell as memory, which is what it is
        # for -- the pinned D5 reading -- but it is no longer the rule the
        # plan applies.
        # S88 put the plan's admission rule between the two censuses: it takes
        # every cell the wide census takes (widths 1, 2 and 4) and adds one
        # rule of its own -- a cell must name one width everywhere, because the
        # value form keeps one register and one normalisation for it.  So the
        # honest invariant is the one-sided bound that carries the safety:
        #
        #     valmem  >=  valsotw.mem
        #
        # every cell the wide (safety) rule keeps in memory, the plan keeps too.
        # The plan may keep *more*: it also demands one width per cell, and it
        # holds its own phi slots, which no IR census can see.  An equality
        # against either census now measures a rule that is not the rule; what
        # must never happen is the plan promoting a cell the wide rule refuses.
        d4 = ['%s valmem=%d < valsotw.mem=%d' % (n, valmem_n[n], valsw_mem[n])
              for n in sorted(valmem_n)
              if n in valsw_mem and valmem_n[n] < valsw_mem[n]]
        if n_valmem != WANT_VAL_FNS:
            d4.insert(0, 'valmem lines=%d want %d' % (n_valmem, WANT_VAL_FNS))
        check(not d4,
              'D4: the %d value-formed functions keep at least what the wide '
              'slot census keeps in memory' % WANT_VAL_FNS, d4[:2])
        check(not val_errs, 'every unit builds with ARKCC_RMIR_VAL',
              val_errs[:1])
        check(not val_diff,
              'the value form changes no byte of the 95 units',
              '%d of 95 differ' % len(val_diff))
        want = {'functions': WANT_VAL_FUNCS,
                'translated': WANT_VAL_TRANSLATED,
                'refused': WANT_VAL_REFUSED, 'ir': WANT_VAL_IR,
                'covered': WANT_VAL_COVERED, 'inst': WANT_VAL_INST}
        bad = ['%s=%d want %d' % (k, val_agg[k], want[k])
               for k in want if val_agg[k] != want[k]]
        check(not bad,
              'the value form translates %d of %d functions and drops %d '
              'RMIR instructions' % (WANT_VAL_TRANSLATED, WANT_VAL_FUNCS,
                                     WANT_PHI_INST - WANT_VAL_INST), bad)
        check(val_agg['verify_bad'] == WANT_VAL_VERIFY_BAD,
              'the verifier reports %d violations under the value form'
              % WANT_VAL_VERIFY_BAD, '%d' % val_agg['verify_bad'])
        check(val_saved == WANT_VAL_SSA_LOAD_SAVED,
              'the value form elides %d reads where the values are formed, '
              'the rest it hands back' % WANT_VAL_SSA_LOAD_SAVED,
              '%d' % val_saved)
        bad = ['%s=%d want %d' % (k, val_d.get(k, 0), v)
               for k, v in sorted({'functions': WANT_VAL_FNS,
                                   'param': WANT_VAL_PARAM,
                                   'phi': WANT_VAL_PHI,
                                   'read': WANT_VAL_READ,
                                   'retry': WANT_VAL_RETRY}.items())
               if val_d.get(k, 0) != v]
        check(not bad,
              'the value form applies in %d of %d functions (%d decline its '
              'pre-scan or fall back, %d reads, %d phi)'
              % (WANT_VAL_FNS, WANT_VAL_TRANSLATED, WANT_VAL_RETRY,
                 WANT_VAL_READ, WANT_VAL_PHI), bad)
        check(val_d.get('functions', 0) + val_d.get('retry', 0)
              <= WANT_VAL_TRANSLATED,
              'no function is counted both as value-formed and as a fallback',
              '%d + %d > %d' % (val_d.get('functions', 0),
                                val_d.get('retry', 0), WANT_VAL_TRANSLATED))
        check(val_pslots == WANT_VAL_PHI_SLOTS
              and val_pstores == WANT_VAL_PHI_STORES,
              'the value form turns %d joins into a phi value, leaving %d phi '
              'slots and %d edge stores'
              % (WANT_VAL_PHI, WANT_VAL_PHI_SLOTS, WANT_VAL_PHI_STORES),
              'slots=%d stores=%d' % (val_pslots, val_pstores))
        bad = ['%s=%d want %d' % (k, val_ref.get(k, 0), v)
               for k, v in sorted(WANT_PHI_REFUSE.items())
               if val_ref.get(k, 0) != v]
        check(not bad, 'the value form refuses exactly what alpha-2b refused',
              bad)

        # 9b. the mixed form, read off the dump: inside the functions the form
        # applies in, no join is left as an edge store (PEDGE 0) and no
        # four-byte GETARG survives (every parameter is a PARAM value).  What
        # stays in memory is exactly the slots the strict mask declined, so
        # LOAD and STORE do not vanish -- the 80 unnamed STOREs are those
        # cells and the 13 named ones are globals the program writes.
        check(len(kept) == WANT_VAL_KEPT and len(valf) == WANT_VAL_FNS,
              'the dump marks %d value-formed functions among the %d the '
              'floor tool prices' % (WANT_VAL_FNS, WANT_VAL_KEPT),
              'kept=%d valf=%d' % (len(kept), len(valf)))
        bad = ['%s=%d want %d' % (k, classes.get(k, 0), v)
               for k, v in sorted(WANT_VAL_CLASS.items())
               if classes.get(k, 0) != v]
        check(not bad,
              'inside the coverage PEDGE and GETARG are 0, and LOAD/STORE '
              'only touch the slots the mask declined', bad)
        check(named_store[1] == WANT_VAL_UNNAMED_STORE
              and named_store[0] == WANT_VAL_NAMED_STORE,
              'the STOREs left are %d unqualified slots and %d globals'
              % (WANT_VAL_UNNAMED_STORE, WANT_VAL_NAMED_STORE),
              'unnamed=%d named=%d' % (named_store[1], named_store[0]))
        check(opstotal == WANT_VAL_OPSTOTAL,
              'the %d functions carry %d RMIR instructions' % (WANT_VAL_FNS,
                                                              WANT_VAL_OPSTOTAL),
              '%d' % opstotal)

        # 9c. the floor tool under the value form, over the same 206
        # functions.  This is the number D5 would have been measured against.
        val_arm = {}
        rc, log = run_env([sys.executable, floor_py, ARKCC], work,
                          {'ARKCC_RMIR_VAL': '1'})
        for ln in log.splitlines():
            t = ln.strip()
            if not t.startswith('val '):
                continue
            t = t[4:].strip()
            m = re.match(r'optimistic floor\s+(\d+)', t)
            if m:
                val_arm['floor'] = int(m.group(1))
                continue
            m = re.match(r'RMIR ops\s+(\d+)', t)
            if m:
                val_arm['ops'] = int(m.group(1))
                continue
            m = re.match(r'LOAD\s+(\d+) -> floor', t)
            if m:
                val_arm['LOAD'] = int(m.group(1))
        bad = ['%s=%s want %d' % (k, val_arm.get(k), v)
               for k, v in sorted(WANT_VAL_FLOOR.items())
               if val_arm.get(k) != v]
        check(not bad,
              'under the value form the floor tool prices the emitted set at '
              '%d (LOAD %d)'
              % (WANT_VAL_FLOOR['floor'], WANT_VAL_FLOOR['LOAD']), bad)
        check(val_arm.get('floor', 0) <= WANT_VAL_D5,
              'the mixed-form floor clears section 66.4 D5: %d <= %d'
              % (WANT_VAL_FLOOR['floor'], WANT_VAL_D5),
              '%s' % val_arm.get('floor'))

        # 9d. the fixture: one diamond, one phi value, two parameters.
        vfix = os.path.join(work, 'val_fix.c')
        with open(vfix, 'w', encoding='utf-8') as fh:
            fh.write('int f(int a, int b) {\n'
                     '    int x, y;\n'
                     '    if (a > b) { x = a + 1; } else { x = b - 1; }\n'
                     '    y = x * 2;\n'
                     '    return y + x;\n'
                     '}\n')
        cmd, _o = unit_argv(ARKCC, work, vfix, STACK, 'val_fx.s')
        rc, log = run_env(cmd, work, {'ARKCC_RMIR_COV': '1',
                                      'ARKCC_RMIR_PHI': '1',
                                      'ARKCC_RMIR_VAL': '1',
                                      'ARKCC_RMIR_DUMP': '1'})
        fx = {}
        for ln in log.splitlines():
            t = ln.strip()
            if t.startswith('rmir: '):
                for kv in t[len('rmir: '):].split():
                    k, v = kv.split('=')
                    if k in ('ir', 'inst'):
                        fx[k] = int(v)
            elif t.startswith('rmir-val: '):
                for kv in t[len('rmir-val: '):].split():
                    k, v = kv.split('=')
                    fx[k] = int(v)
            elif t.startswith('rmir-phi: '):
                for kv in t[len('rmir-phi: '):].split():
                    k, v = kv.split('=')
                    if k in ('slots', 'stores'):
                        fx[k] = int(v)
        bad = ['%s=%s want %d' % (k, fx.get(k), v)
               for k, v in sorted(WANT_VAL_FIXTURE.items())
               if fx.get(k) != v]
        check(not bad,
              'the fixture forms %d phi value and %d parameters over %d IR '
              'instructions in %d RMIR instructions'
              % (WANT_VAL_FIXTURE['phi'], WANT_VAL_FIXTURE['param'],
                 WANT_VAL_FIXTURE['ir'], WANT_VAL_FIXTURE['inst']), bad)
        check(' PHI ' in log and log.count(' PARAM ') == 2,
              'the dump shows one PHI and two PARAM, not a slot store', '')

        # --- 10. alpha-4b: the ceiling is read before the code (S64/S65) ----
        # Section 64 froze the mask and a read-only gate: measure how many
        # functions have at least one eligible slot before writing the mixed
        # form.  Every function does, which passes the gate and is exactly why
        # the gate cannot decide the slice: what matters is the traffic on
        # those slots, and it is 396 reads and 266 writes while 619 reads sit
        # on slots that stay in memory.  Even with the two most generous terms
        # (every PEDGE, every four-byte GETARG) the floor cannot reach 6,600,
        # so section 65 withdraws alpha-4b without implementing it.
        vs = {}
        masks = {}
        keep_names = set()
        g4 = 0
        vslot_re = re.compile(r'^rmir (\S+) n=(\d+)$')
        for src in corpus_units():
            env = {'ARKCC_RMIR_COV': '1', 'ARKCC_RMIR_PHI': '1',
                   'ARKCC_RMIR_LS': '1', 'ARKCC_RMIR_DUMP': '1'}
            got, r, log = census_unit(ARKCC, work, src, env)
            if got is None:
                continue
            cur, cur_g4 = None, 0
            for ln in log.splitlines():
                t2 = ln.strip()
                for tag in ('rmir-valslot: ', 'rmir-valslotw: '):
                    if t2.startswith(tag):
                        key = tag.split(':')[0]
                        for kv in t2[len(tag):].split():
                            k, v = kv.split('=')
                            key2 = '%s.%s' % (key, k)
                            vs[key2] = vs.get(key2, 0) + int(v)
                if t2.startswith('rmir-val: '):
                    # the value form must still be off in this walk: the mask
                    # is a statement about the IR, not about alpha-4
                    pass
                elif t2.startswith('rmir-ls ') and ': values=' in t2:
                    nm, rest = t2[len('rmir-ls '):].split(': ', 1)
                    dd = dict((k, int(v)) for k, v in
                              (kv.split('=') for kv in rest.split()))
                    if dd['spills8'] <= 4:
                        keep_names.add(nm)
                    continue
                elif t2.startswith('rmir-valslot '):
                    nm, rest = t2[len('rmir-valslot '):].split(': ', 1)
                    masks[nm] = dict((k, int(v)) for k, v in
                                     (kv.split('=') for kv in rest.split()))
                    continue
                m = vslot_re.match(t2)
                if m:
                    if cur is not None and cur in keep_names:
                        g4 += cur_g4
                    cur, cur_g4 = m.group(1), 0
                    continue
                m = line_re.match(t2)
                if m and cur is not None and m.group(1) == 'GETARG':
                    if ((int(t2.rsplit('aux=', 1)[-1]) >> 8) & 0xFFFFFF) == 4:
                        cur_g4 += 1
            if cur is not None and cur in keep_names:
                g4 += cur_g4

        bad = []
        for k in sorted(WANT_VS_AGG):
            got_v = vs.get('rmir-valslot.' + k)
            if got_v != WANT_VS_AGG[k]:
                bad.append('valslot.%s=%s want %d' % (k, got_v, WANT_VS_AGG[k]))
        for k in sorted(WANT_VSW_AGG):
            got_v = vs.get('rmir-valslotw.' + k)
            if got_v != WANT_VSW_AGG[k]:
                bad.append('valslotw.%s=%s want %d'
                           % (k, got_v, WANT_VSW_AGG[k]))
        check(not bad,
              'the mask finds an eligible slot in all %d functions, and the '
              'width model only adds %d reads'
              % (WANT_VS_AGG['functions'],
                 WANT_VSW_AGG['reads'] - WANT_VS_AGG['reads']),
              '; '.join(bad))

        r_sum = sum(masks[n]['reads'] for n in keep_names if n in masks)
        w_sum = sum(masks[n]['writes'] for n in keep_names if n in masks)
        bad = []
        if len(keep_names) != WANT_VS_FLOOR['covered']:
            bad.append('priced=%d want %d'
                       % (len(keep_names), WANT_VS_FLOOR['covered']))
        if r_sum != WANT_VS_FLOOR['reads']:
            bad.append('reads=%d want %d' % (r_sum, WANT_VS_FLOOR['reads']))
        if w_sum != WANT_VS_FLOOR['writes']:
            bad.append('writes=%d want %d' % (w_sum, WANT_VS_FLOOR['writes']))
        if g4 != WANT_GETARG4:
            bad.append('getarg4=%d want %d' % (g4, WANT_GETARG4))
        check(not bad,
              'the priced set can drop %d reads and %d writes; the rest stay '
              'in memory' % (WANT_VS_FLOOR['reads'],
                             WANT_VS_FLOOR['writes']),
              '; '.join(bad))

        # Section 64.5 withdrew alpha-4b because even its upper bound cleared
        # D5.  Section 81 re-prices that same arithmetic on the S81 census: the
        # bound falls to %d, below D5 %d, and alpha-4b stays withdrawn -- it was
        # superseded by the value form in section 66, not revived by this drop.
        # The check pins the arithmetic so the number cannot go stale.
        check(WANT_VS_UB_FLOOR == 7776 - (WANT_VS_FLOOR['reads']
                                          + WANT_VS_FLOOR['writes']
                                          + WANT_GETARG4 + 278),
              'the 64.5 upper bound re-prices to %d on the S81 census (D5 %d, '
              'lower on purpose; alpha-4b stays withdrawn)'
              % (WANT_VS_UB_FLOOR, WANT_VS_D5),
              '')

        # --- 11. the mixed form clears its gate (S67) ----------------------
        # Section 66 froze D5 at "whole-corpus floor <= 6,900" and one
        # withdrawal clause: if the mixed form does not land on the traffic
        # hotspots, withdraw with a written reading.  Both readings are
        # asserted above; what is left is the arithmetic, so a reader can see
        # where each saved op came from without re-running anything.  The floor
        # tool prints one line per op class; the class deltas between the two
        # arms must add up to the floor difference, and they do (S81 reading):
        #   gain  LOAD 1019-99 + STORE 353-62 + PEDGE 140 + GETARG 189
        #         + STOREIDX 561-529                       = 1,572
        #   loss  MOVI floor 720-276 (phi/edge + S92 index values) = 444
        #   loss  TRUNC 75-71 (the value form re-forms 4 truncations) = 4
        #   7,118 - (1,572 - 444 - 4) = 5,994
        # A drift in any pinned constant breaks the sum.
        service = (WANT_FLOOR_OFF['LOAD'] - WANT_VAL_FLOOR['LOAD']   # 920
                   + (353 - 62)                                      # 291
                   + 140                                             # PEDGE
                   + 189                                             # GETARG
                   + (561 - 529))                                    # 32
        added = 720 - 276        # MOVI floor: phi/edge and S92 index values
        trunc = 75 - 71          # the value form re-forms 4 truncations
        check(WANT_FLOOR_OFF['floor'] - (service - added - trunc)
              == WANT_VAL_FLOOR['floor'],
              'the %d service ops the mixed form removes, minus the %d MOVI and '
              '%d TRUNC it adds, take 7,118 to %d'
              % (service, added, trunc, WANT_VAL_FLOOR['floor']),
              '%d - (%d - %d - %d)' % (WANT_FLOOR_OFF['floor'], service, added,
                                      trunc))
        check(WANT_VAL_FLOOR['floor'] <= WANT_VAL_D5 and WANT_VAL_FNS >= 180,
              'D5 is met (%d <= %d) and coverage clears its floor (%d >= 180)'
              % (WANT_VAL_FLOOR['floor'], WANT_VAL_D5, WANT_VAL_FNS), '')

        # --- 12. the block move has no material (S68) ----------------------
        # Section 66.3's B1 would fuse consecutive single-register PUSH/POP
        # into one multi-register move; 66.5's second clause withdraws it
        # below 300 saved instructions.  The tool reads the shipped emitter,
        # not a model, and the answer is what closes the B segment.
        bm_py = os.path.join(ROOT, 'tools', 'measure_block_move.py')
        rc, log = run_env([sys.executable, bm_py, ARKCC], work, {})
        bm = {}
        pat = {'functions': r'^functions\s+(\d+)',
               'push_single': r'^PUSH instructions\s+\d+ \((\d+)',
               'pop_single': r'^POP instructions\s+\d+ \((\d+)',
               'push': r'^PUSH instructions\s+(\d+)',
               'pop': r'^POP instructions\s+(\d+)',
               'runs': r'^functions with a run\s+(\d+)',
               'saved': r'^block-move saving\s+(\d+)'}
        for k, rx in pat.items():
            m = re.search(rx, log, re.M)
            if m:
                bm[k] = int(m.group(1))
        bad = ['%s=%s want %d' % (k, bm.get(k), v)
               for k, v in sorted(WANT_BM.items()) if bm.get(k) != v]
        check(not bad,
              'the text emitter leaves %d PUSH / %d POP instructions, only %d '
              'and %d single-register, worth %d to a block move'
              % (WANT_BM['push'], WANT_BM['pop'], WANT_BM['push_single'],
                 WANT_BM['pop_single'], WANT_BM['saved']), bad)
        check(bm.get('saved', 0) < WANT_BM_CLAUSE,
              '66.5 clause 2 fires: %d < %d, so B1 is withdrawn before it is '
              'written and B2/B3 with it' % (WANT_BM['saved'], WANT_BM_CLAUSE),
              '%s' % bm.get('saved'))

        # --- 5. the crop matrix compiles ----------------------------------
        bad = flag_matrix(work)
        if bad is None:
            skip('the two RMIR builds compile', 'no C compiler')
        else:
            check(not bad, 'the two RMIR builds compile', '; '.join(bad))

        return 1 if H.failures else 0
    finally:
        if '--keep' not in sys.argv:
            shutil.rmtree(work, ignore_errors=True)


def flag_matrix(work):
    """Compile backend_arm.c with RMIR on and off (MIR on in both).

    Returns a list of failures (empty = both compiled), or None when there is
    no C compiler to ask."""
    cc = os.environ.get('CC') or shutil.which('gcc')
    if not cc:
        return None
    src = os.path.join(ROOT, 'src', 'backend', 'arm', 'backend_arm.c')
    base = [cc, '-O0', '-std=c99', '-Wno-unused-parameter',
            '-Wno-unused-but-set-variable', '-Wno-unused-variable',
            '-Wno-unused-function',
            '-I', os.path.join(ROOT, 'include'), '-fsyntax-only', src]
    bad = []
    for rmir in (0, 1):
        cmd = base + ['-DARKCC_FEATURE_MIR=1',
                      '-DARKCC_FEATURE_RMIR=%d' % rmir]
        p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        if p.returncode != 0:
            out = p.stdout.decode('utf-8', 'replace')
            first = [ln for ln in out.splitlines() if 'error' in ln]
            bad.append('RMIR=%d: %s'
                       % (rmir, (first or ['rc=%d' % p.returncode])[0]))
    return bad


if __name__ == '__main__':
    sys.exit(main())
