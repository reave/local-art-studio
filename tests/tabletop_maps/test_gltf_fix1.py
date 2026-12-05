"""Fix round 1 for Task 2: weld, inside-out meshes and writer hardening."""
import io

import numpy as np
import pytest
from PIL import Image

from tmaps import gltf as G
from tmaps import meshcheck as MC
from tmaps.stl import write_stl


def png_bytes(w, h):
    arr = np.zeros((h, w, 3), np.uint8)
    arr[..., 0] = np.linspace(0, 255, w, dtype=np.uint8)[None, :]
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def quad_mesh(material="floor"):
    return G.flat_shaded([(0, 0, 0), (2, 0, 0), (2, 0, 2), (0, 0, 2)], [(0, 2, 1), (0, 3, 2)], material=material,
                         uvs=[(0, 0), (1, 0), (1, 1), (0, 1)])


def mesh_of(pos, faces):
    p = np.asarray(pos, np.float32)
    return G.Mesh(p, np.zeros_like(p), None, None, np.asarray(faces, np.uint32))


def cube_mesh(reverse=False):
    v = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)], np.float32)
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    out = []
    for q in quads:
        for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
            p = v[list(t)]
            n = np.cross(p[1] - p[0], p[2] - p[0])
            t = t if n @ (p.mean(0) - 0.5) > 0 else (t[0], t[2], t[1])
            out.append(t[::-1] if reverse else t)
    return mesh_of(v, out)


def test_weld_boundary_straddle_merges():
    m = mesh_of([[0.00049, 0, 0], [0.00051, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 2, 3], [1, 2, 3]])
    w = MC.weld(m, 1e-3)
    assert len(w.positions) == 3 and (w.indices[0] == w.indices[1]).all()


@pytest.mark.parametrize("eps", [1e-4, 1e-3, 1e-2])
def test_weld_float32_noise_merges_every_duplicate(eps):
    rng = np.random.default_rng(7)
    base = rng.random((5000, 3)) * 10
    noise = (rng.random((5000, 3)) - 0.5) * eps * 0.4
    pos = np.vstack([base, base + noise]).astype(np.float32)
    f = np.arange(len(pos) // 3 * 3, dtype=np.uint32).reshape(-1, 3)
    assert len(MC.weld(mesh_of(pos, f), eps).positions) == 5000


def test_weld_keeps_first_occurrence_order():
    pos = [[5, 0, 0], [1, 0, 0], [5, 0, 1e-7], [0, 3, 0], [1, 0, 1e-7]]
    w = MC.weld(mesh_of(pos, [[0, 1, 3], [2, 4, 3]]), 1e-4)
    assert w.positions.tolist() == [[5, 0, 0], [1, 0, 0], [0, 3, 0]]
    assert w.indices.tolist() == [[0, 1, 2], [0, 1, 2]]


def test_inside_out_cube_is_rejected():
    assert MC.manifold(cube_mesh()).inverted_shells == 0
    r = MC.manifold(cube_mesh(reverse=True))
    assert r.inverted_shells == 1 and not r.ok and r.open_edges == 0


def test_inverted_only_counts_closed_shells():
    a, b = cube_mesh(), cube_mesh(reverse=True)
    r = MC.manifold(mesh_of(np.vstack([a.positions, b.positions + 5]), np.vstack([a.indices, b.indices + 8])))
    assert r.inverted_shells == 1 and not r.ok
    assert MC.manifold(mesh_of(b.positions, b.indices[2:])).inverted_shells == 0


def _joined(*meshes):
    pos, idx, n = [], [], 0
    for m in meshes:
        pos.append(m.positions)
        idx.append(m.indices + n)
        n += len(m.positions)
    return mesh_of(np.vstack(pos), np.vstack(idx))


def _scaled(m, k, at):
    return mesh_of(m.positions * k + np.asarray(at, np.float32), m.indices)


def test_a_hollow_cavity_is_not_an_inverted_shell():
    hollow = _joined(_scaled(cube_mesh(), 10, (0, 0, 0)), _scaled(cube_mesh(reverse=True), 4, (3, 3, 3)))
    r = MC.manifold(hollow)
    assert r.inverted_shells == 0 and r.ok
    apart = _joined(_scaled(cube_mesh(), 10, (0, 0, 0)), _scaled(cube_mesh(reverse=True), 4, (20, 3, 3)))
    assert MC.manifold(apart).inverted_shells == 1


def octahedron(r):
    v = np.array([[r, 0, 0], [-r, 0, 0], [0, r, 0], [0, -r, 0], [0, 0, r], [0, 0, -r]], np.float32)
    faces = []
    for sx, sy, sz in ((0, 2, 4), (0, 4, 3), (0, 3, 5), (0, 5, 2), (1, 4, 2), (1, 3, 4), (1, 5, 3), (1, 2, 5)):
        p = v[[sx, sy, sz]]
        faces.append((sx, sy, sz) if np.cross(p[1] - p[0], p[2] - p[0]) @ p.mean(0) > 0 else (sx, sz, sy))
    return mesh_of(v, faces)


def test_an_inverted_shell_inside_the_bbox_but_outside_the_volume_is_flagged():
    solid = octahedron(10)                                   # bbox is the cube +-10; the volume has no corners
    corner = _scaled(cube_mesh(reverse=True), 1, (7, 7, 7))  # inside the bbox, outside the octahedron
    assert MC.manifold(_joined(solid, corner)).inverted_shells == 1
    cavity = _scaled(cube_mesh(reverse=True), 1, (-0.5, -0.5, -0.5))
    r = MC.manifold(_joined(solid, cavity))
    assert r.inverted_shells == 0 and r.ok


def test_shells_touching_at_one_vertex_are_labelled_apart():
    good = cube_mesh()
    bad = _scaled(cube_mesh(reverse=True), 1, (1, 1, 1))     # shares only the corner (1, 1, 1)
    r = MC.manifold(_joined(good, bad))
    assert r.inverted_shells == 1 and not r.ok


def test_two_cubes_sharing_an_edge_nonmanifold():
    a = cube_mesh()
    m = mesh_of(np.vstack([a.positions, a.positions + [1, 1, 0]]), np.vstack([a.indices, a.indices + 8]))
    r = MC.manifold(MC.weld(m, 1e-6))
    assert r.nonmanifold_edges == 1 and not r.ok


def test_degenerate_threshold_is_scale_relative():
    for k in (1e-4, 1e5):
        m = cube_mesh()
        m.positions *= k
        assert MC.manifold(m).ok
    sliver = mesh_of([[0, 0, 0], [1, 0, 0], [2, 0, 0], [0, 1, 0]], [[0, 1, 2], [0, 1, 3]])
    assert MC.manifold(sliver).degenerate_faces == 1


def test_nan_inf_rejected(tmp_path):
    bad = mesh_of([[0, 0, 0], [np.nan, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    with pytest.raises(ValueError):
        MC.weld(bad, 1e-3)
    inf = mesh_of([[0, 0, 0], [np.inf, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    with pytest.raises(ValueError):
        G.write_glb([G.Node("a", inf)], {"default": G.Material()}, tmp_path / "x.glb")
    with pytest.raises(ValueError):
        write_stl(bad, tmp_path / "x.stl")
    assert not list(tmp_path.iterdir())


def test_empty_mesh_and_empty_scene_raise(tmp_path):
    empty = G.Mesh(np.zeros((0, 3), np.float32), np.zeros((0, 3), np.float32), None, None,
                   np.zeros((0, 3), np.uint32))
    with pytest.raises(ValueError, match="empty"):
        G.write_glb([G.Node("e", empty)], {"default": G.Material()}, tmp_path / "e.glb")
    with pytest.raises(ValueError, match="no nodes"):
        G.write_glb([], {"default": G.Material()}, tmp_path / "n.glb")
    with pytest.raises(ValueError):
        MC.manifold(empty)
    assert not list(tmp_path.iterdir())


def test_degenerate_triangle_gets_unit_fallback_normal():
    m = G.flat_shaded([[0, 0, 0], [1, 0, 0], [2, 0, 0], [0, 1, 0]], [[0, 1, 2], [0, 1, 3]])
    assert np.allclose(np.linalg.norm(m.normals, axis=1), 1.0)
    assert m.normals[:3].tolist() == [[0, 1, 0]] * 3


def test_sampler_clamps_and_is_referenced(tmp_path):
    out = tmp_path / "s.glb"
    G.write_glb([G.Node("a", quad_mesh())], {"floor": G.Material(base_color_png=png_bytes(8, 8))}, out)
    doc = G.read_glb(out)["json"]
    s = doc["samplers"][doc["textures"][0]["sampler"]]
    assert s["wrapS"] == 33071 and s["wrapT"] == 33071 and s["magFilter"] == 9729 and s["minFilter"] == 9729


def test_shared_mesh_written_once(tmp_path):
    m = quad_mesh()
    out, one = tmp_path / "sh.glb", tmp_path / "one.glb"
    G.write_glb([G.Node("a", m), G.Node("b", m, translation=(3, 0, 0))], {"floor": G.Material()}, out)
    G.write_glb([G.Node("a", m)], {"floor": G.Material()}, one)
    back = G.read_glb(out)
    assert len(back["json"]["meshes"]) == 1 and [n["mesh"] for n in back["nodes"]] == [0, 0]
    assert out.stat().st_size - one.stat().st_size < 200


def test_write_is_atomic_and_leaves_no_temp(tmp_path):
    out = tmp_path / "a.glb"
    out.write_bytes(b"old")
    with pytest.raises(ValueError):
        G.write_glb([G.Node("a", quad_mesh("nope"))], {"floor": G.Material()}, out)
    assert out.read_bytes() == b"old"
    G.write_glb([G.Node("a", quad_mesh())], {"floor": G.Material()}, out)
    assert [p.name for p in tmp_path.iterdir()] == ["a.glb"]


@pytest.mark.parametrize("mode", ["P", "L", "LA", "I;16"])
def test_odd_png_modes_become_rgb_before_resize(tmp_path, mode):
    base = np.tile(np.linspace(0, 255, 200).astype(np.uint8), (100, 1))
    if mode == "I;16":
        im = Image.fromarray(base.astype(np.uint16) * 257)
    elif mode == "LA":
        im = Image.merge("LA", [Image.fromarray(base), Image.fromarray(base)])
    elif mode == "P":
        im = Image.fromarray(base).convert("P")
    else:
        im = Image.fromarray(base)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    out = tmp_path / "m.glb"
    G.write_glb([G.Node("a", quad_mesh())], {"floor": G.Material(base_color_png=buf.getvalue())}, out,
                max_texture_px=100)
    res = Image.open(io.BytesIO(G.read_glb(out)["images"][0]))
    assert res.mode in ("RGB", "RGBA") and res.size == (100, 50)
    row = np.asarray(res.convert("RGB"))[25, :, 0].astype(int)
    assert row[-1] > row[0] + 150 and len(set(row.tolist())) > 20


def test_large_png_uses_local_pixel_cap_and_restores(tmp_path, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    G.write_glb([G.Node("a", quad_mesh())], {"floor": G.Material(base_color_png=png_bytes(300, 200))},
                tmp_path / "l.glb", max_texture_px=100)
    assert Image.MAX_IMAGE_PIXELS == 100


def test_big_mesh_geometry_is_intact(tmp_path):
    n = 200
    xs, ys = np.meshgrid(np.arange(n + 1), np.arange(n + 1))
    pos = np.stack([xs.ravel(), np.zeros(xs.size), ys.ravel()], 1).astype(np.float32)
    cx, cy = np.meshgrid(np.arange(n), np.arange(n))
    a, b = (cy * (n + 1) + cx).ravel(), (cy * (n + 1) + cx + 1).ravel()
    c, d = ((cy + 1) * (n + 1) + cx + 1).ravel(), ((cy + 1) * (n + 1) + cx).ravel()
    mesh = G.flat_shaded(pos, np.concatenate([np.stack([a, c, b], 1), np.stack([a, d, c], 1)]), uvs=pos[:, [0, 2]] / n)
    out = tmp_path / "g.glb"
    G.write_glb([G.Node("a", mesh)], {"default": G.Material()}, out)
    back = G.read_glb(out)["meshes"][0]
    assert np.array_equal(back["positions"], mesh.positions) and np.array_equal(back["indices"], mesh.indices)
    welded = MC.weld(mesh, 1e-4)
    assert len(welded.positions) == (n + 1) ** 2
    r = MC.manifold(welded)
    assert r.open_edges == 4 * n and r.nonmanifold_edges == 0 and r.inconsistent_edges == 0
