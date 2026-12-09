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
    plan = pick("README.md", "SKILL.md", "docs/x.md", "schema/README.md")
    assert plan.tests == set() and not plan.full and plan.pytest_args() == []


def test_spec_and_agents_select_their_tests():
    assert pick("SPEC.md").tests == {"tests/golden/test_registry.py"}
    assert pick("agents/x.md").tests == {"tests/unit/test_agent_contracts.py"}


@pytest.mark.parametrize("path", ["tests/conftest.py", "tests/golden/conftest.py", "pytest.ini", ".coveragerc", "requirements-dev.txt",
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
                    "tests/golden/test_gt08_privacy.py": "", "tests/unit/test_covered.py": ""}.items():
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


def test_a_changed_test_selects_the_test_files_that_import_it():
    mapping = {**MAP, "tests/unit/test_a.py": ["tests/unit/test_b.py"]}
    plan = ts.select(["tests/unit/test_a.py"], mapping, TESTS)
    assert plan.tests == {"tests/unit/test_a.py", "tests/unit/test_b.py"}


@pytest.mark.parametrize("path", ["rules/new.yaml", "schema/new.schema.json", "schema/agents/new.output.schema.json",
                                  "agents/new-agent.md"])
def test_a_new_rules_schema_or_agent_file_selects_everything_and_warns(path):
    plan = pick(path)
    assert plan.full and "rebuild" in plan.warnings[0].lower()


def test_a_mapped_rules_file_and_schema_readme_do_not_select_everything():
    assert not pick("rules/r.yaml").full and not pick("schema/README.md").full


def _tree(root, files):
    for rel, body in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(body)
    return {p.relative_to(root).as_posix() for p in (root / "tests").rglob("test_*.py")}


def test_static_map_follows_test_to_test_imports_and_helpers(tmp_path):
    tests = _tree(tmp_path, {
        "scripts/core.py": "X = 1\n",
        "tests/unit/test_base.py": "import core\ndef place(): pass\n",
        "tests/unit/test_user.py": "from test_base import place\n",
        "tests/unit/test_user2.py": "from test_user import place\n",
        "tests/helper.py": "import core\n",
        "tests/unit/test_via_helper.py": "import helper\n",
    })
    m = ts.static_map(tmp_path, tests, {})
    # a script's tests: those naming it, and those that import a helper naming it. Tests that import another test file
    # are not pulled in (they run the script's code through that file, which coverage contexts record).
    assert m["scripts/core.py"] == {"tests/unit/test_base.py", "tests/unit/test_via_helper.py"}
    assert m["tests/unit/test_base.py"] == {"tests/unit/test_user.py", "tests/unit/test_user2.py"}
    assert m["tests/unit/test_user.py"] == {"tests/unit/test_user2.py"}
    assert m["tests/helper.py"] == {"tests/unit/test_via_helper.py"}


def test_privacy_allow_selects_the_guard_tests_when_they_exist(tmp_path):
    tests = _tree(tmp_path, {"scripts/privacy_guard.py": "X = 1\n", ".privacy-allow": "x/*.png\n",
                             "tests/golden/test_gt08_privacy.py": "", "tests/unit/test_privacy_guard.py": "",
                             "tests/unit/test_other.py": ""})
    assert ts.static_map(tmp_path, tests, {})[".privacy-allow"] == {"tests/golden/test_gt08_privacy.py",
                                                                    "tests/unit/test_privacy_guard.py"}
    bare = _tree(tmp_path / "b", {"scripts/privacy_guard.py": "X = 1\n", ".privacy-allow": "x\n", "tests/unit/test_other.py": ""})
    assert ".privacy-allow" not in ts.static_map(tmp_path / "b", bare, {})


def test_static_map_maps_non_code_files_tests_read_by_name(tmp_path):
    tests = _tree(tmp_path, {
        "scripts/core.py": "X = 1\n", "NOTICES.md": "x", ".allow-list": "x", "docs/guide.md": "x", "docs/unread.md": "x",
        "sample-house/house.yaml": "x: 1\n",
        "tests/unit/test_reads.py": 'a = (ROOT / "NOTICES.md").read_text()\nb = open(".allow-list")\nc = open("docs/guide.md")\ne = ["docs/unread.md"]\n'
                                    'd = "sample-house/house.yaml"\n',
    })
    m = ts.static_map(tmp_path, tests, {})
    for f in ("NOTICES.md", ".allow-list", "docs/guide.md"):
        assert m[f] == {"tests/unit/test_reads.py"}, f
    assert "docs/unread.md" not in m and "sample-house/house.yaml" not in m


def test_the_committed_map_is_not_missing_anything_the_static_rules_find():
    """Currency: whatever the static rules derive now (no coverage needed) must already be in the committed map, so a new
    test file that imports a script, or a new file a test reads, fails here until the map is rebuilt."""
    root = Path(ts.ROOT)
    committed = ts.load_map(root / "tests/impact.yaml")
    derived = ts.static_map(root, ts.all_test_files(), {})
    missing = {k: sorted(set(v) - set(committed.get(k, ()))) for k, v in derived.items() if set(v) - set(committed.get(k, ()))}
    assert not missing, f"rebuild the map: python scripts/test_select.py --rebuild ({missing})"


def test_the_currency_check_fails_for_a_new_test_that_imports_a_script(tmp_path):
    tests = _tree(tmp_path, {"scripts/validate.py": "X = 1\n", "tests/unit/test_old.py": "import validate\n"})
    committed = ts.static_map(tmp_path, tests, {})
    tests = _tree(tmp_path, {"tests/unit/test_zz_new.py": "import validate\n"})   # added, map not rebuilt
    derived = ts.static_map(tmp_path, tests, {})
    assert set(derived["scripts/validate.py"]) - set(committed["scripts/validate.py"]) == {"tests/unit/test_zz_new.py"}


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


# ----------------------------------------------------------------- rebuild, with pytest and coverage stubbed

class FakeRun:
    """Stands in for subprocess.run: records calls; the `coverage json` call writes the given data to its -o file."""

    def __init__(self, cov_json, pytest_rc=0):
        self.cov_json, self.pytest_rc, self.calls = cov_json, pytest_rc, []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if "coverage" in cmd:
            import json
            Path(cmd[cmd.index("-o") + 1]).write_text(json.dumps(self.cov_json))
        return type("R", (), {"returncode": self.pytest_rc if "pytest" in cmd else 0})()


def cov_data(root):
    return {"files": {
        str(root / "scripts/a.py"): {"contexts": {"1": ["tests/unit/test_a.py::test_x|run", ""], "2": ["tests/unit/test_b.py::test_y[1]|run"]}},
        "scripts/b.py": {"contexts": {"1": ["tests/unit/test_b.py::test_z|run"], "2": ["not-a-test.py::t|run"]}},
        str(root / "tests/unit/test_a.py"): {"contexts": {"1": ["tests/unit/test_a.py::test_x|run"]}},
        "scripts/nothing.py": {"contexts": {}},
    }}


def test_coverage_contexts_maps_scripts_to_test_files(tmp_path, monkeypatch):
    fake = FakeRun(cov_data(tmp_path))
    monkeypatch.setattr(ts.subprocess, "run", fake)
    got = ts.coverage_contexts(tmp_path)
    assert got == {"scripts/a.py": {"tests/unit/test_a.py", "tests/unit/test_b.py"},
                   "scripts/b.py": {"tests/unit/test_b.py"}, "scripts/nothing.py": set()}
    pytest_cmd, kw = fake.calls[0]
    assert "--cov-context=test" in pytest_cmd and "--cov-config=.coveragerc" in pytest_cmd and kw["cwd"] == tmp_path
    assert kw["env"]["COVERAGE_FILE"].endswith(".coverage")
    assert "--show-contexts" in fake.calls[1][0]


@pytest.mark.parametrize("xdist_present", [True, False])
def test_coverage_contexts_uses_xdist_only_when_installed(tmp_path, monkeypatch, xdist_present):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "xdist", types.ModuleType("xdist") if xdist_present else None)
    fake = FakeRun({"files": {}})
    monkeypatch.setattr(ts.subprocess, "run", fake)
    ts.coverage_contexts(tmp_path)
    assert ("-n" in fake.calls[0][0]) is xdist_present


def test_a_failing_test_warns_but_a_crash_stops_the_rebuild(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ts.subprocess, "run", FakeRun({"files": {}}, pytest_rc=1))
    assert ts.coverage_contexts(tmp_path) == {}
    assert "some tests failed" in capsys.readouterr().err
    monkeypatch.setattr(ts.subprocess, "run", FakeRun({"files": {}}, pytest_rc=2))
    with pytest.raises(SystemExit) as stop:
        ts.coverage_contexts(tmp_path)
    assert "pytest stopped" in str(stop.value)


def test_rebuild_writes_the_map_from_coverage_plus_static_rules(tmp_path, monkeypatch, capsys):
    _tree(tmp_path, {"scripts/a.py": "X = 1\n", "tests/unit/test_a.py": "import a\n", "tests/unit/test_b.py": "pass\n",
                     "tests/golden/test_registry.py": "", "SPEC.md": "x"})
    monkeypatch.setattr(ts, "coverage_contexts", lambda root: {"scripts/a.py": {"tests/unit/test_b.py"}})
    out = tmp_path / "tests" / "impact.yaml"
    assert ts.rebuild(tmp_path, out) == 0
    m = ts.load_map(out)
    assert m["scripts/a.py"] == ["tests/unit/test_a.py", "tests/unit/test_b.py"]   # coverage and the import, united
    assert m["SPEC.md"] == ["tests/golden/test_registry.py"]
    assert out.read_text().startswith("# Which test files exercise")
    assert "source files" in capsys.readouterr().out


def test_main_rebuild_calls_rebuild_with_the_map_path(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(ts, "rebuild", lambda root, path: seen.append(path) or 0)
    assert ts.main(["--rebuild", "--map", str(tmp_path / "m.yaml")]) == 0
    assert seen == [tmp_path / "m.yaml"]


def test_have_xdist_follows_the_import(monkeypatch):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "xdist", types.ModuleType("xdist"))
    assert ts.have_xdist() is True
    monkeypatch.setitem(sys.modules, "xdist", None)
    assert ts.have_xdist() is False


def test_a_module_that_does_not_parse_has_no_imports():
    assert ts.module_imports("def broken(:\n", {"x"}) == set()
