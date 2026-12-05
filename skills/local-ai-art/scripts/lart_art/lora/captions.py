"""LoRA captions, prune, build and the dataset hash: `lora build`, `lora prune`.

`build` turns the KEPT images of a dataset (items.json status "kept"; picks and figure crops start kept, expansions
become kept when the gate or the user keeps them) into kohya-ss training folders:

    training/datasets/<name>/img/<repeats>_<trigger>/<image>.png + <image>.txt     long side at most 1536
    training/datasets/<name>/captions_full/<repeats>_<trigger>/<image>.txt         written by `prune`, the originals

Captions come from each image's generation prompt when it is known (picks added with --from-manifest and every
expansion carry it in items.json), with the boilerplate quality tags removed; otherwise from the dataset's class
tags plus a framing tag read from the crop. The trigger always comes first (keep_tokens = 1).
    noobai      Danbooru-style comma tags:  "<trigger>, <class>, <framing>, <prompt tags>"
    sdxl_base   one plain sentence:         "a painting of <trigger>, <class>, <prompt tags>, <framing>, <lighting>"

`prune` drops identity tags (found in at least `share` of a folder's captions and not a class, framing or view tag),
so the trigger word, not a tag, carries the identity. It always starts from captions_full, so it can be re-run.

`dataset_hash` covers the .png images and .txt captions under img/ (each one's path and bytes) and nothing else
there: sd-scripts' *_sdxl.npz latent caches and Windows litter such as Thumbs.db are left out. Any added, removed,
replaced or re-captioned image changes it, which is what makes an approval (config.approve) go stale.
"""
import hashlib
import re
import shutil
from collections import Counter
from pathlib import Path

from PIL import Image

from lart_art.lora import dataset, light
from lart_art.lora.dataset import DatasetError

MAX_SIDE = 1536
BASE_REPEATS = 4
STYLE_REPEATS = 2  # an earlier use trained its style at 2
TRAINING_FILES = (".png", ".txt")  # what build writes; sd-scripts' *_sdxl.npz caches and Windows litter are not data
MAX_REPEATS = 12
SHARE = 0.6
IMG, FULL = "img", "captions_full"

# Quality / style boilerplate that says nothing about the subject (an earlier use's list, generalised)
BOILER = re.compile(
    r"^(masterpiece|best quality|high quality|good quality|amazing quality|worst quality|low quality|newest|absurdres|"
    r"highres|very aesthetic|very awa|safe|sensitive|.*key visual.*|semi-realistic|soft bloom|cinematic lighting|"
    r"painterly.*|polished.*|detailed.*|highly detailed|extremely detailed|ultra detailed|intricate details|"
    r"sharp focus|8k|4k|concept art|character sheet|reference sheet|turnaround|multiple views|simple background|"
    r"grey background|gray background)$")

# Tags that stay through prune (an earlier use's set): class, framing and view tags
FRAMING = ("full body", "upper body", "cowboy shot", "portrait", "close-up", "face")
KEEP = {"1boy", "1girl", "solo", "male focus", "female focus", "no humans", "robot", "android", "humanoid robot",
        "standing", "sitting", "walking", "front view", "three-quarter view", "from side", "profile", "from behind",
        "from above", "from below", "top view", "rear view", "profile view", "looking at viewer", "facing viewer", "simple background", "white background",
        "black background", "grey background", *FRAMING}

# a zoom crop's framing (dataset.ZOOM_FRAMES names) as a tag
ZOOM_TAGS = {"face": "portrait", "head-and-shoulders": "upper body", "three-quarter": "cowboy shot"}
TALL = 1.3  # an image at least this much taller than wide is read as a full-body figure
FRAMED_KINDS = ("character", "outfit")  # a style or an object has no body framing


# ------------------------------------------------------------ captions
def _clean_tag(t):
    t = t.strip()
    t = re.sub(r"^[(\[{<]+|[)\]}>]+$", "", t).strip()
    t = re.sub(r"\s*:\s*-?[\d.]+$", "", t).strip()
    return t


def clean_tags(prompt, drop=()):
    """The subject tags of a generation prompt: boilerplate, weights, duplicates and `drop` words removed."""
    drop = {d.lower() for d in drop}
    out, seen = [], set()
    for raw in str(prompt or "").split(","):
        t = _clean_tag(raw)
        low = t.lower()
        if not t or len(t) >= 80 or BOILER.match(low) or low in drop or low in seen:
            continue
        seen.add(low)
        out.append(t)
    return out[:40]


def _framing(ds, item):
    """A framing tag read from the crop: a zoom crop's name, else the picture's shape. None for kinds without one."""
    name = Path(item["file"]).stem
    if item.get("origin") == "zoom":
        for frame, tag in ZOOM_TAGS.items():
            if name.endswith("_" + frame):
                return tag
    try:
        with Image.open(ds / item["file"]) as im:
            w, h = im.size
    except OSError:
        return None
    return "full body" if h >= TALL * w else "upper body"


def _lighting(tags):
    """Split the lighting phrases an expansion added out of its tags: (lighting tags, the other tags). A phrase
    counts when every comma part of it is among the tags (dataset.LIGHTING phrases have two)."""
    low = {t.lower() for t in tags}
    named = []
    for phrase in dataset.LIGHTING:
        parts = [p.strip() for p in phrase.split(",")]
        if all(p in low for p in parts):
            named += parts
    return [t for t in tags if t.lower() in named], [t for t in tags if t.lower() not in named]


def _dedupe(tags):
    seen, out = set(), []
    for t in tags:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def needs_view(item):
    """A pose or heading image whose user has not set its view yet: `expand` stores `view: ""` on new ones, and
    `lora mark --view` fills it. Items from before that have no `view` key and keep the tags already in their prompt."""
    return item.get("origin") in ("pose", "heading") and "view" in item and not item["view"]


def caption(meta, item, trigger, framing=None, all_triggers=()):
    """One caption line (see the module text)."""
    classes = list(meta.get("class_tags") or [])
    tags = clean_tags(item.get("prompt"), drop=[trigger, *all_triggers])
    tags = [t for t in tags if t.lower() not in {c.lower() for c in classes}]
    lit, tags = _lighting(tags)
    if light.too_subtle(item):  # the light did not show in the picture: no lighting tag
        lit = []
    frame = [t for t in tags if t.lower() in FRAMING]  # the prompt's own framing tags, else the one read from the crop
    tags = [t for t in tags if t.lower() not in FRAMING]
    if not frame and framing:
        frame = [framing]
    seen = {t.lower() for t in tags}  # the view the user set with `lora mark --view`, after the prompt's own tags
    tags += [t for t in clean_tags(item.get("view")) if t.lower() not in seen]
    if meta.get("base") == "noobai":
        parts = [trigger, *classes, *frame, *tags, *lit]
    else:
        parts = [f"a painting of {trigger}", *classes, *tags, *frame, *lit]
    return ", ".join(_dedupe(parts))


# ------------------------------------------------------------ repeats
def repeats(counts, base=BASE_REPEATS):
    """{subset: repeats}: the biggest subset gets `base`, the others as many as bring images x repeats up to
    its level, at most MAX_REPEATS (an earlier use: 4 for a 20-image subset beside 5-image ones that got 12)."""
    top = max(counts.values())
    return {k: max(1, min(MAX_REPEATS, round(top * base / n))) for k, n in counts.items()}


# ------------------------------------------------------------ build
def _triggers(meta):
    t = meta.get("triggers")
    return dict(t) if isinstance(t, dict) else {None: t[0]}


def _trigger_for(meta, item):
    triggers = _triggers(meta)
    if meta.get("kind") != "outfit":
        return triggers[None]
    sub = item.get("subset")
    if sub not in triggers:
        raise DatasetError(f"{item['file']} has no subset (an outfit's images each belong to one of: "
                           f"{', '.join(triggers)})")
    return triggers[sub]


def _out_name(file, used):
    stem = re.sub(r"[^\w.-]+", "_", str(file).rsplit(".", 1)[0]).strip("_") or "image"
    name, n = stem, 1
    while name in used:
        n += 1
        name = f"{stem}_{n}"
    used.add(name)
    return name


def _save_resized(src, dst):
    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        if max(w, h) > MAX_SIDE:
            s = MAX_SIDE / max(w, h)
            im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)
        im.save(dst, format="PNG")


def _measure_lighting(ds, items, kept):
    """Measure the kept lighting images that have no stored `light_shift` (made before it was recorded) against their
    pick, when both files exist. Stored on the item so it is not measured again. True when any was added."""
    added = False
    for i in kept:
        if i.get("origin") != "lighting" or "light_shift" in i or not i.get("parent"):
            continue
        m = dataset._measure_light(ds, {"file": i["parent"]}, i["file"])
        if m:
            i["light_shift"] = m
            added = True
    return added


def build(cfg, name):
    """Write the kept images and their captions into img/. Returns {"images", "folders": {folder: n},
    "dataset_hash", "warnings"}. Starts from scratch: img/ and captions_full/ are replaced."""
    meta = dataset.load_meta(cfg, name)
    items = dataset.load_items(cfg, name)
    ds = dataset.folder(cfg, name)
    kept = [i for i in items if i.get("status") == "kept"]
    if not kept:
        raise DatasetError(f"no kept images in '{name}': lora add / lora gate / lora mark keep decide what trains")

    measured = _measure_lighting(ds, items, kept)
    if measured:
        dataset.save_items(cfg, name, items)
    problems = []
    for i in kept:
        src = ds / i["file"]
        if not src.is_file():
            problems.append(f"missing: {i['file']}")
            continue
        why = dataset.refusal(str(src), cfg)
        if why:
            problems.append(f"refused {i['file']}: {why}")
    if problems:
        raise DatasetError("nothing built.\n" + "\n".join(problems))

    groups = {}
    for i in kept:
        groups.setdefault(_trigger_for(meta, i), []).append(i)
    triggers = list(_triggers(meta).values())
    reps = repeats({t: len(v) for t, v in groups.items()},
                   STYLE_REPEATS if meta.get("kind") == "style" else BASE_REPEATS)

    for sub in (IMG, FULL):
        shutil.rmtree(ds / sub, ignore_errors=True)
    framed = meta.get("kind") in FRAMED_KINDS
    folders, used = {}, set()
    for trig, group in groups.items():
        folder = ds / IMG / f"{reps[trig]}_{trig}"
        folder.mkdir(parents=True)
        for i in group:
            stem = _out_name(i["file"], used)
            _save_resized(ds / i["file"], folder / f"{stem}.png")
            text = caption(meta, i, trig, _framing(ds, i) if framed else None, triggers)
            (folder / f"{stem}.txt").write_text(text, encoding="utf-8", newline="\n")
        folders[folder.name] = len(group)

    warnings = []
    unviewed = [i for i in kept if needs_view(i)]
    if unviewed:
        listed = ", ".join(i["file"] + (f" (requested view: {i['suggested_view']}, check it)" if i.get("suggested_view") else "")
                           for i in unviewed[:6])
        hint = ("; a pose-sheet crop's requested view is a hint: `--view \"<requested view>\"` once you have looked"
                if any(i.get("suggested_view") for i in unviewed) else "")
        warnings.append(f"warning: {len(unviewed)} pose/heading image(s) have no view tag in their caption "
                        f"({listed}{', ...' if len(unviewed) > 6 else ''}): look at each and set it "
                        f"with `lora mark {name} FILE keep --view \"from side, profile\"`{hint}")
    subtle = [i["file"] for i in kept if light.too_subtle(i)]
    if subtle:
        warnings.append(f"warning: lighting too subtle to tag: {len(subtle)} image(s) ({', '.join(subtle[:6])}"
                        f"{', ...' if len(subtle) > 6 else ''}) show less than {light.LIGHT_TAG_MIN} shift of light "
                        f"against their pick, so their captions carry no lighting tag; look at them and `lora mark "
                        f"{name} FILE reject` the ones that are only copies")
    need = dataset.MIN_IMAGES.get(meta.get("kind"))
    if need and len(kept) < need:
        warnings.append(f"warning: a {meta['kind']} set wants at least {need} images and {len(kept)} are kept: "
                        f"grow it with `lora expand {name} --zoom N --lighting N --poses N`")
    new_hash = dataset_hash(cfg, name)
    approved = (meta.get("approval") or {}).get("dataset_hash")
    if approved and approved != new_hash:  # e.g. a lighting tag withheld by the measurement changed a caption
        warnings.append(f"warning: an earlier approval no longer applies: the rebuilt images and captions differ from "
                        f"the ones approved. Show the user the captions again, then `comfy lora approve {name}`")
    return {"images": len(kept), "folders": folders, "dataset_hash": new_hash, "warnings": warnings}


# ------------------------------------------------------------ prune
def _folders(ds, what):
    root = ds / what
    return sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


def prune(cfg, name, share=SHARE):
    """Drop identity tags from img/ captions. Returns {folder: {"captions": n, "removed": [tags]}}."""
    meta = dataset.load_meta(cfg, name)
    ds = dataset.folder(cfg, name)
    folders = _folders(ds, IMG)
    if not folders:
        raise DatasetError(f"'{name}' has no img/ folders yet: run `lora build {name}` first")
    keep = KEEP | {c.lower() for c in meta.get("class_tags") or []}
    for it in dataset.load_items(cfg, name):  # a view the user set is never an identity tag
        keep |= {t.lower() for t in clean_tags(it.get("view"))}
    report = {}
    for d in folders:
        backup = ds / FULL / d.name
        backup.mkdir(parents=True, exist_ok=True)
        files = sorted(d.glob("*.txt"))
        for f in files:  # back up once; every run prunes from the originals
            if not (backup / f.name).exists():
                shutil.copy2(f, backup / f.name)
        caps = {f: [t.strip() for t in (backup / f.name).read_text(encoding="utf-8").split(",") if t.strip()]
                for f in files}
        count = Counter(t.lower() for tags in caps.values() for t in set(x.lower() for x in tags[1:]))
        ident = {t for t, c in count.items() if c >= share * len(caps) and t not in keep}
        removed = set()
        for f, tags in caps.items():
            out, seen = tags[:1], set()
            for t in tags[1:]:
                low = t.lower()
                if low in ident:
                    removed.add(low)
                elif low not in seen:
                    seen.add(low)
                    out.append(t)
            f.write_text(", ".join(out), encoding="utf-8", newline="\n")
        report[d.name] = {"captions": len(caps), "removed": sorted(removed)}
    return report


# ------------------------------------------------------------ hash
def dataset_hash(cfg, name):
    """sha256 over every image and caption under img/ (not the *_sdxl.npz latent caches sd-scripts writes there, nor
    Thumbs.db and the like): its path, and its bytes. Changes when any image is
    added, removed or replaced, or any caption changes."""
    ds = dataset.folder(cfg, name)
    files = sorted(p for d in _folders(ds, IMG) for p in d.iterdir() if p.is_file() and p.suffix.lower() in TRAINING_FILES)
    if not files:
        raise DatasetError(f"'{name}' has no built training folders: run `lora build {name}` first")
    h = hashlib.sha256()
    for p in files:
        h.update(f"{p.parent.name}/{p.name}\n".encode("utf-8"))
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()
