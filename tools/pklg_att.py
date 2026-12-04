#!/usr/bin/env python3
"""Parse an Apple PacketLogger .pklg, extract ATT traffic and DUML-style frames."""
import struct
import sys
import datetime as dt
from collections import Counter, defaultdict

ATT_OPS = {
    0x12: "WriteReq", 0x52: "WriteCmd", 0x13: "WriteRsp",
    0x1B: "Notify", 0x1D: "Indicate", 0x0A: "ReadReq", 0x0B: "ReadRsp",
    0x08: "ReadByType", 0x09: "ReadByTypeRsp", 0x10: "ReadByGroup",
    0x11: "ReadByGroupRsp", 0x04: "FindInfo", 0x05: "FindInfoRsp",
    0x02: "MtuReq", 0x03: "MtuRsp", 0x01: "Error",
}


def records(data):
    off = 0
    while off + 4 <= len(data):
        (ln,) = struct.unpack_from("<I", data, off)
        if ln < 9 or off + 4 + ln > len(data):
            break
        sec, usec = struct.unpack_from("<II", data, off + 4)
        typ = data[off + 12]
        payload = data[off + 13:off + 4 + ln]
        yield sec + usec / 1e6, typ, payload
        off += 4 + ln


def att_packets(data):
    """Yield (ts, direction, conn_handle, att_bytes). Reassembles ACL fragments."""
    partial = {}
    for ts, typ, p in records(data):
        if typ not in (0x02, 0x03):
            continue
        direction = "TX" if typ == 0x02 else "RX"
        h, dlen = struct.unpack_from("<HH", p, 0)
        flags = h >> 12
        handle = h & 0x0FFF
        body = p[4:4 + dlen]
        key = (direction, handle)
        if flags & 0x1:  # continuation
            if key in partial:
                partial[key][1].extend(body)
            else:
                continue
        else:
            partial[key] = [ts, bytearray(body)]
        ts0, buf = partial[key]
        if len(buf) < 4:
            continue
        l2len, cid = struct.unpack_from("<HH", buf, 0)
        if len(buf) < 4 + l2len:
            continue
        if cid == 0x0004:  # ATT
            yield ts0, direction, handle, bytes(buf[4:4 + l2len])
        del partial[key]


def crc_ok_hint(frame):
    return len(frame) >= 4 and frame[0] == 0x55 and frame[1] == len(frame)


def split_frames(blob):
    """A single ATT value can hold several concatenated DUML frames."""
    out, i = [], 0
    while i < len(blob):
        if blob[i] != 0x55 or i + 2 > len(blob):
            out.append(("RAW", blob[i:]))
            break
        ln = blob[i + 1]
        if ln < 13 or i + ln > len(blob):
            out.append(("RAW", blob[i:]))
            break
        out.append(("DUML", blob[i:i + ln]))
        i += ln
    return out


def parse_duml(f):
    return dict(
        length=f[1], ver=f[2], crc8=f[3], src=f[4], dst=f[5],
        seq=f[6] | (f[7] << 8), ctype=f[8], cset=f[9], cid=f[10],
        payload=bytes(f[11:-2]), crc16=bytes(f[-2:]),
    )


if __name__ == "__main__":
    path = sys.argv[1]
    data = open(path, "rb").read()
    t0 = None
    n = Counter()
    for ts, d, h, att in att_packets(data):
        op = att[0]
        n[(d, ATT_OPS.get(op, hex(op)))] += 1
    for k, v in sorted(n.items()):
        print(k, v)
