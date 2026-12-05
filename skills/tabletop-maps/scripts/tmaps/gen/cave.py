"""Cave: cellular automata (45% walls, 5 smoothing steps, 4/5 rule; hex uses 4 of 6), one connected region."""
from __future__ import annotations

import random
import re

import numpy as np

from ..grid import Grid

# The subject, mood and place are searched. "water" counts anywhere in a word (underwater, saltwater, waterfall) but
# not in watercolour. The rest count at the start of a word with any ending ("flooded", "marshes", "riverbed"), less
# the common look-alikes (floodlit, marshal, marshmallow, damper, wether); "sea", "stream", "brook" and "pond" take
# only their own endings ("seaside", "seaport", "seacliff"), so "season", "search", "streamer", "Brooklyn", "ponder" and "respond" are not water.
WATER_WORDS = re.compile(
    r"water(?!colou?r)"
    r"|\b(?:wet(?!her)|damp(?!er)|flood(?!li)|river|lake|marsh(?!al|mallow)|drip|(?:whirl)?pool|creek"
    r"|(?:mill)?stream(?:s|bed|side)?\b|brook(?:s|side)?\b"
    r"|(?:under)?sea(?:s|side|shore|bed|weed|front|ports?|cliffs?)?\b|(?:mill)?ponds?\b|pondside\b)", re.I)
FILL = 0.45
STEPS = 5
MIN_REGION = 10


def _table(grid: Grid, diagonal: bool):
    """(N, K) neighbour index table padded with -1, and the same as lists."""
    lists = []
    for r in range(grid.rows):
        for c in range(grid.cols):
            lists.append([nr * grid.cols + nc for nc, nr in grid.neighbours(c, r, diagonal=diagonal)])
    k = max(len(x) for x in lists) or 1
    tab = np.full((len(lists), k), -1, dtype=np.int64)
    for i, x in enumerate(lists):
        tab[i, :len(x)] = x
    return tab, lists


def _regions(open_: np.ndarray, nbrs):
    seen = np.zeros(len(open_), dtype=bool)
    out = []
    for s in range(len(open_)):
        if not open_[s] or seen[s]:
            continue
        seen[s] = True
        comp, stack = [], [s]
        while stack:
            i = stack.pop()
            comp.append(i)
            for j in nbrs[i]:
                if open_[j] and not seen[j]:
                    seen[j] = True
                    stack.append(j)
        out.append(comp)
    return out


def generate(grid: Grid, rng: random.Random, opts: dict) -> dict:
    cols, rows = grid.cols, grid.rows
    n_cells = cols * rows
    tab8, _ = _table(grid, diagonal=True)
    _, nbrs = _table(grid, diagonal=False)
    cell_c = np.arange(n_cells) % cols
    cell_r = np.arange(n_cells) // cols
    border = (cell_c == 0) | (cell_c == cols - 1) | (cell_r == 0) | (cell_r == rows - 1)

    wall = np.array([rng.random() < FILL for _ in range(n_cells)]) | border
    for _ in range(STEPS):
        padded = np.append(wall, True)  # index -1 (off the map) reads as wall
        n = padded[tab8].sum(axis=1)
        if grid.type == "square":
            wall = (n >= 5) | (wall & (n >= 4))
        else:
            wall = n >= 4
        wall |= border
    open_ = ~wall
    if not open_.any():  # tiny maps: keep one cell so there is something to walk on
        open_[(rows // 2) * cols + cols // 2] = True

    def centre_px(i):
        return grid.center(int(cell_c[i]), int(cell_r[i]))

    regions = sorted(_regions(open_, nbrs), key=lambda comp: (-len(comp), comp[0]))
    main = np.zeros(n_cells, dtype=bool)
    main[regions[0]] = True
    for comp in regions[1:]:
        if len(comp) < MIN_REGION:
            open_[comp] = False
            continue
        mi = np.flatnonzero(main)
        mpx = np.array([centre_px(i) for i in mi])
        best = None
        for i in comp:
            d = ((mpx - np.array(centre_px(i))) ** 2).sum(axis=1)
            k = int(d.argmin())
            if best is None or d[k] < best[0]:
                best = (float(d[k]), i, int(mi[k]))
        _, cur, target = best
        tx, ty = centre_px(target)
        path = []
        while not main[cur] and cur != target:  # greedy 1-cell tunnel toward the main region
            path.append(cur)
            cands = [nr * cols + nc for nc, nr in grid.neighbours(int(cell_c[cur]), int(cell_r[cur]))
                     if not border[nr * cols + nc]]
            if not cands:
                break
            cur = min(cands, key=lambda j: ((centre_px(j)[0] - tx) ** 2 + (centre_px(j)[1] - ty) ** 2, j))
        open_[path] = True
        main[comp] = True
        main[path] = True
    # anything still apart from the largest region becomes rock
    final = sorted(_regions(open_, nbrs), key=lambda comp: (-len(comp), comp[0]))
    for comp in final[1:]:
        open_[comp] = False

    mat = np.where(open_, 1, 0)  # 0 rock, 1 dirt, 2 water, 3 deep water
    pools = []
    if WATER_WORDS.search(opts.get("text", "")):
        pools = _pools(grid, rng, open_, border, nbrs, mat)

    chars = {0: "#", 1: ".", 2: "~", 3: "="}
    cells = ["".join(chars[int(mat[r * cols + c])] for c in range(cols)) for r in range(rows)]
    used = {int(v) for v in np.unique(mat)}
    legend = {"wall-mass": "#", "dirt": "."}
    if 2 in used:
        legend["water"] = "~"
    if 3 in used:
        legend["deep-water"] = "="
    lights = []
    for pool in pools:
        pts = [centre_px(i) for i in pool]
        lights.append({"x": round(sum(p[0] for p in pts) / len(pts), 2), "y": round(sum(p[1] for p in pts) / len(pts), 2),
                       "radius_px": 4 * grid.px, "color": "#8fd0ff", "intensity": 0.4})
    return {"legend": legend, "cells": cells, "doors": [], "lights": lights, "regions": []}


def _pools(grid, rng, open_, border, nbrs, mat):
    """1-3 pools of water, each with a deep core when it is 3+ cells across; reachability is never broken."""
    full_degree = 4 if grid.type == "square" else 6
    pools = []
    for _ in range(rng.randint(1, 3)):
        free = [i for i in range(len(open_)) if open_[i] and not border[i] and mat[i] == 1]
        if not free:
            break
        pool = {rng.choice(free)}
        target = rng.randint(4, 12)
        while len(pool) < target:
            frontier = sorted({j for i in pool for j in nbrs[i] if open_[j] and not border[j] and mat[j] == 1} - pool)
            if not frontier:
                break
            pool.add(rng.choice(frontier))
        for i in pool:
            mat[i] = 2
        pools.append(sorted(pool))
        walk = open_ & (mat != 3)
        for i in sorted(pool):
            if len(nbrs[i]) == full_degree and all(j in pool for j in nbrs[i]):
                mat[i], walk[i] = 3, False
                if len(_regions(walk, nbrs)) > 1:
                    mat[i], walk[i] = 2, True
    return pools
