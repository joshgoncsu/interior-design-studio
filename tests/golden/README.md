# Golden tests

Known-answer checks from SPEC §11.1. They run on every PR that touches SKILL.md, agents, rules or scripts (SPEC §10, loop L3), and they must all pass to merge.

- `registry.yaml` lists every golden test, its release and phase, and whether it is implemented yet.
- `test_registry.py` fails if the registry and SPEC.md drift apart.
- Implemented tests live next to it as `test_gtNN_*.py`.

Synthetic tests use `sample-house/`. Tests on the real house run only in the private data repo.
