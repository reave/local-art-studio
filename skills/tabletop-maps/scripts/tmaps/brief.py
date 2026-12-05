"""The map brief: local-ai-art's brief format (references/brief-format.md in that skill) plus map fields.

A brief is a ``.json`` file (one object) or a ``.md`` file with ``key: value`` front matter between two ``---``
lines (the text after the second ``---`` is ``notes``). Extra fields over local-ai-art's:

  place, mood         text
  scale               text like "5 ft" (one cell), default "5 ft"
  encounter           {cover, chokepoints, elevation}, each a text or a list of texts
  platforms           list of foundry | roll20 | talespire | generic
  grid                {type, px} (and optionally offset); missing -> the profile's default_grid
  size                {cols, rows} in CELLS (local-ai-art's "WxH" pixels is not accepted here)
  levels              whole number, default 1
  kind                dungeon | cave | outdoor | building | district
  commercial          true or false, default TRUE for tabletop (constraint C4)

``use`` is "tabletop-map" (the default). Unknown keys are kept and ignored, as in local-ai-art.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import profile
from .grid import GRID_TYPES, OFFSETS

KINDS = ("dungeon", "cave", "outdoor", "building", "district")
PLATFORMS = ("foundry", "roll20", "talespire", "generic")
ENCOUNTER_KEYS = ("cover", "chokepoints", "elevation")
TEXT_KEYS = ("subject", "place", "mood", "style", "scale", "notes", "use")
USE = "tabletop-map"
DEFAULT_SCALE = "5 ft"
_SCALE_RE = re.compile(r"^\d+(\.\d+)?\s*(ft|m)$")


class BriefError(ValueError):
    """A brief that cannot be used. ``problems`` is the list of messages, each naming its field."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _scalar(key: str, text: str):
    """Front-matter value: JSON when it parses (lists, objects, true, 12), else the text. Text fields stay text."""
    text = text.strip()
    if key in TEXT_KEYS and not text.startswith('"'):
        return text
    try:
        return json.loads(text)
    except ValueError:
        return text


def parse(path) -> dict:
    """Read a brief file into a dict, without validating it. Raises BriefError when it cannot be read."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise BriefError([f"{path}: cannot read the brief ({e.strerror or e})"]) from None
    except UnicodeDecodeError:
        raise BriefError([f"{path}: the brief is not UTF-8 text"]) from None
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except ValueError as e:
            raise BriefError([f"{path.name}: not valid JSON ({e})"]) from None
        if not isinstance(data, dict):
            raise BriefError([f"{path.name}: a JSON brief must be one object"])
        return data
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise BriefError([f"{path.name}: a Markdown brief must start with a --- front matter line"])
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise BriefError([f"{path.name}: the front matter has no closing --- line"]) from None
    data = {}
    for n, line in enumerate(lines[1:end], start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep or not key.strip():
            raise BriefError([f"{path.name} line {n}: expected 'key: value'"])
        data[key.strip()] = _scalar(key.strip(), value)
    body = "\n".join(lines[end + 1:]).strip()
    if body:
        first = data.get("notes")
        data["notes"] = f"{first}\n{body}" if isinstance(first, str) and first else body
    return data


def _default_grid() -> dict:
    g = profile.load().get("default_grid")
    if isinstance(g, dict) and g.get("type") in GRID_TYPES and _is_int(g.get("px")) and g["px"] >= 1:
        return {"type": g["type"], "px": g["px"]}
    return dict(profile.DEFAULTS["default_grid"])


def _text(data: dict, key: str, problems: list, required: bool = False) -> None:
    v = data.get(key)
    if v is None:
        if required:
            problems.append(f"/{key}: required")
    elif not isinstance(v, str) or not v.strip():
        problems.append(f"/{key}: must be non-empty text")


def validate(data: dict) -> list[str]:
    """Problems in an already-defaulted brief dict; each message starts with its field as /pointer."""
    p: list[str] = []
    _text(data, "subject", p, required=True)
    for key in ("place", "mood", "style", "notes"):
        _text(data, key, p)
    if data.get("use") != USE:
        p.append(f"/use: must be '{USE}' for a map brief, got {data.get('use')!r}")
    scale = data.get("scale")
    if not isinstance(scale, str) or not _SCALE_RE.match(scale.strip()):
        p.append(f"/scale: must look like '5 ft' (a number and ft or m), got {scale!r}")
    refs = data.get("references")
    if refs is not None and not (isinstance(refs, list) and all(isinstance(r, str) and r for r in refs)):
        p.append("/references: must be a list of paths")
    loras = data.get("loras")
    if loras is not None:
        if not isinstance(loras, list):
            p.append("/loras: must be a list of {name, strength} objects")
        else:
            for i, item in enumerate(loras):
                if not (isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]):
                    p.append(f"/loras/{i}: must be an object with a name")
                elif "strength" in item and (isinstance(item["strength"], bool)
                                             or not isinstance(item["strength"], (int, float))):
                    p.append(f"/loras/{i}/strength: must be a number")
    enc = data.get("encounter")
    if enc is not None:
        if not isinstance(enc, dict):
            p.append("/encounter: must be an object {cover, chokepoints, elevation}")
        else:
            for k, v in enc.items():
                if k not in ENCOUNTER_KEYS:
                    p.append(f"/encounter/{k}: unknown key (use {', '.join(ENCOUNTER_KEYS)})")
                elif not (isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))):
                    p.append(f"/encounter/{k}: must be text or a list of texts")
    plats = data.get("platforms")
    if plats is not None:
        if not isinstance(plats, list):
            p.append(f"/platforms: must be a list of {'|'.join(PLATFORMS)}")
        else:
            for i, v in enumerate(plats):
                if v not in PLATFORMS:
                    p.append(f"/platforms/{i}: {v!r} is not one of {', '.join(PLATFORMS)}")
    grid = data.get("grid")
    if not isinstance(grid, dict):
        p.append("/grid: must be an object {type, px}")
    else:
        if grid.get("type") not in GRID_TYPES:
            p.append(f"/grid/type: must be one of {', '.join(GRID_TYPES)}, got {grid.get('type')!r}")
        if not _is_int(grid.get("px")) or grid["px"] < 1:
            p.append(f"/grid/px: must be a whole number of pixels, at least 1, got {grid.get('px')!r}")
        if "offset" in grid and grid["offset"] not in OFFSETS:
            p.append(f"/grid/offset: must be 'odd' or 'even', got {grid['offset']!r}")
    size = data.get("size")
    if isinstance(size, dict):
        for k in ("cols", "rows"):
            if not _is_int(size.get(k)) or size[k] < 1:
                p.append(f"/size/{k}: must be a whole number of cells, at least 1, got {size.get(k)!r}")
    elif size is None:
        p.append("/size: required, as {cols, rows} in cells")
    else:
        p.append("/size: must be {cols, rows} in cells, not pixels")
    lv = data.get("levels")
    if not _is_int(lv) or lv < 1:
        p.append(f"/levels: must be a whole number, at least 1, got {lv!r}")
    kind = data.get("kind")
    if kind is not None and kind not in KINDS:
        p.append(f"/kind: must be one of {', '.join(KINDS)}, got {kind!r}")
    if not isinstance(data.get("commercial"), bool):
        p.append(f"/commercial: must be true or false, got {data.get('commercial')!r}")
    if "transparent" in data and not isinstance(data["transparent"], bool):
        p.append("/transparent: must be true or false")
    return p


def apply_defaults(data: dict, base: Path | None = None) -> dict:
    """A copy with the defaults filled in and ``references`` resolved against the brief's folder."""
    out = dict(data)
    out.setdefault("use", USE)
    out.setdefault("scale", DEFAULT_SCALE)
    out.setdefault("levels", 1)
    out.setdefault("commercial", True)
    if out.get("grid") is None:
        out["grid"] = _default_grid()
    if base is not None and isinstance(out.get("references"), list):
        out["references"] = [str(base / r) if isinstance(r, str) and r and not Path(r).is_absolute() else r
                             for r in out["references"]]
    return out


def load_brief(path) -> dict:
    """The validated brief with defaults applied. Raises BriefError listing every problem."""
    path = Path(path)
    data = apply_defaults(parse(path), path.resolve().parent)
    problems = validate(data)
    if problems:
        raise BriefError(problems)
    return data


def check(path) -> list[str]:
    """Every problem with the brief file at ``path`` (empty when it is fine)."""
    try:
        load_brief(path)
    except BriefError as e:
        return e.problems
    return []
