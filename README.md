# Interior Design Studio

A Claude-run studio that keeps an accurate, living model of one house and uses it to plan upgrades, renovations, furniture and decor. It learns the household's taste from photos and quick thumbs-up/down feedback, and it improves itself through tests and a decision log.

This repo is the **engine**: specification, schema, rules, scripts, agent definitions, tests and the viewer. It contains no real house data. That lives in a separate private data repo, and a privacy guard keeps it out of here.

## Status

- **Spec:** [SPEC.md](SPEC.md), v1.8 (draft; merging its PR is the owner's approval).
- **Current phase:** MVP Phase 3 (scenarios and rules). See SPEC §12.

## How it works (short version)

- An **orchestrator** model (Claude Opus) runs the interviews, makes the design calls, and is the only thing allowed to change the house model.
- **Helper models** (Haiku, Sonnet) pull data out of photos and documents and draft options. They return proposals; they never write to the model.
- An **independent reviewer** critiques every proposal, so nothing grades its own work.
- **Facts come from tools.** Geometry, clearances and quantities are computed by scripts, not estimated in prose.
- **Every value records its source, date and confidence**, such as tape, LiDAR scan, photo or document.

## Layout

| Path | What |
|---|---|
| `SPEC.md` | The approved specification (canonical) |
| `schema/` | JSON Schemas for the house model |
| `scripts/` | Validation, checks and tooling |
| `sample-house/` | A small synthetic house used for tests and demos |
| `tests/` | Unit tests and golden tests (SPEC §11). Dev: `pytest -n auto` runs all; `python scripts/test_select.py --run` runs what your change needs (SPEC §11.2) |
| `agents/`, `SKILL.md` | Agent contracts and the studio skill |
| `rules/` | Design rule tables: `scan.yaml` (scan review thresholds), `kitchen.yaml` and `general.yaml` (checked by `scripts/check_rules.py`, SPEC §8) |
| `viewer/` | Phone-first viewer page: plan, 3D, details, capture checklist. `scripts/build_viewer.py` builds it with the model's snapshot inlined |

## Privacy

Real house data (address, measurements, photos, scans, documents) never goes in this repo. See SPEC §14.

`scripts/privacy_guard.py` enforces this. It blocks:

- photos, scans, documents and archives, by extension or by file signature
- other binaries, Git LFS pointers, and data files outside `sample-house/`
- real-capture model data, street addresses, coordinates, and any string on the private denylist

It never prints what it matched. It runs:

- **On every commit and commit message**, once enabled in a clone: `git config core.hooksPath .githooks`. It reads the denylist from the private data repo when that repo is cloned next to this one.
- **In CI** on every push and PR, over the current files and every commit in the range. CI **fails until the repo secret `PRIVACY_DENYLIST` is set** (one private string per line). On PRs it uses the base branch's copy of the guard.

## License

MIT, see [LICENSE](LICENSE). Third-party credits are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
