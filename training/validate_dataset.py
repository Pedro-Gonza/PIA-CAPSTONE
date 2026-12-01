#!/usr/bin/env python3
"""
validate_dataset.py - check captures.csv / parts.csv / the photos BEFORE training
================================================================================
Put it next to train_v2.py. Needs only numpy + opencv (+ onnxruntime for the optional model check).

  python validate_dataset.py check  --data dataset                       # all checks, ~2-4 min
  python validate_dataset.py check  --data dataset --deploy work_v2d\\deploy_v2   # + model cross-check
  python validate_dataset.py fix-np --data dataset                       # dry run: show the NO PIECE fix
  python validate_dataset.py fix-np --data dataset --apply               # do it (backs up captures.csv)
  python validate_dataset.py open [sheets | folder | B-OK-2]             # look at the results
  python validate_dataset.py relabel --session B-OK-2_s03_bgP [B-OK-2_s04_bgP ...] --part B-OK-3 | --bg C | --light on
  python validate_dataset.py drop    --session B-OK-2_s03_bgP ... | --file raw/... --reason "why"
  python validate_dataset.py adopt                                       # photos in raw/ missing from captures.csv -> rows
  (relabel / drop / adopt: dry run unless --apply; photos are renamed/moved AND captures.csv updated together)

Output (dataset\\validation\\):
  report.txt          summary: ERRORS (must fix before training) and WARNINGS (look at the pictures)
  flags.csv           one line per flagged photo: file, check, detail
  flagged_NN.jpg      contact sheets of every flagged photo with the reason written on it
  sheets\\<part>.jpg   one sheet per piece: one row per session (8 views) -> scan 2500 photos in ~40 pages

What is checked
  CSV      required columns, file name == part/session/background/position columns, part_id in parts.csv,
           variant/split agree with parts.csv, 8 positions per session, no duplicates, timestamps in order,
           camera settings identical, notes (light on/off, NO PIECE) agree with the labels
  PHOTO    exists, readable, 1920x1080, not black/overexposed, magenta plate visible
  DARK     sessions whose plate is far darker than the rest (colour/piece checks are skipped there)
  COPIES   identical files (same bytes). Two copies of the same print placed the same way look identical,
           so "looks alike" is NOT checked - the photos cannot tell copy 1 from copy 2 of a variant.
  ROTATION consecutive positions of a session must differ (else the turntable did not turn)
  PIECE    piece present (or absent for NO PIECE): pixel count inside the plate, per background
  COLOUR   each session vs the most similar session of ANOTHER piece on the SAME background:
           its colour should match parts.csv (purple/yellow/black/green)
  SCENE    background code; light on/off from the plate brightness vs the other sessions of that background
  MODEL    (--deploy) the v2 classifier's piece type / variant per session vs the label.
           NOTE: it was trained on part of this data, so it is a second opinion, not proof.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_v2 as T                                         # noqa: E402

REQUIRED = ["file", "part_id", "piece", "variant", "session", "background", "position", "split"]
NAME_RE = re.compile(r"^(?P<part>.+)_s(?P<s>\d+)_bg(?P<bg>[A-Za-z0-9]+)_p(?P<p>\d+)$")
log = T.log


# ----------------------------------------------------------------------------- reading
def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def light_of(r):
    n = (r.get("notes") or "").lower()
    if "light on" in n:
        return "on"
    if "light off" in n:
        return "off"
    return ""


def is_np_note(r):
    return "no piec" in (r.get("notes") or "").lower()


def photo_stats(path):
    """Everything the image checks need from one photo (run in threads)."""
    out = {"ok": False}
    try:
        raw = np.fromfile(str(path), dtype=np.uint8)
    except OSError as e:
        out["err"] = f"cannot open ({e.__class__.__name__})"
        return out
    out["md5"] = hashlib.md5(raw.tobytes()).hexdigest()
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        out["err"] = "not a readable image"
        return out
    out["ok"] = True
    out["shape"] = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out["mean"] = float(gray.mean())
    th = cv2.resize(gray, (96, 54), interpolation=cv2.INTER_AREA).astype(np.float32)
    out["thumb"] = (th - th.mean()) / (th.std() + 1e-6)          # contrast-normalised (dark photos too)
    small = cv2.resize(img, (480, 270), interpolation=cv2.INTER_AREA)
    hh, ss, vv = cv2.split(cv2.cvtColor(small, cv2.COLOR_BGR2HSV))
    pm = (ss > 90) & ((hh >= 150) | (hh <= 8)) & (vv > 15)
    out["plate_v"] = float(np.percentile(vv[pm], 90)) if pm.sum() > 200 else 0.0   # how lit the plate is
    out["sheet"] = cv2.resize(img, (240, 135), interpolation=cv2.INTER_AREA)
    feat, cnt = T.colour_features(img)
    out["colour"] = feat
    out["piece_px"] = cnt
    pb = T.plate_box(img)
    out["plate"] = pb is not None
    H = img.shape[0]
    top = cv2.resize(img[: H // 4], (64, 16), interpolation=cv2.INTER_AREA)      # background strip
    hsv = cv2.cvtColor(top, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32)
    out["scene"] = np.concatenate([top.reshape(-1, 3).mean(0) / 255, hsv.std(0) / 64,
                                   np.percentile(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY), [10, 50, 90]) / 255])
    return out


def loso_nearest(keys, vecs, groups, min_group=2):
    """Leave-one-session-out nearest group centroid. keys: label per item, groups: session id per item.
    Returns list of (predicted label, distance to own, distance to best other)."""
    keys = np.asarray(keys)
    groups = np.asarray(groups)
    vecs = np.asarray(vecs, np.float32)
    labels = sorted(set(keys))
    res = [None] * len(keys)
    for g in np.unique(groups):
        inside = groups == g
        cents = {}
        for lab in labels:
            m = (keys == lab) & ~inside
            if m.sum() >= min_group:
                cents[lab] = np.median(vecs[m], 0)
        if not cents:
            continue
        for i in np.where(inside)[0]:
            d = {lab: float(np.abs(vecs[i] - c).sum()) for lab, c in cents.items()}
            best = min(d, key=d.get)
            res[i] = (str(best), d.get(keys[i], np.inf), d[best])
    return res


# ----------------------------------------------------------------------------- the checks
def cmd_check(args):
    t0 = time.time()
    data = Path(args.data)
    out = data / "validation"
    (out / "sheets").mkdir(parents=True, exist_ok=True)
    flags = []                                                 # (severity, file, check, detail)

    def flag(sev, f, check, detail):
        flags.append((sev, f, check, detail))

    caps = read_csv(data / "captures.csv")
    parts = {r["part_id"].strip(): r for r in read_csv(data / "parts.csv") if r.get("part_id")}
    cols = set(caps[0].keys()) if caps else set()
    for c in REQUIRED:
        if c not in cols:
            flag("ERROR", "captures.csv", "columns", f"missing column '{c}'")
    log(f"captures.csv: {len(caps)} rows   parts.csv: {len(parts)} pieces")

    # ---------------- CSV-only checks
    seen_files = Counter(r["file"].strip() for r in caps)
    for f, n in seen_files.items():
        if n > 1:
            flag("ERROR", f, "duplicate row", f"listed {n} times in captures.csv")
    for k in ("exposure", "focus", "white_balance", "gain"):
        vals = Counter((r.get(k) or "").strip() for r in caps)
        if len(vals) > 1:
            common = vals.most_common(1)[0][0]
            for r in caps:
                if (r.get(k) or "").strip() != common:
                    flag("WARN", r["file"], "camera setting", f"{k}={r.get(k)} (most photos: {common})")
    for r in caps:
        f = r["file"].strip()
        stem = Path(f).stem
        m = NAME_RE.match(stem)
        pid = r["part_id"].strip()
        if not m:
            flag("ERROR", f, "file name", "does not look like <part>_sNN_bgX_pN")
        else:
            want = (pid, int(r["session"]), r["background"].strip().upper(), int(r["position"]))
            got = (m["part"], int(m["s"]), m["bg"].upper(), int(m["p"]))
            if want != got:
                flag("ERROR", f, "file name", f"name says {got}, columns say {want}")
            if Path(f).parent.name != pid:
                flag("WARN", f, "folder", f"in folder '{Path(f).parent.name}', part_id is {pid}")
        if not 1 <= int(r["position"] or 0) <= 8:
            flag("ERROR", f, "position", f"position {r['position']}")
        p = parts.get(pid)
        if p is None:
            flag("ERROR", f, "part_id", f"{pid} is not in parts.csv")
        else:
            pv = (p.get("variant") or "").strip().upper()
            cv = (r.get("variant") or "").strip().upper()
            wc = str(p.get("wrong_colour", "0")).strip() in ("1", "yes", "true")
            if cv != pv and not (wc and cv == pv[:2] + "WC"):
                flag("ERROR", f, "variant", f"captures says {cv}, parts.csv says {pv}")
            if (r.get("split") or "").strip().lower() != (p.get("split") or "").strip().lower():
                flag("WARN", f, "split", f"captures says {r.get('split')}, parts.csv says {p.get('split')} "
                                         f"(parts.csv wins in training)")
        if is_np_note(r) and (r.get("variant") or "").strip().upper() != "NP":
            flag("ERROR", f, "NO PIECE", f"notes say NO PIECE but the label is {pid} / {r.get('variant')} "
                                         f"(run 'fix-np')")
        if (r.get("variant") or "").strip().upper() not in T.VARIANTS and not is_np_note(r):
            flag("ERROR", f, "variant", f"unknown variant code {r.get('variant')}")
    sess = defaultdict(list)
    for r in caps:
        sess[(r["part_id"].strip(), int(r["session"]), r["background"].strip().upper())].append(r)
    for k, lst in sess.items():
        pos = Counter(int(r["position"]) for r in lst)
        missing = [p for p in range(1, 9) if p not in pos]
        if missing:
            flag("WARN", f"{k[0]}_s{k[1]:02d}_bg{k[2]}", "session", f"positions missing: {missing}")
        if any(n > 1 for n in pos.values()):
            flag("ERROR", f"{k[0]}_s{k[1]:02d}_bg{k[2]}", "session", "a position appears twice")
        if len({light_of(r) for r in lst}) > 1 or len({(r.get('notes') or '').strip() for r in lst}) > 1:
            flag("WARN", f"{k[0]}_s{k[1]:02d}_bg{k[2]}", "session", "notes differ inside one session")
        ts = [r.get("timestamp", "") for r in sorted(lst, key=lambda r: int(r["position"]))]
        if all(ts) and ts != sorted(ts):
            flag("WARN", f"{k[0]}_s{k[1]:02d}_bg{k[2]}", "session", "timestamps not in position order")
    by_part_bg = defaultdict(set)
    for k in sess:
        by_part_bg[k[0]].add(k[1])
    listed = {(data / r["file"].strip()).resolve() for r in caps}
    orphans = defaultdict(list)
    if (data / "raw").exists():
        for f in (data / "raw").rglob("*.jpg"):
            if f.resolve() not in listed:
                m = NAME_RE.match(f.stem)
                key = f"{m['part']}_s{int(m['s']):02d}_bg{m['bg'].upper()}" if m else f.stem
                orphans[key].append(f.name)
    for key, files in sorted(orphans.items()):
        flag("WARN", key, "not in captures.csv", f"{len(files)} photo(s) in raw/ that captures.csv does not list "
                                                 f"(training ignores them), e.g. {sorted(files)[:2]}")
    for pid in sorted(set(parts) - {r["part_id"].strip() for r in caps}):
        flag("WARN", "parts.csv", "no photos", f"{pid} has no photos in captures.csv")

    if args.csv_only:
        return finish(out, flags, caps, None, t0)

    # ---------------- photo checks
    paths = [data / r["file"].strip() for r in caps]
    log(f"Reading {len(paths)} photos ({args.workers} threads)...")
    stats = [None] * len(paths)
    with ThreadPoolExecutor(args.workers) as ex:
        for i, s in enumerate(ex.map(lambda p: photo_stats(p) if p.exists() else {"ok": False, "err": "missing"}, paths)):
            stats[i] = s
            if (i + 1) % 500 == 0:
                log(f"  {i + 1}/{len(paths)}  ({time.time() - t0:.0f}s)")
    ok = [i for i, s in enumerate(stats) if s["ok"]]
    for i, s in enumerate(stats):
        if not s["ok"]:
            flag("ERROR", caps[i]["file"], "photo", s.get("err", "unreadable"))
    shapes = Counter(stats[i]["shape"] for i in ok)
    main_shape = shapes.most_common(1)[0][0] if shapes else None
    for i in ok:
        if stats[i]["shape"] != main_shape:
            flag("ERROR", caps[i]["file"], "photo", f"size {stats[i]['shape'][::-1]}, others {main_shape[::-1]}")
        if stats[i]["mean"] < 5 or stats[i]["mean"] > 250:
            flag("ERROR", caps[i]["file"], "photo", f"blank frame (mean {stats[i]['mean']:.0f})")

    sid = lambda i: f"{caps[i]['part_id']}_s{int(caps[i]['session']):02d}_bg{caps[i]['background'].strip().upper()}"
    is_np = lambda i: is_np_note(caps[i]) or caps[i]["variant"].strip().upper() == "NP"
    by_sid = defaultdict(list)
    for i in ok:
        by_sid[sid(i)].append(i)

    # very dark sessions: plate brightness far below the rest -> colour / piece checks cannot work there
    pv = {k: float(np.median([stats[i]["plate_v"] for i in v])) for k, v in by_sid.items()}
    typical = float(np.median(list(pv.values()))) if pv else 0
    dark = {k for k, v in pv.items() if v < min(args.dark, 0.7 * typical)}   # unlit (normal "light off" is ~90-120)
    for k in sorted(dark):
        flag("WARN", k, "very dark", f"plate brightness {pv[k]:.0f} (typical {typical:.0f}): the colour check cannot "
                                     f"work this dark. Is the line ever this dark? If not, drop it; if yes, keep it "
                                     f"and mark it --light off")

    # copies: identical bytes only (two copies of the same print placed the same way look identical - that is normal)
    by_md5 = defaultdict(list)
    for i in ok:
        by_md5[stats[i]["md5"]].append(i)
    for lst in by_md5.values():
        for i in lst[1:]:
            flag("ERROR", caps[i]["file"], "copy", f"same file as {caps[lst[0]]['file']}")

    # rotation: consecutive positions must differ (empty plates excluded: they look alike when turned)
    idx_of = {caps[i]["file"]: i for i in ok}
    for k, lst in sess.items():
        lst = sorted(lst, key=lambda r: int(r["position"]))
        for r1, r2 in zip(lst, lst[1:]):
            i, j = idx_of.get(r1["file"]), idx_of.get(r2["file"])
            if i is None or j is None or is_np(i):
                continue
            d = float(np.sqrt(((stats[i]["thumb"] - stats[j]["thumb"]) ** 2).mean()))
            if d < args.same_view:
                flag("WARN", caps[j]["file"], "rotation", f"looks the same as p{r1['position']} "
                                                          f"(diff {d:.3f}) - did the plate turn?")

    # piece present / absent (per background, lit sessions only)
    px = defaultdict(list)
    for k, v in by_sid.items():
        if k not in dark and not is_np(v[0]):
            px[caps[v[0]]["background"].strip().upper()] += [stats[i]["piece_px"] for i in v]
    med = {bg: float(np.median(v)) for bg, v in px.items()}
    for k, v in by_sid.items():
        if k in dark:
            continue
        m = med.get(caps[v[0]]["background"].strip().upper()) or (np.median(list(med.values())) if med else 0)
        n = float(np.median([stats[i]["piece_px"] for i in v]))
        if is_np(v[0]) and n > 0.4 * m:
            flag("WARN", k, "piece", f"labelled NO PIECE but looks like a piece ({n:.0f} piece pixels, pieces ~{m:.0f})")
        if not is_np(v[0]):
            for i in v:
                if stats[i]["piece_px"] < 0.25 * m:
                    flag("WARN", caps[i]["file"], "piece", f"only {stats[i]['piece_px']} piece pixels (typical {m:.0f})"
                                                           f" - empty plate or piece outside the plate?")

    # colour vs parts.csv: each session vs its most similar session of ANOTHER piece on the SAME background
    colour_of = {}
    for k, v in by_sid.items():
        p = parts.get(caps[v[0]]["part_id"].strip())
        if p is None or is_np(v[0]) or k in dark:
            continue
        f = [stats[i]["colour"] for i in v if stats[i]["piece_px"] >= 200]
        if f:
            colour_of[k] = ((p.get("colour") or "?").strip().lower(), np.median(f, 0),
                            caps[v[0]]["background"].strip().upper(), caps[v[0]]["part_id"].strip())
    for k, (col, f, bg, part) in colour_of.items():
        others = [(float(np.abs(f2 - f).sum()), k2, c2) for k2, (c2, f2, bg2, part2) in colour_of.items()
                  if bg2 == bg and part2 != part]
        if not others:
            continue
        d, k2, c2 = min(others)
        if c2 != col:
            flag("WARN", k, "colour", f"looks most like {k2} ({c2}), parts.csv says {col}")

    # scene: background code
    res = loso_nearest([caps[i]["background"].strip().upper() for i in ok], [stats[i]["scene"] for i in ok],
                       [sid(i) for i in ok])
    votes = defaultdict(list)
    for i, rr in zip(ok, res):
        if rr:
            votes[sid(i)].append(rr[0])
    for k, v in votes.items():
        top, n = Counter(v).most_common(1)[0]
        own = k.rsplit("_bg", 1)[1]
        if top != own and n >= len(v) / 2:
            flag("WARN", k, "background", f"looks like bg{top} ({n}/{len(v)} views), labelled bg{own}")

    # lighting: plate brightness vs the other sessions of the same background
    for bg in sorted({k.rsplit("_bg", 1)[1] for k in by_sid}):
        ks = [k for k in by_sid if k.rsplit("_bg", 1)[1] == bg]
        lab = {k: light_of(caps[by_sid[k][0]]) for k in ks}
        for k in ks:
            groups = defaultdict(list)
            for k2 in ks:
                if k2 != k and lab[k2]:
                    groups[lab[k2]].append(pv[k2])
            if len(groups) < 2 or min(len(g) for g in groups.values()) < 2:
                continue
            guess = min(groups, key=lambda l: abs(np.median(groups[l]) - pv[k]))
            if not lab[k]:
                flag("WARN", k, "lighting", f"no light note; looks like light {guess} (plate brightness {pv[k]:.0f})")
            elif guess != lab[k]:
                flag("WARN", k, "lighting", f"looks like light {guess} (plate brightness {pv[k]:.0f}; "
                                            f"on ~{np.median(groups['on']):.0f}, off ~{np.median(groups['off']):.0f}), "
                                            f"notes say light {lab[k]}")

    # model second opinion
    model_lines = []
    if args.deploy:
        model_lines = model_check(args, caps, stats, sess, flag)

    return finish(out, flags, caps, stats, t0, sess, model_lines)


def model_check(args, caps, stats, sess, flag):
    ins = T.Inspector(args.deploy, args.workers)
    log(f"Model check with {ins.cfg['model_file']} on {len(sess)} sessions...")
    lines = []
    n_piece = n_var = n = 0
    for k, lst in sorted(sess.items()):
        lst = sorted(lst, key=lambda r: int(r["position"]))
        files = [Path(args.data) / r["file"].strip() for r in lst]
        if not all(f.exists() for f in files):
            continue
        r0 = lst[0]
        label = "NP" if (is_np_note(r0) or r0["variant"].strip().upper() == "NP") else T.shape_of(r0["variant"].strip().upper())
        if label not in ins.classes and label != "NP":
            continue
        res = ins.run([T.imread(f) for f in files])
        n += 1
        name = f"{k[0]} s{k[1]:02d} bg{k[2]}"
        if label == "NP":
            if "NP" not in ins.classes:
                continue                                      # model has no NO PIECE class yet
        exp_piece = T.VARIANTS.get(label, ("none",))[0]
        if res["piece_guess"] != exp_piece:
            n_piece += 1
            sev = "ERROR" if res["piece_confidence"] >= 0.9 else "WARN"
            flag(sev, name, "model: piece", f"model says {res['piece_guess']} ({res['piece_confidence']:.0%}), "
                                            f"label {label} - look at this session")
        elif res["variant"] != label:
            n_var += 1
            flag("WARN", name, "model: variant", f"model says {res['variant']} ({res['confidence']:.0%}), label {label}")
    lines.append(f"Model check: {n} sessions, piece type disagrees on {n_piece}, variant disagrees on {n_var} "
                 f"(the model was trained on part of these photos: a disagreement means 'look', not 'wrong')")
    return lines


def finish(out, flags, caps, stats, t0, sess=None, extra=()):
    flags.sort(key=lambda f: (f[0] != "ERROR", f[2], f[1]))
    with open(out / "flags.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["severity", "file_or_session", "check", "detail"])
        w.writerows(flags)
    errors = [f for f in flags if f[0] == "ERROR"]
    warns = [f for f in flags if f[0] == "WARN"]
    lines = [f"Validation of {len(caps)} photos   ({time.time() - t0:.0f} s)", ""]
    lines += list(extra)
    for title, lst in (("ERRORS (fix before training)", errors), ("WARNINGS (look at flagged_*.jpg)", warns)):
        lines.append(f"\n===== {title}: {len(lst)} =====")
        by = defaultdict(list)
        for f in lst:
            by[f[2]].append(f)
        for chk, l in sorted(by.items()):
            lines.append(f"-- {chk}: {len(l)}")
            for f in l[:args_limit]:
                lines.append(f"   {f[1]}: {f[3]}")
            if len(l) > args_limit:
                lines.append(f"   ... {len(l) - args_limit} more in flags.csv")
    if not flags:
        lines.append("\nNothing flagged.")
    (out / "report.txt").write_text("\n".join(lines), encoding="utf-8")
    for l in lines:
        log(l)
    if stats is not None and sess is not None:
        sheets(out, caps, stats, sess, flags)
    log(f"\nReport: {out / 'report.txt'}   all flags: {out / 'flags.csv'}   sheets: {out / 'sheets'}")
    return 1 if errors else 0


args_limit = 15


def sheets(out, caps, stats, sess, flags):
    """One sheet per piece (rows = sessions, columns = p1..p8) + sheets of the flagged photos."""
    flagged = defaultdict(list)
    for sev, f, chk, det in flags:
        flagged[f].append((sev, chk))
    idx = {r["file"]: i for i, r in enumerate(caps)}
    by_part = defaultdict(list)
    for k in sess:
        by_part[k[0]].append(k)
    blank = np.zeros((135, 240, 3), np.uint8)
    for pid, keys in sorted(by_part.items()):
        rows = []
        for k in sorted(keys, key=lambda k: (k[2], k[1])):
            lst = {int(r["position"]): r for r in sess[k]}
            sname = f"{k[0]}_s{k[1]:02d}_bg{k[2]}"
            note = (lst[min(lst)].get("notes") or "")[:22]
            lab = np.full((135, 200, 3), 30, np.uint8)
            for j, t in enumerate([f"s{k[1]:02d} bg{k[2]}", lst[min(lst)]["variant"], note]):
                cv2.putText(lab, t, (6, 30 + 34 * j), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
            if sname in flagged:
                cv2.rectangle(lab, (0, 0), (199, 134), (0, 0, 255), 4)
            tiles = [lab]
            for p in range(1, 9):
                r = lst.get(p)
                st = stats[idx[r["file"]]] if r else None
                t = st["sheet"].copy() if st and st["ok"] else blank.copy()
                if r and r["file"] in flagged:
                    col = (0, 0, 255) if any(s == "ERROR" for s, _ in flagged[r["file"]]) else (0, 200, 255)
                    cv2.rectangle(t, (0, 0), (239, 134), col, 5)
                cv2.putText(t, f"p{p}", (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                tiles.append(t)
            rows.append(np.hstack(tiles))
        T.imwrite(out / "sheets" / f"{pid}.jpg", np.vstack(rows))
    # flagged photos, 4 x 6 per page
    items = [(f, d) for f, d in flagged.items() if f in idx and stats[idx[f]]["ok"]]
    items.sort(key=lambda t: (not any(s == "ERROR" for s, _ in t[1]), t[0]))   # errors first
    if len(items) > 24 * 20:
        log(f"NOTE  {len(items)} flagged photos: only the first 480 (errors first) are drawn; all are in flags.csv")
        items = items[:480]
    for page in range(0, len(items), 24):
        tiles = []
        for f, d in items[page:page + 24]:
            t = cv2.resize(stats[idx[f]]["sheet"], (480, 270))
            cv2.rectangle(t, (0, 0), (479, 269), (0, 0, 255) if any(s == "ERROR" for s, _ in d) else (0, 200, 255), 5)
            cv2.putText(t, Path(f).stem, (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            cv2.putText(t, ", ".join(sorted({c for _, c in d})), (8, 258), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            tiles.append(t)
        while len(tiles) % 4:
            tiles.append(np.zeros((270, 480, 3), np.uint8))
        T.imwrite(out / f"flagged_{page // 24 + 1:02d}.jpg",
                  np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)]))


# ----------------------------------------------------------------------------- NO PIECE fix
def cmd_fix_np(args):
    """Rows whose notes say NO PIECE -> part_id NP, variant NP, piece none; files moved to raw/NP/."""
    data = Path(args.data)
    caps = read_csv(data / "captures.csv")
    fields = list(caps[0].keys())
    used = {(r["part_id"].strip(), int(r["session"]), r["background"].strip().upper())
            for r in caps if r["part_id"].strip() == "NP"}
    todo = [r for r in caps if is_np_note(r) and r["part_id"].strip() != "NP"]
    if not todo:
        log("No rows with a NO PIECE note left to fix.")
        return 0
    # new session numbers for NP (keep the order, avoid clashes)
    old_sess = sorted({(r["part_id"].strip(), int(r["session"]), r["background"].strip().upper()) for r in todo},
                      key=lambda k: min(r["timestamp"] for r in todo if (r["part_id"].strip(), int(r["session"]),
                                                                        r["background"].strip().upper()) == k))
    nxt = max([s for _, s, _ in used], default=0)
    new_num = {}
    for k in old_sess:
        nxt += 1
        new_num[k] = nxt
    moves = []
    for r in todo:
        k = (r["part_id"].strip(), int(r["session"]), r["background"].strip().upper())
        s = new_num[k]
        new_rel = f"raw/NP/NP_s{s:02d}_bg{k[2]}_p{int(r['position'])}.jpg"
        moves.append((r["file"], new_rel))
        r.update({"file": new_rel, "part_id": "NP", "piece": "none", "variant": "NP", "session": str(s),
                  "copy": "1", "split": "train"})
    log(f"{len(todo)} rows -> part NP ({len(new_num)} sessions):")
    for k, s in new_num.items():
        log(f"   {k[0]} s{k[1]:02d} bg{k[2]}  ->  NP s{s:02d} bg{k[2]}")
    if not args.apply:
        log("\nDry run - nothing changed. Add --apply to move the files and rewrite captures.csv "
            "(a backup captures.csv.bak is kept).")
        return 0
    (data / "raw" / "NP").mkdir(parents=True, exist_ok=True)
    shutil.copy(data / "captures.csv", data / "captures.csv.bak")
    for a, b in moves:
        src, dst = data / a, data / b
        if src.exists():
            if dst.exists():
                raise SystemExit(f"{dst} already exists - stopping, nothing overwritten")
            shutil.move(str(src), str(dst))
    with open(data / "captures.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(caps)
    log(f"Done: {len(moves)} photos moved to raw/NP, captures.csv rewritten (backup: captures.csv.bak)")
    return 0



# ----------------------------------------------------------------------------- corrections
def _load_caps(data):
    caps = read_csv(data / "captures.csv")
    return caps, list(caps[0].keys())


def _save_caps(data, caps, fields):
    bak = data / f"captures_{time.strftime('%Y%m%d_%H%M%S')}.bak.csv"
    n = 1
    while bak.exists():
        n += 1
        bak = data / f"captures_{time.strftime('%Y%m%d_%H%M%S')}_{n}.bak.csv"
    shutil.copy(data / "captures.csv", bak)
    with open(data / "captures.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(caps)
    log(f"captures.csv rewritten (backup: {bak.name})")


def _session_rows(caps, stem):
    m = re.match(r"^(?P<part>.+)_s(?P<s>\d+)_bg(?P<bg>[A-Za-z0-9]+)$", stem.strip())
    if not m:
        raise SystemExit(f"--session must look like B-OK-2_s03_bgP (got {stem})")
    key = (m["part"], int(m["s"]), m["bg"].upper())
    rows = [r for r in caps if (r["part_id"].strip(), int(r["session"]), r["background"].strip().upper()) == key]
    if not rows:
        raise SystemExit(f"no rows for session {stem} in captures.csv")
    return key, rows


def cmd_relabel(args):
    """Move one session to another piece / background / lighting: renames the photos AND updates captures.csv."""
    data = Path(args.data)
    caps, fields = _load_caps(data)
    parts = {r["part_id"].strip(): r for r in read_csv(data / "parts.csv") if r.get("part_id")}
    moves = []
    for stem in args.session:
        moves += _relabel_one(args, caps, parts, stem)
    return _apply_moves(args, data, caps, fields, moves)


def _relabel_one(args, caps, parts, stem):
    (part, sess, bg), rows = _session_rows(caps, stem)
    new_part = (args.part or part).strip()
    new_bg = (args.bg or bg).strip().upper()
    if new_part not in parts:
        raise SystemExit(f"{new_part} is not in parts.csv - add it there first")
    p = parts[new_part]
    new_sess = sess
    if new_part != part:                                       # next free session number of that piece
        new_sess = max([int(r["session"]) for r in caps if r["part_id"].strip() == new_part], default=0) + 1
    clash = [r for r in caps if (r["part_id"].strip(), int(r["session"]), r["background"].strip().upper())
             == (new_part, new_sess, new_bg) and r not in rows]
    if clash:
        raise SystemExit(f"{new_part}_s{new_sess:02d}_bg{new_bg} already exists")
    wc = str(p.get("wrong_colour", "0")).strip() in ("1", "yes", "true")
    variant = p["variant"].strip().upper()
    if wc and variant.endswith("-OK"):
        variant = variant[:2] + "WC"
    moves = []
    for r in sorted(rows, key=lambda r: int(r["position"])):
        new_rel = f"raw/{new_part}/{new_part}_s{new_sess:02d}_bg{new_bg}_p{int(r['position'])}.jpg"
        moves.append((r["file"].strip(), new_rel))
        notes = r.get("notes") or ""
        if args.light:
            notes = re.sub(r"\s*\|?\s*light (on|off)", "", notes, flags=re.I).strip(" |")
            notes = (notes + " | " if notes else "") + f"light {args.light}"
        r.update({"file": new_rel, "part_id": new_part, "piece": p.get("piece", r["piece"]).strip(),
                  "variant": variant, "session": str(new_sess), "background": new_bg,
                  "split": (p.get("split") or r.get("split")).strip(), "notes": notes})
        if "copy" in r and new_part != part:
            r["copy"] = new_part.rsplit("-", 1)[-1]
    log(f"{part}_s{sess:02d}_bg{bg}  ->  {new_part}_s{new_sess:02d}_bg{new_bg}"
        f"  (variant {variant}, split {rows[0]['split']}{', light ' + args.light if args.light else ''})")
    for a, b in moves:
        log(f"   {a}  ->  {b}")
    return moves


def cmd_drop(args):
    """Take a bad photo or a whole session out of the dataset (moved to dataset/excluded, never deleted)."""
    data = Path(args.data)
    caps, fields = _load_caps(data)
    if args.session:
        rows = [r for stem in args.session for r in _session_rows(caps, stem)[1]]
    else:
        f = args.file.strip().replace("\\", "/")
        rows = [r for r in caps if r["file"].strip() == f or Path(r["file"]).stem == Path(f).stem]
        if not rows:
            raise SystemExit(f"{args.file} is not in captures.csv")
    moves = [(r["file"].strip(), "excluded/" + r["file"].strip()) for r in rows]
    for a, b in moves:
        log(f"   {a}  ->  {b}")
    keep = [r for r in caps if r not in rows]
    if args.apply:
        with open(data / "excluded.csv", "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields + ["reason"])
            if f.tell() == 0:
                w.writeheader()
            for r in rows:
                w.writerow({**r, "reason": args.reason or ""})
    return _apply_moves(args, data, keep, fields, moves)


def _apply_moves(args, data, caps, fields, moves):
    if not args.apply:
        log("\nDry run - nothing changed. Add --apply to do it.")
        return 0
    for a, b in moves:
        src, dst = data / a, data / b
        if dst.exists() and src.resolve() != dst.resolve():
            raise SystemExit(f"{dst} already exists - stopping, nothing changed")
    tmp = []
    for a, b in moves:                                        # two steps, so swapping names cannot collide
        src = data / a
        if src.exists():
            t = src.with_name(src.name + ".moving")
            shutil.move(str(src), str(t))
            tmp.append((t, data / b))
        else:
            log(f"WARN  {a} not found on disk (CSV updated anyway)")
    for t, dst in tmp:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(t), str(dst))
    _save_caps(data, caps, fields)
    log(f"Done: {len(tmp)} photos moved. Run 'check' again.")
    return 0


def cmd_open(args):
    """Open the validation folder (Windows Explorer / default viewer)."""
    import os
    import subprocess
    target = Path(args.data) / "validation" / ("sheets" if args.what == "sheets" else "")
    if args.what not in ("sheets", "folder"):
        target = Path(args.data) / "validation" / "sheets" / f"{args.what}.jpg"
    if not target.exists():
        raise SystemExit(f"{target} not found - run 'check' first")
    if sys.platform == "win32":
        os.startfile(str(target))
    else:
        subprocess.run(["xdg-open" if sys.platform != "darwin" else "open", str(target)])
    return 0


def cmd_adopt(args):
    """Photos in raw/ that captures.csv does not list -> new rows built from the file name + parts.csv.
    Notes / split are copied from the rest of the same session when it exists; camera settings = the
    (locked) values every other photo has; timestamp = the file's modification time."""
    data = Path(args.data)
    caps, fields = _load_caps(data)
    parts = {r["part_id"].strip(): r for r in read_csv(data / "parts.csv") if r.get("part_id")}
    listed = {(data / r["file"].strip()).resolve() for r in caps}
    common = {k: Counter((r.get(k) or "").strip() for r in caps).most_common(1)[0][0]
              for k in ("exposure", "focus", "white_balance", "gain") if k in fields}
    same_sess = defaultdict(list)
    for r in caps:
        same_sess[(r["part_id"].strip(), int(r["session"]), r["background"].strip().upper())].append(r)
    new, skipped = [], []
    for f in sorted((data / "raw").rglob("*.jpg")):
        if f.resolve() in listed:
            continue
        m = NAME_RE.match(f.stem)
        if not m:
            skipped.append((f, "name is not <part>_sNN_bgX_pN"))
            continue
        pid, sess, bg, pos = m["part"], int(m["s"]), m["bg"].upper(), int(m["p"])
        p = parts.get(pid)
        if p is None:
            skipped.append((f, f"{pid} is not in parts.csv"))
            continue
        if f.parent.name != pid:
            skipped.append((f, f"in folder {f.parent.name}, name says {pid}"))
            continue
        if any(int(r["position"]) == pos for r in same_sess[(pid, sess, bg)]):
            skipped.append((f, "that position is already in captures.csv"))
            continue
        variant = p["variant"].strip().upper()
        if str(p.get("wrong_colour", "0")).strip() in ("1", "yes", "true") and variant.endswith("-OK"):
            variant = variant[:2] + "WC"
        sib = same_sess[(pid, sess, bg)]
        row = {k: "" for k in fields}
        row.update(common)
        row.update({"file": f.relative_to(data).as_posix(), "part_id": pid, "piece": p.get("piece", "").strip(),
                    "variant": variant, "copy": pid.rsplit("-", 1)[-1] if pid != "NP" else "1",
                    "session": str(sess), "background": bg, "position": str(pos),
                    "split": (p.get("split") or "train").strip(),
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime)),
                    "notes": (sib[0].get("notes") or "") if sib else "adopted"})
        new.append(row)
    by = Counter(f"{r['part_id']}_s{int(r['session']):02d}_bg{r['background']}" for r in new)
    log(f"{len(new)} photos to add ({len(by)} sessions):")
    for k, n in sorted(by.items()):
        log(f"   {k}: {n} photo(s)")
    for f, why in skipped:
        log(f"   SKIP {f.relative_to(data)}: {why}")
    if not new:
        return 0
    if not args.apply:
        log("\nDry run - nothing changed. Add --apply to add these rows to captures.csv.")
        return 0
    caps += new
    caps.sort(key=lambda r: (r["part_id"], int(r["session"]), r["background"], int(r["position"])))
    _save_caps(data, caps, fields)
    log(f"Added {len(new)} rows. New sessions have the note 'adopted': set the lighting with "
        f"'relabel --light on|off' if you know it, then run 'check'.")
    return 0

def main():
    global args_limit
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "fix-np", "relabel", "drop", "open", "adopt"])
    ap.add_argument("what", nargs="?", default="sheets", help="open: sheets | folder | <part id, e.g. B-OK-2>")
    ap.add_argument("--session", nargs="+", help="relabel/drop: one or more, e.g. B-OK-2_s03_bgP B-OK-2_s04_bgP")
    ap.add_argument("--file", help="drop: one photo, e.g. raw/B-OK-2/B-OK-2_s03_bgP_p4.jpg")
    ap.add_argument("--part", help="relabel: the piece it really is (must be in parts.csv)")
    ap.add_argument("--bg", help="relabel: the background it really is (C, P, B, G, X)")
    ap.add_argument("--light", choices=["on", "off"], help="relabel: the lighting it really is")
    ap.add_argument("--reason", help="drop: written to excluded.csv")
    ap.add_argument("--data", default="dataset")
    ap.add_argument("--deploy", help="also cross-check every session with this classifier")
    ap.add_argument("--csv-only", action="store_true", help="only the CSV checks (no photos read)")
    ap.add_argument("--apply", action="store_true", help="fix-np: really do it")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--dark", type=float, default=80, help="plate brightness below which a session counts as unlit")
    ap.add_argument("--same-view", type=float, default=0.08, help="consecutive positions closer than this = plate did not turn")
    ap.add_argument("--limit", type=int, default=15, help="examples per check in report.txt")
    args = ap.parse_args()
    args_limit = args.limit
    if args.cmd == "drop" and not (args.session or args.file):
        raise SystemExit("drop needs --session or --file")
    if args.cmd == "relabel" and not (args.session and (args.part or args.bg or args.light)):
        raise SystemExit("relabel needs --session and at least one of --part / --bg / --light")
    code = {"check": cmd_check, "fix-np": cmd_fix_np, "relabel": cmd_relabel, "drop": cmd_drop,
            "open": cmd_open, "adopt": cmd_adopt}[args.cmd](args)
    sys.exit(code)


if __name__ == "__main__":
    main()
