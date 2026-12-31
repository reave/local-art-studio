"""The scene bible (`scene`): style.md, characters.md, and one file for each shot that has to pass before it is made.

style.md and characters.md are for people to read and edit. A line `- name: value` is a token: a colour, a curve, words
for the prompt, a file. Everything else in them is free text. `lock` records both files and every picture they name, so
that a shot is always made from what was agreed. A shot is one action cut into parts with exact frame numbers; `check`
says what is vague, too long, weightless or off the beat, and nothing is prompted or cut from a shot that fails.
"""
import datetime
import hashlib
import json
import math
import os
import re
from pathlib import Path

import numpy as np

from . import design, rig, timing

LOCK, BEATS = "scene.lock.json", "beats.json"
STYLE_NAMES = ("style.md", "STYLE_BIBLE.md")
PARTS = ("anticipation", "strike", "impact", "follow-through", "hold", "move")
ALSO = {"action": "strike", "hit-stop": "impact", "recoil": "follow-through", "settle": "follow-through", "wind-up": "anticipation"}
CURVES = {"anticipation": "ease-out-cubic", "strike": "into-hit", "follow-through": "spring(120,14)", "move": "ease-in-out-cubic"}
SHORTEST, LONGEST = 2, 5         # seconds a shot lasts
STRIKE = 0.2                     # seconds: a longer strike looks like a slide (strike.SLOWEST_STAB)
WORDS, PROMPT_WORDS = 30, 120

VAGUE = ("epic", "fluid", "smooth", "dynamic", "cool", "awesome", "amazing", "intense", "badass", "insane", "crazy", "stunning",
         "beautiful", "incredible", "high-octane", "action-packed", "fast-paced", "visceral", "satisfying", "nice", "cinematic",
         "impressive", "exciting", "dramatic")
GENERIC = r"\b(?:fight(?:s|ing)?|battl(?:e|es|ing)|duel(?:s|ing)?|combat|brawl(?:s|ing)?|action (?:scene|sequence)|choreography|moves)\b"
MOVES = {   # one shot holds one of these; the way there (a dash, a lunge) and what it does to the other one don't count
    "thrust": r"stab|thrust|impal", "slash": r"slash|swing|swung|cleav|slic|chop", "cut": r"cuts\b|cutting\b", "kick": r"kick|\bknees\b(?= (?:him|her|them|the))",
    "punch": r"punch|jab|uppercut|elbows\b", "block": r"parr(?:y|ie)|block|deflect", "dodge": r"dodg|sidestep|duck|evad|leans? back",
    "throw": r"throw|hurl", "grab": r"grab|grappl", "shot": r"fires\b|firing\b|shoots (?:at|an?|the)\b"}
SEQUENCE = r"\b(?:and then|then(?! (?:\w+ )?(?:holds?|stops?|settles?|freezes?)\b)|followed by|after that|afterwards|next,|cuts? to|before (?:\w+ing)|finally)\b"


class SceneError(ValueError):
    pass


def _sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError as e:
        raise SceneError(f"can't read {path}: {e.strerror or e}") from None


def _write(path, data):
    part = Path(f"{path}.part")
    part.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(part, path)


# ---------------------------------------------------------------- the two files
STYLE = """# Style: {name}

A line that starts with a dash and has a colon is a token: the kit reads it. Everything else is for you.
Prompts get the words, never the hex codes: image and video models don't follow those. The hex codes are for checking
pictures (`scene colors`) and for everything drawn by code.

## Look

- look: TODO the style in words a model knows, such as: 90s cel-shaded OVA, hard shadow edges, muted warm palette, subtle film grain
- shading: TODO how many tones, and hard or soft shadow edges
- line: TODO weight and colour, such as: 3 px at 1080p, dark blue, thicker outside than inside
- light: TODO where it comes from and its colour
- never: TODO what must not appear
- grain: 0

## Frame

- fps: {fps}
- size: {size}
- commercial: no

## Palette

- shadow: TODO #1A1B26
- light: TODO #F2EDE4
- accent: TODO #FF4655

## Motion

Curves and springs by name, for the shots to use.

- anticipation: ease-out-cubic
- strike: into-hit
- follow-through: spring(120,14)

## Files

- file set: TODO sets/background.png
"""
CHARACTERS = """# Characters

One section for each. `design` is a folder locked with `design new`; without one, name the pictures with `file` lines.

## fighter-a

- look: TODO who this is in a few words for the prompt: hair, eyes, clothes, weapon
- proportions: TODO heads tall, build
- palette: TODO #C9CED6, #22284A
- made: TODO painted (animated inside the painted set) or drawn (layers moved by code; then add a line such as: rig: sword, ponytail, cape)
- fights: TODO how this one moves and strikes
- face: TODO what the face does in a fight
- lag: hair 3, cape 5
- never: TODO what must not change or appear
- file front: TODO characters/fighter-a-front.png
"""


def new(folder, name, fps=24, size="1920x1080"):
    folder = Path(folder)
    for n in (*STYLE_NAMES, "characters.md"):
        if (folder / n).exists():
            raise SceneError(f"{folder / n} already exists; edit it, or start another folder")
    (folder / "shots").mkdir(parents=True, exist_ok=True)
    (folder / "style.md").write_text(STYLE.format(name=name, fps=fps, size=size), encoding="utf-8")
    (folder / "characters.md").write_text(CHARACTERS, encoding="utf-8")
    return [folder / "style.md", folder / "characters.md"]


def tokens(text):
    """{section: {token: value}} of a Markdown file. A line that is indented goes on with the token above it."""
    out, section, last = {}, "", None
    for line in text.lstrip("\ufeff").splitlines():
        if m := re.match(r"##\s+(.+?)\s*$", line):
            section, last = m[1], None
            if section.lower() in (s.lower() for s in out):
                raise SceneError(f"there are two sections called {section}")
            out[section] = {}
        elif m := re.match(r"[-*]\s+([\w][\w -]*?):\s*(.*?)\s*$", line):
            last = m[1].lower()
            if last in out.setdefault(section, {}):
                raise SceneError(f"{section or 'the top'}: '{last}' is there twice")
            out[section][last] = m[2]
        elif last and re.match(r"\s{2,}\S", line):
            out[section][last] += " " + line.strip()
        elif line.strip():
            last = None
    return out


def _text(path):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise SceneError(f"can't read {path}: {e}") from None


def hexes(text):
    return [h.upper() for h in re.findall(r"#[0-9a-fA-F]{6}\b", text)]


def load(folder):
    """The two files as a dict; raises with everything that is unfinished or wrong in them."""
    folder = Path(folder)
    path = next((folder / n for n in STYLE_NAMES if (folder / n).is_file()), None)
    if not path or not (folder / "characters.md").is_file():
        raise SceneError(f"{folder} has no style.md and characters.md. Start them with `scene new`")
    style, cast = tokens(_text(path)), tokens(_text(folder / "characters.md"))
    cast.pop("", None)
    bad = [f"{f.name}: {s or 'top'}: '{k}' is still to do" for f, t in ((path, style), (folder / "characters.md", cast))
           for s, v in t.items() for k, x in v.items() if not x or re.search(r"\bTODO\b", x)]
    part = {k.lower(): v for k, v in style.items()}
    look, frame, palette, motion = (part.get(k, {}) for k in ("look", "frame", "palette", "motion"))
    if not look.get("look"):
        bad.append(f"{path.name}: Look needs a 'look' line")
    colours = {}
    for k, v in palette.items():
        if len(hexes(v)) == 1:
            colours[k] = hexes(v)[0]
        elif "TODO" not in v:
            bad.append(f"{path.name}: Palette: '{k}' needs one hex colour such as #1A1B26, got '{v}'")
    if not palette:
        bad.append(f"{path.name}: Palette has no colours")
    for k, v in motion.items():
        try:
            timing.ease(v)
        except timing.TimingError as e:
            bad.append(f"{path.name}: Motion: {k}: {e}")
    size = re.fullmatch(r"(\d+)x(\d+)", frame.get("size", "1920x1080"))
    fps, grain = frame.get("fps", "24"), look.get("grain", "0")
    if not size:
        bad.append(f"{path.name}: Frame: size must look like 1920x1080")
    if not (fps.isdigit() and 12 <= int(fps) <= 60):
        bad.append(f"{path.name}: Frame: fps must be a whole number from 12 to 60")
    if not re.fullmatch(r"0?\.?\d+", grain) or float(grain) > 0.2:
        bad.append(f"{path.name}: Look: grain must be a number from 0 to 0.2")
    if frame.get("commercial", "no") not in ("yes", "no"):
        bad.append(f"{path.name}: Frame: commercial must be yes or no")
    if not cast:
        bad.append("characters.md has no character in it")
    files, people = {}, {}

    def name_files(owner, t):
        for k, v in t.items():
            if k.startswith("file ") and v and "TODO" not in v:
                files[f"{owner}{k[5:].strip()}"] = v

    for s, t in style.items():
        name_files("", t)
    for who, t in cast.items():
        name_files(f"{who}/", t)
        lag = {}
        for one in filter(None, (x.strip() for x in t.get("lag", "").split(","))):
            m = re.fullmatch(r"([\w -]+?) (\d+)", one)
            if m and int(m[2]) <= 12:
                lag[m[1]] = int(m[2])
            elif "TODO" not in one:
                bad.append(f"characters.md: {who}: lag reads like 'hair 3, cape 5', in frames up to 12, got '{one}'")
        if not re.match(r"(painted|drawn|TODO)\b", t.get("made") or "painted"):
            bad.append(f"characters.md: {who}: made must start with painted or drawn")
        if t.get("design"):
            try:
                d = design.load(str(folder / t["design"]))
                files.update({f"{who}/{m['file']}": str(Path(t["design"]) / m["file"]) for m in d["masters"]})
                files[f"{who}/design"] = str(Path(t["design"]) / design.FILE)
            except design.DesignError as e:
                bad.append(f"characters.md: {who}: {e}")
        elif not t.get("rig") and not any(k.startswith("file ") for k in t):
            bad.append(f"characters.md: {who} has no picture: add a 'design' or a 'file' line, or a 'rig' line for a drawn one")
        if not t.get("look"):
            bad.append(f"characters.md: {who} needs a 'look' line")
        people[who] = {**t, "lag": lag, "colours": hexes(t.get("palette", "")), "puppet": None}
        if t.get("rig") and "TODO" not in t["rig"]:
            if not (t.get("made") or "").startswith("drawn"):
                bad.append(f"characters.md: {who}: a rig is for a character that is 'made: drawn'. A painted one is animated whole")
            try:
                people[who]["puppet"] = rig.build(who, {**t, "lag": lag})
            except rig.RigError as e:
                bad.append(f"characters.md: {e}")
    bad += [f"{k}: no such file: {v}" for k, v in files.items() if not (folder / v).is_file()]
    if bad:
        raise SceneError("\n".join(bad))
    return {"folder": folder, "style": path, "look": look, "palette": colours, "motion": motion, "fps": int(fps),
            "size": (int(size[1]), int(size[2])), "grain": float(grain), "commercial": frame.get("commercial") == "yes",
            "cast": people, "files": files}


def _state(s):
    names = {s["style"].name: s["style"], "characters.md": s["folder"] / "characters.md",
             **{k: s["folder"] / v for k, v in s["files"].items()}}
    return {k: _sha(p) for k, p in names.items()}


def lock(folder, said):
    """Record both files and every picture they name. `said` is the user's own approval."""
    if not str(said or "").strip():
        raise SceneError("--said needs the user's own words approving the style and the characters")
    s = load(folder)
    path = s["folder"] / LOCK
    before = json.loads(_text(path)) if path.is_file() else {"past": []}
    past = before["past"] + ([{k: before[k] for k in ("said", "at", "files")}] if "files" in before else [])
    _write(path, {"said": said.strip(), "at": datetime.datetime.now().isoformat(timespec="seconds"), "files": _state(s), "past": past})
    return s


def locked(folder):
    """The scene, when nothing in it has changed since the user approved it."""
    s = load(folder)
    path = s["folder"] / LOCK
    if not path.is_file():
        raise SceneError("the style and the characters are not locked yet. Show them to the user, then `scene lock DIR --said \"...\"`")
    was, now = json.loads(_text(path))["files"], _state(s)
    changed = sorted(k for k in was.keys() | now.keys() if was.get(k) != now.get(k))
    if changed:
        raise SceneError(f"changed since it was locked: {', '.join(changed)}. Put it back, or show the user and lock it again")
    return s


# ---------------------------------------------------------------- saying no to vague and long requests
def _hits(words, text):
    return [w for w in words if re.search(rf"\b{re.escape(w)}\b", text, re.I)]


def moves(text):
    return [k for k, p in MOVES.items() if re.search(rf"\b(?:counter-?)?(?:{p})", text, re.I)]


def vet(text):
    """[why this request can't be animated well as it stands]. An adjective is only a problem when no move is named."""
    out, found, vague = [], moves(text), _hits(VAGUE, text)
    if not found and (vague or re.search(GENERIC, text, re.I)):
        named = ", ".join(vague + sorted({m.lower() for m in re.findall(GENERIC, text, re.I)}))
        out.append(f"no single move is named, only: {named}. A model fills that in with drifting, generic motion. Who does which one "
                   "move, with what, from where to where, and what does it hit?")
    if len(found) > 1:
        out.append(f"{len(found)} actions in one prompt ({', '.join(found)}). Give each its own shot of {SHORTEST} to {LONGEST} seconds")
    if m := re.findall(SEQUENCE, text, re.I):
        out.append(f"a chain of events ('{m[0].lower()}'). What comes after belongs in the next shot")
    if n := [x for x in re.findall(r"\b(\d+(?:\.\d+)?)[ -]?(?:s|secs?|seconds?)\b", text, re.I) if float(x) > LONGEST]:
        out.append(f"{n[0]} seconds in one go. Characters drift in long takes: cut it into shots of {SHORTEST} to {LONGEST} seconds")
    if (n := len(text.split())) > PROMPT_WORDS:
        out.append(f"{n} words. Past about {PROMPT_WORDS} a model drops some of them: keep the one action and what must stay the same")
    return out


# ---------------------------------------------------------------- shots
def _num(x, lo, hi):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and lo <= x <= hi


def _whole(x, lo, hi):
    return isinstance(x, int) and not isinstance(x, bool) and lo <= x <= hi


def _spot(x):
    return isinstance(x, list) and len(x) == 2 and all(_num(v, -0.5, 1.5) for v in x)


def shot_files(folder, names=()):
    files = sorted((Path(folder) / "shots").glob("*.json"))
    unknown = [n for n in names if n not in [f.stem for f in files]]
    if unknown:
        raise SceneError(f"no shot {', '.join(unknown)} (there are: {', '.join(f.stem for f in files) or 'none'})")
    return files


EFFECTS = {"impact": {"frames"}, "lines": {"frames", "at", "angle", "clear", "count", "color", "strength"},
           "smear": {"frames", "path", "who", "width", "color", "strength"}, "shake": {"frame", "angle", "travel"},
           "embers": {"frames", "at", "angle", "spread", "count", "speed", "gravity", "color", "strength"},
           "dust": {"frames", "at", "angle", "spread", "count", "speed", "gravity", "color", "strength"}}
RANGES = {"angle": (-360, 360), "clear": (0, 1), "count": (1, 400), "strength": (0, 1), "width": (0.002, 0.5), "travel": (0.01, 2),
          "spread": (0, 180), "speed": (0, 5), "gravity": (0, 10)}


def colour(s, text):
    text = str(text)
    if text.lower() in s["palette"]:
        return s["palette"][text.lower()]
    return hexes(text)[0] if hexes(text) and re.fullmatch(r"#\w{6}", text) else None


def read_shot(path, s):
    """(the shot with its defaults filled in, [faults], [things to look at])."""
    try:
        d = json.loads(_text(path))
    except ValueError as e:
        raise SceneError(f"{path.name} is not valid JSON: {e}") from None
    bad, look, fps = [], [], s["fps"]
    if not isinstance(d, dict):
        raise SceneError(f"{path.name} is not a JSON object")
    known = {"beat", "kind", "characters", "frames", "camera", "set", "phases", "effects", "contact", "why_short", "poses", "stage"}
    if set(d) - known:
        bad.append(f"unknown: {', '.join(sorted(set(d) - known))}. A shot takes {', '.join(sorted(known))}")
    d = {"kind": "action", "characters": [], "camera": "", "effects": [], "contact": True, "set": None, **d, "name": path.stem}
    beat = d.get("beat") if isinstance(d.get("beat"), str) else ""
    if d["kind"] not in ("action", "reaction", "exchange"):
        bad.append("kind must be action, reaction or exchange")
    if len(beat.split()) < 4:
        bad.append("beat must say in one sentence who does what")
    if d["kind"] != "exchange":                           # several blows are for a drawn shot, where no model has to follow them
        bad += [f"beat: {x}" for x in vet(beat)]
    if v := _hits(VAGUE, beat):
        bad.append(f"beat: '{v[0]}' can't be drawn. Say what is seen instead")
    if len(beat.split()) > WORDS:
        bad.append(f"beat: {len(beat.split())} words for one action. Use {WORDS} at most")
    if d["kind"] == "action" and beat and not moves(beat):
        look.append("no known attack or defence in the beat; is it one clear action? If nobody strikes, make it kind reaction")
    if not isinstance(d["characters"], list) or not d["characters"]:
        bad.append("characters must name who is in the shot")
    else:
        bad += [f"{c} is not in characters.md" for c in d["characters"] if c not in s["cast"]]
    if not isinstance(d["camera"], str) or not d["camera"].strip():
        bad.append("camera must say the framing and what the camera does, even if it stays still")
    if d["set"] is not None and d["set"] not in s["files"]:
        bad.append(f"set: no file called {d['set']} in style.md")
    n = d.get("frames")
    if not _whole(n, 1, 100000):
        return d, bad + ["frames must be the shot's length in frames"], look
    if n > LONGEST * fps:
        bad.append(f"{n} frames is {n / fps:.1f} s. A shot lasts at most {LONGEST} s ({LONGEST * fps} frames at {fps} fps): split it")
    if n < SHORTEST * fps and not str(d.get("why_short") or "").strip():
        bad.append(f"{n} frames is {n / fps:.1f} s, under {SHORTEST} s. Lengthen it, or give the reason in why_short")
    phases = d.get("phases")
    if not isinstance(phases, list) or not phases or not all(isinstance(p, dict) for p in phases):
        return d, bad + ["phases must list the parts of the action"], look
    at = 0
    for i, p in enumerate(phases):
        p["name"] = ALSO.get(str(p.get("name")).lower(), str(p.get("name")).lower())
        who = f"{p['name']} ({i + 1})"
        if extra := set(p) - {"name", "frames", "does", "ease", "clip", "poses"}:
            bad.append(f"{who}: unknown: {', '.join(sorted(extra))}")
        if p["name"] not in PARTS:
            bad.append(f"{who} must be one of {', '.join(PARTS)}")
        f = p.get("frames")
        if not (isinstance(f, list) and len(f) == 2 and all(_whole(x, 0, 100000) for x in f) and f[0] <= f[1]):
            return d, bad + [f"{who}: frames must be [first, last], both shown"], look
        if f[0] != at:
            bad.append(f"{who} starts at frame {f[0]}, but the part before it ends at {at - 1}, so it must start at {at}")
        at = f[1] + 1
        if len(str(p.get("does") or "").split()) < 3:
            bad.append(f"{who}: 'does' must say what is seen in it")
        elif v := _hits(VAGUE, str(p["does"])):
            bad.append(f"{who}: '{v[0]}' can't be drawn. Say what is seen instead")
        if p["name"] not in ("impact", "hold"):
            text = str(p.get("ease") or s["motion"].get(p["name"]) or CURVES.get(p["name"], "ease-in-out-cubic"))
            p["ease"] = s["motion"].get(text.lower(), text)
            try:
                timing.ease(p["ease"])
            except timing.TimingError as e:
                bad.append(f"{who}: {e}")
        elif p.get("ease"):
            bad.append(f"{who}: nothing moves here, so it takes no ease")
        if p.get("clip") is not None and not (isinstance(p["clip"], str) and re.fullmatch(r".+:\d+-\d+", p["clip"])):
            bad.append(f"{who}: clip must be CLIP:FIRST-LAST, such as takes/a.mp4:0-16")
    if at != n:
        off = " Frames count from 0, so the last one is one less than the length." if at == n + 1 else ""
        bad.append(f"the parts end at frame {at - 1}, but a shot of {n} frames ends at {n - 1}.{off}")
    long = {k: sum(p["frames"][1] - p["frames"][0] + 1 for p in phases if p["name"] == k) for k in PARTS}
    order = [p["name"] for p in phases if p["name"] != "hold"]
    d["hits"] = [p["frames"][1] + 1 for p in phases if p["name"] == "strike"] if d["kind"] == "exchange" else []
    if d["kind"] == "exchange":
        bad += _exchange(d, phases, fps)
    if d["kind"] == "action":
        want = ["anticipation", "strike"] + (["impact"] if d["contact"] else []) + ["follow-through"]
        missing = [w for w in want if w not in order]
        if missing:
            bad.append(f"an action needs {', '.join(want)}; missing: {', '.join(missing)}"
                       + ("" if d["contact"] is False or "impact" not in missing else " (nothing is hit? then \"contact\": false)"))
        elif [x for x in order if x in want] != want:
            bad.append(f"one action goes {', '.join(want)}, once each. More than one belongs in more than one shot")
        else:
            strike = next(p for p in phases if p["name"] == "strike")
            d["hits"] = [strike["frames"][1] + 1]
        if long["strike"] > round(STRIKE * fps):
            bad.append(f"the strike lasts {long['strike']} frames; past {round(STRIKE * fps)} it looks like a slide")
        if long["strike"] and 0 < long["anticipation"] < 2 * long["strike"]:
            bad.append(f"the wind-up ({long['anticipation']} frames) must last at least twice as long as the strike ({long['strike']}), or nobody sees it coming")
        if long["impact"] > 6:
            look.append(f"the hit freezes for {long['impact']} frames; past 6 it looks like the video stopped")
        if 0 < long["follow-through"] < 8:
            look.append(f"only {long['follow-through']} frames of follow-through: the weight has no time to settle")
    bad += _drawn(d, s) + _effects(d, s, n)
    if d["poses"] and not bad:
        bad += _touch(s, d)
        for a, b in idle(s, d):
            bad.append(f"frames {a} to {b}: hardly anything moves, and dead time before or after a blow looks clunky. Shorten the part, "
                       "or give it a pose to go on to")
    return d, bad, look


def _exchange(d, phases, fps):
    """Faults in a drawn shot of several blows: the end of one is the wind-up of the next."""
    bad = [] if d.get("poses") else ["an exchange of blows is for a drawn shot, with poses. A model gets one action a shot"]
    if len(d["hits"]) < 2:
        bad.append("an exchange has two strikes or more. For one, leave kind out")
    for i, p in enumerate(phases):
        if p["name"] != "strike":
            continue
        n, a = p["frames"][1] - p["frames"][0] + 1, i - 1
        while a >= 0 and phases[a]["name"] == "hold":
            a -= 1
        if n > round(STRIKE * fps):
            bad.append(f"strike ({i + 1}) lasts {n} frames; past {round(STRIKE * fps)} it looks like a slide")
        if a < 0 or phases[a]["name"] not in ("anticipation", "follow-through", "move"):
            bad.append(f"strike ({i + 1}) needs a wind-up before it: anticipation, or the follow-through of the blow before")
        elif phases[a]["frames"][1] - phases[a]["frames"][0] + 1 < 2 * n:
            bad.append(f"the part before strike ({i + 1}) must last at least {2 * n} frames, or nobody sees it coming")
        if d["contact"] and (i + 1 == len(phases) or phases[i + 1]["name"] != "impact"):
            bad.append(f"strike ({i + 1}) needs an impact after it (nothing is hit? then \"contact\": false)")
    if phases[-1]["name"] != "follow-through":
        bad.append("an exchange ends on a follow-through")
    return bad


def _drawn(d, s):
    """Faults in the poses of a shot that is drawn by the kit; the poses are filled in on the way."""
    d.setdefault("poses", {})
    given = [p for p in d["phases"] if p.get("poses") is not None]
    if not d["poses"] and not given:
        return ["stage is for a drawn shot, which needs 'poses'"] if d.get("stage") else []
    bad, cast = [], d["characters"] if isinstance(d["characters"], list) else []
    if none := [c for c in cast if c in s["cast"] and not s["cast"][c]["puppet"]]:
        bad.append(f"poses need a 'rig' line in characters.md for {', '.join(none)}")
    if any(p.get("clip") for p in d["phases"]):
        bad.append("a shot has poses or clips, not both: a drawn figure on a painted take is the pasted-on look")
    stage = d["stage"] = {"height": 0.72, "ground": 0.9, **(d.get("stage") if isinstance(d.get("stage"), dict) else {})}
    if set(stage) != {"height", "ground"} or not _num(stage["height"], 0.1, 4) or not _num(stage["ground"], 0, 4):
        bad.append("stage takes height (of a standing figure, 0.1 to 4) and ground (0 to 4), in picture heights")
    if not isinstance(d["poses"], dict) or set(d["poses"]) != set(cast):
        return bad + ["the shot's own 'poses' must give each character's first pose, such as {\"fighter-a\": {\"pose\": \"guard\", \"at\": 0.3}}"]
    try:
        for c, v in d["poses"].items():
            v = rig.pose(v, f"first pose of {c}")
            if v.get("at") in (None, "meet"):
                bad.append(f"first pose of {c}: 'at' must say where it stands, from 0 (left) to 1 (right)")
            d["poses"][c] = {**rig.BASE, **v}
        for i, p in enumerate(d["phases"]):
            who = f"{p['name']} ({i + 1})"
            if p.get("poses") is None:
                continue
            if p["name"] in ("impact", "hold"):
                bad.append(f"{who}: nothing moves here, so it takes no poses")
            elif not isinstance(p["poses"], dict) or set(p["poses"]) - set(cast):
                bad.append(f"{who}: poses must be an object with names from characters")
            else:
                p["poses"] = {c: [rig.pose(x, f"{who}: {c}") for x in (v if isinstance(v, list) else [v])] for c, v in p["poses"].items()}
                if not all(1 <= len(v) <= p["frames"][1] - p["frames"][0] + 1 for v in p["poses"].values()):
                    bad.append(f"{who}: a list of poses needs at least one, and a frame for each")
    except rig.RigError as e:
        bad.append(str(e))
    if d["contact"] not in (True, False, "weapon", "body"):
        bad.append("contact must be true, false, weapon (blade on blade) or body")
    return bad or _meet(d, s)


def _meet(d, s):
    """Works out every "at": "meet": where the attacker must stand for its weapon to cross the other's at the hit."""
    now, facing, unit = dict(d["poses"]), _facing(d), _wide(s, d)
    for i, p in enumerate(d["phases"]):
        given = {c: v for c, v in (p.get("poses") or {}).items()}
        end = {c: {**now[c], **{k: x for q in given.get(c, []) for k, x in q.items()}} for c in now}
        for c, v in given.items():
            if not any(q.get("at") == "meet" for q in v):
                continue
            others = [o for o in now if o != c]
            if p["name"] != "strike" or len(v) != 1 or len(others) != 1 or end[others[0]]["at"] == "meet":
                return [f"{p['name']} ({i + 1}): \"at\": \"meet\" is for the one who strikes, in a strike, with one other figure in the shot"]
            o = others[0]
            at = rig.meet(s["cast"][c]["puppet"], end[c], facing[c], s["cast"][o]["puppet"], end[o], facing[o], unit, d["contact"] == "body")
            if at is None:
                return [f"{p['name']} ({i + 1}): {c} can't reach {o}'s {'body' if d['contact'] == 'body' else 'weapon'} from anywhere in this pose. Change the angle "
                        "of the arm or the weapon, or raise the other weapon into its way"]
            v[0]["at"] = end[c]["at"] = at
        now = end
    return []


def _facing(d):
    first = {c: q["at"] for c, q in d["poses"].items()}
    return rig.facing({c: first[c] for c in d["characters"]})


def _wide(s, d):
    """How many heads the picture is wide, for each character."""
    return {c: s["size"][0] / (s["size"][1] * d["stage"]["height"] / s["cast"][c]["puppet"]["heads"]) for c in d["characters"]}


LEAD = {"arm": 0.1, "off": 0.1, "weapon": 0.18, "head": 0.06}      # the hips go first, then the arm, and the weapon last


def poses(s, d):
    """[{who: (pose, body frame)}] for each frame. The body frame stands still in an impact, and with it what trails."""
    wide, facing = _wide(s, d), _facing(d)
    now, out, body = dict(d["poses"]), [], -1
    for p in d["phases"]:
        a, b = p["frames"]
        n = b - a + 1
        before, way = dict(now), {}
        for c, keys in (p.get("poses") or {}).items():
            way[c] = [before[c]]
            for k in keys:
                way[c].append({**way[c][-1], **k})
            now[c] = way[c][-1]
        f = timing.ease(p["ease"]) if way else None
        for i in range(n):
            body += p["name"] != "impact" or body < 0
            row = {}
            for j, c in enumerate(d["characters"]):
                q = before[c]
                if c in way:
                    # One curve over the whole list: the poses in the middle are passed through, not stopped at.
                    keys, last = way[c], len(way[c]) - 2

                    def far(k, x=(i + 1) / n, last=last):
                        late = LEAD.get(k, 0) if n >= 6 else 0
                        return f(max(0.0, (x - late) / (1 - late)), n / s["fps"]) * (last + 1)

                    def leg(k, m, last=last, far=far):    # how far along the way from pose m to the next one
                        return max(far(k) - m, 0.0) if m == last else min(max(far(k) - m, 0.0), 1.0)
                    q = keys[0]
                    for m in range(last + 1):
                        q = rig.between(q, keys[m + 1], lambda k, m=m, leg=leg: leg(k, m))
                    m = min(last, max(0, int(far("at"))))
                    q = rig.step(keys[m], keys[m + 1], q, leg("at", m), wide[c], facing[c])
                breath = 0.007 * math.sin(2 * math.pi * body / (1.7 * s["fps"]) + j * 1.9)      # nobody stands like a statue
                row[c] = ({**q, "crouch": q["crouch"] + breath}, body)
            out.append(row)
    return out


def drawn(s, d):
    """The rig.Shot of a shot with poses."""
    from PIL import Image

    from .layers import cover
    rigs = {}
    for c in d["characters"]:
        rigs[c] = {**s["cast"][c]["puppet"], "pictures": {}}
        for name in rig.LAYERS:
            if v := s["files"].get(f"{c}/{name}"):
                with Image.open(s["folder"] / v) as im:
                    if im.size != rig.SHEET or "A" not in im.getbands():
                        raise SceneError(f"{v} must be a PNG of {rig.SHEET[0]}x{rig.SHEET[1]} with a transparent background, as `scene rig` writes it")
                    rigs[c]["pictures"][name] = im.convert("RGBA")
    dark, light = s["palette"].get("shadow", "#1A1B26"), s["palette"].get("light", "#F2EDE4")
    if d["set"]:
        with Image.open(s["folder"] / s["files"][d["set"]]) as im:
            back = Image.fromarray(cover(np.array(im.convert("RGB")), s["size"]))
    else:
        back = Image.new("RGB", s["size"], rig._mix(rig._rgb(light), rig._rgb(dark), 0.3))
        back.paste(rig._mix(rig._rgb(light), rig._rgb(dark), 0.55), (0, round(s["size"][1] * (d["stage"]["ground"] - 0.03)), *s["size"]))
    smears = [{"who": e["who"], "frames": e["frames"], "colour": e.get("color")} for e in d["effects"] if e["kind"] == "smear" and e.get("who")]
    return rig.Shot(rigs, poses(s, d), back, s["size"], dark, dark, smears=smears, **d["stage"])


def _touch(s, d):
    """Faults at the hits: a weapon that doesn't touch what it is meant to hit."""
    if len(d["characters"]) < 2 or not d["contact"]:
        return []
    shot = rig.Shot({c: s["cast"][c]["puppet"] for c in d["characters"]}, poses(s, d), None, s["size"], "", "", **d["stage"])
    bad, d["spots"] = [], {}
    for hit in d["hits"]:
        at = {c: shot.weapon(c, hit) for c in d["characters"]}
        want = {"weapon": (0,), "body": (1,)}.get(d["contact"], (0, 1))
        near, spot = min(((lambda g: (g[0] / at[a][2], tuple(g[1])))(rig.gap(at[a][0], at[b][k])) for a in at for b in at if a != b for k in want))
        d["spots"][hit] = [float(spot[0] / shot.size[0] / rig.BIG), float(spot[1] / shot.size[1] / rig.BIG)]
        if near > 0.15:
            what = {"weapon": "the other weapon", "body": "the other's body"}.get(d["contact"], "the other figure")
            bad.append(f"at the hit in frame {hit} the weapon is {near:.1f} heads away from {what}. Give the strike \"at\": \"meet\", or move them")
    return bad


def idle(s, d):
    """[(first, last)] where no joint of anyone moves a tenth of a head in a frame for over a quarter of a second. The freeze
    of a hit counts, so that nobody hangs about before or after it; a planned hold doesn't."""
    rows, wide = poses(s, d), _wide(s, d)
    still = {i for p in d["phases"] if p["name"] == "hold" for i in range(p["frames"][0], p["frames"][1] + 1)}
    spots = [{c: np.array([x for ab in rig.bones(s["cast"][c]["puppet"], q).values() for x in ab]) + (q["at"] * wide[c], 0) for c, (q, _) in r.items()} for r in rows]
    out, a = [], None
    for i in range(1, len(rows) + 1):
        slow = i < len(rows) and i not in still and max(float(np.hypot(*(spots[i][c] - spots[i - 1][c]).T).max()) for c in spots[i]) < 0.1
        if slow:
            a = i if a is None else a
        elif a is not None:
            if i - a > s["fps"] / 4:
                out.append((a, i - 1))
            a = None
    return out


def _effects(d, s, n):
    bad = []
    if not isinstance(d["effects"], list):
        return ["effects must be a list"]
    for i, e in enumerate(d["effects"]):
        kind = str(e.get("kind")) if isinstance(e, dict) else None
        who = f"effect {i + 1} ({kind})"
        if kind not in EFFECTS:
            bad.append(f"{who}: kind must be one of {', '.join(EFFECTS)}")
            continue
        if extra := set(e) - EFFECTS[kind] - {"kind"}:
            bad.append(f"{who}: unknown: {', '.join(sorted(extra))}")
        for k, (lo, hi) in RANGES.items():
            if k in e and not _num(e[k], lo, hi):
                bad.append(f"{who}: {k} must be a number from {lo:g} to {hi:g}")
        if e.get("at") == "hit" and not (d["poses"] and d["contact"] and len(d["characters"]) > 1):
            bad.append(f"{who}: \"at\": \"hit\" needs a drawn shot in which two figures touch")
        elif "at" in e and e["at"] != "hit" and not _spot(e["at"]):
            bad.append(f"{who}: at must be [x, y] in fractions of the picture")
        if "color" in e:
            if colour(s, e["color"]):
                e["color"] = colour(s, e["color"])
            else:
                bad.append(f"{who}: '{e['color']}' is neither in the palette nor a hex colour")
        if kind == "shake":
            if not _whole(e.get("frame"), 0, n - 1):
                bad.append(f"{who}: frame must be the frame of the hit")
            elif d["hits"] and e["frame"] < d["hits"][0]:
                bad.append(f"{who}: it starts at {e['frame']}, before the hit at {d['hits'][0]}")
            if "travel" not in e:
                bad.append(f"{who}: travel must say how far the weapon goes during the strike, in picture widths: a faster blow shakes more")
            continue
        f = e.get("frames")
        if not (isinstance(f, list) and len(f) == 2 and all(_whole(x, 0, n - 1) for x in f) and f[0] <= f[1]):
            bad.append(f"{who}: frames must be [first, last] within the shot")
            continue
        if kind == "impact":
            if f[1] - f[0] > 1:
                bad.append(f"{who}: 1 or 2 frames, not {f[1] - f[0] + 1}")
            if d["hits"] and f[0] < d["hits"][0]:
                bad.append(f"{who}: it starts at {f[0]}, before the hit at {d['hits'][0]}")
        if kind == "smear":
            if f[1] - f[0] > 3:
                bad.append(f"{who}: at most 4 frames; longer it is a ribbon, not a smear")
            if "who" in e:
                if e["who"] not in d["characters"] or not d["poses"]:
                    bad.append(f"{who}: who must be a drawn character of this shot; its arm and weapon are then the smear")
                elif extra := {"path", "width", "strength"} & set(e):
                    bad.append(f"{who}: {', '.join(sorted(extra))} can't go with who: the smear is the way its weapon went")
            elif not (isinstance(e.get("path"), list) and len(e["path"]) == 3 and all(_spot(p) for p in e["path"])):
                bad.append(f"{who}: path must be three points [x, y]: where the blade starts, the middle, and where it ends")
    if sum(e.get("kind") == "shake" for e in d["effects"] if isinstance(e, dict)) > max(1, len(d["hits"])):
        bad.append("more shakes than hits")
    return bad


def check(folder, names=()):
    """(the scene, [(shot, faults, things to look at)] in film order, faults of the whole). Only `names` are reported, but
    every shot is read, because where a shot starts depends on those before it."""
    s = locked(folder)
    files = shot_files(folder, names)
    if not files:
        raise SceneError(f"no shots yet: write {s['folder'] / 'shots' / '01-name.json'}")
    rows, whole, start, marks = [], [], 0, []
    grid = load_beats(s)
    for f in files:
        d, bad, look = read_shot(f, s)
        d["start"] = start
        if _whole(d.get("frames"), 1, 100000):
            if grid:
                on, hits = set(grid["beat_frames"]), set(grid["beat_frames"]) | set(grid["start_frames"])
                if start and start not in on:
                    bad.append(f"the cut into it is at frame {start} of the film, off the beat. Nearest beats: {_near(on, start)}")
                bad += [f"the hit is at frame {start + h} of the film, off the beat. Nearest: {_near(hits, start + h)}"
                        for h in d.get("hits", []) if start + h not in hits]
            marks += [start + e["frames"][0] for e in d["effects"] if isinstance(e, dict) and e.get("kind") == "impact"
                      and isinstance(e.get("frames"), list) and len(e["frames"]) == 2 and _whole(e["frames"][0], 0, 100000)]
            start += d["frames"]
        rows.append((d, bad, look))
    if any(sum(m <= x < m + s["fps"] for x in marks) > 3 for m in marks):
        whole.append("more than three impact frames within one second: flashes that fast can cause seizures. Spread them out")
    if grid and start > grid["frames"]:
        whole.append(f"the shots last {start} frames, the music {grid['frames']}")
    return s, [r for r in rows if not names or r[0]["name"] in names], whole


def _near(frames, x):
    return ", ".join(map(str, sorted(sorted(frames, key=lambda f: abs(f - x))[:2]))) or "none"


# ---------------------------------------------------------------- music
def save_beats(folder, audio, bpm=None, first_beat=None):
    s = load(folder)
    x = timing.sound(audio)
    b = timing.beats(x, bpm, first_beat)
    try:
        kept = os.path.relpath(audio, s["folder"])
    except ValueError:                                    # another drive
        kept = os.path.abspath(audio)
    data = {"audio": Path(kept).as_posix(), "sha256": _sha(audio), "fps": s["fps"], "bpm": b["bpm"], "steady": b["steady"],
            "seconds": round(len(x) / timing.RATE, 3), "frames": math.ceil(len(x) / timing.RATE * s["fps"]),
            "beat_frames": timing.frames_of(b["beats"], s["fps"]), "start_frames": timing.frames_of(b["starts"], s["fps"]),
            "beat_seconds": [round(t, 3) for t in b["beats"]]}
    _write(s["folder"] / BEATS, data)
    return data


def load_beats(s):
    path = s["folder"] / BEATS
    if not path.is_file():
        return None
    b = json.loads(_text(path))
    if _sha(s["folder"] / b["audio"]) != b["sha256"]:
        raise SceneError(f"{b['audio']} is not the file the beats were found in. Run `scene beats` again")
    if b["fps"] != s["fps"]:
        raise SceneError(f"the beats were counted at {b['fps']} fps, the style says {s['fps']}. Run `scene beats` again")
    return b


# ---------------------------------------------------------------- what the models are told
def prompt(s, d, still=False):
    """The words for one shot: the one action, who is in it, the camera and the style. A video prompt leaves out what the
    start picture already shows."""
    cast = [s["cast"][c] for c in d["characters"]]
    dot = lambda t: t.strip()[:1].upper() + t.strip()[1:].rstrip(".") + "."  # noqa: E731
    out = [dot(d["beat"])]
    if still:
        out += [dot(c["look"]) for c in cast] + [dot(s["look"][k]) for k in ("look", "shading", "light") if s["look"].get(k)]
        out.append(dot(d["camera"]))
    else:
        out += [dot(p["does"]) for p in d["phases"] if p["name"] in ("strike", "move")]
        lag = sorted({k for c in cast for k in c["lag"]})
        if lag:
            out.append(f"{' and '.join(lag).capitalize()} trail behind the body and settle after it.")
        out += [dot(d["camera"]), dot(s["look"]["look"].split(",")[0])]
    never = "; ".join(filter(None, [s["look"].get("never"), *(c.get("never") for c in cast)]))
    pictures = [str(s["folder"] / v) for k, v in s["files"].items()
                if k == d["set"] or (k.split("/")[0] in d["characters"] and not k.endswith("/design"))]
    return " ".join(out), never, pictures


# ---------------------------------------------------------------- frame by frame
def track(s, d):
    """One row for each frame: the part, how far its move has got (0-1, past 1 while it overshoots), and for each lagging
    part which frame of the body it shows. Everything stands still in an impact."""
    from .juice import shake
    push = {}
    for e in d["effects"]:
        if e["kind"] == "shake":
            strike = _strike_before(d, e["frame"])
            push = {**push, **{e["frame"] + i: xy for i, xy in enumerate(shake(e.get("angle", 0), e["travel"], strike))}}
    rows, body = [], []                                   # `body`: the frames in which the body moved on
    for p in d["phases"]:
        a, b = p["frames"]
        n = b - a + 1
        f = None if p["name"] in ("impact", "hold") else timing.ease(p["ease"])
        for i in range(a, b + 1):
            if p["name"] != "impact":
                body.append(i)
            here = len(body) - 1
            rows.append({"frame": i, "film_frame": d["start"] + i, "phase": p["name"],
                         "progress": round(f((i - a + 1) / n, n / s["fps"]), 4) if f else None,
                         "lag": {c: {k: body[max(0, here - v)] if body else 0 for k, v in s["cast"][c]["lag"].items()}
                                 for c in d["characters"]},
                         "shake": [round(v / 1344, 5) for v in push.get(i, (0, 0))],
                         "effects": [e["kind"] for e in d["effects"] if "frames" in e and e["frames"][0] <= i <= e["frames"][1]]})
    return rows


def plan(s, d, lengths):
    """[(clip, frame number)] for each frame of the shot. `lengths` is {clip: frames it has}. A part without a clip holds
    the frame before it. A spring that overshoots comes back a little from the clip's last frame."""
    out = []
    for p in d["phases"]:
        a, b = p["frames"]
        n = b - a + 1
        if not p.get("clip"):
            if not out:
                raise SceneError(f"{d['name']}: {p['name']} has no clip, and there is no frame before it to hold")
            if p["name"] not in ("impact", "hold"):
                raise SceneError(f"{d['name']}: {p['name']} has no clip")
            out += [out[-1]] * n
            continue
        clip, first, last = re.fullmatch(r"(.+):(\d+)-(\d+)", p["clip"]).groups()
        first, last = int(first), int(last)
        if max(first, last) >= lengths[clip]:
            raise SceneError(f"{d['name']}: {clip} has frames 0 to {lengths[clip] - 1}, and {p['name']} asks for {max(first, last)}")
        if p["name"] == "impact":
            out += [(clip, first)] * n
        elif p["name"] == "hold":
            out += [(clip, first + round((last - first) * k / max(1, n - 1))) for k in range(n)]
        else:
            f = timing.ease(p["ease"])
            for k in range(n):
                e = f((k + 1) / n, n / s["fps"])
                e = max(0.0, min(1.0, 2 - e if e > 1 else e))
                out.append((clip, first + round((last - first) * e)))
    return out


def clips(d):
    return {p["clip"].rsplit(":", 1)[0] for p in d["phases"] if p.get("clip")}


def stalls(rows, d, fps):
    """[(first, last)] where the same picture stays for over a third of a second outside a freeze or a hold."""
    still = {i for p in d["phases"] if p["name"] in ("impact", "hold") for i in range(p["frames"][0], p["frames"][1] + 1)}
    out, a = [], 0
    for i in range(1, len(rows) + 1):
        if i == len(rows) or rows[i] != rows[a]:
            if sum(j not in still for j in range(a, i)) > fps / 3:
                out.append((a, i - 1))
            a = i
    return out


def masked(d):
    """The frames whose effects need to know where the figures are."""
    return sorted({i for e in d["effects"] if e["kind"] in ("lines", "impact") for i in range(e["frames"][0], e["frames"][1] + 1)})


def _strike_before(d, frame):
    """How many frames the last strike before this frame took."""
    return next((p["frames"][1] - p["frames"][0] + 1 for p in reversed(d["phases"]) if p["name"] == "strike" and p["frames"][0] < frame), 3)


def finish(frames, s, d, figures=None):
    """The shot's frames with its effects. The impact frames come last, over everything else. `figures` is {frame: mask}:
    there, speed lines pass behind the figures and an impact frame shows them as whole shapes."""
    from . import juice, strike
    out, fps, figures = list(frames), s["fps"], dict(figures or {})
    seed = int(hashlib.sha256(d["name"].encode()).hexdigest()[:8], 16)
    for k, e in enumerate(d["effects"]):
        if e["kind"] in ("impact", "shake") or e.get("who"):
            continue
        a, b = e["frames"]
        own = {("colour" if x == "color" else x): v for x, v in e.items() if x not in ("kind", "frames")}
        if own.get("at") == "hit":                        # the blow nearest to where the effect starts
            own["at"] = d["spots"][min(d["spots"], key=lambda h: abs(h - a))]
        for i in range(a, b + 1):
            if e["kind"] == "lines":
                out[i] = juice.lines(out[i], seed + 97 * k + i, figure=figures.get(i), **own)
            elif e["kind"] == "smear":
                out[i] = juice.smear(out[i], i - a, b - a + 1, seed=seed, **own)
            else:
                own.setdefault("colour", "#FFB060" if e["kind"] == "embers" else "#D8CFC0")
                out[i] = juice.particles(out[i], i - a, (b - a + 1) / fps, fps, seed + 97 * k, kind=e["kind"], **own)
    push = {}
    for e in d["effects"]:
        if e["kind"] == "shake":
            for i, xy in enumerate(juice.shake(e.get("angle", 0), e["travel"], _strike_before(d, e["frame"]))):
                push[e["frame"] + i] = tuple(np.add(push.get(e["frame"] + i, (0, 0)), xy))
    if push:                                              # one pass for all hits, so that the picture is resampled once
        first = min(push)
        way = [push.get(i, (0, 0)) for i in range(first, max(push) + 1)]
        out = strike.camera(out, first, way)
        if figures:                                       # the masks move with the camera
            none = np.zeros(out[0].shape[:2], np.uint8)
            moved = strike.camera([figures.get(i, none) for i in range(len(out))], first, way)
            figures = {i: moved[i] for i in figures}
    if s["grain"]:
        out = [juice.grain(f, seed + i // 2, s["grain"]) for i, f in enumerate(out)]
    dark, light = s["palette"].get("shadow", "#000000"), s["palette"].get("light", "#FFFFFF")
    for e in d["effects"]:
        if e["kind"] == "impact":
            for i in range(e["frames"][0], e["frames"][1] + 1):
                out[i] = juice.impact(out[i], inverted=(i - e["frames"][0]) % 2 == 0, dark=dark, light=light, figure=figures.get(i))
    return out


# ---------------------------------------------------------------- colours
def _lab(rgb):
    import numpy as np
    c = np.asarray(rgb, np.float64) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = c @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]]) / [0.95047, 1, 1.08883]
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def colours(picture, count=8, against=(), near=15):
    """([(hex, share of the picture)], {colour of `against`: share of the picture within `near` of it}). Transparent parts
    don't count. The distance is CIE76, where about 2 is just visible."""
    import numpy as np
    from PIL import Image
    try:
        with Image.open(picture) as im:
            a = np.asarray(im.convert("RGBA").resize((max(1, round(im.width * min(1, 512 / max(im.size)))),
                                                      max(1, round(im.height * min(1, 512 / max(im.size))))), Image.BOX))
    except OSError as e:
        raise SceneError(f"can't read {picture}: {e}") from None
    px = a[a[..., 3] > 200][:, :3]
    if not len(px):
        raise SceneError(f"{picture} is empty")
    lab, r = _lab(px), np.random.default_rng(0)
    few = lab[r.choice(len(lab), min(len(lab), 20000), replace=False)]
    mid = few[[0]]
    while len(mid) < count:                               # start far apart, so a small bright emblem gets its own colour
        d = np.min(((few[:, None] - mid[None]) ** 2).sum(-1), 1)
        if d.max() < 9:
            break
        mid = np.vstack([mid, few[np.argmax(np.minimum(d, np.percentile(d, 99.5)))]])
    for _ in range(12):
        to = np.argmin(((few[:, None] - mid[None]) ** 2).sum(-1), 1)
        mid = np.stack([few[to == k].mean(0) if (to == k).any() else mid[k] for k in range(len(mid))])
    to = np.concatenate([np.argmin(((lab[i:i + 20000, None] - mid[None]) ** 2).sum(-1), 1) for i in range(0, len(lab), 20000)])
    found = sorted((("#%02X%02X%02X" % tuple(np.median(px[to == k], 0).astype(int)), float((to == k).mean()))
                    for k in range(len(mid)) if (to == k).any()), key=lambda x: -x[1])
    shares = {}
    for h in against:
        want = _lab([int(h[i:i + 2], 16) for i in (1, 3, 5)])
        shares[h] = float((np.sqrt(((lab - want) ** 2).sum(-1)) <= near).mean())
    return found, shares
