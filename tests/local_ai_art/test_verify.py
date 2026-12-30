"""`verify` reads the installed model files again and compares their SHA-256 with the catalogue."""
import argparse
import hashlib

import pytest

import comfy


@pytest.fixture
def models(tmp_path, monkeypatch):
    def entry(mid, group, data, **kw):
        return {"id": mid, "kind": "vae", "group": group, "dest": f"vae/{mid}.safetensors", "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), **kw}
    monkeypatch.setattr(comfy, "load_manifest", lambda: {"models": [
        entry("good", "images", b"good"), entry("swapped", "video", b"real"), entry("absent", "video", b"none")]})
    monkeypatch.setattr(comfy, "MODELS", str(tmp_path))
    (tmp_path / "vae").mkdir()
    (tmp_path / "vae" / "good.safetensors").write_bytes(b"good")
    (tmp_path / "vae" / "swapped.safetensors").write_bytes(b"fake")  # the right size
    return tmp_path


def run(groups=None):
    comfy.cmd_verify(argparse.Namespace(groups=groups))


def test_a_file_of_the_right_size_with_other_bytes_is_named_and_kept(models, capsys):
    with pytest.raises(SystemExit) as e:
        run()
    out = capsys.readouterr().out
    assert e.value.code == 1 and "2 model file(s)" in out and "absent" not in out
    assert "BAD  SHA-256" in out and (models / "vae" / "swapped.safetensors").read_bytes() == b"fake"


def test_groups_limit_it_and_an_unknown_one_exits_2(models, capsys):
    run("images")
    assert "1 model file(s)" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        run("nope")
    assert e.value.code == 2
