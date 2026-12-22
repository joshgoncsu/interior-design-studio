"""GT-17 (SPEC §11.1): a planned cabinet taller than the soffit or ceiling above it is an ERROR; one that fits isn't."""

import check_rules as cr
from conftest import edit_yaml


def errors(house, top, soffit):
    def edit(d):
        xs, ys = zip(*d["polygon"])
        x0, x1, y1 = min(xs), max(xs), max(ys)
        d["soffits"] = [{"id": "kitchen-soffit", "polygon": [[x0, y1 - 30], [x1, y1 - 30], [x1, y1], [x0, y1]], "bottom": 82}] if soffit else []
        d["fixtures"] = [f for f in d["fixtures"] if f["id"] != "kitchen-planned"] + [
            {"id": "kitchen-planned", "kind": "pantry", "position": [(x0 + x1) / 2, y1 - 8], "rotation": 0, "width": 12, "depth": 12,
             "height": top, "prov": {"src": "proposal", "date": "2026-01-12", "conf": "L"}}]
    edit_yaml(house / "rooms/kitchen.yaml", edit)
    return [f for f in cr.run(house, ["kitchen"])[0]["findings"]
            if f["rule"] == "GEOM-01" and f["severity"] == "ERROR" and "limit_in" in f["values"]]


def test_gt17_too_tall_for_the_soffit_or_the_ceiling(house):
    assert len(errors(house, 90, soffit=True)) == 1
    assert errors(house, 80, soffit=True) == []
    assert errors(house, 90, soffit=False) == []
    assert len(errors(house, 140, soffit=False)) == 1
