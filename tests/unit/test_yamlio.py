"""yamlio: the C loader and the pure-Python loader read the sample house to the same data."""
import datetime as dt

import pytest
import yaml

import yamlio
from conftest import SAMPLE


def _files():
    return sorted(SAMPLE.rglob("*.yaml"))


def test_sample_house_loads_the_same_both_ways():
    files = _files()
    assert files
    for f in files:
        assert yamlio.load(f, yaml.SafeLoader) == yamlio.load(f, yamlio.Loader), f


def test_dates_come_back_as_date_objects_both_ways():
    text = "when: 2026-12-05\nstamp: 2026-12-05 10:30:00\nn: 1.50\n"
    for loader in {yaml.SafeLoader, yamlio.Loader}:
        data = yamlio.load(text, loader)
        assert data["when"] == dt.date(2026, 12, 5)
        assert isinstance(data["stamp"], dt.datetime)
        assert data["n"] == 1.5


def test_path_and_text_inputs_agree(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("a: [1, 2]\nb: {c: d}\n", encoding="utf-8")
    assert yamlio.load(p) == yamlio.load(p.read_text()) == {"a": [1, 2], "b": {"c": "d"}}


def test_bad_yaml_raises_yaml_error_either_way():
    for loader in {yaml.SafeLoader, yamlio.Loader}:
        with pytest.raises(yaml.YAMLError):
            yamlio.load("a: [1, 2\n", loader)


def test_falls_back_when_libyaml_is_missing(monkeypatch):
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    import importlib
    try:
        mod = importlib.reload(yamlio)
        assert mod.Loader is yaml.SafeLoader
    finally:
        monkeypatch.undo()
        importlib.reload(yamlio)
