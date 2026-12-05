"""alpha-5 census: how much the *text* layer still has to give (it does not).

Two probes over the final BEST text, both counting "an instruction whose only job
is to put a value in a register that the very next instruction could have taken
as an operand":

  mov-imm   `MOV rD, #imm` consumed by the next three-address op
  mov-reg   `MOV rD, rS`   followed by a load/store through rD
  add-imm   `ADD|SUB rD, rS, #imm` followed by a load/store through rD

Run from the repo root:
    python tools/alpha5_fuse.py ./arkcc.exe
"""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import run_chainfold_tests as H  # noqa: E402

BEST = H.BASE + ['-fopt-bot2', '-fopt-chainfold', '-fopt-pushpop', '-fopt-addrfold',
                 '-fopt-remat', '-fopt-deadblk', '-fopt-brclean', '-fopt-ldhoist',
                 '-fopt-spill', '-fopt-bittest']

MOVI = re.compile(r'^\s+MOV(W)?\s+(r\d+),\s*#(-?(?:0x[0-9a-fA-F]+|\d+))\s*$')
MOVR = re.compile(r'^\s+MOV(W)?\s+(r\d+),\s*(r\d+)\s*$')
ADDRE = re.compile(r'^\s+(ADD|SUB)\s+(r\d+),\s*(r\d+),\s*#(-?(?:0x[0-9a-fA-F]+|\d+))\s*$')
MEMRE = re.compile(r'^\s+(LDR|STR|LDRB|STRB|LDRH|STRH|LDRSB|LDRSH)\S*\s+[^,]+,'
                   r'\s*\[(r\d+)(?:,\s*#0)?\]\s*$')
OP = re.compile(r'^\s+([A-Z][A-Z0-9.]*)\s+(.*)$')
REGS = re.compile(r'r\d+')
THREE = {'ADD', 'SUB', 'AND', 'ORR', 'EOR', 'CMP', 'CMN', 'BIC', 'MVN',
         'ADC', 'SBC', 'RSB', 'TST', 'TEQ'}


def next_real(lines, i):
    j = i + 1
    while j < len(lines) and (not lines[j].strip() or
                              lines[j].strip().startswith('@')):
        j += 1
    return j


def scan(name, text, tot):
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = MOVI.match(ln)
        if m:
            tot['mov_imm'] += 1
            rd = m.group(2)
            j = next_real(lines, i)
            if j >= len(lines):
                continue
            n = OP.match(lines[j])
            if not n:
                continue
            op, rest = n.group(1), n.group(2)
            if op in THREE:
                regs = REGS.findall(rest)
                if regs and regs[0] == rd:
                    tot['mov_imm_used'] += 1
                    if len(regs) >= 2 and regs[1] == rd:
                        tot['mov_imm_two_addr'] += 1
            continue
        m = MOVR.match(ln)
        if m:
            tot['mov_reg'] += 1
            rd = m.group(2)
            j = next_real(lines, i)
            if j < len(lines):
                mm = MEMRE.match(lines[j])
                if mm and mm.group(2) == rd:
                    tot['mov_reg_mem'] += 1
            continue
        m = ADDRE.match(ln)
        if m:
            tot['add_imm'] += 1
            rd = m.group(2)
            j = next_real(lines, i)
            if j < len(lines):
                mm = MEMRE.match(lines[j])
                if mm and mm.group(2) == rd:
                    tot['add_imm_mem'] += 1


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else './arkcc.exe'
    flags = BEST
    if '--flags' in sys.argv:
        flags = sys.argv[sys.argv.index('--flags') + 1].split()
    work = os.path.join(os.environ.get('TEMP', '/tmp'), 'a5f')
    os.makedirs(work, exist_ok=True)
    text, errs = H.corpus_build(arkcc, work, flags, 'a5f', H.corpus_units())
    if errs:
        print('build errors:', errs[:3])
        return
    tot = dict(mov_imm=0, mov_imm_used=0, mov_imm_two_addr=0,
               mov_reg=0, mov_reg_mem=0, add_imm=0, add_imm_mem=0)
    for name, t in text.items():
        if t is not None:
            scan(name, t, tot)
    print('MOV imm = %d, consumed by a three-address op next = %d (two-address '
          'update %d)' % (tot['mov_imm'], tot['mov_imm_used'],
                          tot['mov_imm_two_addr']))
    print('MOV reg = %d, followed by a memory op through the destination = %d'
          % (tot['mov_reg'], tot['mov_reg_mem']))
    print('ADD|SUB rD,rS,#imm = %d, followed by a memory op through rD = %d'
          % (tot['add_imm'], tot['add_imm_mem']))


if __name__ == '__main__':
    main()
