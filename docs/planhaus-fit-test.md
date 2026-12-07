# planhaus fit test (Phase 0)

**Date:** 2026-12-07 · **planhaus commit:** `5b78df6` (2026-06-11) · **License:** MIT
**Method:** a read-only code review of `scripts/room_spatial.py` (2,430 lines), `scripts/rules/clearances.yaml`, `templates/rooms/_template.yaml` and `docs/architecture.md`. planhaus code was not run in the build environment: it's treated as a reference, not a dependency (SPEC §15).

## Verdict: reference only. Reimplement the logic, don't import the code.

planhaus's **rules and check ideas fit** the studio. Its **data model and code don't.** The engine reimplements the checks on its own schema with `shapely`, with tests, and in inches. Any file that ends up close to planhaus code keeps the MIT header, and THIRD_PARTY_NOTICES.md gets the full license in that same change (SPEC §15).

## Why the code doesn't fit

| Area | planhaus | Studio (SPEC §5) | Fit |
|---|---|---|---|
| Wall geometry | Traced from a start corner with `direction` ∈ north/south/east/west plus a length. Only right angles. | Absolute `from`/`to` points. Real scans arrive rotated and can have non-right-angle walls (Phase 1 requirement). | ✗ |
| Positions | Offsets from two perpendicular reference walls, rounded to whole cm | Center point plus rotation, or wall plus offset, in decimal inches | ✗ |
| Units | Centimeters | Inches | Convert |
| Provenance | None | Source, date and confidence on every value | ✗ |
| Structure | One script: loading, checks, plotting and CLI together. No tests. | Small tested modules, golden tests in CI | ✗ |
| Geometry primitives | Hand-written SAT overlap, segment distance, point-in-polygon | `shapely` (already a dependency) covers these robustly | Use shapely |

Adapting the loader would mean rewriting most of it. The checks are short once the geometry is in shapely.

## What the studio adopts (as ideas, rewritten)

| planhaus piece | Use in the studio | Phase |
|---|---|---|
| Rules table: `id`, `name`, `applies`, `min`/`ideal`, `source`, `notes` | Already the SPEC §8.1 format, in inches | 3 |
| Severity: below min → ERROR, below ideal → WARN, missing data → SKIP with a reason | Same (SPEC §8.1, GT-04) | 3 |
| KIT-01 edge clearance: only the counter-facing edge counts; obstacles projected onto the edge span plus rays to the room boundary | KIT-01/02/03 aisles, measured from the farthest-protruding edge | 3 |
| DOOR-01: quarter-circle swing tried from both hinge sides when the hinge is unknown. One side blocked → WARN naming the free side; both → ERROR | DOOR-01, using `swing` when the schema has it | 3 |
| CIRC-01: raster corridor width (5 cm grid, erosion binary search) between each pair of openings | CIRC-01 on a 2 in grid | 3 |
| GEOM-01: overlapping items and items outside the room | GEOM-01 with shapely `intersects`/`within` | 3 |
| WIN-01: clear approach rectangle in front of operable windows | WIN-01 | 3 |
| ZONE-01: zone bounds contain their members | Zones as polygons (not axis-aligned boxes) inside one room, for open-plan spaces | 1 |
| "Skip and say why" when data is missing (e.g. "zones: not specified") | The validator and rules engine report SKIP findings with a reason | 1, 3 |

## Not adopted

- Furniture catalog, vector DB and its MCP server (product sourcing is R5, with its own gate-then-score design).
- Edit hooks and PNG floor-plan rendering (the studio's viewer is the hosted page, Phase 2).
- Furniture registry, brief and concept files (taste profiles are R3).
- planhaus's general room rules (seating, dining, bed, TV, rugs, proportions) wait for R3 (SPEC §8.3). The table above is the MVP subset.

## Exit

Phase 0 exit "fit-test verdict recorded" is met by this file. SPEC §15's "pending the fit test" wording is updated in the next SPEC change.
