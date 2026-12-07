"""GT-01 (SPEC §11.1): an imported scan's outline closes and its area matches the scan within 1%.

Runs the RoomTrace importer on a synthetic scan (tests/synthetic_scan.py) into a copy of the
sample house. The same check on the real house runs in the private data repo.
"""

import json

import pytest
import yaml

import import_roomtrace as imp
from synthetic_scan import make_scan, make_usdz
from validate import validate


def test_gt01_imported_outline_closes_and_matches_scan_area(house, tmp_path):
    scan = make_scan()
    (tmp_path / "s.json").write_text(json.dumps(scan))
    make_usdz(tmp_path / "s.usdz")
    out = house / "rooms/scanned.yaml"
    assert imp.main([str(tmp_path / "s.json"), "--usdz", str(tmp_path / "s.usdz"), "--out", str(out),
                     "--room-id", "scanned", "--room-name", "Scanned", "--evidence", "ev-scan-sample"]) == 0

    report = validate(house)
    assert not report.codes("ERROR") & {"VAL-CLOSE", "VAL-POLY"}, [f.line() for f in report.errors]
    assert not [f for f in report.warnings if f.code == "VAL-CLOSE"]
    area_sqft = {r["id"]: r["area_sqft"] for r in report.summary["rooms"]}["scanned"]
    assert area_sqft * 144 == pytest.approx(scan["floorPlan"]["area"], rel=0.01)


def test_gt01_area_mismatch_is_flagged(house, tmp_path):
    scan = make_scan()
    scan["floorPlan"]["area"] *= 1.05  # the scan claims 5% more floor than its outline holds
    (tmp_path / "s.json").write_text(json.dumps(scan))
    out = house / "rooms/scanned.yaml"
    code = imp.main([str(tmp_path / "s.json"), "--out", str(out), "--room-id", "scanned",
                     "--room-name", "Scanned", "--evidence", "ev-scan-sample"])
    assert code == 2
    assert yaml.safe_load(out.read_text())["id"] == "scanned"  # still written, for inspection
