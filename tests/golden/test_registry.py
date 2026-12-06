"""The golden-test registry covers every golden test in SPEC §11.1 and points at real files."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = yaml.safe_load((ROOT / "tests/golden/registry.yaml").read_text())["golden"]


def test_registry_matches_spec():
    spec = (ROOT / "SPEC.md").read_text()
    in_spec = set(re.findall(r"\bGT-\d{2}\b", spec))
    in_registry = {g["id"] for g in REGISTRY}
    assert in_spec == in_registry, f"spec-only: {in_spec - in_registry}; registry-only: {in_registry - in_spec}"


def test_registry_entries_are_well_formed():
    ids = [g["id"] for g in REGISTRY]
    assert len(ids) == len(set(ids))
    for g in REGISTRY:
        assert g["status"] in {"implemented", "pending"}, g
        if g["status"] == "implemented":
            assert (ROOT / g["file"]).is_file(), f"{g['id']} points at a missing file"
