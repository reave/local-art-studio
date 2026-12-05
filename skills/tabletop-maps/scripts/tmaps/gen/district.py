"""District: a jittered street grid, plazas, lots between streets and one building footprint per lot.

Streets are `road`, one or two squares are `plaza`, lots are `grass` or `dirt`. A footprint sits at least one
cell inside its lot on every side except the front, which touches the street (so a door can face a road).
Without interiors a footprint is `void` (its outer walls come from `walls_from_cells`); with interiors it is
`wood-floor` split into rooms by the building generator. Every building has exactly one outside door, cut
exactly onto one edge between a footprint cell and a `road` cell.
"""
from __future__ import annotations

import random

import numpy as np

from .. import layout as _layout
from ..grid import Grid
from ..walls import place_openings, walls_between, walls_from_cells
from . import building

MIN_MAP = (10, 10)
GRASS, DIRT, ROAD, PLAZA, VOID, FLOOR = range(6)
CHARS = {GRASS: ",", DIRT: ":", ROAD: "=", PLAZA: "#", VOID: "_", FLOOR: "."}
MATS = {GRASS: "grass", DIRT: "dirt", ROAD: "road", PLAZA: "plaza", VOID: "void", FLOOR: "wood-floor"}


def _streets(length: int, rng: random.Random) -> list:
    """[(start, width)] of the streets along one axis, jittered."""
    out, x = [], rng.randint(3, 5)
    while True:
        w = rng.choice((2, 2, 3))
        xj = max(2, x + rng.randint(-1, 1))
        if xj + w > length - 3:
            break
        out.append((xj, w))
        x = xj + w + rng.randint(7, 10)
    return out or [(length // 2 - 1, 2)]


def _gaps(streets: list, length: int) -> list:
    """The (start, size) intervals between streets."""
    out, pos = [], 0
    for s, w in streets:
        if s > pos:
            out.append((pos, s - pos))
        pos = s + w
    if pos < length:
        out.append((pos, length - pos))
    return out


def _lots(x, y, w, h, rng, out):
    if max(w, h) >= 10 or (max(w, h) >= 8 and rng.random() < 0.4):
        if w >= h:
            cut = rng.randint(4, w - 4)
            _lots(x, y, cut, h, rng, out)
            _lots(x + cut, y, w - cut, h, rng, out)
        else:
            cut = rng.randint(4, h - 4)
            _lots(x, y, w, cut, rng, out)
            _lots(x, y + cut, w, h - cut, rng, out)
    else:
        out.append((x, y, w, h))


def generate(grid: Grid, rng: random.Random, opts: dict) -> dict:
    cols, rows = grid.cols, grid.rows
    if cols < MIN_MAP[0] or rows < MIN_MAP[1]:
        raise ValueError(f"map too small for a district: needs at least {MIN_MAP[0]}×{MIN_MAP[1]} cells")
    interiors = bool(opts.get("interiors"))
    mat = np.zeros((rows, cols), dtype=np.int64)
    vs, hs = _streets(cols, rng), _streets(rows, rng)
    road = np.zeros((rows, cols), dtype=bool)
    for x, w in vs:
        road[:, x:x + w] = True
    for y, w in hs:
        road[y:y + w, :] = True

    # lots between the streets
    lots = []
    for gx, gw in _gaps(vs, cols):
        for gy, gh in _gaps(hs, rows):
            _lots(gx, gy, gw, gh, rng, lots)
    for x, y, w, h in lots:
        mat[y:y + h, x:x + w] = GRASS if rng.random() < 0.7 else DIRT
    mat[road] = ROAD

    # one or two plazas, centred on a crossing (or a street when there is only one axis of streets)
    crossings = [(x + w // 2, y + hw // 2) for x, w in vs for y, hw in hs]
    centres = crossings or [(x + w // 2, rng.randint(2, rows - 3)) for x, w in vs]
    for cx, cy in rng.sample(centres, min(len(centres), rng.randint(1, 2))):
        s = rng.choice((4, 5))
        x0, y0 = min(max(cx - s // 2, 0), cols - s), min(max(cy - s // 2, 0), rows - s)
        mat[y0:y0 + s, x0:x0 + s] = PLAZA

    ids = np.full((rows, cols), -1, dtype=np.int64)
    openings, buildings, next_room = [], [], 0
    for x, y, w, h in lots:
        sides = {"top": y > 0 and road[y - 1, x:x + w].any(), "bottom": y + h < rows and road[y + h, x:x + w].any(),
                 "left": x > 0 and road[y:y + h, x - 1].any(), "right": x + w < cols and road[y:y + h, x + w].any()}
        faces = [s for s in ("top", "bottom", "left", "right") if sides[s]]
        if not faces or rng.random() < 0.12:
            continue
        front = rng.choice(faces)
        lo = (4, 3) if interiors else (3, 3)
        # along the front the footprint is inset by 1 each side; across it, 0 at the front and 1 at the back
        along = w - 2 if front in ("top", "bottom") else h - 2
        depth = (h if front in ("top", "bottom") else w) - 1
        if along < lo[0] or depth < lo[1]:
            continue
        fa = rng.randint(max(lo[0], (along * 2 + 2) // 3), along)
        fd = rng.randint(max(lo[1], (depth * 2 + 2) // 3), depth)
        if front in ("top", "bottom"):
            fx, fw = x + 1 + rng.randint(0, along - fa), fa
            fh = fd
            fy = y if front == "top" else y + h - fh
        else:
            fy, fh = y + 1 + rng.randint(0, along - fa), fa
            fw = fd
            fx = x if front == "left" else x + w - fw
        block = mat[fy:fy + fh, fx:fx + fw]
        if not np.isin(block, (GRASS, DIRT)).all():
            continue
        cells = {(c, r) for r in range(fy, fy + fh) for c in range(fx, fx + fw)}
        doors = sorted((cell, n, p, q) for cell in cells for p, q, n in grid.edges(*cell)
                       if n is not None and mat[n[1], n[0]] == ROAD)
        if not doors:
            continue
        if interiors:
            rects = building.divide(fx, fy, fw, fh, rng, minr=2, max_area=24)
            for i, (rx, ry, rw, rh) in enumerate(rects):
                ids[ry:ry + rh, rx:rx + rw] = next_room + i
            local = ids.copy()
            local[(ids < next_room) | (ids >= next_room + len(rects))] = -1
            if not building._valid(grid, local):
                ids[fy:fy + fh, fx:fx + fw] = -1
                continue
            next_room += len(rects)
            keys = set()
            for op, key in building.door_openings(grid, ids, cells, rng):
                openings.append(op)
                keys.add(key)
            mat[fy:fy + fh, fx:fx + fw] = FLOOR
        else:
            mat[fy:fy + fh, fx:fx + fw] = VOID
        _, _, p, q = rng.choice(doors)
        openings.append(building._opening(p, q, "door"))
        buildings.append(sorted(cells))

    used = sorted({int(v) for v in np.unique(mat)})
    legend = {MATS[k]: CHARS[k] for k in used}
    cells_out = ["".join(CHARS[int(mat[r, c])] for c in range(cols)) for r in range(rows)]
    if interiors:
        walls = walls_between(grid, ids)
    else:
        walls = walls_from_cells(grid, cells_out, legend, _layout.materials())
    walls = place_openings(walls, openings)
    regions = [{"name": f"Building {i + 1}", "cells": [list(c) for c in cs]} for i, cs in enumerate(buildings)]
    return {"legend": legend, "cells": cells_out, "walls": walls, "lights": [], "regions": regions}
