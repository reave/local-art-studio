"""Per-user profile store for local-art-studio skills (stdlib only).

Profiles live outside the repo, in ``$LOCAL_ART_STUDIO_HOME`` or
``~/.claude/local-art-studio``, one ``<skill>.json`` per skill. They are written
as UTF-8 without a BOM, atomically; readers accept a BOM (PowerShell 5.1 adds one).
"""
import json
import os
import tempfile
from pathlib import Path


def profile_dir() -> Path:
    env = os.environ.get("LOCAL_ART_STUDIO_HOME")
    if env:
        return Path(env)
    return Path.home() / ".claude" / "local-art-studio"


def profile_path(skill: str) -> Path:
    return profile_dir() / f"{skill}.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(skill: str, data: dict) -> Path:
    path = profile_path(skill)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.stem + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def user_home() -> Path:
    return Path.home()


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)  # follows junctions and symlinks
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def find_legacy(skill_dir, skill: str) -> Path | None:
    """The old config.json to migrate from, or None. First this skill's own folder; then the old zip install
    at ~/.claude/skills/<skill>, but only when that is a different folder: a user who installs the plugin
    keeps the zip copy there, and its config.json holds their settings."""
    own = Path(skill_dir) / "config.json"
    if own.is_file():
        return own
    old_dir = user_home() / ".claude" / "skills" / skill
    old = old_dir / "config.json"
    if old.is_file() and not _same_dir(old_dir, Path(skill_dir)):
        return old
    return None


def _installed_models(config: dict, models_json: Path) -> dict:
    """Map model id -> "migrated" for every model whose file already exists."""
    if not models_json.is_file():
        return {}
    if config.get("models_dir"):
        models_dir = Path(config["models_dir"])
    elif config.get("stack_dir"):
        models_dir = Path(config["stack_dir"]) / "models"
    else:
        return {}
    models = _read(models_json).get("models", [])
    return {m["id"]: "migrated" for m in models
            if m.get("id") and m.get("dest") and (models_dir / m["dest"]).is_file()}


def load(skill: str, legacy_config: Path | None = None) -> dict:
    path = profile_path(skill)
    if path.is_file():
        return _read(path)
    if legacy_config is not None and Path(legacy_config).is_file():
        legacy = Path(legacy_config)
        data = _read(legacy)
        data["skill_dir"] = str(legacy.parent)
        data["migrated_from"] = str(legacy)
        data["licenses_accepted"] = _installed_models(data, legacy.parent / "assets" / "models.json")
        save(skill, data)
        return data
    return {}
