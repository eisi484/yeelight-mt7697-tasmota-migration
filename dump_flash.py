"""Read the complete 4 MiB flash of a lamp running the transition image, over miio.

    python3 dump_flash.py ceiling3|ceiling4 <lamp-ip> dumps/<name>.bin [--token FILE] [--chunk 256]

Read-only: the lamp only receives miIO.iperf_client [offset, length] requests. Restartable:
<out>.done records finished chunks. Read twice into two files and compare with verify_dump.py.
The dump holds your device keys and Wi-Fi credentials: keep it private.
"""
import argparse
import base64
import os
import time

from common import miio

SIZE = 0x400000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('lamp')
    ap.add_argument('ip')
    ap.add_argument('out')
    ap.add_argument('--token')
    ap.add_argument('--chunk', type=int, default=256)
    a = ap.parse_args()
    assert 0 < a.chunk <= 512 and SIZE % a.chunk == 0
    M, _ = miio(a.ip, a.token, a.lamp)
    m = M.Miio(a.ip, M.token())
    if not os.path.exists(a.out):
        with os.fdopen(os.open(a.out, os.O_WRONLY | os.O_CREAT, 0o600), 'wb') as f:
            f.write(b'\xff' * SIZE)
    done_path = a.out + '.done'
    done = {int(x) for x in open(done_path).read().split()} if os.path.exists(done_path) else set()
    todo = [o for o in range(0, SIZE, a.chunk) if o not in done]
    t0 = time.time()
    with open(a.out, 'r+b') as f, open(done_path, 'a') as log:
        for i, off in enumerate(todo):
            res = m.call('miIO.iperf_client', [off, a.chunk], retries=8).get('result')
            if not res or res[0] != off:
                raise SystemExit(f'unexpected reply at {off:#x}')
            data = base64.b64decode(res[1])
            assert len(data) == a.chunk
            f.seek(off)
            f.write(data)
            log.write(f'{off}\n')
            if i % 256 == 0:
                f.flush()
                log.flush()
                rate = (i + 1) * a.chunk / max(time.time() - t0, 1e-3)
                print(f'{off:#08x}  {100 * (len(done) + i + 1) * a.chunk / SIZE:5.1f} %  {rate / 1024:5.1f} KiB/s',
                      flush=True)
    print('complete:', a.out)


if __name__ == '__main__':
    main()
