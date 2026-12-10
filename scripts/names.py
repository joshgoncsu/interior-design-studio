"""One namer per room: a distinct, readable name for every fixture, object and opening, for owner-facing text.

Both the rules checker and the capture checklist use it, so the owner sees one name per thing. A name is built from
structured parts (kind, wall, position along the wall, landmark, compass, cluster) and only turned into text at the
end; nothing is composed as a string and then cut back with a pattern. Never a scanner label or an ID, and no commas
inside a name (the sentence around it owns the commas).

Start: kind plus wall (``the base cabinet on wall W3 (the wall behind the sink)``), or just the kind for a freestanding item.
When two things share a name, use what someone standing in the room can find, in this order:
  1. width, only when every pair differs by 3 in or more (smaller differences are within scan tolerance), in whole
     inches: ``the 36-in tall cabinet``
  2. a wall-hung item (wall cabinet, hood, hung microwave) that is one of several of its kind on its wall and hangs over
     exactly one fridge, range or cooktop (more than half its footprint over it), when that appliance is the only one
     of its kind in the room and no other unit of the kind on the wall hangs over it: ``the wall cabinet over the
     fridge``; the others on the wall are told by their order (next);
     for things on one wall, their order along it, left to right as you face the wall: ``the left door on wall W1``,
     ``the 2nd base cabinet from the left on wall W3``
  3. for loose things, a landmark with a name of its own, on the item's own wall when it has one (doors, windows and
     passages count): ``the chair nearest the door to the hall``, ``the stool at the island's west end``,
     ``the storage unit left of the fireplace``. A landmark whose kind repeats in the room is named by its own unique
     name: ``left of the 36-in base cabinet on wall W3``. Else their order along the wall, else the nearer wall
     (``the island nearer wall W2``)
  4. else compass position within the group: ``the north-west chair``; in a row they are ``the southernmost chair``,
     ``the chair 2nd from the south``, ``the northernmost chair``; the last resort is ``the 2nd chair from the west``.
Items of one kind whose centres are all within 6 in of each other (the largest centre-to-centre distance is 6 in or
less) are a cluster: one unit a scanner counted twice. A chain of boxes, each within 6 in of the next but not of the
rest, is not one cluster. A cluster is named by where it is and its members read ``one of the two storage units left
of the fireplace``: the count is the cluster's size, and the place is different for every cluster of that kind (a
landmark on its wall, else its place along the wall, else ``on wall W4``). The cluster counts as one item when the
others are told apart. Every rendered name in a room is different (cluster members share their cluster's name). Rooms
are shown by name (``the door to the hall``). A wall hint that repeats the item (``the range ... (the wall behind the range)``)
is left out. ``hints=False`` leaves the wall hints out, for short lines. ``wall_name`` is the same wall as text
(``wall W3 (the wall behind the sink)``), so a line that names a wall says it the way a line that names a thing does.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

from shapely.geometry import LineString, Point, Polygon

from capture_checklist import compass, footprint, wall_hint, wall_label
from counters import ALWAYS_HUNG
from validate import num

KIND_WORDS = {"base-cabinet": "base cabinet", "wall-cabinet": "wall cabinet", "refrigerator": "fridge",
              "tall-cabinet": "tall cabinet", "wall-oven": "wall oven", "wine-cooler": "wine cooler",
              "other": "other fixture", "storage": "storage unit"}
SAME_WALL_IN = 6.0      # a loose item this close to a wall is standing against it
SAME_SPOT_IN = 6.0      # a cluster's largest centre-to-centre distance
WIDTH_APART_IN = 3.0    # widths closer than this are within scan tolerance
HUNG_MIN_IN = 45.0      # a microwave mounted above this hangs on the wall (the landing rules' own upper height, KIT-07)
OVER_KINDS = {"refrigerator", "range", "cooktop"}   # what a wall-hung item can be told apart by hanging over
ORDINAL = {1: "1st", 2: "2nd", 3: "3rd"}
COMPASS8 = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"]
NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def kind_word(kind: str) -> str:
    return KIND_WORDS.get(kind, kind.replace("-", " "))


def number_word(n: int) -> str:
    return NUMBER_WORDS[n] if n < len(NUMBER_WORDS) else str(n)


def plural(word: str) -> str:
    return word + ("es" if word.endswith(("s", "sh", "ch", "x")) else "s")


def ordinal(n: int) -> str:
    return ORDINAL.get(n, f"{n}th")


HINT = re.compile(r" [(](?:next to |behind |the )[^()]*[)]")


def once_per_line(*texts: str) -> tuple[str, ...]:
    """A wall hint in brackets, such as (next to the wall behind the sink), is given once per line at most: texts that
    make up one line (an item's title and its instructions, a finding) share what they have shown, in order."""
    seen: set[str] = set()

    def keep(m: re.Match) -> str:
        if m.group(0) in seen:
            return ""
        seen.add(m.group(0))
        return m.group(0)
    return tuple(HINT.sub(keep, t) for t in texts)


def once_each_hint(text: str) -> str:
    return once_per_line(text)[0]


@dataclass
class Parts:
    """Everything a name says, before it is text."""
    kind: str                           # kind words: "base cabinet", "door"
    to: str = ""                        # openings: " to the hall"
    wall: str | None = None             # wall label ("W3") shown as "on wall W3"; None when the name has no wall
    hint: str = ""                      # the wall's landmark hint, shown after the wall
    width: int | None = None            # whole inches
    adj: str | None = None              # "left", "right", "north-west", "middle", "southernmost"
    order: tuple[int, str] | None = None  # (2, "left"): "the 2nd door from the left"
    loc: tuple | None = None            # a place: see Namer._tail
    cluster: int | None = None          # members in the cluster this is one of


class Namer:
    def __init__(self, room: dict, rooms: dict[str, dict] | None = None, hints: bool = True):
        self.room, self.rooms, self.hints = room, rooms or {}, hints
        self.poly = Polygon(room["polygon"])
        self.walls = {w["id"]: w for w in room.get("walls", [])}
        self.openings = room.get("openings", [])
        self.fixtures = room.get("fixtures", [])
        self.objects = room.get("objects", [])
        self.names: dict[str, str] = {}
        self.parts: dict[str, Parts] = {}
        self.clusters: dict[str, list[str]] = {}          # id -> every id in its cluster (itself included)
        self.cluster_where: dict[str, str] = {}           # id -> where the cluster is ("left of the fireplace")
        self._build()

    # ------------------------------------------------------------------ geometry
    def _opening_geo(self, o: dict):
        wall = self.walls.get(o.get("wall"))
        off, width = num(o.get("offset")), num(o.get("width"))
        if wall is None or off is None or width is None:
            return None
        (ax, ay), (bx, by) = wall["from"], wall["to"]
        length = math.hypot(bx - ax, by - ay)
        u = ((bx - ax) / length, (by - ay) / length)
        near = (ax + u[0] * off, ay + u[1] * off)
        far = (ax + u[0] * (off + width), ay + u[1] * (off + width))
        mid = ((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        n = (-u[1], u[0])
        if not self.poly.contains(Point(mid[0] + n[0] * 2, mid[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        return near, far, u, n

    def _compute_centre(self, item: dict, is_opening: bool) -> tuple[float, float] | None:
        if is_opening:
            geo = self._opening_geo(item)
            return None if geo is None else ((geo[0][0] + geo[1][0]) / 2, (geo[0][1] + geo[1][1]) / 2)
        shape = footprint(item, self.walls, self.poly)
        return (shape.centroid.x, shape.centroid.y) if shape is not None else None

    def _compute_wall(self, item: dict, is_opening: bool) -> str | None:
        """The wall a thing is on: its own, or (for a loose item) the wall its back is within 6 in of."""
        if item.get("wall") in self.walls:
            return item["wall"]
        if is_opening or not self.walls:
            return None
        shape = footprint(item, self.walls, self.poly)
        if shape is None:
            return None
        near = {w: LineString([v["from"], v["to"]]) for w, v in self.walls.items()}
        near = {w: line for w, line in near.items() if line.distance(shape) <= SAME_WALL_IN}
        if not near:
            return None
        # the wall it lies along: most of its area within reach of the wall (a corner unit touches two)
        return max(near, key=lambda w: (shape.intersection(near[w].buffer(SAME_WALL_IN)).area, w))

    def wall_of(self, item_id: str) -> str | None:
        return self._wall.get(item_id)

    def wall_name(self, wall_id: str, hint: bool = True) -> str:
        """A wall as text: ``wall W3`` and, when hints are on, the landmark that tells which wall it is."""
        text = f"wall {wall_label(wall_id)}"
        if hint and self.hints:
            text += wall_hint(wall_id, self.fixtures, self.openings, self.walls)
        return text

    def _hangs_over(self, item_id: str) -> list[str]:
        """The fridges, ranges and cooktops a wall-hung item hangs over (more than half its footprint over each)."""
        item, shape = self._item[item_id], self._shape.get(item_id)
        mount = num(item.get("mount_height"))
        hung = item["kind"] in ALWAYS_HUNG or (item["kind"] == "microwave" and mount is not None and mount > HUNG_MIN_IN)
        if not hung or shape is None or shape.area <= 0:
            return []
        return [o for o, s in self._shape.items() if o != item_id and s is not None and self._rawkind[o] in OVER_KINDS
                and s.intersection(shape).area > 0.5 * shape.area]

    def _right(self, wall_id: str) -> tuple[float, float]:
        """The right-hand direction of someone inside the room facing the wall: the room's inward normal at the wall's
        middle, turned. Whichever way the room's outline or the wall is listed, the answer is the same."""
        (ax, ay), (bx, by) = self.walls[wall_id]["from"], self.walls[wall_id]["to"]
        length = math.hypot(bx - ax, by - ay)
        n = (-(by - ay) / length, (bx - ax) / length)
        mid = ((ax + bx) / 2, (ay + by) / 2)
        if not self.poly.contains(Point(mid[0] + n[0] * 2, mid[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        return (-n[1], n[0])

    def _across(self, wall_id: str, ids: list[str]) -> dict[str, float]:
        """Each thing's place across the wall as you face it: smaller is further left."""
        right = self._right(wall_id)
        return {i: round((self._c[i][0] * right[0] + self._c[i][1] * right[1]) if self._c.get(i) else 0.0, 1) for i in ids}

    def _room_name(self, room_id: str) -> str:
        other = self.rooms.get(room_id)
        return (other["name"].lower() if other and other.get("name") else room_id.replace("-", " "))

    def _compass8(self, dx: float, dy: float) -> str:
        return COMPASS8[int(((math.degrees(math.atan2(dy, dx)) % 360) + 22.5) // 45) % 8]

    def _rel(self, c: tuple[float, float]) -> tuple[float, float]:
        mid = self.poly.centroid
        return c[0] - mid.x, c[1] - mid.y

    def _key(self, i: str):
        c = self._c.get(i) or (0.0, 0.0)
        return (round(c[0], 1), round(c[1], 1), i)

    # ------------------------------------------------------------------ parts -> text
    def _hint(self, wall_id: str, kw: str, kind: str = "") -> str:
        hint = wall_hint(wall_id, self.fixtures, self.openings, self.walls) if self.hints else ""
        words = {kw, kw.split()[-1], kind_word(kind) if kind else kw, "fridge" if kind == "refrigerator" else kw}
        if hint and any(w and w in hint for w in words):
            return ""                       # don't repeat the item inside its own hint
        return hint

    def _base_parts(self, item: dict, is_opening: bool) -> Parts:
        if is_opening:
            kw, to = item["kind"], item.get("to")
            where = ""
            if kw != "window" and to:
                where = " to the outside" if to == "exterior" else f" to the {self._room_name(to)}"
            return Parts(kw, to=where, wall=wall_label(item["wall"]), hint=self._hint(item["wall"], kw))
        kw = kind_word(item["kind"])
        if item.get("wall") in self.walls:
            return Parts(kw, wall=wall_label(item["wall"]), hint=self._hint(item["wall"], kw, item["kind"]))
        return Parts(kw)

    def _tail(self, loc: tuple) -> str:
        """A place, in words that complete 'the chair ...' or 'two storage units ...'."""
        what = loc[0]
        if what == "lm":                    # ("lm", id, side)
            return f"{loc[2]} of {self._lm(loc[1])}"
        if what == "near":
            return f"nearest {self._lm(loc[1])}"
        if what == "over":                  # ("over", "fridge")
            return f"over the {loc[1]}"
        if what == "end":                   # ("end", id, side, "end" | "side")
            return f"at the {self._kind[loc[1]]}'s {loc[2]} {loc[3]}"
        if what == "nearer":
            return f"nearer wall {loc[1]}"
        if what == "wall":
            return f"on wall {loc[1]}"
        if what == "spot":                  # ("spot", 2, "left", "W3")
            return f"at the {ordinal(loc[1])} position from the {loc[2]} on wall {loc[3]}"
        if what == "room":
            return f"in the {loc[1]} of the room"
        return f"at the {ordinal(loc[1])} position from the west"       # ("west", 2)

    def _render(self, p: Parts, hint: bool = True) -> str:
        if p.cluster:
            return f"one of the {number_word(p.cluster)} {plural(p.kind)} {self._tail(p.loc)}"
        s = "the "
        if p.width:
            s += f"{p.width}-in "
        elif p.adj:
            s += f"{p.adj} "
        elif p.order:
            s += f"{ordinal(p.order[0])} "
        s += p.kind + p.to
        if p.order:
            s += f" from the {p.order[1]}"
        if p.loc:
            s += " " + self._tail(p.loc)
        if p.wall:
            s += f" on wall {p.wall}" + (p.hint if hint and self.hints else "")
        return s

    def _lm(self, item_id: str) -> str:
        """A landmark inside a sentence: its kind alone when nothing else in the room has that kind, else its own
        unique name (no wall hint)."""
        p = self.parts[item_id]
        if item_id in self._open and p.kind in self._open_no_to:
            count = self._open_kind_count[p.kind]
        else:
            count = self._kindcount[(p.kind, self._base[item_id].to)]
        if count == 1:
            return self._render(Parts(p.kind, to=self._base[item_id].to), hint=False)
        return self._render(p, hint=False)

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        things = [(o["id"], o, True) for o in self.openings] + [(f["id"], f, False) for f in self.fixtures] + \
                 [(o["id"], o, False) for o in self.objects]
        self._item = {i: it for i, it, _ in things}
        self._open = {i for i, _, op in things if op}
        self._c = {i: self._compute_centre(it, op) for i, it, op in things}
        self._shape = {i: (None if op else footprint(it, self.walls, self.poly)) for i, it, op in things}
        self._wall = {i: self._compute_wall(it, op) for i, it, op in things}
        self._rawkind = {i: it["kind"] for i, it, _ in things}
        self._hang = {i: self._hangs_over(i) for i, _, op in things if not op}
        self._over = {i: h[0] for i, h in self._hang.items() if len(h) == 1}   # hangs over exactly one
        self._base = {i: self._base_parts(it, op) for i, it, op in things}
        self._kind = dict(self._rawkind)
        self._kindcount: dict[tuple[str, str], int] = {}
        for p in self._base.values():
            self._kindcount[(p.kind, p.to)] = self._kindcount.get((p.kind, p.to), 0) + 1
        # an opening with no `to` could be any of its kind: all openings of that kind count together
        self._open_kind_count: dict[str, int] = {}
        for i in self._open:
            self._open_kind_count[self._base[i].kind] = self._open_kind_count.get(self._base[i].kind, 0) + 1
        self._open_no_to = {self._base[i].kind for i in self._open if not self._base[i].to}
        self.parts = dict(self._base)
        # clusters: same kind, every centre within SAME_SPOT_IN of every other
        members_of: dict[str, list[str]] = {}
        for rep, members in self._find_clusters():
            members_of[rep] = members
            for m in members:
                self.clusters[m] = members
        self._rep = {m: rep for rep, ms in members_of.items() for m in ms}
        for m, rep in self._rep.items():
            self._wall[m] = self._wall[rep]           # a cluster stands on one wall: its middle member's
        # groups of things with the same name; each cluster belongs to its rep's group, as one unit
        groups: dict[str, list[str]] = {}
        for i, _, _ in things:
            if i in self._rep and self._rep[i] != i:
                continue
            groups.setdefault(self._render(self._base[i], hint=False), []).append(i)
        self._taken: set[str] = set()
        self._geom: dict[str, object] = {}
        self._firm: list[str] = []                    # single things with a name that needs no landmark
        later: list[list[str]] = []
        for key in sorted(groups):
            units = groups[key]
            solo = [u for u in units if u not in members_of]
            if not solo:
                continue                                  # only clusters: they are named by where they are, below
            if len(units) == 1:
                lone = solo[0]
                # a loose unit is "the fridge": not enough when another fridge stands in the other list (a fixture on a wall)
                if lone not in self._open and not self._base[lone].wall and len(self._kind_units(self._rawkind[lone])) > 1:
                    later.append(units)
                elif lone not in self._open and self._base[lone].wall and \
                        len([u for u in self._kind_units(self._rawkind[lone]) if self._wall.get(u) == self._wall[lone]]) > 1:
                    # "the fridge on wall W2" isn't enough when a loose fridge stands against W2 too: order them along it
                    got = self._on_wall_names(units, self._wall[lone], keep_wall=True)
                    if got and self._fits(got, members_of):
                        self._settle(solo, got)
                    else:
                        later.append(units)
                else:
                    self._settle(solo, {lone: self._base[lone]})
                continue
            got = self._first_pass(units, members_of)
            if got is None:
                later.append(units)
            else:
                self._settle([u for u in units if u not in members_of], got)
        self._anchors = list(self._firm)              # landmarks: named without one, so no name leans on another
        for units in later:
            self._second_pass(units, members_of)
        self._name_clusters(members_of)
        self._unify()
        self.names = {i: self._render(p) for i, p in self.parts.items()}
        self.cluster_where = {i: self._tail(self.parts[i].loc) for i in self.clusters}

    def _settle(self, solo: list[str], got: dict[str, Parts]) -> None:
        for i in solo:
            self.parts[i] = got[i]
            self._taken.add(self._render(got[i]))
            self._firm.append(i)

    # ------------------------------------------------------------------ clusters
    def _find_clusters(self) -> list[tuple[str, list[str]]]:
        by_kind: dict[str, list[str]] = {}
        for i in self._item:
            if i not in self._open and self._c.get(i):
                by_kind.setdefault(self._rawkind[i], []).append(i)
        out = []
        for ids in by_kind.values():
            ids.sort(key=self._key)
            groups: list[list[str]] = []
            for i in ids:
                for g in groups:
                    if all(math.dist(self._c[i], self._c[m]) <= SAME_SPOT_IN + 1e-6 for m in g):
                        g.append(i)
                        break
                else:
                    groups.append([i])
            for g in groups:
                if len(g) > 1:
                    mx = sum(self._c[m][0] for m in g) / len(g)
                    my = sum(self._c[m][1] for m in g) / len(g)
                    g.sort(key=lambda m: (math.dist(self._c[m], (mx, my)), m))   # the member nearest the middle first
                    out.append((g[0], g))
        return out

    # ------------------------------------------------------------------ telling things apart
    def _width_names(self, units: list[str], members_of: dict) -> dict[str, Parts] | None:
        if len(units) < 2 or any(u in members_of for u in units):
            return None
        widths = {u: num(self._item[u].get("width")) or 0 for u in units}
        ws = sorted(widths.values())
        if all(ws) and all(b - a >= WIDTH_APART_IN for a, b in zip(ws, ws[1:])):
            return {u: replace(self._base[u], width=round(widths[u])) for u in units}
        return None

    def _kind_units(self, raw: str) -> list[str]:
        """Every unit of a kind in the room, fixtures and objects together (a cluster is one unit, at its middle member)."""
        return [i for i in self._item if i not in self._open and self._rawkind[i] == raw and self._c.get(i)
                and self._rep.get(i, i) == i]

    def _wall_universe(self, units: list[str], wall_id: str) -> list[str]:
        """Everything an order along a wall is counted against: every unit of the kind standing on that wall (fixtures
        and loose objects together); for openings, those of the same kind and `to`, or every one of the kind when the
        opening has no `to`."""
        first = units[0]
        if first in self._open:
            b = self._base[first]
            return [i for i in self._open if self._item[i].get("wall") == wall_id and self._base[i].kind == b.kind
                    and (not b.to or self._base[i].to == b.to)]
        out = [i for i in self._kind_units(self._rawkind[first]) if self._wall.get(i) == wall_id]
        return out + [u for u in units if u not in out]

    def _on_wall_names(self, units: list[str], wall_id: str, keep_wall: bool) -> dict[str, Parts] | None:
        """Left and right as you face the wall (2 things), else 1st, 2nd... from the left, counted against every thing
        of that kind on the wall."""
        universe = self._wall_universe(units, wall_id)
        if any(not self._c.get(u) for u in universe):
            return None
        place = self._across(wall_id, universe)
        order = sorted(universe, key=lambda u: (place[u], u))
        out = {}
        for u in units:
            k = order.index(u)
            base = self._base[u] if keep_wall else replace(self._base[u], wall=wall_label(wall_id), hint="")
            if len(order) == 1:
                out[u] = base
            elif keep_wall and (over := self._over_name(u, universe)):
                out[u] = over
            else:
                out[u] = replace(base, adj=("left", "right")[k]) if len(order) == 2 else replace(base, order=(k + 1, "left"))
        return out

    def _over_name(self, u: str, universe: list[str]) -> Parts | None:
        """``the wall cabinet over the fridge``: for a wall-hung item among several of its kind on the wall, when it hangs
        over one appliance, that appliance is the only one of its kind in the room, and no other unit of the kind in the room
        hangs over it. Said by the appliance's kind alone, so it is true wherever the appliance stands."""
        target = self._over.get(u)
        if target is None or u in self._open or len(self._kind_units(self._rawkind[target])) != 1:
            return None
        if sum(1 for v in self._kind_units(self._rawkind[u]) if target in self._hang.get(v, ())) != 1:
            return None
        return Parts(self._base[u].kind, loc=("over", kind_word(self._rawkind[target])))

    def _first_pass(self, units: list[str], members_of: dict) -> dict[str, Parts] | None:
        """Names that need no landmark: width, then the order along the wall for things that have one."""
        got = self._width_names(units, members_of)
        if got and self._fits(got, members_of):
            return got
        if self._base[units[0]].wall and all(self._item[u].get("wall") in self.walls or u in self._open for u in units):
            walls = {self._item[u]["wall"] for u in units}
            if len(walls) == 1:
                got = self._on_wall_names(units, walls.pop(), keep_wall=True)
                if got and self._fits(got, members_of):
                    return got
        return None

    def _fits(self, got: dict[str, Parts], members_of: dict) -> bool:
        """Unique among themselves, and not a name already taken."""
        singles = [self._render(p) for u, p in got.items() if u not in members_of]
        return len(set(singles)) == len(singles) and not (set(singles) & self._taken)

    def _second_pass(self, units: list[str], members_of: dict) -> None:
        for got in self._ladder(units, members_of):
            if self._fits(got, members_of):
                self._settle([u for u in units if u not in members_of], got)
                return
        # nothing told them apart in a findable way: their order from the west among every unit of the kind
        got = {}
        for u in units:
            order = sorted(self._kind_units(self._rawkind[u]), key=self._key)
            got[u] = replace(self._base[u], loc=None, wall=None, hint="", order=(order.index(u) + 1 if u in order else 1, "west"))
        self._settle([u for u in units if u not in members_of], got)

    def _pool(self, units: list[str]) -> list[str]:
        """Things that can be a landmark: single things with a name of their own, of another kind than these."""
        kinds = {self._rawkind[u] for u in units}
        return [i for i in self._anchors if self._rawkind[i] not in kinds and self._c.get(i)]

    def _ldist(self, u: str, lm: str) -> float:
        """How far u's middle is from a landmark's edge (an opening's span, a piece's footprint)."""
        if lm not in self._geom:
            if lm in self._open:
                geo = self._opening_geo(self._item[lm])
                self._geom[lm] = LineString([geo[0], geo[1]]) if geo else Point(self._c[lm])
            else:
                shape = footprint(self._item[lm], self.walls, self.poly)
                self._geom[lm] = shape if shape is not None else Point(self._c[lm])
        return self._geom[lm].distance(Point(self._c[u]))

    def _lm_candidates(self, u: str, pool: list[str], limit: int = 3) -> list[str]:
        w, c = self._wall.get(u), self._c.get(u)
        if not c:
            return []
        cands = sorted((self._ldist(u, o), o) for o in pool if o != u and (w is None or self._wall.get(o) == w))
        return [o for _, o in cands[:limit]]

    def _side(self, u: str, lm: str) -> str:
        """`left`/`right` of a landmark when both stand on one wall (as you face it), else by compass."""
        c, lc = self._c[u], self._c[lm]
        wid = self._wall.get(lm)
        if wid is not None and self._wall.get(u) == wid:
            right = self._right(wid)
            return "right" if (c[0] - lc[0]) * right[0] + (c[1] - lc[1]) * right[1] > 0 else "left"
        return self._compass8(c[0] - lc[0], c[1] - lc[1])

    def _near_loc(self, u: str, lm: str) -> tuple:
        if self._rawkind[lm] in ("island", "peninsula") and lm not in self._open:
            shape = footprint(self._item[lm], self.walls, self.poly)
            c, ic = self._c[u], self._c[lm]
            if shape is not None:
                x0, y0, x1, y1 = shape.bounds
                dx, dy = c[0] - ic[0], c[1] - ic[1]
                long_x = (x1 - x0) >= (y1 - y0)
                end = abs(dx) / max(x1 - x0, 1e-6) >= abs(dy) / max(y1 - y0, 1e-6)
                return ("end", lm, compass(dx, dy), "end" if end == long_x else "side")
        return ("near", lm)

    def _true_near(self, u: str, lm: str) -> bool:
        """`the chair nearest L` holds only when no other unit of the kind is as near to L (an `at the island's west
        end` holds when no other unit of the kind sits at the same end)."""
        loc = self._near_loc(u, lm)
        others = [v for v in self._kind_units(self._rawkind[u]) if v != u]
        if loc[0] == "end":
            return not any(self._near_loc(v, lm) == loc for v in others)
        d = self._ldist(u, lm)
        return all(self._ldist(v, lm) > d + 1e-9 for v in others)

    def _side_in(self, v: str, lm: str, frame: str) -> str:
        """Which side of L a unit is on, in the phrase's own frame: `left`/`right` along L's wall, or a compass point."""
        c, lc = self._c[v], self._c[lm]
        if frame == "lr":
            right = self._right(self._wall[lm])
            return "right" if (c[0] - lc[0]) * right[0] + (c[1] - lc[1]) * right[1] > 0 else "left"
        return self._compass8(c[0] - lc[0], c[1] - lc[1])

    def _true_side(self, u: str, lm: str) -> bool:
        """`left of L` holds only when no nearer unit of the kind is on that side of L, judged for every unit in the
        phrase's own frame (a unit off the wall still counts as left or right of L)."""
        side, d = self._side(u, lm), self._ldist(u, lm)
        frame = "lr" if side in ("left", "right") else "compass"
        return not any(v != u and self._side_in(v, lm, frame) == side and self._ldist(v, lm) < d
                       for v in self._kind_units(self._rawkind[u]))

    def _lm_options(self, u: str, pool: list[str]) -> list[tuple[str, tuple | None, tuple | None]]:
        """For each landmark near u, nearest first: (landmark, `nearest` place if true, `side` place if true)."""
        out = []
        for lm in self._lm_candidates(u, pool):
            near = self._near_loc(u, lm) if self._true_near(u, lm) else None
            side = ("lm", lm, self._side(u, lm)) if self._true_side(u, lm) else None
            if near or side:
                out.append((lm, near, side))
        return out

    def _ladder(self, units: list[str], members_of: dict):
        """Candidate names for a group of loose things, best first (each is a dict of unit -> Parts)."""
        kw = lambda u: self._base[u]
        pool = self._pool(units)
        got = self._width_names(units, members_of)
        if got:
            yield got
        # a landmark of its own, on the item's own wall when it has one, with a phrase that is true among every unit of the kind
        solo = [u for u in units if u not in members_of]
        opts = {u: self._lm_options(u, pool) for u in solo}
        if solo and all(opts.values()):
            yield from self._landmark_names(solo, opts)
        # their order along the wall they stand against, counted against everything of that kind on it
        walls = {self._wall.get(u) for u in units}
        if len(walls) == 1 and None not in walls:
            got = self._on_wall_names(units, next(iter(walls)), keep_wall=False)
            if got:
                yield got
        if not any(self._wall.get(u) for u in units):
            near = {}
            for u in units:
                if self._c.get(u) and self.walls:
                    near[u] = min(self.walls, key=lambda w: LineString([self.walls[w]["from"], self.walls[w]["to"]]).distance(Point(self._c[u])))
            if len(near) == len(units) and len(set(near.values())) == len(units) and \
                    not any(v not in units for v in self._kind_units(self._rawkind[units[0]])):
                yield {u: replace(kw(u), loc=("nearer", wall_label(near[u]))) for u in units}
        # compass position and order, counted against every unit of the kind (fixtures and objects together)
        raws = {self._rawkind[u] for u in units}
        if len(raws) != 1:
            return
        allu = self._kind_units(next(iter(raws)))
        cs = {u: self._c[u] for u in allu}
        if not all(u in cs for u in units):
            return
        mx = sum(c[0] for c in cs.values()) / len(cs)
        my = sum(c[1] for c in cs.values()) / len(cs)
        tags = {u: self._compass8(c[0] - mx, c[1] - my) if math.dist(c, (mx, my)) > 0.5 else "middle" for u, c in cs.items()}
        if all(list(tags.values()).count(tags[u]) == 1 for u in solo):
            yield {u: replace(kw(u), adj=tags[u]) for u in solo}
        # in a row: order them along the direction they are most spread out in
        spread_y = max(c[1] for c in cs.values()) - min(c[1] for c in cs.values())
        spread_x = max(c[0] for c in cs.values()) - min(c[0] for c in cs.values())
        axis, low, high = (1, "south", "north") if spread_y >= spread_x else (0, "west", "east")
        order = sorted(allu, key=lambda u: (round(cs[u][axis], 1), round(cs[u][1 - axis], 1), u))
        out = {}
        for u in solo:
            k = order.index(u)
            out[u] = (replace(kw(u), adj=f"{low}ernmost") if k == 0 else replace(kw(u), adj=f"{high}ernmost")
                      if k == len(order) - 1 else replace(kw(u), order=(k + 1, low)))
        yield out

    def _landmark_names(self, solo: list[str], opts: dict):
        """Landmark names, trying the nearest landmark first: all `nearest L`, all `<side> of L`, then a mix where only
        one unit is nearest the same landmark; then, whatever is true, the first place nobody before it used."""
        kw = lambda u: self._base[u]
        for r in range(max(len(o) for o in opts.values())):
            row = {u: (opts[u][r] if r < len(opts[u]) else None) for u in solo}
            if not all(row.values()):
                continue
            if all(v[1] for v in row.values()):
                yield {u: replace(kw(u), loc=row[u][1]) for u in solo}
            if all(v[2] for v in row.values()):
                yield {u: replace(kw(u), loc=row[u][2]) for u in solo}
            shared = [v[0] for v in row.values()]
            mixed = {}
            for u in solo:
                v = row[u]
                pick = v[1] if v[1] and shared.count(v[0]) == 1 else (v[2] or v[1])
                if not pick:
                    break
                mixed[u] = replace(kw(u), loc=pick)
            else:
                yield mixed
        used: set[tuple] = set()
        got = {}
        for u in solo:
            pick = next((loc for _, n, sd in opts[u] for loc in (n, sd) if loc and loc not in used), None)
            if pick is None:
                return
            used.add(pick)
            got[u] = replace(kw(u), loc=pick)
        yield got

    # ------------------------------------------------------------------ clusters: where each one is
    def _name_clusters(self, members_of: dict[str, list[str]]) -> None:
        by_kind: dict[str, list[str]] = {}
        for rep in members_of:
            by_kind.setdefault(self._rawkind[rep], []).append(rep)
        for kind, reps in sorted(by_kind.items()):
            reps.sort(key=self._key)
            pool = [i for i in self._anchors if self._rawkind[i] != kind and self._c.get(i)]
            wanted = {r: self._where_candidates(r, kind, reps, pool) for r in reps}
            # two clusters whose best landmark phrase is the same cannot both use it: they use their place instead
            best = {r: self._tail(w[0][1]) for r, w in wanted.items() if w and w[0][0] == "lm"}
            shared = {t for t in best.values() if list(best.values()).count(t) > 1}
            for r in reps:
                cands = [loc for how, loc in wanted[r] if not (how == "lm" and best[r] in shared)]
                self._assign_cluster(r, members_of[r], cands)

    def _where_candidates(self, rep: str, kind: str, reps: list[str], pool: list[str]) -> list[tuple[str, tuple]]:
        """Places for a cluster, best first: a landmark on its wall (any, when it is on no wall) that is true among
        every unit of the kind, then its place on the wall or in the room. Each is (how, loc)."""
        c, w = self._c[rep], self._wall.get(rep)
        out = [("lm", ("lm", o, self._side(rep, o))) for o in self._lm_candidates(rep, pool) if self._true_side(rep, o)]
        if w is not None:
            units = [i for i in self._kind_units(kind) if self._wall.get(i) == w]
            if len(units) <= 1:
                out.append(("place", ("wall", wall_label(w))))
            else:
                place = self._across(w, units)
                order = sorted(units, key=lambda u: (place[u], u))
                out.append(("place", ("spot", order.index(rep) + 1, "left", wall_label(w))))
        else:
            out.append(("place", ("room", self._compass8(*self._rel(c)))))
        # last resort: the order from the west among the units of this kind
        out.append(("place", ("west", sorted(self._kind_units(kind), key=self._key).index(rep) + 1)))
        return out

    def _assign_cluster(self, rep: str, members: list[str], cands: list[tuple]) -> None:
        for loc in cands:
            p = Parts(self._base[rep].kind, cluster=len(members), loc=loc)
            if self._render(p) not in self._taken:
                break
        else:
            k = 2
            while True:                     # never reached with distinct places; keeps every name different regardless
                p = Parts(self._base[rep].kind, cluster=len(members), loc=("west", k))
                if self._render(p) not in self._taken:
                    break
                k += 1
        self._taken.add(self._render(p))
        for m in members:
            self.parts[m] = p

    # ------------------------------------------------------------------ last check
    def _unify(self) -> None:
        """Anything still alike (nothing above could tell them apart): the order from the west."""
        seen: dict[str, list[str]] = {}
        for i, p in self.parts.items():
            if not p.cluster:
                seen.setdefault(self._render(p), []).append(i)
        for text, ids in seen.items():
            if len(ids) > 1:
                for k, i in enumerate(sorted(ids, key=self._key), 1):
                    self.parts[i] = replace(self._base[i], adj=None, width=None, loc=None, order=(k, "west"),
                                            wall=None, hint="")

    def name(self, item_id: str) -> str:
        return self.names[item_id]
