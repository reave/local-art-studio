import json
import time

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import gen, guides, layout
from tmaps.grid import Grid

LEGEND = {"stone-floor": ".", "wall-mass": "#", "water": "~", "void": "_", "grass": ","}


def make_layout(cols=6, rows=4, px=70, gtype="square", offset="odd", cells=None, walls=(), name="Test map",
                heights=None, lights=(), props=(), levels=1):
    cells = cells or ["." * cols for _ in range(rows)]
    lvls = []
    for i in range(levels):
        lv = {"id": f"L{i + 1}", "name": f"Level {i + 1}", "elevation_ft": 10 * i, "cells": list(cells),
              "walls": [dict(w) for w in walls], "lights": list(lights), "regions": [], "props": list(props)}
        if heights:
            lv["heights"] = heights
        lvls.append(lv)
    data = {"version": 1, "name": name, "grid": {"type": gtype, "px": px, "cols": cols, "rows": rows, "offset": offset},
            "legend": dict(LEGEND), "levels": lvls}
    lay = layout.Layout(data)
    assert layout.errors_of(layout.validate(lay)) == []
    return lay


def wall(a, b, kind="wall", open_=False):
    return {"a": list(a), "b": list(b), "kind": kind, "open": open_}


def load(path):
    return np.asarray(Image.open(path))


def rgb(hexcolor):
    return tuple(int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
@pytest.mark.parametrize("cols,rows,px,offset", [(7, 5, 63, "odd"), (7, 5, 63, "even"), (1, 9, 50, "odd"),
                                                  (9, 1, 51, "even"), (6, 4, 70, "odd")])
def test_every_image_is_exactly_size_px(tmp_path, gtype, cols, rows, px, offset):
    lay = make_layout(cols, rows, px, gtype, offset)
    paths = guides.render_guides(lay, None, tmp_path)
    assert set(paths) == {"seg", "colour", "lines", "depth", "wallmask"}
    want = lay.grid.size_px
    for name, p in paths.items():
        im = Image.open(p)
        assert im.size == want, (name, im.size, want)
        assert im.mode == ("RGB" if name in ("seg", "colour") else "L"), name


def test_hex_flat_odd_size_is_exact(tmp_path):
    lay = make_layout(9, 7, 61, "hex-flat", "odd")
    want = Grid("hex-flat", 61, 9, 7, "odd").size_px
    paths = guides.render_guides(lay, None, tmp_path)
    for p in paths.values():
        assert Image.open(p).size == want


def test_seg_cell_centres_have_their_material_colour(tmp_path):
    cells = ["..~~##", "..~~##", ",,~~##", ",,~~##"]
    for gtype in ("square", "hex-flat", "hex-pointy"):
        lay = make_layout(6, 4, 70, gtype, cells=cells)
        seg = load(guides.render_guides(lay, None, tmp_path / gtype)["seg"])
        mats = layout.materials()
        ids = lay.chars()
        for c, r in lay.grid.cells():
            x, y = lay.grid.center(c, r)
            assert tuple(seg[int(y), int(x)]) == rgb(mats[ids[cells[r][c]]]["seg_color"]), (gtype, c, r)


def test_seg_has_no_colours_outside_the_palette(tmp_path):
    cells = ["..~~##", "..~~__", ",,~~##", ",,~~##"]
    for gtype in ("square", "hex-flat", "hex-pointy"):
        lay = make_layout(6, 4, 63, gtype, "even", cells=cells)
        seg = load(guides.render_guides(lay, None, tmp_path / gtype)["seg"])
        mats = layout.materials()
        allowed = {rgb(mats[m]["seg_color"]) for m in lay.materials} | {(0, 0, 0)}
        found = {tuple(p) for p in np.unique(seg.reshape(-1, 3), axis=0)}
        assert found <= allowed, found - allowed


def test_void_is_black_in_seg_colour_and_depth(tmp_path):
    cells = ["..____"] * 4
    lay = make_layout(6, 4, 70, cells=cells)
    p = guides.render_guides(lay, None, tmp_path)
    for name in ("seg", "colour"):
        assert tuple(load(p[name])[140, 350]) == (0, 0, 0)
    assert load(p["depth"])[140, 350] == 0


def test_lines_walls_white_room_centres_black(tmp_path):
    walls = [wall((70, 70), (350, 70)), wall((350, 70), (350, 210)), wall((70, 210), (350, 210)),
             wall((70, 70), (70, 210))]
    lay = make_layout(walls=walls)
    ln = load(guides.render_guides(lay, None, tmp_path)["lines"])
    assert ln[70, 210] == 255 and ln[69, 210] == 255   # both sides of the horizontal edge
    assert ln[140, 350] == 255 and ln[140, 349] == 255
    assert ln[210, 210] == 255 and ln[140, 70] == 255
    assert ln[140, 210] == 0                           # room centre
    assert ln[20, 20] == 0
    assert set(np.unique(ln)) == {0, 255}


def test_line_width_scales_with_px(tmp_path):
    assert guides.line_width(70) == 3 and guides.line_width(140) == 6 and guides.line_width(10) == 1
    lay = make_layout(px=140, walls=[wall((0, 280), (840, 280))])
    p = guides.render_guides(lay, None, tmp_path)
    assert int((load(p["wallmask"])[:, 400] == 255).sum()) == 6
    # floor on both sides: an interior wall, drawn INTERIOR_WALL_SCALE times as wide in lines
    assert int((load(p["lines"])[:, 400] == 255).sum()) == 6 * guides.INTERIOR_WALL_SCALE


def test_door_secret_window_terrain_greys(tmp_path):
    walls = [wall((70, 70), (210, 70), "door"), wall((70, 140), (210, 140), "secret"),
             wall((70, 210), (210, 210), "window"), wall((70, 250), (210, 250), "terrain"),
             wall((280, 70), (280, 210), "door", open_=True)]
    lay = make_layout(walls=walls)
    p = guides.render_guides(lay, None, tmp_path)
    ln = load(p["lines"])
    assert ln[70, 140] == 160 and ln[69, 140] == 160
    assert ln[140, 140] == 96
    assert ln[210, 140] == 200
    assert ln[250, 140] == 128
    assert ln[140, 280] == 160              # an open door still draws

    def thickness(y):
        return int((ln[max(0, y - 6):y + 6, 140] > 0).sum())

    assert thickness(70) == 3 and thickness(210) == 2     # the window is drawn thinner than a wall or door
    assert 0 < thickness(250) < thickness(70)             # terrain is thinner than a wall
    mask = load(p["wallmask"])
    assert mask[70, 140] == 255 and mask[140, 140] == 255 and mask[210, 140] == 255   # door, secret, window
    assert mask[250, 140] == 0                                                        # terrain excluded
    assert set(np.unique(mask)) <= {0, 255}
    assert Image.open(p["wallmask"]).mode == "L"


def test_wallmask_matches_wall_pixels(tmp_path):
    walls = [wall((70, 70), (350, 70)), wall((70, 70), (70, 210), "door")]
    lay = make_layout(walls=walls, cells=["######", "......", "......", "......"])   # the wall faces rock
    p = guides.render_guides(lay, None, tmp_path)
    mask, ln = load(p["wallmask"]), load(p["lines"])
    assert ((mask == 255) == (ln > 0)).all()
    # an interior wall (floor on both sides) is wider in lines, never in the mask: the mask stays inside the lines
    lay = make_layout(walls=walls)
    p = guides.render_guides(lay, None, tmp_path / "interior")
    mask, ln = load(p["wallmask"]), load(p["lines"])
    assert (ln[mask == 255] > 0).all() and (ln > 0).sum() > (mask == 255).sum()


def test_depth_ranks_walls_floor_water(tmp_path):
    cells = ["..~~##", "..~~##", "..~~##", "..~~##"]
    lay = make_layout(cells=cells, px=140)
    d = load(guides.render_guides(lay, None, tmp_path)["depth"])
    floor, water, solid = int(d[140, 140]), int(d[140, 420]), int(d[140, 700])
    assert water < floor < solid
    assert abs(floor - 64) <= 2           # 0 ft is 5/20 of the range


def test_depth_adds_height_steps(tmp_path):
    heights = ["000000", "000000", "003300", "003300"]
    lay = make_layout(px=140, heights=heights)
    d = load(guides.render_guides(lay, None, tmp_path)["depth"])
    assert int(d[420, 350]) > int(d[140, 140]) + 100      # 15 ft more is 191 levels brighter, minus blur


def test_colour_has_light_noise_and_is_deterministic(tmp_path):
    lay = make_layout(cols=10, rows=10, px=70)
    a = guides.render_guides(lay, None, tmp_path / "a")["colour"]
    b = guides.render_guides(lay, None, tmp_path / "b")["colour"]
    assert a.read_bytes() == b.read_bytes()
    img = load(a).astype(float)
    base = np.array(rgb(layout.materials()["stone-floor"]["guide_color"]), float)
    ratio = img / base
    assert ratio.max() <= 1.0 + 0.061 + 0.01 and ratio.min() >= 1.0 - 0.061 - 0.01
    assert ratio.std() > 0.005                             # there is noise
    other = make_layout(cols=10, rows=10, px=70, name="Other map")
    c = guides.render_guides(other, None, tmp_path / "c")["colour"]
    assert c.read_bytes() != a.read_bytes()                # seeded from the layout name


def test_same_layout_same_bytes(tmp_path):
    walls = [wall((70, 70), (350, 70), "door"), wall((70, 140), (210, 140))]
    lay = make_layout(6, 4, 70, "hex-flat", walls=walls)
    p1 = guides.render_guides(lay, None, tmp_path / "1")
    p2 = guides.render_guides(lay, None, tmp_path / "2")
    for k in p1:
        assert p1[k].read_bytes() == p2[k].read_bytes(), k


def test_level_selection_and_unknown_level(tmp_path):
    lay = make_layout(levels=2)
    lay.data["levels"][1]["cells"] = ["_" * 6] * 4
    p = guides.render_guides(lay, "L2", tmp_path)
    assert tuple(load(p["seg"])[10, 10]) == (0, 0, 0)
    assert tuple(load(guides.render_guides(lay, None, tmp_path / "d")["seg"])[10, 10]) != (0, 0, 0)
    with pytest.raises(guides.UnknownLevel) as e:
        guides.render_guides(lay, "nope", tmp_path)
    assert "L1" in str(e.value) and "L2" in str(e.value)


def test_hex_map_leaves_no_seams(tmp_path):
    cells = ["~" * 12] * 10
    cells[4] = "~" * 3 + "#" * 6 + "~" * 3
    lay = make_layout(12, 10, 41, "hex-pointy", cells=cells)
    seg = load(guides.render_guides(lay, None, tmp_path)["seg"])
    solid = rgb(layout.materials()["wall-mass"]["seg_color"])
    x, y = lay.grid.center(6, 4)
    patch = seg[int(y) - 12:int(y) + 12, int(x) - 12:int(x) + 12].reshape(-1, 3)
    assert (patch == solid).all()


def test_big_map_renders_in_time(tmp_path):
    rows_ = ["." * 60 for _ in range(40)]
    walls = [wall((140 * i, 700), (140 * i + 140, 700)) for i in range(60)]
    lay = make_layout(60, 40, 140, cells=rows_, walls=walls)
    t = time.time()
    p = guides.render_guides(lay, None, tmp_path)
    assert time.time() - t < 10
    assert Image.open(p["seg"]).size == (8400, 5600)


def test_generated_layouts_render(tmp_path):
    brief = {"subject": "t", "grid": {"type": "hex-flat", "px": 50}, "size": {"cols": 21, "rows": 15},
             "levels": 2, "commercial": True}
    lay = gen.generate("building", brief, 3)
    for lv in lay.levels:
        guides.render_guides(lay, lv["id"], tmp_path / lv["id"])
        guides.render_preview(lay, lv["id"], tmp_path / f"{lv['id']}.png")


# ---- preview ------------------------------------------------------------------------------

def test_preview_is_scaled_to_2048(tmp_path):
    lay = make_layout(60, 40, 140, cells=["." * 60] * 40)
    out = guides.render_preview(lay, None, tmp_path / "p.png")
    im = Image.open(out)
    assert max(im.size) == 2048 and guides.preview_size(lay) == im.size
    small = make_layout()
    assert Image.open(guides.render_preview(small, None, tmp_path / "s.png")).size == small.grid.size_px


def test_preview_draws_walls_lights_and_props(tmp_path):
    walls = [wall((70, 70), (350, 70)), wall((70, 140), (210, 140), "door"), wall((70, 210), (210, 210), "window")]
    lights = [{"x": 300, "y": 200, "radius_px": 90, "color": "#ffcc00", "intensity": 0.8}]
    props = [{"id": "p1", "kind": "crate", "label": "Crate", "x": 250, "y": 120, "w": 40, "h": 20, "rot_deg": 30,
              "asset": None}]
    lay = make_layout(walls=walls, lights=lights, props=props)
    im = np.asarray(Image.open(guides.render_preview(lay, None, tmp_path / "p.png")))
    assert tuple(im[69, 300]) == (0, 0, 0) or tuple(im[70, 300]) == (0, 0, 0)
    assert guides.PREVIEW_WALL["door"] in {tuple(im[y, 140]) for y in range(136, 145)}
    assert guides.PREVIEW_WALL["window"] in {tuple(im[y, 140]) for y in range(206, 215)}
    assert tuple(im[200, 300]) == (255, 214, 0)
    assert tuple(im[150, 300]) != (255, 214, 0)


# ---- CLI --------------------------------------------------------------------------------

def run(capsys, *argv):
    code = tabletop.main([str(a) for a in argv])
    return code, capsys.readouterr().out


def test_cli_guides_prints_output_lines(tmp_path, capsys):
    lay = make_layout(levels=2)
    src = layout.save(lay, tmp_path / "m.layout.json")
    code, out = run(capsys, "guides", src, "--out", tmp_path / "g")
    assert code == 0
    lines = [ln for ln in out.splitlines() if ln.startswith("output ")]
    assert len(lines) == 5
    for ln in lines:
        assert (tmp_path / "g" / ln.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]).is_file()
    code, out = run(capsys, "guides", src, "--level", "L2", "--out", tmp_path / "g2")
    assert code == 0 and out.count("output ") == 5


def test_cli_unknown_level_and_invalid_layout(tmp_path, capsys):
    lay = make_layout(levels=2)
    src = layout.save(lay, tmp_path / "m.layout.json")
    code, out = run(capsys, "guides", src, "--level", "zzz", "--out", tmp_path / "g")
    assert code == 1 and "L1" in out and "L2" in out
    code, out = run(capsys, "layout", "show", src, "--level", "zzz", "--out", tmp_path / "p.png")
    assert code == 1 and "L1" in out and "L2" in out
    bad = make_layout()
    bad.data["levels"][0]["cells"][0] = "x" * 6
    bad_path = tmp_path / "bad.layout.json"
    bad_path.write_text(json.dumps(bad.data), encoding="utf-8")
    code, out = run(capsys, "guides", bad_path, "--out", tmp_path / "g")
    assert code == 1 and "problem" in out and not (tmp_path / "g").exists()
    code, out = run(capsys, "layout", "show", bad_path, "--out", tmp_path / "p.png")
    assert code == 1 and "problem" in out


def test_cli_layout_show_reports_scaling(tmp_path, capsys):
    big = make_layout(60, 40, 140, cells=["." * 60] * 40)
    src = layout.save(big, tmp_path / "big.layout.json")
    code, out = run(capsys, "layout", "show", src, "--out", tmp_path / "p.png")
    assert code == 0 and "scaled" in out and "2048" in out and "output " in out
    small = layout.save(make_layout(), tmp_path / "s.layout.json")
    code, out = run(capsys, "layout", "show", small, "--out", tmp_path / "q.png")
    assert code == 0 and "scaled" not in out and (tmp_path / "q.png").is_file()


def test_cli_unicode_names_and_paths(tmp_path, capsys):
    lay = make_layout(name="Crypte de l'été 墓地")
    folder = tmp_path / "cartes été 墓"
    folder.mkdir()
    src = layout.save(lay, folder / "carte.layout.json")
    code, out = run(capsys, "guides", src, "--out", folder / "guides ü")
    assert code == 0 and (folder / "guides ü" / "seg.png").is_file()
    code, out = run(capsys, "layout", "show", src, "--out", folder / "aperçu.png")
    assert code == 0 and (folder / "aperçu.png").is_file()


# ---- fix round 1 ------------------------------------------------------------------------

@pytest.mark.parametrize("gtype", ["hex-pointy", "hex-flat"])
@pytest.mark.parametrize("px", [50, 70, 97])
def test_hex_notches_are_void(tmp_path, gtype, px):
    lay = make_layout(9, 8, px, gtype, "odd", cells=["~" * 9] * 8)
    grid = lay.grid
    w, h = grid.size_px
    ys, xs = np.mgrid[0:h, 0:w]
    ys, xs = ys.ravel(), xs.ravel()
    owned = np.array([grid.cell_at(x + 0.5, y + 0.5) is not None for x, y in zip(xs[::7], ys[::7])])
    sx, sy = xs[::7][~owned], ys[::7][~owned]
    assert len(sx) > 100                                   # there are notches
    # stay clear of cell edges, where outline=fill overlaps by about a pixel
    far = np.array([all(grid.cell_at(x + 0.5 + dx, y + 0.5 + dy) is None for dx in (-2, 0, 2) for dy in (-2, 0, 2))
                    for x, y in zip(sx, sy)])
    sx, sy = sx[far], sy[far]
    assert len(sx) > 50
    p = guides.render_guides(lay, None, tmp_path)
    assert (load(p["seg"])[sy, sx] == 0).all()
    assert (load(p["colour"])[sy, sx] == 0).all()
    assert load(p["depth"])[sy, sx].max() <= 30            # void is 0; the blur bleeds in a little (water is 51)
    pv = np.asarray(Image.open(guides.render_preview(lay, None, tmp_path / "p.png")))
    ok = (sx > 200) | (sy > 40)                            # skip the title box
    assert (pv[sy[ok], sx[ok]] == guides.BG).all()


def _all_edge_walls(grid, reverse):
    seen, out = set(), []
    for c, r in grid.cells():
        for p, p2, other in grid.edges(c, r):
            key = tuple(sorted((tuple(round(v, 3) for v in p), tuple(round(v, 3) for v in p2))))
            if key in seen:
                continue
            seen.add(key)
            a, b = (p2, p) if reverse else (p, p2)
            out.append((wall(a, b), other is None))
    return out


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
@pytest.mark.parametrize("px", [50, 70, 97])
def test_walls_are_centred_on_edges_in_both_directions(tmp_path, gtype, px):
    lay0 = make_layout(5, 4, px, gtype)
    grid = lay0.grid
    masks = []
    for rev in (False, True):
        edges = _all_edge_walls(grid, rev)
        lay = make_layout(5, 4, px, gtype, walls=[w for w, _ in edges])
        masks.append(load(guides.render_guides(lay, None, tmp_path / str(rev))["wallmask"]))
    assert (masks[0] == masks[1]).all()                  # direction makes no difference
    mask = masks[0]
    h, w = mask.shape
    offs = np.arange(-6, 6.01, 0.25)
    worst, where = 0.0, None
    for wl, border in _all_edge_walls(grid, False):
        (ax, ay), (bx, by) = wl["a"], wl["b"]
        length = np.hypot(bx - ax, by - ay)
        nx, ny = -(by - ay) / length, (bx - ax) / length
        for t in (0.2, 0.35, 0.5, 0.65, 0.8):
            sx, sy = ax + (bx - ax) * t, ay + (by - ay) * t
            xs, ys = np.floor(sx + offs * nx).astype(int), np.floor(sy + offs * ny).astype(int)
            inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            hit = np.zeros(len(offs), bool)
            hit[inside] = mask[ys[inside], xs[inside]] == 255
            assert (hit.any() if border else hit[np.argmin(abs(offs))]), (gtype, px, wl)
            if not border:
                m_ = abs(offs[hit].mean())
                if m_ > worst:
                    worst, where = m_, (wl, t)
    assert worst <= 0.75, (worst, where)


@pytest.mark.parametrize("px", [50, 70, 97])
def test_border_walls_are_symmetric(tmp_path, px):
    cols, rows = 6, 4
    W, H = cols * px, rows * px
    walls = [wall((0, 0), (W, 0)), wall((W, 0), (W, H)), wall((W, H), (0, H)), wall((0, H), (0, 0))]
    lay = make_layout(cols, rows, px, walls=walls)
    m = load(guides.render_guides(lay, None, tmp_path)["wallmask"]) == 255
    mx, my = W // 2 + 7, H // 2 + 7
    top, bottom = int(m[:, mx].argmax()), int(m[::-1, mx].argmax())
    left, right = int(m[my, :].argmax()), int(m[my, ::-1].argmax())
    assert top == bottom == left == right == 0
    t, b = int(m[:, mx][: H // 2].sum()), int(m[:, mx][H // 2:].sum())
    l, r = int(m[my, : W // 2].sum()), int(m[my, W // 2:].sum())
    if guides.line_width(px) % 2 == 0:
        assert t == b == l == r == guides.line_width(px) // 2
    else:                                   # an odd width cannot be centred on a pixel boundary: one pixel apart
        assert max(t, b, l, r) - min(t, b, l, r) <= 1


def test_seg_colours_are_far_apart():
    mats = layout.materials()
    cols = {m: rgb(v["seg_color"]) for m, v in mats.items() if m != "void"}
    names = list(cols)
    exempt = {frozenset(('wall-mass', 'road'))}   # ADE20K wall and road greys are 20 apart; the classes' meaning wins
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if frozenset((a, b)) in exempt:
                continue
            dist = sum((x - y) ** 2 for x, y in zip(cols[a], cols[b])) ** 0.5
            assert dist >= 40, (a, b, dist)


def test_preview_handles_unicode_labels_and_clips_them(tmp_path):
    props = [{"id": "p1", "kind": "crate", "label": "Mesa larga ñ 墓地 with a very long name", "x": 0, "y": 0,
              "w": 40, "h": 30, "rot_deg": 0, "asset": None}]
    lay = make_layout(name="Café Éléphant", props=props)
    lay.data["levels"][0]["name"] = "Café Éléphant"
    out = guides.render_preview(lay, None, tmp_path / "u.png")
    assert Image.open(out).size == lay.grid.size_px


def test_preview_title_not_repeated(tmp_path, monkeypatch):
    seen = []
    orig = guides.ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        seen.append(text)
        return orig(self, xy, text, *a, **k)

    monkeypatch.setattr(guides.ImageDraw.ImageDraw, "text", spy)
    lay = make_layout(name="Marsh")
    lay.data["levels"][0]["name"] = "Marsh"
    guides.render_preview(lay, None, tmp_path / "t.png")
    assert "Marsh" in seen and "Marsh - Marsh" not in seen


def test_colour_plate_holds_interior_walls_dark_and_doors_windows_distinct(tmp_path):
    mats = layout.materials()
    wall_rgb = rgb(mats["wall-mass"]["guide_color"])
    walls = [wall((210, 0), (210, 280)), wall((0, 140), (140, 140), "secret"),
             wall((280, 70), (350, 70), "door"), wall((280, 210), (350, 210), "window")]
    lay = make_layout(walls=walls)
    paths = guides.render_guides(lay, "L1", tmp_path)
    plate = load(paths["colour"]).astype(int)
    floor = np.array(rgb(mats["stone-floor"]["guide_color"]))
    # interior wall between two floor rooms: dark, and far from the floor tone
    assert np.abs(plate[100, 210] - np.array(wall_rgb)).max() <= 4
    assert plate[100, 210].sum() < floor.sum() / 2
    assert np.abs(plate[140, 70] - np.array(wall_rgb)).max() <= 4          # secret
    assert tuple(plate[70, 315]) == (110, 80, 50)                          # door
    assert tuple(plate[210, 315]) == (200, 200, 190)                       # window
    # the segmentation wall strokes are unchanged: still the floor segment colour
    seg = load(paths["seg"])
    assert tuple(seg[100, 210]) == rgb(mats["stone-floor"]["seg_color"])


def test_roof_guides_hold_only_the_footprint_outline(tmp_path):
    lay = make_layout(cols=6, rows=4)
    lay.data["legend"]["roof"] = "^"
    lay.data["legend"]["void"] = "_"
    lay.data["levels"].append({"id": "roof", "name": "Roof", "elevation_ft": 20,
                               "cells": ["^^^^__", "^^^^__", "^^^^__", "______"],
                               "walls": [wall((140, 0), (140, 210))], "lights": [], "regions": [], "props": []})
    paths = guides.render_guides(lay, "roof", tmp_path)
    lines, mask = load(paths["lines"]), load(paths["wallmask"])
    for img in (lines, mask):
        assert img[100, 140] == 0 and img[100, 70] == 0 and img[100, 210] == 0   # no interior wall
        assert img[100, 279] == 255 or img[100, 280] == 255                      # east boundary at x=280
        assert img[0, 100] == 255 or img[1, 100] == 255                          # top boundary
    plate = load(paths["colour"]).astype(int)
    edge = plate[100, 270:280]                                                   # just inside the east boundary
    assert edge.min() > 50 and edge.max(axis=1).min() > 50
    assert plate[100, 140].min() > 50                                            # no dark stroke inside the roof


@pytest.mark.parametrize("gtype", ["hex-flat", "hex-pointy"])
def test_hex_plate_has_walls_drawn_in_and_roof_outline_only(tmp_path, gtype):
    mats = layout.materials()
    wall_rgb = np.array(rgb(mats["wall-mass"]["guide_color"]))
    lay = make_layout(cols=6, rows=4, px=70, gtype=gtype)
    grid = lay.grid
    (ax, ay), (bx, by), _ = next(e for e in grid.edges(1, 1) if e[2] is not None)  # an edge inside the future roof
    lay.data["levels"][0]["walls"] = [wall((ax, ay), (bx, by))]
    paths = guides.render_guides(lay, "L1", tmp_path / "g")
    plate = load(paths["colour"]).astype(int)
    mx, my = int((ax + bx) / 2), int((ay + by) / 2)
    assert np.abs(plate[my, mx] - wall_rgb).max() <= 4          # the wall midpoint is wall-coloured

    lay.data["legend"]["roof"] = "^"
    lay.data["legend"]["void"] = "_"
    lay.data["levels"].append({"id": "roof", "name": "Roof", "elevation_ft": 20,
                               "cells": ["^^^___", "^^^___", "^^^___", "______"],
                               "walls": [wall((ax, ay), (bx, by))], "lights": [], "regions": [], "props": []})
    rp = guides.render_guides(lay, "roof", tmp_path / "r")
    lines = load(rp["lines"])
    assert lines.max() == 255                                   # the footprint outline is drawn
    assert lines[my, mx] == 0                                   # the interior wall is not
    assert load(rp["colour"]).astype(int)[my, mx].min() > 50    # and the plate has no dark rim there


def test_plate_leaves_the_stroke_off_walls_that_face_void(tmp_path):
    # A dark stroke between near-black void and a lit cell merges with the void; the paint then draws a wide rim
    # inside the line and the painted edge moves off the wall (plan 7 outdoor: check 4.8 -> 1.3).
    mats = layout.materials()
    wall_rgb = np.array(rgb(mats["wall-mass"]["guide_color"]))
    cells = ["..__..", "..__..", "..__..", "..__.."]
    walls = [wall((140, 0), (140, 280)),                       # floor | void
             wall((350, 0), (350, 140)),                       # floor | floor: kept
             wall((140, 210), (140, 280), "door")]            # a door on a void-sided line is still drawn
    lay = make_layout(cells=cells, walls=walls)
    plate = load(guides.render_guides(lay, "L1", tmp_path)["colour"]).astype(int)
    near = lambda y, x: np.abs(plate[y, x] - wall_rgb).max() <= 4
    assert not near(70, 140) and not near(70, 139) and not near(70, 141)   # the void-sided wall has no stroke
    assert near(70, 350)                                                   # the floor-floor wall keeps it
    assert tuple(plate[245, 139]) == (110, 80, 50)                         # the door stays


@pytest.mark.parametrize("gtype", ["hex-flat", "hex-pointy"])
def test_plate_hex_perimeter_walls_have_no_stroke_but_inner_ones_do(tmp_path, gtype):
    mats = layout.materials()
    wall_rgb = np.array(rgb(mats["wall-mass"]["guide_color"]))
    lay = make_layout(cols=6, rows=4, px=70, gtype=gtype)
    grid = lay.grid
    inner = next(e for e in grid.edges(2, 1) if e[2] is not None)          # shared by two cells
    outer = next(e for e in grid.edges(0, 0) if e[2] is None)              # on the map's edge
    ends = lambda e: ((e[0][0] + e[1][0]) / 2, (e[0][1] + e[1][1]) / 2)
    lay.data["levels"][0]["walls"] = [wall(inner[0], inner[1]), wall(outer[0], outer[1])]
    plate = load(guides.render_guides(lay, "L1", tmp_path)["colour"]).astype(int)
    ix, iy = map(int, ends(inner))
    ox, oy = map(int, ends(outer))
    assert np.abs(plate[iy, ix] - wall_rgb).max() <= 4
    patch = plate[max(0, oy - 1):oy + 2, max(0, ox - 1):ox + 2].reshape(-1, 3)
    assert (np.abs(patch - wall_rgb).max(axis=1) > 4).all()


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_plate_strokes_only_the_lit_part_of_a_run_that_is_part_void(tmp_path, gtype):
    # One long wall (a merged run): between two lit cells in the top rows, with void beside it in the bottom rows.
    mats = layout.materials()
    wall_rgb = np.array(rgb(mats["wall-mass"]["guide_color"]))
    cells = [".." * 3, "." * 6, "_" * 6, "_" * 6]
    lay = make_layout(cols=6, rows=4, px=70, gtype=gtype, cells=cells, walls=[wall((105, 5), (105, 255))])
    plate = load(guides.render_guides(lay, "L1", tmp_path)["colour"]).astype(int)
    dark = lambda y: np.abs(plate[y, 105] - wall_rgb).max() <= 4
    assert dark(30) and dark(60)                 # lit on both sides: stroked
    assert not dark(200) and not dark(245)       # void beside it: not stroked


def test_interior_walls_are_drawn_wider_in_plate_and_lines_but_not_the_mask(tmp_path):
    # A wall with floor on both sides exists only as a stroke: at the plain width the paint turned it into a plank
    # seam (plan 8 house check), so plate and lines draw it INTERIOR_WALL_SCALE times as wide. A wall against solid
    # rock (wall-mass) keeps the plain width, and the wall mask (the check's band) is never widened.
    mats = layout.materials()
    wall_rgb = np.array(rgb(mats["wall-mass"]["guide_color"]))
    cells = ["..##..", "..##..", "......", "......"]
    walls = [wall((140, 0), (140, 140)),        # floor | wall-mass: plain
             wall((350, 140), (350, 280))]      # floor | floor: interior
    lay = make_layout(cells=cells, walls=walls)
    p = guides.render_guides(lay, "L1", tmp_path)
    w = guides.line_width(70)
    lines, mask = load(p["lines"]), load(p["wallmask"])
    plate = load(p["colour"]).astype(int)
    assert int((lines[70, 120:160] == 255).sum()) == w
    assert int((lines[210, 330:370] == 255).sum()) == w * guides.INTERIOR_WALL_SCALE
    assert int((mask[210, 330:370] == 255).sum()) == w
    dark = (np.abs(plate[210, 330:370] - wall_rgb).max(axis=1) <= 4).sum()
    assert dark == w * guides.INTERIOR_WALL_SCALE


def test_interior_width_skips_void_and_solid_sides_and_secret_doors_widen_too(tmp_path):
    cells = ["..__..", "..__..", "......", "......"]
    walls = [wall((140, 0), (140, 140)),              # floor | void: plain in lines, no plate stroke
             wall((350, 140), (350, 280), "secret"),  # floor | floor secret door: widened, grey 96
             wall((140, 140), (140, 280), "door")]    # doors are never widened
    lay = make_layout(cells=cells, walls=walls)
    lines = load(guides.render_guides(lay, "L1", tmp_path)["lines"])
    w = guides.line_width(70)
    assert int((lines[70, 120:160] == 255).sum()) == w
    assert int((lines[210, 330:370] == 96).sum()) == w * guides.INTERIOR_WALL_SCALE
    assert int((lines[210, 120:160] == 160).sum()) == w
