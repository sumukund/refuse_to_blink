# Eye tracker

Makes the round GC9A01A eye look at whoever is standing in front of the webcam.
This folder has nothing to do with the SvelteKit site.

- `tracker.py`: PC side. Reads the webcam, finds people with MediaPipe Pose, picks the
  biggest (closest) one and sends where their head is to the board over USB serial.
- `eye_follow/eye_follow.ino`: board side. The same eye drawing and blinking as before,
  plus a serial reader. It follows the PC's targets and goes back to random glances
  1.5 s after the last one (nobody in view, or the tracker isn't running).
- `run-tracker.bat`: double-click shortcut for the tracker.

Everything runs on this computer. Webcam frames are never saved or uploaded. The only
download is the pose model (about 6 MB, from Google's MediaPipe model server), fetched
into `models/` on the first run.

Protocol: one line per target, `x,y\n`, x in -30..30 and y in -20..20 (the pupil offsets the
sketch already uses; negative y is up).

## 1. Install (once)

The Python environment lives outside the repo so Vite's file watcher doesn't scan it.

```powershell
py -3.11 -m venv $env:USERPROFILE\.venvs\eye-tracker
```

```powershell
& $env:USERPROFILE\.venvs\eye-tracker\Scripts\python.exe -m pip install -r eye-tracker\requirements.txt
```

The sketch needs the Adafruit GC9A01A and Adafruit GFX libraries (already installed in
`Documents\Arduino\libraries` on this PC) and the esp32 board package.

## 2. Flash the sketch

Board: **Seeed XIAO ESP32S3**, which shows up as `USB Serial Device (COM40)`, USB ID `303A:1001`.

In the Arduino IDE: open `eye-tracker\eye_follow\eye_follow.ino`. Under Tools, set Board to
**XIAO_ESP32S3**, leave **USB CDC On Boot: Enabled** (the default), pick the port, then Upload.

Or from PowerShell, with the arduino-cli that comes with the IDE:

```powershell
& "C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe" compile --upload -p COM40 --fqbn esp32:esp32:XIAO_ESP32S3 eye-tracker\eye_follow
```

Quick check before running the tracker: open the Serial Monitor (line ending "New Line"),
type `30,0` and press Enter. The eye should look hard to one side, then start wandering
again 1.5 s later. **Close the Serial Monitor afterwards**: only one program can use the
port at a time.

## 3. Find the COM port

The tracker finds the board by itself (`--port auto`). To see what's connected:

```powershell
& $env:USERPROFILE\.venvs\eye-tracker\Scripts\python.exe eye-tracker\tracker.py --list-ports
```

You can also look in Device Manager under Ports (COM & LPT). The port number can change
if you use a different USB socket.

## 4. Run the tracker

Double-click `run-tracker.bat`, or:

```powershell
& $env:USERPROFILE\.venvs\eye-tracker\Scripts\python.exe eye-tracker\tracker.py
```

A preview window shows every detected person (the one being followed is green), a small
eye showing where the pupil is sent, and the serial status. Press `q` or Esc to quit, or
`m` to flip mirroring.

Settings are at the top of `tracker.py`. Each one can also be set on the command line:

| Option | Default | What it does |
| --- | --- | --- |
| `--port COM40` | `auto` | Serial port |
| `--camera 1` | `0` | Webcam index (`--list-cameras` lists them) |
| `--mirror` / `--no-mirror` | mirror on | Left/right direction, see step 5 |
| `--invert-y` | off | Up/down direction |
| `--smoothing 0.2` | `0.35` | Lower is smoother but slower to follow |
| `--x-gain 1.5` | `1.0` | Reach the full left/right range before the person reaches the frame edge |
| `--y-center 0.4` | `0.5` | Head height in the frame (0 = top) that counts as "look straight ahead" |
| `--no-preview` | preview on | Run without the window |
| `--dry-run` | off | Don't touch the serial port, only print targets |

## 5. Check the direction

Stand in front of the display and take a step to your right. The pupil should move toward
you, to your right. If it moves away from you, run with `--no-mirror` (or press `m` to
try it, then change `MIRROR` in `tracker.py`). The default (mirror on) is correct when the
webcam sits next to or on top of the display, facing the same way as the eye.

For up and down: crouch, and the eye should look down. If the eye looks too high or too low
overall, adjust `--y-center`. If up and down are swapped, use `--invert-y`.

## Troubleshooting

- **`can't open COM40 ... Access is denied`**: another program has the port open. Usually
  that's the Arduino IDE's Serial Monitor or Plotter, or an upload in progress. On this PC,
  the 3M MicroTouch touch-screen tool (`TwMonitor`) may also scan COM ports. Close it, or
  set it to leave COM40 alone. The tracker keeps retrying every 2 s.
- **`board not reading (flash eye_follow.ino?)`**: the port opened, but the board isn't
  reading. The old random-gaze sketch is probably still on it.
- **Camera not found**: check it's plugged in, run `--list-cameras`, and close other apps
  that use the webcam (Teams, Zoom, Camera).
- **The eye wanders while someone is in view**: watch the preview. If there's no box,
  improve the lighting or try `--min-confidence 0.3`.
