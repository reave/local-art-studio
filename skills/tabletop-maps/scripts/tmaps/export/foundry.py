"""Foundry VTT v14 scene export (JSON for a scene's "Import Data"). Field names, enum values and sources:
references/formats.md.

The scene has padding 0, so scene coordinates are image pixels and nothing is offset. v14 keeps the background on
a Level; the scene has one level, ``defaultLevel0000``, and every wall and light belongs to it.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

from . import ExportError, export_walls, find_level, is_roof_source

CORE_VERSION = "14.370"      # the Foundry build these field names and values were checked against
LEVEL_ID = "defaultLevel0000"
GRID_MIN_SIZE = 20
DISTANCE = 5
UNITS = "ft"
TILE_FADE = 1                # a member of a tile's occlusion.modes: the whole tile fades over a token under it
ROOF_ELEVATION = 10          # scene units (feet): one storey, above tokens on the floor
VIDEO_SUFFIXES = {".webm", ".mp4", ".m4v"}
ALPHA_PER_INTENSITY = 0.5   # Foundry's default light alpha is 0.5; intensity 1 gives the default

# CONST.WALL_DOOR_TYPES, WALL_DOOR_STATES, EDGE_SENSE_TYPES (WALL_SENSE_TYPES), WALL_MOVEMENT_TYPES, EDGE_DIRECTIONS
DOOR_NONE, DOOR_DOOR, DOOR_SECRET = 0, 1, 2
DS_CLOSED, DS_OPEN = 0, 1
SENSE_NONE, SENSE_LIMITED, SENSE_NORMAL, SENSE_PROXIMITY = 0, 10, 20, 30
#: A window blocks sight, light and sound only beyond this distance (scene units, feet), as dd-import writes them
WINDOW_THRESHOLD = {"sight": 10, "light": 10, "sound": 10, "attenuation": True}
MOVE_NONE, MOVE_NORMAL = 0, 20
DIR_BOTH = 0

#: kind -> (door, sight, light, sound, move)
WALL_MAP = {
    "wall": (DOOR_NONE, SENSE_NORMAL, SENSE_NORMAL, SENSE_NORMAL, MOVE_NORMAL),
    "door": (DOOR_DOOR, SENSE_NORMAL, SENSE_NORMAL, SENSE_NORMAL, MOVE_NORMAL),
    "secret": (DOOR_SECRET, SENSE_NORMAL, SENSE_NORMAL, SENSE_NORMAL, MOVE_NORMAL),
    "window": (DOOR_NONE, SENSE_PROXIMITY, SENSE_PROXIMITY, SENSE_PROXIMITY, MOVE_NORMAL),
    "terrain": (DOOR_NONE, SENSE_LIMITED, SENSE_LIMITED, SENSE_NORMAL, MOVE_NORMAL),
}
_ID_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def doc_id(*parts) -> str:
    """A stable 16-character Foundry id from ``parts``."""
    n = int.from_bytes(hashlib.sha256("\x1f".join(map(str, parts)).encode("utf-8")).digest(), "big")
    out = []
    for _ in range(16):
        n, r = divmod(n, len(_ID_CHARS))
        out.append(_ID_CHARS[r])
    return "".join(out)


def _int(v: float) -> int:
    """Whole pixels, halves rounded up (Foundry v14 wall ends and light positions are integers)."""
    return int(math.floor(v + 0.5))


def scene_name(layout, level: dict) -> str:
    return layout.name if len(layout.levels) <= 1 else f"{layout.name} - {level['name']}"


def level_layers(layout, level: dict) -> list[dict]:
    """The roof and animation layers that belong on this level's scene. Roofs made from a roof level cap the
    building's top playable level; a roof level exported by itself has none (its map already shows them)."""
    art = layout.data.get("art")
    layers = [ly for ly in (art.get("layers") if isinstance(art, dict) else None) or [] if isinstance(ly, dict)]
    if not layers or is_roof_source(layout, level):
        return []
    playable = [lv for lv in layout.levels if not is_roof_source(layout, lv)]
    ids = {lv["id"] for lv in playable}
    top = max(playable, key=lambda lv: (lv.get("elevation_ft") or 0, layout.levels.index(lv)))["id"]
    return [ly for ly in layers
            if (ly.get("level") if ly.get("level") in ids else top if ly["kind"] == "roof" else playable[0]["id"])
            == level["id"]]


def to_tile(layout, level: dict, layer: dict, src: str, index: int) -> dict:
    """One layer as a v14 tile. In v14 ``x``, ``y`` is where the texture's anchor sits, so the anchor is written as
    (0, 0): the tile's top-left corner, as the layout records it."""
    roof = layer["kind"] == "roof"
    tile = {
        "_id": doc_id(layout.name, level["id"], "tile", index),
        "texture": {"src": src, "anchorX": 0, "anchorY": 0, "fit": "fill"},
        "x": _int(layer["x"]), "y": _int(layer["y"]),
        "width": _int(layer["w"]), "height": _int(layer["h"]),
        "elevation": ROOF_ELEVATION if roof else 0, "sort": index, "rotation": 0, "alpha": 1,
        "hidden": False, "locked": True,
        "occlusion": {"modes": [TILE_FADE] if roof else [], "alpha": 0},
        "restrictions": {"light": False, "weather": roof},
        "levels": [LEVEL_ID],
    }
    if Path(src).suffix.lower() in VIDEO_SUFFIXES:
        tile["video"] = {"loop": True, "autoplay": True, "volume": 0}
    return tile


def to_foundry(layout, art_rel_path: str, level, tiles=()) -> dict:
    """The scene document for one level; ``art_rel_path`` is the background image path as Foundry should see it, and
    ``tiles`` is [(layer, its file's path as Foundry should see it)]."""
    level = find_level(layout, level)
    grid = layout.grid
    if grid.px < GRID_MIN_SIZE:
        raise ExportError(f"Foundry needs a grid of at least {GRID_MIN_SIZE} px; this map's px is {grid.px}")
    w, h = grid.size_px
    px = float(grid.px)
    lid = level["id"]
    walls = []
    for i, wl in enumerate(export_walls(level, convert=lambda x, y: (_int(x), _int(y)))):
        door, sight, light, sound, move = WALL_MAP[wl["kind"]]
        doc = {
            "_id": doc_id(layout.name, lid, "wall", i),
            "c": [int(wl["a"][0]), int(wl["a"][1]), int(wl["b"][0]), int(wl["b"][1])],
            "light": light, "sight": sight, "sound": sound, "move": move,
            "door": door,
            "ds": DS_OPEN if (door != DOOR_NONE and wl.get("open")) else DS_CLOSED,
            "dir": DIR_BOTH,
            "levels": [LEVEL_ID],
        }
        if wl["kind"] == "window":
            doc["threshold"] = dict(WINDOW_THRESHOLD)
        walls.append(doc)
    lights = []
    for i, lt in enumerate(level.get("lights", [])):
        dim = lt["radius_px"] / px * DISTANCE
        lights.append({
            "_id": doc_id(layout.name, lid, "light", i),
            "x": _int(lt["x"]), "y": _int(lt["y"]), "elevation": 0,
            "walls": True, "vision": False, "hidden": False,
            "levels": [LEVEL_ID],
            "config": {"dim": round(dim, 4), "bright": round(dim / 2, 4), "color": lt["color"].lower(),
                       "alpha": round(ALPHA_PER_INTENSITY * lt["intensity"], 4), "angle": 360},
        })
    return {
        "name": scene_name(layout, level),
        "width": w, "height": h,
        "padding": 0, "shiftX": 0, "shiftY": 0,
        "grid": {"type": grid.foundry_type, "size": grid.px, "distance": DISTANCE, "units": UNITS},
        "initialLevel": LEVEL_ID,
        "levels": [{"_id": LEVEL_ID, "name": level["name"], "elevation": {"bottom": 0},
                    "background": {"src": art_rel_path}, "sort": 0}],
        "background": {"src": art_rel_path},      # pre-v14 shape, for older Foundry versions
        "tokenVision": True,
        "walls": walls,
        "lights": lights,
        "tiles": [to_tile(layout, level, ly, src, i) for i, (ly, src) in enumerate(tiles)],
        "_stats": {"coreVersion": CORE_VERSION},
    }


def write_foundry(layout, art_rel_path: str, level, out, place=None) -> list[str]:
    """Write the scene JSON atomically; returns notes for the user. ``place(path)`` copies a layer's file into the
    export and returns its path there, or None when the file does not exist; without it no tiles are written."""
    level = find_level(layout, level)
    notes, tiles = [], []
    for ly in level_layers(layout, level) if place else []:
        if ly.get("mask"):      # an opaque clip would hide the map around the water or lava
            notes.append(f"note: animated layer {ly['path']} has no transparency, so it is not in the Foundry scene; "
                         "run anim again with a .webm --out and ffmpeg installed")
            continue
        src = place(ly["path"])
        if src is None:
            notes.append(f"note: layer {ly['path']} not found; left out")
            continue
        tiles.append((ly, src))
    if tiles:
        notes.append(f"note: the Foundry scene uses {len(tiles)} roof or animation tile"
                     f"{'s' if len(tiles) != 1 else ''}: upload the layers folder next to the map image")
    doc = to_foundry(layout, art_rel_path, level, tiles)
    out = Path(out)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if layout.grid.type != "square" and any(
            any(abs(v - round(v)) > 1e-9 for v in (*w["a"], *w["b"])) for w in level.get("walls", [])):
        notes.append("note: Foundry stores whole-pixel wall ends; hex walls moved by up to 0.5 px")
    return notes
