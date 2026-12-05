"""Universal VTT (.dd2vtt / .uvtt) export, format 0.3. Field meanings and sources: references/formats.md.

Coordinates are grid units: pixels divided by ``px``, origin at the image's top-left corner.
"""
from __future__ import annotations

import base64
import json
import math
import os
import tempfile
from pathlib import Path

from . import export_walls, find_level, image_info, open_rgb

FORMAT = 0.3
CHAIN_TOL_PX = 0.01
DIGITS = 6                      # grid-unit decimals (Dungeondraft writes 6)
B64_CHUNK = 3 * 1024 * 1024     # bytes per base64 step: a multiple of 3, so chunks join without padding
WALL_KINDS = ("wall",)
OBJECT_KINDS = ("terrain",)
PORTAL_KINDS = ("door", "secret", "window")


def _pt(x, y, px) -> dict:
    return {"x": round(x / px, DIGITS) + 0.0, "y": round(y / px, DIGITS) + 0.0}


class _Points:
    """Endpoints merged when they lie within ``tol`` of each other (first one seen wins)."""

    def __init__(self, tol: float):
        self.tol = tol
        self.points: list = []
        self._buckets: dict = {}

    def id(self, p) -> int:
        bx, by = math.floor(p[0] / self.tol), math.floor(p[1] / self.tol)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for pid in self._buckets.get((bx + dx, by + dy), ()):
                    q = self.points[pid]
                    if math.hypot(q[0] - p[0], q[1] - p[1]) <= self.tol:
                        return pid
        self.points.append((float(p[0]), float(p[1])))
        pid = len(self.points) - 1
        self._buckets.setdefault((bx, by), []).append(pid)
        return pid


def chain(segments, tol: float = CHAIN_TOL_PX) -> list[list[tuple[float, float]]]:
    """Join segments that share an end (within ``tol`` px) into polylines; every segment is used once.

    Walks start at odd-degree points (open ends and T-junctions) so open runs come out whole; what is left are
    loops, which close on their first point.
    """
    pts = _Points(tol)
    segs = [(pts.id(a), pts.id(b)) for a, b in segments]
    adj: dict = {}
    for i, (u, v) in enumerate(segs):
        if u == v:
            continue
        adj.setdefault(u, []).append(i)
        adj.setdefault(v, []).append(i)
    used = [u == v for u, v in segs]

    def walk(start):
        line, cur = [start], start
        while True:
            nxt = next((i for i in adj.get(cur, ()) if not used[i]), None)
            if nxt is None:
                return line
            used[nxt] = True
            u, v = segs[nxt]
            cur = v if u == cur else u
            line.append(cur)

    lines = []
    for u in [p for seg in segs for p in seg]:
        if len(adj.get(u, ())) % 2 == 1:
            while any(not used[i] for i in adj[u]):
                lines.append(walk(u))
    for i, (u, _) in enumerate(segs):
        if not used[i]:
            lines.append(walk(u))
    return [[pts.points[p] for p in line] for line in lines if len(line) >= 2]


def grid_units(n: int, px: float) -> float:
    """``n / px`` at full precision, nudged up by a few ulps when needed so that ``result * px`` is ``n`` or a hair
    above it, never below: readers compute the image size as ``map_size * pixels_per_grid``, and dd-import's canvas
    truncates it (670.9999999999999 would lose a pixel column)."""
    f = n / px
    cand = f
    for _ in range(16):
        if cand * px >= n:
            return cand
        cand = math.nextafter(cand, math.inf)
    return f


def _color(hex_rgb: str) -> str:
    return "ff" + hex_rgb.lstrip("#").lower()


def portal(w, px) -> dict:
    (ax, ay), (bx, by) = w["a"], w["b"]
    # closed false means "window" to every UVTT reader, so doors (open in the layout or not) start closed
    closed = w["kind"] != "window"
    return {"position": _pt((ax + bx) / 2, (ay + by) / 2, px),
            "bounds": [_pt(ax, ay, px), _pt(bx, by, px)],
            "rotation": round(math.atan2(by - ay, bx - ax), DIGITS) + 0.0,
            "closed": closed,
            "freestanding": False}


def to_uvtt(layout, art, level) -> dict:
    """The UVTT document for one level. ``art`` is the map image path (embedded as base64 PNG), or None to leave
    ``image`` out (``write_uvtt`` streams it instead)."""
    level = find_level(layout, level)
    grid = layout.grid
    px = float(grid.px)
    w, h = grid.size_px
    walls = export_walls(level, convert=lambda x, y: (round(x / px, DIGITS) * px, round(y / px, DIGITS) * px))

    def lines(kinds):
        segs = [(tuple(x["a"]), tuple(x["b"])) for x in walls if x["kind"] in kinds]
        return [[_pt(x, y, px) for x, y in line] for line in chain(segs)]

    doc = {
        "format": FORMAT,
        "resolution": {"map_origin": {"x": 0, "y": 0},
                       "map_size": {"x": grid_units(w, px), "y": grid_units(h, px)},
                       "pixels_per_grid": grid.px},
        "line_of_sight": lines(WALL_KINDS),
        "objects_line_of_sight": lines(OBJECT_KINDS),
        "portals": [portal(x, px) for x in walls if x["kind"] in PORTAL_KINDS],
        "environment": {"baked_lighting": False, "ambient_light": "ffffffff"},
        "lights": [{"position": _pt(lt["x"], lt["y"], px),
                    "range": round(lt["radius_px"] / px, DIGITS) + 0.0,
                    "intensity": lt["intensity"],
                    "color": _color(lt["color"]),
                    "shadows": True} for lt in level.get("lights", [])],
    }
    if art is not None:
        doc["image"] = base64.b64encode(_png_bytes(art)).decode("ascii")
    return doc


def _png_bytes(art) -> bytes:
    import io

    _, fmt = image_info(art)
    if fmt == "PNG":
        return Path(art).read_bytes()
    buf = io.BytesIO()
    open_rgb(art).save(buf, "PNG", compress_level=6)
    return buf.getvalue()


def png_source(art, work) -> Path:
    """A PNG file of the map: the art itself when it is a PNG, else a converted copy in ``work``."""
    _, fmt = image_info(art)
    if fmt == "PNG":
        return Path(art)
    Path(work).mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkstemp(dir=work, prefix="uvtt-", suffix=".png")[1])
    im = open_rgb(art)
    im.save(out, "PNG", compress_level=6)
    del im
    return out


def _stream_b64(src: Path, f) -> None:
    with open(src, "rb") as img:
        while True:
            chunk = img.read(B64_CHUNK)
            if not chunk:
                return
            f.write(base64.b64encode(chunk).decode("ascii"))


def write_uvtt(layout, art, level, out, work=None) -> list[str]:
    """Write ``out`` (.dd2vtt) atomically, streaming the image as base64 so a huge map is never held three times.
    Returns notes for the user."""
    level = find_level(layout, level)
    out = Path(out)
    doc = to_uvtt(layout, None, level)
    src = png_source(art, work if work is not None else out.parent)
    head = json.dumps(doc, ensure_ascii=False)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(head[:-1])
            f.write(', "image": "')
            _stream_b64(src, f)
            f.write('"}\n')
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return notes_for(layout, level)


def notes_for(layout, level) -> list[str]:
    notes = []
    walls = level.get("walls", [])
    n_open = sum(1 for w in walls if w.get("kind") in ("door", "secret") and w.get("open"))
    if n_open:
        notes.append(f"note: doors start closed ({n_open} open in the layout); open them in the VTT")
    if any(w.get("kind") == "terrain" for w in walls):
        notes.append("note: terrain walls are written as objects_line_of_sight (Roll20: barriers that block "
                     "movement, not sight; dd-import's single-file import ignores them, so use the Foundry scene "
                     "for Foundry)")
    n_secret = sum(1 for w in level.get("walls", []) if w.get("kind") == "secret")
    if n_secret:
        notes.append(f"note: UVTT has no secret doors; {n_secret} secret door{'s' if n_secret != 1 else ''} "
                     f"written as ordinary doors")
    layers = (layout.data.get("art") or {}).get("layers") or []
    if layers:
        notes.append(f"note: UVTT has no layers; {len(layers)} roof/animation layer"
                     f"{'s' if len(layers) != 1 else ''} left out (the generic package carries them)")
    if layout.grid.type != "square":
        notes.append("note: UVTT has no grid type; set the scene or page to hex after import (see the .hex-grid.txt)")
    return notes


def hex_note(layout) -> str:
    g = layout.grid
    orient = "flat-topped hexes in columns" if g.type == "hex-flat" else "pointy-topped hexes in rows"
    return (f"{layout.name}\n\n"
            f"This map uses a hex grid: {orient}, offset \"{g.offset}\", {g.px} px between opposite flat sides.\n"
            f"Universal VTT files have no grid type, so the importer will assume squares.\n\n"
            f"After importing:\n"
            f"- Foundry VTT: in the scene's Grid settings choose grid type {g.foundry_type} "
            f"(CONST.GRID_TYPES.{_foundry_type_name(g.foundry_type)}), grid size {g.px}.\n"
            f"- Roll20: open Page Settings and switch the grid to hex in the matching orientation, then check that "
            f"the cells line up with the painted hexes.\n")


def _foundry_type_name(t: int) -> str:
    return {1: "SQUARE", 2: "HEXODDR", 3: "HEXEVENR", 4: "HEXODDQ", 5: "HEXEVENQ"}[t]
