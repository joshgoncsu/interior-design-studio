"""What the rules checker and the capture checklist must both decide, in one place (SPEC §8.2).

The checker (check_rules.py) imports this module and the capture checklist builds its missing-data items from it, so a
SKIP in the checker and the capture item that asks for its data are decided by the same code: the room's facts and rule
values (`RoomFacts`, `DEFAULTS`), the counter runs, which seat is at which side of which surface (KIT-12), whether a
side's knee space is recorded, which tall unit stands between two work centers (KIT-11) and what a microwave's landing
area depends on (KIT-15). It imports no rules code."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

import counters
from capture_checklist import compass, footprint, in_kitchen_scope, kitchen_fixtures, kitchen_scope
from facing import Edge, dot, front_edges_of, poly_edges
from validate import num

# Defaults for studio values that normally come from the rules files (a rules folder without them still works).
DEFAULTS = {"ignore_in": 0.25, "as_built_margin_in": 2.0, "facing_cutoff_deg": 10.0, "min_facing_overlap_in": 6.0,
            "lookahead_in": 72.0, "min_span_in": 12.0, "doorway_strip_in": 3.0, "nested_fraction": 0.9, "low_z_in": 30.0,
            "mouth_in": 60.0, "seed_in": 30.0, "pinch_group_in": 12.0, "reach_over_width_in": 12.0,
            # landing rules (KIT-05 to KIT-08, KIT-14, KIT-15): keyed by rule, "RULE.key"
            "KIT-05.landing_latch_side_in": 15.0, "KIT-05.landing_across_in": 15.0, "KIT-05.across_max_distance_in": 48.0,
            "KIT-06.landing_one_side_in": 12.0, "KIT-06.landing_other_side_in": 15.0, "KIT-06.island_behind_in": 9.0,
            "KIT-06.same_level_in": 1.0,
            "KIT-07.landing_one_side_in": 24.0, "KIT-07.landing_other_side_in": 18.0, "KIT-07.landing_min_depth_in": 16.0,
            "KIT-07.landing_height_min_in": 28.0, "KIT-07.landing_height_max_in": 45.0, "KIT-07.shared_extra_in": 12.0,
            "KIT-07.join_gap_in": 1.0,
            **{f"KIT-07.{k}": v for k, v in counters.VALUE_DEFAULTS.items()},      # the counter model's studio values: one source
            "KIT-08.min_width_in": 36.0, "KIT-08.min_depth_in": 24.0, "KIT-14.landing_in": 15.0,
            "KIT-14.across_max_distance_in": 48.0, "KIT-15.landing_in": 15.0,
            # seating and towers (KIT-11, KIT-12)
            "KIT-11.tall_min_in": 60.0, "KIT-11.full_depth_min_in": 20.0, "KIT-12.seat_reach_in": 24.0,
            "KIT-12.behind_default": "edge_past", "KIT-09.max_distance_to_sink_in": 36.0,
            "KIT-09.min_standing_space_in": 21.0, "KIT-10.max_sum_in": 312.0, "KIT-10.min_leg_in": 48.0, "KIT-10.max_leg_in": 108.0,
            "KIT-10.max_island_intrusion_in": 12.0, "KIT-12.width_per_seat_in": 24.0,
            "KIT-12.knee_depth_by_surface_height_in": {30: 18.0, 36: 15.0, 42: 12.0},
            "KIT-12.behind_seat_in": {"no_traffic": 32.0, "edge_past": 36.0, "walk_past": 44.0}}

LEN_EPS = 1e-6                            # float noise when comparing inches with a line (a pure tolerance, not policy)
SEATING = {"stool", "barstool", "bar-stool", "chair", "bench"}      # tucked under counters and tables: not obstacles
# Object kinds that are a table or desk to sit at: dining, kitchen and bar tables and desks. Not side, end, coffee, console or night
# tables. One list for KIT-12's surfaces and for GEOM-01's "a chair pulled in under a table".
SEAT_SURFACE_KINDS = ("table", "dining-table", "kitchen-table", "breakfast-table", "bar-table", "desk", "writing-desk", "work-desk")
LATCH_SIDE = {"side-hinged-left": "right", "side-hinged-right": "left"}    # as you face the appliance
NO_SIDE = ("drawer", "drop-down")         # a microwave with one of these has no handle side: counter above, below or beside it on either side counts
SIDE_KEY = {"north": "n", "east": "e", "south": "s", "west": "w"}
SURFACE_FIXTURES = ("island", "peninsula", "counter")
FRONT_SRC = {"owner", "proposal"}      # who may say which way a freestanding appliance faces
EITHER_SIDE = ("french", "drawer")        # a fridge with one of these doors can be reached from either side
COUNTER_TOP_IN = 36.0          # a fixture surface with no recorded height counts as counter height (as in the counter model)


# --------------------------------------------------------------------------- the room

class RoomFacts:
    """One room as the rules see it: shapes, walls, the kitchen's scope, the rule values. The checker's `Ctx` extends it; the
    capture checklist builds one with `RoomFacts(room, rule_table(rules_dir))`."""

    def __init__(self, room: dict, rules: dict[str, dict], taped: dict[str, float] | None = None):
        self.room, self.rules = room, rules
        self.taped = taped if taped is not None else {}
        self.id = room["id"]
        self.poly = Polygon(room["polygon"])
        self.walls = {w["id"]: w for w in room.get("walls", [])}
        self.openings = room.get("openings", [])
        self.fixtures = room.get("fixtures", [])
        self.objects = room.get("objects", [])
        self.shapes: dict[str, Polygon | None] = {
            it["id"]: footprint(it, self.walls, self.poly) for it in self.fixtures + self.objects}
        self.items = {it["id"]: it for it in self.fixtures + self.objects}
        self.kitchen, self.kitchen_zone_ids = kitchen_scope(room, self.poly)

    def src_of(self, item: dict) -> str | None:
        return (item.get("prov") or self.room["prov"]).get("src")

    def rule(self, rule_id: str) -> dict | None:
        return self.rules.get(rule_id)

    def value(self, rule_id: str, key: str) -> float:
        """A rule's value, else the default for that rule ("RULE.key"), else the general default."""
        rule = self.rules.get(rule_id) or {}
        if key in rule:
            return rule[key]
        return DEFAULTS[f"{rule_id}.{key}"] if f"{rule_id}.{key}" in DEFAULTS else DEFAULTS[key]

    @property
    def noise(self) -> float:
        return self.value("GEOM-01", "ignore_in")

    def in_kitchen(self, item: dict) -> bool:
        return in_kitchen_scope(item, self.shapes.get(item["id"]), self.kitchen, self.kitchen_zone_ids)


def rule_table(rules_dir) -> dict[str, dict]:
    """The rules by ID from the rules folder, without the checker's validation (a missing or odd file gives fewer rules; the
    values then come from DEFAULTS)."""
    from pathlib import Path
    import yamlio
    out: dict[str, dict] = {}
    for path in sorted(Path(rules_dir).glob("*.yaml")):
        try:
            data = yamlio.load(path)
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("rules"), list):
            for r in data["rules"]:
                if isinstance(r, dict) and isinstance(r.get("id"), str):
                    out.setdefault(r["id"], r)
    return out


def coords_of(geom) -> list[tuple[float, float]]:
    return [tuple(p) for p in shapely.get_coordinates(geom)]


def z_range(item: dict) -> tuple[float, float | None]:
    """Floor-to-top of an item: mount_height up to mount_height + height (None when the height isn't known)."""
    z0 = num(item.get("mount_height")) or 0.0
    h = num(item.get("height"))
    return z0, (z0 + h if h is not None else None)



def runs_of(ctx: RoomFacts) -> counters.Runs:
    """The room's counter runs, built once (shared by KIT-05 to KIT-08, KIT-14 and KIT-15)."""
    if not hasattr(ctx, "_runs"):
        keys = ("landing_min_depth_in", "landing_height_min_in", "landing_height_max_in", "join_gap_in", "attach_in",
                "corner_in", "set_in_fraction", "straight_joint_deg", "undercounter_drop_in", "height_slack_in")
        values = {k: ctx.value("KIT-07", k) for k in keys}
        values.update({"nested_fraction": ctx.value("GEOM-01", "nested_fraction"), "noise": ctx.noise,
                       "facing_cutoff_deg": ctx.value("KIT-01", "facing_cutoff_deg"),
                       "min_facing_overlap_in": ctx.value("KIT-01", "min_facing_overlap_in")})
        ctx._runs = counters.Runs(ctx.fixtures, ctx.shapes, ctx.walls, ctx.poly, values)
    return ctx._runs





def kitchen_items(ctx: RoomFacts, kind: str | None = None) -> list[dict]:
    return kitchen_fixtures(ctx.fixtures, ctx.shapes, ctx.kitchen, ctx.kitchen_zone_ids, kind)


def touching_groups(ctx: RoomFacts, items: list[dict]) -> list[list[dict]]:
    """Items whose footprints touch (within the counter model's join_gap_in) are one thing: an island scanned as several boxes
    is one island. Connected groups, in the order the items come."""
    gap = ctx.value("KIT-07", "join_gap_in")
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in itertools.combinations(range(len(items)), 2):
        if ctx.shapes[items[i]["id"]].distance(ctx.shapes[items[j]["id"]]) <= gap + LEN_EPS:
            parent[find(i)] = find(j)
    groups: dict[int, list[dict]] = {}
    for i, it in enumerate(items):
        groups.setdefault(find(i), []).append(it)
    return list(groups.values())


def union_shape(ctx: RoomFacts, group: list[dict], real: bool = False):
    """The footprint of a group of touching boxes as one polygon: the gaps between them closed, no vertex left at a joint. The
    boxes are grown by half the join gap (and a hair) so closing agrees with the grouping, which joins boxes within the gap.
    Boxes that touch only at a corner pinch off when the gaps are closed: seating keeps the grown union (never the convex
    hull), and with `real` (a leg's intrusion, which must not count a real edge as inside) the boxes' own union."""
    shapes = [ctx.shapes[i["id"]] for i in group]
    if len(shapes) == 1:
        return shapes[0]
    reach = ctx.value("KIT-07", "join_gap_in") / 2 + LEN_EPS
    grown = unary_union([s.buffer(reach, join_style=2) for s in shapes])
    merged = grown.buffer(-reach, join_style=2).simplify(ctx.noise)
    if isinstance(merged, Polygon):
        return merged
    if real:
        return unary_union(shapes)
    grown = grown.simplify(ctx.noise)
    return grown if isinstance(grown, Polygon) else max(grown.geoms, key=lambda g: g.area)


@dataclass
class Surface:
    items: list[dict]          # the touching boxes that make it up (an island scanned as several boxes is one surface)
    shape: Polygon
    edges: list[Edge]
    fixture: bool
    scoped: bool               # in the kitchen's scope


def seating_sides(ctx: RoomFacts, shape: Polygon, item: dict) -> list[Edge]:
    """The sides of a surface a person can sit at: its free edges, with consecutive ones that run the same way (within
    straight_joint_deg) and meet within join_gap_in of each other, plus what the turn between them opens up at the joint (a scan's two boxes a degree
    apart, or one inch out of line)
    merged into one side with its total length. An edge shorter than min_facing_overlap_in is no side of its own (it may
    still bridge two that merge)."""
    thr = math.cos(math.radians(ctx.value("KIT-07", "straight_joint_deg")))
    gap = ctx.value("KIT-07", "join_gap_in") + LEN_EPS
    short = ctx.value("KIT-01", "min_facing_overlap_in")
    edges = [e for e in front_edges_of(shape, item, ctx.walls, ctx.poly) if e.length >= short - LEN_EPS]

    def slack(c: Edge, e: Edge) -> float:
        # a turn between two boxes moves the end of the shorter one by up to its length x sin(turn): that much slack at the joint
        turn = math.sqrt(max(0.0, 1.0 - min(dot(c.t, e.t), 1.0) ** 2))
        return gap + min(c.length, e.length) * turn

    def joins(c: Edge, e: Edge) -> bool:
        return dot(c.t, e.t) >= thr and math.dist(c.b, e.a) <= slack(c, e)

    def slit(c: Edge, between: list[Edge], e: Edge) -> bool:
        """Edges that only line the narrow slit two boxes leave between them (a turn of a degree opens one a hair wider than the
        closing of the gaps reaches): no wider than the joint's slack, so they are no side."""
        pts = [q for x in between for q in (x.a, x.b)]
        spread = [dot(c.t, q) for q in pts]
        return bool(pts) and max(spread) - min(spread) <= slack(c, e) + LEN_EPS

    def merge(c: Edge, e: Edge) -> Edge:
        length = c.length + e.length
        t = (e.b[0] - c.a[0], e.b[1] - c.a[1])
        norm = math.hypot(*t) or 1.0
        n = (c.n[0] * c.length + e.n[0] * e.length, c.n[1] * c.length + e.n[1] * e.length)
        nn = math.hypot(*n) or 1.0
        return Edge(c.a, e.b, length, (n[0] / nn, n[1] / nn), (t[0] / norm, t[1] / norm))
    # the edges that only line a slit between two boxes are no side (round the polygon's start too): drop them
    n, dropped = len(edges), set()
    for i in range(n):
        for off in range(2, min(n, 6)):
            k = (i + off) % n
            between = [(i + m) % n for m in range(1, off)]
            if not dropped.intersection(between) and joins(edges[i], edges[k]) and slit(edges[i], [edges[m] for m in between], edges[k]):
                dropped.update(between)
                break
    edges = [e for i, e in enumerate(edges) if i not in dropped]
    # start at a real break between edges, so a side that runs through the polygon's first vertex is merged edge by edge
    start = next((i for i in range(len(edges)) if not joins(edges[i - 1], edges[i])), 0)
    edges = edges[start:] + edges[:start]
    sides: list[Edge] = []
    for e in edges:
        if sides and joins(sides[-1], e):
            sides[-1] = merge(sides[-1], e)
        else:
            sides.append(e)
    return sides


def seat_surfaces(ctx: RoomFacts) -> list[Surface]:
    """Every surface in the room seats can use, whatever zone it stands in, so a seat is assigned to the surface it is really at
    before the scope is applied: islands, peninsulas and counters (fixtures), tables and desks (objects). Boxes that touch are
    one surface; counters group only along one wall, islands and peninsulas together."""
    out: list[Surface] = []
    fixtures = [f for f in ctx.fixtures if f["kind"] in SURFACE_FIXTURES and ctx.shapes.get(f["id"]) is not None]
    keyed: dict[str, list[dict]] = {}
    for f in fixtures:
        keyed.setdefault(f"wall:{f.get('wall')}" if f["kind"] == "counter" else "free", []).append(f)
    objects = [o for o in ctx.objects if o["kind"] in SEAT_SURFACE_KINDS and ctx.shapes.get(o["id"]) is not None]
    for fixture, pools in ((True, list(keyed.values())), (False, [objects])):
        for pool in pools:
            for grp in touching_groups(ctx, pool):
                shape = union_shape(ctx, grp)
                out.append(Surface(grp, shape, seating_sides(ctx, shape, grp[0]), fixture, any(ctx.in_kitchen(i) for i in grp)))
    return out


def microwave_status(handle: str | None, under_ok: bool, lengths: dict, line: float, mode: str) -> tuple[str, dict]:
    zeros = {n: 0.0 for n in lengths}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    if mode == "latch":
        return ("pass" if (under_ok or handle in good) else "warn"), {**zeros, handle: 0.0 if under_ok else line}
    if mode == "none":                      # a drawer or drop-down door: counter beside it on either side will do
        need = {n: (0.0 if under_ok or any(v >= line - LEN_EPS for m, v in lengths.items() if m != n) else line) for n in lengths}
        return ("pass" if (under_ok or good) else "warn"), need
    return ("pass" if (under_ok or len(good) == len(lengths)) else "warn"), zeros







def seat_groups(ctx: RoomFacts, surfaces: list[Surface]) -> dict[tuple[int, int], list[dict]]:
    """KIT-12's seat assignment: each seat (SEATING kinds, any zone) within seat_reach_in of an edge goes to the nearest edge
    of the nearest surface among all the surfaces in the room (a chair at a dining table just outside the kitchen is not at a
    nearby island); only a surface in the kitchen's scope keeps its seats. Keys are (surface index, edge index)."""
    reach = ctx.value("KIT-12", "seat_reach_in")
    groups: dict[tuple[int, int], list[dict]] = {}
    for o in ctx.objects:
        if o["kind"] not in SEATING or ctx.shapes.get(o["id"]) is None:
            continue
        spot = Point(*o["position"])
        best = None
        for si, sf in enumerate(surfaces):
            for ei, e in enumerate(sf.edges):
                line = LineString([e.a, e.b])
                d = line.distance(spot)
                if d > reach + LEN_EPS:
                    continue
                near = line.interpolate(line.project(spot))
                front = dot(e.n, (spot.x - near.x, spot.y - near.y))      # how far in front of the side the seat is
                key = (round(d, 4), -round(front, 4), sf.items[0]["id"], ei)    # nearest; at a corner, the side it faces
                if best is None or key < best[0]:
                    best = (key, si, ei)
        if best is not None and surfaces[best[1]].scoped:      # the nearest surface in the room; only one in the kitchen is checked
            groups.setdefault((best[1], best[2]), []).append(o)
    return groups


def knee_boxes(ctx: RoomFacts, sf: Surface, e: Edge, seats: list[dict]) -> list[dict]:
    """The boxes of a surface whose overhang speaks for the knee space along a seating edge: those on the edge with a seat in
    front of them (all the boxes on the edge when none has)."""
    line = LineString([e.a, e.b])
    on = [i for i in sf.items if ctx.shapes[i["id"]].distance(line) <= max(ctx.noise, 1.0)] or [sf.items[0]]
    along = [dot((s["position"][0] - e.a[0], s["position"][1] - e.a[1]), e.t) for s in seats]
    fronted = []
    for i in on:
        span = [dot((x - e.a[0], y - e.a[1]), e.t) for x, y in coords_of(ctx.shapes[i["id"]])]
        if any(min(span) - LEN_EPS <= a <= max(span) + LEN_EPS for a in along):
            fronted.append(i)
    return fronted or on


def overhang_have(ctx: RoomFacts, item: dict, key: str) -> tuple[float | None, bool]:
    """(the knee space recorded on a side of a box, whether a tape check gave it): a taped `<id>.overhang.<key>` wins over the
    room file's `overhang`; None when neither says."""
    target = f"{item['id']}.overhang.{key}"
    if target in ctx.taped:
        return ctx.taped[target], True
    return num((item.get("overhang") or {}).get(key)), False


def overhang_instruction(side: str, seat_word: str) -> str:
    """How to measure a side's knee space, saying which side."""
    return (f"from the face of the cabinet under the countertop to the countertop's edge, on the {side} side, where the "
            f"{seat_word} are")


def seat_word_of(seats: list[dict]) -> str:
    """`stools` when the seats are all stools, else `seats`."""
    from names import kind_word, plural
    kinds = {s["kind"] for s in seats}
    return plural(kind_word(next(iter(kinds)))) if len(kinds) == 1 else "seats"


@dataclass
class KneeGap:
    surface: Surface
    edge: Edge
    seats: list[dict]
    side: str
    key: str
    boxes: list[dict]          # the boxes whose overhang would settle it; the first carries the tape target


def knee_gaps(ctx: RoomFacts) -> list[KneeGap]:
    """Seating sides in kitchen scope (a counter, island or peninsula, not a table) with seats and no recorded or taped overhang on
    that side: KIT-12's knee-space SKIPs, one per seating edge."""
    surfaces = seat_surfaces(ctx)
    out = []
    for (si, ei), seats in sorted(seat_groups(ctx, surfaces).items(),
                                  key=lambda kv: (surfaces[kv[0][0]].items[0]["id"], kv[1][0]["id"], kv[0][1])):
        sf = surfaces[si]
        if not sf.fixture:
            continue
        e = sf.edges[ei]
        side = compass(*e.n)
        key = SIDE_KEY[side]
        on = knee_boxes(ctx, sf, e, seats)
        if all(overhang_have(ctx, i, key)[0] is None for i in on):
            out.append(KneeGap(sf, e, seats, side, key, on))
    return out


# --------------------------------------------------------------------------- KIT-11: towers between work centers

@dataclass
class TowerHit:
    piece: Any
    unknown: bool              # its height isn't recorded (a SKIP)
    c1: dict
    c2: dict
    mates: list[str]


def tower_hits(ctx: RoomFacts, runs: counters.Runs) -> list[TowerHit]:
    """KIT-11: the tall, full-depth unit (one per bank of abutting units) that stands between two primary work centers of
    different kinds, whether or not its height is known."""
    tall_min, deep_min = ctx.value("KIT-11", "tall_min_in"), ctx.value("KIT-11", "full_depth_min_in")
    housed = ctx.value("KIT-07", "set_in_fraction")
    centers = [c for c in kitchen_items(ctx) if c["kind"] in ("sink", "range", "cooktop", "refrigerator")]
    word = {"sink": "sink", "range": "cooking surface", "cooktop": "cooking surface", "refrigerator": "refrigerator"}
    routes: dict[tuple[str, str], counters.Route | None] = {}
    towers: list[tuple[counters.Piece, bool]] = []                    # (piece, its height isn't recorded)
    for piece in runs.pieces.values():
        item = piece.item
        if item["kind"] in ("sink", "range", "cooktop") or piece.run is None or piece.run.kind != "wall" or not ctx.in_kitchen(item):
            continue
        if piece.depth < deep_min - LEN_EPS:
            continue
        unknown = piece.top is None and item["kind"] != "refrigerator"
        if piece.top is not None and piece.top < tall_min - LEN_EPS:
            continue
        if unknown and item["kind"] not in ("tall-cabinet", "pantry", "freezer"):
            continue
        towers.append((piece, unknown))
    kept = []
    for piece, unknown in towers:
        area = piece.shape.area
        if any(q is not piece and area > 0 and q.shape.intersection(piece.shape).area >= housed * area - LEN_EPS
               and (q.shape.area > area + LEN_EPS or (abs(q.shape.area - area) <= LEN_EPS and q.id < piece.id))
               for q, _ in towers):
            continue                                                  # housed in a bigger tower (a wall oven in its cabinet)
        kept.append((piece, unknown))
    # units that abut (within join_gap_in) are one bank: one WARN, naming the first of them that stands between two centers
    gap = ctx.value("KIT-07", "join_gap_in") + LEN_EPS
    parent = list(range(len(kept)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in itertools.combinations(range(len(kept)), 2):
        if kept[i][0].shape.distance(kept[j][0].shape) <= gap:
            parent[find(i)] = find(j)
    banks: dict[int, list[tuple[counters.Piece, bool]]] = {}
    for i, entry in enumerate(kept):
        banks.setdefault(find(i), []).append(entry)
    def inside_end(piece: counters.Piece, c1: dict, c2: dict) -> bool:
        """The unit's centre lies inside one of the two end items (a unit set into the sink's own counter is not between)."""
        centre = piece.shape.centroid
        return any(ctx.shapes[c["id"]].contains(centre) for c in (c1, c2))
    hits: list[TowerHit] = []
    for bank in sorted((sorted(b, key=lambda e: e[0].id) for b in banks.values()), key=lambda b: b[0][0].id):
        hit = None
        for piece, unknown in bank:
            found = None
            for i, c1 in enumerate(centers):
                for c2 in centers[i + 1:]:
                    if piece.item in (c1, c2) or word[c1["kind"]] == word[c2["kind"]]:
                        continue
                    key = (c1["id"], c2["id"])
                    if key not in routes:
                        routes[key] = runs.route(c1, c2)
                    route = routes[key]
                    if (route is not None and runs.position(route, piece) == "between" and not inside_end(piece, c1, c2)
                            and (found is None or route.length < found[0])):
                        found = (route.length, c1, c2)
            if found is not None:
                hit = (piece, unknown, found)
                break
        if hit is None:
            continue
        piece, unknown, (_, c1, c2) = hit
        hits.append(TowerHit(piece, unknown, c1, c2, [q.id for q, _ in bank if q is not piece]))
    return hits


# --------------------------------------------------------------------------- KIT-15: what a microwave's landing area depends on

@dataclass
class MicrowaveRead:
    sides: dict | None          # None: the microwave stands in no run
    missing: str | None         # "mount_height" when it isn't recorded (a SKIP)
    under: Any = None
    door: str | None = None
    handle: str | None = None
    lengths: dict | None = None
    good: list | None = None
    mode: str = ""
    status: str = ""
    need: dict | None = None
    assume: list | None = None
    undecided: bool = False     # the verdict depends on a door type that isn't known (a SKIP)


def read_microwave(ctx: RoomFacts, runs: counters.Runs, item: dict) -> MicrowaveRead:
    """KIT-15's reading of a microwave: its sides and the counter above or below it, and how far the answer depends on the door
    type (`undecided`: the door type doesn't say which side is the handle's and a side with 15 in is not all there is)."""
    line = ctx.value("KIT-15", "landing_in")
    sides = runs.sides(item)
    if sides is None:
        return MicrowaveRead(None, None)
    if num(item.get("mount_height")) is None:
        return MicrowaveRead(sides, "mount_height")
    under = runs.under(item)
    under_ok = under.length >= line - LEN_EPS
    door = (item.get("door") or {}).get("type")
    handle = LATCH_SIDE.get(door)
    lengths = {s.name: s.length for s in sides.values()}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    mode = "latch" if handle in sides else "none" if door in NO_SIDE else "unknown"
    if mode == "unknown":
        picks = [microwave_status(n, under_ok, lengths, line, "latch") for n in lengths]
        status, need = microwave_status(None, under_ok, lengths, line, "unknown")
        return MicrowaveRead(sides, None, under, door, handle, lengths, good, mode, status, need,
                             [nd for _, nd in picks], status == "warn" and bool(good))
    status, need = microwave_status(handle, under_ok, lengths, line, mode)
    return MicrowaveRead(sides, None, under, door, handle, lengths, good, mode, status, need, [need])


# --------------------------------------------------------------------------- KIT-05: a refrigerator's landing area

def appliance_front(ctx: RoomFacts, item: dict) -> Edge | None:
    """The edge an appliance's door opens from: its front along a wall, else (freestanding) the edge facing
    where `rotation` points it (at rotation 0 the front faces plan south, -y; rotation is counterclockwise).
    None when it stands free and no rotation is recorded by the owner or a proposal (not by a scan)."""
    edges = poly_edges(ctx.shapes[item["id"]])
    if item.get("wall") in ctx.walls:
        return front_edges_of(ctx.shapes[item["id"]], item, ctx.walls, ctx.poly)[0]
    rot = item.get("rotation")
    if not isinstance(rot, (int, float)) or isinstance(rot, bool):
        return None
    if ctx.src_of(item) not in FRONT_SRC:        # a scanner folds rotations into (-90, 90], so it can't tell front from back
        return None
    r = math.radians(rot)
    face = (math.sin(r), -math.cos(r))
    return max(edges, key=lambda e: dot(e.n, face))


def best_across(ctx: RoomFacts, runs: counters.Runs, item: dict, rule: dict, minimum: float):
    """(an across surface with at least `minimum` of frontage or None, the longest frontage found, front known)."""
    edge = appliance_front(ctx, item)
    if edge is None:
        return None, 0.0, False
    found = runs.across(item, edge, ctx.value(rule["id"], "across_max_distance_in"))
    longest = max((a.length for a in found), default=0.0)
    return next((a for a in found if a.length >= minimum - LEN_EPS), None), longest, True


def fridge_status(mode: str, latch: str | None, lengths: dict, line: float, elsewhere: bool) -> tuple[str, dict]:
    """(status, need per side) of a fridge whose latch side is known (mode latch), or either side will do."""
    zeros = {n: 0.0 for n in lengths}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    if elsewhere:
        return "pass", zeros
    if mode == "latch":
        return ("pass" if latch in good else "warn"), {**zeros, latch: line}
    need = {n: (0.0 if any(v >= line - LEN_EPS for m, v in lengths.items() if m != n) else line) for n in lengths}
    return ("pass" if good else "warn"), need


@dataclass
class FridgeRead:
    """KIT-05's reading of a refrigerator. `status` is pass, warn or mixed (the verdict depends on which side the handle is
    on, and the recorded door type doesn't say: the checker SKIPs)."""
    door: str | None
    latch: str | None
    mode: str
    status: str
    need: dict
    assume: list
    across: Any
    longest: float
    front_known: bool
    low: bool

    @property
    def undecided(self) -> bool:
        return self.status == "mixed"


def read_fridge(ctx: RoomFacts, runs: counters.Runs, item: dict, rule: dict) -> FridgeRead | None:
    """None when the fridge isn't in a run (no sides to measure)."""
    rid = rule["id"]
    line, across_in = ctx.value(rid, "landing_latch_side_in"), ctx.value(rid, "landing_across_in")
    sides = runs.sides(item)
    if sides is None:
        return None
    door = (item.get("door") or {}).get("type")
    under = runs.under(item)
    across, longest, front_known = best_across(ctx, runs, item, rule, across_in)
    elsewhere = under.length >= line - LEN_EPS or across is not None
    top = z_range(item)[1]
    low = top is not None and top <= ctx.value("KIT-07", "landing_height_max_in")      # an undercounter fridge: no latch rule
    latch = LATCH_SIDE.get(door)
    mode = "either" if low else "latch" if latch in sides else "either" if door in EITHER_SIDE else "unknown"
    lengths = {s.name: s.length for s in sides.values()}
    if mode == "unknown":
        picks = [fridge_status("latch", n, lengths, line, elsewhere) for n in lengths]
        statuses = {st for st, _ in picks}
        status = "pass" if statuses == {"pass"} else "warn" if statuses == {"warn"} else "mixed"
        need = {n: 0.0 for n in lengths}
        assume = [nd for _, nd in picks]
    else:
        status, need = fridge_status(mode, latch, lengths, line, elsewhere)
        assume = [need]
    return FridgeRead(door, latch, mode, status, need, assume, across, longest, front_known, low)
