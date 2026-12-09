"""The conftest fixture keeps hook-time GIT_* variables out of tests, so a git-writing test can never touch the real repo
(the 2026-12-08 incident: GIT_DIR and GIT_INDEX_FILE leaked in from a pre-commit hook)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WRITERS = [
    "tests/unit/test_privacy_guard.py::test_history_includes_the_root_commit",
    "tests/unit/test_test_select.py::test_changed_files_are_branch_commits_plus_uncommitted_and_untracked",
    "tests/golden/test_gt08_privacy.py::test_gt08_history_of_a_new_branch_scans_everything",
]
ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e.x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e.x"}


def snapshot(git_dir: Path) -> dict[str, bytes]:
    return {p.relative_to(git_dir).as_posix(): p.read_bytes() for p in sorted(git_dir.rglob("*")) if p.is_file()}


@pytest.fixture
def sentinel(tmp_path):
    s = tmp_path / "sentinel"
    s.mkdir()
    env = {**os.environ, **ID}
    for cmd in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "sentinel"]):
        subprocess.run(["git", *cmd], cwd=s, check=True, capture_output=True, env=env)
    (s / "f.txt").write_text("x\n")
    subprocess.run(["git", "add", "f.txt"], cwd=s, check=True, capture_output=True, env=env)
    return s


@pytest.mark.parametrize("node", WRITERS)
def test_git_writing_tests_never_touch_a_repo_named_by_hook_variables(sentinel, node):
    before = snapshot(sentinel / ".git")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "COV_CORE", "COVERAGE"))}
    env.update(ID)
    env.update({"GIT_DIR": str(sentinel / ".git"), "GIT_INDEX_FILE": str(sentinel / ".git" / "index"),
                "GIT_WORK_TREE": str(sentinel), "GIT_CONFIG_PARAMETERS": "'core.bare=true'",
                "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.bare", "GIT_CONFIG_VALUE_0": "true"})
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "0", node],
                         cwd=ROOT, env=env, capture_output=True, text=True)
    assert "1 passed" in run.stdout, run.stdout + run.stderr
    assert snapshot(sentinel / ".git") == before  # refs, config, index, reflog, objects: all unchanged
