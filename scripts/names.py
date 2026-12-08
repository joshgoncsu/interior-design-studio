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
Rooms are shown by name (``the door to the hall``). A wall hint that repeats the item (``the range ... (behind the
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
              "other": "other fixture"}
ORDINAL = {1: "1st", 2: "2nd", 3: "3rd"}


def kind_word(kind: str) -> str:
    return KIND_WORDS.get(kind, kind.replace("-", " "))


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
        for b, ids in groups.items():
            if len(ids) > 1:
                final.update(self._tell_apart(ids, by_id, parts, base))
        # last guard, for things on the very same spot: say which is the second one there
        seen: dict[str, list[str]] = {}
        for i, n in final.items():
            seen.setdefault(n, []).append(i)
        for n, ids in seen.items():
            for k, i in enumerate(sorted(ids, key=lambda x: self._key(by_id[x]))[1:], 2):
                final[i] = f"{n}, another one at the same spot" if k == 2 else f"{n}, one more at the same spot"
        self.names = final

    def _key(self, item: dict):
        c = self._centre(item) or (0.0, 0.0)
        return (round(c[0], 1), round(c[1], 1), item["id"])

    def _compass8(self, dx: float, dy: float) -> str:
        a = math.degrees(math.atan2(dy, dx)) % 360
        return ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"][int(((a + 22.5) % 360) // 45)]

    def _tell_apart(self, ids: list[str], by_id: dict, parts: dict, base: dict) -> dict[str, str]:
        items = [by_id[i] for i in ids]
        one_wall = all(it.get("wall") in self.walls for it in items) and len({it["wall"] for it in items}) == 1
        # 1. width: only when it is findable on site (3 in or more apart)
        widths = sorted(num(it.get("width")) or 0 for it in items)
        if all(widths) and all(b - a >= 3 for a, b in zip(widths, widths[1:])):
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
        # 3. free things: the nearest landmark, else the nearer wall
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
        if not any(it.get("wall") in self.walls for it in items):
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
        return {}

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
