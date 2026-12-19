"""GT-07 (SPEC §11.1): feedback applied. A sample-house copy carries a thumbs-down "too modern" on a planned item of a
scenario. A proposal that cites that decision and has no modern-tagged option passes `decisions.py check-proposal`; one
that leaves it out of `decisions_considered`, or keeps a modern option, fails with the matching line.

This is the deterministic part. Whether the cited decision really shaped each option (rather than being quoted) is the
reviewer's, against docs/rubrics/layout-review.md item 5.
"""

import json

import decisions as dec
import feedback_sync as fs
import scenario as sc

SCN = "kitchen-island-shift-a"
ROW = {"target": f"{SCN}/kitchen-base-w1", "target_kind": "item", "verdict": "down", "chips": ["too-modern"],
       "note": "the glossy slab fronts feel too modern", "scenario": SCN, "option": "kitchen-shift-a", "room": "kitchen",
       "date": "2026-12-14", "updated": "2026-12-14T22:57:00.000Z"}
DEC_ID = "dec-2026-12-14-01"
WEST_CABINET = {"list": "fixtures", "id": "kitchen-base-w1", "kind": "base-cabinet", "wall": "kitchen-w4", "offset": 24,
                "width": 12, "depth": 24, "height": 36}


def option(oid, tags, shaped=(DEC_ID,)):
    return {"id": oid, "title": "t", "rationale": f"Leaves out the glossy slab fronts, which the owner passed on as too modern ({DEC_ID}).",
            "shaped_by": list(shaped), "tags": tags, "expected_findings": [], "structural": [],
            "patch": {"add": [WEST_CABINET], "remove": [], "change": []}}


def proposal(opts, considered=(DEC_ID,)):
    return {"room": "kitchen", "scenario": "gt07", "decisions_considered": list(considered), "options": opts}


def logged_house(house, tmp_path):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps([ROW]))
    assert fs.main([str(house), "--input", str(rows)]) == 0
    assert dec.load_log(house)[0]["id"] == DEC_ID
    return house


def check(house, prop):
    assert list(sc.proposal_validator().iter_errors(prop)) == []        # the fixture is a valid drafter proposal
    return dec.check_proposal(house, prop)


def test_gt07_a_proposal_that_cites_the_decision_and_drops_modern_passes(house, tmp_path):
    logged_house(house, tmp_path)
    assert check(house, proposal([option("gt07-a", ["traditional", "warm"]), option("gt07-b", ["farmhouse"])])) == []


def test_gt07_a_proposal_that_omits_the_decision_fails(house, tmp_path):
    logged_house(house, tmp_path)
    out = check(house, proposal([option("gt07-a", ["warm"]), option("gt07-b", [])], considered=()))
    assert out == [f"decisions_considered leaves out {DEC_ID} (thumbs down on {SCN}/kitchen-base-w1)"]


def test_gt07_a_proposal_that_keeps_a_modern_option_fails(house, tmp_path):
    logged_house(house, tmp_path)
    out = check(house, proposal([option("gt07-a", ["warm"]), option("gt07-b", ["modern", "minimal"])]))
    assert out == [f"option gt07-b: carries the tag 'modern', which {DEC_ID} passed on"]


def test_gt07_the_same_proposal_is_fine_without_the_decision(house):
    assert check(house, proposal([option("gt07-a", ["modern"], shaped=()), option("gt07-b", [], shaped=())], considered=())) == []
