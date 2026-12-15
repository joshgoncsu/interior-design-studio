"""Unit tests for scripts/validate.py against the synthetic sample house."""

from conftest import SAMPLE, edit_yaml, measured
import json

import pytest

from validate import main, outline_problem, polygon_area, validate


def test_sample_house_is_clean():
    report = validate(SAMPLE)
    assert report.errors == [], [f.line() for f in report.errors]
    assert report.warnings == [], [f.line() for f in report.warnings]
    rooms = {r["id"]: r for r in report.summary["rooms"]}
    assert rooms["kitchen"]["area_sqft"] == 168.0
    assert report.summary["facts_with_provenance"] == report.summary["facts"] > 0


def test_cli_exit_codes(house, capsys):
    assert main([str(SAMPLE)]) == 0
    (house / "house.yaml").unlink()
    assert main([str(house)]) == 1
    assert "VAL-MISSING" in capsys.readouterr().out


def test_schema_error_on_unknown_field(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d.update(colour="blue"))
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def test_measured_value_needs_confidence(house):
    def drop_conf(d):
        del d["ceiling_height"]["conf"]
    edit_yaml(house / "rooms/kitchen.yaml", drop_conf)
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def test_tape_value_needs_evidence_ref(house):
    def drop_ref(d):
        del d["walls"][0]["length"]["ref"]
    edit_yaml(house / "rooms/kitchen.yaml", drop_ref)
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def test_unknown_evidence_ref(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["prov"].update(ref="ev-does-not-exist"))
    assert "VAL-REF" in validate(house).codes("ERROR")


def test_unknown_wall_and_room_refs(house):
    def break_refs(d):
        d["openings"][0]["wall"] = "kitchen-w9"
        d["openings"][1]["to"] = "ballroom"
    edit_yaml(house / "rooms/kitchen.yaml", break_refs)
    errors = [f for f in validate(house).errors if f.code == "VAL-REF"]
    assert any("kitchen-w9" in f.detail for f in errors)
    assert any("ballroom" in f.detail for f in errors)


def test_duplicate_ids(house):
    edit_yaml(house / "rooms/dining.yaml", lambda d: d["walls"][0].update(id="kitchen-w1"))
    assert "VAL-ID-DUP" in validate(house).codes("ERROR")


def test_walls_must_close(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["walls"][1].update(to=[168, 150]))
    assert "VAL-CLOSE" in validate(house).codes("ERROR")


def test_wall_order_does_not_matter(house):
    def shuffle(d):
        d["walls"] = [d["walls"][i] for i in (2, 0, 3, 1)]
        d["walls"][0]["from"], d["walls"][0]["to"] = d["walls"][0]["to"], d["walls"][0]["from"]  # reversed too
    edit_yaml(house / "rooms/kitchen.yaml", shuffle)
    report = validate(house)
    assert report.errors == [], [f.line() for f in report.errors]


def test_diagonal_wall_is_rejected(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["walls"][0].update(**{"from": [0, 0], "to": [168, 144]}))
    assert "VAL-CLOSE" in validate(house).codes("ERROR")


def test_two_walls_on_one_edge(house):
    def dup(d):
        extra = dict(d["walls"][0], id="kitchen-w1b")
        extra.pop("length", None)
        d["walls"].append(extra)
    edit_yaml(house / "rooms/kitchen.yaml", dup)
    assert "VAL-CLOSE" in validate(house).codes("ERROR")


def test_edge_without_wall_warns(house):
    edit_yaml(house / "rooms/dining.yaml", lambda d: d["walls"].pop())
    report = validate(house)
    assert "VAL-CLOSE" in report.codes("WARN") and report.errors == []


def test_measured_length_disagrees_with_geometry(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["walls"][0]["length"].update(v=171.0))
    report = validate(house)
    assert "VAL-LEN" in report.codes("WARN")
    assert report.errors == []


def test_tolerance_is_configurable(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["walls"][0]["length"].update(v=169.5))
    assert "VAL-LEN" in validate(house, tolerance=1.0).codes("WARN")
    assert "VAL-LEN" not in validate(house, tolerance=2.0).codes("WARN")


def test_opening_must_fit_its_wall(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["openings"][0].update(offset=140))
    assert "VAL-OPEN" in validate(house).codes("ERROR")


def test_window_sill_below_head(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["openings"][0].update(sill=82))
    assert "VAL-OPEN" in validate(house).codes("ERROR")


def test_fixture_must_fit_its_wall(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["fixtures"][3].update(offset=140))
    assert "VAL-FIX" in validate(house).codes("ERROR")


def test_fixture_needs_wall_or_position(house):
    def unplace(d):
        island = d["fixtures"][-1]
        del island["position"]
    edit_yaml(house / "rooms/kitchen.yaml", unplace)
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def test_measurement_target_must_exist(house):
    edit_yaml(house / "measurements/tape-sample-1.yaml",
              lambda d: d["checks"].append({"id": "c9", "target": "garage-w1.length", "value": 200}))
    assert "VAL-REF" in validate(house).codes("ERROR")


@pytest.mark.parametrize("field", ["swing", "door"])
def test_door_answers_are_not_measurements(house, field):
    edit_yaml(house / "measurements/tape-sample-1.yaml",
              lambda d: d["checks"].append({"id": "c9", "target": f"kitchen-w1-door1.{field}", "value": 1}))
    rep = validate(house)
    assert "VAL-TARGET" in rep.codes("ERROR")
    assert "record it in the room file" in " ".join(f.line() for f in rep.errors)


@pytest.mark.parametrize("polygon", [
    [[-144, 0], [0, 132], [0, 0], [-144, 132]],                 # edges cross
    [[-144, 0], [0, 0], [0, 0], [0, 132], [-144, 132]],         # repeated corner
    [[-144, 0], [0, 0], [0, 132], [-144, 132], [-144, 66], [-72, 66], [-144, 66.0001]],  # spike back along itself
    [[0, 0], [10, 0], [10, 10], [5, 0], [0, 10]],               # corner touches another edge
])
def test_invalid_outlines(house, polygon):
    edit_yaml(house / "rooms/dining.yaml", lambda d: d.update(polygon=polygon, walls=[]))
    assert "VAL-POLY" in validate(house).codes("ERROR")


def test_yaml_dates_are_accepted(house):
    # Dates are written unquoted in the sample (YAML date objects); they must still validate.
    text = (house / "floors/f1.yaml").read_text()
    assert "date: 2026-01-10" in text
    assert validate(house).errors == []


def test_geometry_helpers():
    square = [[0, 0], [10, 0], [10, 10], [0, 10]]
    assert polygon_area(square) == 100
    assert outline_problem(square) is None
    assert "simple" in outline_problem([[0, 0], [10, 10], [10, 0], [0, 10]])


def test_opening_head_above_ceiling_warns(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["openings"][0].update(head=100))
    assert "VAL-OPEN" in validate(house).codes("WARN")


def test_measurement_target_field_must_exist(house):
    edit_yaml(house / "measurements/tape-sample-1.yaml",
              lambda d: d["checks"].append({"id": "c9", "target": "kitchen-w1.colour", "value": 1}))
    errors = [f for f in validate(house).errors if f.code == "VAL-REF"]
    assert any("no field 'colour'" in f.detail for f in errors)


def test_yml_files_are_flagged(house):
    (house / "systems/furnace.yml").write_text("id: furnace\nkind: furnace\n")
    assert "VAL-UNKNOWN" in validate(house).codes("WARN")


def test_invalid_yaml(house):
    (house / "floors/f2.yaml").write_text("id: [unclosed\n")
    assert "VAL-YAML" in validate(house).codes("ERROR")


def test_json_output(house, capsys):
    assert main([str(SAMPLE), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["errors"] == 0 and out["findings"] == []


@pytest.mark.parametrize("bad", ["nan", "-1", "inf"])
def test_tolerance_must_be_sane(bad):
    with pytest.raises(SystemExit):
        main([str(SAMPLE), "--tolerance", bad])


# Malformed input must be reported, never crash the validator (review finding V1).
MALFORMED = [
    ("rooms/kitchen.yaml", lambda d: d["walls"][0].pop("from")),
    ("rooms/kitchen.yaml", lambda d: d["walls"][0].pop("id")),
    ("rooms/kitchen.yaml", lambda d: d["walls"][0].update(to="east corner")),
    ("rooms/kitchen.yaml", lambda d: d.update(polygon=[["a", "b"], [1, 2], [3, 4]])),
    ("rooms/kitchen.yaml", lambda d: d.update(floor=["f1"])),
    ("rooms/kitchen.yaml", lambda d: d["openings"][0].update(wall=["kitchen-w3"])),
    ("rooms/kitchen.yaml", lambda d: d.update(walls="none")),
    ("rooms/kitchen.yaml", lambda d: d["fixtures"].append("sink")),
    ("evidence/index.yaml", lambda d: d["evidence"].append("just a string")),
    ("house.yaml", lambda d: d.update(floors=[{"id": "f1"}])),
    ("measurements/tape-sample-1.yaml", lambda d: d["checks"][0].update(target=42)),
]


@pytest.mark.parametrize("rel, change", MALFORMED)
def test_malformed_input_is_reported_not_crashing(house, rel, change):
    edit_yaml(house / rel, change)
    report = validate(house)
    assert "VAL-SCHEMA" in report.codes("ERROR")


def test_malformed_top_level_shapes(house):
    (house / "evidence/index.yaml").write_text("- id: ev-scan-sample\n")
    (house / "rooms/dining.yaml").write_text("just text\n")
    report = validate(house)
    assert "VAL-SCHEMA" in report.codes("ERROR")


# --------------------------------------------------------------------------- zones (open-plan rooms)

def test_sample_zones_are_counted():
    rooms = {r["id"]: r for r in validate(SAMPLE).summary["rooms"]}
    assert rooms["kitchen"]["zones"] == 2


def test_zone_reference_must_exist(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["fixtures"][-1].update(zone="kitchen-pantry"))
    errors = [f for f in validate(house).errors if f.code == "VAL-REF"]
    assert any("kitchen-pantry" in f.detail for f in errors)


def test_zone_ids_are_unique_across_the_house(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["zones"][1].update(id="kitchen-w1"))
    assert "VAL-ID-DUP" in validate(house).codes("ERROR")


def test_invalid_zone_shape_is_an_error(house):
    bowtie = [[0, 0], [168, 42], [168, 0], [0, 42]]
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["zones"][1].update(polygon=bowtie))
    assert "VAL-ZONE" in validate(house).codes("ERROR")


def test_zone_outside_the_room_warns(house):
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: d["zones"][1].update(polygon=[[0, -30], [168, -30], [168, 42], [0, 42]]))
    report = validate(house)
    assert report.errors == [], [f.line() for f in report.errors]
    assert any(f.code == "VAL-ZONE" and "outside the room" in f.detail for f in report.warnings)


def test_overlapping_zones_warn(house):
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: d["zones"][1].update(polygon=[[0, 0], [168, 0], [168, 60], [0, 60]]))
    assert any(f.code == "VAL-ZONE" and "overlap" in f.detail for f in validate(house).warnings)


def test_zones_sharing_an_edge_are_fine(house):
    report = validate(house)
    assert not [f for f in report.findings if f.code == "VAL-ZONE"]


def test_member_outside_its_zone_warns(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["objects"][0].update(zone="kitchen-cook"))
    warns = [f for f in validate(house).warnings if f.code == "VAL-ZONE"]
    assert any("kitchen-stool-1" in f.detail for f in warns)



def test_thin_zone_sliver_is_not_an_overlap(house):
    # the seating pocket nudged half an inch into the cooking area: drawing noise, not an overlap
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: d["zones"][1].update(polygon=[[42, 0], [102, 0], [102, 42.5], [42, 42.5]]))
    assert not [f for f in validate(house).findings if f.code == "VAL-ZONE"]


def test_wall_mounted_member_outside_its_zone_warns(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["fixtures"][0].update(zone="kitchen-eat"))
    warns = [f for f in validate(house).warnings if f.code == "VAL-ZONE"]
    assert any("kitchen-base-n1" in f.detail for f in warns)


# --------------------------------------------------------------------------- fixture overhang (KIT-12)

def set_overhang(house, value):
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(overhang=value))


def tape_target(house, target):
    edit_yaml(house / "measurements/tape-sample-1.yaml",
              lambda d: d["checks"].append({"id": "c9", "target": target, "value": 12}))
    return validate(house)


def test_a_fixture_overhang_by_side_is_accepted_plain_or_measured(house):
    set_overhang(house, {"s": 12, "n": measured(12)})
    rep = validate(house)
    assert not rep.errors and not rep.warnings
    base = validate(SAMPLE).summary["facts"]
    assert rep.summary["facts"] == base + 2 and rep.summary["facts_with_provenance"] == base + 2    # both are facts with provenance


@pytest.mark.parametrize("bad", [{"up": 12}, {"s": -1}, {"s": "deep"}, [12], 12, {"s": {"v": 12}},
                                 {"s": {k: v for k, v in measured(12).items() if k != "ref"}},
                                 {"s": {k: v for k, v in measured(12).items() if k != "conf"}}])    # not a side, negative, text, not an object, no provenance, no ref, no conf
def test_a_bad_overhang_is_a_schema_error(house, bad):
    set_overhang(house, bad)
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def test_an_overhang_tape_ref_must_be_in_the_evidence_index(house):
    set_overhang(house, {"s": measured(12, ref="ev-nothing")})
    assert any("ev-nothing" in f.detail for f in validate(house).errors if f.code == "VAL-REF")


def test_a_tape_check_may_target_one_side_of_an_overhang(house):
    assert not tape_target(house, "kitchen-island.overhang.s").errors


def test_an_overhang_target_must_name_a_side_and_a_fixture(house):
    rep = tape_target(house, "kitchen-island.overhang")
    assert "VAL-TARGET" in rep.codes("ERROR") and "name the side" in " ".join(f.line() for f in rep.errors)
    for target in ("kitchen-w1.length.n", "kitchen-w1-door1.overhang.s", "kitchen-island.width.s"):
        edit_yaml(house / "measurements/tape-sample-1.yaml", lambda d: d["checks"].__delitem__(slice(6, None)))
        rep = tape_target(house, target)
        assert any(f.code == "VAL-REF" for f in rep.errors), target
    edit_yaml(house / "measurements/tape-sample-1.yaml", lambda d: d["checks"].__delitem__(slice(6, None)))
    assert "VAL-SCHEMA" in tape_target(house, "kitchen-island.overhang.x").codes("ERROR")      # not a compass side


# --------------------------------------------------------------------------- scenario briefs (SPEC §8.4)

BRIEF = """id: island-seating
room: kitchen
title: More seats at the island
brief: Try a longer island with a third stool.
status: draft
date: 2026-01-12
"""


def codes(report, path):
    return {(f.code, f.where.split("#")[0]) for f in report.findings if f.where.startswith(path)}


def test_a_good_brief_is_clean_and_adds_no_entity(house):
    (house / "scenarios").mkdir()
    (house / "scenarios/island-seating.yaml").write_text(BRIEF, encoding="utf-8")
    before = validate(SAMPLE).summary
    r = validate(house)
    assert not r.errors and r.summary["files"] == before["files"] + 1 and r.summary["ids"] == before["ids"]


def test_a_brief_that_is_not_yaml_is_an_error(house):
    (house / "scenarios").mkdir()
    (house / "scenarios/island-seating.yaml").write_text(BRIEF + "notes: a standard machine (class: small)\n", encoding="utf-8")
    assert ("VAL-YAML", "scenarios/island-seating.yaml") in codes(validate(house), "scenarios/")


def write_brief(house, text):
    (house / "scenarios").mkdir()
    (house / "scenarios/island-seating.yaml").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("change, code", [
    ("status: maybe", "VAL-SCHEMA"),                       # not a known status
    ("room: garage", "VAL-REF"),                           # no such room
    ("id: other-name", "VAL-REF"),                         # id and file name differ
    ("-title", "VAL-SCHEMA"),                              # a key left out
    ("-date", "VAL-SCHEMA"),
    ("title: ''", "VAL-SCHEMA"),                           # present but empty
    ("base: main", "VAL-SCHEMA"),                          # a branch name is not a commit
    ("option: opt-a", "VAL-SCHEMA"),                       # an applied option needs its base and date
    ("option: opt-a\napplied: 2026-01-13", "VAL-SCHEMA"),  # ... base missing
    ("option: opt-a\nbase: '0123abc'", "VAL-SCHEMA"),      # ... applied missing
    ("applied: soon", "VAL-SCHEMA"),                       # not a date
])
def test_brief_problems(house, change, code):
    key = change.lstrip("-").split(":")[0]
    text = "\n".join(l for l in BRIEF.splitlines() if not l.startswith(key + ":")) + "\n"
    if not change.startswith("-"):
        text += change + "\n"
    write_brief(house, text)
    assert (code, "scenarios/island-seating.yaml") in codes(validate(house), "scenarios/")


@pytest.mark.parametrize("base", ["1234567", "0123456"])       # YAML reads the second as an octal number
def test_an_unquoted_all_digit_base_says_to_quote_it(house, base):
    write_brief(house, BRIEF + f"option: opt-a\nbase: {base}\napplied: 2026-01-13\n")
    found = [f for f in validate(house).errors if f.where.startswith("scenarios/island-seating.yaml#base")]
    assert [(f.code, f.detail) for f in found] == [("VAL-SCHEMA", "base must be a quoted string (YAML read it as a number)")]


def test_a_number_in_a_brief_is_not_a_fact_that_needs_provenance(house):
    write_brief(house, BRIEF + "budget: 5000\n")
    r = validate(house)
    assert not r.errors and "VAL-PROV" not in {f.code for f in r.findings}


def test_an_applied_brief_with_base_and_date_is_clean(house):
    write_brief(house, BRIEF + "option: opt-a\nbase: '0123abc'\napplied: 2026-01-13\n")
    r = validate(house)
    assert not r.errors and r.summary["files"] == validate(SAMPLE).summary["files"] + 1
