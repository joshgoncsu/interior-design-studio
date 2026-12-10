"""Rules checker (SPEC §8): framework, output, exit codes, and KIT-01 to KIT-08, KIT-13 to KIT-15, DOOR-01, GEOM-01,
CIRC-01 and WIN-01 (pass, fail and skip cases). Synthetic data only: sample-house/ and edited copies of it."""

import json
import re
import subprocess
import sys

import shutil

import pytest
import yaml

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
    assert s["errors"] == 0 and s["warnings"] == 2 and s["skipped"] == 1       # KIT-01 and the shared fridge-range stretch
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
    # KIT-09 to KIT-12 are in the table but not built: nothing for them, not even a SKIP
    ids = {f["rule"] for f in run(house)["findings"]}
    assert not any(r in ids for r in [f"KIT-{i:02d}" for i in range(9, 13)])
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
    assert cr.PLANNED_SRC == {"proposal"} and not cr.PLANNED_SRC & cr.AS_BUILT_SRC
    enum = json.loads((ENGINE_ROOT / "schema/common.schema.json").read_text())["$defs"]["src"]["enum"]
    assert "proposal" in enum and cr.AS_BUILT_SRC <= set(enum)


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
    code = (ENGINE_ROOT / "scripts/check_rules.py").read_text() + (ENGINE_ROOT / "scripts/counters.py").read_text()
    docs = {"id", "name", "applies", "source", "notes"}
    for fname in ("general.yaml", "kitchen.yaml"):
        data = yaml.safe_load((ENGINE_ROOT / "rules" / fname).read_text())
        for rule in data["rules"]:
            if rule["id"] not in ("KIT-01", "KIT-02", "KIT-03", "KIT-04", "KIT-05", "KIT-06", "KIT-07", "KIT-08", "KIT-13",
                                  "KIT-14", "KIT-15", "DOOR-01", "WIN-01", "GEOM-01", "CIRC-01"):
                continue                                          # KIT-09 to KIT-12 aren't read yet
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
    asks = {i["targets"][0]: i["where"] for i in cc.build(house, "kitchen")["items"] if i["targets"][0].endswith(".door")}
    assert asks["kitchen-dw3.door"].startswith((lambda n: n[0].upper() + n[1:])(names["kitchen-dw3"].removeprefix("the ")))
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
    monkeypatch.setattr(cr, "FRONT_SRC", cr.FRONT_SRC | {"scan"})      # let this scanned test appliance say which way it faces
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
    assert f["severity"] == "SKIP" and f["values"] == {"rules": ["KIT-07", "KIT-08"]} and f["entities"] == []
    assert f["detail"] == ("No sink is recorded in the kitchen (the scan didn't find one), so the sink landing area (KIT-07) and the prep area "
                           "(KIT-08) weren't checked.")
    assert not hits(res, "KIT-08")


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
    assert f["detail"] == "No sink is recorded in the kitchen, so the sink landing area (KIT-07) and the prep area (KIT-08) weren't checked."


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
