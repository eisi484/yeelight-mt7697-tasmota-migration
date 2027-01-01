"""Stage 1: install the transition image through the Xiaomi cloud relay.

    python3 install_transition.py ceiling3|ceiling4 <lamp-ip> [--token FILE] [--cloud de] [--go]

Stock firmware ignores miIO.ota that arrives over the LAN, so this one request goes through
the cloud (/home/rpc/<did>) after a QR login (scan secrets/xiaomi_login_qr.png with Mi Home).
The lamp downloads the image from this computer on port 80; the script serves it on 8080, so
forward 80 -> 8080 while it runs (see README). Without --go only the checks run.
"""
import argparse
import hashlib
import json
import re
import time

from common import FIRMWARE, SECRETS, miio
from lamps import LAMPS, TRANSITION_LAMPS, expected_info, transition_name
from mmm import parse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('lamp', choices=TRANSITION_LAMPS)
    ap.add_argument('ip')
    ap.add_argument('--token')
    ap.add_argument('--cloud', default='de', help='Xiaomi cloud region of your account')
    ap.add_argument('--go', action='store_true')
    a = ap.parse_args()
    M, X = miio(a.ip, a.token, a.lamp)
    model = LAMPS[a.lamp]['model']
    image = FIRMWARE / transition_name(a.lamp)

    def say(msg):
        line = time.strftime('%H:%M:%S ') + msg
        print(line, flush=True)
        with open(SECRETS / f'install_transition_{a.lamp}.log', 'a') as log:
            log.write(line + '\n')

    data = image.read_bytes()
    segs, crc = parse(data)
    assert crc and len(segs) == 3
    say(f'image OK: {image.name} {len(data)} bytes md5 {hashlib.md5(data).hexdigest()}')
    dev = M.Miio(a.ip, M.token())
    info = dev.call('miIO.info').get('result', {})
    expected = expected_info(a.lamp)
    for k, v in expected.items():
        say(f'  {"OK      " if str(info.get(k)) == v else "MISMATCH"} {k}: {info.get(k)!r}')
    if any(str(info.get(k)) != v for k, v in expected.items()):
        raise SystemExit('the lamp does not run the firmware this image was built from: not installing')
    if not a.go:
        say('checks passed; run with --go to install (cloud relay)')
        return

    import requests
    life0 = info.get('life') or 0
    srv, url, md5, hits = M.serve(str(image))
    url = re.sub(r':\d+/', '/', url, count=1)
    say(f'serving {url} (forward port 80 to this server, see README)')
    params = {'mode': 'normal', 'install': '1', 'app_url': url, 'file_md5': md5, 'proc': 'dnld install'}
    s = requests.Session()
    s.headers['User-Agent'] = X.AGENT
    say(f'Xiaomi login: scan {SECRETS / "xiaomi_login_qr.png"} with the Mi Home app')
    uid, ssec, stok = X.login(s)
    lst = X.api(s, uid, ssec, stok, '/home/device_list',
                {'data': '{"getVirtualModel":false,"getHuamiDevices":0}'}, a.cloud)
    match = [d for d in (lst.get('result') or {}).get('list') or []
             if d.get('model') == model and d.get('localip') == a.ip]
    if len(match) != 1:
        srv.shutdown()
        raise SystemExit(f'expected one {model} at {a.ip} in the cloud device list, found {len(match)}')
    r = X.api(s, uid, ssec, stok, f'/home/rpc/{match[0]["did"]}',
              {'data': json.dumps({'method': 'miIO.ota', 'params': params})}, a.cloud)
    say(f'miIO.ota -> {r}')
    if r.get('result') not in (['ok'], 'ok'):
        srv.shutdown()
        raise SystemExit('the lamp did not accept the OTA request')
    t0, last, rebooted = time.time(), None, False
    while time.time() - t0 < 600 and not rebooted:
        time.sleep(3)
        try:
            cur = (dev.call('miIO.get_ota_state', retries=1).get('result'),
                   dev.call('miIO.get_ota_progress', retries=1).get('result'))
            info = dev.call('miIO.info', retries=1).get('result') or {}
            life = info.get('life') or 0
            rebooted = life < life0 - 5
            life0 = max(life0, life)
        except (TimeoutError, OSError, ValueError) as e:
            cur = ('no reply', type(e).__name__)
        if cur != last:
            say(f'  {int(time.time() - t0):4d}s state={cur[0]} progress={cur[1]} downloaded_by={sorted(set(hits))}')
            last = cur
    srv.shutdown()
    say('lamp rebooted: stage 1 installed' if rebooted else 'no reboot within 10 min')


if __name__ == '__main__':
    main()
