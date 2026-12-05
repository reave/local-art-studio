"""Procedural layout generators: dungeon, cave, outdoor, building (multi-level) and district.

``generate(kind, brief, seed)`` returns a `Layout` with level "l0" only. Everything random comes from one
``random.Random(seed)`` passed down, so the same seed, brief and code give the same bytes from `layout.save`.
"""
from __future__ import annotations

import random
import re

from .. import layout as _layout
from ..grid import Grid
from ..walls import dedupe, walls_from_cells

KINDS = ("dungeon", "cave", "outdoor", "building", "district")


def _texts(v) -> list[str]:
    if v is None:
        return []
    items = [v] if isinstance(v, str) else list(v)
    return [t for t in items if isinstance(t, str) and t.strip()]


_NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), start=1)}
_ROOM_COUNT = re.compile(
    r"\b(" + "|".join(_NUMBERS) + r"|\d{1,2}|single)\s+(?:(?!(?:more|other|extra|last|next)\b)[a-z][a-z-]*\s+)?(?:rooms?|chambers?)\b", re.I)


def room_count(text: str) -> int | None:
    """The room count the text asks for (one to twelve, as a word or digits before "room(s)" or "chamber(s)", with
    at most one adjective between; "single room" is one), or None. The first match wins. "a room" sets no count."""
    for m in _ROOM_COUNT.finditer(text or ""):
        word = m.group(1).lower()
        n = 1 if word == "single" else _NUMBERS.get(word) or int(word)
        if 1 <= n <= 12:
            return n
    return None


def grid_of(brief: dict) -> Grid:
    g, size = brief["grid"], brief["size"]
    return Grid(g["type"], int(g["px"]), int(size["cols"]), int(size["rows"]), g.get("offset", "odd"))


def generate(kind: str, brief: dict, seed: int = 0, roof: bool = False, interiors: bool = False) -> _layout.Layout:
    """``roof`` (building only) adds a top "roof" level; ``interiors`` (district only) gives each building rooms."""
    if kind not in KINDS:
        raise ValueError(f"unsupported kind {kind!r}: generators exist for {', '.join(KINDS)}")
    from . import building, cave, district, dungeon, outdoor

    mod = {"dungeon": dungeon, "cave": cave, "outdoor": outdoor, "building": building, "district": district}[kind]
    grid = grid_of(brief)
    rng = random.Random(seed)
    enc = brief.get("encounter") or {}
    levels = brief.get("levels", 1)
    text = f"{brief.get('subject') or ''} {brief.get('mood') or ''} {brief.get('place') or ''}"
    opts = {
        "chokepoints": bool(_texts(enc.get("chokepoints"))),
        "cover": bool(_texts(enc.get("cover"))),
        "elevation": bool(_texts(enc.get("elevation"))),
        "levels": levels if isinstance(levels, int) and not isinstance(levels, bool) and levels >= 1 else 1,
        "roof": bool(roof),
        "interiors": bool(interiors),
        "text": text,
        "rooms": room_count(text) if kind in ("dungeon", "building") else None,
    }
    out = mod.generate(grid, rng, opts)
    place = brief.get("place")
    place = place.strip() if isinstance(place, str) and place.strip() else None
    if "levels" in out:  # the building builds its own levels
        level_list = out["levels"]
    else:
        walls = out.get("walls")
        if walls is None:
            walls = walls_from_cells(grid, out["cells"], out["legend"], _layout.materials())
            walls = dedupe(walls + out["doors"])
        level = {
            "id": "l0", "name": place or ("District" if kind == "district" else "Level 1"), "elevation_ft": 0,
            "cells": out["cells"], "walls": walls, "lights": out["lights"],
            "regions": out["regions"], "props": out.get("props", []),
        }
        if "heights" in out:
            level["heights"] = out["heights"]
        level_list = [level]
    meta = {"seed": int(seed), "generator": f"tabletop-maps gen {kind}", "brief": None, "created": None}
    if out.get("notes"):
        meta["notes"] = list(out["notes"])
    return _layout.Layout({
        "version": _layout.VERSION,
        "name": place or f"Generated {kind}",
        "grid": {"type": grid.type, "px": grid.px, "cols": grid.cols, "rows": grid.rows, "offset": grid.offset},
        "legend": out["legend"],
        "art": {"map": None, "layers": []},
        "meta": meta,
        "levels": level_list,
    })
