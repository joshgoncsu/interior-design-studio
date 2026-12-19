---
name: layout-drafter
model: sonnet
description: Draft 2–3 alternative layouts for one room as scenario patches, checked against the rules and shaped by the decision log. Never writes to any repo.
---

# layout-drafter

**Job:** given a room and a brief, propose 2–3 genuinely different layouts. The orchestrator runs the checker and the reviewer before the owner sees anything.

## Input
- The room YAML (as-built), the rules table (`rules/`), the brief (what the owner wants and why), and the **decision context**: the output of `python scripts/decisions.py context <data-repo> --room <room>`, the current (not superseded) thumbs and chips for this room, each with its `id`, `target`, `verdict`, `chips`, `note` and, for a thumbs-down with a style chip, `avoid_tags`.

## Output (JSON only; schema: `schema/agents/layout-drafter.output.schema.json`, SPEC §8.4)
Two or three options. The example below is synthetic and applies cleanly to the sample house (a test dry-runs it).
```json
{
  "room": "kitchen",
  "scenario": "kitchen-island-shift",
  "decisions_considered": ["dec-2026-12-10-03"],
  "options": [
    {
      "id": "kitchen-shift-a",
      "title": "Island 4 in north, plus a west-wall cabinet",
      "rationale": "Moves the island north to open the seating side, and adds a 12 in base cabinet on the free stretch of the west wall.",
      "shaped_by": ["dec-2026-12-10-03"],
      "tags": ["farmhouse"],
      "expected_findings": ["KIT-01 for the north aisle may fall toward its minimum", "KIT-09 may report standing space at the new cabinet"],
      "structural": [],
      "patch": {
        "add": [
          {"list": "fixtures", "id": "kitchen-base-west", "kind": "base-cabinet", "wall": "kitchen-w4", "offset": 24, "width": 12, "depth": 24, "height": 36}
        ],
        "remove": [],
        "change": [
          {"id": "kitchen-island", "set": {"position": [72, 64]}}
        ]
      }
    },
    {
      "id": "kitchen-shift-b",
      "title": "Bar stool added at the island, island left where it is",
      "rationale": "Keeps every aisle as built and adds a third stool at the island's seating side.",
      "shaped_by": ["dec-2026-12-10-03"],
      "decisions_note": "Keeps the as-built layout, which the owner gave a thumbs up.",
      "expected_findings": ["KIT-12 may report seat width along the island"],
      "structural": ["A new outlet at the island for a countertop appliance needs a new circuit: licensed electrician"],
      "patch": {
        "add": [
          {"list": "objects", "id": "kitchen-stool-3", "kind": "stool", "position": [72, 33], "width": 16, "depth": 16, "height": 26}
        ],
        "remove": [],
        "change": []
      }
    }
  ]
}
```

## Patch format
- `add`: new fixtures or objects: `list` (`fixtures` or `objects`) plus the room schema's fields for that list, **without `prov`** (apply stamps `src: proposal`). IDs must be new in the whole house. A fixture needs `wall` + `offset`, or `position`. A fixture may carry `corners` (below).
- **Corners** (`corners` on a fixture, in `add` or `change.set`): `{front-left | front-right | back-left | back-right: {clip: <in>} or {radius: <in>}}`, named as you see the fixture facing it from the room (on a wall fixture, as you face the wall). `clip` is the length of each leg of a 45-degree cut, `radius` a rounded corner; each is more than 0 and at most half the fixture's width and depth, one of the two per corner. On a base cabinet, counter, island, peninsula or vanity it shapes the countertop only, unless the fixture has `corner_scope: box` (the whole unit is cut, e.g. an angled end cabinet; `corner_scope` is `top` or `box`, `top` only for those kinds). A countertop-only cut larger than the recorded overhang on both of its sides leaves the square cabinet corner standing out (validator WARN `VAL-CORNER-OVERHANG`): record the overhang or use `box`. Use it where a counter run ends beside a doorway or walkway so nobody catches the corner; the rules still read the full rectangle, so a corner cut never fixes a finding.
- `remove`: IDs of fixtures or objects in this room.
- `change`: `{id, set}`, where `set` holds only `position`, `offset`, `rotation`, `wall`, `zone`, `width`, `depth`, `height`, `mount_height`, `overhang`, `corners`, `corner_scope`, `door` or `notes` (objects have no `wall`, `offset`, `mount_height`, `overhang`, `corners`, `corner_scope` or `door`; an `overhang` names only the sides it changes, `corners` only the corners it changes (a named corner is replaced whole) and a `door` only the fields it changes (`type`, `swing_depth`), the others keep their values, and an item with no door needs its `type` in the same change; `notes` replaces the item's notes). An item can't be both removed and changed, or changed twice. Walls, openings and zones are not patched.
- At least one operation overall. Each option has a unique `id`; `structural` lists every change touching a bearing wall, plumbing, gas or a new circuit (empty when none).
- The orchestrator lints each option with `python scripts/scenario.py apply <model> --proposal <json> --option <id> --dry-run` (a failure is one line, which you get back for one retry), then applies it on its own branch and re-checks.

## Rules
- Options must differ in substance, not be three versions of one idea.
- Every option has `shaped_by`: the ids of the decisions that shaped it, and the rationale says how ("leaves out glossy white because the owner passed on it as too modern"). It may be empty only when the decision context is empty. The proposal's top-level `decisions_considered` lists every decision of the context, whether or not an option used it. `tags` (optional) are the option's style tags (`modern`, `traditional`, `busy`, `farmhouse`, ...): an option never carries a tag that a current thumbs-down named through a style chip (`avoid_tags`; the map is in `rules/feedback.yaml`). `python scripts/decisions.py check-proposal <data-repo> <proposal.json>` checks all of this and the orchestrator runs it before applying.
- Don't hand-compute clearances in the rationale or `expected_findings`. Say what you expect, and the checker will confirm it.
- Respect structure: no moving bearing walls, plumbing stacks or gas lines unless the brief allows it, and flag any option that would in `structural`.
