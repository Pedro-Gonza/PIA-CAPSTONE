"""
AI inspection on the CPU with ONNX Runtime. One model, used exactly as models/pipeline.json describes:

  crop roi_xywh from the full 1920x1080 frame -> resize (INTER_AREA) to the input size -> RGB -> /255
  -> (x - mean) / std -> all 8 views as ONE batch -> softmax per view -> mean over the 8 views.

Piece type = the piece whose variants have the highest summed probability (it sets the cobot's pick
height); variant = the best class within that piece type. Wrong colour (pipeline.json colour_check,
computed with the model developer's own models/train_v2.py) makes the piece DEFECTIVE, full stop.

The labelling model (models/boxes_v2.onnx) only draws boxes for the operator; it never decides.
"""

import time
from dataclasses import dataclass, field

import cv2
import numpy as np

try:
    import onnxruntime as ort
    ORT_ERROR = None
except Exception as _e:          # pragma: no cover
    ort = None
    ORT_ERROR = str(_e)

MODELS = "models"
PIPELINE = "pipeline.json"          # names inspection.onnx
LABEL_MODEL = "boxes_v2.onnx"


def crop_roi(img, roi):
    """roi = [x, y, w, h] in pixels (pipeline.json roi_xywh)."""
    if not roi:
        return img
    h, w = img.shape[:2]
    x, y, rw, rh = (int(v) for v in roi)
    return img[max(0, y):min(h, y + rh), max(0, x):min(w, x + rw)]


def frame_quality(frames):
    """Cheap sanity checks on the 8 photos: dark / overexposed / frozen camera."""
    warn = []
    small = [cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (64, 36)) for f in frames]
    for i, s in enumerate(small):
        m = float(s.mean())
        if m < 15:
            warn.append(f"view {i + 1} is almost black")
        elif m > 245:
            warn.append(f"view {i + 1} is overexposed")
    for i in range(1, len(small)):
        if np.abs(small[i].astype(np.int16) - small[i - 1].astype(np.int16)).mean() < 0.3:
            warn.append(f"views {i} and {i + 1} are identical (frozen camera or table not turning?)")
            break
    return warn


@dataclass
class Result:
    type_idx: int = 0
    type_name: str = ""
    type_conf: float = 0.0
    type_probs: list = field(default_factory=list)            # per piece type, 8-view mean
    view_defect: list = field(default_factory=list)           # probability of "some defect" per view
    defect_score: float = 0.0
    defect_name: str = ""
    flagged: list = field(default_factory=list)               # views worth showing the operator
    verdict: str = "REVIEW"                                   # PASS | REJECT | REVIEW
    suggestion: str = "PASS"                                  # AI's best guess when REVIEW
    reasons: list = field(default_factory=list)
    quality: list = field(default_factory=list)
    timings: dict = field(default_factory=dict)
    piece_check: bool = False                                 # piece type below piece_min -> operator decides
    piece_min: float = 0.0
    colour: object = None                                     # (score, limit, wrong, not_measured) or None
    colour_wrong: bool = False                                # wrong colour -> DEFECT, result locked to REJECT
    colour_ignored: bool = False                              # colour check fired on a shape defect: ignored
    variant: str = ""                                         # class code, e.g. "M-NS"
    variant_desc: str = ""
    variant_flags: list = field(default_factory=list)         # ["missing"], ["fused"], ["shape"], ["wrong_colour"]
    view_variant: list = field(default_factory=list)          # (code, prob) per view
    top: list = field(default_factory=list)                   # [(code, prob)] best 3, 8-view mean
    variant_conf: float = 0.0
    uncertain: bool = False
    empty: bool = False                                       # the AI thinks the plate is EMPTY ("NP")
    empty_prob: float = 0.0
    notes: list = field(default_factory=list)

    def summary(self):
        return dict(self.__dict__)


PIECE_ORDER = ["top", "middle", "base"]                     # screen order; PLC codes in plc.PIECE_CODES
PIECE_NAMES = {"top": "Top", "middle": "Middle", "base": "Base"}


class BoxModel:
    """Labelling model (models/boxes_v2.onnx), YOLO-style output [1, 4 + classes, N]. Class names from the file.
    preprocess: crop roi_xywh -> letterbox imgsz x imgsz (keep aspect, pad 114, centred) -> RGB -> /255 -> NCHW."""

    def __init__(self, path, roi, threads=4):
        if not path.exists():
            raise FileNotFoundError(f"{path} not found")
        self.path, self.roi = path, [int(v) for v in roi]
        so = ort.SessionOptions()
        so.intra_op_num_threads = int(threads)
        self.sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        import ast
        names = ast.literal_eval(self.sess.get_modelmeta().custom_metadata_map["names"])   # {0: 'B-OK', ...}
        self.classes = [names[k] for k in sorted(names)]
        self.imgsz = int(inp.shape[2]) if isinstance(inp.shape[2], int) else 640
        # detect down to a low floor; what is SHOWN is filtered afterwards by labels.min_conf (the slider)
        self.conf = 0.10
        self.iou = 0.5

    def detect(self, frame):
        """-> [(x1, y1, x2, y2, label, score)] in FULL-frame pixels, best first."""
        x0, y0, w, h = self.roi
        crop = frame[y0:y0 + h, x0:x0 + w]
        h, w = crop.shape[:2]
        s = self.imgsz
        r = min(s / w, s / h)
        nw, nh = int(round(w * r)), int(round(h * r))
        img = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_LINEAR)
        dw, dh = (s - nw) / 2, (s - nh) / 2
        top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
        left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
        img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114))
        x = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255.0
        out = self.sess.run(None, {self.input_name: np.ascontiguousarray(x)})[0][0].T      # [N, 4 + classes]
        scores = out[:, 4:4 + len(self.classes)]
        cls = scores.argmax(1)
        sc = scores[np.arange(len(cls)), cls]
        keep = sc >= self.conf
        if not keep.any():
            return []
        b, cls, sc = out[keep, :4], cls[keep], sc[keep]
        xywh = np.stack([b[:, 0] - b[:, 2] / 2, b[:, 1] - b[:, 3] / 2, b[:, 2], b[:, 3]], 1)
        shifted = xywh.copy()
        shifted[:, :2] += cls[:, None] * 4096.0                     # per-class NMS in one call
        idx = cv2.dnn.NMSBoxes(shifted.tolist(), sc.tolist(), self.conf, self.iou)
        res = []
        for k in np.array(idx).reshape(-1):
            bx, by, bw, bh = xywh[k]
            x1 = float(np.clip((bx - left) / r, 0, w)) + x0
            y1 = float(np.clip((by - top) / r, 0, h)) + y0
            x2 = float(np.clip((bx + bw - left) / r, 0, w)) + x0
            y2 = float(np.clip((by + bh - top) / r, 0, h)) + y0
            res.append((int(x1), int(y1), int(x2), int(y2), self.classes[int(cls[k])], float(sc[k])))
        return sorted(res, key=lambda t: -t[5])


def draw_labels(img, boxes, roi, highlight=None, width=None, numbered=False):
    """Draw labelling-model boxes (full-frame coords) onto the crop `img` taken with `roi` (None = full frame).
    width: resize to this width FIRST, so lines and text are sized for how the picture is shown.
    numbered: prefix each label with its number (matches the rating rows of the enlarged view)."""
    ox, oy = (int(roi[0]), int(roi[1])) if roi else (0, 0)
    k = 1.0
    if width and width < img.shape[1]:
        k = width / img.shape[1]
        out = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    else:
        out = img.copy()
    W = out.shape[1]
    th = max(2, W // 260)
    for n, (x1, y1, x2, y2, label, score) in enumerate(boxes):
        hit = (highlight is not None and label == highlight) or score is None      # None = wrong-colour box
        col = (42, 38, 192) if hit else (198, 81, 0)                  # BGR: red for the inspection's defect, ERI blue
        p1 = (int((x1 - ox) * k), int((y1 - oy) * k))
        p2 = (int((x2 - ox) * k), int((y2 - oy) * k))
        cv2.rectangle(out, p1, p2, col, th + (1 if hit else 0))
        txt = (f"{n + 1}. " if numbered else "") + (label if score is None else f"{label} {score:.0%}")
        fs = max(0.45, W / 1000)
        ft = max(1, th // 2)
        (tw, tht), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, fs, ft)
        ty = max(tht + 8, p1[1])
        cv2.rectangle(out, (p1[0], ty - tht - 8), (p1[0] + tw + 8, ty), col, -1)
        cv2.putText(out, txt, (p1[0] + 4, ty - 5), cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 255, 255), ft, cv2.LINE_AA)
    return out


class VariantPipeline:
    """The delivered model + pipeline.json, used exactly as pipeline.json describes."""

    def __init__(self, json_path, threads=4):
        import json
        self.path = json_path
        cfg = json.loads(json_path.read_text(encoding="utf-8"))
        self.cfg = cfg
        self.model_path = json_path.parent / cfg["model_file"]
        if not self.model_path.exists():
            raise FileNotFoundError(f"{cfg['model_file']} (named in pipeline.json) not found next to it")
        self.roi = [int(v) for v in cfg["roi_xywh"]]
        self.size = (int(cfg["input_width"]), int(cfg["input_height"]))           # (w, h)
        self.mean = np.array(cfg["mean"], np.float32)
        self.std = np.array(cfg["std"], np.float32)
        self.classes = list(cfg["classes"])
        self.variants = cfg["variants"]
        self.not_trained = list(cfg.get("not_trained", []))
        self.frame = (1920, 1080)                         # pipeline.json: "crop roi from the full 1920x1080 frame"
        so = ort.SessionOptions()
        so.intra_op_num_threads = int(threads)
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(str(self.model_path), so, providers=["CPUExecutionProvider"])
        inp = self.sess.get_inputs()[0]
        outs = {o.name: o for o in self.sess.get_outputs()}
        want = (cfg.get("outputs") or ["logits"])[0]
        out = outs.get(want) or self.sess.get_outputs()[0]
        self.output_name = out.name                       # only the class scores are used
        self.input_name = inp.name
        shp = inp.shape
        if len(shp) != 4 or shp[1] != 3 or (isinstance(shp[2], int) and (shp[2], shp[3]) != (self.size[1], self.size[0])):
            raise ValueError(f"model input {shp} does not match pipeline.json size {self.size[0]}x{self.size[1]}")
        n_out = out.shape[-1] if out.shape and isinstance(out.shape[-1], int) else None
        if n_out is not None and n_out != len(self.classes):
            raise ValueError(f"model has {n_out} outputs but pipeline.json lists {len(self.classes)} classes")
        missing = [c for c in self.classes if c not in self.variants]
        if missing:
            raise ValueError(f"pipeline.json: no 'variants' entry for {missing}")
        self.flag_names = ("missing", "fused", "shape", "wrong_colour")
        self.ok = np.array([not any(self.variants[c].get(k) for k in self.flag_names) for c in self.classes])
        v = str(cfg.get("version", "?"))
        self.version = v if v.lower().startswith("v") else f"v{v}"
        self.name = f"{cfg.get('model', '?')} {self.version}"
        self.colour_cfg = cfg.get("colour_check")
        from . import colour
        self.colour_active = bool(self.colour_cfg) and colour.load(self.model_path.parent)
        # classes whose piece is "none" (NP = empty plate)
        self.none_classes = [c for c in self.classes if self.variants[c].get("piece") == "none"]

    def prep(self, frames):
        """Steps 2-4 of the recipe. frames: full BGR frames."""
        x, y, w, h = self.roi
        out = []
        for f in frames:
            c = cv2.resize(f[y:y + h, x:x + w], self.size, interpolation=cv2.INTER_AREA)
            rgb = cv2.cvtColor(c, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            out.append(((rgb - self.mean) / self.std).transpose(2, 0, 1))
        return np.ascontiguousarray(np.stack(out).astype(np.float32))

    def probs(self, batch):
        """Step 5-6a: one batch in, softmax per view out."""
        logits = self.sess.run([self.output_name], {self.input_name: batch})[0].astype(np.float64)
        e = np.exp(logits - logits.max(1, keepdims=True))
        return (e / e.sum(1, keepdims=True)).astype(np.float32)


class Inspector:
    def __init__(self, cfg):
        import threading
        self.cfg = cfg
        self.cancel = threading.Event()
        self.pipe = None
        self.labeler = None
        self.status = []           # [(level, text)]  level: ok | warn | error
        self.ready = False

    @property
    def ai(self):
        return self.cfg["ai"]

    @property
    def type_names(self):
        """Piece-type names in PIECE_ORDER (top, middle, base)."""
        return [PIECE_NAMES[p] for p in PIECE_ORDER]

    @property
    def name(self):
        return self.pipe.name if self.pipe else "-"

    def _load_labeler(self):
        try:
            self.labeler = BoxModel(self.cfg.resolve(MODELS) / LABEL_MODEL, self.pipe.roi, self.ai.get("threads", 4))
            self.status.append(("ok", f"Labelling model: {LABEL_MODEL} ({len(self.labeler.classes)} labels) - LABELS toggle"))
        except Exception as e:
            self.labeler = None
            self.status.append(("warn", f"Labelling model not loaded: {e}"))

    def has_labels(self):
        from . import colour
        return self.pipe is not None and (self.labeler is not None or colour.active())

    def detect_labels(self, frames, result=None):
        """Per view: list of boxes (full-frame px). Wrong colour -> the colour-check box ('WRONG COLOUR') instead of
        the labelling model: the shape class of a wrong-colour piece is '-OK', which would be misleading."""
        if not self.has_labels():
            return None
        if result is not None and result.colour_wrong:
            from . import colour
            cb = colour.colour_boxes(frames)
            if cb is not None:
                return cb
        if self.labeler is None:
            return None
        out = []
        for f in frames:
            if self.cancel.is_set():
                return None
            out.append(self.labeler.detect(f) if f is not None else [])
        return out

    def required_frame(self):
        return self.pipe.frame if self.pipe else None

    def load(self):
        self.status, self.pipe, self.labeler, self.ready = [], None, None, False
        p = self.cfg.resolve(MODELS) / PIPELINE
        if ort is None:
            self.status.append(("error", f"onnxruntime not available: {ORT_ERROR}"))
            return False
        if not p.exists():
            self.status.append(("error", f"{MODELS}/{PIPELINE} not found"))
            return False
        try:
            self.pipe = pp = VariantPipeline(p, self.ai.get("threads", 4))
        except Exception as e:
            self.status.append(("error", f"{PIPELINE}: {e}"))
            return False
        self.status.append(("ok", f"Model {pp.name}: {pp.model_path.name}, {len(pp.classes)} variants, "
                                  f"input {pp.size[0]}x{pp.size[1]}, crop {pp.roi}"))
        from . import colour
        if pp.colour_active:
            self.status.append(("ok", f"Wrong-colour check active (limits {pp.colour_cfg['threshold']})"))
        elif pp.colour_cfg:
            self.status.append(("warn", "Wrong-colour check NOT active: " + colour.status))
        unknown = sorted({pp.variants[c]["piece"] for c in pp.classes} - set(PIECE_ORDER) - {"none"})
        if unknown:
            self.status.append(("error", f"pipeline.json pieces {unknown} are unknown (expected {PIECE_ORDER})"))
        if pp.not_trained:
            self.status.append(("warn", f"Not trained yet (reported as the nearest trained class): "
                                        f"{', '.join(pp.not_trained)}"))
        self._load_labeler()
        self.ready = not unknown
        return self.ready

    def analyze(self, frames, progress=lambda stage, i: None):
        a, pp = self.ai, self.pipe
        r = Result()
        t0 = time.perf_counter()
        fh, fw = frames[0].shape[:2]
        if (fw, fh) != pp.frame:
            raise ValueError(f"camera frames are {fw}x{fh} but the model's crop was calibrated on "
                             f"{pp.frame[0]}x{pp.frame[1]} frames")
        r.quality = frame_quality(frames)
        progress("batch", -1)
        batch = pp.prep(frames)                                     # [8, 3, 352, 480]
        t1 = time.perf_counter()
        P = pp.probs(batch)                                         # [8, n_classes]
        t2 = time.perf_counter()
        mean = P.mean(0)
        order = PIECE_ORDER
        NONE = len(order)                                            # index used for "no piece" (NP)
        piece_of = [NONE if pp.variants[c]["piece"] == "none" else order.index(pp.variants[c]["piece"])
                    for c in pp.classes]
        names = self.type_names
        # piece type first: highest summed probability of its variants (sets the cobot's pick height)
        piece_p = np.zeros(len(order) + 1, np.float32)
        for j, pi in enumerate(piece_of):
            piece_p[pi] += mean[j]
        r.empty_prob = float(piece_p[NONE])
        r.empty = bool(pp.none_classes) and int(piece_p.argmax()) == NONE
        r.type_idx = int(piece_p[:NONE].argmax())                    # best REAL piece type (also when empty wins)
        r.type_name = names[r.type_idx]
        r.type_probs = [float(v) for v in piece_p[:NONE]]
        r.type_conf = float(piece_p[r.type_idx])
        # then the variant: best one WITHIN that piece type
        same = [j for j in range(len(pp.classes)) if piece_of[j] == (NONE if r.empty else r.type_idx)]
        k = max(same, key=lambda j: mean[j])
        if k != int(mean.argmax()):
            r.notes.append(f"Single most likely variant was {pp.classes[int(mean.argmax())]}, but the piece type "
                           f"{r.type_name} is more likely overall.")
        code = pp.classes[k]
        info = pp.variants[code]
        conf = float(mean[k])
        r.variant_conf = conf
        r.variant, r.variant_desc = code, info.get("description", "")
        r.variant_flags = [f for f in pp.flag_names if info.get(f)]
        r.view_variant = [(pp.classes[int(p.argmax())], float(p.max())) for p in P]
        pdef = 1.0 - P[:, pp.ok].sum(1)                              # per-view probability of "some defect"
        r.view_defect = [float(v) for v in pdef]
        r.defect_score = float(1.0 - mean[pp.ok].sum())              # 8-view mean, same basis as the decision
        r.top = [(pp.classes[j], float(mean[j])) for j in np.argsort(mean)[::-1][:3]]

        # wrong colour (pipeline.json colour_check) - only when the feature function is available
        from . import colour
        try:
            r.colour = colour.colour_score(frames, info["piece"], pp.colour_cfg) \
                if pp.colour_active and not r.empty else None             # no piece -> no colour to check
        except Exception as e:
            r.colour = None
            r.reasons.append(f"Colour check failed ({e}) - the colour must be checked by eye")
        shape_defect = bool(r.variant_flags)          # missing / fused / shape, from the model itself
        if r.colour and r.colour[3] > len(frames) // 2 and not shape_defect:
            # most views have no measurable piece colour (magenta plate not found / piece hidden): this is a
            # failed measurement, not a colour reading -> the operator checks the colour by eye
            r.reasons.append(f"Colour could not be measured in {r.colour[3]} of {len(frames)} views (magenta plate or "
                             "piece not found) - check the colour by eye")
            r.colour = None
        # Line rule (all manufactured pieces): a defective piece never has the wrong colour, and wrong colour only
        # exists on otherwise correct pieces. So the colour check only counts for pieces the model calls -OK; for
        # shape defects it is ignored completely (not shown, no wrong-colour box, not sent to the PLC).
        r.colour_ignored = bool(shape_defect and r.colour and r.colour[2])
        r.colour_wrong = bool(r.colour and r.colour[2]) and not shape_defect
        if r.colour_wrong and "wrong_colour" not in r.variant_flags:
            r.variant_flags.append("wrong_colour")
        defective = bool(r.variant_flags)
        if defective:
            r.defect_name = ("wrong colour" if r.variant_flags == ["wrong_colour"] else
                             f"{code}: {r.variant_desc}" + (" + wrong colour" if r.colour_wrong else ""))
            r.flagged = [i for i in range(len(frames)) if r.view_variant[i][0] == code or pdef[i] >= 0.5]
        else:
            r.flagged = [i for i in range(len(frames)) if pdef[i] >= 0.5]
        r.suggestion = "REJECT" if defective else "PASS"

        # verdict rules
        r.piece_min = float(a.get("piece_min") or pp.cfg.get("piece_min", 0.9))
        u = a.get("uncertain_below")
        u = float(pp.cfg.get("uncertain_below", 0.6) if u is None else u)
        r.uncertain = conf < u                                       # defect type unsure: shown, does not stop the line
        if r.empty:
            # NEVER acted on automatically: if a piece IS there, the cobot would place a new one on top of it
            r.piece_check = True
            r.suggestion = "EMPTY"
            r.reasons.append(f"The AI thinks the plate is EMPTY ({r.empty_prob:.0%}) - the operator must confirm "
                             "it with their own eyes")
        elif r.type_conf < r.piece_min:
            r.piece_check = True
            r.reasons.append(f"Piece type confidence {r.type_conf:.0%} is below {r.piece_min:.0%} - "
                             "the cobot's pick height depends on it")
        if not r.empty and r.empty_prob >= 0.25:
            r.notes.append(f"The AI gives {r.empty_prob:.0%} to an EMPTY plate.")
        if r.quality:
            r.reasons.append("Image quality: " + "; ".join(r.quality))
        r.verdict = "REVIEW" if r.reasons else r.suggestion
        if r.colour_wrong:
            # Rule from the model developer: wrong colour = defect, full stop. It is never hidden behind an
            # operator check. Only the PIECE TYPE can still need the operator (the PLC uses it for the pick
            # height); the result is locked to REJECT in that pop-up.
            r.suggestion = "REJECT"
            r.reasons.insert(0, f"Wrong colour (score {r.colour[0]:.3g} > limit {r.colour[1]:.3g}) - "
                                "the piece is DEFECTIVE regardless of anything else")
            if r.piece_check:
                r.verdict = "REVIEW"
            else:
                r.verdict = "REJECT"
                r.reasons = []
        untrained = [c for c in pp.not_trained if pp.variants.get(c, {}).get("piece") == info["piece"]]
        if untrained and not defective:
            r.notes.append(f"Model {pp.version} has not learned {', '.join(untrained)} yet.")
        r.timings = {"prep_ms": (t1 - t0) * 1000, "infer_ms": (t2 - t1) * 1000, "total_ms": (t2 - t0) * 1000}
        return r
