"""Scan review (CAP-52, SPEC §6.2): flags built-ins, sizes and labels that don't fit normal building practice."""

import json
import math

import yaml

import capture_checklist as cc
import scan_review as sr
from conftest import SAMPLE, edit_yaml
from question_card import check_card
from validate import validate


def tape(house, *checks):
    """Record a tape session in a copy of the sample house."""
    (house / "measurements/tape-extra.yaml").write_text(yaml.safe_dump({
        "id": "tape-extra", "date": "2026-01-11", "method": "tape", "evidence": "ev-tape-sample",
        "checks": [{"id": f"x{i}", "target": t, "value": v} for i, (t, v) in enumerate(checks, 1)]}))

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


def test_two_doubtful_cabinets_become_tape_items_that_tape_can_settle(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-base-n2"], 1.5, 2.5))
    rv = sr.review(house, "kitchen")
    assert flags(rv, "SCAN-02") == flags(rv, "SCAN-03") == {"kitchen-base-n1", "kitchen-base-n2"}
    assert rv.rescans == []
    targets = {t for item in rv.tape for t in item.targets}
    assert {"kitchen:base-n1-wall-to-face-left", "kitchen:base-n1-wall-to-face-right"} <= targets
    # the owner tapes both ends of base-n1: the validator accepts the targets and the flags for it go away
    tape(house, ("kitchen:base-n1-wall-to-face-left", 24.75), ("kitchen:base-n1-wall-to-face-right", 24.75))
    assert not [f for f in validate(house).errors if "base-n1" in f.detail]
    rv = sr.review(house, "kitchen")
    assert "kitchen-base-n1" not in flags(rv, "SCAN-02") | flags(rv, "SCAN-03")
    assert "kitchen-base-n2" in flags(rv, "SCAN-03")


def test_small_tilts_and_gaps_pass(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, RUN_W3, 0.3, 0.4))
    rv = sr.review(house, "kitchen")
    assert not flags(rv, "SCAN-02") and not flags(rv, "SCAN-03")


def test_corner_cabinets_set_at_an_angle_are_not_tilt(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1"], 45, 0))
    assert "kitchen-base-n1" not in flags(sr.review(house, "kitchen"), "SCAN-02")


def test_an_item_poking_into_the_next_wall_is_still_checked_against_its_own(house):
    def poke(d):
        place(d, ["kitchen-base-n2"], 0, 3)                  # 3 in off w3 (y = 144) ...
        f = next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n2")
        f["position"][0] += 1                                # ... and 1 in into w2 (x = 168)
    edit_yaml(house / "rooms/kitchen.yaml", poke)
    assert "kitchen-base-n2" in flags(sr.review(house, "kitchen"), "SCAN-03")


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
                f["height"] = 38.5          # between counter and bar height
            if f["id"] == "kitchen-wall-n2":
                f["mount_height"] = 70      # too high, unless it hangs over the fridge
    edit_yaml(house / "rooms/kitchen.yaml", sizes)
    rv = sr.review(house, "kitchen")
    assert flags(rv, "SCAN-04") == {"kitchen-island", "kitchen-wall-n2"}
    island = next(t for t in rv.tape if t.targets == ["kitchen-island.height"])
    assert island.current == {"kitchen-island.height": 38.5}
    assert island.where.startswith("Floor to the top of the countertop")
    # taped: settled, not asked again
    tape(house, ("kitchen-island.height", 38.5))
    assert "kitchen-island" not in flags(sr.review(house, "kitchen"), "SCAN-04")

    def bar(d):
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island")["height"] = 42
    edit_yaml(house / "rooms/kitchen.yaml", bar)
    assert "kitchen-island" not in flags(sr.review(house, "kitchen"), "SCAN-04")


def test_wall_cabinets_over_the_fridge_or_range_may_hang_high(house):
    def over(d):
        d["fixtures"].append({"id": "kitchen-wall-e0", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 6,
                              "width": 36, "depth": 24, "height": 15, "mount_height": 70})
        d["fixtures"].append({"id": "kitchen-wall-e9", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 60,
                              "width": 30, "depth": 12, "height": 18, "mount_height": 66})
    edit_yaml(house / "rooms/kitchen.yaml", over)
    assert not {"kitchen-wall-e0", "kitchen-wall-e9"} & flags(sr.review(house, "kitchen"), "SCAN-04")


def test_a_window_over_the_fireplace_becomes_a_fact_question(house):
    def fireplace(d):
        d["fixtures"].append({"id": "kitchen-fireplace", "kind": "fireplace", "wall": "kitchen-w1", "offset": 60,
                              "width": 50, "depth": 20, "height": 50})
        d["openings"].append({"id": "kitchen-w1-win9", "kind": "window", "wall": "kitchen-w1", "offset": 65,
                              "width": 40, "sill": 56, "head": 90})
        d["openings"].append({"id": "kitchen-w1-win8", "kind": "window", "wall": "kitchen-w1", "offset": 120,
                              "width": 30, "sill": 40, "head": 80})          # beside the fireplace, not over it
    edit_yaml(house / "rooms/kitchen.yaml", fireplace)
    rv = sr.review(house, "kitchen")
    assert flags(rv, "SCAN-05") == {"kitchen-w1-win9"}
    cards = sr.to_cards(rv)
    assert len(cards) == 1 and check_card(cards[0]) == []
    q = cards[0]["questions"][0]
    assert q["fact"] is True and not any("Recommended" in o["label"] for o in q["options"])


def test_items_through_walls_and_short_walls_are_asked_about(house):
    def odd(d):
        d["fixtures"].append({"id": "kitchen-fireplace", "kind": "fireplace", "position": [100, 4], "rotation": 0,
                              "width": 50, "depth": 30, "height": 50})       # 11 in past wall w1 (y = 0)
        next(w for w in d["walls"] if w["id"] == "kitchen-w3")["height"] = 84
        place(d, ["kitchen-base-n1"], 0, 0)
        next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n1")["position"][1] += 3   # 3 in into w3
    edit_yaml(house / "rooms/kitchen.yaml", odd)
    rv = sr.review(house, "kitchen")
    assert {"kitchen-fireplace", "kitchen-w3", "kitchen-base-n1"} <= flags(rv, "SCAN-05")
    assert {q["header"] for q in rv.questions} == {"Bump-out", "Soffit"}
    cabinet = next(q for q in rv.questions if q["about"] == "kitchen-base-n1")
    assert "base cabinet on wall W3" in cabinet["question"]            # says which one
    assert all(check_card(card) == [] for card in sr.to_cards(rv))


def lessons(house, *entries):
    (house / "decisions").mkdir(exist_ok=True)
    (house / "decisions/lessons.yaml").write_text(yaml.safe_dump({"lessons": list(entries)}))


def tv_lesson(center, width, **extra):
    return {"id": "lesson-tv", "date": "2026-01-12", "reapply_after_reimport": True, "kind": "scan-label",
            "action": "remove-opening", **extra,
            "match": {"room": "kitchen", "opening_kind": "window", "center": center, "width_in": width, "tol_in": 6}}


def test_lessons_are_reapplied_after_a_reimport(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["openings"].append(
        {"id": "kitchen-w1-win7", "kind": "window", "wall": "kitchen-w1", "offset": 100, "width": 40,
         "sill": 56, "head": 90}))                                    # what a re-import "brought back"
    lessons(house, tv_lesson([120.0, 0.0], 40))
    room_file = house / "rooms/kitchen.yaml"
    header = [line for line in room_file.read_text().splitlines() if line.startswith("#")][:1]
    rv = sr.review(house, "kitchen")
    assert flags(rv, "LESSON") == {"kitchen-w1-win7"}
    assert sr.main([str(house), "--room", "kitchen", "--apply-lessons"]) == 0
    room = yaml.safe_load(room_file.read_text())
    assert all(o["id"] != "kitchen-w1-win7" for o in room["openings"])
    assert room_file.read_text().splitlines()[:len(header)] == header     # the leading comment stays on top
    assert "LESSON" not in sr.review(house, "kitchen").codes()
    assert validate(house).errors == []


def test_lessons_never_remove_taped_openings_or_act_without_an_action(house):
    lessons(house, tv_lesson([84.0, 144.0], 48),                       # matches kitchen-w3-win1, which is taped
            {**tv_lesson([84.0, 144.0], 48), "id": "lesson-size", "action": None, "kind": "scan-size"},
            {**tv_lesson([84.0, 144.0], 48), "id": "lesson-broken", "match": {"room": "kitchen"}})
    rv = sr.review(house, "kitchen")
    details = {f.where: f.detail for f in rv.flags if f.code == "LESSON"}
    assert "has tape values" in details["kitchen-w3-win1"]
    assert "action must be" in details["lesson-size"] and "match is missing" in details["lesson-broken"]
    assert rv.lessons == []
    assert sr.apply_lessons(house, "kitchen", rv) == 0


def test_checklist_puts_scan_items_first_without_duplicates(house):
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(height=38.5))
    plain = cc.build(house, "kitchen")
    merged = cc.build(house, "kitchen", scan_review=True)
    assert merged["items"][0]["rules"] == ["SCAN-01"]
    targets = [t for it in merged["items"] for t in it["targets"]]
    assert len(targets) == len(set(targets))
    plain_targets = {t for it in plain["items"] for t in it["targets"]}
    merged_targets = set(targets)
    assert "kitchen-island.height" in plain_targets and "kitchen-island.height" in merged_targets
    # the island-size item keeps asking for what the scan item doesn't: nothing is lost
    assert {"kitchen-island.width", "kitchen-island.depth"} <= merged_targets
    assert len(merged["items"]) <= cc.MAX_ITEMS


def test_cli_markdown_and_json(capsys):
    assert sr.main([str(SAMPLE), "--room", "kitchen"]) == 0
    assert "SCAN-01" in capsys.readouterr().out
    assert sr.main([str(SAMPLE), "--room", "kitchen", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["room"] == "kitchen" and data["flags"][0]["code"] == "SCAN-01"


def test_a_zone_focused_checklist_leaves_out_other_zones_scan_items(house):
    focus = cc.build(house, "kitchen", zone_id="kitchen-eat", scan_review=True)
    assert not [it for it in focus["items"] if it["rules"] == ["SCAN-01"]]     # the corner is in the cooking zone
    assert [it for it in cc.build(house, "kitchen", scan_review=True)["items"] if it["rules"] == ["SCAN-01"]]


def test_a_taped_corner_is_not_asked_again(house):
    tape(house, ("kitchen:corner-w2-w3-diagonal", 60.0))
    rv = sr.review(house, "kitchen")
    assert not [t for t in rv.tape if t.rules == ["SCAN-01"]]
    assert next(f for f in rv.flags if f.code == "SCAN-01").ask == "none"


def test_the_viewer_snapshot_carries_the_scan_items():
    import build_snapshot as bs
    items = bs.build(SAMPLE, built="2026-01-12")["checklists"]["kitchen"]["items"]
    corner = [it for it in items if it["rules"] == ["SCAN-01"]]
    assert len(corner) == 1 and set(corner[0]["entities"]) == {"kitchen-w2", "kitchen-w3"}

