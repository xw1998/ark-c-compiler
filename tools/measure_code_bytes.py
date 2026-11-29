#!/usr/bin/env python3
"""Machine-code bytes for the 95-TU HAL corpus (S71 byte re-pricing).

Every yardstick in this project until now was an **instruction count**: the
`.s` text the backend writes, one line per instruction.  That is the right
measure for "how many instructions does the emitter produce", but armcc's
5,619 is an instruction count *and* 13,920 bytes, i.e. 2.48 bytes per
instruction -- a heavily 16-bit Thumb mix.  A compiler that emits the same
number of instructions in 32-bit encodings is a different distance away in
flash than in instructions.

This tool answers the byte question directly: it compiles every corpus unit to
an object and reads the code-section length out of the `ARKOBJ2` header the
object writer fills in (`src/compiler.c`).  That is the same figure
docs/COMPARISON.md quotes for arkc, so the two sides of the comparison are
measured the same way (armcc's side came from `fromelf`'s SHF_EXECINSTR sizes).

Usage:
    python tools/measure_code_bytes.py [path/to/arkcc.exe] [--threads N]

Prints two arms:

    BASE     H.BASE, the 33-switch text line (10,106 instructions)
    STACK    BASE plus -fopt-chainfold/-fopt-pushpop/-fopt-remat (9,588)

and, per arm, instructions / bytes / bytes-per-instruction, plus the ratio to
armcc 5.06u7 `-O2` on the same corpus (5,619 instructions / 13,920 bytes).
"""
import os
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H                       # noqa: E402

STACK = ['-fopt-chainfold', '-fopt-pushpop', '-fopt-remat']

ARMCC_INSNS = 5619
ARMCC_BYTES = 13920


def parse_code_len(path):
    """Code-section length from an ARKOBJ2 header, as src/compiler.c writes it."""
    with open(path, 'rb') as f:
        head = f.read(12)
    if head[:8] != b'ARKOBJ2\n':
        raise ValueError('not an ARKOBJ2 object: %s' % path)
    return struct.unpack('<I', head[8:12])[0]


def build_obj(arkcc, work, src, flags, tag):
    out = os.path.join(work, '%s.o' % tag)
    cmd = [arkcc] + H.ASM_ARM + H.COMMON + ['-c', '-o', out, src]
    for d in H.INC_DIRS:
        cmd += ['-I', d]
    cmd += list(H.BASE) + list(flags)
    p = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    if p.returncode != 0:
        log = p.stdout.decode('utf-8', 'replace').strip().splitlines()
        return None, (log or ['object build failed'])[0]
    try:
        return parse_code_len(out), None
    except ValueError as e:                            # pragma: no cover
        return None, str(e)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    arkcc = os.path.abspath(args[0] if args else (
        './arkcc.exe' if os.name == 'nt' else './arkcc'))
    if not os.path.exists(arkcc):
        print('FAIL  arkcc not found: %s' % arkcc)
        return 2
    threads = 4
    for a in sys.argv[1:]:
        if a.startswith('--threads='):
            threads = int(a.split('=', 1)[1])

    units = H.corpus_units()
    if len(units) != 95:
        print('FAIL  corpus is %d files, expected 95' % len(units))
        return 2

    work = tempfile.mkdtemp(prefix='arkcc_bytes_')
    arms = [('BASE', []), ('STACK', STACK)]
    total = {}

    for name, flags in arms:
        def one(src, name=name, flags=flags):
            base = os.path.basename(src)
            txt, err = H.build_asm(arkcc, work, src, flags,
                                   '%s_s_%s' % (name, base.replace('.', '_')))
            if txt is None:
                return base, None, None, err
            nbytes, err = build_obj(arkcc, work, src, flags,
                                    '%s_o_%s' % (name, base.replace('.', '_')))
            if nbytes is None:
                return base, H.insn_count(txt), None, err
            return base, H.insn_count(txt), nbytes, None

        with ThreadPoolExecutor(max_workers=threads) as ex:
            rows = list(ex.map(one, units))
        errs = [(b, e) for b, _, nb, e in rows if nb is None]
        if errs:
            print('FAIL  %s arm: %s' % (name, errs[0][1]))
            return 1
        insns = sum(r[1] for r in rows)
        nbytes = sum(r[2] for r in rows)
        total[name] = (insns, nbytes)
        print('%s rows (nonzero bytes):' % name)
        for base, i, b, _ in sorted(rows, key=lambda r: -r[2]):
            if b:
                print('    %-40s %5d insns %6d B %5.2f B/insn'
                      % (base, i, b, b / float(i) if i else 0.0))

    print()
    print('%-8s %8s %10s %10s %10s %10s' %
          ('arm', 'insns', 'bytes', 'B/insn', 'x insns', 'x bytes'))
    for name, _ in arms:
        i, b = total[name]
        print('%-8s %8d %10d %10.3f %9.3fx %9.3fx'
              % (name, i, b, b / float(i), i / float(ARMCC_INSNS),
                 b / float(ARMCC_BYTES)))
    print('%-8s %8d %10d %10.3f %10s %10s'
          % ('armcc -O2', ARMCC_INSNS, ARMCC_BYTES,
             ARMCC_BYTES / float(ARMCC_INSNS), '1.000x', '1.000x'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
