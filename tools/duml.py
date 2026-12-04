def _crc_reflected(data, init, poly):
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ poly if crc & 1 else crc >> 1
    return crc
def crc8(data):  return _crc_reflected(data, 0x77, 0x8C)     # poly 0x31 reflected
def crc16(data): return _crc_reflected(data, 0x3692, 0x8408) # poly 0x1021 reflected
def build(src, dst, seq, ctype, cset, cid, payload=b""):
    n = 13 + len(payload)
    h = bytes([0x55, n & 0xFF, 0x04 | (n >> 8)])
    h += bytes([crc8(h)])
    body = h + bytes([src, dst, seq & 0xFF, seq >> 8, ctype, cset, cid]) + payload
    c = crc16(body)
    return body + bytes([c & 0xFF, c >> 8])
