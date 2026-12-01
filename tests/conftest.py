"""Shared fixtures: the production model loaded exactly as the inspection app loads it."""
import glob
import sys
from pathlib import Path

import cv2
import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "inspection_app"
SAMPLES = ROOT / "data" / "sample"
sys.path.insert(0, str(APP))


class _Cfg:
    """Minimal stand-in for inspector.config.Config (no config.json is written)."""

    data = {"ai": {"threads": 2, "piece_min": 0.70, "uncertain_below": 0.60}}

    def __getitem__(self, key):
        return self.data[key]

    def resolve(self, p):
        p = Path(p)
        return p if p.is_absolute() else APP / p


@pytest.fixture(scope="session")
def inspector():
    from inspector import ai
    ins = ai.Inspector(_Cfg())
    assert ins.load(), ins.status
    return ins


def load_session(name):
    files = sorted(glob.glob(str(SAMPLES / name / "*.jpg")))
    assert len(files) == 8, f"{name}: expected 8 views, found {len(files)}"
    frames = [cv2.imread(f) for f in files]
    assert all(f is not None for f in frames)
    return frames
