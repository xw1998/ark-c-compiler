"""alpha-5 second census: inside a basic block, which promotable slot reads are
redundant (the value is already live in a register from an earlier read, or was
just written by a STORE in the same block)?

Per block (a LABEL/JMP/RET boundary splits blocks), for a promotable slot:
  - STORE s   -> s is now "in a register" (writes are cheap to keep)
  - PUSH_VAR s-> if s is already in a register, this load is redundant;
                 otherwise it becomes a load, s is now in a register
A call (IR_CALL), inline asm, or any PUSH_ADDR in the block clears the cache.

Reported:
  wr_then_rd   reads that follow a write of the same slot in the block
  rd_again     reads that repeat an earlier read of the same slot in the block
  cache_clear  how many blocks ended with a non-empty cache (upper bound)
"""
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CORPUS_DIRS = ['examples/ark_test/Core/Src',
               'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Src']
INC_DIRS = [os.path.join(ROOT, p) for p in [
    'examples/ark_test/Core/Inc', 'examples/ark_test/Core/Inc/HAL_Driver/Inc',
    'examples/ark_test/Drivers/STM32F4xx_HAL_Driver/Inc',
    'examples/ark_test/Drivers/CMSIS/Device/ST/STM32F4xx/Include',
    'examples/ark_test/Drivers/CMSIS/Include', 'stdlib/include']]
COMMON = ['-D', 'STM32F401xE', '-D', 'USE_HAL_DRIVER', '--reloc-data']
for _d in INC_DIRS:
    COMMON += ['-I', _d]

FN_RE = re.compile(r'^irfunc (\S+) ')
OP_RE = re.compile(r'^\s*(\d+)\s+(\w+)\s+val=(-?\d+)\s+aux=0x([0-9a-fA-F]+)')
VOL = 0x10000
BARRIER = {'CALL', 'ASM', 'PUSH_ADDR', 'ALLOCA', 'SMC', 'MEMCPY'}


def units():
    out = []
    for d in CORPUS_DIRS:
        full = os.path.join(ROOT, d)
        for f in sorted(os.listdir(full)):
            if f.endswith('.c') and not f.startswith('_') and '_template' not in f:
                out.append(os.path.join(full, f))
    return out


def dump(arkcc, src, flags):
    env = dict(os.environ)
    env['ARKCC_DUMP_IR'] = '1'
    out = os.path.join(tempfile.gettempdir(), 'a5b_' + os.path.basename(src) + '.s')
    cmd = [arkcc, '-target', 'arm', '-O2', '-mcpu', 'Cortex-M4', '-S', src,
           '-o', out] + COMMON + flags
    p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    return p.stderr


def census_one(src, arkcc, flags):
    log = dump(arkcc, src, flags)
    t = dict(wr_then_rd=0, rd_again=0, blocks=0, cache_hits=0, ldr=0, str_=0)
    # pass 1: which offsets are address-taken or are parameters, per function
    fn = None
    for line in log.splitlines():
        m = FN_RE.match(line.strip())
        if m:
            if fn:
                _blocks(fn, t)
            fn = dict(rows=[], taken=set(), params=set(), store={})
            continue
        if fn is None:
            continue
        m = OP_RE.match(line)
        if not m:
            continue
        _, op, val, aux = m.groups()
        val = int(val); aux = int(aux, 16)
        if op == 'GETARG':
            fn['params'].add(val)
        elif op == 'PUSH_ADDR':
            fn['taken'].add(val)
        fn['rows'].append((op, val, aux))
    if fn:
        _blocks(fn, t)
    return t


def _blocks(fn, t):
    taken = fn['taken']
    cache = {}
    for op, val, aux in fn['rows']:
        if op in ('LABEL', 'LABEL_NAMED', 'JMP', 'JMP_NAMED', 'RETURN', 'JZ',
                  'JNZ', 'CMP_JMP_EQ', 'FUNC_BEGIN', 'FUNC_END'):
            cache.clear()
            t['blocks'] += 1
            continue
        if op in BARRIER:
            cache.clear()
            continue
        if op in taken or op in fn['params']:
            continue
        if op == 'STORE':
            if not (aux & VOL):
                t['str_'] += 1
                cache[val] = 'store'
        elif op == 'PUSH_VAR':
            if aux & VOL:
                cache.pop(val, None)
                continue
            t['ldr'] += 1
            if val in cache:
                t['cache_hits'] += 1
                if cache[val] == 'store':
                    t['wr_then_rd'] += 1
                    cache[val] = 'store_used'
                else:
                    t['rd_again'] += 1
            else:
                cache[val] = 'load'


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else './arkcc.exe'
    flags = []
    if '--flags' in sys.argv:
        flags = sys.argv[sys.argv.index('--flags') + 1].split()
    us = units()
    tot = dict(wr_then_rd=0, rd_again=0, blocks=0, cache_hits=0, ldr=0, str_=0)
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(lambda s: census_one(s, arkcc, flags), us))
    for r in rows:
        for k in tot:
            tot[k] += r[k]
    print('units=%d blocks=%d promotable-ldr=%d promotable-str=%d' % (
        len(us), tot['blocks'], tot['ldr'], tot['str_']))
    print('redundant reads inside a block=%d  (write-then-read %d, read-again %d)' % (
        tot['cache_hits'], tot['wr_then_rd'], tot['rd_again']))
    print('share of promotable loads=%.1f%%' % (
        100.0 * tot['cache_hits'] / max(1, tot['ldr'])))


if __name__ == '__main__':
    main()
