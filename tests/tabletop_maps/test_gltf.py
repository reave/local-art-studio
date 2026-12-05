import io
import json
import shutil
import struct
import subprocess
import time

import numpy as np
import pytest
from PIL import Image

from tmaps import gltf as G
from tmaps import meshcheck as MC


def png_bytes(w, h):
    xs = np.linspace(0, 255, w, dtype=np.uint8)
    ys = np.linspace(0, 255, h, dtype=np.uint8)
    arr = np.zeros((h, w, 3), np.uint8)
    arr[..., 0] = xs[None, :]
    arr[..., 1] = ys[:, None]
    arr[..., 2] = 90
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def quad_mesh(material="floor"):
    pos = [(0, 0, 0), (2, 0, 0), (2, 0, 2), (0, 0, 2)]
    uv = [(0, 0), (1, 0), (1, 1), (0, 1)]
    return G.flat_shaded(pos, [(0, 2, 1), (0, 3, 2)], material=material, uvs=uv,
                         colors=np.array([[255, 0, 0, 255]] * 4, np.uint8))


def test_textured_quad_round_trips(tmp_path):
    mesh = quad_mesh()
    png = png_bytes(64, 32)
    out = tmp_path / "quad.glb"
    info = G.write_glb([G.Node("floor", mesh, translation=(1.0, 0.0, 2.0))],
                       {"floor": G.Material(base_color_png=png, double_sided=True)}, out)
    raw = out.read_bytes()
    assert len(raw) % 4 == 0 and info.bytes == len(raw)
    assert info.texture_px == 64 and info.texture_scale == 1.0
    back = G.read_glb(out)
    assert back["json"]["asset"]["version"] == "2.0"
    m = back["meshes"][0]
    assert np.array_equal(m["positions"], mesh.positions)
    assert np.array_equal(m["normals"], mesh.normals)
    assert np.array_equal(m["uvs"], mesh.uvs)
    assert np.array_equal(m["colors"], mesh.colors)
    assert np.array_equal(m["indices"], mesh.indices)
    assert back["images"][0] == png
    mat = back["json"]["materials"][m["material"]]
    assert mat["doubleSided"] is True
    assert "baseColorTexture" in mat["pbrMetallicRoughness"]
    assert back["nodes"][0]["translation"] == [1.0, 0.0, 2.0]
    assert np.allclose(np.abs(m["normals"]), [0, 1, 0])


def test_structure_alignment_and_minmax(tmp_path):
    mesh = quad_mesh()
    out = tmp_path / "q.glb"
    G.write_glb([G.Node("a", mesh)], {"floor": G.Material(base_color_png=png_bytes(7, 5))}, out)
    doc = G.read_glb(out)["json"]
    for v in doc["bufferViews"]:
        assert v["byteOffset"] % 4 == 0
    pos_acc = doc["accessors"][doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    assert pos_acc["min"] == [0.0, 0.0, 0.0] and pos_acc["max"] == [2.0, 0.0, 2.0]
    assert len(doc["buffers"]) == 1
    raw = out.read_bytes()
    jlen, jtype = struct.unpack_from("<II", raw, 12)
    assert jtype == 0x4E4F534A and jlen % 4 == 0
    json.loads(raw[20:20 + jlen])


def test_double_sided_follows_material(tmp_path):
    out = tmp_path / "d.glb"
    G.write_glb([G.Node("a", quad_mesh("w"))], {"w": G.Material(double_sided=False)}, out)
    assert G.read_glb(out)["json"]["materials"][0]["doubleSided"] is False


def test_oversize_texture_is_capped_and_scale_recorded(tmp_path):
    out = tmp_path / "big.glb"
    info = G.write_glb([G.Node("floor", quad_mesh())],
                       {"floor": G.Material(base_color_png=png_bytes(9000, 6000))}, out)
    assert info.texture_px == 8192
    assert info.texture_scale == pytest.approx(8192 / 9000)
    img = Image.open(io.BytesIO(G.read_glb(out)["images"][0]))
    assert img.size == (8192, round(6000 * 8192 / 9000))


def test_custom_cap(tmp_path):
    out = tmp_path / "c.glb"
    info = G.write_glb([G.Node("floor", quad_mesh())],
                       {"floor": G.Material(base_color_png=png_bytes(400, 200))}, out, max_texture_px=100)
    assert info.texture_px == 100 and info.texture_scale == 0.25
    assert Image.open(io.BytesIO(G.read_glb(out)["images"][0])).size == (100, 50)


def test_unknown_material_rejected(tmp_path):
    with pytest.raises(ValueError):
        G.write_glb([G.Node("a", quad_mesh("nope"))], {"floor": G.Material()}, tmp_path / "x.glb")


def test_meshes_without_optional_attributes(tmp_path):
    m = quad_mesh()
    m.uvs = None
    m.colors = None
    out = tmp_path / "n.glb"
    G.write_glb([G.Node("a", m)], {"floor": G.Material(factor=(0.5, 0.5, 0.5, 0.5))}, out)
    back = G.read_glb(out)
    assert back["meshes"][0]["uvs"] is None and back["meshes"][0]["colors"] is None
    assert back["json"]["materials"][0]["alphaMode"] == "BLEND"


def test_big_mesh_and_texture_fast(tmp_path):
    nx, ny = 300, 200                         # 60 x 40 cells, 5 x 5 quads per cell -> 120k triangles
    xs, ys = np.meshgrid(np.arange(nx + 1), np.arange(ny + 1))
    pos = np.stack([xs.ravel() * 0.3048, np.zeros(xs.size), ys.ravel() * 0.3048], axis=1)

    def vid(x, y):
        return y * (nx + 1) + x

    cx, cy = np.meshgrid(np.arange(nx), np.arange(ny))
    a, b = vid(cx, cy).ravel(), vid(cx + 1, cy).ravel()
    c, d = vid(cx + 1, cy + 1).ravel(), vid(cx, cy + 1).ravel()
    faces = np.concatenate([np.stack([a, c, b], 1), np.stack([a, d, c], 1)])
    uv = np.stack([xs.ravel() / nx, ys.ravel() / ny], axis=1)
    mesh = G.flat_shaded(pos, faces, material="floor", uvs=uv)
    assert len(mesh.indices) == 120000
    png = png_bytes(8400, 5600)
    out = tmp_path / "huge.glb"
    t0 = time.perf_counter()
    info = G.write_glb([G.Node("floor", mesh)], {"floor": G.Material(base_color_png=png)}, out)
    assert time.perf_counter() - t0 < 10
    assert info.texture_px == 8192 and info.texture_scale == pytest.approx(8192 / 8400)


def test_weld_before_manifold_on_separately_built_faces():
    v = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)], np.float32)
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    centre = np.array([0.5, 0.5, 0.5])
    fixed = []
    for q in quads:
        for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
            p = v[list(t)]
            n = np.cross(p[1] - p[0], p[2] - p[0])
            fixed.append(t if n @ (p.mean(0) - centre) > 0 else (t[0], t[2], t[1]))
    m = G.flat_shaded(v, fixed)
    assert len(m.positions) == 36
    assert not MC.manifold(m).ok
    welded = MC.weld(m, 1e-4)
    assert len(welded.positions) == 8
    assert MC.manifold(welded).ok


def test_weld_vectorised_speed():
    rng = np.random.default_rng(1)
    pos = rng.random((300000, 3), dtype=np.float32)
    m = G.Mesh(pos, pos.copy(), None, None, np.arange(300000, dtype=np.uint32).reshape(-1, 3))
    t0 = time.perf_counter()
    MC.weld(m, 1e-3)
    assert time.perf_counter() - t0 < 5


@pytest.mark.skipif(shutil.which("gltf-validator") is None, reason="gltf-validator not installed")
def test_gltf_validator_accepts_quad(tmp_path):
    out = tmp_path / "v.glb"
    G.write_glb([G.Node("floor", quad_mesh())], {"floor": G.Material(base_color_png=png_bytes(16, 16))}, out)
    r = subprocess.run(["gltf-validator", str(out), "-o"], capture_output=True, text=True)
    assert json.loads(r.stdout)["issues"]["numErrors"] == 0
