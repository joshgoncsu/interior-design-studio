"""Rules checker (SPEC §8): framework, output, exit codes, and KIT-01 to KIT-15, DOOR-01, GEOM-01, CIRC-01 and WIN-01 (pass,
fail and skip cases). Synthetic data only: sample-house/ and edited copies of it."""

import json
import math
import random
import re
import subprocess
import sys

import shutil

import pytest
import yaml

import roomfacts
import check_rules as cr
from conftest import ENGINE_ROOT, SAMPLE, TAPE, edit_yaml, measured

KITCHEN = "rooms/kitchen.yaml"


def fx(d, fid):
    return next(f for f in d["fixtures"] if f["id"] == fid)


def run(house, room="kitchen", **kw):
    return cr.run(house, [room], **kw)[0]


def hits(res, rule, severity=None):
    return [f for f in res["findings"] if f["rule"] == rule and (severity is None or f["severity"] == severity)]


def set_island(house, **fields):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-island").update(fields))


def set_cooks(house, n):
    edit_yaml(house / "house.yaml", lambda d: d.update(household={"cooks": n}))


# --------------------------------------------------------------------------- rule files

def test_kitchen_rules_file_has_all_fifteen_with_the_source_block():
    data = yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())
    ids = [r["id"] for r in data["rules"]]
    assert ids == [f"KIT-{i:02d}" for i in range(1, 16)]
    src = data["source"]
    assert src["url"] == "https://kb.nkba.org/uploads/2022/05/Kitchen-Planning-Guidelines.pdf"
    assert src["checked_against"] is None and "5th edition" in src["note"]
    assert src["errata"]["url"] == "https://kb-media.nkba.org/wp-content/uploads/2026/06/Summary-of-Changes-Errata-2.pdf"
    assert src["errata"]["confirms"] == ["KIT-07"]
    rules = {r["id"]: r for r in data["rules"]}
    assert (rules["KIT-01"]["min_in"], rules["KIT-01"]["ideal_in"], rules["KIT-01"]["min_source"]) == (36, 42, "studio")
    assert (rules["KIT-02"]["ideal_in"], rules["KIT-03"]["ideal_in"], rules["KIT-04"]["ideal_in"]) == (48, 36, 32)
    assert (rules["KIT-07"]["landing_one_side_in"], rules["KIT-07"]["landing_other_side_in"]) == (24, 18)
    assert rules["KIT-10"]["max_sum_in"] == 312 and rules["KIT-10"]["min_leg_in"] == 48 and rules["KIT-10"]["max_leg_in"] == 108
    for r in rules.values():
        assert {"id", "name", "applies", "source", "notes"} <= set(r)


def test_general_rules_file_and_planhaus_notice():
    rules = cr.load_rules(ENGINE_ROOT / "rules")
    for rid in ("DOOR-01", "WIN-01", "GEOM-01", "CIRC-01"):
        assert rid in rules and "planhaus" in rules[rid]["source"]
    assert (rules["CIRC-01"]["min_in"], rules["CIRC-01"]["ideal_in"]) == (24, 36)      # planhaus 60 / 90 cm
    assert (rules["WIN-01"]["min_in"], rules["WIN-01"]["ideal_in"]) == (24, 30)        # planhaus 60 / 75 cm
    assert rules["WIN-01"]["reach_over_max_in_source"] == "studio"                     # planhaus has no value for it
    general = (ENGINE_ROOT / "rules/general.yaml").read_text()
    notices = (ENGINE_ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    assert "MIT" in general and "Josef Gattermayer" in general
    assert "Permission is hereby granted" in notices and "Josef Gattermayer" in notices


# --------------------------------------------------------------------------- output and exit codes

def test_sample_house_runs_clean_of_errors(capsys):
    assert cr.main([str(SAMPLE)]) == 0
    out = capsys.readouterr().out
    assert "WARN KIT-01" in out and "SKIP KIT-02" in out and "ERROR" not in out


def test_text_lines_follow_severity_rule_id_detail():
    for res in cr.run(SAMPLE):
        for f in res["findings"]:
            assert re.match(r"^(ERROR|WARN|INFO|SKIP) [A-Z]+-\d\d: \S", f"{f['severity']} {f['rule']}: {f['detail']}")


def test_json_shape(capsys):
    assert cr.main([str(SAMPLE), "--room", "kitchen", "--format", "json"]) == 0
    (out,) = json.loads(capsys.readouterr().out)          # always a list, one object per room, even for one room
    assert set(out) == {"room", "findings", "summary"} and out["room"] == "kitchen"
    rules = cr.load_rules(ENGINE_ROOT / "rules")
    assert out["findings"]
    for f in out["findings"]:
        assert set(f) == {"severity", "rule", "detail", "entities", "values", "source"}
        assert f["severity"] in cr.SEVERITIES and f["rule"] in rules
        assert isinstance(f["entities"], list) and isinstance(f["values"], dict) and f["source"]
    s = out["summary"]
    # warnings: KIT-01, the shared fridge-range stretch and the fridge-to-sink leg; skips: KIT-02 (cooks) and KIT-12 (overhang)
    assert s["errors"] == 0 and s["warnings"] == 3 and s["skipped"] == 2
    assert {"KIT-01", "KIT-09", "KIT-10", "KIT-11", "KIT-12", "KIT-13", "DOOR-01", "WIN-01"} <= set(s["rules_checked"])


def test_json_for_several_rooms_is_a_list(capsys):
    cr.main([str(SAMPLE), "--format", "json"])
    out = json.loads(capsys.readouterr().out)
    assert [r["room"] for r in out] == ["dining", "kitchen"]


def test_kitchen_rules_do_not_run_in_a_room_with_no_kitchen():
    res = run(SAMPLE, "dining")
    assert not [r for r in res["summary"]["rules_checked"] if r.startswith("KIT-")]
    assert res["findings"] == []


def test_exit_one_when_there_is_an_error(house, capsys):
    set_island(house, width=72)
    assert cr.main([str(house), "--room", "kitchen"]) == 1
    assert "ERROR KIT-01" in capsys.readouterr().out


@pytest.mark.parametrize("make", ["missing_dir", "unknown_room", "bad_yaml", "bad_schema", "bad_rules", "empty_rules",
                                  "bad_cooks"])
def test_exit_two_is_one_line_never_a_traceback(house, tmp_path, capsys, make):
    argv = [str(house)]
    if make == "missing_dir":
        argv = [str(tmp_path / "nope")]
    elif make == "unknown_room":
        argv += ["--room", "attic"]
    elif make == "bad_yaml":
        (house / KITCHEN).write_text("id: [unclosed\n")
    elif make == "bad_schema":
        edit_yaml(house / KITCHEN, lambda d: d.pop("polygon"))
    elif make == "bad_cooks":
        set_cooks(house, 0)
    else:
        rules = tmp_path / "rules"
        rules.mkdir()
        if make == "bad_rules":
            (rules / "kitchen.yaml").write_text("rules:\n  - {id: KIT-01, name: x, source: y, min_in: forty}\n")
        argv += ["--rules", str(rules)]
    assert cr.main(argv) == 2
    err = capsys.readouterr().err
    assert err.startswith("check_rules: ") and len(err.strip().splitlines()) == 1 and "Traceback" not in err


def test_usage_error_is_exit_two_with_one_line(capsys):
    with pytest.raises(SystemExit) as e:
        cr.main(["sample-house", "--format", "xml"])
    assert e.value.code == 2
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_script_runs_standalone():
    p = subprocess.run([sys.executable, str(ENGINE_ROOT / "scripts/check_rules.py"), str(SAMPLE), "--room", "kitchen"],
                       capture_output=True, text=True)
    assert p.returncode == 0 and "KIT-01" in p.stdout


def test_every_kit_rule_has_a_checker_and_a_rules_folder_without_kitchen_yaml_has_none(house, tmp_path):
    table = yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())["rules"]
    assert {r["id"] for r in table} <= {r for c in cr.CHECKERS for r in c.rules}
    assert {"KIT-09", "KIT-10", "KIT-11", "KIT-12"} <= set(run(house)["summary"]["rules_checked"])
    only_general = tmp_path / "rules"
    only_general.mkdir()
    (only_general / "general.yaml").write_text((ENGINE_ROOT / "rules/general.yaml").read_text())
    res = run(house, rules_dir=only_general)
    assert not [f for f in res["findings"] if f["rule"].startswith("KIT-")]
    assert not [r for r in res["summary"]["rules_checked"] if r.startswith("KIT-")]


# --------------------------------------------------------------------------- KIT-01, KIT-02

def test_kit01_pass_at_or_above_the_ideal(house):
    set_island(house, width=36)                     # east aisle 52 in
    assert not hits(run(house), "KIT-01")


def test_kit01_warn_at_40_names_both_edges():
    res = run(SAMPLE)
    (f,) = hits(res, "KIT-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 40
    assert "island's east countertop edge" in f["detail"] and "oven door face" in f["detail"]
    assert set(f["entities"]) == {"kitchen-island", "kitchen-range"}
    assert "42 in ideal" in f["detail"] and f["source"].startswith("NKBA")


def test_kit01_error_at_34_cites_the_studio_line(house):
    set_island(house, width=72)
    (f,) = hits(run(house), "KIT-01")
    assert f["severity"] == "ERROR" and f["values"]["clear_in"] == 34
    assert f["source"] == "studio"


def test_kit02_skips_when_cooks_not_recorded_and_still_checks_kit01():
    res = run(SAMPLE)
    (skip,) = hits(res, "KIT-02")
    assert skip["severity"] == "SKIP" and "number of cooks not recorded" in skip["detail"].lower()
    assert hits(res, "KIT-01")


def test_one_cook_recorded_checks_kit01_and_has_no_kit02(house):
    set_cooks(house, 1)
    res = run(house)
    assert hits(res, "KIT-01", "WARN") and not hits(res, "KIT-02")


def test_two_cooks_use_the_48_in_aisle(house):
    set_cooks(house, 2)
    res = run(house)
    assert not hits(res, "KIT-01")
    found = {f["values"]["target"]: f for f in hits(res, "KIT-02")}
    east = found["kitchen:island-east-aisle"]
    assert east["severity"] == "WARN" and east["values"]["clear_in"] == 40 and "48 in ideal" in east["detail"]
    # the 42 in north aisle is fine for one cook and short for two
    assert found["kitchen:island-north-aisle"]["values"]["clear_in"] == 42


def test_two_cooks_aisle_under_36_is_an_error(house):
    set_cooks(house, 2)
    set_island(house, width=72)
    errors = hits(run(house), "KIT-02", "ERROR")
    assert [f["values"]["target"] for f in errors] == ["kitchen:island-east-aisle"] and errors[0]["source"] == "studio"


def test_aisle_between_two_runs_is_one_finding(house):
    # a galley: the north run and a new south run face each other
    def galley(d):
        d["fixtures"] = [f for f in d["fixtures"] if f["id"] not in ("kitchen-island", "kitchen-fridge")]
        d["fixtures"] += [{"id": f"kitchen-base-s{i}", "kind": "base-cabinet", "wall": "kitchen-w1", "offset": 50 + 30 * i,
                           "width": 30, "depth": 24, "height": 36} for i in range(3)]
    edit_yaml(house / KITCHEN, galley)
    assert not hits(run(house), "KIT-01")             # 96 in apart
    edit_yaml(house / KITCHEN, lambda d: [fx(d, f"kitchen-base-s{i}").update(depth=80) for i in range(3)])
    found = hits(run(house), "KIT-01")
    assert len(found) == 1 and found[0]["values"]["clear_in"] == 40 and found[0]["severity"] == "WARN"


def test_taped_aisle_replaces_the_scan_value_and_drops_the_note(house):
    def room(d):
        fx(d, "kitchen-range")["depth"] = 24.5          # scan: 41.5 in to the island
    edit_yaml(house / KITCHEN, room)
    (f,) = hits(run(house), "KIT-01")
    assert f["values"]["clear_in"] == 41.5 and "tape check" in f["detail"]
    edit_yaml(house / "measurements/tape-sample-1.yaml",
              lambda d: d["checks"].append({"id": "c7", "target": "kitchen:island-east-aisle", "value": 41.5}))
    (f,) = hits(run(house), "KIT-01")
    assert "taped" in f["detail"] and "tape check" not in f["detail"] and f["values"]["confidence"] == "H"


# --------------------------------------------------------------------------- tolerance note

def test_value_near_a_line_gets_a_tape_note_but_keeps_its_severity(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-range").update(depth=24.5))      # 41.5 in: WARN, 0.5 under 42
    (f,) = hits(run(house), "KIT-01")
    assert f["severity"] == "WARN" and "a tape check would settle it" in f["detail"]
    assert f["values"]["near_line_in"] == 42


def test_error_within_one_inch_of_the_error_line_gets_the_note_too(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-range").update(depth=30.5))      # 35.5 in: ERROR
    (f,) = hits(run(house), "KIT-01")
    assert f["severity"] == "ERROR" and "tape check" in f["detail"] and f["values"]["near_line_in"] == 36


def test_value_far_from_every_line_has_no_note():
    (f,) = hits(run(SAMPLE), "KIT-01")
    assert "tape check" not in f["detail"]          # 40 in is 2 in under the 42 in line


def test_a_wider_tolerance_widens_the_note():
    (f,) = hits(run(SAMPLE, tol=2.5), "KIT-01")
    assert "tape check" in f["detail"] and "2.5 in" in f["detail"]


# --------------------------------------------------------------------------- KIT-03

def test_walkway_to_a_plain_wall_is_kit03_not_a_work_aisle(house):
    set_island(house, position=[60, 60])            # 30 in between the island's west end and the west wall
    res = run(house)
    (f,) = hits(res, "KIT-03")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 30 and "west countertop edge" in f["detail"]
    assert "isn't a work aisle" in f["detail"]
    assert "kitchen-island" in f["entities"]
    assert not any("west" in x["detail"] for x in hits(res, "KIT-01"))      # the same gap as a work aisle would be KIT-01


def test_walkway_ok_at_36_and_a_wall_with_no_opening_is_named(house):
    set_island(house, position=[60, 60], width=72)  # west end at x=24: 24 in to wall W4 / its passage
    res = run(house)
    (f,) = hits(res, "KIT-03")
    assert f["values"]["clear_in"] == 24 and "passage to the dining room" in f["detail"]
    assert f["values"]["meets"] == "passage"
    set_island(house, position=[78, 60], width=72)  # west end at x=42: 42 in
    assert not hits(run(house), "KIT-03")


def test_walkway_to_loose_furniture(house):
    # a console table 30 in from the island's west end
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(
        {"id": "kitchen-console", "kind": "console", "position": [12, 60], "width": 12, "depth": 30, "height": 34}))
    res = run(house)
    (f,) = hits(res, "KIT-03")
    assert f["values"]["clear_in"] == 24 and f["values"]["meets"] == "furniture" and "console" in f["detail"]


def test_stools_tucked_at_the_island_are_not_a_walkway(house):
    assert not hits(run(house), "KIT-03")


def test_corner_of_two_runs_is_not_a_walkway():
    assert not hits(run(SAMPLE), "KIT-03")


@pytest.mark.parametrize("kind", ["sink", "cooktop"])      # a sink goes through the area test, a cooktop through the NESTED kind pair
def test_sink_set_into_a_base_cabinet_is_not_furniture_in_front_of_it(house, kind):
    # the scan's way: one long base cabinet with the sink set into it (nested), not a separate sink base. The sink
    # stands a hair proud of the cabinet front (an apron front, or a scan's slight rotation): still not a walkway.
    def edit(d):
        fx(d, "kitchen-base-n1").update(width=78)
        fx(d, "kitchen-sink").update(kind=kind, offset=24, depth=24.5)     # past the island's end: a stretch nobody faces
    edit_yaml(house / KITCHEN, edit)
    res = run(house)
    assert not hits(res, "KIT-03")
    assert not [f for f in hits(res, "GEOM-01") if "kitchen-sink" in f["entities"]]


def test_a_microwave_set_into_a_base_cabinet_does_not_cover_the_stretch_in_front_of_it(house):
    # the microwave sits 2 in proud of the cabinet front, and touches it. It is part of the cabinet, so it must not
    # count as "something touching it that makes this stretch not a passage": the console 10 in out is still reported.
    def edit(d):
        fx(d, "kitchen-base-n1").update(width=78)
        d["fixtures"].append({"id": "kitchen-mw", "kind": "microwave", "wall": "kitchen-w3", "offset": 30, "width": 30,
                              "depth": 26, "height": 15, "mount_height": 0})
        d["objects"].append({"id": "kitchen-console", "kind": "console", "position": [124, 105], "width": 20, "depth": 10,
                             "height": 30, "rotation": 0})
    edit_yaml(house / KITCHEN, edit)
    found = [f for f in hits(run(house), "KIT-03") if "kitchen-base-n1" in f["entities"]]
    assert len(found) == 1
    assert "kitchen-console" in found[0]["entities"] and found[0]["values"]["clear_in"] == pytest.approx(10, abs=0.1)


@pytest.mark.parametrize("kind,host", [("cooktop", "base-cabinet"), ("sink", "counter")])      # both are kind-only NESTED pairs
def test_a_separate_sink_or_cooktop_in_front_of_a_cabinet_is_still_in_front_of_it(house, kind, host):
    # a few inches out from the cabinet front and not touching it: not set into it, so it is furniture in the walkway.
    # Turned 45 degrees it forms no facing pair with the cabinet, so it is KIT-03 that reports it (a square-on
    # one is reported as a KIT-01 pair, which the tightening does not change).
    def edit(d):
        fx(d, "kitchen-base-n1").update(kind=host, width=78)
        d["fixtures"].append(free("apart", kind, 120, 98, 30, 16, height=36, rotation=45))
    edit_yaml(house / KITCHEN, edit)
    res = run(house)
    found = [f for f in hits(res, "KIT-03") if f["entities"] == ["kitchen-base-n1", "kitchen-apart"]]
    assert len(found) == 1, [(f["rule"], f["entities"]) for f in res["findings"]]
    assert found[0]["values"]["clear_in"] == pytest.approx(5.74, abs=0.1)


# --------------------------------------------------------------------------- KIT-04

def set_passage_width(house, width):
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["id"] == "kitchen-w4-door1").update(width=width))


def test_kit04_pass_at_32_and_fail_at_30(house):
    assert not hits(run(house), "KIT-04")
    set_passage_width(house, 30)
    (f,) = hits(run(house), "KIT-04")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 30 and "passage to the dining room" in f["detail"]
    assert f["entities"] == ["kitchen-w4-door1"]


def test_kit04_tolerance_note_only_when_not_taped(house):
    set_passage_width(house, 31.5)
    (f,) = hits(run(house), "KIT-04")
    assert "tape check" in f["detail"]
    set_passage_width(house, measured(31.5))
    (f,) = hits(run(house), "KIT-04")
    assert "tape check" not in f["detail"]


def test_kit04_only_covers_doorways_in_the_kitchen_zone(house):
    def narrow_entry(d):
        next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1")["width"] = 24
    edit_yaml(house / KITCHEN, narrow_entry)
    assert [f["entities"] for f in hits(run(house), "KIT-04")] == [["kitchen-w1-door1"]]
    # draw the kitchen zone away from that door (x 8 to 32): its doorway is no longer a kitchen doorway
    edit_yaml(house / KITCHEN, lambda d: next(z for z in d["zones"] if z["id"] == "kitchen-cook").update(
        polygon=[[84, 0], [168, 0], [168, 144], [84, 144]]))
    assert not hits(run(house), "KIT-04")


# --------------------------------------------------------------------------- KIT-13

def test_kit13_sample_has_no_conflicts():
    assert not hits(run(SAMPLE), "KIT-13")


def test_kit13_skips_appliances_with_no_door_data_never_errors(house):
    def strip(d):
        for f in d["fixtures"]:
            f.pop("door", None)
    edit_yaml(house / KITCHEN, strip)
    res = run(house)
    found = hits(res, "KIT-13")
    assert {e for f in found for e in f["entities"]} == {"kitchen-dishwasher", "kitchen-fridge", "kitchen-range"}
    assert all(f["severity"] == "SKIP" for f in found) and "no door data" in found[0]["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def test_kit13_door_type_without_swing_depth_is_a_skip(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-dishwasher").update(door={"type": "drop-down"}))
    (f,) = hits(run(house), "KIT-13")
    assert f["severity"] == "SKIP" and "swing depth" in f["detail"]


def test_kit13_door_type_none_is_not_checked(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-dishwasher").update(door={"type": "none"}))
    assert not hits(run(house), "KIT-13")


def test_kit13_dishwasher_door_hits_the_island(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-dishwasher").update(door={"type": "drop-down", "swing_depth": 55}))
    (f,) = hits(run(house), "KIT-13", "ERROR")
    assert set(f["entities"]) == {"kitchen-dishwasher", "kitchen-island"} and "collides with" in f["detail"]


def test_kit13_fridge_door_swing_follows_its_hinge_side(house):
    # right-hinged (sample): the leaf pivots at the south end and sweeps north of it, toward the island's corner
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-fridge").update(door={"type": "side-hinged-right", "swing_depth": 55}))
    (f,) = hits(run(house), "KIT-13", "ERROR")
    assert set(f["entities"]) == {"kitchen-fridge", "kitchen-island"}
    # left-hinged: the same leaf pivots at the north end and sweeps south, away from the island
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-fridge").update(door={"type": "side-hinged-left", "swing_depth": 55}))
    assert not hits(run(house), "KIT-13")
    # french doors pivot at both ends, so they reach the island too
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-fridge").update(door={"type": "french", "swing_depth": 55}))
    assert hits(run(house), "KIT-13", "ERROR")


def test_kit13_covers_a_wine_cooler_or_beverage_fridge(house):
    # the kind a beverage fridge is recorded as: no door data is a SKIP, a long door is checked like any other
    def cooler(d):
        f = fx(d, "kitchen-dishwasher")
        f.update(kind="wine-cooler")
        f.pop("door")
    edit_yaml(house / KITCHEN, cooler)
    (f,) = hits(run(house), "KIT-13")
    assert f["severity"] == "SKIP" and f["entities"] == ["kitchen-dishwasher"] and "no door data" in f["detail"]
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-dishwasher").update(door={"type": "side-hinged-left", "swing_depth": 55}))
    (f,) = hits(run(house), "KIT-13", "ERROR")
    assert set(f["entities"]) == {"kitchen-dishwasher", "kitchen-island"}


def test_kit13_a_wine_cooler_set_into_the_island_is_nested_and_its_door_is_checked(house):
    # an undercounter cooler in the island, facing north across the aisle (a proposal records the rotation): the
    # island isn't hit by it (nested), and its 24 in door meets the dishwasher's open door
    cooler = {"id": "kitchen-cooler", "kind": "wine-cooler", "position": [60, 66], "rotation": 180, "width": 24,
              "depth": 24, "height": 34.5, "door": {"type": "side-hinged-left", "swing_depth": 24},
              "prov": {"src": "proposal", "date": "2026-01-12", "conf": "L"}}
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(cooler))
    res = run(house)
    assert not [f for f in hits(res, "GEOM-01") if "kitchen-cooler" in f["entities"]]
    found = [f for f in hits(res, "KIT-13") if "kitchen-cooler" in f["entities"]]
    assert found and all("kitchen-island" not in f["entities"] for f in found)
    assert any(set(f["entities"]) == {"kitchen-cooler", "kitchen-dishwasher"} for f in found)


def test_door_kind_tables_agree():
    from capture_checklist import APPLIANCE_DOOR_KINDS, FACE, FACE_OF
    assert set(FACE) == set(FACE_OF) == APPLIANCE_DOOR_KINDS


def dw2(**kw):
    item = {"id": "kitchen-dw2", "kind": "dishwasher", "position": [127, 75], "rotation": 90, "width": 24, "depth": 24,
            "height": 34.5, "door": {"type": "drop-down", "swing_depth": 24},
            "prov": {"src": "proposal", "date": "2026-12-08", "conf": "L"}}      # a proposal says which way it faces
    item.update(kw)
    return item


def test_kit13_a_door_hitting_the_other_unit_is_reported_as_the_body_collision(house):
    # a second dishwasher (facing east, off the wall) stands in the range's open door: the range door hits its body.
    # Their doors overlap too, but the finding is the body collision, once, not door against door.
    def move(d):
        fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": 20})
        d["fixtures"].append(dw2())
    edit_yaml(house / KITCHEN, move)
    errors = hits(run(house), "KIT-13", "ERROR")
    both = [f for f in errors if set(f["entities"]) == {"kitchen-range", "kitchen-dw2"}]
    assert len(both) == 1
    assert both[0]["detail"].count("open door") == 1 and "when both are open" not in both[0]["detail"]
    assert "collides with" in both[0]["detail"] and "open door of" in both[0]["detail"].split("collides with")[0]


def test_kit13_door_against_door_when_the_bodies_are_clear(house):
    def move(d):
        fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": 20})
        d["fixtures"].append(dw2(position=[100, 75]))          # body x 88-112; its door reaches x 136; the range's x 122
    edit_yaml(house / KITCHEN, move)
    both = [f for f in hits(run(house), "KIT-13", "ERROR") if set(f["entities"]) == {"kitchen-range", "kitchen-dw2"}]
    assert len(both) == 1 and "when both are open" in both[0]["detail"]


def test_kit13_freestanding_appliance_without_rotation_is_a_skip(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(dw2(rotation=None) if False else
                                                              {k: v for k, v in dw2().items() if k != "rotation"}))
    skips = [f for f in hits(run(house), "KIT-13", "SKIP") if "kitchen-dw2" in f["entities"]]
    assert len(skips) == 1 and "which way it faces isn't recorded" in skips[0]["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) in (0, 1)


def test_kit13_rotation_gives_a_freestanding_appliance_its_front(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(dw2(position=[130, 125], rotation=0, door={"type": "drop-down", "swing_depth": 20})))   # faces south
    assert not [f for f in hits(run(house), "KIT-13") if "kitchen-dw2" in f["entities"]]
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-dw2").update(rotation=180, door={"type": "drop-down", "swing_depth": 30}))
    # faces north now: its door sweeps y 122-152, into the north run
    assert [f for f in hits(run(house), "KIT-13", "ERROR") if "kitchen-dw2" in f["entities"]]


def test_kit13_appliance_set_inside_an_island_is_nested_not_a_collision(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(dw2(position=[72, 60], rotation=0)))
    res = run(house)
    assert not [f for f in hits(res, "KIT-13") if "kitchen-dw2" in f["entities"]]
    assert not [f for f in hits(res, "GEOM-01") if "kitchen-dw2" in f["entities"]]


def test_kit13_appliance_door_against_the_entry_door_swing(house):
    def add_door(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 112, "width": 32,
                              "height": 80, "swing": {"into": "this-room", "hinge": "right"}, "to": "exterior"})
    edit_yaml(house / KITCHEN, add_door)
    res = run(house)
    errors = hits(res, "KIT-13", "ERROR")
    assert any("kitchen-w1-door2" in f["entities"] and "swing of the left door" in f["detail"] for f in errors)


def test_kit13_overlap_inside_the_tolerance_is_info(house):
    # island 0.6 in into the range's open door
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": 40.6}))
    (f,) = hits(run(house), "KIT-13")
    assert f["severity"] == "INFO" and "just reaches the island" in f["detail"] and "within the 2 in" in f["detail"]
    assert "tape check would settle it" in f["detail"]
    # 2.5 in is past the as-built margin: a real conflict
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": 42.5}))
    assert [f["severity"] for f in hits(run(house), "KIT-13")] == ["ERROR"]


# --------------------------------------------------------------------------- DOOR-01

def blocker(**kw):
    item = {"id": "kitchen-crate", "kind": "crate", "position": [30, 25], "width": 8, "depth": 8, "height": 20}
    item.update(kw)
    return item


def hung(**kw):
    """A wall cabinet standing in the room's floor plan, well above head height."""
    item = {"id": "kitchen-hung", "kind": "wall-cabinet", "position": [30, 25], "width": 8, "depth": 8, "height": 12,
            "mount_height": 84}
    item.update(kw)
    return item


def test_door01_clear_door_has_no_finding():
    assert not hits(run(SAMPLE), "DOOR-01")


def test_door01_blocked_swing_is_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(blocker()))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR" and "door to the outside on wall W1" in f["detail"] and "crate" in f["detail"]
    assert f["entities"] == ["kitchen-w1-door1", "kitchen-crate"]
    assert cr.main([str(house), "--room", "kitchen"]) == 1


def test_door01_uses_the_recorded_hinge_side(house):
    # the crate sits near the hinge (east) end of the sample's left-hinged door and outside a right-hinged one's arc
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(blocker(position=[36, 26])))
    assert hits(run(house), "DOOR-01", "ERROR")
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1")["swing"].update(hinge="right"))
    assert not hits(run(house), "DOOR-01")


def test_door01_item_above_the_door_does_not_block(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(hung()))
    assert not hits(run(house), "DOOR-01")


def test_door01_missing_swing_is_a_skip(house):
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1").pop("swing"))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "SKIP" and "swing" in f["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def cab(**kw):
    """An as-built base cabinet at a spot, for the door arc and window tests."""
    item = {"id": "kitchen-cab", "kind": "base-cabinet", "position": [42.2, 15], "width": 6.5, "depth": 10, "height": 36}
    item.update(kw)
    return item


def test_door01_as_built_noise_in_the_arc_is_info_and_a_real_hit_is_an_error(house):
    # the open leaf's edge is x = 40 (the hinge end of the sample's door); the cabinet reaches in by 1.5 in, then 5 in
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(cab(position=[41.75, 15])))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "INFO" and f["values"]["overlap_in"] == 1.5 and "within the 2 in" in f["detail"]
    assert "tape check would settle it" in f["detail"] and "scan is probably off" in f["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-cab").update(position=[38.25, 15]))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR" and f["values"]["overlap_in"] == 5


def test_door01_planned_cabinet_in_the_arc_is_an_error_even_for_a_thin_touch(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(cab(position=[41.75, 15], prov=PLANNED)))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR"


def test_door01_thin_touch_is_info(house):
    # the crate pokes 0.6 in past the open leaf's edge (x = 40, the hinge end of the sample's door)
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(blocker(position=[42.2, 15], width=5.6, depth=10)))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "INFO" and "just reaches the crate" in f["detail"] and f["values"]["overlap_in"] == 0.6


def test_door01_swing_to_the_other_side_checks_that_room(house):
    def door_into_dining(d):
        d["openings"] = [o for o in d["openings"] if o["id"] != "kitchen-w4-door1"]
        d["openings"].append({"id": "kitchen-w4-door1", "kind": "door", "wall": "kitchen-w4", "offset": 36, "width": 36,
                              "height": 80, "swing": {"into": "other-side", "hinge": "left"}, "to": "dining"})
    edit_yaml(house / KITCHEN, door_into_dining)
    edit_yaml(house / "rooms/dining.yaml", lambda d: d["objects"].append(
        {"id": "dining-planter", "kind": "planter", "position": [-14, 90], "width": 12, "depth": 12, "height": 30}))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR" and "planter" in f["detail"] and "in the dining room" in f["detail"]


def test_door01_other_side_swing_into_an_unmodeled_room_is_a_skip(house):
    def door(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 30,
                              "swing": {"into": "other-side", "hinge": "left"}, "to": "pantry"})
    edit_yaml(house / KITCHEN, door)
    assert [f["severity"] for f in hits(run(house), "DOOR-01")] == ["SKIP"]


def test_door01_fixture_standing_in_the_doorway_blocks_a_door_that_swings_away(house):
    def door(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 30,
                              "swing": {"into": "other-side", "hinge": "left"}, "to": "exterior"})
        d["fixtures"].append({"id": "kitchen-cart", "kind": "other", "position": [115, 4], "width": 20, "depth": 8, "height": 30,
                              "prov": PLANNED})
    edit_yaml(house / KITCHEN, door)
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR" and "standing in the doorway" in f["detail"]
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-cart").pop("prov"))       # as built: a fixture and a door can't share a doorway
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "INFO" and f["detail"].startswith("In the model, ")


# --------------------------------------------------------------------------- GEOM-01

PLANNED = {"src": "proposal", "date": "2026-12-08", "conf": "L"}


def planter(**kw):
    """A planned (proposal) planter by default; pass prov=None for an as-built one."""
    item = {"id": "kitchen-planter", "kind": "planter", "position": [72, 60], "width": 10, "depth": 10, "height": 30,
            "prov": PLANNED}
    item.update(kw)
    if item["prov"] is None:
        del item["prov"]
    return item


def test_geom01_sample_is_clean():
    assert not hits(run(SAMPLE), "GEOM-01") and not hits(run(SAMPLE, "dining"), "GEOM-01")


def test_geom01_planned_overlap_is_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter()))
    (f,) = hits(run(house), "GEOM-01")
    assert f["severity"] == "ERROR" and "island" in f["detail"] and "planter" in f["detail"]
    assert set(f["entities"]) == {"kitchen-island", "kitchen-planter"}
    assert cr.main([str(house), "--room", "kitchen"]) == 1


def test_geom01_as_built_overlap_is_a_data_problem_not_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter(prov=None)))
    (f,) = hits(run(house), "GEOM-01")
    assert f["severity"] == "INFO" and f["detail"].startswith("In the model, the island and the planter overlap by")
    assert "the scan is probably off there; a tape check would settle it" in f["detail"] and "scan review" not in f["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def test_planned_sources_are_defined_in_one_place_and_the_schema_has_proposal():
    assert cr.PLANNED_SRC == {"proposal"}
    enum = json.loads((ENGINE_ROOT / "schema/common.schema.json").read_text())["$defs"]["src"]["enum"]
    assert "proposal" in enum


def test_an_item_whose_room_is_a_proposal_counts_as_planned(house):
    # no item-level prov: the item takes its room's, so a scenario room's items are all planned
    edit_yaml(house / KITCHEN, lambda d: (d["objects"].append(planter(prov=None)), d["prov"].update(src="proposal")))
    assert hits(run(house), "GEOM-01", "ERROR")


def test_geom01_as_built_overlap_of_any_size_is_info_and_planned_is_always_an_error(house):
    # planter's left edge 0.6 in inside the island's east end (x = 102)
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter(position=[101.6 + 5, 60], prov=None)))
    (f,) = hits(run(house), "GEOM-01")
    assert f["severity"] == "INFO" and f["values"]["overlap_in"] == 0.4 or f["severity"] == "INFO"
    assert cr.main([str(house), "--room", "kitchen"]) == 0
    edit_yaml(house / KITCHEN, lambda d: d["objects"][-1].update(prov=PLANNED))
    (f,) = hits(run(house), "GEOM-01")
    assert f["severity"] == "ERROR"                  # a planned item has exact geometry: no scan tolerance to hide in


def test_geom01_the_model_is_probably_off_when_the_geometry_is_not_from_a_scan(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(
        planter(prov={"src": "derived", "date": "2026-01-10", "conf": "M"})))
    (f,) = hits(run(house), "GEOM-01")
    assert "the model is probably off there" in f["detail"] and "scan is probably" not in f["detail"]


def test_a_field_level_proposal_makes_the_item_planned(house):
    def move(d):
        fx(d, "kitchen-base-n2")["offset"] = {"v": 90, "src": "proposal", "date": "2026-12-08", "conf": "L"}   # onto the sink
    edit_yaml(house / KITCHEN, move)
    errors = hits(run(house), "GEOM-01", "ERROR")
    assert errors and "kitchen-base-n2" in errors[0]["entities"]
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-base-n2").update(offset={"v": 90, **d["prov"]}))   # the room's own (scan) provenance
    assert not hits(run(house), "GEOM-01", "ERROR") and hits(run(house), "GEOM-01", "INFO")


def test_geom01_tiny_overlap_is_rounding_noise(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter(position=[101.9 + 5, 60])))
    assert not hits(run(house), "GEOM-01")


def test_geom01_wall_cabinet_over_base_cabinet_is_not_an_overlap():
    assert not hits(run(SAMPLE), "GEOM-01")      # kitchen-wall-n2 hangs over kitchen-base-n2 in the sample


def test_geom01_stacked_items_without_heights_assume_a_wall_unit_is_above(house):
    def strip(d):
        fx(d, "kitchen-wall-n2").pop("height")
        fx(d, "kitchen-base-n2").pop("height")
    edit_yaml(house / KITCHEN, strip)
    assert not hits(run(house), "GEOM-01")


def test_geom01_stool_under_the_island_is_a_tuck_not_an_overlap(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"][0].update(position=[57, 45]))
    assert not hits(run(house), "GEOM-01")


def test_geom01_nested_fixture_pairs_are_allowed(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-cooktop", "kind": "cooktop", "position": [72, 60], "width": 30, "depth": 21, "height": 4}))
    assert not hits(run(house), "GEOM-01")


def test_geom01_as_built_item_outside_the_outline_is_info(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter(position=[-10, 20], prov=None)))
    (f,) = hits(run(house), "GEOM-01")
    assert f["severity"] == "INFO" and f["detail"].startswith("In the model, ") and "scan is probably off" in f["detail"]


def test_geom01_outside_the_outline(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter(position=[-10, 20])))
    errors = hits(run(house), "GEOM-01", "ERROR")
    assert errors and "sticks out of the room outline" in errors[0]["detail"]
    edit_yaml(house / KITCHEN, lambda d: d["objects"][-1].update(position=[4.4, 20]))      # 0.6 in out, still planned
    assert [f["severity"] for f in hits(run(house), "GEOM-01")] == ["ERROR"]
    edit_yaml(house / KITCHEN, lambda d: d["objects"][-1].pop("prov"))                     # as built: the model is off
    assert [f["severity"] for f in hits(run(house), "GEOM-01")] == ["INFO"]


# --------------------------------------------------------------------------- CIRC-01

def test_circ01_clear_route_has_no_finding():
    assert not hits(run(SAMPLE), "CIRC-01")


def test_circ01_narrowed_route_is_a_warn(house):
    set_island(house, position=[60, 60])            # 30 in corridor, doorways are 32 and 36 wide
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == pytest.approx(30, abs=0.1)
    assert {"kitchen-w4-door1", "kitchen-w1-door1"} <= set(f["entities"]) and "Between the island and wall W4" in f["detail"] and "there's 30 in to walk through" in f["detail"]
    assert "less than the 31 in the doors on the route from" in f["detail"] and "allow (36 in is ideal)" in f["detail"]
    assert "the narrower door is the door to the outside on wall W1" in f["detail"] and "narrowest" not in f["detail"]


def test_circ01_blocked_route_is_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(
        {"id": "kitchen-partition", "kind": "partition", "position": [84, 32], "width": 168, "depth": 4, "height": 72}))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "ERROR" and "no way through" in f["detail"]


def test_circ01_things_hung_above_walking_height_do_not_block(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(hung(position=[84, 32], width=168, depth=4, mount_height=60)))
    assert not hits(run(house), "CIRC-01")


def test_circ01_needs_two_doorways(house):
    edit_yaml(house / KITCHEN, lambda d: d.update(openings=[o for o in d["openings"] if o["id"] != "kitchen-w1-door1"]))
    assert not hits(run(house), "CIRC-01")


# --------------------------------------------------------------------------- WIN-01

def test_win01_sample_window_over_a_24_in_counter_is_reachable():
    assert not hits(run(SAMPLE), "WIN-01")


def test_win01_deep_counter_is_a_warn(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(depth=30))
    (f,) = hits(run(house), "WIN-01")
    assert f["severity"] == "WARN" and f["values"]["reach_in"] == 30 and "sink" in f["detail"]
    assert f["entities"] == ["kitchen-w3-win1", "kitchen-sink"]


def test_win01_item_covering_part_of_the_window_is_an_error(house):
    # a tall cabinet flush against the north wall, in the glass (sill 42 to head 80, x 60 to 108)
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-tall", "kind": "tall-cabinet", "position": [84, 132], "width": 36, "depth": 24, "height": 84}))
    errors = hits(run(house), "WIN-01", "ERROR")
    assert errors and "36 in across" in errors[0]["detail"] and errors[0]["entities"][1] == "kitchen-tall"


def wall_cab(x_from, **kw):
    """A wall cabinet flush against the north wall, from x_from to the east, over the window's east end (x 60-108)."""
    item = {"id": "kitchen-hung", "kind": "wall-cabinet", "position": [x_from + 12, 138], "width": 24, "depth": 12,
            "height": 30, "mount_height": 54}
    item.update(kw)
    return item


def test_win01_as_built_cabinet_over_the_window_by_1_5_in_is_info_and_by_8_in_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(wall_cab(106.5)))             # covers x 106.5-108: 1.5 in
    (f,) = hits(run(house), "WIN-01")
    assert f["severity"] == "INFO" and "1.5 in across" in f["detail"] and "tape check" in f["detail"]
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-hung").update(position=[112, 138]))  # x 100-124: 8 in
    (f,) = hits(run(house), "WIN-01")
    assert f["severity"] == "ERROR" and "8 in across" in f["detail"]


def test_win01_planned_cabinet_over_the_window_is_an_error_even_by_1_5_in(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(wall_cab(106.5, prov=PLANNED)))
    assert [f["severity"] for f in hits(run(house), "WIN-01")] == ["ERROR"]


def test_win01_counter_top_slightly_above_a_scanned_sill_is_info(house):
    # sill 34 over the 36 in sink: the counter top reaches 2 in up the glass; 3 in is a conflict
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["kind"] == "window").update(sill=34))
    sink = [f for f in hits(run(house), "WIN-01") if "kitchen-sink" in f["entities"]]
    assert [f["severity"] for f in sink] == ["INFO"] and "2 in up" in sink[0]["detail"]
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["kind"] == "window").update(sill=33))
    sink = [f for f in hits(run(house), "WIN-01") if "kitchen-sink" in f["entities"]]
    assert [f["severity"] for f in sink] == ["ERROR"]


def test_win01_wall_cabinet_over_the_window_covers_it_too(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-hung", "kind": "wall-cabinet", "wall": "kitchen-w3", "offset": 70, "width": 30, "depth": 12,
         "height": 30, "mount_height": 54}))
    assert hits(run(house), "WIN-01", "ERROR")


def test_win01_tall_unit_in_the_way_but_not_on_the_glass_is_only_a_warn(house):
    # 10 in out from the wall: it can't be reached around, but it doesn't cover the opening
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-tall", "kind": "tall-cabinet", "position": [84, 122], "width": 36, "depth": 24, "height": 84}))
    res = run(house)
    assert not hits(res, "WIN-01", "ERROR")
    (f,) = hits(res, "WIN-01", "WARN")
    assert f["values"]["clear_in"] == 10 and "below the 24 in minimum" in f["detail"]


def test_win01_tall_unit_beside_the_window_leaves_it_reachable(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-tall", "kind": "tall-cabinet", "position": [40, 128], "width": 20, "depth": 24, "height": 84}))
    assert not hits(run(house), "WIN-01")


def test_win01_not_operable_is_exempt_and_unknown_is_a_skip(house):
    set_op = lambda v: edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["kind"] == "window").update(operable=v)
                                 if v is not None else next(o for o in d["openings"] if o["kind"] == "window").pop("operable"))
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(depth=30))
    set_op(False)
    assert not hits(run(house), "WIN-01")
    set_op(None)
    (f,) = hits(run(house), "WIN-01")
    assert f["severity"] == "SKIP" and "opens" in f["detail"]


def test_win01_missing_sill_is_a_skip(house):
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["kind"] == "window").pop("sill"))
    (f,) = hits(run(house), "WIN-01")
    assert f["severity"] == "SKIP" and "sill" in f["detail"]


def test_win01_item_with_no_height_in_front_is_a_skip(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").pop("height"))
    (f,) = hits(run(house), "WIN-01")
    assert f["severity"] == "SKIP" and "height" in f["detail"]


def test_win01_reach_note_when_near_the_line(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(depth=27.5))
    (f,) = hits(run(house), "WIN-01")
    assert "tape check" in f["detail"]


def test_win01_a_standard_counter_depth_under_the_window_does_not_warn(house):
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(depth=25.5))
    assert not hits(run(house), "WIN-01")


# --------------------------------------------------------------------------- CIRC-01: pinch points

def clear_room(d):
    d["fixtures"], d["objects"] = [], []


def test_circ01_route_exactly_as_wide_as_its_doorway_is_fine(house):
    # a 32 in doorway and a 34 in passage, with a 32 in corridor beside the island: the narrow door is KIT-04's business
    def narrow(d):
        next(o for o in d["openings"] if o["id"] == "kitchen-w4-door1")["width"] = 34
        fx(d, "kitchen-island").update(position=[62, 60])
    edit_yaml(house / KITCHEN, narrow)
    assert not hits(run(house), "CIRC-01")


def test_circ01_route_within_a_tolerance_of_the_doorway_is_fine(house):
    set_island(house, position=[60, 60])      # 30 in corridor; doorways 32 and 36: 30 is 2 in under the narrower one
    assert hits(run(house), "CIRC-01")
    set_island(house, position=[61, 60])      # 31 in: within 1 in of the 32 in doorway
    assert not hits(run(house), "CIRC-01")


def gap_room(d):
    """A partition across the room at y = 100 with one 20 in gap; two doorways each side of it."""
    clear_room(d)
    d["openings"] = [o for o in d["openings"] if o["kind"] == "window"] + [
        {"id": "kitchen-w1-door1", "kind": "passage", "wall": "kitchen-w1", "offset": 8, "width": 32},
        {"id": "kitchen-w1-door2", "kind": "passage", "wall": "kitchen-w1", "offset": 100, "width": 32},
        {"id": "kitchen-w3-door1", "kind": "passage", "wall": "kitchen-w3", "offset": 10, "width": 30},
        {"id": "kitchen-w3-door2", "kind": "passage", "wall": "kitchen-w3", "offset": 120, "width": 30}]
    d["objects"] = [
        {"id": "kitchen-part-a", "kind": "partition", "position": [35, 100], "width": 70, "depth": 4, "height": 72},
        {"id": "kitchen-part-b", "kind": "partition", "position": [129, 100], "width": 78, "depth": 4, "height": 72}]


def test_circ01_one_pinch_shared_by_four_door_pairs_is_one_finding(house):
    edit_yaml(house / KITCHEN, gap_room)
    found = hits(run(house), "CIRC-01")
    assert len(found) == 1
    f = found[0]
    assert f["severity"] == "ERROR" and f["values"]["clear_in"] == pytest.approx(20, abs=0.5)
    assert len(f["values"]["routes"]) == 4 and len(f["values"]["doorways"]) == 4
    assert f["detail"].count("partition") >= 2 and f["detail"].endswith("4 routes pass here.") and ";" not in f["detail"]
    assert {"kitchen-part-a", "kitchen-part-b"} <= set(f["entities"])


def test_circ01_a_gap_between_the_minimum_and_the_ideal_is_a_warn(house):
    def wider(d):
        gap_room(d)
        d["objects"][0].update(position=[32, 100], width=64)        # the gap is now x 64 to 90: 26 in
    edit_yaml(house / KITCHEN, wider)
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == pytest.approx(26, abs=0.5)


def test_two_doors_on_one_wall_get_distinct_names(house):
    def two_doors(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 36,
                              "swing": {"into": "this-room", "hinge": "left"}, "to": "exterior"})
    edit_yaml(house / KITCHEN, two_doors)
    ctx = cr.Ctx(cr.load_model(house)[1]["kitchen"], cr.load_model(house)[1], {}, {}, {}, 1.0)
    names = {o["id"]: ctx.opening_name(o) for o in ctx.openings if o["kind"] == "door"}
    assert names["kitchen-w1-door1"] != names["kitchen-w1-door2"]
    assert "the 32-in door" in names["kitchen-w1-door1"] and "the 36-in door" in names["kitchen-w1-door2"]


def test_two_same_width_doors_are_told_apart_left_and_right_as_you_face_the_wall(house):
    def two_doors(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 32,
                              "swing": {"into": "this-room", "hinge": "left"}, "to": "exterior"})
    edit_yaml(house / KITCHEN, two_doors)
    rooms = cr.load_model(house)[1]
    ctx = cr.Ctx(rooms["kitchen"], rooms, {}, {}, {}, 1.0)
    names = {o["id"]: ctx.opening_name(o) for o in ctx.openings if o["kind"] == "door"}
    # facing the south wall from inside, east is on the left: the door at x 100 is the left one
    assert names["kitchen-w1-door1"].startswith("the right door to the outside on wall W1")
    assert names["kitchen-w1-door2"].startswith("the left door to the outside on wall W1")
    assert "," not in names["kitchen-w1-door1"] + names["kitchen-w1-door2"]


# --------------------------------------------------------------------------- owner-facing text uses kinds, not scanner labels

def test_details_use_kind_words_never_scanner_labels_or_ids(house):
    def scanned(d):
        d["fixtures"] += [
            {"id": "kitchen-storage-3", "kind": "base-cabinet", "label": "RoomPlan Storage1", "wall": "kitchen-w3",
             "offset": 126, "width": 20, "depth": 24, "height": 36},
            {"id": "kitchen-fireplace", "kind": "fireplace", "label": "RoomPlan Fireplace0", "wall": "kitchen-w3",
             "offset": 130, "width": 30, "depth": 14, "height": 40}]
        d["objects"] += [{"id": "kitchen-table", "kind": "table", "label": "RoomPlan Table0", "position": [72, 60],
                          "width": 40, "depth": 30, "height": 30}]
        d["objects"].append({"id": "kitchen-table-2", "kind": "table", "label": "RoomPlan Table1", "position": [20, 100],
                             "width": 20, "depth": 20, "height": 30})
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 32})
    edit_yaml(house / KITCHEN, scanned)
    res = run(house)
    text = [f["detail"] for f in res["findings"]]
    assert any("fireplace" in t for t in text) and any("table" in t for t in text)
    for t in text:
        assert "RoomPlan" not in t and not re.search(r"\bkitchen-[a-z0-9]", t), t
    geom = [f for f in res["findings"] if f["rule"] == "GEOM-01" and "kitchen-fireplace" in f["entities"]]
    assert geom and "kitchen-fireplace" in geom[0]["entities"]          # ids belong in entities
    from names import Namer
    rooms = cr.load_model(house)[1]
    named = Namer(rooms["kitchen"], rooms)
    one, two = named.name("kitchen-storage-3"), named.name("kitchen-base-n2")
    assert one != two and "2nd base cabinet from the left on wall W3" in one and "1st base cabinet from the left on wall W3" in two
    assert named.name("kitchen-table") == "the 40-in table" and named.name("kitchen-table-2") == "the 20-in table"
    assert named.name("kitchen-w1-door2") == "the door on wall W1 (next to the wall behind the range)"
    joined = " ".join(f["detail"] for f in res["findings"])
    short = Namer(rooms["kitchen"], rooms, hints=False)
    assert short.name("kitchen-fireplace") == "the fireplace on wall W3" and short.name("kitchen-fireplace") in joined
    assert short.name("kitchen-storage-3") in joined and short.name("kitchen-storage-3") != short.name("kitchen-base-n2")


# --------------------------------------------------------------------------- CIRC-01: a doorway narrowed from one side

def narrowed_door(house, into):
    """A 40 in door and a 36 in passage; a cabinet reaches `into` inches into the passage from its north jamb."""
    def edit(d):
        next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1")["width"] = 40
        d["fixtures"].append({"id": "kitchen-jamb", "kind": "base-cabinet", "position": [12, 108 - into / 2], "width": 24,
                              "depth": into, "height": 36})
    edit_yaml(house / KITCHEN, edit)


@pytest.mark.parametrize("into, clear", [(10, 26), (1.5, 34.5)])
def test_circ01_a_cabinet_in_a_doorway_costs_its_depth_once(house, into, clear):
    narrowed_door(house, into)
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == pytest.approx(clear, abs=0.1)
    assert f"there's {clear:g} in to walk through" in f["detail"] and "Between wall W4" in f["detail"] and "base cabinet" in f["detail"]
    assert "kitchen-jamb" in f["entities"]


def test_circ01_text_names_the_doorway_that_sets_the_cap_and_the_common_door(house):
    set_island(house, position=[60, 60])      # 30 in corridor; doorways 32 and 36
    (f,) = hits(run(house), "CIRC-01")
    assert "the narrower door is the door to the outside on wall W1" in f["detail"] and "narrowest" not in f["detail"]
    assert "the doors on the route from" in f["detail"] and "(36 in is ideal)" in f["detail"]
    assert "(the 36" not in f["detail"] and "less 1 in" not in f["detail"] and "held to" not in f["detail"]
    assert f["values"]["clear_in"] == pytest.approx(30, abs=0.1) and "30 in to walk through" in f["detail"]


def test_circ01_no_way_through_and_joined_names(house):
    edit_yaml(house / KITCHEN, gap_room)
    edit_yaml(house / KITCHEN, lambda d: d["objects"][0].update(position=[45, 100], width=90))     # the gap is closed
    (f,) = hits(run(house), "CIRC-01")
    assert "there's no way through" in f["detail"] and f["detail"].endswith("4 routes pass here.") and ";" not in f["detail"]


# --------------------------------------------------------------------------- taped island aisles always win

def tape(house, value):
    edit_yaml(house / "measurements/tape-sample-1.yaml", lambda d: d["checks"].append(
        {"id": "c7", "target": "kitchen:island-east-aisle", "value": value}))


@pytest.mark.parametrize("taped", [47, 50])
def test_a_tape_that_disagrees_with_the_scan_wins_and_is_reported(house, taped):
    tape(house, taped)                         # the scan says 40
    res = run(house)
    assert not hits(res, "KIT-01", "WARN")     # 47 and 50 are both above the 42 in ideal
    (info,) = hits(res, "KIT-01", "INFO")
    assert f"differ by {taped - 40} in" in info["detail"] and f"tape {taped} in" in info["detail"] and "the tape is used" in info["detail"]


def test_a_tape_that_agrees_within_the_tolerance_adds_no_info(house):
    tape(house, 41)
    res = run(house)
    (f,) = hits(res, "KIT-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 41 and "taped" in f["detail"] and "tape check" not in f["detail"]
    assert not hits(res, "KIT-01", "INFO")


def test_a_tape_below_the_scan_can_make_it_an_error(house):
    tape(house, 34)
    (f,) = [f for f in hits(run(house), "KIT-01") if f["severity"] == "ERROR"]
    assert f["values"]["clear_in"] == 34


# --------------------------------------------------------------------------- the one policy, and its rule values

def test_conflict_severity_is_the_one_policy(house):
    rooms = cr.load_model(house)[1]
    rules = cr.load_rules(ENGINE_ROOT / "rules")
    ctx = cr.Ctx(rooms["kitchen"], rooms, rules, {}, {}, 1.0)
    built, planned = {"prov": rooms["kitchen"]["prov"]}, {"prov": PLANNED}
    cs = ctx.conflict_severity
    assert cs([built, built], 0.2, "static", "GEOM-01") is None                    # rounding noise
    assert cs([built, built], 9, "static", "GEOM-01") == "INFO"                    # two as-built things can't overlap
    assert cs([built, planned], 0.3, "static", "GEOM-01") == "ERROR"
    assert cs([built, built], 2, "in_use", "DOOR-01") == "INFO"                    # at the margin
    assert cs([built, built], 2.1, "in_use", "DOOR-01") == "ERROR"
    assert cs([built, planned], 0.3, "in_use", "WIN-01") == "ERROR"
    assert rules["DOOR-01"]["as_built_margin_in"] == 2 and rules["DOOR-01"]["as_built_margin_in_source"] == "studio"


def test_every_rule_value_in_the_tables_is_read_by_the_code_or_is_not_there():
    """Every value of every rule in both tables (all KIT rules now) is named in check_rules.py, counters.py or roomfacts.py."""
    code = (ENGINE_ROOT / "scripts/check_rules.py").read_text() + (ENGINE_ROOT / "scripts/counters.py").read_text() \
        + (ENGINE_ROOT / "scripts/roomfacts.py").read_text()
    docs = {"id", "name", "applies", "source", "notes"}
    for fname in ("general.yaml", "kitchen.yaml"):
        data = yaml.safe_load((ENGINE_ROOT / "rules" / fname).read_text())
        for rule in data["rules"]:
            for key in set(rule) - docs:
                if key.endswith("_source") or key in ("min_in", "ideal_in"):
                    continue
                assert f'"{key}"' in code, f"{rule['id']}.{key} is in the rules table but no code reads it"


def test_forced_internal_error_is_one_line_exit_two(house, monkeypatch, capsys):
    def boom(ctx):
        raise ZeroDivisionError("boom\nsecond line")
    monkeypatch.setattr(cr.CHECKERS[2], "run", boom)           # KIT-13
    assert cr.main([str(house), "--room", "kitchen"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("check_rules: internal error in KIT-13: ZeroDivisionError: boom") and len(err.strip().splitlines()) == 1


# --------------------------------------------------------------------------- one unique, readable name for everything

DUPLICATES = {
    "fixtures": [
        {"id": "kitchen-island-2", "kind": "island", "position": [130, 100], "width": 60, "depth": 36, "height": 36},
        {"id": "kitchen-tall-1", "kind": "tall-cabinet", "wall": "kitchen-w1", "offset": 60, "width": 24, "depth": 24, "height": 84},
        {"id": "kitchen-tall-2", "kind": "tall-cabinet", "wall": "kitchen-w1", "offset": 90, "width": 30, "depth": 24, "height": 84},
        {"id": "kitchen-tall-3", "kind": "tall-cabinet", "wall": "kitchen-w3", "offset": 0, "width": 12, "depth": 12, "height": 84},
        {"id": "kitchen-tall-4", "kind": "tall-cabinet", "wall": "kitchen-w3", "offset": 14, "width": 12, "depth": 12, "height": 84},
        {"id": "kitchen-free-tall-1", "kind": "tall-cabinet", "position": [100, 100], "width": 20, "depth": 20, "height": 84},
        {"id": "kitchen-free-tall-2", "kind": "tall-cabinet", "position": [30, 100], "width": 20, "depth": 20, "height": 84}],
    "objects": [
        {"id": "kitchen-storage-1", "kind": "storage", "label": "RoomPlan Storage1", "position": [20, 20], "width": 20, "depth": 20},
        {"id": "kitchen-storage-2", "kind": "storage", "label": "RoomPlan Storage2", "position": [22, 24], "width": 20, "depth": 20}],
    "openings": [
        {"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 32, "to": "exterior",
         "swing": {"into": "this-room", "hinge": "left"}}],
}


def add_duplicates(d):
    for key, items in DUPLICATES.items():
        d[key] += items


def all_names(room, rooms):
    from names import Namer
    n = Namer(room, rooms)
    ids = [e["id"] for k in ("openings", "fixtures", "objects") for e in room.get(k, [])]
    return {i: n.name(i) for i in ids}


@pytest.mark.parametrize("hints", [True, False])
def test_every_entity_in_the_sample_rooms_has_a_unique_name(hints):
    from names import Namer
    rooms = cr.load_model(SAMPLE)[1]
    for room in rooms.values():
        n = Namer(room, rooms, hints=hints)
        names = {e["id"]: n.name(e["id"]) for k in ("openings", "fixtures", "objects") for e in room.get(k, [])}
        assert len(set(names.values())) == len(names), names
        assert not any("kitchen-" in v or "dining-" in v for v in names.values())


def test_names_do_not_repeat_the_item_in_its_own_hint_and_show_rooms_by_name():
    rooms = cr.load_model(SAMPLE)[1]
    names = all_names(rooms["kitchen"], rooms)
    assert names["kitchen-range"] == "the range on wall W2"
    assert names["kitchen-sink"] == "the sink on wall W3"
    assert names["kitchen-fridge"] == "the fridge on wall W2 (the wall behind the range)"
    assert names["kitchen-w3-win1"] == "the window on wall W3 (the wall behind the sink)"
    assert names["kitchen-w4-door1"].startswith("the passage to the dining room on wall W4")
    assert "to dining " not in " ".join(names.values())


def test_duplicate_kinds_all_get_unique_names_in_both_tools(house):
    edit_yaml(house / KITCHEN, add_duplicates)
    rooms = cr.load_model(house)[1]
    names = all_names(rooms["kitchen"], rooms)
    plain = [v for v in names.values() if not v.startswith("one of the")]
    assert len(set(plain)) == len(plain), sorted(names.values())
    assert names["kitchen-storage-1"] == names["kitchen-storage-2"] and names["kitchen-storage-1"].startswith("one of the two storage units")
    assert names["kitchen-island"] != names["kitchen-island-2"] and "nearest" in names["kitchen-island-2"]
    assert "(" not in names["kitchen-free-tall-2"]          # a landmark is named briefly, without its own wall hint
    assert "24-in tall cabinet" in names["kitchen-tall-1"] and "30-in tall cabinet" in names["kitchen-tall-2"]
    assert names["kitchen-tall-3"].startswith("the right tall cabinet") and names["kitchen-tall-4"].startswith("the left tall cabinet")
    assert {names["kitchen-w1-door1"].split(" to ")[0], names["kitchen-w1-door2"].split(" to ")[0]} == {"the left door", "the right door"}
    assert not any("," in v for v in names.values())
    for text in names.values():
        assert "RoomPlan" not in text and not re.search(r"\bkitchen-", text)
    # the rules checker reads the same namer
    ctx = cr.Ctx(rooms["kitchen"], rooms, {}, {}, {}, 1.0)
    for e in rooms["kitchen"]["fixtures"] + rooms["kitchen"]["objects"]:
        assert ctx.nice(e) == names[e["id"]]
    for o in rooms["kitchen"]["openings"]:
        assert ctx.opening_name(o) == names[o["id"]]
    # and the capture checklist asks about a duplicate by that name
    import capture_checklist as cc
    edit_yaml(house / KITCHEN, lambda d: [f.pop("door", None) for f in d["fixtures"]])
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-dw3", "kind": "dishwasher", "wall": "kitchen-w1", "offset": 120, "width": 24, "depth": 24, "height": 34}))
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-dw4", "kind": "dishwasher", "wall": "kitchen-w1", "offset": 148, "width": 18, "depth": 24, "height": 34}))
    rooms = cr.load_model(house)[1]
    names = all_names(rooms["kitchen"], rooms)
    items = {i["targets"][0]: i for i in cc.build(house, "kitchen")["items"] if i["targets"][0].endswith(".door")}
    asks = {t: i["where"] for t, i in items.items()}
    # the title carries the name (and its wall hint); the instructions say it again without repeating the hint
    assert items["kitchen-dw3.door"]["what"] == f"Door of {names['kitchen-dw3']}"
    assert asks["kitchen-dw3.door"].startswith((lambda n: n[0].upper() + n[1:])(re.sub(r" \(.*\)$", "", names["kitchen-dw3"].removeprefix("the "))))
    assert asks["kitchen-dw3.door"].split(":")[0] != asks["kitchen-dw4.door"].split(":")[0]


# =========================================================================== round 2 review

# --------------------------------------------------------------------------- DOOR-01: the doorway first, then the arc

@pytest.mark.parametrize("x, jamb", [(37.0, "hinge"), (11.0, "latch")])
def test_door01_as_built_fixture_in_the_doorway_of_an_in_swinging_door_is_info_with_its_reach(house, x, jamb):
    # the sample's 32 in door (x 8-40, swinging into the room, hinged at x = 40) with a cabinet 4 in into the doorway
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(cab(position=[x, 2], width=6.5, depth=4)))
    found = hits(run(house), "DOOR-01")
    assert [f["severity"] for f in found] == ["INFO"], found          # one finding: the doorway, not the arc as well
    f = found[0]
    assert "stands in the doorway" in f["detail"] and "4 in into it" in f["detail"] and "3 in" not in f["detail"].split("into it")[0][-12:]
    assert f["values"]["reach_in"] == 4 and "tape check would settle it" in f["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def test_door01_planned_fixture_in_the_doorway_is_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(cab(position=[37.0, 2], width=6.5, depth=4, prov=PLANNED)))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR" and "4 in into it" in f["detail"]


# --------------------------------------------------------------------------- KIT-13: a touched body doesn't hide a door-vs-door error

@pytest.mark.parametrize("range_door", [40.5, 20])
def test_kit13_a_body_touch_does_not_hide_door_against_door(house, monkeypatch, range_door):
    monkeypatch.setattr(roomfacts, "FRONT_SRC", cr.FRONT_SRC | {"scan"})      # let this scanned test appliance say which way it faces
    def build(d):
        fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": range_door})
        d["fixtures"].append({"id": "kitchen-dw-isl", "kind": "dishwasher", "position": [90, 60], "rotation": 90, "width": 24,
                              "depth": 24, "height": 34.5, "door": {"type": "drop-down", "swing_depth": 24}})
    edit_yaml(house / KITCHEN, build)
    res = hits(run(house), "KIT-13")
    both = [f for f in res if set(f["entities"]) == {"kitchen-range", "kitchen-dw-isl"}]
    assert [f["severity"] for f in both] == ["ERROR"] and "when both are open" in both[0]["detail"]
    assert not any(f["severity"] == "ERROR" and "kitchen-island" in f["entities"] and "kitchen-dw-isl" in f["entities"] for f in res)


def test_kit13_a_scanned_rotation_gives_no_front(house):
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {k: v for k, v in dw2(position=[130, 125], rotation=0).items() if k != "prov"}))      # the room's scan says rotation 0
    skips = [f for f in hits(run(house), "KIT-13", "SKIP") if "kitchen-dw2" in f["entities"]]
    assert len(skips) == 1 and "which way it faces isn't recorded" in skips[0]["detail"]
    assert {"owner", "proposal"} == set(cr.FRONT_SRC)


# --------------------------------------------------------------------------- planned detection at any depth, and in the other room

def test_a_proposal_anywhere_inside_an_item_makes_it_planned(house):
    # the range's door depth is a proposal: 0.6 in into the island is then an ERROR, not noise
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-range").update(
        door={"type": "drop-down", "swing_depth": {"v": 40.6, "src": "proposal", "date": "2026-12-08", "conf": "L"}}))
    (f,) = hits(run(house), "KIT-13")
    assert f["severity"] == "ERROR"
    assert cr.has_proposal({"a": [{"b": {"src": "proposal"}}]}) and not cr.has_proposal({"a": {"src": "derived"}})


def swings_into_the_dining_room(d):
    o = next(o for o in d["openings"] if o["id"] == "kitchen-w4-door1")
    o.update(kind="door", swing={"into": "other-side", "hinge": "left"})


def table_at(x):
    return lambda d: d["objects"][0].update(position=[x, 66])


@pytest.mark.parametrize("x, severity", [(-70.5, "INFO"), (-60, "ERROR")])
def test_door01_judges_items_in_the_room_it_swings_into_by_that_rooms_provenance(house, x, severity):
    edit_yaml(house / KITCHEN, swings_into_the_dining_room)
    edit_yaml(house / "rooms/dining.yaml", table_at(x))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == severity and "in the dining room" in f["detail"]
    if severity == "INFO":
        assert "the dining room's scan is probably off there" in f["detail"]


def test_door01_a_planned_item_in_the_other_room_is_an_error_even_for_a_thin_touch(house):
    edit_yaml(house / KITCHEN, swings_into_the_dining_room)
    def move(d):
        d["objects"][0].update(position=[-70.5, 66], prov=PLANNED)
    edit_yaml(house / "rooms/dining.yaml", move)
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR"


# --------------------------------------------------------------------------- CIRC-01: grade the raw width, show it rounded

def part_gap(d, gap):
    """gap_room with the gap between the two partitions set to `gap` inches (the first one covers x 0-70)."""
    gap_room(d)
    right = 168 - (70 + gap)
    d["objects"][1].update(position=[168 - right / 2, 100], width=right)


def test_circ01_a_gap_of_23_8_is_an_error_and_one_of_24_2_is_a_warn(house):
    edit_yaml(house / KITCHEN, lambda d: part_gap(d, 23.8))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "ERROR" and "only 23.8 in gets through, below the 24 in minimum" in f["detail"]
    edit_yaml(house / KITCHEN, lambda d: part_gap(d, 24.2))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == pytest.approx(24.2, abs=0.1) and "there's 24 in to walk through" in f["detail"]


def test_circ01_widths_and_thresholds_are_shown_to_half_an_inch(house):
    edit_yaml(house / KITCHEN, lambda d: part_gap(d, 26.8))
    (f,) = hits(run(house), "CIRC-01")
    shown = re.findall(r"(\d+(?:[.]\d+)?) in\b", f["detail"])
    assert all(float(v) * 2 == int(float(v) * 2) for v in shown), (shown, f["detail"])


# --------------------------------------------------------------------------- CIRC-01: the strictest route and the honest "who"

def three_doors(d, gap, third_width):
    """A passage on the north wall; two on the south wall; a partition between with a gap of `gap` in."""
    gap_room(d)
    d["openings"] = [o for o in d["openings"] if o["kind"] == "window"] + [
        {"id": "kitchen-w3-door1", "kind": "passage", "wall": "kitchen-w3", "offset": 60, "width": 36},
        {"id": "kitchen-w1-door1", "kind": "passage", "wall": "kitchen-w1", "offset": 8, "width": 36},
        {"id": "kitchen-w1-door2", "kind": "passage", "wall": "kitchen-w1", "offset": 100, "width": third_width}]
    d["objects"][0].update(position=[35, 100], width=70)
    right = 168 - (70 + gap)
    d["objects"][1].update(position=[168 - right / 2, 100], width=right)


def test_circ01_three_doorways_where_only_one_route_fails(house):
    # a 20 in passage can't expect more than 19 in, so its route through the 25 in gap is fine; the two 36 in ones fail
    edit_yaml(house / KITCHEN, lambda d: three_doors(d, 25, 20))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "WARN" and len(f["values"]["routes"]) == 1
    assert "every route" not in f["detail"].lower() and "other route" not in f["detail"]
    assert "less than the 35 in the doors on the route from" in f["detail"] and "(36 in is ideal)" in f["detail"]


def test_circ01_every_route_from_a_door_only_when_it_is_true(house):
    edit_yaml(house / KITCHEN, lambda d: three_doors(d, 25, 36))
    (f,) = hits(run(house), "CIRC-01")
    assert len(f["values"]["routes"]) == 2
    assert "Every route from the passage on wall W3" in f["detail"] or "1 other route from the passage on wall W3 passes here too" in f["detail"]
    # a fourth doorway whose route passes elsewhere: not "every" any more
    def four(d):
        three_doors(d, 25, 36)
        d["openings"].append({"id": "kitchen-w3-door2", "kind": "passage", "wall": "kitchen-w3", "offset": 110, "width": 20})
    edit_yaml(house / KITCHEN, four)
    found = hits(run(house), "CIRC-01")
    assert found and all("every route" not in f["detail"].lower() for f in found)


def two_failing_routes(d):
    """One 25 in pinch; two routes cross it and both fail. The first one found (the 31 in passage, listed first, to the
    south passage) expects 30 in; the second (the 36 in passages) expects 35, so only the strictest-route logic gets 35."""
    three_doors(d, 25, 36)
    d["openings"] = [o for o in d["openings"] if o["id"] != "kitchen-w1-door2"]
    d["openings"].insert(0, {"id": "kitchen-w3-door2", "kind": "passage", "wall": "kitchen-w3", "offset": 120, "width": 31})


def test_circ01_the_strictest_route_through_a_pinch_sets_the_expectation(house):
    edit_yaml(house / KITCHEN, two_failing_routes)
    (f,) = hits(run(house), "CIRC-01")
    assert len(f["values"]["routes"]) == 2 and f["severity"] == "WARN"
    assert f["values"]["ideal_in"] == 35                         # not the first route's 30
    assert "less than the 35 in the doors on the route from the 36-in passage on wall W3" in f["detail"]
    assert "(36 in is ideal)" in f["detail"] and "1 other route" in f["detail"] and "passes here too" in f["detail"]
    assert "narrowest" not in f["detail"] and ";" not in f["detail"]
    assert "31-in" not in f["detail"].split("allow")[0].split("route from")[1]     # the route named is the 36 in one
    assert "1 other route from the passage on wall W1 passes here too" in f["detail"]


# --------------------------------------------------------------------------- CIRC-01: the doorway strips stay outside

def notched_room(d):
    d["polygon"] = [[0, 0], [168, 0], [168, 144], [100, 144], [100, 60], [0, 60]]
    d["zones"] = []
    d["walls"] = [
        {"id": "kitchen-w1", "from": [0, 0], "to": [168, 0], "thickness": 4.5},
        {"id": "kitchen-w2", "from": [168, 0], "to": [168, 144], "thickness": 4.5},
        {"id": "kitchen-w3", "from": [168, 144], "to": [100, 144], "thickness": 4.5},
        {"id": "kitchen-w4", "from": [100, 144], "to": [100, 60], "thickness": 4.5},
        {"id": "kitchen-w5", "from": [100, 60], "to": [0, 60], "thickness": 4.5},
        {"id": "kitchen-w6", "from": [0, 60], "to": [0, 0], "thickness": 4.5}]
    d["openings"] = [
        {"id": "kitchen-w5-door1", "kind": "passage", "wall": "kitchen-w5", "offset": 54, "width": 36, "height": 80},
        {"id": "kitchen-w4-door1", "kind": "passage", "wall": "kitchen-w4", "offset": 24, "width": 36, "height": 80}]
    d["fixtures"] = []
    d["objects"] = [{"id": "kitchen-partition", "kind": "partition", "position": [100, 30], "width": 4, "depth": 60, "height": 72}]


def test_circ01_doorway_strips_do_not_join_up_outside_a_notched_room(house):
    # both doorways face the notch (outside the room); a partition closes the way between the arms inside. The strips
    # outside the doorways overlap each other in the notch, which must not make a route between them.
    edit_yaml(house / KITCHEN, notched_room)
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "ERROR" and "there's no way through" in f["detail"]
    # and with the partition gone the way between them is the room itself: not blocked
    edit_yaml(house / KITCHEN, lambda d: d.update(objects=[]))
    assert not hits(run(house), "CIRC-01", "ERROR")


# --------------------------------------------------------------------------- taped island aisles apply only to the pair measured

def free_tall(d, x, y, w=14, depth=4, rotation=90):
    d["fixtures"].append({"id": "kitchen-tall-free", "kind": "tall-cabinet", "position": [x, y], "width": w, "depth": depth,
                          "height": 84, "rotation": rotation})


def set_tape(house, target, value):
    edit_yaml(house / "measurements/tape-sample-1.yaml", lambda d: d.update(
        checks=[c for c in d["checks"] if "aisle" not in c["target"]] + [{"id": "c9", "target": target, "value": value}]))


def test_a_tape_applies_to_the_pair_the_capture_item_asked_about_not_the_one_nearest_in_number(house):
    # a free tall cabinet stands 37 in off the island's east edge and the range at 40; the capture checklist asks the
    # reading across to the tall cabinet (the nearest). The owner tapes 39: that is the tall cabinet's aisle. Going by
    # whichever scan is closest to the tape would hand 39 to the range, which is how a scan error moves a tape.
    edit_yaml(house / KITCHEN, lambda d: free_tall(d, 141, 51))
    set_tape(house, "kitchen:island-east-aisle", 39)
    res = run(house)
    by = {tuple(f["entities"]): f for f in hits(res, "KIT-01") if f["severity"] != "INFO"}
    tall = by[("kitchen-island", "kitchen-tall-free")]
    rng = by[("kitchen-range", "kitchen-island")]
    assert tall["values"]["clear_in"] == 39 and "(taped)" in tall["detail"]
    assert rng["values"]["clear_in"] == 40 and "taped" not in rng["detail"]
    # the capture checklist asks that same pair, through the same helper
    import capture_checklist as cc
    room = cr.load_model(house)[1]["kitchen"]
    walls = {w["id"]: w for w in room["walls"]}
    poly = cc.Polygon(room["polygon"])
    shapes = {f["id"]: cc.footprint(f, walls, poly) for f in room["fixtures"]}
    pairs = cc.island_aisle_pairs(next(f for f in room["fixtures"] if f["id"] == "kitchen-island"), room["fixtures"], shapes, walls, poly)
    assert {p["side"]: p["fixture"]["id"] for p in pairs}["east"] == "kitchen-tall-free"


def test_a_tape_that_would_be_closer_to_a_farther_scan_still_lands_on_the_nearer_pair(house):
    # the scan has the tall cabinet at 29 in and the range at 40; the owner tapes 36. The tall cabinet is the pair the
    # capture item asked about, so it takes 36 and its own INFO (scan 29, tape 36). The range's aisle is still the
    # scan's 40: no INFO and no taped mark on it.
    edit_yaml(house / KITCHEN, lambda d: free_tall(d, 133, 51))
    set_tape(house, "kitchen:island-east-aisle", 36)
    res = run(house)
    infos = hits(res, "KIT-01", "INFO")
    assert len(infos) == 1 and "tall cabinet" in infos[0]["detail"] and "scan 29 in, tape 36 in" in infos[0]["detail"]
    rng = next(f for f in hits(res, "KIT-01") if f["entities"] == ["kitchen-range", "kitchen-island"])
    assert rng["values"]["clear_in"] == 40 and "taped" not in rng["detail"]


def test_the_samples_north_tape_is_for_whatever_is_nearest_the_islands_north_edge(house):
    # a free tall cabinet now stands 22 in off the island's north edge: it is the nearest thing across that side, so
    # it is what the capture item asks about and what the 42 in tape belongs to. The counter's aisle is the scan's.
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-tall-free", "kind": "tall-cabinet", "position": [90, 112], "width": 24, "depth": 24, "height": 84}))
    res = run(house)
    assert not hits(res, "KIT-01", "ERROR")
    (info,) = hits(res, "KIT-01", "INFO")
    assert "kitchen-tall-free" in info["entities"] and "scan 22 in, tape 42 in" in info["detail"]


# --------------------------------------------------------------------------- WIN-01: the margin applies in the approach path too

def test_win01_an_as_built_counter_a_little_over_the_sill_and_off_the_wall_is_not_a_tall_obstruction(house):
    # top 1.5 in above the 42 in sill, 2.5 in off the wall: within what the model could be off by, so no approach warning
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-cnt", "kind": "base-cabinet", "position": [84, 129.5], "width": 48, "depth": 24, "height": 43.5}))
    assert not [f for f in hits(run(house), "WIN-01") if f["severity"] in ("WARN", "ERROR")]
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-cnt").update(height=50))
    assert [f for f in hits(run(house), "WIN-01") if f["severity"] in ("WARN", "ERROR")]


# --------------------------------------------------------------------------- names: findable on site

def two_doors_on_w1(d, w2):
    d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": w2, "to": "exterior",
                          "swing": {"into": "this-room", "hinge": "left"}})
    next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1")["width"] = 32


@pytest.mark.parametrize("w2, by_width", [(34, False), (35, True), (40, True)])
def test_names_use_width_only_when_it_differs_by_three_inches_or_more(house, w2, by_width):
    from names import Namer
    edit_yaml(house / KITCHEN, lambda d: two_doors_on_w1(d, w2))
    rooms = cr.load_model(house)[1]
    n = Namer(rooms["kitchen"], rooms)
    a, b = n.name("kitchen-w1-door1"), n.name("kitchen-w1-door2")
    assert a != b
    if by_width:
        assert "32-in" in a and f"{w2}-in" in b
    else:
        assert "-in" not in a + b and {a.split(" to ")[0], b.split(" to ")[0]} == {"the left door", "the right door"}


def test_free_items_are_told_apart_by_landmark_then_compass_and_never_by_a_count(house):
    from names import Namer
    def chairs(d):
        d["objects"] += [{"id": f"kitchen-chair-{i}", "kind": "chair", "position": p, "width": 18, "depth": 18, "height": 36}
                         for i, p in enumerate([[30, 100], [32, 120], [28, 80]], 1)]
        d["objects"] += [{"id": f"kitchen-bin-{i}", "kind": "bin", "position": p, "width": 12, "depth": 12, "height": 20}
                         for i, p in enumerate([[150, 130], [150, 132], [152, 131]], 1)]
    edit_yaml(house / KITCHEN, chairs)
    rooms = cr.load_model(house)[1]
    names = Namer(rooms["kitchen"], rooms).names
    mine = {k: v for k, v in names.items() if "-chair-" in k or "-bin-" in k}
    chairs_only = {k: v for k, v in mine.items() if "-chair-" in k}
    assert len(set(chairs_only.values())) == 3, mine
    assert {v for k, v in mine.items() if "-bin-" in k} == {"one of the three bins left of the range"} or \
        all(v.startswith("one of the three bins") for k, v in mine.items() if "-bin-" in k)
    assert not any(re.search(r"\d(st|nd|rd|th) of \d", v) for v in names.values())
    assert all(re.search(r"nearest|left of|right of|north|south|east|west|middle", v) for v in chairs_only.values()), chairs_only
    assert "(" not in " ".join(v for v in mine.values() if "nearest" in v)


def test_stools_at_an_island_are_named_by_where_they_sit(house):
    from names import Namer
    rooms = cr.load_model(house)[1]
    n = Namer(rooms["kitchen"], rooms)
    assert {n.name("kitchen-stool-1"), n.name("kitchen-stool-2")} == {"the stool south-west of the island", "the stool south-east of the island"}


# --------------------------------------------------------------------------- scanned storage units either side of a fireplace

def storage_either_side(d):
    """A fireplace on the north wall with two wide, overlapping storage objects each side (widths within 3 in in pairs)."""
    clear_room(d)
    d["fixtures"] = [{"id": "kitchen-fireplace", "kind": "fireplace", "wall": "kitchen-w3", "offset": 60, "width": 30,
                      "depth": 14, "height": 40}]                      # x 78-108 on the north wall
    d["objects"] = [{"id": f"kitchen-storage-{i}", "kind": "storage", "label": f"RoomPlan Storage{i}", "position": [x, 134],
                     "width": w, "depth": 20, "height": 50}
                    for i, (x, w) in enumerate([(22, 43), (55, 45), (128, 55), (141, 57)], 1)]


def test_four_storage_units_around_a_fireplace_are_named_apart_and_read_well(house):
    from names import Namer
    edit_yaml(house / KITCHEN, storage_either_side)
    rooms = cr.load_model(house)[1]
    names = {i: Namer(rooms["kitchen"], rooms).name(i) for i in (f"kitchen-storage-{k}" for k in range(1, 5))}
    assert len(set(names.values())) == 4, names
    assert all("same spot" not in v and v.startswith("the ") and "storage unit" in v for v in names.values()), names
    assert "left of the fireplace" not in names["kitchen-storage-1"]          # two share each side, so the wall order is used
    assert [names[f"kitchen-storage-{k}"] for k in (1, 2, 3, 4)] == [
        f"the {o} storage unit from the left on wall W3" for o in ("1st", "2nd", "3rd", "4th")]
    res = run(house)
    geom = [f["detail"] for f in hits(res, "GEOM-01") if len(f["entities"]) == 2 and all(e.startswith("kitchen-storage") for e in f["entities"])]
    assert len(geom) == 2
    for line in geom:
        assert "same spot" not in line and "storage unit" in line and " and " in line and re.search(r"overlap by \d", line), line
        a, b = re.findall(r"the \w+ storage unit from the left on wall W3", line)[:2]
        assert a != b


def test_one_storage_unit_each_side_of_a_fireplace_is_left_and_right_of_it(house):
    from names import Namer
    def two(d):
        storage_either_side(d)
        d["objects"] = [d["objects"][0], d["objects"][3]]
    edit_yaml(house / KITCHEN, two)
    rooms = cr.load_model(house)[1]
    n = Namer(rooms["kitchen"], rooms)
    assert {n.name("kitchen-storage-1"), n.name("kitchen-storage-4")} == {
        "the storage unit right of the fireplace", "the storage unit left of the fireplace"} or \
        {n.name("kitchen-storage-1"), n.name("kitchen-storage-4")} == {"the 43-in storage unit", "the 57-in storage unit"}


def test_two_units_really_on_one_spot_are_one_sentence_not_two_same_names(house):
    def twin(d):
        clear_room(d)
        d["objects"] = [{"id": f"kitchen-storage-{i}", "kind": "storage", "position": [60 + i, 134], "width": 40, "depth": 20,
                         "height": 50} for i in (1, 2)]
    edit_yaml(house / KITCHEN, twin)
    (f,) = hits(run(house), "GEOM-01")
    assert f["detail"].startswith("The scan shows two storage units on top of each other ")
    assert " and " not in f["detail"] and "probably counted one unit twice; check whether one unit stands there." in f["detail"]
    assert "tape" not in f["detail"]


def test_circ01_gives_each_wall_hint_once(house):
    set_island(house, position=[60, 60])
    (f,) = hits(run(house), "CIRC-01")
    hints = re.findall(r"[(][^()]*[)]", f["detail"])
    assert len(hints) == len(set(hints)), f["detail"]


# --------------------------------------------------------------------------- scanner duplicates around a fireplace

def doubled_storage(d):
    """A fireplace on the north wall; each side of it a unit the scanner counted twice (centres 4 in apart, widths a few
    inches different, no wall); a long low unit on the south wall and a tall one turned 90 degrees on the east wall."""
    clear_room(d)
    d["openings"] = [o for o in d["openings"] if o["kind"] != "window"]          # so the fireplace is the landmark on its wall
    d["fixtures"] = [{"id": "kitchen-fireplace", "kind": "fireplace", "wall": "kitchen-w3", "offset": 50, "width": 66,
                      "depth": 14, "height": 40}]                           # x 52-118
    def box(i, x, y, w, depth, height, rotation=0):
        return {"id": f"kitchen-storage-{i}", "kind": "storage", "label": f"RoomPlan Storage{i}", "position": [x, y],
                "width": w, "depth": depth, "height": height, "rotation": rotation}
    d["objects"] = [box(1, 28, 134, 48, 20, 50), box(2, 32, 134, 52, 20, 50),            # left of the fireplace
                    box(3, 141, 134, 40, 20, 50), box(4, 145, 134, 41, 20, 50),          # right of it
                    box(5, 84, 7, 70, 14, 30),                                           # long and low, south wall
                    box(6, 160, 70, 40, 16, 84, rotation=90)]                            # tall, east wall


def test_scanner_duplicates_are_clusters_named_by_where_they_are(house):
    from names import Namer
    edit_yaml(house / KITCHEN, doubled_storage)
    rooms = cr.load_model(house)[1]
    names = {i: Namer(rooms["kitchen"], rooms).name(i) for i in (f"kitchen-storage-{k}" for k in range(1, 7))}
    assert names["kitchen-storage-1"] == names["kitchen-storage-2"] == "one of the two storage units left of the fireplace"
    assert names["kitchen-storage-3"] == names["kitchen-storage-4"] == "one of the two storage units right of the fireplace"
    singles = [names["kitchen-storage-5"], names["kitchen-storage-6"]]
    assert len(set(singles)) == 2 and not set(singles) & {names["kitchen-storage-1"], names["kitchen-storage-3"]}
    assert not any(re.search(r"\b\d(st|nd|rd|th) of \d+|of 6|at that spot \(", v) for v in names.values()), names
    # every name is unique, or explicitly "one of the two ..."
    plain = [v for v in names.values() if not v.startswith("one of the two")]
    assert len(set(plain)) == len(plain) and all(v.endswith("storage unit") for v in plain), names


def test_geom01_says_a_scanner_probably_counted_one_unit_twice(house):
    edit_yaml(house / KITCHEN, doubled_storage)
    lines = [f["detail"] for f in hits(run(house), "GEOM-01")]
    sev = {f["detail"]: f["severity"] for f in hits(run(house), "GEOM-01")}
    left = "The scan shows two storage units on top of each other left of the fireplace; it probably counted one unit twice; check whether one unit stands there."
    right = left.replace("left of", "right of")
    assert left in lines and right in lines and sev[left] == sev[right] == "INFO"
    assert not any("same spot" in l and " and " in l for l in lines)
    assert not any(re.search(r"of 6|\d(st|nd|rd|th) of \d", l) for l in lines)
    # a cluster member overlapping something else is named as a member of its cluster
    other = [l for l in lines if l.startswith("In the model, the fireplace on wall W3 and one of the two")]
    assert other == ["In the model, the fireplace on wall W3 and one of the two storage units left of the fireplace overlap by 6 in; "
                     "the scan is probably off there; a tape check would settle it."], lines


# --------------------------------------------------------------------------- CIRC-01 strips never re-enter the room; DOOR-01 doorway strip

def u_room(slot, prov):
    """A U-shaped room: two arms joined along the south, a `slot` in wide gap between them, a partition closing the join.
    A door on the west arm's slot wall and a passage on the east arm's slot wall face each other across the slot."""
    s, x0 = slot, 1000
    pts = [[x0, 0], [x0 + 160 + s, 0], [x0 + 160 + s, 200], [x0 + 80 + s, 200], [x0 + 80 + s, 60], [x0 + 80, 60], [x0 + 80, 200], [x0, 200]]
    walls = [{"id": f"u-w{k + 1}", "from": pts[k], "to": pts[(k + 1) % len(pts)]} for k in range(len(pts))]
    return {"id": "u", "name": "U room", "floor": "f1", "prov": prov,
            "polygon": pts, "walls": walls,
            "openings": [{"id": "u-w6-door1", "kind": "door", "wall": "u-w6", "offset": 60, "width": 32, "height": 80, "to": "pantry",
                          "swing": {"into": "other-side", "hinge": "left"}},
                         {"id": "u-w4-p1", "kind": "passage", "wall": "u-w4", "offset": 60, "width": 36, "height": 80, "to": "hall"}],
            "fixtures": [], "objects": [{"id": "u-block", "kind": "partition", "position": [x0 + 80 + s / 2, 30], "width": s + 20,
                                         "depth": 60, "height": 80}]}


def test_circ01_a_doorway_strip_that_would_reach_back_into_the_room_is_clipped(house):
    # the slot is 10 in wide; each doorway's 60 in strip would run across it and 50 in into the other arm. Unclipped,
    # that gives a way round the partition (16 in wide); clipped to the outside, there is none.
    import yaml as _yaml
    (house / "rooms/u.yaml").write_text(_yaml.safe_dump(u_room(10, cr.load_model(house)[1]["kitchen"]["prov"]), sort_keys=False))
    (f,) = hits(run(house, "u"), "CIRC-01")
    assert f["severity"] == "ERROR" and "there's no way through" in f["detail"] and f["values"]["clear_in"] == 0


def test_door01_a_fixture_two_inches_into_a_doorway_strip_is_found_standing_in_it(house):
    # the doorway strip is 3 in deep (doorway_strip_in). A cabinet 1 in off the wall line has its first 2 in in the
    # strip, so it stands in the doorway; with a strip of 0.3 in it would be missed.
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].append(
        {"id": "kitchen-jamb2", "kind": "base-cabinet", "position": [24, 11], "width": 20, "depth": 20, "height": 36}))
    found = [f for f in hits(run(house), "DOOR-01") if "kitchen-jamb2" in f["entities"]]
    assert len(found) == 1 and "stands in the doorway" in found[0]["detail"]


def test_door01_a_fixture_in_a_doorway_is_found_even_when_the_swing_is_not_recorded(house):
    def go(d):
        next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1").pop("swing")
        d["fixtures"].append({"id": "kitchen-jamb2", "kind": "base-cabinet", "position": [24, 3], "width": 20, "depth": 6, "height": 36})
    edit_yaml(house / KITCHEN, go)
    res = run(house)
    assert [f for f in hits(res, "DOOR-01") if f["severity"] == "SKIP"]
    assert [f for f in hits(res, "DOOR-01") if "kitchen-jamb2" in f["entities"] and f["severity"] in ("ERROR", "INFO")]


def test_json_values_keep_two_decimals_and_only_the_text_rounds(house):
    part = lambda d: part_gap(d, 26.8)
    edit_yaml(house / KITCHEN, part)
    (f,) = hits(run(house), "CIRC-01")
    assert f["values"]["clear_in"] == pytest.approx(26.8, abs=0.1) and f["values"]["clear_in"] % 0.5 != 0
    assert round(f["values"]["clear_in"], 2) == f["values"]["clear_in"]


def three_storage(d):
    clear_room(d)
    d["objects"] = [{"id": f"kitchen-storage-{i}", "kind": "storage", "position": [60 + i, 134], "width": 40, "depth": 20, "height": 50}
                    for i in (1, 2, 3)]


def test_geom01_three_in_one_place_says_one_unit_three_times_and_asks_to_check_not_tape(house):
    edit_yaml(house / KITCHEN, three_storage)
    lines = [f["detail"] for f in hits(run(house), "GEOM-01")]
    assert len(lines) == 1
    assert lines[0].startswith("The scan shows three storage units on top of each other ")
    assert "it probably counted one unit three times; check whether one unit stands there." in lines[0] and "tape" not in lines[0]
    assert "twice" not in lines[0]


def test_every_hint_in_brackets_is_given_once_per_line_for_every_rule(house):
    edit_yaml(house / KITCHEN, lambda d: d["openings"].append(
        {"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 112, "width": 32, "height": 80,
         "swing": {"into": "this-room", "hinge": "right"}, "to": "exterior"}))
    for f in run(house)["findings"]:
        hints = re.findall(r" [(](?:next to |behind |the )[^()]*[)]", f["detail"])
        assert len(hints) == len(set(hints)), f["detail"]


# --------------------------------------------------------------------------- round 4: CIRC-01 text and grading, tape pair, reach-over width

def pinch_room(d, gap, south, north):
    """A partition across the room at y = 100 with a `gap` in wide gap (x 70 to 70 + gap); doors given as
    (wall, offset, width) lists on the south wall (kitchen-w1) and the north wall (kitchen-w3)."""
    clear_room(d)
    ops = [o for o in d["openings"] if o["kind"] == "window"]
    for k, (off, w) in enumerate(south):
        ops.append({"id": f"kitchen-w1-door{k + 1}", "kind": "passage", "wall": "kitchen-w1", "offset": off, "width": w})
    for k, (off, w) in enumerate(north):
        ops.append({"id": f"kitchen-w3-door{k + 1}", "kind": "passage", "wall": "kitchen-w3", "offset": off, "width": w})
    d["openings"] = ops
    right = 168 - (70 + gap)
    d["objects"] = [{"id": "kitchen-part-a", "kind": "partition", "position": [35, 100], "width": 70, "depth": 4, "height": 72},
                    {"id": "kitchen-part-b", "kind": "partition", "position": [168 - right / 2, 100], "width": right, "depth": 4, "height": 72}]


def test_circ01_every_route_from_a_door_is_said_only_when_every_route_from_it_passes(house):
    # south: a 40 in door and a 20 in one; north: two 40 in doors; a 30 in pinch. The 20 in door's routes (it can only
    # expect 19 in) pass; the 40 in door's two routes fail. Three routes leave the 40 in door (one is to the other south
    # door, which doesn't cross the pinch), so "every route" would be wrong.
    edit_yaml(house / KITCHEN, lambda d: pinch_room(d, 30, [(8, 40), (100, 20)], [(0, 40), (115, 40)]))
    (f,) = hits(run(house), "CIRC-01")
    assert len(f["values"]["routes"]) == 2 and "every route" not in f["detail"].lower()
    assert re.search(r"2 routes from the 40-in passage on wall W1 pass here\.", f["detail"]), f["detail"]


def test_circ01_a_capped_error_says_the_ideal_is_the_minimum_not_ideal(house):
    # two 20 in passages: a route can expect at most 19 in, so the 24 in minimum is held to 19; a 15 in pinch is an ERROR
    edit_yaml(house / KITCHEN, lambda d: pinch_room(d, 15, [(8, 20)], [(120, 20)]))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "ERROR"
    assert "only 15 in gets through, less than the 19 in the doors on the route from" in f["detail"]
    assert "(24 in is the minimum)" in f["detail"] and "ideal" not in f["detail"]


@pytest.mark.parametrize("gap, severity", [(24.0, "WARN"), (23.8, "ERROR"), (24.2, "WARN")])
def test_circ01_a_gap_of_exactly_24_in_is_not_below_24(house, gap, severity):
    edit_yaml(house / KITCHEN, lambda d: part_gap(d, gap))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == severity


def test_json_values_are_not_rounded_to_one_decimal(house):
    edit_yaml(house / KITCHEN, lambda d: part_gap(d, 26.84))
    (f,) = hits(run(house), "CIRC-01")
    assert abs(f["values"]["clear_in"] - 26.84) < 0.02            # one decimal would be 26.8


def test_win01_a_low_counter_counts_for_the_reach_over_check_by_its_width_from_the_rules_file(house, tmp_path):
    # a 30 in deep unit 14 in wide under the window: counted at 12 in (default), not when the rules file says 20 in
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(depth=30, width=14))
    assert hits(run(house), "WIN-01", "WARN")
    import shutil
    rules = tmp_path / "rules"
    shutil.copytree(ENGINE_ROOT / "rules", rules)
    edit_yaml(rules / "general.yaml", lambda d: next(r for r in d["rules"] if r["id"] == "WIN-01").update(reach_over_width_in=20))
    assert not hits(run(house, rules_dir=rules), "WIN-01", "WARN")
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(width=10))          # narrower than 12 in
    assert not hits(run(house), "WIN-01", "WARN")


def asked_east(house):
    import capture_checklist as cc
    room = cr.load_model(house)[1]["kitchen"]
    walls = {w["id"]: w for w in room["walls"]}
    poly = cc.Polygon(room["polygon"])
    shapes = {f["id"]: cc.footprint(f, walls, poly) for f in room["fixtures"]}
    isl = next(f for f in room["fixtures"] if f["id"] == "kitchen-island")
    return next(p for p in cc.island_aisle_pairs(isl, room["fixtures"], shapes, walls, poly) if p["side"] == "east")


def test_a_tall_cabinet_overlapping_the_island_by_3_in_is_not_a_facing_pair_so_the_tape_is_the_ranges(house):
    # the island spans y 42-78; a tall cabinet at x 130 (28 in off its east edge) spans y 75-99: it overlaps the island's
    # east side by 3 in, under the 6 in facing minimum. The checker does not pair them, so the capture checklist must not
    # ask about that pair either; the 39 in tape is the range's.
    edit_yaml(house / KITCHEN, lambda d: free_tall(d, 140, 87, w=20, depth=24, rotation=0))
    set_tape(house, "kitchen:island-east-aisle", 39)
    kit = hits(run(house), "KIT-01")
    assert not [f for f in kit if f["entities"] == ["kitchen-island", "kitchen-tall-free"]]
    rng = next(f for f in kit if f["entities"] == ["kitchen-range", "kitchen-island"])
    assert rng["values"]["clear_in"] == 39 and "(taped)" in rng["detail"]
    assert asked_east(house)["fixture"]["id"] == "kitchen-range"
    # with a 7 in overlap the cabinet faces the island, is nearer, and is the pair asked about (and taped)
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-tall-free").update(position=[140, 83]))
    assert asked_east(house)["fixture"]["id"] == "kitchen-tall-free"
    kit = {tuple(f["entities"]): f for f in hits(run(house), "KIT-01") if f["severity"] != "INFO"}
    assert kit[("kitchen-island", "kitchen-tall-free")]["values"]["clear_in"] == 39
    assert "target" not in kit[("kitchen-range", "kitchen-island")]["values"]


def test_a_finding_for_a_pair_that_is_not_the_asked_one_carries_no_island_target_and_no_tape_note(house):
    edit_yaml(house / KITCHEN, lambda d: free_tall(d, 141, 51))
    set_tape(house, "kitchen:island-east-aisle", 39)
    kit = {tuple(f["entities"]): f for f in hits(run(house), "KIT-01") if f["severity"] != "INFO"}
    rng = kit[("kitchen-range", "kitchen-island")]
    assert "target" not in rng["values"] and "tape check" not in rng["detail"]
    assert kit[("kitchen-island", "kitchen-tall-free")]["values"]["target"] == "kitchen:island-east-aisle"


def test_tape_is_for_branches(house):
    # a run member other than the asked fixture is the same run; an island facing an island and a side with no asked
    # pair take the tape
    from facing import Edge
    rooms = cr.load_model(house)[1]
    ctx = cr.Ctx(rooms["kitchen"], rooms, cr.load_rules(ENGINE_ROOT / "rules"), {}, {}, 1.0)
    fxs = {f["id"]: f for f in ctx.fixtures}
    edge = Edge((0, 0), (1, 0), 1.0, (1.0, 0.0), (0.0, 1.0))        # an edge facing east
    isl, e1, e2 = fxs["kitchen-island"], fxs["kitchen-base-e1"], fxs["kitchen-base-e2"]
    target = "kitchen:island-east-aisle"
    run_member = cr.Facing(isl, edge, e2, edge, 40.0, 0, 6)           # e2 is in e1's run along wall W2
    assert cr.tape_is_for(ctx, run_member, {target: e1})
    other_run = cr.Facing(isl, edge, fxs["kitchen-base-n1"], edge, 40.0, 0, 6)
    assert not cr.tape_is_for(ctx, other_run, {target: e1})
    assert cr.tape_is_for(ctx, run_member, {})                          # no asked pair for this side
    two_islands = dict(isl, id="kitchen-island-b")
    assert cr.tape_is_for(ctx, cr.Facing(isl, edge, two_islands, edge, 40.0, 0, 6), {target: e1})


# --------------------------------------------------------------------------- a double-counted cluster is one obstacle

def doubled_barrier(d):
    # a barrier from the west wall to within 30 in of the east wall, every part of it counted twice (4 in apart)
    pinch_room(d, 30, [(8, 40)], [(0, 40)])
    d["objects"] = [
        {"id": "kitchen-part-a", "kind": "partition", "position": [69, 100], "width": 138, "depth": 4, "height": 72},
        {"id": "kitchen-part-a2", "kind": "partition", "position": [69, 104], "width": 138, "depth": 4, "height": 72}]


def test_circ01_never_reports_a_pinch_between_two_members_of_one_double_counted_unit(house):
    edit_yaml(house / KITCHEN, doubled_barrier)
    (f,) = hits(run(house), "CIRC-01")
    assert f["detail"].count("one of the two partitions") <= 1, f["detail"]
    assert "one of the two partitions and one of the two partitions" not in f["detail"]


def test_door01_says_one_line_per_double_counted_unit_not_one_per_member(house):
    # two storage boxes for one unit stand where the entry door swings
    def go(d):
        d["objects"] += [{"id": f"kitchen-store-{k}", "kind": "storage", "position": [24 + k, 22], "width": 16, "depth": 16, "height": 40}
                         for k in (0, 2)]
    edit_yaml(house / KITCHEN, go)
    lines = [f for f in hits(run(house), "DOOR-01") if any(e.startswith("kitchen-store") for e in f["entities"])]
    assert len(lines) == 1 and "one of the two storage units" in lines[0]["detail"]



def test_door01_says_one_doorway_line_per_double_counted_unit_not_one_per_member(house):
    # the scan put two boxes for one as-built cabinet in the entry door's doorway (x 8-40 on wall W1); a loose object
    # there would be a real, movable obstruction (the arc check), but a fixture there is the model being off
    def go(d):
        d["fixtures"] += [cab(id=f"kitchen-cab-{k}", position=[20 + k, 2], width=8, depth=4) for k in (0, 2)]
    edit_yaml(house / KITCHEN, go)
    lines = [f for f in hits(run(house), "DOOR-01") if any(e.startswith("kitchen-cab") for e in f["entities"])]
    assert len(lines) == 1 and "stands in the doorway" in lines[0]["detail"], lines
    assert "one of the two base cabinets" in lines[0]["detail"] and lines[0]["severity"] == "INFO"


def test_a_wall_with_two_windows_is_the_wall_with_the_windows():
    import capture_checklist as cc
    one = [{"wall": "w3", "kind": "window"}]
    assert cc.windows_word("w3", one) == "window"
    assert cc.windows_word("w3", one + [{"wall": "w3", "kind": "window"}]) == "windows"
    assert cc.windows_word("w3", one + [{"wall": "w1", "kind": "window"}, {"wall": "w3", "kind": "door"}]) == "window"

# --------------------------------------------------------------------------- where the kitchen rules apply (one function)

def island_in_dining(d):
    d["zones"] = [{"id": "dining-eat", "name": "Eating area", "kind": "dining", "polygon": [[-144, 0], [0, 0], [0, 132], [-144, 132]],
                   "prov": {"src": "assumed", "date": "2026-01-10", "conf": "L"}}]
    d["fixtures"] = [
        {"id": "dining-island", "kind": "island", "position": [-72, 78], "width": 60, "depth": 24, "height": 36},
        {"id": "dining-base-n1", "kind": "counter", "wall": "dining-w3", "offset": 40, "width": 60, "depth": 24, "height": 36}]


def test_a_room_with_an_island_but_no_kitchen_zone_has_no_island_aisle_items_and_no_kit_findings(house):
    import capture_checklist as cc
    edit_yaml(house / "rooms/dining.yaml", island_in_dining)
    assert not [i for i in cc.build(house, "dining")["items"] if "aisle" in " ".join(i["targets"])]
    assert not [i for i in cc.build(house, "dining", zone_id="dining-eat")["items"] if "aisle" in " ".join(i["targets"])]
    assert not [f for f in run(house, "dining")["findings"] if f["rule"].startswith("KIT-")]
    # the one shared test says the same
    import yaml as _y
    room = _y.safe_load((house / "rooms/dining.yaml").read_text())
    from shapely.geometry import Polygon
    assert cc.kitchen_scope(room, Polygon(room["polygon"]))[0] is None


def test_the_same_island_in_a_zoned_kitchen_is_asked_and_checked(house):
    # the other side of the shared test: a kitchen zone makes both tools act
    import capture_checklist as cc
    def go(d):
        island_in_dining(d)
        d["zones"][0].update(kind="kitchen")
    edit_yaml(house / "rooms/dining.yaml", go)
    assert [i for i in cc.build(house, "dining")["items"] if "aisle" in " ".join(i["targets"])]
    assert [f for f in run(house, "dining")["findings"] if f["rule"] == "KIT-01"]


def test_a_non_kitchen_fixture_facing_an_island_side_is_not_the_asked_pair(house):
    # the cabinet is assigned to another zone of the zoned kitchen; it faces the island's east side 37 in away, nearer
    # than the range at 40, but the kitchen rules (and the capture item) don't count it
    import capture_checklist as cc
    edit_yaml(house / KITCHEN, lambda d: (free_tall(d, 141, 51), fx(d, "kitchen-tall-free").update(zone="elsewhere")))
    ctx = cr.Ctx(cr.load_model(house)[1]["kitchen"], cr.load_model(house)[1], cr.load_rules(ENGINE_ROOT / "rules"), {}, {}, 1.0)
    assert cr.asked_pairs(ctx)["kitchen:island-east-aisle"]["id"] == "kitchen-range"
    east = next(i for i in cc.build(house, "kitchen")["items"] if "island-east-aisle" in " ".join(i["targets"]))
    assert "range" in east["what"]


# --------------------------------------------------------------------------- legend, and notes only near a line

def test_the_legend_is_in_the_text_output_and_the_capture_markdown(house):
    import capture_checklist as cc
    text = cr.to_text(cr.run(house, ["kitchen"]))
    assert "# Left and right mean as you face the wall from inside the room." in text.splitlines()
    md = cc.to_markdown(cc.build(house, "kitchen"))
    assert "Left and right mean as you face the wall from inside the room." in md


def test_an_off_pair_finding_within_an_inch_of_a_line_has_no_tape_note(house):
    # the range reads 41.5 (half an inch under the 42 line) and would take a tape note if it were the asked pair; the free
    # tall cabinet nearer the island is the asked pair, so the range's finding is not a tape question
    def go(d):
        free_tall(d, 141, 51)
        fx(d, "kitchen-range").update(depth=24.5)
    edit_yaml(house / KITCHEN, go)
    kit = {tuple(f["entities"]): f for f in hits(run(house), "KIT-01") if f["severity"] != "INFO"}
    rng = kit[("kitchen-range", "kitchen-island")]
    assert rng["severity"] == "WARN", rng
    assert "tape check" not in rng["detail"] and "near_line_in" not in rng["values"]
    edit_yaml(house / KITCHEN, lambda d: d["fixtures"].remove(fx(d, "kitchen-tall-free")))
    (alone,) = hits(run(house), "KIT-01")
    assert "tape check" in alone["detail"]                       # the same finding as the asked pair does get one


# --------------------------------------------------------------------------- KIT-05 to KIT-08, KIT-14, KIT-15 (landing areas)
# The east wall (w2) runs south to north and the north wall (w3) east to west, so on both walls a larger offset is the
# item's left as you face the wall. Everything is kept on those two walls, outside the sample's island-seating pocket.

TAPED = {"src": TAPE, "ref": "ev-tape-sample", "date": "2026-01-11", "conf": "H"}


def lf(name, kind, wall, offset, width, depth=24, height=36, **kw):
    return {"id": f"kitchen-{name}", "kind": kind, "wall": f"kitchen-{wall}", "offset": offset, "width": width,
            "depth": depth, "height": height, **kw}


def free(name, kind, x, y, width, depth, height=36, rotation=0, **kw):
    return {"id": f"kitchen-{name}", "kind": kind, "position": [x, y], "rotation": rotation, "width": width,
            "depth": depth, "height": height, **kw}


def lay(house, *fixtures, taped=False):
    def change(d):
        d["fixtures"] = [{**f, "prov": TAPED} if taped else f for f in fixtures]
        d["objects"] = []
    edit_yaml(house / KITCHEN, change)
    return run(house)


def lines(res, rule, severity=None):
    return [f["detail"] for f in hits(res, rule, severity)]


FRIDGE_R = {"door": {"type": "side-hinged-right", "swing_depth": 34}}       # latch on its left as you face it
FRIDGE_L = {"door": {"type": "side-hinged-left", "swing_depth": 34}}        # latch on its right


def test_sample_house_new_lines_are_the_shared_fridge_range_stretch_and_nothing_else():
    res = run(SAMPLE)
    (f,) = [h for h in res["findings"] if h["rule"] in ("KIT-05", "KIT-06", "KIT-07", "KIT-08", "KIT-14", "KIT-15")]
    assert f["severity"] == "WARN" and f["rule"] == "KIT-05"
    assert f["detail"] == ("The 18 in of counter between the fridge on wall W2 (the wall behind the range) and the range on wall W2 "
                           "is shared by both landing areas; it should be at least 27 in (the fridge's 15 in plus 12 in).")
    assert set(f["entities"]) == {"kitchen-fridge", "kitchen-range", "kitchen-base-e1"}
    assert f["values"]["shared_in"] == 18 and f["values"]["needs_in"] == 27 and f["source"].startswith("NKBA")


# ---- KIT-07, the sink

def sink_house(house, left, right, *extra, taped=False, sink_at=60):
    """A sink on the north wall with `left` in of counter to its left (west) and `right` to its right (east)."""
    fx = [lf("sink", "sink", "w3", sink_at, 36)]
    if left:
        fx.append(lf("cl", "base-cabinet", "w3", sink_at + 36, left))
    if right:
        fx.append(lf("cr", "base-cabinet", "w3", sink_at - right, right))
    return lay(house, *fx, *extra, taped=taped)


@pytest.mark.parametrize("left,right,ok", [(24, 18, True), (18, 24, True), (30, 30, True), (23, 18, False), (24, 17, False),
                                           (30, 0, False), (0, 0, False), (17, 17, False)])
def test_kit07_needs_24_on_one_side_and_18_on_the_other(house, left, right, ok):
    res = sink_house(house, left, right)
    assert bool(hits(res, "KIT-07", "WARN")) is (not ok)
    assert not hits(res, "KIT-07", "ERROR") and not hits(res, "KIT-07", "SKIP")


def test_kit07_warn_text_names_both_sides_and_the_pieces_used(house):
    res = sink_house(house, 30, 10)
    (f,) = hits(res, "KIT-07", "WARN")
    assert f["detail"].startswith("The sink on wall W3")
    assert "has 10 in of counter on its right and 30 in on its left; a sink needs 24 in on one side and 18 in on the other." in f["detail"]
    assert f["entities"][0] == "kitchen-sink" and set(f["entities"]) == {"kitchen-sink", "kitchen-cl", "kitchen-cr"}
    assert f["values"]["left_in"] == 30 and f["values"]["right_in"] == 10 and f["values"]["needs_one_side_in"] == 24
    assert f["source"].startswith("NKBA") and "5th edition errata" in f["source"]


def test_kit07_says_when_a_side_runs_round_the_corner(house):
    # sink 40-76 on the north wall; 16 in of counter east of it, then the east counter (front line 24 in out) adds 2 in
    res = lay(house, lf("sink", "sink", "w3", 40, 36), lf("c1", "base-cabinet", "w3", 24, 16), lf("c2", "base-cabinet", "w3", 76, 10),
              lf("b", "base-cabinet", "w2", 118, 26))
    (f,) = hits(res, "KIT-07", "WARN")
    assert "has 10 in of counter on its left and 18 in on its right (counting round the corner)" in f["detail"]
    assert f["values"]["right_in"] == 18


def test_kit07_tolerance_note_within_one_inch_unless_taped(house):
    res = sink_house(house, 23.5, 20)
    (f,) = hits(res, "KIT-07", "WARN")
    assert "within 1 in of the 24 in line" in f["detail"] and "tape check" in f["detail"] and f["values"]["near_line_in"] == 24
    assert f["values"]["confidence"] == "M"
    res = sink_house(house, 22, 20)
    assert "tape check" not in hits(res, "KIT-07", "WARN")[0]["detail"]
    res = sink_house(house, 23.5, 20, taped=True)
    (f,) = hits(res, "KIT-07", "WARN")
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H" and "near_line_in" not in f["values"]


def test_kit07_a_taped_sink_with_scanned_counters_still_gets_the_note(house):
    fx = [lf("sink", "sink", "w3", 60, 36, prov=TAPED), lf("cl", "base-cabinet", "w3", 96, 23.5), lf("cr", "base-cabinet", "w3", 40, 20)]
    res = lay(house, *fx)
    assert "tape check" in hits(res, "KIT-07", "WARN")[0]["detail"]        # the lowest confidence of the item and the pieces


def test_a_kitchen_with_no_sink_gets_one_skip_that_also_covers_the_prep_area(house):
    res = lay(house, lf("c", "base-cabinet", "w3", 0, 60))
    (f,) = hits(res, "KIT-07")
    assert f["severity"] == "SKIP" and f["values"] == {"rules": ["KIT-07", "KIT-08", "KIT-09", "KIT-10"]} and f["entities"] == []
    assert f["detail"] == ("No sink is recorded in the kitchen (the scan didn't find one), so the sink landing area (KIT-07), the prep "
                           "area (KIT-08), the dishwasher's distance to the sink (KIT-09) and the work triangle (KIT-10) weren't "
                           "checked.")
    assert not hits(res, "KIT-08") and not hits(res, "KIT-09") and not hits(res, "KIT-10")


def test_kit07_a_sink_set_into_a_long_counter_has_counter_on_both_sides(house):
    res = lay(house, lf("c", "counter", "w3", 0, 120), lf("sink", "sink", "w3", 40, 36))
    assert not hits(res, "KIT-07") and not hits(res, "KIT-08")


def test_kit07_a_sink_in_an_island_uses_the_island_ends(house):
    res = lay(house, free("isl", "island", 84, 72, 80, 36), free("sink", "sink", 66, 72, 30, 22))
    (f,) = hits(res, "KIT-07", "WARN")
    assert f["detail"] == ("The sink has 7 in of counter at its west end and 43 in at its east end; a sink needs 24 in on one side and "
                           "18 in on the other.")
    assert f["entities"] == ["kitchen-sink", "kitchen-isl"] and set(f["values"]) >= {"west_end_in", "east_end_in"}
    res = lay(house, free("isl", "island", 84, 72, 120, 36), free("sink", "sink", 84, 72, 30, 22))
    assert not hits(res, "KIT-07")


# ---- KIT-06, the cooking surface

@pytest.mark.parametrize("left,right,ok", [(15, 12, True), (12, 15, True), (30, 30, True), (14.5, 12, False), (15, 11.5, False),
                                           (30, 0, False), (11, 11, False)])
def test_kit06_needs_15_on_one_side_and_12_on_the_other(house, left, right, ok):
    fx = [lf("r", "range", "w3", 60, 30)]
    if left:
        fx.append(lf("cl", "base-cabinet", "w3", 90, left))
    if right:
        fx.append(lf("cr", "base-cabinet", "w3", 60 - right, right))
    res = lay(house, *fx)
    assert bool(hits(res, "KIT-06", "WARN")) is (not ok)


def test_kit06_warn_text(house):
    res = lay(house, lf("r", "range", "w3", 60, 30), lf("cl", "base-cabinet", "w3", 90, 30), lf("cr", "base-cabinet", "w3", 50, 10))
    (f,) = hits(res, "KIT-06", "WARN")
    assert f["detail"] == ("The range on wall W3 has 10 in of counter on its right and 30 in on its left; a cooking surface needs "
                           "12 in on one side and 15 in on the other.")


def test_kit06_a_cooktop_set_into_a_counter_is_cut_out_of_it(house):
    res = lay(house, lf("c", "counter", "w3", 0, 90), lf("ct", "cooktop", "w3", 30, 30, depth=22))
    assert not hits(res, "KIT-06")
    res = lay(house, lf("c", "counter", "w3", 0, 50), lf("ct", "cooktop", "w3", 30, 30, depth=22))
    assert "has no counter on its left and 30 in on its right; a cooking surface" in lines(res, "KIT-06", "WARN")[0]


@pytest.mark.parametrize("depth,y,warns", [(21, 72, False), (30, 75, True), (24, 75, True), (20, 75, True), (18, 75, False)])
def test_kit06_a_cooktop_in_an_island_needs_9_in_behind_it(house, depth, y, warns):
    # island y 57..93 (36 deep). With no front recorded the better direction counts: (21 deep at y 72) has 10.5 in on
    # one side and 4.5 on the other (passes); centred cooktops have (36 - depth) / 2 on both
    res = lay(house, free("isl", "island", 84, 75, 100, 36), free("ct", "cooktop", 84, y, 30, depth))
    got = hits(res, "KIT-06", "WARN")
    assert bool(got) is warns
    if warns:
        assert "of countertop behind it in the island; a cooking surface in an island or peninsula needs 9 in behind it" in got[0]["detail"]
        assert got[0]["values"]["needs_behind_in"] == 9 and "kitchen-isl" in got[0]["entities"]


OWNER_KIND = "owner"           # who recorded which way a freestanding appliance faces
OWNER = {"src": OWNER_KIND, "date": "2026-01-11", "conf": "H"}


def test_kit06_behind_is_judged_on_the_better_direction_unless_the_owner_recorded_the_front(house):
    # island y 57..93; the cooktop y 69.5..90.5 has 12.5 in on its south side and 2.5 in on its north side
    isl = free("isl", "island", 84, 75, 100, 36)
    assert not [h for h in hits(lay(house, isl, free("ct", "cooktop", 84, 80, 30, 21)), "KIT-06") if "behind" in h["detail"]]
    # rotation 0 faces plan south, so the back edge is the north one: 2.5 in behind it
    res = lay(house, isl, free("ct", "cooktop", 84, 80, 30, 21, prov=OWNER))
    (f,) = [h for h in hits(res, "KIT-06", "WARN") if "behind" in h["detail"]]
    assert "has 2.5 in of countertop behind it" in f["detail"] and "within 1 in of the 9 in line" not in f["detail"]
    res = lay(house, isl, free("ct", "cooktop", 84, 80, 30, 21, rotation=180, prov=OWNER))       # faces north: 12.5 in behind
    assert not [h for h in hits(res, "KIT-06") if "behind" in h["detail"]]


def test_kit06_the_behind_rule_only_applies_when_the_tops_are_level(house):
    res = lay(house, free("isl", "island", 84, 75, 100, 36, height=42), free("ct", "cooktop", 84, 75, 30, 30))
    assert not [h for h in hits(res, "KIT-06") if "behind" in h["detail"]]


def test_a_range_standing_in_an_island_is_checked_like_a_cooktop(house):
    res = lay(house, free("isl", "island", 84, 75, 100, 36), free("r", "range", 84, 75, 30, 30))
    assert [h for h in hits(res, "KIT-06", "WARN") if "behind" in h["detail"]]


# ---- KIT-05, the refrigerator

def fridge_house(house, door, latch_side_counter, other_side_counter, extra=(), taped=False, fridge_at=60):
    """A fridge on the east wall; counter lengths on its left (north, larger offsets) and right (south)."""
    fx = [lf("fr", "refrigerator", "w2", fridge_at, 36, depth=30, height=70, **door)]
    if latch_side_counter:
        fx.append(lf("cl", "base-cabinet", "w2", fridge_at + 36, latch_side_counter))
    if other_side_counter:
        fx.append(lf("cr", "base-cabinet", "w2", fridge_at - other_side_counter, other_side_counter))
    return lay(house, *fx, *extra, taped=taped)


def test_kit05_latch_side_hinged_right_means_the_latch_is_on_the_left(house):
    assert not hits(fridge_house(house, FRIDGE_R, 15, 0), "KIT-05")
    (f,) = hits(fridge_house(house, FRIDGE_R, 0, 40), "KIT-05", "WARN")
    assert f["detail"] == ("The latch side of the fridge on wall W2 (its left side) has no counter and no counter within 48 in "
                           "across has 15 in; a fridge needs 15 in on its latch side or 15 in of counter within 48 in across.")
    assert f["values"]["latch_side"] == "left" and f["values"]["right_in"] == 40


def test_kit05_latch_side_hinged_left_means_the_latch_is_on_the_right(house):
    assert not hits(fridge_house(house, FRIDGE_L, 0, 15), "KIT-05")
    (f,) = hits(fridge_house(house, FRIDGE_L, 40, 0), "KIT-05", "WARN")
    assert f["values"]["latch_side"] == "right" and "(its right side)" in f["detail"]


def test_kit05_the_latch_side_matches_the_side_kit13_hinges_the_door_on():
    # door_region (KIT-13) puts a side-hinged-right door's hinge on the right of a person facing the appliance
    import check_rules as cr_
    house_, rooms = cr_.load_model(SAMPLE)
    ctx = cr_.Ctx(rooms["kitchen"], rooms, cr_.load_rules(ENGINE_ROOT / "rules"), house_, {}, 1.0)
    fridge = ctx.items["kitchen-fridge"]
    assert fridge["door"]["type"] == "side-hinged-right"
    edge = cr_.appliance_front(ctx, fridge)
    right = (-edge.n[1], edge.n[0])
    centre = ctx.shapes["kitchen-fridge"].centroid
    hinge = cr_.door_region(ctx, fridge, edge).exterior.coords[0]
    assert (hinge[0] - centre.x) * right[0] + (hinge[1] - centre.y) * right[1] > 0            # hinged on the right...
    counter = ctx.shapes["kitchen-base-e1"].centroid                                          # ...so the latch side is the left
    assert (counter.x - centre.x) * right[0] + (counter.y - centre.y) * right[1] < 0
    sides = cr_.runs_of(ctx).sides(fridge)
    assert sides["left"].length == 18 and sides["right"].length == 0 and cr_.LATCH_SIDE["side-hinged-right"] == "left"


@pytest.mark.parametrize("door", ["french", "drawer"])
def test_kit05_french_and_drawer_doors_pass_on_either_side(house, door):
    assert not hits(fridge_house(house, {"door": {"type": door, "swing_depth": 20}}, 0, 20), "KIT-05")
    assert not hits(fridge_house(house, {"door": {"type": door, "swing_depth": 20}}, 20, 0), "KIT-05")
    (f,) = hits(fridge_house(house, {"door": {"type": door, "swing_depth": 20}}, 10, 10), "KIT-05", "WARN")
    assert f"fridge with a {door} door needs 15 in on either side" in f["detail"]


def test_kit05_without_a_door_type_it_decides_when_the_answer_does_not_depend_on_it(house):
    assert not hits(fridge_house(house, {}, 20, 20), "KIT-05")                       # both sides: pass
    (w,) = hits(fridge_house(house, {}, 10, 10), "KIT-05", "WARN")                   # neither side: WARN
    assert "whichever side its handle is on it falls short of the 15 in a fridge needs" in w["detail"]
    (s,) = hits(fridge_house(house, {}, 20, 5), "KIT-05", "SKIP")                    # one side: can't tell
    assert s["detail"] == ("Which side of the fridge on wall W2 the handle is on isn't recorded (its door type), and only its left side "
                           "has 15 in of counter, so its landing area can't be judged.")
    assert s["values"] == {"missing": "door.type"}
    assert not hits(fridge_house(house, {}, 20, 5), "KIT-05", "WARN")


def test_kit05_counter_across_within_48_in_passes_a_fridge_with_no_counter_beside_it(house):
    # fridge x 138..168, y 60..96; the island's east face is 10 in away and faces it
    island = free("isl", "island", 98, 90, 60, 36)
    assert not hits(fridge_house(house, FRIDGE_R, 0, 0, extra=[island]), "KIT-05")
    far = free("isl", "island", 50, 90, 60, 36)                                     # 58 in away: out of reach
    (f,) = hits(fridge_house(house, FRIDGE_R, 0, 0, extra=[far]), "KIT-05", "WARN")
    assert "no counter within 48 in across has 15 in" in f["detail"]
    # the counter across must overlap the fridge's front by at least 6 in to face it: this one is beside it, not across
    beside = free("isl", "island", 98, 130, 60, 36)
    assert hits(fridge_house(house, FRIDGE_R, 0, 0, extra=[beside]), "KIT-05", "WARN")


def test_kit05_an_undercounter_fridge_with_counter_over_it_passes(house):
    fx = [lf("fr", "refrigerator", "w2", 60, 24, height=34, **FRIDGE_R), lf("slab", "counter", "w2", 50, 44, height=2, mount_height=34)]
    assert not hits(lay(house, *fx), "KIT-05")
    assert hits(lay(house, lf("fr", "refrigerator", "w2", 60, 24, height=34, **FRIDGE_R)), "KIT-05", "WARN")


def test_kit05_tolerance_note_and_taped(house):
    (f,) = hits(fridge_house(house, FRIDGE_R, 14.5, 0), "KIT-05", "WARN")
    assert "within 1 in of the 15 in line" in f["detail"]
    (f,) = hits(fridge_house(house, FRIDGE_R, 14.5, 0, taped=True), "KIT-05", "WARN")
    assert "tape check" not in f["detail"]
    (f,) = hits(fridge_house(house, FRIDGE_R, 13, 0), "KIT-05", "WARN")
    assert "tape check" not in f["detail"]


# ---- KIT-14, the oven

def oven_house(house, left, right, extra=(), height=70, mount=None, taped=False):
    oven = lf("ov", "wall-oven", "w2", 60, 30, height=height, **({"mount_height": mount} if mount else {}))
    fx = [oven]
    if left:
        fx.append(lf("cl", "base-cabinet", "w2", 90, left))
    if right:
        fx.append(lf("cr", "base-cabinet", "w2", 60 - right, right))
    return lay(house, *fx, *extra, taped=taped)


@pytest.mark.parametrize("left,right,ok", [(15, 0, True), (0, 15, True), (14, 14, False), (0, 0, False)])
def test_kit14_needs_15_next_to_the_oven_on_either_side(house, left, right, ok):
    assert bool(hits(oven_house(house, left, right), "KIT-14", "WARN")) is (not ok)


def test_kit14_warn_text_and_the_range_oven_is_left_to_kit06(house):
    (f,) = hits(oven_house(house, 10, 5), "KIT-14", "WARN")
    assert f["detail"] == ("The wall oven on wall W2 (next to the wall with the window) has 5 in of counter on its right and 10 in on its left, "
                           "no counter above it, and no counter within 48 in across has 15 in; an oven needs 15 in next to it, above it, "
                           "or across within 48 in.")
    res = lay(house, lf("r", "range", "w2", 60, 30))
    assert not hits(res, "KIT-14")
    notes = next(r for r in yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())["rules"] if r["id"] == "KIT-06")["notes"]
    assert "A range's oven is covered here, not by KIT-14" in " ".join(notes.split())


def test_kit14_counter_above_an_undercounter_oven_passes(house):
    slab = lf("slab", "counter", "w2", 50, 50, height=2, mount_height=34)
    assert not hits(oven_house(house, 0, 0, extra=[slab], height=34), "KIT-14")
    assert hits(oven_house(house, 0, 0, height=34), "KIT-14", "WARN")
    assert hits(oven_house(house, 0, 0, extra=[slab], height=70), "KIT-14", "WARN")       # a tall oven has nothing over it


def test_kit14_counter_across_passes_and_far_counter_does_not(house):
    assert not hits(oven_house(house, 0, 0, extra=[free("isl", "island", 98, 75, 60, 36)]), "KIT-14")
    assert hits(oven_house(house, 0, 0, extra=[free("isl", "island", 50, 75, 60, 36)]), "KIT-14", "WARN")


def test_kit14_tolerance_note_and_taped(house):
    assert "within 1 in of the 15 in line" in hits(oven_house(house, 14.2, 0), "KIT-14", "WARN")[0]["detail"]
    assert "tape check" not in hits(oven_house(house, 14.2, 0, taped=True), "KIT-14", "WARN")[0]["detail"]


# ---- KIT-15, the microwave

def micro_house(house, door, north, south, extra=(), mount=54, taped=False):
    """A microwave hung over a range on the east wall (y 60..90); counter north (left) and south (right) of the range."""
    mw = lf("mw", "microwave", "w2", 60, 30, depth=16, height=16, **({"mount_height": mount} if mount is not None else {}), **door)
    fx = [lf("r", "range", "w2", 60, 30, **{"door": {"type": "drop-down", "swing_depth": 20}}), mw]
    if north:
        fx.append(lf("cn", "base-cabinet", "w2", 90, north))
    if south:
        fx.append(lf("cs", "base-cabinet", "w2", 60 - south, south))
    return lay(house, *fx, *extra, taped=taped)


MW_R = {"door": {"type": "side-hinged-right", "swing_depth": 18}}      # handle on its left (north)
MW_L = {"door": {"type": "side-hinged-left", "swing_depth": 18}}       # handle on its right (south)


def test_kit15_hung_over_a_range_needs_counter_on_its_handle_side(house):
    assert not hits(micro_house(house, MW_R, 15, 0), "KIT-15")
    (f,) = hits(micro_house(house, MW_R, 0, 40), "KIT-15", "WARN")                  # counter only on the hinge side
    assert "no counter above or below it and no counter beside its handle side (its left side)" in f["detail"]
    assert not hits(micro_house(house, MW_L, 0, 15), "KIT-15")
    assert hits(micro_house(house, MW_L, 40, 0), "KIT-15", "WARN")


def test_kit15_a_drawer_or_drop_down_microwave_counts_counter_above_below_or_beside_on_either_side(house):
    door = {"door": {"type": "drawer", "swing_depth": 10}}
    assert not hits(micro_house(house, door, 40, 0), "KIT-15") and not hits(micro_house(house, door, 0, 40), "KIT-15")
    (f,) = hits(micro_house(house, door, 10, 10), "KIT-15", "WARN")
    assert "with a drawer door a microwave needs 15 in above it, below it, or beside it on either side" in f["detail"]
    over_counter = [lf("cb", "base-cabinet", "w2", 120, 30)]
    mw = lf("mw", "microwave", "w2", 120, 30, depth=16, height=16, mount_height=54, **door)
    assert not hits(lay(house, *over_counter, mw), "KIT-15")                         # counter below a hung microwave: 30 in


def test_kit15_a_microwave_at_counter_height_with_counter_over_it_passes(house):
    mw = lf("mw", "microwave", "w2", 60, 24, depth=16, height=14, mount_height=0, **MW_R)
    slab = lf("slab", "counter", "w2", 50, 44, height=2, mount_height=34)
    assert not hits(lay(house, mw, slab), "KIT-15")
    assert hits(lay(house, mw), "KIT-15", "WARN")


def test_kit15_no_mount_height_is_a_skip_and_no_door_type_decides_when_it_can(house):
    (s,) = hits(micro_house(house, MW_R, 30, 30, mount=None), "KIT-15", "SKIP")
    assert "has no mounting height recorded" in s["detail"] and s["values"] == {"missing": "mount_height"}
    assert not hits(micro_house(house, {}, 20, 20), "KIT-15")
    assert hits(micro_house(house, {}, 10, 10), "KIT-15", "WARN")
    (s,) = hits(micro_house(house, {}, 20, 0), "KIT-15", "SKIP")
    assert "Which side of the microwave on wall W2" in s["detail"] and "only its left side has 15 in" in s["detail"]


def test_kit15_tolerance_note_and_taped(house):
    assert "within 1 in of the 15 in line" in hits(micro_house(house, MW_R, 14.5, 0), "KIT-15", "WARN")[0]["detail"]
    assert "tape check" not in hits(micro_house(house, MW_R, 14.5, 0, taped=True), "KIT-15", "WARN")[0]["detail"]


# ---- combining landing areas

@pytest.mark.parametrize("shared,warns", [(29, True), (29.9, True), (30, False), (45, False)])
def test_a_stretch_two_items_share_must_be_the_larger_need_plus_12(house, shared, warns):
    # the fridge (latch on its left) needs 15 on the stretch; the sink needs 18 there (30 on its other side meets the 24)
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, shared),
          lf("sink", "sink", "w2", 42 + shared, 36), lf("c2", "base-cabinet", "w2", 78 + shared, 30)]
    res = lay(house, *fx)
    got = [h for h in hits(res, "KIT-05") + hits(res, "KIT-07") if "shared by both" in h["detail"]]
    assert bool(got) is warns
    assert not [h for h in res["findings"] if h["rule"] in ("KIT-05", "KIT-07") and "shared by both" not in h["detail"]]      # each passes alone
    if warns:
        (f,) = got
        assert f["rule"] == "KIT-07"                                              # the larger need (18) names the rule
        assert f"it should be at least 30 in (the sink's 18 in plus 12 in)" in f["detail"]
        assert set(f["entities"]) == {"kitchen-sink", "kitchen-fr", "kitchen-c1"} and f["values"]["other_rule"] == "KIT-05"


def test_the_need_on_a_long_side_is_the_larger_value_when_the_other_side_is_short(house):
    # the sink's shared side is its 24 in side (its other side has only 18), so the stretch needs 24 + 12 = 36, not 30
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, 30),
          lf("sink", "sink", "w2", 72, 36), lf("c2", "base-cabinet", "w2", 108, 18)]
    (f,) = [h for h in lay(house, *fx)["findings"] if "shared by both" in h["detail"]]
    assert f["rule"] == "KIT-07" and "should be at least 36 in (the sink's 24 in plus 12 in)" in f["detail"]


def test_an_item_that_passes_by_counter_across_does_not_need_the_shared_stretch(house):
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, 18),
          lf("r", "range", "w2", 60, 30), lf("c2", "base-cabinet", "w2", 90, 30)]
    assert [h for h in lay(house, *fx)["findings"] if "shared by both" in h["detail"]]
    island = free("isl", "island", 98, 24, 60, 36)                                         # faces the fridge, 10 in away
    res = lay(house, *fx, island)
    assert not [h for h in res["findings"] if "shared by both" in h["detail"]] and not hits(res, "KIT-05")


def test_a_microwave_that_passes_by_counter_below_does_not_need_its_handle_side_stretch(house):
    # the hung microwave (handle on its left) has counter under it, so it needs nothing beside it; the 20 in of counter
    # between it and the fridge (latch on its right, which has 60 in on that side) is not a shared need
    fx = [lf("c1", "base-cabinet", "w2", 10, 60), lf("mw", "microwave", "w2", 30, 20, depth=16, height=16, mount_height=54, **MW_R),
          lf("fr", "refrigerator", "w2", 70, 36, depth=30, height=70, **FRIDGE_L)]
    res = lay(house, *fx)
    assert not [h for h in res["findings"] if "shared by both" in h["detail"]]
    assert not hits(res, "KIT-15") and not hits(res, "KIT-05")
    # with the counter only beside it (a countertop-height microwave has none below), the 20 in is shared and too short
    fx = [lf("c1", "base-cabinet", "w2", 10, 10), lf("c2", "base-cabinet", "w2", 50, 20),
          lf("mw", "microwave", "w2", 20, 30, depth=16, height=16, mount_height=54, **MW_R),
          lf("fr", "refrigerator", "w2", 70, 36, depth=30, height=70, **FRIDGE_L)]
    res = lay(house, *fx)
    (f,) = [h for h in res["findings"] if "shared by both" in h["detail"]]
    assert f["rule"] == "KIT-05" and "The 20 in of counter between the fridge" in f["detail"] and not hits(res, "KIT-15")


def test_equal_needs_name_the_lower_rule_id_and_the_shared_stretch_has_both_items_as_entities(house):
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, 18),
          lf("ov", "wall-oven", "w2", 60, 30, height=70)]
    res = lay(house, *fx)
    (f,) = [h for h in res["findings"] if "shared by both" in h["detail"]]
    assert f["rule"] == "KIT-05" and "(the fridge's 15 in plus 12 in)" in f["detail"] and {"kitchen-fr", "kitchen-ov"} <= set(f["entities"])
    assert not hits(res, "KIT-14")


def test_an_item_that_is_satisfied_without_the_shared_side_does_not_make_it_a_shared_need(house):
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, 18),
          lf("ov", "wall-oven", "w2", 60, 30, height=70), lf("c2", "base-cabinet", "w2", 90, 20)]
    res = lay(house, *fx)
    assert not [h for h in res["findings"] if "shared by both" in h["detail"]]


def test_an_item_that_warns_alone_is_not_also_reported_as_part_of_a_shared_stretch(house):
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, 10),
          lf("r", "range", "w2", 52, 30), lf("c2", "base-cabinet", "w2", 82, 30)]
    res = lay(house, *fx)
    assert len(hits(res, "KIT-05", "WARN")) == 1 and "latch side" in hits(res, "KIT-05", "WARN")[0]["detail"]
    assert not [h for h in res["findings"] if "shared by both" in h["detail"]]


def test_combined_stretch_tolerance_note(house):
    fx = [lf("fr", "refrigerator", "w2", 6, 36, depth=30, height=70, **FRIDGE_R), lf("c1", "base-cabinet", "w2", 42, 29.5),
          lf("sink", "sink", "w2", 71.5, 36), lf("c2", "base-cabinet", "w2", 107.5, 30)]
    (f,) = [h for h in lay(house, *fx)["findings"] if "shared by both" in h["detail"]]
    assert "within 1 in of the 30 in line" in f["detail"]


# ---- KIT-08, the prep area

def prep_house(house, left_pieces, right_pieces=()):
    """A sink on the north wall, then counter pieces (width, depth) outward on each side."""
    fx = [lf("sink", "sink", "w3", 60, 36)]
    pos = 96
    for i, (w, d) in enumerate(left_pieces):
        fx.append(lf(f"l{i}", "base-cabinet", "w3", pos, w, depth=d))
        pos += w
    pos = 60
    for i, (w, d) in enumerate(right_pieces):
        pos -= w
        fx.append(lf(f"r{i}", "base-cabinet", "w3", pos, w, depth=d))
    return lay(house, *fx)


def test_kit08_passes_with_36_in_of_counter_24_in_deep_on_either_side(house):
    assert not hits(prep_house(house, [(36, 24)]), "KIT-08")
    assert not hits(prep_house(house, [(10, 24)], [(20, 24), (16, 24)]), "KIT-08")
    assert not hits(prep_house(house, [(18, 24), (18, 24)]), "KIT-08")                       # two pieces make a continuous 36


def test_kit08_warns_when_short_or_too_shallow_and_names_the_better_side(house):
    (f,) = hits(prep_house(house, [(30, 24)], [(20, 24)]), "KIT-08", "WARN")
    assert f["detail"] == ("The best prep area next to the sink on wall W3 is on its left: 30 in of counter running straight, 24 in deep "
                           "at its shallowest; a prep area needs 36 in of it, 24 in deep.")
    assert f["values"]["side"] == "left" and f["values"]["length_in"] == 30 and f["source"].startswith("NKBA")
    (f,) = hits(prep_house(house, [(20, 24), (30, 20)]), "KIT-08", "WARN")                     # long enough, but a 20 in deep piece
    assert "36 in" in f["detail"] and "20 in deep at its shallowest" in f["detail"]
    (f,) = hits(prep_house(house, []), "KIT-08", "WARN")
    assert f["detail"].startswith("There's no counter beside the sink on wall W3 to prep on")


def test_kit08_a_deep_piece_beyond_the_first_36_in_does_not_count_against_it(house):
    assert not hits(prep_house(house, [(36, 24), (20, 18)]), "KIT-08")
    assert hits(prep_house(house, [(20, 18), (36, 24)]), "KIT-08", "WARN")


def test_kit08_counter_round_a_corner_does_not_count_toward_the_prep_area(house):
    # the corner piece's 24 in along the north wall is straight counter, the east counter beyond it is not
    fx = [lf("sink", "sink", "w3", 28, 36), lf("c1", "base-cabinet", "w3", 24, 4), lf("c2", "base-cabinet", "w3", 64, 30),
          lf("b", "base-cabinet", "w2", 70, 74)]
    res = lay(house, *fx)
    assert not hits(res, "KIT-07")                                                            # 4 + 24 + 50 round the corner: a landing
    (f,) = hits(res, "KIT-08", "WARN")
    assert f["values"]["length_in"] == 30


def test_kit08_tolerance_note_on_length_and_depth(house):
    assert "within 1 in of the 36 in line" in hits(prep_house(house, [(35.5, 24)]), "KIT-08", "WARN")[0]["detail"]
    (f,) = hits(prep_house(house, [(40, 23.5)]), "KIT-08", "WARN")
    assert "within 1 in of the 24 in line" in f["detail"]
    assert "tape check" not in hits(prep_house(house, [(33, 24)]), "KIT-08", "WARN")[0]["detail"]


# ---- the checker as a whole

def test_landing_rules_never_give_an_error(house):
    res = lay(house, lf("sink", "sink", "w3", 60, 36), lf("r", "range", "w3", 100, 30), lf("fr", "refrigerator", "w2", 10, 36, depth=30, height=70))
    assert not [h for h in res["findings"] if h["severity"] == "ERROR" and h["rule"] in ("KIT-05", "KIT-06", "KIT-07", "KIT-08", "KIT-14", "KIT-15")]
    assert hits(res, "KIT-06", "WARN") and hits(res, "KIT-07", "WARN") and hits(res, "KIT-05", "WARN")


def test_landing_rules_run_with_only_some_of_the_rule_values_in_the_rules_folder(house, tmp_path):
    rules = tmp_path / "rules"
    rules.mkdir()
    data = yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())
    data["rules"] = [r for r in data["rules"] if r["id"] in ("KIT-06",)]
    (rules / "kitchen.yaml").write_text(yaml.safe_dump(data))
    (rules / "general.yaml").write_text((ENGINE_ROOT / "rules/general.yaml").read_text())
    lay(house, lf("r", "range", "w3", 60, 30))
    res = run(house, rules_dir=rules)
    assert hits(res, "KIT-06", "WARN") and not hits(res, "KIT-07") and "KIT-07" not in res["summary"]["rules_checked"]


def test_landing_lines_name_things_without_ids_and_say_left_and_right_once(house, capsys):
    lay(house, lf("sink", "sink", "w3", 60, 36), lf("cl", "base-cabinet", "w3", 96, 30), lf("fr", "refrigerator", "w2", 10, 36, depth=30, height=70))
    assert cr.main([str(house), "--room", "kitchen"]) == 0
    out = capsys.readouterr().out
    assert "kitchen-" not in out.replace("# room: kitchen", "").replace("# kitchen:", "") and out.count(cr.LEGEND) == 1


# --------------------------------------------------------------------------- KIT-09 to KIT-12
# The kitchen is 168 x 144 in: the north wall (w3) runs east to west from x = 168, the east wall (w2) south to north from
# y = 0, the south wall (w1) west to east. Items on w3 stand at y = 144 - depth, on w2 at x = 168 - depth.

DW_DOOR = {"type": "drop-down", "swing_depth": 27}


def dwf(off, name="dw", **kw):
    return lf(name, "dishwasher", "w3", off, 24, **{"height": 34.5, "door": DW_DOOR, **kw})


def rules_with(tmp_path, rule_id, **changes):
    """A copy of the rules folder with some values of one rule changed."""
    rules = tmp_path / "rules"
    rules.mkdir(exist_ok=True)
    data = yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())
    next(r for r in data["rules"] if r["id"] == rule_id).update(changes)
    (rules / "kitchen.yaml").write_text(yaml.safe_dump(data))
    (rules / "general.yaml").write_text((ENGINE_ROOT / "rules/general.yaml").read_text())
    return rules


# ---- KIT-09, the dishwasher's distance to the sink

@pytest.mark.parametrize("gap,ok", [(0, True), (12, True), (36, True), (36.1, False), (40, False)])
def test_kit09_the_dishwasher_must_be_within_36_in_of_the_sink_edge(house, gap, ok):
    res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96 + gap))
    assert bool(hits(res, "KIT-09", "WARN")) is (not ok)
    assert not hits(res, "KIT-09", "ERROR") and not hits(res, "KIT-09", "SKIP")


def test_kit09_warn_text_names_both_and_says_nearest_edges(house):
    res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(136))
    (f,) = hits(res, "KIT-09", "WARN")
    assert f["detail"] == ("The dishwasher on wall W3 (the wall behind the sink) is 40 in from the sink on wall W3 (nearest edges); "
                           "it should be within 36 in.")
    assert f["entities"] == ["kitchen-dw", "kitchen-sink"] and f["values"]["distance_in"] == 40 and f["values"]["max_in"] == 36
    assert f["source"].startswith("NKBA") and not hits(res, "KIT-09", "ERROR")


def test_kit09_a_dishwasher_or_sink_outside_the_kitchen_scope_is_not_checked(house):
    assert not hits(lay(house, lf("sink", "sink", "w3", 60, 36), dwf(136, zone="kitchen-eat")), "KIT-09")
    res = lay(house, lf("sink", "sink", "w3", 60, 36, zone="kitchen-eat"), dwf(136))
    assert not hits(res, "KIT-09") and hits(res, "KIT-07", "SKIP")


def test_kit09_either_side_of_the_sink_counts(house):
    res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(30))                     # 6 in to the sink's other side
    assert not hits(res, "KIT-09")
    res = lay(house, lf("sink", "sink", "w3", 100, 36), dwf(30))                    # 46 in
    assert hits(res, "KIT-09", "WARN")[0]["values"]["distance_in"] == 46


def test_kit09_tolerance_note_within_one_inch_unless_taped(house):
    (f,) = hits(lay(house, lf("sink", "sink", "w3", 60, 36), dwf(132.5)), "KIT-09", "WARN")      # 36.5 in
    assert "within 1 in of the 36 in line" in f["detail"] and "tape check" in f["detail"] and f["values"]["near_line_in"] == 36
    assert "tape check" not in hits(lay(house, lf("sink", "sink", "w3", 60, 36), dwf(138)), "KIT-09", "WARN")[0]["detail"]     # 42 in
    (f,) = hits(lay(house, lf("sink", "sink", "w3", 60, 36), dwf(132.5), taped=True), "KIT-09", "WARN")
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H" and "near_line_in" not in f["values"]


def test_kit09_the_nearest_sink_counts(house):
    res = lay(house, lf("s1", "sink", "w3", 0, 36), lf("s2", "sink", "w3", 130, 30), dwf(60))     # 24 from s1's edge, 40 from s2's
    assert not hits(res, "KIT-09")
    res = lay(house, lf("s1", "sink", "w3", 0, 30), lf("s2", "sink", "w3", 130, 30), dwf(60))     # 30 and 40... both within
    assert not hits(res, "KIT-09")
    res = lay(house, lf("s1", "sink", "w3", 0, 20), lf("s2", "sink", "w3", 140, 28), dwf(70))      # 50 and 46
    (f,) = hits(res, "KIT-09", "WARN")
    assert f["values"]["distance_in"] == 46 and "kitchen-s2" in f["entities"]


def test_kit09_round_a_corner_the_distance_is_along_the_front_faces_not_the_plan_distance(house):
    # w3: the corner counter (0-52), the dishwasher at 52-76; w2: a counter in the corner (108-144) and the sink (72-108).
    # Along the fronts: 52 - 24 (the east counter's front line) = 28, then 12 along the east wall to the sink: 40 in.
    # In plan the two are only 30.5 in apart, so a plan distance would pass it.
    res = lay(house, lf("cc", "base-cabinet", "w3", 0, 52), dwf(52), lf("ret", "base-cabinet", "w2", 108, 36),
              lf("sink", "sink", "w2", 72, 36))
    (f,) = hits(res, "KIT-09", "WARN")
    assert f["values"]["distance_in"] == 40 and "40 in from the sink" in f["detail"]
    res = lay(house, lf("cc", "base-cabinet", "w3", 0, 40), dwf(40), lf("ret", "base-cabinet", "w2", 108, 36),
              lf("sink", "sink", "w2", 72, 36))                                              # 16 + 12 = 28
    assert not [h for h in hits(res, "KIT-09", "WARN") if "distance_in" in h["values"]]


def test_kit09_the_plan_distance_is_used_from_an_island_sink_to_a_wall_dishwasher(house):
    # the sink (30 x 22) at x 51-81 and the island's y; the dishwasher on the north wall at x 84-108, y 120-144
    def at(island_y):
        return lay(house, free("isl", "island", 84, island_y, 80, 36), free("sink", "sink", 66, island_y, 30, 22), dwf(60))
    (f,) = hits(at(72), "KIT-09", "WARN")                       # dx 3, dy 120 - 83 = 37
    assert f["values"]["distance_in"] == pytest.approx(math.hypot(3, 37), abs=0.01)
    assert "from the sink (nearest edges)" in f["detail"] or "from the sink" in f["detail"]
    assert not hits(at(80), "KIT-09")                           # dy 29: 29.15 in


def test_kit09_no_sink_leaves_the_distance_to_the_one_kit07_skip_but_still_checks_standing_space(house):
    res = lay(house, dwf(30), lf("ret", "base-cabinet", "w2", 100, 44))
    assert hits(res, "KIT-07", "SKIP") and "KIT-09" in hits(res, "KIT-07", "SKIP")[0]["values"]["rules"]
    assert not hits(res, "KIT-09", "SKIP")
    assert len(hits(res, "KIT-09", "WARN")) == 1 and "standing space" in hits(res, "KIT-09", "WARN")[0]["detail"]


# ---- KIT-09, standing space

def corner_dw(house, dw_at, ret=(100, 44), *extra, **kw):
    """A dishwasher on the north wall `dw_at` in from the east corner with a counter round the corner on the east wall (its
    front line 24 in from that wall) and the sink next to the dishwasher's far side."""
    fx = [dwf(dw_at), lf("sink", "sink", "w3", dw_at + 24, 36), lf("ret", "base-cabinet", "w2", ret[0], ret[1]), *extra]
    return lay(house, *fx, **kw)


@pytest.mark.parametrize("dw_at,ok", [(45, True), (60, True), (44.9, False), (44, False), (39, False), (24, False)])
def test_kit09_needs_21_in_of_standing_space_to_a_counter_round_the_corner(house, dw_at, ok):
    res = corner_dw(house, dw_at)                                     # standing space = dw_at - 24
    assert bool(hits(res, "KIT-09", "WARN")) is (not ok)
    assert not hits(res, "KIT-09", "ERROR") and not hits(res, "KIT-09", "SKIP")


def test_kit09_standing_space_text_and_values(house):
    (f,) = hits(corner_dw(house, 39), "KIT-09", "WARN")
    assert f["detail"] == ("There's 15 in of standing space between the dishwasher on wall W3 (the wall behind the sink) and the base "
                           "cabinet on wall W2 (next to the wall behind the sink), round the corner; 21 in is the guideline.")
    assert f["entities"] == ["kitchen-dw", "kitchen-ret"] and f["source"].startswith("NKBA")
    assert f["values"]["standing_in"] == 15 and f["values"]["min_in"] == 21 and f["values"]["side"] == "right"


def test_kit09_tolerance_note_on_standing_space_unless_taped(house):
    (f,) = hits(corner_dw(house, 44.5), "KIT-09", "WARN")             # 20.5 in
    assert "within 1 in of the 21 in line" in f["detail"] and f["values"]["near_line_in"] == 21
    assert "tape check" not in hits(corner_dw(house, 40), "KIT-09", "WARN")[0]["detail"]
    (f,) = hits(corner_dw(house, 44.5, taped=True), "KIT-09", "WARN")
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H"


def test_kit09_a_return_run_that_stays_behind_the_front_line_is_not_at_a_right_angle(house):
    # a counter round the corner only reaches as far out from the north wall as it is long: up to the dishwasher's own front
    # line (24 in) and the 1 in tolerance beyond it, it stays behind the front line and nothing stands beside the door
    for length, warns in ((20, False), (24, False), (25, False), (26, True), (34, True)):
        assert bool(hits(corner_dw(house, 30, ret=(144 - length, length)), "KIT-09", "WARN")) is warns, length


def test_kit09_a_fixture_in_the_strip_beside_the_open_door_counts_and_one_outside_it_does_not(house):
    def pen(depth_from_wall):
        # a peninsula at right angles to the wall: x 118-142, y from `depth_from_wall` in out from the north wall for 40 in
        y_hi = 144 - depth_from_wall
        return free("pen", "peninsula", 130, y_hi - 20, 40, 24, rotation=90)
    base = [lf("sink", "sink", "w3", 84, 36), dwf(60)]
    (f,) = hits(lay(house, *base, pen(24)), "KIT-09", "WARN")             # 10 in east of the dishwasher's edge (x 108)
    assert f["values"]["standing_in"] == 10 and "peninsula" in f["detail"] and ", round the corner" not in f["detail"]
    assert not hits(lay(house, *base, pen(60)), "KIT-09", "WARN")        # starts 60 in out: beyond the 27 in the door swings
    short_swing = [lf("sink", "sink", "w3", 84, 36), dwf(60, door={"type": "drop-down", "swing_depth": 10})]
    assert not hits(lay(house, *short_swing, pen(36)), "KIT-09", "WARN")       # 36 in out is past 24 + 10 in
    assert hits(lay(house, *short_swing, pen(33)), "KIT-09", "WARN")
    assert hits(lay(house, *base, pen(36)), "KIT-09", "WARN")                  # but within the 27 in swing of the recorded door


def test_kit09_an_unrecorded_swing_depth_reaches_24_in(house):
    nodoor = lambda: lf("dw", "dishwasher", "w3", 60, 24, height=34.5)
    sink = lf("sink", "sink", "w3", 84, 36)
    peninsula = lambda out: free("pen", "peninsula", 130, 144 - out - 20, 40, 24, rotation=90)
    assert hits(lay(house, nodoor(), sink, peninsula(40)), "KIT-09", "WARN")        # y band 25-48 in out
    assert not hits(lay(house, nodoor(), sink, peninsula(49)), "KIT-09", "WARN")


def test_kit09_a_neighbour_in_line_with_the_dishwasher_is_never_at_a_right_angle_however_deep(house):
    for depth in (24, 25, 26, 30, 36):
        res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96), lf("nb", "base-cabinet", "w3", 120, 30, depth=depth))
        assert not hits(res, "KIT-09"), depth
    # a deeper fridge, touching the dishwasher, on either side
    for off in (120, 72):
        res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96), lf("fr", "refrigerator", "w3", off, 36, depth=30, height=70))
        assert not hits(res, "KIT-09"), off
    # the same fridge placed by position and rotation with a wrong wall tag: where it stands decides, not the tag (x 72-108 against
    # the north wall, 8 in deeper than the dishwasher beside it)
    for tag in ("kitchen-w4", "kitchen-w1", "kitchen-w2"):
        fridge = free("fr", "refrigerator", 90, 129, 36, 30, height=70, wall=tag)
        assert not hits(lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96), fridge), "KIT-09"), tag


def test_kit09_a_return_run_and_a_freestanding_peninsula_are_still_at_a_right_angle(house):
    # a counter on the east wall: the front of that return run is 8 in from the dishwasher's east side (x 168 - 44 - 24 = 100 .. 124)
    res = lay(house, lf("sink", "sink", "w3", 100, 30), dwf(44), lf("ret", "base-cabinet", "w2", 70, 44), lf("deep", "refrigerator", "w3", 68, 36, depth=36, height=70))
    got = {f["values"]["side"]: f["values"]["standing_in"] for f in hits(res, "KIT-09", "WARN")}
    assert got and all(v < 21 for v in got.values()) and "left" not in got            # the deep fridge on the far side is in the run
    # a return-run cabinet tagged to the dishwasher's own wall but standing against the east wall (long side along it) is the
    # return run, whatever its tag: its front line is 20 in from the dishwasher (x 100-124 against x 144)
    ret = free("ret2", "base-cabinet", 156, 122, 44, 24, rotation=90, wall="kitchen-w3")
    res = lay(house, lf("sink", "sink", "w3", 100, 30), dwf(44), ret)
    (f,) = hits(res, "KIT-09", "WARN")
    assert f["values"]["standing_in"] == pytest.approx(20) and ", round the corner" in f["detail"]
    # a peninsula whose end face is 8 in from the dishwasher's side (dishwasher x 48-72; peninsula x 80-100, y 80-120)
    res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96), free("pen", "peninsula", 90, 100, 20, 40))
    (f,) = hits(res, "KIT-09", "WARN")
    assert f["values"]["standing_in"] == pytest.approx(8) and f["entities"] == ["kitchen-dw", "kitchen-pen"]


def test_kit09_both_sides_are_reported_and_a_fixture_across_the_dishwasher_is_not_at_a_right_angle(house):
    # a counter round the corner on its right (as you face the wall), a 30 in deep fridge touching it on its left (in its own
    # run, so it doesn't count), the sink on the east wall within reach
    res = lay(house, dwf(40), lf("fr", "refrigerator", "w3", 64, 30, depth=30, height=70), lf("ret", "base-cabinet", "w2", 100, 44),
              lf("sink", "sink", "w2", 60, 36))
    got = {f["values"]["side"]: f["values"]["standing_in"] for f in hits(res, "KIT-09", "WARN")}
    assert got == {"right": 16}                                    # the deeper fridge on its left is in its own run, not at a right angle
    # an island that spans the dishwasher's width, 10 in out from its front line, is across from it (KIT-01's business)
    res = lay(house, lf("sink", "sink", "w3", 84, 36), dwf(60), free("isl", "island", 100, 100, 70, 20))
    assert not hits(res, "KIT-09")


def test_kit09_a_dishwasher_set_into_an_island_is_checked_for_distance_only(house):
    res = lay(house, free("isl", "island", 84, 72, 80, 36), free("dw", "dishwasher", 60, 72, 24, 24, height=34.5, door=DW_DOOR),
              free("sink", "sink", 100, 72, 30, 22))
    assert not hits(res, "KIT-09")


# ---- KIT-10, the work triangle

def tri(house, so=0, ro=66, fo=24, *extra, **kw):
    """Sink 36 in wide on the north wall `so` in from the east corner, a 30 in range on the north wall at `ro`, and the fridge
    (36 x 30) on the east wall `fo` in from the south end: centre-front points (168-so-18, 120), (168-ro-15, 120), (138, fo+18)."""
    return lay(house, lf("sink", "sink", "w3", so, 36), lf("range", "range", "w3", ro, 30, fuel="gas"),
               lf("fridge", "refrigerator", "w2", fo, 36, depth=30, height=70), *extra, **kw)


def the_legs(so, ro, fo):
    sink, rng, fridge = (150 - so, 120), (153 - ro, 120), (138, fo + 18)
    return math.dist(sink, rng), math.dist(rng, fridge), math.dist(fridge, sink)


def test_kit10_a_triangle_within_every_limit_gives_nothing(house):
    legs = the_legs(0, 66, 24)
    assert all(48 <= x <= 108 for x in legs) and sum(legs) <= 312
    assert not hits(tri(house), "KIT-10")


def test_kit10_a_short_leg_warns_in_feet_and_inches(house):
    (f,) = hits(tri(house, ro=43), "KIT-10", "WARN")                    # sink to range: 40 in
    assert f["detail"] == ("The leg of the work triangle from the sink on wall W3 (the wall behind the range) to the range on wall W3 is "
                           "40 in (3 ft 4 in), under the 4 ft minimum.")
    assert f["entities"] == ["kitchen-sink", "kitchen-range"] and f["values"]["leg_in"] == 40 and f["values"]["min_leg_in"] == 48
    assert f["values"]["sink_to_cooking_surface_in"] == 40 and f["source"].startswith("NKBA")
    assert f["values"]["total_in"] == pytest.approx(sum(the_legs(0, 43, 24)), abs=0.01)


@pytest.mark.parametrize("ro,ok", [(66, True), (54, True), (51, True), (50.5, False), (50, False)])
def test_kit10_each_leg_is_at_least_4_ft(house, ro, ok):
    legs = the_legs(0, ro, 24)                                       # the sink to range leg is ro - 3 in
    assert (legs[0] >= 48) is ok and all(x <= 108 for x in legs)
    assert bool(hits(tri(house, ro=ro), "KIT-10", "WARN")) is (not ok)


@pytest.mark.parametrize("ro,ok", [(111, True), (111.5, False), (140, False)])
def test_kit10_each_leg_is_at_most_9_ft(house, ro, ok):
    legs = the_legs(0, ro, 24)                                       # the sink to range leg is 153 - ro in the other direction: 150 - (153 - ro)
    assert (legs[0] <= 108) is ok
    pair = [h for h in hits(tri(house, ro=ro), "KIT-10", "WARN") if h["entities"][:2] == ["kitchen-sink", "kitchen-range"]]
    assert bool(pair) is (not ok) and (ok or "over the 9 ft maximum" in pair[0]["detail"])


def test_kit10_items_outside_the_kitchen_scope_are_not_used(house):
    res = lay(house, lf("sink", "sink", "w3", 0, 36, zone="kitchen-eat"), lf("range", "range", "w3", 66, 30),
              lf("fridge", "refrigerator", "w2", 24, 36, depth=30, height=70))
    assert [h["severity"] for h in hits(res, "KIT-10")] == [] and hits(res, "KIT-07", "SKIP")


def test_kit10_a_long_leg_warns_over_9_ft(house):
    (f,) = hits(tri(house, ro=81, fo=14), "KIT-10", "WARN")             # range (72, 120) to fridge (138, 32): 66, 88 -> 110 in
    assert f["detail"] == ("The leg of the work triangle from the range on wall W3 to the fridge on wall W2 is 110 in (9 ft 2 in), over "
                           "the 9 ft maximum.")
    assert f["values"]["leg_in"] == 110 and f["values"]["max_leg_in"] == 108 and f["entities"] == ["kitchen-range", "kitchen-fridge"]


def test_kit10_the_three_legs_together_are_at_most_26_ft(house, tmp_path):
    legs = the_legs(0, 66, 24)
    total = sum(legs)
    assert 233 < total < 236 and not hits(tri(house), "KIT-10")
    # this room is too small for three legs of 4 to 9 ft to pass 26 ft, so the limit is lowered under the total
    res = run(house, rules_dir=rules_with(tmp_path, "KIT-10", max_sum_in=200))
    (f,) = hits(res, "KIT-10", "WARN")
    assert f["detail"] == (f"The three legs of the work triangle add up to {total:.2f} in (about 19 ft {round(total - 228)} in), over the 16 ft 8 in "
                           f"maximum.")
    assert f["values"]["total_in"] == pytest.approx(total, abs=0.01) and f["values"]["max_sum_in"] == 200
    assert re.search(r"\(about 19 ft \d+ in\)", f["detail"]) and not re.search(r"ft \d+\.\d+ in", f["detail"])
    assert set(f["entities"]) == {"kitchen-sink", "kitchen-range", "kitchen-fridge"}
    assert not hits(run(house, rules_dir=rules_with(tmp_path, "KIT-10", max_sum_in=total + 0.5)), "KIT-10", "WARN")
    assert hits(run(house, rules_dir=rules_with(tmp_path, "KIT-10", max_sum_in=total - 0.5)), "KIT-10", "WARN")


def test_kit10_one_warn_per_broken_limit(house):
    res = tri(house, so=120, ro=10, fo=0)
    legs = the_legs(120, 10, 0)
    broken = [x < 48 or x > 108 for x in legs]
    assert sum(broken) >= 2
    assert len(hits(res, "KIT-10", "WARN")) == sum(broken) + (1 if sum(legs) > 312 else 0)


@pytest.mark.parametrize("through,warns", [(12, False), (12.5, True), (24, True), (6, False)])
def test_kit10_a_leg_through_an_island_or_peninsula_by_more_than_12_in_warns(house, through, warns):
    # the sink at (138, 120) and the fridge at (138, 18): a vertical leg that crosses an island `through` in deep
    kind = "island" if through != 24 else "peninsula"
    res = lay(house, lf("sink", "sink", "w3", 12, 36), lf("range", "range", "w3", 100, 30), lf("fridge", "refrigerator", "w2", 0, 36, depth=30, height=70),
              free("isl", kind, 138, 70, 36, through))
    cut = [h for h in hits(res, "KIT-10", "WARN") if "through_in" in h["values"]]
    assert bool(cut) is warns
    if warns:
        (f,) = cut
        assert f["values"]["through_in"] == pytest.approx(through) and f["values"]["max_through_in"] == 12
        assert f["detail"].startswith(f"The leg of the work triangle from the fridge on wall W2 to the sink on wall W3 (the wall behind the range) "
                                      f"cuts {through:g} in through the {kind}; no leg should cut through an island or peninsula by more than 12 in.")
        assert ("tape check" in f["detail"]) is (through == 12.5)
        assert f["entities"] == ["kitchen-fridge", "kitchen-isl", "kitchen-sink"]


def test_kit10_a_leg_that_misses_the_island_is_fine(house):
    island = free("isl", "island", 72, 60, 60, 36)                          # x 42-102, y 42-78; the legs run along the east side
    assert not [h for h in hits(tri(house, 0, 66, 24, island), "KIT-10", "WARN") if "through_in" in h["values"]]


def add_up(res):
    """The 'legs add up' WARN of a run with the sum limit lowered to 10 in, whatever else the layout breaks."""
    (f,) = [h for h in hits(res, "KIT-10", "WARN") if "add up" in h["detail"]]
    return f["values"]


def test_kit10_a_cooktop_set_into_an_island_is_placed_on_the_nearest_long_edge(house, tmp_path):
    rules = rules_with(tmp_path, "KIT-10", max_sum_in=10)
    isl = free("isl", "island", 84, 72, 80, 36)                                          # long edges at y = 54 and y = 90
    sink = lf("sink", "sink", "w3", 0, 36)
    fridge = lf("fridge", "refrigerator", "w2", 14, 36, depth=30, height=70)
    for y, edge_y in ((60, 54), (82, 90)):                                               # nearer the south edge, nearer the north edge
        lay(house, isl, free("ct", "cooktop", 90, y, 30, 21), sink, fridge)
        got = add_up(run(house, rules_dir=rules))
        assert got["sink_to_cooking_surface_in"] == pytest.approx(math.dist((150, 120), (90, edge_y)), abs=0.01)
        assert got["cooking_surface_to_refrigerator_in"] == pytest.approx(math.dist((90, edge_y), (138, 32)), abs=0.01)


def test_kit10_a_sink_set_into_an_island_starts_its_legs_on_the_island_edge(house, tmp_path):
    rules = rules_with(tmp_path, "KIT-10", max_sum_in=10)
    lay(house, free("isl", "island", 84, 72, 80, 36), free("sink", "sink", 66, 62, 30, 22), lf("range", "range", "w3", 0, 30),
        lf("fridge", "refrigerator", "w2", 14, 36, depth=30, height=70))
    got = add_up(run(house, rules_dir=rules))
    assert got["sink_to_cooking_surface_in"] == pytest.approx(math.dist((66, 54), (153, 120)), abs=0.01)
    assert got["refrigerator_to_sink_in"] == pytest.approx(math.dist((138, 32), (66, 54)), abs=0.01)


def test_kit10_with_several_of_a_kind_the_combination_with_the_smallest_total_is_used(house):
    near = lf("sink", "sink", "w3", 0, 36)
    far = lf("far-sink", "sink", "w3", 120, 36)                                           # centre (30, 120): over 108 in from the fridge
    base = [lf("range", "range", "w3", 66, 30, fuel="gas"), lf("fridge", "refrigerator", "w2", 24, 36, depth=30, height=70)]
    assert not hits(lay(house, far, near, *base), "KIT-10")                              # the near sink's triangle is fine
    res = lay(house, far, *base)
    assert hits(res, "KIT-10", "WARN") and all("kitchen-far-sink" in h["entities"] for h in hits(res, "KIT-10", "WARN") if "leg" in h["values"])
    # two ranges (a range and a cooktop): the nearer to the sink and fridge is used
    cooktop = free("ct", "cooktop", 20, 30, 30, 21)
    assert not hits(lay(house, near, cooktop, *base), "KIT-10")
    # two fridges
    other = lf("fridge2", "refrigerator", "w4", 20, 36, depth=30, height=70)
    assert not hits(lay(house, near, other, *base), "KIT-10")


def test_kit10_a_missing_refrigerator_or_cooking_surface_is_a_skip_naming_it(house):
    sink, rng, fridge = lf("sink", "sink", "w3", 0, 36), lf("range", "range", "w3", 66, 30), lf("fridge", "refrigerator", "w2", 24, 36, depth=30, height=70)
    (f,) = hits(lay(house, sink, rng), "KIT-10")
    assert f["severity"] == "SKIP" and f["detail"] == "No refrigerator is recorded, so the work triangle (KIT-10) wasn't checked."
    (f,) = hits(lay(house, sink, fridge), "KIT-10")
    assert f["detail"] == "No cooking surface (range or cooktop) is recorded, so the work triangle (KIT-10) wasn't checked."
    (f,) = hits(lay(house, sink), "KIT-10")
    assert f["detail"] == ("No cooking surface (range or cooktop) or refrigerator is recorded, so the work triangle (KIT-10) wasn't "
                           "checked.")
    assert not hits(lay(house, sink, rng, fridge), "KIT-10", "SKIP")


def test_kit10_a_freestanding_fridge_with_no_recorded_direction_is_a_skip(house):
    sink, rng = lf("sink", "sink", "w3", 0, 36), lf("range", "range", "w3", 66, 30)
    free_fridge = free("fridge", "refrigerator", 100, 60, 36, 30, height=70)
    (f,) = hits(lay(house, sink, rng, free_fridge), "KIT-10")
    assert f["severity"] == "SKIP" and "stands free with no recorded direction" in f["detail"] and f["entities"] == ["kitchen-fridge"]
    # the owner says which way it faces: it is placed (rotation 180 faces north, +y)
    owner = {**free_fridge, "rotation": 180, "prov": OWNER}
    assert not hits(lay(house, sink, rng, owner), "KIT-10", "SKIP")


def test_kit10_no_sink_is_the_one_kit07_skip_and_nothing_more_from_kit10(house):
    res = lay(house, lf("range", "range", "w3", 66, 30))
    assert not hits(res, "KIT-10") and hits(res, "KIT-07", "SKIP")


def test_kit10_tolerance_note_within_one_inch_unless_taped(house):
    # a 47.5 in leg: sink (150, 120) to a range centred at 102.5
    (f,) = hits(tri(house, ro=50.5), "KIT-10", "WARN")
    assert "47.5 in" in f["detail"] and "within 1 in of the 48 in line" in f["detail"] and f["values"]["near_line_in"] == 48
    (f,) = hits(tri(house, ro=50.5, taped=True), "KIT-10", "WARN")
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H"
    assert "tape check" not in hits(tri(house, ro=45), "KIT-10", "WARN")[0]["detail"]


def test_kit10_notes_say_legs_are_straight_lines_and_traffic_is_not_checked():
    notes = next(r for r in yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())["rules"] if r["id"] == "KIT-10")["notes"]
    assert "straight lines" in notes and "traffic guideline" in notes and "isn't checked" in notes


def test_kit10_property_legs_and_verdicts_match_a_separate_formula():
    rules = cr.load_rules(ENGINE_ROOT / "rules")
    house, rooms = cr.load_model(SAMPLE)
    base = rooms["kitchen"]
    rng = random.Random(1010)
    walls = {"w2": lambda o, w, d: (168 - d, o + w / 2), "w3": lambda o, w, d: (168 - (o + w / 2), 144 - d),
             "w4": lambda o, w, d: (d, 144 - (o + w / 2))}
    length = {"w2": 144, "w3": 168, "w4": 144}
    island = (50.0, 50.0, 110.0, 86.0)                                       # x0, y0, x1, y1 of the island put in some cases

    def inside(p, q, box_):
        """(length of the segment p-q through the interior of an axis-aligned box (Liang-Barsky clipping), 0 along an edge;
        how deep the middle of that part is)."""
        if (abs(p[1] - q[1]) < 1e-9 and p[1] in (box_[1], box_[3])) or (abs(p[0] - q[0]) < 1e-9 and p[0] in (box_[0], box_[2])):
            return 0.0, 0.0
        t0, t1 = 0.0, 1.0
        for lo, hi, a, b in ((box_[0], box_[2], p[0], q[0]), (box_[1], box_[3], p[1], q[1])):
            d = b - a
            if abs(d) < 1e-12:
                if not lo <= a <= hi:
                    return 0.0, 0.0
                continue
            u0, u1 = sorted(((lo - a) / d, (hi - a) / d))
            t0, t1 = max(t0, u0), min(t1, u1)
            if t0 >= t1:
                return 0.0, 0.0
        mid = ((p[0] + q[0]) / 2 + (t0 + t1 - 1) / 2 * (q[0] - p[0]), (p[1] + q[1]) / 2 + (t0 + t1 - 1) / 2 * (q[1] - p[1]))
        depth = min(mid[0] - box_[0], box_[2] - mid[0], mid[1] - box_[1], box_[3] - mid[1])
        return (t1 - t0) * math.dist(p, q), depth

    checked = 0
    for case in range(400):
        with_island = rng.random() < 0.5

        def make(kind, n):
            if with_island and kind in ("sink", "cooktop") and rng.random() < 0.4:       # set into the island: projected to its nearer long edge
                x, y = rng.choice([65, 72, 80, 88, 95]), rng.choice([58, 62, 74, 78])
                return free(f"{kind}-{n}", kind, x, y, 30, 22), (x, island[1] if y < 68 else island[3])
            wall = rng.choice(list(walls))
            width = {"sink": 36, "range": 30, "cooktop": 30, "refrigerator": 36}[kind]
            depth = {"sink": 24, "range": 26, "cooktop": 24, "refrigerator": 30}[kind]
            off = rng.randrange(0, length[wall] - width, 6)
            item = {"id": f"kitchen-{kind}-{n}", "kind": kind, "wall": f"kitchen-{wall}", "offset": off, "width": width, "depth": depth,
                    "height": 70 if kind == "refrigerator" else 36}
            return item, walls[wall](off, width, depth)
        kinds = ["sink"] * rng.choice([1, 1, 2]) + [rng.choice(["range", "cooktop"])] + ["refrigerator"] * rng.choice([1, 1, 2])
        made = [make(k, i) for i, k in enumerate(kinds)]
        fixtures = [m[0] for m in made]
        if with_island:
            fixtures.append(free("isl", "island", 80, 68, 60, 36))
        room = {**base, "fixtures": fixtures, "objects": [], "zones": [], "id": "kitchen"}
        ctx = cr.Ctx(room, {"kitchen": room}, rules, house, {}, 1.0)
        pts = {m[0]["id"]: m[1] for m in made}
        by = lambda kinds_: [m[0]["id"] for m in made if m[0]["kind"] in kinds_]
        best = None
        for s in by({"sink"}):
            for r in by({"range", "cooktop"}):
                for f in by({"refrigerator"}):
                    legs = [(s, r), (r, f), (f, s)]
                    total = sum(math.dist(pts[a], pts[b]) for a, b in legs)
                    if best is None or total < best[0] - 1e-9:
                        best = (total, legs, 1)
                    elif abs(total - best[0]) <= 1e-9:
                        best = (best[0], best[1], 2)
        total, legs, ties = best
        if ties > 1:
            continue
        lens = [math.dist(pts[a], pts[b]) for a, b in legs]
        cuts = [inside(pts[a], pts[b], island) if with_island else (0.0, 0.0) for a, b in legs]
        through = [c[0] for c in cuts]
        near = [0 < c[0] and c[1] < 1.0 for c in cuts] + [abs(x - 48) < 0.05 or abs(x - 108) < 0.05 for x in lens] + [abs(total - 312) < 0.05] + [abs(t - 12) < 0.05 for t in through]
        if any(near):
            continue
        expected = set()
        for (a, b), x, t in zip(legs, lens, through):
            if x < 48:
                expected.add(("min", frozenset((a, b))))
            if x > 108:
                expected.add(("max", frozenset((a, b))))
            if t > 12:
                expected.add(("through", frozenset((a, b))))
        if total > 312:
            expected.add(("sum", None))
        got = set()
        for f in cr.check_triangle(ctx):
            assert f.severity == "WARN" and f.rule == "KIT-10"
            kind = ("min" if "min_leg_in" in f.values else "max" if "max_leg_in" in f.values else
                    "through" if "through_in" in f.values else "sum")
            got.add((kind, None if kind == "sum" else frozenset(e for e in f.entities if e != "kitchen-isl")))
            assert f.values["total_in"] == pytest.approx(total, abs=0.02)
        assert got == expected, (case, kinds, legs)
        checked += 1
    assert checked > 250


# ---- KIT-11, tall towers

def tall(name, wall, off, width=24, **kw):
    return lf(name, "tall-cabinet", wall, off, width, **{"depth": 24, "height": 84, **kw})


def towers(house, *fx, **kw):
    return lay(house, *fx, **kw)


def test_kit11_a_tall_full_depth_unit_between_the_sink_and_the_range_warns(house):
    res = towers(house, lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70), lf("range", "range", "w3", 110, 30, depth=26))
    (f,) = hits(res, "KIT-11", "WARN")
    assert f["detail"] == ("The tall cabinet on wall W3 (the wall behind the range) stands between the sink on wall W3 and the range on wall W3; "
                           "a full-height, full-depth unit shouldn't separate two work centers.")
    assert f["entities"] == ["kitchen-t", "kitchen-range", "kitchen-sink"] and f["source"].startswith("NKBA")
    assert f["values"]["top_in"] == 84 and f["values"]["depth_in"] == 24 and not hits(res, "KIT-11", "ERROR")


def test_kit11_it_is_between_only_when_it_stands_strictly_between(house):
    sink, rng = lf("sink", "sink", "w3", 20, 36), lf("range", "range", "w3", 110, 30, depth=26)           # the sink ends at 56, the range starts at 110
    for off, warns in ((56, True), (80, True), (102, True), (103, True), (104, True), (105, True), (106, False), (50, False), (52, False),
                        (10, False), (140, False)):         # by its centre: 8 in wide, so 106 puts the centre at the range's edge
        assert bool(hits(towers(house, sink, rng, tall("t", "w3", off, 8)), "KIT-11", "WARN")) is warns, off
    # the sink and the range in the other order along the wall
    assert hits(towers(house, lf("sink", "sink", "w3", 110, 36), tall("t", "w3", 70), lf("range", "range", "w3", 20, 30, depth=26)), "KIT-11", "WARN")


@pytest.mark.parametrize("top,depth,warns", [(60, 24, True), (59.9, 24, False), (84, 20, True), (84, 19.9, False), (60, 20, True), (36, 24, False)])
def test_kit11_tall_is_60_in_and_full_depth_is_20_in(house, top, depth, warns):
    res = towers(house, lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70, height=top, depth=depth), lf("range", "range", "w3", 110, 30, depth=26))
    assert bool(hits(res, "KIT-11", "WARN")) is warns


def test_kit11_a_refrigerator_between_two_other_centers_counts_as_a_tall_unit(house):
    res = towers(house, lf("sink", "sink", "w3", 20, 36), lf("fridge", "refrigerator", "w3", 70, 36, depth=30, height=70),
                 lf("range", "range", "w3", 110, 30, depth=26))
    (f,) = hits(res, "KIT-11", "WARN")
    assert f["detail"].startswith("The fridge on wall W3 (the wall behind the range) stands between the sink on wall W3 and the range on wall W3;")
    # at the end of the run, beside the sink, it separates nothing; and a fridge with no recorded height is tall; a low one isn't
    assert not hits(towers(house, lf("fridge", "refrigerator", "w3", 0, 36, depth=30, height=70), lf("sink", "sink", "w3", 60, 36),
                           lf("range", "range", "w3", 100, 30, depth=26)), "KIT-11")
    no_height = {k: v for k, v in lf("fridge", "refrigerator", "w3", 70, 36, depth=30).items() if k != "height"}
    base = [lf("sink", "sink", "w3", 20, 36), lf("range", "range", "w3", 110, 30, depth=26)]
    assert hits(towers(house, *base, no_height), "KIT-11", "WARN")
    assert not hits(towers(house, *base, lf("fridge", "refrigerator", "w3", 70, 36, depth=30, height=34)), "KIT-11")


def test_kit11_the_cooking_surface_may_be_a_cooktop_and_two_of_a_kind_are_not_two_centers(house):
    res = towers(house, lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70), lf("ct", "cooktop", "w3", 110, 30, depth=22, height=4))
    assert hits(res, "KIT-11", "WARN")
    assert not hits(towers(house, lf("s1", "sink", "w3", 20, 36), tall("t", "w3", 70), lf("s2", "sink", "w3", 110, 36)), "KIT-11")
    assert not hits(towers(house, lf("r1", "range", "w3", 20, 30, depth=26), tall("t", "w3", 70), lf("r2", "range", "w3", 110, 30, depth=26)), "KIT-11")


def test_kit11_a_tall_unit_in_the_corner_square_is_a_recessed_corner_unit_and_fine(house):
    # the sink on the north wall, the range on the east wall, a counter filling the east wall's corner end
    ret = lf("ret", "base-cabinet", "w2", 100, 44)
    rng = lf("range", "range", "w2", 60, 30, depth=26)
    sink = lf("sink", "sink", "w3", 80, 36)
    assert not hits(towers(house, sink, tall("t", "w3", 0), ret, rng), "KIT-11")                    # at the end of the north wall
    assert not hits(towers(house, sink, lf("cc", "base-cabinet", "w3", 0, 24), tall("t", "w2", 120), rng), "KIT-11")   # at the end of the east wall
    # the same unit one step out from the corner stands between the two centers
    (f,) = hits(towers(house, sink, lf("cc", "base-cabinet", "w3", 0, 24), tall("t", "w3", 30), ret, rng), "KIT-11", "WARN")
    assert "between the sink on wall W3" in f["detail"] and "the range on wall W2" in f["detail"]
    (f,) = hits(towers(house, sink, tall("t", "w2", 110), lf("cc", "base-cabinet", "w2", 134, 10), lf("cd", "base-cabinet", "w3", 0, 24), rng), "KIT-11", "WARN")
    assert f["entities"][0] == "kitchen-t"


def tagged_tall(name, tag, x, y):
    """A 24 x 24 x 84 in unit against the north wall (back to it) placed by position, with another wall as its tag (as a scan has)."""
    return free(name, "tall-cabinet", x, y, 24, 24, height=84, rotation=0, wall=f"kitchen-{tag}")


def test_kit11_a_unit_in_the_corner_square_is_a_corner_unit_whichever_wall_it_is_tagged_to(house):
    sink, rng = lf("sink", "sink", "w3", 80, 36), lf("range", "range", "w2", 60, 30, depth=26)
    ret = lf("ret", "base-cabinet", "w2", 100, 36)                                    # x 144-168, y 100-136
    for tag in ("w3", "w2"):
        res = towers(house, sink, rng, ret, tagged_tall("t", tag, 156, 132))              # x 144-168, y 120-144: the corner square
        assert not hits(res, "KIT-11"), tag


def test_kit11_a_unit_flush_with_the_return_runs_front_line_but_outside_the_corner_square_is_between(house):
    sink, rng = lf("sink", "sink", "w3", 80, 36), lf("range", "range", "w2", 60, 30, depth=26)
    ret = lf("ret", "base-cabinet", "w2", 100, 44)                                    # x 144-168, y 100-144: the corner square is full
    for tag in ("w3", "w2"):
        res = towers(house, sink, rng, ret, tagged_tall("t", tag, 132, 132))              # x 120-144: touching the return run's front line
        (f,) = hits(res, "KIT-11", "WARN")
        assert f["entities"][0] == "kitchen-t" and "stands between the" in f["detail"], tag


def test_kit11_runs_join_round_a_corner_only_where_the_pieces_at_the_corner_meet(house):
    sink, rng = lf("sink", "sink", "w3", 80, 36), lf("range", "range", "w2", 60, 30, depth=26)
    nothing_in_the_corner = [sink, tall("t", "w3", 40), rng]
    assert not hits(towers(house, *nothing_in_the_corner), "KIT-11")
    assert hits(towers(house, *nothing_in_the_corner, lf("cc", "base-cabinet", "w3", 0, 24), lf("ret", "base-cabinet", "w2", 100, 44)), "KIT-11", "WARN")


def test_kit11_an_island_and_a_wall_have_nothing_between_them(house):
    res = towers(house, free("isl", "island", 84, 70, 80, 36), free("sink", "sink", 66, 70, 30, 22), tall("t", "w3", 70),
                 lf("range", "range", "w3", 110, 30, depth=26))
    assert not hits(res, "KIT-11")
    # opposite walls with nothing joining them (a galley) have none either
    assert not hits(towers(house, lf("sink", "sink", "w3", 60, 36), tall("t", "w1", 110), lf("range", "range", "w1", 140, 28)), "KIT-11")
    # but two centers on the wall with the tall unit between them do, whatever stands in the island
    assert hits(towers(house, free("isl", "island", 84, 70, 80, 36), lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70),
                       lf("range", "range", "w3", 110, 30, depth=26)), "KIT-11", "WARN")


def test_kit11_a_tall_unit_outside_the_kitchen_scope_is_not_checked(house):
    res = towers(house, lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70, zone="kitchen-eat"), lf("range", "range", "w3", 110, 30, depth=26))
    assert not hits(res, "KIT-11")


def test_kit11_an_unrecorded_height_is_a_skip_for_a_tall_cabinet_only(house):
    base = [lf("sink", "sink", "w3", 20, 36), lf("range", "range", "w3", 110, 30, depth=26)]
    unit = {k: v for k, v in tall("t", "w3", 70).items() if k != "height"}
    (f,) = hits(towers(house, *base, unit), "KIT-11")
    assert f["severity"] == "SKIP" and "its height isn't recorded" in f["detail"] and f["entities"][0] == "kitchen-t"
    assert not hits(towers(house, *base, {**unit, "kind": "other"}), "KIT-11")            # not tall by kind: nothing to say


def test_kit11_tolerance_note_within_one_inch_of_either_line_unless_taped(house):
    base = lambda **kw: [lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70, **kw), lf("range", "range", "w3", 110, 30, depth=26)]
    (f,) = hits(towers(house, *base(height=60.5)), "KIT-11", "WARN")
    assert "within 1 in of the 60 in line" in f["detail"] and f["values"]["near_line_in"] == 60
    (f,) = hits(towers(house, *base(depth=20.5)), "KIT-11", "WARN")
    assert "within 1 in of the 20 in line" in f["detail"]
    assert "tape check" not in hits(towers(house, *base(height=84)), "KIT-11", "WARN")[0]["detail"]
    (f,) = hits(towers(house, *base(height=60.5), taped=True), "KIT-11", "WARN")
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H"


# ---- KIT-12, seating
# An island 36 deep centred at (84, 80): its south edge is y = 62 and its seats sit south of it, their centres 8 in out.

def stool(name, x, y=54, kind="stool", **kw):
    return {"id": f"kitchen-{name}", "kind": kind, "position": [x, y], "width": 16, "depth": 16, "height": 26, **kw}


def seat_island(height=36, width=72, overhang=None, **kw):
    fx = free("isl", "island", 84, 80, width, 36, height=height, **kw)
    if overhang is not None:
        fx["overhang"] = overhang
    return fx


def seats_in(house, fixtures, objects):
    def change(d):
        d["fixtures"], d["objects"] = list(fixtures), list(objects)
    edit_yaml(house / KITCHEN, change)
    return run(house)


THREE = [stool("s1", 60), stool("s2", 84), stool("s3", 108)]


def test_kit12_each_seat_needs_24_in_of_the_edge(house):
    assert not hits(seats_in(house, [seat_island(overhang={"s": 15})], THREE), "KIT-12")                     # 72 in / 3 = 24 in
    (f,) = hits(seats_in(house, [seat_island(width=60, overhang={"s": 15})], THREE), "KIT-12", "WARN")
    assert f["detail"] == "The island's south side seats 3 in 60 in, 20 in each; allow 24 in per seat."
    assert f["entities"] == ["kitchen-isl", "kitchen-s1", "kitchen-s2", "kitchen-s3"] and f["source"].startswith("NKBA")
    assert f["values"]["seats"] == 3 and f["values"]["edge_in"] == 60 and f["values"]["each_in"] == 20 and f["values"]["side"] == "south"
    assert not hits(seats_in(house, [seat_island(width=60, overhang={"s": 15})], THREE[:2]), "KIT-12")      # 30 each
    assert not hits(seats_in(house, [seat_island(overhang={"s": 15})], []), "KIT-12")                         # no seats, nothing to check


def test_kit12_width_tolerance_note_unless_taped(house):
    # the note compares the edge's whole length with the seats times 24 in (here 72), not each seat's share
    assert "tape check" not in hits(seats_in(house, [seat_island(width=70.5, overhang={"s": 15})], THREE), "KIT-12", "WARN")[0]["detail"]
    island = seat_island(width=71.5, overhang={"s": 15})
    (f,) = hits(seats_in(house, [island], THREE), "KIT-12", "WARN")                                          # 71.5 in for three seats
    assert "within 1 in of the 72 in line" in f["detail"] and f["values"]["near_line_in"] == 72 and f["values"]["confidence"] == "M"
    taped = [{**o, "prov": TAPED} for o in THREE]
    (f,) = hits(seats_in(house, [{**island, "prov": TAPED}], taped), "KIT-12", "WARN")
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H"
    (f,) = hits(seats_in(house, [{**island, "prov": TAPED}], THREE), "KIT-12", "WARN")                         # the scanned seats pull it down
    assert "tape check" in f["detail"]
    (f,) = hits(seats_in(house, [seat_island(width=66, overhang={"s": 15})], THREE), "KIT-12", "WARN")        # 22 in: not within 1 in
    assert "tape check" not in f["detail"]


def test_kit12_a_seat_belongs_to_the_nearest_edge_of_the_nearest_surface_within_reach(house):
    island = seat_island(overhang={"s": 15, "e": 15})
    # a stool 32 in from the south edge is out of reach (24 in) and ignored: nothing seats on the island
    assert not hits(seats_in(house, [island], [stool("far", 84, 30)]), "KIT-12")
    assert not hits(seats_in(house, [island], [stool("s1", 84, 38)]), "KIT-12")                  # exactly 24 in away: a seat, 72 in for one
    bare = seat_island()                                                                         # with no overhang recorded, a seat shows as a SKIP
    assert hits(seats_in(house, [bare], [stool("s1", 84, 38)]), "KIT-12", "SKIP")
    assert not hits(seats_in(house, [bare], [stool("s1", 84, 37)]), "KIT-12")                    # 25 in away: not at the island
    # three stools off the east end (x 120) belong to the east edge, 36 in long; one 8 in off the south edge to the south edge
    objects = [stool("e1", 128, 70), stool("e2", 128, 80), stool("e3", 128, 90), stool("s1", 60)]
    (f,) = hits(seats_in(house, [island], objects), "KIT-12", "WARN")
    assert "east side seats 3 in 36 in, 12 in each" in f["detail"]
    assert set(f["entities"]) == {"kitchen-isl", "kitchen-e1", "kitchen-e2", "kitchen-e3"}
    # a stool within reach of the island's south edge and of a table's west edge goes to the nearer, the table
    table = {"id": "kitchen-table", "kind": "table", "position": [130, 28], "width": 60, "depth": 30, "height": 30}      # x 100-160, y 13-43
    res = seats_in(house, [island], [table, stool("t1", 96, 40, kind="chair"), stool("t2", 96, 30, kind="chair")])           # t1: 22 in from the island
    (f,) = hits(res, "KIT-12", "WARN")
    assert f["detail"] == "The table's west side seats 2 in 30 in, 15 in each; allow 24 in per seat."
    assert f["entities"] == ["kitchen-table", "kitchen-t1", "kitchen-t2"]


def test_kit12_seats_count_whatever_their_zone_and_kind_but_only_seating_kinds(house):
    objects = [stool("s1", 60, zone="kitchen-eat"), stool("s2", 84, kind="chair"), stool("s3", 108, kind="bench"),
               stool("s4", 90, kind="barstool"), stool("s5", 70, kind="bar-stool"), stool("lamp", 30, kind="lamp")]
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": 15})], objects), "KIT-12", "WARN")            # the lamp is within reach, but no seat
    assert "seats 5 in 72 in" in f["detail"] and "kitchen-lamp" not in f["entities"]


def test_kit12_tables_and_desks_are_surfaces_and_their_knee_space_is_not_checked(house):
    table = {"id": "kitchen-table", "kind": "table", "position": [120, 80], "width": 60, "depth": 36, "height": 30}      # long edges y = 62 and y = 98
    chairs = [stool("c1", 105, 54, "chair"), stool("c2", 120, 54, "chair"), stool("c3", 135, 54, "chair"), stool("c4", 112, 106, "chair")]
    res = seats_in(house, [], [table, *chairs])
    (f,) = hits(res, "KIT-12", "WARN")
    assert f["detail"] == "The table's south side seats 3 in 60 in, 20 in each; allow 24 in per seat."
    assert not hits(res, "KIT-12", "SKIP")
    desk = {**table, "id": "kitchen-desk", "kind": "writing-desk"}
    assert hits(seats_in(house, [], [desk, *chairs]), "KIT-12", "WARN")


def test_kit12_a_chair_at_a_table_outside_the_kitchen_zone_is_not_counted_at_a_nearby_island(house):
    island = seat_island(width=60, overhang={"s": 15})                                  # three 20-in seats would be one too many
    table = {"id": "kitchen-table", "kind": "table", "position": [84, 36], "width": 72, "depth": 28, "height": 30, "zone": "kitchen-eat"}
    chairs = [stool(f"c{i}", x, 54, "chair") for i, x in enumerate((60, 84, 108))]      # 4 in from the table's edge, 8 in from the island's
    assert not hits(seats_in(house, [island], [table, *chairs]), "KIT-12")
    assert hits(seats_in(house, [island], chairs), "KIT-12", "WARN")                     # with no table at all they are at the island
    in_kitchen = {**table, "zone": "kitchen-cook"}
    assert hits(seats_in(house, [island], [in_kitchen, *chairs]), "KIT-12", "WARN")      # a table in the kitchen is checked, not the island


def test_kit12_a_counter_fixture_is_a_surface_on_its_front_edge_only(house):
    counter = lf("bar", "counter", "w3", 20, 72, height=42, overhang={"s": 12})
    stools = [stool("s1", 70, 112), stool("s2", 100, 112)]                              # 8 in south of the front edge (y 120)
    assert not hits(seats_in(house, [counter], stools), "KIT-12")
    (f,) = hits(seats_in(house, [{**counter, "overhang": {"s": 11}}], stools), "KIT-12", "WARN")
    assert "has 11 in of knee space" in f["detail"] and "42 in top needs 12 in" in f["detail"]
    # a stool behind the counter, against the wall, belongs to no edge there
    assert not hits(seats_in(house, [counter], [stool("back", 70, 140)]), "KIT-12")


# ---- KIT-12, knee space

def test_kit12_a_missing_overhang_is_a_skip_naming_the_side(house):
    (f,) = hits(seats_in(house, [seat_island()], THREE[:2]), "KIT-12")
    assert f["severity"] == "SKIP" and f["detail"] == ("The island's knee space on its south side isn't recorded (its overhang), so the seating "
                                                       "there can't be checked for knee room; tape the overhang (from the face of the cabinet under the countertop to the "
                                                       "countertop's edge, on the south side, where the stools are) to settle it.")
    assert f["entities"] == ["kitchen-isl", "kitchen-s1", "kitchen-s2"] and f["values"] == {"missing": "overhang", "side": "south"}
    # an overhang recorded for another side doesn't help
    assert hits(seats_in(house, [seat_island(overhang={"n": 15})], THREE[:2]), "KIT-12", "SKIP")
    assert not hits(seats_in(house, [seat_island(overhang={"s": 15})], THREE[:2]), "KIT-12")


@pytest.mark.parametrize("height,need", [(30, 18), (36, 15), (42, 12)])
def test_kit12_knee_depth_is_18_in_at_30_15_in_at_36_and_12_in_at_42(house, height, need):
    two = THREE[:2]
    assert not hits(seats_in(house, [seat_island(height, overhang={"s": need})], two), "KIT-12")
    assert not hits(seats_in(house, [seat_island(height, overhang={"s": need + 5})], two), "KIT-12")
    (f,) = hits(seats_in(house, [seat_island(height, overhang={"s": need - 2})], two), "KIT-12", "WARN")
    assert f["detail"] == (f"The island's south side has {need - 2} in of knee space (its overhang); seating at a {height} in top needs "
                           f"{need} in.")
    assert f["values"]["overhang_in"] == need - 2 and f["values"]["needs_in"] == need and f["values"]["surface_height_in"] == height
    (f,) = hits(seats_in(house, [seat_island(height, overhang={"s": need - 0.5})], two), "KIT-12", "WARN")
    assert "within 1 in of the" in f["detail"]


@pytest.mark.parametrize("top,height,need", [(31, 30, 18), (32.9, 30, 18), (34, 36, 15), (35, 36, 15), (38, 36, 15), (40, 42, 12), (45, 42, 12),
                                             (27, 30, 18), (33, 36, 15), (39, 42, 12)])
def test_kit12_the_entry_nearest_the_top_height_is_used_and_a_tie_takes_the_higher_one(house, top, height, need):
    two = THREE[:2]
    assert not hits(seats_in(house, [seat_island(top, overhang={"s": need})], two), "KIT-12")
    assert hits(seats_in(house, [seat_island(top, overhang={"s": need - 1.5})], two), "KIT-12", "WARN")[0]["values"]["surface_height_in"] == height


def test_kit12_a_fixture_with_no_height_counts_as_counter_height(house):
    island = {k: v for k, v in seat_island(overhang={"s": 14}).items() if k != "height"}
    (f,) = hits(seats_in(house, [island], THREE[:2]), "KIT-12", "WARN")
    assert "seating at a 36 in top needs 15 in" in f["detail"]
    assert not hits(seats_in(house, [{**island, "overhang": {"s": 15}}], THREE[:2]), "KIT-12")


def test_kit12_a_mount_height_adds_to_the_top(house):
    island = seat_island(30, overhang={"s": 16}, mount_height=6)                          # top at 36 in
    assert not hits(seats_in(house, [island], THREE[:2]), "KIT-12")


def test_kit12_knee_space_tolerance_note_unless_the_overhang_is_taped(house):
    two = THREE[:2]
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": 14.5})], two), "KIT-12", "WARN")
    assert "within 1 in of the 15 in line" in f["detail"] and f["values"]["confidence"] == "M"
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": measured(14.5)})], two), "KIT-12", "WARN")      # a taped value of its own
    assert "tape check" not in f["detail"] and f["values"]["confidence"] == "H"
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": measured(14.5, conf="M")})], two), "KIT-12", "WARN")
    assert "tape check" in f["detail"]
    assert "tape check" not in hits(seats_in(house, [seat_island(overhang={"s": 12})], two), "KIT-12", "WARN")[0]["detail"]


def test_kit12_a_tape_check_of_the_overhang_replaces_the_recorded_value(house):
    def tape(value):
        edit_yaml(house / "measurements/tape-sample-1.yaml",
                  lambda d: d["checks"].append({"id": "c9", "target": "kitchen-isl.overhang.s", "value": value}))
    tape(10)
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": 20})], THREE[:2]), "KIT-12", "WARN")
    assert "has 10 in of knee space" in f["detail"] and f["values"]["confidence"] == "H" and "tape check" not in f["detail"]
    res = seats_in(house, [seat_island()], THREE[:2])                                       # nothing recorded in the room file: the tape is the overhang
    assert not hits(res, "KIT-12", "SKIP") and hits(res, "KIT-12", "WARN")


# ---- KIT-12, behind the seats

def sideboard(clear, **kw):
    """A 60 in wide piece whose north face is `clear` in south of the island's south edge (y = 62)."""
    return {"id": "kitchen-sideboard", "kind": "sideboard", "position": [84, 62 - clear - 6], "width": 60, "depth": 12, "height": 36, **kw}


@pytest.mark.parametrize("clear,warns", [(46, False), (44, False), (40, False), (36, False), (35.9, True), (34, True), (32, True), (30, True), (20, True)])
def test_kit12_behind_the_seats_needs_36_in_to_edge_past(house, clear, warns):
    res = seats_in(house, [seat_island(overhang={"s": 15})], [*THREE[:2], sideboard(clear)])
    assert bool(hits(res, "KIT-12", "WARN")) is warns
    assert not hits(res, "KIT-12", "ERROR")


def test_kit12_the_text_says_what_each_line_allows_between_32_and_44(house):
    def says(clear, rules=None):
        res = seats_in(house, [seat_island(overhang={"s": 15})], [*THREE[:2], sideboard(clear)])
        return hits(res, "KIT-12", "WARN")[0]
    f = says(34)
    assert f["detail"] == ("Behind the stools at the island's south side there's 34 in to the sideboard: enough if no one passes behind (32 in), short of 36 in "
                           "to edge past and 44 in to walk past.")
    assert f["values"]["behind_in"] == 34 and f["values"]["needs_in"] == 36 and f["values"]["behind_default"] == "edge_past"
    assert f["entities"] == ["kitchen-isl", "kitchen-s1", "kitchen-s2", "kitchen-sideboard"]          # what limits it is named too
    assert says(32)["detail"].endswith("enough if no one passes behind (32 in), short of 36 in to edge past and 44 in to walk past.")
    assert "short of even the 32 in needed where no one passes behind" in says(30)["detail"]


def test_kit12_behind_default_picks_the_line_and_is_a_studio_choice(house, tmp_path):
    rule = next(r for r in yaml.safe_load((ENGINE_ROOT / "rules/kitchen.yaml").read_text())["rules"] if r["id"] == "KIT-12")
    assert rule["behind_default"] == "edge_past" and rule["behind_default_source"] == "studio" and rule["seat_reach_in_source"] == "studio"
    objects = [*THREE[:2], sideboard(40)]
    fixtures = [seat_island(overhang={"s": 15})]
    edit_yaml(house / KITCHEN, lambda d: d.update(fixtures=fixtures, objects=objects))
    assert not hits(run(house), "KIT-12")
    walk = rules_with(tmp_path, "KIT-12", behind_default="walk_past")
    (f,) = hits(run(house, rules_dir=walk), "KIT-12", "WARN")
    assert f["detail"].endswith("there's 40 in to the sideboard: enough if no one passes behind (32 in) or to edge past (36 in), short of 44 in to walk past.")
    assert f["values"]["needs_in"] == 44
    (tmp_path / "q").mkdir()
    assert not hits(run(house, rules_dir=rules_with(tmp_path / "q", "KIT-12", behind_default="no_traffic")), "KIT-12")


def test_kit12_what_counts_behind_the_seats(house):
    two = THREE[:2]
    island = seat_island(overhang={"s": 15})
    # a wall: an island 34 in from the south wall
    wall = free("isl", "island", 84, 52, 72, 36, overhang={"s": 15})                      # south edge y = 34
    res = seats_in(house, [wall], [stool("s1", 60, 26), stool("s2", 84, 26)])
    (f,) = hits(res, "KIT-12", "WARN")
    assert "there's 34 in" in f["detail"]
    # a floor-standing fixture and a non-seating object count; a wall cabinet hung above, a seat and a thin sliver do not
    cab = free("cab", "base-cabinet", 84, 22, 60, 24, height=36)                           # north face at y = 34: 28 in behind
    (f,) = hits(seats_in(house, [island, cab], two), "KIT-12", "WARN")
    assert "there's 28 in" in f["detail"]
    hung = free("hung", "wall-cabinet", 84, 22, 60, 24, height=30, mount_height=54)
    assert not hits(seats_in(house, [island, hung], two), "KIT-12")
    assert not hits(seats_in(house, [island], [*two, stool("chair", 84, 20, "chair")]), "KIT-12")      # a seat is no obstacle
    beside = {**sideboard(20), "position": [30, 36], "width": 20}                          # off to the side of the stretch the seats use
    assert not hits(seats_in(house, [island], [*two, beside]), "KIT-12")
    sliver = {**sideboard(20), "width": 4, "position": [60, 36]}                           # a 4 in wide intrusion is below the 6 in overlap
    assert not hits(seats_in(house, [island], [*two, sliver]), "KIT-12")
    thin = {**sideboard(20), "width": 8, "position": [60, 36]}
    assert hits(seats_in(house, [island], [*two, thin]), "KIT-12", "WARN")


def test_kit12_behind_tolerance_note_unless_taped(house):
    objects = [*THREE[:2], sideboard(35.5)]
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": 15})], objects), "KIT-12", "WARN")
    assert "within 1 in of the 36 in line" in f["detail"] and f["values"]["near_line_in"] == 36
    taped = [{**o, "prov": TAPED} for o in objects]
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": 15}, prov=TAPED)], taped), "KIT-12", "WARN")
    assert "tape check" not in f["detail"]


def test_kit12_and_the_other_new_rules_give_the_sample_house_what_the_brief_expects():
    res = run(SAMPLE)
    assert not hits(res, "KIT-09") and not hits(res, "KIT-11")
    (f,) = hits(res, "KIT-12")
    assert f["severity"] == "SKIP" and "island's knee space on its south side" in f["detail"] and f["entities"] == ["kitchen-island", "kitchen-stool-1", "kitchen-stool-2"]
    (f,) = hits(res, "KIT-10")
    assert f["severity"] == "WARN" and "from the fridge on wall W2" in f["detail"] and "to the sink on wall W3" in f["detail"] and "over the 9 ft maximum" in f["detail"]


def test_the_new_rules_never_give_an_error_and_name_things_without_ids(house, capsys):
    lay(house, lf("sink", "sink", "w3", 60, 36), dwf(136), tall("t", "w2", 10), free("isl", "island", 84, 60, 60, 36))
    assert cr.main([str(house), "--room", "kitchen"]) == 0
    out = capsys.readouterr().out
    assert "kitchen-" not in out.replace("# room: kitchen", "").replace("# kitchen:", "")
    res = run(house)
    assert not [h for h in res["findings"] if h["rule"] in ("KIT-09", "KIT-10", "KIT-11", "KIT-12") and h["severity"] in ("ERROR", "INFO")]


# ---- landing rules, round 2 of review: unknown handle sides, levels, tolerances, defaults, scope

FR_NONE = {}                                                            # no door block: the handle side isn't recorded


def stretch_house(house, door):
    """A fridge on the east wall, 30 in of counter on its south side, 16 in on its north side then a range."""
    return lay(house, lf("cr", "base-cabinet", "w2", 0, 30), lf("fr", "refrigerator", "w2", 30, 36, depth=30, height=70, **door),
               lf("c1", "base-cabinet", "w2", 66, 16), lf("r", "range", "w2", 82, 30), lf("c2", "base-cabinet", "w2", 112, 32))


def test_an_unrecorded_handle_side_is_read_both_ways_and_a_stretch_that_is_short_on_one_reading_is_a_skip(house):
    res = stretch_house(house, FR_NONE)
    assert not hits(res, "KIT-05", "WARN") and not hits(res, "KIT-06", "WARN")
    (s,) = hits(res, "KIT-05", "SKIP")
    assert s["values"] == {"missing": "door.type"} and s["entities"] == ["kitchen-fr"]
    assert "the handle is on isn't recorded (its door type)" in s["detail"] and "16 in of counter it shares with the range" in s["detail"]


def test_a_known_handle_side_on_the_shared_stretch_makes_it_a_warn_and_away_from_it_nothing(house):
    (f,) = hits(stretch_house(house, FRIDGE_R), "KIT-05", "WARN")          # latch on its left: the north, shared side
    assert f["values"]["shared_in"] == 16 and f["values"]["needs_in"] == 27
    assert f["entities"] == ["kitchen-fr", "kitchen-c1", "kitchen-r"]       # the item, then the others in id order
    res = stretch_house(house, FRIDGE_L)
    assert not hits(res, "KIT-05") and not hits(res, "KIT-06", "WARN")


def test_an_unrecorded_handle_side_with_a_long_enough_shared_stretch_is_fine(house):
    res = lay(house, lf("cr", "base-cabinet", "w2", 0, 30), lf("fr", "refrigerator", "w2", 30, 36, depth=30, height=70),
              lf("c1", "base-cabinet", "w2", 66, 30), lf("r", "range", "w2", 96, 30), lf("c2", "base-cabinet", "w2", 126, 32))
    assert not hits(res, "KIT-05") and not hits(res, "KIT-06", "WARN")


@pytest.mark.parametrize("door", ["none", "drop-down"])
def test_a_recorded_door_type_that_cannot_say_a_side_is_not_called_unrecorded(house, door):
    res = fridge_house(house, {"door": {"type": door, "swing_depth": 20}}, 20, 0)
    (s,) = hits(res, "KIT-05", "SKIP")
    assert f"can't be told from its door type ({door})" in s["detail"] and "isn't recorded" not in s["detail"]


def test_a_side_hinged_fridge_in_a_freestanding_run_says_its_door_cannot_be_placed(house):
    res = lay(house, free("isl", "island", 84, 75, 100, 36), free("fr", "refrigerator", 119, 75, 30, 30, height=70,
                                                                       door={"type": "side-hinged-left", "swing_depth": 30}, prov=OWNER))
    skips = hits(res, "KIT-05", "SKIP")
    assert skips and all("isn't recorded" not in s["detail"] for s in skips)
    assert any("can't be placed on a side of its counter run (its door type is side-hinged-left)" in s["detail"] for s in skips)


def test_kit06_counts_only_counter_at_the_cooking_surfaces_height(house):
    bar = lay(house, lf("r", "range", "w3", 60, 30), lf("cl", "base-cabinet", "w3", 90, 20, height=42), lf("cr", "base-cabinet", "w3", 40, 20))
    (f,) = hits(bar, "KIT-06", "WARN")
    assert f["values"]["left_in"] == 0 and f["values"]["right_in"] == 20
    level = lay(house, lf("r", "range", "w3", 60, 30), lf("cl", "base-cabinet", "w3", 90, 20, height=36.5), lf("cr", "base-cabinet", "w3", 40, 20))
    assert not hits(level, "KIT-06", "WARN")


def test_kit05_an_undercounter_fridge_needs_counter_over_it_or_beside_either_side_and_has_no_latch_rule(house):
    low = {"height": 34, **FRIDGE_R}
    ok = lay(house, lf("uf", "refrigerator", "w2", 60, 24, **{**low, "height": 34}), lf("cr", "base-cabinet", "w2", 36, 24))
    assert not hits(ok, "KIT-05")                                  # the latch is on its left, but either side will do
    bad = lay(house, lf("uf", "refrigerator", "w2", 60, 24, **{**low, "height": 34}), lf("cr", "base-cabinet", "w2", 46, 14, height=34))
    (f,) = hits(bad, "KIT-05", "WARN")
    assert "an undercounter fridge needs counter over it, 15 in on either side, or 15 in of counter" in f["detail"]
    over = lay(house, lf("uf", "refrigerator", "w2", 60, 24, **{**low, "height": 34}), lf("top", "counter", "w2", 40, 60, depth=24, height=2, mount_height=34))
    assert not hits(over, "KIT-05", "WARN")


def test_the_tape_note_goes_only_to_a_failing_measure_and_for_two_measures_only_when_both_are_close(house):
    far = sink_house(house, 23.5, 5)                      # 23.5 is close to 24, but the other side is 13 in short of 18
    (f,) = hits(far, "KIT-07", "WARN")
    assert "tape check" not in f["detail"] and "near_line_in" not in f["values"]
    both = sink_house(house, 23.5, 17.9)
    (f,) = hits(both, "KIT-07", "WARN")
    assert "within 1 in of the 18 in line" in f["detail"] and f["values"]["near_line_in"] == 18      # the nearer of the two
    one = sink_house(house, 23.5, 20)
    assert "within 1 in of the 24 in line" in hits(one, "KIT-07", "WARN")[0]["detail"]
    pass_exact = sink_house(house, 24, 17.9)
    assert "within 1 in of the 18 in line" in hits(pass_exact, "KIT-07", "WARN")[0]["detail"]


def test_a_sink_or_fridge_that_stands_in_no_run_is_a_skip_not_a_warn(house):
    res = lay(house, lf("c", "base-cabinet", "w3", 0, 60), free("sink", "sink", 84, 72, 30, 22), free("fr", "refrigerator", 40, 70, 30, 30, height=70))
    (s,) = hits(res, "KIT-07", "SKIP")
    assert s["detail"].startswith("The sink isn't in a run of counter the checker can read") and s["values"] == {"missing": "geometry"}
    assert "isn't in a run of counter the checker can read" in hits(res, "KIT-05", "SKIP")[0]["detail"]
    assert not hits(res, "KIT-07", "WARN") and not hits(res, "KIT-08") and not hits(res, "KIT-05", "WARN")


def test_the_no_sink_skip_mentions_the_scan_only_for_a_scanned_room(house):
    edit_yaml(house / KITCHEN, lambda d: d.__setitem__("prov", {**d["prov"], "src": TAPE, "ref": "ev-tape-sample"}))
    res = lay(house, lf("c", "base-cabinet", "w3", 0, 60))
    (f,) = hits(res, "KIT-07", "SKIP")
    assert f["detail"] == ("No sink is recorded in the kitchen, so the sink landing area (KIT-07), the prep area (KIT-08), the dishwasher's "
                           "distance to the sink (KIT-09) and the work triangle (KIT-10) weren't checked.")


def test_a_sink_outside_the_kitchen_zone_is_not_a_kitchen_sink(house):
    res = lay(house, lf("c", "base-cabinet", "w3", 0, 60), {**lf("sink", "sink", "w1", 50, 30), "zone": "kitchen-eat"})
    assert [h["severity"] for h in hits(res, "KIT-07")] == ["SKIP"] and "No sink is recorded" in hits(res, "KIT-07")[0]["detail"]


def test_a_freestanding_oven_or_fridge_with_no_recorded_front_is_a_skip_when_nothing_else_settles_it(house):
    res = lay(house, free("ov", "wall-oven", 130, 12, 30, 24, height=30, mount_height=30), free("fr", "refrigerator", 20, 15, 30, 30, height=70))
    assert [h["values"]["missing"] for h in hits(res, "KIT-14", "SKIP")] == ["rotation"]
    assert [h["values"]["missing"] for h in hits(res, "KIT-05", "SKIP")] == ["rotation"]


def test_an_either_side_fridge_needs_nothing_on_a_side_the_other_side_covers(house):
    door = {"door": {"type": "french", "swing_depth": 20}}
    # 16 in shared with the range is short of 27, but the fridge's other side has 30 in, so it needs nothing here
    res = lay(house, lf("cr", "base-cabinet", "w2", 0, 30), lf("fr", "refrigerator", "w2", 30, 36, depth=30, height=70, **door),
              lf("c1", "base-cabinet", "w2", 66, 16), lf("r", "range", "w2", 82, 30), lf("c2", "base-cabinet", "w2", 112, 32))
    assert not hits(res, "KIT-05")
    # with only 10 in on the other side the fridge needs its 15 on the shared side
    res = lay(house, lf("cr", "base-cabinet", "w2", 20, 10), lf("fr", "refrigerator", "w2", 30, 36, depth=30, height=70, **door),
              lf("c1", "base-cabinet", "w2", 66, 16), lf("r", "range", "w2", 82, 30), lf("c2", "base-cabinet", "w2", 112, 32))
    assert hits(res, "KIT-05", "WARN") and "shared by both landing areas" in hits(res, "KIT-05", "WARN")[0]["detail"]


def test_counter_across_a_fridge_counts_at_exactly_the_minimum(house, tmp_path):
    island = free("isl", "island", 98, 90, 60, 36)                       # its east face, 36 in long, faces the fridge
    for need, warns in ((36, False), (36.5, True)):
        rules = tmp_path / f"rules{need}"
        shutil.copytree(ENGINE_ROOT / "rules", rules)
        path = rules / "kitchen.yaml"
        path.write_text(path.read_text().replace("landing_across_in: 15", f"landing_across_in: {need}"))
        lay(house, lf("fr", "refrigerator", "w2", 60, 36, depth=30, height=70, **FRIDGE_R), island)
        assert bool(hits(run(house, rules_dir=rules), "KIT-05", "WARN")) is warns, need


def test_a_cooking_surface_that_warns_on_its_island_back_does_not_also_share_a_stretch(house):
    isl = free("isl", "island", 100, 75, 160, 36)
    res = lay(house, isl, free("ct", "cooktop", 60, 80, 30, 21, prov=OWNER), free("sink", "sink", 115, 75, 30, 22))
    assert [h for h in hits(res, "KIT-06", "WARN") if "behind" in h["detail"]]
    assert not [h for h in res["findings"] if "shared by both landing areas" in h["detail"]]


def test_the_landing_rules_run_on_defaults_when_the_rules_file_lacks_their_keys(house, tmp_path):
    rules = tmp_path / "rules"
    shutil.copytree(ENGINE_ROOT / "rules", rules)
    path = rules / "kitchen.yaml"
    keys = ("across_max_distance_in", "landing_latch_side_in", "landing_across_in", "landing_one_side_in", "landing_other_side_in",
            "landing_in", "min_width_in", "min_depth_in", "island_behind_in", "same_level_in", "shared_extra_in", "join_gap_in",
            "landing_min_depth_in", "landing_height_min_in", "landing_height_max_in", "height_slack_in", "attach_in", "corner_in",
            "set_in_fraction", "straight_joint_deg", "undercounter_drop_in")
    path.write_text("".join(l for l in path.read_text().splitlines(keepends=True)
                            if not any(l.lstrip().startswith(k + ":") for k in keys)))
    lay(house, lf("cr", "base-cabinet", "w2", 0, 30), lf("fr", "refrigerator", "w2", 30, 36, depth=30, height=70, **FRIDGE_R),
        lf("c1", "base-cabinet", "w2", 66, 16), lf("r", "range", "w2", 82, 30), lf("c2", "base-cabinet", "w2", 112, 32),
        lf("sink", "sink", "w3", 60, 36), lf("sc", "base-cabinet", "w3", 96, 40))
    with_rules = run(house, rules_dir=rules)
    default = run(house)
    assert [(f["rule"], f["severity"], f["detail"]) for f in with_rules["findings"]] == \
        [(f["rule"], f["severity"], f["detail"]) for f in default["findings"]]
    assert hits(with_rules, "KIT-05", "WARN")


def test_entities_list_the_item_then_the_pieces_in_id_order(house):
    (f,) = hits(sink_house(house, 10, 10), "KIT-07", "WARN")
    assert f["entities"] == ["kitchen-sink", "kitchen-cl", "kitchen-cr"]


def test_an_oven_or_microwave_that_stands_in_no_run_is_a_skip(house):
    res = lay(house, free("ov", "wall-oven", 84, 100, 30, 24, height=30, mount_height=30),
              free("mw", "microwave", 60, 100, 20, 16, height=12, mount_height=40))
    assert [h["values"]["missing"] for h in hits(res, "KIT-14", "SKIP")] == ["geometry"]
    assert [h["values"]["missing"] for h in hits(res, "KIT-15", "SKIP")] == ["geometry"]


def test_a_microwave_with_counter_below_it_but_too_little_reports_that_too(house):
    res = lay(house, lf("c", "base-cabinet", "w3", 0, 10), lf("mw", "microwave", "w3", 0, 20, depth=16, height=12, mount_height=54))
    (f,) = hits(res, "KIT-15", "WARN")
    assert f["values"]["above_or_below_in"] == 10 and "10 in of counter above or below it" in f["detail"]


@pytest.mark.parametrize("value,text", [(48, "4 ft"), (40, "3 ft 4 in"), (6, "6 in"), (110.15, "about 9 ft 2 in"), (143.6, "about 12 ft"),
                                        (110, "9 ft 2 in"), (5.5, "about 6 in")])
def test_feet_and_inches_text_gives_whole_inches_and_says_about_for_a_fraction(value, text):
    assert cr.ftin(value) == text


# ---- landing rules, round 3 of review

def test_kit06_names_a_counter_that_is_dropped_for_its_height_instead_of_saying_there_is_none(house):
    res = lay(house, lf("r", "range", "w3", 60, 30), lf("cl", "base-cabinet", "w3", 90, 20, height=42), lf("cr", "base-cabinet", "w3", 40, 8))
    (f,) = hits(res, "KIT-06", "WARN")
    assert "no counter at its height on its left (the 42 in high counter there isn't at the cooking surface's height)" in f["detail"]
    assert "none" not in f["detail"].split("(the 42")[0].split("and")[0]


@pytest.mark.parametrize("above,kept", [(0.9, True), (1.1, False)])
def test_kit06_drops_a_counter_only_when_more_than_same_level_in_above_the_cooking_surface(house, above, kept):
    res = lay(house, lf("r", "range", "w3", 60, 30, height=36), lf("cl", "base-cabinet", "w3", 90, 20, height=36 + above),
              lf("cr", "base-cabinet", "w3", 40, 20))
    assert bool(hits(res, "KIT-06", "WARN")) is (not kept)


@pytest.mark.parametrize("below,kept", [(1.9, True), (2.1, False)])
def test_kit06_drops_a_counter_below_a_cooktop_only_beyond_same_level_in_plus_the_scan_tolerance(house, below, kept):
    res = lay(house, lf("r", "cooktop", "w3", 60, 30, height=2, mount_height=34), lf("cl", "base-cabinet", "w3", 90, 20, height=36 - below),
              lf("cr", "base-cabinet", "w3", 40, 20, height=36))
    assert bool(hits(res, "KIT-06", "WARN")) is (not kept)


@pytest.mark.parametrize("below", [2.1, 5.0, 8.0])
def test_kit06_reads_the_lower_bound_of_a_range_as_open(house, below):
    """A range's box top is only an upper bound on its cooking surface, so counter below it still counts (a known limit)."""
    res = lay(house, lf("r", "range", "w3", 60, 30, height=36), lf("cl", "base-cabinet", "w3", 90, 20, height=36 - below),
              lf("cr", "base-cabinet", "w3", 40, 20, height=36))
    assert not hits(res, "KIT-06", "WARN")


def test_kit06_reads_a_dishwasher_or_wine_cooler_at_the_countertop_height_of_its_neighbours(house):
    """A scan records the dishwasher's body (34 in), not the countertop over it, so it is level with the counter beside it."""
    for kind in ("dishwasher", "wine-cooler"):
        res = lay(house, lf("r", "cooktop", "w3", 70, 30, height=2, mount_height=34), lf("dw", kind, "w3", 100, 20, height=34),
                  lf("cl", "base-cabinet", "w3", 120, 30, height=36), lf("cr", "base-cabinet", "w3", 40, 30, height=36))
        assert not hits(res, "KIT-06", "WARN"), kind
    res = lay(house, lf("r", "cooktop", "w3", 70, 30, height=2, mount_height=34), lf("dw", "dishwasher", "w3", 100, 20, height=34),
              lf("cl", "base-cabinet", "w3", 120, 30, height=42), lf("cr", "base-cabinet", "w3", 40, 30, height=36))
    (f,) = hits(res, "KIT-06", "WARN")                                    # neighbours at 42 in: the dishwasher is 42 too
    assert "no counter at its height" in f["detail"]


@pytest.mark.parametrize("height,note", [(37.5, True), (37.99, True), (38.5, False), (39.5, False)])
def test_kit06_gives_the_tape_note_to_a_counter_dropped_for_a_height_within_the_scan_tolerance(house, height, note):
    res = lay(house, lf("r", "range", "w3", 60, 30, height=36), lf("cl", "base-cabinet", "w3", 90, 20, height=height),
              lf("cr", "base-cabinet", "w3", 40, 8, height=36))
    (f,) = hits(res, "KIT-06", "WARN")
    assert ("a tape check of both would settle it" in f["detail"]) is note


@pytest.mark.parametrize("height", [20, 46])
def test_kit06_does_not_filter_by_level_when_the_surface_is_outside_the_landing_height_range(house, height):
    res = lay(house, lf("r", "range", "w3", 60, 30, height=height), lf("cl", "base-cabinet", "w3", 90, 20), lf("cr", "base-cabinet", "w3", 40, 20))
    assert not hits(res, "KIT-06", "WARN")


def test_a_cooktop_recorded_by_its_thickness_only_has_an_unknown_top_so_the_island_check_applies(house):
    isl = free("isl", "island", 84, 75, 100, 36)
    res = lay(house, isl, free("ct", "cooktop", 84, 80, 30, 21, height=4, prov=OWNER))
    assert [h for h in hits(res, "KIT-06", "WARN") if "behind" in h["detail"]]
    res = lay(house, isl, free("ct", "cooktop", 84, 80, 30, 21, height=2, mount_height=40, prov=OWNER))     # a surface 42 in up
    assert not [h for h in hits(res, "KIT-06", "WARN") if "behind" in h["detail"]]


def test_a_hung_microwave_with_exactly_the_minimum_of_counter_below_it_passes(house):
    def mw(width):
        return lay(house, lf("cb", "base-cabinet", "w3", 0, width), lf("mw", "microwave", "w3", 0, 30, depth=16, height=15, mount_height=54, **MW_R))
    assert not hits(mw(15), "KIT-15", "WARN") and hits(mw(14.9), "KIT-15", "WARN")


def test_an_oven_warn_says_how_much_counter_is_above_it(house):
    res = lay(house, lf("ov", "wall-oven", "w3", 50, 30, height=30), lf("slab", "counter", "w3", 70, 10, height=2, mount_height=34))
    (f,) = hits(res, "KIT-14", "WARN")
    assert "10 in of counter above it" in f["detail"] and f["values"]["above_in"] == 10


def test_a_fridge_warn_gets_the_tape_note_from_a_near_across_surface_when_the_beside_measure_is_far(house, tmp_path):
    rules = tmp_path / "rules"
    shutil.copytree(ENGINE_ROOT / "rules", rules)
    path = rules / "kitchen.yaml"
    path.write_text(path.read_text().replace("landing_across_in: 15", "landing_across_in: 36.5"))
    lay(house, lf("fr", "refrigerator", "w2", 60, 36, depth=30, height=70, **FRIDGE_R), free("isl", "island", 98, 90, 60, 36))
    (f,) = hits(run(house, rules_dir=rules), "KIT-05", "WARN")
    assert "within 1 in of the 36.5 in line" in f["detail"] and f["values"]["near_line_in"] == 36.5


def test_the_skip_for_an_unrecorded_handle_side_names_which_side_falls_short(house):
    (s,) = hits(stretch_house(house, FR_NONE), "KIT-05", "SKIP")
    assert "falls short if the handle is on its left side, and it is enough if the handle is on its right side" in s["detail"]


def test_findings_values_dump_as_plain_yaml(house):
    res = lay(house, free("c0", "base-cabinet", 153, 132, 30, 24, rotation=180.5, wall="kitchen-w3"),
              free("s", "sink", 123, 132, 30, 24, rotation=180, wall="kitchen-w3"),
              free("c1", "base-cabinet", 93, 132, 30, 24, rotation=180, wall="kitchen-w3"))
    assert "numpy" not in yaml.safe_dump(res) and "!!python" not in yaml.safe_dump(res)         # a numpy float would raise
    assert all(type(v) in (int, float, str, bool, type(None), list, dict) for f in res["findings"] for v in f["values"].values())


# ---- review round 1 of KIT-09 to KIT-12

def test_kit10_sink_and_cooktop_set_into_one_island_edge_have_a_leg_along_it_that_cuts_nothing(house):
    isl = free("isl", "island", 84, 72, 80, 36)                                          # long edges at y = 54 and y = 90, x 44-124
    res = lay(house, isl, free("sink", "sink", 52, 62, 30, 22), free("ct", "cooktop", 116, 62, 30, 22),
              lf("fridge", "refrigerator", "w2", 14, 36, depth=30, height=70))
    assert not [h for h in hits(res, "KIT-10", "WARN") if "through_in" in h["values"]]       # the 64 in leg lies on the south edge
    res = lay(house, isl, free("sink", "sink", 52, 62, 30, 22), free("ct", "cooktop", 116, 82, 30, 22),
              lf("fridge", "refrigerator", "w2", 14, 36, depth=30, height=70))                # opposite edges: the leg crosses the island
    assert [h for h in hits(res, "KIT-10", "WARN") if "through_in" in h["values"]]


def test_kit10_an_island_scanned_as_two_boxes_is_one_island_with_one_warn_for_the_union(house):
    common = [lf("sink", "sink", "w3", 12, 36), lf("range", "range", "w3", 100, 30), lf("fridge", "refrigerator", "w2", 0, 36, depth=30, height=70)]
    one = lay(house, *common, free("isl", "island", 138, 70, 36, 24))
    two = lay(house, *common, free("isl", "island", 138, 64, 36, 12), free("isl2", "island", 138, 76, 36, 12))   # 12 in each, 24 in together
    cut = lambda res: [h for h in hits(res, "KIT-10", "WARN") if "through_in" in h["values"]]
    (a,), (b,) = cut(one), cut(two)
    assert a["values"]["through_in"] == pytest.approx(24) and b["values"]["through_in"] == pytest.approx(24)
    assert b["entities"] == ["kitchen-fridge", "kitchen-isl", "kitchen-isl2", "kitchen-sink"]
    assert not cut(lay(house, *common, free("isl", "island", 138, 64, 36, 12), free("isl2", "island", 138, 86, 36, 12)))   # not touching


@pytest.mark.parametrize("stools", [(56, 79, 108), (60, 84, 108)])
@pytest.mark.parametrize("width,overhang", [(72, 15), (60, 15), (72, 12)])
def test_kit12_an_island_scanned_as_two_boxes_gives_the_result_of_one_box(house, stools, width, overhang):
    seats = [stool(f"s{i}", x) for i, x in enumerate(stools)]
    left, right = 84 - width / 4, 84 + width / 4
    one = seat_island(width=width, overhang={"s": overhang})
    two = [free("isl", "island", left, 80, width / 2, 36, overhang={"s": overhang}),
           free("isl2", "island", right, 80, width / 2, 36, overhang={"s": overhang})]
    keep = lambda res: [(h["severity"], h["detail"], h["values"]) for h in hits(res, "KIT-12")]
    assert keep(seats_in(house, two, seats)) == keep(seats_in(house, [one], seats))


def test_kit12_surfaces_are_the_listed_table_and_desk_kinds_not_any_name_containing_table(house):
    def chairs_at(kind):
        table = {"id": "kitchen-tb", "kind": kind, "position": [120, 80], "width": 40, "depth": 28, "height": 30}      # south edge y = 66
        return seats_in(house, [], [table, stool("c1", 106, 60, "chair"), stool("c2", 134, 60, "chair"), stool("c3", 120, 60, "chair")])
    for kind in ("dining-table", "kitchen-table", "bar-table", "desk", "table"):
        assert hits(chairs_at(kind), "KIT-12", "WARN"), kind
    for kind in ("side-table", "end-table", "coffee-table", "console-table", "night-table", "tablecloth"):
        assert not hits(chairs_at(kind), "KIT-12"), kind


def test_kit11_a_cabinet_reaching_beyond_the_corner_square_is_between_and_one_inside_it_is_not(house):
    sink, rng = lf("sink", "sink", "w3", 80, 36), lf("range", "range", "w2", 60, 30, depth=26)
    ret = lf("ret", "base-cabinet", "w2", 100, 36)
    assert not hits(towers(house, sink, rng, ret, tall("t", "w3", 0)), "KIT-11")                      # 24 in: the corner square
    assert not hits(towers(house, sink, rng, ret, tall("t", "w3", 0, width=25)), "KIT-11")            # within join_gap_in of it
    (f,) = hits(towers(house, sink, rng, ret, tall("t", "w3", 0, width=48)), "KIT-11", "WARN")        # 48 in: reaches 24 in beyond it
    assert f["entities"][0] == "kitchen-t"


def test_kit11_a_wall_oven_in_its_tall_cabinet_is_part_of_the_tower_one_warn(house):
    sink, rng = lf("sink", "sink", "w3", 20, 36), lf("range", "range", "w3", 110, 30, depth=26)
    cabinet = tall("t", "w3", 70, width=30)
    oven = lf("oven", "wall-oven", "w3", 73, 24, height=30, mount_height=30)
    (f,) = hits(towers(house, sink, rng, cabinet, oven), "KIT-11", "WARN")
    assert f["entities"][0] == "kitchen-t"
    (g,) = hits(towers(house, sink, rng, oven), "KIT-11", "WARN")                                   # on its own it is the tower
    assert g["entities"][0] == "kitchen-oven"


@pytest.mark.parametrize("kind", ["tall-cabinet", "pantry", "freezer"])
def test_kit11_an_unrecorded_height_is_a_skip_for_a_tall_cabinet_a_pantry_and_a_freezer(house, kind):
    unit = {k: v for k, v in {**tall("t", "w3", 70), "kind": kind}.items() if k != "height"}
    res = towers(house, lf("sink", "sink", "w3", 20, 36), unit, lf("range", "range", "w3", 110, 30, depth=26))
    (f,) = hits(res, "KIT-11")
    assert f["severity"] == "SKIP" and f["values"] == {"missing": "height"}


def test_kit09_the_nearest_neighbour_on_a_side_is_the_one_reported(house):
    ret = lf("ret", "base-cabinet", "w2", 70, 44)                                  # x 144-168: its front line is 20 in from the dishwasher
    pen = free("pen", "peninsula", 134, 105, 12, 30)                               # x 128-140, y 90-120: 4 in from it, reaching the door strip
    base = [lf("sink", "sink", "w3", 100, 30), dwf(44)]                            # the dishwasher is x 100-124
    for order in ((ret, pen), (pen, ret)):
        (f,) = hits(lay(house, *base, *order), "KIT-09", "WARN")
        assert f["values"]["standing_in"] == pytest.approx(4) and f["entities"] == ["kitchen-dw", "kitchen-pen"]


def test_kit12_behind_the_seats_only_the_stretch_the_seats_use_counts(house):
    island = seat_island(overhang={"s": 15})                                      # x 48-120
    far = {"id": "kitchen-sideboard", "kind": "sideboard", "position": [114, 42], "width": 12, "depth": 12, "height": 36}     # y 36-48, x 108-120
    assert not hits(seats_in(house, [island], [stool("s1", 60), stool("s2", 84), far]), "KIT-12")      # the stools use x 52-92
    assert hits(seats_in(house, [island], [stool("s1", 60), stool("s2", 112), far]), "KIT-12", "WARN")  # one is in front of it


def test_kit12_behind_names_what_limits_it_and_takes_its_confidence(house):
    island = {**seat_island(overhang={"s": 15}), "prov": TAPED}
    seats = [{**s, "prov": TAPED} for s in THREE[:2]]
    board = {**sideboard(34), "prov": TAPED}
    (f,) = hits(seats_in(house, [island], [*seats, board]), "KIT-12", "WARN")
    assert f["values"]["confidence"] == "H" and "to the sideboard" in f["detail"] and f["entities"][-1] == "kitchen-sideboard"
    (f,) = hits(seats_in(house, [island], [*seats, sideboard(34)]), "KIT-12", "WARN")                  # a scanned sideboard pulls it down
    assert f["values"]["confidence"] == "M" and "tape check" not in f["detail"]
    (f,) = hits(seats_in(house, [island], [*seats, sideboard(35.5)]), "KIT-12", "WARN")
    assert "tape check" in f["detail"]
    res = seats_in(house, [island], seats)                                                             # nothing behind but the wall
    assert not [h for h in hits(res, "KIT-12", "WARN") if "to the sideboard" in h["detail"]]


def test_kit12_a_hinted_name_reads_the_side_before_the_name(house):
    counter = lf("bar", "counter", "w3", 20, 72, height=42, overhang={"s": 11})
    (f,) = hits(seats_in(house, [counter, lf("range", "range", "w3", 100, 30)], [stool("s1", 70, 112), stool("s2", 100, 112)]), "KIT-12", "WARN")
    assert "south side of the counter on wall W3" in f["detail"] and "'s south side" not in f["detail"]


def test_kit12_a_bad_behind_default_or_knee_key_is_a_rules_file_error_at_load(house, tmp_path):
    for change in ({"behind_default": "sprint"}, {"knee_depth_by_surface_height_in": {"tall": 12}},
                   {"behind_seat_in": {}}):
        rules = rules_with(tmp_path, "KIT-12", **change)
        with pytest.raises(cr.DataError, match="KIT-12") as err:
            cr.load_rules(rules)
        assert "internal error" not in str(err.value)
    assert cr.main([str(house), "--rules", str(rules_with(tmp_path, "KIT-12", behind_default="sprint"))]) == 2


@pytest.mark.parametrize("value,text", [(0.5, "about 1 in"), (12.5, "about 1 ft 1 in"), (24.5, "about 2 ft 1 in"), (1.5, "about 2 in")])
def test_ftin_rounds_half_up_not_to_even(value, text):
    assert cr.ftin(value) == text


def test_kit10_the_total_has_an_upper_limit_tape_note_only_when_it_is_over_the_line_and_within_the_tolerance(house, tmp_path):
    legs = the_legs(0, 66, 24)
    total = sum(legs)
    tri(house)
    near = run(house, rules_dir=rules_with(tmp_path, "KIT-10", max_sum_in=total - 0.5))
    (f,) = hits(near, "KIT-10", "WARN")
    assert "within 1 in of the" in f["detail"] and "tape check" in f["detail"]
    far = run(house, rules_dir=rules_with(tmp_path, "KIT-10", max_sum_in=total - 2))
    assert "tape check" not in hits(far, "KIT-10", "WARN")[0]["detail"]
    assert not hits(run(house, rules_dir=rules_with(tmp_path, "KIT-10", max_sum_in=total + 0.5)), "KIT-10", "WARN")


def test_kit09_to_kit12_read_their_values_from_the_rules_file(house, tmp_path):
    def rules(rule_id, **changes):
        sub = tmp_path / f"{rule_id}-{'-'.join(changes)}"
        sub.mkdir()
        return rules_with(sub, rule_id, **changes)
    # KIT-09: the distance and the standing space
    far = [lf("sink", "sink", "w3", 60, 36), dwf(96 + 20)]                                             # 20 in from the sink
    assert not hits(lay(house, *far), "KIT-09") and hits(run(house, rules_dir=rules("KIT-09", max_distance_to_sink_in=10)), "KIT-09", "WARN")
    ret = [lf("sink", "sink", "w3", 100, 30), dwf(44), lf("ret", "base-cabinet", "w2", 70, 44)]       # 20 in of standing space
    lay(house, *ret)
    assert hits(run(house), "KIT-09", "WARN") and not hits(run(house, rules_dir=rules("KIT-09", min_standing_space_in=19)), "KIT-09")
    # KIT-11: the tall and full-depth lines
    lay(house, lf("sink", "sink", "w3", 20, 36), tall("t", "w3", 70), lf("range", "range", "w3", 110, 30, depth=26))
    assert hits(run(house), "KIT-11", "WARN")
    assert not hits(run(house, rules_dir=rules("KIT-11", tall_min_in=90)), "KIT-11")
    assert not hits(run(house, rules_dir=rules("KIT-11", full_depth_min_in=30)), "KIT-11")
    # KIT-12: width per seat, the knee table, the reach
    edit_yaml(house / KITCHEN, lambda d: d.update(fixtures=[seat_island(width=60, overhang={"s": 15})], objects=list(THREE)))
    assert hits(run(house), "KIT-12", "WARN") and not hits(run(house, rules_dir=rules("KIT-12", width_per_seat_in=20)), "KIT-12")
    edit_yaml(house / KITCHEN, lambda d: d.update(fixtures=[seat_island(overhang={"s": 12})], objects=list(THREE[:2])))
    assert hits(run(house), "KIT-12", "WARN") and not hits(run(house, rules_dir=rules("KIT-12", knee_depth_by_surface_height_in={36: 12})), "KIT-12")
    edit_yaml(house / KITCHEN, lambda d: d.update(fixtures=[seat_island(width=60, overhang={"s": 15})], objects=[stool(f"s{i}", x, 40) for i, x in enumerate((60, 84, 108))]))
    assert hits(run(house), "KIT-12", "WARN")                                                           # the stools are 22 in from the edge
    assert not hits(run(house, rules_dir=rules("KIT-12", seat_reach_in=10)), "KIT-12")


def test_kit10_a_corner_fridge_has_the_same_front_point_whichever_wall_it_is_tagged_to(house, tmp_path):
    rules = rules_with(tmp_path, "KIT-10", max_sum_in=10)
    got = []
    for tag in ("kitchen-w3", "kitchen-w2", "kitchen-w1"):
        lay(house, lf("sink", "sink", "w3", 60, 36), lf("range", "range", "w3", 100, 30),
            free("fridge", "refrigerator", 150, 129, 36, 30, height=70, wall=tag))        # x 132-168, y 114-144: against the north wall
        got.append(add_up(run(house, rules_dir=rules)))
    for g in got[1:]:
        assert g["refrigerator_to_sink_in"] == pytest.approx(got[0]["refrigerator_to_sink_in"], abs=0.01)
    assert got[0]["refrigerator_to_sink_in"] == pytest.approx(math.dist((150, 114), (90, 120)), abs=0.01)    # the south-facing front


def test_kit12_a_union_takes_the_smallest_overhang_of_the_boxes_on_the_edge_and_ignores_boxes_behind(house):
    front = free("a", "island", 84, 80, 72, 36, overhang={"s": 15})                      # y 62-98, x 48-120
    behind = free("b", "island", 84, 116, 72, 36, overhang={"s": 5})                     # y 98-134: its south side is inside the union
    two = THREE[:2]
    assert not hits(seats_in(house, [behind, front], two), "KIT-12")                       # only the box on the edge speaks for it
    halves = [free("l", "island", 66, 80, 36, 36, overhang={"s": 15}), free("r", "island", 102, 80, 36, 36, overhang={"s": 11})]
    (f,) = hits(seats_in(house, halves, two), "KIT-12", "WARN")                          # both are on the edge: the worse one
    assert f["values"]["overhang_in"] == 11


def test_kit12_two_islands_are_told_apart_even_when_one_is_scanned_as_two_boxes(house):
    halves = [free("l", "island", 66, 80, 36, 36, overhang={"s": 11}), free("r", "island", 102, 80, 36, 36, overhang={"s": 11})]
    other = free("far", "island", 145, 125, 30, 30, overhang={"s": 15})
    (f,) = hits(seats_in(house, [*halves, other], THREE[:2]), "KIT-12", "WARN")
    assert not f["detail"].startswith("The island's")


def test_kit12_something_overlapping_the_edge_behind_the_seats_gives_no_clear_space_not_a_negative(house):
    (f,) = hits(seats_in(house, [seat_island(overhang={"s": 15})], [*THREE[:2], sideboard(-3)]), "KIT-12", "WARN")
    assert f["values"]["behind_in"] == 0


def test_kit09_to_kit12_values_are_plain_python_numbers(house):
    res = lay(house, lf("sink", "sink", "w3", 100, 30), dwf(44), lf("ret", "base-cabinet", "w2", 70, 44), tall("t", "w3", 40),
              lf("range", "range", "w3", 0, 30, depth=26), lf("fridge", "refrigerator", "w2", 0, 36, depth=30, height=70),
              seat_island(width=60, overhang={"s": 10}))
    found = [h for h in res["findings"] if h["rule"] in ("KIT-09", "KIT-10", "KIT-11", "KIT-12")]
    assert {h["rule"] for h in found} >= {"KIT-09", "KIT-10", "KIT-11"}
    for h in found:
        for key, v in h["values"].items():
            assert type(v) in (int, float, str, bool, list, dict, type(None)), (h["rule"], key, type(v))


# ---- review round 2 of KIT-09 to KIT-12

def two_box_island(dy=0.0, rot=0.0, overhang=15, width=60, **kw):
    """An island 120 in wide (x 12-132, y 62-98) scanned as two boxes; the east one `dy` in north and turned `rot` degrees."""
    ov = {"overhang": {"s": overhang}} if overhang is not None else {}
    return [free("isla", "island", 42, 80, width, 36, **ov, **kw), free("islb", "island", 102, 80 + dy, width, 36, rotation=rot, **ov, **kw)]


@pytest.mark.parametrize("xs", [(25, 50, 73, 98, 121), (22, 46, 71, 95, 119), (30, 54, 74, 100, 124)])
@pytest.mark.parametrize("dy,rot", [(0, 0), (1, 0), (0, 0.5), (0, 1.0), (1, 1.0), (1, -1.0), (0.5, -1.0), (-1, 1.0), (1, -0.5)])
def test_kit12_scan_noise_between_two_boxes_gives_the_aligned_box_result(house, xs, dy, rot):
    seats = [stool(f"s{i}", x) for i, x in enumerate(xs)]
    got = hits(seats_in(house, two_box_island(dy, rot), seats), "KIT-12")
    # five seats on 120 in: 24 in each, on one merged south side. A box turned the other way hides up to 0.3 in of its edge in the
    # other box, so that case may be a WARN a hair short of 24 in each (never a split side, a SKIP or another side)
    assert all(h["severity"] == "WARN" and h["values"]["side"] == "south" and h["values"]["seats"] == 5
               and h["values"]["edge_in"] >= 119.5 for h in got), (dy, rot, got)
    assert not got or rot < 0, (dy, rot)


def test_kit12_a_step_between_boxes_wider_than_the_join_gap_is_two_sides(house):
    res = seats_in(house, two_box_island(dy=3), [stool(f"s{i}", x) for i, x in enumerate((25, 50, 73, 98, 121))])
    got = hits(res, "KIT-12", "WARN")
    assert got and all("side seats" in h["detail"] for h in got)                                 # 60 in each for two or three seats: too tight


def test_kit12_no_side_shorter_than_the_facing_overlap_takes_a_seat(house):
    narrow = free("pen", "peninsula", 84, 80, 60, 4, overhang={"s": 15, "n": 15, "e": 15, "w": 15})       # 4 in deep: its ends are 4 in long
    res = seats_in(house, [narrow], [stool("s1", 46, 80)])                                            # off the west end
    assert not [h for h in hits(res, "KIT-12", "WARN") if "4 in" in h["detail"]]
    assert all(h["values"].get("side") != "west" for h in hits(res, "KIT-12"))


def test_kit12_a_seat_at_an_islands_corner_goes_to_the_side_it_faces(house):
    island = free("isl", "island", 72, 80, 120, 36, overhang={"s": 15, "w": 15, "e": 15})               # x 12-132, y 62-98
    seats = [stool(f"s{i}", x) for i, x in enumerate((10, 34, 58, 82, 106, 130))]                       # the end ones stand off the corners
    res = seats_in(house, [island], seats)
    (f,) = hits(res, "KIT-12")
    assert f["severity"] == "WARN" and f["values"]["side"] == "south" and f["values"]["seats"] == 6 and f["values"]["each_in"] == 20
    assert not [h for h in hits(res, "KIT-12") if h["values"].get("side") in ("west", "east")]


def test_kit12_a_union_is_one_surface_when_boxes_touch_only_at_a_corner_without_a_hull(house):
    a = free("a", "island", 60, 80, 36, 36, overhang={"s": 15})                                        # x 42-78, y 62-98
    b = free("b", "island", 96, 116, 36, 36, overhang={"s": 15})                                       # x 78-114, y 98-134: touches at (78, 98)
    house_, rooms = cr.load_model(SAMPLE)
    room = {**rooms["kitchen"], "fixtures": [a, b], "objects": []}
    ctx = cr.Ctx(room, {"kitchen": room}, cr.load_rules(ENGINE_ROOT / "rules"), house_, {}, 1.0)
    (grp,) = cr.touching_groups(ctx, [a, b])
    shape = cr.union_shape(ctx, grp)
    assert shape.geom_type == "Polygon" and shape.area < ctx.shapes[a["id"]].convex_hull.union(ctx.shapes[b["id"]]).convex_hull.area - 100
    assert shape.area >= ctx.shapes[a["id"]].area + ctx.shapes[b["id"]].area - 1


def test_boxes_group_when_they_touch_or_sit_within_the_join_gap_and_not_beyond_it(house):
    house_, rooms = cr.load_model(SAMPLE)
    def groups(gap):
        a = free("a", "island", 60, 80, 36, 36)
        b = free("b", "island", 96 + gap, 80, 36, 36)
        room = {**rooms["kitchen"], "fixtures": [a, b], "objects": []}
        ctx = cr.Ctx(room, {"kitchen": room}, cr.load_rules(ENGINE_ROOT / "rules"), house_, {}, 1.0)
        return len(cr.touching_groups(ctx, [a, b]))
    assert [groups(g) for g in (0, 0.5, 1.0, 1.5, 2.0, 3.0)] == [1, 1, 1, 2, 2, 2]


def test_kit12_the_knee_space_comes_from_boxes_with_a_seat_in_front_of_them_only(house):
    boxes = [free("l", "island", 66, 80, 36, 36, overhang={"s": 15}), free("r", "island", 102, 80, 36, 36, overhang={"s": 5})]
    assert not hits(seats_in(house, boxes, [stool("s1", 56), stool("s2", 76)]), "KIT-12")              # the stools are in front of the left box
    assert hits(seats_in(house, boxes, [stool("s1", 56), stool("s2", 96)]), "KIT-12", "WARN")           # one is in front of the right one


def halves(**kw):
    return [free("l", "island", 66, 80, 36, 36, overhang={"s": 15}, **kw), free("r", "island", 102, 80, 36, 36, overhang={"s": 15}, **kw)]


FOUR = [stool(f"s{i}", x) for i, x in enumerate((56, 72, 88, 104))]                                      # 72 in for four seats: 18 each


def test_kit12_a_union_is_checked_when_any_box_is_in_the_kitchen_and_names_every_box(house):
    left, right = halves()
    (f,) = hits(seats_in(house, [left, {**right, "zone": "kitchen-eat"}], FOUR), "KIT-12", "WARN")
    assert "seats 4 in 72 in" in f["detail"] and f["entities"][:3] == ["kitchen-l", "kitchen-r", "kitchen-s0"]
    assert hits(seats_in(house, [{**left, "zone": "kitchen-eat"}, right], FOUR), "KIT-12", "WARN")
    assert not hits(seats_in(house, [{**left, "zone": "kitchen-eat"}, {**right, "zone": "kitchen-eat"}], FOUR), "KIT-12")


def test_kit12_a_union_has_the_lowest_confidence_of_all_its_boxes(house):
    left, right = halves()
    taped = [{**s, "prov": TAPED} for s in FOUR]
    (f,) = hits(seats_in(house, [{**left, "prov": TAPED}, right], taped), "KIT-12", "WARN")
    assert f["values"]["confidence"] == "M"
    (f,) = hits(seats_in(house, [{**left, "prov": TAPED}, {**right, "prov": TAPED}], taped), "KIT-12", "WARN")
    assert f["values"]["confidence"] == "H"


def test_kit12_counters_on_different_walls_are_separate_surfaces_even_where_they_touch(house):
    a = lf("a", "counter", "w3", 0, 60, height=42, overhang={"s": 8})                                    # x 108-168, y 120-144: front y = 120
    b = lf("b", "counter", "w2", 100, 44, height=42, overhang={"w": 8})                                  # x 144-168, y 100-144: touches it
    (f,) = hits(seats_in(house, [a, b], [stool("s1", 120, 112), stool("s2", 134, 112)]), "KIT-12", "WARN")
    assert f["values"]["side"] == "south" and f["values"]["overhang_in"] == 8 and f["entities"][0] == "kitchen-a"


def test_kit12_behind_the_seats_a_box_of_the_same_surface_is_never_the_obstacle(house):
    front = free("a", "island", 84, 80, 72, 36, overhang={"s": 15})                                     # x 48-120, y 62-98
    wing = free("b", "island", 138, 62, 36, 72, overhang={"s": 15})                                     # x 120-156, y 26-98: runs on south
    seats = [stool("s1", 84), stool("s2", 116)]                                                         # the second reaches x 124
    res = seats_in(house, [front, wing], seats)
    assert not [h for h in hits(res, "KIT-12", "WARN") if "Behind" in h["detail"]]


def test_kit12_behind_an_item_flush_with_the_wall_is_named_before_the_wall(house):
    island = free("isl", "island", 84, 50, 72, 36, overhang={"s": 15})                                  # south edge y = 32
    board = {"id": "kitchen-sideboard", "kind": "sideboard", "position": [84, -6], "width": 60, "depth": 12, "height": 36}   # its face on y = 0
    (f,) = [h for h in hits(seats_in(house, [island], [stool("s1", 60, 24), stool("s2", 84, 24), board]), "KIT-12", "WARN") if "Behind" in h["detail"]]
    assert "to the sideboard" in f["detail"]


def test_kit11_a_wall_oven_housed_in_a_cabinet_is_part_of_it_but_one_barely_in_is_its_own_unit(house):
    sink, rng = lf("sink", "sink", "w3", 10, 30), lf("range", "range", "w3", 120, 30, depth=26)
    cabinet = tall("t", "w3", 70, width=30)
    inside = lf("oven", "wall-oven", "w3", 82, 24, height=30, mount_height=30)                          # 18 of its 24 in inside: 75 %
    (f,) = hits(towers(house, sink, rng, cabinet, inside), "KIT-11", "WARN")
    assert f["entities"] == ["kitchen-t", "kitchen-range", "kitchen-sink"]
    barely = lf("oven", "wall-oven", "w3", 90, 24, height=30, mount_height=30)                          # 10 of 24 in: 42 %, not housed
    (f,) = hits(towers(house, sink, rng, cabinet, barely), "KIT-11", "WARN")
    assert f["entities"][0] == "kitchen-oven" and "kitchen-t" in f["entities"]                      # a bank of two


def test_kit11_two_units_one_on_top_of_the_other_are_one_tower_with_the_lower_id(house):
    sink, rng = lf("sink", "sink", "w3", 10, 30), lf("range", "range", "w3", 120, 30, depth=26)
    (f,) = hits(towers(house, sink, rng, tall("u", "w3", 70), tall("t", "w3", 70)), "KIT-11", "WARN")
    assert f["entities"][0] == "kitchen-t" and "kitchen-u" not in f["entities"]


def test_kit11_two_abutting_tall_units_are_one_bank_with_one_warn(house):
    sink, rng = lf("sink", "sink", "w3", 10, 30), lf("range", "range", "w3", 120, 30, depth=26)
    (f,) = hits(towers(house, sink, rng, tall("t", "w3", 60), tall("u", "w3", 84)), "KIT-11", "WARN")
    assert f["entities"][0] == "kitchen-t" and "kitchen-u" in f["entities"]
    assert len(hits(towers(house, sink, rng, tall("t", "w3", 60), tall("u", "w3", 86)), "KIT-11", "WARN")) == 2    # 2 in apart: two units


def split_wall(bend):
    """The north wall split in two at its middle with the joint `bend` in off the line (walls w3 and w5)."""
    def change(d):
        d["zones"] = []
        d["polygon"] = [[0, 0], [168, 0], [168, 144], [84, 144 + bend], [0, 144]]
        walls = []
        for w in d["walls"]:
            w.pop("length", None)
            if w["id"] == "kitchen-w3":
                walls += [{**w, "from": [168, 144], "to": [84, 144 + bend]}, {**w, "id": "kitchen-w5", "from": [84, 144 + bend], "to": [0, 144]}]
            else:
                walls.append(w)
        d["walls"] = walls
        d["openings"] = [o for o in d["openings"] if o["wall"] != "kitchen-w3"]
    return change


@pytest.mark.parametrize("bend", [0.0001, 0.5, 1.0, 3.0])
def test_kit09_a_neighbour_across_a_straight_joint_is_in_the_dishwashers_own_run(house, bend):
    fx = [lf("sink", "sink", "w3", 24, 36), dwf(60), lf("fr", "refrigerator", "w5", 0, 36, depth=30, height=70)]
    lay(house, *fx)
    edit_yaml(house / KITCHEN, split_wall(bend))
    assert not [h for h in hits(run(house), "KIT-09") if "standing space" in h["detail"]]
    fx = [lf("fr", "refrigerator", "w3", 48, 36, depth=30, height=70), lf("dw", "dishwasher", "w5", 0, 24, height=34.5, door=DW_DOOR),
          lf("sink", "sink", "w5", 24, 36)]
    lay(house, *fx)
    edit_yaml(house / KITCHEN, split_wall(bend))
    assert not [h for h in hits(run(house), "KIT-09") if "standing space" in h["detail"]]


def test_kit09_the_dishwasher_in_a_corner_touching_an_empty_wall_has_its_run_beside_it(house):
    fx = [lf("dw", "dishwasher", "w3", 0, 24, height=34.5, door=DW_DOOR), lf("fr", "refrigerator", "w3", 24, 36, depth=30, height=70),
          lf("sink", "sink", "w3", 90, 30), lf("b1", "base-cabinet", "w3", 60, 30)]
    assert not [h for h in hits(lay(house, *fx), "KIT-09") if "standing space" in h["detail"]]


def test_kit10_a_30_by_34_corner_fridge_is_placed_on_its_true_face(house, tmp_path):
    rules = rules_with(tmp_path, "KIT-10", max_sum_in=10)
    for width, depth in ((30, 34), (36, 30), (33, 33)):
        lay(house, lf("fr", "refrigerator", "w2", 144 - width, width, depth=depth, height=70), lf("sink", "sink", "w3", 60, 36),
            lf("range", "range", "w3", 100, 30))
        got = add_up(run(house, rules_dir=rules))
        assert got["refrigerator_to_sink_in"] == pytest.approx(math.dist((168 - depth, 144 - width / 2), (90, 120)), abs=0.01), (width, depth)


def test_geom01_a_stool_pulled_in_under_a_table_is_exempt_but_not_one_overlapping_a_coffee_table(house):
    def overlap(kind):
        table = {"id": "kitchen-tb", "kind": kind, "position": [120, 80], "width": 40, "depth": 28, "height": 16 if "coffee" in kind else 30}
        seat = {"id": "kitchen-st", "kind": "stool", "position": [120, 66], "width": 16, "depth": 16, "height": 26}
        return [h for h in hits(seats_in(house, [], [table, seat]), "GEOM-01") if "stool" in h["detail"]]
    assert not overlap("dining-table") and not overlap("desk")
    for kind in ("coffee-table", "side-table", "console-table"):
        assert overlap(kind), kind


@pytest.mark.parametrize("change", [{"behind_seat_in": {"no_traffic": 32, "busy": 44}}, {"behind_default": "busy"},
                                    {"behind_seat_in": {"no_traffic": 32, "edge_past": 36}, "behind_default": "walk_past"},
                                    {"seat_reach_in": -5},
                                    {"behind_seat_in": {"no_traffic": 32, "edge_past": 36, "busy": 44}, "behind_default": "edge_past"}])
def test_kit12_values_that_make_no_sense_are_a_rules_file_error_at_load(house, tmp_path, change):
    with pytest.raises(cr.DataError, match="KIT-12"):
        cr.load_rules(rules_with(tmp_path, "KIT-12", **change))


def test_kit12_behind_a_union_has_the_lowest_confidence_of_every_box_seat_and_obstacle(house):
    left, right = halves()
    seats = [{**s, "prov": TAPED} for s in (stool("s0", 66), stool("s1", 88))]
    board = {**sideboard(34), "prov": TAPED}
    got = lambda boxes: [h for h in hits(seats_in(house, boxes, [*seats, board]), "KIT-12", "WARN") if "Behind" in h["detail"]]
    (f,) = got([{**left, "prov": TAPED}, right])
    assert f["values"]["confidence"] == "M"
    (f,) = got([{**left, "prov": TAPED}, {**right, "prov": TAPED}])
    assert f["values"]["confidence"] == "H"


# ---- landing rules, round 3 of review (continued)

def both_sides_house(house, door):
    """A sink, 18 in of counter, a fridge, 16 in of counter and a range: the fridge shares a short stretch on each side."""
    return lay(house, lf("c0", "base-cabinet", "w2", 0, 24), lf("s", "sink", "w2", 24, 24), lf("cr", "base-cabinet", "w2", 48, 18),
               lf("fr", "refrigerator", "w2", 66, 30, depth=30, height=70, **door), lf("c1", "base-cabinet", "w2", 96, 16),
               lf("r", "range", "w2", 112, 12), lf("c2", "base-cabinet", "w2", 124, 20))


def test_an_unrecorded_handle_side_that_falls_short_on_every_reading_is_a_warn_not_a_skip(house):
    res = both_sides_house(house, FR_NONE)
    assert not hits(res, "KIT-05", "SKIP")
    ws = [h for h in res["findings"] if "Whichever side the handle" in h["detail"]]
    assert len(ws) == 1 and "falls short" in ws[0]["detail"] and "16 in" in ws[0]["detail"] and "18 in" in ws[0]["detail"]
    assert "it is enough" not in ws[0]["detail"]
    assert "If the fridge on wall W2" in ws[0]["detail"] and "handle is on its left side" in ws[0]["detail"] and "handle is on its right side" in ws[0]["detail"]
    assert len(ws[0]["values"]["shortfalls"]) == 2 and {x["shared_in"] for x in ws[0]["values"]["shortfalls"]} == {16.0, 18.0}
    assert ws[0]["rule"] == "KIT-07"            # the rule of the larger need (the sink's 18 in side plus 12)


def test_the_skip_clause_about_the_other_side_appears_only_when_that_reading_really_passes(house):
    (s,) = hits(stretch_house(house, FR_NONE), "KIT-05", "SKIP")           # the other reading passes: the clause is said
    assert "it is enough if the handle is on its" in s["detail"]


def test_an_undercounter_fridge_beside_taller_counter_has_counter_over_it_as_a_carried_unit(house):
    res = lay(house, lf("uf", "refrigerator", "w2", 60, 24, height=34, **FRIDGE_R), lf("cr", "base-cabinet", "w2", 46, 14, height=36))
    assert not hits(res, "KIT-05", "WARN")


def test_a_not_in_run_skip_does_not_claim_where_the_item_stands(house):
    res = lay(house, free("ov", "wall-oven", 84, 100, 30, 24, height=30, mount_height=30))
    (s,) = hits(res, "KIT-14", "SKIP")
    assert "isn't in a run of counter the checker can read, so its landing area can't be judged" in s["detail"]
    assert "stands away" not in s["detail"]


def test_a_sink_is_not_level_filtered_only_a_cooking_surface_is(house):
    """KIT-07 counts every landing piece within the height range; the KIT-06 level filter doesn't apply to a sink."""
    res = lay(house, lf("sink", "sink", "w3", 60, 36, height=36), lf("cl", "base-cabinet", "w3", 96, 30, height=40.5),
              lf("cr", "base-cabinet", "w3", 30, 30, height=40.5))
    assert not hits(res, "KIT-07", "WARN")


def test_a_side_with_some_counter_and_a_dropped_one_beyond_it_reports_the_counter_it_has(house):
    res = lay(house, lf("r", "range", "w3", 60, 30), lf("cr", "base-cabinet", "w3", 52, 8), lf("hi", "base-cabinet", "w3", 32, 20, height=42))
    (f,) = hits(res, "KIT-06", "WARN")
    assert "8 in on its right" in f["detail"] and "isn't at the cooking surface's height" not in f["detail"]


def test_kit15_a_drawer_microwave_with_counter_enough_on_one_side_does_not_make_the_other_side_a_shared_need(house):
    door = {"door": {"type": "drawer", "swing_depth": 10}}
    res = micro_house(house, door, 20, 16)
    assert not [h for h in res["findings"] if h["rule"] in ("KIT-06", "KIT-15") and h["severity"] == "WARN"]


def test_kit15_a_drawer_microwave_warn_reads_its_best_side_for_the_tape_note(house):
    door = {"door": {"type": "drawer", "swing_depth": 10}}
    (f,) = hits(micro_house(house, door, 14.6, 5), "KIT-15", "WARN")
    assert "within 1 in of the 15 in line" in f["detail"]


def test_kit15_a_drawer_microwave_with_enough_counter_beside_it_adds_no_shared_stretch_need_on_its_other_side(house):
    door = {"door": {"type": "drawer", "swing_depth": 10}}
    fridge = lf("fr", "refrigerator", "w2", 14, 30, depth=30, height=70, door={"type": "french", "swing_depth": 20})
    res = micro_house(house, door, 20, 16, extra=[fridge])
    assert not [h for h in res["findings"] if h["severity"] == "WARN" and "kitchen-mw" in h["entities"]]      # (the fridge and the range still share a stretch)


@pytest.mark.parametrize("bend", [0.5, 2.93, 3.0])                      # 2.93 in over 84 in is a 2 degree split
def test_kit09_a_dishwasher_straddling_a_straight_joint_has_both_pieces_of_wall_as_its_own_run(house, bend):
    fx = [lf("sink", "sink", "w3", 0, 30), dwf(72), lf("fr", "refrigerator", "w5", 24, 36, depth=30, height=70)]
    lay(house, *fx)
    edit_yaml(house / KITCHEN, split_wall(bend))
    got = hits(run(house), "KIT-09")
    assert not [h for h in got if "standing space" in h["detail"]], got
    assert not [h for h in got if "round the corner" in h["detail"]], got


# ---- review round 3

@pytest.mark.parametrize("rotation, width, depth", [(90, 40, 20), (0, 20, 40)])
def test_kit09_a_peninsula_touching_the_dishwashers_wall_is_still_at_a_right_angle(house, rotation, width, depth):
    # dishwasher x 48-72 on the north wall; a peninsula x 80-100 whose end reaches the wall (y 104-144 either way round)
    res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96), free("pen", "peninsula", 90, 124, width, depth, rotation=rotation))
    (f,) = hits(res, "KIT-09", "WARN")
    assert f["values"]["standing_in"] == pytest.approx(8) and f["entities"] == ["kitchen-dw", "kitchen-pen"]
    assert "peninsula" in f["detail"] and ", round the corner" not in f["detail"]


def test_kit12_three_boxes_with_scan_noise_are_one_south_side_whatever_the_noise(house):
    import random
    rnd = random.Random(11)
    for trial in range(40):
        nb = rnd.choice((2, 3))
        width, x, boxes = 120 / nb, 12.0, []
        for k in range(nb):
            rot = rnd.choice((0, 0.5, -0.5, 1.0, -1.0)) if k else 0
            dy = rnd.uniform(-0.5, 0.5) if k else 0                  # a step of up to 1 in between boxes
            x += rnd.uniform(-0.5, 1.0) if k else 0
            boxes.append(free(f"i{k}", "island", x + width / 2, 80 + dy, width, 36, rotation=rot, overhang={"s": 15}))
            x += width
        seats = [stool(f"s{i}", 24 + 24 * i + rnd.uniform(-2, 2), 54 + rnd.uniform(-2, 2)) for i in range(5)]
        got = hits(seats_in(house, boxes, seats), "KIT-12")
        assert all(h["severity"] == "WARN" and h["values"]["side"] == "south" and h["values"]["seats"] == 5
                   and h["values"]["edge_in"] >= 118 for h in got), (trial, [(b["position"], b["rotation"]) for b in boxes], got)


def test_kit12_a_side_through_the_polygons_first_vertex_is_one_side_however_the_edges_start(house, monkeypatch):
    seats = [stool(f"s{i}", x) for i, x in enumerate((22, 42, 62, 82, 102, 122))]        # six seats on 120 in: 20 in each
    orig = cr.front_edges_of
    first = hits(seats_in(house, two_box_island(0.5, 1.0), seats), "KIT-12")
    assert len(first) == 1 and first[0]["values"]["seats"] == 6 and first[0]["values"]["edge_in"] == pytest.approx(120, abs=0.5)
    for shift in range(1, 8):
        monkeypatch.setattr(cr, "front_edges_of", lambda *a, k=shift: (lambda e: e[k % len(e):] + e[:k % len(e)])(orig(*a)))
        got = hits(seats_in(house, two_box_island(0.5, 1.0), seats), "KIT-12")
        assert [h["values"] for h in got] == [h["values"] for h in first], shift


def test_kit11_a_unit_overlapping_an_end_item_by_scan_noise_is_still_between(house):
    sink, rng = lf("sink", "sink", "w3", 20, 36), lf("range", "range", "w3", 110, 30, depth=26)      # the sink ends at 56
    for off in (54.8, 55.5):                                                                          # 1.2 in and 0.5 in into the sink
        assert hits(towers(house, sink, rng, tall("t", "w3", off, 24)), "KIT-11", "WARN"), off
    assert not hits(towers(house, sink, rng, tall("t", "w3", 40, 24)), "KIT-11", "WARN")              # its centre is in the sink end


@pytest.mark.parametrize("bend", [0.5, 4.0])
@pytest.mark.parametrize("off", [60, 70])
def test_kit11_a_split_wall_warns_like_the_one_wall_case_and_a_unit_on_the_kink_is_between(house, bend, off):
    sink, rng = lf("sink", "sink", "w3", 10, 36), lf("range", "range", "w5", 26, 30, depth=26)
    lay(house, sink, tall("t", "w3", off, 24), rng)
    edit_yaml(house / KITCHEN, split_wall(bend))
    assert hits(run(house), "KIT-11", "WARN"), (bend, off)


def test_kit12_knee_space_is_judged_box_by_box_against_each_boxs_own_height(house):
    seats = [stool("s0", 56), stool("s1", 72), stool("s2", 100)]                                       # fronting both boxes
    box = lambda name, x, height, ov: free(name, "island", x, 80, 36, 36, height=height, overhang={"s": ov})
    knee = lambda *boxes: [h for h in hits(seats_in(house, list(boxes), seats), "KIT-12", "WARN") if "knee" in h["detail"]]
    (f,) = knee(box("l", 66, 36, 14), box("r", 102, 42, 13))          # 36 in high needs 15 in: 1 short; 42 in needs 12: fine
    assert f["values"]["overhang_in"] == 14 and f["values"]["needs_in"] == 15 and f["values"]["surface_height_in"] == 36
    (f,) = knee(box("l", 66, 36, 13), box("r", 102, 42, 11))          # both short: the larger shortfall (2 in against 1 in) speaks
    assert f["values"]["overhang_in"] == 13 and f["values"]["needs_in"] == 15
    (f,) = knee(box("l", 66, 36, 14.5), box("r", 102, 42, 9))         # the shallower overhang is the larger shortfall here
    assert f["values"]["overhang_in"] == 9 and f["values"]["needs_in"] == 12
    assert not knee(box("l", 66, 36, 15), box("r", 102, 42, 12))


def test_kit10_a_multi_box_island_is_named_the_island_and_a_leg_along_corner_touching_boxes_cuts_nothing(house):
    common = [lf("sink", "sink", "w3", 12, 36), lf("range", "range", "w3", 100, 30), lf("fridge", "refrigerator", "w2", 0, 36, depth=30, height=70)]
    res = lay(house, *common, free("isl", "island", 138, 64, 36, 12), free("isl2", "island", 138, 76, 36, 12))
    (f,) = [h for h in hits(res, "KIT-10", "WARN") if "through_in" in h["values"]]
    assert "cuts 24 in through the island;" in f["detail"]
    # the leg runs x = 138; two boxes meet only at the corner (138, 72), each with an edge on the leg's line
    cut = lambda *boxes: [h for h in hits(lay(house, *common, *boxes), "KIT-10", "WARN") if "through_in" in h["values"]]
    assert not cut(free("isl", "island", 128, 66, 20, 12), free("isl2", "island", 148, 78, 20, 12))
    assert cut(free("isl", "island", 128, 66, 40, 12), free("isl2", "island", 148, 78, 40, 12))     # the same boxes across the leg


def split_wall_in_three(bend):
    """The north wall in three pieces (walls w3, w5 and w6): x 168-90, a 10 in middle piece 90-80, and x 80-0, each joint `bend` off line."""
    def change(d):
        d["zones"] = []
        d["polygon"] = [[0, 0], [168, 0], [168, 144], [90, 144 + bend], [80, 144 + bend], [0, 144]]
        walls = []
        for w in d["walls"]:
            w.pop("length", None)
            if w["id"] == "kitchen-w3":
                walls += [{**w, "from": [168, 144], "to": [90, 144 + bend]}, {**w, "id": "kitchen-w5", "from": [90, 144 + bend], "to": [80, 144 + bend]},
                          {**w, "id": "kitchen-w6", "from": [80, 144 + bend], "to": [0, 144]}]
            else:
                walls.append(w)
        d["walls"] = walls
        d["openings"] = [o for o in d["openings"] if o["wall"] != "kitchen-w3"]
    return change


@pytest.mark.parametrize("bend", [0.5, 3.0])
def test_kit09_a_neighbour_two_straight_joints_away_is_in_the_dishwashers_own_run(house, bend):
    # the dishwasher ends at x 90, the first joint; the fridge starts at x 80, on the third piece: 10 in apart, a deeper unit in line
    fx = [lf("sink", "sink", "w3", 0, 36), lf("dw", "dishwasher", "w3", 54, 24, height=34.5, door=DW_DOOR),
          lf("fr", "refrigerator", "w6", 0, 36, depth=30, height=70)]
    lay(house, *fx)
    edit_yaml(house / KITCHEN, split_wall_in_three(bend))
    assert not [h for h in hits(run(house), "KIT-09") if "standing space" in h["detail"]]


@pytest.mark.parametrize("swing,warns", [(0.5, False), (1.0, False), (1.5, True)])
def test_kit09_a_door_that_swings_no_further_than_the_scan_tolerance_has_no_strip_to_check(house, swing, warns):
    door = {"type": "drop-down", "swing_depth": swing}
    res = lay(house, lf("sink", "sink", "w3", 60, 36), dwf(96, door=door), free("pen", "peninsula", 90, 124, 20, 40, rotation=0))
    assert bool([h for h in hits(res, "KIT-09", "WARN") if "standing space" in h["detail"]]) is warns


def test_kit11_two_tall_units_half_an_inch_apart_are_one_bank_with_one_warn(house):
    sink, rng = lf("sink", "sink", "w3", 10, 30), lf("range", "range", "w3", 120, 30, depth=26)
    (f,) = hits(towers(house, sink, rng, tall("t", "w3", 60, 24), tall("u", "w3", 84.5, 24)), "KIT-11", "WARN")
    assert f["entities"][0] == "kitchen-t" and "kitchen-u" in f["entities"]


def test_kit11_a_range_scanned_66_in_high_between_the_sink_and_the_fridge_is_no_tall_unit(house):
    res = towers(house, lf("sink", "sink", "w3", 10, 30), lf("range", "range", "w3", 60, 30, depth=30, height=66),
                 lf("fridge", "refrigerator", "w3", 110, 36, depth=30, height=70))
    assert not hits(res, "KIT-11")


def chamfered_kitchen(house, ch):
    """The north-south sample kitchen with a chamfered corner `ch` in at (168, 0): a sink with counter either side."""
    def change(d):
        d["polygon"] = [[0, 0], [168 - ch, 0], [168, ch], [168, 144], [0, 144]]
        d["walls"] = [{"id": "kitchen-w1", "from": [0, 0], "to": [168 - ch, 0]}, {"id": "kitchen-w5", "from": [168 - ch, 0], "to": [168, ch]},
                      {"id": "kitchen-w2", "from": [168, ch], "to": [168, 144]}, {"id": "kitchen-w3", "from": [168, 144], "to": [0, 144]},
                      {"id": "kitchen-w4", "from": [0, 144], "to": [0, 0]}]
        d["openings"] = [{"id": "kitchen-w4-door1", "kind": "passage", "wall": "kitchen-w4", "offset": 36, "width": 36, "height": 80, "to": "dining"}]
        d["zones"] = []
        d["objects"] = []
        d["fixtures"] = [
            free("c1", "base-cabinet", 100, 12, 20, 24, rotation=0, wall="kitchen-w1"), free("s", "sink", 125, 12, 30, 24, rotation=0, wall="kitchen-w1"),
            free("c0", "base-cabinet", (140 + 168 - ch) / 2, 12, 28 - ch, 24, rotation=0, wall="kitchen-w1"),
            free("c2", "base-cabinet", 156, (ch + 50) / 2, 50 - ch, 24, rotation=90, wall="kitchen-w2")]
    edit_yaml(house / KITCHEN, change)
    return run(house)


@pytest.mark.parametrize("ch", [0, 4, 6])
def test_a_small_chamfer_between_two_counters_gives_no_false_sink_warn(house, ch):
    res = chamfered_kitchen(house, ch)
    assert not hits(res, "KIT-07", "WARN")
    assert all("24 in deep at its shallowest" in h["detail"] for h in hits(res, "KIT-08", "WARN"))


# ---- landing rules, round 4 of review

@pytest.mark.parametrize("height,note", [(33.5, True), (33.01, True), (32.5, False), (30.0, False)])
def test_kit06_tape_note_for_a_counter_dropped_below_a_cooktop_by_less_than_the_scan_tolerance(house, height, note):
    """A cooktop at 36 in keeps counter down to 36 - 1 - 1 = 34 in; one a hair under that is within the scan tolerance of it."""
    res = lay(house, lf("ct", "cooktop", "w3", 60, 30, height=2, mount_height=34), lf("cl", "base-cabinet", "w3", 90, 20, height=height),
              lf("cr", "base-cabinet", "w3", 40, 8, height=36))
    (f,) = hits(res, "KIT-06", "WARN")
    assert ("a tape check of both would settle it" in f["detail"]) is note


def test_kit06_names_the_first_dropped_counter_that_is_not_a_dishwasher_or_wine_cooler(house):
    res = lay(house, lf("ct", "cooktop", "w3", 60, 30, height=2, mount_height=34), lf("dw", "dishwasher", "w3", 90, 20, height=34),
              lf("cl", "base-cabinet", "w3", 110, 20, height=37.5), lf("cr", "base-cabinet", "w3", 40, 8, height=36))
    (f,) = hits(res, "KIT-06", "WARN")
    assert "the 37.5 in high counter there" in f["detail"] and "a tape check of both would settle it" in f["detail"]


def test_kit06_tape_note_looks_at_the_confidence_of_the_dropped_counter_too(house):
    def case(dropped_prov):
        extra = {"prov": dropped_prov} if dropped_prov else {}
        return lay(house, lf("ct", "cooktop", "w3", 60, 30, height=2, mount_height=34, prov=TAPED), lf("cr", "base-cabinet", "w3", 40, 8, height=36, prov=TAPED),
                   lf("cl", "base-cabinet", "w3", 90, 20, height=37.5, **extra))
    (f,) = hits(case(None), "KIT-06", "WARN")                 # the dropped counter is only scanned: the note
    assert "a tape check of both would settle it" in f["detail"]
    (f,) = hits(case(TAPED), "KIT-06", "WARN")                # everything taped: none
    assert "a tape check" not in f["detail"]


def test_kit06_names_the_dropped_counter_nearest_the_cooking_surface(house):
    res = lay(house, lf("ct", "cooktop", "w3", 60, 30, height=2, mount_height=34), lf("cl", "base-cabinet", "w3", 90, 20, height=37.5),
              lf("cm", "base-cabinet", "w3", 110, 20, height=42), lf("cr", "base-cabinet", "w3", 40, 8, height=36))
    (f,) = hits(res, "KIT-06", "WARN")
    assert "the 37.5 in high counter there" in f["detail"]


# --- end-of-phase review (Phases 3-4)

def test_door01_a_swing_with_no_hinge_is_a_skip(house):
    # `into` alone isn't a recorded swing: the arc needs the hinge side too. The schema doesn't require the hinge (a data
    # repo may hold such doors from earlier captures), so the checker says what is missing instead of guessing.
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1").update(swing={"into": "this-room"}))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "SKIP" and "isn't recorded" in f["detail"] and f["values"]["missing"] == "swing"


def test_a_value_exactly_the_tolerance_from_the_line_gets_the_tape_note():
    rule = {"min_in": 30, "ideal_in": 36}
    for value in (32, 28, 34, 38):                                  # exactly 2 in from the 30 or the 36 line
        note = cr.tolerance_note(rule, value, "M", 2)
        assert note is not None and "within 2 in" in note[0], value
    assert cr.tolerance_note(rule, 32.01, "M", 2) is None and cr.tolerance_note(rule, 31.99, "M", 2)
    assert cr.tolerance_note(rule, 39, "M", 2) is None
    assert cr.tolerance_note(rule, 32, "H", 2) is None
