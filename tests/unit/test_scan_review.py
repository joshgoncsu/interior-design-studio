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
    assert "has measured values" in details["kitchen-w3-win1"]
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



# --------------------------------------------------------------------------- review round 2

def test_same_kind_built_ins_on_one_wall_are_told_apart(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-base-n2"], 1.5, 2.5))
    rv = sr.review(house, "kitchen")
    names = [t.what for t in rv.tape if t.rules and t.rules != ["SCAN-01"]]
    assert len(names) == 2 and len(set(names)) == 2
    n1 = next(t.what for t in rv.tape if "kitchen-base-n1" in t.entities)
    n2 = next(t.what for t in rv.tape if "kitchen-base-n2" in t.entities)
    # facing wall W3, the east cabinet (offset 24) is on the right: the namer's names, as the checker says them
    assert n1.startswith("The right base cabinet on wall W3") and n2.startswith("The left base cabinet on wall W3")
    # a lone item is named the way the checker names it
    c = sr.context(house, "kitchen")
    assert c.nm("kitchen-sink") == "the sink on wall W3"


def test_wall_cabinets_over_the_fridge_or_range_are_named_by_what_they_hang_over(house):
    def two(d):
        d["fixtures"].append({"id": "kitchen-wall-e1", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 6,
                              "width": 36, "depth": 12, "height": 30, "mount_height": 54})
        d["fixtures"].append({"id": "kitchen-wall-e2", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 100,
                              "width": 36, "depth": 12, "height": 30, "mount_height": 54})
    edit_yaml(house / "rooms/kitchen.yaml", two)
    c = sr.context(house, "kitchen")
    assert c.nm("kitchen-wall-e1") == "the wall cabinet over the fridge"
    assert c.nm("kitchen-wall-e2").startswith("the left wall cabinet on wall W2")     # the other is told by its place in line
    assert len({c.nm(i) for i in ("kitchen-wall-e1", "kitchen-wall-e2")}) == 2


def test_rescan_reasons_and_bump_out_questions_tell_twins_apart(house):
    def odd(d):
        place(d, RUN_W3, 1.5, 2.5)                       # four doubtful built-ins on W3: a rescan request
        next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n2")["position"][1] += 5.5   # reaches 3 in into w3
    edit_yaml(house / "rooms/kitchen.yaml", odd)
    rv = sr.review(house, "kitchen")
    why = rv.rescans[0]["why"]
    assert "the right base cabinet on wall W3" in why and "the left base cabinet on wall W3" in why
    assert len(set(why.split("(", 1)[1].split(")")[0].split("; "))) == 4          # four different names
    q = next(q for q in rv.questions if q["about"] == "kitchen-base-n2")
    assert "the left base cabinet on wall W3" in q["question"]


def test_scan_03_uses_a_signed_distance(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1"], 0, -1.5))   # back 1.5 in into w3
    rv = sr.review(house, "kitchen")
    flag = next(f for f in rv.flags if f.code == "SCAN-03")
    assert "reaches 1.5 in into its wall" in flag.detail and "base cabinet on wall W3" in flag.detail and "stands" not in flag.detail and flag.ask == "tape"
    assert any("kitchen-base-n1" in t.entities for t in rv.tape)
    import shutil
    shutil.copytree(SAMPLE, house.parent / "house2")
    edit_yaml(house.parent / "house2/rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1"], 0, 2.5))
    flag = next(f for f in sr.review(house.parent / "house2", "kitchen").flags if f.code == "SCAN-03")
    assert "stands 2.5 in off its wall" in flag.detail


BAD_LESSONS = {
    "no id": {"id": None}, "numeric id": {"id": 7}, "missing id": {"id": "__drop__"},
    "width text": {"match": {"room": "kitchen", "opening_kind": "window", "center": [1, 2], "width_in": "wide"}},
    "center text": {"match": {"room": "kitchen", "opening_kind": "window", "center": ["a", "b"], "width_in": 40}},
    "center short": {"match": {"room": "kitchen", "opening_kind": "window", "center": [1], "width_in": 40}},
    "tol text": {"match": {"room": "kitchen", "opening_kind": "window", "center": [1, 2], "width_in": 40, "tol_in": "x"}},
    "room number": {"match": {"room": 3, "opening_kind": "window", "center": [1, 2], "width_in": 40}},
    "kind list": {"match": {"room": "kitchen", "opening_kind": ["window"], "center": [1, 2], "width_in": 40}},
    "match list": {"match": [1, 2]},
}


def test_lessons_with_the_wrong_types_are_reported_not_crashed_on(house):
    import build_snapshot as bs
    entries = []
    for key, change in BAD_LESSONS.items():
        entry = tv_lesson([120.0, 0.0], 40)
        entry.update(change)
        if entry.get("id") == "__drop__":
            del entry["id"]
        assert sr.lesson_problem(entry), key
        entries.append(entry)
    entries.append("not a mapping")
    lessons(house, *entries)
    rv = sr.review(house, "kitchen")
    assert len([f for f in rv.flags if f.code == "LESSON"]) == len(entries) and rv.lessons == []
    assert cc.build(house, "kitchen", scan_review=True)["items"]
    assert bs.build(house, built="2026-01-12")["checklists"]["kitchen"]["items"]
    assert sr.lesson_problem(tv_lesson([120.0, 0.0], 40)) is None


def test_zone_focus_needs_a_real_stretch_of_wall_not_a_touching_end(house):
    def zone(d):                      # a sliver that reaches within 6 in of w2 along only about 9 in of it
        next(z for z in d["zones"] if z["id"] == "kitchen-eat")["polygon"] = [[110, 60], [110, 100], [164, 100]]
    edit_yaml(house / "rooms/kitchen.yaml", zone)
    focus = cc.build(house, "kitchen", zone_id="kitchen-eat", scan_review=True)
    assert not [it for it in focus["items"] if it["rules"] == ["SCAN-01"]]
    # the sample's own seating zone, which sits on wall w1, still gets w1's items
    def wide(d):
        next(z for z in d["zones"] if z["id"] == "kitchen-eat")["polygon"] = [[110, 60], [110, 100], [168, 100]]
    edit_yaml(house / "rooms/kitchen.yaml", wide)       # now it runs the full width to w2
    assert [it for it in cc.build(house, "kitchen", zone_id="kitchen-eat", scan_review=True)["items"]
            if it["rules"] == ["SCAN-01"]]


def test_an_item_that_gives_up_a_target_stops_asking_for_it(house):
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(height=38.5))
    merged = cc.build(house, "kitchen", scan_review=True)
    size = next(it for it in merged["items"] if it["what"] == "Size of the island")     # no longer "and height"
    assert "kitchen-island.height" not in size["targets"]
    assert "top of the countertop" not in size["where"] and "height" not in size["where"].lower()
    assert size["where"] == "Countertop length, then countertop width."
    assert "parts" not in size and "tail" not in size and "what_parts" not in size
    # the wall-to-face item (left and right ends) drops one end the same way
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1"], 0, 2.5))
    it = next(t for t in sr.review(house, "kitchen").tape if "kitchen-base-n1" in t.entities)
    assert "left end, then" in it.where and "(two numbers)" in it.where
    it.drop_targets({"kitchen:base-n1-wall-to-face-left"})
    assert it.where == "Measure from the wall to the front of the doors at the right end."
    assert it.targets == ["kitchen:base-n1-wall-to-face-right"]


def answers(house, *entries, raw=None):
    (house / "decisions").mkdir(exist_ok=True)
    path = house / "decisions/scan-answers.yaml"
    path.write_text(raw if raw is not None else yaml.safe_dump({"answers": list(entries)}))


def fireplace_window(d):
    d["fixtures"].append({"id": "kitchen-fireplace", "kind": "fireplace", "wall": "kitchen-w1", "offset": 60,
                          "width": 50, "depth": 20, "height": 50})
    d["openings"].append({"id": "kitchen-w1-win9", "kind": "window", "wall": "kitchen-w1", "offset": 65,
                          "width": 40, "sill": 56, "head": 90})


def test_an_answered_fact_question_is_not_asked_again(house):
    edit_yaml(house / "rooms/kitchen.yaml", fireplace_window)
    assert len(sr.review(house, "kitchen").questions) == 1
    answers(house, {"about": "kitchen-w1-win9", "check": "SCAN-05", "answer": "A real window",
                    "date": "2026-01-13", "source": "ev-tape-sample"})
    rv = sr.review(house, "kitchen")
    assert rv.questions == [] and sr.to_cards(rv) == []
    flag = next(f for f in rv.flags if f.where == "kitchen-w1-win9")
    assert flag.severity == "INFO" and flag.ask == "none" and "answered 2026-01-13: A real window" in flag.detail
    # an unquoted YAML date works too, and an answer about something else doesn't settle this one
    answers(house, raw="answers:\n  - {about: kitchen-w1-win9, check: SCAN-05, answer: A TV, date: 2026-01-13, source: ev-x}\n")
    assert sr.review(house, "kitchen").questions == []
    answers(house, {"about": "kitchen-w1-win9", "check": "SCAN-04", "answer": "x", "date": "2026-01-13", "source": "e"})
    assert len(sr.review(house, "kitchen").questions) == 1


def test_bad_answer_entries_become_warnings_not_crashes(house):
    edit_yaml(house / "rooms/kitchen.yaml", fireplace_window)
    good = {"about": "kitchen-w1-win9", "check": "SCAN-05", "answer": "A real window", "date": "2026-01-13", "source": "e"}
    answers(house, "oops", {**good, "about": 5}, {**good, "date": "last week"}, {**good, "answer": ""},
            {k: v for k, v in good.items() if k != "source"}, good)
    rv = sr.review(house, "kitchen")
    assert len([f for f in rv.flags if f.code == "ANSWER"]) == 5 and all(f.severity == "WARN" for f in rv.flags if f.code == "ANSWER")
    assert rv.questions == []                              # the one good entry still counts
    for raw in ("answers: [unclosed", "answers: 7\n", "- just\n- a list\n"):
        answers(house, raw=raw)
        rv = sr.review(house, "kitchen")
        assert [f.code for f in rv.flags if f.code == "ANSWER"] == ["ANSWER"] and len(rv.questions) == 1


# --------------------------------------------------------------------------- one ask per measurement (no mesh)

def off_wall_deep_cabinet(d):
    """The wall cabinet is 18 in deep (usual 11-15) and stands 1 in off its wall: its wall-to-front-face is 19 in, a
    SCAN-04 depth ask and a SCAN-03 wall-to-face item that both ask the left-end reading."""
    next(f for f in d["fixtures"] if f["id"] == "kitchen-wall-n2")["depth"] = 18
    place(d, ["kitchen-wall-n2"], 0.0, 1.0)


LEFT, RIGHT = "kitchen:wall-n2-wall-to-face-left", "kitchen:wall-n2-wall-to-face-right"


def test_a_depth_that_is_also_a_wall_to_face_end_is_asked_once(tmp_path):
    import shutil
    house = tmp_path / "house"
    shutil.copytree(SAMPLE, house)
    edit_yaml(house / "rooms/kitchen.yaml", off_wall_deep_cabinet)
    rv = sr.review(house, "kitchen")
    assert {"SCAN-03", "SCAN-04"} <= {f.code for f in rv.flags if f.where == "kitchen-wall-n2"}
    assert not [t for t in rv.tape if t.rules == ["SCAN-04"]]                       # no separate depth item
    item = next(t for t in rv.tape if LEFT in t.targets)
    assert item.targets == [LEFT, RIGHT]                                             # canonical names, never `.depth`
    assert {"SCAN-03", "SCAN-04"} <= set(item.rules)
    assert item.current == {LEFT: 19.0, RIGHT: 19.0}                                 # the wall to the front face, not the box depth
    assert "left end (the scan says 19.0 in there; usual is 11–15 in)" in item.where and "two numbers" in item.where
    assert item.where.endswith("square to the wall.")
    targets = [tg for t in rv.tape for tg in t.targets]
    assert len(targets) == len(set(targets))
    cl = cc.build(house, "kitchen", scan_review=True)
    assert len([i for i in cl["items"] if LEFT in i["targets"]]) == 1
    # taped under the depth name (an alias of the left end): the item asks the right end only, in words that still read
    tape(house, ("kitchen-wall-n2.depth", 18.0))
    after = sr.review(house, "kitchen")
    right = next(t for t in after.tape if RIGHT in t.targets)
    assert right.targets == [RIGHT] and "right end" in right.where and right.current == {RIGHT: 19.0}
    assert "left end" not in right.where and "two numbers" not in right.where and right.where.endswith(".")
    assert not [t for t in after.tape if LEFT in t.targets]
    assert [f for f in after.flags if f.code == "SCAN-04" and f.where == "kitchen-wall-n2"] == []


def test_a_depth_taped_as_the_left_wall_to_face_is_not_asked_again(tmp_path):
    import shutil
    house = tmp_path / "house"
    shutil.copytree(SAMPLE, house)
    edit_yaml(house / "rooms/kitchen.yaml", off_wall_deep_cabinet)
    tape(house, (LEFT, 18.0))
    rv = sr.review(house, "kitchen")
    assert not [t for t in rv.tape if LEFT in t.targets]
    assert "SCAN-04" not in {f.code for f in rv.flags if f.where == "kitchen-wall-n2"}


# ----------------------------------------------------------------- mutants that survived the phase-3 pass

def test_in_range_includes_both_ends_of_every_range():
    ranges = [(30.0, 36.0), (40.0, 42.0)]
    assert sr.in_range(30.0, ranges) and sr.in_range(36.0, ranges)        # lower and upper end
    assert sr.in_range(40.0, ranges) and sr.in_range(42.0, ranges)        # a later range too
    assert not sr.in_range(29.99, ranges) and not sr.in_range(36.01, ranges)
    assert not sr.in_range(38.0, ranges) and not sr.in_range(5.0, [])
    assert sr.in_range(7.0, [(7.0, 7.0)])                                  # a one-point range


def test_cap_capitalises_the_first_letter_only():
    assert sr.cap("the fridge") == "The fridge"
    assert sr.cap("aBC dEF") == "ABC dEF"
    assert sr.cap("") == "" and sr.cap("3 in") == "3 in"
