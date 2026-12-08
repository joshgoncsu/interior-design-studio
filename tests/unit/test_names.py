"""The namer's rules on small synthetic rooms (a 240 x 200 in rectangle; walls r-w1 south, r-w2 east, r-w3 north, r-w4 west)."""
import re

import pytest

from names import Namer
from test_names_fuzz import ROOMS, WALLS


def room(openings=(), fixtures=(), objects=()):
    return {"id": "r", "name": "Room", "polygon": [[0, 0], [240, 0], [240, 200], [0, 200]], "walls": WALLS,
            "openings": list(openings), "fixtures": list(fixtures), "objects": list(objects)}


def door(i, wall, off, w=32, to="hall", kind="door"):
    return {"id": i, "kind": kind, "wall": wall, "offset": off, "width": w, "to": to}


def fix(i, kind, wall, off, w=30, d=24):
    return {"id": i, "kind": kind, "wall": wall, "offset": off, "width": w, "depth": d, "height": 36}


def obj(i, kind, x, y, w=20, d=16, **kw):
    return {"id": i, "kind": kind, "position": [x, y], "width": w, "depth": d, "height": 30, **kw}


def names(r, hints=True):
    return Namer(r, ROOMS, hints=hints).names


def test_names_for_a_room_with_a_fireplace_two_doors_chairs_and_base_cabinets():
    r = room(
        openings=[door("d1", "r-w1", 20), door("d2", "r-w1", 120), door("w", "r-w3", 20, kind="window", to="exterior")],
        fixtures=[fix("fp", "fireplace", "r-w3", 100, 40, 14),
                  fix("b1", "base-cabinet", "r-w2", 20), fix("b2", "base-cabinet", "r-w2", 60, 36),
                  fix("b3", "base-cabinet", "r-w4", 20), fix("b4", "base-cabinet", "r-w4", 90)],
        objects=[obj("s1", "storage", 60, 190, 40, 20), obj("s2", "storage", 63, 190, 40, 20),      # left of the fireplace
                 obj("s3", "storage", 80, 190, 40, 20), obj("s4", "storage", 83, 190, 40, 20),
                 obj("s5", "storage", 160, 190, 40, 20), obj("s6", "storage", 163, 190, 40, 20),     # right of it
                 obj("s7", "storage", 185, 190, 40, 20), obj("s8", "storage", 188, 190, 40, 20),
                 obj("t", "table", 120, 100, 60, 40),
                 obj("c1", "chair", 120, 130, 18, 18), obj("c2", "chair", 90, 100, 18, 18), obj("c3", "chair", 150, 100, 18, 18)])
    n = Namer(r, ROOMS)
    got = n.names
    one_each = {tuple(n.clusters.get(i, [i])): v for i, v in got.items()}
    assert len(set(one_each.values())) == len(one_each)               # unique, cluster members aside
    # facing the south wall from inside, east is on the left
    assert got["d1"].startswith("the right door to the hall on wall W1") and got["d2"].startswith("the left door to the hall on wall W1")
    assert got["fp"].startswith("the fireplace on wall W3")
    assert got["s1"] == got["s2"] and got["s3"] == got["s4"] and got["s1"] != got["s3"]
    assert all(v.startswith("one of the two storage units ") for k, v in got.items() if k.startswith("s"))
    assert len({got[k] for k in ("s1", "s3", "s5", "s7")}) == 4
    chairs = {got[k] for k in ("c1", "c2", "c3")}
    assert len(chairs) == 3 and all("the table" in c or "chair" in c for c in chairs)
    assert len({got[k] for k in ("b1", "b2", "b3", "b4")}) == 4
    for v in got.values():
        assert "," not in v


def test_a_pair_beside_a_door_is_placed_by_that_door_never_by_a_landmark_on_another_wall():
    r = room(openings=[door("d1", "r-w1", 160, 32)], fixtures=[fix("fp", "fireplace", "r-w3", 80, 40, 12)],
             objects=[obj("s1", "storage", 140, 10), obj("s2", "storage", 142, 10)])
    got = names(r)
    assert got["s1"] == got["s2"] == "one of the two storage units right of the door to the hall"
    assert "fireplace" not in got["s1"]


def test_with_six_doors_a_landmark_door_is_named_by_its_own_unique_name():
    ops = [door(f"d{k}", "r-w1" if k < 3 else "r-w3", 20 + 70 * (k % 3), 32, to="hall") for k in range(6)]
    r = room(openings=ops, objects=[obj("s1", "storage", 30, 10), obj("s2", "storage", 33, 10)])
    got = names(r)
    assert len(set(got[f"d{k}"] for k in range(6))) == 6
    lm = got["s1"].split(" of ", 2)[-1]
    assert lm != "the door to the hall"                       # six doors to the hall: the plain kind says nothing
    assert any(lm in n for n in (got[f"d{k}"] for k in range(6)))


def test_landmark_of_a_repeated_kind_carries_its_unique_name():
    r = room(fixtures=[fix("b1", "base-cabinet", "r-w3", 10, 36), fix("b2", "base-cabinet", "r-w3", 100, 24)],
             objects=[obj("s1", "storage", 25, 190), obj("s2", "storage", 27, 190)])
    got = names(r)
    assert got["b1"].startswith("the 36-in base cabinet on wall W3") and got["b2"].startswith("the 24-in base cabinet on wall W3")
    assert got["s1"] == "one of the two storage units left of the 24-in base cabinet on wall W3"


def test_a_chain_of_boxes_is_not_one_cluster():
    objs = [obj(f"s{k}", "storage", 100 + 5.9 * k, 100, 12, 12) for k in range(5)]
    n = Namer(room(objects=objs), ROOMS)
    assert max(len(v) for v in n.clusters.values()) == 2                 # pairs at most: 0 and 2 are 11.8 in apart
    assert len(set(n.names.values())) == len({tuple(v) for v in n.clusters.values()}) + 1


def test_clusters_of_one_kind_on_one_wall_never_share_a_place():
    objs = [obj("s1", "storage", 150, 190), obj("s2", "storage", 152, 190), obj("s3", "storage", 180, 190), obj("s4", "storage", 182, 190)]
    got = names(room(objects=objs, fixtures=[fix("fp", "fireplace", "r-w3", 40, 40, 12)]))
    assert got["s1"] == got["s2"] != got["s3"] == got["s4"]
    assert "2nd position from the left" in got["s1"] + got["s3"] and "on wall W3" in got["s1"]


def test_a_peninsula_is_the_peninsulas_not_the_islands():
    pen = {"id": "pen", "kind": "peninsula", "wall": "r-w2", "offset": 60, "width": 36, "depth": 80, "height": 36}
    got = names(room(fixtures=[pen], objects=[obj("st1", "stool", 160, 70, 16, 16), obj("st2", "stool", 160, 110, 16, 16)]))
    assert all("the peninsula's" in v and "island" not in v for k, v in got.items() if k.startswith("st")), got


def test_two_doors_on_one_wall_have_no_comma_in_their_names():
    got = names(room(openings=[door("a", "r-w1", 10), door("b", "r-w1", 100)]))
    assert got["a"].startswith("the right door") and got["b"].startswith("the left door")
    assert not any("," in v for v in got.values())
