"""scene: what is figure and what is set, effects that go behind the figures, and the layered rig of drawn fighters."""
import json
import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from scipy import ndimage

import comfy
from lart_art import juice, matte, rig, scene

GUIDE = Path(__file__).resolve().parents[2] / "skills" / "local-ai-art" / "references" / "scene.md"
SIZE = (480, 270)
STYLE = """# Style
## Look
- look: cel-shaded OVA
## Frame
- size: 480x270
## Palette
- shadow: #1A1B26
- light: #F2EDE4
- accent: #FF4655
"""
CAST = """# Characters
## fighter-a
- look: a knight with a pale ponytail
- made: drawn
- rig: sword, ponytail, cape
- palette: hair #E9E2D2, cloth #2B3357, cape #FF4655
- lag: hair 3, cape 5
## fighter-b
- look: a rival with long dark hair
- made: drawn
- rig: lance, long hair
"""


def hall():
    r = np.random.default_rng(4)
    im = Image.new("RGB", SIZE, (70, 62, 54))
    d = ImageDraw.Draw(im)
    for _ in range(90):
        x, y, w, h = r.integers(0, SIZE[0]), r.integers(0, SIZE[1]), r.integers(8, 60), r.integers(8, 60)
        d.rectangle([int(x), int(y), int(x + w), int(y + h)], fill=tuple(int(v) for v in r.integers(30, 150, 3)))
    return np.asarray(im)


def fighter(back):
    """The picture with a figure and a thin lance in it, and where they are."""
    m = Image.new("L", SIZE)
    d = ImageDraw.Draw(m)
    d.ellipse([300, 60, 350, 110], fill=255)
    d.polygon([(300, 100), (360, 100), (390, 269), (270, 269)], fill=255)
    d.line([(40, 130), (320, 130)], fill=255, width=5)
    a = np.asarray(m)
    f = back.copy()
    f[a > 0] = (225, 228, 236)
    f[(a > 0) & (np.arange(SIZE[1])[:, None] > 180)] = (170, 40, 60)
    return f, a > 0


def overlap(a, b):
    return (a & b).sum() / (a | b).sum()


def whole(mask):
    return ndimage.label(mask, np.ones((3, 3)))[1] == 1


@pytest.fixture
def home(tmp_path, monkeypatch):
    d = tmp_path / "duel"
    (d / "shots").mkdir(parents=True)
    (d / "style.md").write_text(STYLE, encoding="utf-8")
    (d / "characters.md").write_text(CAST, encoding="utf-8")
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(comfy, "CONFIG", {})
    return d


def drawn_shot():
    return json.loads(re.findall(r"```json\n(.+?)```", GUIDE.read_text(encoding="utf-8"), re.S)[1])


def read(home, shot):
    p = home / "shots" / "01.json"
    p.write_text(json.dumps(shot), encoding="utf-8")
    return scene.read_shot(p, scene.load(home))


def _run(*args):
    comfy.main(["scene", *map(str, args)])


# ---------------------------------------------------------------- figure or set
@pytest.mark.parametrize("zoom,dx,dy,tone", [(1, 0, 0, 1), (1.04, -9, 4, 1), (0.97, 5, 0, 1.08)])
def test_the_figure_is_found_with_its_lance_when_the_set_drifts(zoom, dx, dy, tone):
    plate = hall()
    moved = np.clip(matte._placed(plate, zoom, dx, dy) * tone, 0, 255).astype(np.uint8)
    f, true = fighter(moved)
    m = matte.figures(f, plate) > 127
    assert overlap(m, true) > 0.9
    assert m[128:133, 45:300].any(0).all()                       # the lance is there from end to end


def test_another_view_of_the_set_is_refused_and_so_is_an_empty_frame():
    with pytest.raises(matte.MatteError, match="another view"):
        matte.figures(255 - hall()[:, ::-1], hall())
    with pytest.raises(matte.MatteError, match="nothing"):
        matte.figures(hall(), hall())


def test_a_matte_next_to_the_clip_is_used_and_its_size_is_checked(tmp_path):
    clip = tmp_path / "a.mp4"
    assert matte.given(clip, 7, SIZE) is None
    folder = tmp_path / "a.matte"
    folder.mkdir()
    im = Image.new("RGBA", SIZE, (9, 9, 9, 0))
    im.paste((9, 9, 9, 255), (10, 10, 50, 50))
    im.save(folder / "0007.png")
    assert matte.given(clip, 7, SIZE).sum() == 1600 * 255
    assert matte.given(clip, 77, SIZE) is None
    with pytest.raises(matte.MatteError, match="480x270"):
        matte.given(clip, 7, (64, 64))


# ---------------------------------------------------------------- effects behind the figure
def test_an_impact_frame_is_one_whole_shape_on_one_tone():
    f, true = fighter(hall())
    mask = (true * 255).astype(np.uint8)
    out = juice.impact(f, dark="#000000", light="#FFFFFF", figure=mask)[..., 0]
    away = ~ndimage.binary_dilation(true, iterations=3)
    assert (out[away] == 255).all()                               # nothing of the set is left
    assert (out[130, 45:295] < 60).all() and whole(out < 100)     # the lance doesn't break up
    assert (juice.impact(f, inverted=False, figure=mask)[..., 0][away] == 0).all()


@pytest.mark.parametrize("way", [{"angle": 180}, {"at": (0.1, 0.5)}])
def test_speed_lines_pass_behind_the_figure(way):
    f, true = fighter(hall())
    out = juice.lines(f, 3, clear=0, count=200, strength=1, figure=(true * 255).astype(np.uint8), **way)
    assert (out[true] == f[true]).all() and (out[~true] != f[~true]).any(1).mean() > 0.05


def test_the_mask_moves_with_the_camera_shake(home):
    f, true = fighter(hall())
    s = scene.load(home)
    d = {"name": "x", "phases": [{"name": "strike", "frames": [0, 1]}, {"name": "impact", "frames": [2, 3]}],
         "effects": [{"kind": "shake", "frame": 2, "angle": 0, "travel": 0.6}, {"kind": "impact", "frames": [2, 2]}]}
    out = scene.finish([f] * 4, s, d, {2: (true * 255).astype(np.uint8)})
    dark = out[2][..., 0] < 100
    figure = (np.abs(out[3].astype(int) - f).sum(2) > 0).any()    # the camera did move
    assert figure and whole(dark)


# ---------------------------------------------------------------- the rig
def puppet(text="sword, ponytail, cape", **t):
    return rig.build("a", {"rig": text, "lag": {"hair": 3, "cape": 5}, **t})


def shot(rows, r=None, **kw):
    return rig.Shot({"a": r or puppet()}, rows, Image.new("RGB", SIZE, "#8090A0"), SIZE, "#1A1B26", "#1A1B26", **kw)


def at(name, x=0.5, **more):
    return {**rig.BASE, **rig.pose({"pose": name, **more}), "at": x}


@pytest.mark.parametrize("name", rig.POSES)
def test_every_pose_stands_on_the_ground_with_limbs_of_one_length(name):
    r = puppet()
    b, rest = rig.bones(r, at(name)), rig.bones(r, rig.REST)
    for part in ("front-thigh", "front-shin", "back-thigh", "back-shin", "arm-upper", "arm-fore", "off-upper", "off-fore", "torso"):
        assert rig._len(b[part]) == pytest.approx(rig._len(rest[part]), abs=0.02), part
    for i, side in enumerate(("back", "front")):
        assert b[f"{side}-foot"][0] == pytest.approx([rig.POSES[name]["feet"][i], 0.26], abs=0.25)
    f, m = shot([{"a": (at(name), 0)}]).frame(0)
    assert f.shape == (270, 480, 3) and m.shape == (270, 480) and whole(m > 127)


def test_the_cape_trails_a_move_then_settles():
    r = puppet("cape")
    rows = [{"a": (at("guard", 0.2 if k < 3 else 0.6), k)} for k in range(30)]
    s = shot(rows, r)

    def behind(i):
        m = s.frame(i)[1] > 127
        body = (rows[i]["a"][0]["at"]) * SIZE[0]
        return body - np.flatnonzero(m.any(0)).min()
    assert behind(3) > behind(2) + 30                             # left behind when she darts off
    assert behind(3) > behind(9) > behind(29) - 1
    assert abs(behind(29) - behind(2)) <= 1


def test_nothing_trails_on_in_a_freeze_and_two_figures_share_the_light(home):
    d, bad, look = read(home, {**drawn_shot(), "set": None})
    assert not bad and not look
    rows = scene.poses(scene.load(home), d)
    assert rows[18] == rows[19] == rows[20] == rows[17] and rows[21] != rows[20]
    assert rows[0]["fighter-a"][0]["crouch"] != rows[14]["fighter-a"][0]["crouch"]
    assert rows[17]["fighter-a"][0]["at"] == pytest.approx(0.4) and rows[14]["fighter-a"][0]["squash"] == pytest.approx(0.1)
    s = scene.drawn(scene.load(home), {**d, "effects": []})
    assert s.facing == {"fighter-a": 1, "fighter-b": -1}
    # mirrored in pose, not in light: a mirrored picture of the one differs from the other
    r = puppet("")
    pair = rig.Shot({"a": r, "b": r}, [{"a": (at("guard", 0.25), 0), "b": (at("guard", 0.75), 0)}], Image.new("RGB", SIZE), SIZE, "#1A1B26", "#1A1B26")
    f, m = pair.frame(0)
    both = ndimage.binary_erosion((m > 127) & (m[:, ::-1] > 127), iterations=3)
    assert np.abs(m.astype(int) - m[:, ::-1]).mean() < 1.5 and np.abs(f.astype(int) - f[:, ::-1])[both].mean() > 2


def test_a_smear_takes_the_place_of_the_arm_and_stays_above_the_ground(home):
    d, bad, _ = read(home, drawn_shot())
    s = scene.load(home)
    with_it, without = scene.drawn(s, d), scene.drawn(s, {**d, "effects": []})
    a, b = with_it.frame(15), without.frame(15)
    assert (a[1] > 127).sum() > (b[1] > 127).sum() * 1.1
    assert not (a[1][round(270 * 0.93):] > 127).any()
    assert (with_it.frame(17)[0] == without.frame(17)[0]).all()


def test_a_painted_layer_lies_where_the_drawn_one_was():
    r = puppet()
    names = [n for n in rig.LAYERS if n not in ("cape", "hair-back", "hair-front")]
    sheets = {n: rig.sheet(r, "#1A1B26", "#1A1B26", n) for n in names}
    assert all(im.getbbox() and im.size == rig.SHEET for im in sheets.values())
    for facing in (1, -1):
        got = []
        for pictures in ({}, sheets):
            s = shot([{"a": (at("lunge"), 0)}], {**r, "pictures": pictures})
            s.facing["a"] = facing
            got.append(s.frame(0)[1] > 127)
        assert overlap(*got) > 0.93


@pytest.mark.parametrize("change,says", [
    ({"poses": {"fighter-a": "guard"}}, "each character's first pose"),
    ({"poses": {"fighter-a": "guard", "fighter-b": {"at": 0.7}}}, "'at' must say where"),
    ({"poses": {"fighter-a": {"pose": "flying", "at": 0.2}, "fighter-b": {"at": 0.7}}}, "no pose called 'flying'"),
    ({"poses": {"fighter-a": {"lean": 500, "at": 0.2}, "fighter-b": {"at": 0.7}}}, "lean must be"),
    ({"poses": {"fighter-a": {"arm": 90, "at": 0.2}, "fighter-b": {"at": 0.7}}}, "arm must be two numbers"),
    ({"stage": {"height": 0}}, "stage takes height"),
])
def test_a_wrong_pose_is_named(home, change, says):
    _, bad, _ = read(home, {**drawn_shot(), **change})
    assert says in "\n".join(bad)


def test_poses_need_a_rig_no_clips_and_a_moving_part(home):
    d = drawn_shot()
    d["phases"][0]["clip"] = "a.mp4:0-3"
    d["phases"][2]["poses"] = {"fighter-a": "guard"}
    said = "\n".join(read(home, d)[1])
    assert "not both" in said and "nothing moves here" in said
    far = drawn_shot()
    far["poses"]["fighter-b"]["at"] = 0.98
    assert "nearest weapon" in "\n".join(read(home, far)[2])
    p = home / "characters.md"
    p.write_text(CAST.replace("- made: drawn\n- rig: lance", "- made: painted\n- rig: lance"), encoding="utf-8")
    with pytest.raises(scene.SceneError, match="animated whole"):
        scene.load(home)
    p.write_text(CAST.replace("lance, long hair", "halberd"), encoding="utf-8")
    with pytest.raises(scene.SceneError, match="'halberd' is not one of"):
        scene.load(home)


def test_rig_writes_layers_and_never_over_painted_ones(home, capsys):
    _run("rig", home, "--who", "fighter-a")
    folder = home / "characters" / "fighter-a"
    assert {p.stem for p in folder.glob("*.png")} == set(rig.LAYERS) and (home / "out" / "fighter-a_poses.jpg").is_file()
    Image.new("RGBA", rig.SHEET, (0, 255, 0, 255)).save(folder / "torso.png")
    _run("rig", home, "--who", "fighter-a")
    with Image.open(folder / "torso.png") as im:
        assert im.getpixel((0, 0)) == (0, 255, 0, 255)


def test_cut_draws_a_shot_without_any_clip(home):
    pytest.importorskip("av")
    scene.lock(home, "ok")
    (home / "shots" / "01.json").write_text(json.dumps(drawn_shot()), encoding="utf-8")
    _run("cut", home)
    frames = comfy.read_frames(str(home / "out" / "film.mp4"))
    assert len(frames) == 72 and frames[0].shape == (270, 480, 3)
    assert ((frames[18] < 70) | (frames[18] > 200)).all(2).mean() > 0.9


def test_cut_keeps_the_set_out_of_the_impact_frame_or_says_so(home, capsys):
    pytest.importorskip("av")
    f, true = fighter(hall())
    (home / "takes").mkdir()
    comfy.write_frames(str(home / "takes" / "a.mp4"), [f] * 60, 24, crf="8")
    Image.fromarray(hall()).save(home / "hall.png")
    (home / "style.md").write_text(STYLE + "## Files\n- file hall: hall.png\n", encoding="utf-8")
    scene.lock(home, "ok")
    d = {"beat": "Fighter A thrusts a lance at the wall", "characters": ["fighter-a"], "camera": "Side view, still", "set": "hall", "frames": 60,
         "phases": [{"name": n, "frames": x, "does": "She drives the lance on", "clip": f"takes/a.mp4:{x[0]}-{x[1]}"}
                    for n, x in (("anticipation", [0, 11]), ("strike", [12, 14]), ("impact", [15, 17]), ("follow-through", [18, 59]))],
         "effects": [{"kind": "impact", "frames": [15, 15]}]}
    for named, clean in ((True, True), (False, False)):
        (home / "shots" / "01.json").write_text(json.dumps(d if named else {**d, "set": None}), encoding="utf-8")
        _run("cut", home)
        hit = comfy.read_frames(str(home / "out" / "01.mp4"))[15].min(2)
        away = ~ndimage.binary_dilation(true, iterations=5)
        assert ((hit[away] > 190).mean() > 0.995) == clean
        assert ("no figure found" in capsys.readouterr().out) == (not clean)
