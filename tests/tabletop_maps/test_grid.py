import math
from collections import Counter

import numpy as np
import pytest

from tmaps.grid import FOUNDRY_TYPE, Grid

HEX = ["hex-flat", "hex-pointy"]
SIZES = [(1, 1), (1, 5), (5, 1), (5, 4), (7, 7)]
ALL = ["square"] + HEX
K = 2 / math.sqrt(3)


def _key(p):
    return (round(p[0], 4), round(p[1], 4))


def _edge_key(a, b):
    return tuple(sorted([_key(a), _key(b)]))


# ---- square -----------------------------------------------------------
def test_square_size_centres_polygons_are_exact():
    g = Grid("square", 70, 6, 3)
    assert g.size_px == (420, 210)
    assert g.center(0, 0) == (35, 35)
    assert g.center(5, 2) == (5 * 70 + 35, 2 * 70 + 35)
    assert g.polygon(1, 2) == [(70, 140), (140, 140), (140, 210), (70, 210)]
    assert g.cell_at(0, 0) == (0, 0)
    assert g.cell_at(419.9, 209.9) == (5, 2)
    assert g.cell_at(140, 70) == (2, 1)


def test_square_neighbours_are_edge_adjacent():
    g = Grid("square", 10, 3, 3)
    assert sorted(g.neighbours(1, 1)) == [(0, 1), (1, 0), (1, 2), (2, 1)]
    assert sorted(g.neighbours(0, 0)) == [(0, 1), (1, 0)]
    border = [e for e in g.edges(0, 0) if e[2] is None]
    assert len(border) == 2


def test_diagonal_neighbours_on_square_only():
    g = Grid("square", 10, 3, 3)
    assert sorted(g.neighbours(1, 1, diagonal=True)) == sorted(
        (c, r) for c in range(3) for r in range(3) if (c, r) != (1, 1))
    assert sorted(g.neighbours(0, 0, diagonal=True)) == [(0, 1), (1, 0), (1, 1)]
    assert g.neighbours(1, 1, diagonal=False) == g.neighbours(1, 1)
    h = Grid("hex-pointy", 40, 4, 4)
    assert h.neighbours(1, 1, diagonal=True) == h.neighbours(1, 1)
    assert len(h.neighbours(1, 1)) == 6


def test_square_px_not_multiple_of_eight_is_exact():
    g = Grid("square", 37, 7, 3)
    assert g.size_px == (259, 111)
    assert g.center(6, 2) == (6 * 37 + 18.5, 2 * 37 + 18.5)


# ---- hex ----------------------------------------------------------------
@pytest.mark.parametrize("t", ALL)
@pytest.mark.parametrize("offset", ["odd", "even"])
@pytest.mark.parametrize("cols,rows", SIZES)
def test_centre_in_own_polygon_and_cell_at_round_trips(t, offset, cols, rows):
    g = Grid(t, 37, cols, rows, offset)
    for c, r in g.cells():
        cx, cy = g.center(c, r)
        poly = np.array(g.polygon(c, r))
        assert len(poly) == (4 if t == "square" else 6)
        # centre is inside: cross products of every edge all have the same sign
        d = np.roll(poly, -1, axis=0) - poly
        cr = d[:, 0] * (cy - poly[:, 1]) - d[:, 1] * (cx - poly[:, 0])
        assert (cr > 0).all() or (cr < 0).all()
        assert g.cell_at(cx, cy) == (c, r)
        # and so is a point well inside, towards a vertex
        vx, vy = poly[0]
        assert g.cell_at(cx + 0.8 * (vx - cx), cy + 0.8 * (vy - cy)) == (c, r)


@pytest.mark.parametrize("t", ALL)
@pytest.mark.parametrize("offset", ["odd", "even"])
@pytest.mark.parametrize("cols,rows", SIZES)
def test_neighbours_symmetric_and_edges_shared_by_exactly_two(t, offset, cols, rows):
    g = Grid(t, 37, cols, rows, offset)
    shared = Counter()
    for c, r in g.cells():
        for n in g.neighbours(c, r):
            assert g.contains_cell(*n)
            assert (c, r) in g.neighbours(*n)
        for a, b, n in g.edges(c, r):
            shared[_edge_key(a, b)] += 1
            if n is not None:
                # the neighbour reports the same edge back to us
                back = [_edge_key(a2, b2) for a2, b2, m in g.edges(*n) if m == (c, r)]
                assert _edge_key(a, b) in back
    for key, count in shared.items():
        assert count in (1, 2)
    internal = sum(1 for c, r in g.cells() for *_, n in g.edges(c, r) if n is not None)
    assert sum(1 for v in shared.values() if v == 2) * 2 == internal


def _inside_counts(g):
    """Per-pixel count of cells covering it, sampled at slightly off-centre points to dodge shared edges."""
    w, h = g.size_px
    yy, xx = np.mgrid[0:h, 0:w]
    px, py = xx + 0.5137, yy + 0.4871
    counts = np.zeros((h, w), dtype=np.int16)
    for c, r in g.cells():
        poly = np.array(g.polygon(c, r))
        x0, y0 = np.floor(poly.min(axis=0)).astype(int).clip(0)
        x1, y1 = np.ceil(poly.max(axis=0)).astype(int)
        x1, y1 = min(x1 + 1, w), min(y1 + 1, h)
        sx, sy = px[y0:y1, x0:x1], py[y0:y1, x0:x1]
        inside = np.ones(sx.shape, dtype=bool)
        area2 = np.sum(poly[:, 0] * np.roll(poly[:, 1], -1) - np.roll(poly[:, 0], -1) * poly[:, 1])
        sign = 1 if area2 > 0 else -1
        for k in range(len(poly)):
            a, b = poly[k], poly[(k + 1) % len(poly)]
            cross = (b[0] - a[0]) * (sy - a[1]) - (b[1] - a[1]) * (sx - a[0])
            inside &= cross * sign > 0
        counts[y0:y1, x0:x1] += inside
    return counts, px, py


def _hull(points):
    pts = sorted(set(map(tuple, points)))
    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out
    lower, upper = half(pts), half(reversed(pts))
    return np.array(lower[:-1] + upper[:-1])


@pytest.mark.parametrize("t", HEX)
@pytest.mark.parametrize("offset", ["odd", "even"])
@pytest.mark.parametrize("cols,rows", [(5, 4), (7, 7), (6, 5)])
def test_polygons_tile_without_gap_or_overlap(t, offset, cols, rows):
    g = Grid(t, 40, cols, rows, offset)
    counts, px, py = _inside_counts(g)
    assert counts.max() <= 1, "cells overlap"
    hull = _hull([g.center(c, r) for c, r in g.cells()])
    inside = np.ones(counts.shape, dtype=bool)
    if len(hull) >= 3:
        for k in range(len(hull)):
            a, b = hull[k], hull[(k + 1) % len(hull)]
            inside &= ((b[0] - a[0]) * (py - a[1]) - (b[1] - a[1]) * (px - a[0])) > 0
    if inside.sum() == 0:  # hull orientation flipped
        inside = np.ones(counts.shape, dtype=bool)
        for k in range(len(hull)):
            a, b = hull[k], hull[(k + 1) % len(hull)]
            inside &= ((b[0] - a[0]) * (py - a[1]) - (b[1] - a[1]) * (px - a[0])) < 0
    assert inside.sum() > 0
    assert (counts[inside] == 1).mean() >= 0.995


@pytest.mark.parametrize("t", HEX)
@pytest.mark.parametrize("offset", ["odd", "even"])
@pytest.mark.parametrize("cols,rows", SIZES + [(4, 3)])
def test_every_cell_inside_size_px_and_box_is_tight(t, offset, cols, rows):
    g = Grid(t, 37, cols, rows, offset)
    w, h = g.size_px
    xs = [p[0] for c, r in g.cells() for p in g.polygon(c, r)]
    ys = [p[1] for c, r in g.cells() for p in g.polygon(c, r)]
    assert min(xs) >= -1e-6 and min(ys) >= -1e-6
    assert max(xs) <= w + 1e-6 and max(ys) <= h + 1e-6
    assert w - max(xs) < 1 and h - max(ys) < 1  # rounded up, never more than a pixel of slack
    # nothing wasted at the left or top, except the half-hex notch that Foundry's "odd" lattice has
    # when the offset axis has a single column/row (only the shifted one exists)
    n_axis = cols if t == "hex-flat" else rows
    notch = 37 / 2 if (offset == "odd" and n_axis == 1) else 0.0
    ax_min = min(ys) if t == "hex-flat" else min(xs)
    other_min = min(xs) if t == "hex-flat" else min(ys)
    assert abs(ax_min - notch) < 1e-6 and other_min < 1e-6
    assert isinstance(w, int) and isinstance(h, int)


def test_hex_size_px_known_values():
    # pointy 5x4 px 100: width 5*100 + 50 (offset rows exist), height 0.75*115.47*3 + 115.47 = 375.29 -> 376
    assert Grid("hex-pointy", 100, 5, 4).size_px == (550, 376)
    # flat 5x4 px 100: width 0.75*115.47*4 + 115.47 = 461.88 -> 462, height 4*100 + 50
    assert Grid("hex-flat", 100, 5, 4).size_px == (462, 450)
    # one cell: "even" shifts nothing; "odd" shifts row/column 0 and so carries the half-hex notch
    assert Grid("hex-pointy", 100, 1, 1, "even").size_px == (100, 116)
    assert Grid("hex-flat", 100, 1, 1, "even").size_px == (116, 100)
    assert Grid("hex-pointy", 100, 1, 1).size_px == (150, 116)
    assert Grid("hex-flat", 100, 1, 1).size_px == (116, 150)
    # "even" shifts row/column 1, so a single row or column has nothing shifted and needs no half cell
    assert Grid("hex-pointy", 100, 3, 1, "even").size_px == (300, 116)
    assert Grid("hex-flat", 100, 1, 3, "even").size_px == (116, 300)
    assert Grid("hex-pointy", 100, 3, 2, "even").size_px == (350, 203)
    # "odd" shifts row/column 0, which always exists, so the half-hex notch is part of the image
    assert Grid("hex-pointy", 100, 3, 1, "odd").size_px == (350, 116)
    assert Grid("hex-flat", 100, 1, 3, "odd").size_px == (116, 350)
    # px that is not a multiple of 8: 3*37 + 18.5 -> 130, 37*2/sqrt(3) = 42.72 -> 43
    assert Grid("hex-pointy", 37, 3, 1, "odd").size_px == (130, 43)


def test_odd_and_even_offset_shift_different_rows_and_columns():
    for t in HEX:
        odd, even = Grid(t, 60, 4, 4, "odd"), Grid(t, 60, 4, 4, "even")
        # row/column 0 is the shifted one in 'odd' (Foundry's HEXODD*), row/column 1 in 'even'
        if t == "hex-pointy":
            assert odd.center(0, 0)[0] - odd.center(0, 1)[0] == pytest.approx(30)
            assert even.center(0, 1)[0] - even.center(0, 0)[0] == pytest.approx(30)
            assert odd.center(0, 2)[0] == pytest.approx(odd.center(0, 0)[0])
        else:
            assert odd.center(0, 0)[1] - odd.center(1, 0)[1] == pytest.approx(30)
            assert even.center(1, 0)[1] - even.center(0, 0)[1] == pytest.approx(30)
            assert odd.center(2, 0)[1] == pytest.approx(odd.center(0, 0)[1])


@pytest.mark.parametrize("t", ["square"] + HEX)
def test_cell_at_outside_map_is_none(t):
    g = Grid(t, 50, 5, 4)
    w, h = g.size_px
    assert g.cell_at(-1, 10) is None
    assert g.cell_at(10, -1) is None
    assert g.cell_at(w + 1, 10) is None
    assert g.cell_at(10, h + 1) is None
    assert g.cell_at(w + 500, h + 500) is None


def test_cell_at_in_empty_notch_is_none():
    # pointy, odd: row 0 is shifted right, row 1 is flush; the notch left of row 0 belongs to no cell
    g = Grid("hex-pointy", 100, 3, 3, "odd")
    assert g.cell_at(10, g.center(0, 0)[1]) is None
    assert g.cell_at(*g.center(0, 0)) == (0, 0)
    # and right of row 1 at the right edge
    w, _ = g.size_px
    assert g.cell_at(w - 5, g.center(0, 1)[1]) is None


@pytest.mark.parametrize("t", HEX)
def test_large_hex_grid_lookup_is_consistent(t):
    g = Grid(t, 140, 60, 40)
    w, h = g.size_px
    assert w * h < 200_000_000
    for c, r in [(0, 0), (59, 39), (59, 0), (0, 39), (30, 20)]:
        assert g.cell_at(*g.center(c, r)) == (c, r)


S3 = math.sqrt(3)


def _foundry_center(columns, even, s, i, j):
    """Port of Foundry v13.351 HexagonalGrid#getCenterPoint, offset branch (i = row, j = column)."""
    if columns:
        x = (2 / S3) * ((0.75 * j + 0.5) * s)
        y = (i + (0 if even == ((j + 1) % 2 == 0) else 0.5)) * s
    else:
        y = (2 / S3) * ((0.75 * i + 0.5) * s)
        x = (j + (0 if even == ((i + 1) % 2 == 0) else 0.5)) * s
    return x, y


def _foundry_scene_origin(columns, size, width, height, padding):
    """Port of v13.351 HexagonalGrid#calculateDimensions: top-left of the scene rectangle in canvas pixels."""
    size_x = (2 * size) / S3 if columns else size
    size_y = size if columns else (2 * size) / S3
    stride_x = 0.75 * size_x if columns else size_x
    stride_y = size_y if columns else 0.75 * size_y
    if not padding:
        return 0.0, 0.0
    x = math.ceil((padding * width) * (1 / stride_x)) * stride_x
    y = math.ceil((padding * height) * (1 / stride_y)) * stride_y
    cross_even = round(x / stride_x if columns else y / stride_y) % 2 == 0
    if not cross_even:
        if columns:
            y += size_y / 2
        else:
            x += size_x / 2
    return x, y


def _on_foundry_lattice(columns, even, s, x, y):
    """Is canvas point (x, y) the centre of some Foundry cell of this type?"""
    if columns:
        j = round((x / ((2 / S3) * s) - 0.5) / 0.75)
        i = round(y / s - (0 if even == ((j + 1) % 2 == 0) else 0.5))
    else:
        i = round((y / ((2 / S3) * s) - 0.5) / 0.75)
        j = round(x / s - (0 if even == ((i + 1) % 2 == 0) else 0.5))
    fx, fy = _foundry_center(columns, even, s, i, j)
    return abs(fx - x) < 1e-6 and abs(fy - y) < 1e-6


@pytest.mark.parametrize("t", HEX)
@pytest.mark.parametrize("offset", ["odd", "even"])
@pytest.mark.parametrize("px", [37, 83, 100])
@pytest.mark.parametrize("cols,rows", [(1, 1), (1, 4), (4, 1), (5, 4), (6, 5), (7, 7)])
@pytest.mark.parametrize("padding", [0, 0.25])
def test_centres_lie_exactly_on_foundrys_lattice(t, offset, px, cols, rows, padding):
    g = Grid(t, px, cols, rows, offset)
    columns = t == "hex-flat"
    assert g.foundry_type == {("hex-pointy", "odd"): 2, ("hex-pointy", "even"): 3,
                              ("hex-flat", "odd"): 4, ("hex-flat", "even"): 5}[(t, offset)]
    w, h = g.size_px
    ox, oy = _foundry_scene_origin(columns, px, w, h, padding)
    for c, r in g.cells():
        x, y = g.center(c, r)
        assert _on_foundry_lattice(columns, offset == "even", px, ox + x, oy + y)
        # the other parity's lattice is half a cell away: guards against a swapped parity
        assert not _on_foundry_lattice(columns, offset != "even", px, ox + x, oy + y)


def test_foundry_type_numbers():
    assert FOUNDRY_TYPE[("hex-pointy", "odd")] == 2
    assert FOUNDRY_TYPE[("hex-pointy", "even")] == 3
    assert FOUNDRY_TYPE[("hex-flat", "odd")] == 4
    assert FOUNDRY_TYPE[("hex-flat", "even")] == 5
    assert FOUNDRY_TYPE[("square", "odd")] == 1
    assert Grid("square", 10, 2, 2).foundry_type == 1
    assert Grid("hex-flat", 10, 1, 1, "even").foundry_type == 5
    assert Grid("hex-pointy", 10, 1, 1, "odd").offset == "odd"  # never substituted silently


def test_bad_arguments_raise():
    for args in [("circle", 50, 3, 3), ("square", 0, 3, 3), ("square", 50, 0, 3), ("square", 50, 3, 0)]:
        with pytest.raises(ValueError):
            Grid(*args)
    with pytest.raises(ValueError):
        Grid("square", 50, 3, 3, offset="left")
    for args in [("square", True, 3, 3), ("square", 50.0, 3, 3), ("square", 50, 3.0, 3),
                 ("square", 50, 3, True), ("square", "50", 3, 3), ("hex-flat", 50, -1, 3)]:
        with pytest.raises(ValueError):
            Grid(*args)
