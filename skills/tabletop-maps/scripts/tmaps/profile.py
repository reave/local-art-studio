"""Per-user profile for tabletop-maps (stdlib only).

Same conventions as local-ai-art's lart_profile, kept as a small copy so each skill ships alone: the profile
is ``tabletop-maps.json`` in ``$LOCAL_ART_STUDIO_HOME`` or ``~/.claude/local-art-studio``, written as UTF-8
without a BOM, atomically, and read BOM-tolerantly (PowerShell 5.1 adds a BOM).

Keys: ``python`` (the interpreter that runs tabletop.py), ``art_skill_dir`` (the local-ai-art folder, or null),
``blender`` (path to blender.exe for the 3D commands, or null: then PATH and the standard install folders are tried),
``gltf_transform`` (optional, not in the example: a path to the gltf-transform command for ``optimise``, tried after PATH),
``default_grid`` (``{type, px}``), ``platforms`` (export targets), ``style_defaults`` (``{"tabletop-map": model id, "tabletop-map-loras": [LoRA specs], "tabletop-map-negative": negative prompt}``),
``rules`` (standing rules in the user's own words).
"""
import json
import os
import tempfile
from pathlib import Path

NAME = "tabletop-maps"

DEFAULTS = {
    "python": None,
    "art_skill_dir": None,
    "blender": None,
    "default_grid": {"type": "square", "px": 70},
    "platforms": [],
    "style_defaults": {"tabletop-map": "sdxl_base", "tabletop-map-loras": []},
    "rules": [],
}


def profile_dir() -> Path:
    env = os.environ.get("LOCAL_ART_STUDIO_HOME")
    if env:
        return Path(env)
    return Path.home() / ".claude" / "local-art-studio"


def profile_path(name: str = NAME) -> Path:
    return profile_dir() / f"{name}.json"


def read_json(path: Path) -> dict:
    """Any profile file, BOM-tolerant. Raises OSError or ValueError when it is missing or not JSON."""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load() -> dict:
    """This skill's profile, or {} when there is none yet."""
    path = profile_path()
    return read_json(path) if path.is_file() else {}


def save(data: dict) -> Path:
    path = profile_path()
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
