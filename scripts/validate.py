#!/usr/bin/env python3
"""Validate an Interior Design Studio house model directory.

Checks (SPEC §5, §11):
  * every file against its JSON Schema (schema/)
  * IDs are unique across the house, and every reference resolves
  * every numeric value has provenance: source, date and confidence (GT-06)
  * room geometry: the outline is a simple polygon, walls chain and close (GT-01),
    measured wall lengths agree with geometry, openings and fixtures fit their walls

Output lines follow the rules-engine convention: ``SEVERITY CODE: where: detail``.
Exit status is 1 when any ERROR is found.

Usage:
  python scripts/validate.py MODEL_DIR [--json] [--tolerance 1.0]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ENGINE_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ENGINE_ROOT / "schema"

DEFAULT_TOLERANCE_IN = 1.0  # SPEC §4.4: conflict tolerance
GEOM_EPS_IN = 0.25          # endpoints closer than this count as the same point

# (glob relative to the model root, schema file, kind)
FILE_KINDS: list[tuple[str, str, str]] = [
    ("house.yaml", "house.schema.json", "house"),
    ("floors/*.yaml", "floor.schema.json", "floor"),
    ("rooms/*.yaml", "room.schema.json", "room"),
    ("systems/*.yaml", "system.schema.json", "system"),
    ("evidence/index.yaml", "evidence.schema.json", "evidence"),
    ("measurements/*.yaml", "measurement.schema.json", "measurement"),
]

# Numeric fields that are bookkeeping, not facts about the house.
NON_FACT_KEYS = {"schema_version", "true_north_offset_deg"}


# --------------------------------------------------------------------------- report

@dataclass
class Finding:
    severity: str  # ERROR | WARN | INFO
    code: str
    where: str
    detail: str

    def line(self) -> str:
        return f"{self.severity} {self.code}: {self.where}: {self.detail}"


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def add(self, severity: str, code: str, where: str, detail: str) -> None:
        self.findings.append(Finding(severity, code, where, detail))

    def by(self, severity: str) -> list[Finding]:
        return [f for f in self.findings if f.severity == severity]

    @property
    def errors(self) -> list[Finding]:
        return self.by("ERROR")

    @property
    def warnings(self) -> list[Finding]:
        return self.by("WARN")

    def codes(self, severity: str | None = None) -> set[str]:
        return {f.code for f in self.findings if severity is None or f.severity == severity}


@dataclass
class Doc:
    kind: str
    path: str  # relative to the model root
    data: Any


# --------------------------------------------------------------------------- loading

def _stringify_dates(value: Any) -> Any:
    """YAML turns 2026-12-05 into a date object; the schema expects ISO strings."""
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()[:10]
    if isinstance(value, dict):
        return {k: _stringify_dates(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_stringify_dates(v) for v in value]
    return value


def load_yaml(path: Path) -> Any:
    return _stringify_dates(yaml.safe_load(path.read_text(encoding="utf-8")))


def build_validators() -> dict[str, Draft202012Validator]:
    resources = []
    schemas = {}
    for p in sorted(SCHEMA_DIR.glob("*.schema.json")):
        schema = json.loads(p.read_text(encoding="utf-8"))
        schemas[p.name] = schema
        resources.append((schema["$id"], Resource.from_contents(schema)))
    registry = Registry().with_resources(resources)
    return {
        name: Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
        for name, schema in schemas.items()
    }


def load_model(root: Path, report: Report) -> list[Doc]:
    validators = build_validators()
    docs: list[Doc] = []
    for pattern, schema_name, kind in FILE_KINDS:
        for path in sorted(root.glob(pattern)):
            rel = path.relative_to(root).as_posix()
            try:
                data = load_yaml(path)
            except yaml.YAMLError as exc:
                report.add("ERROR", "VAL-YAML", rel, f"not valid YAML ({exc.__class__.__name__})")
                continue
            errors = sorted(validators[schema_name].iter_errors(data), key=lambda e: list(e.absolute_path))
            for err in errors:
                loc = "/".join(str(p) for p in err.absolute_path) or "(top)"
                report.add("ERROR", "VAL-SCHEMA", f"{rel}#{loc}", _short(err.message))
            docs.append(Doc(kind, rel, data))
    if not any(d.kind == "house" for d in docs):
        report.add("ERROR", "VAL-MISSING", "house.yaml", "no house.yaml at the model root")
    return docs


def _short(message: str, limit: int = 160) -> str:
    return message if len(message) <= limit else message[: limit - 1] + "…"


# --------------------------------------------------------------------------- helpers

def num(value: Any) -> float | None:
    """Plain number, or the v of a measured value. None if absent or not numeric."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict) and isinstance(value.get("v"), (int, float)):
        return float(value["v"])
    return None


def dist(a: list[float], b: list[float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def polygon_area(points: list[list[float]]) -> float:
    s = 0.0
    for i, (x1, y1) in enumerate(points):
        x2, y2 = points[(i + 1) % len(points)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _segments_cross(p1, p2, p3, p4) -> bool:
    """True when segments p1p2 and p3p4 properly intersect (shared endpoints excluded)."""

    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)

    o1, o2, o3, o4 = orient(p1, p2, p3), orient(p1, p2, p4), orient(p3, p4, p1), orient(p3, p4, p2)
    return o1 * o2 < 0 and o3 * o4 < 0


def polygon_is_simple(points: list[list[float]]) -> bool:
    n = len(points)
    edges = [(points[i], points[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue  # neighbours share a vertex
            if _segments_cross(*edges[i], *edges[j]):
                return False
    return True


# --------------------------------------------------------------------------- provenance (GT-06)

def iter_numeric_leaves(node: Any, inherited: dict | None, path: str) -> Iterator[tuple[str, dict | None]]:
    """Yield (path, effective provenance) for every numeric fact in a document.

    Resolution order: the value's own measured block, else the nearest enclosing
    object's ``prov``, else the file's ``prov``.
    """
    if isinstance(node, dict):
        if "v" in node and "src" in node:  # a measured value carries its own provenance
            yield path, {k: node.get(k) for k in ("src", "ref", "date", "conf")}
            return
        here = node.get("prov") if isinstance(node.get("prov"), dict) else inherited
        for key, child in node.items():
            if key in ("prov",) or key in NON_FACT_KEYS:
                continue
            yield from iter_numeric_leaves(child, here, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from iter_numeric_leaves(child, inherited, f"{path}[{i}]")
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield path, inherited


def check_provenance(docs: list[Doc], report: Report) -> int:
    """Every numeric fact must resolve to a provenance with src, date and conf."""
    checked = 0
    for doc in docs:
        if doc.kind in ("measurement", "evidence"):
            continue  # a measurement session is itself the evidence; the index has no facts
        for leaf_path, prov in iter_numeric_leaves(doc.data, None, ""):
            checked += 1
            if not prov or not all(prov.get(k) for k in ("src", "date", "conf")):
                report.add("ERROR", "VAL-PROV", f"{doc.path}#{leaf_path}", "value has no source, date and confidence")
    return checked


def iter_refs(node: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Yield (path, evidence id) for every prov.ref and measured.ref."""
    if isinstance(node, dict):
        if isinstance(node.get("ref"), str) and "src" in node:
            yield path, node["ref"]
        for key, child in node.items():
            yield from iter_refs(child, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from iter_refs(child, f"{path}[{i}]")


# --------------------------------------------------------------------------- semantic checks

def collect_ids(docs: list[Doc], report: Report) -> dict[str, str]:
    """Map id -> where it is defined. Duplicates are reported."""
    seen: dict[str, str] = {}

    def claim(entity_id: Any, where: str) -> None:
        if not isinstance(entity_id, str):
            return
        if entity_id in seen:
            report.add("ERROR", "VAL-ID-DUP", where, f"id '{entity_id}' is already used in {seen[entity_id]}")
        else:
            seen[entity_id] = where

    for doc in docs:
        d = doc.data if isinstance(doc.data, dict) else {}
        if doc.kind == "evidence":
            for i, ev in enumerate(d.get("evidence", []) or []):
                claim(ev.get("id"), f"{doc.path}#evidence[{i}]")
            continue
        claim(d.get("id"), doc.path)
        if doc.kind == "room":
            for coll in ("walls", "openings", "fixtures", "objects"):
                for i, item in enumerate(d.get(coll, []) or []):
                    if isinstance(item, dict):
                        claim(item.get("id"), f"{doc.path}#{coll}[{i}]")
    return seen


def check_references(docs: list[Doc], ids: dict[str, str], report: Report) -> None:
    by_kind: dict[str, set[str]] = {}
    for doc in docs:
        if doc.kind == "evidence":
            by_kind.setdefault("evidence", set()).update(
                ev.get("id") for ev in (doc.data or {}).get("evidence", []) or [] if isinstance(ev, dict)
            )
        elif isinstance(doc.data, dict) and isinstance(doc.data.get("id"), str):
            by_kind.setdefault(doc.kind, set()).add(doc.data["id"])
    floors = by_kind.get("floor", set())
    rooms = by_kind.get("room", set())
    evidence = by_kind.get("evidence", set())

    for doc in docs:
        d = doc.data if isinstance(doc.data, dict) else {}
        for where, ref in iter_refs(d):
            if ref not in evidence:
                report.add("ERROR", "VAL-REF", f"{doc.path}#{where}", f"evidence '{ref}' is not in evidence/index.yaml")
        if doc.kind == "house":
            for f_id in d.get("floors", []) or []:
                if f_id not in floors:
                    report.add("ERROR", "VAL-REF", doc.path, f"floor '{f_id}' has no floors/{f_id}.yaml")
        elif doc.kind == "room":
            if d.get("floor") not in floors:
                report.add("ERROR", "VAL-REF", doc.path, f"floor '{d.get('floor')}' does not exist")
            wall_ids = {w.get("id") for w in d.get("walls", []) or [] if isinstance(w, dict)}
            for coll in ("openings", "fixtures"):
                for i, item in enumerate(d.get(coll, []) or []):
                    if isinstance(item, dict) and "wall" in item and item["wall"] not in wall_ids:
                        report.add("ERROR", "VAL-REF", f"{doc.path}#{coll}[{i}]",
                                   f"wall '{item['wall']}' is not a wall of this room")
            for i, op in enumerate(d.get("openings", []) or []):
                if isinstance(op, dict) and "to" in op and op["to"] != "exterior" and op["to"] not in rooms:
                    report.add("ERROR", "VAL-REF", f"{doc.path}#openings[{i}]", f"room '{op['to']}' does not exist")
        elif doc.kind == "system":
            if "room" in d and d["room"] not in rooms:
                report.add("ERROR", "VAL-REF", doc.path, f"room '{d['room']}' does not exist")
        elif doc.kind == "measurement":
            if d.get("evidence") not in evidence:
                report.add("ERROR", "VAL-REF", doc.path, f"evidence '{d.get('evidence')}' is not in evidence/index.yaml")
            for i, chk in enumerate(d.get("checks", []) or []):
                target = chk.get("target", "") if isinstance(chk, dict) else ""
                entity = target.split(".")[0].split(":")[0]
                if entity and entity not in ids:
                    report.add("ERROR", "VAL-REF", f"{doc.path}#checks[{i}]", f"target '{target}' names unknown id '{entity}'")


def check_room_geometry(doc: Doc, tolerance: float, report: Report) -> dict[str, Any]:
    d = doc.data
    out: dict[str, Any] = {"id": d.get("id")}
    poly = d.get("polygon") or []
    if len(poly) < 3 or not all(isinstance(p, list) and len(p) == 2 for p in poly):
        return out  # schema already reported it
    area = polygon_area(poly)
    out["area_sqft"] = round(area / 144.0, 1)
    if area <= 0:
        report.add("ERROR", "VAL-POLY", doc.path, "room outline has zero area")
    if not polygon_is_simple(poly):
        report.add("ERROR", "VAL-POLY", doc.path, "room outline crosses itself")

    walls = [w for w in d.get("walls", []) or [] if isinstance(w, dict)]
    wall_len: dict[str, float] = {}
    if walls:
        # GT-01: walls chain end to start and close the loop
        for i, w in enumerate(walls):
            nxt = walls[(i + 1) % len(walls)]
            if dist(w["to"], nxt["from"]) > GEOM_EPS_IN:
                report.add("ERROR", "VAL-CLOSE", f"{doc.path}#walls[{i}]",
                           f"wall '{w['id']}' ends at {w['to']} but '{nxt['id']}' starts at {nxt['from']}")
        for i, w in enumerate(walls):
            for end in ("from", "to"):
                if min(dist(w[end], p) for p in poly) > GEOM_EPS_IN:
                    report.add("ERROR", "VAL-CLOSE", f"{doc.path}#walls[{i}]",
                               f"wall '{w['id']}' {end} point {w[end]} is not a corner of the room outline")
            geom = dist(w["from"], w["to"])
            wall_len[w["id"]] = geom
            measured = num(w.get("length"))
            if measured is not None and abs(measured - geom) > tolerance:
                report.add("WARN", "VAL-LEN", f"{doc.path}#walls[{i}]",
                           f"wall '{w['id']}' measures {measured:g} in but its geometry is {geom:.2f} in "
                           f"(off by {abs(measured - geom):.2f} in, tolerance ±{tolerance:g})")
        if len(walls) != len(poly):
            report.add("WARN", "VAL-CLOSE", doc.path,
                       f"{len(walls)} walls for a {len(poly)}-corner outline; every edge should have a wall")

    ceiling = num(d.get("ceiling_height"))
    for i, op in enumerate(d.get("openings", []) or []):
        if not isinstance(op, dict) or op.get("wall") not in wall_len:
            continue
        L = wall_len[op["wall"]]
        off, width = num(op.get("offset")) or 0.0, num(op.get("width")) or 0.0
        if off + width > L + GEOM_EPS_IN:
            report.add("ERROR", "VAL-OPEN", f"{doc.path}#openings[{i}]",
                       f"'{op['id']}' runs to {off + width:g} in but wall '{op['wall']}' is {L:.2f} in long")
        sill, head = num(op.get("sill")), num(op.get("head"))
        if sill is not None and head is not None and sill >= head:
            report.add("ERROR", "VAL-OPEN", f"{doc.path}#openings[{i}]", f"'{op['id']}' sill {sill:g} is not below head {head:g}")
        if head is not None and ceiling is not None and head > ceiling + GEOM_EPS_IN:
            report.add("WARN", "VAL-OPEN", f"{doc.path}#openings[{i}]", f"'{op['id']}' head {head:g} is above the ceiling {ceiling:g}")

    for i, fx in enumerate(d.get("fixtures", []) or []):
        if not isinstance(fx, dict) or fx.get("wall") not in wall_len or "offset" not in fx:
            continue
        L = wall_len[fx["wall"]]
        off, width = num(fx.get("offset")) or 0.0, num(fx.get("width")) or 0.0
        if off + width > L + GEOM_EPS_IN:
            report.add("ERROR", "VAL-FIX", f"{doc.path}#fixtures[{i}]",
                       f"'{fx['id']}' runs to {off + width:g} in but wall '{fx['wall']}' is {L:.2f} in long")
    return out


# --------------------------------------------------------------------------- entry points

def validate(root: Path, tolerance: float = DEFAULT_TOLERANCE_IN) -> Report:
    report = Report()
    root = Path(root)
    if not root.is_dir():
        report.add("ERROR", "VAL-MISSING", str(root), "model directory not found")
        return report
    docs = load_model(root, report)
    ids = collect_ids(docs, report)
    check_references(docs, ids, report)
    facts = check_provenance(docs, report)
    rooms = [check_room_geometry(d, tolerance, report) for d in docs if d.kind == "room" and isinstance(d.data, dict)]
    missing_prov = sum(1 for f in report.findings if f.code == "VAL-PROV")
    report.summary = {
        "files": len(docs),
        "ids": len(ids),
        "facts": facts,
        "facts_with_provenance": facts - missing_prov,
        "rooms": rooms,
        "errors": len(report.errors),
        "warnings": len(report.warnings),
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate an Interior Design Studio house model directory.")
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--json", action="store_true", dest="as_json", help="print machine-readable output")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE_IN,
                        help="inches allowed between a measured length and the geometry (default 1.0)")
    args = parser.parse_args(argv)

    report = validate(args.model_dir, args.tolerance)
    if args.as_json:
        print(json.dumps({"findings": [asdict(f) for f in report.findings], "summary": report.summary}, indent=2))
    else:
        for f in report.findings:
            print(f.line())
        s = report.summary
        rooms = ", ".join(f"{r['id']} {r.get('area_sqft', '?')} sq ft" for r in s.get("rooms", []))
        print(f"\n{s.get('files', 0)} files · {s.get('ids', 0)} ids · {s.get('facts_with_provenance', 0)} facts with provenance"
              f" · rooms: {rooms or 'none'}")
        print(f"{s.get('errors', 0)} errors · {s.get('warnings', 0)} warnings")
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
