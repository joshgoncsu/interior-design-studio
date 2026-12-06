"""Unit tests for scripts/validate.py against the synthetic sample house."""

from conftest import SAMPLE, edit_yaml
from validate import main, polygon_area, polygon_is_simple, validate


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


def test_self_crossing_outline(house):
    edit_yaml(house / "rooms/dining.yaml", lambda d: d.update(polygon=[[-144, 0], [0, 132], [0, 0], [-144, 132]]))
    assert "VAL-POLY" in validate(house).codes("ERROR")


def test_yaml_dates_are_accepted(house):
    # Dates are written unquoted in the sample (YAML date objects); they must still validate.
    text = (house / "floors/f1.yaml").read_text()
    assert "date: 2026-01-10" in text
    assert validate(house).errors == []


def test_geometry_helpers():
    square = [[0, 0], [10, 0], [10, 10], [0, 10]]
    assert polygon_area(square) == 100
    assert polygon_is_simple(square)
    assert not polygon_is_simple([[0, 0], [10, 10], [10, 0], [0, 10]])
