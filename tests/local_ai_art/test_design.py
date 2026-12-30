"""The design check passes a picture only when every part was judged and none drifted."""
import json

import pytest
from PIL import Image, ImageChops

import comfy
from lart_art import design

PARTS = {"hair": "short, silver", "eyes": "blue", "cape": "dark, brown lining"}
SAME = {p: ("same", "") for p in PARTS}


def picture(path, color=(90, 90, 120), size=(83, 121)):
    Image.new("RGB", size, color).save(path)
    return str(path)


@pytest.fixture
def knight(tmp_path):
    d = str(tmp_path / "knight")
    design.new(d, [picture(tmp_path / "master.png")], PARTS, "Yes, use picture 7")
    return d


@pytest.fixture
def new(tmp_path):
    return picture(tmp_path / "new.png", (200, 180, 60))


def test_a_picture_nobody_judged_is_not_a_pass(knight, new):
    r = design.check(knight, [new])
    assert not r["ok"] and r["needs_eyes"] == [new] and r["drift"] == []
    assert r["pictures"][0]["result"] == "needs-eyes"


def test_every_part_the_same_is_a_match_and_a_hidden_part_is_allowed(knight, new):
    design.judge(knight, new, {**SAME, "cape": ("hidden", "close-up of the face")})
    r = design.check(knight, [new])
    assert r["ok"] and r["pictures"][0]["parts"]["cape"] == {"result": "hidden", "reason": "close-up of the face"}


def test_one_drifted_part_fails_the_picture_and_the_whole_set(knight, new, tmp_path):
    other = picture(tmp_path / "other.png", (1, 2, 3))
    design.judge(knight, other, SAME)
    design.judge(knight, new, {**SAME, "hair": ("drift", "blonde")})
    r = design.check(knight, [other, new])
    assert not r["ok"] and r["drift"] == [new] and r["needs_eyes"] == []


def test_an_unsure_part_is_left_for_the_user_and_its_reason_is_shown(knight, new):
    design.judge(knight, new, {**SAME, "cape": ("unsure", "the master doesn't show the back")})
    r = design.check(knight, [new])
    assert not r["ok"] and r["needs_eyes"] == [new] and r["drift"] == []
    assert "back" in r["pictures"][0]["parts"]["cape"]["reason"]


@pytest.mark.parametrize("size", [(1344, 768), (832, 1216), (1024, 1024)])
def test_the_sheet_enlarges_every_shape_and_wraps_long_words(tmp_path, size):
    """A wide picture's close-up used to be no bigger, and long descriptions ran off the page."""
    d, out = str(tmp_path / "k"), str(tmp_path / "s.jpg")
    long = {"weapon": "a smooth pale lance with a gold collar " * 12}
    design.new(d, [picture(tmp_path / "m.png", size=size)], long, "yes")
    marked = Image.new("RGB", size, "white")
    marked.paste("red", (size[0] // 2 - 50, 20, size[0] // 2 + 50, 120))
    marked.save(tmp_path / "n.png")
    pages = [Image.open(x).convert("RGB") for x in design.sheet(d, str(tmp_path / "n.png"), out)[0]]
    assert _red_width(pages[1]) > 1.3 * _red_width(pages[0])
    edge = pages[0].crop((pages[0].width - 8, pages[0].height - 60, pages[0].width, pages[0].height)).convert("L")
    assert edge.getextrema()[0] > 200


def _red_width(page):
    box = page.split()[1].point(lambda v: 255 if v < 100 else 0).crop((page.width // 2, 40, page.width, page.height))
    red = page.crop((page.width // 2, 40, page.width, page.height)).split()[0].point(lambda v: 255 if v > 200 else 0)
    box = ImageChops.multiply(box, red).getbbox()
    return box[2] - box[0] if box else 0


def test_a_small_figure_is_enlarged_and_its_feet_are_shown(tmp_path):
    """The close-up used to show the upper middle of the picture: mostly background, and never her boots."""
    d = str(tmp_path / "k")
    design.new(d, [picture(tmp_path / "m.png", size=(832, 1216))], {"boots": "red"}, "yes")
    im = Image.new("RGB", (832, 1216), (200, 200, 200))
    im.paste("navy", (600, 500, 700, 900))
    im.paste("red", (600, 860, 700, 900))
    im.save(tmp_path / "n.png")
    whole, upper, lower = (Image.open(x).convert("RGB") for x in design.sheet(d, str(tmp_path / "n.png"), str(tmp_path / "s.jpg"))[0])
    assert _red_width(upper) == 0
    assert _red_width(lower) > 3 * _red_width(whole)


def test_one_dark_corner_is_still_a_plain_background():
    im = Image.new("RGB", (400, 600), (200, 200, 200))
    im.paste((150, 150, 150), (380, 580, 400, 600))
    im.paste("navy", (150, 200, 250, 400))
    x0, y0, x1, y1 = design._subject(im)
    assert x0 > 100 and y0 > 150


def test_a_painted_background_is_reported_and_a_box_enlarges_the_figure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "init", lambda: None)
    d, n = str(tmp_path / "k"), str(tmp_path / "n.png")
    design.new(d, [picture(tmp_path / "m.png", size=(832, 1216))], {"boots": "red"}, "yes")
    im = Image.new("RGB", (832, 1216), "white")
    im.paste("black", (0, 0, 416, 1216))
    im.paste("red", (600, 860, 700, 900))
    im.save(n)
    comfy.main(["design", "sheet", d, n, "--out", str(tmp_path / "a")])
    assert "WARNING" in (err := capsys.readouterr().err) and "--box new=" in err
    comfy.main(["design", "sheet", d, n, "--out", str(tmp_path / "b"), "--box", "new=550,500,200,420"])
    assert "--box new=" not in capsys.readouterr().err
    widths = [_red_width(Image.open(tmp_path / x / "01-n-check-lower.jpg").convert("RGB")) for x in "ab"]
    assert widths[1] > 2 * widths[0]
    for bad in ("new=1,2,3", "2=1,1,5,5", "new=5000,0,10,10"):
        with pytest.raises(SystemExit):
            comfy.main(["design", "sheet", d, n, "--out", str(tmp_path / "c"), "--box", bad])


def test_a_box_around_a_face_is_shown_whole(tmp_path):
    """The close-up kept the middle 60% of a square box, which cut off her nose."""
    d, n = str(tmp_path / "k"), str(tmp_path / "n.png")
    design.new(d, [picture(tmp_path / "m.png", size=(400, 400))], {"face": "calm"}, "yes")
    im = Image.new("RGB", (800, 800), "white")
    im.paste("red", (300, 300, 500, 500))
    im.save(n)
    paths, _ = design.sheet(d, n, str(tmp_path / "s.jpg"), boxes={"new": (300, 300, 200, 200)})
    for path in paths[1:]:
        assert _red_width(Image.open(path).convert("RGB")) >= 990


def test_every_master_stands_beside_the_new_picture(tmp_path):
    """A back view has to be compared with the approved back, not with the front."""
    d = str(tmp_path / "k")
    masters = [str(tmp_path / f"{c}.png") for c in ("red", "blue")]
    for path, c in zip(masters, ("red", "blue")):
        Image.new("RGB", (600, 900), c).save(path)
    Image.new("RGB", (600, 900), "green").save(tmp_path / "n.png")
    design.new(d, masters, {"cape": "navy"}, "yes")
    page = Image.open(design.sheet(d, str(tmp_path / "n.png"), str(tmp_path / "s.jpg"))[0][0]).convert("RGB")
    y, third = 200, page.width // 3
    seen = [page.getpixel((third * n + third // 2, y)) for n in range(3)]
    assert [max(range(3), key=px.__getitem__) for px in seen] == [0, 2, 1]  # red, blue, green


def test_an_answer_belongs_to_the_exact_picture(knight, new):
    design.judge(knight, new, SAME)
    picture(new, (200, 180, 61))
    assert design.check(knight, [new])["needs_eyes"] == [new]


def test_an_answer_does_not_count_for_a_changed_design(knight, new):
    design.judge(knight, new, SAME)
    p = f"{knight}/design.json"
    d = json.load(open(p, encoding="utf-8"))
    d["parts"]["eyes"] = "green"
    json.dump(d, open(p, "w", encoding="utf-8"))
    assert design.check(knight, [new])["needs_eyes"] == [new]


def test_a_swapped_master_is_refused(knight, new):
    picture(f"{knight}/master-1.png", (0, 0, 0))
    with pytest.raises(design.DesignError, match="not the picture that was approved"):
        design.check(knight, [new])


@pytest.mark.parametrize("parts, say", [
    ({"hair": ("same", "")}, "no answer for: eyes, cape"),
    ({**SAME, "sword": ("same", "")}, "not a part of this design: sword"),
    ({**SAME, "eyes": ("drift", " ")}, "say why"),
    ({**SAME, "eyes": ("fine", "")}, "not one of"),
    ({p: ("hidden", "too dark") for p in PARTS}, "every part is hidden"),
])
def test_a_half_answer_is_refused_and_records_nothing(knight, new, parts, say):
    with pytest.raises(design.DesignError, match=say):
        design.judge(knight, new, parts)
    assert design.check(knight, [new])["needs_eyes"] == [new]


def test_a_design_needs_the_users_words_and_is_never_overwritten(knight, tmp_path):
    m = picture(tmp_path / "m.png")
    with pytest.raises(design.DesignError, match="--said"):
        design.new(str(tmp_path / "x"), [m], PARTS, " ")
    assert not (tmp_path / "x").exists()
    with pytest.raises(design.DesignError, match="already exists"):
        design.new(knight, [m], PARTS, "yes")


def test_the_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "init", lambda: None)
    d, m, n = str(tmp_path / "k"), picture(tmp_path / "m.png"), picture(tmp_path / "n.png", (1, 1, 1))
    comfy.main(["design", "new", d, "--master", m, "--part", "hair=short, silver", "--part", "eyes=blue", "--said", "yes"])
    comfy.main(["design", "sheet", d, n, "--out", str(tmp_path / "s")])
    assert sorted(x.name for x in (tmp_path / "s").iterdir()) == [
        "01-n-check-lower.jpg", "01-n-check-upper.jpg", "01-n-check.jpg"]
    with pytest.raises(SystemExit) as e:
        comfy.main(["design", "check", d, n])
    assert e.value.code == 1
    with pytest.raises(SystemExit) as e:
        comfy.main(["design", "judge", d, n, "--part", "hair=drift:blonde", "--part", "eyes=same"])
    assert e.value.code == 1 and "hair: drift: blonde" in capsys.readouterr().out
    comfy.main(["design", "judge", d, n, "--part", "hair=same", "--part", "eyes=same", "--json"])
    assert json.loads(capsys.readouterr().out)["ok"] is True
