#!/usr/bin/env python3
"""
rs4_web.py - Server der Weboberflaeche fuer den DJI RS4 mini (BLE, WebSocket, statisches Frontend in web/).

Ein Prozess haelt die BLE-Verbindung zum Gimbal und sendet den Stick-Strom (Cset 4/Cid 1) mit ca. 15 Hz.
Der Browser schickt per WebSocket nur die Soll-Werte (-1 ... +1 je Achse), der Server rampt sie weich
und uebersetzt sie in Stickwerte (Neutral 1024, 364..1684). Nutzt Frame-Bau und Verbindung aus rs4_ctl.py.

Sicherheit:
  * Deadman: kommen 0,5 s keine Werte vom Browser (Tab zu, WLAN weg, Absturz), faehrt der Server auf Neutral.
  * WebSocket-Schliessen, Gimbal-Trennung und Beenden (Ctrl-C) senden Neutral.
  * Geschwindigkeit serverseitig auf +-max-speed begrenzt (Standard 0.5, wie rs4_ctl.py).
  * Server lauscht nur auf 127.0.0.1, WebSocket prueft den Origin (fremde Webseiten koennen nicht steuern).

Frontend: Dateien in web/ (HTML, CSS, ES-Module). Der Server liefert sie ohne Cache aus und meldet Aenderungen per
WebSocket (Live-Reload): CSS wird getauscht, bei HTML/JS laedt die Seite neu. Frontend-Aenderungen brauchen keinen
Neustart und keine neue BLE-Verbindung (abschaltbar mit --no-reload).

Start:   python3 rs4_web.py --address <UUID>        dann http://localhost:8765 im Browser oeffnen
Ohne Gimbal ausprobieren:   python3 rs4_web.py --dry-run
"""
import argparse
import asyncio
import json
import time
from pathlib import Path
from urllib.parse import urlparse

from aiohttp import WSMsgType, web

import rs4_ctl as ctl

WEB_DIR = Path(__file__).resolve().parent / "web"

AXES = ("pan", "tilt", "roll")
DEADMAN_S = 0.5      # so lange ohne Browser-Nachricht, dann Neutral
SLEW_PER_TICK = 0.4  # max. Aenderung je Frame (weiche Rampe wie in der App)
NEUTRAL_TAIL = 5     # so viele Neutral-Frames nach dem Stillstand


def to_stick(v):
    span = (ctl.STICK_MAX - ctl.NEUTRAL) if v >= 0 else (ctl.NEUTRAL - ctl.STICK_MIN)
    return ctl.NEUTRAL + v * span


FrameBuffer = ctl.FrameBuffer
decode_attitude = ctl.decode_attitude


def decode_camera(frame):
    """Cset 0x1C / Cid 0x01 von 0xE4 (Kamera-Status, 56 Byte Payload): Byte 12 = Aufnahme (0 aus, 2 laeuft, am Geraet bestaetigt),
    Bytes 23/24 = Feld, das beim Foto/Video-Wechsel der Kamera von 0x0032 auf 0x03e8 sprang (Bedeutung HYPOTHESE: Kameramodus)."""
    pl = frame[11:-2]
    if frame[4] == 0xE4 and frame[9] == 0x1C and frame[10] == 0x01 and len(pl) >= 25:
        return {"rec": pl[12], "field": pl[23] | (pl[24] << 8)}
    return None


class DrySession:
    """Ersatz fuer ctl.Session ohne Bluetooth (--dry-run)."""
    async def sticks(self, ch0, ch1, ch2):
        pass

    async def action(self, name):
        pass

    async def goto(self, pan, tilt, roll, seconds):
        pass


class Control:
    def __init__(self, max_speed, hz, dry):
        self.max_speed, self.hz, self.dry = max_speed, hz, dry
        self.cmd = {a: 0.0 for a in AXES}
        self.cur = {a: 0.0 for a in AXES}
        self.last_cmd = 0.0
        self.connected = False
        self.status = "Starte ..."
        self.tx = self.rx = 0
        self.sticks = (ctl.NEUTRAL,) * 3
        self.att = None      # letzte Lage (tilt, roll, pan) in 0,1 Grad, roh
        self.att_t = 0.0
        self.att_n = 0       # Zaehler der Lage-Pakete (jedes Paket wird einmal an die Clients gemeldet)
        self.cam = None
        self.sockets = set()
        self.pending = []    # App-Aktionen (center, video-start, ...), werden im Sendetakt abgeschickt
        self.last_action = None

    def request_action(self, name):
        if name in ctl.ACTIONS and self.connected and len(self.pending) < 4:
            self.pending.append(("action", name))

    def request_goto(self, d):
        """Absoluter Fahrbefehl (Grad). Werte werden in ctl.goto_frame zusaetzlich begrenzt."""
        try:
            args = tuple(float(d[k]) for k in ("pan", "tilt", "roll", "time"))
        except (KeyError, TypeError, ValueError):
            return
        if any(v != v for v in args) or not self.connected or len(self.pending) >= 4:
            return
        self.neutralize()  # laufender Stick-Strom wuerde gegen den Fahrbefehl arbeiten
        self.pending.append(("goto", args))

    def set_cmd(self, data):
        for a in AXES:
            try:
                v = float(data.get(a, 0.0))
            except (TypeError, ValueError):
                v = 0.0
            if v != v:  # NaN
                v = 0.0
            self.cmd[a] = max(-self.max_speed, min(self.max_speed, v))
        self.last_cmd = time.monotonic()

    def neutralize(self):
        for a in AXES:
            self.cmd[a] = 0.0
            self.cur[a] = 0.0

    async def drive(self, session, disconnected):
        """Sendet den Stick-Strom, bis die Verbindung weg ist oder ein Sendefehler auftritt."""
        period = 1.0 / self.hz
        tail = 0
        nxt = time.monotonic()
        while not disconnected.is_set():
            stale = time.monotonic() - self.last_cmd > DEADMAN_S
            for a in AXES:
                target = 0.0 if stale else self.cmd[a]
                d = target - self.cur[a]
                self.cur[a] += max(-SLEW_PER_TICK, min(SLEW_PER_TICK, d))
                if abs(self.cur[a]) < 1e-3:
                    self.cur[a] = 0.0
            while self.pending:
                kind, arg = self.pending.pop(0)
                try:
                    if kind == "goto":
                        await session.goto(*arg)
                        self.last_action = "Fahre auf pan %.1f / tilt %.1f / roll %.1f in %.1f s" % arg
                    else:
                        await session.action(arg)
                        self.last_action = f"{arg} gesendet"
                    print("Aktion:", kind, arg)
                except Exception as e:
                    self.status = f"Sendefehler: {e}"
                    return
            moving = any(self.cur[a] != 0.0 for a in AXES)
            if moving:
                tail = NEUTRAL_TAIL
            if moving or tail > 0:
                if not moving:
                    tail -= 1
                ch2, ch0, ch1 = (to_stick(self.cur["pan"]), to_stick(self.cur["tilt"]),
                                 to_stick(self.cur["roll"]))
                self.sticks = (int(ch0), int(ch1), int(ch2))
                try:
                    await session.sticks(ch0, ch1, ch2)
                except Exception as e:  # BLE-Fehler: raus, Verbindung neu aufbauen
                    self.status = f"Sendefehler: {e}"
                    return
                self.tx += 1
            nxt += period
            await asyncio.sleep(max(0.0, nxt - time.monotonic()))
            if nxt < time.monotonic() - 1:  # nach Haenger nicht aufholen
                nxt = time.monotonic()

    async def ble_loop(self, args):
        if self.dry:
            self.connected, self.status = True, "Trockenlauf (kein Bluetooth)"
            await self.drive(DrySession(), asyncio.Event())
            return
        from bleak import BleakClient
        while True:
            self.connected = False
            try:
                self.status = "Suche Gimbal ..."
                dev = await ctl.find_device(args)
                disconnected = asyncio.Event()
                self.status = "Verbinde ..."
                async with BleakClient(dev, disconnected_callback=lambda _c: disconnected.set()) as client:
                    notify, write = ctl.pick_chars(client)
                    if not notify or not write:
                        raise RuntimeError("Notify-/Write-Characteristic nicht gefunden")

                    fb = FrameBuffer()

                    def on_rx(_c, data):
                        self.rx += 1
                        for f in fb.feed(bytes(data)):
                            c = decode_camera(f)
                            if c is not None:
                                self.cam = c
                            a = decode_attitude(f)
                            if a is not None:
                                self.att, self.att_t = a, time.monotonic()
                                self.att_n += 1
                    await client.start_notify(notify, on_rx)
                    session = ctl.Session(client, notify, write)
                    self.neutralize()
                    self.pending.clear()
                    self.connected, self.status = True, "Verbunden"
                    print("Gimbal verbunden.")
                    try:
                        await self.drive(session, disconnected)
                    finally:
                        self.connected = False
                        self.neutralize()
                        try:  # Neutral zum Schluss, falls die Verbindung noch steht
                            for _ in range(NEUTRAL_TAIL):
                                await session.sticks(ctl.NEUTRAL, ctl.NEUTRAL, ctl.NEUTRAL)
                                await asyncio.sleep(1.0 / self.hz)
                        except Exception:
                            pass
                self.status = "Verbindung getrennt, versuche erneut ..."
            except asyncio.CancelledError:
                raise
            except (Exception, SystemExit) as e:
                self.status = f"Gimbal nicht erreichbar ({type(e).__name__}) - neuer Versuch ..."
                print(self.status, e if str(e) else "")
            await asyncio.sleep(2.0)

    # ---- Zustand an die Browser melden: nur Aenderungen, Zaehler gedrosselt ----
    def fast_state(self):
        return {
            "connected": self.connected, "status": self.status, "max": self.max_speed, "dry": self.dry,
            "last_action": self.last_action, "cam": self.cam,
            "att": list(ctl.attitude_deg(self.att)) if self.att else None, "att_n": self.att_n,
        }

    def stats(self):
        return {"sticks": list(self.sticks), "tx": self.tx, "rx": self.rx}

    async def broadcast(self, msg):
        text = json.dumps(msg)
        socks = list(self.sockets)
        results = await asyncio.gather(*(ws.send_str(text) for ws in socks), return_exceptions=True)
        for ws, r in zip(socks, results):
            if isinstance(r, Exception):
                self.sockets.discard(ws)

    async def status_loop(self):
        last, last_stats, n = {}, None, 0
        while True:
            if self.sockets:
                cur = self.fast_state()
                diff = {k: v for k, v in cur.items() if last.get(k) != v}
                if "att_n" in diff:
                    diff["att"] = cur["att"]  # jedes Lage-Paket melden, auch bei gleichen Werten
                if diff:
                    last = cur
                    await self.broadcast({"t": "state", **diff})
                n += 1
                if n % 5 == 0:  # Stickwerte und Zaehler nur 2x je Sekunde
                    st = self.stats()
                    if st != last_stats:
                        last_stats = st
                        await self.broadcast({"t": "stats", **st})
            else:
                last, last_stats = {}, None  # neuer Client bekommt wieder alles
            await asyncio.sleep(0.1)

    async def watch_web(self):
        """Live-Reload: Aenderungen an web/ beobachten und den Browsern melden (nur CSS -> Stylesheets tauschen)."""
        def scan():
            return {str(p): p.stat().st_mtime_ns for p in WEB_DIR.rglob("*") if p.is_file() and not p.name.startswith(".")}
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
                print("Frontend geaendert:", ", ".join(sorted(Path(p).name for p in changed)), "->", kind)
                await asyncio.sleep(0.1)  # Editoren schreiben teils in zwei Schritten
                await self.broadcast({"t": "reload", "kind": kind})


@web.middleware
async def no_cache(request, handler):
    resp = await handler(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def index(_request):
    return web.FileResponse(WEB_DIR / "index.html")


async def ws_handler(request):
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).netloc != request.host:
        raise web.HTTPForbidden(text="fremder Origin")
    ctrl = request.app["ctrl"]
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
                ctrl.request_action(data["action"])
            elif isinstance(data.get("goto"), dict):
                ctrl.request_goto(data["goto"])
            elif data.get("stop"):
                ctrl.neutralize()
                ctrl.last_cmd = time.monotonic()
            else:
                ctrl.set_cmd(data)
    finally:
        ctrl.sockets.discard(ws)
        ctrl.neutralize()  # Browser weg = Stopp
    return ws


async def on_startup(app):
    ctrl = app["ctrl"]
    tasks = [asyncio.create_task(ctrl.ble_loop(app["args"])), asyncio.create_task(ctrl.status_loop())]
    if not app["args"].no_reload:
        tasks.append(asyncio.create_task(ctrl.watch_web()))
    app["tasks"] = tasks


async def on_cleanup(app):
    for t in app["tasks"]:
        t.cancel()
    await asyncio.gather(*app["tasks"], return_exceptions=True)


def make_app(args):
    app = web.Application(middlewares=[no_cache])
    app["args"] = args
    app["ctrl"] = Control(min(1.0, max(0.05, args.max_speed)), args.hz, args.dry_run)
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/", WEB_DIR, follow_symlinks=False)  # zuletzt: /css/..., /js/...
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main():
    ap = argparse.ArgumentParser(description="DJI RS4 mini: Weboberflaeche")
    ap.add_argument("--address", help="BLE-Adresse/UUID (macOS: CoreBluetooth-UUID)")
    ap.add_argument("--name", default="RS", help="Namensteil des Geraets (Standard: RS)")
    ap.add_argument("--scan-time", type=float, default=6.0)
    ap.add_argument("--max-speed", type=float, default=0.5,
                    help="Obergrenze je Achse, 0.05 ... 1.0 (Standard 0.5; mehr nur bewusst waehlen)")
    ap.add_argument("--hz", type=float, default=ctl.STICK_HZ, help="Frames je Sekunde (Standard wie die App: 15)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--dry-run", action="store_true", help="ohne Bluetooth starten (nur Oberflaeche testen)")
    ap.add_argument("--no-reload", action="store_true", help="Live-Reload des Frontends (web/) abschalten")
    args = ap.parse_args()
    print(f"Oeffne http://localhost:{args.port}  (max {args.max_speed}, {args.hz:g} Hz, Live-Reload {'aus' if args.no_reload else 'an'})")
    web.run_app(make_app(args), host="127.0.0.1", port=args.port, print=None)


if __name__ == "__main__":
    main()
