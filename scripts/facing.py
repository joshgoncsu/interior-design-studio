"""Which fronts face each other: the one rule behind the work aisles (KIT-01/02) and the capture checklist's island
aisle items, so the capture checklist never asks about a pair the checker would not evaluate."""

from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient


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


def front_edges_of(shape: Polygon, item: dict, walls: dict, room_poly: Polygon) -> list[Edge]:
    """The edges of an item a person stands in front of: the front of a fixture on a wall, and every free edge of an
    island, a peninsula or any freestanding fixture (an edge flush against a wall doesn't count)."""
    edges = poly_edges(shape)
    wall = walls.get(item.get("wall", ""))
    if wall is not None and item["kind"] not in ("island", "peninsula"):
        line = LineString([wall["from"], wall["to"]])
        return [max(edges, key=lambda e: line.distance(Point((e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2)))]
    boundary = room_poly.exterior
    return [e for e in edges if boundary.distance(Point((e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2)) > 1.0]


def facing_between(ea: Edge, eb: Edge, cutoff_deg: float, min_overlap: float, lookahead: float, noise: float):
    """(gap, lo, hi) when front `eb` faces front `ea`, else None. Fronts face when their normals are within
    `cutoff_deg` of opposite, they overlap along `ea` by at least `min_overlap`, and the gap is within the look-ahead."""
    cutoff = math.cos(math.radians(cutoff_deg))
    if dot(ea.n, eb.n) > -cutoff:
        return None
    s0, s1 = (dot((eb.a[0] - ea.a[0], eb.a[1] - ea.a[1]), ea.t), dot((eb.b[0] - ea.a[0], eb.b[1] - ea.a[1]), ea.t))
    lo, hi = max(0.0, min(s0, s1)), min(ea.length, max(s0, s1))
    if hi - lo < min_overlap or s0 == s1:
        return None

    def point_on_b(s: float) -> tuple[float, float]:
        u = (s - s0) / (s1 - s0)
        return eb.a[0] + u * (eb.b[0] - eb.a[0]), eb.a[1] + u * (eb.b[1] - eb.a[1])
    gap = min(dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.n) for p in (point_on_b(lo), point_on_b(hi)))
    if gap < -noise or gap > lookahead:
        return None
    return max(gap, 0.0), lo, hi
