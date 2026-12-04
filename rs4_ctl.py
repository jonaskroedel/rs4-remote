#!/usr/bin/env python3
"""
rs4_ctl.py - DJI RS4 mini ueber BLE ohne Ronin-App steuern (Proof of Concept).

Aus einem PacketLogger-Mitschnitt rekonstruiert (iPhone <-> Gimbal):
  * Frames sind DUML:  55 | len | 04 | crc8 | src dst | seq(LE16) | type | cset cid | payload | crc16
  * Stick-Strom:       src=0x00 dst=0x04 type=0x00 cset=0x04 cid=0x01, ca. 15 Hz
  * Payload (9 Byte):  ch0(LE16) ch1(LE16) ch2(LE16) 0x0000 0x02
                       Neutral 1024, Bereich 364..1684 (DJI-Stick-Konvention)
  * ch2 = Pan: rechts > 1024, links < 1024.  ch0 = Tilt: hoch > 1024, runter < 1024.
    ch1 = Roll: rechts > 1024, links < 1024.

Voraussetzungen:  pip install bleak      (Ronin-App MUSS beendet sein, nur 1 Verbindung)

Beispiele:
  python3 rs4_ctl.py scan
  python3 rs4_ctl.py services --name RS
  python3 rs4_ctl.py listen   --name RS                  # nur Notifications mitlesen
  python3 rs4_ctl.py pan 0.15 --seconds 2 --name RS      # langsam nach rechts
  python3 rs4_ctl.py pan -0.15 --seconds 2 --name RS     # langsam nach links
  python3 rs4_ctl.py tilt 0.15 --seconds 2 --name RS     # langsam hoch
  python3 rs4_ctl.py roll 0.1 --seconds 2 --name RS      # Roll (ch1, unverifiziert)
  python3 rs4_ctl.py center | video-start | video-stop | photo --address <UUID>   # App-Aktionen (aus Trace)
  python3 rs4_ctl.py goto --pan-deg 45 --time 3 --address <UUID>   # absolut anfahren (nicht angegebene Achsen bleiben)
  python3 rs4_ctl.py selftest                            # ohne Bluetooth, prueft Frame-Bau
"""
import argparse
import asyncio
import struct
import sys
import time

NEUTRAL, STICK_MIN, STICK_MAX = 1024, 364, 1684
STICK_HZ = 15.0
# Befehl -> Index im Stick-Payload (ch0, ch1, ch2).
# pan=ch2 und tilt=ch0 sind aus Mitschnitten belegt (tilt: hoch > 1024, runter < 1024).
# roll=ch1 ist im Trace belegt (rechts > 1024), am Geraet aber noch nicht bewegt.
AXES = {"tilt": 0, "roll": 1, "pan": 2}

# Bevorzugte UUIDs (DJI nutzt haeufig FFF0/FFF4/FFF5) - sonst Auto-Erkennung per Eigenschaften.
PREF_NOTIFY = "fff4"
PREF_WRITE = "fff5"


# ---------------------------------------------------------------- DUML ------
def _crc(data, init, poly):
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ poly if crc & 1 else crc >> 1
    return crc


def crc8(d):
    return _crc(d, 0x77, 0x8C)


def crc16(d):
    return _crc(d, 0x3692, 0x8408)


def duml(src, dst, seq, ctype, cset, cid, payload=b""):
    n = 13 + len(payload)
    head = bytes([0x55, n & 0xFF, 0x04 | (n >> 8)])
    head += bytes([crc8(head)])
    body = head + bytes([src, dst, seq & 0xFF, (seq >> 8) & 0xFF, ctype, cset, cid]) + payload
    c = crc16(body)
    return body + bytes([c & 0xFF, c >> 8])


def clamp(v):
    return max(STICK_MIN, min(STICK_MAX, int(v)))


def stick_frame(seq, ch0=NEUTRAL, ch1=NEUTRAL, ch2=NEUTRAL):
    payload = struct.pack("<HHHHB", clamp(ch0), clamp(ch1), clamp(ch2), 0, 0x02)
    return duml(0x00, 0x04, seq, 0x00, 0x04, 0x01, payload)


def keepalive_frame(seq):
    # Wiederkehrende, payload-lose Abfrage der App an Modul 0xE5 (cset 0x00, cid 0x0E)
    return duml(0x02, 0xE5, seq, 0x40, 0x00, 0x0E)


# App-Aktionen (aus rs4_center_videostart_videostop_photo_photo.pklg): Quelle 0x02, Typ 0x40 (Antwort erwartet).
# name -> (Ziel, Cset, Cid, Payload). Gimbal antwortet jeweils mit Payload 00.
ACTIONS = {
    "center": (0x04, 0x04, 0x4C, b"\xfe\x01"),
    "video-start": (0xE4, 0x1C, 0xA2, b"\x03\x00"),
    "video-stop": (0xE4, 0x1C, 0xA2, b"\x04\x00"),
    "photo": (0xE4, 0x1C, 0xA2, b"\x01\x00"),
    # Push-Modus (Achsen folgen der Hand), aus rs4_absolute.pklg: Cset 4 / Cid 0x0F, Payload <key 01 wert>, drei Befehle hintereinander.
    # Welche Achse welcher Key ist, ist offen (Vermutung 0x14 Pan, 0x15 Tilt, 0x16 Roll).
    "push-off": [(0x04, 0x04, 0x0F, bytes([k, 1, 0])) for k in (0x14, 0x15, 0x16)],
    "push-on": [(0x04, 0x04, 0x0F, bytes([0x14, 1, 1])), (0x04, 0x04, 0x0F, bytes([0x15, 1, 1])),
                (0x04, 0x04, 0x0F, bytes([0x16, 1, 0]))],
}


def action_steps(name):
    """Ein Eintrag aus ACTIONS als Liste von (Ziel, Cset, Cid, Payload)."""
    a = ACTIONS[name]
    return a if isinstance(a, list) else [a]


def action_frame(seq, name):
    dst, cset, cid, payload = action_steps(name)[0]
    return duml(0x02, dst, seq, 0x40, cset, cid, payload)


# Absoluter Fahrbefehl der App (Cset 4 / Cid 0x14, Ziel 0x04, Typ 0x40), aus rs4_absolute.pklg:
# Payload `<yaw:i16 roll:i16 pitch:i16 ctrl:u8 zeit:u8>`, Winkel in 0,1 Grad, Zeit in 0,1 s. Im Trace immer ctrl=0x05, Zeit=0x14 (2,0 s).
# Gimbal antwortet mit Payload 00 und faehrt danach auf den Winkel (Telemetrie landet exakt auf dem Ziel).
GOTO_LIMITS = {"pan": (-180.0, 180.0), "tilt": (-60.0, 60.0), "roll": (-30.0, 30.0)}  # Schutz: im Trace -30..+56 Grad Tilt, Roll +-30
GOTO_MIN_S, GOTO_MAX_S = 1.0, 10.0
GOTO_CTRL = 0x05


def goto_frame_raw(seq, yaw, roll, pitch, ctrl=GOTO_CTRL, t=20):
    return duml(0x02, 0x04, seq, 0x40, 0x04, 0x14, struct.pack("<hhhBB", yaw, roll, pitch, ctrl, t))


def goto_frame(seq, pan, tilt, roll, seconds=2.0):
    def lim(name, v):
        lo, hi = GOTO_LIMITS[name]
        return max(lo, min(hi, float(v)))
    t = max(GOTO_MIN_S, min(GOTO_MAX_S, float(seconds)))
    return goto_frame_raw(seq, round(lim("pan", pan) * 10), round(lim("roll", roll) * 10),
                          round(lim("tilt", tilt) * 10), GOTO_CTRL, round(t * 10))


def selftest():
    # Erstes Stick-Paket (Neutral-Anfang, ch2=0x0454) und letztes (Neutral) aus dem Mitschnitt
    want1 = bytes.fromhex("55160 4fc00 04f70000 04010004 00045404 00000 2c78a".replace(" ", ""))
    got1 = stick_frame(247, NEUTRAL, NEUTRAL, 0x0454)
    want_keep = bytes.fromhex("550d0433 02e52c00 40000e64 9d".replace(" ", ""))
    got_keep = keepalive_frame(0x2C)
    # Empfangspfad: Lage-Meldung (04/05) in kleinen Stuecken einspeisen, muss (pan, tilt, roll) = (-127.5, 56.3, 0.0) ergeben
    att = duml(0x04, 0x02, 1, 0x00, 0x04, 0x05, struct.pack("<3h", 1237, 0, -1275) + bytes(40))
    fb, frames = FrameBuffer(), []
    for i in range(0, len(att), 5):
        frames += fb.feed(att[i:i + 5])
    got_att = attitude_deg(decode_attitude(frames[0])) if frames else None
    ok_att = got_att == (-127.5, 56.3, 0.0)
    print("Empfang     :", got_att, "OK" if ok_att else "ABWEICHUNG")
    ok = (got1 == want1) and (got_keep == want_keep) and ok_att
    print("Stick-Frame :", got1.hex(" "), "OK" if got1 == want1 else "ABWEICHUNG")
    print("Keepalive   :", got_keep.hex(" "), "OK" if got_keep == want_keep else "ABWEICHUNG")
    return 0 if ok else 1


class FrameBuffer:
    """Setzt DUML-Frames aus Notification-Stuecken zusammen (Frames koennen aneinanderhaengen oder geteilt sein)."""
    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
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
            f = bytes(self.buf[:n])
            if crc8(f[:3]) == f[3] and crc16(f[:-2]) == f[-2] | (f[-1] << 8):
                out.append(f)
                del self.buf[:n]
            else:
                del self.buf[0]
        return out


def decode_attitude(frame):
    """Cset 4 / Cid 5 (ca. 1 Hz, vom Gimbal): erste drei int16 (w0, w1, w2) in 0,1 Grad, roh.
    Zuordnung (aus rs4_absolute.pklg belegt, am Geraet noch nicht geprueft): w2 = Pan (= Yaw des Fahrbefehls 04/14),
    w1 = Roll, w0 = 1800 - Pitch (Tilt, modulo 3600)."""
    if frame[9] == 0x04 and frame[10] == 0x05 and len(frame) >= 11 + 6 + 2:
        return struct.unpack_from("<3h", frame, 11)
    return None


def wrap10(v):
    """Auf -1800 .. +1799 (0,1 Grad) normalisieren."""
    return (int(v) + 1800) % 3600 - 1800


def attitude_deg(raw):
    """Rohwerte (w0, w1, w2) -> (pan, tilt, roll) in Grad. Tilt: hoch = positiv."""
    w0, w1, w2 = raw
    return w2 / 10.0, wrap10(1800 - w0) / 10.0, w1 / 10.0


# ---------------------------------------------------------------- BLE -------
async def retrieve_known_macos(address):
    """macOS-Rueckfall: CoreBluetooth gibt bereits verbundene bzw. bekannte Peripherals auch ohne Scan heraus.
    Nutzt interne bleak-Klassen (geprueft gegen die im venv installierte bleak-Version)."""
    try:
        from bleak.backends.corebluetooth.CentralManagerDelegate import CentralManagerDelegate
        from bleak.backends.device import BLEDevice
        from CoreBluetooth import CBUUID
        from Foundation import NSUUID
    except Exception as e:  # nicht macOS / bleak-Interna anders
        print("  (Rueckfall nicht verfuegbar:", e, ")")
        return None
    mgr = CentralManagerDelegate()
    await mgr.wait_until_ready()
    cm = mgr.central_manager
    peri = None
    for p in cm.retrieveConnectedPeripheralsWithServices_([CBUUID.UUIDWithString_("FFF0")]) or []:
        if p.identifier().UUIDString().upper() == address.upper():
            print("  -> als bereits verbundenes Geraet gefunden")
            peri = p
            break
    if peri is None:
        known = cm.retrievePeripheralsWithIdentifiers_([NSUUID.alloc().initWithUUIDString_(address)]) or []
        if known:
            print("  -> als bekanntes Geraet gefunden")
            peri = known[0]
    if peri is None:
        return None
    return BLEDevice(peri.identifier().UUIDString(), peri.name(), (peri, mgr))


async def find_device(args):
    from bleak import BleakScanner
    if args.address:
        # macOS/CoreBluetooth verbindet nur mit Geraeten, die im selben Lauf gescannt wurden.
        print("Suche Gimbal per Adresse ...")
        dev = await BleakScanner.find_device_by_address(args.address, timeout=args.scan_time)
        if dev is None:
            print("Nicht per Scan sichtbar (wirbt nicht mehr, z.B. weil macOS ihn schon verbunden haelt).")
            print("Versuche, das Geraet direkt bei CoreBluetooth abzufragen ...")
            dev = await retrieve_known_macos(args.address)
        if dev is None:
            sys.exit(
                "Gimbal weder per Scan noch als bekanntes Geraet gefunden. Bitte pruefen:\n"
                "  - Gimbal aufwecken (Display antippen / Taste), er schlaeft sonst nach einigen Minuten\n"
                "  - Systemeinstellungen > Bluetooth: beim Gimbal auf (i) > Trennen\n"
                "  - Ronin-App beendet und Bluetooth am iPhone kurz aus? (sonst verbindet es sich selbst wieder)\n"
                "  - kein anderes Skript mehr offen, das noch mit dem Gimbal verbunden ist"
            )
        print("Gefunden:", dev.name, dev.address)
        return dev
    print("Suche Geraet ...")
    devs = await BleakScanner.discover(timeout=args.scan_time)
    pat = (args.name or "").lower()
    hits = [d for d in devs if d.name and pat in d.name.lower()]
    if not hits:
        names = ", ".join(sorted({d.name for d in devs if d.name})) or "(keine benannten Geraete)"
        sys.exit(f"Kein Geraet mit '{args.name}' im Namen gefunden. Gesehen: {names}")
    if len(hits) > 1:
        print("Mehrere Treffer, nehme den ersten:", [d.name for d in hits])
    print("Gefunden:", hits[0].name, hits[0].address)
    return hits[0]


def pick_chars(client):
    notify = write = None
    for svc in client.services:
        for ch in svc.characteristics:
            props = set(ch.properties)
            if "notify" in props and (notify is None or PREF_NOTIFY in ch.uuid.lower()):
                notify = ch
            if props & {"write", "write-without-response"} and (write is None or PREF_WRITE in ch.uuid.lower()):
                write = ch
    return notify, write


def print_services(client):
    for svc in client.services:
        print(f"[Service] {svc.uuid}")
        for ch in svc.characteristics:
            print(f"    [Char] {ch.uuid}  props={','.join(ch.properties)}")


class Session:
    def __init__(self, client, notify, write, verbose=False):
        self.client, self.notify, self.write = client, notify, write
        self.seq = 0x0100
        self.verbose = verbose
        self.fb = FrameBuffer()
        self.attitude = None     # letzte Lage-Meldung (w0, w1, w2), roh
        self.attitude_t = 0.0

    def next_seq(self):
        self.seq = (self.seq + 1) & 0xFFFF
        return self.seq

    async def start(self):
        def cb(_, data: bytearray):
            if self.verbose:
                print("RX", bytes(data).hex(" "))
            for f in self.fb.feed(bytes(data)):
                a = decode_attitude(f)
                if a is not None:
                    self.attitude, self.attitude_t = a, time.monotonic()
        await self.client.start_notify(self.notify, cb)

    async def send(self, frame):
        await self.client.write_gatt_char(self.write, frame, response=False)

    async def sticks(self, ch0, ch1, ch2):
        await self.send(stick_frame(self.next_seq(), ch0, ch1, ch2))

    async def action(self, name):
        for dst, cset, cid, payload in action_steps(name):
            await self.send(duml(0x02, dst, self.next_seq(), 0x40, cset, cid, payload))

    async def goto(self, pan, tilt, roll, seconds=2.0):
        await self.send(goto_frame(self.next_seq(), pan, tilt, roll, seconds))


async def run(args):
    from bleak import BleakClient
    target = await find_device(args)
    async with BleakClient(target) as client:
        print("Verbunden.")
        if args.cmd == "services":
            print_services(client)
            return
        notify, write = pick_chars(client)
        if not notify or not write:
            print_services(client)
            sys.exit("Konnte Notify-/Write-Characteristic nicht bestimmen (siehe Liste oben).")
        print("Notify:", notify.uuid, "| Write:", write.uuid)
        s = Session(client, notify, write, verbose=(args.cmd == "listen" or args.verbose))
        await s.start()

        if args.cmd in ACTIONS:
            s.verbose = True  # Antwort des Gimbals (RX ... 00) anzeigen
            print("Sende", args.cmd)
            await s.action(args.cmd)
            await asyncio.sleep(1.0)
            return

        if args.cmd == "goto":
            given = {"pan": args.pan_deg, "tilt": args.tilt_deg, "roll": args.roll_deg}
            if all(v is None for v in given.values()):
                sys.exit("goto: mindestens eine Achse angeben (--pan-deg, --tilt-deg, --roll-deg)")
            tgt = dict(given)
            if any(v is None for v in given.values()):
                for _ in range(30):  # Lage kommt ca. 1x pro Sekunde
                    if s.attitude:
                        break
                    await asyncio.sleep(0.1)
                if not s.attitude:
                    sys.exit("Aktuelle Lage nicht empfangen, bitte alle drei Achsen angeben.")
                cur = dict(zip(("pan", "tilt", "roll"), attitude_deg(s.attitude)))
                print("Aktuelle Lage: pan %.1f, tilt %.1f, roll %.1f" % (cur["pan"], cur["tilt"], cur["roll"]))
                tgt = {k: (v if v is not None else cur[k]) for k, v in given.items()}
            print("Fahre auf: pan %.1f, tilt %.1f, roll %.1f in %.1f s (Grenzen werden angewendet)"
                  % (tgt["pan"], tgt["tilt"], tgt["roll"], args.time))
            s.verbose = True
            t0 = time.monotonic()
            await s.goto(tgt["pan"], tgt["tilt"], tgt["roll"], args.time)
            await asyncio.sleep(max(1.0, args.time) + 1.5)
            if s.attitude and s.attitude_t > t0:
                p_, t_, r_ = attitude_deg(s.attitude)
                print("Lage danach:   pan %.1f, tilt %.1f, roll %.1f" % (p_, t_, r_))
            return

        if args.cmd == "listen":
            print("Lausche 15 s auf Notifications ...")
            await asyncio.sleep(15)
            return

        if args.cmd in AXES:
            axis = AXES[args.cmd]
            speed = max(-1.0, min(1.0, args.speed))
            span = (STICK_MAX - NEUTRAL) if speed >= 0 else (NEUTRAL - STICK_MIN)
            target_val = NEUTRAL + speed * span
            period = 1.0 / STICK_HZ
            ramp_steps = 4  # App rampt ebenfalls weich an
            n_total = max(1, int(args.seconds * STICK_HZ))
            print(f"{args.cmd} speed={speed:+.2f} -> Stickwert {int(target_val)} fuer {args.seconds}s")
            try:
                for i in range(n_total):
                    f = min(1.0, (i + 1) / ramp_steps)
                    ch = [NEUTRAL, NEUTRAL, NEUTRAL]
                    ch[axis] = NEUTRAL + (target_val - NEUTRAL) * f
                    await s.sticks(*ch)
                    if args.keepalive and i % int(STICK_HZ) == 0:
                        await s.send(keepalive_frame(s.next_seq()))
                    await asyncio.sleep(period)
            finally:
                # Sicherheit: immer auf Neutral zurueck, auch bei Fehler/Ctrl-C
                for _ in range(5):
                    await s.sticks(NEUTRAL, NEUTRAL, NEUTRAL)
                    await asyncio.sleep(period)
                print("Zurueck auf Neutral.")


def main():
    ap = argparse.ArgumentParser(description="DJI RS4 mini BLE Proof of Concept")
    ap.add_argument("cmd", choices=["scan", "services", "listen", "pan", "tilt", "roll", "goto", *ACTIONS, "selftest"])
    ap.add_argument("speed", nargs="?", type=float, default=0.0,
                    help="fuer pan/tilt/roll: -1.0 ... +1.0 (pan: rechts +, tilt: hoch +); Start bitte mit 0.1-0.2")
    ap.add_argument("--seconds", type=float, default=2.0)
    ap.add_argument("--pan-deg", type=float, help="goto: Ziel-Pan in Grad (-180..180)")
    ap.add_argument("--tilt-deg", type=float, help="goto: Ziel-Tilt in Grad (hoch = +, begrenzt auf +-60)")
    ap.add_argument("--roll-deg", type=float, help="goto: Ziel-Roll in Grad (begrenzt auf +-30)")
    ap.add_argument("--time", type=float, default=2.0, help="goto: Fahrzeit in s (1..10, Standard 2)")
    ap.add_argument("--name", default="RS", help="Namensteil des Geraets (Standard: RS)")
    ap.add_argument("--address", help="BLE-Adresse/UUID statt Namenssuche")
    ap.add_argument("--scan-time", type=float, default=6.0)
    ap.add_argument("--keepalive", action="store_true", help="zusaetzlich 1x/s die App-Abfrage 00/0E senden")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    if args.cmd == "selftest":
        sys.exit(selftest())
    if args.cmd == "scan":
        async def _scan():
            from bleak import BleakScanner
            found = await BleakScanner.discover(timeout=args.scan_time, return_adv=True)
            rows = sorted(found.values(), key=lambda x: x[1].rssi, reverse=True)
            print(f"{'RSSI':>5}  {'Name':<28} {'Hersteller-ID':<14} Adresse / Services")
            for dev, adv in rows:
                mids = ",".join(f"0x{m:04X}" for m in adv.manufacturer_data) or "-"
                # 0x08AA = Bluetooth-SIG-Firmenkennung von DJI (laut meiner Erinnerung - bitte gegenpruefen)
                mark = "  <-- DJI?" if 0x08AA in adv.manufacturer_data else ""
                name = adv.local_name or dev.name or "(kein Name)"
                svcs = " ".join(u[4:8] if u.endswith("-0000-1000-8000-00805f9b34fb") else u
                                for u in adv.service_uuids)
                print(f"{adv.rssi:>5}  {name:<28} {mids:<14} {dev.address} {svcs}{mark}")
        asyncio.run(_scan())
        return
    if args.cmd in AXES and abs(args.speed) > 0.5:
        sys.exit("Aus Sicherheitsgruenden max. +-0.5 - bitte erst klein testen.")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
