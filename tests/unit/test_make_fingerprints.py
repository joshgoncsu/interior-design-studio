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
    (d / "other.yaml").write_text("z: 9999.99\n")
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
    assert mf.collect(mf.model_files(data)) == ["3.25", B, A]  # 12.5, 40, 0.25, v1.2.33 and other.yaml are out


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
    assert set(prints) == {"3.25", A, B} and ignored == 0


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
