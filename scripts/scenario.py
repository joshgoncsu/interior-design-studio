#!/usr/bin/env python3
"""Scenarios and the re-check (SPEC §8.4, Phase 3 part 2).

  python scripts/scenario.py apply MODEL_DIR --proposal FILE.json --option ID [--date YYYY-MM-DD] [--dry-run]
  python scripts/scenario.py check MODEL_DIR [--base DIR_OR_GIT_REF] [--room ID ...] [--format text|json]

`apply` writes one option of a layout-drafter proposal into the room file, all or nothing, stamps every planned edit
`src: proposal`, validates, restores the original bytes on any ERROR and ends with the re-check report. It refuses a
git checkout on `main`. It does not write the scenario file (`scenarios/<id>.yaml`); the orchestrator does.

`check` runs the validator and the rules checker on the scenario and on its base and reports what is new, gone and
changed. Findings match on (room, rule, the entities they name, the checker's `target`); identical text pairs first.
Exit 0: the scenario has no ERROR. 1: it has one. 2: a usage or data problem (one line, no traceback).
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
import yamlio
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import best_match
from referencing import Registry, Resource

import check_rules
import validate
from check_rules import LEGEND, SEVERITIES, DataError, has_proposal

ENGINE_ROOT = Path(__file__).resolve().parent.parent
PROPOSAL_SCHEMA = ENGINE_ROOT / "schema" / "agents" / "layout-drafter.output.schema.json"
LISTS = ("fixtures", "objects")
PLAN_LISTS = (*LISTS, "openings")        # where an item can carry `src: proposal`
NUMBER_FIELDS = ("width", "depth", "height", "mount_height", "offset")     # plain or measured lengths in the room schema
GIT_ENV_DROP = ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_PREFIX")


# --------------------------------------------------------------------------- git

def git(cwd: Path, *args: str, binary: bool = False) -> tuple[int, Any]:
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_DROP}
    try:
        p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, env=env)
    except OSError as exc:
        return 127, f"can't run git ({exc.__class__.__name__})"
    return p.returncode, (p.stdout if binary else p.stdout.decode("utf-8", "replace").strip())


def in_work_tree(model: Path) -> bool:
    rc, out = git(model, "rev-parse", "--is-inside-work-tree")
    return rc == 0 and out == "true"


def current_branch(model: Path) -> str | None:
    rc, out = git(model, "symbolic-ref", "--short", "-q", "HEAD")
    return out or None if rc == 0 else None


def resolve_commit(model: Path, ref: str) -> str | None:
    rc, out = git(model, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return out if rc == 0 and out else None


def export_ref(model: Path, commit: str, dest: Path) -> None:
    """Export the tree of `commit` (the part under the model directory) into dest with `git archive`."""
    rc, prefix = git(model, "rev-parse", "--show-prefix")
    tree = f"{commit}:{prefix}" if rc == 0 and prefix else commit
    rc, top = git(model, "rev-parse", "--show-toplevel")        # archive from the top: from a subfolder it narrows the tree again
    rc, data = git(Path(top) if rc == 0 else model, "archive", "--format=tar", tree, binary=True)
    if rc != 0:
        raise DataError(f"can't export {commit[:7]} from git")
    p = subprocess.run(["tar", "-x", "-C", str(dest)], input=data, capture_output=True)
    if p.returncode != 0:
        raise DataError("can't unpack the git export")


def scenario_base(model: Path, branch: str) -> tuple[str, str] | None:
    """(commit, scenario file name) when the branch is scenario/<id>[-<suffix>] and its scenarios/<name>.yaml names a
    `base:` commit. Tries the longest name first, then strips trailing -<suffix> parts one at a time."""
    if not branch.startswith("scenario/"):
        return None
    name = branch[len("scenario/"):]
    while name:
        path = model / "scenarios" / f"{name}.yaml"
        if path.is_file():
            try:
                data = yamlio.load(path.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                raise DataError(f"scenarios/{name}.yaml: can't read it, VAL-YAML: not valid YAML ({exc.__class__.__name__}); fix the brief") from exc
            except (OSError, UnicodeDecodeError) as exc:
                raise DataError(f"scenarios/{name}.yaml: can't read it ({exc.__class__.__name__}); fix the brief") from exc
            base = data.get("base") if isinstance(data, dict) else None
            if base is not None and not isinstance(base, str):     # YAML reads 1234567 as a number and 0123456 as octal
                raise DataError(f"scenarios/{name}.yaml: base must be a quoted string (YAML read it as a number); quote it")
            base = base or ""
            if base and base not in ("null", "~"):
                commit = resolve_commit(model, base)
                if not commit:
                    raise DataError(f"scenarios/{name}.yaml: base commit '{base}' not found in git (write it as a quoted string); pass --base")
                return commit, f"{name}.yaml"
            # no base here: a shorter name may still have one
        if "-" not in name:
            break
        name = name.rsplit("-", 1)[0]
    return None


def resolve_base(model: Path, base: str | None, tmp: Path) -> tuple[Path, str]:
    """The base model as a directory, and a short description of where it came from."""
    if base is not None and Path(base).is_dir():
        return Path(base), f"directory {base}"
    if base is not None:
        if not in_work_tree(model):
            raise DataError(f"--base {base} isn't a folder, and {model} isn't in a git work tree")
        commit = resolve_commit(model, base)
        if not commit:
            raise DataError(f"--base {base}: not a folder or a git ref in {model}")
        how = f"--base {base}"
    else:
        if not in_work_tree(model):
            raise DataError(f"{model} isn't in a git work tree; pass --base <folder or git ref>")
        found = None
        branch = current_branch(model)
        if branch:
            found = scenario_base(model, branch)
        if found:
            commit, how = found[0], "scenario file"
        else:
            rc, out = git(model, "merge-base", "HEAD", "main")
            if rc != 0 or not out:
                raise DataError("no scenario file base and no merge base with main; pass --base <folder or git ref>")
            commit, how = out, "merge base with main"
    dest = tmp / "base"
    dest.mkdir()
    export_ref(model, commit, dest)
    return dest, f"{commit[:7]}, {how}"


# --------------------------------------------------------------------------- snapshots and comparison

@dataclass
class Snapshot:
    results: dict[str, dict]      # room id -> check_rules result
    planned: dict[str, set[str]]  # room id -> ids of the items the model plans (see planned_items)
    rooms: dict[str, dict] = field(default_factory=dict)   # room id -> the room as the model records it


def validation_errors(model: Path, briefs: bool = True) -> list[str]:
    """The model's validation ERRORs, one line each. `briefs=False` leaves out those under scenarios/: a brief can't
    change a finding, and an old invalid one on a fixed base commit must not block the check for good."""
    return [f.line() for f in validate.validate(model).errors if briefs or not f.where.startswith("scenarios/")]


def plain(v: Any, notes: bool = True) -> Any:
    """An item as the geometry and text it records, with provenance left out: `prov` blocks and the stamps on a
    measured value ({v, src, ref, date, conf}, which count as just v). `notes` can be left out too (a notes-only
    change is not a planned edit, SPEC §8.4)."""
    if isinstance(v, dict):
        if "v" in v and "src" in v:
            return plain(v["v"], notes)
        return {k: plain(x, notes) for k, x in v.items() if k != "prov" and (notes or k != "notes")}
    if isinstance(v, list):
        return [plain(x, notes) for x in v]
    return v


def planned_items(room: dict, base_room: dict | None = None) -> dict[str, str]:
    """The one definition of a planned item (SPEC §8.4), as {id: 'added' | 'changed'}: `src: proposal` anywhere inside
    the item (the checker's has_proposal) and, when a base room is given, a real difference from the base's item (notes
    aside). A proposal the scenario inherited from its base and didn't touch is not planned. With no base room every
    proposal counts as added. The viewer's snapshot and `scenario.py check` both use this."""
    base = {it["id"]: it for coll in PLAN_LISTS for it in (base_room or {}).get(coll) or []}
    out: dict[str, str] = {}
    for coll in PLAN_LISTS:
        for it in room.get(coll) or []:
            if not has_proposal(it):
                continue
            if it["id"] not in base:
                out[it["id"]] = "added"
            elif plain(it, notes=False) != plain(base[it["id"]], notes=False):
                out[it["id"]] = "changed"
    return out


def snapshot(model: Path, rooms: list[str] | None = None, against: Snapshot | None = None) -> Snapshot:
    """The checker's results for `model` and which items it plans. `against` is the base's snapshot: only what differs
    from it counts as planned."""
    results = check_rules.run(model, rooms)
    _, room_data = check_rules.load_model(model)
    planned = {rid: set(planned_items(room, (against.rooms.get(rid) if against else None))) for rid, room in room_data.items()}
    return Snapshot({r["room"]: r for r in results}, planned, room_data)


def key_of(room: str, f: dict) -> tuple:
    return (room, f["rule"], tuple(sorted(f["entities"])), f["values"].get("target"))


def sev_order(f: dict) -> tuple:
    return (SEVERITIES.index(f["severity"]), f["rule"], f["detail"])


def pair_up(bl: list[dict], sl: list[dict]) -> tuple[list[tuple[dict, dict]], list[dict], list[dict]]:
    """Pair base and scenario findings: identical text first, then the rest in order. Returns (pairs, base left over,
    scenario left over)."""
    bl, sl = list(bl), list(sl)
    pairs = []
    for s in list(sl):
        match = next((b for b in bl if b["detail"] == s["detail"]), None)
        if match is not None:
            bl.remove(match)
            sl.remove(s)
            pairs.append((match, s))
    for b, s in zip(list(bl), list(sl)):
        bl.remove(b)
        sl.remove(s)
        pairs.append((b, s))
    return pairs, bl, sl


def compare(base: Snapshot, scen: Snapshot, rooms: list[str] | None = None) -> list[dict]:
    out = []
    for rid in rooms or list(scen.results):
        sres = scen.results[rid]
        bres = base.results.get(rid, {"findings": []})
        s_planned, b_planned = scen.planned.get(rid, set()), base.planned.get(rid, set())
        groups: dict[tuple, tuple[list, list]] = {}
        for f in bres["findings"]:
            groups.setdefault(key_of(rid, f), ([], []))[0].append(f)
        for f in sres["findings"]:
            groups.setdefault(key_of(rid, f), ([], []))[1].append(f)

        def mark(f: dict, planned: set[str]) -> dict:
            return {**f, "planned": bool(planned & set(f["entities"]))}
        pairs, left_b, left_s = [], [], []
        for bl, sl in groups.values():
            p, lb, ls = pair_up(bl, sl)
            pairs += p
            left_b += lb
            left_s += ls
        # a `target` can come and go with the tape facing rule: pair what is left by rule and items alone
        loose: dict[tuple, tuple[list, list]] = {}
        for f in left_b:
            loose.setdefault((f["rule"], tuple(sorted(f["entities"]))), ([], []))[0].append(f)
        for f in left_s:
            loose.setdefault((f["rule"], tuple(sorted(f["entities"]))), ([], []))[1].append(f)
        new, gone = [], []
        for bl, sl in loose.values():
            p, lb, ls = pair_up(bl, sl)
            pairs += p
            gone += [mark(b, b_planned) for b in lb]
            new += [mark(s, s_planned) for s in ls]
        changed, same = [], 0
        for b, s in pairs:
            if b["severity"] != s["severity"] or {k: v for k, v in b["values"].items() if k != "target"} != \
                    {k: v for k, v in s["values"].items() if k != "target"}:
                changed.append({"before": mark(b, b_planned), "after": mark(s, s_planned)})
            else:
                same += 1
        new.sort(key=sev_order)
        gone.sort(key=sev_order)
        changed.sort(key=lambda c: sev_order(c["after"]))
        out.append({"room": rid, "new": new, "gone": gone, "changed": changed, "unchanged": same})
    return out


def scenario_errors(scen: Snapshot, rooms: list[str] | None = None) -> int:
    return sum(r["summary"]["errors"] for rid, r in scen.results.items() if not rooms or rid in rooms)


def render_text(diff: list[dict], base_desc: str, errors: int) -> str:
    n = lambda k: sum(len(r[k]) for r in diff)           # noqa: E731
    unchanged = sum(r["unchanged"] for r in diff)
    lines = [f"# re-check against base {base_desc}: {n('new')} new, {n('gone')} gone, {n('changed')} changed, "
             f"{unchanged} unchanged; the scenario has {errors} error(s)"]

    def line(f: dict) -> str:
        return f"{f['severity']} {f['rule']}: {f['detail']}" + (" (planned)" if f["planned"] else "")
    for r in diff:
        if not (r["new"] or r["gone"] or r["changed"]):
            continue
        if len(diff) > 1:
            lines.append(f"# room: {r['room']}")
        if r["new"]:
            lines += ["NEW"] + [line(f) for f in r["new"]]
        if r["gone"]:
            lines += ["GONE"] + [line(f) for f in r["gone"]]
        if r["changed"]:
            lines.append("CHANGED")
            for c in r["changed"]:
                b, a = c["before"], c["after"]
                moved = [f"{k} {b['values'].get(k)} -> {a['values'].get(k)}" for k in sorted(set(b["values"]) | set(a["values"]))
                         if b["values"].get(k) != a["values"].get(k)]
                lines += [f"{b['severity']} {b['rule']}: {b['detail']}",
                          f"  -> {line(a)}" + (f" [{'; '.join(moved)}]" if moved else "")]
    lines.append(f"# {LEGEND}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- check

def cmd_check(args: argparse.Namespace) -> int:
    model = args.model_dir
    if not model.is_dir():
        raise DataError(f"model folder not found: {model}")
    with tempfile.TemporaryDirectory() as t:
        base_dir, desc = resolve_base(model, args.base, Path(t))
        for label, d in (("scenario", model), ("base", base_dir)):
            errs = validation_errors(d, briefs=d is model)
            if errs:
                raise DataError(f"the {label} model has {len(errs)} validation error(s); first: {errs[0]}")
        base = snapshot(base_dir)
        scen = snapshot(model, args.room, against=base)
    diff = compare(base, scen, args.room)
    errors = scenario_errors(scen, args.room)
    if args.format == "json":
        print(json.dumps(diff, indent=2, default=str))
    else:
        print(render_text(diff, desc, errors), end="")
    return 1 if errors else 0


# --------------------------------------------------------------------------- apply

def proposal_validator() -> Draft202012Validator:
    loaded = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ENGINE_ROOT / "schema").rglob("*.schema.json"))]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in loaded)
    return Draft202012Validator(json.loads(PROPOSAL_SCHEMA.read_text(encoding="utf-8")), registry=registry,
                                format_checker=FormatChecker())


def summarise_prov(prov: dict) -> str:
    return " ".join(str(prov[k]) for k in ("src", "ref", "date", "conf") if prov.get(k))


def find_room_file(model: Path, room_id: str) -> tuple[Path, dict]:
    for path in sorted((model / "rooms").glob("*.yaml")):
        try:
            data = yamlio.load(path)
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict) and data.get("id") == room_id:
            return path, data
    raise DataError(f"room '{room_id}' not found in {model / 'rooms'}")


def plan_edits(model: Path, room: dict, option: dict, option_id: str, date: dt.date) -> dict:
    """The edited room (a deep copy), or DataError naming the first thing wrong with the patch."""
    docs = validate.load_model(model, validate.Report())
    return plan_edits_data(room, option["patch"], option_id, date, set(validate.collect_ids(docs, validate.Report())))


def plan_edits_data(room: dict, patch: dict, option_id: str, date: dt.date, ids: set[str] | None = None) -> dict:
    """plan_edits with the house's ids given (none: nothing is taken)."""
    ids = ids or set()
    items = {it["id"]: (coll, it) for coll in LISTS for it in room.get(coll) or []}
    walls = {w["id"] for w in room.get("walls") or []}
    zones = {z["id"] for z in room.get("zones") or []}
    stamp = {"src": "proposal", "date": date, "conf": "L", "note": option_id}

    def need_place(where: str, wall: Any, zone: Any) -> None:
        if wall is not None and wall not in walls:
            raise DataError(f"{where}: wall '{wall}' isn't in room '{room['id']}'")
        if zone is not None and zone not in zones:
            raise DataError(f"{where}: zone '{zone}' isn't in room '{room['id']}'")

    seen: set[str] = set()
    for a in patch.get("add", []):
        if a["id"] in ids or a["id"] in seen:
            raise DataError(f"add: id '{a['id']}' is already used in the house" if a["id"] in ids
                            else f"add: id '{a['id']}' is added twice")
        seen.add(a["id"])
        need_place(f"add {a['id']}", a.get("wall"), a.get("zone"))
    removed: set[str] = set()
    for rid in patch.get("remove", []):
        if rid not in items:
            raise DataError(f"remove: '{rid}' isn't a fixture or object in room '{room['id']}'")
        if rid in removed:
            raise DataError(f"remove: '{rid}' is removed twice")
        removed.add(rid)
    changed: set[str] = set()
    for c in patch.get("change", []):
        cid = c["id"]
        if cid not in items:
            raise DataError(f"change: '{cid}' isn't a fixture or object in room '{room['id']}'")
        if cid in removed:
            raise DataError(f"'{cid}' is both removed and changed")
        if cid in changed:
            raise DataError(f"change: '{cid}' is changed twice")
        changed.add(cid)
        coll = items[cid][0]
        allowed = set(validate.entity_fields()["fixture" if coll == "fixtures" else "object"])
        bad = sorted(set(c["set"]) - allowed)
        if bad:
            raise DataError(f"change {cid}: {article(coll[:-1])} {coll[:-1]} has no field {', '.join(bad)}")
        need_place(f"change {cid}", c["set"].get("wall"), c["set"].get("zone"))

    out = copy.deepcopy(room)
    by_id = {it["id"]: it for coll in LISTS for it in out.get(coll) or []}
    for coll in LISTS:
        if out.get(coll):
            out[coll] = [it for it in out[coll] if it["id"] not in removed]
    for c in patch.get("change", []):
        item = by_id[c["id"]]
        plain = False
        for k, v in c["set"].items():
            if k in NUMBER_FIELDS:
                item[k] = {"v": v, **stamp}
            elif k == "overhang":                     # merged side by side: sides not named keep their values
                item[k] = {**(item.get(k) or {}), **{side: {"v": x, **stamp} for side, x in v.items()}}
            elif k == "corners":                      # merged corner by corner: a named corner is replaced whole
                item[k] = {**(item.get(k) or {}), **{name: {shape: {"v": size, **stamp} for shape, size in c.items()}
                                                     for name, c in v.items()}}
            elif k == "door":                         # merged field by field; a swing depth is a measured value
                door = dict(item.get(k) or {})
                if "type" not in v and not door.get("type"):
                    raise DataError(f"change {c['id']}: a door change on an item with no door needs its type")
                if "swing_depth" in v:
                    door["swing_depth"] = {"v": v["swing_depth"], **stamp}
                if "type" in v:
                    door["type"] = v["type"]
                    plain = True                      # the door type can't carry its own provenance
                item[k] = door
            elif k == "notes":                        # text, not geometry: the item's provenance is left alone
                item[k] = v
            else:
                item[k] = v
                plain = True
        if plain:                       # position, rotation, wall, zone can't carry their own provenance
            old = item.get("prov") or room["prov"]
            item["prov"] = {**stamp, "note": f"{option_id}; was {summarise_prov(old)}"}
    for a in patch.get("add", []):
        item = {k: v for k, v in a.items() if k != "list"}
        item["prov"] = dict(stamp)
        out.setdefault(a["list"], []).append(item)
    return out


def article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


class _Block(dict):
    """A mapping always written in block style (a list item); everything inside it follows _RoomDumper."""


class _RoomDumper(yaml.SafeDumper):
    """Item style of the model files: sequences indented under their key, point lists and mappings of plain values on
    one line."""

    def increase_indent(self, flow: bool = False, indentless: bool = False):
        return super().increase_indent(flow, False)

    def ignore_aliases(self, data: Any) -> bool:      # a date used twice is written twice, never as &id001 / *id001
        return True


def _plain(v: Any) -> bool:
    return not isinstance(v, (dict, list))


def _list(dumper: yaml.SafeDumper, data: list):
    flat = all(_plain(x) or (isinstance(x, list) and all(_plain(y) for y in x)) for x in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True if flat else None)


def _dict(dumper: yaml.SafeDumper, data: dict):
    flat = all(_plain(v) or (isinstance(v, dict) and all(_plain(w) for w in v.values())) for v in data.values()) \
        and len(data) <= 8 and not any(isinstance(v, str) and len(v) > 40 for v in data.values())
    return dumper.represent_mapping("tag:yaml.org,2002:map", data, flow_style=True if flat else None)


_RoomDumper.add_representer(list, _list)
_RoomDumper.add_representer(dict, _dict)
_RoomDumper.add_representer(_Block, lambda d, data: d.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=False))


# --- text-level patching: the room file is edited in place, so a diff shows only the touched items

TOP_KEY = re.compile(r"^[A-Za-z_][\w-]*:")
ITEM_START = re.compile(r"^(\s*)- ")


def _item_lines(item: dict, indent: str, flow: bool) -> list[str]:
    """An item as list-item lines at `indent`: one `- {...}` line (flow, like a sibling written that way) or a block."""
    if flow:
        text = yaml.dump(item, Dumper=_RoomDumper, default_flow_style=True, width=10**6, sort_keys=False, allow_unicode=True)
        return [f"{indent}- {text.strip()}\n"]
    text = yaml.dump([_Block(item)], Dumper=_RoomDumper, width=10**6, sort_keys=False, allow_unicode=True)
    return [indent + ln + "\n" for ln in text.splitlines()]


def _list_layout(lines: list[str], key: str):
    """(key line index, end of its region, [(start, end, id, flow)], item indent) for a top-level list, or None when absent.
    An item runs from its `- ` line to its last line that is neither blank nor a comment: comments and blank lines
    between items stay where they are."""
    start = next((i for i, ln in enumerate(lines) if re.match(rf"^{key}:", ln)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if TOP_KEY.match(lines[i])), len(lines))
    first = next((i for i in range(start + 1, end) if ITEM_START.match(lines[i])), None)
    if first is None:
        return start, end, [], "  "
    indent = ITEM_START.match(lines[first]).group(1)
    starts = [i for i in range(first, end) if (m := ITEM_START.match(lines[i])) and m.group(1) == indent]
    items = []
    for n, st in enumerate(starts):
        stop = starts[n + 1] if n + 1 < len(starts) else end
        while stop - 1 > st and (not lines[stop - 1].strip() or lines[stop - 1].lstrip().startswith("#")):
            stop -= 1
        data = yamlio.load("".join(lines[st:stop]))
        flow = lines[st][len(indent) + 2:].lstrip().startswith("{")
        items.append((st, stop, data[0].get("id") if isinstance(data, list) and isinstance(data[0], dict) else None, flow))
    return start, end, items, indent


def patch_text(text: str, edited: dict, removed: list[str], changed: list[str], added: list[tuple[str, str]]) -> str:
    """The room file's text with the patch applied in place: the removed items' lines deleted, each changed item's lines
    replaced by the item re-written in the style it had, each added item (list, id) appended to the end of its list.
    Everything outside those items, comments and blank lines included, stays byte for byte; a comment inside a changed or
    removed item is not kept. Raises KeyError or ValueError when the text
    doesn't have the shape this expects; the caller checks the result against the data."""
    eol = "\r\n" if "\r\n" in text else "\n"                       # new lines follow the file's own line ending
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += eol

    def nl(new: list[str]) -> list[str]:
        return [ln[:-1] + eol for ln in new]
    by_id = {it["id"]: it for coll in LISTS for it in edited.get(coll) or []}
    for coll in LISTS:                                            # removals, last item first so line numbers hold
        lay = _list_layout(lines, coll)
        if lay is None:
            continue
        key, _, items, _ = lay
        gone = [it for it in items if it[2] in removed]
        for st, stop, _, _ in sorted(gone, key=lambda t: -t[0]):
            del lines[st:stop]
        if gone and len(gone) == len(items):                      # the list is empty now
            lines[key] = re.sub(rf"^({coll}:).*?(\s*#.*)?$", r"\1 []\2", lines[key].rstrip("\r\n")) + eol
    for coll in LISTS:
        lay = _list_layout(lines, coll)
        if lay is None:
            continue
        _, _, items, indent = lay
        for st, stop, iid, flow in sorted(items, key=lambda t: -t[0]):
            if iid in changed:
                lines[st:stop] = nl(_item_lines(by_id[iid], indent, flow))
    for coll, iid in added:
        lay = _list_layout(lines, coll)
        if lay is None:                                           # no such list: it goes at the end of the file
            lines += nl([f"{coll}:\n"] + _item_lines(by_id[iid], "  ", False))
            continue
        key, end, items, indent = lay
        if not items:
            if not re.match(rf"^{coll}:\s*\[\s*\](\s*#.*)?\s*$", lines[key]):
                raise ValueError(f"{coll} isn't empty or a list")
            lines[key] = re.sub(r"\s*\[\s*\]", "", lines[key])
            lines[key + 1:key + 1] = nl(_item_lines(by_id[iid], indent, False))
            continue
        flow = items[-1][3]
        lines[items[-1][1]:items[-1][1]] = nl(_item_lines(by_id[iid], indent, flow))
    return "".join(lines)


def write_atomic(path: Path, data: bytes) -> None:
    """Write next to the file and move it into place, so a crash never leaves a half-written room file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def patched_room_text(path: Path, edited: dict, option_patch: dict) -> str:
    """The edited room file's text, or DataError when it can't be patched in place (the file is left alone)."""
    try:
        text = patch_text(path.read_bytes().decode("utf-8"), edited, list(option_patch.get("remove", [])),
                          [c["id"] for c in option_patch.get("change", [])],
                          [(a["list"], a["id"]) for a in option_patch.get("add", [])])
        if yamlio.load(text) != edited:
            raise ValueError("the patched text doesn't match the edit")
    except (KeyError, ValueError, IndexError, TypeError, yaml.YAMLError):
        raise DataError(f"couldn't patch {path.name} in place") from None
    return text


def _text_only(folder: str, names: list[str]) -> list[str]:
    """copytree ignore: the validator and the checker read only YAML (and JSON); skip .git, scans, photos and other binaries."""
    return [n for n in names if n == ".git" or (not os.path.isdir(os.path.join(folder, n)) and not n.endswith((".yaml", ".yml", ".json")))]


def cmd_apply(args: argparse.Namespace) -> int:
    model = args.model_dir
    if not model.is_dir():
        raise DataError(f"model folder not found: {model}")
    try:
        date = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    except ValueError:
        raise DataError(f"--date must be YYYY-MM-DD, not '{args.date}'") from None
    if not args.dry_run and in_work_tree(model) and current_branch(model) == "main":
        raise DataError("refusing to apply on the main branch; cut a scenario/<id> branch first")
    try:
        proposal = json.loads(args.proposal.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DataError(f"{args.proposal}: can't read it as JSON ({exc.__class__.__name__})") from exc
    err = best_match(proposal_validator().iter_errors(proposal))
    if err is not None:
        where = "/".join(str(p) for p in err.absolute_path) or "top level"
        raise DataError(f"proposal doesn't match its schema at {where}: {validate._short(err.message, 120)}")
    option_ids = [o["id"] for o in proposal["options"]]
    if len(set(option_ids)) != len(option_ids):
        raise DataError("option ids must be unique within a proposal")
    option = next((o for o in proposal["options"] if o["id"] == args.option), None)
    if option is None:
        raise DataError(f"option '{args.option}' isn't in the proposal ({', '.join(option_ids)})")
    errs = validation_errors(model)
    if errs:
        raise DataError(f"the model has {len(errs)} validation error(s) before the edit; first: {errs[0]}")

    with tempfile.TemporaryDirectory() as t:
        work = model
        if args.dry_run:                                # every check, on a copy: the real folder is never written
            work = Path(t) / "model"
            shutil.copytree(model, work, ignore=_text_only)
        path, room = find_room_file(work, proposal["room"])
        edited = plan_edits(work, room, option, option["id"], date)
        base = snapshot(work)
        new_text = patched_room_text(path, edited, option["patch"])
        original = path.read_bytes()
        try:
            write_atomic(path, new_text.encode("utf-8"))
            errs = validation_errors(work)
            if errs:
                raise DataError(f"the edit fails validation ({len(errs)} error(s)), nothing changed; first: {errs[0]}")
            scen = snapshot(work, against=base)
        except BaseException:
            write_atomic(path, original)
            raise
    diff = compare(base, scen, [proposal["room"]])
    print(("dry run: nothing written; " if args.dry_run else f"applied {option['id']} to room {proposal['room']}; ")
          + f"{len(option['patch'].get('add', []))} added, {len(option['patch'].get('remove', []))} removed, "
            f"{len(option['patch'].get('change', []))} changed")
    print(render_text(diff, "before this edit", scenario_errors(scen, [proposal["room"]])), end="")
    return 0


# --------------------------------------------------------------------------- cli

class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        print(f"scenario: {message}", file=sys.stderr)
        sys.exit(2)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="Apply a layout option to a model and re-check it (SPEC §8.4).")
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=_Parser)
    a = sub.add_parser("apply", help="write one option of a proposal into the room file, all or nothing")
    a.add_argument("model_dir", type=Path)
    a.add_argument("--proposal", type=Path, required=True, metavar="JSON")
    a.add_argument("--option", required=True, metavar="ID")
    a.add_argument("--date", metavar="YYYY-MM-DD", help="date stamped on the edits (default: today)")
    a.add_argument("--dry-run", action="store_true", help="run every check, write nothing")
    c = sub.add_parser("check", help="re-check a scenario against its base")
    c.add_argument("model_dir", type=Path)
    c.add_argument("--base", metavar="DIR_OR_REF")
    c.add_argument("--room", nargs="+", action="extend", metavar="ID")
    c.add_argument("--format", choices=("text", "json"), default="text")
    args = ap.parse_args(argv)
    try:
        return cmd_apply(args) if args.cmd == "apply" else cmd_check(args)
    except DataError as exc:
        print(f"scenario: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:        # last net: never a traceback
        print(f"scenario: internal error: {' '.join(f'{exc.__class__.__name__}: {exc}'.split())}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
