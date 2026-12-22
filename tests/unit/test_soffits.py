"""Soffits and heights (SPEC §5.2, §8.2 GEOM-01): schema, validator, checker, capture item, snapshot, re-import."""

import pytest
import yaml

import build_snapshot as bs
import capture_checklist as cc
import check_rules as cr
from conftest import SAMPLE, edit_yaml
from validate import validate

KITCHEN = "rooms/kitchen.yaml"
PLAN = {"src": "proposal", "date": "2026-01-12", "conf": "L"}


def sample_room():
    return yaml.safe_load((SAMPLE / KITCHEN).read_text())


def add_soffit(d, bottom=84, conf="M", **kw):
    """Over the whole wall run at the north side of the sample kitchen."""
    xs, ys = zip(*d["polygon"])
    d["soffits"] = [{"id": "kitchen-soffit-n", "bottom": bottom,
                     "polygon": [[min(xs), max(ys) - 24], [max(xs), max(ys) - 24], [max(xs), max(ys)], [min(xs), max(ys)]],
                     "prov": {"src": "assumed", "date": "2026-01-10", "conf": conf}, **kw}]


def add_tall(d, top, planned=True, under=True, mount=0):
    """A 12 in square tall unit, in the soffit's strip or in the middle of the room."""
    xs, ys = zip(*d["polygon"])
    it = {"id": "kitchen-tall", "kind": "tall-cabinet", "width": 12, "depth": 12, "height": top - mount, "rotation": 0,
          "position": [(min(xs) + max(xs)) / 2, max(ys) - (6 if under else 60)]}
    if mount:
        it["mount_height"] = mount
    if planned:
        it["prov"] = PLAN
    d["fixtures"].append(it)


def heights(house):
    found = cr.run(house, ["kitchen"])[0]["findings"]
    return [f for f in found if f["rule"] == "GEOM-01" and "top_in" in f["values"]]


def test_sample_has_no_height_findings():
    assert heights(SAMPLE) == []


@pytest.mark.parametrize("top, sev", [(90, "ERROR"), (84.3, "ERROR"), (84.2, "WARN"), (83.5, "WARN"), (83, None), (70, None)])
def test_a_planned_unit_under_an_untaped_soffit(house, top, sev):
    edit_yaml(house / KITCHEN, lambda d: (add_soffit(d), add_tall(d, top)))
    found = heights(house)
    assert [f["severity"] for f in found] == ([sev] if sev else [])
    if sev:
        assert found[0]["entities"] == ["kitchen-tall", "kitchen-soffit-n"] and "the soffit along wall" in found[0]["detail"]
        assert "Tape that height before building." in found[0]["detail"]


def test_a_taped_soffit_replaces_the_models_and_drops_the_near_miss_warning(house):
    edit_yaml(house / KITCHEN, lambda d: (add_soffit(d, 84), add_tall(d, 83.8)))
    tape = house / "measurements/tape-sample-1.yaml"
    edit_yaml(tape, lambda d: d["checks"].append({**d["checks"][0], "target": "kitchen-soffit-n.bottom", "value": 85}))
    assert validate(house).errors == [] and heights(house) == []
    edit_yaml(tape, lambda d: d["checks"][-1].update(value=82))
    (f,) = [f for f in heights(house) if "kitchen-tall" in f["entities"]]       # the sample's own wall cabinets are 84 in up
    assert f["severity"] == "ERROR" and f["values"]["limit_in"] == 82 and "Tape" not in f["detail"]


def test_beside_the_soffit_only_the_ceiling_counts(house):
    edit_yaml(house / KITCHEN, lambda d: (add_soffit(d), add_tall(d, 90, under=False)))
    assert heights(house) == []


def test_nothing_planned_goes_through_the_ceiling(house):
    edit_yaml(house / KITCHEN, lambda d: add_tall(d, 140, under=False))
    (f,) = heights(house)
    assert f["severity"] == "ERROR" and f["entities"] == ["kitchen-tall", "kitchen"] and "the ceiling, which is at" in f["detail"]


def test_a_hung_unit_counts_from_its_mount_height(house):
    edit_yaml(house / KITCHEN, lambda d: (add_soffit(d), add_tall(d, 88, mount=54)))
    (f,) = heights(house)
    assert f["values"]["into_in"] == 4


def test_as_built_is_info_not_error(house):
    edit_yaml(house / KITCHEN, lambda d: (add_soffit(d), add_tall(d, 90, planned=False)))
    (f,) = heights(house)
    assert f["severity"] == "INFO" and "probably off" in f["detail"]


def test_validator_checks_the_soffits_shape_and_height(house):
    edit_yaml(house / KITCHEN, lambda d: add_soffit(d, 200))
    assert [f.code for f in validate(house).errors] == ["VAL-SOFFIT"]

    def outside(d):
        add_soffit(d)
        d["soffits"][0]["polygon"] = [[x + 500, y] for x, y in d["soffits"][0]["polygon"]]
    edit_yaml(house / KITCHEN, outside)
    assert [f.code for f in validate(house).warnings] == ["VAL-SOFFIT"]

    def crossed(d):
        d["soffits"][0]["polygon"] = [[0, 0], [20, 20], [20, 0], [0, 20]]
    edit_yaml(house / KITCHEN, crossed)
    assert "VAL-SOFFIT" in [f.code for f in validate(house).errors]


def test_capture_asks_for_an_untaped_soffit_once(house):
    edit_yaml(house / KITCHEN, lambda d: add_soffit(d, conf="L"))
    items = [i for i in cc.build(house, "kitchen")["items"] if i["targets"] == ["kitchen-soffit-n.bottom"]]
    assert len(items) == 1 and "underside of the soffit" in items[0]["where"]
    edit_yaml(house / KITCHEN, lambda d: d["soffits"][0]["prov"].update(conf="H"))
    assert not [i for i in cc.build(house, "kitchen")["items"] if "kitchen-soffit-n.bottom" in i["targets"]]


def test_snapshot_carries_soffits_and_hung_objects(house):
    def edit(d):
        add_soffit(d, notes="Over the wall run")
        d["objects"].append({"id": "kitchen-shelf", "kind": "storage", "position": [60, 60], "width": 30, "depth": 8,
                             "height": 10, "mount_height": 50})
    edit_yaml(house / KITCHEN, edit)
    snap = bs.build(house, "2026-01-12")
    assert bs.check_snapshot(snap) == []
    room = next(r for fl in snap["floors"] for r in fl["rooms"] if r["id"] == "kitchen")
    assert room["soffits"][0]["bottom"]["v"] == 84 and room["soffits"][0]["notes"] == "Over the wall run"
    shelf = next(i for i in room["items"] if i["id"] == "kitchen-shelf")
    assert (shelf["z0"], shelf["z1"]) == (50, 60)


def test_a_hair_over_a_taped_soffit_still_warns(house):
    edit_yaml(house / KITCHEN, lambda d: (add_soffit(d, 84, conf="H"), add_tall(d, 84.2)))
    (f,) = heights(house)
    assert f["severity"] == "WARN" and "a hair too tall" in f["detail"]


@pytest.mark.parametrize("kind, drop, missing", [("tall-cabinet", "height", "height"), ("wall-cabinet", "mount_height", "height off the floor")])
def test_a_planned_unit_without_its_heights_is_a_skip_never_a_silent_pass(house, kind, drop, missing):
    def edit(d):
        add_soffit(d)
        add_tall(d, 90, mount=54 if kind == "wall-cabinet" else 0)
        d["fixtures"][-1]["kind"] = kind
        d["fixtures"][-1].pop(drop)
    edit_yaml(house / KITCHEN, edit)
    (f,) = [f for f in cr.run(house, ["kitchen"])[0]["findings"] if f["rule"] == "GEOM-01" and "missing" in f["values"]]
    assert f["severity"] == "SKIP" and f["values"]["missing"] == [missing]


def test_units_that_touch_top_to_bottom_do_not_overlap(house):
    def edit(d):
        for i, z in enumerate((0, 29.9)):
            d["objects"].append({"id": f"kitchen-box-{i}", "kind": "storage", "position": [60, 60], "width": 10, "depth": 10,
                                 "height": 30, "mount_height": z})
    edit_yaml(house / KITCHEN, edit)
    assert not [f for f in cr.run(house, ["kitchen"])[0]["findings"] if f["entities"] == ["kitchen-box-0", "kitchen-box-1"]]
