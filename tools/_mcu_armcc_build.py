#!/usr/bin/env python3
"""Compile every translation unit of the compiler with armcc (Cortex-M4).

Usage: _mcu_armcc_build.py [outdir]
Reports ok/bad counts and keeps the first error of each failing unit.
"""
import glob, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CC = r'D:/Keil_v5/ARM/ARMCC/bin/armcc.exe'
out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else
                      os.path.join(ROOT, 'build_plat', 'mcuobj'))
os.makedirs(out, exist_ok=True)

srcs = (sorted(glob.glob(os.path.join(ROOT, 'src/*.c'))) +
        sorted(glob.glob(os.path.join(ROOT, 'src/backend/*/*.c'))) +
        [os.path.join(ROOT, p) for p in
         ('src/backend/registry.c',)] +
        sorted(glob.glob(os.path.join(ROOT, 'port/stm32/*.c'))))
ok = bad = 0
for s in srcs:
    rel = os.path.relpath(s, ROOT).replace(os.sep, '_').replace('/', '_')
    o = os.path.join(out, rel + '.o')
    p = subprocess.run([CC, '--cpu', 'Cortex-M4', '--c99', '-O2', '-c',
                        '-I', os.path.join(ROOT, 'include'),
                        '-o', o, s],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if p.returncode == 0:
        ok += 1
    else:
        bad += 1
        print('FAIL %s' % os.path.relpath(s, ROOT))
        print(p.stdout.decode('utf-8', 'replace').strip().splitlines()[0][:160])
print('armcc Cortex-M4: ok=%d bad=%d' % (ok, bad))
sys.exit(1 if bad else 0)
