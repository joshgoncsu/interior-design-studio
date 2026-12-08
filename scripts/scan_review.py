#!/usr/bin/env python3
"""Scan review (CAP-52, SPEC §6.2): check an imported room against normal building practice.

A RoomPlan-based scan can square every wall and fits cabinet and appliance boxes on its
own, so a room can look tidy and still be wrong, or look crooked when the house is fine.
This script looks for the signs and turns each one into a request the owner can answer.
Thresholds live in rules/scan.yaml.

  SCAN-01  Corners square? If every wall sits exactly on the house axes, the scanner squared
           them and can't tell; each corner with built-ins on both walls gets a 3-4-5 tape check.
  SCAN-02  Built-ins the scan placed sit parallel to their wall.
  SCAN-03  Built-ins sit against their wall.
  SCAN-04  Sizes are in the usual range for their kind.
  SCAN-05  Labels fit the house: a window over a fireplace, an item reaching through a wall,
           a wall that stops short of the ceiling.
  LESSON   An owner correction (data repo decisions/lessons.yaml) that a re-import undid.
           --apply-lessons re-applies the ones that say how (action: remove-opening).

With --mesh (a mesh scan of the same space: a .glb path, or its evidence ID), the mesh is lined
up with the room (using the walls and the built-ins' fronts) and measured (scan_mesh.py). A mesh
that can't be lined up, or whose orientation is ambiguous, is reported and changes nothing.
  SCAN-01  every corner whose two walls the mesh shows clearly: WARN when more than 0.5° out of
           square (a tape item where both walls carry built-ins), INFO when square, which also
           drops its 3-4-5 item; a model that isn't squared is compared with the mesh's angle;
  SCAN-02  each run of built-ins: is its front parallel to the measured wall? (WARN = tape item)
  SCAN-06  where the two scans disagree by more than ±1 in: wall positions, run depths (a tape
           item for the run, when the wall and the run are both measured clearly) and
           countertop heights (a tape item for the height).

What happens to a flag (SPEC §6.2): a single doubtful number becomes a tape item for the
capture checklist; a wall with `rescan_items` or more doubtful built-ins becomes a rescan
request; a question about what something is becomes a fact question for a question card.
Anything already taped is settled and isn't asked again. Nothing in the model changes, except
lessons re-applied with --apply-lessons.

Usage:
  python scripts/scan_review.py MODEL_DIR --room ROOM [--mesh GLB|EVIDENCE_ID] [--format md|json] [--apply-lessons]

Exits 2 with a one-line message when the --mesh file is missing, isn't an uncompressed binary glTF, or has no
triangle lists.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import yaml
from shapely.geometry import LineString, Point, Polygon

from capture_checklist import (BUILT_IN, ITEM_PRIVATE, Item, canonical, compass, conf_of, dedupe_readings,
                               depth_aliases, footprint, measured_targets, wall_hint, wall_label)
from mesh_glb import GlbError
from validate import ENGINE_ROOT, load_yaml, num

RULES = load_yaml(ENGINE_ROOT / "rules" / "scan.yaml")
NAMES = {"base-cabinet": "base cabinet", "wall-cabinet": "wall cabinet", "refrigerator": "fridge",
         "tall-cabinet": "tall cabinet", "wall-oven": "wall oven", "wine-cooler": "wine cooler"}
DIM_WORD = {"height": "height", "depth": "depth", "width": "width", "mount_height": "height off the floor"}
HOW = {"height": "Floor to the top", "depth": "Wall to the front of the doors", "width": "Side to side across the front",
       "mount_height": "Floor to the bottom of the cabinet"}
LEFT_END = "at its own left end (as you face the wall)"
LEFT_END_OTHER = "at its own left end (as you face the wall; the right end is measured separately)"
LESSON_ACTIONS = {"remove-opening"}
AGREE_IN = 1.0                  # SPEC §4.4 tolerance: two scans further apart than this disagree
ORDINAL = {1: "1st", 2: "2nd", 3: "3rd"}
OVER_NAME = {"refrigerator": "fridge", "range": "range", "cooktop": "cooktop"}


@dataclass
class Flag:
    severity: str                      # WARN | INFO
    code: str                          # SCAN-01..06, LESSON
    where: str                         # model ID the flag is about (a wall ID for run flags; a "wall/wall" pair for corners)
    detail: str
    ask: str                           # tape | rescan | question | apply | none
    wall: str | None = None            # for grouping model-check built-ins into runs (mesh flags leave it empty)
    readings: list[str] = field(default_factory=list)   # canonical targets a tape item for this flag asks

    def line(self) -> str:
        return f"{self.severity} {self.code}: {self.where}: {self.detail}"


@dataclass
class Review:
    room: str
    flags: list[Flag] = field(default_factory=list)
    tape: list[Item] = field(default_factory=list)
    rescans: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    lessons: list[dict] = field(default_factory=list)      # removals --apply-lessons will make
    mesh: dict | None = None                                 # what the mesh checks measured
    # `<id>-wall-to-face-left` of a built-in whose depth is off -> the SCAN-04 note ("the scan says 18.0 in there;
    # usual is 11-15 in"); whichever item keeps that reading carries the note
    depth_asks: dict[str, str] = field(default_factory=dict)
    # the same left-end reading -> the `-right` reading of that built-in, so a SCAN-04 depth item that stands alone can
    # say its end is not the one the owner measures at the right end
    depth_ends: dict[str, str] = field(default_factory=dict)
    # (rescan request, the readings of the run's tape item): the request says the checklist asks for a tape measure
    # only when an item still holds one of those readings
    rescan_tape: list[tuple[dict, list[str]]] = field(default_factory=list)

    def codes(self) -> set[str]:
        return {f.code for f in self.flags}


@dataclass
class Ctx:
    model_dir: Path
    room: dict
    walls: dict[str, dict]
    fixtures: list[dict]
    openings: list[dict]
    poly: Polygon
    done: set[str]                     # measurement targets already taped
    answers: dict = field(default_factory=dict)   # (about, check) -> owner's answer (decisions/scan-answers.yaml)
    aliases: dict = field(default_factory=dict)   # `<id>.depth` -> the built-in's `-wall-to-face-left` (see canonical)


# --------------------------------------------------------------------------- helpers

def wall_angle(w: dict) -> float:
    (ax, ay), (bx, by) = w["from"], w["to"]
    return math.degrees(math.atan2(by - ay, bx - ax))


def off_axis(deg: float) -> float:
    """Signed difference from the nearest multiple of 90°, in (-45, 45]."""
    return (deg + 45.0) % 90.0 - 45.0


def name(fx: dict) -> str:
    return NAMES.get(fx["kind"], fx["kind"].replace("-", " "))


def short(room_id: str, item_id: str) -> str:
    return item_id.removeprefix(f"{room_id}-")


def reading(c: Ctx, item_id: str, side: str) -> str:
    """The one name of the wall-to-front-face reading at an end of a built-in (left or right as the owner faces the wall)."""
    return f"{c.room['id']}:{short(c.room['id'], item_id)}-wall-to-face-{side}"


def in_range(v: float, ranges) -> bool:
    return any(lo <= v <= hi for lo, hi in ranges)


def fmt_ranges(ranges) -> str:
    return " or ".join(f"{lo:g}–{hi:g} in" for lo, hi in ranges)


def wall_name(c: Ctx, wid: str) -> str:
    return f"wall {wall_label(wid)}{wall_hint(wid, c.fixtures, c.openings, c.walls)}"


def along_wall(c: Ctx, fx: dict) -> float | None:
    """Where an item's middle sits along its wall, measured from the wall's start."""
    w = c.walls.get(fx.get("wall"))
    if w is None:
        return None
    if "offset" in fx:
        return (num(fx["offset"]) or 0.0) + (num(fx.get("width")) or 0.0) / 2
    if "position" in fx:
        (ax, ay), (bx, by) = w["from"], w["to"]
        L = math.hypot(bx - ax, by - ay)
        return ((fx["position"][0] - ax) * (bx - ax) + (fx["position"][1] - ay) * (by - ay)) / L
    return None


def over_what(c: Ctx, fx: dict) -> str | None:
    """'fridge', 'range' or 'cooktop' when a wall cabinet hangs over one (the biggest overlap wins)."""
    if fx["kind"] != "wall-cabinet":
        return None
    me = footprint(fx, c.walls, c.poly)
    if me is None:
        return None
    best = None
    for other in c.fixtures:
        o = footprint(other, c.walls, c.poly) if other["kind"] in OVER_NAME else None
        if o is not None:
            area = o.intersection(me).area
            if area > 0.5 * me.area and (best is None or area > best[0]):
                best = (area, OVER_NAME[other["kind"]])
    return best[1] if best else None


def single_out(c: Ctx, fx: dict) -> str:
    """Words that tell this item from the same kind on the same wall; empty when it's the only one."""
    peers = [f for f in c.fixtures if f["kind"] == fx["kind"] and f.get("wall") == fx.get("wall")]
    if len(peers) < 2:
        return ""
    over = {f["id"]: over_what(c, f) for f in peers}
    if over[fx["id"]] and list(over.values()).count(over[fx["id"]]) == 1:
        return f"the one over the {over[fx['id']]}"
    w = c.walls[fx["wall"]]
    ordered = sorted(peers, key=lambda f: (along_wall(c, f) if along_wall(c, f) is not None else 0.0, f["id"]))
    n = ordered.index(fx) + 1
    # count from the wall's start; name that end by the wall that meets it, else by compass
    start = w["from"]
    meets = [o for o in c.walls.values() if o["id"] != w["id"] and
             any(math.dist(start, p) < 1 for p in (o["from"], o["to"]))]
    if meets:
        end = f"the corner with wall {wall_label(meets[0]['id'])}"
    else:
        end = f"the {compass(w['from'][0] - w['to'][0], w['from'][1] - w['to'][1])} end"
    width = num(fx.get("width"))
    size = f"the {round(width):g}-in one, " if width else ""
    return f"{size}{ORDINAL.get(n, f'{n}th')} from {end}"


def where_is(c: Ctx, fx: dict, with_wall: bool = True) -> str:
    """Name an item so the owner can find it: its kind, plus its wall when it has one, plus (when the wall
    holds several of the kind) what singles it out: over the fridge/range/cooktop, else width and place in line."""
    if fx.get("wall") not in c.walls:
        return f"the {name(fx)}"
    text = f"{name(fx)} on {wall_name(c, fx['wall'])}" if with_wall else name(fx)
    extra = single_out(c, fx)
    return f"{text}, {extra}" if extra else text


def cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def settled(c: Ctx, target: str, value=None) -> bool:
    """Taped (in a tape session, under either of its names, or a measured value of confidence H in the model)."""
    return canonical(target, c.aliases) in c.done or (isinstance(value, dict) and value.get("conf") == "H")


def outside_reach(shape, poly: Polygon) -> float:
    """How far a footprint reaches past the room's outline (0 when it stays inside)."""
    outside = shape.difference(poly)
    if outside.is_empty:
        return 0.0
    parts = getattr(outside, "geoms", [outside])
    return max((poly.exterior.distance(Point(p)) for g in parts if g.geom_type == "Polygon"
                for p in g.exterior.coords), default=0.0)


# --------------------------------------------------------------------------- checks

def corner_target(c: Ctx, w: dict, v: dict) -> str:
    return f"{c.room['id']}:corner-{short(c.room['id'], w['id'])}-{short(c.room['id'], v['id'])}-diagonal"


def corner_item(c: Ctx, w: dict, v: dict, extra: str = "") -> Item:
    target = corner_target(c, w, v)
    return Item(
        targets=[target], rules=["SCAN-01"], conf=None, priority=0, minutes=2,
        what=f"Corner check where {wall_name(c, w['id'])} meets {wall_name(c, v['id'])}",
        where=("On the countertop or backsplash, mark 36 in from the corner along one wall and 48 in along "
               "the other, then measure between the marks. 60 in means square; each ½ in off is about 1°" + extra),
        current={target: None}, entities=[w["id"], v["id"]])


def meeting_walls(c: Ctx) -> list[tuple[dict, dict]]:
    """Pairs of walls that meet at a corner (ends within 1 in) at roughly a right angle, by ID order."""
    out = []
    for w in c.walls.values():
        for v in c.walls.values():
            if w["id"] < v["id"] and any(math.dist(p, q) < 1.0 for p in (w["from"], w["to"]) for q in (v["from"], v["to"])) \
                    and abs((wall_angle(w) - wall_angle(v)) % 180 - 90) <= 5:
                out.append((w, v))
    return out


def interior_angle(c: Ctx, w: dict, v: dict, tilt_w: float = 0.0, tilt_v: float = 0.0) -> float:
    """The angle inside the room where walls w and v meet, in degrees, measured at their shared end.

    tilt_w / tilt_v turn each wall's direction counter-clockwise (the mesh's tilt of that wall). Works the same
    for a room whose walls run clockwise or counter-clockwise."""
    p, q = min(((p, q) for p in (w["from"], w["to"]) for q in (v["from"], v["to"])), key=lambda pq: math.dist(*pq))
    pt = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
    far = lambda wall, e: wall["to"] if math.dist(wall["from"], e) < math.dist(wall["to"], e) else wall["from"]
    ew = [far(w, p)[0] - pt[0], far(w, p)[1] - pt[1]]
    ev = [far(v, q)[0] - pt[0], far(v, q)[1] - pt[1]]

    def turn(e, deg):
        t = math.radians(deg)
        return [e[0] * math.cos(t) - e[1] * math.sin(t), e[0] * math.sin(t) + e[1] * math.cos(t)]

    def unit(e):
        n = math.hypot(*e)
        return [e[0] / n, e[1] / n]
    mw, mv = unit(ew), unit(ev)
    bis = [mw[0] + mv[0], mw[1] + mv[1]]
    n = math.hypot(*bis)
    inside = n > 1e-9 and c.poly.contains(Point(pt[0] + bis[0] / n * 3, pt[1] + bis[1] / n * 3))
    tw, tv = turn(mw, tilt_w), turn(mv, tilt_v)
    ang = abs(math.degrees(math.atan2(tw[0] * tv[1] - tw[1] * tv[0], tw[0] * tv[0] + tw[1] * tv[1])))
    return ang if inside else 360.0 - ang


def check_squared(c: Ctx, rv: Review) -> None:
    walls = list(c.walls.values())
    if not walls or any(abs(off_axis(wall_angle(w))) > RULES["squared_eps_deg"] for w in walls):
        return
    with_builtins = {f.get("wall") for f in c.fixtures if f["kind"] in BUILT_IN and f.get("wall")}
    open_corners: list[str] = []
    for w, v in meeting_walls(c):
        if not {w["id"], v["id"]} <= with_builtins or abs((wall_angle(w) - wall_angle(v)) % 180 - 90) > 1:
            continue
        if settled(c, corner_target(c, w, v)):
            continue
        open_corners.append(corner_target(c, w, v))
        rv.tape.append(corner_item(c, w, v))
    rv.flags.append(Flag("INFO", "SCAN-01", c.room["id"],
                         "every wall sits exactly on the house axes, so the scanner squared the room and can't show "
                         f"whether a corner is out of square; {len(open_corners)} corner(s) with built-ins on both walls "
                         "still need a 3-4-5 check", "tape" if open_corners else "none", readings=open_corners))


def signed_gap(c: Ctx, w: dict, shape: Polygon) -> float:
    """How far the back of a footprint is from the wall's line, positive toward the room, negative into the wall."""
    (ax, ay), (bx, by) = w["from"], w["to"]
    L = math.hypot(bx - ax, by - ay)
    nx, ny = -(by - ay) / L, (bx - ax) / L
    if not c.poly.contains(Point((ax + bx) / 2 + nx * 2, (ay + by) / 2 + ny * 2)):
        nx, ny = -nx, -ny
    return min((x - ax) * nx + (y - ay) * ny for x, y in list(shape.exterior.coords)[:-1])


def wall_faces(c: Ctx, fx: dict) -> dict[str, float] | None:
    """The scan's wall-to-front-face number at each end of a built-in, as the owner reads it facing the wall: how far
    the front corner at that end stands from the wall's line (the box depth plus the gap to the wall, or minus when
    it reaches into the wall)."""
    w = c.walls.get(fx.get("wall"))
    shape = footprint(fx, c.walls, c.poly) if w is not None else None
    if shape is None:
        return None
    (ax, ay), (bx, by) = w["from"], w["to"]
    L = math.hypot(bx - ax, by - ay)
    nx, ny = -(by - ay) / L, (bx - ax) / L
    if not c.poly.contains(Point((ax + bx) / 2 + nx * 2, (ay + by) / 2 + ny * 2)):
        nx, ny = -nx, -ny
    lx, ly = ny, -nx                    # facing the wall, the left-hand direction
    pts = [((x - ax) * nx + (y - ay) * ny, (x - ax) * lx + (y - ay) * ly) for x, y in list(shape.exterior.coords)[:-1]]
    front = sorted(pts, reverse=True)[:2]       # the two corners farthest from the wall
    return {"left": max(front, key=lambda p: p[1])[0], "right": min(front, key=lambda p: p[1])[0]}


def check_builtins(c: Ctx, rv: Review) -> None:
    rid = c.room["id"]
    for fx in c.fixtures:
        if fx["kind"] not in BUILT_IN or fx.get("wall") not in c.walls:
            continue
        ends = [reading(c, fx["id"], "left"), reading(c, fx["id"], "right")]
        if all(settled(c, t) for t in ends):
            continue        # taped at both ends: the tape answers it
        w = c.walls[fx["wall"]]
        if "position" in fx:   # placed by the scan; wall + offset items are parallel and flush by construction
            tilt = off_axis((fx.get("rotation") or 0) - wall_angle(w))
            if RULES["parallel_deg"] < abs(tilt) <= RULES["deliberate_angle_deg"]:
                rv.flags.append(Flag("WARN", "SCAN-02", fx["id"],
                                     f"{name(fx)} sits {abs(tilt):.2f}° off parallel to wall {wall_label(w['id'])}",
                                     "tape", w["id"], ends))
            elif abs(tilt) > RULES["deliberate_angle_deg"]:
                continue        # set at an angle on purpose (a corner cabinet): nothing to check against this wall
        shape = footprint(fx, c.walls, c.poly)
        if shape is None or outside_reach(shape, c.poly) > RULES["through_wall_in"]:
            continue            # it runs through a wall: SCAN-05 asks about that instead
        gap = signed_gap(c, w, shape)       # + = back is off the wall (into the room), - = reaches into the wall
        limit = RULES["flush_in"].get(fx["kind"], RULES["flush_in"]["default"])
        if gap > limit:
            rv.flags.append(Flag("WARN", "SCAN-03", fx["id"],
                                 f"{name(fx)} stands {gap:.1f} in off wall {wall_label(w['id'])} (usual: within "
                                 f"{limit:g} in)", "tape", w["id"], ends))
        elif gap < -limit:
            rv.flags.append(Flag("WARN", "SCAN-03", fx["id"],
                                 f"{name(fx)} reaches {-gap:.1f} in into wall {wall_label(w['id'])} (usual: flush, "
                                 f"within {limit:g} in)", "tape", w["id"], ends))


def size_item(c: Ctx, target: str, label: str, how: str, v: float, ranges, value, prov, entities) -> Item:
    return Item(targets=[target], rules=["SCAN-04"], conf=conf_of(value, prov, c.room.get("prov")), priority=0,
                minutes=1, current={target: round(v, 2)}, entities=entities, what=label,
                where=f"{how}. The scan says {v:.1f} in; usual is {fmt_ranges(ranges)}")


def check_sizes(c: Ctx, rv: Review) -> None:
    shapes = {f["id"]: footprint(f, c.walls, c.poly) for f in c.fixtures}
    for fx in c.fixtures:
        norms = dict(RULES["sizes"].get(fx["kind"], {}))
        if fx["kind"] == "wall-cabinet" and shapes.get(fx["id"]) is not None:
            me = shapes[fx["id"]]
            for other in c.fixtures:
                o = shapes.get(other["id"])
                if other["kind"] in RULES["over"] and o is not None and o.intersection(me).area > 0.5 * me.area:
                    norms.update(RULES["over"][other["kind"]])
        for dim, ranges in norms.items():
            v = num(fx.get(dim))
            target = f"{fx['id']}.{dim}"
            shown = v
            on_wall = dim == "depth" and fx["kind"] in BUILT_IN and fx.get("wall") in c.walls
            if on_wall:
                # a built-in's depth, wall to the front of its doors, is its wall-to-face reading at the left end
                target = reading(c, fx["id"], "left")
                shown = (wall_faces(c, fx) or {}).get("left", v)
            if v is None or in_range(v, ranges) or settled(c, target, fx.get(dim)):
                continue
            rv.flags.append(Flag("INFO", "SCAN-04", fx["id"], f"{name(fx)} {DIM_WORD[dim]} {v:.1f} in is outside the "
                                 f"usual {fmt_ranges(ranges)}", "tape", readings=[target]))
            how = HOW[dim]
            if fx["kind"] in ("island", "peninsula"):
                how = {"height": "Floor to the top of the countertop",
                       "depth": "Countertop width, front edge to back edge"}.get(dim, how)
            elif on_wall:
                how = f"{HOW[dim]} {LEFT_END}"
            label = cap(where_is(c, fx)) if fx.get("wall") in c.walls else cap(name(fx))
            rv.tape.append(size_item(c, target, f"{label}: {DIM_WORD[dim]}", how, shown, ranges,
                                     fx.get(dim), fx.get("prov"), [fx["id"]]))
            if on_wall:
                rv.depth_ends[target] = reading(c, fx["id"], "right")
                rv.depth_asks[target] = f"the scan says {shown:.1f} in there; usual is {fmt_ranges(ranges)}"
    for o in c.openings:
        for dim, ranges in RULES["openings"].get(o["kind"], {}).items():
            v = num(o.get(dim))
            target = f"{o['id']}.{dim}"
            if v is None or in_range(v, ranges) or settled(c, target, o.get(dim)):
                continue
            rv.flags.append(Flag("INFO", "SCAN-04", o["id"], f"{o['kind']} {dim} {v:.1f} in is outside the usual "
                                 f"{fmt_ranges(ranges)}", "tape", readings=[target]))
            how = "Clear width inside the frame, jamb to jamb" if dim == "width" else "Floor to the underside of the head jamb"
            rv.tape.append(size_item(c, target, f"{cap(o['kind'])} on {wall_name(c, o['wall'])}: {dim}", how, v, ranges,
                                     o.get(dim), o.get("prov"), [o["id"]]))
    ceil = num(c.room.get("ceiling_height"))
    target = f"{c.room['id']}.ceiling_height"
    if ceil is not None and not in_range(ceil, RULES["ceiling"]) and not settled(c, target, c.room.get("ceiling_height")):
        rv.flags.append(Flag("INFO", "SCAN-04", c.room["id"], f"ceiling {ceil:.1f} in is outside the usual "
                             f"{fmt_ranges(RULES['ceiling'])}", "tape", readings=[target]))
        rv.tape.append(size_item(c, target, "Ceiling height", "Floor to ceiling, away from any soffit", ceil,
                                 RULES["ceiling"], c.room.get("ceiling_height"), None, [c.room["id"]]))


def check_labels(c: Ctx, rv: Review, skip_openings: set[str]) -> None:
    shapes = {f["id"]: footprint(f, c.walls, c.poly) for f in c.fixtures}
    fireplaces = [f for f in c.fixtures if f["kind"] == "fireplace" and shapes.get(f["id"]) is not None]
    for o in c.openings:
        if o["kind"] != "window" or o["wall"] not in c.walls or o["id"] in skip_openings:
            continue
        w = c.walls[o["wall"]]
        (ax, ay), (bx, by) = w["from"], w["to"]
        L = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / L, (by - ay) / L
        lo = num(o["offset"]) or 0.0
        hi = lo + (num(o["width"]) or 0.0)
        for fp in fireplaces:
            shape = shapes[fp["id"]]
            if LineString([w["from"], w["to"]]).distance(shape) > RULES["fireplace_reach_in"]:
                continue
            along = [(x - ax) * ux + (y - ay) * uy for x, y in shape.exterior.coords]
            if not (min(along) < hi and max(along) > lo):
                continue
            width = num(o["width"]) or 0
            ask(c, rv, Flag("WARN", "SCAN-05", o["id"], f"a {width:.0f} in window on wall {wall_label(w['id'])} "
                            "sits over the fireplace, where a chimney or flue usually runs", "question"), {
                "question": (f"The scan found a {width:.0f}-in-wide window directly above the fireplace "
                             f"(about {num(o.get('sill')) or 0:.0f} to {num(o.get('head')) or 0:.0f} in off the floor). "
                             "What's actually there?"),
                "header": "Fireplace", "multiSelect": False, "fact": True,
                "options": [{"label": "A real window", "description": "The model keeps the window"},
                            {"label": "A TV", "description": "The window comes out and a TV goes in"},
                            {"label": "Mirror or art", "description": "The window comes out"},
                            {"label": "Bare wall", "description": "The window comes out"}]})
    for fx in c.fixtures:
        shape = shapes.get(fx["id"])
        reach = outside_reach(shape, c.poly) if shape is not None else 0.0
        if reach <= RULES["through_wall_in"]:
            continue
        flag = Flag("INFO", "SCAN-05", fx["id"], f"{name(fx)} reaches {reach:.1f} in past the room's outline",
                    "question")
        if fx["kind"] == "fireplace":
            q = {"question": (f"The scan's fireplace reaches about {reach:.0f} in behind the wall's inside face. "
                              "Is there a chimney or bump-out behind it on the outside?"),
                 "options": [{"label": "Yes, a chimney bumps out", "description": "The model keeps the fireplace's depth"},
                             {"label": "No, it's flat outside", "description": "I'll add a tape check of its depth"}]}
        else:
            q = {"question": (f"The scan's {where_is(c, fx)} runs about {reach:.0f} in past the wall. "
                              "Is there a recess or alcove there?"),
                 "options": [{"label": "Yes, a recess", "description": "The model keeps it where the scan put it"},
                             {"label": "No, the wall is flat", "description": "I'll add a tape check to place it"}]}
        ask(c, rv, flag, {**q, "header": "Bump-out", "multiSelect": False, "fact": True})
    ceil = num(c.room.get("ceiling_height"))
    for w in c.walls.values():
        h = num(w.get("height"))
        if not (ceil and h and ceil - h > RULES["soffit_gap_in"]):
            continue
        ask(c, rv, Flag("INFO", "SCAN-05", w["id"], f"wall {wall_label(w['id'])} is {h:.1f} in tall under a "
                        f"{ceil:.1f} in ceiling", "question"), {
            "question": (f"The scan has {wall_name(c, w['id'])} stopping at {h:.0f} in, below the {ceil:.0f}-in "
                         "ceiling. Is there a soffit (a boxed-in bulkhead) above it?"),
            "header": "Soffit", "multiSelect": False, "fact": True,
            "options": [{"label": "Yes, a soffit", "description": "The model records a soffit at that height"},
                        {"label": "No, it reaches the ceiling", "description": "The scan cut the wall short; I'll fix it"}]})


def group_runs(c: Ctx, rv: Review) -> None:
    """SCAN-02/03 flags per wall: `rescan_items` or more doubtful built-ins = rescan; fewer = tape items."""
    by_wall: dict[str, list[Flag]] = {}
    for f in rv.flags:
        if f.code in ("SCAN-02", "SCAN-03") and f.wall:
            by_wall.setdefault(f.wall, []).append(f)
    by_id = {fx["id"]: fx for fx in c.fixtures}
    for wid, flags in by_wall.items():
        items = sorted({f.where for f in flags})
        if len(items) >= RULES["rescan_items"]:
            for f in flags:
                f.ask = "rescan"
            listed = "; ".join(where_is(c, by_id[i], with_wall=False) for i in items)
            rv.rescans.append({
                "wall": wid, "items": items,
                "why": f"{len(items)} built-ins along it ({listed}) come out tilted or set off the wall in the scan",
                "how": (f"Rescan the whole room (the importer needs a full capture), going slowly along "
                        f"{wall_name(c, wid)}: phone about 3 ft from the cabinets, a few seconds' pause at each corner, "
                        "then one low sweep (door faces, toe kicks) and one high sweep (wall cabinets up to the ceiling)")})
            continue
        for iid in items:
            fx = by_id[iid]
            faces = wall_faces(c, fx) or {}
            sides = [side for side in ("left", "right") if reading(c, iid, side) not in c.done]
            if not sides:
                continue        # taped at both ends
            targets = [reading(c, iid, side) for side in sides]
            words = {"left": "from the wall to the front of the doors at the left end",
                     "right": "from the wall to the front of the doors at the right end"}
            it = Item(
                targets=targets, rules=sorted({f.code for f in flags if f.where == iid}), conf="M", priority=0,
                minutes=1.5, current={reading(c, iid, k): round(faces[k], 2) for k in sides if k in faces},
                entities=[iid, wid], what=f"{cap(where_is(c, fx))}: wall to front face", where="",
                parts={reading(c, iid, k): words[k] for k in sides}, lead="Measure ", tail=".",
                tail_multi=" (two numbers). They match within ¼ in when it's square to the wall.", ctx=1)
            it.render()
            rv.tape.append(it)


# --------------------------------------------------------------------------- data-repo files the review reads

def read_list(path: Path, key: str, code: str, rv: Review) -> list:
    """The list under `key` in a data-repo YAML file. A missing file is an empty list; a file that can't be
    read or has the wrong shape becomes a WARN flag, never a crash."""
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError, UnicodeDecodeError) as e:
        rv.flags.append(Flag("WARN", code, path.name, f"can't read {path.name}: {type(e).__name__}", "none"))
        return []
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        rv.flags.append(Flag("WARN", code, path.name, f"{path.name} should hold a list called '{key}'", "none"))
        return []
    return data[key]


def answer_problem(a) -> str | None:
    if not isinstance(a, dict):
        return "the entry isn't a mapping"
    for k in ("about", "check", "answer", "source"):
        if not isinstance(a.get(k), str) or not a[k].strip():
            return f"{k} must be a text"
    d = a.get("date")
    if isinstance(d, (datetime.date, datetime.datetime)):
        return None
    if not (isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)):
        return "date must be YYYY-MM-DD"
    return None


def load_answers(model_dir: Path, rv: Review) -> dict:
    """Owner answers to fact questions (decisions/scan-answers.yaml), keyed by (about, check)."""
    out: dict = {}
    for n, a in enumerate(read_list(Path(model_dir) / "decisions" / "scan-answers.yaml", "answers", "ANSWER", rv), 1):
        problem = answer_problem(a)
        if problem:
            about = a.get("about") if isinstance(a, dict) and isinstance(a.get("about"), str) else "?"
            rv.flags.append(Flag("WARN", "ANSWER", about, f"scan-answers.yaml entry {n} is ignored: {problem}", "none"))
            continue
        d = a["date"]
        out[(a["about"], a["check"])] = {"date": d.isoformat() if hasattr(d, "isoformat") else d,
                                         "answer": a["answer"].strip()}
    return out


def ask(c: Ctx, rv: Review, flag: Flag, question: dict) -> None:
    """Record a fact flag and its question; an owner answer already on file settles both (SPEC §7.1: never re-ask)."""
    got = c.answers.get((flag.where, flag.code))
    if got:
        flag.severity, flag.ask = "INFO", "none"
        flag.detail += f"; answered {got['date']}: {got['answer']}"
        rv.flags.append(flag)
        return
    rv.flags.append(flag)
    rv.questions.append({**question, "about": flag.where})


# --------------------------------------------------------------------------- lessons (owner corrections)

def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def lesson_problem(lesson) -> str | None:
    """Why a lesson can't be re-applied automatically (None = it can). Never raises on odd YAML."""
    if not isinstance(lesson, dict):
        return "the entry isn't a mapping"
    if not isinstance(lesson.get("id"), str) or not lesson["id"]:
        return "id must be a text"
    m = lesson.get("match") or {}
    if lesson.get("action") not in LESSON_ACTIONS:
        return f"action must be one of {sorted(LESSON_ACTIONS)}"
    if not isinstance(m, dict):
        return "match must be a mapping"
    missing = [k for k in ("room", "opening_kind", "center", "width_in") if k not in m]
    if missing:
        return f"match is missing {', '.join(missing)}"
    for k in ("room", "opening_kind"):
        if not isinstance(m[k], str):
            return f"match.{k} must be a text"
    if not (isinstance(m["center"], list) and len(m["center"]) == 2 and all(is_num(v) for v in m["center"])):
        return "match.center must be [x, y] (two numbers)"
    if not is_num(m["width_in"]):
        return "match.width_in must be a number"
    if "tol_in" in m and not is_num(m["tol_in"]):
        return "match.tol_in must be a number"
    return None


def lesson_matches(lesson: dict, room: dict) -> list[dict]:
    """Openings in the room that a re-import brought back against a logged correction."""
    m = lesson["match"]
    if m["room"] != room["id"]:
        return []
    walls = {w["id"]: w for w in room.get("walls", [])}
    tol = float(m.get("tol_in", RULES["lesson_tol_in"]))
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


def has_tape(c: Ctx, o: dict) -> bool:
    return any(isinstance(v, dict) and v.get("src") for v in o.values()) or \
        any(t.startswith(f"{o['id']}.") for t in c.done)


def check_lessons(c: Ctx, rv: Review) -> None:
    path = c.model_dir / "decisions" / "lessons.yaml"
    if not path.exists():
        return
    entries = read_list(path, "lessons", "LESSON", rv)
    for lesson in entries:
        if isinstance(lesson, dict) and not lesson.get("reapply_after_reimport"):
            continue
        problem = lesson_problem(lesson)
        if problem:
            ident = lesson.get("id") if isinstance(lesson, dict) and isinstance(lesson.get("id"), str) else "?"
            rv.flags.append(Flag("WARN", "LESSON", ident, f"can't be re-applied automatically: {problem}", "none"))
            continue
        for o in lesson_matches(lesson, c.room):
            if has_tape(c, o):
                rv.flags.append(Flag("WARN", "LESSON", o["id"], f"matches lesson {lesson['id']} but has measured values, "
                                     "so it won't be removed automatically; check it by hand", "none"))
                continue
            if any(x["remove_opening"] == o["id"] for x in rv.lessons):
                continue
            rv.flags.append(Flag("WARN", "LESSON", o["id"], f"a re-import brought back what lesson {lesson['id']} "
                                 f"corrected ({lesson.get('kind', 'correction')}); --apply-lessons removes it again",
                                 "apply"))
            rv.lessons.append({"lesson": lesson["id"], "remove_opening": o["id"]})


def apply_lessons(model_dir: Path, room_id: str, rv: Review) -> int:
    """Remove the openings that lessons say aren't there. Returns how many were removed."""
    if not rv.lessons:
        return 0
    path = Path(model_dir) / "rooms" / f"{room_id}.yaml"
    text = path.read_text(encoding="utf-8")
    header = []
    for line in text.splitlines(keepends=True):     # the leading comment block only
        if not line.startswith("#"):
            break
        header.append(line)
    room = yaml.safe_load(text)
    gone = {x["remove_opening"] for x in rv.lessons}
    room["openings"] = [o for o in room.get("openings", []) if o["id"] not in gone]
    from import_roomtrace import dump_room   # the importer's YAML layout, so diffs stay small
    path.write_text(dump_room(room, "".join(header)), encoding="utf-8")
    return len(gone)


# --------------------------------------------------------------------------- mesh checks

def resolve_mesh(model_dir: Path, ref: str) -> Path:
    """A mesh path, or an evidence ID whose `path` points at one (relative to the data repo)."""
    p = Path(ref)
    if p.suffix.lower() == ".glb":
        path = p if p.is_absolute() or p.exists() else Path(model_dir) / p
        if not path.is_file():
            raise GlbError(f"{ref}: no such file")
        return path
    index = Path(model_dir) / "evidence" / "index.yaml"
    for ev in (load_yaml(index) or {}).get("evidence", []) if index.exists() else []:
        if ev["id"] == ref and str(ev.get("path", "")).lower().endswith(".glb"):
            path = Path(model_dir) / ev["path"]
            if not path.is_file():
                raise GlbError(f"{ref}: its file {ev['path']} isn't in the data repo")
            return path
    raise GlbError(f"{ref}: not a .glb file or an evidence ID with a .glb path")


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


def _fronts(runs: list[tuple], walls: dict[str, dict]) -> list[dict]:
    """Each run's front as a segment in the room frame, for lining the mesh up (scan_mesh.found_share)."""
    import scan_mesh as sm
    fronts = []
    for wid, level, items, out in runs:
        a, u, inward, _ = sm._wall_frame(walls[wid], out)
        s0, s1 = min(i["s0"] for i in items), max(i["s1"] for i in items)
        depth = float(np.median([i["front"] for i in items]))
        if s1 - s0 < 12:
            continue
        z0, z1 = (sm.FRONT_BAND_IN if level == "base"
                  else (min(i["z0"] for i in items) + 4, max(i["z1"] for i in items) - 4))
        fronts.append({"a": tuple(a + u * s0 + inward * depth), "b": tuple(a + u * s1 + inward * depth),
                       "inward": tuple(inward), "z0": z0, "z1": z1})
    return fronts


def run_ends(c: Ctx, wid: str, items: list[dict], out) -> tuple[str, str]:
    """The built-ins at the left and right ends of a run, as the owner faces the wall."""
    import scan_mesh as sm
    _, u, inward, _ = sm._wall_frame(c.walls[wid], out)
    left = np.array([inward[1], -inward[0]])
    ordered = sorted(items, key=lambda i: (i["s0"] + i["s1"]) * (-1 if u @ left > 0 else 1))
    return ordered[0]["id"], ordered[-1]["id"]


def _tape_for_run(c: Ctx, rv: Review, wid: str, ends: tuple[str, str], what: str, rules: list[str],
                  numbers: str) -> None:
    """One tape item for a run the mesh doubts: wall to front face at both ends, under the canonical reading names
    (the run's left end is its first built-in's `-left`, its right end its last built-in's `-right`). Readings
    already taped are left out; readings another item also asks are settled by the review's de-dupe."""
    first, last = ends
    by_id = {fx["id"]: fx for fx in c.fixtures}
    sides = (("left", first), ("right", last))
    targets = [reading(c, fid, side) for side, fid in sides if reading(c, fid, side) not in c.done]
    if not targets:
        return
    parts, cur = {}, {}
    for side, fid in sides:
        t = reading(c, fid, side)
        if t in targets:
            parts[t] = f"at the {side} end ({where_is(c, by_id[fid], with_wall=False)})"
            face = (wall_faces(c, by_id[fid]) or {}).get(side)
            if face is not None:
                cur[t] = round(face, 2)
    note = f". {numbers}" if numbers else ""
    rv.tape.append(Item(targets=targets, rules=rules, conf="M", priority=0, minutes=1.5, current=cur,
                        what=f"{cap(what)}: wall to front face", where="", entities=[first, last, wid], parts=parts,
                        lead="Standing in the room facing the wall, measure from the wall to the front of the doors ",
                        tail=note + ".",
                        tail_multi=": two numbers. They match within ¼ in when the run is square to the wall" + note + ".",
                        ctx=2))
    rv.tape[-1].render()


def opposite_wall(c: Ctx, w: dict) -> dict | None:
    """The nearest wall facing w across the room: parallel, on the inner side, overlapping it by 24 in or more."""
    import scan_mesh as sm
    out = sm.outward_normal(w, c.poly)
    (ax, ay), (bx, by) = w["from"], w["to"]
    L = math.dist(w["from"], w["to"])
    u = ((bx - ax) / L, (by - ay) / L)
    best = None
    for v in c.walls.values():
        if v["id"] == w["id"] or abs((wall_angle(v) - wall_angle(w) + 90) % 180 - 90) > 5:
            continue
        along = [(x - ax) * u[0] + (y - ay) * u[1] for x, y in (v["from"], v["to"])]
        if min(L, max(along)) - max(0.0, min(along)) < 24:
            continue
        gap = min(-((x - ax) * out[0] + (y - ay) * out[1]) for x, y in (v["from"], v["to"]))
        if gap > 24 and (best is None or gap < best[0]):
            best = (gap, v)
    return best[1] if best else None


def wall_positions(c: Ctx, rv: Review, fits: dict) -> None:
    """SCAN-06: where the mesh and this scan put the walls. The registration can't tell which of two opposite
    walls moved, so a disagreement is the room's size between the pair; a wall with no opposite is named alone."""
    seen: set[frozenset] = set()
    for wid, f in fits.items():
        if not f.reliable:
            continue
        opp = opposite_wall(c, c.walls[wid])
        if opp is None:
            if abs(f.offset_in) > AGREE_IN:
                way = "further into the room" if f.offset_in > 0 else "further out"
                rv.flags.append(Flag("INFO", "SCAN-06", wid, f"the mesh has wall {wall_label(wid)} "
                                     f"{abs(f.offset_in):.1f} in {way} than this scan does", "none"))
            continue
        pair = frozenset((wid, opp["id"]))
        g = fits.get(opp["id"])
        if pair in seen or not (g and g.reliable):
            continue
        seen.add(pair)
        total = f.offset_in + g.offset_in       # both + = inside: the room is that much shorter in the mesh
        if abs(total) > AGREE_IN:
            first, second = sorted(pair)
            rv.flags.append(Flag("INFO", "SCAN-06", first, f"from wall {wall_label(first)} to wall "
                                 f"{wall_label(second)} the mesh has the room {abs(total):.1f} in "
                                 f"{'shorter' if total > 0 else 'longer'} than this scan", "none"))


def mesh_checks(c: Ctx, mesh_ref: str, rv: Review) -> None:
    import scan_mesh as sm
    model_dir, room = c.model_dir, c.room
    path = resolve_mesh(model_dir, mesh_ref)
    mesh = sm.load_mesh(path)
    walls, room_poly, fixtures, openings = c.walls, c.poly, c.fixtures, c.openings
    runs = _runs(room, fixtures, walls, room_poly)
    reg = sm.register(mesh, room, fronts=_fronts(runs, walls))
    rv.mesh = {"file": path.name, "turn_deg": round(reg.turn_deg, 2), "shift_in": [round(v, 1) for v in reg.shift],
               "within_2in": round(reg.share_within_2in, 2), "walls": {}, "runs": [], "tops": {}}
    if reg.found_share is not None:
        rv.mesh["builtins_found"] = round(reg.found_share, 2)
    if not reg.ok:
        rv.flags.append(Flag("INFO", "SCAN-06", room["id"],
                             f"couldn't line the mesh up with the walls ({reg.reason}); mesh checks skipped", "none"))
        return
    m = sm.transformed(mesh, reg.turn_deg, reg.shift)
    ceiling = num(room.get("ceiling_height")) or 96.0
    fits: dict[str, sm.WallFit] = {}
    for w in walls.values():
        if math.dist(w["from"], w["to"]) < 24:
            continue
        f = sm.measure_wall(m, w, sm.outward_normal(w, room_poly), openings, ceiling)
        if f is not None:
            fits[w["id"]] = f
            rv.mesh["walls"][w["id"]] = {"tilt_deg": round(f.tilt, 2), "offset_in": round(f.offset_in, 2),
                                         "reliable": f.reliable}
    wall_positions(c, rv, fits)
    mesh_corners(c, rv, fits)
    # SCAN-02 / SCAN-06 per run of built-ins
    for wid, level, items, out in runs:
        wf = fits.get(wid)
        wall_ok = bool(wf and wf.reliable)
        run = sm.measure_run(m, walls[wid], out, items, level, wf.offset_in if wall_ok else 0.0)
        if run is None:
            continue
        # the wall's fitted line at the run's own position, not the wall's median
        wall_at = wf.offset_at(run.s_mid) if wall_ok else 0.0
        depth_mesh = run.front_in - wall_at
        depth_model = float(np.median([i["front"] for i in items]))
        depth_ok = wall_ok and run.reliable
        ends = run_ends(c, wid, items, out)
        run_readings = [reading(c, ends[0], "left"), reading(c, ends[1], "right")]
        what = f"{'wall-cabinet' if level != 'base' else 'base'} run on wall {wall_label(wid)}"
        entry = {"wall": wid, "level": level, "items": run.items, "depth_mesh_in": round(depth_mesh, 1),
                 "depth_model_in": round(depth_model, 1), "depth_reliable": depth_ok}
        rules: list[str] = []
        tilt_text = depth_text = ""
        if depth_ok:
            depth_text = f"The scans put the run {depth_model:.1f} in deep here and {depth_mesh:.1f} in deep in the mesh"
        if wall_ok and run.reliable:
            rel = run.tilt - wf.tilt
            entry["tilt_vs_wall_deg"] = round(rel, 2)
            if abs(rel) > RULES["parallel_deg"]:
                rv.flags.append(Flag("WARN", "SCAN-02", wid, f"the mesh shows the {what} {abs(rel):.1f}° off parallel",
                                     "tape", readings=run_readings))
                rules.append("SCAN-02")
                tilt_text = f"The mesh shows it {abs(rel):.1f}° off parallel to the wall"
            else:
                rv.flags.append(Flag("INFO", "SCAN-02", wid, f"the mesh shows the {what} parallel to the wall "
                                     f"within {abs(rel):.1f}°", "none"))
        if depth_ok and abs(depth_mesh - depth_model) > AGREE_IN:
            rv.flags.append(Flag("INFO", "SCAN-06", wid, f"the scans disagree on the {what}'s depth from the wall: "
                                 f"{depth_model:.1f} in here, {depth_mesh:.1f} in in the mesh", "tape",
                                 readings=run_readings))
            rules.append("SCAN-06")
        elif not depth_ok and abs(depth_mesh - depth_model) > AGREE_IN:
            rv.flags.append(Flag("INFO", "SCAN-06", wid, f"the {what}'s depth from the wall is rough in the mesh (the "
                                 "wall or the run isn't in clear view), about "
                                 f"{depth_mesh:.0f} in against {depth_model:.1f} in here; too rough to ask about", "none"))
        if rules:
            in_rescan = any(r["wall"] == wid and {i["id"] for i in items} & set(r["items"]) for r in rv.rescans)
            if in_rescan:
                # a rescan answers a depth that is only the scan's doing, but not a tilt the mesh itself shows: a real
                # tilt stays after a rescan, so that flag keeps its tape item
                for f in rv.flags:
                    if f.where == wid and f.ask == "tape" and f.code == "SCAN-06" and what in f.detail:
                        f.ask = "rescan"
                rules = [r for r in rules if r == "SCAN-02"]
            if rules:
                numbers = ". ".join(t for t in ((tilt_text, depth_text) if not in_rescan else (tilt_text,)) if t)
                _tape_for_run(c, rv, wid, ends, what, rules, numbers)
        rv.mesh["runs"].append(entry)
        for r in rv.rescans:
            if r["wall"] == wid and set(run.items) & set(r["items"]):
                rel_deg = entry.get("tilt_vs_wall_deg")
                bits = ([f"{depth_mesh:.1f} in deep"] if depth_ok else []) + (
                    [f"parallel within {abs(rel_deg):.1f}°" if abs(rel_deg) <= RULES["parallel_deg"]
                     else f"{abs(rel_deg):.1f}° off parallel"] if rel_deg is not None else [])
                if bits:
                    r["why"] += f". The mesh scan has {'the ' + what if depth_ok else 'it'} " + " and ".join(bits)
                if rel_deg is not None and abs(rel_deg) > RULES["parallel_deg"]:
                    rv.rescan_tape.append((r, run_readings))   # the sentence waits for the de-dupe: see settle()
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
        target = f"{fx['id']}.height"
        if abs(top - h) <= AGREE_IN or settled(c, target, fx.get("height")):
            continue
        existing = [t for t in rv.tape if target in t.targets]
        for t in existing:
            t.where = t.where.rstrip(".") + f". The mesh scan says {top:.1f} in"
            t.rules = sorted(set(t.rules) | {"SCAN-06"})
        if not existing:
            rv.tape.append(Item(targets=[target], rules=["SCAN-06"], conf=conf_of(fx.get("height"), fx.get("prov"), room.get("prov")),
                                priority=0, minutes=1, current={target: round(h, 2)}, entities=[fx["id"]],
                                what=f"{cap(name(fx))}: height", where=f"Floor to the top of the countertop. The scan says "
                                f"{h:.1f} in; the mesh says {top:.1f} in"))
        rv.flags.append(Flag("INFO", "SCAN-06", fx["id"], f"the scans disagree on the {name(fx)} height: "
                             f"{h:.1f} in here, {top:.1f} in in the mesh", "tape", readings=[target]))


def mesh_corners(c: Ctx, rv: Review, fits: dict) -> None:
    """SCAN-01 from the mesh: every corner whose two walls it measures clearly; the 3-4-5 items follow."""
    rid = c.room["id"]
    with_builtins = {f.get("wall") for f in c.fixtures if f["kind"] in BUILT_IN and f.get("wall")}
    limit = RULES["corner_deg"]
    for w, v in meeting_walls(c):
        a, b = w["id"], v["id"]
        target = corner_target(c, w, v)
        item = next((t for t in rv.tape if t.rules == ["SCAN-01"] and set(t.entities) == {a, b}), None)
        fa, fb = fits.get(a), fits.get(b)
        if not (fa and fb and fa.reliable and fb.reliable):
            if item:
                rv.flags.append(Flag("INFO", "SCAN-01", f"{a}/{b}", "the mesh doesn't show enough of both walls to "
                                     "measure this corner; the 3-4-5 check stays", "tape", readings=[target]))
            continue
        model_int = interior_angle(c, w, v)                              # this scan's corner, inside the room
        mesh_int = interior_angle(c, w, v, fa.tilt, fb.tilt)             # the mesh's corner
        model_dev = off_axis(model_int)                                  # off the nearest right angle
        mesh_dev = off_axis(mesh_int)
        out = abs(mesh_dev)
        squared = abs(model_dev) <= RULES["squared_eps_deg"]
        compare = "" if squared else f"; this scan has it at {model_int:.1f}°"
        both = {a, b} <= with_builtins
        disagree = not squared and abs(mesh_dev - model_dev) > limit
        if out > limit or disagree:
            note = (f"The mesh scan says about {out:.1f}° out of square" if out > limit else
                    f"The mesh scan says it is square, but this scan has it {abs(model_dev):.1f}° out")
            if item:
                item.where = item.where.rstrip(".") + f". {note}"
            elif both and not settled(c, target):
                rv.tape.append(corner_item(c, w, v, f". {note}"))
                item = rv.tape[-1]
            tail = "; the 3-4-5 check confirms it" if item else ""
            if out > limit:
                detail = f"the mesh shows this corner {mesh_int:.1f}° ({out:.1f}° out of square){compare}{tail}"
            else:
                detail = f"the mesh shows this corner square within {out:.2f}°{compare}; the two scans disagree{tail}"
            rv.flags.append(Flag("WARN", "SCAN-01", f"{a}/{b}", detail, "tape" if item else "none",
                                 readings=[target] if item else []))
        else:
            if item:
                rv.tape.remove(item)
            rv.flags.append(Flag("INFO", "SCAN-01", f"{a}/{b}", f"the mesh shows this corner square within "
                                 f"{out:.2f}°" + ("; no 3-4-5 check needed" if item else ""), "none"))
    # the model check's count of corners still needing a 3-4-5 check
    left = sum(1 for t in rv.tape if t.rules == ["SCAN-01"])
    for f in rv.flags:
        if f.code == "SCAN-01" and f.where == rid and "scanner squared the room" in f.detail:
            f.detail = f.detail.split("; ")[0] + (f"; {left} corner(s) with built-ins on both walls still need a "
                                                  "3-4-5 check after the mesh checks")
            f.ask = "tape" if left else "none"
            f.readings = [tg for t in rv.tape if t.rules == ["SCAN-01"] for tg in t.targets]


# --------------------------------------------------------------------------- review

def context(model_dir: Path, room_id: str) -> Ctx:
    model_dir = Path(model_dir)
    room = load_yaml(model_dir / "rooms" / f"{room_id}.yaml")
    return Ctx(model_dir, room, {w["id"]: w for w in room.get("walls", [])}, room.get("fixtures", []),
               room.get("openings", []), Polygon(room["polygon"]), measured_targets(model_dir),
               aliases=depth_aliases(model_dir))


def review(model_dir: Path, room_id: str, mesh: str | None = None) -> Review:
    c = context(model_dir, room_id)
    rv = Review(room_id)
    c.answers = load_answers(model_dir, rv)
    check_lessons(c, rv)
    check_squared(c, rv)
    check_builtins(c, rv)
    check_sizes(c, rv)
    check_labels(c, rv, {x["remove_opening"] for x in rv.lessons})
    group_runs(c, rv)
    if mesh:
        mesh_checks(c, mesh, rv)
    settle(c, rv)
    return rv


def settle(c: Ctx, rv: Review) -> None:
    """The one de-dupe point for the review's tape list. Readings already taped leave every item; a reading several
    items ask stays in the one with the most context (a mesh run item, then a SCAN-03/SCAN-02 item, then a SCAN-04
    item); the item that keeps a built-in's left-end reading carries its SCAN-04 note. A flag whose readings are all
    taped stops asking for tape."""
    for it in rv.tape:
        it.drop_targets(c.done)
    rv.tape[:] = dedupe_readings([it for it in rv.tape if it.targets], c.aliases, share_rules=True)
    for target, text in rv.depth_asks.items():
        holder = next((it for it in rv.tape if target in it.targets), None)
        if holder is not None and holder.ctx > 0 and target in holder.parts:
            holder.notes[target] = text
            holder.rules = sorted(set(holder.rules) | {"SCAN-04"})
            holder.render()
    for target, right in rv.depth_ends.items():
        alone = next((it for it in rv.tape if it.targets == [target] and it.rules == ["SCAN-04"] and not it.parts), None)
        if alone is not None and LEFT_END in alone.where \
                and (right in c.done or any(right in it.targets for it in rv.tape)):
            alone.where = alone.where.replace(LEFT_END, LEFT_END_OTHER, 1)
    for it in rv.tape:
        if it.where.strip() and not it.where.rstrip().endswith((".", "?")):
            it.where = it.where.rstrip() + "."
    held = {t for it in rv.tape for t in it.targets}
    for f in rv.flags:
        if f.ask == "tape" and f.readings and not set(f.readings) & held:
            f.ask = "none"
            f.detail += "; settled by tape"
    noted: set[int] = set()
    for r, readings in rv.rescan_tape:
        if set(readings) & held and id(r) not in noted:
            noted.add(id(r))
            r["why"] += ". A tilt the mesh shows stays after a rescan, so the checklist also asks for a tape measure"
    for r in rv.rescans:
        if not r["why"].rstrip().endswith("."):
            r["why"] = r["why"].rstrip() + "."


def to_cards(rv: Review) -> list[dict]:
    """The fact questions as question cards (SPEC §7.1), at most 4 per card."""
    qs = [{k: v for k, v in q.items() if k != "about"} for q in rv.questions]
    return [{"questions": qs[i:i + 4]} for i in range(0, len(qs), 4)]


def to_dict(rv: Review) -> dict:
    return {"room": rv.room, "mesh": rv.mesh, "flags": [asdict(f) for f in rv.flags],
            "tape": [{k: v for k, v in asdict(t).items() if k not in ITEM_PRIVATE} for t in rv.tape],
            "rescans": rv.rescans, "questions": rv.questions, "lessons": rv.lessons}


def to_markdown(rv: Review) -> str:
    out = [f"Scan review: {rv.room}, {len(rv.flags)} flag(s)"]
    out += [f"- {f.line()}" for f in rv.flags] or ["- nothing to flag"]
    if rv.rescans:
        out.append("\nRescan requests:")
        out += [f"- **Wall {wall_label(r['wall'])}.** {r['how']}. Why: {r['why']}" for r in rv.rescans]
    if rv.tape:
        out.append("\nTape items (for the capture checklist):")
        out += [f"- **{t.what}.** {t.where}" for t in rv.tape]
    if rv.questions:
        out.append("\nFact questions (question card):")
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
    try:
        rv = review(args.model_dir, args.room, args.mesh)
        if args.apply_lessons:
            n = apply_lessons(args.model_dir, args.room, rv)
            print(f"re-applied {n} correction(s) to rooms/{args.room}.yaml", file=sys.stderr)
            rv = review(args.model_dir, args.room, args.mesh)
    except GlbError as e:
        print(f"scan_review: --mesh {e}", file=sys.stderr)
        return 2
    print(json.dumps(to_dict(rv), indent=1) if args.format == "json" else to_markdown(rv), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
