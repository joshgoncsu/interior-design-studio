"""Viewer snapshot builder (SPEC §7.3): geometry ready to draw, provenance on every value."""

import json
import shutil

import pytest
import yamlio
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from shapely.geometry import Point, Polygon

import build_snapshot as bs
from conftest import ENGINE_ROOT, SAMPLE, edit_yaml

SCHEMAS = [json.loads(p.read_text()) for p in sorted((ENGINE_ROOT / "schema").glob("*.schema.json"))]
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in SCHEMAS)
SNAPSHOT_SCHEMA = json.loads((ENGINE_ROOT / "schema/viewer-snapshot.schema.json").read_text())


def snap(model=SAMPLE):
    return bs.build(model, built="2026-01-12")


def room(s, rid):
    return next(r for f in s["floors"] for r in f["rooms"] if r["id"] == rid)


def item(r, iid):
    return next(i for i in r["items"] if i["id"] == iid)


def test_sample_snapshot_matches_its_schema():
    v = Draft202012Validator(SNAPSHOT_SCHEMA, registry=REGISTRY, format_checker=FormatChecker())
    errors = [f"{list(e.absolute_path)}: {e.message}" for e in v.iter_errors(snap())]
    assert errors == []


def test_taped_values_win_and_others_inherit_the_room_provenance():
    k = room(snap(), "kitchen")
    assert k["ceiling"]["src"] == bs.TAPE and k["ceiling"]["conf"] == "H"
    w1 = next(w for w in k["walls"] if w["id"] == "kitchen-w1")
    assert (w1["length"]["v"], w1["length"]["conf"]) == (168.12, "H")
    w2 = next(w for w in k["walls"] if w["id"] == "kitchen-w2")     # taped in the session file only
    assert (w2["length"]["v"], w2["length"]["src"], w2["length"]["conf"]) == (143.75, bs.TAPE, "H")
    w4 = next(w for w in k["walls"] if w["id"] == "kitchen-w4")     # never taped: geometry, room provenance
    assert (w4["length"]["v"], w4["length"]["conf"], w4["length"]["ref"]) == (144.0, "M", "ev-scan-sample")
    isl = item(k, "kitchen-island")
    assert isl["dims"]["width"]["ref"] == "ev-scan-sample" and isl["conf"] == "M"


def test_island_clearances_use_the_taped_aisle_once_measured():
    isl = item(room(snap(), "kitchen"), "kitchen-island")
    by_target = {c["target"]: c["value"] for c in isl["clearances"]}
    north = by_target["kitchen:island-north-aisle"]
    assert (north["v"], north["src"], north["conf"]) == (42.0, bs.TAPE, "H")
    east = by_target["kitchen:island-east-aisle"]
    assert (east["v"], east["src"]) == (40.0, bs.DERIVED)


def test_wall_normals_point_out_of_the_room():
    for f in snap()["floors"]:
        for r in f["rooms"]:
            poly = Polygon(r["outline"])
            for w in r["walls"]:
                mx, my = (w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2
                assert not poly.contains(Point(mx + 2 * w["out"][0], my + 2 * w["out"][1])), w["id"]
                assert poly.contains(Point(mx - 2 * w["out"][0], my - 2 * w["out"][1])), w["id"]


def test_wall_mounted_fixtures_sit_on_their_wall_inside_the_room():
    k = room(snap(), "kitchen")
    sink = item(k, "kitchen-sink")          # wall w3 runs west along y = 144; 24 in deep
    ys = sorted({p[1] for p in sink["footprint"]})
    assert ys == [120.0, 144.0]
    assert Polygon(k["outline"]).buffer(0.01).covers(Polygon(sink["footprint"]))
    upper = item(k, "kitchen-wall-n2")
    assert (upper["z0"], upper["z1"]) == (54.0, 84.0)


def test_missing_height_is_drawn_with_a_default_but_flagged(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["objects"][0].pop("height"))
    stool = item(room(snap(house), "kitchen"), "kitchen-stool-1")
    assert stool["dims"]["height"] is None and stool["height_known"] is False
    assert stool["z1"] == bs.OBJECT_HEIGHT


def test_checklist_only_for_rooms_with_a_kitchen_zone_and_links_to_model_ids():
    s = snap()
    assert set(s["checklists"]) == {"kitchen"}
    items = s["checklists"]["kitchen"]["items"]
    assert 1 <= len(items) <= 10
    for it in items:
        # an entity-field target names its entity; only room-level targets fall back to the room
        expected = {t.split(".", 1)[0] for t in it["targets"] if "." in t}
        if expected:
            assert set(it["entities"]) == expected, it
        else:
            assert it["entities"], it
    aisle = next(it for it in items if it["targets"][0].endswith("-aisle"))
    assert aisle["entities"] == ["kitchen-island", "kitchen-range"]


def test_island_ids_without_the_room_prefix_keep_their_clearances(house):
    def rename(d):
        for f in d["fixtures"]:
            if f["id"] == "kitchen-island":
                f["id"] = "island-1"
    edit_yaml(house / "rooms/kitchen.yaml", rename)
    s = snap(house)
    isl = item(room(s, "kitchen"), "island-1")
    assert isl["clearances"] and all(c["target"].startswith("kitchen:island-1-") for c in isl["clearances"])
    aisle = next(it for it in s["checklists"]["kitchen"]["items"] if it["targets"][0].endswith("-aisle"))
    assert aisle["entities"][0] == "island-1"


def test_rotated_freestanding_footprint(house):
    def turn(d):
        next(f for f in d["fixtures"] if f["id"] == "kitchen-island")["rotation"] = 90
    edit_yaml(house / "rooms/kitchen.yaml", turn)
    fp = item(room(snap(house), "kitchen"), "kitchen-island")["footprint"]
    xs, ys = [p[0] for p in fp], [p[1] for p in fp]
    assert (round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2)) == (36.0, 60.0)
    assert (round(sum(xs) / 4, 2), round(sum(ys) / 4, 2)) == (72.0, 60.0)


def test_tape_that_disagrees_with_the_model_keeps_the_model_value_as_a_conflict(house):
    (house / "measurements/tape-sample-2.yaml").write_text(yaml.safe_dump({
        "id": "tape-sample-2", "date": "2026-01-11", "method": "tape", "evidence": "ev-tape-sample",
        "checks": [{"id": "c1", "target": "kitchen-w4.length", "value": 150},
                   {"id": "c2", "target": "kitchen-w3.length", "value": 168.5}]}))
    k = room(snap(house), "kitchen")
    w4 = next(w for w in k["walls"] if w["id"] == "kitchen-w4")["length"]
    assert (w4["v"], w4["src"]) == (150.0, bs.TAPE)
    assert (w4["conflict"]["v"], w4["conflict"]["delta"], w4["conflict"]["conf"]) == (144.0, 6.0, "M")
    w3 = next(w for w in k["walls"] if w["id"] == "kitchen-w3")["length"]
    assert w3["v"] == 168.5 and "conflict" not in w3          # within the ±1 in tolerance


def test_refuses_a_model_with_validation_errors(house, capsys):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d.pop("polygon"))
    assert bs.main([str(house)]) == 1
    assert "validation error" in capsys.readouterr().err


def test_refuses_to_write_a_real_house_snapshot_inside_the_engine_repo(house, capsys):
    out = ENGINE_ROOT / "snapshot-should-not-exist.json"
    assert bs.main([str(house), "--out", str(out)]) == 2
    assert not out.exists()
    assert "engine repo" in capsys.readouterr().err


def test_writes_to_a_file_outside_the_engine(house, tmp_path):
    out = tmp_path / "snap.json"
    assert bs.main([str(house), "--out", str(out), "--built", "2026-01-12"]) == 0
    data = json.loads(out.read_text())
    assert data["snapshot"] == 3 and data["built"] == "2026-01-12"
    assert data["tape"] == {"sessions": 1, "checks": 6}


def test_island_clearance_labels_name_the_other_item_through_the_namer():
    isl = next(i for r in bs.build(SAMPLE, built="2026-01-12")["floors"][0]["rooms"] for i in r["items"] if i["id"] == "kitchen-island")
    labels = {c["target"]: c["label"] for c in isl["clearances"]}
    assert labels["kitchen:island-east-aisle"] == "East side to the range on wall W2"


def test_refuses_to_write_a_snapshot_that_breaks_its_schema(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bs, "check_snapshot", lambda snap: ["ERROR SNAP-SCHEMA: floors: broken"])
    out = tmp_path / "snap.json"
    assert bs.main([str(SAMPLE), "--out", str(out)]) == 3
    assert not out.exists() and "SNAP-SCHEMA" in capsys.readouterr().err


def test_the_real_check_accepts_the_sample_and_names_a_broken_field():
    s = snap()
    assert bs.check_snapshot(s) == []
    s["floors"][0]["rooms"][0]["walls"][0].pop("out")
    assert any("'out' is a required property" in line for line in bs.check_snapshot(s))


def test_other_kind_items_are_named_by_their_label(house):
    def add(d):
        d["fixtures"].append({"id": "kitchen-tv", "kind": "other", "label": "TV", "wall": "kitchen-w4", "offset": 90,
                              "width": 40, "depth": 3, "height": 24, "mount_height": 60})
    edit_yaml(house / "rooms/kitchen.yaml", add)
    tv = item(room(snap(house), "kitchen"), "kitchen-tv")
    assert tv["name"] == "TV" and tv["mount_known"] and (tv["z0"], tv["z1"]) == (60.0, 84.0)


# --- scenarios and findings (SPEC §7.3, §8.4)

def check(s):
    v = Draft202012Validator(SNAPSHOT_SCHEMA, registry=REGISTRY, format_checker=FormatChecker())
    return [f"{list(e.absolute_path)}: {e.message}" for e in v.iter_errors(s)]


def test_snapshot_without_scenarios_has_findings_and_no_scenarios_key():
    s = snap()
    assert "scenarios" not in s and s["snapshot"] == 3
    rules = {f["rule"] for f in s["findings"]}
    assert {"KIT-01", "KIT-05", "KIT-10"} <= rules
    f = next(f for f in s["findings"] if f["rule"] == "KIT-10")
    assert f["severity"] == "WARN" and f["room"] == "kitchen" and f["entities"] and f["detail"]
    assert all("planned" not in f for f in s["findings"])


def test_scenario_snapshot_matches_its_schema(scenario_dir):
    s = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])
    assert check(s) == [] and bs.check_snapshot(s) == []


def test_scenario_lists_added_changed_and_removed_items(scenario_dir):
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])["scenarios"][0]
    assert (sc["id"], sc["title"], sc["option"], sc["room"], sc["base"]) == ("sc-test", "Open the west wall", "opt-a", "kitchen", "abc1234")
    assert [r["room"] for r in sc["rooms"]] == ["kitchen"]          # the dining room is unchanged, so it isn't repeated
    k = sc["rooms"][0]
    plan = {i["id"]: i["plan"] for i in k["items"] if "plan" in i}
    assert plan == {"kitchen-base-w1": "added", "kitchen-island": "changed"}
    assert [i["id"] for i in k["removed"]] == ["kitchen-base-e1"]
    assert "kitchen-base-e1" not in {i["id"] for i in k["items"]}
    added = next(i for i in k["items"] if i["id"] == "kitchen-base-w1")
    assert added["prov"]["src"] == "proposal" and added["notes"] == "Finished end panel on the open side."
    assert next(i for i in k["items"] if i["id"] == "kitchen-island")["footprint"] != item(room(snap(), "kitchen"), "kitchen-island")["footprint"]
    assert "plan" not in item(room(snap(), "kitchen"), "kitchen-island")      # as-built never carries plan


def test_scenario_findings_carry_the_recheck_diff(scenario_dir):
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])["scenarios"][0]
    marks = {}
    for f in sc["findings"]:
        marks.setdefault(f["change"], []).append(f)
    assert sc["recheck"] == {"new": 5, "gone": 2, "changed": 0, "unchanged": 3}
    assert len(marks["new"]) == 5 and len(marks["same"]) == 3 and "changed" not in marks
    err = next(f for f in sc["findings"] if f["severity"] == "ERROR")
    assert err["rule"] == "KIT-01" and err["change"] == "new" and err["planned"] is True
    assert {"kitchen-island", "kitchen-base-w1"} <= set(err["entities"])
    assert {(g["rule"], g["severity"]) for g in sc["gone"]} == {("KIT-01", "WARN"), ("KIT-05", "WARN")}


def test_a_value_that_moves_is_changed_and_says_what_it_was(tmp_path):
    from conftest import SCENARIO_PROPOSAL, make_scenario
    prop = json.loads(json.dumps(SCENARIO_PROPOSAL))
    prop["options"][0]["patch"] = {"add": [], "remove": [], "change": [{"id": "kitchen-island", "set": {"position": [74, 60]}}]}
    prop["options"][1]["patch"] = {"add": [], "remove": ["kitchen-base-e1"], "change": []}
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[make_scenario(tmp_path / "s", prop)])["scenarios"][0]
    changed = [f for f in sc["findings"] if f["change"] == "changed"]
    assert changed and all(f["was"]["detail"] != f["detail"] for f in changed)
    assert sc["recheck"]["changed"] == len(changed)
    assert [i["id"] for i in sc["rooms"][0]["items"] if "plan" in i] == ["kitchen-island"]


def test_findings_match_the_checker(scenario_dir):
    import check_rules
    s = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])
    expect = [(r["room"], f["rule"], f["severity"], f["detail"]) for r in check_rules.run(SAMPLE) for f in r["findings"]]
    assert [(f["room"], f["rule"], f["severity"], f["detail"]) for f in s["findings"]] == expect
    expect = [(r["room"], f["rule"], f["severity"], f["detail"]) for r in check_rules.run(scenario_dir) for f in r["findings"]]
    assert [(f["room"], f["rule"], f["severity"], f["detail"]) for f in s["scenarios"][0]["findings"]] == expect


def test_two_scenarios_are_kept_in_order(tmp_path):
    from conftest import make_scenario
    a = make_scenario(tmp_path / "a", sid="sc-a", title="First")
    b = make_scenario(tmp_path / "b", option="opt-b", sid="sc-b", title="Second")
    s = bs.build(SAMPLE, built="2026-01-12", scenarios=[a, b])
    assert [(x["id"], x["title"], x["option"]) for x in s["scenarios"]] == [("sc-a", "First", "opt-a"), ("sc-b", "Second", "opt-b")]
    assert [i["id"] for i in s["scenarios"][1]["rooms"][0]["removed"]] == ["kitchen-base-e1"]
    assert check(s) == []


def test_a_folder_with_no_applied_option_is_refused(house, capsys):
    assert bs.main([str(SAMPLE), "--scenario", str(house)]) == 2
    assert "records an `option`" in capsys.readouterr().err


def test_a_scenario_of_another_house_is_refused(scenario_dir, capsys):
    edit_yaml(scenario_dir / "house.yaml", lambda d: d.update(id="another-house"))
    assert bs.main([str(SAMPLE), "--scenario", str(scenario_dir)]) == 2
    assert "different house" in capsys.readouterr().err


def test_a_scenario_with_validation_errors_is_refused(scenario_dir, capsys):
    edit_yaml(scenario_dir / "rooms/kitchen.yaml", lambda d: d.pop("polygon"))
    assert bs.main([str(SAMPLE), "--scenario", str(scenario_dir)]) == 1
    assert "validation error" in capsys.readouterr().err


def test_cli_writes_a_scenario_snapshot(scenario_dir, tmp_path):
    out = tmp_path / "snap.json"
    assert bs.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(scenario_dir)]) == 0
    assert json.loads(out.read_text())["scenarios"][0]["id"] == "sc-test"


# --- review fixes: what counts as a planned change, refusals

def scenario_of(tmp_path, change, sid="sc-x", name="x"):
    """A copy of the sample house edited by `change(kitchen_room_dict)`, with a scenario brief recording an option."""
    from conftest import write_brief
    d = tmp_path / name
    shutil.copytree(SAMPLE, d)
    edit_yaml(d / "rooms/kitchen.yaml", change)
    write_brief(d, sid)
    return d


def kitchen_item(d, iid):
    return next(i for coll in ("fixtures", "objects") for i in yamlio.load(d / "rooms/kitchen.yaml")[coll] if i["id"] == iid)


def test_a_proposal_the_scenario_inherited_untouched_is_not_a_change(scenario_dir, tmp_path):
    # as-built here is a model that already holds a planned cabinet (a base that is itself a scenario)
    from conftest import write_brief
    twin = tmp_path / "twin"
    shutil.copytree(scenario_dir, twin)
    write_brief(twin, "sc-twin")
    shutil.rmtree(twin / "scenarios")
    write_brief(twin, "sc-twin")
    sc = bs.build(scenario_dir, built="2026-01-12", scenarios=[twin])["scenarios"][0]
    assert sc["rooms"] == []                       # identical to its base: nothing to swap in
    edit_yaml(twin / "rooms/kitchen.yaml", lambda d: d["fixtures"].remove(next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n2")))
    sc = bs.build(scenario_dir, built="2026-01-12", scenarios=[twin])["scenarios"][0]
    k = sc["rooms"][0]
    assert [i["id"] for i in k["removed"]] == ["kitchen-base-n2"]
    assert not any("plan" in i for i in k["items"])          # kitchen-base-w1 is planned but not this scenario's change


def test_planned_value_that_equals_the_base_is_not_changed(tmp_path):
    def stamp(d):
        next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n1")["prov"] = \
            {"src": "proposal", "date": "2026-01-12", "conf": "L", "note": "opt-a"}
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_of(tmp_path, stamp)])["scenarios"][0]
    assert sc["rooms"] == []


def test_a_planned_door_depth_is_a_change_only_when_its_value_differs(tmp_path):
    def door(depth):
        def change(d):
            f = next(f for f in d["fixtures"] if f["id"] == "kitchen-dishwasher")
            f["door"] = {"type": "drop-down", "swing_depth": {"v": depth, "src": "proposal", "date": "2026-01-12", "conf": "L"}}
        return change
    same = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_of(tmp_path, door(27), name="same")])["scenarios"][0]
    assert same["rooms"] == []
    moved = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_of(tmp_path, door(20), name="moved")])["scenarios"][0]
    assert {i["id"]: i["plan"] for i in moved["rooms"][0]["items"] if "plan" in i} == {"kitchen-dishwasher": "changed"}


def test_a_notes_only_change_swaps_the_room_in_but_is_not_planned(tmp_path):
    def notes(d):
        next(f for f in d["fixtures"] if f["id"] == "kitchen-base-n1")["notes"] = "Check the toe-kick."
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_of(tmp_path, notes)])["scenarios"][0]
    k = sc["rooms"][0]
    n1 = next(i for i in k["items"] if i["id"] == "kitchen-base-n1")
    assert n1["notes"] == "Check the toe-kick." and "plan" not in n1 and k["removed"] == []
    assert not any("plan" in i for i in k["items"])


def test_a_new_id_without_a_proposal_stamp_is_not_planned(tmp_path):
    def add(d):
        d["fixtures"].append({"id": "kitchen-extra", "kind": "base-cabinet", "wall": "kitchen-w4", "offset": 60,
                              "width": 24, "depth": 24, "height": 36})
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_of(tmp_path, add)])["scenarios"][0]
    assert any(i["id"] == "kitchen-extra" and "plan" not in i for i in sc["rooms"][0]["items"])


def test_the_same_folder_twice_or_two_folders_with_one_id_are_refused(scenario_dir, tmp_path, capsys):
    from conftest import make_scenario
    assert bs.main([str(SAMPLE), "--scenario", str(scenario_dir), "--scenario", str(scenario_dir)]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "more than once" in err
    other = make_scenario(tmp_path / "other", option="opt-b")             # same brief id, sc-test
    assert bs.main([str(SAMPLE), "--scenario", str(scenario_dir), "--scenario", str(other)]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "sc-test" in err


def test_cli_refuses_a_real_scenario_when_writing_inside_the_engine_repo(scenario_dir, capsys):
    out = ENGINE_ROOT / "snapshot-should-not-exist.json"
    assert bs.main([str(SAMPLE), "--out", str(out), "--scenario", str(scenario_dir)]) == 2
    assert not out.exists() and "engine repo" in capsys.readouterr().err


def test_a_scenario_room_the_model_lacks_is_refused(scenario_dir, tmp_path, capsys):
    model = tmp_path / "model"
    shutil.copytree(SAMPLE, model)
    (model / "rooms/dining.yaml").unlink()
    edit_yaml(model / "rooms/kitchen.yaml", lambda d: [o.pop("to") for o in d["openings"] if o.get("to") == "dining"])
    assert bs.main([str(model), "--scenario", str(scenario_dir)]) == 2
    assert "dining" in capsys.readouterr().err


def test_two_briefs_that_both_record_an_option_are_refused(scenario_dir, capsys):
    from conftest import write_brief
    write_brief(scenario_dir, "sc-second", option="opt-b")
    assert bs.main([str(SAMPLE), "--scenario", str(scenario_dir)]) == 2
    assert "2 scenario briefs record an `option`" in capsys.readouterr().err


def test_planned_is_left_off_a_finding_that_names_no_planned_item(scenario_dir):
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])["scenarios"][0]
    planned = {i["id"] for i in sc["rooms"][0]["items"] if "plan" in i}
    plain_findings = [f for f in sc["findings"] if not planned & set(f["entities"])]
    assert plain_findings and all("planned" not in f for f in plain_findings)
    assert all(f.get("planned") is True for f in sc["findings"] if planned & set(f["entities"]))


# --- feedback: the chip vocabulary and each scenario's targets (SPEC §7.2, §7.3)

def test_snapshot_carries_the_chip_vocabulary():
    import decisions
    chips = snap()["feedback"]["chips"]
    assert [c["id"] for c in chips] == list(decisions.load_vocab())
    assert {c["verdict"] for c in chips} == {"up", "down"}
    assert next(c for c in chips if c["id"] == "too-modern") == {"id": "too-modern", "verdict": "down", "label": "Too modern"}
    assert all(set(c) == {"id", "verdict", "label"} for c in chips)


def test_scenario_targets_are_the_scenario_and_each_planned_item(scenario_dir):
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])["scenarios"][0]
    assert [(t["id"], t["kind"]) for t in sc["targets"]] == [
        ("sc-test", "scenario"), ("sc-test/kitchen-island", "item"), ("sc-test/kitchen-base-w1", "item")]     # room order
    assert sc["targets"][0]["label"] == "Open the west wall"
    assert sc["targets"][2]["item"] == "kitchen-base-w1" and sc["targets"][2]["label"]
    assert "kitchen-base-e1" not in " ".join(t["id"] for t in sc["targets"])        # a removed item isn't a target
    assert check(bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])) == []


def test_snapshot_schema_requires_feedback_and_targets(scenario_dir):
    s = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])
    no_fb = json.loads(json.dumps(s))
    del no_fb["feedback"]
    assert check(no_fb)
    no_targets = json.loads(json.dumps(s))
    del no_targets["scenarios"][0]["targets"]
    assert check(no_targets)
    no_targets["scenarios"][0]["targets"] = []
    assert check(no_targets)


# --- end-of-phase review (Phases 3-4): the re-check baseline, one-line refusals

def test_a_brief_room_that_isnt_in_the_model_is_one_line_exit_2(scenario_dir, tmp_path, capsys):
    # the brief's room is real in the scenario folder but the model passed in doesn't have it
    path = scenario_dir / "scenarios/sc-test.yaml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "room": "dining"}, sort_keys=False))
    model = tmp_path / "model"
    shutil.copytree(SAMPLE, model)
    (model / "rooms/dining.yaml").unlink()
    edit_yaml(model / "rooms/kitchen.yaml", lambda r: [o.pop("to", None) for o in r["openings"]])
    with pytest.raises(bs.ScenarioError, match="scenario room 'dining' isn't in the model"):
        bs.build(model, built="2026-01-12", scenarios=[scenario_dir])
    rc = bs.main([str(model), "--scenario", str(scenario_dir)])
    err = capsys.readouterr().err.strip()
    assert rc == 2 and "\n" not in err and "dining" in err and err.startswith("snapshot not built")


def test_a_scenario_folder_that_is_not_a_checkout_says_which_baseline_it_used(scenario_dir):
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[scenario_dir])["scenarios"][0]
    assert sc["base"] == "abc1234"
    assert sc["base_note"].startswith("Re-checked against the model as built") and "isn't a git checkout" in sc["base_note"]
    assert "\n" not in sc["base_note"]
    assert check({**snap(), "scenarios": [sc]}) == []


def test_a_brief_without_a_base_has_no_note(tmp_path):
    d = scenario_of(tmp_path, lambda r: None)
    edit_yaml(d / "scenarios/sc-x.yaml", lambda b: b.pop("base"))
    sc = bs.build(SAMPLE, built="2026-01-12", scenarios=[d])["scenarios"][0]
    assert "base_note" not in sc and "base" not in sc


def git_scenario(tmp_path):
    """A scenario checkout whose brief's base is the commit before the option was applied."""
    import os
    import subprocess
    import scenario as scen
    ident = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

    def git(*args):
        p = subprocess.run(["git", "-C", str(d), *args], capture_output=True, text=True, env={**os.environ, **ident})
        assert p.returncode == 0, p.stderr
        return p.stdout.strip()
    from conftest import SCENARIO_PROPOSAL, write_brief
    d = tmp_path / "checkout"
    shutil.copytree(SAMPLE, d)
    git("init", "-q", "-b", "scenario/sc-test")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    prop = tmp_path / "proposal.json"
    prop.write_text(json.dumps(SCENARIO_PROPOSAL))
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        assert scen.main(["apply", str(d), "--proposal", str(prop), "--option", "opt-a", "--date", "2026-01-12"]) in (0, 1)
    write_brief(d, "sc-test")
    edit_yaml(d / "scenarios/sc-test.yaml", lambda b: b.update(base=base))
    return d, base


def test_the_recheck_uses_the_briefs_base_commit_when_the_folder_is_a_checkout(tmp_path):
    d, base = git_scenario(tmp_path)
    as_built = tmp_path / "as-built"                       # a model that has already lost the cabinet the option removes
    shutil.copytree(SAMPLE, as_built)
    edit_yaml(as_built / "rooms/kitchen.yaml", lambda r: r["fixtures"].remove(next(f for f in r["fixtures"] if f["id"] == "kitchen-base-e1")))
    sc = bs.build(as_built, built="2026-01-12", scenarios=[d])["scenarios"][0]
    assert sc["base"] == base and "base_note" not in sc
    assert [i["id"] for i in sc["rooms"][0]["removed"]] == ["kitchen-base-e1"]       # from the base commit, not from the model passed in
    assert check({**snap(as_built), "scenarios": [sc]}) == []


def test_a_base_commit_missing_from_the_checkout_is_one_line_exit_2(tmp_path, capsys):
    d, _ = git_scenario(tmp_path)
    edit_yaml(d / "scenarios/sc-test.yaml", lambda b: b.update(base="0" * 40))
    with pytest.raises(bs.ScenarioError, match="isn't in this checkout"):
        bs.build(SAMPLE, built="2026-01-12", scenarios=[d])


def test_planned_items_has_one_definition_for_the_checker_and_the_viewer(scenario_dir):
    import scenario as scen
    room_data = yamlio.load(scenario_dir / "rooms/kitchen.yaml")
    base_room = yamlio.load(SAMPLE / "rooms/kitchen.yaml")
    assert scen.planned_items(room_data, base_room) == {"kitchen-base-w1": "added", "kitchen-island": "changed"}
    assert set(scen.planned_items(room_data)) == {"kitchen-base-w1", "kitchen-island"}      # no base room: every proposal is added
    assert scen.planned_items(room_data, room_data) == {}                                   # inherited and untouched
    assert scen.snapshot(scenario_dir).planned["kitchen"] == {"kitchen-base-w1", "kitchen-island"}
    assert scen.snapshot(scenario_dir, against=scen.snapshot(SAMPLE)).planned["kitchen"] == {"kitchen-base-w1", "kitchen-island"}
    assert scen.snapshot(scenario_dir, against=scen.snapshot(scenario_dir)).planned["kitchen"] == set()
