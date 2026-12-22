#!/usr/bin/env python3
"""Build the viewer snapshot (SPEC §7.3): one JSON document the viewer page draws from.

The snapshot holds the house model's geometry in a form the page only has to draw:
  * wall end points and the side of each wall that faces out of the room;
  * opening end points along their wall;
  * a 4-corner plan footprint and a floor-to-top height range for every fixture and
    object (wall-mounted fixtures are placed from wall + offset, like the checklist does);
  * every number with the provenance that applies to it (its own measured block, else the
    nearest enclosing `prov`), so the detail panel can show source, date and confidence;
  * island clearances (the aisle gaps the capture checklist computes), replaced by the
    taped value once a tape session has measured them;
  * a taped value that differs from the model by more than the ±1 in tolerance (SPEC §4.4)
    keeps the model's value beside it as a `conflict`, so the page can flag it instead of
    quietly showing only one number;
  * the capture checklist (CAP-37) for every room with a kitchen zone;
  * the rules checker's findings for the house as built (SPEC §8.2), and for each scenario (`--scenario DIR`, a
    checked-out scenario branch of the data repo, SPEC §8.4): the rooms it changes (items added, changed or removed
    against as-built), its findings, and the re-check against as-built (new, gone, changed, as `scenario.py` pairs them).

It refuses to build from a model that has validation errors, and it won't write a real
house's snapshot inside the engine repo (SPEC §14): the snapshot goes into the private
viewer page only.

Usage:
  python scripts/build_snapshot.py MODEL_DIR [--out FILE] [--built YYYY-MM-DD] [--mesh ROOM=GLB_OR_EVIDENCE_ID ...]
                              [--scenario DIR ...]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from shapely.geometry import Point, Polygon

import check_rules
import corners as corner_shapes
import decisions
import scenario as scen_mod
from capture_checklist import CONF_RANK, build as build_checklist, footprint, island_aisles
from mesh_glb import GlbError
from validate import DEFAULT_TOLERANCE_IN, ENGINE_ROOT, build_validators, load_yaml, num, polygon_area, validate

SNAPSHOT_VERSION = 3   # 2: findings, and scenarios (optional). 3: the feedback chip vocabulary and each scenario's feedback targets
TAPE = "tape"          # provenance source for values taken from tape or laser sessions
DERIVED = "derived"    # provenance source for values computed from other values
SAMPLE_HOUSE = ENGINE_ROOT / "sample-house"

# Heights used to draw an item in 3D when the model has none (shown as "not recorded").
DEFAULT_HEIGHT = {"base-cabinet": 36, "island": 36, "peninsula": 36, "counter": 36, "sink": 36, "range": 36,
                  "dishwasher": 34.5, "wall-cabinet": 30, "refrigerator": 70, "tall-cabinet": 84, "pantry": 84,
                  "fireplace": 48, "hood": 18, "microwave": 18}
DEFAULT_MOUNT = {"wall-cabinet": 54, "hood": 66, "microwave": 66}
OBJECT_HEIGHT = 30

NAMES = {"base-cabinet": "Base cabinet", "wall-cabinet": "Wall cabinet", "tall-cabinet": "Tall cabinet",
         "refrigerator": "Refrigerator", "dishwasher": "Dishwasher", "range": "Range", "island": "Island",
         "peninsula": "Peninsula", "sink": "Sink", "fireplace": "Fireplace", "wine-cooler": "Wine cooler",
         "built-in-shelf": "Built-in shelf", "tv": "TV", "storage": "Storage"}


# --------------------------------------------------------------------------- provenance

def r2(x: float) -> float:
    return round(float(x), 2)


def prov_block(p: dict) -> dict:
    out = {"src": p["src"], "ref": p.get("ref"), "date": p.get("date"), "conf": p["conf"]}
    if p.get("note"):
        out["note"] = p["note"]
    return out


def resolve(*provs: dict | None) -> dict:
    """The nearest provenance that is set."""
    for p in provs:
        if isinstance(p, dict) and p.get("src") and p.get("conf"):
            return prov_block(p)
    raise ValueError("no provenance in scope")   # the validator (GT-06) makes this unreachable


def value(raw: Any, *provs: dict | None) -> dict | None:
    """A number with its provenance: its own measured block, else the nearest enclosing prov."""
    v = num(raw)
    if v is None:
        return None
    if isinstance(raw, dict) and raw.get("src"):
        return {"v": r2(v), **prov_block(raw)}
    return {"v": r2(v), **resolve(*provs)}


def with_tape(key: str, model: dict | None, taped: dict[str, dict]) -> dict | None:
    """The taped value for a target if there is one, else the model's. A taped value more than the
    tolerance away from a model value from another source carries that value as a conflict."""
    t = taped.get(key)
    if t is None:
        return model
    if model is not None and model["src"] != TAPE and abs(t["v"] - model["v"]) > DEFAULT_TOLERANCE_IN:
        t = {**t, "conflict": {"v": model["v"], "src": model["src"], "ref": model.get("ref"),
                               "date": model.get("date"), "conf": model["conf"], "delta": r2(t["v"] - model["v"])}}
    return t


def lowest_conf(*confs: str | None) -> str:
    known = [c for c in confs if c]
    return min(known, key=lambda c: CONF_RANK[c]) if known else "L"


def tape_values(model_dir: Path) -> tuple[dict[str, dict], int, int]:
    """Latest taped value per measurement target, with the session as its provenance."""
    found: dict[str, dict] = {}
    sessions = checks = 0
    for path in sorted((model_dir / "measurements").glob("*.yaml")):
        data = load_yaml(path) or {}
        sessions += 1
        for chk in data.get("checks") or []:
            checks += 1
            prev = found.get(chk["target"])
            if prev is None or str(data["date"]) >= str(prev["date"]):
                found[chk["target"]] = {"v": r2(chk["value"]), "src": TAPE, "ref": data.get("evidence"),
                                        "date": str(data["date"]), "conf": "H"}
    return found, sessions, checks


# --------------------------------------------------------------------------- rooms

def name_of(kind: str) -> str:
    return NAMES.get(kind, kind.replace("-", " ").capitalize())


def wall_out_normal(a: list[float], b: list[float], room_poly: Polygon) -> list[float]:
    L = math.dist(a, b)
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    nx, ny = uy, -ux
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    if room_poly.contains(Point(mid[0] + nx, mid[1] + ny)):
        nx, ny = -nx, -ny
    return [r2(nx), r2(ny)]


def build_room(model_dir: Path, room: dict, taped: dict[str, dict]) -> dict:
    rp = room["prov"]
    poly = room["polygon"]
    room_poly = Polygon(poly)
    walls_by_id = {w["id"]: w for w in room.get("walls", [])}
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    out: dict[str, Any] = {
        "id": room["id"], "name": room["name"], "floor": room["floor"], "prov": prov_block(rp),
        "outline": [[r2(x), r2(y)] for x, y in poly],
        "bounds": [r2(min(xs)), r2(min(ys)), r2(max(xs)), r2(max(ys))],
        "area_sqft": r2(polygon_area(poly) / 144.0),
        "ceiling": with_tape(f"{room['id']}.ceiling_height", value(room.get("ceiling_height"), rp), taped),
        "zones": [], "walls": [], "openings": [], "items": [],
    }
    if room.get("notes"):
        out["notes"] = room["notes"]

    for z in room.get("zones", []):
        zone = {"id": z["id"], "name": z["name"], "kind": z["kind"],
                "polygon": [[r2(x), r2(y)] for x, y in z["polygon"]], "prov": resolve(z.get("prov"), rp)}
        if z.get("notes"):
            zone["notes"] = z["notes"]
        out["zones"].append(zone)

    for sf in room.get("soffits", []):
        soffit = {"id": sf["id"], "polygon": [[r2(x), r2(y)] for x, y in sf["polygon"]],
                  "bottom": with_tape(f"{sf['id']}.bottom", value(sf["bottom"], sf.get("prov"), rp), taped),
                  "prov": resolve(sf.get("prov"), rp)}
        if sf.get("notes"):
            soffit["notes"] = sf["notes"]
        out.setdefault("soffits", []).append(soffit)

    for w in room.get("walls", []):
        geom = math.dist(w["from"], w["to"])
        wp = w.get("prov")
        length = with_tape(f"{w['id']}.length", value(w.get("length"), wp, rp) or {"v": r2(geom), **resolve(wp, rp)},
                           taped)
        wall = {"id": w["id"], "a": [r2(c) for c in w["from"]], "b": [r2(c) for c in w["to"]],
                "out": wall_out_normal(w["from"], w["to"], room_poly), "length": length,
                "height": value(w.get("height"), wp, rp), "thickness": value(w.get("thickness"), wp, rp),
                "conf": length["conf"]}
        if w.get("notes"):
            wall["notes"] = w["notes"]
        out["walls"].append(wall)

    for o in room.get("openings", []):
        w = walls_by_id.get(o["wall"])
        if w is None:
            continue
        (ax, ay), (bx, by) = w["from"], w["to"]
        L = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / L, (by - ay) / L
        off, width = num(o["offset"]) or 0.0, num(o["width"]) or 0.0
        op = o.get("prov")
        wv = with_tape(f"{o['id']}.width", value(o["width"], op, rp), taped)
        opening = {"id": o["id"], "kind": o["kind"], "wall": o["wall"],
                   "a": [r2(ax + ux * off), r2(ay + uy * off)],
                   "b": [r2(ax + ux * (off + width)), r2(ay + uy * (off + width))],
                   "offset": value(o["offset"], op, rp), "width": wv,
                   "height": with_tape(f"{o['id']}.height", value(o.get("height"), op, rp), taped),
                   "sill": with_tape(f"{o['id']}.sill", value(o.get("sill"), op, rp), taped),
                   "head": with_tape(f"{o['id']}.head", value(o.get("head"), op, rp), taped),
                   "conf": wv["conf"]}
        for key in ("to", "notes"):
            if o.get(key):
                opening[key] = o[key]
        out["openings"].append(opening)

    fixtures = room.get("fixtures", [])
    shapes = {f["id"]: footprint(f, walls_by_id, room_poly) for f in fixtures}
    clearances = island_clearances(room, fixtures, shapes, walls_by_id, room_poly, taped)
    for cls, items in (("fixture", fixtures), ("object", room.get("objects", []))):
        for it in items:
            shape = shapes.get(it["id"]) if cls == "fixture" else footprint(it, walls_by_id, room_poly)
            if shape is None:
                print(f"WARN SNAP-SKIP: {it['id']}: no footprint (needs width, depth and a position or wall + offset)",
                      file=sys.stderr)
                continue
            item = build_item(cls, it, shape, rp, taped, clearances.get(it["id"], []))
            if cls == "fixture":
                cut = corner_shapes.outline(it, walls_by_id, room_poly)
                if cut:
                    scope = corner_shapes.scope_of(it)
                    item["outline"] = cut           # the shaped outline; `footprint` stays the rectangle
                    item["corners"] = [{"corner": name, "shape": shape_name, "size": r2(size), "scope": scope}
                                       for name, (shape_name, size) in corner_shapes.corner_specs(it).items()]
                    warns = [line for _, line in corner_shapes.standouts(it, walls_by_id, room_poly)]
                    if warns:
                        item["corner_warnings"] = warns
            out["items"].append(item)
    return out


def build_item(cls: str, it: dict, shape: Polygon, rp: dict, taped: dict[str, dict], clearances: list) -> dict:
    ip = it.get("prov")
    dims = {k: with_tape(f"{it['id']}.{k}", value(it.get(k), ip, rp), taped) for k in ("width", "depth", "height")}
    mount = value(it.get("mount_height"), ip, rp)
    if mount is not None:
        dims["mount_height"] = mount
    kind = it["kind"]
    height_known = dims["height"] is not None
    h = dims["height"]["v"] if height_known else (DEFAULT_HEIGHT.get(kind, 36) if cls == "fixture" else OBJECT_HEIGHT)
    z0 = mount["v"] if mount else (DEFAULT_MOUNT.get(kind, 0) if cls == "fixture" else 0)
    confs = [dims["width"]["conf"], dims["depth"]["conf"]]
    for k in ("position", "offset"):
        if k in it:
            confs.append(resolve(it[k] if isinstance(it[k], dict) else None, ip, rp)["conf"])
    name = it["label"] if kind == "other" and it.get("label") else name_of(kind)
    item = {"id": it["id"], "cls": cls, "kind": kind, "name": name, "zone": it.get("zone"),
            "wall": it.get("wall"),
            "footprint": [[r2(x), r2(y)] for x, y in list(shape.exterior.coords)[:4]],
            "z0": r2(z0), "z1": r2(z0 + h), "height_known": height_known,
            "mount_known": mount is not None or z0 == 0, "dims": dims,
            "prov": resolve(ip, rp), "conf": lowest_conf(*confs)}
    if it.get("label"):
        item["label"] = it["label"]
    if it.get("notes"):
        item["notes"] = it["notes"]
    if clearances:
        item["clearances"] = clearances
    return item


def island_clearances(room, fixtures, shapes, walls, room_poly, taped) -> dict[str, list]:
    """Island aisle gaps (as the capture checklist computes them), keyed by island ID."""
    out: dict[str, list] = {}
    rp = room["prov"]
    for aisle in island_aisles(room, None, fixtures, shapes, walls, room.get("openings", []), room_poly):
        target = aisle.targets[0]
        island_id = aisle.entities[0]
        computed = {"v": r2(aisle.current[target]), "src": DERIVED, "ref": rp.get("ref"), "date": rp.get("date"),
                    "conf": aisle.conf or "L", "note": "Computed from the positions and depths of the two items"}
        v = with_tape(target, computed, taped)
        out.setdefault(island_id, []).append({"label": aisle.label, "target": target, "value": v})
    return out


# --------------------------------------------------------------------------- checklist

def room_checklist(model_dir: Path, room: dict, built: dict, mesh: str | None = None) -> dict | None:
    if not any(z.get("kind") == "kitchen" for z in room.get("zones", [])):
        return None
    cl = build_checklist(model_dir, room["id"], scan_review=True, mesh=mesh)
    known = {room["id"]} | {e["id"] for k in ("walls", "openings", "items", "zones") for e in built[k]}
    for it in cl["items"]:   # the checklist names the model IDs each item measures
        it["entities"] = [e for e in it.get("entities", []) if e in known] or [room["id"]]
    return cl


# --------------------------------------------------------------------------- snapshot

def short_commit(path: Path) -> str | None:
    try:
        res = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout.strip() or None if res.returncode == 0 else None


class ScenarioError(Exception):
    """A scenario folder that can't be shown next to the model (one line, exit 2)."""


def finding_row(room: str, f: dict, planned: set[str] | None = None) -> dict:
    row = {"room": room, "rule": f["rule"], "severity": f["severity"], "detail": f["detail"],
           "entities": list(f["entities"])}
    if planned and planned & set(f["entities"]):
        row["planned"] = True
    return row


def room_findings(snap: "scen_mod.Snapshot", planned: bool = False) -> list[dict]:
    return [finding_row(rid, f, snap.planned.get(rid) if planned else None)
            for rid, res in snap.results.items() for f in res["findings"]]


def scenario_brief(scen_dir: Path) -> dict:
    """The brief that records the applied option: exactly one `scenarios/<id>.yaml` has an `option`."""
    applied = []
    for path in sorted((scen_dir / "scenarios").glob("*.yaml")):
        data = load_yaml(path) or {}
        if isinstance(data, dict) and data.get("option"):
            applied.append(data)
    if not applied:
        raise ScenarioError(f"{scen_dir}: no scenarios/<id>.yaml records an `option` (is this a checked-out scenario branch?)")
    if len(applied) > 1:
        raise ScenarioError(f"{scen_dir}: {len(applied)} scenario briefs record an `option`; a scenario branch has one")
    return applied[0]


def raw_rooms(model_dir: Path) -> dict[str, dict]:
    return {r["id"]: r for r in (load_yaml(p) for p in sorted((model_dir / "rooms").glob("*.yaml")))}


def raw_items(room: dict) -> dict[str, dict]:
    return {it["id"]: it for coll in ("fixtures", "objects") for it in room.get(coll) or []}


def scenario_baseline(scen_dir: Path, brief: dict, base: "scen_mod.Snapshot", tmp: Path) -> tuple["scen_mod.Snapshot", Path | None, str | None]:
    """What the scenario is re-checked against: the brief's `base` commit, resolved as `scenario.py check` does (SPEC
    §7.3), as (snapshot, folder of that export or None for the as-built model, note). With no base in the brief the
    as-built model is the baseline. When the folder isn't a git checkout the commit can't be read, so the as-built model
    passed in stands in and the note says so. A checkout that lacks the commit is an error, as it is for `check`."""
    ref = brief.get("base")
    if not ref or str(ref) in ("null", "~"):
        return base, None, None
    ref = str(ref)
    if not scen_mod.in_work_tree(scen_dir):
        return base, None, (f"Re-checked against the model as built: base commit {ref[:12]} can't be read because the "
                            f"scenario folder isn't a git checkout.")
    commit = scen_mod.resolve_commit(scen_dir, ref)
    if not commit:
        raise ScenarioError(f"{scen_dir}: base commit '{ref}' isn't in this checkout (fetch it, or the brief's base is wrong)")
    dest = tmp / "base"
    dest.mkdir()
    try:
        scen_mod.export_ref(scen_dir, commit, dest)
    except check_rules.DataError as exc:
        raise ScenarioError(f"{scen_dir}: {exc}") from exc
    errs = scen_mod.validation_errors(dest, briefs=False)
    if errs:
        raise ScenarioError(f"{scen_dir}: the base model has {len(errs)} validation error(s); first: {errs[0]}")
    return scen_mod.snapshot(dest), dest, None


def build_scenario(scen_dir: Path, model_dir: Path, built_rooms: dict[str, dict], as_built: "scen_mod.Snapshot", house_id: str) -> dict:
    """One scenario: the rooms it changes, its findings and the re-check against its base (see scenario_baseline)."""
    scen_dir = Path(scen_dir)
    brief = scenario_brief(scen_dir)
    if load_yaml(scen_dir / "house.yaml")["id"] != house_id:
        raise ScenarioError(f"{scen_dir}: a different house than the model")
    if brief["room"] not in built_rooms:
        raise ScenarioError(f"{scen_dir}: scenario room '{brief['room']}' isn't in the model")
    taped, _, _ = tape_values(scen_dir)
    with tempfile.TemporaryDirectory() as t:
        base, base_dir, note = scenario_baseline(scen_dir, brief, as_built, Path(t))
        base_raw, scen_raw = base.rooms, raw_rooms(scen_dir)
        before_rooms = built_rooms
        if base_dir is not None:                    # the rooms as they stood at the base, for what the scenario removes
            base_taped, _, _ = tape_values(base_dir)
            before_rooms = {rid: build_room(base_dir, r, base_taped) for rid, r in raw_rooms(base_dir).items()}
        snap = scen_mod.snapshot(scen_dir, against=base)
    rooms = []
    for rid, raw in scen_raw.items():
        if rid not in built_rooms:
            raise ScenarioError(f"{scen_dir}: room '{rid}' isn't in the model")
        planned = scen_mod.planned_items(raw, base_raw.get(rid))
        old, new = raw_items(base_raw.get(rid) or {}), raw_items(raw)
        if old.keys() == new.keys() and all(scen_mod.plain(old[i]) == scen_mod.plain(new[i]) for i in new):
            continue            # nothing in the room differs from as built
        built = build_room(scen_dir, raw, taped)
        before = {it["id"]: it for it in before_rooms.get(rid, {"items": []})["items"]}
        items = []
        for it in built["items"]:
            if it["id"] in planned:
                it = {**it, "plan": planned[it["id"]]}
            items.append(it)
        removed = [it for iid, it in before.items() if iid not in {i["id"] for i in built["items"]}]
        rooms.append({"room": rid, "items": items, "removed": removed})
    diff = {d["room"]: d for d in scen_mod.compare(base, snap)}
    key = lambda f: (f["room"], f["rule"], tuple(sorted(f["entities"])), f["severity"], f["detail"])   # noqa: E731
    marks: dict[tuple, list[dict]] = {}
    for rid, d in diff.items():
        for f in d["new"]:
            marks.setdefault(key({**f, "room": rid}), []).append({"change": "new"})
        for c in d["changed"]:
            marks.setdefault(key({**c["after"], "room": rid}), []).append(
                {"change": "changed", "was": {"severity": c["before"]["severity"], "detail": c["before"]["detail"]}})
    findings = []
    for row in room_findings(snap, planned=True):
        queue = marks.get(key(row))
        findings.append({**row, **(queue.pop(0) if queue else {"change": "same"})})
    gone = [finding_row(rid, f, base.planned.get(rid)) for rid, d in diff.items() for f in d["gone"]]
    targets = [{"id": brief["id"], "kind": "scenario", "label": brief["title"]}]
    for r in rooms:                                 # each planned item, in the order the room lists them
        targets += [{"id": f"{brief['id']}/{it['id']}", "kind": "item", "item": it["id"], "label": it.get("label") or it["name"]}
                    for it in r["items"] if it.get("plan")]
    out = {"id": brief["id"], "title": brief["title"], "option": brief["option"], "room": brief["room"],
           "targets": targets, "rooms": rooms, "findings": findings, "gone": gone,
           "recheck": {"new": sum(len(d["new"]) for d in diff.values()), "gone": len(gone),
                       "changed": sum(len(d["changed"]) for d in diff.values()),
                       "unchanged": sum(d["unchanged"] for d in diff.values())}}
    if brief.get("base"):
        out["base"] = brief["base"]
    if note:
        out["base_note"] = note
    return out


def build(model_dir: Path, built: str | None = None, meshes: dict[str, str] | None = None,
          scenarios: list[Path] | None = None) -> dict:
    """The snapshot. `meshes` maps a room ID to a mesh scan of it (a .glb path or an evidence ID): the scan
    review's mesh checks then feed that room's capture checklist. `scenarios` are checked-out scenario branches
    (full model folders): each is shown next to the house as built, with its findings."""
    model_dir = Path(model_dir)
    meshes = meshes or {}
    house = load_yaml(model_dir / "house.yaml")
    taped, sessions, checks = tape_values(model_dir)
    evidence = {}
    index = model_dir / "evidence" / "index.yaml"
    for ev in (load_yaml(index) or {}).get("evidence", []) if index.exists() else []:
        evidence[ev["id"]] = {"kind": ev["kind"], "title": ev["title"], "date": ev.get("date"), "app": ev.get("app")}
    floors = []
    for path in sorted((model_dir / "floors").glob("*.yaml")):
        f = load_yaml(path)
        floors.append({"id": f["id"], "name": f["name"], "elevation": r2(num(f.get("elevation")) or 0), "rooms": []})
    by_floor = {f["id"]: f for f in floors}
    checklists = {}
    built_rooms = {}
    for path in sorted((model_dir / "rooms").glob("*.yaml")):
        room = load_yaml(path)
        r = build_room(model_dir, room, taped)
        by_floor[room["floor"]]["rooms"].append(r)
        built_rooms[room["id"]] = r
        cl = room_checklist(model_dir, room, r, meshes.get(room["id"]))
        if cl:
            checklists[room["id"]] = cl
    floors.sort(key=lambda f: f["elevation"])
    base = scen_mod.snapshot(model_dir)
    out = {
        "snapshot": SNAPSHOT_VERSION,
        "built": built or dt.date.today().isoformat(),
        "source": {"model": short_commit(model_dir), "engine": short_commit(ENGINE_ROOT)},
        "house": {"id": house["id"], "name": house["name"]},
        "evidence": evidence,
        "floors": floors,
        "checklists": checklists,
        "tape": {"sessions": sessions, "checks": checks},
        "findings": room_findings(base),
        "feedback": {"chips": [{"id": c["id"], "verdict": c["verdict"], "label": c["label"]} for c in decisions.load_vocab().values()]},
    }
    if scenarios:
        seen = [Path(d).resolve() for d in scenarios]
        for d in seen:
            if seen.count(d) > 1:
                raise ScenarioError(f"{d}: --scenario given more than once")
        out["scenarios"] = [build_scenario(Path(d), model_dir, built_rooms, base, house["id"]) for d in scenarios]
        ids = [sc["id"] for sc in out["scenarios"]]
        for i in ids:
            if ids.count(i) > 1:
                raise ScenarioError(f"two scenario folders both record scenario '{i}'; each scenario needs its own id")
    return out


def check_snapshot(snapshot: dict) -> list[str]:
    """Schema problems in a built snapshot (the viewer relies on every field it promises)."""
    v = build_validators()["viewer-snapshot.schema.json"]
    return [f"ERROR SNAP-SCHEMA: {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message}" for e in v.iter_errors(snapshot)]


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the viewer snapshot from a house model.")
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--out", type=Path, help="write here (default: stdout)")
    ap.add_argument("--built", help="build date to record, YYYY-MM-DD (default: today)")
    ap.add_argument("--mesh", action="append", default=[], metavar="ROOM=GLB_OR_EVIDENCE_ID",
                    help="a mesh scan of a room (.glb path or evidence ID); its checks feed that room's capture "
                         "checklist. Repeatable")
    ap.add_argument("--scenario", action="append", default=[], type=Path, metavar="DIR",
                    help="a checked-out scenario branch of the data repo (a full model folder whose scenarios/<id>.yaml "
                         "records the applied option), shown next to the house as built. Repeatable")
    args = ap.parse_args(argv)
    meshes = {}
    for spec in args.mesh:
        room_id, sep, ref = spec.partition("=")
        if not (sep and room_id and ref):
            ap.error(f"--mesh {spec}: expected ROOM=GLB_OR_EVIDENCE_ID")
        meshes[room_id] = ref

    for d in [args.model_dir, *args.scenario]:
        errors = validate(d).errors
        if errors:
            for f in errors:
                print(f.line(), file=sys.stderr)
            print(f"snapshot not built: {d} has {len(errors)} validation error(s)", file=sys.stderr)
            return 1
    if args.out and inside(args.out, ENGINE_ROOT) and not all(inside(d, SAMPLE_HOUSE) for d in [args.model_dir, *args.scenario]):
        print("snapshot not built: a real house's snapshot can't be written inside the engine repo (SPEC §14)",
              file=sys.stderr)
        return 2
    try:
        snapshot = build(args.model_dir, args.built, meshes, args.scenario)
    except GlbError as e:
        print(f"snapshot not built: --mesh {e}", file=sys.stderr)
        return 2
    except (ScenarioError, check_rules.DataError) as e:
        print(f"snapshot not built: {e}", file=sys.stderr)
        return 2
    problems = check_snapshot(snapshot)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print("snapshot not built: it doesn't match schema/viewer-snapshot.schema.json", file=sys.stderr)
        return 3
    text = json.dumps(snapshot, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
