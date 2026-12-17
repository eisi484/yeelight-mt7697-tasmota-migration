"""One Xiaomi QR login: save the miio tokens of your lamps and download their stock OTA.

    python3 cloud_fetch.py

Scan secrets/xiaomi_login_qr.png with the Mi Home app. Tokens go to
secrets/token-<lamp>-<ip>.txt (mode 600) and are never printed. Only read-only cloud calls are
made (/home/device_list, /home/latest_version); nothing is sent to a lamp. Stock OTAs are
saved to firmware/ and checked against the MD5 the cloud reports. If your own region offers another
version than the supported one (seen for the Ceiling 1), the other regions are asked too.
"""
import hashlib
import json
import sys

import requests

from common import FIRMWARE, SECRETS, miio, secret_file
from lamps import LAMPS

MODELS = {p['model']: lamp for lamp, p in LAMPS.items()}
REGIONS = ('de', 'cn', 'us', 'ru', 'sg', 'i2', 'tw', 'in')


def latest(api, model, home):
    """Newest OTA of a model: the supported version if any region has it, else what home offers."""
    offers = []
    for srv in (home, *(r for r in REGIONS if r != home)):
        try:
            res = api('/home/latest_version', {'data': json.dumps({'model': model})}, srv).get('result') or {}
        except (ValueError, requests.RequestException) as e:
            print(f'server {srv}: {type(e).__name__}')
            continue
        offers.append(res)
        if res.get('md5') == LAMPS[MODELS[model]]['stock_md5']:
            return res
    return next((res for res in offers if res.get('md5')), {})


def main():
    _, X = miio('0.0.0.0')
    FIRMWARE.mkdir(exist_ok=True)
    s = requests.Session()
    s.headers['User-Agent'] = X.AGENT
    print('scan', SECRETS / 'xiaomi_login_qr.png', 'with the Mi Home app')
    uid, ssec, tok = X.login(s)
    server = None
    for srv in REGIONS:
        try:
            res = X.api(s, uid, ssec, tok, '/home/device_list',
                        {'data': '{"getVirtualModel":false,"getHuamiDevices":0}'}, srv)
        except (ValueError, requests.RequestException) as e:
            print(f'server {srv}: {type(e).__name__}')
            continue
        lamps = [d for d in (res.get('result') or {}).get('list') or [] if d.get('model') in MODELS]
        print(f'server {srv}: {len(lamps)} supported lamps')
        if lamps:
            server = srv
            for d in lamps:
                lamp = MODELS[d['model']]
                p = SECRETS / f"token-{lamp}-{d.get('localip')}.txt"
                with secret_file(p) as f:
                    f.write(d['token'])
                print(f"  {lamp} at {d.get('localip')}: token saved to {p}")
            break
    if not server:
        sys.exit('no supported lamp found on this account')

    for model, lamp in MODELS.items():
        res = latest(lambda path, data, srv: X.api(s, uid, ssec, tok, path, data, srv), model, server)
        ver, md5, url = res.get('version'), res.get('md5'), res.get('safe_url') or res.get('url')
        if not url:
            print(f'{model}: no OTA offered')
            continue
        data = requests.get(url, timeout=120).content
        got = hashlib.md5(data).hexdigest()
        name = FIRMWARE / f'{model}-stock-{ver}.bin'
        name.write_bytes(data)
        known = 'the version these scripts support' if got == LAMPS[lamp]['stock_md5'] else \
            f"NOT {LAMPS[lamp]['stock_version']}: the scripts will refuse it"
        print(f'{model}: {ver}, {len(data)} bytes, md5 {"OK" if got == md5 else "MISMATCH"} -> {name} ({known})')


if __name__ == '__main__':
    main()
