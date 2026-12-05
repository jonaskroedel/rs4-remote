"""Protocol layer: DUML frames, stick stream, absolute moves, actions and telemetry.

Pure functions and data classes, no I/O, no Bluetooth. Everything here was reconstructed from Bluetooth
captures of the Ronin app (iPhone <-> RS4 mini); see ``docs/PROTOCOL.md`` for what is verified and what is
hypothesis.

Frame layout (DUML)::

    55 | LEN | 04|(LEN>>8) | CRC8 | SRC | DST | SEQ_L SEQ_H | TYPE | CSET | CID | PAYLOAD... | CRC16_L CRC16_H
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Callable, Iterable

from .errors import ProtocolError

# --------------------------------------------------------------------------- constants
NEUTRAL, STICK_MIN, STICK_MAX = 1024, 364, 1684   # stick channel values (same convention as DJI remotes)
STICK_HZ = 15.0                                   # the app sends the stick stream at about 15 Hz

SRC_STICKS = 0x00   # source byte of the stick stream
SRC_APP = 0x02      # source byte of commands the app sends
DST_GIMBAL = 0x04   # gimbal controller
DST_CAMERA = 0xE4   # camera control module (shutter, recording)

# Absolute moves: limits applied by this SDK (protection, not device limits).
GOTO_LIMITS = {"pan": (-180.0, 180.0), "tilt": (-60.0, 60.0), "roll": (-30.0, 30.0)}
GOTO_MIN_S, GOTO_MAX_S = 1.0, 10.0
GOTO_CTRL = 0x05  # always 0x05 in the capture; meaning unknown (flags?)

AXES = ("pan", "tilt", "roll")


# --------------------------------------------------------------------------- CRC and frames
def _crc(data: bytes, init: int, poly: int) -> int:
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ poly if crc & 1 else crc >> 1
    return crc


def crc8(data: bytes) -> int:
    """CRC8 over the first three frame bytes: init 0x77, reflected polynomial 0x8C (0x31 reflected)."""
    return _crc(data, 0x77, 0x8C)


def crc16(data: bytes) -> int:
    """CRC16 over everything before the CRC bytes: init 0x3692, reflected polynomial 0x8408 (0x1021 reflected)."""
    return _crc(data, 0x3692, 0x8408)


def build_frame(src: int, dst: int, seq: int, ctype: int, cset: int, cid: int, payload: bytes = b"") -> bytes:
    """Build one DUML frame."""
    n = 13 + len(payload)
    if n > 0x3FF:
        raise ProtocolError("payload too long")
    head = bytes([0x55, n & 0xFF, 0x04 | (n >> 8)])
    head += bytes([crc8(head)])
    body = head + bytes([src, dst, seq & 0xFF, (seq >> 8) & 0xFF, ctype, cset, cid]) + payload
    c = crc16(body)
    return body + bytes([c & 0xFF, c >> 8])


@dataclass(frozen=True)
class Frame:
    """A parsed DUML frame."""
    src: int
    dst: int
    seq: int
    ctype: int
    cset: int
    cid: int
    payload: bytes
    raw: bytes

    def __str__(self) -> str:
        return (f"Frame(src=0x{self.src:02x} dst=0x{self.dst:02x} seq={self.seq} type=0x{self.ctype:02x} "
                f"cmd=0x{self.cset:02x}/0x{self.cid:02x} payload={self.payload.hex(' ')})")


def parse_frame(data: bytes) -> Frame | None:
    """Parse and validate one complete frame. Returns None if length or a CRC is wrong."""
    if len(data) < 13 or data[0] != 0x55:
        return None
    n = data[1] | ((data[2] & 0x03) << 8)
    if n != len(data) or crc8(data[:3]) != data[3] or crc16(data[:-2]) != (data[-2] | (data[-1] << 8)):
        return None
    return Frame(src=data[4], dst=data[5], seq=data[6] | (data[7] << 8), ctype=data[8], cset=data[9],
                 cid=data[10], payload=bytes(data[11:-2]), raw=bytes(data))


class FrameBuffer:
    """Reassembles frames from notification chunks (frames may be split or concatenated)."""

    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self.buf += data
        out: list[Frame] = []
        while True:
            i = self.buf.find(0x55)
            if i < 0:
                self.buf.clear()
                break
            if i:
                del self.buf[:i]
            if len(self.buf) < 4:
                break
            n = self.buf[1] | ((self.buf[2] & 0x03) << 8)
            if n < 13 or n > 512:
                del self.buf[0]
                continue
            if len(self.buf) < n:
                break
            frame = parse_frame(bytes(self.buf[:n]))
            if frame is not None:
                out.append(frame)
                del self.buf[:n]
            else:
                del self.buf[0]
        return out


# --------------------------------------------------------------------------- stick stream
def clamp_stick(v: float) -> int:
    return max(STICK_MIN, min(STICK_MAX, int(v)))


def to_stick(v: float) -> float:
    """Map a normalized axis value (-1..+1) to a stick channel value (364..1684, neutral 1024)."""
    span = (STICK_MAX - NEUTRAL) if v >= 0 else (NEUTRAL - STICK_MIN)
    return NEUTRAL + v * span


def stick_frame(seq: int, ch0: float = NEUTRAL, ch1: float = NEUTRAL, ch2: float = NEUTRAL) -> bytes:
    """Stick stream frame (``cmd 0x04/0x01``, no reply). ch0 = tilt, ch1 = roll, ch2 = pan.

    Directions: pan right > 1024, tilt up > 1024, roll right > 1024.
    """
    payload = struct.pack("<HHHHB", clamp_stick(ch0), clamp_stick(ch1), clamp_stick(ch2), 0, 0x02)
    return build_frame(SRC_STICKS, DST_GIMBAL, seq, 0x00, 0x04, 0x01, payload)


def keepalive_frame(seq: int) -> bytes:
    """Recurring empty query of the app to module 0xE5 (``cmd 0x00/0x0E``). Not needed to move the gimbal."""
    return build_frame(SRC_APP, 0xE5, seq, 0x40, 0x00, 0x0E)


# --------------------------------------------------------------------------- absolute moves
def goto_frame(seq: int, pan: float, tilt: float, roll: float, duration: float = 2.0) -> bytes:
    """Absolute move (``cmd 0x04/0x14``). Angles in degrees, limited to ``GOTO_LIMITS``; duration 1 to 10 s.

    Payload ``<yaw:i16 roll:i16 pitch:i16 ctrl:u8 time:u8>`` in 0.1 degree / 0.1 s. Verified on the device for
    pan and tilt; the gimbal does not move roll for this command.
    """
    def lim(name: str, v: float) -> float:
        lo, hi = GOTO_LIMITS[name]
        return max(lo, min(hi, float(v)))
    t = max(GOTO_MIN_S, min(GOTO_MAX_S, float(duration)))
    payload = struct.pack("<hhhBB", round(lim("pan", pan) * 10), round(lim("roll", roll) * 10),
                          round(lim("tilt", tilt) * 10), GOTO_CTRL, round(t * 10))
    return build_frame(SRC_APP, DST_GIMBAL, seq, 0x40, 0x04, 0x14, payload)


# --------------------------------------------------------------------------- actions
@dataclass(frozen=True)
class Step:
    """One command of an action: destination module, command set, command id, payload."""
    dst: int
    cset: int
    cid: int
    payload: bytes


@dataclass(frozen=True)
class Action:
    name: str
    steps: tuple[Step, ...]
    description: str


def _push(values: Iterable[tuple[int, int]]) -> tuple[Step, ...]:
    return tuple(Step(DST_GIMBAL, 0x04, 0x0F, bytes([key, 1, val])) for key, val in values)


#: Commands the app sends (source 0x02, type 0x40, the gimbal replies with payload 00).
ACTIONS: dict[str, Action] = {a.name: a for a in (
    Action("center", (Step(DST_GIMBAL, 0x04, 0x4C, b"\xfe\x01"),), "Re-center the gimbal"),
    Action("video-start", (Step(DST_CAMERA, 0x1C, 0xA2, b"\x03\x00"),), "Start video (camera must be in video mode)"),
    Action("video-stop", (Step(DST_CAMERA, 0x1C, 0xA2, b"\x04\x00"),), "Stop video recording"),
    Action("photo", (Step(DST_CAMERA, 0x1C, 0xA2, b"\x01\x00"),), "Take a photo (camera must be in photo mode)"),
    # Push mode: axes follow your hand. Key to axis mapping unknown (guess: 0x14 pan, 0x15 tilt, 0x16 roll).
    Action("push-off", _push([(0x14, 0), (0x15, 0), (0x16, 0)]), "Push mode off"),
    Action("push-on", _push([(0x14, 1), (0x15, 1), (0x16, 0)]), "Push mode on (axes follow the hand)"),
)}


def action_frames(name: str, next_seq: Callable[[], int]) -> list[bytes]:
    """All frames of an action in sending order."""
    try:
        action = ACTIONS[name]
    except KeyError:
        raise ProtocolError(f"unknown action {name!r}, known: {', '.join(ACTIONS)}") from None
    return [build_frame(SRC_APP, s.dst, next_seq(), 0x40, s.cset, s.cid, s.payload) for s in action.steps]


# --------------------------------------------------------------------------- telemetry
@dataclass(frozen=True)
class Attitude:
    """Gimbal attitude in degrees. Tilt: up is positive; pan: right is positive."""
    pan: float
    tilt: float
    roll: float

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.pan, self.tilt, self.roll)


@dataclass(frozen=True)
class CameraStatus:
    """Camera status reported by the gimbal (``cmd 0x1C/0x01``)."""
    recording: bool   # verified: payload byte 12 is 2 while recording, 0 otherwise
    raw_recording: int
    mode_field: int   # payload bytes 23/24; changes between photo and video mode (hypothesis: camera mode)


def wrap10(v: int) -> int:
    """Normalize to -1800 .. +1799 (units of 0.1 degree)."""
    return (int(v) + 1800) % 3600 - 1800


def attitude_from_raw(w0: int, w1: int, w2: int) -> Attitude:
    """Raw telemetry words (0.1 degree) to an attitude: w2 = pan, w1 = roll, w0 = 1800 - pitch (modulo 3600)."""
    return Attitude(pan=w2 / 10.0, tilt=wrap10(1800 - w0) / 10.0, roll=w1 / 10.0)


def decode_attitude(frame: Frame) -> Attitude | None:
    """Attitude telemetry (``cmd 0x04/0x05``, about 1 Hz): first three int16 of the payload."""
    if frame.cset == 0x04 and frame.cid == 0x05 and len(frame.payload) >= 6:
        return attitude_from_raw(*struct.unpack_from("<3h", frame.payload, 0))
    return None


def decode_camera_status(frame: Frame) -> CameraStatus | None:
    """Camera status (``cmd 0x1C/0x01`` from module 0xE4, 56 byte payload)."""
    p = frame.payload
    if frame.src == DST_CAMERA and frame.cset == 0x1C and frame.cid == 0x01 and len(p) >= 25:
        return CameraStatus(recording=p[12] == 2, raw_recording=p[12], mode_field=p[23] | (p[24] << 8))
    return None
