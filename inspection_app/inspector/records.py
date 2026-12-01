"""
Everything that gets written to disk:

data/
  inspections.csv                       one row per finished inspection (opens in Excel)
  review_labels.csv                     every operator decision = labelled data for retraining
  counter.txt                           next inspection number (survives restarts)
  logs/YYYY-MM-DD.log                   event log + turntable / light serial traffic
  reports/                              exported session reports
  inspections/YYYY-MM-DD/000123_143502/
      view_1_000deg.jpg ... view_8_315deg.jpg   raw photos
      box_ratings.json                          operator's rating of the label boxes (if rated)
      result.json                               full AI output + final decision
"""

import csv
import json
import threading
from datetime import datetime
from pathlib import Path


CSV_COLS = ["id", "timestamp", "attempt", "final_type", "final_result", "decision_by", "ai_verdict",
            "ai_suggestion", "ai_variant", "ai_variant_conf", "ai_variant_desc", "ai_type", "ai_type_conf",
            "ai_defect_score", "ai_defect_type",
            "operator_agrees_with_ai", "flagged_views", "cycle_s", "ai_ms", "plc", "model", "folder"]
LABEL_COLS = ["id", "timestamp", "folder", "ai_type", "ai_suggestion", "ai_defect_score",
              "operator_type", "operator_result", "agrees"]


class Records:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.counter_file = self.root / "counter.txt"

    def next_id(self):
        with self._lock:
            try:
                n = int(self.counter_file.read_text().strip())
            except Exception:
                n = 1
            try:
                self.counter_file.write_text(str(n + 1))
            except Exception:
                pass
            return n

    def folder_for(self, insp_id):
        now = datetime.now()
        return self.root / "inspections" / now.strftime("%Y-%m-%d") / f"{insp_id:06d}_{now:%H%M%S}"

    @staticmethod
    def view_name(idx, step_deg):
        return f"view_{idx + 1}_{(idx * step_deg) % 360:03d}deg.jpg"

    @staticmethod
    def save_box_ratings(folder: Path, doc):
        """<inspection folder>/box_ratings.json: the operator's verdict on every label box (for the report)."""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "box_ratings.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _append(self, name, cols, row):
        path = self.root / name
        if path.exists():                       # columns changed in an update -> keep the old file aside
            try:
                with open(path, encoding="utf-8") as f:
                    head = f.readline().strip().split(",")
                if head != cols:
                    path.rename(path.with_name(f"{path.stem}_old_{datetime.now():%Y%m%d_%H%M%S}{path.suffix}"))
            except Exception:
                pass
        new = not path.exists()
        with self._lock, open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)

    def finish(self, insp, ai_type_names, model=""):
        """Write result.json + CSV rows. Returns error text or ''."""
        r = insp.result
        tname = ai_type_names[insp.final_type] if insp.final_type is not None else ""
        try:
            insp.folder.mkdir(parents=True, exist_ok=True)
            doc = {
                "id": insp.id,
                "started": insp.started_wall,
                "finished": datetime.now().isoformat(timespec="seconds"),
                "final": {"type": tname, "type_code": getattr(insp, "plc_type_code", None) or ((insp.final_type + 1) if insp.final_type is not None else 0),
                          "result": insp.final_result, "decided_by": insp.source},
                "operator_agrees_with_ai": insp.agrees,
                "light_at_capture": getattr(insp, "light_at_capture", None),
                "plc": insp.plc_note,
                "ai": r.summary() if r else None,
            }
            (insp.folder / "result.json").write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")
            row = {
                "id": insp.id, "timestamp": insp.started_wall, "attempt": getattr(insp, "attempt", 1),
                "ai_variant": r.variant if r else "", "ai_variant_conf": f"{r.variant_conf:.3f}" if r and r.top else "",
                "ai_variant_desc": r.variant_desc if r else "",
                "final_type": tname, "final_result": insp.final_result,
                "decision_by": insp.source,
                "ai_verdict": r.verdict if r else "", "ai_suggestion": r.suggestion if r else "",
                "ai_type": r.type_name if r else "", "ai_type_conf": f"{r.type_conf:.3f}" if r else "",
                "ai_defect_score": f"{r.defect_score:.3f}" if r else "",
                "ai_defect_type": (r.defect_name or "") if r else "",
                "operator_agrees_with_ai": "" if insp.agrees is None else int(insp.agrees),
                "flagged_views": " ".join(str(i + 1) for i in (r.flagged if r else [])),
                "cycle_s": f"{insp.cycle_s:.1f}" if insp.cycle_s else "",
                "ai_ms": f"{r.timings.get('total_ms', 0):.0f}" if r else "",
                "plc": insp.plc_note, "model": model, "folder": str(insp.folder),
            }
            self._append("inspections.csv", CSV_COLS, row)
            if insp.source == "OPERATOR":
                self._append("review_labels.csv", LABEL_COLS, {
                    "id": insp.id, "timestamp": insp.started_wall, "folder": str(insp.folder),
                    "ai_type": r.type_name if r else "", "ai_suggestion": r.suggestion if r else "",
                    "ai_defect_score": f"{r.defect_score:.3f}" if r else "",
                    "operator_type": tname, "operator_result": insp.final_result,
                    "agrees": "" if insp.agrees is None else int(insp.agrees)})
            return ""
        except Exception as e:
            return str(e)
