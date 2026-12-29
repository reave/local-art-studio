"""`start` warns about a non-loopback --listen; `status` reports catalogue files per installed group."""
import json
from pathlib import Path

import pytest

import comfy

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((ROOT / "skills" / "local-ai-art" / "assets" / "models.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- start: --listen in launch_args
@pytest.mark.parametrize("args", [None, [], ["--lowvram"], ["--listen", "127.0.0.1"], ["--listen=localhost"],
                                  ["--listen", "::1"], ["--listen", "127.0.0.2,::1", "--lowvram"]])
def test_no_warning_for_loopback(args):
    assert comfy.listen_warning(args) is None


@pytest.mark.parametrize("args, shown", [
    (["--listen", "0.0.0.0"], "0.0.0.0"),
    (["--listen=192.168.1.5"], "192.168.1.5"),
    (["--lowvram", "--listen"], "0.0.0.0"),             # bare --listen = every address
    (["--listen", "--lowvram"], "0.0.0.0"),
    (["--listen", "127.0.0.1,10.0.0.2"], "10.0.0.2"),
])
def test_warning_for_non_loopback(args, shown):
    w = comfy.listen_warning(args)
    assert w and shown in w and "127.0.0.1" in w and "launch_args" in w


def test_start_prints_the_warning_on_stderr_before_launching(tmp_path, monkeypatch, capsys):
    class Launched(Exception):
        pass

    def fake_popen(args, **kw):
        assert args[-2:] == ["--listen", "0.0.0.0"]  # the profile's args still pass through
        raise Launched

    monkeypatch.setattr(comfy, "CONFIG", {"launch_args": ["--listen", "0.0.0.0"]})
    for name, value in (("PYTHON", "py.exe"), ("MAIN_PY", "main.py"), ("COMFY", str(tmp_path / "ComfyUI")),
                        ("PORT", 8188), ("LOGS", str(tmp_path / "logs"))):
        monkeypatch.setattr(comfy, name, value)
    monkeypatch.setattr(comfy, "is_up", lambda: False)
    monkeypatch.setattr(comfy.subprocess, "Popen", fake_popen)
    with pytest.raises(Launched):
        comfy.cmd_start(None)
    err = capsys.readouterr().err
    assert "warning" in err and "0.0.0.0" in err


def test_start_without_listen_args_prints_nothing(monkeypatch, capsys):
    monkeypatch.setattr(comfy, "CONFIG", {"launch_args": ["--lowvram"]})
    monkeypatch.setattr(comfy, "BASE", "http://127.0.0.1:8188")
    monkeypatch.setattr(comfy, "is_up", lambda: True)  # already running: nothing launched
    comfy.cmd_start(None)
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------- status: catalogue files per group
def _manifest():
    return {"models": [
        {"id": "img", "group": "images", "dest": "checkpoints/img.safetensors", "bytes": 3},
        {"id": "cn", "group": "control", "dest": "controlnet/cn.safetensors", "bytes": 3},
        {"id": "up", "group": "upscale", "dest": "upscale_models/up.safetensors", "bytes": 3},
        {"id": "cut", "group": "cutout", "dest": "background_removal/cut.safetensors", "bytes": 3},
        {"id": "enc", "group": "g3d", "dest": "clip_vision/enc.safetensors", "bytes": 3,
         "aliases": ["enc_other_name.safetensors"], "manual_download": True},
        {"id": "dm", "group": "g3d", "dest": "diffusion_models/dm.safetensors", "bytes": 3},
        {"id": "none", "group": "absent", "dest": "loras/none.safetensors", "bytes": 3},
    ]}


def _put(models, rel, size=3):
    p = models / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)


def test_status_lists_present_and_missing_per_installed_group(tmp_path):
    md = tmp_path / "models"
    for rel in ("checkpoints/img.safetensors", "controlnet/cn.safetensors", "upscale_models/up.safetensors",
                "background_removal/cut.safetensors", "diffusion_models/dm.safetensors"):
        _put(md, rel)
    lines = comfy.catalogue_status(_manifest(), str(md))
    text = "\n".join(lines)
    assert "  images: 1/1 present: img" in lines
    assert "  control: 1/1 present: cn" in lines and "  upscale: 1/1 present: up" in lines
    assert "  cutout: 1/1 present: cut" in lines
    g3d = next(line for line in lines if line.startswith("  g3d:"))
    assert "1/2 present: dm" in g3d and "MISSING: enc (manual download: put it at" in g3d
    assert "absent" not in text  # a group with no file present is not installed: not listed


def test_status_counts_an_alias_as_present(tmp_path):
    md = tmp_path / "models"
    _put(md, "diffusion_models/dm.safetensors")
    _put(md, "clip_vision/enc_other_name.safetensors", size=99)  # size unknown for an alias: any size
    g3d = next(line for line in comfy.catalogue_status(_manifest(), str(md)) if line.startswith("  g3d:"))
    assert g3d == "  g3d: 2/2 present: enc (as enc_other_name.safetensors), dm"


def test_status_flags_a_wrong_size_file(tmp_path):
    md = tmp_path / "models"
    _put(md, "checkpoints/img.safetensors")
    _put(md, "controlnet/cn.safetensors", size=1)
    _put(md, "upscale_models/up.safetensors")
    up_and_cn = [line for line in comfy.catalogue_status(_manifest(), str(md))]
    assert "  upscale: 1/1 present: up" in up_and_cn
    assert not any(line.startswith("  control:") for line in up_and_cn)  # nothing valid present in control


def test_status_real_catalogue_dinov3_alias(tmp_path):
    # The manual DINOv3 file under the TRELLIS.2 template's name confirms the encoder is in place.
    md = tmp_path / "models"
    _put(md, "clip_vision/dino_v3_L_naf_fp32.safetensors")
    lines = comfy.catalogue_status(MANIFEST, str(md))
    assert lines == ["  image3d: 1/4 present: dinov3_vitl (as dino_v3_L_naf_fp32.safetensors); "
                     "MISSING: trellis2, trellis2_shape_vae, trellis2_texture_vae"]


def test_status_folders_include_the_catalogue_folders():
    for sub in ("controlnet", "upscale_models", "background_removal", "clip_vision"):
        assert sub in comfy.STATUS_FOLDERS
    dest_folders = {m["dest"].split("/")[0] for m in MANIFEST["models"]}
    assert dest_folders <= set(comfy.STATUS_FOLDERS)
    installer = (Path(comfy.SKILL_DIR) / "scripts" / "Install-Stack.ps1").read_text(encoding="utf-8-sig")
    paths = installer[installer.index("local_ai_art:\n"):installer.index("extra_model_paths.yaml')")]
    assert [f for f in dest_folders if f"{f}/\n" not in paths] == []  # else ComfyUI can't see the file


# ---------------------------------------------------------------- start: --offline
def _comfy_with(tmp_path, source):
    (tmp_path / "comfy").mkdir()
    (tmp_path / "comfy" / "cli_args.py").write_text(source, encoding="utf-8")
    return str(tmp_path)


def test_start_is_offline_when_this_comfyui_knows_the_flag(tmp_path):
    d = _comfy_with(tmp_path, 'parser.add_argument("--offline", action="store_true")')
    assert comfy.offline_args({}, d) == ["--offline"]
    assert comfy.offline_args({"offline": False}, d) == []
    assert comfy.offline_args({"launch_args": ["--offline"]}, d) == []  # not twice


def test_start_leaves_the_flag_out_on_an_older_comfyui(tmp_path):
    assert comfy.offline_args({}, str(tmp_path / "nowhere")) == []
    assert comfy.offline_args({}, _comfy_with(tmp_path, '# offline\nparser.add_argument("--disable-api-nodes")')) == []


def test_start_passes_offline_before_the_users_own_args(tmp_path, monkeypatch):
    seen = []

    def fake_popen(args, **kw):
        seen.extend(args)
        raise RuntimeError("launched")

    monkeypatch.setattr(comfy, "CONFIG", {"launch_args": ["--lowvram"]})
    comfy_dir = _comfy_with(tmp_path, "parser.add_argument('--offline')")
    for name, value in (("PYTHON", "py.exe"), ("MAIN_PY", "main.py"), ("COMFY", comfy_dir), ("PORT", 8188),
                        ("LOGS", str(tmp_path / "logs")), ("is_up", lambda: False)):
        monkeypatch.setattr(comfy, name, value)
    monkeypatch.setattr(comfy.subprocess, "Popen", fake_popen)
    with pytest.raises(RuntimeError, match="launched"):
        comfy.cmd_start(None)
    assert seen[-2:] == ["--offline", "--lowvram"]


def test_offline_env_shuts_the_python_side_unless_the_profile_says_no():
    env = {"PATH": "x", "https_proxy": "http://proxy:3128"}
    got = comfy.offline_env({}, env)
    assert got["HF_HUB_OFFLINE"] == "1" and got["HTTPS_PROXY"] == got["HTTP_PROXY"] == comfy.CLOSED_PORT
    assert "https_proxy" not in got and "127.0.0.1" in got["NO_PROXY"] and got["PATH"] == "x"
    assert comfy.offline_env({"offline": False}, env) == env
