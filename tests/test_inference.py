"""End-to-end inference on held-out TEST pieces photographed on the production background (data/sample)."""
import pytest

from conftest import load_session

CASES = [
    # session folder,     piece,    variant, decision, wrong colour
    ("B-OK-4_s11_bgX", "Base",   "B-OK", "PASS",   False),
    ("M-FS-2_s10_bgX", "Middle", "M-FS", "REJECT", False),
    ("T-WS-2_s04_bgX", "Top",    "T-WS", "REJECT", False),
    ("M-WC-2_s02_bgX", "Middle", "M-OK", "REJECT", True),   # correct shape, wrong filament colour
]


def test_models_load(inspector):
    assert inspector.ready
    assert inspector.pipe.colour_active, "wrong-colour check must be active"
    assert inspector.labeler is not None, "box model must load"


@pytest.mark.parametrize("session,piece,variant,decision,wrong_colour", CASES)
def test_sample_inspection(inspector, session, piece, variant, decision, wrong_colour):
    r = inspector.analyze(load_session(session))
    assert r.type_name == piece
    assert r.variant == variant
    assert r.colour_wrong is wrong_colour
    assert r.suggestion == decision
    assert r.verdict == decision, f"unexpected operator check: {r.reasons}"
    assert r.type_conf >= 0.70


def test_boxes_drawn_for_every_view(inspector):
    frames = load_session("M-FS-2_s10_bgX")
    r = inspector.analyze(frames)
    boxes = inspector.detect_labels(frames, r)
    assert boxes is not None and len(boxes) == 8
    assert sum(len(b) for b in boxes) >= 6


def test_frame_size_is_checked(inspector):
    import numpy as np
    small = [np.zeros((480, 640, 3), np.uint8)] * 8
    with pytest.raises(ValueError):
        inspector.analyze(small)


def test_frozen_camera_is_reported():
    import numpy as np
    from inspector.ai import frame_quality
    same = [np.full((1080, 1920, 3), 120, np.uint8)] * 8
    assert any("identical" in w for w in frame_quality(same))
    dark = [np.zeros((1080, 1920, 3), np.uint8)] * 8
    assert any("black" in w for w in frame_quality(dark))
