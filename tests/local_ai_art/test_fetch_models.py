"""fetch_models.py: --models-dir, unknown groups, manual entries (never downloaded)."""
import pytest

import fetch_models as fm


def tiny_manifest():
    return {"models": [
        {"id": "a", "group": "g1", "repo": "o/a", "path": "a.safetensors", "dest": "checkpoints/a.safetensors",
         "bytes": 5},
        {"id": "b", "group": "g2", "repo": "o/b", "path": "b.safetensors", "dest": "vae/b.safetensors", "bytes": 3},
        {"id": "m", "group": "g2", "repo": "o/m", "path": "m.safetensors", "dest": "clip_vision/m.safetensors",
         "bytes": 7, "manual_download": True, "manual_note": "Ask the owner for access first."},
    ]}


def no_download(**kw):
    raise AssertionError(f"must not download: {kw}")


def test_select_unknown_group_raises():
    with pytest.raises(ValueError) as e:
        fm.select(tiny_manifest(), ["g1", "zzz"])
    assert "zzz" in str(e.value)


def test_select_splits_manual():
    auto, manual = fm.select(tiny_manifest(), ["g1", "g2"])
    assert [m["id"] for m in auto] == ["a", "b"]
    assert [m["id"] for m in manual] == ["m"]


def test_run_uses_models_dir_and_cache_and_skips_manual(tmp_path, capsys):
    cache = tmp_path / "cache dir"
    cache.mkdir()
    (cache / "a.safetensors").write_bytes(b"12345")
    (cache / "b.safetensors").write_bytes(b"123")
    (cache / "m.safetensors").write_bytes(b"1234567")  # even when cached, a manual entry is left to the user
    models = tmp_path / "my models"
    failed = fm.run(tiny_manifest(), ["g1", "g2"], str(models), str(tmp_path / "staging"), str(cache),
                    download=no_download)
    assert failed == []
    assert (models / "checkpoints" / "a.safetensors").read_bytes() == b"12345"
    assert (models / "vae" / "b.safetensors").read_bytes() == b"123"
    assert not (models / "clip_vision" / "m.safetensors").exists()
    out = capsys.readouterr().out
    assert "manual step" in out and "Ask the owner" in out
    assert str(models / "clip_vision" / "m.safetensors") in out
    assert "2 model files, 0.0 GB" in out  # totals exclude the manual entry


def test_main_models_dir_without_stack(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fm, "load_manifest", tiny_manifest)
    cache = tmp_path / "c"
    cache.mkdir()
    (cache / "a.safetensors").write_bytes(b"12345")
    models = tmp_path / "m dir"
    assert fm.main(["--models-dir", str(models), "--groups", "g1", "--local-cache", str(cache)]) == 0
    assert (models / "checkpoints" / "a.safetensors").is_file()


def test_main_unknown_group_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fm, "load_manifest", tiny_manifest)
    assert fm.main(["--models-dir", str(tmp_path), "--groups", "nope"]) == 2
    assert "nope" in capsys.readouterr().err


def test_main_needs_stack_or_models_dir(monkeypatch):
    monkeypatch.setattr(fm, "load_manifest", tiny_manifest)
    with pytest.raises(SystemExit):
        fm.main(["--groups", "g1"])


def test_main_stack_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(fm, "load_manifest", tiny_manifest)
    cache = tmp_path / "c"
    cache.mkdir()
    (cache / "a.safetensors").write_bytes(b"12345")
    stack = tmp_path / "stack dir"
    assert fm.main(["--stack", str(stack), "--groups", "g1", "--local-cache", str(cache)]) == 0
    assert (stack / "models" / "checkpoints" / "a.safetensors").is_file()
