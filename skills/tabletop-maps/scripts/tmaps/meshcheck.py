"""Mesh checks for printability: weld near-duplicate vertices, then count open edges.

Only *edge*-manifoldness is checked: every edge must be shared by exactly two faces, once in each
direction. Two shells that merely touch at a single vertex (a vertex pinch) still pass.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .gltf import Mesh, require_finite


@dataclass
class ManifoldResult:
    ok: bool
    open_edges: int            # edges used by exactly one face
    nonmanifold_edges: int     # edges used by three or more faces
    degenerate_faces: int      # repeated vertex or (relative to the mesh size) zero area
    inconsistent_edges: int = 0  # shared edges whose two faces run the same direction (flipped winding)
    inverted_shells: int = 0     # closed shells with negative signed volume (inside-out)


def weld(mesh: Mesh, eps: float) -> Mesh:
    """Merge every pair of vertices closer than ``eps`` (a KD-tree neighbour search, so no pair is
    missed at a grid boundary). Chains of neighbours merge into one vertex. The first vertex of each
    group is kept with its attributes, and kept vertices stay in their original relative order.
    Faces are kept, including any that collapse."""
    if eps <= 0:
        raise ValueError("eps must be positive")
    pos = np.asarray(mesh.positions, dtype=np.float64)
    require_finite(pos, "weld input")
    n = len(pos)
    pairs = cKDTree(pos).query_pairs(eps, output_type="ndarray")
    if len(pairs):
        g = coo_matrix((np.ones(len(pairs), np.int8), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
        ncomp, label = connected_components(g, directed=False)
    else:
        ncomp, label = n, np.arange(n)
    first = np.full(ncomp, n, dtype=np.int64)
    np.minimum.at(first, label, np.arange(n))          # lowest original index of each group
    keep = np.sort(first)                              # kept vertices, original order
    rank = np.empty(n + 1, dtype=np.int64)
    rank[keep] = np.arange(ncomp)
    remap = rank[first[label]]

    def pick(a):
        return None if a is None else np.asarray(a)[keep]

    return replace(mesh, positions=pick(mesh.positions), normals=pick(mesh.normals),
                   uvs=pick(mesh.uvs), colors=pick(mesh.colors),
                   indices=remap[np.asarray(mesh.indices, dtype=np.int64)].astype(np.uint32).reshape(-1, 3))


def manifold(mesh: Mesh) -> ManifoldResult:
    """Every edge of a watertight mesh is shared by exactly two faces, once in each direction, and
    every closed shell has positive signed volume (negative means inside-out). Run :func:`weld`
    first when faces were built separately. Only edge-manifold is checked (see module docstring)."""
    f = np.asarray(mesh.indices, dtype=np.int64).reshape(-1, 3)
    pos = np.asarray(mesh.positions, dtype=np.float64)
    if len(f) == 0 or len(pos) == 0:
        raise ValueError("manifold: mesh has no faces")
    require_finite(pos, "manifold input")
    p = pos[f]
    area2 = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    scale = float(np.linalg.norm(pos.max(axis=0) - pos.min(axis=0)))
    repeated = (f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 0] == f[:, 2])
    degenerate = repeated | (area2 <= 1e-12 * scale * scale)
    good_idx = np.flatnonzero(~degenerate)
    good = f[good_idx]
    nv = len(pos) + 1
    d = np.concatenate([good[:, [0, 1]], good[:, [1, 2]], good[:, [2, 0]]])   # directed edges
    key_dir = d[:, 0] * nv + d[:, 1]
    key = np.minimum(d[:, 0], d[:, 1]) * nv + np.maximum(d[:, 0], d[:, 1])
    ukeys, inv, counts = np.unique(key, return_inverse=True, return_counts=True)
    _, dcounts = np.unique(key_dir, return_counts=True)
    open_e = int((counts == 1).sum())
    nonman = int((counts > 2).sum())
    inconsistent = int((dcounts == 2).sum()) if nonman == 0 else 0
    inverted = _inverted_shells(pos, good, np.asarray(inv).reshape(-1), counts)
    ndeg = int(degenerate.sum())
    return ManifoldResult(ok=open_e == 0 and nonman == 0 and ndeg == 0 and inconsistent == 0 and inverted == 0,
                          open_edges=open_e, nonmanifold_edges=nonman, degenerate_faces=ndeg,
                          inconsistent_edges=inconsistent, inverted_shells=inverted)


def _inverted_shells(pos, good, inv, counts) -> int:
    """Count shells that are closed (every edge shared by exactly two faces) and have a negative signed volume
    (sum of dot(p0, cross(p1, p2)) / 6), except a hollow cavity: a negative shell whose bounding box lies inside
    a positive closed shell's and whose centroid that shell encloses (an odd number of crossings of a ray from the
    centroid) is the inside surface of that solid, which is right. Shells are labelled by edge
    connectivity (faces that share an edge), so two shells that only touch at a vertex stay two."""
    m = len(good)
    if m == 0:
        return 0
    eid = inv.reshape(3, m)                                       # per face corner: the id of its undirected edge
    flat = eid.reshape(-1)
    face_of = np.tile(np.arange(m), 3)
    order = np.argsort(flat, kind="stable")
    se, sf = flat[order], face_of[order]
    same = se[1:] == se[:-1]
    g = coo_matrix((np.ones(int(same.sum()), np.int8), (sf[:-1][same], sf[1:][same])), shape=(m, m))
    nlab, label = connected_components(g, directed=False)
    bad_edge = (counts != 2)[inv].reshape(3, m).any(axis=0)       # per face: touches a non-shared edge
    open_shell = np.bincount(label, weights=bad_edge.astype(np.float64), minlength=nlab) > 0
    p = pos[good] - pos[good].mean(axis=(0, 1))                  # centred: keeps the sum well-conditioned
    vol = np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])) / 6.0
    total = np.bincount(label, weights=vol, minlength=nlab)
    extent = float(np.ptp(pos, axis=0).max()) or 1.0
    tol = 1e-9 * extent ** 3
    negative = np.flatnonzero((total < -tol) & ~open_shell)
    if negative.size == 0:
        return 0
    positive = np.flatnonzero((total > tol) & ~open_shell)

    def box(k):
        v = pos[good[label == k]].reshape(-1, pos.shape[1])
        return v.min(axis=0), v.max(axis=0)

    outer = [(k, *box(k)) for k in positive]
    eps = 1e-9 * extent
    inverted = 0
    for k in negative:
        lo, hi = box(k)
        centre = pos[good[label == k]].reshape(-1, pos.shape[1]).mean(axis=0)
        if not any((olo <= lo + eps).all() and (hi <= ohi + eps).all() and _encloses(pos[good[label == o]], centre)
                   for o, olo, ohi in outer):
            inverted += 1
    return inverted


def _encloses(tris, point) -> bool:
    """True when ``point`` is inside the closed shell ``tris`` (N, 3, 3): an odd number of its triangles are
    crossed by a ray from the point (Moller-Trumbore; the direction is slanted so it misses edges and corners)."""
    d = np.array([1.0, 0.0137, 0.0071])
    e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > 1e-12 * max(float(np.abs(a).max()), 1e-300)
    inv_a = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
    s = point - tris[:, 0]
    u = inv_a * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = inv_a * (q @ d)
    t = inv_a * np.einsum("ij,ij->i", e2, q)
    return int((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)).sum()) % 2 == 1

