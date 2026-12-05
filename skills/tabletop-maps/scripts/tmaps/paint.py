"""``paint``: turn a layout's guide images into a painted battle map through local-ai-art's ``repaint``.

The guides (colour, lines, segmentation) are padded up to a multiple of 8 (the model's size step), repainted as
tiled ControlNet guides, and the result is cropped back to exactly ``size_px``. ``MAP.png`` is written only after
a successful engine run, so a failure leaves no final file and the layout unchanged.

local-ai-art's single ``repaint`` does not check a LoRA's commercial status (only its batch does), so this module
refuses a restricted LoRA itself (exit 5) when the map is commercial. ``repaint --out`` is a result FILE, and it
has no ``--name``: the result is written to ``<work>/painted.png`` and cropped from there.

Commit order: the image goes to a temp file beside ``--out``, the layout is saved (atomic), then the image is moved
into place. If that move fails, the layout is restored from the bytes read before saving.
"""
from __future__ import annotations

import copy
import datetime
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from . import brief as brief_mod, engine, guides, layout as layout_mod, profile
from .artcommon import ArtError, choose_seed, gate_checkpoint, gate_loras, write_bytes_atomic as _write_bytes_atomic

DEFAULT_MODEL = "sdxl_base"
MODES = {"colour": 0.65, "control": 0.9}
BUILDING_MODE = "colour"   # the default mode for a level with interior walls (floor on both sides): see painting.md
SUFFIX = "top-down map, orthographic view"   # never "battle map": the model reads it as a gridded map and paints one
NEGATIVE = ("grid, grid lines, square grid, hex grid, text, letters, numbers, watermark, signature, frame, border, "
            "isometric, perspective")
ROOF_PROMPT = ("roof seen from directly above, roof tiles or shingles following the ridge, eaves overhanging the "
               "walls, top-down orthographic")
ROOF_NEGATIVE_EXTRA = "floor plan, furniture, room interior"
STEP = 8
TILE = 1024            # local-ai-art's repaint tiles at this size; a bigger map gets a whole-map first pass
PREPASS_BLEND = 0.6    # share of the upscaled first pass mixed into the colour plate before the tiled pass
PaintError = ArtError


def _fail(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def pad8(n: int) -> int:
    return -(-n // STEP) * STEP


def materials_present(lay, level) -> list[str]:
    """Sorted material names on the level, void excluded."""
    chars = lay.chars()
    used = {chars[ch] for row in level.get("cells", []) for ch in row if ch in chars}
    mats = layout_mod.materials()
    return sorted(mats[m]["name"] for m in used if m != "void" and m in mats)


def build_prompt(style: str, mood: str, place: str, names: list[str], roof: bool = False) -> str:
    if roof:
        return ", ".join(p.strip() for p in (style or "", mood or "", place or "", ROOF_PROMPT) if p and p.strip())
    parts = [style or "", mood or "", place or "", ("featuring " + ", ".join(names)) if names else "", SUFFIX]
    return ", ".join(p.strip() for p in parts if p and p.strip())


def _print_licence(model: str) -> None:
    res = engine.run(["license", "list"], quiet=True)
    pat = re.compile(r"(?<![\w.-])" + re.escape(model) + r"(?![\w.-])")
    for line in (res.stdout or "").splitlines():
        if pat.search(line):
            print(line.rstrip())


def _pad(im: Image.Image, mode: str, how: str) -> Image.Image:
    w, h = im.size
    pw, ph = pad8(w), pad8(h)
    if (pw, ph) == (w, h):
        return im
    arr = np.asarray(im)
    pads = ((0, ph - h), (0, pw - w)) + (((0, 0),) if arr.ndim == 3 else ())
    arr = np.pad(arr, pads, mode="edge") if how == "edge" else np.pad(arr, pads, mode="constant", constant_values=0)
    return Image.fromarray(arr, mode)


def prepass_size(want) -> tuple[int, int] | None:
    """Size of the whole-map first pass: longest side TILE, each side a multiple of 8; None when one pass is enough."""
    longest = max(want)
    if longest <= TILE:
        return None
    scale = TILE / longest
    return pad8(max(1, round(want[0] * scale))), pad8(max(1, round(want[1] * scale)))


def _shrink(im: Image.Image, size, kind: str) -> Image.Image:
    """Downscale a guide: Lanczos for colour; for lines a max-filter first so thin walls survive; seg stays nearest."""
    if kind == "colour":
        return im.resize(size, Image.LANCZOS)
    if kind == "lines":
        factor = max(im.size[0] / size[0], im.size[1] / size[1])
        im = im.filter(ImageFilter.MaxFilter(max(3, int(-(-factor // 1)) | 1)))  # odd window >= the shrink factor
    return im.resize(size, Image.NEAREST)


def _rel(path, base: Path, work: Path) -> str:
    p = Path(path)
    try:
        return ".paint-tmp/" + p.relative_to(work).as_posix()
    except ValueError:
        pass
    try:
        return Path(os.path.relpath(p, base)).as_posix()
    except ValueError:
        return p.as_posix()


def _command_record(args, base: Path, work: Path) -> list[str]:
    """The engine args with paths made relative, by flag position only (the prompt is never touched)."""
    rec = list(args)
    for i, a in enumerate(args[:-1]):
        nxt = args[i + 1]
        if a in ("--image", "--out"):
            rec[i + 1] = _rel(nxt, base, work)
        elif a == "--guide":
            m = re.match(r"^(.*?=)(.*?)((?::[\d.]+){0,2})$", nxt, re.S)
            rec[i + 1] = m.group(1) + _rel(m.group(2), base, work) + m.group(3)
    return rec


def default_mode(lay, level, roof_level: bool = False) -> str:
    """The mode when none is given: colour for a building level (a wall with floor on both sides, which control mode
    paints over as a plank seam), control for everything else, roofs included."""
    return BUILDING_MODE if guides.has_interior_walls(lay, level, roof_level) else "control"


def paint(lay_path, *, level_id=None, style="", model=None, loras=(), mode=None, denoise=None, seed=None,
          out, brief_path=None, personal=False, prepass=True, roof_level=False) -> int:
    """Paint the layout at ``lay_path`` to ``out`` (MAP.png). Returns the exit code."""
    try:
        engine.require_art()
    except SystemExit as e:
        return int(e.code or 2)
    try:
        return _paint(Path(lay_path), level_id, style, model, list(loras), mode, denoise, seed, Path(out),
                      brief_path, personal, prepass, roof_level)
    except PaintError as e:
        return _fail(str(e), e.code)


def _paint(lay_path, level_id, style, model, loras, mode, denoise, seed, out, brief_path, personal, prepass=True, roof_level=False) -> int:
    if denoise is not None and not 0 < denoise <= 1:
        raise PaintError(f"--denoise must be above 0 and at most 1, got {denoise}")
    if out.is_dir():
        raise PaintError(f"--out must be a file such as MAP.png, not a folder: {out}")
    try:
        lay = layout_mod.load(lay_path)
    except layout_mod.LayoutError as e:
        raise PaintError(str(e)) from None
    errors = layout_mod.errors_of(layout_mod.validate(lay))
    if errors:
        raise PaintError("\n".join(errors))
    try:
        level = guides.find_level(lay, level_id)
    except guides.UnknownLevel as e:
        raise PaintError(str(e)) from None
    level_index = next(i for i, lv in enumerate(lay.levels) if lv is level)
    if mode is None:
        mode = default_mode(lay, level, roof_level)
    if mode not in MODES:
        raise PaintError(f"--mode must be one of {', '.join(MODES)}, got {mode}")

    bpath = brief_path or (lay.data.get("meta") or {}).get("brief")
    mood = place = brief_style = ""
    commercial = True
    if bpath:
        bfile = Path(bpath)
        if not brief_path and not bfile.is_absolute():
            bfile = lay_path.resolve().parent / bfile
        try:
            b = brief_mod.load_brief(bfile)
        except brief_mod.BriefError as e:
            raise PaintError("; ".join(e.problems)) from None
        mood, place, commercial = b.get("mood") or "", b.get("place") or "", b.get("commercial", True)
        brief_style = b.get("style") or ""
    style = style or brief_style
    if personal:
        commercial = False

    try:
        prof = profile.load()
    except (OSError, ValueError) as e:
        raise PaintError(f"cannot read the tabletop-maps profile {profile.profile_path()}: {e}") from None
    defaults = prof.get("style_defaults") or {}
    model = model or defaults.get("tabletop-map") or DEFAULT_MODEL
    all_loras = gate_loras(loras, commercial=commercial, prof=prof)
    if model != DEFAULT_MODEL:
        gate_checkpoint(model, commercial=commercial)
        _print_licence(model)

    seed = choose_seed(seed)
    roof = guides.is_roof_level(lay, level, roof_level)
    prompt = build_prompt(style, mood, place, materials_present(lay, level), roof=roof)
    negative = defaults.get("tabletop-map-negative")
    negative = NEGATIVE if not isinstance(negative, str) else negative.strip()
    if roof and negative:
        negative += ", " + ROOF_NEGATIVE_EXTRA
    value = denoise if denoise is not None else MODES[mode]
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="tmaps-paint-"))  # system temp: not synced, not beside the map
    tmp_map = None
    try:
        paths = guides.render_guides(lay, level["id"], work / "guides", roof=roof_level)
        size = lay.grid.size_px
        want = (pad8(size[0]), pad8(size[1]))
        padded = {}
        for key, how, im_mode in (("colour", "edge", "RGB"), ("lines", "zero", "L"), ("seg", "zero", "RGB")):
            with Image.open(paths[key]) as im:
                padded[key] = work / f"{key}_padded.png"
                _pad(im.convert(im_mode), im_mode, how).save(padded[key], compress_level=1)
        result = work / "painted.png"

        def build_args(image, out_path, guide_lines, guide_seg):
            a = ["repaint", "--image", image, "--model", model, "--prompt", prompt,
                 "--denoise", f"{value:g}", "--scale", "1",
                 "--guide", f"cn_canny={guide_lines}:0.8:0.8",
                 "--guide", f"cn_union:segment={guide_seg}:0.5:0.6",
                 "--out", out_path, "--seed", seed]
            if negative:
                a += ["--negative", negative]
            for spec in all_loras:
                a += ["--lora", spec]
            return [str(x) for x in a]

        print(f"seed {seed}")
        small = prepass_size(want) if prepass else None
        init, prepass_args = padded["colour"], None
        if small:
            # One look across the whole map first, so every tile of the tiled pass starts from the same palette.
            shrunk = {}
            for key, kind in (("colour", "colour"), ("lines", "lines"), ("seg", "seg")):
                with Image.open(padded[key]) as im:
                    shrunk[key] = work / f"{key}_small.png"
                    _shrink(im, small, kind).save(shrunk[key], compress_level=1)
            first = work / "prepass.png"
            prepass_args = build_args(shrunk["colour"], first, shrunk["lines"], shrunk["seg"])
            res = engine.run(prepass_args)
            if res.code != 0:
                return res.code
            if not res.outputs:
                raise PaintError("local-ai-art finished the whole-map first pass but reported no output image")
            try:
                with Image.open(res.outputs[0]) as pre:
                    pre.load()
                    if pre.size != small:
                        raise PaintError(f"the first-pass image is {pre.size[0]}x{pre.size[1]} but "
                                         f"{small[0]}x{small[1]} was expected")
                    up = pre.convert("RGB").resize(want, Image.LANCZOS)
            except OSError as e:
                raise PaintError(f"cannot read the first-pass image {res.outputs[0]}: {e}") from None
            with Image.open(padded["colour"]) as plate:
                Image.blend(plate.convert("RGB"), up, PREPASS_BLEND).save(work / "colour_blend.png", compress_level=1)
            init = work / "colour_blend.png"
        args = build_args(init, result, padded["lines"], padded["seg"])
        res = engine.run(args)
        if res.code != 0:
            return res.code
        if not res.outputs:
            raise PaintError("local-ai-art finished but reported no output image")
        try:
            with Image.open(res.outputs[0]) as painted:
                painted.load()
                if painted.size != want:
                    raise PaintError(f"the painted image is {painted.size[0]}x{painted.size[1]} but "
                                     f"{want[0]}x{want[1]} was expected (the map is {size[0]}x{size[1]}, "
                                     f"padded to a multiple of 8)")
                final = painted.convert("RGB").crop((0, 0, size[0], size[1]))
        except OSError as e:
            raise PaintError(f"cannot read the painted image {res.outputs[0]}: {e}") from None

        base = lay_path.resolve().parent
        try:
            art_map = Path(os.path.relpath(out.resolve(), base)).as_posix()
        except ValueError:  # another drive
            art_map = out.resolve().as_posix()
        level["map"] = art_map
        if level_index == 0:
            art = lay.data.get("art")
            if not isinstance(art, dict):
                art = lay.data["art"] = {"map": None, "layers": []}
            art["map"] = art_map
        meta = lay.data.get("meta")
        if not isinstance(meta, dict):
            meta = lay.data["meta"] = {}
        record = {
            "model": model, "mode": mode, "seed": seed, "loras": all_loras, "denoise": value, "style": style,
            "command": _command_record(args, base, work),
            "painted": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        }
        if prepass_args:
            record["prepass_command"] = _command_record(prepass_args, base, work)
        level["paint"] = record                      # provenance per level, so painting another level keeps it
        meta["paint"] = copy.deepcopy(record)        # and the latest paint, for older readers
        original = lay_path.read_bytes()
        fd, tmp_map = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
        os.close(fd)
        final.save(tmp_map, format="PNG")
        layout_mod.save(lay, lay_path)
        try:
            os.replace(tmp_map, out)
        except BaseException:
            _write_bytes_atomic(lay_path, original)
            raise
        tmp_map = None
        print(f"output {out.resolve()}")
        return 0
    finally:
        if tmp_map:
            try:
                os.unlink(tmp_map)
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
