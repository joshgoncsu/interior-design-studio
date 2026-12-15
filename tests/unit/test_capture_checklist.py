"""Unit tests for scripts/capture_checklist.py on the synthetic sample house."""

import json
import re

import yaml

import pytest

from conftest import SAMPLE, edit_yaml, measured

import capture_checklist as cc

TARGET = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*([.][a-z_]+([.][nesw])?|:[a-z0-9]+(-[a-z0-9]+)*)$")  # measurement schema


def items_by_what(model, room="kitchen", **kw):
    return {it["what"]: it for it in cc.build(model, room, **kw)["items"]}


def test_targets_fit_the_measurement_schema():
    for it in cc.build(SAMPLE, "kitchen")["items"]:
        assert it["targets"] and all(TARGET.match(t) for t in it["targets"]), it


def test_island_aisles_measure_to_the_facing_fixture(house):
    (house / "measurements/tape-sample-1.yaml").unlink()   # nothing taped yet
    items = items_by_what(house)
    east = items["The island's east side to the range on wall W2"]
    assert east["current"] == {"kitchen:island-east-aisle": 40.0}  # the sample's deliberate 40 in aisle
    assert "oven door face of the range on wall W2" in east["where"]
    north = items["The island's north side to the sink on wall W3"]
    assert north["current"]["kitchen:island-north-aisle"] == pytest.approx(42.0)


def test_taped_targets_are_not_asked_again():
    # the sample's tape session already has the north aisle (c6) and the passage width (c4)
    targets = {t for it in cc.build(SAMPLE, "kitchen")["items"] for t in it["targets"]}
    assert "kitchen:island-north-aisle" not in targets
    assert "kitchen-w4-door1.width" not in targets
    assert "kitchen:island-east-aisle" in targets


def test_doorway_widths_are_listed_for_the_zone(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    passage = next(it for it in cc.build(house, "kitchen")["items"] if it["what"].startswith("Width of the passage to the dining room on wall W4"))
    assert passage["targets"] == ["kitchen-w4-door1.width"]
    assert passage["rules"] == ["KIT-04"]
    assert "next to the wall behind the sink" in passage["what"]  # a landmark on the neighbouring wall


def test_wall_blocked_by_a_tall_item_says_how_to_measure(house):
    # a 70 in pantry against the north wall pushes that wall down the list and changes the advice
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["fixtures"].append(
        {"id": "kitchen-pantry", "kind": "pantry", "wall": "kitchen-w3", "offset": 0, "width": 20, "depth": 24, "height": 84}))
    walls = [it for it in cc.build(house, "kitchen")["items"] if it["what"].startswith("Wall")]
    w3 = next(it for it in walls if "W3" in it["what"])
    assert "laser" in w3["where"] and "pantry" in w3["where"]


def test_h_confidence_value_drops_out(house):
    def tape_the_island(d):
        isl = next(f for f in d["fixtures"] if f["id"] == "kitchen-island")
        for k in ("width", "depth", "height"):
            isl[k] = measured(isl[k])
    edit_yaml(house / "rooms/kitchen.yaml", tape_the_island)
    assert not {"Size and height of the island", "Size of the island", "Height of the island"} & set(items_by_what(house))


def test_zone_focus_limits_the_list(house):
    # focus on the seating strip: no counters there, so no aisle or island items
    items = items_by_what(house, zone_id="kitchen-eat")
    assert not any("island" in w for w in items)


def test_unknown_zone_is_an_error():
    with pytest.raises(SystemExit):
        cc.build(SAMPLE, "kitchen", "kitchen-attic")


def test_cli_formats(capsys):
    assert cc.main([str(SAMPLE), "--room", "kitchen", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["room"] == "kitchen" and data["minutes"] <= 15
    assert cc.main([str(SAMPLE), "--room", "kitchen"]) == 0
    assert capsys.readouterr().out.startswith("Capture checklist:")
    with pytest.raises(SystemExit):
        cc.main([str(SAMPLE), "--room", "kitchen", "--max", "11"])


def test_doorway_note_is_shown_briefly(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: d["openings"][1].update(notes="Leads to the garage (owner, 2026-01-11). Self-closer is broken."))
    passage = next(it for it in cc.build(house, "kitchen")["items"] if it["what"].startswith("Width of the passage"))
    assert passage["what"].endswith(": leads to the garage")


def test_sink_elsewhere_in_the_room_is_not_missing(house):
    # focus on the seating pocket: the sink is outside it but in the room, so it isn't "missing"
    assert not any("Sink location" in w for w in items_by_what(house, zone_id="kitchen-eat"))


def test_aisle_confidence_follows_position_and_depth(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    def tape_widths_only(d):
        for f in d["fixtures"]:
            if f["id"] in ("kitchen-island", "kitchen-range"):
                f["width"] = measured(f["width"])
    edit_yaml(house / "rooms/kitchen.yaml", tape_widths_only)
    east = items_by_what(house)["The island's east side to the range on wall W2"]
    assert east["conf"] == "M"      # widths are taped, but where the island sits still comes from the scan


def test_wall_running_past_the_zone_is_offered(house):
    # shrink the cooking zone so it stops 24 in short of the north wall: W2 and W4 now run past it
    (house / "measurements/tape-sample-1.yaml").unlink()   # W2 is taped in the sample session
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["zones"][0].update(
        polygon=[[0, 0], [42, 0], [42, 42], [102, 42], [102, 0], [168, 0], [168, 120], [0, 120]]))
    walls = [it for it in cc.build(house, "kitchen")["items"] if it["what"].startswith("Wall")]
    assert {w["targets"][0] for w in walls} == {"kitchen-w2.length", "kitchen-w4.length"}  # GT-02 needs two


def test_partly_taped_item_only_asks_for_the_rest(house):
    edit_yaml(house / "measurements/tape-sample-1.yaml", lambda d: d["checks"].extend([
        {"id": "c8", "target": "kitchen-island.width", "value": 60.25},
        {"id": "c9", "target": "kitchen-island.depth", "value": 36}]))
    isl = items_by_what(house)["Height of the island"]          # the title follows what is left to measure
    assert isl["targets"] == ["kitchen-island.height"]
    assert isl["where"] == "Floor to the top of the countertop."


# --------------------------------------------------------------------------- missing data the rules need (DOOR-01, KIT-13 SKIPs)

def _items(house, **kw):
    return cc.build(house, "kitchen", **kw)["items"]


def _drop_swing(d):
    next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1").pop("swing")


def test_door_with_no_swing_becomes_a_capture_item(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml", _drop_swing)
    (it,) = [i for i in _items(house) if i["targets"] == ["kitchen-w1-door1.swing"]]
    assert it["rules"] == ["DOOR-01"] and it["conf"] is None and it["entities"] == ["kitchen-w1-door1"]
    assert it["where"].startswith("Which way does the door to the outside on wall W1")
    assert "open (into this room or away)" in it["where"]
    assert it["where"].endswith("which side is the hinge as you face it from the kitchen?")


def test_appliance_with_no_door_data_becomes_a_capture_item(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-dishwasher").pop("door"))
    (it,) = [i for i in _items(house) if i["targets"] == ["kitchen-dishwasher.door"]]
    assert it["rules"] == ["KIT-13"] and it["conf"] is None
    assert it["where"].startswith("Dishwasher on wall W3") and "side-hinged on the left or right as you face it" in it["where"] and "fully open" in it["where"]
    assert "kitchen-dishwasher" not in it["where"]


def test_a_wine_cooler_with_no_door_data_becomes_a_capture_item(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: (lambda f: (f.update(kind="wine-cooler"), f.pop("door")))(next(f for f in d["fixtures"] if f["id"] == "kitchen-dishwasher")))
    (it,) = [i for i in _items(house) if i["targets"] == ["kitchen-dishwasher.door"]]
    assert it["rules"] == ["KIT-13"] and "fully open" in it["where"]
    assert it["what"].startswith("Door of the wine cooler on wall W3") and it["where"].startswith("Wine cooler on wall W3")


def test_door_type_without_a_depth_still_asks_and_type_none_does_not(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-range").update(door={"type": "drop-down"}))
    assert any(i["targets"] == ["kitchen-range.door"] for i in _items(house))
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-range").update(door={"type": "none"}))
    assert not any(i["targets"] == ["kitchen-range.door"] for i in _items(house))


def test_recorded_door_data_settles_the_items():
    targets = {t for i in cc.build(SAMPLE, "kitchen")["items"] for t in i["targets"]}
    assert not {t for t in targets if t.endswith(".swing") or t.endswith(".door")}


def test_missing_data_items_sit_above_ordinary_low_confidence_items_and_below_scan_review_items(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml", _drop_swing)
    items = _items(house)
    mine = next(n for n, i in enumerate(items) if i["targets"] == ["kitchen-w1-door1.swing"])
    assert all(i["conf"] is None for i in items[:mine + 1]) and any(i["conf"] for i in items[mine + 1:])
    reviewed = _items(house, scan_review=True)
    pos = {t: n for n, i in enumerate(reviewed) for t in i["targets"]}
    scan = [n for n, i in enumerate(reviewed) if any(r.startswith("SCAN-") for r in i["rules"])]
    assert scan and max(scan) < pos["kitchen-w1-door1.swing"]


def test_a_medium_confidence_scan_review_item_still_ranks_above_missing_data(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml", _drop_swing)
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(height=39))
    reviewed = _items(house, scan_review=True)
    scan = next(n for n, i in enumerate(reviewed) if "SCAN-04" in i["rules"])
    assert reviewed[scan]["conf"] == "M"
    assert scan < next(n for n, i in enumerate(reviewed) if i["targets"] == ["kitchen-w1-door1.swing"])


def test_the_owners_answer_in_the_room_file_removes_the_item_and_the_skip(house):
    import check_rules as cr
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml", _drop_swing)
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-dishwasher").pop("door"))
    asked = {t for i in _items(house) for t in i["targets"]}
    assert {"kitchen-w1-door1.swing", "kitchen-dishwasher.door"} <= asked
    def skips():
        return [f for f in cr.run(house, ["kitchen"])[0]["findings"] if f["severity"] == "SKIP" and f["rule"] in ("DOOR-01", "KIT-13")]
    assert {"DOOR-01", "KIT-13"} <= {f["rule"] for f in skips()}
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1").update(
        swing={"into": "this-room", "hinge": "left"}))
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-dishwasher").update(
        door={"type": "drop-down", "swing_depth": 24}))
    asked = {t for i in _items(house) for t in i["targets"]}
    assert not {t for t in asked if t.endswith((".swing", ".door"))}
    assert not [f for f in skips() if {"kitchen-w1-door1", "kitchen-dishwasher"} & set(f["entities"])]


def test_a_tape_measurement_does_not_settle_a_door_answer(house):
    from conftest import edit_yaml
    edit_yaml(house / "rooms/kitchen.yaml", _drop_swing)
    edit_yaml(house / "measurements/tape-sample-1.yaml", lambda d: d["checks"].append(
        {"id": "c9", "target": "kitchen-w1-door1.swing", "value": 1}))
    assert any(i["targets"] == ["kitchen-w1-door1.swing"] for i in _items(house))


def test_capture_names_for_duplicates_are_distinct(house):
    from conftest import edit_yaml

    def two(d):
        for f in d["fixtures"]:
            f.pop("door", None)
        d["fixtures"] += [{"id": f"kitchen-dw{i}", "kind": "dishwasher", "wall": "kitchen-w1", "offset": off, "width": w,
                           "depth": 24, "height": 34} for i, off, w in ((3, 120, 24), (4, 148, 18))]
    edit_yaml(house / "rooms/kitchen.yaml", two)
    asks = [i["where"].split(":")[0] for i in _items(house) if i["rules"] == ["KIT-13"]]
    assert len(asks) == len(set(asks)) >= 4


def test_many_missing_data_items_keep_the_cap_of_ten(house):
    from conftest import edit_yaml

    def many(d):
        d["openings"] += [{"id": f"kitchen-w1-extra{i}", "kind": "door", "wall": "kitchen-w1", "offset": 60 + 8 * i, "width": 6}
                          for i in range(14)]
        for f in d["fixtures"]:
            f.pop("door", None)
    edit_yaml(house / "rooms/kitchen.yaml", many)
    items = _items(house)
    assert len(items) == 10
    ranks = [(i["conf"] is not None) for i in items]
    assert ranks == sorted(ranks)


# --------------------------------------------------------------------------- kitchen scope gates the kitchen items (SPEC §8.2)

GATED = (".door", ".width", ".height", ".depth")      # appliance doors, doorway widths, island size


def _study(house, keep_kitchen_zone=False):
    """The kitchen's content in a room that is no kitchen (id and name say so; no zone is a kitchen zone)."""
    import shutil
    src = house / "rooms/kitchen.yaml"

    def make(d):
        d["id"], d["name"] = "study", "Study"
        if not keep_kitchen_zone:
            for z in d["zones"]:
                z["kind"] = "living"
        for f in d["fixtures"]:
            f.pop("door", None)
        d["fixtures"] = [f for f in d["fixtures"] if f["kind"] != "sink"]
        d["openings"][1]["width"] = 30   # a doorway whose width isn't taped
    shutil.copy(src, house / "rooms/study.yaml")
    edit_yaml(house / "rooms/study.yaml", make)
    (house / "measurements/tape-sample-1.yaml").unlink()


def _kinds(items):
    out = set()
    for i in items:
        if "KIT-04" in i["rules"]:
            out.add("doorway")
        if i["rules"] == ["KIT-13"]:
            out.add("appliance door")
        if "KIT-07" in i["rules"] and i["conf"] is None:
            out.add("sink")
        if i["what"].startswith(("Size", "Height of the island", "Size and")) and "island" in i["what"]:
            out.add("island size")
    return out


def test_a_room_that_is_no_kitchen_gets_none_of_the_kitchen_items(house):
    _study(house)
    got = _kinds(cc.build(house, "study")["items"])
    assert got == set()
    assert any(i["what"].startswith("Wall") for i in cc.build(house, "study")["items"])    # the room's own items stay
    # the same content in a kitchen asks all of them
    edit_yaml(house / "rooms/study.yaml", lambda d: d.update(name="Study kitchen"))
    assert {"doorway", "appliance door", "sink", "island size"} <= _kinds(cc.build(house, "study")["items"])


def test_a_room_named_or_zoned_a_kitchen_is_in_scope_and_door_swings_are_not_gated(house):
    _study(house)
    assert any(i["rules"] == ["DOOR-01"] for i in cc.build(house, "study")["items"]) is False    # the door keeps its swing here
    edit_yaml(house / "rooms/study.yaml", lambda d: next(o for o in d["openings"] if o["kind"] == "door").pop("swing"))
    assert any(i["rules"] == ["DOOR-01"] for i in cc.build(house, "study")["items"])


def test_items_outside_the_kitchen_zone_are_not_asked_about(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    def laundry(d):
        # the dishwasher and the island stand in a laundry zone of the same room; the passage is out of the kitchen zone too
        d["zones"][0]["polygon"] = [[40, 0], [168, 0], [168, 100], [40, 100]]
        d["zones"].append({"id": "kitchen-laundry", "name": "Laundry", "kind": "laundry",
                           "polygon": [[0, 100], [168, 100], [168, 144], [0, 144]], "prov": d["zones"][0]["prov"]})
        for gone in ("kitchen-dishwasher", "kitchen-fridge"):
            next(f for f in d["fixtures"] if f["id"] == gone).pop("door")
        next(f for f in d["fixtures"] if f["id"] == "kitchen-dishwasher")["zone"] = "kitchen-laundry"
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island")["zone"] = "kitchen-laundry"
    edit_yaml(house / "rooms/kitchen.yaml", laundry)
    items = cc.build(house, "kitchen", zone_id=None)["items"]
    targets = {t for i in items for t in i["targets"]}
    assert "kitchen-dishwasher.door" not in targets                      # a laundry appliance is not a kitchen appliance
    assert not any(t.startswith("kitchen-island.") for t in targets)     # nor is an island standing in the laundry zone
    assert "kitchen-w4-door1.width" not in targets                       # the passage is further than 6 in from the kitchen zone
    assert "kitchen-fridge.door" in targets                              # the fridge is in the kitchen zone: still asked


def _sink_zone(d):
    """The sink stands in a laundry zone of the same room, not in the kitchen zone."""
    d["zones"].append({"id": "kitchen-laundry", "name": "Laundry", "kind": "laundry",
                       "polygon": [[60, 100], [108, 100], [108, 144], [60, 144]], "prov": d["zones"][0]["prov"]})
    next(f for f in d["fixtures"] if f["id"] == "kitchen-sink")["zone"] = "kitchen-laundry"


def test_a_sink_outside_the_kitchen_zone_does_not_stop_the_sink_item_and_the_checker_skips_the_same_way(house):
    import check_rules as cr
    def skips():
        return [f for f in cr.run(house, ["kitchen"])[0]["findings"] if f["severity"] == "SKIP" and f["rule"] == "KIT-07"]
    def asks():
        return [i for i in cc.build(house, "kitchen")["items"] if i["targets"] == ["kitchen:sink-center-offset"]]
    assert not asks() and not skips()                                    # the sample's sink is in the kitchen
    edit_yaml(house / "rooms/kitchen.yaml", _sink_zone)
    assert len(asks()) == 1 and len(skips()) == 1                        # both say: no sink in the kitchen
    assert asks()[0]["rules"] == skips()[0]["values"]["rules"]


def test_a_sink_with_no_footprint_is_no_sink_for_both_tools(house):
    # the checker's KIT-07 counts sinks that have a footprint in kitchen scope; the checklist asks the same shared function
    room = yaml.safe_load((house / "rooms/kitchen.yaml").read_text())
    from shapely.geometry import Polygon
    kitchen, ids = cc.kitchen_scope(room, Polygon(room["polygon"]))
    sink = next(f for f in room["fixtures"] if f["kind"] == "sink")
    assert cc.kitchen_fixtures([sink], {sink["id"]: None}, kitchen, ids, "sink") == []
    assert cc.missing_sink(room, [sink], {sink["id"]: None}, (kitchen, ids))


def test_no_kitchen_scope_no_sink_item(house):
    _study(house)
    assert not any(i["targets"] == ["study:sink-center-offset"] for i in cc.build(house, "study")["items"])


def test_the_checkers_kitchen_items_are_the_checklists(house):
    import check_rules as cr
    rooms = cr.load_model(house)[1]
    ctx = cr.Ctx(rooms["kitchen"], rooms, {}, {}, {}, 1.0)
    got = {f["id"] for f in cr.kitchen_items(ctx)}
    mine = {f["id"] for f in cc.kitchen_fixtures(ctx.fixtures, ctx.shapes, ctx.kitchen, ctx.kitchen_zone_ids)}
    assert got == mine and "kitchen-island" in got
