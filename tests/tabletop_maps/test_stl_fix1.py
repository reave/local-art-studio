import numpy as np

from tmaps import meshcheck as MC
from tmaps.gltf import Mesh
from tmaps.stl import write_stl
from .test_stl import cube


def test_mobius_strip_is_not_ok():
    n = 12
    pos, faces = [], []
    for t in np.linspace(0, 2 * np.pi, n, endpoint=False):
        for s in (-0.3, 0.3):
            r = 1 + s * np.cos(t / 2)
            pos.append([r * np.cos(t), r * np.sin(t), s * np.sin(t / 2)])
    for i in range(n):
        a, b, c, d = 2 * i, 2 * i + 1, 2 * ((i + 1) % n), 2 * ((i + 1) % n) + 1
        if i == n - 1:
            c, d = d, c
        faces += [(a, b, d), (a, d, c)]
    p = np.array(pos, np.float32)
    assert not MC.manifold(Mesh(p, np.zeros_like(p), None, None, np.array(faces, np.uint32))).ok


def test_stl_write_is_atomic(tmp_path):
    out = tmp_path / "a.stl"
    write_stl(cube(), out)
    write_stl(cube(2.0), out)
    assert [p.name for p in tmp_path.iterdir()] == ["a.stl"]
