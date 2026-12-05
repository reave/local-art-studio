import json

import lart_profile

SKILL = "local-ai-art"


def _home(tmp_path, monkeypatch, name="home"):
    home = tmp_path / name
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(home))
    return home


def _skill_with_models(tmp_path):
    skill = tmp_path / "skill"
    (skill / "assets").mkdir(parents=True)
    (skill / "assets" / "models.json").write_text(json.dumps({"models": [
        {"id": "noobai", "dest": "checkpoints/NoobAI-XL-v1.1.safetensors"},
        {"id": "wan-high", "dest": "diffusion_models/wan_high.safetensors"},
    ]}), encoding="utf-8")
    return skill


def test_env_override(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    assert lart_profile.profile_dir() == home
    assert lart_profile.profile_path(SKILL) == home / "local-ai-art.json"


def test_default_dir_without_env(monkeypatch):
    monkeypatch.delenv("LOCAL_ART_STUDIO_HOME", raising=False)
    d = lart_profile.profile_dir()
    assert d.name == "local-art-studio" and d.parent.name == ".claude"


def test_missing_returns_empty(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    assert lart_profile.load(SKILL) == {}
    assert lart_profile.load(SKILL, tmp_path / "nope.json") == {}


def test_bom_tolerated(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    home.mkdir()
    (home / "local-ai-art.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"tier": "full"}).encode())
    assert lart_profile.load(SKILL) == {"tier": "full"}


def test_migrates_legacy_once(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    skill = _skill_with_models(tmp_path)
    stack = tmp_path / "stack"
    (stack / "models" / "checkpoints").mkdir(parents=True)
    (stack / "models" / "checkpoints" / "NoobAI-XL-v1.1.safetensors").write_bytes(b"x")
    legacy = skill / "config.json"
    legacy.write_text(json.dumps({"stack_dir": str(stack), "tier": "full"}), encoding="utf-8")

    p = lart_profile.load(SKILL, legacy)
    assert p["tier"] == "full"
    assert p["licenses_accepted"] == {"noobai": "migrated"}
    assert p["migrated_from"] == str(legacy)
    assert p["skill_dir"] == str(skill)
    assert (home / "local-ai-art.json").exists()

    legacy.write_text(json.dumps({"stack_dir": str(stack), "tier": "images"}), encoding="utf-8")
    assert lart_profile.load(SKILL, legacy)["tier"] == "full"


def test_migration_honours_models_dir(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    skill = _skill_with_models(tmp_path)
    md = tmp_path / "elsewhere"
    (md / "diffusion_models").mkdir(parents=True)
    (md / "diffusion_models" / "wan_high.safetensors").write_bytes(b"x")
    legacy = skill / "config.json"
    legacy.write_text(json.dumps({"stack_dir": str(tmp_path / "stack"), "models_dir": str(md)}), encoding="utf-8")
    assert lart_profile.load(SKILL, legacy)["licenses_accepted"] == {"wan-high": "migrated"}


def test_migration_without_models_json(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    legacy = tmp_path / "config.json"
    legacy.write_text(json.dumps({"stack_dir": str(tmp_path / "s")}), encoding="utf-8")
    p = lart_profile.load(SKILL, legacy)
    assert p["licenses_accepted"] == {}
    assert p["skill_dir"] == str(tmp_path)


def test_existing_profile_wins_over_legacy(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    lart_profile.save(SKILL, {"tier": "images", "licenses_accepted": {"a": "2026-01-01"}})
    legacy = tmp_path / "config.json"
    legacy.write_text(json.dumps({"tier": "full"}), encoding="utf-8")
    p = lart_profile.load(SKILL, legacy)
    assert p == {"tier": "images", "licenses_accepted": {"a": "2026-01-01"}}


def test_save_atomic_no_bom(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    path = lart_profile.save(SKILL, {"tier": "full", "name": "caf\u00e9"})
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert json.loads(raw.decode("utf-8"))["name"] == "caf\u00e9"
    assert list(home.glob("*.tmp")) == []
    assert [p.name for p in home.iterdir()] == ["local-ai-art.json"]


def test_space_in_path(tmp_path, monkeypatch):
    home = tmp_path / "C Users" / "First Last" / "store"
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(home))
    lart_profile.save(SKILL, {"stack_dir": "D:/Art/Wallpaper Engine/x"})
    assert lart_profile.load(SKILL)["stack_dir"] == "D:/Art/Wallpaper Engine/x"


# ---------------------------------------------------------------- legacy sources (upgrading from the zip)
def _old_zip_install(tmp_path, monkeypatch, config=None):
    """A fake home with the old zip skill folder ~/.claude/skills/local-ai-art holding a config.json."""
    home = tmp_path / "user home"
    old = home / ".claude" / "skills" / SKILL
    old.mkdir(parents=True)
    if config is not None:
        (old / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(lart_profile, "user_home", lambda: home)
    return old


def test_find_legacy_prefers_the_skills_own_config(tmp_path, monkeypatch):
    _old_zip_install(tmp_path, monkeypatch, {"stack_dir": "old zip"})
    plugin = tmp_path / "plugin cache" / "1.0.0" / "skills" / SKILL
    plugin.mkdir(parents=True)
    (plugin / "config.json").write_text("{}", encoding="utf-8")
    assert lart_profile.find_legacy(plugin, SKILL) == plugin / "config.json"


def test_find_legacy_falls_back_to_the_old_zip_folder(tmp_path, monkeypatch):
    old = _old_zip_install(tmp_path, monkeypatch, {"stack_dir": "old zip"})
    plugin = tmp_path / "plugin cache" / "1.0.0" / "skills" / SKILL
    plugin.mkdir(parents=True)
    assert lart_profile.find_legacy(plugin, SKILL) == old / "config.json"


def test_find_legacy_none_when_nothing_or_same_folder(tmp_path, monkeypatch):
    old = _old_zip_install(tmp_path, monkeypatch)  # no config.json anywhere
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    assert lart_profile.find_legacy(plugin, SKILL) is None
    assert lart_profile.find_legacy(old, SKILL) is None  # this skill IS the old folder, with no config.json


def test_plugin_copy_migrates_the_old_zip_config(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    stack = tmp_path / "stack"
    (stack / "models" / "checkpoints").mkdir(parents=True)
    (stack / "models" / "checkpoints" / "NoobAI-XL-v1.1.safetensors").write_bytes(b"x")
    old = _old_zip_install(tmp_path, monkeypatch, {"stack_dir": str(stack), "tier": "full", "port": 8190})
    (old / "assets").mkdir()
    (old / "assets" / "models.json").write_text(json.dumps({"models": [
        {"id": "noobai", "dest": "checkpoints/NoobAI-XL-v1.1.safetensors"}]}), encoding="utf-8")
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    p = lart_profile.load(SKILL, lart_profile.find_legacy(plugin, SKILL))
    assert p["port"] == 8190 and p["tier"] == "full"
    assert p["licenses_accepted"] == {"noobai": "migrated"}
    assert p["migrated_from"] == str(old / "config.json")
    assert (home / "local-ai-art.json").is_file()
