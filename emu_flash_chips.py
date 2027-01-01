"""Run MediaTek FOTA bootloaders, with their own flash drivers, on the Ceiling 1 migration package.

    python3 emu_flash_chips.py [firmware/<package>.bin] [--cuts N] [--dump <Ceiling 4 dump>]

There is no flash dump of a Ceiling 1 on this route, so this does not run the loader of your lamp.
It checks that the package does not depend on one loader build or flash chip. emu_bootloader.py
replaces the flash HAL; here the SPI controller and the chip are modelled instead, so chip
detection, the quad-enable setup and every erase and program command are the loader's own code.
Only SHA-1, printf and the timer are replaced.

Loaders: LinkIt SDK (2016/10/31) and the new loader itself (2017/06/26), both with the lamp's
partition table in RAM. --dump adds the stock loader of a Ceiling 4 (2018/08/08) from your own dump.
Checks: all segments in place, the loader's jump, and that the new loader then starts Tasmota.
--cuts N: also cut the power at N points of every copy, boot again and check the result.
On success it writes firmware/<package>.emu_passed, which install_ceiling1.py requires.
"""
import argparse
import hashlib
import struct
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from unicorn import (UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS,
                     UC_MODE_THUMB, Uc)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_SP)

from build_migration import LOADER, RADIO
from common import FIRMWARE
from emu_bootloader import stage
from lamps import migration_name
from mmm import parse

SFC, TIMER = 0x83070000, 0x83050034
SRAM, XIP = 0x20000000, 0x10000000

# start = flash_switch_mode(2) in main(); table = partition table (app, then staging at +16)
LOADERS = {
    '2016': {'path': RADIO.parent / 'mt7697_bootloader.bin',
             'start': 0x2000109c, 'sp': 0x20009fb0, 'jump': 0x20001104, 'print': (0x20001388, 0x200013ae),
             'sha': (0x200008b0, 0x200008cc, 0x20000938), 'read': 0x20000816, 'table': 0x200069d8},
    '2017': {'path': LOADER,
             'start': 0x20000cac, 'sp': 0x20008e40, 'jump': 0x20000d14, 'print': (0x20000d78, 0x20000d7a),
             'sha': (0x200008ac, 0x200008c8, 0x20000934), 'read': 0x200007f6, 'table': 0x20006994},
    '2018': {'length': 0x6ea0, 'sha1': 'c076c6256d0424976f1ed3ad9398a1391d063326',
             'start': 0x20001122, 'sp': 0x2000a204, 'jump': 0x2000122c, 'print': (0x200012ba, 0x200012bc),
             'sha': (0x20000e18, 0x20000e34, 0x20000ea0), 'read': 0x20000cca},
}
# 4 MiB chips: JEDEC ID, location of the quad-enable bit
CHIPS = {'GD25Q32C': ('c84016', 'sr2-31h'), 'W25Q32JV': ('ef4016', 'sr2'), 'MX25L3233F': ('c22016', 'sr1')}


STUB, TASMOTA = 0x10071001, 0x10079001     # the SDK loaders have their own jump address built in


class PowerCut(Exception):
    pass


class Nor:
    """SPI NOR flash: status registers, write enable, block protection, AND-programming."""

    def __init__(self, chip, data):
        jedec, self.kind = CHIPS[chip]
        self.id, self.data = bytes.fromhex(jedec), data
        self.sr1, self.sr2 = (0x40, 0) if self.kind == 'sr1' else (0, 2)
        self.wel, self.ops, self.limit, self.errors, self.first_low = False, 0, None, [], None
        self.changed = lambda address, length: None

    def quad_enabled(self):
        return bool(self.sr1 & 0x40 if self.kind == 'sr1' else self.sr2 & 2)

    def _modify(self, address):
        if not self.wel or self.sr1 & 0x1c:
            self.errors.append(f'write refused at {address:#x}')
            return False
        self.ops += 1
        if address < 0x8000 and self.first_low is None:
            self.first_low = self.ops
        if self.limit is not None and self.ops > self.limit:
            raise PowerCut
        return True

    def transfer(self, out, count):
        command, reply = out[0], b''
        address = int.from_bytes(out[1:4], 'big')
        if command == 0x06:
            self.wel = True
            return bytes(count)
        if command == 0x9f:
            reply = self.id
        elif command == 0x05:
            reply = bytes([self.sr1 | self.wel << 1])
        elif command == 0x35:
            reply = bytes([self.sr2 if self.kind != 'sr1' else 0])
        elif command == 0x01 and self.wel and not (self.kind == 'sr2-31h' and len(out) > 2):
            self.sr1 = out[1] & 0xfc
            if len(out) > 2 and self.kind == 'sr2':
                self.sr2 = out[2]
        elif command == 0x31 and self.wel:
            self.sr2 = out[1]
        elif command == 0x02 and self._modify(address):
            page = address & ~0xff
            for i, value in enumerate(out[4:]):
                at = page | (address + i) & 0xff
                if self.data[at] & value != value:
                    self.errors.append(f'program without erase at {at:#x}')
                self.data[at] &= value
            self.changed(page, 0x100)
        elif command in (0x20, 0x52, 0xd8) and self._modify(address):
            size = {0x20: 0x1000, 0x52: 0x8000, 0xd8: 0x10000}[command]
            address &= ~(size - 1)
            self.data[address:address + size] = b'\xff' * size
            self.changed(address, size)
        if command in (0x01, 0x02, 0x04, 0x20, 0x31, 0x52, 0xd8):
            self.wel = False
        return (reply + bytes(count))[:count]


def boot(loader, chip, limit=None, image=None, table=True):
    """Boot once from chip. Returns the jump address, or None after a simulated power cut."""
    spec = LOADERS[loader]
    image = bytearray(image or spec['path'].read_bytes())
    if table and 'table' in spec:
        at = spec['table'] - SRAM
        assert struct.unpack_from('<2I8x2I', image, at) == (0x79000, 0x1ed000, 0x266000, 0x18a000)
        struct.pack_into('<2I', image, at, 0x71000, 0x130000)
        struct.pack_into('<2I', image, at + 16, 0x20a000, 0x130000)
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    # 0x0 and 0xfffff000: the driver reads the byte before the written address without base address
    for base, size in ((0, 0x400000), (0x1500000, 0x100000), (XIP, 0x400000), (SRAM, 0x50000),
                       (0x80000000, 0x2000000), (0x83000000, 0x1000000), (0xa2000000, 0x1000),
                       (0xe0000000, 0x100000), (0xfffff000, 0x1000)):
        mu.mem_map(base, size)
    mu.mem_write(XIP, bytes(chip.data))
    mu.mem_write(SRAM, bytes(image))
    mu.mem_write(0xa2000008, struct.pack('<I', 0x7697))
    chip.limit = limit
    chip.changed = lambda a, n: mu.mem_write(XIP + a, bytes(chip.data[a:a + n]))
    state = {'tick': 0, 'control': 0, 'done': 0, 'jump': None, 'sha': {}}

    def word(address):
        return struct.unpack('<I', mu.mem_read(address, 4))[0]

    def timer(uc, _type, address, _size, _value, _user):
        state['tick'] += 64
        uc.mem_write(TIMER, struct.pack('<I', state['tick']))

    def control_write(uc, _type, _address, _size, value, _user):
        if value & 0xc == 0xc:
            out, count = word(SFC + 0x10), word(SFC + 0x14)
            reply = chip.transfer(bytes(uc.mem_read(SFC + 0x800, out)), count)
            if count:
                uc.mem_write(SFC + 0x800 + out, reply)
            state['done'] = 2
        state['control'] = value

    def control_read(uc, _type, _address, _size, _value, _user):
        uc.mem_write(SFC, struct.pack('<I', state['control'] & ~3 | state['done']))

    def check_read_mode():
        if word(SFC + 4) >> 24 in (0x6b, 0xeb) and not chip.quad_enabled():
            chip.errors.append('quad read without quad enable')

    def code(uc, address, _size, _user):
        a, b, c = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if address == spec['jump']:
            check_read_mode()
            state['jump'] = c
            uc.emu_stop()
            return
        if address == spec['read']:
            check_read_mode()
            return
        if address == spec['sha'][0]:
            state['sha'][a] = hashlib.sha1()
        elif address == spec['sha'][1]:
            state['sha'][a].update(bytes(uc.mem_read(b, c)) if c else b'')
        elif address == spec['sha'][2]:
            uc.mem_write(b, state['sha'].pop(a).digest())
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    mu.hook_add(UC_HOOK_MEM_READ, timer, begin=TIMER, end=TIMER + 3)
    mu.hook_add(UC_HOOK_MEM_WRITE, control_write, begin=SFC, end=SFC + 3)
    mu.hook_add(UC_HOOK_MEM_READ, control_read, begin=SFC, end=SFC + 3)
    for address in (*spec['print'], *spec['sha'], spec['read'], spec['jump']):
        mu.hook_add(UC_HOOK_CODE, code, begin=address, end=address)
    mu.reg_write(UC_ARM_REG_SP, spec['sp'])
    try:
        mu.emu_start(spec['start'] | 1, 0, count=3_000_000_000)
    except PowerCut:
        return None
    assert state['jump'], f'loader stopped at {mu.reg_read(UC_ARM_REG_PC):#x}'
    return state['jump']


def installed(data, segments):
    return all(data[s.flash:s.flash + len(s.raw)] == s.raw for s in segments)


def job(args):
    loader, chip, package, cut, dump = args
    segments = parse(package)[0]
    # without a dump every byte starts programmed, so a missing erase shows up
    flash = bytearray(dump or bytes(0x400000))
    image = dump[:LOADERS[loader]['length']] if loader == '2018' else None
    stage(flash, package)
    before = bytes(flash)
    nor = Nor(chip, flash)
    target = boot(loader, nor, cut, image)
    if cut is None:
        good = installed(nor.data, segments) and target | 1 == (STUB if loader == '2018' else TASMOTA)
        if good:                               # second boot, now with the new loader from the package
            good = boot('2017', nor, image=nor.data[:0x8000], table=False) | 1 == TASMOTA
        return good and not nor.errors, nor.ops, nor.first_low, nor.errors[:3]
    if nor.data[:0x8000] != before[:0x8000]:
        return False, cut, None, ['old loader already touched']
    again = Nor(chip, nor.data)
    boot(loader, again, image=image)
    untouched = nor.data[:0x339000] == before[:0x339000]
    return (installed(again.data, segments) or untouched) and not again.errors, cut, None, again.errors[:3]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('package', nargs='?', type=Path,
                    default=FIRMWARE / migration_name('ceiling1'))
    ap.add_argument('--cuts', type=int, default=0)
    ap.add_argument('--dump', type=Path, help='flash dump of a Ceiling 4 with the 2018/08/08 loader')
    a = ap.parse_args()
    package = a.package.read_bytes()
    digest = hashlib.sha256(package).hexdigest()
    print(a.package.name, digest)
    dump, loaders = None, ['2016', '2017']
    if a.dump:
        dump, spec = a.dump.read_bytes(), LOADERS['2018']
        if len(dump) != 0x400000 or hashlib.sha1(dump[:spec['length']]).hexdigest() != spec['sha1']:
            raise SystemExit(f'{a.dump}: not a 4 MiB dump with the 2018/08/08 loader')
        loaders.append('2018')
    good = True
    with ProcessPoolExecutor() as pool:
        # the 2016 loader knows only one 4 MiB chip and refuses to start the copy on others
        runs = [(loader, chip, package, None, dump) for loader in loaders for chip in CHIPS
                if loader != '2016' or chip == 'MX25L3233F']
        first_low = {}
        for (loader, chip, *_), (ok, ops, low, errors) in zip(runs, pool.map(job, runs)):
            good &= ok
            first_low[loader, chip] = low
            print('PASS' if ok else 'FAIL', f'loader {loader}, {chip}: all segments in place,',
                  f'{ops} flash operations, old loader replaced from {low}', *errors)
        cuts = [(loader, chip, package, 1 + i * (low - 2) // max(1, a.cuts - 1), dump)
                for (loader, chip), low in first_low.items() for i in range(a.cuts)]
        failed = [(args[0], args[1], args[3], r[3]) for args, r in zip(cuts, pool.map(job, cuts)) if not r[0]]
        if cuts:
            good &= not failed
            print('FAIL' if failed else 'PASS', f'{len(cuts)} power cuts before the loader is replaced:',
                  'the next boot completes the copy or the lamp is untouched', failed[:5])
    print('ALL PASS' if good else 'FAILED')
    if good:
        a.package.with_name(a.package.name + '.emu_passed').write_text(f'{digest}  {a.package.name}\n')
    raise SystemExit(not good)


if __name__ == '__main__':
    main()
