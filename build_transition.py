"""Stage 1: build the transition image ("transition1") from the stock OTA.

    python3 build_transition.py ceiling3|ceiling4

Changes to stock segment 0 (segments 1 and 2 are copied unchanged):
  1. xfer/xfer_<lamp>.bin (flash_read_rpc, read-only) appended after the stock application
  2. the method table entry of the debug method "miIO.iperf_client" points to it:
     params [offset, length<=512] -> result [offset, base64]
  3. do_ota: one branch (bmi -> b, klarnet2009's patch #3) so that miIO.ota is accepted over
     the LAN; the next stage can then be installed without the Xiaomi cloud
Input firmware/<model>-stock-<version>.bin (cloud_fetch.py), output firmware/<model>-transition1-<version>.bin.
"""
import hashlib
import struct
import sys

from common import FIRMWARE, HERE, klarnet
from lamps import LAMPS, OTA_PATCH_NEW, OTA_PATCH_OLD, TRANSITION_LAMPS, stock_name, transition_name
from mmm import parse

BASE = 0x10071000


def build(lamp):
    P = klarnet()
    p = LAMPS[lamp]
    template = (FIRMWARE / stock_name(lamp)).read_bytes()
    if hashlib.md5(template).hexdigest() != p['stock_md5']:
        raise SystemExit(f'{stock_name(lamp)} is not the stock OTA these addresses were taken from')
    tsegs, _ = parse(template)
    stock = tsegs[0].raw
    raw = bytearray(stock)
    assert BASE + len(raw) <= p['ext'] < BASE + len(raw) + 16, hex(BASE + len(raw))
    code = (HERE / f'xfer/xfer_{lamp}.bin').read_bytes()
    raw += bytes(p['ext'] - BASE - len(raw)) + code

    o = p['table_handler'] - BASE
    assert struct.unpack_from('<I', raw, o)[0] == p['old_handler']
    name_ptr = struct.unpack_from('<I', raw, o - 4)[0] - BASE
    assert raw[name_ptr:raw.index(b'\0', name_ptr)] == b'miIO.iperf_client'
    struct.pack_into('<I', raw, o, p['ext'] | 1)

    o = p['ota_patch'] - BASE
    assert raw[o:o + 2] == OTA_PATCH_OLD and raw[o - 2:o] == bytes.fromhex('9b07')   # lsls r3, r3, #30; bmi
    raw[o:o + 2] = OTA_PATCH_NEW

    assert len(raw) <= tsegs[0].part_len
    props, dict_size = tsegs[0].packed[0], struct.unpack_from('<I', tsegs[0].packed, 1)[0]
    out = P.build(template, P.lzma_alone_no_eos(bytes(raw), props, dict_size))
    segs, crc = parse(out)
    assert crc and segs[0].raw == bytes(raw)
    assert all(segs[i].packed == tsegs[i].packed for i in (1, 2))
    changed = sum(a != b for a, b in zip(stock, raw))
    assert changed <= 6, changed
    path = FIRMWARE / transition_name(lamp)
    path.write_bytes(out)
    print(f'{path.name}: {len(out)} bytes, sha256 {hashlib.sha256(out).hexdigest()}')
    print(f'  {len(code)} bytes appended at {p["ext"]:#x}, {changed} bytes changed in the stock part')


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in TRANSITION_LAMPS:
        raise SystemExit(__doc__)
    build(sys.argv[1])
