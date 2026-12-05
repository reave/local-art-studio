import json
import math
import time

import numpy as np
import pytest

import tabletop
from tmaps import gen, layout, walls
from tmaps.gen import outdoor
from tmaps.grid import Grid

GRIDS = [("square", 70), ("hex-flat", 70), ("hex-pointy", 70)]
BLOCKING = ("wall", "window", "secret", "terrain")


def make_brief(gtype="square", px=70, cols=30, rows=20, **extra):
    b = {"subject": "test map", "grid": {"type": gtype, "px": px}, "size": {"cols": cols, "rows": rows},
         "levels": 1, "commercial": True}
    b.update(extra)
    return b


def gl(kind, seed=0, gtype="square", px=70, cols=30, rows=20, flags=None, **extra):
    return gen.generate(kind, make_brief(gtype, px, cols, rows, **extra), seed, **(flags or {}))


def errors(lay):
    return layout.errors_of(layout.validate(lay))


def cell_mats(lay, li=0):
    ch = lay.chars()
    return [[ch[c] for c in row] for row in lay.levels[li]["cells"]]


def mat_at(mats, cell):
    return mats[cell[1]][cell[0]]


def segs(level, kinds):
    return [(w["a"], w["b"]) for w in level["walls"] if w["kind"] in kinds]


def covered(points, level, kinds, tol=0.6):
    """Boolean array: is each point (x, y) within ``tol`` px of a wall segment of one of ``kinds``?"""
    ss = segs(level, kinds)
    if not ss or not len(points):
        return np.zeros(len(points), dtype=bool)
    p = np.asarray(points, dtype=float)[:, None, :]
    a = np.array([s[0] for s in ss], dtype=float)[None]
    b = np.array([s[1] for s in ss], dtype=float)[None]
    ab = b - a
    t = np.clip(((p - a) * ab).sum(-1) / (ab * ab).sum(-1), 0, 1)
    d = np.hypot(*(p - (a + ab * t[..., None])).transpose(2, 0, 1))
    return (d <= tol).any(axis=1)


def edge_mid(grid, cell, other):
    for p, q, o in grid.edges(*cell):
        if o == other:
            return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
    raise AssertionError("not neighbours")


def flood(lay, li, starts, passable):
    """Cells reachable on one level: cross an edge only when no wall/window blocks it, or a door covers it."""
    g, level = lay.grid, lay.levels[li]
    pairs = [(c, n) for c in g.cells() for n in g.neighbours(*c) if c < n and passable(c) and passable(n)]
    mids = [edge_mid(g, c, n) for c, n in pairs]
    block = covered(mids, level, BLOCKING)
    door = covered(mids, level, ("door",))
    adj: dict = {}
    for (c, n), b, d in zip(pairs, block, door):
        if d or not b:
            adj.setdefault(c, []).append(n)
            adj.setdefault(n, []).append(c)
    seen, stack = set(starts), list(starts)
    while stack:
        for n in adj.get(stack.pop(), ()):
            if n not in seen:
                seen.add(n)
                stack.append(n)
    return seen


def doors(lay, li=0):
    return [w for w in lay.levels[li]["walls"] if w["kind"] == "door"]


def door_cells(lay, w):
    """The two cells sharing a door's edge (or the one cell and None on the border)."""
    g = lay.grid
    mx, my = (w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2
    d = 0.3 * g.px
    near = {g.cell_at(mx + dx, my + dy) for dx in (-d, 0, d) for dy in (-d, 0, d)} - {None}
    out = []
    for c in sorted(near):
        for p, q, o in g.edges(*c):
            if abs((p[0] + q[0]) / 2 - mx) < 1 and abs((p[1] + q[1]) / 2 - my) < 1:
                out.append((c, o))
    assert out, "door is not on a cell edge"
    return out


# ---- walls_between -----------------------------------------------------------------------------

def test_walls_between_makes_thin_walls_on_changed_ids_only():
    g = Grid("square", 10, 4, 3)
    ids = np.array([[0, 0, 1, 1], [0, 0, 1, 1], [-1, -1, -1, -1]])
    ws = walls.walls_between(g, ids)
    pairs = {frozenset((tuple(w["a"]), tuple(w["b"]))) for w in ws}
    assert frozenset(((20, 0), (20, 20))) in pairs               # between the two rooms, merged to one run
    assert frozenset(((0, 20), (40, 20))) in pairs               # both rooms against outside, merged
    assert all(w["kind"] == "wall" and not w["open"] for w in ws)
    assert len(ws) == 5                                          # top, left, right, split, bottom
    assert not any(w["a"][1] > 20 or w["b"][1] > 20 for w in ws)  # nothing inside the outside rows


def test_walls_between_outside_against_outside_is_nothing_and_border_flag():
    g = Grid("square", 10, 3, 3)
    ids = np.full((3, 3), -1)
    assert walls.walls_between(g, ids) == []
    ids[1, 1] = 0
    assert len(walls.walls_between(g, ids)) == 4
    full = np.zeros((3, 3), dtype=int)
    assert len(walls.walls_between(g, full)) == 4                 # the border ring, merged
    assert walls.walls_between(g, full, border=False) == []


def test_walls_between_skip_and_kind():
    g = Grid("square", 10, 2, 1)
    ids = np.array([[0, 1]])
    assert len(walls.walls_between(g, ids, kind="terrain", border=False)) == 1
    assert walls.walls_between(g, ids, border=False, skip=[((0, 0), (1, 0))]) == []
    assert walls.walls_between(g, ids, kind="terrain", border=False)[0]["kind"] == "terrain"


@pytest.mark.parametrize("gtype", ["hex-flat", "hex-pointy"])
def test_walls_between_hex_edges_are_cell_edges(gtype):
    g = Grid(gtype, 70, 6, 5)
    ids = np.array([[(c + r) % 3 for c in range(6)] for r in range(5)])
    ws = walls.walls_between(g, ids)
    assert ws and all(math.hypot(w["b"][0] - w["a"][0], w["b"][1] - w["a"][1]) >= walls.MIN_WALL_PX for w in ws)


# ---- all three validate, per grid -----------------------------------------------------------------

@pytest.mark.parametrize("kind", ["outdoor", "building", "district"])
@pytest.mark.parametrize("gtype,px", GRIDS)
@pytest.mark.parametrize("seed", [0, 1, 7])
def test_validates_with_no_problems_or_warnings(kind, gtype, px, seed):
    lay = gl(kind, seed, gtype, px, mood="a river bank", encounter={"elevation": ["a hill"]}, levels=2)
    assert layout.validate(lay) == []
    assert lay.levels[0]["walls"]


# ---- building -------------------------------------------------------------------------------------

def _outside_door_cell(lay):
    found = []
    mats = cell_mats(lay)
    for w in doors(lay):
        for c, o in door_cells(lay, w):
            if mat_at(mats, c) == "wood-floor" and (o is None or mat_at(mats, o) != "wood-floor"):
                found.append(c)
    return found


def building_reach(lay):
    """Every floor cell on every level reachable from the outside door (doors pass, walls block, stairs join levels)."""
    start = _outside_door_cell(lay)
    assert len(start) == 1
    floors = []
    for li, lv in enumerate(lay.levels):
        if lv["id"] == "roof":
            continue
        mats = cell_mats(lay, li)
        floors.append({(c, r) for r in range(lay.grid.rows) for c in range(lay.grid.cols) if mats[r][c] == "wood-floor"})
    stairs = {li: {tuple(c) for rg in lay.levels[li]["regions"] if rg["name"] == "stairs" for c in rg["cells"]}
              for li in range(len(floors))}
    seen = [set() for _ in floors]
    seen[0] = flood(lay, 0, start, lambda c: c in floors[0])
    changed = True
    while changed:
        changed = False
        for li in range(len(floors) - 1):
            for a, b in ((li, li + 1), (li + 1, li)):
                starts = seen[a] & stairs[a]
                if starts:
                    new = flood(lay, b, starts | seen[b], lambda c, f=floors[b]: c in f)
                    if new != seen[b]:
                        seen[b], changed = new, True
    return floors, seen


@pytest.mark.parametrize("gtype,px", GRIDS)
@pytest.mark.parametrize("seed", range(5))
def test_building_every_room_reachable_from_the_outside_door(gtype, px, seed):
    lay = gl("building", seed, gtype, px, cols=34, rows=24, levels=3)
    floors, seen = building_reach(lay)
    assert len(floors) == 3
    for li in range(3):
        assert floors[li] and seen[li] == floors[li], (li, len(floors[li]), len(seen[li]))


def test_building_levels_names_elevation_and_shared_footprint():
    lay = gl("building", 4, levels=3)
    assert [lv["id"] for lv in lay.levels] == ["l0", "l1", "l2"]
    assert [lv["name"] for lv in lay.levels] == ["Ground floor", "Floor 2", "Floor 3"]
    assert [lv["elevation_ft"] for lv in lay.levels] == [0, 10, 20]
    fp = [{(c, r) for r, row in enumerate(cell_mats(lay, i)) for c, m in enumerate(row) if m == "wood-floor"}
          for i in range(3)]
    assert fp[0] == fp[1] == fp[2]
    assert gl("building", 4).levels[0]["name"] == "Ground floor" and len(gl("building", 4).levels) == 1


@pytest.mark.parametrize("gtype,px", GRIDS)
@pytest.mark.parametrize("seed", range(4))
def test_stairs_line_up_across_levels(gtype, px, seed):
    lay = gl("building", seed, gtype, px, levels=3)
    g = lay.grid
    cells = []
    for lv in lay.levels:
        named = [rg for rg in lv["regions"] if rg["name"] == "stairs"]
        assert len(named) == 1
        cells.append(sorted(tuple(c) for c in named[0]["cells"]))
    assert cells[0] == cells[1] == cells[2]
    a, b = cells[0]
    assert len(cells[0]) == 2 and b in g.neighbours(*a) and (b[0] - a[0], b[1] - a[1]) in ((1, 0), (0, 1))
    for i in range(3):
        mats = cell_mats(lay, i)
        assert all(mat_at(mats, c) == "wood-floor" for c in cells[0])
        # both stair cells lie in one room on every level
        room = [rg for rg in lay.levels[i]["regions"] if rg["name"] != "stairs"
                and all(list(c) in rg["cells"] for c in cells[0])]
        assert len(room) == 1


def test_single_level_building_has_no_stairs_and_no_roof():
    lay = gl("building", 2)
    assert len(lay.levels) == 1
    assert not [rg for rg in lay.levels[0]["regions"] if rg["name"] == "stairs"]
    assert "roof" not in lay.legend and "void" not in lay.legend


def test_building_walls_are_thin_and_materials():
    lay = gl("building", 3)
    assert set(lay.legend) == {"wood-floor", "grass"}
    lv = lay.levels[0]
    assert [w for w in lv["walls"] if w["kind"] == "wall"]
    g, mats = lay.grid, cell_mats(lay)
    floor = {(c, r) for r in range(g.rows) for c in range(g.cols) if mats[r][c] == "wood-floor"}
    # the footprint keeps at least 2 cells of grass to the map border
    assert min(c for c, r in floor) >= 2 and max(c for c, r in floor) <= g.cols - 3
    assert min(r for c, r in floor) >= 2 and max(r for c, r in floor) <= g.rows - 3
    # every wall between two floor cells separates two different rooms
    rooms = {tuple(c): i for i, rg in enumerate(lv["regions"]) for c in rg["cells"]}
    mids, pairs = [], []
    for c in sorted(floor):
        for n in g.neighbours(*c):
            if n in floor and c < n and rooms[c] == rooms[n]:
                mids.append(edge_mid(g, c, n))
    assert not covered(mids, lv, BLOCKING + ("door",)).any()


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_building_doors_one_per_room_pair_and_one_outside_door(gtype, px):
    for seed in range(4):
        lay = gl("building", seed, gtype, px, cols=34, rows=24)
        lv = lay.levels[0]
        room = {tuple(c): i for i, rg in enumerate(lv["regions"]) for c in rg["cells"]}
        seen, outside = {}, 0
        for w in doors(lay):
            sides = door_cells(lay, w)
            assert len(sides) == 2
            ids = tuple(sorted(room.get(c, -1) for c, _ in [sides[0]] + [sides[1]]))
            if -1 in ids:
                outside += 1
            else:
                seen[ids] = seen.get(ids, 0) + 1
        assert outside == 1
        assert seen and max(seen.values()) == 1
        assert not [m for m in layout.validate(lay) if "free-standing" in m]


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_windows_on_outer_walls_not_on_doors_or_stairs(gtype, px):
    for seed in range(4):
        lay = gl("building", seed, gtype, px, cols=34, rows=24, levels=2)
        for li, lv in enumerate(lay.levels):
            mats = cell_mats(lay, li)
            stairs = {tuple(c) for rg in lv["regions"] if rg["name"] == "stairs" for c in rg["cells"]}
            wins = [w for w in lv["walls"] if w["kind"] == "window"]
            assert wins
            door_mids = [((w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2) for w in doors(lay, li)]
            for w in wins:
                inside = [c for c, _ in door_cells(lay, w) if mat_at(mats, c) == "wood-floor"]
                assert len(inside) == 1, "a window sits on an outer edge"
                assert inside[0] not in stairs
                mx, my = (w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2
                assert all(math.hypot(mx - dx, my - dy) > 1 for dx, dy in door_mids)


def test_roof_level_is_optional_and_on_top():
    plain = gl("building", 1, levels=2)
    assert [lv["id"] for lv in plain.levels] == ["l0", "l1"]
    lay = gl("building", 1, levels=2, flags={"roof": True})
    roof = lay.levels[-1]
    assert (roof["id"], roof["name"], roof["elevation_ft"]) == ("roof", "Roof", 20)
    mats = cell_mats(lay, 2)
    floor = {(c, r) for r, row in enumerate(cell_mats(lay, 0)) for c, m in enumerate(row) if m == "wood-floor"}
    assert {(c, r) for r, row in enumerate(mats) for c, m in enumerate(row) if m == "roof"} == floor
    assert {m for row in mats for m in row} == {"roof", "void"}
    assert roof["walls"] == []
    assert layout.validate(lay) == []
    one = gl("building", 1, flags={"roof": True})
    assert [lv["id"] for lv in one.levels] == ["l0", "roof"] and one.levels[1]["elevation_ft"] == 10


def test_building_l_shapes_happen_and_stay_connected():
    saw_notch = False
    for seed in range(30):
        lay = gl("building", seed, cols=30, rows=22)
        mats = cell_mats(lay)
        floor = {(c, r) for r, row in enumerate(mats) for c, m in enumerate(row) if m == "wood-floor"}
        xs, ys = [c for c, r in floor], [r for c, r in floor]
        if len(floor) < (max(xs) - min(xs) + 1) * (max(ys) - min(ys) + 1):
            saw_notch = True
        floors, seen = building_reach(lay)
        assert seen[0] == floors[0]
    assert saw_notch


# ---- district -------------------------------------------------------------------------------------

def road_cells(lay):
    mats = cell_mats(lay)
    return {(c, r) for r, row in enumerate(mats) for c, m in enumerate(row) if m == "road"}


@pytest.mark.parametrize("gtype,px", GRIDS)
@pytest.mark.parametrize("interiors", [False, True])
def test_district_roads_connected_and_every_door_touches_road(gtype, px, interiors):
    total = 0
    for seed in range(4):
        lay = gl("district", seed, gtype, px, cols=36, rows=26, flags={"interiors": interiors})
        g = lay.grid
        mats = cell_mats(lay)
        flat = {(c, r) for r, row in enumerate(mats) for c, m in enumerate(row) if m in ("road", "plaza")}
        road = road_cells(lay)
        assert road
        start = min(flat)
        seen, stack = {start}, [start]
        while stack:
            for n in g.neighbours(*stack.pop()):
                if n in flat and n not in seen:
                    seen.add(n)
                    stack.append(n)
        assert seen == flat
        outside = []
        for w in doors(lay):
            sides = door_cells(lay, w)
            assert len(sides) == 2
            kinds = [mat_at(mats, c) for c, _ in sides]
            if "wood-floor" in kinds and kinds.count("wood-floor") == 2:
                continue  # an interior door between two rooms
            assert "road" in kinds, kinds
            outside.append(w)
        assert len(outside) == len(lay.levels[0]["regions"]) >= 1
        total += len(outside)
        assert not [m for m in layout.validate(lay) if "free-standing" in m]
        assert {mat_at(mats, c) for rg in lay.levels[0]["regions"] for c in map(tuple, rg["cells"])} == \
            ({"wood-floor"} if interiors else {"void"})
    assert total >= 8


def test_district_materials_streets_plazas_lots():
    lay = gl("district", 2, cols=40, rows=28)
    assert {"road", "plaza", "grass"} <= set(lay.legend)
    assert set(lay.legend) <= {"road", "plaza", "grass", "dirt", "void"}
    assert lay.levels[0]["name"] == "District"
    mats = cell_mats(lay)
    plaza = sum(m == "plaza" for row in mats for m in row)
    assert 16 <= plaza <= 50                                  # one or two squares of 4x4 or 5x5, clipped by roads


def test_district_footprints_inset_from_their_lot_except_the_front():
    lay = gl("district", 5, cols=40, rows=28)
    g, mats = lay.grid, cell_mats(lay)
    for rg in lay.levels[0]["regions"]:
        cells = {tuple(c) for c in rg["cells"]}
        # a footprint never touches another footprint, and has a road cell next to it
        near = {n for c in cells for n in g.neighbours(*c)} - cells
        assert any(mat_at(mats, n) == "road" for n in near)
        others = {tuple(c) for o in lay.levels[0]["regions"] if o is not rg for c in o["cells"]}
        assert not (near & others)


def test_district_interiors_are_reachable_from_the_street():
    for gtype, px in GRIDS:
        lay = gl("district", 3, gtype, px, cols=36, rows=26, flags={"interiors": True})
        mats = cell_mats(lay)
        g = lay.grid
        floor = {(c, r) for r in range(g.rows) for c in range(g.cols) if mats[r][c] == "wood-floor"}
        assert floor
        road = min(road_cells(lay))
        seen = flood(lay, 0, [road], lambda c: True)
        assert floor <= seen, (gtype, len(floor - seen))
        assert any(w["kind"] == "wall" for w in lay.levels[0]["walls"])


def test_district_without_interiors_has_void_footprints_and_outer_walls():
    lay = gl("district", 3, cols=36, rows=26)
    mats = cell_mats(lay)
    assert "wood-floor" not in lay.legend and "void" in lay.legend
    assert [w for w in lay.levels[0]["walls"] if w["kind"] == "wall"]


def test_district_ignores_levels(tmp_path, capsys):
    lay = gl("district", 1, levels=4)
    assert len(lay.levels) == 1
    bp = tmp_path / "b.json"
    bp.write_text(json.dumps(make_brief(levels=4)), encoding="utf-8")
    assert tabletop.main(["layout", "gen", "--kind", "district", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 0
    assert "4 levels" in capsys.readouterr().out


# ---- outdoor --------------------------------------------------------------------------------------

PASSABLE = ("water", "dirt", "grass", "sand", "wood-floor")


def path_of(lay):
    rg = [r for r in lay.levels[0]["regions"] if r["name"] == "Path"]
    assert len(rg) == 1
    return [tuple(c) for c in rg[0]["cells"]]


@pytest.mark.parametrize("gtype,px", GRIDS)
@pytest.mark.parametrize("mood", ["", "a river crossing"])
def test_outdoor_path_is_one_walkable_chain_between_two_edges(gtype, px, mood):
    for seed in range(8):
        lay = gl("outdoor", seed, gtype, px, mood=mood)
        g, mats = lay.grid, cell_mats(lay)
        path = path_of(lay)
        assert len(set(path)) == len(path) >= 2
        assert all(b in g.neighbours(*a) for a, b in zip(path, path[1:]))
        assert all(mat_at(mats, c) in ("dirt", "wood-floor") for c in path)
        s1, s2 = outdoor.sides_of(g, path[0]), outdoor.sides_of(g, path[-1])
        assert len(s1) == 1 and len(s2) == 1 and s1 != s2
        passable = {(c, r) for r in range(g.rows) for c in range(g.cols) if mats[r][c] in PASSABLE}
        seen, stack = {path[0]}, [path[0]]
        while stack:
            for n in g.neighbours(*stack.pop()):
                if n in passable and n not in seen:
                    seen.add(n)
                    stack.append(n)
        assert path[-1] in seen


def test_outdoor_bridges_cross_water_and_nowhere_else():
    saw_bridge = False
    for seed in range(25):
        lay = gl("outdoor", seed, mood="a flooded river")
        mats = cell_mats(lay)
        path = path_of(lay)
        wood = [c for c in path if mat_at(mats, c) == "wood-floor"]
        saw_bridge |= bool(wood)
        n_wood = sum(m == "wood-floor" for row in mats for m in row)
        assert n_wood == len(wood)
        # a bridge (connected run of wood cells) of 2+ cells touches the water it crosses; a lone cell is a puddle
        left, g = set(wood), lay.grid
        while left:
            comp, stack = set(), [left.pop()]
            while stack:
                cur = stack.pop()
                comp.add(cur)
                for n in g.neighbours(*cur):
                    if n in left:
                        left.discard(n)
                        stack.append(n)
            if len(comp) > 1:
                assert any(mat_at(mats, n) in ("water", "deep-water") for c in comp for n in g.neighbours(*c)), comp
        if wood:
            assert "wood-floor" in lay.legend
    assert saw_bridge


def _runs(seq, pred):
    """Maximal runs of consecutive items of ``seq`` satisfying ``pred``, as lists."""
    runs, cur = [], []
    for x in seq:
        if pred(x):
            cur.append(x)
        elif cur:
            runs.append(cur)
            cur = []
    return runs + ([cur] if cur else [])


def test_outdoor_river_gets_one_bridge_run_per_crossing():
    # the live-check river: seed 0, 16x12 hex-flat 100, "a slow river" (the path used to run along the water,
    # leaving wood cells scattered all along it)
    brief = make_brief("hex-flat", 100, 16, 12, subject="a grassy riverbank", mood="a slow river",
                       place="Live check river", kind="outdoor")
    crossings = 0
    for seed in range(12):
        lay = gen.generate("outdoor", brief, seed)
        mats = cell_mats(lay)
        path = path_of(lay)
        wet = ("water", "deep-water", "wood-floor")
        in_path = _runs(path, lambda c: mat_at(mats, c) == "wood-floor")
        crossings += len(in_path)
        n_wood = sum(m == "wood-floor" for row in mats for m in row)
        assert n_wood == sum(len(r) for r in in_path), seed
        # every path cell over water is bridged: no water cell is left on the path
        assert not [c for c in path if mat_at(mats, c) in ("water", "deep-water")], seed
        # a bridge replaces water cells only, and each run is one crossing: land (or the map edge) on both ends
        g = lay.grid
        for run in in_path:
            i = path.index(run[0])
            before = path[i - 1] if i > 0 else None
            after = path[i + len(run)] if i + len(run) < len(path) else None
            for end in (before, after):
                assert end is None or mat_at(mats, end) not in wet, (seed, run)
        # the runs are separate crossings of the river, not one stretch of it chopped up: between two
        # crossings the path leaves the water band for at least one non-adjacent land cell
        for a, b in zip(in_path, in_path[1:]):
            gap = path[path.index(a[-1]) + 1:path.index(b[0])]
            assert len(gap) >= max(len(a), len(b)), (seed, a, b)
    # seed 0 is the live-check map: its path never touches the water, so there is no bridge at all
    lay = gen.generate("outdoor", brief, 0)
    assert "wood-floor" not in lay.legend
    assert "deep-water" in lay.legend
    assert crossings, "some seed in the range should cross the river"


def test_outdoor_water_only_when_the_brief_says_so_with_deep_centre():
    dry = gl("outdoor", 3, mood="windswept moor")
    assert not {"water", "deep-water"} & set(dry.legend)
    assert not [w for w in dry.levels[0]["walls"] if w["kind"] == "terrain"]
    saw_deep = saw_water = False
    for seed in range(20):
        wet = gl("outdoor", seed, place="Marsh road")
        saw_water |= "water" in wet.legend
        if "deep-water" in wet.legend:
            saw_deep = True
            assert any(w["kind"] == "terrain" for w in wet.levels[0]["walls"])
    assert saw_water and saw_deep


def test_outdoor_river_has_deep_centre_line_and_shallow_banks():
    for seed in range(30):
        lay = gl("outdoor", seed, mood="river")
        mats = cell_mats(lay)
        g = lay.grid
        deep = {(c, r) for r, row in enumerate(mats) for c, m in enumerate(row) if m == "deep-water"}
        shallow = {(c, r) for r, row in enumerate(mats) for c, m in enumerate(row) if m == "water"}
        if deep and shallow:
            # every deep cell has shallow water beside it (a river 2-3 wide, or a lake rim)
            assert all(any(mat_at(mats, n) in ("water", "wood-floor") for n in g.neighbours(*c)) or
                       any(n in deep for n in g.neighbours(*c)) for c in deep)
            return
    raise AssertionError("no seed produced both water and deep-water")


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_outdoor_props_are_unique_inside_and_off_path_and_water(gtype, px):
    for seed in range(5):
        lay = gl("outdoor", seed, gtype, px, cols=36, rows=26, mood="lakeside")
        lv, g = lay.levels[0], lay.grid
        mats, path = cell_mats(lay), set(path_of(lay))
        props = lv["props"]
        assert props and len({p["id"] for p in props}) == len(props)
        assert {p["kind"] for p in props} <= {"tree", "rock"} and any(p["kind"] == "tree" for p in props)
        for p in props:
            assert p["w"] == px and p["h"] == px and p["asset"] is None
            assert p["label"] == ("Tree" if p["kind"] == "tree" else "Rock")
            if p["kind"] == "tree":
                assert p["rot_deg"] == 0
            cell = g.cell_at(p["x"] + p["w"] / 2, p["y"] + p["h"] / 2)
            assert cell not in path and mat_at(mats, cell) in ("grass", "dirt", "sand")
        assert errors(lay) == []


def test_outdoor_prop_density_varies_with_the_seed():
    counts = {len(gl("outdoor", s, cols=40, rows=30).levels[0]["props"]) for s in range(8)}
    assert len(counts) > 3


def _terrain_hits(lay, mid):
    return bool(covered([mid], lay.levels[0], ("terrain",))[0])


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_outdoor_cliffs_have_ramps_where_the_path_crosses(gtype, px):
    saw_ramp = 0
    for seed in range(10):
        lay = gl("outdoor", seed, gtype, px, cols=36, rows=26, encounter={"elevation": ["a steep ridge"]})
        lv, g = lay.levels[0], lay.grid
        rows = lv["heights"]
        assert len(rows) == g.rows and all(len(r) == g.cols for r in rows)
        digits = set("".join(rows))
        assert "2" in digits and digits <= {"0", "1", "2"}
        assert any(w["kind"] == "terrain" for w in lv["walls"])
        h = lambda c: int(rows[c[1]][c[0]])
        path = path_of(lay)
        for a, b in zip(path, path[1:]):
            mid = edge_mid(g, a, b)
            if (h(a) == 2) != (h(b) == 2) or 1 in (h(a), h(b)):
                if {h(a), h(b)} & {1}:
                    saw_ramp += 1
                assert not _terrain_hits(lay, mid), "no cliff wall across a ramp"
        # every edge between plateau (2) and flat (0) cells that is not a ramp edge has a terrain wall
        for c in g.cells():
            for n in g.neighbours(*c):
                if c < n and {h(c), h(n)} == {0, 2}:
                    assert _terrain_hits(lay, edge_mid(g, c, n))
        assert errors(lay) == []
    assert saw_ramp


def test_outdoor_no_elevation_means_no_heights_and_no_cliffs():
    lay = gl("outdoor", 4, mood="dry")
    assert "heights" not in lay.levels[0]
    assert not [w for w in lay.levels[0]["walls"] if w["kind"] == "terrain"]


# ---- determinism ----------------------------------------------------------------------------------

def _bytes(lay, tmp_path, name):
    layout.save(lay, tmp_path / name)
    return (tmp_path / name).read_bytes()


@pytest.mark.parametrize("kind,flags", [("outdoor", {}), ("building", {"roof": True}), ("district", {"interiors": True})])
@pytest.mark.parametrize("gtype,px", GRIDS)
def test_same_seed_same_bytes_and_other_seed_differs(kind, flags, gtype, px, tmp_path):
    kw = dict(mood="river", encounter={"elevation": ["hill"]}, levels=2)
    a = _bytes(gl(kind, 3, gtype, px, flags=flags, **kw), tmp_path, "a.json")
    b = _bytes(gl(kind, 3, gtype, px, flags=flags, **kw), tmp_path, "b.json")
    c = _bytes(gl(kind, 4, gtype, px, flags=flags, **kw), tmp_path, "c.json")
    assert a == b and a != c


def test_cli_output_is_identical_across_hash_seeds(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = Path(tabletop.__file__).resolve()
    bp = tmp_path / "b.json"
    bp.write_text(json.dumps(make_brief(mood="marsh", levels=2, encounter={"elevation": "hill"})), encoding="utf-8")
    combos = [("outdoor", []), ("building", ["--roof"]), ("district", ["--interiors"]), ("district", [])]
    outs = []
    for i, hs in enumerate(("1", "98765")):
        env = dict(os.environ, PYTHONHASHSEED=hs, LOCAL_ART_STUDIO_HOME=str(tmp_path / "home"))
        run = []
        for j, (kind, extra) in enumerate(combos):
            out = tmp_path / f"o{i}_{j}.json"
            r = subprocess.run([sys.executable, str(script), "layout", "gen", "--kind", kind, "--brief", str(bp),
                                "--seed", "9", "--out", str(out), *extra], env=env, capture_output=True, text=True)
            assert r.returncode == 0, r.stdout + r.stderr
            run.append(out.read_bytes())
        outs.append(run)
    assert outs[0] == outs[1]


# ---- CLI ------------------------------------------------------------------------------------------

def write_brief(tmp_path, **kw):
    bp = tmp_path / "brief.json"
    bp.write_text(json.dumps(make_brief(**kw)), encoding="utf-8")
    return bp


@pytest.mark.parametrize("kind,extra", [("outdoor", []), ("building", []), ("building", ["--roof"]),
                                        ("district", []), ("district", ["--interiors"])])
def test_cli_gen_writes_a_valid_layout(kind, extra, tmp_path, capsys):
    out = tmp_path / "out" / "l.json"
    bp = write_brief(tmp_path, levels=2)
    assert tabletop.main(["layout", "gen", "--kind", kind, "--brief", str(bp), "--seed", "5", "--out", str(out),
                          *extra]) == 0
    assert "seed 5" in capsys.readouterr().out
    assert tabletop.main(["layout", "check", str(out)]) == 0
    lay = layout.load(out)
    if kind == "building":
        assert len(lay.levels) == (3 if "--roof" in extra else 2)
    if kind == "district" and "--interiors" in extra:
        assert "wood-floor" in lay.legend


def test_cli_kind_from_the_brief_and_flag_notes(tmp_path, capsys):
    bp = write_brief(tmp_path, kind="outdoor")
    assert tabletop.main(["layout", "gen", "--brief", str(bp), "--out", str(tmp_path / "o.json"), "--roof",
                          "--interiors"]) == 0
    out = capsys.readouterr().out
    assert "--roof applies to building only" in out and "--interiors applies to district only" in out
    assert "Path" in (tmp_path / "o.json").read_text(encoding="utf-8")


# ---- sizes ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_outdoor_tiny_sizes_validate(gtype):
    for cols, rows in ((1, 1), (1, 9), (2, 2), (5, 3), (8, 6), (9, 31)):
        for seed in range(3):
            lay = gl("outdoor", seed, gtype, 61, cols, rows, mood="river", encounter={"elevation": "x"})
            assert errors(lay) == [], (gtype, cols, rows)


@pytest.mark.parametrize("kind,needs", [("building", "9×8"), ("district", "10×10")])
@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_too_small_maps_raise_a_clear_value_error(kind, needs, gtype):
    for cols, rows in ((1, 1), (8, 6), (8, 30), (30, 7)):
        with pytest.raises(ValueError, match=f"map too small for a {kind}: needs at least {needs} cells"):
            gl(kind, 0, gtype, 70, cols, rows)


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_smallest_building_and_district_still_validate(gtype):
    for seed in range(4):
        assert errors(gl("building", seed, gtype, 61, 9, 8, levels=2)) == []
        assert errors(gl("district", seed, gtype, 61, 10, 10)) == []
        assert errors(gl("district", seed, gtype, 61, 10, 10, flags={"interiors": True})) == []


def test_cli_too_small_exits_1_with_the_message(tmp_path, capsys):
    bp = write_brief(tmp_path, cols=8, rows=6)
    out = tmp_path / "o.json"
    assert tabletop.main(["layout", "gen", "--kind", "building", "--brief", str(bp), "--out", str(out)]) == 1
    assert "map too small for a building: needs at least 9×8 cells" in capsys.readouterr().out
    assert not out.exists()
    assert tabletop.main(["layout", "gen", "--kind", "district", "--brief", str(bp), "--out", str(out)]) == 1
    assert "map too small for a district" in capsys.readouterr().out


@pytest.mark.parametrize("kind,flags", [("outdoor", {}), ("building", {"roof": True}), ("district", {"interiors": True})])
@pytest.mark.parametrize("gtype", ["square", "hex-pointy"])
def test_big_map_is_fast(kind, flags, gtype):
    t = time.perf_counter()
    lay = gl(kind, 5, gtype, 140, 60, 40, flags=flags, levels=3, mood="flooded river",
             encounter={"elevation": ["hill"]})
    assert time.perf_counter() - t < 5
    assert errors(lay) == []


def building_rooms(lay, li=0):
    return [r for r in lay.levels[li]["regions"] if r["name"].startswith("Room ")]


def test_building_reads_the_room_count_from_the_brief():
    for text, n in (("a tavern with four rooms", 4), ("two chambers", 2), ("one room", 1), ("six rooms", 6)):
        for seed in range(6):
            lay = gl("building", seed, cols=30, rows=22, subject=text)
            assert len(building_rooms(lay)) == n, (text, seed)
            assert not errors(lay)
            assert "notes" not in lay.data["meta"]


def test_building_levels_all_take_the_room_count():
    lay = gl("building", 3, cols=30, rows=22, subject="three rooms", levels=2)
    assert [len(building_rooms(lay, i)) for i in range(2)] == [3, 3]
    assert not errors(lay)


def test_building_without_a_count_is_unchanged():
    base = gl("building", 4).data["levels"]
    assert gl("building", 4, subject="a room with doors, three of them").data["levels"] == base


def test_building_says_so_when_the_size_allows_fewer_rooms():
    lay = gl("building", 0, cols=10, rows=9, subject="a keep with twelve rooms")
    got = len(building_rooms(lay))
    assert 1 <= got < 12
    notes = lay.data["meta"]["notes"]
    assert len(notes) == 1 and "12" in notes[0] and str(got) in notes[0]


def test_building_single_room_from_mood_or_place():
    for extra in ({"mood": "a single room, quiet"}, {"place": "One room cabin"}):
        lay = gl("building", 2, cols=20, rows=16, **extra)
        assert len(building_rooms(lay)) == 1, extra
        assert not errors(lay)


def test_room_count_ignores_hyphenated_and_more_other_forms():
    from tmaps.gen import room_count

    for text in ("a two-room cottage", "a 3-room suite", "one more room", "one other room", "an extra room", "a room",
                 "three doors", "13 rooms", "0 rooms"):
        assert room_count(text) is None, text
    assert room_count("three small rooms") == 3 and room_count("one room, two rooms") == 1
    assert room_count("a single chamber") == 1 and room_count("12 chambers") == 12
