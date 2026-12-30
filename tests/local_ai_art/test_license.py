import datetime
import json
from pathlib import Path

import pytest

import comfy
import lart_profile

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((ROOT / "skills" / "local-ai-art" / "assets" / "models.json").read_text(encoding="utf-8"))


def test_commercial_model_passes():
    comfy.require_license("wan_high", {"licenses_accepted": {}}, MANIFEST)


def test_commercial_model_passes_without_accepted_key():
    comfy.require_license("wan_high", {}, MANIFEST)


def test_accepted_restricted_passes():
    comfy.require_license("noobai", {"licenses_accepted": {"noobai": "2026-11-27"}}, MANIFEST)
    comfy.require_license("noobai", {"licenses_accepted": {"noobai": "migrated"}}, MANIFEST)


def test_unaccepted_restricted_exits_5(capsys):
    with pytest.raises(SystemExit) as e:
        comfy.require_license("noobai", {"licenses_accepted": {}}, MANIFEST)
    assert e.value.code == 5
    err = capsys.readouterr().err
    noob = next(m for m in MANIFEST["models"] if m["id"] == "noobai")
    assert "noobai" in err
    assert noob["license"] in err
    assert noob["license_url"] in err
    assert "comfy license accept noobai" in err
    assert err.startswith(f"model noobai uses licence {noob['license']}: ")


def _profile(tmp_path, monkeypatch, **extra):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    data = {"stack_dir": str(tmp_path / "stack"), "platform": "windows"}
    data.update(extra)
    lart_profile.save("local-ai-art", data)


def test_accept_writes_date(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch)
    comfy.main(["license", "accept", "noobai"])
    saved = lart_profile.load("local-ai-art")
    value = saved["licenses_accepted"]["noobai"]
    assert datetime.date.fromisoformat(value) == datetime.date.today()
    assert saved["stack_dir"] == str(tmp_path / "stack")  # rest of the profile kept


def test_accept_keeps_existing_acceptance(tmp_path, monkeypatch):
    _profile(tmp_path, monkeypatch, licenses_accepted={"noobai": "migrated"})
    comfy.main(["license", "accept", "noobai"])
    assert lart_profile.load("local-ai-art")["licenses_accepted"]["noobai"] == "migrated"


def test_accept_unknown_id_fails(tmp_path, monkeypatch):
    _profile(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as e:
        comfy.main(["license", "accept", "no-such-model"])
    assert e.value.code not in (0, None)
    assert "licenses_accepted" not in lart_profile.load("local-ai-art")


def test_license_list(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch, licenses_accepted={"noobai": "migrated"})
    comfy.main(["license", "list"])
    lines = capsys.readouterr().out.splitlines()
    noob = next(line for line in lines if line.split()[0] == "noobai")
    assert "restricted" in noob and "accepted (migrated)" in noob
    wan = next(line for line in lines if line.split()[0] == "wan_high")
    assert "yes" in wan and "not accepted" not in wan
    ids = {line.split()[0] for line in lines if line.strip()}
    assert {m["id"] for m in MANIFEST["models"]} <= ids


def test_run_detects_restricted_checkpoint():
    wf = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "NoobAI-XL-v1.1.safetensors"}},
          "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "NoobAI-XL-v1.1.safetensors", "clip": ["1", 1]}}}
    assert comfy.models_in_workflow(wf, MANIFEST) == ["noobai"]


def test_workflow_loaders_mapped_by_file_name():
    wf = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors"}},
          "2": {"class_type": "LoraLoaderModelOnly",
                "inputs": {"model": ["1", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"}},
          "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors"}},
          "4": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
          "5": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "SDXL\\NoobAI-XL-v1.1.safetensors"}},
          "6": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "my_own_model.safetensors"}}}
    assert sorted(comfy.models_in_workflow(wf, MANIFEST)) == ["lora_high", "noobai", "umt5", "wan_high", "wan_vae"]


def test_check_workflow_exits_5_for_unaccepted(capsys):
    wf = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "NoobAI-XL-v1.1.safetensors"}}}
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(wf, {"licenses_accepted": {}}, MANIFEST)
    assert e.value.code == 5
    assert "comfy license accept noobai" in capsys.readouterr().err
    comfy.check_workflow_licenses(wf, {"licenses_accepted": {"noobai": "migrated"}}, MANIFEST)


def _no_generation(monkeypatch):
    """Fail the test if a command gets as far as ComfyUI: queueing, HTTP or staging inputs."""
    def boom(*a, **k):
        pytest.fail("reached ComfyUI without an accepted licence")
    for name in ("submit", "call", "stage_input"):
        monkeypatch.setattr(comfy, name, boom)
    monkeypatch.setattr(comfy.urllib.request, "urlopen", boom)
    monkeypatch.setattr(comfy, "is_up", lambda: True)


def test_run_with_restricted_checkpoint_exits_5_before_submit(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch)
    _no_generation(monkeypatch)
    wf = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "NoobAI-XL-v1.1.safetensors"}},
          "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "x"}}}
    path = tmp_path / "my workflow.json"
    path.write_text(json.dumps(wf), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        comfy.main(["run", str(path), "--upload", "1.image=whatever.png"])
    assert e.value.code == 5
    assert "comfy license accept noobai" in capsys.readouterr().err


def test_run_set_swapping_in_restricted_model_exits_5(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch)
    _no_generation(monkeypatch)
    wf = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "my_own_model.safetensors"}}}
    path = tmp_path / "wf.json"
    path.write_text(json.dumps(wf), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        comfy.main(["run", str(path), "--set", "1.ckpt_name=NoobAI-XL-v1.1.safetensors"])
    assert e.value.code == 5


def test_img2img_exits_5_before_submit(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch)
    _no_generation(monkeypatch)
    img = tmp_path / "in.png"
    img.write_bytes(b"not really a png")
    with pytest.raises(SystemExit) as e:
        comfy.main(["img2img", "--image", str(img), "--prompt", "1girl"])
    assert e.value.code == 5
    assert "comfy license accept noobai" in capsys.readouterr().err


def test_txt2img_checks_license_before_generating(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch)
    monkeypatch.setattr(comfy, "submit", lambda *a, **k: pytest.fail("generated without an accepted licence"))
    monkeypatch.setattr(comfy, "is_up", lambda: True)
    with pytest.raises(SystemExit) as e:
        comfy.main(["txt2img", "--prompt", "1girl"])
    assert e.value.code == 5
    assert "comfy license accept noobai" in capsys.readouterr().err


def test_alias_maps_to_the_catalogue_entry():
    # The TRELLIS.2 template's DINOv3 file is DINOv3-licensed too: its name must not pass as the user's own model.
    wf = {"1": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "dino_v3_L_naf_fp32.safetensors"}},
          "2": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "clip_vision\\dino_v3_vit_l.safetensors"}}}
    assert comfy.models_in_workflow(wf, MANIFEST) == ["dinov3_vitl"]
    assert comfy.catalogue_file_names(MANIFEST)["dino_v3_L_naf_fp32.safetensors"] == "dinov3_vitl"


def test_alias_workflow_exits_5_until_accepted(capsys):
    wf = {"1": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "dino_v3_L_naf_fp32.safetensors"}}}
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(wf, {"licenses_accepted": {}}, MANIFEST)
    assert e.value.code == 5
    assert "comfy license accept dinov3_vitl" in capsys.readouterr().err
    comfy.check_workflow_licenses(wf, {"licenses_accepted": {"dinov3_vitl": "2026-11-27"}}, MANIFEST)


@pytest.mark.parametrize("node", [
    {"class_type": "Any Checkpoint Picker", "inputs": {"ckpt": "NoobAI-XL-v1.1.safetensors"}},  # no "Load" in the name
    {"class_type": "Multi Loader", "inputs": {"slots": [{"file": "SDXL\\noobai-xl-v1.1.safetensors"}]}},  # nested, other case
])
def test_run_detects_a_restricted_checkpoint_in_a_custom_node(node):
    assert comfy.models_in_workflow({"1": node}, MANIFEST) == ["noobai"]


def test_every_downloaded_model_has_a_sha256():
    assert [m["id"] for m in MANIFEST["models"] if not m.get("manual_download") and not m.get("sha256")] == []
    assert all(b.get("sha256") for b in MANIFEST["comfyui"]["builds"].values())


# ------------------------------------------------------------ LoRAs named loosely
@pytest.fixture
def loras(tmp_path, monkeypatch):
    """Two LoRA files on disk: a registered one (hero, trained on NoobAI) and a loose download."""
    root = tmp_path / "models" / "loras"
    (root / "hero").mkdir(parents=True)
    (root / "hero" / "hero.safetensors").write_bytes(b"x")
    (root / "hero" / "lora.json").write_text(json.dumps({"name": "hero", "base": "noobai"}))
    (root / "sub").mkdir()
    (root / "sub" / "Loose.v2.safetensors").write_bytes(b"x")
    monkeypatch.setattr(comfy, "MODELS", str(tmp_path / "models"))


@pytest.mark.parametrize("node, want", [
    ({"class_type": "Power Prompt", "inputs": {"text": "a cat <lora:hero:0.8>, <LORA:gone:1:0.5>"}}, ["hero/hero.safetensors", "gone"]),
    ({"class_type": "CLIPTextEncode (Pack)", "inputs": {"text": "<lora:sub/loose.v2:1>"}}, ["sub/Loose.v2.safetensors"]),
    ({"class_type": "Tag Loader", "inputs": {"text": "<lora:hero.safetensors:1>"}}, ["hero/hero.safetensors"]),
    ({"class_type": "Any Loader", "inputs": {"lora_1": "loose.v2", "lora_2": "None", "lora_mode": "simple"}}, ["sub/Loose.v2.safetensors"]),
    ({"class_type": "CLIPTextEncode", "inputs": {"text": "<lora:hero:1>"}}, []),  # only text to ComfyUI's own node
])
def test_a_lora_is_found_by_tag_or_without_its_extension(loras, node, want):
    assert comfy.loras_in_workflow({"1": node}) == want


def test_a_tagged_lora_meets_the_licence_gate(loras, capsys):
    def check(text, accepted):
        comfy.check_workflow_licenses({"1": {"class_type": "Power Prompt", "inputs": {"text": text}}},
                                      {"licenses_accepted": accepted}, MANIFEST)
    for text, say in (("<lora:hero:1>", "comfy license accept noobai"), ("<lora:Loose.v2:1>", "not registered")):
        with pytest.raises(SystemExit) as e:
            check(text, {})
        assert e.value.code == 5 and say in capsys.readouterr().err
    check("<lora:hero:1>", {"noobai": "test"})


def test_a_restricted_checkpoint_is_found_without_its_extension():
    wf = {"1": {"class_type": "Easy Loader", "inputs": {"ckpt": "sdxl/NoobAI-XL-v1.1"}}}
    assert comfy.models_in_workflow(wf, MANIFEST) == ["noobai"]
