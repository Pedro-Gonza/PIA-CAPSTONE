"""The test set is made of whole physical pieces that never reach training."""
import csv
from collections import Counter

from conftest import ROOT

DATA = ROOT / "data"


def read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def test_every_variant_has_a_test_piece():
    parts = read(DATA / "parts.csv")
    test_variants = {p["part_id"].rsplit("-", 1)[0] for p in parts if p["split"] == "test"}
    expected = {f"{p}-{v}" for p, vs in {"T": "OK WS DW BX WC", "M": "OK NS FS BS WC", "B": "OK NP SW DC WC"}.items()
                for v in vs.split()}
    assert expected <= test_variants


def test_test_pieces_never_in_train_or_val():
    parts = {p["part_id"]: p["split"] for p in read(DATA / "parts.csv")}
    for row in read(ROOT / "experiments" / "v4" / "split.csv"):
        part = row["session"].split("|")[0]
        if parts.get(part) == "test":
            assert row["split"] == "test", f"{row['session']} of a test piece is in {row['split']}"


def test_split_sizes():
    c = Counter(r["split"] for r in read(ROOT / "experiments" / "v4" / "split.csv"))
    assert c == {"train": 193, "val": 33, "test": 98}


def test_captures_inventory():
    caps = read(DATA / "captures.csv")
    assert len(caps) == 2592
    sessions = Counter((r["part_id"], r["session"], r["background"]) for r in caps)
    assert all(n == 8 for n in sessions.values()), "every session has 8 views"
