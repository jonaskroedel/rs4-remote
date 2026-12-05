"""Transports: how frames reach the gimbal. ``BleTransport`` = Bluetooth LE, ``SimulatedTransport`` = no hardware."""
from __future__ import annotations

import asyncio
import logging
import math
import struct
import time
from typing import Callable, Protocol

from . import config
from .errors import DeviceNotFound, NotConnected
from .protocol import DST_CAMERA, NEUTRAL, STICK_MAX, STICK_MIN, build_frame, parse_frame

log = logging.getLogger("rs4")

PREF_NOTIFY = "fff4"  # gimbal -> host
PREF_WRITE = "fff5"   # host -> gimbal (write without response)

NOT_FOUND_HELP = (
    "Gimbal not found. Check:\n"
    "  - wake the gimbal (tap the display / press a button); it sleeps after a few minutes\n"
    "  - macOS: System Settings > Bluetooth > (i) next to the gimbal > Disconnect\n"
    "  - quit the Ronin app and switch Bluetooth off on the phone (the gimbal accepts only one connection)\n"
    "  - no other script may still be connected\n"
    "  - first time: pair the gimbal (confirm on the gimbal and on the computer)"
)


class Transport(Protocol):
    """Minimal interface the ``Gimbal`` needs."""
    on_data: Callable[[bytes], None] | None
    disconnected: asyncio.Event
    address: str | None

    async def connect(self) -> None: ...
    async def write(self, data: bytes) -> None: ...
    async def close(self) -> None: ...


# --------------------------------------------------------------------------- Bluetooth
async def retrieve_known_macos(address: str):
    """macOS fallback: CoreBluetooth hands out already connected or known peripherals even without a scan.

    After pairing, macOS keeps the gimbal connected itself and it stops advertising, so scanning finds nothing.
    Uses bleak internals (CentralManagerDelegate, BLEDevice) - re-check after bleak updates.
    """
    try:
        from bleak.backends.corebluetooth.CentralManagerDelegate import CentralManagerDelegate
        from bleak.backends.device import BLEDevice
        from CoreBluetooth import CBUUID
        from Foundation import NSUUID
    except Exception as e:  # not macOS, or bleak internals differ
        log.debug("known-device fallback unavailable: %s", e)
        return None
    mgr = CentralManagerDelegate()
    await mgr.wait_until_ready()
    cm = mgr.central_manager
    peri = None
    for p in cm.retrieveConnectedPeripheralsWithServices_([CBUUID.UUIDWithString_("FFF0")]) or []:
        if p.identifier().UUIDString().upper() == address.upper():
            peri = p
            break
    if peri is None:
        known = cm.retrievePeripheralsWithIdentifiers_([NSUUID.alloc().initWithUUIDString_(address)]) or []
        if known:
            peri = known[0]
    if peri is None:
        return None
    return BLEDevice(peri.identifier().UUIDString(), peri.name(), (peri, mgr))


async def scan(timeout: float = 6.0):
    """Scan for BLE devices. Returns a list of ``(BLEDevice, AdvertisementData)`` sorted by signal strength."""
    from bleak import BleakScanner
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    return sorted(found.values(), key=lambda x: x[1].rssi, reverse=True)


class BleTransport:
    """Bluetooth LE transport (bleak).

    ``address`` is a BLE address, or on macOS a CoreBluetooth UUID that is valid for this Mac only.
    Without an address the last successful one is used (``~/.config/rs4``), else the first device whose name
    contains ``name`` is taken. A successful connection is remembered.
    """

    def __init__(self, address: str | None = None, name: str = "RS", scan_time: float = 6.0):
        self.address = address or config.known_address()
        self.name, self.scan_time = name, scan_time
        self.on_data: Callable[[bytes], None] | None = None
        self.disconnected = asyncio.Event()
        self._client = None
        self._write_char = None

    async def _find(self):
        from bleak import BleakScanner
        if self.address:
            log.info("looking for gimbal %s", self.address)
            dev = await BleakScanner.find_device_by_address(self.address, timeout=self.scan_time)
            if dev is None:
                dev = await retrieve_known_macos(self.address)
            if dev is None:
                raise DeviceNotFound(NOT_FOUND_HELP)
            return dev
        log.info("scanning for a device with %r in its name", self.name)
        devs = await BleakScanner.discover(timeout=self.scan_time)
        pat = self.name.lower()
        hits = [d for d in devs if d.name and pat in d.name.lower()]
        if not hits:
            seen = ", ".join(sorted({d.name for d in devs if d.name})) or "(no named devices)"
            raise DeviceNotFound(f"No device with {self.name!r} in its name. Seen: {seen}\n{NOT_FOUND_HELP}")
        if len(hits) > 1:
            log.warning("several matches, using the first: %s", [d.name for d in hits])
        return hits[0]

    async def connect(self) -> None:
        from bleak import BleakClient
        dev = await self._find()
        self.disconnected = asyncio.Event()
        client = BleakClient(dev, disconnected_callback=lambda _c: self.disconnected.set())
        await client.connect()
        notify = write = None
        for svc in client.services:
            for ch in svc.characteristics:
                props = set(ch.properties)
                if "notify" in props and (notify is None or PREF_NOTIFY in ch.uuid.lower()):
                    notify = ch
                if props & {"write", "write-without-response"} and (write is None or PREF_WRITE in ch.uuid.lower()):
                    write = ch
        if not notify or not write:
            await client.disconnect()
            raise DeviceNotFound("Connected, but the notify/write characteristics were not found "
                                 "(is this really an RS4 mini?).")
        await client.start_notify(notify, lambda _c, data: self.on_data and self.on_data(bytes(data)))
        self._client, self._write_char = client, write
        self.address = dev.address
        config.save(address=dev.address, name=dev.name)
        log.info("connected to %s (%s)", dev.name, dev.address)

    async def write(self, data: bytes) -> None:
        if self._client is None or not self._client.is_connected:
            raise NotConnected("gimbal is not connected")
        await self._client.write_gatt_char(self._write_char, data, response=False)

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001 - closing must never raise
                pass


# --------------------------------------------------------------------------- simulator
class SimulatedTransport:
    """A fake gimbal for development without hardware.

    Speaks the same frames: integrates the stick stream into an attitude (about 32 deg/s at full stick, like the
    capture), follows absolute moves, answers actions with ``00`` and reports attitude (1 Hz by default) and
    camera status. Useful for the web UI, tests and trying out the SDK.
    """

    PAN_RATE_DPS = 32.0

    def __init__(self, telemetry_hz: float = 1.0, start=(0.0, 0.0, 0.0)):
        self.address = "simulator"
        self.on_data: Callable[[bytes], None] | None = None
        self.disconnected = asyncio.Event()
        self.telemetry_period = 1.0 / telemetry_hz
        self.pan, self.tilt, self.roll = start
        self.sticks = (NEUTRAL, NEUTRAL, NEUTRAL)
        self.recording = False
        self.push = False
        self.writes: list = []  # parsed frames received, handy for tests
        self._move = None       # (t0, duration, from, to)
        self._task: asyncio.Task | None = None
        self._seq = 0x4000

    async def connect(self) -> None:
        self.disconnected = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def _emit(self, src: int, cset: int, cid: int, payload: bytes, ctype: int = 0x00) -> None:
        self._seq = (self._seq + 1) & 0xFFFF
        if self.on_data:
            self.on_data(build_frame(src, 0x02, self._seq, ctype, cset, cid, payload))

    def _telemetry(self) -> None:
        payload = struct.pack("<3h", 1800 - round(self.tilt * 10), round(self.roll * 10), round(self.pan * 10))
        self._emit(0x04, 0x04, 0x05, payload + bytes(14))
        cam = bytearray(56)
        cam[12] = 2 if self.recording else 0
        self._emit(DST_CAMERA, 0x1C, 0x01, bytes(cam))

    async def _run(self) -> None:
        last, next_tel = time.monotonic(), 0.0
        while True:
            await asyncio.sleep(1 / 30)
            now = time.monotonic()
            dt, last = now - last, now
            if self._move:
                t0, dur, a, b = self._move
                f = min(1.0, (now - t0) / dur)
                f = 0.5 - 0.5 * math.cos(math.pi * f)
                self.pan, self.tilt, self.roll = (x + (y - x) * f for x, y in zip(a, b))
                if now - t0 >= dur:
                    self._move = None
            else:
                def rate(v):
                    span = (STICK_MAX - NEUTRAL) if v >= NEUTRAL else (NEUTRAL - STICK_MIN)
                    return (v - NEUTRAL) / span * self.PAN_RATE_DPS
                t, r, p = self.sticks
                self.tilt = max(-60.0, min(60.0, self.tilt + rate(t) * dt))
                self.roll = max(-30.0, min(30.0, self.roll + rate(r) * dt))
                self.pan = (self.pan + rate(p) * dt + 180) % 360 - 180
            if now >= next_tel:
                self._telemetry()
                next_tel = now + self.telemetry_period

    async def write(self, data: bytes) -> None:
        f = parse_frame(bytes(data))
        if f is None:
            return
        self.writes.append(f)
        key = (f.cset, f.cid)
        if key == (0x04, 0x01) and len(f.payload) >= 6:
            self.sticks = struct.unpack_from("<3H", f.payload, 0)
            if self._move and any(abs(s - NEUTRAL) > 20 for s in self.sticks):
                self._move = None
            return
        reply = b"\x00"
        if key == (0x04, 0x14) and len(f.payload) >= 8:
            yaw, roll, pitch, _ctrl, tenths = struct.unpack_from("<hhhBB", f.payload, 0)
            self._move = (time.monotonic(), max(0.1, tenths / 10.0), (self.pan, self.tilt, self.roll),
                          (yaw / 10.0, pitch / 10.0, roll / 10.0))
        elif key == (0x04, 0x4C):
            self._move = (time.monotonic(), 1.5, (self.pan, self.tilt, self.roll), (0.0, 0.0, 0.0))
        elif key == (0x1C, 0xA2) and f.payload[:1] in (b"\x03", b"\x04"):
            self.recording = f.payload[0] == 3
        elif key == (0x04, 0x0F):
            self.push = f.payload[-1:] == b"\x01" if f.payload[:1] == b"\x14" else self.push
        if f.ctype & 0x40:
            self._emit(f.dst, f.cset, f.cid, reply, ctype=0x80)
