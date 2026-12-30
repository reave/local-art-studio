"""Exports: Universal VTT (.dd2vtt), a Foundry VTT v14 scene, Roll20 (UVTT plus import steps) and a generic package,
plus two targets only on request: a standalone 3D scene (glb) and printable STL tiles (stl).

`run` is what ``tabletop.ps1 export`` calls. Each target is built in a staging folder inside ``--out``, then moved
into ``<out>/<target>/`` with `artcommon.commit_files`, so a failure leaves no partial target folder. The format facts
(field names, enum values, sources) are in references/formats.md.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .. import artcommon, layout as layout_mod
from ..walls import MIN_WALL_PX, dedupe

TARGETS = ("uvtt", "foundry", "roll20", "generic")     # what ``--to all`` writes
EXTRA_TARGETS = ("glb", "stl")                       # only on request: a 3D scene, printable tiles
NAME_LIMIT = 80
FALLBACK_NAME = "map"
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
             *(f"COM{i}" for i in "123456789¹²³"), *(f"LPT{i}" for i in "123456789¹²³")}
NO_ART = "paint the level first, or pass --allow-no-art to export the guide colours as a blockout"


class ExportError(Exception):
    """Bad input for an export (exit 1)."""


# ---- names -----------------------------------------------------------------------------------

def safe_name(text, fallback: str = FALLBACK_NAME, limit: int = NAME_LIMIT) -> str:
    """A Windows-safe file name stem made from ``text``; letters in any script are kept.

    The stem never holds a dot: importers such as dd-import take everything before the first dot as the map's
    name (and its uploaded image's name), so inner dots become ``-``.
    """
    s = unicodedata.normalize("NFKC", str(text or ""))
    # zero-width and other format characters (Cf), and the line and paragraph separators (Zl, Zp)
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cf", "Zl", "Zp"))
    s = _BAD_CHARS.sub("-", s)
    s = s.strip(". ").replace(".", "-")
    if len(s) > limit:
        s = s[:limit]
    s = s.strip(" ")
    if not s.strip("-. "):
        return fallback
    if s.upper() in _RESERVED:                 # CON, com1, ...: a device name, even with an extension
        s = s[: limit - 1] + "_"
    return s


def level_stems(lay) -> dict:
    """{level id: stem suffix} ('' for a one-level layout, else '-<safe id>', unique)."""
    levels = lay.levels
    if len(levels) <= 1:
        return {lv["id"]: "" for lv in levels}
    out, seen = {}, set()
    for i, lv in enumerate(levels):
        s = safe_name(lv["id"], fallback=f"level{i + 1}", limit=30)
        if s.lower() in seen:
            s = f"{s}-{i + 1}"
        seen.add(s.lower())
        out[lv["id"]] = "-" + s
    return out


def file_stem(lay, level_id) -> str:
    """The map name, made safe, plus the level suffix when the layout has several levels."""
    suffix = level_stems(lay)[level_id]
    return safe_name(lay.name, limit=NAME_LIMIT - len(suffix)) + suffix


# ---- levels and art --------------------------------------------------------------------------

def find_level(lay, level) -> dict:
    """A level dict from a dict, an id, or None (the first level)."""
    if isinstance(level, dict):
        return level
    from ..guides import find_level as _find

    return _find(lay, level)


def recorded_art(lay, layout_path, level: dict) -> Path | None:
    """The level's painted map as recorded (``map``, else ``art.map`` for the first level), or None."""
    rec = layout_mod.art_record(lay, level)
    if not rec:
        return None
    p = Path(rec)
    return p if p.is_absolute() else Path(layout_path).resolve().parent / p


@contextlib.contextmanager
def _no_pixel_cap():
    from PIL import Image

    old = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        yield
    finally:
        Image.MAX_IMAGE_PIXELS = old


def image_info(path) -> tuple[tuple[int, int], str]:
    """((width, height), Pillow format) from the header only."""
    from PIL import Image

    with _no_pixel_cap():
        try:
            with Image.open(path) as im:
                return im.size, (im.format or "")
        except FileNotFoundError:
            raise ExportError(f"the painted map {path} does not exist") from None
        except (OSError, ValueError):
            raise ExportError(f"cannot read the painted map {path} (not a readable image)") from None


def open_rgb(path):
    """The image as RGB or RGBA, decoded once. Loading a single-frame file closes it, so nothing stays open; the
    image is converted only when it is in another mode (no extra copy of a huge map)."""
    from PIL import Image

    with _no_pixel_cap():
        im = Image.open(path)
        try:
            im.load()
        except BaseException:
            im.close()
            raise
        mode = "RGBA" if ("A" in im.getbands() or "transparency" in im.info) else "RGB"
        if im.mode == mode:
            return im
        out = im.convert(mode)
        im.close()
        return out


@dataclass
class LevelArt:
    level: dict
    path: Path
    guide: bool = False


@dataclass
class Plan:
    """What one export run covers: the levels with their art, and what was skipped."""
    lay: object
    layout_path: Path
    levels: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def is_roof_source(lay, level: dict) -> bool:
    """A level that only holds roofs for the layers (id ``roof``, or cells that are only roof and void)."""
    if level.get("id") == "roof":
        return True
    chars = lay.chars()
    used = {chars.get(ch) for row in level.get("cells", []) for ch in row}
    return "roof" in used and used <= {"roof", "void"}


def plan_levels(lay, layout_path, level_id=None, allow_no_art=False, guide_dir=None) -> Plan:
    """The levels to export, each with its art. Raises ExportError on missing or wrong-sized art."""
    plan = Plan(lay, Path(layout_path))
    chosen = [find_level(lay, level_id)] if level_id is not None else list(lay.levels)
    want = lay.grid.size_px
    for lv in chosen:
        if level_id is None and is_roof_source(lay, lv) and len(chosen) > 1:
            plan.skipped.append(lv["id"])
            plan.notes.append(f"note: level {lv['id']} is a roof layer source, not a playable level; skipped "
                              f"(its roofs go in the layers folder of the foundry and generic packages; --level {lv['id']} exports it)")
            continue
        art = recorded_art(lay, layout_path, lv)
        if art is None:
            if allow_no_art:
                if guide_dir is None:
                    raise ExportError("internal: no folder for the guide image")
                plan.levels.append(LevelArt(lv, render_guide_colour(lay, lv, guide_dir), guide=True))
                plan.notes.append(f"note: level {lv['id']} has no painted map; exporting the guide colours")
                continue
            if level_id is not None:
                raise ExportError(f"level {lv['id']} has no painted map: {NO_ART}")
            plan.skipped.append(lv["id"])
            plan.notes.append(f"note: level {lv['id']} has no painted map; skipped")
            continue
        size, _ = image_info(art)
        if tuple(size) != tuple(want):
            raise ExportError(f"the painted map {art} is {size[0]}x{size[1]}, but the grid needs "
                              f"{want[0]}x{want[1]}; run check and paint again")
        plan.levels.append(LevelArt(lv, art))
    if not plan.levels:
        raise ExportError(f"no level has a painted map: {NO_ART}")
    return plan


def render_guide_colour(lay, level: dict, out_dir) -> Path:
    """The level's guide colour image (colour.png), rendered into ``out_dir/<n>``."""
    from ..guides import render_guides

    folder = Path(out_dir) / f"guide-{lay.levels.index(level)}"
    return Path(render_guides(lay, level["id"], folder)["colour"])


# ---- walls -----------------------------------------------------------------------------------

def export_walls(level: dict, convert=None) -> list[dict]:
    """The level's walls without duplicates or degenerate pieces.

    ``convert(x, y) -> (x, y)`` maps a pixel point to the target's pixel-space value (for example rounded to whole
    pixels). Pieces shorter than MIN_WALL_PX after converting are dropped, then duplicates again.
    """
    walls = dedupe(level.get("walls", []))
    if convert is None:
        return walls
    out = []
    for w in walls:
        a, b = convert(*w["a"]), convert(*w["b"])
        if math.hypot(b[0] - a[0], b[1] - a[1]) < MIN_WALL_PX:
            continue
        out.append(dict(w, a=list(a), b=list(b)))
    seen, kept = set(), []
    for w in out:
        key = frozenset((tuple(w["a"]), tuple(w["b"])))
        if key not in seen:
            seen.add(key)
            kept.append(w)
    return kept


# ---- the command -----------------------------------------------------------------------------

def _staged_files(stage: Path) -> list[str]:
    return sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())


OWNED_LIST = ".tmaps-export.json"   # in uvtt/, foundry/ and roll20/: the files the last export wrote
MANIFEST = "manifest.json"          # generic/ and glb/ list their files here instead


def file_record(path: Path) -> dict:
    """``{bytes, sha256}`` of a file, as the manifest and OWNED_LIST record it."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return {"bytes": Path(path).stat().st_size, "sha256": h.hexdigest()}


def owned_files(target: str, final: Path) -> dict:
    """``{path: record or None}``: the files in ``final`` an earlier export listed (in its manifest or OWNED_LIST),
    with the ``{bytes, sha256}`` it recorded for each (None when the listing has no hash for it). The listing file
    itself maps to ``"listing"``. Anything not listed belongs to the user and is never touched."""
    if not final.is_dir():
        return {}
    listing = final / (MANIFEST if target in ("generic", "glb") else OWNED_LIST)
    try:
        data = json.loads(listing.read_text(encoding="utf-8-sig"))
        files = data.get("files") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return {}
    if isinstance(files, list):
        files = {f: None for f in files if isinstance(f, str)}
    if not isinstance(files, dict):
        return {}
    root = final.resolve()
    owned = {listing.name: "listing"}
    for rel, rec in files.items():
        if not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            continue
        p = (final / rel).resolve()
        if p != root and root in p.parents and p.is_file():
            ok = isinstance(rec, dict) and isinstance(rec.get("bytes"), int) and isinstance(rec.get("sha256"), str)
            owned[Path(rel).as_posix()] = {"bytes": rec["bytes"], "sha256": rec["sha256"].lower()} if ok else None
    return owned


def _unchanged(path: Path, rec) -> bool:
    """True when the file still has exactly the size and hash the earlier export recorded."""
    if rec == "listing":
        return True
    if not rec:
        return False
    try:
        if path.stat().st_size != rec["bytes"]:
            return False
        return file_record(path)["sha256"] == rec["sha256"]
    except OSError:
        return False


def _commit(stage: Path, final: Path, rels: list[str], target: str) -> list[str]:
    """Move the staged files into ``final`` and remove the earlier export's files that are not in the new set, all
    or nothing: on failure the old files come back and folders created here are removed.

    A stale file is removed only when it still has the size and sha256 the earlier export recorded; one that changed
    since (or has no recorded hash) is kept, and a note says so. Returns those notes."""
    created = artcommon.make_dirs(final)
    try:
        for rel in rels:
            created += artcommon.make_dirs((final / rel).parent)
        new = {r.lower() for r in rels}     # Windows names ignore case: "keep.dd2vtt" is "Keep.dd2vtt"
        owned = owned_files(target, final)
        stale, kept = [], []
        for r in sorted(owned):
            if r.lower() in new:
                continue
            (stale if _unchanged(final / r, owned[r]) else kept).append(r)
        listing = {OWNED_LIST, MANIFEST}
        order = [r for r in rels if r not in listing] + [r for r in rels if r in listing]   # the listing goes last
        code = artcommon.commit_files([(stage / rel, final / rel) for rel in order],
                                      deletes=[final / rel for rel in stale])
        if code:
            raise ExportError(f"could not install the {final.name} files")
    except BaseException:
        artcommon.remove_dirs(created)
        raise
    root = final.resolve()
    for rel in stale:                       # folders the stale files leave empty (never ``final`` itself)
        d = (final / rel).parent.resolve()
        while d != root and root in d.parents:
            try:
                d.rmdir()
            except OSError:
                break
            d = d.parent
    return [f"kept {r}: changed since the last export" for r in kept]


def build_target(target: str, lay, layout_path, stage: Path, level_id, allow_no_art,
                 options=None) -> tuple[list[str], list[str]]:
    """Write one target's files into ``stage/out``; returns (files relative to it, notes). ``options`` holds the
    stl target's settings (cell_mm, bed, step_mm, ...)."""
    out = stage / "out"
    out.mkdir()
    if target == "glb":
        from . import glb

        notes = glb.write_glb_package(lay, layout_path, out, level_id, work=stage / "work")
        return _staged_files(out), list(dict.fromkeys(notes))
    if target == "stl":
        from .. import print3d

        try:
            notes = print3d.write_stl_package(lay, layout_path, out, level_id, work=stage / "work", options=options)
        except print3d.PrintError as e:
            raise ExportError(str(e)) from None
        plan = None
    else:
        plan = plan_levels(lay, layout_path, level_id, allow_no_art, guide_dir=stage / "work")
        notes = list(plan.notes)
    if target == "uvtt" or target == "roll20":
        from . import uvtt

        for la in plan.levels:
            stem = file_stem(lay, la.level["id"])
            notes += uvtt.write_uvtt(lay, la.path, la.level, out / f"{stem}.dd2vtt", work=stage / "work")
            if lay.grid.type != "square":
                artcommon.write_bytes_atomic(out / f"{stem}.hex-grid.txt",
                                             uvtt.hex_note(lay).encode("utf-8"))
        if target == "roll20":
            from . import roll20

            artcommon.write_bytes_atomic(out / "ROLL20.md", roll20.instructions(lay, plan).encode("utf-8"))
    elif target == "foundry":
        from . import foundry, generic

        placer = generic.Placer(out, Path(layout_path).resolve().parent)
        for la in plan.levels:
            stem = file_stem(lay, la.level["id"])
            ext = la.path.suffix.lower() or ".png"
            image_name = f"{stem}{ext}"
            shutil.copyfile(la.path, out / image_name)
            notes += foundry.write_foundry(lay, image_name, la.level, out / f"{stem}.foundry-scene.json",
                                           place=lambda p: placer.place("layers", p))
    elif target == "generic":
        from . import generic

        notes += generic.write_generic(lay, out, plan=plan, work=stage / "work")
    elif target != "stl":   # stl was written above
        raise ExportError(f"unknown export target {target!r} (known: {', '.join(TARGETS + EXTRA_TARGETS)}, all)")
    if target != "generic":
        listing = {"version": 1, "tool": "tabletop-maps export", "target": target,
                   "files": {r: file_record(out / r) for r in _staged_files(out)}}
        text = json.dumps(listing, indent=2, ensure_ascii=False) + "\n"
        artcommon.write_bytes_atomic(out / OWNED_LIST, text.encode("utf-8"))
    seen, uniq = set(), []
    for n in notes:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return _staged_files(out), uniq


def target_folder(target: str, lay, level_id=None) -> str:
    """The folder a target writes, relative to ``--out``: the target's name, except that stl prints one level per
    run and puts each level of a several-level layout in its own ``stl/<level>`` folder."""
    if target == "stl":
        from .. import print3d

        return print3d.stl_folder(lay, level_id)
    return target


def export_target(target: str, lay, layout_path, out_dir, level_id=None, allow_no_art=False,
                  options=None) -> tuple[list[Path], list[str]]:
    """Build and install one target in ``out_dir/<target>``; returns (installed paths, notes)."""
    out_dir = Path(out_dir)
    created = artcommon.make_dirs(out_dir)
    stage = Path(tempfile.mkdtemp(dir=out_dir, prefix=f".{target}-export-"))
    try:
        rels, notes = build_target(target, lay, layout_path, stage, level_id, allow_no_art, options)
        final = out_dir / target_folder(target, lay, level_id)
        kept = _commit(stage / "out", final, rels, target)
        return [final / r for r in rels if r != OWNED_LIST], notes + kept
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        artcommon.remove_dirs(created)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def run(lay, layout_path, to: str, out_dir, level_id=None, allow_no_art=False, echo=print, options=None) -> int:
    """The ``export`` command. Prints notes and ``output <path>`` lines; returns the exit code. ``options`` are the
    stl target's settings (``cell_mm``, ``bed``, ``step_mm``; see `tmaps.print3d`)."""
    targets = list(TARGETS) if to == "all" else [to]
    if any(t not in TARGETS + EXTRA_TARGETS for t in targets):
        echo(f"unknown export target {to!r} (known: {', '.join(TARGETS + EXTRA_TARGETS)}, all)")
        return 1
    if level_id == "all" and targets != ["glb"] and not any(lv["id"] == "all" for lv in lay.levels):
        echo("--level all is for --to glb only (every level in one file); the other targets write one file per level")
        return 1
    code = 0
    for t in targets:
        try:
            paths, notes = export_target(t, lay, layout_path, out_dir, level_id, allow_no_art, options)
        except ExportError as e:
            echo(f"{t}: {e}")
            code = 1
            continue
        except OSError as e:
            echo(f"{t}: cannot write the export ({e.strerror or e})")
            code = 1
            continue
        except Exception as e:  # a bug in one target: report it, keep the others (cleanup already ran)
            echo(f"{t}: export failed ({type(e).__name__}: {e})")
            code = 1
            continue
        for n in notes:
            echo(f"{t}: {n}")
        for p in paths:
            echo(f"output {p.resolve()}")
    return code
