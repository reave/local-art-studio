"""The ``glb`` target: the layout and its painted maps as a textured glTF binary (``map.glb``) plus a manifest.

One file per level (``map-<level id>.glb``, or ``map.glb`` for a one-level layout), one file with every level for
``--level all``, or the one level named. ``manifest.json`` has the same shape as the generic package's (``files``
with size and sha256, ``models`` with the licence status of every model behind the art) plus the scene facts.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .. import artcommon, gltf, mesh3d
from . import ExportError, file_record, find_level, is_roof_source, level_stems
from .generic import MANIFEST_VERSION, _json_bytes, model_licences

ALL_LEVELS = "all"


def _jobs(lay, level_id) -> tuple[list[tuple[str, list[str]]], list[str]]:
    """[(file name, [level ids])] and notes for the chosen levels."""
    stems = level_stems(lay)
    notes: list[str] = []
    if level_id == ALL_LEVELS:
        ids = [lv["id"] for lv in lay.levels if not is_roof_source(lay, lv)] or [lv["id"] for lv in lay.levels]
        skipped = [lv["id"] for lv in lay.levels if lv["id"] not in ids]
        notes += [f"note: level {i} is a roof layer source, not a playable level; skipped (its roof layers are "
                  "the roof nodes; --level " + f"{i} exports it)" for i in skipped]
        return [("map.glb", ids)], notes
    if level_id is not None:
        lv = find_level(lay, level_id)
        return [(f"map{stems[lv['id']]}.glb", [lv["id"]])], notes
    jobs = []
    for lv in lay.levels:
        if is_roof_source(lay, lv) and len(lay.levels) > 1:
            notes.append(f"note: level {lv['id']} is a roof layer source, not a playable level; skipped "
                         f"(its roof layers are the roof nodes of the level below; --level {lv['id']} exports it)")
            continue
        jobs.append((f"map{stems[lv['id']]}.glb", [lv["id"]]))
    return jobs, notes


def write_scene_file(lay, base_dir, out: Path, name: str, ids) -> tuple[list[str], dict, "mesh3d.Scene"]:
    """Build the scene of ``ids`` (levels stacked in one file) and write it as ``out/name``.
    Returns (notes, {texture_px, texture_scale}, scene). The generic package and the glb target both use this."""
    try:
        scene = mesh3d.build_scene_full(lay, levels=list(ids), base_dir=base_dir)
    except mesh3d.SceneError as e:
        raise ExportError(str(e)) from None
    info = gltf.write_glb(scene.nodes, scene.materials, Path(out) / name)
    notes = list(scene.notes)
    if info.texture_scale < 1.0:
        notes.append(f"note: {name}: the painted map was downscaled to {info.texture_px} px on its longest side "
                     f"(factor {info.texture_scale:.4f}) so viewers accept it; UVs are unchanged")
    return notes, {"texture_px": info.texture_px, "texture_scale": info.texture_scale}, scene


def write_glb_package(lay, layout_path, out: Path, level_id=None, work=None) -> list[str]:
    """Write the GLB file(s) and ``manifest.json`` into ``out`` (a staging folder). Returns notes."""
    out = Path(out)
    jobs, notes = _jobs(lay, level_id)
    if not jobs:
        raise ExportError("no level to export")
    base = Path(layout_path).resolve().parent
    files_info, levels = {}, []
    for name, ids in jobs:
        more, files_info[name], scene = write_scene_file(lay, base, out, name, ids)
        notes += more
        levels += [dict(lv, file=name) for lv in scene.levels]
    names = {lv["id"]: lv for lv in lay.levels}
    g = lay.grid
    files = {p.relative_to(out).as_posix(): file_record(p) for p in sorted(out.rglob("*")) if p.is_file()}
    manifest = {
        "version": MANIFEST_VERSION,
        "format": "glb",
        "name": lay.name,
        "units": "metres, Y up; the map's top-left corner is the origin, +Z runs down the image",
        "grid": {"type": g.type, "px": g.px, "cols": g.cols, "rows": g.rows, "offset": g.offset},
        "size_px": list(g.size_px),
        "levels": [{"id": lv["id"], "name": names[lv["id"]].get("name"),
                    "elevation_ft": names[lv["id"]].get("elevation_ft"), "y_m": round(lv["y_m"], 6),
                    "art": lv["art"], "file": lv["file"]} for lv in levels],
        "textures": files_info,
        "files": files,
        "models": model_licences(lay.data),
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    artcommon.write_bytes_atomic(out / "manifest.json", _json_bytes(manifest))
    return notes
