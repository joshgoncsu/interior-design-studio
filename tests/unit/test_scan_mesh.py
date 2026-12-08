"""Mesh checks of the scan review (CAP-52, SPEC §6.2): SCAN-01 corner angles and SCAN-06 scans agreeing.

Each test builds a synthetic mesh scan of the sample kitchen (walls, cabinet fronts, countertops,
an island), places it in its own scanner frame (turned and shifted, metres, +Y up), writes it
as a .glb and runs the review with --mesh.
"""

import math

import numpy as np
import pytest
import yaml

import mesh_glb
import scan_mesh as sm
import scan_review as sr
from conftest import SAMPLE

IN = 0.0254


class Scan:
    """Triangles in plan inches (x east, y north, z up), written out in a scanner's frame."""

    def __init__(self, seed=1):
        self.v, self.f = [], []
        self.rng = np.random.default_rng(seed)

    def quad(self, a, b, z0, z1, facing, cell=3.0):
        """A vertical rectangle from plan point a to b, heights z0..z1, faces pointing towards `facing`."""
        a, b = np.array(a, float), np.array(b, float)
        L = np.linalg.norm(b - a)
        nu, nv = max(1, int(L / cell)), max(1, int((z1 - z0) / cell))
        base = len(self.v)
        for j in range(nv + 1):
            for i in range(nu + 1):
                p = a + (b - a) * i / nu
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


def kitchen(tmp_path, corner_deg=0.0, base_depth=24.75, island_top=36.0):
    """The sample kitchen (168 x 144 in) as a mesh. corner_deg turns the north wall (w3) about the
    north-east corner, so the w2/w3 corner is out of square by that much."""
    s = Scan()
    ne = np.array([168.0, 144.0])
    nw = turn_about([0.0, 144.0], ne, corner_deg)
    s.flat(0, 0, 168, 144, 0)                                            # floor
    s.quad([0, 0], [168, 0], 0, 96, (0, 1))                              # w1, south
    s.quad([168, 0], ne, 0, 96, (-1, 0))                                 # w2, east
    s.quad(ne, nw, 0, 96, (0, -1))                                       # w3, north (maybe turned)
    s.quad(nw, [0, 0], 0, 96, (1, 0))                                    # w4, west
    # w3 run: base fronts from 24 in to the corner, counter on top; one wall cabinet at the east end
    u = (nw - ne) / np.linalg.norm(nw - ne)
    inward = np.array([u[1], -u[0]]) if u[1] * 0 - u[0] * -1 > 0 else np.array([-u[1], u[0]])
    inward = inward if inward[1] < 0 else -inward
    a, b = ne + u * 0, ne + u * 144
    s.quad(a + inward * base_depth, b + inward * base_depth, 4, 34.5, inward)
    s.quad(ne + inward * 12.75, ne + u * 42 + inward * 12.75, 56, 82, inward)
    # w2 run (east wall): base cabinets and range from y = 42 to 144, 24.75 in deep
    s.quad([168 - base_depth, 42], [168 - base_depth, 140], 4, 34.5, (-1, 0))
    # island 60 x 36 at (72, 60): sides and top
    s.flat(42, 42, 102, 78, island_top)
    s.quad([42, 42], [102, 42], 4, island_top - 1, (0, -1))
    s.quad([102, 78], [42, 78], 4, island_top - 1, (0, 1))
    path = tmp_path / "scan.glb"
    s.write(path)
    return path


def test_glb_round_trip(tmp_path):
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    f = np.array([[0, 1, 2], [0, 2, 3]])
    mesh_glb.write_glb(tmp_path / "t.glb", v, f)
    v2, f2 = mesh_glb.read_glb(tmp_path / "t.glb")
    assert np.allclose(v2, v) and (f2 == f).all()


def test_registration_finds_the_scanner_frame(tmp_path):
    room = yaml.safe_load((SAMPLE / "rooms/kitchen.yaml").read_text())
    reg = sm.register(sm.load_mesh(kitchen(tmp_path)), room)
    assert reg.ok and reg.share_within_2in > 0.9
    assert abs(((reg.turn_deg + 27.0) + 180) % 360 - 180) < 0.2     # undoes the scanner's 27° turn


def test_a_square_mesh_settles_the_corner_check(tmp_path):
    rv = sr.review(SAMPLE, "kitchen", mesh=str(kitchen(tmp_path)))
    assert not [t for t in rv.tape if t.rules == ["SCAN-01"]]
    assert any(f.code == "SCAN-01" and "square within" in f.detail for f in rv.flags)


def test_an_out_of_square_corner_keeps_its_check_with_the_mesh_number(tmp_path):
    rv = sr.review(SAMPLE, "kitchen", mesh=str(kitchen(tmp_path, corner_deg=1.5)))
    warn = [f for f in rv.flags if f.code == "SCAN-01" and f.severity == "WARN"]
    assert len(warn) == 1
    measured = float(warn[0].detail.split("corner ")[1].split("°")[0])
    assert abs(measured - 1.5) < 0.4
    corner = [t for t in rv.tape if t.rules == ["SCAN-01"]]
    assert len(corner) == 1 and "mesh scan says about" in corner[0].where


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
    assert any("island height" in d and "38.0 in in the mesh" in d for d in details), details


def test_a_mesh_of_somewhere_else_is_refused(tmp_path):
    s = Scan()
    s.flat(0, 0, 400, 30, 0)
    s.quad([0, 0], [400, 0], 0, 96, (0, 1))
    s.quad([400, 30], [0, 30], 0, 96, (0, -1))      # a long, narrow hallway
    path = tmp_path / "hall.glb"
    s.write(path)
    rv = sr.review(SAMPLE, "kitchen", mesh=str(path))
    assert any(f.code == "SCAN-06" and "couldn't line the mesh up" in f.detail for f in rv.flags)
    assert [t for t in rv.tape if t.rules == ["SCAN-01"]]          # the corner check stays


def test_mesh_by_evidence_id_and_bad_references(tmp_path, house):
    path = kitchen(tmp_path)
    (house / "evidence/mesh.glb").write_bytes(path.read_bytes())
    index = house / "evidence/index.yaml"
    data = yaml.safe_load(index.read_text())
    data["evidence"].append({"id": "ev-mesh-sample", "kind": "scan", "title": "Synthetic mesh", "date": "2026-01-10",
                             "path": "evidence/mesh.glb"})
    index.write_text(yaml.safe_dump(data, sort_keys=False))
    assert sr.resolve_mesh(house, "ev-mesh-sample") == house / "evidence/mesh.glb"
    with pytest.raises(SystemExit):
        sr.resolve_mesh(house, "ev-scan-sample")
