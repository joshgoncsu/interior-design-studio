"""The counter model (scripts/counters.py): runs of landing surfaces along walls, round corners and along islands.
Synthetic rooms only. Room used unless a test says otherwise: 200 x 150 in, walls w1 south (left = east as you face
it), w2 east, w3 north, w4 west, each listed counter-clockwise."""

import math
import random

import pytest
from shapely.geometry import LineString, Point, Polygon

import counters
from capture_checklist import footprint
from facing import front_edges_of

VALUES = {"landing_min_depth_in": 16, "landing_height_min_in": 28, "landing_height_max_in": 45, "join_gap_in": 1,
          "nested_fraction": 0.9, "facing_cutoff_deg": 10, "min_facing_overlap_in": 6, "noise": 0.25}
RECT = [(0, 0), (200, 0), (200, 150), (0, 150)]


def walls_of(points):
    return {f"w{i + 1}": {"from": list(points[i]), "to": list(points[(i + 1) % len(points)])} for i in range(len(points))}


def build(fixtures, points=RECT, walls=None, **over):
    walls = walls or walls_of(points)
    poly = Polygon(points)
    shapes = {f["id"]: footprint(f, walls, poly) for f in fixtures}
    return counters.Runs(fixtures, shapes, walls, poly, {**VALUES, **over}), walls, poly


def piece(pid, wall, offset, width, kind="base-cabinet", depth=24, height=36, **kw):
    return {"id": pid, "kind": kind, "wall": wall, "offset": offset, "width": width, "depth": depth, "height": height, **kw}


def sides_of(fixtures, target, **kw):
    runs, *_ = build(fixtures, **kw)
    return runs, runs.sides(next(f for f in fixtures if f["id"] == target))


# --------------------------------------------------------------------------- a straight run

@pytest.mark.parametrize("gap,merged", [(0.0, True), (0.9, True), (1.0, True), (1.1, False), (3.0, False)])
def test_a_gap_up_to_join_gap_joins_two_counters(gap, merged):
    fx = [piece("a", "w1", 0, 30), piece("b", "w1", 30 + gap, 30 - gap), piece("t", "w1", 60, 30, "refrigerator", height=70)]
    _, sides = sides_of(fx, "t")
    right = sides["right"]
    if merged:
        assert sorted(right.pieces) == ["a", "b"]
        assert right.length == pytest.approx(60)           # the gap is part of the frontage
    else:
        assert right.length == pytest.approx(30 - gap) and right.pieces == ["b"]
    assert sides["left"].length == 0 and not right.corner


def test_the_blocker_that_ends_a_stretch_is_named_and_a_gap_or_wall_end_is_none():
    fx = [piece("c", "w1", 20, 40), piece("sink", "w1", 60, 30, "sink"), piece("d", "w1", 90, 40),
          piece("t", "w1", 150, 20, "refrigerator", height=70)]
    runs, _, _ = build(fx)
    sides = runs.sides(fx[1])
    assert sides["right"].next_item is None and sides["right"].length == 40       # ends 20 in short of the wall start
    assert sides["left"].next_item is None and sides["left"].length == 40         # d ends 20 in short of t: a gap
    assert runs.sides(fx[3])["right"].length == 0 and runs.sides(fx[3])["right"].next_item is None
    fx2 = [piece("c", "w1", 20, 40), piece("sink", "w1", 60, 30, "sink"), piece("d", "w1", 90, 40),
           piece("t", "w1", 130, 20, "refrigerator", height=70)]
    runs, _, _ = build(fx2)
    assert runs.sides(fx2[3])["right"].next_item == "sink" and runs.sides(fx2[3])["right"].length == 40
    assert runs.sides(fx2[1])["left"].next_item == "t"
    assert runs.sides(fx2[0])["left"].next_item == "sink"
    # a blocker within join_gap of the stretch's end is named; one 3 in away is a gap
    for gap, named in ((0.5, "sink"), (1.0, "sink"), (1.5, None), (3.0, None)):
        fx3 = [piece("c", "w1", 0, 40), piece("sink", "w1", 40 + gap, 30, "sink"), piece("t", "w1", 100, 20, "refrigerator", height=70)]
        assert build(fx3)[0].sides(fx3[0])["left"].next_item == named, gap


def test_left_and_right_are_as_you_face_the_wall_on_every_wall():
    for wall in ("w1", "w2", "w3", "w4"):
        # a counter on the +s side of a fridge is on the fridge's left on every wall of a counter-clockwise room
        fx = [piece("t", wall, 60, 30, "refrigerator", height=70), piece("c", wall, 90, 30)]
        _, sides = sides_of(fx, "t")
        assert sides["left"].length == 30 and sides["right"].length == 0, wall


def test_left_and_right_do_not_depend_on_which_way_the_outline_is_listed():
    # the same layout on the west wall: a fridge with a counter just south of it. Listed counter-clockwise the wall runs
    # north to south; listed clockwise it runs south to north. Facing west, south is on the left either way.
    for points, wall, fridge_at, counter_at in ((RECT, "w4", 60, 90), (list(reversed(RECT)), "w1", 60, 30)):
        fx = [piece("t", wall, fridge_at, 30, "refrigerator", height=70), piece("c", wall, counter_at, 30)]
        _, sides = sides_of(fx, "t", points=points)
        assert (sides["left"].length, sides["right"].length) == (30, 0), points


# --------------------------------------------------------------------------- what is and isn't a landing surface

def test_wall_cabinets_hoods_and_hung_pieces_are_not_in_the_runs():
    fx = [piece("base", "w1", 0, 60), piece("wc", "w1", 0, 60, "wall-cabinet", depth=12, height=30, mount_height=54),
          piece("wc2", "w1", 0, 60, "wall-cabinet", depth=12, height=30),          # no mount_height: still a wall cabinet
          piece("hood", "w1", 0, 60, "hood", depth=18, height=10),
          piece("hung", "w1", 0, 60, "base-cabinet", mount_height=50, height=20),
          piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, sides = sides_of(fx, "t")
    assert set(runs.pieces) == {"base", "t"}
    assert sides["right"].length == 60 and sides["right"].pieces == ["base"]


@pytest.mark.parametrize("change,landing", [({"height": 50}, False), ({"height": 45}, True), ({"height": 28}, True),
                                            ({"height": 27}, False), ({"depth": 12}, False), ({"depth": 16}, True),
                                            ({"height": None}, True), ({"kind": "tall-cabinet", "height": 84}, False),
                                            ({"kind": "counter", "mount_height": 34, "height": 2}, True)])
def test_what_counts_as_a_landing_surface(change, landing):
    c = piece("c", "w1", 0, 60)
    c.update(change)
    if c["height"] is None:
        del c["height"]
    fx = [c, piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, sides = sides_of(fx, "t")
    assert (sides["right"].length == 60) is landing
    if not landing:
        assert sides["right"].next_item == "c"          # a floor-standing piece that isn't landing ends the run
    assert runs.pieces["c"].landing is landing


def test_a_set_in_sink_or_cooktop_cuts_the_counter():
    fx = [piece("c", "w1", 0, 120, "counter"), piece("sink", "w1", 40, 36, "sink", height=36),
          piece("ct", "w1", 90, 24, "cooktop", depth=20, height=36)]
    runs, _, _ = build(fx)
    sink = runs.sides(fx[1])
    assert (sink["right"].length, sink["left"].length) == (40, 14)
    assert sink["left"].next_item == "ct"
    cook = runs.sides(fx[2])
    assert (cook["right"].length, cook["left"].length) == (14, 6)
    assert [(s.s0, s.s1) for s in runs.wall_runs["w1"].stretches] == [(0, 40), (76, 90), (114, 120)]


def test_a_microwave_with_no_mount_height_is_not_a_blocker_and_a_countertop_one_is():
    mw = piece("mw", "w1", 10, 30, "microwave", depth=16, height=12)
    fx = [piece("c", "w1", 0, 60), mw, piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, sides = sides_of(fx, "t")
    assert "mw" not in runs.pieces and sides["right"].length == 60
    mw["mount_height"] = 36
    runs, sides = sides_of(fx, "t")
    assert runs.pieces["mw"].blocking and sides["right"].length == 20            # the countertop microwave takes 30 in of it


def test_a_counter_slab_over_an_undercounter_unit_is_not_cut_by_it():
    fx = [piece("oven", "w1", 40, 30, "wall-oven", height=34), piece("slab", "w1", 0, 100, "counter", height=2, mount_height=34),
          piece("t", "w1", 100, 20, "refrigerator", height=70)]
    runs, _, _ = build(fx)
    assert [(s.s0, s.s1) for s in runs.wall_runs["w1"].stretches] == [(0, 100)]
    oven = runs.sides(fx[0])
    assert (oven["left"].length, oven["right"].length) == (30, 40)
    assert runs.under(fx[0]).length == 30


# --------------------------------------------------------------------------- corners

def l_corner(a_end=200.0, b_depth=24):
    """The fridge on the south wall at 40-100; counters from 100 to a_end on it and 0-80 on the east wall."""
    return [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, a_end - 100),
            piece("b", "w2", 0, 80, depth=b_depth)]


def test_an_l_corner_continues_the_run_clipped_at_the_front_lines():
    _, sides = sides_of(l_corner(), "t")
    left = sides["left"]
    # south counter 100 in, less the 24 in the east counter's front line stands out; the east counter from the south
    # counter's front line (24 in) to its end at 80 in: 76 + 56
    assert left.length == pytest.approx(132) and left.corner and left.pieces == ["a", "b"]
    assert sides["right"].length == 0 and not sides["right"].corner


def test_the_corner_joins_from_the_other_side_too():
    fx = [piece("t", "w2", 100, 40, "refrigerator", height=70), piece("b", "w2", 24, 76), piece("a", "w1", 100, 100)]
    _, sides = sides_of(fx, "t")
    assert sides["right"].length == pytest.approx(76 + 76) and sides["right"].corner and sides["right"].pieces == ["b", "a"]


@pytest.mark.parametrize("a_end,joins", [(175.5, True), (176.0, True), (176.9, True), (175.0, True), (174.9, False),
                                         (173.0, False)])
def test_a_stretch_short_of_the_other_front_line_joins_by_join_gap_only(a_end, joins):
    # the east counter's front line is 24 in from the corner (x = 176): a south counter that ends 0.5 in short joins
    # the run, one that stops 3 in short does not
    _, sides = sides_of(l_corner(a_end=a_end), "t")
    assert sides["left"].corner is joins
    if joins:
        assert sides["left"].length == pytest.approx(132)        # a gap up to join_gap is frontage, as in a straight run
    else:
        assert sides["left"].length == pytest.approx(a_end - 100) and sides["left"].next_item is None


@pytest.mark.parametrize("start,joins", [(24.0, True), (24.5, True), (25.0, True), (25.5, False), (27.0, False)])
def test_the_other_run_may_start_a_join_gap_beyond_the_first_front_line(start, joins):
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 100), piece("b", "w2", start, 80 - start)]
    _, sides = sides_of(fx, "t")
    assert sides["left"].corner is joins


def test_the_two_corner_pieces_must_be_within_join_gap_of_each_other_in_plan():
    # a 24 in deep south counter that stops 17 in from the corner, and a 16 in deep east counter that starts 25 in up the
    # wall: each reaches the other's front line (16 + 1 and 24 + 1), but the pieces are 1.41 in apart diagonally
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 83, depth=24), piece("b", "w2", 25, 55, depth=16)]
    _, sides = sides_of(fx, "t")
    assert not sides["left"].corner and sides["left"].length == 83
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 83, depth=24), piece("b", "w2", 24, 56, depth=16)]
    _, sides = sides_of(fx, "t")
    assert sides["left"].corner                                      # 1 in apart: joined


def test_collinear_walls_are_one_straight_run():
    points = [(0, 0), (100, 0), (200, 0), (200, 150), (0, 150)]
    fx = [piece("t", "w1", 20, 30, "refrigerator", height=70), piece("a", "w1", 50, 50), piece("b", "w2", 0, 100)]
    runs, sides = sides_of(fx, "t", points=points)
    # walls in line are one straight run (within straight_joint_deg), not a corner
    assert sides["left"].length == 150 and not sides["left"].corner and ("wall:w1", "high") in runs.corners
    assert runs.corners[("wall:w1", "high")][0].straight


def test_a_gap_between_the_two_corner_pieces_stops_the_run():
    # the east counter starts 10 in from the corner: the corner pieces are 10 in apart in plan
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 100), piece("b", "w2", 34, 40)]
    _, sides = sides_of(fx, "t")
    assert not sides["left"].corner and sides["left"].length == 100


def test_a_blocker_in_the_corner_ends_the_run_and_is_named():
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 76),
          piece("tall", "w2", 0, 30, "tall-cabinet", height=84, depth=24), piece("b", "w2", 30, 50)]
    _, sides = sides_of(fx, "t")
    assert not sides["left"].corner and sides["left"].length == 76 and sides["left"].next_item == "tall"


def test_a_corner_cabinet_that_stands_in_the_other_run_joins_it():
    # a 36 in square cabinet tagged to the south wall; the east counter starts beside it
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 64),
          piece("corner", "w1", 164, 36, depth=36), piece("b", "w2", 36, 44)]
    runs, sides = sides_of(fx, "t")
    left = sides["left"]
    # the south run is clipped at the east counter's front line (24 in); the east counter starts at the corner cabinet's front (36 in)
    assert left.corner and left.length == pytest.approx((200 - 100) - 24 + (80 - 36)) and left.pieces == ["a", "corner", "b"]


def test_a_u_shape_goes_round_two_corners_and_never_revisits_a_wall():
    fx = [piece("t", "w2", 40, 40, "refrigerator", height=70), piece("a", "w2", 80, 70),
          piece("b", "w3", 0, 200), piece("c", "w4", 0, 50)]
    _, sides = sides_of(fx, "t")
    left = sides["left"]
    # east counter 70 - 24, the whole north counter between the two front lines (200 - 24 - 24), the west counter 50 - 24
    assert left.corner and left.length == pytest.approx(46 + 152 + 26) and left.pieces == ["a", "b", "c"]
    # a counter back on the first wall past the second corner is never reached
    fx2 = fx + [piece("d", "w1", 0, 60)]
    _, sides2 = sides_of(fx2, "t")
    assert sides2["left"].pieces == ["a", "b", "c"]


def test_a_chain_never_comes_back_to_a_wall_it_has_used():
    # a counter on every wall of the room, all touching: from the fridge on the south wall the walk uses each wall once
    fx = [piece("t", "w1", 20, 20, "refrigerator", height=70), piece("a", "w1", 40, 160), piece("b", "w2", 0, 150),
          piece("c", "w3", 0, 200), piece("d", "w4", 0, 150), piece("e", "w1", 0, 20)]
    _, sides = sides_of(fx, "t")
    # no wall is walked twice; a corner piece also appears from the wall it stands in the band of
    assert sides["left"].corner and sides["right"].corner
    assert {"a", "b", "c", "d"} <= set(sides["left"].pieces) and {"e", "d", "c", "b"} <= set(sides["right"].pieces)
    assert len(sides["left"].span) == 4 and len(sides["right"].span) == 4


def test_an_outside_corner_never_chains():
    points = [(0, 0), (200, 0), (200, 100), (100, 100), (100, 200), (0, 200)]      # an L-shaped room, reflex at (100, 100)
    fx = [piece("t", "w3", 20, 30, "refrigerator", height=70), piece("a", "w3", 50, 50), piece("b", "w4", 0, 60)]
    runs, sides = sides_of(fx, "t", points=points)
    assert sides["left"].length == 50 and not sides["left"].corner
    assert ("wall:w3", "high") not in runs.corners and ("wall:w4", "low") not in runs.corners
    # the inside corner of the same room does chain
    assert ("wall:w1", "high") in runs.corners and ("wall:w2", "low") in runs.corners


# --------------------------------------------------------------------------- how a piece is placed

@pytest.mark.parametrize("turn", [-1.0, 0.0, 0.5, 1.0])
def test_position_and_rotation_with_a_wall_tag_gives_the_same_intervals_as_offset(turn):
    by_offset = piece("o", "w1", 30, 42)
    by_position = {"id": "p", "kind": "base-cabinet", "wall": "w1", "position": [30 + 21, 12], "rotation": turn,
                   "width": 42, "depth": 24, "height": 36}
    runs, *_ = build([by_offset, by_position])
    o, p = runs.pieces["o"], runs.pieces["p"]
    for attr in ("s0", "s1", "depth", "front"):
        assert getattr(p, attr) == pytest.approx(getattr(o, attr), abs=0.1), attr


def test_a_scanned_counter_turned_a_degree_still_joins_its_neighbour_and_has_the_same_frontage():
    fx = [piece("t", "w1", 0, 30, "refrigerator", height=70),
          {"id": "s", "kind": "base-cabinet", "wall": "w1", "position": [30 + 21.0, 12.0], "rotation": 1.0, "width": 42,
           "depth": 24, "height": 36},
          {"id": "s2", "kind": "base-cabinet", "wall": "w1", "position": [30 + 42 + 18.0, 12.2], "rotation": -0.8, "width": 36,
           "depth": 24, "height": 36}]
    _, sides = sides_of(fx, "t")
    assert sides["left"].length == pytest.approx(78, abs=0.2) and sides["left"].pieces == ["s", "s2"]


def test_a_blocker_with_no_wall_tag_belongs_to_the_wall_it_stands_against():
    fx = [piece("c", "w1", 0, 60),
          {"id": "r", "kind": "range", "position": [75, 13], "rotation": 0, "width": 30, "depth": 26, "height": 36}]
    runs, _, _ = build(fx)
    sides = runs.sides(fx[1])
    assert sides["right"].length == 60 and sides["right"].pieces == ["c"] and sides["left"].length == 0


# --------------------------------------------------------------------------- freestanding runs

def island(pid="i", pos=(100, 75), rotation=0, width=80, depth=36, kind="island", **kw):
    return {"id": pid, "kind": kind, "position": list(pos), "rotation": rotation, "width": width, "depth": depth, "height": 36, **kw}


def test_island_ends_are_named_by_compass_and_a_set_in_sink_cuts_the_run():
    fx = [island(), {"id": "s", "kind": "sink", "position": [80, 75], "rotation": 0, "width": 30, "depth": 22, "height": 36}]
    runs, _, _ = build(fx)
    sides = runs.sides(fx[1])
    assert set(sides) == {"west end", "east end"}
    assert sides["west end"].length == pytest.approx(5) and sides["east end"].length == pytest.approx(45)
    assert sides["east end"].pieces == ["i"] and sides["west end"].next_item is None and not sides["east end"].corner


def test_an_island_turned_a_quarter_turn_or_a_degree_is_named_by_its_long_axis():
    for rot, names in ((90, {"north end", "south end"}), (1, {"west end", "east end"}), (-1, {"west end", "east end"}),
                       (91, {"north end", "south end"})):
        fx = [island(rotation=rot), {"id": "s", "kind": "sink", "position": [100, 75], "rotation": rot, "width": 24, "depth": 20, "height": 36}]
        runs, _, _ = build(fx)
        assert set(runs.sides(fx[1])) == names, rot


def test_an_item_standing_beside_an_island_is_not_set_into_it():
    fx = [island(), {"id": "f", "kind": "refrigerator", "position": [100, 120], "rotation": 0, "width": 30, "depth": 30, "height": 70}]
    runs, _, _ = build(fx)
    assert runs.host_of(fx[1]) is None and runs.host_of(fx[0]).id == "i"


def test_a_counter_with_no_wall_tag_is_its_own_run_and_a_peninsula_does_not_join_the_wall_run():
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("c", "w1", 100, 60),
          island("pen", pos=(180, 50), rotation=90, width=70, depth=24, kind="peninsula"),
          {"id": "free", "kind": "counter", "position": [60, 100], "rotation": 0, "width": 40, "depth": 20, "height": 36}]
    runs, _, _ = build(fx)
    assert runs.sides(fx[0])["left"].length == 60
    assert {r.key for r in runs.free_runs} == {"free:pen", "free:free"}
    assert runs.free_runs[0].members[0].landing and runs.free_runs[0].length == pytest.approx(70)


def test_an_island_too_shallow_to_be_a_landing_surface_is_only_a_blocker():
    fx = [island(depth=12), piece("t", "w1", 0, 30, "refrigerator", height=70)]
    runs, _, _ = build(fx)
    assert not runs.free_runs and not runs.pieces["i"].landing and runs.pieces["i"].blocking


def test_behind_is_measured_to_the_far_edge_of_the_island():
    cooktop = {"id": "ct", "kind": "cooktop", "position": [100, 70], "rotation": 0, "width": 30, "depth": 21, "height": 36}
    runs, _, _ = build([island(), cooktop])
    behind, host = runs.behind(cooktop)
    assert host.id == "i" and behind == pytest.approx(12.5)         # island y 57..93, cooktop y 59.5..80.5: the better side is 12.5
    from facing import Edge
    south = Edge((85, 59.5), (115, 59.5), 30, (0, -1), (1, 0))
    assert runs.behind(cooktop, south)[0] == pytest.approx(93 - 80.5)           # the front faces south: the back edge is north
    north = Edge((115, 80.5), (85, 80.5), 30, (0, 1), (-1, 0))
    assert runs.behind(cooktop, north)[0] == pytest.approx(59.5 - 57)


# --------------------------------------------------------------------------- above, below, across, straight

def test_under_counts_counter_over_an_undercounter_unit_and_under_a_hung_one():
    fx = [piece("c", "w1", 0, 60), piece("fr", "w1", 10, 30, "refrigerator", height=34),
          piece("mw", "w1", 20, 20, "microwave", depth=16, height=14, mount_height=54),
          piece("tall", "w1", 100, 30, "refrigerator", height=70),
          piece("top", "w1", 140, 30, "microwave", depth=16, height=12, mount_height=36)]
    runs, _, _ = build(fx)
    assert runs.under(fx[1]).length == 30 and runs.under(fx[1]).pieces == ["c"]       # counter over a 34 in fridge
    assert runs.under(fx[2]).length == 20                                            # counter under a hung microwave
    assert runs.under(fx[3]).length == 0                                             # a tall fridge has nothing over it
    assert runs.under(fx[4]).length == 0                                             # a countertop microwave: no counter below
    fx2 = [piece("mw", "w1", 20, 40, "microwave", depth=16, height=14, mount_height=54), piece("c", "w1", 50, 30)]
    runs2, _, _ = build(fx2)
    assert runs2.under(fx2[0]).length == 10                                          # only the overlap with its own span
    fx3 = [piece("c", "w1", 0, 60, height=45), piece("u", "w1", 10, 30, "refrigerator", height=46),
           piece("cm", "w1", 100, 30), piece("m", "w1", 100, 30, "microwave", depth=16, height=12, mount_height=36)]
    runs3, _, _ = build(fx3)
    assert runs3.under(fx3[1]).length == 0                  # 46 in tall: not at counter height, so no counter is over it
    assert runs3.under(fx3[3]).length == 0                  # on the counter, not hung over it



def room_80():
    return [(0, 0), (200, 0), (200, 80), (0, 80)]


def test_across_finds_the_counter_that_faces_the_item_with_its_frontage_and_gap():
    fx = [piece("t", "w1", 100, 36, "refrigerator", depth=30, height=70), piece("n", "w3", 20, 100)]      # north counter x 80..180
    runs, walls, poly = build(fx, points=room_80())
    edge = front_edges_of(runs.shapes["t"], fx[0], walls, poly)[0]
    (hit,) = runs.across(fx[0], edge, 48)
    assert hit.length == pytest.approx(100) and hit.gap == pytest.approx(80 - 24 - 30) and hit.pieces == ["n"]
    assert runs.across(fx[0], edge, 20) == []                                       # beyond the look-ahead
    # the surface is the continuous stretch, so a sink in the middle of the counter shortens it
    fx2 = fx + [piece("s", "w3", 50, 36, "sink")]
    runs2, walls, poly = build(fx2, points=room_80())
    hits = runs2.across(fx2[0], edge, 48)
    assert [round(h.length) for h in hits] == [34]          # only the stretch beyond the sink faces the fridge


def test_across_ignores_a_counter_that_does_not_face_the_item():
    fx = [piece("t", "w1", 10, 36, "refrigerator", depth=30, height=70), piece("n", "w3", 0, 40)]         # counter x 160..200
    runs, walls, poly = build(fx, points=room_80())
    edge = front_edges_of(runs.shapes["t"], fx[0], walls, poly)[0]
    assert runs.across(fx[0], edge, 48) == []


def test_straight_never_goes_round_a_corner_and_reports_the_shallowest_piece_in_the_first_n_inches():
    fx = [piece("deep", "w1", 0, 30, depth=24), piece("shallow", "w1", 30, 30, depth=18), piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, _, _ = build(fx)
    assert runs.straight(fx[2], "right", 25).min_depth == 18 and runs.straight(fx[2], "right", 36).min_depth == 18
    swapped = [piece("shallow", "w1", 0, 30, depth=18), piece("deep", "w1", 30, 30, depth=24), piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, _, _ = build(swapped)
    assert runs.straight(swapped[2], "right", 25).min_depth == 24 and runs.straight(swapped[2], "right", 36).min_depth == 18
    assert runs.straight(swapped[2], "left", 36).length == 0 and runs.straight(swapped[2], "left", 36).pieces == []
    corner = l_corner()
    runs, _, _ = build(corner)
    st = runs.straight(corner[0], "left", 36)
    assert st.length == pytest.approx(100) and st.pieces == ["a", "b"] and runs.sides(corner[0])["left"].length == pytest.approx(132)


# --------------------------------------------------------------------------- an independent check

def expected_landing(roles, target, side):
    """Landing frontage on one side of the target, from a separate cell-by-cell walk (0.5 in cells): outward from the
    target's edge, landing cells count; up to two empty cells (a gap of 1 in) are bridged; a blocker cell stops the walk;
    a gap at the start isn't counted. `roles` are (role, start, width) with role landing, blocker or ignored."""
    cell = 0.5
    n = 800
    state = ["empty"] * n
    for role, start, width in roles:
        if role != "ignored":
            for i in range(int(start / cell), int((start + width) / cell)):
                state[i] = role
    _, t_start, t_width = target
    lo, hi = int(t_start / cell), int((t_start + t_width) / cell)
    order = range(hi, n) if side == "left" else range(lo - 1, -1, -1)
    first = last = None
    empty = 0
    for i in order:
        if state[i] == "blocker":
            break
        if state[i] == "landing":
            first = i if first is None else first
            last = i
            empty = 0
        else:
            empty += 1
            if empty > 2:
                break
    return 0.0 if first is None else (abs(last - first) + 1) * cell


def test_random_runs_along_one_wall_match_a_separate_cell_walk():
    rng = random.Random(20260209)
    big_room = [(0, 0), (400, 0), (400, 150), (0, 150)]
    kinds = ["base-cabinet"] * 6 + ["tall-cabinet", "sink", "wall-cabinet", "dishwasher"]
    checked = 0
    for case in range(250):
        pos, fixtures, roles = 0.0, [], []
        while pos < 240:
            pos += rng.choice([0, 0, 0.5, 1, 1.5, 3, 6])
            width = rng.choice([6, 12, 18, 24, 30, 36, 42])
            kind = rng.choice(kinds)
            height = rng.choice([36, 36, 36, 35.5, 50, 50]) if kind in ("base-cabinet", "dishwasher") else 84 if kind == "tall-cabinet" else 36
            depth = rng.choice([24, 24, 24, 12, 18]) if kind == "base-cabinet" else 24
            if kind == "wall-cabinet":
                fixtures.append(piece(f"p{len(fixtures)}", "w1", pos, width, kind, depth=12, height=30, mount_height=54))
                role = "ignored"
            else:
                fixtures.append(piece(f"p{len(fixtures)}", "w1", pos, width, kind, depth=depth, height=height))
                role = "landing" if kind in ("base-cabinet", "dishwasher") and 28 <= height <= 45 and depth >= 16 else "blocker"
            roles.append((role, pos, width))
            pos += width
        k = rng.randrange(len(fixtures))
        src = fixtures[k]
        fridge = piece("T", "w1", src["offset"], src["width"], "refrigerator", depth=30, height=70)
        fixtures[k] = fridge
        roles[k] = ("blocker", src["offset"], src["width"])
        runs, *_ = build(fixtures, points=big_room)
        sides = runs.sides(fridge)
        for name in ("left", "right"):
            assert sides[name].length == pytest.approx(expected_landing(roles, roles[k], name), abs=1e-6), (case, name, roles)
            checked += 1
    assert checked == 500


# --------------------------------------------------------------------------- where an item stands, how far apart, and the route between

def test_placed_gives_the_run_interval_depth_and_front_line():
    fx = [piece("c", "w1", 20, 30, depth=24), piece("fr", "w1", 60, 30, "refrigerator", depth=30, height=70),
          {"id": "isl", "kind": "island", "position": [100, 75], "rotation": 0, "width": 60, "depth": 36, "height": 36}]
    runs, _, _ = build(fx)
    c = runs.placed(fx[0])
    assert (c.run.key, c.s0, c.s1, c.depth, c.front) == ("wall:w1", pytest.approx(20), pytest.approx(50), pytest.approx(24), pytest.approx(24))
    fr = runs.placed(fx[1])
    assert fr.front == pytest.approx(30) and fr.depth == pytest.approx(30)
    isl = runs.placed(fx[2])
    assert isl.run.kind == "free" and isl.front == 0 and isl.depth == pytest.approx(36)
    assert runs.placed({"id": "nowhere", "kind": "base-cabinet"}) is None
    assert runs.side_name(runs.wall_runs["w1"], "high") == "left" and runs.side_name(runs.wall_runs["w1"], "low") == "right"
    assert runs.side_name(isl.run, "high") == "east end"


@pytest.mark.parametrize("sink_at,expected", [(60, 0), (61, 1), (90, 30), (150, 90), (30, 0)])
def test_distance_on_one_run_is_the_gap_between_the_nearest_edges(sink_at, expected):
    fx = [piece("dw", "w1", 30, 30, "dishwasher", height=34.5), piece("sink", "w1", sink_at, 36, "sink")]
    runs, _, _ = build(fx)
    # a sink overlapping the dishwasher (sink_at 30, edge to edge 0) is 0 apart too
    assert runs.distance(fx[0], fx[1]) == pytest.approx(expected)
    assert runs.distance(fx[1], fx[0]) == pytest.approx(expected)


def test_distance_runs_round_an_inside_corner_along_the_front_faces_when_the_stretch_reaches_the_other_item():
    # the dishwasher at the end of the south wall, a 24 in counter wall-to-corner, the sink on the east wall right behind the
    # east wall's front line: 76 in of south counter less the 24 in front line, then the east counter's run to the sink
    fx = [piece("dw", "w1", 100, 24, "dishwasher", height=34.5), piece("c", "w1", 124, 76), piece("b", "w2", 0, 30),
          piece("sink", "w2", 30, 36, "sink")]
    runs, _, _ = build(fx)
    d = runs.distance(fx[0], fx[3])
    assert d == pytest.approx(76 - 24 + (30 - 24))              # 52 along the south front, 6 along the east front to the sink


def test_distance_is_none_when_nothing_ties_the_two_items_together():
    # a different wall with a gap at the corner, an island, and a blocker between them on another wall
    fx = [piece("dw", "w1", 100, 24, "dishwasher", height=34.5), piece("sink", "w3", 100, 36, "sink"),
          {"id": "isl", "kind": "island", "position": [100, 75], "rotation": 0, "width": 60, "depth": 36, "height": 36},
          piece("far", "w2", 0, 36, "sink")]
    runs, _, _ = build(fx)
    assert runs.distance(fx[0], fx[1]) is None and runs.distance(fx[0], fx[2]) is None
    assert runs.distance(fx[0], fx[3]) is None                  # the corner chain doesn't reach it: nothing joins the two
    assert runs.distance(fx[0], {"id": "ghost", "kind": "sink"}) is None


def corner_route(*extra, fillers=True):
    """A sink on the south wall (100-130) and a range on the east wall (60-90), the corner square filled by a south counter
    (160-200) and an east counter (0-60) that touch."""
    fx = [piece("a", "w1", 100, 30, "sink"), piece("b", "w2", 60, 30, "range", depth=26, height=36), *extra]
    if fillers:
        fx += [piece("ca", "w1", 160, 40), piece("cb", "w2", 0, 60)]
    runs, _, _ = build(fx)
    return runs, runs.route(fx[0], fx[1]), fx


def test_a_route_round_one_corner_walks_the_end_of_one_run_and_the_start_of_the_next():
    runs, route, _ = corner_route()
    first, second = route.legs
    assert (first.run.key, first.lo, first.hi) == ("wall:w1", pytest.approx(130), pytest.approx(200))
    assert (second.run.key, second.lo, second.hi) == ("wall:w2", 0, pytest.approx(60))
    assert route.length == pytest.approx(130)


def test_the_pieces_at_the_corner_must_meet_for_two_runs_to_join():
    assert corner_route(fillers=False)[1] is None                              # nothing stands in the corner
    for gap, joined in ((0.5, True), (1.0, True), (1.5, False), (6, False)):
        fx = [piece("a", "w1", 100, 30, "sink"), piece("b", "w2", 60, 30, "range", depth=26, height=36),
              piece("ca", "w1", 160, 40), piece("cb", "w2", 24 + gap, 30 - gap)]        # the east counter starts `gap` past the south counter's front line
        runs, _, _ = build(fx)
        assert (runs.route(fx[0], fx[1]) is not None) is joined, gap
    # a tall unit in the corner joins them as well as a counter does
    fx = [piece("a", "w1", 100, 30, "sink"), piece("b", "w2", 60, 30, "range", depth=26, height=36),
          piece("ca", "w1", 160, 40, "tall-cabinet", height=84), piece("cb", "w2", 24, 36)]
    runs, _, _ = build(fx)
    assert runs.route(fx[0], fx[1]) is not None


def test_position_says_between_corner_or_neither_along_a_route():
    tall = lambda pid, wall, off, w=24: piece(pid, wall, off, w, "tall-cabinet", depth=24, height=84)
    extra = [tall("in1", "w1", 140, 10), tall("in2", "w2", 30, 10), tall("past", "w2", 100), tall("before", "w1", 20),
             tall("beside", "w1", 130, 10), tall("w3", "w3", 20)]
    runs, route, _ = corner_route(*extra)
    got = {pid: runs.position(route, runs.pieces[pid]) for pid in ("in1", "in2", "past", "before", "beside", "w3", "ca", "cb")}
    # ca (40 in along the south wall) and cb (60 in along the east wall) fill the corner square but reach beyond it: between;
    # `beside` touches the sink, which is within the join gap of it
    assert got == {"in1": "between", "in2": "between", "past": None, "before": None, "beside": "between", "w3": None,
                   "ca": "between", "cb": "between"}
    # the sink and the range themselves are not between themselves
    assert runs.position(route, runs.pieces["a"]) is None and runs.position(route, runs.pieces["b"]) is None
    assert runs.position(route, runs.pieces["w3"]) is None
    # a unit that is the corner square and no more is a recessed corner unit, give or take join_gap_in either way
    for off, width in ((176, 24), (175.5, 24.5), (176.5, 23.5)):
        runs, route, _ = corner_route(tall("sq", "w1", off, width))
        assert runs.position(route, runs.pieces["sq"]) == "corner", off
    runs, route, _ = corner_route(tall("sq", "w1", 172, 28))               # 4 in past the square: between
    assert runs.position(route, runs.pieces["sq"]) == "between"


def test_a_route_on_one_run_is_the_gap_between_the_two_items_either_way_round():
    fx = [piece("a", "w1", 20, 30, "sink"), piece("m", "w1", 60, 20, "tall-cabinet", height=84), piece("b", "w1", 100, 30, "range", height=36)]
    runs, _, _ = build(fx)
    for x, y in ((0, 2), (2, 0)):
        route = runs.route(fx[x], fx[y])
        (leg,) = route.legs
        assert (leg.lo, leg.hi) == (pytest.approx(50), pytest.approx(100))
        assert runs.position(route, runs.pieces["m"]) == "between"
    touching = [piece("a", "w1", 20, 30, "sink"), piece("b", "w1", 50, 30, "range", height=36)]
    runs, _, _ = build(touching)
    assert runs.route(touching[0], touching[1]).length == 0


def test_a_route_goes_round_two_corners_and_takes_the_shortest_way_round_a_closed_room():
    # counters in every corner so every corner joins; the sink on the east wall and the range on the west wall
    fx = [piece("a", "w2", 100, 30, "sink"), piece("b", "w4", 30, 30, "range", height=36),
          piece("t", "w3", 100, 24, "tall-cabinet", height=84), piece("s", "w1", 100, 24, "tall-cabinet", height=84),
          piece("c12", "w1", 160, 40), piece("c21", "w2", 0, 40), piece("c23", "w2", 110, 40), piece("c32", "w3", 0, 40),
          piece("c34", "w3", 160, 40), piece("c43", "w4", 0, 40), piece("c41", "w4", 110, 40), piece("c14", "w1", 0, 40)]
    runs, _, _ = build(fx)
    route = runs.route(fx[0], fx[1])
    # north way: 20 on the east wall, the 200 in north wall, 30 on the west wall; south way: 100 + 200 + 90
    assert [leg.run.key for leg in route.legs] == ["wall:w2", "wall:w3", "wall:w4"]
    assert route.length == pytest.approx(20 + 200 + 30)
    assert runs.position(route, runs.pieces["t"]) == "between" and runs.position(route, runs.pieces["s"]) is None
    back = runs.route(fx[1], fx[0])
    assert [leg.run.key for leg in back.legs] == ["wall:w4", "wall:w3", "wall:w2"] and back.length == pytest.approx(250)


def test_no_route_round_an_outside_corner_or_from_a_freestanding_item():
    points = [(0, 0), (200, 0), (200, 100), (100, 100), (100, 200), (0, 200)]
    fx = [piece("a", "w3", 10, 30, "sink"), piece("b", "w4", 10, 30, "range", height=36),
          {"id": "isl", "kind": "island", "position": [50, 50], "rotation": 0, "width": 60, "depth": 36, "height": 36}]
    runs, _, _ = build(fx, points=points)
    assert runs.route(fx[0], fx[1]) is None                      # w3 and w4 meet at the reflex corner, and nothing else joins them
    assert runs.route(fx[0], fx[2]) is None and runs.route(fx[2], fx[0]) is None
    assert runs.route(fx[0], {"id": "ghost", "kind": "sink"}) is None


# --------------------------------------------------------------------------- corners that are not square

def along(points, wall_i, s, d, w, dep, wid, kind="base-cabinet", height=36, tag=True, turn=0.0, **kw):
    """A box placed by position and rotation: `s` along wall `wall_i` from its start, `d` out from the wall line."""
    a, b = points[wall_i], points[(wall_i + 1) % len(points)]
    length = math.dist(a, b)
    u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    n = (-u[1], u[0])
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    if not Polygon(points).contains(Point(mid[0] + n[0] * 2, mid[1] + n[1] * 2)):
        n = (-n[0], -n[1])
    c = (a[0] + u[0] * (s + w / 2) + n[0] * (d + dep / 2), a[1] + u[1] * (s + w / 2) + n[1] * (d + dep / 2))
    out = {"id": wid, "kind": kind, "position": list(c), "rotation": math.degrees(math.atan2(u[1], u[0])) + turn,
           "width": w, "depth": dep, "height": height, **kw}
    if tag is True:
        out["wall"] = f"w{wall_i + 1}"
    elif tag:
        out["wall"] = tag
    return out


def parallelogram(theta, la=240.0, lb=240.0):
    """A room whose interior angle at the origin is `theta` degrees; wall w1 runs from the origin along +x, wall w4 comes
    back to the origin along the other side."""
    t = math.radians(theta)
    a_end, b_end = (la, 0.0), (lb * math.cos(t), lb * math.sin(t))
    return [(0.0, 0.0), a_end, (a_end[0] + b_end[0], a_end[1] + b_end[1]), b_end]


def front_path(theta, da, db, f0, wb):
    """The frontage from the point f0 along wall w1 to the end of a counter wb long on wall w4, along the two front lines,
    worked out with shapely from the room's geometry (not with counters.py)."""
    t = math.radians(theta)
    ub, ua = (math.cos(t), math.sin(t)), (1.0, 0.0)
    na, nb = (0.0, 1.0), (math.sin(t), -math.cos(t))             # both point into the room
    front_a = LineString([(-1000 * ua[0] + na[0] * da, -1000 * ua[1] + na[1] * da), (1000 + na[0] * da, na[1] * da)])
    front_b = LineString([(-1000 * ub[0] + nb[0] * db, -1000 * ub[1] + nb[1] * db),
                          (1000 * ub[0] + nb[0] * db, 1000 * ub[1] + nb[1] * db)])
    p = front_a.intersection(front_b)
    start = Point(f0, da)
    end = Point(ub[0] * wb + nb[0] * db, ub[1] * wb + nb[1] * db)
    return start.distance(p) + p.distance(end)


def l_room_layout(theta, da, db, f0, wb, turn=0.0, tags=(True, True)):
    pts = parallelogram(theta)
    lb = math.dist(pts[3], pts[0])
    fx = [along(pts, 0, f0, 0, 30, 30, "t", "refrigerator", height=70),
          along(pts, 0, 0, 0, f0, da, "a", tag=tags[0], turn=turn),
          along(pts, 3, lb - wb, 0, wb, db, "b", tag=tags[1], turn=turn)]
    return pts, fx


@pytest.mark.parametrize("theta", [91, 95, 100, 110, 120, 135, 150, 160])
def test_a_corner_that_is_not_square_is_clipped_at_the_front_line_crossing(theta):
    db = 30 if theta <= 135 else 24         # unequal depths at a very open corner put the crossing behind a counter's start
    pts, fx = l_room_layout(theta, 24, db, 80, 60)
    runs, *_ = build(fx, points=pts)
    side = runs.sides(fx[0])["right"]
    assert side.corner and side.length == pytest.approx(front_path(theta, 24, db, 80, 60), abs=0.01)
    assert side.pieces == ["a", "b"]


@pytest.mark.parametrize("theta", [80, 85, 89, 90, 91, 100])
@pytest.mark.parametrize("tag", [True, "w4", None])
def test_the_frontage_round_a_near_square_corner_does_not_depend_on_which_wall_the_corner_piece_is_tagged_to(theta, tag):
    pts, fx = l_room_layout(theta, 24, 24, 80, 60)
    fx[1] = along(pts, 0, 24, 0, 56, 24, "a")
    fx.append(along(pts, 0, 0, 0, 24, 24, "sq", tag=("w1" if tag is True else tag)))
    runs, *_ = build(fx, points=pts)
    side = runs.sides(fx[0])["right"]
    # a corner cabinet tagged to the other wall is read against that wall's axis: a few tenths off at 10 degrees
    assert side.length == pytest.approx(front_path(theta, 24, 24, 80, 60), abs=0.05 + (0.16 * abs(theta - 90) if tag == "w4" else 0))
    assert side.corner


@pytest.mark.parametrize("theta", [170, 175, 179])
def test_a_joint_within_the_straight_joint_angle_is_not_a_corner_but_is_still_clipped_at_the_exact_crossing(theta):
    pts, fx = l_room_layout(theta, 24, 24, 80, 60)
    runs, *_ = build(fx, points=pts)
    side = runs.sides(fx[0])["right"]
    assert not side.corner and side.length == pytest.approx(front_path(theta, 24, 24, 80, 60), abs=0.01)
    assert 140 - 24 * 2 * math.tan(math.radians((180 - theta) / 2)) - 0.02 <= side.length < 140       # the clip tends to 0


@pytest.mark.parametrize("theta", [150, 160, 170, 175, 179])
def test_unequal_depths_at_a_nearly_straight_joint_clip_a_few_inches_not_the_far_crossing(theta):
    pts, fx = l_room_layout(theta, 24, 30, 80, 60)
    runs, *_ = build(fx, points=pts)
    side = runs.sides(fx[0])["right"]
    assert 140 - 54 * math.tan(math.radians((180 - theta) / 2)) - 0.02 <= side.length < 140


@pytest.mark.parametrize("theta,over", [(115, 0.0), (118, 1.15), (121, 2.79), (125, 4.22)])
def test_the_clip_cap_takes_over_from_the_exact_crossing_past_about_118_degrees_when_the_depths_differ(theta, over):
    """A 16 in counter then a 36 in one: the exact front-line crossing is replaced by (d_a + d_b) tan((180 - theta) / 2) once
    that is smaller, so the frontage is `over` in longer than the exact path (a documented limit, measured)."""
    pts = parallelogram(theta)
    lb = math.dist(pts[3], pts[0])
    fx = [along(pts, 0, 90, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 0, 0, 90, 16, "a"), along(pts, 3, lb - 70, 0, 70, 36, "b")]
    got = max(v.length for v in build(fx, points=pts)[0].sides(fx[0]).values())
    assert got - front_path(theta, 16, 36, 90, 70) == pytest.approx(over, abs=0.05)


@pytest.mark.parametrize("bend", [-2.0, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0])
def test_a_wall_that_bends_a_degree_or_two_is_one_straight_run(bend):
    pts = [(0, 0), (100, 0), (200, 100 * math.tan(math.radians(bend))), (200, 150), (0, 150)]
    fx = [piece("t", "w1", 20, 30, "refrigerator", height=70), piece("a", "w1", 50, 50), along(pts, 1, 0, 0, 80, 24, "b")]
    runs, *_ = build(fx, points=pts)
    left = runs.sides(fx[0])["left"]
    clip = 2 * 24 * math.tan(math.radians(bend / 2)) if bend > 0 else 0.0           # an inside bend clips, an outside one doesn't
    assert left.length == pytest.approx(130 - clip, abs=0.05) and left.pieces == ["a", "b"] and not left.corner


def corner_case(rng):
    """One random L layout (and sometimes an empty wall): (the model's near-corner side, the expected length, the expected
    side name, the layout's description)."""
    theta = rng.choice([rng.uniform(80, 100), rng.uniform(80, 100), 90.0, 91.0, 89.0, rng.uniform(100, 160)])
    da, db = rng.choice([24, 30, 36]), rng.choice([24, 30, 36])
    if theta > 110:
        db = da                                     # (unequal depths at a very open corner are capped, see counters.py)
    f0, wb = rng.uniform(70, 120), rng.uniform(50, 90)
    near_square = 80 <= theta <= 100
    turn = rng.choice([-1.0, 0.0, 1.0]) if near_square else 0.0
    start = rng.choice([0.0, 0.4, -0.4]) if near_square else 0.0      # the near counter stops short of, or runs past, the corner
    empty = rng.random() < 0.2                      # no counter on the second wall: the run must not turn the corner
    pts = parallelogram(theta)
    lb = math.dist(pts[3], pts[0])
    fx = [along(pts, 0, f0, 0, 30, 30, "t", "refrigerator", height=70),
          along(pts, 0, max(start, 0.0), 0, f0 - max(start, 0.0), da, "a", turn=turn)]
    if not empty:
        fx.append(along(pts, 3, lb - wb, 0, wb, db, "b", turn=turn))
    tag = None
    if near_square and da == db and not empty and rng.random() < 0.5:        # a corner cabinet, tagged to either wall or to none
        tag = rng.choice(["w1", "w4", None])
        fx.append(along(pts, 0, 0, 0, da, da, "sq", tag=tag, turn=turn))
    walls = {"w1": {"from": [0.0, 0.0], "to": list(pts[1])}, "w4": {"from": list(pts[3]), "to": [0.0, 0.0]}}
    for wid in walls:
        if rng.random() < 0.5:
            walls[wid]["from"], walls[wid]["to"] = walls[wid]["to"], walls[wid]["from"]       # a wall drawn the other way
    poly = Polygon(pts if rng.random() < 0.5 else pts[::-1])                                   # either winding
    shapes = {f["id"]: footprint(f, walls, poly) for f in fx}
    got = counters.Runs(fx, shapes, walls, poly, VALUES).sides(fx[0])
    # facing wall w1 from inside the room (looking along -n, n its inward normal), the corner at the origin is on the left
    # when the wall runs towards +x and on the right when it is drawn the other way
    u = (pts[1][0] / math.dist(pts[1], (0, 0)), 0.0)
    if walls["w1"]["from"] != [0.0, 0.0]:
        u = (-u[0], 0.0)
    n = (0.0, 1.0)
    left = (n[1], -n[0])                                    # the left of the look direction (-n)
    corner_dir = (-1.0, 0.0)                               # from the fridge towards the corner
    name = "left" if left[0] * corner_dir[0] + left[1] * corner_dir[1] > 0 else "right"
    want = f0 if empty else front_path(theta, da, db, f0, wb)
    other = "right" if name == "left" else "left"
    slack = 0.0
    if tag == "w4":
        slack = 0.0075 * da * abs(theta - 90)
    return got[name], got[other], want, abs(start) + slack, (turn, tag, empty, theta)


def test_the_corner_frontage_matches_an_independent_shapely_walk_for_random_l_layouts():
    """Bounds measured over 3000 layouts: exact (0.0 in) when the pieces are flush and square to their walls; 0.4 in when a
    counter stops short of or runs past the corner (that gap or overlap itself); up to 0.14 in more from a 1 degree turn;
    and for a corner cabinet tagged to the other wall nothing below 90 degrees and, above it, 0.006 x its depth in per degree (1.44,
    1.8 and 2.16 in at 100 degrees for 24, 30 and 36 in deep; 0.2 to 0.3 in at 91). The tolerance below is 0.0075 x depth per degree.
    The tolerance is those, plus 0.2 in."""
    rng = random.Random(7)
    for case in range(300):
        side, other, want, extra, info = corner_case(rng)
        assert other.length == 0 and not other.corner, (case, info)                    # the right side is the one measured
        assert abs(side.length - want) <= 0.2 + extra + (0.15 if info[0] else 0), (case, info, side.length, want)
        assert side.corner is (not info[2]), (case, info)


# --------------------------------------------------------------------------- a corner from either wall

def test_a_tall_item_on_the_return_wall_at_the_front_line_of_the_first_run_ends_that_run_at_its_own_front():
    for kind, depth, height, want in (("tall-cabinet", 24, 84, 46), ("refrigerator", 30, 70, 40)):
        fx = [piece("s", "w1", 100, 30, "sink"), piece("a", "w1", 130, 70), piece("p", "w2", 24, 30, kind, height=height, depth=depth)]
        runs, *_ = build(fx)
        left = runs.sides(fx[0])["left"]
        assert left.length == pytest.approx(want) and left.pieces == ["a"] and left.next_item == "p", kind


def test_a_counter_beside_a_fridge_on_the_other_wall_counts_the_same_whichever_wall_it_is_tagged_to():
    out = []
    for tag in ("w2", None):
        fx = [piece("t", "w1", 146, 30, "refrigerator", height=70), {**piece("b", "w2", 0, 60), "wall": tag} if tag else
              {"id": "b", "kind": "base-cabinet", "position": [188, 30], "rotation": 90, "width": 60, "depth": 24, "height": 36}]
        runs, *_ = build(fx)
        side = runs.sides(fx[0])["left"]
        out.append((round(side.length, 3), side.corner))
    assert out == [(36.0, True)] * 2


# --------------------------------------------------------------------------- scanned islands, undercounter units

def box(pid, kind, cx, cy, w, d, rot=0.0, h=36, **kw):
    return {"id": pid, "kind": kind, "position": [cx, cy], "rotation": rot, "width": w, "depth": d, "height": h, **kw}


def test_collinear_island_pieces_that_touch_are_one_run_and_a_sink_between_them_is_in_it():
    fx = [box("i1", "island", 60, 75, 40, 36), box("s", "sink", 100, 75, 40, 24), box("i2", "island", 132, 75, 24, 36),
          box("dw", "dishwasher", 159, 75, 30, 24)]
    runs, *_ = build(fx)
    assert len(runs.free_runs) == 1
    sides = runs.sides(fx[1])
    assert set(sides) == {"west end", "east end"}
    assert sides["west end"].length == pytest.approx(40) and sides["west end"].pieces == ["i1"]
    assert sides["east end"].pieces == ["i2", "dw"] and sides["east end"].length == pytest.approx(54)


def test_an_item_that_stands_in_no_run_has_no_sides():
    fx = [piece("c", "w1", 0, 60), box("f", "refrigerator", 100, 75, 30, 30, h=70)]
    runs, *_ = build(fx)
    assert runs.sides(fx[1]) is None and runs.placed(fx[1]) is None
    assert runs.under(fx[1]).length == 0 and runs.straight(fx[1], "left", 36).length == 0


def test_an_undercounter_unit_between_counters_carries_the_run_but_a_sink_or_cooktop_does_not():
    fx = [piece("s", "w1", 40, 30, "sink"), piece("b1", "w1", 70, 12), piece("uf", "w1", 82, 24, "refrigerator", height=34),
          piece("b2", "w1", 106, 30), piece("b0", "w1", 10, 30)]
    runs, *_ = build(fx)
    left = runs.sides(fx[0])["left"]
    assert left.length == pytest.approx(66) and left.pieces == ["b1", "uf", "b2"]
    assert runs.under(fx[2]).length == pytest.approx(24)
    fx = [piece("s", "w1", 40, 30, "sink"), piece("b1", "w1", 70, 12), piece("ck", "w1", 82, 24, "cooktop", height=2),
          piece("b2", "w1", 106, 30)]
    runs, *_ = build(fx)
    assert runs.sides(fx[0])["left"].length == pytest.approx(12) and runs.sides(fx[0])["left"].next_item == "ck"


def test_a_microwave_drawer_set_into_an_island_is_one_stretch_and_under_agrees():
    fx = [box("i", "island", 150, 100, 96, 42), box("mw", "microwave", 175, 90, 30, 22, h=15, mount_height=18),
          box("s", "sink", 130, 110, 30, 22)]
    runs, *_ = build(fx, points=[(0, 0), (300, 0), (300, 200), (0, 200)])
    assert [(round(a.s0, 1), round(a.s1, 1)) for a in runs.free_runs[0].stretches] == [(0.0, 13.0), (43.0, 96.0)]
    assert runs.under(fx[1]).length == pytest.approx(30)


def test_under_counts_only_what_the_blockers_leave_of_the_counter():
    fx = [piece("c", "w1", 0, 60), piece("ck", "w1", 20, 20, "cooktop", height=2),
          piece("mw", "w1", 0, 60, "microwave", height=15, mount_height=54)]
    runs, *_ = build(fx)
    assert runs.under(fx[2]).length == pytest.approx(40) and runs.under(fx[2]).pieces == ["c"]


def test_a_wall_oven_in_its_cabinet_looks_past_the_cabinet_for_counter():
    fx = [piece("c1", "w1", 10, 30), piece("cab", "w1", 40, 33, "tall-cabinet", height=84),
          piece("ov", "w1", 41.5, 30, "wall-oven", height=30, mount_height=30), piece("c2", "w1", 73, 30)]
    runs, *_ = build(fx)
    sides = runs.sides(fx[2])
    assert sides["left"].length == pytest.approx(30) and sides["right"].length == pytest.approx(30)


def test_a_level_keeps_only_the_counters_at_that_height():
    fx = [piece("t", "w1", 60, 30, "refrigerator", height=70), piece("a", "w1", 90, 30), piece("bar", "w1", 120, 30, height=42)]
    runs, *_ = build(fx)
    assert runs.sides(fx[0])["left"].length == pytest.approx(60)
    assert runs.sides(fx[0], level=(36, 1, 1))["left"].length == pytest.approx(30)
    assert runs.sides(fx[0], level=(42, 1, 1))["left"].length == pytest.approx(0)


# --------------------------------------------------------------------------- thresholds the values decide

def test_a_blocker_narrower_than_the_join_gap_sitting_in_a_gap_still_ends_the_stretch():
    fx = [piece("a", "w1", 0, 30), piece("post", "w1", 30.2, 0.6, "tall-cabinet", height=84), piece("b", "w1", 31, 30),
          piece("t", "w1", 61, 30, "refrigerator", height=70)]
    runs, *_ = build(fx)
    right = runs.sides(fx[3])["right"]
    assert right.length == pytest.approx(30) and right.pieces == ["b"] and right.next_item == "post"


def test_a_cooktop_recorded_only_by_its_thickness_still_cuts_the_counter_it_is_set_into():
    fx = [piece("c", "w1", 0, 60), piece("ck", "w1", 20, 20, "cooktop", height=0.5),
          piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, *_ = build(fx)
    assert [(round(s.s0), round(s.s1)) for s in runs.wall_runs["w1"].stretches] == [(0, 20), (40, 60)]
    assert runs.sides(fx[2])["right"].length == pytest.approx(20)


def test_a_counter_slab_within_height_slack_of_a_unit_below_it_runs_over_it():
    fx = [piece("slab", "w1", 0, 100, "counter", height=1, mount_height=35), piece("ov", "w1", 40, 30, "wall-oven", height=35.5),
          piece("t", "w1", 100, 30, "refrigerator", height=70)]
    runs, *_ = build(fx)
    assert runs.sides(fx[2])["right"].length == pytest.approx(100)
    fx[0]["mount_height"] = 34                                              # 1.5 in below the unit's top: the unit stands in it
    runs, *_ = build(fx)
    assert runs.sides(fx[2])["right"].length == pytest.approx(30)


@pytest.mark.parametrize("unit_height,carried", [(27.5, False), (27.2, False), (26.9, True), (20, True)])
def test_an_undercounter_unit_is_carried_only_when_lower_than_the_counter_by_more_than_the_drop(unit_height, carried):
    fx = [piece("s", "w1", 0, 30, "sink"), piece("a1", "w1", 30, 30, height=28.2), piece("u", "w1", 60, 24, "dishwasher", height=unit_height),
          piece("a2", "w1", 84, 30, height=28.2)]
    runs, *_ = build(fx)
    right = runs.sides(fx[0])["left"]
    assert right.length == pytest.approx(84 if carried else 30)
    assert right.next_item == (None if carried else "u")


@pytest.mark.parametrize("gap,corner", [(0.0, True), (0.5, True), (1.0, True), (1.5, False)])
def test_two_wall_ends_within_corner_in_of_each_other_are_one_corner(gap, corner):
    walls = walls_of(RECT)
    walls["w1"]["to"] = [200 - gap, 0]
    poly = Polygon(RECT)
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 100 - gap), piece("b", "w2", 0, 80)]
    shapes = {f["id"]: footprint(f, walls, poly) for f in fx}
    runs = counters.Runs(fx, shapes, walls, poly, VALUES)
    left = runs.sides(fx[0])["left"]
    assert left.corner is corner and left.length == pytest.approx(132 - gap if corner else 100 - gap, abs=0.01)


@pytest.mark.parametrize("cy,inside", [(91.0, True), (93.0, True), (97.0, False)])
def test_a_sink_is_set_into_an_island_when_half_of_it_or_more_overlaps(cy, inside):
    fx = [box("i", "island", 100, 75, 80, 36), box("s", "sink", 100, cy, 30, 20)]
    runs, *_ = build(fx)
    assert (runs.host_of(fx[1]) is not None) is inside and (runs.sides(fx[1]) is not None) is inside


def test_a_housing_that_covers_half_the_item_or_more_moves_the_reference_point_past_it():
    fx = [piece("c1", "w1", 10, 30), piece("cab", "w1", 50, 30, "tall-cabinet", height=84),
          piece("ov", "w1", 41.5, 30, "wall-oven", height=30, mount_height=30), piece("c2", "w1", 80, 30)]
    runs, *_ = build(fx)
    assert runs.sides(fx[2])["left"].length == pytest.approx(30)              # the cabinet covers 72% of the oven's span
    fx[1] = piece("cab", "w1", 65, 30, "tall-cabinet", height=84)             # covers 22%: just a neighbour that overlaps
    fx[3] = piece("c2", "w1", 95, 30)
    runs, *_ = build(fx)
    left = runs.sides(fx[2])["left"]
    assert left.length == 0 and left.next_item == "cab"


def test_a_level_takes_a_top_within_its_tolerance_and_no_further():
    fx = [piece("t", "w1", 60, 30, "refrigerator", height=70), piece("a", "w1", 90, 30, height=36.9),
          piece("b", "w1", 120, 30, height=37.5)]
    runs, *_ = build(fx)
    assert runs.sides(fx[0], level=(36, 1, 1))["left"].length == pytest.approx(30)


@pytest.mark.parametrize("shift,one", [(8.0, True), (12.0, False)])
def test_freestanding_pieces_are_one_run_only_when_their_centre_lines_nearly_agree(shift, one):
    fx = [box("i1", "island", 60, 75, 40, 36), box("i2", "island", 100, 75 + shift, 40, 36)]
    runs, *_ = build(fx)
    assert (len(runs.free_runs) == 1) is one


@pytest.mark.parametrize("theta,corner", [(169, True), (171, False)])
def test_a_bend_beyond_straight_joint_deg_is_a_corner_and_within_it_is_not(theta, corner):
    pts, fx = l_room_layout(theta, 24, 24, 80, 60)
    runs, *_ = build(fx, points=pts)
    side = runs.sides(fx[0])["right"]
    assert side.corner is corner


def test_a_counter_set_off_its_wall_is_clipped_at_its_own_front_line():
    pts = parallelogram(90)
    lb = math.dist(pts[3], pts[0])
    fx = [along(pts, 0, 80, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 0, 3, 80, 24, "a"),
          along(pts, 3, lb - 60, 0, 60, 24, "b")]
    runs, *_ = build(fx, points=pts)
    assert runs.sides(fx[0])["right"].length == pytest.approx(80 - 24 + 60 - 27, abs=0.01)


def test_an_untagged_counter_within_attach_in_of_a_wall_belongs_to_it_and_one_further_away_does_not():
    fx = [piece("t", "w1", 0, 30, "refrigerator", height=70), box("c", "base-cabinet", 45, 14, 30, 24)]
    runs, *_ = build(fx)
    assert runs.sides(fx[0])["left"].length == pytest.approx(30) and not runs.free_runs
    fx[1] = box("c", "base-cabinet", 45, 17, 30, 24)                           # 5 in off the wall
    runs, *_ = build(fx)
    assert runs.sides(fx[0])["left"].length == 0 and len(runs.free_runs) == 1


@pytest.mark.parametrize("turn", [40.0, 50.0, 130.0, 140.0, -40.0, -50.0])
def test_a_piece_turned_well_off_the_wall_is_read_along_the_side_nearer_the_wall_axis(turn):
    fx = [box("p", "base-cabinet", 100, 20, 60, 24, rot=turn, wall="w1")]
    runs, *_ = build(fx)
    p = runs.pieces["p"]
    along_len, other = (60, 24) if abs(math.cos(math.radians(turn))) >= abs(math.sin(math.radians(turn))) else (24, 60)
    half = along_len * (abs(math.cos(math.radians(turn))) if along_len == 60 else abs(math.sin(math.radians(turn)))) / 2
    assert (p.s0, p.s1) == pytest.approx((100 - half, 100 + half), abs=0.01)
    assert p.depth == pytest.approx(other)


def test_across_takes_a_row_of_slightly_turned_counters_as_one_surface():
    pts = room_80()
    fx = [piece("t", "w1", 100, 36, "refrigerator", depth=30, height=70), along(pts, 2, 70, 0, 20, 24, "n1", turn=3.0),
          along(pts, 2, 90, 0, 20, 24, "n2", turn=-3.0)]
    runs, walls, poly = build(fx, points=pts)
    edge = front_edges_of(runs.shapes["t"], fx[0], walls, poly)[0]
    hits = runs.across(fx[0], edge, 48)
    assert hits and max(h.length for h in hits) == pytest.approx(40, abs=0.5) and set(hits[0].pieces) == {"n1", "n2"}


def test_across_reports_the_nearest_face_of_a_surface_whose_pieces_have_different_depths():
    pts = room_80()
    fx = [piece("t", "w1", 100, 36, "refrigerator", depth=30, height=70), piece("n1", "w3", 70, 20, depth=24),
          piece("n2", "w3", 90, 20, depth=18)]
    runs, walls, poly = build(fx, points=pts)
    edge = front_edges_of(runs.shapes["t"], fx[0], walls, poly)[0]
    (hit,) = runs.across(fx[0], edge, 48)
    assert hit.gap == pytest.approx(80 - 24 - 30)


# --------------------------------------------------------------------------- odd inputs

def test_a_wall_of_no_length_makes_no_run_and_pieces_tagged_to_it_are_ignored():
    walls = walls_of(RECT)
    poly = Polygon(RECT)
    fx = [piece("t", "w1", 0, 30, "refrigerator", height=70), piece("x", "w1", 30, 30)]
    shapes = {f["id"]: footprint(f, walls, poly) for f in fx}
    walls["w5"] = {"from": [50, 0], "to": [50, 0]}
    fx[1]["wall"] = "w5"
    runs = counters.Runs(fx, shapes, walls, poly, VALUES)
    assert runs.sides(fx[0])["left"].length == 0


def test_a_wall_that_doubles_back_on_another_is_not_a_corner():
    pts = [(0, 0), (200, 0), (200, 150), (0, 150)]
    walls = walls_of(pts)
    walls["w5"] = {"from": [200, 0], "to": [100, 0]}                      # folds back along w1
    poly = Polygon(pts)
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, 100)]
    shapes = {f["id"]: footprint(f, walls, poly) for f in fx}
    runs = counters.Runs(fx, shapes, walls, poly, VALUES)
    assert runs.sides(fx[0])["left"].length == pytest.approx(100)


def test_an_unplaced_item_set_into_an_island_is_placed_in_it_though_it_is_not_a_piece():
    fx = [box("i", "island", 100, 75, 80, 36), box("mw", "microwave", 100, 75, 20, 18, h=12)]      # no mount height: not a piece
    runs, *_ = build(fx)
    assert "mw" not in runs.pieces and runs.placed(fx[1]) is not None and runs.host_of(fx[1]).id == "i"


def test_straight_on_a_side_the_run_does_not_have_is_empty():
    fx = [piece("c", "w1", 0, 60), piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, *_ = build(fx)
    assert runs.straight(fx[1], "north end", 36).length == 0


# --------------------------------------------------------------------------- review round 2

D2_ROOM = [(0, 0), (200, 0), (200, 150), (0, 150)]
D2_WALLS = {"S": {"from": [0, 0], "to": [200, 0]}, "E": {"from": [200, 0], "to": [200, 150]},
            "N": {"from": [200, 150], "to": [0, 150]}, "W": {"from": [0, 150], "to": [0, 0]}}


@pytest.mark.parametrize("gap_to_n", [0, 0.5, 2, 6, 12])
@pytest.mark.parametrize("rot", [90, 89.5, 90.5, 89])
def test_a_wall_with_no_counter_of_its_own_makes_no_corner_round_a_sink_at_its_end(gap_to_n, rot):
    """A counter on the east wall, nothing on the north wall: the counter in the corner is not a run round the corner."""
    yend = 150 - gap_to_n
    fx = [box("a", "base-cabinet", 100, 12, 60, 24, 0, wall="S"), box("s", "sink", 188, yend - 42, 24, 24, -90, wall="E"),
          box("d", "base-cabinet", 188, yend - 15, 30, 24, rot, wall="E")]
    walls, poly = D2_WALLS, Polygon(D2_ROOM)
    shapes = {f["id"]: footprint(f, walls, poly) for f in fx}
    left = counters.Runs(fx, shapes, walls, poly, VALUES).sides(fx[1])["left"]
    assert left.length == pytest.approx(30, abs=0.6) and not left.corner and left.pieces == ["d"]


def test_a_cooktop_over_an_undercounter_oven_cuts_the_counter_and_the_oven_gives_no_counter_above_it():
    fx = [piece("c1", "w1", 0, 40), piece("ov", "w1", 40, 30, "wall-oven", height=30), piece("ck", "w1", 40, 30, "cooktop", height=36),
          piece("c2", "w1", 70, 40)]
    runs, *_ = build(fx)
    assert [(s.s0, s.s1) for s in runs.wall_runs["w1"].stretches] == [(0, 40), (70, 110)] and runs.pieces["ov"].carried
    assert runs.under(fx[1]).length == 0


def test_an_island_cooktop_over_an_oven_cuts_the_island():
    fx = [box("i", "island", 150, 100, 96, 42), box("ck", "cooktop", 150, 100, 30, 21), box("ov", "wall-oven", 150, 100, 30, 24, h=30)]
    runs, *_ = build(fx, points=[(0, 0), (300, 0), (300, 200), (0, 200)])
    assert [(round(s.s0), round(s.s1)) for s in runs.free_runs[0].stretches] == [(0, 33), (63, 96)]
    assert runs.under(fx[2]).length == 0


def test_a_range_never_carries_the_run_whatever_its_scanned_height():
    fx = [piece("c0", "w1", 0, 20), piece("s", "w1", 20, 30, "sink"), piece("c1", "w1", 50, 20),
          piece("r", "w1", 70, 30, "range", height=34.5), piece("c2", "w1", 100, 20)]
    runs, *_ = build(fx)
    left = runs.sides(fx[1])["left"]
    assert left.length == pytest.approx(20) and left.next_item == "r"


def test_a_beverage_fridge_at_the_end_of_a_wall_with_a_taller_counter_beside_it_is_carried():
    fx = [piece("uf", "w1", 0, 24, "refrigerator", height=26), piece("b", "w1", 24, 30), piece("s", "w1", 54, 30, "sink")]
    runs, *_ = build(fx)
    assert runs.pieces["uf"].carried and runs.sides(fx[2])["right"].length == pytest.approx(54)
    assert runs.under(fx[0]).length == pytest.approx(24)
    fx = [piece("uf", "w1", 10, 24, "refrigerator", height=26), piece("b", "w1", 34, 30), piece("s", "w1", 64, 30, "sink")]
    runs, *_ = build(fx)                                      # 10 in from the wall end: carried all the same (one taller neighbour)
    assert runs.pieces["uf"].carried and runs.sides(fx[2])["right"].length == pytest.approx(54)


def test_an_undercounter_unit_with_one_taller_neighbour_is_carried_whatever_ends_the_run_on_its_other_side():
    # base | beverage fridge | range | base: the unit is carried, the range ends the stretch (64 in)
    fx = [piece("b0", "w1", 0, 40), piece("bf", "w1", 40, 24, "refrigerator", height=34), piece("r", "w1", 64, 30, "range", height=36),
          piece("b1", "w1", 94, 40), piece("s", "w1", 140, 30, "sink"), piece("b2", "w1", 170, 40)]
    runs, *_ = build(fx)
    assert runs.pieces["bf"].carried
    assert [(round(x.s0), round(x.s1)) for x in runs.wall_runs["w1"].stretches][:2] == [(0, 64), (94, 134)]
    assert runs.sides(fx[2])["right"].length == pytest.approx(64) and runs.sides(fx[2])["left"].length == pytest.approx(40)
    # a tall fridge (taller than the counter) is not an undercounter unit
    tall = [piece("b0", "w1", 0, 40), piece("t", "w1", 40, 24, "refrigerator", height=70), piece("s", "w1", 64, 30, "sink")]
    assert not build(tall)[0].pieces["t"].carried


def test_a_chain_of_undercounter_units_between_counters_is_carried_whole():
    fx = [piece("c0", "w1", 0, 40), piece("bf", "w1", 40, 24, "refrigerator", height=34), piece("im", "w1", 64, 15, "refrigerator", height=34),
          piece("c1", "w1", 79, 40), piece("s", "w1", 119, 30, "sink"), piece("c2", "w1", 149, 40)]
    runs, *_ = build(fx)
    assert runs.pieces["bf"].carried and runs.pieces["im"].carried
    assert runs.sides(fx[4])["right"].length == pytest.approx(119)
    chain = [piece("c0", "w1", 0, 40), piece("bf", "w1", 40, 24, "refrigerator", height=34), piece("im", "w1", 64, 15, "refrigerator", height=34),
             piece("r", "w1", 79, 30, "range", height=36)]       # the second unit touches only the first: carried through it
    assert build(chain)[0].pieces["im"].carried
    two = [piece("bf", "w1", 40, 24, "refrigerator", height=34), piece("im", "w1", 64, 15, "refrigerator", height=34),
           piece("s", "w1", 119, 30, "sink")]            # no counter beside either: nothing to carry
    assert not any(p.carried for p in build(two)[0].pieces.values())


def _bend_room(bend):
    return [(0, 0), (100, 0), (200, 100 * math.tan(math.radians(bend))), (200, 150), (0, 150)]


@pytest.mark.parametrize("bend,joins", [(-10.0, True), (-10.5, False)])
def test_an_outward_bend_within_the_straight_joint_angle_continues_the_run_with_no_clip(bend, joins):
    pts = _bend_room(bend)
    fx = [piece("t", "w1", 20, 30, "refrigerator", height=70), piece("a", "w1", 50, 50), along(pts, 1, 0, 0, 80, 24, "b")]
    runs, *_ = build(fx, points=pts)
    left = runs.sides(fx[0])["left"]
    assert (left.length == pytest.approx(130, abs=0.01)) is joins and not left.corner
    if not joins:
        assert left.length == pytest.approx(50)


@pytest.mark.parametrize("gap,joins", [(0.5, True), (1.0, True), (1.5, False), (3.0, False)])
def test_a_counter_short_of_an_outward_bend_joins_across_it_only_within_the_join_gap(gap, joins):
    pts = _bend_room(-5.0)
    fx = [piece("t", "w1", 20, 30, "refrigerator", height=70), piece("a", "w1", 50, 50 - gap), along(pts, 1, 0, 0, 80, 24, "b")]
    runs, *_ = build(fx, points=pts)
    assert (runs.sides(fx[0])["left"].length > 50) is joins


@pytest.mark.parametrize("a_end,joins", [(175.0, True), (174.0, False), (172.0, False)])
def test_a_counter_short_of_the_other_runs_front_line_joins_only_within_the_join_gap(a_end, joins):
    fx = [piece("t", "w1", 40, 60, "refrigerator", height=70), piece("a", "w1", 100, a_end - 100), piece("b", "w2", 24, 56)]
    runs, *_ = build(fx)
    assert runs.sides(fx[0])["left"].corner is joins


@pytest.mark.parametrize("phi", [2, 5, 9])
def test_a_shallow_bay_runs_through_both_joints_with_no_corner_and_a_clip_that_grows_with_the_angle(phi):
    run_x = 30.0
    dy = run_x * math.tan(math.radians(phi))
    pts = [(0, 0), (100, 0), (100 + run_x, -dy), (200 - run_x, -dy), (200, 0), (300, 0), (300, 200), (0, 200)]
    l1, l2 = math.dist(pts[1], pts[2]), math.dist(pts[2], pts[3])
    fx = [along(pts, 0, 30, 0, 10, 24, "t", "refrigerator", height=70), along(pts, 0, 40, 0, 60, 24, "c1"),
          along(pts, 1, 0, 0, l1, 24, "c2"), along(pts, 2, 0, 0, l2, 24, "c3"), along(pts, 3, 0, 0, l1, 24, "c4"),
          along(pts, 4, 0, 0, 60, 24, "c5")]
    runs, *_ = build(fx, points=pts)
    side = runs.sides(fx[0])["left"]
    wall = LineString([(40, 0), pts[1], pts[2], pts[3], pts[4], (260, 0)])
    front = max(wall.offset_curve(24, join_style=2), wall.offset_curve(-24, join_style=2), key=lambda g: g.bounds[3])
    exact = front.length                                                     # along the mitred 24 in front line, 40 to 260
    assert not side.corner and side.pieces == ["c1", "c2", "c3", "c4", "c5"]
    # the outward bend continues with no clip, so the run is short by the extra front line round it: 2 x 2 d tan(phi/2)
    assert exact - 4 * 24 * math.tan(math.radians(phi / 2)) - 0.05 <= side.length <= exact + 0.01


def test_a_blocker_hung_above_an_item_is_not_its_housing():
    fx = [piece("s", "w1", 40, 30, "sink"), piece("mw", "w1", 50, 40, "microwave", height=15, mount_height=40),
          piece("c", "w1", 70, 30)]
    runs, *_ = build(fx)
    right = runs.sides(fx[0])["right"]                    # (the microwave stands over the sink: nothing to shift past)
    high = runs.sides(fx[0])["left"]
    assert high.length == 0 and high.next_item == "mw" and right.length == 0


def test_two_runs_touching_across_a_unit_that_only_the_lower_piece_is_cut_by_are_one_stretch():
    fx = [piece("q", "w1", 0, 60, "counter", height=1, mount_height=35), piece("ov", "w1", 30, 30, "wall-oven", height=35.5),
          piece("p", "w1", 40, 50), piece("t", "w1", 90, 30, "refrigerator", height=70)]
    runs, *_ = build(fx)
    assert runs.sides(fx[3])["right"].length == pytest.approx(90)


@pytest.mark.parametrize("shift,runs_n", [(4.0, 1), (5.0, 1), (7.0, 2), (12.0, 2)])
def test_freestanding_pieces_of_different_depths_are_one_run_by_the_shallower_depth(shift, runs_n):
    fx = [box("i1", "island", 60, 75, 40, 20), box("i2", "island", 100, 75 + shift, 40, 36)]
    assert len(build(fx)[0].free_runs) == runs_n          # 0.25 x the shallower depth (20) is 5 in; the deeper would allow 9


def test_a_tall_island_off_the_floor_tagged_to_a_wall_it_does_not_stand_against_is_in_no_run():
    fx = [box("i", "island", 100, 40, 30, 24, wall="w1", mount_height=50)]
    runs, *_ = build(fx)
    assert runs.placed(fx[0]) is None


def test_an_oven_inside_a_longer_counter_slab_is_carried_and_a_unit_outside_it_is_not():
    fx = [piece("slab", "w1", 0, 60, "counter", height=2, mount_height=34), piece("ov", "w1", 20, 30, "wall-oven", height=26),
          piece("t", "w1", 60, 30, "refrigerator", height=70)]
    runs, *_ = build(fx)
    assert runs.pieces["ov"].carried and runs.under(fx[1]).length == pytest.approx(30)
    assert runs.sides(fx[2])["right"].length == pytest.approx(60)


def test_a_unit_a_hair_ahead_of_the_slab_over_it_is_still_carried_as_set_into_it():
    fx = [piece("slab", "w1", 20.5, 39.5, "counter", height=2, mount_height=34), piece("ov", "w1", 20, 30, "wall-oven", height=26)]
    runs, *_ = build(fx)
    assert runs.pieces["ov"].carried and runs.under(fx[1]).length == pytest.approx(30)


@pytest.mark.parametrize("theta", [170, 175])
def test_a_joint_within_the_straight_joint_angle_has_no_corner_square_so_a_unit_there_is_between(theta):
    pts = parallelogram(theta)
    lb = math.dist(pts[3], pts[0])
    fx = [along(pts, 0, 60, 0, 30, 24, "k", "sink"), along(pts, 3, lb - 90, 0, 30, 24, "r", "range", height=36),
          along(pts, 0, 0, 0, 1, 24, "u", "tall-cabinet", height=84), along(pts, 3, lb - 24, 0, 24, 24, "cb")]
    runs, *_ = build(fx, points=pts)
    route = runs.route(fx[0], fx[1])
    assert route is not None and len(route.legs) == 2
    assert runs._in_square(runs.pieces["u"].shape, runs.wall_runs["w1"], "low", runs.wall_runs["w4"], whole=True)   # a sliver in the wedge
    assert runs.corners[("wall:w1", "low")][0].straight
    assert runs.position(route, runs.pieces["u"]) == "between"


# ---- wall_of: where an item stands, by the way its width runs

def test_wall_of_an_item_touching_an_empty_side_wall_is_on_the_wall_it_runs_along():
    fx = [piece("dw", "w1", 176, 24, "dishwasher", height=34.5)]                      # x 176-200: touches the east wall at its end
    runs, *_ = build(fx)
    assert runs.wall_of(fx[0]) == "w1"
    scan = {"id": "s", "kind": "dishwasher", "position": [188, 12], "rotation": 0, "width": 24, "depth": 24, "height": 34.5, "wall": "w2"}
    runs, *_ = build([scan])
    assert runs.wall_of(scan) == "w1"                                                  # a 24 x 24 box: its width axis decides, not the tag


@pytest.mark.parametrize("width,depth", [(30, 34), (36, 30), (33, 33), (30, 40)])
def test_wall_of_a_corner_fridge_is_on_the_wall_its_width_runs_along_not_the_one_it_runs_along_longest(width, depth):
    fr = piece("fr", "w2", 0, width, "refrigerator", depth=depth, height=70)         # in the south-east corner, against the east wall
    runs, *_ = build([fr])
    assert runs.wall_of(fr) == "w2"
    scan = {"id": "s", "kind": "refrigerator", "position": [200 - depth / 2, width / 2], "rotation": 90, "width": width, "depth": depth,
            "height": 70, "wall": "w1"}                                                # placed by position: rotation 90 puts the width along the east wall
    runs, *_ = build([scan])
    assert runs.wall_of(scan) == "w2"
    turned = {**scan, "rotation": 270}
    runs, *_ = build([turned])
    assert runs.wall_of(turned) == "w2"                                                # rotation is read mod 180


def test_wall_of_falls_back_to_the_longest_run_when_the_width_axis_runs_along_none_of_the_walls():
    skew = {"id": "s", "kind": "refrigerator", "position": [184, 30], "rotation": 45, "width": 30, "depth": 30, "height": 70}
    runs, *_ = build([skew])
    assert runs.wall_of(skew) == "w2"
    loose = {"id": "m", "kind": "refrigerator", "position": [100, 75], "rotation": 0, "width": 30, "depth": 30, "height": 70}
    runs, *_ = build([loose])
    assert runs.wall_of(loose) is None
    bare = {"id": "b", "kind": "refrigerator", "position": [184, 30], "width": 30, "depth": 30, "height": 70}        # no rotation recorded: 0
    assert build([bare])[0].wall_of(bare) == "w2"


def test_position_says_between_for_a_unit_inside_the_corner_square_far_from_the_corner_point():
    # a sliver of the corner square at its far end (20 in from the corner) is not a recessed corner unit
    tall = lambda pid, off, w: piece(pid, "w1", off, w, "tall-cabinet", depth=24, height=84)
    runs, route, _ = corner_route(tall("far", 176, 4))
    assert runs.position(route, runs.pieces["far"]) == "between"
    runs, route, _ = corner_route(tall("near", 196, 4))
    assert runs.position(route, runs.pieces["near"]) == "corner"


# ---- review round 3: split walls, items at a joint, island neighbours

def test_a_short_middle_piece_of_a_split_wall_does_not_end_the_run():
    dy = 12 * math.tan(math.radians(1))
    pts = [(0, 0), (168, 0), (168, 144), (100, 144), (88, 144 + dy), (0, 144 + dy)]
    fx = [along(pts, 2, 0, 0, 20, 24, "t", "refrigerator", height=70), along(pts, 2, 20, 0, 60, 24, "a"), along(pts, 4, 0, 0, 50, 24, "b")]
    runs, *_ = build(fx, points=pts)
    left = runs.sides(fx[0])["left"]
    assert left.length == pytest.approx(109.58, abs=0.05) and left.pieces == ["a", "b"] and not left.corner
    assert runs.straight(fx[0], "left", 36).length == pytest.approx(109.58, abs=0.05)


@pytest.mark.parametrize("chamfer,length", [(2, 184), (4, 186), (6, 188), (8, 190), (12, 194), (18, 200), (24, 206)])
def test_a_chamfer_between_two_counters_is_a_corner_measured_along_the_front_faces_to_where_the_outer_fronts_cross(chamfer, length):
    """126 in along the first counter's front, then the second's from where the two front lines cross: 182 in + the chamfer."""
    pts = [(0, 0), (200 - chamfer, 0), (200, chamfer), (200, 150), (0, 150)]
    fx = [along(pts, 0, 20, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 50, 0, 200 - chamfer - 50, 24, "a"),
          along(pts, 2, 0, 0, 80, 24, "b")]
    left = build(fx, points=pts)[0].sides(fx[0])["left"]
    assert left.length == pytest.approx(length, abs=0.01) and left.corner and left.pieces == ["a", "b"]


def _joint_room(bend):
    return [(0, 0), (100, 0), (250, 150 * math.tan(math.radians(bend))), (250, 200), (0, 200)]


@pytest.mark.parametrize("bend", [0.0, 1.0, -1.0])
@pytest.mark.parametrize("over", [-1.0, -0.5, 0.0, 5.0, 15.0])
def test_a_sink_that_straddles_or_ends_at_a_split_sees_the_counter_on_the_next_piece(bend, over):
    """The sink's edge projected onto the next piece: within depth x sin(bend) (0.42 in at 1 degree and 24 in deep)."""
    pts = _joint_room(bend)
    fx = [along(pts, 0, 40, 0, 30 + over, 24, "c0"), along(pts, 0, 70 + over, 0, 30, 24, "s", kind="sink"),
          along(pts, 1, over, 0, 60, 24, "c1")]
    runs, *_ = build(fx, points=pts)
    sides = runs.sides(fx[1])
    assert sides["left"].length == pytest.approx(60, abs=0.45) and sides["left"].pieces == ["c1"]
    assert sides["right"].length == pytest.approx(30 + over, abs=0.01)


def test_a_sink_a_little_short_of_the_split_sees_nothing_past_the_gap():
    pts = _joint_room(0.0)
    fx = [along(pts, 0, 40, 0, 30, 24, "c0"), along(pts, 0, 67, 0, 30, 24, "s", kind="sink"), along(pts, 1, 0, 0, 60, 24, "c1")]
    assert build(fx, points=pts)[0].sides(fx[1])["left"].length == 0.0


def _at(pid, kind, x, y, w, d, h=36, **kw):
    return {"id": pid, "kind": kind, "position": [x, y], "rotation": 0, "width": w, "depth": d, "height": h, **kw}


@pytest.mark.parametrize("dy", [0, 15])
def test_an_undercounter_unit_touching_an_islands_end_joins_its_run_and_is_carried(dy):
    fx = [_at("isl", "island", 100, 75, 100, 30), _at("s", "sink", 80, 75, 30, 24), _at("uf", "refrigerator", 162, 75 + dy, 24, 30, h=26)]
    runs, *_ = build(fx)
    assert runs.pieces["uf"].run.key == "free:isl" and runs.pieces["uf"].carried
    assert runs.sides(fx[1])["east end"].length == pytest.approx(79)


def test_a_tall_fridge_touching_an_island_is_not_part_of_its_run():
    fx = [_at("isl", "island", 100, 75, 100, 30), _at("t", "refrigerator", 162, 75, 24, 30, h=70)]
    runs, *_ = build(fx)
    assert runs.pieces["t"].run is None


def test_a_range_is_set_into_an_island_by_set_in_fraction():
    isl = _at("isl", "island", 100, 75, 100, 30)
    for dy, inside in ((12, True), (16, False)):         # 18 and 14 of its 30 in overlap the island: the line is 15
        runs, *_ = build([isl, _at("rg", "range", 100, 75 + dy, 30, 30)])
        assert (runs.pieces["rg"].run is not None and runs.pieces["rg"].run.key == "free:isl") is inside


def test_a_carried_unit_is_cut_by_a_range_over_it_and_by_a_sink_whatever_its_height():
    fx = [piece("c0", "w1", 0, 40), piece("bf", "w1", 40, 40, "refrigerator", height=34), piece("c1", "w1", 80, 40),
          piece("rg", "w1", 50, 20, "range", height=36)]
    runs, *_ = build(fx)
    assert [(round(x.s0), round(x.s1)) for x in runs.wall_runs["w1"].stretches] == [(0, 50), (70, 120)]
    low = [piece("c0", "w1", 0, 40), piece("ct", "w1", 40, 20, "cooktop", height=2), piece("c1", "w1", 55, 45, height=34, mount_height=2)]
    assert [(round(x.s0), round(x.s1)) for x in build(low)[0].wall_runs["w1"].stretches] == [(0, 40), (60, 100)]


def test_only_a_sink_cooktop_or_range_cuts_a_carried_unit_something_overlapping_it_does_not():
    fx = [piece("c0", "w1", 0, 40), piece("bf", "w1", 40, 40, "refrigerator", height=34), piece("c1", "w1", 80, 40),
          piece("p", "w1", 50, 10, "pantry", height=84)]
    runs, *_ = build(fx)
    assert runs.pieces["bf"].carried
    assert [(round(x.s0), round(x.s1)) for x in runs.wall_runs["w1"].stretches] == [(0, 120)]     # the carried unit is not cut by it


@pytest.mark.parametrize("theta", [105, 110, 115, 120])
def test_a_deep_counter_then_a_shallow_one_at_an_open_corner_is_the_exact_path(theta):
    """48 in then 16 in deep: the uncapped clip would overshoot (4.7 in short at 115 degrees); the cap keeps it exact."""
    pts = parallelogram(theta)
    lb = math.dist(pts[3], pts[0])
    fx = [along(pts, 0, 90, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 0, 0, 90, 48, "a"), along(pts, 3, lb - 70, 0, 70, 16, "b")]
    got = max(v.length for v in build(fx, points=pts)[0].sides(fx[0]).values())
    assert got == pytest.approx(front_path(theta, 48, 16, 90, 70), abs=0.05)


def test_a_middle_piece_of_a_split_wall_holding_only_a_copy_of_the_end_piece_still_chains_when_the_walk_goes_on():
    dy = 12 * math.tan(math.radians(1))
    pts = [(0, 0), (168, 0), (168, 144), (100, 144), (88, 144 + dy), (0, 144 + dy)]
    fx = [along(pts, 2, 0, 0, 20, 24, "t", "refrigerator", height=70), along(pts, 2, 20, 0, 70, 24, "a"), along(pts, 4, 2, 0, 50, 24, "b")]
    runs, *_ = build(fx, points=pts)
    assert [p.id for p in runs.wall_runs["w4"].stretches[0].pieces] == ["a"]           # the middle holds only a copy of `a`
    left = runs.sides(fx[0])["left"]
    assert left.length == pytest.approx(111.58, abs=0.05) and left.pieces == ["a", "b"]


def test_a_sink_at_a_square_corner_does_not_look_for_counter_on_the_next_wall_from_its_own_edge():
    """The straddle rule is for a joint within straight_joint_deg of straight; at a 90 degree corner the other wall's counter
    starts across from the sink's depth, not beside it."""
    fx = [piece("c0", "w1", 140, 30), piece("s", "w1", 170, 30, "sink"), piece("a", "w2", 24, 60)]
    runs, *_ = build(fx)
    assert runs.sides(fx[1])["left"].length == 0.0 and runs.sides(fx[1])["left"].pieces == []


def test_an_undercounter_unit_tagged_to_a_wall_does_not_join_an_island_it_touches():
    fx = [_at("isl", "island", 100, 75, 100, 30), piece("uf", "w1", 150, 24, "refrigerator", height=26, depth=30)]
    fx[1] = {**fx[1], "position": [162, 75], "rotation": 0}
    fx[1].pop("offset")
    runs, *_ = build(fx)
    assert runs.pieces["uf"].run is None or runs.pieces["uf"].run.key == "wall:w1"


def test_lengths_the_model_returns_are_plain_floats():
    pts = _joint_room(1.0)
    fx = [along(pts, 0, 40, 0, 30, 24, "c0"), along(pts, 0, 70, 0, 30, 24, "s", kind="sink"), along(pts, 1, 0, 0, 60, 24, "c1")]
    runs, *_ = build(fx, points=pts)
    assert all(type(s.length) is float for s in runs.sides(fx[1]).values())
    assert all(type(x.s0) is float and type(x.s1) is float for r in runs.wall_runs.values() for x in r.stretches)


def test_a_route_from_an_item_straddling_a_straight_joint_starts_inside_the_run_and_agrees_with_the_side():
    pts = [(0, 0), (120, 0), (240, 0), (240, 144), (0, 144)]
    fx = [piece("c1", "w1", 40, 68), piece("dw", "w1", 108, 24, "dishwasher", height=34.5), piece("c2", "w2", 0, 40),
          piece("b", "w2", 40, 30, "range", depth=26)]
    runs, *_ = build(fx, points=pts)
    route = runs.route(fx[1], fx[3])
    assert [(x.run.key, x.lo, x.hi) for x in route.legs] == [("wall:w1", 120, 120), ("wall:w2", 0, 40)]
    assert route.length == pytest.approx(28) and runs.distance(fx[1], fx[3]) == pytest.approx(28)
    assert runs.position(route, runs.pieces["c2"]) == "between"
    assert runs.sides(fx[1])["left"].next_item == "b"
    assert runs.route(fx[3], fx[1]).length == pytest.approx(28)                      # the same from the other end


# ---- review round 3

@pytest.mark.parametrize("rotation,wall", [(0, "w1"), (1.0, "w1"), (-1.0, "w1"), (5.0, "w1"), (9.9, "w1"), (10.1, "w2")])
def test_wall_of_a_rotated_scan_is_on_the_wall_its_width_runs_along_to_within_the_straight_joint_angle(rotation, wall):
    # a 30 wide, 34 deep fridge in the south-east corner with its width along the south wall: the east wall is the longer of the
    # two it touches, so only reading the width axis (to within straight_joint_deg, not exactly) puts it on the south wall
    scan = {"id": "s", "kind": "refrigerator", "position": [200 - 15, 17], "rotation": rotation, "width": 30, "depth": 34, "height": 70}
    runs, *_ = build([scan])
    assert runs.wall_of(scan) == wall
    assert runs.wall_along(scan) == (wall if wall == "w1" else None)


def test_wall_along_is_none_for_an_item_square_to_its_wall_and_for_one_with_no_wall():
    across = {"id": "p", "kind": "peninsula", "position": [100, 12], "rotation": 90, "width": 40, "depth": 20, "height": 36}
    loose = {"id": "m", "kind": "refrigerator", "position": [100, 75], "rotation": 0, "width": 30, "depth": 30, "height": 70}
    runs, *_ = build([across, loose])
    assert runs.wall_of(across) == "w1" and runs.wall_along(across) is None
    assert runs.wall_of(loose) is None and runs.wall_along(loose) is None


def test_a_chamfer_too_long_for_the_counters_to_meet_is_not_a_corner():
    pts = [(0, 0), (164, 0), (200, 36), (200, 150), (0, 150)]
    fx = [along(pts, 0, 20, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 50, 0, 114, 24, "a"), along(pts, 2, 0, 0, 80, 24, "b")]
    left = build(fx, points=pts)[0].sides(fx[0])["left"]
    assert left.length == pytest.approx(114) and not left.corner


def test_a_copy_of_a_corner_piece_is_as_deep_as_its_front_face_for_the_prep_area():
    """A cabinet tagged to the east wall that stands in the corner: its copy in the north wall's band is cut by the chamfer,
    but its front face stands 24 in from the north wall, so the prep area is 24 in deep."""
    pts = [(0, 0), (196, 0), (200, 4), (200, 150), (0, 150)]
    fx = [along(pts, 0, 90, 0, 20, 24, "c1"), along(pts, 0, 110, 0, 30, 24, "s", kind="sink"), along(pts, 0, 140, 0, 56, 24, "c0"),
          along(pts, 2, 0, 0, 50, 24, "c2")]
    runs, *_ = build(fx, points=pts)
    st = runs.straight(fx[1], "left" if runs.sides(fx[1])["left"].length > runs.sides(fx[1])["right"].length else "right", 36)
    assert st.min_depth == pytest.approx(24)


# ---- review round 4: the touching host, level readings, items at a joint

def test_an_untagged_undercounter_unit_against_a_wall_stays_on_the_wall_even_when_it_touches_an_island():
    fx = [_at("isl", "island", 113, 75, 126, 30), _at("uf", "refrigerator", 188, 75, 24, 30, h=26)]
    assert build(fx)[0].pieces["uf"].run.key == "wall:w2"


def test_an_undercounter_unit_must_be_within_join_gap_of_an_island_to_join_it():
    near = build([_at("isl", "island", 100, 75, 100, 30), _at("uf", "refrigerator", 162.5, 75, 24, 30, h=26)])[0]
    far = build([_at("isl", "island", 100, 75, 100, 30), _at("uf", "refrigerator", 166, 75, 24, 30, h=26)])[0]
    assert near.pieces["uf"].run is not None and far.pieces["uf"].run is None


def test_a_range_lower_than_an_island_does_not_join_its_run_by_touching():
    runs, *_ = build([_at("isl", "island", 100, 75, 100, 30), _at("rg", "range", 162, 75, 24, 30, h=34)])
    assert runs.pieces["rg"].run is None


def test_an_undercounter_unit_a_little_away_from_the_taller_counter_is_not_carried():
    assert not build([piece("c0", "w1", 0, 40), piece("bf", "w1", 42.5, 24, "refrigerator", height=34)])[0].pieces["bf"].carried
    assert build([piece("c0", "w1", 0, 40), piece("bf", "w1", 41, 24, "refrigerator", height=34)])[0].pieces["bf"].carried


LEVEL = (36, 1, 2)         # a cooktop at 36 in: counter up to 1 in above and 2 in below


def test_a_dishwasher_counts_when_either_neighbour_is_at_the_level():
    fx = [piece("cl", "w1", 10, 30), piece("ct", "w1", 40, 30, "cooktop", height=2, mount_height=34), piece("ca", "w1", 70, 5, height=36),
          piece("dw", "w1", 75, 20, "dishwasher", height=34), piece("cb", "w1", 95, 30, height=42)]
    sides = build(fx)[0].sides(fx[1], level=LEVEL)
    assert sorted(s.length for s in sides.values()) == [25, 30]


def test_a_dishwasher_is_read_at_its_counter_neighbours_not_at_a_wine_cooler_beside_it():
    fx = [piece("ct", "w1", 40, 30, "cooktop", height=2, mount_height=34), piece("wc", "w1", 70, 20, "wine-cooler", height=36),
          piece("dw", "w1", 90, 20, "dishwasher", height=33), piece("cb", "w1", 110, 30, height=42)]
    assert sorted(s.length for s in build(fx)[0].sides(fx[0], level=LEVEL).values()) == [0, 20]


def test_a_dishwasher_with_no_counter_beside_it_is_read_at_its_own_height():
    fx = [piece("ct", "w1", 40, 30, "cooktop", height=2, mount_height=34), piece("dw", "w1", 70, 20, "dishwasher", height=33)]
    assert [s.length for s in build(fx)[0].sides(fx[0], level=LEVEL).values()] == [0, 0]
    fx[1] = {**fx[1], "height": 36}
    assert sorted(s.length for s in build(fx)[0].sides(fx[0], level=LEVEL).values()) == [0, 20]


def test_a_sink_that_ends_half_an_inch_short_of_a_split_still_sees_the_next_piece():
    pts = [(0, 0), (100, 0), (250, 0), (250, 200), (0, 200)]
    fx = [along(pts, 0, 40, 0, 30, 24, "c0"), along(pts, 0, 69.5, 0, 30, 24, "s", kind="sink"), along(pts, 1, 0, 0, 60, 24, "c1")]
    left = build(fx, points=pts)[0].sides(fx[1])["left"]
    assert left.length == pytest.approx(60) and left.pieces == ["c1"]


def _split_room(flip):
    """A south wall split at x = 100 into two pieces, the second drawn from east to west when `flip`."""
    pts = [(0, 0), (100, 0), (250, 0), (250, 200), (0, 200)]
    walls = walls_of(pts)
    if flip:
        walls["w2"] = {"from": list(pts[2]), "to": list(pts[1])}
    return pts, walls


@pytest.mark.parametrize("flip", [False, True])
def test_an_item_at_a_split_reads_the_next_piece_whichever_way_it_is_drawn(flip):
    pts, walls = _split_room(flip)
    fx = [along(pts, 0, 40, 0, 30, 24, "c0"), along(pts, 0, 70, 0, 30, 24, "s", kind="sink"),
          along(pts, 1, 0, 0, 20, 24, "c1"), along(pts, 1, 20, 0, 40, 18, "c2")]
    runs, *_ = build(fx, points=pts, walls=walls)
    left = runs.sides(fx[1])["left"]
    assert left.length == pytest.approx(60) and left.pieces == ["c1", "c2"]
    straight = runs.straight(fx[1], "left", 36)
    assert straight.length == pytest.approx(60) and straight.min_depth == pytest.approx(18)       # c2 starts 20 in out


def test_a_ring_of_nearly_straight_walls_with_no_counter_ends_the_search_at_the_first_wall_it_has_seen():
    n = 36
    pts = [(100 * math.cos(2 * math.pi * k / n), 100 * math.sin(2 * math.pi * k / n)) for k in range(n)]
    fx = [along(pts, 0, 0, 0, 12, 12, "s", kind="sink")]
    runs, *_ = build(fx, points=pts)
    assert [s.length for s in runs.sides(fx[0]).values()] == [0.0, 0.0]


@pytest.mark.parametrize("bend", [-3.0, -0.5, 0.5, 1.0, 3.0])
@pytest.mark.parametrize("o", [-1.0, 0.0, 1.0])
@pytest.mark.parametrize("kind,depth", [("sink", 24), ("refrigerator", 30)])
@pytest.mark.parametrize("tag", ["centre", "other"])
def test_an_appliance_next_to_a_split_reads_the_full_counter_beyond_it_at_every_small_bend(bend, o, kind, depth, tag):
    """counter 0-36 | appliance 36-66 | counter 66-102, the wall split at 66 + o: the 36 in beyond the appliance reads 36 less the
    foreshortening of a bend (a blocker that doesn't straddle the joint cuts nothing on the next piece)."""
    x = 66 + o
    pts = [(0, 0), (x, 0), (x + 150 * math.cos(math.radians(bend)), 150 * math.sin(math.radians(bend))), (x + 150, 200), (0, 200)]
    fx = [along(pts, 0, 0, 0, 36, 24, "c"), along(pts, 0, 36, 0, 30, depth, "x", kind=kind, **({"height": 70} if kind == "refrigerator" else {})),
          along(pts, 1, -o, 0, 36, 24, "d", tag=True if tag == "centre" else "w1")]
    right = max(build(fx, points=pts)[0].sides(fx[1]).values(), key=lambda s: s.length)
    assert right.length == pytest.approx(36 - 36 * (1 - math.cos(math.radians(bend))), abs=0.8), (right.length, right.pieces)


def test_a_range_cuts_a_counter_over_it_whatever_height_is_recorded_for_it():
    slab = piece("slab", "w1", 0, 40, "counter", height=2, mount_height=34)
    low = piece("rg", "w1", 10, 20, "range", height=30)
    assert [(round(x.s0), round(x.s1)) for x in build([slab, low])[0].wall_runs["w1"].stretches] == [(0, 10), (30, 40)]
    oven = piece("ov", "w1", 10, 20, "wall-oven", height=30)           # an undercounter oven under the slab doesn't cut it
    assert [(round(x.s0), round(x.s1)) for x in build([slab, oven])[0].wall_runs["w1"].stretches] == [(0, 40)]


def test_a_chamfer_with_no_counter_on_the_far_wall_is_not_a_corner():
    ch = 12
    pts = [(0, 0), (200 - ch, 0), (200, ch), (200, 150), (0, 150)]
    fx = [along(pts, 0, 20, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 50, 0, 200 - ch - 50, 24, "a")]
    left = build(fx, points=pts)[0].sides(fx[0])["left"]
    assert left.length == pytest.approx(138) and not left.corner and left.pieces == ["a"]


def test_a_short_wall_between_walls_that_turn_back_on_each_other_is_not_skipped_by_the_chamfer_rule():
    """A 90 degree and an 80 degree joint turn the outer walls by -10 degrees in all: the front lines don't cross ahead."""
    pts = [(0, 0), (200, 0), (200, 40), (0, 40 - 200 * math.tan(math.radians(10)))]
    fx = [along(pts, 0, 20, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 50, 0, 150, 24, "a"), along(pts, 2, 0, 0, 60, 24, "c")]
    left = build(fx, points=pts)[0].sides(fx[0])["left"]
    assert left.length > 100 and left.pieces == ["a", "c"]


@pytest.mark.parametrize("bend", [0.0, 3.0, -3.0])
def test_a_sink_that_straddles_a_split_cuts_the_next_piece_where_the_sink_is_projected_on_it(bend):
    pts = _joint_room(bend)
    fx = [along(pts, 0, 40, 0, 45, 24, "c0"), along(pts, 0, 85, 0, 30, 24, "s", kind="sink"), along(pts, 1, 0, 0, 60, 24, "c1")]
    runs, walls, poly = build(fx, points=pts)
    nxt = runs.wall_runs["w2"]
    edge = counters._interval(runs.shapes["s"], nxt.origin, nxt.u, nxt.n)[1]          # the sink's far edge along the next piece
    assert edge > 10 and [(round(x.s0, 6), round(x.s1, 6)) for x in nxt.stretches][0][0] == pytest.approx(edge, abs=1e-6)


@pytest.mark.parametrize("bend", [0.0, 1.0, -1.0])
@pytest.mark.parametrize("tag", ["w3", "w4", "w5"])
def test_an_item_that_spans_a_short_wall_piece_reads_the_counter_beyond_it(bend, tag):
    """A 12 in middle piece (bent) under a 30 in sink: the sink's edge is two joints past the piece it is tagged to."""
    dy = 12 * math.tan(math.radians(bend))
    pts = [(0, 0), (168, 0), (168, 144), (100, 144), (88, 144 + dy), (0, 144 + dy)]
    fx = [along(pts, 2, 0, 0, 58, 24, "c0"), along(pts, 2, 58, 0, 30, 24, "s", kind="sink"), along(pts, 4, 8, 0, 50, 24, "c1")]
    fx[1]["wall"] = tag
    left = build(fx, points=pts)[0].sides(fx[1])["left"]
    assert left.length == pytest.approx(50, abs=0.8) and left.pieces == ["c1"]


def test_a_tall_cabinet_around_a_sink_on_the_next_piece_is_its_housing_not_the_blocker_that_ends_the_side():
    pts = [(0, 0), (100, 0), (250, 0), (250, 200), (0, 200)]
    fx = [along(pts, 0, 40, 0, 45, 24, "c0"), along(pts, 0, 85, 0, 30, 24, "s", kind="sink"), along(pts, 1, 0, 0, 40, 24, "p", "pantry", height=84)]
    left = build(fx, points=pts)[0].sides(fx[1])["left"]
    assert left.length == 0.0 and left.next_item is None


# ---- review round 5

@pytest.mark.parametrize("bend", [1.0, 2.0, 3.0, -2.0, -3.0])
@pytest.mark.parametrize("kind,depth,height", [("refrigerator", 30, 70), ("sink", 24, 36)])
def test_an_item_ending_at_a_split_reads_the_counter_beyond_it_whatever_its_depth_at_a_few_degrees(bend, kind, depth, height):
    """Only the item's back edge is projected onto the next piece: its front corner would shift 30 x sin(3 degrees) = 1.6 in."""
    pts = [(0, 0), (100, 0), (250, 150 * math.tan(math.radians(bend))), (250, 200), (0, 200)]
    fx = [along(pts, 0, 40, 0, 30, 24, "c0"), along(pts, 0, 70, 0, 30, depth, "x", kind=kind, height=height), along(pts, 1, 0, 0, 60, 24, "c1")]
    assert build(fx, points=pts)[0].sides(fx[1])["left"].length == pytest.approx(60, abs=0.1)


@pytest.mark.parametrize("bend", [2.0, -2.0])
def test_a_fridge_half_an_inch_short_of_a_bent_split_reads_the_counter_beyond_it(bend):
    pts = [(0, 0), (100, 0), (250, 150 * math.tan(math.radians(bend))), (250, 200), (0, 200)]
    fx = [along(pts, 0, 40, 0, 29.5, 24, "c0"), along(pts, 0, 69.5, 0, 30, 30, "x", "refrigerator", height=70), along(pts, 1, 0, 0, 60, 24, "c1")]
    assert build(fx, points=pts)[0].sides(fx[1])["left"].length == pytest.approx(60, abs=0.5)


@pytest.mark.parametrize("a,b,ch,da,db,gap", [(120, 150, 30, 24, 24, 1.98), (135, 135, 36, 24, 36, 0)])
def test_counters_that_do_not_meet_across_a_chamfer_do_not_chain_through_its_copies(a, b, ch, da, db, gap):
    """A chamfer wall with no counter of its own and counters that stop short of each other: no corner, only the first run."""
    la = 200.0
    ua = (1.0, 0.0)
    ub = (math.cos(math.radians(180 - a)), math.sin(math.radians(180 - a)))                  # the chamfer leaves at the turn
    p1 = (la, 0.0)
    p2 = (p1[0] + ch * ub[0], p1[1] + ch * ub[1])
    turn = math.radians(180 - b)
    uc = (ub[0] * math.cos(turn) - ub[1] * math.sin(turn), ub[0] * math.sin(turn) + ub[1] * math.cos(turn))
    p3 = (p2[0] + 150 * uc[0], p2[1] + 150 * uc[1])
    pts = [(0, 0), p1, p2, p3, (0, p3[1] + 50)]
    if not Polygon(pts).is_valid:
        pytest.skip("layout isn't a simple polygon")
    fx = [along(pts, 0, 20, 0, 30, 30, "t", "refrigerator", height=70), along(pts, 0, 50, 0, la - 50 - gap - 24, da, "a"),
          along(pts, 2, 0, 0, 80, db, "b")]
    left = build(fx, points=pts)[0].sides(fx[0])["left"]
    assert not left.corner and left.pieces == ["a"]


def test_a_blocker_ending_within_join_gap_past_a_straight_joint_does_not_cut_the_next_piece_and_one_starting_within_it_does_not_cut_the_last():
    pts = [(0, 0), (100, 0), (250, 0), (250, 200), (0, 200)]
    fx = [along(pts, 0, 40, 0, 60.8, 24, "c0"), along(pts, 0, 70, 0, 30.8, 24, "s", kind="sink"), along(pts, 1, 0, 0, 60, 24, "c1")]
    runs, *_ = build(fx, points=pts)
    assert runs.wall_runs["w2"].stretches[0].s0 == pytest.approx(0.0)         # the sink ends 0.8 in past the joint: within the gap
    fx = [along(pts, 0, 40, 0, 60, 24, "c0"), along(pts, 1, -0.8, 0, 40, 24, "p", "pantry", height=84), along(pts, 1, 40, 0, 40, 24, "c1")]
    runs, *_ = build(fx, points=pts)
    assert runs.wall_runs["w1"].stretches[-1].s1 == pytest.approx(100.0)       # the pantry starts 0.8 in before it


def test_a_route_hops_a_short_chamfer_with_no_counter_of_its_own_and_agrees_with_the_side():
    pts = [(0, 0), (200, 0), (200, 138), (188, 150), (0, 150)]            # w3 is the 17 in chamfer, holding nothing of its own
    fx = [piece("s", "w2", 20, 30, "sink"), piece("c2", "w2", 50, 88), piece("c4", "w4", 0, 60),
          piece("rg", "w4", 60, 30, "range", depth=26), piece("dw", "w4", 30, 24, "dishwasher", height=34.5)]
    runs, *_ = build(fx, points=pts)
    route = runs.route(fx[0], fx[3])
    assert [x.run.key for x in route.legs] == ["wall:w2", "wall:w3", "wall:w4"]
    assert runs.position(route, runs.pieces["c4"]) == "between" and runs.position(route, runs.pieces["dw"]) == "between"
    assert runs.sides(fx[0])["left"].next_item == "rg" and runs.sides(fx[0])["left"].corner
    assert runs.distance(fx[4], fx[0]) == pytest.approx(94) and runs.sides(fx[4])["right"].next_item == "s"
    assert runs.wall_of(fx[4]) == "w4" and runs.wall_of(fx[1]) == "w2"
