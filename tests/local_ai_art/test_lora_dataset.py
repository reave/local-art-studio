"""The LoRA dataset workspace: lora new / add / expand. No GPU and no ComfyUI: the batch is replaced."""
import argparse
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import comfy
from lart_art import batch, poses
from lart_art.lora import dataset

NS = dict(action=None, file=None, rest=[], name=None, base=None, licence=None, commercial=None, source=None,
          kind=None, trigger=None, strength=0.85, class_tag=None, from_manifest=None, ids=None, crop_figures=False,
          subset=None, zoom=0, lighting=0, poses=0, pose_sheet=None, headings=None, prompt=None, front=False,
          lighting_mode="structured", pose_mode="sheet")


def ns(**kw):
    d = dict(NS)
    d.update(kw)
    return argparse.Namespace(**d)


@pytest.fixture(autouse=True)
def picks_need_no_words(monkeypatch):
    """Most tests here use plain colour squares with no prompt; test_expand_words.py covers the refusal."""
    monkeypatch.setattr(dataset, "_need_words", lambda *a: None)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = {"stack_dir": str(tmp_path / "stack"), "licenses_accepted": {}}
    monkeypatch.setattr(comfy, "CONFIG", c)
    return c


def ds_dir(cfg, name="hero"):
    return Path(cfg["stack_dir"]) / "training" / "datasets" / name


def png(path, size=(64, 64), color=(120, 40, 40)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return str(path)


def make(cfg, name="hero", kind="character", **kw):
    return dataset.new(cfg, name, kind, triggers=kw.pop("triggers", ["zkhero"]), **kw)


def items(cfg, name="hero"):
    return json.loads((ds_dir(cfg, name) / "items.json").read_text(encoding="utf-8"))


def fail(cfg_, fn, *a, **kw):
    with pytest.raises(dataset.DatasetError) as e:
        fn(cfg_, *a, **kw)
    return str(e.value)


# ------------------------------------------------------------ new
def test_new_writes_meta_with_the_defaults(cfg):
    r = dataset.new(cfg, "hero", "character", triggers=["zkhero"], class_tag="1girl, solo")
    meta = json.loads((ds_dir(cfg) / "meta.json").read_text(encoding="utf-8"))
    assert set(meta) == {"name", "kind", "base", "triggers", "class_tags", "created"}
    assert meta["name"] == "hero" and meta["kind"] == "character" and meta["base"] == "sdxl_base"
    assert meta["triggers"] == ["zkhero"] and meta["class_tags"] == ["1girl", "solo"] and meta["created"]
    assert r["meta"] == meta
    assert (ds_dir(cfg) / "raw").is_dir() and (ds_dir(cfg) / "exp").is_dir()
    assert items(cfg) == []


def test_new_base_follows_the_profile_then_the_flag(cfg):
    cfg["style_defaults"] = {"lora": "noobai"}
    assert make(cfg, "a")["meta"]["base"] == "noobai"
    assert make(cfg, "b", base="sdxl_base")["meta"]["base"] == "sdxl_base"
    assert "--base" in fail(cfg, dataset.new, "c", "style", base="sd15", triggers=["x"])


def test_new_outfit_takes_one_trigger_per_subset(cfg):
    m = dataset.new(cfg, "fit", "outfit", triggers=["coat=zkcoat", "boots=zkboots"])["meta"]
    assert m["triggers"] == {"coat": "zkcoat", "boots": "zkboots"}
    assert "SUBSET=WORD" in fail(cfg, dataset.new, "fit2", "outfit", triggers=["zkcoat"])
    assert "outfit" in fail(cfg, dataset.new, "h2", "character", triggers=["a=b"])
    assert "two triggers" in fail(cfg, dataset.new, "fit3", "outfit", triggers=["a=x", "a=y"])


def test_new_refuses_bad_names_kinds_triggers_and_repeats(cfg):
    make(cfg)
    assert "already exists" in fail(cfg, dataset.new, "hero", "character", triggers=["x"])
    for bad in ("../x", "a b", "a.b", "", "-x"):
        assert "dataset name" in fail(cfg, dataset.new, bad, "character", triggers=["x"])
    assert "--kind" in fail(cfg, dataset.new, "k", "concept", triggers=["x"])
    assert "trigger" in fail(cfg, dataset.new, "t", "character", triggers=[])
    assert "trigger" in fail(cfg, dataset.new, "t", "character", triggers=["a b"])
    assert "one trigger" in fail(cfg, dataset.new, "t", "character", triggers=["a", "b"])


def test_new_needs_a_stack_dir(tmp_path):
    with pytest.raises(dataset.DatasetError, match="stack_dir"):
        dataset.new({}, "hero", "character", triggers=["x"])


# ------------------------------------------------------------ add
def test_add_copies_the_files_and_records_their_sources(cfg, tmp_path):
    make(cfg)
    a, b = png(tmp_path / "in" / "a.png"), png(tmp_path / "in" / "b.png")
    r = dataset.add(cfg, "hero", [a, b], source="user-own")
    assert r["added"] == ["raw/a.png", "raw/b.png"]
    assert (ds_dir(cfg) / "raw" / "a.png").is_file() and (ds_dir(cfg) / "raw" / "b.png").is_file()
    got = items(cfg)
    assert [(i["file"], i["origin"], i["source"], i["status"]) for i in got] == [
        ("raw/a.png", "pick", "user-own", "kept"), ("raw/b.png", "pick", "user-own", "kept")]
    assert all(i["reason"] == "" and i["sim"] is None and i["tags"] == [] for i in got)


# ComfyUI names its output txt2img_00067_.png; the live check had to rename such files. The cause was never in
# `add` itself (these names copy through unchanged); the tests pin the whole path from add to the built training set.
AWKWARD = ["txt2img_00067_.png", "name-.png", "dots..png", "with space.png", "名前_.png", "a_.png"]


@pytest.mark.parametrize("fn", AWKWARD)
def test_add_keeps_awkward_file_names_as_they_are(cfg, tmp_path, fn):
    make(cfg)
    r = dataset.add(cfg, "hero", [png(tmp_path / "in" / fn)], source="generated-local")
    assert r["added"] == [f"raw/{fn}"] and (ds_dir(cfg) / "raw" / fn).is_file()
    assert [i["file"] for i in items(cfg)] == [f"raw/{fn}"]


@pytest.mark.parametrize("fn", AWKWARD)
def test_add_through_the_command_line_takes_awkward_file_names(cfg, tmp_path, monkeypatch, capsys, fn):
    monkeypatch.setattr(comfy, "init", lambda: None)
    comfy.main(["lora", "new", "hero", "--kind", "character", "--trigger", "zkhero"])
    comfy.main(["lora", "add", "hero", png(tmp_path / "in" / fn), "--source", "generated-local"])
    assert (ds_dir(cfg) / "raw" / fn).is_file()


def test_names_that_differ_only_by_a_trailing_underscore_both_survive_add_and_build(cfg, tmp_path):
    from lart_art.lora import captions
    make(cfg)
    files = [png(tmp_path / "in" / f, color=c) for f, c in (("a.png", (1, 1, 1)), ("a_.png", (200, 9, 9)))]
    dataset.add(cfg, "hero", files, source="user-own")
    captions.build(cfg, "hero")
    built = sorted(p.name for p in (ds_dir(cfg) / "img").rglob("*.png"))
    assert len(built) == 2


def test_add_never_overwrites_a_file_of_the_same_name(cfg, tmp_path):
    make(cfg)
    dataset.add(cfg, "hero", [png(tmp_path / "x" / "a.png")], source="user-own")
    dataset.add(cfg, "hero", [png(tmp_path / "y" / "a.png", color=(1, 2, 3))], source="user-own")
    assert [i["file"] for i in items(cfg)] == ["raw/a.png", "raw/a_2.png"]


def test_add_needs_a_source_unless_the_images_come_from_a_manifest(cfg, tmp_path):
    make(cfg)
    assert "--source" in fail(cfg, dataset.add, "hero", [png(tmp_path / "a.png")])
    assert "--source" in fail(cfg, dataset.add, "hero", [png(tmp_path / "a.png")], source="found-online")
    assert not list((ds_dir(cfg) / "raw").iterdir())


def test_add_refuses_a_user_stl_sidecar_and_copies_nothing(cfg, tmp_path):
    make(cfg)
    ok = png(tmp_path / "ok.png")
    tagged = png(tmp_path / "render.png")
    Path(tagged + ".source.json").write_text(json.dumps({"ai": False, "source": "user-stl"}), encoding="utf-8")
    msg = fail(cfg, dataset.add, "hero", [ok, tagged], source="user-own")
    assert "render.png" in msg and "user-STL" in msg and "ok.png" not in msg
    assert not list((ds_dir(cfg) / "raw").iterdir()) and items(cfg) == []


def test_add_refuses_stl_paths_and_unreadable_sidecars(cfg, tmp_path):
    make(cfg)
    stl = tmp_path / "model.stl"
    stl.write_bytes(b"solid")
    bad = png(tmp_path / "bad.png")
    Path(bad + ".source.json").write_text("{not json", encoding="utf-8")
    msg = fail(cfg, dataset.add, "hero", [str(stl), bad], source="user-own")
    assert "model.stl" in msg and "bad.png" in msg


def test_add_allows_a_sidecar_that_says_the_image_is_ai_made(cfg, tmp_path):
    make(cfg)
    f = png(tmp_path / "gen.png")
    Path(f + ".source.json").write_text(json.dumps({"ai": True, "source": "comfy"}), encoding="utf-8")
    assert dataset.add(cfg, "hero", [f], source="generated-local")["added"] == ["raw/gen.png"]


def test_add_refuses_images_under_the_do_not_train_rule(cfg, tmp_path):
    make(cfg)
    cfg["do_not_train"] = ["*/hero_forge/*", "*.psd", "publisher_*"]
    for rel in ("hero_forge/a.png", "b.psd", "publisher_cover.png"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
        assert "do_not_train" in fail(cfg, dataset.add, "hero", [str(f)], source="user-own")
    assert items(cfg) == []
    cfg["do_not_train"] = "not a list"
    assert "do_not_train" in fail(cfg, dataset.add, "hero", [png(tmp_path / "z.png")], source="user-own")


def test_add_reports_missing_files(cfg, tmp_path):
    make(cfg)
    assert "not found" in fail(cfg, dataset.add, "hero", [str(tmp_path / "nope.png")], source="user-own")
    assert "no images" in fail(cfg, dataset.add, "hero", [], source="user-own")
    assert "no dataset" in fail(cfg, dataset.add, "ghost", [png(tmp_path / "a.png")], source="user-own")


def test_add_from_manifest_records_the_generation_prompts(cfg, tmp_path):
    make(cfg)
    out = tmp_path / "gen"
    png(out / "b" / "j1.png")
    png(out / "b" / "j2.png")
    man = out / "assets.json"
    man.write_text(json.dumps({"assets": [{"id": "j1", "file": "b/j1.png", "prompt": "1girl, red coat"},
                                          {"id": "j2", "file": "b/j2.png", "prompt": "1girl, blue coat"}]}),
                   encoding="utf-8")
    r = dataset.add(cfg, "hero", from_manifest=str(man), ids=["j2"])
    got = items(cfg)
    assert r["added"] == ["raw/j2.png"] and got[0]["prompt"] == "1girl, blue coat" and got[0]["manifest_id"] == "j2"
    assert got[0]["source"] == "generated-local"
    assert "no asset" in fail(cfg, dataset.add, "hero", from_manifest=str(man), ids=["zz"])
    assert "--ids" in fail(cfg, dataset.add, "hero", from_manifest=str(man))


def test_add_outfit_images_name_their_subset(cfg, tmp_path):
    dataset.new(cfg, "fit", "outfit", triggers=["coat=zkcoat", "boots=zkboots"])
    f = png(tmp_path / "a.png")
    assert "--subset" in fail(cfg, dataset.add, "fit", [f], source="user-own")
    assert "--subset" in fail(cfg, dataset.add, "fit", [f], source="user-own", subset="hat")
    dataset.add(cfg, "fit", [f], source="user-own", subset="coat")
    assert items(cfg, "fit")[0]["subset"] == "coat"
    make(cfg)
    assert "outfit" in fail(cfg, dataset.add, "hero", [f], source="user-own", subset="coat")


def sheet(path, n=3, size=(1200, 700)):
    """A plain grey sheet with n figures (a head over a body) side by side, 24+ px margins."""
    im = Image.new("RGB", size, (200, 200, 200))
    d = ImageDraw.Draw(im)
    w = size[0] // (n + 1)
    for k in range(n):
        x = int(w * (k + 0.6))
        d.rectangle([x, 220, x + 150, 640], fill=(40 + 50 * k, 60, 150))
        d.ellipse([x + 30, 80, x + 120, 200], fill=(230, 180, 150))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return str(path)


def test_crop_figures_cuts_each_figure_off_a_sheet(cfg, tmp_path):
    make(cfg)
    r = dataset.add(cfg, "hero", [sheet(tmp_path / "sheet.png", 3)], source="generated-local", crop_figures=True)
    assert len(r["added"]) == 3
    got = items(cfg)
    assert [i["origin"] for i in got] == ["crop"] * 3 and all(i["status"] == "kept" for i in got)
    for i in got:
        w, h = Image.open(ds_dir(cfg) / i["file"]).size
        assert 100 < w < 400 and h > 400  # one figure, not the sheet
    assert not (ds_dir(cfg) / "raw" / "sheet.png").exists()


def test_figures_splits_side_by_side_figures_and_ignores_specks(tmp_path):
    im = Image.open(sheet(tmp_path / "s.png", 2))
    ImageDraw.Draw(im).rectangle([600, 10, 606, 16], fill=(0, 0, 0))  # a speck
    assert len(dataset.figures(im)) == 2
    assert dataset.figures(Image.new("RGB", (400, 400), (9, 9, 9))) == []


def test_crop_figures_warns_when_a_sheet_has_none(cfg, tmp_path):
    make(cfg)
    r = dataset.add(cfg, "hero", [png(tmp_path / "blank.png", (600, 600))], source="user-own", crop_figures=True)
    assert r["added"] == [] and any("no figure" in w for w in r["warnings"])


# ------------------------------------------------------------ size warnings
def test_size_warnings_for_small_character_and_style_sets(cfg, tmp_path):
    make(cfg)
    r = dataset.add(cfg, "hero", [png(tmp_path / "a.png")], source="user-own")
    assert any("character" in w and "15" in w and "lora expand hero" in w for w in r["warnings"])
    make(cfg, "paint", "style", triggers=["zkpaint"])
    r = dataset.add(cfg, "paint", [png(tmp_path / "a.png")], source="user-own")
    assert any("style" in w and "25" in w for w in r["warnings"])
    make(cfg, "thing", "object", triggers=["zkthing"])
    assert dataset.add(cfg, "thing", [png(tmp_path / "a.png")], source="user-own")["warnings"] == []


def test_no_size_warning_at_the_minimum(cfg, tmp_path):
    make(cfg)
    files = [png(tmp_path / f"p{i}.png") for i in range(15)]
    assert dataset.add(cfg, "hero", files, source="user-own")["warnings"] == []
    make(cfg, "paint", "style", triggers=["zkpaint"])
    assert dataset.add(cfg, "paint", files[:14], source="user-own")["warnings"] != []
    assert dataset.size_warning({"kind": "style", "name": "p"}, [{"status": "rejected"}] * 30) is not None


# ------------------------------------------------------------ expand
class Fake:
    """Replaces comfy.run_batch_file: records the jobs file and writes a PNG for each job (except `failing`)."""

    def __init__(self, failing=()):
        self.calls, self.failing = [], set(failing)

    def __call__(self, jobs_path, out, manifest_path, only=None, resume=False, front=False):
        jobs = json.loads(Path(jobs_path).read_text(encoding="utf-8"))
        self.calls.append(dict(jobs=jobs, jobs_path=jobs_path, out=out, manifest=manifest_path, resume=resume,
                               front=front))
        for j in jobs:
            if j["id"] not in self.failing:
                dst = png(Path(out) / j["batch"] / f"{j['id']}.png", tuple(j["size"]))
                if "-posesheet-" in j["id"]:  # a sheet render: one figure well inside each quarter
                    im = Image.open(dst)
                    d = ImageDraw.Draw(im)
                    for i in range(4):
                        d.rectangle([i * 384 + 130, 150, i * 384 + 250, 900], fill=(240, 240, 240))
                    im.save(dst)
        return {"done": [j["id"] for j in jobs], "skipped": [], "failed": sorted(self.failing)}


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(comfy, "run_batch_file", f)
    return f


def runner(cfg_=None):
    return lambda *a, **kw: comfy.run_batch_file(*a, **kw)


def seed(cfg, tmp_path, n=2, size=(64, 64), prompt=None, **kw):
    make(cfg, **kw)
    files = [png(tmp_path / "in" / f"p{i}.png", size) for i in range(n)]
    dataset.add(cfg, "hero", files, source="user-own")
    if prompt:
        its = items(cfg)
        for it in its:
            it["prompt"] = prompt
        (ds_dir(cfg) / "items.json").write_text(json.dumps(its), encoding="utf-8")


def test_zoom_boxes_stay_inside_the_image():
    for w, h in [(10, 10), (300, 900), (777, 1001), (64, 4000), (4000, 64), (1, 1)]:
        for frame in dataset.ZOOM_FRAMES:
            x0, y0, x1, y1 = dataset.zoom_box(w, h, frame)
            assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h, (w, h, frame)


def test_expand_zoom_makes_three_framings_as_candidates(cfg, tmp_path):
    seed(cfg, tmp_path, n=1, size=(700, 1500))
    r = dataset.expand(cfg, "hero", zoom=3)
    got = [i for i in items(cfg) if i["origin"] == "zoom"]
    assert r["jobs"] == 0 and len(got) == 3 and r["added"] == [i["file"] for i in got]
    assert {i["file"].rsplit("_", 1)[1] for i in got} == {"face.png", "head-and-shoulders.png", "three-quarter.png"}
    for i in got:
        assert i["status"] == "candidate" and i["source"] == "user-own" and i["parent"] == "raw/p0.png"
        w, h = Image.open(ds_dir(cfg) / i["file"]).size
        assert w <= 700 and h <= 1500 and min(w, h) >= dataset.MIN_ZOOM_SIDE
    assert len(dataset.expand(cfg, "hero", zoom=3)["added"]) == 0  # again: nothing new


def test_expand_zoom_skips_pictures_that_are_not_upright_or_too_small(cfg, tmp_path):
    seed(cfg, tmp_path, n=1, size=(900, 900))
    r = dataset.expand(cfg, "hero", zoom=3)
    assert r["added"] == [] and any("upright" in w for w in r["warnings"])


def test_expand_zoom_fewer_than_asked_says_so(cfg, tmp_path):
    seed(cfg, tmp_path, n=1, size=(700, 1500))
    r = dataset.expand(cfg, "hero", zoom=9)
    assert len(r["added"]) == 3 and any("3 of 9" in w for w in r["warnings"])


def test_expand_lighting_subtle_writes_img2img_jobs_at_035(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=2, prompt="1girl, red coat, multiple views, turnaround")
    r = dataset.expand(cfg, "hero", lighting=6, lighting_mode="subtle", run_batch=runner())
    (call,) = fake.calls
    jobs = call["jobs"]
    assert len(jobs) == 6 and r["jobs"] == 6 and call["resume"] is True and call["front"] is False
    assert call["out"] == str(ds_dir(cfg)) and call["manifest"] == str(ds_dir(cfg) / "exp" / "manifest.json")
    assert call["jobs_path"] == str(ds_dir(cfg) / "exp" / "jobs.json")
    assert len({j["id"] for j in jobs}) == 6
    for j in jobs:
        assert j["denoise"] == 0.35 and j["loras"] == [] and not j.get("controls")
        assert j["model"] == "sdxl_base" and j["batch"] == "exp" and j["hires"] == 1
        assert Path(j["init"]).is_file() and j["size"][0] % 8 == 0 and j["size"][1] % 8 == 0
        assert j["prompt"].startswith("1girl, red coat") and "multiple views" not in j["prompt"]
        assert "pose" not in j and "mask" not in j
    combos = {(j["init"], j["prompt"]) for j in jobs}
    assert len(combos) == 6 and all(sum(p in j["prompt"] for p in dataset.LIGHTING) == 1 for j in jobs)
    assert len(dataset.LIGHTING) == 8
    assert {Path(j["init"]).name for j in jobs} == {"p0.png", "p1.png"}
    loaded = batch.load_jobs(call["jobs_path"])  # a file batch accepts
    assert len(loaded) == 6
    got = [i for i in items(cfg) if i["origin"] == "lighting"]
    assert len(got) == 6 and all(i["status"] == "candidate" and i["source"] == "user-own" for i in got)
    assert all((ds_dir(cfg) / i["file"]).is_file() and i["file"].startswith("exp/") for i in got)


def test_expand_lighting_uses_the_datasets_base_and_caps_at_the_phrase_list(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1, base="noobai", class_tag="1girl")
    r = dataset.expand(cfg, "hero", lighting=20, lighting_mode="subtle", run_batch=runner())
    assert r["jobs"] == 8 and any("capped at 8" in w for w in r["warnings"])
    assert {j["model"] for j in fake.calls[0]["jobs"]} == {"noobai"}
    assert fake.calls[0]["jobs"][0]["prompt"].startswith("1girl")  # no generation prompt: the class tags


def test_expand_records_only_what_was_made_and_reports_failures(cfg, tmp_path, monkeypatch):
    seed(cfg, tmp_path, n=1)
    t = dataset._tag("raw/p0.png")
    monkeypatch.setattr(comfy, "run_batch_file", Fake(failing=[f"hero-light-{t}-2"]))
    r = dataset.expand(cfg, "hero", lighting=2, lighting_mode="subtle", run_batch=runner())
    assert r["failed"] == [f"hero-light-{t}-2"] and r["added"] == [f"exp/hero-light-{t}-1.png"]
    assert [i["file"] for i in items(cfg) if i["origin"] == "lighting"] == [f"exp/hero-light-{t}-1.png"]
    monkeypatch.setattr(comfy, "run_batch_file", Fake())  # run it again: only the missing one is new
    r = dataset.expand(cfg, "hero", lighting=2, lighting_mode="subtle", run_batch=runner())
    assert r["failed"] == [] and r["added"] == [f"exp/hero-light-{t}-2.png"]
    assert len([i for i in items(cfg) if i["origin"] == "lighting"]) == 2


def test_expand_poses_each_use_openpose_with_a_pick_as_init_at_055(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1, prompt="1girl, silver hair")
    sheet_path = tmp_path / "pose.png"
    Image.fromarray(poses.turnaround_sheet((2048, 1024), "female")).save(sheet_path)
    r = dataset.expand(cfg, "hero", poses=4, pose_sheet=str(sheet_path), pose_mode="each", run_batch=runner())
    jobs = fake.calls[0]["jobs"]
    assert r["jobs"] == 4 and len(jobs) == 4
    guides = {j["pose"] for j in jobs}
    assert len(guides) == 4  # the sheet is split into its four skeletons
    for j in jobs:
        assert Path(j["pose"]).is_file() and Image.open(j["pose"]).size == (832, 1216)
        assert j["size"] == [832, 1216] and j["cn_strength"] == 0.85 and j["cn_end"] == 0.7
        assert j["denoise"] == 0.55 and Path(j["init"]).name == "p0.png" and j["loras"] == []
        assert "controls" not in j or j["controls"] == []
        assert "solo" in j["prompt"] and j["prompt"].startswith("1girl, silver hair")
    assert [("three-quarter" in j["prompt"]) for j in jobs] == [False, True, False, False]
    assert any("from behind" in j["prompt"] for j in jobs)
    assert {i["origin"] for i in items(cfg) if i["file"].startswith("exp/")} == {"pose"}
    batch.load_jobs(fake.calls[0]["jobs_path"])


def test_expand_poses_need_a_sheet_that_exists(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1)
    assert "--pose-sheet" in fail(cfg, dataset.expand, "hero", poses=2, pose_mode="each", run_batch=runner())
    blank = png(tmp_path / "blank.png")
    Image.new("RGB", (64, 64)).save(blank)
    for mode in ("each", "sheet"):
        assert "not found" in fail(cfg, dataset.expand, "hero", poses=2, pose_sheet=str(tmp_path / "no.png"),
                                   pose_mode=mode, run_batch=runner())
        assert "no skeleton" in fail(cfg, dataset.expand, "hero", poses=2, pose_sheet=blank, pose_mode=mode,
                                     run_batch=runner())
    assert fake.calls == []


def guides(folder, tags=("side", "top")):
    for t in tags:
        png(folder / f"{t}_depthguide.png", (1024, 640), (30, 30, 30))
        png(folder / f"{t}_lineart.png", (1024, 640), (255, 255, 255))
        png(folder / f"{t}_clay.png", (1024, 640), (90, 90, 90))
    return folder


def test_expand_headings_make_one_job_per_guide_pair(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1, kind="object", prompt="a brass lantern, simple background")
    g = guides(tmp_path / "guides", ("side", "top", "front"))
    png(g / "lonely_lineart.png")  # no depth guide: not a pair
    r = dataset.expand(cfg, "hero", headings=str(g), run_batch=runner())
    jobs = fake.calls[0]["jobs"]
    assert r["jobs"] == 3 and len(jobs) == 3
    for j in jobs:
        d, ln = j["controls"]
        assert (d["model"], d["strength"], d["end"]) == ("cn_depth", 0.9, 0.85)
        assert (ln["model"], ln["strength"], ln["end"], ln["type"]) == ("cn_union", 0.75, 0.8, "canny")
        assert d["image"].endswith("_depthguide.png") and ln["image"].endswith("_lineart.png")
        assert j["init"].endswith("_clay.png") and j["denoise"] == 0.66 and j["loras"] == []
        assert j["size"] == [1024, 640] and j["hires"] == 1.5 and j["hires_denoise"] == 0.3
        assert j["prompt"].startswith("a brass lantern")
    assert len({j["seed"] for j in jobs}) == 1  # one seed for every view of one design
    assert any("from side" in j["prompt"] for j in jobs) and any("from above" in j["prompt"] for j in jobs)
    batch.load_jobs(fake.calls[0]["jobs_path"])
    got = [i for i in items(cfg) if i["origin"] == "heading"]
    assert len(got) == 3 and all(i["status"] == "candidate" and i["source"] == "generated-local" for i in got)


def test_expand_headings_work_without_any_pick_and_without_clay(cfg, tmp_path, fake):
    make(cfg, kind="object", class_tag="a lantern")
    g = guides(tmp_path / "g", ("side",))
    (g / "side_clay.png").unlink()
    dataset.expand(cfg, "hero", headings=str(g), subject="a brass lantern", run_batch=runner())
    (j,) = fake.calls[0]["jobs"]
    assert "init" not in j and j["prompt"].startswith("a brass lantern") and j["size"] == [1024, 640]


def test_expand_headings_need_pairs(cfg, tmp_path, fake):
    make(cfg, kind="object")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "no guide pairs" in fail(cfg, dataset.expand, "hero", headings=str(empty), run_batch=runner())
    assert "not found" in fail(cfg, dataset.expand, "hero", headings=str(tmp_path / "nowhere"), run_batch=runner())


def test_expand_front_and_nothing_to_do(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1)
    dataset.expand(cfg, "hero", lighting=1, front=True, run_batch=runner())
    assert fake.calls[0]["front"] is True
    assert "nothing to expand" in fail(cfg, dataset.expand, "hero", run_batch=runner())


def test_expand_without_picks_says_to_add_some(cfg, fake):
    make(cfg)
    assert "lora add hero" in fail(cfg, dataset.expand, "hero", lighting=2, run_batch=runner())
    assert fake.calls == []


def test_expand_rejected_picks_are_not_sources(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=2)
    its = items(cfg)
    its[0]["status"] = "rejected"
    (ds_dir(cfg) / "items.json").write_text(json.dumps(its), encoding="utf-8")
    dataset.expand(cfg, "hero", lighting=3, run_batch=runner())
    assert {Path(j["init"]).name.split("-png-")[0] for j in fake.calls[0]["jobs"]} == {"graded-raw-p1"}  # graded from the kept pick only


def test_expand_warns_when_the_set_is_still_small(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=2)
    r = dataset.expand(cfg, "hero", lighting=2, lighting_mode="subtle", run_batch=runner())
    assert any("character" in w and "at least 15" in w for w in r["warnings"])


# ------------------------------------------------------------ expansion methods: structured lighting, pose sheet
def test_expand_lighting_default_is_structured_055_with_a_canny_control(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=2, size=(300, 500), prompt="1girl, red coat")
    r = dataset.expand(cfg, "hero", lighting=4, run_batch=runner())
    jobs = fake.calls[0]["jobs"]
    assert r["jobs"] == 4 and len({j["id"] for j in jobs}) == 4
    for j in jobs:
        assert j["denoise"] == 0.55 and j["loras"] == [] and "pose" not in j
        assert "-relight-" in j["id"] and Path(j["init"]).is_file()  # not the subtle ids: resume must not skip
        (c,) = j["controls"]
        assert c["model"] == "cn_canny" and c["strength"] == 0.7 and c["end"] == 0.7 and "type" not in c
        assert Image.open(c["image"]).size == tuple(j["size"])  # the guide has the canvas's shape
    batch.load_jobs(fake.calls[0]["jobs_path"])
    assert len([i for i in items(cfg) if i["origin"] == "lighting"]) == 4


def test_canny_guide_marks_the_edges_of_a_shape_on_black(tmp_path):
    im = Image.new("RGB", (200, 200), (20, 20, 20))
    ImageDraw.Draw(im).rectangle([60, 60, 140, 140], fill=(230, 230, 230))
    src = tmp_path / "s.png"
    im.save(src)
    g = dataset.canny_guide(src, (200, 200))
    a = g.convert("L").load()
    assert g.size == (200, 200) and a[100, 100] == 0 and a[5, 5] == 0  # flat areas stay black
    assert max(a[60, 100], a[59, 100], a[61, 100]) == 255  # the rectangle's edge is white


def test_expand_modes_are_validated(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1)
    assert "--lighting-mode" in fail(cfg, dataset.expand, "hero", lighting=1, lighting_mode="loud", run_batch=runner())
    assert "--pose-mode" in fail(cfg, dataset.expand, "hero", poses=1, pose_mode="x", run_batch=runner())


def test_expand_poses_default_is_one_img2img_sheet_job_from_the_pick_with_openpose_and_no_lora(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1, prompt="1girl, silver hair, multiple views", class_tag="1girl, solo")
    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    (j,) = fake.calls[0]["jobs"]
    assert r["jobs"] == 1 and j["size"] == [1536, 1024] and j["loras"] == []
    assert j["denoise"] == dataset.SHEET_DENOISE == 0.85 and Image.open(j["init"]).size == (1536, 1024)
    assert j["init"] != str(ds_dir(cfg) / "raw" / "p0.png") and j["init"].endswith(".png")
    assert j["cn_strength"] == 1.0 and j["cn_end"] == 0.7 and Image.open(j["pose"]).size == (1536, 1024)
    assert j["prompt"].startswith("1girl, silver hair") and "solo" in j["prompt"]
    for bad in ("profile", "behind", "turnaround", "sheet", "side", "three-quarter", "multiple views"):
        assert bad not in j["prompt"] and bad not in j["negative"]
    batch.load_jobs(fake.calls[0]["jobs_path"])
    assert "-posesheet-" in j["id"]


def test_the_init_canvas_holds_the_pick_in_each_cell_on_a_neutral_ground(cfg, tmp_path, fake):
    make(cfg)
    dataset.add(cfg, "hero", [png(tmp_path / "in" / "p0.png", (300, 600), (200, 30, 30))], source="user-own")
    dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    init = Image.open(fake.calls[0]["jobs"][0]["init"]).convert("RGB")
    for i in range(4):
        assert init.getpixel((i * 384 + 192, 512)) == (200, 30, 30)  # the pick, in the cell's middle
        assert init.getpixel((i * 384 + 4, 4)) == dataset.SHEET_BG  # ground in the cell's corner
    assert fake.calls[0]["jobs"][0]["init"].endswith(f"sheet-init-{dataset._tag('raw/p0.png')}.png")


def test_the_pick_is_cut_out_first_when_a_cutout_can_run_and_the_ground_stays_neutral(cfg, tmp_path, fake):
    make(cfg)
    dataset.add(cfg, "hero", [png(tmp_path / "in" / "p0.png", (300, 600), (200, 30, 30))], source="user-own")
    seen = []

    def cut(src, dst):
        seen.append((src, dst))
        im = Image.new("RGBA", (300, 600), (30, 30, 200, 0))  # a blue backdrop gone
        ImageDraw.Draw(im).rectangle([100, 100, 200, 500], fill=(200, 30, 30, 255))
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        im.save(dst)

    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner(), cutout=cut)
    assert seen[0][0].endswith("p0.png") and "cutout-" in seen[0][1] and not any("no cut-out" in w for w in r["warnings"])
    init = Image.open(fake.calls[0]["jobs"][0]["init"]).convert("RGB")
    assert init.getpixel((192, 512)) == (200, 30, 30) and init.getpixel((192 + 150, 512)) == dataset.SHEET_BG  # no backdrop (the figure is scaled to its skeleton: ~215 px wide)


def test_a_cutout_that_cannot_run_falls_back_to_the_pick_and_says_so(cfg, tmp_path, fake):
    make(cfg)
    dataset.add(cfg, "hero", [png(tmp_path / "in" / "p0.png", (300, 600), (200, 30, 30))], source="user-own")

    def down(src, dst):
        raise SystemExit("ComfyUI is not running")

    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner(), cutout=down)
    assert any("no cut-out of raw/p0.png" in w and "ComfyUI is not running" in w for w in r["warnings"])
    init = Image.open(fake.calls[0]["jobs"][0]["init"]).convert("RGB")
    assert init.getpixel((192, 512)) == (200, 30, 30) and r["jobs"] == 1  # still ran, from the pick itself


def test_an_existing_cutout_file_is_reused_not_made_again(cfg, tmp_path, fake):
    make(cfg)
    dataset.add(cfg, "hero", [png(tmp_path / "in" / "p0.png", (300, 600))], source="user-own")
    g = ds_dir(cfg) / "exp" / "guides"
    g.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (300, 600), (0, 0, 0, 0)).save(g / f"cutout-{dataset._tag('raw/p0.png')}.png")

    asked = []
    dataset.expand(cfg, "hero", poses=1, run_batch=runner(), cutout=lambda src, dst: asked.append(Path(src).name))
    assert not any(n == "p0.png" for n in asked)  # only the rendered sheet was cut out, not the pick again


def test_expand_pose_sheet_uses_a_given_sheets_aspect(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1)
    sheet_path = tmp_path / "pose.png"
    Image.fromarray(poses.turnaround_sheet((1536, 768), "male")).save(sheet_path)
    dataset.expand(cfg, "hero", poses=1, pose_sheet=str(sheet_path), run_batch=runner())
    (j,) = fake.calls[0]["jobs"]
    assert j["size"] == [1536, 768] and Image.open(j["pose"]).size == (1536, 768)
    one = tmp_path / "one.png"
    Image.fromarray(poses.turnaround_sheet((512, 512), "male", yaws=(0,))).save(one)
    assert "four-view" in fail(cfg, dataset.expand, "hero", poses=1, pose_sheet=str(one), run_batch=runner())


def test_sheet_boxes_are_four_trimmed_columns_of_the_whole_height():
    boxes = dataset.sheet_boxes(1536, 1024)
    assert len(boxes) == 4
    col = 384
    trim = col * dataset.POSE_SHEET_MARGIN
    for i, (x0, y0, x1, y1) in enumerate(boxes):
        assert (y0, y1) == (0, 1024)
        assert abs(x0 - (i * col + trim)) <= 1 and abs(x1 - ((i + 1) * col - trim)) <= 1
    assert all(boxes[i][2] < boxes[i + 1][0] for i in range(3))  # a gap at every seam: no neighbour bleeds in
    assert dataset.POSE_SHEET_VIEWS == ("front", "three-quarter", "side", "back")


def test_crop_sheet_of_an_empty_ground_gives_the_plain_quarters_and_proposes_none(tmp_path):
    sp = tmp_path / "sheet.png"
    Image.new("RGB", (1536, 1024), (90, 90, 90)).save(sp)
    got = dataset.crop_sheet(sp, str(tmp_path / "out"))
    assert [g[0] for g in got] == ["front", "three-quarter", "side", "back"]
    for (label, path, why) in got:
        im = Image.open(path)
        assert path.endswith(f"out-{label}.png") and im.height == 1024 and 360 <= im.width <= 384
        assert why == "no figure found in this view"


def figure_sheet(path, rects, bg=(90, 90, 90), size=(1536, 1024)):
    im = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(im)
    for r in rects:
        d.rectangle(r, fill=(240, 220, 200))
    im.save(path)
    return Image.open(path)


def test_figure_boxes_follow_each_figure_not_the_quarter(tmp_path):
    # off-centre figures, one wide (a cape spreading over its quarter's edge), all clear of the canvas edge
    rects = [(40, 100, 200, 900), (500, 120, 620, 880), (800, 80, 1200, 940), (1250, 150, 1330, 850)]
    boxes = dataset.figure_boxes(figure_sheet(tmp_path / "s.png", rects))
    assert [b["found"] for b in boxes] == [True] * 4 and [b["cut"] for b in boxes] == [False] * 4
    for b, (x0, y0, x1, y1) in zip(boxes, rects):
        bx0, by0, bx1, by1 = b["box"]
        px, py = round((x1 + 1 - x0) * dataset.CROP_PAD), round((y1 + 1 - y0) * dataset.CROP_PAD)
        assert (bx0, by0, bx1, by1) == (max(0, x0 - px), max(0, y0 - py), x1 + 1 + px, min(1024, y1 + 1 + py))
        assert 0 <= bx0 < bx1 <= 1536 and 0 <= by0 < by1 <= 1024  # inside the canvas
    assert boxes[2]["box"][2] - boxes[2]["box"][0] > 384  # the wide figure is not trimmed to its quarter


def test_a_figure_touching_the_canvas_edge_or_another_figure_is_cut(tmp_path):
    rects = [(0, 100, 150, 900), (560, 120, 770, 880), (782, 80, 1000, 940), (1250, 150, 1330, 850)]
    boxes = dataset.figure_boxes(figure_sheet(tmp_path / "s.png", rects))
    assert [b["cut"] for b in boxes] == [True, True, True, False]  # edge; the middle two crowd each other's padding
    top = dataset.figure_boxes(figure_sheet(tmp_path / "t.png", [(40, 0, 200, 900), (500, 120, 620, 880),
                                                                 (900, 120, 1000, 880), (1250, 150, 1330, 850)]))
    assert [b["cut"] for b in top] == [True, False, False, False]


def test_two_figures_run_together_are_both_cut(tmp_path):
    boxes = dataset.figure_boxes(figure_sheet(tmp_path / "s.png", [(40, 100, 200, 900), (300, 300, 1100, 700),
                                                                    (1250, 150, 1330, 850)]))
    assert [b["cut"] for b in boxes] == [False, True, True, False] and boxes[1]["box"] == boxes[2]["box"]


def test_a_view_with_no_figure_falls_back_to_its_quarter_and_is_not_proposed(tmp_path):
    boxes = dataset.figure_boxes(figure_sheet(tmp_path / "s.png", [(40, 100, 200, 900), (780, 80, 1010, 940),
                                                                    (1250, 150, 1330, 850)]))
    assert [b["found"] for b in boxes] == [True, False, True, True] and boxes[1]["cut"]
    assert boxes[1]["box"] == dataset.sheet_boxes(1536, 1024)[1]


def test_an_empty_alpha_falls_back_to_the_colour_mask(tmp_path):
    im = figure_sheet(tmp_path / "s.png", [(40, 100, 200, 900), (500, 120, 620, 880), (800, 80, 1000, 940),
                                           (1250, 150, 1330, 850)])
    for level in (0, 100):  # empty, and too faint to pass the half-way threshold
        boxes = dataset.figure_boxes(im, Image.new("L", im.size, level))
        assert [b["found"] for b in boxes] == [True] * 4


def test_a_detached_blob_that_widens_a_figure_or_a_speck_beside_it_is_flagged(tmp_path):
    base = [(40, 100, 200, 900), (500, 120, 620, 880), (800, 80, 1000, 940), (1250, 150, 1330, 850)]
    assert not any(b["cut"] for b in dataset.figure_boxes(figure_sheet(tmp_path / "a.png", base)))
    wide = [base[0], base[1], base[2], base[3], (1100, 400, 1215, 500)]  # a detached piece pulls view 4's box wider
    assert dataset.figure_boxes(figure_sheet(tmp_path / "b.png", wide))[3]["cut"]
    spaced = [base[0], (400, 120, 760, 880), (840, 80, 1000, 940), base[3]]
    assert not any(b["cut"] for b in dataset.figure_boxes(figure_sheet(tmp_path / "c0.png", spaced)))
    speck = spaced + [(775, 300, 785, 310)]  # a 10 px speck just beside view 2's figure, inside its padding
    got = dataset.figure_boxes(figure_sheet(tmp_path / "c.png", speck))
    assert [b["cut"] for b in got] == [False, True, False, False]
    assert [b["unsure"] for b in got] == [False, True, False, False]


def test_a_detached_piece_gets_its_own_reason_and_a_real_cut_keeps_the_cut_reason(tmp_path):
    base = [(40, 100, 200, 900), (500, 120, 620, 880), (800, 80, 1000, 940), (1250, 150, 1330, 850)]
    wide = [base[0], base[1], base[2], base[3], (1100, 400, 1215, 500)]
    got = dataset.crop_sheet((figure_sheet(tmp_path / "w.png", wide), tmp_path / "w.png")[1], str(tmp_path / "w"))
    assert [r for _, _, r in got] == ["", "", "", dataset.UNSURE_REASON]
    assert "detached" in dataset.UNSURE_REASON and dataset.UNSURE_REASON != dataset.CUT_REASON
    edge = [(0, 100, 200, 900)] + base[1:]  # view 1 touches the canvas edge: a cut
    got = dataset.crop_sheet((figure_sheet(tmp_path / "e.png", edge), tmp_path / "e.png")[1], str(tmp_path / "e"))
    assert [r for _, _, r in got][0] == dataset.CUT_REASON


def test_a_failed_cutout_is_tried_and_reported_once_per_run(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=2)
    calls = []

    def down(src, dst):
        calls.append(src)
        raise SystemExit("ComfyUI is not running")

    r = dataset.expand(cfg, "hero", poses=4, run_batch=runner(), cutout=down)
    assert len(calls) == 2 and len([w for w in r["warnings"] if "no cut-out" in w]) == 2
    # one try for the first pick (then the other picks skip it), one for the first sheet render (then the rest skip it)


def test_the_alpha_of_a_cutout_decides_the_figures_when_the_ground_is_busy(tmp_path):
    im = Image.effect_noise((1536, 1024), 80).convert("RGB")  # a ground the colour test cannot read
    sp = tmp_path / "s.png"
    im.save(sp)
    a = Image.new("L", (1536, 1024), 0)
    d = ImageDraw.Draw(a)
    rects = [(60, 100, 200, 900), (500, 120, 620, 880), (800, 80, 1000, 940), (1250, 150, 1330, 850)]
    for r in rects:
        d.rectangle(r, fill=255)
    ap = tmp_path / "alpha.png"
    Image.merge("RGBA", (*im.split(), a)).save(ap)
    got = dataset.crop_sheet(sp, str(tmp_path / "o"), alpha_path=ap)
    assert [g[2] for g in got] == [""] * 4
    assert Image.open(got[0][1]).width == 141 + 2 * round(141 * dataset.CROP_PAD)


def test_a_crop_cut_by_the_edge_is_stored_rejected_with_its_reason_and_never_a_candidate(cfg, tmp_path, monkeypatch):
    seed(cfg, tmp_path, n=1)

    class EdgeFake(Fake):
        def __call__(self, jobs_path, out, manifest_path, **kw):
            res = super().__call__(jobs_path, out, manifest_path, **kw)
            for j in self.calls[-1]["jobs"]:
                figure_sheet(Path(out) / "exp" / f"{j['id']}.png", [(0, 100, 150, 900), (500, 120, 620, 880),
                                                                    (780, 80, 1010, 940), (1250, 150, 1330, 850)])
            return res

    monkeypatch.setattr(comfy, "run_batch_file", EdgeFake())
    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    got = {i["suggested_view"]: i for i in items(cfg) if i["file"].startswith("exp/")}
    assert got["front"]["status"] == "rejected" and got["front"]["reason"] == "figure cut by the crop"
    assert got["front"]["by"] == "expand" and (ds_dir(cfg) / got["front"]["file"]).is_file()
    assert [v for v, i in got.items() if i["status"] == "candidate"] == ["three-quarter", "side", "back"]
    assert len(r["added"]) == 4 and all(i["view"] == "" for i in got.values())


def test_the_sheets_own_cutout_alpha_is_used_for_its_crops(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1)
    calls = []

    def cut(src, dst):
        calls.append(Path(src).name)
        if "posesheet" in Path(src).name:  # the sheet: one figure per quarter, drawn as alpha only
            a = Image.new("L", (1536, 1024), 0)
            ImageDraw.Draw(a).rectangle([40, 100, 200, 900], fill=255)  # front figure only
            Image.merge("RGBA", (*Image.new("RGB", (1536, 1024)).split(), a)).save(dst)
        else:
            Image.new("RGBA", (64, 64), (1, 2, 3, 0)).save(dst)

    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner(), cutout=cut)
    assert any("posesheet" in c for c in calls)
    got = {i["suggested_view"]: i for i in items(cfg) if i["file"].startswith("exp/")}
    assert got["front"]["status"] == "candidate" and got["side"]["status"] == "rejected"  # alpha says: front only


def test_expand_pose_sheet_ingest_makes_four_candidates_with_a_suggested_view_never_applied(cfg, tmp_path, fake):
    seed(cfg, tmp_path, n=1, prompt="1girl, silver hair", class_tag="1girl")
    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    assert r["jobs"] == 1 and len(r["added"]) == 4 and r["failed"] == []
    got = [i for i in items(cfg) if i["file"].startswith("exp/")]
    assert [i["suggested_view"] for i in got] == ["front", "three-quarter", "side", "back"]
    for i in got:
        assert i["origin"] == "pose" and i["status"] == "candidate" and i["view"] == "" and i["parent"] == "raw/p0.png"
        assert i["source"] == "user-own" and (ds_dir(cfg) / i["file"]).is_file()
        assert i["prompt"].startswith("1girl, silver hair") and "side" not in i["prompt"]
    again = dataset.expand(cfg, "hero", poses=1, run_batch=runner())  # resume: nothing is added twice
    assert again["added"] == [] and len([i for i in items(cfg) if i["origin"] == "pose"]) == 4


def test_a_pose_sheet_that_did_not_render_adds_nothing(cfg, tmp_path, monkeypatch):
    seed(cfg, tmp_path, n=1)
    t = dataset._tag("raw/p0.png")
    monkeypatch.setattr(comfy, "run_batch_file", Fake(failing=[f"hero-posesheet-{t}-1"]))
    r = dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    assert r["added"] == [] and r["failed"] == [f"hero-posesheet-{t}-1"]


def test_sheet_crops_keep_the_picks_source_as_they_are_img2img_of_it(cfg, tmp_path, fake):
    for src in ("licensed", "user-own", "generated-local"):
        make(cfg, f"h-{src}")
        dataset.add(cfg, f"h-{src}", [png(tmp_path / src / "p0.png")], source=src)
        dataset.expand(cfg, f"h-{src}", poses=1, run_batch=runner())
        got = [i for i in items(cfg, f"h-{src}") if i["origin"] == "pose"]
        assert len(got) == 4 and {i["source"] for i in got} == {src}


def test_a_corrupt_sheet_output_is_a_failed_job_keeps_the_other_items_and_is_removed_for_the_rerun(
        cfg, tmp_path, monkeypatch):
    seed(cfg, tmp_path, n=1)
    t = dataset._tag("raw/p0.png")
    sheet_id = f"hero-posesheet-{t}-1"

    class Corrupting(Fake):
        def __call__(self, jobs_path, out, manifest_path, **kw):
            res = super().__call__(jobs_path, out, manifest_path, **kw)
            bad = Path(out) / "exp" / f"{sheet_id}.png"
            if bad.exists():
                bad.write_bytes(b"notpng")
            return res

    monkeypatch.setattr(comfy, "run_batch_file", Corrupting())
    r = dataset.expand(cfg, "hero", lighting=1, poses=1, run_batch=runner())  # no traceback
    assert sheet_id in r["failed"] and any(sheet_id in w for w in r["warnings"])
    assert [i["origin"] for i in items(cfg) if i["file"].startswith("exp/")] == ["lighting"]  # the other job kept
    assert not (ds_dir(cfg) / "exp" / f"{sheet_id}.png").exists()  # gone, so batch resume renders it again
    monkeypatch.setattr(comfy, "run_batch_file", Fake())
    again = dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    assert again["failed"] == [] and len(again["added"]) == 4


def caption_texts(cfg):
    return [f.read_text(encoding="utf-8") for f in (ds_dir(cfg) / "img").rglob("*.txt")]


def test_suggested_view_is_shown_on_the_sheet_and_in_the_build_warning_but_not_applied(cfg, tmp_path, fake):
    from lart_art.lora import captions, gate
    seed(cfg, tmp_path, n=1, prompt="1girl, silver hair", class_tag="1girl")
    dataset.expand(cfg, "hero", poses=1, run_batch=runner())
    its = items(cfg)
    for i in its:
        if i["file"].startswith("exp/"):
            i["status"] = "kept"
    (ds_dir(cfg) / "items.json").write_text(json.dumps(its), encoding="utf-8")
    html = gate.sheet(cfg, "hero", str(tmp_path / "s.html"))["html"]
    assert "requested view: side, check it" in Path(html).read_text(encoding="utf-8")
    r = captions.build(cfg, "hero")
    (w,) = [w for w in r["warnings"] if "no view tag" in w]
    assert "(requested view: front, check it)" in w and "--view" in w and "<requested view>" in w
    for t in caption_texts(cfg):
        assert "front" not in t and "profile" not in t
    assert all(i["view"] == "" for i in items(cfg) if i.get("suggested_view"))  # a hint, never written to view
    side = [i["file"] for i in items(cfg) if i.get("suggested_view") == "side"][0]
    gate.mark(cfg, "hero", side, "keep", view="from side, profile")
    assert [i["view"] for i in items(cfg) if i.get("suggested_view") == "side"] == ["from side, profile"]


def test_cli_modes_reach_expand(cfg, tmp_path, fake, capsys):
    comfy.cmd_lora(ns(action="new", file="hero", kind="character", trigger=["zkhero"], class_tag="1girl"))
    comfy.cmd_lora(ns(action="add", file="hero", rest=[png(tmp_path / "a.png")], source="user-own"))
    comfy.cmd_lora(ns(action="expand", file="hero", lighting=1))
    assert fake.calls[0]["jobs"][0]["denoise"] == 0.55 and fake.calls[0]["jobs"][0]["controls"]
    comfy.cmd_lora(ns(action="expand", file="hero", poses=1))
    assert fake.calls[1]["jobs"][0]["size"] == [1536, 1024]
    sp = tmp_path / "ps.png"
    Image.fromarray(poses.turnaround_sheet((2048, 1024), "female")).save(sp)
    comfy.cmd_lora(ns(action="expand", file="hero", poses=1, pose_mode="each", pose_sheet=str(sp)))
    assert fake.calls[2]["jobs"][0]["denoise"] == 0.55 and fake.calls[2]["jobs"][0]["size"] == [832, 1216]


# ------------------------------------------------------------ the command line
def test_cmd_lora_new_add_expand_through_comfy(cfg, tmp_path, fake, capsys):
    comfy.cmd_lora(ns(action="new", file="hero", kind="character", trigger=["zkhero"], class_tag="1girl"))
    assert "hero" in capsys.readouterr().out and (ds_dir(cfg) / "meta.json").is_file()
    img = png(tmp_path / "a.png", (700, 1500))
    comfy.cmd_lora(ns(action="add", file="hero", rest=[img], source="user-own"))
    out = capsys.readouterr().out
    assert "raw/a.png" in out and "warning" in out and "lora expand" in out
    comfy.cmd_lora(ns(action="expand", file="hero", zoom=1, lighting=1, lighting_mode="subtle"))
    assert "new candidate" in capsys.readouterr().out
    assert len(fake.calls) == 1 and fake.calls[0]["jobs"][0]["denoise"] == 0.35


def test_cmd_lora_errors_exit_1_and_failed_jobs_exit_1(cfg, tmp_path, monkeypatch):
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="new", file="a b", kind="character", trigger=["x"]))
    assert isinstance(e.value.code, str) and "dataset name" in e.value.code  # sys.exit(text) is exit status 1
    comfy.cmd_lora(ns(action="new", file="hero", kind="character", trigger=["zkhero"]))
    comfy.cmd_lora(ns(action="add", file="hero", rest=[png(tmp_path / "a.png")], source="user-own"))
    monkeypatch.setattr(comfy, "run_batch_file", Fake(failing=[f"hero-light-{dataset._tag('raw/a.png')}-1"]))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="expand", file="hero", lighting=1, lighting_mode="subtle"))
    assert isinstance(e.value.code, str) and "hero-light-" in e.value.code


def test_expand_for_an_unaccepted_noobai_dataset_exits_5_in_the_real_batch_path(cfg, tmp_path, monkeypatch):
    """Real comfy.run_batch_file and batch.run; only ComfyUI itself (submit, stage_input, require_up) is replaced."""
    seed(cfg, tmp_path, n=1, base="noobai")
    sheet_path = tmp_path / "pose.png"
    Image.fromarray(poses.turnaround_sheet((2048, 1024), "female")).save(sheet_path)
    g = guides(tmp_path / "g", ("side",))
    touched = []
    monkeypatch.setattr(comfy, "submit", lambda *a, **k: touched.append("submit"))
    monkeypatch.setattr(comfy, "stage_input", lambda p: touched.append("stage") or p)
    monkeypatch.setattr(comfy, "require_up", lambda: touched.append("up"))
    before = (ds_dir(cfg) / "items.json").read_text(encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="expand", file="hero", lighting=1, poses=1, pose_sheet=str(sheet_path),
                          headings=str(g), prompt="a lantern"))
    assert e.value.code == 5 and touched == []
    assert (ds_dir(cfg) / "items.json").read_text(encoding="utf-8") == before
    assert not list((ds_dir(cfg) / "exp").glob("*.png")) and not (ds_dir(cfg) / "exp" / "manifest.json").exists()
    jobs = json.loads((ds_dir(cfg) / "exp" / "jobs.json").read_text(encoding="utf-8"))
    assert {j["code"] for j in jobs} == {"light", "pose", "heading"}
    assert {j["model"] for j in jobs} == {"noobai"}


def test_expand_with_a_commercial_base_runs_the_real_batch_path(cfg, tmp_path, monkeypatch):
    seed(cfg, tmp_path, n=1, base="sdxl_base")
    rig = []

    def submit(wf, out_dir, label, front=False):
        rig.append(label)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(out_dir) / f"{label}_out.png"
        Image.new("RGB", (64, 64)).save(dst)
        return [str(dst)]

    monkeypatch.setattr(comfy, "submit", submit)
    monkeypatch.setattr(comfy, "stage_input", lambda p: p)
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    comfy.cmd_lora(ns(action="expand", file="hero", lighting=1))
    assert len(rig) == 1 and [i["origin"] for i in items(cfg) if i["status"] == "candidate"] == ["lighting"]


def test_main_parses_the_dataset_commands(cfg, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "init", lambda: None)
    comfy.main(["lora", "new", "hero", "--kind", "character", "--trigger", "zkhero", "--class", "1girl, solo"])
    img = png(tmp_path / "a.png")
    comfy.main(["lora", "add", "hero", img, "--source", "user-own"])
    assert items(cfg)[0]["file"] == "raw/a.png"
    monkeypatch.setattr(comfy, "run_batch_file", Fake())
    comfy.main(["lora", "expand", "hero", "--lighting", "2", "--front"])
    assert len([i for i in items(cfg) if i["origin"] == "lighting"]) == 2
    comfy.main(["lora", "new", "fit", "--kind", "outfit", "--trigger", "coat=zkcoat", "--trigger", "boots=zkboots"])
    assert json.loads((ds_dir(cfg, "fit") / "meta.json").read_text())["triggers"]["boots"] == "zkboots"


def test_register_still_takes_its_own_kinds(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "init", lambda: None)
    with pytest.raises(SystemExit):
        comfy.main(["lora", "register", "f.safetensors", "--kind", "bogus"])


def test_cmd_batch_runs_through_run_batch_file(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(comfy, "run_batch_file", lambda *a, **kw: seen.append((a, kw)) or
                        {"done": ["x"], "skipped": [], "failed": []})
    comfy.cmd_batch(argparse.Namespace(jobs="j.json", out="o", manifest="m.json", only="A,B", resume=True, front=True))
    assert seen == [(("j.json", "o", "m.json"), dict(only=["A", "B"], resume=True, front=True))]


# ------------------------------------------------------------ names, paths, guide refusals
def test_zoom_names_are_distinct_for_picks_whose_stems_sanitize_alike(cfg, tmp_path):
    make(cfg)
    names = ["角色.png", "立绘.png", "a b.png", "a-b.png"]
    files = [png(tmp_path / "in" / n, (700, 1500), (10 * i + 5, 40, 40)) for i, n in enumerate(names)]
    dataset.add(cfg, "hero", files, source="user-own")
    r = dataset.expand(cfg, "hero", zoom=12)
    got = [i for i in items(cfg) if i["origin"] == "zoom"]
    assert len(r["added"]) == 12 and len({i["file"] for i in got}) == 12
    assert {i["parent"] for i in got} == {f"raw/{n}" for n in names}
    for i in got:  # each crop really came from its parent: the parent's colour
        parent_px = Image.open(ds_dir(cfg) / i["parent"]).getpixel((0, 0))
        assert Image.open(ds_dir(cfg) / i["file"]).getpixel((5, 5)) == parent_px
    # order independent: adding the same picks in another order names the crops the same
    make(cfg, "hero2")
    dataset.add(cfg, "hero2", files[::-1], source="user-own")
    dataset.expand(cfg, "hero2", zoom=12)
    assert {i["file"] for i in items(cfg, "hero2") if i["origin"] == "zoom"} == {i["file"] for i in got}


def test_lighting_ids_are_distinct_for_look_alike_stems(cfg, tmp_path, fake):
    make(cfg)
    dataset.add(cfg, "hero", [png(tmp_path / "in" / "a b.png"), png(tmp_path / "in" / "a-b.png"),
                              png(tmp_path / "in" / "角色.png"), png(tmp_path / "in" / "立绘.png")], source="user-own")
    dataset.expand(cfg, "hero", lighting=4, run_batch=runner())
    ids = [j["id"] for j in fake.calls[0]["jobs"]]
    assert len(set(i.casefold() for i in ids)) == 4 and all(i.isascii() for i in ids)
    assert len([i for i in items(cfg) if i["origin"] == "lighting"]) == 4
    batch.load_jobs(fake.calls[0]["jobs_path"])


def test_headings_inputs_get_the_add_refusals(cfg, tmp_path, fake):
    make(cfg, kind="object")
    g = guides(tmp_path / "g", ("side", "top"))
    side_car = Path(str(g / "top_clay.png") + ".source.json")
    side_car.write_text(json.dumps({"ai": False, "source": "user-stl"}))
    msg = fail(cfg, dataset.expand, "hero", headings=str(g), subject="a lantern", run_batch=runner())
    assert "top_clay.png" in msg and "user-STL" in msg and fake.calls == []
    side_car.unlink()
    cfg["do_not_train"] = ["*/g/side_lineart.png"]
    assert "do_not_train" in fail(cfg, dataset.expand, "hero", headings=str(g), subject="a lantern", run_batch=runner())
    cfg["do_not_train"] = []
    dataset.expand(cfg, "hero", headings=str(g), subject="a lantern", run_batch=runner())
    assert len(fake.calls[0]["jobs"]) == 2


def test_spaces_and_non_ascii_in_workspace_and_image_paths(tmp_path, monkeypatch, fake):
    c = {"stack_dir": str(tmp_path / "my stack é"), "licenses_accepted": {}}
    monkeypatch.setattr(comfy, "CONFIG", c)
    dataset.new(c, "hero", "character", triggers=["zkhero"])
    img = png(tmp_path / "ma photos ü" / "héros 1.png", (700, 1500))
    dataset.add(c, "hero", [img], source="user-own")
    r = dataset.expand(c, "hero", zoom=1, lighting=1, run_batch=runner())
    assert len(r["added"]) == 2 and r["failed"] == []
    job = fake.calls[0]["jobs"][0]
    assert "my stack é" in job["init"] and Path(job["init"]).is_file()
    loaded = batch.load_jobs(fake.calls[0]["jobs_path"])
    assert loaded[0]["init"] == job["init"]
    assert all((ds_dir(c) / i["file"]).is_file() for i in items(c))


def test_pose_and_heading_items_do_not_record_the_requested_view(cfg, tmp_path, fake):
    """The jobs still ask for the view, but the stored prompt (the caption's start) has none: the user sets it."""
    seed(cfg, tmp_path, n=1, prompt="1girl, silver hair")
    sheet_path = tmp_path / "pose.png"
    Image.fromarray(poses.turnaround_sheet((2048, 1024), "female")).save(sheet_path)
    dataset.expand(cfg, "hero", poses=4, pose_sheet=str(sheet_path), pose_mode="each", run_batch=runner())
    assert any("from behind" in j["prompt"] for j in fake.calls[0]["jobs"])  # generation is unchanged
    assert all("_caption" not in j for j in fake.calls[0]["jobs"])
    got = [i for i in items(cfg) if i["origin"] == "pose"]
    assert len(got) == 4 and all(i["prompt"] == "1girl, silver hair, solo, full body" for i in got)
    assert all(i["view"] == "" for i in got)  # empty view = the user has not set it yet

    g = guides(tmp_path / "guides", ("side", "top"))
    dataset.expand(cfg, "hero", headings=str(g), subject="a brass lantern", run_batch=runner())
    heads = [i for i in items(cfg) if i["origin"] == "heading"]
    assert len(heads) == 2 and all(i["prompt"] == "a brass lantern, simple background" and i["view"] == "" for i in heads)


# ------------------------------------------------------------ the pick cut-out: licence first, and what it does
def test_an_unaccepted_noobai_base_exits_5_before_the_pick_cutout_touches_comfyui(cfg, tmp_path, monkeypatch):
    seed(cfg, tmp_path, n=1, base="noobai")
    touched = []
    monkeypatch.setattr(comfy, "_model_file", lambda *a, **k: "birefnet.safetensors")  # the cut-out model is installed
    monkeypatch.setattr(comfy, "require_up", lambda: touched.append("up"))  # and ComfyUI is up
    monkeypatch.setattr(comfy, "stage_input", lambda p: touched.append("stage") or p)
    monkeypatch.setattr(comfy, "submit", lambda *a, **k: touched.append("submit") or [])
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="expand", file="hero", poses=1))
    assert e.value.code == 5 and touched == []
    assert not list((ds_dir(cfg) / "exp" / "guides").glob("cutout-*"))


def test_lora_cutout_checks_licence_then_models_then_that_comfyui_is_up_and_copies_the_file(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(comfy, "load_manifest", lambda: {"models": []})
    monkeypatch.setattr(comfy, "require_license", lambda *a: order.append("licence"))
    monkeypatch.setattr(comfy, "_require_models", lambda m, ids: order.append("models") or None)
    monkeypatch.setattr(comfy, "require_up", lambda: order.append("up"))
    monkeypatch.setattr(comfy, "stage_input", lambda p: order.append("stage") or p)
    monkeypatch.setattr(comfy.graphs if hasattr(comfy, "graphs") else __import__("lart_art.graphs", fromlist=["x"]),
                        "build_cutout", lambda name, catalogue=None: {"wf": name})
    monkeypatch.setattr(comfy, "check_workflow_licenses", lambda *a: order.append("wf-licence"))

    def submit(wf, out_dir, label, front=False):
        order.append("submit")
        dst = Path(out_dir) / "cut.png"
        Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(dst)
        return [str(dst), str(Path(out_dir) / "note.txt")]

    monkeypatch.setattr(comfy, "submit", submit)
    src = png(tmp_path / "in.png")
    dst = tmp_path / "deep" / "out" / "cutout.png"
    comfy._lora_cutout(src, str(dst))
    assert order == ["licence", "models", "up", "stage", "wf-licence", "submit"]
    assert Image.open(dst).size == (8, 8)  # the made PNG was copied, the folder created


def test_lora_cutout_with_no_image_made_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "load_manifest", lambda: {"models": []})
    for n in ("require_license", "_require_models"):
        monkeypatch.setattr(comfy, n, lambda *a: None)
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    monkeypatch.setattr(comfy, "stage_input", lambda p: p)
    monkeypatch.setattr(comfy, "check_workflow_licenses", lambda *a: None)
    monkeypatch.setattr("lart_art.graphs.build_cutout", lambda name, catalogue=None: {})
    monkeypatch.setattr(comfy, "submit", lambda *a, **k: [])
    with pytest.raises(RuntimeError):
        comfy._lora_cutout(png(tmp_path / "in.png"), str(tmp_path / "o.png"))


# ------------------------------------------------------------ the sheet's init: the figure fills its skeleton
def test_place_picks_scales_the_figure_to_the_skeleton_not_the_pick_with_its_margins(tmp_path):
    pick = tmp_path / "pick.png"  # a small figure in a big frame (the knight pick's shape: lots of backdrop)
    im = Image.new("RGB", (832, 1216), (200, 200, 200))
    ImageDraw.Draw(im).rectangle([300, 300, 500, 800], fill=(40, 60, 160))
    im.save(pick)
    POSE = (1536, 1024)
    sheet = poses.turnaround_sheet(POSE)
    guide = tmp_path / "guide.png"
    Image.fromarray(sheet).save(guide)
    out = dataset.place_picks(pick, POSE, tmp_path / "init.png", guide=guide)
    got = np.asarray(Image.open(out).convert("RGB")).astype(int)
    blue = (got[..., 2] > 120) & (got[..., 0] < 90)
    for i, box in enumerate(dataset._skeleton_boxes(guide, 4)):
        cols = blue[:, round(i * 384): round((i + 1) * 384)]
        ys, xs = np.nonzero(cols)
        skel_h = box[3] - box[1]
        assert abs((ys.max() - ys.min() + 1) - skel_h) <= 0.06 * skel_h  # as tall as the skeleton
        assert abs((ys.min() + ys.max()) / 2 - (box[1] + box[3]) / 2) <= 0.03 * skel_h  # and centred on it
        assert abs((xs.min() + xs.max()) / 2 + i * 384 - (box[0] + box[2]) / 2) <= 0.06 * 384


def test_place_picks_without_a_guide_still_fits_the_figure_in_each_cell(tmp_path):
    pick = tmp_path / "pick.png"
    Image.new("RGB", (400, 600), (50, 60, 170)).save(pick)
    out = dataset.place_picks(pick, (1536, 1024), tmp_path / "init.png")
    got = np.asarray(Image.open(out).convert("RGB")).astype(int)
    blue = (got[..., 2] > 120) & (got[..., 0] < 90)
    ys, xs = np.nonzero(blue[:, :384])
    assert ys.max() - ys.min() + 1 <= 0.9 * 1024 + 2 and xs.max() - xs.min() + 1 <= 384
