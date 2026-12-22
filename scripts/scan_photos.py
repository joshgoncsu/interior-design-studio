#!/usr/bin/env python3
"""Photos inside a RoomTrace export: pull them out, say what each should show, and track which scan labels were checked.

  python scripts/scan_photos.py extract SCAN.json --out DIR [--usdz SCAN.usdz --room-file rooms/<id>.yaml]
  python scripts/scan_photos.py status MODEL_DIR --room ID

A RoomPlan scan guesses what things are: it can call a window a door, or miss a soffit. RoomTrace keeps a few photos of
the room in its JSON export, each with the camera's position, so the guesses can be looked at. `extract` writes the
photos and an index.json to DIR (never inside the engine repo: they are private). With the room file and the USDZ (which
has the floor's height) each photo also lists the openings, fixtures and objects whose middle is in the frame. That is
where to look, not proof it is visible: something else can stand in front.

`status` compares the room with decisions/photo-checks.yaml in the data repo:
  checks:
    - {item: <model id>, kind: <its kind>, scan: <evidence id of the scan>, result: confirmed | corrected | not-visible,
       photo: <evidence id or file>, date: YYYY-MM-DD}
A check counts only for the scan and the kind it was made for, so a rescan or a changed label asks again. It lists every scanned opening and built-in, and every storage box, that nobody has checked.

Exit status: 0 fine (status: everything checked), 1 status found unchecked items, 2 a usage or data problem.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import math
import sys
from pathlib import Path
from typing import Any

from shapely.geometry import Polygon

import yamlio
from import_roomtrace import M_TO_IN, build_frame, read_usdz_boxes
from validate import item_center, num

ENGINE_ROOT = Path(__file__).resolve().parent.parent
RESULTS = ("confirmed", "corrected", "not-visible")
MAX_VIEW_IN = 240.0      # further away than this, an item is too small in the photo to judge


class PhotoError(Exception):
    pass


def project(photo: dict, plan: tuple[float, float], up_in: float) -> tuple[float, float, float] | None:
    """Pixel (across, down) in the upright photo and the distance in inches of a point given in the scan's own plan
    frame (inches) and its height in the scan's world (inches). None when it is behind the camera or out of frame."""
    m, k = photo["cameraTransform"], photo["intrinsics"]            # both stored column by column
    d = [plan[0] / M_TO_IN - m[12], up_in / M_TO_IN - m[13], plan[1] / M_TO_IN - m[14]]
    x, y, z = (sum(d[i] * m[4 * c + i] for i in range(3)) for c in range(3))      # the axes are orthonormal
    if z > -0.05:                                                   # the camera looks along its own -z
        return None
    u, v = k[0] * x / -z + k[6], k[4] * -y / -z + k[7]              # on the sideways sensor
    across, down = photo["sensorHeight"] - v, u                     # held upright: a quarter turn clockwise
    if not (0 <= across <= photo["sensorHeight"] and 0 <= down <= photo["sensorWidth"]):
        return None
    return across, down, math.dist((0, 0, 0), (x, y, z)) * M_TO_IN


def item_points(room: dict) -> list[tuple[str, str, tuple[float, float], float]]:
    """(id, kind, plan centre, height of the middle off the floor) of every opening, fixture and object."""
    walls, poly, out = {w["id"]: w for w in room.get("walls", [])}, Polygon(room["polygon"]), []
    for o in room.get("openings", []):
        w = walls[o["wall"]]
        t = (num(o["offset"]) + num(o["width"]) / 2) / math.dist(w["from"], w["to"])
        c = tuple(a + (b - a) * t for a, b in zip(w["from"], w["to"]))
        out.append((o["id"], o["kind"], c, (num(o.get("sill")) or 0) + (num(o.get("height")) or 80) / 2))
    for it in room.get("fixtures", []) + room.get("objects", []):
        c = item_center(it, walls, poly)
        if c:
            out.append((it["id"], it["kind"], c, (num(it.get("mount_height")) or 0) + (num(it.get("height")) or 36) / 2))
    return out


def in_view(photo: dict, frame: Any, floor_up_in: float, room: dict) -> list[dict]:
    """Items whose middle is in the frame, nearest first."""
    if photo.get("imageOrientation") != 3 or not all(photo.get(k) for k in ("cameraTransform", "intrinsics", "sensorWidth", "sensorHeight")):
        return []                                                   # only the upright phone layout is understood
    out = []
    for iid, kind, c, up in item_points(room):
        hit = project(photo, frame.inverse(c), floor_up_in + up)
        if hit and hit[2] <= MAX_VIEW_IN:
            out.append({"id": iid, "kind": kind, "across": round(hit[0] / photo["sensorHeight"], 2),
                        "down": round(hit[1] / photo["sensorWidth"], 2), "distance_in": round(hit[2])})
    return sorted(out, key=lambda i: i["distance_in"])


def extract(scan: dict, out: Path, room: dict | None = None, floor_up_in: float | None = None,
            origin_wall: int = 1, rotation: float | None = None) -> list[dict]:
    out = out.resolve()
    if out == ENGINE_ROOT or ENGINE_ROOT in out.parents:
        raise PhotoError("the photos are private: choose a folder outside the engine repo")
    frame = build_frame(scan.get("floorPlan") or scan["rooms"][0], origin_wall, rotation)[0] if room else None
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for n, entry in enumerate(scan.get("wallPhotos") or [], start=1):
        meta, name = entry.get("photo") or {}, f"scan-photo-{n:02d}.jpg"
        try:
            (out / name).write_bytes(base64.b64decode(entry["jpeg"], validate=True))
        except (KeyError, TypeError, binascii.Error) as exc:
            raise PhotoError(f"photo {n} can't be read ({exc.__class__.__name__})") from exc
        row = {"file": name, "taken_at": meta.get("takenAt")}
        if room and floor_up_in is not None:
            row["in_view"] = in_view(meta, frame, floor_up_in, room)
        index.append(row)
    (out / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return index


def to_check(room: dict) -> list[tuple[str, str]]:
    """The labels a scan guessed: every opening, built-in and storage box whose own source is the scan."""
    src = lambda it: (it.get("prov") or room["prov"]).get("src")
    items = room.get("openings", []) + room.get("fixtures", []) + [o for o in room.get("objects", []) if o["kind"] == "storage"]
    return [(it["id"], it["kind"]) for it in items if src(it) == "scan"]


def status(model: Path, room_id: str) -> tuple[list[str], int]:
    """(ids nobody has checked, how many there are to check)."""
    path = model / "rooms" / f"{room_id}.yaml"
    if not path.is_file():
        raise PhotoError(f"no rooms/{room_id}.yaml in the model")
    room, done = yamlio.load(path), set()
    wanted, scan = to_check(room), room["prov"].get("ref")
    log = model / "decisions" / "photo-checks.yaml"
    checks = (yamlio.load(log) or {}).get("checks") if log.is_file() else []
    for n, c in enumerate(checks or [], start=1):
        if not isinstance(c, dict) or not all(isinstance(c.get(k), str) for k in ("item", "kind", "scan")) or c.get("result") not in RESULTS:
            raise PhotoError(f"photo-checks.yaml entry {n} needs an item, its kind, the scan and a result ({', '.join(RESULTS)})")
        if c["scan"] == scan:
            done.add((c["item"], c["kind"]))
    return [i for i, kind in wanted if (i, kind) not in done], len(wanted)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Photos inside a RoomTrace export.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("extract", help="write the photos and an index to a private folder")
    ex.add_argument("scan", type=Path)
    ex.add_argument("--out", type=Path, required=True)
    ex.add_argument("--usdz", type=Path)
    ex.add_argument("--room-file", type=Path)
    ex.add_argument("--origin-wall", type=int, default=1, help="the same value the import used")
    ex.add_argument("--rotation", type=float, help="the same value the import used")
    st = sub.add_parser("status", help="list the scan labels no photo check has covered")
    st.add_argument("model", type=Path)
    st.add_argument("--room", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "status":
            left, total = status(args.model, args.room)
            print(f"{total - len(left)} of {total} scan labels checked against a photo")
            for i in left:
                print(f"  not checked: {i}")
            return 1 if left else 0
        if bool(args.usdz) != bool(args.room_file):
            raise PhotoError("--usdz and --room-file go together")
        room = yamlio.load(args.room_file) if args.room_file else None
        floor_z = read_usdz_boxes(args.usdz)[1] if args.usdz else None
        index = extract(json.loads(args.scan.read_text(encoding="utf-8")), args.out, room, floor_z, args.origin_wall, args.rotation)
        print(f"{len(index)} photos written to {args.out}")
        return 0
    except (PhotoError, OSError, ValueError, KeyError) as exc:
        print(f"scan_photos: {' '.join(str(exc).split())}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
