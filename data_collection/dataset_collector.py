#!/usr/bin/env python3
"""
Dataset image collector: ESP32 (serial, 115200) + Logitech C920 (USB).

Install:  pip install pyserial opencv-python pillow
Run:      python dataset_collector.py      (pythonw on Windows hides the console)

Serial protocol (single chars from PC, tokens from ESP32):
  PC -> "g"  capture sequence. ESP32 sends "K" x8 (one photo per K), drives the plate back
             CCW and ends with an empty line. It does NOT home: if the next "g" gets "AF"
             (not aligned), the operator presses Home.
  PC -> "h"  homing.           ESP32 replies "HOK" (ok) or "E" (failed, needs a human).
  PC -> "s"  EMERGENCY STOP.   Sent even while busy. During g or h the ESP32 stops at once
             and replies "ES" (it ignores "s" when idle or jogging).
  PC -> "a"  jog CCW.          ESP32 replies "AT" (aligned with home) or "AF" (not aligned).
  PC -> "d"  jog CW.           ESP32 replies "AT" or "AF".
After any command, nothing else is sent until its final reply arrives
(or the user presses STOP / Disconnect).

Output (next to this script):
  dataset/raw/{part_id}/{part_id}_s{session:02d}_bg{G|B|X}_p{1-8}.jpg
  (bgX = cluttered gray table, production-like: ALWAYS split "test")
  (the U-slot offset, no offset/offset1/offset2, is written to the notes column of captures.csv)
  dataset/parts.csv     one row per physical piece (added on its first capture)
  dataset/captures.csv  one row per saved image, incl. camera settings read back at capture
Existing files are never overwritten.
"""

import atexit
import csv
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

import cv2
import numpy as np
import serial
import serial.tools.list_ports
from PIL import Image, ImageTk

# ------------------------------------------------------------------ settings
DATASET_DIR = Path(__file__).resolve().parent / "dataset"   # raw/, parts.csv, captures.csv
BAUD = 115200
CAMERA_NAME = "C920"        # pick the camera whose name contains this (Linux; see list_cameras)
CAMERA_INDEX = 0            # fallback when no camera name matches (e.g. on Windows)
CAM_W, CAM_H = 1920, 1080   # C920 full HD (MJPG keeps it at ~30 fps)
PREVIEW_W, PREVIEW_H = 480, 270
SETTLE_S = 0.15             # use a frame taken at least this long after "K" arrives
JPEG_QUALITY = 95
EXPECTED_SHOTS = 8
TOKEN_GAP_S = 0.05          # silence that ends a token when ESP32 sends no newline

# Matches servo_base.ino:
#   g : not aligned -> "AF".  Otherwise "K" x8 (no newlines), then the plate drives back
#       CCW (~2.7 s) and an empty line ("\r\n") marks the end. No HOK, no homing.
#       Anything but "s" sent during the sequence is discarded by the ESP32.
#   h : "HOK" or "E" (always replies; a long search can take close to a minute).
#   a/d : "AT" or "AF".   s : "ES", but only while g or h is running.
# Final replies that unlock the GUI, per command ("g" ends on the empty line / "AF").
DONE_TOKENS = {
    "g": set(),
    "h": {"HOK", "E"},
    "a": {"AT", "AF", "E"},
    "d": {"AT", "AF", "E"},
}
# After this long with no final reply, warn the user (GUI stays locked; STOP still works).
REPLY_TIMEOUT_S = {"g": 60, "h": 120, "a": 10, "d": 10}
# Fallback: if the end-of-sequence empty line is missed, finish this long after the 8th K
# (firmware needs ~2.7 s: 1 s pause + RETURN_MS 1280 ms + 400 ms settle).
SEQUENCE_END_FALLBACK_S = 8.0
STOP_REPLY_S = 2.0          # warn if "ES" doesn't arrive this soon after STOP (during g / h)

# Camera: every auto feature OFF, these manual values applied EVERY time the
# camera is opened (the C920 can reset itself when reopened).
CAM_MANUAL = {
    "focus": 65,            # C920: 0-250, steps of 5
    # Same ~1/64 s exposure, but the units differ per OS. Lower = darker.
    #   Windows (DirectShow): log2 seconds, -6 = 1/64 s
    #   Linux (V4L2): units of 0.1 ms, 156 = 15.6 ms ~ 1/64 s  (C920 range 3-2047)
    "exposure": -6 if sys.platform.startswith("win") else 156,
    "gain": 0,
    "white_balance": 4600,  # Kelvin
    "brightness": 128,      # C920 defaults (0-255); tune in "Camera settings…"
    "contrast": 128,
    "saturation": 128,
    "sharpness": 128,
}
POWER_LINE_HZ = 60          # mains frequency (Guatemala/Americas 60, Europe 50): stops light flicker
# Tuned values are saved here by the "Camera settings…" window and override CAM_MANUAL.
CAM_SETTINGS_FILE = Path(__file__).resolve().parent / "camera_settings.json"
CAM_WARMUP_FRAMES = 15      # frames read after applying, so the settings take effect
# DirectShow: 0.25 = manual, 0.75 = auto.  Linux V4L2: 1 = manual, 3 = auto.
AUTO_EXPOSURE_MANUAL = 0.25 if sys.platform.startswith("win") else 1
BUSY_TEXT = {"g": "capturing", "h": "homing", "a": "jogging CCW", "d": "jogging CW"}

IS_WIN = sys.platform.startswith("win")
CAM_PROPS = {               # every manual value we set and verify
    "focus": cv2.CAP_PROP_FOCUS,
    "exposure": cv2.CAP_PROP_EXPOSURE,
    "gain": cv2.CAP_PROP_GAIN,
    "white_balance": cv2.CAP_PROP_WB_TEMPERATURE,
    "brightness": cv2.CAP_PROP_BRIGHTNESS,
    "contrast": cv2.CAP_PROP_CONTRAST,
    "saturation": cv2.CAP_PROP_SATURATION,
    "sharpness": cv2.CAP_PROP_SHARPNESS,
}
CAM_SETTING_PROPS = {       # the ones written to captures.csv
    "exposure": cv2.CAP_PROP_EXPOSURE,
    "focus": cv2.CAP_PROP_FOCUS,
    "white_balance": cv2.CAP_PROP_WB_TEMPERATURE,
    "gain": cv2.CAP_PROP_GAIN,
}
TOKEN_RE = re.compile(r"HOK|AT|AF|ES|K|E")      # "ES" before "E" so it isn't read as an error
WORD_RE = re.compile(r"^(?:HOK|AT|AF|ES|K|E)+$")   # a word made only of valid tokens


# ================================================================== serial
class SerialLink:
    """Owns the serial port. close() is idempotent and safe from any thread."""

    def __init__(self, events: queue.Queue):
        self.events = events
        self._ser = None
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.RLock()

    @property
    def is_open(self):
        s = self._ser
        return s is not None and s.is_open

    def open(self, port):
        with self._lock:
            self.close()
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = BAUD
            ser.timeout = 0.02          # reads never block for long
            ser.write_timeout = 1.0     # writes never block for long
            ser.dtr = False             # don't push the ESP32 into reset / boot mode
            ser.rts = False
            if not IS_WIN:
                ser.exclusive = True    # Windows ports are already exclusive
            ser.open()
            try:
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                self._stop.clear()
                self._ser = ser
                self._thread = threading.Thread(
                    target=self._reader, args=(ser,), name="serial-reader", daemon=True)
                self._thread.start()
            except Exception:
                self._ser = None
                try:
                    ser.close()
                except Exception:
                    pass
                raise

    def write_char(self, ch):
        with self._lock:
            ser = self._ser
            if ser is None or not ser.is_open:
                raise serial.SerialException("not connected")
            ser.write(ch.encode("ascii"))

    def close(self):
        with self._lock:
            ser, self._ser = self._ser, None
            th, self._thread = self._thread, None
            self._stop.set()
        if ser is None:
            return
        try:
            ser.cancel_read()           # wake the reader immediately
        except Exception:
            pass
        if th is not None and th is not threading.current_thread():
            th.join(timeout=1.0)
        for fn in (ser.reset_input_buffer, ser.reset_output_buffer):
            try:
                fn()
            except Exception:
                pass
        try:
            ser.close()
        except Exception:
            pass

    # -- background reader --------------------------------------------------
    def _reader(self, ser):
        buf, last = "", time.monotonic()
        try:
            while not self._stop.is_set():
                data = ser.read(ser.in_waiting or 1)
                now = time.monotonic()
                noise = []
                if data:
                    buf += data.decode("ascii", errors="replace")
                    last = now
                    *words, buf = re.split(r"\s+", buf)
                    for w in words:
                        if w:
                            self._word(w, now, noise)
                    if b"\n" in data:
                        self.events.put(("eol", now))     # g ends with a bare newline
                    if len(buf) > 256:
                        self._word(buf, now, noise)
                        buf = ""
                elif buf and now - last >= TOKEN_GAP_S:
                    self._word(buf, last, noise)
                    buf = ""
                if noise:
                    self.events.put(("text", " ".join(noise)[:120]))
        except Exception as e:
            if not self._stop.is_set():
                self.events.put(("lost", str(e) or type(e).__name__))

    def _word(self, w, t, noise):
        if WORD_RE.match(w):
            for tok in TOKEN_RE.findall(w):
                self.events.put(("tok", tok, t))
        else:
            noise.append(w)     # boot log / debug prints: shown, never acted on


# ================================================================== camera
def list_cameras(sysfs="/sys/class/video4linux"):
    """[(index, label)] of cameras that can capture video.

    Linux: reads the real device names from /sys, and skips the extra "metadata"
    nodes many webcams create (e.g. a laptop camera = video0 + video1).
    Windows: names aren't available without extra libraries, so indexes 0-4 are listed.
    """
    cams = []
    sysfs = Path(sysfs)
    if not IS_WIN and sysfs.is_dir():
        for d in sorted(sysfs.glob("video*"), key=lambda p: int(re.sub(r"\D", "", p.name) or 0)):
            try:
                if (d / "index").read_text().strip() != "0":
                    continue                       # metadata node, not a picture
                name = (d / "name").read_text().strip()
            except OSError:
                continue
            idx = int(re.sub(r"\D", "", d.name))
            cams.append((idx, f"{idx}: {name}"))
    if not cams:
        cams = [(i, f"{i}: camera {i}") for i in range(5)]
    return cams


def default_camera(cams):
    for idx, label in cams:
        if CAMERA_NAME and CAMERA_NAME.lower() in label.lower():
            return idx, label
    for idx, label in cams:
        if idx == CAMERA_INDEX:
            return idx, label
    return cams[0]


class Camera:
    def __init__(self, events: queue.Queue):
        self.events = events
        self._cond = threading.Condition()
        self._frame, self._t, self._n = None, 0.0, 0
        self._stop = threading.Event()
        self._thread = None
        self.running = False
        # settings read-back (only addition to the camera code): the camera
        # thread itself queries the driver, so `cap` is never used from 2 threads
        self._set_req = threading.Event()
        self._set_done = threading.Event()
        self._settings = {}
        self._live_req = None             # values from the tuning window, applied by the camera thread
        self._v4l2_names = {}

    def request_settings(self):
        """Non-blocking: ask for a fresh read-back; result appears in last_settings()."""
        self._set_req.set()

    def last_settings(self):
        return dict(self._settings)

    def read_settings(self, timeout=1.0):
        """Exposure/focus/WB/gain as the driver reports them right now ({} if unavailable)."""
        self._set_done.clear()
        self._set_req.set()
        if self._set_done.wait(timeout):
            return dict(self._settings)
        self._set_req.clear()
        return {}

    def start(self, index):
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(index,), name="camera", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th, self._thread = self._thread, None
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2.0)

    def latest(self):
        with self._cond:
            return self._frame, self._n

    def frame_after(self, t0, timeout):
        """First frame captured after monotonic time t0 (None on timeout)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._frame is None or self._t <= t0:
                rem = deadline - time.monotonic()
                if rem <= 0 or not self.running:
                    return None
                self._cond.wait(rem)
            return self._frame.copy()

    @staticmethod
    def _wanted(values=None):
        w = dict(CAM_MANUAL if values is None else values)
        w["focus"] = int(round(w["focus"] / 5.0)) * 5      # C920 focus moves in steps of 5
        return w

    def apply_live(self, values):
        """Apply new manual values while streaming (used by the tuning window)."""
        self._live_req = self._wanted(values)

    @staticmethod
    def _opencv_set(cap, w):
        cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, AUTO_EXPOSURE_MANUAL)
        cap.set(cv2.CAP_PROP_AUTO_WB, 0)
        cap.set(cv2.CAP_PROP_BACKLIGHT, 0)
        for k, v in w.items():
            if k in CAM_PROPS:
                cap.set(CAM_PROPS[k], v)

    def _v4l2_set(self, index, w):
        """Linux: set the controls with v4l2-ctl (works when OpenCV's set is ignored).
        Control names differ between kernel versions, so use whichever exist."""
        dev = f"/dev/video{index}"
        names = self._v4l2_names.get(index)
        if names is None:
            out = subprocess.run(["v4l2-ctl", "-d", dev, "--list-ctrls"],
                                 capture_output=True, text=True, timeout=5).stdout
            names = self._v4l2_names[index] = set(re.findall(r"^\s*(\w+)\s+0x", out, re.MULTILINE))

        def pick(*cands):
            return next((c for c in cands if c in names), None)

        autos_off = [
            (pick("focus_automatic_continuous", "focus_auto"), 0),
            (pick("auto_exposure", "exposure_auto"), 1),                 # 1 = Manual Mode
            (pick("exposure_dynamic_framerate", "exposure_auto_priority"), 0),
            (pick("white_balance_automatic", "white_balance_temperature_auto"), 0),
            (pick("backlight_compensation"), 0),
            (pick("power_line_frequency"), 1 if POWER_LINE_HZ == 50 else 2),
        ]
        values = [
            (pick("focus_absolute"), w["focus"]),
            (pick("exposure_time_absolute", "exposure_absolute"), w["exposure"]),
            (pick("gain"), w["gain"]),
            (pick("white_balance_temperature"), w["white_balance"]),
        ] + [(pick(k), w[k]) for k in ("brightness", "contrast", "saturation", "sharpness") if k in w]
        for group in (autos_off, values):             # autos off first, then the values
            ctrls = ",".join(f"{n}={int(v)}" for n, v in group if n)
            if ctrls:
                subprocess.run(["v4l2-ctl", "-d", dev, f"--set-ctrl={ctrls}"],
                               capture_output=True, timeout=5)

    def _set_all(self, cap, index, w):
        self._opencv_set(cap, w)
        if not IS_WIN and shutil.which("v4l2-ctl"):
            self._v4l2_set(index, w)

    @staticmethod
    def _check(cap, w):
        """Returns (wrong, notes). The C920 only has fixed exposure steps (Linux: ~39, 78,
        156, 312…) and rounds to the nearest one: that is reported, not treated as an error."""
        wrong, notes = [], []
        for k, want in w.items():
            got = cap.get(CAM_PROPS[k])
            if abs(got - want) <= 0.5:
                continue
            if k == "exposure" and got > 0 and want > 0 and 0.75 <= got / want <= 1.33:
                notes.append(f"camera rounded exposure {want}→{fmt_setting(got)}")
            else:
                wrong.append(f"{k}={fmt_setting(got)} (want {want})")
        return wrong, notes

    def _apply_manual(self, cap, index):
        """All auto features off + CAM_MANUAL values. Returns a short check message."""
        w = self._wanted()
        self._opencv_set(cap, w)
        for _ in range(CAM_WARMUP_FRAMES):
            cap.read()
        self._opencv_set(cap, w)          # 2nd pass: the C920 ignores some values until streaming
        note = ""
        if not IS_WIN and shutil.which("v4l2-ctl"):
            try:
                self._v4l2_set(index, w)
            except Exception as e:
                note = f"  (v4l2-ctl failed: {e})"
        for _ in range(CAM_WARMUP_FRAMES):
            cap.read()
        wrong, notes = self._check(cap, w)
        if wrong:
            hint = ""
            if not IS_WIN and not shutil.which("v4l2-ctl"):
                hint = "  → install v4l-utils (sudo apt install v4l-utils) and restart the camera"
            return "– manual settings NOT confirmed: " + ", ".join(wrong) + hint + note
        return "– manual settings OK" + (f" ({'; '.join(notes)})" if notes else "")

    def _run(self, index):
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW if IS_WIN else cv2.CAP_V4L2)
        try:
            if not cap.isOpened():
                self.events.put(("cam", False, f"Camera {index} not found"))
                return
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_W)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_H)
            cap.set(cv2.CAP_PROP_FPS, 30)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            msg = self._apply_manual(cap, index)
            self.running = True
            self.events.put(("cam", True, f"Camera on ({w}x{h}) {msg}"))
            fails = 0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    fails += 1
                    if fails > 50:
                        self.events.put(("cam", False, "Camera lost"))
                        break
                    time.sleep(0.02)
                    continue
                fails = 0
                with self._cond:
                    self._frame, self._t = frame, time.monotonic()
                    self._n += 1
                    self._cond.notify_all()
                live, self._live_req = self._live_req, None
                if live is not None:
                    try:
                        self._set_all(cap, index, live)
                    except Exception as e:
                        self.events.put(("cam", True, f"Camera on – live setting failed: {e}"))
                if self._set_req.is_set():
                    self._set_req.clear()
                    self._settings = {k: cap.get(p) for k, p in CAM_PROPS.items()}
                    self._set_done.set()
        except Exception as e:
            self.events.put(("cam", False, f"Camera error: {e}"))
        finally:
            with self._cond:
                self.running = False
                self._frame = None
                self._cond.notify_all()
            cap.release()


# ================================================================== dataset
VARIANTS = {
    "top": [("T-OK", "correct"), ("T-WS", "no windshields"), ("T-DW", "no door windows"),
            ("T-BX", "box shape"), ("T-WC", "wrong colour")],
    "middle": [("M-OK", "correct"), ("M-NS", "no seats"), ("M-FS", "fused front seats"),
               ("M-BS", "blocky seats"), ("M-WC", "wrong colour")],
    "base": [("B-OK", "correct"), ("B-NP", "no pegs"), ("B-SW", "square wheels"),
             ("B-DC", "deformed contour"), ("B-WC", "wrong colour")],
}
PIECE_COLOUR = {"top": "purple", "middle": "yellow", "base": "black"}
DEFAULT_WRONG_COLOUR = "green"
FLAG_MISSING = {"T-WS", "T-DW", "M-NS", "B-NP"}
FLAG_FUSED = {"M-FS"}
FLAG_SHAPE = {"T-BX", "M-BS", "B-SW", "B-DC"}
COPIES = (1, 2, 3, 4)
# Background code goes in the file name (bgP, bgG, bgC, bgX). Order = button order.
BACKGROUNDS = {
    "G": "Gray table",
    "B": "Black table",
    "X": "Gray clutter – TEST",  # cluttered gray table, similar to production
}
# Every image on these backgrounds is split "test" in captures.csv, whatever the
# piece's own split in parts.csv says.
TEST_ONLY_BACKGROUNDS = {"X"}
# Where the piece sits in the U-slot. Saved in the Notes column of captures.csv only
# (NOT in the file name).
OFFSETS = ("no offset", "offset1", "offset2")   # first one is the default

PARTS_FIELDS = ["part_id", "piece", "variant", "colour", "missing", "fused", "shape",
                "wrong_colour", "split", "notes"]
CAPTURE_FIELDS = ["file", "part_id", "piece", "variant", "copy", "session", "background",
                  "position", "split", "timestamp", "exposure", "focus", "white_balance",
                  "gain", "notes"]


def default_split(variant, copy):
    if variant.endswith("-WC"):
        test = copy == 1
    elif variant.endswith("-OK"):
        test = copy == 4
    else:
        test = copy == 2
    return "test" if test else "train"


def one_line(s):
    return " ".join(str(s or "").split())


def fmt_setting(v):
    if v is None:
        return ""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(v)) if v.is_integer() else f"{v:.4g}"


class Dataset:
    """Files, sessions and CSVs. No GUI code, safe from any thread."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.raw = self.root / "raw"
        self.parts_csv = self.root / "parts.csv"
        self.captures_csv = self.root / "captures.csv"
        self.lock = threading.RLock()

    # -- names / sessions --------------------------------------------------
    @staticmethod
    def part_id(variant, copy):
        return f"{variant}-{copy}"

    def image_path(self, pid, session, bg, pos):
        return self.raw / pid / f"{pid}_s{session:02d}_bg{bg}_p{pos}.jpg"

    def _scan(self, pid):
        """{session: [files]} found on disk for this part."""
        d = self.raw / pid
        out = {}
        if d.is_dir():
            rx = re.compile(rf"^{re.escape(pid)}_s(\d+)_bg[A-Z]_p\d+\.jpg$", re.IGNORECASE)
            for f in d.iterdir():
                m = rx.match(f.name)
                if m:
                    out.setdefault(int(m.group(1)), []).append(f)
        return out

    def next_session(self, pid):
        s = self._scan(pid)
        return max(s) + 1 if s else 1

    def last_session(self, pid):
        s = self._scan(pid)
        return max(s) if s else None

    def session_files(self, pid, session):
        return sorted(self._scan(pid).get(session, []))

    # -- csv helpers -------------------------------------------------------
    @staticmethod
    def _read(path):
        if not path.exists():
            return []
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _append(self, path, fields, row):
        with self.lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = not path.exists() or path.stat().st_size == 0
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", restval="")
                if new:
                    w.writeheader()
                w.writerow(row)
                f.flush()
                os.fsync(f.fileno())

    def check_writable(self):
        """Raises PermissionError if a CSV is locked (e.g. open in Excel)."""
        for p in (self.parts_csv, self.captures_csv):
            if p.exists():
                with open(p, "a", encoding="utf-8"):
                    pass

    # -- parts.csv ---------------------------------------------------------
    def parts(self):
        return {r["part_id"]: r for r in self._read(self.parts_csv)}

    @staticmethod
    def make_part_row(variant, copy, colour, split, notes):
        return {
            "part_id": Dataset.part_id(variant, copy),
            "piece": {"T": "top", "M": "middle", "B": "base"}[variant[0]],
            "variant": variant[:-3] + "-OK" if variant.endswith("-WC") else variant,
            "colour": colour,
            "missing": int(variant in FLAG_MISSING),
            "fused": int(variant in FLAG_FUSED),
            "shape": int(variant in FLAG_SHAPE),
            "wrong_colour": int(variant.endswith("-WC")),
            "split": split,
            "notes": one_line(notes),
        }

    def add_part_if_new(self, row):
        with self.lock:
            if row["part_id"] in self.parts():
                return False
            self._append(self.parts_csv, PARTS_FIELDS, row)
            return True

    # -- captures.csv ------------------------------------------------------
    def add_capture(self, row):
        self._append(self.captures_csv, CAPTURE_FIELDS, row)

    @staticmethod
    def _is_session_row(r, pid, session):
        try:
            return r.get("part_id") == pid and int(r.get("session") or -1) == session
        except ValueError:
            return False

    def count_capture_rows(self, pid, session):
        return sum(self._is_session_row(r, pid, session) for r in self._read(self.captures_csv))

    def _rewrite_captures(self, rows):
        """Atomic rewrite of captures.csv (temp file + rename): a crash leaves the old file."""
        tmp = self.captures_csv.with_name(self.captures_csv.name + ".tmp")
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CAPTURE_FIELDS, extrasaction="ignore", restval="")
            w.writeheader()
            w.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.captures_csv)

    def prune_missing(self):
        """Drop captures.csv rows whose image no longer exists (e.g. a folder deleted by
        hand), so a retake never leaves a stale duplicate row. The previous file is kept
        as captures.csv.bak. Returns the number of rows removed."""
        with self.lock:
            rows = self._read(self.captures_csv)
            keep = [r for r in rows if r.get("file") and (self.root / r["file"]).exists()]
            removed = len(rows) - len(keep)
            if removed:
                shutil.copy2(self.captures_csv,
                             self.captures_csv.with_name(self.captures_csv.name + ".bak"))
                self._rewrite_captures(keep)
            return removed

    def delete_session(self, pid, session):
        """CSV rows first (atomic rewrite), then images. Returns (files, rows) removed."""
        with self.lock:
            rows = self._read(self.captures_csv)
            keep = [r for r in rows if not self._is_session_row(r, pid, session)]
            removed = len(rows) - len(keep)
            if removed:
                self._rewrite_captures(keep)
            files = self.session_files(pid, session)
            for f in files:
                f.unlink()
            return len(files), removed


class Saver:
    """Saves photos + captures.csv rows off the GUI thread. Never overwrites."""

    def __init__(self, cam: Camera, dataset: Dataset, events: queue.Queue):
        self.cam, self.ds, self.events = cam, dataset, events
        self.jobs = queue.Queue()
        threading.Thread(target=self._run, name="saver", daemon=True).start()

    def add(self, t_k, path, meta):
        self.jobs.put((t_k, path, meta))

    def _run(self):
        while True:
            t_k, path, meta = self.jobs.get()
            try:
                frame = self.cam.frame_after(t_k + SETTLE_S, timeout=3.0)
                if frame is None:
                    raise RuntimeError("no camera frame")
                settings = self.cam.read_settings()          # read back from the driver now
                stamp = datetime.now().isoformat(timespec="seconds")
                ok, enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                if not ok:
                    raise RuntimeError("JPEG encode failed")
                path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with open(path, "xb") as f:               # "x" = fail if the file exists
                        f.write(enc.tobytes())
                        f.flush()
                        os.fsync(f.fileno())
                except FileExistsError:
                    self.events.put(("saved", False, path, "file already exists", True))
                    continue
                row = dict(meta, timestamp=stamp,
                           **{k: fmt_setting(settings.get(k)) for k in CAM_SETTING_PROPS})
                try:
                    self.ds.add_capture(row)
                except Exception as e:
                    raise RuntimeError(f"image saved but captures.csv row failed: {e}")
                self.events.put(("saved", True, path, "", False))
            except Exception as e:
                self.events.put(("saved", False, path, str(e), False))


# ================================================================== camera tuning
PLATFORM = "windows" if IS_WIN else "linux"


def load_cam_settings():
    """Merge camera_settings.json into CAM_MANUAL. Returns a log message (or None)."""
    try:
        data = json.loads(CAM_SETTINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as e:
        return f"camera_settings.json unreadable, using defaults ({e})"
    if data.get("platform") != PLATFORM:
        return "camera_settings.json was saved on another OS (exposure units differ) — ignored"
    vals = {k: v for k, v in data.get("values", {}).items() if k in CAM_MANUAL}
    CAM_MANUAL.update(vals)
    return "Camera settings loaded from camera_settings.json: " + \
        ", ".join(f"{k}={v}" for k, v in vals.items())


def save_cam_settings(values):
    data = {"platform": PLATFORM, "saved": datetime.now().isoformat(timespec="seconds"),
            "values": values}
    tmp = CAM_SETTINGS_FILE.with_name(CAM_SETTINGS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, CAM_SETTINGS_FILE)


def image_metrics(frame):
    """Numbers that guide tuning: clipped highlights, table colour cast, focus."""
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (480, 270), interpolation=cv2.INTER_AREA)
    clip = (small >= 250)
    m = {"clip": clip.any(2).mean() * 100,
         "clip_bgr": clip.mean((0, 1)) * 100}
    band = small[int(270 * .08):int(270 * .28), int(480 * .15):int(480 * .85)]   # table, top of frame
    lab = cv2.cvtColor(band, cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(0)
    m["table_a"], m["table_b"] = lab[1] - 128, lab[2] - 128
    m["table_L"] = lab[0] * 100 / 255
    centre = frame[int(h * .3):int(h * .7), int(w * .3):int(w * .7)]
    g = cv2.cvtColor(centre, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g /= max(float(g.mean()), 1.0)                     # so the focus score doesn't follow exposure
    m["sharp"] = cv2.Laplacian(g, cv2.CV_32F).var() * 1e4
    return m


class TuneWindow:
    """Live sliders for the manual camera values + measurements to tune by."""
    EXPOSURE = (-11, -2, 1) if IS_WIN else (3, 600, 1)
    SLIDERS = [
        ("exposure", "Exposure", *EXPOSURE),
        ("gain", "Gain", 0, 255, 1),
        ("white_balance", "White balance (K)", 2000, 6500, 100),
        ("saturation", "Saturation", 0, 255, 1),
        ("contrast", "Contrast", 0, 255, 1),
        ("brightness", "Brightness", 0, 255, 1),
        ("sharpness", "Sharpness", 0, 255, 1),
        ("focus", "Focus", 0, 250, 5),
    ]

    def __init__(self, app):
        self.app = app
        self.saved = {k: CAM_MANUAL[k] for k, *_ in self.SLIDERS}
        top = self.top = tk.Toplevel(app.root)
        top.title("Camera settings (live)")
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.resizable(False, False)
        pad = dict(padx=6, pady=1)
        self.vars = {}
        row = 0
        for key, label, lo, hi, step in self.SLIDERS:
            ttk.Label(top, text=label).grid(row=row, column=0, sticky="w", **pad)
            var = tk.DoubleVar(value=self.saved[key])
            self.vars[key] = var
            tk.Scale(top, from_=lo, to=hi, resolution=step, orient="horizontal", length=330,
                     variable=var, command=lambda _v: self._changed()).grid(row=row, column=1, **pad)
            row += 1
            if key == "exposure":
                ttk.Label(top, foreground="gray35",
                          text="The C920 rounds exposure to its own steps: see 'Camera uses' below."
                          ).grid(row=row, column=1, sticky="w", padx=6)
                row += 1

        mf = ttk.LabelFrame(top, text="Measured on the live image")
        mf.grid(row=row, column=0, columnspan=2, sticky="ew", padx=6, pady=6)
        self.m_clip = tk.Label(mf, anchor="w", font=("Consolas", 10))
        self.m_wb = tk.Label(mf, anchor="w", font=("Consolas", 10))
        self.m_sharp = tk.Label(mf, anchor="w", font=("Consolas", 10))
        self.m_actual = tk.Label(mf, anchor="w", font=("Consolas", 10), justify="left")
        for lbl in (self.m_clip, self.m_wb, self.m_sharp, self.m_actual):
            lbl.pack(fill="x", padx=4)
        row += 1
        bf = ttk.Frame(top)
        bf.grid(row=row, column=0, columnspan=2, sticky="e", padx=6, pady=(0, 6))
        ttk.Button(bf, text="Revert to saved", command=self.revert).pack(side="left", padx=3)
        ttk.Button(bf, text="Save as default", command=self.save).pack(side="left", padx=3)
        ttk.Button(bf, text="Close", command=self.close).pack(side="left", padx=3)
        self._pending = None
        self._best_sharp = 0.0
        self._tick()

    def values(self):
        return {k: int(round(v.get())) for k, v in self.vars.items()}

    def _changed(self):
        if self._pending:
            self.top.after_cancel(self._pending)
        self._pending = self.top.after(150, self._apply)      # coalesce slider drags

    def _apply(self):
        self._pending = None
        self.app.cam.apply_live(self.values())

    def _tick(self):
        if not self.top.winfo_exists():
            return
        got = self.app.cam.last_settings()
        if got:
            want = Camera._wanted(self.values())
            parts = []
            for k in ("exposure", "gain", "white_balance", "focus", "saturation", "contrast"):
                if k in got:
                    v = fmt_setting(got[k])
                    parts.append(f"{k}={v}" + ("" if abs(got[k] - want[k]) <= 0.5 else "*"))
            self.m_actual.configure(text="Camera uses: " + "  ".join(parts[:3]) + "\n             "
                                    + "  ".join(parts[3:]) + "   (* = rounded / not applied)")
        self.app.cam.request_settings()
        frame, _ = self.app.cam.latest()
        if frame is not None:
            m = image_metrics(frame)
            b, g, r = m["clip_bgr"]
            ok = m["clip"] < 0.5
            self.m_clip.configure(
                fg="green4" if ok else "red3",
                text=f"Blown highlights: {m['clip']:4.1f}%  (B {b:.1f} G {g:.1f} R {r:.1f})"
                     + ("  OK" if ok else "  → lower exposure"))
            tb = m["table_b"]
            if tb < -3:
                wb, col = f"table looks BLUE (b={tb:+.0f})  → raise white balance", "orange3"
            elif tb > 3:
                wb, col = f"table looks YELLOW (b={tb:+.0f})  → lower white balance", "orange3"
            else:
                wb, col = f"table looks neutral (b={tb:+.0f})  OK", "green4"
            self.m_wb.configure(fg=col, text=f"Colour cast: {wb}")
            self._best_sharp = max(self._best_sharp * 0.995, m["sharp"])
            self.m_sharp.configure(
                fg="black", text=f"Focus (centre): {m['sharp']:6.0f}   best seen {self._best_sharp:6.0f}"
                                 f"   – move Focus for the highest number")
        self.top.after(300, self._tick)

    def save(self):
        vals = self.values()
        if self.app.ds.captures_csv.exists() and self.app.ds.captures_csv.stat().st_size > 300:
            if not messagebox.askyesno(
                    "Save camera settings",
                    "Images have already been captured with the old settings.\n\n"
                    "Mixing camera settings inside one dataset can teach the model the "
                    "settings instead of the defects. Consider re-capturing.\n\nSave anyway?",
                    icon="warning", default="no", parent=self.top):
                return
        try:
            save_cam_settings(vals)
        except Exception as e:
            self.app.status(f"Could not save camera settings: {e}", "red3")
            return
        CAM_MANUAL.update(vals)
        self.saved = dict(vals)
        self.app.status("Camera settings saved (used every time the camera opens).", "green4")
        self.app.log_line("  " + ", ".join(f"{k}={v}" for k, v in vals.items()))

    def revert(self):
        for k, v in self.saved.items():
            self.vars[k].set(v)
        self.app.cam.apply_live(self.saved)

    def close(self):
        if self.values() != self.saved:
            if not messagebox.askyesno("Camera settings", "Discard unsaved changes?",
                                       default="no", parent=self.top):
                return
            self.app.cam.apply_live(self.saved)
        self.top.destroy()
        self.app.tuning = None
        self.app._update_buttons()


# ================================================================== GUI
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.events = queue.Queue()
        self.link = SerialLink(self.events)
        self.cam = Camera(self.events)
        self.ds = Dataset(DATASET_DIR)
        self.saver = Saver(self.cam, self.ds, self.events)
        self._closed = False

        self.busy = None
        self.busy_since = 0.0
        self.timeout_warned = False
        self.last_rx = 0.0               # when the ESP32 last sent anything
        self.pending = 0                 # photos queued but not yet written
        self.cap = None                  # the capture session in progress / last one
        self.split_override = {}         # part_id -> split, only before its first capture
        self.port_map = {}
        self._last_n = -1
        self._loading = False
        self._notes_pid = None
        self.tuning = None               # open TuneWindow, if any
        self.stop_sent = None            # time STOP was sent, until "ES" arrives

        root.title("Dataset Collector")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self._tk_error
        self._build()
        self._load_selection()
        self.refresh_ports()
        self._refresh_selection()
        try:
            n = self.ds.prune_missing()
            if n:
                self.log_line(f"captures.csv: removed {n} row(s) whose images were deleted "
                              f"(backup: captures.csv.bak)")
        except PermissionError:
            self.log_line("captures.csv is open in another program — couldn't check it for deleted images.")
        except Exception as e:
            self.log_line(f"captures.csv check failed: {e}")
        msg = load_cam_settings()
        if msg:
            self.log_line(msg)
        cams = list_cameras()
        self.cam_box["values"] = [l for _, l in cams]
        idx, label = default_camera(cams)
        self.cam_var.set(label)
        if CAMERA_NAME and CAMERA_NAME.lower() not in label.lower():
            self.log_line(f"No camera named '{CAMERA_NAME}' found; using {label}. Pick it in the Camera list.")
        self.cam.start(idx)
        root.after(20, self._poll)
        root.after(40, self._preview)

    # -- layout ------------------------------------------------------------
    def _build(self):
        r = self.root
        pad = dict(padx=4, pady=3)

        top = ttk.Frame(r)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", **pad)
        ttk.Label(top, text="Port:").pack(side="left")
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(top, textvariable=self.port_var, width=34,
                                     state="readonly", postcommand=self.refresh_ports)
        self.port_box.pack(side="left", padx=4)
        self.btn_refresh = ttk.Button(top, text="Refresh", command=self.refresh_ports)
        self.btn_refresh.pack(side="left")
        self.btn_conn = ttk.Button(top, text="Connect", command=self.toggle_connect)
        self.btn_conn.pack(side="left", padx=4)
        self.conn_lbl = tk.Label(top, text="● Disconnected", fg="gray40")
        self.conn_lbl.pack(side="left", padx=8)

        # camera preview
        left = ttk.Frame(r)
        left.grid(row=1, column=0, sticky="n", **pad)
        blank = ImageTk.PhotoImage(Image.new("RGB", (PREVIEW_W, PREVIEW_H), (30, 30, 30)))
        self._blank = blank
        self.preview = tk.Label(left, image=blank, bg="black")
        self.preview.pack()
        camrow = ttk.Frame(left)
        camrow.pack(fill="x", pady=3)
        ttk.Label(camrow, text="Camera:").pack(side="left")
        self.cam_var = tk.StringVar()
        self.cam_box = ttk.Combobox(camrow, textvariable=self.cam_var, state="readonly", width=24,
                                    postcommand=self.refresh_cameras)
        self.cam_box.pack(side="left")
        self.cam_box.bind("<<ComboboxSelected>>", lambda e: self.restart_camera())
        ttk.Button(camrow, text="Restart camera", command=self.restart_camera).pack(side="left", padx=4)
        camrow2 = ttk.Frame(left)
        camrow2.pack(fill="x")
        self.btn_tune = ttk.Button(camrow2, text="Camera settings…", command=self.open_tuning)
        self.btn_tune.pack(side="left")
        self.cam_lbl = ttk.Label(camrow2, text="Camera starting…")
        self.cam_lbl.pack(side="left", padx=6)

        right = ttk.Frame(r)
        right.grid(row=1, column=1, sticky="n", **pad)

        # what is being captured
        sel = ttk.LabelFrame(right, text="Part")
        sel.pack(fill="x")
        sel.columnconfigure(1, weight=1)
        self.sel_widgets = []

        ttk.Label(sel, text="Piece:").grid(row=0, column=0, sticky="w", **pad)
        self.piece_var = tk.StringVar(value="top")
        pf = ttk.Frame(sel)
        pf.grid(row=0, column=1, sticky="w")
        for key in ("top", "middle", "base"):
            rb = ttk.Radiobutton(pf, text=key.capitalize(), value=key, variable=self.piece_var,
                                 command=self._on_piece)
            rb.pack(side="left", padx=2)
            self.sel_widgets.append(rb)

        ttk.Label(sel, text="Variant:").grid(row=1, column=0, sticky="w", **pad)
        self.variant_var = tk.StringVar()
        self.variant_box = ttk.Combobox(sel, textvariable=self.variant_var, state="readonly", width=26)
        self.variant_box.grid(row=1, column=1, sticky="ew", **pad)
        self.variant_box.bind("<<ComboboxSelected>>", lambda e: self._refresh_selection())
        self.sel_widgets.append(self.variant_box)

        ttk.Label(sel, text="Copy:").grid(row=2, column=0, sticky="w", **pad)
        self.copy_var = tk.StringVar(value="1")
        self.copy_spin = ttk.Spinbox(sel, values=COPIES, textvariable=self.copy_var, width=4,
                                     state="readonly", wrap=False,
                                     command=self._refresh_selection)
        self.copy_spin.grid(row=2, column=1, sticky="w", **pad)
        self.sel_widgets.append(self.copy_spin)

        ttk.Label(sel, text="Background:").grid(row=3, column=0, sticky="nw", **pad)
        self.bg_var = tk.StringVar(value="G")
        bf = ttk.Frame(sel)
        bf.grid(row=3, column=1, sticky="w")
        for i, (key, name) in enumerate(BACKGROUNDS.items()):
            rb = ttk.Radiobutton(bf, text=f"{name} ({key})", value=key, variable=self.bg_var,
                                 style="Toolbutton", command=self._refresh_selection)
            rb.grid(row=i // 2, column=i % 2, sticky="ew", padx=2, pady=1)
            self.sel_widgets.append(rb)

        ttk.Label(sel, text="Offset:").grid(row=4, column=0, sticky="w", **pad)
        self.offset_var = tk.StringVar(value=OFFSETS[0])
        of = ttk.Frame(sel)
        of.grid(row=4, column=1, sticky="w")
        for name in OFFSETS:
            rb = ttk.Radiobutton(of, text=name, value=name, variable=self.offset_var,
                                 style="Toolbutton", command=self._refresh_selection)
            rb.pack(side="left", padx=2)
            self.sel_widgets.append(rb)

        ttk.Label(sel, text="Session:").grid(row=5, column=0, sticky="w", **pad)
        self.session_var = tk.StringVar()
        ttk.Entry(sel, textvariable=self.session_var, width=6, state="readonly").grid(
            row=5, column=1, sticky="w", **pad)

        ttk.Label(sel, text="Split:").grid(row=6, column=0, sticky="w", **pad)
        sf = ttk.Frame(sel)
        sf.grid(row=6, column=1, sticky="w")
        self.split_lbl = ttk.Label(sf, text="")
        self.split_lbl.pack(side="left")
        self.btn_split = ttk.Button(sf, text="Change…", command=self.change_split)
        self.btn_split.pack(side="left", padx=6)
        self.sel_widgets.append(self.btn_split)

        ttk.Label(sel, text="Notes:").grid(row=7, column=0, sticky="w", **pad)
        self.notes_var = tk.StringVar()
        self.notes_entry = ttk.Entry(sel, textvariable=self.notes_var, width=28)
        self.notes_entry.grid(row=7, column=1, sticky="ew", **pad)
        self.sel_widgets.append(self.notes_entry)

        # rig controls
        rig = ttk.LabelFrame(right, text="Rig")
        rig.pack(fill="x", pady=(8, 0))
        self.btn_h = ttk.Button(rig, text="Home (h)", command=lambda: self.send("h"))
        self.btn_a = ttk.Button(rig, text="⟲ Jog CCW (a)", command=lambda: self.send("a"))
        self.btn_d = ttk.Button(rig, text="Jog CW (d) ⟳", command=lambda: self.send("d"))
        for b in (self.btn_h, self.btn_a, self.btn_d):
            b.pack(fill="x", padx=4, pady=2)
        al = ttk.Frame(rig)
        al.pack(fill="x", padx=4, pady=2)
        ttk.Label(al, text="Aligned with home:").pack(side="left")
        self.align_lbl = tk.Label(al, text="?", font=("Segoe UI", 11, "bold"), fg="gray40")
        self.align_lbl.pack(side="left", padx=4)

        # summary + capture buttons
        cap = ttk.Frame(r)
        cap.grid(row=2, column=0, columnspan=2, sticky="ew", **pad)
        self.summary_lbl = tk.Label(cap, text="", font=("Consolas", 13, "bold"), anchor="w")
        self.summary_lbl.pack(side="left", fill="x", expand=True)
        self.btn_stop = tk.Button(cap, text="■ STOP  (Esc)", command=self.stop,
                                  bg="#c62828", fg="white", activebackground="#8e0000",
                                  activeforeground="white", disabledforeground="#e8a0a0",
                                  font=("Segoe UI", 12, "bold"), padx=14, pady=4)
        self.btn_stop.pack(side="right", padx=(12, 4))
        r.bind("<Escape>", lambda e: self.stop())
        self.btn_redo = ttk.Button(cap, text="Redo last session", command=self.redo_last)
        self.btn_redo.pack(side="right", padx=4, ipady=6)
        self.btn_g = ttk.Button(cap, text=f"Capture {EXPECTED_SHOTS} positions",
                                command=self.start_capture)
        self.btn_g.pack(side="right", padx=4, ipady=6)

        # status + log
        self.status_lbl = tk.Label(r, text="Select a port and connect.", anchor="w",
                                   font=("Segoe UI", 12, "bold"), fg="black")
        self.status_lbl.grid(row=3, column=0, columnspan=2, sticky="ew", **pad)
        self.log = tk.Text(r, height=7, width=100, state="disabled", font=("Consolas", 9))
        self.log.grid(row=4, column=0, columnspan=2, sticky="ew", **pad)
        ttk.Label(r, text=f"Dataset: {DATASET_DIR}", foreground="gray40").grid(
            row=5, column=0, columnspan=2, sticky="w", padx=4)

    # -- helpers -----------------------------------------------------------
    def status(self, text, color="black"):
        self.status_lbl.configure(text=text, fg=color)
        self.log_line(text)

    def log_line(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", f"{datetime.now():%H:%M:%S}  {text}\n")
        if int(self.log.index("end-1c").split(".")[0]) > 300:
            self.log.delete("1.0", "50.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _update_buttons(self):
        connected = self.link.is_open
        ready = connected and self.busy is None
        for b in (self.btn_h, self.btn_a, self.btn_d):
            b.configure(state="normal" if ready else "disabled")
        self.btn_stop.configure(state="normal" if connected else "disabled")   # usable even while busy
        for b in (self.btn_g, self.btn_redo):     # no capturing while the camera is being tuned
            b.configure(state="normal" if ready and self.pending == 0 and not self.tuning else "disabled")
        self.btn_tune.configure(state="normal" if self.busy is None else "disabled")
        # selection is frozen while the rig is busy
        for w in self.sel_widgets:
            if isinstance(w, (ttk.Combobox, ttk.Spinbox)):
                w.configure(state="readonly" if self.busy is None else "disabled")
            else:
                w.configure(state="normal" if self.busy is None else "disabled")
        self.btn_conn.configure(text="Disconnect" if connected else "Connect")
        self.port_box.configure(state="disabled" if connected else "readonly")
        self.btn_refresh.configure(state="disabled" if connected else "normal")
        if not connected:
            self.conn_lbl.configure(text="● Disconnected", fg="gray40")
        elif self.busy:
            self.conn_lbl.configure(text=f"● Busy: {BUSY_TEXT[self.busy]}", fg="orange3")
        else:
            self.conn_lbl.configure(text="● Ready", fg="green4")

    def refresh_ports(self):
        ports = sorted(serial.tools.list_ports.comports(), key=lambda p: p.device)
        self.port_map = {f"{p.device} — {p.description}": p.device for p in ports}
        names = list(self.port_map)
        self.port_box["values"] = names
        if self.port_var.get() not in names:
            self.port_var.set(names[0] if names else "")

    def restart_camera(self):
        self.cam_lbl.configure(text="Camera starting…")
        label = self.cam_var.get()
        try:
            idx = int(label.split(":")[0])
        except ValueError:
            idx = CAMERA_INDEX
        self.log_line(f"Opening camera {label}")
        self.cam.start(idx)

    def open_tuning(self):
        if self.busy is not None:
            self.status("Wait until the rig is idle to change camera settings.", "orange3")
            return
        if self.tuning is not None:
            self.tuning.top.lift()
            return
        self.tuning = TuneWindow(self)
        self._update_buttons()
        self.status("Tuning camera — capture is disabled until you close the settings window.", "blue")

    def refresh_cameras(self):
        self.cam_box["values"] = [l for _, l in list_cameras()]

    # -- selection ---------------------------------------------------------
    def _variant_labels(self, piece):
        return [f"{code}  {desc}" for code, desc in VARIANTS[piece]]

    def _on_piece(self, keep_code=None):
        piece = self.piece_var.get()
        labels = self._variant_labels(piece)
        self.variant_box["values"] = labels
        cur = keep_code or self.variant_var.get().split(" ")[0]
        suffix = cur[1:] if cur else ""
        match = [l for l in labels if l.split(" ")[0][1:] == suffix]   # T-WC -> M-WC
        self.variant_var.set(match[0] if match else labels[0])
        self._refresh_selection()

    def selection(self):
        piece = self.piece_var.get()
        variant = self.variant_var.get().split(" ")[0]
        try:
            copy = int(self.copy_var.get())
        except ValueError:
            copy = 1
        if copy not in COPIES:
            copy = 1
        return {
            "piece": piece,
            "variant": variant,
            "copy": copy,
            "bg": self.bg_var.get(),
            "offset": self.offset_var.get(),
            "notes": one_line(self.notes_var.get()),
            "pid": Dataset.part_id(variant, copy),
        }

    def current_split(self, sel, parts=None):
        """(split, source) where source is parts.csv / override / rule."""
        parts = self.ds.parts() if parts is None else parts
        pid = sel["pid"]
        if pid in parts:
            return parts[pid]["split"], "parts.csv"
        if pid in self.split_override:
            return self.split_override[pid], "override"
        return default_split(sel["variant"], sel["copy"]), "rule"

    def _refresh_selection(self):
        if self._loading or not self.variant_var.get():
            return
        sel = self.selection()
        if self._notes_pid is not None and sel["pid"] != self._notes_pid:
            self.notes_var.set("")       # notes belong to one piece: don't carry them over
            sel["notes"] = ""
        self._notes_pid = sel["pid"]
        try:
            session = self.ds.next_session(sel["pid"])
            split, src = self.current_split(sel)
        except Exception as e:
            self.status(f"Can't read dataset: {e}", "red3")
            return
        self.session_var.set(f"{session:02d}")
        if sel["bg"] in TEST_ONLY_BACKGROUNDS:
            split, note = "test", f"forced by bg{sel['bg']}"
        else:
            note = "locked, in parts.csv" if src == "parts.csv" else src
        self.split_lbl.configure(text=f"{split}  ({note})",
                                 foreground="red3" if split == "test" else "black")
        self.summary_lbl.configure(
            text=f"{sel['pid']} | session {session:02d} | bg{sel['bg']} | {sel['offset']} | split: {split}")
        self._update_buttons()

    def change_split(self):
        sel = self.selection()
        pid = sel["pid"]
        split, src = self.current_split(sel)
        if src == "parts.csv":
            messagebox.showinfo("Split locked",
                                f"{pid} is already in parts.csv as '{split}'.\n"
                                f"Its split can't change once images exist "
                                f"(edit parts.csv and captures.csv by hand if it's wrong).",
                                parent=self.root)
            return
        rule = default_split(sel["variant"], sel["copy"])
        new = "train" if split == "test" else "test"
        if messagebox.askyesno("Change split",
                               f"The rule puts {pid} in '{rule}'.\n\n"
                               f"Change {pid} to '{new}'?\n\n"
                               f"Only do this on purpose: the wrong piece in test leaks "
                               f"data between train and test.",
                               icon="warning", default="no", parent=self.root):
            if new == rule:
                self.split_override.pop(pid, None)
            else:
                self.split_override[pid] = new
            self.log_line(f"Split for {pid} set to '{new}' (rule: {rule}).")
            self._refresh_selection()

    def _selection_file(self):
        return DATASET_DIR / ".last_selection.json"

    def _save_selection(self):
        sel = self.selection()
        data = {k: sel[k] for k in ("piece", "variant", "copy", "bg", "offset", "notes")}
        try:
            DATASET_DIR.mkdir(parents=True, exist_ok=True)
            self._selection_file().write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass

    def _load_selection(self):
        data = {}
        try:
            data = json.loads(self._selection_file().read_text(encoding="utf-8"))
        except Exception:
            pass
        self._loading = True
        piece = data.get("piece") if data.get("piece") in VARIANTS else "top"
        self.piece_var.set(piece)
        if data.get("copy") in COPIES:
            self.copy_var.set(str(data["copy"]))
        if data.get("bg") in BACKGROUNDS:
            self.bg_var.set(data["bg"])
        if data.get("offset") in OFFSETS:
            self.offset_var.set(data["offset"])
        self.notes_var.set(one_line(data.get("notes", "")))
        self._loading = False
        code = data.get("variant") if data.get("variant") in dict(VARIANTS[piece]) else None
        self._on_piece(keep_code=code)

    # -- connection --------------------------------------------------------
    def toggle_connect(self):
        if self.link.is_open:
            self.disconnect("Disconnected.")
        else:
            self.connect()

    def connect(self):
        dev = self.port_map.get(self.port_var.get())
        if not dev:
            self.status("No port selected.", "red3")
            return
        try:
            self.link.open(dev)
        except serial.SerialException as e:
            msg = str(e).lower()
            if not IS_WIN and ("denied" in msg or not os.access(dev, os.R_OK | os.W_OK)):
                hint = ("no permission. Run: sudo usermod -aG dialout $USER  "
                        "then log out and back in")
            elif "lock" in msg or "busy" in msg or "in use" in msg or ("denied" in msg and IS_WIN):
                hint = "in use by another program (Arduino IDE, serial monitor, another copy of this app?)"
            else:
                hint = "see log for details"
            self.status(f"Could not open {dev}: {hint}.", "red3")
            self.log_line(f"  error was: {e}")
            return
        self.busy = None
        self._update_buttons()
        self.status(f"Connected to {dev}. Ready.", "green4")

    def disconnect(self, reason, color="black"):
        self.link.close()
        self.busy = None
        self._update_buttons()
        self.status(reason, color)

    # -- commands ----------------------------------------------------------
    def send(self, cmd):
        """Send one command char. Returns True if it went out."""
        if not self.link.is_open:
            self.status("Not connected.", "red3")
            return False
        if self.busy is not None:          # hard lock: nothing goes out while busy
            self.status(f"Busy ({BUSY_TEXT[self.busy]}). Wait for ESP32.", "orange3")
            return False
        self.busy = cmd                    # lock BEFORE writing
        self.busy_since = time.monotonic()
        self.timeout_warned = False
        self._update_buttons()
        try:
            self.link.write_char(cmd)
        except Exception as e:
            self.disconnect(f"Send failed ({e}). Port closed.", "red3")
            return False
        if cmd != "g":
            self.status({"h": "Homing…", "a": "Jogging CCW…", "d": "Jogging CW…"}[cmd], "blue")
        return True

    def _can_capture(self):
        if not self.link.is_open:
            self.status("Not connected.", "red3")
        elif self.busy is not None:
            self.status(f"Busy ({BUSY_TEXT[self.busy]}). Wait for ESP32.", "orange3")
        elif self.pending:
            self.status("Still saving the previous photos…", "orange3")
        elif not self.cam.running:
            self.status("Camera not ready. Can't capture.", "red3")
        else:
            return True
        return False

    def start_capture(self):
        if not self._can_capture():
            return
        sel = self.selection()
        pid, bg = sel["pid"], sel["bg"]
        try:
            self.ds.check_writable()
            n = self.ds.prune_missing()
            if n:
                self.log_line(f"captures.csv: removed {n} row(s) whose images were deleted "
                              f"(backup: captures.csv.bak)")
            session = self.ds.next_session(pid)
            parts = self.ds.parts()
        except PermissionError:
            self.status("parts.csv or captures.csv is open in another program (Excel?). Close it.", "red3")
            return
        except Exception as e:
            self.status(f"Can't read dataset: {e}", "red3")
            return

        paths = [self.ds.image_path(pid, session, bg, p) for p in range(1, EXPECTED_SHOTS + 1)]
        clash = [p for p in paths if p.exists()]
        if clash:
            self.status(f"Aborted: {clash[0].name} already exists. Nothing overwritten.", "red3")
            return

        # parts.csv: one row per physical piece, added on first capture
        if pid in parts:
            split = parts[pid]["split"]
        else:
            split, _ = self.current_split(sel, parts)
            if sel["variant"].endswith("-WC"):
                colour = simpledialog.askstring(
                    "Wrong colour", f"What colour is {pid}?",
                    initialvalue=DEFAULT_WRONG_COLOUR, parent=self.root)
                if colour is None:
                    self.status("Capture cancelled.", "orange3")
                    return
                colour = one_line(colour).lower() or DEFAULT_WRONG_COLOUR
            else:
                colour = PIECE_COLOUR[sel["piece"]]
            row = Dataset.make_part_row(sel["variant"], sel["copy"], colour, split, sel["notes"])
            try:
                if self.ds.add_part_if_new(row):
                    self.log_line(f"New part in parts.csv: {pid} ({colour}, {split})")
            except Exception as e:
                self.status(f"Can't write parts.csv: {e}", "red3")
                return
            self.split_override.pop(pid, None)

        self.cap = {
            "pid": pid, "session": session, "bg": bg, "paths": paths,
            "split": "test" if bg in TEST_ONLY_BACKGROUNDS else split,
            "piece": sel["piece"], "variant": sel["variant"], "copy": sel["copy"],
            "notes": sel["offset"] + (f" | {sel['notes']}" if sel["notes"] else ""),
            "shots": 0, "saved": 0, "aborted": False,
        }
        self._save_selection()
        if self.send("g"):
            self.status(f"Capturing {pid} s{session:02d}… 0/{EXPECTED_SHOTS}", "blue")
            self._refresh_selection()
        else:
            self.cap = None

    def redo_last(self):
        if not self._can_capture():
            return
        sel = self.selection()
        pid = sel["pid"]
        try:
            s = self.ds.last_session(pid)
            if s is None:
                self.status(f"No sessions yet for {pid}.", "orange3")
                return
            nfiles = len(self.ds.session_files(pid, s))
            nrows = self.ds.count_capture_rows(pid, s)
        except Exception as e:
            self.status(f"Can't read dataset: {e}", "red3")
            return
        if not messagebox.askyesno(
                "Redo last session",
                f"Delete {pid} session {s:02d}?\n\n"
                f"  {nfiles} image(s) in raw/{pid}/\n"
                f"  {nrows} row(s) in captures.csv\n\n"
                f"Then capture it again as:\n"
                f"  {pid} | session {s:02d} | bg{sel['bg']} | {sel['offset']}",
                icon="warning", default="no", parent=self.root):
            return
        try:
            files, rows = self.ds.delete_session(pid, s)
        except PermissionError:
            self.status("captures.csv is open in another program (Excel?). Close it. Nothing deleted.", "red3")
            return
        except Exception as e:
            self.status(f"Redo failed: {e}", "red3")
            return
        self.log_line(f"Deleted {pid} s{s:02d}: {files} images, {rows} csv rows.")
        self._refresh_selection()
        self.start_capture()

    def _set_align(self, tok):
        if tok in ("AT", "HOK"):
            self.align_lbl.configure(text="YES", fg="green4")
        elif tok == "AF":
            self.align_lbl.configure(text="NO", fg="orange3")
        elif tok == "E":
            self.align_lbl.configure(text="? (error)", fg="red3")

    def on_token(self, tok, t):
        b = self.busy
        if tok == "ES":
            self.stop_sent = None
            self.align_lbl.configure(text="? (stopped)", fg="red3")
            if b is not None:
                self._finish(b, "ES")
            else:
                self.status("STOPPED (ESP32 confirmed). Press Home before the next capture.", "red3")
            return
        if tok == "K":
            c = self.cap
            if b != "g" or c is None:
                self.log_line("ESP32: K (not capturing, ignored)")
                return
            c["shots"] += 1
            n = c["shots"]
            if n > EXPECTED_SHOTS:
                self.status(f"Extra K #{n} from ESP32 ignored (expected {EXPECTED_SHOTS}).", "orange3")
                return
            if c["aborted"]:
                self.log_line(f"K #{n}: session aborted, not saved.")
                if n == EXPECTED_SHOTS:
                    self._start_return(c)
                return
            path = c["paths"][n - 1]
            meta = {
                "file": path.relative_to(self.ds.root).as_posix(),
                "part_id": c["pid"], "piece": c["piece"], "variant": c["variant"],
                "copy": c["copy"], "session": c["session"], "background": c["bg"],
                "position": n, "split": c["split"], "notes": c["notes"],
            }
            self.pending += 1
            self._update_buttons()
            self.saver.add(t, path, meta)
            self.status(f"Capturing {c['pid']} s{c['session']:02d}… {n}/{EXPECTED_SHOTS}", "blue")
            if n == EXPECTED_SHOTS:
                self._start_return(c)
            return

        self._set_align(tok)
        if b is None:
            if tok == "E":
                self.status("ESP32 reported ERROR — homing failed, manual intervention needed.", "red3")
            elif tok == "HOK":
                self.status("ESP32: home reached.", "green4")
            else:
                self.log_line(f"ESP32: {tok}")
            return
        if b == "g" and tok == "AF":
            c = self.cap
            if c is None or c["shots"] == 0:
                self._finish("g", "AF")        # g refused: plate not aligned with home
                return
        if tok not in DONE_TOKENS[b]:
            self.log_line(f"ESP32: {tok} (still waiting)")
            return
        self._finish(b, tok)

    def _start_return(self, c):
        """After the 8th K the plate drives back; the ESP32 ends with an empty line."""
        c["phase"] = "returning"
        c["last_k"] = time.monotonic()
        self.status(f"{c['pid']} s{c['session']:02d}: {c['shots']} photos taken. Plate returning…", "blue")

    def on_eol(self):
        c = self.cap
        if self.busy == "g" and c is not None and c.get("phase") == "returning":
            self._finish("g", "DONE")

    def _finish(self, b, tok):
        """Unlock after command b. tok = final reply, "DONE" (sequence finished), "FALLBACK" or "ES" (emergency stop)."""
        self.busy = None
        self._update_buttons()
        if b == "g":
            c = self.cap or {"shots": 0, "pid": "?", "session": 0, "aborted": False}
            name = f"{c['pid']} s{c['session']:02d}"
            n = c["shots"]
            c["phase"] = "done"
            end = "Plate returned to start." if tok in ("DONE", "FALLBACK") else ""
            if tok == "ES":
                c["phase"] = "stopped"
                if n >= EXPECTED_SHOTS:
                    self.status(f"{name}: STOPPED after all {n} photos (they are saved). "
                                f"Press Home before the next capture.", "red3")
                else:
                    self.status(f"{name}: STOPPED after {n}/{EXPECTED_SHOTS} photos. "
                                f"Press Home, then Redo last session.", "red3")
            elif tok == "AF" and n == 0:
                self.status("Plate NOT aligned with home — nothing captured. Press Home (h) first.", "orange3")
            elif c["aborted"]:
                self.status(f"{name} ABORTED (file name clash). Nothing overwritten.", "red3")
            elif tok == "E" and n == EXPECTED_SHOTS:
                self.status(f"{name}: {n} photos saved, but homing FAILED — fix the rig, then press Home.", "red3")
            elif tok == "E":
                self.status(f"{name}: ERROR after {n} photos — fix the rig, then Redo.", "red3")
            elif n != EXPECTED_SHOTS:
                self.status(f"{name}: got {n}/{EXPECTED_SHOTS} photos. {end} Use Redo last session.", "orange3")
            else:
                self.status(f"{name} done: {n} photos. {end}", "green4")
                if tok == "FALLBACK":
                    self.log_line("  (end-of-sequence line not received; finished on time)")
            self._refresh_selection()
        elif tok == "ES":
            self.status(f"STOPPED while {BUSY_TEXT[b]}. Press Home before the next capture.", "red3")
        elif b == "h":
            if tok == "HOK":
                self.status("Home reached.", "green4")
            else:
                self.status("Homing FAILED — manual intervention needed.", "red3")
        else:
            if tok == "AT":
                self.status("Jog done: aligned with home.", "green4")
            elif tok == "AF":
                self.status("Jog done: not aligned.", "orange3")
            else:
                self.status("Jog ERROR reported by ESP32.", "red3")

    def stop(self):
        """EMERGENCY STOP: sends "s" at any time, bypassing the busy lock."""
        if not self.link.is_open:
            self.status("Not connected — STOP not sent. Cut power if the rig is moving!", "red3")
            return
        try:
            self.link.write_char("s")
        except Exception as e:
            self.disconnect(f"STOP could not be sent ({e}). Cut power if the rig is moving!", "red3")
            return
        if self.busy in ("g", "h"):
            self.stop_sent = time.monotonic()
            self.status("STOP sent — waiting for ESP32 to confirm…", "red3")
        elif self.busy:
            self.status("STOP sent. (A jog is a tiny move and ends by itself.)", "orange3")
        else:
            self.status("STOP sent. Nothing was running.", "orange3")

    def _on_saved(self, ok, path, err, exists):
        self.pending = max(0, self.pending - 1)
        c = self.cap
        if ok:
            if c is not None:
                c["saved"] += 1
            self.log_line(f"Saved {path.name}")
        elif exists:
            if c is not None:
                c["aborted"] = True
            self.status(f"{path.name} already exists — session aborted, nothing overwritten.", "red3")
        else:
            self.status(f"Photo NOT saved ({path.name}): {err}", "red3")
        if self.pending == 0 and self.busy is None:
            self._refresh_selection()
        else:
            self._update_buttons()

    # -- loops -------------------------------------------------------------
    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "tok":
                    self.last_rx = time.monotonic()
                    self.on_token(ev[1], ev[2])
                elif kind == "eol":
                    self.on_eol()
                elif kind == "text":
                    self.last_rx = time.monotonic()
                    self.log_line(f"ESP32 (ignored): {ev[1]}")
                elif kind == "lost":
                    if self.link.is_open:
                        self.disconnect(f"Connection lost ({ev[1]}). Port closed.", "red3")
                elif kind == "cam":
                    short = ev[2].split(" –")[0]
                    if "NOT confirmed" in ev[2]:
                        short += " ⚠ settings"
                        self.status(ev[2], "orange3")
                    elif ev[1]:
                        short += ", manual settings"
                        self.log_line(ev[2])
                    self.cam_lbl.configure(text=short)
                    if not ev[1]:
                        self.log_line(ev[2])
                elif kind == "saved":
                    self._on_saved(*ev[1:])
        except queue.Empty:
            pass

        if self.stop_sent is not None and time.monotonic() - self.stop_sent > STOP_REPLY_S:
            self.stop_sent = None
            self.status("ESP32 did NOT confirm STOP — the rig may still be moving! "
                        "Press STOP again or cut power.", "red3")

        c = self.cap
        if (self.busy == "g" and c is not None and c.get("phase") == "returning"
                and time.monotonic() - c["last_k"] > SEQUENCE_END_FALLBACK_S):
            self._finish("g", "FALLBACK")

        if self.busy and not self.timeout_warned:
            limit = REPLY_TIMEOUT_S[self.busy]
            if time.monotonic() - self.busy_since > limit:
                self.timeout_warned = True
                self.status(f"No reply from ESP32 after {limit}s. Still locked — "
                            f"check the rig: press STOP, or Disconnect.", "red3")

        if not self._closed:
            self.root.after(20, self._poll)   # also lets Ctrl+C signals get handled

    def _preview(self):
        frame, n = self.cam.latest()
        if frame is None:
            if self._last_n != -1:
                self.preview.configure(image=self._blank)
                self._last_n = -1
        elif n != self._last_n:
            self._last_n = n
            h, w = frame.shape[:2]
            s = min(PREVIEW_W / w, PREVIEW_H / h)
            small = cv2.resize(frame, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
            self._photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)))
            self.preview.configure(image=self._photo)
        if not self._closed:
            self.root.after(40, self._preview)

    # -- shutdown ----------------------------------------------------------
    def shutdown(self):
        """Close the port and camera. Safe to call many times, from any path."""
        self.link.close()
        self.cam.stop()

    def on_close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._save_selection()
        except Exception:
            pass
        self.shutdown()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _tk_error(self, exc, val, tb):
        traceback.print_exception(exc, val, tb)
        try:
            self.status(f"Internal error: {val}", "red3")
        except Exception:
            pass


# ================================================================== safety nets
def install_safety_nets(app: App):
    """Every way the program can end closes the serial port first."""
    def cleanup():
        try:
            app.link.close()
        except Exception:
            pass
        try:
            app.cam.stop()
        except Exception:
            pass

    # 1) normal interpreter exit
    atexit.register(cleanup)

    # 2) Ctrl+C / kill
    def on_signal(signum, frame):
        cleanup()
        try:
            app.root.after(0, app.on_close)
        except Exception:
            sys.exit(0)
    for name in ("SIGINT", "SIGTERM", "SIGBREAK", "SIGHUP"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), on_signal)
            except (ValueError, OSError):
                pass

    # 3) unhandled crash in the main thread
    old_hook = sys.excepthook
    def excepthook(*args):
        cleanup()
        old_hook(*args)
    sys.excepthook = excepthook

    # 4) Windows: console window closed with its X button / logoff / shutdown
    keep = None
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes
            HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
            def console_handler(event):
                cleanup()
                return False        # let Windows / Python continue normally
            keep = HANDLER(console_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(keep, True)
        except Exception:
            pass
    return keep   # must stay referenced


def main():
    root = tk.Tk()
    app = App(root)
    _keep = install_safety_nets(app)
    try:
        root.mainloop()
    finally:
        app.shutdown()     # 5) whatever happened in mainloop
        del _keep


if __name__ == "__main__":
    main()
