"""fetch_models.py: --models-dir, unknown groups, manual entries (never downloaded)."""
from pathlib import Path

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


# ------------------------------------------------------------ sha256
GOOD_SHA = "5994471abb01112afcc18159f6cc74b4f511b99806da59b3caf5a9c173cacfc5"  # of b"12345"


def hashed_manifest(sha=GOOD_SHA):
    m = tiny_manifest()
    m["models"][0]["sha256"] = sha
    return m


def fake_download(content, calls):
    def download(repo_id, filename, local_dir):
        calls.append(filename)
        p = Path(local_dir) / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        return str(p)
    return download


def test_a_download_with_the_right_size_but_wrong_hash_fails_and_is_not_installed(tmp_path, capsys):
    models, calls = tmp_path / "m", []
    failed = fm.run(hashed_manifest(), ["g1"], str(models), str(tmp_path / "s"), download=fake_download(b"54321", calls))
    assert failed == ["a.safetensors"] and calls == ["a.safetensors"]
    assert not (models / "checkpoints" / "a.safetensors").exists()  # else the next run would skip it by size
    assert "SHA-256" in capsys.readouterr().out


@pytest.mark.parametrize("sha", [GOOD_SHA, GOOD_SHA.upper()])
def test_a_download_with_the_right_hash_is_installed(tmp_path, sha):
    models, calls = tmp_path / "m", []
    assert fm.run(hashed_manifest(sha), ["g1"], str(models), str(tmp_path / "s"),
                  download=fake_download(b"12345", calls)) == []
    assert (models / "checkpoints" / "a.safetensors").read_bytes() == b"12345"


def test_a_cached_file_with_a_wrong_hash_is_left_alone_and_downloaded_instead(tmp_path):
    cache, models, calls = tmp_path / "c", tmp_path / "m", []
    cache.mkdir()
    (cache / "a.safetensors").write_bytes(b"54321")
    assert fm.run(hashed_manifest(), ["g1"], str(models), str(tmp_path / "s"), str(cache),
                  download=fake_download(b"12345", calls)) == []
    assert calls == ["a.safetensors"]
    assert (models / "checkpoints" / "a.safetensors").read_bytes() == b"12345"
    assert (cache / "a.safetensors").read_bytes() == b"54321"


def test_a_download_with_the_wrong_size_fails_and_is_not_installed(tmp_path, capsys):
    models, calls = tmp_path / "m", []
    assert fm.run(tiny_manifest(), ["g1"], str(models), str(tmp_path / "s"),
                  download=fake_download(b"1", calls)) == ["a.safetensors"]
    assert not (models / "checkpoints" / "a.safetensors").exists()
    assert "size 1 != expected 5" in capsys.readouterr().out
