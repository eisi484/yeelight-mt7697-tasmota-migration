"""Paths and the klarnet2009/yeelight-ceiling3-firmware-patch helpers (MIT) these scripts reuse:
patch_ota (LZMA packing, OTA rebuild), miio_ota (miio client, HTTP server for the lamp) and
xiaomi_qr_token (Xiaomi cloud login by QR code).

Clone it next to this repository, or point YEELIGHT_PATCH_REPO at it:
    git clone https://github.com/klarnet2009/yeelight-ceiling3-firmware-patch
"""
import ctypes.util
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIRMWARE = HERE / 'firmware'     # stock OTAs, built images (gitignored)
DUMPS = HERE / 'dumps'           # flash dumps (gitignored)
SECRETS = HERE / 'secrets'       # miio tokens, QR code, logs (gitignored)

PATCH_REPO = Path(os.environ.get('YEELIGHT_PATCH_REPO') or HERE.parent / 'yeelight-ceiling3-firmware-patch')


def klarnet():
    """Make klarnet's modules importable; returns the patch_ota module."""
    if not (PATCH_REPO / 'patch_ota.py').exists():
        raise SystemExit(f'klarnet2009/yeelight-ceiling3-firmware-patch not found at {PATCH_REPO}; '
                         'clone it there or set YEELIGHT_PATCH_REPO')
    if str(PATCH_REPO) not in sys.path:
        sys.path.append(str(PATCH_REPO))
    import patch_ota
    patch_ota.LIBLZMA = ctypes.util.find_library('lzma') or patch_ota.LIBLZMA
    return patch_ota


def miio(ip, token_file=None, lamp=None):
    """klarnet's miio_ota configured for one lamp: IP, token, logs/QR in secrets/, server port."""
    klarnet()
    saved, sys.argv = sys.argv, sys.argv[:1]          # miio_ota reads options from argv on import
    try:
        import miio_ota as M
        import xiaomi_qr_token as X
    finally:
        sys.argv = saved
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    token_file = Path(token_file) if token_file else SECRETS / f'token-{lamp}-{ip}.txt'
    M.IP = ip
    M.HERE = str(SECRETS)
    X.HERE = str(SECRETS)
    M.OPTS = {'port': os.environ.get('OTA_PORT', '8080')}     # forward port 80 to it, see README
    M.token = lambda: token_file.read_text().strip()
    return M, X


def secret_file(path):
    """Open a file for writing with mode 600."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w')
