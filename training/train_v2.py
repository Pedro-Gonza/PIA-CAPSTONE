#!/usr/bin/env python3
"""
train_v2.py - inspection model, version 2 (multi-background, strict piece separation)
======================================================================================

Dataset (exactly as the capture GUI writes it):
    <data>/captures.csv   file,part_id,piece,variant,copy,session,background,position,split,...,notes
    <data>/parts.csv      part_id,piece,variant,colour,missing,fused,shape,wrong_colour,split,notes
    <data>/raw/<part_id>/<part_id>_sNN_bg<X>_pN.jpg

Data separation (strict - test pieces NEVER reach training):
  * TRAINING pieces (split=train in parts.csv)  -> train + validation (validation = a random
    ~15% of their sessions, used only to pick the epoch and stop early).
  * TEST pieces (split=test in parts.csv)       -> test pool only.
  * Hold-out backgrounds (default: X = production line) -> test pool only, for every piece.
  Every model is scored on ALL test images (after training, and with the 'evaluate' command).
  Every wrong or uncertain inspection is listed in the report; every test image is listed in
  errors_<tag>.csv with the model's answer for that single view.

Model
  * Shape classifier (EfficientNet-B0, ImageNet pre-trained) on a fixed crop around the plate:
    T-OK T-WS T-DW T-BX  M-OK M-NS M-FS M-BS  B-OK B-NP B-SW B-DC.  Trained colour-blind
    (strong random colour changes) so a piece is judged by its shape only.
  * Colour check (no training examples needed): inside the magenta plate, every non-magenta
    pixel belongs to the piece; its colour histogram is compared with the histograms of the
    training pieces of the same type. Too different -> wrong colour. The threshold comes
    from training pieces only (leave-one-session-out). The green test pieces only measure it.
  * One inspection = one session; view probabilities are averaged, colour scores take the median.
  * Early stopping on validation loss (--patience, default 8 epochs).

Usage
    python train_v2.py check   --data dataset          # summary + split + roi_preview.jpg
    python train_v2.py train   --data dataset          # train, test, export
    python train_v2.py train   --data dataset --final --epochs N   # production model: train on
                                                        # train+val sessions of training pieces
    python train_v2.py predict --deploy work_v2/deploy_v2 --images dataset/raw/T-WC-1
    python train_v2.py bench   --deploy work_v2/deploy_v2 --images dataset/raw/T-OK-4   # speed on this PC
    python train_v2.py evaluate --data dataset --deploy work_v2/deploy_v2   # score ANY exported model
    python train_v2.py predict --deploy work_v2/deploy_v2 --images dataset/raw/M-FS-2 --draw boxes
        (--draw saves every view with a rectangle around the defect / wrong-colour area)
    python train_v2.py export  --out work_v2 --tag v2    # re-export an existing model (adds defect maps)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

# ----------------------------------------------------------------------------- variant table
# code: (piece, missing, fused, shape, wrong_colour, description)
# *-WC = correct shape, wrong filament colour. The classifier learns the 12 shape codes; wrong
# colour is decided by the colour check. A *-WC inspection is scored as shape *-OK + wrong colour.
VARIANTS = {
    "T-OK": ("top", 0, 0, 0, 0, "correct"),
    "T-WS": ("top", 1, 0, 0, 0, "no front/rear windshield openings"),
    "T-DW": ("top", 1, 0, 0, 0, "no door-window openings"),
    "T-BX": ("top", 0, 0, 1, 0, "box-shaped shell"),
    "T-WC": ("top", 0, 0, 0, 1, "wrong colour"),
    "M-OK": ("middle", 0, 0, 0, 0, "correct"),
    "M-NS": ("middle", 1, 0, 0, 0, "no seats"),
    "M-FS": ("middle", 0, 1, 0, 0, "front seats fused"),
    "M-BS": ("middle", 0, 0, 1, 0, "blocky seats"),
    "M-WC": ("middle", 0, 0, 0, 1, "wrong colour"),
    "B-OK": ("base", 0, 0, 0, 0, "correct"),
    "B-NP": ("base", 1, 0, 0, 0, "no peg connectors"),
    "B-SW": ("base", 0, 0, 1, 0, "square wheels"),
    "B-DC": ("base", 0, 0, 1, 0, "deformed contour"),
    "B-WC": ("base", 0, 0, 0, 1, "wrong colour"),
    "NP": ("none", 0, 0, 0, 0, "no piece on the plate"),
}
FLAG_NAMES = ("missing", "fused", "shape", "wrong_colour")
UNCERTAIN_BELOW = 0.6
PIECE_MIN = 0.90          # below this the piece TYPE is not trusted -> do not pick (cobot safety)
SHAPES = [k for k in VARIANTS if not k.endswith("-WC")]
PIECE_PREFIX = {"top": "T", "middle": "M", "base": "B"}


def shape_of(variant):
    return variant[:2] + "OK" if variant.endswith("-WC") else variant
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def log(msg=""):
    print(msg, flush=True)


def imread(path):
    data = np.fromfile(str(path), dtype=np.uint8)          # works with any Windows path
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise IOError(f"cannot read {path}")
    return img


def imwrite(path, img):
    ok, buf = cv2.imencode(Path(path).suffix or ".jpg", img)
    buf.tofile(str(path))


# ----------------------------------------------------------------------------- Windows ROCm fixes
def rocm_workarounds():
    """AMD Windows ROCm bugs: MIOpen BatchNorm compile failure + mixed precision NaN."""
    import torch
    if not (sys.platform == "win32" and getattr(torch.version, "hip", None) and torch.cuda.is_available()):
        return False
    if os.environ.get("INSP_MIOPEN", "auto").lower() == "on":
        return False
    import torch.nn.functional as F
    if not getattr(F.batch_norm, "_patched", False):
        original = F.batch_norm

        def batch_norm(*a, **k):
            prev = torch.backends.cudnn.enabled
            torch.backends.cudnn.enabled = False
            try:
                return original(*a, **k)
            finally:
                torch.backends.cudnn.enabled = prev
        batch_norm._patched = True
        F.batch_norm = batch_norm
    if os.environ.get("INSP_MIOPEN", "").lower() == "off":
        torch.backends.cudnn.enabled = False
    log("[rocm] Windows ROCm detected: BatchNorm workaround on, mixed precision off")
    return True


def hard_exit(code=0):
    """Windows ROCm processes can hang at exit: terminate without running GPU shutdown code."""
    sys.stdout.flush()
    sys.stderr.flush()
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.TerminateProcess(k.GetCurrentProcess(), int(code) & 0xFFFFFFFF)
    os._exit(int(code))


# ----------------------------------------------------------------------------- dataset
def lighting_of(row):
    for key in ("lighting", "light"):
        v = (row.get(key) or "").strip().lower()
        if v:
            return v
    n = (row.get("notes") or "").lower()
    if re.search(r"light\s*off", n):
        return "off"
    if re.search(r"light\s*on", n):
        return "on"
    return "default"


def load_dataset(data: Path):
    cap_file, parts_file = data / "captures.csv", data / "parts.csv"
    if not cap_file.exists():
        raise SystemExit(f"Missing {cap_file}")
    parts = {}
    if parts_file.exists():
        with open(parts_file, newline="", encoding="utf-8-sig") as f:
            parts = {r["part_id"].strip(): r for r in csv.DictReader(f) if r.get("part_id")}
    else:
        log(f"WARN  {parts_file} not found - using captures.csv only")
    rows, missing, unknown, seen = [], [], [], set()
    with open(cap_file, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if not r.get("file"):
                continue
            rel = r["file"].strip().replace("\\", "/")
            if rel in seen:
                continue                                     # duplicate row (e.g. a redone capture)
            seen.add(rel)
            path = data / rel
            if not path.exists():
                missing.append(rel)
                continue
            pid = r["part_id"].strip()
            variant = (r.get("variant") or parts.get(pid, {}).get("variant", "")).strip().upper()
            prow = parts.get(pid, {})
            if str(prow.get("wrong_colour", "0")).strip() in ("1", "yes", "true") and variant.endswith("-OK"):
                variant = variant[:2] + "WC"                 # parts.csv stores shape=OK + wrong_colour=1
            if variant not in VARIANTS:
                unknown.append(f"{rel} ({variant})")
                continue
            m = re.search(r"_p(\d+)", Path(rel).stem)
            rows.append({
                "file": path, "rel": rel, "part_id": pid, "variant": variant, "piece": VARIANTS[variant][0],
                "shape": shape_of(variant), "wc": int(variant.endswith("-WC")),
                "session": int(r.get("session") or re.search(r"_s(\d+)", rel).group(1)),
                "position": int(r.get("position") or (m.group(1) if m else 0)),
                "background": (r.get("background") or "?").strip().upper(),
                "light": lighting_of(r),
                "parts_split": (prow.get("split") or r.get("split") or "train").strip().lower(),
            })
    if missing:
        log(f"WARN  {len(missing)} images listed in captures.csv were not found (skipped), e.g. {missing[:3]}")
    if unknown:
        log(f"WARN  {len(unknown)} rows with an unknown variant code (skipped), e.g. {unknown[:3]}")
    listed = {r["file"].resolve() for r in rows}
    if (data / "raw").exists():
        extra = [p for p in (data / "raw").rglob("*.jpg") if p.resolve() not in listed]
        if extra:
            log(f"WARN  {len(extra)} images in raw/ are not in captures.csv (ignored), e.g. {[e.name for e in extra[:3]]}")
    if not rows:
        raise SystemExit("No usable images found")
    for r in rows:
        r["sid"] = f"{r['part_id']}|s{r['session']:02d}|{r['background']}"
    return rows


def sessions_of(rows):
    s = {}
    for r in rows:
        if r["sid"] not in s:
            s[r["sid"]] = {"sid": r["sid"], "variant": r["variant"], "background": r["background"],
                           "light": r["light"], "part_id": r["part_id"], "parts_split": r["parts_split"], "n": 0}
        s[r["sid"]]["n"] += 1
    return s


def make_split(rows, out: Path, args):
    """train / val from TRAINING pieces only; test = test pieces + hold-out backgrounds.
    Validation sessions are chosen at random once and saved to out/split.csv."""
    holdout = {b.strip().upper() for b in (args.holdout_bg or "").split(",") if b.strip()}
    sess = sessions_of(rows)
    split_file = out / "split.csv"
    saved = {}
    if split_file.exists() and not args.resplit:
        with open(split_file, newline="", encoding="utf-8") as f:
            saved = {r["session"]: r["split"] for r in csv.DictReader(f)}
    assigned = {}
    pool = defaultdict(list)                                  # training-piece sessions per shape class
    for sid, s in sess.items():
        if s["background"] in holdout or s["parts_split"] == "test":
            assigned[sid] = "test"
        elif saved.get(sid) in ("train", "val"):
            assigned[sid] = saved[sid]
        else:
            pool[shape_of(s["variant"])].append(s)
    rng = random.Random(args.seed + len(saved))
    for shape, new in pool.items():
        have = [sid for sid, a in assigned.items() if a in ("train", "val") and shape_of(sess[sid]["variant"]) == shape]
        n_total = len(have) + len(new)
        n_val_target = max(1, round(n_total * args.val_frac)) if n_total >= 5 else 0
        n_val_have = sum(1 for sid in have if assigned[sid] == "val")
        groups = defaultdict(list)                            # spread validation over conditions
        for s in new:
            groups[(s["background"], s["light"])].append(s)
        for g in groups.values():
            rng.shuffle(g)
        keys = list(groups)
        rng.shuffle(keys)
        order = []
        while any(groups[k] for k in keys):
            for k in keys:
                if groups[k]:
                    order.append(groups[k].pop())
        for s in order:
            if n_val_have < n_val_target:
                assigned[s["sid"]] = "val"
                n_val_have += 1
            else:
                assigned[s["sid"]] = "train"
    out.mkdir(parents=True, exist_ok=True)
    with open(split_file, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["session", "split"])
        for sid in sorted(assigned):
            w.writerow([sid, assigned[sid]])
    for r in rows:
        r["split"] = assigned[r["sid"]]
    leaks = {r["part_id"] for r in rows if r["split"] in ("train", "val") and r["parts_split"] == "test"}
    if leaks:
        raise SystemExit(f"BUG: test pieces in training: {sorted(leaks)}")
    return holdout


def summarize(rows, holdout):
    sess = sessions_of(rows)
    split_of = {r["sid"]: r["split"] for r in rows}
    log(f"\nImages: {len(rows)}   inspections (sessions): {len(sess)}   pieces: {len({r['part_id'] for r in rows})}")
    conds = sorted({(s["background"], s["light"]) for s in sess.values()})
    log("Conditions (background / lighting): " + ", ".join(f"{b}/{l}" for b, l in conds))
    log(f"Hold-out backgrounds (test only): {sorted(holdout) or '-'}"
        + ("" if any(s['background'] in holdout for s in sess.values()) else "   (none in the data yet)"))
    tr_p = sorted({r["part_id"] for r in rows if r["split"] in ("train", "val")})
    te_p = sorted({r["part_id"] for r in rows if r["parts_split"] == "test"})
    log(f"Training pieces ({len(tr_p)}): {', '.join(tr_p)}")
    log(f"Test pieces     ({len(te_p)}): {', '.join(te_p)}   -> never used for training")
    log(f"\n{'variant':8s} {'train':>6s} {'val':>5s} {'test':>5s}   (inspections)")
    for v in VARIANTS:
        sel = [s for s in sess.values() if s["variant"] == v]
        if not sel:
            log(f"{v:8s}      -     -     -   not in dataset")
            continue
        c = Counter(split_of[s["sid"]] for s in sel)
        note = ""
        if v.endswith("-WC"):
            note = "   (colour check; shape counted as " + shape_of(v) + ")"
        elif c["train"] == 0:
            note = "   <- NO TRAINING DATA: cannot be recognised"
        log(f"{v:8s} {c['train']:6d} {c['val']:5d} {c['test']:5d}{note}")
    short = [s["sid"] for s in sess.values() if s["n"] < 8]
    if short:
        log(f"Note: {len(short)} inspection(s) have fewer than 8 views, e.g. {short[:3]} (they are still used)")


# ----------------------------------------------------------------------------- crop region
def plate_box(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    m = ((s > 110) & (v > 70) & ((h >= 150) | (h <= 8))).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    if n < 2:
        return None
    i = 1 + int(np.argmax(st[1:, 4]))
    x, y, w, hh, area = st[i]
    if area < 0.03 * img.shape[0] * img.shape[1]:
        return None
    return x, y, w, hh


def find_roi(rows, aspect, per_bg=25):
    """Fixed crop: plate width, from above the tallest piece down to the frame bottom.
    Checks that the plate sits in the same place on every background."""
    rng = random.Random(0)
    by_bg = defaultdict(list)
    for r in rows:
        by_bg[r["background"]].append(r)
    boxes, per = [], {}
    for bg, lst in sorted(by_bg.items()):
        b = [x for x in (plate_box(imread(r["file"])) for r in rng.sample(lst, min(per_bg, len(lst)))) if x]
        if b:
            per[bg] = (int(np.median([x[0] for x in b])), int(np.median([x[0] + x[2] for x in b])))
            boxes += b
    if len(boxes) < 5:
        raise SystemExit("Could not find the magenta plate automatically - pass --roi x,y,w,h")
    if per:
        xs = [v[0] for v in per.values()]
        if max(xs) - min(xs) > 30:
            log(f"WARN  the plate is in different places on different backgrounds: {per} "
                "- did the camera move? One fixed crop is used for all of them.")
    H, W = imread(rows[0]["file"]).shape[:2]
    x0 = int(np.median([b[0] for b in boxes]))
    x1 = int(np.median([b[0] + b[2] for b in boxes]))
    top = int(np.percentile([b[1] for b in boxes], 10))
    pad = int(0.02 * (x1 - x0))
    x0, x1 = max(0, x0 - pad), min(W, x1 + pad)
    w = x1 - x0
    h = int(round(w / aspect))
    y0 = H - h
    wanted_top = max(0, top - int(0.2 * w))
    if y0 > wanted_top:
        y0 = wanted_top
        h = H - y0
    return [int(x0), int(y0), int(w), int(h)]


def crop_resize(img, roi, size):
    x, y, w, h = roi
    return cv2.resize(img[y:y + h, x:x + w], size, interpolation=cv2.INTER_AREA)


def roi_preview(rows, roi, out):
    """24 tiles: every piece type at every plate position (offset sessions preferred, because
    those push the piece furthest towards the crop edge). Every piece must stay inside the box."""
    rng = random.Random(1)
    tiles = []
    for piece in ("top", "middle", "base"):
        for pos in range(1, 9):
            sel = [r for r in rows if r["piece"] == piece and r["position"] == pos]
            off = [r for r in sel if "offset" in r["rel"].lower() or r["session"] > 1]
            if not sel:
                continue
            r = rng.choice(off or sel)
            im = imread(r["file"])
            x, y, w, h = roi
            cv2.rectangle(im, (x, y), (x + w, y + h), (0, 255, 0), 8)
            cv2.putText(im, Path(r["rel"]).stem, (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 255, 0), 4)
            tiles.append(cv2.resize(im, (480, 270)))
    while len(tiles) % 4:
        tiles.append(np.zeros_like(tiles[0]))
    grid = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)])
    imwrite(out, grid)


# ----------------------------------------------------------------------------- colour check
N_HUE = 12          # chromatic hue bins
N_GREY = 3          # dark / mid / bright for colourless pixels


def colour_features(img_bgr):
    """Colour histogram of the piece pixels: non-magenta pixels inside the (shrunk) plate outline.
    Returns (vector of N_HUE + N_GREY fractions, number of piece pixels). Same code at inference."""
    small = cv2.resize(img_bgr, (960, 540), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    plate = ((s > 90) & (v > 40) & ((h >= 150) | (h <= 8))).astype(np.uint8)
    plate = cv2.morphologyEx(plate, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(plate)
    feat = np.zeros(N_HUE + N_GREY, np.float32)
    if n < 2:
        return feat, 0
    i = 1 + int(np.argmax(st[1:, 4]))
    hull = cv2.convexHull(cv2.findNonZero((lab == i).astype(np.uint8)))
    region = np.zeros(plate.shape, np.uint8)
    cv2.fillConvexPoly(region, hull, 1)
    region = cv2.erode(region, np.ones((15, 15), np.uint8))   # drop the plate rim / background slivers
    piece = (region > 0) & (plate == 0)
    cnt = int(piece.sum())
    if cnt < 200:
        return feat, cnt
    hp, sp, vp = h[piece].astype(np.int32), s[piece], v[piece]
    chrom = (sp >= 60) & (vp >= 50)
    feat[:N_HUE] = np.bincount((hp[chrom] * N_HUE) // 180, minlength=N_HUE)[:N_HUE]
    grey = np.clip(vp[~chrom].astype(np.int32) * N_GREY // 256, 0, N_GREY - 1)
    feat[N_HUE:] = np.bincount(grey, minlength=N_GREY)
    return feat / cnt, cnt


def colour_distance(f, refs, k=5):
    """Mean L1 distance to the k nearest reference histograms."""
    if len(refs) == 0:
        return 0.0
    d = np.abs(np.asarray(refs) - f[None, :]).sum(1)
    k = min(k, len(d))
    return float(np.sort(d)[:k].mean())


def fit_colour_check(rows, feats, idx, args):
    """References + thresholds per piece type from TRAINING pieces only.
    Threshold = margin x 99th percentile of leave-one-session-out inspection scores."""
    ref, thr, stats = {}, {}, {}
    rng = np.random.default_rng(args.seed)
    for piece in ("top", "middle", "base"):
        sel = [i for i in idx if rows[i]["piece"] == piece and rows[i]["wc"] == 0 and feats[i].sum() > 0]
        if not sel:
            continue
        F = feats[sel]
        sids = np.array([rows[i]["sid"] for i in sel])
        scores, named = [], []
        for sid in np.unique(sids):
            inside = sids == sid
            others = F[~inside]
            if len(others) == 0:
                continue
            scores.append(np.median([colour_distance(f, others) for f in F[inside]]))
            named.append((scores[-1], sid))
        q = float(np.percentile(scores, 99)) if scores else 0.2
        thr[piece] = round(max(args.colour_margin * q, args.colour_floor), 4)
        keep = sel if len(sel) <= args.colour_refs else list(rng.choice(sel, args.colour_refs, replace=False))
        ref[piece] = np.round(feats[keep], 4).tolist()
        stats[piece] = (len(scores), q, sorted(named, reverse=True)[:4])
    return ref, thr, stats


# ----------------------------------------------------------------------------- disk cache
def build_cache(rows, roi, size, out: Path, workers=8):
    """Crops of all images as one uint8 array on disk (memory-mapped)."""
    key = hashlib.md5(json.dumps([[r["rel"] for r in rows], roi, size]).encode()).hexdigest()[:12]
    cdir = out / "cache"
    cdir.mkdir(parents=True, exist_ok=True)
    path = cdir / f"crops_{size[0]}x{size[1]}_{key}.npy"
    if path.exists():
        arr = np.load(path, mmap_mode="r")
        cfile = path.with_suffix(".colour.npy")
        if arr.shape[0] == len(rows) and cfile.exists():
            log(f"Using cached crops {path.name}")
            return arr, np.load(cfile)
    for old in cdir.glob(f"crops_{size[0]}x{size[1]}_*"):
        try:
            old.unlink()
        except OSError:
            pass
    tmp = cdir / f"tmp_{key}.npy"
    arr = np.lib.format.open_memmap(tmp, mode="w+", dtype=np.uint8, shape=(len(rows), size[1], size[0], 3))
    feats = np.zeros((len(rows), N_HUE + N_GREY), np.float32)
    t0 = time.time()

    def work(i):
        img = imread(rows[i]["file"])
        arr[i] = crop_resize(img, roi, size)
        feats[i] = colour_features(img)[0]

    with ThreadPoolExecutor(workers) as ex:
        for k, _ in enumerate(ex.map(work, range(len(rows)))):
            if (k + 1) % 500 == 0:
                log(f"  cropped {k + 1}/{len(rows)}")
    arr.flush()
    del arr
    np.save(path.with_suffix(".colour.npy"), feats)
    os.replace(tmp, path)
    log(f"Cropped {len(rows)} images in {time.time() - t0:.0f}s -> {path}")
    return np.load(path, mmap_mode="r"), feats


# ----------------------------------------------------------------------------- augmentation
def augment(img, rng: np.random.Generator, colour_mode: str):
    h, w = img.shape[:2]
    s = rng.uniform(0.9, 1.1)
    a = rng.uniform(-5, 5)
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, s)
    M[0, 2] += rng.uniform(-0.05, 0.05) * w
    M[1, 2] += rng.uniform(-0.05, 0.05) * h
    img = cv2.warpAffine(np.asarray(img), M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if rng.random() < 0.5:
        img = img[:, ::-1]
    img = img.astype(np.float32)
    if colour_mode == "strong":                    # colour carries no class information
        img *= rng.uniform(0.8, 1.25, size=3)[None, None, :]
        img = (img - 128) * rng.uniform(0.75, 1.3) + 128 * rng.uniform(0.75, 1.3)
    else:                                          # colour IS information (wrong-colour classes)
        img *= rng.uniform(0.93, 1.07, size=3)[None, None, :]
        img = (img - 128) * rng.uniform(0.8, 1.25) + 128 * rng.uniform(0.7, 1.3)
    img = np.clip(img, 0, 255).astype(np.uint8)
    if rng.random() < 0.6:
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.int16)
        if colour_mode == "strong":
            shift = rng.integers(0, 180) if rng.random() < 0.25 else rng.integers(-12, 13)
            sat = rng.uniform(0.6, 1.3)
        else:
            shift, sat = rng.integers(-5, 6), rng.uniform(0.85, 1.15)
        hsv[..., 0] = (hsv[..., 0] + shift) % 180
        hsv[..., 1] = np.clip(hsv[..., 1] * sat, 0, 255)
        img = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
    if colour_mode == "strong" and rng.random() < TONE_P:
        img = tone_curves(img, rng)
    if colour_mode == "strong" and rng.random() < 0.2:
        img = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    if rng.random() < 0.3:
        img = cv2.GaussianBlur(img, (0, 0), rng.uniform(0.5, 2.0))
    if rng.random() < 0.3:
        img = np.clip(img + rng.normal(0, rng.uniform(2, 6), img.shape), 0, 255).astype(np.uint8)
    return np.ascontiguousarray(img)


TONE_P = 0.5


def random_curve(rng, lift_low):
    """Random increasing 0..255 lookup table. lift_low lets dark / grey values jump up a lot,
    so a black or pale piece can come out as a bright, saturated colour."""
    xs = np.array([0, 64, 128, 192, 255], np.float32)
    lo = rng.uniform(0, 170) if lift_low else rng.uniform(0, 40)
    ys = np.sort(rng.uniform(lo, 255, size=5))
    ys[0] = lo
    ys[-1] = max(ys[-1], rng.uniform(200, 255))
    return np.clip(np.interp(np.arange(256), xs, ys), 0, 255).astype(np.uint8)


def tone_curves(img, rng):
    """Random hue + random saturation and brightness curves: teaches the shape model that a
    piece of ANY colour/brightness (e.g. a green base instead of black) is still the same shape."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hsv[..., 0] = ((hsv[..., 0].astype(np.int16) + rng.integers(0, 180)) % 180).astype(np.uint8)
    hsv[..., 1] = cv2.LUT(hsv[..., 1], random_curve(rng, lift_low=True))
    hsv[..., 2] = cv2.LUT(hsv[..., 2], random_curve(rng, lift_low=rng.random() < 0.5))
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


def to_input(bgr):
    rgb = cv2.cvtColor(np.asarray(bgr), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    return ((rgb - MEAN) / STD).transpose(2, 0, 1)


# ----------------------------------------------------------------------------- evaluation
def predict_probs(model, cache, idx, device, batch=32):
    import torch
    model.eval()
    out = []
    with torch.no_grad():
        for i in range(0, len(idx), batch):
            x = torch.from_numpy(np.stack([to_input(cache[j]) for j in idx[i:i + batch]])).to(device)
            out.append(torch.softmax(model(x).float(), 1).cpu().numpy())
    return np.concatenate(out) if out else np.zeros((0, 1))


def inspections(rows, idx, P, classes, feats, colour_ref, colour_thr):
    groups = defaultdict(list)
    for p, j in zip(P, idx):
        groups[rows[j]["sid"]].append((p, j))
    res = []
    for sid, items in sorted(groups.items()):
        m = np.mean([p for p, _ in items], 0)
        r = rows[items[0][1]]
        shape = classes[int(m.argmax())]
        piece = VARIANTS[shape][0]
        piece_conf = float(sum(m[i] for i, c in enumerate(classes) if VARIANTS[c][0] == piece))
        cscore = float(np.median([colour_distance(feats[j], colour_ref.get(piece, [])) for _, j in items]))
        wc = cscore > colour_thr.get(piece, 1e9)
        res.append({"sid": sid, "part_id": r["part_id"], "truth": r["shape"], "truth_wc": r["wc"],
                    "truth_piece": VARIANTS[r["shape"]][0], "pred_piece": piece,
                    "views_piece_wrong": sum(1 for p, _ in items if VARIANTS[classes[int(p.argmax())]][0] != VARIANTS[r["shape"]][0]),
                    "pred": shape, "pred_wc": int(wc), "conf": float(m.max()), "piece_conf": piece_conf,
                    "colour": cscore, "views": len(items),
                    "views_wrong": sum(1 for p, _ in items if classes[int(p.argmax())] != r["shape"]),
                    "background": r["background"], "light": r["light"], "variant": r["variant"]})
    view_acc = float(np.mean([classes[int(p.argmax())] == rows[j]["shape"] for p, j in zip(P, idx)])) if len(idx) else float("nan")
    return res, view_acc


def score(res):
    n = len(res)
    shape_ok = sum(r["truth"] == r["pred"] for r in res)
    full_ok = sum(r["truth"] == r["pred"] and r["truth_wc"] == r["pred_wc"] for r in res)
    truth_good = [r["truth"].endswith("-OK") and not r["truth_wc"] for r in res]
    pred_good = [r["pred"].endswith("-OK") and not r["pred_wc"] for r in res]
    good_ok = sum(a == b for a, b in zip(truth_good, pred_good))
    return n, shape_ok, full_ok, good_ok


def report(name, res, view_acc, lines, detail=True):
    if not res:
        return
    n, shape_ok, full_ok, good_ok = score(res)
    out = [f"\n===== {name}: {n} inspections =====",
           f"fully correct (shape + colour) {full_ok}/{n} ({full_ok / n:.0%})",
           f"shape correct                  {shape_ok}/{n} ({shape_ok / n:.0%})"
           + ("" if view_acc != view_acc else f"    single views: {view_acc:.0%}"),
           f"good/defective right           {good_ok}/{n} ({good_ok / n:.0%})"]
    wc_true = [r for r in res if r["truth_wc"]]
    wc_false = [r for r in res if not r["truth_wc"]]
    out.append(f"wrong colour: caught {sum(r['pred_wc'] for r in wc_true)}/{len(wc_true)}, "
               f"false alarms {sum(r['pred_wc'] for r in wc_false)}/{len(wc_false)}")
    pt_ok = sum(r["truth_piece"] == r["pred_piece"] for r in res)
    low_r = min(res, key=lambda r: r["piece_conf"])
    out.append(f"PIECE TYPE (cobot)             {pt_ok}/{n} correct, lowest piece confidence {low_r['piece_conf']:.1%} "
               f"({low_r['sid']}), below the {PIECE_MIN:.0%} safety gate: {sum(r['piece_conf'] < PIECE_MIN for r in res)}")
    if wc_true:
        lw = min(wc_true, key=lambda r: r["piece_conf"])
        out.append(f"  wrong-colour pieces: piece type {sum(r['truth_piece'] == r['pred_piece'] for r in wc_true)}"
                   f"/{len(wc_true)} correct, lowest piece confidence {lw['piece_conf']:.1%} ({lw['sid']})")
    out.append(f"  single views with the wrong piece type: {sum(r['views_piece_wrong'] for r in res)}"
               f"/{sum(r['views'] for r in res)}")
    conds = sorted({(r["background"], r["light"]) for r in res})
    if len(conds) > 1:
        out.append("fully correct by condition:  " + "   ".join(
            f"{b}/{l}: {sum(1 for r in res if (r['background'], r['light']) == (b, l) and r['truth'] == r['pred'] and r['truth_wc'] == r['pred_wc'])}"
            f"/{sum(1 for r in res if (r['background'], r['light']) == (b, l))}" for b, l in conds))
    if detail:
        present = sorted({r["truth"] for r in res} | {r["pred"] for r in res})
        out.append("shape confusion (rows = truth, columns = predicted):")
        out.append("        " + " ".join(f"{c:>5s}" for c in present))
        for t in present:
            out.append(f"  {t:5s} " + " ".join(f"{sum(1 for r in res if r['truth'] == t and r['pred'] == p):5d}" for p in present))
        wrong = [r for r in res if r["truth"] != r["pred"] or r["truth_wc"] != r["pred_wc"]]
        out.append(f"\nWRONG inspections: {len(wrong)}" + ("" if wrong else "  (none)"))
        for r in wrong:
            out.append(f"  WRONG     {r['sid']:22s} {r['light']:7s} truth {r['variant']:5s} -> predicted {r['pred']}"
                       f"{' + wrong colour' if r['pred_wc'] else ''}  (variant {r['conf']:.0%}, piece {r['piece_conf']:.0%}, "
                       f"colour {r['colour']:.2f}, {r['views_wrong']}/{r['views']} views wrong)")
        bad_piece = [r for r in res if r["truth_piece"] != r["pred_piece"] or r["piece_conf"] < PIECE_MIN]
        out.append(f"PIECE TYPE wrong or below the {PIECE_MIN:.0%} gate: {len(bad_piece)}" + ("" if bad_piece else "  (none)"))
        for r in bad_piece:
            out.append(f"  PIECE     {r['sid']:22s} {r['light']:7s} truth {r['truth_piece']:6s} -> predicted {r['pred_piece']}"
                       f"  (piece {r['piece_conf']:.1%}, {r['views_piece_wrong']}/{r['views']} views wrong piece)")
        low = [r for r in res if r not in wrong and r["conf"] < UNCERTAIN_BELOW]
        out.append(f"Correct but UNCERTAIN (variant confidence < {UNCERTAIN_BELOW:.0%}): {len(low)}" + ("" if low else "  (none)"))
        for r in low:
            out.append(f"  UNCERTAIN {r['sid']:22s} {r['light']:7s} truth {r['variant']:5s} -> predicted {r['pred']}"
                       f"{' + wrong colour' if r['pred_wc'] else ''}  (variant {r['conf']:.0%}, piece {r['piece_conf']:.0%}, "
                       f"{r['views_wrong']}/{r['views']} views wrong)")
    for l in out:
        log(l)
    lines += out


def write_view_csv(path, rows, idx, P, classes):
    """One line per test image: truth, the model's answer for that single view, correct or not."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "inspection", "truth_variant", "truth_shape", "view_prediction", "view_confidence", "view_correct"])
        for p, j in zip(P, idx):
            r = rows[j]
            pred = classes[int(p.argmax())]
            w.writerow([r["rel"], r["sid"], r["variant"], r["shape"], pred, f"{p.max():.3f}", int(pred == r["shape"])])


# ----------------------------------------------------------------------------- commands
def cmd_check(args):
    data, out = Path(args.data), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = load_dataset(data)
    holdout = make_split(rows, out, args)
    summarize(rows, holdout)
    size = parse_size(args.size)
    roi = parse_roi(args.roi) or find_roi(rows, size[0] / size[1])
    log(f"\nCrop region (x, y, w, h): {roi}   -> model input {size[0]}x{size[1]}")
    roi_preview(rows, roi, out / "roi_preview.jpg")
    log(f"Check {out / 'roi_preview.jpg'}: every piece must sit fully inside the green box.")
    log(f"Validation sessions saved to {out / 'split.csv'} (reused next time; --resplit to redo)")
    return rows, roi, size, holdout


def cmd_train(args):
    import torch
    import timm
    rows, roi, size, holdout = cmd_check(args)
    out = Path(args.out)
    if args.final:
        for r in rows:
            if r["split"] == "val":
                r["split"] = "train"
        log(f"\n--final: training on train + validation sessions of TRAINING pieces, fixed {args.epochs} epochs")
    classes = sorted({r["shape"] for r in rows if r["split"] == "train"})
    cidx = {c: i for i, c in enumerate(classes)}
    tr = [i for i, r in enumerate(rows) if r["split"] == "train"]
    va = [i for i, r in enumerate(rows) if r["split"] == "val"]
    te = [i for i, r in enumerate(rows) if r["split"] == "test" and r["shape"] in cidx]
    unseen = sorted({r["variant"] for r in rows if r["split"] == "test" and r["shape"] not in cidx})
    if unseen:
        log(f"WARN  test contains shapes with no training data, left out of the score: {unseen}")
    log(f"\nShape classes ({len(classes)}): {classes}")
    log(f"Images: train {len(tr)}, val {len(va)}, test {len(te)}   (test pieces in training: 0)")

    cache, feats = build_cache(rows, roi, size, out)
    win_rocm = rocm_workarounds()
    device = torch.device("cpu" if args.device == "cpu" or not torch.cuda.is_available() else "cuda:0")
    use_amp = device.type == "cuda" and not win_rocm and not args.no_amp
    log(f"Device: {torch.cuda.get_device_name(0) if device.type == 'cuda' else 'CPU'}   mixed precision: {use_amp}")
    try:
        model = timm.create_model(args.model, pretrained=True, num_classes=len(classes))
    except Exception as e:
        log(f"WARN  could not load pretrained weights ({e.__class__.__name__}); using random init (much worse)")
        model = timm.create_model(args.model, pretrained=False, num_classes=len(classes))
    model.to(device)

    counts = Counter(rows[i]["shape"] for i in tr)
    weights = np.array([1.0 / counts[rows[i]["shape"]] for i in tr])
    weights /= weights.sum()
    labels = np.array([cidx[rows[i]["shape"]] for i in tr])
    val_labels = torch.tensor([cidx[rows[i]["shape"]] for i in va]) if va else None
    steps = max(1, len(tr) // args.batch)
    total = steps * args.epochs
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda i: min(1.0, (i + 1) / steps) * 0.5 * (1 + math.cos(math.pi * min(1.0, i / total))))
    crit = torch.nn.CrossEntropyLoss(label_smoothing=0.1)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)
    rng = np.random.default_rng(args.seed)
    torch.manual_seed(args.seed)

    best_loss, best_epoch, bad = float("inf"), 0, 0
    ckpt = out / f"model_{args.tag}.pt"
    for epoch in range(1, args.epochs + 1):
        model.train()
        t0, tl = time.time(), 0.0
        for _ in range(steps):
            pick = rng.choice(len(tr), size=args.batch, p=weights)
            x = torch.from_numpy(np.stack([to_input(augment(cache[tr[k]], rng, "strong")) for k in pick])).to(device)
            y = torch.from_numpy(labels[pick]).long().to(device)
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
                loss = crit(model(x), y)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
            tl += loss.item()
        if not math.isfinite(tl):
            raise SystemExit("loss became NaN - rerun with --no-amp or a lower --lr")
        msg = f"epoch {epoch:3d}/{args.epochs}  train loss {tl / steps:.3f}"
        if va:
            P = predict_probs(model, cache, va, device)
            vloss = float(torch.nn.functional.nll_loss(torch.log(torch.from_numpy(P).clamp_min(1e-8)), val_labels))
            v_acc = float(np.mean(P.argmax(1) == val_labels.numpy()))
            msg += f"  val loss {vloss:.4f}  val views {v_acc:.0%}"
            improved = vloss < best_loss - 1e-4
        else:
            vloss, improved = 0.0, True
        if improved:
            best_loss, best_epoch, bad = vloss, epoch, 0
            torch.save({"state_dict": model.state_dict(), "classes": classes, "model": args.model}, ckpt)
            msg += "  *saved"
        else:
            bad += 1
        log(f"{msg}  ({time.time() - t0:.0f}s)")
        if va and args.patience and bad >= args.patience and epoch >= args.min_epochs:
            log(f"Early stop: validation loss has not improved for {args.patience} epochs")
            break
    log(f"\nBest epoch: {best_epoch}" + (f" (val loss {best_loss:.4f})" if va else ""))
    model.load_state_dict(torch.load(ckpt, map_location=device, weights_only=False)["state_dict"])

    # colour check: references + thresholds from training pieces only
    colour_ref, colour_thr, cstats = fit_colour_check(rows, feats, tr + va, args)
    clines = []
    for piece, (n_s, q, worst) in cstats.items():
        clines.append(f"colour check {piece:6s}: {n_s} training inspections, 99th pct score {q:.3f} -> threshold "
                      f"{colour_thr[piece]:.3f}; least typical sessions: "
                      + ", ".join(f"{sid} {sc:.2f}" for sc, sid in worst))
        log(clines[-1])

    n_par = sum(p.numel() for p in model.parameters()) / 1e6
    lines = [f"architecture: {args.model} ({n_par:.1f} M parameters)",
             f"shape classes: {classes}", f"crop region: {roi}", f"input size: {size}",
             f"best epoch: {best_epoch}", f"hold-out backgrounds: {sorted(holdout) or '-'}",
             f"colour thresholds: {colour_thr}"] + clines
    if va:
        res, v_acc = inspections(rows, va, predict_probs(model, cache, va, device), classes, feats, colour_ref, colour_thr)
        report("VALIDATION (training pieces, unseen sessions)", res, v_acc, lines, detail=False)
    if te:
        P_te = predict_probs(model, cache, te, device)
        res, v_acc = inspections(rows, te, P_te, classes, feats, colour_ref, colour_thr)
        report("TEST - ALL test images (test pieces + hold-out backgrounds)", res, v_acc, lines)
        write_view_csv(out / f"errors_{args.tag}.csv", rows, te, P_te, classes)
        hold = [r for r in res if r["background"] in holdout]
        if hold:
            report("TEST - hold-out backgrounds only", hold, float("nan"), lines, detail=False)
            seen = [r for r in hold if r["part_id"] not in {x["part_id"] for x in res if x["background"] not in holdout}
                    and rows[[i for i in te if rows[i]["sid"] == r["sid"]][0]]["parts_split"] == "train"]
            if seen:
                report("TEST - hold-out backgrounds, training pieces only", seen, float("nan"), lines, detail=False)
    sample_idx = (te or va or tr)[:8]
    sample = np.stack([to_input(cache[i]) for i in sample_idx])
    deploy = out / f"deploy_{args.tag}"
    export(model.cpu().eval(), classes, roi, size, deploy, args.model, sample, args.tag, colour_ref, colour_thr)
    (out / f"report_{args.tag}.txt").write_text("\n".join(lines), encoding="utf-8")
    log(f"\nDone. Deployment files: {deploy}   report: {out / f'report_{args.tag}.txt'}")


def cam_wrapper(model):
    """Model with two outputs: logits and one 'evidence map' per class (class activation map).
    Works because EfficientNet ends with global-average-pooling + one linear layer, so
    logit_c = bias_c + mean over the map of cam_c: the maps cost almost nothing extra."""
    import torch

    class CamNet(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m
            self.w = m.get_classifier().weight                  # [classes, channels]

        def forward(self, x):
            f = self.m.forward_features(x)                       # [N, C, h, w]
            logits = self.m.forward_head(f)
            cam = torch.einsum("kc,nchw->nkhw", self.w, f)       # [N, classes, h, w]
            return logits, cam

    try:
        net = CamNet(model).eval()
        with torch.no_grad():                                    # check that the maps really explain the logits
            x = torch.randn(2, 3, 64, 64)
            logits, cam = net(x)
            b = model.get_classifier().bias
            rebuilt = cam.mean((2, 3)) + (b if b is not None else 0)
            ok = torch.allclose(rebuilt, logits, atol=1e-3, rtol=1e-3)
    except Exception:                                            # e.g. MobileNetV3: extra layer after the pooling
        ok = False
    if not ok:
        log("NOTE  this architecture has no simple evidence maps: exported without them (box model still works)")
    return net if ok else None


def export(model, classes, roi, size, deploy: Path, model_name, sample, tag, colour_ref, colour_thr):
    import torch
    import onnxruntime as ort
    deploy.mkdir(parents=True, exist_ok=True)
    onnx_path = deploy / f"inspection_{tag}.onnx"
    dummy = torch.randn(1, 3, size[1], size[0])
    net = cam_wrapper(model)
    if net is None:
        log(f"NOTE  {model_name} cannot produce defect maps - exporting without them (no boxes)")
        net, names = model, ["logits"]
    else:
        names = ["logits", "cam"]
    kw = dict(input_names=["images"], output_names=names, opset_version=17,
              dynamic_axes={"images": {0: "batch"}, **{n: {0: "batch"} for n in names}})
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            torch.onnx.export(net, dummy, str(onnx_path), dynamo=False, **kw)
        except TypeError:
            torch.onnx.export(net, dummy, str(onnx_path), **kw)
    x = torch.from_numpy(sample)
    with torch.no_grad():
        ref = torch.softmax(model(x), 1).numpy()
    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    sess = ort.InferenceSession(str(onnx_path), so, providers=["CPUExecutionProvider"])
    outs = sess.run(None, {"images": x.numpy()})
    got = outs[0]
    got = np.exp(got - got.max(1, keepdims=True))
    got /= got.sum(1, keepdims=True)
    diff = float(np.abs(ref - got).max())
    same = bool((ref.argmax(1) == got.argmax(1)).all())
    log(f"ONNX check on real photos: max probability difference {diff:.1e}, same answers: {same} "
        + ("OK" if diff < 1e-3 and same else "<- CHECK")
        + (f"   defect maps: {list(outs[1].shape[1:])}" if len(outs) > 1 else ""))
    xb = np.repeat(sample[:1], 8, 0)
    t0 = time.perf_counter()
    for _ in range(5):
        sess.run(None, {"images": xb})
    log(f"ONNX speed on this CPU (4 threads): {(time.perf_counter() - t0) / 5 * 1000:.0f} ms per inspection (8 views)")
    cfg = {
        "model_file": onnx_path.name, "model": model_name, "version": tag,
        "roi_xywh": roi, "input_width": size[0], "input_height": size[1],
        "preprocess": "crop roi from the full 1920x1080 BGR frame -> cv2.resize(INTER_AREA) to input size "
                      "-> RGB -> /255 -> (x-mean)/std -> NCHW float32",
        "mean": MEAN.tolist(), "std": STD.tolist(),
        "classes": classes,
        "outputs": names,
        "decision": "shape: softmax per view, average the views, argmax = variant; piece confidence = sum of the "
                    "averaged probabilities of that piece's variants. colour: see colour_check. Verdict: wrong colour "
                    "-> DEFECT (variant may be marked uncertain); piece confidence < piece_min overrides all -> operator_check='piece_type' "
                    "(no piece type for the cobot); else variant confidence < uncertain_below -> operator_check='defect' "
                    "(piece type is sure); else the defect flags of the variant, or OK. Nothing triggers a re-inspection.",
        "uncertain_below": UNCERTAIN_BELOW,
        "piece_min": PIECE_MIN,
        "safety": "piece confidence < piece_min -> operator_check='piece_type': the operator selects the piece type "
                  "and good/defect; the cobot never gets a piece type the model is not sure about. piece_min can be "
                  "edited here without retraining.",
        "defect_box": {
            "method": "for each view whose own prediction equals the inspection's defect variant: map = "
                      "relu(cam[defect] - cam[<piece>-OK]); keep pixels >= box_level * max; box around the "
                      "largest blob; scale from the map grid to the roi, then add the roi x,y. Wrong colour: box "
                      "around the non-magenta pixels inside the plate (see colour_box in train_v2.py).",
            "box_level": 0.5, "ok_class": {"top": "T-OK", "middle": "M-OK", "base": "B-OK"}},
        "colour_check": {
            "method": "per view: colour_features() of the FULL frame (see train_v2.py) -> mean L1 distance to the "
                      "k=5 nearest reference histograms of the predicted piece type; median over the views; "
                      "> threshold -> wrong colour",
            "hue_bins": N_HUE, "grey_bins": N_GREY, "k": 5,
            "threshold": colour_thr, "references": colour_ref},
        "variants": {k: {"piece": v[0], "missing": v[1], "fused": v[2], "shape": v[3], "wrong_colour": v[4],
                         "description": v[5]} for k, v in VARIANTS.items()},
        "not_trained": [k for k in SHAPES if k not in classes],
    }
    (deploy / "pipeline.json").write_text(json.dumps(cfg), encoding="utf-8")


# ----------------------------------------------------------------------------- inference helpers (no torch)
class Inspector:
    """Everything the operator PC needs: numpy + opencv + onnxruntime only."""

    def __init__(self, deploy, threads=4):
        import onnxruntime as ort
        deploy = Path(deploy)
        self.cfg = json.loads((deploy / "pipeline.json").read_text(encoding="utf-8"))
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(str(deploy / self.cfg["model_file"]), so, providers=["CPUExecutionProvider"])
        self.size = (self.cfg["input_width"], self.cfg["input_height"])
        self.classes = self.cfg["classes"]
        cc = self.cfg["colour_check"]
        self.refs = {k: np.array(v, np.float32) for k, v in cc["references"].items()}
        self.has_cam = "cam" in self.cfg.get("outputs", [])
        self.box_sess = None
        bm = self.cfg.get("box_model")
        if bm and (deploy / bm["file"]).exists():               # defect box model (train_boxes.py)
            self.box_sess = ort.InferenceSession(str(deploy / bm["file"]), so, providers=["CPUExecutionProvider"])

    def run(self, imgs):
        """imgs: list of full BGR frames of ONE inspection. Returns a result dict."""
        cfg, roi = self.cfg, self.cfg["roi_xywh"]
        x = np.stack([to_input(crop_resize(im, roi, self.size)) for im in imgs])
        outs = self.sess.run(None, {"images": x})
        logits = outs[0]
        e = np.exp(logits - logits.max(1, keepdims=True))
        pv = e / e.sum(1, keepdims=True)                          # per-view probabilities
        p = pv.mean(0)
        k = int(p.argmax())
        variant = self.classes[k]
        info = cfg["variants"][variant]
        piece = info["piece"]
        piece_conf = float(sum(p[i] for i, c in enumerate(self.classes) if cfg["variants"][c]["piece"] == piece))
        cc = cfg["colour_check"]
        feats = [colour_features(im) for im in imgs]
        cscore = float(np.median([colour_distance(f[0], self.refs.get(piece, []), cc["k"]) for f in feats]))
        wrong_colour = cscore > cc["threshold"].get(piece, 1e9)
        flags = [f for f in ("missing", "fused", "shape") if info.get(f)] + (["wrong_colour"] if wrong_colour else [])
        thr = cfg.get("uncertain_below", UNCERTAIN_BELOW)
        piece_ok = piece_conf >= cfg.get("piece_min", PIECE_MIN)
        # operator_check: None = no human needed; "piece_type" = operator picks the piece type AND good/defect
        # (the cobot gets no piece type from the model); "defect" = piece type is sure (cobot may use it),
        # operator confirms good/defect.
        # wrong colour is a defect on its own: it does not depend on the piece type or the variant
        if piece == "none" and piece_ok:
            operator_check, flags, wrong_colour = None, [], False
            verdict = "NO PIECE"
        elif wrong_colour:
            operator_check = None if piece_ok else "piece_type"
            verdict = "DEFECT: wrong_colour" + ("" if piece_ok else
                      f" - OPERATOR: confirm piece type only (looks like {piece}, {piece_conf:.0%})")
            flags = ["wrong_colour"]
        elif not piece_ok:
            operator_check = "piece_type"
            verdict = f"OPERATOR: confirm piece type and good/defect (looks like {piece}, {piece_conf:.0%})"
        elif p.max() < thr:
            operator_check = "defect"
            verdict = f"OPERATOR: confirm good/defect ({piece} is sure, variant {variant} only {p.max():.0%})"
        else:
            operator_check = None
            verdict = "DEFECT: " + ",".join(flags) if flags else "OK"
        boxes = [[] for _ in imgs]                                # per view: list of (x1, y1, x2, y2, label)
        is_shape_defect = any(info.get(f) for f in ("missing", "fused", "shape"))
        if is_shape_defect and self.box_sess is not None and p.max() >= thr and piece_ok:
            for v in range(len(imgs)):
                if int(pv[v].argmax()) == k:                      # only views that themselves see the defect
                    for c, sc, x1, y1, x2, y2 in detect(self.box_sess, imgs[v], roi, cfg["box_model"]):
                        if c == variant:
                            boxes[v].append((x1, y1, x2, y2, info["description"]))
        elif is_shape_defect and self.has_cam and p.max() >= thr and piece_ok:
            ok = self.classes.index(cfg["defect_box"]["ok_class"][piece]) if cfg["defect_box"]["ok_class"][piece] in self.classes else None
            for v in range(len(imgs)):
                if int(pv[v].argmax()) == k:                      # only views that themselves see the defect
                    b = cam_box(outs[1][v], k, ok, roi, cfg["defect_box"]["box_level"])
                    if b:
                        boxes[v].append(b + (info["description"],))
        heat = [None] * len(imgs)                                 # per view: defect evidence map (for a heat overlay)
        if is_shape_defect and self.has_cam and piece_ok:
            okn = cfg["defect_box"]["ok_class"][piece]
            for v in range(len(imgs)):
                m = np.maximum(outs[1][v][k] - (outs[1][v][self.classes.index(okn)] if okn in self.classes else 0), 0)
                heat[v] = m / m.max() if m.max() > 0 else m
        if wrong_colour:                                          # colour box does not depend on the piece type
            for v, im in enumerate(imgs):
                b = colour_box(im)
                if b:
                    boxes[v].append(b + ("wrong colour",))
        return {"variant": variant, "confidence": float(p.max()), "piece": piece if piece_ok else None,
                "piece_guess": piece, "piece_confidence": piece_conf, "piece_certain": piece_ok,
                "colour_score": cscore, "colour_limit": cc["threshold"].get(piece, 0), "wrong_colour": wrong_colour,
                "operator_check": operator_check,
                "flags": flags, "verdict": verdict, "boxes": boxes, "heat": heat, "view_probs": pv}


def cam_box(cam, k, ok, roi, level):
    """Box (full-frame pixels) around where the defect class beats the OK class."""
    m = cam[k] - (cam[ok] if ok is not None else 0)
    m = np.maximum(m, 0)
    if m.max() <= 0:
        return None
    rx, ry, rw, rh = roi
    up = cv2.resize(m.astype(np.float32), (rw, rh), interpolation=cv2.INTER_CUBIC)
    mask = (up >= level * up.max()).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask)
    if n < 2:
        return None
    i = 1 + int(np.argmax(st[1:, 4]))
    x, y, w, h = st[i, :4]
    return (int(rx + x), int(ry + y), int(rx + x + w), int(ry + y + h))


def detect(sess, img, roi, bm, conf=None):
    """Full BGR frame -> list of (class, score, x1, y1, x2, y2) in full-frame pixels."""
    s = bm["imgsz"]
    rx, ry, rw, rh = roi
    crop = img[ry:ry + rh, rx:rx + rw]
    k = min(s / rw, s / rh)
    nw, nh = round(rw * k), round(rh * k)
    px, py = (s - nw) // 2, (s - nh) // 2
    canvas = np.full((s, s, 3), 114, np.uint8)
    canvas[py:py + nh, px:px + nw] = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_LINEAR)
    x = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0][0]       # (4 + nc, N)
    out = out.T
    scores = out[:, 4:]
    cls = scores.argmax(1)
    sc = scores[np.arange(len(cls)), cls]
    keep = sc >= (conf if conf is not None else bm["conf"])
    if not keep.any():
        return []
    b, cls, sc = out[keep, :4], cls[keep], sc[keep]
    xyxy = np.stack([b[:, 0] - b[:, 2] / 2, b[:, 1] - b[:, 3] / 2, b[:, 0] + b[:, 2] / 2, b[:, 1] + b[:, 3] / 2], 1)
    off = cls[:, None] * 4096.0                                       # per-class NMS
    shifted = xyxy + off
    idx = cv2.dnn.NMSBoxes([[float(a), float(c), float(e - a), float(f - c)] for a, c, e, f in shifted],
                           sc.tolist(), 0.0, bm["iou"])
    res = []
    for i in np.array(idx).reshape(-1):
        x1, y1, x2, y2 = xyxy[i]
        x1, x2 = (x1 - px) / k + rx, (x2 - px) / k + rx
        y1, y2 = (y1 - py) / k + ry, (y2 - py) / k + ry
        res.append((bm["classes"][int(cls[i])], float(sc[i]),
                    int(max(rx, x1)), int(max(ry, y1)), int(min(rx + rw, x2)), int(min(ry + rh, y2))))
    return sorted(res, key=lambda t: -t[1])


def colour_box(img):
    """Box (full-frame pixels) around the wrong-coloured piece.
    1) seed = coloured (non-magenta, non-brown) pixels inside the plate - the same pixels the colour check sees;
    2) the piece's hue = the most common hue of the seed;
    3) mark every pixel in the frame with that hue and keep the blobs that touch the seed -> the whole piece,
       including the wheels/parts that stick out over the background."""
    small = cv2.resize(img, (960, 540), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    h, s, v = [c.astype(np.int16) for c in cv2.split(hsv)]
    plate = ((s > 90) & (v > 40) & ((h >= 150) | (h <= 8))).astype(np.uint8)
    plate = cv2.morphologyEx(plate, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(plate)
    if n < 2:
        return None
    i = 1 + int(np.argmax(st[1:, 4]))
    hull = cv2.convexHull(cv2.findNonZero((lab == i).astype(np.uint8)))
    region = np.zeros(plate.shape, np.uint8)
    cv2.fillConvexPoly(region, hull, 1)
    region = cv2.erode(region, np.ones((15, 15), np.uint8))
    seed = (region > 0) & (plate == 0) & (s >= 60) & (v >= 50) & (h > 20) & (h < 150)
    if seed.sum() < 200:
        return _colour_box_lab(small, region, plate)
    hist = np.bincount(h[seed].ravel(), minlength=180).astype(np.float64)
    hist = np.convolve(np.r_[hist[-5:], hist, hist[:5]], np.ones(11), "valid")
    h0 = int(hist.argmax())
    dh = np.abs(h - h0)
    dh = np.minimum(dh, 180 - dh)
    cand = ((dh <= 10) & (s >= 40) & (v >= 35) & (plate == 0)).astype(np.uint8)
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, labels, st, _ = cv2.connectedComponentsWithStats(cand)
    hits = np.bincount(labels[seed & (cand > 0)].ravel(), minlength=n)
    hits[0] = 0
    if hits.max() <= 50:
        return _colour_box_lab(small, region, plate)
    ys, xs = np.nonzero(np.isin(labels, np.where(hits > 50)[0]))
    x1, y1, x2, y2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    sx, sy, sw, sh = cv2.boundingRect(seed.astype(np.uint8))
    if (x2 - x1) * (y2 - y1) > 6 * sw * sh:                       # leaked into the background: keep the seed box
        x1, y1, x2, y2 = sx, sy, sx + sw, sy + sh
    return (2 * int(x1), 2 * int(y1), 2 * int(x2), 2 * int(y2))


def _colour_box_lab(small, region, plate):
    """Fallback for a piece without a clear hue (grey/white/black): non-magenta pixels inside the plate."""
    piece = ((region > 0) & (plate == 0)).astype(np.uint8)
    piece = cv2.morphologyEx(piece, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    if piece.sum() < 200:
        return None
    x, y, w, hh = cv2.boundingRect(piece)
    return (2 * int(x), 2 * int(y), 2 * int(x + w), 2 * int(y + hh))


def draw_result(img, view_boxes, title, ok):
    out = img.copy()
    for (x1, y1, x2, y2, label) in view_boxes:
        cv2.rectangle(out, (x1, y1), (x2, y2), (0, 0, 255), 5)
        cv2.putText(out, label, (x1, max(30, y1 - 12)), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 255), 3)
    cv2.putText(out, title, (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (0, 160, 0) if ok else (0, 0, 255), 3)
    return out


def draw_heat(img, m, roi, title):
    """Soft overlay of where the model saw the defect (red = strong). Same map the box is cut from."""
    rx, ry, rw, rh = roi
    up = cv2.resize(m.astype(np.float32), (rw, rh), interpolation=cv2.INTER_CUBIC).clip(0, 1)
    col = cv2.applyColorMap((up * 255).astype(np.uint8), cv2.COLORMAP_JET)
    out = img.copy()
    a = (up[..., None] * 0.55)
    out[ry:ry + rh, rx:rx + rw] = (out[ry:ry + rh, rx:rx + rw] * (1 - a) + col * a).astype(np.uint8)
    cv2.rectangle(out, (rx, ry), (rx + rw, ry + rh), (255, 255, 255), 1)
    cv2.putText(out, f"{title} evidence (vs OK)", (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (255, 255, 255), 3)
    return out


def group_files(paths):
    files = []
    for p in paths:
        p = Path(p)
        files += sorted(p.rglob("*.jpg")) if p.is_dir() else [p]
    groups = defaultdict(list)
    for f in files:
        m = re.match(r"(.+_s\d+(?:_bg[^_]+)?)", f.stem)
        groups[m.group(1) if m else "inspection"].append(f)
    return groups


def cmd_predict(args):
    ins = Inspector(args.deploy, args.threads)
    draw = Path(args.draw) if args.draw else None
    if draw:
        draw.mkdir(parents=True, exist_ok=True)
        if not ins.has_cam:
            log("NOTE  this model has no defect maps (re-export with 'export') - only wrong-colour boxes are drawn")
    for key, fs in sorted(group_files(args.images).items()):
        t0 = time.perf_counter()
        imgs = [imread(f) for f in fs]
        r = ins.run(imgs)
        ms = (time.perf_counter() - t0) * 1000
        log(f"{key:24s} {len(fs)} views -> {r['variant']} ({r['confidence']:.0%}, piece {r['piece_guess']} "
            f"{r['piece_confidence']:.0%})  colour {r['colour_score']:.2f}/{r['colour_limit']:.2f}  {r['verdict']}   [{ms:.0f} ms]")
        if draw:
            for f, im, b, h in zip(fs, imgs, r["boxes"], r["heat"]):
                imwrite(draw / f"{f.stem}_result.jpg",
                        draw_result(im, b, f"{r['variant']}  {r['verdict']}", r["verdict"] == "OK"))
                if h is not None:
                    imwrite(draw / f"{f.stem}_heat.jpg", draw_heat(im, h, ins.cfg["roi_xywh"], r["variant"]))
    if draw:
        log(f"Annotated views saved in {draw}")


def cmd_evaluate(args):
    """Score an exported model (ONNX) on ALL test images: test pieces + hold-out backgrounds."""
    ins = Inspector(args.deploy, args.threads)
    rows = load_dataset(Path(args.data))
    holdout = {b.strip().upper() for b in (args.holdout_bg or "").split(",") if b.strip()}
    te = [i for i, r in enumerate(rows) if (r["parts_split"] == "test" or r["background"] in holdout)
          and r["shape"] in ins.classes]
    if not te:
        raise SystemExit("no test images found")
    log(f"Evaluating {ins.cfg['model_file']} on {len(te)} test images "
        f"({len({rows[i]['sid'] for i in te})} inspections)...")
    feats = np.zeros((len(rows), N_HUE + N_GREY), np.float32)
    P = np.zeros((len(te), len(ins.classes)), np.float32)
    by_sid = defaultdict(list)
    for n, i in enumerate(te):
        by_sid[rows[i]["sid"]].append((n, i))
    t0 = time.time()
    for k, (sid, items) in enumerate(sorted(by_sid.items())):
        imgs = [imread(rows[i]["file"]) for _, i in items]
        r = ins.run(imgs)
        for (n, i), pv, im in zip(items, r["view_probs"], imgs):
            P[n] = pv
            feats[i] = colour_features(im)[0]
        if (k + 1) % 25 == 0:
            log(f"  {k + 1}/{len(by_sid)} inspections ({time.time() - t0:.0f}s)")
    cc = ins.cfg["colour_check"]
    res, v_acc = inspections(rows, te, P, ins.classes, feats, cc["references"], cc["threshold"])
    lines = [f"model: {Path(args.deploy) / ins.cfg['model_file']}", f"data: {args.data}",
             f"hold-out backgrounds: {sorted(holdout) or '-'}"]
    report("TEST - ALL test images", res, v_acc, lines)
    hold = [r for r in res if r["background"] in holdout]
    if hold:
        report("TEST - hold-out backgrounds only", hold, float("nan"), lines, detail=False)
    tag = ins.cfg.get("version", "model")
    out = Path(args.deploy).parent
    (out / f"report_eval_{tag}.txt").write_text("\n".join(lines), encoding="utf-8")
    write_view_csv(out / f"errors_eval_{tag}.csv", rows, te, P, ins.classes)
    log(f"\nReport: {out / f'report_eval_{tag}.txt'}   every image: {out / f'errors_eval_{tag}.csv'}")


def cmd_export(args):
    """Re-export a trained model (e.g. to add the defect maps) without retraining."""
    import torch
    import timm
    out = Path(args.out)
    ck = torch.load(out / f"model_{args.tag}.pt", map_location="cpu", weights_only=False)
    own = out / f"deploy_{args.tag}" / "pipeline.json"
    if own.exists():
        old = json.loads(own.read_text(encoding="utf-8"))
    elif args.like:                                             # e.g. the export crashed before pipeline.json
        old = json.loads((Path(args.like) / "pipeline.json").read_text(encoding="utf-8"))
        log(f"No pipeline.json for {args.tag}: crop, input size and colour check taken from {args.like} "
            "(they depend on the data, not on the architecture)")
    else:
        raise SystemExit(f"{own} not found - pass --like <deploy folder of a model trained on the same data>")
    model = timm.create_model(ck["model"], pretrained=False, num_classes=len(ck["classes"]))
    model.load_state_dict(ck["state_dict"])
    model.eval()
    size = (old["input_width"], old["input_height"])
    sample = np.random.default_rng(0).normal(size=(8, 3, size[1], size[0])).astype(np.float32)
    if args.data:
        rows = load_dataset(Path(args.data))[:8]
        sample = np.stack([to_input(crop_resize(imread(r["file"]), old["roi_xywh"], size)) for r in rows])
    cc = old["colour_check"]
    export(model, ck["classes"], old["roi_xywh"], size, out / f"deploy_{args.tag}", ck["model"], sample,
           args.tag, cc["references"], cc["threshold"])
    log(f"Re-exported {out / f'deploy_{args.tag}'}")


def cmd_bench(args):
    """Time every step of one inspection on THIS computer (run it on the inspection PC)."""
    import onnxruntime as ort
    deploy = Path(args.deploy)
    cfg = json.loads((deploy / "pipeline.json").read_text(encoding="utf-8"))
    size = (cfg["input_width"], cfg["input_height"])
    refs = {k: np.array(v, np.float32) for k, v in cfg["colour_check"]["references"].items()}
    files = []
    for p in args.images:
        p = Path(p)
        files += sorted(p.rglob("*.jpg")) if p.is_dir() else [p]
    files = files[:8]
    if not files:
        raise SystemExit("give at least one image with --images")
    while len(files) < 8:
        files = files + files
    files = files[:8]
    log(f"CPU threads available: {os.cpu_count()}   onnxruntime {ort.__version__}   input {size[0]}x{size[1]}")
    t0 = time.perf_counter()
    imgs = [imread(f) for f in files]
    t_read = (time.perf_counter() - t0) / 8
    t0 = time.perf_counter()
    x = np.stack([to_input(crop_resize(im, cfg["roi_xywh"], size)) for im in imgs])
    t_prep = (time.perf_counter() - t0) / 8
    t0 = time.perf_counter()
    for im in imgs:
        colour_distance(colour_features(im)[0], refs.get("middle", []))
    t_col = (time.perf_counter() - t0) / 8
    log(f"per view: read JPEG {t_read * 1000:.0f} ms (not needed with live camera frames), "
        f"crop+resize {t_prep * 1000:.0f} ms, colour check {t_col * 1000:.0f} ms")
    best = None
    for th in sorted({1, 2, 4, max(1, (os.cpu_count() or 4) // 2), os.cpu_count() or 4}):
        so = ort.SessionOptions()
        so.intra_op_num_threads = th
        sess = ort.InferenceSession(str(deploy / cfg["model_file"]), so, providers=["CPUExecutionProvider"])
        sess.run(None, {"images": x[:1]})
        t0 = time.perf_counter()
        for i in range(8):
            sess.run(None, {"images": x[i:i + 1]})
        one = (time.perf_counter() - t0) / 8
        t0 = time.perf_counter()
        sess.run(None, {"images": x})
        batch = time.perf_counter() - t0
        log(f"threads {th:2d}: model {one * 1000:5.0f} ms per view (one at a time),  {batch * 1000:5.0f} ms for all 8 at once")
        if best is None or one < best[1]:
            best = (th, one)
    ins = Inspector(args.deploy, best[0])
    t0 = time.perf_counter()
    r = ins.run(imgs)
    full = time.perf_counter() - t0
    t0 = time.perf_counter()
    for im, b in zip(imgs, r["boxes"]):
        draw_result(im, b, r["verdict"], True)
    t_draw = (time.perf_counter() - t0) / 8
    log(f"complete inspection (8 views, model + colour + defect boxes): {full * 1000:.0f} ms; drawing boxes "
        f"{t_draw * 1000:.1f} ms per view; defect maps {'included' if ins.has_cam else 'NOT in this model'}")
    per_view = t_prep + t_col + best[1]
    log(f"\nBest: {best[0]} threads -> about {per_view * 1000:.0f} ms of computing per view "
        f"(+{t_read * 1000:.0f} ms if reading JPEG files).")
    log(f"Processing each view while the plate turns to the next position hides almost all of it: "
        f"the result is ready ~{per_view * 1000:.0f} ms after the last photo. All 8 views at the end: ~{8 * per_view:.1f} s.")


# ----------------------------------------------------------------------------- cli
def parse_size(s):
    w, h = (int(v) for v in s.lower().split("x"))
    return (w, h)


def parse_roi(s):
    if not s:
        return None
    v = [int(float(t)) for t in re.split(r"[,\s]+", s.strip()) if t]
    if len(v) != 4:
        raise SystemExit("--roi must be x,y,w,h")
    return v



def cmd_recolour(args):
    """Refit ONLY the colour check (references + limits) from the training pieces, every background
    included (also the production line). The neural network and the box model are not touched."""
    deploy = Path(args.deploy)
    cfg_file = deploy / "pipeline.json"
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    rows = load_dataset(Path(args.data))
    idx = [i for i, r in enumerate(rows) if r["parts_split"] != "test"]          # training pieces only
    feats = np.zeros((len(rows), N_HUE + N_GREY), np.float32)
    log(f"Colour features of {len(idx)} training-piece photos (test pieces are never used)...")
    with ThreadPoolExecutor(args.threads) as ex:
        for i, (f, _) in zip(idx, ex.map(lambda i: colour_features(imread(rows[i]["file"])), idx)):
            feats[i] = f
    ref, thr, stats = fit_colour_check(rows, feats, idx, args)
    old = cfg["colour_check"]["threshold"]
    for piece, (n_s, q, worst) in stats.items():
        log(f"{piece:6s}: {n_s} inspections, limit {old.get(piece, float('nan')):.3f} -> {thr[piece]:.3f}; "
            "least typical: " + ", ".join(f"{sid} {sc:.2f}" for sc, sid in worst))
    bx = sorted({r["background"] for i in idx for r in [rows[i]]})
    log(f"backgrounds in the references: {bx}")
    if not args.apply:
        log("\nDry run - pipeline.json not changed. Add --apply to write it (a backup is kept).")
        return
    backup = deploy / f"pipeline_before_recolour_{time.strftime('%Y%m%d_%H%M%S')}.json"
    shutil.copy(cfg_file, backup)
    cfg["colour_check"]["threshold"] = thr
    cfg["colour_check"]["references"] = ref
    cfg["colour_check"]["refit"] = {"backgrounds": bx, "photos": len(idx), "date": time.strftime("%Y-%m-%d %H:%M")}
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
    log(f"Colour check updated in {cfg_file} (backup: {backup.name}). Test it with: evaluate --holdout-bg \"\"")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "train"):
        p = sub.add_parser(name)
        p.add_argument("--data", required=True, help="folder with captures.csv, parts.csv and raw/")
        p.add_argument("--out", default="work_v2")
        p.add_argument("--tag", default="v2", help="name of the exported model: inspection_<tag>.onnx")
        p.add_argument("--size", default="480x352", help="model input WxH")
        p.add_argument("--roi", default=None, help="x,y,w,h crop in full-frame pixels (default: automatic)")
        p.add_argument("--holdout-bg", default="X", help="backgrounds used ONLY for testing (default X = production line)")
        p.add_argument("--val-frac", type=float, default=0.15, help="share of training-piece sessions used for validation")
        p.add_argument("--resplit", action="store_true", help="draw new validation sessions")
        p.add_argument("--final", action="store_true", help="also train on validation sessions (production model)")
        p.add_argument("--epochs", type=int, default=40, help="maximum epochs")
        p.add_argument("--patience", type=int, default=8, help="early stopping: epochs without val-loss improvement (0 = off)")
        p.add_argument("--min-epochs", type=int, default=10)
        p.add_argument("--batch", type=int, default=16)
        p.add_argument("--lr", type=float, default=3e-4)
        p.add_argument("--model", default="efficientnet_b0")
        p.add_argument("--colour-margin", type=float, default=1.5, help="colour threshold = margin x 99th pct of training scores")
        p.add_argument("--colour-floor", type=float, default=0.25, help="minimum colour threshold")
        p.add_argument("--colour-refs", type=int, default=400, help="reference histograms kept per piece type")
        p.add_argument("--device", default=None, help="'cpu' to force CPU")
        p.add_argument("--no-amp", action="store_true")
        p.add_argument("--seed", type=int, default=0)
    e = sub.add_parser("evaluate", help="score an exported model on ALL test images")
    e.add_argument("--data", required=True)
    e.add_argument("--deploy", default="work_v2/deploy_v2")
    e.add_argument("--holdout-bg", default="X")
    e.add_argument("--threads", type=int, default=4)
    x = sub.add_parser("export", help="re-export a trained model (adds defect maps)")
    x.add_argument("--out", default="work_v2")
    x.add_argument("--tag", default="v2")
    x.add_argument("--data", default=None, help="dataset, to check the export on real photos")
    x.add_argument("--like", default=None, help="deploy folder to copy crop/size/colour check from, if this model has none")
    rc = sub.add_parser("recolour", help="refit only the colour check (all backgrounds, training pieces)")
    rc.add_argument("--data", required=True)
    rc.add_argument("--deploy", required=True)
    rc.add_argument("--apply", action="store_true")
    rc.add_argument("--threads", type=int, default=8)
    rc.add_argument("--seed", type=int, default=0)
    rc.add_argument("--colour-margin", type=float, default=1.5)
    rc.add_argument("--colour-floor", type=float, default=0.25)
    rc.add_argument("--colour-refs", type=int, default=400)
    b = sub.add_parser("bench", help="time one inspection on this computer")
    b.add_argument("--deploy", default="work_v2/deploy_v2")
    b.add_argument("--images", nargs="+", required=True)
    p = sub.add_parser("predict")
    p.add_argument("--deploy", default="work_v2/deploy_v2")
    p.add_argument("--images", nargs="+", required=True, help="image files or folders")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--draw", default=None, help="folder to save every view with defect rectangles")
    args = ap.parse_args()
    t0 = time.time()
    code = 0
    try:
        {"check": cmd_check, "train": cmd_train, "predict": cmd_predict, "bench": cmd_bench,
         "evaluate": cmd_evaluate, "export": cmd_export, "recolour": cmd_recolour}[args.cmd](args)
        log(f"\nFinished in {(time.time() - t0) / 60:.1f} min")
    except SystemExit as e:
        if e.code not in (None, 0):
            log(str(e.code))
            code = 1
    except KeyboardInterrupt:
        log("\nInterrupted")
        code = 130
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    hard_exit(code)


if __name__ == "__main__":
    main()
