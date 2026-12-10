"""The counter model (SPEC §8.2, KIT-05 to KIT-11, KIT-14, KIT-15; later the capture checklist).

Pure geometry over (fixtures, footprints, walls, room outline, values). It imports no rules code: `check_rules`
imports this module, never the other way round. Every policy number comes in through `values` (the rules files);
the few pure numeric tolerances that stay here are named in the constants below.

PIECES. Every fixture with a footprint is a piece. A piece is
  * a LANDING SURFACE when its kind is base-cabinet, counter, dishwasher, wine-cooler, island or peninsula, its top
    (mount_height + height, mount 0 when missing) lies within [landing_height_min_in, landing_height_max_in] (a height
    that isn't recorded counts as counter height), and it is at least landing_min_depth_in deep;
  * left out of the runs when it hangs on the wall: a mount_height above landing_height_max_in, a wall cabinet or a
    hood, a microwave with no recorded mount_height (its own rule says so);
  * otherwise a BLOCKER: anything else standing on the floor (range, cooktop, sink, refrigerator, freezer, wall-oven,
    tall-cabinet, pantry, a counter that is too shallow or too tall, ...). A blocker cuts its interval out of the
    landing pieces it overlaps, except a piece that sits over it (the piece's bottom is at or above the blocker's top
    less height_slack_in: a counter slab over an undercounter oven; never over a sink or cooktop, which cut whatever
    height is recorded) and an UNDERCOUNTER unit: a blocker (not a sink, cooktop or range) whose top is more than
    undercounter_drop_in below the top of a landing piece that it is set into or that touches it on either side (whatever
    is on its other side), or below one on each side; a chain of such units between counters is carried whole. Such a
    unit carries the run through, like a dishwasher, but a sink, cooktop or range standing over it still cuts it.

PLACEMENT. A fixture is placed by `wall` + `offset`, or by `position` + `rotation` with `wall` only as a tag (scan
imports do the latter, often a degree or so off the wall), so `offset` is never read. A piece is projected onto its
wall's line: its interval [s0, s1] (s from the wall's `from` point) comes from its centre and the length of the
rectangle's side that runs along the wall, and its depth is the other side, so a piece turned a degree off the wall
gives the same interval and depth within 0.1 in. `front` is how far the front face stands from the wall line.
Every wall's run is built from every footprint that crosses that wall's counter band (the strip from the wall line out
to the run's front line), not only the pieces tagged to it: a landing piece tagged to the return wall that stands in
the corner counts in both runs (clipped to the band, and only when it is at least landing_min_depth_in deep there), and
a blocker on the return wall that reaches the band (or stands within join_gap_in of the run's front line) shortens the
run in front of it. So a corner piece counts the same whichever wall it is tagged to. Untagged non-landing pieces go to
the wall they stand within attach_in of, or to the island or peninsula they sit in (at least nested_fraction of the
footprint inside it, set_in_fraction for a sink, cooktop or range); an undercounter unit that touches an island's end or side
(within join_gap_in) joins its run.

RUNS. A wall run is the landing intervals in the band, merged when the gap between neighbours is at most join_gap_in (the
gap is part of the frontage), minus the blockers' intervals. A freestanding run is an island, a peninsula or a landing
piece with no wall tag; landing pieces that are collinear (axes within straight_joint_deg, centre lines within a quarter
of the shallower piece) and touch within join_gap_in form one run (a scan's island of several boxes), and a blocker that
touches two such groups, in line (a sink or cooktop between them), joins them. A run goes along the longer side of its
footprint; its two ends are named by compass. A peninsula's run does not join the wall run it touches.

CORNERS. Two walls meet when an endpoint of one is within corner_in of an endpoint of the other. An inside joint chains
round: a stretch on wall A that reaches it continues onto wall B when A's last landing piece and B's first are within
join_gap_in of each other (or overlap; that also means both reach the other's front line). A wall that holds nothing but a copy of the piece A's stretch ends with, and where the walk goes
no further, makes no corner (a wall with no counter of its own); a short wall between two counters (a split wall) does. A short
wall that is a real corner and holds no counter of its own (a chamfer) is skipped: the frontage goes along the front faces of the
two counters and turns where the outer walls' front lines cross in plan, with no clip of its own; counters that don't meet
across it (end pieces more than join_gap_in apart) make no corner and never chain through its copies. Limits: a chamfer under
about 16 in that holds a counter of its own, and two chamfers in a row, are not handled. Frontage is measured along the front faces, clipped where they cross: at interior angle theta the front line of B
(depth d_b) crosses A's front line (depth d_a) at (d_b + d_a cos theta) / sin theta along A from the corner, and
symmetrically along B; the clip is capped at (d_a + d_b) tan((180 - theta) / 2) beyond 90 degrees, so a depth step at a
nearly straight joint clips a few inches, never the far crossing of two nearly parallel lines. The clip tends to 0 as theta
tends to 180. A joint within straight_joint_deg of 180 is clipped the same way but is not a corner for the corner flag
(Side.corner) or for straight() (KIT-08); an outward bend (theta over 180) within straight_joint_deg continues the run with
no clip, a sharper one never chains (a cliff at the limit). Gaps at a joint count as frontage, as in a straight run. A chain
may pass several corners (a U) but never revisits a wall.

A SPLIT WALL. An item that straddles, or ends within join_gap_in of, the end of its wall piece, on a joint within
straight_joint_deg of a straight line, looks for counter on the next wall piece from its back edge (the part within attach_in of the wall line)
projected onto it, so the front corner of an item bent off the wall doesn't shift the reading.

Known limits: a peninsula's run does not join the wall run it touches; a piece turned more than a few degrees from its wall
is read by its centre and sides only; a stretch that faces an item is measured by its whole straight length, not by the
part that faces; a landing piece in a different level run is only compared on a cooking surface's level (KIT-06).

API (one place for the logic). `Runs(fixtures, shapes, walls, poly, values)` is built once per room.
  sides(item, level=None)   {"left": Side, "right": Side} as you face the wall (the convention of names.py), in reading
                            order, or, for an item in a freestanding run, {"west end": Side, "east end": Side}; None when
                            the item stands in no run. `level=(top, above, below)` counts only landing pieces whose known
                            top is at most `above` over `top` and at most `below` under it (`below` may be infinite); a
                            dishwasher or wine cooler takes the level of the landing piece beside it.
  under(item)               Under: landing frontage directly over (an item at or below counter height) or under (a hung
                            item) its own span, after the run has been cut by blockers
  across(item, edge, max_distance)  list of Across: landing surfaces whose front faces `edge` within max_distance
  straight(item, side, first_in)    Straight: the continuous frontage on a side without a corner, and the smallest depth
                                    of the pieces in its first `first_in` inches
  behind(item, front)       (inches of countertop behind a cooking surface set in an island or peninsula, host piece) or None
  placed(item)   Placed: the run an item stands in, its interval along it, its depth and how far its front stands from the
                 wall line (0 in a freestanding run), or None when it stands in no run
  distance(a, b) frontage distance between the nearest edges of two items on one run (along the run) or one chain through
                 corners (along the front faces), else None
  route(a, b)    Route: the walk from one wall item to another along the shortest chain of wall runs joined at corners
                 where the pieces at the corner meet (a Leg per run), or None; position(route, piece) says whether a piece
                 stands strictly between the two ends ("between"), in the corner square of a corner the route turns
                 ("corner", a recessed corner unit, whichever wall it is tagged to) or neither (None)
  wall_of(item)  the wall an item stands against by where it stands (never its tag), or None
  side_name(run, going)  "left" or "right" (as you face the wall), or the compass end, for going "high" or "low"
`values` holds landing_min_depth_in, landing_height_min_in, landing_height_max_in, join_gap_in, nested_fraction,
set_in_fraction, attach_in, corner_in, straight_joint_deg, undercounter_drop_in, height_slack_in, facing_cutoff_deg,
min_facing_overlap_in and noise."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import combinations

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from capture_checklist import compass
from facing import Edge, facing_between, front_edges_of
from validate import num

LANDING_KINDS = {"base-cabinet", "counter", "dishwasher", "wine-cooler", "island", "peninsula"}
FREE_KINDS = {"island", "peninsula"}
ALWAYS_HUNG = {"wall-cabinet", "hood"}
SET_IN = {"sink", "cooktop"}            # set into a counter: they cut it, whatever their height
BODY_ONLY = {"dishwasher", "wine-cooler"}   # scans record the body, not the countertop over it
CUTS = SET_IN | {"range"}               # what cuts even a carried unit (a range never carries)
# Pure numeric tolerances that stay in code (not policy):
EPS = 1e-6                              # float noise when comparing inches
PARALLEL_COS = 0.7                      # across(): a front edge within about 45 degrees of a run's axis runs along it
MIN_CLIP_AREA = 0.05                    # square inches: a clip of a piece to a band smaller than this is a touch, not an overlap
LATERAL_FRACTION = 0.25                 # freestanding pieces are collinear when their centre lines are this close (x depth)


VALUE_DEFAULTS = {"attach_in": 3.0, "corner_in": 1.0, "set_in_fraction": 0.5, "straight_joint_deg": 10.0,
                  "undercounter_drop_in": 1.0, "height_slack_in": 1.0}


# --------------------------------------------------------------------------- results

@dataclass
class Side:
    name: str                 # "left", "right", or "west end" ...
    length: float             # frontage in inches, through corners
    pieces: list[str]         # ids of the landing pieces used, outward from the item
    corner: bool              # went round a corner
    next_item: str | None     # id of the blocking item that ended the stretch; None at a wall end or a gap
    span: tuple = ()          # the stretches walked (run key, index): the identity of the shared stretch
    lead: bool = False        # the left (or low) side in reading order


@dataclass
class Under:
    length: float
    pieces: list[str]


@dataclass
class Across:
    length: float             # the surface's continuous (straight) frontage
    gap: float                # face to face
    pieces: list[str]


@dataclass
class Straight:
    length: float
    min_depth: float          # the smallest depth among the pieces in the first N inches (0 with no counter)
    pieces: list[str]


@dataclass
class Placed:
    run: "Run"
    s0: float
    s1: float
    depth: float              # the item's own depth (the shorter side of a freestanding item)
    front: float              # wall runs: how far the front face stands from the wall line; 0 for a freestanding run


@dataclass
class Leg:
    """The part of one wall run a route walks: from `lo` to `hi` (s along the run)."""
    run: "Run"
    lo: float
    hi: float


@dataclass
class Route:
    legs: list[Leg]
    length: float             # inches walked along the walls, to choose the shortest of several routes


@dataclass(eq=False)
class Piece:
    id: str
    item: dict
    shape: Polygon
    kind: str
    z0: float
    top: float | None
    landing: bool = False
    blocking: bool = False
    ok: bool = True           # at the level asked for (see Runs.sides(level=...))
    carried: bool = False     # an undercounter unit the run passes through
    depth: float = 0.0        # own depth: across the wall, or the shorter side of a freestanding piece
    front: float = 0.0        # distance from the wall line to the front face
    run: "Run | None" = None
    s0: float = 0.0
    s1: float = 0.0


@dataclass(eq=False)
class Stretch:
    s0: float
    s1: float
    pieces: list[Piece]


@dataclass(eq=False)
class Joint:
    run: "Run"
    end: str                  # "low" or "high" end of that wall
    sin: float
    cos: float                # of the interior angle
    straight: bool            # within straight_joint_deg of a straight line: not a corner for the corner flag and KIT-08
    theta: float = 90.0       # the interior angle in degrees


@dataclass(eq=False)
class Run:
    key: str
    kind: str                 # "wall" or "free"
    origin: tuple[float, float]
    u: tuple[float, float]
    length: float
    n: tuple[float, float] | None = None       # inward normal of a wall
    width: float = 0.0                         # freestanding: the shorter side
    left_is_high: bool = True
    members: list[Piece] = field(default_factory=list)      # freestanding: the landing pieces that make it up
    pieces: list[Piece] = field(default_factory=list)
    blockers: list[Piece] = field(default_factory=list)
    stretches: list[Stretch] = field(default_factory=list)

    def point(self, s: float, d: float = 0.0) -> tuple[float, float]:
        n = self.n or (0.0, 0.0)
        return (self.origin[0] + self.u[0] * s + n[0] * d, self.origin[1] + self.u[1] * s + n[1] * d)

    def band(self, depth: float) -> Polygon:
        return Polygon([self.point(0), self.point(self.length), self.point(self.length, depth), self.point(0, depth)])

    def cap(self, s: float, depth: float) -> LineString:
        """The line across a run at `s`: from the wall to `depth` in front of it, or across the whole freestanding run."""
        if self.kind == "wall":
            return LineString([self.point(s), self.point(s, depth)])
        p = (-self.u[1], self.u[0])
        c = self.point(s)
        return LineString([(c[0] - p[0] * self.width / 2, c[1] - p[1] * self.width / 2),
                           (c[0] + p[0] * self.width / 2, c[1] + p[1] * self.width / 2)])


# --------------------------------------------------------------------------- geometry helpers

def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1]


def rect(shape: Polygon):
    """(centre, (unit, length) of one side, (unit, length) of the other) of a footprint's bounding rectangle."""
    mrr = shape.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)[:4]
    out = []
    for a, b in ((c[0], c[1]), (c[1], c[2])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        out.append(((dx / length, dy / length), length))
    centre = mrr.centroid
    return (centre.x, centre.y), out[0], out[1]


def _interval(shape: Polygon, origin, u, n=None):
    """(s0, s1, own depth, front) of a footprint along a line: the centre and the side that runs along it."""
    centre, side0, side1 = rect(shape)
    (a0, l0), (a1, l1) = side0, side1
    if abs(_dot(a0, u)) >= abs(_dot(a1, u)):
        along, la, across, lb = a0, l0, a1, l1
    else:
        along, la, across, lb = a1, l1, a0, l0
    rel = (centre[0] - origin[0], centre[1] - origin[1])
    c_s = _dot(rel, u)
    half = la * abs(_dot(along, u)) / 2
    front = 0.0
    if n is not None:
        front = _dot(rel, n) + lb * abs(_dot(across, n)) / 2
    return float(c_s - half), float(c_s + half), float(lb), float(front)


def _subtract(segs: list[tuple[float, float]], cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    for c0, c1 in sorted(cuts):
        nxt = []
        for a, b in segs:
            if c1 <= a + EPS or c0 >= b - EPS:
                nxt.append((a, b))
                continue
            if c0 > a + EPS:
                nxt.append((a, c0))
            if c1 < b - EPS:
                nxt.append((c1, b))
        segs = nxt
    return segs


def _union_length(segs: list[tuple[float, float]]) -> float:
    total, end = 0.0, -math.inf
    for a, b in sorted(segs):
        if b <= end:
            continue
        total += b - max(a, end)
        end = b
    return total


def _coords(geom) -> list[tuple[float, float]]:
    return [tuple(p) for p in shapely.get_coordinates(geom)]


def _aligned(a: Piece, b: Piece, thr_deg: float) -> bool:
    """Two freestanding pieces are collinear: some side of each is parallel to some side of the other within thr_deg and
    their centre lines are close."""
    ca, a0, a1 = rect(a.shape)
    cb, b0, b1 = rect(b.shape)
    for ua, _ in (a0, a1):
        for ub, _ in (b0, b1):
            cross = abs(ua[0] * ub[1] - ua[1] * ub[0])
            if math.degrees(math.asin(min(1.0, cross))) <= thr_deg and _dot(ua, ub) != 0:
                rel = (cb[0] - ca[0], cb[1] - ca[1])
                lateral = abs(rel[0] * -ua[1] + rel[1] * ua[0])
                if lateral <= LATERAL_FRACTION * min(a.depth, b.depth) + EPS:
                    return True
    return False


# --------------------------------------------------------------------------- the model

class Runs:
    def __init__(self, fixtures: list[dict], shapes: dict, walls: dict, poly: Polygon, values: dict, level=None):
        values = {**VALUE_DEFAULTS, **values}
        self.v = values
        self.walls = walls
        self.poly = poly
        self.shapes = shapes
        self.level = level
        self._ctor = (fixtures, shapes, walls, poly, values)
        self._levels: dict = {}
        self.gap = values["join_gap_in"]
        self.slack = values["height_slack_in"]
        self.drop = values["undercounter_drop_in"]
        self.frac = values["nested_fraction"]
        self.pieces: dict[str, Piece] = {}
        self.wall_runs: dict[str, Run] = {}
        self.free_runs: list[Run] = []
        self._placed: dict[str, tuple | None] = {}
        self.depths: dict[str, float] = {}
        for wid, w in walls.items():
            self.wall_runs[wid] = self._wall_run(wid, w)
        self.corners = self._find_corners()
        self._classify(fixtures)
        self._assign()
        for run in [*self.wall_runs.values(), *self.free_runs]:
            self._stretches(run)
        self.blockers = [p for p in self.pieces.values() if p.blocking and not p.carried]

    # -- building
    def _wall_run(self, wid: str, w: dict) -> Run:
        (ax, ay), (bx, by) = w["from"], w["to"]
        length = math.hypot(bx - ax, by - ay)
        if length < EPS:
            return Run(f"wall:{wid}", "wall", (ax, ay), (1.0, 0.0), 0.0, (0.0, 1.0))
        u = ((bx - ax) / length, (by - ay) / length)
        n = (-u[1], u[0])
        mid = ((ax + bx) / 2, (ay + by) / 2)
        if not self.poly.contains(Point(mid[0] + n[0] * 2, mid[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        left = (n[1], -n[0])                    # facing the wall from inside, left is the turn of -n to the left
        return Run(f"wall:{wid}", "wall", (ax, ay), u, length, n, left_is_high=_dot(left, u) > 0)

    def _classify(self, fixtures: list[dict]) -> None:
        v = self.v
        for it in fixtures:
            shape = self.shapes.get(it["id"])
            if shape is None:
                continue
            kind = it["kind"]
            mount = num(it.get("mount_height"))
            z0 = mount or 0.0
            h = num(it.get("height"))
            if kind in ALWAYS_HUNG or z0 > v["landing_height_max_in"] + EPS or (kind == "microwave" and mount is None):
                continue
            top = z0 + h if h is not None else None
            p = Piece(it["id"], it, shape, kind, z0, top)
            if self.level is not None and top is not None and (top - self.level[0] > self.level[1] + EPS or self.level[0] - top > self.level[2] + EPS):
                p.ok = False
            self.pieces[it["id"]] = p

    def _top_ok(self, p: Piece) -> bool:
        return p.top is None or self.v["landing_height_min_in"] - EPS <= p.top <= self.v["landing_height_max_in"] + EPS

    def _inside(self, inner: Piece, host: Piece) -> bool:
        a = inner.shape.area
        frac = self.v["set_in_fraction"] if inner.kind in CUTS else self.frac
        return a > 0 and inner.shape.intersection(host.shape).area >= frac * a - EPS

    def _touching_host(self, p: Piece, thr: float) -> Run | None:
        """The freestanding run an undercounter unit touches (within join_gap_in of a landing piece that stands more than
        undercounter_drop_in above it), when the unit is not against a wall: it joins that run, set against its end or side."""
        if p.kind in CUTS or p.top is None or p.item.get("wall") in self.walls or self._near_wall(p, thr) is not None:
            return None
        return next((r for r in self.free_runs for m in r.members if m.top is not None and m.top - p.top > self.drop + EPS
                     and p.shape.distance(m.shape) <= self.gap + EPS), None)

    def _assign(self) -> None:
        v = self.v
        # 1. freestanding landing pieces, grouped into runs
        free = []
        for p in self.pieces.values():
            if p.kind not in LANDING_KINDS or not self._top_ok(p):
                continue
            if p.kind not in FREE_KINDS and (p.item.get("wall") in self.walls or self._near_wall(p, self.v["attach_in"])):
                continue
            p.depth = min(rect(p.shape)[1][1], rect(p.shape)[2][1])
            if p.depth >= v["landing_min_depth_in"] - EPS:
                p.landing = True
                free.append(p)
        loose = [p for p in self.pieces.values() if p.item.get("wall") not in self.walls and not p.landing
                 and p.kind not in LANDING_KINDS]
        for members, joined in self._groups(free, loose):
            self._free_run(members, joined)
        # 2. everything else: inside a freestanding run, or on a wall
        thr = v["attach_in"]
        for p in self.pieces.values():
            if p.run is not None:
                continue
            host = next((r for r in self.free_runs for m in r.members if m is not p and self._inside(p, m)), None)
            host = host or self._touching_host(p, thr)
            if host is not None:
                p.s0, p.s1, p.depth, _ = _interval(p.shape, host.origin, host.u)
                p.run, p.blocking = host, True
                host.blockers.append(p)
                continue
            wid = p.item.get("wall")
            if wid not in self.walls or p.kind in FREE_KINDS:
                wid = self._near_wall(p, thr)
            if wid is None:
                p.depth = min(rect(p.shape)[1][1], rect(p.shape)[2][1])
                p.blocking = True
                continue
            run = self.wall_runs[wid]
            if run.length < EPS:
                continue
            p.s0, p.s1, p.depth, p.front = _interval(p.shape, run.origin, run.u, run.n)
            p.run = run
            if p.kind in LANDING_KINDS and self._top_ok(p) and p.depth >= v["landing_min_depth_in"] - EPS:
                p.landing = True
                run.pieces.append(p)
            else:
                p.blocking = True
                run.blockers.append(p)
        self._cross_walls()

    def _groups(self, free: list[Piece], loose: list[Piece]):
        """Collinear freestanding landing pieces that touch form one run; a loose blocker in line that touches two groups
        joins them (a sink between two boxes of a scanned island)."""
        parent = list(range(len(free)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        thr = self.v["straight_joint_deg"]
        for i, j in combinations(range(len(free)), 2):
            if free[i].shape.distance(free[j].shape) <= self.gap + EPS and _aligned(free[i], free[j], thr):
                parent[find(i)] = find(j)
        joined: dict[int, list[Piece]] = {}
        for b in loose:
            b.depth = min(rect(b.shape)[1][1], rect(b.shape)[2][1])
            touched = {find(i) for i, m in enumerate(free) if m.shape.distance(b.shape) <= self.gap + EPS and _aligned(b, m, thr)}
            if len(touched) >= 2:
                first, *rest = sorted(touched)
                for r in rest:
                    parent[r] = first
                joined.setdefault(first, []).append(b)
        groups: dict[int, list[Piece]] = {}
        for i, m in enumerate(free):
            groups.setdefault(find(i), []).append(m)
        extra: dict[int, list[Piece]] = {}
        for k, bl in joined.items():
            extra.setdefault(find(k), []).extend(bl)
        return [(members, extra.get(root, [])) for root, members in groups.items()]

    def _free_run(self, members: list[Piece], joined: list[Piece]) -> None:
        shape = unary_union([p.shape for p in members + joined]).minimum_rotated_rectangle
        centre, (a0, l0), (a1, l1) = rect(shape)
        (ua, length), width = ((a0, l0), l1) if l0 >= l1 else ((a1, l1), l0)
        u = ua if (ua[0] > EPS or (abs(ua[0]) <= EPS and ua[1] > 0)) else (-ua[0], -ua[1])
        origin = (centre[0] - u[0] * length / 2, centre[1] - u[1] * length / 2)
        run = Run(f"free:{members[0].id}", "free", origin, u, length, None, width=width, members=list(members))
        for p in members:
            p.run, p.s0, p.s1, _, _ = (run, *_interval(p.shape, origin, u))
            run.pieces.append(p)
        for b in joined:
            b.s0, b.s1, b.depth, _ = _interval(b.shape, origin, u)
            b.run, b.blocking = run, True
            run.blockers.append(b)
        self.free_runs.append(run)

    def _cross_walls(self) -> None:
        """Every wall's run also holds what crosses its counter band from other walls' pieces: a landing piece in the
        corner (clipped to the band) and a blocker that reaches the band or stands against its front line."""
        v = self.v
        depths = {r.key: max((p.front for p in r.pieces), default=0.0) for r in self.wall_runs.values()}
        usual = max(depths.values(), default=0.0)         # a wall with no counter of its own is read at the room's counter depth
        depths = {k: (d or usual) for k, d in depths.items()}
        self.depths = depths
        homes = [p for p in self.pieces.values() if p.run is not None and p.run.kind == "wall"]
        for run in self.wall_runs.values():
            d = depths[run.key]
            if d <= 0 or run.length < EPS:
                continue
            exact, wide = run.band(d), run.band(d + self.gap)
            for q in homes:
                if q.run is run:
                    continue
                if q.landing:
                    clip = q.shape.intersection(exact)
                else:
                    clip = q.shape.intersection(wide)
                if clip.is_empty or clip.area < MIN_CLIP_AREA:
                    continue
                pts = _coords(clip)
                ss = [_dot((x - run.origin[0], y - run.origin[1]), run.u) for x, y in pts]
                nn = [_dot((x - run.origin[0], y - run.origin[1]), run.n) for x, y in pts]
                lo_s, hi_s = float(min(ss)), float(max(ss))
                if not q.landing and self._straight_joint(q.run, run):
                    if -self.gap <= q.s0 and q.s1 <= q.run.length + self.gap:      # across a straight joint, a blocker that
                        continue                                                     # doesn't straddle it cuts nothing there
                    c0, c1, _, _ = _interval(q.shape, run.origin, run.u, run.n)
                    lo_s, hi_s = max(lo_s, c0), min(hi_s, c1)
                    if hi_s - lo_s <= EPS:
                        continue
                clone = Piece(q.id, q.item, q.shape, q.kind, q.z0, q.top, q.landing, q.blocking, q.ok, False,
                              float(max(nn) - min(nn)), float(max(nn)), run, lo_s, hi_s)
                if q.landing:
                    if clone.depth > self.gap + EPS and clone.depth >= v["landing_min_depth_in"] - EPS:
                        run.pieces.append(clone)
                else:
                    run.blockers.append(clone)

    def _straight_joint(self, a: Run, b: Run) -> bool:
        """The two walls meet at a joint within straight_joint_deg of a straight line (or an outward bend within it)."""
        return any(j.run is b and j.straight for j in [*self.corners.get((a.key, "low"), []), *self.corners.get((a.key, "high"), [])])

    def _near_wall(self, p: Piece, thr: float) -> str | None:
        """The wall a piece stands against (within `thr`): of the walls that close, the one it runs along for longest (a
        corner piece touches two), else the nearest."""
        best = None
        grown = p.shape.buffer(thr)
        for wid, w in self.walls.items():
            line = LineString([w["from"], w["to"]])
            d = line.distance(p.shape)
            if d > thr + EPS:
                continue
            key = (-round(line.intersection(grown).length, 3), d)
            if best is None or key < best[0]:
                best = (key, wid)
        return best[1] if best else None

    # -- stretches
    def _carves(self, b: Piece, p: Piece) -> bool:
        """A blocker cuts a landing piece unless it is carried or the piece sits over it."""
        if b.carried:
            return False
        if b.kind in CUTS or b.top is None:
            return True                 # a sink, cooktop or range cuts the counter, whatever height is recorded
        return not (p.z0 > self.slack and p.z0 >= b.top - self.slack)

    def _undercounter(self, b: Piece, pool: list[tuple[Piece, float | None]]) -> bool:
        """An undercounter unit is set into a landing piece, or has one beside it (touching, on either side; a piece that
        only overlaps part of it doesn't count alone) whose top is more than undercounter_drop_in above its own top,
        whatever stands on its other side (a range, a fridge, a wall end, nothing). A chain of such units between counters
        is carried whole, each against the next. A range never is one (its scanned height is its top, backguard and all)."""
        if b.kind in SET_IN or b.kind == "range" or b.top is None:
            return False
        gap = self.gap + EPS
        higher = [(p, t) for p, t in pool if p is not b and t is not None and t - b.top > self.drop + EPS]
        if any(p.s0 <= b.s0 + gap and p.s1 >= b.s1 - gap for p, _ in higher):
            return True
        low = any(p.s0 < b.s0 + EPS and p.s1 >= b.s0 - gap for p, _ in higher)
        high = any(p.s1 > b.s1 - EPS and p.s0 <= b.s1 + gap for p, _ in higher)
        beside = any(abs(p.s1 - b.s0) <= gap or abs(p.s0 - b.s1) <= gap for p, _ in higher)
        return (low and high) or beside

    def _level_ok(self, p: Piece, run: Run) -> bool:
        """At the level asked for. A dishwasher or wine cooler is read at the countertop height of the landing pieces beside
        it (a scan records its body, not the countertop over it), as a carried unit is."""
        if p.kind not in BODY_ONLY or self.level is None:
            return p.ok
        near = [q for q in run.pieces if q is not p and q.kind not in BODY_ONLY
                and max(q.s0 - p.s1, p.s0 - q.s1, 0.0) <= self.gap + EPS]
        return any(q.ok for q in near) if near else p.ok

    def _stretches(self, run: Run) -> None:
        pieces = [p for p in run.pieces if self._level_ok(p, run)]
        pool: list[tuple[Piece, float | None]] = [(p, p.top) for p in pieces]
        bridges: list[Piece] = []
        changed = True
        while changed:
            changed = False
            for b in run.blockers:
                if not b.carried and self._undercounter(b, pool):
                    b.carried = True
                    bridges.append(b)
                    tops = [t for p, t in pool if t is not None and p.s1 >= b.s0 - self.gap and p.s0 <= b.s1 + self.gap]
                    pool.append((b, min(tops) if tops else b.top))
                    changed = True
        segs: list[tuple[float, float, Piece]] = []
        for p in pieces:
            cuts = [(b.s0, b.s1) for b in run.blockers if self._carves(b, p)]
            segs += [(a, c, p) for a, c in _subtract([(p.s0, p.s1)], cuts) if c - a > EPS]
        for b in bridges:                                   # a sink or cooktop over a carried unit still cuts it
            cuts = [(x.s0, x.s1) for x in run.blockers if x is not b and not x.carried and x.kind in CUTS]
            segs += [(a, c, b) for a, c in _subtract([(b.s0, b.s1)], cuts) if c - a > EPS]
        segs.sort(key=lambda t: (t[0], t[1]))
        out: list[Stretch] = []
        for a, c, p in segs:
            if out:
                last = out[-1]
                blocked = any(bl.s0 < a - EPS and bl.s1 > last.s1 + EPS and self._carves(bl, p) for bl in run.blockers)
                if a - last.s1 <= self.gap + EPS and not blocked:
                    last.s1 = max(last.s1, c)
                    if p not in last.pieces:
                        last.pieces.append(p)
                    continue
            out.append(Stretch(a, c, [p]))
        run.stretches = out

    def _find_corners(self) -> dict[tuple[str, str], list[Joint]]:
        out: dict[tuple[str, str], list[Joint]] = {}
        thr = self.v["straight_joint_deg"]
        runs = [r for r in self.wall_runs.values() if r.length > EPS]
        for ra, rb in combinations(runs, 2):
            for ea in ("low", "high"):
                for eb in ("low", "high"):
                    pa, pb = ra.point(0 if ea == "low" else ra.length), rb.point(0 if eb == "low" else rb.length)
                    if math.dist(pa, pb) > self.v["corner_in"] + EPS:
                        continue
                    da = ra.u if ea == "low" else (-ra.u[0], -ra.u[1])
                    db = rb.u if eb == "low" else (-rb.u[0], -rb.u[1])
                    cross, dot = da[0] * db[1] - da[1] * db[0], _dot(da, db)
                    phi = math.degrees(math.atan2(abs(cross), dot))
                    if phi < 1e-3:
                        continue                                  # folded back on itself
                    if phi > 180 - 1e-3:
                        theta = 180.0
                    else:
                        bis = (da[0] + db[0], da[1] + db[1])
                        norm = math.hypot(*bis)
                        probe = Point(pa[0] + bis[0] / norm * 2, pa[1] + bis[1] / norm * 2)
                        theta = phi if self.poly.contains(probe) else 360.0 - phi
                    straight = abs(theta - 180.0) <= thr + EPS
                    if not straight and theta > 180.0:
                        continue                                  # an outside corner never chains
                    sin, cos = (1.0, -1.0) if theta >= 180.0 - 1e-3 else (abs(cross), dot)
                    out.setdefault((ra.key, ea), []).append(Joint(rb, eb, sin, cos, straight, theta))
                    out.setdefault((rb.key, eb), []).append(Joint(ra, ea, sin, cos, straight, theta))
        return out

    # -- where an item stands
    def _place(self, item: dict):
        """(run, (s0, s1), depth) of any item (a piece or not), or None when it stands in no run."""
        iid = item["id"]
        if iid in self._placed:
            return self._placed[iid]
        shape = self.shapes.get(iid)
        out = None
        if shape is not None:
            piece = self.pieces.get(iid)
            if piece is not None and piece.run is not None:
                out = (piece.run, (piece.s0, piece.s1), piece.depth)
            else:
                probe = Piece(iid, item, shape, item["kind"], num(item.get("mount_height")) or 0.0, None)
                host = next((r for r in self.free_runs for m in r.members if self._inside(probe, m)), None)
                wid = item.get("wall") if item.get("wall") in self.walls and item["kind"] not in FREE_KINDS else None
                wid = wid or self._near_wall(probe, self.v["attach_in"])
                if host is not None:
                    s0, s1, depth, _ = _interval(shape, host.origin, host.u)
                    out = (host, (s0, s1), depth)
                elif wid is not None and self.wall_runs[wid].length > EPS:
                    run = self.wall_runs[wid]
                    s0, s1, depth, _ = _interval(shape, run.origin, run.u, run.n)
                    out = (run, (s0, s1), depth)
        self._placed[iid] = out
        return out

    def _axis(self, item: dict) -> tuple[float, float] | None:
        """The direction an item's width runs along, as the footprint is built: its rotation when it is placed by position, its
        wall's direction when by wall and offset; None when neither is known."""
        if "position" in item:
            rot = item.get("rotation", 0)
            if isinstance(rot, (int, float)) and not isinstance(rot, bool):
                r = math.radians(rot)
                return (math.cos(r), math.sin(r))
            return None
        run = self.wall_runs.get(item.get("wall"))
        return run.u if run is not None and run.length > EPS and "offset" in item else None

    def wall_of(self, item: dict) -> str | None:
        """The wall an item stands against, by where it stands, never by its tag: of the walls within attach_in, the one its
        width axis runs along (from its rotation, or its wall placement); when that axis is unknown or runs along none of
        them, the one it runs along longest, as the counter bands decide. None when it stands against none."""
        return self._wall_pick(item)[0]

    def wall_along(self, item: dict) -> str | None:
        """The wall within attach_in that the item's width axis runs along (within straight_joint_deg), else None: an item
        beside the wall, not across it (a peninsula turned square to the wall has none)."""
        wid, parallel = self._wall_pick(item)
        return wid if parallel else None

    def _wall_pick(self, item: dict) -> tuple[str | None, bool]:
        shape = self.shapes.get(item["id"])
        if shape is None:
            return None, False
        thr = self.v["attach_in"]
        axis = self._axis(item)
        sin_max = math.sin(math.radians(self.v["straight_joint_deg"]))
        grown = shape.buffer(thr)
        found = []
        for wid, w in self.walls.items():
            line = LineString([w["from"], w["to"]])
            d = line.distance(shape)
            if d > thr + EPS or line.length < EPS:
                continue
            u = self.wall_runs[wid].u
            parallel = axis is not None and abs(axis[0] * u[1] - axis[1] * u[0]) <= sin_max + EPS
            found.append((not parallel, -round(line.intersection(grown).length, 3), d, wid))
        if not found:
            return None, False
        best = min(found)
        return best[3], not best[0]

    def in_run(self, item: dict) -> bool:
        return self._place(item) is not None

    def placed(self, item: dict) -> Placed | None:
        """Where an item stands: its run, its interval along it, its depth and its front line (see Placed)."""
        got = self._place(item)
        if got is None:
            return None
        run, (s0, s1), depth = got
        front = 0.0
        if run.kind == "wall":
            piece = self.pieces.get(item["id"])
            if piece is not None and piece.run is run:
                front = piece.front
            else:
                front = _interval(self.shapes[item["id"]], run.origin, run.u, run.n)[3]
        return Placed(run, s0, s1, depth, front)

    def side_name(self, run: Run, going: str) -> str:
        return self._name(run, going)

    def distance(self, a: dict, b: dict) -> float | None:
        """The distance between the nearest edges of two items measured along the frontage: along the run when both stand
        in one run, along the front faces through corners when the stretch of counter from `a` runs on to `b` (so `b` is a
        blocker, such as a sink, that ends that stretch). None when neither holds (then the plan distance is the measure).
        Asymmetric across a joint: the stretch is walked from `a`, so a caller passes the item whose side it follows first (KIT-09
        passes the dishwasher), and `distance(b, a)` may be None where `distance(a, b)` is not."""
        pa, pb = self.placed(a), self.placed(b)
        if pa is None or pb is None:
            return None
        if pa.run is pb.run:
            return max(0.0, max(pa.s0, pb.s0) - min(pa.s1, pb.s1))
        found = [s.length for s in (self.sides(a) or {}).values() if s.next_item == b["id"]]
        return min(found) if found else None

    def _in_square(self, shape: Polygon, run: Run, end: str, other: Run, whole: bool = False) -> bool:
        """The shape stands in the corner square where `run`'s `end` meets `other` (inside both walls' counter bands at the
        corner, whichever wall it is tagged to): it touches the square at the corner point. With `whole` it must also lie
        inside the square, give or take join_gap_in (a unit that reaches beyond the square is not a recessed corner unit)."""
        da, db = self.depths.get(run.key, 0.0), self.depths.get(other.key, 0.0)
        if da <= 0 or db <= 0:
            return False
        square = run.band(da).intersection(other.band(db))
        spot = Point(run.point(0.0 if end == "low" else run.length))
        if shape.distance(spot) > self.gap + EPS or shape.intersection(square).area <= MIN_CLIP_AREA:
            return False
        return not whole or shape.difference(square.buffer(self.gap + EPS, join_style=2)).area <= MIN_CLIP_AREA

    def _joined(self, run: Run, end: str, other: Run, o_end: str) -> bool:
        """Two runs join at a corner when the pieces nearest it (any floor-standing piece of the wall: landing or not) are
        within join_gap_in of each other in plan, as the walk of the landing frontage requires of its end pieces. A piece
        tagged to the other wall that stands in the corner square isn't a piece of this wall's run seen from here (it is the
        corner itself), so it doesn't count; one beyond the corner square does, whichever wall it is tagged to."""
        def nearest(r: Run, at: str, o: Run, o_at: str):
            mine = [p for p in self.pieces.values() if p.run is r]
            mine += [q for q in (*r.pieces, *r.blockers) if self.pieces.get(q.id) is not q
                     and not self._in_square(q.shape, r, at, o)]
            return min(mine, key=lambda p: max((r.length - p.s1) if at == "high" else p.s0, 0.0), default=None)
        pa, pb = nearest(run, end, other, o_end), nearest(other, o_end, run, end)
        return pa is not None and pb is not None and pa.shape.distance(pb.shape) <= self.gap + EPS

    def route(self, a: dict, b: dict) -> Route | None:
        """The shortest walk from item `a` to item `b` along wall runs joined at corners (never an outside corner, never a
        wall twice, and at a corner only where the pieces meet: see `_joined`; a straight joint is always passed). Both items must stand in wall runs."""
        pa, pb = self.placed(a), self.placed(b)
        if pa is None or pb is None or pa.run.kind != "wall" or pb.run.kind != "wall":
            return None
        if pa.run is pb.run:
            lo, hi = (pa.s1, pb.s0) if pa.s0 + pa.s1 <= pb.s0 + pb.s1 else (pb.s1, pa.s0)
            hi = max(lo, hi)
            return Route([Leg(pa.run, lo, hi)], hi - lo)
        best: Route | None = None

        def reach(p: Placed, end: str) -> float:
            """How far a piece reaches past the `end` of its own run (an item straddling a straight joint)."""
            return max(0.0, (p.s1 - p.run.length) if end == "high" else -p.s0)

        def go(run: Run, enter, legs: list[Leg], seen: frozenset, joints: list) -> None:
            nonlocal best
            for leave in ("low", "high"):
                if leave == enter:
                    continue
                for j in self.corners.get((run.key, leave), []):
                    if j.run.key in seen or (not j.straight and not self._joined(run, leave, j.run, j.end)):
                        continue
                    if enter is None:
                        lo, hi = (min(pa.s1, run.length), run.length) if leave == "high" else (0.0, max(pa.s0, 0.0))
                    else:
                        lo, hi = 0.0, run.length
                    done = [*legs, Leg(run, lo, max(lo, hi))]
                    here = [*joints, (leave, j)]
                    if j.run is pb.run:
                        lo2, hi2 = (0.0, pb.s0) if j.end == "low" else (pb.s1, j.run.length)
                        lo2, hi2 = min(lo2, j.run.length), max(hi2, 0.0)
                        done.append(Leg(j.run, lo2, max(lo2, hi2)))
                        total = sum(x.hi - x.lo for x in done)
                        # an item over a straight joint stands on the next wall too: its edge there, not the joint, is the end
                        if here[0][1].straight and len(done) > 1 and reach(pa, here[0][0]) > 0:
                            total -= min(reach(pa, here[0][0]), done[1].hi - done[1].lo)
                        if j.straight and len(done) > 1 and reach(pb, j.end) > 0:
                            total -= min(reach(pb, j.end), done[-2].hi - done[-2].lo)
                        if best is None or total < best.length:
                            best = Route(done, total)
                    else:
                        go(j.run, j.end, done, seen | {j.run.key}, here)
        go(pa.run, None, [], frozenset({pa.run.key}), [])
        return best

    def position(self, route: Route, piece: Piece) -> str | None:
        """"corner" when the piece stands in the corner square of a corner the route turns (inside both walls' counter bands:
        a recessed corner unit), whichever wall it is tagged to; "between" when its centre lies strictly between the route's two
        ends along a leg (a unit flush with the return run's front line but outside the corner square is between; one that
        overlaps an end item by a scan's noise, or bends a few degrees at a joint, still is: the caller rules out a centre
        that lies inside an end item); else None."""
        for first, second in zip(route.legs, route.legs[1:]):
            for end in ("low", "high"):
                for j in self.corners.get((first.run.key, end), []):
                    if j.run is second.run and not j.straight and self._in_square(piece.shape, first.run, end, second.run, whole=True):
                        return "corner"
        for leg in route.legs:
            held = next((q for q in (*leg.run.pieces, *leg.run.blockers) if q.id == piece.id), None)
            if held is not None and leg.lo + EPS < (held.s0 + held.s1) / 2 < leg.hi - EPS:
                return "between"
        return None

    def host_of(self, item: dict) -> Piece | None:
        """The landing piece of a freestanding run that an item is set into (most overlap), else None."""
        placed = self._place(item)
        if placed is None or placed[0].kind != "free":
            return None
        shape = self.shapes[item["id"]]
        best = max(placed[0].members, key=lambda m: m.shape.intersection(shape).area)
        return best

    def _name(self, run: Run, going: str) -> str:
        if run.kind == "wall":
            return "left" if (going == "high") == run.left_is_high else "right"
        u = run.u if going == "high" else (-run.u[0], -run.u[1])
        return f"{compass(*u)} end"

    def _next(self, run: Run, s: float, depth: float, exclude: set[str]) -> str | None:
        cap = run.cap(s, depth)
        best = None
        for b in self.blockers:
            if b.id in exclude:
                continue
            d = cap.distance(b.shape)
            if d <= self.gap + EPS and (best is None or (d, b.id) < best):
                best = (d, b.id)
        return best[1] if best else None

    def _end_depth(self, run: Run, st: Stretch, s_end: float) -> float:
        """The depth (front line) of the piece that ends the stretch at `s_end`."""
        near = min(st.pieces, key=lambda p: (max(p.s0 - s_end, s_end - p.s1, 0.0), -p.front))
        return near.front if run.kind == "wall" else run.width

    def _end_piece(self, st: Stretch, s: float) -> Piece:
        return min(st.pieces, key=lambda p: max(p.s0 - s, s - p.s1, 0.0))

    # -- the walk along a stretch, through corners
    def _walk(self, run: Run, st: Stretch, going: str, from_s: float, visited: frozenset, follow: str = "all"):
        """(length, piece ids, went round a corner, the blocker that ended it, the stretches walked)."""
        s_end = st.s1 if going == "high" else st.s0
        lo, hi = sorted((from_s, s_end))
        near = sorted((p for p in st.pieces if min(p.s1, hi) - max(p.s0, lo) > EPS),
                      key=(lambda p: (p.s0, p.s1)) if going == "high" else (lambda p: (-p.s1, -p.s0)))
        pieces = [p.id for p in near]
        span = ((run.key, run.stretches.index(st)),)
        length = hi - lo
        depth = self._end_depth(run, st, s_end)
        if run.kind == "wall":
            end = "high" if going == "high" else "low"
            t_from = (run.length - from_s) if going == "high" else from_s
            for j in self.corners.get((run.key, end), []):
                other = j.run
                if other.key in visited or (follow == "straight" and not j.straight):
                    continue
                if not j.straight and not (other.stretches and self._own(other.stretches[0 if j.end == "low" else -1])):
                    hop = self._hop(run, st, s_end, going, from_s, j, visited, follow)
                    if hop is not None:                              # a short wall with no counter of its own (a chamfer)
                        return (*hop[:2], True, *hop[2:])            # is skipped: the front lines cross in plan
                    continue                                         # counters that don't meet across it: no corner
                if not other.stretches:
                    continue
                y = other.stretches[0] if j.end == "low" else other.stretches[-1]
                y_edge = y.s0 if j.end == "low" else y.s1
                if j.theta >= 180.0 - 1e-3:                           # a joint that bends outward within straight_joint_deg
                    t_b = t_a = 0.0
                else:
                    d_b = self._end_depth(other, y, y_edge)
                    t_b, t_a = max(0.0, (d_b + depth * j.cos) / j.sin), max(0.0, (depth + d_b * j.cos) / j.sin)
                    if j.theta > 90.0:                                # lines that are nearly parallel cross far away: cap at
                        half = math.tan(math.radians((180.0 - j.theta) / 2))       # the equal-depth clip of both depths
                        t_b, t_a = min(t_b, (d_b + depth) * half), min(t_a, (d_b + depth) * half)
                room = (y.s1 - max(t_a, y.s0)) if j.end == "low" else (min(other.length - t_a, y.s1) - y.s0)
                if room <= EPS:
                    continue            # only the corner piece itself
                end_piece = self._end_piece(st, s_end)
                if end_piece.shape.distance(self._end_piece(y, y_edge).shape) > self.gap + EPS:
                    continue
                head = max(0.0, t_from - t_b)
                if j.end == "low":
                    start = min(max(t_a, y.s0), y.s1)
                    sub = self._walk(other, y, "high", start, visited | {other.key}, follow)
                else:
                    start = min(max(other.length - t_a, y.s0), y.s1)
                    sub = self._walk(other, y, "low", start, visited | {other.key}, follow)
                if all(q.id == end_piece.id and self.pieces.get(q.id) is not q for q in y.pieces) and len(sub[4]) <= 1:
                    continue            # the next wall holds only a copy of the piece this stretch ends with and the walk goes
                                        # no further: no corner (a wall with no counter of its own)
                length = head
                return length + sub[0], pieces + sub[1], (not j.straight) or sub[2], sub[3], span + sub[4]
        return length, pieces, False, self._next(run, s_end, depth, set()), span

    def _own(self, st: Stretch) -> bool:
        """The stretch holds a piece that is tagged to its own wall (not only copies of other walls' pieces)."""
        return any(self.pieces.get(q.id) is q for q in st.pieces)

    def _hop(self, run: Run, st: Stretch, s_end: float, going: str, from_s: float, j: Joint, visited: frozenset, follow: str):
        """A wall `w` (joint j) with no counter of its own between wall `run` and a third wall `c`: the frontage goes along the
        front faces and turns where the two outer front lines cross in plan. (length of this wall's part + the rest, pieces,
        blocker, span) or None."""
        w = j.run
        far = "high" if j.end == "low" else "low"
        end = "high" if going == "high" else "low"
        depth = self._end_depth(run, st, s_end)
        for j2 in self.corners.get((w.key, far), []):
            c = j2.run
            if c.key in visited or c.key == w.key or not c.stretches or follow == "straight":
                continue
            theta = j.theta + j2.theta - 180.0                   # the turn between the two outer walls
            if not 1e-3 < theta < 180.0 - 1e-3:
                continue
            y = c.stretches[0] if j2.end == "low" else c.stretches[-1]
            y_edge = y.s0 if j2.end == "low" else y.s1
            if not self._own(y) or self._end_piece(st, s_end).shape.distance(self._end_piece(y, y_edge).shape) > self.gap + EPS:
                continue
            cross = run.u[0] * c.u[1] - run.u[1] * c.u[0]
            if abs(cross) < 1e-6:
                continue
            d = (c.origin[0] - run.origin[0], c.origin[1] - run.origin[1])
            s_v = (d[0] * c.u[1] - d[1] * c.u[0]) / cross       # where the two wall lines meet, along each
            c_v = (d[0] * run.u[1] - d[1] * run.u[0]) / cross
            sin, cos = math.sin(math.radians(theta)), math.cos(math.radians(theta))
            d_c = self._end_depth(c, y, y_edge)
            t_b, t_a = max(0.0, (d_c + depth * cos) / sin), max(0.0, (depth + d_c * cos) / sin)
            reach = (s_v - from_s) if going == "high" else (from_s - s_v)
            head = max(0.0, reach - t_b)
            if j2.end == "low":
                start, sub_going = min(max(c_v + t_a, y.s0), y.s1), "high"
            else:
                start, sub_going = min(max(c_v - t_a, y.s0), y.s1), "low"
            sub = self._walk(c, y, sub_going, start, visited | {w.key, c.key}, follow)
            return (head + sub[0], [*self._ids(st, going, from_s, s_end), *sub[1]], sub[3], ((run.key, run.stretches.index(st)), *sub[4]))
        return None

    def _ids(self, st: Stretch, going: str, from_s: float, s_end: float) -> list[str]:
        lo, hi = sorted((from_s, s_end))
        near = sorted((p for p in st.pieces if min(p.s1, hi) - max(p.s0, lo) > EPS),
                      key=(lambda p: (p.s0, p.s1)) if going == "high" else (lambda p: (-p.s1, -p.s0)))
        return [p.id for p in near]

    def _stretch_at(self, run: Run, ref: float, going: str) -> Stretch | None:
        if going == "high":
            return next((s for s in run.stretches if s.s1 > ref + EPS and s.s0 <= ref + self.gap + EPS), None)
        return next((s for s in reversed(run.stretches) if s.s0 < ref - EPS and s.s1 >= ref - self.gap - EPS), None)

    def _housing(self, item: dict, run: Run, iv: tuple[float, float], going: str):
        """The reference point on one side of an item: its edge, moved past any blocker that stands around it (a tall
        cabinet around a wall oven, a fridge enclosure): one that overlaps at least half its span at its height."""
        ref = iv[1] if going == "high" else iv[0]
        span = iv[1] - iv[0]
        z0 = num(item.get("mount_height")) or 0.0
        h = num(item.get("height"))
        top = z0 + h if h is not None else None
        skipped: set[str] = set()
        moved = True
        while moved:
            moved = False
            for b in run.blockers:
                if b.id == item["id"] or b.id in skipped:
                    continue
                if (top is not None and b.z0 >= top - EPS) or (b.top is not None and z0 >= b.top - EPS):
                    continue
                overlap = min(b.s1, iv[1]) - max(b.s0, iv[0])
                if overlap < self.v["set_in_fraction"] * span - EPS:
                    continue
                if (going == "high" and b.s1 > ref + EPS) or (going == "low" and b.s0 < ref - EPS):
                    ref = b.s1 if going == "high" else b.s0
                    skipped.add(b.id)
                    moved = True
        return ref, skipped

    def _side(self, item: dict, run: Run, iv: tuple[float, float], depth: float, going: str, follow: str = "all"):
        name = self._name(run, going)
        lead = name == "left" if run.kind == "wall" else going == "low"
        ref, housing = self._housing(item, run, iv, going)
        st = self._stretch_at(run, ref, going)
        visited = frozenset({run.key})
        while st is None:
            over = self._over_the_end(item, run, ref, going)
            if over is None or over[0].key in visited:
                return Side(name, 0.0, [], False, self._next(run, ref, depth, {item["id"], *housing}), (), lead), None, ref, going
            visited |= {over[0].key}
            run, ref, going = over[0], over[1], over[2]
            housing = housing | over[3]
            st = self._stretch_at(run, ref, going)
        from_s = max(ref, st.s0) if going == "high" else min(ref, st.s1)
        length, pieces, corner, nxt, span = self._walk(run, st, going, from_s, visited, follow)
        if nxt == item["id"]:
            nxt = None
        return Side(name, length, [i for i in dict.fromkeys(pieces) if i != item["id"]], corner, nxt, span, lead), st, from_s, going

    def _over_the_end(self, item: dict, run: Run, ref: float, going: str):
        """An item that straddles, or ends at (within join_gap_in of), the end of its wall piece, on a joint that is a
        straight line within straight_joint_deg: its back edge (the part within attach_in of the wall line) on the next wall
        piece, (run, ref, going, housing ids), or None."""
        if run.kind != "wall":
            return None
        end = "high" if going == "high" else "low"
        past = (ref - run.length) if going == "high" else -ref
        if past < -self.gap - EPS:
            return None
        shape = self.shapes.get(item["id"])
        for j in self.corners.get((run.key, end), []):
            other = j.run
            if not j.straight or other.length < EPS or shape is None:
                continue
            back = [pt for pt in _coords(shape) if _dot((pt[0] - run.origin[0], pt[1] - run.origin[1]), run.n) <= self.v["attach_in"] + EPS]
            if back:               # only the back edge: the front corner of an item bent off the wall shifts along the next piece
                along = [_dot((pt[0] - other.origin[0], pt[1] - other.origin[1]), other.u) for pt in back]
                s0, s1 = float(min(along)), float(max(along))
            else:
                s0, s1, _, _ = _interval(shape, other.origin, other.u, other.n)
            go = "high" if j.end == "low" else "low"
            iv = (s0, s1)
            ref2, housing = self._housing(item, other, iv, go)
            return other, ref2, go, housing
        return None

    def sides(self, item: dict, level: tuple[float, float, float] | None = None) -> dict[str, Side] | None:
        if level is not None:
            return self._at(level).sides(item)
        placed = self._place(item)
        if placed is None:
            return None
        run, iv, depth = placed
        out = {}
        for going in ("high", "low"):
            side = self._side(item, run, iv, depth, going)[0]
            out[side.name] = side
        order = ("left", "right") if run.kind == "wall" else sorted(out, key=lambda k: not out[k].lead)
        return {k: out[k] for k in order}

    def _at(self, level: tuple[float, float, float]) -> "Runs":
        key = tuple(round(x, 3) for x in level)
        if key not in self._levels:
            fixtures, shapes, walls, poly, values = self._ctor
            self._levels[key] = Runs(fixtures, shapes, walls, poly, values, level=level)
        return self._levels[key]

    def straight(self, item: dict, side: str, first_in: float) -> Straight:
        """The continuous landing frontage on one side without going round a corner, and the smallest depth among the
        pieces in its first `first_in` inches."""
        placed = self._place(item)
        if placed is None:
            return Straight(0.0, 0.0, [])
        run, iv, depth = placed
        going = next((g for g in ("high", "low") if self._name(run, g) == side), None)
        if going is None:
            return Straight(0.0, 0.0, [])
        s, st, from_s, going = self._side(item, run, iv, depth, going, follow="straight")
        if st is None or s.length <= EPS:
            return Straight(0.0, 0.0, [])
        far = from_s + first_in if going == "high" else from_s - first_in
        lo, hi = sorted((from_s, far))
        inside = [p for p in st.pieces if min(p.s1, hi) - max(p.s0, lo) > EPS]
        # a copy of a piece tagged to another wall counts by how far its front face stands from this wall, not by the
        # part of it inside the band
        return Straight(s.length, min((p.front if self.pieces.get(p.id) is not p else p.depth for p in inside), default=0.0), s.pieces)

    def under(self, item: dict) -> Under:
        """Landing frontage directly over (an item at or below counter height) or under (a hung item) the item's own span:
        the part of its span that the run's stretches, after the blockers have cut them, cover."""
        placed = self._place(item)
        if placed is None:
            return Under(0.0, [])
        run, (i0, i1), _ = placed
        segs, used = [], []
        for st in run.stretches:
            lo, hi = max(st.s0, i0), min(st.s1, i1)
            if hi - lo > EPS:
                segs.append((lo, hi))
                used += [p.id for p in st.pieces if p.id != item["id"] and min(p.s1, hi) - max(p.s0, lo) > EPS]
        return Under(_union_length(segs), list(dict.fromkeys(used)))

    def across(self, item: dict, edge: Edge, max_distance: float) -> list[Across]:
        """Landing surfaces whose front faces `edge` (face to face within max_distance), nearest first."""
        found: dict[tuple, Across] = {}
        v = self.v
        for run in [*self.wall_runs.values(), *self.free_runs]:
            for p in run.pieces:
                if p.id == item["id"]:
                    continue
                for e in front_edges_of(p.shape, p.item, self.walls, self.poly):
                    parallel = abs(_dot(e.t, run.u)) >= PARALLEL_COS
                    if not parallel:
                        hit = facing_between(edge, e, v["facing_cutoff_deg"], v["min_facing_overlap_in"], max_distance, v["noise"])
                        if hit:
                            key = ("end", p.id, round(e.a[0], 3), round(e.a[1], 3))
                            found[key] = Across(e.length, hit[0], [p.id])
                        continue
                    for i, st in enumerate(run.stretches):
                        if p not in st.pieces:
                            continue
                        sa = _dot((e.a[0] - run.origin[0], e.a[1] - run.origin[1]), run.u)
                        sb = _dot((e.b[0] - run.origin[0], e.b[1] - run.origin[1]), run.u)
                        lo, hi = max(min(sa, sb), st.s0), min(max(sa, sb), st.s1)
                        if hi - lo <= EPS or abs(sb - sa) < EPS:
                            continue

                        def at(s: float) -> tuple[float, float]:
                            k = (s - sa) / (sb - sa)
                            return (e.a[0] + k * (e.b[0] - e.a[0]), e.a[1] + k * (e.b[1] - e.a[1]))
                        a, b = (at(lo), at(hi)) if sa < sb else (at(hi), at(lo))
                        clipped = Edge(a, b, hi - lo, e.n, e.t)
                        hit = facing_between(edge, clipped, v["facing_cutoff_deg"], v["min_facing_overlap_in"], max_distance, v["noise"])
                        if hit:
                            key = (run.key, i)
                            cand = Across(st.s1 - st.s0, hit[0], [q.id for q in st.pieces])
                            if key not in found or cand.gap < found[key].gap:
                                found[key] = cand
        return sorted(found.values(), key=lambda a: (a.gap, -a.length))

    def behind(self, item: dict, front: Edge | None = None) -> tuple[float, Piece] | None:
        """Countertop behind a cooking surface set in an island or peninsula: from the surface's back edge to the
        island's far edge. With no recorded front, the better of the two directions (the least likely to warn)."""
        placed = self._place(item)
        if placed is None or placed[0].kind != "free" or any(m.id == item["id"] for m in placed[0].members):
            return None
        run = placed[0]
        host = self.host_of(item)
        v = (-run.u[1], run.u[0])
        centre, (a0, l0), (a1, l1) = rect(self.shapes[item["id"]])
        c_v = _dot((centre[0] - run.origin[0], centre[1] - run.origin[1]), v)
        half_v = (l0 * abs(_dot(a0, v)) + l1 * abs(_dot(a1, v))) / 2
        half = run.width / 2
        back_if_minus = half - (c_v + half_v)      # the front faces -v, so the back edge is the +v edge
        back_if_plus = (c_v - half_v) + half       # the front faces +v
        if front is not None:
            return (back_if_plus if _dot(front.n, v) > 0 else back_if_minus), host
        return max(back_if_minus, back_if_plus), host
