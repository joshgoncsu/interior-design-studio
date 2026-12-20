"""Corner shapes on fixtures (SPEC 5.2, 7.3, 8.4): which corner is which, the shaped outline, the size limits, and that
the rules keep seeing the full rectangle. Synthetic data only."""

import copy
import json
import math

import pytest
import yamlio
from shapely.geometry import LineString, Point, Polygon

import build_snapshot as bs
import corners as cs
import scenario as sc
from conftest import SAMPLE, edit_yaml, measured
from validate import validate

ROOM = Polygon([(0, 0), (120, 0), (120, 96), (0, 96)])      # counter-clockwise outline
SOUTH = {"id": "w-s", "from": [0, 0], "to": [120, 0]}          # listed left to right, then right to left, and rotated, below
WALLS = {w["id"]: w for w in (SOUTH, {"id": "w-e", "from": [120, 96], "to": [120, 0]}, {"id": "w-n", "from": [120, 96], "to": [0, 96]},
                              {"id": "w-w", "from": [0, 0], "to": [0, 96]})}


def corner_points(fx):
    """The four corners of the fixture's frame in the house frame, by name."""
    (ox, oy), r, f = cs.frame(fx, WALLS, ROOM)
    w, d = fx["width"], fx["depth"]
    at = lambda s, t: (ox + s * r[0] + t * f[0], oy + s * r[1] + t * f[1])      # noqa: E731
    return {"back-left": at(0, 0), "back-right": at(w, 0), "front-right": at(w, d), "front-left": at(0, d)}


def seen_from_front(fx, p):
    """Independent of frame(): stand 80 in in front of the fixture's middle, face it and say which hand point p is on."""
    pts = corner_points(fx)
    cx = sum(q[0] for q in pts.values()) / 4
    cy = sum(q[1] for q in pts.values()) / 4
    toward = ((pts["back-left"][0] + pts["back-right"][0]) / 2 - cx, (pts["back-left"][1] + pts["back-right"][1]) / 2 - cy)
    n = math.hypot(*toward)
    face = (toward[0] / n, toward[1] / n)               # from the front toward the back = the way you look
    left = (-face[1], face[0])
    return "left" if (p[0] - cx) * left[0] + (p[1] - cy) * left[1] > 0 else "right"


@pytest.mark.parametrize("wall", ["w-s", "w-e", "w-n", "w-w"])
def test_front_is_the_room_side_and_left_right_are_as_you_face_the_wall(wall):
    fx = {"id": "f", "kind": "base-cabinet", "wall": wall, "offset": 20, "width": 30, "depth": 24}
    pts = corner_points(fx)
    for name, p in pts.items():
        assert ROOM.buffer(1e-6).contains(Point(p)), (wall, name, p)
    # the back corners sit on the wall, the front corners are 24 in into the room
    w = WALLS[wall]
    wl = LineString([w["from"], w["to"]])
    assert all(wl.distance(Point(pts[n])) < 1e-6 for n in ("back-left", "back-right"))
    assert all(abs(wl.distance(Point(pts[n])) - 24) < 1e-6 for n in ("front-left", "front-right"))
    for name, p in pts.items():
        assert name.endswith(seen_from_front(fx, p)), (wall, name)


def test_the_frame_covers_exactly_the_footprint_the_rules_use():
    from capture_checklist import footprint
    for wall in WALLS:
        fx = {"id": "f", "kind": "base-cabinet", "wall": wall, "offset": 7, "width": 30, "depth": 24}
        pts = corner_points(fx)
        assert Polygon([pts["back-left"], pts["back-right"], pts["front-right"], pts["front-left"]]).symmetric_difference(
            footprint(fx, WALLS, ROOM)).area < 1e-6
    for rot in (0, 33, 90, 200):
        fx = {"id": "f", "kind": "island", "position": [60, 50], "rotation": rot, "width": 40, "depth": 20}
        pts = corner_points(fx)
        assert Polygon([pts["back-left"], pts["back-right"], pts["front-right"], pts["front-left"]]).symmetric_difference(
            footprint(fx, WALLS, ROOM)).area < 1e-6


def test_a_freestanding_fixtures_front_is_its_minus_y_side():
    fx = {"id": "i", "kind": "island", "position": [60, 50], "rotation": 0, "width": 40, "depth": 20}
    pts = corner_points(fx)
    assert pts["front-left"] == pytest.approx((40, 40)) and pts["front-right"] == pytest.approx((80, 40))
    assert pts["back-left"] == pytest.approx((40, 60)) and pts["back-right"] == pytest.approx((80, 60))
    turned = {**fx, "rotation": 90}                     # turned a quarter: its front faces east, and facing it from there your left is south
    assert corner_points(turned)["front-left"] == pytest.approx((70, 30)) and corner_points(turned)["front-right"] == pytest.approx((70, 70))


def test_a_clip_removes_a_triangle_at_the_named_corner_only():
    fx = {"id": "f", "kind": "counter", "wall": "w-s", "offset": 10, "width": 40, "depth": 24, "corners": {"front-right": {"clip": 6}}}
    out = Polygon(cs.outline(fx, WALLS, ROOM))
    assert out.area == pytest.approx(40 * 24 - 18)
    pts = corner_points(fx)
    assert not out.buffer(1e-6).contains(Point(pts["front-right"]))
    assert out.buffer(1e-6).contains(Point(pts["front-left"]))
    assert len(cs.outline(fx, WALLS, ROOM)) == 5       # four corners, one of them cut in two


def test_a_radius_rounds_the_corner():
    fx = {"id": "f", "kind": "island", "position": [60, 50], "rotation": 0, "width": 40, "depth": 20, "corners": {"back-left": {"radius": 5}}}
    out = Polygon(cs.outline(fx, WALLS, ROOM))
    ideal = 40 * 20 - (1 - math.pi / 4) * 25
    assert out.area == pytest.approx(ideal, rel=0.01)
    assert len(cs.outline(fx, WALLS, ROOM)) == 3 + cs.ARC_STEPS + 1


def test_measured_sizes_are_read_like_plain_ones():
    fx = {"id": "f", "kind": "counter", "wall": "w-s", "offset": 0, "width": 40, "depth": 24, "corners": {"front-left": {"clip": measured(4)}}}
    assert cs.corner_specs(fx) == {"front-left": ("clip", 4.0)}


def test_no_corners_no_outline():
    assert cs.outline({"id": "f", "kind": "counter", "wall": "w-s", "offset": 0, "width": 40, "depth": 24}, WALLS, ROOM) is None


@pytest.mark.parametrize("corners, text", [
    ({"front-left": {"clip": 0}}, "more than 0"),
    ({"front-left": {"clip": 13}}, "more than half"),       # depth 24 -> at most 12
    ({"front-left": {"radius": 12.5}}, "more than half"),
    ({"front-left": {"clip": 3, "radius": 3}}, "one of clip or radius"),
    ({"front-left": {}}, "one of clip or radius"),
])
def test_corner_problems(corners, text):
    fx = {"id": "f", "kind": "counter", "wall": "w-s", "offset": 0, "width": 40, "depth": 24, "corners": corners}
    assert any(text in p for p in cs.corner_problems(fx)), cs.corner_problems(fx)


def test_half_the_size_is_allowed():
    fx = {"id": "f", "kind": "counter", "wall": "w-s", "offset": 0, "width": 40, "depth": 24, "corners": {"front-left": {"clip": 12}, "front-right": {"radius": 12}}}
    assert cs.corner_problems(fx) == []


def test_countertop_kinds_shape_the_top_and_the_rest_the_box():
    for k in ("base-cabinet", "counter", "island", "peninsula", "vanity"):
        assert cs.scope_of(k) == "top"
    for k in ("tall-cabinet", "pantry", "refrigerator", "range", "built-in-shelf", "other"):
        assert cs.scope_of(k) == "box"


# --------------------------------------------------------------------------- the model, the snapshot and the rules

def kitchen_edit(house, fn):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: fn(next(f for f in d["fixtures"] if f["id"] == "kitchen-island")))


def test_the_validator_takes_corners_and_checks_their_size(house):
    kitchen_edit(house, lambda f: f.update(corners={"front-right": {"clip": 3}, "back-left": {"radius": measured(2)}}))
    assert validate(house).errors == []
    kitchen_edit(house, lambda f: f.update(corners={"front-right": {"clip": 19}}))       # island 36 deep -> at most 18
    rep = validate(house)
    assert "VAL-CORNER" in rep.codes("ERROR")


@pytest.mark.parametrize("corners", [{"front-right": {"clip": 3, "radius": 2}}, {"front-right": {}}, {"middle": {"clip": 3}},
                                     {"front-right": {"clip": -1}}, {"front-right": {"cut": 3}}, {}])
def test_the_schema_refuses_a_bad_corner_block(house, corners):
    kitchen_edit(house, lambda f: f.update(corners=corners))
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def test_objects_have_no_corners(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d["objects"][0].update(corners={"front-left": {"clip": 2}}))
    assert "VAL-SCHEMA" in validate(house).codes("ERROR")


def snapshot_items(model):
    snap = bs.build(model, "2026-01-12")
    return {i["id"]: i for fl in snap["floors"] for r in fl["rooms"] for i in r["items"]}, snap


def test_the_snapshot_carries_the_outline_and_keeps_the_rectangle(house):
    kitchen_edit(house, lambda f: f.update(corners={"front-right": {"clip": 3}, "back-left": {"radius": 2}}))
    items, snap = snapshot_items(house)
    isl, plain = items["kitchen-island"], items["kitchen-range"]
    assert len(isl["footprint"]) == 4 and len(isl["outline"]) > 4
    assert Polygon(isl["footprint"]).area == pytest.approx(60 * 36)
    assert Polygon(isl["outline"]).area < Polygon(isl["footprint"]).area
    assert sorted(c["corner"] for c in isl["corners"]) == ["back-left", "front-right"]
    assert {c["scope"] for c in isl["corners"]} == {"top"}
    assert "outline" not in plain and "corners" not in plain
    assert bs.check_snapshot(snap) == []


def test_a_box_scoped_kind_shapes_the_whole_unit(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["kind"] == "refrigerator").update(corners={"front-left": {"clip": 2}}))
    fx = next(i for i in snapshot_items(house)[0].values() if i["kind"] == "refrigerator")
    assert fx["corners"][0]["scope"] == "box" and len(fx["outline"]) == 5


def test_the_rules_keep_using_the_rectangle(house):
    """A cut corner only adds room, so no finding changes: the same rules, severities, values and items."""
    before = snapshot_items(house)[1]["findings"]
    kitchen_edit(house, lambda f: f.update(corners={"front-left": {"clip": 6}, "front-right": {"radius": 6}, "back-left": {"clip": 6}}))
    after = snapshot_items(house)[1]["findings"]
    assert after == before


# --------------------------------------------------------------------------- scenarios

def prop(change=(), add=()):
    return {"room": "kitchen", "scenario": "sc-test", "decisions_considered": [], "options": [
        {"id": o, "title": "t", "rationale": "r", "shaped_by": [], "expected_findings": [], "structural": [],
         "patch": {"add": copy.deepcopy(list(add)), "remove": [], "change": copy.deepcopy(list(change))}} for o in ("opt-a", "opt-b")]}


def apply_prop(house, tmp_path, p, capsys):
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p))
    rc = sc.main(["apply", str(house), "--proposal", str(f), "--option", "opt-a", "--date", "2026-12-11"])
    capsys.readouterr()
    return rc


def island(house):
    return next(f for f in yamlio.load(house / "rooms/kitchen.yaml")["fixtures"] if f["id"] == "kitchen-island")


def test_change_set_corners_merges_corner_by_corner(capsys, house, tmp_path):
    kitchen_edit(house, lambda f: f.update(corners={"front-left": {"clip": 4}, "back-right": {"radius": 2}}))
    ch = [{"id": "kitchen-island", "set": {"corners": {"front-left": {"radius": 5}, "front-right": {"clip": 3}}}}]
    assert apply_prop(house, tmp_path, prop(ch), capsys) == 0
    c = island(house)["corners"]
    assert set(c) == {"front-left", "front-right", "back-right"}
    assert c["back-right"] == {"radius": 2}                           # not named: kept
    assert c["front-left"].keys() == {"radius"} and c["front-left"]["radius"]["v"] == 5     # replaced whole, not merged
    assert c["front-right"]["clip"]["v"] == 3 and c["front-right"]["clip"]["src"] == "proposal"


def test_add_may_carry_corners(capsys, house, tmp_path):
    cab = {"list": "fixtures", "id": "kitchen-base-w1", "kind": "base-cabinet", "wall": "kitchen-w4", "offset": 60, "width": 24, "depth": 24,
           "height": 36, "corners": {"front-right": {"clip": 3}}}
    assert apply_prop(house, tmp_path, prop(add=[cab]), capsys) == 0
    added = next(f for f in yamlio.load(house / "rooms/kitchen.yaml")["fixtures"] if f["id"] == "kitchen-base-w1")
    assert added["corners"] == {"front-right": {"clip": 3}}
    assert validate(house).errors == []


@pytest.mark.parametrize("corners", [{"front-right": {"clip": 3, "radius": 2}}, {"front-right": {"clip": 0}}, {"sideways": {"clip": 2}}, {}])
def test_the_proposal_schema_refuses_bad_corner_changes(corners):
    p = prop([{"id": "kitchen-island", "set": {"corners": corners}}])
    assert list(sc.proposal_validator().iter_errors(p)) != []


def test_an_oversize_corner_is_refused_and_leaves_the_room_file_alone(capsys, house, tmp_path):
    before = (house / "rooms/kitchen.yaml").read_bytes()
    ch = [{"id": "kitchen-island", "set": {"corners": {"front-right": {"clip": 30}}}}]
    assert apply_prop(house, tmp_path, prop(ch), capsys) == 2
    assert (house / "rooms/kitchen.yaml").read_bytes() == before


def test_objects_take_no_corners_in_a_change(capsys, house, tmp_path):
    before = (house / "rooms/kitchen.yaml").read_bytes()
    ch = [{"id": "kitchen-stool-1", "set": {"corners": {"front-left": {"clip": 2}}}}]
    assert apply_prop(house, tmp_path, prop(ch), capsys) == 2
    assert (house / "rooms/kitchen.yaml").read_bytes() == before


# --------------------------------------------------------------------------- corner_scope and the stands-out warning

def test_corner_scope_overrides_the_kind_default():
    assert cs.scope_of({"kind": "base-cabinet"}) == "top"
    assert cs.scope_of({"kind": "base-cabinet", "corner_scope": "box"}) == "box"
    assert cs.scope_of({"kind": "refrigerator"}) == "box"
    assert cs.scope_of({"kind": "island", "corner_scope": "top"}) == "top"


def test_scope_problems():
    ok = {"kind": "base-cabinet", "corners": {"front-left": {"clip": 3}}}
    assert cs.scope_problems({**ok, "corner_scope": "box"}) == []
    assert any("not a refrigerator" in p for p in cs.scope_problems({"kind": "refrigerator", "corners": ok["corners"], "corner_scope": "top"}))
    assert any("no corners" in p for p in cs.scope_problems({"kind": "base-cabinet", "corner_scope": "box"}))


@pytest.mark.parametrize("wall, front, left", [("w-s", "n", "e"), ("w-e", "w", "n"), ("w-n", "s", "w"), ("w-w", "e", "s")])
def test_the_sides_of_a_corner_are_found_in_compass_terms(wall, front, left):
    """Facing a wall from the room your left hand points one way (south wall: east); the front side is the opposite compass side."""
    base = {"id": "f", "kind": "base-cabinet", "wall": wall, "offset": 10, "width": 40, "depth": 24, "corners": {"front-left": {"clip": 3}}}
    flagged = lambda ovh: [n for n, _ in cs.standouts({**base, "overhang": ovh}, WALLS, ROOM)]       # noqa: E731
    other = next(c for c in "nesw" if c not in (front, left))
    assert flagged({}) == ["front-left"]
    assert flagged({front: 3}) == [] and flagged({left: 3}) == []          # either of the corner's own two sides can cover a 3 in cut
    assert flagged({other: 9}) == ["front-left"]                            # another side's overhang doesn't help
    assert flagged({front: 1, left: 1.9}) == ["front-left"]                 # a clip needs front + side of at least its size: 2.9 < 3
    assert flagged({front: 1, left: 2}) == []                               # exactly 3: the cabinet corner sits on the cut line


def test_a_standout_depends_on_both_sides_together():
    fx = {"id": "i", "kind": "island", "position": [60, 50], "rotation": 0, "width": 40, "depth": 20, "corners": {"front-right": {"radius": 5}}}
    assert [n for n, _ in cs.standouts(fx, WALLS, ROOM)] == ["front-right"]               # no overhang at all
    assert cs.standouts({**fx, "overhang": {"s": measured(5)}}, WALLS, ROOM) == []         # front is south at rotation 0
    assert cs.standouts({**fx, "overhang": {"e": 5}}, WALLS, ROOM) == []                  # right is east
    assert cs.standouts({**fx, "overhang": {"n": 12, "w": 12}}, WALLS, ROOM) != []          # the back and left sides don't help this corner
    assert cs.standouts({**fx, "corner_scope": "box"}, WALLS, ROOM) == []                  # a whole-unit cut leaves nothing standing out
    line = cs.standouts(fx, WALLS, ROOM)[0][1]
    assert "Front-right corner" in line and "stands out past the 5 in rounding" in line and "corner_scope: box" in line
    assert "0 in at the front, 0 in at the right" in line
    # a rounding: front 1.4 + side 1.4 still leaves the corner out (3.6^2 * 2 = 25.9 > 25), 1.5 + 1.5 covers it (24.5)
    assert cs.standouts({**fx, "overhang": {"s": 1.4, "e": 1.4}}, WALLS, ROOM) != []
    assert cs.standouts({**fx, "overhang": {"s": 1.5, "e": 1.5}}, WALLS, ROOM) == []


@pytest.mark.parametrize("shape, size, front, side, out", [
    # a clip: the cabinet corner is covered when front + side >= size
    ("clip", 4, 0, 0, True), ("clip", 4, 1, 2.9, True), ("clip", 4, 1, 3, False), ("clip", 4, 4, 0, False),
    ("clip", 4, 2, 2, False), ("clip", 4, 0, 5, False),
    # a radius of 5: centre at (5, 5) from the corner; the corner square is where the rounding can leave the cabinet out
    ("radius", 5, 0, 0, True), ("radius", 5, 1.4, 1.4, True), ("radius", 5, 1.5, 1.5, False), ("radius", 5, 3, 3, False),
    ("radius", 5, 0, 4, True),                  # (5)^2 + (1)^2 = 26 > 25: still outside the rounded top
    ("radius", 5, 0, 5, False), ("radius", 5, 5, 0, False), ("radius", 5, 0, 8, False),   # a side as long as the radius: straight edge
    ("radius", 5, 2, 4, False),                 # 3^2 + 1^2 = 10 <= 25
])
def test_pokes_out_for_a_clip_and_for_a_radius(shape, size, front, side, out):
    assert cs.pokes_out(shape, size, front, side) is out
    assert cs.pokes_out(shape, size, side, front) is out                  # the two sides are interchangeable


def test_a_box_scope_on_a_counter_kind_validates_and_reaches_the_snapshot(house):
    kitchen_edit(house, lambda f: f.update(corners={"front-left": {"clip": 6}}, corner_scope="box"))
    rep = validate(house)
    assert rep.errors == [] and "VAL-CORNER-OVERHANG" not in rep.codes("WARN")
    isl = snapshot_items(house)[0]["kitchen-island"]
    assert {c["scope"] for c in isl["corners"]} == {"box"} and "corner_warnings" not in isl


def test_the_validator_warns_when_the_cabinet_corner_stands_out(house):
    kitchen_edit(house, lambda f: f.update(corners={"front-left": {"clip": 6}}))
    rep = validate(house)
    assert rep.errors == [] and "VAL-CORNER-OVERHANG" in rep.codes("WARN")
    warn = next(f for f in rep.warnings if f.code == "VAL-CORNER-OVERHANG")
    isl = snapshot_items(house)[0]["kitchen-island"]
    assert warn.line().endswith(isl["corner_warnings"][0])                        # the panel shows the validator's line
    kitchen_edit(house, lambda f: f.update(overhang={"s": 6}))                               # front-left is south and west at rotation 0
    assert "VAL-CORNER-OVERHANG" not in validate(house).codes("WARN")
    assert "corner_warnings" not in snapshot_items(house)[0]["kitchen-island"]


@pytest.mark.parametrize("edit", [lambda f: f.update(corner_scope="inside"), lambda f: f.update(corner_scope="box")])
def test_corner_scope_needs_corners_and_a_known_value(house, edit):
    kitchen_edit(house, edit)
    assert {"VAL-SCHEMA", "VAL-CORNER"} & set(validate(house).codes("ERROR"))


def test_a_top_scope_is_refused_on_an_appliance(house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: next(f for f in d["fixtures"] if f["kind"] == "refrigerator").update(
        corners={"front-left": {"clip": 2}}, corner_scope="top"))
    assert "VAL-CORNER" in validate(house).codes("ERROR")


def test_corner_scope_in_a_scenario_change_and_add(capsys, house, tmp_path):
    ch = [{"id": "kitchen-island", "set": {"corners": {"front-left": {"clip": 4}}, "corner_scope": "box"}}]
    assert apply_prop(house, tmp_path, prop(ch), capsys) == 0
    assert island(house)["corner_scope"] == "box"
    house2 = house.parent / "h2"
    import shutil
    shutil.copytree(SAMPLE, house2)
    cab = {"list": "fixtures", "id": "kitchen-base-w1", "kind": "base-cabinet", "wall": "kitchen-w4", "offset": 60, "width": 24, "depth": 24,
           "height": 36, "corners": {"front-right": {"clip": 3}}, "corner_scope": "box"}
    assert apply_prop(house2, tmp_path, prop(add=[cab]), capsys) == 0
    assert next(f for f in yamlio.load(house2 / "rooms/kitchen.yaml")["fixtures"] if f["id"] == "kitchen-base-w1")["corner_scope"] == "box"
    bad = [{"id": "kitchen-island", "set": {"corner_scope": "middle"}}]
    assert list(sc.proposal_validator().iter_errors(prop(bad))) != []
