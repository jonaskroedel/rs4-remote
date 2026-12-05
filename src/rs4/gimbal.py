"""High-level gimbal API.

Async usage::

    import asyncio, rs4

    async def main():
        async with rs4.Gimbal() as g:          # finds the gimbal, remembers it for next time
            await g.goto(pan=45, tilt=10)      # absolute move, waits until it arrived
            await g.move(pan=0.2, seconds=1)   # drive with the virtual stick
            await g.photo()
    asyncio.run(main())

Blocking usage (scripts, notebooks)::

    with rs4.SyncGimbal() as g:
        g.goto(pan=45)

No hardware? ``rs4.Gimbal(simulate=True)`` talks to a built-in fake gimbal.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from typing import Callable

from . import protocol as P
from .errors import AttitudeUnavailable, NotConnected
from .protocol import Attitude, CameraStatus, FrameBuffer
from .transport import BleTransport, SimulatedTransport, Transport

log = logging.getLogger("rs4")

DEADMAN_S = 0.5       # a velocity set with set_velocity() expires after this long unless refreshed
SLEW_PER_TICK = 0.4   # max change per frame (soft ramp, like the app)
NEUTRAL_TAIL = 5      # neutral frames sent after standing still (like the app)
DEFAULT_MAX_SPEED = 0.5


class Gimbal:
    """Connection to one gimbal.

    Args:
        address: BLE address (macOS: CoreBluetooth UUID). Default: the last one that worked, else scan by ``name``.
        name: part of the device name to look for when scanning.
        max_speed: upper limit for stick speed (0.05 ... 1.0). Default 0.5; higher only deliberately.
        simulate: use the built-in simulator instead of Bluetooth.
        transport: custom transport (advanced, mostly for tests).
        hz: stick frames per second (default 15 like the app).
    """

    def __init__(self, address: str | None = None, *, name: str = "RS", scan_time: float = 6.0,
                 max_speed: float = DEFAULT_MAX_SPEED, simulate: bool = False, transport: Transport | None = None,
                 hz: float = P.STICK_HZ):
        if transport is None:
            transport = SimulatedTransport() if simulate else BleTransport(address, name, scan_time)
        self.transport = transport
        self.max_speed = min(1.0, max(0.05, max_speed))
        self.hz = hz
        self.attitude: Attitude | None = None
        self.attitude_age: float | None = None   # time.monotonic() of the last attitude packet
        self.attitude_count = 0                  # increments with every attitude packet
        self.camera: CameraStatus | None = None
        self.tx = self.rx = 0
        self.last_sticks = (P.NEUTRAL,) * 3      # (tilt, roll, pan) channel values last sent
        self._cmd = dict.fromkeys(P.AXES, 0.0)   # requested velocity per axis, -1..+1
        self._cur = dict.fromkeys(P.AXES, 0.0)   # ramped velocity
        self._cmd_time = 0.0
        self._seq = 0x0100
        self._fb = FrameBuffer()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._listeners: list[Callable[[P.Frame], None]] = []
        self.connected = False

    # ------------------------------------------------------------------ lifecycle
    @property
    def disconnected(self) -> asyncio.Event:
        return self.transport.disconnected

    @property
    def address(self) -> str | None:
        return self.transport.address

    async def connect(self) -> "Gimbal":
        self.transport.on_data = self._on_data
        await self.transport.connect()
        self.connected = True
        self._neutralize()
        self._task = asyncio.create_task(self._drive())
        return self

    async def close(self) -> None:
        """Stop moving, send neutral and disconnect. Safe to call twice."""
        if not self.connected and self._task is None:
            return
        self.connected = False
        self._neutralize()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        try:
            for _ in range(NEUTRAL_TAIL):
                await self._send(P.stick_frame(self._next_seq()))
                await asyncio.sleep(1.0 / self.hz)
        except Exception:  # noqa: BLE001 - link may already be gone
            pass
        await self.transport.close()

    async def __aenter__(self) -> "Gimbal":
        return await self.connect()

    async def __aexit__(self, *exc) -> None:
        await self.close()

    # ------------------------------------------------------------------ plumbing
    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFFFF
        return self._seq

    async def _send(self, frame: bytes) -> None:
        async with self._lock:
            await self.transport.write(frame)

    def _on_data(self, data: bytes) -> None:
        self.rx += 1
        for f in self._fb.feed(data):
            a = P.decode_attitude(f)
            if a is not None:
                self.attitude, self.attitude_age = a, time.monotonic()
                self.attitude_count += 1
            c = P.decode_camera_status(f)
            if c is not None:
                self.camera = c
            for cb in list(self._listeners):
                try:
                    cb(f)
                except Exception:  # noqa: BLE001 - a bad listener must not break the link
                    log.exception("frame listener failed")

    def add_frame_listener(self, cb: Callable[["P.Frame"], None]) -> None:
        """Call ``cb(frame)`` for every valid frame the gimbal sends (for exploring the protocol)."""
        self._listeners.append(cb)

    def _require(self) -> None:
        if not self.connected:
            raise NotConnected("gimbal is not connected")

    def _neutralize(self) -> None:
        for a in P.AXES:
            self._cmd[a] = self._cur[a] = 0.0

    async def _drive(self) -> None:
        """Sends the stick stream while an axis is moving, plus a neutral tail afterwards."""
        period, tail, nxt = 1.0 / self.hz, 0, time.monotonic()
        try:
            while True:
                stale = time.monotonic() - self._cmd_time > DEADMAN_S
                for a in P.AXES:
                    d = (0.0 if stale else self._cmd[a]) - self._cur[a]
                    self._cur[a] += max(-SLEW_PER_TICK, min(SLEW_PER_TICK, d))
                    if abs(self._cur[a]) < 1e-3:
                        self._cur[a] = 0.0
                moving = any(self._cur.values())
                if moving:
                    tail = NEUTRAL_TAIL
                if moving or tail > 0:
                    if not moving:
                        tail -= 1
                    ch0, ch1, ch2 = (P.to_stick(self._cur[a]) for a in ("tilt", "roll", "pan"))
                    self.last_sticks = (P.clamp_stick(ch0), P.clamp_stick(ch1), P.clamp_stick(ch2))
                    await self._send(P.stick_frame(self._next_seq(), ch0, ch1, ch2))
                    self.tx += 1
                nxt += period
                await asyncio.sleep(max(0.0, nxt - time.monotonic()))
                if nxt < time.monotonic() - 1:  # do not catch up after a stall
                    nxt = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - link lost
            log.warning("send failed: %s", e)
            self.connected = False
            self.transport.disconnected.set()

    # ------------------------------------------------------------------ moving with the stick
    def set_velocity(self, pan: float = 0.0, tilt: float = 0.0, roll: float = 0.0) -> None:
        """Set the wanted velocity per axis (-1..+1, limited to ``max_speed``).

        Deadman: the gimbal stops after 0.5 s unless you call this again - so call it continuously
        (e.g. at 10 to 30 Hz) while you want to move. Directions: pan right +, tilt up +, roll right +.
        """
        self._require()
        for a, v in (("pan", pan), ("tilt", tilt), ("roll", roll)):
            v = float(v)
            if v != v:
                v = 0.0
            self._cmd[a] = max(-self.max_speed, min(self.max_speed, v))
        self._cmd_time = time.monotonic()

    def stop(self) -> None:
        """Stop all stick movement immediately (the ramp still applies for one frame)."""
        self._neutralize()
        self._cmd_time = time.monotonic()

    async def move(self, pan: float = 0.0, tilt: float = 0.0, roll: float = 0.0, seconds: float = 1.0) -> None:
        """Drive with the given velocities (-1..+1) for ``seconds``, then stop. Always ends in neutral."""
        try:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                self.set_velocity(pan, tilt, roll)
                await asyncio.sleep(0.05)
        finally:
            self.stop()
            await asyncio.sleep(NEUTRAL_TAIL / self.hz)

    # ------------------------------------------------------------------ absolute moves
    async def wait_attitude(self, timeout: float = 3.0) -> Attitude:
        """Wait for the first attitude report (the gimbal sends one per second)."""
        end = time.monotonic() + timeout
        while self.attitude is None:
            if time.monotonic() > end:
                raise AttitudeUnavailable("no attitude report received yet")
            await asyncio.sleep(0.05)
        return self.attitude

    async def goto(self, pan: float | None = None, tilt: float | None = None, roll: float | None = None,
                   duration: float = 2.0, wait: bool = True) -> None:
        """Move to an absolute position (degrees). Axes left out stay where they are.

        Limits: pan +-180, tilt +-60, roll +-30, duration 1 to 10 s (values are clamped).
        Verified for pan and tilt; the gimbal does not follow roll in this command.
        With ``wait`` the call returns after ``duration`` plus a short settle time.
        """
        self._require()
        if not any(v is not None for v in (pan, tilt, roll)):
            raise ValueError("give at least one of pan, tilt, roll")
        if pan is None or tilt is None or roll is None:
            cur = await self.wait_attitude()
            pan = cur.pan if pan is None else pan
            tilt = cur.tilt if tilt is None else tilt
            roll = cur.roll if roll is None else roll
        self.stop()  # a running stick stream would fight the move
        await asyncio.sleep(1.0 / self.hz)
        await self._send(P.goto_frame(self._next_seq(), pan, tilt, roll, duration))
        if wait:
            await asyncio.sleep(max(P.GOTO_MIN_S, min(P.GOTO_MAX_S, duration)) + 0.5)

    # ------------------------------------------------------------------ actions
    async def action(self, name: str) -> None:
        """Send a named action, see ``rs4.ACTIONS``."""
        self._require()
        for frame in P.action_frames(name, self._next_seq):
            await self._send(frame)

    async def center(self) -> None:
        """Re-center the gimbal."""
        await self.action("center")

    async def start_recording(self) -> None:
        """Start video recording. The camera must already be in video mode (switch it on the camera itself)."""
        await self.action("video-start")

    async def stop_recording(self) -> None:
        await self.action("video-stop")

    async def photo(self) -> None:
        """Trigger the shutter. The camera must already be in photo mode."""
        await self.action("photo")

    async def push_mode(self, on: bool) -> None:
        """Push mode: the axes follow your hand."""
        await self.action("push-on" if on else "push-off")


class SyncGimbal:
    """Blocking wrapper around ``Gimbal`` for scripts and notebooks. Same methods, no ``await``."""

    def __init__(self, *args, **kwargs):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="rs4-loop", daemon=True)
        self._thread.start()
        self._gimbal = self._call(self._make, args, kwargs)

    @staticmethod
    async def _make(args, kwargs) -> Gimbal:
        return Gimbal(*args, **kwargs)

    def _call(self, fn, *args):
        return asyncio.run_coroutine_threadsafe(fn(*args), self._loop).result()

    def __getattr__(self, name):
        attr = getattr(self._gimbal, name)
        if inspect.iscoroutinefunction(attr):
            return lambda *a, **k: asyncio.run_coroutine_threadsafe(attr(*a, **k), self._loop).result()
        if callable(attr):
            async def call(*a, **k):
                return attr(*a, **k)
            return lambda *a, **k: asyncio.run_coroutine_threadsafe(call(*a, **k), self._loop).result()
        return attr

    def connect(self) -> "SyncGimbal":
        self._call(self._gimbal.connect)
        return self

    def close(self) -> None:
        try:
            self._call(self._gimbal.close)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=2)

    def __enter__(self) -> "SyncGimbal":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()
