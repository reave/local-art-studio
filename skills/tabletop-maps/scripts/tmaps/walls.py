"""Wall segments from a layout's cell grid, plus door/window placement and de-duplication.

A wall is the layout's own wall dict, ``{"a": [x, y], "b": [x, y], "kind": ..., "open": False}``,
in pixel space (see assets/layout.schema.md), so results drop straight into ``levels[i].walls``.

Cell classes used to decide where walls go:
  * solid    material with ``solid`` true (wall-mass, roof).
  * void     the ``void`` material: "outside the map". It behaves exactly like the map border:
             a walkable or blocking cell next to it gets a wall; void against void, solid or the
             border makes nothing.
  * blocking non-solid, non-void, with ``height <= BLOCKING_HEIGHT_FT`` (deep water today).
  * walkable every other non-solid, non-void material.

Edges, each emitted once, from the non-solid side:
  * non-solid, non-void cell against solid, void or the map border -> ``wall``
  * walkable cell against a blocking cell                      -> ``terrain``
Everything else (void vs void or solid, solid vs solid, blocking vs blocking, ...) makes nothing.
"""
from __future__ import annotations

import math
from typing import TypedDict

import numpy as np

from .grid import Grid

#: A non-solid material whose floor sits this far below the level floor (feet) blocks movement.
#: Deep water is -3; shallow water and lava are -1 and do not.
BLOCKING_HEIGHT_FT = -3

MIN_WALL_PX = 0.5   # same as layout._MIN_WALL: exports round to 2 decimals
_JOIN_TOL = 0.05    # px: gap/offset below which two segments count as touching / on one line

_SOLID, _VOID, _BLOCKING, _WALKABLE = 0, 1, 2, 3


class Wall(TypedDict):
    a: list
    b: list
    kind: str
    open: bool


def _wall(a, b, kind="wall", open_=False) -> Wall:
    return {"a": [round(float(a[0]), 2), round(float(a[1]), 2)],
            "b": [round(float(b[0]), 2), round(float(b[1]), 2)],
            "kind": kind, "open": open_}


def _class_mask(rows, legend: dict, materials: dict, cols: int) -> np.ndarray:
    """A (rows, cols) array of cell classes."""
    char_cls = {}
    for mid, ch in legend.items():
        m = materials[mid]
        if m.get("solid"):
            char_cls[ch] = _SOLID
        elif mid == "void":
            char_cls[ch] = _VOID
        elif m.get("height", 0) <= BLOCKING_HEIGHT_FT:
            char_cls[ch] = _BLOCKING
        else:
            char_cls[ch] = _WALKABLE
    if any(len(r) != cols for r in rows):
        raise ValueError(f"every cells row must be {cols} characters")
    flat = "".join(rows)
    unknown = sorted(set(flat) - set(char_cls))
    if unknown:
        raise ValueError(f"cells use characters missing from the legend: {unknown}")
    codes = np.frombuffer(flat.encode("utf-32-le"), dtype="<u4").reshape(len(rows), cols)
    lut_keys = np.array([ord(ch) for ch in char_cls], dtype="<u4")
    lut_vals = np.array(list(char_cls.values()), dtype=np.uint8)
    order = np.argsort(lut_keys)
    idx = np.searchsorted(lut_keys[order], codes)
    return lut_vals[order][idx]


def walls_from_cells(grid: Grid, rows: list, legend: dict, materials: dict) -> list[Wall]:
    """Merged wall segments for one level. ``legend`` is ``{material id: char}``."""
    if len(rows) != grid.rows:
        raise ValueError(f"cells must have {grid.rows} rows, got {len(rows)}")
    cls = _class_mask(rows, legend, materials, grid.cols)
    out: list[Wall] = []
    for r in range(grid.rows):
        for c in range(grid.cols):
            k = cls[r, c]
            if k == _SOLID or k == _VOID:
                continue
            for p, q, other in grid.edges(c, r):
                if other is None or cls[other[1], other[0]] in (_SOLID, _VOID):
                    out.append(_wall(p, q, "wall"))
                elif k == _WALKABLE and cls[other[1], other[0]] == _BLOCKING:
                    out.append(_wall(p, q, "terrain"))
    return _merge(dedupe(out))


def walls_between(grid: Grid, ids, kind: str = "wall", border: bool = True, skip=()) -> list[Wall]:
    """Thin merged walls on every cell edge between two different ids (a (rows, cols) int array).

    ``-1`` means outside: it behaves like the map border, so an edge between an id >= 0 and -1 is a wall
    (outside against outside is nothing). ``border`` also puts a wall where an id >= 0 meets the map border.
    ``skip`` is a collection of cell pairs ``((c, r), (c2, r2))`` whose shared edge gets no wall (a ramp).
    Each edge is emitted once, and collinear runs are merged exactly as `walls_from_cells` does.
    """
    ids = np.asarray(ids)
    if ids.shape != (grid.rows, grid.cols):
        raise ValueError(f"ids must be {grid.rows} rows of {grid.cols}, got shape {ids.shape}")
    skipped = {frozenset((tuple(a), tuple(b))) for a, b in skip}
    out: list[Wall] = []
    for r in range(grid.rows):
        for c in range(grid.cols):
            me = int(ids[r, c])
            if me < 0:
                continue
            for p, q, other in grid.edges(c, r):
                if other is None:
                    if border:
                        out.append(_wall(p, q, kind))
                    continue
                o = int(ids[other[1], other[0]])
                if o == me or (o >= 0 and (other[1], other[0]) < (r, c)):
                    continue
                if skipped and frozenset(((c, r), other)) in skipped:
                    continue
                out.append(_wall(p, q, kind))
    return _merge(dedupe(out))


def _merge(walls: list[Wall]) -> list[Wall]:
    """Join collinear segments of one kind that touch end to end (or overlap)."""
    groups: dict = {}
    for w in walls:
        (ax, ay), (bx, by) = w["a"], w["b"]
        if bx - ax < -0.005 or (abs(bx - ax) <= 0.005 and by < ay):
            ax, ay, bx, by = bx, by, ax, ay
        n = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / n, (by - ay) / n
        key = (w["kind"], w["open"], round(ux, 2) + 0.0, round(uy, 2) + 0.0)
        groups.setdefault(key, []).append(
            (-uy * ax + ux * ay, ux * ax + uy * ay, ux * bx + uy * by, (ax, ay), (bx, by)))
    merged: list[Wall] = []
    for (kind, open_, _, _), items in groups.items():
        items.sort(key=lambda t: t[0])
        lines, cur = [], [items[0]]
        for it in items[1:]:                      # cluster by perpendicular offset
            if it[0] - cur[-1][0] <= _JOIN_TOL:
                cur.append(it)
            else:
                lines.append(cur)
                cur = [it]
        lines.append(cur)
        for line in lines:
            line.sort(key=lambda t: t[1])
            start = line[0]
            end_t, end_pt = start[2], start[4]
            for it in line[1:]:
                if it[1] <= end_t + _JOIN_TOL:
                    if it[2] > end_t:
                        end_t, end_pt = it[2], it[4]
                else:
                    merged.append(_wall(start[3], end_pt, kind, open_))
                    start, end_t, end_pt = it, it[2], it[4]
            merged.append(_wall(start[3], end_pt, kind, open_))
    merged.sort(key=lambda w: (w["a"][1], w["a"][0], w["b"][1], w["b"][0]))
    return merged


def dedupe(walls: list[Wall]) -> list[Wall]:
    """Drop exact and reversed duplicates (after rounding to 2 decimals) and segments under 0.5 px.

    The first occurrence's kind and open flag win. Input order is kept.
    """
    seen, out = set(), []
    for w in walls:
        a = (round(float(w["a"][0]), 2), round(float(w["a"][1]), 2))
        b = (round(float(w["b"][0]), 2), round(float(w["b"][1]), 2))
        if math.hypot(b[0] - a[0], b[1] - a[1]) < MIN_WALL_PX:
            continue
        key = frozenset((a, b))
        if key in seen:
            continue
        seen.add(key)
        out.append(_wall(a, b, w.get("kind", "wall"), bool(w.get("open", False))))
    return out


_OPENING_KINDS = ("door", "window", "secret")


def _nearest(walls: list[Wall], x: float, y: float) -> tuple[int, float]:
    """(index, parameter t along the wall in px) of the nearest plain wall or terrain piece.

    Distance is to the segment. Existing openings are skipped so a new one never overwrites them.
    """
    best, best_d, best_t = -1, math.inf, 0.0
    for i, w in enumerate(walls):
        (ax, ay), (bx, by) = w["a"], w["b"]
        length = math.hypot(bx - ax, by - ay)
        if length == 0 or w["kind"] in _OPENING_KINDS:
            continue
        t = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / length
        tc = min(max(t, 0.0), length)
        d = math.hypot(ax + (bx - ax) * tc / length - x, ay + (by - ay) * tc / length - y)
        if d < best_d - 1e-9:
            best, best_d, best_t = i, d, t
    return best, best_t


def place_openings(walls: list[Wall], openings: list[dict]) -> list[Wall]:
    """Cut each opening ``{at: (x, y), kind, width_px}`` into the wall nearest ``at``.

    The opening is centred on the projection of ``at`` onto that wall and clamped inside it. The
    wall becomes wall + opening + wall (pieces under 0.5 px are dropped); a wall no longer than
    ``width_px`` becomes the opening entirely. ``kind`` is "door", "window" or "secret".
    """
    out = [dict(w, a=list(w["a"]), b=list(w["b"])) for w in walls]
    for op in openings:
        kind = op["kind"]
        if kind not in ("door", "window", "secret"):
            raise ValueError(f"opening kind must be door, window or secret, got {kind!r}")
        width = float(op["width_px"])
        if not width > 0:
            raise ValueError("opening width_px must be positive")
        i, t = _nearest(out, float(op["at"][0]), float(op["at"][1]))
        if i < 0:
            raise ValueError("no plain wall or terrain piece left to place an opening in")
        w = out[i]
        (ax, ay), (bx, by) = w["a"], w["b"]
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        if round(length, 2) <= round(width, 2):
            out[i:i + 1] = [_wall((ax, ay), (bx, by), kind, False)]
            continue
        t0 = min(max(t - width / 2, 0.0), length - width)
        t1 = t0 + width

        def pt(s):
            return ax + ux * s, ay + uy * s

        pieces = []
        if round(t0, 2) >= MIN_WALL_PX:
            pieces.append(_wall((ax, ay), pt(t0), w["kind"], w["open"]))
        pieces.append(_wall(pt(t0), pt(t1), kind, False))
        if round(length - t1, 2) >= MIN_WALL_PX:
            pieces.append(_wall(pt(t1), (bx, by), w["kind"], w["open"]))
        out[i:i + 1] = pieces
    return out
