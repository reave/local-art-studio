"""The layout file: the ground truth every later step reads (walls, guides, painting, checks, exports).

Version 1, a UTF-8 JSON file. Every field is documented in assets/layout.schema.md. All coordinates are pixels
(origin top-left of the map image, y down) unless named ``c``/``r`` (cell column and row).

`load` checks the shape of the file and raises `LayoutError` (with a JSON-pointer-style location) when it cannot
be used at all. `validate` finds everything else and returns a list of messages; each starts with the location
(``/levels/0/walls/3: ...``). A message that starts with ``warning: `` is allowed but worth a look.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .grid import Grid

VERSION = 1
LAYER_KINDS = ("anim", "roof")
WALL_KINDS = ("wall", "door", "window", "secret", "terrain")
LEVEL_FIELDS = ("id", "name", "elevation_ft", "cells", "walls", "lights", "regions", "props")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MATERIALS_PATH = Path(__file__).resolve().parents[2] / "assets" / "materials.json"
WARN = "warning: "
_TOL = 0.01          # px of slack on "inside the map" (coordinates rounded to 2 decimals)
_EDGE_TOL = 1.0      # px of slack when matching a door to a cell edge
_MIN_WALL = 0.5     # px: exports round to 2 decimals, so anything shorter is degenerate


class LayoutError(ValueError):
    """The file cannot be used. ``pointer`` is the JSON-pointer-style location ("" for the whole file)."""

    def __init__(self, pointer: str, message: str):
        self.pointer = pointer
        self.message = message
        super().__init__(f"{pointer or '/'}: {message}" if pointer else f"/: {message}")


@dataclass
class Layout:
    """A layout file held as plain dicts and lists (``data``), so edits are ordinary dict edits."""

    data: dict

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def grid(self) -> Grid:
        return grid_from(self.data["grid"])

    @property
    def levels(self) -> list:
        return self.data["levels"]

    @property
    def legend(self) -> dict:
        """{material id: character} as written in the file."""
        return self.data["legend"]

    @property
    def materials(self) -> list[str]:
        """The material ids this file uses, in legend order."""
        return list(self.data["legend"])

    def chars(self) -> dict:
        """{character: material id}."""
        return {ch: mid for mid, ch in self.data["legend"].items()}


@lru_cache(maxsize=1)
def _materials() -> dict:
    return json.loads(MATERIALS_PATH.read_text(encoding="utf-8-sig"))["materials"]


def materials() -> dict:
    """The known materials, ``{id: {name, seg_color, guide_color, solid, height}}`` (a copy)."""
    return {k: dict(v) for k, v in _materials().items()}


def grid_from(d: dict) -> Grid:
    """The `Grid` for a layout's ``grid`` block (raises ValueError or KeyError when the block is unusable)."""
    return Grid(d["type"], d["px"], d["cols"], d["rows"], d.get("offset", "odd"))


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _point(v) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(_num(x) for x in v)


# ---- load / save --------------------------------------------------------------

def load(path) -> Layout:
    """Read a layout file. Raises `LayoutError` when it is unreadable or its basic shape is wrong."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise LayoutError("", f"cannot read {path} ({e.strerror or e})") from None
    except UnicodeDecodeError:
        raise LayoutError("", f"{path.name} is not UTF-8 text") from None
    try:
        data = json.loads(text)
    except ValueError as e:
        raise LayoutError("", f"{path.name} is not valid JSON ({e})") from None
    if not isinstance(data, dict):
        raise LayoutError("", "a layout file must be one JSON object")
    if data.get("version") != VERSION:
        raise LayoutError("/version", f"must be {VERSION}, got {data.get('version')!r}")
    if not _text(data.get("name")):
        raise LayoutError("/name", "must be non-empty text")
    g = data.get("grid")
    if not isinstance(g, dict):
        raise LayoutError("/grid", "must be an object {type, px, cols, rows, offset}")
    try:
        grid_from(g)
    except (KeyError, ValueError) as e:
        raise LayoutError("/grid", f"is not a usable grid ({e.args[0] if e.args else e})") from None
    if not isinstance(data.get("legend"), dict):
        raise LayoutError("/legend", "must be an object {material id: character}")
    levels = data.get("levels")
    if not isinstance(levels, list):
        raise LayoutError("/levels", "must be a list")
    for i, lv in enumerate(levels):
        if not isinstance(lv, dict):
            raise LayoutError(f"/levels/{i}", "must be an object")
    return Layout(data)


def save(layout: Layout, path) -> Path:
    """Write the layout as UTF-8 JSON (no BOM), atomically: the old file stays until the new one is complete."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(layout.data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


# ---- validate ------------------------------------------------------------------

def is_warning(message: str) -> bool:
    return message.startswith(WARN)


def validate(layout: Layout) -> list[str]:
    """Every problem in the layout, errors and ``warning: `` notes, each starting with its location."""
    out: list[str] = []
    data = layout.data
    mats = _materials()

    def err(ptr, msg):
        out.append(f"{ptr}: {msg}")

    def warn(ptr, msg):
        out.append(f"{WARN}{ptr}: {msg}")

    if data.get("version") != VERSION:
        err("/version", f"must be {VERSION}, got {data.get('version')!r}")
    if not _text(data.get("name")):
        err("/name", "must be non-empty text")
    try:
        grid = grid_from(data["grid"])
    except (KeyError, TypeError, ValueError) as e:
        err("/grid", f"is not a usable grid ({e.args[0] if e.args else e})")
        return out
    width, height = grid.size_px

    legend = data.get("legend")
    chars: dict[str, str] = {}
    if not isinstance(legend, dict):
        err("/legend", "must be an object {material id: character}")
        legend = {}
    for mid, ch in legend.items():
        ptr = f"/legend/{mid}"
        if mid not in mats:
            err(ptr, f"unknown material (known: {', '.join(mats)})")
        if not (isinstance(ch, str) and len(ch) == 1 and not ch.isspace() and ch.isprintable()):
            err(ptr, f"must be one visible character, got {ch!r}")
        elif ch in chars:
            err(ptr, f"character {ch!r} is already used by {chars[ch]!r}")
        else:
            chars[ch] = mid

    levels = data.get("levels")
    if not isinstance(levels, list) or not levels:
        err("/levels", "needs at least one level")
        levels = []
    seen_ids: dict = {}
    shared = None  # the shared-edge index, built only when a door or window needs it
    for li, lv in enumerate(levels):
        base = f"/levels/{li}"
        if not isinstance(lv, dict):
            err(base, "must be an object")
            continue
        lid = lv.get("id")
        if not _text(lid):
            err(f"{base}/id", "must be non-empty text")
        elif lid == "all":
            err(f"{base}/id", "the level id 'all' is reserved (export --level all means every level)")
        elif lid in seen_ids:
            err(f"{base}/id", f"duplicate level id {lid!r} (also /levels/{seen_ids[lid]})")
        else:
            seen_ids[lid] = li
        if not _text(lv.get("name")):
            err(f"{base}/name", "must be non-empty text")
        if not _num(lv.get("elevation_ft")):
            err(f"{base}/elevation_ft", "must be a number")
        if lv.get("map") is not None and not _text(lv["map"]):
            err(f"{base}/map", "must be a path or null")
        if lv.get("paint") is not None and not isinstance(lv["paint"], dict):
            err(f"{base}/paint", "must be an object or null")

        _grid_rows(lv.get("cells"), f"{base}/cells", grid, chars, err, legend_check=True)
        if lv.get("heights") is not None:
            _grid_rows(lv["heights"], f"{base}/heights", grid, {d: d for d in "0123456789"}, err,
                       legend_check=True, what="a height digit 0-9")

        walls = lv.get("walls", [])
        if not isinstance(walls, list):
            err(f"{base}/walls", "must be a list")
            walls = []
        for wi, w in enumerate(walls):
            ptr = f"{base}/walls/{wi}"
            if not isinstance(w, dict):
                err(ptr, "must be an object {a, b, kind, open}")
                continue
            ok = True
            for end in ("a", "b"):
                if not _point(w.get(end)):
                    err(ptr, f"{end} must be [x, y] in pixels")
                    ok = False
            kind = w.get("kind")
            if kind not in WALL_KINDS:
                err(ptr, f"kind must be one of {', '.join(WALL_KINDS)}, got {kind!r}")
            if "open" in w and not isinstance(w["open"], bool):
                err(ptr, "open must be true or false")
            if not ok:
                continue
            (ax, ay), (bx, by) = w["a"], w["b"]
            if any(not (-_TOL <= x <= width + _TOL) for x in (ax, bx)) or \
                    any(not (-_TOL <= y <= height + _TOL) for y in (ay, by)):
                err(ptr, f"wall {[ax, ay]} to {[bx, by]} is outside the map ({width}x{height} px)")
            elif math.hypot(bx - ax, by - ay) < _MIN_WALL:
                err(ptr, f"zero-length wall at {[ax, ay]}")
            elif kind in ("door", "window"):
                if shared is None:
                    shared = _shared_edges(grid)
                if not _on_shared_edge(shared, (ax, ay), (bx, by)):
                    warn(ptr, f"free-standing {kind}: it does not sit on an edge shared by two cells")

        lights = lv.get("lights", [])
        if not isinstance(lights, list):
            err(f"{base}/lights", "must be a list")
            lights = []
        for i, lt in enumerate(lights):
            ptr = f"{base}/lights/{i}"
            if not isinstance(lt, dict):
                err(ptr, "must be an object {x, y, radius_px, color, intensity}")
                continue
            if not (_num(lt.get("x")) and _num(lt.get("y"))):
                err(ptr, "x and y must be numbers")
            r = lt.get("radius_px")
            if not _num(r):
                err(f"{ptr}/radius_px", "must be a number")
            elif r <= 0:
                err(ptr, f"radius_px must be greater than 0, got {r}")
            if not (isinstance(lt.get("color"), str) and COLOR_RE.match(lt["color"])):
                err(f"{ptr}/color", f"must be #rrggbb, got {lt.get('color')!r}")
            it = lt.get("intensity")
            if not (_num(it) and 0 <= it <= 1):
                err(f"{ptr}/intensity", f"must be a number from 0 to 1, got {it!r}")

        regions = lv.get("regions", [])
        if not isinstance(regions, list):
            err(f"{base}/regions", "must be a list")
            regions = []
        for i, rg in enumerate(regions):
            ptr = f"{base}/regions/{i}"
            if not isinstance(rg, dict):
                err(ptr, "must be an object {name, cells}")
                continue
            if not _text(rg.get("name")):
                err(f"{ptr}/name", "must be non-empty text")
            cells = rg.get("cells")
            if not isinstance(cells, list):
                err(f"{ptr}/cells", "must be a list of [c, r]")
                continue
            bad = [c for c in cells if not (isinstance(c, (list, tuple)) and len(c) == 2 and all(_int(x) for x in c))]
            if bad:
                err(f"{ptr}/cells", f"each cell must be [c, r] whole numbers, got {bad[0]!r}")
                continue
            outside = [tuple(c) for c in cells if not grid.contains_cell(*c)]
            if outside:
                err(f"{ptr}/cells", f"cell {outside[0]} is outside the {grid.cols}x{grid.rows} grid"
                    + (f" (and {len(outside) - 1} more)" if len(outside) > 1 else ""))

        props = lv.get("props", [])
        if not isinstance(props, list):
            err(f"{base}/props", "must be a list")
            props = []
        prop_ids: dict = {}
        for i, pr in enumerate(props):
            ptr = f"{base}/props/{i}"
            if not isinstance(pr, dict):
                err(ptr, "must be an object {id, kind, label, x, y, w, h, rot_deg, asset}")
                continue
            pid = pr.get("id")
            if not _text(pid):
                err(f"{ptr}/id", "must be non-empty text")
            elif pid in prop_ids:
                err(f"{ptr}/id", f"duplicate prop id {pid!r} (also /levels/{li}/props/{prop_ids[pid]})")
            else:
                prop_ids[pid] = i
            if not _text(pr.get("kind")):
                err(f"{ptr}/kind", "must be non-empty text")
            if "label" in pr and not isinstance(pr["label"], str):
                err(f"{ptr}/label", "must be text")
            if pr.get("asset") is not None and not isinstance(pr["asset"], str):
                err(f"{ptr}/asset", "must be a path or null")
            if "models" in pr:
                ms = pr["models"]
                if not isinstance(ms, list) or not all(
                        isinstance(m, dict) and _text(m.get("id")) and _text(m.get("commercial_output"))
                        for m in ms):
                    err(f"{ptr}/models", "must be a list of {id, commercial_output} objects (both non-empty text)")
            box = [pr.get(k) for k in ("x", "y", "w", "h")]
            rot = pr.get("rot_deg", 0)
            if not all(_num(v) for v in box):
                err(ptr, "x, y, w and h must be numbers")
            elif not _num(rot):
                err(ptr, "rot_deg must be a number")
            elif box[2] <= 0 or box[3] <= 0:
                err(ptr, f"w and h must be greater than 0, got {box[2]}x{box[3]}")
            else:
                x0, y0, x1, y1 = _rotated_extent(*box, rot)
                if x0 < -_TOL or y0 < -_TOL or x1 > width + _TOL or y1 > height + _TOL:
                    err(ptr, f"box x={box[0]} y={box[1]} w={box[2]} h={box[3]} rot={rot} is outside the map "
                             f"({width}x{height} px)")

    _check_art(data.get("art"), err)
    meta = data.get("meta")
    if meta is not None:
        if not isinstance(meta, dict):
            err("/meta", "must be an object {seed, generator, brief, created}")
        else:
            if meta.get("seed") is not None and not _int(meta["seed"]):
                err("/meta/seed", "must be a whole number or null")
            for k in ("generator", "brief", "created"):
                if meta.get(k) is not None and not isinstance(meta[k], str):
                    err(f"/meta/{k}", "must be text or null")
    return out


def errors_of(problems: list[str]) -> list[str]:
    return [m for m in problems if not is_warning(m)]


def _grid_rows(rows, ptr, grid, allowed, err, legend_check, what="a character from the legend") -> None:
    if not isinstance(rows, list) or not all(isinstance(r, str) for r in rows):
        err(ptr, "must be a list of row strings, one character per cell")
        return
    if len(rows) != grid.rows:
        err(ptr, f"expected {grid.rows} rows (grid rows), got {len(rows)}")
    for i, row in enumerate(rows):
        if len(row) != grid.cols:
            err(f"{ptr}/{i}", f"expected {grid.cols} characters (grid cols), got {len(row)}")
        elif legend_check:
            bad = [(j, ch) for j, ch in enumerate(row) if ch not in allowed]
            if bad:
                uniq = sorted({ch for _, ch in bad})
                err(f"{ptr}/{i}", f"{', '.join(map(repr, uniq))} is not {what} (first at column {bad[0][0]})")


def _rotated_extent(x, y, w, h, rot_deg):
    """Bounding box of a w*h box with top-left (x, y), rotated about its centre."""
    cx, cy = x + w / 2, y + h / 2
    t = math.radians(rot_deg)
    ex = abs(w / 2 * math.cos(t)) + abs(h / 2 * math.sin(t))
    ey = abs(w / 2 * math.sin(t)) + abs(h / 2 * math.cos(t))
    return cx - ex, cy - ey, cx + ex, cy + ey


def art_record(lay, level: dict) -> str | None:
    """The painted-map path recorded for a level: its ``map``, else ``art.map`` for the first level, else None.
    The one place this rule lives; check, export and anim all resolve their image through it."""
    rec = level.get("map")
    if not rec and level is lay.levels[0]:
        art = lay.data.get("art")
        rec = art.get("map") if isinstance(art, dict) else None
    return rec or None


def _check_art(art, err) -> None:
    if art is None:
        return
    if not isinstance(art, dict):
        err("/art", "must be an object {map, layers}")
        return
    if art.get("map") is not None and not isinstance(art["map"], str):
        err("/art/map", "must be a path or null")
    layers = art.get("layers", [])
    if not isinstance(layers, list):
        err("/art/layers", "must be a list")
        return
    for i, ly in enumerate(layers):
        ptr = f"/art/layers/{i}"
        if not isinstance(ly, dict):
            err(ptr, "must be an object {kind, path, x, y, w, h}")
            continue
        if ly.get("kind") not in LAYER_KINDS:
            err(f"{ptr}/kind", f"must be one of {', '.join(LAYER_KINDS)}, got {ly.get('kind')!r}")
        for k in ("material", "mask", "level", "model"):
            if ly.get(k) is not None and not _text(ly[k]):
                err(f"{ptr}/{k}", "must be text")
        if not _text(ly.get("path")):
            err(f"{ptr}/path", "must be a path")
        vals = [ly.get(k) for k in ("x", "y", "w", "h")]
        if not all(_num(v) for v in vals):
            err(ptr, "x, y, w and h must be numbers")
        elif vals[2] <= 0 or vals[3] <= 0:
            err(ptr, "w and h must be greater than 0")


def _shared_edges(grid: Grid) -> dict:
    """Edges between two cells, bucketed by rounded midpoint: {(mx, my): [(p, q), ...]}."""
    index: dict = {}
    for c, r in grid.cells():
        for p, q, other in grid.edges(c, r):
            if other is not None:
                key = (round((p[0] + q[0]) / 2), round((p[1] + q[1]) / 2))
                index.setdefault(key, []).append((p, q))
    return index


def _near(a, b) -> bool:
    return abs(a[0] - b[0]) <= _EDGE_TOL and abs(a[1] - b[1]) <= _EDGE_TOL


def _on_shared_edge(index: dict, a, b) -> bool:
    """True when a-b is one shared edge, or runs along several collinear shared edges end to end."""
    mx, my = round((a[0] + b[0]) / 2), round((a[1] + b[1]) / 2)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for p, q in index.get((mx + dx, my + dy), ()):
                if (_near(a, p) and _near(b, q)) or (_near(a, q) and _near(b, p)):
                    return True
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    spans = []
    for edges in index.values():
        for p, q in edges:
            ts = []
            for x, y in (p, q):
                t = (x - a[0]) * ux + (y - a[1]) * uy
                if abs((x - a[0]) * uy - (y - a[1]) * ux) > _EDGE_TOL or not -_EDGE_TOL <= t <= length + _EDGE_TOL:
                    break
                ts.append(t)
            else:
                spans.append((min(ts), max(ts)))
    reach = 0.0
    for t0, t1 in sorted(spans):
        if t0 > reach + _EDGE_TOL:
            return False
        reach = max(reach, t1)
    return reach >= length - _EDGE_TOL
