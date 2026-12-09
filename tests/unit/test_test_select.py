"""test_select: which tests a set of changed files selects (fake map, fake diffs), and the git and map plumbing."""
import subprocess
from pathlib import Path

import pytest

import test_select as ts

MAP = {
    "scripts/a.py": ["tests/unit/test_a.py", "tests/golden/test_gt_a.py"],
    "scripts/b.py": ["tests/unit/test_b.py"],
    "rules/r.yaml": ["tests/unit/test_a.py"],
    "SPEC.md": ["tests/golden/test_registry.py"],
    "agents/x.md": ["tests/unit/test_agent_contracts.py"],
}
TESTS = {"tests/unit/test_a.py", "tests/unit/test_b.py", "tests/golden/test_gt_a.py", "tests/golden/test_registry.py",
         "tests/unit/test_agent_contracts.py", "tests/unit/test_names_fuzz.py", "tests/unit/test_new.py"}


def pick(*changed):
    return ts.select(list(changed), MAP, TESTS)


def test_a_source_selects_its_mapped_tests():
    plan = pick("scripts/b.py")
    assert plan.tests == {"tests/unit/test_b.py"} and not plan.full


def test_several_sources_are_united():
    assert pick("scripts/b.py", "rules/r.yaml").tests == {"tests/unit/test_b.py", "tests/unit/test_a.py"}


def test_a_changed_test_always_runs_even_when_unmapped():
    assert pick("tests/unit/test_new.py").tests == {"tests/unit/test_new.py"}


def test_a_deleted_test_selects_nothing():
    assert pick("tests/unit/test_gone.py").tests == set()


def test_docs_only_selects_nothing():
    plan = pick("README.md", "SKILL.md", "docs/x.md", "agents/builder.md")
    assert plan.tests == set() and not plan.full and plan.pytest_args() == []


def test_spec_and_agents_select_their_tests():
    assert pick("SPEC.md").tests == {"tests/golden/test_registry.py"}
    assert pick("agents/x.md").tests == {"tests/unit/test_agent_contracts.py"}


@pytest.mark.parametrize("path", ["tests/conftest.py", "tests/golden/conftest.py", "pytest.ini", "requirements-dev.txt",
                                  "requirements.txt", ".github/workflows/ci.yml", "sample-house/house.yaml"])
def test_environment_changes_select_the_full_suite(path):
    plan = pick(path)
    assert plan.full and plan.pytest_args() == ["-q", "tests"]


def test_an_unmapped_script_selects_everything_and_warns():
    plan = pick("scripts/brand_new.py")
    assert plan.full and "rebuild" in plan.warnings[0].lower() and "brand_new.py" in plan.warnings[0]


def test_a_nested_path_under_scripts_is_not_a_script():
    assert not pick("scripts/data/x.py").full


def test_duplicates_and_order_do_not_matter():
    assert pick("scripts/a.py", "scripts/a.py").tests == pick("scripts/a.py").tests


def test_mapped_tests_that_no_longer_exist_are_dropped():
    assert ts.select(["scripts/a.py"], MAP, {"tests/unit/test_a.py"}).tests == {"tests/unit/test_a.py"}


def test_commit_level_args_are_the_selection():
    assert pick("scripts/a.py").pytest_args("commit") == ["-q", "tests/golden/test_gt_a.py", "tests/unit/test_a.py"]
    assert pick("scripts/b.py").pytest_args("commit", xdist=True) == ["-q", "-n", "auto", "tests/unit/test_b.py"]


def test_round_level_adds_golden_and_the_default_fuzz():
    args = pick("scripts/a.py").pytest_args("round")
    assert args == ["-q", "tests/golden", "tests/unit/test_a.py", "tests/unit/test_names_fuzz.py"]
    assert pick("README.md").pytest_args("round") == ["-q", "tests/golden", "tests/unit/test_names_fuzz.py"]


# ----------------------------------------------------------------- git plumbing and the map

def run(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e.x",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e.x", "PATH": __import__("os").environ["PATH"]})


@pytest.fixture
def gitroot(tmp_path, monkeypatch):
    r = tmp_path / "r"
    r.mkdir()
    run(["git", "init", "-q", "-b", "main"], r)
    (r / "a.txt").write_text("1\n")
    (r / "b.txt").write_text("1\n")
    run(["git", "add", "-A"], r)
    run(["git", "commit", "-qm", "one"], r)
    run(["git", "checkout", "-qb", "work"], r)
    monkeypatch.setattr(ts, "ROOT", r)
    return r


def test_changed_files_are_branch_commits_plus_uncommitted_and_untracked(gitroot):
    (gitroot / "a.txt").write_text("2\n")
    run(["git", "commit", "-qam", "two"], gitroot)
    (gitroot / "b.txt").write_text("2\n")       # uncommitted
    (gitroot / "c.txt").write_text("new\n")      # untracked
    files, how = ts.changed_files("main")
    assert files == ["a.txt", "b.txt", "c.txt"] and how == "main"
    files, _ = ts.changed_files("HEAD")          # "this commit only"
    assert files == ["b.txt", "c.txt"]


def test_a_deleted_and_a_renamed_file_both_show_up(gitroot):
    run(["git", "mv", "a.txt", "z.txt"], gitroot)
    (gitroot / "b.txt").unlink()
    files, _ = ts.changed_files("HEAD")
    assert files == ["a.txt", "b.txt", "z.txt"]


def test_no_base_found(gitroot):
    assert ts.changed_files(None) == (None, "")           # no upstream, no origin/main
    assert ts.changed_files("nope") == (None, "")


def test_upstream_is_the_default_base(gitroot):
    run(["git", "branch", "--set-upstream-to=main"], gitroot)
    (gitroot / "a.txt").write_text("2\n")
    files, how = ts.changed_files(None)
    assert files == ["a.txt"] and how == "@{upstream}"


def test_map_round_trip(tmp_path):
    p = tmp_path / "m.yaml"
    ts.write_map({"scripts/a.py": {"tests/b.py", "tests/a.py"}, "SPEC.md": {"tests/r.py"}}, p)
    assert ts.load_map(p) == {"SPEC.md": ["tests/r.py"], "scripts/a.py": ["tests/a.py", "tests/b.py"]}


def test_static_map_adds_what_coverage_cannot_see(tmp_path):
    root = tmp_path
    for d in ("scripts", "rules", "schema/agents", "agents", "tests/unit", "tests/golden"):
        (root / d).mkdir(parents=True)
    (root / "scripts/low.py").write_text("X = 1\n")
    (root / "scripts/mid.py").write_text("import low\nrules = 'rules/r.yaml'\n")
    (root / "scripts/top.py").write_text("from mid import y\n")
    (root / "scripts/privacy_guard.py").write_text("Z = 1\n")
    (root / "rules/r.yaml").write_text("rules: []\n")
    (root / "schema/s.schema.json").write_text("{}")
    (root / "agents/ag.md").write_text("x")
    (root / "SPEC.md").write_text("x")
    for t, body in {"tests/unit/test_top.py": "import top\n", "tests/unit/test_cli.py": "run('scripts/low.py')\n",
                    "tests/unit/test_agent_contracts.py": "", "tests/golden/test_registry.py": "",
                    "tests/golden/test_gt08_privacy.py": ""}.items():
        (root / t).write_text(body)
    tests = {p.relative_to(root).as_posix() for p in (root / "tests").rglob("test_*.py")}
    m = ts.static_map(root, tests, {"scripts/low.py": {"tests/unit/test_covered.py"}})
    # a script's tests include those of every script that imports it, directly or not
    assert m["scripts/low.py"] == {"tests/unit/test_covered.py", "tests/unit/test_top.py", "tests/unit/test_cli.py"}
    assert m["scripts/mid.py"] == {"tests/unit/test_top.py"}
    assert m["rules/r.yaml"] == {"tests/unit/test_top.py"}                  # consumer: mid.py, imported by top.py
    assert "tests/unit/test_agent_contracts.py" in m["schema/s.schema.json"]
    assert m["SPEC.md"] == {"tests/golden/test_registry.py"}
    assert m["agents/ag.md"] == {"tests/unit/test_agent_contracts.py"}
    assert "tests/golden/test_gt08_privacy.py" in m["scripts/privacy_guard.py"]


def test_the_real_map_covers_every_script_and_selects_only_real_tests():
    root = Path(ts.ROOT)
    mapping = ts.load_map(root / "tests/impact.yaml")
    scripts = {p.relative_to(root).as_posix() for p in (root / "scripts").glob("*.py")}
    assert scripts <= set(mapping), f"rebuild the map: python scripts/test_select.py --rebuild ({scripts - set(mapping)})"
    assert {t for v in mapping.values() for t in v} <= ts.all_test_files()
    assert "tests/golden/test_registry.py" in mapping["SPEC.md"]
    assert "tests/unit/test_agent_contracts.py" in mapping["agents/reviewer.md"]


# ----------------------------------------------------------------- the command line

def test_main_prints_args_and_never_runs_without_run(gitroot, monkeypatch, capsys):
    (gitroot / "tests" / "unit").mkdir(parents=True)
    (gitroot / "tests/unit/test_x.py").write_text("def test_x(): pass\n")
    (gitroot / "tests/impact.yaml").write_text("map: {}\n")
    monkeypatch.setattr(ts, "have_xdist", lambda: False)
    monkeypatch.setattr(ts, "MAP_PATH", gitroot / "tests/impact.yaml")
    assert ts.main(["--base", "main", "--map", str(gitroot / "tests/impact.yaml")]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "-q tests/unit/test_x.py" and "changed file" in out.err


def test_main_with_nothing_selected_says_so(gitroot, monkeypatch, capsys):
    (gitroot / "tests").mkdir()
    (gitroot / "tests/impact.yaml").write_text("map: {}\n")
    (gitroot / "notes.md").write_text("x\n")
    assert ts.main(["--base", "HEAD", "--map", str(gitroot / "tests/impact.yaml")]) == 0
    out = capsys.readouterr()
    assert out.out == "" and "no tests selected" in out.err


def test_main_without_a_base_or_map_runs_everything(gitroot, monkeypatch, capsys):
    monkeypatch.setattr(ts, "have_xdist", lambda: False)
    assert ts.main(["--base", "nope", "--map", str(gitroot / "none.yaml")]) == 0
    assert capsys.readouterr().out.strip() == "-q tests"
    assert ts.main(["--base", "main", "--map", str(gitroot / "none.yaml")]) == 0
    assert "is missing" in capsys.readouterr().err


def test_main_run_calls_pytest_and_maps_exit_5_to_ok(gitroot, monkeypatch):
    (gitroot / "tests").mkdir()
    (gitroot / "tests/impact.yaml").write_text("map: {}\n")
    (gitroot / "tests/test_y.py").write_text("")
    calls = []
    monkeypatch.setattr(ts, "have_xdist", lambda: True)

    class Done:
        returncode = 5
    real = ts.subprocess.run
    monkeypatch.setattr(ts.subprocess, "run",
                        lambda cmd, **kw: (calls.append(cmd) or Done()) if "pytest" in cmd else real(cmd, **kw))
    assert ts.main(["--base", "main", "--run", "--map", str(gitroot / "tests/impact.yaml")]) == 0
    assert calls[0][-4:] == ["-q", "-n", "auto", "tests/test_y.py"]
    Done.returncode = 1
    assert ts.main(["--base", "main", "--run", "--map", str(gitroot / "tests/impact.yaml")]) == 1
