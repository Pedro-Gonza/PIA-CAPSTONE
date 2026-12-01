"""
DEMO-only dataset capture: saves the 8 full-resolution photos of an inspection in the exact layout the
model developer's train_v2.py reads (load_dataset):

    <dataset>/captures.csv   file,part_id,piece,variant,copy,session,background,position,split,lighting,notes,...
    <dataset>/parts.csv      part_id,piece,variant,colour,missing,fused,shape,wrong_colour,split,notes
    <dataset>/raw/<part_id>/<part_id>_sNN_bg<X>_pN.jpg       N = 1..8 (turntable stop)

Only DEMO writes here (every mode keeps the photos of each inspection in its own data folder). If <dataset> already holds the developer's own captures.csv / parts.csv,
new rows are appended with THEIR column order (extra columns are left empty).
"""

import csv
import re
import threading
from datetime import datetime
from pathlib import Path

import cv2

CAPTURE_COLS = ["file", "part_id", "piece", "variant", "copy", "session", "background", "position", "split",
                "lighting", "notes", "timestamp", "source"]
PART_COLS = ["part_id", "piece", "variant", "colour", "missing", "fused", "shape", "wrong_colour", "split", "notes"]
PIECE_OF = {"T": "top", "M": "middle", "B": "base"}


class DatasetWriter:
    def __init__(self, root, variants=None):
        self.root = Path(root)
        self.variants = variants or {}           # pipeline.json "variants" (flags per code)
        self._lock = threading.Lock()
        self.saved = 0

    # ---------------------------------------------------------------- helpers
    def next_session(self, part_id):
        """Next free session number for this piece (looks at captures.csv and at the files on disk)."""
        best = 0
        cap = self.root / "captures.csv"
        if cap.exists():
            try:
                with open(cap, newline="", encoding="utf-8-sig") as f:
                    for r in csv.DictReader(f):
                        if (r.get("part_id") or "").strip() == part_id:
                            try:
                                best = max(best, int(r.get("session") or 0))
                            except ValueError:
                                pass
            except Exception:
                pass
        d = self.root / "raw" / part_id
        if d.is_dir():
            for p in d.glob(f"{part_id}_s*_*.jpg"):
                m = re.search(r"_s(\d+)_", p.name)
                if m:
                    best = max(best, int(m.group(1)))
        return best + 1

    def _append(self, name, cols, row):
        path = self.root / name
        cols_now = cols
        if path.exists():                                   # existing file: keep ITS columns (extras dropped)
            with open(path, newline="", encoding="utf-8-sig") as f:
                head = next(csv.reader(f), None)
            if head:
                cols_now = head
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols_now, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)

    def _ensure_part(self, part_id, piece, variant, split, colour):
        path = self.root / "parts.csv"
        if path.exists():
            with open(path, newline="", encoding="utf-8-sig") as f:
                if any((r.get("part_id") or "").strip() == part_id for r in csv.DictReader(f)):
                    return
        v = self.variants.get(variant, {})
        self._append("parts.csv", PART_COLS, {
            "part_id": part_id, "piece": piece, "variant": variant, "colour": colour,
            "missing": int(v.get("missing", 0)), "fused": int(v.get("fused", 0)), "shape": int(v.get("shape", 0)),
            "wrong_colour": int(v.get("wrong_colour", variant.endswith("-WC"))), "split": split,
            "notes": "added by AI Vision Inspector (DEMO dataset capture)"})

    # ---------------------------------------------------------------- save one inspection
    def save(self, frames, variant, copy, background="X", split="train", lighting="on", colour="", notes=""):
        """Blocking: write 8 JPEGs + rows. Returns (part_id, session, files)."""
        variant = variant.strip().upper()
        part_id = f"{variant}-{int(copy)}"
        piece = "none" if variant == "NP" else PIECE_OF.get(variant[:1], "?")
        bg = re.sub(r"[^A-Za-z0-9]", "", background or "X").upper() or "X"
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            session = self.next_session(part_id)
            folder = self.root / "raw" / part_id
            folder.mkdir(parents=True, exist_ok=True)
            files, now = [], datetime.now().isoformat(timespec="seconds")
            for k, fr in enumerate(frames, start=1):
                if fr is None:
                    continue
                name = f"{part_id}_s{session:02d}_bg{bg}_p{k}.jpg"
                ok, enc = cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 95])
                if not ok:
                    raise IOError(f"could not encode view {k}")
                enc.tofile(str(folder / name))
                rel = f"raw/{part_id}/{name}"
                files.append(rel)
                self._append("captures.csv", CAPTURE_COLS, {
                    "file": rel, "part_id": part_id, "piece": piece, "variant": variant, "copy": int(copy),
                    "session": session, "background": bg, "position": k, "split": split, "lighting": lighting,
                    "notes": notes, "timestamp": now, "source": "inspector-demo"})
            self._ensure_part(part_id, piece, variant, split, colour)
            self.saved += 1
        return part_id, session, files
