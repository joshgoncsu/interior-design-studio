#!/usr/bin/env python3
"""Scan review (CAP-52, SPEC §6.2): check an imported room against normal building practice.

A RoomPlan-based scan can square every wall and fits cabinet and appliance boxes on its
own, so a room can look tidy and still be wrong, or look crooked when the house is fine.
This script looks for the signs and turns each one into a request the owner can answer:

  SCAN-01  Corners square?   If every wall in the room sits exactly on the house axes, the
           scanner squared them and can't tell; each corner where both walls carry built-ins
           gets a 3-4-5 tape check. (Measuring real corner angles from a mesh scan comes with
           the mesh checks, SCAN-01 proper and SCAN-06.)
  SCAN-02  Built-ins parallel to their wall (within 0.5°).
  SCAN-03  Built-ins against their wall: base cabinets, ranges and dishwashers within 1 in,
           refrigerators within 2 in (vent gap), wall cabinets within 0.5 in.
  SCAN-04  Sizes in the normal range for their kind (counter and bar heights, depths,
           mount heights, door sizes, ceiling).
  SCAN-05  Labels that fit the house: a window where a fireplace (and its chimney) sits, an
           item running through a wall, a wall that stops short of the ceiling (a soffit?).
  LESSON   An owner correction from decisions/lessons.yaml that a re-import undid
           (SPEC §6.2: corrections survive re-imports). --apply-lessons re-applies it.

With --mesh (a mesh scan of the same space: a .glb path, or its evidence ID), the mesh is lined
up with the room and measured (scan_mesh.py):
  SCAN-01  corner angles from the walls' surfaces; a corner the mesh shows square drops its
           3-4-5 item, one it shows out of square keeps it with the mesh's number;
  SCAN-02  each run of built-ins: is its front parallel to the measured wall?
  SCAN-06  where the two scans disagree by more than ±1 in: walls, run depths, the island top.

What happens to a flag (SPEC §6.2): a single doubtful number becomes a tape item; a wall run
with three or more doubtful built-ins becomes a rescan request for that run; a question about
what something is becomes a fact question for the owner's question card. Nothing in the model
changes, except lessons re-applied with --apply-lessons.

Usage:
  python scripts/scan_review.py MODEL_DIR --room ROOM [--mesh GLB|EVIDENCE_ID] [--format md|json] [--apply-lessons]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import yaml
from shapely.geometry import LineString, Point, Polygon

from capture_checklist import Item, conf_of, footprint, wall_hint, wall_label
from validate import load_yaml, num

# Thresholds (SPEC §6.2 defaults; the owner can change them).
PARALLEL_DEG = 0.5
FLUSH_IN = {"wall-cabinet": 0.5, "hood": 0.5, "microwave": 0.5, "refrigerator": 2.0}
FLUSH_DEFAULT_IN = 1.0
SQUARED_EPS_DEG = 0.01          # every wall this close to the axes: the scanner squared the room
THROUGH_WALL_IN = 2.0           # an item reaching this far past the room outline
SOFFIT_GAP_IN = 6.0             # a wall this much shorter than the ceiling
RUN_RESCAN_ITEMS = 3            # flagged built-ins on one wall that make the run a rescan request
FIREPLACE_REACH_IN = 24.0       # a fireplace this close to a wall sits on it
LESSON_TOL_IN = 6.0
AGREE_IN = 1.0                  # SPEC §4.4 tolerance: two scans further apart than this disagree

# Normal ranges by kind (inches). Several ranges = any of them is normal (counter or bar height).
SIZE_NORMS: dict[str, dict[str, list[tuple[float, float]]]] = {
    "base-cabinet": {"height": [(34, 38)], "depth": [(23, 27)]},
    "sink": {"height": [(34, 38)], "depth": [(23, 27)]},
    "island": {"height": [(34.5, 37), (40, 43)], "depth": [(24, 60)]},
    "peninsula": {"height": [(34.5, 37), (40, 43)]},
    "wall-cabinet": {"depth": [(11, 15)], "mount_height": [(50, 60)]},
    "range": {"width": [(19.5, 36.5)], "height": [(34.5, 37.5)]},
    "dishwasher": {"width": [(17.5, 24.5)], "height": [(32.5, 38)]},   # scan boxes often reach the counter top
    "refrigerator": {"width": [(23, 49)], "height": [(60, 84)]},
}
OVER_FRIDGE = {"mount_height": [(64.0, 84.0)], "depth": [(11.0, 25.0)]}   # hangs higher, often fridge-deep
OPENING_NORMS = {"door": {"width": [(23.5, 36.5), (46, 74)], "height": [(78, 96)]}}
CEILING_NORM = [(90.0, 110.0)]
BUILT_IN = {"base-cabinet", "sink", "dishwasher", "range", "refrigerator", "wall-cabinet", "tall-cabinet",
            "pantry", "wall-oven", "cooktop", "wine-cooler", "freezer", "hood", "microwave"}
NAMES = {"base-cabinet": "base cabinet", "wall-cabinet": "wall cabinet", "refrigerator": "fridge",
         "dishwasher": "dishwasher", "range": "range", "sink": "sink", "island": "island", "peninsula": "peninsula",
         "tall-cabinet": "tall cabinet"}


@dataclass
class Flag:
    severity: str                      # WARN | INFO
    code: str                          # SCAN-01..05, LESSON
    where: str                         # model ID the flag is about
    detail: str
    ask: str                           # tape | rescan | question | apply
    wall: str | None = None            # for grouping built-ins into runs

    def line(self) -> str:
        return f"{self.severity} {self.code}: {self.where}: {self.detail}"


@dataclass
class Review:
    room: str
    flags: list[Flag] = field(default_factory=list)
    tape: list[Item] = field(default_factory=list)
    rescans: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    lessons: list[dict] = field(default_factory=list)      # lessons a re-import undid
    mesh: dict | None = None                                 # what the mesh checks measured

    def codes(self) -> set[str]:
        return {f.code for f in self.flags}


# --------------------------------------------------------------------------- geometry helpers

def wall_angle(w: dict) -> float:
    (ax, ay), (bx, by) = w["from"], w["to"]
    return math.degrees(math.atan2(by - ay, bx - ax))


def off_axis(deg: float) -> float:
    """Signed difference from the nearest multiple of 90°, in (-45, 45]."""
    return (deg + 45.0) % 90.0 - 45.0


def name(fx: dict) -> str:
    return NAMES.get(fx["kind"], fx["kind"].replace("-", " "))


def in_range(v: float, ranges: list[tuple[float, float]]) -> bool:
    return any(lo <= v <= hi for lo, hi in ranges)


def fmt_ranges(ranges: list[tuple[float, float]]) -> str:
    return " or ".join(f"{lo:g}–{hi:g} in" for lo, hi in ranges)


# --------------------------------------------------------------------------- checks

def check_squared(room: dict, fixtures: list[dict], openings: list[dict], rv: Review) -> None:
    walls = room.get("walls", [])
    if not walls or any(abs(off_axis(wall_angle(w))) > SQUARED_EPS_DEG for w in walls):
        return
    with_builtins = {f.get("wall") for f in fixtures if f["kind"] in BUILT_IN and f.get("wall")}
    by_id = {w["id"]: w for w in walls}
    corners = []
    for w in walls:
        for v in walls:
            if w["id"] < v["id"] and {w["id"], v["id"]} <= with_builtins:
                ends = [(p, q) for p in (w["from"], w["to"]) for q in (v["from"], v["to"]) if math.dist(p, q) < 1.0]
                if ends and abs((wall_angle(w) - wall_angle(v)) % 180 - 90) < 1:   # they meet at a right angle
                    corners.append((w["id"], v["id"], ends[0][0]))
    rv.flags.append(Flag("INFO", "SCAN-01", room["id"],
                         "every wall sits exactly on the house axes, so the scanner squared the room and can't show "
                         f"whether a corner is out of square; {len(corners)} corner(s) with built-ins on both walls "
                         "get a 3-4-5 check", "tape" if corners else "none"))
    for a, b, p in corners:
        target = f"{room['id']}:corner-{a.rsplit('-', 1)[-1]}-{b.rsplit('-', 1)[-1]}-diagonal"
        rv.tape.append(Item(
            targets=[target], rules=["SCAN-01"], conf=None, priority=0, minutes=2,
            what=f"Corner check, walls {wall_label(a)}{wall_hint(a, fixtures, openings, by_id)} and {wall_label(b)}",
            where=("On the countertop or backsplash, mark 36 in from the corner along one wall and 48 in along the "
                   "other; measure between the marks. 60 in means square; each ½ in off is about 1°"),
            current={target: None}, entities=[a, b]))


def check_builtins(room: dict, fixtures: list[dict], walls: dict[str, dict], room_poly: Polygon, rv: Review) -> None:
    for fx in fixtures:
        if fx["kind"] not in BUILT_IN or fx.get("wall") not in walls:
            continue
        w = walls[fx["wall"]]
        if "position" in fx:   # placed by the scan; wall + offset items are parallel and flush by construction
            tilt = off_axis((fx.get("rotation") or 0) - wall_angle(w))
            if abs(tilt) > PARALLEL_DEG:
                rv.flags.append(Flag("WARN", "SCAN-02", fx["id"],
                                     f"{name(fx)} sits {abs(tilt):.2f}° off parallel to wall {wall_label(w['id'])}",
                                     "tape", w["id"]))
        shape = footprint(fx, walls, room_poly)
        if shape is None:
            continue
        if not room_poly.buffer(0.5).contains(shape):
            continue        # it runs through a wall: SCAN-05 asks about that instead
        line = LineString([w["from"], w["to"]])
        gap = min(line.distance(Point(c)) for c in list(shape.exterior.coords)[:-1])
        limit = FLUSH_IN.get(fx["kind"], FLUSH_DEFAULT_IN)
        if gap > limit:
            rv.flags.append(Flag("WARN", "SCAN-03", fx["id"],
                                 f"{name(fx)} stands {gap:.1f} in off wall {wall_label(w['id'])} (normal: within "
                                 f"{limit:g} in)", "tape", w["id"]))


def where_is(fx: dict, fixtures: list[dict], openings: list[dict], walls: dict[str, dict]) -> str:
    """Name an item so the owner can find it: its kind, plus its wall when it has one."""
    if fx.get("wall") in walls:
        return f"{name(fx)} on wall {wall_label(fx['wall'])}{wall_hint(fx['wall'], fixtures, openings, walls)}"
    return name(fx)


def check_sizes(room: dict, fixtures: list[dict], walls: dict[str, dict], room_poly: Polygon, rv: Review) -> None:
    openings = room.get("openings", [])
    fridges = [footprint(f, walls, room_poly) for f in fixtures if f["kind"] == "refrigerator"]
    for fx in fixtures:
        norms = dict(SIZE_NORMS.get(fx["kind"], {}))
        if fx["kind"] == "wall-cabinet":
            shape = footprint(fx, walls, room_poly)
            if shape is not None and any(fr is not None and fr.intersection(shape).area > 0.5 * shape.area for fr in fridges):
                norms.update(OVER_FRIDGE)
        for dim, ranges in norms.items():
            v = num(fx.get(dim))
            if v is None or in_range(v, ranges):
                continue
            target = f"{fx['id']}.{dim}"
            rv.flags.append(Flag("INFO", "SCAN-04", fx["id"],
                                 f"{name(fx)} {dim.replace('_', ' ')} {v:.1f} in is outside the usual {fmt_ranges(ranges)}",
                                 "tape"))
            rv.tape.append(Item(
                targets=[target], rules=["SCAN-04"], conf=conf_of(fx.get(dim), fx.get("prov"), room.get("prov")),
                priority=0, minutes=1, current={target: round(v, 2)}, entities=[fx["id"]],
                what=f"{where_is(fx, fixtures, openings, walls)[:1].upper()}{where_is(fx, fixtures, openings, walls)[1:]}: "
                     f"{dim.replace('_', ' ')}",
                where=f"Usual is {fmt_ranges(ranges)}; the scan says {v:.1f} in"))
    for o in room.get("openings", []):
        for dim, ranges in OPENING_NORMS.get(o["kind"], {}).items():
            v = num(o.get(dim))
            if v is not None and not in_range(v, ranges):
                rv.flags.append(Flag("INFO", "SCAN-04", o["id"],
                                     f"{o['kind']} {dim} {v:.1f} in is outside the usual {fmt_ranges(ranges)}", "tape"))
                target = f"{o['id']}.{dim}"
                rv.tape.append(Item(targets=[target], rules=["SCAN-04"], conf=conf_of(o.get(dim), room.get("prov")),
                                    priority=0, minutes=1, current={target: round(v, 2)}, entities=[o["id"]],
                                    what=f"{o['kind'].capitalize()} {dim} on wall {wall_label(o['wall'])}",
                                    where=f"Usual is {fmt_ranges(ranges)}; the scan says {v:.1f} in"))
    ceil = num(room.get("ceiling_height"))
    if ceil is not None and not in_range(ceil, CEILING_NORM):
        rv.flags.append(Flag("INFO", "SCAN-04", room["id"], f"ceiling {ceil:.1f} in is outside the usual "
                             f"{fmt_ranges(CEILING_NORM)}", "tape"))


def check_labels(room: dict, fixtures: list[dict], walls: dict[str, dict], room_poly: Polygon,
                 openings: list[dict], rv: Review) -> None:
    shapes = {f["id"]: footprint(f, walls, room_poly) for f in fixtures}
    fireplaces = [f for f in fixtures if f["kind"] == "fireplace" and shapes.get(f["id"]) is not None]
    for o in openings:
        if o["kind"] != "window" or o["wall"] not in walls:
            continue
        w = walls[o["wall"]]
        (ax, ay), (bx, by) = w["from"], w["to"]
        L = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / L, (by - ay) / L
        lo, hi = num(o["offset"]) or 0.0, (num(o["offset"]) or 0.0) + (num(o["width"]) or 0.0)
        for fp in fireplaces:
            shape = shapes[fp["id"]]
            if LineString([w["from"], w["to"]]).distance(shape) > FIREPLACE_REACH_IN:
                continue
            along = [(x - ax) * ux + (y - ay) * uy for x, y in shape.exterior.coords]
            if min(along) < hi and max(along) > lo:
                width = num(o["width"]) or 0
                rv.flags.append(Flag("WARN", "SCAN-05", o["id"],
                                     f"a {width:.0f} in window on wall {wall_label(w['id'])} sits over the fireplace, "
                                     "where a chimney or flue usually runs", "question"))
                rv.questions.append({
                    "question": (f"The scan found a {width:.0f}-in-wide window directly above the fireplace "
                                 f"(about {num(o.get('sill')) or 0:.0f} to {num(o.get('head')) or 0:.0f} in off the floor). "
                                 "What's actually there?"),
                    "header": "Fireplace", "multiSelect": False, "fact": True, "about": o["id"],
                    "options": [{"label": "A real window"}, {"label": "A TV"}, {"label": "Mirror or art"},
                                {"label": "Nothing"}]})
    for fx in fixtures:
        shape = shapes.get(fx["id"])
        if shape is None:
            continue
        outside = shape.difference(room_poly)
        reach = max((room_poly.exterior.distance(Point(c)) for c in outside.exterior.coords), default=0.0) \
            if not outside.is_empty and outside.geom_type == "Polygon" else 0.0
        if reach > THROUGH_WALL_IN:
            rv.flags.append(Flag("INFO", "SCAN-05", fx["id"],
                                 f"{name(fx)} reaches {reach:.1f} in past the room's outline", "question"))
            q = {"question": (f"The scan's {name(fx)} runs about {reach:.0f} in past its wall. "
                              f"Does the wall bump out there (for example a chimney or alcove)?"),
                 "header": "Bump-out", "multiSelect": False, "fact": True, "about": fx["id"],
                 "options": [{"label": "Yes, it bumps out", "description": "The model will follow the bump-out"},
                             {"label": "No, the wall is flat", "description": "The scan's box is too deep; I'll trim it"},
                             {"label": "Not sure"}]}
            rv.questions.append(q)
    ceil = num(room.get("ceiling_height"))
    for w in walls.values():
        h = num(w.get("height"))
        if ceil and h and ceil - h > SOFFIT_GAP_IN:
            rv.flags.append(Flag("INFO", "SCAN-05", w["id"],
                                 f"wall {wall_label(w['id'])} is {h:.1f} in tall under a {ceil:.1f} in ceiling", "question"))
            rv.questions.append({
                "question": (f"The scan has wall {wall_label(w['id'])}{wall_hint(w['id'], fixtures, openings, walls)} "
                             f"stopping at {h:.0f} in, below the {ceil:.0f}-in ceiling. What's above it?"),
                "header": "Soffit", "multiSelect": False, "fact": True, "about": w["id"],
                "options": [{"label": "A soffit (boxed-in bulkhead)"}, {"label": "Open to the ceiling"}]})


def group_runs(room: dict, fixtures: list[dict], openings: list[dict], walls: dict[str, dict], rv: Review) -> None:
    """SCAN-02/03 flags per wall: three or more doubtful built-ins = rescan the run; fewer = tape items."""
    by_wall: dict[str, list[Flag]] = {}
    for f in rv.flags:
        if f.code in ("SCAN-02", "SCAN-03") and f.wall:
            by_wall.setdefault(f.wall, []).append(f)
    by_id = {fx["id"]: fx for fx in fixtures}
    for wid, flags in by_wall.items():
        items = sorted({f.where for f in flags})
        label = f"wall {wall_label(wid)}{wall_hint(wid, fixtures, openings, walls)}"
        if len(items) >= RUN_RESCAN_ITEMS:
            for f in flags:
                f.ask = "rescan"
            rv.rescans.append({
                "wall": wid, "items": items,
                "why": f"{len(items)} built-ins along it come out tilted or set off the wall in the scan ("
                       + ", ".join(sorted({name(by_id[i]) for i in items})) + ")",
                "how": (f"Rescan along {label} slowly, phone about 3 ft from the cabinets; pause a few seconds at each "
                        "corner, then sweep once low (door faces, toe kicks) and once high (wall cabinets to the ceiling)")})
            continue
        for iid in items:
            fx = by_id[iid]
            target = f"{iid}.wall_to_face"
            rv.tape.append(Item(
                targets=[target], rules=sorted({f.code for f in flags if f.where == iid}), conf="M", priority=0,
                minutes=1.5, current={}, entities=[iid, wid],
                what=f"{name(fx).capitalize()} on wall {wall_label(wid)}: wall to front face",
                where="Measure from the wall to the front of the doors at the left end and at the right end; "
                      "the two numbers should match within ¼ in if it's square to the wall"))


# --------------------------------------------------------------------------- lessons (owner corrections)

def lesson_matches(lesson: dict, room: dict) -> list[dict]:
    """Openings in the room that a re-import brought back against a logged correction."""
    m = lesson.get("match") or {}
    if m.get("room") != room["id"] or "opening_kind" not in m or "center" not in m:
        return []
    walls = {w["id"]: w for w in room.get("walls", [])}
    tol = float(m.get("tol_in", LESSON_TOL_IN))
    hits = []
    for o in room.get("openings", []):
        w = walls.get(o["wall"])
        if o["kind"] != m["opening_kind"] or w is None:
            continue
        (ax, ay), (bx, by) = w["from"], w["to"]
        L = math.hypot(bx - ax, by - ay)
        mid = (num(o["offset"]) or 0) + (num(o["width"]) or 0) / 2
        center = (ax + (bx - ax) / L * mid, ay + (by - ay) / L * mid)
        if math.dist(center, m["center"]) <= tol and abs((num(o["width"]) or 0) - m["width_in"]) <= tol:
            hits.append(o)
    return hits


def check_lessons(model_dir: Path, room: dict, rv: Review) -> None:
    path = model_dir / "decisions" / "lessons.yaml"
    if not path.exists():
        return
    for lesson in (load_yaml(path) or {}).get("lessons", []):
        if not lesson.get("reapply_after_reimport"):
            continue
        for o in lesson_matches(lesson, room):
            rv.flags.append(Flag("WARN", "LESSON", o["id"],
                                 f"a re-import brought back what lesson {lesson['id']} corrected "
                                 f"({lesson.get('kind', 'correction')}); --apply-lessons removes it again", "apply"))
            rv.lessons.append({"lesson": lesson["id"], "remove_opening": o["id"]})


def apply_lessons(model_dir: Path, room_id: str, rv: Review) -> int:
    """Remove the openings that lessons say aren't there. Returns how many were removed."""
    if not rv.lessons:
        return 0
    path = model_dir / "rooms" / f"{room_id}.yaml"
    text = path.read_text(encoding="utf-8")
    header = "".join(line for line in text.splitlines(keepends=True) if line.startswith("#"))
    room = yaml.safe_load(text)
    gone = {x["remove_opening"] for x in rv.lessons}
    room["openings"] = [o for o in room.get("openings", []) if o["id"] not in gone]
    from import_roomtrace import dump_room   # the importer's YAML layout, so diffs stay small
    path.write_text(dump_room(room, header), encoding="utf-8")
    return len(gone)


# --------------------------------------------------------------------------- mesh checks

def resolve_mesh(model_dir: Path, ref: str) -> Path:
    """A mesh path, or an evidence ID whose `path` points at one (relative to the data repo)."""
    p = Path(ref)
    if p.suffix.lower() == ".glb":
        return p if p.is_absolute() or p.exists() else model_dir / p
    index = model_dir / "evidence" / "index.yaml"
    for ev in (load_yaml(index) or {}).get("evidence", []) if index.exists() else []:
        if ev["id"] == ref and str(ev.get("path", "")).lower().endswith(".glb"):
            return model_dir / ev["path"]
    raise SystemExit(f"--mesh {ref}: not a .glb file or an evidence ID with a .glb path")


def _runs(room: dict, fixtures: list[dict], walls: dict[str, dict], room_poly: Polygon) -> list[tuple]:
    """Built-ins grouped by wall and level, with their extent along the wall and their model front."""
    import scan_mesh as sm
    groups: dict[tuple[str, str], list[dict]] = {}
    for fx in fixtures:
        # refrigerators stand deeper than the cabinets beside them by design, so they'd skew a run's front
        if fx["kind"] not in BUILT_IN or fx["kind"] == "refrigerator" or fx.get("wall") not in walls:
            continue
        shape = footprint(fx, walls, room_poly)
        if shape is None:
            continue
        w = walls[fx["wall"]]
        out = sm.outward_normal(w, room_poly)
        a = w["from"]
        L = math.dist(w["from"], w["to"])
        u = ((w["to"][0] - a[0]) / L, (w["to"][1] - a[1]) / L)
        pts = list(shape.exterior.coords)[:-1]
        along = [(x - a[0]) * u[0] + (y - a[1]) * u[1] for x, y in pts]
        into = [-((x - a[0]) * out[0] + (y - a[1]) * out[1]) for x, y in pts]
        z0 = num(fx.get("mount_height")) or 0.0
        level = "wall-cabinet" if z0 >= 40 else "base"
        groups.setdefault((w["id"], level), []).append(
            {"id": fx["id"], "s0": min(along), "s1": max(along), "z0": z0 if level != "base" else 0.0,
             "z1": z0 + (num(fx.get("height")) or (30 if level != "base" else 36)), "front": max(into)})
    return [(wid, level, items, sm.outward_normal(walls[wid], room_poly)) for (wid, level), items in groups.items()]


def mesh_checks(model_dir: Path, room: dict, mesh_ref: str, rv: Review) -> None:
    import scan_mesh as sm
    path = resolve_mesh(model_dir, mesh_ref)
    mesh = sm.load_mesh(path)
    reg = sm.register(mesh, room)
    rv.mesh = {"file": path.name, "turn_deg": round(reg.turn_deg, 2), "shift_in": [round(v, 1) for v in reg.shift],
               "within_2in": round(reg.share_within_2in, 2), "walls": {}, "runs": [], "tops": {}}
    if not reg.ok:
        rv.flags.append(Flag("INFO", "SCAN-06", room["id"],
                             f"couldn't line the mesh up with the walls (only {reg.share_within_2in:.0%} of its wall "
                             "surfaces within 2 in); mesh checks skipped", "none"))
        return
    m = sm.transformed(mesh, reg.turn_deg, reg.shift)
    walls = {w["id"]: w for w in room.get("walls", [])}
    room_poly = Polygon(room["polygon"])
    fixtures = room.get("fixtures", [])
    openings = room.get("openings", [])
    ceiling = num(room.get("ceiling_height")) or 96.0
    fits = {}
    for w in walls.values():
        if math.dist(w["from"], w["to"]) < 24:
            continue
        f = sm.measure_wall(m, w, sm.outward_normal(w, room_poly), openings, ceiling)
        if f is not None:
            fits[w["id"]] = f
            rv.mesh["walls"][w["id"]] = {"tilt_deg": round(f.tilt, 2), "offset_in": round(f.offset_in, 2),
                                         "reliable": f.reliable}
            if f.reliable and abs(f.offset_in) > AGREE_IN:
                way = "further into the room" if f.offset_in > 0 else "further out"
                rv.flags.append(Flag("INFO", "SCAN-06", w["id"],
                                     f"the mesh has wall {wall_label(w['id'])} {abs(f.offset_in):.1f} in {way} "
                                     "than this scan does", "none"))
    # SCAN-01: corners the mesh can measure settle (or confirm) the 3-4-5 items
    for t in [t for t in rv.tape if t.rules == ["SCAN-01"]]:
        a, b = t.entities
        fa, fb = fits.get(a), fits.get(b)
        if fa and fb and fa.reliable and fb.reliable:
            off = abs(fa.tilt - fb.tilt)
            if off <= PARALLEL_DEG:
                rv.tape.remove(t)
                rv.flags.append(Flag("INFO", "SCAN-01", f"{a}/{b}", f"the mesh shows this corner square within "
                                     f"{off:.2f}°; no 3-4-5 check needed", "none"))
            else:
                t.where += f". The mesh scan says about {off:.1f}° out of square"
                rv.flags.append(Flag("WARN", "SCAN-01", f"{a}/{b}", f"the mesh shows this corner {off:.1f}° out of "
                                     "square; the 3-4-5 check confirms it", "tape"))
        else:
            rv.flags.append(Flag("INFO", "SCAN-01", f"{a}/{b}", "the mesh doesn't show enough of both walls to "
                                 "measure this corner; the 3-4-5 check stays", "tape"))
    # SCAN-02 / SCAN-06 per run of built-ins
    for wid, level, items, out in _runs(room, fixtures, walls, room_poly):
        wf = fits.get(wid)
        run = sm.measure_run(m, walls[wid], out, items, level, wf.offset_in if wf else 0.0)
        if run is None:
            continue
        depth_mesh = run.front_in - (wf.offset_in if wf else 0.0)
        depth_model = float(np.median([i["front"] for i in items]))
        what = f"{'wall-cabinet' if level != 'base' else 'base'} run on wall {wall_label(wid)}"
        entry = {"wall": wid, "level": level, "items": run.items, "depth_mesh_in": round(depth_mesh, 1),
                 "depth_model_in": round(depth_model, 1)}
        if wf and wf.reliable and run.reliable:
            rel = run.tilt - wf.tilt
            entry["tilt_vs_wall_deg"] = round(rel, 2)
            if abs(rel) > PARALLEL_DEG:
                rv.flags.append(Flag("WARN", "SCAN-02", wid, f"the mesh shows the {what} {abs(rel):.1f}° off parallel",
                                     "tape", wid))
            else:
                rv.flags.append(Flag("INFO", "SCAN-02", wid, f"the mesh shows the {what} parallel to the wall "
                                     f"within {abs(rel):.1f}°", "none"))
        if abs(depth_mesh - depth_model) > AGREE_IN:
            rv.flags.append(Flag("INFO", "SCAN-06", wid, f"the scans disagree on the {what}'s depth from the wall: "
                                 f"{depth_model:.1f} in here, {depth_mesh:.1f} in in the mesh", "none"))
        rv.mesh["runs"].append(entry)
        for r in rv.rescans:
            if r["wall"] == wid and set(run.items) & set(r["items"]):
                r["why"] += (f". The mesh scan has the {what} {depth_mesh:.1f} in deep"
                             + (f" and parallel within {abs(entry['tilt_vs_wall_deg']):.1f}°"
                                if "tilt_vs_wall_deg" in entry and abs(entry["tilt_vs_wall_deg"]) <= PARALLEL_DEG else ""))
    # SCAN-06: countertop heights of islands and peninsulas
    for fx in fixtures:
        if fx["kind"] not in ("island", "peninsula"):
            continue
        shape = footprint(fx, walls, room_poly)
        top = sm.measure_top(m, shape, 26, 48) if shape is not None else None
        h = num(fx.get("height"))
        if top is None or h is None:
            continue
        rv.mesh["tops"][fx["id"]] = round(top, 1)
        if abs(top - h) > AGREE_IN:
            rv.flags.append(Flag("INFO", "SCAN-06", fx["id"], f"the scans disagree on the {name(fx)} height: "
                                 f"{h:.1f} in here, {top:.1f} in in the mesh", "tape"))
            for t in rv.tape:
                if f"{fx['id']}.height" in t.targets:
                    t.where += f". The mesh scan says {top:.1f} in"


# --------------------------------------------------------------------------- review

def review(model_dir: Path, room_id: str, mesh: str | None = None) -> Review:
    model_dir = Path(model_dir)
    room = load_yaml(model_dir / "rooms" / f"{room_id}.yaml")
    walls = {w["id"]: w for w in room.get("walls", [])}
    fixtures = room.get("fixtures", [])
    openings = room.get("openings", [])
    room_poly = Polygon(room["polygon"])
    rv = Review(room_id)
    check_lessons(model_dir, room, rv)
    check_squared(room, fixtures, openings, rv)
    check_builtins(room, fixtures, walls, room_poly, rv)
    check_sizes(room, fixtures, walls, room_poly, rv)
    check_labels(room, fixtures, walls, room_poly, [o for o in openings if not any(
        o["id"] == x["remove_opening"] for x in rv.lessons)], rv)
    group_runs(room, fixtures, openings, walls, rv)
    if mesh:
        mesh_checks(model_dir, room, mesh, rv)
    return rv


def to_card(rv: Review) -> dict | None:
    """The fact questions as a question card (SPEC §7.1), at most 4."""
    if not rv.questions:
        return None
    return {"questions": [{k: v for k, v in q.items() if k != "about"} for q in rv.questions[:4]]}


def to_dict(rv: Review) -> dict:
    return {"room": rv.room, "mesh": rv.mesh, "flags": [asdict(f) for f in rv.flags],
            "tape": [{k: v for k, v in asdict(t).items() if k not in ("priority", "tightness")} for t in rv.tape],
            "rescans": rv.rescans, "questions": rv.questions, "lessons": rv.lessons}


def to_markdown(rv: Review) -> str:
    out = [f"Scan review: {rv.room}, {len(rv.flags)} flag(s)"]
    out += [f"- {f.line()}" for f in rv.flags] or ["- nothing to flag"]
    if rv.rescans:
        out.append("\nRescan requests:")
        out += [f"- **Wall {wall_label(r['wall'])}.** {r['how']}. Why: {r['why']}" for r in rv.rescans]
    if rv.tape:
        out.append("\nTape items (added to the capture checklist):")
        out += [f"- **{t.what}.** {t.where}" for t in rv.tape]
    if rv.questions:
        out.append("\nQuestions for the owner's card:")
        out += [f"- {q['question']} ({' / '.join(o['label'] for o in q['options'])})" for q in rv.questions]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check an imported room against normal building practice (CAP-52).")
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--room", required=True)
    ap.add_argument("--mesh", help="a mesh scan of the same space: .glb path or its evidence ID")
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--apply-lessons", action="store_true", help="re-apply owner corrections a re-import undid")
    args = ap.parse_args(argv)
    rv = review(args.model_dir, args.room, args.mesh)
    if args.apply_lessons:
        n = apply_lessons(args.model_dir, args.room, rv)
        print(f"re-applied {n} correction(s) to rooms/{args.room}.yaml", file=sys.stderr)
        rv = review(args.model_dir, args.room, args.mesh)
    print(json.dumps(to_dict(rv), indent=1) if args.format == "json" else to_markdown(rv), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
