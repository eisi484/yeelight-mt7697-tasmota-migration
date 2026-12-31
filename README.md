# Yeelight Ceiling 1/3/4 (MT7697N) → Tasmota over Wi-Fi

Moves a Yeelight **Ceiling 1** (`yeelink.light.ceiling1`, YLXD01YL), **Ceiling 3**
(`yeelink.light.ceiling3`) or **Ceiling 4** (`yeelink.light.ceiling4`, YLXD02YL, Jiaoyue 650) from the stock Xiaomi firmware to
[Tasmota-MediaTek](https://github.com/DOCaCola/Tasmota-MediaTek). Everything goes over Wi-Fi:
there is no UART, no flash programmer and the lamp stays closed.

The model ID is what matters: the scripts read it from the lamp (`miIO.info`) and refuse any
other. Home Assistant lists `ceiling3` as YLXD05YL (Jiaoyue 480) and possibly YLXD04YL
(Jiaoyue 450). The Ceiling 3 tested here is a YLXD04YL (Jiaoyue 450, per its type label) that
reports `yeelink.light.ceiling3`. YLXD01YL is the lamp
Tasmota-MediaTek's light driver is named after; only its `ceiling1` variant is supported here,
not `ceiling13`.

All three were migrated on real hardware: Ceiling 3 from stock 2.0.2_0048, Ceiling 4 from
2.0.2_0056, and two Ceiling 1 from 2.0.6_0193. The Ceiling 1 takes a shorter route, see
[Ceiling 1](#ceiling-1).

> **Risk.** This rewrites the lamp's bootloader. For about half a second at the end of the copy,
> a power cut leaves a lamp that needs UART or a flash programmer to recover. There is no scripted way
> back to stock. Keep the flash dumps from stage 1, because they are the only backup (the
> Ceiling 1 route has none). You use this at your own risk.

## How it works (Ceiling 3/4)

1. **Transition image (stage 1).** The stock OTA, with three small changes:
   - A read-only handler is appended for the debug method `miIO.iperf_client`. It returns
     flash contents as base64.
   - The method table points to that handler.
   - One branch in `do_ota` is changed so that `miIO.ota` is accepted over the LAN. This is
     klarnet2009's patch #3.

   Stock firmware accepts OTA only through the Xiaomi cloud, so this one install goes through
   the cloud relay.
2. **Flash dump.** The whole 4 MiB flash is read over miio, twice, and compared. The dump is
   your backup, and it contains the stock bootloader that stage 2 is checked against.
3. **Migration package (stage 2).** An MMM package that the lamp's own stock FOTA bootloader
   copies into place:
   - a reset stub followed by Tasmota at `0x71000`
   - the LinkIt radio firmware at `0x10000`
   - a cleared NVDM area
   - last, the official GD25Q32-capable LinkIt bootloader at `0x0`

   Until that last segment, a power cut is harmless: the stock loader resumes on the next boot.
   Before installing, `emu_bootloader.py` runs the stock bootloader from your dump in Unicorn on
   the exact package, including simulated power cuts.
4. **Tasmota.** It boots, joins your Wi-Fi if the build carries credentials, or opens the
   Wi-Fi manager AP. Later updates use Tasmota's own OTA.

## Requirements

- The exact stock version: Ceiling 1 **2.0.6_0193**, Ceiling 3 **2.0.2_0048** or Ceiling 4
  **2.0.2_0056**. Every patched
  or hooked address is checked, and anything else is refused.
- Linux, Python 3, `pip install -r requirements.txt`, and an `arm-none-eabi` toolchain for
  `make` (tested with xPack GCC 13.3.1).
- [klarnet2009/yeelight-ceiling3-firmware-patch](https://github.com/klarnet2009/yeelight-ceiling3-firmware-patch)
  (MIT). It provides the miio client, the Xiaomi QR login and the OTA rebuild. Clone it next
  to this repository, or set `YEELIGHT_PATCH_REPO`.
- [Tasmota-MediaTek](https://github.com/DOCaCola/Tasmota-MediaTek), cloned next to this
  repository or pointed to with `TASMOTA_MEDIATEK`. It provides the Tasmota build and the
  LinkIt files the package needs.
  - The lamp calibrations (`--lamp ceiling3|ceiling4`) are in pull requests
    [#6](https://github.com/DOCaCola/Tasmota-MediaTek/pull/6) (Ceiling 3) and
    [#7](https://github.com/DOCaCola/Tasmota-MediaTek/pull/7) (Ceiling 4 with ambient light).
  - The night light for Home Assistant is in [#8](https://github.com/DOCaCola/Tasmota-MediaTek/pull/8).
- The lamp downloads OTA files from your computer on **port 80**. The scripts serve on 8080,
  so forward the port while an install runs. With firewalld:
  `sudo firewall-cmd --add-forward-port=port=80:proto=tcp:toport=8080`, and afterwards the
  same command with `--remove-forward-port`. If your user may open port 80 itself (macOS), set
  `OTA_PORT=80` instead.

## Steps (Ceiling 3/4)

```sh
pip install -r requirements.txt
make                                         # handler and reset stub (CROSS=<prefix> if needed)

# 0. tokens and stock OTA (one QR login with the Mi Home app; read-only cloud calls)
python3 cloud_fetch.py

# 1. transition image: build, test on the stock code, install through the cloud relay
python3 build_transition.py ceiling4
python3 emu_transition.py ceiling4
python3 install_transition.py ceiling4 <lamp-ip>           # checks only
python3 install_transition.py ceiling4 <lamp-ip> --go      # QR login, then install

# 2. flash dump, twice
python3 dump_flash.py ceiling4 <lamp-ip> dumps/ceiling4-read1.bin
python3 dump_flash.py ceiling4 <lamp-ip> dumps/ceiling4-read2.bin
python3 verify_dump.py ceiling4 dumps/ceiling4-read1.bin dumps/ceiling4-read2.bin

# 3. Tasmota for this lamp, in Tasmota-MediaTek
#    build.py --application --compiler gcc13-sdk-runtime --lamp ceiling4 [--config-override]

# 4. migration package: build, emulate with your own dump, install
python3 build_migration.py ceiling4
python3 emu_bootloader.py ceiling4 dumps/ceiling4-read1.bin
python3 install_migration.py ceiling4 <lamp-ip>            # checks only
python3 install_migration.py ceiling4 <lamp-ip> --go       # asks for "MIGRATE"
```

For the Ceiling 3, use `ceiling3` everywhere.

- **Timing:** the download takes about 10 s. Afterwards the lamp stops answering miio
  while the bootloader copies, and Tasmota comes up within about two minutes. **Do not switch
  the power off during that time.**
- **Wi-Fi password:** a Tasmota build made with `--config-override` contains your Wi-Fi
  password, and so does the migration package built from it. Everything under `firmware/`,
  `dumps/` and `secrets/` is private and ignored by git.

## Ceiling 1

Stock 2.0.6_0193 takes the migration package as it is: `miIO.ota` through the Xiaomi cloud relay,
a CRC32 check and the same staging area as on the Ceiling 3/4. So there is no transition image,
but also **no flash dump**: nothing is backed up, and the lamp's own bootloader is not seen
beforehand. Two things take the place of `emu_bootloader.py`:

- `emu_flash_chips.py` runs other MediaTek loader builds with their own flash drivers against
  three modelled flash chips. It does not run the loader of your lamp.
- The **stock rehearsal** sends the same firmware version the lamp already runs. It tests the
  cloud relay, the download and the reboot. It cannot prove that the bootloader copied the
  firmware: the lamp would report the same version even if it ignored the package.
  If the rehearsal fails, stop there.

```sh
# 0. Update the lamp to 2.0.6_0193 in the app, then get its token and the stock OTA
python3 cloud_fetch.py

# 1. Tasmota for the YLXD01YL, in Tasmota-MediaTek (--lamp ylxd01yl is the default)
#    build.py --application --compiler gcc13-sdk-runtime [--config-override]

# 2. package: build and test
make migrate/reset_stub.bin
python3 build_migration.py ceiling1
python3 emu_flash_chips.py --cuts 8
python3 -m unittest test_install_ceiling1                       # stock OTA code on the package

# 3. rehearsal with stock firmware, then Tasmota; each needs a QR login
python3 install_ceiling1.py <lamp-ip> --image stock             # checks only
python3 install_ceiling1.py <lamp-ip> --image stock --go        # asks for "STOCK"
python3 install_ceiling1.py <lamp-ip> --image tasmota --go      # asks for "MIGRATE"
```

Leave the wall switch on until the lamp is back on the network. From the request to Tasmota on
Wi-Fi it took about one minute. The light can be off after the first start; `PowerOnState 1` makes
it come on with the wall switch.

## After the migration

- **HTTP API:** Tasmota's `/cm` endpoint on this port answers only with a `Referer` header,
  for example `curl -H "Referer: http://<ip>/" "http://<ip>/cm?cmnd=Status"`. Without it, the
  request hangs.
- **Ceiling 4:** it is a split light. Power1/Dimmer1/Color is the ambient ring, and
  Power2/Dimmer2/CT is the main light. `LampNight` switches the white group to the night LED.
- **Home Assistant:** set the MQTT broker. The Tasmota integration then picks up the lamp, and
  the night LED appears as its own dimmable light.

## Files

| File | Purpose |
| --- | --- |
| `lamps.py` | Per-lamp addresses: patch points, method table, bootloader hooks |
| `cloud_fetch.py` | Tokens and stock OTA from the Xiaomi cloud (QR login) |
| `xfer/flash_read_rpc.c`, `xfer/xfer_<lamp>.ld` | Appended read-only flash handler |
| `build_transition.py`, `emu_transition.py`, `install_transition.py` | Stage 1 |
| `dump_flash.py`, `verify_dump.py` | Flash backup over miio |
| `migrate/reset_stub.S` | Resets the chip after the stock loader's copy, so the new loader starts |
| `build_migration.py`, `emu_bootloader.py`, `install_migration.py` | Stage 2 |
| `install_ceiling1.py`, `test_install_ceiling1.py`, `emu_flash_chips.py` | Ceiling 1: rehearsal and install, tests |
| `mmm.py` | MMM OTA container parser |

This repository contains no firmware, dumps or Xiaomi code. The stock OTA comes from your own
account, and the LinkIt files come from the Tasmota-MediaTek setup.

## Credits

- klarnet2009 for the Ceiling 3 firmware analysis, the local-OTA patch, the miio and cloud
  tooling, and the Ceiling 3 symbol map.
- DOCaCola for Tasmota-MediaTek.
