"""scripts/decisions.py (SPEC §7.2) and the decision log's checks in validate.py. Synthetic sample house only."""

import copy
import json

import pytest
import yaml
import yamlio

import decisions as dec
import validate

SCN = "kitchen-island-shift-a"


def D(n, target=SCN, verdict="down", chips=("too-modern",), room="kitchen", day="2026-12-14", **extra):
    kind = "item" if "/" in target else "scenario"
    d = {"id": f"dec-{day}-{n:02d}", "target": target, "target_kind": kind, "verdict": verdict, "chips": list(chips),
         "user": "owner", "date": day, "scenario": target.split("/")[0], "option": "opt-a", "room": room, "source": "viewer"}
    d.update(extra)
    return d


def write_log(house, *decs):
    (house / "decisions").mkdir(exist_ok=True)
    (house / "decisions/log.yaml").write_text(yaml.safe_dump({"decisions": list(decs)}, sort_keys=False))


def problems(house):
    return [(s, c) for s, c, _, _ in dec.validate_log(house)]


# --- the vocabulary

def test_vocabulary_has_the_spec_chips_with_directions():
    v = dec.load_vocab()
    down = {i for i, c in v.items() if c["verdict"] == "down"}
    up = {i for i, c in v.items() if c["verdict"] == "up"}
    assert down == {"too-modern", "too-traditional", "too-pricey", "too-busy", "wrong-color", "wont-fit", "not-practical", "dont-need"}
    assert up == {"love-the-color", "love-the-style", "great-value", "practical", "more-like-this"}
    assert all(c["label"] for c in v.values())
    assert dec.style_tags(v) == {"too-modern": "modern", "too-traditional": "traditional", "too-busy": "busy"}


# --- current and context

def test_current_drops_superseded_decisions():
    log = [D(1), D(2, verdict="up", chips=(), supersedes="dec-2026-12-14-01"), D(3, target=f"{SCN}/x-y")]
    assert [d["id"] for d in dec.current(log)] == ["dec-2026-12-14-02", "dec-2026-12-14-03"]


def test_context_is_current_decisions_of_the_room_with_avoid_tags(house):
    write_log(house, D(1), D(2, verdict="up", chips=("practical",), supersedes="dec-2026-12-14-01"),
              D(3, target="other-scn", room="dining", chips=("too-busy", "wont-fit"), note="no"),
              D(4, target=f"{SCN}/kitchen-base-west", chips=("too-modern", "too-busy", "wont-fit"), note="clashes"))
    kitchen = dec.context(house, "kitchen")
    assert [d["id"] for d in kitchen] == ["dec-2026-12-14-02", "dec-2026-12-14-04"]
    assert "avoid_tags" not in kitchen[0]
    assert kitchen[1]["avoid_tags"] == ["busy", "modern"] and kitchen[1]["note"] == "clashes"
    assert [d["id"] for d in dec.context(house, "dining")] == ["dec-2026-12-14-03"]
    assert len(dec.context(house)) == 3


def test_context_with_no_log_is_empty(house, capsys):
    assert dec.context(house, "kitchen") == []
    assert dec.main(["context", str(house), "--room", "kitchen"]) == 0
    assert capsys.readouterr().out.strip() == "[]"


def test_context_cli_prints_compact_json(house, capsys):
    write_log(house, D(1))
    assert dec.main(["context", str(house), "--room", "kitchen"]) == 0
    out = capsys.readouterr().out.strip()
    assert "\n" not in out and ": " not in out
    assert json.loads(out)[0]["avoid_tags"] == ["modern"]


# --- validate.py checks the log

def test_a_valid_log_passes_the_validator(house):
    write_log(house, D(1), D(2, verdict="up", chips=("practical",), supersedes="dec-2026-12-14-01"))
    assert validate.validate(house).errors == []


@pytest.mark.parametrize("name,decs,code", [
    ("unknown chip", [D(1, chips=("too-shiny",))], "DEC-CHIP"),
    ("wrong direction", [D(1, verdict="up", chips=("too-modern",))], "DEC-CHIP"),
    ("duplicate id", [D(1), D(1, target=f"{SCN}/a-b")], "DEC-ID-DUP"),
    ("supersedes missing", [D(1, supersedes="dec-2026-12-01-09")], "DEC-SUPERSEDES"),
    ("supersedes a later one", [D(1, supersedes="dec-2026-12-14-02"), D(2)], "DEC-SUPERSEDES"),
    ("supersedes another target", [D(1), D(2, target=f"{SCN}/a-b", supersedes="dec-2026-12-14-01")], "DEC-SUPERSEDES"),
    ("supersedes itself", [D(1, supersedes="dec-2026-12-14-01")], "DEC-SUPERSEDES"),
    ("fork", [D(1), D(2, supersedes="dec-2026-12-14-01"), D(3, supersedes="dec-2026-12-14-01")], "DEC-FORK"),
    ("two current on a target", [D(1), D(2)], "DEC-CURRENT"),
    ("scenario target mismatch", [D(1, scenario="other-scn")], "DEC-TARGET"),
    ("item outside scenario", [D(1, target="x-y/a-b", scenario="other-scn", target_kind="scenario")], "DEC-TARGET"),
    ("item under a scenario that only shares a prefix", [D(1, target="bev-bar/x", scenario="bev")], "DEC-TARGET"),
    ("missing field", [{k: v for k, v in D(1).items() if k != "room"}], "DEC-SCHEMA"),
    ("bad source", [D(1, source="phone")], "DEC-SCHEMA"),
    ("bad id", [D(1, id="decision-1")], "DEC-SCHEMA"),
    ("extra field", [D(1, stars=3)], "DEC-SCHEMA"),
])
def test_log_errors(house, name, decs, code):
    write_log(house, *decs)
    assert ("ERROR", code) in problems(house)
    assert validate.validate(house).errors


def test_a_scenario_without_a_brief_is_only_a_warning(house):
    (house / "scenarios").mkdir()
    (house / "scenarios/other-scn.yaml").write_text(yaml.safe_dump(
        {"id": "other-scn", "room": "kitchen", "title": "t", "brief": "b", "status": "draft", "date": "2026-12-01"}))
    write_log(house, D(1))
    assert problems(house) == [("WARN", "DEC-SCENARIO")]
    assert validate.validate(house).errors == []
    (house / "scenarios" / f"{SCN}.yaml").write_text(yaml.safe_dump(
        {"id": SCN, "room": "kitchen", "title": "t", "brief": "b", "status": "draft", "date": "2026-12-01"}))
    assert problems(house) == []


def test_no_scenarios_folder_means_no_warning(house):
    write_log(house, D(1))
    assert problems(house) == []


def test_broken_yaml_is_an_error_not_a_crash(house):
    (house / "decisions").mkdir()
    (house / "decisions/log.yaml").write_text("decisions: [unclosed\n")
    assert problems(house) == [("ERROR", "DEC-YAML")]
    (house / "decisions/log.yaml").write_text("- just a list\n")
    assert ("ERROR", "DEC-SCHEMA") in problems(house)


def test_an_empty_log_is_fine(house):
    (house / "decisions").mkdir()
    (house / "decisions/log.yaml").write_text("decisions:\n")
    assert problems(house) == []
    with pytest.raises(dec.DataError):
        (house / "decisions/log.yaml").write_text("decisions: 3\n")
        dec.load_log(house)


# --- check-proposal

def option(oid, shaped=(), tags=()):
    o = {"id": oid, "shaped_by": list(shaped)}
    if tags:
        o["tags"] = list(tags)
    return o


def proposal(options, considered=(), room="kitchen"):
    return {"room": room, "decisions_considered": list(considered), "options": options}


def test_a_proposal_that_honours_the_log_has_no_problems(house):
    write_log(house, D(1))
    p = proposal([option("a", ["dec-2026-12-14-01"], ["traditional"]), option("b", ["dec-2026-12-14-01"])], ["dec-2026-12-14-01"])
    assert dec.check_proposal(house, p) == []


def test_a_decision_left_out_of_decisions_considered(house):
    write_log(house, D(1), D(2, target=f"{SCN}/a-b", chips=("too-busy",)))
    p = proposal([option("a", ["dec-2026-12-14-01"])], ["dec-2026-12-14-01"])
    assert dec.check_proposal(house, p) == ["decisions_considered leaves out dec-2026-12-14-02 (thumbs down on kitchen-island-shift-a/a-b)"]


def test_a_superseded_decision_need_not_be_cited(house):
    write_log(house, D(1), D(2, verdict="up", chips=(), supersedes="dec-2026-12-14-01"))
    p = proposal([option("a", ["dec-2026-12-14-02"], ["modern"])], ["dec-2026-12-14-02"])
    assert dec.check_proposal(house, p) == []                     # the thumbs-down is gone, so modern is allowed


def test_a_decision_of_another_room_need_not_be_cited(house):
    write_log(house, D(1, room="dining"))
    assert dec.check_proposal(house, proposal([option("a")])) == []


def test_a_modern_tag_after_a_too_modern_thumbs_down(house):
    write_log(house, D(1))
    p = proposal([option("a", ["dec-2026-12-14-01"], ["Modern", "warm"])], ["dec-2026-12-14-01"])
    assert dec.check_proposal(house, p) == ["option a: carries the tag 'modern', which dec-2026-12-14-01 passed on"]


def test_the_style_chip_must_be_on_a_thumbs_down(house):
    write_log(house, D(1, verdict="up", chips=("love-the-style",)))
    p = proposal([option("a", ["dec-2026-12-14-01"], ["modern"])], ["dec-2026-12-14-01"])
    assert dec.check_proposal(house, p) == []


def test_unknown_ids_are_reported(house):
    write_log(house, D(1))
    p = proposal([option("a", ["dec-2026-12-14-01", "dec-2026-01-01-09"])], ["dec-2026-12-14-01", "dec-2026-01-01-08"])
    out = dec.check_proposal(house, p)
    assert out == ["decisions_considered: 'dec-2026-01-01-08' is not in the decision log",
                   "option a: shaped_by 'dec-2026-01-01-09' is not in the decision log"]


def test_an_option_with_empty_shaped_by_needs_an_empty_context(house):
    p = proposal([option("a")])
    assert dec.check_proposal(house, p) == []                     # no log: nothing to shape it
    write_log(house, D(1))
    out = dec.check_proposal(house, proposal([option("a"), option("b", ["dec-2026-12-14-01"])], ["dec-2026-12-14-01"]))
    assert out == ["option a: shaped_by is empty, but 1 decision(s) apply to the kitchen room"]


def test_shaped_by_must_be_current_and_in_the_room(house):
    write_log(house, D(1), D(2, supersedes="dec-2026-12-14-01", chips=("too-busy",)),
              D(3, target=f"{SCN}/a-b", room="bedroom"))
    ids = ["dec-2026-12-14-02"]
    out = dec.check_proposal(house, proposal([option("a", ["dec-2026-12-14-01", "dec-2026-12-14-03", "dec-2026-12-14-02"])], ids))
    assert out == ["option a: shaped_by 'dec-2026-12-14-01' is superseded by dec-2026-12-14-02",
                   "option a: shaped_by 'dec-2026-12-14-03' is not in the current context for the kitchen room"]


def test_tags_are_stripped_and_lowercased(house):
    write_log(house, D(1))
    out = dec.check_proposal(house, proposal([option("a", ["dec-2026-12-14-01"], [" Modern "])], ["dec-2026-12-14-01"]))
    assert len(out) == 1 and "'modern'" in out[0]


def test_a_proposal_without_a_room_is_a_data_error(house, tmp_path, capsys):
    write_log(house, D(1))
    p = proposal([option("a")])
    del p["room"]
    with pytest.raises(dec.DataError, match="no `room`"):
        dec.check_proposal(house, p)
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p))
    assert dec.main(["check-proposal", str(house), str(f)]) == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_updated_must_be_an_iso_time(house):
    write_log(house, D(1, updated="yesterday"))
    assert ("ERROR", "DEC-SCHEMA") in problems(house)
    write_log(house, D(1, updated="2026-12-14T10:00:00.5+00:00"))
    assert problems(house) == []


def test_missing_decisions_considered_is_a_problem(house):
    p = proposal([option("a")])
    del p["decisions_considered"]
    assert dec.check_proposal(house, p) == ["the proposal has no `decisions_considered` list"]


def test_check_proposal_cli(house, tmp_path, capsys):
    write_log(house, D(1))
    f = tmp_path / "p.json"
    good = proposal([option("a", ["dec-2026-12-14-01"])], ["dec-2026-12-14-01"])
    f.write_text(json.dumps(good))
    assert dec.main(["check-proposal", str(house), str(f)]) == 0 and capsys.readouterr().out == ""
    bad = copy.deepcopy(good)
    bad["options"][0]["tags"] = ["modern"]
    bad["decisions_considered"] = []
    f.write_text(json.dumps(bad))
    assert dec.main(["check-proposal", str(house), str(f)]) == 1
    assert len(capsys.readouterr().out.strip().splitlines()) == 2
    f.write_text("[]")
    assert dec.main(["check-proposal", str(house), str(f)]) == 2
    assert dec.main(["check-proposal", str(house), str(tmp_path / "none.json")]) == 2
    assert dec.main(["context", str(tmp_path / "nope")]) == 2
    assert yamlio.load("a: 1") == {"a": 1}


# --- the docs agree with the data

def test_spec_and_skill_name_the_same_chips_and_commands():
    root = dec.ENGINE_ROOT
    spec, skill = (root / "SPEC.md").read_text().lower(), (root / "SKILL.md").read_text()
    for chip in dec.load_vocab().values():
        assert chip["label"].lower() in spec, chip["label"]
    for command in ("scripts/feedback_sync.py <data-repo> --input rows.json", "scripts/decisions.py context <data-repo> --room",
                    "scripts/decisions.py check-proposal <data-repo> <proposal.json>", "--add --target"):
        assert command in skill, command
