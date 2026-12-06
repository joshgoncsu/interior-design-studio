"""GT-06 (SPEC §11.1): every numeric field has source, date and confidence."""

from conftest import SAMPLE, edit_yaml
from validate import Doc, iter_numeric_leaves, load_yaml, validate


def test_gt06_every_fact_in_sample_has_provenance():
    report = validate(SAMPLE)
    assert "VAL-PROV" not in report.codes()
    assert report.summary["facts"] >= 100


def test_gt06_effective_provenance_resolves_overrides_then_entity_then_file():
    kitchen = load_yaml(SAMPLE / "rooms/kitchen.yaml")
    leaves = dict(iter_numeric_leaves(kitchen, None, ""))
    assert leaves["walls[0].length"]["src"] == "tape"      # field override
    assert leaves["walls[0].thickness"]["src"] == "scan"   # inherited from the room
    assert leaves["polygon[1][0]"]["conf"] == "M"


def test_gt06_missing_provenance_is_an_error(house):
    # A system file with no prov block: its numbers have nowhere to inherit from.
    def strip(d):
        del d["prov"]
    edit_yaml(house / "systems/water-heater-1.yaml", strip)
    report = validate(house)
    assert "VAL-PROV" in report.codes("ERROR")
    assert any("typical_life_years" in f.where for f in report.errors if f.code == "VAL-PROV")
