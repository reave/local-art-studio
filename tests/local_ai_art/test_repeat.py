"""`repeat` renders a saved picture again from its own record, and only says "identical" when every pixel matches."""
import json

import numpy as np
import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

import comfy

SDXL = "sd_xl_base_1.0.safetensors"
SOURCE = "claude/0123abcd_hall.png"


def graph(ckpt=SDXL, source=None):
    g = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
         "6": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "seed": 7}}}
    if source:
        g["40"] = {"class_type": "LoadImage", "inputs": {"image": source}}
    return g


def picture(path, wf=None, value=90, size=(8, 8)):
    info = PngInfo()
    if wf:
        info.add_text("prompt", json.dumps(wf))
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.full((size[1], size[0], 3), 90, np.uint8)
    arr[0, 0, 0] = value
    Image.fromarray(arr).save(path, pnginfo=info)
    return str(path)


@pytest.fixture
def server(monkeypatch, tmp_path):
    """A stand-in ComfyUI: records what it is sent, and saves `value` in the first pixel."""
    home = tmp_path / "ComfyUI"
    monkeypatch.setattr(comfy, "init", lambda: None)
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {}})
    monkeypatch.setattr(comfy, "COMFY", str(home))
    monkeypatch.setattr(comfy, "DEFAULT_OUT", str(tmp_path / "out"))
    monkeypatch.setattr(comfy, "SOURCE_MODELS", {})
    monkeypatch.setattr(comfy, "is_up", lambda: True)
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    state = {"calls": [], "value": 90, "size": (8, 8), "cached": [], "busy": [], "home": home}

    def call(path, body=None, timeout=60):
        state["calls"].append(path)
        if path == "/queue":
            return {"queue_running": state["busy"], "queue_pending": []}
        if path == "/system_stats":
            return {"devices": []}
        if path == "/free":
            return {}
        if path == "/prompt":
            state["sent"] = body["prompt"]
            picture(home / "output" / "claude" / "new_00001_.png", body["prompt"], state["value"], state["size"])
            return {"prompt_id": "p"}
        return {"p": {"status": {"status_str": "success", "messages": [["execution_cached", {"nodes": state["cached"]}]]},
                      "outputs": {"8": {"images": [{"filename": "new_00001_.png", "subfolder": "claude",
                                                    "type": "output"}]}}}}
    monkeypatch.setattr(comfy, "call", call)
    return state


def test_an_equal_render_is_identical_and_the_cache_is_emptied_first(server, tmp_path, capsys):
    comfy.main(["repeat", picture(tmp_path / "a.png", graph())])
    assert "identical: every pixel" in capsys.readouterr().out
    assert server["sent"] == graph() and server["calls"].index("/free") < server["calls"].index("/prompt")


@pytest.mark.parametrize("change, say", [({"value": 91}, "1.56% of pixels differ, by up to 1 of 255"),
                                         ({"size": (16, 8)}, "8x8 RGB against 16x8 RGB")])
def test_one_changed_value_is_not_identical(server, tmp_path, change, say):
    server.update(change)
    with pytest.raises(SystemExit) as e:
        comfy.main(["repeat", picture(tmp_path / "a.png", graph())])
    assert "NOT identical" in e.value.code and say in e.value.code


def test_a_cached_result_is_never_called_a_match(server, tmp_path, capsys):
    server["cached"] = ["6"]
    with pytest.raises(SystemExit, match="not a new render"):
        comfy.main(["repeat", picture(tmp_path / "a.png", graph())])
    assert "identical" not in capsys.readouterr().out


def test_a_busy_queue_is_left_alone(server, tmp_path):
    server["busy"] = [["job"]]
    with pytest.raises(SystemExit, match="running or queued"):
        comfy.main(["repeat", picture(tmp_path / "a.png", graph())])
    assert "/free" not in server["calls"] and "/prompt" not in server["calls"]


def test_a_picture_without_a_record_is_refused(server, tmp_path):
    with pytest.raises(SystemExit, match="holds no ComfyUI record"):
        comfy.main(["repeat", picture(tmp_path / "a.png")])
    assert not server["calls"]


def test_a_restricted_model_still_needs_its_licence(server, tmp_path):
    with pytest.raises(SystemExit) as e:
        comfy.main(["repeat", picture(tmp_path / "a.png", graph("NoobAI-XL-v1.1.safetensors"))])
    assert e.value.code == 5 and not server["calls"]


def test_a_source_still_in_comfyui_is_used_as_it_is(server, tmp_path):
    picture(server["home"] / "input" / "claude" / "0123abcd_hall.png")
    comfy.main(["repeat", picture(tmp_path / "a.png", graph(source=SOURCE))])
    assert server["sent"]["40"]["inputs"]["image"] == SOURCE


def test_a_cleaned_source_is_asked_for_and_taken_from_source(server, tmp_path):
    made = picture(tmp_path / "a.png", graph(source=SOURCE))
    with pytest.raises(SystemExit, match="made from hall.png"):
        comfy.main(["repeat", made])
    assert "/prompt" not in server["calls"]
    comfy.main(["repeat", made, "--source", picture(tmp_path / "art" / "hall.png")])
    name = server["sent"]["40"]["inputs"]["image"]
    assert name != SOURCE and name.endswith("_hall.png") and (server["home"] / "input" / name).is_file()
