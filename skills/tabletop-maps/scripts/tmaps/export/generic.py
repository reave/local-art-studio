"""The generic package: the map as lossless WebP and PNG, the layout, a .dd2vtt, a Foundry scene, the layer and prop
files, and manifest.json listing every file with the models (and their commercial status) that painted the map."""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .. import artcommon, profile
from . import ExportError, file_record, image_info, level_stems, open_rgb

MANIFEST_VERSION = 1
SCENE_FILE = "map.glb"
UNKNOWN = artcommon.UNKNOWN


def _json_bytes(data) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


class Placer:
    """Gives each source file one place in the package, under ``folder``. A path inside the layout's folder keeps
    its relative path (a leading ``props/`` is not doubled); one outside it (absolute or ``..``) goes under ``external/<hash of the source>/``. Two
    different sources never share a place: a clash (for example two names differing only in case) gets ``-2``."""

    def __init__(self, out: Path, base: Path):
        self.out, self.base = out, base
        self.by_source: dict = {}
        self.taken: dict = {}

    def place(self, folder: str, path_text: str) -> str | None:
        """Copy the file into the package and return its package path, or None when it does not exist."""
        src = Path(path_text)
        src = src if src.is_absolute() else self.base / src
        if not src.is_file():
            return None
        key = str(src.resolve()).lower()
        if (folder, key) in self.by_source:
            return self.by_source[(folder, key)]
        p = PurePosixPath(str(path_text).replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts or (p.parts and p.parts[0].endswith(":")) or not p.parts:
            digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
            rel = f"{folder}/external/{digest}/{p.name or 'file'}"
        else:
            parts = p.parts
            if folder == "props" and len(parts) > 1 and parts[0].lower() == "props":
                parts = parts[1:]          # a layout's own props\ folder is the package's props\ folder, not a second one
            rel = f"{folder}/{PurePosixPath(*parts).as_posix()}"
        stem, dot, ext = rel.rpartition(".") if "." in PurePosixPath(rel).name else (rel, "", "")
        n = 1
        while rel.lower() in self.taken:
            n += 1
            rel = f"{stem}-{n}{dot}{ext}"
        self.taken[rel.lower()] = key
        self.by_source[(folder, key)] = rel
        dest = self.out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        return rel


# ---- model licences ----------------------------------------------------------------------------

def _catalogue() -> dict:
    """{model id: commercial_output} from local-ai-art's assets/models.json, or {} when it cannot be found."""
    return artcommon.catalogue() or {}


def _lora_status(spec: str) -> tuple[str, str]:
    """(name, commercial_output) for a LoRA spec, from its lora.json; 'unknown' when it cannot be read."""
    try:
        name = artcommon.lora_name(spec)
    except artcommon.ArtError:
        return str(spec), UNKNOWN
    models = artcommon.models_dir()
    if models is None:
        return name, UNKNOWN
    try:
        status = profile.read_json(models / "loras" / name / "lora.json").get("commercial_output")
    except (OSError, ValueError, AttributeError):
        return name, UNKNOWN
    return name, status or UNKNOWN


_VIDEO_CATALOGUE = {"wan": "wan_high", "animegen": "animegen_high"}   # animate --model -> local-ai-art catalogue id


def _records(data) -> list[tuple[str, dict]]:
    """(source, paint record) for every level's ``paint``, then ``meta.paint`` and ``meta.paint_roof`` when they
    are not just a copy of a level's record (older layouts only have those two)."""
    out = []
    levels = data.get("levels") if isinstance(data, dict) else None
    for lv in levels if isinstance(levels, list) else []:
        if isinstance(lv, dict) and isinstance(lv.get("paint"), dict):
            out.append((str(lv.get("id")), lv["paint"]))
    meta = data.get("meta") if isinstance(data, dict) else None
    if isinstance(meta, dict):
        for key in ("paint", "paint_roof"):
            rec = meta.get(key)
            if isinstance(rec, dict) and not any(rec == r for _, r in out):
                out.append((key, rec))
    return out


def model_licences(data) -> list[dict]:
    """Every model behind the art, one entry per checkpoint, LoRA or video model: the checkpoint and LoRAs of each
    level's paint record (plus ``meta.paint`` / ``meta.paint_roof`` when they are not a copy of one) and the video
    model of each anim layer. ``used_by`` lists the level ids (or ``paint`` / ``paint_roof`` / ``anim``)."""
    if not isinstance(data, dict):
        return []
    catalogue = None
    found: dict = {}
    levels = data.get("levels")

    def note(source, kind, mid, status):
        entry = found.setdefault((kind, mid), {"id": mid, "kind": kind, "used_by": [], "commercial_output": status})
        if source not in entry["used_by"]:
            entry["used_by"].append(source)

    for source, rec in _records(data):
        if rec.get("model"):
            if catalogue is None:
                catalogue = _catalogue()
            note(source, "checkpoint", str(rec["model"]), catalogue.get(str(rec["model"]), UNKNOWN))
        for spec in rec.get("loras") or []:
            name, status = _lora_status(spec)
            note(source, "lora", name, status)
    for lv in (levels if isinstance(levels, list) else []):   # props made by prop3d record the models behind them
        for pr in (lv.get("props") if isinstance(lv, dict) and isinstance(lv.get("props"), list) else []):
            for m in (pr.get("models") if isinstance(pr, dict) and isinstance(pr.get("models"), list) else []):
                if isinstance(m, dict) and m.get("id"):
                    note(f"prop {pr.get('id')}", "prop3d", str(m["id"]), str(m.get("commercial_output") or UNKNOWN))
    art = data.get("art")
    for ly in (art.get("layers") if isinstance(art, dict) else None) or []:
        if isinstance(ly, dict) and ly.get("kind") == "anim" and ly.get("model"):
            if catalogue is None:
                catalogue = _catalogue()
            mid = str(ly["model"])
            note("anim", "video", mid, catalogue.get(_VIDEO_CATALOGUE.get(mid, mid), UNKNOWN))
    return list(found.values())


# ---- the package -------------------------------------------------------------------------------

def write_generic(layout, out_dir, plan=None, work=None, layout_path=None) -> list[str]:
    """Write the package into ``out_dir`` (best a fresh folder; ``export`` passes a staging folder). Returns notes.

    ``plan`` defaults to every painted level, with art paths relative to ``layout_path`` (default: a layout in the
    current folder); ``work`` (scratch space for converted images) defaults to a temporary folder.
    """
    import tempfile

    if work is None:
        with tempfile.TemporaryDirectory(prefix="tmaps-generic-") as tmp:
            return write_generic(layout, out_dir, plan, Path(tmp), layout_path)
    if plan is None:
        from . import plan_levels

        plan = plan_levels(layout, layout_path or Path.cwd() / "layout.json", guide_dir=work)
    from . import foundry, uvtt

    out = Path(out_dir)
    base = Path(plan.layout_path).resolve().parent
    placer = Placer(out, base)
    scene_ok = layout.grid.px >= foundry.GRID_MIN_SIZE
    if not scene_ok:
        notes_scene = (f"note: Foundry needs a grid of at least {foundry.GRID_MIN_SIZE} px (this map's px is "
                       f"{layout.grid.px}); the package has no Foundry scene")
    stems = level_stems(layout)
    notes: list[str] = [] if scene_ok else [notes_scene]
    level_entries = []
    maps: dict = {}
    for la in plan.levels:
        lid = la.level["id"]
        suf = stems[lid]
        webp, png = f"map{suf}.webp", f"map{suf}.png"
        dd2vtt, scene = f"map{suf}.dd2vtt", f"foundry-scene{suf}.json"
        _, fmt = image_info(la.path)
        im = open_rgb(la.path)                 # decoded once for both formats, freed before the next step
        try:
            im.save(out / webp, "WEBP", lossless=True, quality=80, method=4)
            if fmt == "PNG":
                shutil.copyfile(la.path, out / png)
            else:
                im.save(out / png, "PNG", compress_level=6)
        finally:
            im.close()
            del im
        notes += uvtt.write_uvtt(layout, out / png, la.level, out / dd2vtt, work=work)
        if layout.grid.type != "square":
            artcommon.write_bytes_atomic(out / f"map{suf}.hex-grid.txt", uvtt.hex_note(layout).encode("utf-8"))
        files = {"webp": webp, "png": png, "dd2vtt": dd2vtt}
        if scene_ok:
            notes += foundry.write_foundry(layout, webp, la.level, out / scene,
                                           place=lambda p: placer.place("layers", p))
            files["foundry"] = scene
        maps[lid] = png
        level_entries.append({"id": lid, "name": la.level.get("name"), "elevation_ft": la.level.get("elevation_ft"),
                              "art": "guide" if la.guide else "painted", "files": files})

    scene = None
    if plan.levels:                    # the same levels as the maps, stacked in one 3D scene
        from . import glb

        more, tex, built = glb.write_scene_file(layout, base, out, SCENE_FILE, [la.level["id"] for la in plan.levels])
        notes += more
        for entry in level_entries:
            entry["files"]["glb"] = SCENE_FILE
        scene = {"file": SCENE_FILE, "format": "glb", "units": "m", "up": "Y",
                 "m_per_px": built.m_per_px, "cell_m": built.cell_m,
                 "origin": "top-left of the map image at (0, y_m, 0)",
                 "axes": {"x": "+X = image right", "z": "+Z = image down", "y": "up"},
                 "levels": [{"id": lv["id"], "y_m": round(lv["y_m"], 6), "art": lv["art"], "nodes": lv["nodes"]}
                            for lv in built.levels], **tex}

    data = copy.deepcopy(layout.data)
    for lv in data["levels"]:
        lv["map"] = maps.get(lv["id"])
        for pr in lv.get("props", []) or []:
            if isinstance(pr, dict) and pr.get("asset"):
                rel = placer.place("props", pr["asset"])
                if rel is not None:
                    pr["asset"] = rel
                else:
                    notes.append(f"note: prop {pr.get('id')} asset {pr['asset']} not found; left out")
                    pr["asset"] = None
    art = data.get("art") if isinstance(data.get("art"), dict) else None
    if art is not None:
        art["map"] = maps.get(data["levels"][0]["id"]) if data["levels"] else None
        kept = []
        for ly in art.get("layers") or []:
            rel = placer.place("layers", ly["path"])
            if rel is None:
                notes.append(f"note: layer {ly['path']} not found; left out")
                continue
            ly = dict(ly, path=rel)
            if ly.get("mask"):
                mrel = placer.place("layers", ly["mask"])
                if mrel is not None:
                    ly["mask"] = mrel
                else:
                    notes.append(f"note: layer mask {ly['mask']} not found; left out")
                    ly.pop("mask")
            kept.append(ly)
        art["layers"] = kept
    artcommon.write_bytes_atomic(out / "layout.json", _json_bytes(data))

    files = {}
    for p in sorted(out.rglob("*")):
        if p.is_file():
            rel = p.relative_to(out).as_posix()
            files[rel] = file_record(p)
    if "manifest.json" in files:
        raise ExportError("internal: manifest.json written twice")
    g = layout.grid
    manifest = {
        "version": MANIFEST_VERSION,
        "name": layout.name,
        "grid": {"type": g.type, "px": g.px, "cols": g.cols, "rows": g.rows, "offset": g.offset},
        "size_px": list(g.size_px),
        "levels": level_entries,
        "skipped_levels": list(plan.skipped),
        "files": files,
        **({"scene": scene} if scene else {}),
        "models": model_licences(layout.data),
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    artcommon.write_bytes_atomic(out / "manifest.json", _json_bytes(manifest))
    return notes
