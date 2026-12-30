"""The opt-in engines: Z-Image Turbo in the image commands, and `edit` with FLUX.2 klein."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import batch, graphs, provenance

CAT = json.loads((Path(comfy.SKILL_DIR) / "assets" / "models.json").read_text(encoding="utf-8-sig"))


def zimage(**kw):
    return graphs.build_image("zimage_turbo", "a tavern", "", (1024, 768), 7, catalogue=CAT, **kw)


def links_resolve(g):
    return all(v[0] in g for n in g.values() for v in n["inputs"].values() if isinstance(v, list) and len(v) == 2
               and isinstance(v[0], str))


def test_zimage_graph_matches_the_official_template():
    g = zimage()
    assert {n["class_type"] for n in g.values()} == {
        "UNETLoader", "CLIPLoader", "VAELoader", "CLIPTextEncode", "ConditioningZeroOut", "ModelSamplingAuraFlow",
        "EmptySD3LatentImage", "KSampler", "VAEDecode", "SaveImage"}
    ks = g["6"]["inputs"]
    assert (ks["steps"], ks["cfg"], ks["sampler_name"], ks["scheduler"]) == (8, 1.0, "res_multistep", "simple")
    assert g["50"]["inputs"]["type"] == "lumina2" and g["52"]["inputs"] == {"model": ["1", 0], "shift": 3.0}
    assert ks["model"] == ["52", 0] and g["7"]["inputs"]["vae"] == ["51", 0] and links_resolve(g)


def test_zimage_controls_patch_the_model_in_a_chain():
    g = zimage(controls=[{"model": "cn_zimage", "image": "a.png", "strength": 0.7},
                         {"model": "cn_zimage", "image": "b.png", "type": "depth"}])
    assert g["130"]["inputs"]["model"] == ["1", 0] and g["131"]["inputs"]["model"] == ["130", 0]
    assert g["52"]["inputs"]["model"] == ["131", 0]
    assert [g[k]["inputs"]["strength"] for k in ("130", "131")] == [0.7, 0.8] and links_resolve(g)


def test_zimage_img2img_mask_and_hires_use_its_own_vae_and_model():
    g = zimage(init="i.png", mask="m.png", denoise=0.5, hires=1.5)
    assert all(n["inputs"]["vae"] == ["51", 0] for n in g.values() if "vae" in n["inputs"])
    assert all(g[k]["inputs"]["model"] == ["52", 0] for k in ("6", "32")) and links_resolve(g)


@pytest.mark.parametrize("model, control, say", [
    ("zimage_turbo", {"model": "cn_depth"}, "use: cn_zimage"),
    ("sdxl_base", {"model": "cn_zimage"}, "cn_union"),
    ("zimage_turbo", {"model": "cn_zimage", "type": "tile"}, "no 'tile' type"),
])
def test_a_control_of_another_family_or_type_is_refused(model, control, say):
    with pytest.raises(ValueError, match=say):
        graphs.check_controls(CAT, model, [control])
    with pytest.raises(ValueError, match="job 'x'.*" + say):
        batch.check_licenses([{"id": "x", "model": model, "controls": [control]}], CAT, lambda m: None)


def test_zimage_takes_no_loras():
    with pytest.raises(ValueError, match="SDXL only"):
        zimage(loras=[{"name": "hero"}])


# ------------------------------------------------------------ commands
@pytest.fixture
def cli(monkeypatch, tmp_path):
    models = tmp_path / "models"
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {}})
    monkeypatch.setattr(comfy, "MODELS", str(models))
    monkeypatch.setattr(comfy, "init", lambda: None)
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    monkeypatch.setattr(comfy, "stage_input", lambda p: f"claude/{Path(p).name}")
    sent = []
    monkeypatch.setattr(comfy, "submit", lambda wf, out, name: sent.append(wf))

    def install(*groups):
        for m in CAT["models"]:
            if m["group"] in groups:
                p = models / m["dest"]
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"x")
    return sent, install


def picture(path, size, *names):
    Image.fromarray(np.zeros((size[1], size[0], 3), np.uint8)).save(path, **provenance.save_args(names, str(path)))
    return str(path)


def test_zimage_not_installed_exits_2_and_a_negative_is_called_out(cli, capsys):
    sent, install = cli
    args = ["txt2img", "--model", "zimage_turbo", "--prompt", "a sign", "--negative", "blur", "--commercial"]
    with pytest.raises(SystemExit) as e:
        comfy.main(args)
    assert e.value.code == 2 and "zimage group" in capsys.readouterr().err and not sent
    install("zimage")
    comfy.main(args)
    assert len(sent) == 1 and "ignores --negative" in capsys.readouterr().err


def test_edit_builds_the_official_graph_at_one_megapixel(cli, tmp_path):
    sent, install = cli
    install("edit")
    a, b = picture(tmp_path / "a.png", (3000, 2000)), picture(tmp_path / "b.png", (100, 100))
    comfy.main(["edit", "--image", a, "--image", b, "--prompt", "make it night", "--seed", "3", "--count", "2"])
    g = sent[0]
    assert len(sent) == 2 and [w["23"]["inputs"]["noise_seed"] for w in sent] == [3, 4]
    w, h = g["20"]["inputs"]["width"], g["20"]["inputs"]["height"]
    assert (w, h) == (1248, 832) and g["21"]["inputs"] == {"steps": 4, "width": w, "height": h}
    assert g["2"]["inputs"]["type"] == "flux2" and g["24"]["inputs"]["cfg"] == 1.0
    assert g["24"]["inputs"]["positive"] == ["131", 0] and g["131"]["inputs"]["conditioning"] == ["130", 0]
    assert g["24"]["inputs"]["negative"] == ["141", 0] and links_resolve(g)


def test_a_commercial_edit_refuses_a_restricted_picture(cli, tmp_path, capsys):
    sent, install = cli
    install("edit")
    img = picture(tmp_path / "a.png", (64, 64), "sd_xl_base_1.0.safetensors", "NoobAI-XL-v1.1.safetensors")
    with pytest.raises(SystemExit) as e:
        comfy.main(["edit", "--image", img, "--prompt", "make it night", "--commercial"])
    assert e.value.code == 5 and "noobai" in capsys.readouterr().err and not sent
    comfy.main(["edit", "--image", img, "--prompt", "make it night"])
    assert len(sent) == 1


@pytest.mark.parametrize("extra, say", [(["--size", "big"], "WIDTHxHEIGHT"), (["--image", "x"] * 4, "at most 4"),
                                        (["--model", "sdxl_base"], "not a image_edit")])
def test_bad_edit_arguments_stop_before_any_work(cli, tmp_path, extra, say):
    img = picture(tmp_path / "a.png", (64, 64))
    with pytest.raises(SystemExit) as e:
        comfy.main(["edit", "--image", img, "--prompt", "x", *extra])
    assert say in str(e.value.code) and not cli[0]


# ------------------------------------------------------------ upscale-video and animate --large
def test_upscale_video_graph_keeps_sound_and_rate_and_fades_between_chunks():
    g = graphs.build_upscale_video("claude/a.mp4", short=1080, seed=5, catalogue=CAT)
    assert g["6"]["inputs"]["unet_name"] == "seedvr2_7b_fp8_e4m3fn.safetensors"
    assert g["5"]["inputs"]["vae_name"] == "seedvr2_ema_vae_fp16.safetensors"
    assert g["3"]["inputs"]["resize_type.shorter_size"] == 1080
    assert g["14"]["inputs"]["audio"] == ["2", 1] and g["14"]["inputs"]["fps"] == ["2", 2]
    assert g["8"]["inputs"]["temporal_overlap"] >= 3 and g["11"]["inputs"]["temporal_overlap"] == ["8", 1]
    assert (g["10"]["inputs"]["steps"], g["10"]["inputs"]["seed"]) == (1, 5)
    for node in g.values():
        assert all(v[0] in g for v in node["inputs"].values() if isinstance(v, list))


def test_upscale_video_command(cli, tmp_path, monkeypatch, capsys):
    sent, install = cli
    calls = []
    busy = {}
    monkeypatch.setattr(comfy, "call", lambda path, body=None, timeout=60: calls.append(path) or busy)
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    monkeypatch.setattr(comfy, "video_size", lambda p: (1344, 768))
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    args = ["upscale-video", "--video", str(clip), "--out", str(tmp_path)]
    with pytest.raises(SystemExit) as e:
        comfy.main(args)
    assert e.value.code == 2 and "video_upscale group" in capsys.readouterr().err
    install("video_upscale")
    for short in ("768", "2161"):
        with pytest.raises(SystemExit, match="shorter side"):
            comfy.main([*args, "--short", short])
    with pytest.raises(SystemExit, match="not found"):
        comfy.main(["upscale-video", "--video", str(tmp_path / "no.mp4"), "--out", str(tmp_path)])
    assert not sent and not calls
    comfy.main(args)
    assert sent[0]["1"]["inputs"]["file"] == "claude/clip.mp4" and calls == ["/queue", "/free"]
    busy["queue_running"] = [1]
    comfy.main(args)
    assert len(sent) == 2 and calls[2:] == ["/queue"]  # another job's models are left alone


@pytest.mark.parametrize("flags, size", [([], (960, 544)), (["--large"], (1344, 768))])
def test_animate_large_doubles_the_pixels(cli, tmp_path, monkeypatch, flags, size):
    sent, install = cli
    install("video")
    monkeypatch.setattr(comfy, "installed_video_models", lambda: ["wan"])
    comfy.main(["animate", "--image", picture(tmp_path / "k.png", (2016, 1152)), "--prompt", "wind", *flags,
                "--out", str(tmp_path)])
    assert (sent[0]["12"]["inputs"]["width"], sent[0]["12"]["inputs"]["height"]) == size
