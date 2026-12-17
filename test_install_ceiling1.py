"""Run stock 0193's own OTA code (Unicorn) on the packages of install_ceiling1.py.

Executed for real: arch_ota_select_flash (size check), app_fw_close (CRC32 check) and the trigger
write. Replaced: the four flash HAL calls, logging and the state callbacks. The resulting flash
is compared with what emu_flash_chips.py assumes after the download.
Not covered: cloud, HTTP download, Wi-Fi, the bootloader. Needs the stock OTA and the migration
package in firmware/, both made by the steps in the README.
"""
import struct
import tempfile
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_SP)

import install_ceiling1 as I
from common import FIRMWARE
from lamps import LAMPS, expected_info, stock_name
from mmm import parse

APP = 0x10071000
SELECT, CLOSE = 0x100a39b8, 0x100ae2fc
INIT, ERASE, READ, WRITE = 0x100732b4, 0x100732c0, 0x100732ca, 0x100732d8
PRINT, COLOR, COLOR_END, RANDOM = 0x10110cdc, 0x100a2db8, 0x100a2e40, 0x1010ffc0
DOWNLOADED, INSTALLED, FAILED = 0x10101398, 0x101013b2, 0x101013d4
CONTEXT, STOP = 0x20020000, 0x30000000


class Stock:
    def __init__(self, package, signed=False):
        self.events, self.flash = [], bytearray(b'\0' * 0x400000)
        app = parse((FIRMWARE / stock_name('ceiling1')).read_bytes())[0][0].raw
        self.flash[0x71000:0x71000 + len(app)] = app
        self.flash[0x20a000:0x20a000 + len(package)] = package
        self.length = len(package)
        self.mu = mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.mem_map(0x10000000, 0x400000)
        mu.mem_write(0x10000000, bytes(self.flash))
        mu.mem_map(0x20000000, 0x40000)
        mu.mem_map(STOP, 0x1000)
        for address in (INIT, ERASE, READ, WRITE, PRINT, COLOR, COLOR_END, RANDOM,
                        DOWNLOADED, INSTALLED, FAILED):
            mu.hook_add(UC_HOOK_CODE, self.hal, begin=address, end=address)

    def hal(self, mu, address, _size, _user):
        a, b, c = (mu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if address == ERASE:
            assert b == 0 and a % 0x1000 == 0
            self.flash[a:a + 0x1000] = b'\xff' * 0x1000
            self.events.append(('erase', a))
        elif address == READ:
            mu.mem_write(b, bytes(self.flash[a:a + c]))
        elif address == WRITE:
            self.flash[a:a + c] = mu.mem_read(b, c)
            self.events.append(('write', a, c))
        elif address in (INSTALLED, FAILED):
            self.events.append('installed' if address == INSTALLED else 'failed')
        mu.reg_write(UC_ARM_REG_R0, 0)
        mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

    def call(self, function, r0, r1):
        mu = self.mu
        mu.reg_write(UC_ARM_REG_SP, 0x2003f000)
        mu.reg_write(UC_ARM_REG_LR, STOP | 1)
        mu.reg_write(UC_ARM_REG_R0, r0)
        mu.reg_write(UC_ARM_REG_R1, r1)
        mu.emu_start(function | 1, STOP, count=400_000_000)
        assert mu.reg_read(UC_ARM_REG_PC) == STOP
        return struct.unpack('<i', struct.pack('<I', mu.reg_read(UC_ARM_REG_R0)))[0]

    def install(self):
        selected = self.call(SELECT, CONTEXT + 4, self.length)
        self.mu.mem_write(CONTEXT + 0x3c, struct.pack('<I', self.length))
        return selected, self.call(CLOSE, CONTEXT + 0x100, CONTEXT)


class StockCode(unittest.TestCase):
    def accept(self, kind):
        _, data = I.load_image(kind)
        lamp = Stock(data)
        before = bytes(lamp.flash)
        self.assertEqual(lamp.install(), (0, 0))
        self.assertEqual(lamp.events,
                         [('erase', 0x339000), ('write', 0x339e00, 4), 'installed'])
        self.assertEqual(lamp.flash[0x339e00:0x339e04], struct.pack('<I', 0x004d4d4d))
        self.assertEqual(lamp.flash[:0x339000], before[:0x339000])
        self.assertEqual(lamp.flash[0x33a000:], before[0x33a000:])

    def test_stock_package_is_accepted(self):
        self.accept('stock')

    def test_migration_package_is_accepted(self):
        self.accept('tasmota')

    def test_damaged_package_is_never_triggered(self):
        data = I.load_image('tasmota')[1]
        for position in (0, 200, len(data) // 2, len(data) - 5, len(data) - 1):
            bad = bytearray(data)
            bad[position] ^= 1
            lamp = Stock(bytes(bad))
            selected, closed = lamp.install()
            self.assertEqual(selected, 0)
            self.assertNotEqual(closed, 0, position)
            self.assertEqual(lamp.events, [], position)

    def test_size_limits(self):
        lamp = Stock(b'')
        for size, good in ((0x27ff, False), (0x2800, True), (0x130000, True), (0x130001, False)):
            self.assertEqual(lamp.call(SELECT, CONTEXT + 4, size) == 0, good, hex(size))


class Installer(unittest.TestCase):
    def test_request_never_asks_for_signature_or_local_tricks(self):
        params = I.ota_request('http://192.0.2.1/x.bin', '0' * 32)['params']
        self.assertEqual(set(params), {'mode', 'install', 'app_url', 'file_md5', 'proc'})

    def test_only_the_analysed_firmware_is_accepted(self):
        good = expected_info('ceiling1')
        I.check_lamp(dict(good))
        for key in good:
            with self.assertRaises(SystemExit):
                I.check_lamp({**good, key: 'other'})

    def test_package_without_proof_is_refused(self):
        source = I.load_image('tasmota')[0]
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / source.name
            copy.write_bytes(source.read_bytes())
            with self.assertRaises(SystemExit):
                I.load_image('tasmota', Path(folder))

    def test_package_holds_the_ylxd01yl_build(self):
        segments = parse(I.load_image('tasmota')[1])[0]
        from build_migration import load_tasmota
        self.assertEqual(segments[0].raw[0x8000:], load_tasmota(LAMPS['ceiling1']['tasmota_lamp']))


if __name__ == '__main__':
    unittest.main()
