import math
import time
from collections import Counter

import pytest

from tmaps import layout, walls as W
from tmaps.grid import Grid

MATS = layout.materials()
LEGEND = {"stone-floor": ".", "wall-mass": "#", "water": "~", "deep-water": "D", "void": "_", "lava": "L"}


def seg(w):
    return tuple(sorted((tuple(w["a"]), tuple(w["b"]))))


def length(w):
    return math.hypot(w["b"][0] - w["a"][0], w["b"][1] - w["a"][1])


def room(rows, px=100, type_="square"):
    return W.walls_from_cells(Grid(type_, px, len(rows[0]), len(rows)), rows, LEGEND, MATS)


def test_square_room_gives_four_exact_walls():
    rows = ["#####", "#...#", "#...#", "#...#", "#####"]
    ws = room(rows)
    assert {seg(w) for w in ws} == {
        ((100, 100), (400, 100)), ((100, 400), (400, 400)),
        ((100, 100), (100, 400)), ((400, 100), (400, 400))}
    assert len(ws) == 4
    assert all(w["kind"] == "wall" and w["open"] is False for w in ws)


def test_l_shaped_room_gives_six_walls():
    rows = ["#####", "#.###", "#.###", "#...#", "#####"]
    assert len(room(rows)) == 6


def test_map_border_walls_non_solid_but_not_void_or_solid():
    assert len(room(["..", ".."])) == 4
    assert room(["##", "##"]) == []
    assert room(["___", "___"]) == []
    assert room(["_#_", "###"]) == []
    # void is outside the map: floor next to it is walled like a border
    assert {seg(w) for w in room([".__"])} == {
        ((0, 0), (0, 100)), ((0, 0), (100, 0)), ((0, 100), (100, 100)), ((100, 0), (100, 100))}


def test_floor_room_surrounded_by_void_is_a_closed_loop():
    ws = room(["_____", "_..._", "_..._", "_____"])
    assert len(ws) == 4
    degree = Counter(tuple(p) for w in ws for p in (w["a"], w["b"]))
    assert set(degree.values()) == {2}


def test_terrain_only_for_blocking_materials():
    terr = [w for w in room(["..D", "..D"]) if w["kind"] == "terrain"]
    assert [seg(w) for w in terr] == [((200, 0), (200, 200))]
    assert not [w for w in room(["..~", "..~"]) if w["kind"] == "terrain"]
    assert not [w for w in room(["..L", "..L"]) if w["kind"] == "terrain"]


def test_blocking_cells_alone_only_get_border_walls():
    ws = room(["DD", "DD"])
    assert all(w["kind"] == "wall" for w in ws) and len(ws) == 4


@pytest.mark.parametrize("type_", ["hex-pointy", "hex-flat"])
def test_hex_room_boundary_is_a_closed_loop(type_):
    rows = ["#######", "#.....#", "#.....#", "#.....#", "#.....#", "#######"]
    ws = room(rows, px=64, type_=type_)
    assert len({seg(w) for w in ws}) == len(ws)
    degree = Counter(tuple(p) for w in ws for p in (w["a"], w["b"]))
    assert set(degree.values()) == {2}
    assert all(w["kind"] == "wall" for w in ws)


def test_merge_joins_collinear_segments_in_any_direction():
    a = W._merge([W._wall((0, 0), (10, 5)), W._wall((20, 10), (30, 15)), W._wall((20, 10), (10, 5))])
    assert [seg(w) for w in a] == [((0, 0), (30, 15))]


def test_merge_keeps_kinds_and_gaps_apart():
    ws = W._merge([W._wall((0, 0), (10, 0)), W._wall((10, 0), (20, 0), "door"), W._wall((30, 0), (40, 0))])
    assert len(ws) == 3


def test_place_openings_splits_wall_and_lengths_add_up():
    out = W.place_openings([W._wall((0, 0), (300, 0))], [{"at": (100, 7), "kind": "door", "width_px": 50}])
    assert [w["kind"] for w in out] == ["wall", "door", "wall"]
    assert out[1]["a"] == [75, 0] and out[1]["b"] == [125, 0]
    assert sum(length(w) for w in out) == pytest.approx(300)


def test_place_openings_clamps_drops_short_pieces_and_fills_short_walls():
    out = W.place_openings([W._wall((0, 0), (300, 0))], [{"at": (5, 0), "kind": "window", "width_px": 50}])
    assert [w["kind"] for w in out] == ["window", "wall"] and out[0]["a"] == [0, 0]
    out = W.place_openings([W._wall((0, 0), (30, 0))], [{"at": (10, 0), "kind": "secret", "width_px": 50}])
    assert [(w["kind"], w["a"], w["b"]) for w in out] == [("secret", [0, 0], [30, 0])]


def test_place_openings_picks_nearest_wall_and_works_on_diagonals():
    ws = [W._wall((0, 0), (100, 0)), W._wall((0, 200), (100, 300))]
    out = W.place_openings(ws, [{"at": (50, 240), "kind": "door", "width_px": 20}])
    assert out[0]["kind"] == "wall" and [w["kind"] for w in out[1:]] == ["wall", "door", "wall"]
    assert length(out[2]) == pytest.approx(20, abs=0.02)


def test_place_openings_errors():
    with pytest.raises(ValueError):
        W.place_openings([], [{"at": (0, 0), "kind": "door", "width_px": 10}])
    with pytest.raises(ValueError):
        W.place_openings([W._wall((0, 0), (9, 0))], [{"at": (0, 0), "kind": "gate", "width_px": 10}])


def test_dedupe_removes_duplicates_reversed_and_degenerate():
    ws = [W._wall((0, 0), (10, 0), "door"), W._wall((10, 0), (0, 0)), W._wall((0.001, 0), (10, 0.004)),
          W._wall((5, 5), (5.2, 5)), W._wall((5, 5), (5, 5)), W._wall((0, 0), (0, 10))]
    out = W.dedupe(ws)
    assert [(w["kind"], seg(w)) for w in out] == [("door", ((0, 0), (10, 0))), ("wall", ((0, 0), (0, 10)))]


def test_walls_have_the_layout_wall_shape():
    ws = room(["#####", "#...#", "#####"])
    assert all(set(w) == {"a", "b", "kind", "open"} for w in ws)


def test_huge_map_is_fast():
    rows = ["#" * 60] + ["#" + "." * 58 + "#" for _ in range(38)] + ["#" * 60]
    t = time.perf_counter()
    ws = W.walls_from_cells(Grid("square", 140, 60, 40), rows, LEGEND, MATS)
    assert time.perf_counter() - t < 1.0
    assert len(ws) == 4


def test_openings_never_overwrite_earlier_openings():
    base = [W._wall((0, 0), (300, 0))]
    op = {"at": (150, 0), "kind": "door", "width_px": 50}
    out = W.place_openings(base, [op, dict(op, kind="window")])
    kinds = [w["kind"] for w in out]
    assert kinds.count("door") == 1 and kinds.count("window") == 1
    assert [seg(w) for w in out if w["kind"] == "door"] == [((125, 0), (175, 0))]
    with pytest.raises(ValueError):
        W.place_openings([W._wall((0, 0), (30, 0))], [op, op])


def test_piece_lengths_are_compared_after_rounding():
    base = [W._wall((0, 0), (300, 0))]
    out = W.place_openings(base, [{"at": (0, 0), "kind": "door", "width_px": 299}])
    assert [w["kind"] for w in out] == ["door", "wall"]
    out = W.place_openings(base, [{"at": (0, 0), "kind": "door", "width_px": 299.504}])
    assert [w["kind"] for w in out] == ["door", "wall"]      # tail 0.496 rounds to 0.5
    out = W.place_openings(base, [{"at": (0, 0), "kind": "door", "width_px": 299.6}])
    assert [w["kind"] for w in out] == ["door"]


def test_a_full_test_layout_validates():
    rows = ["_____", "_###_", "_#.#_", "_###_", "_____"]
    ws = room(rows)
    data = {"version": 1, "name": "t", "grid": {"type": "square", "px": 100, "cols": 5, "rows": 5},
            "legend": LEGEND,
            "levels": [{"id": "l0", "name": "L0", "elevation_ft": 0, "cells": rows, "walls": ws}]}
    msgs = [m for m in layout.validate(layout.Layout(data)) if not m.startswith("warning: ")]
    assert msgs == []
