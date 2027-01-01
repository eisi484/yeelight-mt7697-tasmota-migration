"""Run the lamp's own stock FOTA bootloader (from its flash dump) on the migration package.

    python3 emu_bootloader.py ceiling3|ceiling4 dumps/<lamp>-read1.bin

Unicorn executes the loader image from the dump (it runs from SRAM 0x20000000). Only the flash
HAL wrappers, the SHA-1 engine, a timer read, the PRIMASK helpers and printf are replaced by
Python (addresses in lamps.py). Flash writes are NOR-like (AND into the flash), so writing
without erasing is detected. Staging is done like the transition app's fota_trigger_update:
package at 0x20a000, erase 0x339000, u32 0x004D4D4D at 0x339e00.

Checks: final flash layout, jump target, a second boot that must copy nothing, power loss at
17 points before the loader segment (each followed by a fresh boot that must finish the job or
leave the lamp untouched), the new loader's boot decision and the reset stub. On success it
writes firmware/<package>.emu_passed, which install_migration.py requires.
"""
import argparse
import hashlib
import struct
import sys
from pathlib import Path

from unicorn import (UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_WRITE,
                     UC_MODE_THUMB, Uc, UcError)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_SP)

import build_migration as BM
from common import FIRMWARE
from lamps import LAMPS, TRANSITION_LAMPS, migration_name
from mmm import parse

FLASH_SIZE = 0x400000
ERASE_SIZE = {0: 0x1000, 1: 0x8000, 2: 0x10000}
L = DUMP = PKG = None                     # set from the command line


class PowerLoss(Exception):
    pass


def cstr(mu, a, n=200):
    b = bytes(mu.mem_read(a, n))
    return b[:b.index(b'\0')] if b'\0' in b else b


def fmt(mu, f, args):
    out, i, ai = '', 0, 0
    while i < len(f):
        c = f[i]
        if c != '%':
            out += c
            i += 1
            continue
        j = i + 1
        while j < len(f) and f[j] in '0123456789-.lh#':
            j += 1
        if j >= len(f):
            break
        k = f[j]
        if k == '%':
            out += '%'
        else:
            v = args[ai]
            ai += 1
            if k == 's':
                out += cstr(mu, v).decode(errors='replace')
            elif k in 'di':
                out += str(struct.unpack('<i', struct.pack('<I', v))[0])
            elif k == 'u':
                out += str(v)
            elif k in 'xX':
                out += f'{v:x}'
            elif k == 'c':
                out += chr(v & 0xff)
            else:
                out += f'<{k}:{v:#x}>'
        i = j + 1
    return out


def run_stock_loader(flash, loader_img, stop_after_ops=None, log=None):
    """Boot the stock loader once on flash (bytearray, modified in place). Returns jump target."""
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    mu.mem_map(0x10000000, FLASH_SIZE)
    mu.mem_write(0x10000000, bytes(flash))
    mu.mem_map(0x20000000, 0x50000)
    mu.mem_write(0x20000000, loader_img)
    for base, size in ((0x80000000, 0x1000000), (0x81000000, 0x1000000), (0x83000000, 0x1000000),
                       (0xe0000000, 0x100000), (0xa2000000, 0x1000)):
        mu.mem_map(base, size)
    mu.mem_write(0xa2000008, struct.pack('<I', 0x7697))
    state = {'ops': 0, 'jump': None, 'log': [] if log is None else log, 'unmapped': [],
             'erases': 0, 'writes': 0}

    def ret(uc, value=0):
        uc.reg_write(UC_ARM_REG_R0, value & 0xffffffff)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def op():
        state['ops'] += 1
        if stop_after_ops is not None and state['ops'] > stop_after_ops:
            raise PowerLoss

    def hook(uc, addr, size, _):
        r = [uc.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        if addr == L['init']:
            ret(uc)
        elif addr == L['erase']:
            n = ERASE_SIZE[r[1]]
            assert r[0] % n == 0 and r[0] + n <= FLASH_SIZE, (hex(r[0]), r[1])
            op()
            state['erases'] += 1
            if r[0] < 0x8000 and 'first_low_op' not in state:
                state['first_low_op'] = state['ops']
            flash[r[0]:r[0] + n] = b'\xff' * n
            uc.mem_write(0x10000000 + r[0], b'\xff' * n)
            ret(uc)
        elif addr == L['read']:
            assert r[0] + r[2] <= FLASH_SIZE, (hex(r[0]), hex(r[2]))
            uc.mem_write(r[1], bytes(flash[r[0]:r[0] + r[2]]))
            ret(uc)
        elif addr == L['write']:
            assert r[0] + r[2] <= FLASH_SIZE, (hex(r[0]), hex(r[2]))
            op()
            state['writes'] += 1
            data = bytes(uc.mem_read(r[1], r[2]))
            new = bytes(a & b for a, b in zip(flash[r[0]:r[0] + r[2]], data))
            if new != data:
                state['log'].append(f'!! write to non-erased flash at {r[0]:#x}+{r[2]:#x}')
            flash[r[0]:r[0] + r[2]] = new
            uc.mem_write(0x10000000 + r[0], new)
            ret(uc)
        elif addr in (L['puts'], L['printf']):
            sp = uc.reg_read(UC_ARM_REG_SP)
            args = r[1:] + list(struct.unpack('<8I', bytes(uc.mem_read(sp, 32))))
            msg = fmt(uc, cstr(uc, r[0], 300).decode(errors='replace'), args).rstrip()
            if msg:
                state['log'].append(msg)
            ret(uc)
        elif addr == L['sha_init']:
            state.setdefault('sha', {})[r[0]] = hashlib.sha1()
            ret(uc)
        elif addr == L['sha_append']:
            state['sha'][r[0]].update(bytes(uc.mem_read(r[1], r[2])) if r[2] else b'')
            ret(uc)
        elif addr == L['sha_end']:
            uc.mem_write(r[1], state['sha'].pop(r[0]).digest())
            ret(uc)
        elif addr == L['gpt_count']:
            state['tick'] = state.get('tick', 0) + 1000
            ret(uc, state['tick'])
        elif addr in (L['irq_save'], L['irq_restore']):
            ret(uc, 0)
        elif addr == L['jump']:
            state['jump'] = r[2]
            uc.emu_stop()

    for a in (L['init'], L['erase'], L['read'], L['write'], L['puts'], L['printf'], L['jump'],
              L['irq_save'], L['irq_restore'], L['gpt_count'], L['sha_init'], L['sha_append'], L['sha_end']):
        mu.hook_add(UC_HOOK_CODE, hook, begin=a, end=a)

    def unmapped(uc, access, addr, size, value, _):
        state['unmapped'].append((access, hex(addr)))
        return False

    mu.hook_add(UC_HOOK_MEM_UNMAPPED, unmapped)

    sp = L['sp']                               # stack of main() at the entry point
    mu.reg_write(UC_ARM_REG_SP, sp)
    if 'r4' in L:
        mu.reg_write(UC_ARM_REG_R4, L['r4'])
    try:
        mu.emu_start(L['start'] | 1, 0, count=400_000_000)
    except PowerLoss:
        return 'power-loss', state
    except UcError as e:
        raise RuntimeError(f'emulation error {e} at {mu.reg_read(UC_ARM_REG_PC):#x}, '
                           f'unmapped {state["unmapped"][-3:]}, log {state["log"][-5:]}')
    return state['jump'], state


def stage(flash, pkg):
    """What transition1's app does after a successful download: package at 0x20a000, then trigger at 0x339e00."""
    for a in range(0x20a000, (0x20a000 + len(pkg) + 0xfff) & ~0xfff, 0x1000):
        flash[a:a + 0x1000] = b'\xff' * 0x1000
    flash[0x20a000:0x20a000 + len(pkg)] = pkg
    flash[0x339000:0x33a000] = b'\xff' * 0x1000
    flash[0x339e00:0x339e04] = struct.pack('<I', 0x004D4D4D)


ok = True


def check(name, cond, detail=''):
    global ok
    ok &= bool(cond)
    print(('PASS ' if cond else 'FAIL ') + name + (f'  [{detail}]' if detail and not cond else ''))


def expected_regions():
    from mmm import parse
    segs, _ = parse(PKG.read_bytes())
    return [(s.flash, s.raw) for s in segs]


def layout_ok(flash, segs):
    return all(bytes(flash[a:a + len(raw)]) == raw for a, raw in segs)


def main():
    dump = DUMP.read_bytes()
    pkg = PKG.read_bytes()
    loader_img = dump[:L['length']]
    segs = expected_regions()

    # 1. normal run
    flash = bytearray(dump)
    stage(flash, pkg)
    before = bytes(flash)
    log = []
    target, st = run_stock_loader(flash, loader_img, log=log)
    print('--- stock bootloader log (first run)')
    for line in log:
        print('   ', line)
    check('loader jumps to 0x10071001 (reset stub)', target == 0x10071001, hex(target or 0))
    check('all 4 segments at their target addresses', layout_ok(flash, segs))
    check('no write to non-erased flash', not any(l.startswith('!!') for l in log))
    total_ops = st['ops']
    changed = [a for a in range(0, FLASH_SIZE, 0x1000) if flash[a:a + 0x1000] != before[a:a + 0x1000]]
    allowed = set()
    for a, raw in segs:
        allowed.update(range(a, (a + len(raw) + 0xfff) & ~0xfff, 0x1000))
    allowed.add(0x339000)
    check('only target sectors and the 0x339000 flag block changed',
          set(changed) <= allowed, [hex(a) for a in sorted(set(changed) - allowed)][:8])
    check('0x339000 starts with TMD\\0 after copy', flash[0x339000:0x339004] == b'TMD\x00',
          flash[0x339000:0x339004].hex())
    check('0x3ef000.. tag then 0xFF up to 4 MiB', flash[0x3ef020:FLASH_SIZE] == b'\xff' * (FLASH_SIZE - 0x3ef020))
    check('Tasmota fingerprint: loader sha1', hashlib.sha1(flash[:27232]).hexdigest() == BM.LOADER_SHA1)
    check('Tasmota fingerprint: radio sha1', hashlib.sha1(flash[0x10000:0x10000 + 297882]).hexdigest() == BM.RADIO_SHA1)
    app = parse(pkg)[0][0].raw[0x8000:]
    check('Tasmota app at 0x79000', flash[0x79000:0x79000 + len(app)] == app)
    final = bytes(flash)

    # second boot with old loader
    flash2 = bytearray(final)
    log2 = []
    target2, st2 = run_stock_loader(flash2, loader_img, log=log2)
    check('trigger consumed: a second stock boot copies nothing',
          st2['ops'] == 0 and flash2 == flash and target2 == 0x10071001, log2[-3:])

    # 2. power loss before the loader segment: next boot (old loader) must finish the job
    seg3_ops = st['first_low_op']
    points = sorted({1, 2, 3, 5, 10, 50, 100, 200, 300, 400, 500, 600,
                     seg3_ops // 4, seg3_ops // 2, (3 * seg3_ops) // 4, seg3_ops - 2, seg3_ops - 1})
    points = [p for p in points if 0 < p < seg3_ops]
    bad, done, skipped = [], [], []
    for k in points:
        f = bytearray(before)
        r, _ = run_stock_loader(f, loader_img, stop_after_ops=k)
        assert r == 'power-loss'
        assert f[:0x8000] == before[:0x8000], k
        t, _ = run_stock_loader(f, loader_img)
        if t == 0x10071001 and layout_ok(f, segs):
            done.append(k)
        elif t == 0x10071001 and all(f[a:a + 0x1000] == before[a:a + 0x1000]
                                     for a in range(0, FLASH_SIZE, 0x1000) if a != 0x339000):
            skipped.append(k)
        else:
            bad.append(k)
    check(f'power loss at {len(points)} points before the loader segment: next boot completes '
          f'({len(done)}) or leaves the lamp untouched on transition1 ({len(skipped)}: ops {skipped})',
          not bad, bad)
    print(f'     flash operations in total: {total_ops} (erases={st["erases"]}, writes={st["writes"]}); '
          f'loader segment starts at op {seg3_ops}; '
          f'unprotected window = last {total_ops - seg3_ops + 1} operations (0x0..0x8000)')
    return final


# ---- new (official) loader and reset stub -------------------------------------------------
NEW_LOADER = BM.LOADER
N_INIT, N_ERASE, N_READ, N_WRITE = 0x200007e0, 0x200007ec, 0x200007f6, 0x20000804
N_START, N_JUMP, N_FOTA_COPY = 0x20000cb2, 0x20000d14, 0x20001750


def run_new_loader(flash):
    """Boot decision of the official loader."""
    img = NEW_LOADER.read_bytes()
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    mu.mem_map(0x10000000, FLASH_SIZE)
    mu.mem_write(0x10000000, bytes(flash))
    mu.mem_map(0x20000000, 0x50000)
    mu.mem_write(0x20000000, img)
    for base, size in ((0x80000000, 0x1000000), (0x81000000, 0x1000000), (0x83000000, 0x1000000),
                       (0xe0000000, 0x100000), (0xa2000000, 0x1000)):
        mu.mem_map(base, size)
    res = {'reads': []}

    def ret(uc, value=0):
        uc.reg_write(UC_ARM_REG_R0, value)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def hook(uc, addr, size, _):
        r = [uc.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)]
        if addr == N_INIT:
            ret(uc)
        elif addr == N_READ:
            res['reads'].append((r[0], r[2]))
            uc.mem_write(r[1], bytes(flash[r[0]:r[0] + r[2]]))
            ret(uc)
        elif addr in (N_ERASE, N_WRITE):
            res['flash_op'] = hex(r[0])
            uc.emu_stop()
        elif addr == N_FOTA_COPY:
            res['fota_copy'] = True
            uc.emu_stop()
        elif addr == N_JUMP:
            res['jump'] = uc.reg_read(UC_ARM_REG_R2)
            uc.emu_stop()

    for a in (N_INIT, N_READ, N_ERASE, N_WRITE, N_FOTA_COPY, N_JUMP):
        mu.hook_add(UC_HOOK_CODE, hook, begin=a, end=a)
    mu.reg_write(UC_ARM_REG_SP, 0x20008e48 - 8)
    mu.emu_start(N_START | 1, 0, count=50_000_000)
    return res


def run_stub(flash, rst_status):
    """Execute the reset stub; return the MMIO writes it makes (delay loop skipped)."""
    syms = {'delay': 0x10071090, 'spin': 0x1007108e}
    assert BM.STUB.read_bytes() == bytes(flash[0x71000:0x71000 + len(BM.STUB.read_bytes())])
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    mu.mem_map(0x10000000, FLASH_SIZE)
    mu.mem_write(0x10000000, bytes(flash))
    mu.mem_map(0x20000000, 0x50000)
    for base, size in ((0x81000000, 0x1000000), (0x83000000, 0x1000000), (0xe0000000, 0x100000)):
        mu.mem_map(base, size)
    mu.mem_write(0x830081c0, struct.pack('<I', rst_status))
    mu.mem_write(0x83080030, struct.pack('<I', 0x0000ff0e))
    writes = []
    mu.hook_add(UC_HOOK_MEM_WRITE, lambda uc, acc, a, sz, v, _: writes.append((a, v)),
                begin=0x80000000, end=0xffffffff)

    def hook(uc, addr, size, _):
        if addr == syms['delay']:
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        else:
            uc.emu_stop()

    mu.hook_add(UC_HOOK_CODE, hook, begin=syms['delay'], end=syms['delay'])
    mu.hook_add(UC_HOOK_CODE, hook, begin=syms['spin'], end=syms['spin'])
    mu.reg_write(UC_ARM_REG_SP, 0x20040000)
    mu.emu_start(0x10071001, 0, count=10_000)
    return [(hex(a), hex(v)) for a, v in writes]


def tests_after(final):
    r = run_new_loader(final)
    check('new loader: no FOTA on the migrated flash, jumps to Tasmota 0x10079001',
          r.get('jump') == 0x10079001 and 'fota_copy' not in r and 'flash_op' not in r, r)
    check('new loader reads its trigger at 0x3efe00 (final block of 0x266000..0x3f0000)',
          any(a == 0x3efe00 for a, _ in r['reads']), [(hex(a), n) for a, n in r['reads']])
    probe = bytearray(final)
    probe[0x3efe00:0x3efe04] = struct.pack('<I', 0x004D4D4D)
    r2 = run_new_loader(probe)
    check('control: an MMM trigger at 0x3efe00 would make it start an update', r2.get('fota_copy'), r2)
    zeros = bytearray(final)
    zeros[0x3e0000:FLASH_SIZE] = bytes(FLASH_SIZE - 0x3e0000)
    r3 = run_new_loader(zeros)
    check('even with 0x00 there (dump state) it would not start an update', r3.get('jump') == 0x10079001, r3)

    w = run_stub(final, 0)
    pmu = [('0xe000e180', '0x400'), ('0x8300b090', None), ('0x8300b060', None), ('0xe000ed0c', '0x5fa0004')]

    def has_seq(ws, seq):
        i = 0
        for a, v in ws:
            if i < len(seq) and a == seq[i][0] and (seq[i][1] is None or v == seq[i][1]):
                i += 1
        return i == len(seq)

    check('reset stub (0x830081c0 bit 9 clear): PMU reset like stock 0x10072041, then AIRCR', has_seq(w, pmu), w)
    w = run_stub(final, 1 << 9)
    wdt = [('0x83080030', hex(0x2200 | 0x0000)), ('0x8300917c', '0x10000'), ('0x83080044', '0x1209')] + pmu
    check('reset stub (bit 9 set): WDT reset mode + software reset 0x1209, then PMU fallback',
          has_seq(w, wdt), w)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('lamp', choices=TRANSITION_LAMPS)
    ap.add_argument('dump', help='4 MiB flash dump of this lamp (dump_flash.py)')
    a = ap.parse_args()
    L = LAMPS[a.lamp]['loader']
    DUMP = Path(a.dump)
    for sha, variant in LAMPS[a.lamp].get('loader_variants', {}).items():
        if hashlib.sha1(DUMP.read_bytes()[:variant['length']]).hexdigest() == sha:
            L = variant
            print(f'bootloader variant {sha[:12]}')
    PKG = FIRMWARE / migration_name(a.lamp)
    final = main()
    tests_after(final)
    print('ALL PASS' if ok else 'SOME FAILED')
    if ok:   # install_migration.py refuses packages without this proof
        stamp = PKG.with_name(PKG.name + '.emu_passed')
        stamp.write_text(f'{hashlib.sha256(PKG.read_bytes()).hexdigest()}  {PKG.name}\n')
    sys.exit(0 if ok else 1)
