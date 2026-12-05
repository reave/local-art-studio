"""Binary STL writer and reader. Units are whatever the caller passes (the tabletop exports use mm)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .gltf import atomic_write_bytes, require_finite

_TRI = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
assert _TRI.itemsize == 50


def write_stl(mesh, out) -> int:
    """Write ``mesh`` (positions + indices) as binary STL. Returns the triangle count."""
    pos = np.asarray(mesh.positions, dtype=np.float64)
    require_finite(pos, "STL mesh")
    f =np.asarray(mesh.indices, dtype=np.int64).reshape(-1, 3)
    p = pos[f]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, ln, out=np.zeros_like(n), where=ln > 0)
    rec = np.zeros(len(f), dtype=_TRI)
    rec["n"], rec["v"] = n, p
    header = b"tabletop-maps binary STL".ljust(80, b" ")
    atomic_write_bytes(out, header + np.uint32(len(f)).tobytes() + rec.tobytes())
    return len(f)


def read_stl(path):
    """Return (positions Kx3 float32, indices Mx3 uint32), with identical vertices merged exactly."""
    raw = Path(path).read_bytes()
    count = int(np.frombuffer(raw, dtype="<u4", count=1, offset=80)[0])
    if len(raw) != 84 + 50 * count:
        raise ValueError("not a binary STL (size does not match triangle count)")
    rec = np.frombuffer(raw, dtype=_TRI, count=count, offset=84)
    flat = rec["v"].reshape(-1, 3)
    uniq, inv = np.unique(flat, axis=0, return_inverse=True)
    return uniq.astype(np.float32), np.asarray(inv).reshape(-1, 3).astype(np.uint32)
