"""MediaTek/Yeelight MMM OTA container: parse, verify, rebuild.

Format (verified against the Yeelight ceiling3 2.0.2_0048 OTA and Tasmota-MediaTek package_ota.py):
  u32 magic 0x004D4D4D, u32 segment count, count x 8*u32 descriptors
  (payload offset, flash offset, packed size, partition length, digest offset, digest length 20,
   compressed flag, reserved), zero padding to 136 bytes, SHA-1 over bytes [0:136],
  per segment: payload + SHA-1(payload), then (stock only) CRC32 trailer
  (table 0xEDB88320, init 0xFFFFFFFF, no final xor) over everything before it.
Compressed payloads are LZMA-alone with known size and no end marker.
"""
import hashlib
import lzma
import struct
import zlib

MAGIC = 0x004D4D4D
HEADER = 156


def fw_crc(data: bytes) -> int:
    return zlib.crc32(data, 0xFFFFFFFF) ^ 0xFFFFFFFF


class Segment:
    def __init__(self, desc, packed, raw):
        (self.offset, self.flash, self.size, self.part_len,
         self.digest_off, self.digest_len, self.compressed, self.reserved) = desc
        self.packed = packed
        self.raw = raw


def parse(data: bytes, require_crc: bool = True):
    magic, count = struct.unpack_from('<II', data)
    if magic != MAGIC or not 1 <= count <= 4:
        raise ValueError('bad magic/count')
    if hashlib.sha1(data[:136]).digest() != data[136:156]:
        raise ValueError('header SHA-1 mismatch')
    segs = []
    end = HEADER
    for i in range(count):
        desc = struct.unpack_from('<8I', data, 8 + 32 * i)
        off, _flash, size, _part, doff, dlen, comp, _res = desc
        if off + size != doff or dlen != 20:
            raise ValueError(f'segment {i}: bad bounds')
        packed = data[off:off + size]
        if hashlib.sha1(packed).digest() != data[doff:doff + 20]:
            raise ValueError(f'segment {i}: SHA-1 mismatch')
        if comp:
            dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
            raw = dec.decompress(packed)
            if not dec.eof or dec.unused_data:
                raise ValueError(f'segment {i}: LZMA stream')
        else:
            raw = packed
        segs.append(Segment(desc, packed, raw))
        end = doff + 20
    trailer = data[end:]
    if trailer:
        if len(trailer) != 4 or struct.unpack('<I', trailer)[0] != fw_crc(data[:end]):
            raise ValueError('trailing CRC32 mismatch')
    elif require_crc:
        raise ValueError('no CRC32 trailer')
    return segs, bool(trailer)
