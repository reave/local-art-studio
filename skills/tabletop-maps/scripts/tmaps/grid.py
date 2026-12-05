"""Grid geometry for battle maps: square, hex flat-top and hex pointy-top.

Coordinates are continuous pixels, origin at the top-left corner of the map image, y down. Pixel i
covers [i, i+1), so a vertex or edge can sit exactly on x == width or y == height. (Pillow's
ImageDraw.polygon uses the same convention, so draw these polygons unshifted; only ellipse and 1 px
line, which Pillow centres on integer coordinates, need a -0.5 shift. See references/grids.md.) A cell is addressed (c, r) = (column, row), both 0-based.

`px` means:
  * square: the side length of a cell;
  * hex: the distance between two opposite FLAT sides of a hex. This is the quantity Foundry VTT
    calls `grid.size` (see references/grids.md), so exports never convert it.

Hex layouts (s = px, k = 2/sqrt(3)):
  * hex-flat (flat-topped, cells form columns): cell width k*s, height s; column stride 0.75*k*s.
  * hex-pointy (pointy-topped, cells form rows): cell width s, height k*s; row stride 0.75*k*s.
  * The image's top-left corner is Foundry's scene origin, and the cell centres lie exactly on
    Foundry's lattice for `foundry_type` (padding 0), with no translation. In that lattice the
    "odd" types (HEXODDQ/HEXODDR) put column/row 0 half a cell down/right of column/row 1, so
    "odd" leaves a half-hex notch at the top-left. "even" (HEXEVENQ/HEXEVENR) shifts column/row 1.
    size_px includes the half cell that the shifted columns/rows add.
Every cell lies fully inside `size_px`.
"""
from __future__ import annotations

import math
from typing import Iterator

GRID_TYPES = ("square", "hex-flat", "hex-pointy")
OFFSETS = ("odd", "even")
_K = 2.0 / math.sqrt(3.0)

#: Foundry CONST.GRID_TYPES value for each (grid type, offset), recorded in references/grids.md.
FOUNDRY_TYPE = {
    ("square", "odd"): 1, ("square", "even"): 1,
    ("hex-pointy", "odd"): 2, ("hex-pointy", "even"): 3,
    ("hex-flat", "odd"): 4, ("hex-flat", "even"): 5,
}


def _ceil(v: float) -> int:
    """Round up to whole pixels, ignoring float dust (so 3x6.000000000001 stays 6)."""
    return int(math.ceil(round(v, 6)))


class Grid:
    def __init__(self, type: str, px: int, cols: int, rows: int, offset: str = "odd"):
        if type not in GRID_TYPES:
            raise ValueError(f"grid type must be one of {GRID_TYPES}, got {type!r}")
        if offset not in OFFSETS:
            raise ValueError(f"offset must be 'odd' or 'even', got {offset!r}")
        for name, v in (("px", px), ("cols", cols), ("rows", rows)):
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError(f"{name} must be an int, got {v!r}")
            if v < 1:
                raise ValueError(f"{name} must be at least 1, got {v}")
        self.type = type
        self.px = px
        self.cols = cols
        self.rows = rows
        self.offset = offset
        # index parity of the shifted columns/rows: "odd" shifts index 0, "even" index 1 (see module doc)
        self._parity = 0 if offset == "odd" else 1
        s = float(px)
        if type == "square":
            self._w, self._h = s, s
        elif type == "hex-flat":
            self._w, self._h = _K * s, s
        else:
            self._w, self._h = s, _K * s

    # ---- layout helpers -------------------------------------------------
    def _shifted(self, c: int, r: int) -> bool:
        if self.type == "hex-flat":
            return c % 2 == self._parity
        if self.type == "hex-pointy":
            return r % 2 == self._parity
        return False

    @property
    def foundry_type(self) -> int:
        """Foundry CONST.GRID_TYPES value whose lattice these cells lie on."""
        return FOUNDRY_TYPE[(self.type, self.offset)]

    def _has_shift(self) -> bool:
        """True when at least one column (flat) or row (pointy) is shifted."""
        n = self.cols if self.type == "hex-flat" else self.rows
        return n > self._parity  # shifted index is 0 ('odd') or 1 ('even')

    @property
    def size_px(self) -> tuple[int, int]:
        s = float(self.px)
        if self.type == "square":
            return _ceil(self.cols * s), _ceil(self.rows * s)
        if self.type == "hex-flat":
            w = 0.75 * self._w * (self.cols - 1) + self._w
            h = self.rows * s + (s / 2 if self._has_shift() else 0.0)
        else:
            w = self.cols * s + (s / 2 if self._has_shift() else 0.0)
            h = 0.75 * self._h * (self.rows - 1) + self._h
        return _ceil(w), _ceil(h)

    # ---- geometry -------------------------------------------------------
    def center(self, c: int, r: int) -> tuple[float, float]:
        s = float(self.px)
        if self.type == "square":
            return (c + 0.5) * s, (r + 0.5) * s
        if self.type == "hex-flat":
            return self._w / 2 + 0.75 * self._w * c, s / 2 + s * r + (s / 2 if self._shifted(c, r) else 0.0)
        return s / 2 + s * c + (s / 2 if self._shifted(c, r) else 0.0), self._h / 2 + 0.75 * self._h * r

    def polygon(self, c: int, r: int) -> list[tuple[float, float]]:
        x, y = self.center(c, r)
        hw, hh = self._w / 2, self._h / 2
        if self.type == "square":
            return [(x - hw, y - hh), (x + hw, y - hh), (x + hw, y + hh), (x - hw, y + hh)]
        if self.type == "hex-flat":
            q = self._w / 4
            return [(x - hw, y), (x - q, y - hh), (x + q, y - hh), (x + hw, y), (x + q, y + hh), (x - q, y + hh)]
        q = self._h / 4
        return [(x, y - hh), (x + hw, y - q), (x + hw, y + q), (x, y + hh), (x - hw, y + q), (x - hw, y - q)]

    def contains_cell(self, c: int, r: int) -> bool:
        return 0 <= c < self.cols and 0 <= r < self.rows

    # ---- point lookup ---------------------------------------------------
    def cell_at(self, x: float, y: float) -> tuple[int, int] | None:
        """The cell containing the point, or None when it is off the map or in an empty notch."""
        if self.type == "square":
            c, r = math.floor(x / self.px), math.floor(y / self.px)
        else:
            c, r = self._hex_cell(x, y)
        return (c, r) if self.contains_cell(c, r) else None

    def _hex_cell(self, x: float, y: float) -> tuple[int, int]:
        """Cube-rounded hex lookup in this grid's own frame (see references/grids.md)."""
        s = float(self.px)
        odd = self._parity == 1  # True: the odd-indexed rows/columns are the shifted ones
        if self.type == "hex-pointy":
            x0 = s / 2 if odd else s
            rf = (y - self._h / 2) / (0.75 * self._h)
            qf = (x - x0) / s - rf / 2
        else:
            y0 = s / 2 if odd else s
            qf = (x - self._w / 2) / (0.75 * self._w)
            rf = (y - y0) / s - qf / 2
        q, r = _axial_round(qf, rf)
        if self.type == "hex-pointy":
            j = q + (r - (r & 1)) // 2 if odd else q + (r + (r & 1)) // 2
            return j, r
        i = r + (q - (q & 1)) // 2 if odd else r + (q + (q & 1)) // 2
        return q, i

    # ---- topology -------------------------------------------------------
    def edges(self, c: int, r: int) -> list[tuple[tuple[float, float], tuple[float, float], tuple[int, int] | None]]:
        """Each polygon edge with the cell across it (None on the map border)."""
        poly = self.polygon(c, r)
        cx, cy = self.center(c, r)
        out = []
        for k, p in enumerate(poly):
            p2 = poly[(k + 1) % len(poly)]
            mx, my = (p[0] + p2[0]) / 2, (p[1] + p2[1]) / 2
            out.append((p, p2, self.cell_at(2 * mx - cx, 2 * my - cy)))
        return out

    def neighbours(self, c: int, r: int, diagonal: bool = False) -> list[tuple[int, int]]:
        """Edge-adjacent cells on the map: 4 for square, 6 for hex.

        On a square grid `diagonal=True` gives the 8-cell Moore neighbourhood. It is ignored on hex.
        """
        if diagonal and self.type == "square":
            return [(c + dc, r + dr) for dr in (-1, 0, 1) for dc in (-1, 0, 1)
                    if (dc or dr) and self.contains_cell(c + dc, r + dr)]
        return [n for _, _, n in self.edges(c, r) if n is not None]

    def cells(self) -> Iterator[tuple[int, int]]:
        for r in range(self.rows):
            for c in range(self.cols):
                yield c, r

    def __repr__(self) -> str:
        return f"Grid({self.type!r}, px={self.px}, cols={self.cols}, rows={self.rows}, offset={self.offset!r})"


def _axial_round(qf: float, rf: float) -> tuple[int, int]:
    sf = -qf - rf
    q, r, s = round(qf), round(rf), round(sf)
    dq, dr, ds = abs(q - qf), abs(r - rf), abs(s - sf)
    if dq > dr and dq > ds:
        q = -r - s
    elif dr > ds:
        r = -q - s
    return int(q), int(r)
