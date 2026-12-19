# House model schema v1

The house model is a folder of YAML files (SPEC §5). The validator in `scripts/validate.py` checks every file against these schemas, then checks references, provenance and geometry.

| File in the model | Schema | Holds |
|---|---|---|
| `house.yaml` | `house.schema.json` | House record, coordinate frame, list of floors |
| `floors/<id>.yaml` | `floor.schema.json` | One floor level and its elevation |
| `rooms/<id>.yaml` | `room.schema.json` | Outline, zones (open-plan areas), walls, openings, fixtures (built-ins) and objects (movable) |
| `systems/<id>.yaml` | `system.schema.json` | HVAC, water heater, panel, sump, etc. |
| `evidence/index.yaml` | `evidence.schema.json` | Every source: documents, photos, scans, tape sessions, owner statements |
| `measurements/<id>.yaml` | `measurement.schema.json` | Tape or laser spot-check sessions |

Shared definitions (IDs, dates, provenance, measured values) are in `common.schema.json`.

`viewer-snapshot.schema.json` isn't part of the model. It describes what `scripts/build_snapshot.py` hands the viewer page (SPEC §7.3): the model's geometry ready to draw, with each value's resolved source, date and confidence. Snapshots of the real house are never written inside this repo.

## Conventions

- **Units:** inches (decimal). **Frame:** x = plan east, y = plan north. Room outlines are lists of points, not closed.
- **Provenance:** every file has a `prov` block (source, date, confidence and, for tape/scan/photo/doc, an evidence `ref`). Anything inside inherits it. Any single value can override it by being written as `{v, src, ref, date, conf}`.
- **Walls** run from `from` to `to`, along one edge of the room outline (either direction, any order). Split an edge into two walls by adding a corner to the outline. Openings and wall-mounted fixtures are placed by `offset` from the wall's start point. Freestanding fixtures (islands) use `position` (center) and `rotation`.
- **Zones** split one room outline into named areas when there are no walls between them (e.g. an open kitchen and dining area). Each zone has a `kind` (kitchen, dining, living...) and its own outline. Fixtures and objects can name their `zone`. Zones should stay inside the room and not overlap; sharing an edge is fine.

## Validator codes

| Code | Severity | Meaning |
|---|---|---|
| VAL-SCHEMA | ERROR | A file doesn't match its schema |
| VAL-YAML / VAL-MISSING | ERROR | Unreadable YAML, or no `house.yaml` |
| VAL-ID-DUP | ERROR | The same ID is used twice |
| VAL-REF | ERROR | A reference (floor, wall, room, evidence, measurement target) doesn't resolve |
| VAL-PROV | ERROR | A number has no source, date and confidence (GT-06) |
| VAL-POLY | ERROR | A room outline repeats a corner, has no area, or isn't a simple shape (crossing, touching or overlapping edges) |
| VAL-CLOSE | ERROR / WARN | A wall doesn't run along an edge of the room outline, or two walls share an edge (ERROR); an edge has no wall (WARN). Wall order doesn't matter. |
| VAL-UNKNOWN | WARN | A `.yml` file the validator would otherwise skip |
| VAL-SKIP | INFO | Reference and geometry checks skipped for a file until its schema errors are fixed |
| VAL-LEN | WARN | A measured wall length disagrees with the geometry by more than the tolerance (default ±1 in) |
| VAL-OPEN | ERROR / WARN | An opening doesn't fit its wall, or its sill/head heights don't make sense |
| VAL-FIX | ERROR | A wall-mounted fixture runs past the end of its wall |
| VAL-CORNER | ERROR | A fixture's corner has a size of 0 or less, more than half its width or depth, both `clip` and `radius`, or a `corner_scope` that doesn't fit |
| VAL-CORNER-OVERHANG | WARN | A countertop-only corner (clip or radius) is larger than the recorded overhang on both of its sides, so the square cabinet corner stands out past the cut (`corner_scope: box` cuts the cabinet too) |
| VAL-ZONE | ERROR / WARN | A zone outline isn't a simple shape (ERROR); a zone extends past the room outline, two zones overlap, or an item's center sits outside its zone (WARN) |

## Agent output schemas

`schema/agents/` holds the JSON contracts for helper-model output (SPEC §9): `photo-extractor`, `doc-extractor` and `reviewer`. The orchestrator validates every agent result against these before merging anything. `tests/unit/test_agent_contracts.py` checks that each agent's documented example passes its schema. The `layout-drafter` schema arrives in Phase 3 with the rules checker.
