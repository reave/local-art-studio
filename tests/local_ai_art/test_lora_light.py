"""Lighting that shows, and captions that match (plan 7 Task 8). Synthetic images; no GPU."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import comfy
from lart_art import batch
from lart_art.lora import captions, dataset, light
from test_lora_dataset import Fake, ds_dir, items, make, runner


@pytest.fixture(autouse=True)
def picks_need_no_words(monkeypatch):
    """Most tests here use plain colour squares with no prompt; test_expand_words.py covers the refusal."""
    monkeypatch.setattr(dataset, "_need_words", lambda *a: None)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = {"stack_dir": str(tmp_path / "stack"), "licenses_accepted": {}}
    monkeypatch.setattr(comfy, "CONFIG", c)
    return c


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(comfy, "run_batch_file", f)
    return f


def figure(path, body=(150, 150, 150), bg=(200, 200, 200), size=(100, 160)):
    """A grey figure on a flat backdrop (the shape `lora` picks have)."""
    im = Image.new("RGB", size, bg)
    ImageDraw.Draw(im).rectangle([30, 20, 70, 140], fill=body)
    im.save(path)
    return str(path)


def mean_in_figure(path):
    a = np.asarray(Image.open(path).convert("RGB"), float)
    return a[40:120, 35:65].reshape(-1, 3).mean(0)


# ------------------------------------------------------------ the grade
def test_grade_applies_gains_gamma_and_gradient(tmp_path):
    src = figure(tmp_path / "s.png")
    base = mean_in_figure(src)
    warm = mean_in_figure(light.grade(src, "warm sunset backlight, long shadows", tmp_path / "w.png"))
    cold = mean_in_figure(light.grade(src, "moonlight, cold blue highlights", tmp_path / "c.png"))
    assert warm[0] > warm[2] and cold[2] > cold[0]  # warm leans red, moonlight leans blue
    assert cold.mean() < base.mean()  # the gamma darkens the moonlit one
    # the gradient: dramatic side lighting is brighter on its side (angle 180 = left) than on the other
    side = np.asarray(Image.open(light.grade(src, "dramatic side lighting, deep shadows", tmp_path / "d.png")), float)
    assert side[:, :20].mean() > side[:, -20:].mean() * 1.3


def test_an_unknown_phrase_and_flat_studio_light_leave_the_pick_unchanged(tmp_path):
    src = figure(tmp_path / "s.png")
    for phrase in ("flat even studio lighting", "a phrase nobody graded"):
        got = np.asarray(Image.open(light.grade(src, phrase, tmp_path / "g.png")))
        assert np.abs(got.astype(int) - np.asarray(Image.open(src)).astype(int)).max() <= 1


def test_every_lighting_phrase_has_a_grade():
    assert set(light.GRADES) == set(dataset.LIGHTING)


def test_structured_lighting_starts_each_job_from_the_pick_graded_to_its_phrase(cfg, tmp_path, fake):
    make(cfg)
    pick = figure(tmp_path / "in" / "p0.png") if (tmp_path / "in").mkdir() is None else None
    dataset.add(cfg, "hero", [pick], source="user-own")
    its = items(cfg)
    its[0]["prompt"] = "1girl, red coat"
    (ds_dir(cfg) / "items.json").write_text(json.dumps(its), encoding="utf-8")
    dataset.expand(cfg, "hero", lighting=8, run_batch=runner())
    jobs = fake.calls[0]["jobs"]
    by_phrase = {next(p for p in dataset.LIGHTING if p in j["prompt"]): j for j in jobs}
    assert len(by_phrase) == 8
    raw = ds_dir(cfg) / items(cfg)[0]["file"]
    for phrase, j in by_phrase.items():
        init = Path(j["init"])
        assert init.is_file() and init != raw and init.parent.name == "guides" and init.parent.parent.name == "exp"
        want = light.grade(raw, phrase, tmp_path / "want.png")
        assert np.array_equal(np.asarray(Image.open(init)), np.asarray(Image.open(want)))
        assert j["denoise"] == 0.55 and j["controls"][0]["model"] == "cn_canny"
    cold, warm = (mean_in_figure(by_phrase[p]["init"]) for p in
                  ("moonlight, cold blue highlights", "warm sunset backlight, long shadows"))
    assert cold[2] > cold[0] and warm[0] > warm[2]
    # the canny guide still reads the pick, not the grade
    assert Path(by_phrase[dataset.LIGHTING[0]]["controls"][0]["image"]).is_file()


def test_subtle_lighting_keeps_the_pick_as_its_init_with_no_grade(cfg, tmp_path, fake):
    make(cfg)
    (tmp_path / "in").mkdir()
    dataset.add(cfg, "hero", [figure(tmp_path / "in" / "p0.png")], source="user-own")
    dataset.expand(cfg, "hero", lighting=3, lighting_mode="subtle", run_batch=runner())
    for j in fake.calls[0]["jobs"]:
        assert j["init"].endswith("p0.png") and "controls" not in j and j["denoise"] == 0.35


# ------------------------------------------------------------ the measurement
def test_measure_reads_the_figure_against_the_pick(tmp_path):
    pick = figure(tmp_path / "p.png")
    same = light.measure(pick, pick)
    assert same["shift"] == 0 and same["lum"] == 0
    bright = light.measure(pick, figure(tmp_path / "b.png", body=(200, 200, 200)))
    assert bright["lum"] > 0.15 and bright["shift"] >= bright["lum"]
    tint = light.measure(pick, figure(tmp_path / "t.png", body=(130, 150, 185)))
    assert tint["hue"] > 0.03 and tint["shift"] > light.LIGHT_TAG_MIN
    # a backdrop that changes alone does not read as a lit figure (the pick's figure mask is used)
    bg_only = light.measure(pick, figure(tmp_path / "g.png", bg=(90, 90, 90)))
    assert bg_only["shift"] < light.LIGHT_TAG_MIN


def test_expand_stores_the_measured_shift_on_each_lighting_item(cfg, tmp_path, fake):
    make(cfg)
    (tmp_path / "in").mkdir()
    dataset.add(cfg, "hero", [figure(tmp_path / "in" / "p0.png", size=(300, 500))], source="user-own")
    dataset.expand(cfg, "hero", lighting=2, run_batch=runner())
    got = [i for i in items(cfg) if i["origin"] == "lighting"]
    assert len(got) == 2
    for i in got:
        assert set(i["light_shift"]) == {"lum", "hue", "shift"}


# ------------------------------------------------------------ the captions
def _lit_set(cfg, tmp_path, body, shift=None, prompt="soft overcast daylight, gentle shading"):
    make(cfg)
    (tmp_path / "in").mkdir(exist_ok=True)
    dataset.add(cfg, "hero", [figure(tmp_path / "in" / "p0.png")], source="user-own")
    its = items(cfg)
    ds = ds_dir(cfg)
    figure(ds / "exp" / "lit.png", body=body) if (ds / "exp").mkdir(exist_ok=True) is None else None
    extra = {"light_shift": shift} if shift else {}
    its.append(dataset._item("exp/lit.png", "lighting", "user-own", "kept", parent=its[0]["file"], prompt=prompt, **extra))
    its[0]["status"] = "kept"
    dataset.save_items(cfg, "hero", its)
    return its


def _caption_of(cfg, stem_part):
    (f,) = [f for f in (ds_dir(cfg) / "img").glob("*/*.txt") if stem_part in f.name]
    return f.read_text(encoding="utf-8")


def test_a_lighting_tag_is_written_when_the_measured_shift_passes(cfg, tmp_path):
    _lit_set(cfg, tmp_path, (150, 150, 150), shift={"lum": -0.2, "hue": 0.0, "shift": 0.2})
    r = captions.build(cfg, "hero")
    assert "soft overcast daylight, gentle shading" in _caption_of(cfg, "lit")
    assert not any("too subtle" in w for w in r["warnings"])


def test_a_lighting_tag_is_withheld_below_the_threshold_and_build_lists_the_image(cfg, tmp_path):
    _lit_set(cfg, tmp_path, (150, 150, 150), shift={"lum": 0.01, "hue": 0.0, "shift": 0.01})
    r = captions.build(cfg, "hero")
    text = _caption_of(cfg, "lit")
    assert "overcast" not in text and "shading" not in text and text.startswith("a painting of zkhero")
    (w,) = [w for w in r["warnings"] if "lighting too subtle to tag" in w]
    assert "exp/lit.png" in w


def test_the_threshold_is_the_module_constant(cfg, tmp_path):
    just = light.LIGHT_TAG_MIN
    _lit_set(cfg, tmp_path, (150, 150, 150), shift={"lum": just, "hue": 0.0, "shift": just})
    captions.build(cfg, "hero")
    assert "overcast" in _caption_of(cfg, "lit")  # exactly at the threshold passes


def test_an_unmeasured_lighting_image_is_measured_at_build_and_stored(cfg, tmp_path):
    _lit_set(cfg, tmp_path, (150, 150, 150))  # same light as the pick: shift 0
    r = captions.build(cfg, "hero")
    assert "overcast" not in _caption_of(cfg, "lit")
    (lit,) = [i for i in items(cfg) if i["origin"] == "lighting"]
    assert lit["light_shift"]["shift"] == 0 and any("lighting too subtle to tag" in w for w in r["warnings"])


def test_an_unmeasured_image_with_a_visible_change_keeps_its_tag(cfg, tmp_path):
    _lit_set(cfg, tmp_path, (110, 140, 200))
    captions.build(cfg, "hero")
    assert "overcast" in _caption_of(cfg, "lit")
    (lit,) = [i for i in items(cfg) if i["origin"] == "lighting"]
    assert lit["light_shift"]["shift"] >= light.LIGHT_TAG_MIN


def test_an_unmeasured_image_whose_pick_is_gone_keeps_its_tag(cfg, tmp_path):
    its = _lit_set(cfg, tmp_path, (150, 150, 150))
    (ds_dir(cfg) / its[0]["file"]).unlink()
    its[0]["status"] = "rejected"
    dataset.save_items(cfg, "hero", its)
    r = captions.build(cfg, "hero")
    assert "overcast" in _caption_of(cfg, "lit") and not any("too subtle" in w for w in r["warnings"])


def _approve(cfg, h):
    meta = dataset.load_meta(cfg, "hero")
    meta["approval"] = {"dataset_hash": h, "by": "owner", "said": "ok", "at": "2026-12-01T00:00:00"}
    dataset._write_json(ds_dir(cfg) / "meta.json", meta)


def test_build_says_an_earlier_approval_no_longer_applies_when_a_withheld_tag_changes_the_captions(cfg, tmp_path):
    _lit_set(cfg, tmp_path, (150, 150, 150), shift={"lum": 0.2, "hue": 0.0, "shift": 0.2})
    first = captions.build(cfg, "hero")
    _approve(cfg, first["dataset_hash"])
    again = captions.build(cfg, "hero")  # nothing changed: the approval still holds
    assert not any("approval" in w for w in again["warnings"])
    its = dataset.load_items(cfg, "hero")
    for i in its:
        if i["origin"] == "lighting":
            i["light_shift"] = {"lum": 0.0, "hue": 0.0, "shift": 0.0}  # as if re-measured: now too subtle
    dataset.save_items(cfg, "hero", its)
    r = captions.build(cfg, "hero")
    assert any("an earlier approval no longer applies" in w for w in r["warnings"])


def test_build_without_an_approval_says_nothing_about_one(cfg, tmp_path):
    _lit_set(cfg, tmp_path, (150, 150, 150), shift={"lum": 0.0, "hue": 0.0, "shift": 0.0})
    assert not any("approval" in w for w in captions.build(cfg, "hero")["warnings"])
