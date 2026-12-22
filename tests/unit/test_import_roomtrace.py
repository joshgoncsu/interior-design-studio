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
    assert "true north is +0.0° clockwise" in room["notes"]


def test_compass_picks_the_nearest_axis(tmp_path, house):
    # north 30 degrees off the synthetic wall 2 direction (down the page) still picks wall 2's axis
    north = (math.sin(math.radians(30)), math.cos(math.radians(30)))
    scan = tmp_path / "s.json"
    scan.write_text(json.dumps(make_scan(north_local=north)))
    room = run(house, scan)
    w2 = by_id(room["walls"])["scanned-w2"]
    dx, dy = w2["to"][0] - w2["from"][0], w2["to"][1] - w2["from"][1]
    assert abs(dx) < 0.01 and dy > 0
    # true north sits 30° counterclockwise of plan north, i.e. -30° clockwise
    assert "true north is -30.0° clockwise" in room["notes"]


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
    # synthetic (x, y-down) -> house frame (y, x) for this compass setting; the island sits at synthetic
    # (100, 80), off-center so that a swapped or mirrored axis would land somewhere else
    assert fx["scanned-island"]["position"] == pytest.approx([80, 100], abs=0.02)
    assert abs(fx["scanned-island"]["rotation"]) == pytest.approx(0, abs=0.02)  # long side runs east-west


def test_zones_are_carried_over_and_assigned(house, scan_files, tmp_path):
    zones = tmp_path / "zones.yaml"
    zones.write_text(yaml.safe_dump({"zones": [
        {"id": "scanned-cook", "name": "Cook", "kind": "kitchen", "polygon": [[70, 0], [180, 0], [180, 240], [70, 240]]},
        {"id": "scanned-rest", "name": "Rest", "kind": "living", "polygon": [[0, 0], [70, 0], [70, 240], [0, 240]]},
    ]}))
    room = run(house, *scan_files, "--zones-from", str(zones))
    fx = by_id(room["fixtures"])
    assert fx["scanned-fridge"]["zone"] == "scanned-cook"
    assert fx["scanned-island"]["zone"] == "scanned-cook"   # center (80, 100)
    assert by_id(room["objects"])["scanned-chair"]["zone"] == "scanned-rest"  # center (60, 100)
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


def test_storage_outside_kitchen_zones_stays_furniture(house, scan_files, tmp_path):
    zones = tmp_path / "zones.yaml"
    zones.write_text(yaml.safe_dump({"zones": [
        {"id": "scanned-cook", "name": "Cook", "kind": "kitchen", "polygon": [[140, 0], [180, 0], [180, 240], [140, 240]]},
        {"id": "scanned-den", "name": "Den", "kind": "living", "polygon": [[0, 0], [140, 0], [140, 240], [0, 240]]},
    ]}))
    room = run(house, *scan_files, "--zones-from", str(zones))
    assert "scanned-island" not in by_id(room["fixtures"])          # a box in the den is furniture
    assert "scanned-base" in by_id(room["fixtures"])                # cabinets along the kitchen wall still type
    assert any(o["label"] == "RoomPlan Storage2" and o["kind"] == "storage" for o in room["objects"])


def test_reimport_keeps_ids_hand_added_items_and_fixtures_without_usdz(house, scan_files):
    out = house / "rooms/scanned.yaml"
    run(house, *scan_files)
    room = yaml.safe_load(out.read_text())
    room["fixtures"].append({"id": "scanned-sink", "kind": "sink", "wall": "scanned-w3", "offset": 10,
                             "width": 30, "depth": 24, "notes": "Added by hand"})
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    again = by_id(run(house, *scan_files)["fixtures"])
    assert "scanned-sink" in again                                   # hand-added: kept
    no_boxes = run(house, scan_files[0])                             # no --usdz: nothing wiped
    assert {f["id"] for f in no_boxes["fixtures"]} == set(again)
    assert validate(house).errors == []


def test_reimport_matches_items_by_position_not_order(house, scan_files):
    out = house / "rooms/scanned.yaml"
    run(house, *scan_files)
    room = yaml.safe_load(out.read_text())
    base = next(f for f in room["fixtures"] if f["kind"] == "base-cabinet")
    base["id"] = "scanned-base-by-the-range"                         # an ID the numbering would never give
    base["notes"] = "Drawer slides sticking"
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    again = by_id(run(house, *scan_files)["fixtures"])
    assert again["scanned-base-by-the-range"]["notes"] == "Drawer slides sticking"
    assert "scanned-base" not in again


def test_reimport_of_a_different_capture_stops(house, scan_files, tmp_path):
    run(house, *scan_files)
    other = make_scan()
    for w in other["floorPlan"]["walls"]:          # the same room drawn 40 in wider: a different capture/frame
        for k in ("startPoint", "endPoint"):
            w[k]["x"] *= 1.2
    for p in other["floorPlan"]["floorPolygon"]["points"]:
        p["x"] *= 1.2
    scan2 = tmp_path / "other.json"
    scan2.write_text(json.dumps(other))
    out = house / "rooms/scanned.yaml"
    argv = [str(scan2), "--out", str(out), "--room-id", "scanned", "--room-name", "S", "--evidence", "ev-scan-sample"]
    assert imp.main(argv) == 3
    assert imp.main(argv + ["--force"]) in (0, 2)


def test_window_without_height_and_opening_on_a_stub_wall(house, tmp_path):
    scan = make_scan()
    del scan["floorPlan"]["windows"][0]["height"]
    stub = next(w for w in scan["floorPlan"]["walls"] if w["id"] == "wall-stub")
    mid = {"x": (stub["startPoint"]["x"] + stub["endPoint"]["x"]) / 2, "y": (stub["startPoint"]["y"] + stub["endPoint"]["y"]) / 2}
    scan["floorPlan"]["doors"].append({"wallID": "wall-stub", "width": 4.0, "height": 80.0, "offsetFromWallStart": 3.0,
                                       "centerPoint": mid})
    (tmp_path / "s.json").write_text(json.dumps(scan))
    room = run(house, tmp_path / "s.json")
    ops = by_id(room["openings"])
    assert "head" not in ops["scanned-w2-window1"]
    assert ops["scanned-w3-door1"]["wall"] == "scanned-w3"           # moved from the stub to its host wall
    assert validate(house).errors == []


def test_reimport_never_gives_an_old_id_to_a_different_item(house, scan_files):
    out = house / "rooms/scanned.yaml"
    run(house, *scan_files)
    room = yaml.safe_load(out.read_text())
    base = next(f for f in room["fixtures"] if f["id"] == "scanned-base")
    base["position"] = [base["position"][0], base["position"][1] + 50]   # "moved": no longer matches
    base["notes"] = "Belongs to the old cabinet"
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    again = by_id(run(house, *scan_files)["fixtures"])
    assert "scanned-base" not in again and "scanned-base-1" in again
    assert "notes" not in again["scanned-base-1"]


def _write(tmp_path, scan, name="s.json"):
    path = tmp_path / name
    path.write_text(json.dumps(scan))
    return path


def test_reimport_of_a_slightly_longer_capture_keeps_the_new_geometry(house, scan_files, tmp_path):
    room = run(house, *scan_files)
    out = house / "rooms/scanned.yaml"
    room["walls"][0]["notes"] = "Exterior wall"
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    longer = make_scan()
    scale = (W + 3) / W                               # the room scanned 3 in bigger (within the 6 in frame check)
    for p in [w[k] for w in longer["floorPlan"]["walls"] for k in ("startPoint", "endPoint")] + \
            longer["floorPlan"]["floorPolygon"]["points"]:
        p["x"], p["y"] = 50 + (p["x"] - 50) * scale, -30 + (p["y"] + 30) * scale
    for w in longer["floorPlan"]["walls"]:
        w["length"] *= scale
    longer["floorPlan"]["area"] *= scale * scale
    again = run(house, _write(tmp_path, longer))
    w1 = by_id(again["walls"])["scanned-w1"]
    assert w1["to"][1] == pytest.approx(W + 3, abs=0.6)   # new end point, not the old one
    assert w1["notes"] == "Exterior wall"
    assert validate(house).errors == []


def test_wall_and_opening_facts_follow_geometry_not_scan_order(house, scan_files, tmp_path):
    room = run(house, scan_files[0])
    out = house / "rooms/scanned.yaml"
    by_id(room["walls"])["scanned-w1"]["notes"] = "Has the back door"
    by_id(room["openings"])["scanned-w1-door1"]["notes"] = "Back door"
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    reordered = make_scan()
    w = reordered["floorPlan"]["walls"]
    reordered["floorPlan"]["walls"] = [w[1], w[2], w[3], w[0], w[4]]   # RoomPlan listed the walls in another order
    again = run(house, _write(tmp_path, reordered), None, "--origin-wall", "4")   # same corner as before
    walls, ops = by_id(again["walls"]), by_id(again["openings"])
    assert walls["scanned-w1"]["notes"] == "Has the back door"          # the same wall, by its ends
    assert walls["scanned-w1"]["from"] == [0.0, 0.0]
    assert ops["scanned-w1-door1"]["notes"] == "Back door"
    assert ops["scanned-w1-door1"]["wall"] == "scanned-w1"
    assert validate(house).errors == []


def test_force_starts_over(house, scan_files, tmp_path, capsys):
    zones = tmp_path / "zones.yaml"
    zones.write_text(yaml.safe_dump({"zones": [
        {"id": "scanned-all", "name": "All", "kind": "kitchen", "polygon": [[0, 0], [180, 0], [180, 240], [0, 240]]}]}))
    run(house, *scan_files, "--zones-from", str(zones))
    room = run(house, *scan_files, "--force")
    assert "zones" not in room
    assert "starts the room file over" in capsys.readouterr().err


def test_scan_finding_a_hand_added_item_doesnt_duplicate_it(house, scan_files):
    room = run(house, *scan_files)
    out = house / "rooms/scanned.yaml"
    isl = by_id(room["fixtures"])["scanned-island"]
    room["fixtures"] = [f for f in room["fixtures"] if f["id"] != "scanned-island"]
    room["fixtures"].append({"id": "scanned-kitchen-island", "kind": "island", "position": isl["position"],
                             "width": 60, "depth": 36, "notes": "Added by hand before the scan saw it"})
    out.write_text(yaml.safe_dump(room, sort_keys=False))
    islands = [f for f in run(house, *scan_files)["fixtures"] if f["kind"] == "island"]
    assert [f["id"] for f in islands] == ["scanned-kitchen-island"]
    assert islands[0]["notes"] == "Added by hand before the scan saw it"
    assert islands[0]["label"].startswith("RoomPlan ")                 # geometry now from the scan


def test_opening_on_a_stub_wall_without_a_center_point(house, tmp_path):
    scan = make_scan()
    scan["floorPlan"]["doors"].append({"wallID": "wall-stub", "width": 4.0, "height": 80.0, "offsetFromWallStart": 3.0})
    room = run(house, _write(tmp_path, scan))
    door = by_id(room["openings"])["scanned-w3-door1"]
    assert door["offset"] == pytest.approx(1.0, abs=0.05)              # 3 in along the stub, from the same corner


def test_a_box_on_the_wall_keeps_its_height_off_the_floor(house, scan_files, tmp_path):
    zones = tmp_path / "zones.yaml"                                   # no kitchen zone, so storage stays an object
    zones.write_text(yaml.safe_dump({"zones": [{"id": "scanned-den", "name": "Den", "kind": "living",
                                                "polygon": [[0, 0], [180, 0], [180, 240], [0, 240]]}]}))
    room = run(house, *scan_files, "--zones-from", str(zones))
    by_label = {o["label"]: o for o in room["objects"]}
    assert by_label["RoomPlan Storage1"]["mount_height"] == pytest.approx(54, abs=0.01)
    assert "mount_height" not in by_label["RoomPlan Storage0"]         # standing on the floor
    assert validate(house).errors == []


def test_reimport_keeps_soffits(house, scan_files):
    run(house, *scan_files)
    path = house / "rooms/scanned.yaml"
    room = yaml.safe_load(path.read_text())
    room["soffits"] = [{"id": "scanned-soffit", "polygon": [[0, 0], [20, 0], [20, 60], [0, 60]], "bottom": 84}]
    path.write_text(yaml.safe_dump(room))
    assert run(house, *scan_files)["soffits"] == room["soffits"]


def test_reimport_keeps_a_measured_offset_and_the_overhang(house, scan_files):
    run(house, *scan_files)
    path = house / "rooms/scanned.yaml"
    room = yaml.safe_load(path.read_text())
    room["openings"][0]["offset"] = measured(25)
    next(f for f in room["fixtures"] if f["kind"] == "island")["overhang"] = {"e": 12}
    path.write_text(yaml.safe_dump(room))
    again = run(house, *scan_files)
    assert again["openings"][0]["offset"]["v"] == 25
    assert next(f for f in again["fixtures"] if f["kind"] == "island")["overhang"] == {"e": 12}
