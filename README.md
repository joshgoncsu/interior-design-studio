# Interior Design Studio

A Claude-run studio that keeps an accurate, living model of one house and uses it to plan upgrades, renovations, furniture and decor. It learns the household's taste from photos and quick thumbs-up/down feedback, and it improves itself through tests and a decision log.

This repo is the **engine**: specification, schema, rules, scripts, agent definitions, tests and the viewer. It contains no real house data. That lives in a separate private data repo, and a privacy guard keeps it out of here.

## Status

- **Spec:** [SPEC.md](SPEC.md). v1.1 is approved; v1.2 is pending approval.
- **Current phase:** MVP Phase 0 (foundations). See SPEC §12.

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
| `tests/` | Unit tests and golden tests (SPEC §11) |
| `agents/`, `SKILL.md` | Agent contracts and the studio skill |
| `rules/` | Design rule tables (from Phase 3) |
| `viewer/` | Phone-first 2D/3D viewer (from Phase 2) |

## Privacy

Real house data (address, measurements, photos, scans, documents) never goes in this repo. See SPEC §14.

## License

MIT, see [LICENSE](LICENSE). Third-party credits are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
