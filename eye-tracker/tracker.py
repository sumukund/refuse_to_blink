"""Liberating Spaces eye tracker (PC side).

Reads the webcam, finds the main person with MediaPipe Pose (runs locally,
no frames leave this computer), turns where their head is into a pupil target
and sends it to the round-display eye over USB serial as "x,y\\n"
(x in -30..30, y in -20..20). The board sketch is eye_follow/eye_follow.ino.

When nobody is in view, nothing is sent and the eye goes back to its random
gaze after ~1.5 s.

Run:  python tracker.py                 (auto-detects the board's COM port)
      python tracker.py --port COM40 --camera 1 --no-mirror
      python tracker.py --list-ports    /  --list-cameras
      python tracker.py --help          for every option

Preview keys: q or Esc = quit, m = flip mirroring.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Settings. Edit these, or override any of them on the command line.
# ---------------------------------------------------------------------------
SERIAL_PORT = "auto"   # "auto" finds the XIAO / Espressif board, or set e.g. "COM40"
BAUD = 115200          # ignored by native-USB boards, needed for USB-UART boards
CAMERA_INDEX = 0       # 0 = first webcam; use --list-cameras to see the others
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480

# Mirroring decides whether the eye looks left or right. True is right when the
# webcam sits beside/above the display and faces the same way the eye does:
# the preview is then a "mirror" view, and someone on the right of the preview
# makes the pupil move right on the display. If the eye looks away from you
# instead of at you, flip this (or press m in the preview).
MIRROR = True
INVERT_Y = False       # flip if the eye looks down when you stand tall

SMOOTHING = 0.35       # 0..1. Weight of each new reading: lower = smoother but laggier
DEADBAND = 0.75        # ignore target wobble smaller than this (in pupil units)
X_GAIN = 1.0           # >1 reaches the full -30..30 before the person hits the frame edge
Y_GAIN = 1.0
Y_CENTER = 0.5         # head height in the frame (0 = top, 1 = bottom) that means "look straight"

MAX_PEOPLE = 4         # how many people MediaPipe looks for; the biggest/closest wins
MIN_CONFIDENCE = 0.5
SEND_HZ = 30           # max messages per second to the board
SHOW_PREVIEW = True

X_RANGE = 30           # must match the sketch: targetX in -30..30
Y_RANGE = 20           #                        targetY in -20..20
LOST_RESET_S = 1.0     # after losing everyone this long, snap (don't glide) to the next person

HERE = Path(__file__).resolve().parent
MODEL_PATH = HERE / "models" / "pose_landmarker_lite.task"
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    "pose_landmarker_lite/float16/latest/pose_landmarker_lite.task"
)

# USB vendor IDs used to auto-detect the board, best match first.
KNOWN_BOARD_VIDS = {
    0x303A: "Espressif native USB (XIAO ESP32S3/C3/C6)",
    0x2886: "Seeed (XIAO SAMD21/RP2040)",
    0x2E8A: "Raspberry Pi RP2040",
    0x1A86: "CH340 USB-serial",
    0x10C4: "CP210x USB-serial",
    0x0403: "FTDI USB-serial",
}

# MediaPipe pose landmark indices
HEAD_POINTS = (0, 2, 5, 7, 8)   # nose, eyes, ears
SHOULDERS = (11, 12)

os.environ.setdefault("GLOG_minloglevel", "2")        # quieter MediaPipe logs
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")    # quieter camera-probing warnings
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")  # faster webcam open on Windows


# ---------------------------------------------------------------------------
# Serial link to the board
# ---------------------------------------------------------------------------
def find_board_port() -> str | None:
    from serial.tools import list_ports

    ports = [p for p in list_ports.comports() if p.vid is not None]
    for vid in KNOWN_BOARD_VIDS:
        for p in ports:
            if p.vid == vid:
                return p.device
    return ports[0].device if len(ports) == 1 else None


def list_ports() -> None:
    from serial.tools import list_ports as lp

    ports = list(lp.comports())
    if not ports:
        print("No serial ports found.")
    for p in ports:
        vid = f"{p.vid:04X}:{p.pid:04X}" if p.vid is not None else "----:----"
        hint = KNOWN_BOARD_VIDS.get(p.vid, "")
        print(f"{p.device:8} {vid}  {p.description}  {hint}")
    print(f"Auto-detect would pick: {find_board_port() or 'nothing'}")


class EyeLink:
    """Sends "x,y" lines to the board, reconnecting if it is unplugged."""

    RETRY_S = 2.0

    def __init__(self, port: str, baud: int, enabled: bool) -> None:
        self.port_setting = port
        self.baud = baud
        self.enabled = enabled
        self.ser = None
        self.port = None
        self.next_retry = 0.0
        self.sent = 0
        self.timeouts = 0
        self.status = "dry run (not sending)" if not enabled else "not connected"

    def _open(self) -> None:
        import serial

        port = find_board_port() if self.port_setting.lower() == "auto" else self.port_setting
        if port is None:
            self.status = "no board found (try --list-ports / --port COMx)"
            return
        # serial_for_url also accepts test URLs such as "loop://".
        ser = serial.serial_for_url(port, do_not_open=True)
        ser.baudrate = self.baud
        ser.write_timeout = 0.1
        # Keep DTR/RTS low: toggling them can reset an ESP32 or drop it into
        # its bootloader, which would freeze the eye.
        ser.dtr = False
        ser.rts = False
        try:
            ser.open()
        except serial.SerialException as exc:
            self.status = f"{port}: can't open ({exc.__class__.__name__}; is the Serial Monitor open?)"
            return
        self.ser, self.port = ser, port
        self.status = f"{port} connected"
        print(f"[serial] connected to {port}")

    def send(self, x: int, y: int) -> None:
        if not self.enabled:
            return
        import serial

        now = time.monotonic()
        if self.ser is None:
            if now < self.next_retry:
                return
            self._open()
            if self.ser is None:
                self.next_retry = now + self.RETRY_S
                return
        try:
            self.ser.write(f"{x},{y}\n".encode("ascii"))
            self.sent += 1
            self.status = f"{self.port} sending"
        except serial.SerialTimeoutException:
            # The board isn't reading (old sketch still flashed?). Drop this one.
            self.timeouts += 1
            self.status = f"{self.port}: board not reading (flash eye_follow.ino?)"
        except (serial.SerialException, OSError) as exc:
            print(f"[serial] lost {self.port}: {exc}")
            self.close()
            self.status = "disconnected, retrying"
            self.next_retry = now + self.RETRY_S

    def close(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None


# ---------------------------------------------------------------------------
# Camera / test source
# ---------------------------------------------------------------------------
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def open_camera(index: int):
    """Opens a webcam by index, trying the Windows capture backends in turn."""
    import cv2

    if sys.platform == "win32":
        backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF]
    elif sys.platform == "darwin":
        # Select Apple's camera backend explicitly. CAP_ANY can pick a backend
        # that doesn't expose the built-in FaceTime camera on some macOS setups.
        backends = [cv2.CAP_AVFOUNDATION, cv2.CAP_ANY]
    else:
        backends = [cv2.CAP_ANY]
    for backend in backends:
        cap = cv2.VideoCapture(index, backend)
        if cap.isOpened():
            return cap
        cap.release()
    return None


class FrameSource:
    def __init__(self, camera: int, source: str | None, width: int, height: int) -> None:
        import cv2

        self.cv2 = cv2
        self.camera, self.source = camera, source
        self.width, self.height = width, height
        self.cap = None
        self.still = None
        self.fails = 0
        if source and Path(source).suffix.lower() in IMAGE_EXTS:
            self.still = cv2.imread(source)
            if self.still is None:
                sys.exit(f"Can't read image {source}")
        else:
            self._open()

    def _open(self) -> None:
        cv2 = self.cv2
        if self.source:
            self.cap = cv2.VideoCapture(self.source)
        else:
            self.cap = open_camera(self.camera)
            if self.cap is not None:
                self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        if self.cap is None or not self.cap.isOpened():
            what = self.source or f"camera {self.camera}"
            print(f"[camera] can't open {what} (plugged in? try --list-cameras)")

    def read(self):
        if self.still is not None:
            return self.still.copy()
        ok, frame = self.cap.read() if self.cap is not None else (False, None)
        if ok:
            self.fails = 0
            return frame
        if self.source:  # video file: loop it
            self.cap.set(self.cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
            return frame if ok else None
        self.fails += 1
        if self.fails in (1, 30) or self.fails % 300 == 0:
            print(f"[camera] no frame from camera {self.camera}; retrying")
        if self.fails % 30 == 0:  # webcam unplugged? reopen it
            self.release()
            self._open()
        time.sleep(0.03)
        return None

    def release(self) -> None:
        if self.cap is not None:
            self.cap.release()


def list_cameras(max_index: int = 6) -> None:
    found = False
    for i in range(max_index):
        cap = open_camera(i)
        if cap is not None:
            ok, frame = cap.read()
            size = f"{frame.shape[1]}x{frame.shape[0]}" if ok else "opens, but no frame"
            print(f"camera {i}: {size}")
            found = True
            cap.release()
    if not found:
        print("No cameras found. Is the webcam plugged in?")


# ---------------------------------------------------------------------------
# Person detection
# ---------------------------------------------------------------------------
@dataclass
class Person:
    box: tuple[float, float, float, float]   # x0, y0, x1, y1, normalized 0..1
    head: tuple[float, float]                # normalized 0..1
    area: float


@contextlib.contextmanager
def quiet_native_stderr():
    """Hides the C++ log spam MediaPipe prints while loading/closing the model.
    Python errors still show: they are raised, not printed, inside this block."""
    sys.stderr.flush()
    saved = os.dup(2)
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 2)
    try:
        yield
    finally:
        os.dup2(saved, 2)
        os.close(devnull)
        os.close(saved)


def ensure_model(path: Path) -> Path:
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[model] downloading pose model (~6 MB, one time) to {path}")
    tmp = path.with_suffix(".part")
    urllib.request.urlretrieve(MODEL_URL, tmp)
    tmp.replace(path)
    return path


class PersonDetector:
    def __init__(self, model_path: Path, max_people: int, min_conf: float) -> None:
        with quiet_native_stderr():
            import mediapipe as mp
            from mediapipe.tasks import python as mp_tasks
            from mediapipe.tasks.python import vision

        self.mp = mp
        options = vision.PoseLandmarkerOptions(
            # Pass the bytes, not the path: avoids path issues on Windows.
            base_options=mp_tasks.BaseOptions(model_asset_buffer=model_path.read_bytes()),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=max_people,
            min_pose_detection_confidence=min_conf,
            min_pose_presence_confidence=min_conf,
            min_tracking_confidence=min_conf,
        )
        with quiet_native_stderr():
            self.landmarker = vision.PoseLandmarker.create_from_options(options)
        self.last_ts = -1
        self.first = True

    def detect(self, frame_bgr) -> list[Person]:
        import cv2

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb)
        ts = max(int(time.monotonic() * 1000), self.last_ts + 1)  # must strictly increase
        self.last_ts = ts
        if self.first:  # the first call logs a harmless warning too
            with quiet_native_stderr():
                result = self.landmarker.detect_for_video(image, ts)
            self.first = False
        else:
            result = self.landmarker.detect_for_video(image, ts)

        people = []
        for lms in result.pose_landmarks:
            seen = [lm for lm in lms if lm.visibility > 0.5 and 0 <= lm.x <= 1 and 0 <= lm.y <= 1]
            if len(seen) < 3:
                continue
            x0, x1 = min(l.x for l in seen), max(l.x for l in seen)
            y0, y1 = min(l.y for l in seen), max(l.y for l in seen)

            head = [lms[i] for i in HEAD_POINTS if lms[i].visibility > 0.5]
            shoulders = [lms[i] for i in SHOULDERS if lms[i].visibility > 0.5]
            if head:
                hx = sum(l.x for l in head) / len(head)
                hy = sum(l.y for l in head) / len(head)
            elif len(shoulders) == 2:  # facing away / head cut off: aim above the shoulders
                a, b = shoulders
                hx = (a.x + b.x) / 2
                hy = (a.y + b.y) / 2 - 0.5 * abs(a.x - b.x)
            else:
                hx, hy = (x0 + x1) / 2, y0
            if len(shoulders) == 2:  # landmarks stop at the eyes; stretch the box over the head
                neck = (shoulders[0].y + shoulders[1].y) / 2 - hy
                y0 = max(0.0, min(y0, hy - 0.8 * neck))
            people.append(Person((x0, y0, x1, y1), (hx, hy), (x1 - x0) * (y1 - y0)))
        return people

    def close(self) -> None:
        with quiet_native_stderr():
            self.landmarker.close()


def pick_main(people: list[Person], prev_head: tuple[float, float] | None) -> Person | None:
    """Biggest (usually closest) person, with a bonus for whoever we were already
    following so the eye doesn't flick between two similar-sized people."""
    def score(p: Person) -> float:
        s = p.area
        if prev_head and math.dist(p.head, prev_head) < 0.15:
            s *= 1.5
        return s

    return max(people, key=score, default=None)


def to_target(head: tuple[float, float], cfg) -> tuple[float, float]:
    hx, hy = head
    x = (hx - 0.5) * 2 * cfg.x_gain * X_RANGE
    y = (hy - cfg.y_center) * 2 * cfg.y_gain * Y_RANGE
    if cfg.invert_y:
        y = -y
    return max(-X_RANGE, min(X_RANGE, x)), max(-Y_RANGE, min(Y_RANGE, y))


# ---------------------------------------------------------------------------
# Preview drawing
# ---------------------------------------------------------------------------
def draw_preview(frame, people, main, target, link, fps, mirror):
    import cv2

    h, w = frame.shape[:2]
    for p in people:
        x0, y0, x1, y1 = p.box
        color = (0, 220, 0) if p is main else (160, 160, 160)
        cv2.rectangle(frame, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), color, 2)
        cv2.circle(frame, (int(p.head[0] * w), int(p.head[1] * h)), 6, color, -1)

    # Mini eye: where the pupil is being sent, as seen on the display.
    cx, cy, r = w - 60, 60, 45
    cv2.circle(frame, (cx, cy), r, (140, 60, 0), -1)
    if target is not None:
        px = int(cx + target[0] / X_RANGE * (r - 15))
        py = int(cy + target[1] / Y_RANGE * (r - 15))
        cv2.circle(frame, (px, py), 13, (255, 255, 255), -1)
        cv2.circle(frame, (px, py), 7, (0, 0, 0), -1)

    lines = [
        f"target: {target[0]:+d},{target[1]:+d}" if target else "target: nobody (eye wanders)",
        f"people: {len(people)}   fps: {fps:4.1f}   mirror: {'on' if mirror else 'off'} (m)",
        f"serial: {link.status}",
    ]
    top = h - 8 - 22 * len(lines)
    shade = frame[top:h].copy()
    cv2.rectangle(shade, (0, 0), (w, h - top), (0, 0, 0), -1)
    cv2.addWeighted(shade, 0.55, frame[top:h], 0.45, 0, dst=frame[top:h])
    for i, text in enumerate(lines):
        y = top + 20 + 22 * i
        cv2.putText(frame, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.imshow("eye tracker (q to quit)", frame)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
def parse_args():
    ap = argparse.ArgumentParser(description="Make the round-display eye look at the person in front of the webcam.")
    ap.add_argument("--port", default=SERIAL_PORT, help=f'COM port, or "auto" (default: {SERIAL_PORT})')
    ap.add_argument("--baud", type=int, default=BAUD)
    ap.add_argument("--camera", type=int, default=CAMERA_INDEX, help=f"webcam index (default: {CAMERA_INDEX})")
    ap.add_argument("--width", type=int, default=CAMERA_WIDTH)
    ap.add_argument("--height", type=int, default=CAMERA_HEIGHT)
    ap.add_argument("--mirror", action=argparse.BooleanOptionalAction, default=MIRROR,
                    help="flip the camera image left-right (see MIRROR in the script)")
    ap.add_argument("--invert-y", action=argparse.BooleanOptionalAction, default=INVERT_Y)
    ap.add_argument("--smoothing", type=float, default=SMOOTHING, help="0..1, lower = smoother")
    ap.add_argument("--deadband", type=float, default=DEADBAND)
    ap.add_argument("--x-gain", type=float, default=X_GAIN)
    ap.add_argument("--y-gain", type=float, default=Y_GAIN)
    ap.add_argument("--y-center", type=float, default=Y_CENTER)
    ap.add_argument("--max-people", type=int, default=MAX_PEOPLE)
    ap.add_argument("--min-confidence", type=float, default=MIN_CONFIDENCE)
    ap.add_argument("--send-hz", type=float, default=SEND_HZ)
    ap.add_argument("--preview", action=argparse.BooleanOptionalAction, default=SHOW_PREVIEW,
                    help="show the camera window with detection boxes")
    ap.add_argument("--dry-run", action="store_true", help="don't open the serial port, just print targets")
    ap.add_argument("--source", help="video or image file to use instead of the webcam (for testing)")
    ap.add_argument("--model", type=Path, default=MODEL_PATH)
    ap.add_argument("--run-seconds", type=float, default=0, help="quit after this long (0 = run forever)")
    ap.add_argument("--list-ports", action="store_true", help="list serial ports and exit")
    ap.add_argument("--list-cameras", action="store_true", help="list webcams and exit")
    return ap.parse_args()


def main() -> None:
    cfg = parse_args()
    if cfg.list_ports:
        return list_ports()
    if cfg.list_cameras:
        return list_cameras()

    import cv2

    cfg.smoothing = min(1.0, max(0.01, cfg.smoothing))
    detector = PersonDetector(ensure_model(cfg.model), cfg.max_people, cfg.min_confidence)
    source = FrameSource(cfg.camera, cfg.source, cfg.width, cfg.height)
    link = EyeLink(cfg.port, cfg.baud, enabled=not cfg.dry_run)
    mirror = cfg.mirror

    smooth = None            # smoothed (x, y) target, floats
    sent = None              # last (x, y) ints after the deadband
    prev_head = None
    last_seen = 0.0
    last_send = 0.0
    last_log = time.monotonic()
    frames, fps, fps_t0 = 0, 0.0, time.monotonic()
    started = time.monotonic()
    print("Tracking. " + ("Press q in the preview to quit." if cfg.preview else "Ctrl+C to quit."))

    try:
        while True:
            frame = source.read()
            now = time.monotonic()
            if cfg.run_seconds and now - started > cfg.run_seconds:
                break
            if frame is None:
                continue
            if mirror:
                frame = cv2.flip(frame, 1)

            people = detector.detect(frame)
            main_p = pick_main(people, prev_head)
            target = None
            if main_p is not None:
                prev_head = main_p.head
                raw = to_target(main_p.head, cfg)
                if smooth is None or now - last_seen > LOST_RESET_S:
                    smooth = raw
                else:
                    a = cfg.smoothing
                    smooth = (smooth[0] + a * (raw[0] - smooth[0]), smooth[1] + a * (raw[1] - smooth[1]))
                last_seen = now
                if sent is None or max(abs(smooth[0] - sent[0]), abs(smooth[1] - sent[1])) >= cfg.deadband:
                    sent = (round(smooth[0]), round(smooth[1]))
                target = sent
                if now - last_send >= 1.0 / cfg.send_hz:
                    link.send(*sent)
                    last_send = now
            elif now - last_seen > LOST_RESET_S:
                prev_head = None

            frames += 1
            if now - fps_t0 >= 1.0:
                fps, frames, fps_t0 = frames / (now - fps_t0), 0, now
            if now - last_log >= 1.0:
                who = f"target {target[0]:+3d},{target[1]:+3d}" if target else "nobody in view"
                print(f"[{now - started:6.1f}s] people={len(people)} {who}  fps={fps:4.1f}  "
                      f"serial: {link.status} (sent {link.sent})")
                last_log = now

            if cfg.preview:
                draw_preview(frame, people, main_p, target, link, fps, mirror)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break
                if key == ord("m"):
                    mirror = not mirror
                    print(f"mirror is now {'on' if mirror else 'off'} "
                          f"(make it stick with MIRROR = {mirror} or --{'' if mirror else 'no-'}mirror)")
                if cv2.getWindowProperty("eye tracker (q to quit)", cv2.WND_PROP_VISIBLE) < 1:
                    break
    except KeyboardInterrupt:
        pass
    finally:
        link.close()
        source.release()
        detector.close()
        if cfg.preview:
            cv2.destroyAllWindows()
        print(f"Stopped. Sent {link.sent} targets.")


if __name__ == "__main__":
    main()
