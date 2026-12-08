"""Scan review (CAP-52, SPEC §6.2): flags built-ins, sizes and labels that don't fit normal building practice."""

import json
import math

import yaml

import capture_checklist as cc
import scan_review as sr
from conftest import SAMPLE, edit_yaml
from question_card import check_card
from validate import validate

RUN_W3 = ["kitchen-base-n1", "kitchen-sink", "kitchen-dishwasher", "kitchen-base-n2"]


def place(room: dict, ids: list[str], tilt: float, gap: float) -> None:
    """Turn wall + offset fixtures on wall kitchen-w3 (runs west along y = 144) into scanned boxes."""
    for f in room["fixtures"]:
        if f["id"] in ids:
            x = 168 - (f["offset"] + f["width"] / 2)
            y = 144 - gap - f["depth"] / 2
            f["position"], f["rotation"] = [x, y], 180 + tilt
            del f["offset"]


def flags(rv, code):
    return {f.where for f in rv.flags if f.code == code}


def test_wall_anchored_sample_only_gets_the_corner_check():
    rv = sr.review(SAMPLE, "kitchen")
    assert rv.codes() == {"SCAN-01"}
    corner = [t for t in rv.tape if t.rules == ["SCAN-01"]]
    assert len(corner) == 1 and set(corner[0].entities) == {"kitchen-w2", "kitchen-w3"}
    assert "60 in means square" in corner[0].where


def test_a_room_that_is_not_squared_gets_no_corner_check(house):
    def skew(d):
        w = next(w for w in d["walls"] if w["id"] == "kitchen-w2")
        w["to"] = [170.5, 144]          # 1° off the axis
    edit_yaml(house / "rooms/kitchen.yaml", skew)
    assert "SCAN-01" not in sr.review(house, "kitchen").codes()


def test_two_doubtful_cabinets_become_tape_items(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-base-n2"], 1.5, 2.5))
    rv = sr.review(house, "kitchen")
    assert flags(rv, "SCAN-02") == flags(rv, "SCAN-03") == {"kitchen-base-n1", "kitchen-base-n2"}
    assert rv.rescans == []
    targets = {t.targets[0] for t in rv.tape}
    assert {"kitchen-base-n1.wall_to_face", "kitchen-base-n2.wall_to_face"} <= targets


def test_small_tilts_and_gaps_pass(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, RUN_W3, 0.3, 0.4))
    rv = sr.review(house, "kitchen")
    assert not flags(rv, "SCAN-02") and not flags(rv, "SCAN-03")


def test_wall_cabinets_must_sit_tighter_than_base_cabinets(house):
    def hang(d):
        f = next(f for f in d["fixtures"] if f["id"] == "kitchen-wall-n2")
        f["position"], f["rotation"] = [168 - (126 + 21), 144 - 0.8 - 6], 180
        del f["offset"]
    edit_yaml(house / "rooms/kitchen.yaml", hang)
    assert "kitchen-wall-n2" in flags(sr.review(house, "kitchen"), "SCAN-03")    # 0.8 in > 0.5 in


def test_sizes_outside_the_usual_ranges(house):
    def sizes(d):
        for f in d["fixtures"]:
            if f["id"] == "kitchen-island":
                f["height"] = 38.1          # between counter and bar height
            if f["id"] == "kitchen-wall-n2":
                f["mount_height"] = 70      # too high, unless it hangs over the fridge
    edit_yaml(house / "rooms/kitchen.yaml", sizes)
    rv = sr.review(house, "kitchen")
    assert flags(rv, "SCAN-04") == {"kitchen-island", "kitchen-wall-n2"}
    island = next(t for t in rv.tape if t.targets == ["kitchen-island.height"])
    assert island.current == {"kitchen-island.height": 38.1}

    def bar(d):
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island")["height"] = 42
    edit_yaml(house / "rooms/kitchen.yaml", bar)
    assert "kitchen-island" not in flags(sr.review(house, "kitchen"), "SCAN-04")


def test_a_wall_cabinet_over_the_fridge_may_hang_high(house):
    def over_fridge(d):
        d["fixtures"].append({"id": "kitchen-wall-e0", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 6,
                              "width": 36, "depth": 24, "height": 15, "mount_height": 70})
    edit_yaml(house / "rooms/kitchen.yaml", over_fridge)
    assert "kitchen-wall-e0" not in flags(sr.review(house, "kitchen"), "SCAN-04")


def test_a_window_over_the_fireplace_becomes_a_fact_question(house):
    def fireplace(d):
        d["fixtures"].append({"id": "kitchen-fireplace", "kind": "fireplace", "wall": "kitchen-w1", "offset": 60,
                              "width": 50, "depth": 20, "height": 50})
        d["openings"].append({"id": "kitchen-w1-win9", "kind": "window", "wall": "kitchen-w1", "offset": 65,
                              "width": 40, "sill": 55, "head": 89})
    edit_yaml(house / "rooms/kitchen.yaml", fireplace)
    rv = sr.review(house, "kitchen")
    assert "kitchen-w1-win9" in flags(rv, "SCAN-05")
    card = sr.to_card(rv)
    assert check_card(card) == []
    q = card["questions"][0]
    assert q["fact"] is True and not any("Recommended" in o["label"] for o in q["options"])


def test_items_through_walls_and_short_walls_are_asked_about(house):
    def odd(d):
        d["fixtures"].append({"id": "kitchen-fireplace", "kind": "fireplace", "position": [100, 4], "rotation": 0,
                              "width": 50, "depth": 30, "height": 50})       # 11 in past wall w1 (y = 0)
        next(w for w in d["walls"] if w["id"] == "kitchen-w3")["height"] = 84
    edit_yaml(house / "rooms/kitchen.yaml", odd)
    rv = sr.review(house, "kitchen")
    assert {"kitchen-fireplace", "kitchen-w3"} <= flags(rv, "SCAN-05")
    headers = {q["header"] for q in rv.questions}
    assert headers == {"Bump-out", "Soffit"}
    assert check_card(sr.to_card(rv)) == []


def test_lessons_are_reapplied_after_a_reimport(house):
    lesson = {"lessons": [{"id": "lesson-tv", "date": "2026-01-12", "reapply_after_reimport": True, "kind": "scan-label",
                           "match": {"room": "kitchen", "opening_kind": "window", "center": [84.0, 144.0],
                                     "width_in": 48, "tol_in": 6}}]}
    (house / "decisions").mkdir(exist_ok=True)
    (house / "decisions/lessons.yaml").write_text(yaml.safe_dump(lesson))
    room_file = house / "rooms/kitchen.yaml"
    first_line = room_file.read_text().splitlines()[0]
    rv = sr.review(house, "kitchen")
    assert flags(rv, "LESSON") == {"kitchen-w3-win1"}
    assert sr.main([str(house), "--room", "kitchen", "--apply-lessons"]) == 0
    room = yaml.safe_load(room_file.read_text())
    assert all(o["id"] != "kitchen-w3-win1" for o in room["openings"])
    assert room_file.read_text().splitlines()[0] == first_line          # the file's header comment stays
    assert "LESSON" not in sr.review(house, "kitchen").codes()
    assert not [f for f in validate(house).errors if "kitchen-w3-win1" not in f.detail]


def test_checklist_puts_scan_items_first_without_duplicates(house):
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(height=38.1))
    plain = cc.build(house, "kitchen")
    merged = cc.build(house, "kitchen", scan_review=True)
    assert merged["items"][0]["rules"] == ["SCAN-01"]
    targets = [t for it in merged["items"] for t in it["targets"]]
    assert len(targets) == len(set(targets))
    plain_targets = {t for it in plain["items"] for t in it["targets"]}
    if "kitchen-island.height" in plain_targets:        # the island item already measures the height
        assert not any(it["rules"] == ["SCAN-04"] and it["targets"] == ["kitchen-island.height"] for it in merged["items"])
    assert len(merged["items"]) <= cc.MAX_ITEMS


def test_cli_markdown_and_json(capsys):
    assert sr.main([str(SAMPLE), "--room", "kitchen"]) == 0
    assert "SCAN-01" in capsys.readouterr().out
    assert sr.main([str(SAMPLE), "--room", "kitchen", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["room"] == "kitchen" and data["flags"][0]["code"] == "SCAN-01"
