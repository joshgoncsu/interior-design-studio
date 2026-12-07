import shutil
from pathlib import Path

import pytest
import yaml

ENGINE_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ENGINE_ROOT / "sample-house"


@pytest.fixture
def house(tmp_path):
    """A fresh copy of the synthetic sample house that a test may change."""
    dst = tmp_path / "house"
    shutil.copytree(SAMPLE, dst)
    return dst


def edit_yaml(path: Path, change) -> None:
    """Load a YAML file, let `change(data)` mutate it, and write it back."""
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


TAPE = "tape"  # provenance source for synthetic tape values written by tests


def measured(value: float, *, ref: str = "ev-tape-sample", date: str = "2026-01-11", conf: str = "H") -> dict:
    """A synthetic measured value ({v, src, ref, date, conf}), as a tape check would record it."""
    return {"v": value, "src": TAPE, "ref": ref, "date": date, "conf": conf}
