"""One namer for every capture and scan-review line (SPEC §8.2): the text names things only the way the rules checker and
the viewer do, with no IDs, no scanner labels, no commas inside a name and a wall hint at most once per line."""

import re
from collections import Counter

import pytest
import yaml

import capture_checklist as cc
import scan_review as sr
from conftest import SAMPLE, edit_yaml
from names import HINT, Namer
from test_scan_review import RUN_W3, fireplace_window, place


def lines_of(model, room_id="kitchen", scan_review=True) -> list[str]:
    """Every line of owner-facing text the capture checklist and the scan review produce for a room."""
    out: list[str] = []
    for kw in ({"scan_review": scan_review}, {"scan_review": scan_review, "zone_id": "kitchen-eat"}):
        out += [f"{i['what']} {i['where']}" for i in cc.build(model, room_id, **kw)["items"]]
    out += cc.to_markdown(cc.build(model, room_id, scan_review=scan_review)).splitlines()
    rv = sr.review(model, room_id)
    out += [f"{t.what} {t.where}" for t in rv.tape]
    out += [f"{f.detail}" for f in rv.flags]
    out += [q["question"] for q in rv.questions]
    out += [f"{r['how']} {r['why']}" for r in rv.rescans]
    # the flag lines of the text output lead with the model ID the flag is about (a data key, like reading names)
    out += [ln for ln in sr.to_markdown(rv).splitlines() if not ln.startswith(("Scan review:", "- INFO", "- WARN"))]
    return out


def check_lines(model, lines: list[str], room_id="kitchen") -> None:
    room = yaml.safe_load((model / "rooms" / f"{room_id}.yaml").read_text())
    namer = Namer(room, cc.room_names(model, room))
    ids = [e["id"] for k in ("walls", "openings", "fixtures", "objects", "zones") for e in room.get(k, [])]     # the room's own id is also its name
    labels = [e["label"] for k in ("fixtures", "objects") for e in room.get(k, []) if e.get("label")]
    names = set(namer.names.values())
    assert lines
    for line in lines:
        for ident in ids:
            assert not re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w-])", line), (ident, line)
        assert not any(label in line for label in labels), line
        assert not re.search(r"\d(st|nd|rd|th) from the corner|corner with wall|-in one\b", line), line     # the old scan-review wording
        assert all("," not in n for n in names)
        # a name is never cut by a comma that tells it from its twins ("the base cabinet on wall W3, 42-in one, 1st from ...")
        assert not re.search(r", (the )?(\d+-in one|\d(st|nd|rd|th) (from|one))", line), line
        hints = Counter(HINT.findall(line))
        assert all(c == 1 for c in hints.values()), (hints, line)


def test_the_sample_house_lines_are_named_by_the_namer(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    check_lines(house, lines_of(house))


def repeated_kinds(d):
    """Repeated kinds in one kitchen: twin base cabinets, two dishwashers, two islands, two windows on a wall, doors, hoods and
    wall cabinets over the fridge and range, a pantry against a wall, the fridge and range with no door data."""
    d["ceiling_height"] = 96
    d["fixtures"] += [
        {"id": "kitchen-base-s1", "kind": "base-cabinet", "wall": "kitchen-w1", "offset": 50, "width": 30, "depth": 24, "height": 36},
        {"id": "kitchen-base-s2", "kind": "base-cabinet", "wall": "kitchen-w1", "offset": 90, "width": 30, "depth": 24, "height": 36},
        {"id": "kitchen-dw3", "kind": "dishwasher", "wall": "kitchen-w1", "offset": 124, "width": 24, "depth": 24, "height": 34},
        {"id": "kitchen-dw4", "kind": "dishwasher", "wall": "kitchen-w4", "offset": 80, "width": 24, "depth": 24, "height": 34},
        {"id": "kitchen-island-2", "kind": "island", "position": [30, 100], "rotation": 0, "width": 40, "depth": 30, "height": 36},
        {"id": "kitchen-pantry", "kind": "pantry", "wall": "kitchen-w4", "offset": 110, "width": 20, "depth": 24, "height": 84},
        {"id": "kitchen-wall-e1", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 6, "width": 36, "depth": 12,
         "height": 30, "mount_height": 54},
        {"id": "kitchen-wall-e2", "kind": "wall-cabinet", "wall": "kitchen-w2", "offset": 100, "width": 36, "depth": 12,
         "height": 30, "mount_height": 54},
        {"id": "kitchen-hood", "kind": "hood", "wall": "kitchen-w2", "offset": 60, "width": 30, "depth": 20, "height": 20,
         "mount_height": 66},
        {"id": "kitchen-hood-2", "kind": "hood", "wall": "kitchen-w2", "offset": 130, "width": 30, "depth": 20, "height": 20,
         "mount_height": 66}]
    d["openings"] += [
        {"id": "kitchen-w3-win2", "kind": "window", "wall": "kitchen-w3", "offset": 10, "width": 30, "sill": 42, "head": 80,
         "operable": True, "to": "exterior"},
        {"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 150, "width": 14, "height": 80, "to": "exterior"},
        {"id": "kitchen-w4-door2", "kind": "door", "wall": "kitchen-w4", "offset": 100, "width": 24, "height": 80, "to": "dining"}]
    for f in d["fixtures"]:
        if f["id"] in ("kitchen-fridge", "kitchen-range", "kitchen-dishwasher"):
            f.pop("door", None)
    next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1").pop("swing")


def test_a_room_of_repeated_kinds_has_one_name_per_thing_in_every_line(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    edit_yaml(house / "rooms/kitchen.yaml", repeated_kinds)
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-base-n2"], 1.5, 2.5))
    lines = lines_of(house)
    check_lines(house, lines)
    # the wall cabinet over the fridge is found by that, the way scan review found it
    assert any("the wall cabinet over the fridge" in line for line in lines)


def test_scan_review_findings_and_questions_use_the_same_names(house):
    def odd(d):
        d["fixtures"].append({"id": "kitchen-chimney", "kind": "fireplace", "position": [100, 4], "rotation": 0,
                              "width": 50, "depth": 30, "height": 50})
        next(w for w in d["walls"] if w["id"] == "kitchen-w3")["height"] = 84
        place(d, RUN_W3, 1.5, 2.5)                                  # four doubtful built-ins on W3: a rescan request
        next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n2")["position"][1] += 5.5
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(height=38.5)
        next(f for f in d["fixtures"] if f["id"] == "kitchen-wall-n2")["mount_height"] = 70
    edit_yaml(house / "rooms/kitchen.yaml", odd)
    edit_yaml(house / "rooms/kitchen.yaml", fireplace_window)
    rv = sr.review(house, "kitchen")
    assert rv.rescans and rv.questions and {"SCAN-03", "SCAN-04", "SCAN-05"} <= rv.codes()
    check_lines(house, lines_of(house))
    namer = sr.context(house, "kitchen").namer
    why = rv.rescans[0]["why"]
    assert all(namer.name(i).split(" (")[0] in why for i in rv.rescans[0]["items"])
    window = namer.name("kitchen-w1-win9").split(" (")[0]
    assert any(window in q["question"] and namer.name("kitchen-fireplace").split(" (")[0] in q["question"] for q in rv.questions)


def test_the_mesh_run_items_use_the_namer_too(tmp_path):
    from test_scan_mesh import review
    rv = review(tmp_path, island_top=38.0)
    text = [f"{t.what} {t.where}" for t in rv.tape] + [f.detail for f in rv.flags]
    assert text and not any(re.search(r"\bwall-cabinet\b.*\bfrom the corner|-in one,", t) for t in text)
    assert any("island" in t and "the island" in t for t in text)
