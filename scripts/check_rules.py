#!/usr/bin/env python3
"""Rules checker (SPEC §8): runs the rule tables in rules/ against a house model.

  python scripts/check_rules.py MODEL_DIR [--room ID ...] [--format text|json] [--rules DIR] [--tolerance IN]

Output, one line per finding: ``SEVERITY RULE-ID: detail``.
  ERROR  a physical conflict (SPEC §8.1): a collision, a blocked door, a blocked route, or an aisle under 36 in
  WARN   below a rule's ideal value
  INFO   worth knowing (for example, an overlap that is within the scan tolerance)
  SKIP   the model lacks the data the rule needs (never an ERROR)
A rule whose checker isn't built gives nothing at all (no SKIP); every rule in the tables has one now. Part 1a of Phase 3
builds KIT-01 to KIT-04, KIT-13, DOOR-01, GEOM-01, CIRC-01 and WIN-01; part 1b(1) builds the landing-area rules KIT-05 to
KIT-08, KIT-14 and KIT-15 on the counter model in scripts/counters.py; part 1b(2) builds KIT-09 to KIT-12.

Exit status: 0 when there is no ERROR, 1 when there is any, 2 for a usage or data problem (one line on stderr).
JSON: always a list with one object per room, ``{room, findings: [{severity, rule, detail, entities, values, source}],
summary}``.

Work aisle or walkway (KIT-01/02 against KIT-03)
  A WORK AISLE is the space between two work fixtures that face each other: counters, cabinets, appliances
  (including a tall unit or the fridge), and an island or peninsula, all in the kitchen. It is where a cook stands
  and works, so it gets the tighter KIT-01 (one cook) or KIT-02 (two or more cooks) value. A WALKWAY is any other
  passage in the kitchen: the front of a fixture or island (or the part of one) that has no work fixture facing it,
  and what it meets instead is a wall, a passage opening or a piece of furniture. Nobody works on the far side, so
  KIT-03 applies. One fixture edge can be both: its stretch that faces a counter is a work aisle, and the rest of
  it is a walkway. Aisles are measured face to face: counter edges and appliance or cabinet faces (a scan has no handles, and
  the capture checklist asks for tape readings the same way, so tape and scan compare).

Heights: items stand at different heights (z). A wall cabinet over a base cabinet, a hood over a range, and a
microwave over a range overlap in plan but not in space, so z ranges (mount_height to mount_height + height)
decide whether two items can collide. An item with no height is assumed to collide with anything standing on the
floor, and not with anything hung on a wall.

Landing areas (KIT-05 to KIT-08, KIT-14, KIT-15) are best practice: WARN or nothing, never ERROR, and missing data is a
SKIP. Counter frontage comes from counters.py (runs of landing surfaces along the walls, round inside corners, and along
islands). Two items that share a stretch of counter are checked together: the stretch must be the larger of their two
needs plus shared_extra_in, and one WARN names both.

Dishwasher, work triangle, tall towers and seating (KIT-09 to KIT-12) are best practice too: WARN or nothing, never ERROR, a
missing piece of data is a SKIP, and a length within the scan tolerance of its line that isn't taped gets the tape note.
  KIT-09  the dishwasher's nearest edge within max_distance_to_sink_in of the nearest sink's (along the frontage on one run or
          one chain of runs round inside corners, else the plan distance), and min_standing_space_in between each side of a
          dishwasher on a wall and a floor-standing fixture at a right angle to it (the return run at an inside corner, or
          anything reaching into the strip beside the open door; never a neighbour in its own run, or one joined to it at a
          straight joint). No sink is KIT-07's one SKIP, which names KIT-09 and KIT-10.
  KIT-10  legs between the centre-front points of the sink, the cooking surface and the refrigerator (smallest total when there
          are several): each leg within min_leg_in and max_leg_in, the three within max_sum_in, no leg through an island or
          peninsula by more than max_island_intrusion_in. Straight lines; the traffic guideline isn't checked.
  KIT-11  no tall (tall_min_in), full-depth (full_depth_min_in) unit strictly between two work centers of different kinds on
          one run or a chain of runs joined at inside corners; a unit lying inside the corner square is fine; a refrigerator counts as
          tall when it stands between two other centers; abutting units are one bank.
  KIT-12  seats (SEATING kinds) within seat_reach_in of an island, peninsula, counter, table or desk edge: width per seat, knee
          space (the fixture's `overhang` on that side, or a tape check of `<fixture-id>.overhang.<n|e|s|w>`), and the clear
          distance behind the seats against the behind_default line of behind_seat_in.

Adapted ideas: the rule table format and the swing-arc check come from planhaus (MIT); no planhaus code is used
(see THIRD_PARTY_NOTICES.md).
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import shapely
import yaml
from shapely.ops import nearest_points
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from names import Namer, kind_word, number_word, plural
import counters
from facing import Edge, dot, facing_between, front_edges_of, poly_edges
from capture_checklist import (APPLIANCE_DOOR_KINDS, FACE, FLOOR_KINDS, PLAIN, compass, conf_of, conf_of_geometry, footprint,
                               in_kitchen_scope, island_aisle_pairs, island_aisle_target, kitchen_scope, lowest, wall_hint, wall_label, windows_word)
import yamlio
from validate import DEFAULT_TOLERANCE_IN, build_validators, load_yaml, num

ENGINE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RULES_DIR = ENGINE_ROOT / "rules"
RULE_FILES = ("kitchen.yaml", "general.yaml")   # the rule tables; other files in rules/ (scan.yaml) have other formats

SEVERITIES = ("ERROR", "WARN", "INFO", "SKIP")
# Defaults for studio values that normally come from the rules files (a rules folder without them still works).
DEFAULTS = {"ignore_in": 0.25, "as_built_margin_in": 2.0, "facing_cutoff_deg": 10.0, "min_facing_overlap_in": 6.0,
            "lookahead_in": 72.0, "min_span_in": 12.0, "doorway_strip_in": 3.0, "nested_fraction": 0.9, "low_z_in": 30.0,
            "mouth_in": 60.0, "seed_in": 30.0, "pinch_group_in": 12.0, "reach_over_width_in": 12.0,
            # landing rules (KIT-05 to KIT-08, KIT-14, KIT-15): keyed by rule, "RULE.key"
            "KIT-05.landing_latch_side_in": 15.0, "KIT-05.landing_across_in": 15.0, "KIT-05.across_max_distance_in": 48.0,
            "KIT-06.landing_one_side_in": 12.0, "KIT-06.landing_other_side_in": 15.0, "KIT-06.island_behind_in": 9.0,
            "KIT-06.same_level_in": 1.0,
            "KIT-07.landing_one_side_in": 24.0, "KIT-07.landing_other_side_in": 18.0, "KIT-07.landing_min_depth_in": 16.0,
            "KIT-07.landing_height_min_in": 28.0, "KIT-07.landing_height_max_in": 45.0, "KIT-07.shared_extra_in": 12.0,
            "KIT-07.join_gap_in": 1.0,
            **{f"KIT-07.{k}": v for k, v in counters.VALUE_DEFAULTS.items()},      # the counter model's studio values: one source
            "KIT-08.min_width_in": 36.0, "KIT-08.min_depth_in": 24.0, "KIT-14.landing_in": 15.0,
            "KIT-14.across_max_distance_in": 48.0, "KIT-15.landing_in": 15.0,
            # seating and towers (KIT-11, KIT-12)
            "KIT-11.tall_min_in": 60.0, "KIT-11.full_depth_min_in": 20.0, "KIT-12.seat_reach_in": 24.0,
            "KIT-12.behind_default": "edge_past", "KIT-09.max_distance_to_sink_in": 36.0,
            "KIT-09.min_standing_space_in": 21.0, "KIT-10.max_sum_in": 312.0, "KIT-10.min_leg_in": 48.0, "KIT-10.max_leg_in": 108.0,
            "KIT-10.max_island_intrusion_in": 12.0, "KIT-12.width_per_seat_in": 24.0,
            "KIT-12.knee_depth_by_surface_height_in": {30: 18.0, 36: 15.0, 42: 12.0},
            "KIT-12.behind_seat_in": {"no_traffic": 32.0, "edge_past": 36.0, "walk_past": 44.0}}
DEFAULT_DOOR_HEIGHT_IN = 80.0
DEFAULT_SWING_IN = 24.0       # KIT-09: how far an open dishwasher door reaches when its swing depth isn't recorded
SEARCH_SLACK_IN = 0.02        # CIRC-01's width search is exact to about 0.01 in; a width within this of a line is on it
LEGEND = "Left and right mean as you face the wall from inside the room."
SEATING = {"stool", "barstool", "bar-stool", "chair", "bench"}      # tucked under counters and tables: not obstacles
# Object kinds that are a table or desk to sit at: dining, kitchen and bar tables and desks. Not side, end, coffee, console or night
# tables. One list for KIT-12's surfaces and for GEOM-01's "a chair pulled in under a table".
SEAT_SURFACE_KINDS = ("table", "dining-table", "kitchen-table", "breakfast-table", "bar-table", "desk", "writing-desk", "work-desk")
NESTED = {("cooktop", "base-cabinet"), ("cooktop", "counter"), ("cooktop", "island"), ("cooktop", "peninsula"),
          ("sink", "counter")}                                      # set into another fixture: they overlap on purpose
HOSTS = {"island", "peninsula", "base-cabinet", "counter"}          # appliances set inside one of these are nested
APPLIANCE_DOORS = APPLIANCE_DOOR_KINDS
# Where an item's geometry comes from (its prov src, else its room's; a field-level `src: proposal` counts too).
# Planned items are proposals (and, later, scenario edits, which use `proposal`); everything else, including
# assumed and missing, describes the house as built. See Ctx.conflict_severity for how that decides severity.
PLANNED_SRC = {"proposal"}
FRONT_SRC = {"owner", "proposal"}      # who may say which way a freestanding appliance faces
AS_BUILT_SRC = {"scan", "tape", "photo", "doc", "owner", "derived"}


class DataError(Exception):
    """A usage or data problem: reported as one line, exit 2."""


# --------------------------------------------------------------------------- findings

@dataclass
class Finding:
    severity: str
    rule: str
    detail: str
    entities: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    source: str = ""

    def __post_init__(self) -> None:
        self.detail = once_each_hint(self.detail)           # a wall hint in brackets is given once per line, whatever the rule

    def line(self) -> str:
        return f"{self.severity} {self.rule}: {self.detail}"


def fmt(v: float) -> str:
    """Inches for a sentence: 40, 40.5, 40.25 (never 40.0)."""
    return f"{round(v, 2):g} in"


def rounded(values: dict[str, Any]) -> dict[str, Any]:
    return {k: float(round(v, 2)) if isinstance(v, float) else v for k, v in values.items()}


# --------------------------------------------------------------------------- rules

BEHIND_LINES = ("no_traffic", "edge_past", "walk_past")


def check_seating_values(file: str, rule: dict) -> None:
    """KIT-12's values must make sense as written: the knee table's heights are numbers, behind_seat_in has only the lines
    no_traffic, edge_past and walk_past, behind_default is one of them and seat_reach_in isn't negative. Anything else is a
    rules-file error here, not an internal error while checking a room."""
    if rule["id"] != "KIT-12":
        return
    knee = rule.get("knee_depth_by_surface_height_in")
    if knee is not None and (not isinstance(knee, dict) or not knee
                             or any(isinstance(k, bool) or not isinstance(k, (int, float)) for k in knee)):
        raise DataError(f"{file}: KIT-12.knee_depth_by_surface_height_in must map table heights (numbers of inches) to depths")
    lines = rule.get("behind_seat_in")
    if lines is not None and (not isinstance(lines, dict) or not lines or any(k not in BEHIND_LINES for k in lines)):
        raise DataError(f"{file}: KIT-12.behind_seat_in may only have the lines {', '.join(BEHIND_LINES)}")
    default = rule.get("behind_default", DEFAULTS["KIT-12.behind_default"])
    if default not in BEHIND_LINES or default not in (lines if lines is not None else DEFAULTS["KIT-12.behind_seat_in"]):
        raise DataError(f"{file}: KIT-12.behind_default must be one of the behind_seat_in lines ({', '.join(BEHIND_LINES)})")
    reach = rule.get("seat_reach_in")
    if reach is not None and reach < 0:
        raise DataError(f"{file}: KIT-12.seat_reach_in must not be negative")


def load_rules(rules_dir: Path) -> dict[str, dict]:
    """The rules by ID, from kitchen.yaml and general.yaml (plus any other file in the folder with a `rules` list)."""
    if not rules_dir.is_dir():
        raise DataError(f"rules folder not found: {rules_dir}")
    rules: dict[str, dict] = {}
    for path in sorted(rules_dir.glob("*.yaml")):
        try:
            data = yamlio.load(path)
        except (OSError, yaml.YAMLError) as exc:
            raise DataError(f"{path.name}: can't read the rules file ({exc.__class__.__name__})") from exc
        if not isinstance(data, dict) or "rules" not in data:
            if path.name in RULE_FILES:
                raise DataError(f"{path.name}: no `rules` list")
            continue
        if not isinstance(data["rules"], list):
            raise DataError(f"{path.name}: `rules` must be a list")
        for i, rule in enumerate(data["rules"]):
            if not isinstance(rule, dict) or not isinstance(rule.get("id"), str):
                raise DataError(f"{path.name}: rule #{i + 1} has no id")
            for key in ("name", "source"):
                if not isinstance(rule.get(key), str):
                    raise DataError(f"{path.name}: {rule['id']} has no `{key}`")
            for key, value in rule.items():
                numbers = list(value.values()) if isinstance(value, dict) else [value]
                if key.endswith("_in") and any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in numbers):
                    raise DataError(f"{path.name}: {rule['id']}.{key} must be a number of inches")
            check_seating_values(path.name, rule)
            if rule["id"] in rules:
                raise DataError(f"{path.name}: rule {rule['id']} is defined twice")
            rules[rule["id"]] = rule
    if not rules:
        raise DataError(f"no rules found in {rules_dir}")
    return rules


def grade(rule: dict, value: float) -> tuple[str | None, str | None]:
    """(severity, the rule key that was crossed): below min_in -> ERROR, below ideal_in -> WARN (SPEC §8.1)."""
    if rule.get("min_in") is not None and value < rule["min_in"]:
        return "ERROR", "min_in"
    if rule.get("ideal_in") is not None and value < rule["ideal_in"]:
        return "WARN", "ideal_in"
    return None, None


def value_source(rule: dict, key: str | None) -> str:
    """Where the crossed value comes from: the rule's source, unless the value has its own (`min_source: studio`)."""
    if key:
        own = rule.get(key.removesuffix("_in") + "_source") or rule.get(key + "_source")
        if own:
            return own
    return rule["source"]


def tolerance_note(rule: dict, value: float, conf: str | None, tol: float) -> tuple[str, dict] | None:
    """A value within the tolerance (SPEC §4.4) of a threshold that only a scan backs gets a note that a tape check
    would settle it. The severity doesn't change."""
    if conf == "H":
        return None
    near = [(abs(value - rule[k]), k, rule[k]) for k in ("min_in", "ideal_in")
            if rule.get(k) is not None and abs(value - rule[k]) <= tol]
    if not near:
        return None
    _, key, line = min(near)
    return (f"This is within {fmt(tol)} of the {fmt(line)} line and the reading isn't taped, so a tape check "
            f"would settle it.", {"near_line_in": line, "confidence": conf})


# --------------------------------------------------------------------------- model context

def coords_of(geom) -> list[tuple[float, float]]:
    return [tuple(p) for p in shapely.get_coordinates(geom)]


def z_range(item: dict) -> tuple[float, float | None]:
    """Floor-to-top of an item: mount_height up to mount_height + height (None when the height isn't known)."""
    z0 = num(item.get("mount_height")) or 0.0
    h = num(item.get("height"))
    return z0, (z0 + h if h is not None else None)


def z_overlap(a: dict, b: dict) -> bool:
    (a0, a1), (b0, b1) = z_range(a), z_range(b)
    if a1 is None or b1 is None:
        return (a0 > 0) == (b0 > 0)         # one hangs on a wall and the other stands: assume they're stacked
    return a0 < b1 - 0.01 and b0 < a1 - 0.01


def overlap_depth(a: Polygon, b: Polygon) -> float:
    """How far two shapes overlap: the short side of the overlap's bounding rectangle (0 when they only touch)."""
    inter = a.intersection(b)
    if inter.is_empty or inter.area < 1e-6:
        return 0.0
    ring = list(inter.minimum_rotated_rectangle.exterior.coords)
    sides = [math.dist(ring[i], ring[i + 1]) for i in range(2)]
    return min(sides)


def sector(center: tuple[float, float], radius: float, v_from: tuple[float, float], v_to: tuple[float, float],
           steps: int = 16) -> Polygon:
    """A pie slice swept from direction v_from to v_to (the short way round)."""
    a0, a1 = math.atan2(v_from[1], v_from[0]), math.atan2(v_to[1], v_to[0])
    d = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
    pts = [center] + [(center[0] + radius * math.cos(a0 + d * i / steps),
                       center[1] + radius * math.sin(a0 + d * i / steps)) for i in range(steps + 1)]
    return Polygon(pts)


class Ctx:
    """One room, ready for the checks: shapes, walls, the kitchen area, the rules and the house facts."""

    def __init__(self, room: dict, rooms: dict[str, dict], rules: dict[str, dict], house: dict,
                 taped: dict[str, float], tol: float):
        self.room, self.rooms, self.rules, self.house, self.taped, self.tol = room, rooms, rules, house, taped, tol
        self.id = room["id"]
        self.poly = Polygon(room["polygon"])
        self.walls = {w["id"]: w for w in room.get("walls", [])}
        self.openings = room.get("openings", [])
        self.fixtures = room.get("fixtures", [])
        self.objects = room.get("objects", [])
        self.shapes: dict[str, Polygon | None] = {
            it["id"]: footprint(it, self.walls, self.poly) for it in self.fixtures + self.objects}
        self.items = {it["id"]: it for it in self.fixtures + self.objects}
        cooks = num(house.get("household", {}).get("cooks"))
        self.cooks = int(cooks) if cooks is not None else None
        self.kitchen, self.kitchen_zone_ids = kitchen_scope(room, self.poly)

    def rule(self, rule_id: str) -> dict | None:
        return self.rules.get(rule_id)

    # -- names the owner can find (the capture checklist's wall labels and hints)
    def wall_ref(self, wall_id: str) -> str:
        return f"wall {wall_label(wall_id)}{wall_hint(wall_id, self.fixtures, self.openings, self.walls)}"

    def src_of(self, item: dict) -> str | None:
        return (item.get("prov") or self.room["prov"]).get("src")

    def planned(self, item: dict) -> bool:
        """True for a planned item (PLANNED_SRC): its own prov, its room's, or any field of it, at any depth,
        says `proposal`."""
        return self.src_of(item) in PLANNED_SRC or has_proposal(item)

    def value(self, rule_id: str, key: str) -> float:
        """A rule's value, else the default for that rule ("RULE.key"), else the general default."""
        rule = self.rules.get(rule_id) or {}
        if key in rule:
            return rule[key]
        return DEFAULTS[f"{rule_id}.{key}"] if f"{rule_id}.{key}" in DEFAULTS else DEFAULTS[key]

    @property
    def noise(self) -> float:
        return self.value("GEOM-01", "ignore_in")

    def conflict_severity(self, items: list[dict], overlap_in: float, kind: str, rule_id: str = "",
                          ctxs: "list[Ctx] | None" = None) -> str | None:
        """The one policy for a geometric conflict. None below the rounding noise. If any item involved is planned:
        ERROR. If all are as-built and the conflict is static (two things in the same space, a fixture in a
        doorway), the model is off: INFO. If all are as-built and it is in use (a door arc, an appliance door, an item
        over a window), ERROR only when it exceeds the rule's as_built_margin_in (studio value), else INFO.
        `ctxs` (parallel to `items`) names the room each item belongs to, whose provenance judges it."""
        if overlap_in <= self.noise:
            return None
        ctxs = ctxs or [self] * len(items)
        if any(c.planned(i) for i, c in zip(items, ctxs)):
            return "ERROR"
        if kind == "static":
            return "INFO"
        return "ERROR" if overlap_in > self.value(rule_id, "as_built_margin_in") else "INFO"

    def off_note(self, items: list[dict], ctxs: "list[Ctx] | None" = None) -> str:
        """Why an as-built conflict is probably the model's fault, and how to settle it. When an item is in another
        room (a door swinging into it), that room's own source is named."""
        ctxs = ctxs or [self] * len(items)
        foreign = [(i, c) for i, c in zip(items, ctxs) if c is not self]
        if foreign:
            i, c = foreign[0]
            room = c.room.get("name", c.id).lower()
            who = f"the {room}'s {'scan' if c.src_of(i) == 'scan' else 'model'}"
        else:
            who = "the scan" if all(c.src_of(i) == "scan" for i, c in zip(items, ctxs)) else "the model"
        taped = all(conf_of_geometry(i.get("width"), i.get("prov"), c.room["prov"]) == "H" for i, c in zip(items, ctxs))
        return f"{who} is probably off there" + ("" if taped else "; a tape check would settle it")

    @property
    def namer(self) -> Namer:
        if not hasattr(self, "_namer"):
            self._namer = Namer(self.room, self.rooms)
        return self._namer

    @property
    def short_namer(self) -> Namer:
        if not hasattr(self, "_short"):
            self._short = Namer(self.room, self.rooms, hints=False)
        return self._short

    def nice(self, item: dict, short: bool = False) -> str:
        """A distinct, kind-based name (never a label or an ID); `short` leaves out the wall hints."""
        return (self.short_namer if short else self.namer).name(item["id"])

    opening_name = nice

    def units(self, items: list[dict]) -> list[tuple[dict, Any, list[str]]]:
        """One entry per unit: a double-counted cluster is a single obstacle (the union of its footprints)."""
        out, seen = [], set()
        for it in items:
            members = self.namer.clusters.get(it["id"], [it["id"]])
            if members[0] in seen:
                continue
            seen.add(members[0])
            shapes = [self.shapes[m] for m in members if self.shapes.get(m) is not None]
            if shapes:
                out.append((it, unary_union(shapes) if len(shapes) > 1 else shapes[0], list(members)))
        return out

    def edge_name(self, item: dict, edge: Edge | None = None) -> str:
        """How the capture checklist names a fixture's edge for a tape reading (door face for appliances)."""
        kind = item["kind"]
        if kind in ("island", "peninsula") and edge is not None:
            return f"the {kind}'s {compass(*edge.n)} countertop edge"
        if kind in FACE:
            return re.sub(r"\s*\([^)]*\)", "", FACE[kind])
        name = PLAIN.get(kind, kind.replace("-", " "))
        if not item.get("wall"):
            return f"the {name} edge"
        window = any(o["wall"] == item["wall"] and o["kind"] == "window" for o in self.openings)
        return f"the {name} edge along wall {wall_label(item['wall'])}" + (f" (the wall with the {windows_word(item['wall'], self.openings)})" if window else "")

    def in_kitchen(self, item: dict) -> bool:
        return in_kitchen_scope(item, self.shapes.get(item["id"]), self.kitchen, self.kitchen_zone_ids)

    def work_fixtures(self) -> list[dict]:
        return [f for f in self.fixtures if f["kind"] in FLOOR_KINDS and self.shapes.get(f["id"]) is not None
                and self.in_kitchen(f)]

    def conf(self, item: dict) -> str | None:
        return lowest(*(conf_of_geometry(item.get(k), item.get("prov"), self.room["prov"])
                        for k in ("position", "offset", "width", "depth") if k in item or k in ("width", "depth")))

    def inward(self, wall: dict, point: tuple[float, float]) -> tuple[float, float]:
        """Unit normal of a wall pointing into the room, tested at `point` on the wall."""
        (ax, ay), (bx, by) = wall["from"], wall["to"]
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        n = (-uy, ux)
        if not self.poly.contains(Point(point[0] + n[0] * 2, point[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        return n

    def opening_geometry(self, o: dict):
        """(near end, far end, unit along the wall, inward normal) of an opening, or None if it can't be placed."""
        wall = self.walls.get(o["wall"])
        off, width = num(o.get("offset")), num(o.get("width"))
        if wall is None or off is None or width is None:
            return None
        (ax, ay), (bx, by) = wall["from"], wall["to"]
        length = math.hypot(bx - ax, by - ay)
        u = ((bx - ax) / length, (by - ay) / length)
        near = (ax + u[0] * off, ay + u[1] * off)
        far = (ax + u[0] * (off + width), ay + u[1] * (off + width))
        mid = ((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        return near, far, u, self.inward(wall, mid)

    def swing_region(self, o: dict) -> Polygon | None:
        """The floor the door leaf sweeps (a quarter circle, radius = opening width), or None without a swing."""
        swing = o.get("swing") or {}
        geo = self.opening_geometry(o)
        if geo is None or swing.get("into") not in ("this-room", "other-side") or swing.get("hinge") not in ("left", "right"):
            return None
        near, far, u, n = geo
        left = (n[1], -n[0])                       # looking from the room at the door: left of the facing direction
        hinge_left = swing["hinge"] == "left"
        hinge, other = (far, near) if (dot(left, u) > 0) == hinge_left else (near, far)
        width = math.dist(near, far)
        closed = ((other[0] - hinge[0]) / width, (other[1] - hinge[1]) / width)
        opened = n if swing["into"] == "this-room" else (-n[0], -n[1])
        return sector(hinge, width, closed, opened)

    def other_room(self, o: dict) -> "Ctx | None":
        target = self.rooms.get(o.get("to", ""))
        return Ctx(target, self.rooms, self.rules, self.house, self.taped, self.tol) if target else None

    def blocks_floor(self, item: dict, limit: float | None = None) -> bool:
        return z_range(item)[0] < (self.value("GEOM-01", "low_z_in") if limit is None else limit)


def has_proposal(v: Any) -> bool:
    """True when `src: proposal` appears anywhere inside an item (a field's provenance, a nested block, a list)."""
    if isinstance(v, dict):
        return v.get("src") in PLANNED_SRC or any(has_proposal(x) for x in v.values())
    if isinstance(v, list):
        return any(has_proposal(x) for x in v)
    return False


def overlap(a: Polygon, b: Polygon) -> float:
    """How far two shapes overlap, in inches (0 when they only touch)."""
    return overlap_depth(a, b)


def nested(ctx: Ctx, a: dict, b: dict) -> bool:
    """One set into the other on purpose: a cooktop or sink in a counter, or an appliance inside an island or cabinet."""
    ka, kb = a["kind"], b["kind"]
    if (ka, kb) in NESTED or (kb, ka) in NESTED:
        return True
    for inner, host in ((a, b), (b, a)):
        if host["kind"] in HOSTS and inner["kind"] in APPLIANCE_DOORS | {"cooktop", "sink", "microwave"}:
            si, sh = ctx.shapes.get(inner["id"]), ctx.shapes.get(host["id"])
            if si is not None and sh is not None and si.area > 0 and si.intersection(sh).area >= ctx.value("GEOM-01", "nested_fraction") * si.area:
                return True
    return False


# --------------------------------------------------------------------------- front edges and facing pairs

def front_edges(ctx: Ctx, item: dict) -> list[Edge]:
    """The edges of an item a person stands in front of (see facing.front_edges_of)."""
    return front_edges_of(ctx.shapes[item["id"]], item, ctx.walls, ctx.poly)


@dataclass
class Facing:
    a: dict
    ea: Edge
    b: dict
    eb: Edge
    gap: float
    lo: float       # the stretch of a's edge that faces b, measured from the edge's start
    hi: float


def group_of(item: dict) -> str:
    """Fixtures in one run along a wall form one group; a freestanding fixture is its own group."""
    return f"wall:{item['wall']}" if item.get("wall") and item["kind"] not in ("island", "peninsula") else item["id"]


def facing_pairs(ctx: Ctx, work: list[dict]) -> list[Facing]:
    out: list[Facing] = []
    cutoff = ctx.value("KIT-01", "facing_cutoff_deg")
    min_overlap = ctx.value("KIT-01", "min_facing_overlap_in")
    lookahead = ctx.value("KIT-01", "lookahead_in")
    fronts = {f["id"]: front_edges(ctx, f) for f in work}
    for a in work:
        for ea in fronts[a["id"]]:
            for b in work:
                if b is a:
                    continue
                for eb in fronts[b["id"]]:
                    hit = facing_between(ea, eb, cutoff, min_overlap, lookahead, ctx.noise)
                    if hit:
                        out.append(Facing(a, ea, b, eb, hit[0], hit[1], hit[2]))
    return out


# --------------------------------------------------------------------------- KIT-01, KIT-02, KIT-03

def island_target(ctx: Ctx, item: dict, edge: Edge) -> str:
    """The capture checklist's name for an island aisle reading (`<room>:<island>-<side>-aisle`)."""
    return island_aisle_target(ctx.id, item["id"], compass(*edge.n))


def island_side(ctx: Ctx, f: Facing) -> str | None:
    """The capture checklist's tape target for the island side this pair is on, or None when no island is in it."""
    isl = next(((it, e) for it, e in ((f.a, f.ea), (f.b, f.eb)) if it["kind"] in ("island", "peninsula")), None)
    return island_target(ctx, *isl) if isl else None


def asked_pairs(ctx: Ctx) -> dict[str, dict]:
    """Island aisle target -> the fixture the capture checklist asks that reading across to (the nearest fixture
    facing that island side). Both tools use `island_aisle_pairs` and the same facing rule, so a tape lands on the
    pair it was for and the capture checklist never asks about a pair this checker won't evaluate."""
    values = {k: ctx.value("KIT-01", k) for k in ("facing_cutoff_deg", "min_facing_overlap_in", "lookahead_in")}
    work = ctx.work_fixtures()
    out: dict[str, dict] = {}
    for isl in work:
        if isl["kind"] in ("island", "peninsula"):
            for pair in island_aisle_pairs(isl, work, ctx.shapes, ctx.walls, ctx.poly, values, ctx.noise):
                out[island_aisle_target(ctx.id, isl["id"], pair["side"])] = pair["fixture"]
    return out


def tape_is_for(ctx: Ctx, f: Facing, asked: dict[str, dict]) -> bool:
    """A taped island aisle belongs to the pair the capture item asked about: the island side's nearest scanned
    fixture (or the run it stands in). A side the helper has no pair for takes the tape on any pair."""
    target = island_side(ctx, f)
    other = asked.get(target)
    if target is None or other is None:
        return True
    mine = f.b if f.a["kind"] in ("island", "peninsula") else f.a
    if mine["kind"] in ("island", "peninsula"):
        return True
    return group_of(mine) == group_of(other)


def aisle_finding(ctx: Ctx, rule: dict, one_cook: bool, f: Facing, tape_applies: bool = True) -> list[Finding]:
    """The work-aisle finding for one pair, plus an INFO when a taped reading and the scan differ by more than the
    tolerance. A taped island aisle replaces the scan's value for the pair it was measured for (SPEC §4.4: tape
    beats scan); `tape_applies` is False for the other runs facing the same island side."""
    gap, conf, taped = f.gap, lowest(ctx.conf(f.a), ctx.conf(f.b)), None
    isl = next(((it, e) for it, e in ((f.a, f.ea), (f.b, f.eb)) if it["kind"] in ("island", "peninsula")), None)
    target = island_target(ctx, *isl) if isl else None
    if not tape_applies:
        target = None            # not the pair the capture item asks about: no tape target, no tape note
    out: list[Finding] = []
    if target in ctx.taped and tape_applies:
        scan_gap, gap, conf, taped = gap, ctx.taped[target], "H", ctx.taped[target]
        if abs(gap - scan_gap) > ctx.tol:
            out.append(Finding("INFO", rule["id"], f"The scan and the tape differ by {fmt(abs(gap - scan_gap))} at the aisle "
                               f"between {ctx.edge_name(f.a, f.ea)} and {ctx.edge_name(f.b, f.eb)} (scan {fmt(scan_gap)}, "
                               f"tape {fmt(gap)}); the tape is used.", [f.a["id"], f.b["id"]],
                               rounded({"scan_in": scan_gap, "tape_in": gap, "target": target}), rule["source"]))
    severity, key = grade(rule, gap)
    if severity is None:
        return out
    who = "one cook" if one_cook else "two or more cooks"
    below = f"below the {fmt(rule[key])} {'studio minimum' if severity == 'ERROR' else 'ideal'} for {who}"
    detail = (f"Work aisle between {ctx.edge_name(f.a, f.ea)} and {ctx.edge_name(f.b, f.eb)} is {fmt(gap)}, {below}"
              + (" (taped)" if taped is not None else "") + ".")
    values = {"clear_in": gap, "min_in": rule.get("min_in"), "ideal_in": rule.get("ideal_in"), "confidence": conf,
              "cooks": "1" if one_cook else "2+"}
    note = tolerance_note(rule, gap, conf, ctx.tol) if (tape_applies or isl is None) else None
    if note:
        detail += " " + note[0]
        values["near_line_in"] = note[1]["near_line_in"]
    if target:
        values["target"] = target
    return out + [Finding(severity, rule["id"], detail, [f.a["id"], f.b["id"]], rounded(values), value_source(rule, key))]


def check_aisles(ctx: Ctx) -> list[Finding]:
    work = ctx.work_fixtures()
    pairs = facing_pairs(ctx, work)
    out: list[Finding] = []
    one, two = ctx.rule("KIT-01"), ctx.rule("KIT-02")
    if ctx.cooks is None:
        rule = one                         # not recorded: check the one-cook aisle, and say KIT-02 couldn't be
        if two:
            out.append(Finding("SKIP", "KIT-02", "Number of cooks not recorded (household.cooks in house.yaml), so the "
                               "2+ cook work aisle wasn't checked.", [], {"cooks": None}, two["source"]))
    elif ctx.cooks >= 2:
        rule = two
    else:
        rule = one
    if rule:
        # one finding per pair of runs: the tightest pair stands for the aisle between them
        best: dict[tuple[str, str], Facing] = {}
        for f in pairs:
            key = tuple(sorted((group_of(f.a), group_of(f.b))))
            if key not in best or f.gap < best[key].gap:
                best[key] = f
        asked = asked_pairs(ctx)
        for f in best.values():
            out += aisle_finding(ctx, rule, rule["id"] == "KIT-01", f, tape_is_for(ctx, f, asked))
    if ctx.rule("KIT-03"):
        out += walkway_findings(ctx, ctx.rule("KIT-03"), work, pairs)
    return out


def min_forward(geom, origin: tuple[float, float], n: tuple[float, float]) -> tuple[float, tuple[float, float]] | None:
    pts = coords_of(geom)
    if not pts:
        return None
    best = min(pts, key=lambda p: dot((p[0] - origin[0], p[1] - origin[1]), n))
    return dot((best[0] - origin[0], best[1] - origin[1]), n), best


def walkway_findings(ctx: Ctx, rule: dict, work: list[dict], pairs: list[Facing]) -> list[Finding]:
    """KIT-03: for each stretch of a work fixture's front that no work fixture faces, how far to the first wall or
    piece of furniture. The tightest stretch per fixture group and thing met stands for the walkway."""
    obstacles = [(it["id"], it, ctx.shapes[it["id"]]) for it in ctx.fixtures + ctx.objects
                 if ctx.shapes.get(it["id"]) is not None and ctx.blocks_floor(it)
                 and not (it in ctx.objects and it["kind"] in SEATING)]
    best: dict[tuple[str, str], tuple[float, Finding]] = {}
    for a in work:
        for ea in front_edges(ctx, a):
            covered = [(f.lo, f.hi) for f in pairs if f.a is a and f.ea == ea]
            # an item touching a (the other run at a corner) isn't across from it: that stretch isn't a passage either
            for oid, it, shape in obstacles:
                if it is not a and shape.distance(ctx.shapes[a["id"]]) < 0.5:
                    along = [dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.t) for p in coords_of(shape)]
                    ahead = [dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.n) for p in coords_of(shape)]
                    if min(ahead) < 1.0 and max(ahead) > 1.0:
                        covered.append((max(0.0, min(along)), min(ea.length, max(along))))
            covered.sort()
            free, cursor = [], 0.0
            for lo, hi in covered + [(ea.length, ea.length)]:
                if lo - cursor >= ctx.value("KIT-03", "min_span_in"):
                    free.append((cursor, lo))
                cursor = max(cursor, hi)
            for s0, s1 in free:
                p0 = (ea.a[0] + ea.t[0] * (s0 + 0.1), ea.a[1] + ea.t[1] * (s0 + 0.1))
                p1 = (ea.a[0] + ea.t[0] * (s1 - 0.1), ea.a[1] + ea.t[1] * (s1 - 0.1))
                far = ctx.value("KIT-01", "lookahead_in")
                strip = Polygon([p0, p1, (p1[0] + ea.n[0] * far, p1[1] + ea.n[1] * far),
                                 (p0[0] + ea.n[0] * far, p0[1] + ea.n[1] * far)])
                hits: list[tuple[float, str, Any, tuple[float, float]]] = []
                wall_hit = strip.intersection(ctx.poly.exterior)
                if not wall_hit.is_empty and (m := min_forward(wall_hit, ea.a, ea.n)):
                    hits.append((m[0], "wall", None, m[1]))
                for oid, it, shape in obstacles:
                    if it is a:
                        continue
                    inter = strip.intersection(shape)
                    if inter.is_empty or inter.area < 1e-6:
                        continue
                    sides = [dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.t) for p in coords_of(inter)]
                    if max(sides) - min(sides) >= ctx.value("KIT-01", "min_facing_overlap_in") and (m := min_forward(inter, ea.a, ea.n)):
                        hits.append((m[0], "item", it, m[1]))
                if not hits:
                    continue
                gap, kind, it, point = min(hits, key=lambda h: h[0])
                if gap > far - 0.5:
                    continue
                if kind == "wall":
                    wall_id = min(ctx.walls, key=lambda w: LineString(
                        [ctx.walls[w]["from"], ctx.walls[w]["to"]]).distance(Point(point)), default=None)
                    near_pts = [p for p in coords_of(wall_hit) if dot((p[0] - ea.a[0], p[1] - ea.a[1]), ea.n) <= gap + 0.5]
                    opening = next((o for o in ctx.openings if o["wall"] == wall_id and o["kind"] in ("door", "passage")
                                    and any(_opening_covers(ctx, o, p) for p in near_pts)), None)
                    target = (ctx.opening_name(opening) if opening else ctx.wall_ref(wall_id) if wall_id else "the wall")
                    meets = "passage" if opening else "wall"
                    ent = [opening["id"]] if opening else ([wall_id] if wall_id else [])
                    key_id = opening["id"] if opening else (wall_id or "wall")
                else:
                    target, meets, ent, key_id = ctx.nice(it), "furniture", [it["id"]], it["id"]
                severity, line_key = grade(rule, gap)
                if severity is None:
                    continue
                conf = lowest(ctx.conf(a), *( [ctx.conf(it)] if kind == "item" else []))
                detail = (f"Walkway from {ctx.edge_name(a, ea)} to {target} is {fmt(gap)}, below the "
                          f"{fmt(rule[line_key])} guideline. Nobody works on the far side, so this isn't a work aisle.")
                values = {"clear_in": gap, "ideal_in": rule.get("ideal_in"), "confidence": conf, "meets": meets}
                note = tolerance_note(rule, gap, conf, ctx.tol)
                if note:
                    detail += " " + note[0]
                    values["near_line_in"] = note[1]["near_line_in"]
                finding = Finding(severity, rule["id"], detail, [a["id"]] + ent, rounded(values), value_source(rule, line_key))
                key = (group_of(a), key_id)
                if key not in best or gap < best[key][0]:
                    best[key] = (gap, finding)
    return [f for _, f in best.values()]


def _opening_covers(ctx: Ctx, o: dict, point: tuple[float, float]) -> bool:
    geo = ctx.opening_geometry(o)
    if geo is None:
        return False
    near, far, _, _ = geo
    return LineString([near, far]).distance(Point(point)) <= 1.0


# --------------------------------------------------------------------------- KIT-04

def check_doorway_width(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("KIT-04")
    out: list[Finding] = []
    for o in ctx.openings:
        if o["kind"] not in ("door", "passage"):
            continue
        geo = ctx.opening_geometry(o)
        if geo is None:
            continue
        near, far, _, _ = geo
        mid = Point((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        if ctx.kitchen is None or not ctx.kitchen.buffer(6).covers(mid):
            continue
        width = num(o.get("width"))
        severity, key = grade(rule, width)
        if severity is None:
            continue
        conf = conf_of(o.get("width"), o.get("prov"), ctx.room["prov"])
        detail = (f"Clear width of {ctx.opening_name(o)} is {fmt(width)}, below the {fmt(rule[key])} guideline.")
        values = {"clear_in": width, "ideal_in": rule.get("ideal_in"), "confidence": conf}
        note = tolerance_note(rule, width, conf, ctx.tol)
        if note:
            detail += " " + note[0]
            values["near_line_in"] = note[1]["near_line_in"]
        out.append(Finding(severity, "KIT-04", detail, [o["id"]], rounded(values), value_source(rule, key)))
    return out


# --------------------------------------------------------------------------- KIT-13

def appliance_front(ctx: Ctx, item: dict) -> Edge | None:
    """The edge an appliance's door opens from: its front along a wall, else (freestanding) the edge facing
    where `rotation` points it (at rotation 0 the front faces plan south, -y; rotation is counterclockwise).
    None when it stands free and no rotation is recorded by the owner or a proposal (not by a scan)."""
    edges = poly_edges(ctx.shapes[item["id"]])
    if item.get("wall") in ctx.walls:
        return front_edges(ctx, item)[0]
    rot = item.get("rotation")
    if not isinstance(rot, (int, float)) or isinstance(rot, bool):
        return None
    if ctx.src_of(item) not in FRONT_SRC:        # a scanner folds rotations into (-90, 90], so it can't tell front from back
        return None
    r = math.radians(rot)
    face = (math.sin(r), -math.cos(r))
    return max(edges, key=lambda e: dot(e.n, face))


def door_region(ctx: Ctx, item: dict, edge: Edge) -> Polygon | None:
    """The floor an appliance door covers when open, from its `door` block, or None when it has no door."""
    door = item.get("door") or {}
    depth = num(door.get("swing_depth"))
    kind = door.get("type")
    if kind in ("drop-down", "drawer"):
        a, b, n = edge.a, edge.b, edge.n
        return Polygon([a, b, (b[0] + n[0] * depth, b[1] + n[1] * depth), (a[0] + n[0] * depth, a[1] + n[1] * depth)])
    right = (-edge.n[1], edge.n[0])               # a person facing the appliance: their right-hand side
    corners = sorted((edge.a, edge.b), key=lambda p: dot(p, right))
    left_c, right_c = corners
    width = edge.length

    def leaf(hinge, other):
        return sector(hinge, depth, ((other[0] - hinge[0]) / width, (other[1] - hinge[1]) / width), edge.n)
    if kind == "side-hinged-right":
        return leaf(right_c, left_c)
    if kind == "side-hinged-left":
        return leaf(left_c, right_c)
    if kind == "french":
        return unary_union([leaf(right_c, left_c), leaf(left_c, right_c)])
    return None


def _depth(cand: dict, a: dict, b: dict) -> float:
    return cand[frozenset((a["id"], b["id"]))][2]


def up(text: str) -> str:
    return text[:1].upper() + text[1:]


def check_door_conflicts(ctx: Ctx) -> list[Finding]:
    """KIT-13. Each appliance door is checked against the bodies of the other floor-level fixtures first (a door that
    hits the unit beside or across from it), then, only for pairs whose bodies are clear, against the other
    appliance's open door, then against entry-door swings. Appliances set inside an island are nested, not hit."""
    rule = ctx.rule("KIT-13")
    out: list[Finding] = []
    regions: dict[str, Polygon] = {}
    for f in ctx.fixtures:
        if f["kind"] not in APPLIANCE_DOORS or not ctx.in_kitchen(f) or ctx.shapes.get(f["id"]) is None:
            continue
        door = f.get("door")
        who = up(ctx.nice(f))
        if not isinstance(door, dict) or not door.get("type"):
            out.append(Finding("SKIP", "KIT-13", f"{who} has no door data (type and swing depth), so its door can't be "
                               f"checked.", [f["id"]], {"missing": "door"}, rule["source"]))
            continue
        if door["type"] == "none":
            continue
        if num(door.get("swing_depth")) is None:
            out.append(Finding("SKIP", "KIT-13", f"{who} has a {door['type']} door but no swing depth, so its door can't "
                               f"be checked.", [f["id"]], {"missing": "door.swing_depth"}, rule["source"]))
            continue
        edge = appliance_front(ctx, f)
        if edge is None:
            out.append(Finding("SKIP", "KIT-13", f"{who} isn't against a wall and which way it faces isn't recorded "
                               f"(a scan can't tell front from back; rotation from the owner or a proposal can), so its door can't be checked.", [f["id"]], {"missing": "rotation"}, rule["source"]))
            continue
        region = door_region(ctx, f, edge)
        if region is not None:
            regions[f["id"]] = region
    entry = {o["id"]: (o, ctx.swing_region(o)) for o in ctx.openings
             if o["kind"] == "door" and (o.get("swing") or {}).get("into") == "this-room"}
    bodies = [f for f in ctx.fixtures if f["kind"] in FLOOR_KINDS and ctx.shapes.get(f["id"]) is not None]

    def report(items: list[dict], subject: dict, what: str, depth: float, sev: str, extra: str = "") -> None:
        if sev == "ERROR":
            detail = f"The open door of {ctx.nice(subject)} collides with {what}{extra}: overlap about {fmt(depth)}."
        else:
            detail = (f"The open door of {ctx.nice(subject)} just reaches {what}{extra} ({fmt(depth)}, within the "
                      f"{fmt(ctx.value('KIT-13', 'as_built_margin_in'))} the model could be off by); {ctx.off_note(items)}.")
        out.append(Finding(sev, "KIT-13", detail, [i["id"] for i in items],
                           rounded({"overlap_in": depth, "as_built_margin_in": ctx.value("KIT-13", "as_built_margin_in")}),
                           rule["source"]))

    # Per pair of fixtures: the worse of (a) a door reaching the other unit's body and (b) the two open doors meeting.
    # Only an ERROR body hit stands in for the door-vs-door check; a body that is merely touched (INFO) doesn't hide it.
    rank = {"ERROR": 0, "INFO": 1}
    cand: dict[frozenset, tuple[int, int, float, dict, dict, str, str, str]] = {}

    def offer(key: frozenset, order: int, depth: float, a: dict, b: dict, sev: str, what: str, extra: str) -> None:
        mine = (rank[sev], order, -depth, a, b, sev, what, extra)
        if key not in cand or mine[:3] < cand[key][:3]:
            cand[key] = mine
    for fid, region in regions.items():
        a = ctx.items[fid]
        for b in bodies:
            if b["id"] == fid or nested(ctx, a, b):
                continue
            depth = overlap(region, ctx.shapes[b["id"]])
            sev = ctx.conflict_severity([a, b], depth, "in_use", "KIT-13")
            if sev:
                offer(frozenset((fid, b["id"])), 0, depth, a, b, sev, ctx.nice(b), "")
    ids = list(regions)
    for i, x in enumerate(ids):
        for y in ids[i + 1:]:
            a, b = ctx.items[x], ctx.items[y]
            depth = overlap(regions[x], regions[y])
            sev = ctx.conflict_severity([a, b], depth, "in_use", "KIT-13")
            if sev:
                offer(frozenset((x, y)), 1, depth, a, b, sev, f"the open door of {ctx.nice(b)}", " when both are open")
    for _, _, _, a, b, sev, what, extra in cand.values():
        report([a, b], a, what, -_depth(cand, a, b), sev, extra)
    for fid, region in regions.items():
        a = ctx.items[fid]
        for oid, (o, swing) in entry.items():
            if swing is not None:
                depth = overlap(region, swing)
                sev = ctx.conflict_severity([a, o], depth, "in_use", "KIT-13")
                if sev:
                    report([a, o], a, f"the swing of {ctx.opening_name(o)}", depth, sev, " when that door is open")
    return out


# --------------------------------------------------------------------------- DOOR-01

def check_door_swings(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("DOOR-01")
    margin = ctx.value("DOOR-01", "as_built_margin_in")
    out: list[Finding] = []

    for o in ctx.openings:
        if o["kind"] != "door":
            continue
        name = ctx.opening_name(o)
        swing = o.get("swing") or {}
        recorded = swing.get("into") in ("this-room", "other-side") and swing.get("hinge") in ("left", "right")
        if not recorded:
            out.append(Finding("SKIP", "DOOR-01", f"The swing of {name} isn't recorded (which way it opens, which side "
                               f"it's hinged), so its arc can't be checked.", [o["id"]], {"missing": "swing"}, rule["source"]))
        geo = ctx.opening_geometry(o)
        if geo is None:
            continue
        height = num(o.get("height")) or DEFAULT_DOOR_HEIGHT_IN

        def in_the_way(c: Ctx, it: dict) -> bool:
            z0, z1 = z_range(it)
            return c.shapes.get(it["id"]) is not None and z0 < height and (z1 is None or z1 > 0)
        # a fixture standing in the doorway blocks the door whichever way it opens (two things in one space), so it is
        # judged first, as a static conflict, and isn't arc-checked as well. It needs no swing, so it runs without one.
        near, far, u, n = geo
        strip = ctx.value("DOOR-01", "doorway_strip_in")
        threshold = Polygon([near, far, (far[0] + n[0] * strip, far[1] + n[1] * strip), (near[0] + n[0] * strip, near[1] + n[1] * strip)])
        span = Polygon([near, far, (far[0] + n[0] * 120, far[1] + n[1] * 120), (near[0] + n[0] * 120, near[1] + n[1] * 120)])
        in_doorway: set[str] = set()
        for it, shape, ids in ctx.units([i for i in ctx.fixtures if in_the_way(ctx, i)]):
            sev = ctx.conflict_severity([o, it], overlap(threshold, shape), "static", "DOOR-01")
            if not sev:
                continue
            in_doorway.update(ids)
            inside = shape.intersection(span)
            reach = max(dot((x - near[0], y - near[1]), n) for x, y in coords_of(inside)) if not inside.is_empty else 0.0
            values = rounded({"reach_in": reach, "radius_in": num(o["width"])})
            if sev == "ERROR":
                out.append(Finding(sev, "DOOR-01", f"{up(name)} is blocked by {ctx.nice(it)} standing in the doorway, "
                                   f"{fmt(reach)} into it.", [o["id"], *ids], values, rule["source"]))
            else:
                out.append(Finding(sev, "DOOR-01", f"In the model, {ctx.nice(it)} stands in the doorway of {name}, "
                                   f"{fmt(reach)} into it; {ctx.off_note([o, it])}.", [o["id"], *ids], values, rule["source"]))
        if not recorded:
            continue
        region = ctx.swing_region(o)
        if region is None:
            continue
        # whose floor the arc sweeps: this room's, the room on the other side (when it's in the model), or outdoors
        host: Ctx | None = ctx
        if swing["into"] == "other-side":
            to = o.get("to")
            host = None if not to or to == "exterior" else ctx.other_room(o)
            if to and to != "exterior" and host is None:
                out.append(Finding("SKIP", "DOOR-01", f"{up(name)} swings into {to.replace('-', ' ')}, which isn't in the "
                                   f"model, so its arc can't be checked.", [o["id"]], {"missing": "room"}, rule["source"]))
        if host is not None:
            where = "" if host is ctx else f" in the {host.room.get('name', host.id).lower()}"
            cands = [i for i in host.fixtures + host.objects
                     if not (host is ctx and i["id"] in in_doorway) and in_the_way(host, i)]
            for it, shape, ids in host.units(cands):
                depth = overlap(region, shape)
                cs = [ctx, host]
                sev = ctx.conflict_severity([o, it], depth, "in_use", "DOOR-01", cs)
                values = rounded({"overlap_in": depth, "radius_in": num(o["width"]), "as_built_margin_in": margin})
                if sev == "ERROR":
                    out.append(Finding(sev, "DOOR-01", f"The arc of {name} is blocked by {host.nice(it)}{where}: "
                                       f"overlap about {fmt(depth)}.", [o["id"], *ids], values, rule["source"]))
                elif sev:
                    out.append(Finding(sev, "DOOR-01", f"The arc of {name} just reaches {host.nice(it)}{where} "
                                       f"({fmt(depth)}, within the {fmt(margin)} the model could be off by); "
                                       f"{ctx.off_note([o, it], cs)}.", [o["id"], *ids], values, rule["source"]))
    return out


# --------------------------------------------------------------------------- GEOM-01

def check_geometry(ctx: Ctx) -> list[Finding]:
    """No overlaps and nothing outside the outline: static conflicts (two things in one space). Between as-built
    items that is a data problem (INFO: the model is off); it is an ERROR when either item is planned."""
    rule = ctx.rule("GEOM-01")
    out: list[Finding] = []
    items = [it for it in ctx.fixtures + ctx.objects if ctx.shapes.get(it["id"]) is not None]
    for it in items:
        outside = max((Point(p).distance(ctx.poly) for p in coords_of(ctx.shapes[it["id"]])), default=0.0)
        sev = ctx.conflict_severity([it], outside, "static", "GEOM-01")
        if not sev:
            continue
        name = ctx.nice(it, short=True)
        if sev == "ERROR":
            detail = f"{up(name)} sticks out of the room outline by {fmt(outside)}."
        else:
            detail = f"In the model, {name} sticks out of the room outline by {fmt(outside)}; {ctx.off_note([it])}."
        out.append(Finding(sev, "GEOM-01", detail, [it["id"]], rounded({"outside_in": outside, "planned": ctx.planned(it)}),
                           rule["source"]))
    seen_clusters: set[str] = set()
    seen_pairs: set[frozenset] = set()
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            if not z_overlap(a, b) or nested(ctx, a, b):
                continue
            seat = lambda x: x in ctx.objects and x["kind"] in SEATING
            tucks = lambda x, y: seat(x) and (y in ctx.fixtures and y["kind"] in ("island", "peninsula", "counter", "base-cabinet")
                                              or y in ctx.objects and y["kind"] in SEAT_SURFACE_KINDS)
            if tucks(a, b) or tucks(b, a):
                continue                       # a stool or chair pulled in under a counter or table
            depth = overlap(ctx.shapes[a["id"]], ctx.shapes[b["id"]])
            sev = ctx.conflict_severity([a, b], depth, "static", "GEOM-01")
            if sev is None:
                continue
            na, nb = ctx.nice(a, short=True), ctx.nice(b, short=True)
            members = ctx.namer.clusters.get(a["id"], [])
            if b["id"] not in members:
                # one line per pair of clusters: two boxes for one unit that both overlap the fireplace are one overlap
                pair = frozenset((ctx.namer.clusters.get(a["id"], [a["id"]])[0], ctx.namer.clusters.get(b["id"], [b["id"]])[0]))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
            if b["id"] in members:
                # the same spot: a scanner counting one unit twice, said once per cluster
                if members[0] in seen_clusters:
                    continue
                seen_clusters.add(members[0])
                count = f"{number_word(len(members))} {plural(kind_word(a['kind']))}"
                where = ctx.namer.cluster_where[a["id"]]
                times = "twice" if len(members) == 2 else f"{number_word(len(members))} times"
                who = "The scan" if all(ctx.src_of(ctx.items[m]) == "scan" for m in members) else "The model"
                detail = (f"{who} shows {count} on top of each other {where}; it probably counted one unit {times}; "
                          f"check whether one unit stands there.") if sev != "ERROR" else \
                    f"{up(count)} overlap {where}."
            elif sev == "ERROR":
                detail = f"{up(na)} overlaps {nb} by {fmt(depth)}."
            else:
                detail = f"In the model, {na} and {nb} overlap by {fmt(depth)}; {ctx.off_note([a, b])}."
            out.append(Finding(sev, "GEOM-01", detail, [a["id"], b["id"]],
                               rounded({"overlap_in": depth, "planned": ctx.planned(a) or ctx.planned(b)}), rule["source"]))
    return out


# --------------------------------------------------------------------------- CIRC-01

def once_each_hint(text: str) -> str:
    """A wall hint in brackets, such as (next to the wall behind the sink), is given once per finding at most."""
    seen: set[str] = set()

    def keep(m: re.Match) -> str:
        if m.group(0) in seen:
            return ""
        seen.add(m.group(0))
        return m.group(0)
    return re.sub(r" [(](?:next to |behind |the )[^()]*[)]", keep, text)


def half(v: float) -> str:
    """A width or threshold as shown to the owner: to the nearest half inch."""
    return fmt(round(v * 2) / 2)


def check_circulation(ctx: Ctx) -> list[Finding]:
    """CIRC-01: for each pair of doorways, the widest route between them, found by eroding the free floor and seeding
    each route in the strip outside its doorway (so a fixture that narrows a doorway from one side counts once). The
    strips are clipped so they never re-enter the room or cross another room's outline. A route as wide as its
    narrower doorway (less the scan tolerance) is fine: a narrow door is KIT-04's business. When a route is narrower,
    the finding is the pinch point, once, named by what pinches it; every route through the same pinch (within
    `pinch_group_in`) is in that one finding, graded against the strictest route's expectation. Severity is graded
    on the unrounded width; only what is shown is rounded (to 0.5 in). Width-based, so it has no as-built policy."""
    rule = ctx.rule("CIRC-01")
    ways = []
    for o in ctx.openings:
        geo = ctx.opening_geometry(o)
        if o["kind"] in ("door", "passage") and geo is not None:
            ways.append((o, geo))
    if len(ways) < 2:
        return []
    limit = rule.get("ignore_above_in", ctx.value("GEOM-01", "low_z_in"))
    blockers = [(it, ctx.shapes[it["id"]]) for it in ctx.fixtures + ctx.objects
                if ctx.shapes.get(it["id"]) is not None and z_range(it)[0] < limit]
    obstacles = unary_union([sh for _, sh in blockers])
    mouth_in, seed_in, group_in = (ctx.value("CIRC-01", k) for k in ("mouth_in", "seed_in", "pinch_group_in"))
    strips = []
    for o, (near, far, u, n) in ways:
        strip = Polygon([near, far, (far[0] - n[0] * mouth_in, far[1] - n[1] * mouth_in),
                         (near[0] - n[0] * mouth_in, near[1] - n[1] * mouth_in)])
        # outside only: not back in this room, and not through another room (the one the door leads to is fine)
        others = [Polygon(r["polygon"]) for rid, r in ctx.rooms.items() if rid != ctx.id and rid != o.get("to")]
        strips.append(strip.difference(unary_union([ctx.poly] + others)))
    mouths = []
    for k, (o, (near, far, u, n)) in enumerate(ways):
        width = math.dist(near, far)
        mid = ((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        # two strips that overlap outside the room (a notch, a corner) must not join up into a route of their own
        clipped = strips[k].difference(unary_union([x for j, x in enumerate(strips) if j != k] or [Polygon()]))
        seed = Point(mid[0] - n[0] * seed_in, mid[1] - n[1] * seed_in)
        if clipped.is_empty:
            clipped = strips[k] if not strips[k].is_empty else Polygon([near, far, (far[0] - n[0], far[1] - n[1]), (near[0] - n[0], near[1] - n[1])])
        if not clipped.buffer(0.01).covers(seed):
            seed = nearest_points(clipped, seed)[0]
        mouths.append((clipped, seed, width))
    free = unary_union([ctx.poly] + [m[0] for m in mouths]).difference(obstacles)

    def part_at(w: float, point: Point):
        eroded = free.buffer(-(w / 2))
        parts = [g for g in (list(eroded.geoms) if hasattr(eroded, "geoms") else [eroded]) if not g.is_empty]
        return next((g for g in parts if g.buffer(0.01).covers(point)), None)

    def connected(a: int, b: int, w: float) -> bool:
        part = part_at(w, mouths[a][1])
        return part is not None and part.buffer(0.01).covers(mouths[b][1])

    sources: list[tuple[str, str, Any, Any]] = [("item", it["id"], it, sh)
                                                for it, sh, _ in ctx.units([b[0] for b in blockers])]     # a cluster is one obstacle
    sources += [("wall", wid, w, LineString([w["from"], w["to"]])) for wid, w in ctx.walls.items()]
    tol = ctx.tol
    clusters: list[dict] = []
    for i in range(len(ways)):
        for j in range(i + 1, len(ways)):
            cap = min(mouths[i][2], mouths[j][2])           # no route is wider than its narrower doorway
            capper = ways[i][0] if mouths[i][2] <= mouths[j][2] else ways[j][0]
            eff = {k: max(min(rule[k], cap - tol), 0.5) for k in ("min_in", "ideal_in")}
            if connected(i, j, eff["ideal_in"] - 0.25):      # (a quarter inch of search resolution)
                continue
            if not connected(i, j, 0.5):
                width = 0.0
            else:
                lo, hi = 0.5, eff["ideal_in"]
                for _ in range(12):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if connected(i, j, mid) else (lo, mid)
                width = lo
            # where it pinches: where the two sides fall apart one notch wider than the route can be
            w_fail = max(width + 0.3, 0.5)
            pa, pb = part_at(w_fail, mouths[i][1]), part_at(w_fail, mouths[j][1])
            if pa is not None and pb is not None and not pa.equals(pb):
                p, q = nearest_points(pa, pb)
                pinch = Point((p.x + q.x) / 2, (p.y + q.y) / 2)
            else:
                pinch = Point((mouths[i][1].x + mouths[j][1].x) / 2, (mouths[i][1].y + mouths[j][1].y) / 2)
            cluster = next((c for c in clusters if c["pinch"].distance(pinch) < group_in), None)
            if cluster is None:
                cluster = {"pinch": pinch, "width": width, "eff": eff, "pairs": [], "doors": {}, "capper": capper,
                           "strict": (ways[i][0]["id"], ways[j][0]["id"])}
                clusters.append(cluster)
            cluster["pairs"].append((ways[i][0]["id"], ways[j][0]["id"]))
            cluster["doors"].update({ways[i][0]["id"]: ways[i][0], ways[j][0]["id"]: ways[j][0]})
            if width < cluster["width"] or width == 0.0:
                cluster.update(pinch=pinch, width=width)
            if (eff["ideal_in"], eff["min_in"]) > (cluster["eff"]["ideal_in"], cluster["eff"]["min_in"]):
                cluster.update(eff=eff, capper=capper, strict=(ways[i][0]["id"], ways[j][0]["id"]))   # the strictest route sets the expectation

    out: list[Finding] = []
    for c in clusters:
        raw, eff = c["width"], c["eff"]
        severity = "ERROR" if raw < eff["min_in"] - SEARCH_SLACK_IN else "WARN"      # a true 24.0 is found as 23.99
        key = "min_in" if severity == "ERROR" else "ideal_in"
        shown, line = half(raw), half(eff[key])
        if round(raw * 2) / 2 >= round(eff[key] * 2) / 2:
            shown = fmt(round(raw * 10) / 10)               # don't print a width that looks like it passes
        near = sorted(sources, key=lambda src: src[3].distance(c["pinch"]))[:2]
        names = [ctx.nice(src[2]) if src[0] == "item" else ctx.wall_ref(src[1]) for src in near]
        between = " and ".join(names)
        pairs = c["pairs"]
        common = set.intersection(*(set(p) for p in pairs))
        door = lambda oid: ctx.opening_name(c["doors"][oid])
        sa, sb = c["strict"]
        capped = eff[key] < rule[key] - 1e-9
        kind_word_ = "minimum" if severity == "ERROR" else "ideal"
        if raw <= 0:
            lead = f"Between {between} there's no way through"
        elif severity == "ERROR":
            lead = f"Between {between} only {shown} gets through"
        else:
            lead = f"Between {between} there's {shown} to walk through"
        if raw > 0:
            if capped:
                lead += (f", less than the {line} the doors on the route from {door(sa)} to {door(sb)} allow "
                         f"({half(rule[key])} is {'the minimum' if severity == 'ERROR' else 'ideal'})")
                widths = [num(c["doors"][d].get("width")) or 0 for d in (sa, sb)]
                if abs(widths[0] - widths[1]) > 1e-6:       # only when the two doors differ is one of them the narrower
                    lead += f"; the narrower door is {ctx.opening_name(c['capper'])}"
            else:
                lead += f", below the {line} {kind_word_}"
        from_ = f" from {door(sorted(common)[0])}" if common else ""
        others = len(pairs) - 1
        if capped and raw > 0:
            tail = ("" if not others else
                    f" {others} other route{'s' if others > 1 else ''}{from_} pass{'' if others > 1 else 'es'} here too.")
        elif len(pairs) == 1:
            tail = f" The route between {door(pairs[0][0])} and {door(pairs[0][1])} passes here."
        elif common and len(pairs) == len(ways) - 1:
            tail = f" Every route from {door(sorted(common)[0])} passes here."
        else:
            tail = f" {len(pairs)} routes{from_} pass here."
        detail = lead + "." + tail
        values = {"clear_in": raw, "min_in": eff["min_in"], "ideal_in": eff["ideal_in"],
                  "doorways": sorted(c["doors"]), "routes": [list(p) for p in pairs]}
        entities = sorted(c["doors"]) + [src[1] for src in near if src[0] == "item"]
        out.append(Finding(severity, "CIRC-01", detail, entities, rounded(values), value_source(rule, key)))
    return out


# --------------------------------------------------------------------------- WIN-01

def check_windows(ctx: Ctx) -> list[Finding]:
    rule = ctx.rule("WIN-01")
    out: list[Finding] = []
    for o in ctx.openings:
        if o["kind"] != "window":
            continue
        name = ctx.opening_name(o)
        if o.get("operable") is False:
            continue
        sill, head = num(o.get("sill")), num(o.get("head"))
        if o.get("operable") is None or sill is None or head is None:
            missing = "whether it opens" if o.get("operable") is None else "its sill and head heights"
            out.append(Finding("SKIP", "WIN-01", f"{name[0].upper() + name[1:]}: {missing} isn't recorded, so access to it "
                               f"can't be checked.", [o["id"]], {"missing": "operable" if o.get("operable") is None else "sill/head"},
                               rule["source"]))
            continue
        geo = ctx.opening_geometry(o)
        if geo is None:
            continue
        near, far, u, n = geo
        wall = ctx.walls[o["wall"]]
        w0 = wall["from"]
        s0, s1 = dot((near[0] - w0[0], near[1] - w0[1]), u), dot((far[0] - w0[0], far[1] - w0[1]), u)
        need = min(s1 - s0, rule.get("approach_width_in", 24))
        covers: list[tuple[float, dict]] = []
        high: list[tuple[float, float, float, dict]] = []      # (from, to along the wall, near face distance, item)
        reach: tuple[float, dict] | None = None
        unknown: list[dict] = []
        for it in ctx.fixtures + ctx.objects:
            shape = ctx.shapes.get(it["id"])
            if shape is None:
                continue
            pts = [(dot((p[0] - w0[0], p[1] - w0[1]), u), dot((p[0] - w0[0], p[1] - w0[1]), n)) for p in coords_of(shape)]
            a, b = max(min(p[0] for p in pts), s0), min(max(p[0] for p in pts), s1)
            d_near, d_far = max(min(p[1] for p in pts), 0.0), max(p[1] for p in pts)
            if b - a < 1.0 or d_near > rule["ideal_in"] + rule.get("reach_over_max_in", 27):
                continue
            z0, z1 = z_range(it)
            if z0 >= head:
                continue
            if z1 is None:
                unknown.append(it)
                continue
            vertical = min(z1, head) - max(z0, sill)           # how far up the glass it reaches
            if vertical > ctx.noise and d_near <= rule.get("flush_in", 2.0):
                covers.append((b - a, vertical, it))            # flush against the wall, in the glass
            elif ctx.conflict_severity([o, it], vertical, "in_use", "WIN-01") == "ERROR":
                high.append((a, b, d_near, it))        # tall enough to matter (an as-built item within the margin isn't)
            elif b - a >= min(need, ctx.value("WIN-01", "reach_over_width_in")) and (reach is None or d_far > reach[0]):
                reach = (d_far, it)
        for it in unknown:
            out.append(Finding("SKIP", "WIN-01", f"The height of {ctx.nice(it)} isn't recorded, so whether it blocks "
                               f"{name} can't be checked.", [o["id"], it["id"]], {"missing": "height"}, rule["source"]))
        margin = ctx.value("WIN-01", "as_built_margin_in")
        for across, up_by, it in covers:
            sev = ctx.conflict_severity([o, it], min(across, up_by), "in_use", "WIN-01")     # both ways, so a sill or edge off by an inch or two is only INFO
            if sev == "ERROR":
                detail = (f"{up(ctx.nice(it))} covers {name}: {fmt(across)} across and {fmt(up_by)} up the glass, flush "
                          f"against the wall, so that part of the window can't be opened or reached.")
            elif sev:
                detail = (f"{up(ctx.nice(it))} seems to cover {name} by {fmt(across)} across and {fmt(up_by)} up, within "
                          f"the {fmt(margin)} the model could be off by; {ctx.off_note([o, it])}.")
            else:
                continue
            out.append(Finding(sev, "WIN-01", detail, [o["id"], it["id"]],
                               rounded({"covered_across_in": across, "covered_up_in": up_by, "sill_in": sill, "head_in": head,
                                        "as_built_margin_in": margin}), rule["source"]))
        high.sort(key=lambda h: h[2])
        clear: float | None = None
        for k in range(len(high)):
            blocked = sorted((h[0], h[1]) for h in high[:k + 1] if h[2] <= high[k][2])
            stretch, cursor = 0.0, s0
            for a, b in blocked + [(s1, s1)]:
                stretch, cursor = max(stretch, a - cursor), max(cursor, b)
            if stretch < need - 0.01:
                clear = high[k][2]
                break
        if clear is not None:
            blocker = next(h[3] for h in high if h[2] == clear)
            severity, key = grade(rule, clear)
            severity = "WARN" if severity else None      # too little room to approach is a WARN; only a cover is an ERROR
            if severity:
                detail = (f"Access to {name}: only {fmt(clear)} between {ctx.wall_ref(o['wall'])} and {ctx.nice(blocker)}, "
                          f"below the {fmt(rule[key])} {'minimum' if clear < rule['min_in'] else 'ideal'} needed to "
                          f"approach it.")
                conf = lowest(conf_of(o.get("sill"), o.get("prov"), ctx.room["prov"]), ctx.conf(blocker))
                values = {"clear_in": clear, "min_in": rule.get("min_in"), "ideal_in": rule.get("ideal_in"), "confidence": conf}
                note = tolerance_note(rule, clear, conf, ctx.tol)
                if note:
                    detail += " " + note[0]
                    values["near_line_in"] = note[1]["near_line_in"]
                out.append(Finding(severity, "WIN-01", detail, [o["id"], blocker["id"]], rounded(values), value_source(rule, key)))
        elif reach is not None and reach[0] > rule.get("reach_over_max_in", 27):
            limit = rule.get("reach_over_max_in", 27)
            conf = lowest(ctx.conf(reach[1]), conf_of(o.get("sill"), o.get("prov"), ctx.room["prov"]))
            detail = (f"Access to {name}: it is behind {ctx.nice(reach[1])}, {fmt(reach[0])} deep, more than the "
                      f"{fmt(limit)} a person can comfortably reach over.")
            values = {"reach_in": reach[0], "reach_over_max_in": limit, "confidence": conf}
            probe = {"ideal_in": limit}
            note = tolerance_note(probe, reach[0], conf, ctx.tol)
            if note:
                detail += " " + note[0]
                values["near_line_in"] = note[1]["near_line_in"]
            out.append(Finding("WARN", "WIN-01", detail, [o["id"], reach[1]["id"]], rounded(values),
                               value_source(rule, "reach_over_max_in")))
    return out


# --------------------------------------------------------------------------- KIT-05 to KIT-08, KIT-14, KIT-15

LANDING_RULE = {"sink": "KIT-07", "range": "KIT-06", "cooktop": "KIT-06", "refrigerator": "KIT-05",
                "wall-oven": "KIT-14", "microwave": "KIT-15"}
LATCH_SIDE = {"side-hinged-left": "right", "side-hinged-right": "left"}    # as you face the appliance
EITHER_SIDE = ("french", "drawer")        # a fridge with one of these doors can be reached from either side
NO_SIDE = ("drawer", "drop-down")         # a microwave with one of these has no handle side: counter above, below or beside it on either side counts
LEN_EPS = 1e-6                            # float noise when comparing inches with a line (a pure tolerance, not policy)


@dataclass
class Landing:
    """One item's landing-area result: pass, warn or skip, the sides measured and what it needs on each side (0 when
    the item is satisfied without that side), kept so two items that share a stretch can be combined. `assume` lists the
    needs under each reading of an unrecorded handle side (one entry when the handle side is known)."""
    item: dict
    rule: dict
    status: str
    sides: dict
    need: dict = field(default_factory=dict)
    findings: list = field(default_factory=list)
    assume: list = field(default_factory=list)


def runs_of(ctx: Ctx) -> counters.Runs:
    """The room's counter runs, built once (shared by KIT-05 to KIT-08, KIT-14 and KIT-15)."""
    if not hasattr(ctx, "_runs"):
        keys = ("landing_min_depth_in", "landing_height_min_in", "landing_height_max_in", "join_gap_in", "attach_in",
                "corner_in", "set_in_fraction", "straight_joint_deg", "undercounter_drop_in", "height_slack_in")
        values = {k: ctx.value("KIT-07", k) for k in keys}
        values.update({"nested_fraction": ctx.value("GEOM-01", "nested_fraction"), "noise": ctx.noise,
                       "facing_cutoff_deg": ctx.value("KIT-01", "facing_cutoff_deg"),
                       "min_facing_overlap_in": ctx.value("KIT-01", "min_facing_overlap_in")})
        ctx._runs = counters.Runs(ctx.fixtures, ctx.shapes, ctx.walls, ctx.poly, values)
    return ctx._runs


def where(side: counters.Side) -> str:
    return f"on its {side.name}" if side.name in ("left", "right") else f"at its {side.name}"


def side_word(side: counters.Side) -> str:
    return f"{side.name} side" if side.name in ("left", "right") else side.name


def phrase(side: counters.Side, lead: bool) -> str:
    """'10 in of counter on its right' (lead) or '30 in on its left'; round a corner when the frontage went."""
    around = " (counting round the corner)" if side.corner else ""
    if side.length < 0.005:
        body = "no counter" if lead else "none"
    else:
        body = f"{fmt(side.length)} of counter" if lead else fmt(side.length)
    return f"{body} {where(side)}{around}"


def counter_text(side: counters.Side) -> str:
    """'no counter' or '30 in of counter' (round the corner: said so)."""
    around = " (counting round the corner)" if side.corner else ""
    return ("no counter" if side.length < 0.005 else f"{fmt(side.length)} of counter") + around


def used_pieces(*sides: counters.Side) -> list[str]:
    return list(dict.fromkeys(i for s in sides for i in s.pieces))


def side_values(sides: dict) -> dict[str, float]:
    return {f"{s.name.replace(' ', '_')}_in": s.length for s in sides.values()}


def failed(m: tuple) -> bool:
    mode = m[2] if len(m) > 2 else False
    if mode == "fired":
        return True
    return m[0] > m[1] + LEN_EPS if mode else m[0] < m[1] - LEN_EPS


def landing_warn(ctx: Ctx, rule: dict, item: dict, detail: str, ids: list[str], values: dict,
                 measures: list[tuple], every: bool = False, conf: str | None = None, tape: str | None = None,
                 conf_ids: list[str] | None = None) -> Finding:
    """A WARN (a landing area, and KIT-09 to KIT-12 which share it). The confidence is the lowest of the item and the pieces
    used (or `conf`, when the measured value has a confidence of its own). The tape note goes only to a measure that fails
    its line and is within the tolerance of it, nothing taped; a measure is (value, line), failing below the line,
    (value, line, True) for an upper limit, failing above it, or (value, line, "fired") when the caller has already found it
    failing (a tall unit's height, which is at or above its line). With `every` (a rule that needs two measures) the note goes
    only when every failing measure is that close. `tape` is a note of the caller's own (a counter left out for a height
    within the scan tolerance of the cutoff), added when nothing is taped and the confidence, with that of `conf_ids`, isn't H."""
    conf = conf or lowest(ctx.conf(item), *(ctx.conf(ctx.items[i]) for i in ids if i in ctx.items))
    tape_conf = lowest(conf, *(ctx.conf(ctx.items[i]) for i in conf_ids or [] if i in ctx.items))
    notes = []
    failing = [(m[0], m[1]) for m in measures if failed(m)]
    for value, line in failing:
        note = tolerance_note({"ideal_in": line}, value, conf, ctx.tol)
        notes.append((abs(value - line), note) if note else None)
    chosen = [n for n in notes if n]
    best = min(chosen, key=lambda t: t[0]) if chosen and (not every or len(chosen) == len(failing)) else None
    values = {**values, "confidence": conf}
    if best:
        detail += " " + best[1][0]
        values["near_line_in"] = best[1][1]["near_line_in"]
    if tape and tape_conf != "H":
        detail += " " + tape
    entities = [item["id"], *sorted(i for i in set(ids) if i != item["id"])]     # the same whichever way a wall is drawn
    return Finding("WARN", rule["id"], detail, entities, rounded(values), rule["source"])


def landing_skip(rule: dict, item: dict, detail: str, missing: str) -> Finding:
    return Finding("SKIP", rule["id"], detail, [item["id"]], {"missing": missing}, rule["source"])


def not_in_run(ctx: Ctx, rule: dict, item: dict) -> Landing:
    return Landing(item, rule, "skip", {}, {}, [landing_skip(
        rule, item, f"{up(ctx.nice(item))} isn't in a run of counter the checker can read, so its landing area can't be judged.", "geometry")])


def door_phrase(door: str | None, sides: dict) -> str:
    """Why the handle side can't be used: not recorded, or recorded but not a side of this run."""
    if door is None:
        return "isn't recorded (its door type)"
    if door in LATCH_SIDE:
        return f"can't be placed on a side of its counter run (its door type is {door})"
    return f"can't be told from its door type ({door})"


def surface_top(item: dict) -> float | None:
    """The top of a cooking surface, or None when it isn't known: a cooktop recorded by its thickness only (no mount
    height, under 20 in tall) says nothing about where its surface is."""
    z0, top = z_range(item)
    if item["kind"] == "cooktop" and num(item.get("mount_height")) is None and (top is None or top < 20):
        return None
    return top


def level_of(ctx: Ctx, item: dict, rule: dict) -> tuple[float, float, float] | None:
    """KIT-06: only counter at the cooking surface's own height is its landing area. The recorded top of a range or cooktop
    is an upper bound (backguards, scan noise): a counter more than same_level_in above it is out, and one below it by more
    than same_level_in plus the scan tolerance. A range's box top says nothing about where its cooking surface is beyond
    being an upper bound, so for a range counter below it is never out. Unknown or odd tops (a surface that isn't at counter height) aren't
    filtered."""
    if rule["id"] != "KIT-06":
        return None
    top = surface_top(item)
    if top is None or not (ctx.value("KIT-07", "landing_height_min_in") <= top <= ctx.value("KIT-07", "landing_height_max_in")):
        return None
    same = ctx.value("KIT-06", "same_level_in")
    return top, same, (math.inf if item["kind"] == "range" else same + ctx.tol)


def behind_finding(ctx: Ctx, runs: counters.Runs, item: dict, rule: dict) -> Finding | None:
    """KIT-06: a cooking surface in an island or peninsula needs island_behind_in of countertop behind it when the
    island top is within same_level_in of the cooking surface's top."""
    res = runs.behind(item, appliance_front(ctx, item))
    if res is None:
        return None
    behind, host = res
    need = ctx.value("KIT-06", "island_behind_in")
    top = surface_top(item)
    if host.top is not None and top is not None and abs(host.top - top) > ctx.value("KIT-06", "same_level_in"):
        return None
    if behind >= need - LEN_EPS:
        return None
    detail = (f"{up(ctx.nice(item))} has {fmt(max(behind, 0.0))} of countertop behind it in {ctx.nice(host.item)}; a cooking "
              f"surface in an island or peninsula needs {fmt(need)} behind it.")
    return landing_warn(ctx, rule, item, detail, [host.id], {"behind_in": max(behind, 0.0), "needs_behind_in": need},
                        [(behind, need)])


def landing_two_sided(ctx: Ctx, runs: counters.Runs, item: dict, rule: dict, what: str) -> Landing:
    """KIT-06 and KIT-07: the longer side has the larger value and the shorter the smaller."""
    one, other = ctx.value(rule["id"], "landing_one_side_in"), ctx.value(rule["id"], "landing_other_side_in")
    big, small = max(one, other), min(one, other)
    sides = runs.sides(item, level_of(ctx, item, rule))
    if sides is None:
        return not_in_run(ctx, rule, item)
    short, long = sorted(sides.values(), key=lambda s: (s.length, s.name))
    ok = long.length >= big - LEN_EPS and short.length >= small - LEN_EPS
    need = {s.name: (small if o.length >= big - LEN_EPS else big) for s, o in ((short, long), (long, short))}
    ev = Landing(item, rule, "pass" if ok else "warn", sides, need, assume=[need])
    if not ok:
        dropped, close = {}, []
        if level_of(ctx, item, rule) is not None:        # a side with counter only at another height says so
            for name, plain in runs.sides(item).items():
                gone = [i for i in plain.pieces if i not in sides[name].pieces and runs.pieces[i].kind not in counters.BODY_ONLY
                        and runs.pieces[i].top is not None]
                if sides[name].length < 0.005 and gone:        # the first piece left out that has a countertop of its own
                    top = runs.pieces[gone[0]].top
                    dropped[name] = top
                    surf, same = surface_top(item), ctx.value("KIT-06", "same_level_in")
                    past = top - surf - same if top > surf else (surf - same - ctx.tol) - top      # how far beyond the cutoff
                    if past < ctx.tol - LEN_EPS:
                        close.append((top, gone[0]))

        def ph(side: counters.Side, lead: bool) -> str:
            if side.name in dropped:
                return (f"no counter at its height {where(side)} (the {fmt(dropped[side.name])} high counter there isn't at "
                        f"the cooking surface's height)")
            return phrase(side, lead)
        detail = (f"{up(ctx.nice(item))} has {ph(short, True)} and {ph(long, False)}; {what} needs {fmt(one)} on "
                  f"one side and {fmt(other)} on the other.")
        measures = [(long.length, big), (short.length, small)]
        ev.findings.append(landing_warn(ctx, rule, item, detail, used_pieces(short, long),
                                        {**side_values(sides), "needs_one_side_in": one, "needs_other_side_in": other},
                                        measures, every=True, conf_ids=[i for _, i in close],
                                        tape=(f"The {fmt(min(close)[0])} high counter is within {fmt(ctx.tol)} of the cooking surface's "
                                              f"height cutoff and the heights aren't taped, so a tape check of both would settle it."
                                              if close else None)))
    if rule["id"] == "KIT-06":
        behind = behind_finding(ctx, runs, item, rule)
        if behind:
            ev.status = "warn"
            ev.findings.append(behind)
    return ev


def best_across(ctx: Ctx, runs: counters.Runs, item: dict, rule: dict, minimum: float):
    """(an across surface with at least `minimum` of frontage or None, the longest frontage found, front known)."""
    edge = appliance_front(ctx, item)
    if edge is None:
        return None, 0.0, False
    found = runs.across(item, edge, ctx.value(rule["id"], "across_max_distance_in"))
    longest = max((a.length for a in found), default=0.0)
    return next((a for a in found if a.length >= minimum - LEN_EPS), None), longest, True


def undecided(ctx: Ctx, rule: dict, item: dict, sides: dict, line: float, door: str | None) -> Finding:
    good = [s for s in sides.values() if s.length >= line - LEN_EPS]
    return landing_skip(rule, item, f"Which side of {ctx.nice(item)} the handle is on {door_phrase(door, sides)}, and only "
                        f"its {side_word(good[0])} has {fmt(line)} of counter, so its landing area can't be judged.", "door.type")


def no_front(ctx: Ctx, rule: dict, item: dict, sides: dict, need: dict) -> Landing:
    return Landing(item, rule, "skip", sides, need, [landing_skip(
        rule, item, f"Which way {ctx.nice(item)} faces isn't recorded (a scan can't tell front from back), so counter across "
        f"from it can't be judged and its landing area can't be settled.", "rotation")])


def fridge_status(mode: str, latch: str | None, lengths: dict, line: float, elsewhere: bool) -> tuple[str, dict]:
    """(status, need per side) of a fridge whose latch side is known (mode latch), or either side will do."""
    zeros = {n: 0.0 for n in lengths}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    if elsewhere:
        return "pass", zeros
    if mode == "latch":
        return ("pass" if latch in good else "warn"), {**zeros, latch: line}
    need = {n: (0.0 if any(v >= line - LEN_EPS for m, v in lengths.items() if m != n) else line) for n in lengths}
    return ("pass" if good else "warn"), need


def landing_fridge(ctx: Ctx, runs: counters.Runs, item: dict, rule: dict) -> Landing:
    """KIT-05: 15 in on the latch side (either side for a french or drawer door, or an undercounter fridge), or 15 in
    across within 48 in, or counter over an undercounter fridge."""
    rid = rule["id"]
    line, across_in, reach = (ctx.value(rid, k) for k in ("landing_latch_side_in", "landing_across_in", "across_max_distance_in"))
    sides = runs.sides(item)
    if sides is None:
        return not_in_run(ctx, rule, item)
    door = (item.get("door") or {}).get("type")
    under = runs.under(item)
    across, longest, front_known = best_across(ctx, runs, item, rule, across_in)
    elsewhere = under.length >= line - LEN_EPS or across is not None
    top = z_range(item)[1]
    low = top is not None and top <= ctx.value("KIT-07", "landing_height_max_in")      # an undercounter fridge: no latch rule
    latch = LATCH_SIDE.get(door)
    mode = "either" if low else "latch" if latch in sides else "either" if door in EITHER_SIDE else "unknown"
    lengths = {s.name: s.length for s in sides.values()}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    if mode == "unknown":
        picks = [fridge_status("latch", n, lengths, line, elsewhere) for n in lengths]
        statuses = {st for st, _ in picks}
        status = "pass" if statuses == {"pass"} else "warn" if statuses == {"warn"} else "mixed"
        need = {n: 0.0 for n in lengths}
        assume = [nd for _, nd in picks]
    else:
        status, need = fridge_status(mode, latch, lengths, line, elsewhere)
        assume = [need]
    if status == "mixed":
        return Landing(item, rule, "skip", sides, need, [undecided(ctx, rule, item, sides, line, door)])
    if status == "warn" and not front_known:
        return no_front(ctx, rule, item, sides, need)
    ev = Landing(item, rule, status, sides, need, assume=assume)
    if status == "warn":
        a, b = sorted(sides.values(), key=lambda s: (s.length, s.name))
        no_across = f"no counter within {fmt(reach)} across has {fmt(across_in)}"
        if mode == "latch":
            ls = sides[latch]
            detail = (f"The latch side of {ctx.nice(item)} (its {side_word(ls)}) has {counter_text(ls)} "
                      f"and {no_across}; a fridge needs {fmt(line)} on its "
                      f"latch side or {fmt(across_in)} of counter within {fmt(reach)} across.")
            measures, ids = [(ls.length, line)], used_pieces(ls)
        elif mode == "either":
            over = f"counter over it, {fmt(line)} on either side, or " if low else f"{fmt(line)} on either side or "
            what = "an undercounter fridge" if low else f"a fridge with a {door} door"
            detail = (f"{up(ctx.nice(item))} has {phrase(a, True)} and {phrase(b, False)}, and {no_across}; {what} needs "
                      f"{over}{fmt(across_in)} of counter within {fmt(reach)} across.")
            measures, ids = [(b.length, line)], used_pieces(a, b)
        else:
            detail = (f"{up(ctx.nice(item))} has {phrase(a, True)} and {phrase(b, False)}, and {no_across}, so whichever side its "
                      f"handle is on it falls short of the {fmt(line)} a fridge needs.")
            measures, ids = [(b.length, line)], used_pieces(a, b)
        if longest > 0:
            measures.append((longest, across_in))
        ev.findings.append(landing_warn(ctx, rule, item, detail, ids,
                                        {**side_values(sides), "door_type": door, "latch_side": latch, "across_in": longest,
                                         "needs_in": line}, measures))
    return ev


def landing_oven(ctx: Ctx, runs: counters.Runs, item: dict, rule: dict) -> Landing:
    """KIT-14 (a wall oven; a range's oven is KIT-06): 15 in next to it on either side, above it, or across."""
    rid = rule["id"]
    line, reach = ctx.value(rid, "landing_in"), ctx.value(rid, "across_max_distance_in")
    sides = runs.sides(item)
    if sides is None:
        return not_in_run(ctx, rule, item)
    under = runs.under(item)
    across, longest, front_known = best_across(ctx, runs, item, rule, line)
    elsewhere = under.length >= line - LEN_EPS or across is not None
    lengths = {s.name: s.length for s in sides.values()}
    side_ok = any(v >= line - LEN_EPS for v in lengths.values())
    need = {n: 0.0 if (elsewhere or any(v >= line - LEN_EPS for m, v in lengths.items() if m != n)) else line for n in lengths}
    status = "pass" if (elsewhere or side_ok) else "warn"
    if status == "warn" and not front_known:
        return no_front(ctx, rule, item, sides, need)
    ev = Landing(item, rule, status, sides, need, assume=[need])
    if status == "warn":
        a, b = sorted(sides.values(), key=lambda s: (s.length, s.name))
        over = "no counter above it" if under.length < 0.005 else f"{fmt(under.length)} of counter above it"
        detail = (f"{up(ctx.nice(item))} has {phrase(a, True)} and {phrase(b, False)}, {over}, and no counter within {fmt(reach)} "
                  f"across has {fmt(line)}; an oven needs {fmt(line)} next to it, above it, or across within {fmt(reach)}.")
        measures = [(b.length, line), (under.length, line), (longest, line)]
        ev.findings.append(landing_warn(ctx, rule, item, detail, used_pieces(a, b),
                                        {**side_values(sides), "above_in": under.length, "across_in": longest, "needs_in": line},
                                        [m for m in measures if m[0] > 0 or m is measures[0]]))
    return ev


def microwave_status(handle: str | None, under_ok: bool, lengths: dict, line: float, mode: str) -> tuple[str, dict]:
    zeros = {n: 0.0 for n in lengths}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    if mode == "latch":
        return ("pass" if (under_ok or handle in good) else "warn"), {**zeros, handle: 0.0 if under_ok else line}
    if mode == "none":                      # a drawer or drop-down door: counter beside it on either side will do
        need = {n: (0.0 if under_ok or any(v >= line - LEN_EPS for m, v in lengths.items() if m != n) else line) for n in lengths}
        return ("pass" if (under_ok or good) else "warn"), need
    return ("pass" if (under_ok or len(good) == len(lengths)) else "warn"), zeros


def landing_microwave(ctx: Ctx, runs: counters.Runs, item: dict, rule: dict) -> Landing:
    """KIT-15: 15 in above or below the microwave, or beside its handle side."""
    line = ctx.value(rule["id"], "landing_in")
    sides = runs.sides(item)
    if sides is None:
        return not_in_run(ctx, rule, item)
    if num(item.get("mount_height")) is None:
        return Landing(item, rule, "skip", sides, {}, [landing_skip(
            rule, item, f"{up(ctx.nice(item))} has no mounting height recorded, so whether counter is above or below it can't be "
            f"judged and its landing area can't be settled.", "mount_height")])
    under = runs.under(item)
    under_ok = under.length >= line - LEN_EPS
    door = (item.get("door") or {}).get("type")
    handle = LATCH_SIDE.get(door)
    lengths = {s.name: s.length for s in sides.values()}
    good = [n for n, v in lengths.items() if v >= line - LEN_EPS]
    mode = "latch" if handle in sides else "none" if door in NO_SIDE else "unknown"
    if mode == "unknown":
        picks = [microwave_status(n, under_ok, lengths, line, "latch") for n in lengths]
        status, need = microwave_status(None, under_ok, lengths, line, "unknown")
        assume = [nd for _, nd in picks]
        if status == "warn" and good:
            return Landing(item, rule, "skip", sides, need, [undecided(ctx, rule, item, sides, line, door)])
    else:
        status, need = microwave_status(handle, under_ok, lengths, line, mode)
        assume = [need]
    ev = Landing(item, rule, status, sides, need, assume=assume)
    if status == "warn":
        a, b = sorted(sides.values(), key=lambda s: (s.length, s.name))
        around = "no counter above or below it" if under.length < 0.005 else f"{fmt(under.length)} of counter above or below it"
        if mode == "latch":
            hs = sides[handle]
            detail = (f"{up(ctx.nice(item))} has {around} and {counter_text(hs)} beside its handle side (its "
                      f"{side_word(hs)}); a microwave needs {fmt(line)} above "
                      f"it, below it, or beside its handle side.")
            measures, ids = [(hs.length, line)], used_pieces(hs)
        elif mode == "none":
            detail = (f"{up(ctx.nice(item))} has {around}, {phrase(a, False)} and {phrase(b, False)}; with a {door} door a "
                      f"microwave needs {fmt(line)} above it, below it, or beside it on either side.")
            measures, ids = [(b.length, line)], used_pieces(a, b)
        else:
            detail = (f"{up(ctx.nice(item))} has {around}, {phrase(a, False)} and {phrase(b, False)}, so whichever side its handle "
                      f"is on it falls short of the {fmt(line)} a microwave needs.")
            measures, ids = [(b.length, line)], used_pieces(a, b)
        if under.length > 0:
            measures.append((under.length, line))
        ev.findings.append(landing_warn(ctx, rule, item, detail, ids + under.pieces,
                                        {**side_values(sides), "above_or_below_in": under.length, "door_type": door,
                                         "needs_in": line}, measures))
    return ev


def shared_stretches(ctx: Ctx, passing: dict, need_of: dict, extra: float) -> dict:
    """The WARNs for stretches that two passing items share, one per stretch: key -> (finding, the items, shared length)."""
    out: dict = {}
    for e in passing.values():
        needs_e = need_of.get(e.item["id"], e.need)
        for side in e.sides.values():
            other = passing.get(side.next_item or "")
            need_x = needs_e.get(side.name, 0.0)
            if other is None or need_x <= 0:
                continue
            back = next((t for t in other.sides.values() if t.next_item == e.item["id"]), None) or next(
                (t for t in other.sides.values() if set(t.pieces) & set(side.pieces)), None)
            needs_o = need_of.get(other.item["id"], other.need)
            if back is None or needs_o.get(back.name, 0.0) <= 0:
                continue
            need_y = needs_o[back.name]
            span = frozenset(side.span) & frozenset(back.span) or frozenset(side.pieces)
            key = (frozenset((e.item["id"], other.item["id"])), span)
            if key in out:
                continue
            required = max(need_x, need_y) + extra
            length = min(side.length, back.length)
            if length >= required - LEN_EPS:
                continue
            first, second = sorted(((e, need_x), (other, need_y)), key=lambda t: (-t[1], t[0].rule["id"], t[0].item["id"]))
            (owner, big), (partner, _) = first, second
            a, b = sorted((e.item, other.item), key=lambda i: (LANDING_RULE[i["kind"]], i["id"]))
            word = PLAIN.get(owner.item["kind"], owner.item["kind"].replace("-", " "))
            detail = (f"The {fmt(length)} of counter between {ctx.nice(a)} and {ctx.nice(b)} is shared by both landing areas; it "
                      f"should be at least {fmt(required)} (the {word}'s {fmt(big)} plus {fmt(extra)}).")
            out[key] = (landing_warn(ctx, owner.rule, owner.item, detail, [partner.item["id"], *side.pieces],
                                     {"shared_in": length, "needs_in": required, "larger_need_in": big, "extra_in": extra,
                                      "other_rule": partner.rule["id"]}, [(length, required)]), (e.item, other.item), length,
                        {e.item["id"]: side.name, other.item["id"]: back.name})
    return out


def combine_landings(ctx: Ctx, evals: list[Landing]) -> list[Finding]:
    """NKBA's combining landing areas: a stretch two items share must be at least the larger of their two needs plus
    shared_extra_in. Only items that pass alone are combined (an item that already WARNs says what it lacks). An item
    whose handle side isn't known is read both ways: a shared stretch that is short on every reading is a WARN, one that
    is short on only some is a SKIP on the door type."""
    extra = ctx.value("KIT-07", "shared_extra_in")
    passing = {e.item["id"]: e for e in evals if e.status == "pass"}
    unsure = [e for e in passing.values() if len(e.assume) > 1]
    picks = list(itertools.product(*(range(len(e.assume)) for e in unsure)))
    readings = [shared_stretches(ctx, passing, {e.item["id"]: e.assume[i] for e, i in zip(unsure, pick)}, extra)
                for pick in picks]
    common = [k for k in readings[0] if all(k in r for r in readings)]
    clear = next((n for n, r in enumerate(readings) if not r), None)       # a reading in which nothing falls short
    if clear is None:                                    # every reading falls short: a WARN, whichever way the door opens
        if common:
            return [readings[0][k][0] for k in common]
        shortfalls, who = [], ", ".join(ctx.nice(e.item) for e in unsure)
        for pick, r in zip(picks, readings):
            hands = []
            for e, i in zip(unsure, pick):
                side = [n for n, v in e.assume[i].items() if v > 0]
                hands.append(f"{ctx.nice(e.item)}'s handle is on its {side_word(e.sides[side[0]])}" if len(side) == 1
                             else f"{ctx.nice(e.item)}'s handle is on the side that needs the counter")
            for finding, pair, length, names in r.values():
                shortfalls.append((" and ".join(hands), finding))
        shortfalls = list({(h, f.detail): (h, f) for h, f in shortfalls}.values())
        base = max((f for _, f in shortfalls), key=lambda f: (f.values.get("larger_need_in", 0.0), f.detail))
        words = " ".join(f"If {h}: {f.detail}" for h, f in shortfalls)
        ids = list(dict.fromkeys(i for _, f in shortfalls for i in f.entities))
        listed = [{"handle": h, "shared_in": round(f.values["shared_in"], 2), "needs_in": round(f.values["needs_in"], 2)}
                  for h, f in shortfalls]
        return [Finding("WARN", base.rule, f"Whichever side the handle of {who} is on (its door type doesn't say), a shared "
                        f"landing area falls short. {words}", ids, {**base.values, "shortfalls": listed}, base.source)]
    out = []
    seen = set()
    for r in readings:
        for key, (_, pair, length, names) in r.items():
            if key in seen:
                continue
            seen.add(key)
            for it in sorted(pair, key=lambda i: i["id"]):
                if passing[it["id"]] in unsure:
                    door = (it.get("door") or {}).get("type")
                    mate = next(p for p in pair if p is not it)
                    sides = passing[it["id"]].sides
                    short = sides[names[it["id"]]]
                    k = unsure.index(passing[it["id"]])
                    ok_need = picks[clear][k]          # the reading that passes: the side its handle is on
                    handled = [n for n, v in passing[it["id"]].assume[ok_need].items() if v > 0]
                    rest = sides.get(handled[0]) if len(handled) == 1 and handled[0] != short.name else None
                    pass_side = f", and it is enough if the handle is on its {side_word(rest)}" if rest else ""
                    out.append(landing_skip(passing[it["id"]].rule, it,
                                            f"Which side of {ctx.nice(it)} the handle is on {door_phrase(door, sides)}; the "
                                            f"{fmt(length)} of counter it shares with {ctx.nice(mate)} falls short if the handle is on "
                                            f"its {side_word(short)}{pass_side}, so the shared landing area can't be judged.", "door.type"))
    return out


def kitchen_items(ctx: Ctx, kind: str | None = None) -> list[dict]:
    return [f for f in ctx.fixtures if (kind is None or f["kind"] == kind) and ctx.shapes.get(f["id"]) is not None
            and ctx.in_kitchen(f)]


def check_landings(ctx: Ctx) -> list[Finding]:
    """KIT-05, KIT-06, KIT-07, KIT-14 and KIT-15, with the combining of shared stretches."""
    runs = runs_of(ctx)
    out: list[Finding] = []
    evals: list[Landing] = []
    items = kitchen_items(ctx)
    if not any(i["kind"] == "sink" for i in items) and ctx.rule("KIT-07"):
        scan = (ctx.room.get("prov") or {}).get("src") == "scan"
        out.append(Finding("SKIP", "KIT-07", "No sink is recorded in the kitchen" + (" (the scan didn't find one)" if scan else "")
                           + ", so the sink landing area (KIT-07), the prep area (KIT-08), the dishwasher's distance to the sink "
                           "(KIT-09) and the work triangle (KIT-10) weren't checked.", [],
                           {"rules": ["KIT-07", "KIT-08", "KIT-09", "KIT-10"]}, ctx.rule("KIT-07")["source"]))
    for it in items:
        rule = ctx.rule(LANDING_RULE.get(it["kind"], ""))
        if rule is None:
            continue
        kind = it["kind"]
        if kind == "sink":
            ev = landing_two_sided(ctx, runs, it, rule, "a sink")
        elif kind in ("range", "cooktop"):
            ev = landing_two_sided(ctx, runs, it, rule, "a cooking surface")
        elif kind == "refrigerator":
            ev = landing_fridge(ctx, runs, it, rule)
        elif kind == "wall-oven":
            ev = landing_oven(ctx, runs, it, rule)
        else:
            ev = landing_microwave(ctx, runs, it, rule)
        evals.append(ev)
        out += ev.findings
    return out + combine_landings(ctx, evals)


def check_prep(ctx: Ctx) -> list[Finding]:
    """KIT-08: next to each sink, 36 in of straight counter (no corner) with every piece in it at least 24 in deep."""
    rule = ctx.rule("KIT-08")
    runs = runs_of(ctx)
    width, depth = ctx.value("KIT-08", "min_width_in"), ctx.value("KIT-08", "min_depth_in")
    out: list[Finding] = []
    for sink in kitchen_items(ctx, "sink"):
        sides = runs.sides(sink)
        if sides is None:
            continue                       # KIT-07 says so
        found = {name: runs.straight(sink, name, width) for name in sides}
        if any(r.length >= width - LEN_EPS and r.min_depth >= depth - LEN_EPS for r in found.values()):
            continue
        name, best = max(found.items(), key=lambda kv: (round(min(kv[1].length, width), 2), kv[1].min_depth, kv[0]))
        who = ctx.nice(sink)
        if best.length < 0.005:
            detail = (f"There's no counter beside {who} to prep on; a prep area is {fmt(width)} wide and {fmt(depth)} deep, "
                      f"continuous, next to a sink.")
        else:
            where_ = f"on its {name}" if name in ("left", "right") else f"at its {name}"
            detail = (f"The best prep area next to {who} is {where_}: {fmt(best.length)} of counter running straight, "
                      f"{fmt(best.min_depth)} deep at its shallowest; a prep area needs {fmt(width)} of it, {fmt(depth)} deep.")
        measures = [(best.length, width)] + ([(best.min_depth, depth)] if best.length > 0 else [])
        out.append(landing_warn(ctx, rule, sink, detail, best.pieces,
                                {"side": name, "length_in": best.length, "depth_in": best.min_depth,
                                 "needs_width_in": width, "needs_depth_in": depth}, measures, every=True))
    return out


# --------------------------------------------------------------------------- KIT-09 to KIT-12

def ftin(v: float) -> str:
    """Inches as feet and whole inches for a sentence: 40 -> '3 ft 4 in', 48 -> '4 ft', 6 -> '6 in'; a length that isn't whole
    is rounded to the nearest inch and says so ('about 9 ft 2 in' for 110.15 in), never fractional inches in the feet form."""
    whole = int(math.floor(v + 0.5))
    feet, inches = divmod(whole, 12)
    text = f"{inches} in" if feet == 0 else f"{feet} ft" + (f" {inches} in" if inches else "")
    return text if abs(v - whole) <= 0.005 else f"about {text}"


def touching_groups(ctx: Ctx, items: list[dict]) -> list[list[dict]]:
    """Items whose footprints touch (within the counter model's join_gap_in) are one thing: an island scanned as several boxes
    is one island. Connected groups, in the order the items come."""
    gap = ctx.value("KIT-07", "join_gap_in")
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in itertools.combinations(range(len(items)), 2):
        if ctx.shapes[items[i]["id"]].distance(ctx.shapes[items[j]["id"]]) <= gap + LEN_EPS:
            parent[find(i)] = find(j)
    groups: dict[int, list[dict]] = {}
    for i, it in enumerate(items):
        groups.setdefault(find(i), []).append(it)
    return list(groups.values())


def union_shape(ctx: Ctx, group: list[dict], real: bool = False):
    """The footprint of a group of touching boxes as one polygon: the gaps between them closed, no vertex left at a joint. The
    boxes are grown by half the join gap (and a hair) so closing agrees with the grouping, which joins boxes within the gap.
    Boxes that touch only at a corner pinch off when the gaps are closed: seating keeps the grown union (never the convex
    hull), and with `real` (a leg's intrusion, which must not count a real edge as inside) the boxes' own union."""
    shapes = [ctx.shapes[i["id"]] for i in group]
    if len(shapes) == 1:
        return shapes[0]
    reach = ctx.value("KIT-07", "join_gap_in") / 2 + LEN_EPS
    grown = unary_union([s.buffer(reach, join_style=2) for s in shapes])
    merged = grown.buffer(-reach, join_style=2).simplify(ctx.noise)
    if isinstance(merged, Polygon):
        return merged
    if real:
        return unary_union(shapes)
    grown = grown.simplify(ctx.noise)
    return grown if isinstance(grown, Polygon) else max(grown.geoms, key=lambda g: g.area)


def check_dishwashers(ctx: Ctx) -> list[Finding]:
    """KIT-09: each dishwasher within max_distance_to_sink_in of the nearest sink (nearest edges, along the frontage on one
    run or one chain through corners, else the plan distance), with min_standing_space_in of standing space between its side
    and anything at a right angle to it. A kitchen with no sink is one SKIP under KIT-07, which also covers the distance."""
    rule = ctx.rule("KIT-09")
    runs = runs_of(ctx)
    sinks = kitchen_items(ctx, "sink")
    out: list[Finding] = []
    for dw in kitchen_items(ctx, "dishwasher"):
        if sinks:
            best = None
            for sink in sinks:
                d = runs.distance(dw, sink)
                d = ctx.shapes[dw["id"]].distance(ctx.shapes[sink["id"]]) if d is None else d
                if best is None or d < best[0]:
                    best = (d, sink)
            d, sink = best
            line = ctx.value("KIT-09", "max_distance_to_sink_in")
            if d > line + LEN_EPS:
                detail = (f"{up(ctx.nice(dw))} is {fmt(d)} from {ctx.nice(sink)} (nearest edges); it should be within {fmt(line)}.")
                out.append(landing_warn(ctx, rule, dw, detail, [sink["id"]], {"distance_in": d, "max_in": line}, [(d, line, True)]))
        out += standing_space(ctx, runs, dw, rule)
    return out


def standing_space(ctx: Ctx, runs: counters.Runs, dw: dict, rule: dict) -> list[Finding]:
    """KIT-09: on each side of a dishwasher along its wall run, the clear stretch from its side edge to the nearest floor-standing
    fixture at a right angle to it: the front line of the return run at an inside corner, or a freestanding fixture or
    peninsula whose face is perpendicular to the dishwasher's front (its footprint reaches into the strip beside the open
    door: from the dishwasher's front line, plus the scan tolerance, out to the door's swing depth, 24 in when unknown). A
    neighbour in the dishwasher's own run, beside it along the wall, is not at a right angle, however much deeper than the
    dishwasher it is: that is decided by where the neighbour stands (the wall it is within attach_in of and runs along
    longest, as the counter bands decide), never by its wall tag. A fixture that spans the dishwasher's own width is across
    from it (a work aisle, KIT-01). Nothing at a right angle on a side is nothing to check."""
    pl = runs.placed(dw)
    if pl is None or pl.run.kind != "wall":
        return []
    run, need = pl.run, ctx.value("KIT-09", "min_standing_space_in")
    swing = num((dw.get("door") or {}).get("swing_depth")) or DEFAULT_SWING_IN
    d0, d1 = pl.front + ctx.tol, pl.front + swing
    if d1 <= d0:
        return []
    band = box(-1e5, d0, 1e5, d1)
    own, todo = {run.key}, [run.key]                  # the dishwasher's own run, and any run joined to it at a straight joint
    while todo:
        key = todo.pop()
        for end in ("low", "high"):
            for j in runs.corners.get((key, end), []):
                if j.straight and j.run.key not in own:
                    own.add(j.run.key)
                    todo.append(j.run.key)
    def in_own_run(f: dict) -> bool:
        """Beside the dishwasher in its own run: placed in one of its runs, or standing along one of their walls. An island or
        peninsula is never in a wall run, however it touches the wall: it stands at a right angle to the dishwasher."""
        if f.get("kind") in ("island", "peninsula"):
            return False
        along, wall, placed = runs.wall_along(f), runs.wall_of(f), runs.placed(f)
        if along is not None and f"wall:{along}" in own:
            return True
        # in a run of the dishwasher's, and standing against that wall (the tag alone doesn't make a piece part of the run)
        return placed is not None and placed.run.key in own and wall is not None and f"wall:{wall}" in own

    found: dict[str, tuple[float, dict]] = {}
    for f in ctx.fixtures:
        shape = ctx.shapes.get(f["id"])
        if f is dw or shape is None or not ctx.blocks_floor(f) or in_own_run(f):
            continue                                   # in the dishwasher's own run (by where it stands): never at a right angle
        local = Polygon([(dot((x - run.origin[0], y - run.origin[1]), run.u), dot((x - run.origin[0], y - run.origin[1]), run.n))
                         for x, y in list(shape.exterior.coords)])
        inter = local.intersection(band)
        if inter.is_empty or inter.area < 1e-6:
            continue
        lo, hi = inter.bounds[0], inter.bounds[2]
        for going, gap in (("high", lo - pl.s1), ("low", pl.s0 - hi)):
            gap = max(gap, 0.0) if gap > -ctx.tol else None          # one that overlaps the dishwasher's span is across, not beside
            if gap is not None and gap < need - LEN_EPS and (going not in found or gap < found[going][0]):
                found[going] = (gap, f)
    out: list[Finding] = []
    for going, (gap, f) in sorted(found.items()):
        corner = ", round the corner" if f["kind"] not in ("island", "peninsula") and runs.wall_of(f) is not None else ""      # (its own run and straight joints were skipped above)
        detail = (f"There's {fmt(gap)} of standing space between {ctx.nice(dw)} and {ctx.nice(f)}{corner}; {fmt(need)} is the "
                  f"guideline.")
        out.append(landing_warn(ctx, rule, dw, detail, [f["id"]],
                                {"side": runs.side_name(run, going), "standing_in": gap, "min_in": need}, [(gap, need)]))
    return out


TRIANGLE_KINDS = (("sink", ("sink",)), ("cooking surface", ("range", "cooktop")), ("refrigerator", ("refrigerator",)))


def center_front(ctx: Ctx, runs: counters.Runs, item: dict) -> tuple[float, float] | None:
    """The middle of an item's front edge: the edge facing away from the wall it stands against (found by where it stands, not by
    its wall tag; a corner fridge gives the same point either way). An item set into an island or peninsula (a sink or cooktop): its centre projected
    onto the nearest long edge of that host. None when a freestanding item has no front (no rotation from the owner)."""
    host = runs.host_of(item)
    if host is not None and host.run is not None:
        run = host.run
        v = (-run.u[1], run.u[0])
        c = counters.rect(ctx.shapes[item["id"]])[0]
        rel = (c[0] - run.origin[0], c[1] - run.origin[1])
        t = run.width / 2 if dot(rel, v) >= 0 else -run.width / 2
        s = dot(rel, run.u)
        return (run.origin[0] + run.u[0] * s + v[0] * t, run.origin[1] + run.u[1] * s + v[1] * t)
    wall = runs.wall_of(item)
    if wall is not None and item.get("wall") != wall:
        item = {**item, "wall": wall}          # the front faces away from the wall it stands against, whatever its tag says
    edge = appliance_front(ctx, item)
    if edge is None:
        return None
    return ((edge.a[0] + edge.b[0]) / 2, (edge.a[1] + edge.b[1]) / 2)


def through_length(line: LineString, shape, noise: float) -> float:
    """How much of a line runs through the interior of a shape: the pieces of it inside the shape whose middle is more than
    `noise` inside the boundary. A leg along an edge (or touching one) cuts 0 in."""
    interior = shape.buffer(-noise, join_style=2)
    if interior.is_empty:
        return 0.0
    hit = line.intersection(shape)
    parts = [g for g in getattr(hit, "geoms", [hit]) if isinstance(g, LineString) and g.length > 0]
    return float(sum(g.length for g in parts if interior.contains(g.interpolate(0.5, normalized=True))))


def check_triangle(ctx: Ctx) -> list[Finding]:
    """KIT-10: the legs between the centre-front points of the sink, the cooking surface and the refrigerator (the
    combination with the smallest total when there are several): each leg within min_leg_in and max_leg_in, the three
    within max_sum_in, and no leg through an island or peninsula by more than max_island_intrusion_in. One WARN per broken
    limit. An island or peninsula scanned as several touching boxes is one (the union's intrusion), and only the part of a
    leg through its interior counts (a leg along an edge cuts 0 in). Legs are straight lines; the traffic guideline (no major route through the triangle) isn't checked. No sink is the
    KIT-07 SKIP's business."""
    rule = ctx.rule("KIT-10")
    runs = runs_of(ctx)
    if not kitchen_items(ctx, "sink"):
        return []
    groups, missing, unknown = [], [], []
    for word, kinds in TRIANGLE_KINDS:
        items = [i for i in kitchen_items(ctx) if i["kind"] in kinds]
        usable = [(i, p) for i in items if (p := center_front(ctx, runs, i)) is not None]
        if usable:
            groups.append((word, usable))
        elif items:
            unknown.append((word, items[0]))
        else:
            missing.append(word)
    src = rule["source"]
    if missing:
        text = " or ".join(w if w != "cooking surface" else "cooking surface (range or cooktop)" for w in missing)
        return [Finding("SKIP", "KIT-10", f"No {text} is recorded, so the work triangle (KIT-10) wasn't checked.", [],
                        {"missing": missing}, src)]
    if unknown:
        word, item = unknown[0]
        return [Finding("SKIP", "KIT-10", f"{up(ctx.nice(item))} stands free with no recorded direction, so its front can't be placed "
                        f"and the work triangle (KIT-10) wasn't checked.", [item["id"]], {"missing": f"{word} front"}, src)]
    best = None
    for trio in itertools.product(*(g[1] for g in groups)):
        legs = [(trio[i], trio[(i + 1) % 3]) for i in range(3)]
        total = sum(math.dist(a[1], b[1]) for a, b in legs)
        if best is None or total < best[0] - LEN_EPS:
            best = (total, legs)
    total, legs = best
    names = [w for w, _ in groups]
    keys = [f"{names[i]}_to_{names[(i + 1) % 3]}_in".replace(" ", "_") for i in range(3)]
    lengths = [math.dist(a[1], b[1]) for a, b in legs]
    base = {k: v for k, v in zip(keys, lengths)} | {"total_in": total}
    islands = [(grp, union_shape(ctx, grp, real=True)) for grp in touching_groups(ctx, [i for i in kitchen_items(ctx) if i["kind"] in ("island", "peninsula")])]
    lo, hi, cap, cut = (ctx.value("KIT-10", k) for k in ("min_leg_in", "max_leg_in", "max_sum_in", "max_island_intrusion_in"))
    out: list[Finding] = []

    def warn(detail: str, items: list[dict], extra: dict, measures: list[tuple[float, float]]) -> None:
        out.append(landing_warn(ctx, rule, items[0], detail, [i["id"] for i in items[1:]], {**base, **extra}, measures))
    for (a, b), length in zip(legs, lengths):
        ia, ib = a[0], b[0]
        who = f"The leg of the work triangle from {ctx.nice(ia)} to {ctx.nice(ib)}"
        shown = f"{fmt(length)} ({ftin(length)})"
        if length < lo - LEN_EPS:
            warn(f"{who} is {shown}, under the {ftin(lo)} minimum.", [ia, ib], {"leg_in": length, "min_leg_in": lo}, [(length, lo)])
        elif length > hi + LEN_EPS:
            warn(f"{who} is {shown}, over the {ftin(hi)} maximum.", [ia, ib], {"leg_in": length, "max_leg_in": hi}, [(length, hi, True)])
        for grp, shape in islands:
            inside = through_length(LineString([a[1], b[1]]), shape, ctx.noise)
            if inside > cut + LEN_EPS:
                warn(f"{who} cuts {fmt(inside)} through {group_name(ctx, grp, [g for g, _ in islands])}; no leg should cut through an island or peninsula by "
                     f"more than {fmt(cut)}.", [ia, ib, *grp], {"leg_in": length, "through_in": inside, "max_through_in": cut},
                     [(inside, cut, True)])
    if total > cap + LEN_EPS:
        warn(f"The three legs of the work triangle add up to {fmt(total)} ({ftin(total)}), over the {ftin(cap)} maximum.",
             [legs[0][0][0], legs[1][0][0], legs[2][0][0]], {"max_sum_in": cap}, [(total, cap, True)])
    return out


def check_towers(ctx: Ctx) -> list[Finding]:
    """KIT-11: on one run, or a chain of runs joined at inside corners, a tall (top at least tall_min_in), full-depth (at
    least full_depth_min_in) unit standing strictly between two primary work centers of different kinds (sink, cooking
    surface, refrigerator). A refrigerator counts as a tall unit when it stands between two other centers and its top is at
    least tall_min_in or isn't recorded. A unit that lies inside the corner square at an inside corner of the route (give or
    take join_gap_in) is a recessed corner unit and is fine, whichever wall it is tagged to; one that reaches beyond the
    square is between. A unit mostly inside another tall unit (a wall oven in its tall cabinet) is part of that tower and
    isn't reported separately: one WARN per tower. Units that abut within join_gap_in are one bank: one WARN. Centers on different, unjoined runs (an island and a wall) have nothing
    between them and aren't checked."""
    rule = ctx.rule("KIT-11")
    runs = runs_of(ctx)
    tall_min, deep_min = ctx.value("KIT-11", "tall_min_in"), ctx.value("KIT-11", "full_depth_min_in")
    housed = ctx.value("KIT-07", "set_in_fraction")
    centers = [c for c in kitchen_items(ctx) if c["kind"] in ("sink", "range", "cooktop", "refrigerator")]
    word = {"sink": "sink", "range": "cooking surface", "cooktop": "cooking surface", "refrigerator": "refrigerator"}
    routes: dict[tuple[str, str], counters.Route | None] = {}
    towers: list[tuple[counters.Piece, bool]] = []                    # (piece, its height isn't recorded)
    for piece in runs.pieces.values():
        item = piece.item
        if item["kind"] in ("sink", "range", "cooktop") or piece.run is None or piece.run.kind != "wall" or not ctx.in_kitchen(item):
            continue
        if piece.depth < deep_min - LEN_EPS:
            continue
        unknown = piece.top is None and item["kind"] != "refrigerator"
        if piece.top is not None and piece.top < tall_min - LEN_EPS:
            continue
        if unknown and item["kind"] not in ("tall-cabinet", "pantry", "freezer"):
            continue
        towers.append((piece, unknown))
    kept = []
    for piece, unknown in towers:
        area = piece.shape.area
        if any(q is not piece and area > 0 and q.shape.intersection(piece.shape).area >= housed * area - LEN_EPS
               and (q.shape.area > area + LEN_EPS or (abs(q.shape.area - area) <= LEN_EPS and q.id < piece.id))
               for q, _ in towers):
            continue                                                  # housed in a bigger tower (a wall oven in its cabinet)
        kept.append((piece, unknown))
    # units that abut (within join_gap_in) are one bank: one WARN, naming the first of them that stands between two centers
    gap = ctx.value("KIT-07", "join_gap_in") + LEN_EPS
    parent = list(range(len(kept)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in itertools.combinations(range(len(kept)), 2):
        if kept[i][0].shape.distance(kept[j][0].shape) <= gap:
            parent[find(i)] = find(j)
    banks: dict[int, list[tuple[counters.Piece, bool]]] = {}
    for i, entry in enumerate(kept):
        banks.setdefault(find(i), []).append(entry)
    def inside_end(piece: counters.Piece, c1: dict, c2: dict) -> bool:
        """The unit's centre lies inside one of the two end items (a unit set into the sink's own counter is not between)."""
        centre = piece.shape.centroid
        return any(ctx.shapes[c["id"]].contains(centre) for c in (c1, c2))
    out: list[Finding] = []
    for bank in sorted((sorted(b, key=lambda e: e[0].id) for b in banks.values()), key=lambda b: b[0][0].id):
        hit = None
        for piece, unknown in bank:
            found = None
            for i, c1 in enumerate(centers):
                for c2 in centers[i + 1:]:
                    if piece.item in (c1, c2) or word[c1["kind"]] == word[c2["kind"]]:
                        continue
                    key = (c1["id"], c2["id"])
                    if key not in routes:
                        routes[key] = runs.route(c1, c2)
                    route = routes[key]
                    if (route is not None and runs.position(route, piece) == "between" and not inside_end(piece, c1, c2)
                            and (found is None or route.length < found[0])):
                        found = (route.length, c1, c2)
            if found is not None:
                hit = (piece, unknown, found)
                break
        if hit is None:
            continue
        piece, unknown, (_, c1, c2) = hit
        item = piece.item
        mates = [q.id for q, _ in bank if q is not piece]
        between = f"{ctx.nice(c1)} and {ctx.nice(c2)}"
        who = up(ctx.nice(item))
        if unknown:
            out.append(Finding("SKIP", "KIT-11", f"{who} stands between {between} but its height isn't recorded, so whether it is "
                               f"full height wasn't checked.", [item["id"], *mates, c1["id"], c2["id"]], {"missing": "height"},
                               rule["source"]))
            continue
        detail = f"{who} stands between {between}; a full-height, full-depth unit shouldn't separate two work centers."
        measures = ([(piece.top, tall_min, "fired")] if piece.top is not None else []) + [(piece.depth, deep_min, "fired")]
        out.append(landing_warn(ctx, rule, item, detail, [*mates, c1["id"], c2["id"]],
                                {**({"top_in": piece.top} if piece.top is not None else {}), "depth_in": piece.depth, "tall_min_in": tall_min,
                                 "full_depth_min_in": deep_min},
                                measures))
    return out


SIDE_KEY = {"north": "n", "east": "e", "south": "s", "west": "w"}
SURFACE_FIXTURES = ("island", "peninsula", "counter")
COUNTER_TOP_IN = 36.0          # a fixture surface with no recorded height counts as counter height (as in the counter model)
TABLE_TOP_IN = 30.0            # and a table or desk with none as table height
BEHIND_LOOKAHEAD_IN = 120.0


@dataclass
class Surface:
    items: list[dict]          # the touching boxes that make it up (an island scanned as several boxes is one surface)
    shape: Polygon
    edges: list[Edge]
    fixture: bool
    scoped: bool               # in the kitchen's scope


def seating_sides(ctx: Ctx, shape: Polygon, item: dict) -> list[Edge]:
    """The sides of a surface a person can sit at: its free edges, with consecutive ones that run the same way (within
    straight_joint_deg) and meet within join_gap_in of each other, plus what the turn between them opens up at the joint (a scan's two boxes a degree
    apart, or one inch out of line)
    merged into one side with its total length. An edge shorter than min_facing_overlap_in is no side of its own (it may
    still bridge two that merge)."""
    thr = math.cos(math.radians(ctx.value("KIT-07", "straight_joint_deg")))
    gap = ctx.value("KIT-07", "join_gap_in") + LEN_EPS
    short = ctx.value("KIT-01", "min_facing_overlap_in")
    edges = [e for e in front_edges_of(shape, item, ctx.walls, ctx.poly) if e.length >= short - LEN_EPS]

    def slack(c: Edge, e: Edge) -> float:
        # a turn between two boxes moves the end of the shorter one by up to its length x sin(turn): that much slack at the joint
        turn = math.sqrt(max(0.0, 1.0 - min(dot(c.t, e.t), 1.0) ** 2))
        return gap + min(c.length, e.length) * turn

    def joins(c: Edge, e: Edge) -> bool:
        return dot(c.t, e.t) >= thr and math.dist(c.b, e.a) <= slack(c, e)

    def slit(c: Edge, between: list[Edge], e: Edge) -> bool:
        """Edges that only line the narrow slit two boxes leave between them (a turn of a degree opens one a hair wider than the
        closing of the gaps reaches): no wider than the joint's slack, so they are no side."""
        pts = [q for x in between for q in (x.a, x.b)]
        spread = [dot(c.t, q) for q in pts]
        return bool(pts) and max(spread) - min(spread) <= slack(c, e) + LEN_EPS

    def merge(c: Edge, e: Edge) -> Edge:
        length = c.length + e.length
        t = (e.b[0] - c.a[0], e.b[1] - c.a[1])
        norm = math.hypot(*t) or 1.0
        n = (c.n[0] * c.length + e.n[0] * e.length, c.n[1] * c.length + e.n[1] * e.length)
        nn = math.hypot(*n) or 1.0
        return Edge(c.a, e.b, length, (n[0] / nn, n[1] / nn), (t[0] / norm, t[1] / norm))
    # the edges that only line a slit between two boxes are no side (round the polygon's start too): drop them
    n, dropped = len(edges), set()
    for i in range(n):
        for off in range(2, min(n, 6)):
            k = (i + off) % n
            between = [(i + m) % n for m in range(1, off)]
            if not dropped.intersection(between) and joins(edges[i], edges[k]) and slit(edges[i], [edges[m] for m in between], edges[k]):
                dropped.update(between)
                break
    edges = [e for i, e in enumerate(edges) if i not in dropped]
    # start at a real break between edges, so a side that runs through the polygon's first vertex is merged edge by edge
    start = next((i for i in range(len(edges)) if not joins(edges[i - 1], edges[i])), 0)
    edges = edges[start:] + edges[:start]
    sides: list[Edge] = []
    for e in edges:
        if sides and joins(sides[-1], e):
            sides[-1] = merge(sides[-1], e)
        else:
            sides.append(e)
    return sides


def seat_surfaces(ctx: Ctx) -> list[Surface]:
    """Every surface in the room seats can use, whatever zone it stands in, so a seat is assigned to the surface it is really at
    before the scope is applied: islands, peninsulas and counters (fixtures), tables and desks (objects). Boxes that touch are
    one surface; counters group only along one wall, islands and peninsulas together."""
    out: list[Surface] = []
    fixtures = [f for f in ctx.fixtures if f["kind"] in SURFACE_FIXTURES and ctx.shapes.get(f["id"]) is not None]
    keyed: dict[str, list[dict]] = {}
    for f in fixtures:
        keyed.setdefault(f"wall:{f.get('wall')}" if f["kind"] == "counter" else "free", []).append(f)
    objects = [o for o in ctx.objects if o["kind"] in SEAT_SURFACE_KINDS and ctx.shapes.get(o["id"]) is not None]
    for fixture, pools in ((True, list(keyed.values())), (False, [objects])):
        for pool in pools:
            for grp in touching_groups(ctx, pool):
                shape = union_shape(ctx, grp)
                out.append(Surface(grp, shape, seating_sides(ctx, shape, grp[0]), fixture, any(ctx.in_kitchen(i) for i in grp)))
    return out


def seat_top(item: dict, fixture: bool) -> float:
    z0, top = z_range(item)
    return top if top is not None else (COUNTER_TOP_IN if fixture else TABLE_TOP_IN)


def knee_need(table: dict, top: float) -> tuple[float, float]:
    """(table height, knee depth) from knee_depth_by_surface_height_in: the entry whose height is nearest the top (a tie takes
    the higher one, which needs less)."""
    h = min(table, key=lambda k: (abs(k - top), -k))
    return float(h), float(table[h])


def allowance(v: float, lines: dict) -> str:
    """What a clear distance behind seats allows, line by line: 'enough if no one passes behind (32 in), short of 36 in to
    edge past and 44 in to walk past'."""
    use = {"no_traffic": "if no one passes behind", "edge_past": "to edge past", "walk_past": "to walk past"}
    ok = [(k, lines[k]) for k in use if k in lines and v >= lines[k] - LEN_EPS]
    short = [(k, lines[k]) for k in use if k in lines and v < lines[k] - LEN_EPS]
    parts = []
    if ok:
        parts.append("enough " + " or ".join(f"{use[k]} ({fmt(x)})" for k, x in ok))
    if short:
        parts.append("short of " + " and ".join(f"{fmt(x)} {use[k]}" for k, x in short))
    return ", ".join(parts)


def behind_clear(ctx: Ctx, members: list[dict], edge: Edge, seats: list[dict]) -> tuple[float, dict | None] | None:
    """(the clear distance, the item that limits it) from a seating edge outward, across the stretch its seats use, to the
    nearest wall (None for the item), floor-standing fixture or object that isn't a seat or part of the surface. None when
    nothing is within the look-ahead."""
    along = [dot((x - edge.a[0], y - edge.a[1]), edge.t) for s in seats for x, y in coords_of(ctx.shapes[s["id"]])]
    lo, hi = max(0.0, min(along)), min(edge.length, max(along))
    if hi <= lo:
        lo, hi = 0.0, edge.length

    def at(s: float, d: float) -> tuple[float, float]:
        return (edge.a[0] + edge.t[0] * s + edge.n[0] * d, edge.a[1] + edge.t[1] * s + edge.n[1] * d)
    strip = Polygon([at(lo, 0.0), at(hi, 0.0), at(hi, BEHIND_LOOKAHEAD_IN), at(lo, BEHIND_LOOKAHEAD_IN)])
    best: list[tuple[float, dict | None]] = []
    overlap_min = ctx.value("KIT-01", "min_facing_overlap_in")
    for it in ctx.fixtures + ctx.objects:
        shape = ctx.shapes.get(it["id"])
        if it in members or shape is None or not ctx.blocks_floor(it) or (it in ctx.objects and it["kind"] in SEATING):
            continue
        inter = strip.intersection(shape)
        if inter.is_empty or inter.area < 1e-6:
            continue
        sides = [dot((x - edge.a[0], y - edge.a[1]), edge.t) for x, y in coords_of(inter)]
        if max(sides) - min(sides) >= overlap_min and (m := min_forward(inter, edge.a, edge.n)):
            best.append((m[0], it))
    wall_hit = strip.intersection(ctx.poly.exterior)
    if not wall_hit.is_empty and (m := min_forward(wall_hit, edge.a, edge.n)):
        best.append((m[0], None))                           # last: an item wins a tie with the wall
    if not best:
        return None
    d, obstacle = min(best, key=lambda t: t[0])
    return float(d), obstacle


def group_name(ctx: Ctx, group: list[dict], groups: list[list[dict]]) -> str:
    """The name of an island, peninsula or table scanned as touching boxes: 'the island' when it is the only one of its kind
    (among `groups`), else its first box's name. One name for KIT-10 and KIT-12."""
    first = group[0]
    if len(group) > 1 and sum(1 for g in groups if g[0]["kind"] == first["kind"]) == 1:
        return f"the {kind_word(first['kind'])}"
    return ctx.nice(first)


def side_of(name: str, side: str) -> str:
    """'the island's south side', or, after a name that carries a hint in brackets, 'the south side of the counter on wall W3 (...)'."""
    return f"the {side} side of {name}" if "(" in name else f"{name}'s {side} side"


def check_seating(ctx: Ctx) -> list[Finding]:
    """KIT-12: seats (SEATING kinds, any zone) within seat_reach_in of an edge are assigned to the nearest edge of the nearest
    surface among all the surfaces in the room (a chair at a dining table just outside the kitchen is not at a nearby island);
    only a surface in the kitchen's scope is then checked. A surface is the union of touching boxes (an island scanned as
    several boxes is one, and a joint between boxes is no edge). Per seating edge: width per seat (the edge's length against
    the seats times width_per_seat_in); knee space (the fixture's recorded `overhang` on that side, against the depth for its
    top height; none recorded is a SKIP; a table's legs leave its knee space open and aren't checked); and the clear distance
    behind the seats against the behind_default line of behind_seat_in, naming what limits it."""
    rule = ctx.rule("KIT-12")
    reach = ctx.value("KIT-12", "seat_reach_in")
    surfaces = seat_surfaces(ctx)
    groups: dict[tuple[int, int], list[dict]] = {}
    for o in ctx.objects:
        if o["kind"] not in SEATING or ctx.shapes.get(o["id"]) is None:
            continue
        spot = Point(*o["position"])
        best = None
        for si, sf in enumerate(surfaces):
            for ei, e in enumerate(sf.edges):
                line = LineString([e.a, e.b])
                d = line.distance(spot)
                if d > reach + LEN_EPS:
                    continue
                near = line.interpolate(line.project(spot))
                front = dot(e.n, (spot.x - near.x, spot.y - near.y))      # how far in front of the side the seat is
                key = (round(d, 4), -round(front, 4), sf.items[0]["id"], ei)    # nearest; at a corner, the side it faces
                if best is None or key < best[0]:
                    best = (key, si, ei)
        if best is not None and surfaces[best[1]].scoped:      # the nearest surface in the room; only one in the kitchen is checked
            groups.setdefault((best[1], best[2]), []).append(o)
    out: list[Finding] = []
    line_key = ctx.value("KIT-12", "behind_default")
    for (si, ei), seats in sorted(groups.items(), key=lambda kv: (surfaces[kv[0][0]].items[0]["id"], kv[1][0]["id"], kv[0][1])):
        sf = surfaces[si]
        e = sf.edges[ei]
        it = sf.items[0]
        side = compass(*e.n)
        name = group_name(ctx, sf.items, [o.items for o in surfaces])
        place = side_of(name, side)
        ids = [s["id"] for s in seats]
        rest = [i["id"] for i in sf.items[1:]]
        conf = lowest(*(ctx.conf(i) for i in sf.items), *(ctx.conf(s) for s in seats))
        # (a) width: the edge against all its seats
        need = ctx.value("KIT-12", "width_per_seat_in")
        each = e.length / len(seats)
        total = need * len(seats)
        if e.length < total - LEN_EPS:
            detail = f"{up(place)} seats {len(seats)} in {fmt(e.length)}, {fmt(each)} each; allow {fmt(need)} per seat."
            out.append(landing_warn(ctx, rule, it, detail, [*rest, *ids], {"side": side, "seats": len(seats), "edge_in": e.length,
                                                                          "each_in": each, "needs_in": need}, [(e.length, total)]))
        # (b) knee space, from the recorded overhang of the box(es) the edge is on
        if sf.fixture:
            key = SIDE_KEY[side]
            line = LineString([e.a, e.b])
            on = [i for i in sf.items if ctx.shapes[i["id"]].distance(line) <= max(ctx.noise, 1.0)] or [it]
            along = [dot((s["position"][0] - e.a[0], s["position"][1] - e.a[1]), e.t) for s in seats]
            fronted = []
            for i in on:                      # only the boxes with a seat in front of them speak for the knee space
                span = [dot((x - e.a[0], y - e.a[1]), e.t) for x, y in coords_of(ctx.shapes[i["id"]])]
                if any(min(span) - LEN_EPS <= a <= max(span) + LEN_EPS for a in along):
                    fronted.append(i)
            on = fronted or on
            recorded = []
            for i in on:
                target = f"{i['id']}.overhang.{key}"
                raw = (i.get("overhang") or {}).get(key)
                have = ctx.taped[target] if target in ctx.taped else num(raw)
                if have is not None:
                    recorded.append((have, "H" if target in ctx.taped else conf_of(raw, i.get("prov"), ctx.room["prov"]), i))
            if not recorded:
                knee = f"The knee space on the {side} side of {name}" if "(" in name else f"{up(name)}'s knee space on its {side} side"
                out.append(Finding("SKIP", "KIT-12", f"{knee} isn't recorded (its overhang), so the seating there can't be checked "
                                   f"for knee room; tape the overhang on that side to settle it.",
                                   [it["id"], *rest, *ids], {"missing": "overhang", "side": side}, rule["source"]))
            else:
                # each box against what its own height needs; the largest shortfall speaks (a low box with a deep overhang is fine
                # where a high one with a shallow one is not, and the other way round)
                table = ctx.value("KIT-12", "knee_depth_by_surface_height_in")
                judged = [(r[0], r[1], *knee_need(table, seat_top(r[2], True))) for r in recorded]
                have, kconf, height, required = max(judged, key=lambda j: (j[3] - j[0], -j[0]))
                if have < required - LEN_EPS:
                    detail = (f"{up(place)} has {fmt(have)} of knee space (its overhang); seating at a {fmt(height)} top needs "
                              f"{fmt(required)}.")
                    out.append(landing_warn(ctx, rule, it, detail, [*rest, *ids], {"side": side, "overhang_in": have, "needs_in": required,
                                                                                  "surface_height_in": height}, [(have, required)], conf=kconf))
        # (c) behind the seats
        lines = ctx.value("KIT-12", "behind_seat_in")
        line = lines[line_key]
        got = behind_clear(ctx, sf.items, e, seats)
        if got is not None and got[0] < line - LEN_EPS:
            clear, obstacle = got
            kinds = {s["kind"] for s in seats}
            seat_word = plural(kind_word(next(iter(kinds)))) if len(kinds) == 1 else "seats"
            to = ctx.nice(obstacle) if obstacle is not None else "the wall"
            if clear < min(lines.values()) - LEN_EPS:
                says = f"short of even the {fmt(min(lines.values()))} needed where no one passes behind"
            else:
                says = allowance(clear, lines)
            detail = f"Behind the {seat_word} at {place} there's {fmt(clear)} to {to}: {says}."
            blocked = [obstacle["id"]] if obstacle is not None else []
            bconf = lowest(conf, ctx.conf(obstacle)) if obstacle is not None else conf
            out.append(landing_warn(ctx, rule, it, detail, [*rest, *ids, *blocked],
                                    {"side": side, "behind_in": clear, "needs_in": line, "behind_default": line_key},
                                    [(clear, line)], conf=bconf))
    return out


# --------------------------------------------------------------------------- running

@dataclass
class Checker:
    rules: tuple[str, ...]
    kitchen_only: bool
    run: Callable[[Ctx], list[Finding]]


CHECKERS = [
    Checker(("KIT-01", "KIT-02", "KIT-03"), True, check_aisles),
    Checker(("KIT-04",), True, check_doorway_width),
    Checker(("KIT-13",), True, check_door_conflicts),
    Checker(("KIT-05", "KIT-06", "KIT-07", "KIT-14", "KIT-15"), True, check_landings),
    Checker(("KIT-08",), True, check_prep),
    Checker(("KIT-09",), True, check_dishwashers),
    Checker(("KIT-10",), True, check_triangle),
    Checker(("KIT-11",), True, check_towers),
    Checker(("KIT-12",), True, check_seating),
    Checker(("DOOR-01",), False, check_door_swings),
    Checker(("GEOM-01",), False, check_geometry),
    Checker(("CIRC-01",), False, check_circulation),
    Checker(("WIN-01",), False, check_windows),
]


def load_taped(model_dir: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    for path in sorted((model_dir / "measurements").glob("*.yaml")):
        try:
            data = load_yaml(path) or {}
        except (OSError, yaml.YAMLError):
            continue
        for chk in data.get("checks") or []:
            if isinstance(chk, dict) and isinstance(chk.get("target"), str) and isinstance(chk.get("value"), (int, float)):
                out[chk["target"]] = float(chk["value"])
    return out


def load_model(model_dir: Path) -> tuple[dict, dict[str, dict]]:
    if not model_dir.is_dir():
        raise DataError(f"model folder not found: {model_dir}")
    validators = build_validators()

    def read(path: Path, schema: str) -> dict:
        try:
            data = load_yaml(path)
        except (OSError, yaml.YAMLError) as exc:
            raise DataError(f"{path.relative_to(model_dir)}: can't read it ({exc.__class__.__name__})") from exc
        errors = sorted(validators[schema].iter_errors(data), key=lambda e: list(e.absolute_path))
        if errors:
            where = "/".join(str(p) for p in errors[0].absolute_path) or "top level"
            raise DataError(f"{path.relative_to(model_dir)}: doesn't match its schema at {where}; run validate.py")
        return data
    house_path = model_dir / "house.yaml"
    if not house_path.is_file():
        raise DataError(f"no house.yaml in {model_dir}")
    house = read(house_path, "house.schema.json")
    rooms: dict[str, dict] = {}
    for path in sorted((model_dir / "rooms").glob("*.yaml")):
        room = read(path, "room.schema.json")
        rooms[room["id"]] = room
    if not rooms:
        raise DataError(f"no rooms in {model_dir / 'rooms'}")
    return house, rooms


def check_room(room_id: str, house: dict, rooms: dict[str, dict], rules: dict[str, dict], taped: dict[str, float],
               tol: float) -> dict:
    ctx = Ctx(rooms[room_id], rooms, rules, house, taped, tol)
    findings: list[Finding] = []
    ran: list[str] = []
    for checker in CHECKERS:
        if checker.kitchen_only and ctx.kitchen is None:
            continue
        wanted = [r for r in checker.rules if r in rules]
        if not wanted:
            continue
        try:
            findings += [f for f in checker.run(ctx) if f.rule in rules]
        except Exception as exc:     # one line, exit 2, never a traceback (an internal error is not a finding)
            text = " ".join(f"{exc.__class__.__name__}: {exc}".split())
            raise DataError(f"internal error in {'/'.join(wanted)}: {text}") from exc
        ran += wanted
    order = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda f: (order[f.severity], f.rule, f.detail))
    counts = {s.lower(): sum(1 for f in findings if f.severity == s) for s in SEVERITIES}
    return {"room": room_id, "findings": [asdict(f) for f in findings],
            "summary": {"errors": counts["error"], "warnings": counts["warn"], "info": counts["info"],
                        "skipped": counts["skip"], "rules_checked": ran}}


def run(model_dir: Path, rooms_wanted: list[str] | None = None, rules_dir: Path = DEFAULT_RULES_DIR,
        tol: float = DEFAULT_TOLERANCE_IN) -> list[dict]:
    """The per-room results (a list of {room, findings, summary}). Raises DataError for a usage or data problem."""
    rules = load_rules(Path(rules_dir))
    house, rooms = load_model(Path(model_dir))
    wanted = rooms_wanted or list(rooms)
    for rid in wanted:
        if rid not in rooms:
            raise DataError(f"room '{rid}' not found (rooms: {', '.join(rooms)})")
    taped = load_taped(Path(model_dir))
    return [check_room(rid, house, rooms, rules, taped, tol) for rid in wanted]


def to_text(results: list[dict]) -> str:
    lines: list[str] = []
    for res in results:
        if len(results) > 1:
            lines.append(f"# room: {res['room']}")
        lines += [f"{f['severity']} {f['rule']}: {f['detail']}" for f in res["findings"]]
        s = res["summary"]
        lines.append(f"# {res['room']}: {s['errors']} error(s), {s['warnings']} warning(s), {s['info']} info, "
                     f"{s['skipped']} skipped; checked {' '.join(s['rules_checked']) or 'nothing'}")
    lines.append(f"# {LEGEND}")
    return "\n".join(lines) + "\n"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        print(f"check_rules: {message}", file=sys.stderr)
        sys.exit(2)


def _tolerance(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("tolerance must be a finite number of inches, 0 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description="Check a house model against the rule tables (SPEC §8).")
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--room", nargs="+", action="extend", metavar="ID", help="room(s) to check (default: every room)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--rules", type=Path, default=DEFAULT_RULES_DIR, metavar="DIR", help="rules folder (default: rules/)")
    ap.add_argument("--tolerance", type=_tolerance, default=DEFAULT_TOLERANCE_IN,
                    help="inches of scan tolerance (SPEC §4.4, default 1.0)")
    args = ap.parse_args(argv)
    try:
        results = run(args.model_dir, args.room, args.rules, args.tolerance)
    except DataError as exc:
        print(f"check_rules: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:     # last net: never a traceback, never exit 1 for a bug
        print(f"check_rules: internal error: {' '.join(f'{exc.__class__.__name__}: {exc}'.split())}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(results, indent=2))
    else:
        print(to_text(results), end="")
    return 1 if any(r["summary"]["errors"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
