"""Outdoor: value-noise ground (grass, dirt, sand), optional river or lake, a path joining two map edges
(a wood-floor bridge where it crosses water), tree and rock props, and a cliff plateau when elevation is asked.

The path is returned as the region "Path": its cells in order, one step apart, first and last on different map
edges. Deep water is blocking (the walls module makes `terrain` walls around it); a bridge cell is walkable.
"""
from __future__ import annotations

import heapq
import random

import numpy as np

from .. import layout as _layout
from ..grid import Grid
from ..walls import dedupe, walls_between, walls_from_cells
from .cave import WATER_WORDS  # the same words as the cave (water, marsh, river, lake ...)

GRASS, DIRT, SAND, WATER, DEEP, WOOD = range(6)
CHARS = {GRASS: ".", DIRT: ":", SAND: ",", WATER: "~", DEEP: "=", WOOD: "+"}
MATS = {GRASS: "grass", DIRT: "dirt", SAND: "sand", WATER: "water", DEEP: "deep-water", WOOD: "wood-floor"}


def _noise(grid: Grid, rng: random.Random, xs: np.ndarray, ys: np.ndarray, scale: float) -> np.ndarray:
    """Value noise on a coarse lattice (``scale`` cells per lattice step), bilinear and smoothed, in [0, 1)."""
    step = scale * grid.px
    w, h = grid.size_px
    gw, gh = int(w / step) + 3, int(h / step) + 3
    lat = np.array([[rng.random() for _ in range(gw)] for _ in range(gh)])
    fx, fy = xs / step, ys / step
    x0, y0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = fx - x0, fy - y0
    tx, ty = tx * tx * (3 - 2 * tx), ty * ty * (3 - 2 * ty)
    top = lat[y0, x0] * (1 - tx) + lat[y0, x0 + 1] * tx
    bot = lat[y0 + 1, x0] * (1 - tx) + lat[y0 + 1, x0 + 1] * tx
    return top * (1 - ty) + bot * ty


def _step_toward(grid: Grid, cur, target):
    tx, ty = grid.center(*target)
    best, best_d = None, None
    for n in grid.neighbours(*cur):
        x, y = grid.center(*n)
        d = (x - tx) ** 2 + (y - ty) ** 2
        if best_d is None or d < best_d - 1e-9 or (abs(d - best_d) <= 1e-9 and n < best):
            best, best_d = n, d
    return best


def _route(grid: Grid, rng: random.Random, a, b) -> list:
    """A wandering chain of cells from a to b, each one a neighbour of the last, with no repeats."""
    pts = [a]
    for _ in range(rng.randint(1, 3)):
        t = rng.random()
        j = max(2, (grid.cols + grid.rows) // 8)
        c = round(a[0] + (b[0] - a[0]) * t) + rng.randint(-j, j)
        r = round(a[1] + (b[1] - a[1]) * t) + rng.randint(-j, j)
        pts.append((min(max(c, 0), grid.cols - 1), min(max(r, 0), grid.rows - 1)))
    pts = [a] + sorted(pts[1:], key=lambda p: ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2, p)) + [b]  # legs move forward
    chain = [a]
    for target in pts[1:]:
        cur = chain[-1]
        for _ in range(4 * (grid.cols + grid.rows) + 8):
            if cur == target:
                break
            cur = _step_toward(grid, cur, target)
            if cur in chain:  # loop erasure: cut back to the first visit
                chain = chain[:chain.index(cur) + 1]
            else:
                chain.append(cur)
    return chain


def _water_runs(path: list, mat: np.ndarray) -> int:
    """How many separate stretches of the path are on water (each becomes a bridge)."""
    wet = [bool(mat[r, c] in (WATER, DEEP)) for c, r in path]
    return sum(1 for i, w in enumerate(wet) if w and (i == 0 or not wet[i - 1]))


def _dry_route(grid: Grid, mat: np.ndarray, a, b) -> list:
    """The cheapest chain from a to b where a water cell costs 25 and any other cell 1, so the path crosses
    a river once, straight over, instead of wading along it. Ties break on the cell, so it is deterministic."""
    cost = lambda cell: 25 if mat[cell[1], cell[0]] in (WATER, DEEP) else 1  # noqa: E731
    best, prev, heap = {a: 0}, {}, [(0, a)]
    while heap:
        d, cur = heapq.heappop(heap)
        if cur == b:
            break
        if d > best[cur]:
            continue
        for n in grid.neighbours(*cur):
            nd = d + cost(n)
            if nd < best.get(n, float("inf")):
                best[n], prev[n] = nd, cur
                heapq.heappush(heap, (nd, n))
    chain = [b]
    while chain[-1] != a:
        chain.append(prev[chain[-1]])
    return chain[::-1]


def _edge_cell(grid: Grid, side: str, rng: random.Random):
    lo_c, hi_c = (1, grid.cols - 2) if grid.cols >= 3 else (0, grid.cols - 1)
    lo_r, hi_r = (1, grid.rows - 2) if grid.rows >= 3 else (0, grid.rows - 1)
    if side == "top":
        return rng.randint(lo_c, hi_c), 0
    if side == "bottom":
        return rng.randint(lo_c, hi_c), grid.rows - 1
    if side == "left":
        return 0, rng.randint(lo_r, hi_r)
    return grid.cols - 1, rng.randint(lo_r, hi_r)


def sides_of(grid: Grid, cell) -> set:
    c, r = cell
    return {s for s, hit in (("left", c == 0), ("right", c == grid.cols - 1), ("top", r == 0),
                             ("bottom", r == grid.rows - 1)) if hit}


def generate(grid: Grid, rng: random.Random, opts: dict) -> dict:
    cols, rows = grid.cols, grid.rows
    centres = np.array([[grid.center(c, r) for c in range(cols)] for r in range(rows)])
    xs, ys = centres[..., 0], centres[..., 1]
    a, b = _noise(grid, rng, xs, ys, 6.0), _noise(grid, rng, xs, ys, 3.0)
    mat = np.full((rows, cols), GRASS, dtype=np.int64)
    mat[(a > 0.78) | (b > 0.86)] = DIRT
    mat[a < 0.2] = SAND

    # water: a river or a noise-band lake, only when the brief talks about it
    if WATER_WORDS.search(opts.get("text", "")):
        if rng.random() < 0.5:
            _river(grid, rng, mat)
        else:
            _lake(grid, rng, xs, ys, mat)

    # path between two different edges; wood-floor bridge where it crosses water
    s1, s2 = rng.sample(["top", "bottom", "left", "right"], 2)
    start, end = _edge_cell(grid, s1, rng), _edge_cell(grid, s2, rng)
    path = _route(grid, rng, start, end)
    if _water_runs(path, mat):  # the wandering path can run along a river: cross by the shortest way over instead
        path = _dry_route(grid, mat, start, end)
    path_set = set(path)
    for c, r in path:
        mat[r, c] = WOOD if mat[r, c] in (WATER, DEEP) else DIRT

    heights = None
    skip: list = []
    if opts.get("elevation"):
        heights, skip = _plateau(grid, rng, mat, path)

    # props: trees and rocks, never on the path or on water
    free = [(c, r) for r in range(rows) for c in range(cols)
            if mat[r, c] in (GRASS, DIRT, SAND) and (c, r) not in path_set]
    n_tree = int(len(free) * rng.uniform(0.03, 0.12))
    trees = rng.sample(free, min(n_tree, len(free)))
    left = sorted(set(free) - set(trees))
    rocks = rng.sample(left, min(int(len(free) * rng.uniform(0.01, 0.04)), len(left)))
    props = []
    width, height = grid.size_px
    for kind, label, chosen, rotate in (("tree", "Tree", trees, False), ("rock", "Rock", rocks, True)):
        for i, cell in enumerate(sorted(chosen), start=1):
            cx, cy = grid.center(*cell)
            rot = round(rng.uniform(0, 360), 1) if rotate else 0
            x0, y0, x1, y1 = _layout._rotated_extent(cx - grid.px / 2, cy - grid.px / 2, grid.px, grid.px, rot)
            if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
                rot = 0
            props.append({"id": f"{kind}-{i}", "kind": kind, "label": label, "x": round(cx - grid.px / 2, 2),
                          "y": round(cy - grid.px / 2, 2), "w": grid.px, "h": grid.px, "rot_deg": rot, "asset": None})

    used = sorted({int(v) for v in np.unique(mat)})
    legend = {MATS[k]: CHARS[k] for k in used}
    cells = ["".join(CHARS[int(mat[r, c])] for c in range(cols)) for r in range(rows)]
    walls = walls_from_cells(grid, cells, legend, _layout.materials())
    if heights is not None:
        ids = np.where(heights[1] == 1, 2, 0)
        walls = dedupe(walls + walls_between(grid, ids, kind="terrain", border=False, skip=skip))
    out = {"legend": legend, "cells": cells, "walls": walls, "lights": [], "props": props,
           "regions": [{"name": "Path", "cells": [list(c) for c in path]}]}
    if heights is not None:
        out["heights"] = ["".join(str(int(v)) for v in row) for row in heights[0]]
    return out


def _river(grid: Grid, rng: random.Random, mat: np.ndarray) -> None:
    sa, sb = rng.choice((("left", "right"), ("right", "left"), ("top", "bottom"), ("bottom", "top")))
    line = _route(grid, rng, _edge_cell(grid, sa, rng), _edge_cell(grid, sb, rng))
    wide = rng.random() < 0.5  # 3 wide, or 2 wide (one side only)
    deep = set(line)
    shallow = set()
    for c, r in line:
        for n in grid.neighbours(c, r):
            if wide or (n[1], n[0]) > (r, c):
                shallow.add(n)
    for c, r in shallow - deep:
        mat[r, c] = WATER
    for c, r in sorted(deep):
        mat[r, c] = DEEP


def _lake(grid: Grid, rng: random.Random, xs, ys, mat: np.ndarray) -> None:
    n = _noise(grid, rng, xs, ys, 5.0)
    hi = float(np.quantile(n, rng.uniform(0.82, 0.9)))
    lake = n >= hi
    mat[lake] = WATER
    for r in range(grid.rows):
        for c in range(grid.cols):
            if lake[r, c] and all(lake[nr, nc] for nc, nr in grid.neighbours(c, r)) \
                    and len(grid.neighbours(c, r)) == (4 if grid.type == "square" else 6):
                mat[r, c] = DEEP


def _plateau(grid: Grid, rng: random.Random, mat: np.ndarray, path: list):
    """A raised plateau (height 2) centred on the path, with a ramp (height 1) wherever the path crosses its edge.

    Returns ((height rows, plateau flag rows), skipped cell pairs). The flag rows are 1 on the plateau,
    including the ramp cells, which lets the caller put cliff walls on every other plateau edge.
    """
    rows, cols = mat.shape
    wet = np.isin(mat, (WATER, DEEP, WOOD))
    near_wet = wet.copy()
    for r in range(rows):
        for c in range(cols):
            if wet[r, c]:
                for nc, nr in grid.neighbours(c, r):
                    near_wet[nr, nc] = True
    quarter = len(path) // 4
    mid = path[len(path) // 2 + rng.randint(-quarter, quarter)]
    mx, my = grid.center(*mid)
    w, h = grid.size_px
    rx, ry = w * rng.uniform(0.15, 0.25), h * rng.uniform(0.15, 0.25)
    flag = np.zeros((rows, cols), dtype=np.int64)
    for r in range(rows):
        for c in range(cols):
            x, y = grid.center(c, r)
            if ((x - mx) / rx) ** 2 + ((y - my) / ry) ** 2 <= 1 and not near_wet[r, c]:
                flag[r, c] = 1
    heights = np.where(flag == 1, 2, 0)
    skip = []
    for p, q in zip(path, path[1:]):
        fp, fq = flag[p[1], p[0]], flag[q[1], q[0]]
        if fp != fq:
            inside = p if fp else q
            heights[inside[1], inside[0]] = 1
            skip.append((p, q))
    return (heights, flag), skip
