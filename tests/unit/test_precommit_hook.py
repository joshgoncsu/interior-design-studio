"""The pre-commit hook runs guard, validate, then the selected tests; IDS_SKIP_TESTS skips only the tests."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def stub(name, code=0):
    return f"import sys, pathlib\npathlib.Path('calls.log').open('a').write('{name} ' + ' '.join(sys.argv[1:]) + '\\n')\nsys.exit({code})\n"


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    (r / "scripts").mkdir(parents=True)
    (r / ".githooks").mkdir()
    shutil.copy(ROOT / ".githooks/pre-commit", r / ".githooks/pre-commit")
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    for n in ("privacy_guard", "validate", "test_select"):
        (r / "scripts" / f"{n}.py").write_text(stub(n))
    return r


def hook(r, **env):
    e = {k: v for k, v in os.environ.items() if k != "IDS_SKIP_TESTS"}
    e.update(env)
    return subprocess.run(["sh", ".githooks/pre-commit"], cwd=r, env=e, capture_output=True, text=True)


def calls(r):
    return (r / "calls.log").read_text().splitlines()


def test_runs_guard_validate_then_the_selected_tests(repo):
    assert hook(repo).returncode == 0
    assert calls(repo) == ["privacy_guard --staged", "validate sample-house", "test_select --level commit --base HEAD --run"]


def test_skip_tests_still_runs_the_guard_and_validate(repo):
    result = hook(repo, IDS_SKIP_TESTS="1")
    assert result.returncode == 0 and "tests skipped" in result.stderr
    assert calls(repo) == ["privacy_guard --staged", "validate sample-house"]


def test_a_blocked_guard_stops_everything_even_with_skip(repo):
    (repo / "scripts/privacy_guard.py").write_text(stub("privacy_guard", 1))
    assert hook(repo, IDS_SKIP_TESTS="1").returncode == 1
    assert calls(repo) == ["privacy_guard --staged"]


def test_failed_validate_blocks_and_failed_tests_block(repo):
    (repo / "scripts/validate.py").write_text(stub("validate", 1))
    assert hook(repo).returncode == 1
    assert "test_select" not in " ".join(calls(repo))
    (repo / "scripts/validate.py").write_text(stub("validate"))
    (repo / "scripts/test_select.py").write_text(stub("test_select", 1))
    assert hook(repo).returncode == 1


@pytest.mark.parametrize("value", ["0", "", "yes", "true"])
def test_only_the_value_1_skips_the_tests(repo, value):
    assert hook(repo, IDS_SKIP_TESTS=value).returncode == 0
    assert calls(repo)[-1] == "test_select --level commit --base HEAD --run"
