"""GT-03, GT-04, GT-05 (SPEC §11.1): the rules checker on synthetic kitchens.

  GT-03  a 40 in aisle gives a KIT-01 WARN, not an ERROR; a 34 in aisle gives an ERROR
  GT-04  with no appliance door data, KIT-13 gives SKIP, never ERROR
  GT-05  a blocked door produces a DOOR-01 finding

Each case edits a copy of sample-house/, so no real data is involved.
"""

import check_rules as cr
from conftest import edit_yaml

KITCHEN = "rooms/kitchen.yaml"


def check(house):
    return cr.run(house, ["kitchen"])[0]["findings"]


def of(findings, rule):
    return [f for f in findings if f["rule"] == rule]


def set_aisle(house, inches):
    """Island east end at x = 102; the range's front sits `inches` east of it."""
    def edit(d):
        for f in d["fixtures"]:
            if f["id"] == "kitchen-range":
                f["depth"] = 168 - 102 - inches
    edit_yaml(house / KITCHEN, edit)


def test_gt03_a_40_in_aisle_is_a_warn_not_an_error(house):
    set_aisle(house, 40)
    (f,) = of(check(house), "KIT-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 40
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def test_gt03_a_34_in_aisle_is_an_error(house):
    set_aisle(house, 34)
    (f,) = of(check(house), "KIT-01")
    assert f["severity"] == "ERROR" and f["values"]["clear_in"] == 34
    assert cr.main([str(house), "--room", "kitchen"]) == 1


def test_gt03_an_aisle_of_exactly_36_in_is_a_warn_not_an_error(house):
    set_aisle(house, 36)                                   # the ERROR line is "below 36 in", so 36 itself passes it
    (f,) = of(check(house), "KIT-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 36
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def test_gt04_missing_appliance_door_data_is_a_skip_never_an_error(house):
    def strip(d):
        for f in d["fixtures"]:
            f.pop("door", None)
    edit_yaml(house / KITCHEN, strip)
    findings = check(house)
    kit13 = of(findings, "KIT-13")
    assert kit13 and {f["severity"] for f in kit13} == {"SKIP"}
    assert not [f for f in findings if f["severity"] == "ERROR"]


def test_gt05_a_blocked_door_produces_a_door01_finding(house):
    def block(d):
        d["objects"].append({"id": "kitchen-crate", "kind": "crate", "position": [30, 25], "width": 8, "depth": 8, "height": 20})
    edit_yaml(house / KITCHEN, block)
    (f,) = of(check(house), "DOOR-01")
    assert f["severity"] == "ERROR" and "kitchen-crate" in f["entities"]
    assert cr.main([str(house), "--room", "kitchen"]) == 1
