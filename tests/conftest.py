import contextlib
import copy
import hashlib
import io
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


# --- a scenario branch of the sample house (SPEC §8.4), made in a temp dir
SCENARIO_PROPOSAL = {
    "room": "kitchen", "scenario": "sc-test",
    "options": [
        {"id": "opt-a", "title": "Cabinet on the west wall", "rationale": "Adds storage.", "decisions_considered": [],
         "decisions_note": "none yet", "expected_findings": [], "structural": [],
         "patch": {"add": [{"list": "fixtures", "id": "kitchen-base-w1", "kind": "base-cabinet", "wall": "kitchen-w4",
                            "offset": 60, "width": 24, "depth": 24, "height": 36,
                            "notes": "Finished end panel on the open side."}],
                   "remove": ["kitchen-base-e1"],
                   "change": [{"id": "kitchen-island", "set": {"position": [72, 54], "notes": "Moved 6 in toward the north wall."}}]}},
        {"id": "opt-b", "title": "Drop one cabinet", "rationale": "Opens the east run.", "decisions_considered": [],
         "decisions_note": "none yet", "expected_findings": [], "structural": [],
         "patch": {"add": [], "remove": ["kitchen-base-e1"], "change": []}},
    ],
}


def write_brief(dst: Path, sid: str, title: str = "Open the west wall", option: str | None = "opt-a") -> None:
    """scenarios/<sid>.yaml as a scenario branch has it (option, base and applied) or, with option=None, as on main."""
    (dst / "scenarios").mkdir(exist_ok=True)
    brief = {"id": sid, "room": "kitchen", "title": title, "brief": "Try a cabinet on the west wall.",
             "status": "presented", "date": "2026-01-12"}
    if option:
        brief.update(option=option, base="abc1234", applied="2026-01-12")
    (dst / "scenarios" / f"{sid}.yaml").write_text(yaml.safe_dump(brief, sort_keys=False))


def make_scenario(dst: Path, proposal: dict | None = None, option: str = "opt-a", sid: str = "sc-test",
                  title: str = "Open the west wall") -> Path:
    """A copy of the sample house with one option applied (scenario.py apply) and its brief recording option, base and
    applied date, as the data repo's scenario branch has them."""
    import scenario as sc
    shutil.copytree(SAMPLE, dst)
    prop = dst.parent / f"{dst.name}-proposal.json"
    prop.write_text(json.dumps(proposal or SCENARIO_PROPOSAL))
    with contextlib.redirect_stdout(io.StringIO()):          # apply prints the re-check report
        assert sc.main(["apply", str(dst), "--proposal", str(prop), "--option", option, "--date", "2026-01-12"]) in (0, 1)
    write_brief(dst, sid, title, option)
    return dst


@pytest.fixture
def scenario_dir(tmp_path):
    return make_scenario(tmp_path / "scenario")
