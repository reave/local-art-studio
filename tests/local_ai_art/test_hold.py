"""clip-hold: a badge that flutters stays as in frame 0, moves with the body, and everything else is left alone."""
import importlib.util

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import hold, provenance

pytestmark = pytest.mark.skipif(importlib.util.find_spec("cv2") is None, reason="needs opencv-python-headless")
AREA = "140,90 200,90 200,150 140,150"


def frame(dx=0, badge=0, light=0):
    f = np.full((240, 320, 3), (20, 220, 40), np.uint8)
    body = np.random.default_rng(3).integers(0, 40, (15, 20, 3), np.uint8).repeat(12, 0).repeat(10, 1) + 80
    body[30:90, 80:140] = 100  # plain plate under the badge
    f[40:220, 60 + dx:260 + dx] = body + light
    f[105 + badge:135 - badge, 160 + dx + badge:180 + dx + badge] = np.add((230, 190, 60), light)
    return f


def test_the_badge_stays_and_follows_the_body():
    import cv2
    frames = [frame(), frame(1, 5), frame(2, 8), frame(3, 4, light=6)]
    pts = hold.area(AREA, (320, 240))
    out, move, turn, misfit = hold.hold(cv2, frames, pts, hold.around(pts, (320, 240)))
    for got, dx, light in zip(out, (0, 1, 2, 3), (0, 0, 0, 6)):
        assert abs(got.astype(int) - frame(dx, light=light))[95:145, 148 + dx:192].mean() < 3
        assert (got[:, :100] == frame(dx, light=light)[:, :100]).all()
    assert len(misfit) == 4 and misfit[0] < 0.5
    assert 2.5 < move < 3.5 and turn < 1


def test_the_picture_shows_the_worst_fitting_frames():
    frames = [frame()] * 40
    picture, shown = hold.before_after(frames, frames, hold.area(AREA, (320, 240)), [0.0] * 17 + [9.0] + [0.0] * 22)
    assert 17 in shown and 0 in shown and 39 in shown and picture.shape[1] == len(shown) * 120


def test_a_figure_that_walks_off_is_refused():
    import cv2
    pts = hold.area(AREA, (320, 240))
    with pytest.raises(hold.HoldError, match="almost still|lost the area"):
        hold.hold(cv2, [frame(i * 4) for i in range(8)], pts, hold.around(pts, (320, 240)))


@pytest.mark.parametrize("bad", ["", "1,2 3,4", "1,2 3,4 900,5", "a,b c,d e,f", "1 2 3"])
def test_a_bad_area_is_refused(bad):
    with pytest.raises(hold.HoldError):
        hold.area(bad, (320, 240))


def test_the_command_keeps_the_licence_record_and_writes_a_picture_to_check(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    clip, out = tmp_path / "c.mp4", tmp_path / "o.mp4"
    comfy.write_frames(str(clip), [frame(), frame(1, 5), frame(1, 8)], 16, made_with=["wan.safetensors"])
    comfy.main(["clip-hold", str(clip), "--area", AREA, "--out", str(out)])
    assert list(provenance.read(str(out))) == list(provenance.read(str(clip))) != []
    assert len(comfy.read_frames(str(out))) == 3
    assert Image.open(tmp_path / "o_held.png").size == (3 * 120, 2 * 120)
    assert "_held.png" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        comfy.main(["clip-hold", str(clip), "--area", AREA, "--out", str(clip)])
