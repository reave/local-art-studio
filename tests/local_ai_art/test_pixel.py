import argparse
import json

import numpy as np
import pytest
from PIL import Image
from scipy import ndimage

import comfy
from lart_art import pixel

GREEN = (0, 177, 64)
PAL = np.array([[107, 69, 48], [247, 168, 188], [238, 147, 172], [252, 217, 226], [201, 68, 122], [246, 227, 195]],
               np.uint8)


def art(gw=40, gh=30, seed=1, colours=len(PAL)):
    """Random pixel art: a gh x gw array of palette indices."""
    return np.random.default_rng(seed).integers(0, colours, (gh, gw))


def render(idx, cell, phase=0.0, blur=0, pal=PAL):
    """Draw index art at `cell` source pixels per art pixel, the grid shifted by `phase`, optionally softened."""
    gh, gw = idx.shape
    pad = np.pad(idx, 1, mode="edge")
    w, h = int(round(gw * cell)), int(round(gh * cell))
    ix = np.floor((np.arange(w) + 0.5 - phase) / cell).astype(int) + 1
    iy = np.floor((np.arange(h) + 0.5 - phase) / cell).astype(int) + 1
    img = pal[pad[iy][:, ix]]
    if blur:
        img = ndimage.uniform_filter(img.astype(np.float32), (blur, blur, 1)).round().astype(np.uint8)
    return img


def figure(cell=8, dx=0, canvas=(24, 32)):
    """A 10x14 figure (outline colour 0, body colour 1, one eye colour 4) on flat green, plus a 1-cell speck."""
    gw, gh = canvas
    idx = np.full((gh, gw), -1)
    idx[8:22, 7 + dx:17 + dx] = 1
    idx[12, 10 + dx] = 4
    idx[2, 2] = 2                                   # a stray speck the key lets through
    rgb = np.empty((gh, gw, 3), np.uint8)
    rgb[:] = GREEN
    rgb[idx >= 0] = PAL[idx[idx >= 0]]
    return np.repeat(np.repeat(rgb, cell, axis=0), cell, axis=1), idx


def ns(**kw):
    base = dict(out=None, cell=None, grid=None, palette=None, colors=16, key="auto", outline=None, min_piece=4,
                tidy=False, scale=1, grid_from=None, strict=False, show_grid=False)
    base.update(kw)
    return argparse.Namespace(**base)


# ------------------------------------------------------------ the grid
@pytest.mark.parametrize("cell,phase,blur", [(8, 0, 0), (12, 0, 0), (8.54, 0, 0), (8.54, 3.2, 3), (16, 5, 5),
                                              (5, 0, 3), (24, 7, 7), (3.5, 1, 0)])
def test_detect_cell_finds_the_size(cell, phase, blur):
    d = pixel.detect_cell(render(art(), cell, phase, blur))
    assert d["cell"][0] == pytest.approx(cell, rel=0.004) and d["cell"][1] == pytest.approx(cell, rel=0.004)
    assert d["score"] > 0.5


def test_detect_cell_finds_the_shift():
    d = pixel.detect_cell(render(art(), 10, phase=4.0))
    assert d["phase"][0] == pytest.approx(4.0, abs=0.3) and d["phase"][1] == pytest.approx(4.0, abs=0.3)


def test_detect_cell_picks_the_cell_not_a_harmonic():
    # an unsoftened comb answers just as loudly at half and a third of its period
    d = pixel.detect_cell(render(art(seed=5), 18))
    assert d["cell"][0] == pytest.approx(18, rel=0.004)


def test_detect_cell_refuses_a_picture_with_no_grid():
    rng = np.random.default_rng(2)
    noise = rng.integers(0, 256, (240, 320, 3), dtype=np.uint8)
    smooth = ndimage.gaussian_filter(rng.random((240, 320, 3)) * 255, (20, 20, 0)).astype(np.uint8)
    flat = np.full((240, 320, 3), 90, np.uint8)
    for img in (noise, smooth, flat):
        with pytest.raises(pixel.PixelError, match="--cell"):
            pixel.detect_cell(img)


def test_detect_cell_uses_alpha_and_ignores_colour_hidden_under_it():
    rgb, idx = figure(cell=8)
    rgba = np.dstack([rgb, np.where(np.repeat(np.repeat(idx >= 0, 8, 0), 8, 1), 255, 0).astype(np.uint8)])
    rgba[rgba[..., 3] == 0, :3] = np.random.default_rng(3).integers(0, 256, (int((rgba[..., 3] == 0).sum()), 3))
    assert pixel.detect_cell(rgba)["cell"][0] == pytest.approx(8, rel=0.004)


def test_detect_cell_frames_takes_the_clearest_frame():
    mush = ndimage.gaussian_filter(render(art(), 8).astype(np.float32), (9, 9, 0)).astype(np.uint8)
    d = pixel.detect_cell_frames([mush, mush, render(art(seed=4), 8), mush])
    assert d["cell"][0] == pytest.approx(8, rel=0.004) and d["frame"] == 2
    with pytest.raises(pixel.PixelError):
        pixel.detect_cell_frames([mush, mush])


def test_cell_index_joins_a_sliver_to_its_neighbour():
    idx, n = pixel._cell_index(592, 8.54, 0.0)
    assert n == 69 and idx[0] == 0 and idx[-1] == 68
    idx, n = pixel._cell_index(80, 8, 0.0)
    assert n == 10 and np.bincount(idx).tolist() == [8] * 10
    idx, n = pixel._cell_index(80, 8, 2.0)      # a 2 px sliver at the start, a 6 px cell at the end
    assert n == 10 and (idx == 0).sum() == 10 and (idx == 9).sum() == 6


# ------------------------------------------------------------ pixelate, whole pictures
@pytest.mark.parametrize("cell,phase,blur", [(8, 0, 0), (8.54, 0, 0), (12, 4.0, 3)])
def test_roundtrip_gives_back_the_art(cell, phase, blur):
    idx = art()
    out, info = pixel.pixelate([render(idx, cell, phase, blur)], palette=PAL)
    got = out[0]
    assert info["detected"] and got.shape[2] == 4 and (got[..., 3] == 255).all()
    # a shifted grid starts and ends with part cells; each joins its neighbour or stands alone, so the grid
    # still has one cell per art pixel
    assert info["grid"] == [idx.shape[1], idx.shape[0]]
    assert (got[..., :3] == PAL[idx]).all(axis=2).mean() > 0.995


def test_cell_and_grid_are_two_ways_to_say_the_same_thing():
    img = render(art(), 8)
    a, ia = pixel.pixelate([img], cell=8, palette=PAL)
    b, ib = pixel.pixelate([img], grid=(40, 30), palette=PAL)
    assert ia["grid"] == ib["grid"] == [40, 30] and not ia["detected"]
    assert (a[0] == b[0]).all() and (a[0][..., :3] == PAL[art()]).all()


def test_bad_sizes_are_refused():
    img = render(art(), 8)
    for kw, word in ((dict(cell=8, grid=(40, 30)), "not both"), (dict(cell=0.5), "--cell"),
                     (dict(cell=5000), "--cell"), (dict(grid=(0, 30)), "--grid"), (dict(grid=(999, 30)), "--grid")):
        with pytest.raises(pixel.PixelError, match=word):
            pixel.pixelate([img], **kw)
    with pytest.raises(pixel.PixelError, match="no frames"):
        pixel.pixelate([])
    with pytest.raises(pixel.PixelError, match="frame 1"):
        pixel.pixelate([img, img[:-8]], cell=8)
    with pytest.raises(pixel.PixelError, match="uint8"):
        pixel.pixelate([img.astype(np.float32)], cell=8)


# ------------------------------------------------------------ the palette
def test_auto_palette_keeps_exact_colours_and_is_shared_by_all_frames():
    frames = [render(art(seed=s), 8) for s in (1, 2, 3)]
    out, info = pixel.pixelate(frames, cell=8, colors=16)
    assert sorted(info["palette"]) == sorted(pixel.to_hex(c) for c in PAL)
    for f in out:
        assert {tuple(c) for c in f[..., :3].reshape(-1, 3)} <= {tuple(c) for c in PAL}


def test_auto_palette_gives_a_small_detail_its_own_colour():
    # 3 near-identical body shades fill the picture; one eye colour covers 4 cells of 1200
    idx = np.random.default_rng(6).integers(1, 4, (30, 40))
    idx[10:12, 10:12] = 4
    pal = PAL.copy()
    pal[1:4] = [[247, 168, 188], [245, 166, 186], [249, 170, 190]]
    out, info = pixel.pixelate([render(idx, 8, pal=pal)], cell=8, colors=2)
    assert len(info["palette"]) == 2
    eye = out[0][10, 10, :3].astype(int)
    assert np.abs(eye - pal[4]).max() < 12, "the eye was merged into the body colour"


def test_colors_is_a_ceiling_and_is_checked():
    img = render(art(), 8)
    out, info = pixel.pixelate([img], cell=8, colors=4)
    assert len(info["palette"]) == 4 and len(np.unique(out[0][..., :3].reshape(-1, 3), axis=0)) <= 4
    for n in (1, 257):
        with pytest.raises(pixel.PixelError, match="--colors"):
            pixel.pixelate([img], cell=8, colors=n)


def test_snap_goes_to_the_nearest_colour():
    off = np.clip(PAL.astype(int) + np.array([5, -4, 3]), 0, 255)
    assert pixel.snap(off, PAL).tolist() == list(range(len(PAL)))


def test_load_palette_formats(tmp_path):
    hexf = tmp_path / "p.hex"
    hexf.write_text("; a comment\n6B4530\n#F7A8BC\n\nf7a8bc // repeat\nC9447A\n", encoding="utf-8")
    assert pixel.load_palette(hexf).tolist() == [[107, 69, 48], [247, 168, 188], [201, 68, 122]]
    gpl = tmp_path / "p.gpl"
    gpl.write_text("GIMP Palette\nName: test\nColumns: 4\n#\n107  69  48\tstick\n247 168 188 body\n", encoding="utf-8")
    assert pixel.load_palette(gpl).tolist() == [[107, 69, 48], [247, 168, 188]]
    png = tmp_path / "p.png"
    Image.fromarray(PAL[None, :, :]).save(png)
    assert sorted(map(tuple, pixel.load_palette(png).tolist())) == sorted(map(tuple, PAL.tolist()))


def test_load_palette_failures(tmp_path):
    with pytest.raises(pixel.PixelError, match="not found"):
        pixel.load_palette(tmp_path / "gone.hex")
    bad = tmp_path / "bad.hex"
    bad.write_text("6B4530\nnot-a-colour\n", encoding="utf-8")
    with pytest.raises(pixel.PixelError, match="not a colour"):
        pixel.load_palette(bad)
    empty = tmp_path / "empty.txt"
    empty.write_text("; nothing\n", encoding="utf-8")
    with pytest.raises(pixel.PixelError, match="no colours"):
        pixel.load_palette(empty)
    busy = tmp_path / "busy.png"
    Image.fromarray(np.random.default_rng(0).integers(0, 256, (40, 40, 3), dtype=np.uint8)).save(busy)
    with pytest.raises(pixel.PixelError, match="at most 256"):
        pixel.load_palette(busy)


# ------------------------------------------------------------ cut-out figures
def test_green_key_cuts_the_figure_and_drops_the_speck():
    rgb, idx = figure()
    out, info = pixel.pixelate([rgb], key="green", palette=PAL)
    got = out[0]
    assert info["grid"] == [24, 32] and info["frames"][0]["bbox"] == [7, 8, 16, 21]
    assert (got[..., 3] > 0).sum() == 140 and got[2, 2, 3] == 0          # the 1-cell speck is gone
    assert (got[got[..., 3] == 0] == 0).all()                           # clear cells carry no colour
    assert tuple(got[12, 10, :3]) == tuple(PAL[4]) and tuple(got[15, 12, :3]) == tuple(PAL[1])
    keep, _ = pixel.pixelate([rgb], key="green", palette=PAL, min_piece=0)
    assert keep[0][2, 2, 3] == 255


def test_outline_repaints_only_the_edge_cells():
    rgb, _ = figure()
    out, info = pixel.pixelate([rgb], key="green", palette=PAL, outline="auto")
    got = out[0]
    assert tuple(got[8, 7, :3]) == tuple(PAL[0]) and tuple(got[21, 16, :3]) == tuple(PAL[0])   # corners
    assert tuple(got[15, 7, :3]) == tuple(PAL[0]) and tuple(got[15, 12, :3]) == tuple(PAL[1])  # edge, inside
    out, info = pixel.pixelate([rgb], key="green", palette=PAL, outline=(1, 2, 3))
    assert info["palette"][-1] == "#010203" and tuple(out[0][8, 7, :3]) == (1, 2, 3)


def test_tidy_removes_a_whisker_and_keeps_the_body():
    rgb, _ = figure()
    rgb[4 * 8:8 * 8, 12 * 8:13 * 8] = PAL[1]         # a one-cell-wide line standing on the head
    plain, _ = pixel.pixelate([rgb], key="green", palette=PAL)
    tidy, _ = pixel.pixelate([rgb], key="green", palette=PAL, tidy=True)
    assert plain[0][5, 12, 3] == 255 and tidy[0][5, 12, 3] == 0
    assert (tidy[0][9:21, 8:16, 3] == 255).all()


def test_green_key_keeps_loose_pieces_and_one_cell_lines():
    rgb, _ = figure(cell=4)                           # small cells: an opening would erase 1-cell details
    rgb[2 * 4:6 * 4, 20 * 4:22 * 4] = PAL[3]          # a loose 2x4 sparkle
    rgb[22 * 4:28 * 4, 12 * 4:13 * 4] = PAL[0]        # a one-cell stick under the body
    got = pixel.pixelate([rgb], key="green", cell=4, palette=PAL)[0][0]
    assert (got[2:6, 20:22, 3] == 255).all() and (got[22:28, 12, 3] == 255).all()
    assert tuple(got[3, 20, :3]) == tuple(PAL[3]) and tuple(got[25, 12, :3]) == tuple(PAL[0])


def test_an_empty_frame_in_a_clip_is_allowed_but_not_an_empty_clip():
    rgb, _ = figure()
    blank = np.full_like(rgb, GREEN)
    out, info = pixel.pixelate([rgb, blank], key="green", cell=8, palette=PAL)
    assert info["frames"][1] == dict(i=1, bbox=None, colours=0) and not out[1].any()
    for pal in (None, PAL):
        with pytest.raises(pixel.PixelError, match="empty"):
            pixel.pixelate([blank], key="green", cell=8, palette=pal)


def test_keys_fail_with_the_frame_number():
    rgb, _ = figure()
    with pytest.raises(pixel.PixelError, match="frame 0"):
        pixel.pixelate([rgb], key="alpha", cell=8)
    with pytest.raises(pixel.PixelError, match="unknown key"):
        pixel.pixelate([rgb], key="blue", cell=8)


def test_a_moving_figure_keeps_one_grid_and_palette():
    frames = [figure(dx=d)[0] for d in (0, 1, 2, 3)]
    out, info = pixel.pixelate(frames, key="green", colors=8)
    assert [m["bbox"][0] for m in info["frames"]] == [7, 8, 9, 10]
    assert len({f.shape for f in out}) == 1
    assert len({tuple(c) for f in out for c in f[f[..., 3] > 0][:, :3]}) <= len(info["palette"]) <= 8


def test_enlarge_and_contact_sheet():
    rgb, _ = figure()
    out, _ = pixel.pixelate([rgb] * 3, key="green", palette=PAL)
    big = pixel.enlarge(out[0], 5)
    assert big.shape == (160, 120, 4) and (big[::5, ::5] == out[0]).all() and (big[4::5, 4::5] == out[0]).all()
    sheet = pixel.contact_sheet(out, cols=2, max_width=400)
    assert sheet.dtype == np.uint8 and sheet.shape[2] == 3 and sheet.shape[1] <= 400


# ------------------------------------------------------------ the command
def test_cli_one_image_writes_a_png_and_its_sidecar(tmp_path, capsys):
    src = tmp_path / "paint.png"
    Image.fromarray(render(art(), 8, blur=3)).save(src)
    out = tmp_path / "made" / "art.png"
    comfy.cmd_pixelate(ns(input=str(src), out=str(out), scale=3))
    img = Image.open(out)
    assert img.mode == "RGBA" and img.size == (120, 90)
    meta = json.loads((tmp_path / "made" / "art.pixel.json").read_text(encoding="utf-8"))
    assert meta["grid"] == [40, 30] and meta["size"] == [120, 90] and meta["scale"] == 3 and meta["key"] == "none"
    assert meta["tool"] == "pixelate" and meta["source"].endswith("paint.png") and meta["detected"]
    assert len(meta["palette"]) <= 16 and meta["frames"][0]["bbox"] == [0, 0, 39, 29]
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("grid 40x30") and lines[-1] == f"output {out}"


def test_cli_folder_of_frames_writes_frames_json_and_sheet(tmp_path, capsys):
    src = tmp_path / "frames"
    src.mkdir()
    for i, d in enumerate((0, 1, 2)):
        Image.fromarray(figure(dx=d)[0]).save(src / f"in{i}.png")
    pal = tmp_path / "pal.hex"
    pal.write_text("\n".join(pixel.to_hex(c)[1:] for c in PAL), encoding="utf-8")
    out = tmp_path / "px"
    out.mkdir()
    (out / "f007.png").write_bytes(b"old")            # left by an earlier, longer run
    comfy.cmd_pixelate(ns(input=str(src), out=str(out), key="green", palette=str(pal), outline="6B4530"))
    meta = json.loads((out / "frames.json").read_text(encoding="utf-8"))
    assert [m["file"] for m in meta["frames"]] == ["f000.png", "f001.png", "f002.png"]
    assert meta["grid"] == [24, 32] and meta["key"] == "green" and meta["palette"][0] == "#6B4530"
    for m in meta["frames"]:
        img = Image.open(out / m["file"])
        assert img.mode == "RGBA" and img.size == (24, 32)
    assert Image.open(out / "sheet.png").mode == "RGB"
    text = capsys.readouterr().out
    assert "WARNING: 1 frame file(s) from an earlier" in text and (out / "f007.png").read_bytes() == b"old"
    assert text.strip().splitlines()[-1] == f"output {out / 'sheet.png'}"


def test_cli_clip_goes_through_read_frames_and_key_auto_uses_alpha(tmp_path, monkeypatch):
    (tmp_path / "clip.mp4").write_bytes(b"x")
    monkeypatch.setattr(comfy, "read_frames", lambda p: [figure(dx=d)[0] for d in (0, 2)])
    comfy.cmd_pixelate(ns(input=str(tmp_path / "clip.mp4"), out=str(tmp_path / "px"), key="green"))
    assert json.loads((tmp_path / "px" / "frames.json").read_text(encoding="utf-8"))["key"] == "green"
    # a cut-out PNG: key auto reads its transparency
    rgb, idx = figure()
    rgba = np.dstack([rgb, np.where(np.repeat(np.repeat(idx >= 0, 8, 0), 8, 1), 255, 0).astype(np.uint8)])
    Image.fromarray(rgba).save(tmp_path / "cut.png")
    comfy.cmd_pixelate(ns(input=str(tmp_path / "cut.png"), out=str(tmp_path / "cut_px.png"), min_piece=0))
    meta = json.loads((tmp_path / "cut_px.pixel.json").read_text(encoding="utf-8"))
    assert meta["key"] == "alpha" and meta["frames"][0]["bbox"] == [2, 2, 16, 21]
    assert np.array(Image.open(tmp_path / "cut_px.png"))[0, 0, 3] == 0


@pytest.mark.parametrize("kind", ["image-to-folder", "image-to-jpg", "clip-to-png", "clip-to-file"])
def test_cli_bad_out_fails_before_reading(tmp_path, monkeypatch, kind):
    def boom(*a, **k):
        raise AssertionError("the input was read")
    monkeypatch.setattr(comfy, "read_frames", boom)
    monkeypatch.setattr(comfy, "_pixel_frames", boom)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    Image.fromarray(render(art(), 8)).save(tmp_path / "a.png")
    folder = tmp_path / "folder"
    folder.mkdir()
    (tmp_path / "taken").write_bytes(b"x")
    src, out = {"image-to-folder": ("a.png", folder), "image-to-jpg": ("a.png", tmp_path / "o.jpg"),
                "clip-to-png": ("clip.mp4", tmp_path / "o.png"), "clip-to-file": ("clip.mp4", tmp_path / "taken")}[kind]
    with pytest.raises(SystemExit, match="--out"):
        comfy.cmd_pixelate(ns(input=str(tmp_path / src), out=str(out)))
    assert not list(folder.iterdir())


def test_cli_failures_are_clean_exits_with_no_files(tmp_path):
    src = tmp_path / "a.png"
    Image.fromarray(render(art(), 8)).save(src)
    out = tmp_path / "o.png"
    cases = [(dict(input=str(tmp_path / "gone.png")), "not found"), (dict(grid="40by30"), "--grid"),
             (dict(cell=8, grid="40x30"), "not both"), (dict(scale=0), "--scale"),
             (dict(outline="auto"), "--outline"), (dict(key="alpha"), "no transparency"),
             (dict(palette=str(tmp_path / "gone.hex")), "palette not found"), (dict(colors=1), "--colors"),
             (dict(key="green", outline="zzz"), "not a colour")]
    for kw, word in cases:
        with pytest.raises(SystemExit, match=word):
            comfy.cmd_pixelate(ns(**dict(dict(input=str(src), out=str(out)), **kw)))
    flat = tmp_path / "flat.png"
    Image.fromarray(np.full((64, 64, 3), 120, np.uint8)).save(flat)
    with pytest.raises(SystemExit, match="no pixel grid"):
        comfy.cmd_pixelate(ns(input=str(flat), out=str(out)))
    assert not out.exists() and not (tmp_path / "o.pixel.json").exists()


def test_cli_parser_knows_the_command(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(comfy, "cmd_pixelate", lambda a: seen.update(vars(a)))
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    comfy.main(["pixelate", "in.mp4", "--out", "px", "--key", "green", "--cell", "8.54", "--colors", "12",
                "--outline", "auto", "--tidy", "--scale", "4"])
    assert seen["input"] == "in.mp4" and seen["cell"] == 8.54 and seen["key"] == "green" and seen["tidy"]
    assert seen["colors"] == 12 and seen["scale"] == 4 and seen["min_piece"] == 4 and seen["grid"] is None


# ------------------------------------------------------------ the round-trip grid check
def plain(cell=8, blur=0, eye=True, canvas=(24, 32)):
    """A flat 10x14 box on flat green, with or without a one-cell eye. Two long edges each way: the edge comb
    answers at many cell sizes equally."""
    gw, gh = canvas
    rgb = np.empty((gh, gw, 3), np.uint8)
    rgb[:] = GREEN
    rgb[8:22, 7:17] = PAL[1]
    if eye:
        rgb[12, 10] = PAL[4]
    img = np.repeat(np.repeat(rgb, cell, axis=0), cell, axis=1)
    if blur:
        img = ndimage.uniform_filter(img.astype(np.float32), (blur, blur, 1)).round().astype(np.uint8)
    return img


def test_mixed_cells_counts_cells_that_hold_two_colours():
    img = render(art(), 8)
    assert pixel.mixed_cells(img, (8, 8)) == (0, 40 * 30)
    coarse, judged = pixel.mixed_cells(img, (16, 16))
    shifted, _ = pixel.mixed_cells(img, (8, 8), (4.0, 4.0))
    assert judged == 20 * 15 and coarse > 0.9 * judged and shifted > 1000
    # a soft seam between cells is not a second colour: only the middle of a cell is looked at
    assert pixel.mixed_cells(render(art(), 8, blur=3), (8, 8))[0] == 0
    assert pixel.mixed_cells(render(art(), 8, blur=3), (8, 8), band=0.45)[0] > 1000


@pytest.mark.parametrize("cell,blur", [(8, 0), (8, 3), (12, 0), (16, 5), (20, 0), (32, 9)])
def test_a_figure_with_few_edges_is_read_right(cell, blur):
    img = plain(cell, blur)
    comb = pixel._comb_pick(pixel._detect_source(img), 3.0, 64.0)
    assert comb["score"] > 0.9 and abs(comb["cell"][0] - cell) > 0.5 * cell     # sure of itself, and wrong
    d = pixel.detect_cell(img)
    assert d["clean"] and d["mixed"] == 0 and d["cell"][0] == pytest.approx(cell, rel=0.004)
    assert d["comb"] == comb["cell"]
    out, info = pixel.pixelate([img], palette=PAL)
    assert info["clean"] and info["comb"][0] == pytest.approx(comb["cell"][0], abs=0.001)
    assert (out[0][12, 10, :3] == PAL[4]).all() and (out[0][..., :3] == PAL[4]).all(axis=2).sum() == 1    # the eye


def test_a_plain_box_takes_the_coarsest_grid_that_loses_nothing():
    d = pixel.detect_cell(plain(8, eye=False))
    assert d["clean"] and d["cell"] == pytest.approx((16, 16), rel=0.004)       # 10x14 cells of 8 = 5x7 of 16
    out, info = pixel.pixelate([plain(8, eye=False)], palette=PAL)
    assert (out[0][..., :3] == PAL[1]).all(axis=2).sum() == 5 * 7 and info["mixed"] == 0


def test_a_detail_in_one_frame_of_a_clip_keeps_the_fine_grid():
    box, eyed = plain(8, eye=False), plain(8)
    assert pixel.detect_cell_frames([box, box, box])["cell"][0] == pytest.approx(16, rel=0.004)
    for frames in ([box, box, eyed, box], [eyed, box, box, box]):
        d = pixel.detect_cell_frames(frames)
        assert d["clean"] and d["cell"][0] == pytest.approx(8, rel=0.004)


def test_painted_art_keeps_the_comb_answer():
    soft = ndimage.gaussian_filter(render(art(), 8.54).astype(np.float32), (1.2, 1.2, 0)).round().astype(np.uint8)
    d = pixel.detect_cell(soft)
    assert not d["clean"] and "comb" not in d and d["cell"][0] == pytest.approx(8.54, rel=0.004)
    assert 0 < d["mixed"] < pixel.MIXED_WARN
    out, info = pixel.pixelate([soft], palette=PAL)
    assert info["grid"] == [40, 30] and not info["clean"] and (out[0][..., :3] == PAL[art()]).all(axis=2).mean() > 0.99


def test_pixelate_reports_the_fit_of_a_given_grid():
    img = render(art(), 8)
    assert pixelate_info(img, cell=8)["mixed"] == 0
    assert pixelate_info(img, cell=12)["mixed"] > 0.5
    info = pixelate_info(img, cell=8)
    assert info["source_size"] == [320, 240] and "clean" not in info and not info["detected"]
    with pytest.raises(pixel.PixelError, match="phase"):
        pixel.pixelate([img], phase=(2, 2))


def pixelate_info(img, **kw):
    return pixel.pixelate([img], palette=PAL, **kw)[1]


def test_grid_overlay_draws_one_box_per_art_pixel():
    over = pixel.grid_overlay(render(art(), 8), (8, 8))
    assert over.shape == (480, 640, 3)                          # doubled: a box is at least 10 px wide
    line = (over == (255, 0, 255)).all(axis=2)
    assert line[:, 16].all() and line[16, :].all() and not line[1:16, 8].any() and not line[8, 1:16].any()
    assert (over[1:16, 1:16] == render(art(), 8)[0, 0]).all()
    rgba = np.dstack([render(art(), 8), np.zeros((240, 320), np.uint8)])
    assert (pixel.grid_overlay(rgba, (8, 8), bg=(1, 2, 3))[1, 1] == (1, 2, 3)).all()


def test_cli_says_what_the_check_found_and_draws_the_grid(tmp_path, capsys):
    src = tmp_path / "box.png"
    Image.fromarray(plain(8)).save(src)
    out = tmp_path / "o.png"
    comfy.cmd_pixelate(ns(input=str(src), out=str(out), show_grid=True))
    text = capsys.readouterr().out
    assert "grid 24x32" in text and "gives the picture back exactly" in text and "the edge detector alone read 16" in text
    assert "WARNING" not in text and f"output {tmp_path / 'o.grid.png'}" in text
    assert Image.open(tmp_path / "o.grid.png").size == (384, 512)
    meta = json.loads((tmp_path / "o.pixel.json").read_text(encoding="utf-8"))
    assert meta["clean"] and meta["comb"] == [15.999, 15.999] and meta["source_size"] == [192, 256]
    comfy.cmd_pixelate(ns(input=str(src), out=str(tmp_path / "quiet.png")))
    assert not (tmp_path / "quiet.grid.png").exists()


def test_cli_a_grid_in_doubt_warns_or_stops(tmp_path, capsys):
    src = tmp_path / "a.png"
    Image.fromarray(render(art(), 8)).save(src)
    comfy.cmd_pixelate(ns(input=str(src), out=str(tmp_path / "w.png"), cell=12))
    text = capsys.readouterr().out
    assert "WARNING" in text and "of the cells hold more than one colour" in text and "w.grid.png" in text
    assert (tmp_path / "w.grid.png").exists() and (tmp_path / "w.png").exists()
    with pytest.raises(SystemExit, match="--strict"):
        comfy.cmd_pixelate(ns(input=str(src), out=str(tmp_path / "s.png"), cell=12, strict=True))
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith("s.")]
    comfy.cmd_pixelate(ns(input=str(src), out=str(tmp_path / "ok.png"), strict=True))       # a sound grid passes
    assert (tmp_path / "ok.png").exists() and "WARNING" not in capsys.readouterr().out
    folder = tmp_path / "frames"
    folder.mkdir()
    for i in range(2):
        Image.fromarray(render(art(seed=i), 8)).save(folder / f"{i}.png")
    comfy.cmd_pixelate(ns(input=str(folder), out=str(tmp_path / "px"), cell=12))
    assert (tmp_path / "px" / "grid.png").exists() and "px" in capsys.readouterr().out


def test_cli_grid_from_an_earlier_run(tmp_path, capsys, monkeypatch):
    for name, dx in (("a", 0), ("b", 3)):
        (tmp_path / name).mkdir()
        Image.fromarray(render(art(seed=7), 8.54, phase=3.0, blur=3) if name == "a" else figure(dx=dx)[0]).save(
            tmp_path / name / "0.png")
    first = tmp_path / "first"
    comfy.cmd_pixelate(ns(input=str(tmp_path / "a"), out=str(first)))
    ref = json.loads((first / "frames.json").read_text(encoding="utf-8"))
    # the same picture again, softened until its own grid is gone: the reference still places every cell
    soft = ndimage.gaussian_filter(np.array(Image.open(tmp_path / "a" / "0.png")).astype(np.float32), (3, 3, 0))
    (tmp_path / "c").mkdir()
    Image.fromarray(soft.round().astype(np.uint8)).save(tmp_path / "c" / "0.png")
    capsys.readouterr()
    for given in (first, first / "frames.json"):
        comfy.cmd_pixelate(ns(input=str(tmp_path / "c"), out=str(tmp_path / "second"), grid_from=str(given),
                              palette=str(first / "frames.json")))
        got = json.loads((tmp_path / "second" / "frames.json").read_text(encoding="utf-8"))
        assert got["cell"] == ref["cell"] and got["phase"] == ref["phase"] and got["grid"] == ref["grid"]
        assert got["palette"] == ref["palette"] and not got["detected"]
        assert f"from {first / 'frames.json'}" in capsys.readouterr().out
    # a single image's sidecar works too, and a picture of another size is refused
    one = tmp_path / "one.png"
    comfy.cmd_pixelate(ns(input=str(tmp_path / "a" / "0.png"), out=str(one)))
    comfy.cmd_pixelate(ns(input=str(tmp_path / "c" / "0.png"), out=str(tmp_path / "two.png"),
                          grid_from=str(tmp_path / "one.pixel.json")))
    assert json.loads((tmp_path / "two.pixel.json").read_text(encoding="utf-8"))["grid"] == ref["grid"]
    with pytest.raises(SystemExit, match="was read from a"):
        comfy.cmd_pixelate(ns(input=str(tmp_path / "b"), out=str(tmp_path / "no"), grid_from=str(first)))
    assert not (tmp_path / "no").exists()


def test_cli_grid_from_a_small_image_and_its_failures(tmp_path):
    src = tmp_path / "big.png"
    Image.fromarray(plain(8, blur=3)).save(src)
    sprite = tmp_path / "sprite.png"
    Image.fromarray(np.zeros((32, 24, 3), np.uint8)).save(sprite)
    comfy.cmd_pixelate(ns(input=str(src), out=str(tmp_path / "o.png"), grid_from=str(sprite)))
    assert json.loads((tmp_path / "o.pixel.json").read_text(encoding="utf-8"))["grid"] == [24, 32]
    Image.fromarray(np.zeros((32, 32, 3), np.uint8)).save(tmp_path / "square.png")
    (tmp_path / "junk.json").write_text('{"cell": "wide"}', encoding="utf-8")
    (tmp_path / "list.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "empty").mkdir()
    out = tmp_path / "bad.png"
    for kw, word in ((dict(grid_from=str(tmp_path / "square.png")), "shapes differ"),
                     (dict(grid_from=str(tmp_path / "gone.json")), "--grid-from not found"),
                     (dict(grid_from=str(tmp_path / "empty")), "--grid-from not found"),
                     (dict(grid_from=str(tmp_path / "junk.json")), "not a frames.json"),
                     (dict(grid_from=str(tmp_path / "list.json")), "not a frames.json"),
                     (dict(grid_from=str(sprite), cell=8), "leave out --cell"),
                     (dict(grid_from=str(sprite), grid="24x32"), "leave out --cell"),
                     (dict(palette=str(tmp_path / "junk.json")), "no \"palette\" list")):
        with pytest.raises(SystemExit, match=word):
            comfy.cmd_pixelate(ns(**dict(dict(input=str(src), out=str(out)), **kw)))
    assert not out.exists()


def test_cli_parser_knows_the_grid_options(monkeypatch):
    seen = {}
    monkeypatch.setattr(comfy, "cmd_pixelate", lambda a: seen.update(vars(a)))
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    comfy.main(["pixelate", "in.png", "--out", "o.png"])
    assert seen["grid_from"] is None and seen["strict"] is False and seen["show_grid"] is False
    comfy.main(["pixelate", "in.png", "--out", "o.png", "--grid-from", "old/frames.json", "--strict", "--show-grid"])
    assert seen["grid_from"] == "old/frames.json" and seen["strict"] and seen["show_grid"]


# ------------------------------------------------------------ export
def clip(n=6, size=(24, 16), alpha=False):
    """n native-size frames: a 4x4 square walking right over a flat ground, one art pixel per pixel."""
    w, h = size
    out = []
    for i in range(n):
        f = np.zeros((h, w, 4), np.uint8)
        f[..., :3], f[..., 3] = PAL[5], 0 if alpha else 255
        f[h - 3:] = (*PAL[0], 255)
        f[h - 7:h - 3, 2 + 2 * i:6 + 2 * i] = (*PAL[4], 255)
        out.append(f)
    return out


def frames_dir(tmp_path, frames, name="frames", fmt="{:04d}.png"):
    d = tmp_path / name
    d.mkdir()
    for i, f in enumerate(frames):
        Image.fromarray(f).save(d / fmt.format(i))
    return d


def xs(**kw):
    base = dict(out=None, name=None, fps=15, scale=None, size=None, bg=None, hold=0, crf=10, gif_scale=None,
                gif_colors=256, still=-1, no_mp4=False, no_gif=False)
    base.update(kw)
    return argparse.Namespace(**base)


def test_gif_delays_keep_the_total_right():
    assert pixel.gif_delays(6, 15) == [70, 60, 70, 70, 60, 70]
    assert sum(pixel.gif_delays(15, 15)) == 1000 and pixel.gif_delays(3, 10) == [100, 100, 100]
    assert pixel.gif_delays(4, 50) == [20] * 4
    with pytest.raises(pixel.PixelError, match="50 at most"):
        pixel.gif_delays(4, 60)


def test_export_scale_is_a_whole_number():
    assert pixel.export_scale(240, 135) == (8, (1920, 1080), (0, 0))
    assert pixel.export_scale(216, 216) == (5, (1080, 1080), (0, 0))
    assert pixel.export_scale(216, 384) == (5, (1080, 1920), (0, 0))
    assert pixel.export_scale(4000, 3000) == (1, (4000, 3000), (0, 0))
    assert pixel.export_scale(24, 16, scale=6) == (6, (144, 96), (0, 0))
    assert pixel.export_scale(216, 216, size=(1080, 1350)) == (5, (1080, 1350), (0, 135))
    assert pixel.export_scale(100, 100, size=(1080, 1080)) == (10, (1080, 1080), (40, 40))
    for kw, word in ((dict(scale=2, size=(64, 64)), "not both"), (dict(size=(20, 20)), "smaller"), (dict(scale=0), "--scale")):
        with pytest.raises(pixel.PixelError, match=word):
            pixel.export_scale(24, 16, **kw)


def test_flatten_and_place():
    solid, clear = clip(1)[0], clip(1, alpha=True)[0]
    assert pixel.flatten(solid).shape == (16, 24, 3) and (pixel.flatten(solid) == solid[..., :3]).all()
    with pytest.raises(pixel.PixelError, match="--bg"):
        pixel.flatten(clear)
    flat = pixel.flatten(clear, (10, 20, 30))
    assert (flat[0, 0] == (10, 20, 30)).all() and (flat[-1, 0] == PAL[0]).all()
    assert (pixel.place(flat, 3, (72, 48), (0, 0)) == pixel.enlarge(flat, 3)).all()
    with pytest.raises(pixel.PixelError, match="--bg"):
        pixel.place(flat, 3, (80, 60), (4, 6))
    put = pixel.place(flat, 3, (80, 60), (4, 6), (1, 2, 3))
    assert put.shape == (60, 80, 3) and (put[5, 3] == (1, 2, 3)).all() and (put[6:54, 4:76] == pixel.enlarge(flat, 3)).all()


def test_shared_palette_and_indexing():
    flat = [pixel.flatten(f) for f in clip()]
    pal = pixel.shared_palette(flat)
    assert sorted(map(tuple, pal.tolist())) == sorted(map(tuple, PAL[[0, 4, 5]].tolist()))
    assert all((pal[pixel.to_indexed(f, pal)] == f).all() for f in flat)                # nothing changes
    noise = [np.random.default_rng(i).integers(0, 256, (32, 32, 3), dtype=np.uint8) for i in range(3)]
    small = pixel.shared_palette(noise, 16)
    assert 2 <= len(small) <= 16 and pixel.to_indexed(noise[0], small).max() < len(small)
    with pytest.raises(pixel.PixelError, match="--gif-colors"):
        pixel.shared_palette(flat, 1)


def test_to_yuv420_is_bt709_video_range_and_exact_at_an_even_scale():
    def one(rgb):
        return pixel.to_yuv420(np.full((2, 2, 3), rgb, np.uint8)).ravel().tolist()
    assert one((255, 255, 255)) == [235] * 4 + [128, 128] and one((0, 0, 0)) == [16] * 4 + [128, 128]
    assert one((255, 0, 0)) == [63] * 4 + [102, 240] and one((0, 0, 255)) == [32] * 4 + [240, 118]
    with pytest.raises(pixel.PixelError, match="even"):
        pixel.to_yuv420(np.zeros((3, 4, 3), np.uint8))
    art_rgb = PAL[art(gw=8, gh=6)]
    packed = pixel.to_yuv420(pixel.enlarge(art_rgb, 4))
    assert packed.shape == (36, 32)
    each = np.array([one(tuple(c)) for c in art_rgb.reshape(-1, 3)]).reshape(6, 8, 6)
    assert (packed[:24] == pixel.enlarge(each[..., 0], 4)).all()                         # brightness, per pixel
    assert (packed[24:30].reshape(12, 16) == pixel.enlarge(each[..., 4], 2)).all()       # colour, per 2x2
    assert (packed[30:].reshape(12, 16) == pixel.enlarge(each[..., 5], 2)).all()


def test_cli_export_writes_every_file_pixel_exact(tmp_path, capsys, monkeypatch):
    frames = clip()
    src = frames_dir(tmp_path, frames)
    video = {}

    def fake_video(path, planes, size, fps, crf=10):
        video.update(path=path, planes=list(planes), size=size, fps=fps, crf=crf)
        open(path, "wb").close()
    monkeypatch.setattr(comfy, "write_pixel_video", fake_video)
    out = tmp_path / "out"
    comfy.cmd_pixel_export(xs(input=str(src), out=str(out), scale=10, gif_scale=4, name="walk"))
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0] == "6 frames of 24x16 at 15 fps (0.4 s), 10x -> 240x160" and not any("note" in l for l in lines)
    names = sorted(p.name for p in out.iterdir())
    assert names == ["walk-240x160.mp4", "walk-96x64.gif", "walk-sheet.png", "walk-still-240x160.png", "walk.export.json"]
    assert [l for l in lines if l.startswith("output")][-1] == f"output {out / 'walk.export.json'}"
    # the video: every art frame twice (15 fps -> 30), already converted, at the full size
    assert video["size"] == (240, 160) and video["fps"] == 30 and video["crf"] == 10 and len(video["planes"]) == 12
    assert all((video["planes"][2 * i] == pixel.to_yuv420(pixel.enlarge(frames[i][..., :3], 10))).all() for i in range(6))
    assert (video["planes"][0] == video["planes"][1]).all()
    # the GIF: one palette for all frames, the right times, and the art itself
    gif = Image.open(out / "walk-96x64.gif")
    assert gif.n_frames == 6 and gif.size == (96, 64) and gif.info["loop"] == 0
    shown, times = [], []
    for i in range(6):
        gif.seek(i)
        times.append(gif.info["duration"])
        shown.append(np.array(gif.convert("RGB")))
    assert times == [70, 60, 70, 70, 60, 70]
    assert all((shown[i] == pixel.enlarge(frames[i][..., :3], 4)).all() for i in range(6))
    assert (np.array(Image.open(out / "walk-still-240x160.png")) == pixel.enlarge(frames[-1][..., :3], 10)).all()
    meta = json.loads((out / "walk.export.json").read_text(encoding="utf-8"))
    assert meta["frames"] == 6 and meta["frame_size"] == [24, 16] and meta["seconds"] == 0.4 and meta["tool"] == "pixel-export"
    assert meta["files"]["mp4"] == dict(file="walk-240x160.mp4", size=[240, 160], scale=10, fps=30, hold=2, crf=10)
    assert meta["files"]["gif"]["colours"] == 3 and meta["files"]["still"]["frame"] == 5 and meta["first"] == "0000.png"


def test_cli_export_size_background_and_the_odd_scale_note(tmp_path, capsys, monkeypatch):
    video = {}
    monkeypatch.setattr(comfy, "write_pixel_video", lambda path, planes, size, fps, crf=10: video.update(
        size=size, fps=fps, n=len(list(planes))))
    src = frames_dir(tmp_path, clip(alpha=True))
    out = tmp_path / "out"
    comfy.cmd_pixel_export(xs(input=str(src), out=str(out), size="128x128", bg="102030", fps=8, still=0, hold=1))
    text = capsys.readouterr().out
    assert "5x -> 128x128 (art 120x80, centred)" in text and "note: 5x is odd" in text
    assert video == dict(size=(128, 128), fps=8, n=6)
    still = np.array(Image.open(out / "frames-still-128x128.png"))
    assert (still[0, 0] == (0x10, 0x20, 0x30)).all() and (still[24, 4] == (0x10, 0x20, 0x30)).all()   # border, then clear art
    assert (still[24 + 79, 4] == PAL[0]).all() and (out / "frames-120x80.gif").exists()
    comfy.cmd_pixel_export(xs(input=str(src), out=str(tmp_path / "o2"), bg="102030", fps=8))
    assert video["fps"] == 24 and video["n"] == 18                         # 8 fps art, each frame three times


def test_cli_export_reads_frames_json_order_and_sorts_by_number(tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "write_pixel_video", lambda *a, **k: list(a[1]))
    # a pixelate folder: frames.json names the frames; sheet.png and grid.png beside them are not frames
    big = tmp_path / "big"
    big.mkdir()
    for i, dx in enumerate((0, 2, 4)):
        Image.fromarray(figure(dx=dx)[0]).save(big / f"{i}.png")
    px = tmp_path / "px"
    comfy.cmd_pixelate(ns(input=str(big), out=str(px), key="green", show_grid=True))
    assert (px / "sheet.png").exists() and (px / "grid.png").exists()
    comfy.cmd_pixel_export(xs(input=str(px), out=str(tmp_path / "o1"), bg="FFFFFF", scale=4))
    assert json.loads((tmp_path / "o1" / "px.export.json").read_text(encoding="utf-8"))["frames"] == 3
    # a frame list that points outside its folder is not followed
    (tmp_path / "evil").mkdir()
    (tmp_path / "evil" / "frames.json").write_text(json.dumps(dict(frames=[dict(file="../big/0.png")])), encoding="utf-8")
    with pytest.raises(SystemExit, match="frame list"):
        comfy.cmd_pixel_export(xs(input=str(tmp_path / "evil"), out=str(tmp_path / "o3"), bg="FFFFFF"))
    # no frames.json: 2.png comes before 10.png
    loose = frames_dir(tmp_path, clip(n=11), name="loose", fmt="{}.png")
    comfy.cmd_pixel_export(xs(input=str(loose), out=str(tmp_path / "o2"), scale=2, no_mp4=True))
    meta = json.loads((tmp_path / "o2" / "loose.export.json").read_text(encoding="utf-8"))
    assert meta["first"] == "0.png" and meta["last"] == "10.png" and "mp4" not in meta["files"]
    gif = Image.open(tmp_path / "o2" / "loose-48x32.gif")
    gif.seek(2)
    assert (np.array(gif.convert("RGB")) == pixel.enlarge(clip(n=11)[2][..., :3], 2)).all()


def test_cli_export_failures_are_clean_exits_with_no_files(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a video was written")
    monkeypatch.setattr(comfy, "write_pixel_video", boom)
    src = frames_dir(tmp_path, clip())
    clear = frames_dir(tmp_path, clip(alpha=True), name="clear")
    odd = frames_dir(tmp_path, clip(size=(25, 15)), name="odd")
    mixed = frames_dir(tmp_path, clip(), name="mixed")
    Image.fromarray(np.zeros((8, 8, 3), np.uint8)).save(mixed / "9999.png")
    (tmp_path / "empty").mkdir()
    (tmp_path / "taken.txt").write_text("x", encoding="utf-8")
    out = tmp_path / "out"
    cases = [(dict(input=str(src / "0000.png")), "folder of frames"), (dict(input=str(tmp_path / "gone")), "folder of frames"),
             (dict(input=str(tmp_path / "empty")), "no image frames"), (dict(out=str(tmp_path / "taken.txt")), "--out"),
             (dict(out=str(tmp_path / "movie.mp4")), "--out"), (dict(input=str(clear)), "--bg"),
             (dict(bg="pink"), "not a colour"), (dict(size="1080"), "--size"), (dict(size="100x100"), "--bg"),
             (dict(scale=4, size="96x64"), "not both"), (dict(input=str(odd), scale=3), "even sides"),
             (dict(input=str(mixed)), "same size"), (dict(fps=0), "--fps"), (dict(fps=60), "50 at most"),
             (dict(still=6), "--still"), (dict(name="a/b"), "--name"), (dict(gif_colors=1), "--gif-colors"),
             (dict(gif_scale=0), "--gif-scale"), (dict(scale=400), "too large")]
    for kw, word in cases:
        with pytest.raises(SystemExit, match=word):
            comfy.cmd_pixel_export(xs(**dict(dict(input=str(src), out=str(out)), **kw)))
    assert not out.exists()
    # an odd-sized picture can still be a GIF, and a missing PyAV says how to go on
    comfy.cmd_pixel_export(xs(input=str(odd), out=str(tmp_path / "gif-only"), scale=3, no_mp4=True))
    assert (tmp_path / "gif-only" / "odd-75x45.gif").exists()

    def no_av(*a, **k):
        raise ImportError("No module named 'av'")
    monkeypatch.setattr(comfy, "write_pixel_video", no_av)
    with pytest.raises(SystemExit, match="--no-mp4"):
        comfy.cmd_pixel_export(xs(input=str(src), out=str(tmp_path / "noav")))


def test_cli_parser_knows_pixel_export(monkeypatch):
    seen = {}
    monkeypatch.setattr(comfy, "cmd_pixel_export", lambda a: seen.update(vars(a)))
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    comfy.main(["pixel-export", "frames", "--out", "out"])
    assert seen == dict(seen, input="frames", out="out", fps=15, scale=None, size=None, bg=None, hold=0, crf=10,
                        gif_scale=None, gif_colors=256, still=-1, no_mp4=False, no_gif=False, name=None)
    comfy.main(["pixel-export", "frames", "--out", "out", "--fps", "12.5", "--size", "1080x1350", "--bg", "FFF4E6",
                "--name", "logo", "--gif-scale", "3", "--no-mp4"])
    assert seen["fps"] == 12.5 and seen["size"] == "1080x1350" and seen["bg"] == "FFF4E6" and seen["no_mp4"]
