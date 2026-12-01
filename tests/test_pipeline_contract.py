"""pipeline.json is the contract between training and the inspection app."""
import json

from conftest import APP

PIPE = APP / "models" / "pipeline.json"


def cfg():
    return json.loads(PIPE.read_text(encoding="utf-8"))


def test_model_files_exist():
    c = cfg()
    assert (APP / "models" / c["model_file"]).exists()
    assert (APP / "models" / "boxes_v2.onnx").exists()
    assert (APP / "models" / "train_v2.py").exists(), "colour check imports colour_features() from it"


def test_classes_and_variants():
    c = cfg()
    assert len(c["classes"]) == 13
    assert "NP" in c["classes"]
    for k in c["classes"]:
        v = c["variants"][k]
        assert v["piece"] in {"top", "middle", "base", "none"}
    # exactly one correct variant per piece type
    ok = [k for k in c["classes"] if c["variants"][k]["piece"] != "none"
          and not any(c["variants"][k].get(f) for f in ("missing", "fused", "shape", "wrong_colour"))]
    assert sorted(ok) == ["B-OK", "M-OK", "T-OK"]


def test_preprocessing_and_thresholds():
    c = cfg()
    x, y, w, h = c["roi_xywh"]
    assert x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 1080
    assert (c["input_width"], c["input_height"]) == (480, 352)
    assert len(c["mean"]) == len(c["std"]) == 3
    assert 0 < c["uncertain_below"] < 1 and 0 < c["piece_min"] <= 1
    thr = c["colour_check"]["threshold"]
    assert set(thr) == {"top", "middle", "base"} and all(t > 0 for t in thr.values())
