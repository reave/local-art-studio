"""The LoRA dataset workspace: `lora new`, `lora add` and `lora expand`.

A dataset lives under the stack folder (the profile's stack_dir):
    training/datasets/<name>/meta.json     {name, kind, base, triggers, class_tags, created}
    training/datasets/<name>/raw/          the user's picks and the figure crops cut from picked sheets
    training/datasets/<name>/exp/          expansions (zoom crops, and what the batch makes) + jobs.json + manifest.json
    training/datasets/<name>/items.json    one record per image (see _item); the gate (Task 4) and the captioner
                                           (Task 5) read and update it
    training/datasets/<name>/img/          the final training folders (Task 5)

Provenance comes first: every image records its source (generated-local, user-own or licensed), and an image is
refused when it is a user-STL render (a `<file>.source.json` sidecar saying `{"ai": false, "source": "user-stl"}`, or
any .stl path) or matches a pattern of the profile's `do_not_train` list (glob patterns).

Expansions are candidates until the gate (Task 4) keeps them. Zoom crops are plain PIL; everything else is written as
a batch jobs file and run through comfy's batch path (`run_batch`, handed in so tests can replace it). Expansion jobs
carry `loras: []`: a dataset is never grown with a LoRA of its own subject.

Pillow, numpy and scipy only (the figure cutter is a port of the plain-background-sheet method from a past project).
"""
import datetime
import fnmatch
import json
import os
import re
import shutil
import tempfile
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

from lart_art import poses as poses_mod, provenance
from lart_art.lora import light, registry, trainer

KINDS = ("character", "style", "object", "outfit")
BASES = ("sdxl_base", "noobai")
DEFAULT_BASE = "sdxl_base"
SOURCES = ("generated-local", "user-own", "licensed")
ORIGINS = ("pick", "crop", "zoom", "lighting", "pose", "heading")
STATUSES = ("candidate", "kept", "rejected")

# a set smaller than this warns and suggests `lora expand` (None = no minimum for the kind)
MIN_IMAGES = {"character": 15, "style": 25}

SIDECAR = ".source.json"
MIN_CROP_AREA = 160 * 160  # a figure crop smaller than this is noise
MIN_ZOOM_SIDE = 256  # a zoom crop whose short side is smaller than this is dropped (it would be upscaled)

# (name, height as a share of the source, width / height): head at the top of an upright figure, centred
ZOOM_FRAMES = (("face", 0.20, 1.0), ("head-and-shoulders", 0.36, 1.0), ("three-quarter", 0.75, 0.8))
UPRIGHT = 1.3  # only images at least this much taller than wide are zoomed

LIGHTING = (
    "warm golden rim light, soft shadows",
    "cool blue ambient light, teal reflections",
    "soft overcast daylight, gentle shading",
    "dramatic side lighting, deep shadows",
    "neon amber and cyan ambient light",
    "warm sunset backlight, long shadows",
    "flat even studio lighting",
    "moonlight, cold blue highlights",
)
LIGHT_DENOISE = 0.35  # `subtle`: low enough that the identity survives (but it made near-copies)
LIGHT_STRUCT_DENOISE = 0.55  # `structured` (provisional until the GPU check): a structure control holds the shape
LIGHT_STRUCT_CONTROL = {"model": "cn_canny", "strength": 0.7, "end": 0.7}
LIGHTING_MODES = ("structured", "subtle")
POSE_MODES = ("sheet", "each")
POSE_DENOISE = 0.55
POSE_CN = {"cn_strength": 0.85, "cn_end": 0.7}
POSE_SIZE = [832, 1216]
POSE_SHEET_SIZE = (1536, 1024)  # a generated sheet; a given sheet keeps its own aspect at this width
POSE_SHEET_VIEWS = ("front", "three-quarter", "side", "back")  # make-pose-sheet's four equal columns, in order
POSE_SHEET_MARGIN = 0.02  # `sheet_boxes`: the fixed-column trim (kept for callers that want the plain quarters)
SHEET_DENOISE = 0.85  # sheet mode: 0.75 left all four views facing front; 0.9 lost the cape and sword (a knight sweep)
SHEET_CN = {"cn_strength": 1.0, "cn_end": 0.7}  # the 4-view skeleton guide; end 1.0 changed nothing visible over 0.7
SHEET_BG = (128, 128, 128)  # the neutral ground the pick is placed on
CROP_PAD = 0.08  # (provisional until the GPU check) a figure's crop is its bounding box plus this share of its width and height
EDGE_TOL = 2  # (provisional until the GPU check) a figure within this many pixels of the canvas edge counts as touching it
CUT_REASON = "figure cut by the crop"
UNSURE_REASON = "a detached piece made the crop unsure"  # a second blob or a speck beside the figure, not a cut
POSE_SHEET_NEGATIVE = "worst quality, low quality, blurry, watermark, text, signature"  # no "multiple views"
HEADING_CONTROLS = (("cn_depth", "depth", 0.9, 0.85), ("cn_union", "lines", 0.75, 0.8))  # guided-3d.md, step 2
HEADING_DENOISE = 0.66  # guided-3d.md: stay within 0.55-0.66
HEADING_HIRES, HEADING_HIRES_DENOISE = 1.5, 0.3

NEGATIVE = ("worst quality, low quality, blurry, watermark, text, signature, multiple views, character sheet, "
            "turnaround")
POSE_NEGATIVE = NEGATIVE + ", multiple girls, multiple boys, 2girls, 2boys"
# the four views of `make-pose-sheet`, in its order
POSE_VIEW_TAGS = ("looking at viewer, facing viewer", "three-quarter view", "from side, profile", "from behind")
HEADING_VIEW_TAGS = {"side": "from side, profile view", "top": "from above, top view", "front": "front view",
                     "rear": "rear view", "threequarter": "three-quarter view"}

_VIEWTAGS = re.compile(r"(multiple views|turnaround|character sheet|reference sheet|from side|from behind|from front|"
                       r"\d+ views|three views|four views|expression sheet|multiple heads|lineup|a-pose|t-pose)", re.I)


class DatasetError(ValueError):
    """A dataset problem the user can fix (comfy turns it into exit 1)."""


# ------------------------------------------------------------ files
def root(cfg):
    """<stack>/training/datasets. DatasetError when the profile has no stack_dir."""
    try:
        return trainer.paths(cfg).root / "datasets"
    except KeyError:
        raise DatasetError("the profile has no stack_dir: run the installer first") from None


def folder(cfg, name):
    check_name(name, "dataset name")
    return root(cfg) / name


def check_name(value, what):
    if not isinstance(value, str) or not registry.NAME_RE.match(value):
        raise DatasetError(f"{what} '{value}' must be letters, digits, _ and - (1 to 64, starting with a letter or digit)")
    return value


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise DatasetError(f"{what} not found: {path}") from None
    except (OSError, ValueError) as e:
        raise DatasetError(f"{what} is unreadable ({path}): {e}") from None


def load_meta(cfg, name):
    ds = folder(cfg, name)
    if not (ds / "meta.json").is_file():
        raise DatasetError(f"no dataset named '{name}' (lora new {name} --kind character|style|object|outfit "
                           "--trigger WORD creates it)")
    return _read_json(ds / "meta.json", "meta.json")


def load_items(cfg, name):
    items = _read_json(folder(cfg, name) / "items.json", "items.json")
    if not isinstance(items, list):
        raise DatasetError(f"items.json of '{name}' must be a list")
    return items


def save_items(cfg, name, items):
    _write_json(folder(cfg, name) / "items.json", items)


def _item(file, origin, source, status, **extra):
    """One items.json record. `file` is relative to the dataset folder, with forward slashes."""
    d = {"file": file, "origin": origin, "source": source, "status": status, "reason": "", "sim": None, "tags": []}
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


# ------------------------------------------------------------ new
def _split_class(text):
    return [t.strip() for t in str(text or "").split(",") if t.strip()]


def _parse_triggers(kind, triggers):
    """A list of one trigger word, or for an outfit {subset: trigger} from SUBSET=T items."""
    triggers = list(triggers or [])
    if not triggers:
        raise DatasetError("a dataset needs a trigger word: --trigger WORD" +
                           (" (for an outfit one per subset: --trigger SUBSET=WORD, repeatable)" if kind == "outfit" else ""))
    if kind != "outfit":
        if len(triggers) != 1:
            raise DatasetError("a " + kind + " dataset has one trigger word: --trigger WORD (several triggers are "
                               "for an outfit's subsets: --trigger SUBSET=WORD)")
        if "=" in triggers[0]:
            raise DatasetError(f"--trigger SUBSET=WORD is for an outfit; a {kind} takes --trigger WORD")
        return [check_name(triggers[0], "trigger")]
    out = {}
    for t in triggers:
        subset, eq, word = str(t).partition("=")
        if not eq:
            raise DatasetError(f"an outfit's trigger is SUBSET=WORD (one per subset), got '{t}'")
        check_name(subset, "subset name")
        check_name(word, "trigger")
        if subset in out:
            raise DatasetError(f"subset '{subset}' has two triggers")
        out[subset] = word
    return out


def new(cfg, name, kind, base=None, triggers=None, class_tag=None):
    """Create an empty dataset. Returns {"path", "meta"}."""
    check_name(name, "dataset name")
    if kind not in KINDS:
        raise DatasetError(f"--kind must be one of {', '.join(KINDS)}, got '{kind}'")
    base = base or (cfg.get("style_defaults") or {}).get("lora") or DEFAULT_BASE
    if base not in BASES:
        raise DatasetError(f"--base must be one of {', '.join(BASES)}, got '{base}'")
    meta = {"name": name, "kind": kind, "base": base, "triggers": _parse_triggers(kind, triggers),
            "class_tags": _split_class(class_tag), "created": datetime.datetime.now().isoformat(timespec="seconds")}
    ds = folder(cfg, name)
    if ds.exists():
        raise DatasetError(f"dataset '{name}' already exists: {ds}")
    for sub in ("raw", "exp"):
        (ds / sub).mkdir(parents=True)
    _write_json(ds / "items.json", [])
    _write_json(ds / "meta.json", meta)
    return {"path": str(ds), "meta": meta}


# ------------------------------------------------------------ refusals
def _patterns(cfg):
    pats = cfg.get("do_not_train") or []
    if not isinstance(pats, list) or any(not isinstance(p, str) for p in pats):
        raise DatasetError("the profile's do_not_train must be a list of glob patterns (text)")
    return pats


def refusal(path, cfg):
    """Why this image may not be trained on (user-STL render, or a do_not_train pattern), else None."""
    p = Path(path)
    if p.suffix.lower() == ".stl":
        return "a .stl path is a user-STL source, never training data"
    sidecar = p.with_name(p.name + SIDECAR)
    if sidecar.is_file():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return f"{sidecar.name} exists but is unreadable (treated as a user-STL render)"
        if not isinstance(data, dict) or data.get("source") == "user-stl" or data.get("ai") is False:
            return f"{sidecar.name} marks it as a user-STL render (not AI-made, not training data)"
    full = os.path.abspath(path).replace("\\", "/").casefold()
    for pat in _patterns(cfg):
        pat_n = pat.replace("\\", "/").casefold()
        if fnmatch.fnmatchcase(full, pat_n) or fnmatch.fnmatchcase(p.name.casefold(), pat_n):
            return f"matches the profile's do_not_train pattern '{pat}'"
    return None


# ------------------------------------------------------------ figures (ported)
def figures(path, min_frac=0.012, pad=0.06):
    """Crop every figure or head on a plain-background sheet: the blobs that differ from the background colour,
    which is read per row from the left and right edges (so a vertical gradient is fine). Side-by-side figures that
    touch are split at empty columns. Returns a list of PIL images, left to right then top to bottom by blob.
    Needs a margin of background of at least 24 px at the left and right."""
    from scipy.ndimage import binary_closing, binary_fill_holes, find_objects, label
    im = path if isinstance(path, Image.Image) else Image.open(path)
    im = im.convert("RGB")
    a = np.asarray(im, np.float32)
    H, W = a.shape[:2]
    edge = np.concatenate([a[:, :24], a[:, -24:]], 1)
    rowbg = np.median(edge, axis=1)[:, None, :]
    m = np.abs(a - rowbg).sum(2) > 30
    m = binary_fill_holes(binary_closing(m, iterations=3))
    lab, _ = label(m)
    out = []
    for i, sl in enumerate(find_objects(lab)):
        blob = lab[sl] == i + 1
        if blob.sum() < min_frac * W * H:
            continue
        y0, x0 = sl[0].start, sl[1].start
        cols = blob.sum(0) > max(2, 0.02 * blob.shape[0])
        segs, start = [], None
        for x, on in enumerate(list(cols) + [False]):
            if on and start is None:
                start = x
            if not on and start is not None:
                if x - start > 0.04 * W:
                    segs.append((start, x))
                start = None
        for sx0, sx1 in segs or [(0, blob.shape[1])]:
            rows = np.nonzero(blob[:, sx0:sx1].any(1))[0]
            if not len(rows):
                continue
            fy0, fy1, fx0, fx1 = y0 + rows.min(), y0 + rows.max() + 1, x0 + sx0, x0 + sx1
            py, px = int((fy1 - fy0) * pad), int((fx1 - fx0) * pad)
            out.append(im.crop((max(0, fx0 - px), max(0, fy0 - py), min(W, fx1 + px), min(H, fy1 + py))))
    return out


# ------------------------------------------------------------ add
def _unique(folder_, name):
    stem, ext = os.path.splitext(name)
    cand, n = name, 1
    while (folder_ / cand).exists():
        n += 1
        cand = f"{stem}_{n}{ext}"
    return cand


def _manifest_entries(manifest, ids):
    mp = Path(manifest)
    data = _read_json(mp, "manifest")
    assets = data.get("assets") if isinstance(data, dict) else None
    if not isinstance(assets, list):
        raise DatasetError(f"{mp} is not a batch manifest (expected an object with an 'assets' list)")
    by_id = {a.get("id"): a for a in assets if isinstance(a, dict)}
    out = []
    for i in ids:
        a = by_id.get(i)
        if a is None:
            raise DatasetError(f"{mp} has no asset with id '{i}'")
        if not a.get("file"):
            raise DatasetError(f"asset '{i}' in {mp} has no file")
        f = Path(a["file"])
        out.append((str(f if f.is_absolute() else mp.parent / f), a.get("prompt"), i))
    return out


def size_warning(meta, items):
    """The 'too few images' warning for this dataset, or None."""
    need = MIN_IMAGES.get(meta.get("kind"))
    live = [i for i in items if i.get("status") != "rejected"]
    if need is None or len(live) >= need:
        return None
    kept = sum(1 for i in live if i.get("status") == "kept")
    return (f"warning: a {meta['kind']} set wants at least {need} images and this one has {len(live)} "
            f"({kept} kept, {len(live) - kept} candidates): add more, or grow it with "
            f"`lora expand {meta['name']} --zoom N --lighting N --poses N`")


def add(cfg, name, images=(), source=None, from_manifest=None, ids=None, crop_figures=False, subset=None):
    """Copy images into raw/ and record them. Returns {"added": [files], "warnings": [text]}. Nothing is copied when
    any image is refused."""
    meta = load_meta(cfg, name)
    entries = [(str(p), None, None) for p in images or ()]
    if from_manifest:
        if not ids:
            raise DatasetError("--from-manifest needs --ids A,B (the assets to take)")
        entries += _manifest_entries(from_manifest, ids)
    elif ids:
        raise DatasetError("--ids goes with --from-manifest")
    if not entries:
        raise DatasetError("no images given: lora add NAME IMAGE... [--source ...]")
    if source is None and not images and from_manifest:
        source = "generated-local"  # a batch manifest is this PC's own generations
    if source not in SOURCES:
        raise DatasetError(f"--source is required, one of {', '.join(SOURCES)} (where the images came from), "
                           f"got {source!r}")
    if meta["kind"] == "outfit":
        if subset not in meta["triggers"]:
            raise DatasetError(f"an outfit's images each belong to a subset: --subset one of {', '.join(meta['triggers'])}")
    elif subset:
        raise DatasetError("--subset is only for an outfit dataset")

    problems = []
    for path, _, _ in entries:
        if not os.path.isfile(path):
            problems.append(f"not found: {path}")
            continue
        why = refusal(path, cfg)
        if why:
            problems.append(f"refused {path}: {why}")
    if problems:
        raise DatasetError("nothing added.\n" + "\n".join(problems))

    ds = folder(cfg, name)
    raw = ds / "raw"
    items = load_items(cfg, name)
    added, warnings = [], []
    for path, prompt, mid in entries:
        prompt = prompt or provenance.prompt(path)
        common = {"prompt": prompt or None, "manifest_id": mid, "subset": subset, "from": os.path.abspath(path)}
        if crop_figures:
            crops = [c for c in figures(path) if c.width * c.height >= MIN_CROP_AREA]
            if not crops:
                warnings.append(f"warning: no figure found on {Path(path).name} (--crop-figures wants figures on a "
                                "plain background with a margin of at least 24 px at each side)")
            stem = re.sub(r"[^\w.-]+", "_", Path(path).stem)
            for k, c in enumerate(crops):
                fn = _unique(raw, f"{stem}_c{k:02d}.png")
                c.save(raw / fn)
                items.append(_item(f"raw/{fn}", "crop", source, "kept", **common))
                added.append(f"raw/{fn}")
        else:
            fn = _unique(raw, Path(path).name)
            shutil.copy2(path, raw / fn)
            items.append(_item(f"raw/{fn}", "pick", source, "kept", **common))
            added.append(f"raw/{fn}")
    save_items(cfg, name, items)
    warn = size_warning(meta, items)
    if warn:
        warnings.append(warn)
    return {"added": added, "warnings": warnings}


# ------------------------------------------------------------ zoom (pure PIL)
def zoom_box(w, h, frame):
    """(x0, y0, x1, y1) of a framing, always inside the w x h image. `frame` is an ZOOM_FRAMES entry."""
    _, hf, aspect = frame
    bh = max(1, min(h, round(h * hf)))
    bw = max(1, min(w, round(bh * aspect)))
    x0 = (w - bw) // 2
    return x0, 0, x0 + bw, bh


def _zoom(ds, sources, n):
    """Make up to n zoom crops in exp/ (framing by framing across the sources). Returns (items, notes)."""
    made, notes = [], []
    upright = []
    for it in sources:
        try:
            with Image.open(ds / it["file"]) as im:
                w, h = im.size
        except OSError:
            continue
        if h >= UPRIGHT * w:
            upright.append((it, w, h))
    if not upright:
        return made, ["no zoom crops: they need an upright figure (taller than wide) with the head at the top; "
                      "none of the picks is"]
    for frame in ZOOM_FRAMES:
        for it, w, h in upright:
            if len(made) >= n:
                break
            box = zoom_box(w, h, frame)
            if min(box[2] - box[0], box[3] - box[1]) < MIN_ZOOM_SIDE:
                continue
            fn = f"zoom_{_tag(it['file'])}_{frame[0]}.png"
            if not (ds / "exp" / fn).exists():
                with Image.open(ds / it["file"]) as im:
                    im.convert("RGB").crop(box).save(ds / "exp" / fn)
            if any(m["file"] == f"exp/{fn}" for m in made):
                continue
            made.append(_item(f"exp/{fn}", "zoom", it["source"], "candidate", parent=it["file"],
                              prompt=it.get("prompt"), subset=it.get("subset")))
    if len(made) < n:
        notes.append(f"made {len(made)} of {n} zoom crops (every framing of every upright pick, at least "
                     f"{MIN_ZOOM_SIDE} px, is done)")
    return made, notes


# ------------------------------------------------------------ batch jobs
def strip_views(prompt):
    """A generation prompt without its multi-view words (an expansion is one figure in one view)."""
    tags = [t.strip() for t in str(prompt or "").split(",") if t.strip()]
    return ", ".join(t for t in tags if not _VIEWTAGS.search(t))


def _snap(v, lo=64, mult=8):
    return max(lo, int(v) // mult * mult)


def _size_like(path, mult=8, megapixels=1.0e6):
    """About a megapixel at the image's own shape, multiples of `mult`."""
    with Image.open(path) as im:
        w, h = im.size
    sc = (megapixels / (w * h)) ** 0.5
    return [max(512, _snap(w * sc, mult=mult)), max(512, _snap(h * sc, mult=mult))]


def _seed(name, k, base):
    return base + k + zlib.crc32(name.encode("utf-8")) % 1000


def _tag(name):
    """A file-name-safe label for an image that is unique per `name` (its raw/ file name or a guide's view tag): the
    readable part of the name, then a hash of the whole name, so names that sanitize alike (or not at all, as with
    non-ASCII ones) still differ, and the label does not depend on the order the images were added in."""
    readable = re.sub(r"[^A-Za-z0-9_-]+", "-", str(name)).strip("-")[:40] or "img"
    return f"{readable}-{zlib.crc32(str(name).encode('utf-8')):08x}"


def _ids():
    seen = set()

    def make(ident):
        n, cand = 1, ident
        while cand.casefold() in seen:
            n += 1
            cand = f"{ident}-{n}"
        seen.add(cand.casefold())
        return cand
    return make


def _need_words(name, meta, sources, subject):
    """Give the picks without a prompt the words in `subject`, else refuse: a job that only says "1girl" draws a
    stranger (six relights of a silver-haired knight: two went blonde and every armor was redrawn)."""
    bare = [i for i in sources if not strip_views(i.get("prompt"))]
    if not bare or meta.get("kind") == "style":
        return
    if not strip_views(subject):
        raise DatasetError(f"no words say what {', '.join(i['file'] for i in bare)} looks like, so new pictures would "
                           f"drift. Describe the design: lora expand {name} --prompt \"hair, eyes, outfit, colors, "
                           "weapon\" ... (kept for later runs)")
    for i in bare:
        i["prompt"] = strip_views(subject)


def _subject(item, meta):
    """The words a job describes its subject with: the source's own generation prompt, else the class tags."""
    return strip_views(item.get("prompt")) or ", ".join(meta.get("class_tags") or []) or "illustration"


def _job(meta, **kw):
    j = {"batch": "exp", "model": meta["base"], "negative": NEGATIVE, "loras": [], "hires": 1}
    j.update(kw)
    return j


def canny_guide(src, size, keep=0.10):
    """An edge map of `src` at `size`: white edges on black (the shape a canny ControlNet reads). Gradient magnitude of
    a lightly blurred greyscale, the strongest `keep` share of pixels, thickened by one pixel. numpy + scipy only."""
    from scipy import ndimage
    with Image.open(src) as im:
        g = np.asarray(im.convert("L").resize(tuple(size), Image.LANCZOS), dtype=np.float32)
    g = ndimage.gaussian_filter(g, 1.0)
    mag = np.hypot(ndimage.sobel(g, 0), ndimage.sobel(g, 1))
    edge = mag >= max(float(np.quantile(mag, 1.0 - keep)), 1e-3)
    edge = ndimage.binary_dilation(edge, iterations=1)
    return Image.fromarray((edge * 255).astype(np.uint8)).convert("RGB")


def _lighting_jobs(ds, meta, sources, n, ident, mode="structured"):
    jobs, notes = [], []
    cap = len(sources) * len(LIGHTING)
    if n > cap:
        notes.append(f"--lighting {n} capped at {cap} ({len(sources)} picks x {len(LIGHTING)} lighting phrases)")
        n = cap
    structured = mode == "structured"
    guides = ds / "exp" / "guides"
    for k in range(n):
        it, phrase = sources[k % len(sources)], LIGHTING[(k // len(sources)) % len(LIGHTING)]
        src = ds / it["file"]
        # structured jobs have their own ids: `resume` would otherwise skip them for an old subtle run's file
        jid = ident(f"{meta['name']}-{'relight' if structured else 'light'}-{_tag(it['file'])}"
                    f"-{(k // len(sources)) % len(LIGHTING) + 1}")
        size = _size_like(src)
        init = src
        if structured:  # the pick graded towards its light first: img2img at 0.55 alone barely moved it
            guides.mkdir(parents=True, exist_ok=True)
            init = light.grade(src, phrase, guides / f"graded-{_tag(it['file'])}-{(k // len(sources)) % len(LIGHTING) + 1}.png")
        j = _job(meta, id=jid, code="light", prompt=", ".join([_subject(it, meta), phrase]),
                 seed=_seed(meta["name"], k, 300000), size=size, init=str(init),
                 denoise=LIGHT_STRUCT_DENOISE if structured else LIGHT_DENOISE, _item=("lighting", it))
        if structured:
            guides.mkdir(parents=True, exist_ok=True)
            gp = guides / f"canny-{_tag(it['file'])}.png"
            if not gp.is_file():
                canny_guide(src, size).save(gp)
            j["controls"] = [{**LIGHT_STRUCT_CONTROL, "image": str(gp)}]
        jobs.append(j)
    return jobs, notes


def _measure_light(ds, parent, fn):
    """`light.measure` of a lighting image against its pick, or None when either file is missing or unreadable."""
    try:
        return light.measure(ds / parent["file"], ds / fn)
    except (OSError, ValueError):
        return None


def split_views(path):
    """The separate figures of a pose sheet: split at empty (black) columns. A sheet with one figure gives one view.
    Returns cropped PIL images (the bounding box of each figure)."""
    im = Image.open(path).convert("RGB")
    a = np.asarray(im).sum(2) > 24
    cols = a.any(0)
    segs, start = [], None
    for x, on in enumerate(list(cols) + [False]):
        if on and start is None:
            start = x
        if not on and start is not None:
            if x - start >= max(4, im.width // 100):
                segs.append((start, x))
            start = None
    views = []
    for x0, x1 in segs:
        rows = np.nonzero(a[:, x0:x1].any(1))[0]
        if len(rows):
            views.append(im.crop((x0, int(rows.min()), x1, int(rows.max()) + 1)))
    return views


def pose_guide(view, size):
    """One skeleton, scaled to fit and centred on a black canvas of `size` (the ControlNet stretches a guide to the
    canvas, so the guide has the canvas's shape)."""
    W, H = size
    sc = min(0.9 * H / view.height, 0.9 * W / view.width)
    v = view.resize((max(1, round(view.width * sc)), max(1, round(view.height * sc))), Image.LANCZOS)
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    canvas.paste(v, ((W - v.width) // 2, (H - v.height) // 2))
    return canvas


def _pose_jobs(ds, meta, sources, n, sheet, ident):
    if not sheet:
        raise DatasetError("--poses needs --pose-sheet P (a skeleton sheet: make-pose-sheet writes one)")
    if not os.path.isfile(sheet):
        raise DatasetError(f"pose sheet not found: {sheet}")
    views = split_views(sheet)
    if not views:
        raise DatasetError(f"no skeleton found on {sheet} (an OpenPose sheet is coloured lines on black)")
    guides = ds / "exp" / "guides"
    guides.mkdir(parents=True, exist_ok=True)
    paths = []
    for v, view in enumerate(views):
        gp = guides / f"pose-{v + 1}.png"
        pose_guide(view, POSE_SIZE).save(gp)
        paths.append(str(gp))
    cap = len(sources) * len(views)
    notes = []
    if n > cap:
        notes.append(f"--poses {n} capped at {cap} ({len(sources)} picks x {len(views)} poses on the sheet)")
        n = cap
    jobs = []
    for k in range(n):
        it, v = sources[k % len(sources)], (k // len(sources)) % len(views)
        words = [_subject(it, meta), "solo, full body"]
        caption_prompt = ", ".join(words)  # what the caption starts from: the view is the user's to set (lora mark --view)
        if len(views) == len(POSE_VIEW_TAGS):
            words.append(POSE_VIEW_TAGS[v])
        jid = ident(f"{meta['name']}-pose-{_tag(it['file'])}-{v + 1}")
        jobs.append(_job(meta, id=jid, code="pose", prompt=", ".join(words), negative=POSE_NEGATIVE,
                         seed=_seed(meta["name"], k, 310000), size=list(POSE_SIZE), pose=paths[v],
                         init=str(ds / it["file"]), denoise=POSE_DENOISE, _item=("pose", it), _caption=caption_prompt,
                         **POSE_CN))
    return jobs, notes


def sheet_boxes(width, height, margin=POSE_SHEET_MARGIN, n=len(POSE_SHEET_VIEWS)):
    """The plain quarter of each view of a make-pose-sheet layout: `n` equal columns of the whole height, each trimmed
    `margin` of a column's width at both cut lines. `figure_boxes` is what the crops use; this is the fallback box for
    a view with no figure in it."""
    col = width / n
    trim = col * margin
    return [(round(i * col + trim), 0, round((i + 1) * col - trim), height) for i in range(n)]


def _skeleton_boxes(guide, n):
    """The bounding box (x0, y0, x1, y1) of the skeleton in each of the guide's `n` equal columns, or None for a
    column with none. `guide` is the OpenPose sheet's path."""
    with Image.open(guide) as im:
        on = np.asarray(im.convert("RGB")).sum(2) > 24
    cell = on.shape[1] / n
    out = []
    for i in range(n):
        x0, x1 = round(i * cell), round((i + 1) * cell)
        ys, xs = np.nonzero(on[:, x0:x1])
        out.append((x0 + int(xs.min()), int(ys.min()), x0 + int(xs.max()) + 1, int(ys.max()) + 1) if len(xs) else None)
    return out


def _figure_crop(im):
    """`im` (RGBA) cut to the bounding box of its figure: the alpha when the picture has a cut-out, else the pixels
    unlike the background. The whole picture when no figure is found."""
    alpha = im.getchannel("A") if im.getchannel("A").getextrema()[0] < 255 else None
    ys, xs = np.nonzero(_foreground(im.convert("RGB"), alpha))
    if not len(xs):
        return im
    return im.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))


def place_picks(pick, size, out_path, n=len(POSE_SHEET_VIEWS), guide=None):
    """The sheet's init image: the figure of `pick` (a cut-out with alpha, or the pick itself, cut to the figure's
    bounding box) placed in each of the `n` view cells of a `size` canvas on a neutral ground. With the skeleton
    sheet `guide` the figure is scaled to the height of that cell's skeleton and centred on it (so the pick's own
    margins do not shrink it: a knight with a wide backdrop was half the skeleton's height); without one it fits 0.9
    of the cell. Returns out_path."""
    W, H = size
    cell = W / n
    with Image.open(pick) as im:
        fig = _figure_crop(im.convert("RGBA"))
    boxes = _skeleton_boxes(guide, n) if guide else [None] * n
    canvas = Image.new("RGBA", (W, H), SHEET_BG + (255,))
    for i in range(n):
        box = boxes[i]
        if box:
            want_h = box[3] - box[1]
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        else:
            want_h, cx, cy = 0.9 * H, (i + 0.5) * cell, H / 2
        sc = min(want_h / fig.height, 0.96 * cell / fig.width)
        fit = fig.resize((max(1, round(fig.width * sc)), max(1, round(fig.height * sc))), Image.LANCZOS)
        canvas.alpha_composite(fit, (round(cx - fit.width / 2), round(cy - fit.height / 2)))
    canvas.convert("RGB").save(out_path)
    return out_path


def _foreground(img, alpha=None):
    """Boolean mask of the figures on a sheet: the alpha of a cut-out above half, else the pixels that differ from the
    background (the median colour of the outer ring) by more than a flat-background render's noise."""
    if alpha is not None:
        a8 = np.asarray(alpha.convert("L").resize(img.size))
        if (a8 > 128).any():  # a cut-out that found nothing (empty, or too faint to count): read the colours instead
            return a8 > 128
    from scipy import ndimage
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    ring = np.concatenate([a[:4].reshape(-1, 3), a[-4:].reshape(-1, 3), a[:, :4].reshape(-1, 3), a[:, -4:].reshape(-1, 3)])
    bg = np.median(ring, axis=0)
    return ndimage.binary_opening(np.abs(a - bg).max(2) > 48, iterations=2)


def figure_boxes(img, alpha=None, n=len(POSE_SHEET_VIEWS)):
    """One entry per view (left to right): {"box": padded crop box or the plain quarter, "found": a figure was
    there, "cut": it touches the canvas edge, runs into another figure or is not there at all}. Each figure is the
    bounding box of the foreground blobs nearest its view's centre (the alpha of a cut-out when `alpha` is given, else
    the pixels that differ from the background), padded by CROP_PAD and kept inside the canvas. One blob that spans
    several views' centres is all of those figures run together: each is `cut`. A detached blob or speck beside a
    figure also sets `cut` (so the crop is not proposed), with `unsure` true: it is not a cut, its reason differs."""
    from scipy import ndimage
    W, H = img.size
    mask = _foreground(img, alpha)
    lab, count = ndimage.label(ndimage.binary_dilation(mask, iterations=max(2, W // 300)))
    lab = np.where(mask, lab, 0)
    centres = [(i + 0.5) * W / n for i in range(n)]
    raw, merged, specks, main = [None] * n, set(), [], [None] * n  # main: each view's biggest blob (box, area)
    ambiguous = set()  # views whose crop a detached blob or a dropped speck may have changed
    for k in range(1, count + 1):
        ys, xs = np.nonzero(lab == k)
        box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        if len(xs) < 0.002 * W * H:  # specks
            specks.append(box)
            continue
        spans = [i for i, c in enumerate(centres) if box[0] < c < box[2]]
        mine = spans if len(spans) > 1 else [min(range(n), key=lambda i: abs(centres[i] - (box[0] + box[2]) / 2))]
        merged.update(mine if len(spans) > 1 else [])
        for i in mine:
            if main[i] is None or len(xs) > main[i][1]:
                main[i] = (box, len(xs))
            raw[i] = box if raw[i] is None else (min(raw[i][0], box[0]), min(raw[i][1], box[1]),
                                                 max(raw[i][2], box[2]), max(raw[i][3], box[3]))
    quarters = sheet_boxes(W, H, n=n)
    out = []
    for i in range(n):
        r = raw[i]
        if r is None:
            out.append({"box": quarters[i], "found": False, "cut": True})
            continue
        pw, ph = round((r[2] - r[0]) * CROP_PAD), round((r[3] - r[1]) * CROP_PAD)
        box = (max(0, r[0] - pw), max(0, r[1] - ph), min(W, r[2] + pw), min(H, r[3] + ph))
        m = main[i][0]  # a second blob that widens the figure by more than 15%, or a speck beside it: look at it
        grown = (r[2] - r[0]) > 1.15 * (m[2] - m[0]) or (r[3] - r[1]) > 1.15 * (m[3] - m[1])
        speck = any(box[0] < q[2] and q[0] < box[2] and box[1] < q[3] and q[1] < box[3] and not (r[0] <= q[0] and q[2] <= r[2] and r[1] <= q[1] and q[3] <= r[3]) for q in specks)
        edge = r[0] <= EDGE_TOL or r[1] <= EDGE_TOL or r[2] >= W - EDGE_TOL or r[3] >= H - EDGE_TOL
        clash = any(j != i and raw[j] is not None and box[0] < raw[j][2] and raw[j][0] < box[2]
                    and box[1] < raw[j][3] and raw[j][1] < box[3] for j in range(n))
        cut = edge or clash or i in merged
        out.append({"box": box, "found": True, "cut": cut or grown or speck, "unsure": (grown or speck) and not cut})
    return out


def crop_sheet(path, out_stem, alpha_path=None):
    """Cut the four figures out of a generated pose sheet, each by its own bounding box (see `figure_boxes`; the alpha
    of `alpha_path` when it exists). Writes `<out_stem>-<view>.png` for each and returns [(view label, path, reason)]:
    `reason` is "" for a whole figure, else why it is not proposed (a figure cut by the crop, or none in the view)."""
    out = []
    with Image.open(path) as im:
        im = im.convert("RGB")
        alpha = None
        if alpha_path and os.path.isfile(alpha_path):
            with Image.open(alpha_path) as a:
                alpha = a.convert("RGBA").getchannel("A")
        for label, fig in zip(POSE_SHEET_VIEWS, figure_boxes(im, alpha)):
            dst = f"{out_stem}-{label}.png"
            im.crop(fig["box"]).save(dst)
            why = ("" if not fig["cut"] else "no figure found in this view" if not fig["found"]
                   else UNSURE_REASON if fig.get("unsure") else CUT_REASON)
            out.append((label, dst, why))
    return out


def _pick_cutout(ds, it, cutout, warnings):
    """A cut-out of the pick for the sheet's init image: the pick itself when it already has one, a cut-out file made
    for it earlier, else `cutout(src, dst)` (BiRefNet) when it can run. None means place the pick as it is."""
    src = ds / it["file"]
    with Image.open(src) as im:
        if "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 255:
            return src
    dst = ds / "exp" / "guides" / f"cutout-{_tag(it['file'])}.png"
    if dst.is_file():
        return dst
    if cutout is None:
        return None
    try:
        cutout(str(src), str(dst))
    except (Exception, SystemExit) as e:  # the cut-out is an improvement: a missing model or a stopped ComfyUI must not stop the sheet
        warnings.append(f"warning: no cut-out of {it['file']} ({e or 'cut-out failed'}); the sheet starts from the pick as it is")
        return None
    return dst if dst.is_file() else None


def _pose_sheet_jobs(ds, meta, sources, n, sheet, ident, cutout=None, licence_check=None):
    """`--pose-mode sheet`: n img2img jobs, each one 4-view sheet. The init image is
    the pick (its cut-out when there is one) placed in each view cell on a neutral ground, at SHEET_DENOISE, under the
    OpenPose skeleton sheet, so the design carries over while the pose turns. No LoRA and no view words; `expand` crops
    each output into four candidates when it comes back."""
    guides = ds / "exp" / "guides"
    guides.mkdir(parents=True, exist_ok=True)
    guide = guides / "pose-sheet.png"
    if sheet:
        if not os.path.isfile(sheet):
            raise DatasetError(f"pose sheet not found: {sheet}")
        found = split_views(sheet)
        if not found:
            raise DatasetError(f"no skeleton found on {sheet} (an OpenPose sheet is coloured lines on black)")
        if len(found) != len(POSE_SHEET_VIEWS):
            raise DatasetError(f"--pose-mode sheet needs the four-view sheet that make-pose-sheet writes; {sheet} has "
                               f"{len(found)} figure(s). Use --pose-mode each for another sheet")
        with Image.open(sheet) as im:
            W, H = im.size
            size = [POSE_SHEET_SIZE[0], max(512, _snap(POSE_SHEET_SIZE[0] * H / W))]
            im.convert("RGB").resize(tuple(size), Image.LANCZOS).save(guide)
    else:  # no sheet given: the standard one at the job's size
        size = list(POSE_SHEET_SIZE)
        Image.fromarray(poses_mod.turnaround_sheet(POSE_SHEET_SIZE)).save(guide)
    jobs, warnings, inits = [], [], {}
    if cutout is not None and licence_check is not None:
        # an open licence must stop the run before the cut-out does any ComfyUI work: skip the cut-out, and the batch
        # (which checks the same licences first thing) then exits 5 with its own message
        try:
            licence_check([_job(meta, id="licence-check", code="pose", prompt="", pose=str(guide), size=size, **SHEET_CN)])
        except SystemExit:
            cutout = None
    for k in range(n):
        it = sources[k % len(sources)]
        if it["file"] not in inits:  # one init canvas per pick
            before = len(warnings)
            inits[it["file"]] = place_picks(_pick_cutout(ds, it, cutout, warnings) or ds / it["file"], size,
                                            guides / f"sheet-init-{_tag(it['file'])}.png", guide=guide)
            if len(warnings) > before:  # the cut-out can't run: don't try (and warn) again for the other picks
                cutout = None
        subject = _subject(it, meta)
        classes = [c for c in meta.get("class_tags") or [] if c.lower() not in subject.lower()]
        words = [subject, *classes, "full body", "simple background"]
        jid = ident(f"{meta['name']}-posesheet-{_tag(it['file'])}-{k // len(sources) + 1}")
        jobs.append(_job(meta, id=jid, code="pose", prompt=", ".join(words), negative=POSE_SHEET_NEGATIVE,
                         seed=_seed(meta["name"], k, 320000), size=size, pose=str(guide), init=str(inits[it["file"]]),
                         denoise=SHEET_DENOISE, _item=("pose-sheet", it),
                         _caption=", ".join([subject, *classes, "full body"]), **SHEET_CN))
    return jobs, warnings


def heading_pairs(folder_):
    """[(tag, depth, lines, clay or None)] for every view with both guides in the folder: <tag>_depthguide.png (or
    <tag>_depth.png) and <tag>_lineart.png, plus <tag>_clay.png when present (see references/guided-3d.md)."""
    folder_ = Path(folder_)
    if not folder_.is_dir():
        raise DatasetError(f"--headings folder not found: {folder_}")
    out = []
    for lines in sorted(folder_.glob("*_lineart.png")):
        tag = lines.name[:-len("_lineart.png")]
        depth = next((p for p in (folder_ / f"{tag}_depthguide.png", folder_ / f"{tag}_depth.png") if p.is_file()), None)
        if depth is None:
            continue
        clay = folder_ / f"{tag}_clay.png"
        out.append((tag, depth, lines, clay if clay.is_file() else None))
    if not out:
        raise DatasetError(f"no guide pairs in {folder_}: each view needs <view>_lineart.png and <view>_depthguide.png "
                           "(references/guided-3d.md makes them)")
    return out


def _heading_jobs(cfg, ds, meta, headings, subject, sources, ident):
    words = subject or (strip_views(sources[0].get("prompt")) if sources else "") \
        or ", ".join(meta.get("class_tags") or []) or "an object"
    seed = _seed(meta["name"], 0, 400000)  # one seed for every view of the one design
    jobs = []
    pairs = heading_pairs(headings)
    problems = []
    for tag, depth, lines, clay in pairs:  # the same refusals as `add`: a guide or clay may come from a user's own mini
        for f in (depth, lines, clay):
            why = f and refusal(f, cfg)
            if why:
                problems.append(f"refused {f}: {why}")
    if problems:
        raise DatasetError("no heading jobs made.\n" + "\n".join(problems))
    for tag, depth, lines, clay in pairs:
        with Image.open(clay or depth) as im:
            size = [_snap(im.width, mult=16), _snap(im.height, mult=16)]
        view = HEADING_VIEW_TAGS.get(tag, re.sub(r"[_-]+", " ", tag))
        controls = [{"model": "cn_depth", "image": str(depth), "strength": 0.9, "end": 0.85},
                    {"model": "cn_union", "image": str(lines), "strength": 0.75, "end": 0.8, "type": "canny"}]
        j = _job(meta, id=ident(f"{meta['name']}-head-{_tag(tag)}"), code="heading",
                 prompt=", ".join([words, view, "simple background"]), seed=seed, size=size, controls=controls,
                 hires=HEADING_HIRES, hires_denoise=HEADING_HIRES_DENOISE, _item=("heading", None),
                 _caption=", ".join([words, "simple background"]))  # no view tag: the user sets it (lora mark --view)
        if clay:
            j["init"], j["denoise"] = str(clay), HEADING_DENOISE
        jobs.append(j)
    return jobs


def expand(cfg, name, zoom=0, lighting=0, poses=0, pose_sheet=None, headings=None, subject=None, front=False,
           run_batch=None, lighting_mode="structured", pose_mode="sheet", cutout=None,
           licence_check=None):
    """Grow a dataset. Zoom crops are made at once; lighting, pose and heading variants are written to
    exp/jobs.json and run through run_batch(jobs_path, out_root, manifest_path, resume=True, front=front), whose
    results land in exp/<id>.png with the manifest at exp/manifest.json. Every new image is a `candidate`.
    `lighting_mode` structured (default, provisional) holds the shape with a canny control at denoise 0.55; subtle is
    the old denoise 0.35. `pose_mode` sheet (default, provisional) starts one 4-view sheet per job from the pick placed in each view
    cell (its cut-out when `cutout(src, dst)` can make one), then crops each figure by its own bounding box into four
    candidates (origin pose, `view` empty, `suggested_view` the requested view); a crop that touches the canvas edge or
    another figure is stored as rejected and never proposed.
    Returns {"added": [files], "failed": [job ids], "jobs": n, "warnings": [text]}."""
    meta = load_meta(cfg, name)
    if lighting_mode not in LIGHTING_MODES:
        raise DatasetError(f"--lighting-mode must be one of {', '.join(LIGHTING_MODES)}, got '{lighting_mode}'")
    if pose_mode not in POSE_MODES:
        raise DatasetError(f"--pose-mode must be one of {', '.join(POSE_MODES)}, got '{pose_mode}'")
    if not (zoom or lighting or poses or headings):
        raise DatasetError("nothing to expand: give --zoom N, --lighting N, --poses N or --headings DIR")
    for what, n in (("--zoom", zoom), ("--lighting", lighting), ("--poses", poses)):
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise DatasetError(f"{what} must be a whole number, 0 or more")
    ds = folder(cfg, name)
    items = load_items(cfg, name)
    have = {i["file"] for i in items}
    sources = [i for i in items if i.get("origin") in ("pick", "crop") and i.get("status") == "kept"
               and (ds / i["file"]).is_file()]
    if (zoom or lighting or poses) and not sources:
        raise DatasetError(f"'{name}' has no kept picks to expand from: lora add {name} IMAGE... first")
    if lighting or poses:
        _need_words(name, meta, sources, subject)
        save_items(cfg, name, items)
    warnings, new_items = [], []
    if zoom:
        made, notes = _zoom(ds, sources, zoom)
        new_items += [i for i in made if i["file"] not in have]
        warnings += notes
    ident, jobs = _ids(), []
    if lighting:
        j, notes = _lighting_jobs(ds, meta, sources, lighting, ident, lighting_mode)
        jobs += j
        warnings += notes
    if poses:
        if pose_mode == "sheet":
            j, notes = _pose_sheet_jobs(ds, meta, sources, poses, pose_sheet, ident, cutout, licence_check)
        else:
            j, notes = _pose_jobs(ds, meta, sources, poses, pose_sheet, ident)
        jobs += j
        warnings += notes
    if headings:
        jobs += _heading_jobs(cfg, ds, meta, headings, subject, sources, ident)
    failed, sheet_cut_failed = [], False
    if jobs:
        origins = {j["id"]: j.pop("_item") for j in jobs}
        captions = {j["id"]: j.pop("_caption", None) or j["prompt"] for j in jobs}
        jobs_path = ds / "exp" / "jobs.json"
        _write_json(jobs_path, jobs)
        if run_batch is None:
            raise DatasetError("expand needs run_batch to generate lighting, pose and heading variants")
        run_batch(str(jobs_path), str(ds), str(ds / "exp" / "manifest.json"), resume=True, front=front)
        for j in jobs:
            fn = f"exp/{j['id']}.png"
            if not (ds / fn).is_file():
                failed.append(j["id"])
                continue
            origin, parent = origins[j["id"]]
            if origin == "pose-sheet":  # one sheet came back; its four crops are the candidates
                try:
                    alpha_path = None
                    if cutout is not None and not sheet_cut_failed:  # the sheet's BiRefNet alpha: each figure's own outline
                        alpha_path = ds / "exp" / "guides" / f"alpha-{j['id']}.png"
                        try:
                            if not alpha_path.is_file():
                                cutout(str(ds / fn), str(alpha_path))
                        except (Exception, SystemExit) as e:
                            sheet_cut_failed = True  # once per run
                            warnings.append(f"warning: no cut-out of the sheet {j['id']} ({e or 'cut-out failed'}); "
                                            "its figures are found by colour instead")
                    crops = crop_sheet(ds / fn, str(ds / "exp" / j["id"]), alpha_path)
                except OSError as e:  # a truncated or unreadable render (UnidentifiedImageError is one)
                    try:
                        (ds / fn).unlink()  # batch --resume skips a job whose file exists: remove it so a re-run renders it again
                    except OSError:
                        pass
                    failed.append(j["id"])
                    warnings.append(f"warning: the pose sheet {j['id']} came back unreadable ({e}); it was removed, "
                                    f"run the same `lora expand` again to render it again")
                    continue
                for label, dst, why in crops:
                    cfn = f"exp/{Path(dst).name}"
                    if cfn not in have:  # an img2img of the pick: it keeps the pick's source, as zoom and each-mode do
                        new_items.append(_item(cfn, "pose", parent["source"], "rejected" if why else "candidate",
                                               parent=parent["file"], prompt=captions[j["id"]],
                                               subset=parent.get("subset"), view="", suggested_view=label,
                                               reason=why or None, by="expand" if why else None))
                continue
            if fn in have:
                continue
            shift = None
            if origin == "lighting" and parent:  # how much light actually changed, kept so build need not redo it
                shift = _measure_light(ds, parent, fn)
            new_items.append(_item(fn, origin, parent["source"] if parent else "generated-local",
                                   "candidate", parent=parent["file"] if parent else None,
                                   prompt=captions[j["id"]], subset=parent.get("subset") if parent else None,
                                   view="" if origin in ("pose", "heading") else None, light_shift=shift))
    items += new_items
    save_items(cfg, name, items)
    warn = size_warning(meta, items)
    if warn:
        warnings.append(warn)
    return {"added": [i["file"] for i in new_items], "failed": failed, "jobs": len(jobs), "warnings": warnings}

