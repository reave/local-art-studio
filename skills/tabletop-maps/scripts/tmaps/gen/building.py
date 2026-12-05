"""Building: a footprint (rectangle or L) split into rooms by recursive division, thin walls between rooms.

A room-id map covers the map (outside = -1). Every cell edge between two different ids is a wall, so walls
are thin lines on cell edges, not wall-mass cells. Doors go on single shared edges (one per pair of rooms
in a random spanning tree, plus a few loops), windows on outer edges. Several levels share one footprint
and one stairs spot (a 1x2 or 2x1 block that lies inside one room on every level).

The helpers below (`divide`, `shared_edges`, `door_openings`, `edge_key`) are also used by the district.
"""
from __future__ import annotations

import math
import random

import numpy as np

from .. import layout as _layout
from ..grid import Grid
from ..walls import place_openings, walls_between, walls_from_cells

LIGHT = {"color": "#ffd8a0", "intensity": 0.6}
MARGIN = 2                 # cells of grass around the footprint
MIN_FOOTPRINT = (5, 4)     # cols, rows
MIN_ROOM = 3
FLOOR_FT = 10


def min_map() -> tuple[int, int]:
    return MIN_FOOTPRINT[0] + 2 * MARGIN, MIN_FOOTPRINT[1] + 2 * MARGIN


def too_small(cols: int, rows: int) -> bool:
    mc, mr = min_map()
    return cols < mc or rows < mr


def edge_key(p, q) -> frozenset:
    return frozenset(((round(float(p[0]), 1), round(float(p[1]), 1)), (round(float(q[0]), 1), round(float(q[1]), 1))))


def divide(x: int, y: int, w: int, h: int, rng: random.Random, minr: int = MIN_ROOM, max_area: int = 36) -> list:
    """Recursive division of a block of cells into rooms (x, y, w, h), each at least ``minr`` on both sides."""
    rooms: list = []

    def rec(x, y, w, h):
        can_v, can_h = w >= 2 * minr, h >= 2 * minr
        if not (can_v or can_h) or (w * h <= max_area and rng.random() < 0.4):
            rooms.append((x, y, w, h))
            return
        vertical = can_v and (not can_h or w > h * 1.2 or (h <= w * 1.2 and rng.random() < 0.5))
        if vertical:
            cut = rng.randint(minr, w - minr)
            rec(x, y, cut, h)
            rec(x + cut, y, w - cut, h)
        else:
            cut = rng.randint(minr, h - minr)
            rec(x, y, w, cut)
            rec(x, y + cut, w, h - cut)

    rec(x, y, w, h)
    return rooms


def divide_to(x: int, y: int, w: int, h: int, rng: random.Random, count: int, minr: int = MIN_ROOM) -> list:
    """Rooms (x, y, w, h) from cutting the largest block that can still be cut (each part at least ``minr``
    on both sides) until there are ``count`` rooms or nothing can be cut."""
    blocks = [(x, y, w, h)]
    while len(blocks) < count:
        cand = [b for b in blocks if b[2] >= 2 * minr or b[3] >= 2 * minr]
        if not cand:
            break
        bx, by, bw, bh = big = max(cand, key=lambda b: b[2] * b[3])
        can_v, can_h = bw >= 2 * minr, bh >= 2 * minr
        i = blocks.index(big)
        if can_v and (not can_h or bw > bh * 1.2 or (bh <= bw * 1.2 and rng.random() < 0.5)):
            cut = rng.randint(minr, bw - minr)
            blocks[i:i + 1] = [(bx, by, cut, bh), (bx + cut, by, bw - cut, bh)]
        else:
            cut = rng.randint(minr, bh - minr)
            blocks[i:i + 1] = [(bx, by, bw, cut), (bx, by + cut, bw, bh - cut)]
    return blocks


def _connected(grid: Grid, cells: set) -> bool:
    if not cells:
        return True
    start = min(cells)
    seen, stack = {start}, [start]
    while stack:
        cur = stack.pop()
        for n in grid.neighbours(*cur):
            if n in cells and n not in seen:
                seen.add(n)
                stack.append(n)
    return len(seen) == len(cells)


def shared_edges(grid: Grid, ids: np.ndarray, cells) -> dict:
    """{(room a, room b): [(cell a, cell b, p, q), ...]} for every edge between two rooms, a < b."""
    pairs: dict = {}
    for c, r in sorted(cells):
        a = int(ids[r, c])
        for p, q, other in grid.edges(c, r):
            if other is None:
                continue
            b = int(ids[other[1], other[0]])
            if b >= 0 and b > a:
                pairs.setdefault((a, b), []).append(((c, r), other, p, q))
    return pairs


def _opening(p, q, kind) -> dict:
    return {"at": ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), "kind": kind, "width_px": math.hypot(q[0] - p[0], q[1] - p[1])}


def door_openings(grid: Grid, ids: np.ndarray, cells, rng: random.Random, extra: float = 0.25) -> list:
    """One door per pair of rooms in a random spanning tree (every room reachable), plus a few extra loops.

    Each door is exactly one shared cell edge. Returns ``[(opening, edge key), ...]``.
    """
    pairs = shared_edges(grid, ids, cells)
    rooms = sorted({int(ids[r, c]) for c, r in cells})
    if not rooms:
        return []
    keys = sorted(pairs)
    visited = {rooms[0]}
    chosen = []
    while len(visited) < len(rooms):
        cand = [k for k in keys if (k[0] in visited) != (k[1] in visited)]
        if not cand:
            break
        k = rng.choice(cand)
        visited.update(k)
        chosen.append(k)
    for k in keys:
        if k not in chosen and rng.random() < extra:
            chosen.append(k)
    out = []
    for k in sorted(chosen):
        _, _, p, q = rng.choice(pairs[k])
        out.append((_opening(p, q, "door"), edge_key(p, q)))
    return out


# ---- footprint and rooms --------------------------------------------------------------------

def _footprint(cols: int, rows: int, rng: random.Random, notch: bool = True):
    aw, ah = cols - 2 * MARGIN, rows - 2 * MARGIN
    w = rng.randint(max(MIN_FOOTPRINT[0], (aw * 2 + 2) // 3), aw)
    h = rng.randint(max(MIN_FOOTPRINT[1], (ah * 2 + 2) // 3), ah)
    x0 = MARGIN + rng.randint(0, aw - w)
    y0 = MARGIN + rng.randint(0, ah - h)
    cut = None
    if notch and w >= 8 and h >= 6 and rng.random() < 0.4:
        nw, nh = rng.randint(2, w - 4), rng.randint(2, h - 3)
        left, top = rng.random() < 0.5, rng.random() < 0.5
        cut = (x0 if left else x0 + w - nw, y0 if top else y0 + h - nh, nw, nh)
    return (x0, y0, w, h), cut


def _room_ids(grid: Grid, fp, cut, rng: random.Random, minr: int = MIN_ROOM, count: int | None = None) -> np.ndarray:
    x, y, w, h = fp
    ids = np.full((grid.rows, grid.cols), -1, dtype=np.int64)
    rooms = divide_to(x, y, w, h, rng, count, minr) if count else divide(x, y, w, h, rng, minr)
    for i, (rx, ry, rw, rh) in enumerate(rooms):
        ids[ry:ry + rh, rx:rx + rw] = i
    if cut:
        cx, cy, cw, ch = cut
        ids[cy:cy + ch, cx:cx + cw] = -1
    used = sorted(int(v) for v in np.unique(ids) if v >= 0)
    remap = {v: i for i, v in enumerate(used)}
    out = np.full_like(ids, -1)
    for v, i in remap.items():
        out[ids == v] = i
    return out


def _valid(grid: Grid, ids: np.ndarray) -> bool:
    cells = {(c, r) for r in range(grid.rows) for c in range(grid.cols) if ids[r, c] >= 0}
    if not _connected(grid, cells):
        return False
    for i in sorted({int(ids[r, c]) for c, r in cells}):
        if not _connected(grid, {(c, r) for c, r in cells if ids[r, c] == i}):
            return False
    return True


def _centre_cell(grid: Grid, cells) -> tuple:
    pts = [grid.center(*c) for c in cells]
    mx, my = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    return min(sorted(cells), key=lambda c: (grid.center(*c)[0] - mx) ** 2 + (grid.center(*c)[1] - my) ** 2)


def _stairs_candidates(footprint: set, ids_list: list) -> list:
    out = []
    for c, r in sorted(footprint):
        for n in ((c + 1, r), (c, r + 1)):
            if n in footprint and all(ids[r, c] == ids[n[1], n[0]] for ids in ids_list):
                out.append(((c, r), n))
    return out


def _window_openings(grid: Grid, ids: np.ndarray, footprint: set, blocked_cells: set, blocked_edges: set,
                     rng: random.Random) -> list:
    edges = []
    for c, r in sorted(footprint):
        for p, q, other in grid.edges(c, r):
            if other is None or ids[other[1], other[0]] < 0:
                edges.append(((c, r), p, q))
    if not edges:
        return []
    pts = [grid.center(*c) for c in footprint]
    mx, my = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    edges.sort(key=lambda e: (math.atan2((e[1][1] + e[2][1]) / 2 - my, (e[1][0] + e[2][0]) / 2 - mx), e[0]))
    out, i = [], rng.randint(0, 2)
    while i < len(edges):
        cell, p, q = edges[i]
        if cell in blocked_cells or edge_key(p, q) in blocked_edges:
            i += 1
            continue
        out.append(_opening(p, q, "window"))
        i += rng.randint(2, 4)
    return out


def _lights_regions(grid: Grid, ids: np.ndarray, footprint: set):
    lights, regions = [], []
    for i in sorted({int(ids[r, c]) for c, r in footprint}):
        cells = sorted((c, r) for c, r in footprint if ids[r, c] == i)
        cx, cy = grid.center(*_centre_cell(grid, cells))
        lights.append({"x": round(cx, 2), "y": round(cy, 2), "radius_px": 3 * grid.px, **LIGHT})
        regions.append({"name": f"Room {i + 1}", "cells": [[c, r] for c, r in cells]})
    return lights, regions


def generate(grid: Grid, rng: random.Random, opts: dict) -> dict:
    cols, rows = grid.cols, grid.rows
    if too_small(cols, rows):
        mc, mr = min_map()
        raise ValueError(f"map too small for a building: needs at least {mc}×{mr} cells")
    n_levels = max(1, int(opts.get("levels") or 1))
    fp, cut = _footprint(cols, rows, rng)
    want = opts.get("rooms")
    notes: list = []
    if want:  # a room count in the brief: no notch, and the whole free area when the footprint is too small
        cut = None
        x, y, w, h = fp
        if len(divide_to(x, y, w, h, random.Random(rng.random()), want)) < want:
            fp = (MARGIN, MARGIN, cols - 2 * MARGIN, rows - 2 * MARGIN)
    ids0 = _room_ids(grid, fp, cut, rng, count=want)
    if not _valid(grid, ids0):
        cut = None
        ids0 = _room_ids(grid, fp, cut, rng, count=want)
    if want and len({int(v) for v in np.unique(ids0) if v >= 0}) < want:
        got = len({int(v) for v in np.unique(ids0) if v >= 0})
        notes.append(f"got {got} rooms (the brief asked for {want}): a {cols}x{rows} map has no space for more")
    footprint = {(c, r) for r in range(rows) for c in range(cols) if ids0[r, c] >= 0}

    ids_list, stairs = [ids0], None
    if n_levels > 1:
        for _ in range(12):
            ids_list = [ids0] + [_room_ids(grid, fp, cut, rng, count=want) for _ in range(n_levels - 1)]
            cand = _stairs_candidates(footprint, ids_list)
            if cand:
                break
        else:
            ids_list = [ids0] * n_levels
            cand = _stairs_candidates(footprint, ids_list)
        if not cand:
            raise ValueError("cannot place stairs: the footprint has no room two cells wide")
        stairs = rng.choice(cand)
    stair_cells = set(stairs) if stairs else set()

    materials = _layout.materials()
    floor_ch, grass_ch, void_ch, roof_ch = ".", ",", "_", "^"
    levels = []
    for li, ids in enumerate(ids_list):
        outside_ch = grass_ch if li == 0 else void_ch
        cells = ["".join(floor_ch if ids[r, c] >= 0 else outside_ch for c in range(cols)) for r in range(rows)]
        walls = walls_between(grid, ids)
        openings, door_keys = [], set()
        for op, key in door_openings(grid, ids, footprint, rng):
            openings.append(op)
            door_keys.add(key)
        if li == 0:
            ext = []
            for c, r in sorted(footprint):
                for p, q, other in grid.edges(c, r):
                    if other is None or ids[other[1], other[0]] < 0:
                        ext.append((p, q))
            p, q = rng.choice(ext)
            openings.append(_opening(p, q, "door"))
            door_keys.add(edge_key(p, q))
        openings += _window_openings(grid, ids, footprint, stair_cells, door_keys, rng)
        walls = place_openings(walls, openings)
        lights, regions = _lights_regions(grid, ids, footprint)
        if stairs:
            regions.append({"name": "stairs", "cells": [list(c) for c in sorted(stairs)]})
        levels.append({
            "id": f"l{li}", "name": "Ground floor" if li == 0 else f"Floor {li + 1}", "elevation_ft": FLOOR_FT * li,
            "cells": cells, "walls": walls, "lights": lights, "regions": regions, "props": [],
        })
    legend = {"wood-floor": floor_ch, "grass": grass_ch}
    if n_levels > 1 or opts.get("roof"):
        legend["void"] = void_ch
    if opts.get("roof"):
        legend["roof"] = roof_ch
        cells = ["".join(roof_ch if ids0[r, c] >= 0 else void_ch for c in range(cols)) for r in range(rows)]
        levels.append({
            "id": "roof", "name": "Roof", "elevation_ft": FLOOR_FT * n_levels, "cells": cells,
            "walls": walls_from_cells(grid, cells, {"roof": roof_ch, "void": void_ch}, materials),
            "lights": [], "regions": [], "props": [],
        })
    return {"legend": legend, "levels": levels, "notes": notes}
