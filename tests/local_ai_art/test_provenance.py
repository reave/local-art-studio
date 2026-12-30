"""A result names every model behind it, its source image's too, so motion-video's commercial check can see them."""
import argparse
import json

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import provenance

NOOB = "NoobAI-XL-v1.1.safetensors"
SDXL = "sd_xl_base_1.0.safetensors"


def picture(path, *names, size=(64, 64)):
    arr = np.full((size[1], size[0], 4), 90, np.uint8)
    arr[..., 3] = 255
    Image.fromarray(arr).save(path, **provenance.save_args(names, str(path)))
    return str(path)


@pytest.mark.parametrize("ext", [".png", ".webp"])
def test_the_record_survives_a_save_and_none_is_written_for_nothing(tmp_path, ext):
    names = [SDXL, "hero\\hero.safetensors"]
    assert provenance.read(picture(tmp_path / f"a{ext}", *names)) == sorted(names)
    assert provenance.read(picture(tmp_path / f"b{ext}")) == []


def test_a_big_file_is_read_at_both_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, "_PART", 40)
    p = tmp_path / "clip.mp4"
    p.write_bytes(b'"a.safetensors"' + b"." * 200 + b'\\"b.gguf\\"')
    assert provenance.read(p) == ["a.safetensors", "b.gguf"]


def test_submit_carries_the_sources_models_into_the_saved_graph(tmp_path, monkeypatch):
    """An SDXL img2img or an upscale of a NoobAI picture would otherwise look clean."""
    monkeypatch.setattr(comfy, "COMFY", str(tmp_path / "ComfyUI"))
    monkeypatch.setattr(comfy, "SOURCE_MODELS", {})
    sent = {}

    def call(path, body=None, **k):
        if path == "/prompt":
            sent.update(body)
            return {"prompt_id": "p"}
        return {"p": {"status": {"status_str": "success"}, "outputs": {}}}
    monkeypatch.setattr(comfy, "call", call)
    wf = {"1": {"class_type": "LoadImage", "inputs": {"image": comfy.stage_input(picture(tmp_path / "s.png", NOOB))}},
          "2": {"class_type": "LoadImage", "inputs": {"image": comfy.stage_input(picture(tmp_path / "plain.png"))}},
          "3": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SDXL}}}
    before = json.dumps(wf)
    comfy.submit(wf, str(tmp_path / "out"), "x")
    assert sent["prompt"]["1"]["_meta"] == {"made_with": [NOOB]} and json.dumps(wf) == before
    assert sent["prompt"]["2"] == wf["2"] and sent["prompt"]["3"] == wf["3"]
    assert provenance.in_workflow(sent["prompt"]) == sorted([NOOB, SDXL])


@pytest.mark.parametrize("command", ["repaint", "repaint-sprite"])
def test_a_repaint_records_its_own_and_its_sources_models(tmp_path, monkeypatch, command):
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {}})
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    monkeypatch.setattr(comfy, "stage_input", lambda p: "claude/x.png")
    monkeypatch.setattr(comfy, "submit", lambda wf, out, label: [picture(f"{out}/{label}_r.png")])
    out = tmp_path / "out.png"
    a = argparse.Namespace(image=picture(tmp_path / "in.png", NOOB), prompt="x", model="sdxl_base", scale=1.0, denoise=0.4,
                           tile=64, overlap=16, keep=None, keep_text=False, tone=None, control_tile=False, seed=1,
                           out=str(out), negative=None, raw=False, steps=None, cfg=None)
    {"repaint": comfy.cmd_repaint, "repaint-sprite": comfy.cmd_repaint_sprite}[command](a)
    assert provenance.read(out) == sorted([NOOB, SDXL])
    if command == "repaint":
        assert provenance.read(tmp_path / "out.tiles.png") == sorted([NOOB, SDXL])
