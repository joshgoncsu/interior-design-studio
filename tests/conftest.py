import copy
import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml
import yamlio

ENGINE_ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ENGINE_ROOT / "sample-house"


GIT_IDENTITY = {"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"}


@pytest.fixture(autouse=True)
def _no_git_hook_env(monkeypatch):
    """Inside a git hook, GIT_DIR and GIT_INDEX_FILE point at the real repo, and tests that make throwaway repos would
    write into it. Drop every GIT_* variable (GIT_CONFIG_*, GIT_CONFIG_PARAMETERS included) except the author and
    committer identity. tests/unit/test_git_isolation.py proves it."""
    for var in [v for v in os.environ if v.startswith("GIT_") and v not in GIT_IDENTITY]:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def house(tmp_path):
    """A fresh copy of the synthetic sample house that a test may change."""
    dst = tmp_path / "house"
    shutil.copytree(SAMPLE, dst)
    return dst


def edit_yaml(path: Path, change) -> None:
    """Load a YAML file, let `change(data)` mutate it, and write it back."""
    data = yamlio.load(path)
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


TAPE = "tape"  # provenance source for synthetic tape values written by tests


def measured(value: float, *, ref: str = "ev-tape-sample", date: str = "2026-01-11", conf: str = "H") -> dict:
    """A synthetic measured value ({v, src, ref, date, conf}), as a tape check would record it."""
    return {"v": value, "src": TAPE, "ref": ref, "date": date, "conf": conf}


# --- a session-wide memo of scan_mesh.register
# Registering a mesh costs about a second and many tests register the same mesh against the same room. The memo is
# keyed on register's arguments (the mesh arrays' bytes, the room, the fronts, samples and seed) and hands back a
# copy. It does not see scan_mesh's module constants: a test that changes one (monkeypatch) must be marked
# `registration`, as must every test about registration itself, so those run the real thing.

_REGISTER_MEMO: dict[str, object] = {}


def _register_key(mesh, room, samples, seed, fronts) -> str:
    h = hashlib.sha256()
    for name in ("P", "Z", "N", "NY", "A"):
        arr = getattr(mesh, name)
        h.update(name.encode() + str(arr.shape).encode() + str(arr.dtype).encode() + arr.tobytes())
    h.update(json.dumps([room, fronts, samples, seed], sort_keys=True, default=str).encode())
    return h.hexdigest()


@pytest.fixture(autouse=True)
def memo_register(request, monkeypatch):
    if request.node.get_closest_marker("registration"):
        return
    import scan_mesh
    real = scan_mesh.register

    def register(mesh, room, samples=4000, seed=0, fronts=None):
        key = _register_key(mesh, room, samples, seed, fronts)
        if key not in _REGISTER_MEMO:
            _REGISTER_MEMO[key] = real(mesh, room, samples=samples, seed=seed, fronts=fronts)
        return copy.deepcopy(_REGISTER_MEMO[key])

    monkeypatch.setattr(scan_mesh, "register", register)
