"""Stage 2: install the Tasmota migration package (the lamp must run the transition image).

    python3 install_migration.py ceiling3|ceiling4 <lamp-ip> [--token FILE]          # checks only
    python3 install_migration.py ceiling3|ceiling4 <lamp-ip> [--token FILE] --go     # installs

The transition image accepts miIO.ota over the LAN, so no cloud is involved. The lamp
downloads from this computer on port 80; the script serves on 8080, so forward 80 -> 8080
while it runs (see README). Requires the proof written by emu_bootloader.py for this exact
package. After the stock bootloader has copied the package the lamp no longer speaks miio:
success means it goes silent and Tasmota comes up (Wi-Fi manager AP, unless the Tasmota build
carries Wi-Fi credentials). Do not cut the power during the copy.
"""
import argparse
import hashlib
import re
import time

from common import FIRMWARE, SECRETS, miio
from lamps import TRANSITION_LAMPS, expected_info, migration_name
from mmm import parse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('lamp', choices=TRANSITION_LAMPS)
    ap.add_argument('ip')
    ap.add_argument('--token')
    ap.add_argument('--go', action='store_true')
    a = ap.parse_args()
    M, _ = miio(a.ip, a.token, a.lamp)
    image = FIRMWARE / migration_name(a.lamp)

    def log(msg):
        line = time.strftime('%H:%M:%S ') + msg
        print(line, flush=True)
        with open(SECRETS / f'install_migration_{a.lamp}.log', 'a') as f:
            f.write(line + '\n')

    data = image.read_bytes()
    segs, crc = parse(data)
    assert crc and [s.flash for s in segs] == [0x71000, 0x10000, 0x3ef000, 0x0]
    digest = hashlib.sha256(data).hexdigest()
    proof = image.with_name(image.name + '.emu_passed')
    if not proof.exists() or proof.read_text().split()[0] != digest:
        raise SystemExit('this package has not passed emu_bootloader.py: run it first')
    log(f'package OK: {image.name} {len(data)} bytes sha256 {digest}')

    dev = M.Miio(a.ip, M.token())
    info = dev.call('miIO.info').get('result', {})
    log(f'lamp: model={info.get("model")} fw_ver={info.get("fw_ver")} '
        f'wifi_fw_ver={info.get("wifi_fw_ver")} life={info.get("life")}')
    bad = [(k, info.get(k), v) for k, v in expected_info(a.lamp).items() if str(info.get(k)) != v]
    if bad:
        raise SystemExit(f'refusing: {bad}')
    # the transition image answers miIO.iperf_client with flash data; stock does not
    probe = dev.call('miIO.iperf_client', [0x71000, 16]).get('result')
    if not (isinstance(probe, list) and probe and probe[0] == 0x71000):
        raise SystemExit('the lamp does not run the transition image: local miIO.ota would be refused')
    log('transition image detected (flash-read RPC answers)')
    if not a.go:
        log('checks passed; nothing sent (use --go to install)')
        return
    if input('Start the migration to Tasmota? Type MIGRATE: ').strip() != 'MIGRATE':
        raise SystemExit('aborted')

    srv, url, md5, hits = M.serve(str(image))
    url = re.sub(r':\d+/', '/', url, count=1)
    log(f'serving {url}')
    params = {'mode': 'normal', 'install': '1', 'app_url': url, 'file_md5': md5, 'proc': 'dnld install'}
    r = dev.call('miIO.ota', params)
    log(f'miIO.ota -> {r}')
    if r.get('result') not in (['ok'], 'ok'):
        srv.shutdown()
        raise SystemExit('the lamp did not accept the OTA request')

    t0, last, silent_since = time.time(), None, None
    while time.time() - t0 < 600:
        time.sleep(3)
        try:
            cur = (dev.call('miIO.get_ota_state', retries=1).get('result'),
                   dev.call('miIO.get_ota_progress', retries=1).get('result'))
            silent_since = None
        except (TimeoutError, OSError, ValueError) as e:
            cur = ('no reply', type(e).__name__)
            silent_since = silent_since or time.time()
        if cur != last:
            log(f'  {int(time.time() - t0):4d}s state={cur[0]} progress={cur[1]} downloaded_by={sorted(set(hits))}')
            last = cur
        if silent_since and time.time() - silent_since > 90:
            break
    srv.shutdown()
    if not silent_since:
        log('the lamp still answers miio after 10 min: it did not install')
        return
    log('lamp silent on miio for 90 s: bootloader copy and reset done or in progress. '
        'Do NOT switch the power off for the next 2 minutes, then look for Tasmota.')


if __name__ == '__main__':
    main()
