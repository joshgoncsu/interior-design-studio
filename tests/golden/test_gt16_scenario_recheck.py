"""GT-16 (SPEC §11.1): re-check after an edit. On the synthetic sample house, an option that sets a base cabinet into the
island aisle gives a new ERROR naming the planned cabinet; an option that adds counter along a free wall gives no new
ERROR; a patch naming a missing ID is refused (exit 2) and leaves the model byte-for-byte unchanged.

The sample kitchen's island stands at x 42..102, y 42..78 with the range's aisle on its east side (x 102..142). The
free wall stretch is the west wall (kitchen-w4) between the north run's corner cabinet and the passage: 12 in at
offset 24 (y 108..120), clear of the island, the door arc and every aisle.
"""

import json
import shutil

import scenario as sc

OPTION = {"title": "t", "rationale": "r", "decisions_considered": [], "decisions_note": "no decisions apply to this synthetic test",
          "expected_findings": [], "structural": []}
AISLE_CABINET = {"list": "fixtures", "id": "kitchen-base-aisle", "kind": "base-cabinet", "position": [122, 60],
                 "rotation": 90, "width": 24, "depth": 24, "height": 36}
FREE_WALL_COUNTER = {"list": "fixtures", "id": "kitchen-base-w1", "kind": "base-cabinet", "wall": "kitchen-w4",
                     "offset": 24, "width": 12, "depth": 24, "height": 36}
PROPOSAL = {"room": "kitchen", "scenario": "gt16", "options": [
    {**OPTION, "id": "gt16-aisle", "patch": {"add": [AISLE_CABINET], "remove": [], "change": []}},
    {**OPTION, "id": "gt16-free-wall", "patch": {"add": [FREE_WALL_COUNTER], "remove": [], "change": []}},
    {**OPTION, "id": "gt16-ghost", "patch": {"add": [], "remove": ["kitchen-no-such-cabinet"], "change": []}},
]}


def recheck(capsys, model, base, tmp_path, option):
    prop = tmp_path / "proposal.json"
    prop.write_text(json.dumps(PROPOSAL))
    assert sc.main(["apply", str(model), "--proposal", str(prop), "--option", option, "--date", "2026-12-11"]) == 0
    capsys.readouterr()
    rc = sc.main(["check", str(model), "--base", str(base), "--format", "json"])
    kitchen = next(r for r in json.loads(capsys.readouterr().out) if r["room"] == "kitchen")
    return rc, kitchen


def test_gt16_cabinet_in_the_island_aisle_gives_a_new_error_naming_it(capsys, house, tmp_path):
    scen = tmp_path / "scenario"
    shutil.copytree(house, scen)
    rc, kitchen = recheck(capsys, scen, house, tmp_path, "gt16-aisle")
    errors = [f for f in kitchen["new"] if f["severity"] == "ERROR"]
    assert rc == 1 and errors
    assert all(f["planned"] for f in errors)
    assert any("kitchen-base-aisle" in f["entities"] and f["rule"] == "KIT-01" for f in errors)
    # the oven-door aisle line is the same finding as before (its tape target comes and goes): it is not new
    assert len(kitchen["new"]) == 3 and kitchen["gone"] == [] and kitchen["changed"] == [] and kitchen["unchanged"] == 5


def test_gt16_counter_along_a_free_wall_gives_no_new_error(capsys, house, tmp_path):
    scen = tmp_path / "scenario"
    shutil.copytree(house, scen)
    rc, kitchen = recheck(capsys, scen, house, tmp_path, "gt16-free-wall")
    assert rc == 0
    assert [f for f in kitchen["new"] if f["severity"] == "ERROR"] == []
    assert [c for c in kitchen["changed"] if c["after"]["severity"] == "ERROR"] == []


def test_gt16_a_patch_naming_a_missing_id_is_refused_and_changes_nothing(capsys, house, tmp_path):
    before = {p: p.read_bytes() for p in house.rglob("*") if p.is_file()}
    prop = tmp_path / "proposal.json"
    prop.write_text(json.dumps(PROPOSAL))
    rc = sc.main(["apply", str(house), "--proposal", str(prop), "--option", "gt16-ghost"])
    out = capsys.readouterr()
    assert rc == 2 and "kitchen-no-such-cabinet" in out.err and out.err.count("\n") == 1
    assert {p: p.read_bytes() for p in house.rglob("*") if p.is_file()} == before
