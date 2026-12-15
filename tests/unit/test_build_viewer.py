"""Viewer page builder (SPEC §7.3): one self-contained page with the snapshot inlined."""

import json
import re
import shutil
import subprocess

import pytest

import build_snapshot as bs
import build_viewer as bv
from conftest import ENGINE_ROOT, SAMPLE, edit_yaml


def embedded_snapshot(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="snapshot">(.*?)</script>', html, re.DOTALL)
    assert m, "no snapshot block"
    return json.loads(m.group(1))


def test_page_inlines_css_js_and_the_snapshot(tmp_path):
    out = tmp_path / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12"]) == 0
    html = out.read_text()
    assert html.startswith("<!DOCTYPE html>")
    for slot in bv.SLOTS:
        assert slot not in html
    assert embedded_snapshot(html) == bs.build(SAMPLE, built="2026-01-12")
    assert "<title>" in html and 'name="viewport"' in html


def test_text_from_the_model_cannot_end_the_snapshot_block(house, tmp_path):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d.update(notes="</script><script>alert(1)</script> <!-- x"))
    out = tmp_path / "viewer.html"
    assert bv.main([str(house), "--out", str(out)]) == 0
    html = out.read_text()
    room = embedded_snapshot(html)["floors"][0]["rooms"]
    assert any("</script><script>alert(1)</script>" in r.get("notes", "") for r in room)
    assert html.count("</script>") == 2      # the snapshot block and the viewer script, nothing else


def test_refuses_an_invalid_model_and_real_data_inside_the_engine(house, tmp_path, capsys):
    out = ENGINE_ROOT / "viewer-should-not-exist.html"
    assert bv.main([str(house), "--out", str(out)]) == 2
    assert not out.exists()
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d.pop("polygon"))
    assert bv.main([str(house), "--out", str(tmp_path / "v.html")]) == 1
    assert "validation error" in capsys.readouterr().err


def test_three_js_is_pinned_with_integrity_hashes():
    js = (ENGINE_ROOT / "viewer/viewer.js").read_text()
    urls = re.findall(r"\['(https://[^']+)', '(sha384-[A-Za-z0-9+/=]+)'\]", js)
    assert len(urls) == 2
    for url, _ in urls:
        assert url.startswith("https://cdn.jsdelivr.net/npm/three@0.147.0/")


def test_refuses_a_snapshot_that_breaks_its_schema(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bv, "check_snapshot", lambda snap: ["ERROR SNAP-SCHEMA: floors: broken"])
    out = tmp_path / "v.html"
    assert bv.main([str(SAMPLE), "--out", str(out)]) == 3
    assert not out.exists() and "SNAP-SCHEMA" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_viewer_script_parses():
    res = subprocess.run(["node", "--check", str(ENGINE_ROOT / "viewer/viewer.js")], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


# --- scenarios (SPEC §7.3, §8.4)

def test_scenario_flag_is_repeatable_and_lands_in_the_page(tmp_path):
    from conftest import make_scenario
    a = make_scenario(tmp_path / "a", sid="sc-a", title="First")
    b = make_scenario(tmp_path / "b", option="opt-b", sid="sc-b", title="Second")
    out = tmp_path / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--built", "2026-01-12", "--scenario", str(a), "--scenario", str(b)]) == 0
    snap = embedded_snapshot(out.read_text())
    assert [s["id"] for s in snap["scenarios"]] == ["sc-a", "sc-b"]
    assert snap == bs.build(SAMPLE, built="2026-01-12", scenarios=[a, b])


def test_no_scenario_flag_leaves_the_page_without_scenarios(tmp_path):
    out = tmp_path / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out)]) == 0
    assert "scenarios" not in embedded_snapshot(out.read_text())


def test_bad_scenario_folders_are_refused_in_one_line(scenario_dir, house, tmp_path, capsys):
    out = tmp_path / "viewer.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--scenario", str(house)]) == 2       # no applied option
    err = capsys.readouterr().err
    assert err.startswith("viewer not built: ") and err.count("\n") == 1 and not out.exists()
    edit_yaml(scenario_dir / "rooms/kitchen.yaml", lambda d: d.pop("polygon"))
    assert bv.main([str(SAMPLE), "--out", str(out), "--scenario", str(scenario_dir)]) == 1
    assert "validation error" in capsys.readouterr().err


def test_a_real_scenario_cant_be_written_inside_the_engine_repo(scenario_dir, capsys):
    out = ENGINE_ROOT / "viewer-should-not-exist.html"
    assert bv.main([str(SAMPLE), "--out", str(out), "--scenario", str(scenario_dir)]) == 2
    assert not out.exists() and "engine repo" in capsys.readouterr().err
