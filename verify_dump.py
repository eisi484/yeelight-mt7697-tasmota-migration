"""Compare two flash dumps and check that the transition image's segments sit inside them.

    python3 verify_dump.py ceiling3|ceiling4 dumps/read1.bin dumps/read2.bin
"""
import hashlib
import sys

from common import FIRMWARE
from lamps import TRANSITION_LAMPS, transition_name
from mmm import parse


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in TRANSITION_LAMPS:
        raise SystemExit(__doc__)
    a, b = (open(p, 'rb').read() for p in sys.argv[2:4])
    ok = len(a) == len(b) == 0x400000
    print('size', len(a), len(b), '| sha256', hashlib.sha256(a).hexdigest()[:16], hashlib.sha256(b).hexdigest()[:16])
    diff = [i for i in range(0, len(a), 4096) if a[i:i + 4096] != b[i:i + 4096]]
    ok &= not diff
    print('identical' if not diff else f'{len(diff)} differing 4 KiB sectors: ' + ', '.join(hex(x) for x in diff[:20]))
    segs, _ = parse((FIRMWARE / transition_name(sys.argv[1])).read_bytes())
    for i, s in enumerate(segs):
        present = a[s.flash:s.flash + len(s.raw)] == s.raw
        ok &= present
        print(f'segment {i} @ {s.flash:#x} ({len(s.raw)} bytes) present: {present}')
    print('dump OK' if ok else 'dump NOT OK: read again')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
