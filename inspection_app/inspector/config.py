"""
Configuration: config.json next to the program.

Only the settings below exist. When the program starts, config.json is cleaned: unknown keys (left over
from older versions) are dropped and missing ones are filled in, then the file is written back.
Keys starting with "_" are comments.
"""

import copy
import json
import os
import sys
from pathlib import Path

APP_NAME = "AI Vision Inspector"
VERSION = "5.4.0"


def app_dir() -> Path:
    """Folder that holds config.json, models/ and data/ (works when frozen too)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


DEFAULTS = {
    "station_name": "Inspection Station 01",
    "line_name": "Desk Assembly Line",
    "ui": {
        "language": "en",
        "_language": "en = English, es = Español (also the EN/ES button in the top bar).",
        "fullscreen": False,
    },
    "esp32": {
        "port": "",
        "_port": "Turntable ESP32. Empty = auto-detect (CP210x / CH340 USB adapters).",
        "auto_connect": True,
    },
    "light": {
        "port": "",
        "_port": "Overhead-light ESP32 ('o' = ON, 'f' = OFF). Pick it in CONFIGURATION; never auto-detected.",
        "auto_connect": True,
        "use_during_inspection": True,
    },
    "camera": {
        "index": 0,
        "settle_s": 0.15,
        "_settle_s": "A photo is the first frame captured this long after the turntable's 'K'.",
        "jpeg_quality": 95,
        "lock": {
            "enabled": True,
            "autofocus": 0, "focus": 65,
            "auto_exposure": 0.25, "exposure": -7, "gain": 0,
            "auto_wb": 0, "wb_temperature": 4600,
            "warmup_frames": 15,
        },
        "_lock": "Applied every time the camera opens (Windows DirectShow values): auto_exposure 0.25 = manual, "
                 "exposure -7 (-6 overexposed the pale top piece), focus 0-250 in steps of 5.",
    },
    "ai": {
        "piece_min": 0.70,
        "_piece_min": "Piece-type confidence below this -> the operator picks the piece type (it sets the cobot's "
                      "pick height).",
        "uncertain_below": 0.60,
        "_uncertain_below": "Defect-type confidence below this is shown as 'low confidence' (does not stop the line).",
        "threads": 4,
    },
    "labels": {
        "min_conf": 0.75,
        "_min_conf": "Label boxes at or above this confidence are drawn (slider next to LABELS).",
    },
    "plc": {
        "host": "10.40.43.150",
        "_host": "TM221CE24T (program 'Demostraciones'). The PC must be on 10.40.43.x / 255.255.255.0.",
        "port": 502,
        "unit_id": 1,
        "_unit_id": "Any value except 255 (on the M221, 255 addresses %IWM/%QWM, not %MW).",
    },
    "storage": {
        "data_dir": "data",
    },
    "dataset": {
        "folder": "",
        "_folder": "DEMO only: where dataset photos go (empty = <data_dir>/dataset), train_v2.py file format.",
        "background": "X",
        "split": "train",
    },
}

# DEMO: real turntable, light, camera and model; no PLC - the operator does the PLC / cobot steps.
DEMO_OVERRIDES = {
    "esp32": {"auto_connect": False},
    "storage": {"data_dir": "data_demo"},
}
# SIMULATOR: no hardware at all; START asks for 8 photos and the whole cycle is simulated around them.
SIM_OVERRIDES = {
    "esp32": {"port": "SIMULATOR", "auto_connect": True},
    "light": {"port": "SIMULATOR-LIGHT", "auto_connect": True},
    "storage": {"data_dir": "data_sim"},
}


def clean(base, user):
    """Keep only the keys of `base`, with the user's values where they have the right type."""
    out = {}
    for k, v in base.items():
        u = user.get(k) if isinstance(user, dict) else None
        if isinstance(v, dict):
            out[k] = clean(v, u if isinstance(u, dict) else {})
        elif k.startswith("_") or u is None or isinstance(v, bool) != isinstance(u, bool):
            out[k] = copy.deepcopy(v)
        elif isinstance(v, (int, float)) and isinstance(u, (int, float)):
            out[k] = u
        elif type(u) is type(v):
            out[k] = u
        else:
            out[k] = copy.deepcopy(v)
    return out


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Config:
    def __init__(self, path=None, mode="normal"):
        self.path = Path(path) if path else app_dir() / "config.json"
        self.mode = mode                      # normal (INSPECTOR) | demo | sim
        self.error = None
        self.cleaned = False                  # True when an older config.json was tidied up at start-up
        self.data = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                user = json.loads(self.path.read_text(encoding="utf-8"))
                if user.get("version") != VERSION:
                    lock = (user.get("camera") or {}).get("lock") or {}
                    if lock.get("exposure") == -6:
                        lock["exposure"] = -7          # 5.4: -6 overexposed the pale top piece
                self.data = clean(DEFAULTS, user)
                tidy = {"version": VERSION, **self.data}
                if tidy != user:
                    self.cleaned = True
                    self._write(tidy)
            except Exception as e:
                self.error = f"config.json could not be read ({e}). Using defaults."
        else:
            self._write({"version": VERSION, **self.data})
        if mode == "demo":
            self.data = merge(self.data, DEMO_OVERRIDES)
        elif mode == "sim":
            self.data = merge(self.data, SIM_OVERRIDES)

    def __getitem__(self, key):
        return self.data[key]

    def resolve(self, p) -> Path:
        p = Path(p)
        return p if p.is_absolute() else app_dir() / p

    def set_and_save(self, section, key, value, persist=False):
        """Change one value and persist it (not in simulator mode unless persist=True)."""
        self.data[section][key] = value
        if (self.mode == "sim" and not persist) or self.error:
            return
        try:
            on_disk = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {"version": VERSION}
            on_disk.setdefault(section, {})[key] = value
            self._write(on_disk)
        except Exception:
            pass

    def _write(self, data):
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            pass
