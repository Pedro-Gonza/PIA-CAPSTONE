"""
SIMULATOR mode: every piece of hardware is simulated around 8 photos the operator chooses.

START INSPECTION asks for 8 photos (view 1 = 0 deg ... view 8 = 315 deg). They become the "piece on the
turntable": the simulated camera shows the photo that matches the simulated plate angle, so the real
model sees exactly those photos, and the rest of the cycle (light, turntable, PLC, cobot) behaves like
the real station.
"""

import threading
import time

import cv2
import numpy as np


class SimWorld:
    """Shared state: plate angle and the 8 photos of the piece on it (None = empty plate)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.angle = 0.0
        self.images = None
        self.light = False

    def load_piece(self, images):
        with self.lock:
            self.images = list(images)

    def remove_piece(self):
        with self.lock:
            self.images = None


# ------------------------------------------------------------------ overhead light (ESP32 #2)
class SimLight:
    """Same interface as esp32.SerialLink(tag='light')."""

    def __init__(self, events, world=None):
        self.events, self.world = events, world
        self._open, self.port = False, None

    @property
    def is_open(self):
        return self._open

    def open(self, port):
        self._open, self.port = True, port

    def close(self):
        self._open = False

    def write_char(self, ch):
        if not self._open:
            raise IOError("not connected")
        reply = {"o": "ON", "f": "OFF"}.get(ch)
        if reply:
            if self.world is not None:
                self.world.light = reply == "ON"
            threading.Timer(0.08, lambda: self._open and self.events.put(("light_tok", reply, time.monotonic()))).start()


# ------------------------------------------------------------------ turntable (ESP32)
class SimESP32:
    """Same interface as esp32.SerialLink, same behaviour as the real firmware:
    g -> K at the start, K after each 45 deg step (8 in all), spin back CCW, line end (no home report)
    h -> HOK      a / d -> small jog, AT (aligned with home) or AF      s -> stop
    'g' while the plate is not aligned -> AF and no motion."""

    def __init__(self, events, world: SimWorld):
        self.events, self.world = events, world
        self._open = False
        self._cancel = threading.Event()
        self._thread = None
        self.port = None

    @property
    def is_open(self):
        return self._open

    def open(self, port):
        self._open = True
        self.port = port

    def close(self):
        self._open = False
        self._cancel.set()

    def write_char(self, ch):
        if not self._open:
            raise IOError("not connected")
        self._cancel.set()
        if ch == "s":
            return
        if self._thread is not None:
            self._thread.join(timeout=1)
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._do, args=(ch, self._cancel), daemon=True)
        self._thread.start()

    def _emit(self, tok):
        if self._open:
            self.events.put(("esp_tok", tok, time.monotonic()))

    def _rotate(self, target, seconds, cancel):
        start = self.world.angle
        steps = max(1, int(seconds / 0.02))
        for i in range(1, steps + 1):
            if cancel.is_set():
                return False
            with self.world.lock:
                self.world.angle = start + (target - start) * i / steps
            time.sleep(seconds / steps)
        return True

    def _aligned(self):
        a = self.world.angle % 360
        return min(a, 360 - a) < 1.5

    def _do(self, ch, cancel):
        if ch == "g":
            if not self._aligned():
                time.sleep(0.1)
                self._emit("AF")
                return
            base = round(self.world.angle)
            for i in range(8):
                if i > 0 and not self._rotate(base + 45 * i, 0.45, cancel):
                    return
                time.sleep(0.3)
                if cancel.is_set():
                    return
                self._emit("K")
                time.sleep(0.4)                          # firmware: waitMs(PAUSE_HALF_MS) after each K
            if self._rotate(base, 1.2, cancel) and self._open:
                self.events.put(("esp_eol", time.monotonic()))          # Serial.println()
        elif ch == "h":
            a = self.world.angle % 360
            if self._rotate(self.world.angle - a if a < 180 else self.world.angle + 360 - a, 0.9, cancel):
                with self.world.lock:
                    self.world.angle = 0.0
                self._emit("HOK")
        elif ch in ("a", "d"):
            if self._rotate(self.world.angle + (3.0 if ch == "d" else -3.0), 0.2, cancel):
                self._emit("AT" if self._aligned() else "AF")


# ------------------------------------------------------------------ camera
class SimCamera:
    """Same interface as camera.Camera. Shows the chosen photo for the current plate angle (1920x1080),
    or a placeholder while the plate is empty."""

    W, H = 1920, 1080

    def __init__(self, events, world: SimWorld):
        self.events, self.world = events, world
        self._cond = threading.Condition()
        self._frame, self._t = None, 0.0
        self._stop = threading.Event()
        self._thread = None
        self.running = False
        self.fps = 0.0
        self.resolution = (self.W, self.H)
        self.lock_report = {}
        self._empty = np.full((self.H, self.W, 3), 32, np.uint8)
        for k, txt in enumerate(("SIMULATOR", "Press START INSPECTION and choose 8 photos of one piece")):
            cv2.putText(self._empty, txt, (120, 480 + 90 * k), cv2.FONT_HERSHEY_SIMPLEX, 2.2 if k == 0 else 1.4,
                        (200, 200, 200), 3, cv2.LINE_AA)

    def start(self, index=None):
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="sim-camera")
        self._thread.start()

    def stop(self):
        self._stop.set()
        th, self._thread = self._thread, None
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2)

    def latest(self):
        with self._cond:
            return self._frame, 0

    def stats(self):
        with self._cond:
            age = time.monotonic() - self._t if self._frame is not None else None
        return self.running, self.fps, age, self.resolution

    def frame_after(self, t0, timeout):
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._frame is None or self._t <= t0:
                rem = deadline - time.monotonic()
                if rem <= 0 or not self.running:
                    return None
                self._cond.wait(rem)
            return self._frame.copy()

    def _render(self):
        with self.world.lock:
            imgs, ang = self.world.images, self.world.angle
        if imgs is None:
            return self._empty
        return imgs[int(round(ang / 45.0)) % 8]

    def _run(self):
        self.running = True
        self.events.put(("cam", True, f"Simulated camera ({self.W}x{self.H})"))
        last, frames = time.monotonic(), 0
        try:
            while not self._stop.is_set():
                f = self._render()
                now = time.monotonic()
                with self._cond:
                    self._frame, self._t = f, now
                    self._cond.notify_all()
                frames += 1
                if now - last >= 1.0:
                    self.fps, frames, last = frames / (now - last), 0, now
                time.sleep(max(0.0, 1 / 12 - (time.monotonic() - now)))
        finally:
            with self._cond:
                self.running = False
                self._frame = None
                self._cond.notify_all()


# ------------------------------------------------------------------ PLC + cobot
class SimPLCBackend:
    """Register table + a cobot that behaves like the PLC program: grants turntable motion, latches the
    result (%MW111), unloads the piece and echoes the sequence (%MW113). Loading is the photo picker's job."""

    REQ, ACK, STATUS, UNLOAD, GRANT = 110, 111, 112, 113, 114
    TYPE, RESULT, SEQ, TABLE, MOTION = 100, 101, 102, 103, 104

    def __init__(self, world: SimWorld):
        self.world = world
        self.regs = {}
        self._lock = threading.Lock()
        self._last_token = 0
        self._last_seq = None
        self.arm_state = 10                          # like E_BRAZO of the real program (10 = ready)

    def connect(self):
        pass

    def close(self):
        pass

    def read_holding(self, addr, count):
        with self._lock:
            self.regs[self.STATUS] = self.arm_state  # Rung89: %MW112 := E_BRAZO on every scan
            self.regs[220] = self.arm_state
            return [self.regs.get(addr + i, 0) for i in range(count)]

    def write_multiple(self, addr, values):
        with self._lock:
            for i, v in enumerate(values):
                self.regs[addr + i] = int(v) & 0xFFFF
            token, seq = self.regs.get(self.MOTION, 0), self.regs.get(self.SEQ, 0)
        if token != self._last_token:
            self._last_token = token
            if token:
                threading.Timer(0.35, self._grant, args=(token,)).start()
            else:
                with self._lock:
                    self.regs[self.GRANT] = 0
        if seq and seq != self._last_seq:
            self._last_seq = seq
            threading.Timer(0.6, self._ack, args=(seq,)).start()

    def _grant(self, token):
        with self._lock:
            if self.arm_state == 70:                 # cobot at the table: no grant yet
                threading.Timer(0.3, self._grant, args=(token,)).start()
            elif self.regs.get(self.MOTION) == token:
                self.regs[self.GRANT] = token

    def _ack(self, seq):
        with self._lock:
            self.regs[self.ACK] = seq
            self.arm_state = 70                      # E_BRAZO 70 = unloading the turntable
        threading.Timer(2.5, self._unloaded, args=(seq,)).start()

    def _unloaded(self, seq):
        self.world.remove_piece()
        with self._lock:
            self.regs[self.UNLOAD] = seq
            self.arm_state = 10
