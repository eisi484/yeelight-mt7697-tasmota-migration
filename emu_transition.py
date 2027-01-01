"""Run the appended flash_read_rpc handler on the real stock code (Unicorn) before installing it.

    python3 emu_transition.py ceiling3|ceiling4

Executes the transition image's segment 0 with the stock JSON composer and heap; only
pvPortMalloc/vPortFree and the miio ack callback are replaced. Checks replies for several
offsets/lengths against the flash contents and that invalid parameters are rejected.
"""
import base64
import json
import struct
import sys

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_SP)

from common import FIRMWARE
from lamps import LAMPS, TRANSITION_LAMPS, transition_name
from mmm import parse

BASE = 0x10071000
ACK, STOP = 0x20038000, 0x20039000


def main(lamp):
    p = LAMPS[lamp]
    segs, _ = parse((FIRMWARE / transition_name(lamp)).read_bytes())
    flash = bytearray(b'\xff' * 0x400000)
    for s in segs:
        flash[s.flash:s.flash + len(s.raw)] = s.raw
    flash[0x3fff00:0x400000] = bytes(range(256))      # recognisable data at the end of flash
    rpc = p['rpc']
    replies = []

    def run(pload, arg=0x1234):
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        mu.mem_map(0x10000000, 0x400000)
        mu.mem_write(0x10000000, bytes(flash))
        mu.mem_map(0x20000000, 0x40000)
        mu.mem_map(0x00100000, 0x10000)
        seg0 = segs[0].raw
        (da, dn), (ta, tn) = rpc['data'], rpc['ramtext']
        mu.mem_write(0x20000000, seg0[da - BASE:da - BASE + dn])        # .data copy of startup
        mu.mem_write(0x00100000, seg0[ta - BASE:ta - BASE + tn])        # ramtext copy
        heap = [0x20030000]

        def ret(uc, v):
            uc.reg_write(UC_ARM_REG_R0, v)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            if addr == rpc['pmalloc']:
                n = uc.reg_read(UC_ARM_REG_R0)
                ret(uc, heap[0])
                heap[0] += (n + 7) & ~7
            elif addr == rpc['pfree']:
                ret(uc, 0)
            elif addr == ACK:
                a = uc.reg_read(UC_ARM_REG_R0)
                _id, _flag, _p, _r, ln, buf = struct.unpack('<IB3sIII', bytes(uc.mem_read(a, 20)))
                assert uc.reg_read(UC_ARM_REG_R1) == arg, 'ack argument not passed through'
                replies.append(bytes(uc.mem_read(buf, ln)).decode())
                ret(uc, 0)
        for a in (rpc['pmalloc'], rpc['pfree'], ACK):
            mu.hook_add(UC_HOOK_CODE, hook, begin=a, end=a)
        req, pl = 0x20031000, 0x20032000
        mu.mem_write(pl, pload.encode())
        mu.mem_write(req, struct.pack('<IB3sIII', 4242, 0, b'\0' * 3, 1, len(pload), pl))
        mu.reg_write(UC_ARM_REG_SP, 0x2003f000)
        mu.reg_write(UC_ARM_REG_R0, req)
        mu.reg_write(UC_ARM_REG_R1, ACK | 1)
        mu.reg_write(UC_ARM_REG_R2, arg)
        mu.reg_write(UC_ARM_REG_LR, STOP | 1)
        mu.emu_start(p['ext'] | 1, STOP, count=2_000_000)
        return struct.unpack('<i', struct.pack('<I', mu.reg_read(UC_ARM_REG_R0)))[0]

    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(('PASS ' if cond else 'FAIL ') + name)

    for off, ln in ((0x71000, 256), (0x8000, 512), (0x3fff00, 256), (0, 1), (0x20a000, 64)):
        replies.clear()
        rc = run(f'{{"id":4242,"method":"miIO.iperf_client","params":[{off},{ln}]}}')
        r = json.loads(replies[0]) if replies else None
        check(f'read {off:#x}+{ln}', rc == 0 and r and r['id'] == 4242 and r['result'][0] == off
              and base64.b64decode(r['result'][1]) == bytes(flash[off:off + ln]))
    for bad in ('[4194304,16]', '[4194300,16]', '[0,513]', '[0,0]', '[]', '"x"'):
        replies.clear()
        rc = run(f'{{"id":1,"method":"miIO.iperf_client","params":{bad}}}')
        check(f'rejects params {bad}', rc == -1 and not replies)
    print('ALL PASS' if ok else 'SOME FAILED')
    return ok


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in TRANSITION_LAMPS:
        raise SystemExit(__doc__)
    sys.exit(0 if main(sys.argv[1]) else 1)
