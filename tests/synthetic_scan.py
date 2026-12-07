"""Synthetic RoomTrace scans for importer tests (built in memory; nothing from a real capture).

A 240 x 180 in room drawn in a scan frame rotated 20 degrees, with a stub wall, a door, a
window, an open passage and a handful of RoomPlan boxes in a USDZ-style zip.
"""

from __future__ import annotations

import math
import zipfile

ANGLE = math.radians(20)
OFFSET = (50.0, -30.0)
W, D = 240.0, 180.0
IN_TO_M = 0.0254


def to_scan(x: float, y: float) -> tuple[float, float]:
    """Synthetic room point (x right, y down) -> rotated scan-plan point."""
    c, s = math.cos(ANGLE), math.sin(ANGLE)
    return (OFFSET[0] + x * c - y * s, OFFSET[1] + x * s + y * c)


def P(x, y):
    sx, sy = to_scan(x, y)
    return {"x": sx, "y": sy}


def make_scan(north_local=(1.0, 0.0)) -> dict:
    """north_local: compass north as a direction in the synthetic room's own axes (x right, y down)."""
    corners = [(0, 0), (W, 0), (W, D), (0, D)]
    walls = []
    for n, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]), start=1):
        walls.append({"id": f"wall-{n}", "startPoint": P(*a), "endPoint": P(*b),
                      "length": math.dist(a, b), "height": 96.0})
    # stub wall lying along wall 3 (RoomPlan join artifact)
    walls.append({"id": "wall-stub", "startPoint": P(W, D), "endPoint": P(W - 6, D), "length": 6.0, "height": 96.0})
    c, s = math.cos(ANGLE), math.sin(ANGLE)
    nx, ny = north_local
    north = {"x": nx * c - ny * s, "y": nx * s + ny * c}
    return {
        "createdAt": "2026-01-10T15:00:00Z",
        "floorPlan": {
            "walls": walls,
            "doors": [{"wallID": "wall-1", "width": 32.0, "height": 80.0, "offsetFromWallStart": 40.0, "sillHeight": 0}],
            "windows": [{"wallID": "wall-2", "width": 48.0, "height": 36.0, "offsetFromWallStart": 90.0,
                         "sillHeight": 42.0}],
            "openings": [{"wallID": "wall-3", "width": 36.0, "height": 80.0, "offsetFromWallStart": 18.0,
                          "sillHeight": 0}],
            "floorPolygon": {"points": [P(*p) for p in corners]},
            "height": 96.0,
            "area": W * D,
            "orientation": {"northVector": north},
        },
    }


def usda(category: str, name: str, center, yaw_local_deg: float, size, floor_m: float) -> str:
    """One RoomPlan parametric box. center = (x, y, bottom) in synthetic-room inches."""
    x, y, bottom = center
    sx, sy = to_scan(x, y)
    a = ANGLE + math.radians(yaw_local_deg)
    w, h, d = size
    cz = floor_m + (bottom + h / 2) * IN_TO_M
    rows = [(math.cos(a), 0, math.sin(a), 0), (0, 1, 0, 0), (-math.sin(a), 0, math.cos(a), 0),
            (sx * IN_TO_M, cz, sy * IN_TO_M, 1)]
    mat = ", ".join("(" + ", ".join(repr(float(v)) for v in r) + ")" for r in rows)
    return (f'#usda 1.0\ndef Xform "{name}" (\n    customData = {{\n        string Category = "{category}"\n'
            f'        string UUID = "0000"\n    }}\n)\n{{\n    def Cube "{name}"\n    {{\n'
            f'        double3 xformOp:scale = ({w * IN_TO_M}, {h * IN_TO_M}, {d * IN_TO_M})\n'
            f'        matrix4d xformOp:transform = ( {mat} )\n    }}\n}}\n')


def make_usdz(path, floor_m=-0.9):
    floor_rows = "(1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, %r, 0, 1)" % floor_m
    floor = ('#usda 1.0\ndef Xform "Floor0" (\n    customData = {\n        string Category = "Floor"\n    }\n)\n'
             '{\n    def Mesh "Floor0"\n    {\n        matrix4d xformOp:transform = ( ' + floor_rows + ' )\n    }\n}\n')
    boxes = {
        # against wall 3 (y = D), facing into the room
        "Storage/Storage0": usda("Storage", "Storage0", (60, D - 12.5, 0), 0, (48, 36, 25), floor_m),
        "Oven/Oven0": usda("Oven", "Oven0", (114, D - 12.5, 0), 0, (30, 36, 25), floor_m),
        "Stove/Stove0": usda("Stove", "Stove0", (114, D - 12.5, 36), 0, (30, 4, 25), floor_m),
        "Refrigerator/Refrigerator0": usda("Refrigerator", "Refrigerator0", (160, D - 15, 0), 0, (36, 70, 30), floor_m),
        "Storage/Storage1": usda("Storage", "Storage1", (60, D - 6.5, 54), 0, (48, 30, 13), floor_m),
        # freestanding island, long side along y
        "Storage/Storage2": usda("Storage", "Storage2", (100, 90, 0), 90, (60, 36, 36), floor_m),
        # tall cabinet against wall 1 (y = 0): stays a movable object
        "Storage/Storage3": usda("Storage", "Storage3", (200, 12, 0), 0, (40, 76, 24), floor_m),
        "Chair/Chair0": usda("Chair", "Chair0", (100, 60, 0), 0, (18, 38, 20), floor_m),
    }
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("scan.usda", "#usda 1.0\n")
        z.writestr("assets/Parametric/Floors/Floor0.usda", floor)
        for name, text in boxes.items():
            z.writestr(f"assets/Parametric/{name}.usda", text)
        # wall assets are ignored
        z.writestr("assets/Parametric/Walls/Wall0/Wall0.usda", usda("Wall", "Wall0", (0, 0, 0), 0, (1, 1, 1), floor_m))
