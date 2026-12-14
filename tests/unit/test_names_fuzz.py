"""A standing fuzz for the namer: random synthetic rooms with duplicate kinds, clusters, chains, landmarks on several
walls and many doors. Fixed seeds, so a failure is reproducible: the message carries the seed."""
import math
import random
import re

import pytest

from shapely.geometry import Polygon

from names import Namer, kind_word

W, H = 240, 200
WALLS = [{"id": "r-w1", "from": [0, 0], "to": [W, 0]}, {"id": "r-w2", "from": [W, 0], "to": [W, H]},
         {"id": "r-w3", "from": [W, H], "to": [0, H]}, {"id": "r-w4", "from": [0, H], "to": [0, 0]}]
LENGTH = {"r-w1": W, "r-w3": W, "r-w2": H, "r-w4": H}
OBJECT_KINDS = ["storage", "chair", "stool", "sofa", "table", "lamp", "counter", "refrigerator", "other"]   # the last three are also fixture kinds
FIXTURE_KINDS = ["base-cabinet", "tall-cabinet", "wall-cabinet", "fireplace", "sink", "counter", "other", "refrigerator"]   # schema kinds
ROOMS = {"r": {"id": "r", "name": "Room"}, "hall": {"id": "hall", "name": "Hall"}, "dining": {"id": "dining", "name": "Dining room"}}


def random_room(rng: random.Random) -> dict:
    openings = []
    for k in range(rng.randint(0, 8)):                               # many doors, on several walls
        wall = rng.choice(WALLS)["id"]
        o = {"id": f"r-op{k}", "kind": rng.choice(["door", "door", "window", "passage"]), "wall": wall,
             "offset": rng.randint(5, LENGTH[wall] - 45), "width": rng.choice([30, 32, 36]), "to": rng.choice(["hall", "exterior", "dining", None])}
        if o["to"] is None:
            del o["to"]
        openings.append(o)
    fixtures = []
    for k in range(rng.randint(0, 6)):
        wall = rng.choice(WALLS)["id"]
        fixtures.append({"id": f"r-fx{k}", "kind": rng.choice(FIXTURE_KINDS), "wall": wall, "offset": rng.randint(0, LENGTH[wall] - 40),
                         "width": rng.choice([24, 30, 36, 40]), "depth": 24, "height": 36, "label": f"ScanFx{k}"})
    objects = []
    kind = rng.choice(OBJECT_KINDS)
    for k in range(rng.randint(3, 10)):
        roll = rng.random()
        if objects and roll < 0.30:                                  # a scanner duplicate beside an existing one
            b = rng.choice(objects)
            x, y, kk = b["position"][0] + rng.uniform(-3, 3), b["position"][1] + rng.uniform(-3, 3), b["kind"]
        elif objects and roll < 0.45:                                # a chain, each box 5.9 in from the last
            b = objects[-1]
            x, y, kk = b["position"][0] + 5.9, b["position"][1], b["kind"]
        elif roll < 0.60:                                            # against a wall
            x, y = rng.choice([(rng.uniform(8, W - 8), rng.choice([8, H - 8])), (rng.choice([8, W - 8]), rng.uniform(8, H - 8))])
            kk = kind
        else:
            x, y, kk = rng.uniform(15, W - 15), rng.uniform(15, H - 15), kind if rng.random() < 0.7 else rng.choice(OBJECT_KINDS)
        objects.append({"id": f"r-ob{k}", "kind": kk, "position": [round(x, 1), round(y, 1)], "width": rng.choice([14, 16, 18, 20, 30]),
                        "depth": rng.choice([14, 16, 20]), "height": 30, "label": f"ScanObj{k}"})
    return {"id": "r", "name": "Room", "polygon": [[0, 0], [W, 0], [W, H], [0, H]], "walls": WALLS, "openings": openings,
            "fixtures": fixtures, "objects": objects}


def clockwise(room: dict) -> dict:
    """The same room with its outline and every wall listed the other way round (offsets measured from the new start)."""
    flip = {w["id"]: w for w in room["walls"]}
    out = {**room, "polygon": room["polygon"][::-1],
           "walls": [{**w, "from": w["to"], "to": w["from"]} for w in room["walls"]]}
    for key in ("openings", "fixtures"):
        out[key] = []
        for it in room[key]:
            if it.get("wall") in flip and "offset" in it:
                w = flip[it["wall"]]
                length = math.dist(w["from"], w["to"])
                it = {**it, "offset": length - it["offset"] - it["width"]}
            out[key].append(it)
    return out


def mirrored(room: dict) -> dict:
    """The room reflected left to right (west becomes east)."""
    mx = lambda p: [W - p[0], p[1]]
    out = {**room, "polygon": [mx(p) for p in room["polygon"]],
           "walls": [{**w, "from": mx(w["from"]), "to": mx(w["to"])} for w in room["walls"]]}
    out["objects"] = [{**o, "position": mx(o["position"])} for o in room["objects"]]
    return out


def semantic_checks(n: Namer, room: dict, where: str) -> None:
    """What a name says is true of every unit of that kind in the room (fixtures and objects together)."""
    ids = [e["id"] for k in ("openings", "fixtures", "objects") for e in room[k]]
    raw = {e["id"]: e["kind"] for k in ("openings", "fixtures", "objects") for e in room[k]}
    opening = {e["id"] for e in room["openings"]}
    units = lambda kind: [i for i in ids if i not in opening and raw[i] == kind and n._c.get(i) and n._rep.get(i, i) == i]
    cx, cy = sum(p[0] for p in room["polygon"]) / 4, sum(p[1] for p in room["polygon"]) / 4

    def right_of(wall_id):                      # as you face the wall from inside the room, found without the namer
        w = next(w for w in room["walls"] if w["id"] == wall_id)
        (ax, ay), (bx, by) = w["from"], w["to"]
        L = math.hypot(bx - ax, by - ay)
        nx, ny = -(by - ay) / L, (bx - ax) / L
        if (cx - (ax + bx) / 2) * nx + (cy - (ay + by) / 2) * ny < 0:
            nx, ny = -nx, -ny
        return (-ny, nx)
    for i in ids:
        p, name = n.parts[i], n.names[i]
        if i in opening:
            if p.adj in ("left", "right") or (p.order and p.order[1] == "left"):
                base = n._base[i]
                mates = [o for o in opening if room_item(room, o)["wall"] == room_item(room, i)["wall"] and n._base[o].kind == base.kind
                         and (not base.to or n._base[o].to == base.to)]
                r = right_of(room_item(room, i)["wall"])
                order = sorted(mates, key=lambda o: (round(n._c[o][0] * r[0] + n._c[o][1] * r[1], 1), o))
                k = order.index(i)
                want = (("left", "right")[k],) if len(order) == 2 else (None,)
                assert (p.adj == want[0]) if len(order) == 2 else (p.order == (k + 1, "left")), (where, name, [n.names[o] for o in order])
            continue
        rep = n._rep.get(i, i)
        loc = p.loc
        if loc and loc[0] == "near":
            assert all(n._ldist(v, loc[1]) > n._ldist(rep, loc[1]) for v in units(raw[i]) if v != rep), (where, name)
        if loc and loc[0] == "end":
            assert not any(n._near_loc(v, loc[1]) == loc for v in units(raw[i]) if v != rep), (where, name)
        if loc and loc[0] == "lm":
            side, d, lm = loc[2], n._ldist(rep, loc[1]), loc[1]
            lc = n._c[lm]

            def side_of(v):                       # in the phrase's own frame, found without the namer
                dx, dy = n._c[v][0] - lc[0], n._c[v][1] - lc[1]
                if side in ("left", "right"):
                    r = right_of(n.wall_of(lm))
                    return "right" if dx * r[0] + dy * r[1] > 0 else "left"
                ang = math.degrees(math.atan2(dy, dx)) % 360
                return ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"][int((ang + 22.5) // 45) % 8]
            assert side_of(rep) == side, (where, name)
            assert not any(v != rep and side_of(v) == side and n._ldist(v, lm) < d for v in units(raw[i])), (where, name)
        wall = n.wall_of(i)
        if wall and (p.adj in ("left", "right") or (p.order and p.order[1] == "left")):
            mates = [v for v in units(raw[i]) if n.wall_of(v) == wall]
            r = right_of(wall)
            order = sorted(mates, key=lambda v: (round(n._c[v][0] * r[0] + n._c[v][1] * r[1], 1), v))
            k = order.index(rep)
            assert (p.adj == ("left", "right")[k]) if len(order) == 2 else (p.order == (k + 1, "left")), (where, name)
        allu = units(raw[i])
        if not (p.adj or p.order or p.loc or p.width or p.cluster):   # a plain name: nothing else of its kind it could mean
            others = [v for v in allu if v != rep]
            if p.wall:
                assert not [v for v in others if n.wall_of(v) == wall], (where, name)
            else:
                assert not others, (where, name)
        if p.adj in ("north", "south", "east", "west", "north-east", "north-west", "south-east", "south-west", "middle"):
            mx = sum(n._c[v][0] for v in allu) / len(allu)
            my = sum(n._c[v][1] for v in allu) / len(allu)
            tags = [n._compass8(n._c[v][0] - mx, n._c[v][1] - my) if math.dist(n._c[v], (mx, my)) > 0.5 else "middle" for v in allu]
            assert tags.count(p.adj) == 1 and tags[allu.index(rep)] == p.adj, (where, name)
        if (p.adj and p.adj.endswith("ernmost")) or (p.order and p.order[1] in ("south", "west")):
            sy = max(n._c[v][1] for v in allu) - min(n._c[v][1] for v in allu)
            sx = max(n._c[v][0] for v in allu) - min(n._c[v][0] for v in allu)
            axis = 1 if sy >= sx else 0
            order = sorted(allu, key=lambda v: (round(n._c[v][axis], 1), round(n._c[v][1 - axis], 1), v))
            k = order.index(rep)
            if p.adj and p.adj.endswith("ernmost"):
                assert (p.adj, k) in ((("southernmost" if axis else "westernmost"), 0), (("northernmost" if axis else "easternmost"), len(order) - 1)), (where, name)
            elif p.order[1] in ("south", "west"):
                low = "south" if axis else "west"
                if p.order[1] == low:
                    assert p.order[0] == k + 1, (where, name)
                else:                                   # the last resort: order from the west, whatever the spread
                    west = sorted(allu, key=n._key)
                    assert p.order[0] == west.index(rep) + 1, (where, name)


def room_item(room: dict, item_id: str) -> dict:
    return next(e for k in ("openings", "fixtures", "objects") for e in room[k] if e["id"] == item_id)


def check_room(room: dict, seed: int) -> None:
    for hints in (True, False):
        n = Namer(room, ROOMS, hints=hints)
        ids = [e["id"] for k in ("openings", "fixtures", "objects") for e in room[k]]
        where = f"seed {seed}, hints {hints}"
        assert set(n.names) == set(ids), where
        # unique, except the members of one cluster, which share their cluster's name
        by_name: dict[str, set] = {}
        for i in ids:
            by_name.setdefault(n.names[i], set()).add(tuple(n.clusters.get(i, [i])))
        shared = {name: g for name, g in by_name.items() if len(g) > 1}
        assert not shared, f"{where}: names shared by different things: {sorted(shared)}"
        centres = {i: n._c.get(i) for i in ids}
        for i in ids:
            name = n.names[i]
            assert not re.search(r"\br-(ob|fx|op)\d|Scan|RoomPlan", name), (where, name)
            assert not re.search(r"\d(st|nd|rd|th) of \d|\(\d", name), (where, name)
            assert "," not in name and name.count("(") <= 1 and "))" not in name, (where, name)
            assert not re.search(r"\b(\w+) \1\b|\bthe the\b|units the\b|unit the\b", name), (where, name)
            assert name.count("one of the") <= 1 and (not name.startswith("one of the") or name.startswith("one of the ")), (where, name)
            assert name.startswith(("the ", "one of the ")), (where, name)
            if name.startswith("one of the"):
                members = n.clusters[i]
                size = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
                word = name.split()[3]
                assert size.get(word, word if not word.isdigit() else int(word)) == len(members), (where, name, members)
                span = max(math.dist(centres[a], centres[b]) for a in members for b in members)
                assert span <= 6.0 + 1e-6, (where, name, span)            # a chain is not a cluster
                assert len({next(e for k in ("fixtures", "objects") for e in room[k] if e["id"] == m)["kind"] for m in members}) == 1
            loc = n.parts[i].loc
            if loc and loc[0] in ("lm", "near", "end") and n.wall_of(i) is not None:
                assert n.wall_of(loc[1]) == n.wall_of(i), f"{where}: {name} uses a landmark on another wall"
            if loc and loc[0] in ("lm", "near", "end"):
                lm_text = n._lm(loc[1])
                assert lm_text in name and not lm_text.endswith(")"), (where, name, lm_text)
                assert n.names[loc[1]].startswith(lm_text) or lm_text in n.names[loc[1]].replace(" (", " "), (where, name, lm_text)
        semantic_checks(n, room, where)


def run(seeds) -> None:
    for seed in seeds:
        room = random_room(random.Random(seed))
        check_room(room, seed)
        cw = clockwise(room)
        check_room(cw, f"{seed} clockwise")
        for hints in (True, False):                          # the same room listed the other way round: the same names
            assert Namer(room, ROOMS, hints=hints).names == Namer(cw, ROOMS, hints=hints).names, f"seed {seed}: clockwise names differ"
        check_room(mirrored(room), f"{seed} mirrored")


HUNG_KINDS = ["wall-cabinet", "wall-cabinet", "hood", "microwave"]
APPLIANCES = ["range", "cooktop", "refrigerator"]


def random_hung_room(rng: random.Random) -> dict:
    """A random room (as above) with appliances along its walls and wall-hung items hung over them or beside them."""
    room = random_room(rng)
    for k in range(rng.randint(1, 3)):
        wall = rng.choice(WALLS)["id"]
        room["fixtures"].append({"id": f"r-ap{k}", "kind": rng.choice(APPLIANCES), "wall": wall,
                                 "offset": rng.randint(0, LENGTH[wall] - 40), "width": rng.choice([30, 36]), "depth": 26, "height": 36})
    apps = [f for f in room["fixtures"] if f["kind"] in APPLIANCES]
    for k in range(rng.randint(2, 6)):
        a = rng.choice(apps)
        room["fixtures"].append({"id": f"r-hg{k}", "kind": rng.choice(HUNG_KINDS), "wall": a["wall"],
                                 "offset": max(0, a["offset"] + rng.randint(-14, 14)), "width": rng.choice([18, 24, 30, 36]),
                                 "depth": 12, "height": 24, "mount_height": rng.choice([54, 60, 66])})
    return room


def over_checks(room: dict, n: Namer, where: str) -> int:
    """A name that says `over the X` is true: the item hangs over exactly one fridge, range or cooktop (more than half its
    footprint), that is the only one of its kind in the room, and no other unit of its kind on the wall hangs over it."""
    from capture_checklist import footprint
    poly = Polygon(room["polygon"])
    walls = {w["id"]: w for w in room["walls"]}
    shapes = {f["id"]: footprint(f, walls, poly) for f in room["fixtures"]}
    said = 0
    for f in room["fixtures"]:
        loc = n.parts[f["id"]].loc
        if not (loc and loc[0] == "over"):
            continue
        said += 1
        mine = shapes[f["id"]]
        hits = [o for o in room["fixtures"] if o["kind"] in APPLIANCES and o["id"] != f["id"]
                and shapes[o["id"]].intersection(mine).area > 0.5 * mine.area]
        assert len(hits) == 1 and loc[1] == kind_word(hits[0]["kind"]), (where, n.names[f["id"]], hits)
        assert sum(1 for o in room["fixtures"] + room["objects"] if o["kind"] == hits[0]["kind"]) == 1, (where, n.names[f["id"]])
        same = [o for o in room["fixtures"] if o["kind"] == f["kind"] and o["wall"] == f["wall"] and o["id"] != f["id"]]
        assert same and not any(shapes[o["id"]].intersection(shapes[hits[0]["id"]]).area > 0.5 * shapes[o["id"]].area for o in same), (where, n.names[f["id"]])
        assert n.names[f["id"]] == f"the {kind_word(f['kind'])} over the {loc[1]}", (where, n.names[f["id"]])
    return said


def test_wall_hung_items_over_appliances_get_unique_true_names():
    said = 0
    for seed in range(40000, 40300):
        room = random_hung_room(random.Random(seed))
        check_room(room, seed)
        for hints in (True, False):
            said += over_checks(room, Namer(room, ROOMS, hints=hints), f"seed {seed}, hints {hints}")
        cw = clockwise(room)
        check_room(cw, f"{seed} clockwise")
        assert Namer(room, ROOMS).names == Namer(cw, ROOMS).names, f"seed {seed}: clockwise names differ"
        check_room(mirrored(room), f"{seed} mirrored")
    assert said > 20            # the rule is exercised, not just allowed


def test_random_rooms_get_unique_honest_names_with_landmarks_on_the_items_own_wall():
    run(range(20260, 20400))


@pytest.mark.slow
def test_many_more_random_rooms():
    run(range(30000, 31500))
