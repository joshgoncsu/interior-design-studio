#!/usr/bin/env python3
"""Import a RoomTrace (Apple RoomPlan) scan into a studio room file (SPEC §6 CAP-02, Phase 1).

Reads the RoomTrace JSON export (walls, doors, windows, open passages, floor outline,
compass heading) and, optionally, the USDZ export of the same capture (RoomPlan's
labeled boxes for cabinets, appliances and furniture). Writes one `rooms/<id>.yaml`
that validates against schema v1.

Frame (SPEC §5.1). The scan's plan frame is turned into the house frame
(x = plan east, y = plan north):
  * the plan is rotated so its dominant wall direction lines up with the axes;
  * of the four axis directions, the one closest to the scan's compass north
    becomes plan north (or set it with --rotation);
  * the origin is the start corner of one scan wall (--origin-wall, default 1).
Walls keep their scanned angles: rooms that aren't square stay that way.

What gets dropped or inferred (all reported, and listed in the room's notes):
  * stub walls lying along a longer wall (RoomPlan joins), so every wall sits on
    one outline edge (GT-01);
  * RoomPlan "Storage" boxes become base cabinets, wall cabinets or an island by
    size and position; anything else stays a movable object of kind `storage`;
  * a "Stove" box on top of an "Oven" box becomes one range.

Every value inherits the room's provenance: source scan, the evidence ID, the scan
date and confidence M (SPEC §4.4). Tape checks later override single values.

Zones (open-plan rooms) aren't in a scan. They are carried over from --zones-from (any
YAML with a `zones:` list), or from the existing --out file when re-importing, and each
fixture and object is assigned to the zone that holds its center. Re-importing also keeps
the notes and facts added by hand to walls, openings, fixtures and objects with the same
ID (notes, where a door leads, door swing, fuel, appliance doors, measured values).

Re-import safety (when --out already exists):
  * the new outline must match the old one (within 6 in), or the import stops (exit 3):
    a different capture sits in a different scan frame, and carrying zones, IDs and tape
    values across would put them in the wrong place. --force overrides.
  * a fixture or object keeps its old ID when one of the same kind sits within 6 in, so
    tape values and notes stay with the same cabinet; items the scan no longer sees are
    reported; items added by hand (no "RoomPlan" label) are kept.
  * without --usdz, the existing fixtures and objects are kept as they are.

Usage:
  python scripts/import_roomtrace.py SCAN.json --usdz SCAN.usdz --out rooms/ROOM.yaml \\
      --room-id kitchen --room-name "Kitchen" \\
      --evidence ev-scan-roomtrace-YYYY-MM-DD [--floor f1] [--origin-wall 1] [--rotation DEG] \\
      [--zones-from FILE] [--json]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from shapely.geometry import Point, Polygon

import yamlio
from validate import item_center, num

M_TO_IN = 1 / 0.0254
SCAN = "scan"                # provenance source for everything this script writes
SCAN_CONF = "M"              # scans start at M until the bake-off promotes an app (SPEC §4.4)
STUB_TOLERANCE_IN = 0.75     # a wall this close to a longer wall's line, and inside its span, is a stub
WALL_ATTACH_IN = 6.0         # a cabinet whose back is this close to a wall is attached to it
STOVE_OVEN_MERGE_IN = 8.0
HUNG_OBJECT_IN = 6.0         # a movable box whose underside is at least this far off the floor hangs on a wall

# RoomPlan categories that map straight to a fixture kind.
FIXTURE_KINDS = {
    "refrigerator": "refrigerator", "dishwasher": "dishwasher", "sink": "sink", "fireplace": "fireplace",
    "washer": "washer", "washerdryer": "washer", "dryer": "dryer", "toilet": "toilet", "bathtub": "tub",
    "oven": "range", "stove": "range",
}
SHORT_ID = {"base-cabinet": "base", "wall-cabinet": "upper", "refrigerator": "fridge"}


# --------------------------------------------------------------------------- frame

@dataclass
class Frame:
    """Scan plan (x right, y down, inches) -> house frame (x east, y north, inches)."""
    rotation_deg: float      # counterclockwise, applied after flipping the scan's y axis
    origin: tuple[float, float]  # house-frame point (before translation) that becomes (0, 0)
    true_north_offset_deg: float | None

    def point(self, x: float, y: float) -> tuple[float, float]:
        fx, fy = x, -y
        c, s = math.cos(math.radians(self.rotation_deg)), math.sin(math.radians(self.rotation_deg))
        return (fx * c - fy * s - self.origin[0], fx * s + fy * c - self.origin[1])

    def inverse(self, p: tuple[float, float]) -> tuple[float, float]:
        """A house-frame point back in the scan plan (the reverse of `point`)."""
        hx, hy = p[0] + self.origin[0], p[1] + self.origin[1]
        c, s = math.cos(math.radians(self.rotation_deg)), math.sin(math.radians(self.rotation_deg))
        return hx * c + hy * s, hx * s - hy * c

    def direction(self, dx: float, dy: float) -> tuple[float, float]:
        fx, fy = dx, -dy
        c, s = math.cos(math.radians(self.rotation_deg)), math.sin(math.radians(self.rotation_deg))
        return (fx * c - fy * s, fx * s + fy * c)


def _flip_angle(dx: float, dy: float) -> float:
    """Angle (deg, counterclockwise) of a scan-plan direction after flipping y."""
    return math.degrees(math.atan2(-dy, dx))


def dominant_axis_deg(walls: list[dict]) -> float:
    """Length-weighted mean wall direction modulo 90°, in the flipped scan frame, in (-45, 45]."""
    sx = sy = 0.0
    for w in walls:
        a = math.radians(_flip_angle(w["endPoint"]["x"] - w["startPoint"]["x"], w["endPoint"]["y"] - w["startPoint"]["y"]))
        sx += w["length"] * math.cos(4 * a)
        sy += w["length"] * math.sin(4 * a)
    return math.degrees(math.atan2(sy, sx)) / 4


def build_frame(plan: dict, origin_wall: int, rotation: float | None) -> tuple[Frame, list[str]]:
    notes: list[str] = []
    north = plan.get("orientation", {}).get("northVector")
    north_deg = _flip_angle(north["x"], north["y"]) if north else None
    if rotation is None:
        axis = dominant_axis_deg(plan["walls"])
        candidates = [axis + k * 90 for k in range(4)]
        if north_deg is None:
            plan_north = candidates[1]
            notes.append("no compass heading in the scan: plan north is the dominant wall axis + 90°")
        else:
            plan_north = min(candidates, key=lambda a: abs((a - north_deg + 180) % 360 - 180))
        rotation = 90 - plan_north
    rotation = (rotation + 180) % 360 - 180
    tno = None
    if north_deg is not None:
        house_north = north_deg + rotation           # true north's angle in the house frame
        tno = round((90 - house_north + 180) % 360 - 180, 1)  # clockwise from plan north
    frame = Frame(rotation, (0.0, 0.0), tno)
    walls = plan["walls"]
    if not 1 <= origin_wall <= len(walls):
        raise SystemExit(f"--origin-wall must be 1..{len(walls)}")
    sp = walls[origin_wall - 1]["startPoint"]
    frame.origin = frame.point(sp["x"], sp["y"])
    return frame, notes


# --------------------------------------------------------------------------- geometry helpers

def r2(v: float) -> float:
    return round(v + 0.0, 2) if abs(v) >= 0.005 else 0.0


def pt(p: tuple[float, float]) -> list[float]:
    return [r2(p[0]), r2(p[1])]


def seg_len(a, b) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def stub_of(w: dict, others: list[dict]) -> dict | None:
    """The longer wall this wall lies along (inside its span), if any."""
    a = (w["startPoint"]["x"], w["startPoint"]["y"])
    b = (w["endPoint"]["x"], w["endPoint"]["y"])
    for o in others:
        if o is w or o["length"] <= w["length"]:
            continue
        p = (o["startPoint"]["x"], o["startPoint"]["y"])
        q = (o["endPoint"]["x"], o["endPoint"]["y"])
        L = seg_len(p, q)
        ux, uy = (q[0] - p[0]) / L, (q[1] - p[1]) / L
        ok = True
        for c in (a, b):
            along = (c[0] - p[0]) * ux + (c[1] - p[1]) * uy
            across = abs(-(c[0] - p[0]) * uy + (c[1] - p[1]) * ux)
            if across > STUB_TOLERANCE_IN or along < -STUB_TOLERANCE_IN or along > L + STUB_TOLERANCE_IN:
                ok = False
        if ok:
            return o
    return None


# --------------------------------------------------------------------------- USDZ (RoomPlan parametric boxes)

NUM = r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?"


@dataclass
class Box:
    name: str
    category: str
    w: float   # inches, along the box's local x
    h: float   # inches, vertical
    d: float   # inches, along the box's local z
    cx: float  # scan plan x (inches)
    cy: float  # scan plan y (inches)
    cz: float  # height of the center in the scan (inches)
    ux: float  # box local x axis in the scan plan (unit vector)
    uy: float


def read_usdz_boxes(path: Path) -> tuple[list[Box], float | None]:
    """RoomPlan parametric object boxes and the floor height from a RoomTrace USDZ (text USDA inside)."""
    boxes: list[Box] = []
    floor_z = None
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            if "/Parametric/" not in f"/{name}" or not name.endswith(".usda") or "/Walls/" in name:
                continue
            text = z.read(name).decode("utf-8", "replace")
            cat = re.search(r'string Category = "([^"]+)"', text)
            mat = re.search(r"xformOp:transform = \((.*)\)\s*$", text, re.M)
            if not cat or not mat:
                continue
            vals = [float(v) for v in re.findall(NUM, mat.group(1))]
            if len(vals) != 16:
                continue
            rows = [vals[i:i + 4] for i in range(0, 16, 4)]
            if "/Floors/" in name:
                floor_z = rows[3][1] * M_TO_IN
                continue
            sc = re.search(r"xformOp:scale = \(([^)]*)\)", text)
            if not sc:
                continue
            w, h, d = (float(v) * M_TO_IN for v in sc.group(1).split(","))
            ax = rows[0]
            n = math.hypot(ax[0], ax[2]) or 1.0
            boxes.append(Box(Path(name).stem, cat.group(1), w, h, d,
                             rows[3][0] * M_TO_IN, rows[3][2] * M_TO_IN, rows[3][1] * M_TO_IN,
                             ax[0] / n, ax[2] / n))
    return boxes, floor_z


# --------------------------------------------------------------------------- import

@dataclass
class Result:
    room: dict
    frame: Frame
    notes: list[str] = field(default_factory=list)
    dropped_walls: list[int] = field(default_factory=list)
    scan_area_in2: float | None = None   # the scan's own floor area, for the GT-01 area check

    @property
    def model_area_in2(self) -> float:
        return Polygon(self.room["polygon"]).area

    @property
    def area_diff_pct(self) -> float | None:
        if not self.scan_area_in2:
            return None
        return 100 * (self.model_area_in2 - self.scan_area_in2) / self.scan_area_in2


def _norm_rotation(deg: float) -> float:
    """Boxes are symmetric under a half turn: keep rotations in (-90, 90]."""
    deg = (deg + 180) % 180
    return r2(deg - 180 if deg > 90 else deg)


def import_scan(scan: dict, boxes: list[Box] | None, floor_z: float | None, *, room_id: str, room_name: str,
                floor: str, evidence: str, date: str, origin_wall: int = 1, rotation: float | None = None,
                zones: list[dict] | None = None) -> Result:
    plan = scan.get("floorPlan") or scan["rooms"][0]
    frame, notes = build_frame(plan, origin_wall, rotation)
    walls_in = plan["walls"]

    # walls (scan numbering kept in the IDs so they match the RoomTrace PDF)
    dropped: list[int] = []
    walls_out: list[dict] = []
    wall_geom: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
    scan_wall_id: dict[str, str] = {}
    stub_host: dict[str, dict] = {}
    room_height = plan.get("height")
    for n, w in enumerate(walls_in, start=1):
        host = stub_of(w, walls_in)
        if host is not None:
            dropped.append(n)
            stub_host[w["id"]] = host
            continue
        a = frame.point(w["startPoint"]["x"], w["startPoint"]["y"])
        b = frame.point(w["endPoint"]["x"], w["endPoint"]["y"])
        wid = f"{room_id}-w{n}"
        entry: dict[str, Any] = {"id": wid, "from": pt(a), "to": pt(b)}
        if w.get("height") and room_height and abs(w["height"] - room_height) > 0.5:
            entry["height"] = r2(w["height"])
        walls_out.append(entry)
        wall_geom[wid] = (a, b)
        scan_wall_id[w["id"]] = wid
    if dropped:
        notes.append("stub walls dropped (they lie along a longer wall): "
                     + ", ".join(f"scan wall {n}" for n in dropped))

    # openings
    openings: list[dict] = []
    counters: dict[tuple[str, str], int] = {}
    for key, kind in (("doors", "door"), ("windows", "window"), ("openings", "passage")):
        for o in plan.get(key, []):
            wid = scan_wall_id.get(o["wallID"])
            width = o["width"]
            if wid is None and o["wallID"] in stub_host:
                # on a dropped stub wall: place it on the longer wall it lies along
                host = stub_host[o["wallID"]]
                wid = scan_wall_id[host["id"]]
                a, b = wall_geom[wid]
                if "centerPoint" in o:
                    c = frame.point(o["centerPoint"]["x"], o["centerPoint"]["y"])
                else:   # the center from the stub's start and the offset along it
                    st = next(w for w in walls_in if w["id"] == o["wallID"])
                    sx, sy = st["startPoint"]["x"], st["startPoint"]["y"]
                    ex, ey = st["endPoint"]["x"], st["endPoint"]["y"]
                    t = o["offsetFromWallStart"] / (math.hypot(ex - sx, ey - sy) or 1)
                    c = frame.point(sx + (ex - sx) * t, sy + (ey - sy) * t)
                L = seg_len(a, b)
                center = ((c[0] - a[0]) * (b[0] - a[0]) + (c[1] - a[1]) * (b[1] - a[1])) / L
                notes.append(f"a {kind} on a dropped stub wall was moved to {wid}")
            elif wid is None:
                notes.append(f"a {kind} on an unknown wall was skipped")
                continue
            else:
                a, b = wall_geom[wid]
                L = seg_len(a, b)
                center = o["offsetFromWallStart"]   # RoomTrace offsets are to the opening's center
            offset = center - width / 2
            if offset < 0 or offset + width > L:
                notes.append(f"{kind} on {wid} clipped to the wall ends")
                offset = max(0.0, min(offset, L - width))
            k = counters[(wid, kind)] = counters.get((wid, kind), 0) + 1
            entry = {"id": f"{wid}-{kind}{k}", "kind": kind, "wall": wid, "offset": r2(offset), "width": r2(width)}
            if o.get("height"):
                entry["height"] = r2(o["height"])
            sill = o.get("sillHeight") or 0.0
            if kind == "window":
                entry["sill"] = r2(sill)
                if o.get("height"):
                    entry["head"] = r2(sill + o["height"])
            openings.append(entry)

    room: dict[str, Any] = {
        "id": room_id,
        "name": room_name,
        "floor": floor,
        "prov": {"src": SCAN, "ref": evidence, "date": date, "conf": SCAN_CONF},
    }
    if room_height:
        room["ceiling_height"] = r2(room_height)
    room["polygon"] = [pt(frame.point(p["x"], p["y"])) for p in plan["floorPolygon"]["points"]]
    if zones:
        room["zones"] = zones
    room["walls"] = walls_out
    room["openings"] = openings

    if boxes:
        kitchen_area = None
        if zones:
            kitchens = [Polygon(z["polygon"]) for z in zones if z.get("kind") == "kitchen"]
            kitchen_area = kitchens[0] if kitchens else Polygon()
            for k in kitchens[1:]:
                kitchen_area = kitchen_area.union(k)
        fixtures, objects = classify_boxes(boxes, floor_z, frame, wall_geom, room_id, notes, kitchen_area)
        room["fixtures"] = fixtures
        room["objects"] = objects
        if zones:
            assign_zones(zones, fixtures + objects, notes)

    tn = frame.true_north_offset_deg
    room["notes"] = (
        f"Imported from {evidence} by scripts/import_roomtrace.py. Scan rotated {frame.rotation_deg:.2f}° into the "
        f"house frame; origin at the start corner of scan wall {origin_wall}"
        + (f"; true north is {tn:+.1f}° clockwise from plan north (phone compass, about ±10°)" if tn is not None else "")
        + ". " + " ".join(n[0].upper() + n[1:] + "." for n in notes)
    ).strip()
    if not plan.get("area"):
        notes.append("the scan reports no floor area, so the GT-01 area check was skipped")
        room["notes"] += " The scan reports no floor area, so the GT-01 area check was skipped."
    return Result(room, frame, notes, dropped, plan.get("area"))


def assign_zones(zones: list[dict], items: list[dict], notes: list[str]) -> None:
    """Give each item the zone that contains its center (items outside every zone get none)."""
    shapes = [(z["id"], Polygon(z["polygon"])) for z in zones]
    loose = []
    for item in items:
        p = Point(*item["position"])
        zid = next((zid for zid, shape in shapes if shape.covers(p)), None)
        if zid:
            # keep `zone` just before the geometry for readability
            rest = {k: v for k, v in item.items() if k not in ("id", "kind", "label")}
            head = {k: item[k] for k in ("id", "kind", "label") if k in item}
            item.clear()
            item.update(head, zone=zid, **rest)
        else:
            loose.append(item["id"])
    if loose:
        notes.append("not inside any zone: " + ", ".join(loose))


def _attached_wall(c: tuple[float, float], u: tuple[float, float], depth: float,
                   wall_geom: dict[str, tuple[tuple[float, float], tuple[float, float]]]) -> str | None:
    """Wall the box's back sits against: parallel to its width axis, about depth/2 away, overlapping its span."""
    best, best_gap = None, WALL_ATTACH_IN
    for wid, (a, b) in wall_geom.items():
        L = seg_len(a, b)
        wx, wy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        if abs(wx * u[0] + wy * u[1]) < math.cos(math.radians(12)):
            continue
        along = (c[0] - a[0]) * wx + (c[1] - a[1]) * wy
        if along < 0 or along > L:
            continue
        across = abs(-(c[0] - a[0]) * wy + (c[1] - a[1]) * wx)
        gap = abs(across - depth / 2)
        if gap < best_gap:
            best, best_gap = wid, gap
    return best


def classify_boxes(boxes: list[Box], floor_z: float | None, frame: Frame, wall_geom: dict, room_id: str,
                   notes: list[str], kitchen_area: Polygon | None = None) -> tuple[list[dict], list[dict]]:
    """kitchen_area: when the room has zones, RoomPlan 'Storage' boxes are typed as cabinets or an
    island only inside its kitchen zones (a living-room console stays furniture)."""
    if floor_z is None:
        floor_z = min(b.cz - b.h / 2 for b in boxes)
    # one range per Stove + Oven pair
    ovens = [b for b in boxes if b.category.lower().startswith("oven")]
    merged: set[str] = set()
    for s in (b for b in boxes if b.category.lower().startswith("stove")):
        if any(math.hypot(s.cx - o.cx, s.cy - o.cy) < STOVE_OVEN_MERGE_IN for o in ovens):
            merged.add(s.name)
    if merged:
        notes.append("RoomPlan 'Stove' boxes on top of an 'Oven' box were merged into one range")

    fixtures: list[tuple[str, dict]] = []
    objects: list[tuple[str, dict]] = []
    inferred = 0
    for b in boxes:
        if b.name in merged:
            continue
        c = frame.point(b.cx, b.cy)
        u = frame.direction(b.ux, b.uy)
        rot = _norm_rotation(math.degrees(math.atan2(u[1], u[0])))
        bottom = b.cz - b.h / 2 - floor_z
        base: dict[str, Any] = {"position": pt(c), "rotation": rot, "width": r2(b.w), "depth": r2(b.d),
                                "height": r2(b.h)}
        cat = re.sub(r"\(.*\)", "", b.category).strip().lower().replace(" ", "")
        label = f"RoomPlan {b.name}"
        wall = _attached_wall(c, u, b.d, wall_geom)
        kind = FIXTURE_KINDS.get(cat)
        in_kitchen = kitchen_area is None or kitchen_area.buffer(1).covers(Point(*c))
        if cat == "storage" and in_kitchen:
            if bottom >= 30:
                kind = "wall-cabinet"
            elif 28 <= b.h <= 42 and b.d >= 20:
                kind = "base-cabinet" if wall else "island"
            if kind:
                inferred += 1
        if kind:
            fx = {"kind": kind, "label": label, **base}
            if kind == "wall-cabinet":
                fx["mount_height"] = r2(bottom)
            if wall and kind != "island":
                fx["wall"] = wall
            fixtures.append((kind, fx))
        else:
            obj_kind = re.sub(r"[^a-z0-9]+", "-", cat).strip("-") or "object"
            obj = {"kind": obj_kind, "label": label, **base}
            if floor_z is not None and bottom >= HUNG_OBJECT_IN:
                obj["mount_height"] = r2(bottom)         # a shelf on the wall, not a second unit on the floor
            objects.append((obj_kind, obj))
    if inferred:
        notes.append(f"{inferred} RoomPlan 'Storage' boxes were typed as cabinets or an island from their size and "
                     "position; other storage boxes stay movable objects")

    def number(items: list[tuple[str, dict]]) -> list[dict]:
        out = []
        by_kind: dict[str, list[dict]] = {}
        for kind, item in items:
            by_kind.setdefault(kind, []).append(item)
        def order(it: dict) -> tuple:
            # along-wall offset is stable between captures; y/x of a wall run follows depth noise
            if it.get("wall") in wall_geom:
                (ax, ay), (bx, by) = wall_geom[it["wall"]]
                L = seg_len((ax, ay), (bx, by))
                along = ((it["position"][0] - ax) * (bx - ax) + (it["position"][1] - ay) * (by - ay)) / L
                return (0, it["wall"], round(along, 1))
            return (1, "", round(it["position"][1], 1), round(it["position"][0], 1))

        for kind in sorted(by_kind):
            group = sorted(by_kind[kind], key=order)
            short = SHORT_ID.get(kind, kind)
            for i, item in enumerate(group, start=1):
                item_id = f"{room_id}-{short}" if len(group) == 1 else f"{room_id}-{short}-{i}"
                out.append({"id": item_id, **item})
        return out

    return number(fixtures), number(objects)


# --------------------------------------------------------------------------- output

class _Dumper(yaml.SafeDumper):
    pass


def _repr_list(dumper: yaml.SafeDumper, data: list):
    flow = all(isinstance(v, (int, float)) for v in data) or all(
        isinstance(v, list) and all(isinstance(x, (int, float)) for x in v) for v in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=flow and len(data) > 0)


def _repr_dict(dumper: yaml.SafeDumper, data: dict):
    flow = set(data) <= {"src", "ref", "date", "conf", "note", "v"}
    return dumper.represent_mapping("tag:yaml.org,2002:map", data.items(), flow_style=flow)


_Dumper.add_representer(list, _repr_list)
_Dumper.add_representer(dict, _repr_dict)


def dump_room(room: dict, header: str) -> str:
    body = yaml.dump(room, Dumper=_Dumper, sort_keys=False, width=110, allow_unicode=True)
    return header + body


# Hand-added facts that survive a re-import, per collection. Geometry (from/to, position, offset...)
# always comes from the new scan; measured values ({v, src, ...}) on other fields are kept too.
CARRIED = {
    "walls": ("notes", "exterior", "thickness"),
    "openings": ("notes", "to", "swing", "operable"),
    "fixtures": ("notes", "fuel", "door", "overhang"),
    "objects": ("notes",),
}
GEOMETRY = {"id", "kind", "label", "zone", "from", "to", "polygon", "position", "rotation", "wall", "offset"}
MATCH_IN = 6.0   # same kind within this distance = the same item in a re-import


class FrameMismatch(Exception):
    pass


def check_same_frame(previous: dict, room: dict) -> float:
    """How far the new outline is from the old one (inches). Raises FrameMismatch beyond MATCH_IN."""
    old, new = Polygon(previous["polygon"]), Polygon(room["polygon"])
    gap = old.hausdorff_distance(new)
    if gap > MATCH_IN:
        raise FrameMismatch(
            f"the new outline is up to {gap:.0f} in away from the one in the existing room file. A different "
            "capture sits in a different scan frame, so zones, IDs and tape values would land in the wrong place. "
            "Line the captures up first, or pass --force to start the room file over.")
    return gap


def _next_free(item_id: str, used: set[str]) -> str:
    stem = re.sub(r"-\d+$", "", item_id)
    k = 1
    while f"{stem}-{k}" in used:
        k += 1
    return f"{stem}-{k}"


def _assign(new: list[dict], pairs: list[tuple[float, int, str]]) -> dict[int, str]:
    """Greedy closest-first matching of new items (by index) to old IDs."""
    renamed: dict[int, str] = {}
    taken: set[str] = set()
    for d, i, oid in sorted(pairs, key=lambda t: t[0]):
        if d <= MATCH_IN and i not in renamed and oid not in taken:
            renamed[i] = oid
            taken.add(oid)
    return renamed


def _apply_ids(new: list[dict], renamed: dict[int, str], reserved: set[str]) -> dict[str, str]:
    """Give matched items their old IDs and unmatched ones a free ID. Returns {new id: final id}."""
    used = set(renamed.values()) | reserved
    mapping: dict[str, str] = {}
    for i, item in enumerate(new):
        if i in renamed:
            mapping[item["id"]] = renamed[i]
    for i, item in enumerate(new):
        if i in renamed:
            continue
        final = item["id"] if item["id"] not in used else _next_free(item["id"], used)
        mapping[item["id"]] = final
        used.add(final)
    for i, item in enumerate(new):
        item["id"] = mapping[item["id"]]
    return mapping


def _ends_match(a: dict, b: dict) -> float:
    d1 = max(math.dist(a["from"], b["from"]), math.dist(a["to"], b["to"]))
    d2 = max(math.dist(a["from"], b["to"]), math.dist(a["to"], b["from"]))
    return min(d1, d2)


def reconcile(previous: dict, room: dict, notes: list[str], have_boxes: bool) -> None:
    """Match the new scan's walls, openings, fixtures and objects to the old file by geometry, so each
    keeps its old ID (and with it its notes, tape values and measurement targets)."""
    # walls: both ends within MATCH_IN
    old_walls = previous.get("walls") or []
    walls = room.get("walls") or []
    renamed = _assign(walls, [(_ends_match(n, o), i, o["id"]) for i, n in enumerate(walls) for o in old_walls])
    wall_map = _apply_ids(walls, renamed, {o["id"] for o in old_walls})
    for coll in ("openings", "fixtures"):
        for item in room.get(coll) or []:
            if item.get("wall") in wall_map:
                item["wall"] = wall_map[item["wall"]]

    # openings: same kind, same wall, centers within MATCH_IN along it
    def along(o: dict) -> float:
        return (num(o["offset"]) or 0) + (num(o["width"]) or 0) / 2
    old_ops = previous.get("openings") or []
    ops = room.get("openings") or []
    _apply_ids(ops, _assign(ops, [(abs(along(n) - along(o)), i, o["id"]) for i, n in enumerate(ops) for o in old_ops
                                  if o["kind"] == n["kind"] and o.get("wall") == n.get("wall")]),
               {o["id"] for o in old_ops})

    # fixtures and objects: same kind, centers within MATCH_IN (hand-added items count too, so a
    # scan that now finds a hand-added sink doesn't create a second one)
    poly = Polygon(room["polygon"])
    wall_by_id = {w["id"]: w for w in walls}
    for coll in ("fixtures", "objects"):
        old = previous.get(coll) or []
        if not have_boxes:
            if old:
                room[coll] = old
                notes.append(f"no --usdz given: the existing {coll} were kept as they are")
            continue
        new = room.get(coll) or []
        centers = {o["id"]: item_center(o, wall_by_id, poly) for o in old}
        pairs = [(math.dist(n["position"], centers[o["id"]]), i, o["id"])
                 for i, n in enumerate(new) for o in old if o["kind"] == n["kind"] and centers[o["id"]]]
        renamed = _assign(new, pairs)
        _apply_ids(new, renamed, {o["id"] for o in old})
        matched = set(renamed.values())
        scanned = [o for o in old if str(o.get("label", "")).startswith("RoomPlan ")]
        gone = [o["id"] for o in scanned if o["id"] not in matched]
        if gone:
            notes.append(f"no longer in the scan, so removed: {', '.join(gone)}")
        kept = [o for o in old if o not in scanned and o["id"] not in matched]
        if kept:
            new.extend(kept)
            notes.append(f"kept {coll} added by hand: {', '.join(o['id'] for o in kept)}")
        room[coll] = new


def carry_annotations(previous: dict, room: dict, notes: list[str]) -> None:
    """Copy hand-added facts and measured values from old items to the new items with the same ID."""
    if isinstance(previous.get("ceiling_height"), dict):
        room["ceiling_height"] = previous["ceiling_height"]
    if previous.get("soffits"):
        room["soffits"] = previous["soffits"]            # a RoomPlan scan has no soffits: they are always hand-added
    lost = []
    for coll, keys in CARRIED.items():
        new = {item["id"]: item for item in room.get(coll) or []}
        for before in previous.get(coll) or []:
            facts = {k: v for k, v in before.items()
                     if (k not in GEOMETRY or k == "offset" and isinstance(v, dict))     # a measured offset is a fact too
                     and (k in keys or (isinstance(v, dict) and "v" in v and "src" in v))}
            item = new.get(before.get("id"))
            if item is None:
                if facts:
                    lost.append(before["id"])
                continue
            if item is before:
                continue    # kept as is (hand-added, or no --usdz)
            item.update(facts)
    if lost:
        notes.append("notes or tape values on items that are gone were not carried: " + ", ".join(lost))


def _plain(value: Any) -> Any:
    """YAML dates back to ISO strings, so carried-over zones dump the way they were read."""
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()[:10]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import a RoomTrace scan into a studio room file.")
    ap.add_argument("scan", type=Path, help="RoomTrace JSON export")
    ap.add_argument("--usdz", type=Path, help="RoomTrace USDZ export of the same capture (cabinets, appliances, furniture)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--room-id", required=True)
    ap.add_argument("--room-name", required=True)
    ap.add_argument("--floor", default="f1")
    ap.add_argument("--evidence", required=True, help="evidence ID of the scan in evidence/index.yaml")
    ap.add_argument("--date", help="scan date (default: the scan's createdAt)")
    ap.add_argument("--origin-wall", type=int, default=1, help="scan wall whose start corner becomes (0, 0)")
    ap.add_argument("--rotation", type=float, help="override the automatic rotation (degrees counterclockwise)")
    ap.add_argument("--zones-from", type=Path,
                    help="YAML with a `zones:` list to carry over (default: the existing --out file, if any)")
    ap.add_argument("--force", action="store_true",
                    help="overwrite an existing room file even if the new outline doesn't line up with it")
    ap.add_argument("--json", action="store_true", dest="as_json", help="print a JSON summary")
    args = ap.parse_args(argv)

    zones = None
    previous = yamlio.load(args.out) if args.out.exists() else None
    if previous and args.force:
        print("WARN: --force starts the room file over: zones, IDs, notes, tape values and hand-added items in "
              f"{args.out} are not carried over (they belong to the old frame)", file=sys.stderr)
        previous = None
    zones_src = yamlio.load(args.zones_from) if args.zones_from else previous
    if zones_src:
        zones = zones_src.get("zones")

    scan = json.loads(args.scan.read_text(encoding="utf-8"))
    date = args.date or str(scan.get("createdAt", ""))[:10] or dt.date.today().isoformat()
    boxes, floor_z = read_usdz_boxes(args.usdz) if args.usdz else (None, None)
    res = import_scan(scan, boxes, floor_z, room_id=args.room_id, room_name=args.room_name, floor=args.floor,
                      evidence=args.evidence, date=date, origin_wall=args.origin_wall, rotation=args.rotation,
                      zones=_plain(zones) if zones else None)
    if previous:
        try:
            check_same_frame(previous, res.room)
        except FrameMismatch as exc:
            print(f"STOP: {exc}", file=sys.stderr)
            return 3
        before = len(res.notes)
        old = _plain(previous)
        reconcile(old, res.room, res.notes, bool(boxes))
        carry_annotations(old, res.room, res.notes)
        if len(res.notes) > before:
            res.room["notes"] += " Re-import: " + " ".join(n[0].upper() + n[1:] + "." for n in res.notes[before:])
    header = (f"# Generated by scripts/import_roomtrace.py from {args.evidence}. Re-import rather than hand-edit\n"
              f"# geometry; tape checks go in measurements/ and override single values.\n")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(dump_room(res.room, header), encoding="utf-8")
    summary = {
        "out": str(args.out),
        "rotation_deg": round(res.frame.rotation_deg, 3),
        "true_north_offset_deg": res.frame.true_north_offset_deg,
        "walls": len(res.room["walls"]),
        "dropped_walls": res.dropped_walls,
        "openings": len(res.room["openings"]),
        "fixtures": len(res.room.get("fixtures", [])),
        "objects": len(res.room.get("objects", [])),
        "zones": len(res.room.get("zones", [])),
        "area_sqft": round(res.model_area_in2 / 144, 1),
        "area_vs_scan_pct": None if res.area_diff_pct is None else round(res.area_diff_pct, 3),
        "notes": res.notes,
    }
    print(json.dumps(summary, indent=2) if args.as_json else
          f"wrote {args.out}: {summary['walls']} walls, {summary['openings']} openings, "
          f"{summary['fixtures']} fixtures, {summary['objects']} objects; rotation {summary['rotation_deg']}°; "
          f"area {summary['area_sqft']} sq ft ({summary['area_vs_scan_pct']}% vs the scan)")
    if not res.scan_area_in2:
        print("WARN: the scan reports no floor area, so the GT-01 area check was skipped", file=sys.stderr)
    if res.area_diff_pct is not None and abs(res.area_diff_pct) > 1:
        print("WARN: the imported outline's area is more than 1% off the scan's area (GT-01)", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
