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
    # s3 is the nearer to the fireplace on its side, so only it may say "left of the fireplace"; the other is told by position
    assert "left of the fireplace" in got["s3"] and "1st position from the left on wall W3" in got["s1"]


def test_a_peninsula_is_the_peninsulas_not_the_islands():
    pen = {"id": "pen", "kind": "peninsula", "wall": "r-w2", "offset": 60, "width": 36, "depth": 80, "height": 36}
    got = names(room(fixtures=[pen], objects=[obj("st1", "stool", 160, 70, 16, 16), obj("st2", "stool", 160, 110, 16, 16)]))
    assert all("the peninsula's" in v and "island" not in v for k, v in got.items() if k.startswith("st")), got


def test_two_doors_on_one_wall_have_no_comma_in_their_names():
    got = names(room(openings=[door("a", "r-w1", 10), door("b", "r-w1", 100)]))
    assert got["a"].startswith("the right door") and got["b"].startswith("the left door")
    assert not any("," in v for v in got.values())


def test_two_storage_fixtures_and_two_loose_units_on_one_wall_are_counted_together():
    # two storage fixtures on wall W3 and two loose storage units against it: the order along the wall counts all four,
    # so no two of them are "the left storage unit on wall W3"
    r = room(fixtures=[fix("f1", "storage", "r-w3", 10, 30), fix("f2", "storage", "r-w3", 60, 30)],
             objects=[obj("o1", "storage", 120, 192, 30, 16), obj("o2", "storage", 40, 192, 30, 16)])
    n = Namer(r, ROOMS)
    got = n.names
    assert len(set(got.values())) == 4, got
    # facing the north wall from inside, east is on the right: west to east are o2 (x 40), f2 (x 192-216?) ... by x:
    by_x = sorted(got, key=lambda i: n._c[i][0])
    ranks = {i: k + 1 for k, i in enumerate(by_x)}
    for i, name in got.items():
        assert f"{['1st', '2nd', '3rd', '4th'][ranks[i] - 1]} storage unit from the left on wall W3" in name, (i, name)


def test_a_taken_name_is_never_given_again():
    r = room(objects=[obj("a", "chair", 60, 100), obj("b", "chair", 160, 100)])
    n = Namer(r, ROOMS)
    from names import Parts
    assert not n._fits({"a": n.parts["a"]}, {})                        # its own name is already taken
    assert n._fits({"a": Parts("chair", adj="the-free-word")}, {})
    assert not n._fits({"a": n.parts["a"], "b": n.parts["a"]}, {})     # and two of one name are never a fit


def test_a_room_listed_clockwise_has_the_same_names_as_the_same_room_listed_counter_clockwise():
    from test_names_fuzz import clockwise
    r = room(openings=[door("d1", "r-w1", 20), door("d2", "r-w1", 120)],
             fixtures=[fix("b1", "base-cabinet", "r-w3", 10), fix("b2", "base-cabinet", "r-w3", 100), fix("b3", "base-cabinet", "r-w3", 160)],
             objects=[obj("s1", "storage", 30, 100), obj("s2", "storage", 80, 100), obj("s3", "storage", 200, 100),
                      obj("c1", "chair", 60, 40), obj("c2", "chair", 120, 160)])
    ccw, cw = Namer(r, ROOMS), Namer(clockwise(r), ROOMS)
    assert cw.names == ccw.names
    # facing the north wall from inside, west is on the left: b3 (offset 160, the west end) is the leftmost
    assert cw.names["b3"].startswith("the 1st") and cw.names["b2"].startswith("the 2nd") and cw.names["b1"].startswith("the 3rd")


def test_a_door_with_no_to_makes_every_door_a_landmark_that_needs_its_own_name():
    ops = [door("d1", "r-w1", 20, to="hall"), door("d2", "r-w1", 100, to=None), door("d3", "r-w1", 180, to="exterior")]
    ops[1].pop("to")
    r = room(openings=ops, objects=[obj("s1", "storage", 116, 10), obj("s2", "storage", 118, 10)])
    got = names(r)
    assert got["s1"] == got["s2"]
    assert re.search(r"of the door on wall W1$", got["s1"]), got["s1"]        # not just "the door"
    assert len({got["d1"], got["d2"], got["d3"]}) == 3


def test_nearest_is_said_only_of_the_nearest_unit_of_its_kind():
    # two sofas: only the one nearer the door may be "nearest" it. A table 26 in from the sink is not "nearest the sink"
    # when a pair of tables the scanner counted twice stands against it.
    r = room(openings=[door("d1", "r-w4", 90, to="exterior")], fixtures=[fix("sink", "sink", "r-w1", 150, 30)],
             objects=[obj("so1", "sofa", 40, 100, 60, 30), obj("so2", "sofa", 190, 100, 60, 30),
                      obj("t1", "table", 160, 60, 20, 20), obj("t2", "table", 160, 30, 20, 20), obj("t3", "table", 163, 30, 20, 20)])
    got = names(r)
    assert "nearest the door" in got["so1"] and "nearest the door" not in got["so2"]
    assert "nearest the sink" not in got["t1"]


def test_stools_at_an_islands_end_and_side_are_told_by_which_is_which():
    isl = {"id": "isl", "kind": "island", "position": [120, 100], "width": 80, "depth": 30, "height": 36}
    got = names(room(fixtures=[isl], objects=[obj("st1", "stool", 175, 100, 16, 16), obj("st2", "stool", 120, 125, 16, 16)]))
    assert got["st1"] == "the stool at the island's east end"
    assert got["st2"] == "the stool at the island's south side" or got["st2"] == "the stool at the island's north side"


def test_four_chairs_in_a_north_south_row_are_ordered_from_the_south():
    objs = [obj(f"c{k}", "chair", 100, y, 16, 16) for k, y in enumerate((40, 80, 120, 160))]
    got = names(room(objects=objs))
    assert [got[f"c{k}"] for k in range(4)] == ["the southernmost chair", "the 2nd chair from the south",
                                                 "the 3rd chair from the south", "the northernmost chair"]


def test_left_of_the_fireplace_is_not_said_when_a_nearer_unit_off_the_wall_is_also_on_the_left():
    # storage s1 stands against the north wall 70 in left of the fireplace; storage s3 is off the wall, nearer, also to
    # the left of it. Only the nearer one may say it is on that side.
    r = room(fixtures=[fix("fp", "fireplace", "r-w3", 100, 40, 12)],
             objects=[obj("s1", "storage", 50, 192, 30, 16), obj("s3", "storage", 95, 150, 30, 16)])
    got = names(r)
    assert "left of the fireplace" not in got["s1"]
    assert len({got["s1"], got["s3"]}) == 2


def test_a_compass_side_is_not_said_when_a_nearer_unit_on_the_landmarks_wall_is_in_that_direction():
    # the mirror case: chair c2 is off the wall south-east of the door; chair c1 stands against the same wall, nearer the
    # door, also to its south-east, so c2 may not claim "south-east of the door"
    r = room(openings=[door("d1", "r-w4", 90, 32, to="hall")],
             objects=[obj("c1", "chair", 8, 82, 16, 16), obj("c2", "chair", 22, 64, 16, 16)])
    got = names(r)
    assert "south-east of the door" not in got["c2"]
    assert len({got["c1"], got["c2"]}) == 2


def test_a_loose_unit_is_not_the_plain_kind_when_another_of_the_kind_stands_in_the_other_list():
    # a fridge against the east wall (a fixture) and a loose fridge (an object): neither may be just "the fridge"
    r = room(fixtures=[fix("f1", "refrigerator", "r-w2", 20, 30, 28)], objects=[obj("f2", "refrigerator", 100, 100, 30, 28)])
    got = names(r)
    assert got["f1"].startswith("the fridge on wall W2")
    assert got["f2"] != "the fridge" and "fridge" in got["f2"]
    r = room(fixtures=[fix("c1", "counter", "r-w3", 20, 60, 24)], objects=[obj("c2", "counter", 100, 100, 60, 24)])
    got = names(r)
    assert got["c2"] != "the counter" and got["c1"] != got["c2"]


def test_a_fixture_is_not_plainly_named_when_a_loose_unit_of_its_kind_stands_on_its_wall():
    """Round 6: 'the fridge on wall W2' beside 'the left fridge on wall W2' doesn't say which is which."""
    r = room(fixtures=[fix("f1", "refrigerator", "r-w2", 20, 30, 28)], objects=[obj("f2", "refrigerator", 226, 150, 30, 28)])
    n = Namer(r)
    a, b = n.names["f1"], n.names["f2"]
    assert a != b and {"left", "right"} <= {w for name in (a, b) for w in name.split()}, (a, b)
    assert "right" in a.split() and "left" in b.split(), (a, b)   # facing the wall, the loose one is on the left
