"""Mesh checks for the scan review (CAP-52, SPEC §6.2): SCAN-01 corner angles and SCAN-06 scans agreeing.

A mesh scan (e.g. Polycam's GLB) records the real surfaces but labels nothing. A RoomPlan
import labels everything but can square walls and fit cabinet boxes loosely. This module
lines the mesh up with an imported room and measures, from the mesh's own faces:

  * each wall's direction and position (vertical faces near the wall that face into the
    room, skipping doors and windows), so corners can be checked for square;
  * each run of built-ins along a wall (base cabinets low, wall cabinets high): the run's
    front direction and its depth from the wall;
  * the island's countertop height.

Lining up (registration): the mesh's dominant wall direction is matched to the room's in the
four quarter-turns, then a grid search over turn and shift minimizes the distance from
wall-height vertical faces to the room's walls. The fit is refused when fewer than 40% of the
sampled points land within 2 in of a wall, or their median distance is over 3 in.

All angles here are relative: a corner's angle is the difference between its two walls, so a
small error in the overall turn doesn't change it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from mesh_glb import read_glb

M2IN = 1 / 0.0254
WALL_BAND_IN = (40.0, 96.0)        # heights that are mostly bare wall: above furniture, counters and sills
REG_BAND_IN = (36.0, 90.0)         # heights used to line the mesh up with the walls
FACING_COS = math.cos(math.radians(25))
NEAR_WALL_IN = 6.0
MIN_AREA_IN2 = 150.0
AGREE_DEG = 1.5                    # face normals must roughly back up the position-based wall angle
MIN_SPAN_IN = 36.0                 # surface seen along at least this much of the wall
MAX_RMS_IN = 0.6                   # and lying this close to a straight line
MIN_FIT_SHARE = 0.4               # a real room's clutter keeps many faces off the walls; a wrong room scores far lower
MAX_FIT_MEDIAN_IN = 3.0


@dataclass
class Mesh:
    P: np.ndarray        # face centroids, plan (inches): x east, y north (mesh x, -z)
    Z: np.ndarray        # face centroid height above the floor (inches)
    N: np.ndarray        # face normal, plan components (not normalized: vertical faces ~ unit)
    NY: np.ndarray       # face normal, up component
    A: np.ndarray        # face area (in²)


@dataclass
class Registration:
    turn_deg: float
    shift: tuple[float, float]
    share_within_2in: float
    median_in: float
    ok: bool


@dataclass
class WallFit:
    wall: str
    tilt_line: float         # degrees, the measured surface vs the model wall (+ = turned counter-clockwise),
                             # from the surface's positions along the wall (a straight-line fit)
    tilt_normals: float      # the same from the faces' normals: a cross-check, noisier on scanned meshes
    offset_in: float         # measured surface, inches into the room from the model's wall line (+ = inside)
    span_in: float           # how much of the wall's length the surface covers
    rms_in: float            # scatter of the surface around its fitted line
    area_in2: float

    @property
    def tilt(self) -> float:
        return self.tilt_line

    @property
    def reliable(self) -> bool:
        return (self.span_in >= MIN_SPAN_IN and self.rms_in <= MAX_RMS_IN
                and abs(self.tilt_normals - self.tilt_line) <= AGREE_DEG)


@dataclass
class RunFit:
    wall: str
    level: str               # "base" | "wall-cabinet"
    items: list[str]
    tilt: float              # front direction vs the model wall (degrees), from a straight-line fit
    tilt_normals: float      # cross-check from the faces' normals
    front_in: float          # front face, inches into the room from the model's wall line
    span_in: float
    rms_in: float
    area_in2: float

    @property
    def reliable(self) -> bool:
        return self.span_in >= 24 and self.rms_in <= MAX_RMS_IN and abs(self.tilt - self.tilt_normals) <= AGREE_DEG


@dataclass
class MeshReport:
    registration: Registration
    walls: dict[str, WallFit] = field(default_factory=dict)
    runs: list[RunFit] = field(default_factory=list)
    tops: dict[str, float] = field(default_factory=dict)     # item ID -> measured top height (in)


# --------------------------------------------------------------------------- loading

def load_mesh(path) -> Mesh:
    V, F = read_glb(path)
    tri = V[F]                                            # (m, 3, 3) meters
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    norm = np.linalg.norm(cross, axis=1)
    keep = norm > 1e-12
    tri, cross, norm = tri[keep], cross[keep], norm[keep]
    n = cross / norm[:, None]
    c = tri.mean(axis=1)
    area = norm / 2 * M2IN ** 2
    y_in = c[:, 1] * M2IN
    up = n[:, 1] > 0.9
    if not up.any():
        raise ValueError("the mesh has no floor (no upward-facing surfaces)")
    hist, edges = np.histogram(y_in[up], bins=np.arange(y_in[up].min() - 1, y_in[up].max() + 1.5, 0.5), weights=area[up])
    mode = edges[hist.argmax()] + 0.25
    near = up & (np.abs(y_in - mode) < 1.0)
    floor = _weighted_median(y_in[near], area[near])        # the floor's own height, not its histogram bin
    return Mesh(P=np.c_[c[:, 0], -c[:, 2]] * M2IN, Z=y_in - floor, N=np.c_[n[:, 0], -n[:, 2]], NY=n[:, 1], A=area)


def transformed(mesh: Mesh, turn_deg: float, shift: tuple[float, float]) -> Mesh:
    t = math.radians(turn_deg)
    R = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    return Mesh(P=mesh.P @ R.T + np.array(shift), Z=mesh.Z, N=mesh.N @ R.T, NY=mesh.NY, A=mesh.A)


# --------------------------------------------------------------------------- registration

def _segments(room: dict) -> np.ndarray:
    return np.array([[*w["from"], *w["to"]] for w in room["walls"]], dtype=float)


def _distance_grid(segs: np.ndarray, pad: float = 60.0, res: float = 1.0):
    x0, y0 = segs[:, [0, 2]].min() - pad, segs[:, [1, 3]].min() - pad
    x1, y1 = segs[:, [0, 2]].max() + pad, segs[:, [1, 3]].max() + pad
    xs, ys = np.arange(x0, x1, res), np.arange(y0, y1, res)
    gx, gy = np.meshgrid(xs, ys)
    pts = np.c_[gx.ravel(), gy.ravel()]
    best = np.full(len(pts), np.inf)
    for ax, ay, bx, by in segs:
        d = np.array([bx - ax, by - ay])
        L2 = max(d @ d, 1e-9)
        t = np.clip(((pts - [ax, ay]) @ d) / L2, 0, 1)
        best = np.minimum(best, np.hypot(*(pts - ([ax, ay] + t[:, None] * d)).T))
    return best.reshape(gy.shape), (x0, y0, res)


def _lookup(grid, origin, Q: np.ndarray, cap: float) -> np.ndarray:
    x0, y0, res = origin
    ix = ((Q[:, 0] - x0) / res).astype(int)
    iy = ((Q[:, 1] - y0) / res).astype(int)
    ok = (ix >= 0) & (ix < grid.shape[1]) & (iy >= 0) & (iy < grid.shape[0])
    d = np.full(len(Q), cap)
    d[ok] = np.minimum(grid[iy[ok], ix[ok]], cap)
    return d


def _dominant_mod90(angles_deg: np.ndarray, weights: np.ndarray) -> float:
    h, e = np.histogram(angles_deg % 90, bins=360, range=(0, 90), weights=weights)
    h = np.convolve(np.r_[h[-4:], h, h[:4]], np.ones(5) / 5, "same")[4:-4]
    return float((e[h.argmax()] + e[h.argmax() + 1]) / 2)


def register(mesh: Mesh, room: dict, samples: int = 4000, seed: int = 0) -> Registration:
    segs = _segments(room)
    vert = (np.abs(mesh.NY) < 0.2) & (mesh.Z > REG_BAND_IN[0]) & (mesh.Z < REG_BAND_IN[1])
    if vert.sum() < 50:
        return Registration(0.0, (0.0, 0.0), 0.0, float("inf"), False)
    az_mesh = _dominant_mod90(np.degrees(np.arctan2(mesh.N[vert, 1], mesh.N[vert, 0])), mesh.A[vert])
    wall_dirs = np.degrees(np.arctan2(segs[:, 3] - segs[:, 1], segs[:, 2] - segs[:, 0]))
    az_room = _dominant_mod90(wall_dirs, np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1]))
    rng = np.random.default_rng(seed)
    idx = np.flatnonzero(vert)
    pick = rng.choice(idx, size=min(samples, len(idx)), replace=False, p=mesh.A[idx] / mesh.A[idx].sum())
    pts = mesh.P[pick]
    grid, origin = _distance_grid(segs)
    room_mid = np.array([(segs[:, [0, 2]].min() + segs[:, [0, 2]].max()) / 2, (segs[:, [1, 3]].min() + segs[:, [1, 3]].max()) / 2])

    def rotate(Q, deg):
        t = math.radians(deg)
        return Q @ np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]]).T

    best = (np.inf, 0.0, (0.0, 0.0))
    for k in range(4):
        turn = az_room - az_mesh + 90 * k
        Q = rotate(pts, turn)
        base = room_mid - np.median(Q, axis=0)
        for dx in np.arange(-96, 97, 6.0):
            for dy in np.arange(-96, 97, 6.0):
                s = _lookup(grid, origin, Q + base + [dx, dy], 12.0).mean()
                if s < best[0]:
                    best = (s, turn, tuple(base + [dx, dy]))
    _, turn0, shift0 = best
    fine, fine_origin = _distance_grid(segs, res=0.25)
    for step_t, step_s, span_t, span_s, cap in ((0.25, 1.0, 2.0, 6.0, 6.0), (0.05, 0.25, 0.3, 1.5, 3.0)):
        g, go = (grid, origin) if step_s >= 1.0 else (fine, fine_origin)
        best = (np.inf, turn0, shift0)
        for turn in np.arange(turn0 - span_t, turn0 + span_t + 1e-9, step_t):
            Q = rotate(pts, turn)
            # turning about the origin moves the cloud: keep its middle where the coarse fit put it
            keep = rotate(pts, turn0).mean(axis=0) - Q.mean(axis=0)
            for dx in np.arange(-span_s, span_s + 1e-9, step_s):
                for dy in np.arange(-span_s, span_s + 1e-9, step_s):
                    sh = np.array(shift0) + keep + [dx, dy]
                    s = _lookup(g, go, Q + sh, cap).mean()
                    if s < best[0]:
                        best = (s, turn, tuple(sh))
        _, turn0, shift0 = best
    d = _lookup(fine, fine_origin, rotate(pts, turn0) + shift0, 99.0)
    share = float((d < 2.0).mean())
    median = float(np.median(d))
    return Registration(float(turn0), (float(shift0[0]), float(shift0[1])), share, median,
                        share >= MIN_FIT_SHARE and median <= MAX_FIT_MEDIAN_IN)


# --------------------------------------------------------------------------- measuring

def _wall_frame(wall: dict, out: tuple[float, float]):
    a = np.array(wall["from"], float)
    b = np.array(wall["to"], float)
    L = float(np.linalg.norm(b - a))
    u = (b - a) / L
    inward = -np.array(out, float)
    return a, u, inward, L


def _tilt_from_normals(N: np.ndarray, A: np.ndarray, inward: np.ndarray) -> float:
    ang = np.degrees(np.arctan2(N[:, 0] * inward[1] - N[:, 1] * inward[0], N @ inward))
    med = np.median(ang)
    keep = np.abs(ang - med) < 8
    # a surface turned counter-clockwise has its normal turned counter-clockwise too
    return float(-np.average(ang[keep], weights=A[keep]))


def _weighted_median(x: np.ndarray, w: np.ndarray) -> float:
    o = np.argsort(x)
    cw = np.cumsum(w[o])
    return float(x[o][np.searchsorted(cw, cw[-1] / 2)])


def _line_tilt(s: np.ndarray, off: np.ndarray, w: np.ndarray, sign: float) -> tuple[float, float]:
    """(tilt in degrees, rms scatter in inches) of a trimmed straight-line fit of offset along the wall."""
    keep = np.ones(len(s), bool)
    slope, sd = 0.0, 0.0
    for _ in range(4):
        slope, icept = np.polyfit(s[keep], off[keep], 1, w=np.sqrt(w[keep]))
        r = off - (slope * s + icept)
        sd = math.sqrt(np.average(r[keep] ** 2, weights=w[keep]))
        keep = np.abs(r) < max(0.5, 2 * sd)
    # offset growing into the room along the wall = the surface turned towards the inside, which is
    # counter-clockwise when the room lies to the left of the wall's direction (sign +1)
    return float(sign * math.degrees(math.atan(slope))), float(sd)


def outward_normal(wall: dict, room_poly) -> tuple[float, float]:
    from shapely.geometry import Point
    (ax, ay), (bx, by) = wall["from"], wall["to"]
    L = math.hypot(bx - ax, by - ay)
    nx, ny = (by - ay) / L, -(bx - ax) / L
    mid = ((ax + bx) / 2, (ay + by) / 2)
    if room_poly.contains(Point(mid[0] + nx, mid[1] + ny)):
        nx, ny = -nx, -ny
    return nx, ny


def measure_wall(m: Mesh, wall: dict, out, openings: list[dict], ceiling: float) -> WallFit | None:
    a, u, inward, L = _wall_frame(wall, out)
    s = (m.P - a) @ u
    off = (m.P - a) @ inward
    top = min(float(wall.get("height") or ceiling or 96), WALL_BAND_IN[1]) - 6
    sel = (np.abs(m.NY) < 0.2) & (m.Z > WALL_BAND_IN[0]) & (m.Z < top) & (s > 4) & (s < L - 4) \
        & (np.abs(off) < NEAR_WALL_IN) & ((m.N @ inward) > FACING_COS)
    for o in openings:
        if o["wall"] == wall["id"]:
            lo = float(o["offset"] if not isinstance(o["offset"], dict) else o["offset"]["v"])
            width = o["width"]["v"] if isinstance(o["width"], dict) else o["width"]
            sel &= ~((s > lo - 2) & (s < lo + float(width) + 2))
    if m.A[sel].sum() < MIN_AREA_IN2:
        return None
    # keep the surface itself: within 2 in of where most of it is (drops pictures, trim, shelves)
    sel &= np.abs(off - _weighted_median(off[sel], m.A[sel])) < 2.0
    if m.A[sel].sum() < MIN_AREA_IN2:
        return None
    tn = _tilt_from_normals(m.N[sel], m.A[sel], inward)
    tl, rms = _line_tilt(s[sel], off[sel], m.A[sel], float(np.sign(u[0] * inward[1] - u[1] * inward[0])))
    lo, hi = np.percentile(s[sel], [3, 97])
    return WallFit(wall["id"], tl, tn, _weighted_median(off[sel], m.A[sel]), float(hi - lo), rms, float(m.A[sel].sum()))


def measure_run(m: Mesh, wall: dict, out, items: list[dict], level: str, wall_offset: float) -> RunFit | None:
    """The front of a run of built-ins: items is [{id, s0, s1, z0, z1, front}] along this wall."""
    a, u, inward, L = _wall_frame(wall, out)
    s = (m.P - a) @ u
    off = (m.P - a) @ inward
    lo, hi = min(i["s0"] for i in items) + 2, max(i["s1"] for i in items) - 2
    z0, z1 = min(i["z0"] for i in items) + 4, max(i["z1"] for i in items) - 4
    far = max(i["front"] for i in items) + 10
    sel = (np.abs(m.NY) < 0.2) & (m.Z > z0) & (m.Z < z1) & (s > lo) & (s < hi) \
        & (off > wall_offset + 4) & (off < far) & ((m.N @ inward) > FACING_COS)
    if m.A[sel].sum() < MIN_AREA_IN2 / 2:
        return None
    sel &= np.abs(off - _weighted_median(off[sel], m.A[sel])) < 2.0     # the door faces, not handles or toe kicks
    if m.A[sel].sum() < MIN_AREA_IN2 / 2:
        return None
    tl, rms = _line_tilt(s[sel], off[sel], m.A[sel], float(np.sign(u[0] * inward[1] - u[1] * inward[0])))
    lo_s, hi_s = np.percentile(s[sel], [3, 97])
    return RunFit(wall["id"], level, [i["id"] for i in items], tl, _tilt_from_normals(m.N[sel], m.A[sel], inward),
                  _weighted_median(off[sel], m.A[sel]), float(hi_s - lo_s), rms, float(m.A[sel].sum()))


def measure_top(m: Mesh, shape, lo: float, hi: float) -> float | None:
    """Height of the upward-facing surface inside a footprint (e.g. an island's countertop)."""
    from shapely import contains_xy
    inner = shape.buffer(-3)
    if inner.is_empty:
        return None
    sel = (m.NY > 0.9) & (m.Z > lo) & (m.Z < hi)
    idx = np.flatnonzero(sel)
    if not len(idx):
        return None
    inside = contains_xy(inner, m.P[idx, 0], m.P[idx, 1])
    if m.A[idx[inside]].sum() < 40:
        return None
    return _weighted_median(m.Z[idx[inside]], m.A[idx[inside]])
