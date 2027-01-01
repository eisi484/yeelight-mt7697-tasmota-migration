"""Install over Wi-Fi on a YLXD01YL (ceiling1) that runs stock 2.0.6_0193, in one step.

    python3 install_ceiling1.py <lamp-ip> --image stock|tasmota [--token FILE] [--cloud de] [--go]

stock    send the unmodified stock OTA to test the cloud relay, download and reboot.
         Since the version is unchanged, this cannot prove that the bootloader copied the firmware.
tasmota  the migration package from build_migration.py ceiling1. No way back to stock.

Stock firmware accepts miIO.ota only through the Xiaomi cloud, so --go needs a QR login. The
lamp downloads from this computer on port 80 (see README). Without --go only local checks run;
the lamp is asked for miIO.info, nothing is sent to the cloud.

This route produces no flash dump. Run the stock rehearsal first and stop if it fails.
"""
import argparse
import hashlib
import json
import re
import time

from common import FIRMWARE, SECRETS, miio
from lamps import LAMPS, expected_info, migration_name, stock_name
from mmm import parse

LAMP = 'ceiling1'
MIGRATION_LAYOUT = [0x71000, 0x10000, 0x3ef000, 0x0]
STOCK_LAYOUT = [0x71000, 0x8000, 0x20a000]
SIZE_LIMITS = 0x2800, 0x12f000              # 0193 takes up to 0x130000; its trigger block is 0x339000


def load_image(kind, folder=FIRMWARE):
    """Read and check one image. Returns (path, data)."""
    path = folder / (stock_name(LAMP) if kind == 'stock' else migration_name(LAMP))
    if not path.exists():
        raise SystemExit(f'missing: {path}')
    data = path.read_bytes()
    segments, crc = parse(data)
    layout = STOCK_LAYOUT if kind == 'stock' else MIGRATION_LAYOUT
    if not crc or [s.flash for s in segments] != layout:
        raise SystemExit(f'{path.name}: unexpected container layout')
    if not SIZE_LIMITS[0] <= len(data) <= SIZE_LIMITS[1]:
        raise SystemExit(f'{path.name}: {len(data)} bytes, outside the staging area')
    if kind == 'stock':
        if hashlib.md5(data).hexdigest() != LAMPS[LAMP]['stock_md5']:
            raise SystemExit(f'{path.name} is not the known stock OTA')
    else:
        proof = path.with_name(path.name + '.emu_passed')
        if not proof.exists() or proof.read_text().split()[0] != hashlib.sha256(data).hexdigest():
            raise SystemExit('this package has not passed emu_flash_chips.py: run it first')
    return path, data


def check_lamp(info):
    """Refuse every model and firmware except the one that was analysed."""
    wrong = [f'{key}: {info.get(key)!r}, expected {value!r}'
             for key, value in expected_info(LAMP).items() if str(info.get(key)) != value]
    if wrong:
        raise SystemExit('not installing: ' + '; '.join(wrong))


def ota_request(url, md5):
    return {'method': 'miIO.ota',
            'params': {'mode': 'normal', 'install': '1', 'app_url': url, 'file_md5': md5,
                       'proc': 'dnld install'}}


def follow(dev, life, kind, hits, say, timeout=900):
    """Watch the installation. Returns 'rebooted', 'silent' or 'timeout'."""
    start, last, silent = time.time(), None, None
    while time.time() - start < timeout:
        time.sleep(3)
        try:
            state = (dev.call('miIO.get_ota_state', retries=1).get('result'),
                     dev.call('miIO.get_ota_progress', retries=1).get('result'))
            now = (dev.call('miIO.info', retries=1).get('result') or {}).get('life') or 0
            silent = None
            if now < life - 5:
                return 'rebooted'
            life = max(life, now)
        except (TimeoutError, OSError, ValueError) as error:
            state, silent = ('no reply', type(error).__name__), silent or time.time()
        if state != last:
            say(f'  {int(time.time() - start):4d}s state={state[0]} progress={state[1]} '
                f'downloaded_by={sorted(set(hits))}')
            last = state
        if kind == 'tasmota' and hits and silent and time.time() - silent > 120:
            return 'silent'
    return 'timeout'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('ip')
    ap.add_argument('--image', choices=('stock', 'tasmota'), required=True)
    ap.add_argument('--token')
    ap.add_argument('--cloud', default='de', help='Xiaomi cloud region of your account')
    ap.add_argument('--go', action='store_true')
    a = ap.parse_args()

    def say(msg):
        line = time.strftime('%H:%M:%S ') + msg
        print(line, flush=True)
        with open(SECRETS / 'install_ceiling1.log', 'a') as log:
            log.write(line + '\n')

    path, data = load_image(a.image)
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    say(f'image OK: {path.name} {len(data)} bytes sha256 {hashlib.sha256(data).hexdigest()}')
    M, X = miio(a.ip, a.token, LAMP)
    dev = M.Miio(a.ip, M.token())
    info = dev.call('miIO.info').get('result', {})
    say(f'lamp: model={info.get("model")} fw_ver={info.get("fw_ver")} wifi_fw_ver={info.get("wifi_fw_ver")}')
    check_lamp(info)
    if not a.go:
        say('checks passed; nothing sent (use --go to install)')
        return
    word = 'STOCK' if a.image == 'stock' else 'MIGRATE'
    if input(f'Install {a.image} on {a.ip}? Do not cut the power. Type {word}: ').strip() != word:
        raise SystemExit('aborted')

    import requests
    server, url, md5, hits = M.serve(str(path))
    url = re.sub(r':\d+/', '/', url, count=1)         # the lamp always uses port 80
    try:
        say(f'serving {url}')
        session = requests.Session()
        session.headers['User-Agent'] = X.AGENT
        say(f'Xiaomi login: scan {SECRETS / "xiaomi_login_qr.png"}')
        uid, ssec, stok = X.login(session)
        listing = X.api(session, uid, ssec, stok, '/home/device_list',
                        {'data': '{"getVirtualModel":false,"getHuamiDevices":0}'}, a.cloud)
        match = [d for d in (listing.get('result') or {}).get('list') or []
                 if d.get('model') == LAMPS[LAMP]['model'] and d.get('localip') == a.ip]
        if len(match) != 1:
            raise SystemExit(f'expected one ceiling1 at this address in the cloud list, found {len(match)}')
        reply = X.api(session, uid, ssec, stok, f'/home/rpc/{match[0]["did"]}',
                      {'data': json.dumps(ota_request(url, md5))}, a.cloud)
        if reply.get('result') not in (['ok'], 'ok'):
            raise SystemExit(f'the lamp did not accept the request: {reply.get("error") or reply.get("message")}')
        say('request accepted')
        result = follow(dev, info.get('life') or 0, a.image, hits, say)
    finally:
        server.shutdown()
    if result == 'timeout':
        say('no reboot seen within 15 min: not installed, or still busy. Do not cut the power yet.')
    elif a.image == 'stock':
        say('Lamp rebooted. Check the download log above. The rehearsal tests the cloud relay, '
            'download and reboot. It cannot prove that the bootloader copied the firmware.')
    elif result == 'silent':
        say('lamp silent on miio: wait 2 more minutes, then look for the Tasmota access point.')
    else:
        say('the lamp came back with stock firmware: the bootloader did not take the package.')


if __name__ == '__main__':
    main()
