import numpy as np
import pytest
from PIL import Image

from lart_art import guided


def disk(h, w, cy, cx, r):
    yy, xx = np.mgrid[:h, :w]
    return (yy - cy) ** 2 + (xx - cx) ** 2 <= r * r


def paint(mask, fg, bg):
    img = np.empty(mask.shape + (3,), np.uint8)
    img[:] = bg
    img[mask] = fg
    return img


def test_guided_score_perfect_and_spill():
    g = disk(200, 200, 100, 100, 50)
    perfect = guided.score(paint(g, (220, 40, 40), (250, 250, 250)), g)
    assert perfect["iou"] > 0.95 and perfect["fill"] > 0.95 and perfect["spill"] < 0.05
    assert perfect["coverage"] == pytest.approx(g.mean())
    assert guided.passes(perfect)
    wide = paint(disk(200, 200, 100, 100, 85), (220, 40, 40), (250, 250, 250))  # paints way outside the guide
    s = guided.score(wide, g)
    assert s["fill"] > 0.95 and s["spill"] > 0.5 and s["iou"] < 0.5
    assert not guided.passes(s)
    off = guided.score(paint(disk(200, 200, 40, 40, 30), (220, 40, 40), (250, 250, 250)), g)
    assert off["fill"] < 0.2 and not guided.passes(off)


def test_guided_dark_on_dark_uses_border_colour():
    g = disk(200, 200, 100, 100, 55)
    dark = paint(g, (40, 42, 46), (22, 24, 28))  # a dark hull on a dark backdrop: a fixed brightness cut sees nothing
    s = guided.score(dark, g)
    assert s["iou"] > 0.9 and guided.passes(s)
    assert (guided.foreground(dark) & g).sum() > 0.9 * g.sum()


def test_guided_thresholds_are_overridable():
    s = {"iou": 0.6, "fill": 0.9, "spill": 0.1, "coverage": 0.1}
    assert not guided.passes(s) and guided.passes(s, iou=0.5)
    assert not guided.passes({**s, "iou": 0.9}, spill=0.05)
    assert not guided.passes({**s, "iou": 0.9, "coverage": 0.01})
    assert not guided.passes({**s, "iou": 0.9, "fill": 0.5})


def test_guided_degenerate_inputs_are_clear_or_finite():
    g = disk(50, 50, 25, 25, 10)
    blank = guided.score(np.full((50, 50, 3), 128, np.uint8), g)  # nothing painted
    assert blank["iou"] == 0 and blank["fill"] == 0 and blank["spill"] == 0
    assert all(np.isfinite(v) for v in blank.values()) and not guided.passes(blank)
    with pytest.raises(ValueError, match="empty"):
        guided.score(np.zeros((50, 50, 3), np.uint8), np.zeros((50, 50), bool))
    tiny = guided.score(np.zeros((2, 2, 3), np.uint8), np.ones((2, 2), bool))  # smaller than the 6 px frame
    assert all(np.isfinite(v) for v in tiny.values())
    with pytest.raises(ValueError):
        guided.score(np.zeros((0, 5, 3), np.uint8), np.ones((5, 5), bool))
    small = paint(disk(100, 100, 50, 50, 25), (200, 30, 30), (240, 240, 240))  # another size is scaled to the guide
    assert guided.score(small, disk(200, 200, 100, 100, 50))["iou"] > 0.9
    rgba = np.dstack([small, np.full((100, 100), 255, np.uint8)])  # RGBA painted input is accepted
    assert guided.score(rgba, disk(100, 100, 50, 50, 25))["iou"] > 0.9


def test_load_mask_uses_alpha_or_luminance(tmp_path):
    g = disk(40, 40, 20, 20, 10)
    rgba = np.zeros((40, 40, 4), np.uint8)
    rgba[..., 3] = g * 255
    rgba[..., :3] = 255  # white everywhere: only the alpha tells the shape
    Image.fromarray(rgba).save(tmp_path / "a.png")
    Image.fromarray((g * 255).astype(np.uint8)).save(tmp_path / "l.png")
    assert (guided.load_mask(str(tmp_path / "a.png")) == g).mean() > 0.99
    assert (guided.load_mask(str(tmp_path / "l.png")) == g).all()


def test_check_guided_prints_three_decimals(tmp_path, capsys):
    import comfy
    g = disk(100, 100, 50, 50, 30)
    Image.fromarray(paint(g, (200, 30, 30), (240, 240, 240))).save(tmp_path / "p.png")
    Image.fromarray((g * 255).astype(np.uint8)).save(tmp_path / "m.png")
    comfy.cmd_check_guided(__import__("argparse").Namespace(image=str(tmp_path / "p.png"), mask=str(tmp_path / "m.png"), json=False))
    assert "PASS" in capsys.readouterr().out
    import re
    comfy_src = open(comfy.__file__, encoding="utf-8").read()
    assert ".3f}  fill" in comfy_src
