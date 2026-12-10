"""Capture items for the data part 1b's rules SKIP on (SPEC §8.2): a fridge's door (KIT-05), a microwave's door type and
mounting height (KIT-15), a seating side's overhang (KIT-12) and a tall unit's height (KIT-11). Each is asked of the same
fixtures, by the same code, as the checker's SKIP; a tape check or an answer makes the SKIP go away."""

import json
import re
from pathlib import Path

import pytest
import yaml

import capture_checklist as cc
import check_rules as cr
from conftest import ENGINE_ROOT, edit_yaml, measured
from test_scan_review import tape
from validate import validate

TARGET = re.compile(json.loads((ENGINE_ROOT / "schema/measurement.schema.json").read_text())["properties"]["checks"]["items"]
                    ["properties"]["target"]["pattern"])
ROOM = "rooms/kitchen.yaml"


@pytest.fixture
def kitchen(house):
    (house / "measurements/tape-sample-1.yaml").unlink()
    return house


def items(house, **kw):
    return cc.build(house, "kitchen", **kw)["items"]


def asked(house, suffix=None):
    return {t for i in items(house) for t in i["targets"] if suffix is None or t.endswith(suffix)}


def skips(house, rule):
    return [f for f in cr.run(house, ["kitchen"])[0]["findings"] if f["severity"] == "SKIP" and f["rule"] == rule]


def microwave(d, **kw):
    """A microwave on the counter at the east end of the south wall with counter on one side only: KIT-15 can't say which side
    the handle is on, and only one side has 15 in."""
    d["fixtures"] += [
        {"id": "kitchen-base-s1", "kind": "base-cabinet", "wall": "kitchen-w1", "offset": 104, "width": 30, "depth": 24, "height": 36},
        {"id": "kitchen-mw", "kind": "microwave", "wall": "kitchen-w1", "offset": 134, "width": 24, "depth": 16, "height": 14,
         "mount_height": 36, **kw}]


def set_item(house, item_id, **kw):
    edit_yaml(house / ROOM, lambda d: next(f for f in d["fixtures"] + d.get("objects", []) if f["id"] == item_id).update(kw))


# --------------------------------------------------------------------------- KIT-05: the fridge's door item

def test_a_fridges_door_item_lists_kit_05_as_well_as_kit_13(kitchen):
    edit_yaml(kitchen / ROOM, lambda d: [f.pop("door") for f in d["fixtures"] if f["id"] in ("kitchen-fridge", "kitchen-dishwasher")])
    got = {i["targets"][0]: i for i in items(kitchen)}
    assert got["kitchen-fridge.door"]["rules"] == ["KIT-05", "KIT-13"]
    assert got["kitchen-dishwasher.door"]["rules"] == ["KIT-13"]
    assert {f["rule"] for f in skips(kitchen, "KIT-05") + skips(kitchen, "KIT-13")} >= {"KIT-13"}


# --------------------------------------------------------------------------- KIT-15: a microwave's door type and mounting height

def test_a_microwave_with_no_door_type_is_asked_when_the_verdict_depends_on_it(kitchen):
    edit_yaml(kitchen / ROOM, microwave)
    (it,) = [i for i in items(kitchen) if i["targets"] == ["kitchen-mw.door"]]
    assert it["rules"] == ["KIT-15"] and it["conf"] is None and it["entities"] == ["kitchen-mw"]
    assert it["what"].startswith("Door of the microwave on wall W1") and "side-hinged on the left or right" in it["where"]
    assert TARGET.match(it["targets"][0]) and it["targets"][0].endswith(cc.ANSWER_SUFFIXES)
    assert skips(kitchen, "KIT-15")                                              # the checker is asking the same thing


def test_the_microwave_door_answer_settles_the_item_and_the_skip(kitchen):
    edit_yaml(kitchen / ROOM, microwave)
    set_item(kitchen, "kitchen-mw", door={"type": "side-hinged-left"})
    assert "kitchen-mw.door" not in asked(kitchen) and not skips(kitchen, "KIT-15")
    # a tape check never settles an answer
    set_item(kitchen, "kitchen-mw", door=None)
    edit_yaml(kitchen / ROOM, lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-mw").pop("door"))
    tape(kitchen, ("kitchen-mw.door", 1))
    assert "kitchen-mw.door" in asked(kitchen)


def test_the_microwave_door_is_not_asked_when_the_answer_does_not_depend_on_it(kitchen):
    edit_yaml(kitchen / ROOM, microwave)
    assert skips(kitchen, "KIT-15") and "kitchen-mw.door" in asked(kitchen)
    # hung over the counter (15 in of it below the microwave): whichever side the handle is on it passes
    edit_yaml(kitchen / ROOM, lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-mw").update(offset=108, mount_height=54))
    assert not skips(kitchen, "KIT-15") and "kitchen-mw.door" not in asked(kitchen)


def test_a_microwave_outside_the_kitchen_is_not_asked_about(kitchen):
    edit_yaml(kitchen / ROOM, lambda d: microwave(d, zone="kitchen-eat"))      # the seating zone is not a kitchen zone
    assert not {"kitchen-mw.door", "kitchen-mw.mount_height"} & asked(kitchen) and not skips(kitchen, "KIT-15")


def test_a_microwave_with_no_mounting_height_is_a_tape_item(kitchen):
    edit_yaml(kitchen / ROOM, microwave)
    edit_yaml(kitchen / ROOM, lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-mw").pop("mount_height"))
    (it,) = [i for i in items(kitchen) if i["targets"] == ["kitchen-mw.mount_height"]]
    assert it["rules"] == ["KIT-15"] and it["conf"] is None and it["where"] == "Floor to the bottom of the microwave."
    assert TARGET.match(it["targets"][0]) and not it["targets"][0].endswith(cc.ANSWER_SUFFIXES)
    assert "kitchen-mw.door" not in asked(kitchen)          # the checker stops at the height: the door waits for it
    (skip,) = skips(kitchen, "KIT-15")
    assert skip["values"]["missing"] == "mount_height"
    # round trip: the tape session is valid, the item is not asked again, and the measured value in the room file ends the SKIP
    tape(kitchen, ("kitchen-mw.mount_height", 36))
    assert not [e for e in validate(kitchen).errors if "kitchen-mw" in e.detail]
    assert "kitchen-mw.mount_height" not in asked(kitchen)
    set_item(kitchen, "kitchen-mw", mount_height=measured(36))
    assert not [f for f in skips(kitchen, "KIT-15") if f["values"].get("missing") == "mount_height"]


# --------------------------------------------------------------------------- KIT-12: overhang of a seating side

def test_a_seating_side_with_stools_and_no_overhang_is_a_tape_item_saying_which_side(kitchen):
    (it,) = [i for i in items(kitchen) if i["rules"] == ["KIT-12"]]
    assert it["targets"] == ["kitchen-island.overhang.s"] and it["conf"] is None
    assert it["what"] == "Knee space on the south side of the island"
    assert it["where"] == ("From the face of the cabinet under the countertop to the countertop's edge, on the south side, "
                           "where the stools are.")
    assert TARGET.match(it["targets"][0]) and it["entities"] == ["kitchen-island"]
    (skip,) = skips(kitchen, "KIT-12")                       # the same side, said the same way
    assert skip["values"] == {"missing": "overhang", "side": "south"}
    assert "on the south side, where the stools are" in skip["detail"]


def test_the_overhang_round_trip_a_tape_check_ends_the_skip(kitchen):
    assert skips(kitchen, "KIT-12") and "kitchen-island.overhang.s" in asked(kitchen)
    tape(kitchen, ("kitchen-island.overhang.s", 15))
    assert not [e for e in validate(kitchen).errors if "overhang" in e.detail]
    assert "kitchen-island.overhang.s" not in asked(kitchen) and not skips(kitchen, "KIT-12")


def test_a_recorded_overhang_or_no_kitchen_scope_or_a_table_asks_nothing(kitchen):
    set_item(kitchen, "kitchen-island", overhang={"s": 15})
    assert not [i for i in items(kitchen) if i["rules"] == ["KIT-12"]] and not skips(kitchen, "KIT-12")
    set_item(kitchen, "kitchen-island", overhang=None)
    edit_yaml(kitchen / ROOM, lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").pop("overhang"))
    set_item(kitchen, "kitchen-island", zone="kitchen-eat")          # a surface outside the kitchen's scope
    assert not [i for i in items(kitchen) if i["rules"] == ["KIT-12"]] and not skips(kitchen, "KIT-12")
    # a table is no knee-space question (its legs leave the space open)
    def table(d):
        d["objects"] = [{"id": "kitchen-table", "kind": "dining-table", "position": [130, 100], "width": 40, "depth": 30, "height": 30},
                        {"id": "kitchen-chair-1", "kind": "chair", "position": [130, 78], "width": 16, "depth": 16, "height": 18}]
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(zone="kitchen-cook")
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island")["overhang"] = {"s": 15}
    edit_yaml(kitchen / ROOM, table)
    assert not [i for i in items(kitchen) if i["rules"] == ["KIT-12"]] and not skips(kitchen, "KIT-12")


def test_every_overhang_skip_has_exactly_one_capture_item(kitchen):
    def stools_all_round(d):
        d["objects"] += [{"id": "kitchen-stool-3", "kind": "stool", "position": [72, 87], "width": 16, "depth": 16, "height": 26},
                         {"id": "kitchen-stool-4", "kind": "stool", "position": [72, 60 + 18 + 12], "width": 16, "depth": 16, "height": 26}]
    edit_yaml(kitchen / ROOM, stools_all_round)
    key = {"north": "n", "east": "e", "south": "s", "west": "w"}
    want = {f"{f['entities'][0]}.overhang.{key[f['values']['side']]}" for f in skips(kitchen, "KIT-12")}
    got = [t for t in asked(kitchen) if ".overhang." in t]
    assert want and sorted(got) == sorted(want)


def test_a_recorded_door_type_that_gives_no_handle_side_is_asked_about_the_handle_side(kitchen):
    for door in ("none", "french"):
        edit_yaml(kitchen / ROOM, lambda d: microwave(d, door={"type": door}))
        (it,) = [i for i in items(kitchen) if i["targets"] == ["kitchen-mw.door"]]
        assert "which side is the handle on" in it["where"] and door in it["where"] and it["rules"] == ["KIT-15"]
        assert skips(kitchen, "KIT-15")
        set_item(kitchen, "kitchen-mw", door={"type": "side-hinged-left"})
        assert "kitchen-mw.door" not in asked(kitchen) and not skips(kitchen, "KIT-15")
        edit_yaml(kitchen / ROOM, lambda d: d["fixtures"].__setitem__(slice(None), [f for f in d["fixtures"] if not f["id"].startswith(("kitchen-mw", "kitchen-base-s1"))]))


@pytest.mark.parametrize("door", [{"type": "none", "swing_depth": 0}, {"type": "drop-down", "swing_depth": 20}])
def test_a_fridge_door_that_gives_no_handle_side_and_makes_kit_05_skip_is_asked(kitchen, door):
    set_item(kitchen, "kitchen-fridge", door=door)
    assert skips(kitchen, "KIT-05")
    (it,) = [i for i in items(kitchen) if i["targets"] == ["kitchen-fridge.door"]]
    assert "which side is the handle on" in it["where"] and it["rules"] == ["KIT-05"] and it["entities"] == ["kitchen-fridge"]
    set_item(kitchen, "kitchen-fridge", door={"type": "side-hinged-left", "swing_depth": 34})
    assert not skips(kitchen, "KIT-05") and "kitchen-fridge.door" not in asked(kitchen)


def test_the_knee_item_is_asked_when_only_another_box_of_the_surface_is_in_the_focus(kitchen):
    def island_b(d):
        d["fixtures"].append({"id": "kitchen-island-b", "kind": "island", "zone": "kitchen-eat", "position": [72, 36], "rotation": 0,
                              "width": 60, "depth": 12, "height": 36})
        for o in d["objects"]:
            o["position"][1] = 20
    edit_yaml(kitchen / ROOM, island_b)
    assert any("kitchen-island-b" in f["entities"] for f in skips(kitchen, "KIT-12"))
    assert "kitchen-island-b.overhang.s" in asked(kitchen)


def test_every_part_1b_skip_has_a_capture_item(kitchen):
    edit_yaml(kitchen / ROOM, lambda d: microwave(d, door={"type": "french"}))
    set_item(kitchen, "kitchen-fridge", door={"type": "none", "swing_depth": 0})
    edit_yaml(kitchen / ROOM, tall_between)
    got = items(kitchen)
    for rule in ("KIT-05", "KIT-11", "KIT-12", "KIT-15"):
        found = skips(kitchen, rule)
        assert found, rule
        for f in found:
            assert any(i["rules"] and rule in i["rules"] and set(i["entities"]) & set(f["entities"]) for i in got), (rule, f["detail"])


# --------------------------------------------------------------------------- KIT-11: a tall unit with no height

def tall_between(d, **kw):
    """The cabinet between the sink and the range on the sink's run is a tall unit of unknown height."""
    f = next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n1")
    f.update(kind="tall-cabinet", **kw)
    f.pop("height", None) if "height" not in kw else None


def test_a_tall_unit_with_no_height_that_kit_11_skips_on_is_a_tape_item(kitchen):
    edit_yaml(kitchen / ROOM, tall_between)
    (skip,) = skips(kitchen, "KIT-11")
    assert skip["entities"][0] == "kitchen-base-n1"
    (it,) = [i for i in items(kitchen) if i["targets"] == ["kitchen-base-n1.height"]]
    assert it["rules"] == ["KIT-11"] and it["conf"] is None and TARGET.match(it["targets"][0])
    assert it["what"].startswith("Height of the tall cabinet on wall W3") and it["where"].startswith("Floor to the top of")
    # round trip: tape session valid and the item gone; the measured height in the room file ends the SKIP
    tape(kitchen, ("kitchen-base-n1.height", 84))
    assert not [e for e in validate(kitchen).errors if "base-n1" in e.detail]
    assert "kitchen-base-n1.height" not in asked(kitchen)
    set_item(kitchen, "kitchen-base-n1", height=measured(84))
    assert not skips(kitchen, "KIT-11")


def test_a_tall_unit_with_a_height_or_outside_the_kitchen_or_between_nothing_is_not_asked(kitchen):
    edit_yaml(kitchen / ROOM, lambda d: tall_between(d, height=84))
    assert "kitchen-base-n1.height" not in asked(kitchen) and not skips(kitchen, "KIT-11")
    edit_yaml(kitchen / ROOM, lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n1").pop("height"))
    assert "kitchen-base-n1.height" in asked(kitchen)
    set_item(kitchen, "kitchen-base-n1", zone="kitchen-eat")
    assert "kitchen-base-n1.height" not in asked(kitchen) and not skips(kitchen, "KIT-11")
    assert not [i for i in items(kitchen) if "KIT-11" in i["rules"]]


def test_the_new_items_rank_with_the_missing_data_items_and_keep_the_cap(kitchen):
    edit_yaml(kitchen / ROOM, lambda d: (microwave(d), tall_between(d)))
    got = items(kitchen)
    assert len(got) <= 10
    missing = [i for i in got if i["conf"] is None]
    assert got[:len(missing)] == missing and {"KIT-11", "KIT-12", "KIT-15"} <= {r for i in missing for r in i["rules"]}
    for i in got:                                       # tape items and answers are never mixed in one item
        ans = [t.endswith(cc.ANSWER_SUFFIXES) for t in i["targets"]]
        assert all(ans) or not any(ans)
