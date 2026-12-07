"""GT-10 (SPEC §11.1): the capture checklist targets the missing or lowest-confidence values
that block the next step (the kitchen rules), and has at most 10 items.

Runs on the synthetic sample house. The real house runs in the private data repo.
"""

from conftest import SAMPLE, edit_yaml

import capture_checklist as cc

CONF_ORDER = {None: 0, "L": 1, "M": 2, "H": 3}


def test_gt10_at_most_ten_items_and_none_already_certain():
    out = cc.build(SAMPLE, "kitchen")
    assert 0 < len(out["items"]) <= 10
    targets = {t for it in out["items"] for t in it["targets"]}
    # tape-measured (confidence H) values in the sample never come back
    assert "kitchen.ceiling_height" not in targets
    assert "kitchen-w1.length" not in targets
    assert "kitchen-w3-win1.width" not in targets
    assert all(it["conf"] != "H" for it in out["items"])


def test_gt10_blocking_values_lead_and_missing_beats_uncertain(house):
    # drop the sink: the sink rules can't run, so locating it must come first
    edit_yaml(house / "rooms/kitchen.yaml",
              lambda d: d.update(fixtures=[f for f in d["fixtures"] if f["kind"] != "sink"]))
    items = cc.build(house, "kitchen")["items"]
    assert items[0]["conf"] is None and "sink" in items[0]["what"].lower()
    ranks = [CONF_ORDER[it["conf"]] for it in items]
    assert ranks == sorted(ranks)
    # the island aisles (KIT-01) come before walls and windows at the same confidence
    kinds = [("aisle" if "KIT-01" in it["rules"] and "Island" in it["what"] and "size" not in it["what"]
              else "other") for it in items]
    assert kinds.index("aisle") < next(i for i, it in enumerate(items) if it["what"].startswith("Wall"))


def test_gt10_caps_a_long_list_at_ten(house):
    def many_doors(d):
        # eight narrow doors on the 144 in west wall, clear of the existing passage (36-72 in)
        d["openings"] += [{"id": f"kitchen-w4-extra{i}", "kind": "door", "wall": "kitchen-w4",
                           "offset": off, "width": 10} for i, off in enumerate((0, 12, 24, 72, 84, 96, 108, 120))]
    edit_yaml(house / "rooms/kitchen.yaml", many_doors)
    items = cc.build(house, "kitchen")["items"]
    assert len(items) == 10


def test_gt10_never_reasks_a_taped_target(house):
    # SPEC §7.1: a value already in a tape session never comes back, even before the room file is updated
    before = {t for it in cc.build(house, "kitchen")["items"] for t in it["targets"]}
    assert "kitchen:island-north-aisle" not in before        # taped in the sample session (c6)
    edit_yaml(house / "measurements/tape-sample-1.yaml",
              lambda d: d["checks"].append({"id": "c7", "target": "kitchen:island-east-aisle", "value": 40.5}))
    after = {t for it in cc.build(house, "kitchen")["items"] for t in it["targets"]}
    assert "kitchen:island-east-aisle" in before and "kitchen:island-east-aisle" not in after
