"""alpha-5 ceiling census: how much of the stack-machine text is "a local
scalar that a real register allocator would keep in a register"?

Reads ARKCC_DUMP_IR=1 for every corpus unit and classifies every IR operand:

  PUSH_VAR  val=<off> name=<x>   read of a named slot
  STORE     val=<off> name=<x>   write of a named slot
  PUSH_ADDR val=<off>            address of a slot -> not promotable

A slot is PROMOTABLE when no PUSH_ADDR in the same function mentions it and it
is not a parameter slot (GETARG).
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
    out = os.path.join(tempfile.gettempdir(), 'a5_' + os.path.basename(src) + '.s')
    cmd = [arkcc, '-target', 'arm', '-O2', '-mcpu', 'Cortex-M4', '-S', src,
           '-o', out] + COMMON + flags
    p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    return p.stderr


def census_one(src, arkcc, flags):
    log = dump(arkcc, src, flags)
    stats = dict(read=0, write=0, read_promo=0, write_promo=0,
                 addr=0, params=0, funcs=0, promo_slots=0, slots=0,
                 read_vol=0, dead_store=0)
    fn = None
    for line in log.splitlines():
        m = FN_RE.match(line.strip())
        if m:
            if fn:
                _finish(fn, stats)
            fn = dict(taken=set(), params=set(), reads={}, writes={},
                      order=[])
            stats['funcs'] += 1
            continue
        if fn is None:
            continue
        m = OP_RE.match(line)
        if not m:
            continue
        _, op, val, aux = m.groups()
        val = int(val)
        aux = int(aux, 16)
        if op == 'GETARG':
            fn['params'].add(val)
        elif op == 'PUSH_ADDR':
            fn['taken'].add(val)
            stats['addr'] += 1
        elif op == 'PUSH_VAR':
            stats['read'] += 1
            if aux & VOL:
                stats['read_vol'] += 1
            fn['reads'][val] = fn['reads'].get(val, 0) + 1
            fn['order'].append(('r', val))
        elif op == 'STORE':
            stats['write'] += 1
            fn['writes'][val] = fn['writes'].get(val, 0) + 1
            fn['order'].append(('w', val))
    if fn:
        _finish(fn, stats)
    return stats


def _finish(fn, stats):
    offs = set(fn['reads']) | set(fn['writes'])
    stats['slots'] += len(offs)
    for o in offs:
        if o in fn['taken'] or o in fn['params']:
            continue
        stats['promo_slots'] += 1
        stats['read_promo'] += fn['reads'].get(o, 0)
        stats['write_promo'] += fn['writes'].get(o, 0)
    last = {}
    for kind, o in fn['order']:
        if o in fn['taken'] or o in fn['params']:
            continue
        if kind == 'w':
            if last.get(o) == 'w':
                stats['dead_store'] += 1
            last[o] = 'w'
        else:
            last[o] = 'r'


def main():
    arkcc = sys.argv[1] if len(sys.argv) > 1 else './arkcc.exe'
    flags = []
    if '--flags' in sys.argv:
        flags = sys.argv[sys.argv.index('--flags') + 1].split()
    us = units()
    total = dict(read=0, write=0, read_promo=0, write_promo=0,
                 addr=0, params=0, funcs=0, promo_slots=0, slots=0,
                 read_vol=0, dead_store=0)
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(lambda s: census_one(s, arkcc, flags), us))
    for r in rows:
        for k in total:
            total[k] += r[k]
    print('units=%d funcs=%d slots=%d promotable_slots=%d (%.1f%%)' % (
        len(us), total['funcs'], total['slots'], total['promo_slots'],
        100.0 * total['promo_slots'] / max(1, total['slots'])))
    print('reads=%d (promotable %d), writes=%d (promotable %d)' % (
        total['read'], total['read_promo'], total['write'], total['write_promo']))
    print('address_taken_ops=%d volatile_reads=%d dead_stores=%d' % (
        total['addr'], total['read_vol'], total['dead_store']))
    net = total['read_promo'] + total['write_promo'] - total['promo_slots']
    print('ceiling(reads+writes-slots)=%d' % net)
    print('ceiling gain = %d instructions' % net)


if __name__ == '__main__':
    main()
