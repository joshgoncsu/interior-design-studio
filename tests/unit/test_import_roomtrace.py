"""Unit tests for scripts/import_roomtrace.py on a synthetic RoomTrace scan (tests/synthetic_scan.py)."""

from __future__ import annotations

import json
import math

import pytest
import yaml

import import_roomtrace as imp
from conftest import measured
from synthetic_scan import D, W, make_scan, make_usdz
from validate import validate


@pytest.fixture
def scan_files(tmp_path):
    scan = tmp_path / "scan.json"
    scan.write_text(json.dumps(make_scan()))
    usdz = tmp_path / "scan.usdz"
    make_usdz(usdz)
    return scan, usdz


def run(house, scan, usdz=None, *extra):
    out = house / "rooms/scanned.yaml"
    argv = [str(scan), "--out", str(out), "--room-id", "scanned", "--room-name", "Scanned room",
            "--evidence", "ev-scan-sample", *extra]
    if usdz:
        argv += ["--usdz", str(usdz)]
    assert imp.main(argv) == 0
    return yaml.safe_load(out.read_text())


def by_id(items):
    return {i["id"]: i for i in items}


def test_import_validates_cleanly(house, scan_files):
    run(house, *scan_files)
    report = validate(house)
    assert report.errors == [], [f.line() for f in report.errors]
    assert report.warnings == [], [f.line() for f in report.warnings]


def test_provenance_is_the_scan(house, scan_files):
    room = run(house, *scan_files)
    assert room["prov"]["src"] == imp.SCAN
    assert room["prov"]["conf"] == "M"
    assert room["prov"]["ref"] == "ev-scan-sample"
    assert room["prov"]["date"] == "2026-01-10"


def test_frame_squares_the_room_and_puts_compass_north_up(house, scan_files):
    room = run(house, *scan_files)
    walls = by_id(room["walls"])
    # compass north points along the synthetic wall 1 direction, so wall 1 runs due north from the origin
    assert walls["scanned-w1"]["from"] == [0.0, 0.0]
    assert walls["scanned-w1"]["to"] == pytest.approx([0.0, W], abs=0.01)
    xs = [p[0] for p in room["polygon"]]
    ys = [p[1] for p in room["polygon"]]
    assert (max(xs) - min(xs), max(ys) - min(ys)) == pytest.approx((D, W), abs=0.01)
    assert "+0.0° clockwise" in room["notes"]


def test_compass_picks_the_nearest_axis(tmp_path, house):
    # north 30 degrees off the synthetic wall 2 direction (down the page) still picks wall 2's axis
    north = (math.sin(math.radians(30)), math.cos(math.radians(30)))
    scan = tmp_path / "s.json"
    scan.write_text(json.dumps(make_scan(north_local=north)))
    room = run(house, scan)
    w2 = by_id(room["walls"])["scanned-w2"]
    dx, dy = w2["to"][0] - w2["from"][0], w2["to"][1] - w2["from"][1]
    assert abs(dx) < 0.01 and dy > 0
    assert "30.0° clockwise" in room["notes"] or "-30.0° clockwise" in room["notes"]


def test_rotation_override(house, scan_files):
    room = run(house, scan_files[0], None, "--rotation", "0")
    assert "rotated 0.00°" in room["notes"]


def test_origin_wall_option(house, scan_files):
    room = run(house, scan_files[0], None, "--origin-wall", "3")
    assert by_id(room["walls"])["scanned-w3"]["from"] == [0.0, 0.0]


def test_stub_wall_is_dropped_and_noted(house, scan_files):
    room = run(house, *scan_files)
    assert [w["id"] for w in room["walls"]] == ["scanned-w1", "scanned-w2", "scanned-w3", "scanned-w4"]
    assert "scan wall 5" in room["notes"]


def test_openings_use_near_edge_offsets(house, scan_files):
    ops = by_id(run(house, *scan_files)["openings"])
    door, window, passage = ops["scanned-w1-door1"], ops["scanned-w2-window1"], ops["scanned-w3-passage1"]
    assert door["offset"] == pytest.approx(40 - 16) and door["width"] == 32
    assert window["offset"] == pytest.approx(90 - 24)
    assert (window["sill"], window["head"]) == (42, 78)
    assert passage["offset"] == 0 and "sill" not in passage


def test_boxes_become_fixtures_and_objects(house, scan_files):
    room = run(house, *scan_files)
    fx = by_id(room["fixtures"])
    kinds = sorted(f["kind"] for f in fx.values())
    assert kinds == ["base-cabinet", "island", "range", "refrigerator", "wall-cabinet"]
    assert fx["scanned-range"]["height"] == pytest.approx(36, abs=0.01)  # stove slab merged into the oven box
    assert fx["scanned-base"]["wall"] == "scanned-w3"
    assert fx["scanned-fridge"]["wall"] == "scanned-w3"
    assert "wall" not in fx["scanned-island"]
    assert fx["scanned-island"]["width"] == pytest.approx(60, abs=0.01)
    assert fx["scanned-upper"]["mount_height"] == pytest.approx(54, abs=0.01)
    objs = by_id(room["objects"])
    assert {o["kind"] for o in objs.values()} == {"storage", "chair"}
    assert all(o["label"].startswith("RoomPlan ") for o in list(fx.values()) + list(objs.values()))


def test_fixture_positions_land_in_the_house_frame(house, scan_files):
    fx = by_id(run(house, *scan_files)["fixtures"])
    # synthetic (x, y-down) -> house frame (D - y, x) for this compass setting
    assert fx["scanned-island"]["position"] == pytest.approx([D - 90, 100], abs=0.02)
    assert abs(fx["scanned-island"]["rotation"]) == pytest.approx(0, abs=0.02)  # long side runs east-west


def test_zones_are_carried_over_and_assigned(house, scan_files, tmp_path):
    zones = tmp_path / "zones.yaml"
    zones.write_text(yaml.safe_dump({"zones": [
        {"id": "scanned-cook", "name": "Cook", "kind": "kitchen", "polygon": [[0, 120], [180, 120], [180, 240], [0, 240]]},
        {"id": "scanned-rest", "name": "Rest", "kind": "living", "polygon": [[0, 0], [180, 0], [180, 120], [0, 120]]},
    ]}))
    room = run(house, *scan_files, "--zones-from", str(zones))
    fx = by_id(room["fixtures"])
    assert fx["scanned-fridge"]["zone"] == "scanned-cook"
    assert fx["scanned-island"]["zone"] == "scanned-rest"  # center at y = 100, south of the 120 line
    assert by_id(room["objects"])["scanned-chair"]["zone"] == "scanned-rest"
    report = validate(house)
    assert report.errors == [] and report.warnings == [], [f.line() for f in report.findings]
    # a re-import without --zones-from keeps the zones already in the room file
    again = run(house, *scan_files)
    assert [z["id"] for z in again["zones"]] == ["scanned-cook", "scanned-rest"]


def test_reimport_keeps_hand_added_notes_and_tape_values(house, scan_files):
    out = house / "rooms/scanned.yaml"
    run(house, *scan_files)
    room = yaml.safe_load(out.read_text())
    door = next(o for o in room["openings"] if o["id"] == "scanned-w1-door1")
    door["notes"] = "Leads to the garage"
    door["width"] = measured(31.5)
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    again = by_id(run(house, *scan_files)["openings"])["scanned-w1-door1"]
    assert again["notes"] == "Leads to the garage"
    assert again["width"]["v"] == 31.5 and again["width"]["conf"] == "H"
    report = validate(house)
    assert report.errors == [], [f.line() for f in report.errors]
