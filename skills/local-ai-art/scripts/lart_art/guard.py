"""Generic asset guard: checks a generated sprite, walk-cycle strip or plate before it may replace the kept file.

A project opts in with an `artguard.json` at its root (the nearest one above the asset wins):
  {"scope": [globs], "kinds": {glob: "cycle" | "sprite" | "plate"}, "thresholds": {...}}
Paths are relative to the folder that holds artguard.json. `approved.json` beside it records the versions a person
approved (and baselines); new versions are compared with them. A copy to start from: assets/artguard.example.json.

Two kinds of check:
  absolute   the asset against itself: feet on one baseline, one size in every cell, clean alpha edges (no dark
             matte rim, no green spill), one piece per cell, no frame that pops or doubles, the loop closing,
             colours that stay the same person (identity drift)
  approved   the asset against its approved version: same size and baseline, same colours, no worse numbers.
             A failure the approved version already had is KNOWN: reported, not blocking while no worse.

Thresholds start at the defaults in DEFAULTS and may only be TIGHTENED in artguard.json. Loosening any of them
needs `"owner_ok": "<the owner's words>"` in the same file; without it the config is refused.

`approve` records the person's approval. It runs ONLY on the user's own typed words in chat (--said), never on a
relayed or paraphrased message and never on Claude's own judgement that an asset looks fine.

Needs numpy, Pillow and scipy only (no git: the asset's sha256 identifies the approved version).
"""
import fnmatch
import glob
import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from lart_art import alpha, metrics

KINDS = ("cycle", "sprite", "plate")
CONFIG_NAME = "artguard.json"
APPROVED_NAME = "approved.json"

# Absolute thresholds (calibrated on the source project's cycle strips). "size" is a minimum; every other number is a
# maximum.
DEFAULTS = {
    "feet": 2,             # px: every cell's lowest opaque row on one baseline
    "size": 0.92,          # shortest figure height / the median figure height
    "dark_rim": 0.10,      # share of edge pixels much darker than the colour beside them (a keying matte)
    "dark_rim_warn": 0.06,  # a sprite warns above this (painted line art has dark edges too: look before acting)
    "green_spill": 0.12,   # share of edge pixels still green (the keyed background)
    "green_warn": 0.03,    # warns above this
    "blobs": 1,            # opaque pieces per cell (2+: a detached part or a second figure)
    "drift": 22,           # 0..255: a cell's colours away from the strip's median colours (identity)
    **metrics.LIMITS,      # pop, spike, seam, jitter
}
_MINIMUMS = {"size"}

# Against the approved version
APPROVED_HEIGHT = 0.05    # max relative change of the median figure height
APPROVED_COLOUR = 18      # 0..255 mean colour per band
APPROVED_WORSE = 1.3      # smoothness numbers may grow at most this much
_FLOOR = {"jitter": 0.15, "pop": 1.5, "spike": 1.3, "drift": 6}
# A fail code the approved version already had is known. It stays non-blocking only while this asset's number for
# that code is no worse: code -> (summary key, True when a bigger number is worse).
_KNOWN_NUMBER = {"alpha-dark-rim": ("dark_rim", True), "alpha-green-spill": ("green_spill", True),
                 "blobs": ("blobs", True), "feet-baseline": ("feet_spread", True),
                 "size-consistency": ("size_ratio", False)}
_EPS = 1e-6

NO_PROJECT = ("no {name} found above {path}: --guard needs a project file. Copy assets/{example} (in the skill "
              "folder) to the project root as {name}, then edit its scope and kinds.")


class ShipError(OSError):
    """Moving the checked result into place failed (a locked or unwritable file). The message says exactly how far
    it got: the kept file untouched with the candidate still beside it, or the new image in place with its map or
    sidecars not updated."""


class GuardError(Exception):
    """The guard can't run: no project file, a bad or loosened config, a missing kind, a bad approval."""


@dataclass
class Fail:
    code: str
    message: str
    known: bool = False

    def __str__(self):
        return f"{self.code}: {self.message}"


@dataclass
class Result:
    fails: list = field(default_factory=list)
    warns: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    @property
    def blocking(self):
        return [f for f in self.fails if not f.known]


# ---------------------------------------------------------------- names (defined once)
def candidate_path(out):
    """Where a producing command writes under --guard: `<out stem>.candidate<ext>` beside OUT."""
    p = Path(out)
    return str(p.with_name(p.stem + ".candidate" + p.suffix))


def rejected_path(out):
    """Where a failed candidate is kept: `<out stem>.rejected<ext>`."""
    p = Path(out)
    return str(p.with_name(p.stem + ".rejected" + p.suffix))


def clear_candidate(out):
    """Delete what a crashed run left beside OUT under the candidate name (`<stem>.candidate.*`): the image, its
    map and its sidecars, so a stale file is never moved or merged over the kept asset's files."""
    p = Path(out)
    for f in glob.glob(glob.escape(str(p.with_name(p.stem + ".candidate"))) + ".*"):
        try:
            os.remove(f)
        except OSError:
            pass


def sibling_map(path):
    """`<stem>.map.json` beside an image (what cut-cycle and loop-repick write, and what the guard keeps)."""
    return os.path.splitext(str(path))[0] + ".map.json"


def _base(path):
    return os.path.splitext(str(path))[0]


# ---------------------------------------------------------------- project and config
def find_project(path):
    """The folder of the nearest artguard.json above `path` (a file that may not exist yet)."""
    p = Path(path).resolve()
    start = p if p.is_dir() else p.parent
    for d in (start, *start.parents):
        if (d / CONFIG_NAME).is_file():
            return d
    raise GuardError(NO_PROJECT.format(name=CONFIG_NAME, path=p, example="artguard.example.json"))


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_config(root):
    """artguard.json -> {scope, kinds, thresholds (merged over DEFAULTS)}. GuardError when it is malformed or
    loosens a threshold without `owner_ok`."""
    raw = _read_json(Path(root) / CONFIG_NAME)
    if not isinstance(raw, dict):
        raise GuardError(f"{Path(root) / CONFIG_NAME} is not a JSON object")
    scope = raw.get("scope", [])
    kinds = raw.get("kinds", {})
    if not isinstance(scope, list) or not all(isinstance(s, str) for s in scope):
        raise GuardError(f"{CONFIG_NAME}: scope must be a list of globs")
    if not isinstance(kinds, dict) or any(v not in KINDS for v in kinds.values()):
        raise GuardError(f"{CONFIG_NAME}: kinds must map a glob to one of {', '.join(KINDS)}")
    th = dict(DEFAULTS)
    loosened = []
    for k, v in (raw.get("thresholds") or {}).items():
        if k not in DEFAULTS:
            raise GuardError(f"{CONFIG_NAME}: unknown threshold '{k}' (known: {', '.join(sorted(DEFAULTS))})")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise GuardError(f"{CONFIG_NAME}: threshold '{k}' must be a number, got {v!r}")
        looser = v < DEFAULTS[k] if k in _MINIMUMS else v > DEFAULTS[k]
        if looser:
            loosened.append(f"{k} {v} (default {DEFAULTS[k]})")
        th[k] = v
    if loosened and not str(raw.get("owner_ok") or "").strip():
        raise GuardError(f"{CONFIG_NAME} loosens {', '.join(loosened)}: thresholds may only be tightened unless the "
                         "owner's words are recorded as \"owner_ok\": \"<words>\" in the config")
    return {"scope": scope, "kinds": kinds, "thresholds": th}


def rel_key(root, path):
    """`path` relative to the project root, with forward slashes (the key in approved.json)."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        raise GuardError(f"{path} is not inside the project {root}") from None


def in_scope(key, cfg):
    return any(fnmatch.fnmatchcase(key, g) for g in cfg["scope"])


def kind_for(key, cfg):
    """The kind the config registers for this path (first matching glob), or None."""
    for g, kind in cfg["kinds"].items():
        if fnmatch.fnmatchcase(key, g):
            return kind
    return None


def prepare(out, default_kind):
    """Before any generation: find the project, validate its config, and settle the kind for OUT. A kind the config
    registers wins; a path outside scope uses the command's default; a path in scope with no registered kind is an
    error (unregistered). Returns the kind."""
    root = find_project(out)
    cfg = load_config(root)
    key = rel_key(root, out)
    kind = kind_for(key, cfg)
    if kind is None and in_scope(key, cfg):
        raise GuardError(f"{key} is in scope of {CONFIG_NAME} but no kind is registered for it: add a glob for it "
                         f"under \"kinds\" ({', '.join(KINDS)})")
    return kind or default_kind


# ---------------------------------------------------------------- approved.json
def approved_db(root):
    db = _read_json(Path(root) / APPROVED_NAME)
    return db if isinstance(db, dict) else {}


def _write_json(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- per-cell numbers
def _luma(c):
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def _cell(c):
    """Numbers for one uint8 RGBA cell: height, sole, dark rim, green spill, blobs, colour of each third."""
    c = c.astype(np.float32)
    a = c[..., 3] / 255
    op = a > 0.5
    if not op.any():
        return {"empty": True}
    rows = np.where(op.any(1))[0]
    top, sole = int(rows.min()), int(rows.max())
    h = sole - top + 1
    # edges: half-transparent pixels against the solid colour within 3 px (RGB read as stored, not premultiplied)
    edge = (a > 0.08) & (a < 0.92)
    solid = a > 0.95
    L = _luma(c)
    k = np.ones((7, 7), np.float32)
    cnt = ndimage.convolve(solid.astype(np.float32), k, mode="constant")
    sl = ndimage.convolve(L * solid, k, mode="constant") / np.maximum(cnt, 1e-6)
    e = edge & (cnt > 0) & (sl > 40)
    dark_rim = float(((L < 0.5 * sl) & e).sum() / max(1, int(e.sum())))
    # green spill: edge pixels whose hue is the keyed background's green
    r_, g_, b_ = c[..., 0], c[..., 1], c[..., 2]
    green = (g_ > r_ + 18) & (g_ > b_ + 18)
    spill = float((green & (a > 0.2) & edge).sum() / max(1, int((edge & (a > 0.2)).sum())))
    # pieces: opaque blobs of at least 2% of the biggest
    closed = ndimage.binary_closing(op, iterations=2)
    lab, n = ndimage.label(closed)
    if n > 1:
        main = int(alpha.largest_blob(closed.astype(np.uint8) * 255, 128).sum())
        sizes = ndimage.sum(closed, lab, range(1, n + 1))
        blobs = int((sizes >= 0.02 * main).sum())
    else:
        blobs = int(n)
    thirds = []
    for j in range(3):
        band = slice(top + h * j // 3, top + max(h * (j + 1) // 3, h * j // 3 + 1))
        px = c[band][op[band]][:, :3]
        thirds.append([float(v) for v in px.mean(0)] if len(px) else [0.0, 0.0, 0.0])
    return {"height": h, "sole": sole, "dark_rim": round(dark_rim, 4), "green_spill": round(spill, 4),
            "blobs": blobs, "colour": thirds}


def _drift(cells):
    """The worst cell's colours (three bands) against the strip's median colours, 0..255, and which cell."""
    cols = np.array([c["colour"] for c in cells], np.float32)
    dr = np.sqrt(((cols - np.median(cols, 0)) ** 2).mean(-1)).max(-1)
    return float(dr.max()), int(dr.argmax())


# ---------------------------------------------------------------- analysis
def _load_rgba(path):
    with Image.open(path) as im:
        return np.array(im.convert("RGBA"))


def _split_cycle(img, map_info):
    """(walking cells, all cells) of a strip, or a Fail when the map doesn't describe it."""
    n = (map_info or {}).get("cells")
    if not isinstance(n, int) or n < 1:
        return None, Fail("format", "a cycle needs its strip map (<name>.map.json with cells): cut it with "
                                    "cut-cycle or loop-repick")
    stand = (map_info or {}).get("stand_cell")
    total = n + 1 if isinstance(stand, int) and stand >= n else n
    h, w = img.shape[:2]
    if w % total:
        return None, Fail("format", f"width {w} is not {total} equal cells ({n} walking"
                                    + (" + 1 standing)" if total > n else ")"))
    cw = w // total
    allc = [img[:, i * cw:(i + 1) * cw] for i in range(total)]
    return (allc[:n], allc), None


def _analyse(path, kind, th, map_info=None):
    """(fails, warns, summary) of one image against itself."""
    try:
        img = _load_rgba(path)
    except Exception as e:  # unreadable, truncated, a decompression bomb
        return [Fail("format", f"can't read {path}: {e}")], [], {}
    H, W = img.shape[:2]
    summary = {"size": [W, H]}
    fails, warns = [], []
    if kind == "plate":
        if img[..., 3].max() == 0:
            return [Fail("empty", "the plate is fully transparent")], warns, summary
        step = max(1, int(np.sqrt(H * W / 1e6)))
        px = img[::step, ::step]
        opaque = px[..., 3] > 127
        if not opaque.any():  # the sample missed the opaque part, or nothing is over half opacity: use what shows
            px = img
            opaque = img[..., 3] > (127 if (img[..., 3] > 127).any() else 0)
        summary["colour"] = [[round(float(v), 1) for v in px[opaque][:, :3].mean(0)]]
        return fails, warns, summary
    if kind == "sprite":
        walk = all_cells = [img]
    else:
        got, err = _split_cycle(img, map_info)
        if err:
            return [err], warns, summary
        walk, all_cells = got
        if len(walk) < 3:
            return [Fail("format", f"a cycle needs at least 3 walking cells, the map says {len(walk)}")], warns, summary
    nums = [_cell(c) for c in all_cells]
    empty = [i for i, c in enumerate(nums) if c.get("empty")]
    if empty:
        return [Fail("empty-cell", f"cells {empty} have no opaque pixel")], warns, summary
    wn = nums[:len(walk)]
    if kind == "cycle":
        spread = metrics.feet_baseline_spread(walk)
        summary["feet_spread"] = int(spread)
        if spread > th["feet"]:
            soles = [c["sole"] for c in wn]
            fails.append(Fail("feet-baseline", f"soles span rows {min(soles)}..{max(soles)} ({spread} px, "
                                               f"limit {th['feet']})"))
        size = metrics.size_consistency(walk)
        summary["size_ratio"] = round(float(size), 4)
        if size < th["size"]:
            hs = [c["height"] for c in wn]
            fails.append(Fail("size-consistency", f"cell {int(np.argmin(hs))} is {size:.2f}x the median height "
                                                  f"(limit {th['size']})"))
    rim = max(c["dark_rim"] for c in nums)
    if kind == "cycle":
        if rim > th["dark_rim"]:
            fails.append(Fail("alpha-dark-rim", f"{rim:.1%} of edge pixels much darker than the colour beside "
                                                f"them (cell {int(np.argmax([c['dark_rim'] for c in nums]))})"))
    elif rim > th["dark_rim_warn"]:
        warns.append(Fail("alpha-dark-rim", f"{rim:.1%} of edge pixels much darker than beside them (painted line "
                                            "art counts too: look before acting)"))
    spill = max(c["green_spill"] for c in nums)
    if spill > th["green_spill"]:
        fails.append(Fail("alpha-green-spill", f"{spill:.1%} of edge pixels still green"))
    elif spill > th["green_warn"]:
        warns.append(Fail("alpha-green-spill", f"{spill:.1%} of edge pixels still green (fails above "
                                               f"{th['green_spill']:.0%})"))
    blobs = max(c["blobs"] for c in nums)
    if kind == "cycle" and blobs > th["blobs"]:
        bad = [i for i, c in enumerate(nums) if c["blobs"] > th["blobs"]]
        fails.append(Fail("blobs", f"cells {bad} have {blobs} separate pieces (a detached part or a second figure)"))
    seq = {}
    if kind == "cycle":
        s = metrics.smoothness(walk)
        drift, drift_cell = _drift(wn)
        seq = dict(s, drift=round(drift, 2))
        for key, code, what in (("pop", "continuity-pop", "one step is {v:.2f}x the median step"),
                                ("spike", "continuity-spike", "one cell is unlike both neighbours ({v:.2f})"),
                                ("seam", "loop-seam", "the wrap step is {v:.2f}x the median step"),
                                ("jitter", "smooth-jitter", "the pace between frames varies by {v:.2f} median steps")):
            if s[key] > th[key]:
                fails.append(Fail(code, what.format(v=s[key]) + f" (limit {th[key]})"))
        if drift > th["drift"]:
            fails.append(Fail("identity-drift", f"cell {drift_cell} colours {drift:.1f} away from the median "
                                                f"(limit {th['drift']})"))
    summary.update({"cells": len(walk), "height": float(np.median([c["height"] for c in wn])),
                    "sole": int(max(c["sole"] for c in wn)),
                    "colour": np.median(np.array([c["colour"] for c in wn]), 0).round(1).tolist(),
                    "dark_rim": rim, "green_spill": spill, "blobs": int(blobs)})
    if seq:
        summary["seq"] = {k: float(v) for k, v in seq.items()}
    return fails, warns, summary


def _against_approved(s, ap, th):
    """Fails for a version that is worse than the approved one's recorded numbers."""
    a = (ap or {}).get("numbers") or {}
    f = []
    if not a or not s:
        return f
    if s.get("cells", 0) < a.get("cells", 0):
        f.append(Fail("approved-cells", f"{s.get('cells')} cells, approved {a['cells']}"))
    if a.get("height") and s.get("height") and abs(s["height"] / a["height"] - 1) > APPROVED_HEIGHT:
        f.append(Fail("approved-size", f"median figure height {s['height']:.0f} px, approved {a['height']:.0f}"))
    if "sole" in a and "sole" in s and s["size"] == a["size"] and abs(s["sole"] - a["sole"]) > th["feet"]:
        f.append(Fail("approved-feet", f"baseline row {s['sole']}, approved {a['sole']}"))
    if s.get("size") != a.get("size") and "height" not in a:  # plates: the canvas itself
        f.append(Fail("approved-size", f"canvas {s['size'][0]}x{s['size'][1]}, approved {a['size'][0]}x{a['size'][1]}"))
    if "colour" in a and "colour" in s and np.shape(a["colour"]) == np.shape(s["colour"]):
        d = float(np.sqrt(((np.array(s["colour"]) - np.array(a["colour"])) ** 2).mean(-1)).max())
        if d > APPROVED_COLOUR:
            f.append(Fail("approved-identity", f"colours moved {d:.1f} from the approved version"))
    for k, floor in _FLOOR.items():
        if k in a.get("seq", {}) and k in s.get("seq", {}):
            lim = max(a["seq"][k] * APPROVED_WORSE, a["seq"][k] + floor * 0.2, floor)
            if s["seq"][k] > lim:
                f.append(Fail("approved-smoothness", f"{k} {s['seq'][k]} > {lim:.3f} (approved {a['seq'][k]})"))
    return f


def inspect(path, kind, thresholds=None, approved=None, map_info=None):
    """Result(fails, warns, summary) for one image. `approved` is its record from approved.json (or None):
    a fail whose code the approved version already had is marked known, and numbers worse than the approved
    version's add approved-* fails. A known fail whose number is worse than the approved version's blocks
    (approved-worse); a fail the approved version did not have is never excused."""
    th = dict(DEFAULTS, **(thresholds or {}))
    fails, warns, summary = _analyse(path, kind, th, map_info)
    if approved:
        known = {c for c, _ in approved.get("open_fails", [])}
        a = approved.get("numbers") or {}
        worse = []
        for f in fails:
            f.known = f.code in known
            key, bigger = _KNOWN_NUMBER.get(f.code, (None, True))
            if f.known and key in a and key in summary:
                was, now = a[key], summary[key]
                if (now > was + _EPS) if bigger else (now < was - _EPS):
                    worse.append(Fail("approved-worse", f"{f.code}: {key} {now} is worse than the approved {was}"))
        fails = fails + worse + _against_approved(summary, approved, th)
    return Result(fails, warns, summary)


def check(path, kind, thresholds=None, approved=None, map_info=None):
    """list[Fail] for one image (see inspect). A known fail is reported but not blocking."""
    return inspect(path, kind, thresholds, approved, map_info).fails


def check_file(path):
    """Check a file inside a project: its kind from artguard.json, its map and approved record found beside it."""
    root = find_project(path)
    cfg = load_config(root)
    key = rel_key(root, path)
    kind = kind_for(key, cfg)
    if kind is None:
        why = "in scope but" if in_scope(key, cfg) else "not in scope and"
        return key, Result([Fail("unregistered", f"{key} is {why} has no kind under \"kinds\" in {CONFIG_NAME}")])
    return key, inspect(path, kind, cfg["thresholds"], approved_db(root).get(key), _read_json(sibling_map(path)))


# ---------------------------------------------------------------- guard
def report(key, res):
    lines = [f"{'ok  ' if not res.blocking else 'FAIL'} {key}"]
    lines += [f"       {f}" for f in res.fails if not f.known]
    lines += [f"  known {f}" for f in res.fails if f.known]
    lines += [f"   warn {f}" for f in res.warns]
    return "\n".join(lines)


def _move(src, dst):
    if os.path.exists(src):
        os.replace(src, dst)
        return True
    return False


def _free_rejected(candidate, rej):
    """Rename the candidate to `rej`; when that name is locked (a viewer has the old .rejected open), use
    .rejected2, .rejected3 ... Returns the name used."""
    p = Path(rej)
    name = rej
    for n in range(2, 50):
        try:
            os.replace(candidate, name)
            return name
        except OSError as e:
            last = e
            name = str(p.with_name(p.stem[:-len(".rejected")] + f".rejected{n}" + p.suffix))
    raise last


def guard(candidate_path, kept_path, kind=None, *, accept=None, companions=(), map_info=None):
    """Check the candidate as the future `kept_path`.
    Pass (no blocking fail, or `accept` gives a reason to ship anyway): the candidate is moved over the kept asset and
    `<asset>.map.json` is written, merging `map_info` (or the map beside the candidate) with the guard's numbers;
    `accept` is recorded as acceptedDespite. Fail: the kept asset is untouched, the candidate stays beside it as
    `<name>.rejected<ext>` and the fails are printed. `companions` are suffixes such as ".tiles.png" that travel
    with the image. Returns True when the candidate shipped."""
    root = find_project(kept_path)
    cfg = load_config(root)
    key = rel_key(root, kept_path)
    kind = kind or kind_for(key, cfg)
    if map_info is None:
        map_info = _read_json(sibling_map(candidate_path))
    if kind is None:
        res = Result([Fail("unregistered", f"{key} has no kind under \"kinds\" in {CONFIG_NAME}")])
    else:
        res = inspect(candidate_path, kind, cfg["thresholds"], approved_db(root).get(key), map_info)
    blocking = res.blocking
    cand_map = sibling_map(candidate_path)
    print(report(key, res))  # first, on both paths: the report must survive a failed move
    if not blocking or accept:
        placed = False  # has the candidate replaced the kept image yet?
        try:
            os.replace(candidate_path, kept_path)
            placed = True
            for suf in companions:
                _move(_base(candidate_path) + suf, _base(kept_path) + suf)
            data = dict(map_info or {}, asset=key, kind=kind, size=res.summary.get("size"),
                        sha256=sha256(kept_path), numbers=res.summary,
                        guard={"known": [str(f) for f in res.fails if f.known], "warn": [str(f) for f in res.warns]})
            if blocking:
                data["acceptedDespite"] = {"fails": [[f.code, f.message] for f in blocking], "reason": accept}
            _write_json(sibling_map(kept_path), data)
        except OSError as e:
            if placed:
                raise ShipError(f"the new image is already in place at {kept_path} but its map or sidecars were "
                                f"not all updated ({e}); re-run the command to rewrite them") from e
            raise ShipError(f"the kept file {kept_path} is untouched and the candidate is still at "
                            f"{candidate_path} ({e})") from e
        try:
            if os.path.exists(cand_map):
                os.remove(cand_map)
        except OSError:
            pass  # a stale candidate map is cleared by the next run (clear_candidate)
        return True
    try:
        rej = _free_rejected(candidate_path, rejected_path(kept_path))
    except OSError as e:
        raise ShipError(f"the kept file {kept_path} is untouched and the rejected candidate is still at "
                        f"{candidate_path} ({e})") from e
    for suf in companions:
        try:
            _move(_base(candidate_path) + suf, _base(rej) + suf)
        except OSError:
            pass
    try:
        _move(cand_map, sibling_map(rej))
    except OSError:
        pass
    print(f"REJECTED: {key} is kept as it was; the new one is beside it as {Path(rej).name}")
    return False


# ---------------------------------------------------------------- approve, baseline
def _record(paths, by, said):
    root_db = {}
    keys = []
    for p in paths:
        root = find_project(p)
        cfg = load_config(root)
        key = rel_key(root, p)
        kind = kind_for(key, cfg)
        if kind is None:
            raise GuardError(f"{key} has no kind under \"kinds\" in {CONFIG_NAME}: register it first")
        if not Path(p).is_file():
            raise GuardError(f"{p} not found")
        res = inspect(p, kind, cfg["thresholds"], None, _read_json(sibling_map(p)))
        db = root_db.setdefault(root, approved_db(root))
        prev = db.get(key)
        if by == "baseline" and prev and prev.get("by") != "baseline":
            print("kept approved", key)
            continue
        db[key] = {"sha256": sha256(p), "by": by, "said": said,
                   "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "numbers": res.summary,
                   "open_fails": [[f.code, f.message] for f in res.fails]}
        keys.append(key)
        print("baseline" if by == "baseline" else "approved", key, "| open:",
              [f.code for f in res.fails] or "none")
    for root, db in root_db.items():
        _write_json(Path(root) / APPROVED_NAME, db)
    return keys


def approve(paths, by, said):
    """Record the current version of each asset as the approved one. Run ONLY on the user's own typed words in
    chat (`said`), never on a relayed message. Its failures become known ones. Returns the keys recorded."""
    if not str(by or "").strip() or not str(said or "").strip():
        raise GuardError("approve needs --by (who approved it) and --said (their own words, typed in chat)")
    return _record(paths, by.strip(), said.strip())


def baseline(paths):
    """Record the current versions as the comparison baseline (unapproved): later versions are compared with them,
    and their open failures become known. An approved entry is kept."""
    return _record(paths, "baseline", "")


# ---------------------------------------------------------------- CLI
def run_cli(action, paths, by=None, said=None, as_json=False):
    """`guard check|approve|baseline PATH...` -> exit code. GuardError is the caller's to turn into an exit."""
    if not paths:
        raise GuardError(f"guard {action} needs at least one PATH")
    if action == "approve":
        approve(paths, by, said)
        return 0
    if action == "baseline":
        baseline(paths)
        return 0
    rs = [check_file(p) for p in paths]
    if as_json:
        print(json.dumps([{"asset": k, "ok": not r.blocking,
                           "fail": [{"code": f.code, "message": f.message, "known": f.known} for f in r.fails],
                           "warn": [{"code": f.code, "message": f.message} for f in r.warns]} for k, r in rs], indent=1))
    else:
        for k, r in rs:
            print(report(k, r))
        print(f"{sum(not r.blocking for _, r in rs)}/{len(rs)} assets pass")
    return 0 if all(not r.blocking for _, r in rs) else 1
