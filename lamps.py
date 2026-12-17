"""Per-lamp constants. Every address was read from the stock firmware named here; the scripts
check the bytes they patch or hook, so a different firmware version is refused instead of
being patched blindly.

Flash layout (identical on all lamps, 4 MiB):
  0x000000 stock FOTA bootloader     0x071000 application        0x20a000 FOTA staging (part[3])
  0x339000 "TMD" boot flag block     0x339e00 FOTA trigger (u32 0x004D4D4D)
"""

LAMPS = {
    'ceiling3': {
        'model': 'yeelink.light.ceiling3',
        'stock_version': '2.0.2_0048',
        'stock_md5': '13b7471a0f84e3cfbac78c116fae7a1c',
        'info': {'hw_ver': 'MTK7697', 'wifi_fw_ver': '20190110183129'},
        # transition image: flash_read_rpc appended after the stock application
        'ext': 0x10150650,                 # stock segment 0 ends at 0x1015064c
        'table_handler': 0x1014d7a4,       # method table entry 0x1014d79c ("miIO.iperf_client")
        'old_handler': 0x10100d1d,
        'ota_patch': 0x100f831c,           # do_ota: bmi -> b, accept miIO.ota over the LAN
        # transition emulator: stock pvPortMalloc/vPortFree and the startup copies
        'rpc': {'pmalloc': 0x1009c19a, 'pfree': 0x100c5324,
                'data': (0x1014c4e4, 0x1548), 'ramtext': (0x1014da2c, 0x2c18)},
        # stock FOTA bootloader (SDK_V4.0.0, 2018/01/18), runs from SRAM 0x20000000
        'loader': {'length': 0x7228, 'start': 0x20001244, 'jump': 0x20001354, 'sp': 0x2000a5ac - 0x20,
                   'init': 0x20000dd0, 'erase': 0x20000ddc, 'read': 0x20000de6, 'write': 0x20000df4,
                   'puts': 0x200013d6, 'printf': 0x200013d8, 'irq_save': 0x20006100,
                   'irq_restore': 0x20006108, 'sha_init': 0x20000f34, 'sha_append': 0x20000f50,
                   'sha_end': 0x20000fbc, 'gpt_count': 0x20000378},
    },
    'ceiling4': {
        'model': 'yeelink.light.ceiling4',
        'stock_version': '2.0.2_0056',
        'stock_md5': 'fce79dfe37da4ecc4d14d7c8156d17e3',
        'info': {'hw_ver': 'MTK7697', 'wifi_fw_ver': '20190110183129'},
        'ext': 0x101544c0,                 # = end of stock segment 0
        'table_handler': 0x10151508,       # method table entry 0x10151500
        'old_handler': 0x1010424d,
        'ota_patch': 0x100fb84c,
        'rpc': {'pmalloc': 0x1009c5fa, 'pfree': 0x100c752c,
                'data': (0x1014ffd4, 0x18cc), 'ramtext': (0x101518a0, 0x2c18)},
        # stock FOTA bootloader (SDK_V4.0.0, 2017/10/26); entered just before hal_flash_init
        'loader': {'length': 0x6cfc, 'start': 0x2000038c, 'jump': 0x200004c8, 'sp': 0x20008cfc - 0x20,
                   'r4': 0,
                   'init': 0x20002cd8, 'erase': 0x20002ce4, 'read': 0x20002cee, 'write': 0x20002cfc,
                   'puts': 0x2000054e, 'printf': 0x20000550, 'irq_save': 0x20005a84,
                   'irq_restore': 0x20005a8c, 'sha_init': 0x20002e10, 'sha_append': 0x20002e2c,
                   'sha_end': 0x20002e98, 'gpt_count': 0x200034e8},
        # same lamp and firmware, newer bootloader build (SDK_V4.0.0, 2018/08/08), read from
        # a second YLXD02YL and picked by SHA-1 of the loader
        'loader_variants': {
            'c076c6256d0424976f1ed3ad9398a1391d063326': {
                'length': 0x6ea0, 'start': 0x20001128, 'jump': 0x2000122c, 'sp': 0x2000a224 - 0x20,
                'init': 0x20000cb4, 'erase': 0x20000cc0, 'read': 0x20000cca, 'write': 0x20000cd8,
                'puts': 0x200012ba, 'printf': 0x200012bc, 'irq_save': 0x20005d20,
                'irq_restore': 0x20005d28, 'sha_init': 0x20000e18, 'sha_append': 0x20000e34,
                'sha_end': 0x20000ea0, 'gpt_count': 0x2000025c},
        },
    },
    # YLXD01YL: installed straight from stock by install_ceiling1.py, without a transition image,
    # so there are no patch addresses and there is no flash dump. Checked in 0193: do_ota
    # 0x10100a58 accepts miIO.ota from the cloud; app_fw_close 0x100ae2fc checks the CRC32 (a
    # signature only if the request sets "signed_file"); staging 0x20a000 and trigger 0x339e00
    # (0x10082ae0) are the same as on the Ceiling 3/4.
    'ceiling1': {
        'model': 'yeelink.light.ceiling1',
        'stock_version': '2.0.6_0193',
        'stock_md5': 'a2b0531aa8c7a7c63ff54f1e6c8a31d7',
        'info': {'hw_ver': 'MTK7697', 'wifi_fw_ver': '20200914130257'},
        'tasmota_lamp': 'ylxd01yl',        # name of this lamp in Tasmota-MediaTek
        # length reserved for the application segment, as in stock 0193: it ends before the
        # staging area, even if a loader erases the whole length at once
        'app_part_len': 0x130000,
    },
}
TRANSITION_LAMPS = [lamp for lamp, p in LAMPS.items() if 'ext' in p]   # two stages, with a flash dump

OTA_PATCH_OLD, OTA_PATCH_NEW = bytes.fromhex('13d4'), bytes.fromhex('13e0')   # bmi -> b


def stock_name(lamp):
    p = LAMPS[lamp]
    return f"{p['model']}-stock-{p['stock_version']}.bin"


def transition_name(lamp):
    p = LAMPS[lamp]
    return f"{p['model']}-transition1-{p['stock_version']}.bin"


def migration_name(lamp):
    return f"{LAMPS[lamp]['model']}-migrate-tasmota.bin"


def expected_info(lamp):
    p = LAMPS[lamp]
    return {'model': p['model'], 'fw_ver': p['stock_version'], **p['info']}
