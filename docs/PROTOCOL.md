# Protocol notes: DJI RS4 mini (BLE)

Reconstructed by reverse engineering from Bluetooth captures of the Ronin app. We keep **verified** (proven by a
capture or tested on the device) strictly apart from **hypothesis**. Nothing here is documented by DJI.

The captures (`rs4_*.pklg`) are not in the repo (they contain device information, see `.gitignore`); the section
"Making captures" below explains how to record your own. Analyse them with `tools/trace_overview.py` and
`tools/trace_sticks.py`. The reference implementation of everything below is [`src/rs4/protocol.py`](../src/rs4/protocol.py).

## Connection quirks (all seen on the device)
- The gimbal accepts **only one connection**. Quit the Ronin app, and make sure the phone does not reconnect by itself
  (Bluetooth off on the phone).
- **Pairing** needs confirmation on the gimbal and on the computer. The macOS pairing persists afterwards.
- After pairing, macOS apparently keeps the gimbal connected itself. It then **no longer advertises**, and
  `BleakScanner` / `BleakClient(address)` report "not found". `rs4.transport.retrieve_known_macos()` is the fallback
  (CoreBluetooth `retrieveConnectedPeripheralsWithServices` and `retrievePeripheralsWithIdentifiers`, through the bleak
  internals `CentralManagerDelegate` and `BLEDevice(address, name, (peripheral, manager))`). It worked on the device.
  It depends on bleak internals: re-check after bleak updates. Alternative: System Settings > Bluetooth > (i) next to
  the gimbal > Disconnect.
- The terminal needs the macOS Bluetooth permission.

## Protocol (reconstructed from the captures)
### GATT
- Service `0000fff0-0000-1000-8000-00805f9b34fb`
- `fff4`: notify (gimbal -> host). In the capture value handle 0x0012, CCCD 0x0013 (the app writes `01 00`).
- `fff5`: write / write-without-response (host -> gimbal). In the capture handle 0x0015. The app uses **Write Command**.
- `fff3`: notify + write-without-response. Not used in the capture, meaning unknown.
- One ATT notification or write can contain several DUML frames in a row (`FrameBuffer` / `split_frames` handle this).

### Frame format (DUML, verified)
```
55 | LEN | 04|(LEN>>8) | CRC8 | SRC | DST | SEQ_L SEQ_H | TYPE | CSET | CID | PAYLOAD... | CRC16_L CRC16_H
```
- `LEN` = total frame length (13 + payload). The third byte was always `0x04` in the capture (all frames were shorter than 256 bytes).
  Hypothesis: the low 2 bits are the length high bits, the upper bits a version field. Untested for frames over 255 bytes.
- CRC8 over the first 3 bytes: init `0x77`, reflected polynomial `0x8C` (0x31 reflected).
- CRC16 over everything before the CRC bytes, appended little-endian: init `0x3692`, reflected polynomial `0x8408` (0x1021 reflected).
- **Proven:** all 1572 DUML frames in the capture (TX and RX) can be rebuilt byte for byte with these routines.
- `TYPE`: the app's TX commands use `0x40` (reply expected) or `0x00` (no reply, stick stream). Gimbal replies are in the `0x80` / `0x00` family.
  The exact meaning of the bits is not documented.
- The app uses one global sequence number across all frames. The SDK counts up on its own from 0x0100. The gimbal accepts that.

### Stick stream = control (verified)
- `SRC=0x00 DST=0x04 TYPE=0x00 CSET=0x04 CID=0x01`, about 15 Hz (50 to 85 ms apart in the capture).
- Payload 9 bytes: `<ch0:u16 ch1:u16 ch2:u16 0x0000 0x02>`, little-endian.
- Neutral **1024** (`0x0400`), range **364 to 1684**. Same convention as DJI remote controls.
- **ch2 = pan (yaw)**: right > 1024 (capture: ramp 1108, 1489, 1682, then hold at 1683), left < 1024 (ramp 966, 554, 364, hold).
  The app ramps in smoothly. On release a single neutral frame (all 1024) follows.
- **ch0 = tilt (verified from `rs4_tilt_up_down.pklg`):** up > 1024 (jump 1204, then 1683, hold), down < 1024 (ramp 1002, 753, 518, 405, 378, hold).
  Same shape as pan: ramp, hold, one neutral frame. ch1 and ch2 stayed at 1024.
- **ch1 = roll (verified from `rs4_roll_rechts_links.pklg`):** right > 1024 (ramp 1312, 1502, 1543, 1585, 1684, hold at 1684), left < 1024 (ramp 974, 671, 467, 364, hold at 364). ch0 and ch2 stayed at 1024.
- **Tested on the device:** `roll 0.5` moves the gimbal **right** (verified). `roll 0.1` and `roll 0.3` (stick value 1090 and 1222) did not move it,
  while `tilt 0.3` (1222) did (about 100 degrees up). Hypothesis: the roll axis has a larger dead zone or start threshold than tilt.
  Alternatively tilt was far up during the first roll tests. Measure the threshold more precisely.
- The last payload byte `0x02` and the two zero bytes before it: meaning unknown, constant in the capture.
- **Tested on the device:** pairing + `start_notify` on `fff4` + only these stick frames (no handshake, no keepalive) are enough to make the gimbal move.
  The direction of `pan +0.15` has not been explicitly confirmed.

### Actions (from `rs4_center_videostart_videostop_photo_photo.pklg`; frames rebuilt byte for byte, **confirmed on the device**)
All: source 0x02, type 0x40, the gimbal replies with the same Cset/Cid and payload `00`.
**Confirmed on the device (2026-12-04): `center`, `video-start`, `video-stop`, `photo`** (reply `00`, status byte 12 in 0x1C/0x01 becomes 02).
`photo` does nothing in video mode and `video-start` does nothing in photo mode: the camera must be in the right mode first.

| Action | Destination | Cset/Cid | Payload | Evidence |
|---|---|---|---|---|
| Center (recenter) | 0x04 | 0x04 / 0x4C | `fe 01` | the only such command, right after the first action started |
| Video start | 0xE4 | 0x1C / 0xA2 | `03 00` | 16:22:04, status 0x1C/0x01 byte 12 changes 00 -> 02 |
| Video stop | 0xE4 | 0x1C / 0xA2 | `04 00` | 6 s later, status byte back to 00 |
| Photo | 0xE4 | 0x1C / 0xA2 | `01 00` | 3 hits (16:22:15.9, :17.4, :20.1), 2 were expected, reason open |

- The gimbal reports camera status in Cset 0x1C / Cid 0x01 (56 bytes, from 0xE4). Byte 12 = recording (2) or not (0). Before the first photo a field at
  payload offset 23/24 also changed (`32 00` -> `e8 03`): probably the camera mode, meaning open.
- **Switching photo/video mode:** in the capture the app sends **no** BLE command for it. Between video stop (16:22:10) and the first photo (16:22:15.9) only the status field
  at payload offset 23/24 in 0x1C/0x01 changes (`32 00` -> `e8 03`, 16:22:15.65) without a preceding TX. The user switches the Sony camera (photo/video) **on the camera itself**;
  the app additionally switches its own mode. Hypothesis: the gimbal is only the trigger (1c/a2), the mode is purely the camera's business, and the field reports the camera mode.
  `Gimbal.camera` and the web UI show the recording byte and this field live (`decode_camera_status`), to cross-check while switching on the camera.

### Absolute positions (from `rs4_absolute.pklg`, panorama mode of the app; frames rebuilt byte for byte (9/9), **confirmed on the device 2026-12-04: `goto --pan-deg 20` moves to pan 20.0, telemetry agrees**)
- **Move command** `src 0x02 -> dst 0x04, type 0x40, Cset 0x04 / Cid 0x14`, payload 8 bytes `<yaw:i16 roll:i16 pitch:i16 ctrl:u8 time:u8>`.
  Angles in 0.1 degree, time in 0.1 s. Always ctrl=`0x05` in the capture (meaning unknown, probably flags absolute/axes) and time=`0x14` (2.0 s).
  The gimbal replies with payload `00` and moves. While dragging in the panorama window the app sends new targets about 3 times per second (2 s travel time each).
  Evidence: target yaw -1274 -> telemetry w2 -1275; target yaw 1079 -> w2 1079; target pitch -302 -> w0 -1498 (= 1800 - (-302) mod 3600).
- `rs4 goto --pan-deg X --tilt-deg Y --roll-deg Z --time S`: axes not given stay at the current attitude (from telemetry). Protection: pan +-180, tilt +-60, roll +-30, time 1 to 10 s.
  In the web UI as the "Move to absolute position" card and the map (WebSocket `{"goto": {pan, tilt, roll, time}}`); it stops the stick stream first.
- **Roll in `goto` does not move the gimbal** (hypothesis: the gimbal does not allow roll in this command; check in the app whether roll can be set in panorama mode at all).
- **Push mode** (axes follow your hand), Cset 0x04 / Cid 0x0F, payload `<key:u8 0x01 value:u8>`, three commands in a row with keys 0x14, 0x15, 0x16:
  off = `14 01 00`, `15 01 00`, `16 01 00`; on = `14 01 01`, `15 01 01`, `16 01 00`. Reply `00 <payload>`. Which key belongs to which axis is open
  (guess: 0x14 pan, 0x15 tilt, 0x16 roll). Built in as the actions `push-on` / `push-off` (3 frames each, byte for byte as in the capture, **confirmed on the device: push on/off works**).
- Cset 0x00 / Cid 0x34 `01 01 00 00 00 00` (to 0x04, about every 2 s, 3 times at the start of the panorama view): meaning unknown, probably "panorama view active".
  If `goto` does nothing on a device, this is the first candidate for a prerequisite.

### Other traffic in the capture (not decoded, interpretation = hypothesis)
- The app constantly asks **Cset 0x00 / Cid 0x01** (hypothesis: version/device query) of many destination modules (among them 0x04, 0x24, 0x26, 0x27,
  0x28, 0x2F, 0x30, 0x44, 0x46, 0x47, 0x67, 0x85, 0x87, 0xA5, 0xA7, 0xBF, 0xC4, 0xC5, 0xE5). The replies contain module names and
  the device string `DJI RS4 MINI-<part of the serial number>`.
- Periodically to `0xE5`: Cset 0x00/Cid 0x0E (empty, about 1/s), Cset 0x04/Cid 0x12 (payload starts `66 0C C0 1D 10 ...`), Cset 0x00/Cid 0x4F, 0x32, 0x71 and
  Cset 0x0D/Cid 0x01. Also Cset 0x06/Cid 0x48 to `0x49` (payload `01`) and Cset 0x07/Cid 0x30 to `0x49`.
- Notifications from the gimbal: often Cset 0x04/Cid 0x27 (about 300x), Cset 0x04/Cid 0x10 (about 100x), plus 0x04/0x05, 0x04/0x38, 0x04/0x1C, 0x04/0x64.
  Probably status and telemetry (angles?), **not evaluated**.
- **Attitude telemetry:** Cset 0x04 / Cid 0x05, from the gimbal about **1 Hz**, payload starts with three int16 LE (w0, w1, w2) in **0.1 degree**.
  Mapping (proven by `rs4_absolute.pklg`: telemetry lands exactly on the targets of move command 04/14): **w2 = pan**, **w1 = roll** (limit about +-30 degrees),
  **w0 = 1800 - pitch** (tilt, modulo 3600; up = pitch positive = w0 falls). Conversion: `rs4.protocol.attitude_from_raw()` -> (pan, tilt, roll) in degrees.
  Pan rate in the capture: about 32 degrees/s at full stick (not linear: at stick 556 only about 16 degrees/s). Open: zero point of the pan axis (relative to the power-on position?),
  meaning of w3 (constant 134), w4, w5 (constant 256). **Pan/attitude confirmed on the device (goto 20 -> telemetry 20.0); tilt/roll signs not individually checked yet.**
- Do **not send unknown commands blindly** to the gimbal. First match them to a known app action in a capture.

## Making captures (iPhone -> Mac)
Wireshark on the Mac cannot see the BLE connection iPhone <-> gimbal. The capture is made on the iPhone:
1. Install the Apple Bluetooth logging profile on the iPhone (developer.apple.com > Profiles and Logs), restart.
2. **PacketLogger** from "Additional Tools for Xcode" (Xcode itself is not needed).
3. Connect the iPhone by cable. In PacketLogger **File > New iOS Trace** (not "New macOS Trace").
4. Quit the Ronin app, start the capture, open the app and do exactly one action after the other with pauses in between.
   Note the times. Save as `.pklg`.
5. The search field at the top right only filters the **decoded text**, not the type column. `Write` shows the iPhone's commands, `Handle Value` the notifications.
6. Analyse with `tools/trace_overview.py` and `tools/trace_sticks.py`.

`.pklg` format (little-endian): `u32 len` (includes timestamp and type) | `u32 sec` | `u32 usec` | `u8 type` | data.
Types: `0x02` ACL sent, `0x03` ACL received, `0xFC` log text. ATT opcodes: `0x52` Write Command, `0x12`/`0x13` Write Request/Response, `0x1B` Notification.

## Open points
0. `goto` confirmed for pan and tilt (2026-12-04). **Roll in `goto` does not move the gimbal** (hypothesis above). Open: pin down the pan zero point (fixed or relative to the power-on position), assign the push mode axis keys (0x14/15/16) individually.
1. Measure the **dead zone / start threshold** of the axes (roll reacts from about 0.5, tilt from about 0.3). Confirm roll left and tilt down on the device.
2. Capture more functions: follow modes, locking (photo/video mode switching happens on the camera, not over BLE).
3. Telemetry (Cset 0x04): attitude is decoded, other fields (status, battery) are open.
4. Fine-tune pan behaviour (ramp shape, rate), confirm the direction officially.
