"""Stage 2: build the Tasmota migration package for the stock FOTA bootloader.

    python3 build_migration.py ceiling1|ceiling3|ceiling4 [--tasmota DIR]

The app in the lamp (the transition image; on the Ceiling 1 the stock firmware) stages an MMM
package at 0x20a000 and sets the trigger; the stock bootloader then copies the segments in order
and jumps to 0x10071001.

Segments, in write order (the loader at 0x0 comes last, so an interruption before it is
resumed by the stock loader on the next boot):
  0  0x071000  reset stub (0x8000, migrate/reset_stub.S) + Tasmota app at 0x079000
  1  0x010000  SDK radio WIFI_RAM_CODE_MT76X7_in_flash.bin (fingerprint Tasmota requires)
  2  0x3ef000  0x11000 bytes 0xFF (32-byte ASCII tag first): final block of the new staging
               area + NVDM 0x3f0000..0x400000
  3  0x000000  official GD25Q32-capable LinkIt loader, padded to 0x8000

Tasmota comes from a Tasmota-MediaTek build made with --lamp <lamp> (its result.json is
checked). Loader and radio come from the LinkIt files that build uses and are checked against
the hashes Tasmota itself verifies at boot. The package embeds the Tasmota build: if that was
built with --config-override, it contains your Wi-Fi password. Keep it private.
"""
import argparse
import ctypes
import hashlib
import json
import os
import struct
from pathlib import Path

from common import FIRMWARE, HERE, klarnet
from lamps import LAMPS, migration_name
from mmm import fw_crc, parse

P = klarnet()
TASMOTA_REPO = Path(os.environ.get('TASMOTA_MEDIATEK') or HERE.parent / 'Tasmota-MediaTek')
VENDOR = TASMOTA_REPO.parent / 'vendor'           # where Tasmota-MediaTek keeps the LinkIt files
TASMOTA = TASMOTA_REPO / 'ports/mt7697n/build/tasmota-gcc13-sdk-runtime'
LOADER = VENDOR / 'linkit-bootloader/mt7697_bootloader.bin'
RADIO = VENDOR / 'linkit/mt7697/system/linkit_7697/firmwares/WIFI_RAM_CODE_MT76X7_in_flash.bin'
STUB = HERE / 'migrate/reset_stub.bin'

LOADER_SHA1 = '9ac1b665150ba58de346bbfd8c9eb7444526177f'   # Tasmota-MediaTek platform/sdk_layout.h
RADIO_SHA1 = 'c3f8949fb68f4464dfdbe7ab199577a2800706a7'    # Tasmota-MediaTek platform/sdk_ota.cpp
PROPS, DICT = 93, 0x4000                                      # as every stock segment
STAGING, STAGING_LIMIT = 0x20a000, 0x339000                  # stock part[3], trigger block


def load_tasmota(lamp):
    elf = (TASMOTA / 'tasmota.elf').read_bytes()
    app = (TASMOTA / 'tasmota.bin').read_bytes()
    meta = json.loads((TASMOTA / 'result.json').read_text())
    built_for = meta.get('lamp_calibration', 'ylxd01yl')       # builds without --lamp are for the YLXD01YL
    if built_for != lamp:
        raise SystemExit(f"Tasmota build is for {built_for!r}, not {lamp!r}: build it with --lamp {lamp}")
    assert meta['sha256'] == hashlib.sha256(app).hexdigest()
    phoff, = struct.unpack_from('<I', elf, 0x1c)
    n, = struct.unpack_from('<H', elf, 0x2c)
    loads = [struct.unpack_from('<8I', elf, phoff + 32 * i) for i in range(n)]
    flash = [(pa, fs) for t, _o, _va, pa, fs, *_ in loads if t == 1 and fs and pa >= 0x10000000]
    lo = min(pa for pa, _ in flash)
    hi = max(pa + fs for pa, fs in flash)
    assert lo == 0x10079000, hex(lo)
    assert hi - lo == len(app), (hex(hi - lo), len(app))
    assert 0x79000 + len(app) <= 0x266000
    return app


def segment(flash, raw, part_len):
    assert flash % 0x1000 == 0 and len(raw) <= part_len
    packed = P.lzma_alone_no_eos(raw, PROPS, DICT)
    return flash, part_len, raw, packed


def padded_segment(flash, core, length):
    # core + 0xFF padding up to length; if no nice_len packs to a multiple of 8, pad a little
    # less (the loader erases whole 4-KiB sectors, the rest of the last one stays 0xFF).
    for n in range(length, len(core) - 1, -1):
        try:
            return segment(flash, core + b'\xff' * (n - len(core)), length)
        except SystemExit:
            continue
    raise SystemExit('no aligned padding')


def encode_fixed(raw, nice_len):
    """Like P.lzma_alone_no_eos (fast/HC4, no end marker) for one nice_len, any packed size."""
    lib = ctypes.CDLL(P.LIBLZMA)
    opt = P.LzmaOptions()
    assert not lib.lzma_lzma_preset(ctypes.byref(opt), ctypes.c_uint32(0))
    opt.dict_size = DICT
    opt.lc, opt.lp, opt.pb = PROPS % 9, (PROPS // 9) % 5, PROPS // 45
    opt.mode, opt.mf, opt.depth, opt.nice_len = 1, 0x04, 0, nice_len
    opt.ext_flags = 0
    opt.ext_size_low, opt.ext_size_high = len(raw) & 0xffffffff, len(raw) >> 32
    filters = (P.LzmaFilter * 2)(P.LzmaFilter(0x4000000000000002, ctypes.cast(ctypes.byref(opt), ctypes.c_void_p)),
                                 P.LzmaFilter(0xffffffffffffffff, None))
    out = ctypes.create_string_buffer(len(raw) + 65536)
    pos = ctypes.c_size_t(0)
    assert lib.lzma_raw_buffer_encode(filters, None, raw, ctypes.c_size_t(len(raw)), out,
                                      ctypes.byref(pos), ctypes.c_size_t(len(out))) == 0
    return bytes([PROPS]) + struct.pack('<IQ', DICT, len(raw)) + out.raw[:pos.value]


def fill_segment(lamp, flash, length):
    # 0xFF fill whose packed size is 8-byte aligned like every other segment. Pure 0xFF never
    # packs to a multiple of 8, so the first bytes (0x3ef000, start of the new loader's final
    # staging block; its marker area is 0x3efe00) carry an ASCII tag; the rest is 0xFF.
    for i in range(1000):
        raw = f'{lamp}-migrate-tasmota {i:03d}'.encode().ljust(32, b'\xff') + b'\xff' * (length - 32)
        packed = encode_fixed(raw, 273)
        if len(packed) % 8 == 0:
            return flash, length, raw, packed
    raise SystemExit('no aligned fill segment')


def build(lamp):
    loader = LOADER.read_bytes()
    radio = RADIO.read_bytes()
    stub = STUB.read_bytes()
    assert hashlib.sha1(loader).hexdigest() == LOADER_SHA1
    assert hashlib.sha1(radio).hexdigest() == RADIO_SHA1
    assert len(loader) <= 0x8000 and 0x10000 + len(radio) <= 0x71000 and len(stub) <= 0x8000
    app = load_tasmota(LAMPS[lamp].get('tasmota_lamp', lamp))

    segs = [
        segment(0x071000, stub + b'\xff' * (0x8000 - len(stub)) + app,
                LAMPS[lamp].get('app_part_len', 0x266000 - 0x071000)),
        segment(0x010000, radio, 0x071000 - 0x010000),
        fill_segment(lamp, 0x3ef000, 0x11000),
        padded_segment(0x000000, loader, 0x8000),
    ]
    hdr = bytearray(136)
    struct.pack_into('<II', hdr, 0, 0x004D4D4D, len(segs))
    body = bytearray()
    off = 156
    for i, (flash, part_len, _raw, packed) in enumerate(segs):
        struct.pack_into('<8I', hdr, 8 + 32 * i, off, flash, len(packed), part_len,
                         off + len(packed), 20, 1, 0)
        body += packed + hashlib.sha1(packed).digest()
        off += len(packed) + 20
    out = bytes(hdr) + hashlib.sha1(hdr).digest() + bytes(body)
    out += struct.pack('<I', fw_crc(out))

    parsed, crc = parse(out)
    assert crc and [s.raw for s in parsed] == [s[2] for s in segs]
    assert 0x2800 <= len(out) <= STAGING_LIMIT - STAGING, len(out)
    return out, segs


def main():
    global TASMOTA
    ap = argparse.ArgumentParser()
    ap.add_argument('lamp', choices=LAMPS)
    ap.add_argument('--tasmota', help='Tasmota-MediaTek build directory (tasmota.elf, tasmota.bin, result.json)')
    a = ap.parse_args()
    if a.tasmota:
        TASMOTA = Path(a.tasmota)
    out, segs = build(a.lamp)
    FIRMWARE.mkdir(exist_ok=True)
    path = FIRMWARE / migration_name(a.lamp)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as f:
        f.write(out)
    print(f'{path.name}: {len(out)} bytes (staging room {STAGING_LIMIT - STAGING}), '
          f'sha256 {hashlib.sha256(out).hexdigest()}')
    for i, (flash, _part_len, raw, packed) in enumerate(segs):
        print(f'  seg{i}: {flash:#08x}..{flash + len(raw):#08x}  raw {len(raw):7d}  packed {len(packed):7d}')


if __name__ == '__main__':
    main()
