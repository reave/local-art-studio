import json
import time

import pytest

import tabletop
from tmaps import gen, layout
from tmaps.grid import Grid

GRIDS = [("square", 70), ("hex-flat", 70)]


def make_brief(gtype="square", px=70, cols=30, rows=20, **extra):
    b = {"subject": "test map", "grid": {"type": gtype, "px": px}, "size": {"cols": cols, "rows": rows},
         "levels": 1, "commercial": True}
    b.update(extra)
    return b


def gen_layout(kind, brief, seed=0):
    return gen.generate(kind, brief, seed)


def to_bytes(lay, tmp_path, name="x.json"):
    layout.save(lay, tmp_path / name)
    return (tmp_path / name).read_bytes()


def reachable_ok(lay):
    """Every walkable cell (not rock, not deep water) is reachable from every other."""
    g = lay.grid
    chars = lay.chars()
    rows = lay.levels[0]["cells"]
    walk = {(c, r) for r in range(g.rows) for c in range(g.cols)
            if chars[rows[r][c]] in ("stone-floor", "dirt", "water")}
    assert walk, "no walkable cells"
    start = next(iter(sorted(walk)))
    seen, stack = {start}, [start]
    while stack:
        cur = stack.pop()
        for n in g.neighbours(*cur):
            if n in walk and n not in seen:
                seen.add(n)
                stack.append(n)
    return seen == walk


def errors(lay):
    return layout.errors_of(layout.validate(lay))


@pytest.mark.parametrize("kind", ["dungeon", "cave"])
@pytest.mark.parametrize("gtype,px", GRIDS)
@pytest.mark.parametrize("seed", [0, 1, 7])
def test_validates_and_is_connected(kind, gtype, px, seed):
    lay = gen_layout(kind, make_brief(gtype, px, mood="damp and dripping"), seed)
    assert layout.validate(lay) == []
    assert reachable_ok(lay)
    lv = lay.levels[0]
    assert lv["id"] == "l0" and lv["elevation_ft"] == 0 and len(lay.levels) == 1
    assert lv["walls"]


@pytest.mark.parametrize("kind", ["dungeon", "cave"])
@pytest.mark.parametrize("gtype,px", GRIDS)
def test_same_seed_same_bytes_and_other_seed_differs(kind, gtype, px, tmp_path):
    brief = make_brief(gtype, px)
    a = to_bytes(gen_layout(kind, brief, 3), tmp_path, "a.json")
    b = to_bytes(gen_layout(kind, brief, 3), tmp_path, "b.json")
    c = to_bytes(gen_layout(kind, brief, 4), tmp_path, "c.json")
    assert a == b
    assert a != c


def test_default_seed_in_cli_is_zero(tmp_path, capsys):
    bp = tmp_path / "b.json"
    bp.write_text(json.dumps(make_brief()), encoding="utf-8")
    assert tabletop.main(["layout", "gen", "--kind", "cave", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 0
    assert "seed 0" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["dungeon", "cave"])
def test_big_map_is_fast(kind):
    t = time.perf_counter()
    lay = gen_layout(kind, make_brief("square", 140, 60, 40, mood="flooded"), 5)
    assert time.perf_counter() - t < 5
    assert errors(lay) == []


@pytest.mark.parametrize("kind", ["dungeon", "cave"])
def test_big_hex_map_is_fast(kind):
    t = time.perf_counter()
    lay = gen_layout(kind, make_brief("hex-pointy", 140, 60, 40, mood="flooded"), 5)
    assert time.perf_counter() - t < 5
    assert errors(lay) == []
    assert reachable_ok(lay)


def test_unsupported_kind_raises():
    with pytest.raises(ValueError):
        gen.generate("bogus", make_brief(), 0)


def test_dungeon_floor_and_wall_materials_only():
    lay = gen_layout("dungeon", make_brief(), 2)
    assert set(lay.legend) == {"stone-floor", "wall-mass"}
    assert lay.legend["stone-floor"] != lay.legend["wall-mass"]


def _doors(lay):
    return [w for w in lay.levels[0]["walls"] if w["kind"] == "door"]


def test_chokepoints_mean_narrow_corridors_and_doors_on_every_entry():
    narrow = gen_layout("dungeon", make_brief(encounter={"chokepoints": ["a narrow stair"]}), 11)
    wide = gen_layout("dungeon", make_brief(), 11)
    assert _doors(narrow)
    # a 1-wide corridor never has two parallel floor cells outside rooms: count floor cells
    nf = sum(row.count(".") for row in narrow.levels[0]["cells"])
    wf = sum(row.count(".") for row in wide.levels[0]["cells"])
    assert nf < wf


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_doors_sit_on_shared_edges(gtype, px):
    for seed in range(4):
        lay = gen_layout("dungeon", make_brief(gtype, px, encounter={"chokepoints": "x"}), seed)
        assert not [m for m in layout.validate(lay) if "free-standing" in m]
        assert _doors(lay)


def test_dungeon_has_a_light_per_room_at_its_centre():
    lay = gen_layout("dungeon", make_brief(), 6)
    lv = lay.levels[0]
    assert len(lv["lights"]) == len(lv["regions"]) >= 2
    for lt in lv["lights"]:
        assert lt["radius_px"] == 3 * 70 and lt["color"] == "#ffd8a0" and lt["intensity"] == 0.6


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_cave_border_ring_is_rock(gtype, px):
    lay = gen_layout("cave", make_brief(gtype, px), 9)
    rows = lay.levels[0]["cells"]
    wall = lay.legend["wall-mass"]
    assert set(rows[0]) == {wall} and set(rows[-1]) == {wall}
    assert all(r[0] == wall and r[-1] == wall for r in rows)


def test_cave_water_only_when_the_brief_says_so():
    dry = gen_layout("cave", make_brief(mood="dusty and dry"), 2)
    assert "water" not in dry.legend and not dry.levels[0]["lights"]
    for word in ("a flooded cavern", "Dripping ceiling", "MARSH"):
        wet = gen_layout("cave", make_brief(mood=word), 2)
        assert "water" in wet.legend, word
        assert wet.levels[0]["lights"]
    by_place = gen_layout("cave", make_brief(place="Riverbank grotto"), 2)
    assert "water" in by_place.legend


def test_cave_deep_water_never_cuts_the_map_and_makes_terrain_walls():
    saw_deep = False
    for seed in range(25):
        lay = gen_layout("cave", make_brief(mood="flooded lake cave"), seed)
        assert reachable_ok(lay)
        if "deep-water" in lay.legend:
            saw_deep = True
            assert any(w["kind"] == "terrain" for w in lay.levels[0]["walls"])
    assert saw_deep


def test_names_come_from_the_brief_place():
    assert gen_layout("dungeon", make_brief(place="Sunken Vault"), 0).name == "Sunken Vault"
    assert gen_layout("dungeon", make_brief(), 0).name == "Generated dungeon"
    assert gen_layout("cave", make_brief(), 0).name == "Generated cave"
    assert gen_layout("cave", make_brief(), 0).levels[0]["name"] == "Level 1"


def test_tiny_and_odd_sizes_still_validate():
    for kind in ("dungeon", "cave"):
        for gtype in ("square", "hex-flat", "hex-pointy"):
            for cols, rows in ((1, 1), (1, 9), (2, 2), (5, 3), (9, 31)):
                lay = gen_layout(kind, make_brief(gtype, 61, cols, rows), 1)
                assert errors(lay) == [], (kind, gtype, cols, rows)


# ---- CLI --------------------------------------------------------------------------------

def write_brief(tmp_path, **kw):
    bp = tmp_path / "brief.json"
    bp.write_text(json.dumps(make_brief(**kw)), encoding="utf-8")
    return bp


@pytest.mark.parametrize("kind", ["dungeon", "cave"])
def test_cli_gen_writes_a_valid_layout(kind, tmp_path, capsys):
    out = tmp_path / "out" / "l.json"
    bp = write_brief(tmp_path)
    assert tabletop.main(["layout", "gen", "--kind", kind, "--brief", str(bp), "--seed", "5", "--out", str(out)]) == 0
    assert "seed 5" in capsys.readouterr().out
    assert tabletop.main(["layout", "check", str(out)]) == 0
    assert layout.load(out).data["meta"]["seed"] == 5


def test_cli_gen_unsupported_kind_exits_1(tmp_path, capsys):
    out = tmp_path / "l.json"
    bp = write_brief(tmp_path)
    assert tabletop.main(["layout", "gen", "--kind", "bogus", "--brief", str(bp), "--out", str(out)]) == 1
    assert "layout gen supports dungeon, cave, outdoor, building, district" in capsys.readouterr().out
    assert not out.exists()


def test_cli_gen_bad_brief_exits_1(tmp_path):
    bp = tmp_path / "b.json"
    bp.write_text(json.dumps({"subject": "x"}), encoding="utf-8")
    assert tabletop.main(["layout", "gen", "--kind", "cave", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 1


def test_cli_gen_notes_extra_levels(tmp_path, capsys):
    bp = write_brief(tmp_path, levels=3)
    assert tabletop.main(["layout", "gen", "--kind", "dungeon", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 0
    assert "3 levels" in capsys.readouterr().out


def test_cli_gen_uses_the_brief_kind_when_omitted(tmp_path):
    bp = write_brief(tmp_path, kind="cave")
    assert tabletop.main(["layout", "gen", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 0
    assert "dirt" in layout.load(tmp_path / "o.json").legend


# ---- fix round 1 ---------------------------------------------------------------------------

def _entries(lay):
    """(corridor cell, room cell) pairs: a corridor-only floor cell next to a room cell."""
    g = lay.grid
    lv = lay.levels[0]
    room = {tuple(c) for rg in lv["regions"] for c in rg["cells"]}
    floor = {(c, r) for r, row in enumerate(lv["cells"]) for c, ch in enumerate(row)
             if lay.chars()[ch] == "stone-floor"}
    corr = floor - room
    return g, corr, [(c, n) for c in sorted(corr) for n in g.neighbours(*c) if n in room]


def _door_keys(lay):
    return {frozenset((tuple(round(v) for v in w["a"]), tuple(round(v) for v in w["b"]))) for w in _doors(lay)}


def _edge_key(g, cell, other):
    for p, q, o in g.edges(*cell):
        if o == other:
            return frozenset((tuple(round(v) for v in p), tuple(round(v) for v in q)))
    raise AssertionError("no shared edge")


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_chokepoints_give_a_door_on_every_entry(gtype, px):
    for seed in range(6):
        lay = gen_layout("dungeon", make_brief(gtype, px, encounter={"chokepoints": ["x"]}), seed)
        g, corr, entries = _entries(lay)
        assert entries
        keys = _door_keys(lay)
        assert all(_edge_key(g, c, n) in keys for c, n in entries)


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_corridor_width_follows_chokepoints(gtype):
    import random

    from tmaps.gen import dungeon
    grid = Grid(gtype, 70, 30, 20)
    for seed in range(8):
        narrow = dungeon.generate(grid, random.Random(seed), {"chokepoints": True})["corridor_widths"]
        wide = dungeon.generate(grid, random.Random(seed), {"chokepoints": False})["corridor_widths"]
        assert narrow and set(narrow) == {1}
        assert wide and set(wide) == {2}


@pytest.mark.parametrize("gtype,px", GRIDS)
def test_every_door_has_walkable_floor_on_both_sides(gtype, px):
    for seed in range(5):
        lay = gen_layout("dungeon", make_brief(gtype, px, encounter={"chokepoints": ["x"]}), seed)
        g, rows, ch = lay.grid, lay.levels[0]["cells"], lay.chars()
        by_edge = {}
        for c, r in g.cells():
            for p, q, o in g.edges(c, r):
                if o is not None:
                    by_edge.setdefault(frozenset((tuple(round(v) for v in p), tuple(round(v) for v in q))), set()).update(
                        [(c, r), o])
        for key in _door_keys(lay):
            cells = by_edge[key]
            assert len(cells) == 2
            assert all(ch[rows[r][c]] == "stone-floor" for c, r in cells)


def test_cli_output_is_identical_across_hash_seeds(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = Path(tabletop.__file__).resolve()
    bp = write_brief(tmp_path, mood="damp", encounter={"cover": "pillars"})
    outs = []
    for i, hs in enumerate(("1", "12345")):
        out = tmp_path / f"o{i}.json"
        env = dict(os.environ, PYTHONHASHSEED=hs, LOCAL_ART_STUDIO_HOME=str(tmp_path / "home"))
        for kind in ("dungeon", "cave"):
            r = subprocess.run([sys.executable, str(script), "layout", "gen", "--kind", kind, "--brief", str(bp),
                                "--seed", "9", "--out", str(out) + kind], env=env, capture_output=True, text=True)
            assert r.returncode == 0, r.stdout + r.stderr
        outs.append([Path(str(out) + k).read_bytes() for k in ("dungeon", "cave")])
    assert outs[0] == outs[1]


def test_cli_gen_missing_kind_message(tmp_path, capsys):
    bp = write_brief(tmp_path)
    assert tabletop.main(["layout", "gen", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 1
    assert "no map kind: pass --kind dungeon|cave|outdoor|building|district" in capsys.readouterr().out


def test_cli_gen_other_value_errors_are_not_called_unsupported(tmp_path, capsys, monkeypatch):
    from tmaps import gen as genmod

    def boom(*a, **k):
        raise ValueError("odd failure")
    monkeypatch.setattr(genmod, "generate", boom)
    bp = write_brief(tmp_path)
    assert tabletop.main(["layout", "gen", "--kind", "cave", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 1
    out = capsys.readouterr().out
    assert "odd failure" in out and "layout gen supports" not in out


def test_water_words_come_from_the_subject_too():
    for subject in ("a cave with a still pool", "a stream cave", "a cave by a creek", "a brook grotto", "a pond cave",
                    "a seaside cave", "an underwater grotto", "a saltwater cave", "a rainwater cistern", "a seabed cave",
                    "a millpond grotto", "a whirlpool cavern", "an undersea vault", "a waterfall cave", "MARSHES",
                    "a seaport cellar", "a seacliff cave", "a sea-cliff cave", "a sea cliff cave", "seaports"):
        lay = gen_layout("cave", make_brief(subject=subject), 2)
        assert "water" in lay.legend, subject
    lay = gen.generate("outdoor", make_brief(subject="a clearing with a stream"), 3)
    assert "water" in lay.legend


def test_water_words_match_word_starts_only():
    for subject in ("a cave in the dry season", "a search party's camp", "a ponderous cavern", "a seat of power",
                    "a mountain retreat", "between two pillars", "a watercolour cave map", "the marshal's vault",
                    "a floodlit hall", "a streamer-hung cave", "a Brooklyn basement", "a damper chamber",
                    "a wether pen", "they respond in the dark", "a marshmallow stall", "the marshals' hall"):
        lay = gen_layout("cave", make_brief(subject=subject), 2)
        assert "water" not in lay.legend, subject

def rooms_of(lay):
    return [r for r in lay.levels[0]["regions"] if r["name"].startswith("Room ")]


def test_dungeon_reads_the_room_count_from_the_brief():
    for text, n in (("a damp crypt with three rooms", 3), ("two chambers", 2), ("5 rooms", 5),
                    ("a single room", 1), ("one room", 1), ("twelve rooms", 12), ("three small rooms", 3)):
        for seed in range(6):
            lay = gen_layout("dungeon", make_brief(cols=60, rows=40, subject=text), seed)
            assert len(rooms_of(lay)) == n, (text, seed)
            assert not layout.errors_of(layout.validate(lay))
            assert reachable_ok(lay)
            assert "notes" not in lay.data["meta"]
    # the count can come from the mood or the place too
    assert len(rooms_of(gen_layout("dungeon", make_brief(cols=40, rows=30, mood="four rooms"), 1))) == 4
    assert len(rooms_of(gen_layout("dungeon", make_brief(cols=40, rows=30, place="six chambers"), 1))) == 6


def test_dungeon_without_a_count_is_unchanged_and_odd_counts_are_ignored():
    base = gen_layout("dungeon", make_brief(), 4).data
    for text in ("a room with doors", "the 13 rooms", "0 rooms", "three doors", "a large room"):
        assert gen_layout("dungeon", make_brief(subject=text), 4).data["levels"] == base["levels"], text


def test_dungeon_says_so_when_the_size_allows_fewer_rooms():
    lay = gen_layout("dungeon", make_brief(cols=12, rows=10, subject="a crypt with nine rooms"), 0)
    got = len(rooms_of(lay))
    assert 1 <= got < 9
    notes = lay.data["meta"]["notes"]
    assert len(notes) == 1 and "nine" not in notes[0] and "9" in notes[0] and str(got) in notes[0]
    assert not layout.errors_of(layout.validate(lay))


def test_cli_prints_the_room_count_note(tmp_path, capsys):
    bp = write_brief(tmp_path, subject="a crypt with nine rooms", cols=12, rows=10, kind="dungeon")
    assert tabletop.main(["layout", "gen", "--brief", str(bp), "--out", str(tmp_path / "o.json")]) == 0
    assert "note: " in capsys.readouterr().out


def test_the_shipped_crypt_example_gets_its_three_rooms():
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "skills" / "tabletop-maps" / "assets" / "examples" / "crypt.brief.json"
    brief = json.loads(path.read_text(encoding="utf-8"))
    for seed in range(3):
        lay = gen_layout("dungeon", brief, seed)
        assert len(rooms_of(lay)) == 3, seed
        assert "notes" not in lay.data["meta"], seed
        assert not layout.errors_of(layout.validate(lay))
        assert reachable_ok(lay), seed


def test_small_dungeon_rooms_never_merge_into_open_space():
    for cols, rows in ((10, 8), (12, 10), (14, 10)):
        for count in range(2, 7):
            for seed in range(21):
                lay = gen_layout("dungeon", make_brief(cols=cols, rows=rows, subject=f"{count} rooms"), seed)
                rooms = rooms_of(lay)
                tag = (cols, rows, count, seed)
                assert 1 <= len(rooms) <= count, tag
                if len(rooms) < count:
                    assert lay.data["meta"]["notes"], tag
                assert not layout.errors_of(layout.validate(lay)), tag
                assert reachable_ok(lay), tag
                room_of = {tuple(c): i for i, r in enumerate(rooms) for c in r["cells"]}
                g = lay.grid
                walls = lay.levels[0]["walls"]
                for cell, i in room_of.items():
                    for n in g.neighbours(*cell):
                        if room_of.get(n, i) != i:
                            edge = [e for e in g.edges(*cell) if e[2] == n][0]
                            keys = {frozenset(((round(float(p[0]), 1), round(float(p[1]), 1)),
                                               (round(float(q[0]), 1), round(float(q[1]), 1))))
                                    for p, q in ((w["a"], w["b"]) for w in walls)}
                            e_key = frozenset(((round(float(edge[0][0]), 1), round(float(edge[0][1]), 1)),
                                               (round(float(edge[1][0]), 1), round(float(edge[1][1]), 1))))
                            assert e_key in keys, (tag, cell, n)
