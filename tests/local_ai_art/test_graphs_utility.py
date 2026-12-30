"""upscale, cutout and image3d: graph shapes, the ComfyUI source check, --clean, and the command guards."""
import argparse
import json
import os
import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import graphs
from lart_art.alpha import AlphaError
from lart_art.graphs import build_cutout, build_image3d, build_upscale, node_ids

ROOT = Path(__file__).resolve().parents[2]
CAT = json.loads((ROOT / "skills" / "local-ai-art" / "assets" / "models.json").read_text(encoding="utf-8"))
TRELLIS_FILES = ("trellis2", "trellis2_shape_vae", "trellis2_texture_vae")


def entry(mid):
    return next(m for m in CAT["models"] if m["id"] == mid)


# ------------------------------------------------------------ graph shapes
def test_upscale_graph():
    g = build_upscale("claude/a.png", catalogue=CAT)
    assert [g[k]["class_type"] for k in sorted(g, key=int)] == [
        "LoadImage", "UpscaleModelLoader", "ImageUpscaleWithModel", "SaveImage"]
    assert g["1"]["inputs"]["image"] == "claude/a.png"
    assert g["2"]["inputs"]["model_name"] == "RealESRGAN_x4plus.safetensors"
    assert g["3"]["inputs"] == {"upscale_model": ["2", 0], "image": ["1", 0]}
    assert g["4"]["inputs"]["images"] == ["3", 0]


def test_upscale_rejects_other_kinds():
    with pytest.raises(ValueError, match="not a upscale"):
        build_upscale("x.png", model_id="birefnet", catalogue=CAT)
    with pytest.raises(ValueError, match="unknown upscale"):
        build_upscale("x.png", model_id="nope", catalogue=CAT)


def test_cutout_graph_makes_rgba():
    g = build_cutout("claude/a.png", catalogue=CAT)
    (loader,), (rm,), (inv,), (join,), (save,) = (node_ids(g, c) for c in (
        "LoadBackgroundRemovalModel", "RemoveBackground", "InvertMask", "JoinImageWithAlpha", "SaveImage"))
    assert g[loader]["inputs"] == {"bg_removal_name": "birefnet.safetensors"}
    assert g[rm]["inputs"] == {"bg_removal_model": [loader, 0], "image": ["1", 0]}
    # RemoveBackground returns a foreground mask (1 = keep); JoinImageWithAlpha wants 1 = transparent
    assert g[inv]["inputs"]["mask"] == [rm, 0]
    assert g[join]["inputs"] == {"image": ["1", 0], "alpha": [inv, 0]}
    assert g[save]["inputs"]["images"] == [join, 0]


def test_image3d_graph_is_the_trellis2_chain():
    g = build_image3d("claude/cut.png", CAT)
    f = lambda mid: Path(entry(mid)["dest"]).name  # noqa: E731
    (unet,) = node_ids(g, "UNETLoader")
    assert g[unet]["inputs"]["unet_name"] == f("trellis2")
    vaes = {g[k]["inputs"]["vae_name"] for k in node_ids(g, "VAELoader")}
    assert vaes == {f("trellis2_shape_vae"), f("trellis2_texture_vae")}
    (clip,) = node_ids(g, "CLIPVisionLoader")
    assert g[clip]["inputs"]["clip_name"] == f("dinov3_vitl")
    # the staged cut-out's alpha becomes the crop mask: LoadImage MASK is 1 - alpha, so it is inverted
    (inv,) = node_ids(g, "InvertMask")
    assert g[inv]["inputs"]["mask"] == ["1", 1]
    (crop,) = node_ids(g, "ImageCropToMask")
    assert g[crop]["inputs"]["masks"] == [inv, 0] and g[crop]["inputs"]["images"] == ["1", 0]
    (cond,) = node_ids(g, "Trellis2Conditioning")
    assert g[cond]["inputs"] == {"clip_vision_model": [clip, 0], "image": [crop, 0]}
    assert len(node_ids(g, "KSampler")) == 4  # structure, shape, shape hi-res, texture
    (save,) = node_ids(g, "SaveGLB")
    assert g[g[save]["inputs"]["mesh"][0]]["class_type"] == "MeshToFile3D"
    # every link points at a node that exists
    for n in g.values():
        for v in n["inputs"].values():
            if isinstance(v, list):
                assert v[0] in g, v


def test_image3d_encoder_file_override_and_kind_checks():
    g = build_image3d("x.png", CAT, encoder_file="dino_v3_L_naf_fp32.safetensors")
    assert g[node_ids(g, "CLIPVisionLoader")[0]]["inputs"]["clip_name"] == "dino_v3_L_naf_fp32.safetensors"
    with pytest.raises(ValueError, match="not a image_to_3d"):
        build_image3d("x.png", CAT, encoder_id="birefnet")


# ------------------------------------------------------------ ComfyUI source check
def _comfyui_dir():
    d = os.environ.get("LART_COMFYUI_DIR")
    if not d:
        prof = Path.home() / ".claude" / "local-art-studio" / "local-ai-art.json"
        try:
            d = comfy.stack_paths(json.loads(prof.read_text(encoding="utf-8")))["comfy_dir"]
        except (OSError, ValueError, KeyError, SystemExit):
            return None
    return Path(d) if d and Path(d).is_dir() else None


def _declared_nodes(root):
    text = ""
    for p in [root / "nodes.py", *(root / "comfy_extras").rglob("*.py")]:
        text += p.read_text(encoding="utf-8", errors="ignore") + "\n"
    names = set(re.findall(r'node_id\s*=\s*"(\w+)"', text))
    names |= set(re.findall(r'^\s+"(\w+)":\s*\w+,?\s*$', text, re.M))  # NODE_CLASS_MAPPINGS rows
    return names


def test_graph_classes_are_the_documented_constants():
    pairs = ((build_upscale("a", catalogue=CAT), graphs.UPSCALE_CLASSES),
             (build_cutout("a", catalogue=CAT), graphs.CUTOUT_CLASSES),
             (build_image3d("a", CAT), graphs.IMAGE3D_CLASSES))
    for g, consts in pairs:
        assert {n["class_type"] for n in g.values()} == set(consts)


def test_every_emitted_class_exists_in_the_local_comfyui_source():
    root = _comfyui_dir()
    if root is None:
        pytest.skip("no local ComfyUI source to check against")
    declared = _declared_nodes(root)
    wanted = set(graphs.UPSCALE_CLASSES) | set(graphs.CUTOUT_CLASSES) | set(graphs.IMAGE3D_CLASSES)
    assert not (wanted - declared), sorted(wanted - declared)


# ------------------------------------------------------------ clean_cutout (pure)
def test_cutout_clean_keeps_largest_blob():
    rgba = np.zeros((40, 60, 4), np.uint8)
    rgba[5:35, 5:35] = (200, 50, 50, 255)  # the subject
    rgba[10:13, 50:53] = (10, 250, 10, 255)  # a stray speck, well away from it
    out = comfy.clean_cutout(rgba)
    assert out.shape == rgba.shape and out.dtype == np.uint8
    assert out[20, 20, 3] == 255
    assert out[11, 51, 3] == 0 and tuple(out[11, 51, :3]) == (0, 0, 0)
    assert (out[..., 3] > 0).sum() == 30 * 30


def test_cutout_clean_edge_colour_comes_from_inside():
    rgba = np.zeros((40, 40, 4), np.uint8)
    rgba[5:35, 5:35] = (200, 50, 50, 255)
    rgba[5, 5:35] = (0, 0, 0, 255)  # dark matte on the rim
    out = comfy.clean_cutout(rgba, inset=2)
    assert tuple(out[5, 20, :3]) == (200, 50, 50)


def test_cutout_clean_degenerate_inputs():
    with pytest.raises(AlphaError):
        comfy.clean_cutout(np.zeros((20, 20, 4), np.uint8))  # fully transparent
    with pytest.raises(AlphaError):
        comfy.clean_cutout(np.full((2, 2, 4), 255, np.uint8))  # under 3x3
    out = comfy.clean_cutout(np.full((8, 8, 3), 90, np.uint8))  # plain RGB is fully opaque
    assert out.shape == (8, 8, 4) and (out[..., 3] == 255).all()


# ------------------------------------------------------------ commands
@pytest.fixture
def cli(monkeypatch, tmp_path):
    """No ComfyUI, no profile; every catalogue file the commands need is present under a temp models dir."""
    models = tmp_path / "models"
    monkeypatch.setattr(comfy, "MODELS", str(models))
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {"dinov3_vitl": "test"}})
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    submitted, staged = [], []

    def fake_submit(wf, out, label):
        submitted.append(wf)
        return [str(tmp_path / "cut.png")] if node_ids(wf, "RemoveBackground") else [str(tmp_path / "model.glb")]

    monkeypatch.setattr(comfy, "submit", fake_submit)
    monkeypatch.setattr(comfy, "stage_input", lambda p: staged.append(p) or f"claude/staged_{Path(p).name}")
    monkeypatch.setattr(comfy, "call", lambda path, body=None, timeout=60: {
        "system": {"ram_total": 64 * 2**30}, "devices": [{"vram_total": 24 * 2**30}]})

    def install(*ids, skip=()):
        for mid in ids:
            dest = models / entry(mid)["dest"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.name not in skip:
                dest.write_bytes(b"x")

    return submitted, staged, install, models


def ns(**kw):
    d = dict(image=None, model="realesrgan_x4", out="out", name="", clean=False)
    d.update(kw)
    return argparse.Namespace(**d)


def png(path, alpha=None, size=(16, 16)):
    arr = np.full((*size, 4 if alpha is not None else 3), 120, np.uint8)
    if alpha is not None:
        arr[..., 3] = alpha
    Image.fromarray(arr).save(path)
    return str(path)


def test_upscale_command(cli, tmp_path):
    submitted, staged, install, _ = cli
    install("realesrgan_x4")
    img = png(tmp_path / "a.png")
    comfy.cmd_upscale(ns(image=img))
    assert staged == [img] and node_ids(submitted[0], "ImageUpscaleWithModel")


def test_upscale_unknown_model_and_missing_file(cli, tmp_path):
    submitted, staged, install, _ = cli
    with pytest.raises(SystemExit, match="unknown upscale"):
        comfy.cmd_upscale(ns(image=png(tmp_path / "a.png"), model="nope"))
    with pytest.raises(SystemExit) as e:  # model file not installed
        comfy.cmd_upscale(ns(image=png(tmp_path / "a.png")))
    assert e.value.code == 2 and not submitted and not staged


def test_upscale_refuses_a_giant_result(cli, tmp_path, monkeypatch):
    submitted, staged, install, _ = cli
    install("realesrgan_x4")
    monkeypatch.setattr(comfy, "image_size", lambda p: (12000, 5000))
    plate = tmp_path / "plate.png"
    plate.write_bytes(b"x")
    with pytest.raises(SystemExit, match="megapixel"):
        comfy.cmd_upscale(ns(image=str(plate)))
    assert not submitted and not staged


def test_cutout_command_with_clean(cli, tmp_path, monkeypatch):
    submitted, staged, install, _ = cli
    install("birefnet")
    arr = np.zeros((40, 60, 4), np.uint8)
    arr[5:35, 5:35] = (200, 50, 50, 255)
    arr[10:13, 50:53] = (10, 250, 10, 255)
    Image.fromarray(arr).save(tmp_path / "cut.png")  # what the fake submit "produced"
    comfy.cmd_cutout(ns(image=png(tmp_path / "in.png"), clean=True))
    assert node_ids(submitted[0], "JoinImageWithAlpha")
    cleaned = np.array(Image.open(tmp_path / "cut_clean.png"))
    assert (cleaned[..., 3] > 0).sum() == 30 * 30 and cleaned[11, 51, 3] == 0


def test_cutout_clean_on_empty_alpha_is_a_clear_error(cli, tmp_path):
    submitted, staged, install, _ = cli
    install("birefnet")
    Image.fromarray(np.zeros((20, 20, 4), np.uint8)).save(tmp_path / "cut.png")
    with pytest.raises(SystemExit, match="no opaque pixel"):
        comfy.cmd_cutout(ns(image=png(tmp_path / "in.png"), clean=True))


def test_image3d_exit7_without_encoder(cli, tmp_path):
    submitted, staged, install, _ = cli
    install(*TRELLIS_FILES, "birefnet")  # everything but the by-hand DINOv3 file
    with pytest.raises(SystemExit) as e:
        comfy.cmd_image3d(ns(image=png(tmp_path / "a.png", alpha=255)))
    assert e.value.code == 7
    assert not submitted and not staged


def test_image3d_exit7_message(cli, tmp_path, capsys):
    install = cli[2]
    install(*TRELLIS_FILES)
    with pytest.raises(SystemExit):
        comfy.cmd_image3d(ns(image=png(tmp_path / "a.png", alpha=255)))
    err = capsys.readouterr().err
    assert "needs the DINOv3 encoder placed by hand; see setup.md Manual downloads" in err


def test_image3d_accepts_the_alias_file(cli, tmp_path):
    submitted, staged, install, models = cli
    install(*TRELLIS_FILES)
    (models / "clip_vision").mkdir(parents=True, exist_ok=True)
    (models / "clip_vision" / "dino_v3_L_naf_fp32.safetensors").write_bytes(b"x")
    comfy.cmd_image3d(ns(image=png(tmp_path / "a.png", alpha=np.tile(np.array([0, 255], np.uint8), (16, 8)))))
    g = submitted[0]
    assert g[node_ids(g, "CLIPVisionLoader")[0]]["inputs"]["clip_name"] == "dino_v3_L_naf_fp32.safetensors"


def test_image3d_licence_before_submit(cli, tmp_path):
    submitted, staged, install, _ = cli
    install(*TRELLIS_FILES, "birefnet", "dinov3_vitl")
    comfy.CONFIG["licenses_accepted"] = {}
    with pytest.raises(SystemExit) as e:
        comfy.cmd_image3d(ns(image=png(tmp_path / "a.png", alpha=255)))
    assert e.value.code == 5
    assert not submitted and not staged


def test_image3d_refuses_below_the_tier_minimum(cli, tmp_path, monkeypatch, capsys):
    submitted, staged, install, _ = cli
    install(*TRELLIS_FILES, "birefnet", "dinov3_vitl")
    tier = CAT["tiers"]["image3d"]
    monkeypatch.setattr(comfy, "call", lambda *a, **k: {
        "system": {"ram_total": 64 * 2**30}, "devices": [{"vram_total": (tier["min_vram_gb"] - 8) * 2**30}]})
    with pytest.raises(SystemExit) as e:
        comfy.cmd_image3d(ns(image=png(tmp_path / "a.png", alpha=255)))
    assert e.value.code == 3 and not submitted and not staged
    assert f"{tier['min_vram_gb']} GB video memory" in capsys.readouterr().err


def test_image3d_with_alpha_skips_the_cutout(cli, tmp_path):
    submitted, staged, install, _ = cli
    install(*TRELLIS_FILES, "dinov3_vitl")  # no birefnet needed
    img = png(tmp_path / "a.png", alpha=np.tile(np.array([0, 255], np.uint8), (16, 8)))
    comfy.cmd_image3d(ns(image=img))
    assert len(submitted) == 1 and node_ids(submitted[0], "SaveGLB")
    assert staged == [img]


def test_image3d_without_alpha_cuts_out_first(cli, tmp_path):
    submitted, staged, install, _ = cli
    install(*TRELLIS_FILES, "birefnet", "dinov3_vitl")
    img = png(tmp_path / "a.png")  # RGB
    comfy.cmd_image3d(ns(image=img))
    assert len(submitted) == 2
    assert node_ids(submitted[0], "RemoveBackground") and node_ids(submitted[1], "SaveGLB")
    assert staged == [img, str(tmp_path / "cut.png")]


def test_image3d_fully_transparent_input_is_a_clear_error(cli, tmp_path):
    submitted, staged, install, _ = cli
    install(*TRELLIS_FILES, "birefnet", "dinov3_vitl")
    with pytest.raises(SystemExit, match="fully transparent"):
        comfy.cmd_image3d(ns(image=png(tmp_path / "a.png", alpha=0)))
    assert not submitted and not staged


# ------------------------------------------------------------ submit copies 3D outputs
def test_submit_copies_glb_outputs(monkeypatch, tmp_path, capsys):
    comfy_dir = tmp_path / "ComfyUI"
    (comfy_dir / "output" / "claude").mkdir(parents=True)
    (comfy_dir / "output" / "claude" / "model_00001_.glb").write_bytes(b"glb")
    monkeypatch.setattr(comfy, "COMFY", str(comfy_dir))

    def fake_call(path, body=None, timeout=60):
        if path == "/prompt":
            return {"prompt_id": "p1"}
        return {"p1": {"status": {"status_str": "success"}, "outputs": {"32": {"3d": [
            {"filename": "model_00001_.glb", "subfolder": "claude", "type": "output"}]}}}}

    monkeypatch.setattr(comfy, "call", fake_call)
    copied = comfy.submit({}, str(tmp_path / "out"), "")
    assert [Path(p).name for p in copied] == ["model_00001_.glb"] and Path(copied[0]).read_bytes() == b"glb"
    assert "output" in capsys.readouterr().out


# ------------------------------------------------------------ submit gives up on a job ComfyUI no longer knows
class FakeQueue:
    """ComfyUI's /prompt, /history and /queue. `polls` is a list of (in history, in queue) states, the last repeats."""

    def __init__(self, polls):
        self.polls, self.n = polls, 0

    def __call__(self, path, body=None, timeout=60):
        if path == "/prompt":
            return {"prompt_id": "p1"}
        i = self.n - 1 if path == "/queue" else self.n  # the queue is read right after a history miss
        done, queued = self.polls[min(i, len(self.polls) - 1)]
        if path == "/queue":
            return {"queue_running": [], "queue_pending": [[1, "p1", {}, {}, []]] if queued else []}
        self.n += 1
        assert self.n < 50, "submit kept waiting for a job that is gone"
        return {"p1": {"status": {"status_str": "success"}, "outputs": {}}} if done else {}


def test_submit_stops_when_the_job_was_removed_from_the_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    monkeypatch.setattr(comfy, "call", FakeQueue([(False, True), (False, True), (False, False)]))
    with pytest.raises(SystemExit, match="no longer in ComfyUI's queue"):
        comfy.submit({}, str(tmp_path / "out"), "")


def test_submit_keeps_a_job_that_finishes_between_the_two_checks(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    monkeypatch.setattr(comfy, "call", FakeQueue([(False, True), (False, False), (True, False)]))
    assert comfy.submit({}, str(tmp_path / "out"), "") == []


def test_submit_keeps_waiting_while_the_queue_cannot_be_read(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    fake = FakeQueue([(False, False)] * 5 + [(True, False)])

    def call(path, body=None, timeout=60):
        if path == "/queue":
            raise TimeoutError("busy loading a model")
        return fake(path, body, timeout)

    monkeypatch.setattr(comfy, "call", call)
    monkeypatch.setattr(comfy, "is_up", lambda: True)
    assert comfy.submit({}, str(tmp_path / "out"), "") == []


def test_submit_says_so_when_comfyui_cannot_be_reached(monkeypatch, tmp_path):
    def call(path, body=None, timeout=60):
        raise comfy.urllib.error.URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr(comfy, "call", call)
    with pytest.raises(SystemExit, match="could not hand the job to ComfyUI"):
        comfy.submit({}, str(tmp_path / "out"), "")


def test_submit_copies_results_and_not_the_clip_a_workflow_loaded(tmp_path, monkeypatch):
    """LoadVideo lists its source clip among the job's outputs, with type "input"."""
    out = tmp_path / "ComfyUI" / "output"
    out.mkdir(parents=True)
    (out / "big.mp4").write_bytes(b"result")
    monkeypatch.setattr(comfy, "COMFY", str(tmp_path / "ComfyUI"))
    outputs = {"1": {"images": [{"filename": "source.mp4", "subfolder": "", "type": "input"}]},
               "2": {"images": [{"filename": "preview.png", "subfolder": "", "type": "temp"}]},
               "3": {"images": [{"filename": "big.mp4", "subfolder": "", "type": "output"}]}}
    monkeypatch.setattr(comfy, "call", lambda path, body=None, **k: {"prompt_id": "p"} if path == "/prompt" else
                        {"p": {"status": {"status_str": "success"}, "outputs": outputs}})
    copied = comfy.submit({}, str(tmp_path / "copies"), "x")
    assert [os.path.basename(p) for p in copied] == ["x_big.mp4"]
