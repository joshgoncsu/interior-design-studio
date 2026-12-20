"""scripts/scenario.py (SPEC §8.4): apply is all or nothing and stamps every planned edit; check reports new, gone and
changed findings against a base. Synthetic sample house only, always a copy."""

import copy
import json
import os
import subprocess

import pytest
import yamlio

import scenario as sc
from conftest import SAMPLE, edit_yaml

AISLE_CABINET = {"list": "fixtures", "id": "kitchen-base-aisle", "kind": "base-cabinet", "position": [130, 66],
                 "rotation": 90, "width": 24, "depth": 24, "height": 36}
WEST_CABINET = {"list": "fixtures", "id": "kitchen-base-w1", "kind": "base-cabinet", "wall": "kitchen-w4",
                "offset": 24, "width": 12, "depth": 24, "height": 36}


def option(oid="opt-a", add=(), remove=(), change=(), **extra):
    o = {"id": oid, "title": "t", "rationale": "r", "shaped_by": [],
         "expected_findings": [], "structural": [],
         "patch": {"add": copy.deepcopy(list(add)), "remove": list(remove), "change": copy.deepcopy(list(change))}}
    o.update(extra)
    return o


def proposal(*options, room="kitchen"):
    return {"room": room, "scenario": "sc-test", "decisions_considered": [], "options": list(options) or [option(add=[WEST_CABINET]), option("opt-b", add=[AISLE_CABINET])]}


def write(tmp_path, prop, name="p.json"):
    p = tmp_path / name
    p.write_text(json.dumps(prop))
    return p


def run(capsys, *argv):
    rc = sc.main([str(a) for a in argv])
    out = capsys.readouterr()
    return rc, out.out, out.err


def apply(capsys, house, tmp_path, prop, oid="opt-a", *extra):
    return run(capsys, "apply", house, "--proposal", write(tmp_path, prop), "--option", oid, "--date", "2026-12-11", *extra)


def kitchen(house):
    return yamlio.load(house / "rooms/kitchen.yaml")


def item(house, iid):
    return next(i for c in ("fixtures", "objects") for i in kitchen(house)[c] if i["id"] == iid)


def refused(capsys, house, tmp_path, prop, text, oid="opt-a"):
    before = (house / "rooms/kitchen.yaml").read_bytes()
    rc, out, err = apply(capsys, house, tmp_path, prop, oid)
    assert rc == 2 and out == ""
    assert err.count("\n") == 1 and err.startswith("scenario: ") and text in err, err
    assert (house / "rooms/kitchen.yaml").read_bytes() == before


# --------------------------------------------------------------------------- the proposal schema

def test_proposal_schema_accepts_a_good_proposal():
    assert list(sc.proposal_validator().iter_errors(proposal())) == []


@pytest.mark.parametrize("mutate", [
    lambda p: p["options"].pop(),                                              # one option
    lambda p: p["options"].extend([copy.deepcopy(p["options"][0])] * 2),       # four options
    lambda p: p["options"][0]["patch"].update(add=[], remove=[], change=[]),   # empty patch
    lambda p: p["options"][0]["patch"]["add"][0].update(prov={"conf": "H"}),                  # apply stamps prov, never the drafter
    lambda p: p["options"][0]["patch"]["add"][0].update(list="walls"),
    lambda p: p["options"][0]["patch"]["add"][0].update(kind="sofa"),
    lambda p: p["options"][0]["patch"]["add"][0].pop("depth"),
    lambda p: p["options"][0]["patch"]["add"][0].pop("offset"),                # neither wall+offset nor position
    lambda p: p["options"][0].pop("shaped_by"),                                # every option says what shaped it
    lambda p: p.pop("decisions_considered"),
    lambda p: p["options"][0].update(shaped_by=["not-a-decision"]),
    lambda p: p["options"][0].update(tags=["Not Kebab"]),
    lambda p: p["options"][0].pop("structural"),
    lambda p: p["options"][0].update(extra=1),
    lambda p: p["options"][0]["patch"]["change"].append({"id": "kitchen-island", "set": {}}),
    lambda p: p["options"][0]["patch"]["change"].append({"id": "kitchen-island", "set": {"kind": "sink"}}),
    lambda p: p["options"][0]["patch"]["change"].append({"id": "kitchen-island", "set": {"width": -1}}),
    lambda p: p["options"][0].update(id="Not Kebab"),
], ids=range(18))
def test_proposal_schema_rejects(mutate):
    p = proposal()
    mutate(p)
    assert list(sc.proposal_validator().iter_errors(p))


def test_options_may_cite_decisions_and_carry_style_tags():
    o = option(add=[WEST_CABINET], shaped_by=["dec-2026-12-10-03"], tags=["farmhouse", "warm"])
    p = proposal(o, option("opt-b", add=[AISLE_CABINET]))
    p["decisions_considered"] = ["dec-2026-12-10-03"]
    assert list(sc.proposal_validator().iter_errors(p)) == []


def test_object_add_needs_position_and_no_list_mixups():
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    ok = proposal(option(add=[stool]), option("opt-b", add=[WEST_CABINET]))
    assert list(sc.proposal_validator().iter_errors(ok)) == []
    bad = copy.deepcopy(ok)
    bad["options"][0]["patch"]["add"][0]["mount_height"] = 3       # objects have no mount_height
    assert list(sc.proposal_validator().iter_errors(bad))


# --------------------------------------------------------------------------- apply: refusals

def test_refuses_a_proposal_that_is_not_json(capsys, house, tmp_path):
    p = tmp_path / "p.json"
    p.write_text("{nope")
    rc, _, err = run(capsys, "apply", house, "--proposal", p, "--option", "opt-a")
    assert rc == 2 and "can't read it as JSON" in err and err.count("\n") == 1


def test_refuses_a_proposal_that_fails_its_schema(capsys, house, tmp_path):
    p = proposal()
    p["options"].pop()
    refused(capsys, house, tmp_path, p, "doesn't match its schema")


def test_refuses_an_unknown_option(capsys, house, tmp_path):
    refused(capsys, house, tmp_path, proposal(), "option 'nope' isn't in the proposal", oid="nope")


def test_refuses_duplicate_option_ids(capsys, house, tmp_path):
    refused(capsys, house, tmp_path, proposal(option(add=[WEST_CABINET]), option(add=[AISLE_CABINET])), "unique")


def test_refuses_a_missing_room(capsys, house, tmp_path):
    refused(capsys, house, tmp_path, proposal(room="garage"), "room 'garage' not found")


def test_refuses_a_missing_model_folder(capsys, tmp_path):
    rc, _, err = run(capsys, "apply", tmp_path / "none", "--proposal", write(tmp_path, proposal()), "--option", "opt-a")
    assert rc == 2 and "model folder not found" in err


def test_refuses_a_bad_date(capsys, house, tmp_path):
    rc, _, err = run(capsys, "apply", house, "--proposal", write(tmp_path, proposal()), "--option", "opt-a", "--date", "12/11")
    assert rc == 2 and "YYYY-MM-DD" in err


@pytest.mark.parametrize("patch_item, text", [
    ({"remove": ["kitchen-ghost"]}, "'kitchen-ghost' isn't a fixture or object"),
    ({"remove": ["kitchen-island", "kitchen-island"]}, "removed twice"),
    ({"remove": ["kitchen-w3"]}, "isn't a fixture or object"),                      # a wall is not patchable
    ({"change": [{"id": "kitchen-ghost", "set": {"width": 30}}]}, "'kitchen-ghost' isn't a fixture or object"),
    ({"change": [{"id": "kitchen-island", "set": {"width": 30}}] * 2}, "changed twice"),
    ({"remove": ["kitchen-island"], "change": [{"id": "kitchen-island", "set": {"width": 30}}]}, "both removed and changed"),
    ({"add": [dict(WEST_CABINET, id="kitchen-island")]}, "already used in the house"),
    ({"add": [dict(WEST_CABINET, id="dining")]}, "already used in the house"),          # another entity kind
    ({"add": [WEST_CABINET, WEST_CABINET]}, "added twice"),
    ({"add": [dict(WEST_CABINET, wall="kitchen-w9")]}, "wall 'kitchen-w9' isn't in room"),
    ({"add": [dict(AISLE_CABINET, zone="kitchen-nope")]}, "zone 'kitchen-nope' isn't in room"),
    ({"change": [{"id": "kitchen-island", "set": {"wall": "dining-w1"}}]}, "wall 'dining-w1' isn't in room"),
    ({"change": [{"id": "kitchen-island", "set": {"zone": "dining-zone"}}]}, "zone 'dining-zone' isn't in room"),
    ({"change": [{"id": "kitchen-stool-1", "set": {"mount_height": 30}}]}, "has no field mount_height"),
])
def test_refuses_a_patch_that_does_not_fit_the_model(capsys, house, tmp_path, patch_item, text):
    o = option(**patch_item) if "add" not in patch_item else option(add=patch_item["add"])
    refused(capsys, house, tmp_path, proposal(o, option("opt-b", add=[WEST_CABINET])), text)


def test_other_room_ids_count_as_taken(capsys, house, tmp_path):
    dining_item = yamlio.load(house / "rooms/dining.yaml")["fixtures"][0]["id"] if yamlio.load(house / "rooms/dining.yaml").get("fixtures") \
        else yamlio.load(house / "rooms/dining.yaml")["objects"][0]["id"]
    refused(capsys, house, tmp_path, proposal(option(add=[dict(AISLE_CABINET, id=dining_item)]), option("opt-b", add=[WEST_CABINET])),
            "already used in the house")


def test_an_item_of_another_room_cannot_be_removed(capsys, house, tmp_path):
    d = yamlio.load(house / "rooms/dining.yaml")
    other = (d.get("fixtures") or d.get("objects"))[0]["id"]
    refused(capsys, house, tmp_path, proposal(option(remove=[other]), option("opt-b", add=[WEST_CABINET])), "isn't a fixture or object")


def test_restores_the_file_byte_for_byte_when_the_edit_fails_validation(capsys, house, tmp_path):
    too_far = dict(WEST_CABINET, id="kitchen-base-far", offset=500)
    refused(capsys, house, tmp_path, proposal(option(add=[too_far]), option("opt-b", add=[AISLE_CABINET])), "fails validation")


def test_restores_even_when_the_rules_check_blows_up(capsys, house, tmp_path, monkeypatch):
    before = (house / "rooms/kitchen.yaml").read_bytes()
    calls = []
    real = sc.snapshot

    def flaky(model, rooms=None, against=None):
        calls.append(1)
        if len(calls) == 2:                                # the after-edit snapshot
            raise sc.DataError("boom")
        return real(model, rooms, against)
    monkeypatch.setattr(sc, "snapshot", flaky)
    rc, _, err = apply(capsys, house, tmp_path, proposal())
    assert rc == 2 and "boom" in err
    assert (house / "rooms/kitchen.yaml").read_bytes() == before


def test_refuses_a_model_that_already_has_errors(capsys, house, tmp_path):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["walls"].pop())
    before = (house / "rooms/kitchen.yaml").read_bytes()
    rc, _, err = apply(capsys, house, tmp_path, proposal())
    assert rc == 2 and "before the edit" in err
    assert (house / "rooms/kitchen.yaml").read_bytes() == before


def test_argparse_problems_exit_2_in_one_line(capsys):
    with pytest.raises(SystemExit) as e:
        sc.main(["apply"])
    assert e.value.code == 2 and capsys.readouterr().err.startswith("scenario: ")


def test_internal_errors_are_one_line(capsys, house, tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "cmd_check", lambda a: 1 / 0)
    rc, _, err = run(capsys, "check", house)
    assert rc == 2 and "internal error: ZeroDivisionError" in err and err.count("\n") == 1


# --------------------------------------------------------------------------- apply: stamping and output

def test_added_item_is_stamped_as_a_proposal(capsys, house, tmp_path):
    rc, out, err = apply(capsys, house, tmp_path, proposal())
    assert rc == 0 and err == ""
    added = item(house, "kitchen-base-w1")
    assert added["prov"] == {"src": "proposal", "date": yamlio.load("d: 2026-12-11")["d"], "conf": "L", "note": "opt-a"}
    assert "list" not in added
    assert out.startswith("applied opt-a to room kitchen; 1 added, 0 removed, 0 changed")
    assert "# re-check against base before this edit" in out and "Left and right mean" in out


def test_added_object_goes_to_the_objects_list(capsys, house, tmp_path):
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    apply(capsys, house, tmp_path, proposal(option(add=[stool]), option("opt-b", add=[WEST_CABINET])))
    assert any(o["id"] == "kitchen-stool-3" and o["prov"]["src"] == "proposal" for o in kitchen(house)["objects"])
    assert all(f["id"] != "kitchen-stool-3" for f in kitchen(house)["fixtures"])


def test_added_item_creates_a_missing_list(capsys, house, tmp_path):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d.pop("objects"))
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    rc, *_ = apply(capsys, house, tmp_path, proposal(option(add=[stool]), option("opt-b", add=[WEST_CABINET])))
    assert rc == 0 and [o["id"] for o in kitchen(house)["objects"]] == ["kitchen-stool-3"]


def test_changed_numbers_become_measured_values(capsys, house, tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"width": 36, "depth": 21}}]
    rc, *_ = apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    assert rc == 0
    cab = item(house, "kitchen-base-n1")
    for field, v in (("width", 36), ("depth", 21)):
        assert cab[field]["v"] == v and cab[field]["src"] == "proposal" and cab[field]["conf"] == "L" and cab[field]["note"] == "opt-a"
    assert "prov" not in cab                                   # a number carries its own provenance: the item keeps its default
    assert cab["height"] == 36                                 # untouched fields stay plain


def test_changed_position_moves_provenance_to_the_item_and_keeps_the_old_one_in_the_note(capsys, house, tmp_path):
    ch = [{"id": "kitchen-island", "set": {"position": [72, 62], "rotation": 0}}]
    apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    isl = item(house, "kitchen-island")
    assert isl["position"] == [72, 62]
    assert isl["prov"]["src"] == "proposal" and isl["prov"]["note"] == "opt-a; was scan ev-scan-sample 2026-01-10 M"
    assert isl["prov"]["conf"] == "L"


def test_changed_wall_and_zone_stamp_the_item(capsys, house, tmp_path):
    ch = [{"id": "kitchen-stool-1", "set": {"zone": "kitchen-cook"}}, {"id": "kitchen-base-e1", "set": {"wall": "kitchen-w2"}}]
    rc, *_ = apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    assert rc == 0
    for iid in ("kitchen-stool-1", "kitchen-base-e1"):
        assert item(house, iid)["prov"]["src"] == "proposal"


def test_a_second_edit_notes_the_proposal_it_replaced(capsys, house, tmp_path):
    ch = [{"id": "kitchen-island", "set": {"position": [72, 62]}}]
    apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    ch2 = [{"id": "kitchen-island", "set": {"position": [72, 64]}}]
    apply(capsys, house, tmp_path, proposal(option("opt-c", change=ch2), option("opt-b", add=[WEST_CABINET])), "opt-c")
    assert item(house, "kitchen-island")["prov"]["note"] == "opt-c; was proposal 2026-12-11 L"


def test_an_item_without_its_own_prov_notes_the_room_provenance(capsys, house, tmp_path):
    ch = [{"id": "kitchen-island", "set": {"rotation": 0.0}}]
    apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    assert "was scan ev-scan-sample 2026-01-10 M" in item(house, "kitchen-island")["prov"]["note"]


def test_overhang_sides_become_measured_values(capsys, house, tmp_path):
    ch = [{"id": "kitchen-island", "set": {"overhang": {"s": 12}}}]
    rc, *_ = apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    assert rc == 0
    s = item(house, "kitchen-island")["overhang"]["s"]
    assert s["v"] == 12 and s["src"] == "proposal"


def test_remove_deletes_the_item(capsys, house, tmp_path):
    rc, out, _ = apply(capsys, house, tmp_path, proposal(option(remove=["kitchen-stool-2"]), option("opt-b", add=[WEST_CABINET])))
    assert rc == 0 and [o["id"] for o in kitchen(house)["objects"]] == ["kitchen-stool-1"]
    assert "0 added, 1 removed, 0 changed" in out


def test_every_planned_edit_has_src_proposal_inside_its_item(capsys, house, tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"width": 36}}, {"id": "kitchen-island", "set": {"position": [72, 62]}}]
    apply(capsys, house, tmp_path, proposal(option(add=[WEST_CABINET], change=ch), option("opt-b", add=[AISLE_CABINET])))
    for iid in ("kitchen-base-w1", "kitchen-base-n1", "kitchen-island"):
        assert sc.has_proposal(item(house, iid)), iid


def test_output_keeps_the_rest_of_the_model_intact(capsys, house, tmp_path):
    before = kitchen(house)
    apply(capsys, house, tmp_path, proposal())
    after = kitchen(house)
    assert after["walls"] == before["walls"] and after["polygon"] == before["polygon"] and after["zones"] == before["zones"]
    assert after["fixtures"][:-1] == before["fixtures"]
    assert sc.validation_errors(house) == []


def test_dry_run_writes_nothing_and_reports(capsys, house, tmp_path):
    before = {p: p.read_bytes() for p in house.rglob("*") if p.is_file()}
    rc, out, _ = apply(capsys, house, tmp_path, proposal(), "opt-b", "--dry-run")
    assert rc == 0 and out.startswith("dry run: nothing written") and "ERROR KIT-" in out
    assert {p: p.read_bytes() for p in house.rglob("*") if p.is_file()} == before


def test_dry_run_still_refuses_a_bad_patch(capsys, house, tmp_path):
    rc, _, err = apply(capsys, house, tmp_path, proposal(option(remove=["kitchen-ghost"]), option("opt-b", add=[WEST_CABINET])), "opt-a", "--dry-run")
    assert rc == 2 and "kitchen-ghost" in err


# --------------------------------------------------------------------------- git

GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(cwd, *args):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env={**os.environ, **GIT_ID})
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


@pytest.fixture
def repo(house):
    git(house, "init", "-q", "-b", "main")
    git(house, "add", "-A")
    git(house, "commit", "-q", "-m", "base")
    return house


def test_apply_refuses_a_checkout_on_main(capsys, repo, tmp_path):
    refused(capsys, repo, tmp_path, proposal(), "refusing to apply on the main branch")


def test_apply_works_on_a_scenario_branch_and_dry_run_is_fine_on_main(capsys, repo, tmp_path):
    rc, out, _ = apply(capsys, repo, tmp_path, proposal(), "opt-a", "--dry-run")
    assert rc == 0
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    rc, out, _ = apply(capsys, repo, tmp_path, proposal())
    assert rc == 0 and "applied opt-a" in out


def test_a_detached_head_is_not_main(capsys, repo, tmp_path):
    git(repo, "checkout", "-q", "--detach")
    assert apply(capsys, repo, tmp_path, proposal())[0] == 0


def test_apply_does_not_write_a_scenario_file(capsys, repo, tmp_path):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    apply(capsys, repo, tmp_path, proposal())
    assert not (repo / "scenarios").exists()


def commit_scenario(capsys, repo, tmp_path, oid="opt-a"):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    assert apply(capsys, repo, tmp_path, proposal(), oid)[0] == 0
    git(repo, "commit", "-q", "-am", "apply")


def test_default_base_is_the_merge_base_with_main(capsys, repo, tmp_path):
    commit_scenario(capsys, repo, tmp_path, "opt-b")
    short = git(repo, "rev-parse", "--short=7", "main")
    rc, out, err = run(capsys, "check", repo)
    assert rc == 1 and err == ""
    first = out.splitlines()[0]
    assert short in first and "merge base with main" in first and "new" in first
    assert "(planned)" in out


def test_default_base_follows_a_main_that_moved_on(capsys, repo, tmp_path):
    commit_scenario(capsys, repo, tmp_path, "opt-b")
    git(repo, "checkout", "-q", "main")
    (repo / "NOTES.txt").write_text("later work on main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "later")
    git(repo, "checkout", "-q", "scenario/sc-test-a")
    short = git(repo, "merge-base", "HEAD", "main")[:7]
    _, out, _ = run(capsys, "check", repo)
    assert short in out.splitlines()[0]


def test_scenario_file_base_wins_over_the_merge_base(capsys, repo, tmp_path):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test.yaml").write_text(f"id: sc-test\nroom: kitchen\ntitle: t\nbrief: b\nstatus: draft\ndate: 2026-01-12\noption: a\napplied: 2026-01-12\nbase: {base}\n")
    apply(capsys, repo, tmp_path, proposal())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "scenario")
    # the file is named for the longest match first: sc-test-a has none, so the suffix is stripped to sc-test
    rc, out, err = run(capsys, "check", repo)
    assert err == "" and f"{base[:7]}, scenario file" in out.splitlines()[0]


def test_longest_scenario_file_name_wins(repo, tmp_path):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test.yaml").write_text("id: sc-test\nbase: 0000000000000000000000000000000000000000\n")
    (repo / "scenarios/sc-test-a.yaml").write_text(f"id: sc-test-a\nbase: {base}\n")
    assert sc.scenario_base(repo, "scenario/sc-test-a") == (base, "sc-test-a.yaml")


def test_a_scenario_file_without_a_base_falls_through_to_the_merge_base(capsys, repo):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test-a.yaml").write_text("id: sc-test-a\nroom: kitchen\ntitle: t\nbrief: b\nstatus: draft\ndate: 2026-01-12\n")
    _, out, _ = run(capsys, "check", repo)
    assert "merge base with main" in out.splitlines()[0]


def test_a_scenario_base_that_is_not_in_git_is_a_usage_error(capsys, repo):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test-a.yaml").write_text("id: sc-test-a\nbase: deadbeefdeadbeef\n")
    rc, _, err = run(capsys, "check", repo)
    assert rc == 2 and "base commit 'deadbeefdeadbeef' not found" in err and err.count("\n") == 1


def test_an_unreadable_scenario_file_is_a_usage_error(capsys, repo):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test-a.yaml").write_text("a: [unclosed\n")
    rc, _, err = run(capsys, "check", repo)
    assert rc == 2 and "can't read it" in err


def test_a_non_scenario_branch_uses_the_merge_base(capsys, repo):
    git(repo, "checkout", "-q", "-b", "other")
    _, out, _ = run(capsys, "check", repo)
    assert "merge base with main" in out.splitlines()[0]


def test_no_main_and_no_scenario_file_asks_for_base(capsys, repo):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    git(repo, "branch", "-q", "-m", "main", "trunk")                       # no branch called main
    rc, _, err = run(capsys, "check", repo)
    assert rc == 2 and "pass --base" in err and err.count("\n") == 1


def test_base_as_a_git_ref(capsys, repo, tmp_path):
    commit_scenario(capsys, repo, tmp_path, "opt-b")
    rc, out, _ = run(capsys, "check", repo, "--base", "main")
    assert rc == 1 and "--base main" in out.splitlines()[0] and "ERROR KIT-" in out
    rc, out2, _ = run(capsys, "check", repo, "--base", "HEAD")                   # a scenario against itself
    assert "0 new, 0 gone, 0 changed" in out2.splitlines()[0]


def test_base_that_is_neither_folder_nor_ref(capsys, repo):
    rc, _, err = run(capsys, "check", repo, "--base", "no-such-ref")
    assert rc == 2 and "not a folder or a git ref" in err


def test_base_ref_without_git(capsys, house):
    rc, _, err = run(capsys, "check", house, "--base", "main")
    assert rc == 2 and "isn't in a git work tree" in err


def test_a_model_in_a_subfolder_of_the_repo(capsys, tmp_path, house):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "scenario/x")
    apply(capsys, house, tmp_path / "..", proposal())
    rc, out, err = run(capsys, "check", house)
    assert err == "" and "merge base with main" in out.splitlines()[0] and " 1 new" in out.splitlines()[0]


# --------------------------------------------------------------------------- check

def scenario_copy(capsys, house, tmp_path, oid):
    """(scenario dir, base dir): the sample house, and a copy with one option applied."""
    scen = tmp_path / "scenario"
    import shutil
    shutil.copytree(house, scen)
    assert apply(capsys, scen, tmp_path, proposal(), oid)[0] == 0
    return scen, house


def test_check_needs_a_base_outside_git(capsys, house):
    rc, out, err = run(capsys, "check", house)
    assert rc == 2 and out == "" and "pass --base" in err and err.count("\n") == 1


def test_check_missing_model(capsys, tmp_path):
    rc, _, err = run(capsys, "check", tmp_path / "none", "--base", tmp_path)
    assert rc == 2 and "model folder not found" in err


def test_check_a_scenario_with_a_new_error_exits_1(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-b")
    rc, out, err = run(capsys, "check", scen, "--base", base)
    assert rc == 1 and err == ""
    lines = out.splitlines()
    assert lines[0].startswith("# re-check against base directory") and "the scenario has 3 error(s)" in lines[0]
    assert "GONE" not in lines and "CHANGED" not in lines and "3 new, 0 gone, 0 changed, 5 unchanged" in lines[0]
    new = lines[lines.index("NEW") + 1: -1]
    assert [l.split()[0] for l in new] == ["ERROR", "ERROR", "ERROR"] and all(l.endswith("(planned)") for l in new)
    assert lines[-1] == "# Left and right mean as you face the wall from inside the room."
    assert out.count("Left and right mean") == 1


def test_check_a_scenario_without_errors_exits_0(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-a")
    rc, out, _ = run(capsys, "check", scen, "--base", base)
    assert rc == 0 and "the scenario has 0 error(s)" in out.splitlines()[0]


def test_check_an_unchanged_model_reports_only_the_summary(capsys, house):
    rc, out, _ = run(capsys, "check", house, "--base", SAMPLE)
    assert rc == 0 and "0 new, 0 gone, 0 changed" in out and "NEW" not in out.splitlines() and out.count("\n") == 2


def test_check_json_is_a_list_of_room_objects(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-b")
    rc, out, _ = run(capsys, "check", scen, "--base", base, "--format", "json")
    data = json.loads(out)
    assert rc == 1 and [r["room"] for r in data] == ["dining", "kitchen"]
    k = data[1]
    assert set(k) == {"room", "new", "gone", "changed", "unchanged"}
    errors = [f for f in k["new"] if f["severity"] == "ERROR"]
    assert errors and all(f["planned"] and "kitchen-base-aisle" in f["entities"] for f in errors if f["rule"] == "KIT-01")
    assert len(k["new"]) == 3 and k["gone"] == [] and k["unchanged"] == 5
    assert data[0]["new"] == [] and data[0]["unchanged"] == 0


def test_check_one_room_only(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-b")
    rc, out, _ = run(capsys, "check", scen, "--base", base, "--room", "dining", "--format", "json")
    assert rc == 0 and [r["room"] for r in json.loads(out)] == ["dining"]
    rc, _, err = run(capsys, "check", scen, "--base", base, "--room", "garage")
    assert rc == 2 and "garage" in err


def test_check_with_several_rooms_labels_them_in_text(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-b")
    _, out, _ = run(capsys, "check", scen, "--base", base)
    assert "# room: kitchen" in out and "# room: dining" not in out                       # no changes in dining


def test_check_refuses_a_scenario_that_does_not_validate(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-a")
    edit_yaml(scen / "rooms/kitchen.yaml", lambda d: d["walls"].pop())
    rc, _, err = run(capsys, "check", scen, "--base", base)
    assert rc == 2 and "the scenario model has" in err and err.count("\n") == 1


def test_check_refuses_a_base_that_does_not_validate(capsys, house, tmp_path):
    scen, base = scenario_copy(capsys, house, tmp_path, "opt-a")
    bad = tmp_path / "badbase"
    import shutil
    shutil.copytree(base, bad)
    edit_yaml(bad / "rooms/kitchen.yaml", lambda d: d["walls"].pop())
    rc, _, err = run(capsys, "check", scen, "--base", bad)
    assert rc == 2 and "the base model has" in err


def test_a_planned_move_changes_the_confidence_of_an_unchanged_aisle(capsys, house, tmp_path):
    """Moving the island 1 in north leaves the east aisle at 40 in, but its geometry is now a proposal (confidence L)."""
    ch = [{"id": "kitchen-island", "set": {"position": [72, 61]}}]
    assert apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))[0] == 0
    _, out, _ = run(capsys, "check", house, "--base", SAMPLE, "--format", "json")
    k = json.loads(out)[1]
    assert len(k["changed"]) == 1 and k["new"] == [] and k["gone"] == []
    c = k["changed"][0]
    assert c["before"]["values"]["confidence"] == "M" and c["after"]["values"]["confidence"] == "L" and c["after"]["planned"]
    _, text, _ = run(capsys, "check", house, "--base", SAMPLE)
    assert "[confidence M -> L]" in text and "(planned)" in text


# --------------------------------------------------------------------------- matching and pairing (no checker involved)

def f(sev="WARN", rule="KIT-01", detail="d", entities=("a", "b"), **values):
    return {"severity": sev, "rule": rule, "detail": detail, "entities": list(entities), "values": values, "source": ""}


def snap(findings, planned=()):
    return sc.Snapshot({"kitchen": {"room": "kitchen", "findings": findings, "summary": {"errors": sum(x["severity"] == "ERROR" for x in findings)}}},
                       {"kitchen": set(planned)})


def diff(base, scen, planned=()):
    return sc.compare(snap(base), snap(scen, planned))[0]


def test_same_key_same_text_is_unchanged():
    d = diff([f()], [f()])
    assert (d["new"], d["gone"], d["changed"], d["unchanged"]) == ([], [], [], 1)


def test_key_ignores_entity_order():
    d = diff([f(entities=("a", "b"))], [f(entities=("b", "a"))])
    assert d["unchanged"] == 1 and not d["new"]


def test_different_rule_or_entities_or_target_do_not_match():
    for other in (f(rule="KIT-02"), f(entities=("a", "c"))):
        d = diff([f()], [other])
        assert len(d["new"]) == 1 and len(d["gone"]) == 1 and d["unchanged"] == 0


def test_severity_change_is_a_change():
    d = diff([f("WARN")], [f("ERROR")])
    assert len(d["changed"]) == 1 and d["changed"][0]["before"]["severity"] == "WARN" and d["changed"][0]["after"]["severity"] == "ERROR"


def test_value_change_is_a_change_even_with_the_same_severity():
    d = diff([f(width=40.0)], [f(width=39.0, detail="d2")])
    assert len(d["changed"]) == 1 and d["unchanged"] == 0


def test_text_only_difference_with_equal_values_is_unchanged():
    d = diff([f(detail="x", width=40.0)], [f(detail="y", width=40.0)])
    assert d["unchanged"] == 1 and not d["changed"]


def test_identical_text_pairs_first_then_the_rest_in_order():
    base = [f(detail="one", n=1), f(detail="two", n=2), f(detail="three", n=3)]
    scen = [f(detail="three", n=3), f(detail="zzz", n=9), f(detail="one", n=1)]
    d = diff(base, scen)
    assert d["unchanged"] == 2                                  # one and three paired by text
    assert [(c["before"]["detail"], c["after"]["detail"]) for c in d["changed"]] == [("two", "zzz")]


def test_more_findings_on_a_key_are_new_and_fewer_are_gone():
    d = diff([f(detail="a")], [f(detail="a"), f(detail="b")])
    assert [x["detail"] for x in d["new"]] == ["b"] and d["unchanged"] == 1
    d = diff([f(detail="a"), f(detail="b")], [f(detail="a")])
    assert [x["detail"] for x in d["gone"]] == ["b"]


def test_new_findings_are_worst_first_then_by_rule():
    d = diff([], [f("INFO", "GEOM-01"), f("ERROR", "KIT-13", entities=("x",)), f("WARN", "KIT-01", entities=("y",)), f("ERROR", "KIT-01", entities=("z",))])
    assert [(x["severity"], x["rule"]) for x in d["new"]] == [("ERROR", "KIT-01"), ("ERROR", "KIT-13"), ("WARN", "KIT-01"), ("INFO", "GEOM-01")]


def test_planned_flag_comes_from_the_scenarios_planned_items():
    d = diff([], [f(entities=("p", "q")), f(entities=("q", "r"))], planned={"p"})
    assert [x["planned"] for x in d["new"]] == [True, False]


def test_a_room_missing_from_the_base_is_all_new():
    base = sc.Snapshot({}, {})
    d = sc.compare(base, snap([f()]))[0]
    assert len(d["new"]) == 1 and d["gone"] == []


def test_text_for_changed_and_gone_groups():
    d = sc.compare(snap([f("WARN", detail="old"), f("INFO", "GEOM-01", entities=("g",), detail="bye")]),
                   snap([f("ERROR", detail="new")], planned={"a"}))
    text = sc.render_text(d, "abc1234, scenario file", 1)
    lines = text.splitlines()
    assert lines[0] == "# re-check against base abc1234, scenario file: 0 new, 1 gone, 1 changed, 0 unchanged; the scenario has 1 error(s)"
    assert lines[1:5] == ["GONE", "INFO GEOM-01: bye", "CHANGED", "WARN KIT-01: old"]
    assert lines[5] == "  -> ERROR KIT-01: new (planned)"


# --------------------------------------------------------------------------- patching the file in place (comments and layout survive)

import difflib

COMMENTED = """\
# Header comment: kept.
# Second header line.
id: kitchen
name: Kitchen
floor: f1
prov: {src: assumed, date: 2026-01-10, conf: L}
polygon: [[0, 0], [168, 0], [168, 144], [0, 144]]

walls:
  - {id: kitchen-w1, from: [0, 0], to: [168, 0]}  # south

fixtures:
  # North run: kept
  - {id: kitchen-base-n1, kind: base-cabinet, wall: kitchen-w1, offset: 24, width: 42, depth: 24, height: 36}
  # a comment between items: kept
  - id: kitchen-sink
    kind: sink
    wall: kitchen-w1
    offset: 66   # inside comment
    width: 36
    depth: 24

  - {id: kitchen-base-n2, kind: base-cabinet, wall: kitchen-w1, offset: 126, width: 42, depth: 24, height: 36}

# before objects: kept
objects:
  - {id: kitchen-stool-1, kind: stool, position: [57, 33], width: 16, depth: 16}
notes: The end.
"""


def touched(old: str, new: str) -> list[str]:
    """The old lines a unified diff touches (removed or replaced), so a test can say which items a patch reached."""
    return [ln[1:].rstrip("\n") for ln in difflib.unified_diff(old.splitlines(True), new.splitlines(True), n=0)
            if ln.startswith("-") and not ln.startswith("---")]


CAB = dict(WEST_CABINET, wall="kitchen-w1")      # the commented test room has one wall, kitchen-w1


def edit_text(tmp_path, text, add=(), remove=(), change=()):
    """patched_room_text for a room file with `text`, using the patch's own planned edit."""
    path = tmp_path / "kitchen.yaml"
    path.write_text(text)
    room = yamlio.load(path)
    patch = {"add": copy.deepcopy(list(add)), "remove": list(remove), "change": copy.deepcopy(list(change))}
    edited = sc.plan_edits_data(room, patch, "opt-a", yamlio.load("d: 2026-12-11")["d"])
    return sc.patched_room_text(path, edited, patch), edited


def test_add_appends_to_the_list_in_the_style_of_its_last_item(tmp_path):
    new, edited = edit_text(tmp_path, COMMENTED, add=[CAB])
    assert touched(COMMENTED, new) == []                                  # nothing old changes: pure insertion
    lines = new.splitlines()
    i = lines.index("  - {id: kitchen-base-n2, kind: base-cabinet, wall: kitchen-w1, offset: 126, width: 42, depth: 24, height: 36}")
    assert lines[i + 1].startswith("  - {id: kitchen-base-w1, ") and "src: proposal" in lines[i + 1]
    assert lines[i + 2] == "" and lines[i + 3] == "# before objects: kept"
    assert yamlio.load(new) == edited


def test_add_in_block_style_when_the_last_item_is_block_style(tmp_path):
    text = COMMENTED.replace("  - {id: kitchen-base-n2, kind: base-cabinet, wall: kitchen-w1, offset: 126, width: 42, depth: 24, height: 36}\n",
                             "  - id: kitchen-base-n2\n    kind: base-cabinet\n    wall: kitchen-w1\n    offset: 126\n    width: 42\n    depth: 24\n")
    new, edited = edit_text(tmp_path, text, add=[CAB])
    assert touched(text, new) == []
    assert "  - id: kitchen-base-w1\n    kind: base-cabinet\n" in new and "    prov: {src: proposal, date: 2026-12-11, conf: L, note: opt-a}\n" in new


def test_add_an_object_goes_to_the_objects_list(tmp_path):
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    new, _ = edit_text(tmp_path, COMMENTED, add=[stool])
    lines = new.splitlines()
    assert lines[lines.index("objects:") + 2].startswith("  - {id: kitchen-stool-3")
    assert lines[-1] == "notes: The end." and touched(COMMENTED, new) == []


def test_add_creates_a_missing_list_at_the_end(tmp_path):
    text = COMMENTED.replace("objects:\n  - {id: kitchen-stool-1, kind: stool, position: [57, 33], width: 16, depth: 16}\n", "")
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    new, edited = edit_text(tmp_path, text, add=[stool])
    assert new.startswith(text) and new.endswith("\nobjects:\n  - id: kitchen-stool-3\n    kind: stool\n    position: [72, 33]\n    width: 16\n    depth: 16\n    prov: {src: proposal, date: 2026-12-11, conf: L, note: opt-a}\n") and edited["objects"][0]["id"] == "kitchen-stool-3"


def test_add_into_an_empty_flow_list_and_a_file_without_a_final_newline(tmp_path):
    text = COMMENTED.replace("objects:\n  - {id: kitchen-stool-1, kind: stool, position: [57, 33], width: 16, depth: 16}\n", "objects: []  # none yet\n")
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    new, _ = edit_text(tmp_path, text.rstrip("\n"), add=[stool])
    assert "objects:  # none yet\n  - id: kitchen-stool-3" in new.replace("objects: # none yet", "objects:  # none yet")


def test_remove_deletes_exactly_that_items_lines_and_keeps_comments(tmp_path):
    new, _ = edit_text(tmp_path, COMMENTED, remove=["kitchen-sink"])
    assert touched(COMMENTED, new) == ["  - id: kitchen-sink", "    kind: sink", "    wall: kitchen-w1",
                                       "    offset: 66   # inside comment", "    width: 36", "    depth: 24"]
    assert "# a comment between items: kept" in new and "# North run: kept" in new and new.startswith("# Header comment: kept.\n")


def test_remove_a_flow_item_and_a_whole_list(tmp_path):
    new, edited = edit_text(tmp_path, COMMENTED, remove=["kitchen-base-n1"])
    assert touched(COMMENTED, new) == ["  - {id: kitchen-base-n1, kind: base-cabinet, wall: kitchen-w1, offset: 24, width: 42, depth: 24, height: 36}"]
    new, edited = edit_text(tmp_path, COMMENTED, remove=["kitchen-stool-1"])
    assert "objects: []\n" in new and "kitchen-stool-1" not in new and edited["objects"] == [] and yamlio.load(new) == edited
    new, edited = edit_text(tmp_path, COMMENTED, remove=["kitchen-base-n1", "kitchen-sink", "kitchen-base-n2"])
    assert "fixtures: []\n" in new and "# North run: kept" in new


def test_change_replaces_only_that_item_in_its_own_style(tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"width": 36}}, {"id": "kitchen-sink", "set": {"position": [10, 10]}}]
    new, edited = edit_text(tmp_path, COMMENTED, change=ch)
    old = touched(COMMENTED, new)
    assert old[0].startswith("  - {id: kitchen-base-n1,") and "    offset: 66   # inside comment" in old and not any("n2" in o for o in old)
    assert "  - {id: kitchen-base-n1, kind: base-cabinet, wall: kitchen-w1, offset: 24, width: {v: 36, src: proposal" in new
    assert "  - id: kitchen-sink\n    kind: sink\n" in new and "    position: [10, 10]\n" in new      # still block style
    assert "# a comment between items: kept" in new and "  # North run: kept" in new
    assert yamlio.load(new) == edited


def test_remove_change_and_add_together(tmp_path):
    new, edited = edit_text(tmp_path, COMMENTED, add=[CAB], remove=["kitchen-sink"],
                            change=[{"id": "kitchen-base-n1", "set": {"depth": 21}}])
    assert yamlio.load(new) == edited
    assert [i["id"] for i in edited["fixtures"]] == ["kitchen-base-n1", "kitchen-base-n2", "kitchen-base-w1"]
    assert new.count("# ") == COMMENTED.count("# ") - 1               # only the comment inside the removed sink went


def test_a_patch_that_cannot_be_made_in_place_exits_2_and_changes_nothing(capsys, house, tmp_path, monkeypatch):
    before = (house / "rooms/kitchen.yaml").read_bytes()
    monkeypatch.setattr(sc, "patch_text", lambda *a, **k: "id: kitchen\n")        # a patch that doesn't match the edit
    rc, out, err = apply(capsys, house, tmp_path, proposal())
    assert rc == 2 and err == "scenario: couldn't patch kitchen.yaml in place\n"
    assert (house / "rooms/kitchen.yaml").read_bytes() == before


def test_a_file_shaped_unexpectedly_exits_2_not_a_traceback(capsys, house, tmp_path, monkeypatch):
    def broken(*a, **k):
        raise KeyError("fixtures")
    monkeypatch.setattr(sc, "patch_text", broken)
    rc, _, err = apply(capsys, house, tmp_path, proposal())
    assert rc == 2 and "couldn't patch kitchen.yaml in place" in err and err.count("\n") == 1


def test_apply_on_the_sample_house_changes_only_the_added_lines(capsys, house, tmp_path):
    before = (house / "rooms/kitchen.yaml").read_text()
    assert apply(capsys, house, tmp_path, proposal())[0] == 0
    after = (house / "rooms/kitchen.yaml").read_text()
    assert touched(before, after) == []                                      # header and comments untouched
    assert after.count("\n") - before.count("\n") == 1 and "# Synthetic 14 ft x 12 ft kitchen" in after


def synthetic_big_room(n: int = 35) -> str:
    """A generated ~700-line room file: the sample kitchen plus n block-style cabinets, with a header comment."""
    room = yamlio.load(SAMPLE / "rooms/kitchen.yaml")
    for k in range(n):
        room["fixtures"].append({"id": f"kitchen-extra-{k}", "kind": "base-cabinet", "wall": "kitchen-w3", "offset": 0, "width": 12,
                                 "depth": 24, "height": 36, "label": f"Extra cabinet {k}",
                                 "prov": {"src": "assumed", "date": yamlio.load("d: 2026-01-10")["d"], "conf": "L"}})
    import yaml
    return "# Generated synthetic room\n" + yaml.safe_dump(room, sort_keys=False, default_flow_style=False)


def test_adding_one_fixture_to_a_700_line_room_adds_only_that_item(tmp_path):
    text = synthetic_big_room()
    assert 650 <= text.count("\n") <= 800
    new, edited = edit_text(tmp_path, text, add=[CAB])
    diff = [ln for ln in difflib.unified_diff(text.splitlines(True), new.splitlines(True), n=0) if not ln.startswith(("---", "+++", "@@"))]
    assert all(ln.startswith("+") for ln in diff) and len(diff) <= 14       # one block item, nothing else
    assert yamlio.load(new) == edited and new.startswith("# Generated synthetic room\n")


# --------------------------------------------------------------------------- round 2: overhang merge and offset

def test_a_partial_overhang_change_keeps_the_sides_it_does_not_name(capsys, house, tmp_path):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["id"] == "kitchen-island").update(overhang={"s": 12, "n": 6}))
    ch = [{"id": "kitchen-island", "set": {"overhang": {"s": 10}}}]
    assert apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))[0] == 0
    ovh = item(house, "kitchen-island")["overhang"]
    assert ovh["n"] == 6 and ovh["s"]["v"] == 10 and ovh["s"]["src"] == "proposal"


def test_offset_can_be_changed_and_becomes_a_measured_value(capsys, house, tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"offset": 25}}]
    rc, out, err = apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))
    cab = item(house, "kitchen-base-n1")
    assert rc == 0 and cab["offset"]["v"] == 25 and cab["offset"]["src"] == "proposal"
    refused(capsys, house, tmp_path, proposal(option(change=[{"id": "kitchen-stool-1", "set": {"offset": 3}}]), option("opt-b", add=[WEST_CABINET])), "has no field offset")


def test_a_door_change_merges_field_by_field_and_marks_the_type(capsys, house, tmp_path):
    before = item(house, "kitchen-dishwasher").get("prov")
    ch = [{"id": "kitchen-dishwasher", "set": {"door": {"swing_depth": 26}}}]
    assert apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))[0] == 0
    dw = item(house, "kitchen-dishwasher")
    door = dw["door"]
    assert door["type"] == "drop-down" and door["swing_depth"]["v"] == 26 and door["swing_depth"]["src"] == "proposal"
    assert dw.get("prov") == before                  # a swing depth carries its own provenance: the item's is untouched


def test_a_door_type_and_swing_depth_together_mark_the_item_and_the_depth(capsys, house, tmp_path):
    ch = [{"id": "kitchen-dishwasher", "set": {"door": {"type": "side-hinged-left", "swing_depth": 20}}}]
    assert apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))[0] == 0
    dw = item(house, "kitchen-dishwasher")
    assert dw["door"]["type"] == "side-hinged-left" and dw["door"]["swing_depth"]["v"] == 20
    assert dw["prov"]["src"] == "proposal"


def test_a_swing_depth_alone_on_an_item_with_no_door_is_refused(capsys, house, tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"door": {"swing_depth": 20}}}]
    refused(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])),
            "a door change on an item with no door needs its type")


def test_an_empty_door_change_and_a_door_on_an_object_are_refused(capsys, house, tmp_path):
    refused(capsys, house, tmp_path, proposal(option(change=[{"id": "kitchen-base-n1", "set": {"door": {}}}]), option("opt-b", add=[WEST_CABINET])), "should be non-empty")
    refused(capsys, house, tmp_path, proposal(option(change=[{"id": "kitchen-stool-1", "set": {"door": {"type": "side-hinged-left"}}}]),
                                              option("opt-b", add=[WEST_CABINET])), "has no field door")


def test_the_no_field_message_has_the_right_article(capsys, house, tmp_path):
    refused(capsys, house, tmp_path, proposal(option(change=[{"id": "kitchen-stool-1", "set": {"offset": 3}}]), option("opt-b", add=[WEST_CABINET])),
            "an object has no field offset")


def test_a_door_type_can_be_set_on_an_item_with_no_door(capsys, house, tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"door": {"type": "side-hinged-left"}}}]
    assert apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))[0] == 0
    cab = item(house, "kitchen-base-n1")
    assert cab["door"] == {"type": "side-hinged-left"} and cab["prov"]["src"] == "proposal"


def test_notes_replace_the_item_notes_and_keep_its_provenance(capsys, house, tmp_path):
    before = item(house, "kitchen-base-n1").get("prov")
    ch = [{"id": "kitchen-base-n1", "set": {"notes": "Finished end panel on the exposed side."}}]
    assert apply(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])))[0] == 0
    cab = item(house, "kitchen-base-n1")
    assert cab["notes"] == "Finished end panel on the exposed side." and cab.get("prov") == before


def test_a_door_change_with_an_unknown_type_is_refused_by_the_schema(capsys, house, tmp_path):
    ch = [{"id": "kitchen-base-n1", "set": {"door": {"type": "barn"}}}]
    refused(capsys, house, tmp_path, proposal(option(change=ch), option("opt-b", add=[WEST_CABINET])), "barn")


def test_a_target_that_comes_or_goes_does_not_make_a_finding_new_and_gone():
    d = diff([f(detail="x")], [f(detail="x", target="kitchen:island-east-aisle")])
    assert (d["new"], d["gone"], d["changed"], d["unchanged"]) == ([], [], [], 1)
    d = diff([f(detail="x", target="t")], [f(detail="y")])
    assert d["unchanged"] == 1 and not d["new"] and not d["gone"]


def test_leftovers_pair_by_rule_and_items_with_identical_text_first():
    base = [f(detail="a", target="t1"), f(detail="b", target="t2")]
    scen = [f(detail="b"), f(detail="a", n=1)]
    d = diff(base, scen)
    assert d["unchanged"] == 1 and len(d["changed"]) == 1 and d["changed"][0]["before"]["detail"] == "a"


def test_a_leftover_with_a_different_severity_is_changed_not_new():
    d = diff([f("WARN", target="t")], [f("ERROR")])
    assert len(d["changed"]) == 1 and d["new"] == [] and d["gone"] == []


def test_gone_and_changed_before_carry_the_base_models_planned_flag():
    base = sc.Snapshot({"kitchen": {"room": "kitchen", "findings": [f(entities=("p",), detail="a"), f(rule="KIT-02", entities=("p",), detail="g")],
                                    "summary": {"errors": 0}}}, {"kitchen": {"p"}})
    scen = sc.Snapshot({"kitchen": {"room": "kitchen", "findings": [f("ERROR", entities=("p",), detail="a")], "summary": {"errors": 1}}}, {"kitchen": set()})
    d = sc.compare(base, scen)[0]
    assert d["gone"][0]["planned"] is True and d["changed"][0]["before"]["planned"] is True and d["changed"][0]["after"]["planned"] is False


# --------------------------------------------------------------------------- round 2: line endings, atomic writes

def test_crlf_room_files_keep_their_line_endings(capsys, house, tmp_path):
    path = house / "rooms/kitchen.yaml"
    crlf = path.read_bytes().replace(b"\n", b"\r\n")
    path.write_bytes(crlf)
    ch = [{"id": "kitchen-island", "set": {"position": [72, 62]}}]
    assert apply(capsys, house, tmp_path, proposal(option(add=[WEST_CABINET], remove=["kitchen-stool-2"], change=ch), option("opt-b", add=[AISLE_CABINET])))[0] == 0
    after = path.read_bytes()
    assert after.count(b"\n") == after.count(b"\r\n") and b"\n" not in after.replace(b"\r\n", b"")
    assert len(touched(crlf.decode(), after.decode())) <= 12      # only the three items' lines differ


def test_crlf_add_to_a_missing_and_an_empty_list(tmp_path):
    text = COMMENTED.replace("objects:\n  - {id: kitchen-stool-1, kind: stool, position: [57, 33], width: 16, depth: 16}\n", "objects: []\n").replace("\n", "\r\n")
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    new, edited = edit_text(tmp_path, text, add=[stool])
    assert "\n" not in new.replace("\r\n", "") and yamlio.load(new) == edited
    gone = text.replace("objects: []\r\n", "")
    new, edited = edit_text(tmp_path, gone, add=[stool])
    assert "\n" not in new.replace("\r\n", "") and new.startswith(gone)


def test_a_file_without_a_final_newline_can_take_an_add(tmp_path):
    text = COMMENTED.rstrip("\n")
    new, edited = edit_text(tmp_path, text, add=[CAB])
    assert new.endswith("\n") and yamlio.load(new) == edited and new.endswith("\nnotes: The end.\n")


def test_the_room_file_is_replaced_atomically_and_keeps_its_mode(capsys, house, tmp_path):
    path = house / "rooms/kitchen.yaml"
    path.chmod(0o640)
    inode = path.stat().st_ino
    assert apply(capsys, house, tmp_path, proposal())[0] == 0
    assert path.stat().st_ino != inode and (path.stat().st_mode & 0o777) == 0o640
    assert sorted(p.name for p in (house / "rooms").iterdir()) == ["dining.yaml", "kitchen.yaml"]       # no temp file left


def test_a_failed_write_leaves_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "r.yaml"
    path.write_text("a: 1\n")
    monkeypatch.setattr(sc.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        sc.write_atomic(path, b"b: 2\n")
    assert path.read_text() == "a: 1\n" and [p.name for p in tmp_path.iterdir()] == ["r.yaml"]


# --------------------------------------------------------------------------- round 2: base resolution corners, planned objects

def test_a_scenario_file_without_a_base_does_not_stop_the_search(repo):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test-a.yaml").write_text("id: sc-test-a\nroom: kitchen\nbase: null\n")
    (repo / "scenarios/sc-test.yaml").write_text(f"id: sc-test\nbase: '{base}'\n")
    assert sc.scenario_base(repo, "scenario/sc-test-a") == (base, "sc-test.yaml")


def test_a_branch_that_is_not_a_scenario_branch_ignores_a_scenario_file_of_its_name(capsys, repo):
    git(repo, "checkout", "-q", "-b", "other")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/other.yaml").write_text("id: other\nroom: kitchen\ntitle: t\nbrief: b\nstatus: draft\ndate: 2026-01-12\n"
                                             "option: a\napplied: 2026-01-12\nbase: '0000000000000000000000000000000000000000'\n")
    assert sc.scenario_base(repo, "other") is None
    _, out, err = run(capsys, "check", repo)
    assert err == "" and "merge base with main" in out.splitlines()[0]


@pytest.mark.parametrize("base", ["0123456", "1234567"])
def test_an_unquoted_all_digit_base_is_a_usage_error_that_says_to_quote_it(repo, base):
    git(repo, "checkout", "-q", "-b", "scenario/num")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/num.yaml").write_text(f"id: num\nbase: {base}\n")        # YAML reads these as numbers (the first as octal)
    with pytest.raises(sc.DataError) as e:
        sc.scenario_base(repo, "scenario/num")
    assert "base must be a quoted string" in str(e.value) and "\n" not in str(e.value)


def test_a_quoted_base_and_a_trailing_comment(repo):
    git(repo, "checkout", "-q", "-b", "scenario/q")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/q.yaml").write_text(f'id: q\nbase: "{base}"  # the commit\n')
    assert sc.scenario_base(repo, "scenario/q") == (base, "q.yaml")
    (repo / "scenarios/q.yaml").write_text(f"id: q\nbase: {base[:10]} # short\n")
    assert sc.scenario_base(repo, "scenario/q")[0] == base


def test_a_planned_object_is_flagged_as_planned(capsys, house, tmp_path):
    stool = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16}
    assert apply(capsys, house, tmp_path, proposal(option(add=[stool]), option("opt-b", add=[WEST_CABINET])))[0] == 0
    assert "kitchen-stool-3" in sc.snapshot(house).planned["kitchen"]
    assert "kitchen-stool-1" not in sc.snapshot(house).planned["kitchen"]


# --------------------------------------------------------------------------- round 2: dry-run copy, schema errors, the documented example

def test_dry_run_copies_only_text_files(tmp_path, monkeypatch, house, capsys):
    (house / "evidence/scan.usdz").write_bytes(b"\0" * 10)
    (house / "evidence/photos").mkdir()
    (house / "evidence/photos/a.jpg").write_bytes(b"\0")
    seen = []
    real = sc.shutil.copytree

    def spy(src, dst, *a, **kw):          # copytree calls itself for each folder: the last, outermost call lists everything
        out = real(src, dst, *a, **kw)
        seen[:] = [str(p.relative_to(dst)) for p in __import__("pathlib").Path(dst).rglob("*") if p.is_file()]
        return out
    monkeypatch.setattr(sc.shutil, "copytree", spy)
    rc, _, err = apply(capsys, house, tmp_path, proposal(), "opt-a", "--dry-run")
    assert rc == 0, err
    assert "rooms/kitchen.yaml" in seen and not any(n.endswith((".usdz", ".jpg")) for n in seen)


def test_an_invalid_add_item_gets_an_error_naming_its_own_field(capsys, house, tmp_path):
    bad = dict(WEST_CABINET, kind="sofa")
    refused(capsys, house, tmp_path, proposal(option(add=[bad]), option("opt-b", add=[WEST_CABINET])), "add/0/kind: 'sofa' is not one of")
    obj = {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [1, 2], "width": 16}
    refused(capsys, house, tmp_path, proposal(option(add=[obj]), option("opt-b", add=[WEST_CABINET])), "'depth' is a required property")
    refused(capsys, house, tmp_path, proposal(option(add=[dict(WEST_CABINET, list="walls")]), option("opt-b", add=[WEST_CABINET])), "'walls' is not one of")


def test_the_drafter_doc_example_applies_cleanly_to_the_sample_house(capsys, house, tmp_path):
    import re
    text = (SAMPLE.parent / "agents/layout-drafter.md").read_text()
    prop = json.loads(re.search(r"```json\n(.*?)\n```", text, re.DOTALL).group(1))
    p = tmp_path / "example.json"
    p.write_text(json.dumps(prop))
    for o in prop["options"]:
        rc, out, err = run(capsys, "apply", house, "--proposal", p, "--option", o["id"], "--dry-run")
        assert rc == 0 and err == "", (o["id"], err)


def stray_colon_brief(repo):
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    (repo / "scenarios").mkdir()
    (repo / "scenarios/sc-test.yaml").write_text("id: sc-test\nroom: kitchen\ntitle: t\nbrief: b\nstatus: draft\ndate: 2026-01-12\n"
                                                   "notes: a machine (class: small)\n")


def test_a_brief_with_a_stray_colon_stops_check_and_dry_run_with_a_one_line_yaml_message(capsys, repo, tmp_path):
    stray_colon_brief(repo)
    rc, out, err = run(capsys, "check", repo)
    assert rc == 2 and out == "" and err.count("\n") == 1
    assert "VAL-YAML" in err and "scenarios/sc-test.yaml" in err, err
    rc, out, err = apply(capsys, repo, tmp_path, proposal(), "opt-a", "--dry-run")
    assert rc == 2 and out == "" and err.count("\n") == 1
    assert "VAL-YAML" in err and "scenarios/sc-test.yaml" in err, err


def test_check_ignores_an_invalid_brief_in_the_base_export(capsys, repo, tmp_path):
    # an old invalid brief on a fixed base commit must not block check (and with it the hook and CI) for good
    (repo / "scenarios").mkdir()
    (repo / "scenarios/old.yaml").write_text("id: old\nroom: kitchen\nstatus: maybe\n")      # fails its schema
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "old brief")
    git(repo, "checkout", "-q", "-b", "scenario/sc-test-a")
    (repo / "scenarios/old.yaml").unlink()                                                    # the branch drops it, then applies
    assert apply(capsys, repo, tmp_path, proposal(), "opt-b")[0] == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "apply")
    rc, out, err = run(capsys, "check", repo)
    assert err == "" and rc == 1 and "new" in out.splitlines()[0]
    (repo / "scenarios/old.yaml").write_text("id: old\nroom: kitchen\nstatus: maybe\n")      # invalid on the scenario side: still stops
    rc, out, err = run(capsys, "check", repo)
    assert rc == 2 and "scenarios/old.yaml" in err
