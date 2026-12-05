import pytest

import comfy


def test_windows_defaults():
    p = comfy.stack_paths({"stack_dir": r"D:\My Art\ai art", "platform": "windows"})
    assert p["python"].endswith(r"ComfyUI_windows_portable\python_embeded\python.exe")
    assert "My Art" in p["python"] and "ai art" in p["python"]
    assert p["comfy_dir"].endswith(r"ComfyUI_windows_portable\ComfyUI")
    assert p["main_py"].endswith(r"ComfyUI\main.py")
    assert p["models_dir"].endswith(r"ai art\models")


def test_profile_values_win():
    cfg = {"stack_dir": r"X:\x", "platform": "windows", "python": r"D:\custom\py.exe", "comfy_dir": r"D:\c\Comfy",
           "models_dir": r"D:\m"}
    p = comfy.stack_paths(cfg)
    assert p["python"] == r"D:\custom\py.exe"
    assert p["comfy_dir"] == r"D:\c\Comfy"
    assert p["models_dir"] == r"D:\m"
    assert p["main_py"] == r"D:\c\Comfy\main.py"


def test_legacy_config_without_platform():
    p = comfy.stack_paths({"stack_dir": r"D:\Art\ai-art"})
    assert p["python"].endswith(r"ComfyUI_windows_portable\python_embeded\python.exe")


def test_non_windows_profile_exits_clearly():
    for plat in ("linux", "macos"):
        with pytest.raises(SystemExit) as e:
            comfy.stack_paths({"stack_dir": "/home/me/ai-art", "platform": plat})
        msg = str(e.value.code)
        assert f"'{plat}'" in msg and "supports Windows only" in msg


def test_import_needs_no_profile():
    assert hasattr(comfy, "init") and hasattr(comfy, "main")
