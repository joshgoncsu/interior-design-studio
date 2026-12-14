"""Mesh checks of the scan review (CAP-52, SPEC §6.2): SCAN-01 corner angles and SCAN-06 scans agreeing.

Each test builds a synthetic mesh scan of the sample kitchen (walls, cabinet fronts, countertops,
an island), places it in its own scanner frame (turned and shifted, metres, +Y up), writes it
as a .glb and runs the review with --mesh.
"""

import json
import math
import shutil
import struct

import numpy as np
import pytest
import yaml

import mesh_glb
import scan_mesh as sm
import scan_review as sr
from conftest import SAMPLE, edit_yaml
from validate import num

IN = 0.0254


class Scan:
    """Triangles in plan inches (x east, y north, z up), written out in a scanner's frame."""

    def __init__(self, seed=1):
        self.v, self.f = [], []
        self.rng = np.random.default_rng(seed)

    def quad(self, a, b, z0, z1, facing, cell=3.0, wobble=0.0):
        """A vertical rectangle from plan point a to b, heights z0..z1, faces pointing towards `facing`.
        wobble (inches) makes the surface slowly wavy, so it's no straight wall."""
        a, b = np.array(a, float), np.array(b, float)
        L = np.linalg.norm(b - a)
        nu, nv = max(1, int(L / cell)), max(1, int((z1 - z0) / cell))
        base = len(self.v)
        for j in range(nv + 1):
            for i in range(nu + 1):
                p = a + (b - a) * i / nu
                if wobble:
                    p = p + np.array(facing, float) / np.linalg.norm(facing) * wobble * math.sin(0.15 * (p[0] + p[1]))
                self.v.append([p[0], p[1], z0 + (z1 - z0) * j / nv])
        u = (b - a) / L
        flip = (-u[1] * facing[0] + u[0] * facing[1]) > 0   # left normal of a->b points at `facing`?
        for j in range(nv):
            for i in range(nu):
                k = base + j * (nu + 1) + i
                t1, t2 = [k, k + 1, k + nu + 2], [k, k + nu + 2, k + nu + 1]
                self.f += [t1[::-1], t2[::-1]] if flip else [t1, t2]

    def flat(self, x0, y0, x1, y1, z, cell=3.0):
        """A horizontal rectangle at height z, facing up."""
        nu, nv = max(1, int((x1 - x0) / cell)), max(1, int((y1 - y0) / cell))
        base = len(self.v)
        for j in range(nv + 1):
            for i in range(nu + 1):
                self.v.append([x0 + (x1 - x0) * i / nu, y0 + (y1 - y0) * j / nv, z])
        for j in range(nv):
            for i in range(nu):
                k = base + j * (nu + 1) + i
                self.f += [[k, k + 1, k + nu + 2], [k, k + nu + 2, k + nu + 1]]

    def box(self, x0, y0, x1, y1, z0, z1):
        """A freestanding box: four sides and a top (clutter)."""
        self.quad([x0, y0], [x1, y0], z0, z1, (0, -1))
        self.quad([x1, y0], [x1, y1], z0, z1, (1, 0))
        self.quad([x1, y1], [x0, y1], z0, z1, (0, 1))
        self.quad([x0, y1], [x0, y0], z0, z1, (-1, 0))
        self.flat(x0, y0, x1, y1, z1)

    def write(self, path, turn_deg=27.0, shift=(1.3, -0.4, 2.2), noise_in=0.05):
        v = np.array(self.v, float)
        v[:, :2] += self.rng.normal(0, noise_in, (len(v), 2))
        # plan inches -> glTF metres, +Y up, north = -Z; then the scanner's own turn and shift
        m = np.c_[v[:, 0], v[:, 2], -v[:, 1]] * IN
        t = math.radians(turn_deg)
        R = np.array([[math.cos(t), 0, math.sin(t)], [0, 1, 0], [-math.sin(t), 0, math.cos(t)]])
        mesh_glb.write_glb(path, m @ R.T + np.array(shift), np.array(self.f))


def turn_about(p, centre, deg):
    t = math.radians(deg)
    d = np.array(p, float) - centre
    return centre + [d[0] * math.cos(t) - d[1] * math.sin(t), d[0] * math.sin(t) + d[1] * math.cos(t)]


def kitchen(tmp_path, corner_deg=0.0, base_depth=24.75, island_top=36.0, turn_deg=27.0, shift=(1.3, -0.4, 2.2),
            clutter=False, name="scan.glb", mirror=False, wall_in=0.0, base_tilt=0.0, wavy=None, omit=None,
            cabinets=True, cab_from=126, cab_tilt=0.0):
    """The sample kitchen (168 x 144 in) as a mesh, in a scanner frame turned by turn_deg and moved by shift.

    corner_deg turns the north wall (w3) about the north-east corner, so the w2/w3 corner is out of square by
    that much. clutter adds what a real room has: the window's gap in the north wall, a picture on the south
    wall, a chair and a bin standing in the room. mirror flips the whole scan (east becomes west).
    wall_in moves the south wall (w1) that far into the room; base_tilt turns the north base run's front by
    that many degrees against its wall; wavy="w3" makes that wall's surface wobbly; omit="w3" leaves that wall
    out; cabinets=False leaves out the cabinet fronts. cab_from is where the wall-cabinet run starts along the
    north wall (it ends at the corner); cab_tilt turns its front by that many degrees against the wall."""
    amp = lambda w: 1.5 if wavy == w else 0.0
    s = Scan()
    ne = np.array([168.0, 144.0])
    nw = turn_about([0.0, 144.0], ne, corner_deg)
    s.flat(0, 0, 168, 144, 0)                                            # floor
    s.quad([0, wall_in], [168, wall_in], 0, 96, (0, 1))                  # w1, south
    s.quad([168, 0], ne, 0, 96, (-1, 0), wobble=amp("w2"))              # w2, east
    u = (nw - ne) / np.linalg.norm(nw - ne)
    inward = np.array([u[1], -u[0]]) if u[1] * 0 - u[0] * -1 > 0 else np.array([-u[1], u[0]])
    inward = inward if inward[1] < 0 else -inward
    if clutter:      # w3 (north) with its window (60..108 in from the east end, 42..80 in off the floor) left open
        s.quad(ne, ne + u * 168, 0, 42, inward, wobble=amp("w3"))
        s.quad(ne, ne + u * 168, 80, 96, inward, wobble=amp("w3"))
        s.quad(ne, ne + u * 60, 42, 80, inward, wobble=amp("w3"))
        s.quad(ne + u * 108, ne + u * 168, 42, 80, inward, wobble=amp("w3"))
        s.quad([20, 1 + wall_in], [60, 1 + wall_in], 50, 80, (0, 1))      # a picture, 1 in proud of the south wall
        s.box(130, 14, 150, 34, 0, 30)                                   # a chair
        s.box(4, 120, 16, 132, 0, 26)                                    # a bin
    elif omit != "w3":
        s.quad(ne, nw, 0, 96, (0, -1), wobble=amp("w3"))                 # w3, north (maybe turned)
    s.quad(nw, [0, 0], 0, 96, (1, 0), wobble=amp("w4"))                  # w4, west
    # w3 run: base fronts from 24 in along the wall to its far corner; one wall cabinet at the far end
    if cabinets:
        tilt = math.tan(math.radians(base_tilt)) * 144
        s.quad(ne + u * 24 + inward * base_depth, ne + u * 168 + inward * (base_depth + tilt), 4, 34.5, inward)
        cab_tilt_in = math.tan(math.radians(cab_tilt)) * (168 - cab_from)
        s.quad(ne + u * cab_from + inward * 12.75, ne + u * 168 + inward * (12.75 + cab_tilt_in), 56, 82, inward)
        # w2 run (east wall): base cabinets and range from y = 42 to 144, 24.75 in deep
        s.quad([168 - base_depth, 42], [168 - base_depth, 144], 4, 34.5, (-1, 0))
    # island 60 x 36 at (72, 60): sides and top
    s.flat(42, 42, 102, 78, island_top)
    s.quad([42, 42], [102, 42], 4, island_top - 1, (0, -1))
    s.quad([102, 78], [42, 78], 4, island_top - 1, (0, 1))
    if mirror:
        s.v = [[168 - x, y, z] for x, y, z in s.v]
        s.f = [f[::-1] for f in s.f]                                     # keep the faces pointing the right way
    path = tmp_path / name
    s.write(path, turn_deg, shift)
    return path


def fronts_of(room):
    """The model's built-in fronts, as scan_review hands them to the registration."""
    from shapely.geometry import Polygon
    walls = {w["id"]: w for w in room["walls"]}
    return sr._fronts(sr._runs(room, room["fixtures"], walls, Polygon(room["polygon"])), walls)


def test_glb_round_trip(tmp_path):
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    f = np.array([[0, 1, 2], [0, 2, 3]])
    mesh_glb.write_glb(tmp_path / "t.glb", v, f)
    v2, f2 = mesh_glb.read_glb(tmp_path / "t.glb")
    assert np.allclose(v2, v) and (f2 == f).all()


@pytest.mark.registration
def test_registration_finds_the_scanner_frame(tmp_path):
    room = yaml.safe_load((SAMPLE / "rooms/kitchen.yaml").read_text())
    reg = sm.register(sm.load_mesh(kitchen(tmp_path)), room, fronts=fronts_of(room))
    assert reg.ok and reg.share_within_2in > 0.9
    assert abs(((reg.turn_deg + 27.0) + 180) % 360 - 180) < 0.2     # undoes the scanner's 27° turn


def test_a_square_mesh_settles_the_corner_check(tmp_path):
    rv = sr.review(SAMPLE, "kitchen", mesh=str(kitchen(tmp_path)))
    assert not [t for t in rv.tape if t.rules == ["SCAN-01"]]
    assert any(f.code == "SCAN-01" and "square within" in f.detail for f in rv.flags)


def test_runs_parallel_and_depths_that_agree_pass_quietly(tmp_path):
    rv = sr.review(SAMPLE, "kitchen", mesh=str(kitchen(tmp_path)))
    runs = {(r["wall"], r["level"]): r for r in rv.mesh["runs"]}
    base = runs[("kitchen-w3", "base")]
    assert abs(base["depth_mesh_in"] - 24.75) < 0.5 and abs(base["tilt_vs_wall_deg"]) < 0.3
    assert not [f for f in rv.flags if f.code == "SCAN-06"]
    assert not [f for f in rv.flags if f.code == "SCAN-02" and f.severity == "WARN"]


def test_depth_and_island_height_disagreements_are_flagged(tmp_path):
    rv = sr.review(SAMPLE, "kitchen", mesh=str(kitchen(tmp_path, base_depth=27.5, island_top=38.0)))
    details = [f.detail for f in rv.flags if f.code == "SCAN-06"]
    assert any("base run on wall W3" in d and "27." in d for d in details), details
    assert any("height of the island" in d and "38.0 in in the mesh" in d for d in details), details


@pytest.mark.registration
def test_a_mesh_of_somewhere_else_is_refused(tmp_path):
    s = Scan()
    s.flat(0, 0, 400, 30, 0)
    s.quad([0, 0], [400, 0], 0, 96, (0, 1))
    s.quad([400, 30], [0, 30], 0, 96, (0, -1))      # a long, narrow hallway
    path = tmp_path / "hall.glb"
    s.write(path)
    rv = sr.review(SAMPLE, "kitchen", mesh=str(path))
    refused = [f for f in rv.flags if f.code == "SCAN-06" and "couldn't line the mesh up" in f.detail]
    assert refused
    assert "% of its wall surfaces are within 2 in of a wall (needs 40%)" in refused[0].detail      # which test failed, and the numbers
    assert "median distance" in refused[0].detail and "needs 3 in or less" in refused[0].detail
    assert [t for t in rv.tape if t.rules == ["SCAN-01"]]          # the corner check stays


# --------------------------------------------------------------------------- helpers for the review tests

def review(tmp_path, house=SAMPLE, **kw):
    return sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, **kw)))


def corner_flags(rv, severity=None):
    return [f for f in rv.flags if f.code == "SCAN-01" and "/" in f.where and (severity is None or f.severity == severity)]


def corner_items(rv):
    return [t for t in rv.tape if t.rules == ["SCAN-01"]]


def refused(rv):
    return [f for f in rv.flags if f.code == "SCAN-06" and "couldn't line the mesh up" in f.detail]


def taped(house, *targets):
    (house / "measurements/tape-extra.yaml").write_text(yaml.safe_dump({
        "id": "tape-extra", "date": "2026-01-11", "method": "tape", "evidence": "ev-tape-sample",
        "checks": [{"id": f"x{i}", "target": t, "value": 1.0} for i, t in enumerate(targets, 1)]}))


def turn_model_north_wall(d, deg):
    """Make the model's own w3/w4 corner out of square, as an unsquared scan would have it."""
    nw = turn_about([0.0, 144.0], np.array([168.0, 144.0]), deg).tolist()
    for w in d["walls"]:
        if w["id"] == "kitchen-w3":
            w["to"] = nw
        if w["id"] == "kitchen-w4":
            w["from"] = nw
    d["polygon"][3] = nw


def reverse_walls(d):
    """List every wall the other way round (clockwise), with offsets measured from the new start."""
    length = {w["id"]: math.dist(w["from"], w["to"]) for w in d["walls"]}
    for w in d["walls"]:
        w["from"], w["to"] = w["to"], w["from"]
    for e in d["fixtures"] + d["openings"]:
        if e.get("wall") in length and "offset" in e:
            e["offset"] = length[e["wall"]] - num(e["offset"]) - num(e["width"])
    d["polygon"].reverse()


# --------------------------------------------------------------------------- 1. symmetric flips

POSES = [(27.0, (1.3, -0.4, 2.2)), (0.0, (0, 0, 0)), (90.0, (5.0, 0.0, -3.0)), (135.0, (-2.0, 0.5, 4.0)),
         (180.0, (0, 0, 0)), (-70.0, (3.0, -1.0, 1.0)), (200.0, (1.0, 0.0, 1.0)), (310.0, (-4.0, 2.0, 2.0))]


@pytest.mark.registration
@pytest.mark.parametrize("corner", [3.0, pytest.param(2.5, marks=pytest.mark.slow), pytest.param(4.0, marks=pytest.mark.slow)])
def test_a_crooked_corner_never_registers_half_a_turn_out(tmp_path, corner):
    """The rectangle fits its walls as well turned 180 degrees; the built-ins say which way round it is."""
    seen = []
    for n, (turn, shift) in enumerate(POSES):
        rv = review(tmp_path, corner_deg=corner, turn_deg=turn, shift=shift, clutter=bool(n % 2))
        if refused(rv):
            seen.append("refused")
        else:
            err = (rv.mesh["turn_deg"] + turn + 180) % 360 - 180      # registration undoes the scanner's turn
            assert abs(err) < 0.3, (corner, turn, rv.mesh["turn_deg"])
            seen.append("right")
        # the 3-4-5 check of the crooked corner is never dropped, registered or not
        assert [t for t in corner_items(rv) if set(t.entities) == {"kitchen-w2", "kitchen-w3"}], (corner, turn)
    assert seen.count("right") >= len(POSES) - 1, seen        # refusing is allowed, but not as the usual answer


@pytest.mark.registration
def test_a_rectangle_without_built_ins_to_tell_the_ends_apart_is_ambiguous(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: d.update(fixtures=[f for f in d["fixtures"] if f["kind"] == "island"]))
    rv = review(tmp_path, house=house)
    assert refused(rv) and "ambiguous orientation" in refused(rv)[0].detail
    assert "no built-ins to settle it" in refused(rv)[0].detail


@pytest.mark.registration
def test_a_model_symmetric_under_half_a_turn_is_ambiguous(tmp_path, house):
    def galley(d):      # the same base run on the north and the south wall
        d["fixtures"] = [f for f in d["fixtures"] if f["id"] == "kitchen-island"] + [
            {"id": "kitchen-base-a", "kind": "base-cabinet", "wall": "kitchen-w3", "offset": 24, "width": 120, "depth": 24, "height": 36},
            {"id": "kitchen-base-b", "kind": "base-cabinet", "wall": "kitchen-w1", "offset": 24, "width": 120, "depth": 24, "height": 36}]
    edit_yaml(house / "rooms/kitchen.yaml", galley)
    s = Scan()
    s.flat(0, 0, 168, 144, 0)
    for a, b, facing in (([0, 0], [168, 0], (0, 1)), ([168, 0], [168, 144], (-1, 0)), ([168, 144], [0, 144], (0, -1)),
                         ([0, 144], [0, 0], (1, 0))):
        s.quad(a, b, 0, 96, facing)
    s.quad([24, 24.75], [144, 24.75], 4, 34.5, (0, 1))
    s.quad([144, 119.25], [24, 119.25], 4, 34.5, (0, -1))
    s.write(tmp_path / "galley.glb")
    rv = sr.review(house, "kitchen", mesh=str(tmp_path / "galley.glb"))
    assert refused(rv) and "ambiguous orientation" in refused(rv)[0].detail
    assert "built-ins don't settle it" in refused(rv)[0].detail


@pytest.mark.registration
def test_a_mesh_that_shows_none_of_the_models_built_ins_is_refused(tmp_path):
    rv = review(tmp_path, cabinets=False)
    assert refused(rv) and "built-ins aren't where the mesh shows them" in refused(rv)[0].detail
    assert "0% of their fronts found" in refused(rv)[0].detail
    assert corner_items(rv)


@pytest.mark.registration
def test_a_mirrored_room_is_refused(tmp_path):
    rv = review(tmp_path, mirror=True, turn_deg=30.0)
    assert refused(rv) and "mirrored" in refused(rv)[0].detail
    assert corner_items(rv)                                  # the corner check stays


# --------------------------------------------------------------------------- 2. mesh flags reach the owner

def test_a_run_set_deeper_than_the_model_becomes_a_tape_item(tmp_path):
    rv = review(tmp_path, base_depth=27.5)
    flag = next(f for f in rv.flags if f.code == "SCAN-06" and "base run on wall W3" in f.detail)
    assert flag.ask == "tape" and flag.where == "kitchen-w3"
    item = next(t for t in rv.tape if t.rules == ["SCAN-06"])
    # facing the north wall, the west end is on the left: the run's items are listed left to right
    assert item.targets == ["kitchen:base-n2-wall-to-face-left", "kitchen:base-n1-wall-to-face-right"]
    assert "27." in item.where and "24.0" in item.where and "wall to front face" in item.what
    assert set(item.entities) >= {"kitchen-base-n2", "kitchen-base-n1", "kitchen-w3"}
    assert len({tg for t in rv.tape for tg in t.targets}) == sum(len(t.targets) for t in rv.tape)    # nothing listed twice


def test_a_tilted_run_becomes_a_tape_item_too(tmp_path):
    rv = review(tmp_path, base_tilt=1.5)
    warn = next(f for f in rv.flags if f.code == "SCAN-02" and f.severity == "WARN")
    assert warn.ask == "tape" and warn.where == "kitchen-w3"
    item = next(t for t in rv.tape if "SCAN-02" in t.rules)
    assert item.targets == ["kitchen:base-n2-wall-to-face-left", "kitchen:base-n1-wall-to-face-right"]
    assert "off parallel" in item.where


def test_a_taped_run_is_not_asked_again(tmp_path, house):
    taped(house, "kitchen:base-n2-wall-to-face-left", "kitchen:base-n1-wall-to-face-right")
    rv = review(tmp_path, house=house, base_depth=27.5)
    assert not [t for t in rv.tape if "kitchen-w3" in t.entities and t.rules == ["SCAN-06"]]
    assert [t for t in rv.tape if "kitchen-w2" in t.entities and t.rules == ["SCAN-06"]]       # the east run still is


def test_a_run_already_on_the_list_is_not_listed_twice(tmp_path, house):
    def two_doubtful(d):     # the model check already lists the sink, which sits 3 in off its wall
        for f in d["fixtures"]:
            if f["id"] == "kitchen-sink":
                f["position"], f["rotation"] = [102 - 18, 144 - 3 - 12], 180.0
                del f["offset"]
    edit_yaml(house / "rooms/kitchen.yaml", two_doubtful)
    rv = review(tmp_path, house=house, base_tilt=1.5)
    targets = [tg for t in rv.tape for tg in t.targets]
    assert len(targets) == len(set(targets))
    assert any("kitchen:sink-wall-to-face-left" in t.targets for t in rv.tape)


def test_an_island_top_the_scans_disagree_on_becomes_a_tape_item(tmp_path):
    rv = review(tmp_path, island_top=38.0)
    item = next(t for t in rv.tape if t.targets == ["kitchen-island.height"])
    assert item.rules == ["SCAN-06"] and "38.0 in" in item.where and "36.0 in" in item.where
    flag = next(f for f in rv.flags if f.code == "SCAN-06" and "height of the island" in f.detail)
    assert flag.ask == "tape"


def test_an_island_item_the_model_checks_made_gets_the_mesh_number_once(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: [f.update(height=38.1) for f in d["fixtures"] if f["id"] == "kitchen-island"])
    rv = review(tmp_path, house=house)
    items = [t for t in rv.tape if t.targets == ["kitchen-island.height"]]
    assert len(items) == 1 and items[0].where.count("The mesh scan says 36.0 in") == 1
    assert {"SCAN-04", "SCAN-06"} <= set(items[0].rules)


def test_a_taped_island_height_is_not_asked_again(tmp_path, house):
    taped(house, "kitchen-island.height")
    rv = review(tmp_path, house=house, island_top=38.0)
    assert not [t for t in rv.tape if t.targets == ["kitchen-island.height"]]


# --------------------------------------------------------------------------- 3. checklist and snapshot

def test_the_capture_checklist_carries_the_mesh_items(tmp_path):
    import capture_checklist as cc
    path = kitchen(tmp_path, base_depth=27.5)
    with_mesh = cc.build(SAMPLE, "kitchen", scan_review=True, mesh=str(path))
    assert any(i["rules"] == ["SCAN-06"] for i in with_mesh["items"])
    assert not any(i["rules"] == ["SCAN-06"] for i in cc.build(SAMPLE, "kitchen", scan_review=True)["items"])
    assert any(i["rules"] == ["SCAN-06"] for i in cc.build(SAMPLE, "kitchen", mesh=str(path))["items"])    # --mesh implies it


def test_the_checklist_command_takes_a_mesh(tmp_path, capsys):
    import capture_checklist as cc
    path = kitchen(tmp_path, base_depth=27.5)
    assert cc.main([str(SAMPLE), "--room", "kitchen", "--mesh", str(path), "--format", "json"]) == 0
    assert any(i["rules"] == ["SCAN-06"] for i in json.loads(capsys.readouterr().out)["items"])
    assert cc.main([str(SAMPLE), "--room", "kitchen", "--mesh", str(tmp_path / "nope.glb")]) == 2
    assert "no such file" in capsys.readouterr().err


def test_the_snapshot_takes_a_mesh_per_room(tmp_path, capsys):
    import build_snapshot as bs
    path = kitchen(tmp_path, base_depth=27.5)
    snap = bs.build(SAMPLE, built="2026-01-12", meshes={"kitchen": str(path)})
    assert any(i["rules"] == ["SCAN-06"] for i in snap["checklists"]["kitchen"]["items"])
    assert not bs.check_snapshot(snap)
    assert not any(i["rules"] == ["SCAN-06"] for i in bs.build(SAMPLE, built="2026-01-12")["checklists"]["kitchen"]["items"])
    out = tmp_path / "snap.json"
    assert bs.main([str(SAMPLE), "--out", str(out), "--mesh", f"kitchen={path}", "--mesh", f"dining={path}"]) == 0
    assert any(i["rules"] == ["SCAN-06"] for i in json.loads(out.read_text())["checklists"]["kitchen"]["items"])
    assert bs.main([str(SAMPLE), "--mesh", f"kitchen={tmp_path / 'nope.glb'}"]) == 2
    assert "no such file" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        bs.main([str(SAMPLE), "--mesh", "no-equals-sign"])


# --------------------------------------------------------------------------- 4. depth numbers

def test_depths_are_read_from_the_walls_line_where_the_run_stands(tmp_path):
    """A wall turned 2.5 degrees is 6.4 in further in at its far end, where the cabinet hangs (the wall's median
    offset would read 3 in less): the run there is still 12.75 in deep."""
    rv = review(tmp_path, corner_deg=2.5)
    runs = {(r["wall"], r["level"]): r for r in rv.mesh["runs"]}
    cab, base = runs[("kitchen-w3", "wall-cabinet")], runs[("kitchen-w3", "base")]
    assert cab["depth_reliable"] and abs(cab["depth_mesh_in"] - 12.75) < 0.6, cab
    assert abs(base["depth_mesh_in"] - 24.75) < 0.6, base
    assert not [f for f in rv.flags if f.code == "SCAN-06" and "depth" in f.detail]


def test_a_depth_is_only_raised_when_the_wall_and_the_run_are_seen_clearly(tmp_path):
    rv = review(tmp_path, base_depth=27.5, wavy="w3")
    run = next(r for r in rv.mesh["runs"] if (r["wall"], r["level"]) == ("kitchen-w3", "base"))
    assert not rv.mesh["walls"]["kitchen-w3"]["reliable"] and not run["depth_reliable"]
    assert not [t for t in rv.tape if "kitchen-w3" in t.entities and t.rules == ["SCAN-06"]]
    rough = [f for f in rv.flags if f.code == "SCAN-06" and "rough" in f.detail]
    assert rough and rough[0].ask == "none" and "too rough to ask about" in rough[0].detail


def test_rescan_text_quotes_the_mesh_depth_only_when_it_is_clear(tmp_path, house):
    def three_tilted(d):
        place(d, ["kitchen-base-n1", "kitchen-sink", "kitchen-base-n2"], 2.0, 0.0)
    from test_scan_review import place
    edit_yaml(house / "rooms/kitchen.yaml", three_tilted)
    clear = review(tmp_path, house=house)
    assert clear.rescans and "deep" in clear.rescans[0]["why"] and "mesh scan has the base run" in clear.rescans[0]["why"]
    vague = review(tmp_path, house=house, wavy="w3", name="wavy.glb")
    assert vague.rescans and "mesh scan has the base run" not in vague.rescans[0]["why"]


def test_a_depth_disagreement_on_a_rescanned_wall_says_rescan_not_tape(tmp_path, house):
    from test_scan_review import place
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-sink", "kitchen-base-n2"], 2.0, 0.0))
    rv = review(tmp_path, house=house, base_depth=27.5)
    assert rv.rescans and any(r["wall"] == "kitchen-w3" for r in rv.rescans)
    flag = next(f for f in rv.flags if f.code == "SCAN-06" and "base run on wall W3" in f.detail and "depth" in f.detail)
    assert flag.ask == "rescan"
    assert not [t for t in rv.tape if "kitchen-w3" in t.entities and t.rules == ["SCAN-06"]]


def deep_wall_cabinet(d):
    next(f for f in d["fixtures"] if f["id"] == "kitchen-wall-n2")["depth"] = 18      # outside the usual 11-15 in


def asks_for(checklist, target):
    return [i for i in checklist["items"] if target in i["targets"]]


N2_L, N2_R = "kitchen:wall-n2-wall-to-face-left", "kitchen:wall-n2-wall-to-face-right"
N1_L, N1_R = "kitchen:wall-n1-wall-to-face-left", "kitchen:wall-n1-wall-to-face-right"
B1_L, B1_R = "kitchen:base-n1-wall-to-face-left", "kitchen:base-n1-wall-to-face-right"
B2_L, B2_R = "kitchen:base-n2-wall-to-face-left", "kitchen:base-n2-wall-to-face-right"


def cabinet_run_item(rv):
    return next(t for t in rv.tape if "all-cabinet run" in t.what)


def canonical_twice(rv_or_checklist, house):
    """Every canonical reading that more than one item asks (empty when each is asked once)."""
    import capture_checklist as cc
    aliases = cc.depth_aliases(house)
    items = rv_or_checklist["items"] if isinstance(rv_or_checklist, dict) else rv_or_checklist.tape
    names = [cc.canonical(t, aliases) for it in items for t in (it["targets"] if isinstance(it, dict) else it.targets)]
    return sorted({n for n in names if names.count(n) > 1})


def no_target_twice(rv, house=SAMPLE):
    assert canonical_twice(rv, house) == []


def test_a_wall_cabinets_depth_and_its_run_end_are_one_tape_measurement(tmp_path, house):
    import capture_checklist as cc
    edit_yaml(house / "rooms/kitchen.yaml", deep_wall_cabinet)
    path = kitchen(tmp_path)                                    # the mesh has the cabinet 12.75 in deep
    rv = sr.review(house, "kitchen", mesh=str(path))
    run = next(t for t in rv.tape if t.rules and "SCAN-06" in t.rules and "all-cabinet run" in t.what)
    assert run.targets == [N2_L, N2_R] and "SCAN-04" in run.rules        # the run asks the canonical readings, with the note
    assert "the scan says 18.0 in there; usual is 11–15 in" in run.where and run.where.endswith(".")
    assert not [t for t in rv.tape if t.rules == ["SCAN-04"]]
    cl = cc.build(house, "kitchen", scan_review=True, mesh=str(path))
    assert len(asks_for(cl, N2_L)) == 1 and len(asks_for(cl, N2_R)) == 1, [(i["what"], i["targets"]) for i in cl["items"]]
    assert canonical_twice(cl, house) == []
    for item in cl["items"]:
        assert item["where"].strip() and "  " not in item["where"] and ".." not in item["where"]
    # taped under any of its names: `.depth` and `-left` are one reading, `-right` is the other end
    for name, gone, left in (("kitchen-wall-n2.depth", N2_L, N2_R), (N2_L, N2_L, N2_R), (N2_R, N2_R, N2_L)):
        d2 = tmp_path / name.replace(":", "_")
        shutil.copytree(house, d2)
        taped(d2, name)
        after = cc.build(d2, "kitchen", scan_review=True, mesh=str(path))
        assert not asks_for(after, gone), name
        assert len(asks_for(after, left)) == 1, name
        assert canonical_twice(after, d2) == [] and canonical_twice(sr.review(d2, "kitchen", mesh=str(path)), d2) == []


def two_deep_wall_cabinets(d):
    """A second wall cabinet beside the first, both 18 in deep (usual 11-15), so each has a depth ask."""
    d["fixtures"].append({"id": "kitchen-wall-n1", "kind": "wall-cabinet", "wall": "kitchen-w3", "offset": 84,
                          "width": 42, "depth": 18, "height": 30, "mount_height": 54})
    next(f for f in d["fixtures"] if f["id"] == "kitchen-wall-n2")["depth"] = 18


def test_a_lone_cabinets_right_end_is_still_asked_after_its_depth_is_taped(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", deep_wall_cabinet)
    taped(house, "kitchen-wall-n2.depth")
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path)))
    flag = next(f for f in rv.flags if f.code == "SCAN-06" and "wall-cabinet run" in f.detail)
    assert flag.ask == "tape"
    item = cabinet_run_item(rv)
    assert item.targets == [N2_R]                                          # the left end is taped; the right one is not
    assert "right end" in item.where and "left end" not in item.where
    no_target_twice(rv, house)


def test_a_lone_cabinets_tilt_asks_for_the_right_end_once_its_depth_is_taped(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", deep_wall_cabinet)
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, cab_from=84, cab_tilt=1.5)))
    assert any(f.code == "SCAN-02" and f.severity == "WARN" and "wall-cabinet run" in f.detail for f in rv.flags)
    item = cabinet_run_item(rv)
    assert item.targets == [N2_L, N2_R]
    taped(house, "kitchen-wall-n2.depth")
    after = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, cab_from=84, cab_tilt=1.5, name="t.glb")))
    flag = next(f for f in after.flags if f.code == "SCAN-02" and f.severity == "WARN" and "wall-cabinet run" in f.detail)
    assert flag.ask == "tape" and any(N2_R in t.targets for t in after.tape)
    no_target_twice(after, house)


def test_a_run_of_two_deep_cabinets_asks_its_ends_and_the_inner_depth_on_its_own(tmp_path, house):
    import capture_checklist as cc
    edit_yaml(house / "rooms/kitchen.yaml", two_deep_wall_cabinets)
    path = kitchen(tmp_path, cab_from=84)
    rv = sr.review(house, "kitchen", mesh=str(path))
    item = cabinet_run_item(rv)
    assert item.targets == [N2_L, N1_R]                                    # the run's ends: n2's left, n1's right
    assert "match within ¼ in" in item.where and "in deep in the mesh" in item.where and item.where.endswith(".")
    assert item.where.count("the scan says 18.0 in there; usual is 11–15 in") == 1       # on n2's left end only
    assert {"SCAN-04", "SCAN-06"} <= set(item.rules)
    own = next(t for t in rv.tape if t.rules == ["SCAN-04"])                 # n1's left end is a different spot
    assert own.targets == [N1_L] and own.where == "Wall to the front of the doors at its own left end (as you face the wall; the right end is measured separately). The scan says 18.0 in; usual is 11–15 in."
    no_target_twice(rv)
    cl = cc.build(house, "kitchen", scan_review=True, mesh=str(path))
    for target in (N2_L, N1_R, N1_L):
        assert len(asks_for(cl, target)) == 1
    assert not asks_for(cl, N2_R) and not asks_for(cl, "kitchen-wall-n1.depth")
    # tape at the run's left end: one number left, no note (the note sat on the taped end), and still a clear sentence
    d2 = tmp_path / "one-end"
    shutil.copytree(house, d2)
    taped(d2, N2_L)
    one = cabinet_run_item(sr.review(d2, "kitchen", mesh=str(path)))
    assert one.targets == [N1_R] and "two numbers" not in one.where and "match within" not in one.where
    after = cc.build(d2, "kitchen", scan_review=True, mesh=str(path))
    assert not asks_for(after, N2_L) and len(asks_for(after, N1_R)) == 1


def test_base_cabinets_ask_their_run_ends_and_a_deep_middle_depth_alone(tmp_path, house):
    def deep_bases(d):
        for f in d["fixtures"]:
            if f["id"] in ("kitchen-base-n1", "kitchen-base-n2"):
                f["depth"] = 30                                              # usual 23-27 in
    edit_yaml(house / "rooms/kitchen.yaml", deep_bases)
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path)))
    item = next(t for t in rv.tape if "ase run on wall W3" in t.what)
    assert item.targets == [B2_L, B1_R]
    assert item.where.count("the scan says 30.0 in there; usual is 23–27 in") == 1       # n2's left end
    own = [t for t in rv.tape if t.rules == ["SCAN-04"]]
    assert [t.targets for t in own] == [[B1_L]]                              # n1's left end is not an end of the run
    no_target_twice(rv)


# --- one name per physical measurement: a cabinet with a model check (SCAN-03) and a mesh run item

def with_wall_cabinets(*specs):
    """Wall cabinets on wall W3 (offset, depth, gap off the wall) next to the sample's kitchen-wall-n2 (offset 126,
    left end of the run); a gap puts the cabinet in the scan as a box standing that far off its wall (SCAN-03)."""
    def edit(d):
        from test_scan_review import place
        for name, offset, depth, gap in specs:
            if name != "kitchen-wall-n2":
                d["fixtures"].append({"id": name, "kind": "wall-cabinet", "wall": "kitchen-w3", "offset": offset,
                                      "width": 42, "depth": depth, "height": 30, "mount_height": 54})
            else:
                next(f for f in d["fixtures"] if f["id"] == name)["depth"] = depth
            if gap:
                place(d, [name], 0.0, gap)
    return edit


def base_off_wall(name, depth=30, gap=1.5):
    def edit(d):
        from test_scan_review import place
        next(f for f in d["fixtures"] if f["id"] == name)["depth"] = depth
        place(d, [name], 0.0, gap)
    return edit


def tape_flags_have_items(rv):
    held = {t for it in rv.tape for t in it.targets}
    for f in rv.flags:
        if f.ask == "tape":
            assert f.readings and set(f.readings) & held, (f.line(), f.readings)


def holders(rv, target):
    return [t for t in rv.tape if target in t.targets]


def test_a_base_cabinet_at_the_right_end_asks_its_left_end_and_the_run_asks_the_right(tmp_path, house):
    import capture_checklist as cc
    from test_scan_review import place
    edit_yaml(house / "rooms/kitchen.yaml", base_off_wall("kitchen-base-n1"))     # 30 in deep, 1.5 in off its wall
    path = kitchen(tmp_path, base_tilt=1.5)
    rv = sr.review(house, "kitchen", mesh=str(path))
    run = next(t for t in rv.tape if "ase run on wall W3" in t.what)
    assert run.targets == [B2_L, B1_R]                                   # left of the left-end cabinet, right of the right-end one
    own = holders(rv, B1_L)
    assert len(own) == 1 and own[0] is not run and own[0].targets == [B1_L]  # the cabinet's left end, asked once, apart
    assert "the scan says 31.5 in there; usual is 23–27 in" in own[0].where   # the wall to its front face, not the box depth
    assert own[0].current == {B1_L: 31.5} and {"SCAN-03", "SCAN-04"} <= set(own[0].rules)
    assert {"SCAN-02", "SCAN-03", "SCAN-06"} <= set(run.rules)
    no_target_twice(rv, house)
    tape_flags_have_items(rv)
    cl = cc.build(house, "kitchen", scan_review=True, mesh=str(path))
    assert canonical_twice(cl, house) == []
    for t in (B2_L, B1_L, B1_R):
        assert len(asks_for(cl, t)) == 1


def test_a_wall_cabinet_at_the_right_end_asks_its_left_end_and_the_run_asks_the_right(tmp_path, house):
    import capture_checklist as cc
    edit_yaml(house / "rooms/kitchen.yaml", with_wall_cabinets(("kitchen-wall-n1", 84, 14, 1.0)))
    path = kitchen(tmp_path, cab_from=84, cab_tilt=1.5)
    rv = sr.review(house, "kitchen", mesh=str(path))
    run = cabinet_run_item(rv)
    assert run.targets == [N2_L, N1_R]
    assert [t.targets for t in rv.tape if N1_L in t.targets] == [[N1_L]]
    assert any(f.code == "SCAN-03" and f.where == "kitchen-wall-n1" for f in rv.flags)
    no_target_twice(rv, house)
    tape_flags_have_items(rv)
    cl = cc.build(house, "kitchen", scan_review=True, mesh=str(path))
    assert canonical_twice(cl, house) == [] and len(asks_for(cl, N1_L)) == 1


def test_a_base_cabinet_at_the_left_end_asks_its_right_end_and_the_run_asks_the_left(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", base_off_wall("kitchen-base-n2"))
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, base_tilt=1.5)))
    run = next(t for t in rv.tape if "ase run on wall W3" in t.what)
    assert run.targets == [B2_L, B1_R]
    assert [t.targets for t in rv.tape if B2_R in t.targets] == [[B2_R]]
    no_target_twice(rv, house)
    tape_flags_have_items(rv)


def test_a_wall_cabinet_at_the_left_end_asks_its_right_end_and_the_run_asks_the_left(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", with_wall_cabinets(("kitchen-wall-n1", 84, 12, 0), ("kitchen-wall-n2", 126, 12, 1.0)))
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, cab_from=84, cab_tilt=1.5)))
    run = cabinet_run_item(rv)
    assert run.targets == [N2_L, N1_R]
    assert [t.targets for t in rv.tape if N2_R in t.targets] == [[N2_R]]
    no_target_twice(rv, house)
    tape_flags_have_items(rv)


@pytest.mark.parametrize("name,gone,left", [(None, None, None), ("kitchen-wall-n2.depth", N2_L, N2_R),
                                            (N2_L, N2_L, N2_R), (N2_R, N2_R, N2_L)])
def test_a_lone_cabinet_with_a_model_check_and_a_run_asks_each_reading_once(tmp_path, house, name, gone, left):
    import capture_checklist as cc
    edit_yaml(house / "rooms/kitchen.yaml", with_wall_cabinets(("kitchen-wall-n2", 126, 12, 1.0)))
    if name:
        taped(house, name)
    path = kitchen(tmp_path, cab_from=84, cab_tilt=1.5)
    rv = sr.review(house, "kitchen", mesh=str(path))
    assert any(f.code == "SCAN-03" and f.where == "kitchen-wall-n2" for f in rv.flags)
    no_target_twice(rv, house)                   # the review list never holds a canonical reading twice
    tape_flags_have_items(rv)
    asked = [t for it in rv.tape for t in it.targets if "wall-n2" in t]
    assert sorted(asked) == ([N2_L, N2_R] if name is None else [left])
    assert len(rv.tape) == 1 and cabinet_run_item(rv) is rv.tape[0]       # the run item holds them all
    cl = cc.build(house, "kitchen", scan_review=True, mesh=str(path))
    assert canonical_twice(cl, house) == []
    if gone:
        assert not asks_for(cl, gone)


def test_a_lone_cabinet_with_a_model_check_and_no_mesh_asks_each_reading_once(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", with_wall_cabinets(("kitchen-wall-n2", 126, 12, 1.0)))
    taped(house, "kitchen-wall-n2.depth")
    rv = sr.review(house, "kitchen")
    assert [t.targets for t in rv.tape if "wall-n2" in " ".join(t.targets)] == [[N2_R]]
    no_target_twice(rv, house)


def test_a_deep_middle_cabinet_keeps_its_own_ask_between_a_runs_two_ends(tmp_path, house):
    import capture_checklist as cc
    N0_R = "kitchen:wall-n0-wall-to-face-right"
    edit_yaml(house / "rooms/kitchen.yaml", with_wall_cabinets(("kitchen-wall-n0", 42, 12, 0), ("kitchen-wall-n1", 84, 18, 0)))
    path = kitchen(tmp_path, cab_from=42, cab_tilt=1.5)
    rv = sr.review(house, "kitchen", mesh=str(path))
    run = cabinet_run_item(rv)
    assert run.targets == [N2_L, N0_R]
    middle = holders(rv, N1_L)
    assert len(middle) == 1 and middle[0].targets == [N1_L] and middle[0].rules == ["SCAN-04"]
    assert "usual is 11–15 in" in middle[0].where and "usual is" not in run.where
    no_target_twice(rv, house)
    tape_flags_have_items(rv)
    assert canonical_twice(cc.build(house, "kitchen", scan_review=True, mesh=str(path)), house) == []


def test_a_deep_middle_cabinet_off_its_wall_carries_the_note_in_its_model_check_item(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", with_wall_cabinets(("kitchen-wall-n0", 42, 12, 0), ("kitchen-wall-n1", 84, 18, 1.0)))
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, cab_from=42, cab_tilt=1.5)))
    middle = holders(rv, N1_L)
    assert len(middle) == 1 and middle[0].targets == [N1_L, N1_R] and middle[0].current == {N1_L: 19.0, N1_R: 19.0}
    assert {"SCAN-03", "SCAN-04"} <= set(middle[0].rules)
    assert "left end (the scan says 19.0 in there; usual is 11–15 in)" in middle[0].where
    assert not [t for t in rv.tape if t.rules == ["SCAN-04"]]
    no_target_twice(rv, house)


def test_a_deep_cabinet_that_is_not_off_its_wall_gets_a_depth_item_that_asks_the_left_reading(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", deep_wall_cabinet)
    rv = sr.review(house, "kitchen")
    assert len(rv.tape) == 2 and rv.tape[1].targets == [N2_L] and rv.tape[1].rules == ["SCAN-04"]
    assert rv.tape[1].where == "Wall to the front of the doors at its own left end (as you face the wall). The scan says 18.0 in; usual is 11–15 in."
    assert rv.tape[1].current == {N2_L: 18.0}


def test_a_depth_item_says_it_is_the_other_end_once_the_right_end_is_taped(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", deep_wall_cabinet)
    taped(house, N2_R)
    rv = sr.review(house, "kitchen")
    item = next(t for t in rv.tape if t.rules == ["SCAN-04"])
    assert item.targets == [N2_L]
    assert item.where == ("Wall to the front of the doors at its own left end (as you face the wall; the right end is "
                          "measured separately). The scan says 18.0 in; usual is 11–15 in.")


def test_an_islands_depth_item_does_not_mention_a_wall(house):
    def deep_island(d):
        next(f for f in d["fixtures"] if f["kind"] == "island")["depth"] = 70
    edit_yaml(house / "rooms/kitchen.yaml", deep_island)
    rv = sr.review(house, "kitchen")
    item = next(t for t in rv.tape if t.rules == ["SCAN-04"] and t.targets[0].endswith(".depth"))
    assert item.where == "Countertop width, front edge to back edge. The scan says 70.0 in; usual is 24–60 in."
    assert item.where.startswith("Countertop width, front edge to back edge.") and "wall" not in item.where.lower()


# --- a flag whose readings are all taped stops asking

def test_a_run_flag_whose_ends_are_taped_asks_nothing(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", deep_wall_cabinet)
    taped(house, N2_L, N2_R)
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, cab_from=84, cab_tilt=1.5)))
    flags = [f for f in rv.flags if f.code in ("SCAN-02", "SCAN-06") and "wall-cabinet run" in f.detail and f.severity != "INFO"
             or f.code == "SCAN-06" and "wall-cabinet run" in f.detail]
    assert flags and all(f.ask == "none" and f.detail.endswith("settled by tape") for f in flags)
    assert not rv.tape
    tape_flags_have_items(rv)


def test_the_rescan_text_has_no_tape_sentence_when_the_tape_item_is_gone(tmp_path, house):
    from test_scan_review import place
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-sink", "kitchen-base-n2"], 2.0, 0.0))
    path = kitchen(tmp_path, base_tilt=1.5, base_depth=27.5)
    before = sr.review(house, "kitchen", mesh=str(path))
    assert "tape measure" in next(r for r in before.rescans if r["wall"] == "kitchen-w3")["why"]
    taped(house, B2_L, B1_R)
    rv = sr.review(house, "kitchen", mesh=str(path))
    resc = next(r for r in rv.rescans if r["wall"] == "kitchen-w3")
    assert "off parallel" in resc["why"] and "tape" not in resc["why"]
    warn = next(f for f in rv.flags if f.code == "SCAN-02" and f.severity == "WARN" and "base run on wall W3" in f.detail)
    assert warn.ask == "none" and "settled by tape" in warn.detail
    assert not [t for t in rv.tape if "kitchen-w3" in t.entities]


def test_a_model_flag_whose_readings_are_all_taped_asks_nothing(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", base_off_wall("kitchen-base-n1"))
    taped(house, B1_L, B1_R)
    rv = sr.review(house, "kitchen")
    assert not [f for f in rv.flags if f.where == "kitchen-base-n1"]           # taped at both ends: nothing to flag


def test_a_tape_of_one_end_leaves_the_flag_asking_for_the_other(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", base_off_wall("kitchen-base-n1"))
    taped(house, "kitchen-base-n1.depth")
    rv = sr.review(house, "kitchen")
    assert [t.targets for t in rv.tape if "base-n1" in " ".join(t.targets)] == [[B1_R]]
    assert all(f.ask == "tape" for f in rv.flags if f.where == "kitchen-base-n1" and f.code == "SCAN-03")
    tape_flags_have_items(rv)


# --- property: over several setups, each reading is asked once, in the review's list and in the checklist

def _setups():
    from test_scan_review import place
    return {
        "sample": (lambda d: None, {}),
        "base right end off wall": (base_off_wall("kitchen-base-n1"), {"base_tilt": 1.5}),
        "base left end off wall": (base_off_wall("kitchen-base-n2"), {"base_tilt": 1.5}),
        "base deep, no tilt": (base_off_wall("kitchen-base-n1", 30, 0.0), {"base_depth": 27.5}),
        "lone wall cabinet": (with_wall_cabinets(("kitchen-wall-n2", 126, 12, 1.0)), {"cab_from": 84, "cab_tilt": 1.5}),
        "deep lone wall cabinet": (with_wall_cabinets(("kitchen-wall-n2", 126, 18, 0)), {}),
        "two wall cabinets": (with_wall_cabinets(("kitchen-wall-n1", 84, 18, 1.0), ("kitchen-wall-n2", 126, 18, 1.0)),
                              {"cab_from": 84, "cab_tilt": 1.5}),
        "three wall cabinets": (with_wall_cabinets(("kitchen-wall-n0", 42, 12, 1.0), ("kitchen-wall-n1", 84, 18, 0),
                                                   ("kitchen-wall-n2", 126, 12, 0)), {"cab_from": 42, "cab_tilt": 1.5}),
        "rescanned run": (lambda d: place(d, ["kitchen-base-n1", "kitchen-sink", "kitchen-base-n2"], 2.0, 0.0),
                          {"base_tilt": 1.5, "base_depth": 27.5}),
    }


@pytest.mark.parametrize("setup", list(_setups()))
@pytest.mark.parametrize("taped_as", [None, "depth", "left", "right"])
def test_every_reading_is_asked_once_and_every_tape_flag_has_an_item(tmp_path, house, setup, taped_as):
    import capture_checklist as cc
    edit, kw = _setups()[setup]
    edit_yaml(house / "rooms/kitchen.yaml", edit)
    ids = [f["id"] for f in yaml.safe_load((house / "rooms/kitchen.yaml").read_text())["fixtures"]
           if f["kind"] in ("base-cabinet", "wall-cabinet") and f.get("wall") == "kitchen-w3"]
    if taped_as:
        names = {"depth": [f"{i}.depth" for i in ids],
                 "left": [f"kitchen:{i.removeprefix('kitchen-')}-wall-to-face-left" for i in ids],
                 "right": [f"kitchen:{i.removeprefix('kitchen-')}-wall-to-face-right" for i in ids]}[taped_as]
        taped(house, *names[:1])
    path = kitchen(tmp_path, **kw)
    rv = sr.review(house, "kitchen", mesh=str(path))
    no_target_twice(rv, house)
    tape_flags_have_items(rv)
    cl = cc.build(house, "kitchen", scan_review=True, mesh=str(path))
    assert canonical_twice(cl, house) == []
    done = cc.measured_targets(house)
    assert not {t for it in rv.tape for t in it.targets} & done              # nothing already taped is asked
    for it in rv.tape:
        assert it.where.strip().endswith(".") and ".." not in it.where, it.where


def test_depth_is_an_alias_of_the_left_reading_and_of_nothing_else(house):
    import capture_checklist as cc
    aliases = cc.depth_aliases(house)
    assert cc.canonical("kitchen-wall-n2.depth", aliases) == N2_L
    assert cc.canonical("kitchen-base-n1.depth", aliases) == B1_L
    for other in ("kitchen-island.depth", "kitchen-wall-n2.height", N2_R, "kitchen-wall-n2-wall-to-face-right"):
        assert cc.canonical(other, aliases) == other
    taped(house, "kitchen-wall-n2.depth", "kitchen-island.depth")
    assert {N2_L, "kitchen-island.depth"} <= cc.measured_targets(house) and "kitchen-wall-n2.depth" not in cc.measured_targets(house)


def test_a_tilt_the_mesh_shows_keeps_its_tape_item_on_a_rescanned_run(tmp_path, house):
    from test_scan_review import place
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: place(d, ["kitchen-base-n1", "kitchen-sink", "kitchen-base-n2"], 2.0, 0.0))
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, base_tilt=1.5, base_depth=27.5)))
    resc = next(r for r in rv.rescans if r["wall"] == "kitchen-w3")
    warn = next(f for f in rv.flags if f.code == "SCAN-02" and f.severity == "WARN" and "base run on wall W3" in f.detail)
    assert warn.ask == "tape"
    item = next(t for t in rv.tape if "SCAN-02" in t.rules and "kitchen-w3" in t.entities)
    assert len(item.targets) == 2 and "off parallel" in item.where
    assert "deep in the mesh" not in item.where                         # the depth is the rescan's to settle
    depth = next(f for f in rv.flags if f.code == "SCAN-06" and "base run on wall W3" in f.detail and "depth" in f.detail)
    assert depth.ask == "rescan"
    assert "off parallel" in resc["why"] and "tape" in resc["why"]
    no_target_twice(rv, house)


def test_a_wall_further_in_than_the_scan_has_it_is_flagged(tmp_path):
    """The mesh can't say which of two opposite walls moved, only that the room between them is shorter."""
    rv = review(tmp_path, wall_in=3.0)
    flags = [f for f in rv.flags if f.code == "SCAN-06" and "the mesh has" in f.detail]
    assert len(flags) == 1 and flags[0].ask == "none" and flags[0].severity == "INFO"
    assert flags[0].detail == "from wall W1 to wall W3 the mesh has the room 3.0 in shorter than this scan", flags[0].detail
    longer = [f for f in review(tmp_path, wall_in=-3.0, name="out.glb").flags if f.code == "SCAN-06" and "the mesh has" in f.detail]
    assert len(longer) == 1 and "3.0 in longer than this scan" in longer[0].detail


# --------------------------------------------------------------------------- 5. SCAN-01 scope

def test_every_corner_the_mesh_measures_is_judged(tmp_path):
    rv = review(tmp_path, corner_deg=3.0, clutter=True)
    warn = {f.where: f for f in corner_flags(rv, "WARN")}
    assert set(warn) == {"kitchen-w2/kitchen-w3", "kitchen-w3/kitchen-w4"}
    assert warn["kitchen-w2/kitchen-w3"].ask == "tape" and "3-4-5" in warn["kitchen-w2/kitchen-w3"].detail
    assert warn["kitchen-w3/kitchen-w4"].ask == "none"              # w4 carries no built-ins: nothing to tape between
    assert len(corner_items(rv)) == 1
    assert len([f for f in corner_flags(rv, "INFO") if "square within" in f.detail]) == 2


def test_a_square_room_has_every_corner_judged_square_and_the_tape_check_dropped(tmp_path):
    rv = review(tmp_path, clutter=True)
    assert len(corner_flags(rv, "INFO")) == 4 and not corner_flags(rv, "WARN")
    assert not corner_items(rv)
    assert "0 corner(s)" in next(f for f in rv.flags if f.code == "SCAN-01" and f.where == "kitchen").detail


def test_the_out_of_square_number_comes_with_the_corner_item(tmp_path):
    rv = review(tmp_path, corner_deg=1.5)
    measured = float(next(f for f in corner_flags(rv, "WARN") if f.ask == "tape").detail.split("corner ")[1].split("°")[0])
    assert abs(measured - 88.5) < 0.4       # the room's real angle at that corner, not its supplement
    assert len(corner_items(rv)) == 1 and "mesh scan says about 1.5" in corner_items(rv)[0].where


def true_corner(p, a, b):
    """The angle at p between the directions to a and b, in degrees."""
    u, v = np.array(a, float) - p, np.array(b, float) - p
    return math.degrees(math.acos(u @ v / (np.linalg.norm(u) * np.linalg.norm(v))))


@pytest.mark.parametrize("clockwise", [False, True])
def test_the_two_corners_of_a_turned_wall_print_their_real_angles(tmp_path, house, clockwise):
    """One wall turned 1.5 degrees about one end: its two corners are about 88.5 and 91.5 degrees and sum to 180."""
    if clockwise:
        edit_yaml(house / "rooms/kitchen.yaml", reverse_walls)
    rv = review(tmp_path, house=house, corner_deg=1.5)
    ne = np.array([168.0, 144.0])
    nw = turn_about([0.0, 144.0], ne, 1.5)
    want = {"kitchen-w2/kitchen-w3": true_corner(ne, [168, 0], nw),
            "kitchen-w3/kitchen-w4": true_corner(nw, ne, [0, 0])}
    shown = {}
    for f in corner_flags(rv, "WARN"):
        shown[f.where] = float(f.detail.split("this corner ")[1].split("°")[0])
    assert set(shown) == set(want), [f.detail for f in rv.flags]
    for where, deg in want.items():
        assert abs(shown[where] - deg) < 0.4, (where, shown[where], deg)
    assert abs(sum(shown.values()) - 180.0) < 0.6
    assert abs(min(shown.values()) - 88.5) < 0.4 and abs(max(shown.values()) - 91.5) < 0.4


def test_an_unsquared_model_is_compared_with_the_mesh(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", lambda d: turn_model_north_wall(d, 3.0))
    both = review(tmp_path, house=house, corner_deg=3.0)               # the scans agree the corner is 3 degrees out
    warn = next(f for f in corner_flags(both, "WARN") if f.where == "kitchen-w2/kitchen-w3")
    assert "this scan has it at" in warn.detail and "disagree" not in warn.detail
    assert len(corner_items(both)) == 1                                # no 3-4-5 from the squared check, but built-ins on both walls
    differ = review(tmp_path, house=house, corner_deg=0.0, name="square.glb")      # the mesh shows it square
    warn = next(f for f in corner_flags(differ, "WARN") if f.where == "kitchen-w2/kitchen-w3")
    assert "the two scans disagree" in warn.detail and "this scan has it" in warn.detail


def test_an_unreliable_wall_keeps_the_corner_check(tmp_path):
    rv = review(tmp_path, wavy="w2")
    assert not rv.mesh["walls"]["kitchen-w2"]["reliable"]
    assert corner_items(rv)
    assert any("doesn't show enough of both walls" in f.detail and f.ask == "tape" for f in corner_flags(rv, "INFO"))


def test_a_wall_the_mesh_barely_shows_keeps_the_corner_check(tmp_path):
    rv = review(tmp_path, omit="w3")
    assert "kitchen-w3" not in rv.mesh["walls"]
    assert corner_items(rv)
    assert any("doesn't show enough of both walls" in f.detail for f in rv.flags if f.code == "SCAN-01")


def test_walls_listed_clockwise_give_the_same_answers(tmp_path, house):
    edit_yaml(house / "rooms/kitchen.yaml", reverse_walls)
    rv = review(tmp_path, house=house, corner_deg=2.0)
    warn = [f for f in corner_flags(rv, "WARN")]
    assert {f.where for f in warn} == {"kitchen-w2/kitchen-w3", "kitchen-w3/kitchen-w4"}
    assert all(abs(float(f.detail.split("(")[1].split("°")[0]) - 2.0) < 0.4 for f in warn), [f.detail for f in warn]
    runs = {(r["wall"], r["level"]): r for r in rv.mesh["runs"]}
    assert abs(runs[("kitchen-w3", "base")]["depth_mesh_in"] - 24.75) < 0.7
    assert abs(runs[("kitchen-w2", "base")]["depth_mesh_in"] - 24.75) < 0.7
    sq = review(tmp_path, house=house, name="square.glb")
    assert not corner_flags(sq, "WARN") and not [f for f in sq.flags if f.code == "SCAN-06"]


# --------------------------------------------------------------------------- 6. errors

def run_cli(capsys, *argv):
    code = sr.main([str(SAMPLE), "--room", "kitchen", *argv])
    err = capsys.readouterr().err
    return code, err


def test_bad_mesh_files_exit_2_with_one_line(tmp_path, capsys):
    missing = tmp_path / "missing.glb"
    text = tmp_path / "notes.glb"
    text.write_text("this is not a mesh, it is a note about one, long enough to read")
    zipped = glb_file(tmp_path / "draco.glb", *one_triangle(), extensions=["KHR_draco_mesh_compression"])
    strips = glb_file(tmp_path / "strips.glb", *one_triangle(), mode=5)
    cases = {missing: "no such file", text: "not a glTF 2.0 binary", zipped: "compressed meshes", strips: "found triangle strips"}
    for path, words in cases.items():
        code, err = run_cli(capsys, "--mesh", str(path))
        assert code == 2 and words in err and err.count("\n") == 1 and "Traceback" not in err, (path.name, err)
    code, err = run_cli(capsys, "--mesh", "ev-scan-sample")
    assert code == 2 and "not a .glb file or an evidence ID" in err


def test_a_mesh_without_a_floor_is_reported_not_crashed(tmp_path, capsys):
    path = glb_file(tmp_path / "wall.glb", *one_triangle(vertical=True))
    code, err = run_cli(capsys, "--mesh", str(path))
    assert code == 2 and "no floor" in err and err.count("\n") == 1


def test_a_truncated_glb_is_reported(tmp_path, capsys):
    good = kitchen(tmp_path)
    (tmp_path / "cut.glb").write_bytes(good.read_bytes()[:-4000])
    code, err = run_cli(capsys, "--mesh", str(tmp_path / "cut.glb"))
    assert code == 2 and err.count("\n") == 1 and "Traceback" not in err


def test_mesh_by_evidence_id_and_bad_references(tmp_path, house):
    path = kitchen(tmp_path)
    (house / "evidence/mesh.glb").write_bytes(path.read_bytes())
    index = house / "evidence/index.yaml"
    data = yaml.safe_load(index.read_text())
    data["evidence"] += [{"id": "ev-mesh-sample", "kind": "scan", "title": "Synthetic mesh", "date": "2026-01-10",
                          "path": "evidence/mesh.glb"},
                         {"id": "ev-mesh-gone", "kind": "scan", "title": "Gone", "date": "2026-01-10", "path": "evidence/gone.glb"}]
    index.write_text(yaml.safe_dump(data, sort_keys=False))
    assert sr.resolve_mesh(house, "ev-mesh-sample") == house / "evidence/mesh.glb"
    with pytest.raises(mesh_glb.GlbError, match="not a .glb file"):
        sr.resolve_mesh(house, "ev-scan-sample")
    with pytest.raises(mesh_glb.GlbError, match="isn't in the data repo"):
        sr.resolve_mesh(house, "ev-mesh-gone")


# --------------------------------------------------------------------------- 7. distance-grid lookups

def test_grid_lookups_take_the_nearest_cell():
    grid = np.arange(25, dtype=float).reshape(5, 5)         # grid[iy, ix]
    origin = (10.0, 20.0, 2.0)                               # cell (ix, iy) sits at (10 + 2 ix, 20 + 2 iy)
    q = np.array([[10.9, 20.0], [11.1, 20.0], [13.9, 25.1], [30.0, 20.0], [10.0, 19.2]])
    got = sm._lookup(grid, origin, q, cap=99.0)
    assert got.tolist() == [0.0, 1.0, 17.0, 99.0, 0.0]       # 10.9 is nearer cell 0, 11.1 nearer cell 1 (not the floor)


@pytest.mark.registration
def test_the_refusal_names_the_test_that_failed():
    reg = sm.Registration(0.0, (0, 0), 0.31, 4.2, False, "")
    room = yaml.safe_load((SAMPLE / "rooms/kitchen.yaml").read_text())
    s = Scan()
    s.flat(0, 0, 400, 30, 0)
    s.quad([0, 0], [400, 0], 0, 96, (0, 1))
    s.quad([400, 30], [0, 30], 0, 96, (0, -1))
    import tempfile, pathlib
    path = pathlib.Path(tempfile.mkdtemp()) / "hall.glb"
    s.write(path)
    got = sm.register(sm.load_mesh(path), room, fronts=fronts_of(room))
    assert not got.ok and "within 2 in of a wall" in got.reason and "median distance" in got.reason
    assert reg.share_within_2in == 0.31          # (the dataclass carries what the review quotes)


# --------------------------------------------------------------------------- 6/9. reading GLB files by hand

class GlbFile:
    """A .glb written by hand, so the reader meets what real exporters write and write_glb never does."""

    def __init__(self):
        self.bin, self.views, self.accessors = b"", [], []

    def view(self, data: bytes, stride=None) -> int:
        self.bin += b"\x00" * ((4 - len(self.bin) % 4) % 4)
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if stride:
            v["byteStride"] = stride
        self.bin += data
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, view, comp, typ, count, offset=0) -> int:
        self.accessors.append({"bufferView": view, "componentType": comp, "type": typ, "count": count,
                               "byteOffset": offset})
        return len(self.accessors) - 1

    def save(self, path, nodes, meshes, scenes=True, **extra):
        gl = {"asset": {"version": "2.0"}, "nodes": nodes, "meshes": meshes, "buffers": [{"byteLength": len(self.bin)}],
              "bufferViews": self.views, "accessors": self.accessors, **extra}
        if scenes:
            gl.update(scene=0, scenes=[{"nodes": [0]}])
        js = json.dumps(gl).encode()
        js += b" " * ((4 - len(js) % 4) % 4)
        binary = self.bin + b"\x00" * ((4 - len(self.bin) % 4) % 4)
        chunks = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(binary), b"BIN\x00") + binary
        path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks)
        return path


TRI = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)


def prim(pos_acc, idx_acc=None, mode=4):
    p = {"attributes": {"POSITION": pos_acc}, "mode": mode}
    if idx_acc is not None:
        p["indices"] = idx_acc
    return p


def one_triangle(vertical=False):
    return (np.array([[0, 0, 0], [1, 0, 0], [0, 0, 1]], np.float32) if vertical else TRI,)


def glb_file(path, verts, mode=4, extensions=None):
    g = GlbFile()
    acc = g.accessor(g.view(verts.tobytes()), 5126, "VEC3", len(verts))
    extra = {"extensionsRequired": extensions, "extensionsUsed": extensions} if extensions else {}
    return g.save(path, [{"mesh": 0}], [{"primitives": [prim(acc, mode=mode)]}], **extra)


def test_reading_applies_node_translation_rotation_and_scale(tmp_path):
    g = GlbFile()
    acc = g.accessor(g.view(TRI.tobytes()), 5126, "VEC3", 3)
    r = math.sqrt(0.5)                                              # a quarter turn about +Y
    nodes = [{"children": [1], "scale": [2, 2, 2], "translation": [0, 1, 0]},
             {"mesh": 0, "translation": [1, 0, 0], "rotation": [0, r, 0, r]}]
    v, f = mesh_glb.read_glb(g.save(tmp_path / "trs.glb", nodes, [{"primitives": [prim(acc)]}]))
    turned = np.array([[p[2], p[1], -p[0]] for p in TRI]) + [1, 0, 0]       # R(+Y, 90 deg) then the child's move
    assert np.allclose(v, turned * 2 + [0, 1, 0], atol=1e-5) and f.tolist() == [[0, 1, 2]]


def test_reading_applies_a_node_matrix(tmp_path):
    g = GlbFile()
    acc = g.accessor(g.view(TRI.tobytes()), 5126, "VEC3", 3)
    column_major = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 5, 6, 7, 1]         # a translation by (5, 6, 7)
    v, _ = mesh_glb.read_glb(g.save(tmp_path / "m.glb", [{"mesh": 0, "matrix": column_major}], [{"primitives": [prim(acc)]}]))
    assert np.allclose(v, TRI + [5, 6, 7])


def test_reading_interleaved_attributes_uint16_indices_and_two_meshes(tmp_path):
    g = GlbFile()
    quad = np.array([[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]], np.float32)
    normals = np.tile(np.array([0, 0, 1], np.float32), (4, 1))
    inter = g.view(np.c_[quad, normals].astype(np.float32).tobytes(), stride=24)       # position then normal, per vertex
    pos0 = g.accessor(inter, 5126, "VEC3", 4)
    idx0 = g.accessor(g.view(np.array([0, 1, 2, 0, 2, 3], np.uint16).tobytes()), 5123, "SCALAR", 6)
    pos1 = g.accessor(g.view((TRI + [10, 0, 0]).astype(np.float32).tobytes()), 5126, "VEC3", 3)           # a second mesh, no indices
    nodes = [{"children": [1, 2]}, {"mesh": 0}, {"mesh": 1}]
    v, f = mesh_glb.read_glb(g.save(tmp_path / "two.glb", nodes,
                                    [{"primitives": [prim(pos0, idx0)]}, {"primitives": [prim(pos1)]}]))
    assert len(v) == 7 and np.allclose(v[:4], quad) and np.allclose(v[4:], TRI + [10, 0, 0])
    assert sorted(map(tuple, f.tolist())) == [(0, 1, 2), (0, 2, 3), (4, 5, 6)]


def test_without_a_scene_each_node_is_visited_once(tmp_path):
    g = GlbFile()
    acc = g.accessor(g.view(TRI.tobytes()), 5126, "VEC3", 3)
    v, f = mesh_glb.read_glb(g.save(tmp_path / "noscene.glb", [{"children": [1]}, {"mesh": 0}],
                                    [{"primitives": [prim(acc)]}], scenes=False))
    assert len(v) == 3 and len(f) == 1


def test_non_triangle_modes_are_named(tmp_path):
    for mode, word in ((5, "triangle strips"), (6, "triangle fans"), (1, "lines")):
        with pytest.raises(mesh_glb.GlbError, match=f"only triangle lists .mode 4. are supported; found {word}"):
            mesh_glb.read_glb(glb_file(tmp_path / "m.glb", TRI, mode=mode))
    g = GlbFile()                                                     # a triangle list plus a strip: the strip's surface would be lost
    a = g.accessor(g.view(TRI.tobytes()), 5126, "VEC3", 3)
    with pytest.raises(mesh_glb.GlbError, match="found triangle strips"):
        mesh_glb.read_glb(g.save(tmp_path / "mix.glb", [{"mesh": 0}], [{"primitives": [prim(a), prim(a, mode=5)]}]))
    g = GlbFile()                                                     # points are only a cloud: skipped, the triangles stay
    a = g.accessor(g.view(TRI.tobytes()), 5126, "VEC3", 3)
    v, _ = mesh_glb.read_glb(g.save(tmp_path / "pts.glb", [{"mesh": 0}], [{"primitives": [prim(a), prim(a, mode=0)]}]))
    assert len(v) == 3


# --- an item's rules are the rules of the readings it holds

def test_rules_do_not_travel_along_a_de_dupe_chain(tmp_path, house):
    """The right end of the base run is 30 in deep and 1.5 in off its wall, with the mesh base tilted: n1's SCAN-04 ask
    for its left end goes to its SCAN-03 item, whose right end goes to the run item. The run holds no depth reading."""
    edit_yaml(house / "rooms/kitchen.yaml", base_off_wall("kitchen-base-n1"))
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, base_tilt=1.5)))
    run = next(t for t in rv.tape if "ase run on wall W3" in t.what)
    assert run.targets == [B2_L, B1_R] and "SCAN-04" not in run.rules and {"SCAN-02", "SCAN-03"} <= set(run.rules)
    own = holders(rv, B1_L)[0]
    assert {"SCAN-03", "SCAN-04"} <= set(own.rules)


def test_dedupe_rules_follow_the_readings_whatever_the_order():
    """The same chain as above, on items before any de-dupe: a SCAN-04 ask for x's left end, x's SCAN-03 item
    (both ends) and a run item ending at x's right end. Every order gives the same items and rules."""
    import capture_checklist as cc
    from itertools import permutations
    xl, xr, al = "k:x-wall-to-face-left", "k:x-wall-to-face-right", "k:a-wall-to-face-left"

    def items():
        mk = lambda targets, rules, ctx: cc.Item(targets=targets, what="x", where="", rules=rules, conf="M",
                                                 priority=0, minutes=1, ctx=ctx)
        return [mk([xl], ["SCAN-04"], 0), mk([xl, xr], ["SCAN-03"], 1), mk([al, xr], ["SCAN-02", "SCAN-06"], 2)]
    for order in permutations(range(3)):
        got = cc.dedupe_readings([items()[i] for i in order], {}, share_rules=True)
        assert {tuple(i.targets): sorted(i.rules) for i in got} == {
            (xl,): ["SCAN-03", "SCAN-04"], (al, xr): ["SCAN-02", "SCAN-03", "SCAN-06"]}, order


def test_a_rescan_covering_two_tilted_runs_says_the_tape_sentence_once(tmp_path, house):
    def edits(d):                       # one rescan whose items span both levels: two tilted bases, a wall cabinet off its wall
        from test_scan_review import place
        place(d, ["kitchen-base-n1", "kitchen-sink"], 2.0, 0.0)
        place(d, ["kitchen-wall-n2"], 0.0, 1.0)
    edit_yaml(house / "rooms/kitchen.yaml", edits)
    rv = sr.review(house, "kitchen", mesh=str(kitchen(tmp_path, base_tilt=1.5, cab_tilt=1.5)))
    resc = next(r for r in rv.rescans if r["wall"] == "kitchen-w3")
    assert sum(1 for r, _ in rv.rescan_tape if r is resc) == 2      # both runs feed the same rescan: the duplicate path
    sentence = "A tilt the mesh shows stays after a rescan, so the checklist also asks for a tape measure"
    assert resc["why"].count(sentence) == 1
    assert resc["why"].endswith(".") and ".." not in resc["why"]
    assert all(r["why"].endswith(".") for r in rv.rescans)
