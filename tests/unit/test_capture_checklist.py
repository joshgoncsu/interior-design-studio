"""Unit tests for scripts/capture_checklist.py on the synthetic sample house."""

import json
import re

import pytest

from conftest import SAMPLE, edit_yaml, measured

import capture_checklist as cc

TARGET = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*([.][a-z_]+|:[a-z0-9]+(-[a-z0-9]+)*)$")  # measurement schema


def items_by_what(model, room="kitchen", **kw):
    return {it["what"]: it for it in cc.build(model, room, **kw)["items"]}


def test_targets_fit_the_measurement_schema():
    for it in cc.build(SAMPLE, "kitchen")["items"]:
        assert it["targets"] and all(TARGET.match(t) for t in it["targets"]), it


def test_island_aisles_measure_to_the_facing_fixture(house):
    (house / "measurements/tape-sample-1.yaml").unlink()   # nothing taped yet
    items = items_by_what(house)
    east = items["Island east side to range"]
    assert east["current"] == {"kitchen:island-east-aisle": 40.0}  # the sample's deliberate 40 in aisle
    assert "oven door face" in east["where"]
    north = items["Island north side to sink"]
    assert north["current"]["kitchen:island-north-aisle"] == pytest.approx(42.0)


def test_taped_targets_are_not_asked_again():
    # the sample's tape session already has the north aisle (c6) and the passage width (c4)
    targets = {t for it in cc.build(SAMPLE, "kitchen")["items"] for t in it["targets"]}
    assert "kitchen:island-north-aisle" not in targets
    assert "kitchen-w4-door1.width" not in targets
    assert "kitchen:island-east-aisle" in targets


def test_doorway_widths_are_listed_for_the_zone(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    passage = next(it for it in cc.build(house, "kitchen")["items"] if it["what"].startswith("Open passage on wall W4"))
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
    assert not {"Island size and height", "Island size", "Island height"} & set(items_by_what(house))


def test_zone_focus_limits_the_list(house):
    # focus on the seating strip: no counters there, so no aisle or island items
    items = items_by_what(house, zone_id="kitchen-eat")
    assert not any("Island" in w for w in items)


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
    passage = next(it for it in cc.build(house, "kitchen")["items"] if it["what"].startswith("Open passage"))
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
    east = items_by_what(house)["Island east side to range"]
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
    isl = items_by_what(house)["Island height"]          # the title follows what is left to measure
    assert isl["targets"] == ["kitchen-island.height"]
    assert isl["where"] == "Floor to the top of the countertop."
