#!/usr/bin/env python3
"""Capture checklist (SPEC §6.1 CAP-37, GT-10).

Builds the next tape-measure session from the model: the values the kitchen rules
(SPEC §8.2) need that are missing or least certain. At most 10 items, about
15 minutes, each saying exactly what to measure and where.

What counts as blocking (Phase 3 kitchen rules), by kind:
  1. aisles between an island and the counters or appliances it faces (KIT-01/02/03)
     and a missing sink (KIT-07/08/09 can't run without it)
  2. doorway clear widths in the kitchen (KIT-04)
  3. ceiling height
  4. island size and height (KIT-01, KIT-12)
  5. the two longest kitchen walls (geometry; GT-02 needs two walls)
  6. kitchen windows: width and sill (WIN-01)
Items sort by confidence first (missing, then L, then M), then by the kind order above,
then tightest aisle first. Values at confidence H (tape, or a scanner promoted by the
bake-off) never appear, and neither does any target already checked in a tape session
under measurements/ (SPEC §7.1: never re-ask).

Each item names the measurement target(s) its answer fills, in the form
measurements/<id>.yaml expects (`<entity-id>.<field>` or `<room-id>:<label>`).

Every thing an item names (a fixture, an opening, a wall) is named by the room's one namer (names.py), the same
names the rules checker and the viewer use, and a wall hint is shown once per line (title and instructions together).
The kitchen items (island aisles and size, a missing sink, doorways, appliance doors) are asked only where the
checker runs kitchen rules: `kitchen_scope`.

Usage:
  python scripts/capture_checklist.py MODEL_DIR --room ROOM_ID [--zone ZONE_ID] [--max 10] [--scan-review]
                                      [--mesh GLB|EVIDENCE_ID] [--format md|json|yaml]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from mesh_glb import GlbError
from validate import load_yaml, num

MAX_ITEMS = 10
CONF_RANK = {None: 0, "L": 1, "M": 2, "H": 3}   # None = missing
TIGHT_GAP_IN = 60.0                             # gaps wider than this aren't an aisle question
FLOOR_KINDS = {
    "base-cabinet", "tall-cabinet", "pantry", "counter", "island", "peninsula", "sink", "range", "cooktop",
    "wall-oven", "refrigerator", "dishwasher", "wine-cooler", "freezer",
}
PLAIN = {"base-cabinet": "counter", "refrigerator": "fridge", "range": "range", "dishwasher": "dishwasher",
         "sink": "sink", "tall-cabinet": "tall cabinet", "pantry": "pantry", "wall-oven": "wall oven",
         "wine-cooler": "wine cooler", "freezer": "freezer", "counter": "counter", "cooktop": "cooktop",
         "island": "island", "peninsula": "peninsula"}
BUILT_IN = {"base-cabinet", "sink", "dishwasher", "range", "refrigerator", "wall-cabinet", "tall-cabinet",
            "pantry", "wall-oven", "cooktop", "wine-cooler", "freezer", "hood", "microwave"}
APPLIANCE_DOOR_KINDS = {"dishwasher", "range", "wall-oven", "refrigerator", "freezer", "wine-cooler"}   # KIT-13 reads their `door` block
FACE = {"refrigerator": "the fridge door face (not the handle)", "range": "the oven door face",
        "dishwasher": "the dishwasher door face", "wall-oven": "the oven door face",
        "wine-cooler": "the wine cooler door face (not the handle)", "freezer": "the freezer door face (not the handle)"}


@dataclass
class Item:
    targets: list[str]
    what: str
    where: str
    rules: list[str]
    conf: str | None          # lowest confidence among the values it checks; None = missing
    priority: int
    minutes: float
    current: dict[str, float] = field(default_factory=dict)   # model value per target, if any
    tightness: float = 0.0    # smaller = tighter (aisles), for ordering inside a priority
    entities: list[str] = field(default_factory=list)   # model IDs the item measures (viewer links)
    # Per-target instruction parts (target -> text), so `where` can be re-rendered when the item gives up
    # a target to an earlier item (the first keeps it) or a target turns out to be taped already.
    parts: dict[str, str] = field(default_factory=dict)
    lead: str = ""            # words before the parts ("Measure "); empty = capitalise the first part
    tail: str = "."           # after the parts when one is left
    tail_multi: str = ""      # after the parts when several are left (default: same as tail)
    # Title words per target, so `what` follows the targets that are left ("Island size and height" -> "Island size").
    what_parts: dict[str, str] = field(default_factory=dict)
    what_lead: str = ""
    what_tail: str = ""       # after the words ("Size and height" + " of the island")
    label: str = ""           # a short name for the reading (the viewer's label for an island aisle)
    # How much context the item carries when several items ask the same reading (see dedupe_readings): the one with
    # the most keeps it. 0 = plain; the scan review sets 1 for a model check item and 2 for a mesh run item.
    ctx: int = 0
    notes: dict[str, str] = field(default_factory=dict)   # target -> a note for its part of the instructions

    def key(self) -> tuple:
        """Scan-review items first (priority 0, whatever their confidence), then items with a missing value, then
        everything else by confidence (SPEC §6.1)."""
        tier = 0 if self.priority == 0 else 1 if self.conf is None else 2
        return (tier, CONF_RANK[self.conf], self.priority, self.tightness)

    def render(self) -> None:
        """Rebuild `what` and `where` from what is left (no-op for items without what_parts or parts)."""
        words = [w for t, w in self.what_parts.items() if t in self.targets]
        if words:
            self.what = cap(self.what_lead + " and ".join(dict.fromkeys(words)) + self.what_tail)
        if self.parts:
            text = ", then ".join(self.part_text(t) for t in self.parts)
            text = self.lead + text if self.lead else text[:1].upper() + text[1:]
            self.where = text + (self.tail_multi if len(self.parts) > 1 and self.tail_multi else self.tail)
        self.tidy()

    def tidy(self) -> None:
        """A wall hint is shown once per line: the title and the instructions are one line."""
        from names import once_per_line
        self.what, self.where = once_per_line(self.what, self.where)

    def part_text(self, target: str) -> str:
        """One target's part of the instructions, with its note: inside the closing bracket when the part ends in one."""
        part, note = self.parts[target], self.notes.get(target)
        if not note:
            return part
        return f"{part[:-1]}; {note})" if part.endswith(")") else f"{part} ({note})"

    def drop_targets(self, gone: set[str]) -> None:
        """Remove targets (settled, or measured by an earlier item) and what the instructions ask for them."""
        self.targets = [t for t in self.targets if t not in gone]
        self.current = {t: v for t, v in self.current.items() if t in self.targets}
        self.notes = {t: n for t, n in self.notes.items() if t in self.targets}
        if self.parts:
            self.parts = {t: p for t, p in self.parts.items() if t in self.targets}
        self.render()


ITEM_PRIVATE = ("priority", "tightness", "parts", "lead", "tail", "tail_multi", "what_parts", "what_lead", "what_tail", "label",
                "ctx", "notes")   # not part of the output


# --------------------------------------------------------------------------- model helpers

def conf_of(value: Any, *provs: dict | None) -> str | None:
    """Confidence of a value: its own measured block, else the nearest enclosing prov."""
    if value is None:
        return None
    if isinstance(value, dict) and "conf" in value:
        return value["conf"]
    for p in provs:
        if isinstance(p, dict) and p.get("conf"):
            return p["conf"]
    return None


def conf_of_geometry(value: Any, *provs: dict | None) -> str | None:
    """Confidence of a value the geometry always has (a wall's length): never 'missing'."""
    return conf_of(value if value is not None else 0, *provs)


def lowest(*confs: str | None) -> str | None:
    return min(confs, key=lambda c: CONF_RANK[c])


def compass(dx: float, dy: float) -> str:
    a = math.degrees(math.atan2(dy, dx)) % 360
    return ["east", "north", "west", "south"][int(((a + 45) % 360) // 90)]


def wall_label(wall_id: str) -> str:
    tail = wall_id.rsplit("-", 1)[-1]
    return tail.upper() if tail.startswith("w") else wall_id


def windows_word(wall_id: str, openings: list[dict]) -> str:
    """`window`, or `windows` when the wall has two or more."""
    return "windows" if sum(1 for o in openings if o["wall"] == wall_id and o["kind"] == "window") > 1 else "window"


def _landmark(wall_id: str, fixtures: list[dict], openings: list[dict]) -> str:
    for kind, phrase in (("range", "behind the range"), ("sink", "behind the sink"),
                         ("refrigerator", "behind the fridge")):
        if any(f["kind"] == kind and f.get("wall") == wall_id for f in fixtures):
            return phrase
    if any(o["wall"] == wall_id and o["kind"] == "window" for o in openings):
        return f"with the {windows_word(wall_id, openings)}"
    return ""


def wall_hint(wall_id: str, fixtures: list[dict], openings: list[dict], walls: dict[str, dict] | None = None) -> str:
    """A landmark that tells the owner which wall this is, or one next to it."""
    mark = _landmark(wall_id, fixtures, openings)
    if mark:
        return f" (the wall {mark})"
    if walls and wall_id in walls:
        ends = (walls[wall_id]["from"], walls[wall_id]["to"])
        for other in walls.values():
            if other["id"] == wall_id:
                continue
            if any(math.dist(e, o) < 1 for e in ends for o in (other["from"], other["to"])):
                mark = _landmark(other["id"], fixtures, openings)
                if mark:
                    return f" (next to the wall {mark})"
    return ""


def footprint(fx: dict, walls: dict[str, dict], room_poly: Polygon) -> Polygon | None:
    w, d = num(fx.get("width")), num(fx.get("depth"))
    if not w or not d:
        return None
    if "position" in fx:
        x, y = fx["position"]
        shape = box(-w / 2, -d / 2, w / 2, d / 2)
        return translate(rotate(shape, fx.get("rotation", 0) or 0, origin=(0, 0)), x, y)
    wall = walls.get(fx.get("wall", ""))
    if wall is None or "offset" not in fx:
        return None
    (ax, ay), (bx, by) = wall["from"], wall["to"]
    L = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / L, (by - ay) / L
    nx, ny = -uy, ux
    mid = (ax + ux * L / 2 + nx * 2, ay + uy * L / 2 + ny * 2)
    if not room_poly.contains(Point(mid)):
        nx, ny = -nx, -ny
    o = num(fx["offset"]) or 0.0
    p0 = (ax + ux * o, ay + uy * o)
    p1 = (p0[0] + ux * w, p0[1] + uy * w)
    return Polygon([p0, p1, (p1[0] + nx * d, p1[1] + ny * d), (p0[0] + nx * d, p0[1] + ny * d)])


def cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def of_name(name: str, part: str) -> str:
    """``the island`` + ``north side`` -> ``the island's north side``; a longer name (``the island nearer wall W2``) reads
    ``the north side of the island nearer wall W2``."""
    return f"{name}'s {part}" if len(name.split()) <= 3 else f"the {part} of {name}"


FACE_OF = {"refrigerator": "door face (not the handle)", "range": "oven door face", "dishwasher": "door face",
           "wall-oven": "oven door face", "wine-cooler": "door face (not the handle)",
           "freezer": "door face (not the handle)"}   # what a tape reading to an appliance's front is taken to (the checker's FACE, by name)


def front_of(fx: dict, name: str) -> str:
    """What a tape reading to this fixture's front is taken to, named through the namer."""
    return f"the {FACE_OF[fx['kind']]} of {name}" if fx["kind"] in FACE_OF else f"the front edge of {name}"


# --------------------------------------------------------------------------- items

def kitchen_scope(room: dict, room_poly: Polygon) -> tuple[Polygon | None, set[str]]:
    """Where the kitchen rules apply in a room: the union of its kitchen zones, else the whole room when the room is a
    kitchen by id or name, else nowhere (None). The capture checklist and the checker both ask this one function, so the
    checklist never asks for an island-aisle, island-size, sink, doorway or appliance-door item in a room (or a part of a
    room) where the checker runs no kitchen rule."""
    zones = [z for z in room.get("zones", []) if z.get("kind") == "kitchen"]
    if zones:
        return unary_union([Polygon(z["polygon"]) for z in zones]), {z["id"] for z in zones}
    if "kitchen" in room["id"] or "kitchen" in room.get("name", "").lower():
        return room_poly, set()
    return None, set()


def in_kitchen_scope(item: dict, shape, kitchen: Polygon | None, zone_ids: set[str]) -> bool:
    if kitchen is None:
        return False
    if item.get("zone"):
        return item["zone"] in zone_ids or not zone_ids
    return shape is not None and kitchen.buffer(1).covers(shape.centroid)


def island_aisle_target(room_id: str, island_id: str, side: str) -> str:
    """The one name of an island aisle reading (`<room>:<island>-<side>-aisle`), used by the capture item and the checker."""
    return f"{room_id}:{island_id.removeprefix(room_id + '-')}-{side}-aisle"


def kitchen_fixtures(fixtures: list[dict], shapes: dict, kitchen: Polygon | None, zone_ids: set[str],
                     kind: str | None = None) -> list[dict]:
    """The fixtures (of one kind, when given) that have a footprint and are in kitchen scope: the ones the checker's
    kitchen rules look at. The checker's `kitchen_items` is this function."""
    return [f for f in fixtures if (kind is None or f["kind"] == kind) and shapes.get(f["id"]) is not None
            and in_kitchen_scope(f, shapes.get(f["id"]), kitchen, zone_ids)]


def opening_mid(o: dict, walls: dict[str, dict]) -> Point | None:
    """The middle of an opening along its wall."""
    wall = walls.get(o.get("wall"))
    if wall is None:
        return None
    (ax, ay), (bx, by) = wall["from"], wall["to"]
    length = math.hypot(bx - ax, by - ay)
    t = ((num(o.get("offset")) or 0) + (num(o.get("width")) or 0) / 2) / length
    return Point(ax + (bx - ax) * t, ay + (by - ay) * t)


def opening_in_kitchen(o: dict, walls: dict[str, dict], kitchen: Polygon | None) -> bool:
    """A doorway the checker's KIT-04 looks at: its middle within 6 in of kitchen scope."""
    mid = opening_mid(o, walls)
    return kitchen is not None and mid is not None and kitchen.buffer(6).covers(mid)


FACING_DEFAULTS = {"facing_cutoff_deg": 10.0, "min_facing_overlap_in": 6.0, "lookahead_in": 72.0}


def facing_values(rules_dir: Path | None = None) -> dict:
    """The facing rule's values (KIT-01 in the rules file), the ones the checker uses to decide which fronts face."""
    path = Path(rules_dir or Path(__file__).resolve().parent.parent / "rules") / "kitchen.yaml"
    try:
        rule = next(r for r in (load_yaml(path) or {}).get("rules", []) if r.get("id") == "KIT-01")
    except (OSError, StopIteration, yaml.YAMLError):
        rule = {}
    return {k: rule.get(k, v) for k, v in FACING_DEFAULTS.items()}


def island_aisle_pairs(island: dict, fixtures: list[dict], shapes: dict, walls: dict, room_poly: Polygon,
                       values: dict | None = None, noise: float = 0.25) -> list[dict]:
    """For each side of an island or peninsula, the nearest scanned fixture facing that side: the pair the capture
    item asks about, and the only pair a taped reading of that side applies to (a scan error can move a tape from
    one pair to another, so the checker never picks the pair by comparing numbers). "Facing" is the checker's own
    rule (`facing.facing_between`, with the KIT-01 values), so the capture checklist never asks about a pair the
    checker will not evaluate. Each entry has `side`, `gap` (inches), `fixture`."""
    from facing import facing_between, front_edges_of
    v = values or facing_values()
    shape = shapes.get(island["id"])
    if shape is None:
        return []
    best: dict[str, dict] = {}
    for ea in front_edges_of(shape, island, walls, room_poly):
        side = compass(*ea.n)
        for f in fixtures:
            if f["kind"] not in FLOOR_KINDS or f["kind"] in ("island", "peninsula") or shapes.get(f["id"]) is None:
                continue
            for eb in front_edges_of(shapes[f["id"]], f, walls, room_poly):
                hit = facing_between(ea, eb, v["facing_cutoff_deg"], v["min_facing_overlap_in"], v["lookahead_in"], noise)
                if hit and (side not in best or hit[0] < best[side]["gap"]):
                    best[side] = {"side": side, "gap": hit[0], "fixture": f}
    return list(best.values())


def island_aisles(room, zone_poly, fixtures, shapes, walls, openings, room_poly, values=None, namer=None) -> list[Item]:
    from names import Namer
    namer = namer or Namer(room)
    items: list[Item] = []
    kitchen, kitchen_zones = kitchen_scope(room, room_poly)       # no kitchen here, no kitchen aisles (the checker agrees)
    fixtures = [f for f in fixtures if in_kitchen_scope(f, shapes.get(f["id"]), kitchen, kitchen_zones)]
    islands = [f for f in fixtures if f["kind"] in ("island", "peninsula") and shapes.get(f["id"]) is not None]
    for isl in islands:
        for pair in island_aisle_pairs(isl, fixtures, shapes, walls, room_poly, values):
            gap, f, side = pair["gap"], pair["fixture"], pair["side"]
            if gap > TIGHT_GAP_IN:
                continue
            # the gap depends on where both items sit and how deep they are, not only their widths
            conf = lowest(*(conf_of_geometry(item.get(k), item.get("prov"), room["prov"])
                            for item in (isl, f) for k in ("position", "offset", "width", "depth")
                            if k in item or k in ("width", "depth")))
            target = island_aisle_target(room["id"], isl["id"], side)
            island, other = namer.name(isl["id"]), namer.name(f["id"])
            items.append(Item(
                targets=[target],
                what=cap(f"{of_name(island, f'{side} side')} to {other}"),
                where=f"From {of_name(island, f'{side} countertop edge')} straight across to {front_of(f, other)}.",
                rules=["KIT-01", "KIT-02", "KIT-03"] + (["KIT-13"] if f["kind"] in FACE else []),
                conf=conf, priority=1, minutes=1, current={target: round(gap, 1)}, tightness=gap,
                entities=[isl["id"], f["id"]], label=cap(f"{side} side to {other}")))
            items[-1].tidy()
    return items


def missing_sink(room, fixtures, shapes, scope) -> list[Item]:
    """No sink in kitchen scope: the checker's one KIT-07 SKIP (it counts the sinks that have a footprint and stand in
    kitchen scope, so this asks the same question of the same fixtures). Nothing in a room with no kitchen scope."""
    kitchen, zone_ids = scope
    if kitchen is None or kitchen_fixtures(fixtures, shapes, kitchen, zone_ids, "sink"):
        return []
    target = f"{room['id']}:sink-center-offset"
    return [Item(targets=[target], what="Sink location (the scan didn't find a sink)",
                 where="Along the counter from the nearest corner to the center of the sink; note which wall it's on.",
                 rules=["KIT-07", "KIT-08", "KIT-09", "KIT-10"], conf=None, priority=1, minutes=1,
                 entities=[room["id"]])]


def doorways(room, zone_poly, openings, walls, namer, scope) -> list[Item]:
    """Doorways and open passages in kitchen scope (KIT-04) whose clear width isn't taped."""
    kitchen, _ = scope
    items = []
    for o in openings:
        if o["kind"] not in ("door", "passage") or o["wall"] not in walls:
            continue
        mid = opening_mid(o, walls)
        if not opening_in_kitchen(o, walls, kitchen) or zone_poly.buffer(6).covers(mid) is False:
            continue
        conf = conf_of(o.get("width"), o.get("prov"), room["prov"])
        if conf == "H":
            continue
        target = f"{o['id']}.width"
        first = re.sub(r"\s*\([^)]*\)", "", o.get("notes", "")).split(".")[0].strip()
        lead = f": {first[0].lower()}{first[1:]}" if first else ""
        items.append(Item(targets=[target], what=f"Width of {namer.name(o['id'])}{lead}",
                          where="Clear width inside the frame, jamb to jamb.", rules=["KIT-04"], conf=conf,
                          priority=2, minutes=1, current={target: num(o["width"])}, entities=[o["id"]]))
        items[-1].tidy()
    return items


ANSWER_SUFFIXES = (".swing", ".door")    # facts the owner states in chat; they go in the room file, never in a tape session


def room_names(model_dir: Path, room: dict) -> dict[str, dict]:
    rooms = {room["id"]: room}
    for path in sorted((Path(model_dir) / "rooms").glob("*.yaml")):
        try:
            other = load_yaml(path) or {}
            rooms.setdefault(other["id"], other)
        except (OSError, yaml.YAMLError, KeyError, TypeError):
            continue
    return rooms


def door_swings(room, zone_poly, openings, walls, fixtures, namer) -> list[Item]:
    """Doors whose swing isn't recorded (a DOOR-01 SKIP): which way they open and which side they're hinged. The
    answer goes in the room file (the opening's `swing` block), which is the only thing that settles the item."""
    items = []
    for o in openings:
        swing = o.get("swing") or {}
        if o["kind"] != "door" or (swing.get("into") and swing.get("hinge")) or o["wall"] not in walls:
            continue
        if not zone_poly.buffer(6).covers(opening_mid(o, walls)):
            continue
        name = namer.name(o["id"])
        target = f"{o['id']}.swing"
        items.append(Item(
            targets=[target], what=f"Swing of {name}",
            where=(f"Which way does {name} open (into this room or away), and which side is the hinge as you face it "
                   f"from the {room['name'].lower()}?"),
            rules=["DOOR-01"], conf=None, priority=1, minutes=0.5, tightness=1000, entities=[o["id"]]))
        items[-1].tidy()
    return items


def appliance_doors(room, fixtures, namer, shapes, scope) -> list[Item]:
    """Appliances in kitchen scope whose door isn't recorded (a KIT-13 SKIP): the door type and how far it reaches when
    fully open. The checker asks KIT-13 only of appliances with a footprint in kitchen scope, so this does too."""
    items = []
    for f in kitchen_fixtures(fixtures, shapes, *scope):
        door = f.get("door") if isinstance(f.get("door"), dict) else {}
        if f["kind"] not in APPLIANCE_DOOR_KINDS or door.get("type") == "none":
            continue
        if door.get("type") and num(door.get("swing_depth")) is not None:
            continue
        name = namer.name(f["id"])
        who = name.removeprefix("the ")
        who = who[:1].upper() + who[1:]
        target = f"{f['id']}.door"
        items.append(Item(
            targets=[target], what=f"Door of {name}",
            where=(f"{who}: door type (drop-down, side-hinged on the left or right as you face it, french or drawer) "
                   "and how far it reaches into the room when fully open."),
            rules=["KIT-05", "KIT-13"] if f["kind"] == "refrigerator" else ["KIT-13"], conf=None, priority=1, minutes=1,
            tightness=1001, entities=[f["id"]]))
        items[-1].tidy()
    return items


def door_question(who: str, door: str | None) -> str:
    """Ask for an appliance's door when the verdict depends on which side the handle is on."""
    if door:
        return f"{who}: which side is the handle on (left or right as you face it)? The recorded {door} door doesn't say."
    return f"{who}: door type (drop-down, side-hinged on the left or right as you face it, french or drawer)."


def kitchen_gaps(room, fixtures, namer, facts, done: set[str] = frozenset()) -> list[Item]:
    """Data the part 1b rules SKIP on, asked of the same fixtures by the same code the checker uses (roomfacts.py): a
    microwave's door type (an answer, KIT-15, only when the verdict depends on it) and mounting height (a tape reading,
    KIT-15), a seating side's knee space (a tape reading of the overhang, KIT-12) and a tall unit's height (a tape reading,
    KIT-11). Only fixtures in the focus and in kitchen scope; tape readings and answers are never mixed in one item."""
    from roomfacts import (kitchen_items, knee_gaps, overhang_instruction, read_fridge, read_microwave, runs_of,
                           seat_word_of, tower_hits)
    focus = {f["id"] for f in fixtures}
    items: list[Item] = []
    runs = runs_of(facts)
    for mw in kitchen_items(facts, "microwave"):
        if mw["id"] not in focus:
            continue
        rd = read_microwave(facts, runs, mw)
        name = namer.name(mw["id"])
        if rd.missing == "mount_height":
            target = f"{mw['id']}.mount_height"
            items.append(Item(targets=[target], what=f"Mounting height of {name}", where="Floor to the bottom of the microwave.",
                              rules=["KIT-15"], conf=None, priority=1, minutes=1, tightness=1002, entities=[mw["id"]]))
        elif rd.undecided:
            who = cap(name.removeprefix("the "))
            items.append(Item(targets=[f"{mw['id']}.door"], what=f"Door of {name}", where=door_question(who, rd.door),
                              rules=["KIT-15"], conf=None, priority=1, minutes=0.5, tightness=1003, entities=[mw["id"]]))
    kit05 = facts.rule("KIT-05")
    for fr in kitchen_items(facts, "refrigerator") if kit05 else []:
        door = fr.get("door") if isinstance(fr.get("door"), dict) else {}
        if fr["id"] not in focus or not door.get("type") or (door["type"] != "none" and num(door.get("swing_depth")) is None):
            continue                      # no type recorded, or a missing reach: appliance_doors already asks for the door
        rd = read_fridge(facts, runs, fr, kit05)
        if rd is not None and rd.undecided:
            who = cap(namer.name(fr["id"]).removeprefix("the "))
            items.append(Item(targets=[f"{fr['id']}.door"], what=f"Door of {namer.name(fr['id'])}", where=door_question(who, rd.door),
                              rules=["KIT-05"], conf=None, priority=1, minutes=0.5, tightness=1003, entities=[fr["id"]]))
    for gap in knee_gaps(facts):
        # the box whose overhang settles it, in the focus when one is; else the first of them, when any box of the surface is
        box = next((b for b in gap.boxes if b["id"] in focus), None)
        if box is None:
            if not any(b["id"] in focus for b in gap.surface.items):
                continue
            box = gap.boxes[0]
        target = f"{box['id']}.overhang.{gap.key}"
        items.append(Item(targets=[target], what=f"Knee space on the {gap.side} side of {namer.name(box['id'])}",
                          where=cap(overhang_instruction(gap.side, seat_word_of(gap.seats))) + ".",
                          rules=["KIT-12"], conf=None, priority=1, minutes=1, tightness=1004,
                          entities=[box["id"]]))
    for hit in tower_hits(facts, runs):
        item = hit.piece.item
        if not hit.unknown or item["id"] not in focus:
            continue
        target = f"{item['id']}.height"
        items.append(Item(targets=[target], what=f"Height of {namer.name(item['id'])}",
                          where=f"Floor to the top of {namer.name(item['id'])}.", rules=["KIT-11"], conf=None, priority=1,
                          minutes=1, tightness=1005, entities=[item["id"]]))
    for it in items:
        it.tidy()
    return items


def ceiling(room, zone_name) -> list[Item]:
    value = room.get("ceiling_height")
    conf = conf_of(value, room["prov"])
    if conf == "H":
        return []
    target = f"{room['id']}.ceiling_height"
    return [Item(targets=[target], what="Ceiling height",
                 where=f"Floor to ceiling in the middle of the {zone_name}, away from any soffit.",
                 rules=["geometry"], conf=conf, priority=3, minutes=1,
                 current={target: num(value)} if value is not None else {}, entities=[room["id"]])]


def soffit_heights(room, zone_poly, done: set[str] = frozenset()) -> list[Item]:
    """An untaped soffit decides how tall anything under it can be, so its underside is worth one reading."""
    items = []
    for sf in room.get("soffits", []):
        shape, target = Polygon(sf["polygon"]), f"{sf['id']}.bottom"
        conf = conf_of(sf["bottom"], sf.get("prov"), room["prov"])
        if conf == "H" or target in done or (zone_poly is not None and not shape.intersects(zone_poly)):
            continue
        walls = room.get("walls", [])
        near = max(walls, key=lambda w: shape.buffer(1).intersection(LineString([w["from"], w["to"]])).length, default=None)
        along = f" along wall {wall_label(near['id'])}" if near else ""
        items.append(Item(targets=[target], what=f"Height under the soffit{along}",
                          where=f"Floor to the underside of the soffit (the boxed-in part below the ceiling){along}.",
                          rules=["GEOM-01"], conf=conf, priority=1, minutes=1, tightness=900,
                          current={target: num(sf["bottom"])}, entities=[sf["id"]]))
    return items


def island_size(room, fixtures, namer, shapes, scope, done: set[str] = frozenset()) -> list[Item]:
    items = []
    steps = {"width": "countertop length", "depth": "countertop width", "height": "floor to the top of the countertop"}
    for isl in kitchen_fixtures([f for f in fixtures if f["kind"] in ("island", "peninsula")], shapes, *scope):
        need = {k: conf_of(isl.get(k), isl.get("prov"), room["prov"]) for k in steps}
        need = {k: c for k, c in need.items() if c != "H" and f"{isl['id']}.{k}" not in done}
        if not need:
            continue
        targets = [f"{isl['id']}.{k}" for k in need]
        it = Item(targets=targets, what="", where="",
                  rules=["KIT-01", "KIT-12"], conf=lowest(*need.values()), priority=4, minutes=2,
                  current={t: num(isl.get(k)) for t, k in zip(targets, need)}, entities=[isl["id"]],
                  parts={t: steps[k] for t, k in zip(targets, need)},
                  what_parts={t: "height" if k == "height" else "size" for t, k in zip(targets, need)},
                  what_lead="", what_tail=f" of {namer.name(isl['id'])}")
        it.render()
        items.append(it)
    return items


FOCUS_WALL_MIN_IN = 12.0   # how much of a wall must lie in the focus zone's buffer for the wall to count

TALL_IN = 60.0   # a fixture or object this tall against a wall blocks a tape run along it


def zone_walls(room, zone_poly, walls, fixtures, openings, shapes, namer) -> list[Item]:
    """The two longest kitchen walls, preferring ones a tape can run along without a tall item in the way."""
    tall = []
    for item in fixtures + room.get("objects", []):
        h = num(item.get("height"))
        shape = shapes.get(item["id"])
        if h and h >= TALL_IN and shape is not None:
            tall.append((item, shape))
    cands = []
    for w in walls.values():
        line = LineString([w["from"], w["to"]])
        if line.intersection(zone_poly.buffer(1)).length < 60:
            continue
        conf = conf_of_geometry(w.get("length"), w.get("prov"), room["prov"])
        if conf == "H":
            continue
        blocker = next((item for item, shape in tall if shape.distance(line) < 6), None)
        cands.append((blocker is not None, -line.length, w, conf, blocker))
    cands.sort(key=lambda c: (c[0], c[1]))
    items = []
    for blocked, neg_len, w, conf, blocker in cands[:2]:
        target = f"{w['id']}.length"
        where = "Corner to corner along the wall, above the baseboard or along the backsplash."
        if blocked:
            where = (f"Corner to corner. {cap(namer.name(blocker['id']))} is in the way lower down, so run the tape just "
                     "below the ceiling or use a laser measure.")
        items.append(Item(targets=[target], what=f"{cap(namer.wall_name(w['id']))} length",
                          where=where, rules=["geometry", "GT-02"], conf=conf, priority=5, minutes=2,
                          current={target: round(-neg_len, 1)}, entities=[w["id"]]))
        items[-1].tidy()
    return items


def windows(room, zone_poly, openings, walls, namer, done: set[str] = frozenset()) -> list[Item]:
    items = []
    for o in openings:
        if o["kind"] != "window" or o["wall"] not in walls:
            continue
        if not zone_poly.buffer(6).covers(opening_mid(o, walls)):
            continue
        steps = {"width": "width inside the trim", "sill": "floor to the bottom of the window"}
        need = {k: conf_of(o.get(k), o.get("prov"), room["prov"]) for k in steps}
        need = {k: c for k, c in need.items() if c != "H" and f"{o['id']}.{k}" not in done}
        if not need:
            continue
        targets = [f"{o['id']}.{k}" for k in need]
        it = Item(targets=targets, what=cap(namer.name(o["id"])), where="", rules=["WIN-01"],
                  conf=lowest(*need.values()), priority=6, minutes=1.5,
                  current={t: num(o.get(k)) for t, k in zip(targets, need)}, entities=[o["id"]],
                  parts={t: steps[k] for t, k in zip(targets, need)})
        it.render()
        items.append(it)
    return items


def depth_aliases(model_dir: Path) -> dict[str, str]:
    """`<id>.depth` -> `<room>:<short id>-wall-to-face-left`, for each built-in standing on a wall. A built-in's depth
    is measured wall to the front of its doors, which is the wall-to-face reading at its left end."""
    out: dict[str, str] = {}
    for path in sorted((Path(model_dir) / "rooms").glob("*.yaml")):
        try:
            room = load_yaml(path) or {}
            rid = room["id"]
            wall_ids = {w["id"] for w in room.get("walls", [])}
            for fx in room.get("fixtures", []):
                if fx["kind"] in BUILT_IN and fx.get("wall") in wall_ids:
                    out[f"{fx['id']}.depth"] = f"{rid}:{fx['id'].removeprefix(rid + '-')}-wall-to-face-left"
        except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError):
            continue
    return out


def canonical(target: str, aliases: dict[str, str]) -> str:
    """The one name a measurement goes by. Every wall-to-front-face reading is `<id>-wall-to-face-left` or `-right`;
    `<id>.depth` of a built-in is accepted as another name of the left one, and nothing else is aliased."""
    return aliases.get(target, target)


def measured_targets(model_dir: Path) -> set[str]:
    """Every target already checked in a tape or laser session, by its canonical name."""
    aliases = depth_aliases(model_dir)
    done: set[str] = set()
    for path in sorted((Path(model_dir) / "measurements").glob("*.yaml")):
        data = load_yaml(path) or {}
        for chk in data.get("checks") or []:
            if isinstance(chk, dict) and isinstance(chk.get("target"), str):
                done.add(canonical(chk["target"], aliases))
    return done


def dedupe_readings(items: list[Item], aliases: dict[str, str], share_rules: bool = False) -> list[Item]:
    """One ask per measurement. A reading several items ask stays in the item with the most context (`ctx`; the
    earlier item on a tie) and the others give it up and re-render. With share_rules, the keeper takes on the rules
    each giver had when it came in (not rules the giver itself took on from a third item), so an item's rules stay
    those of the readings it holds whatever the order. Items left with no target are dropped."""
    original = {id(it): list(it.rules) for it in items}
    owner: dict[str, Item] = {}
    for it in items:
        for t in it.targets:
            c = canonical(t, aliases)
            if c not in owner or it.ctx > owner[c].ctx:
                owner[c] = it
    for it in items:
        seen: set[str] = set()
        gone: set[str] = set()
        for t in it.targets:
            c = canonical(t, aliases)
            if owner[c] is not it or c in seen:
                gone.add(t)
                if share_rules and owner[c] is not it:
                    owner[c].rules = sorted(set(owner[c].rules) | set(original[id(it)]))
            seen.add(c)
        if gone:
            it.drop_targets(gone)
    return [it for it in items if it.targets]


def build(model_dir: Path, room_id: str, zone_id: str | None = None, max_items: int = MAX_ITEMS,
          scan_review: bool = False, mesh: str | None = None) -> dict:
    """The next capture checklist. With scan_review, the scan review's tape items for the focus area
    (CAP-52: corner checks, sizes outside the usual range, built-ins on short runs) join the list.
    `mesh` (a .glb path or evidence ID) adds the mesh scan's checks to that review (it implies scan_review).
    Items sort scan-review items first (priority 0, whatever their confidence), then items with a missing value
    (including missing door data), then the rest by confidence; when two items
    ask the same reading, the one with the most context keeps it (a mesh run item, then a SCAN-03/SCAN-02 item, then
    a SCAN-04 item), and the earlier item wins a tie."""
    path = Path(model_dir) / "rooms" / f"{room_id}.yaml"
    room = load_yaml(path)
    done = {t for t in measured_targets(model_dir) if not t.endswith(ANSWER_SUFFIXES)}   # a tape session can't settle an answer
    aliases = depth_aliases(model_dir)
    from names import Namer
    namer = Namer(room, room_names(model_dir, room))
    room_poly = Polygon(room["polygon"])
    walls = {w["id"]: w for w in room.get("walls", [])}
    openings = room.get("openings", [])
    zones = {z["id"]: z for z in room.get("zones", [])}
    if zone_id:
        if zone_id not in zones:
            raise SystemExit(f"zone '{zone_id}' is not a zone of {room_id}")
        focus = [zones[zone_id]]
    else:
        focus = [z for z in zones.values() if z.get("kind") == "kitchen"]
    if focus:
        zone_poly = Polygon(focus[0]["polygon"])
        for z in focus[1:]:
            zone_poly = zone_poly.union(Polygon(z["polygon"]))
        zone_name = focus[0]["name"].lower() if len(focus) == 1 else "kitchen"
        zone_ids = {z["id"] for z in focus}
    else:
        zone_poly, zone_name, zone_ids = room_poly, room["name"].lower(), set()

    all_fx = room.get("fixtures", [])
    shapes = {f["id"]: footprint(f, walls, room_poly) for f in all_fx}

    def in_zone(f: dict) -> bool:
        if f.get("zone"):
            return f["zone"] in zone_ids or not zone_ids
        s = shapes.get(f["id"])
        return s is not None and zone_poly.buffer(1).covers(s.centroid)

    fixtures = [f for f in all_fx if in_zone(f)]
    scope = kitchen_scope(room, room_poly)
    from roomfacts import RoomFacts, rule_table   # imported here: roomfacts builds on this module
    facts = RoomFacts(room, rule_table(Path(__file__).resolve().parent.parent / "rules"), {t: 0.0 for t in measured_targets(model_dir)})
    items = (island_aisles(room, zone_poly, fixtures, shapes, walls, openings, room_poly, namer=namer)
             + missing_sink(room, all_fx, shapes, scope)
             + doorways(room, zone_poly, openings, walls, namer, scope)
             + ceiling(room, zone_name)
             + soffit_heights(room, zone_poly if zone_ids else None, done)
             + door_swings(room, zone_poly, openings, walls, all_fx, namer)
             + appliance_doors(room, fixtures, namer, shapes, scope)
             + kitchen_gaps(room, fixtures, namer, facts, done)
             + island_size(room, fixtures, namer, shapes, scope, done)
             + zone_walls(room, zone_poly, walls, all_fx, openings,
                          {**shapes, **{o["id"]: footprint(o, walls, room_poly) for o in room.get("objects", [])}}, namer)
             + windows(room, zone_poly, openings, walls, namer, done))
    if scan_review or mesh:
        from scan_review import review   # imported here: scan_review builds on this module
        in_zone_ids = {f["id"] for f in fixtures} | {room_id}
        near = zone_poly.buffer(6)
        # a wall is in the focus only when a real stretch of it (not just an end point) lies within the buffer
        focus_walls = {w["id"] for w in walls.values()
                       if near.intersection(LineString([w["from"], w["to"]])).length >= FOCUS_WALL_MIN_IN}
        focus_openings = {o["id"] for o in openings if o["wall"] in focus_walls}

        def in_focus(it: Item) -> bool:
            return not zone_ids or any(e in in_zone_ids | focus_walls | focus_openings for e in it.entities)
        items = [it for it in review(model_dir, room_id, mesh=mesh).tape if in_focus(it)] + items
    # a target already taped is settled; an item whose targets are all settled drops out
    # (multi-part items already left their taped parts out of the instructions)
    for it in items:
        it.drop_targets(done)
    items = [it for it in items if it.targets and it.conf != "H"]
    items.sort(key=Item.key)
    kept = dedupe_readings(items, aliases)
    items = kept[:max_items]
    for it in items:
        it.tidy()
    return {
        "room": room_id,
        "zone": sorted(zone_ids) or None,
        "minutes": sum(i.minutes for i in items),
        "items": [{"n": n, **{k: v for k, v in asdict(i).items() if k not in ITEM_PRIVATE}}
                  for n, i in enumerate(items, start=1)],
    }


def to_markdown(checklist: dict) -> str:
    lines = [f"Capture checklist: {len(checklist['items'])} items, about {checklist['minutes']:.0f} min",
             "Left and right mean as you face the wall from inside the room."]
    for it in checklist["items"]:
        now = ", ".join(f"{v:g} in" for v in it["current"].values() if v is not None)
        conf = it["conf"] or "missing"
        lines.append(f"{it['n']}. **{it['what']}.** {it['where']}"
                     + (f" (model: {now}, confidence {conf})" if now else f" (model: {conf})"))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the next capture checklist from the house model.")
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--room", required=True)
    ap.add_argument("--zone", help="focus zone (default: the room's kitchen zones, else the whole room)")
    ap.add_argument("--max", type=int, default=MAX_ITEMS, dest="max_items")
    ap.add_argument("--scan-review", action="store_true", help="put the scan review's tape items first (CAP-52)")
    ap.add_argument("--mesh", help="a mesh scan of the same space (.glb path or evidence ID): its checks join the scan review")
    ap.add_argument("--format", choices=("md", "json", "yaml"), default="md")
    args = ap.parse_args(argv)
    if not 1 <= args.max_items <= MAX_ITEMS:
        ap.error(f"--max must be 1..{MAX_ITEMS} (SPEC §6.1)")
    try:
        checklist = build(args.model_dir, args.room, args.zone, args.max_items, scan_review=args.scan_review, mesh=args.mesh)
    except GlbError as e:
        print(f"capture_checklist: --mesh {e}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(checklist, indent=2))
    elif args.format == "yaml":
        print(yaml.safe_dump(checklist, sort_keys=False, width=110), end="")
    else:
        print(to_markdown(checklist), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
