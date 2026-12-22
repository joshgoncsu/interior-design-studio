#!/usr/bin/env python3
"""Validate an Interior Design Studio house model directory.

Checks (SPEC §5, §11):
  * every file against its JSON Schema (schema/)
  * IDs are unique across the house, and every reference resolves
  * every numeric value has provenance: source, date and confidence (GT-06)
  * room geometry: the outline is a valid simple shape, every wall runs along an
    outline edge so the walls close the room (GT-01), measured wall lengths agree
    with geometry, and openings and fixtures fit their walls
  * zones (open-plan rooms): each zone is a valid shape inside the room outline,
    zones don't overlap, and items assigned to a zone sit inside it

Semantic checks run only on files that pass their schema, so malformed input is
reported, never crashes the validator.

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
import yamlio
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from shapely.geometry import Point, Polygon
from shapely.validation import explain_validity

import corners as corner_shapes
import decisions

ENGINE_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ENGINE_ROOT / "schema"

DEFAULT_TOLERANCE_IN = 1.0  # SPEC §4.4: conflict tolerance
GEOM_EPS_IN = 0.25          # points closer than this count as the same point

# (glob relative to the model root, schema file, kind)
FILE_KINDS: list[tuple[str, str, str]] = [
    ("house.yaml", "house.schema.json", "house"),
    ("floors/*.yaml", "floor.schema.json", "floor"),
    ("rooms/*.yaml", "room.schema.json", "room"),
    ("systems/*.yaml", "system.schema.json", "system"),
    ("evidence/index.yaml", "evidence.schema.json", "evidence"),
    ("measurements/*.yaml", "measurement.schema.json", "measurement"),
    ("scenarios/*.yaml", "scenario.schema.json", "scenario"),    # briefs (SPEC §8.4): checked, but hold no facts or entities
]

# Numeric fields that are bookkeeping, not facts about the house.
NON_FACT_KEYS = {"schema_version"}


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
    path: str      # relative to the model root
    data: Any
    valid: bool    # passed its schema


@dataclass
class Entity:
    kind: str      # house, floor, room, wall, opening, fixture, object, system, evidence, measurement
    where: str
    data: dict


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
    return _stringify_dates(yamlio.load(path))


def load_schemas() -> dict[str, dict]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(SCHEMA_DIR.glob("*.schema.json"))}


def build_validators() -> dict[str, Draft202012Validator]:
    schemas = load_schemas()
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas.values())
    return {
        name: Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
        for name, schema in schemas.items()
    }


def entity_fields() -> dict[str, set[str]]:
    """Field names each entity kind may carry, read from the schemas (for measurement targets)."""
    s = load_schemas()
    room = s["room.schema.json"]
    return {
        "house": set(s["house.schema.json"]["properties"]),
        "floor": set(s["floor.schema.json"]["properties"]),
        "room": set(room["properties"]),
        "wall": set(room["$defs"]["wall"]["properties"]),
        "opening": set(room["$defs"]["opening"]["properties"]),
        "fixture": set(room["$defs"]["fixture"]["properties"]),
        "object": set(room["$defs"]["object"]["properties"]),
        "zone": set(room["$defs"]["zone"]["properties"]),
        "soffit": set(room["$defs"]["soffit"]["properties"]),
        "system": set(s["system.schema.json"]["properties"]),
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
                msg = _short(err.message)
                if (kind == "scenario" and list(err.absolute_path) == ["base"]
                        and isinstance(err.instance, (int, float)) and not isinstance(err.instance, bool)):
                    msg = "base must be a quoted string (YAML read it as a number)"      # 1234567, or 0123456 read as octal
                report.add("ERROR", "VAL-SCHEMA", f"{rel}#{loc}", msg)
            if errors:
                report.add("INFO", "VAL-SKIP", rel, "reference and geometry checks skipped until its schema errors are fixed")
            docs.append(Doc(kind, rel, data, valid=not errors))
    for path in sorted(root.rglob("*.yml")):
        report.add("WARN", "VAL-UNKNOWN", path.relative_to(root).as_posix(),
                   "'.yml' files are not validated; rename to '.yaml'")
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
    if isinstance(value, dict) and isinstance(value.get("v"), (int, float)) and not isinstance(value["v"], bool):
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


def outline_problem(points: list[list[float]]) -> str | None:
    """Why a room outline is not a valid simple shape, or None if it is."""
    for i, p in enumerate(points):
        if dist(p, points[(i + 1) % len(points)]) < GEOM_EPS_IN:
            return f"corner {i} repeats the next corner"
    poly = Polygon(points)
    if not poly.is_valid:
        return f"outline is not a simple shape ({explain_validity(poly)})"
    if poly.area <= 0:
        return "outline has zero area"
    return None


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
            if key == "prov" or key in NON_FACT_KEYS:
                continue
            yield from iter_numeric_leaves(child, here, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from iter_numeric_leaves(child, inherited, f"{path}[{i}]")
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield path, inherited


def check_provenance(docs: list[Doc], report: Report) -> int:
    """Every numeric fact must resolve to a provenance with src, date and conf. Safe on any input."""
    checked = 0
    for doc in docs:
        if doc.kind in ("measurement", "evidence", "scenario"):
            continue  # a measurement session is itself the evidence; the index has no facts
        for leaf_path, prov in iter_numeric_leaves(doc.data, None, ""):
            checked += 1
            if not isinstance(prov, dict) or not all(prov.get(k) for k in ("src", "date", "conf")):
                report.add("ERROR", "VAL-PROV", f"{doc.path}#{leaf_path}", "value has no source, date and confidence")
    return checked


def iter_refs(node: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Yield (path, evidence id) for every prov.ref and measured.ref."""
    if isinstance(node, dict):
        if isinstance(node.get("ref"), str) and "src" in node:
            yield path, node["ref"]
        for key, child in node.items():
            yield from iter_refs(child, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from iter_refs(child, f"{path}[{i}]")


# --------------------------------------------------------------------------- semantic checks

ROOM_COLLECTIONS = {"zones": "zone", "soffits": "soffit", "walls": "wall", "openings": "opening", "fixtures": "fixture", "objects": "object"}


def collect_ids(docs: list[Doc], report: Report) -> dict[str, Entity]:
    """Map id -> entity. Duplicates are reported. Tolerates malformed documents."""
    seen: dict[str, Entity] = {}

    def claim(item: Any, kind: str, where: str) -> None:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return
        entity_id = item["id"]
        if entity_id in seen:
            report.add("ERROR", "VAL-ID-DUP", where, f"id '{entity_id}' is already used in {seen[entity_id].where}")
        else:
            seen[entity_id] = Entity(kind, where, item)

    for doc in docs:
        d = doc.data if isinstance(doc.data, dict) else {}
        if doc.kind == "evidence":
            items = d.get("evidence")
            for i, ev in enumerate(items if isinstance(items, list) else []):
                claim(ev, "evidence", f"{doc.path}#evidence[{i}]")
            continue
        if doc.kind == "scenario":
            continue  # a brief's id names a branch, not something in the house
        claim(d, doc.kind, doc.path)
        if doc.kind == "room":
            for coll, kind in ROOM_COLLECTIONS.items():
                items = d.get(coll)
                for i, item in enumerate(items if isinstance(items, list) else []):
                    claim(item, kind, f"{doc.path}#{coll}[{i}]")
    return seen


def check_references(docs: list[Doc], ids: dict[str, Entity], report: Report) -> None:
    """Reference checks. Only called with schema-valid documents."""
    of_kind = lambda kind: {i for i, e in ids.items() if e.kind == kind}  # noqa: E731
    floors, rooms, evidence = of_kind("floor"), of_kind("room"), of_kind("evidence")
    fields = entity_fields()

    for doc in docs:
        d = doc.data
        for where, ref in iter_refs(d):
            if ref not in evidence:
                report.add("ERROR", "VAL-REF", f"{doc.path}#{where}", f"evidence '{ref}' is not in evidence/index.yaml")
        if doc.kind == "scenario":
            if d["room"] not in rooms:
                report.add("ERROR", "VAL-REF", doc.path, f"room '{d['room']}' does not exist")
            if Path(doc.path).stem != d["id"]:
                report.add("ERROR", "VAL-REF", doc.path, f"id '{d['id']}' doesn't match the file name")
        elif doc.kind == "house":
            for f_id in d.get("floors", []):
                if f_id not in floors:
                    report.add("ERROR", "VAL-REF", doc.path, f"floor '{f_id}' has no floors/{f_id}.yaml")
        elif doc.kind == "room":
            if d["floor"] not in floors:
                report.add("ERROR", "VAL-REF", doc.path, f"floor '{d['floor']}' does not exist")
            wall_ids = {w["id"] for w in d.get("walls", [])}
            for coll in ("openings", "fixtures"):
                for i, item in enumerate(d.get(coll, [])):
                    if "wall" in item and item["wall"] not in wall_ids:
                        report.add("ERROR", "VAL-REF", f"{doc.path}#{coll}[{i}]",
                                   f"wall '{item['wall']}' is not a wall of this room")
            zone_ids = {z["id"] for z in d.get("zones", [])}
            for coll in ("fixtures", "objects"):
                for i, item in enumerate(d.get(coll, [])):
                    if "zone" in item and item["zone"] not in zone_ids:
                        report.add("ERROR", "VAL-REF", f"{doc.path}#{coll}[{i}]",
                                   f"zone '{item['zone']}' is not a zone of this room")
            for i, op in enumerate(d.get("openings", [])):
                if "to" in op and op["to"] != "exterior" and op["to"] not in rooms:
                    report.add("ERROR", "VAL-REF", f"{doc.path}#openings[{i}]", f"room '{op['to']}' does not exist")
        elif doc.kind == "system":
            if "room" in d and d["room"] not in rooms:
                report.add("ERROR", "VAL-REF", doc.path, f"room '{d['room']}' does not exist")
        elif doc.kind == "measurement":
            if d["evidence"] not in evidence:
                report.add("ERROR", "VAL-REF", doc.path, f"evidence '{d['evidence']}' is not in evidence/index.yaml")
            for i, chk in enumerate(d["checks"]):
                target = chk["target"]
                entity_id, _, field_name = target.partition(".")
                entity_id = entity_id.split(":")[0]
                where = f"{doc.path}#checks[{i}]"
                if target.endswith((".swing", ".door")):
                    report.add("ERROR", "VAL-TARGET", where,
                               f"'{target}' is an answer, not a measurement: record it in the room file "
                               "(the opening's `swing` block or the fixture's `door` block)")
                    continue
                field_name, _, side = field_name.partition(".")
                if field_name in ("corners", "corner_scope"):
                    report.add("ERROR", "VAL-TARGET", where,
                               f"'{target}' is a shape, not a measurement: record corners in the room file's fixture `corners` block")
                elif field_name == "overhang" and not side:
                    report.add("ERROR", "VAL-TARGET", where,
                               f"'{target}' is four lengths, not one measurement: name the side, "
                               f"'{entity_id}.overhang.<n|e|s|w>'")
                elif entity_id not in ids:
                    report.add("ERROR", "VAL-REF", where, f"target '{target}' names unknown id '{entity_id}'")
                elif field_name and field_name not in fields.get(ids[entity_id].kind, set()):
                    report.add("ERROR", "VAL-REF", where,
                               f"target '{target}': a {ids[entity_id].kind} has no field '{field_name}'")
                elif side and (ids[entity_id].kind != "fixture" or field_name != "overhang"):
                    report.add("ERROR", "VAL-REF", where,
                               f"target '{target}': only a fixture's overhang takes a side ('<fixture-id>.overhang.<n|e|s|w>')")


def check_room_geometry(doc: Doc, tolerance: float, report: Report) -> dict[str, Any]:
    """Geometry checks for one schema-valid room."""
    d = doc.data
    out: dict[str, Any] = {"id": d["id"]}
    poly = d["polygon"]
    out["area_sqft"] = round(polygon_area(poly) / 144.0, 1)
    problem = outline_problem(poly)
    if problem:
        report.add("ERROR", "VAL-POLY", doc.path, problem)

    # GT-01: each wall runs along exactly one outline edge (either direction), so the walls
    # close the room regardless of the order they are listed in.
    n = len(poly)
    edges = [(poly[i], poly[(i + 1) % n]) for i in range(n)]
    covered: dict[int, list[str]] = {}
    wall_len: dict[str, float] = {}
    walls = d.get("walls", [])
    for i, w in enumerate(walls):
        wall_len[w["id"]] = dist(w["from"], w["to"])
        match = next((k for k, (a, b) in enumerate(edges)
                      if (dist(w["from"], a) <= GEOM_EPS_IN and dist(w["to"], b) <= GEOM_EPS_IN)
                      or (dist(w["from"], b) <= GEOM_EPS_IN and dist(w["to"], a) <= GEOM_EPS_IN)), None)
        if match is None:
            report.add("ERROR", "VAL-CLOSE", f"{doc.path}#walls[{i}]",
                       f"wall '{w['id']}' ({w['from']} to {w['to']}) does not run along an edge of the room outline")
        else:
            covered.setdefault(match, []).append(w["id"])
        measured = num(w.get("length"))
        if measured is not None and abs(measured - wall_len[w["id"]]) > tolerance:
            geom = wall_len[w["id"]]
            report.add("WARN", "VAL-LEN", f"{doc.path}#walls[{i}]",
                       f"wall '{w['id']}' measures {measured:g} in but its geometry is {geom:.2f} in "
                       f"(off by {abs(measured - geom):.2f} in, tolerance ±{tolerance:g})")
    if walls:
        for k, wall_ids in covered.items():
            if len(wall_ids) > 1:
                report.add("ERROR", "VAL-CLOSE", doc.path,
                           f"walls {', '.join(wall_ids)} all sit on the same outline edge {edges[k][0]} to {edges[k][1]}")
        missing = [k for k in range(n) if k not in covered]
        if missing:
            report.add("WARN", "VAL-CLOSE", doc.path,
                       f"{len(missing)} outline edge(s) have no wall, starting at corner(s) "
                       + ", ".join(str(edges[k][0]) for k in missing))

    ceiling = num(d.get("ceiling_height"))
    for i, op in enumerate(d.get("openings", [])):
        if op["wall"] not in wall_len:
            continue
        L = wall_len[op["wall"]]
        off, width = num(op["offset"]) or 0.0, num(op["width"]) or 0.0
        if off + width > L + GEOM_EPS_IN:
            report.add("ERROR", "VAL-OPEN", f"{doc.path}#openings[{i}]",
                       f"'{op['id']}' runs to {off + width:g} in but wall '{op['wall']}' is {L:.2f} in long")
        sill, head = num(op.get("sill")), num(op.get("head"))
        if sill is not None and head is not None and sill >= head:
            report.add("ERROR", "VAL-OPEN", f"{doc.path}#openings[{i}]", f"'{op['id']}' sill {sill:g} is not below head {head:g}")
        if head is not None and ceiling is not None and head > ceiling + GEOM_EPS_IN:
            report.add("WARN", "VAL-OPEN", f"{doc.path}#openings[{i}]", f"'{op['id']}' head {head:g} is above the ceiling {ceiling:g}")

    for i, fx in enumerate(d.get("fixtures", [])):
        for problem_text in corner_shapes.corner_problems(fx) + corner_shapes.scope_problems(fx):
            report.add("ERROR", "VAL-CORNER", f"{doc.path}#fixtures[{i}]", f"'{fx['id']}' corners: {problem_text}")
        if fx.get("corners") and not problem and not corner_shapes.corner_problems(fx):
            for _, line in corner_shapes.standouts(fx, {w["id"]: w for w in walls}, Polygon(poly)):
                report.add("WARN", "VAL-CORNER-OVERHANG", f"{doc.path}#fixtures[{i}]", f"'{fx['id']}': {line}")
        if fx.get("wall") not in wall_len or "offset" not in fx:
            continue
        L = wall_len[fx["wall"]]
        off, width = num(fx["offset"]) or 0.0, num(fx["width"]) or 0.0
        if off + width > L + GEOM_EPS_IN:
            report.add("ERROR", "VAL-FIX", f"{doc.path}#fixtures[{i}]",
                       f"'{fx['id']}' runs to {off + width:g} in but wall '{fx['wall']}' is {L:.2f} in long")

    for i, sf in enumerate(d.get("soffits", [])):
        where = f"{doc.path}#soffits[{i}]"
        shape_problem = outline_problem(sf["polygon"])
        if shape_problem:
            report.add("ERROR", "VAL-SOFFIT", where, f"soffit '{sf['id']}': {shape_problem}")
        elif not problem and not Polygon(sf["polygon"]).within(Polygon(poly).buffer(tolerance)):
            report.add("WARN", "VAL-SOFFIT", where, f"soffit '{sf['id']}' extends outside the room outline")
        bottom = num(sf["bottom"])
        if bottom is not None and ceiling is not None and bottom >= ceiling:
            report.add("ERROR", "VAL-SOFFIT", where, f"soffit '{sf['id']}' underside {bottom:g} is not below the ceiling {ceiling:g}")

    zones = d.get("zones", [])
    if zones:
        out["zones"] = len(zones)
        check_zones(doc, None if problem else Polygon(poly), tolerance, report)
    return out


def item_center(item: dict, walls: dict[str, dict], room_poly: Polygon | None) -> tuple[float, float] | None:
    """Plan center of a fixture or object: its position, or for a wall-mounted fixture the middle of
    its footprint (offset + width/2 along the wall, depth/2 into the room)."""
    if "position" in item:
        return tuple(item["position"])
    wall = walls.get(item.get("wall", ""))
    if wall is None or "offset" not in item or room_poly is None:
        return None
    (ax, ay), (bx, by) = wall["from"], wall["to"]
    L = dist(wall["from"], wall["to"])
    if L <= 0:
        return None
    ux, uy = (bx - ax) / L, (by - ay) / L
    nx, ny = -uy, ux
    if not room_poly.contains(Point(ax + ux * L / 2 + nx, ay + uy * L / 2 + ny)):
        nx, ny = -nx, -ny
    along = (num(item["offset"]) or 0.0) + (num(item.get("width")) or 0.0) / 2
    inward = (num(item.get("depth")) or 0.0) / 2
    return (ax + ux * along + nx * inward, ay + uy * along + ny * inward)


def check_zones(doc: Doc, room_poly: Polygon | None, tolerance: float, report: Report) -> None:
    """Zones: valid shapes, inside the room outline, not overlapping, and members inside them."""
    d = doc.data
    shapes: dict[str, Polygon] = {}
    for i, z in enumerate(d["zones"]):
        where = f"{doc.path}#zones[{i}]"
        problem = outline_problem(z["polygon"])
        if problem:
            report.add("ERROR", "VAL-ZONE", where, f"zone '{z['id']}': {problem}")
            continue
        shape = Polygon(z["polygon"])
        shapes[z["id"]] = shape
        if room_poly is not None and not shape.within(room_poly.buffer(tolerance)):
            outside = shape.difference(room_poly).area
            report.add("WARN", "VAL-ZONE", where,
                       f"zone '{z['id']}' extends {outside:.0f} sq in outside the room outline")
    ids = list(shapes)
    for a_i, a in enumerate(ids):
        for b in ids[a_i + 1:]:
            overlap = shapes[a].intersection(shapes[b])
            # slivers thinner than the tolerance are drawing noise, not an overlap
            if not overlap.is_empty and not overlap.buffer(-tolerance / 2).is_empty:
                report.add("WARN", "VAL-ZONE", doc.path, f"zones '{a}' and '{b}' overlap by {overlap.area:.0f} sq in")
    walls = {w["id"]: w for w in d.get("walls", [])}
    for coll in ("fixtures", "objects"):
        for i, item in enumerate(d.get(coll, [])):
            shape = shapes.get(item.get("zone", ""))
            center = item_center(item, walls, room_poly)
            if shape is None or center is None:
                continue
            if not shape.buffer(tolerance).contains(Point(*center)):
                report.add("WARN", "VAL-ZONE", f"{doc.path}#{coll}[{i}]",
                           f"'{item['id']}' is assigned to zone '{item['zone']}' but its center sits outside it")


# --------------------------------------------------------------------------- entry points

def validate(root: Path, tolerance: float = DEFAULT_TOLERANCE_IN) -> Report:
    report = Report()
    root = Path(root)
    if not root.is_dir():
        report.add("ERROR", "VAL-MISSING", str(root), "model directory not found")
        return report
    docs = load_model(root, report)
    ids = collect_ids(docs, report)
    valid = [d for d in docs if d.valid]
    check_references(valid, ids, report)
    facts = check_provenance(docs, report)
    rooms = [check_room_geometry(d, tolerance, report) for d in valid if d.kind == "room"]
    for severity, code, where, detail in decisions.validate_log(root):    # decisions/log.yaml (SPEC §7.2)
        report.add(severity, code, where, detail)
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


def _tolerance(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("tolerance must be a finite number of inches, 0 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate an Interior Design Studio house model directory.")
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--json", action="store_true", dest="as_json", help="print machine-readable output")
    parser.add_argument("--tolerance", type=_tolerance, default=DEFAULT_TOLERANCE_IN,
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
