"""scripts/scan_photos.py on the synthetic scan: extraction, which items are in view, and the photo-check status."""

import base64
import json
import math

import pytest
import yaml

import import_roomtrace as imp
import scan_photos as sp
from synthetic_scan import D, IN_TO_M, W, make_scan, make_usdz, to_scan

FLOOR_M = -0.9


def camera(at, look_at, up_in=58):
    """An upright-phone photo record: the sensor's x axis points down, its y axis to the right, -z ahead."""
    (sx, sy), (tx, ty) = to_scan(*at), to_scan(*look_at)
    n = math.dist((sx, sy), (tx, ty))
    fx, fz = (tx - sx) / n, (ty - sy) / n
    x_axis, y_axis, z_axis = (0, -1, 0), (-fz, 0, fx), (-fx, 0, -fz)
    pos = (sx * IN_TO_M, FLOOR_M + up_in * IN_TO_M, sy * IN_TO_M)
    m = [*x_axis, 0, *y_axis, 0, *z_axis, 0, *pos, 1]
    return {"cameraTransform": m, "intrinsics": [1340, 0, 0, 0, 1340, 0, 960, 720, 1], "sensorWidth": 1920,
            "sensorHeight": 1440, "imageOrientation": 3, "takenAt": "2026-01-10T15:00:00Z"}


@pytest.fixture
def files(tmp_path, house):
    scan = make_scan()
    jpeg = base64.b64encode(b"\xff\xd8\xff fake").decode()
    scan["wallPhotos"] = [{"jpeg": jpeg, "photo": camera((120, 60), (120, D))}, {"jpeg": jpeg, "photo": camera((120, 90), (120, 0))}]
    path, usdz, room = tmp_path / "scan.json", tmp_path / "scan.usdz", house / "rooms/scanned.yaml"
    path.write_text(json.dumps(scan))
    make_usdz(usdz)
    assert imp.main([str(path), "--usdz", str(usdz), "--out", str(room), "--room-id", "scanned", "--room-name", "Scanned",
                     "--evidence", "ev-scan-sample"]) == 0
    return path, usdz, room, house


def test_frame_inverse_undoes_point():
    frame, _ = imp.build_frame(make_scan()["floorPlan"], 1, None)
    assert frame.inverse(frame.point(12.5, -80)) == pytest.approx((12.5, -80))


def test_the_middle_of_the_view_is_the_middle_of_the_photo():
    x, y, dist = sp.project(camera((120, 60), (120, D)), to_scan(120, D), FLOOR_M / IN_TO_M + 58)
    assert (x, y, dist) == pytest.approx((720, 960, D - 60))
    right, _, _ = sp.project(camera((120, 60), (120, D)), to_scan(100, D), FLOOR_M / IN_TO_M + 58)
    assert right > 720                      # facing +y with y drawn downward, smaller x is on the right
    _, low, _ = sp.project(camera((120, 60), (120, D)), to_scan(120, D), FLOOR_M / IN_TO_M + 30)
    assert low > 960                        # lower things are lower in the photo


def test_extract_writes_photos_and_lists_what_should_be_in_view(files, tmp_path, capsys):
    scan, usdz, room, _ = files
    out = tmp_path / "photos"
    assert sp.main(["extract", str(scan), "--out", str(out), "--usdz", str(usdz), "--room-file", str(room)]) == 0
    index = json.loads((out / "index.json").read_text())
    assert [(out / r["file"]).read_bytes()[:3] for r in index] == [b"\xff\xd8\xff"] * 2
    seen = [{i["id"] for i in r["in_view"]} for r in index]
    assert "scanned-range" in seen[0] and "scanned-range" not in seen[1]        # the range wall is behind the second one


def test_extract_refuses_the_engine_repo_and_bad_photos(files, tmp_path, capsys):
    scan, *_ = files
    assert sp.main(["extract", str(scan), "--out", str(sp.ENGINE_ROOT / "photos")]) == 2
    assert "private" in capsys.readouterr().err and not (sp.ENGINE_ROOT / "photos").exists()
    data = json.loads(scan.read_text())
    data["wallPhotos"][0]["jpeg"] = "not base64!"
    scan.write_text(json.dumps(data))
    assert sp.main(["extract", str(scan), "--out", str(tmp_path / "p")]) == 2
    assert sp.main(["extract", str(scan), "--out", str(tmp_path / "p"), "--usdz", str(files[1])]) == 2


def test_status_lists_unchecked_labels_until_they_are_checked(files, capsys):
    house = files[3]
    assert sp.main(["status", str(house), "--room", "scanned"]) == 1
    left, total = sp.status(house, "scanned")
    assert len(left) == total and "scanned-w1-door1" in left and "scanned-range" in left and "scanned-chair" not in left
    log = house / "decisions/photo-checks.yaml"
    log.parent.mkdir(exist_ok=True)
    kinds = dict(sp.to_check(yaml.safe_load(files[2].read_text())))
    checks = [{"item": i, "kind": kinds[i], "scan": "ev-scan-sample", "result": "confirmed"} for i in left]
    log.write_text(yaml.safe_dump({"checks": checks}))
    assert sp.main(["status", str(house), "--room", "scanned"]) == 0
    log.write_text(yaml.safe_dump({"checks": [{"item": left[0], "result": "yes"}]}))
    assert sp.main(["status", str(house), "--room", "scanned"]) == 2
    assert sp.main(["status", str(house), "--room", "nope"]) == 2


def test_a_check_counts_only_for_its_scan_and_kind(files):
    house, room = files[3], yaml.safe_load(files[2].read_text())
    log = house / "decisions/photo-checks.yaml"
    log.parent.mkdir(exist_ok=True)
    log.write_text(yaml.safe_dump({"checks": [{"item": i, "kind": k, "scan": "ev-scan-sample", "result": "confirmed"}
                                              for i, k in sp.to_check(room)]}))
    door = next(o for o in room["openings"] if o["kind"] == "door")
    door["kind"] = "window"
    files[2].write_text(yaml.safe_dump(room))
    assert sp.status(house, "scanned")[0] == [door["id"]]
    room["prov"]["ref"] = "ev-scan-later"
    files[2].write_text(yaml.safe_dump(room))
    left, total = sp.status(house, "scanned")
    assert len(left) == total
