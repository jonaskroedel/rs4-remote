"""Command line: ``rs4 <command>``. Run ``rs4 --help``."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from . import __version__, config
from . import protocol as P
from .errors import Rs4Error
from .gimbal import Gimbal

SPEED_CAP = 0.5


def _gimbal(a) -> Gimbal:
    return Gimbal(a.address, name=a.name, scan_time=a.scan_time, simulate=a.simulate)


async def _scan(a) -> None:
    from .transport import scan
    print(f"{'RSSI':>5}  {'Name':<28} {'Manufacturer':<13} Address / services")
    for dev, adv in await scan(a.scan_time):
        mids = ",".join(f"0x{m:04X}" for m in adv.manufacturer_data) or "-"
        # 0x08AA: Bluetooth SIG company id of DJI (from memory, verify)
        mark = "  <-- DJI?" if 0x08AA in adv.manufacturer_data else ""
        name = adv.local_name or dev.name or "(no name)"
        print(f"{adv.rssi:>5}  {name:<28} {mids:<13} {dev.address}{mark}")


async def _axis(a) -> None:
    speed = max(-1.0, min(1.0, a.speed))
    async with _gimbal(a) as g:
        print(f"{a.cmd} speed={speed:+.2f} for {a.seconds} s")
        await g.move(**{a.cmd: speed}, seconds=a.seconds)
        print("Back to neutral.")


async def _goto(a) -> None:
    if all(v is None for v in (a.pan_deg, a.tilt_deg, a.roll_deg)):
        sys.exit("goto: give at least one axis (--pan-deg, --tilt-deg, --roll-deg)")
    async with _gimbal(a) as g:
        print(f"Moving in {a.time:g} s (limits apply) ...")
        await g.goto(a.pan_deg, a.tilt_deg, a.roll_deg, a.time)
        if g.attitude:
            print("Now at pan %.1f, tilt %.1f, roll %.1f" % g.attitude.as_tuple())


async def _action(a) -> None:
    async with _gimbal(a) as g:
        await g.action(a.cmd)
        await asyncio.sleep(1.0)
        print(f"{a.cmd} sent.")


async def _status(a) -> None:
    async with _gimbal(a) as g:
        att = await g.wait_attitude(5.0)
        print("Address: %s\nAttitude: pan %.1f, tilt %.1f, roll %.1f" % ((g.address,) + att.as_tuple()))
        await asyncio.sleep(1.2)
        if g.camera:
            print("Recording:", "yes" if g.camera.recording else "no")


async def _listen(a) -> None:
    async with _gimbal(a) as g:
        g.add_frame_listener(lambda f: print(f))
        print(f"Listening for {a.seconds:g} s ...")
        await asyncio.sleep(a.seconds)


def selftest() -> int:
    """Check frame building and parsing against bytes taken from the captures (no Bluetooth)."""
    from .protocol import FrameBuffer, build_frame, decode_attitude, keepalive_frame, parse_frame, stick_frame
    frame = stick_frame(247, 1024, 1024, 0x0454)
    want = bytes.fromhex("55160 4fc00 04f70000 04010004 00045404 00000 2c78a".replace(" ", ""))
    ok = frame == want
    print("stick frame :", "OK" if ok else f"FAIL {frame.hex()} != {want.hex()}")
    ka = keepalive_frame(0x2C)
    ok2 = ka == bytes.fromhex("550d0433 02e52c00 40000e64 9d".replace(" ", ""))
    print("keepalive   :", "OK" if ok2 else f"FAIL {ka.hex()}")
    fb = FrameBuffer()
    tel = build_frame(0x04, 0x02, 1, 0x00, 0x04, 0x05, bytes.fromhex("e8030000 00000000") + bytes(12))
    got = []
    for chunk in (tel[:5], tel[5:]):
        got += fb.feed(chunk)
    att = decode_attitude(got[0]) if got else None
    ok3 = bool(got) and parse_frame(tel) is not None and att is not None
    print("receive path:", "OK" if ok3 else "FAIL", att)
    return 0 if ok and ok2 and ok3 else 1


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="rs4", description="Control a DJI RS4 mini gimbal over Bluetooth LE.")
    ap.add_argument("--version", action="version", version=f"rs4 {__version__}")
    sub = ap.add_subparsers(dest="cmd", metavar="command", required=True)

    def common(p, scan_only=False):
        p.add_argument("--address", help="BLE address / macOS UUID (default: last successful, else scan by name)")
        p.add_argument("--name", default="RS", help="part of the device name when scanning (default: RS)")
        p.add_argument("--scan-time", type=float, default=6.0)
        if not scan_only:
            p.add_argument("--simulate", action="store_true", help="use the built-in simulator, no hardware")
        p.add_argument("-v", "--verbose", action="store_true")

    common(sub.add_parser("scan", help="list Bluetooth devices"), scan_only=True)
    p = sub.add_parser("web", help="start the web UI")
    common(p)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--max-speed", type=float, default=SPEED_CAP, help="limit per axis, 0.05 to 1.0 (default 0.5)")
    p.add_argument("--dev", action="store_true", help="live reload of the frontend files")
    p.add_argument("--open", action="store_true", help="open the browser")
    for axis in P.AXES:
        p = sub.add_parser(axis, help=f"drive {axis} with the virtual stick")
        common(p)
        p.add_argument("speed", type=float, help="-1.0 to +1.0 (pan right +, tilt up +, roll right +); start small")
        p.add_argument("--seconds", type=float, default=2.0)
    p = sub.add_parser("goto", help="move to an absolute position")
    common(p)
    for ax in P.AXES:
        p.add_argument(f"--{ax}-deg", type=float)
    p.add_argument("--time", type=float, default=2.0, help="duration in s (1 to 10)")
    for name, act in P.ACTIONS.items():
        common(sub.add_parser(name, help=act.description))
    common(sub.add_parser("status", help="connect and print the attitude"))
    p = sub.add_parser("listen", help="print all frames the gimbal sends")
    common(p)
    p.add_argument("--seconds", type=float, default=15.0)
    sub.add_parser("selftest", help="check frame building without Bluetooth")
    sub.add_parser("forget", help="forget the remembered gimbal address")

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if getattr(a, "verbose", False) else logging.WARNING, format="%(message)s")

    if a.cmd == "selftest":
        sys.exit(selftest())
    if a.cmd == "forget":
        config.save(address=None, name=None)
        print("Forgotten.")
        return
    if a.cmd in P.AXES and abs(a.speed) > SPEED_CAP:
        sys.exit(f"For safety at most +-{SPEED_CAP}. Start small.")
    if a.cmd == "web":
        from .server import serve
        if a.open:
            import threading
            import webbrowser
            threading.Timer(1.0, webbrowser.open, [f"http://localhost:{a.port}"]).start()
        serve(a.port, simulate=a.simulate, address=a.address, name=a.name, scan_time=a.scan_time,
              max_speed=a.max_speed, dev=a.dev)
        return
    handler = {"scan": _scan, "goto": _goto, "status": _status, "listen": _listen,
               **dict.fromkeys(P.AXES, _axis), **dict.fromkeys(P.ACTIONS, _action)}[a.cmd]
    try:
        asyncio.run(handler(a))
    except Rs4Error as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
