# DJI RS4 mini per Bluetooth steuern, ohne Ronin-App

Steuerung des DJI RS4 mini Gimbals per BLE vom Mac aus. Das Protokoll (DUML über GATT `fff0`) wurde aus
Bluetooth-Mitschnitten der Ronin-App rekonstruiert. Dazu gibt es eine Weboberfläche mit Joystick, 2D-Karte,
Kamerabild und Gesichts-Tracker.

> **Stand 2026-12-04, am Gerät getestet:** Pan, Tilt, Roll (Stick-Steuerung), absolute Positionen (`goto`, Pan und Tilt),
> Center, Video Start/Stopp, Foto, Push-Modus, Lage-Telemetrie, Gesichts-Tracker.
> **Roll bei `goto` bewegt den Gimbal nicht** (vermutlich vom Gimbal nicht zugelassen, noch ungeprüft).
> Das Protokoll ist per Reverse Engineering entstanden: was als Hypothese gilt, steht in [docs/PROTOKOLL.md](docs/PROTOKOLL.md).

## Einrichtung (macOS)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 rs4_ctl.py selftest          # prüft den Frame-Bau ohne Bluetooth
python3 rs4_ctl.py scan --scan-time 10
```

- Terminal braucht die macOS-Bluetooth-Berechtigung.
- Der Gimbal nimmt nur **eine** Verbindung an: Ronin-App beenden, Bluetooth am iPhone aus.
- Beim ersten Mal koppeln (Bestätigung am Gimbal und am Mac). Danach hält macOS den Gimbal oft selbst verbunden und er
  wirbt nicht mehr; deshalb die CoreBluetooth-UUID per `--address` angeben (gilt nur für diesen Mac, per `scan` ermitteln).

## Weboberfläche

```bash
python3 rs4_web.py --address <UUID>      # dann http://localhost:8765 öffnen
python3 rs4_web.py --dry-run             # nur Oberfläche, ohne Bluetooth
```

Bitte `localhost` verwenden (nicht `127.0.0.1`): Safari gibt die Kamera nur in sicheren Kontexten frei.

| Bereich | Funktion |
|---|---|
| Kamerabild | Sony-Kamera im USB-Streaming-Modus als Webcam (UVC), läuft im Browser |
| Gesichts-Tracker | Gesichtserkennung im Browser (MediaPipe), Gimbal fährt dem größten Gesicht nach |
| Joystick, Roll-Regler | Pan/Tilt als Joystick, Roll als Regler; Tasten: Pfeile, `A`/`D`, Leertaste = Stopp |
| Aktionen | Center, Video Start/Stopp, Foto, Push-Modus an/aus |
| Karte | Klick auf Pan (−180…180) / Tilt (−60…60) fährt dorthin; grüner Punkt = aktuelle Lage |
| Absolut anfahren | Zahlenfelder, Fahrzeit 1 bis 10 s |

**Sicherheit:** Geschwindigkeit serverseitig auf ±0.5 begrenzt (`--max-speed`), weiche Rampe, Deadman (0,5 s ohne Browser-Nachricht
oder Tab verdeckt = Neutral), beim Beenden immer Neutral. Der Server lauscht nur auf `127.0.0.1` und prüft den Origin des WebSockets.
Nicht auf `0.0.0.0` umstellen, ohne eine Authentifizierung zu ergänzen.

Der Gesichts-Tracker lädt Bibliothek und Modell beim ersten Einschalten von `cdn.jsdelivr.net` und `storage.googleapis.com`
(Internet nötig, nichts davon liegt im Repo).

## Entwickeln

```
rs4_ctl.py      DUML-Frame-Bau, BLE-Verbindung, CLI (scan, pan, tilt, roll, goto, center, video-start, ...)
rs4_web.py      Server: BLE-Verbindung dauerhaft, Stick-Strom mit 15 Hz, WebSocket, statisches Frontend
web/            Frontend (index.html, css/, js/ als ES-Module, ohne Build-Schritt)
tools/          Auswertung von .pklg-Mitschnitten (Parser, Stick-Strom, Übersicht)
docs/PROTOKOLL.md  Protokoll-Notizen, verifiziert vs. Hypothese, offene Punkte
```

**Live-Reload:** Der Server beobachtet `web/` und meldet Änderungen per WebSocket. CSS wird ohne Neuladen getauscht, bei
HTML/JS lädt die Seite neu. Python-Neustart und neue BLE-Verbindung sind für Frontend-Änderungen nicht nötig
(`--no-reload` schaltet das ab). Nur Änderungen an `rs4_web.py` oder `rs4_ctl.py` brauchen einen Neustart.

WebSocket-Protokoll (JSON):

| Richtung | Nachricht |
|---|---|
| Browser → Server | `{"pan":x,"tilt":y,"roll":z}` Sollwerte in Stickeinheiten (Herzschlag alle 100 ms), `{"stop":true}`, `{"action":"center"}`, `{"goto":{"pan":..,"tilt":..,"roll":..,"time":..}}` |
| Server → Browser | `{"t":"state",...}` nur geänderte Felder (Status, Lage, Kamera-Status), `{"t":"stats",...}` Zähler 2×/s, `{"t":"reload","kind":"css"\|"page"}` |

### Mitschnitte (iPhone → Mac)

Mitschnitte (`.pklg`) liegen lokal im Projektordner, sind aber per `.gitignore` ausgeschlossen: sie enthalten Geräteinformationen
(iPhone-Modell, Gimbal-Name, Bluetooth-Adressen). Anleitung zum Erzeugen und Auswerten steht in [docs/PROTOKOLL.md](docs/PROTOKOLL.md);
Auswertung mit `python3 tools/trace_overview.py <datei.pklg>` und `tools/trace_sticks.py`.

## Lizenz

[GPL-3.0](LICENSE). Änderungen, die du weitergibst, müssen ebenfalls unter GPL offengelegt werden.
Pull Requests sind willkommen; mit einem Beitrag stimmst du zu, dass er unter derselben Lizenz steht.

## Rechtliches

Reverse Engineering zur Interoperabilität am eigenen Gerät. Keine DJI-Firmware oder -App-Dateien im Repo.
Nicht mit DJI verbunden oder von DJI unterstützt. Benutzung auf eigene Gefahr; Gimbal-Tests nur mit freien Achsen
und kleinen Werten beginnen.
