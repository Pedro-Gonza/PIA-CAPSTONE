"""
USB camera (Logitech C920) grabbed continuously in a background thread.

The newest frame is always kept, so a photo can be picked as "the first frame captured
at least SETTLE seconds after the ESP32 said K". If the camera is unplugged the thread
keeps retrying, so plugging it back in recovers without restarting the program.
"""

import sys
import threading
import time

import cv2

IS_WIN = sys.platform.startswith("win")


# property name -> OpenCV id, applied in this order (the order matters on DirectShow)
LOCK_PROPS = [
    ("autofocus", cv2.CAP_PROP_AUTOFOCUS),
    ("focus", cv2.CAP_PROP_FOCUS),
    ("auto_exposure", cv2.CAP_PROP_AUTO_EXPOSURE),
    ("exposure", cv2.CAP_PROP_EXPOSURE),
    ("gain", cv2.CAP_PROP_GAIN),
    ("auto_wb", cv2.CAP_PROP_AUTO_WB),
    ("wb_temperature", cv2.CAP_PROP_WB_TEMPERATURE),
]


def apply_lock(cap, lock):
    """Turn the C920's automatic focus / exposure / white balance off and set fixed values.
    Must run every time the camera is opened: the C920 can reset itself when reopened.
    Returns {name: (wanted, read_back)}."""
    report = {}
    for name, prop in LOCK_PROPS:
        if name not in lock or lock[name] is None:
            continue
        try:
            cap.set(prop, float(lock[name]))
        except Exception:
            pass
    for _ in range(int(lock.get("warmup_frames", 15))):      # let the settings take effect
        cap.read()
    for name, prop in LOCK_PROPS:
        if name in lock and lock[name] is not None:
            try:
                report[name] = (float(lock[name]), float(cap.get(prop)))
            except Exception:
                report[name] = (float(lock[name]), float("nan"))
    return report


class Camera:
    def __init__(self, events, width=1920, height=1080, fps=30, lock=None):
        self.events = events
        self.req = (width, height, fps)
        self.lock = lock or {}
        self.lock_report = {}
        self._cond = threading.Condition()
        self._frame, self._t, self._n = None, 0.0, 0
        self._stop = threading.Event()
        self._thread = None
        self.running = False
        self.fps = 0.0
        self.resolution = None
        self.index = 0

    def start(self, index):
        self.stop()
        self.index = index
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, args=(index,), name="camera", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th, self._thread = self._thread, None
        if th is not None and th is not threading.current_thread():
            th.join(timeout=3.0)

    def latest(self):
        with self._cond:
            return self._frame, self._n

    def stats(self):
        """(running, fps, seconds since last frame or None, (w, h) or None)"""
        with self._cond:
            age = time.monotonic() - self._t if self._frame is not None else None
        return self.running, self.fps, age, self.resolution

    def frame_after(self, t0, timeout):
        """Copy of the first frame captured after monotonic time t0 (None on timeout)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._frame is None or self._t <= t0:
                rem = deadline - time.monotonic()
                if rem <= 0 or not self.running:
                    return None
                self._cond.wait(rem)
            return self._frame.copy()

    # ------------------------------------------------------------------
    def _loop(self, index):
        warned = False
        while not self._stop.is_set():
            ok = self._run(index, quiet=warned)
            if self._stop.is_set():
                break
            warned = warned or not ok
            self._stop.wait(3.0)          # retry (camera unplugged / busy)

    def _run(self, index, quiet=False):
        backend = cv2.CAP_DSHOW if IS_WIN else cv2.CAP_ANY
        cap = cv2.VideoCapture(index, backend)
        try:
            if not cap.isOpened():
                if not quiet:
                    self.events.put(("cam", False, f"Camera {index} not found - retrying"))
                return False
            w, h, fps = self.req
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            cap.set(cv2.CAP_PROP_FPS, fps)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if self.lock.get("enabled", True):
                self.lock_report = apply_lock(cap, self.lock)
                off = [n for n, (want, got) in self.lock_report.items() if got == got and abs(want - got) > 0.01]
                txt = ", ".join(f"{n}={got:g}" for n, (_, got) in self.lock_report.items())
                self.events.put(("cam_lock", not off, f"Camera settings locked: {txt}" +
                                 (f"  (driver did not accept: {', '.join(off)})" if off else "")))
            ok, frame = cap.read()
            if not ok:
                if not quiet:
                    self.events.put(("cam", False, f"Camera {index} opened but gives no image - retrying"))
                return False
            self.resolution = (frame.shape[1], frame.shape[0])
            self.running = True
            self.events.put(("cam", True, f"Camera {index} ({self.resolution[0]}x{self.resolution[1]})"))
            fails, frames, last = 0, 0, time.monotonic()
            while not self._stop.is_set():
                ok, frame = cap.read()
                now = time.monotonic()
                if not ok:
                    fails += 1
                    if fails > 50:
                        self.events.put(("cam", False, "Camera lost - retrying"))
                        return False
                    time.sleep(0.02)
                    continue
                fails = 0
                with self._cond:
                    self._frame, self._t = frame, now
                    self._n += 1
                    self._cond.notify_all()
                frames += 1
                if now - last >= 1.0:
                    self.fps, frames, last = frames / (now - last), 0, now
            return True
        except Exception as e:
            self.events.put(("cam", False, f"Camera error: {e}"))
            return False
        finally:
            with self._cond:
                self.running = False
                self._frame = None
                self._cond.notify_all()
            self.fps = 0.0
            try:
                cap.release()
            except Exception:
                pass


class Saver:
    """Grabs the photo for each 'K' off the GUI thread and writes it to disk."""

    def __init__(self, events, jpeg_quality=95, settle_s=0.15):
        self.events = events
        self.q = jpeg_quality
        self.settle = settle_s
        self.cam = None
        self.jobs = __import__("queue").Queue()
        threading.Thread(target=self._run, name="saver", daemon=True).start()

    def add(self, insp_id, idx, t_k, path):
        self.jobs.put((insp_id, idx, t_k, path, self.cam))

    def _run(self):
        while True:
            insp_id, idx, t_k, path, cam = self.jobs.get()
            frame = None
            try:
                if cam is None:
                    raise RuntimeError("no camera")
                frame = cam.frame_after(t_k + self.settle, timeout=3.0)
                if frame is None:
                    raise RuntimeError("camera gave no frame")
                try:
                    ok, enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.q])
                    if ok:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(enc.tobytes())
                    err = "" if ok else "JPEG encode failed (photo kept in memory)"
                except Exception as e:
                    err = f"disk write failed: {e} (photo kept in memory)"
                self.events.put(("frame", insp_id, idx, frame, err))
            except Exception as e:
                self.events.put(("frame", insp_id, idx, None, str(e)))
