"""Minimal reader and writer for binary glTF (.glb) triangle meshes, with numpy only.

Reads what mesh scanners such as Polycam export: one scene, nodes with optional matrix or
TRS transforms, triangle primitives (mode 4) with float32 POSITION and optional indices.
Textures, normals and UVs are ignored. Compressed meshes (KHR_draco_mesh_compression,
EXT_meshopt_compression) aren't supported and are refused with a clear message.

glTF units are meters with +Y up. `read_glb` returns world-space vertices (meters) and
triangle indices. `write_glb` exists for tests (synthetic scans) and writes the same subset.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

COMPONENT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
UNSUPPORTED = {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_mesh_quantization"}


class GlbError(ValueError):
    pass


def _chunks(data: bytes) -> tuple[dict, bytes]:
    if len(data) < 20:
        raise GlbError("file too short to be a .glb")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2:
        raise GlbError("not a glTF 2.0 binary (.glb) file")
    pos, js, binary = 12, None, b""
    while pos + 8 <= min(length, len(data)):
        clen, ctype = struct.unpack_from("<I4s", data, pos)
        body = data[pos + 8: pos + 8 + clen]
        if ctype == b"JSON":
            js = json.loads(body.decode("utf-8"))
        elif ctype == b"BIN\x00":
            binary = body
        pos += 8 + clen
    if js is None:
        raise GlbError("no JSON chunk")
    return js, binary


def _accessor(gl: dict, binary: bytes, index: int) -> np.ndarray:
    acc = gl["accessors"][index]
    if "sparse" in acc or "bufferView" not in acc:
        raise GlbError("sparse or empty accessors aren't supported")
    view = gl["bufferViews"][acc["bufferView"]]
    if view.get("buffer", 0) != 0:
        raise GlbError("only the .glb's own binary buffer is supported")
    dtype = np.dtype(COMPONENT[acc["componentType"]])
    width = WIDTH[acc["type"]]
    count = acc["count"]
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = view.get("byteStride") or dtype.itemsize * width
    if stride == dtype.itemsize * width:
        arr = np.frombuffer(binary, dtype=dtype, count=count * width, offset=start).reshape(count, width)
    else:   # interleaved
        rows = np.frombuffer(binary, dtype=np.uint8, count=stride * (count - 1) + dtype.itemsize * width, offset=start)
        arr = np.stack([np.frombuffer(rows[i * stride: i * stride + dtype.itemsize * width].tobytes(), dtype=dtype)
                        for i in range(count)])
    return arr


def _matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=float).reshape(4, 4).T     # glTF stores column-major
    m = np.eye(4)
    if "scale" in node:
        m = np.diag([*node["scale"], 1.0]) @ m
    if "rotation" in node:
        x, y, z, w = node["rotation"]
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        rm = np.eye(4)
        rm[:3, :3] = r
        m = rm @ m
    if "translation" in node:
        t = np.eye(4)
        t[:3, 3] = node["translation"]
        m = t @ m
    return m


def read_glb(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """World-space vertices (n, 3) in meters (+Y up) and triangles (m, 3) of every mesh in the scene."""
    gl, binary = _chunks(Path(path).read_bytes())
    bad = UNSUPPORTED & set(gl.get("extensionsRequired", []) + gl.get("extensionsUsed", []))
    if bad:
        raise GlbError(f"compressed meshes aren't supported ({', '.join(sorted(bad))}); export uncompressed GLB")
    scene = gl.get("scenes", [{}])[gl.get("scene", 0)] if gl.get("scenes") else {"nodes": list(range(len(gl.get("nodes", []))))}
    verts, faces, base = [], [], 0
    stack = [(n, np.eye(4)) for n in scene.get("nodes", [])]
    while stack:
        ni, parent = stack.pop()
        node = gl["nodes"][ni]
        world = parent @ _matrix(node)
        stack.extend((c, world) for c in node.get("children", []))
        if "mesh" not in node:
            continue
        for prim in gl["meshes"][node["mesh"]]["primitives"]:
            if prim.get("mode", 4) != 4:
                continue        # points and lines carry no surfaces
            pos = _accessor(gl, binary, prim["attributes"]["POSITION"]).astype(float)
            idx = (_accessor(gl, binary, prim["indices"]).reshape(-1).astype(np.int64) if "indices" in prim
                   else np.arange(len(pos), dtype=np.int64))
            pos = (np.c_[pos, np.ones(len(pos))] @ world.T)[:, :3]
            verts.append(pos)
            faces.append(idx.reshape(-1, 3) + base)
            base += len(pos)
    if not verts:
        raise GlbError("no triangle meshes in the scene")
    return np.vstack(verts), np.vstack(faces)


def write_glb(path: str | Path, vertices: np.ndarray, faces: np.ndarray) -> None:
    """Write one triangle mesh (meters, +Y up) as a .glb. For tests and synthetic scans."""
    v = np.asarray(vertices, dtype=np.float32)
    f = np.asarray(faces, dtype=np.uint32).reshape(-1)
    vb, fb = v.tobytes(), f.tobytes()
    pad = (4 - len(fb) % 4) % 4
    binary = fb + b"\x00" * pad + vb
    gl = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 1}, "indices": 0, "mode": 4}]}],
          "buffers": [{"byteLength": len(binary)}],
          "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(fb)},
                          {"buffer": 0, "byteOffset": len(fb) + pad, "byteLength": len(vb)}],
          "accessors": [{"bufferView": 0, "componentType": 5125, "count": int(f.size), "type": "SCALAR"},
                        {"bufferView": 1, "componentType": 5126, "count": int(len(v)), "type": "VEC3",
                         "min": v.min(axis=0).tolist(), "max": v.max(axis=0).tolist()}]}
    js = json.dumps(gl).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    binary += b"\x00" * ((4 - len(binary) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(binary)
    Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(js), b"JSON") + js
                           + struct.pack("<I4s", len(binary), b"BIN\x00") + binary)
