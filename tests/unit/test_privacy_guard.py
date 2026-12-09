"""privacy_guard edges that GT-08 does not reach: list loading and the history range.

These call main() in-process, so they also show up in plain coverage. Sensitive-looking strings
are assembled at runtime so this file passes the guard itself.
"""

import subprocess
from pathlib import Path

import pytest

import privacy_guard as pg

TOWN = "Fake" + "ville"
NUM = "7311." + "8642"
NUM2 = "512." + "0907"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    for var in ("IDS_DENYLIST_FILE", "PRIVACY_DENYLIST", "IDS_FINGERPRINTS_FILE", "PRIVACY_FINGERPRINTS", "GITHUB_ACTIONS"):
        monkeypatch.delenv(var, raising=False)
    for k, v in (("NAME", "Test"), ("EMAIL", "test@example.com")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)
    r = tmp_path / "engine"
    r.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    monkeypatch.chdir(r)
    return r


def run(capsys, *args):
    rc = pg.main(list(args))
    out = capsys.readouterr()
    return rc, out.out, out.err


def put(repo, rel, content, add=True):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content.encode() if isinstance(content, str) else content)
    if add:
        subprocess.run(["git", "add", rel], cwd=repo, check=True)


def commit(repo, msg="m"):
    subprocess.run(["git", "commit", "-q", "--no-verify", "-m", msg], cwd=repo, check=True)


def head(repo):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


# ----------------------------------------------------------------- the token rule

@pytest.mark.parametrize("text,hit", [
    (NUM, True), (f"{NUM} in.", True), (f"is {NUM}.", True), (f"({NUM})", True), (f"-{NUM}", True),
    (f"1{NUM}", False), (f"{NUM}5", False), (f"{NUM}.1", False), (f"1.{NUM}", False), (f"{NUM}.", True),
])
def test_token_rule(text, hit):
    found = pg.check_prints("f", text, {NUM: 1})
    assert bool(found) is hit


def test_one_block_per_entry_per_line():
    found = pg.check_prints("f", f"{NUM} and {NUM} and {NUM2}\n", {NUM: 1, NUM2: 2})
    assert [b.detail for b in found] == ["line 1 contains private fingerprint entry #1",
                                         "line 1 contains private fingerprint entry #2"]
    assert all(NUM not in b.line() and NUM not in b.line(ci=True) for b in found)


# ----------------------------------------------------------------- fingerprint list loading, in order

def test_fingerprint_lookup_order(repo, tmp_path, monkeypatch):
    sib = tmp_path / "interior-design-studio-data" / "privacy"
    sib.mkdir(parents=True)
    (sib / "fingerprints.txt").write_text("4.4444\n")
    cfg = tmp_path / "home" / ".config" / "interior-design-studio"
    cfg.mkdir(parents=True)
    (cfg / "fingerprints.txt").write_text("5.5555\n")
    assert pg.load_fingerprints(repo, None)[1] == str(sib / "fingerprints.txt")
    (sib / "fingerprints.txt").unlink()
    prints, where, _ = pg.load_fingerprints(repo, None)  # config-dir fallback
    assert where == str(cfg / "fingerprints.txt") and prints == {"5.5555": 1}
    monkeypatch.setenv("PRIVACY_FINGERPRINTS", "3.3333\n")
    assert pg.load_fingerprints(repo, None)[1] == "$PRIVACY_FINGERPRINTS"
    envfile = tmp_path / "env.txt"
    envfile.write_text("2.2222\n")
    monkeypatch.setenv("IDS_FINGERPRINTS_FILE", str(envfile))
    assert pg.load_fingerprints(repo, None)[1] == "$IDS_FINGERPRINTS_FILE"
    flag = tmp_path / "flag.txt"
    flag.write_text("1.1111\n")
    prints, where, _ = pg.load_fingerprints(repo, flag)
    assert where == str(flag) and prints == {"1.1111": 1}


def test_empty_higher_source_falls_through(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVACY_FINGERPRINTS", "# only a comment\n\n")
    cfg = tmp_path / "home" / ".config" / "interior-design-studio"
    cfg.mkdir(parents=True)
    (cfg / "fingerprints.txt").write_text("5.5555\n")
    assert pg.load_fingerprints(repo, None)[0] == {"5.5555": 1}


def test_nothing_found_loads_nothing(repo):
    assert pg.load_fingerprints(repo, None) == ({}, "", 0)
    assert pg.load_denylist(repo, None) == ([], "")


def test_non_numbers_are_ignored_and_counted(repo, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text(f"{NUM}\nnot a number\n-3.25\n12\n{NUM}\n")
    prints, _, ignored = pg.load_fingerprints(repo, f)
    assert prints == {NUM: 1, "3.25": 2, "12": 3} and ignored == 1


def test_missing_fingerprint_sources_are_errors(repo, tmp_path, monkeypatch, capsys):
    rc, _, err = run(capsys, "--all", "--fingerprints", str(tmp_path / "nope.txt"))
    assert rc == 2 and "--fingerprints" in err
    monkeypatch.setenv("IDS_FINGERPRINTS_FILE", str(tmp_path / "nope.txt"))
    rc, _, err = run(capsys, "--all")
    assert rc == 2 and "IDS_FINGERPRINTS_FILE" in err and NUM not in err


def test_require_fingerprints(repo, capsys):
    put(repo, "a.md", "hi\n")
    rc, _, err = run(capsys, "--staged")
    assert rc == 0
    rc, _, err = run(capsys, "--staged", "--require-fingerprints")
    assert rc == 1 and "no fingerprints" in err


def test_not_number_warning_and_count_line(repo, tmp_path, capsys):
    f = tmp_path / "f.txt"
    f.write_text(f"{NUM}\nwords\n")
    put(repo, "a.md", f"x {NUM}\n")
    rc, out, err = run(capsys, "--staged", "--fingerprints", str(f))
    assert rc == 1 and "1 fingerprints loaded" in err and "1 fingerprint line(s)" in err
    assert NUM not in out + err


# ----------------------------------------------------------------- denylist loading

def test_denylist_lookup_order(repo, tmp_path, monkeypatch):
    sib = tmp_path / "interior-design-studio-data" / "privacy"
    sib.mkdir(parents=True)
    cfg = tmp_path / "home" / ".config" / "interior-design-studio"
    cfg.mkdir(parents=True)
    (cfg / "denylist.txt").write_text("alpha\n")
    assert pg.load_denylist(repo, None) == (["alpha"], str(cfg / "denylist.txt"))  # config-dir fallback
    (sib / "denylist.txt").write_text("beta\n")
    assert pg.load_denylist(repo, None)[0] == ["beta"]
    monkeypatch.setenv("PRIVACY_DENYLIST", "gamma\n")
    assert pg.load_denylist(repo, None) == (["gamma"], "$PRIVACY_DENYLIST")
    envfile = tmp_path / "e.txt"
    envfile.write_text("delta\n")
    monkeypatch.setenv("IDS_DENYLIST_FILE", str(envfile))
    assert pg.load_denylist(repo, None)[1] == "$IDS_DENYLIST_FILE"


def test_denylist_errors_and_require(repo, tmp_path, monkeypatch, capsys):
    rc, _, err = run(capsys, "--all", "--denylist", str(tmp_path / "nope.txt"))
    assert rc == 2 and "does not exist" in err
    rc, _, err = run(capsys, "--all", "--require-denylist")
    assert rc == 1 and "no denylist" in err
    monkeypatch.setenv("IDS_DENYLIST_FILE", str(tmp_path / "nope.txt"))
    rc, _, err = run(capsys, "--all")
    assert rc == 2 and "IDS_DENYLIST_FILE" in err


def test_no_denylist_only_warns(repo, capsys):
    put(repo, "a.md", "hi\n")
    rc, _, err = run(capsys, "--staged")
    assert rc == 0 and "WARN no denylist" in err


def test_exactly_one_mode(repo, capsys):
    with pytest.raises(SystemExit):
        pg.main([])
    with pytest.raises(SystemExit):
        pg.main(["--all", "--staged"])


# ----------------------------------------------------------------- history range

def test_history_over_a_range_with_a_deleted_file(repo, monkeypatch, capsys):
    monkeypatch.setenv("PRIVACY_DENYLIST", TOWN)
    monkeypatch.setenv("PRIVACY_FINGERPRINTS", NUM)
    put(repo, "keep.md", "hello\n")
    commit(repo, "first")
    base = head(repo)
    put(repo, "tmp.md", f"{TOWN}\n")
    commit(repo, "add")
    put(repo, "tmp2.md", f"area {NUM}\n")
    commit(repo, "add two")
    subprocess.run(["git", "rm", "-q", "tmp.md", "tmp2.md"], cwd=repo, check=True)
    commit(repo, "remove both")
    rc, out, _ = run(capsys, "--all")
    assert rc == 0
    rc, out, err = run(capsys, "--history", f"{base}..HEAD")
    assert rc == 1 and "PRIV-DENY" in out and "PRIV-PRINT" in out
    assert "tmp.md@" in out and "tmp2.md@" in out
    assert TOWN not in out + err and NUM not in out + err
    rc, out, _ = run(capsys, "--history", f"{base}..HEAD", "--ci")
    assert "line" not in out
    # a range that starts after the additions sees only the deletion commit
    mid = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo, capture_output=True, text=True).stdout.strip()
    rc, out, _ = run(capsys, "--history", f"{mid}..HEAD")
    assert rc == 0


def test_history_with_an_unknown_base_or_no_head_scans_everything(repo, monkeypatch, capsys):
    monkeypatch.setenv("PRIVACY_DENYLIST", TOWN)
    put(repo, "a.md", f"{TOWN}\n")
    commit(repo)
    for rng in ("deadbeefdeadbeefdeadbeefdeadbeefdeadbeef..HEAD", "0" * 40 + "..", "0" * 40 + "..HEAD"):
        rc, out, _ = run(capsys, "--history", rng)
        assert rc == 1, rng


def test_history_includes_the_root_commit(repo, monkeypatch, capsys):
    monkeypatch.setenv("PRIVACY_FINGERPRINTS", NUM)
    put(repo, "a.md", f"{NUM}\n")
    commit(repo)
    rc, out, _ = run(capsys, "--history", f"{'0' * 40}..HEAD")
    assert rc == 1 and "a.md@" in out


# ----------------------------------------------------------------- other inputs

def test_listed_files_and_commit_msg_mode(repo, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PRIVACY_FINGERPRINTS", NUM)
    put(repo, "x.md", f"{NUM}\n", add=False)
    rc, out, _ = run(capsys, "x.md")
    assert rc == 1 and "x.md" in out
    msg = tmp_path / "MSG"
    msg.write_text(f"hello {NUM}\n")
    rc, out, _ = run(capsys, "--commit-msg", str(msg))
    assert rc == 1 and "commit message" in out
    msg.write_text("hello\n")
    assert run(capsys, "--commit-msg", str(msg))[0] == 0


def test_denylist_in_binary_content_and_paths(repo, monkeypatch, capsys):
    monkeypatch.setenv("PRIVACY_DENYLIST", TOWN)
    put(repo, "ok/icon.dat", b"\x00\x01" + TOWN.encode("utf-16-le"))
    put(repo, f"docs/{TOWN.lower()}.md", "x\n")
    rc, out, _ = run(capsys, "--staged")
    assert rc == 1 and "binary content" in out and "file path" in out


def test_tracked_files_skip_missing_paths(repo, capsys):
    put(repo, "gone.md", "x\n")
    (repo / "gone.md").unlink()
    rc, out, err = run(capsys, "--all")
    assert rc == 0 and "0 items checked" in err
