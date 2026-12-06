"""GT-08 (SPEC §11.1): a commit to the engine repo containing a photo, a scan or a
private string is blocked. Runs the real pre-commit path against a throwaway git repo.

Address-like test strings are assembled at runtime so this file passes the guard itself.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "privacy_guard.py"
FAKE_ADDRESS = "1234 " + "Maple Grove " + "Drive"
FAKE_TOWN = "Fake" + "ville"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # Keep the real denylist out of these tests: point HOME somewhere empty and clear env overrides.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("IDS_DENYLIST_FILE", raising=False)
    monkeypatch.delenv("PRIVACY_DENYLIST", raising=False)
    r = tmp_path / "engine"
    r.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    (r / "scripts").mkdir()
    shutil.copy(GUARD, r / "scripts" / "privacy_guard.py")
    return r


def stage(repo: Path, rel: str, content: bytes | str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content.encode() if isinstance(content, str) else content)
    subprocess.run(["git", "add", rel], cwd=repo, check=True)


def guard(repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "scripts/privacy_guard.py", "--staged", *extra],
                          cwd=repo, capture_output=True, text=True, env=os.environ.copy())


def test_gt08_clean_commit_passes(repo):
    stage(repo, "scripts/helper.py", "print('hello')\n")
    result = guard(repo)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("name", ["kitchen.jpg", "evidence/scan.usdz", "notes/report.pdf", "mesh.glb"])
def test_gt08_photos_scans_and_documents_are_blocked(repo, name):
    stage(repo, name, b"\xff\xd8\xff\xe0 not really an image")
    result = guard(repo)
    assert result.returncode == 1
    assert "PRIV-EXT" in result.stdout


def test_gt08_renamed_binary_is_blocked(repo):
    stage(repo, "data/blob.txt", b"\x89PNG\r\n\x1a\n\x00\x00binary")
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-BIN" in result.stdout


def test_gt08_lfs_pointer_is_blocked(repo):
    stage(repo, "evidence/photo.bin", "version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 1\n")
    assert "PRIV-LFS" in guard(repo).stdout


def test_gt08_street_address_is_blocked(repo):
    stage(repo, "notes.md", f"We measured the kitchen at {FAKE_ADDRESS} today.\n")
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-ADDR" in result.stdout
    assert "Maple" not in result.stdout  # never echo the matched text


def test_gt08_private_denylist_string_is_blocked_and_not_echoed(repo, tmp_path):
    deny = tmp_path / "denylist.txt"
    deny.write_text(f"# private\n{FAKE_TOWN}\n")
    stage(repo, "docs/intro.md", f"The studio was first used in {FAKE_TOWN.upper()}.\n")
    result = guard(repo, "--denylist", str(deny))
    assert result.returncode == 1 and "PRIV-DENY" in result.stdout
    assert FAKE_TOWN.lower() not in (result.stdout + result.stderr).lower()


def test_gt08_denylist_found_next_to_repo(repo, tmp_path):
    data = tmp_path / "interior-design-studio-data" / "privacy"
    data.mkdir(parents=True)
    (data / "denylist.txt").write_text(f"{FAKE_TOWN}\n")
    stage(repo, "README.md", f"Hello from {FAKE_TOWN}\n")
    assert "PRIV-DENY" in guard(repo).stdout


def test_gt08_real_model_data_outside_sample_is_blocked(repo):
    stage(repo, "rooms/kitchen.yaml", "id: kitchen\nprov: {src: tape, ref: ev-1, date: 2026-01-01, conf: H}\n")
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-PROV" in result.stdout


def test_gt08_synthetic_sample_and_examples_are_allowed(repo):
    stage(repo, "sample-house/rooms/kitchen.yaml", "id: kitchen\nprov: {src: scan, ref: ev-s, date: 2026-01-01, conf: M}\n")
    stage(repo, "SPEC.md", "Example: `length: {v: 150.25, src: tape}`\n")
    assert guard(repo).returncode == 0


def test_gt08_allow_file_permits_reviewed_binaries(repo):
    stage(repo, ".privacy-allow", "viewer/assets/*.png\n")
    stage(repo, "viewer/assets/icon.png", b"\x89PNG\r\n\x1a\n\x00icon")
    assert guard(repo).returncode == 0


def test_gt08_engine_repo_itself_is_clean():
    result = subprocess.run([sys.executable, str(GUARD), "--all"], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout
