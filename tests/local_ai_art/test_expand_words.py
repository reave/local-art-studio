"""A LoRA picture is never generated from words that don't say what the subject looks like."""
import json
from pathlib import Path

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

import comfy
from lart_art import graphs, provenance
from lart_art.lora import dataset

DESIGN = "1girl, silver hair, blue eyes, white breastplate, navy pauldrons"


@pytest.fixture
def cfg(tmp_path):
    return {"stack_dir": str(tmp_path / "stack"), "licenses_accepted": {}}


def picture(path, wf=None):
    info = PngInfo()
    if wf:
        info.add_text("prompt", json.dumps(wf))
    Image.new("RGB", (832, 1216), (90, 90, 120)).save(path, pnginfo=info)
    return str(path)


def graph(**kw):
    return graphs.build_image("noobai", DESIGN, "bad hands", (832, 1216), 1, catalogue=comfy.load_manifest(), **kw)


def expand(cfg, **kw):
    jobs = []

    def run_batch(path, *a, **k):
        jobs.extend(json.loads(Path(path).read_text(encoding="utf-8")))
        return {"done": [], "skipped": [], "failed": []}
    dataset.expand(cfg, "hero", run_batch=run_batch, **kw)
    return jobs


def hero(cfg, picture, kind="character"):
    dataset.new(cfg, "hero", kind, base="noobai", triggers=["zk_hero"], class_tag="1girl")
    dataset.add(cfg, "hero", [picture], source="generated-local")


@pytest.mark.parametrize("kw", [{}, {"hires": 1.5}, {"controls": [{"model": "cn_canny", "image": "g.png"}]},
                                {"loras": [{"name": "x"}]}])
def test_the_positive_prompt_is_read_from_the_record(tmp_path, kw):
    assert provenance.prompt(picture(tmp_path / "a.png", graph(**kw))) == DESIGN


def test_the_bundled_workflow_is_read_and_a_plain_picture_has_none(tmp_path):
    wf = comfy.load_wf("anime_txt2img_noobai.json")
    assert provenance.prompt(picture(tmp_path / "a.png", wf)) == wf["2"]["inputs"]["text"].strip()
    assert provenance.prompt(picture(tmp_path / "b.png")) is None


@pytest.mark.parametrize("mode", ["structured", "subtle"])
def test_relights_carry_the_design_of_the_added_picture(cfg, tmp_path, mode):
    hero(cfg, picture(tmp_path / "a.png", graph()))
    jobs = expand(cfg, lighting=3, lighting_mode=mode)
    assert len(jobs) == 3 and all(j["prompt"].startswith(DESIGN) for j in jobs)


def test_a_pick_without_words_is_refused_before_any_job(cfg, tmp_path):
    hero(cfg, picture(tmp_path / "a.png"))
    with pytest.raises(dataset.DatasetError, match="would drift.*--prompt"):
        expand(cfg, lighting=1)


def test_given_words_are_used_and_kept_for_later_runs(cfg, tmp_path):
    hero(cfg, picture(tmp_path / "a.png"))
    assert expand(cfg, lighting=1, subject=DESIGN)[0]["prompt"].startswith(DESIGN)
    assert dataset.load_items(cfg, "hero")[0]["prompt"] == DESIGN
    assert all(j["prompt"].startswith(DESIGN) for j in expand(cfg, lighting=2))


def test_zoom_crops_and_styles_need_no_words(cfg, tmp_path):
    hero(cfg, picture(tmp_path / "a.png"), kind="style")
    assert expand(cfg, lighting=1)
    expand(cfg, zoom=1)
