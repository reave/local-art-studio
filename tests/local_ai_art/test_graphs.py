import argparse
import json
from pathlib import Path

import pytest

import comfy
from lart_art import graphs
from lart_art.graphs import build_image, node_ids

ROOT = Path(__file__).resolve().parents[2]
CAT = json.loads((ROOT / "skills" / "local-ai-art" / "assets" / "models.json").read_text(encoding="utf-8"))


def build(model="sdxl_base", **kw):
    return build_image(model, "a castle", "blurry", (1024, 1024), 7, catalogue=CAT, **kw)


def sampling(model):
    return next(m for m in CAT["models"] if m["id"] == model)["sampling"]


def test_txt2img_sdxl_nodes():
    g = build()
    for cls in ("CheckpointLoaderSimple", "EmptyLatentImage", "KSampler", "VAEDecode", "SaveImage"):
        assert node_ids(g, cls), cls
    assert len(node_ids(g, "CLIPTextEncode")) == 2
    assert g["1"]["inputs"]["ckpt_name"] == "sd_xl_base_1.0.safetensors"
    ks = g[node_ids(g, "KSampler")[0]]["inputs"]
    s = sampling("sdxl_base")
    assert (ks["steps"], ks["cfg"], ks["sampler_name"], ks["scheduler"]) == (30, 6.0, "dpmpp_2m", "karras")
    assert (ks["steps"], ks["cfg"]) == (s["steps"], s["cfg"])
    assert ks["denoise"] == 1.0 and ks["seed"] == 7
    assert g["20"]["inputs"]["width"] == 1024


def test_noobai_sampling_from_catalogue():
    ks = build("noobai")["6"]["inputs"]
    assert (ks["steps"], ks["cfg"], ks["sampler_name"], ks["scheduler"]) == (28, 5.5, "euler_ancestral", "normal")
    assert build("noobai", steps=10, cfg=3.0)["6"]["inputs"]["steps"] == 10


def test_controls_chain():
    g = build(controls=[
        {"model": "cn_depth", "image": "claude/a.png", "strength": 0.7, "end": 0.5},
        {"model": "cn_canny", "image": "claude/b.png", "strength": 0.3, "end": 0.9}])
    loaders, applies = node_ids(g, "ControlNetLoader"), node_ids(g, "ControlNetApplyAdvanced")
    assert len(loaders) == 2 and len(applies) == 2
    a0, a1 = g[applies[0]]["inputs"], g[applies[1]]["inputs"]
    assert a0["positive"] == ["2", 0] and a0["negative"] == ["3", 0]
    assert a1["positive"] == [applies[0], 0] and a1["negative"] == [applies[0], 1]
    assert (a0["strength"], a0["end_percent"]) == (0.7, 0.5)
    assert (a1["strength"], a1["end_percent"]) == (0.3, 0.9)
    assert g[loaders[0]]["inputs"]["control_net_name"] == "xinsir-controlnet-depth-sdxl-1.0.safetensors"
    ks = g["6"]["inputs"]
    assert ks["positive"] == [applies[1], 0] and ks["negative"] == [applies[1], 1]
    assert not node_ids(g, "SetUnionControlNetType")


def test_union_type_inserted():
    g = build(controls=[{"model": "cn_union", "image": "x.png", "type": "openpose"}])
    (u,) = node_ids(g, "SetUnionControlNetType")
    (loader,) = node_ids(g, "ControlNetLoader")
    (apply_,) = node_ids(g, "ControlNetApplyAdvanced")
    assert g[u]["inputs"] == {"control_net": [loader, 0], "type": "openpose"}
    assert g[apply_]["inputs"]["control_net"] == [u, 0]
    g = build(controls=[{"model": "cn_union", "image": "x.png", "type": "canny"}])
    assert g[node_ids(g, "SetUnionControlNetType")[0]]["inputs"]["type"] == "canny/lineart/anime_lineart/mlsd"
    g = build(controls=[{"model": "cn_union", "image": "x.png"}])
    assert g[node_ids(g, "SetUnionControlNetType")[0]]["inputs"]["type"] == "auto"


def test_bad_union_type_and_type_on_plain_control():
    with pytest.raises(ValueError, match="union"):
        build(controls=[{"model": "cn_union", "image": "x.png", "type": "bogus"}])
    with pytest.raises(ValueError, match="union"):
        build(controls=[{"model": "cn_depth", "image": "x.png", "type": "depth"}])


def test_img2img_single_init():
    g = build(init="claude/i.png", denoise=0.5)
    assert not node_ids(g, "EmptyLatentImage") and not node_ids(g, "ImageBlend")
    assert g["6"]["inputs"]["denoise"] == 0.5
    assert g["41"]["inputs"]["width"] == 1024


def test_img2img_blend_two_inits():
    g = build(init="claude/a.png", init2="claude/b.png", blend=0.3, denoise=0.6)
    (b,) = node_ids(g, "ImageBlend")
    assert g[b]["inputs"]["blend_factor"] == 0.3
    assert len(node_ids(g, "LoadImage")) == 2
    assert g["45"]["inputs"]["pixels"] == [b, 0]


def test_init2_needs_init():
    with pytest.raises(ValueError, match="init"):
        build(init2="claude/b.png")


def test_mask_uses_set_latent_noise_mask():
    g = build(init="claude/i.png", mask="claude/m.png", denoise=0.8)
    (sm,) = node_ids(g, "SetLatentNoiseMask")
    (im,) = node_ids(g, "ImageToMask")
    assert g[im]["inputs"]["channel"] == "red"
    assert g[sm]["inputs"]["mask"] == [im, 0] and g[sm]["inputs"]["samples"] == ["45", 0]
    assert g["6"]["inputs"]["latent_image"] == [sm, 0]


def test_mask_is_carried_into_the_hires_pass():
    """A masked job with --hires (batch's default 1.5) must not repaint the unmasked area in the second pass: the
    hi-res latent goes through SetLatentNoiseMask too, with the canvas mask scaled by the same factor."""
    g = build(init="claude/i.png", mask="claude/m.png", denoise=0.8, hires=1.5)
    first, second = node_ids(g, "KSampler")
    lat = g[second]["inputs"]["latent_image"]
    assert g[lat[0]]["class_type"] == "SetLatentNoiseMask"
    sm = g[lat[0]]["inputs"]
    assert sm["samples"] == ["31", 0]  # the upscaled base pass, encoded
    to_mask = g[sm["mask"][0]]
    assert to_mask["class_type"] == "ImageToMask" and to_mask["inputs"]["channel"] == "red"
    scaled = g[to_mask["inputs"]["image"][0]]
    assert scaled["class_type"] == "ImageScaleBy" and scaled["inputs"]["scale_by"] == 1.5
    assert scaled["inputs"]["image"] == ["47", 0]  # the mask already scaled to the base canvas
    assert g["30"]["inputs"]["scale_by"] == scaled["inputs"]["scale_by"]  # same factor as the image upscale
    assert g[first]["inputs"]["latent_image"][0] != lat[0]  # the base pass keeps its own canvas-size mask
    # without a mask the hi-res pass is unchanged
    g = build(init="claude/i.png", denoise=0.8, hires=1.5)
    assert g[node_ids(g, "KSampler")[1]]["inputs"]["latent_image"] == ["31", 0]
    assert not node_ids(g, "SetLatentNoiseMask")


def test_mask_needs_init():
    with pytest.raises(ValueError, match="source image"):
        build(mask="claude/m.png")


def test_hires_second_pass():
    g = build(hires=1.5)
    kss = node_ids(g, "KSampler")
    assert len(kss) == 2
    assert g[kss[1]]["inputs"]["denoise"] == 0.4
    scale = g[node_ids(g, "ImageScaleBy")[0]]["inputs"]
    assert scale["scale_by"] == 1.5 and scale["upscale_method"] == "lanczos"
    assert g["8"]["inputs"]["images"] == [node_ids(g, "VAEDecode")[1], 0]
    assert build(hires=1.5, hires_denoise=0.25)["32"]["inputs"]["denoise"] == 0.25
    assert len(node_ids(build(hires=0.0), "KSampler")) == 1


def test_unknown_model_raises():
    with pytest.raises(ValueError, match="unknown checkpoint 'nope'"):
        build("nope")


def test_non_checkpoint_model_rejected():
    with pytest.raises(ValueError, match="not a checkpoint"):
        build("cn_depth")


def test_control_model_must_be_controlnet_kind():
    with pytest.raises(ValueError, match="not a controlnet"):
        build(controls=[{"model": "sdxl_base", "image": "x.png"}])
    with pytest.raises(ValueError, match="unknown controlnet"):
        build(controls=[{"model": "nope", "image": "x.png"}])


# ------------------------------------------------------------ CLI
@pytest.fixture
def cli(monkeypatch):
    """comfy with no profile and no ComfyUI: noobai licence accepted, everything touching ComfyUI patched."""
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {"noobai": "test"}})
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    submitted, staged = [], []
    monkeypatch.setattr(comfy, "submit", lambda wf, out, label: submitted.append(wf) or [])
    monkeypatch.setattr(comfy, "stage_input", lambda p: staged.append(p) or f"claude/staged_{Path(p).name}")
    return submitted, staged


def ns(**kw):
    d = dict(prompt="1girl", raw=False, negative=None, size="832x1216", count=1, seed=5, steps=None, cfg=None,
             out="out", name="", model="noobai", control=None, mask=None, hires=0.0, hires_denoise=0.4,
             image=None, denoise=0.5, init2=None, blend=0.5)
    d.update(kw)
    return argparse.Namespace(**d)


def test_default_noobai_path_unchanged(cli):
    submitted, _ = cli
    comfy.cmd_txt2img(ns())
    old = comfy.load_wf("anime_txt2img_noobai.json")
    old["2"]["inputs"]["text"] = f"{comfy.NOOB_QUALITY}, 1girl"
    old["3"]["inputs"]["text"] = comfy.NOOB_NEGATIVE
    old["4"]["inputs"].update(width=832, height=1216)
    old["5"]["inputs"].update(seed=5, steps=28, cfg=5.5)
    old["7"]["inputs"]["filename_prefix"] = "claude/txt2img"
    assert submitted[0] == old


def test_default_noobai_img2img_unchanged(cli, tmp_path):
    submitted, _ = cli
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    comfy.cmd_img2img(ns(image=str(img)))
    old = comfy.load_wf("anime_img2img_noobai.json")
    old["2"]["inputs"]["text"] = f"{comfy.NOOB_QUALITY}, 1girl"
    old["3"]["inputs"]["text"] = comfy.NOOB_NEGATIVE + ", 3d, realistic"
    old["4"]["inputs"]["image"] = "claude/staged_a.png"
    old["6"]["inputs"].update(seed=5, denoise=0.5, steps=28, cfg=5.5)
    old["8"]["inputs"]["filename_prefix"] = "claude/img2img"
    assert submitted[0] == old


def test_new_flag_uses_builder(cli, tmp_path):
    submitted, staged = cli
    g = tmp_path / "g.png"
    g.write_bytes(b"x")
    comfy.cmd_txt2img(ns(model="sdxl_base", size="1024x1024", control=[f"cn_depth={g}:0.8:0.5"]))
    wf = submitted[0]
    assert wf["1"]["inputs"]["ckpt_name"] == "sd_xl_base_1.0.safetensors"
    assert wf["2"]["inputs"]["text"] == "1girl"  # no NoobAI quality tags for other models
    (a,) = node_ids(wf, "ControlNetApplyAdvanced")
    assert wf[a]["inputs"]["strength"] == 0.8 and wf[a]["inputs"]["end_percent"] == 0.5
    assert staged == [str(g)]
    assert wf["6"]["inputs"]["steps"] == 30


def test_noobai_with_hires_keeps_noob_tags(cli):
    submitted, _ = cli
    comfy.cmd_txt2img(ns(hires=1.5))
    wf = submitted[0]
    assert wf["2"]["inputs"]["text"].startswith(comfy.NOOB_QUALITY)
    assert wf["6"]["inputs"]["steps"] == 28 and len(node_ids(wf, "KSampler")) == 2


def test_img2img_builder_blend(cli, tmp_path, monkeypatch):
    submitted, staged = cli
    monkeypatch.setattr(comfy, "image_size", lambda p: (900, 1500))  # Pillow is not in the test venv
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    comfy.cmd_img2img(ns(image=str(a), init2=str(b), blend=0.25))
    wf = submitted[0]
    assert wf[node_ids(wf, "ImageBlend")[0]]["inputs"]["blend_factor"] == 0.25
    assert wf["41"]["inputs"]["width"] == 896 and wf["41"]["inputs"]["height"] == 1504
    assert staged == [str(a), str(b)]


def test_txt2img_mask_is_a_clear_error(cli, tmp_path):
    submitted, _ = cli
    with pytest.raises(SystemExit, match="img2img"):
        comfy.cmd_txt2img(ns(mask=str(tmp_path / "m.png")))
    assert not submitted


def test_control_licence_checked_before_submit(cli, monkeypatch, tmp_path):
    submitted, staged = cli
    cat = json.loads(json.dumps(CAT))
    next(m for m in cat["models"] if m["id"] == "cn_depth")["commercial_output"] = "restricted"
    monkeypatch.setattr(comfy, "load_manifest", lambda: cat)
    g = tmp_path / "g.png"
    g.write_bytes(b"x")
    with pytest.raises(SystemExit) as e:
        comfy.cmd_txt2img(ns(model="sdxl_base", control=[f"cn_depth={g}"]))
    assert e.value.code == 5
    assert not submitted and not staged


def test_checkpoint_licence_checked_before_submit(cli):
    submitted, staged = cli
    comfy.CONFIG["licenses_accepted"] = {}
    with pytest.raises(SystemExit) as e:
        comfy.cmd_txt2img(ns(hires=1.5))
    assert e.value.code == 5 and not submitted and not staged


def test_unknown_model_exits_cleanly(cli):
    with pytest.raises(SystemExit, match="unknown checkpoint"):
        comfy.cmd_txt2img(ns(model="nope"))


@pytest.mark.parametrize("spec,want", [
    ("cn_depth=a.png", ("cn_depth", "a.png", None, None, None)),
    ("cn_depth=a.png:0.8", ("cn_depth", "a.png", 0.8, None, None)),
    ("cn_depth=a.png:0.8:0.5", ("cn_depth", "a.png", 0.8, 0.5, None)),
    ("cn_union=a.png:0.8:0.5:openpose", ("cn_union", "a.png", 0.8, 0.5, "openpose")),
    ("cn_union=C:\\art dir\\a.png:0.7", ("cn_union", "C:\\art dir\\a.png", 0.7, None, None)),
    ("cn_union=C:\\art\\a.png", ("cn_union", "C:\\art\\a.png", None, None, None)),
    ("cn_union=C:/a.png:0.7:0.6:canny", ("cn_union", "C:/a.png", 0.7, 0.6, "canny")),
])
def test_parse_control(spec, want):
    c = comfy.parse_control(spec)
    assert (c["model"], c["image"], c.get("strength"), c.get("end"), c.get("type")) == want


@pytest.mark.parametrize("bad", ["cn_depth", "=a.png", "cn_depth="])
def test_parse_control_rejects_missing_parts(bad):
    with pytest.raises(SystemExit):
        comfy.parse_control(bad)


def test_image_size_follows_exif_orientation(tmp_path):
    """ComfyUI's LoadImage turns a photo upright by its EXIF orientation, so the canvas size must too."""
    from PIL import Image
    exif = Image.Exif()
    exif[0x0112] = 6  # stored landscape, shown rotated 90 degrees: portrait
    p = tmp_path / "photo.jpg"
    Image.new("RGB", (40, 20), (10, 20, 30)).save(p, exif=exif)
    assert comfy.image_size(str(p)) == (20, 40)
    Image.new("RGB", (40, 20)).save(tmp_path / "plain.png")
    assert comfy.image_size(str(tmp_path / "plain.png")) == (40, 20)

# ------------------------------------------------------------ LoRAs
LORAS = [{"name": "hero", "strength": 0.7}, {"name": "painty", "strength": 0.4}]


def test_loras_chain_one_loader_each_in_order():
    g = build(loras=LORAS)
    first, second = node_ids(g, "LoraLoader")
    a, b = g[first]["inputs"], g[second]["inputs"]
    assert (a["lora_name"], a["strength_model"], a["strength_clip"]) == ("hero\\hero.safetensors", 0.7, 0.7)
    assert (b["lora_name"], b["strength_model"], b["strength_clip"]) == ("painty\\painty.safetensors", 0.4, 0.4)
    assert a["model"] == ["1", 0] and a["clip"] == ["1", 1]
    assert b["model"] == [first, 0] and b["clip"] == [first, 1]
    assert set(a) == {"model", "clip", "lora_name", "strength_model", "strength_clip"}  # ComfyUI's LoraLoader inputs


def test_loras_feed_every_model_and_clip_consumer():
    g = build(loras=LORAS, hires=1.5, init="i.png", mask="m.png",
              controls=[{"model": "cn_depth", "image": "c.png"}])
    last = node_ids(g, "LoraLoader")[-1]
    kss = node_ids(g, "KSampler")
    assert len(kss) == 2 and len(node_ids(g, "CLIPTextEncode")) == 2
    assert all(g[k]["inputs"]["model"] == [last, 0] for k in kss)
    assert all(g[k]["inputs"]["clip"] == [last, 1] for k in node_ids(g, "CLIPTextEncode"))
    # nothing but the first loader still reads the checkpoint's MODEL or CLIP
    readers = [k for k, n in g.items() if ["1", 0] in n["inputs"].values() or ["1", 1] in n["inputs"].values()]
    assert readers == [node_ids(g, "LoraLoader")[0]]
    assert all(n["inputs"]["vae"] == ["1", 2] for n in g.values() if "vae" in n["inputs"])


def test_lora_nodes_take_ids_above_the_current_maximum():
    plain = build(hires=1.5, init="i.png", mask="m.png", controls=[{"model": "cn_depth", "image": "c.png"}])
    g = build(loras=LORAS, hires=1.5, init="i.png", mask="m.png", controls=[{"model": "cn_depth", "image": "c.png"}])
    top = max(int(k) for k in plain)
    assert node_ids(g, "LoraLoader") == [str(top + 1), str(top + 2)]
    assert all(k in g and g[k]["class_type"] == n["class_type"] for k, n in plain.items())


def test_no_loras_is_identical_to_today():
    kw = dict(hires=1.5, init="i.png", mask="m.png", controls=[{"model": "cn_depth", "image": "c.png"}])
    # graph_before_loras.json was generated from the code at commit 8312983 (before LoRAs) for exactly this call
    frozen = (Path(__file__).parent / "graph_before_loras.json").read_text(encoding="utf-8")
    assert json.dumps(build(**kw), indent=1) + "\n" == frozen
    assert json.dumps(build(loras=[], **kw), indent=1) + "\n" == frozen
    assert json.dumps(build(), sort_keys=False) == json.dumps(build(loras=()), sort_keys=False)
    assert not node_ids(build(), "LoraLoader")


def test_lora_strength_defaults_when_missing():
    g = build(loras=[{"name": "hero"}])
    assert g[node_ids(g, "LoraLoader")[0]]["inputs"]["strength_model"] == graphs.DEFAULT_LORA_STRENGTH == 0.85
