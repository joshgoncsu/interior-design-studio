"""Rules checker (SPEC §8): framework, output, exit codes, and KIT-01 to KIT-04, KIT-13, DOOR-01, GEOM-01,
CIRC-01 and WIN-01 (pass, fail and skip cases). Synthetic data only: sample-house/ and edited copies of it."""

import json
import re
import subprocess
import sys

import pytest
import yaml

import check_rules as cr
from conftest import ENGINE_ROOT, SAMPLE, edit_yaml, measured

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
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"room", "findings", "summary"} and out["room"] == "kitchen"
    rules = cr.load_rules(ENGINE_ROOT / "rules")
    assert out["findings"]
    for f in out["findings"]:
        assert set(f) == {"severity", "rule", "detail", "entities", "values", "source"}
        assert f["severity"] in cr.SEVERITIES and f["rule"] in rules
        assert isinstance(f["entities"], list) and isinstance(f["values"], dict) and f["source"]
    s = out["summary"]
    assert s["errors"] == 0 and s["warnings"] == 1 and s["skipped"] == 1
    assert {"KIT-01", "KIT-13", "DOOR-01", "WIN-01"} <= set(s["rules_checked"])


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


def test_a_rule_with_no_checker_yet_emits_nothing(house, tmp_path):
    # part 1b rules are in the table but not built: nothing for them, not even a SKIP
    ids = {f["rule"] for f in run(house)["findings"]}
    assert not any(r in ids for r in [f"KIT-{i:02d}" for i in range(5, 13)] + ["KIT-14", "KIT-15"])
    only_general = tmp_path / "rules"
    only_general.mkdir()
    (only_general / "general.yaml").write_text((ENGINE_ROOT / "rules/general.yaml").read_text())
    res = run(house, rules_dir=only_general)
    assert not [f for f in res["findings"] if f["rule"].startswith("KIT-")]
    assert "KIT-01" not in res["summary"]["rules_checked"]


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
    assert f["values"]["clear_in"] == 24 and "passage to dining" in f["detail"]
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


# --------------------------------------------------------------------------- KIT-04

def set_passage_width(house, width):
    edit_yaml(house / KITCHEN, lambda d: next(o for o in d["openings"] if o["id"] == "kitchen-w4-door1").update(width=width))


def test_kit04_pass_at_32_and_fail_at_30(house):
    assert not hits(run(house), "KIT-04")
    set_passage_width(house, 30)
    (f,) = hits(run(house), "KIT-04")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 30 and "passage to dining" in f["detail"]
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


def test_kit13_two_appliance_doors_colliding(house):
    # the range (drop-down, 20 in) and a dishwasher moved to face each other across 30 in
    def move(d):
        fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": 20})
        d["fixtures"].append({"id": "kitchen-dw2", "kind": "dishwasher", "position": [127, 75], "rotation": 90,
                              "width": 24, "depth": 24, "height": 34.5, "door": {"type": "drop-down", "swing_depth": 24}})
    edit_yaml(house / KITCHEN, move)
    res = run(house)
    assert any(set(f["entities"]) == {"kitchen-range", "kitchen-dw2"} for f in hits(res, "KIT-13", "ERROR"))


def test_kit13_appliance_door_against_the_entry_door_swing(house):
    def add_door(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 112, "width": 32,
                              "height": 80, "swing": {"into": "this-room", "hinge": "right"}, "to": "exterior"})
    edit_yaml(house / KITCHEN, add_door)
    res = run(house)
    errors = hits(res, "KIT-13", "ERROR")
    assert any("kitchen-w1-door2" in f["entities"] and "swing of the door" in f["detail"] for f in errors)


def test_kit13_overlap_inside_the_tolerance_is_info(house):
    # island 0.6 in into the range's open door
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-range").update(door={"type": "drop-down", "swing_depth": 40.6}))
    (f,) = hits(run(house), "KIT-13")
    assert f["severity"] == "INFO" and "scan tolerance" in f["detail"]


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


def test_door01_thin_touch_is_info(house):
    # the crate pokes 0.6 in past the open leaf's edge (x = 40, the hinge end of the sample's door)
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(blocker(position=[42.2, 15], width=5.6, depth=10)))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "INFO" and "scan tolerance" in f["detail"] and f["values"]["overlap_in"] == 0.6


def test_door01_swing_to_the_other_side_checks_that_room(house):
    def door_into_dining(d):
        d["openings"] = [o for o in d["openings"] if o["id"] != "kitchen-w4-door1"]
        d["openings"].append({"id": "kitchen-w4-door1", "kind": "door", "wall": "kitchen-w4", "offset": 36, "width": 36,
                              "height": 80, "swing": {"into": "other-side", "hinge": "left"}, "to": "dining"})
    edit_yaml(house / KITCHEN, door_into_dining)
    edit_yaml(house / "rooms/dining.yaml", lambda d: d["objects"].append(
        {"id": "dining-planter", "kind": "planter", "position": [-14, 90], "width": 12, "depth": 12, "height": 30}))
    (f,) = hits(run(house), "DOOR-01")
    assert f["severity"] == "ERROR" and "planter" in f["detail"] and "in dining" in f["detail"]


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
    assert "scan is probably off there (the scan review asks about it)" in f["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0


def test_planned_sources_are_defined_in_one_place_and_the_schema_has_proposal():
    assert cr.PLANNED_SRC == {"proposal", "scenario"} and not cr.PLANNED_SRC & cr.AS_BUILT_SRC
    enum = json.loads((ENGINE_ROOT / "schema/common.schema.json").read_text())["$defs"]["src"]["enum"]
    assert "proposal" in enum and cr.AS_BUILT_SRC <= set(enum)


def test_an_item_whose_room_is_a_proposal_counts_as_planned(house):
    # no item-level prov: the item takes its room's, so a scenario room's items are all planned
    edit_yaml(house / KITCHEN, lambda d: (d["objects"].append(planter(prov=None)), d["prov"].update(src="proposal")))
    assert hits(run(house), "GEOM-01", "ERROR")


def test_geom01_overlap_within_scan_tolerance_is_info(house):
    # planter's left edge 0.6 in inside the island's east end (x = 102)
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(planter(position=[101.6 + 5, 60])))
    (f,) = hits(run(house), "GEOM-01")
    assert f["severity"] == "INFO" and "scan tolerance" in f["detail"]
    assert cr.main([str(house), "--room", "kitchen"]) == 0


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
    edit_yaml(house / KITCHEN, lambda d: d["objects"][-1].update(position=[4.4, 20]))      # 0.6 in out
    res = run(house)
    assert [f["severity"] for f in hits(res, "GEOM-01")] == ["INFO"]


# --------------------------------------------------------------------------- CIRC-01

def test_circ01_clear_route_has_no_finding():
    assert not hits(run(SAMPLE), "CIRC-01")


def test_circ01_narrowed_route_is_a_warn(house):
    set_island(house, position=[60, 60])            # 30 in corridor, doorways are 32 and 36 wide
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "WARN" and f["values"]["clear_in"] == 30
    assert {"kitchen-w4-door1", "kitchen-w1-door1"} <= set(f["entities"]) and "narrows to 30 in between the island" in f["detail"]


def test_circ01_blocked_route_is_an_error(house):
    edit_yaml(house / KITCHEN, lambda d: d["objects"].append(
        {"id": "kitchen-partition", "kind": "partition", "position": [84, 32], "width": 168, "depth": 4, "height": 72}))
    (f,) = hits(run(house), "CIRC-01")
    assert f["severity"] == "ERROR" and "blocked" in f["detail"]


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
    assert errors and "covers 36 in of" in errors[0]["detail"] and errors[0]["entities"][1] == "kitchen-tall"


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
    edit_yaml(house / KITCHEN, lambda d: fx(d, "kitchen-sink").update(depth=25.5))
    (f,) = hits(run(house), "WIN-01")
    assert "tape check" in f["detail"]


# --------------------------------------------------------------------------- CIRC-01: pinch points

def clear_room(d):
    d["fixtures"], d["objects"] = [], []


def test_circ01_route_exactly_as_wide_as_its_doorway_is_fine(house):
    # 31.5 in doorway, 31.5 in corridor beside the island: the narrow door is KIT-04's business, not CIRC-01's
    def narrow(d):
        next(o for o in d["openings"] if o["id"] == "kitchen-w1-door1")["width"] = 31.5
        next(o for o in d["openings"] if o["id"] == "kitchen-w4-door1")["width"] = 31.5
        fx(d, "kitchen-island").update(position=[56.65, 60])
    edit_yaml(house / KITCHEN, narrow)
    res = run(house)
    assert not hits(res, "CIRC-01")
    assert hits(res, "KIT-04")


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
    assert f["detail"].count("partition") >= 2 and "Routes between these doorways" in f["detail"]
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
                              "swing": {"into": "this-room", "hinge": "left"}})
    edit_yaml(house / KITCHEN, two_doors)
    ctx = cr.Ctx(cr.load_model(house)[1]["kitchen"], cr.load_model(house)[1], {}, {}, {}, 1.0)
    names = {o["id"]: ctx.opening_name(o) for o in ctx.openings if o["kind"] == "door"}
    assert names["kitchen-w1-door1"] != names["kitchen-w1-door2"]
    assert "the 32-in one" in names["kitchen-w1-door1"] and "the 36-in one" in names["kitchen-w1-door2"]


def test_two_same_width_doors_are_told_apart_left_and_right_as_you_face_the_wall(house):
    def two_doors(d):
        d["openings"].append({"id": "kitchen-w1-door2", "kind": "door", "wall": "kitchen-w1", "offset": 100, "width": 32,
                              "swing": {"into": "this-room", "hinge": "left"}})
    edit_yaml(house / KITCHEN, two_doors)
    rooms = cr.load_model(house)[1]
    ctx = cr.Ctx(rooms["kitchen"], rooms, {}, {}, {}, 1.0)
    names = {o["id"]: ctx.opening_name(o) for o in ctx.openings if o["kind"] == "door"}
    # facing the south wall from inside, east is on the left: the door at x 100 is the left one
    assert "the right one as you face the wall" in names["kitchen-w1-door1"]
    assert "the left one as you face the wall" in names["kitchen-w1-door2"]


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
    assert "the 20-in one" in " ".join(f["detail"] for f in geom) or "from the corner" in " ".join(f["detail"] for f in geom)
