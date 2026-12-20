#!/usr/bin/env python3
"""The decision log (SPEC §7.2) as the layout-drafter sees it.

  python scripts/decisions.py context DATA_REPO [--room ID]
  python scripts/decisions.py check-proposal DATA_REPO PROPOSAL.json

`context` prints the current decisions (those no later decision supersedes) for a room as compact JSON: the input the
layout-drafter's brief carries. `check-proposal` checks a proposal against the same context (GT-07, the deterministic
part): every current decision of the room is in `decisions_considered`, every id an option cites exists, and no option
carries a style tag that a current thumbs-down named through a style chip. It prints one line per problem and exits 1;
exit 2 is a usage or data problem. `validate.py` calls `validate_log` for the log's own checks.
The chips and the chip-to-tag map live in rules/feedback.yaml.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml
import yamlio
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ENGINE_ROOT = Path(__file__).resolve().parent.parent
VOCAB_PATH = ENGINE_ROOT / "rules" / "feedback.yaml"
SCHEMA_DIR = ENGINE_ROOT / "schema"
LOG_PATH = Path("decisions") / "log.yaml"


class DataError(Exception):
    """A usage or data problem: one line, exit 2."""


def _plain(value: Any) -> Any:
    """YAML reads 2026-12-14 as a date; the log keeps dates as text."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def load_vocab(path: Path = VOCAB_PATH) -> dict[str, dict]:
    """{chip id: {id, verdict, label, style_tag?}}."""
    try:
        data = yamlio.load(path)
        chips = {c["id"]: c for c in data["chips"]}
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise DataError(f"{path}: the chip vocabulary can't be read ({exc.__class__.__name__})") from exc
    return chips


def style_tags(vocab: dict[str, dict]) -> dict[str, str]:
    """{down chip id: style tag}."""
    return {i: c["style_tag"] for i, c in vocab.items() if c.get("verdict") == "down" and c.get("style_tag")}


def load_log_text(text: str | None) -> list[dict]:
    """The decisions in a log's text ([] for None)."""
    if text is None:
        return []
    try:
        data = _plain(yamlio.load(text))
    except yaml.YAMLError as exc:
        raise DataError(f"{LOG_PATH}: not valid YAML") from exc
    except ValueError as exc:   # an unquoted timestamp YAML can't turn into a date, e.g. month 19
        raise DataError(f"{LOG_PATH}: a value isn't a real date or time ({exc}); quote it or fix it") from exc
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("decisions") or [], list):
        raise DataError(f"{LOG_PATH}: expected a `decisions:` list")
    return [d for d in data.get("decisions") or [] if isinstance(d, dict)]


def load_log(repo: Path) -> list[dict]:
    """The log's decisions, [] when the file isn't there. Raises DataError when it can't be read."""
    path = Path(repo) / LOG_PATH
    return load_log_text(path.read_text(encoding="utf-8") if path.is_file() else None)


def current(decisions: list[dict]) -> list[dict]:
    """Decisions no other decision supersedes, in log order."""
    replaced = {d.get("supersedes") for d in decisions}
    return [d for d in decisions if d.get("id") not in replaced]


def in_room(decisions: list[dict], room: str | None) -> list[dict]:
    return decisions if room is None else [d for d in decisions if d.get("room") == room]


def context(repo: Path, room: str | None = None) -> list[dict]:
    """Current decisions for a room, as compact dicts for the drafter's brief."""
    tags = style_tags(load_vocab())
    out = []
    for d in in_room(current(load_log(repo)), room):
        row = {k: d[k] for k in ("id", "target", "verdict", "chips", "scenario", "option", "room", "date") if k in d}
        if d.get("note"):
            row["note"] = d["note"]
        avoid = sorted({tags[c] for c in d.get("chips", []) if c in tags}) if d.get("verdict") == "down" else []
        if avoid:
            row["avoid_tags"] = avoid
        out.append(row)
    return out


# --------------------------------------------------------------------------- the log's own checks (validate.py)

def _validator() -> Draft202012Validator:
    schemas = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SCHEMA_DIR.glob("*.schema.json"))]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas)
    schema = next(s for s in schemas if s["$id"].endswith("/decision.schema.json"))
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def link_problems(d: dict, vocab: dict[str, dict]) -> list[tuple[str, str]]:
    """(code, one-line message) for a decision or feedback row whose chips don't fit the vocabulary and verdict, or whose
    target doesn't belong to its scenario. One definition for the log's checks and the feedback sync (SPEC §7.2)."""
    out: list[tuple[str, str]] = []
    for chip in d["chips"]:
        if chip not in vocab:
            out.append(("DEC-CHIP", f"unknown chip '{chip}' (not in rules/feedback.yaml)"))
        elif vocab[chip]["verdict"] != d["verdict"]:
            out.append(("DEC-CHIP", f"chip '{chip}' goes with a thumbs {vocab[chip]['verdict']}, not {d['verdict']}"))
    if d["target_kind"] == "scenario" and d["target"] != d["scenario"]:
        out.append(("DEC-TARGET", f"target '{d['target']}' is not the scenario '{d['scenario']}'"))
    if d["target_kind"] == "item" and not d["target"].startswith(d["scenario"] + "/"):
        out.append(("DEC-TARGET", f"item target '{d['target']}' is not under scenario '{d['scenario']}'"))
    return out


def validate_log(root: Path) -> list[tuple[str, str, str, str]]:
    """(severity, code, where, detail) for decisions/log.yaml under `root`; [] when there is no log."""
    path = Path(root) / LOG_PATH
    rel = LOG_PATH.as_posix()
    if not path.is_file():
        return []
    try:
        data = _plain(yamlio.load(path))
    except yaml.YAMLError as exc:
        return [("ERROR", "DEC-YAML", rel, f"not valid YAML ({exc.__class__.__name__})")]
    if isinstance(data, dict) and data.get("decisions") is None and "decisions" in data:
        data["decisions"] = []                      # `decisions:` with nothing under it is an empty log
    problems: list[tuple[str, str, str, str]] = []
    errors = sorted(_validator().iter_errors(data), key=lambda e: list(e.absolute_path))
    for err in errors:
        loc = "/".join(str(p) for p in err.absolute_path) or "(top)"
        problems.append(("ERROR", "DEC-SCHEMA", f"{rel}#{loc}", err.message if len(err.message) <= 160 else err.message[:159] + "…"))
    if errors:
        return problems
    vocab = load_vocab()
    briefs = {p.stem for p in (Path(root) / "scenarios").glob("*.yaml")} if (Path(root) / "scenarios").is_dir() else None
    seen: dict[str, int] = {}
    superseded_by: dict[str, str] = {}
    for i, d in enumerate(data["decisions"]):
        where = f"{rel}#decisions[{i}]"
        if d.get("supersedes") == d["id"]:
            problems.append(("ERROR", "DEC-SUPERSEDES", where, f"'{d['id']}' supersedes itself"))
        if d["id"] in seen:
            problems.append(("ERROR", "DEC-ID-DUP", where, f"id '{d['id']}' is already used by decisions[{seen[d['id']]}]"))
        else:
            seen[d["id"]] = i
        for code, msg in link_problems(d, vocab):
            problems.append(("ERROR", code, where, msg))
        if "supersedes" in d:
            j = seen.get(d["supersedes"])
            if j is None:
                problems.append(("ERROR", "DEC-SUPERSEDES", where, f"supersedes '{d['supersedes']}', which is not an earlier decision in the log"))
            elif data["decisions"][j]["target"] != d["target"]:
                problems.append(("ERROR", "DEC-SUPERSEDES", where, f"supersedes '{d['supersedes']}', which is about another target"))
            if d["supersedes"] in superseded_by and d["supersedes"] != d["id"]:
                problems.append(("ERROR", "DEC-FORK", where, f"'{d['supersedes']}' is already superseded by '{superseded_by[d['supersedes']]}'"))
            superseded_by.setdefault(d["supersedes"], d["id"])
        if briefs is not None and d["scenario"] not in briefs:
            problems.append(("WARN", "DEC-SCENARIO", where, f"scenario '{d['scenario']}' has no brief in scenarios/ on this branch"))
    heads: dict[str, list[str]] = {}
    for d in data["decisions"]:
        if d["id"] not in superseded_by:
            heads.setdefault(d["target"], []).append(d["id"])
    for target, ids in heads.items():
        if len(ids) > 1:
            problems.append(("ERROR", "DEC-CURRENT", rel, f"target '{target}' has {len(ids)} current decisions ({', '.join(ids)}); a later one should supersede the earlier"))
    return problems


# --------------------------------------------------------------------------- the proposal check (GT-07)

def check_proposal(repo: Path, proposal: Any) -> list[str]:
    """One line per problem; [] when the proposal honours the log."""
    if not isinstance(proposal, dict) or not isinstance(proposal.get("options"), list):
        raise DataError("the proposal is not a layout-drafter proposal (no `options` list)")
    log = load_log(repo)
    known = {d.get("id") for d in log}
    room = proposal.get("room")
    if not isinstance(room, str) or not room:
        raise DataError("the proposal has no `room`")
    ctx = context(repo, room)
    ctx_ids = {d["id"] for d in ctx}
    replaced_by = {d.get("supersedes"): d.get("id") for d in log if d.get("supersedes")}
    problems: list[str] = []
    cited = proposal.get("decisions_considered")
    if not isinstance(cited, list):
        problems.append("the proposal has no `decisions_considered` list")
        cited = []
    for dec_id in cited:
        if dec_id not in known:
            problems.append(f"decisions_considered: '{dec_id}' is not in the decision log")
    for d in ctx:
        if d["id"] not in cited:
            problems.append(f"decisions_considered leaves out {d['id']} (thumbs {d['verdict']} on {d['target']})")
    avoid: dict[str, list[str]] = {}
    for d in ctx:
        for tag in d.get("avoid_tags", []):
            avoid.setdefault(tag, []).append(d["id"])
    for opt in proposal["options"]:
        if not isinstance(opt, dict):
            continue
        oid = opt.get("id", "?")
        shaped = opt.get("shaped_by")
        shaped = shaped if isinstance(shaped, list) else []
        for dec_id in shaped:
            if dec_id not in known:
                problems.append(f"option {oid}: shaped_by '{dec_id}' is not in the decision log")
            elif dec_id in replaced_by:
                problems.append(f"option {oid}: shaped_by '{dec_id}' is superseded by {replaced_by[dec_id]}")
            elif dec_id not in ctx_ids:
                problems.append(f"option {oid}: shaped_by '{dec_id}' is not in the current context for the {room} room")
        if ctx and not shaped:
            problems.append(f"option {oid}: shaped_by is empty, but {len(ctx)} decision(s) apply to the {room} room")
        tags = {str(t).strip().lower() for t in opt.get("tags") or []}
        for tag in sorted(tags & avoid.keys()):
            problems.append(f"option {oid}: carries the tag '{tag}', which {', '.join(avoid[tag])} passed on")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The decision log as the layout-drafter sees it (SPEC §7.2).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("context", help="current decisions for a room, as JSON")
    c.add_argument("repo", type=Path)
    c.add_argument("--room")
    p = sub.add_parser("check-proposal", help="check a layout-drafter proposal against the log (GT-07)")
    p.add_argument("repo", type=Path)
    p.add_argument("proposal", type=Path)
    args = ap.parse_args(argv)
    try:
        if not args.repo.is_dir():
            raise DataError(f"{args.repo}: data repo not found")
        if args.cmd == "context":
            print(json.dumps(context(args.repo, args.room), separators=(",", ":")))
            return 0
        try:
            proposal = json.loads(args.proposal.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DataError(f"{args.proposal}: can't read the proposal ({exc.__class__.__name__})") from exc
        problems = check_proposal(args.repo, proposal)
    except DataError as exc:
        print(exc, file=sys.stderr)
        return 2
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
