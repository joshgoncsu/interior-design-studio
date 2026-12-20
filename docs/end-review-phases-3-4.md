# End-of-phase review: Phases 3 and 4

Done at `9537bc8` (main plus PR #30), per SPEC §11.2 "End of a phase". Fixes landed on `phase34-end-review-fixes`.

## Results

- Full suite with the slow tests: 1867 passed (1896 after the fixes). Branch coverage of `scripts/`: 96%; changed lines since the Phase 3 base: 97%.
- Golden tests GT-03, GT-04, GT-05, GT-07 and GT-16 pass; every Phase 3 and 4 golden test is implemented.
- Impact map current.
- Hand mutation pass, about 130 mutants over `decisions.py`, `feedback_sync.py`, `corners.py`, `scenario.py`, `build_snapshot.py` and the Phase 3 decision points of `check_rules.py`. Every meaningful survivor got a test in the fix branch (aisle at exactly 36 in, DOOR-01 without a hinge, tape note at exactly the tolerance, chat note, new-log rollback, prefix scenario ids, missing brief room).

## Mutation notes: survivors kept, with reasons

| Mutant | Change | Why it is kept |
|---|---|---|
| D2 | `decisions.py`: the style-tag ban also applied to an up verdict | Equivalent: an up verdict can't carry a style chip (chips are filtered by direction when a decision is written). |
| C7 | `corners.py`: drop the `size is not None` guard | Equivalent: the schema requires every corner size to be a number. |
| B4 | the `notes` switch in `plain()` (now `scenario.plain`) | Equivalent while `main` never holds planned items (SPEC §8.4); notes-only changes are covered by their own tests. |
| R21 | a `check_rules.py` decision point the review found equivalent | Equivalent: no input reaches a different result. |
| F8 | `feedback_sync.py`: fractional seconds truncated to 3 digits before comparing | Near-equivalent: the viewer writes millisecond times, and two saves of one target can't land within the same millisecond. |
| S1 | `scenario.py`: `target` dropped from the finding key | Near-equivalent: the looser second pairing (rule and items) pairs the same findings in checker order. A test would need two findings that differ only by `target` and come out of order, which the checker doesn't produce. |

## Exit criteria

- Met in code: Phase 3 (rules, checker, re-check, reviewer contract; GT-03 to GT-05, GT-16) and Phase 4 (feedback in the viewer, sync, decision log, `context`, `check-proposal`; GT-07).
- Owner: the real-house proposal (D1) reviewed; two real feedback rounds with the next pick shaped by them; phone test of the viewer changes; the data repo's real-house smoke run.
