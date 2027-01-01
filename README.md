# Yeelight Ceiling 1/3/4 (MT7697N) → Tasmota over Wi-Fi

Scripts that move a Yeelight ceiling lamp from the stock Xiaomi firmware to
[Tasmota-MediaTek](https://github.com/DOCaCola/Tasmota-MediaTek). Everything goes over Wi-Fi: no
UART, no flash programmer, and the lamp stays closed. Afterwards it works locally, without the
Xiaomi cloud.

> [!WARNING]
> **This rewrites the lamp's bootloader, and there is no scripted way back to stock.** For about
> half a second at the end of the copy, a power cut leaves a lamp that needs UART or a flash
> programmer to recover. On the Ceiling 3/4, the flash dumps are your only backup. The Ceiling 1
> route has no backup. Use this at your own risk.

**Contents:** [Supported lamps](#supported-lamps) · [Requirements](#requirements) ·
[Setup](#setup) · [Ceiling 3/4](#ceiling-34) · [Ceiling 1](#ceiling-1) ·
[After the migration](#after-the-migration) · [How it works](#how-it-works) · [Files](#files)

## Supported lamps

| Lamp | Model ID | Stock version | Route | Migrated on hardware |
| --- | --- | --- | --- | --- |
| Ceiling 1 (YLXD01YL) | `yeelink.light.ceiling1` | 2.0.6_0193 | [one step](#ceiling-1), no backup | two lamps |
| Ceiling 3 (YLXD04YL, Jiaoyue 450) | `yeelink.light.ceiling3` | 2.0.2_0048 | [two stages](#ceiling-34), with flash dump | yes |
| Ceiling 4 (YLXD02YL, Jiaoyue 650) | `yeelink.light.ceiling4` | 2.0.2_0056 | [two stages](#ceiling-34), with flash dump | yes |

The model ID and the stock version must match exactly. The install scripts read both from the lamp
and refuse anything else.

- Home Assistant also lists the YLXD05YL (Jiaoyue 480) as `ceiling3`. It has not been tested.
- The YLXD01YL also exists as `ceiling13`. That variant is not supported.

## Requirements

- **Computer:** Linux and Python 3, on the same network as the lamp.
- **Toolchain:** `arm-none-eabi` for `make` (tested with xPack GCC 13.3.1).
- **Xiaomi account:** the lamp must be in the Mi Home app, which you also need to scan the login
  QR codes.
- **Port 80:** the lamp downloads its firmware from your computer on this port, see
  [Setup](#setup).

## Setup

**1. Clone the three repositories next to each other.**

```sh
git clone https://github.com/eisi484/yeelight-mt7697-tasmota-migration
git clone https://github.com/klarnet2009/yeelight-ceiling3-firmware-patch
git clone https://github.com/eisi484/Tasmota-MediaTek
cd yeelight-mt7697-tasmota-migration
pip install -r requirements.txt
make                            # CROSS=<prefix> if your toolchain has another prefix
```

- `yeelight-ceiling3-firmware-patch` provides the miio client, the Xiaomi login and the OTA
  rebuild. Set `YEELIGHT_PATCH_REPO` if it is somewhere else.
- `Tasmota-MediaTek` provides the Tasmota build and the LinkIt files for the package. Set
  `TASMOTA_MEDIATEK` if it is somewhere else. This is my fork: it has the Linux build and the
  Ceiling 3/4 support, which are still
  [open pull requests](https://github.com/DOCaCola/Tasmota-MediaTek/pulls?q=is%3Apr+author%3Aeisi484)
  in DOCaCola's repository.

**2. Build Tasmota for your lamp.** Prepare Tasmota-MediaTek as described in its
[build guide](https://github.com/eisi484/Tasmota-MediaTek/blob/main/ports/mt7697n/README.md), then
run this in that repository:

```sh
.venv/bin/python ports/mt7697n/build.py --application --compiler gcc13-sdk-runtime --lamp ceiling4
```

Use `--lamp ceiling3` for the Ceiling 3 and `--lamp ylxd01yl` for the Ceiling 1. Add
`--config-override` to compile in your own settings, such as the Wi-Fi credentials. Without them,
Tasmota opens its Wi-Fi manager access point on the first start.

**3. Make port 80 reachable.** The scripts serve on port 8080, so forward port 80 to it while an
install runs. With firewalld:

```sh
sudo firewall-cmd --add-forward-port=port=80:proto=tcp:toport=8080
# after the migration:
sudo firewall-cmd --remove-forward-port=port=80:proto=tcp:toport=8080
```

If your user may open port 80 itself (macOS), set `OTA_PORT=80` instead.

**4. Get the lamp's token and the stock OTA.** This needs one QR login and makes only read-only
cloud calls:

```sh
python3 cloud_fetch.py
```

> [!IMPORTANT]
> Keep `firmware/`, `dumps/` and `secrets/` private; git ignores them. Dumps and tokens hold
> device keys. Dumps can also hold your Wi-Fi password, and so does a Tasmota build that has it
> compiled in, including the migration package made from it.

## Ceiling 3/4

Finish the [setup](#setup) first. The commands are for the Ceiling 4; for the Ceiling 3, use
`ceiling3` everywhere. Without `--go`, the install scripts only run their checks.

**1. Transition image:** build it, test it and install it through the Xiaomi cloud.

```sh
python3 build_transition.py ceiling4
python3 emu_transition.py ceiling4
python3 install_transition.py ceiling4 <lamp-ip>           # checks only
python3 install_transition.py ceiling4 <lamp-ip> --go      # QR login, then install
```

**2. Flash dump:** read the flash twice and compare. Continue only if it says `dump OK`, and keep
a copy of the dump somewhere safe.

```sh
mkdir -p dumps
python3 dump_flash.py ceiling4 <lamp-ip> dumps/ceiling4-read1.bin
python3 dump_flash.py ceiling4 <lamp-ip> dumps/ceiling4-read2.bin
python3 verify_dump.py ceiling4 dumps/ceiling4-read1.bin dumps/ceiling4-read2.bin
```

**3. Migration package:** build it, test it against your own dump and install it.

```sh
python3 build_migration.py ceiling4
python3 emu_bootloader.py ceiling4 dumps/ceiling4-read1.bin
python3 install_migration.py ceiling4 <lamp-ip>            # checks only
python3 install_migration.py ceiling4 <lamp-ip> --go       # asks for "MIGRATE"
```

The download takes about 10 s. Then the lamp stops answering while the bootloader copies, and
Tasmota comes up within about two minutes. **Do not switch the power off during that time.**

## Ceiling 1

Stock 2.0.6_0193 accepts the migration package directly, so there is no transition image. That
also means there is **no flash dump**: nothing is backed up, and the lamp's own bootloader cannot
be tested beforehand.

Update the lamp to 2.0.6_0193 in the app, then finish the [setup](#setup).

**1. Migration package:** build and test it.

```sh
python3 build_migration.py ceiling1
python3 emu_flash_chips.py --cuts 8                        # other loader builds, modelled flash chips
python3 -m unittest test_install_ceiling1                  # stock OTA code on the package
```

**2. Rehearsal:** send the lamp the stock version it already runs. **If this fails, stop here.**

```sh
python3 install_ceiling1.py <lamp-ip> --image stock        # checks only
python3 install_ceiling1.py <lamp-ip> --image stock --go   # QR login, asks for "STOCK"
```

This tests the cloud relay, the download and the reboot. It cannot prove that the bootloader
copied the firmware: the lamp would report the same version even if it ignored the package.

**3. Tasmota:**

```sh
python3 install_ceiling1.py <lamp-ip> --image tasmota --go # QR login, asks for "MIGRATE"
```

**Leave the wall switch on until the lamp is back on the network.** In the tests this took about
one minute. The light can be off after the first start; `PowerOnState 1` makes it come on with the
wall switch.

## After the migration

- **Updates:** use Tasmota's own OTA from now on.
- **Home Assistant:** set the MQTT broker. The Tasmota integration then picks up the lamp, and the
  night LED appears as its own dimmable light.
- **Ceiling 4:** Power1/Dimmer1/Color is the ambient ring, Power2/Dimmer2/CT is the main light.
  `LampNight` switches the white group to the night LED.
- **HTTP API:** `/cm` needs a `Referer` header:
  `curl -H "Referer: http://<ip>/" "http://<ip>/cm?cmnd=Status"`.

## How it works

### Ceiling 3/4

Stock firmware accepts an OTA only through the Xiaomi cloud, and it offers no way to read the
flash. The transition image solves both.

1. **Transition image.** The stock OTA with three small changes:
   - a read-only handler that returns flash contents as base64
   - the debug method `miIO.iperf_client` points to that handler
   - one changed branch in `do_ota`, so that `miIO.ota` is accepted over the LAN (klarnet2009's
     patch #3)
2. **Flash dump.** The whole 4 MiB flash is read over miio. Besides being the backup, it contains
   the stock bootloader that the migration package is tested with.
3. **Migration package.** The lamp's own bootloader copies these parts into place, in this order:
   - a reset stub followed by Tasmota at `0x71000`
   - the LinkIt radio firmware at `0x10000`
   - a cleared NVDM area at `0x3ef000`
   - the official LinkIt bootloader, which supports the GD25Q32, at `0x0`

   Until that last part, a power cut is harmless: the stock loader resumes on the next boot.
   `emu_bootloader.py` checks this by running the stock bootloader from your dump on the exact
   package in Unicorn, including simulated power cuts.

### Ceiling 1

The package has the same four parts and goes through the cloud relay. The stock firmware checks its
CRC32 and uses the same staging area as on the Ceiling 3/4. Without a dump, two offline tests
replace `emu_bootloader.py`:

- `emu_flash_chips.py` runs other MediaTek loader builds, with their own flash drivers, against
  three modelled flash chips. It does not run the loader of your lamp.
- `test_install_ceiling1.py` runs the OTA code of stock 0193 on the package.

## Files

| File | Purpose |
| --- | --- |
| `cloud_fetch.py` | Tokens and stock OTA from the Xiaomi cloud |
| `build_transition.py`, `emu_transition.py`, `install_transition.py` | Ceiling 3/4: transition image |
| `dump_flash.py`, `verify_dump.py` | Ceiling 3/4: flash dump |
| `build_migration.py` | Migration package, all lamps |
| `emu_bootloader.py`, `install_migration.py` | Ceiling 3/4: test and install the package |
| `emu_flash_chips.py`, `test_install_ceiling1.py`, `install_ceiling1.py` | Ceiling 1: test and install the package |
| `lamps.py` | Per-lamp versions, patch points and bootloader hooks |
| `common.py`, `mmm.py` | Shared paths and helpers, MMM OTA container parser |
| `xfer/` | Read-only flash handler for the transition image |
| `migrate/` | Reset stub: resets the chip after the copy, so the new loader starts |

This repository contains no firmware, dumps or Xiaomi code. The stock OTA comes from the Xiaomi
cloud with your own account, and the LinkIt files come from the Tasmota-MediaTek setup.

## Credits

- [klarnet2009](https://github.com/klarnet2009/yeelight-ceiling3-firmware-patch) for the Ceiling 3
  firmware analysis and symbol map, the local OTA patch, and the miio and cloud tooling.
- [DOCaCola](https://github.com/DOCaCola/Tasmota-MediaTek) for Tasmota-MediaTek.
- [plantoschka](https://github.com/plantoschka) for the Ceiling 1 support.
