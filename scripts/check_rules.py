#!/usr/bin/env python3
"""Rules checker (SPEC §8): runs the rule tables in rules/ against a house model.

  python scripts/check_rules.py MODEL_DIR [--room ID ...] [--format text|json] [--rules DIR] [--tolerance IN]

Output, one line per finding: ``SEVERITY RULE-ID: detail``.
  ERROR  a physical conflict (SPEC §8.1): a collision, a blocked door, a blocked route, or an aisle under 36 in
  WARN   below a rule's ideal value
  INFO   worth knowing (for example, an overlap that is within the scan tolerance)
  SKIP   the model lacks the data the rule needs (never an ERROR)
A rule whose checker isn't built yet gives nothing at all (no SKIP). Part 1a of Phase 3 builds KIT-01 to KIT-04,
KIT-13, DOOR-01, GEOM-01, CIRC-01 and WIN-01; part 1b builds the rest of the kitchen rules.

Exit status: 0 when there is no ERROR, 1 when there is any, 2 for a usage or data problem (one line on stderr).
JSON: one object ``{room, findings: [{severity, rule, detail, entities, values, source}], summary}`` per room;
with several rooms, a list of those objects.

Work aisle or walkway (KIT-01/02 against KIT-03)
  A WORK AISLE is the space between two work fixtures that face each other: counters, cabinets, appliances
  (including a tall unit or the fridge), and an island or peninsula, all in the kitchen. It is where a cook stands
  and works, so it gets the tighter KIT-01 (one cook) or KIT-02 (two or more cooks) value. A WALKWAY is any other
  passage in the kitchen: the front of a fixture or island (or the part of one) that has no work fixture facing it,
  and what it meets instead is a wall, a passage opening or a piece of furniture. Nobody works on the far side, so
  KIT-03 applies. One fixture edge can be both: its stretch that faces a counter is a work aisle, and the rest of
  it is a walkway. Fixture depth is the body depth, so a handle or a door face adds an inch or two a tape reading
  would include; the capture checklist asks for taped aisles at the door face for that reason.

Heights: items stand at different heights (z). A wall cabinet over a base cabinet, a hood over a range, and a
microwave over a range overlap in plan but not in space, so z ranges (mount_height to mount_height + height)
decide whether two items can collide. An item with no height is assumed to collide with anything standing on the
floor, and not with anything hung on a wall.

Adapted ideas: the rule table format and the swing-arc check come from planhaus (MIT); no planhaus code is used
(see THIRD_PARTY_NOTICES.md).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import shapely
import yaml
from shapely.ops import nearest_points
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

import scan_review as sr
from capture_checklist import (APPLIANCE_DOOR_KINDS, FACE, FLOOR_KINDS, PLAIN, compass, conf_of, conf_of_geometry, footprint, lowest,
                               wall_hint, wall_label)
from validate import DEFAULT_TOLERANCE_IN, build_validators, load_yaml, num

ENGINE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RULES_DIR = ENGINE_ROOT / "rules"
RULE_FILES = ("kitchen.yaml", "general.yaml")   # the rule tables; other files in rules/ (scan.yaml) have other formats

SEVERITIES = ("ERROR", "WARN", "INFO", "SKIP")
NOISE_IN = 0.25          # an overlap or overhang this small is rounding noise (same as the validator's GEOM_EPS_IN)
AISLE_LOOKAHEAD_IN = 72.0    # beyond this nothing in front of a fixture is a passage question
FACING_COS = math.cos(math.radians(10))   # two fronts face each other when their normals are within 10 degrees of opposite
MIN_FACING_OVERLAP_IN = 6.0  # fronts that overlap less than this (a corner glancing a corner) don't face each other
MIN_WALKWAY_SPAN_IN = 12.0   # a stretch of front shorter than this isn't a passage
DEFAULT_DOOR_HEIGHT_IN = 80.0
SEATING = {"stool", "barstool", "bar-stool", "chair", "bench"}      # tucked under counters and tables: not obstacles
TABLES = ("table", "desk", "counter")                               # object kinds seating tucks under
NESTED = {("cooktop", "base-cabinet"), ("cooktop", "counter"), ("cooktop", "island"), ("cooktop", "peninsula"),
          ("sink", "counter")}                                      # set into another fixture: they overlap on purpose
APPLIANCE_DOORS = APPLIANCE_DOOR_KINDS
# Where an item's geometry comes from (its prov src, else its room's). As-built items exist today, so two of them
# can't really overlap: such an overlap means the model is off (INFO). Planned items are a proposal or a scenario
# edit, and a conflict with one is a real ERROR. Anything else (assumed, missing) is treated as as-built.
PLANNED_SRC = {"proposal", "scenario"}
AS_BUILT_SRC = {"scan", "tape", "photo", "doc", "owner", "derived"}
LOW_Z_IN = 30.0          # items whose underside is higher than this don't stop a person at floor level (default)


class DataError(Exception):
    """A usage or data problem: reported as one line, exit 2."""


# --------------------------------------------------------------------------- findings

@dataclass
class Finding:
    severity: str
    rule: str
    detail: str
    entities: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    source: str = ""

    def line(self) -> str:
        return f"{self.severity} {self.rule}: {self.detail}"


def fmt(v: float) -> str:
    """Inches for a sentence: 40, 40.5, 40.25 (never 40.0)."""
    return f"{round(v, 2):g} in"


def rounded(values: dict[str, Any]) -> dict[str, Any]:
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in values.items()}


# --------------------------------------------------------------------------- rules

def load_rules(rules_dir: Path) -> dict[str, dict]:
    """The rules by ID, from kitchen.yaml and general.yaml (plus any other file in the folder with a `rules` list)."""
    if not rules_dir.is_dir():
        raise DataError(f"rules folder not found: {rules_dir}")
    rules: dict[str, dict] = {}
    for path in sorted(rules_dir.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise DataError(f"{path.name}: can't read the rules file ({exc.__class__.__name__})") from exc
        if not isinstance(data, dict) or "rules" not in data:
            if path.name in RULE_FILES:
                raise DataError(f"{path.name}: no `rules` list")
            continue
        if not isinstance(data["rules"], list):
            raise DataError(f"{path.name}: `rules` must be a list")
        for i, rule in enumerate(data["rules"]):
            if not isinstance(rule, dict) or not isinstance(rule.get("id"), str):
                raise DataError(f"{path.name}: rule #{i + 1} has no id")
            for key in ("name", "source"):
                if not isinstance(rule.get(key), str):
                    raise DataError(f"{path.name}: {rule['id']} has no `{key}`")
            for key, value in rule.items():
                numbers = list(value.values()) if isinstance(value, dict) else [value]
                if key.endswith("_in") and any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in numbers):
                    raise DataError(f"{path.name}: {rule['id']}.{key} must be a number of inches")
            if rule["id"] in rules:
                raise DataError(f"{path.name}: rule {rule['id']} is defined twice")
            rules[rule["id"]] = rule
    if not rules:
        raise DataError(f"no rules found in {rules_dir}")
    return rules


def grade(rule: dict, value: float) -> tuple[str | None, str | None]:
    """(severity, the rule key that was crossed): below min_in -> ERROR, below ideal_in -> WARN (SPEC §8.1)."""
    if rule.get("min_in") is not None and value < rule["min_in"]:
        return "ERROR", "min_in"
    if rule.get("ideal_in") is not None and value < rule["ideal_in"]:
        return "WARN", "ideal_in"
    return None, None


def value_source(rule: dict, key: str | None) -> str:
    """Where the crossed value comes from: the rule's source, unless the value has its own (`min_source: studio`)."""
    if key:
        own = rule.get(key.removesuffix("_in") + "_source") or rule.get(key + "_source")
        if own:
            return own
    return rule["source"]


def tolerance_note(rule: dict, value: float, conf: str | None, tol: float) -> tuple[str, dict] | None:
    """A value within the tolerance (SPEC §4.4) of a threshold that only a scan backs gets a note that a tape check
    would settle it. The severity doesn't change."""
    if conf == "H":
        return None
    near = [(abs(value - rule[k]), k, rule[k]) for k in ("min_in", "ideal_in")
            if rule.get(k) is not None and abs(value - rule[k]) <= tol]
    if not near:
        return None
    _, key, line = min(near)
    return (f"This is within {fmt(tol)} of the {fmt(line)} line and the reading isn't taped, so a tape check "
            f"would settle it.", {"near_line_in": line, "confidence": conf})


# --------------------------------------------------------------------------- model context

@dataclass
class Edge:
    a: tuple[float, float]
    b: tuple[float, float]
    length: float
    n: tuple[float, float]      # outward unit normal
    t: tuple[float, float]      # unit direction a -> b


def poly_edges(poly: Polygon) -> list[Edge]:
    coords = list(orient(poly, 1.0).exterior.coords)[:-1]
    out = []
    for a, b in zip(coords, coords[1:] + coords[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length > 1e-6:
            out.append(Edge(a, b, length, (dy / length, -dx / length), (dx / length, dy / length)))
    return out


def dot(u: tuple[float, float], v: tuple[float, float]) -> float:
    return u[0] * v[0] + u[1] * v[1]


def coords_of(geom) -> list[tuple[float, float]]:
    return [tuple(p) for p in shapely.get_coordinates(geom)]


def z_range(item: dict) -> tuple[float, float | None]:
    """Floor-to-top of an item: mount_height up to mount_height + height (None when the height isn't known)."""
    z0 = num(item.get("mount_height")) or 0.0
    h = num(item.get("height"))
    return z0, (z0 + h if h is not None else None)


def z_overlap(a: dict, b: dict) -> bool:
    (a0, a1), (b0, b1) = z_range(a), z_range(b)
    if a1 is None or b1 is None:
        return (a0 > 0) == (b0 > 0)         # one hangs on a wall and the other stands: assume they're stacked
    return a0 < b1 - 0.01 and b0 < a1 - 0.01


def overlap_depth(a: Polygon, b: Polygon) -> float:
    """How far two shapes overlap: the short side of the overlap's bounding rectangle (0 when they only touch)."""
    inter = a.intersection(b)
    if inter.is_empty or inter.area < 1e-6:
        return 0.0
    ring = list(inter.minimum_rotated_rectangle.exterior.coords)
    sides = [math.dist(ring[i], ring[i + 1]) for i in range(2)]
    return min(sides)


def sector(center: tuple[float, float], radius: float, v_from: tuple[float, float], v_to: tuple[float, float],
           steps: int = 16) -> Polygon:
    """A pie slice swept from direction v_from to v_to (the short way round)."""
    a0, a1 = math.atan2(v_from[1], v_from[0]), math.atan2(v_to[1], v_to[0])
    d = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
    pts = [center] + [(center[0] + radius * math.cos(a0 + d * i / steps),
                       center[1] + radius * math.sin(a0 + d * i / steps)) for i in range(steps + 1)]
    return Polygon(pts)


class Ctx:
    """One room, ready for the checks: shapes, walls, the kitchen area, the rules and the house facts."""

    def __init__(self, room: dict, rooms: dict[str, dict], rules: dict[str, dict], house: dict,
                 taped: dict[str, float], tol: float):
        self.room, self.rooms, self.rules, self.house, self.taped, self.tol = room, rooms, rules, house, taped, tol
        self.id = room["id"]
        self.poly = Polygon(room["polygon"])
        self.walls = {w["id"]: w for w in room.get("walls", [])}
        self.openings = room.get("openings", [])
        self.fixtures = room.get("fixtures", [])
        self.objects = room.get("objects", [])
        self.shapes: dict[str, Polygon | None] = {
            it["id"]: footprint(it, self.walls, self.poly) for it in self.fixtures + self.objects}
        self.items = {it["id"]: it for it in self.fixtures + self.objects}
        cooks = num(house.get("household", {}).get("cooks"))
        self.cooks = int(cooks) if cooks is not None else None
        zones = [z for z in room.get("zones", []) if z.get("kind") == "kitchen"]
        self.kitchen_zone_ids = {z["id"] for z in zones}
        if zones:
            self.kitchen = unary_union([Polygon(z["polygon"]) for z in zones])
        elif "kitchen" in self.id or "kitchen" in room.get("name", "").lower():
            self.kitchen = self.poly
        else:
            self.kitchen = None

    def rule(self, rule_id: str) -> dict | None:
        return self.rules.get(rule_id)

    # -- names the owner can find (the capture checklist's wall labels and hints)
    def wall_ref(self, wall_id: str) -> str:
        return f"wall {wall_label(wall_id)}{wall_hint(wall_id, self.fixtures, self.openings, self.walls)}"

    def src_of(self, item: dict) -> str | None:
        return (item.get("prov") or self.room["prov"]).get("src")

    def planned(self, item: dict) -> bool:
        """True for an item that is a proposal or scenario edit (PLANNED_SRC); everything else is as-built."""
        return self.src_of(item) in PLANNED_SRC

    def nice(self, item: dict) -> str:
        """Kind-based words only, never the item's label or id: 'the base cabinet on wall W3 (behind the sink), the
        42-in one, 2nd from the corner with wall W2'."""
        kind = item["kind"]
        if item in self.fixtures:
            if not hasattr(self, "_sr"):
                self._sr = sr.Ctx(model_dir=Path("."), room=self.room, walls=self.walls, fixtures=self.fixtures,
                                  openings=self.openings, poly=self.poly, done=set())
            text = sr.where_is(self._sr, item)
            text = text if text.startswith("the ") else "the " + text
            return re.sub(r"^the other\b", "the other fixture", text)
        word = sr.NAMES.get(kind, kind.replace("-", " "))
        peers = [o for o in self.objects if o["kind"] == kind]
        if len(peers) > 1 and self.walls:
            x, y = item["position"]
            near = min(self.walls, key=lambda w: LineString([self.walls[w]["from"], self.walls[w]["to"]]).distance(Point(x, y)))
            return f"the {word} nearest {self.wall_ref(near)}"
        return f"the {word}"

    def opening_name(self, o: dict) -> str:
        to = o.get("to")
        where = f" to {to}" if to and to != "exterior" else (" to the outside" if to == "exterior" else "")
        return f"the {o['kind']}{where} on {self.wall_ref(o['wall'])}{self.single_out_opening(o)}"

    def single_out_opening(self, o: dict) -> str:
        """Words that tell this door from another of the same kind on the same wall: its width when that's unique,
        else left or right as you face the wall (2nd from the left, and so on, when there are more than two)."""
        peers = [p for p in self.openings if p["kind"] == o["kind"] and p["wall"] == o["wall"]]
        if len(peers) < 2:
            return ""
        widths = [round(num(p.get("width")) or 0, 1) for p in peers]
        mine = round(num(o.get("width")) or 0, 1)
        if widths.count(mine) == 1:
            return f", the {mine:g}-in one"
        geo = {p["id"]: self.opening_geometry(p) for p in peers}
        if any(g is None for g in geo.values()):
            return ""
        n = geo[o["id"]][3]
        right = (-n[1], n[0])           # facing the wall from the room: the right-hand direction
        order = sorted(peers, key=lambda p: (dot(geo[p["id"]][0], right), p["id"]))
        i = order.index(o)
        if len(peers) == 2:
            return ", the left one as you face the wall" if i == 0 else ", the right one as you face the wall"
        return f", the {sr.ORDINAL.get(i + 1, f'{i + 1}th')} from the left as you face the wall"

    def edge_name(self, item: dict, edge: Edge | None = None) -> str:
        """How the capture checklist names a fixture's edge for a tape reading (door face for appliances)."""
        kind = item["kind"]
        if kind in ("island", "peninsula") and edge is not None:
            return f"the {kind}'s {compass(*edge.n)} countertop edge"
        if kind in FACE:
            return re.sub(r"\s*\([^)]*\)", "", FACE[kind])
        name = PLAIN.get(kind, kind.replace("-", " "))
        if not item.get("wall"):
            return f"the {name} edge"
        window = any(o["wall"] == item["wall"] and o["kind"] == "window" for o in self.openings)
        return f"the {name} edge along wall {wall_label(item['wall'])}" + (" (the wall with the window)" if window else "")

    def in_kitchen(self, item: dict) -> bool:
        if self.kitchen is None:
            return False
        if item.get("zone"):
            return item["zone"] in self.kitchen_zone_ids or not self.kitchen_zone_ids
        s = self.shapes.get(item["id"])
        return s is not None and self.kitchen.buffer(1).covers(s.centroid)

    def work_fixtures(self) -> list[dict]:
        return [f for f in self.fixtures if f["kind"] in FLOOR_KINDS and self.shapes.get(f["id"]) is not None
                and self.in_kitchen(f)]

    def conf(self, item: dict) -> str | None:
        return lowest(*(conf_of_geometry(item.get(k), item.get("prov"), self.room["prov"])
                        for k in ("position", "offset", "width", "depth") if k in item or k in ("width", "depth")))

    def inward(self, wall: dict, point: tuple[float, float]) -> tuple[float, float]:
        """Unit normal of a wall pointing into the room, tested at `point` on the wall."""
        (ax, ay), (bx, by) = wall["from"], wall["to"]
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        n = (-uy, ux)
        if not self.poly.contains(Point(point[0] + n[0] * 2, point[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        return n

    def opening_geometry(self, o: dict):
        """(near end, far end, unit along the wall, inward normal) of an opening, or None if it can't be placed."""
        wall = self.walls.get(o["wall"])
        off, width = num(o.get("offset")), num(o.get("width"))
        if wall is None or off is None or width is None:
            return None
        (ax, ay), (bx, by) = wall["from"], wall["to"]
        length = math.hypot(bx - ax, by - ay)
        u = ((bx - ax) / length, (by - ay) / length)
        near = (ax + u[0] * off, ay + u[1] * off)
        far = (ax + u[0] * (off + width), ay + u[1] * (off + width))
        mid = ((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        return near, far, u, self.inward(wall, mid)

    def swing_region(self, o: dict) -> Polygon | None:
        """The floor the door leaf sweeps (a quarter circle, radius = opening width), or None without a swing."""
        swing = o.get("swing") or {}
        geo = self.opening_geometry(o)
        if geo is None or swing.get("into") not in ("this-room", "other-side") or swing.get("hinge") not in ("left", "right"):
            return None
        near, far, u, n = geo
        left = (n[1], -n[0])                       # looking from the room at the door: left of the facing direction
        hinge_left = swing["hinge"] == "left"
        hinge, other = (far, near) if (dot(left, u) > 0) == hinge_left else (near, far)
        width = math.dist(near, far)
        closed = ((other[0] - hinge[0]) / width, (other[1] - hinge[1]) / width)
        opened = n if swing["into"] == "this-room" else (-n[0], -n[1])
        return sector(hinge, width, closed, opened)

    def other_room(self, o: dict) -> "Ctx | None":
        target = self.rooms.get(o.get("to", ""))
        return Ctx(target, self.rooms, self.rules, self.house, self.taped, self.tol) if target else None

    def blocks_floor(self, item: dict, limit: float = LOW_Z_IN) -> bool:
        return z_range(item)[0] < limit


def collision(a: Polygon, b: Polygon, tol: float) -> tuple[str | None, float]:
    """(ERROR | INFO | None, depth): an overlap deeper than the tolerance is a collision; a thin one is scan noise."""
    depth = overlap_depth(a, b)
    if depth <= NOISE_IN:
        return None, depth
    return ("INFO" if depth <= tol else "ERROR"), depth


# --------------------------------------------------------------------------- front edges and facing pairs

def front_edges(ctx: Ctx, item: dict) -> list[Edge]:
    """The edges of an item a person stands in front of: the front of a fixture on a wall, and every free edge of an
    island, a peninsula or any freestanding fixture (an edge flush against a wall doesn't count)."""
    shape = ctx.shapes[item["id"]]
    edges = poly_edges(shape)
    wall = ctx.walls.get(item.get("wall", ""))
    if wall is not None and item["kind"] not in ("island", "peninsula"):
        line = LineString([wall["from"], wall["to"]])
        return [max(edges, key=lambda e: line.distance(Point((e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2)))]
    boundary = ctx.poly.exterior
    return [e for e in edges if boundary.distance(Point((e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2)) > 1.0]


@dataclass
class Facing:
    a: dict
    ea: Edge
    b: dict
    eb: Edge
    gap: float
    lo: float       # the stretch of a's edge that faces b, measured from the edge's start
    hi: float


def group_of(item: dict) -> str:
    """Fixtures in one run along a wall form one group; a freestanding fixture is its own group."""
    return f"wall:{item['wall']}" if item.get("wall") and item["kind"] not in ("island", "peninsula") else item["id"]


def facing_pairs(ctx: Ctx, work: list[dict]) -> list[Facing]:
    out: list[Facing] = []
    fronts = {f["id"]: front_edges(ctx, f) for f in work}
    for a in work:
        for ea in fronts[a["id"]]:
            for b in work:
                if b is a:
                    continue
                for eb in fronts[b["id"]]:
                    if dot(ea.n, eb.n) > -FACING_COS:
                        continue
                    s0, s1 = (dot((eb.a[0] - ea.a[0], eb.a[1] - ea.a[1]), ea.t),
                              dot((eb.b[0] - ea.a[0], eb.b[1] - ea.a[1]), ea.t))
                    lo, hi = max(0.0, min(s0, s1)), min(ea.length, max(s0, s1))
                    if hi - lo < MIN_FACING_OVERLAP_IN or s0 == s1:
                        continue

                    def point_on_b(s: float) -> tuple[float, float]:
                        u = (s - s0) / (s1 - s0)
                        return eb.a[0] + u * (eb.b[0] - eb.a[0]), eb.a[1] + u * (eb.b[1] - eb.a[1])
                    gap = min(dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.n) for p in (point_on_b(lo), point_on_b(hi)))
                    if gap < -NOISE_IN or gap > AISLE_LOOKAHEAD_IN:
                        continue
                    out.append(Facing(a, ea, b, eb, max(gap, 0.0), lo, hi))
    return out


# --------------------------------------------------------------------------- KIT-01, KIT-02, KIT-03

def island_target(ctx: Ctx, item: dict, edge: Edge) -> str:
    """The capture checklist's name for an island aisle reading (`<room>:<island>-<side>-aisle`)."""
    return f"{ctx.id}:{item['id'].removeprefix(ctx.id + '-')}-{compass(*edge.n)}-aisle"


def aisle_finding(ctx: Ctx, rule: dict, one_cook: bool, f: Facing) -> Finding | None:
    gap, conf, taped = f.gap, lowest(ctx.conf(f.a), ctx.conf(f.b)), None
    isl = next(((it, e) for it, e in ((f.a, f.ea), (f.b, f.eb)) if it["kind"] in ("island", "peninsula")), None)
    target = island_target(ctx, *isl) if isl else None
    if target in ctx.taped and abs(ctx.taped[target] - gap) <= 6.0:
        gap, conf, taped = ctx.taped[target], "H", ctx.taped[target]      # tape beats the scan (SPEC §4.4)
    severity, key = grade(rule, gap)
    if severity is None:
        return None
    who = "one cook" if one_cook else "two or more cooks"
    below = f"below the {fmt(rule[key])} {'studio minimum' if severity == 'ERROR' else 'ideal'} for {who}"
    detail = (f"Work aisle between {ctx.edge_name(f.a, f.ea)} and {ctx.edge_name(f.b, f.eb)} is {fmt(gap)}, {below}"
              + (" (taped)" if taped is not None else "") + ".")
    values = {"clear_in": gap, "min_in": rule.get("min_in"), "ideal_in": rule.get("ideal_in"), "confidence": conf,
              "cooks": "1" if one_cook else "2+"}
    note = tolerance_note(rule, gap, conf, ctx.tol)
    if note:
        detail += " " + note[0]
        values["near_line_in"] = note[1]["near_line_in"]
    if target:
        values["target"] = target
    return Finding(severity, rule["id"], detail, [f.a["id"], f.b["id"]], rounded(values), value_source(rule, key))


def check_aisles(ctx: Ctx) -> list[Finding]:
    work = ctx.work_fixtures()
    pairs = facing_pairs(ctx, work)
    out: list[Finding] = []
    one, two = ctx.rule("KIT-01"), ctx.rule("KIT-02")
    if ctx.cooks is None:
        rule = one                         # not recorded: check the one-cook aisle, and say KIT-02 couldn't be
        if two:
            out.append(Finding("SKIP", "KIT-02", "Number of cooks not recorded (household.cooks in house.yaml), so the "
                               "2+ cook work aisle wasn't checked.", [], {"cooks": None}, two["source"]))
    elif ctx.cooks >= 2:
        rule = two
    else:
        rule = one
    if rule:
        # one finding per pair of runs: the tightest pair stands for the aisle between them
        best: dict[tuple[str, str], Facing] = {}
        for f in pairs:
            key = tuple(sorted((group_of(f.a), group_of(f.b))))
            if key not in best or f.gap < best[key].gap:
                best[key] = f
        for f in best.values():
            finding = aisle_finding(ctx, rule, rule["id"] == "KIT-01", f)
            if finding:
                out.append(finding)
    if ctx.rule("KIT-03"):
        out += walkway_findings(ctx, ctx.rule("KIT-03"), work, pairs)
    return out


def min_forward(geom, origin: tuple[float, float], n: tuple[float, float]) -> tuple[float, tuple[float, float]] | None:
    pts = coords_of(geom)
    if not pts:
        return None
    best = min(pts, key=lambda p: dot((p[0] - origin[0], p[1] - origin[1]), n))
    return dot((best[0] - origin[0], best[1] - origin[1]), n), best


def walkway_findings(ctx: Ctx, rule: dict, work: list[dict], pairs: list[Facing]) -> list[Finding]:
    """KIT-03: for each stretch of a work fixture's front that no work fixture faces, how far to the first wall or
    piece of furniture. The tightest stretch per fixture group and thing met stands for the walkway."""
    obstacles = [(it["id"], it, ctx.shapes[it["id"]]) for it in ctx.fixtures + ctx.objects
                 if ctx.shapes.get(it["id"]) is not None and ctx.blocks_floor(it)
                 and not (it in ctx.objects and it["kind"] in SEATING)]
    best: dict[tuple[str, str], tuple[float, Finding]] = {}
    for a in work:
        for ea in front_edges(ctx, a):
            covered = [(f.lo, f.hi) for f in pairs if f.a is a and f.ea == ea]
            # an item touching a (the other run at a corner) isn't across from it: that stretch isn't a passage either
            for oid, it, shape in obstacles:
                if it is not a and shape.distance(ctx.shapes[a["id"]]) < 0.5:
                    along = [dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.t) for p in coords_of(shape)]
                    ahead = [dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.n) for p in coords_of(shape)]
                    if min(ahead) < 1.0 and max(ahead) > 1.0:
                        covered.append((max(0.0, min(along)), min(ea.length, max(along))))
            covered.sort()
            free, cursor = [], 0.0
            for lo, hi in covered + [(ea.length, ea.length)]:
                if lo - cursor >= MIN_WALKWAY_SPAN_IN:
                    free.append((cursor, lo))
                cursor = max(cursor, hi)
            for s0, s1 in free:
                p0 = (ea.a[0] + ea.t[0] * (s0 + 0.1), ea.a[1] + ea.t[1] * (s0 + 0.1))
                p1 = (ea.a[0] + ea.t[0] * (s1 - 0.1), ea.a[1] + ea.t[1] * (s1 - 0.1))
                far = AISLE_LOOKAHEAD_IN
                strip = Polygon([p0, p1, (p1[0] + ea.n[0] * far, p1[1] + ea.n[1] * far),
                                 (p0[0] + ea.n[0] * far, p0[1] + ea.n[1] * far)])
                hits: list[tuple[float, str, Any, tuple[float, float]]] = []
                wall_hit = strip.intersection(ctx.poly.exterior)
                if not wall_hit.is_empty and (m := min_forward(wall_hit, ea.a, ea.n)):
                    hits.append((m[0], "wall", None, m[1]))
                for oid, it, shape in obstacles:
                    if it is a:
                        continue
                    inter = strip.intersection(shape)
                    if inter.is_empty or inter.area < 1e-6:
                        continue
                    sides = [dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.t) for p in coords_of(inter)]
                    if max(sides) - min(sides) >= MIN_FACING_OVERLAP_IN and (m := min_forward(inter, ea.a, ea.n)):
                        hits.append((m[0], "item", it, m[1]))
                if not hits:
                    continue
                gap, kind, it, point = min(hits, key=lambda h: h[0])
                if gap > AISLE_LOOKAHEAD_IN - 0.5:
                    continue
                if kind == "wall":
                    wall_id = min(ctx.walls, key=lambda w: LineString(
                        [ctx.walls[w]["from"], ctx.walls[w]["to"]]).distance(Point(point)), default=None)
                    near_pts = [p for p in coords_of(wall_hit) if dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.n) <= gap + 0.5]
                    opening = next((o for o in ctx.openings if o["wall"] == wall_id and o["kind"] in ("door", "passage")
                                    and any(_opening_covers(ctx, o, p) for p in near_pts)), None)
                    target = (ctx.opening_name(opening) if opening else ctx.wall_ref(wall_id) if wall_id else "the wall")
                    meets = "passage" if opening else "wall"
                    ent = [opening["id"]] if opening else ([wall_id] if wall_id else [])
                    key_id = opening["id"] if opening else (wall_id or "wall")
                else:
                    target, meets, ent, key_id = ctx.nice(it), "furniture", [it["id"]], it["id"]
                severity, line_key = grade(rule, gap)
                if severity is None:
                    continue
                conf = lowest(ctx.conf(a), *( [ctx.conf(it)] if kind == "item" else []))
                detail = (f"Walkway from {ctx.edge_name(a, ea)} to {target} is {fmt(gap)}, below the "
                          f"{fmt(rule[line_key])} guideline. Nobody works on the far side, so this isn't a work aisle.")
                values = {"clear_in": gap, "ideal_in": rule.get("ideal_in"), "confidence": conf, "meets": meets}
                note = tolerance_note(rule, gap, conf, ctx.tol)
                if note:
                    detail += " " + note[0]
                    values["near_line_in"] = note[1]["near_line_in"]
                finding = Finding(severity, rule["id"], detail, [a["id"]] + ent, rounded(values), value_source(rule, line_key))
                key = (group_of(a), key_id)
                if key not in best or gap < best[key][0]:
                    best[key] = (gap, finding)
    return [f for _, f in best.values()]


def _opening_covers(ctx: Ctx, o: dict, point: tuple[float, float]) -> bool:
    geo = ctx.opening_geometry(o)
    if geo is None:
        return False
    near, far, _, _ = geo
    return LineString([near, far]).distance(Point(point)) <= 1.0


# --------------------------------------------------------------------------- KIT-04

def check_doorway_width(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("KIT-04")
    out: list[Finding] = []
    for o in ctx.openings:
        if o["kind"] not in ("door", "passage"):
            continue
        geo = ctx.opening_geometry(o)
        if geo is None:
            continue
        near, far, _, _ = geo
        mid = Point((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        if ctx.kitchen is None or not ctx.kitchen.buffer(6).covers(mid):
            continue
        width = num(o.get("width"))
        severity, key = grade(rule, width)
        if severity is None:
            continue
        conf = conf_of(o.get("width"), o.get("prov"), ctx.room["prov"])
        detail = (f"Clear width of {ctx.opening_name(o)} is {fmt(width)}, below the {fmt(rule[key])} guideline.")
        values = {"clear_in": width, "ideal_in": rule.get("ideal_in"), "confidence": conf}
        note = tolerance_note(rule, width, conf, ctx.tol)
        if note:
            detail += " " + note[0]
            values["near_line_in"] = note[1]["near_line_in"]
        out.append(Finding(severity, "KIT-04", detail, [o["id"]], rounded(values), value_source(rule, key)))
    return out


# --------------------------------------------------------------------------- KIT-13

def door_region(ctx: Ctx, item: dict) -> Polygon | None:
    """The floor an appliance door covers when open, from its `door` block, or None when it has no door."""
    door = item.get("door") or {}
    depth = num(door.get("swing_depth"))
    kind = door.get("type")
    edge = front_edges(ctx, item)[0]
    if kind in ("drop-down", "drawer"):
        a, b, n = edge.a, edge.b, edge.n
        return Polygon([a, b, (b[0] + n[0] * depth, b[1] + n[1] * depth), (a[0] + n[0] * depth, a[1] + n[1] * depth)])
    right = (-edge.n[1], edge.n[0])               # a person facing the appliance: their right-hand side
    corners = sorted((edge.a, edge.b), key=lambda p: dot(p, right))
    left_c, right_c = corners
    width = edge.length

    def leaf(hinge, other):
        return sector(hinge, depth, ((other[0] - hinge[0]) / width, (other[1] - hinge[1]) / width), edge.n)
    if kind == "side-hinged-right":
        return leaf(right_c, left_c)
    if kind == "side-hinged-left":
        return leaf(left_c, right_c)
    if kind == "french":
        return unary_union([leaf(right_c, left_c), leaf(left_c, right_c)])
    return None


def check_door_conflicts(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("KIT-13")
    out: list[Finding] = []
    regions: dict[str, Polygon] = {}
    for f in ctx.fixtures:
        if f["kind"] not in APPLIANCE_DOORS or not ctx.in_kitchen(f) or ctx.shapes.get(f["id"]) is None:
            continue
        door = f.get("door")
        who = ctx.nice(f)
        if not isinstance(door, dict) or not door.get("type"):
            out.append(Finding("SKIP", "KIT-13", f"{who[0].upper() + who[1:]} has no door data (type and swing depth), so "
                               f"its door can't be checked.", [f["id"]], {"missing": "door"}, rule["source"]))
            continue
        if door["type"] == "none":
            continue
        if num(door.get("swing_depth")) is None:
            out.append(Finding("SKIP", "KIT-13", f"{who[0].upper() + who[1:]} has a {door['type']} door but no swing depth, "
                               f"so its door can't be checked.", [f["id"]], {"missing": "door.swing_depth"}, rule["source"]))
            continue
        region = door_region(ctx, f)
        if region is not None:
            regions[f["id"]] = region
    entry = {o["id"]: (o, ctx.swing_region(o)) for o in ctx.openings
             if o["kind"] == "door" and (o.get("swing") or {}).get("into") == "this-room"}
    bodies = [f for f in ctx.fixtures if f["kind"] in FLOOR_KINDS and ctx.shapes.get(f["id"]) is not None]
    seen: set[tuple[str, str]] = set()

    def report(a: dict, what: str, other_id: str, other_name: str, depth: float, severity: str) -> None:
        key = tuple(sorted((a["id"], other_id)))
        if key in seen:
            return
        seen.add(key)
        verb = "collides with" if severity == "ERROR" else "touches (within scan tolerance)"
        detail = f"The open door of {ctx.nice(a)} {verb} {other_name}{what}: overlap about {fmt(depth)}."
        out.append(Finding(severity, "KIT-13", detail, [a["id"], other_id],
                           rounded({"overlap_in": depth, "tolerance_in": ctx.tol}), rule["source"]))

    for fid, region in regions.items():
        a = ctx.items[fid]
        for other_id, other_region in regions.items():
            if other_id != fid:
                sev, depth = collision(region, other_region, ctx.tol)
                if sev:
                    report(a, " when both are open", other_id, f"the open door of {ctx.nice(ctx.items[other_id])}", depth, sev)
        for b in bodies:
            if b["id"] != fid:
                sev, depth = collision(region, ctx.shapes[b["id"]], ctx.tol)
                if sev:
                    report(a, "", b["id"], ctx.nice(b), depth, sev)
        for oid, (o, swing) in entry.items():
            if swing is not None:
                sev, depth = collision(region, swing, ctx.tol)
                if sev:
                    report(a, " when the door is open", oid, f"the swing of {ctx.opening_name(o)}", depth, sev)
    return out


# --------------------------------------------------------------------------- DOOR-01

def check_door_swings(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("DOOR-01")
    out: list[Finding] = []

    def add(sev: str, text: str, o: dict, it: dict, depth: float) -> None:
        tail = f": overlap about {fmt(depth)}." if sev == "ERROR" else \
            f", but only by {fmt(depth)}, within the {fmt(ctx.tol)} scan tolerance."
        out.append(Finding(sev, "DOOR-01", text + tail, [o["id"], it["id"]],
                           rounded({"overlap_in": depth, "radius_in": num(o["width"]), "tolerance_in": ctx.tol}),
                           rule["source"]))

    for o in ctx.openings:
        if o["kind"] != "door":
            continue
        name = ctx.opening_name(o)
        swing = o.get("swing") or {}
        if swing.get("into") not in ("this-room", "other-side") or swing.get("hinge") not in ("left", "right"):
            out.append(Finding("SKIP", "DOOR-01", f"The swing of {name} isn't recorded (which way it opens, which side "
                               f"it's hinged), so its arc can't be checked.", [o["id"]], {"missing": "swing"}, rule["source"]))
            continue
        region, geo = ctx.swing_region(o), ctx.opening_geometry(o)
        if region is None or geo is None:
            continue
        height = num(o.get("height")) or DEFAULT_DOOR_HEIGHT_IN
        # whose floor the arc sweeps: this room's, the room on the other side (when it's in the model), or outdoors
        host: Ctx | None = ctx
        if swing["into"] == "other-side":
            to = o.get("to")
            host = None if not to or to == "exterior" else ctx.other_room(o)
            if to and to != "exterior" and host is None:
                out.append(Finding("SKIP", "DOOR-01", f"{name[0].upper() + name[1:]} swings into {to}, which isn't in "
                                   f"the model, so its arc can't be checked.", [o["id"]], {"missing": "room"}, rule["source"]))

        def in_the_way(c: Ctx, it: dict) -> bool:
            z0, z1 = z_range(it)
            return c.shapes.get(it["id"]) is not None and z0 < height and (z1 is None or z1 > 0)
        if host is not None:
            where = "" if host is ctx else f" in {host.id}"
            for it in host.fixtures + host.objects:
                if in_the_way(host, it):
                    sev, depth = collision(region, host.shapes[it["id"]], ctx.tol)
                    if sev:
                        add(sev, f"The arc of {name} is blocked by {host.nice(it)}{where}", o, it, depth)
        # a fixture standing in the doorway blocks the door whichever way it opens
        near, far, _, n = geo
        threshold = Polygon([near, far, (far[0] + n[0] * 3, far[1] + n[1] * 3), (near[0] + n[0] * 3, near[1] + n[1] * 3)])
        for it in ctx.fixtures:
            if in_the_way(ctx, it) and not any(f.entities == [o["id"], it["id"]] for f in out):
                sev, depth = collision(threshold, ctx.shapes[it["id"]], ctx.tol)
                if sev and not (ctx.planned(it) or ctx.planned(o)):
                    # a fixture and a door that both exist today can't share the doorway: the model is off
                    out.append(Finding("INFO", "DOOR-01", f"In the model, {ctx.nice(it)} stands in the doorway of {name} "
                                       f"({fmt(depth)} deep){AS_BUILT_TAIL}.", [o["id"], it["id"]],
                                       rounded({"overlap_in": depth, "tolerance_in": ctx.tol, "planned": False}), rule["source"]))
                elif sev:
                    add(sev, f"{name[0].upper() + name[1:]} is blocked by {ctx.nice(it)} standing in the doorway", o, it, depth)
    return out


# --------------------------------------------------------------------------- GEOM-01

AS_BUILT_TAIL = "; the scan is probably off there (the scan review asks about it)"


def check_geometry(ctx: Ctx) -> list[Finding]:
    """No overlaps and nothing outside the outline. Between as-built items that is a data problem (INFO: the model is
    off); an ERROR needs at least one planned item (PLANNED_SRC), unless the overlap is within scan tolerance (INFO)."""
    rule = ctx.rule("GEOM-01")
    out: list[Finding] = []
    items = [it for it in ctx.fixtures + ctx.objects if ctx.shapes.get(it["id"]) is not None]

    def severity(sev: str, planned: bool) -> str:
        return sev if planned else "INFO"

    def up(text: str) -> str:
        return text[0].upper() + text[1:]
    for it in items:
        outside = max((Point(p).distance(ctx.poly) for p in coords_of(ctx.shapes[it["id"]])), default=0.0)
        if outside <= NOISE_IN:
            continue
        sev = "INFO" if outside <= ctx.tol else "ERROR"
        planned = ctx.planned(it)
        if not planned:
            detail = f"In the model, {ctx.nice(it)} sticks out of the room outline by {fmt(outside)}{AS_BUILT_TAIL}."
        else:
            tail = f" (within the {fmt(ctx.tol)} scan tolerance)" if sev == "INFO" else ""
            detail = f"{up(ctx.nice(it))} sticks out of the room outline by about {fmt(outside)}{tail}."
        out.append(Finding(severity(sev, planned), "GEOM-01", detail, [it["id"]],
                           rounded({"outside_in": outside, "tolerance_in": ctx.tol, "planned": planned}), rule["source"]))
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            ka, kb = a["kind"], b["kind"]
            if (ka, kb) in NESTED or (kb, ka) in NESTED or not z_overlap(a, b):
                continue
            seat = lambda x: x in ctx.objects and x["kind"] in SEATING
            tucks = lambda x, y: seat(x) and (y in ctx.fixtures and y["kind"] in ("island", "peninsula", "counter", "base-cabinet")
                                              or y in ctx.objects and any(t in y["kind"] for t in TABLES))
            if tucks(a, b) or tucks(b, a):
                continue                       # a stool or chair pulled in under a counter or table
            sev, depth = collision(ctx.shapes[a["id"]], ctx.shapes[b["id"]], ctx.tol)
            if sev is None:
                continue
            planned = ctx.planned(a) or ctx.planned(b)
            if not planned:
                detail = f"In the model, {ctx.nice(a)} and {ctx.nice(b)} overlap by {fmt(depth)}{AS_BUILT_TAIL}."
            else:
                tail = f" (within the {fmt(ctx.tol)} scan tolerance)" if sev == "INFO" else ""
                detail = f"{up(ctx.nice(a))} overlaps {ctx.nice(b)} by about {fmt(depth)}{tail}."
            out.append(Finding(severity(sev, planned), "GEOM-01", detail, [a["id"], b["id"]],
                               rounded({"overlap_in": depth, "tolerance_in": ctx.tol, "planned": planned}), rule["source"]))
    return out


# --------------------------------------------------------------------------- CIRC-01

def check_circulation(ctx: Ctx) -> list[Finding]:
    """CIRC-01: for each pair of doorways, the widest route between them. A route as wide as its narrower doorway
    (less the scan tolerance) is fine: a narrow door is KIT-04's business, not this rule's. When a route is
    narrower, the finding is the pinch point, once, named by what pinches it; the pairs whose routes pass through
    the same pinch (within 12 in of each other) are listed in that one finding."""
    rule = ctx.rule("CIRC-01")
    ways = []
    for o in ctx.openings:
        geo = ctx.opening_geometry(o)
        if o["kind"] in ("door", "passage") and geo is not None:
            ways.append((o, geo))
    if len(ways) < 2:
        return []
    limit = rule.get("ignore_above_in", LOW_Z_IN)
    blockers = [(it, ctx.shapes[it["id"]]) for it in ctx.fixtures + ctx.objects
                if ctx.shapes.get(it["id"]) is not None and z_range(it)[0] < limit]
    obstacles = unary_union([sh for _, sh in blockers])
    mouths = []
    for o, (near, far, u, n) in ways:
        width = math.dist(near, far)
        mid = ((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        outside = Polygon([near, far, (far[0] - n[0] * 60, far[1] - n[1] * 60), (near[0] - n[0] * 60, near[1] - n[1] * 60)])
        mouths.append((outside, Point(mid[0] + n[0] * 3, mid[1] + n[1] * 3), width))
    free = unary_union([ctx.poly] + [m[0] for m in mouths]).difference(obstacles)

    def part_at(w: float, point: Point):
        eroded = free.buffer(-(w / 2))
        parts = [g for g in (list(eroded.geoms) if hasattr(eroded, "geoms") else [eroded]) if not g.is_empty]
        return next((g for g in parts if g.buffer(0.01).covers(point)), None)

    def connected(a: int, b: int, w: float) -> bool:
        part = part_at(w, mouths[a][1])
        return part is not None and part.buffer(0.01).covers(mouths[b][1])

    sources: list[tuple[str, str, Any, Any]] = [("item", it["id"], it, sh) for it, sh in blockers]
    sources += [("wall", wid, w, LineString([w["from"], w["to"]])) for wid, w in ctx.walls.items()]
    tol = ctx.tol
    clusters: list[dict] = []
    for i in range(len(ways)):
        for j in range(i + 1, len(ways)):
            cap = min(mouths[i][2], mouths[j][2])           # no route is wider than its narrower doorway
            eff = {k: max(min(rule[k], cap - tol), 0.5) for k in ("min_in", "ideal_in")}
            if connected(i, j, eff["ideal_in"] - 0.25):      # (a quarter inch of search resolution)
                continue
            if not connected(i, j, 0.5):
                width = 0.0
            else:
                lo, hi = 0.5, eff["ideal_in"]
                for _ in range(12):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if connected(i, j, mid) else (lo, mid)
                width = lo
            # where it pinches: where the two sides fall apart one notch wider than the route can be
            w_fail = max(width + 0.3, 0.5)
            pa, pb = part_at(w_fail, mouths[i][1]), part_at(w_fail, mouths[j][1])
            if pa is not None and pb is not None and pa is not pb and not pa.equals(pb):
                p, q = nearest_points(pa, pb)
                pinch = Point((p.x + q.x) / 2, (p.y + q.y) / 2)
            else:
                pinch = Point((mouths[i][1].x + mouths[j][1].x) / 2, (mouths[i][1].y + mouths[j][1].y) / 2)
            cluster = next((c for c in clusters if c["pinch"].distance(pinch) < 12), None)
            if cluster is None:
                cluster = {"pinch": pinch, "width": width, "eff": eff, "pairs": [], "doors": {}}
                clusters.append(cluster)
            cluster["pairs"].append((ways[i][0]["id"], ways[j][0]["id"]))
            cluster["doors"].update({ways[i][0]["id"]: ways[i][0], ways[j][0]["id"]: ways[j][0]})
            if width < cluster["width"] or width == 0.0:
                cluster.update(pinch=pinch, width=width, eff=eff)

    out: list[Finding] = []
    for c in clusters:
        width, eff = round(c["width"], 1), c["eff"]
        severity = "ERROR" if width < eff["min_in"] else "WARN"
        key = "min_in" if severity == "ERROR" else "ideal_in"
        near = sorted(sources, key=lambda src: src[3].distance(c["pinch"]))[:2]
        names = [ctx.nice(src[2]) if src[0] == "item" else ctx.wall_ref(src[1]) for src in near]
        between = " and ".join(names)
        doors = ", ".join(ctx.opening_name(o) for o in sorted(c["doors"].values(), key=lambda o: o["id"]))
        what = (f"is blocked between {between}: nothing wider than {fmt(max(width, 0.5))} gets through"
                if severity == "ERROR" else f"narrows to {fmt(width)} between {between}")
        held = f" (the {fmt(rule[key])} line, held to the narrower doorway less {fmt(tol)})" if eff[key] < rule[key] else ""
        detail = (f"The walking route {what}, below the {fmt(eff[key])} {'minimum' if severity == 'ERROR' else 'ideal'}{held}. "
                  f"Routes between these doorways pass through it: {doors}.")
        values = {"clear_in": width, "min_in": eff["min_in"], "ideal_in": eff["ideal_in"],
                  "doorways": sorted(c["doors"]), "routes": [list(p) for p in c["pairs"]]}
        entities = sorted(c["doors"]) + [src[1] for src in near if src[0] == "item"]
        out.append(Finding(severity, "CIRC-01", detail, entities, rounded(values), value_source(rule, key)))
    return out


# --------------------------------------------------------------------------- WIN-01

def check_windows(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("WIN-01")
    out: list[Finding] = []
    for o in ctx.openings:
        if o["kind"] != "window":
            continue
        name = ctx.opening_name(o)
        if o.get("operable") is False:
            continue
        sill, head = num(o.get("sill")), num(o.get("head"))
        if o.get("operable") is None or sill is None or head is None:
            missing = "whether it opens" if o.get("operable") is None else "its sill and head heights"
            out.append(Finding("SKIP", "WIN-01", f"{name[0].upper() + name[1:]}: {missing} isn't recorded, so access to it "
                               f"can't be checked.", [o["id"]], {"missing": "operable" if o.get("operable") is None else "sill/head"},
                               rule["source"]))
            continue
        geo = ctx.opening_geometry(o)
        if geo is None:
            continue
        near, far, u, n = geo
        wall = ctx.walls[o["wall"]]
        w0 = wall["from"]
        s0, s1 = dot((near[0] - w0[0], near[1] - w0[1]), u), dot((far[0] - w0[0], far[1] - w0[1]), u)
        need = min(s1 - s0, rule.get("approach_width_in", 24))
        covers: list[tuple[float, dict]] = []
        high: list[tuple[float, float, float, dict]] = []      # (from, to along the wall, near face distance, item)
        reach: tuple[float, dict] | None = None
        unknown: list[dict] = []
        slack = rule.get("sill_slack_in", 1)
        for it in ctx.fixtures + ctx.objects:
            shape = ctx.shapes.get(it["id"])
            if shape is None:
                continue
            pts = [(dot((p[0] - w0[0], p[1] - w0[1]), u), dot((p[0] - w0[0], p[1] - w0[1]), n)) for p in coords_of(shape)]
            a, b = max(min(p[0] for p in pts), s0), min(max(p[0] for p in pts), s1)
            d_near, d_far = max(min(p[1] for p in pts), 0.0), max(p[1] for p in pts)
            if b - a < 1.0 or d_near > rule["ideal_in"] + rule.get("reach_over_max_in", 25):
                continue
            z0, z1 = z_range(it)
            if z0 >= head:
                continue
            if z1 is None:
                unknown.append(it)
            elif z1 > sill + slack and d_near <= rule.get("flush_in", 2.0) and b - a >= 1.0:
                covers.append((b - a, it))          # flush against the wall, in the glass: it covers part of the opening
            elif z1 > sill + slack:
                high.append((a, b, d_near, it))
            elif b - a >= min(need, 12.0) and (reach is None or d_far > reach[0]):
                reach = (d_far, it)
        for it in unknown:
            out.append(Finding("SKIP", "WIN-01", f"The height of {ctx.nice(it)} isn't recorded, so whether it blocks "
                               f"{name} can't be checked.", [o["id"], it["id"]], {"missing": "height"}, rule["source"]))
        for width_covered, it in covers:
            out.append(Finding("ERROR", "WIN-01", f"{ctx.nice(it)[0].upper() + ctx.nice(it)[1:]} covers {fmt(width_covered)} of "
                               f"{name}, flush against the wall between its sill and head, so that part of the window "
                               f"can't be opened or reached.", [o["id"], it["id"]],
                               rounded({"covered_in": width_covered, "sill_in": sill, "head_in": head}), rule["source"]))
        high.sort(key=lambda h: h[2])
        clear: float | None = None
        for k in range(len(high)):
            blocked = sorted((h[0], h[1]) for h in high[:k + 1] if h[2] <= high[k][2])
            stretch, cursor = 0.0, s0
            for a, b in blocked + [(s1, s1)]:
                stretch, cursor = max(stretch, a - cursor), max(cursor, b)
            if stretch < need - 0.01:
                clear = high[k][2]
                break
        if clear is not None:
            blocker = next(h[3] for h in high if h[2] == clear)
            severity, key = grade(rule, clear)
            severity = "WARN" if severity else None      # too little room to approach is a WARN; only a cover is an ERROR
            if severity:
                detail = (f"Access to {name}: {ctx.nice(blocker)} stands {fmt(clear)} in front of it and reaches above the "
                          f"sill, leaving {fmt(clear)} to approach it, below the {fmt(rule[key])} "
                          f"{'minimum' if clear < rule['min_in'] else 'ideal'}.")
                conf = lowest(conf_of(o.get("sill"), o.get("prov"), ctx.room["prov"]), ctx.conf(blocker))
                values = {"clear_in": clear, "min_in": rule.get("min_in"), "ideal_in": rule.get("ideal_in"), "confidence": conf}
                note = tolerance_note(rule, clear, conf, ctx.tol)
                if note:
                    detail += " " + note[0]
                    values["near_line_in"] = note[1]["near_line_in"]
                out.append(Finding(severity, "WIN-01", detail, [o["id"], blocker["id"]], rounded(values), value_source(rule, key)))
        elif reach is not None and reach[0] > rule.get("reach_over_max_in", 25):
            limit = rule.get("reach_over_max_in", 25)
            conf = lowest(ctx.conf(reach[1]), conf_of(o.get("sill"), o.get("prov"), ctx.room["prov"]))
            detail = (f"Access to {name}: it is behind {ctx.nice(reach[1])}, {fmt(reach[0])} deep, more than the "
                      f"{fmt(limit)} a person can comfortably reach over.")
            values = {"reach_in": reach[0], "reach_over_max_in": limit, "confidence": conf}
            probe = {"ideal_in": limit}
            note = tolerance_note(probe, reach[0], conf, ctx.tol)
            if note:
                detail += " " + note[0]
                values["near_line_in"] = note[1]["near_line_in"]
            out.append(Finding("WARN", "WIN-01", detail, [o["id"], reach[1]["id"]], rounded(values),
                               value_source(rule, "reach_over_max_in")))
    return out


# --------------------------------------------------------------------------- running

@dataclass
class Checker:
    rules: tuple[str, ...]
    kitchen_only: bool
    run: Callable[[Ctx], list[Finding]]


CHECKERS = [
    Checker(("KIT-01", "KIT-02", "KIT-03"), True, check_aisles),
    Checker(("KIT-04",), True, check_doorway_width),
    Checker(("KIT-13",), True, check_door_conflicts),
    Checker(("DOOR-01",), False, check_door_swings),
    Checker(("GEOM-01",), False, check_geometry),
    Checker(("CIRC-01",), False, check_circulation),
    Checker(("WIN-01",), False, check_windows),
]


def load_taped(model_dir: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    for path in sorted((model_dir / "measurements").glob("*.yaml")):
        try:
            data = load_yaml(path) or {}
        except (OSError, yaml.YAMLError):
            continue
        for chk in data.get("checks") or []:
            if isinstance(chk, dict) and isinstance(chk.get("target"), str) and isinstance(chk.get("value"), (int, float)):
                out[chk["target"]] = float(chk["value"])
    return out


def load_model(model_dir: Path) -> tuple[dict, dict[str, dict]]:
    if not model_dir.is_dir():
        raise DataError(f"model folder not found: {model_dir}")
    validators = build_validators()

    def read(path: Path, schema: str) -> dict:
        try:
            data = load_yaml(path)
        except (OSError, yaml.YAMLError) as exc:
            raise DataError(f"{path.relative_to(model_dir)}: can't read it ({exc.__class__.__name__})") from exc
        errors = sorted(validators[schema].iter_errors(data), key=lambda e: list(e.absolute_path))
        if errors:
            where = "/".join(str(p) for p in errors[0].absolute_path) or "top level"
            raise DataError(f"{path.relative_to(model_dir)}: doesn't match its schema at {where}; run validate.py")
        return data
    house_path = model_dir / "house.yaml"
    if not house_path.is_file():
        raise DataError(f"no house.yaml in {model_dir}")
    house = read(house_path, "house.schema.json")
    rooms: dict[str, dict] = {}
    for path in sorted((model_dir / "rooms").glob("*.yaml")):
        room = read(path, "room.schema.json")
        rooms[room["id"]] = room
    if not rooms:
        raise DataError(f"no rooms in {model_dir / 'rooms'}")
    return house, rooms


def check_room(room_id: str, house: dict, rooms: dict[str, dict], rules: dict[str, dict], taped: dict[str, float],
               tol: float) -> dict:
    ctx = Ctx(rooms[room_id], rooms, rules, house, taped, tol)
    findings: list[Finding] = []
    ran: list[str] = []
    for checker in CHECKERS:
        if checker.kitchen_only and ctx.kitchen is None:
            continue
        wanted = [r for r in checker.rules if r in rules]
        if not wanted:
            continue
        try:
            findings += [f for f in checker.run(ctx) if f.rule in rules]
        except (KeyError, TypeError, ValueError, ZeroDivisionError, shapely.errors.ShapelyError) as exc:
            raise DataError(f"{room_id}: couldn't run {'/'.join(wanted)} ({exc.__class__.__name__}: {exc})") from exc
        ran += wanted
    order = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda f: (order[f.severity], f.rule, f.detail))
    counts = {s.lower(): sum(1 for f in findings if f.severity == s) for s in SEVERITIES}
    return {"room": room_id, "findings": [asdict(f) for f in findings],
            "summary": {"errors": counts["error"], "warnings": counts["warn"], "info": counts["info"],
                        "skipped": counts["skip"], "rules_checked": ran}}


def run(model_dir: Path, rooms_wanted: list[str] | None = None, rules_dir: Path = DEFAULT_RULES_DIR,
        tol: float = DEFAULT_TOLERANCE_IN) -> list[dict]:
    """The per-room results (a list of {room, findings, summary}). Raises DataError for a usage or data problem."""
    rules = load_rules(Path(rules_dir))
    house, rooms = load_model(Path(model_dir))
    wanted = rooms_wanted or list(rooms)
    for rid in wanted:
        if rid not in rooms:
            raise DataError(f"room '{rid}' not found (rooms: {', '.join(rooms)})")
    taped = load_taped(Path(model_dir))
    return [check_room(rid, house, rooms, rules, taped, tol) for rid in wanted]


def to_text(results: list[dict]) -> str:
    lines: list[str] = []
    for res in results:
        if len(results) > 1:
            lines.append(f"# room: {res['room']}")
        lines += [f"{f['severity']} {f['rule']}: {f['detail']}" for f in res["findings"]]
        s = res["summary"]
        lines.append(f"# {res['room']}: {s['errors']} error(s), {s['warnings']} warning(s), {s['info']} info, "
                     f"{s['skipped']} skipped; checked {' '.join(s['rules_checked']) or 'nothing'}")
    return "\n".join(lines) + "\n"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        print(f"check_rules: {message}", file=sys.stderr)
        sys.exit(2)


def _tolerance(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("tolerance must be a finite number of inches, 0 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="Check a house model against the rule tables (SPEC §8).")
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--room", nargs="+", action="extend", metavar="ID", help="room(s) to check (default: every room)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--rules", type=Path, default=DEFAULT_RULES_DIR, metavar="DIR", help="rules folder (default: rules/)")
    ap.add_argument("--tolerance", type=_tolerance, default=DEFAULT_TOLERANCE_IN,
                    help="inches of scan tolerance (SPEC §4.4, default 1.0)")
    args = ap.parse_args(argv)
    try:
        results = run(args.model_dir, args.room, args.rules, args.tolerance)
    except DataError as exc:
        print(f"check_rules: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(results[0] if len(results) == 1 else results, indent=2))
    else:
        print(to_text(results), end="")
    return 1 if any(r["summary"]["errors"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
