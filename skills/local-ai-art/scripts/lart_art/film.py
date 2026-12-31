"""The film loop (`film`): keeps a 3D film's rounds, limits and verdicts, so that work from one prompt goes on until
every shot passes or a limit is reached. references/film-loop.md is the guide.

Claude writes the shot file and the models and judges the pictures. This file makes sure that what was judged is what
gets used: each round is a snapshot, a verdict belongs to one exact shot (a hash of its settings, its model files and the
render scripts), and nothing counts as passed until every answer is a yes. "unsure" is not a yes.
Consistency is a gate: it is asked per model, no other answer can make up for it, and all shots share one set of models.
"""
import hashlib
import json
import os
import re
import shutil
import struct
import time
from pathlib import Path

from lart_art import shots

ANSWERS = ("yes", "no", "unsure")
STILL = {
    "plan": "Does the shot show at a glance what it is there to show?",
    "subject": "Is the subject whole, unblocked and facing the right way in all three frames?",
    "finished": "Do the models look finished, with no gaps, floating or crossing parts, or bare primitive shapes?",
    "light": "Can every important shape be read, with nothing lost in black or white?",
}
VIDEO = {
    "motion": "Does everything move as intended, with no pops, jumps, sliding or passing through each other?",
    "camera": "Does the camera move smoothly and keep the subject in the picture?",
    "effects": "Do effects start, stay and end where they should, with nothing nobody asked for?",
}
SAME = ("Is it the same model as in its reference row and in the other shots: shape, colours, markings, size next to the "
        "other models, and place?")
LIMITS = {"rounds": 10, "minutes": 90, "disk_gb": 5}
STUCK = 3                       # judged rounds in a row without a better one


class FilmError(Exception):
    """A problem the user or Claude can fix (exit 1)."""


# ---------------------------------------------------------------- the record on disk
def _write(path, data):
    part = Path(f"{path}.part")
    part.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(part, path)


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise FilmError(f"can't read {path}: {e.strerror or e}") from None
    except ValueError as e:
        raise FilmError(f"{path} is not valid JSON: {e}") from None


def new(folder, prompt, must, limits, commercial=False, samples=32):
    folder = Path(folder)
    if (folder / "film.json").exists():
        raise FilmError(f"{folder} already holds a film. Go on with `film status`, or use another folder")
    if not prompt.strip():
        raise FilmError("--prompt is empty")
    must = [m.strip() for m in must if m.strip()]
    if not must:
        raise FilmError("give at least one --must: something anyone could answer yes or no by watching the film")
    (folder / "models").mkdir(parents=True, exist_ok=True)
    _write(folder / "film.json", {"prompt": prompt.strip(), "must": must, "limits": {**LIMITS, **limits},
                                  "commercial": commercial, "samples": samples, "seconds": 0.0, "rounds": [], "best": None,
                                  "verdicts": {}, "person": []})


def load(folder):
    path = Path(folder) / "film.json"
    if not path.is_file():
        raise FilmError(f"no film in {folder}. Start one with `film new`")
    return _read(path)


def _save(folder, film):
    _write(Path(folder) / "film.json", film)


def _size(folder):
    return sum(p.stat().st_size for p in Path(folder).rglob("*") if p.is_file())


# ---------------------------------------------------------------- snapshots
def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _scripts():
    return "".join(_sha(p) for p in (shots.SCRIPT, shots.SCRIPT.with_name("shot_math.py")))


def _keep(folder, path):
    """Copy a model into the store under its own hash, once. Returns that copy."""
    store = folder / "store"
    store.mkdir(exist_ok=True)
    kept = store / f"{_sha(path)[:20]}{path.suffix.lower()}"
    if not kept.is_file():
        part = kept.with_name(kept.name + ".part")
        shutil.copyfile(path, part)
        os.replace(part, kept)
    return kept


def clip_seconds(path):
    """{animation name: its length in seconds} of a GLB or VRM file."""
    g = shots._glb_json(path)
    return {a.get("name"): max((max(g["accessors"][s["input"]].get("max") or [0]) for s in a.get("samplers") or []), default=0)
            for a in g.get("animations") or []}


def repeats(data):
    """A clip starts again when it is shorter than the shot. Right for a walk, wrong for a ship that was just blown up."""
    return [f"LOOK {s['name']}: {m['name']}'s animation {clip} lasts {long:.1f} s, so it starts again in this "
            f"{s['seconds']:g} s shot"
            for m in data["models"] for long_by in [clip_seconds(m["path"])] for s in data["shots"]
            if (clip := s["clips"].get(m["name"], m["clip"])) and (long := long_by[clip]) < s["seconds"] - 0.1]


COUNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
NUMBER = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}


def _content(path):
    """(the hash of a model at rest, {animation name: its hash}). A changed animation then reopens only the shots that play
    it, and a model built again from the same script is the same model: Blender writes smooth surfaces in another order
    each time. Everything in the file except the animations counts as the model."""
    import numpy as np
    raw = Path(path).read_bytes()
    g = shots._glb_json(path)
    start = 20 + struct.unpack("<I", raw[12:16])[0] + 8
    views, accessors, clips = g.pop("bufferViews", []), g.pop("accessors", []), g.pop("animations", [])
    g.pop("buffers", None)

    def view(i):
        at = start + views[i].get("byteOffset", 0)
        return raw[at:at + views[i]["byteLength"]]

    def numbers(i):
        a = accessors[i]
        n, kind = COUNT[a["type"]], NUMBER[a["componentType"]]
        if "bufferView" not in a:                         # all zeros, but for the few that "sparse" lists: a face's expressions
            x = np.zeros((a["count"], n), kind)
        elif "byteStride" in views[a["bufferView"]]:
            raise KeyError("not worth following: the whole file counts instead")
        else:
            x = np.frombuffer(view(a["bufferView"]), kind, a["count"] * n, a.get("byteOffset", 0)).reshape(-1, n)
        if "sparse" in a:
            few, x = a["sparse"], x.copy()
            at, by = few["indices"], few["values"]
            where = np.frombuffer(view(at["bufferView"]), NUMBER[at["componentType"]], few["count"], at.get("byteOffset", 0))
            x[where] = np.frombuffer(view(by["bufferView"]), kind, few["count"] * n, by.get("byteOffset", 0)).reshape(-1, n)
        return x

    def digest(x):
        return hashlib.sha256(x if isinstance(x, bytes) else json.dumps(x, sort_keys=True).encode()).hexdigest()

    def surface(p):
        """One hash for a primitive's triangles, whatever their order."""
        parts = {**p.pop("attributes"), **{f"{k} {i}": v for i, t in enumerate(p.pop("targets", [])) for k, v in t.items()}}
        order = numbers(p.pop("indices"))[:, 0] if "indices" in p else slice(None)
        corners = []
        for name in sorted(parts):
            x = numbers(parts[name])[order]
            if name == "NORMAL":
                x = np.round(x, 2) + 0.0                  # its last digits differ each time; + 0.0 turns -0 into 0
            corners.append(np.ascontiguousarray(x).view(np.uint8).reshape(len(x), -1))
        rows = np.ascontiguousarray(np.hstack(corners))
        if p.get("mode", 4) == 4:
            rows = sorted(map(bytes, rows.reshape(len(rows) // 3, -1)))
        kinds = [[name, accessors[parts[name]]["componentType"], accessors[parts[name]].get("normalized", False)] for name in sorted(parts)]
        return [kinds, digest(b"".join(map(bytes, rows)))]

    try:
        for mesh in g.get("meshes", []):
            for p in mesh["primitives"]:
                p["surface"] = surface(p)
        for s in g.get("skins", []):
            if "inverseBindMatrices" in s:
                s["inverseBindMatrices"] = digest(numbers(s["inverseBindMatrices"]).tobytes())
        for i in g.get("images", []):
            if "bufferView" in i:
                i["picture"] = digest(view(i.pop("bufferView")))
        if re.search('"(bufferView|attributes|sparse)":', json.dumps(g)):
            raise KeyError("an extension points into the data")
        moves = {}
        for c in clips:
            keys = [[s.get("interpolation"), digest(numbers(s["input"]).tobytes()), digest(numbers(s["output"]).tobytes())]
                    for s in c["samplers"]]
            moves[c.get("name")] = digest([c["channels"], keys])
        return digest(g), moves
    except (KeyError, IndexError, TypeError, ValueError):
        whole = _sha(path)
        return whole, {c.get("name"): whole for c in clips}


def snapshot(folder, commercial, samples):
    """(the shot file with every model pointing into the store, {shot name: its hash}, {model name: its hash})."""
    folder = Path(folder)
    source = folder / "shots.json"
    if not source.is_file():
        raise FilmError(f"write the shot file first: {source} (references/cinematic.md has the format)")
    film, raw = shots.load(source), _read(source)
    for m in film["models"]:
        if m["path"].suffix.lower() not in (".glb", ".vrm"):
            raise FilmError(f"{m['path'].name}: a film takes .glb and .vrm models. The others can load more files from "
                            "beside them, which could change unseen")
        clips = clip_seconds(m["path"])
        for s in film["shots"]:                           # known now, not after an hour of rendering
            clip = s["clips"].get(m["name"], m["clip"])
            if clip and clip not in clips:
                raise FilmError(f"shot {s['name']}: {m['name']} has no animation called '{clip}' (it has: "
                                f"{', '.join(sorted(map(str, clips))[:20]) or 'none'})")
    by_file, bodies, casts = {}, {}, {}
    for m in film["models"]:
        by_file[m["path"]] = _keep(folder, m["path"])
        bodies[m["name"]] = _content(m["path"])
        casts[m["name"]] = bodies[m["name"]][0][:20]
    for m in raw.get("models", []):
        path = (folder / m["file"]).resolve()
        m.setdefault("name", path.stem)
        m["file"] = f"../../store/{by_file[path].name}"
    blend = _keep(folder, film["blend"]) if film["blend"] else None
    if blend:
        raw["blend"] = f"../../store/{blend.name}"
    raw["commercial"] = film["commercial"] or commercial
    shared = {"size": film["size"], "fps": film["fps"], "samples": samples, "scripts": _scripts(),
              "blend": blend.stem if blend else None,
              "models": [{**{k: v for k, v in m.items() if k not in ("path", "clip")}, "file": bodies[m["name"]][0]}
                         for m in film["models"]]}
    keys = {}
    for s in film["shots"]:
        moves = {m["name"]: bodies[m["name"]][1].get(s["clips"].get(m["name"], m["clip"])) for m in film["models"]}
        text = json.dumps({**shared, "moves": moves, "shot": {k: v for k, v in s.items() if k not in ("name", "clips")}}, sort_keys=True)
        keys[s["name"]] = hashlib.sha256(text.encode()).hexdigest()[:16]
    return raw, keys, casts


# ---------------------------------------------------------------- what can be measured
def measure_stills(pngs, facts, subject):
    """(failures, things to look at) of the three stills of one shot."""
    import numpy as np
    from PIL import Image
    bad, look = [], []
    subjects = subject if isinstance(subject, list) else [subject]
    for p, when in zip(pngs, ("start", "middle", "end") if len(pngs) == 3 else ("start", "end")):
        with Image.open(p) as im:
            a = np.asarray(im.convert("L").resize((320, 180)), np.float32) / 255
        if np.percentile(a, 99.5) < 0.25:
            bad.append(f"{when}: too dark, almost nothing is brighter than a quarter of white")
        if (a > 0.98).mean() > 0.35:
            bad.append(f"{when}: burnt out, over a third of the picture is white")
    for name, views in (facts.get("in_view") or {}).items():
        shown = [v["share"] for v in views]
        if name in subjects and min(shown) < 0.05:
            bad.append(f"the camera's subject, {name}, is out of the picture in {sum(s < 0.05 for s in shown)} of {len(shown)} frames")
        elif max(shown) == 0:
            look.append(f"{name} is never in the picture")
        elif name in subjects and max(v["height"] for v in views) < 0.05 and max(v["width"] for v in views) < 0.05:
            look.append(f"{name} is tiny: under a twentieth of the picture")
    return bad, look


def measure_video(path, strip):
    """(failures, things to look at) of a finished shot, and a strip of 12 frames plus the frames round each jump."""
    import av
    import numpy as np
    from PIL import Image
    small, thumbs = [], []
    with av.open(str(path)) as c:
        for f in c.decode(video=0):
            im = f.to_image()
            small.append(np.asarray(im.convert("L").resize((160, 90)), np.float32))
            thumbs.append(im.resize((320, max(1, round(320 * im.height / im.width)))))
    steps = np.array([np.abs(b - a).mean() for a, b in zip(small, small[1:])] or [0.0])
    bad, look = [], []
    if steps.max() < 0.05:
        bad.append("nothing moves")
    dark = sum(np.percentile(a, 99.5) < 20 for a in small)
    if dark > len(small) / 4:
        bad.append(f"{dark} of {len(small)} frames are black")
    jumps = [i + 1 for i, s in enumerate(steps) if s > max(6 * np.median(steps), 3)]
    if jumps:
        look.append(f"sudden change at frame {', '.join(map(str, jumps[:8]))} of {len(small)}: intended (a flash, a hit) or a pop?")
    last = len(small) - 1
    want = sorted({round(i * last / 11) for i in range(12)})
    near = sorted({j for i in jumps[:3] for j in (i - 1, i)})
    rows = [want[i:i + 4] for i in range(0, len(want), 4)] + ([near] if near else [])
    w, h = thumbs[0].size
    out = Image.new("RGB", (w * max(map(len, rows)), h * len(rows)), (18, 18, 22))
    for y, row in enumerate(rows):
        for x, i in enumerate(row):
            out.paste(thumbs[i], (x * w, y * h))
    out.save(strip, format="JPEG", quality=88)
    return bad, look


# ---------------------------------------------------------------- a round
def _stills(folder, key):
    return [p for w in ("start", "middle", "end") if (p := Path(folder) / "renders" / key / f"{w}.png").is_file()]


def _render(folder, record, data, name, key, video, cfg, say):
    """Render one shot into renders/<key>, and put what was measured beside it."""
    out = folder / "renders" / key
    left = record["limits"]["minutes"] - record["seconds"] / 60
    if left <= 0:
        raise FilmError(f"STOP: the {record['limits']['minutes']:g} minutes of rendering are used up")
    facts, began, tmp = {}, time.monotonic(), out / "work"
    try:
        shots.render(data, tmp, cfg, still=not video, only=[name], minutes=left, samples=record["samples"], say=say, facts=facts)
    finally:
        record["seconds"] += time.monotonic() - began
        _save(folder, record)
    if video:
        os.replace(tmp / f"{name}.mp4", out / "shot.mp4")
        bad, look = measure_video(out / "shot.mp4", out / "strip.jpg")
    else:
        pngs = [p for w in ("start", "middle", "end") if (p := tmp / f"{name}_{w}.png").is_file()]
        shot = next(s for s in data["shots"] if s["name"] == name)
        bad, look = measure_stills(pngs, facts[name], shot["camera"]["subject"])
        for p in pngs:
            os.replace(p, out / f"{p.stem.rsplit('_', 1)[1]}.png")
    shutil.rmtree(tmp, ignore_errors=True)
    _write(out / ("video.json" if video else "still.json"),
           {"bad": bad, "look": look, "blender": facts[name].get("blender"),
            **({} if video else {"in_view": facts[name].get("in_view", {})})})


def _reference(folder, record, data, model, cast, cfg, say):
    """Three plain views of one model, the same for the whole film: what every shot of it is held against."""
    key = f"cast-{hashlib.sha256(json.dumps([cast, model['pose'], _scripts()]).encode()).hexdigest()[:16]}"
    if len(_stills(folder, key)) < 3:
        cam = {**shots._camera({"subject": model["name"], "frame": "fit", "move": "orbit-right", "amount": 3, "angle": 30,
                                "tilt": 12, "fstop": 0}, "camera", [model["name"]]), "seconds": 1}
        one = {**data, "size": [640, 360], "fps": 24, "blend": None,
               "models": [{**model, "at": [0, 0, 0], "turn": 0, "clip": None, "set": False}],
               "shots": [{"name": "ref", "seconds": 1, "frames": 24, "clips": {}, "camera": cam,
                          "look": shots._look({"preset": "day", "haze": 0, "glow": 0}, "look"), "air": {}}]}
        _render(folder, record, one, "ref", key, False, cfg, say)
    if any("out of the picture" in b for b in _read(folder / "renders" / key / "still.json")["bad"]):
        raise FilmError(f"{model['name']} can't be seen even on its own. Its file is empty, or it is saved at a scale of 0")
    return _stills(folder, key)


def problems(record, number, folder):
    """{shot name: [why it is not finished]} for one round, plus "film" for the whole. Empty when the bar is met."""
    rnd, found = record["rounds"][number - 1], {}
    folder = Path(folder)
    said_bad = {p["key"]: p["said"] for p in record["person"] if p["verdict"] == "bad"}
    versions = set()
    for name, key in rnd["shots"].items():
        why = []
        if key in said_bad:
            why.append(f"the user said no: {said_bad[key]}")
        for kind, questions in (("still", STILL), ("video", VIDEO)):
            path = folder / "renders" / key / f"{kind}.json"
            if not path.is_file():
                why.append("no video yet" if kind == "video" else "not rendered")
                break
            facts = _read(path)
            versions.add(facts["blender"])
            why += [f"measured: {b}" for b in facts["bad"]]
            v = record["verdicts"].get(key, {}).get(kind)
            if not v:
                why.append(f"{kind} not judged")
                break
            why += [f"CONSISTENCY {m}: {a}. {v['fix']}" for m, a in v["same"].items() if a != "yes"]
            why += [f"{q}: {a}. {v['fix']}" for q, a in v["answers"].items() if a != "yes"]
        if why:
            found[name] = why
    whole = []
    if len(versions) > 1:
        whole.append(f"CONSISTENCY: rendered by different Blender versions ({', '.join(sorted(map(str, versions)))}). "
                     "Delete the renders folder and render again")
    must = rnd.get("must") or {}
    whole += [f"must have, \"{m}\": {must.get(m, 'not judged')}" for m in record["must"] if must.get(m) != "yes"]
    if whole:
        found["film"] = whole
    return found


def _drift(record, number):
    """How many consistency answers of a round are not a yes."""
    return sum(a != "yes" for key in record["rounds"][number - 1]["shots"].values()
               for v in record["verdicts"].get(key, {}).values() for a in v["same"].values())


def stopped(record, folder):
    """Why the loop must stop now, or None."""
    lim, rounds = record["limits"], record["rounds"]
    if len(rounds) >= lim["rounds"]:
        return f"all {lim['rounds']} rounds are used"
    if record["seconds"] / 60 >= lim["minutes"]:
        return f"the {lim['minutes']:g} minutes of rendering are used up"
    if _size(folder) > lim["disk_gb"] * 1e9:
        return f"the film's folder is over {lim['disk_gb']:g} GB"
    judged = [r for r in rounds if "better" in r]
    if len(judged) > STUCK and not any(r["better"] for r in judged[-STUCK:]):
        return f"the last {STUCK} rounds were no better than round {record['best']}"
    return None


def round_(folder, cfg, video=False, note="", say=print):
    """Snapshot the film, render what is new, measure it, and write the sheet and the questions. Returns the files."""
    folder = Path(folder)
    record = load(folder)
    if record["rounds"] and not record["rounds"][-1].get("judged"):
        raise FilmError(f"round {len(record['rounds'])} is not judged yet: fill in {_verdict_path(folder, record)}, "
                        "then run `film judge`")
    why = stopped(record, folder)
    if why:
        raise FilmError(f"STOP: {why}. Run `film finish` and tell the user what is not met")
    raw, keys, casts = snapshot(folder, record["commercial"], record["samples"])
    kind = "video" if video else "still"
    ready = {n: k for n, k in keys.items() if not video or _passed(record, folder, k, "still")}
    if video and not ready:
        raise FilmError("no shot has passed its stills yet, and a video costs far more. Do a round of stills first")
    todo = {n: k for n, k in ready.items() if kind not in record["verdicts"].get(k, {})}
    if not todo:
        raise FilmError(f"nothing new to judge: every {'ready ' if video else ''}shot already has a verdict on its {kind}. "
                        "Change the shots that failed, " + ("or run `film status`" if video else "or go on with --video"))
    number = len(record["rounds"]) + 1
    home = folder / "rounds" / f"{number:02d}"
    home.mkdir(parents=True, exist_ok=True)
    _write(home / "shots.json", raw)
    data = shots.load(home / "shots.json")
    heard = set()

    def once(line):                                       # each shot is its own run: say the licence lines once
        if line not in heard:
            heard.add(line)
            say(line)

    refs = {}                                             # models from one file share a row
    for m in data["models"]:
        if not m["set"]:
            refs.setdefault((casts[m["name"]], m["pose"]), []).append(m)
    refs = [(f"REFERENCE {', '.join(m['name'] for m in same)}", _reference(folder, record, data, same[0], cast, cfg, once))
            for (cast, _), same in refs.items()]
    for name, key in todo.items():
        if not (folder / "renders" / key / f"{kind}.json").is_file():
            _render(folder, record, data, name, key, video, cfg, once)
    rows, files = list(refs), []
    old = record["rounds"][record["best"] - 1]["shots"] if record["best"] else {}
    for name, key in keys.items():
        if name in old and old[name] != key and _stills(folder, old[name]):
            rows.append((f"BEST SO FAR, round {record['best']}: {name}", _stills(folder, old[name])))
        if _stills(folder, key):
            rows.append((f"{'NEW' if name in todo else 'unchanged'}: {name}", _stills(folder, key)))
    shots.sheet(rows, home / "sheet.jpg")
    files.append(home / "sheet.jpg")
    asked = {}
    for name, key in todo.items():
        facts = _read(folder / "renders" / key / f"{kind}.json")
        for b in facts["bad"]:
            say(f"FAIL {name}: {b}")
        for b in facts["look"]:
            say(f"LOOK {name}: {b}")
        seen = _read(folder / "renders" / key / "still.json")["in_view"]
        asked[name] = {"same": {m: None for m, v in seen.items() if max(x["share"] for x in v) > 0.02},
                       "answers": {q: None for q in (VIDEO if video else STILL)}, "see": "", "fix": ""}
        if video:
            files += [folder / "renders" / key / "strip.jpg", folder / "renders" / key / "shot.mp4"]
    for line in light_changes(data) + repeats(data):
        say(line)
    better = None if record["best"] and old != keys else True
    _write(home / "verdict.json", {"round": number, "judge": "", "questions": {"same": SAME, **(VIDEO if video else STILL)},
                                   "shots": asked, "must": {m: None for m in record["must"]}, "better": better})
    record["rounds"].append({"shots": keys, "kind": kind, "asked": list(todo), "note": note})
    _save(folder, record)
    return [*files, home / "verdict.json"]


def light_changes(data):
    """The same model under another light looks like another model: name the shots whose colours of light differ."""
    colours = ("key", "shadow", "rim", "haze_colour", "exposure")
    first = data["shots"][0]
    return [f"LOOK {s['name']}: its light has other colours than {first['name']} ({', '.join(c)}). Do the models still match?"
            for s in data["shots"][1:] if (c := [k for k in colours if s["look"][k] != first["look"][k]])]


def _passed(record, folder, key, kind):
    v = record["verdicts"].get(key, {}).get(kind)
    path = Path(folder) / "renders" / key / f"{kind}.json"
    return bool(v) and path.is_file() and not _read(path)["bad"] and all(
        a == "yes" for a in (*v["same"].values(), *v["answers"].values()))


# ---------------------------------------------------------------- verdicts
def _verdict_path(folder, record):
    return Path(folder) / "rounds" / f"{len(record['rounds']):02d}" / "verdict.json"


def judge(folder, path=None, say=print):
    """Check and record the filled-in verdict of the last round."""
    folder = Path(folder)
    record = load(folder)
    if not record["rounds"] or record["rounds"][-1].get("judged"):
        raise FilmError("there is no round waiting for a verdict. Run `film round` first")
    number, rnd = len(record["rounds"]), record["rounds"][-1]
    given = _read(path or _verdict_path(folder, record))
    if not isinstance(given, dict) or given.get("round") != number:
        raise FilmError(f"the verdict must be for round {number}")
    if not isinstance(given.get("judge"), str) or not given["judge"].strip():
        raise FilmError('"judge" must say who looked, for example "fresh agent" or "the session that made it"')
    template = STILL if rnd["kind"] == "still" else VIDEO
    done = {}
    for name in rnd["asked"]:
        v, key = (given.get("shots") or {}).get(name), rnd["shots"][name]
        if not isinstance(v, dict):
            raise FilmError(f"no verdict for shot {name}")
        seen = _read(folder / "renders" / key / "still.json")["in_view"]
        for part, wanted in (("same", {m for m, x in seen.items() if max(y["share"] for y in x) > 0.02}), ("answers", set(template))):
            got = v.get(part)
            if not isinstance(got, dict) or set(got) != wanted or any(a not in ANSWERS for a in got.values()):
                raise FilmError(f"{name}: \"{part}\" must answer {', '.join(sorted(wanted)) or 'nothing'} with yes, no or unsure")
        if not isinstance(v.get("see"), str) or len(v["see"].split()) < 4:
            raise FilmError(f"{name}: \"see\" must say what is in the picture, in at least a few words")
        failed = any(a != "yes" for a in (*v["same"].values(), *v["answers"].values()))
        if failed and not str(v.get("fix") or "").strip():
            raise FilmError(f"{name}: something is not a yes, so \"fix\" must say what to change")
        done[key] = {"same": v["same"], "answers": v["answers"], "see": v["see"], "fix": v.get("fix") or "", "round": number,
                     "judge": given["judge"].strip()}
    must = given.get("must")
    if not isinstance(must, dict) or set(must) != set(record["must"]) or any(a not in ANSWERS for a in must.values()):
        raise FilmError("\"must\" must answer every must-have with yes, no or unsure")
    better = given.get("better")
    if not isinstance(better, bool):
        raise FilmError(f"\"better\" must be true or false: compared with round {record['best']}, which would you show the user?")
    for key, v in done.items():
        record["verdicts"].setdefault(key, {})[rnd["kind"]] = v
    rnd.update(judged=True, must=must)
    best = record["best"]
    if best is None:
        better = True
    elif record["rounds"][best - 1]["shots"] == rnd["shots"]:
        better = True                                     # the same film, one step further
    elif better and _drift(record, number) > _drift(record, best):
        say(f"NOT BETTER: round {number} is less consistent than round {best}, so round {best} stays the best")
        better = False
    rnd["better"] = better
    if better:
        record["best"] = number
    _save(folder, record)


def person(folder, shot, verdict, said):
    """What the user themself said about a shot, or "all". A "bad" fails that shot until it changes."""
    record = load(folder)
    if not record["rounds"]:
        raise FilmError("there is nothing to have an opinion on yet")
    if not said.strip():
        raise FilmError("--said needs the user's own words")
    keys = record["rounds"][-1]["shots"]
    if shot != "all" and shot not in keys:
        raise FilmError(f"no shot called {shot} (there are: {', '.join(keys)})")
    for key in keys.values() if shot == "all" else [keys[shot]]:
        record["person"] = [p for p in record["person"] if p["key"] != key]
        record["person"].append({"key": key, "verdict": verdict, "said": said.strip()})
    _save(folder, record)


def agreement(record, folder):
    """(shots where the user and the judge agreed, shots both have an opinion on)."""
    pairs = [(p["verdict"] == "good", all(_passed(record, folder, p["key"], k) for k in record["verdicts"][p["key"]]))
             for p in record["person"] if p["key"] in record["verdicts"]]
    return sum(a == b for a, b in pairs), len(pairs)


def status(folder):
    """Lines that say where the film stands and what comes next."""
    record = load(folder)
    lim, n = record["limits"], len(record["rounds"])
    lines = [f"prompt: {record['prompt']}", *(f"must have: {m}" for m in record["must"]),
             f"used: {n} of {lim['rounds']} rounds, {record['seconds'] / 60:.1f} of {lim['minutes']:g} minutes, "
             f"{_size(folder) / 1e9:.2f} of {lim['disk_gb']:g} GB"]
    same, both = agreement(record, folder)
    if both:
        lines.append(f"the user agreed with the judge on {same} of {both} shots")
    if not n:
        return [*lines, "NEXT: make the models, write shots.json, then `film round`"]
    if not record["rounds"][-1].get("judged"):
        return [*lines, f"NEXT: look at the sheet of round {n}, fill in {_verdict_path(folder, record)}, then `film judge`"]
    left = problems(record, n, folder)
    lines += [f"round {n}, {name}: {w}" for name, why in left.items() for w in why]
    if record["best"] != n:
        lines.append(f"round {record['best']} is still the best. Its files: rounds/{record['best']:02d}/shots.json")
    if not left:
        return [*lines, "NEXT: every shot passed. Run `film finish`"]
    why = stopped(record, folder)
    if why:
        return [*lines, f"STOP: {why}. Run `film finish`, and tell the user what is not met"]
    waiting = [k for k, w in left.items() if k != "film" and w == ["no video yet"]]
    if waiting and all(k in waiting for k in left if k != "film"):
        return [*lines, "NEXT: every still passed. Run `film round --video`"]
    ready = [s for s, k in record["rounds"][-1]["shots"].items() if _passed(record, folder, k, "video")]
    if set(ready) == set(record["rounds"][-1]["shots"]):
        return [*lines, "NEXT: each shot passed, but the film as a whole did not. Change what the must-haves need, then `film round`"]
    return [*lines, "NEXT: change only what failed, then `film round`"]


# ---------------------------------------------------------------- the end
def join(videos, out, comment=None):
    """Put MP4s made with the same settings one after another without encoding them again."""
    import av
    part = Path(f"{out}.part")
    with av.open(str(part), "w", format="mp4", options={"movflags": "+faststart"}) as c:
        if comment:
            c.metadata["comment"] = comment
        stream, offset = None, 0
        for v in videos:
            with av.open(str(v)) as src:
                s = src.streams.video[0]
                if stream is None:
                    stream = c.add_stream_from_template(s)
                    stream.time_base = s.time_base
                length = s.duration
                for pkt in src.demux(s):
                    if pkt.dts is None:
                        continue
                    pkt.pts, pkt.dts = pkt.pts + offset, pkt.dts + offset
                    pkt.stream = stream
                    c.mux(pkt)
                offset += length
    os.replace(part, out)


def finish(folder, cfg, say=print):
    """Join the last round when it met the bar, else the best round as an unfinished draft. Returns (files, problems)."""
    folder = Path(folder)
    record = load(folder)
    if record["best"] is None:
        raise FilmError("no round has been judged yet")
    last = len(record["rounds"])
    number = last if record["rounds"][-1].get("judged") and not problems(record, last, folder) else record["best"]
    left = problems(record, number, folder)
    keys = record["rounds"][number - 1]["shots"]
    data = shots.load(folder / "rounds" / f"{number:02d}" / "shots.json")
    for name, key in keys.items():                        # a draft may lack videos: make them if there is time left
        if not (folder / "renders" / key / "shot.mp4").is_file():
            say(f"rendering {name} for the draft")
            _render(folder, record, data, name, key, True, cfg, say)
    out = folder / ("draft" if left else "final")
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(exist_ok=True)
    for name, key in keys.items():
        shutil.copyfile(folder / "renders" / key / "shot.mp4", out / f"{name}.mp4")
    film = out / ("draft.mp4" if left else "film.mp4")
    join([out / f"{n}.mp4" for n in keys], film)
    _write(out / "scenes.json", {"size": "x".join(map(str, data["size"])), "fps": data["fps"], "fade": 0,
                                 "commercial": data["commercial"], "scenes": [{"media": f"{n}.mp4"} for n in keys]})
    return [film, out / "scenes.json"], left
