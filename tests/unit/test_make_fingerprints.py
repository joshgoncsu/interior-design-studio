"""make_fingerprints builds the list from a synthetic data folder and flags engine-repo overlaps."""
import subprocess

import pytest

import make_fingerprints as mf
import privacy_guard as pg

A = "7311." + "8642"
B = "512." + "0907"


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    (d / "rooms").mkdir(parents=True)
    (d / "measurements").mkdir()
    (d / "house.yaml").write_text(f"id: h\nwidth: {A}\nshort: 12.5\nwhole: 40\n")
    (d / "rooms" / "a.yaml").write_text(f"x: [{B}, 3.25, -{A}, 0.25]\nnote: 'ref v1.2.33'\n")
    (d / "measurements" / "m.yaml").write_text(f"- {{v: {B}}}\n")
    for sub, name in (("privacy", "fingerprints.md"), ("ci", "x.yaml"), (".github", "w.md"), ("rooms/privacy", "deep.yaml")):
        (d / sub).mkdir(parents=True, exist_ok=True)
        (d / sub / name).write_text("z: 9999.99\n")
    (d / "notes").mkdir()
    (d / "notes" / "log.md").write_text("Decided: counter 6001.25 wide\n")
    (d / "evidence").mkdir()
    (d / "evidence" / "scan.json").write_text('{"w": 7002.5, "h": [7003.75]}\n')
    (d / "readme.txt").write_text("8001.11\n")
    return d


@pytest.fixture
def engine(tmp_path):
    e = tmp_path / "engine"
    e.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=e, check=True)
    (e / "notes.md").write_text(f"one\nsize {B} here\n")
    (e / "clean.md").write_text("nothing 3.5\n")
    (e / "blob.bin").write_bytes(b"\0" + B.encode())
    subprocess.run(["git", "add", "-A"], cwd=e, check=True)
    return e


def test_collects_two_or_more_decimals_sorted_unique(data):
    # 12.5, 40, 0.25 and v1.2.33 are out; so are privacy/, ci/, .github/ (at any depth) and the .txt file
    got = mf.collect(mf.model_files(data))
    assert got == ["3.25", B, "6001.25", "7003.75", A]   # the json 7002.5 has one decimal: out
    assert "9999.99" not in got and "8001.11" not in got


def test_writes_the_list_and_reports_overlaps_without_values(data, engine, tmp_path, capsys):
    out = tmp_path / "cfg" / "fp.txt"
    assert mf.main([str(data), "--out", str(out)], engine_root=engine) == 0
    text = out.read_text()
    assert A in text and B in text and "3.25" in text
    said = capsys.readouterr().out
    assert "notes.md:2" in said and "clean.md" not in said and "blob.bin" not in said
    assert A not in said and B not in said
    assert B in out.read_text()  # overlapping numbers are kept, not dropped


def test_the_written_list_loads_in_the_guard(data, engine, tmp_path):
    out = tmp_path / "fp.txt"
    mf.main([str(data), "--out", str(out)], engine_root=engine)
    prints, _, ignored = pg.load_fingerprints(engine, out)
    assert set(prints) == {"3.25", A, B, "6001.25", "7003.75"} and ignored == 0


def test_refuses_to_write_inside_the_engine_repo(data, engine, capsys):
    assert mf.main([str(data), "--out", str(engine / "privacy" / "fp.txt")], engine_root=engine) == 2
    assert not (engine / "privacy").exists() and "must not be written" in capsys.readouterr().err


def test_no_overlap_message(data, tmp_path, capsys):
    e = tmp_path / "e2"
    e.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=e, check=True)
    assert mf.main([str(data), "--out", str(tmp_path / "fp.txt")], engine_root=e) == 0
    assert "no tracked file" in capsys.readouterr().out


def test_bad_data_dirs(tmp_path, engine, capsys):
    assert mf.main([str(tmp_path / "nope"), "--out", str(tmp_path / "f")], engine_root=engine) == 2
    empty = tmp_path / "empty"
    empty.mkdir()
    assert mf.main([str(empty), "--out", str(tmp_path / "f")], engine_root=engine) == 2


# ----------------------------------------------------------------- the private list never lands in a repo

def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo_with_worktree(tmp_path, monkeypatch):
    """A main checkout and a second worktree of the same repository, both with a commit."""
    main = tmp_path / "main"
    main.mkdir()
    for k, v in (("NAME", "t"), ("EMAIL", "t@e.x")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)
    _git(main, "init", "-q", "-b", "main")
    (main / "f.txt").write_text("x\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "one")
    other = tmp_path / "other"
    _git(main, "worktree", "add", "-q", "-b", "side", str(other))
    return main, other


def test_a_tilde_out_is_expanded_once_for_the_check_and_the_write(data, engine, tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(engine)
    # a shell that did not expand the ~ leaves it in the argument; the engine root is the working folder
    assert mf.main([str(data), "--out=~/.config/ids/fingerprints.txt"], engine_root=engine) == 0
    assert (home / ".config/ids/fingerprints.txt").is_file()
    assert not (engine / "~").exists() and not list(engine.rglob("fingerprints.txt"))


def test_a_tilde_out_that_expands_into_the_engine_repo_is_refused(data, engine, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(engine))
    assert mf.main([str(data), "--out", "~/priv/fingerprints.txt"], engine_root=engine) == 2
    assert not (engine / "priv").exists()


def test_other_worktrees_and_the_main_checkout_are_refused(data, repo_with_worktree, capsys):
    main, other = repo_with_worktree
    for target in (main / "p" / "fp.txt", other / "p" / "fp.txt", other / "fp.txt", main / ".git" / "fp.txt"):
        assert mf.main([str(data), "--out", str(target)], engine_root=other) == 2, target
        assert not target.exists()
    assert "must not be written" in capsys.readouterr().err


def test_a_folder_outside_every_repo_is_fine_even_when_its_parent_is_missing(data, repo_with_worktree, tmp_path):
    main, other = repo_with_worktree
    target = tmp_path / "private" / "deep" / "fp.txt"
    assert mf.main([str(data), "--out", str(target)], engine_root=other) == 0 and target.is_file()


def test_a_different_repo_is_not_the_engine_repo(data, repo_with_worktree, tmp_path):
    main, other = repo_with_worktree
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    _git(unrelated, "init", "-q")
    assert mf.main([str(data), "--out", str(unrelated / "fp.txt")], engine_root=other) == 0


def test_every_yaml_under_floors_evidence_and_systems_is_read(data):
    values = {"floors/f1.yaml": "946.571", "evidence/deep/e1.yaml": "945.562", "systems/s.yaml": "944.553"}
    for rel, v in values.items():
        p = data / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"v: {v}\n")
    assert set(values.values()) <= set(mf.collect(mf.model_files(data)))


def test_numbers_below_one_are_left_out(tmp_path):
    f = tmp_path / "h.yaml"
    f.write_text("a: 0.25\nb: 0.75\nc: 1.25\n")
    assert mf.collect([f]) == ["1.25"]


def test_an_engine_file_that_is_not_text_or_is_missing_is_skipped(tmp_path):
    e = tmp_path / "e"
    e.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=e, check=True)
    (e / "b.bin").write_bytes(b"\0" + b"1234.56")
    (e / "gone.md").write_text("x\n")
    (e / "t.md").write_text("size 1234.56\n")
    subprocess.run(["git", "add", "-A"], cwd=e, check=True)
    (e / "gone.md").unlink()
    assert mf.tracked_hits(e, {"1234.56"}) == [("t.md", 1)]


def test_a_subfolder_of_the_main_checkout_is_refused_from_another_worktree(data, repo_with_worktree, capsys):
    """git reports the common dir relative to a subfolder ('../../.git'); it must be resolved before it is compared."""
    main, other = repo_with_worktree
    (main / "tests" / "unit").mkdir(parents=True)
    target = main / "tests" / "unit" / "fp.txt"
    assert mf.main([str(data), "--out", str(target)], engine_root=other) == 2
    assert not target.exists() and "must not be written" in capsys.readouterr().err


def test_a_symlink_into_a_worktree_is_refused(data, repo_with_worktree, tmp_path):
    main, other = repo_with_worktree
    link = tmp_path / "innocent"
    link.symlink_to(main, target_is_directory=True)
    target = link / "fp.txt"
    assert mf.main([str(data), "--out", str(target)], engine_root=other) == 2
    assert not (main / "fp.txt").exists()


def test_a_dotdot_path_is_refused_when_it_lands_in_a_repo_and_accepted_when_it_leaves(data, repo_with_worktree, tmp_path):
    main, other = repo_with_worktree
    sneaky = tmp_path / "elsewhere" / ".." / "other" / "fp.txt"           # resolves into the other worktree
    assert mf.main([str(data), "--out", str(sneaky)], engine_root=main) == 2
    assert not (other / "fp.txt").exists()
    (other / "sub").mkdir()
    leaving = other / "sub" / ".." / ".." / "outside.txt"                   # starts in a worktree, ends outside every repo
    assert mf.main([str(data), "--out", str(leaving)], engine_root=main) == 0
    assert (tmp_path / "outside.txt").is_file()
