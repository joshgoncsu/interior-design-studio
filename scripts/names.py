"""One namer per room: a distinct, readable name for every fixture, object and opening, for owner-facing text.

Both the rules checker and the capture checklist use it, so the owner sees one name per thing. Names are built from
kind words, walls and places, never from a scanner label or an ID. Start: kind plus wall (``the base cabinet on wall
W3 (behind the sink)``), or just the kind for a freestanding item. When two things share a name, use what someone
standing in the room can find, in this order:
  1. width, only when every pair differs by 3 in or more (smaller differences are within scan tolerance), in whole
     inches: ``the 36-in tall cabinet``
  2. for things on one wall, their order along it: openings are left or right as you face the wall, fixtures are
     1st, 2nd... from a corner of the wall
  3. for free things, the nearest landmark that has a name of its own: ``the chair nearest the door on wall W4``,
     ``the stool at the island's west end``; else the nearer wall: ``the island nearer wall W2``
  4. else compass position within the group: ``the north-west chair``; three in a row are ``the southernmost chair``,
     ``the chair 2nd from the south``, ``the northernmost chair``.
Items of one kind whose centres are within 6 in are a cluster (one unit a scanner counted twice): named by where it
is, members read ``one of the two storage units left of the fireplace``, and the cluster counts as one item when telling
the others apart. Rooms are shown by name (``the door to the hall``). A wall hint that repeats the item (``the range ... (behind the
range)``) is dropped. ``hints=False`` leaves the wall hints out, for short lines.
"""

from __future__ import annotations

import math
import re

from shapely.geometry import LineString, Point, Polygon

from capture_checklist import compass, footprint, wall_hint, wall_label
from validate import num

KIND_WORDS = {"base-cabinet": "base cabinet", "wall-cabinet": "wall cabinet", "refrigerator": "fridge",
              "tall-cabinet": "tall cabinet", "wall-oven": "wall oven", "wine-cooler": "wine cooler",
              "other": "other fixture", "storage": "storage unit"}
SAME_WALL_IN = 6.0      # a loose item this close to a wall is standing against it
SAME_SPOT_IN = 6.0      # centres this close are one spot
ORDINAL = {1: "1st", 2: "2nd", 3: "3rd"}


def kind_word(kind: str) -> str:
    return KIND_WORDS.get(kind, kind.replace("-", " "))


NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def number_word(n: int) -> str:
    return NUMBER_WORDS[n] if n < len(NUMBER_WORDS) else str(n)


def plural(word: str) -> str:
    return word + ("es" if word.endswith(("s", "sh", "ch", "x")) else "s")


def ordinal(n: int) -> str:
    return ORDINAL.get(n, f"{n}th")


class Namer:
    def __init__(self, room: dict, rooms: dict[str, dict] | None = None, hints: bool = True):
        self.room, self.rooms, self.hints = room, rooms or {}, hints
        self.poly = Polygon(room["polygon"])
        self.walls = {w["id"]: w for w in room.get("walls", [])}
        self.openings = room.get("openings", [])
        self.fixtures = room.get("fixtures", [])
        self.objects = room.get("objects", [])
        self.names: dict[str, str] = {}
        self._build()

    # ------------------------------------------------------------------ geometry helpers
    def _centre(self, item: dict) -> tuple[float, float] | None:
        if "width" in item and item.get("wall") is not None and "offset" in item and item in self.openings:
            geo = self._opening_geo(item)
            return None if geo is None else ((geo[0][0] + geo[1][0]) / 2, (geo[0][1] + geo[1][1]) / 2)
        shape = footprint(item, self.walls, self.poly) if item not in self.openings else None
        return (shape.centroid.x, shape.centroid.y) if shape is not None else None

    def _opening_geo(self, o: dict):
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
        n = (-u[1], u[0])
        if not self.poly.contains(Point(mid[0] + n[0] * 2, mid[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        return near, far, u, n

    def _along(self, item: dict) -> float:
        wall = self.walls[item["wall"]]
        (ax, ay), (bx, by) = wall["from"], wall["to"]
        c = self._centre(item)
        length = math.hypot(bx - ax, by - ay)
        return ((c[0] - ax) * (bx - ax) + (c[1] - ay) * (by - ay)) / length if c else 0.0

    def _nearest_wall(self, item: dict) -> str | None:
        c = self._centre(item)
        if c is None or not self.walls:
            return None
        return min(self.walls, key=lambda w: LineString([self.walls[w]["from"], self.walls[w]["to"]]).distance(Point(c)))

    def _wall_of(self, item: dict) -> str | None:
        """The wall an item is on: its own, or (for a loose item) the wall its back is within 6 in of."""
        if item.get("wall") in self.walls:
            return item["wall"]
        if item in self.openings or not self.walls:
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

    def _right(self, wall_id: str, point: tuple[float, float]) -> tuple[float, float]:
        """The right-hand direction of someone facing the wall (the room's inward normal, turned)."""
        (ax, ay), (bx, by) = self.walls[wall_id]["from"], self.walls[wall_id]["to"]
        length = math.hypot(bx - ax, by - ay)
        n = (-(by - ay) / length, (bx - ax) / length)
        if not self.poly.contains(Point(point[0] + n[0] * 2, point[1] + n[1] * 2)):
            n = (-n[0], -n[1])
        return (-n[1], n[0])

    def _room_name(self, room_id: str) -> str:
        other = self.rooms.get(room_id)
        return (other["name"].lower() if other and other.get("name") else room_id.replace("-", " "))

    # ------------------------------------------------------------------ names
    def _parts(self, item: dict) -> tuple[str, str]:
        """(kind words, the rest after them) for an item."""
        if item in self.openings:
            kw, to = item["kind"], item.get("to")
            where = ""
            if item["kind"] != "window" and to:
                where = " to the outside" if to == "exterior" else f" to the {self._room_name(to)}"
            return kw, f"{where} on {self._wall(item['wall'], kw)}"
        kw = kind_word(item["kind"])
        if item.get("wall") in self.walls:
            return kw, f" on {self._wall(item['wall'], kw, item['kind'])}"
        return kw, ""

    def _wall(self, wall_id: str, kw: str, kind: str = "") -> str:
        hint = wall_hint(wall_id, self.fixtures, self.openings, self.walls) if self.hints else ""
        words = {kw, kw.split()[-1], kind_word(kind) if kind else kw, "fridge" if kind == "refrigerator" else kw}
        if hint and any(w and w in hint for w in words):
            hint = ""                       # don't repeat the item inside its own hint
        return f"wall {wall_label(wall_id)}{hint}"

    def _build(self) -> None:
        things = [(o["id"], o) for o in self.openings] + [(f["id"], f) for f in self.fixtures] + \
                 [(o["id"], o) for o in self.objects]
        parts = {i: self._parts(it) for i, it in things}
        by_id = dict(things)
        base = {i: f"the {kw}{rest}" for i, (kw, rest) in parts.items()}
        final = dict(base)
        groups: dict[str, list[str]] = {}
        for i, b in base.items():
            groups.setdefault(b, []).append(i)
        self.clusters: dict[str, list[str]] = {}          # id -> every id at the same spot (itself included)
        self.cluster_where: dict[str, str] = {}           # id -> where that spot is ("left of the fireplace")
        taken: set[str] = set()
        for b, ids in groups.items():
            if len(ids) < 2:
                continue
            clusters = self._clusters(ids, by_id)
            reps = [c[0] for c in clusters]
            named = {}
            if len(reps) > 1:
                named = self._tell_apart(reps, by_id, parts, base, skip_width=any(len(c) > 1 for c in clusters))
            for c in clusters:
                rep = c[0]
                if len(c) == 1:
                    if rep in named:
                        final[rep] = named[rep]
                    continue
                kw = parts[rep][0]
                where = self._where(rep, by_id, parts, base, named.get(rep), set(ids), taken)
                taken.add(where)
                for i in c:
                    self.clusters[i], self.cluster_where[i] = c, where
                    final[i] = f"one of the {number_word(len(c))} {plural(kw)} {where}"
        # anything still alike (items that nothing could tell apart): the order from the west, then the south
        seen: dict[str, list[str]] = {}
        for i, n in final.items():
            seen.setdefault(n, []).append(i)
        for n, ids in seen.items():
            if len(ids) > 1 and not n.startswith("one of the"):
                for k, i in enumerate(sorted(ids, key=lambda x: self._key(by_id[x])), 1):
                    final[i] = f"{n}, {ordinal(k)} from the west"
        self.names = final

    def _clusters(self, ids: list[str], by_id: dict) -> list[list[str]]:
        """Items whose centres are within SAME_SPOT_IN of each other (one unit a scanner counted twice), each cluster
        listed with the member nearest its middle first."""
        cs = {i: self._centre(by_id[i]) for i in ids}
        parent = {i: i for i in ids}

        def find(i):
            while parent[i] != i:
                i = parent[i]
            return i
        for x in ids:
            for y in ids:
                if x < y and cs[x] and cs[y] and math.dist(cs[x], cs[y]) < SAME_SPOT_IN and by_id[x] not in self.openings:
                    parent[find(x)] = find(y)
        out: dict[str, list[str]] = {}
        for i in ids:
            out.setdefault(find(i), []).append(i)
        result = []
        for members in out.values():
            members.sort()
            if len(members) > 1 and all(cs[m] for m in members):
                mx = sum(cs[m][0] for m in members) / len(members)
                my = sum(cs[m][1] for m in members) / len(members)
                members.sort(key=lambda m: (math.dist(cs[m], (mx, my)), m))
            result.append(members)
        return sorted(result, key=lambda c: c[0])

    def _where(self, rep: str, by_id: dict, parts: dict, base: dict, named: str | None, group: set, taken: set) -> str:
        """Where a cluster's spot is, in words that complete 'two storage units ...': beside the nearest named fixture
        or object on its wall (else anywhere), as long as no other cluster says the same; else from the name the
        group's ladder gave it."""
        kw = parts[rep][0]
        opening_ids = {o["id"] for o in self.openings}
        unique = {i: n for i, n in base.items() if list(base.values()).count(n) == 1 and self._centre(by_id[i])
                  and i not in group and i not in opening_ids}
        c = self._centre(by_id[rep])
        if unique and c:
            wid = self._wall_of(by_id[rep])
            on_wall = {i: n for i, n in unique.items() if wid is not None and self._wall_of(by_id[i]) == wid}
            pool = on_wall or unique
            lm = min(pool, key=lambda o: math.dist(c, self._centre(by_id[o])))
            where = self._side_of(by_id[rep], lm, by_id, base)
            if where not in taken:
                return where
        if named:
            return re.sub(rf"^the (?:{re.escape(kw)} |(?:[\w-]+ ){re.escape(kw)} )", "", named)
        return f"in the {self._compass8(*self._rel(c))} of the room" if c else "here"

    def _same_spot(self, x: str, y: str, by_id: dict) -> bool:
        cx, cy = self._centre(by_id[x]), self._centre(by_id[y])
        return bool(cx and cy and math.dist(cx, cy) < SAME_SPOT_IN)

    def _rel(self, c: tuple[float, float]) -> tuple[float, float]:
        mid = self.poly.centroid
        return c[0] - mid.x, c[1] - mid.y

    def _key(self, item: dict):
        c = self._centre(item) or (0.0, 0.0)
        return (round(c[0], 1), round(c[1], 1), item["id"])

    def _compass8(self, dx: float, dy: float) -> str:
        a = math.degrees(math.atan2(dy, dx)) % 360
        return ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"][int(((a + 22.5) % 360) // 45)]

    def _tell_apart(self, ids: list[str], by_id: dict, parts: dict, base: dict, skip_width: bool = False) -> dict[str, str]:
        items = [by_id[i] for i in ids]
        one_wall = all(it.get("wall") in self.walls for it in items) and len({it["wall"] for it in items}) == 1
        # 1. width: only when it is findable on site (3 in or more apart)
        widths = sorted(num(it.get("width")) or 0 for it in items)
        if not skip_width and all(widths) and all(b - a >= 3 for a, b in zip(widths, widths[1:])):
            return {i: f"the {round(num(by_id[i].get('width')))}-in {parts[i][0]}{parts[i][1]}" for i in ids}
        # 2. order along the wall
        if one_wall:
            if items[0] in self.openings:
                geo = {it["id"]: self._opening_geo(it) for it in items}
                if all(geo.values()):
                    n = geo[ids[0]][3]
                    right = (-n[1], n[0])
                    order = sorted(items, key=lambda it: (geo[it["id"]][0][0] * right[0] + geo[it["id"]][0][1] * right[1], it["id"]))
                    if len(items) == 2:
                        tag = {0: "the left one", 1: "the right one"}
                        return {it["id"]: f"{base[it['id']]}, {tag[k]} as you face the wall" for k, it in enumerate(order)}
                    return {it["id"]: f"{base[it['id']]}, {ordinal(k + 1)} from the left as you face the wall"
                            for k, it in enumerate(order)}
            wall = self.walls[items[0]["wall"]]
            ends = [o for o in self.walls.values() if o["id"] != wall["id"] and
                    any(math.dist(wall["from"], p) < 1 for p in (o["from"], o["to"]))]
            end = f"the corner with wall {wall_label(ends[0]['id'])}" if ends else "the start of the wall"
            order = sorted(items, key=lambda it: (self._along(it), it["id"]))
            return {it["id"]: f"{base[it['id']]}, {ordinal(k + 1)} from {end}" for k, it in enumerate(order)}
        # 3. free things: the nearest landmark (with its side when several share one), then their order along the wall
        unique = {i: n for i, n in base.items() if list(base.values()).count(n) == 1 and self._centre(by_id[i])}
        lm: dict[str, str | None] = {}
        for it in items:
            c = self._centre(it)
            cands = [(math.dist(c, self._centre(by_id[o])), o) for o in unique if c and o != it["id"]]
            lm[it["id"]] = min(cands)[1] if cands else None
        if None not in lm.values():
            named = {i: self._near(parts[i][0], by_id[i], lm[i], by_id, base) for i in ids}
            if len(set(named.values())) == len(named):
                return named
            sided = {i: self._beside(parts[i][0], by_id[i], lm[i], by_id, base) for i in ids}
            if len(set(sided.values())) == len(sided):
                return sided
            # a landmark only one item is nearest to names it plainly; items sharing one say which side they are on
            shared = [lm[i] for i in ids]
            mixed = {i: named[i] if shared.count(lm[i]) == 1 else sided[i] for i in ids}
            if len(set(mixed.values())) == len(mixed):
                return mixed
        walls = {self._wall_of(it) for it in items}
        if len(walls) == 1 and None not in walls:
            wid = walls.pop()
            cs = {it["id"]: self._centre(it) for it in items}
            if all(cs.values()):
                right = self._right(wid, next(iter(cs.values())))
                order = sorted(items, key=lambda it: (round(cs[it["id"]][0] * right[0] + cs[it["id"]][1] * right[1], 1), it["id"]))
                where = f"on wall {wall_label(wid)}"
                if len(order) == 2:
                    return {it["id"]: f"the {side} {parts[it['id']][0]} {where}" for side, it in zip(("left", "right"), order)}
                return {it["id"]: f"the {ordinal(k + 1)} {parts[it['id']][0]} from the left {where}" for k, it in enumerate(order)}
        if not any(self._wall_of(it) for it in items):
            near = {it["id"]: self._nearest_wall(it) for it in items}
            if None not in near.values() and len(set(near.values())) == len(items):
                return {i: f"the {parts[i][0]} nearer wall {wall_label(near[i])}" for i in ids}
        # 4. compass position within the group
        cs = {it["id"]: self._centre(it) for it in items}
        if all(cs.values()):
            mx = sum(c[0] for c in cs.values()) / len(cs)
            my = sum(c[1] for c in cs.values()) / len(cs)
            tags = {i: self._compass8(c[0] - mx, c[1] - my) if math.dist(c, (mx, my)) > 0.5 else "middle" for i, c in cs.items()}
            if len(set(tags.values())) == len(tags):
                return {i: f"the {tags[i]} {parts[i][0]}" if tags[i] != "middle" else f"the middle {parts[i][0]}" for i in ids}
            # still alike (three in a row): order them along the direction they are most spread out in
            spread_y = max(c[1] for c in cs.values()) - min(c[1] for c in cs.values())
            spread_x = max(c[0] for c in cs.values()) - min(c[0] for c in cs.values())
            axis, low, high = (1, "south", "north") if spread_y >= spread_x else (0, "west", "east")
            order = sorted(items, key=lambda it: (round(cs[it["id"]][axis], 1), it["id"]))
            if len({round(cs[it["id"]][axis], 1) for it in items}) == len(items):
                out = {}
                for k, it in enumerate(order):
                    kw = parts[it["id"]][0]
                    out[it["id"]] = (f"the {low}ernmost {kw}" if k == 0 else f"the {high}ernmost {kw}" if k == len(order) - 1
                                     else f"the {kw} {ordinal(k + 1)} from the {low}")
                return out
            # equal along that direction: the other one breaks the tie, so far-apart things never end up "at one spot"
            other = 1 - axis
            order = sorted(items, key=lambda it: (round(cs[it["id"]][axis], 1), round(cs[it["id"]][other], 1), it["id"]))
            if len({(round(cs[it["id"]][axis], 1), round(cs[it["id"]][other], 1)) for it in items}) == len(items) and \
                    not any(math.dist(cs[a["id"]], cs[b["id"]]) < SAME_SPOT_IN for a in items for b in items if a is not b):
                return {it["id"]: f"the {parts[it['id']][0]} {ordinal(k + 1)} from the {low}" for k, it in enumerate(order)}
        return {}

    def _side_of(self, item: dict, lm_id: str, by_id: dict, base: dict) -> str:
        """`left of the fireplace`: which side of the landmark, as you face its wall, else by compass."""
        lm = by_id[lm_id]
        name = re.sub(r" on wall \S+", "", re.sub(r" [(].*?[)]", "", base[lm_id]))
        c, lc = self._centre(item), self._centre(lm)
        wid = self._wall_of(lm)
        if wid is not None:
            right = self._right(wid, lc)
            side = "right" if (c[0] - lc[0]) * right[0] + (c[1] - lc[1]) * right[1] > 0 else "left"
            return f"{side} of {name}"
        return f"{self._compass8(c[0] - lc[0], c[1] - lc[1])} of {name}"

    def _beside(self, kw: str, item: dict, lm_id: str, by_id: dict, base: dict) -> str:
        """`the storage unit left of the fireplace`."""
        return f"the {kw} {self._side_of(item, lm_id, by_id, base)}"

    def _near(self, kw: str, item: dict, lm_id: str, by_id: dict, base: dict) -> str:
        lm = by_id[lm_id]
        if lm["kind"] in ("island", "peninsula") and lm_id not in self.openings:
            shape = footprint(lm, self.walls, self.poly)
            c, ic = self._centre(item), self._centre(lm)
            if shape is not None and c and ic:
                x0, y0, x1, y1 = shape.bounds
                dx, dy = c[0] - ic[0], c[1] - ic[1]
                long_x = (x1 - x0) >= (y1 - y0)
                end = abs(dx) / max(x1 - x0, 1e-6) >= abs(dy) / max(y1 - y0, 1e-6)
                side = compass(dx, dy)
                return f"the {kw} at the island's {side} {'end' if (end == long_x) else 'side'}"
        return f"the {kw} nearest {re.sub(r' [(].*?[)]', '', base[lm_id])}"

    def name(self, item_id: str) -> str:
        return self.names[item_id]
