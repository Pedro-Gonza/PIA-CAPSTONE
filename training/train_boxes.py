#!/usr/bin/env python3
"""
train_boxes.py - defect BOX model (draws the rectangles), next to the train_v2 classifier
=========================================================================================
The classifier (train_v2) still decides piece type, variant and colour. This small detector
(YOLO nano) only says WHERE the defect is, so the box lands on the front seats, the pegs, etc.

Needs (training PC):  pip install ultralytics        (uses the same PyTorch/ROCm install)
Put this file next to train_v2.py.

Labels: the makesense.ai YOLO export (zip or folder), made with labels.txt (15 names, fixed order).
  * Labels of TEST pieces (split=test in parts.csv) or hold-out backgrounds are NEVER trained on;
    they are only used to measure the boxes.
  * *-WC labels (whole piece) count as the matching *-OK class (a wrong-colour piece has an OK shape).
  * Validation = ~20% of the sessions of the labelled TRAINING pieces (per variant).

Usage
  python train_boxes.py train --data dataset --labels labels_YOLO.zip --deploy work_v2d\\deploy_v2
      -> work_boxes\\report_boxes.txt, work_boxes\\check\\*.jpg (green = your box, red = model)
      -> adds boxes_v1.onnx + "box_model" to deploy_v2\\pipeline.json (inspector.py uses it automatically)
  python train_boxes.py evaluate --data dataset --labels labels_YOLO.zip --deploy work_v2d\\deploy_v2
      -> re-measure the exported box model (no training)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
import shutil
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_v2 as T                                         # noqa: E402

LABEL_NAMES = ["B-OK", "B-NP", "B-SW", "B-DC", "B-WC", "M-OK", "M-NS", "M-FS", "M-BS", "M-WC",
               "T-OK", "T-WS", "T-DW", "T-BX", "T-WC", "NP"]  # = labels.txt, same order (NP added last)
DET_CLASSES = [c for c in LABEL_NAMES if not c.endswith("-WC") and c != "NP"]   # 12 detector classes
# NP (empty plate) photos are used as "nothing to find" examples; boxes drawn on them are ignored.
log = T.log


# ----------------------------------------------------------------------------- labels + data
def read_labels(src: Path):
    """stem -> list of (detector class name, cx, cy, w, h) normalised to the FULL frame.
    A folder may hold many makesense exports (zips and/or .txt): oldest first, so a newer export of the
    same photo replaces an older one. If an export contains a labels.txt, its class order is used."""
    files = {}                                                 # stem -> (text, class names, source)
    seen = Counter()

    def names_in(z):
        for n in z.namelist():
            if n.lower().endswith("labels.txt"):
                lst = [l.strip() for l in z.read(n).decode("utf-8").splitlines() if l.strip()]
                if lst:
                    return lst
        return LABEL_NAMES

    def from_zip(zp):
        with zipfile.ZipFile(zp) as z:
            names = names_in(z)
            for n in z.namelist():
                if n.lower().endswith(".txt") and not n.lower().endswith("labels.txt"):
                    files[Path(n).stem] = (z.read(n).decode("utf-8"), names, Path(zp).name)
                    seen[Path(n).stem] += 1
    if src.is_file() and src.suffix.lower() == ".zip":
        from_zip(src)
    else:
        for p in sorted(list(Path(src).rglob("*.zip")) + list(Path(src).rglob("*.txt")),
                        key=lambda p: p.stat().st_mtime):
            if p.suffix.lower() == ".zip":
                from_zip(p)
            elif p.name.lower() != "labels.txt":
                files[p.stem] = (p.read_text(encoding="utf-8"), LABEL_NAMES, p.name)
                seen[p.stem] += 1
    out, bad, unknown_cls, n_boxes = {}, [], [], 0
    for stem, (txt, names, source) in files.items():
        variant = stem.split("_")[0].rsplit("-", 1)[0]
        boxes = []
        for line in txt.strip().splitlines():
            f = line.split()
            if len(f) != 5:
                continue
            k = int(f[0])
            if k >= len(names):
                unknown_cls.append(f"{stem} (class {k}, {source})")
                continue
            name = names[k].strip().upper()
            if name == "NP" or variant == "NP":
                continue                                         # empty plate: nothing to box
            if name.endswith("-WC"):
                name = name[:2] + "OK"
            n_boxes += 1
            if T.shape_of(variant) != name and not (variant.endswith("-WC") and name.endswith("-OK")):
                bad.append(f"{stem}: label {name} on a {variant} photo ({source})")
            cx, cy, w, h = map(float, f[1:])
            boxes.append((name, cx, cy, w, h))
        if boxes or variant == "NP":
            out[stem] = boxes
    dup = sum(1 for v in seen.values() if v > 1)
    log(f"Labels: {len(out)} photos ({sum(1 for k in out if k.startswith('NP_'))} empty-plate), {n_boxes} boxes"
        + (f"; {dup} photos were in several exports - the newest export was used" if dup else ""))
    if unknown_cls:
        raise SystemExit(f"{len(unknown_cls)} boxes use a class number beyond the label list, e.g. {unknown_cls[:3]}. "
                         f"The script expects this order: {LABEL_NAMES}")
    if bad:
        log(f"WARN  {len(bad)} boxes whose label does not match the photo's name, e.g. {bad[:3]}")
        if len(bad) > 0.05 * max(n_boxes, 1):
            raise SystemExit("More than 5% of the boxes disagree with the photo names: the label list order in "
                             f"makesense probably differs from {LABEL_NAMES}. Nothing was trained.")
    return out


def to_crop(boxes, W, H, roi):
    """Full-frame normalised boxes -> pixel boxes inside the roi crop (x1,y1,x2,y2), clipped."""
    rx, ry, rw, rh = roi
    out = []
    for name, cx, cy, w, h in boxes:
        x1, y1, x2, y2 = (cx - w / 2) * W - rx, (cy - h / 2) * H - ry, (cx + w / 2) * W - rx, (cy + h / 2) * H - ry
        a = max(1e-6, (x2 - x1) * (y2 - y1))
        cx1, cy1, cx2, cy2 = max(0, x1), max(0, y1), min(rw, x2), min(rh, y2)
        if cx2 <= cx1 or cy2 <= cy1 or (cx2 - cx1) * (cy2 - cy1) < 0.3 * a:
            continue                                        # mostly outside the crop
        out.append((name, cx1, cy1, cx2, cy2))
    return out


def collect(args):
    deploy = Path(args.deploy)
    cfg = json.loads((deploy / "pipeline.json").read_text(encoding="utf-8"))
    roi = cfg["roi_xywh"]
    labels = read_labels(Path(args.labels))
    rows = T.load_dataset(Path(args.data))
    by_stem = {Path(r["rel"]).stem: r for r in rows}
    holdout = {b.strip().upper() for b in (args.holdout_bg or "").split(",") if b.strip()}
    items, unknown = [], []
    for stem, boxes in sorted(labels.items()):
        r = by_stem.get(stem)
        if r is None:
            unknown.append(stem)
            continue
        is_test = r["parts_split"] == "test" or r["background"] in holdout
        items.append({"stem": stem, "row": r, "boxes": boxes, "test": is_test})
    if unknown:
        log(f"WARN  {len(unknown)} label files have no photo in captures.csv (ignored), e.g. {unknown[:3]}")
    return cfg, roi, items


def split_val(items, frac, seed):
    rng = random.Random(seed)
    by_var = defaultdict(set)
    for it in items:
        if not it["test"]:
            by_var[it["row"]["variant"]].add(it["row"]["sid"])
    val_sids = set()
    for v, sids in sorted(by_var.items()):
        sids = sorted(sids)
        if len(sids) >= 3:
            rng.shuffle(sids)
            val_sids |= set(sids[:max(1, round(frac * len(sids)))])
    for it in items:
        it["set"] = "test" if it["test"] else ("val" if it["row"]["sid"] in val_sids else "train")
    return items


# ----------------------------------------------------------------------------- ONNX inference (numpy, no torch)
class BoxModel:
    def __init__(self, deploy, threads=4):
        import onnxruntime as ort
        deploy = Path(deploy)
        cfg = json.loads((deploy / "pipeline.json").read_text(encoding="utf-8"))
        self.bm = cfg["box_model"]
        self.roi = cfg["roi_xywh"]
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(str(deploy / self.bm["file"]), so, providers=["CPUExecutionProvider"])
        self.classes = self.bm["classes"]

    def __call__(self, img, conf=None):
        return detect(self.sess, img, self.roi, self.bm, conf)


detect = T.detect


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


def measure(bm_model, items, out_dir: Path, sets, lines):
    """Per class: recall (your boxes found, IoU >= 0.5, same class), precision, mean IoU. Draws every image."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for st in sets:
        sel = [it for it in items if it["set"] == st]
        if not sel:
            continue
        stat = defaultdict(lambda: [0, 0, 0, 0.0])                    # gt, found, det, iou sum
        t0 = time.perf_counter()
        for it in sel:
            img = T.imread(it["row"]["file"])
            H, W = img.shape[:2]
            gt = [(n, (cx - w / 2) * W, (cy - h / 2) * H, (cx + w / 2) * W, (cy + h / 2) * H)
                  for n, cx, cy, w, h in it["boxes"]]
            det = bm_model(img)
            used = set()
            for n, *g in gt:
                stat[n][0] += 1
                best, bj = 0, -1
                for j, (c, s, *d) in enumerate(det):
                    if c == n and j not in used and iou(g, d) > best:
                        best, bj = iou(g, d), j
                if best >= 0.5:
                    used.add(bj)
                    stat[n][1] += 1
                    stat[n][3] += best
            for c, *_ in det:
                stat[c][2] += 1
            vis = img.copy()
            for n, *g in gt:
                cv2.rectangle(vis, (int(g[0]), int(g[1])), (int(g[2]), int(g[3])), (0, 200, 0), 4)
            for c, s, *d in det:
                cv2.rectangle(vis, (d[0], d[1]), (d[2], d[3]), (0, 0, 255), 3)
                cv2.putText(vis, f"{c} {s:.2f}", (d[0], max(25, d[1] - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
            T.imwrite(out_dir / f"{st}_{it['stem']}.jpg", cv2.resize(vis, (960, 540)))
        ms = (time.perf_counter() - t0) / len(sel) * 1000
        lines.append(f"\n===== {st.upper()}: {len(sel)} images  (incl. reading, {ms:.0f} ms per image) =====")
        lines.append(f"{'class':6s} {'boxes':>5s} {'found':>6s} {'recall':>7s} {'model boxes':>12s} {'precision':>10s} {'mean IoU':>9s}")
        tg = tf = td = 0
        for c in DET_CLASSES:
            g, f, d, s = stat[c]
            if g == 0 and d == 0:
                continue
            tg, tf, td = tg + g, tf + f, td + d
            lines.append(f"{c:6s} {g:5d} {f:6d} {f / g if g else 0:7.0%} {d:12d} {f / d if d else 0:10.0%} {s / f if f else 0:9.2f}")
        lines.append(f"{'ALL':6s} {tg:5d} {tf:6d} {tf / tg if tg else 0:7.0%} {td:12d} {tf / td if td else 0:10.0%}")
    for l in lines:
        log(l)


# ----------------------------------------------------------------------------- commands
def cmd_train(args):
    import torch
    T.rocm_workarounds()
    cfg, roi, items = collect(args)
    items = split_val(items, args.val_frac, args.seed)
    rx, ry, rw, rh = roi
    out = Path(args.out)
    ds = out / "yolo"
    if ds.exists():
        shutil.rmtree(ds)
    counts = defaultdict(lambda: defaultdict(int))
    for it in items:
        if it["set"] == "test":
            counts["test"][it["row"]["variant"]] += 1
            continue
        img = T.imread(it["row"]["file"])
        H, W = img.shape[:2]
        boxes = to_crop(it["boxes"], W, H, roi)
        (ds / "images" / it["set"]).mkdir(parents=True, exist_ok=True)
        (ds / "labels" / it["set"]).mkdir(parents=True, exist_ok=True)
        T.imwrite(ds / "images" / it["set"] / f"{it['stem']}.jpg", img[ry:ry + rh, rx:rx + rw])
        with open(ds / "labels" / it["set"] / f"{it['stem']}.txt", "w") as f:
            for n, x1, y1, x2, y2 in boxes:
                f.write(f"{DET_CLASSES.index(n)} {(x1 + x2) / 2 / rw:.6f} {(y1 + y2) / 2 / rh:.6f} "
                        f"{(x2 - x1) / rw:.6f} {(y2 - y1) / rh:.6f}\n")
        counts[it["set"]][it["row"]["variant"]] += 1
    for st in ("train", "val", "test"):
        c = counts[st]
        log(f"{st:5s} {sum(c.values()):4d} images  " + "  ".join(f"{k}:{v}" for k, v in sorted(c.items())))
    if not counts["train"]:
        raise SystemExit("no training images")
    if not counts["val"]:
        raise SystemExit("no validation images (need >= 3 labelled sessions for some variant)")
    yaml = ds / "data.yaml"
    yaml.write_text(f"path: {ds.resolve().as_posix()}\ntrain: images/train\nval: images/val\n"
                    f"names:\n" + "".join(f"  {i}: {n}\n" for i, n in enumerate(DET_CLASSES)), encoding="utf-8")

    from ultralytics import YOLO
    device = args.device or (0 if torch.cuda.is_available() else "cpu")
    log(f"Training {args.model} on {device} for up to {args.epochs} epochs (stops after {args.patience} without progress)")
    model = YOLO(args.model)
    model.train(data=str(yaml), epochs=args.epochs, patience=args.patience, imgsz=args.imgsz, batch=args.batch,
                device=device, amp=False, workers=args.workers, project=str(out.resolve()), name="run", exist_ok=True,
                seed=args.seed, deterministic=False, plots=False, verbose=False,
                hsv_h=0.0, degrees=5.0, mosaic=1.0, close_mosaic=10, fliplr=0.5)
    best = out / "run" / "weights" / "best.pt"
    export_box_model(best, Path(args.deploy), args, cfg)
    lines = [f"box model: {best}", f"labels: {args.labels}"]
    measure(BoxModel(args.deploy), items, out / "check", ["val", "test"], lines)
    (out / "report_boxes.txt").write_text("\n".join(lines), encoding="utf-8")
    log(f"\nReport: {out / 'report_boxes.txt'}   pictures: {out / 'check'} (green = your box, red = model)")


def export_box_model(best: Path, deploy: Path, args, cfg):
    from ultralytics import YOLO
    m = YOLO(str(best))
    onnx = Path(m.export(format="onnx", imgsz=args.imgsz, opset=12, dynamic=False, simplify=False))
    dst = deploy / f"boxes_{args.tag}.onnx"
    shutil.copy(onnx, dst)
    cfg = json.loads((deploy / "pipeline.json").read_text(encoding="utf-8"))
    cfg["box_model"] = {
        "file": dst.name, "classes": DET_CLASSES, "imgsz": args.imgsz, "conf": args.conf, "iou": 0.5,
        "preprocess": "crop roi_xywh from the full frame -> letterbox to imgsz x imgsz (keep aspect, pad 114, "
                      "centred) -> RGB -> /255 -> NCHW float32",
        "output": "[1, 4 + classes, N]: cx, cy, w, h (letterbox pixels) + one score per class; "
                  "score >= conf, per-class NMS at iou; see detect() in inspector.py",
        "use": "only for shape defects: keep detections whose class == the inspection's variant",
    }
    (deploy / "pipeline.json").write_text(json.dumps(cfg), encoding="utf-8")
    log(f"Box model exported: {dst} (pipeline.json updated)")


def cmd_evaluate(args):
    cfg, roi, items = collect(args)
    items = split_val(items, args.val_frac, args.seed)
    lines = [f"box model: {Path(args.deploy) / cfg['box_model']['file']}", f"labels: {args.labels}"]
    measure(BoxModel(args.deploy), items, Path(args.out) / "check", ["val", "test"], lines)
    (Path(args.out) / "report_boxes_eval.txt").write_text("\n".join(lines), encoding="utf-8")



def cmd_prelabel(args):
    """Draft boxes for every UNLABELLED photo of the training pieces, from the current box model, to correct
    in makesense.ai. Only the photo's own variant is kept (the file name says what the defect is).
    Writes <out>/<part>.zip (labels.txt + one .txt per photo) and <out>/review_order.csv (worst first)."""
    deploy = Path(args.deploy)
    cfg = json.loads((deploy / "pipeline.json").read_text(encoding="utf-8"))
    if "box_model" not in cfg:
        raise SystemExit("no box model in this deploy folder - run 'train' first")
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = args.threads
    sess = ort.InferenceSession(str(deploy / cfg["box_model"]["file"]), so, providers=["CPUExecutionProvider"])
    rows = T.load_dataset(Path(args.data))
    human = read_labels(Path(args.labels)) if args.labels else {}
    holdout = {b.strip().upper() for b in (args.holdout_bg or "").split(",") if b.strip()}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    per_part = defaultdict(dict)
    review = []
    todo = [r for r in rows if r["variant"] != "NP"
            and (args.include_test or (r["parts_split"] != "test" and r["background"] not in holdout))]
    log(f"Pre-labelling {len(todo)} photos ({sum(Path(r['rel']).stem in human for r in todo)} already labelled by hand, kept as they are)")
    t0 = time.time()
    for n, r in enumerate(todo):
        stem = Path(r["rel"]).stem
        lab_name = r["variant"]                                  # e.g. M-FS, or B-WC for green pieces
        lab = LABEL_NAMES.index(lab_name)
        if stem in human:                                       # keep the hand-drawn boxes
            lines = [f"{LABEL_NAMES.index(n_ if not r['variant'].endswith('-WC') else lab_name)} {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}"
                     for n_, cx, cy, w, h in human[stem]]
            per_part[r["part_id"]][stem] = lines
            continue
        img = T.imread(r["file"])
        H, W = img.shape[:2]
        dets = [d for d in detect(sess, img, cfg["roi_xywh"], cfg["box_model"], args.conf) if d[0] == r["shape"]]
        lines = [f"{lab} {(x1 + x2) / 2 / W:.6f} {(y1 + y2) / 2 / H:.6f} {(x2 - x1) / W:.6f} {(y2 - y1) / H:.6f}"
                 for c, sc, x1, y1, x2, y2 in dets]
        per_part[r["part_id"]][stem] = lines
        review.append((min([d[1] for d in dets], default=0.0), len(dets), r["part_id"], stem))
        if (n + 1) % 200 == 0:
            log(f"  {n + 1}/{len(todo)} ({time.time() - t0:.0f}s)")
    for part, d in sorted(per_part.items()):
        with zipfile.ZipFile(out / f"{part}.zip", "w") as z:
            z.writestr("labels.txt", "\n".join(LABEL_NAMES) + "\n")
            for stem, lines in d.items():
                z.writestr(f"{stem}.txt", "\n".join(lines) + ("\n" if lines else ""))
    review.sort()
    with open(out / "review_order.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["part", "photo", "boxes_found", "lowest_confidence"])
        for sc, nb, part, stem in review:
            w.writerow([part, stem, nb, f"{sc:.2f}"])
    none = sum(1 for x in review if x[1] == 0)
    log(f"\nWrote {len(per_part)} zips to {out} ({len(review)} drafted photos, {none} with no box found).")
    log(f"Worst first: {out / 'review_order.csv'}")


def cmd_check(args):
    """Read the labels and show what training would use - no training, no GPU."""
    cfg, roi, items = collect(args)
    items = split_val(items, args.val_frac, args.seed)
    tab = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for it in items:
        v = it["row"]["variant"]
        tab[v][it["set"]][0] += 1
        tab[v][it["set"]][1] += len(it["boxes"])
    log(f"\n{'variant':8s} {'train img/box':>14s} {'val img/box':>12s} {'test img/box':>13s}")
    for v in sorted(tab):
        log(f"{v:8s} " + " ".join(f"{tab[v][st][0]:>8d}/{tab[v][st][1]:<4d}" for st in ("train", "val", "test")))
    tot = {st: sum(tab[v][st][0] for v in tab) for st in ("train", "val", "test")}
    log(f"{'ALL':8s} " + " ".join(f"{tot[st]:>13d}" for st in ("train", "val", "test")))
    log("(test = test pieces" + (f" + backgrounds {args.holdout_bg}" if args.holdout_bg else "") + ": never trained on)")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["train", "evaluate", "prelabel", "check"])
    ap.add_argument("--data", required=True)
    ap.add_argument("--labels", help="makesense.ai YOLO export(s): zip, or a folder (subfolders/zips' contents merged)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--include-test", action="store_true", help="prelabel: also test pieces / hold-out backgrounds "
                                                                  "(to label them for MEASURING only)")
    ap.add_argument("--deploy", required=True, help="classifier deploy folder (box model is added there)")
    ap.add_argument("--out", default="work_boxes")
    ap.add_argument("--tag", default="v1")
    ap.add_argument("--model", default="yolov8n.pt")
    ap.add_argument("--epochs", type=int, default=150)
    ap.add_argument("--patience", type=int, default=30)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--val-frac", type=float, default=0.2)
    ap.add_argument("--holdout-bg", default="X")
    ap.add_argument("--workers", type=int, default=0 if sys.platform == "win32" else 2)
    ap.add_argument("--device", default=None)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    t0 = time.time()
    try:
        if args.cmd in ("train", "evaluate", "check") and not args.labels:
            raise SystemExit("--labels is required")
        if args.cmd == "prelabel":
            args.out = args.out if args.out != "work_boxes" else "prelabels"
        {"train": cmd_train, "evaluate": cmd_evaluate, "prelabel": cmd_prelabel, "check": cmd_check}[args.cmd](args)
    finally:
        log(f"\nFinished in {(time.time() - t0) / 60:.1f} min")
    T.hard_exit(0)


if __name__ == "__main__":
    main()
