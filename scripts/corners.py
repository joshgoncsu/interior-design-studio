"""Corner shapes of a fixture (SPEC 5.2, 7.3): a 45-degree cut (`clip`) or a rounded corner (`radius`) on any of its four
corners, named as you see them facing the fixture from its front (the room side; on a wall fixture, as you face the wall).

One place works out which corner is which in the house frame and what the shaped outline is, shared by the validator
(size limits), the snapshot (the outline the viewer draws) and the tests. The fixture's rectangle (`footprint`) is never
changed: the clearance and walkway checks keep using it, so a cut corner only ever adds room."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Point, Polygon

CORNER_NAMES = ("front-left", "front-right", "back-left", "back-right")
SHAPES = ("clip", "radius")
# the countertop alone takes the corner on these; any other fixture's whole box does
TOP_KINDS = frozenset({"base-cabinet", "counter", "island", "peninsula", "vanity"})
ARC_STEPS = 6                       # segments in a rounded corner
TOP_THICKNESS_IN = 1.5              # the slab drawn in 3D over a cabinet whose top is cut


def num(v: Any) -> float | None:
    if isinstance(v, dict):
        v = v.get("v")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def scope_of(fx_or_kind: dict | str) -> str:
    """'top' when the corners shape the countertop only, 'box' when they shape the whole fixture: the fixture's own
    `corner_scope`, else 'top' for a counter kind and 'box' for any other."""
    if isinstance(fx_or_kind, str):
        return "top" if fx_or_kind in TOP_KINDS else "box"
    return fx_or_kind.get("corner_scope") or scope_of(fx_or_kind["kind"])


def frame(fx: dict, walls: dict[str, dict], room_poly: Polygon) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]] | None:
    """(origin, right, front): the fixture's back-left corner, the unit vector to its right and the unit vector toward its
    front, as seen facing it from the room. A point at (s, t) inches (s from the left, t from the back) is
    origin + s * right + t * front. A fixture on a wall has its back on the wall and its front toward the room; a freestanding
    one has its front on its -y side before rotation, so at rotation 0 you face it from the south."""
    w, d = num(fx.get("width")), num(fx.get("depth"))
    if not w or not d:
        return None
    if "position" in fx:
        x, y = fx["position"]
        th = math.radians(fx.get("rotation", 0) or 0)
        e1, e2 = (math.cos(th), math.sin(th)), (-math.sin(th), math.cos(th))
        o = (x - e1[0] * w / 2 + e2[0] * d / 2, y - e1[1] * w / 2 + e2[1] * d / 2)
        return o, e1, (-e2[0], -e2[1])
    wall = walls.get(fx.get("wall", ""))
    if wall is None or "offset" not in fx:
        return None
    (ax, ay), (bx, by) = wall["from"], wall["to"]
    length = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / length, (by - ay) / length
    nx, ny = -uy, ux
    if not room_poly.contains(Point(ax + ux * length / 2 + nx * 2, ay + uy * length / 2 + ny * 2)):
        nx, ny = -nx, -ny
    right = (-ny, nx)               # facing the wall (direction -n), your right hand
    off = num(fx["offset"]) or 0.0
    p0 = (ax + ux * off, ay + uy * off)
    if ux * right[0] + uy * right[1] > 0:       # the wall runs left to right as you face it: the offset edge is the left one
        o = p0
    else:
        o = (p0[0] + ux * w, p0[1] + uy * w)
    return o, right, (nx, ny)


def corner_specs(fx: dict) -> dict[str, tuple[str, float]]:
    """{corner name: (shape, size in inches)} for the corners the fixture names and that carry a readable size."""
    out = {}
    for name in CORNER_NAMES:
        c = (fx.get("corners") or {}).get(name)
        if not isinstance(c, dict):
            continue
        for shape in SHAPES:
            size = num(c.get(shape))
            if shape in c and size is not None:
                out[name] = (shape, size)
    return out


def local_outline(w: float, d: float, specs: dict[str, tuple[str, float]]) -> list[tuple[float, float]]:
    """The fixture's outline in (s, t) inches, walked back-left, back-right, front-right, front-left, with each named
    corner cut or rounded. Sizes are taken as given (the validator keeps them within half the width and depth)."""
    verts = [("back-left", (0.0, 0.0)), ("back-right", (w, 0.0)), ("front-right", (w, d)), ("front-left", (0.0, d))]
    pts: list[tuple[float, float]] = []
    for i, (name, v) in enumerate(verts):
        spec = specs.get(name)
        if not spec:
            pts.append(v)
            continue
        shape, size = spec
        p, n = verts[i - 1][1], verts[(i + 1) % 4][1]
        a = ((p[0] - v[0]) / math.hypot(p[0] - v[0], p[1] - v[1]), (p[1] - v[1]) / math.hypot(p[0] - v[0], p[1] - v[1]))
        b = ((n[0] - v[0]) / math.hypot(n[0] - v[0], n[1] - v[1]), (n[1] - v[1]) / math.hypot(n[0] - v[0], n[1] - v[1]))
        start, end = (v[0] + a[0] * size, v[1] + a[1] * size), (v[0] + b[0] * size, v[1] + b[1] * size)
        if shape == "clip":
            pts += [start, end]
            continue
        c = (v[0] + (a[0] + b[0]) * size, v[1] + (a[1] + b[1]) * size)
        for k in range(ARC_STEPS + 1):
            th = math.pi / 2 * k / ARC_STEPS
            pts.append((c[0] + size * (-b[0] * math.cos(th) - a[0] * math.sin(th)),
                        c[1] + size * (-b[1] * math.cos(th) - a[1] * math.sin(th))))
    return pts


def outline(fx: dict, walls: dict[str, dict], room_poly: Polygon, ndigits: int = 2) -> list[list[float]] | None:
    """The shaped outline in house-frame inches, or None when the fixture names no usable corner (or has no frame)."""
    specs = corner_specs(fx)
    fr = frame(fx, walls, room_poly)
    if not specs or fr is None:
        return None
    (ox, oy), r, f = fr
    w, d = num(fx["width"]), num(fx["depth"])
    return [[round(ox + s * r[0] + t * f[0], ndigits), round(oy + s * r[1] + t * f[1], ndigits)] for s, t in local_outline(w, d, specs)]


def corner_problems(fx: dict) -> list[str]:
    """Why a fixture's corners are not allowed: each size more than 0 and at most half the width and half the depth.
    (A size is the leg of a cut or a radius, so two neighbours of equal size meet at most in the middle of an edge.)"""
    out = []
    w, d = num(fx.get("width")), num(fx.get("depth"))
    for name in CORNER_NAMES:
        c = (fx.get("corners") or {}).get(name)
        if not isinstance(c, dict):
            continue
        given = [s for s in SHAPES if s in c]
        if len(given) != 1:
            out.append(f"{name}: give one of clip or radius")
            continue
        size = num(c[given[0]])
        if size is None:
            continue
        if size <= 0:
            out.append(f"{name}: {given[0]} must be more than 0")
        elif w and d and size > min(w, d) / 2 + 1e-9:
            out.append(f"{name}: {given[0]} {size:g} in is more than half the fixture's {'width' if w <= d else 'depth'} "
                       f"({min(w, d) / 2:g} in)")
    return out


def scope_problems(fx: dict) -> list[str]:
    """`corner_scope` without corners, or `top` on a kind that has no countertop."""
    scope = fx.get("corner_scope")
    if scope is None:
        return []
    out = []
    if not fx.get("corners"):
        out.append("corner_scope is set but there are no corners")
    if scope == "top" and fx.get("kind") not in TOP_KINDS:
        out.append(f"corner_scope top is for a counter, base cabinet, island, peninsula or vanity, not a {fx.get('kind')}")
    return out


COMPASS = (("e", (1, 0)), ("n", (0, 1)), ("w", (-1, 0)), ("s", (0, -1)))


def compass(v: tuple[float, float]) -> str:
    """The compass side (house frame: x east, y north) a direction points to most."""
    return max(COMPASS, key=lambda c: v[0] * c[1][0] + v[1] * c[1][1])[0]


def standouts(fx: dict, walls: dict[str, dict], room_poly: Polygon) -> list[tuple[str, str]]:
    """[(corner name, owner-facing line)] for each countertop-only corner larger than the recorded overhang on both of its
    sides: the square cabinet corner then stands out past the cut. A side with no recorded overhang counts as none."""
    fr = frame(fx, walls, room_poly)
    if fr is None or scope_of(fx) != "top":
        return []
    _, r, f = fr
    side = {"front": compass(f), "back": compass((-f[0], -f[1])), "left": compass((-r[0], -r[1])), "right": compass(r)}
    out = []
    for name, (shape, size) in corner_specs(fx).items():
        a, b = name.split("-")
        have = max(num((fx.get("overhang") or {}).get(side[k])) or 0.0 for k in (a, b))
        if size > have + 1e-9:
            word = "cut" if shape == "clip" else "rounding"
            out.append((name, f"{name.capitalize()} corner: the square cabinet corner stands out past the {size:g} in {word} "
                              f"(overhang on those sides: {have:g} in). Set corner_scope: box to cut the cabinet too."))
    return out


def describe(name: str, shape: str, size: float) -> str:
    """'Front-right corner: 3 in angled cut' (owner-facing)."""
    n = f"{size:g}"
    return f"{name.capitalize()} corner: {n} in " + ("angled cut" if shape == "clip" else "rounded")
