"""Evaluate a trained LoRA and pick its checkpoint: `lora eval`, `lora pick`.

`eval` renders the same fixed prompts (assets/lora-eval-prompts.json, six per kind) with the same seeds once with no
LoRA (the baseline) and once per saved checkpoint, as one batch, then writes a review page grouped by checkpoint with
the baseline first. When DINOv3 is available it also scores each checkpoint's images against the dataset's kept
reference images (identity drift: too low means the LoRA lost the subject, a score that matches the references
almost exactly on every prompt means it memorised them).

How a checkpoint passes the licence gate (no registration of any kind): every file in a registered LoRA's folder named
<name>-stepNNNNNNNN.safetensors or <name>-final.safetensors IS that LoRA, so registry.for_file maps it to the LoRA's
own base and licence. A job names one with the registry alias `NAME@step500` / `NAME@final`. Nothing is written to
the registry for the grid, so there is nothing to clean up after a crash and `pick` has nothing to remove.

`pick` copies the chosen checkpoint over <name>.safetensors (first keeping the last step's weights as
<name>-final.safetensors, so `final` stays reachable), records picked_step and the strength in lora.json, and so makes
the LoRA usable with --lora NAME. Until then registry.check_use refuses it ("pick a checkpoint first").
"""
import json
import os
import re
import shutil
import tempfile
import zlib
from itertools import combinations
from pathlib import Path

import numpy as np

from lart_art import batch
from lart_art.lora import dataset, gate, registry, train, trainer

DEFAULT_STRENGTH = 0.85
PROMPTS_FILE = Path(__file__).resolve().parents[3] / "assets" / "lora-eval-prompts.json"
SEED_BASE = 700000
BASELINE = "base"
STATE_FILE = "eval.json"
MANY_JOBS = 60  # a grid bigger than this gets a warning
# A label is collapsed when its diversity (mean pairwise MAD of tone-normalised 64x64 grey copies of its own prompts'
# images) is under COLLAPSE x the baseline's. Tone is normalised (zero mean, unit deviation per image) so a style that
# narrows contrast or palette is not mistaken for sameness. Measured on the knight grid (6 prompts per label; baseline
# 1.12): step500 1.05 (0.94 of the baseline), step1000 0.81 (0.72), step1500 0.76 (0.67), final 0.74 (0.66). 0.83 sits
# midway between the 0.94 of the useful checkpoint and the 0.72 of the first collapsed one.
COLLAPSE = 0.83
# When the DINO spread (mean pairwise DINO similarity among a label's own images) is available, a low MAD counts only
# if the label's spread is at least DINO_GAP above the baseline's: the outputs must also look alike to DINO.
DINO_GAP = 0.10
MIN_DIVERSITY = 0.05  # a baseline below this (normalised scale, about 1 for unrelated images) is degenerate
MIN_GAIN = 0.03  # the identity mean a recommended checkpoint must beat the baseline's by
NO_PICK = "no checkpoint both holds the subject and follows prompts; retrain with fewer steps (see config)"
NOT_YET = "no checkpoint clearly holds the subject yet; train longer or add images"
NO_BASELINE = "collapse check skipped: no usable baseline"
STYLE_NOTE = "looks uniform (normal for a style LoRA; check the grid)"


class EvalError(ValueError):
    """An eval or pick that cannot run (comfy turns it into exit 1)."""


# ------------------------------------------------------------ where
def eval_dir(cfg, name):
    """<stack>/training/eval/<name>: jobs, the manifest, images and the review page. Outside the dataset folder, so
    the dataset's hash (and its approval) never sees them."""
    if not registry.NAME_RE.match(str(name)):
        raise EvalError(f"'{name}' is not a LoRA name")
    return trainer.paths(cfg).root / "eval" / name


def _models_dir(cfg):
    from lart_art.lora import config
    return config._models_dir(cfg)


def load_prompts():
    try:
        return json.loads(PROMPTS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise EvalError(f"cannot read the eval prompts ({PROMPTS_FILE}): {e}") from None


# ------------------------------------------------------------ the grid
def checkpoints(lora, models_dir=None):
    """[(label, spec)] of what the grid renders, oldest first: every saved step, then `final` (left out when a saved
    step is the last step already). spec is the registry alias a job names."""
    out = [(f"step{n}", f"{lora.name}@step{n}") for n, _ in registry.steps(lora.name, models_dir)]
    last = (lora.trained or {}).get("steps")
    if not (last and any(label == f"step{last}" for label, _ in out)):
        if (registry.folder(lora.name, models_dir) / registry.final_file(lora, models_dir)).is_file():
            out.append(("final", f"{lora.name}@final"))
    return out


def _fill(template, trigger, class_words):
    """The template with {trigger} and {class} filled; empty comma parts (a dataset with no class words) dropped."""
    text = template.replace("{trigger}", trigger).replace("{class}", class_words)
    return ", ".join(p for p in (s.strip() for s in text.split(",")) if p)


def load_prompt_file(path):
    """The prompts of a `lora eval --prompts FILE`: a JSON list of strings, each with {trigger} (and optionally
    {class}). Returns [{"id": "custom-N-<crc32 of the text>", "prompt": text}]: a batch resume skips a job by its
    id, so an id that changes with the text never reuses an image of an older prompt. EvalError (exit 1) for
    anything else."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise EvalError(f"cannot read the prompts file {path}: {e}") from None
    except ValueError as e:
        raise EvalError(f"the prompts file {path} is not valid JSON: {e}") from None
    if not isinstance(data, list) or not data:
        raise EvalError(f"the prompts file {path} must be a JSON list of prompt strings, e.g. "
                        '["{trigger}, a mountain lake at dawn"]')
    out = []
    for n, p in enumerate(data, 1):
        if not isinstance(p, str) or not p.strip():
            raise EvalError(f"prompt {n} in {path} must be a non-empty string")
        if "{trigger}" not in p:
            raise EvalError(f"prompt {n} in {path} has no {{trigger}}: without it the LoRA's trigger word is never used")
        out.append({"id": f"custom-{n}-{zlib.crc32(p.encode('utf-8')):08x}", "prompt": p})
    return out


def prompts_for(lora, class_tags, triggers=None, custom=None):
    """[(id, prompt, size or None)] for the LoRA's kind, or for `custom` (load_prompt_file's list) in place of the
    built-in six. An outfit runs every prompt once per subset trigger (`triggers` limits which; default all)."""
    table = load_prompts()
    entries = custom or table.get(lora.kind)
    if not entries:
        raise EvalError(f"there are no eval prompts for a {lora.kind} LoRA (kinds: "
                        f"{', '.join(k for k in table if not k.startswith('_'))}); give your own with --prompts FILE")
    triggers = list(triggers or [t for t in lora.triggers if t] or [lora.name])
    words = ", ".join(class_tags or [])
    out = []
    for e in entries:
        if lora.kind == "outfit":
            out += [(f"{e['id']}-{t}", _fill(e["prompt"], t, words), e.get("size")) for t in triggers]
        else:
            out.append((e["id"], _fill(e["prompt"], triggers[0], words), e.get("size")))
    return out


def seed_for(name, prompt_id):
    """One seed per prompt, shared by the baseline and every checkpoint."""
    return SEED_BASE + zlib.crc32(f"{name}:{prompt_id}".encode("utf-8")) % 1000000


def build_jobs(lora, class_tags, strength, models_dir=None, triggers=None, custom=None):
    """The batch jobs: the baseline (no LoRA) first, then each checkpoint, every prompt with its own fixed seed.
    Returns (jobs, labels) with labels in grid order, baseline first."""
    cks = checkpoints(lora, models_dir)
    if not cks:
        raise EvalError(f"LoRA {lora.name} has no saved checkpoints: train it first (comfy lora train {lora.name})")
    prompts = prompts_for(lora, class_tags, triggers, custom)
    tag = f"s{round(strength * 100)}"
    jobs = []
    for label, spec in [(BASELINE, None)] + cks:
        for pid, text, size in prompts:
            job = {"id": f"{lora.name}-{label}-{pid}" if spec is None else f"{lora.name}-{label}-{tag}-{pid}",
                   "code": label, "batch": "grid", "model": lora.base, "prompt": text, "negative": dataset.NEGATIVE,
                   "seed": seed_for(lora.name, pid), "hires": 1, "loras": []}
            if size:
                job["size"] = list(size)
            if spec:
                # the trigger is already in the prompt text, so the baseline reads the very same words
                job["loras"] = [{"name": spec, "strength": strength}]
                job["no_trigger"] = True
            jobs.append(job)
    return jobs, [BASELINE] + [label for label, _ in cks]


def refuse_if_training(cfg, name):
    """EvalError while `name` is being trained (its files are changing and it holds the GPU), and while a retrain of
    it has not finished (train.retrain_pending): the checkpoints in its folder are then the new run's, partial, and
    not the registered LoRA's, so eval would put them under the old LoRA and pick would copy one over its main."""
    rec = train.live_record(cfg, name)
    if rec:
        raise EvalError(f"{name} is being trained right now (PID {rec['pid']}): wait for it, or end it with "
                        f"comfy lora stop {name}, then try again")
    md = _models_dir(cfg)
    try:
        lora = registry.load(name, md)
    except registry.LoraError:
        return
    if lora.trained and train.retrain_pending(lora, train.read_run(registry.folder(name, md), name)):
        raise EvalError(f"{name} has a training run that has not finished (it started after the set or the settings "
                        f"changed), so the checkpoints in its folder are that run's, not those of the LoRA in "
                        f"lora.json. Finish it with comfy lora train {name}, or see where it stands with "
                        f"comfy lora status {name}")


def pick_triggers(cfg, lora, subset):
    """The subset triggers a --subset selects: names of the dataset's subsets or the trigger words themselves."""
    if not subset:
        return None
    if lora.kind != "outfit":
        raise EvalError(f"--subset limits an outfit's triggers; {lora.name} is a {lora.kind} LoRA")
    try:
        meta_triggers = dataset.load_meta(cfg, lora.name).get("triggers")
    except dataset.DatasetError:
        meta_triggers = None
    table = meta_triggers if isinstance(meta_triggers, dict) else {t: t for t in lora.triggers}
    wanted = [s.strip() for s in (subset.split(",") if isinstance(subset, str) else subset) if s.strip()]
    unknown = [w for w in wanted if w not in table and w not in table.values()]
    if unknown or not wanted:
        raise EvalError(f"--subset names {', '.join(unknown) or 'nothing'}; {lora.name} has: "
                        + ", ".join(f"{k}={v}" if k != v else v for k, v in table.items()))
    return [v for k, v in table.items() if k in wanted or v in wanted]


# ------------------------------------------------------------ identity similarity
def similarity(cfg, name, images, embed=None, spread=None):
    """({label: (mean, lowest)}, {id: score}, note): each image's closest similarity to the dataset's kept reference
    images. `images` is {id: (label, path)}. When `spread` (a dict) is given it gets {label: mean pairwise DINO
    similarity among that label's own images} (high = the outputs look alike). Both dicts are empty, with a note saying why, when DINOv3, the trainer
    environment or the references are missing, or the embedder fails (eval then just has no scores)."""
    why = gate.unavailable(cfg)
    if why:
        return {}, {}, f"identity scores skipped: {why}"
    try:
        refs = gate._refs(cfg, name)
    except dataset.DatasetError:
        refs = []
    if not refs or not images:
        return {}, {}, "identity scores skipped: no dataset reference images to compare against"
    ids = list(images)
    try:
        vecs = gate._unit((embed or gate.run_embedder)(cfg, refs + [images[i][1] for i in ids]))
    except (gate.NotSetUp, gate.EmbedError) as e:
        return {}, {}, f"identity scores skipped: {e}"
    own = vecs[:len(refs)]
    scores = {i: float((own @ v).max()) for i, v in zip(ids, vecs[len(refs):])}
    per = {}
    for i, s in scores.items():
        per.setdefault(images[i][0], []).append(s)
    if spread is not None:
        by = {}
        for i, v in zip(ids, vecs[len(refs):]):
            by.setdefault(images[i][0], []).append(v)
        for lab, vs in by.items():
            if len(vs) > 1:
                spread[lab] = float(np.mean([a @ b for a, b in combinations(vs, 2)]))
    return {lab: (sum(v) / len(v), min(v)) for lab, v in per.items()}, scores, ""


# ------------------------------------------------------------ collapse and the recommendation
def _standardise(a):
    a = a - a.mean()
    sd = a.std()
    return a / sd if sd > 1e-6 else a


def diversity(paths):
    """Mean pairwise mean absolute difference of the images' tone-normalised 64x64 greyscale copies (each scaled to
    zero mean, unit deviation; about 1 for unrelated images, 0 for one repeated picture), or None under two images.
    A separate function from gate.grey64, which dedupe uses unchanged."""
    grey = [_standardise(gate.grey64(p)) for p in paths]
    if len(grey) < 2:
        return None
    return float(np.mean([np.abs(a - b).mean() for a, b in combinations(grey, 2)]))


def collapsed_labels(div, spread=None):
    """(labels, note): the labels in {label: diversity} under COLLAPSE x the baseline's, and (when `spread` has the
    baseline's and the label's) whose DINO spread is at least DINO_GAP above the baseline's. The baseline is never
    flagged. Without a usable baseline nothing is flagged and the note says so."""
    base = div.get(BASELINE)
    if base is None or base < MIN_DIVERSITY:
        return [], NO_BASELINE
    out = []
    for lab, d in div.items():
        if lab == BASELINE or d is None or d >= COLLAPSE * base:
            continue
        if spread and BASELINE in spread and lab in spread and spread[lab] < spread[BASELINE] + DINO_GAP:
            continue
        out.append(lab)
    return out, ""


def recommend(labels, summary, collapsed, checked=True):
    """(label or None, text): the earliest non-collapsed checkpoint whose identity mean is at least the baseline's +
    MIN_GAIN. Without identity scores there is no honest pick. `checked` is False when collapse could not be judged."""
    cks = [l for l in labels if l != BASELINE]
    if BASELINE not in summary or not any(l in summary for l in cks):
        text = "no identity scores, so no recommendation: look at the grid"
        bad = [c for c in cks if c in collapsed]
        left = [c for c in cks if c not in collapsed]
        if not checked:
            return None, text
        text += (f". Collapsed (every prompt gives nearly one picture): {', '.join(bad)}"
                 if bad else ". No checkpoint looks collapsed")
        if bad and left:
            text += f". Not collapsed: {', '.join(left)}"
        return None, text
    need = summary[BASELINE][0] + MIN_GAIN
    for lab in cks:
        if lab in summary and lab not in collapsed and summary[lab][0] >= need:
            return lab, f"recommended: {lab} (earliest checkpoint that holds the subject and still follows the prompts)"
    if cks and all(c in collapsed for c in cks):
        return None, NO_PICK
    return None, NOT_YET


def describe(labels, summary, div, collapsed, spread=None, uniform=()):
    """One line per label: identity mean and lowest, diversity, and 'collapsed' (or, for a style LoRA, the advisory
    'looks uniform')."""
    lines = []
    for lab in labels:
        bits = []
        if lab in summary:
            bits.append(f"identity mean {summary[lab][0]:.2f}, lowest {summary[lab][1]:.2f}")
        if div.get(lab) is not None:
            bits.append(f"diversity {div[lab]:.2f}")
        if spread and lab in spread:
            bits.append(f"DINO similarity among its own images {spread[lab]:.2f}")
        if lab in collapsed:
            bits.append("collapsed (every prompt gives nearly the same picture)")
        elif lab in uniform:
            bits.append(STYLE_NOTE)
        lines.append(f"{lab}: " + "; ".join(bits or ["no images"]))
    return lines


def pick_warning(cfg, name, step):
    """A warning when the checkpoint `pick` just chose was flagged collapsed by the eval of this training run, else
    None. An eval.json from older code, from another run, or not a JSON object gives no warning."""
    state = _previous(eval_dir(cfg, name) / STATE_FILE)
    if not isinstance(state, dict):
        return None
    try:
        lora = registry.load(name, _models_dir(cfg))
    except registry.LoraError:
        return None
    if state.get("created") != lora.created:
        return None
    flagged = set(state.get("collapsed") or [])
    text = str(step).strip().lower()
    labels = set()
    if text == "final":
        labels.add("final")
    elif text.isdigit():
        labels.add(f"step{int(text)}")
        if int(text) == (lora.trained or {}).get("steps"):
            labels.add("final")  # the last step is the final file
    hit = sorted(labels & flagged)
    if not hit:
        return None
    return (f"warning: {hit[0]} was flagged collapsed by the last eval (its images barely change with the prompt, "
            f"whatever its identity score); picked anyway")


# ------------------------------------------------------------ eval
def _previous(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run(cfg, name, strength=None, run_batch=None, embed=None, build_review=None, subset=None, prompts=None):
    """Render the grid and write the review page. run_batch(jobs_path, out_root, manifest_path, resume=...) is
    comfy.run_batch_file. Returns {"jobs", "labels", "done", "failed", "html", "scores", "notes"}."""
    strength = DEFAULT_STRENGTH if strength is None else float(strength)
    if not 0 < strength <= 2:
        raise EvalError(f"--strength must be between 0 and 2, got {strength}")
    if run_batch is None:
        raise EvalError("eval needs run_batch to render the grid")
    md = _models_dir(cfg)
    try:
        lora = registry.load(name, md)
    except registry.LoraError as e:
        raise EvalError(str(e)) from None
    try:
        class_tags = dataset.load_meta(cfg, name).get("class_tags") or []
    except dataset.DatasetError:
        class_tags = []
    refuse_if_training(cfg, name)
    custom = load_prompt_file(prompts) if prompts else None
    jobs, labels = build_jobs(lora, class_tags, strength, md, pick_triggers(cfg, lora, subset), custom)
    n_prompts = len(jobs) // len(labels)
    print(f"{len(jobs)} jobs ({n_prompts} prompts x {len(labels) - 1} checkpoints + baseline)")
    if len(jobs) > MANY_JOBS:
        print(f"warning: {len(jobs)} jobs is a lot of GPU time (over {MANY_JOBS})"
              + ("; limit an outfit to some triggers with --subset" if lora.kind == "outfit" else ""))
    out = eval_dir(cfg, name)
    out.mkdir(parents=True, exist_ok=True)
    jobs_path, manifest, state = out / "jobs.json", out / "manifest.json", out / STATE_FILE
    dataset._write_json(jobs_path, jobs)
    fresh = _previous(state).get("created") != lora.created  # another training run: nothing from before is reused
    if fresh:
        try:
            manifest.unlink()
        except FileNotFoundError:
            pass
    dataset._write_json(state, {"created": lora.created, "strength": strength, "labels": labels})
    res = run_batch(str(jobs_path), str(out), str(manifest), resume=not fresh)
    done_ids = batch.done_ids(str(manifest))
    done = [j["id"] for j in jobs if j["id"] in done_ids]
    failed = [j["id"] for j in jobs if j["id"] not in done_ids]

    byid = {a["id"]: a for a in batch.read_manifest(str(manifest))["assets"] if a.get("status") != "superseded"}
    images = {i: (byid[i]["code"], str(out / byid[i]["file"])) for i in done if i in byid}
    notes = []
    spread = {}
    summary, scores, note = similarity(cfg, name, images, embed, spread)
    if note:
        notes.append(note)
    div, counts = {}, {}
    for label in labels:
        paths = [p for l, p in images.values() if l == label]
        counts[label] = len(paths)
        d = diversity(paths)
        if d is not None:
            div[label] = d
    flagged, why = collapsed_labels(div, spread)
    if why:
        notes.append(why)
    elif len(set(counts.values())) > 1:
        notes.append("diversity compared over different prompt subsets (images per label: "
                     + ", ".join(f"{l} {n}" for l, n in counts.items()) + "); run lora eval again to fill the grid")
    style = lora.kind == "style"
    collapsed = [] if style else flagged  # for a style LoRA the flag is advisory: it never skips a checkpoint
    advice_pick, advice = recommend(labels, summary, collapsed, checked=not why)
    lines = describe(labels, summary, div, collapsed, spread, uniform=flagged if style else ())
    dataset._write_json(state, {"created": lora.created, "strength": strength, "labels": labels, "diversity": div,
                                "collapsed": collapsed, "uniform": flagged if style else [],
                                "recommended": advice_pick, "advice": advice})

    shown = {}
    for j in jobs:
        if j["id"] in done_ids:
            s = scores.get(j["id"])
            shown[j["id"]] = j["prompt"] + (f" | similarity {s:.2f}" if s is not None else "")
    groups = []
    for label in labels:
        title = "No LoRA (baseline)" if label == BASELINE else f"Checkpoint {label}"
        intro = next((l.split(": ", 1)[1] for l in lines if l.startswith(label + ": ")), "")
        groups.append([title, [label], intro])
    intro = (f"{name} at strength {strength:g}: the same prompts and seeds with no LoRA, then each saved checkpoint. "
             f"{advice.rstrip('.')}. Pick with: comfy lora pick {name} --step N|final")
    selection = out / "selection.json"
    dataset._write_json(selection, {"title": f"{name}: checkpoint grid", "intro": intro, "shown": shown,
                                    "groups": groups})
    html = out / "review.html"
    if shown:
        (build_review or _build_review)(str(manifest), str(selection), str(html))
    return {"jobs": len(jobs), "labels": labels, "done": done, "failed": failed, "html": str(html) if shown else None,
            "scores": summary, "notes": notes, "batch": res, "diversity": div, "collapsed": collapsed,
            "recommended": advice_pick, "advice": advice, "lines": lines}


def _build_review(manifest, selection, html):
    from lart_art import review
    return review.build(manifest, selection, html)


# ------------------------------------------------------------ pick
def _copy_over(src, dst):
    """Copy src to dst through a temporary file in dst's folder, so dst is never left half-written."""
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix=dst.name + ".", suffix=".tmp")
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def pick(cfg, name, step, strength=None):
    """Make checkpoint `step` (a number or "final") the LoRA's weights. Returns the saved Lora."""
    md = _models_dir(cfg)
    try:
        lora = registry.load(name, md)
    except registry.LoraError as e:
        raise EvalError(str(e)) from None
    if not lora.trained:
        raise EvalError(f"{name} was not trained here (it was registered from a file): there is no checkpoint to pick")
    refuse_if_training(cfg, name)
    if strength is not None and not 0 < float(strength) <= 2:
        raise EvalError(f"--strength must be between 0 and 2, got {strength}")
    d = registry.folder(name, md)
    main = d / f"{name}.safetensors"
    text = str(step).strip().lower()
    if text == "final":
        label = "final"
        picked_step = (lora.trained or {}).get("steps") or 0
    elif re.fullmatch(r"\d+", text) and int(text) > 0:
        label, picked_step = f"step{int(text)}", int(text)
    else:
        raise EvalError(f"--step is a saved step number or final, got '{step}'")
    last = (lora.trained or {}).get("steps")
    if label != "final" and picked_step == last and not (d / registry.step_file(name, picked_step)).is_file():
        label = "final"  # the last step is saved as <name>.safetensors only
    try:
        _, fn = registry.checkpoint_file(lora, label, md)
    except registry.LoraError as e:
        raise EvalError(str(e)) from None
    backup = d / registry.final_backup(name)
    previous = (lora.picked_step, lora.strength)
    try:
        if lora.picked_step is None and main.is_file():  # the first pick: keep the last step's weights reachable
            _copy_over(main, backup)
        # the registry is written before the main copy, so a crash never leaves a main that lora.json calls unpicked
        # (a later `pick final` would take that main for the last step's weights)
        lora.picked_step = picked_step
        if strength is not None:
            lora.strength = float(strength)
        registry.save(lora, md)
        src = d / fn
        if src != main:
            _copy_over(src, main)
    except PermissionError:
        lora.picked_step, lora.strength = previous
        registry.save(lora, md)
        raise EvalError(f"the LoRA file is in use (ComfyUI?); run comfy free and retry (comfy lora pick {name} "
                        f"--step {step})") from None
    except BaseException:
        lora.picked_step, lora.strength = previous
        registry.save(lora, md)
        raise
    return lora
