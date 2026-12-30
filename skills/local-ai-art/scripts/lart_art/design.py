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


def sheet(folder, picture, out, side=1000):
    """One JPEG with every master side by side and `picture` on the right, each whole and then its upper middle enlarged
    (faces and trim are too small to judge in a whole figure), above the parts to answer for."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    d = load(folder)
    font = ImageFont.load_default(22)

    def pair(path):
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        part = max(1, round(max(w, h) * 0.6))  # of the long side, so every shape gets bigger
        cw, ch = min(w, part), min(h, part)
        top = im.crop(((w - cw) // 2, 0, (w + cw) // 2, ch))
        return [ImageOps.contain(x, (side, side), Image.LANCZOS) for x in (im, top)]
    many = len(d["masters"]) > 1
    cols = [(f"APPROVED {n}" if many else "APPROVED", pair(os.path.join(folder, m["file"])))
            for n, m in enumerate(d["masters"], 1)] + [("NEW", pair(picture))]
    gap, head = 12, 34
    wide = [max(i.width for i in pics) for _, pics in cols]
    tall = max(sum(i.height + gap for i in pics) for _, pics in cols)
    width = sum(wide) + gap * (len(cols) + 1)
    lines, line = [], ""
    for k, v in d["parts"].items():  # wrapped to the page: a cut-off description can't be judged
        for word in f"{k}: {v}".split():
            if line and font.getlength(f"{line} {word}") > width - 2 * gap:
                lines.append(line)
                line = "   "
            line = f"{line} {word}" if line else word
        lines.append(line)
        line = ""
    page = Image.new("RGB", (width, head + tall + 30 * len(lines) + gap), "white")
    draw = ImageDraw.Draw(page)
    x = gap
    for (title, pics), w in zip(cols, wide):
        draw.text((x, 5), title, fill="black", font=font)
        y = head
        for i in pics:
            page.paste(i, (x, y))
            y += i.height + gap
        x += w + gap
    for n, line in enumerate(lines):
        draw.text((gap, head + tall + 30 * n), line, fill="black", font=font)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    page.save(out, quality=92)
    return out
