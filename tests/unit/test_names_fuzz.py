"""A standing fuzz for the namer: random synthetic rooms with duplicate kinds, clusters, chains, landmarks on several
walls and many doors. Fixed seeds, so a failure is reproducible: the message carries the seed."""
import math
import random
import re

import pytest

from names import Namer

W, H = 240, 200
WALLS = [{"id": "r-w1", "from": [0, 0], "to": [W, 0]}, {"id": "r-w2", "from": [W, 0], "to": [W, H]},
         {"id": "r-w3", "from": [W, H], "to": [0, H]}, {"id": "r-w4", "from": [0, H], "to": [0, 0]}]
LENGTH = {"r-w1": W, "r-w3": W, "r-w2": H, "r-w4": H}
OBJECT_KINDS = ["storage", "chair", "stool", "sofa", "table", "lamp"]
FIXTURE_KINDS = ["base-cabinet", "tall-cabinet", "wall-cabinet", "fireplace", "sink"]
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


def run(seeds) -> None:
    for seed in seeds:
        check_room(random_room(random.Random(seed)), seed)


def test_random_rooms_get_unique_honest_names_with_landmarks_on_the_items_own_wall():
    run(range(20260, 20660))


@pytest.mark.slow
def test_many_more_random_rooms():
    run(range(30000, 34000))
