"""clip-check: an open mouth and a redrawn emblem are caught, a sway and a dark strand of hair are not."""
import importlib.util
import json

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import takes

pytestmark = pytest.mark.skipif(importlib.util.find_spec("cv2") is None, reason="needs opencv-python-headless")

MOUTH, STAR, EYES = "146,110,28,16", "140,170,40,40", ["118,66,24,14", "178,66,24,14"]


def picture(dx=0, mouth=0, star=True, shut=False, strand=False):
    f = np.full((240, 320, 3), (20, 200, 40), np.uint8)
    f[30:140, 100 + dx:220 + dx] = (245, 215, 200)
    f[30:50, 100 + dx:220 + dx] = (120, 100, 150)
    f[140:235, 90 + dx:230 + dx] = (90, 90, 110)
    for x in (118, 178):
        if shut:
            f[72:74, x + dx:x + 24 + dx] = (90, 60, 60)
        else:
            f[66:80, x + dx:x + 24 + dx] = (40, 90, 200)
    f[92:98, 158 + dx:162 + dx] = (225, 180, 165)
    f[117:119, 150 + dx:170 + dx] = (120, 80, 80)
    if mouth:
        f[114:114 + mouth, 152 + dx:168 + dx] = (190, 50, 60)
    if strand:
        f[50:135, 150 + dx:154 + dx] = (110, 95, 140)
    if star:
        f[175:205, 157 + dx:163 + dx] = f[187:193, 145 + dx:175 + dx] = (240, 210, 90)
    else:
        f[178:202, 148 + dx:172 + dx] = (240, 210, 90)
    return f


def run(monkeypatch, tmp_path, clips, *extra):
    Image.fromarray(picture()).save(tmp_path / "start.png")
    monkeypatch.setattr(comfy, "_clip_frames", lambda p, what="clip": clips[p])
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    argv = ["clip-check", *clips, "--start", str(tmp_path / "start.png"), "--mouth", MOUTH, "--part", f"star={STAR}"]
    comfy.main(argv + [x for e in EYES for x in ("--eye", e)] + list(extra))


def test_the_steady_take_comes_first_and_each_fault_is_named(monkeypatch, tmp_path, capsys):
    good = [picture(dx) for dx in (0, 1, 2, 1)]
    clips = {"open.mp4": good + [picture(1, mouth=9)] * 3, "star.mp4": good + [picture(star=False)],
             "good.mp4": good + [picture(strand=True)], "blink.mp4": good + [picture(shut=True)]}
    run(monkeypatch, tmp_path, clips, "--json")
    got = {r["clip"]: r for r in json.loads(capsys.readouterr().out)}
    assert list(got)[:2] == ["good.mp4", "blink.mp4"]
    assert got["good.mp4"]["result"] == "pass" and got["good.mp4"]["why"] == []
    assert got["blink.mp4"]["result"] == "look" and "eyes closed" in got["blink.mp4"]["why"][0]
    assert got["open.mp4"]["result"] == "reject" and "mouth open in 3 of 7" in got["open.mp4"]["why"][0]
    assert got["star.mp4"]["result"] == "reject" and "star changed" in got["star.mp4"]["why"][0]


def test_exit_1_only_when_every_take_is_rejected(monkeypatch, tmp_path):
    bad = [picture(mouth=9)] * 3
    with pytest.raises(SystemExit) as e:
        run(monkeypatch, tmp_path, {"a.mp4": bad})
    assert "every take is rejected" in str(e.value.code)
    run(monkeypatch, tmp_path, {"a.mp4": bad, "b.mp4": [picture()] * 3})


def test_a_barely_parted_mouth_is_a_look_unless_it_lasts():
    def rows(n, red):
        return [{"face": 1, "mouth": red if i < n else 0, "dark": 0, "eyes": None, "parts": {}} for i in range(20)]
    box = (0, 0, 33, 23)  # limit 19.7 pixels
    assert [takes.verdict(rows(n, red), box)["result"] for n, red in ((0, 0), (2, 20), (6, 20), (1, 45))] == \
        ["pass", "look", "reject", "reject"]


def test_a_mouth_painted_black_is_caught():
    import cv2
    f = picture()
    black = f.copy()
    black[114:122, 152:168] = (35, 25, 30)
    mouth = (146, 110, 28, 16)
    rows = takes.measure(cv2, f, [f, black], mouth, takes.face_around(mouth, (320, 240)), {})
    assert rows[0]["dark"] == 0 and rows[1]["mouth"] < 12 and rows[1]["dark"] > 80
    v = takes.verdict(rows, mouth)
    assert v["result"] == "look" and v["mouth_dark"] == 1 and "painted dark" in v["why"][0]


def test_a_darker_lip_line_is_not_an_open_mouth():
    """Measured on real takes: closed mouths reached 18 dark pixels in a 33 x 23 box, open ones 21 to 35."""
    def rows(dark):
        return [{"face": 1, "mouth": 0, "dark": dark, "eyes": None, "parts": {}}] * 4
    assert [takes.verdict(rows(n), (0, 0, 33, 23))["result"] for n in (12, 18, 21, 35)] == ["pass", "pass", "look", "look"]


def test_a_clear_eye_finds_the_face_when_the_rest_is_covered():
    import cv2
    f = picture()
    covered = np.roll(f, 3, axis=1)
    covered[82:140, 100:225] = np.random.default_rng(2).integers(60, 200, (58, 125, 3), np.uint8)
    covered[108:130, 145:180] = np.roll(picture(mouth=9), 3, axis=1)[108:130, 145:180]
    mouth, eye = (146, 110, 28, 16), (110, 58, 40, 24)
    face = (110, 84, 100, 52)  # a box of mostly flat skin, as in a profile
    blind = takes.measure(cv2, f, [covered], mouth, face, {})[0]
    assert blind["mouth"] is None
    assert takes.measure(cv2, f, [covered], mouth, face, {}, [eye])[0]["mouth"] > 50


def test_grey_hair_over_the_face_does_not_read_as_closed_eyes():
    """Skin was once taken from the whole face box, so hair there pulled it towards the iris colour."""
    import cv2
    f = picture()
    f[82:109, 100:220] = f[62:82, 142:178] = f[62:82, 100:118] = f[62:82, 202:220] = (110, 110, 140)  # most of the face
    faded = f.copy()
    for x in (118, 178):
        faded[66:80, x:x + 24] = (110, 140, 200)
    mouth = (146, 110, 28, 16)
    rows = takes.measure(cv2, f, [f, faded], mouth, takes.face_around(mouth, (320, 240)), {},
                         [takes.box(e, (320, 240), "--eye") for e in EYES])
    assert min(r["eyes"] for r in rows) > 0.9


def test_a_missing_face_is_unknown_not_a_pass(monkeypatch, tmp_path, capsys):
    gone = np.random.default_rng(1).integers(0, 255, (240, 320, 3), np.uint8)
    gone[160:220, 130:190] = picture()[160:220, 130:190]
    run(monkeypatch, tmp_path, {"a.mp4": [picture(), picture(), gone]}, "--json")
    r = json.loads(capsys.readouterr().out)[0]
    assert r["frames"][2]["mouth"] is None and r["unknown"] == 1 and r["result"] != "pass"


@pytest.mark.parametrize("bad", ["1,2,3", "0,0,4,4", "300,10,40,20", "a,b,c,d"])
def test_a_bad_box_is_refused(bad):
    with pytest.raises(takes.TakeError):
        takes.box(bad, (320, 240), "--mouth")


def test_a_clip_of_another_size_is_refused(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as e:
        run(monkeypatch, tmp_path, {"a.mp4": [picture()[:200]]})
    assert "320x200" in str(e.value.code)
