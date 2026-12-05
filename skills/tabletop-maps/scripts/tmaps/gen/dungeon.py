"""Dungeon: BSP rooms, corridors joining sibling rooms up the tree, doors where a corridor enters a room."""
from __future__ import annotations

import random

from ..grid import Grid

LIGHT = {"color": "#ffd8a0", "intensity": 0.6}


def _split(x, y, w, h, rng, minleaf, rooms):
    """Recursive BSP. A leaf is a room index; a node is (left, right)."""
    can_v, can_h = w >= 2 * minleaf, h >= 2 * minleaf
    if not (can_v or can_h):
        rooms.append(_room(x, y, w, h, rng))
        return len(rooms) - 1
    vertical = can_v and (not can_h or w > h * 1.25 or (h <= w * 1.25 and rng.random() < 0.5))
    if vertical:
        cut = rng.randint(minleaf, w - minleaf)
        return (_split(x, y, cut, h, rng, minleaf, rooms), _split(x + cut, y, w - cut, h, rng, minleaf, rooms))
    cut = rng.randint(minleaf, h - minleaf)
    return (_split(x, y, w, cut, rng, minleaf, rooms), _split(x, y + cut, w, h - cut, rng, minleaf, rooms))


def _split_to(x, y, w, h, rng, minleaf, rooms, count, gap=False):
    """BSP with a target: always cut the largest block that can still be cut, until there are ``count`` leaves or
    nothing can be cut. ``gap`` keeps the last row and column of every block empty so rooms never touch.
    Same cut rules as `_split`; a leaf is a room index, a node is (left, right)."""
    nodes = [[x, y, w, h, None]]  # [x, y, w, h, children or None]
    leaves = 1
    while leaves < count:
        cand = [n for n in nodes if n[4] is None and (n[2] >= 2 * minleaf or n[3] >= 2 * minleaf)]
        if not cand:
            break
        leaves += 1
        n = max(cand, key=lambda b: b[2] * b[3])  # first of equal areas
        nx, ny, nw, nh = n[:4]
        can_v, can_h = nw >= 2 * minleaf, nh >= 2 * minleaf
        if can_v and (not can_h or nw > nh * 1.25 or (nh <= nw * 1.25 and rng.random() < 0.5)):
            cut = rng.randint(minleaf, nw - minleaf)
            kids = [[nx, ny, cut, nh, None], [nx + cut, ny, nw - cut, nh, None]]
        else:
            cut = rng.randint(minleaf, nh - minleaf)
            kids = [[nx, ny, nw, cut, None], [nx, ny + cut, nw, nh - cut, None]]
        n[4] = kids
        nodes.extend(kids)

    def build(n):
        if n[4] is None:
            bx, by, bw, bh = n[:4]
            rooms.append(_room(bx, by, bw - 1, bh - 1, rng) if gap else _room(bx, by, bw, bh, rng))
            return len(rooms) - 1
        return (build(n[4][0]), build(n[4][1]))

    return build(nodes[0])


def _room(x, y, w, h, rng):
    m = 1 if w >= 5 and h >= 5 else 0
    ix, iy, iw, ih = x + m, y + m, w - 2 * m, h - 2 * m
    rw = rng.randint(min(iw, max(3, (iw + 1) // 2)), iw)
    rh = rng.randint(min(ih, max(3, (ih + 1) // 2)), ih)
    return (ix + rng.randint(0, iw - rw), iy + rng.randint(0, ih - rh), rw, rh)


def _leaves(node):
    return [node] if isinstance(node, int) else _leaves(node[0]) + _leaves(node[1])


def _interior(grid: Grid, c, r) -> bool:
    return 1 <= c <= grid.cols - 2 and 1 <= r <= grid.rows - 2


def _step_toward(grid: Grid, cur, target):
    tx, ty = grid.center(*target)
    best, best_d = None, None
    for n in grid.neighbours(*cur):
        x, y = grid.center(*n)
        d = (x - tx) ** 2 + (y - ty) ** 2
        if best_d is None or d < best_d - 1e-9:
            best, best_d = n, d
    return best


def _widen(grid: Grid, cell, vertical_run):
    """The one extra cell of a 2-wide corridor beside ``cell``, kept off the border ring when possible."""
    c, r = cell
    if grid.type == "square":
        opts = [(c + 1, r), (c - 1, r)] if vertical_run else [(c, r + 1), (c, r - 1)]
    elif grid.type == "hex-flat":
        opts = [(c, r + 1), (c, r - 1)]
    else:
        opts = [(c + 1, r), (c - 1, r)]
    for o in opts:
        if grid.contains_cell(*o) and _interior(grid, *o):
            return o
    return None


def _corridor_cells(grid: Grid, a, b, width, rng):
    cells = []

    def add(cell, vertical_run=False):
        cells.append(cell)
        if width > 1:
            w = _widen(grid, cell, vertical_run)
            if w:
                cells.append(w)

    if grid.type == "square":
        corner = (b[0], a[1]) if rng.random() < 0.5 else (a[0], b[1])  # L: horizontal first, or vertical first
        for (sx, sy), (ex, ey) in ((a, corner), (corner, b)):
            dx = (ex > sx) - (ex < sx)
            dy = (ey > sy) - (ey < sy)
            x, y = sx, sy
            while True:
                add((x, y), vertical_run=dx == 0 and dy != 0)
                if (x, y) == (ex, ey):
                    break
                x, y = x + dx, y + dy
    else:  # hex: walk along hex lines, a greedy step toward the target
        cur = a
        add(cur)
        while cur != b:
            cur = _step_toward(grid, cur, b)
            add(cur)
    return cells


def generate(grid: Grid, rng: random.Random, opts: dict) -> dict:
    cols, rows = grid.cols, grid.rows
    minleaf = 6 if opts.get("cover") else 7
    rooms: list = []
    want = opts.get("rooms")
    notes: list = []
    if want:  # a room count in the brief: cut the largest block until there are that many (blocks of 5+ cells,
        # or 4+ when 5 cannot reach the count: each room then leaves the last row and column of its block empty,
        # a 1-cell rock gap between neighbours, and keeps a 3x3 or larger interior)
        state = rng.getstate()
        tree = _split_to(0, 0, cols, rows, rng, 5, rooms, want)
        if len(rooms) < want:
            rng.setstate(state)
            rooms.clear()
            tree = _split_to(0, 0, cols, rows, rng, 4, rooms, want, gap=True)
        if len(rooms) < want:
            notes.append(f"got {len(rooms)} rooms (the brief asked for {want}): a {cols}x{rows} map has no space for more")
    else:
        tree = _split(0, 0, cols, rows, rng, minleaf, rooms)
    room_at: dict = {}
    for i, (x, y, w, h) in enumerate(rooms):
        for r in range(y, y + h):
            for c in range(x, x + w):
                room_at[(c, r)] = i
    floor = set(room_at)
    widths: list = []  # the width each corridor was carved at (also lets tests check the chokepoint rule)
    width = 1 if opts.get("chokepoints") else 2

    def centre(i):
        x, y, w, h = rooms[i]
        return (x + w // 2, y + h // 2)

    def connect(node):
        if isinstance(node, int):
            return
        connect(node[0])
        connect(node[1])
        a, b = rng.choice(_leaves(node[0])), rng.choice(_leaves(node[1]))
        cap = min(width, min(rooms[a][2:]), min(rooms[b][2:]))
        widths.append(cap)
        floor.update(_corridor_cells(grid, centre(a), centre(b), cap, rng))

    connect(tree)

    # Entry edges: a corridor-only cell next to a room cell. Neighbouring entries into one room are one
    # group (a double door), and each group is either doors or an open archway.
    entries = []
    for cell in sorted(floor - set(room_at)):
        for n in grid.neighbours(*cell):
            if n in room_at:
                entries.append((cell, n))
    parent = list(range(len(entries)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_cell: dict = {}
    for i, (cell, _) in enumerate(entries):
        by_cell.setdefault(cell, []).append(i)
    for i, (cell, n) in enumerate(entries):
        for nb in grid.neighbours(*cell):
            for j in by_cell.get(nb, ()):
                if room_at[entries[j][1]] == room_at[n]:
                    parent[find(i)] = find(j)
    groups: dict = {}
    for i in range(len(entries)):
        groups.setdefault(find(i), []).append(i)
    doors = []
    for root in sorted(groups, key=lambda g: min(groups[g])):
        if opts.get("chokepoints") or rng.random() < 0.5:
            for i in groups[root]:
                cell, n = entries[i]
                for p, q, other in grid.edges(*cell):
                    if other == n:
                        doors.append({"a": [p[0], p[1]], "b": [q[0], q[1]], "kind": "door", "open": False})

    cells = ["".join("." if (c, r) in floor else "#" for c in range(cols)) for r in range(rows)]
    radius = 3 * grid.px
    lights, regions = [], []
    for i, (x, y, w, h) in enumerate(rooms):
        cx, cy = grid.center(*centre(i))
        lights.append({"x": round(cx, 2), "y": round(cy, 2), "radius_px": radius, **LIGHT})
        regions.append({"name": f"Room {i + 1}", "cells": [[c, r] for r in range(y, y + h) for c in range(x, x + w)]})
    return {"legend": {"stone-floor": ".", "wall-mass": "#"}, "cells": cells, "doors": doors,
            "lights": lights, "regions": regions, "corridor_widths": widths, "notes": notes}
