#!/usr/bin/env python3
"""Pull feedback into the decision log (SPEC §7.2).

  python scripts/feedback_sync.py DATA_REPO --input ROWS.json [--user owner] [--dry-run]
  python scripts/feedback_sync.py DATA_REPO --add --target T --verdict up|down [--chips a,b] [--note TEXT]
                                  [--scenario S --option O --room R] [--date YYYY-MM-DD] [--user owner] [--dry-run]

`--input` is a JSON list of feedback rows from the viewer page's `feedback` collection (schema/feedback-row.schema.json;
database metadata such as `_id` or `created_at` and a null `note` are dropped before checking); the
orchestrator fetches them with the artifact database tools and saves them to a file, so this script makes no network
calls. A row whose target and `updated` time are already in the log is skipped (running it twice changes nothing).
Every other row is appended to `decisions/log.yaml` as a decision with a fresh id (`dec-<date>-<n>`), `source: viewer`,
and `supersedes` the latest earlier decision on the same target. `--add` records a decision given in chat
(`source: chat`); scenario, option and room come from the target and the log when it already has that scenario.

The file is edited in place: comments and order stay, new decisions go at the end. All or nothing: an unknown chip, a
chip of the wrong direction or a malformed row is one line and exit 2 with nothing written. Prints
`N new, M already logged`. Exit 0 on success.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

import decisions as dec

HEADER = ("# Decision log (SPEC §7.2): thumbs and chips from the viewer and from chat.\n"
          "# Append only. A later decision on the same target `supersedes` the earlier one.\n"
          "decisions:\n")
ORDER = ["id", "target", "target_kind", "verdict", "chips", "note", "user", "date", "updated", "scenario", "option", "room",
         "source", "supersedes"]


def row_validator() -> Draft202012Validator:
    schemas = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(dec.SCHEMA_DIR.glob("*.schema.json"))]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas)
    schema = next(s for s in schemas if s["$id"].endswith("/feedback-row.schema.json"))
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def check_row(row: object, where: str, vocab: dict[str, dict], validator: Draft202012Validator | None = None) -> None:
    """Raise DataError (one line) for a row that isn't a valid, vocabulary-true feedback row."""
    validator = validator or row_validator()
    err = next(iter(sorted(validator.iter_errors(row), key=lambda e: list(e.absolute_path))), None)
    if err is not None:
        loc = "/".join(str(p) for p in err.absolute_path)
        msg = err.message if len(err.message) <= 120 else err.message[:119] + "…"
        raise dec.DataError(f"{where}: {(loc + ': ') if loc else ''}{msg}")
    for chip in row["chips"]:
        if chip not in vocab:
            raise dec.DataError(f"{where}: unknown chip '{chip}' (rules/feedback.yaml)")
        if vocab[chip]["verdict"] != row["verdict"]:
            raise dec.DataError(f"{where}: chip '{chip}' goes with a thumbs {vocab[chip]['verdict']}, not {row['verdict']}")
    if row["target_kind"] == "scenario" and row["target"] != row["scenario"]:
        raise dec.DataError(f"{where}: target '{row['target']}' is not the scenario '{row['scenario']}'")
    if row["target_kind"] == "item" and not row["target"].startswith(row["scenario"] + "/"):
        raise dec.DataError(f"{where}: item target '{row['target']}' is not under scenario '{row['scenario']}'")


ROW_FIELDS = {"target", "target_kind", "verdict", "chips", "note", "scenario", "option", "room", "date", "updated"}
DB_META = {"created_at", "updated_at", "id"}      # what the page's database adds to a document; not row fields


def clean_row(row: object) -> object:
    """A row as the viewer's database export gives it, reduced to the row's own fields: metadata keys go, a null note is absent."""
    if not isinstance(row, dict):
        return row
    out = {k: v for k, v in row.items() if k in ROW_FIELDS or not (k.startswith("_") or k in DB_META)}
    if out.get("note") is None:
        out.pop("note", None)
    return out


def ts(value: object) -> dt.datetime:
    """`updated` as an aware time (naive means UTC): `Z`, an offset, fractional seconds and a YAML datetime all compare alike."""
    if isinstance(value, dt.datetime):
        t = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        m = re.fullmatch(r"(.*T\d\d:\d\d:\d\d)(?:\.(\d+))?(.*)", text)
        if m:                                                # fromisoformat before 3.11 wants 3 or 6 fractional digits
            text = m.group(1) + (("." + m.group(2)[:6].ljust(6, "0")) if m.group(2) else "") + m.group(3)
        t = dt.datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def scalar(value: str) -> str:
    return yaml.safe_dump(value, default_flow_style=True, width=10**6, allow_unicode=True).split("\n...")[0].strip()


def render(d: dict) -> str:
    lines = []
    for key in ORDER:
        if key not in d:
            continue
        v = d[key]
        text = "[" + ", ".join(scalar(c) for c in v) + "]" if key == "chips" else scalar(v)
        lines.append(("  - " if not lines else "    ") + f"{key}: {text}")
    return "\n".join(lines) + "\n"


def next_id(log: list[dict], date: str) -> str:
    used = [int(m.group(1)) for d in log if (m := re.fullmatch(rf"dec-{date}-(\d+)", str(d.get("id"))))]
    return f"dec-{date}-{max(used, default=0) + 1:02d}"


def latest_on(log: list[dict], target: str) -> dict | None:
    return next((d for d in reversed(log) if d.get("target") == target), None)


def plan(log: list[dict], rows: list[dict], user: str) -> tuple[list[dict], int]:
    """(new decisions, rows already logged). Rows go in `updated` order so a chain of changes supersedes in order."""
    working = list(log)
    new: list[dict] = []
    skipped = 0
    for row in sorted(rows, key=lambda r: ts(r["updated"])):
        last = latest_on(working, row["target"])
        when = ts(row["updated"])
        if any(d.get("target") == row["target"] and d.get("updated") and ts(d["updated"]) == when for d in working) or \
                (last and last.get("updated") and ts(last["updated"]) > when):
            skipped += 1                                   # already logged, or older than what is logged
            continue
        d = {"id": next_id(working, row["date"]), "target": row["target"], "target_kind": row["target_kind"],
             "verdict": row["verdict"], "chips": list(row["chips"])}
        if row.get("note"):
            d["note"] = row["note"]
        d.update(user=user, date=row["date"], updated=row["updated"], scenario=row["scenario"], option=row["option"],
                 room=row["room"], source="viewer")
        if last:
            d["supersedes"] = last["id"]
        working.append(d)
        new.append(d)
    return new, skipped


def chat_decision(log: list[dict], args: argparse.Namespace, vocab: dict[str, dict]) -> dict:
    if not args.target or not args.verdict:
        raise dec.DataError("--add needs --target and --verdict")
    scenario = args.scenario or args.target.split("/")[0]
    kin = next((d for d in reversed(log) if d.get("scenario") == scenario), {})
    option, room = args.option or kin.get("option"), args.room or kin.get("room")
    if not option or not room:
        raise dec.DataError(f"--add: scenario '{scenario}' isn't in the log yet, so give --option and --room")
    date = args.date or dt.date.today().isoformat()
    row = {"target": args.target, "target_kind": "item" if "/" in args.target else "scenario", "verdict": args.verdict,
           "chips": [c for c in (args.chips or "").split(",") if c], "scenario": scenario, "option": option, "room": room,
           "date": date, "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if args.note:
        row["note"] = args.note
    check_row(row, "--add", vocab)
    last = latest_on(log, args.target)
    d = {"id": next_id(log, date), "target": row["target"], "target_kind": row["target_kind"], "verdict": row["verdict"],
         "chips": row["chips"]}
    if args.note:
        d["note"] = args.note
    d.update(user=args.user, date=date, updated=row["updated"], scenario=scenario, option=option, room=room, source="chat")
    if last:
        d["supersedes"] = last["id"]
    return d


def write(repo: Path, new: list[dict]) -> None:
    """Append `new` to the log text; restore the file and raise if the result is worse than before."""
    path = repo / dec.LOG_PATH
    before_text = path.read_text(encoding="utf-8") if path.is_file() else None
    errors_before = [p for p in dec.validate_log(repo) if p[0] == "ERROR"]
    text = before_text if before_text is not None else HEADER
    text = re.sub(r"(?m)^decisions:[ \t]*\[\s*\][ \t]*(#.*)?$", r"decisions:", text, count=1)
    if not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "".join(render(d) for d in new), encoding="utf-8")
    try:
        errors_after = [p for p in dec.validate_log(repo) if p[0] == "ERROR"]
        ok = len(dec.load_log(repo)) == len(dec.load_log_text(before_text)) + len(new) and len(errors_after) <= len(errors_before)
    except dec.DataError:
        ok = False
    if not ok:
        if before_text is None:
            path.unlink()
        else:
            path.write_text(before_text, encoding="utf-8")
        raise dec.DataError(f"{dec.LOG_PATH}: the decisions couldn't be added without breaking the log (nothing written)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pull feedback into decisions/log.yaml (SPEC §7.2).")
    ap.add_argument("repo", type=Path)
    ap.add_argument("--input", type=Path, metavar="ROWS.json")
    ap.add_argument("--add", action="store_true", help="record a decision given in chat")
    ap.add_argument("--user", default="owner")
    ap.add_argument("--dry-run", action="store_true")
    for flag in ("target", "verdict", "chips", "note", "scenario", "option", "room", "date"):
        ap.add_argument(f"--{flag}")
    args = ap.parse_args(argv)
    try:
        if not args.repo.is_dir():
            raise dec.DataError(f"{args.repo}: data repo not found")
        if bool(args.input) == args.add:
            raise dec.DataError("give exactly one of --input ROWS.json or --add")
        vocab, log = dec.load_vocab(), dec.load_log(args.repo)
        if args.add:
            new, skipped = [chat_decision(log, args, vocab)], 0
        else:
            try:
                rows = json.loads(args.input.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise dec.DataError(f"{args.input}: can't read the rows ({exc.__class__.__name__})") from exc
            if not isinstance(rows, list):
                raise dec.DataError(f"{args.input}: expected a JSON list of feedback rows")
            rows = [clean_row(r) for r in rows]
            validator = row_validator()
            for i, row in enumerate(rows):
                check_row(row, f"row {i}", vocab, validator)
            new, skipped = plan(log, rows, args.user)
        if new and not args.dry_run:
            write(args.repo, new)
    except dec.DataError as exc:
        print(exc, file=sys.stderr)
        return 2
    ids = f" ({', '.join(d['id'] for d in new)})" if new else ""
    print(f"{len(new)} new, {skipped} already logged{ids}{' [dry run, nothing written]' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
