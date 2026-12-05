import numpy as np

from tmaps import meshcheck as MC
from tmaps.gltf import Mesh
from tmaps.stl import read_stl, write_stl


def cube(size=1.0, drop_face=False):
    v = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)], np.float32) * size
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    centre = np.full(3, size / 2)
    faces = []
    for q in quads:
        for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
            p = v[list(t)]
            n = np.cross(p[1] - p[0], p[2] - p[0])
            faces.append(t if n @ (p.mean(0) - centre) > 0 else (t[0], t[2], t[1]))
    faces = np.array(faces, np.uint32)
    if drop_face:
        faces = faces[2:]
    return Mesh(v, np.zeros_like(v), None, None, faces)


def with_faces(m, faces):
    return Mesh(m.positions, m.normals, None, None, np.asarray(faces, np.uint32))


def test_cube_round_trips(tmp_path):
    out = tmp_path / "cube.stl"
    assert write_stl(cube(25.4), out) == 12
    assert out.stat().st_size == 84 + 50 * 12
    pos, idx = read_stl(out)
    assert pos.shape == (8, 3) and idx.shape == (12, 3)
    assert sorted(map(tuple, pos.tolist())) == sorted(map(tuple, cube(25.4).positions.tolist()))
    assert MC.manifold(Mesh(pos, np.zeros_like(pos), None, None, idx)).ok


def test_stl_normals_point_outward(tmp_path):
    out = tmp_path / "c.stl"
    write_stl(cube(), out)
    rec = np.frombuffer(out.read_bytes(), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")], offset=84)
    assert np.all(np.einsum("ij,ij->i", rec["n"], rec["v"].mean(axis=1) - 0.5) > 0)


def test_closed_cube_is_manifold():
    r = MC.manifold(cube())
    assert r.ok and r.open_edges == 0 and r.nonmanifold_edges == 0 and r.degenerate_faces == 0


def test_cube_missing_a_face_has_four_open_edges():
    r = MC.manifold(cube(drop_face=True))
    assert not r.ok and r.open_edges == 4


def test_flipped_degenerate_and_nonmanifold_faces():
    m = cube()
    flipped = with_faces(m, np.vstack([m.indices[:-1], m.indices[-1][::-1]]))
    r = MC.manifold(flipped)
    assert r.inconsistent_edges > 0 and not r.ok
    assert MC.manifold(with_faces(m, np.vstack([m.indices, [[0, 0, 1]]]))).degenerate_faces == 1
    assert MC.manifold(with_faces(m, np.vstack([m.indices, [[0, 1, 4]]]))).nonmanifold_edges >= 1


def test_weld_merges_within_eps_only():
    pos = np.array([[0, 0, 0], [1e-6, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    m = Mesh(pos, np.zeros_like(pos), None, None, np.array([[0, 2, 3], [1, 2, 3]], np.uint32))
    w = MC.weld(m, 1e-3)
    assert len(w.positions) == 3 and (w.indices[0] == w.indices[1]).all()
    assert len(MC.weld(m, 1e-9).positions) == 4
