"""The LoRA dataset gates and review sheet. The embedder is patched to fixed vectors: no torch, no GPU."""
import argparse
import json
import shutil
import subprocess
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import comfy
from lart_art import guided
from lart_art.lora import dataset, gate

NS = dict(action=None, file=None, rest=[], name=None, base=None, licence=None, commercial=None, source=None,
          kind=None, trigger=None, strength=0.85, class_tag=None, from_manifest=None, ids=None, crop_figures=False,
          subset=None, zoom=0, lighting=0, poses=0, pose_sheet=None, headings=None, prompt=None, front=False,
          group=None, floor=0.45, out=None, reason=None)


def ns(**kw):
    d = dict(NS)
    d.update(kw)
    return argparse.Namespace(**d)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    hf = tmp_path / "dinov3"
    hf.mkdir()
    c = {"stack_dir": str(tmp_path / "stack"), "licenses_accepted": {"dinov3_vitl": "2026-11-28"},
         "dinov3_hf": str(hf)}
    monkeypatch.setattr(comfy, "CONFIG", c)
    return c


def ds_dir(cfg, name):
    return Path(cfg["stack_dir"]) / "training" / "datasets" / name


def png(path, size=(64, 64)):
    """A noise picture that differs per file name (solid colours would all be near-duplicates of each other)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(zlib.crc32(path.name.encode()))
    Image.fromarray(rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)).save(path)


def build(cfg, name, raws=(), cands=(), kind="character"):
    """A dataset with kept picks `raws` and candidate expansions `cands` ((file, origin) pairs)."""
    dataset.new(cfg, name, kind, triggers=["zk" + name])
    ds = ds_dir(cfg, name)
    items = []
    for f in raws:
        png(ds / "raw" / f)
        items.append(dataset._item(f"raw/{f}", "pick", "user-own", "kept"))
    for f, origin in cands:
        png(ds / "exp" / f)
        items.append(dataset._item(f"exp/{f}", origin, "generated-local", "candidate"))
    dataset.save_items(cfg, name, items)


def fixed(vectors):
    """An embedder returning the vector registered for each file name."""
    def embed(cfg_, paths):
        return np.array([vectors[Path(p).name] for p in paths], dtype=np.float32)
    return embed


def by_file(cfg, name):
    return {i["file"]: i for i in dataset.load_items(cfg, name)}


A, B, C = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]


def unit(*v):
    v = np.array(v, dtype=np.float32)
    return (v / np.linalg.norm(v)).tolist()


# ------------------------------------------------------------ identity
def test_identity_keeps_closer_to_own_and_above_floor(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("own.png", "zoom"), ("near_other.png", "zoom"), ("low.png", "zoom")])
    build(cfg, "other", raws=["b.png"])
    vecs = {"a.png": A, "b.png": B,
            "own.png": unit(1, 0.2, 0),         # own 0.98, other 0.2: keep
            "near_other.png": unit(0.6, 1, 0),  # own 0.51 but other 0.86: reject (closer to the other)
            "low.png": unit(0.3, 0, 1)}         # own 0.29 < floor, other 0: reject (floor)
    r = gate.identity(cfg, "hero", group=["hero", "other"], embed=fixed(vecs))
    got = by_file(cfg, "hero")
    assert got["exp/own.png"]["status"] == "kept" and got["exp/own.png"]["sim"] == pytest.approx(0.98, abs=0.01)
    assert got["exp/near_other.png"]["status"] == "rejected" and "other" in got["exp/near_other.png"]["reason"]
    assert got["exp/low.png"]["status"] == "rejected" and "floor" in got["exp/low.png"]["reason"]
    assert got["raw/a.png"]["status"] == "kept"  # picks are never touched
    assert r["kept"] == 1 and r["rejected"] == 2 and not r["skipped"]


def test_identity_without_group_applies_only_the_floor(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom"), ("y.png", "zoom")])
    vecs = {"a.png": A, "x.png": unit(0.6, 1, 0), "y.png": unit(0.2, 0, 1)}  # x own 0.51, y own 0.2
    gate.identity(cfg, "hero", embed=fixed(vecs))
    got = by_file(cfg, "hero")
    assert got["exp/x.png"]["status"] == "kept" and got["exp/y.png"]["status"] == "rejected"


def test_identity_without_dinov3_marks_everything_needs_eyes(cfg, capsys):
    cfg["licenses_accepted"] = {}
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom"), ("y.png", "lighting")])

    def boom(*a, **k):
        raise AssertionError("the embedder must not run")
    r = gate.identity(cfg, "hero", embed=boom)
    got = by_file(cfg, "hero")
    assert r["skipped"] and "dinov3_vitl" in r["note"]
    for f in ("exp/x.png", "exp/y.png"):
        assert got[f]["status"] == "candidate" and got[f]["reason"].startswith("needs-eyes")
    assert got["raw/a.png"]["status"] == "kept"
    assert "needs-eyes" in capsys.readouterr().out


def test_identity_without_hf_folder_also_skips(cfg):
    cfg["dinov3_hf"] = str(Path(cfg["dinov3_hf"]) / "missing")
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    r = gate.identity(cfg, "hero", embed=lambda *a: 1 / 0)
    assert r["skipped"] and "dinov3_hf" in r["note"]
    assert by_file(cfg, "hero")["exp/x.png"]["reason"].startswith("needs-eyes")


def test_identity_does_not_override_a_users_mark(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    gate.mark(cfg, "hero", "exp/x.png", "keep", "I like it")
    gate.identity(cfg, "hero", embed=fixed({"a.png": A, "x.png": C}))  # would fail the floor
    got = by_file(cfg, "hero")["exp/x.png"]
    assert got["status"] == "kept" and got["by"] == "user"


# ------------------------------------------------------------ lighting cap
def test_lighting_cap_keeps_the_most_similar_third(cfg):
    build(cfg, "hero", raws=["a.png", "b.png", "c.png"], cands=[(f"l{k}.png", "lighting") for k in range(6)])
    items = dataset.load_items(cfg, "hero")
    for k, i in enumerate(i for i in items if i["origin"] == "lighting"):
        i["status"], i["sim"] = "kept", 0.5 + 0.05 * k  # l5 is the most similar
    dataset.save_items(cfg, "hero", items)
    r = gate.lighting_cap(cfg, "hero")
    got = by_file(cfg, "hero")
    kept = sorted(f for f, i in got.items() if i["origin"] == "lighting" and i["status"] == "kept")
    assert kept == ["exp/l5.png"]  # M = 3 kept non-lighting images: L <= 3 // 2 = 1 (a third of the final 4)
    assert r["capped"] == 5
    assert got["exp/l0.png"]["status"] == "rejected" and "lighting" in got["exp/l0.png"]["reason"]


# ------------------------------------------------------------ dedupe
def test_dedupe_drops_a_near_copy(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("copy.png", "zoom"), ("diff.png", "zoom")])
    ds = ds_dir(cfg, "hero")
    rng = np.random.default_rng(3)
    base = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    Image.fromarray(base).save(ds / "raw" / "a.png")
    Image.fromarray(np.clip(base.astype(int) + 2, 0, 255).astype(np.uint8)).save(ds / "exp" / "copy.png")
    Image.fromarray(rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)).save(ds / "exp" / "diff.png")
    r = gate.dedupe(cfg, "hero")
    got = by_file(cfg, "hero")
    assert got["exp/copy.png"]["status"] == "rejected" and "near-duplicate" in got["exp/copy.png"]["reason"]
    assert got["exp/diff.png"]["status"] == "candidate"
    assert r["dropped"] == 1


def _figure(shift=(0, 0), arm=0, dim=0):
    """A synthetic standing figure on a gradient: shift moves it, arm raises one arm, dim darkens the whole image."""
    px = np.tile(np.linspace(90, 200, 256), (256, 1))
    im = Image.fromarray(px.astype(np.uint8))
    d = ImageDraw.Draw(im)
    x, y = 128 + shift[0], 128 + shift[1]
    d.ellipse([x - 20, y - 90, x + 20, y - 50], fill=20)
    d.rectangle([x - 25, y - 50, x + 25, y + 40], fill=30)
    d.rectangle([x - 20, y + 40, x + 20, y + 110], fill=25)
    d.rectangle([x + 25, y - 45, x + 40, y + 10], fill=30) if not arm else d.rectangle([x + 25, y - 110, x + 40, y - 45], fill=30)
    return Image.fromarray(np.clip(np.asarray(im).astype(int) - dim, 0, 255).astype(np.uint8)).convert("RGB")


def test_dedupe_keeps_real_variants_and_drops_lighting_copies(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("light.png", "lighting"), ("moved.png", "pose"), ("arm.png", "pose")])
    ds = ds_dir(cfg, "hero")
    _figure().save(ds / "raw" / "a.png")
    _figure(dim=6).save(ds / "exp" / "light.png")
    _figure(shift=(30, 10)).save(ds / "exp" / "moved.png")
    _figure(arm=1, shift=(-20, 0)).save(ds / "exp" / "arm.png")
    r = gate.dedupe(cfg, "hero")
    got = by_file(cfg, "hero")
    assert got["exp/light.png"]["status"] == "rejected" and "near-duplicate" in got["exp/light.png"]["reason"]
    assert got["exp/moved.png"]["status"] == "candidate" and got["exp/arm.png"]["status"] == "candidate"
    assert r["dropped"] == 1


def test_dedupe_compares_candidates_with_each_other(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("p.png", "pose"), ("p2.png", "pose")])
    ds = ds_dir(cfg, "hero")
    _figure().save(ds / "raw" / "a.png")
    _figure(shift=(30, 10)).save(ds / "exp" / "p.png")
    _figure(shift=(30, 10), dim=5).save(ds / "exp" / "p2.png")
    assert gate.dedupe(cfg, "hero")["dropped"] == 1
    assert by_file(cfg, "hero")["exp/p2.png"]["status"] == "rejected"


def test_dedupe_needs_both_hash_and_grey_closeness(cfg):
    """A hash-close but grey-far pair is kept; a grey-close but hash-far pair is kept: both tests must hold."""
    a = (0, np.zeros((64, 64)))
    near_hash_far_grey = (1, np.full((64, 64), 30.0))
    far_hash_near_grey = (2 ** 100 - 1, np.zeros((64, 64)))
    assert not gate._dup(a, near_hash_far_grey, gate.HASH_DIST, gate.GREY_MAD)[0]
    assert not gate._dup(a, far_hash_near_grey, gate.HASH_DIST, gate.GREY_MAD)[0]
    assert gate._dup(a, (3, np.full((64, 64), 4.0)), gate.HASH_DIST, gate.GREY_MAD)[0]


def test_dedupe_thresholds_are_pinned_to_the_knight_calibration():
    # lighting near-copies: <= 12 bits / MAD 5.1; real pose variants: >= 16 bits / MAD 10.5 (knight, 2026-11-28)
    assert 12 < gate.HASH_DIST < 16
    assert 5.1 < gate.GREY_MAD < 10.5


def test_phash256_is_256_bits(tmp_path):
    png(tmp_path / "x.png")
    assert 0 <= gate.phash256(tmp_path / "x.png") < 2 ** 256


def test_phash_is_64_bits(tmp_path):
    png(tmp_path / "x.png")
    assert 0 <= gate.phash(tmp_path / "x.png") < 2 ** 64


# ------------------------------------------------------------ silhouette
def heading_dataset(cfg, draw_painted, name="ship"):
    """One heading candidate whose job's depth guide is a centred white box (the mask file sits beside it)."""
    build(cfg, name, raws=["a.png"], cands=[("ship-head-side.png", "heading")], kind="object")
    ds = ds_dir(cfg, name)
    guides = ds.parent.parent / "guides"
    guides.mkdir(parents=True, exist_ok=True)
    mask = Image.new("L", (100, 100), 0)
    ImageDraw.Draw(mask).rectangle([20, 20, 79, 79], fill=255)
    mask.save(guides / "side_mask.png")
    mask.save(guides / "side_depthguide.png")
    painted = Image.new("RGB", (100, 100), (10, 10, 10))
    draw_painted(ImageDraw.Draw(painted))
    painted.save(ds / "exp" / "ship-head-side.png")
    (ds / "exp" / "jobs.json").write_text(json.dumps([{"id": "ship-head-side", "controls": [
        {"model": "cn_depth", "image": str(guides / "side_depthguide.png")}]}]), encoding="utf-8")


def test_silhouette_uses_the_guided_thresholds(cfg):
    heading_dataset(cfg, lambda d: d.rectangle([20, 20, 79, 79], fill=(200, 60, 60)))
    r = gate.silhouette(cfg, "ship")
    assert by_file(cfg, "ship")["exp/ship-head-side.png"]["status"] == "candidate"
    assert r["checked"] == 1 and r["rejected"] == 0

    shutil.rmtree(Path(cfg["stack_dir"]))
    heading_dataset(cfg, lambda d: d.rectangle([0, 0, 40, 40], fill=(200, 60, 60)))  # off the guide
    r = gate.silhouette(cfg, "ship")
    got = by_file(cfg, "ship")["exp/ship-head-side.png"]
    assert got["status"] == "rejected" and "iou" in got["reason"] and r["rejected"] == 1
    assert (gate.SIL_IOU, gate.SIL_FILL, gate.SIL_SPILL) == (0.70, 0.80, 0.20)


def test_silhouette_without_a_guide_needs_eyes(cfg):
    heading_dataset(cfg, lambda d: d.rectangle([20, 20, 79, 79], fill=(200, 60, 60)))
    (ds_dir(cfg, "ship") / "exp" / "jobs.json").unlink()
    gate.silhouette(cfg, "ship")
    i = by_file(cfg, "ship")["exp/ship-head-side.png"]
    assert i["status"] == "candidate" and i["reason"].startswith("needs-eyes")


# ------------------------------------------------------------ the sheet
def test_sheet_lists_needs_eyes_and_low_similarity_first(cfg, tmp_path):
    build(cfg, "hero", raws=["a.png"], cands=[("z.png", "zoom"), ("l.png", "lighting"), ("p.png", "pose"), ("q.png", "zoom")])
    items = dataset.load_items(cfg, "hero")
    for i in items:
        f = i["file"]
        if f == "exp/p.png":
            i["reason"] = "needs-eyes: DINOv3 not available"
        elif f == "exp/l.png":
            i["sim"], i["status"] = 0.40, "kept"
        elif f == "exp/z.png":
            i["sim"], i["status"] = 0.90, "kept"
        elif f == "exp/q.png":
            i["sim"], i["status"] = 0.70, "kept"
    dataset.save_items(cfg, "hero", items)
    out = tmp_path / "out" / "sheet.html"
    r = gate.sheet(cfg, "hero", out, floor=0.45)
    page = out.read_text(encoding="utf-8")
    assert r["shown"] == 4
    assert page.index("exp/p.png") < page.index("exp/l.png") < page.index("exp/z.png")  # needs-eyes, low sim, then origins
    assert page.index("exp/p.png") < page.index("exp/q.png")
    assert "<input" in page and "lora mark hero" in page
    assert (out.parent / "sheet_files").is_dir()


def test_sheet_escapes_notes(cfg, tmp_path):
    build(cfg, "hero", raws=["a.png"], cands=[("z.png", "zoom")])
    items = dataset.load_items(cfg, "hero")
    items[1]["reason"] = "<script>alert(1)</script>"
    dataset.save_items(cfg, "hero", items)
    out = tmp_path / "s.html"
    gate.sheet(cfg, "hero", out)
    assert "<script>" not in out.read_text(encoding="utf-8")


# ------------------------------------------------------------ mark and the CLI
def test_mark_records_the_users_choice(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    gate.mark(cfg, "hero", "exp/x.png", "reject", "wrong face")
    i = by_file(cfg, "hero")["exp/x.png"]
    assert (i["status"], i["reason"], i["by"]) == ("rejected", "wrong face", "user")
    with pytest.raises(dataset.DatasetError):
        gate.mark(cfg, "hero", "exp/none.png", "keep")
    with pytest.raises(dataset.DatasetError):
        gate.mark(cfg, "hero", "exp/x.png", "maybe")


def test_mark_takes_a_dataset_relative_path_with_either_slash(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    gate.mark(cfg, "hero", r"exp\x.png", "keep")
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "kept"
    gate.mark(cfg, "hero", "exp/x.png", "reject")
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "rejected"


def test_mark_takes_an_absolute_path_inside_the_dataset_and_converts_it(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    full = ds_dir(cfg, "hero") / "exp" / "x.png"
    i = gate.mark(cfg, "hero", str(full), "reject", "no")
    assert i["file"] == "exp/x.png" and by_file(cfg, "hero")["exp/x.png"]["status"] == "rejected"


@pytest.mark.parametrize("where", ["elsewhere", "sibling dataset", "parent escape"])
def test_mark_refuses_a_path_outside_the_dataset_and_says_where_to_look(cfg, tmp_path, where):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    build(cfg, "other", raws=["b.png"], cands=[("x.png", "zoom")])
    bad = {"elsewhere": str(tmp_path / "x.png"), "sibling dataset": str(ds_dir(cfg, "other") / "exp" / "x.png"),
           "parent escape": "../other/exp/x.png"}[where]
    with pytest.raises(dataset.DatasetError) as e:
        gate.mark(cfg, "hero", bad, "keep")
    msg = str(e.value)
    assert msg.startswith(f"{bad} is not in dataset hero (expected a path under {ds_dir(cfg, 'hero')}")
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "candidate"
    assert by_file(cfg, "other")["exp/x.png"]["status"] == "candidate"


def test_cli_mark_outside_the_dataset_exits_1_with_the_hint(cfg, tmp_path):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="mark", file="hero", rest=[str(tmp_path / "x.png"), "keep"]))
    assert isinstance(e.value.code, str) and "is not in dataset hero" in e.value.code


def test_cli_gate_without_dinov3_exits_zero_and_prints_why(cfg, capsys):
    cfg["licenses_accepted"] = {}
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    comfy.cmd_lora(ns(action="gate", file="hero"))  # no SystemExit
    out = capsys.readouterr().out
    assert "needs-eyes" in out and "dinov3_vitl" in out
    assert by_file(cfg, "hero")["exp/x.png"]["reason"].startswith("needs-eyes")


def test_cli_gate_runs_every_gate_with_a_patched_embedder(cfg, monkeypatch):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    monkeypatch.setattr(gate, "run_embedder", fixed({"a.png": A, "x.png": A}))
    comfy.cmd_lora(ns(action="gate", file="hero", group="hero", floor=0.45))
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "kept"


def test_cli_sheet_and_mark(cfg, tmp_path):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    out = tmp_path / "sheet.html"
    comfy.cmd_lora(ns(action="sheet", file="hero", out=str(out)))
    assert out.is_file()
    comfy.cmd_lora(ns(action="mark", file="hero", rest=["exp/x.png", "keep"], reason="good"))
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "kept"
    with pytest.raises(SystemExit):
        comfy.cmd_lora(ns(action="mark", file="hero", rest=["exp/x.png"]))


def test_calibrate_prints_within_and_cross(cfg, capsys):
    build(cfg, "hero", raws=["a.png", "a2.png"])
    build(cfg, "other", raws=["b.png"])
    vecs = {"a.png": A, "a2.png": unit(1, 0.5, 0), "b.png": B}
    gate.calibrate(cfg, ["hero", "other"], embed=fixed(vecs))
    out = capsys.readouterr().out
    assert "hero" in out and "within" in out and "cross" in out


# ------------------------------------------------------------ fix round 1 (Q8, Q9, ties, re-runs, user marks)
def set_items(cfg, name, **by_name):
    """Patch records by file: set_items(cfg, 'hero', **{'exp/x.png': {...}}) is awkward, so pass a dict of dicts."""
    items = dataset.load_items(cfg, name)
    for i in items:
        i.update(by_name.get(i["file"], {}))
    dataset.save_items(cfg, name, items)


def test_lighting_cap_has_no_forced_minimum_and_counts_user_kept(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("l0.png", "lighting"), ("l1.png", "lighting")])
    patch = {"exp/l0.png": {"status": "kept", "sim": 0.9, "by": "gate"},
             "exp/l1.png": {"status": "kept", "sim": 0.8, "by": "gate"}}
    items = dataset.load_items(cfg, "hero")
    for i in items:
        i.update(patch.get(i["file"], {}))
    dataset.save_items(cfg, "hero", items)
    r = gate.lighting_cap(cfg, "hero")  # M = 1: 1 // 2 = 0 lighting images
    assert r["cap"] == 0 and r["capped"] == 2


def test_lighting_cap_leaves_user_marks_and_counts_them_toward_the_cap(cfg):
    build(cfg, "hero", raws=["a.png", "b.png", "c.png", "d.png"],
          cands=[("u.png", "lighting"), ("g1.png", "lighting"), ("g2.png", "lighting")])
    items = dataset.load_items(cfg, "hero")
    for i in items:
        if i["file"] == "exp/u.png":
            i.update(status="kept", by="user", sim=0.1)
        elif i["origin"] == "lighting":
            i.update(status="kept", by="gate", sim=0.9)
    dataset.save_items(cfg, "hero", items)
    r = gate.lighting_cap(cfg, "hero")  # M = 4: cap 2; the user's image takes one slot, one gate image fits
    got = by_file(cfg, "hero")
    assert got["exp/u.png"]["status"] == "kept" and got["exp/u.png"]["by"] == "user"
    kept = sorted(f for f, i in got.items() if i["origin"] == "lighting" and i["status"] == "kept")
    assert len(kept) == 2 and "exp/u.png" in kept
    assert r["capped"] == 1


def test_lighting_cap_never_rejects_a_user_kept_image_over_the_cap(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("u.png", "lighting")])
    gate.mark(cfg, "hero", "exp/u.png", "keep")
    gate.lighting_cap(cfg, "hero")  # M = 1, cap 0, but the user's choice stands
    assert by_file(cfg, "hero")["exp/u.png"]["status"] == "kept"


def test_dedupe_and_silhouette_leave_user_marks_alone(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("copy.png", "zoom")], kind="object")
    ds = ds_dir(cfg, "hero")
    shutil.copy(ds / "raw" / "a.png", ds / "exp" / "copy.png")  # an exact duplicate
    gate.mark(cfg, "hero", "exp/copy.png", "keep", "mine")
    assert gate.dedupe(cfg, "hero")["dropped"] == 0
    assert by_file(cfg, "hero")["exp/copy.png"]["status"] == "kept"

    heading_dataset(cfg, lambda d: d.rectangle([0, 0, 40, 40], fill=(200, 60, 60)), name="ship2")
    gate.mark(cfg, "ship2", "exp/ship-head-side.png", "keep", "my call")
    before = dict(by_file(cfg, "ship2")["exp/ship-head-side.png"])
    r = gate.silhouette(cfg, "ship2")
    got = by_file(cfg, "ship2")["exp/ship-head-side.png"]
    assert r["checked"] == 0 and got == before
    assert (got["status"], got["by"], got["reason"]) == ("kept", "user", "my call")


def test_identity_ties_are_strict_and_the_floor_is_inclusive(cfg):
    half = [0.5, 0.5, 0.5, 0.5]  # cosine exactly 0.5 with the first and the second axis
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    build(cfg, "other", raws=["b.png"])
    vecs = {"a.png": [1, 0, 0, 0], "b.png": [0, 1, 0, 0], "x.png": half}
    gate.identity(cfg, "hero", embed=fixed(vecs), floor=0.5)  # no group: own exactly at the floor is kept
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "kept"
    gate.identity(cfg, "hero", group=["hero", "other"], embed=fixed(vecs), floor=0.4)  # own == other: rejected
    got = by_file(cfg, "hero")["exp/x.png"]
    assert got["status"] == "rejected" and "not closer" in got["reason"]


def test_floor_override_changes_the_decision(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    vecs = {"a.png": A, "x.png": unit(0.4, 1, 0)}  # own about 0.37
    gate.identity(cfg, "hero", embed=fixed(vecs))
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "rejected"
    gate.identity(cfg, "hero", embed=fixed(vecs), floor=0.3)
    got = by_file(cfg, "hero")["exp/x.png"]
    assert got["status"] == "kept" and "under the floor" not in got["reason"]


def test_rerun_with_a_lower_floor_revives_gate_rejections_but_not_user_marks(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom"), ("y.png", "zoom")])
    vecs = {"a.png": A, "x.png": unit(0.4, 1, 0), "y.png": unit(0.4, 1, 0)}
    gate.identity(cfg, "hero", embed=fixed(vecs))
    gate.mark(cfg, "hero", "exp/y.png", "reject", "no")
    gate.identity(cfg, "hero", embed=fixed(vecs), floor=0.3)
    got = by_file(cfg, "hero")
    assert got["exp/x.png"]["status"] == "kept"
    assert got["exp/y.png"]["status"] == "rejected" and got["exp/y.png"]["by"] == "user"


def test_identity_does_not_revive_a_dedupe_rejection(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("copy.png", "zoom")])
    ds = ds_dir(cfg, "hero")
    shutil.copy(ds / "raw" / "a.png", ds / "exp" / "copy.png")
    gate.dedupe(cfg, "hero")
    gate.identity(cfg, "hero", embed=fixed({"a.png": A, "copy.png": A}))
    assert by_file(cfg, "hero")["exp/copy.png"]["status"] == "rejected"


def test_silhouette_reason_only_written_on_candidates(cfg):
    heading_dataset(cfg, lambda d: d.rectangle([20, 20, 79, 79], fill=(200, 60, 60)))
    (ds_dir(cfg, "ship") / "exp" / "jobs.json").unlink()
    set_items(cfg, "ship", **{"exp/ship-head-side.png": {"status": "kept", "by": "gate", "gate": "identity",
                                                          "reason": "identity: own 0.90"}})
    gate.silhouette(cfg, "ship")
    assert by_file(cfg, "ship")["exp/ship-head-side.png"]["reason"] == "identity: own 0.90"


# ------------------------------------------------------------ exit codes (Q9)
def test_trainer_env_missing_with_dinov3_ready_exits_2(cfg, capsys):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])  # DINOv3 accepted, but no trainer env under stack_dir
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="gate", file="hero"))
    assert e.value.code == 2
    assert "Install-Stack.ps1 -Plan -Groups training" in capsys.readouterr().err


def test_embedder_crash_exits_1_and_keeps_the_earlier_gates_work(cfg, monkeypatch):
    build(cfg, "hero", raws=["a.png"], cands=[("copy.png", "zoom"), ("x.png", "zoom")])
    ds = ds_dir(cfg, "hero")
    shutil.copy(ds / "raw" / "a.png", ds / "exp" / "copy.png")

    def crash(cfg_, paths):
        raise gate.EmbedError("the embedder failed (exit 1): boom")
    monkeypatch.setattr(gate, "run_embedder", crash)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(ns(action="gate", file="hero"))
    assert e.value.code not in (0, 2) and "boom" in str(e.value.code)
    got = by_file(cfg, "hero")
    assert got["exp/copy.png"]["status"] == "rejected"  # dedupe ran and was saved before the crash
    assert got["exp/x.png"]["status"] == "candidate"


def fake_ready(monkeypatch):
    monkeypatch.setattr(gate.trainer, "quick_check", lambda cfg_: [])


def test_run_embedder_timeout_and_nonzero_exit_are_embed_errors(cfg, monkeypatch, tmp_path):
    fake_ready(monkeypatch)
    img = tmp_path / "i.png"
    png(img)

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("embed", 1)
    monkeypatch.setattr(gate.subprocess, "run", timeout)
    with pytest.raises(gate.EmbedError, match="did not run"):
        gate.run_embedder(cfg, [img])
    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 3, "", "bad weights"))
    with pytest.raises(gate.EmbedError, match="exit 3"):
        gate.run_embedder(cfg, [img])


def test_run_embedder_launches_like_the_trainer_probes(cfg, monkeypatch, tmp_path):
    """F6: the child's output is read as UTF-8 with bad bytes replaced (never the console code page), no
    __pycache__ is written, and the child itself writes UTF-8 (-I ignores PYTHONIOENCODING, so -X utf8 says it)."""
    fake_ready(monkeypatch)
    img = tmp_path / "i.png"
    png(img)
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = list(cmd), kw
        np.save(cmd[cmd.index("--out") + 1], np.ones((1, 4), np.float32))
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(gate.subprocess, "run", run)
    assert gate.run_embedder(cfg, [img]).shape == (1, 4)
    cmd, kw = seen["cmd"], seen["kw"]
    assert cmd[1:cmd.index(str(gate.EMBED_SCRIPT))] == ["-B", "-I", "-X", "utf8"]
    assert kw["encoding"] == "utf-8" and kw["errors"] == "replace" and not kw.get("text")
    env = kw["env"]
    assert env["PYTHONIOENCODING"] == "utf-8" and env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["CUDA_VISIBLE_DEVICES"] == ""  # still CPU only


def test_run_embedder_trainer_not_ready_is_not_set_up(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(gate.trainer, "quick_check", lambda cfg_: ["trainer environment Python missing: x"])
    img = tmp_path / "i.png"
    png(img)
    with pytest.raises(gate.NotSetUp, match="Install-Stack.ps1 -Plan -Groups training"):
        gate.run_embedder(cfg, [img])


def test_lower_floor_rerun_never_keeps_both_copies_of_a_near_duplicate_pair(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("A.png", "zoom"), ("B.png", "zoom")])
    ds = ds_dir(cfg, "hero")
    shutil.copy(ds / "exp" / "A.png", ds / "exp" / "B.png")  # B is a copy of A
    vecs = {"a.png": A, "A.png": unit(0.3, 1, 0), "B.png": unit(0.3, 1, 0)}  # own about 0.29
    gate.run(cfg, "hero", embed=fixed(vecs))  # floor 0.45: B dedupe-rejected, A identity-rejected
    got = by_file(cfg, "hero")
    assert got["exp/B.png"]["gate"] == "dedupe" and got["exp/A.png"]["gate"] == "identity"
    gate.run(cfg, "hero", embed=fixed(vecs), floor=0.2)
    got = by_file(cfg, "hero")
    kept = [f for f in ("exp/A.png", "exp/B.png") if got[f]["status"] == "kept"]
    assert kept == ["exp/A.png"] and got["exp/B.png"]["status"] == "rejected"


def test_identity_with_nothing_to_judge_does_not_need_the_trainer(cfg):
    build(cfg, "hero", raws=["a.png"])  # DINOv3 ready, no trainer env, no candidates
    comfy.cmd_lora(ns(action="gate", file="hero"))  # must not exit 2
    r = gate.identity(cfg, "hero", embed=lambda *a: 1 / 0)
    assert r["kept"] == r["rejected"] == 0 and not r["skipped"]


def test_mark_keep_with_view_sets_clean_view_tags_and_reject_refuses_it(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    gate.mark(cfg, "hero", "exp/x.png", "keep", view=" from side ,profile, ")
    i = by_file(cfg, "hero")["exp/x.png"]
    assert (i["status"], i["view"]) == ("kept", "from side, profile")
    with pytest.raises(dataset.DatasetError, match="--view"):
        gate.mark(cfg, "hero", "exp/x.png", "reject", view="from side")
    assert by_file(cfg, "hero")["exp/x.png"]["status"] == "kept"
    gate.mark(cfg, "hero", "exp/x.png", "keep")  # no --view: the view stays as it was
    assert by_file(cfg, "hero")["exp/x.png"]["view"] == "from side, profile"


def test_cli_mark_takes_view(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    comfy.cmd_lora(ns(action="mark", file="hero", rest=["exp/x.png", "keep"], view="from above"))
    assert by_file(cfg, "hero")["exp/x.png"]["view"] == "from above"


def test_view_on_a_non_pose_image_is_allowed_with_a_note(cfg, capsys):
    build(cfg, "hero", raws=["a.png"], cands=[("x.png", "zoom")])
    comfy.cmd_lora(ns(action="mark", file="hero", rest=["exp/x.png", "keep"], view="from above"))
    assert by_file(cfg, "hero")["exp/x.png"]["view"] == "from above"
    assert "mainly for pose and heading images" in capsys.readouterr().err


# ------------------------------------------------------------ design (colour signature, reported only)
def figure(path, body, cape, belt, light=(1.0, 1.0, 1.0), size=(128, 192), mode="RGB", backdrop=(200, 200, 200)):
    """A synthetic standing figure on a studio backdrop: a head, a body, a cape and a belt. `light` multiplies each
    channel (a darker light, or a warm or cool tint); the colours are the palette. mode "RGBA" makes the backdrop
    transparent (its RGB is still `backdrop`); "L" saves it greyscale."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, backdrop)
    d = ImageDraw.Draw(im)
    d.rectangle([70, 50, 92, 160], fill=cape)
    d.ellipse([50, 20, 78, 48], fill=body)
    d.rectangle([44, 50, 84, 170], fill=body)
    d.rectangle([44, 100, 84, 110], fill=belt)
    a = np.asarray(im, np.float64) * np.asarray(light, np.float64)
    out = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    if mode == "RGBA":
        mask = Image.new("L", size, 0)
        m = ImageDraw.Draw(mask)
        m.rectangle([70, 50, 92, 160], fill=255)
        m.ellipse([50, 20, 78, 48], fill=255)
        m.rectangle([44, 50, 84, 170], fill=255)
        out.putalpha(mask)
    elif mode == "L":
        out = out.convert("L")
    out.save(path)


SILVER, BLUE, BROWN = (172, 176, 186), (80, 104, 140), (110, 72, 40)  # a near-neutral knight with a blue cape
RED, GOLD, GREEN = (186, 52, 44), (214, 172, 40), (40, 120, 60)
WARM, COOL = (1.0, 0.9, 0.8), (0.8, 0.9, 1.0)


def design_set(cfg):
    build(cfg, "hero", raws=["a.png"], cands=[("palette.png", "pose"), ("light.png", "lighting")])
    ds = ds_dir(cfg, "hero")
    figure(ds / "raw" / "a.png", SILVER, BLUE, BROWN)
    figure(ds / "exp" / "palette.png", RED, GOLD, GREEN)                       # same shape, other palette
    figure(ds / "exp" / "light.png", SILVER, BLUE, BROWN, light=(0.7,) * 3)     # the same figure, darker


def sig_distance(tmp_path, a, b):
    figure(tmp_path / "a.png", *a[:3], **a[3])
    figure(tmp_path / "b.png", *b[:3], **b[3])
    return gate.design_distance(gate.colour_signature(tmp_path / "a.png"), gate.colour_signature(tmp_path / "b.png"))


@pytest.mark.parametrize("light", [WARM, COOL, (0.2, 0.2, 0.2), (0.5, 0.45, 0.4)], ids=["warm", "cool", "dark", "dim-warm"])
def test_a_tinted_or_darker_light_on_a_near_neutral_figure_stays_under_the_limit(tmp_path, light):
    d = sig_distance(tmp_path, (SILVER, BLUE, BROWN, {}), (SILVER, BLUE, BROWN, {"light": light}))
    assert d <= gate.DESIGN_LIMIT / 2


def test_a_saturated_palette_change_is_over_the_limit_even_under_a_tint(tmp_path):
    assert sig_distance(tmp_path, (SILVER, BLUE, BROWN, {}), (RED, GOLD, GREEN, {})) > gate.DESIGN_LIMIT
    assert sig_distance(tmp_path, (SILVER, BLUE, BROWN, {}), (RED, GOLD, GREEN, {"light": WARM})) > gate.DESIGN_LIMIT


def test_design_flags_a_different_palette_and_passes_a_light_change(cfg):
    design_set(cfg)
    r = gate.design(cfg, "hero")
    got = by_file(cfg, "hero")
    assert got["exp/palette.png"]["design"] > gate.DESIGN_LIMIT
    assert got["exp/light.png"]["design"] <= gate.DESIGN_LIMIT
    assert r == {"scored": 2, "flagged": 1}
    assert "design" not in got["raw/a.png"]  # a pick is the reference, never scored
    for f in ("exp/palette.png", "exp/light.png"):  # reported only: the score never decides
        assert got[f]["status"] == "candidate" and not got[f].get("by")


def test_gate_run_reports_design_but_keeps_by_identity(cfg, capsys):
    design_set(cfg)
    vecs = {"a.png": A, "palette.png": unit(1, 0.1, 0), "light.png": unit(1, 0.05, 0)}
    gate.run(cfg, "hero", embed=fixed(vecs))
    got = by_file(cfg, "hero")
    assert got["exp/palette.png"]["status"] == "kept" and got["exp/palette.png"]["design"] > gate.DESIGN_LIMIT
    assert "design" not in got["exp/palette.png"]["reason"]
    assert got["exp/light.png"]["status"] == "kept"
    out = capsys.readouterr().out
    assert "design (reported, not gating): 1 of 2" in out


def test_design_without_a_kept_pick_scores_nothing_and_clears_old_scores(cfg):
    design_set(cfg)
    gate.design(cfg, "hero")
    assert all("design" in i for i in dataset.load_items(cfg, "hero") if i["origin"] != "pick")
    items = dataset.load_items(cfg, "hero")
    items[0]["status"] = "rejected"  # the only pick is no longer kept: nothing to compare with
    dataset.save_items(cfg, "hero", items)
    assert gate.design(cfg, "hero") == {"scored": 0, "flagged": 0}
    assert not any("design" in i for i in dataset.load_items(cfg, "hero"))  # every stale score, not just the first


def test_sheet_shows_design_scores_and_groups_the_flagged_before_the_origins(cfg, tmp_path):
    design_set(cfg)
    gate.design(cfg, "hero")
    out = tmp_path / "s.html"
    gate.sheet(cfg, "hero", out)
    page = out.read_text(encoding="utf-8")
    heading, lighting = page.index("Design may differ"), page.index("lighting images")
    assert heading < page.index("exp/palette.png") < lighting < page.index("exp/light.png")
    assert "pose images" not in page  # the only pose image sits in the design group
    flagged = by_file(cfg, "hero")["exp/palette.png"]["design"]
    assert f"design {flagged:.2f}" in page


def test_colour_signature_is_normalised_with_a_neutral_bin(tmp_path):
    figure(tmp_path / "f.png", SILVER, BLUE, BROWN)
    h = gate.colour_signature(tmp_path / "f.png")
    assert h.shape == (gate.HUE_BINS * gate.SAT_BINS + 1,) and h.sum() == pytest.approx(1.0)
    assert gate.design_distance(h, h) == 0.0


def test_a_greyscale_picture_is_all_neutral_and_far_from_a_coloured_one(tmp_path):
    figure(tmp_path / "grey.png", RED, GOLD, GREEN, mode="L")
    figure(tmp_path / "colour.png", RED, GOLD, GREEN)
    g = gate.colour_signature(tmp_path / "grey.png")
    assert g[-1] == pytest.approx(1.0)
    assert gate.design_distance(g, gate.colour_signature(tmp_path / "colour.png")) > gate.DESIGN_LIMIT


def test_transparent_pixels_do_not_count(tmp_path):
    figure(tmp_path / "a.png", SILVER, BLUE, BROWN, mode="RGBA", backdrop=(255, 0, 0))   # hidden red backdrop
    figure(tmp_path / "b.png", SILVER, BLUE, BROWN, mode="RGBA", backdrop=(0, 200, 0))   # hidden green backdrop
    a, b = gate.colour_signature(tmp_path / "a.png"), gate.colour_signature(tmp_path / "b.png")
    assert gate.design_distance(a, b) == pytest.approx(0.0, abs=1e-9)
