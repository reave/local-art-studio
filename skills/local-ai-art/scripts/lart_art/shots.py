"""Anime-lit shots with camera moves from 3D models (`render-shots`): checks a shot file, runs Blender once per shot
(scripts/blender/render_shots.py) and writes one MP4 per shot plus a scenes.json that motion-video turns into one video.
references/cinematic.md has the format. Needs Pillow, and PyAV for the MP4s (both are in ComfyUI's Python).
"""
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

from lart_art import blender

_BLENDER_DIR = Path(__file__).resolve().parents[1] / "blender"
SCRIPT = _BLENDER_DIR / "render_shots.py"
sys.path.insert(0, str(_BLENDER_DIR))
import shot_math  # noqa: E402

FORMATS = (".glb", ".gltf", ".vrm", ".obj")
MAX_SECONDS, MAX_SHOTS = 60, 100
DEFAULT_MINUTES = 60
AIR = ("motes", "embers", "snow", "rain")

# Colours are linear light, 0..1 (a rim or key may go above 1). sun: [degrees round, degrees up], 0 = from the front (-Y).
_BASE = {"softness": 0.02, "rim_width": 0.42, "rim_strength": 0.9, "outline": 1.6, "ink": [0.012, 0.010, 0.02],
         "glow": 0.35, "emission": 3.0, "exposure": 0.0}
LOOKS = {
    "day": {**_BASE, "sun": [-40, 45], "key": [1.0, 0.97, 0.92], "shadow": [0.42, 0.45, 0.62], "rim": [1.0, 1.0, 1.0],
            "rim_strength": 0.45, "sky": [0.10, 0.27, 0.62], "horizon": [0.62, 0.78, 0.92],
            "haze": 0.008, "haze_colour": [0.55, 0.70, 0.88]},
    "golden": {**_BASE, "sun": [-65, 18], "key": [1.12, 0.78, 0.50], "shadow": [0.30, 0.20, 0.36], "rim": [1.5, 0.75, 0.32],
               "sky": [0.10, 0.10, 0.28], "horizon": [0.85, 0.33, 0.13], "haze": 0.018, "haze_colour": [0.60, 0.25, 0.17]},
    "moonlit": {**_BASE, "sun": [50, 40], "key": [0.40, 0.54, 0.86], "shadow": [0.05, 0.065, 0.16], "rim": [0.6, 0.95, 1.8],
                "sky": [0.006, 0.010, 0.035], "horizon": [0.05, 0.09, 0.20], "haze": 0.02, "haze_colour": [0.03, 0.055, 0.14]},
    "storm": {**_BASE, "sun": [-55, 35], "key": [0.52, 0.64, 0.80], "shadow": [0.055, 0.08, 0.14], "rim": [0.8, 1.1, 1.7],
              "sky": [0.012, 0.02, 0.04], "horizon": [0.08, 0.115, 0.18], "haze": 0.035, "haze_colour": [0.07, 0.10, 0.16]},
}
_COLOURS = ("key", "shadow", "rim", "ink", "sky", "horizon", "haze_colour")


class ShotError(Exception):
    """A problem the user can fix (comfy turns it into exit 1)."""


class LicenceError(Exception):
    """A model whose own licence rules out this job (exit 5)."""


# ---------------------------------------------------------------- reading the shot file
def _known(d, keys, where):
    if not isinstance(d, dict):
        raise ShotError(f"{where} must be an object {{...}}")
    wrong = sorted(set(d) - set(keys))
    if wrong:
        raise ShotError(f"{where}: unknown key {', '.join(wrong)} (it takes {', '.join(keys)})")


def _number(v, where, lo=-math.inf, hi=math.inf):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        limits = f" from {lo:g} to {hi:g}" if math.isfinite(lo) and math.isfinite(hi) else ""
        raise ShotError(f"{where} must be a number{limits}; got {json.dumps(v)}")
    return float(v)


def _numbers(v, count, where, lo=-math.inf, hi=math.inf):
    if not isinstance(v, list) or len(v) != count:
        raise ShotError(f"{where} must be a list of {count} numbers; got {json.dumps(v)}")
    return [_number(x, where, lo, hi) for x in v]


def _choice(v, options, where):
    if v not in options:
        raise ShotError(f"{where} must be one of {', '.join(options)}; got {json.dumps(v)}")
    return v


def _size(text, where):
    m = re.fullmatch(r"(\d+)x(\d+)", str(text).strip().lower())
    size = [int(m[1]), int(m[2])] if m else [0, 0]
    if any(n % 2 or not 128 <= n <= 4096 for n in size):
        raise ShotError(f"{where} must be WIDTHxHEIGHT in even pixels from 128 to 4096, such as 1920x1080; got '{text}'")
    return size


def _look(value, where, base=None):
    """A look's full settings from a preset name, or {"preset": NAME, setting: value, ...}."""
    if value is None:
        return dict(base or LOOKS["day"])
    if isinstance(value, str):
        value = {"preset": value}
    _known(value, ["preset", *_BASE, *(k for k in LOOKS["day"] if k not in _BASE)], where)
    look = dict(LOOKS[_choice(value["preset"], LOOKS, f"{where}.preset")] if "preset" in value else base or LOOKS["day"])
    for k, v in value.items():
        if k in _COLOURS:
            look[k] = _numbers(v, 3, f"{where}.{k}", 0, 20)
        elif k == "sun":
            look[k] = _numbers(v, 2, f"{where}.sun", -360, 360)
        elif k == "exposure":
            look[k] = _number(v, f"{where}.exposure", -10, 10)
        elif k != "preset":
            look[k] = _number(v, f"{where}.{k}", 0.001 if k in ("softness", "rim_width") else 0,
                              0.15 if k == "softness" else 1 if k == "rim_width" else 20)
    return look


def _camera(value, where, names):
    _known(value, ("subject", "frame", "move", "amount", "angle", "tilt", "dutch", "lens", "fstop", "ease",
                   "from", "to", "look_from", "look_to"), where)
    cam = {"subject": value.get("subject", names[0] if names else None),
           "frame": _choice(value.get("frame", "full"), shot_math.FRAMES, f"{where}.frame"),
           "move": _choice(value.get("move", "push"), shot_math.MOVES, f"{where}.move"),
           "amount": _number(value.get("amount", 1), f"{where}.amount", 0, 5),
           "angle": _number(value.get("angle", 20), f"{where}.angle", -360, 360),
           "tilt": _number(value.get("tilt", 0), f"{where}.tilt", -80, 80),
           "dutch": _number(value.get("dutch", 0), f"{where}.dutch", -90, 90),
           "lens": _number(value.get("lens", 50), f"{where}.lens", 8, 400),
           "fstop": _number(value.get("fstop", 2.8), f"{where}.fstop", 0, 64),
           "ease": _choice(value.get("ease", "smooth"), ("smooth", "linear"), f"{where}.ease")}
    if "subject" in value:
        wanted = value["subject"] if isinstance(value["subject"], list) else [value["subject"]]
        if not wanted or any(n not in names for n in wanted):
            raise ShotError(f"{where}.subject '{value['subject']}' is not one of the models ({', '.join(names) or 'none'}), nor a list of them")
    path = [k for k in ("from", "to", "look_from", "look_to") if k in value]
    if path:
        if "from" not in value or "look_from" not in value:
            raise ShotError(f"{where}: a camera path needs both \"from\" and \"look_from\"")
        mixed = [k for k in ("frame", "move", "amount", "angle", "tilt") if k in value]
        if mixed:
            raise ShotError(f"{where}: {', '.join(mixed)} can't be combined with a from/to camera path")
        for a, b in (("from", "to"), ("look_from", "look_to")):
            cam[a] = _numbers(value[a], 3, f"{where}.{a}")
            cam[b] = _numbers(value.get(b, value[a]), 3, f"{where}.{b}")
        if any(math.dist(cam[a], cam[b]) < 1e-3 for a, b in (("from", "look_from"), ("to", "look_to"))):
            raise ShotError(f"{where}: the camera can't be at the point it looks at")
    return cam


def _model(m, where, folder):
    _known(m, ("file", "name", "at", "turn", "height", "scale", "set", "clip", "clip_start", "pose"), where)
    if not isinstance(m.get("file"), str) or not m["file"]:
        raise ShotError(f"{where}.file must name a {', '.join(FORMATS)} file")
    path = (folder / m["file"]).resolve()
    if path.suffix.lower() not in FORMATS:
        raise ShotError(f"{where}.file must be one of {', '.join(FORMATS)}; got {path.name}")
    if not path.is_file():
        raise ShotError(f"{where}: model not found: {path}")
    if "height" in m and "scale" in m:
        raise ShotError(f"{where}: give height or scale, not both")
    for k in ("name", "clip"):
        if k in m and (not isinstance(m[k], str) or not m[k]):
            raise ShotError(f"{where}.{k} must be a name")
    if not isinstance(m.get("set", False), bool):
        raise ShotError(f"{where}.set must be true or false")
    return {"path": path, "name": m.get("name", path.stem), "set": m.get("set", False),
            "at": _numbers(m.get("at", [0, 0, 0]), 3, f"{where}.at"),
            "turn": _number(m.get("turn", 0), f"{where}.turn", -360, 360),
            "height": _number(m["height"], f"{where}.height", 0.001, 10000) if "height" in m else None,
            "scale": _number(m.get("scale", 1), f"{where}.scale", 1e-6, 1e6), "clip": m.get("clip"),
            "clip_start": _number(m.get("clip_start", 0), f"{where}.clip_start", 0, 3600),
            "pose": _choice(m.get("pose", "stand"), ("stand", "file"), f"{where}.pose")}


def load(path):
    """The checked shot file: {"size", "fps", "commercial", "blend", "models", "shots"}. Raises ShotError."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise ShotError(f"can't read the shot file {path}: {e.strerror or e}") from None
    except ValueError as e:
        raise ShotError(f"{path.name} is not valid JSON: {e}") from None
    _known(data, ("size", "fps", "commercial", "blend", "models", "look", "air", "shots"), path.name)
    folder = path.resolve().parent
    fps = data.get("fps", 24)
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ShotError(f"fps must be a whole number from 1 to 120; got {json.dumps(fps)}")
    if not isinstance(data.get("commercial", False), bool):
        raise ShotError("commercial must be true or false")
    blend = data.get("blend")
    if blend is not None:
        if not isinstance(blend, str) or not blend.lower().endswith(".blend"):
            raise ShotError("blend must name a .blend file")
        blend = (folder / blend).resolve()
        if not blend.is_file():
            raise ShotError(f"blend: file not found: {blend}")
    models = data.get("models", [])
    if not isinstance(models, list) or not (models or blend):
        raise ShotError("the shot file needs \"models\", a list of at least one model, or a \"blend\" scene")
    models = [_model(m, f"models[{i}]", folder) for i, m in enumerate(models)]
    names = [m["name"] for m in models]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise ShotError(f"two models are called {', '.join(twice)}: give each its own \"name\"")
    models.sort(key=lambda m: m["set"])                    # the first is the default subject: a character before a set
    names = [m["name"] for m in models]
    look, air = _look(data.get("look"), "look"), _air(data.get("air", {}), "air")
    shots = data.get("shots")
    if not isinstance(shots, list) or not 0 < len(shots) <= MAX_SHOTS:
        raise ShotError(f"\"shots\" must be a list of 1 to {MAX_SHOTS} shots")
    done = []
    for i, s in enumerate(shots):
        where = f"shots[{i}]"
        _known(s, ("name", "seconds", "camera", "look", "air", "clips"), where)
        name = s.get("name", f"shot{i + 1:02d}")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}", name):
            raise ShotError(f"{where}.name must be letters, digits, - and _; got {json.dumps(name)}")
        if name.lower() in {d["name"].lower() for d in done}:
            raise ShotError(f"{where}: another shot is already called {name}")
        seconds = _number(s.get("seconds", 4), f"{where}.seconds", 0.1, MAX_SECONDS)
        clips = s.get("clips", {})
        _known(clips, names, f"{where}.clips")
        if not all(isinstance(c, str) and c for c in clips.values()):
            raise ShotError(f"{where}.clips must give each model an animation name")
        cam = _camera(s.get("camera", {}), f"{where}.camera", names)
        done.append({"name": name, "seconds": seconds, "frames": max(2, round(seconds * fps)), "clips": clips,
                     "camera": {**cam, "seconds": seconds}, "look": _look(s.get("look"), f"{where}.look", look),
                     "air": _air(s["air"], f"{where}.air") if "air" in s else air})
    return {"size": _size(data.get("size", "1920x1080"), "size"), "fps": fps, "commercial": data.get("commercial", False),
            "blend": blend, "models": models, "shots": done}


def _air(value, where):
    if isinstance(value, str):
        value = {value: 1}
    _known(value, AIR, where)
    return {k: _number(v, f"{where}.{k}", 0, 10) for k, v in value.items() if v != 0}


# ---------------------------------------------------------------- VRM
def _glb_json(path):
    with open(path, "rb") as f:
        head = f.read(20)
        if len(head) < 20 or head[:4] != b"glTF" or head[16:20] != b"JSON":
            raise ShotError(f"{path.name} is not a VRM file, nor a GLB")
        try:
            return json.loads(f.read(struct.unpack("<I", head[12:16])[0]))
        except ValueError:
            raise ShotError(f"{path.name} is damaged: its description can't be read") from None


def read_vrm(path):
    """What a VRM file says about itself: {"bones": {human bone: node name}, "materials": {name: {"shade", "outline"}},
    "front": degrees, "use": "yes" | "person" | "no" | "unknown", "says": text}. VRM 0.x and 1.0."""
    g = _glb_json(path)
    ext, nodes = g.get("extensions") or {}, g.get("nodes") or []

    def node(i):
        return nodes[i].get("name") if isinstance(i, int) and 0 <= i < len(nodes) else None

    materials = {}
    if "VRMC_vrm" in ext:                                  # 1.0
        v = ext["VRMC_vrm"]
        meta = v.get("meta") or {}
        bones = {k: node(b.get("node")) for k, b in ((v.get("humanoid") or {}).get("humanBones") or {}).items()}
        for m in g.get("materials") or []:
            toon = (m.get("extensions") or {}).get("VRMC_materials_mtoon")
            if toon:
                materials[m.get("name")] = {"shade": (toon.get("shadeColorFactor") or [0, 0, 0])[:3],
                                            "outline": toon.get("outlineWidthMode", "none") != "none"}
        granted = meta.get("commercialUsage", "personalNonProfit")
        use = {"personalNonProfit": "no", "personalProfit": "person", "corporation": "yes"}.get(granted, "unknown")
        who, link = ", ".join(map(str, meta.get("authors") or [])), meta.get("licenseUrl")
        front = 0
    elif "VRM" in ext:                                     # 0.x: it looks the other way, and spells "Ussage" like this
        v = ext["VRM"]
        meta = v.get("meta") or {}
        bones = {b.get("bone"): node(b.get("node")) for b in (v.get("humanoid") or {}).get("humanBones") or []}
        for m in v.get("materialProperties") or []:
            if "MToon" in str(m.get("shader")):
                shade = (m.get("vectorProperties") or {}).get("_ShadeColor") or [1, 1, 1]
                materials[m.get("name")] = {"shade": [max(c, 0) ** 2.2 for c in shade[:3]],     # stored as sRGB
                                            "outline": (m.get("floatProperties") or {}).get("_OutlineWidthMode", 0) != 0}
        granted = meta.get("commercialUssageName", "Disallow")
        use = {"Allow": "yes", "Disallow": "no"}.get(granted, "unknown")
        who, link = meta.get("author"), meta.get("otherLicenseUrl") or meta.get("licenseName")
        front = 180
    else:
        raise ShotError(f"{path.name} has no VRM data in it. Is it a renamed GLB? Then name it .glb")
    return {"bones": {k: n for k, n in bones.items() if n}, "materials": materials, "front": front, "use": use,
            "says": f"commercial use: {granted}; by {who or 'an unnamed author'}; licence: {link or 'none named'}"}


def check_licences(models, commercial):
    """Lines to print about where the models come from. LicenceError for a VRM that rules out a commercial job."""
    lines, refused = [], []
    for m in models:
        v = m.get("vrm")
        if v:
            lines.append(f"{m['name']}: {v['says']}")
            if commercial and v["use"] in ("no", "unknown"):
                refused.append(m["name"])
            elif commercial and v["use"] == "person":
                lines.append(f"CHECK {m['name']}: its licence allows individuals to profit, not companies")
        else:
            lines.append(f"CHECK {m['name']}: {m['path'].name} carries no licence record. Ask where it came from")
    if refused:
        raise LicenceError(f"this shot file is commercial, but the licence inside {', '.join(refused)} does not allow "
                           "commercial use. Use another model")
    return lines


# ---------------------------------------------------------------- rendering
def _hanging(path):
    """How the bones that follow the arms (sleeves, twist bones) turn when render_shots.py lowers them."""
    from lart_art import retarget
    try:
        rig = retarget.Rig(path)
        return retarget.hanging(rig) if retarget.helpers(rig) else {}
    except (retarget.RetargetError, KeyError):
        return {}


def job_for(film, shot, work, still, seconds_left, samples, save_blend):
    """The JSON job render_shots.py reads, for one shot."""
    last = shot["frames"] - 1
    models = []
    for m in film["models"]:
        v = m.get("vrm") or {}
        clip = shot["clips"].get(m["name"], m["clip"])
        models.append({**m, "path": str(m["staged"]), "clip": clip, "bones": v.get("bones", {}),
                       "helpers": _hanging(m["staged"]) if v and m["pose"] == "stand" and not clip else {},
                       "materials": v.get("materials", {}), "front": v.get("front", 0),
                       "turn": m["turn"] + v.get("front", 0), "pose": m["pose"] if v else "file", "vrm": None, "staged": None})
    return {"name": shot["name"], "out": str(work), "size": film["size"], "fps": film["fps"], "frames": shot["frames"],
            "render": sorted({0, last // 2, last}) if still else list(range(shot["frames"])), "models": models,
            "blend": str(film["blend"]) if film["blend"] else None, "camera": {**shot["camera"], "aspect": film["size"][0] / film["size"][1]}, "look": shot["look"],
            "air": shot["air"], "measure": still, "samples": samples, "seconds_left": seconds_left,
            "save_blend": str(save_blend) if save_blend else None}


def write_video(path, pngs, size, fps):
    """H.264 MP4 of PNG frames, one at a time, so a long shot never sits in memory."""
    import av
    import numpy as np
    from PIL import Image
    c = av.open(str(path), "w", format="mp4", options={"movflags": "+faststart"})
    try:
        s = c.add_stream("libx264", rate=fps)
        s.width, s.height, s.pix_fmt = size[0], size[1], "yuv420p"
        s.options = {"crf": "14", "preset": "slow", "tune": "animation"}
        for p in pngs:
            with Image.open(p) as im:
                frame = av.VideoFrame.from_ndarray(np.asarray(im.convert("RGB")), format="rgb24")
            for pkt in s.encode(frame):
                c.mux(pkt)
        for pkt in s.encode():
            c.mux(pkt)
    finally:
        c.close()


def sheet(rows, path, width=480):
    """One row of small pictures per shot, with its name."""
    from PIL import Image, ImageDraw
    with Image.open(rows[0][1][0]) as im:
        height = max(1, round(width * im.height / im.width))
    out = Image.new("RGB", (width * max(len(p) for _, p in rows), (height + 18) * len(rows)), (18, 18, 22))
    draw = ImageDraw.Draw(out)
    for r, (name, pngs) in enumerate(rows):
        draw.text((6, r * (height + 18) + 3), name, fill=(235, 235, 235))
        for c, p in enumerate(pngs):
            with Image.open(p) as im:
                out.paste(im.convert("RGB").resize((width, height), Image.LANCZOS), (c * width, r * (height + 18) + 18))
    out.save(path, format="JPEG", quality=90)


def _place(src, dst):
    part = dst.with_name(dst.name + ".part")               # copy beside the target first: temp may be another drive
    shutil.copyfile(src, part)
    os.replace(part, dst)
    return dst


def _run_through(exe, job, data, until, say):
    """Run Blender for one shot. When it crashes partway (a graphics driver can do that), go on with the frames that are
    missing, as long as each run adds some. Returns the last run."""
    frames = {i: Path(data["out"]) / f"f_{i + 1:05d}.png" for i in data["render"]}
    todo, last_try = list(frames), False
    while True:
        left = max(until - time.monotonic(), 0)
        job.write_text(json.dumps({**data, "render": todo, "seconds_left": left}, default=str), encoding="utf-8")
        proc = blender.run(exe, SCRIPT, [job], timeout_s=left + 300)
        if proc.returncode == 0 or last_try or time.monotonic() >= until or "render_shots failed:" in (proc.stdout or "") + (proc.stderr or ""):
            return proc
        done = [i for i in todo if frames[i].is_file()]
        if done and not _whole(frames[done[-1]]):         # it stopped while writing this one
            frames[done.pop()].unlink()
        if not done or data.get("measure"):               # stills are three frames, measured in one go
            return proc
        todo = [i for i in todo if i not in done]
        if not todo:
            todo, last_try = [done[-1]], True             # every frame is there, only the report is missing
        say(f"shot {data['name']}: Blender stopped partway (code {proc.returncode}); going on with {len(todo)} frames")


def _whole(png):
    from PIL import Image
    try:
        with Image.open(png) as im:
            im.load()
        return True
    except (OSError, SyntaxError):
        return False


def render(film, out, cfg, still=False, only=(), minutes=DEFAULT_MINUTES, samples=32, save_blend=False, say=print, facts=None):
    """Render the shots into the folder `out`. Returns the files made. A finished shot stays when a later one fails.
    `facts`, a dict, is filled with what Blender reported for each shot; for stills that includes what is in the picture.
    Raises ShotError, LicenceError or blender.BlenderMissing."""
    names = [s["name"] for s in film["shots"]]
    wrong = [n for n in only if n not in names]
    if wrong:
        raise ShotError(f"no shot called {', '.join(wrong)} (the file has: {', '.join(names)})")
    out = Path(out)
    if out.exists() and not out.is_dir():
        raise ShotError(f"--out must be a folder, not a file: {out}")
    for m in film["models"]:
        m["vrm"] = read_vrm(m["path"]) if m["path"].suffix.lower() == ".vrm" else None
    for line in check_licences(film["models"], film["commercial"]):
        say(line)
    if not still:
        try:
            import av  # noqa: F401
        except ImportError:
            raise ShotError("PyAV is missing, so no MP4 can be written. Run this through comfy.ps1, which uses "
                            "ComfyUI's Python; --still needs no PyAV") from None
    exe = blender.find(cfg)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="lart-shots-"))
    until, files, rows = time.monotonic() + minutes * 60, [], []
    try:
        for i, m in enumerate(film["models"]):
            m["staged"] = m["path"]
            if m["vrm"]:                                   # Blender's glTF importer goes by the file's extension
                m["staged"] = work / f"model{i}.glb"
                shutil.copyfile(m["path"], m["staged"])
        for shot in film["shots"]:
            if only and shot["name"] not in only:
                continue
            left = until - time.monotonic()
            if left <= 0:
                raise ShotError(f"the time limit of {minutes:g} minutes is used up before shot {shot['name']}. "
                                f"Finished shots are in {out}; render the rest with --only")
            folder = work / shot["name"]
            folder.mkdir()
            kept = folder / "scene.blend" if save_blend else None
            job = folder / "job.json"
            data = job_for(film, shot, folder, still, left, samples, kept)
            pngs = [folder / f"f_{i + 1:05d}.png" for i in data["render"]]
            proc = _run_through(exe, job, data, until, say)
            if proc.returncode != 0 or not (folder / "shot.json").is_file() or not all(p.is_file() for p in pngs):
                said = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
                why = [s for s in said if s.startswith("render_shots failed:")] or [f"Blender stopped without a reason (code {proc.returncode})", *said[-3:]]
                raise ShotError(f"shot {shot['name']}: " + " | ".join(why))
            told = json.loads((folder / "shot.json").read_text(encoding="utf-8"))
            if facts is not None:
                facts[shot["name"]] = told
            say(f"shot {shot['name']}: {len(pngs)} frames, {told['seconds_per_frame']:.2f} s a frame")
            for name, clips in told["clips"].items():
                if clips:
                    say(f"  {name} has these animations: {', '.join(clips[:20])}")
            if still:
                rows.append((shot["name"], pngs))
                files += [_place(p, out / f"{shot['name']}_{w}.png") for p, w in zip(pngs, ("start", "middle", "end") if len(pngs) == 3 else ("start", "end"))]
            else:
                write_video(folder / "shot.mp4", pngs, film["size"], film["fps"])
                files.append(_place(folder / "shot.mp4", out / f"{shot['name']}.mp4"))
                for p in pngs:
                    p.unlink()
            if kept:
                files.append(_place(kept, out / f"{shot['name']}.blend"))
        if still:
            sheet(rows, work / "sheet.jpg")
            files.append(_place(work / "sheet.jpg", out / "sheet.jpg"))
        elif all((out / f"{n}.mp4").is_file() for n in names):
            scenes = {"size": "x".join(map(str, film["size"])), "fps": film["fps"], "fade": 0,
                      "commercial": film["commercial"], "scenes": [{"media": f"{n}.mp4"} for n in names]}
            (work / "scenes.json").write_text(json.dumps(scenes, indent=2) + "\n", encoding="utf-8")
            files.append(_place(work / "scenes.json", out / "scenes.json"))
        return files
    finally:
        shutil.rmtree(work, ignore_errors=True)
