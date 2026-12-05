import gc
import io
import json
import time
import warnings

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

import tabletop
from tmaps import check, guides, layout, walls as walls_mod
from tmaps.grid import Grid

LEGEND = {"stone-floor": ".", "wall-mass": "#", "water": "~", "void": "_", "grass": ","}


@pytest.fixture(autouse=True)
def judge_hex_pointy(monkeypatch):
    """Real hex-pointy paint is not judged (JUDGE_HEX_POINTY is off); synthetic art still exercises its scoring."""
    monkeypatch.setattr(check, "JUDGE_HEX_POINTY", True)


def build(gtype="square", px=70, cols=14, rows=10, offset="odd", extra=(), lights=(), levels=1):
    """Two rooms inside a solid block, with merged walls; `extra` walls are appended."""
    cells = ["#" * cols for _ in range(rows)]
    for r in range(2, rows - 2):
        cells[r] = "#" * 2 + "." * (cols // 2 - 3) + "#" * 2 + "." * (cols - cols // 2 - 3) + "#" * 2
    data = {"version": 1, "name": "Check map",
            "grid": {"type": gtype, "px": px, "cols": cols, "rows": rows, "offset": offset},
            "legend": dict(LEGEND), "levels": []}
    g = Grid(gtype, px, cols, rows, offset)
    ws = [dict(w) for w in walls_mod.walls_from_cells(g, cells, LEGEND, layout.materials())] + [dict(w) for w in extra]
    for i in range(levels):
        data["levels"].append({"id": f"L{i + 1}", "name": f"Level {i + 1}", "elevation_ft": 10 * i,
                               "cells": list(cells), "walls": [dict(w) for w in ws], "lights": list(lights),
                               "regions": [], "props": []})
    lay = layout.Layout(data)
    assert layout.errors_of(layout.validate(lay)) == []
    return lay


def paint_like(lay, tmp_path, shift=(0, 0), seed=1, flat=False, texture=0):
    """Synthetic painted art from the layout's own lines.png: blur, noise, a mid-grey floor."""
    w, h = lay.grid.size_px
    if flat:
        arr = np.full((h, w), 128, dtype=np.uint8)
    else:
        lines = guides.render_guides(lay, None, tmp_path / "g")["lines"]
        im = Image.open(lines).filter(ImageFilter.GaussianBlur(1.5))
        base = 90.0 + 0.55 * np.asarray(im, dtype=np.float32)
        if shift != (0, 0):
            base = np.roll(base, (shift[1], shift[0]), axis=(0, 1))
        rng = np.random.default_rng(seed)
        if texture:   # strong random blocks everywhere: edges all over the art, not only at the walls
            blocks = rng.integers(0, texture, size=(h // 5 + 1, w // 5 + 1)).astype(np.float32)
            base = base + np.kron(blocks, np.ones((5, 5), dtype=np.float32))[:h, :w]
        arr = np.clip(base + rng.normal(0, 5, base.shape), 0, 255).astype(np.uint8)
    p = tmp_path / ("flat.png" if flat else f"art_{shift[0]}_{shift[1]}_{texture}.png")
    Image.fromarray(arr, "L").convert("RGB").save(p)
    return p


def run(lay, art, **kw):
    return check.check(lay, art, **kw)


def test_blurred_noisy_lines_pass(tmp_path):
    lay = build()
    res = run(lay, paint_like(lay, tmp_path))
    assert res.size_ok and res.ok
    assert res.wall_score >= 3


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_every_grid_passes_and_a_half_cell_shift_fails(tmp_path, gtype):
    lay = build(gtype, px=60)
    good = run(lay, paint_like(lay, tmp_path))
    half = lay.grid.px // 2
    shifted = run(lay, paint_like(lay, tmp_path, shift=(half, half)))
    flat = run(lay, paint_like(lay, tmp_path, flat=True))
    tex_good = run(lay, paint_like(lay, tmp_path, texture=40))
    tex_shift = run(lay, paint_like(lay, tmp_path, shift=(half, half), texture=40))
    print(gtype, "pass", round(good.wall_score, 2), "shifted", round(shifted.wall_score, 2),
          "flat", round(flat.wall_score, 2), "tex pass", round(tex_good.wall_score, 2),
          "tex shifted", round(tex_shift.wall_score, 2))
    assert good.ok and good.wall_score >= 2 * shifted.wall_score
    assert not shifted.ok and shifted.wall_score * 2 <= good.wall_score
    assert not flat.ok and flat.wall_score == 1.0 and len(flat.weak_segments) == len(flat.wall_scores_by_segment) > 0
    assert tex_good.ok and not tex_shift.ok
    assert tex_shift.wall_score * 2 <= tex_good.wall_score


def test_wrong_size_fails_with_both_sizes(tmp_path):
    lay = build()
    Image.new("RGB", (100, 50), (9, 9, 9)).save(tmp_path / "small.png")
    res = run(lay, tmp_path / "small.png")
    assert not res.ok and not res.size_ok and res.wall_score is None
    w, h = lay.grid.size_px
    assert any("100x50" in n and f"{w}x{h}" in n for n in res.notes)


def test_doors_are_scored_apart_and_do_not_count(tmp_path):
    door = {"a": [140, 280], "b": [210, 280], "kind": "door", "open": False}
    lay = build(extra=[door])
    art = paint_like(lay, tmp_path)
    res = run(lay, art)
    assert res.door_score is not None and res.window_score is None
    door_idx = len(lay.levels[0]["walls"]) - 1
    assert door_idx not in res.wall_scores_by_segment
    assert any("doors" in n for n in res.notes)
    # a door painted as a gap (erased from the art) does not hurt the wall score
    arr = np.asarray(Image.open(art)).copy()
    arr[270:291, 140:211] = 90
    Image.fromarray(arr).save(tmp_path / "gap.png")
    assert run(lay, tmp_path / "gap.png").ok


def test_border_segments_are_excluded(tmp_path):
    lay = build()
    w, h = lay.grid.size_px
    ws = lay.levels[0]["walls"]
    n0 = len(ws)
    ws.append({"a": [0, 0], "b": [w, 0], "kind": "wall", "open": False})        # on the top edge
    ws.append({"a": [w, 0], "b": [w, h], "kind": "wall", "open": False})        # on the right edge
    res = run(lay, paint_like(lay, tmp_path, flat=True))
    assert any("2 wall segments on the map border" in n for n in res.notes)
    assert n0 in range(len(ws)) and n0 not in res.wall_scores_by_segment and n0 + 1 not in res.wall_scores_by_segment
    assert len(res.wall_scores_by_segment) == n0


def test_flat_art_fails_without_dividing_by_zero(tmp_path):
    lay = build()
    with np.errstate(all="raise"):
        res = run(lay, paint_like(lay, tmp_path, flat=True))
    assert not res.ok and res.size_ok and res.wall_score == 1.0
    assert all(v == 1.0 for v in res.wall_scores_by_segment.values())
    assert res.weak_segments   # 1.0 is below the weak line: flat art gives no evidence for any wall


def test_no_counted_segments_passes_on_size(tmp_path):
    lay = build()
    lay.levels[0]["walls"] = [{"a": [140, 280], "b": [210, 280], "kind": "terrain", "open": False}]
    art = tmp_path / "a.png"
    Image.new("RGB", lay.grid.size_px, (50, 50, 50)).save(art)
    res = run(lay, art)
    assert res.ok and res.wall_score is None and any("size alone" in n for n in res.notes)


def test_weak_segment_is_listed(tmp_path):
    lay = build()
    art = paint_like(lay, tmp_path)
    arr = np.asarray(Image.open(art)).copy()
    ws = lay.levels[0]["walls"]
    i = next(k for k, w in enumerate(ws) if w["a"][0] == w["b"][0] and 100 < w["a"][0] < 800
             and w["a"][1] > 0 and w["b"][1] < 690)
    x = int(ws[i]["a"][0])
    y0, y1 = sorted((int(ws[i]["a"][1]), int(ws[i]["b"][1])))
    arr[y0 - 2:y1 + 2, x - 14:x + 15] = 90      # wipe that wall from the art
    Image.fromarray(arr).save(tmp_path / "weak.png")
    res = run(lay, tmp_path / "weak.png")
    assert i in res.weak_segments and res.wall_scores_by_segment[i] < check.WEAK_SEGMENT_SCORE
    assert res.wall_score >= check.WALL_PASS_SCORE   # one erased wall does not sink the median
    lengths = {k: abs(w["b"][0] - w["a"][0]) + abs(w["b"][1] - w["a"][1]) for k, w in enumerate(ws)
               if k in res.wall_scores_by_segment}
    assert res.weak_fraction == pytest.approx(lengths[i] / sum(lengths.values()))   # ... but its length counts


# ---- overlay ----------------------------------------------------------------------------------

def test_overlay_has_red_walls_green_doors_and_lights(tmp_path):
    door = {"a": [140, 280], "b": [210, 280], "kind": "door", "open": False}
    lay = build(extra=[door], lights=[{"x": 230, "y": 250, "radius_px": 90, "color": "#ffd84a", "intensity": 0.8}])
    art = paint_like(lay, tmp_path)
    out = check.overlay(lay, art, tmp_path / "o" / "ov.png")
    im = np.asarray(Image.open(out))
    assert im.shape[:2][::-1] == lay.grid.size_px
    ws = lay.levels[0]["walls"]
    seen = 0
    for w in ws[:-1]:
        mx, my = (w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2
        if w["a"][0] == w["b"][0] or w["a"][1] == w["b"][1]:
            if 0 < mx < im.shape[1] - 1 and 0 < my < im.shape[0] - 1:
                assert tuple(im[int(my), int(mx)]) == (255, 0, 0), (w, im[int(my), int(mx)])
                seen += 1
    assert seen > 4
    assert tuple(im[250, 230]) == (255, 214, 0)   # the light's centre dot
    assert tuple(im[280, 175]) == (0, 255, 0)
    assert not list((tmp_path / "o").glob("*.tmp"))


def test_overlay_marks_weak_segments_orange(tmp_path):
    lay = build()
    out = check.overlay(lay, paint_like(lay, tmp_path, flat=True), tmp_path / "ov.png")
    im = np.asarray(Image.open(out)).reshape(-1, 3)
    assert ((im == (255, 140, 0)).all(axis=1)).any()


# ---- art lookup and CLI -----------------------------------------------------------------------

def save_layout(lay, path):
    layout.save(lay, path)
    return str(path)


def test_cli_json_keys_and_exit_codes(tmp_path, capsys):
    lay = build()
    lp = save_layout(lay, tmp_path / "L.json")
    good = paint_like(lay, tmp_path)
    assert tabletop.main(["check", lp, "--art", str(good), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == {"ok", "size_ok", "wall_score", "weak_segments", "weak_fraction", "door_score",
                         "window_score", "notes", "walls_judged"}
    assert data["ok"] is True and data["walls_judged"] is True
    flat = paint_like(lay, tmp_path, flat=True)
    assert tabletop.main(["check", lp, "--art", str(flat), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert tabletop.main(["check", lp, "--art", str(flat)]) == 1
    out = capsys.readouterr().out
    assert "weak segments:" in out and "check: failed" in out


def test_cli_finds_art_through_the_levels_map(tmp_path, capsys):
    lay = build(levels=2)
    art = paint_like(lay, tmp_path)
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "l2.png").write_bytes(art.read_bytes())
    lay.levels[1]["map"] = "maps/l2.png"
    lp = save_layout(lay, tmp_path / "L.json")
    assert tabletop.main(["check", lp, "--level", "L2"]) == 0
    capsys.readouterr()
    assert tabletop.main(["check", lp, "--level", "L1"]) == 1
    assert "no painted map for level L1: run paint or pass --art" in capsys.readouterr().out


def test_cli_first_level_falls_back_to_art_map(tmp_path, capsys):
    lay = build()
    art = paint_like(lay, tmp_path)
    lay.data["art"] = {"map": art.name, "layers": []}
    lp = save_layout(lay, tmp_path / "L.json")
    assert tabletop.main(["check", lp]) == 0


def test_cli_missing_art_exits_1(tmp_path, capsys):
    lp = save_layout(build(), tmp_path / "L.json")
    assert tabletop.main(["check", lp]) == 1
    assert "no painted map for level L1: run paint or pass --art" in capsys.readouterr().out
    assert tabletop.main(["overlay", lp, "--out", str(tmp_path / "o.png")]) == 1
    assert tabletop.main(["check", lp, "--art", str(tmp_path / "nope.png")]) == 1


def test_cli_unknown_level_exits_1(tmp_path, capsys):
    lp = save_layout(build(), tmp_path / "L.json")
    assert tabletop.main(["check", lp, "--level", "ZZ", "--art", "x.png"]) == 1
    assert "unknown level" in capsys.readouterr().out


def test_cli_overlay_prints_output(tmp_path, capsys):
    lay = build()
    lp = save_layout(lay, tmp_path / "L.json")
    art = paint_like(lay, tmp_path)
    out = tmp_path / "ov.png"
    assert tabletop.main(["overlay", lp, "--art", str(art), "--out", str(out)]) == 0
    assert f"output {out.resolve()}" in capsys.readouterr().out
    assert out.is_file()


def test_big_map_checks_in_time(tmp_path):
    cols, rows, px = 60, 40, 140
    cells = ["#" * cols] + ["#" + "." * (cols - 2) + "#" for _ in range(rows - 2)] + ["#" * cols]
    g = Grid("square", px, cols, rows)
    ws = [dict(w) for w in walls_mod.walls_from_cells(g, cells, LEGEND, layout.materials())]
    for i in range(1, 59):   # many interior walls so sampling is exercised
        ws.append({"a": [px * i, px * 2], "b": [px * i, px * 38], "kind": "wall", "open": False})
    data = {"version": 1, "name": "Big", "grid": {"type": "square", "px": px, "cols": cols, "rows": rows},
            "legend": dict(LEGEND), "levels": [{"id": "L1", "name": "L1", "elevation_ft": 0, "cells": cells,
                                                "walls": ws, "lights": [], "regions": [], "props": []}]}
    lay = layout.Layout(data)
    w, h = g.size_px
    rng = np.random.default_rng(0)
    arr = rng.integers(60, 120, size=(h, w), dtype=np.uint8)
    p = tmp_path / "big.png"
    Image.fromarray(arr, "L").save(p, compress_level=1)
    t = time.perf_counter()
    res = check.check(lay, p)
    dt = time.perf_counter() - t
    print("big check seconds", round(dt, 2))
    assert res.size_ok and dt < 10


# ---- fix round 1: soft, thick, one-sided, wide-mode art, partial shifts, errors ----------------

GRIDS = ["square", "hex-flat", "hex-pointy"]


def painted(lay, tmp_path, name="m.png", style="line", mult=1, contrast=140, blur=1.5, shift=0, left=0.0,
            tex=False, mode="L", seed=1):
    """Synthetic paint drawn from the layout's own walls: `line` (a wall stroke, `mult` x the guide width) or `mass`
    (wall-mass cells dark: a step edge on the wall), blurred, with noise, optional block texture + JPEG."""
    w, h = lay.grid.size_px
    px = lay.grid.px
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    if style == "mass":
        chars = lay.chars()
        for r, row in enumerate(lay.levels[0]["cells"]):
            for c, ch in enumerate(row):
                if chars[ch] == "wall-mass":
                    d.polygon([guides._pt(p) for p in lay.grid.polygon(c, r)], fill=255, outline=255)
    else:
        for wl in lay.levels[0]["walls"]:
            if wl["kind"] == "wall":
                guides.stroke(d, guides._pt(wl["a"]), guides._pt(wl["b"]), 255, guides.line_width(px) * mult)
    base = 100.0 + contrast * np.asarray(img.filter(ImageFilter.GaussianBlur(blur)), np.float32) / 255.0
    if shift:
        base = np.roll(base, (shift, shift), axis=(0, 1))
    if left:
        moved = np.roll(base, (px // 2, px // 2), axis=(0, 1))
        k = int(w * left)
        base = np.concatenate([moved[:, :k], base[:, k:]], axis=1)
    rng = np.random.default_rng(seed)
    if tex:
        blocks = rng.integers(0, 20, size=(h // 5 + 1, w // 5 + 1)).astype(np.float32)
        base = base + np.kron(blocks, np.ones((5, 5), np.float32))[:h, :w]
    base = np.clip(base + rng.normal(0, 5, base.shape), 0, 255)
    out = Image.fromarray(base.astype(np.uint8), "L")
    if tex:
        buf = io.BytesIO()
        out.convert("RGB").save(buf, "JPEG", quality=60)
        buf.seek(0)
        out = Image.open(buf).convert("L")
    path = tmp_path / name
    if mode == "L":
        out.save(path)
    elif mode == "RGBA":
        out.convert("RGBA").save(path)
    elif mode == "RGB":
        out.convert("RGB").save(path)
    elif mode == "I;16":
        Image.fromarray(np.asarray(out).astype(np.uint16) * 257).save(path)
    elif mode == "I":
        Image.fromarray(np.asarray(out).astype(np.int32) * 100, "I").save(path, format="TIFF")
    elif mode == "F":
        Image.fromarray(np.asarray(out).astype(np.float32) * 0.5, "F").save(path, format="TIFF")
    elif mode == "1":
        out.convert("1").save(path)
    return path


def lay16(gtype, px=70):
    return build(gtype, px=px, cols=16, rows=12)


@pytest.mark.parametrize("gtype", GRIDS)
def test_soft_aligned_art_passes_and_half_cell_fails(tmp_path, gtype):
    lay = lay16(gtype)
    good = run(lay, painted(lay, tmp_path, contrast=35, blur=3, tex=True))
    half = run(lay, painted(lay, tmp_path, contrast=35, blur=3, tex=True, shift=lay.grid.px // 2))
    print(gtype, "soft tex aligned", round(good.wall_score, 2), "half", round(half.wall_score, 2))
    assert good.ok, good.notes
    assert not half.ok and half.wall_score < good.wall_score * 0.6


@pytest.mark.parametrize("gtype", GRIDS)
@pytest.mark.parametrize("mult", [2, 3, 5])
def test_thick_aligned_walls_pass(tmp_path, gtype, mult):
    lay = lay16(gtype)
    res = run(lay, painted(lay, tmp_path, mult=mult, tex=True))
    assert res.ok, (mult, res.wall_score, res.notes)


@pytest.mark.parametrize("gtype", GRIDS)
def test_one_sided_wall_at_a_mass_edge_passes(tmp_path, gtype):
    lay = lay16(gtype)
    res = run(lay, painted(lay, tmp_path, style="mass", contrast=100, tex=True))
    assert res.ok and res.wall_score > 5


@pytest.mark.parametrize("gtype", GRIDS)
def test_a_tenth_of_a_cell_passes_and_half_a_cell_fails(tmp_path, gtype):
    lay = lay16(gtype)
    px = lay.grid.px
    assert run(lay, painted(lay, tmp_path, shift=px // 10)).ok
    assert not run(lay, painted(lay, tmp_path, shift=px // 2)).ok


@pytest.mark.parametrize("gtype", GRIDS)
def test_left_45_percent_shifted_half_a_cell_fails_on_the_weak_fraction(tmp_path, gtype):
    lay = lay16(gtype)
    res = run(lay, painted(lay, tmp_path, left=0.45))
    assert not res.ok
    assert res.weak_fraction > check.MAX_WEAK_FRACTION
    assert any("weak fraction" in n for n in res.notes)


def test_aligned_art_has_a_small_weak_fraction_and_it_is_reported(tmp_path, capsys):
    lay = lay16("hex-flat")
    res = run(lay, painted(lay, tmp_path, tex=True))
    assert res.ok and res.weak_fraction <= 0.05
    lp = save_layout(lay, tmp_path / "L.json")
    assert tabletop.main(["check", lp, "--art", str(tmp_path / "m.png"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["weak_fraction"] <= 0.05


@pytest.mark.parametrize("mode", ["I;16", "I", "F", "RGBA", "RGB", "L"])
def test_every_pixel_mode_scores_like_8_bit(tmp_path, mode):
    lay = lay16("square")
    ref = run(lay, painted(lay, tmp_path, name="ref.png", mode="L"))
    res = run(lay, painted(lay, tmp_path, name="m.tif" if mode in ("F", "I") else "m.png", mode=mode))
    assert res.ok, (mode, res.wall_score, res.notes)
    assert res.wall_score == pytest.approx(ref.wall_score, rel=0.05)


def test_one_bit_art_gets_a_note(tmp_path):
    lay = lay16("square")
    res = run(lay, painted(lay, tmp_path, mode="1"))
    assert any("1-bit" in n for n in res.notes)


def test_very_faint_art_says_too_faint(tmp_path):
    lay = lay16("square")
    res = run(lay, painted(lay, tmp_path, contrast=3, blur=3))
    assert not res.ok and any("too faint" in n for n in res.notes)
    assert not any("too faint" in n for n in run(lay, painted(lay, tmp_path, name="s.png", shift=35)).notes)


def test_terrain_exclusions_are_counted_in_notes(tmp_path):
    lay = build()
    lay.levels[0]["walls"] += [{"a": [140, 280], "b": [210, 280], "kind": "terrain", "open": False},
                               {"a": [210, 280], "b": [280, 280], "kind": "terrain", "open": False}]
    res = run(lay, paint_like(lay, tmp_path))
    assert any("2 terrain segments not scored" in n for n in res.notes)


@pytest.mark.parametrize("gtype", GRIDS)
def test_overlay_draws_walls_on_every_grid(tmp_path, gtype):
    lay = lay16(gtype)
    art = painted(lay, tmp_path)
    out = check.overlay(lay, art, tmp_path / "ov.png")
    im = np.asarray(Image.open(out))
    assert im.shape[:2][::-1] == lay.grid.size_px
    red = (im == (255, 0, 0)).all(axis=2)
    hits = 0
    for wl in lay.levels[0]["walls"]:
        (ax, ay), (bx, by) = wl["a"], wl["b"]
        if min(ax, bx) < 2 or max(ax, bx) > im.shape[1] - 3 or min(ay, by) < 2 or max(ay, by) > im.shape[0] - 3:
            continue
        x, y = int((ax + bx) / 2), int((ay + by) / 2)
        hits += int(red[y - 1:y + 2, x - 1:x + 2].any())
    assert hits == sum(1 for wl in lay.levels[0]["walls"]
                       if 2 <= min(wl["a"][0], wl["b"][0]) and max(wl["a"][0], wl["b"][0]) <= im.shape[1] - 3
                       and 2 <= min(wl["a"][1], wl["b"][1]) and max(wl["a"][1], wl["b"][1]) <= im.shape[0] - 3) > 5


def test_overlay_on_wrong_size_art_writes_then_exits_1(tmp_path, capsys):
    lay = build()
    lp = save_layout(lay, tmp_path / "L.json")
    Image.new("RGB", (100, 50), (9, 9, 9)).save(tmp_path / "small.png")
    out = tmp_path / "ov.png"
    assert tabletop.main(["overlay", lp, "--art", str(tmp_path / "small.png"), "--out", str(out)]) == 1
    text = capsys.readouterr().out
    assert out.is_file() and "art is 100x50 but the grid needs" in text


def test_json_error_paths_print_json(tmp_path, capsys):
    lp = save_layout(build(), tmp_path / "L.json")
    for argv in (["check", lp, "--json"], ["check", lp, "--json", "--level", "ZZ", "--art", "x.png"],
                 ["check", lp, "--json", "--art", str(tmp_path / "nope.png")],
                 ["check", str(tmp_path / "missing.json"), "--json"]):
        assert tabletop.main(argv) == 1
        data = json.loads(capsys.readouterr().out)
        assert data["ok"] is False and data["error"]


def test_missing_art_message_has_no_errno_and_one_path(tmp_path, capsys):
    lp = save_layout(build(), tmp_path / "L.json")
    gone = tmp_path / "nope.png"
    assert tabletop.main(["check", lp, "--art", str(gone)]) == 1
    text = capsys.readouterr().out
    assert "Errno" not in text and text.count(str(gone)) == 1


def test_huge_art_is_a_clean_failure_and_pillow_cap_is_restored(tmp_path, monkeypatch):
    lay = build()
    art = tmp_path / "a.png"
    Image.new("L", lay.grid.size_px, 90).save(art)
    before = Image.MAX_IMAGE_PIXELS
    monkeypatch.setattr(check, "MAX_ART_PIXELS", 1000)
    with pytest.raises(check.CheckError, match="200 MP"):
        run(lay, art)
    assert Image.MAX_IMAGE_PIXELS == before

    def bomb(*a, **k):
        raise Image.DecompressionBombError("too big")
    monkeypatch.setattr(Image, "open", bomb)
    with pytest.raises(check.CheckError, match="too large"):
        run(lay, art)
    assert Image.MAX_IMAGE_PIXELS == before


def test_wrong_size_check_closes_the_file(tmp_path):
    lay = build()
    Image.new("RGB", (100, 50), (9, 9, 9)).save(tmp_path / "small.png")
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        run(lay, tmp_path / "small.png")
        gc.collect()


@pytest.mark.parametrize("gtype", GRIDS)
def test_big_map_scores_aligned_art_in_time(tmp_path, gtype):
    """60x40 cells at 140 px (8400x5600 square): gradient + scoring under 10 s, and aligned art still passes."""
    lay = build(gtype, px=140, cols=60, rows=40)
    w, h = lay.grid.size_px
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for wl in lay.levels[0]["walls"]:
        guides.stroke(d, guides._pt(wl["a"]), guides._pt(wl["b"]), 255, 3)
    arr = np.asarray(img.filter(ImageFilter.GaussianBlur(2)), np.float32) * 0.5 + 90
    arr += np.random.default_rng(0).normal(0, 5, arr.shape).astype(np.float32)
    p = tmp_path / "big.png"
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "L").save(p, compress_level=1)
    t = time.perf_counter()
    res = run(lay, p)
    dt = time.perf_counter() - t
    print(gtype, w, h, "seconds", round(dt, 2), "score", round(res.wall_score, 2))
    assert dt < 10 and res.ok


# ---- plan 7: hex runs, length-weighted weak fraction, too few walls ------------------------------

def free_walls(walls, gtype="square", px=70, cols=14, rows=10):
    """A one-level layout on open floor with exactly these walls (no cell-derived walls)."""
    data = {"version": 1, "name": "Free walls", "grid": {"type": gtype, "px": px, "cols": cols, "rows": rows},
            "legend": dict(LEGEND), "levels": [{"id": "L1", "name": "L1", "elevation_ft": 0,
                                                "cells": ["." * cols for _ in range(rows)], "walls": walls,
                                                "lights": [], "regions": [], "props": []}]}
    return layout.Layout(data)


def stroke_art(lay, tmp_path, name="a.png", dx=0, contrast=140, walls=None):
    """Walls stroked at the guide width, blurred, with noise; the whole art rolled `dx` px sideways."""
    w, h = lay.grid.size_px
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for wl in walls if walls is not None else lay.levels[0]["walls"]:
        guides.stroke(d, guides._pt(wl["a"]), guides._pt(wl["b"]), 255, guides.line_width(lay.grid.px))
    base = 100.0 + contrast * np.asarray(img.filter(ImageFilter.GaussianBlur(1.5)), np.float32) / 255.0
    base = np.roll(base, dx, axis=1)
    base += np.random.default_rng(3).normal(0, 5, base.shape)
    p = tmp_path / name
    Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "L").save(p)
    return p


def test_hex_runs_join_a_zigzag_and_score_it_as_one_unit(tmp_path):
    lay = lay16("hex-pointy")
    ws = lay.levels[0]["walls"]
    counted = [i for i, w in enumerate(ws) if w["kind"] == "wall"
               and not check._on_border(guides._pt(w["a"]), guides._pt(w["b"]), lay.grid.size_px)]
    runs = check.hex_runs(ws, counted)
    assert sorted(i for segs, _, _ in runs for i in segs) == sorted(counted)   # every segment in one run
    assert len(runs) < len(counted) / 4                                          # zigzags joined, not one by one
    for segs, pts, closed in runs:
        assert len(pts) == len(segs) + 1
        for k, i in enumerate(segs):   # consecutive segments share the corner between them
            ends = {check._key(ws[i]["a"]), check._key(ws[i]["b"])}
            assert {check._key(pts[k]), check._key(pts[k + 1])} == ends
    res = run(lay, painted(lay, tmp_path))
    for segs, _, _ in runs:            # one ratio for the whole run
        assert len({res.wall_scores_by_segment[i] for i in segs}) == 1
    assert res.ok and res.walls_judged


def test_hex_run_stops_at_a_change_of_kind():
    lay = lay16("hex-flat")
    ws = lay.levels[0]["walls"]
    counted = [i for i, w in enumerate(ws) if not check._on_border(guides._pt(w["a"]), guides._pt(w["b"]),
                                                                  lay.grid.size_px)]
    before = check.hex_runs(ws, counted)
    long_run = max(before, key=lambda r: len(r[0]))
    secret = long_run[0][len(long_run[0]) // 2]
    ws[secret]["kind"] = "secret"
    after = check.hex_runs(ws, counted)
    # an open run splits into wall, secret, wall; a closed loop opens into one wall run and the secret
    assert len(after) == len(before) + (1 if long_run[2] else 2)
    assert ([secret], ) == next((segs, ) for segs, _, _ in after if secret in segs)
    rest = next(r for r in after if long_run[0][0] in r[0] or long_run[0][-1] in r[0])
    assert not rest[2] and secret not in rest[0]


def test_length_weighting_catches_a_one_axis_shift(tmp_path):
    """Two long vertical walls and twenty one-cell horizontal pieces: shifting the art sideways breaks only the
    verticals. By count that is 2 of 22 segments (under any sane limit); by length it is about half the walls."""
    px = 70
    walls = []
    for y in (3, 7):
        for c in range(2, 12):
            walls.append({"a": [c * px, y * px], "b": [(c + 1) * px, y * px], "kind": "wall", "open": False})
    for x in (5, 9):
        walls.append({"a": [x * px, 1 * px], "b": [x * px, 10 * px - 1], "kind": "wall", "open": False})
    lay = free_walls(walls, rows=11)
    good = run(lay, stroke_art(lay, tmp_path))
    assert good.ok and good.weak_fraction == 0
    res = run(lay, stroke_art(lay, tmp_path, "s.png", dx=px // 2))
    assert len(res.weak_segments) == 2 and len(res.wall_scores_by_segment) == 22
    assert res.wall_score >= check.WALL_PASS_SCORE           # the median alone would pass it
    assert res.weak_fraction == pytest.approx(2 * 9 / (2 * 9 + 20), abs=0.01)
    assert not res.ok and any("of the walls are weak" in n for n in res.notes)


def test_too_few_walls_passes_on_size_with_the_flag(tmp_path, capsys):
    px = 70
    walls = [{"a": [3 * px, 3 * px], "b": [6 * px, 3 * px], "kind": "wall", "open": False},
             {"a": [6 * px, 3 * px], "b": [6 * px, 6 * px], "kind": "wall", "open": False}]
    lay = free_walls(walls)
    flat = tmp_path / "flat.png"
    Image.new("RGB", lay.grid.size_px, (90, 90, 90)).save(flat)   # flat art: would fail if judged
    res = run(lay, flat)
    assert res.ok and res.size_ok and res.walls_judged is False
    assert "walls: too few to judge (6.0 cells)" in res.notes
    assert res.to_json()["walls_judged"] is False
    lp = save_layout(lay, tmp_path / "L.json")
    assert tabletop.main(["check", lp, "--art", str(flat), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True and data["walls_judged"] is False
    assert tabletop.main(["check", lp, "--art", str(flat)]) == 0
    out = capsys.readouterr().out
    assert "walls: too few to judge (6.0 cells)" in out and "(not judged)" in out
    small = tmp_path / "small.png"
    Image.new("RGB", (100, 50)).save(small)
    assert not run(lay, small).ok   # size is still judged


def test_a_small_room_has_too_few_segments_to_judge(tmp_path):
    """One 5x4-cell room: 18 cells of wall (over MIN_COUNTED_CELLS) but only 4 segments, like the real crypt."""
    px = 70
    a, b, c, d = (3 * px, 3 * px), (8 * px, 3 * px), (8 * px, 7 * px), (3 * px, 7 * px)
    walls = [{"a": list(p), "b": list(q), "kind": "wall", "open": False} for p, q in ((a, b), (b, c), (c, d), (d, a))]
    lay = free_walls(walls)
    shifted = run(lay, stroke_art(lay, tmp_path, dx=px // 2))   # would fail if judged
    assert shifted.ok and shifted.walls_judged is False
    assert "walls: too few to judge (4 wall segments, 18.0 cells)" in shifted.notes
    assert check.MIN_SCORED_SEGMENTS > 4 and 18 > check.MIN_COUNTED_CELLS


def test_run_path_skips_zero_length_pieces():
    with np.errstate(all="raise"):
        (x, y, nx, ny), total = check._run_path([(0, 0), (10, 0), (10, 0), (20, 0)], False, 5.0)
        assert total == 20 and np.isfinite(np.concatenate([x, y, nx, ny])).all()
        assert np.allclose(ny, 1.0) and np.allclose(nx, 0.0)
        (x, y, nx, ny), _ = check._run_path([(4, 4), (4, 4)], False, 5.0)
        assert np.isfinite(np.concatenate([x, y, nx, ny])).all()


def test_wrong_size_keeps_walls_judged(tmp_path):
    lay = build()
    Image.new("RGB", (100, 50)).save(tmp_path / "small.png")
    res = run(lay, tmp_path / "small.png")
    assert not res.ok and not res.size_ok and res.walls_judged is True


def test_enough_walls_are_judged(tmp_path):
    lay = build()
    res = run(lay, paint_like(lay, tmp_path, flat=True))
    assert res.walls_judged is True and not res.ok
    no_walls = build()
    no_walls.levels[0]["walls"] = []
    res = run(no_walls, paint_like(no_walls, tmp_path, flat=True))
    assert res.ok and res.walls_judged is False and res.wall_score is None


def test_hex_pointy_is_not_judged_on_real_paint_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "JUDGE_HEX_POINTY", False)
    lay = lay16("hex-pointy")
    res = run(lay, painted(lay, tmp_path, shift=lay.grid.px // 2))
    assert res.ok and res.walls_judged is False and res.wall_score is not None
    assert any("can't judge hex-pointy" in n for n in res.notes)
    flat_hex = lay16("hex-flat")
    assert not run(flat_hex, painted(flat_hex, tmp_path, name="f.png", shift=flat_hex.grid.px // 2)).ok


SHIPPED_JUDGE_HEX_POINTY = check.JUDGE_HEX_POINTY   # read at import, before the autouse fixture turns it on


def test_cli_with_the_shipped_hex_pointy_default_gives_no_verdict(tmp_path, capsys, monkeypatch):
    assert SHIPPED_JUDGE_HEX_POINTY is False
    monkeypatch.setattr(check, "JUDGE_HEX_POINTY", SHIPPED_JUDGE_HEX_POINTY)
    lay = lay16("hex-pointy")
    art = painted(lay, tmp_path, shift=lay.grid.px // 2)   # misaligned: weak walls exist but are not a verdict
    lp = save_layout(lay, tmp_path / "L.json")
    assert tabletop.main(["check", lp, "--art", str(art)]) == 0
    out = capsys.readouterr().out
    assert "(not judged)" in out and "can't judge hex-pointy" in out and out.rstrip().endswith("ok")
    assert "weak segments:" not in out and "limit" not in out and "of the walls are weak" not in out
    assert "weak fraction" in out and "of the wall length (not judged)" in out
    assert tabletop.main(["check", lp, "--art", str(art), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True and data["walls_judged"] is False and data["weak_segments"]   # kept in JSON
    ov = check.overlay(lay, art, tmp_path / "ov.png")
    im = np.asarray(Image.open(ov)).reshape(-1, 3)
    assert not ((im == check.WEAK_COLOR).all(axis=1)).any()   # no halos without a verdict
    monkeypatch.setattr(check, "JUDGE_HEX_POINTY", True)
    judged = check.overlay(lay, art, tmp_path / "ov2.png")
    assert ((np.asarray(Image.open(judged)).reshape(-1, 3) == check.WEAK_COLOR).all(axis=1)).any()


def test_old_callers_still_work(tmp_path):
    lay = build()
    art = paint_like(lay, tmp_path)
    assert check.check(lay, art).ok and check.check(lay, art, "L1").ok and check.check(lay, str(art), None).ok
    old = check.CheckResult(True, True, 2.0, {0: 2.0}, [], [], None, None, 0.0)   # positional, as before
    assert old.walls_judged is True and old.to_json()["walls_judged"] is True
    out = check.overlay(lay, art, tmp_path / "ov.png")
    assert out.is_file()
