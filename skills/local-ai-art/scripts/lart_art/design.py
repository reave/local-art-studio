"""The design check: does a new picture still show the same character, costume, ship or set as the approved one?

A design is a folder with design.json (its parts in words, such as hair: "short, silver") and copies of the approved
master pictures. No similarity score is used to pass a picture: on a real knight set DINOv3 gave 0.92 to a blonde,
yellow-eyed version of a silver-haired, blue-eyed character. Instead each picture is compared with the master part by
part by whoever looks at it, the answers are recorded against the picture's exact bytes, and `check` passes it only
when every part has been judged and none has drifted. A picture nobody judged is "needs-eyes", which is not a pass.
"""
import datetime
import hashlib
import json
import os
import re
import shutil

FILE = "design.json"
VERDICTS = "verdicts.json"
RESULTS = ("same", "drift", "hidden", "unsure")  # hidden: not in the frame; unsure: the master can't settle it
MATCH, DRIFT, NEEDS_EYES = "match", "drift", "needs-eyes"


class DesignError(ValueError):
    pass


def _sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError as e:
        raise DesignError(f"can't read {path}: {e.strerror or e}") from None


def _read(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise DesignError(f"can't read {path}: {e}") from None
    if not isinstance(data, dict):
        raise DesignError(f"{path} is not a JSON object")
    return data


def _write(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def new(folder, masters, parts, said):
    """Lock a design. `masters` are the approved pictures, `parts` {name: words}, `said` the user's own words of approval."""
    path = os.path.join(folder, FILE)
    if os.path.exists(path):
        raise DesignError(f"{path} already exists: a changed design is a new folder, so old results keep their meaning")
    if not masters:
        raise DesignError("give at least one approved picture (--master)")
    if not parts or any(not re.fullmatch(r"[\w-]+", k) or not str(v).strip() for k, v in parts.items()):
        raise DesignError('give the parts that must not change, each in words: --part hair="short, silver"')
    if not str(said or "").strip():
        raise DesignError("give the user's own words approving this design (--said)")
    for m in masters:
        _sha(m)  # every file must be readable before anything is written
    os.makedirs(folder, exist_ok=True)
    kept = []
    for n, m in enumerate(masters, 1):
        name = f"master-{n}{os.path.splitext(m)[1].lower()}"
        shutil.copyfile(m, os.path.join(folder, name))
        kept.append({"file": name, "sha256": _sha(os.path.join(folder, name))})
    data = {"masters": kept, "parts": {k: str(v).strip() for k, v in parts.items()}, "said": said.strip(),
            "created": datetime.datetime.now().isoformat(timespec="seconds")}
    _write(path, data)
    return data


def load(folder):
    """The design in `folder`; raises when a master is missing or was changed after it was approved."""
    d = _read(os.path.join(folder, FILE))
    if not (isinstance(d.get("masters"), list) and d["masters"] and isinstance(d.get("parts"), dict) and d["parts"]):
        raise DesignError(f"{os.path.join(folder, FILE)} has no masters or no parts")
    for m in d["masters"]:
        if _sha(os.path.join(folder, m["file"])) != m["sha256"]:
            raise DesignError(f"{m['file']} in {folder} is not the picture that was approved")
    return d


def _revision(d):
    """Changes with the masters or the parts, so an old answer never counts for a changed design."""
    return hashlib.sha256(json.dumps([d["masters"], d["parts"]], sort_keys=True).encode()).hexdigest()[:16]


def _verdicts(folder):
    p = os.path.join(folder, VERDICTS)
    return _read(p) if os.path.exists(p) else {}


def judge(folder, picture, parts):
    """Record what was seen: `parts` {name: (result, reason)}, result one of RESULTS. Every part needs an answer, and
    all but "same" need a reason. An unsure part leaves the picture at needs-eyes, for the user to settle."""
    d = load(folder)
    missing, unknown = [p for p in d["parts"] if p not in parts], [p for p in parts if p not in d["parts"]]
    if missing or unknown:
        raise DesignError("; ".join(([f"no answer for: {', '.join(missing)}"] if missing else [])
                                    + ([f"not a part of this design: {', '.join(unknown)}"] if unknown else [])))
    for p, (result, reason) in parts.items():
        if result not in RESULTS:
            raise DesignError(f"{p}: '{result}' is not one of {', '.join(RESULTS)}")
        if result != "same" and not str(reason or "").strip():
            raise DesignError(f"{p}: say why it is {result}, as {p}={result}:REASON")
    if all(r == "hidden" for r, _ in parts.values()):
        raise DesignError("every part is hidden, so this picture can't be judged")
    all_ = _verdicts(folder)
    all_[_sha(picture)] = {"design": _revision(d), "file": os.path.basename(picture),
                           "judged": datetime.datetime.now().isoformat(timespec="seconds"),
                           "parts": {p: {"result": r, "reason": str(why or "").strip()} for p, (r, why) in parts.items()}}
    _write(os.path.join(folder, VERDICTS), all_)


def check(folder, pictures):
    """{"ok", "drift", "needs_eyes", "pictures": [{"file", "sha256", "result", "parts"}]}. ok only when every picture
    is a match. `drift` and `needs_eyes` list the files of each kind."""
    d = load(folder)
    if not pictures:
        raise DesignError("no pictures to check")
    rev, seen, out = _revision(d), _verdicts(folder), []
    for p in pictures:
        sha = _sha(p)
        v = seen.get(sha)
        parts = v["parts"] if v and v.get("design") == rev else {
            k: {"result": NEEDS_EYES, "reason": "not judged yet"} for k in d["parts"]}
        got = {x["result"] for x in parts.values()}
        result = DRIFT if "drift" in got else NEEDS_EYES if got & {NEEDS_EYES, "unsure"} else MATCH
        out.append({"file": str(p), "sha256": sha, "result": result, "parts": parts})
    return {"ok": all(x["result"] == MATCH for x in out), "drift": [x["file"] for x in out if x["result"] == DRIFT],
            "needs_eyes": [x["file"] for x in out if x["result"] == NEEDS_EYES], "pictures": out}


def _subject(im):
    """The box around the subject on a plain background, or None when the background isn't plain."""
    import itertools
    from PIL import Image, ImageChops, ImageFilter
    w, h = im.size
    n = max(1, min(w, h) // 40)
    spots = [im.crop(b).resize((1, 1), Image.BOX).getpixel((0, 0))
             for b in ((0, 0, n, n), (w - n, 0, w, n), (0, h - n, n, h), (w - n, h - n, w, h))]
    def spread(three):
        return max(max(c) - min(c) for c in zip(*three))
    spots = min(itertools.combinations(spots, 3), key=spread)  # one corner may lie in a shadow
    if spread(spots) > 30:
        return None
    plain = tuple(sum(c) // 3 for c in zip(*spots))
    r, g, b = ImageChops.difference(im, Image.new("RGB", im.size, plain)).split()
    far = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > 24 else 0)
    box = far.filter(ImageFilter.MedianFilter(3)).getbbox()
    if box is None:
        return None
    pad = max(w, h) // 50
    return max(0, box[0] - pad), max(0, box[1] - pad), min(w, box[2] + pad), min(h, box[3] + pad)


def sheet(folder, picture, out, side=1000, boxes=None):
    """Three JPEGs with every master side by side and `picture` on the right: whole (`out`, with the parts to answer
    for), then the upper and the lower part of the subject enlarged (OUT-upper, OUT-lower), because faces, boots and
    trim are too small to judge in a whole figure. Separate files, so a viewer doesn't shrink them.
    `boxes` says where to look: {"new" or a master's number: (x, y, width, height)}, for a figure in a painted scene or
    for one detail such as the face. Returns the paths, and in which pictures it found no figure (no box, no plain background): their
    close-ups cover the middle of the whole picture."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    d = load(folder)
    font = ImageFont.load_default(22)
    boxes, missed = dict(boxes or {}), []
    names = [str(n) for n in range(1, len(d["masters"]) + 1)] + ["new"]
    unknown = sorted(set(boxes) - set(names))
    if unknown:
        raise DesignError(f"no picture called {', '.join(unknown)}: use {', '.join(names)}")

    def views(name, path):
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
        if name in boxes:
            x, y, w, h = boxes[name]
            x0, y0, x1, y1 = max(0, x), max(0, y), min(im.width, x + w), min(im.height, y + h)
            if x1 <= x0 or y1 <= y0:
                raise DesignError(f"the box for {name} lies outside the picture ({im.width}x{im.height})")
        else:
            found = _subject(im)
            if found is None:
                missed.append(name)
            x0, y0, x1, y1 = found or (0, 0, im.width, im.height)
        cw, ch = x1 - x0, y1 - y0
        part = max(1, round(max(cw, ch) * 0.6))  # of the long side, so every shape gets bigger
        if name not in boxes:
            cw, ch = min(cw, part), min(ch, part)
        elif ch > 1.25 * cw:  # a box is never cut at the sides, and only a tall one is split in two
            ch = part
        cx = x0 + (x1 - x0 - cw) // 2
        crops = [im, im.crop((cx, y0, cx + cw, y0 + ch)), im.crop((cx, y1 - ch, cx + cw, y1))]
        return [ImageOps.contain(c, (side, side), Image.LANCZOS) for c in crops]
    many = len(d["masters"]) > 1
    cols = [(f"APPROVED {n}" if many else "APPROVED", views(str(n), os.path.join(folder, m["file"])))
            for n, m in enumerate(d["masters"], 1)] + [("NEW", views("new", picture))]
    gap, head = 12, 34
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    stem, ext = os.path.splitext(out)
    paths = [out, f"{stem}-upper{ext}", f"{stem}-lower{ext}"]
    for k, path in enumerate(paths):
        pics = [(title, v[k]) for title, v in cols]
        width = sum(i.width for _, i in pics) + gap * (len(pics) + 1)
        tall = max(i.height for _, i in pics) + gap
        lines = _wrapped(d["parts"], font, width - 2 * gap) if k == 0 else []
        page = Image.new("RGB", (width, head + tall + 30 * len(lines) + gap), "white")
        draw = ImageDraw.Draw(page)
        x = gap
        for title, i in pics:
            draw.text((x, 5), title, fill="black", font=font)
            page.paste(i, (x, head))
            x += i.width + gap
        for n, line in enumerate(lines):
            draw.text((gap, head + tall + 30 * n), line, fill="black", font=font)
        page.save(path, quality=92)
    return paths, missed


def _wrapped(parts, font, width):
    """Each part and its words, in lines that fit: a cut-off description can't be judged."""
    lines = []
    for k, v in parts.items():
        line = ""
        for word in f"{k}: {v}".split():
            if line and font.getlength(f"{line} {word}") > width:
                lines.append(line)
                line = "   "
            line = f"{line} {word}" if line else word
        lines.append(line)
    return lines
