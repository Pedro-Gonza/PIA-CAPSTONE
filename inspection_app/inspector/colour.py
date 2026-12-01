"""
Wrong-colour check (pipeline.json -> "colour_check").

The feature function is NOT re-typed here. It is loaded, unchanged, from the model developer's own
training script, models/train_v2.py (next to pipeline.json). Inference therefore uses exactly the same
code that produced the reference histograms and thresholds in pipeline.json:

    per view:   colour_features(full BGR frame)      (train_v2.py)
                colour_distance(feature, references of the predicted piece type, k)   (train_v2.py)
    inspection: median over the views  >  threshold[piece]   ->  wrong colour

To update the check, replace models/train_v2.py with the new version (do not edit it). If the file
is missing or cannot be loaded, the check is reported as "not active".
"""

import importlib.util
from pathlib import Path

import numpy as np

_mod = None
status = "not loaded"


def load(models_dir):
    """Load colour_features / colour_distance from <models_dir>/train_v2.py. Returns True if usable."""
    global _mod, status
    path = Path(models_dir) / "train_v2.py"
    if not path.exists():
        _mod, status = None, f"{path.name} not found in {Path(models_dir)}"
        return False
    try:
        spec = importlib.util.spec_from_file_location("_inspector_train_v2", str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)                     # only definitions run; main() is guarded
        for name in ("colour_features", "colour_distance"):
            if not callable(getattr(mod, name, None)):
                raise AttributeError(f"{name}() not found")
    except Exception as e:
        _mod, status = None, f"cannot load {path.name}: {e}"
        return False
    _mod = mod
    status = "active"
    return True


def active():
    return _mod is not None


WRONG_COLOUR = "WRONG COLOUR"


def colour_boxes(frames):
    """Per view: [(x1, y1, x2, y2, 'WRONG COLOUR', None)] around the wrong-coloured piece, from colour_box() in
    train_v2.py (the same pixels the colour check measures). None if that function is not available."""
    fn = getattr(_mod, "colour_box", None) if _mod is not None else None
    if fn is None:
        return None
    out = []
    for f in frames:
        b = fn(f) if f is not None else None
        out.append([(int(b[0]), int(b[1]), int(b[2]), int(b[3]), WRONG_COLOUR, None)] if b else [])
    return out


def colour_score(frames, piece, cfg):
    """-> (score, limit, wrong, views_not_measured) or None when the check is not active.
    A view is 'not measured' when colour_features() found fewer than 200 piece pixels (plate not found,
    piece not visible): train_v2.py then returns an empty histogram, which always scores as wrong colour.
    Same rule as Inspector.run() in train_v2.py."""
    if _mod is None or not cfg:
        return None
    refs = np.asarray(cfg["references"].get(piece, []), np.float32)
    k = int(cfg.get("k", 5))
    feats = [_mod.colour_features(f) for f in frames]
    score = float(np.median([_mod.colour_distance(f[0], refs, k) for f in feats]))
    limit = float(cfg["threshold"].get(piece, 1e9))
    return score, limit, score > limit, sum(1 for f in feats if int(f[1]) < 200)
