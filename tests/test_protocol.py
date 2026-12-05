import struct

import pytest

from rs4 import protocol as P
from rs4.errors import ProtocolError

GOLDEN_STICK = bytes.fromhex("55160 4fc00 04f70000 04010004 00045404 00000 2c78a".replace(" ", ""))  # from the capture
GOLDEN_KEEPALIVE = bytes.fromhex("550d0433 02e52c00 40000e64 9d".replace(" ", ""))


def test_golden_frames():
    assert P.stick_frame(247, 1024, 1024, 0x0454) == GOLDEN_STICK
    assert P.keepalive_frame(0x2C) == GOLDEN_KEEPALIVE


def test_parse_roundtrip():
    f = P.parse_frame(GOLDEN_STICK)
    assert (f.src, f.dst, f.seq, f.cset, f.cid) == (0x00, 0x04, 247, 0x04, 0x01)
    assert f.payload == struct.pack("<HHHHB", 1024, 1024, 0x0454, 0, 2)
    assert P.build_frame(f.src, f.dst, f.seq, f.ctype, f.cset, f.cid, f.payload) == GOLDEN_STICK


def test_parse_rejects_corruption():
    bad = bytearray(GOLDEN_STICK)
    bad[-3] ^= 1
    assert P.parse_frame(bytes(bad)) is None
    assert P.parse_frame(GOLDEN_STICK[:-1]) is None


def test_framebuffer_chunks_and_concatenation():
    fb = P.FrameBuffer()
    data = GOLDEN_STICK + GOLDEN_KEEPALIVE
    out = []
    for i in range(0, len(data), 7):
        out += fb.feed(data[i:i + 7])
    assert [f.raw for f in out] == [GOLDEN_STICK, GOLDEN_KEEPALIVE]


def test_framebuffer_resyncs_after_garbage():
    fb = P.FrameBuffer()
    out = fb.feed(b"\x00\x01\x02" + GOLDEN_STICK)
    assert [f.raw for f in out] == [GOLDEN_STICK]


@pytest.mark.parametrize("v,expected", [(0, 1024), (1, 1684), (-1, 364), (0.5, 1354)])
def test_to_stick(v, expected):
    assert round(P.to_stick(v)) == expected


def test_stick_clamped():
    f = P.parse_frame(P.stick_frame(1, 0, 99999, 1024))
    assert struct.unpack_from("<3H", f.payload) == (364, 1684, 1024)


def test_goto_frame_limits_and_layout():
    f = P.parse_frame(P.goto_frame(1, pan=500, tilt=-500, roll=0, duration=99))
    yaw, roll, pitch, ctrl, t = struct.unpack("<hhhBB", f.payload)
    assert (yaw, roll, pitch, ctrl, t) == (1800, 0, -600, 0x05, 100)
    assert (f.cset, f.cid, f.ctype, f.dst) == (0x04, 0x14, 0x40, 0x04)


def test_actions_match_capture():
    seq = iter(range(1, 100))
    frames = [P.parse_frame(x) for x in P.action_frames("video-start", lambda: next(seq))]
    assert [(f.dst, f.cset, f.cid, f.payload) for f in frames] == [(0xE4, 0x1C, 0xA2, b"\x03\x00")]
    on = [P.parse_frame(x).payload for x in P.action_frames("push-on", lambda: 1)]
    assert on == [b"\x14\x01\x01", b"\x15\x01\x01", b"\x16\x01\x00"]
    with pytest.raises(ProtocolError):
        P.action_frames("nope", lambda: 1)


def test_attitude_decoding():
    # from the capture: goto pan -127.5 / pitch +56.3 -> raw w2=-1275, w0=1800-563
    att = P.attitude_from_raw(1800 - 563, 0, -1275)
    assert att.as_tuple() == (-127.5, 56.3, 0.0)
    f = P.parse_frame(P.build_frame(4, 2, 1, 0, 4, 5, struct.pack("<3h", 1237, 0, -1275) + bytes(14)))
    assert P.decode_attitude(f) == att
