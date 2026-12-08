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

What happens to a flag (SPEC §6.2): a single doubtful number becomes a tape item for the
capture checklist; a wall with `rescan_items` or more doubtful built-ins becomes a rescan
request; a question about what something is becomes a fact question for a question card.
Anything already taped is settled and isn't asked again. Nothing in the model changes, except
lessons re-applied with --apply-lessons.

Usage:
  python scripts/scan_review.py MODEL_DIR --room ROOM [--format md|json] [--apply-lessons]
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

import yaml
from shapely.geometry import LineString, Point, Polygon

from capture_checklist import ITEM_PRIVATE, Item, compass, conf_of, footprint, measured_targets, wall_hint, wall_label
from validate import ENGINE_ROOT, load_yaml, num

RULES = load_yaml(ENGINE_ROOT / "rules" / "scan.yaml")
BUILT_IN = {"base-cabinet", "sink", "dishwasher", "range", "refrigerator", "wall-cabinet", "tall-cabinet",
            "pantry", "wall-oven", "cooktop", "wine-cooler", "freezer", "hood", "microwave"}
NAMES = {"base-cabinet": "base cabinet", "wall-cabinet": "wall cabinet", "refrigerator": "fridge",
         "tall-cabinet": "tall cabinet", "wall-oven": "wall oven", "wine-cooler": "wine cooler"}
DIM_WORD = {"height": "height", "depth": "depth", "width": "width", "mount_height": "height off the floor"}
HOW = {"height": "Floor to the top", "depth": "Wall to the front of the doors", "width": "Side to side across the front",
       "mount_height": "Floor to the bottom of the cabinet"}
LESSON_ACTIONS = {"remove-opening"}
ORDINAL = {1: "1st", 2: "2nd", 3: "3rd"}
OVER_NAME = {"refrigerator": "fridge", "range": "range", "cooktop": "cooktop"}


@dataclass
class Flag:
    severity: str                      # WARN | INFO
    code: str                          # SCAN-01..06, LESSON
    where: str                         # model ID the flag is about
    detail: str
    ask: str                           # tape | rescan | question | apply | none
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
    lessons: list[dict] = field(default_factory=list)      # removals --apply-lessons will make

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
    """Taped (in a tape session, or a measured value of confidence H in the model)."""
    return target in c.done or (isinstance(value, dict) and value.get("conf") == "H")


def outside_reach(shape, poly: Polygon) -> float:
    """How far a footprint reaches past the room's outline (0 when it stays inside)."""
    outside = shape.difference(poly)
    if outside.is_empty:
        return 0.0
    parts = getattr(outside, "geoms", [outside])
    return max((poly.exterior.distance(Point(p)) for g in parts if g.geom_type == "Polygon"
                for p in g.exterior.coords), default=0.0)


# --------------------------------------------------------------------------- checks

def check_squared(c: Ctx, rv: Review) -> None:
    walls = list(c.walls.values())
    if not walls or any(abs(off_axis(wall_angle(w))) > RULES["squared_eps_deg"] for w in walls):
        return
    with_builtins = {f.get("wall") for f in c.fixtures if f["kind"] in BUILT_IN and f.get("wall")}
    open_corners = 0
    for w in walls:
        for v in walls:
            if not (w["id"] < v["id"] and {w["id"], v["id"]} <= with_builtins):
                continue
            meets = any(math.dist(p, q) < 1.0 for p in (w["from"], w["to"]) for q in (v["from"], v["to"]))
            if not meets or abs((wall_angle(w) - wall_angle(v)) % 180 - 90) > 1:
                continue
            target = f"{c.room['id']}:corner-{short(c.room['id'], w['id'])}-{short(c.room['id'], v['id'])}-diagonal"
            if settled(c, target):
                continue
            open_corners += 1
            rv.tape.append(Item(
                targets=[target], rules=["SCAN-01"], conf=None, priority=0, minutes=2,
                what=f"Corner check where {wall_name(c, w['id'])} meets {wall_name(c, v['id'])}",
                where=("On the countertop or backsplash, mark 36 in from the corner along one wall and 48 in along "
                       "the other, then measure between the marks. 60 in means square; each ½ in off is about 1°"),
                current={target: None}, entities=[w["id"], v["id"]]))
    rv.flags.append(Flag("INFO", "SCAN-01", c.room["id"],
                         "every wall sits exactly on the house axes, so the scanner squared the room and can't show "
                         f"whether a corner is out of square; {open_corners} corner(s) with built-ins on both walls "
                         "still need a 3-4-5 check", "tape" if open_corners else "none"))


def signed_gap(c: Ctx, w: dict, shape: Polygon) -> float:
    """How far the back of a footprint is from the wall's line, positive toward the room, negative into the wall."""
    (ax, ay), (bx, by) = w["from"], w["to"]
    L = math.hypot(bx - ax, by - ay)
    nx, ny = -(by - ay) / L, (bx - ax) / L
    if not c.poly.contains(Point((ax + bx) / 2 + nx * 2, (ay + by) / 2 + ny * 2)):
        nx, ny = -nx, -ny
    return min((x - ax) * nx + (y - ay) * ny for x, y in list(shape.exterior.coords)[:-1])


def check_builtins(c: Ctx, rv: Review) -> None:
    rid = c.room["id"]
    for fx in c.fixtures:
        if fx["kind"] not in BUILT_IN or fx.get("wall") not in c.walls:
            continue
        s = short(rid, fx["id"])
        if settled(c, f"{rid}:{s}-wall-to-face-left") and settled(c, f"{rid}:{s}-wall-to-face-right"):
            continue        # taped at both ends: the tape answers it
        w = c.walls[fx["wall"]]
        if "position" in fx:   # placed by the scan; wall + offset items are parallel and flush by construction
            tilt = off_axis((fx.get("rotation") or 0) - wall_angle(w))
            if RULES["parallel_deg"] < abs(tilt) <= RULES["deliberate_angle_deg"]:
                rv.flags.append(Flag("WARN", "SCAN-02", fx["id"],
                                     f"{name(fx)} sits {abs(tilt):.2f}° off parallel to wall {wall_label(w['id'])}",
                                     "tape", w["id"]))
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
                                 f"{limit:g} in)", "tape", w["id"]))
        elif gap < -limit:
            rv.flags.append(Flag("WARN", "SCAN-03", fx["id"],
                                 f"{name(fx)} reaches {-gap:.1f} in into wall {wall_label(w['id'])} (usual: flush, "
                                 f"within {limit:g} in)", "tape", w["id"]))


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
            if v is None or in_range(v, ranges) or settled(c, target, fx.get(dim)):
                continue
            rv.flags.append(Flag("INFO", "SCAN-04", fx["id"], f"{name(fx)} {DIM_WORD[dim]} {v:.1f} in is outside the "
                                 f"usual {fmt_ranges(ranges)}", "tape"))
            how = "Floor to the top of the countertop" if dim == "height" and fx["kind"] in ("island", "peninsula") \
                else HOW[dim]
            label = cap(where_is(c, fx)) if fx.get("wall") in c.walls else cap(name(fx))
            rv.tape.append(size_item(c, target, f"{label}: {DIM_WORD[dim]}", how, v, ranges,
                                     fx.get(dim), fx.get("prov"), [fx["id"]]))
    for o in c.openings:
        for dim, ranges in RULES["openings"].get(o["kind"], {}).items():
            v = num(o.get(dim))
            target = f"{o['id']}.{dim}"
            if v is None or in_range(v, ranges) or settled(c, target, o.get(dim)):
                continue
            rv.flags.append(Flag("INFO", "SCAN-04", o["id"], f"{o['kind']} {dim} {v:.1f} in is outside the usual "
                                 f"{fmt_ranges(ranges)}", "tape"))
            how = "Clear width inside the frame, jamb to jamb" if dim == "width" else "Floor to the underside of the head jamb"
            rv.tape.append(size_item(c, target, f"{cap(o['kind'])} on {wall_name(c, o['wall'])}: {dim}", how, v, ranges,
                                     o.get(dim), o.get("prov"), [o["id"]]))
    ceil = num(c.room.get("ceiling_height"))
    target = f"{c.room['id']}.ceiling_height"
    if ceil is not None and not in_range(ceil, RULES["ceiling"]) and not settled(c, target, c.room.get("ceiling_height")):
        rv.flags.append(Flag("INFO", "SCAN-04", c.room["id"], f"ceiling {ceil:.1f} in is outside the usual "
                             f"{fmt_ranges(RULES['ceiling'])}", "tape"))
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
    rid = c.room["id"]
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
            s = short(rid, iid)
            left, right = f"{rid}:{s}-wall-to-face-left", f"{rid}:{s}-wall-to-face-right"
            it = Item(
                targets=[left, right], rules=sorted({f.code for f in flags if f.where == iid}), conf="M", priority=0,
                minutes=1.5, current={left: None, right: None}, entities=[iid, wid],
                what=f"{cap(where_is(c, fx))}: wall to front face", where="",
                parts={left: "from the wall to the front of the doors at the left end",
                       right: "from the wall to the front of the doors at the right end"},
                lead="Measure ", tail=".",
                tail_multi=" (two numbers). They match within ¼ in when it's square to the wall")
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


# --------------------------------------------------------------------------- review

def context(model_dir: Path, room_id: str) -> Ctx:
    model_dir = Path(model_dir)
    room = load_yaml(model_dir / "rooms" / f"{room_id}.yaml")
    return Ctx(model_dir, room, {w["id"]: w for w in room.get("walls", [])}, room.get("fixtures", []),
               room.get("openings", []), Polygon(room["polygon"]), measured_targets(model_dir))


def review(model_dir: Path, room_id: str) -> Review:
    c = context(model_dir, room_id)
    rv = Review(room_id)
    c.answers = load_answers(model_dir, rv)
    check_lessons(c, rv)
    check_squared(c, rv)
    check_builtins(c, rv)
    check_sizes(c, rv)
    check_labels(c, rv, {x["remove_opening"] for x in rv.lessons})
    group_runs(c, rv)
    return rv


def to_cards(rv: Review) -> list[dict]:
    """The fact questions as question cards (SPEC §7.1), at most 4 per card."""
    qs = [{k: v for k, v in q.items() if k != "about"} for q in rv.questions]
    return [{"questions": qs[i:i + 4]} for i in range(0, len(qs), 4)]


def to_dict(rv: Review) -> dict:
    return {"room": rv.room, "flags": [asdict(f) for f in rv.flags],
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
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--apply-lessons", action="store_true", help="re-apply owner corrections a re-import undid")
    args = ap.parse_args(argv)
    rv = review(args.model_dir, args.room)
    if args.apply_lessons:
        n = apply_lessons(args.model_dir, args.room, rv)
        print(f"re-applied {n} correction(s) to rooms/{args.room}.yaml", file=sys.stderr)
        rv = review(args.model_dir, args.room)
    print(json.dumps(to_dict(rv), indent=1) if args.format == "json" else to_markdown(rv), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
