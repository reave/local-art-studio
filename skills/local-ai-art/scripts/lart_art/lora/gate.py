"""The LoRA dataset gates and the review sheet: `lora gate`, `lora sheet`, `lora mark`.

Every gate works on an expansion's items.json record: a candidate is kept or rejected and the record says why
(`reason`, `sim`, and `by` = "gate" or "user"). A choice the user made with `lora mark` (by = "user") is never
overridden, and picks and crops (the approved references) are never touched.

  identity    DINOv3 similarity to this dataset's own kept picks. Rule (calibrated on an earlier use, 2026-11-28): keep when it is
              closer to its OWN images than to any other dataset of the same --group AND its own similarity is at
              least FLOOR (0.45). The literal 0.85 cut-off was rejected: whole-image similarity is dominated by
              framing (same character, other framing 0.25-0.70; other characters on the same layout up to 0.86).
              Needs the profile's `dinov3_hf` folder and `dinov3_vitl` accepted; without them nothing is embedded and
              every candidate is marked `needs-eyes` (the run still succeeds).
  silhouette  objects: a heading's painted image against its guide mask, with guided.py's limits.
  dedupe      a near-copy has BOTH a 256-bit perceptual hash within HASH_DIST bits AND a 64x64 grey mean absolute
              difference within GREY_MAD of another image. Calibrated on the knight (2026-11-28); see dedupe().
  lighting    lighting-only variants are capped at a third of the set, keeping the most similar.
  design      REPORTED, NOT GATING: the chi-square distance between the colour signatures (colour_signature) of a
              candidate and the nearest kept pick ("design" in items.json; the sheet groups those over DESIGN_LIMIT).
              It catches a changed palette, not a missing part. DINOv3 reads "a knight in silver armour" as the
              subject and scored off-model sheet knights (no cape, no sword) 0.86-0.92; the colour signature can't
              see them either (a 7-image knight test set: on-model 0.006-0.055, off-model 0.016-0.042, overlapping), because
              the design difference is a part, not a colour. A first, tint-sensitive version (no white balance, no
              neutral bin) seemed to separate the knight test set, but its gap came from the hue noise of near-grey pixels and
              the backdrop, and a mild warm tint scored 1.0. Patch matching (share of the pick's DINO patch tokens
              matched at >= 0.6) did not separate it either. So it never changes a status.

The embedder runs as a subprocess of the trainer environment's Python (scripts/lora_embed.py, CPU only).
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from lart_art import guided, review
from lart_art.lora import dataset, trainer

FLOOR = 0.45
LIGHT_SHARE = 1 / 3
HASH_DIST = 14  # 256-bit pHash bits
GREY_MAD = 8.0  # 0-255, on 64x64 greyscale
SIL_IOU, SIL_FILL, SIL_SPILL = 0.70, 0.80, 0.20
LOW_MARGIN = 0.10  # the sheet calls a similarity under floor + this "low"
DESIGN_LIMIT = 0.10  # (provisional until the GPU check) colour signature distance the sheet flags: ~1.8x the knight test set's largest on-model (neon light, 0.055)
HUE_BINS, SAT_BINS = 18, 6  # chromatic bins; the signature has one more, the neutral bin
SAT_FLOOR = 0.15  # a pixel less saturated than this is neutral (its hue is noise)
VALUE_FLOOR = 0.06  # a pixel darker than this is neutral too (rounding makes its hue and saturation noise)
DESIGN_SIGMA = 0.5  # the centre weight's Gaussian sigma, as a share of the half-width and half-height
NEEDS_EYES = "needs-eyes"
DINO_ID = "dinov3_vitl"
EMBED_SCRIPT = Path(__file__).resolve().parents[2] / "lora_embed.py"
EMBED_TIMEOUT = 3600
REFERENCE = ("pick", "crop")


class EmbedError(RuntimeError):
    """The embedder crashed or timed out (comfy exits 1; the gates run before it have already saved their work)."""


class NotSetUp(RuntimeError):
    """DINOv3 is available but the trainer environment is missing or broken (comfy exits 2)."""


# ------------------------------------------------------------ the embedder
def run_embedder(cfg, paths):
    """Embed image files with DINOv3 in the trainer environment, CPU only. Returns an (N, D) array of unit vectors."""
    paths = [str(p) for p in paths]
    if not paths:
        return np.zeros((0, 1), np.float32)
    try:
        problems = trainer.quick_check(cfg)
    except KeyError:
        problems = ["the profile has no stack_dir"]
    if problems:
        raise NotSetUp(f"the trainer environment is not ready ({problems[0]}): "
                       "run Install-Stack.ps1 -Plan -Groups training")
    py = trainer.paths(cfg).env_python
    with tempfile.TemporaryDirectory(prefix="lart-embed-") as tmp:
        listing, out = Path(tmp) / "paths.txt", Path(tmp) / "emb.npy"
        listing.write_text("\n".join(paths) + "\n", encoding="utf-8")
        # Launched like trainer._run's probes: the output read as UTF-8 with bad bytes replaced (text=True would read
        # the console code page and can raise in subprocess's reader thread) and no __pycache__ written (-B).
        # -I stays (the script needs nothing from its folder or a stray PYTHONPATH); it ignores the PYTHON* variables
        # of probe_env, so -X utf8 makes the child write UTF-8.
        env = {**trainer.probe_env(), "CUDA_VISIBLE_DEVICES": ""}
        cmd = [str(py), "-B", "-I", "-X", "utf8", str(EMBED_SCRIPT), "--model", str(cfg["dinov3_hf"]), "--list",
               str(listing), "--out", str(out)]
        try:
            r = subprocess.run(cmd, env=env, capture_output=True, encoding="utf-8", errors="replace",
                               timeout=EMBED_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise EmbedError(f"the embedder did not run: {e}") from None
        if r.returncode != 0 or not out.is_file():
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
            raise EmbedError(f"the embedder failed (exit {r.returncode}): {' | '.join(tail)}")
        emb = np.load(out)
    if emb.shape[0] != len(paths):
        raise EmbedError(f"the embedder returned {emb.shape[0]} vectors for {len(paths)} images")
    return emb


def _unit(a):
    a = np.asarray(a, np.float32)
    n = np.linalg.norm(a, axis=1, keepdims=True)
    return a / np.where(n == 0, 1, n)


def unavailable(cfg):
    """Why the identity gate cannot run, or None."""
    if DINO_ID not in (cfg.get("licenses_accepted") or {}):
        return (f"the DINOv3 licence is not accepted ({DINO_ID}; on the user's own yes: comfy license accept {DINO_ID})")
    hf = cfg.get("dinov3_hf")
    if not hf:
        return "the profile has no dinov3_hf (the folder of a Hugging Face copy of DINOv3, placed by hand)"
    if not Path(hf).is_dir():
        return f"dinov3_hf is not a folder: {hf}"
    return None


# ------------------------------------------------------------ records
def _eligible(i):
    """Gate decisions apply to candidates and to anything the gates themselves decided (kept or rejected), so a re-run
    with another --floor can revive a rejection. Never to picks, crops or a choice the user made (by = "user")."""
    if i.get("by") == "user" or i.get("origin") in REFERENCE:
        return False
    return i.get("status") == "candidate" or i.get("by") == "gate"


def _decide(i, status, reason, gate_name, **extra):
    i["status"], i["reason"], i["by"], i["gate"] = status, reason, "gate", gate_name
    i.update(extra)


def _revive(i, gate_name):
    """A candidate again, when `gate_name` itself rejected it and now passes it."""
    if i.get("status") == "rejected" and i.get("gate") == gate_name and i.get("by") == "gate":
        i["status"], i["reason"] = "candidate", ""
        i.pop("by", None)
        i.pop("gate", None)


def _identity_eligible(i):
    """Identity judges every gate-decided item except those the dedupe or silhouette gate rejected (their reasons stand)."""
    return _eligible(i) and not (i.get("status") == "rejected" and i.get("gate") in ("dedupe", "silhouette"))


def needs_eyes(i):
    return str(i.get("reason") or "").startswith(NEEDS_EYES)


def _refs(cfg, name):
    ds = dataset.folder(cfg, name)
    return [str(ds / i["file"]) for i in dataset.load_items(cfg, name)
            if i.get("origin") in REFERENCE and i.get("status") == "kept" and (ds / i["file"]).is_file()]


def _skip(cfg, name, items, note):
    n = 0
    for i in items:
        if _eligible(i) and i.get("status") == "candidate":
            i["reason"] = f"{NEEDS_EYES}: {note}"
            n += 1
    dataset.save_items(cfg, name, items)
    print(f"identity gate skipped: {note}")
    print(f"{n} candidate(s) marked {NEEDS_EYES}: look at them with `lora sheet {name} --out SHEET.html`")
    return {"skipped": True, "note": note, "kept": 0, "rejected": 0, "needs_eyes": n}


# ------------------------------------------------------------ identity
def identity(cfg, name, group=None, embed=None, floor=FLOOR):
    """Keep or reject each candidate by DINOv3 similarity (see the module note). `group` is a list of dataset names
    (this one included or not); without it only the floor applies. Returns {"skipped", "note", "kept", "rejected",
    "needs_eyes"}."""
    dataset.load_meta(cfg, name)
    items = dataset.load_items(cfg, name)
    ds = dataset.folder(cfg, name)
    cands = [i for i in items if _identity_eligible(i) and (ds / i["file"]).is_file()]
    if not cands:  # nothing to judge: no DINOv3 or trainer check, no embedding
        print("identity gate: no candidates to judge")
        return {"skipped": False, "note": "", "kept": 0, "rejected": 0, "needs_eyes": 0}
    why = unavailable(cfg)
    if why:
        return _skip(cfg, name, items, why)
    own = _refs(cfg, name)
    if not own:
        return _skip(cfg, name, items, f"'{name}' has no kept picks to compare against")
    others = {}
    for g in group or ():
        if g != name:
            dataset.load_meta(cfg, g)
            others[g] = _refs(cfg, g)
    embed = embed or run_embedder
    flat = own + [p for g in others.values() for p in g] + [str(ds / i["file"]) for i in cands]
    vecs = _unit(embed(cfg, flat))  # EmbedError / NotSetUp propagate: nothing is half-written
    pos = len(own)
    v_own = vecs[:pos]
    v_other = {}
    for g, refs in others.items():
        v_other[g] = vecs[pos:pos + len(refs)]
        pos += len(refs)
    kept = rejected = 0
    for i, v in zip(cands, vecs[pos:]):
        s = float((v_own @ v).max())
        best_g, x = None, -1.0
        for g, rows in v_other.items():
            if len(rows):
                sg = float((rows @ v).max())
                if sg > x:
                    best_g, x = g, sg
        extra = {"sim": round(s, 3)}
        if best_g is not None:
            extra["sim_other"] = round(x, 3)
        if s < floor:
            _decide(i, "rejected", f"identity: own {s:.2f} is under the floor {floor}", "identity", **extra)
            rejected += 1
        elif best_g is not None and s <= x:  # strictly closer to its own set: a tie is rejected
            _decide(i, "rejected", f"identity: own {s:.2f} is not closer than {best_g} ({x:.2f})", "identity", **extra)
            rejected += 1
        else:
            tail = f", nearest other {x:.2f}" if best_g is not None else f" (floor {floor})"
            _decide(i, "kept", f"identity: own {s:.2f}{tail}", "identity", **extra)
            kept += 1
    dataset.save_items(cfg, name, items)
    print(f"identity gate: {kept} kept, {rejected} rejected of {len(cands)} candidate(s) (floor {floor})")
    return {"skipped": False, "note": "", "kept": kept, "rejected": rejected, "needs_eyes": 0}


def calibrate(cfg, names, embed=None):
    """Print within-character and cross-character similarity of the kept picks of each dataset. It repeats an
    earlier use's finding that framing dominates: the best cross-character similarity can top the within-character minimum."""
    why = unavailable(cfg)
    if why:
        print(f"calibrate skipped: {why}")
        return None
    refs = {n: _refs(cfg, n) for n in names}
    embed = embed or run_embedder
    vecs = _unit(embed(cfg, [p for n in names for p in refs[n]]))
    by, pos = {}, 0
    for n in names:
        by[n] = vecs[pos:pos + len(refs[n])]
        pos += len(refs[n])
    out = {}
    for n in names:
        r = by[n]
        within = (r @ r.T)[np.triu_indices(len(r), 1)] if len(r) > 1 else np.array([])
        cross = [float((r @ by[o].T).max()) for o in names if o != n and len(by[o]) and len(r)]
        cross_best = max(cross) if cross else None
        out[n] = {"within_min": float(within.min()) if within.size else None,
                  "within_median": float(np.median(within)) if within.size else None, "cross_best": cross_best}
        w = f"within min {within.min():.3f} median {np.median(within):.3f}" if within.size else "within: under 2 picks"
        c = f"best cross-character {cross_best:.3f}" if cross_best is not None else "cross: no other dataset"
        print(f"{n:16s} {w} | {c}")
    return out


# ------------------------------------------------------------ the other gates
def _dct_hash(path, size, block):
    from scipy.fft import dct
    with Image.open(path) as im:
        g = np.asarray(im.convert("L").resize((size, size), Image.LANCZOS), np.float64)
    d = dct(dct(g, axis=0, norm="ortho"), axis=1, norm="ortho")[:block, :block].flatten()
    bits = d > np.median(d[1:])
    return int("".join("1" if b else "0" for b in bits), 2)


def phash(path):
    """64-bit perceptual hash: the 8x8 low-frequency block of the DCT of a 32x32 grey copy, against its median."""
    return _dct_hash(path, 32, 8)


def phash256(path):
    """256-bit perceptual hash: the 16x16 low-frequency DCT block of a 64x64 grey copy."""
    return _dct_hash(path, 64, 16)


def grey64(path):
    """64x64 greyscale copy (0-255) for the mean absolute difference."""
    with Image.open(path) as im:
        return np.asarray(im.convert("L").resize((64, 64), Image.LANCZOS), np.float64)


def _fingerprint(path):
    return phash256(path), grey64(path)


def _dup(a, b, hash_dist, grey_mad):
    """Duplicate only when both the 256-bit hash and the grey difference are close."""
    d = bin(a[0] ^ b[0]).count("1")
    m = float(np.abs(a[1] - b[1]).mean())
    return (d <= hash_dist and m <= grey_mad), d, m


def dedupe(cfg, name, hash_dist=HASH_DIST, grey_mad=GREY_MAD):
    """Reject a candidate that is a near-copy of a kept pick, a user-kept image, or an earlier candidate.

    Near-copy = 256-bit pHash distance <= hash_dist AND 64x64 grey MAD <= grey_mad. Calibrated 2026-11-28 on the
    knight (source pick vs expansions; 8 lighting near-copies, 4 pose variants): lighting copies were at most 8 hash
    bits / MAD 4.1 from the source and 12 bits / MAD 5.1 from each other; real pose variants at least 16 bits / MAD
    14.1 from the source and 22 bits / MAD 10.5 from each other. The old 64-bit pHash <= 6 saw the poses as 2-4 bits
    apart (the framing is the same) and dropped all four. Both tests must hold, so a false keep is likelier than a
    false drop. Zoom crops sit far from everything (>= 26 bits of 64, MAD >= 34)."""
    items = dataset.load_items(cfg, name)
    ds = dataset.folder(cfg, name)
    seen = []  # (fingerprint, file)
    for i in items:
        if not _eligible(i) and i.get("status") == "kept" and (ds / i["file"]).is_file():
            seen.append((_fingerprint(ds / i["file"]), i["file"]))
    dropped = 0
    for i in items:
        if not _eligible(i) or not (ds / i["file"]).is_file():
            continue
        fp = _fingerprint(ds / i["file"])
        hit = None
        for o, f in seen:
            ok, d, m = _dup(fp, o, hash_dist, grey_mad)
            if ok:
                hit = (f, d, m)
                break
        if hit:
            _decide(i, "rejected", f"near-duplicate of {hit[0]} (hash distance {hit[1]}, grey difference {hit[2]:.1f})", "dedupe")
            dropped += 1
        else:
            _revive(i, "dedupe")
            # Every image that is not dedupe-rejected counts, including ones another gate rejected (a lower --floor can
            # revive them): a dedupe rejection comes back only when no near-duplicate of it is left anywhere in the set.
            seen.append((fp, i["file"]))
    dataset.save_items(cfg, name, items)
    return {"dropped": dropped}


def colour_signature(path):
    """The picture's colour make-up as a vector of HUE_BINS x SAT_BINS chromatic bins plus one neutral bin, summing
    to 1. Each pixel is weighted by a Gaussian centred on the frame (the figure counts more than the backdrop) times
    its alpha (a transparent pixel counts for nothing). Before binning, the picture is white-balanced by grey world
    (each channel divided by its weighted mean), so a tinted light, warm or cool, does not move the signature, and
    hue and saturation are computed in floating point, so brightness drops out: a darker or lighter copy scores 0.
    Pixels under SAT_FLOOR saturation or VALUE_FLOOR value go to the neutral bin (their hue is noise). A greyscale
    picture is all neutral. Works at most 256 px on a side."""
    with Image.open(path) as im:
        im = im.convert("RGBA")
        im.thumbnail((256, 256))
        a = np.asarray(im, np.float64) / 255
    rgb, alpha = a[..., :3], a[..., 3]
    h, w = rgb.shape[:2]
    y = (np.arange(h) - (h - 1) / 2) / (h / 2)
    x = (np.arange(w) - (w - 1) / 2) / (w / 2)
    weight = np.exp(-(y[:, None] ** 2 + x[None, :] ** 2) / (2 * DESIGN_SIGMA ** 2)) * alpha
    total = weight.sum()
    out = np.zeros(HUE_BINS * SAT_BINS + 1)
    if total <= 0:  # fully transparent: nothing to compare, call it neutral
        out[-1] = 1.0
        return out
    mean = (rgb * weight[..., None]).sum((0, 1)) / total
    rgb = rgb * (mean.mean() / np.maximum(mean, 1e-6))  # grey world: the weighted mean becomes neutral
    mx, mn = rgb.max(2), rgb.min(2)
    chroma = mx - mn
    sat = np.where(mx > 0, chroma / np.maximum(mx, 1e-9), 0.0)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    c = np.maximum(chroma, 1e-9)
    hue = np.where(mx == r, ((g - b) / c) % 6, np.where(mx == g, (b - r) / c + 2, (r - g) / c + 4)) / 6
    value = mx / max(float(mx.max()), 1e-9)
    coloured = (sat >= SAT_FLOOR) & (value >= VALUE_FLOOR)
    hb = np.minimum((hue * HUE_BINS).astype(int), HUE_BINS - 1)
    sb = np.minimum(((sat - SAT_FLOOR) / (1 - SAT_FLOOR) * SAT_BINS).astype(int), SAT_BINS - 1)
    np.add.at(out, (hb * SAT_BINS + sb)[coloured], weight[coloured])
    out[-1] = weight[~coloured].sum()
    return out / out.sum()


def design_distance(p, q):
    """Chi-square distance between two colour signatures: 0 for the same, 1 for no colour in common."""
    s = p + q
    m = s > 0
    return float(0.5 * (((p - q) ** 2)[m] / s[m]).sum())


def design(cfg, name, limit=DESIGN_LIMIT):
    """Score every expansion (not the picks and crops) by its colour signature distance to the nearest kept pick, as
    `design` in items.json. Reported only: no status, reason or `by` changes (see the module note). Returns
    {"scored", "flagged"}, flagged = over `limit`."""
    items = dataset.load_items(cfg, name)
    ds = dataset.folder(cfg, name)
    refs = [colour_signature(p) for p in _refs(cfg, name)]
    scored = flagged = 0
    stale = False
    for i in items:
        if i.get("origin") in REFERENCE or not refs or not (ds / i["file"]).is_file():
            # nothing to compare: an old score would be against picks or a file that are gone
            stale = i.pop("design", None) is not None or stale
            continue
        sig = colour_signature(ds / i["file"])
        d = min(design_distance(r, sig) for r in refs)
        i["design"] = round(d, 3)
        scored += 1
        flagged += d > limit
    if refs or stale:
        dataset.save_items(cfg, name, items)
    return {"scored": scored, "flagged": flagged}


def lighting_cap(cfg, name, share=LIGHT_SHARE):
    """Lighting-only variants may be at most `share` of the final kept set: with M kept non-lighting images, keep
    L <= M * share / (1 - share), i.e. M // 2 for a third. No forced minimum. The most similar are kept. Lighting
    images the user kept count toward L (they take the slots first) and are never rejected, even over the cap."""
    items = dataset.load_items(cfg, name)
    m = sum(1 for i in items if i.get("status") == "kept" and i.get("origin") != "lighting")
    cap = int(m * share / (1 - share) + 1e-9)
    light = [i for i in items if i.get("origin") == "lighting" and i.get("status") == "kept"]
    light.sort(key=lambda i: (i.get("by") != "user", -(i["sim"] if i.get("sim") is not None else -1)))
    capped = 0
    for i in light[cap:]:
        if i.get("by") == "user":
            continue
        _decide(i, "rejected", f"lighting-only cap (at most {share:.0%} of the set)", "lighting")
        capped += 1
    dataset.save_items(cfg, name, items)
    return {"capped": capped, "cap": cap}


def _guide_mask(depth_path):
    depth = Path(depth_path)
    for suffix in ("_depthguide", "_depth"):
        if depth.stem.endswith(suffix):
            mask = depth.with_name(depth.stem[:-len(suffix)] + "_mask.png")
            if mask.is_file():
                return guided.load_mask(mask)
    with Image.open(depth) as im:  # a depth guide is the depth pass flattened on black: any light pixel is the subject
        return np.asarray(im.convert("L")) > 8


def silhouette(cfg, name):
    """For an object's heading images: score each against its guide mask (iou >= 0.70, fill >= 0.80, spill <= 0.20)
    and reject those that fail. The mask is `<view>_mask.png` beside the job's depth guide, else the depth guide itself.
    A heading with no job or guide on record is marked needs-eyes."""
    items = dataset.load_items(cfg, name)
    ds = dataset.folder(cfg, name)
    try:
        jobs = {j.get("id"): j for j in json.loads((ds / "exp" / "jobs.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        jobs = {}
    checked = rejected = 0
    for i in items:
        if i.get("origin") != "heading" or not _eligible(i) or not (ds / i["file"]).is_file():
            continue
        job = jobs.get(Path(i["file"]).stem)
        depth = next((c.get("image") for c in (job or {}).get("controls") or [] if c.get("model") == "cn_depth"), None)
        if not depth or not Path(depth).is_file():
            if i.get("status") == "candidate":
                i["reason"] = f"{NEEDS_EYES}: no guide mask on record for this heading"
            continue
        with Image.open(ds / i["file"]) as im:
            s = guided.score(np.asarray(im.convert("RGB")), _guide_mask(depth))
        checked += 1
        if not guided.passes(s, iou=SIL_IOU, fill=SIL_FILL, spill=SIL_SPILL):
            _decide(i, "rejected", f"silhouette: iou {s['iou']:.2f} fill {s['fill']:.2f} spill {s['spill']:.2f} "
                    f"(needs iou>={SIL_IOU} fill>={SIL_FILL} spill<={SIL_SPILL})", "silhouette")
            rejected += 1
        else:
            _revive(i, "silhouette")
    dataset.save_items(cfg, name, items)
    return {"checked": checked, "rejected": rejected}


def run(cfg, name, group=None, floor=FLOOR, embed=None):
    """Every gate in order: dedupe, silhouette (objects), identity, lighting cap; then the design score (reported
    only). Prints one line per step."""
    meta = dataset.load_meta(cfg, name)
    d = dedupe(cfg, name)
    print(f"dedupe: {d['dropped']} near-copy(ies) dropped")
    if meta["kind"] == "object":
        s = silhouette(cfg, name)
        print(f"silhouette: {s['checked']} checked, {s['rejected']} rejected")
    r = identity(cfg, name, group=group, embed=embed, floor=floor)
    c = lighting_cap(cfg, name)
    print(f"lighting cap: {c['capped']} over the cap of {c['cap']} dropped")
    g = design(cfg, name)
    print(f"design (reported, not gating): {g['flagged']} of {g['scored']} over {DESIGN_LIMIT} in colour; "
          "the sheet groups them under 'Design may differ'")
    return {"dedupe": d, "identity": r, "lighting": c, "design": g}


# ------------------------------------------------------------ mark and the sheet
def _dataset_relative(cfg, name, file):
    """`file` as the dataset records it: relative to the dataset folder with forward slashes (exp/x.png). An absolute
    path inside the dataset folder is converted; a path outside it is a DatasetError saying where to look."""
    ds = dataset.folder(cfg, name)
    text = str(file)
    if os.path.isabs(text) or Path(text).drive:
        try:
            rel = os.path.relpath(text, ds)
        except ValueError:  # another drive
            rel = None
    else:
        rel = os.path.normpath(text)
    if rel is None or rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        raise dataset.DatasetError(f"{file} is not in dataset {name} (expected a path under {ds}{os.sep}\u2026, or "
                                   "one relative to it such as exp/x.png)")
    return rel.replace("\\", "/")


def mark(cfg, name, file, choice, reason=None, view=None):
    """Record the user's choice (keep or reject) for one expansion; the gates never override it. `view` (keep only)
    sets the view tags of the caption, as the user saw the picture: a pose or heading render's actual view is not
    always the requested one."""
    if choice not in ("keep", "reject"):
        raise dataset.DatasetError(f"the choice is keep or reject, got '{choice}'")
    if view is not None and choice != "keep":
        raise dataset.DatasetError("--view sets the caption of an image that stays: use it with keep")
    items = dataset.load_items(cfg, name)
    want = _dataset_relative(cfg, name, file)
    i = next((x for x in items if x["file"] == want), None)
    if i is None:
        raise dataset.DatasetError(f"'{name}' has no image '{file}' (lora sheet {name} lists them)")
    if i.get("origin") in REFERENCE:
        raise dataset.DatasetError(f"{want} is an approved pick: it stays in the set")
    i["status"] = "kept" if choice == "keep" else "rejected"
    i["reason"] = reason or f"you marked it {choice}"
    i["by"] = "user"
    if view is not None:
        i["view"] = ", ".join(t.strip() for t in view.split(",") if t.strip())
    dataset.save_items(cfg, name, items)
    return i


def sheet(cfg, name, out_html, floor=FLOOR):
    """Write the review page for a dataset's expansions through review.build. Needs-eyes images come first, then the
    low-similarity ones, then one group per origin; each has a note field. Returns review.build's result."""
    dataset.load_meta(cfg, name)
    ds = dataset.folder(cfg, name)
    items = [i for i in dataset.load_items(cfg, name) if i.get("origin") not in REFERENCE]
    assets, shown, origins = [], {}, []
    for i in items:
        if needs_eyes(i):
            code = NEEDS_EYES
        elif i.get("sim") is not None and i["sim"] < floor + LOW_MARGIN:
            code = "low-sim"
        elif i.get("design") is not None and i["design"] > DESIGN_LIMIT:
            code = "design"
        else:
            code = i["origin"]
        if i["origin"] not in origins:
            origins.append(i["origin"])
        sim = "" if i.get("sim") is None else f" sim {i['sim']:.2f}"
        sim += "" if i.get("design") is None else f" design {i['design']:.2f}"
        shown[i["file"]] = f"{i['status']}{sim}" + (f": {i['reason']}" if i.get("reason") else "")
        if i.get("suggested_view") and not i.get("view"):  # a hint only: the user's `lora mark --view` sets the view
            shown[i["file"]] += f" | requested view: {i['suggested_view']}, check it (lora mark {name} {i['file']} keep --view \"{i['suggested_view']}\")"
        assets.append({"id": i["file"], "code": code, "seed": i["origin"], "status": "candidate", "file": i["file"]})
    manifest, selection = ds / "sheet-manifest.json", ds / "sheet-selection.json"
    manifest.write_text(json.dumps({"assets": assets}, indent=2), encoding="utf-8")
    groups = [["Needs your eyes", [NEEDS_EYES], "No automatic check could judge these. Look at each and decide."],
              ["Low similarity", ["low-sim"], f"Similarity to the approved pictures is under {floor + LOW_MARGIN:.2f}."],
              ["Design may differ", ["design"], f"The colours differ from the approved pictures (design over "
               f"{DESIGN_LIMIT}; a tinted or darker light alone does not count). Compare each with the pick. Neither "
               "check sees a missing cape, weapon or trim in the same colours: look at every image."]]
    groups += [[f"{o} images", [o], ""] for o in origins]
    present = {a["code"] for a in assets}
    groups = [g for g in groups if g[1][0] in present]
    selection.write_text(json.dumps({
        "title": f"{name}: dataset review",
        "intro": f"To decide an image, run: lora mark {name} FILE keep|reject --reason TEXT "
                 "(the file name is under each picture; your choice is never overridden by the gates). A pose or heading image's "
                 "caption has no view tag until you set it: lora mark NAME FILE keep --view \"from side, profile\". Pose-sheet crops show a suggested view (the sheet's "
                 "column); it is only a hint, look before you use it.",
        "shown": shown, "rejected": {}, "groups": groups, "note_field": True}), encoding="utf-8")
    try:
        return review.build(str(manifest), str(selection), str(out_html))
    finally:
        for f in (manifest, selection):
            try:
                f.unlink()
            except OSError:
                pass
