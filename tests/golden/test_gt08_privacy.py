"""GT-08 (SPEC §11.1): a commit to the engine repo containing a photo, a scan or a
private string is blocked. Drives the real hooks and CI modes against throwaway repos.

Strings that look sensitive (addresses, coordinates, real-capture provenance) are
assembled at runtime so this file passes the guard itself.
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
SRC = "src" + ": "
REAL_PROV = "id: kitchen\nprov: {" + SRC + "tape, ref: ev-1, date: 2026-01-01, conf: H}\n"
SAMPLE_PROV = "id: kitchen\nprov: {" + SRC + "scan, ref: ev-s, date: 2026-01-01, conf: M}\n"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # Keep the real denylist out of these tests: empty HOME, no env overrides, not on GitHub Actions.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for var in ("IDS_DENYLIST_FILE", "PRIVACY_DENYLIST", "IDS_FINGERPRINTS_FILE", "PRIVACY_FINGERPRINTS", "GITHUB_ACTIONS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    r = tmp_path / "engine"
    r.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    (r / "scripts").mkdir()
    shutil.copy(GUARD, r / "scripts" / "privacy_guard.py")
    return r


def write(repo: Path, rel: str, content: bytes | str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content.encode() if isinstance(content, str) else content)


def stage(repo: Path, rel: str, content: bytes | str) -> None:
    write(repo, rel, content)
    subprocess.run(["git", "add", rel], cwd=repo, check=True)


def commit(repo: Path, message: str = "test") -> None:
    subprocess.run(["git", "commit", "-q", "--no-verify", "-m", message], cwd=repo, check=True)


def guard(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    full_env.update(env or {})
    mode = [] if any(a.startswith("--") and a not in ("--denylist", "--ci", "--require-denylist", "--fingerprints", "--require-fingerprints") for a in args) else ["--staged"]
    return subprocess.run([sys.executable, str(GUARD), *mode, *args],
                          cwd=repo, capture_output=True, text=True, env=full_env)


FAKE_PRINT = "7311." + "8642"  # a synthetic precise value, assembled at runtime so this file stays clean


def prints_file(tmp_path: Path, *entries: str) -> str:
    p = tmp_path / "fingerprints.txt"
    p.write_text("# private\n" + "\n".join(entries) + "\n")
    return str(p)


def denylist_file(tmp_path: Path, *entries: str) -> str:
    p = tmp_path / "denylist.txt"
    p.write_text("# private\n" + "\n".join(entries) + "\n")
    return str(p)


# ----------------------------------------------------------------- basics

def test_gt08_clean_commit_passes(repo):
    stage(repo, "scripts/helper.py", "print('hello')\n")
    result = guard(repo)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("name", ["kitchen.jpg", "evidence/scan.USDZ", "notes/report.pdf", "mesh.glb", "photos.zip"])
def test_gt08_photos_scans_and_documents_are_blocked(repo, name):
    stage(repo, name, b"\xff\xd8\xff\xe0 not really an image")
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-EXT" in result.stdout


@pytest.mark.parametrize("magic", [b"%PDF-1.4\n%\xe2\xe3", b"\xff\xd8\xff\xe0", b"\x89PNG\r\n\x1a\n", b"\0\0\0\x18ftypheic"])
def test_gt08_renamed_files_are_caught_by_signature(repo, magic):
    stage(repo, "data/blob.dat", magic + b"rest of file")
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-EXT" in result.stdout


def test_gt08_other_binary_is_blocked(repo):
    stage(repo, "data/blob.txt", b"\x01\x02\x00\x00binary")
    assert "PRIV-BIN" in guard(repo).stdout


def test_gt08_lfs_pointer_is_blocked(repo):
    stage(repo, "evidence/photo.bin", "version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 1\n")
    assert "PRIV-LFS" in guard(repo).stdout


@pytest.mark.parametrize("name", ["viewer/snapshot.json", "plans/floor.svg", "site/lot.geojson", "notes/points.csv"])
def test_gt08_data_files_outside_sample_are_blocked(repo, name):
    stage(repo, name, '{"walls": []}\n')
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-DATA" in result.stdout


def test_gt08_schema_and_sample_data_files_are_allowed(repo):
    stage(repo, "schema/room.schema.json", '{"type": "object"}\n')
    stage(repo, "sample-house/scan.json", '{"walls": []}\n')
    assert guard(repo).returncode == 0


# ----------------------------------------------------------------- addresses, coordinates, provenance

@pytest.mark.parametrize("text", [
    f"We measured the kitchen at {FAKE_ADDRESS} today.",
    ("1234 " + "MAPLE GROVE " + "DR"),                # all caps, abbreviation
    ("7 " + "N " + "Main " + "Street"),               # single digit, direction
    ("Somewhere " + "MD" + " 99999"),                 # state + ZIP without a comma
])
def test_gt08_addresses_are_blocked_and_not_echoed(repo, text):
    stage(repo, "notes.md", text + "\n")
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-ADDR" in result.stdout
    assert "Maple" not in result.stdout and "MAPLE" not in result.stdout


def test_gt08_coordinates_are_blocked(repo):
    stage(repo, "notes.md", "pin: " + "38.9" + "072, -77." + "0369\n")
    assert "PRIV-GEO" in guard(repo).stdout


@pytest.mark.parametrize("name", ["rooms/kitchen.yaml", "tests/fixtures/kitchen.yaml", "docs/example.md",
                                  "viewer/snapshot.js"])
def test_gt08_real_provenance_outside_sample_is_blocked(repo, name):
    stage(repo, name, REAL_PROV)
    result = guard(repo)
    assert result.returncode == 1 and "PRIV-PROV" in result.stdout


def test_gt08_synthetic_sample_and_spec_examples_are_allowed(repo):
    stage(repo, "sample-house/rooms/kitchen.yaml", SAMPLE_PROV)
    stage(repo, "SPEC.md", "Example: `length: {v: 150.25, " + SRC + "tape}`\n")
    assert guard(repo).returncode == 0


# ----------------------------------------------------------------- denylist

def test_gt08_denylist_is_blocked_and_never_echoed(repo, tmp_path):
    stage(repo, "docs/intro.md", f"The studio was first used in {FAKE_TOWN.upper()}.\n")
    result = guard(repo, "--denylist", denylist_file(tmp_path, FAKE_TOWN))
    assert result.returncode == 1 and "PRIV-DENY" in result.stdout
    assert FAKE_TOWN.lower() not in (result.stdout + result.stderr).lower()


@pytest.mark.parametrize("text", ["Oak Hollow", "Oak  Hollow", "Oak\nHollow", "OAK HOLLOW"])
def test_gt08_denylist_survives_spacing_and_case_tricks(repo, tmp_path, text):
    stage(repo, "docs/a.md", f"near {text} park\n")
    result = guard(repo, "--denylist", denylist_file(tmp_path, "Oak Hollow"))
    assert "PRIV-DENY" in result.stdout


def test_gt08_denylist_matches_whole_words_only(repo, tmp_path):
    entry = "54" + "321"
    stage(repo, "docs/a.md", f"order 9{entry}0 shipped\n")
    assert guard(repo, "--denylist", denylist_file(tmp_path, entry)).returncode == 0
    stage(repo, "docs/b.md", f"zip {entry}.\n")
    assert "PRIV-DENY" in guard(repo, "--denylist", denylist_file(tmp_path, entry)).stdout


def test_gt08_denylist_in_file_path(repo, tmp_path):
    stage(repo, f"docs/{FAKE_TOWN.lower()}-notes.md", "hello\n")
    assert "PRIV-DENY" in guard(repo, "--denylist", denylist_file(tmp_path, FAKE_TOWN)).stdout


def test_gt08_denylist_found_next_to_repo(repo, tmp_path):
    data = tmp_path / "interior-design-studio-data" / "privacy"
    data.mkdir(parents=True)
    (data / "denylist.txt").write_text(f"{FAKE_TOWN}\n")
    stage(repo, "README.md", f"Hello from {FAKE_TOWN}\n")
    assert "PRIV-DENY" in guard(repo).stdout


def test_gt08_denylist_from_ci_secret_env(repo):
    stage(repo, "README.md", f"Hello from {FAKE_TOWN}\n")
    assert "PRIV-DENY" in guard(repo, env={"PRIVACY_DENYLIST": f"# x\n{FAKE_TOWN}\n"}).stdout


def test_gt08_missing_denylist_file_env_is_an_error(repo, tmp_path):
    stage(repo, "README.md", "hello\n")
    result = guard(repo, env={"IDS_DENYLIST_FILE": str(tmp_path / "nope.txt")})
    assert result.returncode == 2 and "missing file" in result.stderr


def test_gt08_require_denylist_fails_without_one(repo):
    stage(repo, "README.md", "hello\n")
    assert guard(repo).returncode == 0
    result = guard(repo, "--require-denylist")
    assert result.returncode == 1 and "no denylist" in result.stderr


def test_gt08_ci_output_has_no_line_or_entry_numbers(repo, tmp_path):
    stage(repo, "docs/a.md", f"one\n{FAKE_TOWN}\n{FAKE_ADDRESS}\n")
    result = guard(repo, "--ci", "--denylist", denylist_file(tmp_path, FAKE_TOWN))
    assert "PRIV-DENY" in result.stdout and "PRIV-ADDR" in result.stdout
    assert "line" not in result.stdout and "#" not in result.stdout


# ----------------------------------------------------------------- allow file

def test_gt08_allow_file_permits_reviewed_binaries(repo):
    stage(repo, ".privacy-allow", "viewer/assets/*.png\n")
    stage(repo, "viewer/assets/icon.png", b"\x89PNG\r\n\x1a\n\x00icon")
    assert guard(repo).returncode == 0


def test_gt08_allowed_binary_is_still_checked_for_private_strings(repo, tmp_path):
    stage(repo, ".privacy-allow", "viewer/assets/*.png\n")
    stage(repo, "viewer/assets/icon.png", b"\x89PNG\r\n\x1a\n\x00tEXtComment\x00" + FAKE_TOWN.encode())
    assert "PRIV-DENY" in guard(repo, "--denylist", denylist_file(tmp_path, FAKE_TOWN)).stdout


def test_gt08_allow_file_is_read_from_the_index(repo):
    write(repo, ".privacy-allow", "photos/*.jpg\n")  # changed on disk but never staged
    stage(repo, "photos/kitchen.jpg", b"\xff\xd8\xff\xe0")
    assert "PRIV-EXT" in guard(repo).stdout


def test_gt08_broad_allow_patterns_are_ignored(repo):
    stage(repo, ".privacy-allow", "*\n**/*.jpg\n")
    stage(repo, "photos/kitchen.jpg", b"\xff\xd8\xff\xe0")
    result = guard(repo)
    assert "PRIV-EXT" in result.stdout and "too broad" in result.stderr


# ----------------------------------------------------------------- history, messages, whole repo

def test_gt08_history_catches_deleted_files_and_commit_messages(repo, tmp_path):
    stage(repo, "README.md", "hello\n")
    commit(repo, "first")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    stage(repo, "notes.md", f"{FAKE_TOWN}\n")
    commit(repo, "add notes")
    subprocess.run(["git", "rm", "-q", "notes.md"], cwd=repo, check=True)
    commit(repo, f"remove notes about {FAKE_TOWN}")
    deny = denylist_file(tmp_path, FAKE_TOWN)
    assert guard(repo, "--all", "--denylist", deny).returncode == 0  # the tree is clean now...
    result = guard(repo, "--history", f"{base}..HEAD", "--denylist", deny)
    assert result.returncode == 1  # ...but history is not
    assert "notes.md@" in result.stdout and "message" in result.stdout


def test_gt08_history_of_a_new_branch_scans_everything(repo, tmp_path):
    stage(repo, "notes.md", f"{FAKE_TOWN}\n")
    commit(repo)
    result = guard(repo, "--history", "0000000000000000000000000000000000000000..HEAD",
                   "--denylist", denylist_file(tmp_path, FAKE_TOWN))
    assert result.returncode == 1


def test_gt08_commit_msg_hook(repo, tmp_path):
    msg = tmp_path / "MSG"
    msg.write_text(f"Measured at {FAKE_ADDRESS}\n")
    assert "PRIV-ADDR" in guard(repo, "--commit-msg", str(msg)).stdout


# ----------------------------------------------------------------- fingerprints (PRIV-PRINT)

def test_gt08_fingerprint_is_blocked_and_never_echoed(repo, tmp_path):
    stage(repo, "notes.md", f"line one\nthe counter is {FAKE_PRINT} in. long\n")
    result = guard(repo, "--fingerprints", prints_file(tmp_path, FAKE_PRINT))
    assert result.returncode == 1 and "PRIV-PRINT" in result.stdout
    assert "notes.md" in result.stdout and "line 2" in result.stdout
    assert FAKE_PRINT not in result.stdout + result.stderr
    ci = guard(repo, "--ci", "--fingerprints", prints_file(tmp_path, FAKE_PRINT))
    assert "PRIV-PRINT" in ci.stdout and "line" not in ci.stdout and "#" not in ci.stdout


@pytest.mark.parametrize("text", [f"1{FAKE_PRINT}", f"{FAKE_PRINT}5", f"{FAKE_PRINT}.1", f"v2.{FAKE_PRINT}", f"{FAKE_PRINT}.12"])
def test_gt08_fingerprint_is_matched_only_as_a_whole_number(repo, tmp_path, text):
    stage(repo, "notes.md", f"value {text} here\n")
    assert guard(repo, "--fingerprints", prints_file(tmp_path, FAKE_PRINT)).returncode == 0


@pytest.mark.parametrize("text", [FAKE_PRINT, f"({FAKE_PRINT})", f"is {FAKE_PRINT}.", f"x={FAKE_PRINT},", f"-{FAKE_PRINT}", f"[{FAKE_PRINT}, 2.5]"])
def test_gt08_fingerprint_is_found_beside_punctuation(repo, tmp_path, text):
    stage(repo, "notes.md", f"value {text} here\n")
    assert "PRIV-PRINT" in guard(repo, "--fingerprints", prints_file(tmp_path, FAKE_PRINT)).stdout


def test_gt08_fingerprint_list_from_ci_secret_env(repo):
    stage(repo, "notes.md", f"{FAKE_PRINT}\n")
    assert "PRIV-PRINT" in guard(repo, env={"PRIVACY_FINGERPRINTS": f"# x\n{FAKE_PRINT}\n"}).stdout


def test_gt08_fingerprint_list_found_next_to_repo(repo, tmp_path):
    data = tmp_path / "interior-design-studio-data" / "privacy"
    data.mkdir(parents=True)
    (data / "fingerprints.txt").write_text(f"{FAKE_PRINT}\n")
    stage(repo, "notes.md", f"{FAKE_PRINT}\n")
    assert "PRIV-PRINT" in guard(repo).stdout


def test_gt08_missing_fingerprint_file_env_is_an_error(repo, tmp_path):
    stage(repo, "README.md", "hello\n")
    result = guard(repo, env={"IDS_FINGERPRINTS_FILE": str(tmp_path / "nope.txt")})
    assert result.returncode == 2 and "IDS_FINGERPRINTS_FILE" in result.stderr


def test_gt08_require_fingerprints_fails_without_a_list(repo):
    stage(repo, "README.md", "hello\n")
    assert guard(repo).returncode == 0
    result = guard(repo, "--require-fingerprints")
    assert result.returncode == 1 and "no fingerprints" in result.stderr


def test_gt08_fingerprint_in_a_commit_message_and_in_history(repo, tmp_path):
    stage(repo, "README.md", "hello\n")
    commit(repo, "first")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    stage(repo, "notes.md", f"{FAKE_PRINT}\n")
    commit(repo, f"measured {FAKE_PRINT}")
    subprocess.run(["git", "rm", "-q", "notes.md"], cwd=repo, check=True)
    commit(repo, "remove notes")
    fp = prints_file(tmp_path, FAKE_PRINT)
    assert guard(repo, "--all", "--fingerprints", fp).returncode == 0
    result = guard(repo, "--history", f"{base}..HEAD", "--fingerprints", fp)
    assert result.returncode == 1 and "notes.md@" in result.stdout and "message" in result.stdout
    assert FAKE_PRINT not in result.stdout + result.stderr
    msg = tmp_path / "MSG"
    msg.write_text(f"width {FAKE_PRINT}\n")
    assert "PRIV-PRINT" in guard(repo, "--commit-msg", str(msg), "--fingerprints", fp).stdout


def test_gt08_engine_repo_itself_is_clean():
    result = subprocess.run([sys.executable, str(GUARD), "--all"], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout
