"""Exports (Task 12): Universal VTT, Foundry v14 scene, Roll20 and the generic package.

Round trips go writer -> file -> `tmaps.readers` (independent parsers of the raw JSON) -> compare with the layout.
"""
import base64
import io
import json
import math
import re
import time
import tracemalloc
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

import tabletop
from tmaps import artcommon, export, layout, readers, walls as walls_mod
from tmaps.export import foundry, uvtt
from tmaps.grid import Grid

LEGEND = {"stone-floor": ".", "wall-mass": "#", "deep-water": "~", "grass": ","}
TOL = 0.01


# ---- builders ---------------------------------------------------------------------------------

def _layout(name, gtype, px, cols, rows, cells, offset="odd", openings=(), lights=(), levels=1, extra_walls=()):
    g = Grid(gtype, px, cols, rows, offset)
    ws = walls_mod.walls_from_cells(g, cells, LEGEND, layout.materials())
    ws = walls_mod.place_openings(ws, list(openings)) + [dict(w) for w in extra_walls]
    data = {"version": 1, "name": name,
            "grid": {"type": gtype, "px": px, "cols": cols, "rows": rows, "offset": offset},
            "legend": dict(LEGEND), "levels": [], "art": {"map": None, "layers": []},
            "meta": {"seed": 1, "generator": "test", "brief": None, "created": "2026-11-28"}}
    for i in range(levels):
        data["levels"].append({"id": f"L{i + 1}", "name": f"Level {i + 1}", "elevation_ft": 10 * i,
                               "cells": list(cells), "walls": [dict(w) for w in ws], "lights": [dict(x) for x in lights],
                               "regions": [], "props": []})
    lay = layout.Layout(data)
    assert layout.errors_of(layout.validate(lay)) == [], layout.validate(lay)
    return lay


def square_dungeon(name="Dungeon", levels=1):
    cols, rows, px = 14, 10, 70
    cells = ["#" * cols for _ in range(rows)]
    for r in range(2, rows - 2):
        cells[r] = "##" + "." * 4 + "##" + "." * 4 + "##"
    cells[4] = "##" + ".~~." + "##" + "...." + "##"          # a deep pool: terrain walls
    openings = [
        {"at": (4 * px, 2 * px), "kind": "door", "width_px": px},           # left room, top wall
        {"at": (11 * px, 2 * px), "kind": "window", "width_px": px},        # right room, top wall
        {"at": (3 * px, 8 * px), "kind": "secret", "width_px": px},         # left room, bottom wall
        {"at": (12 * px, 5.5 * px), "kind": "door", "width_px": px},        # right room, right wall (opened below)
    ]
    lights = [{"x": 245.0, "y": 315.0, "radius_px": 210.0, "color": "#FFB060", "intensity": 0.8},
              {"x": 700.5, "y": 400.25, "radius_px": 140.0, "color": "#a0c0ff", "intensity": 1.0}]
    lay = _layout(name, "square", px, cols, rows, cells, openings=openings, lights=lights, levels=levels)
    for lv in lay.levels:
        for w in lv["walls"]:
            if w["kind"] == "door" and w["a"][0] == w["b"][0] == 12 * px:
                w["open"] = True
    return lay


def hex_outdoor(gtype="hex-flat", offset="odd", px=64, name="Marsh"):
    cols, rows = 9, 7
    cells = ["," * cols for _ in range(rows)]
    cells[3] = ",,,~~~,,,"
    cells[2] = ",,,,~,,,,"
    g = Grid(gtype, px, cols, rows, offset)
    # a door on the map border edge of cell (0, 3): the edge whose neighbour is off the map
    p, q, _ = next(e for e in g.edges(0, 3) if e[2] is None)
    edge = math.hypot(q[0] - p[0], q[1] - p[1])
    openings = [{"at": ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), "kind": "door", "width_px": edge}]
    cx, cy = g.center(4, 5)
    lights = [{"x": round(cx, 2), "y": round(cy, 2), "radius_px": 150.0, "color": "#ff9a3c", "intensity": 0.7}]
    return _layout(name, gtype, px, cols, rows, cells, offset=offset, openings=openings, lights=lights)


def paint(lay, layout_path, level_index=0, fmt="PNG", color=(90, 80, 70), name=None):
    """A flat 'painted' map of the right size, recorded on the level (relative to the layout)."""
    w, h = lay.grid.size_px
    im = Image.new("RGB", (w, h), color)
    ImageDraw.Draw(im).line([(0, 0), (w - 1, h - 1)], fill=(250, 250, 250), width=3)
    ext = {"PNG": ".png", "WEBP": ".webp", "JPEG": ".jpg"}[fmt]
    p = Path(layout_path).parent / (name or f"art-{level_index}{ext}")
    im.save(p, fmt, **({"lossless": True} if fmt == "WEBP" else {}))
    lay.levels[level_index]["map"] = p.name
    if level_index == 0:
        lay.data["art"]["map"] = p.name
    return p


def save(lay, tmp_path, name="map.layout.json"):
    path = tmp_path / name
    layout.save(lay, path)
    return path


def run_cli(*argv):
    return tabletop.main(["export", *map(str, argv)])


def outputs(text):
    return [Path(line[7:]) for line in text.splitlines() if line.startswith("output ")]


# ---- comparing ---------------------------------------------------------------------------------

def _close(p, q, tol):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def same_segments(got, want, tol=TOL):
    """Every wanted segment appears once in `got` (either direction), and nothing else does."""
    left = list(got)
    for w in want:
        for i, g in enumerate(left):
            if (_close(g["a"], w["a"], tol) and _close(g["b"], w["b"], tol)) or \
                    (_close(g["a"], w["b"], tol) and _close(g["b"], w["a"], tol)):
                del left[i]
                break
        else:
            return False, f"missing {w['a']} -> {w['b']}"
    return (not left), (f"extra {left[0]}" if left else "")


def layout_walls(lay, kinds, level=0):
    return [w for w in walls_mod.dedupe(lay.levels[level]["walls"]) if w["kind"] in kinds]


# ---- UVTT round trip ---------------------------------------------------------------------------

HEXES = [("hex-flat", "odd"), ("hex-flat", "even"), ("hex-pointy", "odd"), ("hex-pointy", "even")]
MAKERS = [square_dungeon] + [(lambda t=t, o=o: hex_outdoor(t, o, px=83)) for t, o in HEXES]
MAKER_IDS = ["square-dungeon"] + [f"{t}-{o}" for t, o in HEXES]


@pytest.mark.parametrize("make", MAKERS, ids=MAKER_IDS)
def test_uvtt_round_trip(tmp_path, make):
    lay = make()
    path = save(lay, tmp_path)
    paint(lay, path)
    out = tmp_path / "m.dd2vtt"
    uvtt.write_uvtt(lay, tmp_path / "art-0.png", lay.levels[0], out)
    r = readers.read_uvtt(out)
    g = lay.grid
    assert r["px"] == g.px and r["origin"] == (0, 0) and r["format"] == 0.3
    assert _close(r["size_px"], g.size_px, TOL)
    ok, why = same_segments(r["walls"], layout_walls(lay, ("wall",)))
    assert ok, why
    ok, why = same_segments(r["object_walls"], layout_walls(lay, ("terrain",)))
    assert ok, why
    want_portals = layout_walls(lay, ("door", "secret", "window"))
    ok, why = same_segments(r["portals"], want_portals)
    assert ok, why
    for w in want_portals:
        pt = next(p for p in r["portals"] if _close(p["a"], w["a"], TOL) and _close(p["b"], w["b"], TOL))
        assert pt["closed"] is (w["kind"] != "window")        # doors start closed, even when open in the layout
        assert pt["freestanding"] is False
        assert _close(pt["position"], ((w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2), TOL)
        assert pt["rotation"] == pytest.approx(math.atan2(w["b"][1] - w["a"][1], w["b"][0] - w["a"][0]), abs=1e-5)
    assert len(r["lights"]) == len(lay.levels[0]["lights"])
    for got, want in zip(r["lights"], lay.levels[0]["lights"]):
        assert _close((got["x"], got["y"]), (want["x"], want["y"]), TOL)
        assert got["radius_px"] == pytest.approx(want["radius_px"], abs=TOL)
        assert got["intensity"] == want["intensity"] and got["color"] == want["color"].lower()
        assert got["shadows"] is True
    assert r["image_format"] == "png" and r["image_size"] == g.size_px
    with Image.open(io.BytesIO(readers.uvtt_image_bytes(out))) as im:
        assert im.size == g.size_px


def test_uvtt_has_no_degenerate_or_duplicate_wall(tmp_path):
    lay = square_dungeon()
    lv = lay.levels[0]
    w0 = lv["walls"][0]
    lv["walls"] += [dict(w0), dict(w0, a=w0["b"], b=w0["a"]),                  # duplicate and reversed duplicate
                    {"a": [100.0, 100.0], "b": [100.3, 100.0], "kind": "wall", "open": False},  # 0.3 px
                    {"a": [200.0, 200.0], "b": [200.0, 200.0], "kind": "terrain", "open": False}]
    doc = uvtt.to_uvtt(lay, None, lv)
    px = lay.grid.px
    n = 0
    for key in ("line_of_sight", "objects_line_of_sight"):
        for line in doc[key]:
            for p, q in zip(line, line[1:]):
                n += 1
                assert math.hypot((q["x"] - p["x"]) * px, (q["y"] - p["y"]) * px) >= walls_mod.MIN_WALL_PX
    for pt in doc["portals"]:
        a, b = pt["bounds"]
        assert math.hypot((b["x"] - a["x"]) * px, (b["y"] - a["y"]) * px) >= walls_mod.MIN_WALL_PX
    segs = [frozenset(((p["x"], p["y"]), (q["x"], q["y"]))) for line in doc["line_of_sight"] for p, q in zip(line, line[1:])]
    assert len(segs) == len(set(segs)) == len(layout_walls(square_dungeon(), ("wall",)))
    f = foundry.to_foundry(lay, "x.png", lv)
    cs = [tuple(w["c"]) for w in f["walls"]]
    assert all(math.hypot(c[2] - c[0], c[3] - c[1]) >= walls_mod.MIN_WALL_PX for c in cs)
    assert len({frozenset((c[:2], c[2:])) for c in cs}) == len(cs)


def test_uvtt_portal_convention_matches_dungeondraft():
    """Dungeondraft's own sample: a vertical door (7, 2.5)-(7, 3.5) has position (7, 3) and rotation 1.570796."""
    pt = uvtt.portal({"a": [700.0, 250.0], "b": [700.0, 350.0], "kind": "door", "open": False}, 100)
    assert pt == {"position": {"x": 7.0, "y": 3.0}, "bounds": [{"x": 7.0, "y": 2.5}, {"x": 7.0, "y": 3.5}],
                  "rotation": 1.570796, "closed": True, "freestanding": False}
    assert uvtt.portal({"a": [0.0, 0.0], "b": [10.0, 0.0], "kind": "window", "open": False}, 10)["closed"] is False


def test_wall_kind_mapping_per_target(tmp_path):
    lay = square_dungeon()
    lv = lay.levels[0]
    doc = uvtt.to_uvtt(lay, None, lv)
    px = lay.grid.px
    kinds = {w["kind"] for w in lv["walls"]}
    assert kinds == {"wall", "door", "window", "secret", "terrain"}
    n_los = sum(len(line) - 1 for line in doc["line_of_sight"])
    n_obj = sum(len(line) - 1 for line in doc["objects_line_of_sight"])
    assert n_los == len(layout_walls(lay, ("wall",)))
    assert n_obj == len(layout_walls(lay, ("terrain",))) > 0
    by_kind = {}
    for w in layout_walls(lay, ("door", "secret", "window")):
        mid = {"x": round((w["a"][0] + w["b"][0]) / 2 / px, 6), "y": round((w["a"][1] + w["b"][1]) / 2 / px, 6)}
        pt = next(p for p in doc["portals"] if p["position"] == mid)
        by_kind.setdefault((w["kind"], w["open"]), set()).add(pt["closed"])
    assert by_kind == {("door", False): {True}, ("door", True): {True}, ("secret", False): {True},
                       ("window", False): {False}}
    # Foundry: (door, ds, sight, light, sound, move), as named by the v14 constants
    f = foundry.to_foundry(lay, "map.png", lv)
    p = tmp_path / "s.json"
    p.write_text(json.dumps(f), encoding="utf-8")
    walls = readers.read_foundry(p)["walls"]
    got = {}
    for w in layout_walls(lay, ("wall", "door", "secret", "window", "terrain")):
        fw = next(x for x in walls if _close(x["a"], w["a"], 0.5) and _close(x["b"], w["b"], 0.5))
        got.setdefault((w["kind"], w["open"]), set()).add(
            (fw["door"], fw["ds"], fw["sight"], fw["light"], fw["sound"], fw["move"]))
        if w["kind"] == "window":
            assert fw["threshold"] == {"sight": 10, "light": 10, "sound": 10, "attenuation": True}
    assert got == {
        ("wall", False): {("none", "closed", "normal", "normal", "normal", "normal")},
        ("door", False): {("door", "closed", "normal", "normal", "normal", "normal")},
        ("door", True): {("door", "open", "normal", "normal", "normal", "normal")},
        ("secret", False): {("secret", "closed", "normal", "normal", "normal", "normal")},
        ("window", False): {("none", "closed", "proximity", "proximity", "proximity", "normal")},
        ("terrain", False): {("none", "closed", "limited", "limited", "normal", "normal")},
    }


# ---- chaining ----------------------------------------------------------------------------------

def test_chain_joins_shared_ends_into_polylines():
    L = [((0, 0), (10, 0)), ((10, 0), (10, 10))]
    assert uvtt.chain(L) == [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]]
    loop = [((0, 0), (10, 0)), ((10, 10), (10, 0)), ((10, 10), (0, 10)), ((0, 10), (0, 0))]  # one reversed
    lines = uvtt.chain(loop)
    assert len(lines) == 1 and len(lines[0]) == 5 and lines[0][0] == lines[0][-1]
    tee = [((0, 0), (10, 0)), ((10, 0), (20, 0)), ((10, 0), (10, 10))]
    lines = uvtt.chain(tee)
    assert sum(len(x) - 1 for x in lines) == 3 and len(lines) == 2
    near = [((0, 0), (10, 0)), ((10.005, 0.004), (20, 0))]       # within 0.01 px: joined
    assert len(uvtt.chain(near)) == 1
    apart = [((0, 0), (10, 0)), ((10.02, 0), (20, 0))]          # 0.02 px apart: two lines
    assert len(uvtt.chain(apart)) == 2
    # every segment survives exactly once
    rnd = [((i, 0), (i + 1, 0)) for i in range(0, 20, 2)] + [((5, 5), (6, 6)), ((6, 6), (5, 5.5))]
    lines = uvtt.chain(rnd)
    got = {frozenset((p, q)) for line in lines for p, q in zip(line, line[1:])}
    assert got == {frozenset((tuple(map(float, a)), tuple(map(float, b)))) for a, b in rnd}


def test_hex_walls_are_chained(tmp_path):
    lay = hex_outdoor()
    doc = uvtt.to_uvtt(lay, None, lay.levels[0])
    n_segments = sum(len(line) - 1 for line in doc["line_of_sight"])
    assert n_segments == len(layout_walls(lay, ("wall",)))
    assert len(doc["line_of_sight"]) < n_segments / 3      # the border is a few long polylines, not single pieces


# ---- Foundry -----------------------------------------------------------------------------------

@pytest.mark.parametrize("make", MAKERS, ids=MAKER_IDS)
def test_foundry_round_trip(tmp_path, make):
    """Foundry v14 stores whole-pixel wall ends and light positions, so hex maps round-trip within 0.5 px."""
    lay = make()
    tol = TOL if lay.grid.type == "square" else 0.5 + 1e-9
    out = tmp_path / "scene.json"
    foundry.write_foundry(lay, "maps/x.webp", lay.levels[0], out)
    r = readers.read_foundry(out)
    g = lay.grid
    assert (r["width"], r["height"]) == g.size_px
    assert r["grid"] == {"type": g.foundry_type, "size": g.px, "distance": 5, "units": "ft"}
    assert r["background"] == "maps/x.webp" and r["padding"] == 0
    assert r["core_version"] == foundry.CORE_VERSION == "14.370"
    ok, why = same_segments(r["walls"], layout_walls(lay, ("wall", "door", "secret", "window", "terrain")), tol)
    assert ok, why
    for got, want in zip(r["lights"], lay.levels[0]["lights"]):
        assert _close((got["x"], got["y"]), (want["x"], want["y"]), 0.5)     # whole pixels in Foundry
        assert got["radius_px"] == pytest.approx(want["radius_px"], abs=TOL)
        assert got["bright_px"] == pytest.approx(want["radius_px"] / 2, abs=TOL)
        assert got["color"] == want["color"].lower()
        assert got["alpha"] == pytest.approx(0.5 * want["intensity"])
    assert all(w["levels"] == [foundry.LEVEL_ID] for w in r["walls"])
    assert all(lt["levels"] == [foundry.LEVEL_ID] for lt in r["lights"])
    assert r["levels"] == [foundry.LEVEL_ID]


def test_foundry_uses_the_recorded_v14_values(tmp_path):
    raw = foundry.to_foundry(square_dungeon(), "a.png", "L1")
    assert raw["_stats"] == {"coreVersion": "14.370"}
    assert raw["levels"][0]["_id"] == raw["initialLevel"] == "defaultLevel0000"
    assert raw["levels"][0]["background"] == {"src": "a.png"} and raw["background"] == {"src": "a.png"}
    values = {k: {w[k] for w in raw["walls"]} for k in ("door", "ds", "sight", "light", "sound", "move", "dir")}
    assert values == {"door": {0, 1, 2}, "ds": {0, 1}, "sight": {10, 20, 30}, "light": {10, 20, 30}, "sound": {20, 30},
                      "move": {20}, "dir": {0}}
    assert all(isinstance(v, int) for w in raw["walls"] for v in w["c"])
    assert all(isinstance(lt["x"], int) and isinstance(lt["y"], int) for lt in raw["lights"])
    ids = [w["_id"] for w in raw["walls"]] + [lt["_id"] for lt in raw["lights"]]
    assert all(re.fullmatch(r"[A-Za-z0-9]{16}", i) for i in ids) and len(set(ids)) == len(ids)
    assert ids == [w["_id"] for w in foundry.to_foundry(square_dungeon(), "a.png", "L1")["walls"]] + \
        [lt["_id"] for lt in raw["lights"]]                    # stable across runs
    assert raw["tiles"] == []


@pytest.mark.parametrize("gtype,offset,want", [("square", "odd", 1), ("hex-pointy", "odd", 2), ("hex-pointy", "even", 3),
                                               ("hex-flat", "odd", 4), ("hex-flat", "even", 5)])
def test_foundry_grid_type_per_orientation_and_offset(gtype, offset, want):
    if gtype == "square":
        lay = square_dungeon()
    else:
        lay = hex_outdoor(gtype, offset)
    assert foundry.to_foundry(lay, "a.png", None)["grid"]["type"] == want


def test_foundry_refuses_a_grid_under_20_px():
    lay = _layout("Tiny", "square", 16, 4, 3, ["####", "#..#", "####"])
    with pytest.raises(export.ExportError, match="at least 20 px"):
        foundry.to_foundry(lay, "a.png", None)


# ---- generic package ---------------------------------------------------------------------------

def test_generic_manifest_lists_every_file_and_each_exists(tmp_path):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    roofs = tmp_path / "roofs"
    roofs.mkdir()
    Image.new("RGBA", (140, 140), (200, 0, 0, 128)).save(roofs / "roof-1.png")
    lay.data["art"]["layers"] = [{"kind": "roof", "path": "roofs/roof-1.png", "x": 140, "y": 140, "w": 140, "h": 140}]
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "generic", "--out", out) == 0
    pkg = out / "generic"
    m = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    on_disk = {p.relative_to(pkg).as_posix() for p in pkg.rglob("*") if p.is_file()} - {"manifest.json"}
    assert set(m["files"]) == on_disk
    for rel, info in m["files"].items():
        assert (pkg / rel).is_file() and (pkg / rel).stat().st_size == info["bytes"]
    assert {"map.webp", "map.png", "layout.json", "map.dd2vtt", "foundry-scene.json", "layers/roofs/roof-1.png"} <= on_disk
    assert m["version"] == 1 and m["name"] == "Dungeon" and m["size_px"] == list(lay.grid.size_px)
    assert m["grid"] == {"type": "square", "px": 70, "cols": 14, "rows": 10, "offset": "odd"}
    assert m["levels"][0]["id"] == "L1" and m["levels"][0]["art"] == "painted"
    with Image.open(pkg / "map.webp") as im:
        assert im.size == lay.grid.size_px and im.format == "WEBP"
    with Image.open(pkg / "map.webp") as a, Image.open(pkg / "map.png") as b:
        assert a.convert("RGB").tobytes() == b.convert("RGB").tobytes()      # lossless
    lj = json.loads((pkg / "layout.json").read_text(encoding="utf-8"))
    assert lj["levels"][0]["map"] == "map.png" and lj["art"]["map"] == "map.png"
    assert lj["art"]["layers"][0]["path"] == "layers/roofs/roof-1.png"
    assert layout.errors_of(layout.validate(layout.load(pkg / "layout.json"))) == []


def test_only_uvtt_embeds_the_image(tmp_path, capsys):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "all", "--out", out) == 0
    for scene in [*(out / "foundry").glob("*.foundry-scene.json"), out / "generic" / "foundry-scene.json",
                  out / "generic" / "manifest.json", out / "generic" / "layout.json"]:
        text = scene.read_text(encoding="utf-8")
        assert "iVBORw0KGgo" not in text and "UklGR" not in text, scene.name
        assert not re.search(r"[A-Za-z0-9+/=]{200,}", text), scene.name      # no embedded base64 of any kind
    sc = json.loads(next((out / "foundry").glob("*.foundry-scene.json")).read_text(encoding="utf-8"))
    assert sc["levels"][0]["background"]["src"] == "Dungeon.png" and (out / "foundry" / "Dungeon.png").is_file()
    assert json.loads((out / "generic" / "foundry-scene.json").read_text(encoding="utf-8"))["levels"][0]["background"]["src"] == "map.webp"
    for d in (out / "uvtt" / "Dungeon.dd2vtt", out / "roll20" / "Dungeon.dd2vtt", out / "generic" / "map.dd2vtt"):
        assert readers.read_uvtt(d)["has_image"]
    printed = outputs(capsys.readouterr().out)
    assert printed and all(p.is_file() for p in printed)
    assert not [p for p in out.iterdir() if p.name.startswith(".")]          # no staging folders left


# ---- names -------------------------------------------------------------------------------------

def test_unicode_name_gives_a_safe_file_name_and_survives(tmp_path):
    name = "Crypte du Dragon: 龍の巣 / east?*"
    lay = square_dungeon(name=name)
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "all", "--out", out) == 0
    stem = "Crypte du Dragon- 龍の巣 - east--"
    assert export.safe_name(name) == stem
    assert (out / "uvtt" / f"{stem}.dd2vtt").is_file()
    assert (out / "foundry" / f"{stem}.foundry-scene.json").is_file()
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert m["name"] == name
    assert json.loads((out / "generic" / "layout.json").read_text(encoding="utf-8"))["name"] == name
    assert readers.read_foundry(out / "foundry" / f"{stem}.foundry-scene.json")["name"] == name


@pytest.mark.parametrize("raw,want", [
    ("CON", "CON_"), ("con", "con_"), ("con.txt", "con-txt"), ("NUL .map", "NUL -map"), ("com1", "com1_"),
    ("ＣＯＮ", "CON_"), ("COM¹", "COM1_"), ("LPT9", "LPT9_"), ("Tomb.", "Tomb"), ("  Tomb ...  ", "Tomb"),
    ("...", "map"), ("", "map"), (None, "map"), ("<>:|?*", "map"), ("- . -", "map"), ("\u200b", "map"),
    ("Cr\u200bypt\u2060", "Crypt"), ("\u2028\u2029", "map"), ("Ke\u2028ep\u2029", "Keep"), ("St. Mary's Crypt", "St- Mary's Crypt"), ("v1.2.3", "v1-2-3"),
    ("a\x00b\x1fc\x7fd", "a-b-c-d"), ("ｆｕｌｌ ｗｉｄｔｈ", "full width"), ("CONSOLE", "CONSOLE"),
    ("Été à Montréal", "Été à Montréal"), ("龍の巣", "龍の巣"),
])
def test_safe_names(raw, want):
    assert export.safe_name(raw) == want


def test_safe_name_is_at_most_80_and_never_ends_in_a_dot():
    s = export.safe_name("x" * 79 + ". and more")
    assert len(s) <= 80 and not s.endswith((".", " ")) and "." not in s
    assert len(export.safe_name("y" * 300)) == 80


# ---- levels, art -------------------------------------------------------------------------------

def test_multi_level_names_carry_the_level_id(tmp_path, capsys):
    lay = square_dungeon(name="Keep", levels=3)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1)
    save(lay, tmp_path)                       # L3 is not painted
    out = tmp_path / "out"
    assert run_cli(path, "--to", "all", "--out", out) == 0
    text = capsys.readouterr().out
    assert "level L3 has no painted map; skipped" in text
    assert sorted(p.name for p in (out / "uvtt").iterdir()) == [".tmaps-export.json", "Keep-L1.dd2vtt",
                                                                 "Keep-L2.dd2vtt"]
    assert {"Keep-L1.foundry-scene.json", "Keep-L2.foundry-scene.json"} <= {p.name for p in (out / "foundry").iterdir()}
    names = {p.name for p in (out / "generic").iterdir()}
    assert {"map-L1.webp", "map-L1.png", "map-L1.dd2vtt", "foundry-scene-L1.json", "map-L2.webp"} <= names
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert [lv["id"] for lv in m["levels"]] == ["L1", "L2"] and m["skipped_levels"] == ["L3"]
    sc = readers.read_foundry(out / "foundry" / "Keep-L2.foundry-scene.json")
    assert sc["name"] == "Keep - Level 2" and sc["background"] == "Keep-L2.png"
    one = tmp_path / "one"
    assert run_cli(path, "--to", "uvtt", "--level", "L2", "--out", one) == 0
    assert sorted(p.name for p in (one / "uvtt").iterdir()) == [".tmaps-export.json", "Keep-L2.dd2vtt"]


def test_no_art_fails_unless_allow_no_art(tmp_path, capsys):
    lay = hex_outdoor()
    path = save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "uvtt", "--out", out) == 1
    assert "paint the level first" in capsys.readouterr().out
    assert not out.exists()
    assert run_cli(path, "--to", "uvtt", "--level", "L1", "--out", out) == 1
    assert "paint the level first" in capsys.readouterr().out
    assert not out.exists()
    assert run_cli(path, "--to", "all", "--allow-no-art", "--out", out) == 0
    assert "exporting the guide colours" in capsys.readouterr().out
    from tmaps import guides

    colour = guides.render_guides(lay, None, tmp_path / "g")["colour"]
    data = readers.uvtt_image_bytes(out / "uvtt" / "Marsh.dd2vtt")
    with Image.open(io.BytesIO(data)) as a, Image.open(colour) as b:
        assert a.size == lay.grid.size_px and a.convert("RGB").tobytes() == b.convert("RGB").tobytes()
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert m["levels"][0]["art"] == "guide"
    assert (out / "uvtt" / "Marsh.hex-grid.txt").is_file() and (out / "generic" / "map.hex-grid.txt").is_file()


def test_wrong_size_or_missing_art_is_bad_input(tmp_path, capsys):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    p = paint(lay, path)
    save(lay, tmp_path)
    Image.new("RGB", (100, 100)).save(p)
    assert run_cli(path, "--to", "uvtt", "--out", tmp_path / "o") == 1
    assert "but the grid needs 980x700" in capsys.readouterr().out
    p.unlink()
    assert run_cli(path, "--to", "uvtt", "--out", tmp_path / "o") == 1
    assert "does not exist" in capsys.readouterr().out
    assert not (tmp_path / "o").exists()


def test_non_png_art_is_embedded_as_png(tmp_path):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path, fmt="WEBP")
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "uvtt", "--out", out) == 0
    r = readers.read_uvtt(out / "uvtt" / "Dungeon.dd2vtt")
    assert r["image_format"] == "png" and r["image_size"] == lay.grid.size_px


def test_cli_bad_input(tmp_path, capsys):
    assert run_cli(tmp_path / "missing.json", "--to", "uvtt", "--out", tmp_path / "o") == 1
    lay = square_dungeon()
    path = save(lay, tmp_path)
    assert run_cli(path, "--to", "uvtt", "--level", "nope", "--out", tmp_path / "o") == 1
    assert "unknown level 'nope'" in capsys.readouterr().out
    assert run_cli(path, "--to", "vassal", "--out", tmp_path / "o") == 1
    assert not (tmp_path / "o").exists()


# ---- atomic per target -------------------------------------------------------------------------

def test_a_failing_target_leaves_no_folder_and_others_still_export(tmp_path, monkeypatch, capsys):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"

    def boom(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(foundry, "write_foundry", boom)
    assert run_cli(path, "--to", "all", "--out", out) == 1
    text = capsys.readouterr().out
    assert "foundry: cannot write the export (No space left on device)" in text
    assert not (out / "foundry").exists() and (out / "uvtt" / "Dungeon.dd2vtt").is_file()
    assert not (out / "generic").exists()                    # generic writes a Foundry scene too
    assert sorted(p.name for p in out.iterdir()) == ["roll20", "uvtt"]


def test_a_failure_while_installing_restores_the_old_target(tmp_path, monkeypatch):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    old = out / "roll20" / "Dungeon.dd2vtt"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old export")
    real = artcommon.os.replace
    calls = []

    def flaky(src, dst):
        if Path(dst).parent == out / "roll20":
            calls.append(dst)
            if len(calls) == 2:
                raise OSError(13, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(artcommon.os, "replace", flaky)
    assert run_cli(path, "--to", "roll20", "--out", out) == 1
    assert old.read_bytes() == b"old export"
    assert sorted(p.name for p in (out / "roll20").iterdir()) == ["Dungeon.dd2vtt"]
    assert sorted(p.name for p in out.iterdir()) == ["roll20"]
    monkeypatch.setattr(artcommon.os, "replace", real)
    new_out = tmp_path / "fresh"
    calls.clear()

    def flaky_new(src, dst):
        if Path(dst).parent == new_out / "roll20":
            raise OSError(13, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(artcommon.os, "replace", flaky_new)
    assert run_cli(path, "--to", "roll20", "--out", new_out) == 1
    assert not new_out.exists()


# ---- manifest models ---------------------------------------------------------------------------

def _fake_art_skill(home: Path, tmp_path: Path):
    skill = tmp_path / "lart"
    (skill / "scripts").mkdir(parents=True)
    (skill / "scripts" / "comfy.py").write_text("# stub\n", encoding="utf-8")
    (skill / "assets").mkdir()
    (skill / "assets" / "models.json").write_text(json.dumps({"models": [
        {"id": "sdxl_base", "commercial_output": "yes"}, {"id": "noobai", "commercial_output": "restricted"}]}),
        encoding="utf-8")
    models = tmp_path / "models"
    (models / "loras" / "housestyle").mkdir(parents=True)
    (models / "loras" / "housestyle" / "lora.json").write_text(json.dumps({"commercial_output": "no"}), encoding="utf-8")
    (home / "local-ai-art.json").write_text(json.dumps({"skill_dir": str(skill), "models_dir": str(models)}),
                                            encoding="utf-8-sig")


def _painted_meta(lay):
    lay.data["meta"]["paint"] = {"model": "sdxl_base", "mode": "colour", "seed": 3, "loras": ["housestyle:0.8", "ghost"]}
    lay.data["meta"]["paint_roof"] = {"model": "mystery_model", "seed": 4, "loras": ["housestyle"]}


def test_manifest_models_with_known_and_unknown_licences(tmp_path, monkeypatch):
    import os

    home = Path(os.environ["LOCAL_ART_STUDIO_HOME"])
    _fake_art_skill(home, tmp_path)
    lay = square_dungeon()
    _painted_meta(lay)
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    assert run_cli(path, "--to", "generic", "--out", tmp_path / "out") == 0
    m = json.loads((tmp_path / "out" / "generic" / "manifest.json").read_text(encoding="utf-8"))
    got = {(x["kind"], x["id"]): (x["commercial_output"], x["used_by"]) for x in m["models"]}
    assert got == {("checkpoint", "sdxl_base"): ("yes", ["paint"]),
                   ("lora", "housestyle"): ("no", ["paint", "paint_roof"]),
                   ("lora", "ghost"): ("unknown", ["paint"]),
                   ("checkpoint", "mystery_model"): ("unknown", ["paint_roof"])}


def test_manifest_models_are_unknown_without_local_ai_art(tmp_path):
    lay = square_dungeon()
    _painted_meta(lay)
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    assert run_cli(path, "--to", "generic", "--out", tmp_path / "out") == 0
    m = json.loads((tmp_path / "out" / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert {x["commercial_output"] for x in m["models"]} == {"unknown"} and len(m["models"]) == 4


# ---- Roll20 ------------------------------------------------------------------------------------

def test_roll20_writes_the_file_and_import_steps(tmp_path):
    lay = hex_outdoor("hex-pointy", "even")
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "roll20", "--out", out) == 0
    text = (out / "roll20" / "ROLL20.md").read_text(encoding="utf-8")
    for needle in ("Page Menu", "Create Page", "Upload Background", ".uvtt, .dd2vtt and .df2vtt", "Map layer",
                   "Dynamic Lighting layer", "closed door", "closed window", "right-click", "Secret", "Locked",
                   "Opened", "one level", "Animated", "storage", "subscription", "Page Settings", "hex",
                   "Marsh.dd2vtt"):
        assert needle in text, needle
    urls = re.findall(r"https?://[^\s)]+", text)
    assert urls and all(re.match(r"https://(blog|help)\.roll20\.net/", u) for u in urls)
    assert readers.read_uvtt(out / "roll20" / "Marsh.dd2vtt")["px"] == 64
    sq = square_dungeon()
    sq_path = save(sq, tmp_path, "sq.layout.json")
    paint(sq, sq_path, name="sq.png")
    save(sq, tmp_path, "sq.layout.json")
    assert run_cli(sq_path, "--to", "roll20", "--out", tmp_path / "sq") == 0
    assert "Hex grid" not in (tmp_path / "sq" / "roll20" / "ROLL20.md").read_text(encoding="utf-8")


def test_foundry_tiles_for_roofs_and_animations(tmp_path, capsys):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    Image.new("RGBA", (70, 140)).save(tmp_path / "r.png")
    for name in ("water.webm", "lava.mp4"):
        (tmp_path / name).write_bytes(b"clip")
    box = {"x": 70, "y": 140.4, "w": 70, "h": 140}
    lay.data["art"]["layers"] = [
        {"kind": "anim", "path": "water.webm", "level": "L1", **box},
        {"kind": "roof", "path": "r.png", "level": "roof", **box},
        {"kind": "anim", "path": "lava.mp4", "mask": "lava.mask.png", "level": "L1", **box},
        {"kind": "roof", "path": "gone.png", "level": "L1", **box},
    ]
    save(lay, tmp_path)
    assert run_cli(path, "--to", "all", "--out", tmp_path / "out") == 0
    text = capsys.readouterr().out
    assert "lava.mp4 has no transparency" in text and "layer gone.png not found" in text
    for scene in (tmp_path / "out" / "foundry" / "Dungeon.foundry-scene.json",
                  tmp_path / "out" / "generic" / "foundry-scene.json"):
        water, roof = json.loads(scene.read_text(encoding="utf-8"))["tiles"]
        for t in (water, roof):
            assert (t["x"], t["y"], t["width"], t["height"]) == (70, 140, 70, 140)
            assert (t["texture"]["anchorX"], t["texture"]["anchorY"]) == (0, 0)
            assert t["levels"] == [foundry.LEVEL_ID] and len(t["_id"]) == 16
            assert (scene.parent / t["texture"]["src"]).is_file()
        assert roof["occlusion"] == {"modes": [1], "alpha": 0} and roof["elevation"] > 0 and "video" not in roof
        assert water["occlusion"]["modes"] == [] and water["elevation"] == 0 and water["video"]["loop"] is True


def test_foundry_puts_roofs_on_the_top_playable_level():
    lay = square_dungeon()
    ground = lay.data["levels"][0]
    lay.data["levels"] += [dict(ground, id="L2", elevation_ft=10), dict(ground, id="roof", elevation_ft=20)]
    lay.data["art"] = {"map": None, "layers": [
        {"kind": "roof", "path": "a.png", "level": "roof", "x": 0, "y": 0, "w": 9, "h": 9},
        {"kind": "roof", "path": "porch.png", "level": "L1", "x": 0, "y": 0, "w": 9, "h": 9}]}
    names = {lv["id"]: [ly["path"] for ly in foundry.level_layers(lay, lv)] for lv in lay.levels}
    assert names == {"L1": ["porch.png"], "L2": ["a.png"], "roof": []}


def test_layers_note_for_uvtt_and_foundry(tmp_path, capsys):
    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    Image.new("RGBA", (70, 70)).save(tmp_path / "r.png")
    lay.data["art"]["layers"] = [{"kind": "roof", "path": "r.png", "x": 0, "y": 0, "w": 70, "h": 70}]
    save(lay, tmp_path)
    assert run_cli(path, "--to", "all", "--out", tmp_path / "out") == 0
    text = capsys.readouterr().out
    assert "uvtt: note: UVTT has no layers" in text
    assert "foundry: note: the Foundry scene uses 1 roof or animation tile: upload the layers folder" in text
    assert "UVTT has no secret doors; 1 secret door written as ordinary doors" in text
    assert "uvtt: note: doors start closed (1 open in the layout); open them in the VTT" in text
    assert "uvtt: note: terrain walls are written as objects_line_of_sight" in text


def test_uvtt_hex_map_size_is_full_precision():
    for px in (37, 83, 141):
        lay = hex_outdoor("hex-flat", "odd", px=px)
        w, h = lay.grid.size_px
        size = uvtt.to_uvtt(lay, None, lay.levels[0])["resolution"]["map_size"]
        assert size["x"] == pytest.approx(w / px, abs=1e-12) and size["y"] == pytest.approx(h / px, abs=1e-12)
        for got, want in ((size["x"] * px, w), (size["y"] * px, h)):   # dd-import multiplies back, then truncates
            assert want <= got < want + 1e-9 and int(got) == want


def test_run_reports_an_unexpected_error_and_carries_on(tmp_path, monkeypatch, capsys):
    from tmaps.export import roll20

    lay = square_dungeon()
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"

    def bug(*a, **k):
        raise KeyError("oops")

    monkeypatch.setattr(roll20, "instructions", bug)
    assert run_cli(path, "--to", "all", "--out", out) == 1
    text = capsys.readouterr().out
    assert "roll20: export failed (KeyError: 'oops')" in text
    assert sorted(p.name for p in out.iterdir()) == ["foundry", "generic", "uvtt"]


def test_generic_under_20_px_leaves_out_only_the_foundry_scene(tmp_path, capsys):
    lay = _layout("Tiny", "square", 16, 4, 3, ["####", "#..#", "####"])
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "generic", "--out", out) == 0
    assert "generic: note: Foundry needs a grid of at least 20 px" in capsys.readouterr().out
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert set(m["files"]) == {"map.webp", "map.png", "map.dd2vtt", "map.glb", "layout.json"}
    assert "foundry" not in m["levels"][0]["files"]
    assert run_cli(path, "--to", "foundry", "--out", out) == 1


def test_generic_keeps_assets_with_the_same_name_apart(tmp_path):
    lay = square_dungeon()
    sub = tmp_path / "maps"
    sub.mkdir()
    path = save(lay, sub)
    paint(lay, path)
    for d, color in (("a", (255, 0, 0, 255)), ("b", (0, 0, 255, 255))):
        (tmp_path / d).mkdir()
        Image.new("RGBA", (70, 70), color).save(tmp_path / d / "tree.png")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    Image.new("RGBA", (70, 70), (0, 255, 0, 255)).save(elsewhere / "tree.png")
    (sub / "own").mkdir()
    Image.new("RGBA", (70, 70), (9, 9, 9, 255)).save(sub / "own" / "tree.png")
    lay.levels[0]["props"] = [
        {"id": f"p{i}", "kind": "tree", "label": "tree", "x": 80, "y": 160, "w": 60, "h": 60, "rot_deg": 0,
         "asset": a}
        for i, a in enumerate(["../a/tree.png", "../b/tree.png", str(elsewhere / "tree.png"), "own/tree.png"])]
    save(lay, sub)
    assert run_cli(path, "--to", "generic", "--out", tmp_path / "out") == 0
    pkg = tmp_path / "out" / "generic"
    lj = json.loads((pkg / "layout.json").read_text(encoding="utf-8"))
    assets = [pr["asset"] for pr in lj["levels"][0]["props"]]
    assert len(set(assets)) == 4 and assets[3] == "props/own/tree.png"
    colours = []
    for a in assets:
        with Image.open(pkg / a) as im:
            colours.append(im.getpixel((5, 5)))
    assert colours == [(255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255), (9, 9, 9, 255)]


def test_write_generic_takes_the_briefs_positional_signature(tmp_path, monkeypatch):
    from tmaps.export import generic

    lay = square_dungeon()
    monkeypatch.chdir(tmp_path)
    paint(lay, tmp_path / "x.layout.json")
    out = tmp_path / "pkg"
    out.mkdir()
    generic.write_generic(lay, out)
    assert {"map.webp", "map.png", "map.dd2vtt", "foundry-scene.json", "layout.json", "manifest.json"} <= \
        {p.name for p in out.iterdir()}


# ---- re-export ---------------------------------------------------------------------------------

def _folder(p):
    return sorted(x.relative_to(p).as_posix() for x in p.rglob("*") if x.is_file())


def test_re_export_removes_only_the_files_an_earlier_export_wrote(tmp_path):
    lay = square_dungeon(name="Keep", levels=2)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1)
    (tmp_path / "roofs").mkdir()
    Image.new("RGBA", (70, 70)).save(tmp_path / "roofs" / "roof.png")
    lay.data["art"]["layers"] = [{"kind": "roof", "path": "roofs/roof.png", "x": 0, "y": 0, "w": 70, "h": 70}]
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "all", "--out", out) == 0
    for t in export.TARGETS:
        (out / t / "my notes.txt").write_text("mine", encoding="utf-8")       # the user's own file
    (out / "elsewhere.txt").write_text("mine", encoding="utf-8")
    assert "Keep-L2.dd2vtt" in _folder(out / "uvtt") and "map-L2.webp" in _folder(out / "generic")

    assert run_cli(path, "--to", "all", "--level", "L1", "--out", out) == 0
    assert _folder(out / "uvtt") == [".tmaps-export.json", "Keep-L1.dd2vtt", "my notes.txt"]
    assert _folder(out / "foundry") == [".tmaps-export.json", "Keep-L1.foundry-scene.json", "Keep-L1.png",
                                        "my notes.txt"]
    assert _folder(out / "roll20") == [".tmaps-export.json", "Keep-L1.dd2vtt", "ROLL20.md", "my notes.txt"]
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert set(_folder(out / "generic")) == set(m["files"]) | {"manifest.json", "my notes.txt"}
    assert not any("L2" in f for f in m["files"]) and "layers/roofs/roof.png" in m["files"]

    lay.data["name"] = "Keep Renamed"
    lay.data["art"]["layers"] = []
    save(lay, tmp_path)
    assert run_cli(path, "--to", "all", "--out", out) == 0
    assert _folder(out / "foundry") == [".tmaps-export.json", "Keep Renamed-L1.foundry-scene.json",
                                        "Keep Renamed-L1.png", "Keep Renamed-L2.foundry-scene.json",
                                        "Keep Renamed-L2.png", "my notes.txt"]
    assert _folder(out / "uvtt") == [".tmaps-export.json", "Keep Renamed-L1.dd2vtt", "Keep Renamed-L2.dd2vtt",
                                     "my notes.txt"]
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert set(_folder(out / "generic")) == set(m["files"]) | {"manifest.json", "my notes.txt"}
    assert not (out / "generic" / "layers").exists()                     # emptied folders removed
    assert (out / "elsewhere.txt").read_text(encoding="utf-8") == "mine"


def test_a_failed_re_export_restores_the_files_it_would_have_removed(tmp_path, monkeypatch):
    lay = square_dungeon(name="Keep", levels=2)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "uvtt", "--out", out) == 0
    before = {f: (out / "uvtt" / f).read_bytes() for f in _folder(out / "uvtt")}
    real = artcommon.os.replace

    def flaky(src, dst):
        if Path(dst).name == ".tmaps-export.json":
            raise OSError(13, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(artcommon.os, "replace", flaky)
    assert run_cli(path, "--to", "uvtt", "--level", "L1", "--out", out) == 1
    assert {f: (out / "uvtt" / f).read_bytes() for f in _folder(out / "uvtt")} == before


# ---- huge maps ---------------------------------------------------------------------------------

def test_huge_uvtt_streams_the_image(tmp_path):
    """60x40 squares at 140 px (8400x5600): the writer streams base64 and never holds the image in Python."""
    cols, rows, px = 60, 40, 140
    cells = ["#" * cols] + ["#" + "." * (cols - 2) + "#" for _ in range(rows - 2)] + ["#" * cols]
    lay = _layout("Huge", "square", px, cols, rows, cells)
    w, h = lay.grid.size_px
    assert (w, h) == (8400, 5600)
    art = tmp_path / "huge.png"
    import numpy as np

    pixels = np.full((h, w, 3), (70, 60, 50), dtype=np.uint8)      # noise over a third: a ~50 MB PNG, like real art
    pixels[: h // 3] += np.random.default_rng(1).integers(0, 32, (h // 3, w, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(art, "PNG", compress_level=1)
    del pixels
    out = tmp_path / "huge.dd2vtt"
    tracemalloc.start()
    t0 = time.perf_counter()
    uvtt.write_uvtt(lay, art, lay.levels[0], out, work=tmp_path)
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    png = art.stat().st_size
    print(f"8400x5600 UVTT: {png / 1e6:.1f} MB PNG, {elapsed:.2f} s, Python peak {peak / 1e6:.1f} MB")
    assert png > 20_000_000
    assert elapsed < 30, f"{elapsed:.1f} s"
    assert peak < 32 * 1024 * 1024, f"peak {peak / 1e6:.1f} MB for a {png / 1e6:.1f} MB PNG"
    assert out.stat().st_size == pytest.approx(png * 4 / 3, rel=0.02, abs=200_000)
    r = readers.read_uvtt(out)
    assert r["image_size"] == (8400, 5600) and r["px"] == 140
    assert base64.b64decode(json.loads(out.read_text(encoding="ascii"))["image"]) == art.read_bytes()


def test_a_failure_while_removing_stale_files_puts_them_back(tmp_path, monkeypatch):
    lay = square_dungeon(name="Keep", levels=2)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "generic", "--out", out) == 0
    pkg = out / "generic"
    before = {f: (pkg / f).read_bytes() for f in _folder(pkg)}
    real = Path.unlink
    gone = []

    def flaky(self, *a, **k):
        if self.parent == pkg and "-L2" in self.name:
            gone.append(self.name)
            if len(gone) == 2:
                raise OSError(13, "Access is denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", flaky)
    assert run_cli(path, "--to", "generic", "--level", "L1", "--out", out) == 1
    monkeypatch.setattr(Path, "unlink", real)
    assert len(gone) == 2
    assert {f: (pkg / f).read_bytes() for f in _folder(pkg)} == before


def test_a_rename_that_only_changes_case_keeps_the_new_files(tmp_path):
    lay = square_dungeon(name="keep")
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "uvtt", "--out", out) == 0
    lay.data["name"] = "Keep"
    save(lay, tmp_path)
    assert run_cli(path, "--to", "uvtt", "--out", out) == 0
    files = _folder(out / "uvtt")
    assert [f.lower() for f in files] == [".tmaps-export.json", "keep.dd2vtt"]
    assert readers.read_uvtt(out / "uvtt" / files[1])["has_image"]


def test_re_export_keeps_stale_files_that_changed_since_the_export(tmp_path, capsys):
    lay = square_dungeon(name="Keep", levels=2)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "all", "--out", out) == 0
    (out / "uvtt" / "Keep-L2.dd2vtt").write_bytes(b'{"edited": "in Dungeondraft"}')
    with Image.open(out / "generic" / "map-L2.png") as im:
        flipped = im.convert("RGB").point(lambda v: 255 - v)                  # retouched
    flipped.save(out / "generic" / "map-L2.png")
    retouched = (out / "generic" / "map-L2.png").read_bytes()
    capsys.readouterr()
    assert run_cli(path, "--to", "all", "--level", "L1", "--out", out) == 0
    text = capsys.readouterr().out
    assert "uvtt: kept Keep-L2.dd2vtt: changed since the last export" in text
    assert "generic: kept map-L2.png: changed since the last export" in text
    assert (out / "uvtt" / "Keep-L2.dd2vtt").read_bytes() == b'{"edited": "in Dungeondraft"}'
    assert (out / "generic" / "map-L2.png").read_bytes() == retouched
    # unchanged stale files are still removed, and the kept ones are no longer listed
    assert _folder(out / "roll20") == [".tmaps-export.json", "Keep-L1.dd2vtt", "ROLL20.md"]
    assert not (out / "generic" / "map-L2.webp").exists() and not (out / "generic" / "map-L2.dd2vtt").exists()
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert "map-L2.png" not in m["files"]
    listing = json.loads((out / "uvtt" / ".tmaps-export.json").read_text(encoding="utf-8"))
    assert set(listing["files"]) == {"Keep-L1.dd2vtt"}
    info = listing["files"]["Keep-L1.dd2vtt"]
    assert info["bytes"] == (out / "uvtt" / "Keep-L1.dd2vtt").stat().st_size and len(info["sha256"]) == 64
    capsys.readouterr()
    assert run_cli(path, "--to", "uvtt", "--level", "L1", "--out", out) == 0   # no longer ours: left alone
    assert (out / "uvtt" / "Keep-L2.dd2vtt").is_file() and "kept" not in capsys.readouterr().out


def test_a_user_file_named_in_the_manifest_with_a_wrong_hash_is_kept(tmp_path, capsys):
    lay = square_dungeon(name="Keep")
    path = save(lay, tmp_path)
    paint(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "generic", "--out", out) == 0
    pkg = out / "generic"
    (pkg / "mine.txt").write_text("my notes", encoding="utf-8")
    (pkg / "also-mine.txt").write_text("abc", encoding="utf-8")
    m = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    m["files"]["mine.txt"] = {"bytes": 8, "sha256": "0" * 64}
    m["files"]["also-mine.txt"] = {"bytes": 3}                              # no hash: kept as well
    (pkg / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    capsys.readouterr()
    assert run_cli(path, "--to", "generic", "--out", out) == 0
    text = capsys.readouterr().out
    assert "generic: kept mine.txt: changed since the last export" in text
    assert "generic: kept also-mine.txt: changed since the last export" in text
    assert (pkg / "mine.txt").read_text(encoding="utf-8") == "my notes"
    assert (pkg / "also-mine.txt").read_text(encoding="utf-8") == "abc"


def test_an_old_style_listing_without_hashes_removes_nothing(tmp_path, capsys):
    lay = square_dungeon(name="Keep", levels=2)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "uvtt", "--out", out) == 0
    (out / "uvtt" / ".tmaps-export.json").write_text(
        json.dumps({"files": ["Keep-L1.dd2vtt", "Keep-L2.dd2vtt"]}), encoding="utf-8")
    capsys.readouterr()
    assert run_cli(path, "--to", "uvtt", "--level", "L1", "--out", out) == 0
    assert "uvtt: kept Keep-L2.dd2vtt: changed since the last export" in capsys.readouterr().out
    assert (out / "uvtt" / "Keep-L2.dd2vtt").is_file()


def _building_with_roof(tmp_path):
    cols, rows, px = 6, 5, 70
    data = {"version": 1, "name": "Tavern",
            "grid": {"type": "square", "px": px, "cols": cols, "rows": rows, "offset": "odd"},
            "legend": {"wood-floor": ".", "grass": ",", "roof": "R", "void": "_"},
            "levels": [
                {"id": "l0", "name": "Ground", "elevation_ft": 0, "cells": [",,,,,,", ",....,", ",....,", ",....,", ",,,,,,"],
                 "walls": [], "lights": [], "regions": [], "props": []},
                {"id": "roof", "name": "Roof", "elevation_ft": 20, "cells": ["______", "_RRRR_", "_RRRR_", "_RRRR_", "______"],
                 "walls": [], "lights": [], "regions": [], "props": []}],
            "art": {"map": None, "layers": []},
            "meta": {"seed": 1, "generator": "test", "brief": None, "created": "2026-11-28"}}
    lay = layout.Layout(data)
    assert layout.errors_of(layout.validate(lay)) == [], layout.validate(lay)
    path = save(lay, tmp_path)
    paint(lay, path, 0)
    paint(lay, path, 1, name="roof-map.png")
    save(lay, tmp_path)
    return path


def test_roof_level_is_a_layer_source_not_a_playable_level(tmp_path, capsys):
    path = _building_with_roof(tmp_path)
    out = tmp_path / "out"
    assert run_cli(path, "--to", "all", "--out", out) == 0
    text = capsys.readouterr().out
    assert "level roof is a roof layer source" in text and "--level roof" in text
    assert [p.name for p in (out / "uvtt").iterdir() if p.suffix == ".dd2vtt"] == ["Tavern-l0.dd2vtt"]
    m = json.loads((out / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert [lv["id"] for lv in m["levels"]] == ["l0"] and m["skipped_levels"] == ["roof"]
    # a level whose cells are only roof and void counts as a roof source whatever its id
    lay = layout.load(path)
    lay.levels[1]["id"] = "top"
    save(lay, tmp_path)
    out2 = tmp_path / "out2"
    assert run_cli(path, "--to", "uvtt", "--out", out2) == 0
    assert "level top is a roof layer source" in capsys.readouterr().out
    # asked for by id, it is exported
    out3 = tmp_path / "out3"
    assert run_cli(path, "--to", "uvtt", "--level", "top", "--out", out3) == 0
    assert any(p.suffix == ".dd2vtt" for p in (out3 / "uvtt").iterdir())
