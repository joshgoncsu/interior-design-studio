"""scripts/feedback_sync.py (SPEC §7.2): viewer rows and chat decisions become decisions in decisions/log.yaml, idempotently,
all or nothing, with the file's comments and order kept. Synthetic sample house only, always a copy."""

import copy
import json

import pytest
import yamlio

import decisions as dec
import feedback_sync as fs
import validate

SCN = "kitchen-island-shift-a"
ROW = {"target": SCN, "target_kind": "scenario", "verdict": "down", "chips": ["too-modern"], "note": "too sleek",
       "scenario": SCN, "option": "kitchen-shift-a", "room": "kitchen", "date": "2026-12-14",
       "updated": "2026-12-14T22:57:00.000Z"}
ITEM_ROW = {**ROW, "target": f"{SCN}/kitchen-base-west", "target_kind": "item", "verdict": "up", "chips": ["practical"],
            "updated": "2026-12-14T22:58:00.000Z"}
ITEM_ROW.pop("note")


def run(capsys, house, tmp_path, rows, *extra):
    f = tmp_path / "rows.json"
    f.write_text(json.dumps(rows))
    rc = fs.main([str(house), "--input", str(f), *extra])
    out = capsys.readouterr()
    return rc, out.out.strip(), out.err.strip()


def log(house):
    return yamlio.load(house / "decisions/log.yaml")["decisions"]


def test_new_rows_become_decisions_with_fresh_ids(capsys, house, tmp_path):
    rc, out, _ = run(capsys, house, tmp_path, [ROW, ITEM_ROW], "--user", "casey")
    assert rc == 0 and out.startswith("2 new, 0 already logged")
    first, second = log(house)
    assert first["id"] == "dec-2026-12-14-01" and second["id"] == "dec-2026-12-14-02"
    assert first["source"] == "viewer" and first["user"] == "casey" and first["note"] == "too sleek"
    assert first["chips"] == ["too-modern"] and "supersedes" not in first
    assert validate.validate(house).errors == []


def test_running_twice_changes_nothing(capsys, house, tmp_path):
    run(capsys, house, tmp_path, [ROW, ITEM_ROW])
    before = (house / "decisions/log.yaml").read_bytes()
    rc, out, _ = run(capsys, house, tmp_path, [ROW, ITEM_ROW])
    assert rc == 0 and out == "0 new, 2 already logged"
    assert (house / "decisions/log.yaml").read_bytes() == before


def test_a_changed_verdict_supersedes_the_latest_decision_on_that_target(capsys, house, tmp_path):
    run(capsys, house, tmp_path, [ROW])
    changed = {**ROW, "verdict": "up", "chips": ["love-the-style"], "updated": "2026-12-15T08:00:00.000Z", "date": "2026-12-15"}
    rc, out, _ = run(capsys, house, tmp_path, [ROW, changed])
    assert rc == 0 and out.startswith("1 new, 1 already logged")
    old, new = log(house)
    assert new["supersedes"] == old["id"] == "dec-2026-12-14-01" and new["id"] == "dec-2026-12-15-01"
    assert [d["id"] for d in dec.current(dec.load_log(house))] == ["dec-2026-12-15-01"]
    assert validate.validate(house).errors == []


def test_rows_in_one_run_chain_in_updated_order(capsys, house, tmp_path):
    later = {**ROW, "verdict": "up", "chips": [], "updated": "2026-12-14T23:30:00.000Z"}
    run(capsys, house, tmp_path, [later, ROW])                     # given out of order
    first, second = log(house)
    assert first["verdict"] == "down" and second["supersedes"] == first["id"]


def test_a_row_older_than_the_logged_one_is_not_added(capsys, house, tmp_path):
    run(capsys, house, tmp_path, [{**ROW, "updated": "2026-12-14T23:30:00.000Z"}])
    rc, out, _ = run(capsys, house, tmp_path, [ROW])
    assert rc == 0 and out == "0 new, 1 already logged"


def test_same_day_ids_continue_the_numbering(capsys, house, tmp_path):
    run(capsys, house, tmp_path, [ROW])
    run(capsys, house, tmp_path, [{**ITEM_ROW, "updated": "2026-12-14T23:01:00.000Z"}])
    assert [d["id"] for d in log(house)] == ["dec-2026-12-14-01", "dec-2026-12-14-02"]


def test_dry_run_writes_nothing(capsys, house, tmp_path):
    rc, out, _ = run(capsys, house, tmp_path, [ROW], "--dry-run")
    assert rc == 0 and out.startswith("1 new") and "dry run" in out
    assert not (house / "decisions/log.yaml").exists()


def test_comments_and_order_are_kept(capsys, house, tmp_path):
    (house / "decisions").mkdir()
    text = "# my own note\ndecisions:\n  # first the old one\n  - {id: dec-2026-12-01-01, target: a-b, target_kind: scenario, verdict: up, chips: [], user: owner, date: '2026-12-01', scenario: a-b, option: o, room: kitchen, source: chat}\n"
    (house / "decisions/log.yaml").write_text(text)
    rc, _, _ = run(capsys, house, tmp_path, [ROW])
    assert rc == 0
    assert (house / "decisions/log.yaml").read_text().startswith(text)
    assert [d["id"] for d in log(house)] == ["dec-2026-12-01-01", "dec-2026-12-14-01"]


def test_an_empty_flow_list_is_filled_in(capsys, house, tmp_path):
    (house / "decisions").mkdir()
    (house / "decisions/log.yaml").write_text("# log\ndecisions: []\n")
    assert run(capsys, house, tmp_path, [ROW])[0] == 0
    assert len(log(house)) == 1


BAD = {
    "unknown chip": ({**ROW, "chips": ["too-shiny"]}, "unknown chip 'too-shiny'"),
    "wrong direction": ({**ROW, "chips": ["love-the-color"]}, "goes with a thumbs up, not down"),
    "no verdict": ({k: v for k, v in ROW.items() if k != "verdict"}, "verdict"),
    "bad verdict": ({**ROW, "verdict": "meh"}, "verdict"),
    "bad date": ({**ROW, "date": "14/12/2026"}, "date"),
    "bad time": ({**ROW, "updated": "yesterday"}, "updated"),
    "extra field": ({**ROW, "stars": 5}, "stars"),
    "item not under scenario": ({**ITEM_ROW, "target": "other-scenario/kitchen-base-west"}, "not under scenario"),
    "scenario target mismatch": ({**ROW, "target": "other-scenario"}, "is not the scenario"),
    "long note": ({**ROW, "note": "x" * 281}, "note"),
}


@pytest.mark.parametrize("name", BAD)
def test_bad_rows_stop_the_run_and_write_nothing(capsys, house, tmp_path, name):
    row, message = BAD[name]
    rc, out, err = run(capsys, house, tmp_path, [ITEM_ROW, row])          # a good row first: still nothing written
    assert rc == 2 and out == "" and message in err and "\n" not in err and err.startswith("row 1")
    assert not (house / "decisions/log.yaml").exists()


def test_unreadable_input_is_one_line(capsys, house, tmp_path):
    f = tmp_path / "rows.json"
    f.write_text("{not json")
    assert fs.main([str(house), "--input", str(f)]) == 2
    assert "can't read the rows" in capsys.readouterr().err
    f.write_text('{"a": 1}')
    assert fs.main([str(house), "--input", str(f)]) == 2
    assert "JSON list" in capsys.readouterr().err
    assert fs.main([str(house), "--input", str(tmp_path / "missing.json")]) == 2


def test_needs_exactly_one_of_input_and_add(capsys, house, tmp_path):
    assert fs.main([str(house)]) == 2
    f = tmp_path / "rows.json"
    f.write_text("[]")
    assert fs.main([str(house), "--input", str(f), "--add"]) == 2
    assert fs.main([str(tmp_path / "nope"), "--input", str(f)]) == 2


def test_add_records_a_chat_decision(capsys, house, tmp_path):
    run(capsys, house, tmp_path, [ROW])
    rc = fs.main([str(house), "--add", "--target", f"{SCN}/kitchen-base-west", "--verdict", "down",
                  "--chips", "wont-fit,not-practical", "--note", "too close to the door", "--date", "2026-12-16"])
    assert rc == 0 and "1 new" in capsys.readouterr().out
    d = log(house)[-1]
    assert d["source"] == "chat" and d["target_kind"] == "item" and d["id"] == "dec-2026-12-16-01"
    assert (d["scenario"], d["option"], d["room"]) == (SCN, "kitchen-shift-a", "kitchen")     # from the log
    assert d["chips"] == ["wont-fit", "not-practical"] and "updated" not in d and "supersedes" not in d
    assert validate.validate(house).errors == []


def test_add_supersedes_and_checks_the_chips(capsys, house, tmp_path):
    run(capsys, house, tmp_path, [ROW])
    assert fs.main([str(house), "--add", "--target", SCN, "--verdict", "up", "--chips", "great-value", "--date", "2026-12-16"]) == 0
    assert log(house)[-1]["supersedes"] == "dec-2026-12-14-01"
    capsys.readouterr()
    assert fs.main([str(house), "--add", "--target", SCN, "--verdict", "up", "--chips", "too-modern"]) == 2
    assert "thumbs down, not up" in capsys.readouterr().err
    assert len(log(house)) == 2


def test_add_for_a_new_scenario_needs_option_and_room(capsys, house):
    assert fs.main([str(house), "--add", "--target", "brand-new", "--verdict", "up"]) == 2
    assert "--option and --room" in capsys.readouterr().err
    assert fs.main([str(house), "--add", "--target", "brand-new", "--verdict", "up", "--option", "o", "--room", "kitchen"]) == 0
    assert fs.main([str(house), "--add", "--verdict", "up"]) == 2


def test_a_write_that_would_break_the_log_is_undone(capsys, house, tmp_path):
    (house / "decisions").mkdir()
    (house / "decisions/log.yaml").write_text("decisions:\nother: 1\n")    # another key after the list: an append would land in it
    rc, _, err = run(capsys, house, tmp_path, [ROW])
    assert rc == 2 and "nothing written" in err
    assert (house / "decisions/log.yaml").read_text() == "decisions:\nother: 1\n"


def test_row_schema_matches_the_documented_fields():
    schema = json.loads((fs.dec.SCHEMA_DIR / "feedback-row.schema.json").read_text())
    assert set(schema["required"]) == {"target", "target_kind", "verdict", "chips", "scenario", "option", "room", "date", "updated"}
    assert set(schema["properties"]) == set(schema["required"]) | {"note"}
    assert copy.deepcopy(ROW)
