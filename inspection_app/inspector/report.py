"""
Session report: one self-contained HTML file (logo and title font embedded), printable to PDF from any
browser and openable in Word. Written to <data>/reports/session_<start>_report.html; exporting again
during the same session overwrites it.
"""

import base64
import html
from collections import Counter
from datetime import datetime

from . import config as C
from .ui import brand

E = html.escape


def _b64(path):
    try:
        return base64.b64encode(path.read_bytes()).decode("ascii")
    except Exception:
        return ""


def _pct(a, b):
    return f"{a / b:.0%}" if b else "-"


def _conf(v):
    return f"{v:.0%}" if isinstance(v, (int, float)) else "-"


def _table(headers, rows, cls=""):
    if not rows:
        return '<p class="muted">None.</p>'
    h = "".join(f"<th>{E(str(x))}</th>" for x in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{h}</tr></thead><tbody>{body}</tbody></table>'


def _badge(result):
    if result == "PASS":
        return '<span class="b ok">PASS</span>'
    if result == "REJECT":
        return '<span class="b err">REJECT</span>'
    return f'<span class="b off">{E(result or "-")}</span>'


def _box_section(app):
    """Label boxes rated by the operator ("Include in report"): how good the labelling model's boxes are."""
    from .ui.app import BOX_REASONS
    insp = [d for d in app.box_eval.values() if d["boxes"]]
    boxes = [b for d in insp for b in d["boxes"]]
    rated = [b for b in boxes if b["rating"]]
    if not boxes:
        return '<p class="muted">No label boxes were rated in this session (LABELS on + "Include in report").</p>'
    good = [b for b in rated if b["rating"] == "good"]
    wrong = [b for b in rated if b["rating"] != "good"]
    head = (f"<p>{len(insp)} inspection(s), {len(boxes)} box(es) drawn, <b>{len(rated)} rated</b>"
            f" ({len(boxes) - len(rated)} left unrated). <b>Box precision {_pct(len(good), len(rated))}</b>"
            f" &middot; {len(good)} good, {len(wrong)} wrong.</p>")
    reasons = [[E(r), sum(1 for b in wrong if b["rating"] == r), _pct(sum(1 for b in wrong if b["rating"] == r), len(rated))]
               for r in BOX_REASONS]

    def avg(sel):
        c = [b["conf"] for b in sel if b["conf"] is not None]
        return f"{sum(c) / len(c):.0%}" if c else "-"
    by_label = []
    for lab in sorted({b["label"] for b in rated}):
        sel = [b for b in rated if b["label"] == lab]
        g = [b for b in sel if b["rating"] == "good"]
        by_label.append([E(lab), len(sel), len(g), len(sel) - len(g), _pct(len(g), len(sel)), avg(g),
                         avg([b for b in sel if b["rating"] != "good"])])
    bands = []
    for lo, hi in ((0.25, 0.75), (0.75, 0.85), (0.85, 0.95), (0.95, 1.01)):
        sel = [b for b in rated if b["conf"] is not None and lo <= b["conf"] < hi]
        if sel:
            g = sum(1 for b in sel if b["rating"] == "good")
            bands.append([f"{lo:.0%} - {min(hi, 1):.0%}", len(sel), g, _pct(g, len(sel))])
    per = [[d["id"], d["time"], E(d["variant"]), f"{d['min_conf']:.0%}", len(d["boxes"]),
            sum(1 for b in d["boxes"] if b["rating"] == "good"),
            E(", ".join(f"view {b['view']} {b['label']}: {b['rating']}" for b in d["boxes"] if b["rating"] not in (None, "good")))
            or "-"] for d in insp]
    return (head + "<h3>Why boxes were wrong</h3>" + _table(["Reason", "Boxes", "Share of rated"], reasons)
            + "<h3>By label</h3>" + _table(["Label", "Rated", "Good", "Wrong", "Precision", "Avg conf. good",
                                             "Avg conf. wrong"], by_label)
            + "<h3>By confidence</h3>" + _table(["Box confidence", "Rated", "Good", "Precision"], bands)
            + "<h3>Rated inspections</h3>" + _table(["#", "Time", "Variant", "Shown from", "Boxes", "Good",
                                                       "Wrong boxes"], per))


def build_report(app):
    cfg, s, now = app.cfg, app.stats, datetime.now()
    rows = app.session_rows
    done = [r for r in rows if r["status"] == "done"]
    n = s["total"]
    pipe = app.ai.pipe
    mode = {"normal": "INSPECTOR (production)", "demo": "DEMO (real hardware, no PLC)",
            "sim": "SIMULATOR (no hardware)"}[cfg.mode]
    dur = now - app.session_start
    hours, rem = divmod(int(dur.total_seconds()), 3600)
    piece_min = float(cfg["ai"]["piece_min"])
    u = float(cfg["ai"]["uncertain_below"])

    # ---------------------------------------------------------------- noteworthy observations
    notes = []
    if n == 0:
        notes.append("No piece completed a full cycle in this session.")
    else:
        notes.append(f"{n} piece(s) completed: {s['passed']} passed and {s['rejected']} rejected "
                     f"(yield {_pct(s['passed'], n)}).")
    if s["reviews"]:
        notes.append(f"{s['reviews']} piece(s) ({_pct(s['reviews'], n)}) needed an operator check because the AI "
                     f"was below {piece_min:.0%} piece-type confidence or the photos were unreliable.")
    if s["agree_n"]:
        notes.append(f"In operator checks the AI's best guess matched the operator's piece type in "
                     f"{s['agree_type']}/{s['agree_n']} and good/defective in {s['agree_result']}/{s['agree_n']} case(s).")
        overrides = [r for r in done if r["source"] == "OPERATOR" and r["agrees_type"] is False]
        if overrides:
            pairs = Counter(f"AI {r['ai_type']} -> operator {r['final_type']}" for r in overrides)
            notes.append("Piece-type corrections by the operator: " +
                         ", ".join(f"{k} ({v}x)" for k, v in pairs.most_common()) + ".")
    if s.get("empty"):
        notes.append(f"{s['empty']} time(s) the operator confirmed an EMPTY plate (not counted as pieces)"
                     + (f"; {s['empty_not_ai']} of them although the AI saw a piece" if s.get("empty_not_ai") else "")
                     + ". Check that the cobot really failed to place a piece in those cycles.")
    if s.get("empty_ai_overruled"):
        notes.append(f"{s['empty_ai_overruled']} time(s) the AI thought the plate was EMPTY but the operator found a "
                     "piece on it. Without the operator check the cobot would have loaded a second piece on top - "
                     "send these photos to the model developer.")
    if s["low_conf"]:
        notes.append(f"{s['low_conf']} result(s) had low defect-type confidence (below {u:.0%}); "
                     "they were accepted automatically as configured.")
    wrong_col = [r for r in done if r.get("colour_wrong")]
    if wrong_col:
        notes.append(f"{len(wrong_col)} piece(s) rejected for WRONG COLOUR (always a defect): " +
                     ", ".join(f"#{r['id']} {E(r['final_type'] or r['ai_type'])}" for r in wrong_col[:20]) + ".")
    defects = Counter((r["variant"], r["variant_desc"]) for r in done if r["final_result"] == "REJECT" and r["variant"])
    if defects:
        (code, desc), cnt = defects.most_common(1)[0]
        notes.append(f"Most frequent defect: {code} ({desc}), {cnt} time(s).")
    for key, text in (("incomplete", "capture(s) were incomplete or failed (camera / AI / turntable) and were not reported"),
                      ("interrupted", "cycle(s) were interrupted (STOP, fault, abort or turntable movement)"),
                      ("reinspected", "re-inspection(s) were requested"),
                      ("faults", "turntable FAULT(s) were reported by the ESP32"),
                      ("stops", "STOP command(s) were given")):
        if s[key]:
            notes.append(f"{s[key]} {text}.")
    if pipe is not None and pipe.colour_cfg and not pipe.colour_active:
        notes.append("The wrong-colour check was NOT active during this session (colour_features() from train_v2.py "
                     "is missing), so wrong-colour pieces with a correct shape could pass.")
    if cfg.mode != "normal":
        notes.append(f"Session run in {mode} mode - results are for testing, not production decisions.")
    errs = [e for e in app.session_events if e[1] == "error"]
    if errs:
        common = Counter(e[2] for e in errs).most_common(3)
        notes.append(f"{len(errs)} error message(s) were logged; most frequent: " +
                     "; ".join(f"“{E(m[:90])}” ({c}x)" for m, c in common) + ".")
    ai_ms = (s["ai"] / n) if n else None
    if ai_ms and ai_ms > 1500:
        notes.append(f"Average AI time was {ai_ms:.0f} ms per inspection - slower than expected for this CPU.")

    # ---------------------------------------------------------------- tables
    by_type = []
    for t in app.types:
        sel = [r for r in done if r["final_type"] == t]
        p = sum(1 for r in sel if r["final_result"] == "PASS")
        if sel:
            by_type.append([E(t), len(sel), p, len(sel) - p, _pct(p, len(sel))])
    defect_rows = [[E(c), E(d), k] for (c, d), k in defects.most_common()]
    checks = [r for r in done if r["source"] == "OPERATOR"]
    check_rows = [[r["id"], r["time"], f"{E(r['ai_type'])} {_conf(r['ai_type_conf'])}",
                   f"{E(r['variant'])} {_conf(r['variant_conf'])}", E(r["suggestion"]),
                   f"{E(r['final_type'])} {_badge(r['final_result'])}",
                   ("yes" if r["agrees_type"] else "<b>no</b>") + " / " + ("yes" if r["agrees_result"] else "<b>no</b>"),
                   E("; ".join(r["reasons"]))] for r in checks]
    all_rows = [[r["id"], r["time"], E(r["status"]) + (f" (attempt {r['attempt']})" if r["attempt"] > 1 else ""),
                 E(r["final_type"] or r["ai_type"]), _badge(r["final_result"]) if r["final_result"] else "-",
                 E(r["variant"]) + (f" &middot; {E(r['variant_desc'])}" if r["variant_desc"] else ""),
                 f"{_conf(r['ai_type_conf'])} / {_conf(r['variant_conf'])}",
                 {"OPERATOR": "operator", "AI": "AI"}.get(r["source"], E(r["source"])),
                 f"{r['cycle_s']:.1f}" if r["cycle_s"] else "-", E(r["note"])] for r in rows]
    ev_rows = [[t, f'<span class="b {"err" if lvl == "error" else "warn"}">{lvl.upper()}</span>', E(m)]
               for t, lvl, m in app.session_events[-150:]]

    # ---------------------------------------------------------------- settings
    lock = getattr(app.cam, "lock_report", {}) or {}
    cam_set = ", ".join(f"{k} {g:g}" + ("" if abs(w - g) < 0.01 else f" (wanted {w:g})") for k, (w, g) in lock.items()) \
        or "not applied (simulated camera or camera not opened)"
    run, fps, age, res = app.cam.stats() if app.cam else (False, 0, None, None)
    settings = [
        ["Program", f"{C.APP_NAME} v{C.VERSION}"],
        ["Mode", mode],
        ["AI model", E(f"{pipe.name} - {pipe.model_path.name}") if pipe else E(", ".join(t for _, t in app.ai.status))],
        ["Decision limits", f"operator check below {piece_min:.0%} piece-type confidence; "
                            f"low defect-type confidence below {u:.0%} (reported only)"],
        ["Colour check", "active" if pipe and pipe.colour_active else "not active"],
        ["Empty plate", ("model class " + ", ".join(pipe.none_classes) + " - always confirmed by the operator")
                        if pipe and pipe.none_classes else "not in this model (operator can still choose NO PIECE)"],
        ["Labelling model", (E(app.ai.labeler.path.name) + f" - information only, LABELS toggle, only the predicted "
                             f"variant at >= {app.labels_min_conf():.0%}") if app.ai.labeler else "none"],
        ["Crop region", E(str(pipe.roi)) if pipe else "-"],
        ["Camera", (f"{res[0]}x{res[1]}" if res else "not delivering images") + f" &middot; settings: {E(cam_set)}"],
        ["Turntable (ESP32)", E(app.esp.port) if app.esp else "not connected at export time"],
        ["PLC", E(app.plc.describe()) if not app.plc_off else "none - operator input (no Modbus)"],
        ["Data folder", E(str(app.records.root))],
    ]

    # ---------------------------------------------------------------- page
    logo = _b64(brand.BRAND_DIR / "eri_logo_blue.png")
    font = _b64(brand.FONT_DIR / "BebasNeue-Regular.ttf")
    kpis = [("Inspected", n, ""), ("Passed", s["passed"], f"yield {_pct(s['passed'], n)}"),
            ("Rejected", s["rejected"], _pct(s["rejected"], n)),
            ("Operator checks", s["reviews"], f"{_pct(s['reviews'], n)} of pieces"),
            ("AI / operator agreement", _pct(s["agree"], s["agree_n"]) if s["agree_n"] else "-",
             f"type {s['agree_type']}/{s['agree_n']} · good/defect {s['agree_result']}/{s['agree_n']}" if s["agree_n"] else "no checks"),
            ("Avg cycle", f"{s['cycle'] / n:.1f} s" if n else "-", "start to piece out"),
            ("Avg AI time", f"{ai_ms:.0f} ms" if ai_ms else "-", "per inspection, CPU")]
    kpi_html = "".join(f'<div class="kpi"><div class="kt">{E(t)}</div><div class="kv">{E(str(v))}</div>'
                       f'<div class="ks">{E(sub)}</div></div>' for t, v, sub in kpis)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Session report - {E(cfg['station_name'])} - {app.session_start:%Y-%m-%d %H:%M}</title>
<style>
@font-face {{ font-family: 'Bebas Neue'; src: url(data:font/ttf;base64,{font}) format('truetype'); }}
:root {{ --navy:{brand.DOWNRIVER}; --blue:{brand.UKRAINE_BLUE}; --ok:#178a45; --err:#c0262a; --warn:#b97300; }}
* {{ box-sizing: border-box; }}
body {{ font-family: Tahoma, Verdana, sans-serif; color: #1b2433; margin: 0; background: #fff; font-size: 13px; }}
header {{ background: var(--navy); color: #fff; padding: 22px 36px; display: flex; align-items: center; gap: 26px;
         border-bottom: 5px solid var(--blue); }}
header img {{ height: 54px; background: #fff; padding: 8px 12px; border-radius: 6px; }}
h1, h2, .kv, .kt, th, .b {{ font-family: 'Bebas Neue', Tahoma, sans-serif; font-weight: normal; letter-spacing: .5px; }}
h1 {{ font-size: 36px; margin: 0; }}
header p {{ margin: 4px 0 0; color: #c9d4ea; }}
main {{ padding: 18px 36px 40px; max-width: 1200px; }}
h2 {{ font-size: 24px; color: var(--navy); margin: 26px 0 4px; }}
h2::after {{ content: ""; display: block; width: 34px; height: 3px; background: var(--blue); margin-top: 3px; }}
h3 {{ font-size: 14px; color: var(--navy); margin: 14px 0 0; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; margin-top: 12px; }}
.kpi {{ border: 1px solid #d6deec; border-top: 4px solid var(--blue); padding: 8px 12px; border-radius: 4px; }}
.kt {{ font-size: 15px; color: #5a6a86; }} .kv {{ font-size: 34px; color: var(--navy); line-height: 1.1; }}
.ks {{ font-size: 11px; color: #7d8aa3; }}
ul.notes li {{ margin: 5px 0; }}
table {{ border-collapse: collapse; width: 100%; margin-top: 8px; }}
th {{ background: var(--navy); color: #fff; font-size: 15px; text-align: left; padding: 6px 8px; }}
td {{ border-bottom: 1px solid #e3e8f2; padding: 5px 8px; vertical-align: top; }}
tbody tr:nth-child(even) td {{ background: #f5f8fd; }}
.b {{ display: inline-block; padding: 1px 7px; border-radius: 3px; color: #fff; font-size: 14px; }}
.ok {{ background: var(--ok); }} .err {{ background: var(--err); }} .warn {{ background: var(--warn); }} .off {{ background: #7d8aa3; }}
.muted {{ color: #7d8aa3; }}
footer {{ color: #7d8aa3; font-size: 11px; padding: 0 36px 30px; }}
@media print {{ header {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }} th, .b, .kpi {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }} }}
</style></head><body>
<header>{f'<img src="data:image/png;base64,{logo}" alt="ERI">' if logo else ''}
<div><h1>AI Vision Inspector &middot; Session report</h1>
<p>{E(cfg['station_name'])} &middot; {E(cfg['line_name'])} &middot; {E(mode)}</p>
<p>Session {app.session_start:%Y-%m-%d %H:%M:%S} &rarr; {now:%H:%M:%S} ({hours} h {rem // 60} min)
 &middot; report generated {now:%Y-%m-%d %H:%M:%S}</p></div></header>
<main>
<h2>Summary</h2><div class="kpis">{kpi_html}</div>
<h2>Noteworthy</h2><ul class="notes">{''.join(f'<li>{x}</li>' for x in notes)}</ul>
<h2>Results by piece type</h2>{_table(['Piece type', 'Inspected', 'Passed', 'Rejected', 'Yield'], by_type)}
<h2>Defects found</h2>{_table(['Variant', 'Description', 'Count'], defect_rows)}
<h2>Label boxes (labelling model quality)</h2>{_box_section(app)}
<h2>Operator checks</h2>{_table(['#', 'Time', 'AI piece type', 'AI variant', 'AI suggested', 'Operator decided',
                                    'Agrees (type / result)', 'Why the check'], check_rows)}
<h2>All inspections</h2>{_table(['#', 'Time', 'Status', 'Piece', 'Result', 'Variant', 'Conf. type / variant', 'Decided by',
                                    'Cycle s', 'Note'], all_rows)}
<h2>Warnings and errors</h2>{_table(['Time', 'Level', 'Message'], ev_rows)}
<h2>Settings during the session</h2>{_table(['Item', 'Value'], settings)}
</main>
<footer>ERI &mdash; Laboratorio de Electr&oacute;nica y Rob&oacute;tica Industrial &middot; Universidad Galileo.
Photos and per-piece details: data folder above (inspections.csv, inspections/&lt;date&gt;/).</footer>
</body></html>"""
