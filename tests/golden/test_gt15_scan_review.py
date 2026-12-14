"""GT-15 (SPEC §11.1): the scan review flags a cabinet run that's tilted and set off its wall,
and passes a square, flush one.

Runs on the synthetic sample house: the run along wall kitchen-w3 (two base cabinets, the
sink and the dishwasher) is turned into scanned boxes, as a RoomPlan import would place them.
"""

from conftest import edit_yaml

import scan_review as sr

RUN = ["kitchen-base-n1", "kitchen-sink", "kitchen-dishwasher", "kitchen-base-n2"]


def scanned(room: dict, tilt: float, gap: float) -> None:
    for f in room["fixtures"]:
        if f["id"] in RUN:
            f["position"] = [168 - (f["offset"] + f["width"] / 2), 144 - gap - f["depth"] / 2]
            f["rotation"] = 180 + tilt
            del f["offset"]


def test_gt15_tilted_off_wall_run_is_flagged_and_sent_back(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: scanned(d, 1.5, 2.5))
    rv = sr.review(house, "kitchen")
    for code in ("SCAN-02", "SCAN-03"):
        assert {f.where for f in rv.flags if f.code == code} == set(RUN), code
    # four doubtful built-ins on one wall: the run is in doubt, so it's a rescan request
    assert [r["wall"] for r in rv.rescans] == ["kitchen-w3"]
    assert set(rv.rescans[0]["items"]) == set(RUN)


def test_gt15_square_flush_run_passes(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: scanned(d, 0.0, 0.0))
    rv = sr.review(house, "kitchen")
    assert not {f.code for f in rv.flags} & {"SCAN-02", "SCAN-03"}
    assert rv.rescans == []
