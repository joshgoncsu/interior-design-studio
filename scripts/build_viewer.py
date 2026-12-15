#!/usr/bin/env python3
"""Build the viewer page (SPEC §7.3, CAP-06/07/08): one self-contained HTML file.

Takes viewer/template.html, inlines viewer/viewer.css and viewer/viewer.js, and embeds the
snapshot from scripts/build_snapshot.py. The only things the page loads from outside are
Google Fonts and, when the 3D tab first opens, three.js r147 from jsDelivr (pinned, with
integrity hashes).

The result is published as a private Claude artifact. Like the snapshot, a real house's
page is never written inside the engine repo (SPEC §14).

Usage:
  python scripts/build_viewer.py MODEL_DIR --out FILE [--built YYYY-MM-DD] [--scenario DIR ...]

--scenario DIR is a checked-out scenario branch of the data repo (SPEC §8.4); repeat it for each scenario to show.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from build_snapshot import SAMPLE_HOUSE, ScenarioError, build as build_snapshot, check_snapshot, inside
from check_rules import DataError
from validate import ENGINE_ROOT, validate

VIEWER = ENGINE_ROOT / "viewer"
SLOTS = ("/*@CSS*/", "/*@JS*/", "/*@SNAPSHOT*/")


def embed_json(data: dict) -> str:
    """JSON that is safe inside <script type="application/json">: no '</' or '<!--' sequences."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return text.replace("</", "<\\/").replace("<!--", "<\\u0021--")


def render(snapshot: dict) -> str:
    template = (VIEWER / "template.html").read_text(encoding="utf-8")
    css = (VIEWER / "viewer.css").read_text(encoding="utf-8")
    js = (VIEWER / "viewer.js").read_text(encoding="utf-8")
    for slot in SLOTS:
        if template.count(slot) != 1:
            raise SystemExit(f"viewer/template.html must contain {slot} exactly once")
    if "</script" in js.lower() or "</style" in css.lower():
        raise SystemExit("viewer.js or viewer.css contains a closing tag that would end its block early")
    return (template.replace("/*@CSS*/", css)
                    .replace("/*@JS*/", js)
                    .replace("/*@SNAPSHOT*/", embed_json(snapshot)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the self-contained viewer page for a house model.")
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--built", help="build date to record, YYYY-MM-DD (default: today)")
    ap.add_argument("--scenario", action="append", default=[], type=Path, metavar="DIR",
                    help="a checked-out scenario branch of the data repo (full model folder, scenarios/<id>.yaml "
                         "records the applied option); shown next to the house as built. Repeatable")
    args = ap.parse_args(argv)

    for d in [args.model_dir, *args.scenario]:
        errors = validate(d).errors
        if errors:
            for f in errors:
                print(f.line(), file=sys.stderr)
            print(f"viewer not built: {d} has {len(errors)} validation error(s)", file=sys.stderr)
            return 1
    if inside(args.out, ENGINE_ROOT) and not all(inside(d, SAMPLE_HOUSE) for d in [args.model_dir, *args.scenario]):
        print("viewer not built: a real house's page can't be written inside the engine repo (SPEC §14)", file=sys.stderr)
        return 2
    try:
        snapshot = build_snapshot(args.model_dir, args.built, scenarios=args.scenario)
    except (ScenarioError, DataError) as e:
        print(f"viewer not built: {e}", file=sys.stderr)
        return 2
    problems = check_snapshot(snapshot)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print("viewer not built: the snapshot doesn't match schema/viewer-snapshot.schema.json", file=sys.stderr)
        return 3
    html = render(snapshot)
    args.out.write_text(html, encoding="utf-8")
    print(f"wrote {args.out} ({len(html) / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
