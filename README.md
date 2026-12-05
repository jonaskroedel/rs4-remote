# rs4-remote: control the DJI RS4 mini over Bluetooth, without the Ronin app

A Python SDK, command line and web UI for the DJI RS4 mini gimbal over Bluetooth LE. The protocol (DUML over GATT `fff0`)
was reconstructed from Bluetooth captures of the Ronin app.

> **Status 2026-12-04, tested on the device:** pan, tilt, roll (stick control), absolute positions (`goto`, pan and tilt),
> center, video start/stop, photo, push mode, attitude telemetry, face tracker.
> **Roll in `goto` does not move the gimbal** (probably not allowed by the gimbal, not yet checked).
> This is reverse engineered: what is only a hypothesis is marked in [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Quick start

```bash
pip install rs4-remote            # or from a checkout: pip install -e .
rs4 web --simulate --open         # try the web UI with a built-in fake gimbal, no hardware needed
```

With the real gimbal (first time: pair it, confirm on the gimbal and on the computer; quit the Ronin app and switch Bluetooth off on the phone, the gimbal accepts only one connection):

```bash
rs4 web --open                    # finds the gimbal by name and remembers it for next time
rs4 status                        # connect and print the attitude
rs4 goto --pan-deg 30 --tilt-deg 10
rs4 photo
```

Out of the box: no address needed (the last successful gimbal is remembered in `~/.config/rs4`, or set `RS4_ADDRESS`),
speed capped at ±0.5, soft ramps, a deadman and a neutral frame on exit. On macOS the terminal needs the Bluetooth permission.

## Python SDK

```python
import asyncio, rs4

async def main():
    async with rs4.Gimbal() as g:                  # rs4.Gimbal(simulate=True) needs no hardware
        await g.goto(pan=45, tilt=10)              # absolute move, waits until it arrived
        await g.move(pan=0.2, seconds=1.5)         # virtual stick: -1..+1, capped by max_speed
        print(await g.wait_attitude())             # Attitude(pan=..., tilt=..., roll=...)
        await g.photo()                            # also: center(), start_recording(), stop_recording(), push_mode(True)

asyncio.run(main())
```

No asyncio? `rs4.SyncGimbal()` has the same methods as blocking calls:

```python
with rs4.SyncGimbal(simulate=True) as g:
    g.goto(pan=45)
```

More in [examples/](examples/). Errors derive from `rs4.Rs4Error` (`DeviceNotFound`, `NotConnected`, `AttitudeUnavailable`).
Directions: pan right +, tilt up +, roll right +. Limits for `goto`: pan ±180°, tilt ±60°, roll ±30°, duration 1 to 10 s.

`rs4.protocol` holds the pure frame building and parsing (no I/O) if you want to bring your own transport.

## Command line

`rs4 --help` lists everything: `scan`, `status`, `web`, `pan|tilt|roll <speed>`, `goto`, `center`, `video-start`, `video-stop`,
`photo`, `push-on`, `push-off`, `listen`, `selftest`, `forget`. Add `--simulate` to any command to try it without hardware,
`--address <id>` to pick a specific gimbal (on macOS a CoreBluetooth UUID that is valid for that Mac only; `rs4 scan` shows it).

## Web UI

`rs4 web` serves a UI on `http://localhost:8765` (use `localhost`, not `127.0.0.1`: Safari only grants the camera in secure contexts).

| Area | Function |
|---|---|
| Camera image | A Sony camera in USB streaming mode as a webcam (UVC), runs in the browser |
| Face tracker | Face detection in the browser (MediaPipe), the gimbal follows the largest face |
| Joystick, roll slider | Pan/tilt joystick, roll slider; keys: arrows, `A`/`D`, space = stop |
| Actions | Center, video start/stop, photo, push mode on/off |
| Map | Click a pan (−180…180) / tilt (−60…60) position to go there; green dot = current attitude |
| Absolute move | Number fields, duration 1 to 10 s |

**Safety:** speed capped on the server (`--max-speed`, default 0.5), soft ramp, deadman (0.5 s without a browser message or a hidden tab = neutral),
always neutral on exit. The server listens on `127.0.0.1` only and checks the WebSocket origin. Do not bind it to `0.0.0.0` without adding authentication.

The face tracker loads its library and model from `cdn.jsdelivr.net` and `storage.googleapis.com` the first time you switch it on (internet needed, nothing of it is in the repo).

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                      # protocol golden tests, simulator, web server (no Bluetooth needed)
rs4 web --simulate --dev    # --dev: live reload of the frontend files
```

```
src/rs4/protocol.py    DUML frames, stick stream, goto, actions, telemetry (pure, no I/O)
src/rs4/transport.py   BleTransport (bleak) and SimulatedTransport
src/rs4/gimbal.py      Gimbal (async) and SyncGimbal: ramp, deadman, actions, goto
src/rs4/server.py      web UI server (aiohttp + WebSocket)
src/rs4/cli.py         the `rs4` command
src/rs4/web/           frontend (index.html, css/, js/ ES modules, no build step)
tools/                 analysis of .pklg captures (parser, stick stream, overview)
docs/PROTOCOL.md      protocol notes, verified vs hypothesis, open points
examples/              small scripts
```

WebSocket protocol (JSON):

| Direction | Message |
|---|---|
| Browser → server | `{"pan":x,"tilt":y,"roll":z}` wanted velocities (heartbeat every 100 ms), `{"stop":true}`, `{"action":"center"}`, `{"goto":{"pan":..,"tilt":..,"roll":..,"time":..}}` |
| Server → browser | `{"t":"state",...}` changed fields only (status, attitude, camera status), `{"t":"stats",...}` counters 2×/s, `{"t":"reload","kind":"css"\|"page"}` |

### Captures (iPhone → Mac)

Captures (`.pklg`) stay local and are excluded by `.gitignore`: they contain device information (iPhone model, gimbal name, Bluetooth addresses).
How to record and analyse them is in [docs/PROTOCOL.md](docs/PROTOCOL.md); analyse with `python3 tools/trace_overview.py <file.pklg>` and `tools/trace_sticks.py`.

## License

[GPL-3.0](LICENSE). Changes you distribute must also be released under the GPL.
Pull requests are welcome; by contributing you agree that your contribution is under the same license.

## Legal

Reverse engineering for interoperability with your own device. No DJI firmware or app files in the repo.
Not affiliated with or endorsed by DJI. Use at your own risk; start gimbal tests with free axes and small values.
