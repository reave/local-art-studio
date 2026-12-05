"""Independent readers for the export formats, used to check a round trip (writer, then reader, then compare).

These parse the raw JSON by the documented field names (references/formats.md) and share no code with the writers
in ``tmaps.export``, so a writer bug is not mirrored here. Everything comes back in pixel space.
"""
from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

# Foundry constants as documented for v14 (CONST.WALL_DOOR_TYPES, WALL_DOOR_STATES, EDGE_SENSE_TYPES)
FOUNDRY_DOOR = {0: "none", 1: "door", 2: "secret"}
FOUNDRY_DS = {0: "closed", 1: "open", 2: "locked"}
FOUNDRY_SENSE = {0: "none", 10: "limited", 20: "normal", 30: "proximity", 40: "distance"}


def _load(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _png_size(head: bytes):
    if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        return struct.unpack(">II", head[16:24])
    return None


def read_uvtt(path) -> dict:
    """A .dd2vtt / .uvtt file as ``{px, origin, size_px, walls, object_walls, portals, lights, environment,
    image_format, image_size, format}``.

    walls / object_walls: ``[{a, b}]`` segments from the ``line_of_sight`` / ``objects_line_of_sight`` polylines.
    portals: ``[{a, b, position, rotation, closed, freestanding}]``. lights: ``[{x, y, radius_px, intensity, color}]``
    with ``color`` as ``#rrggbb``. ``image_size`` is read from the PNG header (None for another format).
    """
    d = _load(path)
    res = d["resolution"]
    ppg = res["pixels_per_grid"]
    ox, oy = res["map_origin"]["x"], res["map_origin"]["y"]

    def px(p):
        return [(p["x"] - ox) * ppg, (p["y"] - oy) * ppg]

    def segments(polylines):
        out = []
        for line in polylines or []:
            for p, q in zip(line, line[1:]):
                out.append({"a": px(p), "b": px(q)})
        return out

    image = d.get("image") or ""
    head = base64.b64decode(image[:64]) if image else b""
    fmt = "png" if head[:4] == b"\x89PNG" else ("webp" if head[:4] == b"RIFF" else ("jpeg" if head[:3] == b"\xff\xd8\xff" else None))
    return {
        "format": d.get("format"),
        "px": ppg,
        "origin": (ox, oy),
        "size_px": (res["map_size"]["x"] * ppg, res["map_size"]["y"] * ppg),
        "walls": segments(d.get("line_of_sight")),
        "object_walls": segments(d.get("objects_line_of_sight")),
        "portals": [{"a": px(pt["bounds"][0]), "b": px(pt["bounds"][1]), "position": px(pt["position"]),
                     "rotation": pt.get("rotation"), "closed": pt["closed"], "freestanding": pt.get("freestanding")}
                    for pt in d.get("portals") or []],
        "lights": [{"x": px(lt["position"])[0], "y": px(lt["position"])[1], "radius_px": lt["range"] * ppg,
                    "intensity": lt.get("intensity"), "color": "#" + lt["color"][2:].lower(),
                    "shadows": lt.get("shadows")} for lt in d.get("lights") or []],
        "environment": d.get("environment"),
        "image_format": fmt,
        "image_size": _png_size(head) if fmt == "png" else None,
        "has_image": bool(image),
    }


def uvtt_image_bytes(path) -> bytes:
    """The whole decoded ``image`` of a UVTT file (small files only)."""
    return base64.b64decode(_load(path)["image"])


def read_foundry(path) -> dict:
    """A Foundry scene JSON as ``{name, width, height, padding, grid, background, walls, lights, tiles, core_version}``.

    walls: ``[{a, b, door, ds, sight, light, sound, move, threshold, levels}]`` with the enum values named (door: none/door/secret;
    ds: closed/open/locked; senses: none/limited/normal/proximity/distance; move: none/normal). lights:
    ``[{x, y, radius_px, bright_px, color, alpha}]``, radii converted from scene distance units to pixels.
    ``background`` is the first level's background (v14), else the scene's own (older versions).
    """
    d = _load(path)
    g = d["grid"]
    size, dist = g["size"], g.get("distance") or 1
    sx, sy = d.get("shiftX", 0) or 0, d.get("shiftY", 0) or 0
    if d.get("padding"):
        raise ValueError("read_foundry handles padding 0 scenes only")
    levels = d.get("levels") or []
    background = None
    if levels and isinstance(levels[0].get("background"), dict):
        background = levels[0]["background"].get("src")
    if background is None and isinstance(d.get("background"), dict):
        background = d["background"].get("src")
    walls = []
    for w in d.get("walls") or []:
        x0, y0, x1, y1 = w["c"]
        walls.append({"a": [x0 - sx, y0 - sy], "b": [x1 - sx, y1 - sy],
                      "door": FOUNDRY_DOOR[w.get("door", 0)], "ds": FOUNDRY_DS[w.get("ds", 0)],
                      "sight": FOUNDRY_SENSE[w.get("sight", 20)], "light": FOUNDRY_SENSE[w.get("light", 20)],
                      "sound": FOUNDRY_SENSE[w.get("sound", 20)],
                      "move": {0: "none", 20: "normal"}[w.get("move", 20)],
                      "threshold": w.get("threshold"), "levels": w.get("levels")})
    lights = []
    for lt in d.get("lights") or []:
        cfg = lt.get("config") or {}
        lights.append({"x": lt["x"] - sx, "y": lt["y"] - sy,
                       "radius_px": cfg.get("dim", 0) / dist * size, "bright_px": cfg.get("bright", 0) / dist * size,
                       "color": cfg.get("color"), "alpha": cfg.get("alpha"), "levels": lt.get("levels")})
    return {"name": d.get("name"), "width": d.get("width"), "height": d.get("height"), "padding": d.get("padding"),
            "grid": {"type": g["type"], "size": size, "distance": g.get("distance"), "units": g.get("units")},
            "background": background, "levels": [lv.get("_id") for lv in levels],
            "walls": walls, "lights": lights, "tiles": d.get("tiles") or [],
            "core_version": (d.get("_stats") or {}).get("coreVersion")}
