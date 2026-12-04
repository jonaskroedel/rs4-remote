# Protokoll-Notizen DJI RS4 mini (BLE)

Per Reverse Engineering aus Bluetooth-Mitschnitten der Ronin-App rekonstruiert. Wir unterscheiden sauber zwischen
**verifiziert** (aus Mitschnitt belegt oder am Gerät getestet) und **Hypothese**. Nichts hier ist von DJI dokumentiert.

Die erwähnten Mitschnitte (`rs4_*.pklg`) liegen nicht im Repo (Geräteinformationen, siehe `.gitignore`); wer sie nachbauen
will, findet unten die Anleitung. Auswertung mit `tools/trace_overview.py` und `tools/trace_sticks.py`.

## Verbindungs-Eigenheiten (am Gerät erlebt)
- Der Gimbal nimmt **nur eine Verbindung** an. Die Ronin-App muss beendet sein, und das iPhone darf sich nicht selbst
  wieder verbinden (Bluetooth am iPhone aus, oder die Kopplung bewusst nutzen).
- **Pairing** verlangt Bestätigung am Gimbal und am Mac. Das macOS-Pairing bleibt danach bestehen.
- Nach dem Koppeln hält macOS den Gimbal offenbar selbst verbunden. Dann **wirbt er nicht mehr**, und
  `BleakScanner`/`BleakClient(address)` melden "not found". `rs4_ctl.py` hat dafür den Rückfall `retrieve_known_macos()`
  (CoreBluetooth `retrieveConnectedPeripheralsWithServices` und `retrievePeripheralsWithIdentifiers`, über bleak-Interna
  `CentralManagerDelegate` und `BLEDevice(address, name, (peripheral, manager))`). Das hat am Gerät funktioniert.
  Es hängt an bleak-Interna: bei bleak-Updates prüfen. Alternative: in den Systemeinstellungen > Bluetooth beim Gimbal
  auf (i) > Trennen.
- Terminal braucht die macOS-Bluetooth-Berechtigung.

## Protokoll (aus dem Trace rekonstruiert)
### GATT
- Service `0000fff0-0000-1000-8000-00805f9b34fb`
- `fff4`: Notify (Gimbal -> Host). Im Trace Value-Handle 0x0012, CCCD 0x0013 (App schreibt `01 00`).
- `fff5`: Write / Write-Without-Response (Host -> Gimbal). Im Trace Handle 0x0015. Die App nutzt **Write Command**.
- `fff3`: Notify + Write-Without-Response. Im Trace nicht benutzt, Bedeutung unbekannt.
- Eine ATT-Notification oder ein Write kann mehrere DUML-Frames hintereinander enthalten (`split_frames` handhabt das).

### Frame-Format (DUML, verifiziert)
```
55 | LEN | 04|(LEN>>8) | CRC8 | SRC | DST | SEQ_L SEQ_H | TYPE | CSET | CID | PAYLOAD... | CRC16_L CRC16_H
```
- `LEN` = Gesamtlänge des Frames (13 + Payload). Das dritte Byte war im Trace immer `0x04` (alle Frames waren kürzer als 256 Byte).
  Hypothese: untere 2 Bits = Länge-High, obere Bits = Versionsfeld. Für Frames über 255 Byte ungetestet.
- CRC8 über die ersten 3 Bytes: Init `0x77`, reflektiertes Polynom `0x8C` (= 0x31 reflektiert).
- CRC16 über alles vor den CRC-Bytes, little-endian angehängt: Init `0x3692`, reflektiertes Polynom `0x8408` (= 0x1021 reflektiert).
- **Belegt:** Alle 1572 DUML-Frames im Trace (TX und RX) lassen sich mit diesen Routinen byte-genau nachbauen.
- `TYPE`: TX-Befehle der App `0x40` (Antwort erwartet) oder `0x00` (keine Antwort, Stick-Strom). Antworten des Gimbals `0x80`/`0x00`-Familie.
  Genaue Bedeutung der Bits nicht dokumentiert.
- Die App nutzt eine globale Sequenznummer über alle Frames. `rs4_ctl.py` zählt eigenständig ab 0x0100 hoch. Der Gimbal akzeptiert das.

### Stick-Strom = Steuerung (verifiziert für Pan)
- `SRC=0x00 DST=0x04 TYPE=0x00 CSET=0x04 CID=0x01`, ca. 15 Hz (Abstand im Trace 50 bis 85 ms).
- Payload 9 Byte: `<ch0:u16 ch1:u16 ch2:u16 0x0000 0x02>`, little-endian.
- Neutral **1024** (`0x0400`), Bereich **364 bis 1684**. Das ist die gleiche Konvention wie bei DJI-Fernsteuerungen.
- **ch2 = Pan (Gierachse)**: rechts > 1024 (Trace: Rampe 1108, 1489, 1682, dann Halten bei 1683), links < 1024 (Rampe 966, 554, 364, Halten).
  Die App rampt weich an. Beim Loslassen kommt ein einzelner Neutral-Frame (alle 1024).
- **ch0 = Tilt (verifiziert aus `rs4_tilt_up_down.pklg`):** hoch > 1024 (Sprung 1204, dann 1683, Halten), runter < 1024 (Rampe 1002, 753, 518, 405, 378, Halten).
  Gleiche Form wie bei Pan: Rampe, Halten, ein Neutral-Frame. ch1 und ch2 blieben dabei bei 1024.
- **ch1 = Roll (verifiziert aus `rs4_roll_rechts_links.pklg`):** rechts > 1024 (Rampe 1312, 1502, 1543, 1585, 1684, Halten bei 1684), links < 1024 (Rampe 974, 671, 467, 364, Halten bei 364). ch0 und ch2 blieben bei 1024.
- **Am Geraet getestet:** `roll 0.5` bewegt den Gimbal nach **rechts** (verifiziert). `roll 0.1` und `roll 0.3` (Stickwert 1090 bzw. 1222) bewegten ihn nicht, `tilt 0.3` (1222) dagegen schon (ca. 100 Grad hoch). Hypothese: Die Roll-Achse hat eine groessere Totzone oder Anlaufschwelle als Tilt. Alternativ stand Tilt bei den ersten Roll-Tests weit oben. Schwelle genauer ausmessen.
- Das letzte Payload-Byte `0x02` und die beiden Nullbytes davor: Bedeutung unbekannt, im Trace konstant.
- **Am Gerät getestet:** Pairing + `start_notify` auf `fff4` + nur diese Stick-Frames (kein Handshake, kein Keepalive)
  genügen, damit sich der Gimbal bewegt. Die Drehrichtung bei `pan +0.15` wurde noch nicht ausdrücklich bestätigt.

### Aktionen (aus `rs4_center_videostart_videostop_photo_photo.pklg`; Frames byte-genau nachgebaut, **am Gerät bestätigt**)
Alle: Quelle 0x02, Typ 0x40, Gimbal antwortet mit gleichem Cset/Cid und Payload `00`.
**Am Gerät bestätigt (2026-12-04): `center`, `video-start`, `video-stop`, `photo`** (Antwort `00`, Status-Byte 12 in 0x1C/0x01 wird 02). `photo` loest im Videomodus nichts aus, `video-start` im Fotomodus ebenfalls nicht: der Modus muss vorher stimmen.
| Aktion | Ziel | Cset/Cid | Payload | Beleg |
|---|---|---|---|---|
| Center (Recenter) | 0x04 | 0x04 / 0x4C | `fe 01` | einziger solcher Befehl, direkt nach Start der ersten Aktion |
| Video Start | 0xE4 | 0x1C / 0xA2 | `03 00` | 16:22:04, Status 0x1C/0x01 Byte 12 wechselt 00 -> 02 |
| Video Stopp | 0xE4 | 0x1C / 0xA2 | `04 00` | 6 s spaeter, Status-Byte zurueck auf 00 |
| Foto | 0xE4 | 0x1C / 0xA2 | `01 00` | 3 Treffer (16:22:15.9, :17.4, :20.1), erwartet waren 2, Grund offen |
- Der Gimbal meldet Kamera-Status in Cset 0x1C / Cid 0x01 (56 Byte, von 0xE4). Byte 12 = Aufnahme laeuft (2) oder nicht (0). Vor dem ersten Foto aenderte sich
  ausserdem ein Feld bei Payload-Offset 23/24 (`32 00` -> `e8 03`): vermutlich Kameramodus, Bedeutung offen.
- Nutzung: `python3 rs4_ctl.py center|video-start|video-stop|photo --address <UUID>`, in der Weboberflaeche als Buttons (WebSocket `{"action": "<name>"}`, Whitelist `ctl.ACTIONS`).
- **Moduswechsel Foto/Video:** Im Trace sendet die App dafuer **keinen** BLE-Befehl. Zwischen Video-Stopp (16:22:10) und erstem Foto (16:22:15.9) wechselt nur das Statusfeld bei Payload-Offset 23/24 in 0x1C/0x01 (`32 00` -> `e8 03`, 16:22:15.65) ohne vorheriges TX. Der Nutzer schaltet die Sony-Kamera (Foto/Video) **an der Kamera selbst** um, in der App wechselt er zusaetzlich den Modus. Hypothese: Der Gimbal ist nur Ausloeser (1c/a2), der Modus ist reine Kamera-Sache, und das Feld meldet den Kameramodus. `rs4_web.py` zeigt Aufnahme-Byte und dieses Feld live an (`decode_camera`), zum Gegenpruefen beim Umschalten an der Kamera.

### Absolute Positionen (aus `rs4_absolute.pklg`, Panorama-Modus der App; Frames byte-genau nachgebaut (9/9), **am Geraet bestaetigt 2026-12-04: `goto --pan-deg 20` faehrt auf pan 20.0, Telemetrie stimmt**)
- **Fahrbefehl** `src 0x02 -> dst 0x04, Typ 0x40, Cset 0x04 / Cid 0x14`, Payload 8 Byte `<yaw:i16 roll:i16 pitch:i16 ctrl:u8 zeit:u8>`.
  Winkel in 0,1 Grad, Zeit in 0,1 s. Im Trace immer ctrl=`0x05` (Bedeutung unbekannt, vermutlich Flags absolut/Achsen) und Zeit=`0x14` (2,0 s).
  Gimbal antwortet mit Payload `00` und faehrt hin. Die App sendet beim Ziehen im Panorama-Fenster ca. 3x pro Sekunde neue Ziele (je Ziel 2 s Fahrzeit).
  Beleg: Ziel yaw -1274 -> Telemetrie w2 -1275; Ziel yaw 1079 -> w2 1079; Ziel pitch -302 -> w0 -1498 (= 1800 - (-302) mod 3600).
- `rs4_ctl.py goto --pan-deg X --tilt-deg Y --roll-deg Z --time S`: nicht angegebene Achsen bleiben auf der aktuellen Lage (aus der Telemetrie). Schutz: Pan +-180, Tilt +-60, Roll +-30, Zeit 1 bis 10 s.
  In `rs4_web.py` als Karte "Absolut anfahren" (WebSocket `{"goto": {pan, tilt, roll, time}}`), stoppt vorher den Stick-Strom.
- **Push-Modus** (Folgen der Achsen mit der Hand), Cset 0x04 / Cid 0x0F, Payload `<key:u8 0x01 wert:u8>`, drei Befehle hintereinander mit key 0x14, 0x15, 0x16:
  aus = `14 01 00`, `15 01 00`, `16 01 00`; an = `14 01 01`, `15 01 01`, `16 01 00`. Antwort `00 <Payload>`. Welche Achse welcher Key ist, ist offen
  (Vermutung: 0x14 Pan, 0x15 Tilt, 0x16 Roll). **Eingebaut** als Aktionen `push-on`/`push-off` (3 Frames je Aktion, byte-genau wie im Trace, **am Gerät bestätigt: Push an/aus funktioniert**); in der Weboberflaeche Knoepfe "Push an/aus".
- Cset 0x00 / Cid 0x34 `01 01 00 00 00 00` (an 0x04, alle ca. 2 s, 3 Mal am Anfang der Panorama-Ansicht): Bedeutung unbekannt, vermutlich Panorama-Ansicht aktiv.
  Falls `goto` am Geraet nichts bewirkt, ist das der erste Kandidat fuer eine Voraussetzung.

### Sonstiger Verkehr im Trace (nicht entschlüsselt, Deutung = Hypothese)
- Die App fragt ständig **Cset 0x00 / Cid 0x01** (Hypothese: Versions-/Geräteabfrage) an viele Ziel-Module (u. a. 0x04, 0x24, 0x26, 0x27,
  0x28, 0x2F, 0x30, 0x44, 0x46, 0x47, 0x67, 0x85, 0x87, 0xA5, 0xA7, 0xBF, 0xC4, 0xC5, 0xE5). Die Antworten enthalten u. a. Modulnamen und
  den Geräte-String `DJI RS4 MINI-<Seriennummernteil>`.
- Periodisch an `0xE5`: Cset 0x00/Cid 0x0E (leer, ca. 1/s), Cset 0x04/Cid 0x12 (Payload beginnt `66 0C C0 1D 10 ...`), Cset 0x00/Cid 0x4F, 0x32, 0x71 sowie
  Cset 0x0D/Cid 0x01. Außerdem Cset 0x06/Cid 0x48 an `0x49` (Payload `01`) und Cset 0x07/Cid 0x30 an `0x49`.
- Notifications vom Gimbal: häufig Cset 0x04/Cid 0x27 (ca. 300x), Cset 0x04/Cid 0x10 (ca. 100x), dazu 0x04/0x05, 0x04/0x38, 0x04/0x1C, 0x04/0x64.
  Vermutlich Status und Telemetrie (Winkel?), **nicht ausgewertet**.
- **Lage-Telemetrie:** Cset 0x04 / Cid 0x05, vom Gimbal ca. **1 Hz**, Payload beginnt mit drei int16 LE (w0, w1, w2) in **0,1 Grad**.
  Zuordnung (aus `rs4_absolute.pklg` belegt: Telemetrie landet exakt auf den Zielwerten des Fahrbefehls 04/14): **w2 = Pan**, **w1 = Roll** (Grenze ca. +-30 Grad),
  **w0 = 1800 - Pitch** (Tilt, modulo 3600; hoch = Pitch positiv = w0 sinkt). Umrechnung `attitude_deg()` in `rs4_ctl.py` -> (pan, tilt, roll) in Grad.
  Pan-Rate im Trace: ca. 32 Grad/s bei vollem Stick (nicht linear: bei Stick 556 nur ca. 16 Grad/s). Offen: Nullpunkt der Pan-Achse (relativ zur Einschaltlage?),
  Bedeutung von w3 (konstant 134), w4, w5 (konstant 256). **Pan/Lage am Geraet bestaetigt (goto 20 -> Telemetrie 20.0); Tilt/Roll-Vorzeichen noch nicht einzeln geprueft.**
- Unbekannte Befehle **nicht blind an den Gimbal senden**. Erst im Trace einer bekannten App-Aktion zuordnen.

## Mitschnitte erzeugen (iPhone -> Mac)
Wireshark auf dem Mac sieht die BLE-Verbindung iPhone <-> Gimbal nicht. Der Mitschnitt entsteht auf dem iPhone:
1. Apple-Bluetooth-Logging-Profil auf dem iPhone installieren (developer.apple.com > Profiles and Logs), neu starten.
2. **PacketLogger** aus "Additional Tools for Xcode" (Xcode selbst ist nicht nötig).
3. iPhone per Kabel anschließen. In PacketLogger **File > New iOS Trace** (nicht "New macOS Trace").
4. Ronin-App beenden, Capture starten, App öffnen und genau eine Aktion nach der anderen ausführen, dazwischen Pausen.
   Uhrzeiten notieren. Als `.pklg` speichern.
5. Suchfeld oben rechts filtert nur den **dekodierten Text**, nicht die Typ-Spalte. `Write` zeigt die Befehle des iPhones, `Handle Value` die Notifications.
6. Auswerten mit `tools/trace_overview.py` und `tools/trace_sticks.py`.

.pklg-Format (little-endian): `u32 len` (zählt Zeitstempel und Typ mit) | `u32 sec` | `u32 usec` | `u8 type` | Daten.
Typen: `0x02` ACL gesendet, `0x03` ACL empfangen, `0xFC` Log-Text. ATT-Opcodes: `0x52` Write Command, `0x12`/`0x13` Write Request/Response, `0x1B` Notification.

## Offene Punkte
0. `goto` bestaetigt fuer Pan und Tilt (2026-12-04). **Roll bei `goto` bewegt den Gimbal nicht** (Hypothese: der Gimbal laesst Roll-Fahrbefehle nicht zu; in der App gegenpruefen, ob Roll im Panorama-Modus ueberhaupt verstellbar ist). Offen: Pan-Nullpunkt klaeren (fest oder relativ zur Einschaltlage), Achsen-Keys des Push-Modus (0x14/15/16) einzeln zuordnen.
1. **Totzone/Anlaufschwelle** der Achsen ausmessen (Roll reagiert erst ab ca. 0.5, Tilt ab ca. 0.3). Roll links und Tilt runter am Geraet bestaetigen.
2. Weitere Funktionen mitschneiden: Follow-Modi, Sperren (Moduswechsel Foto/Video geschieht an der Kamera, nicht per BLE).
3. Telemetrie (Cset 0x04): Lage ist entschlüsselt, weitere Felder (Status, Akku) sind offen.
4. Aus `rs4_ctl.py` eine Bibliothek machen (DUML-Bau, Transport, CLI trennen). Die Dopplung zu `tools/duml.py` auflösen.
5. Tests: Golden-Tests aus dem Trace (alle Frames nachbauen), `selftest` deckt bisher nur zwei Frames ab.
6. Pan-Verhalten feinjustieren (Rampenform, Rate), Drehrichtung offiziell bestätigen.
