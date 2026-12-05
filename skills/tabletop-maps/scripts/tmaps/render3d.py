"""``render3d``: pictures made with Blender, never with an AI model.

* ``preview MAP.glb --out P.png``: an isometric (or top) render of a map's 3D scene (the ``map.glb`` from
  ``export --to glb`` or the generic package).
* ``stl-token MINI.stl --out TOKEN.png``: a token from a miniature STL the user owns (Hero Forge or similar). Blender
  renders the STL with a neutral grey material on a transparent film; ``assets.ring_token`` puts the ring and backdrop
  on it (pure PIL). The result is marked as made from the user's own STL (a ``TOKEN.png.source.json`` file and a PNG
  text chunk), so every command that sends an image to local-ai-art refuses it (rule 7.6). local-ai-art is never
  called here, for any reason.

Both render with Cycles on the CPU by default (about 32 samples, with the denoiser when Blender has one), so no GPU
is needed. ``--engine eevee`` is faster and uses the GPU. Blender missing is exit 2 ("this step needs Blender; run
Setup-Tabletop.ps1 -Plan -Blender"). A failed render is exit 1 and leaves no PNG (and for a token no marker file).
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image

from . import artcommon, assets, sidecar, tools
from .artcommon import ArtError

BLENDER_DIR = Path(__file__).resolve().parents[1] / "blender"
PREVIEW_SCRIPT = BLENDER_DIR / "render_preview.py"
TOKEN_SCRIPT = BLENDER_DIR / "render_stl_token.py"
ENGINES = ("cycles", "eevee")
DEFAULT_SAMPLES = 32
DEFAULT_SIZE = "1600x1000"
DEFAULT_TOKEN_PX = 280
MAX_SIDE = 8192
MAX_TOKEN_PX = 4096
EEVEE_NOTE = "note: --engine eevee renders on the GPU"


def _fail(message, code=1):
    raise ArtError(message, code)


def parse_size(text) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", str(text or ""))
    if not m or not (16 <= int(m.group(1)) <= MAX_SIDE and 16 <= int(m.group(2)) <= MAX_SIDE):
        _fail(f"--size must be WIDTHxHEIGHT from 16 to {MAX_SIDE} px, such as 1600x1000; got {text!r}")
    return int(m.group(1)), int(m.group(2))


def _check_render_options(engine, samples):
    if engine not in ENGINES:
        _fail(f"--engine must be cycles or eevee, got {engine!r}")
    if not isinstance(samples, int) or not 1 <= samples <= 4096:
        _fail(f"--samples must be a whole number from 1 to 4096, got {samples!r}")


def _need_blender():
    try:
        tools.require_blender()
    except SystemExit as e:
        raise ArtError("", int(e.code or 2)) from None


def _run_render(script, args, tmp: Path, what: str) -> None:
    """Run a render script; exit 1 (no file) when Blender fails or writes no image."""
    proc = tools.run_blender(script, args)
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        tail = ((proc.stderr or "") + (proc.stdout or "")).strip().splitlines()[-3:]
        _fail(f"Blender could not render the {what}" + (": " + " | ".join(tail) if tail else ""))


def _stage_name(final: Path) -> Path:
    fd, tmp = tempfile.mkstemp(dir=final.parent, prefix=final.name + ".", suffix=".tmp")
    os.close(fd)
    return Path(tmp)


def _png_size(path: Path):
    try:
        with Image.open(path) as im:
            im.load()
            return im.size
    except (OSError, ValueError):
        return None


def _check_out(out, what) -> Path:
    out = Path(out)
    if out.is_dir():
        _fail(f"--out must be a file such as {what}.png, not a folder: {out}")
    if out.suffix.lower() != ".png":
        _fail(f"--out must end in .png, got {out.name}")
    return out


def preview(glb, *, out, view="iso", size=DEFAULT_SIZE, engine="cycles", samples=DEFAULT_SAMPLES,
            hide_roof=False) -> int:
    """Render ``glb`` to ``out`` (a PNG). Returns the exit code."""
    try:
        return _preview(Path(glb), _check_out(out, "PREVIEW"), view, parse_size(size), engine, samples, hide_roof)
    except ArtError as e:
        if str(e):
            print(e, file=sys.stderr)
        return e.code


def _preview(glb: Path, out: Path, view, size, engine, samples, hide_roof=False) -> int:
    if view not in ("iso", "top"):
        _fail(f"--view must be iso or top, got {view!r}")
    _check_render_options(engine, samples)
    if not glb.is_file():
        _fail(f"the scene {glb} does not exist")
    if glb.suffix.lower() != ".glb":
        _fail(f"the scene must be a .glb file (export --to glb makes one), got {glb.name}")
    _need_blender()
    if engine == "eevee":
        print(EEVEE_NOTE)
    created = artcommon.make_dirs(out.parent)
    tmp = _stage_name(out)
    try:
        _run_render(PREVIEW_SCRIPT, [glb, tmp, view, f"{size[0]}x{size[1]}", engine, samples, *(["hide-roof"] if hide_roof else [])],
                    tmp, "preview")
        if _png_size(tmp) != size:
            _fail("Blender wrote an image that is not the size asked for")
        os.replace(tmp, out)
        created = []
        print(f"output {out.resolve()}")
        return 0
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
        artcommon.remove_dirs(created)


def stl_token(stl, *, out, ring="gold", px=None, grid=None, view="top", backdrop=assets.DEFAULT_BACKDROP,
              engine="cycles", samples=DEFAULT_SAMPLES, size=None) -> int:
    """Make a token PNG (and its source marker file) from a miniature's STL. Returns the exit code."""
    try:
        return _stl_token(Path(stl), _check_out(out, "TOKEN"), ring, px, grid, view, backdrop, engine, samples, size)
    except ArtError as e:
        if str(e):
            print(e, file=sys.stderr)
        return e.code


def _stl_token(stl: Path, out: Path, ring, px, grid, view, backdrop, engine, samples, size=None) -> int:
    if view not in ("top", "front"):
        _fail(f"--view must be top or front, got {view!r}")
    _check_render_options(engine, samples)
    colour = assets.parse_ring(ring)
    fill = assets.parse_backdrop(backdrop)
    gtype, gpx = assets.parse_grid(grid)
    if size is not None and px is not None:
        _fail("give --size (cells) or --px (pixels), not both")
    if size is not None:
        if not assets.MIN_SIZE <= float(size) <= assets.MAX_SIZE:
            _fail(f"--size must be from {assets.MIN_SIZE} to {assets.MAX_SIZE} cells, got {size}")
        diameter = round(float(size) * gpx)
    else:
        diameter = int(px) if px is not None else (gpx if grid else DEFAULT_TOKEN_PX)
    if not assets.MIN_DIAMETER <= diameter <= MAX_TOKEN_PX:
        if size is not None:
            _fail(f"--size {size} cells at {gpx} px per cell is a {diameter} px token; it must be from "
                  f"{assets.MIN_DIAMETER} to {MAX_TOKEN_PX} px, so pick a --size or --grid that lands in that range")
        _fail(f"--px must be from {assets.MIN_DIAMETER} to {MAX_TOKEN_PX}, got {diameter}")
    if not stl.is_file():
        _fail(f"the STL {stl} does not exist")
    if stl.suffix.lower() != ".stl":
        _fail(f"the miniature must be an .stl file, got {stl.name}")
    _need_blender()
    if px is not None and grid:
        print(f"note: --px {int(px)} sets the diameter; the --grid cell size ({gpx} px) only decides the canvas shape")
    if engine == "eevee":
        print(EEVEE_NOTE)
    side_px = min(1024, max(256, diameter * 2))      # render larger than the token, then scale down with a good filter
    work = Path(tempfile.mkdtemp(prefix="tmaps-stltoken-"))
    created = artcommon.make_dirs(out.parent)
    tmps = []
    try:
        raw = work / "render.png"
        _run_render(TOKEN_SCRIPT, [stl, raw, view, side_px, engine, samples], raw, "miniature")
        subject = assets._open_rgba(raw)
        if subject.getchannel("A").getbbox() is None:
            _fail("the render has no visible miniature (is the STL empty?)")
        result = assets.ring_token(subject, colour, diameter, gtype, fill, fit="contain")
        tmp_png = _stage_name(out)
        tmps.append(tmp_png)
        result.save(tmp_png, format="PNG", pnginfo=sidecar.png_info())
        side = sidecar.sidecar_path(out)
        tmp_side = _stage_name(side)
        tmps.append(tmp_side)
        tmp_side.write_bytes(sidecar.sidecar_bytes(stl.name))
        artcommon.commit_files([(tmp_png, out), (tmp_side, side)])
        tmps.clear()
        created = []
        print(f"output {out.resolve()}")
        print(f"output {side.resolve()}")
        print("this token comes from a miniature you own: it is for your personal use and is never sent to AI tools")
        return 0
    finally:
        for t in tmps:
            try:
                t.unlink()
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
        artcommon.remove_dirs(created)
