"""Web UI server: aiohttp + WebSocket on top of the SDK's ``Gimbal``.

One process holds the gimbal connection (reconnecting automatically); browsers send velocities over a WebSocket.

Safety:
  * Deadman, ramp, speed limit and neutral tail live in ``Gimbal`` (0.5 s without a message = stop).
  * Closing the browser tab sends neutral.
  * Listens on 127.0.0.1 only and checks the WebSocket Origin, so other web pages cannot control the gimbal.

Server -> browser: ``{"t":"state",...}`` (changed fields), ``{"t":"stats",...}`` (2 Hz), ``{"t":"reload","kind":...}``.
Browser -> server: ``{pan,tilt,roll}`` velocities, ``{"stop":true}``, ``{"action":name}``, ``{"goto":{...}}``.
"""
from __future__ import annotations

import asyncio
import json
import logging
from importlib import resources
from pathlib import Path
from urllib.parse import urlparse

from aiohttp import WSMsgType, web

from . import protocol as P
from .errors import Rs4Error
from .gimbal import Gimbal

log = logging.getLogger("rs4.server")
CTRL = web.AppKey("ctrl", object)
TASKS = web.AppKey("tasks", list)


def default_web_dir() -> Path:
    return Path(str(resources.files("rs4") / "web"))


class Control:
    """Connection supervisor plus the state the browsers see."""

    def __init__(self, gimbal_kwargs: dict, web_dir: Path):
        self.kwargs = gimbal_kwargs
        self.web_dir = web_dir
        self.gimbal: Gimbal | None = None
        self.status = "Starting ..."
        self.simulated = bool(gimbal_kwargs.get("simulate"))
        self.max_speed = Gimbal(**gimbal_kwargs).max_speed  # clamped value, for the UI
        self.last_action: str | None = None
        self.sockets: set[web.WebSocketResponse] = set()

    @property
    def connected(self) -> bool:
        return self.gimbal is not None and self.gimbal.connected

    # ---- commands from the browser
    def set_cmd(self, data: dict) -> None:
        if self.connected:
            self.gimbal.set_velocity(**{a: data.get(a, 0.0) if isinstance(data.get(a, 0.0), (int, float)) else 0.0
                                        for a in P.AXES})

    def stop(self) -> None:
        if self.gimbal:
            self.gimbal.stop()

    async def run_action(self, name: str) -> None:
        if name not in P.ACTIONS or not self.connected:
            return
        try:
            await self.gimbal.action(name)
            self.last_action = f"{name} sent"
        except Rs4Error as e:
            self.last_action = f"{name} failed: {e}"

    async def run_goto(self, d: dict) -> None:
        try:
            pan, tilt, roll, t = (float(d[k]) for k in ("pan", "tilt", "roll", "time"))
        except (KeyError, TypeError, ValueError):
            return
        if any(v != v for v in (pan, tilt, roll, t)) or not self.connected:
            return
        try:
            await self.gimbal.goto(pan, tilt, roll, t, wait=False)
            self.last_action = "moving to pan %.1f / tilt %.1f / roll %.1f in %.1f s" % (pan, tilt, roll, t)
        except Rs4Error as e:
            self.last_action = f"goto failed: {e}"

    # ---- supervisor
    async def ble_loop(self) -> None:
        while True:
            g = Gimbal(**self.kwargs)
            try:
                self.status = "Looking for gimbal ..."
                await g.connect()
                self.gimbal = g
                self.status = "Simulator" if self.simulated else "Connected"
                log.info("gimbal connected (%s)", g.address)
                await g.disconnected.wait()
                self.status = "Connection lost, retrying ..."
            except asyncio.CancelledError:
                await g.close()
                raise
            except Exception as e:  # noqa: BLE001 - keep retrying whatever happened
                first = str(e).splitlines()[0] if str(e) else type(e).__name__
                self.status = f"Gimbal not reachable ({first}) - retrying ..."
                log.warning("%s", self.status)
            finally:
                self.gimbal = None if self.gimbal is g else self.gimbal
                try:
                    await g.close()
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(2.0)

    # ---- state for the browsers: only changes, counters throttled
    def fast_state(self) -> dict:
        g = self.gimbal
        att = g.attitude if g else None
        cam = g.camera if g else None
        return {
            "connected": self.connected, "status": self.status, "max": self.max_speed, "dry": self.simulated,
            "last_action": self.last_action,
            "cam": {"rec": cam.raw_recording, "field": cam.mode_field} if cam else None,
            "att": list(att.as_tuple()) if att else None, "att_n": g.attitude_count if g else 0,
        }

    def stats(self) -> dict:
        g = self.gimbal
        return {"sticks": list(g.last_sticks) if g else [P.NEUTRAL] * 3, "tx": g.tx if g else 0, "rx": g.rx if g else 0}

    async def broadcast(self, msg: dict) -> None:
        text = json.dumps(msg)
        socks = list(self.sockets)
        results = await asyncio.gather(*(ws.send_str(text) for ws in socks), return_exceptions=True)
        for ws, r in zip(socks, results):
            if isinstance(r, Exception):
                self.sockets.discard(ws)

    async def status_loop(self) -> None:
        last, last_stats, n = {}, None, 0
        while True:
            if self.sockets:
                cur = self.fast_state()
                diff = {k: v for k, v in cur.items() if last.get(k) != v}
                if "att_n" in diff:
                    diff["att"] = cur["att"]  # report every attitude packet, even with equal values
                if diff:
                    last = cur
                    await self.broadcast({"t": "state", **diff})
                n += 1
                if n % 5 == 0:
                    st = self.stats()
                    if st != last_stats:
                        last_stats = st
                        await self.broadcast({"t": "stats", **st})
            else:
                last, last_stats = {}, None  # a new client gets everything again
            await asyncio.sleep(0.1)

    async def watch_web(self) -> None:
        """Live reload: watch the frontend files and tell browsers (CSS only -> swap stylesheets)."""
        def scan():
            files = (p for p in self.web_dir.rglob("*") if p.is_file() and not p.name.startswith("."))
            return {str(p): p.stat().st_mtime_ns for p in files}
        seen = scan()
        while True:
            await asyncio.sleep(0.4)
            try:
                now = scan()
            except OSError:
                continue
            changed = [p for p in now if seen.get(p) != now[p]] + [p for p in seen if p not in now]
            seen = now
            if changed and self.sockets:
                kind = "css" if all(p.endswith(".css") for p in changed) else "page"
                log.info("frontend changed: %s -> %s", ", ".join(sorted(Path(p).name for p in changed)), kind)
                await asyncio.sleep(0.1)  # editors sometimes write in two steps
                await self.broadcast({"t": "reload", "kind": kind})


@web.middleware
async def no_cache(request, handler):
    resp = await handler(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).netloc != request.host:
        raise web.HTTPForbidden(text="foreign origin")
    ctrl: Control = request.app[CTRL]
    ws = web.WebSocketResponse(heartbeat=5.0)
    await ws.prepare(request)
    ctrl.sockets.add(ws)
    await ws.send_str(json.dumps({"t": "state", **ctrl.fast_state()}))
    await ws.send_str(json.dumps({"t": "stats", **ctrl.stats()}))
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if isinstance(data.get("action"), str):
                await ctrl.run_action(data["action"])
            elif isinstance(data.get("goto"), dict):
                await ctrl.run_goto(data["goto"])
            elif data.get("stop"):
                ctrl.stop()
            else:
                ctrl.set_cmd(data)
    finally:
        ctrl.sockets.discard(ws)
        ctrl.stop()  # browser gone = stop
    return ws


def make_app(*, simulate: bool = False, address: str | None = None, name: str = "RS", scan_time: float = 6.0,
             max_speed: float = 0.5, hz: float = P.STICK_HZ, dev: bool = False, web_dir: Path | None = None,
             transport=None) -> web.Application:
    web_dir = Path(web_dir) if web_dir else default_web_dir()
    kwargs = dict(address=address, name=name, scan_time=scan_time, max_speed=max_speed, hz=hz, simulate=simulate)
    if transport is not None:
        kwargs["transport"] = transport
    ctrl = Control(kwargs, web_dir)

    async def index(_request):
        return web.FileResponse(web_dir / "index.html")

    async def on_startup(app):
        tasks = [asyncio.create_task(ctrl.ble_loop()), asyncio.create_task(ctrl.status_loop())]
        if dev:
            tasks.append(asyncio.create_task(ctrl.watch_web()))
        app[TASKS] = tasks

    async def on_cleanup(app):
        for t in app[TASKS]:
            t.cancel()
        await asyncio.gather(*app[TASKS], return_exceptions=True)

    app = web.Application(middlewares=[no_cache])
    app[CTRL] = ctrl
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/", web_dir, follow_symlinks=False)  # last: /css/..., /js/...
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def serve(port: int = 8765, **kwargs) -> None:
    """Run the web UI (blocking). Keyword arguments as for ``make_app``."""
    print(f"Open http://localhost:{port}   (max speed {kwargs.get('max_speed', 0.5)}"
          f"{', simulator' if kwargs.get('simulate') else ''}{', live reload' if kwargs.get('dev') else ''})")
    web.run_app(make_app(**kwargs), host="127.0.0.1", port=port, print=None)
