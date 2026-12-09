"""The counter model (SPEC §8.2, KIT-05 to KIT-11, KIT-14, KIT-15; later the capture checklist).

Pure geometry over (fixtures, footprints, walls, room outline, values). It imports no rules code: `check_rules`
imports this module, never the other way round.

PIECES. Every fixture with a footprint is a piece. A piece is
  * a LANDING SURFACE when its kind is base-cabinet, counter, dishwasher, wine-cooler, island or peninsula, its top
    (mount_height + height, mount 0 when missing) lies within [landing_height_min_in, landing_height_max_in] (a height
    that isn't recorded counts as counter height), and it is at least landing_min_depth_in deep;
  * left out of the runs when it hangs on the wall: a mount_height above landing_height_max_in, a wall cabinet or a
    hood, a microwave with no recorded mount_height (its own rule says so);
  * otherwise a BLOCKER: anything else standing on the floor (range, cooktop, sink, refrigerator, freezer, wall-oven,
    tall-cabinet, pantry, a counter that is too shallow or too tall, ...). A blocker cuts its interval out of the
    landing pieces it overlaps, except a piece that sits over it (the piece's bottom is at or above the blocker's top:
    a counter slab over an undercounter oven).

PLACEMENT. A fixture is placed by `wall` + `offset`, or by `position` + `rotation` with `wall` only as a tag (scan
imports do the latter, often a degree or so off the wall), so `offset` is never read. A piece tagged to a wall is
projected onto that wall's line: its interval [s0, s1] along the wall (s from the wall's `from` point) comes from its
centre and the length of the rectangle's side that runs along the wall, and its depth is the other side. Using the
centre and the side lengths, not the extreme corners, means a piece turned a degree off the wall gives the same
interval and depth within 0.1 in (the corners would add depth x sin(turn), about 0.4 in for a 24 in cabinet).
`front` is how far the front face stands from the wall line (a gap behind the piece counts). Non-landing pieces with
no wall tag go to the wall they stand within ATTACH_IN of, or to the island or counter they sit in (at least
nested_fraction of the footprint inside it, half for a sink or cooktop), else they are only blockers at their ends.

RUNS. A wall run is the landing intervals of the pieces tagged with that wall, merged when the gap between neighbours
is at most join_gap_in (the gap is part of the frontage), minus the blockers' intervals. A freestanding run is an
island, a peninsula or a landing piece with no wall tag: it runs along its footprint's longer side; its two ends are
named by compass; sinks and cooktops set into it (and anything at least nested_fraction inside it) are cut out.

CORNERS. Two walls meet at an inside corner when an endpoint of one is within 1 in of an endpoint of the other and the
room's interior angle there is under 180 degrees. A stretch on wall A that reaches the corner continues onto wall B when
A's last landing piece and B's first are within join_gap_in of each other (or overlap), and each stretch reaches the
other's front line (a stretch that stops short of it by at most join_gap_in still reaches it). Frontage is measured along
the front faces: A's stretch is clipped at B's front line, and B's starts at A's front line. A chain may pass several
corners (a U) but never revisits a wall. An outside corner never chains.

Known limits: a peninsula's run does not join the wall run it touches; two freestanding landing pieces that abut are two
runs, not one; a piece turned more than a few degrees from its wall is read by its centre and sides only; a corner whose
walls aren't square measures the front lines at depth / sin(angle); a stretch that faces an item is measured by its whole
straight length, not by the part that faces.

API (one place for the logic). `Runs(fixtures, shapes, walls, poly, values)` is built once per room.
  sides(item)    {"left": Side, "right": Side} as you face the wall (the convention of names.py), or, for an item in a
                 freestanding run, {"west end": Side, "east end": Side} (compass words, whichever the run's two ends are)
  under(item)    Under: landing frontage directly over (an item at or below counter height) or under (a hung item) it
  across(item, edge, max_distance)  list of Across: landing surfaces whose front faces `edge` within max_distance
  straight(item, side, first_in)    Straight: the continuous frontage on a side without a corner, and the smallest depth
                                    of the pieces in its first `first_in` inches
  behind(item, front)  (inches of countertop behind a cooking surface set in an island or peninsula, host piece) or None
  placed(item)   Placed: the run an item stands in, its interval along it, its depth and how far its front stands from the
                 wall line (0 in a freestanding run), or None when it stands in no run
  distance(a, b) frontage distance between the nearest edges of two items on one run (along the run) or one chain through
                 corners (along the front faces), else None
  route(a, b)    Route: the walk from one wall item to another along the shortest chain of wall runs joined at inside
                 corners where the pieces at the corner meet (a Leg per run), or None; position(route, piece) says whether a piece stands strictly between
                 the two ends ("between"), in a corner square the route passes ("corner", a recessed corner unit) or
                 neither (None)
  side_name(run, going)  "left" or "right" (as you face the wall), or the compass end, for going "high" or "low"
`values` holds landing_min_depth_in, landing_height_min_in, landing_height_max_in, join_gap_in, nested_fraction,
facing_cutoff_deg, min_facing_overlap_in and noise."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import combinations

from shapely.geometry import LineString, Point, Polygon

from capture_checklist import compass
from facing import Edge, facing_between, front_edges_of
from validate import num

LANDING_KINDS = {"base-cabinet", "counter", "dishwasher", "wine-cooler", "island", "peninsula"}
FREE_KINDS = {"island", "peninsula"}
ALWAYS_HUNG = {"wall-cabinet", "hood"}
SET_IN = {"sink", "cooktop"}            # set into a counter: half inside is enough to be part of it
EPS = 1e-6
ATTACH_IN = 3.0                         # a free-standing blocker this near a wall line belongs to that wall
CORNER_IN = 1.0                         # wall endpoints this close are one corner
SET_IN_FRACTION = 0.5


# --------------------------------------------------------------------------- results

@dataclass
class Side:
    name: str                 # "left", "right", or "west end" ...
    length: float             # frontage in inches, through corners
    pieces: list[str]         # ids of the landing pieces used
    corner: bool              # went round a corner
    next_item: str | None     # id of the blocking item that ended the stretch; None at a wall end or a gap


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
    """The part of one wall run a route walks: from `lo` to `hi` (s along the run), and which of those ends is the run's end
    at an inside corner of the route."""
    run: "Run"
    lo: float
    hi: float
    lo_corner: bool
    hi_corner: bool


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
class Run:
    key: str
    kind: str                 # "wall" or "free"
    origin: tuple[float, float]
    u: tuple[float, float]
    length: float
    n: tuple[float, float] | None = None       # inward normal of a wall
    width: float = 0.0                         # freestanding: the shorter side
    host: Piece | None = None
    left_is_high: bool = True
    pieces: list[Piece] = field(default_factory=list)
    blockers: list[Piece] = field(default_factory=list)
    stretches: list[Stretch] = field(default_factory=list)

    def point(self, s: float, d: float = 0.0) -> tuple[float, float]:
        n = self.n or (0.0, 0.0)
        return (self.origin[0] + self.u[0] * s + n[0] * d, self.origin[1] + self.u[1] * s + n[1] * d)

    def cap(self, s: float, depth: float) -> LineString:
        """The line across a run at `s`: from the wall to `depth` in front of it, or across the whole freestanding piece."""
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
    return c_s - half, c_s + half, lb, front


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


# --------------------------------------------------------------------------- the model

class Runs:
    def __init__(self, fixtures: list[dict], shapes: dict, walls: dict, poly: Polygon, values: dict):
        self.v = values
        self.walls = walls
        self.poly = poly
        self.shapes = shapes
        self.gap = values["join_gap_in"]
        self.frac = values["nested_fraction"]
        self.pieces: dict[str, Piece] = {}
        self.wall_runs: dict[str, Run] = {}
        self.free_runs: list[Run] = []
        self._placed: dict[str, tuple | None] = {}
        for wid, w in walls.items():
            self.wall_runs[wid] = self._wall_run(wid, w)
        self._classify(fixtures)
        self._assign()
        for run in [*self.wall_runs.values(), *self.free_runs]:
            self._stretches(run)
        self.corners = self._find_corners()
        self.blockers = [p for p in self.pieces.values() if p.blocking]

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
            self.pieces[it["id"]] = Piece(it["id"], it, shape, kind, z0, top)

    def _top_ok(self, p: Piece) -> bool:
        return p.top is None or self.v["landing_height_min_in"] - EPS <= p.top <= self.v["landing_height_max_in"] + EPS

    def _inside(self, inner: Piece, host: Piece) -> bool:
        a = inner.shape.area
        frac = SET_IN_FRACTION if inner.kind in SET_IN else self.frac
        return a > 0 and inner.shape.intersection(host.shape).area >= frac * a - EPS

    def _assign(self) -> None:
        # 1. freestanding runs: islands, peninsulas, landing pieces with no wall tag
        for p in self.pieces.values():
            if p.kind not in LANDING_KINDS or not self._top_ok(p):
                continue
            tagged = p.item.get("wall") in self.walls and p.kind not in FREE_KINDS
            if tagged:
                continue
            centre, s0, s1 = rect(p.shape)
            (a0, l0), (a1, l1) = (s0, s1) if s0[1] >= s1[1] else (s1, s0)
            u = a0 if (a0[0] > EPS or (abs(a0[0]) <= EPS and a0[1] > 0)) else (-a0[0], -a0[1])
            origin = (centre[0] - u[0] * l0 / 2, centre[1] - u[1] * l0 / 2)
            p.depth = l1
            if l1 < self.v["landing_min_depth_in"] - EPS:
                continue
            p.landing = True
            run = Run(f"free:{p.id}", "free", origin, u, l0, None, width=l1, host=p)
            p.run, p.s0, p.s1 = run, 0.0, l0
            run.pieces.append(p)
            self.free_runs.append(run)
        # 2. everything else: a wall run, or inside a freestanding run
        for p in self.pieces.values():
            if p.run is not None:
                continue
            host = next((r for r in self.free_runs if r.host is not p and self._inside(p, r.host)), None)
            if host is not None:
                s0, s1, p.depth, _ = _interval(p.shape, host.origin, host.u)
                p.run, p.s0, p.s1 = host, s0, s1
                host.blockers.append(p)
                p.blocking = True
                continue
            wid = p.item.get("wall")
            if wid not in self.walls or p.kind in FREE_KINDS:
                wid = self._near_wall(p)
            if wid is None:
                p.depth = min(l for _, l in rect(p.shape)[1:])
                p.blocking = True
                continue
            run = self.wall_runs[wid]
            if run.length < EPS:
                continue
            p.s0, p.s1, p.depth, p.front = _interval(p.shape, run.origin, run.u, run.n)
            p.run = run
            if (p.kind in LANDING_KINDS and self._top_ok(p) and p.depth >= self.v["landing_min_depth_in"] - EPS):
                p.landing = True
                run.pieces.append(p)
            else:
                p.blocking = True
                run.blockers.append(p)

    def _near_wall(self, p: Piece) -> str | None:
        best = None
        for wid, w in self.walls.items():
            d = LineString([w["from"], w["to"]]).distance(p.shape)
            if d <= ATTACH_IN and (best is None or d < best[0]):
                best = (d, wid)
        return best[1] if best else None

    def _carves(self, b: Piece, p: Piece) -> bool:
        """A blocker cuts a landing piece unless the piece sits over it (a counter slab over an undercounter unit)."""
        if b.top is None:
            return True
        return not (p.z0 > self.gap and p.z0 >= b.top - self.gap)

    def _stretches(self, run: Run) -> None:
        segs: list[tuple[float, float, Piece]] = []
        for p in run.pieces:
            cuts = [(b.s0, b.s1) for b in run.blockers if self._carves(b, p)]
            segs += [(a, b, p) for a, b in _subtract([(p.s0, p.s1)], cuts) if b - a > EPS]
        segs.sort(key=lambda t: (t[0], t[1]))
        out: list[Stretch] = []
        for a, b, p in segs:
            if out:
                last = out[-1]
                blocked = any(bl.s0 < a - EPS and bl.s1 > last.s1 + EPS for bl in run.blockers)
                if a - last.s1 <= self.gap + EPS and not blocked:
                    last.s1 = max(last.s1, b)
                    if p not in last.pieces:
                        last.pieces.append(p)
                    continue
            out.append(Stretch(a, b, [p]))
        run.stretches = out

    def _find_corners(self) -> dict[tuple[str, str], list[tuple[Run, str, float]]]:
        out: dict[tuple[str, str], list[tuple[Run, str, float]]] = {}
        runs = [r for r in self.wall_runs.values() if r.length > EPS]
        for ra, rb in combinations(runs, 2):
            for ea in ("low", "high"):
                for eb in ("low", "high"):
                    pa, pb = ra.point(0 if ea == "low" else ra.length), rb.point(0 if eb == "low" else rb.length)
                    if math.dist(pa, pb) > CORNER_IN:
                        continue
                    da = ra.u if ea == "low" else (-ra.u[0], -ra.u[1])
                    db = rb.u if eb == "low" else (-rb.u[0], -rb.u[1])
                    sin = abs(da[0] * db[1] - da[1] * db[0])
                    if sin < 1e-3:
                        continue
                    bis = (da[0] + db[0], da[1] + db[1])
                    norm = math.hypot(*bis)
                    probe = Point(pa[0] + bis[0] / norm * 2, pa[1] + bis[1] / norm * 2)
                    if not self.poly.contains(probe):
                        continue                      # an outside corner never chains
                    out.setdefault((ra.key, ea), []).append((rb, eb, sin))
                    out.setdefault((rb.key, eb), []).append((ra, ea, sin))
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
                host = next((r for r in self.free_runs if self._inside(probe, r.host)), None)
                wid = item.get("wall") if item.get("wall") in self.walls and item["kind"] not in FREE_KINDS else None
                wid = wid or self._near_wall(probe)
                if host is not None:
                    s0, s1, depth, _ = _interval(shape, host.origin, host.u)
                    out = (host, (s0, s1), depth)
                elif wid is not None and self.wall_runs[wid].length > EPS:
                    run = self.wall_runs[wid]
                    s0, s1, depth, _ = _interval(shape, run.origin, run.u, run.n)
                    out = (run, (s0, s1), depth)
        self._placed[iid] = out
        return out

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
        blocker, such as a sink, that ends that stretch). None when neither holds (then the plan distance is the measure)."""
        pa, pb = self.placed(a), self.placed(b)
        if pa is None or pb is None:
            return None
        if pa.run is pb.run:
            return max(0.0, max(pa.s0, pb.s0) - min(pa.s1, pb.s1))
        found = [s.length for s in self.sides(a).values() if s.next_item == b["id"]]
        return min(found) if found else None

    def _joined(self, run: Run, end: str, other: Run, o_end: str) -> bool:
        """Two runs join at their inside corner when the pieces nearest it (any floor-standing piece, landing or not) are within
        join_gap_in of each other in plan, as the walk of the landing frontage requires of its end pieces."""
        def nearest(r: Run, at: str):
            mine = [p for p in self.pieces.values() if p.run is r]
            return min(mine, key=lambda p: max((r.length - p.s1) if at == "high" else p.s0, 0.0), default=None)
        pa, pb = nearest(run, end), nearest(other, o_end)
        return pa is not None and pb is not None and pa.shape.distance(pb.shape) <= self.gap + EPS

    def route(self, a: dict, b: dict) -> Route | None:
        """The shortest walk from item `a` to item `b` along wall runs joined at inside corners (never an outside corner,
        never a wall twice, and only where the pieces at the corner meet: see `_joined`). Both items must stand in wall
        runs."""
        pa, pb = self.placed(a), self.placed(b)
        if pa is None or pb is None or pa.run.kind != "wall" or pb.run.kind != "wall":
            return None
        if pa.run is pb.run:
            lo, hi = (pa.s1, pb.s0) if pa.s0 + pa.s1 <= pb.s0 + pb.s1 else (pb.s1, pa.s0)
            hi = max(lo, hi)
            return Route([Leg(pa.run, lo, hi, False, False)], hi - lo)
        best: Route | None = None

        def walk(run: Run, legs: list[Leg], seen: frozenset, entered: str | None) -> None:
            nonlocal best
            for end in ("low", "high"):
                if end == entered:
                    continue
                for other, o_end, _ in self.corners.get((run.key, end), []):
                    if other.key in seen or not self._joined(run, end, other, o_end):
                        continue
                    if other is pb.run:
                        lo, hi = (0.0, pb.s0) if o_end == "low" else (pb.s1, other.length)
                        done = [*legs, Leg(other, lo, max(lo, hi), o_end == "low", o_end == "high")]
                        total = sum(leg.hi - leg.lo for leg in done)
                        if best is None or total < best.length:
                            best = Route(done, total)
                        continue
                    walk(other, [*legs, Leg(other, 0.0, other.length, True, True)], seen | {other.key}, o_end)
        for end in ("low", "high"):
            lo, hi = (pa.s1, pa.run.length) if end == "high" else (0.0, pa.s0)
            first = Leg(pa.run, lo, max(lo, hi), end == "low", end == "high")
            for other, o_end, _ in self.corners.get((pa.run.key, end), []):
                if not self._joined(pa.run, end, other, o_end):
                    continue
                if other is pb.run:
                    lo2, hi2 = (0.0, pb.s0) if o_end == "low" else (pb.s1, other.length)
                    done = [first, Leg(other, lo2, max(lo2, hi2), o_end == "low", o_end == "high")]
                    total = sum(leg.hi - leg.lo for leg in done)
                    if best is None or total < best.length:
                        best = Route(done, total)
                elif other.key != pa.run.key:
                    walk(other, [first, Leg(other, 0.0, other.length, True, True)], frozenset({pa.run.key, other.key}), o_end)
        return best

    def position(self, route: Route, piece: Piece) -> str | None:
        """"between" when the piece stands strictly between the route's two ends, "corner" when it fills the run's end at an
        inside corner of the route (a recessed corner unit), else None. A piece within join_gap_in of an end that is an item
        counts as beside it, not between."""
        if piece.run is None or piece.run.kind != "wall":
            return None
        for leg in route.legs:
            if leg.run is not piece.run:
                continue
            if piece.s0 >= leg.lo - self.gap - EPS and piece.s1 <= leg.hi + self.gap + EPS:
                if (leg.hi_corner and piece.s1 >= leg.hi - self.gap - EPS) or (leg.lo_corner and piece.s0 <= leg.lo + self.gap + EPS):
                    return "corner"
                return "between"
        return None

    def host_of(self, item: dict) -> Piece | None:
        placed = self._place(item)
        return placed[0].host if placed and placed[0].kind == "free" else None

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

    # -- the walk along a stretch, through corners
    def _walk(self, run: Run, st: Stretch, going: str, from_s: float, visited: frozenset, corners: bool = True):
        s_end = st.s1 if going == "high" else st.s0
        lo, hi = sorted((from_s, s_end))
        pieces = [p.id for p in st.pieces if min(p.s1, hi) - max(p.s0, lo) > EPS]
        length = hi - lo
        depth = self._end_depth(run, st, s_end)
        if corners and run.kind == "wall":
            end = "high" if going == "high" else "low"
            t_lo = (run.length - s_end) if going == "high" else s_end
            t_from = (run.length - from_s) if going == "high" else from_s
            for other, o_end, sin in self.corners.get((run.key, end), []):
                if other.key in visited or not other.stretches:
                    continue
                y = other.stretches[0] if o_end == "low" else other.stretches[-1]
                t_y = y.s0 if o_end == "low" else other.length - y.s1
                d_b = self._end_depth(other, y, y.s0 if o_end == "low" else y.s1)
                t_b, t_a = d_b / sin, depth / sin
                if t_lo > t_b + self.gap + EPS or t_y > t_a + self.gap + EPS:
                    continue
                a_piece = min(st.pieces, key=lambda p: (max(p.s0 - s_end, s_end - p.s1, 0.0)))
                y_edge = y.s0 if o_end == "low" else y.s1
                b_piece = min(y.pieces, key=lambda p: (max(p.s0 - y_edge, y_edge - p.s1, 0.0)))
                if a_piece.shape.distance(b_piece.shape) > self.gap + EPS:
                    continue
                length = max(0.0, t_from - max(t_lo, t_b))
                t_start = max(t_y, t_a)
                if o_end == "low":
                    sub = self._walk(other, y, "high", t_start, visited | {other.key})
                else:
                    sub = self._walk(other, y, "low", other.length - t_start, visited | {other.key})
                return length + sub[0], pieces + sub[1], True, sub[3]
        return length, pieces, False, self._next(run, s_end, depth, set())

    def _stretch_at(self, run: Run, ref: float, going: str) -> Stretch | None:
        if going == "high":
            return next((s for s in run.stretches if s.s1 > ref + EPS and s.s0 <= ref + self.gap + EPS), None)
        return next((s for s in reversed(run.stretches) if s.s0 < ref - EPS and s.s1 >= ref - self.gap - EPS), None)

    def _side(self, item: dict, run: Run, iv: tuple[float, float], depth: float, going: str, corners: bool = True):
        name = self._name(run, going)
        ref = iv[1] if going == "high" else iv[0]
        st = self._stretch_at(run, ref, going)
        if st is None:
            return Side(name, 0.0, [], False, self._next(run, ref, depth, {item["id"]})), None, ref
        from_s = max(ref, st.s0) if going == "high" else min(ref, st.s1)
        length, pieces, corner, nxt = self._walk(run, st, going, from_s, frozenset({run.key}), corners)
        if nxt == item["id"]:
            nxt = None
        return Side(name, length, list(dict.fromkeys(pieces)), corner, nxt), st, from_s

    def sides(self, item: dict) -> dict[str, Side]:
        placed = self._place(item)
        if placed is None:
            return {"left": Side("left", 0.0, [], False, None), "right": Side("right", 0.0, [], False, None)}
        run, iv, depth = placed
        out = {}
        for going in ("high", "low"):
            side = self._side(item, run, iv, depth, going)[0]
            out[side.name] = side
        if run.kind == "wall":
            return {k: out[k] for k in ("left", "right")}
        return out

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
        s, st, from_s = self._side(item, run, iv, depth, going, corners=False)
        if st is None or s.length <= EPS:
            return Straight(0.0, 0.0, [])
        far = from_s + first_in if going == "high" else from_s - first_in
        lo, hi = sorted((from_s, far))
        inside = [p for p in st.pieces if min(p.s1, hi) - max(p.s0, lo) > EPS]
        return Straight(s.length, min((p.depth for p in inside), default=0.0), s.pieces)

    def under(self, item: dict) -> Under:
        """Landing frontage directly over (an item at or below counter height) or under (a hung item) the item's own span."""
        placed = self._place(item)
        if placed is None:
            return Under(0.0, [])
        run, (i0, i1), _ = placed
        z0 = num(item.get("mount_height")) or 0.0
        h = num(item.get("height"))
        top = z0 + h if h is not None else None
        hmax = self.v["landing_height_max_in"]
        segs, used = [], []
        for p in run.pieces:
            if p.id == item["id"]:
                continue
            over = top is not None and top <= hmax + EPS and (p.top is None or p.top >= top - self.gap - EPS)
            below = z0 > hmax + EPS and (p.top is None or p.top <= z0 + self.gap + EPS)
            lo, hi = max(p.s0, i0), min(p.s1, i1)
            if (over or below) and hi - lo > EPS:
                segs.append((lo, hi))
                used.append(p.id)
        return Under(_union_length(segs), used)

    def across(self, item: dict, edge: Edge, max_distance: float) -> list[Across]:
        """Landing surfaces whose front faces `edge` (face to face within max_distance), nearest first."""
        found: dict[tuple, Across] = {}
        v = self.v
        for run in [*self.wall_runs.values(), *self.free_runs]:
            for p in run.pieces:
                if p.id == item["id"]:
                    continue
                for e in front_edges_of(p.shape, p.item, self.walls, self.poly):
                    parallel = abs(_dot(e.t, run.u)) >= 0.7
                    if not parallel:
                        hit = facing_between(edge, e, v["facing_cutoff_deg"], v["min_facing_overlap_in"], max_distance, v["noise"])
                        if hit:
                            key = ("end", p.id, round(e.a[0], 3), round(e.a[1], 3))
                            found[key] = Across(e.length, hit[0], [p.id])
                        continue
                    for i, st in enumerate(run.stretches):
                        if p not in st.pieces:
                            continue
                        sa, sb = _dot((e.a[0] - run.origin[0], e.a[1] - run.origin[1]), run.u), _dot((e.b[0] - run.origin[0], e.b[1] - run.origin[1]), run.u)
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
        if placed is None or placed[0].kind != "free" or placed[0].host.id == item["id"]:
            return None
        run = placed[0]
        host = run.host
        v = (-run.u[1], run.u[0])
        centre, (a0, l0), (a1, l1) = rect(self.shapes[item["id"]])
        hc = rect(host.shape)[0]
        c_v = _dot((centre[0] - hc[0], centre[1] - hc[1]), v)
        half_v = (l0 * abs(_dot(a0, v)) + l1 * abs(_dot(a1, v))) / 2
        half = run.width / 2
        back_if_minus = half - (c_v + half_v)      # the front faces -v, so the back edge is the +v edge
        back_if_plus = (c_v - half_v) + half       # the front faces +v
        if front is not None:
            return (back_if_plus if _dot(front.n, v) > 0 else back_if_minus), host
        return max(back_if_minus, back_if_plus), host
