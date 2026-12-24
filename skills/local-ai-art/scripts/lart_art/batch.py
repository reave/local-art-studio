"""Batch image generation from a jobs file, with a manifest that several runners can share.

A jobs file is a JSON list of job dicts (see load_jobs). run() checks the licence of EVERY model the jobs use
before staging or submitting anything, stages each guide image once, builds every graph with lart_art.graphs,
then generates job by job. Each result is copied to <out_root>/<batch>/<id>.png and its entry is merged into the
manifest: re-read from disk, merge, atomic replace, so two runners writing different ids never lose each other.

This module never imports comfy: comfy.cmd_batch hands in submit, stage_input and the licence check, which is also
how the tests replace ComfyUI.
"""
import contextlib
import datetime
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid

from lart_art import graphs
from lart_art.lora import registry

ANIME_USES_DEFAULT = "noobai"
PAINT_DEFAULT = "sdxl_base"  # the commercial-safe checkpoint for paint / tabletop work
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_LOCK_STALE_S = 30  # a healthy holder keeps the lock for milliseconds
_LOCK_WAIT_S = 90  # longer than the stale threshold, so a crash's lock is always taken over before giving up


# ------------------------------------------------------------ jobs
def job_model(job, style_defaults):
    """The catalogue checkpoint a job uses: its own `model`; else style_defaults[use] from the profile; else
    sdxl_base for the paint and tabletop-* uses; else noobai (also when the job has no `use`)."""
    if job.get("model"):
        return job["model"]
    use = job.get("use")
    if use and (style_defaults or {}).get(use):
        return style_defaults[use]
    if use and (use == "paint" or use.startswith("tabletop-")):
        return PAINT_DEFAULT
    return ANIME_USES_DEFAULT


def _safe_name(value, what):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-empty text, got {value!r}")
    if _BAD_NAME.search(value) or value != value.strip() or value.endswith(".") or value in (".", ".."):
        raise ValueError(f"{what} '{value}' is not usable as a file name (no \\ / : * ? \" < > | and no "
                         f"leading/trailing space or trailing dot)")
    return value


def _paths_of(job):
    """Every guide image a job reads, in a stable order."""
    out = []
    if job.get("pose"):
        out.append(job["pose"])
    out += [c["image"] for c in job.get("controls") or []]
    init = job.get("init")
    if init:
        out += list(init) if isinstance(init, list) else [init]
    if job.get("mask"):
        out.append(job["mask"])
    return out


def _validate_job(job, where):
    if not isinstance(job, dict):
        raise ValueError(f"{where}: a job must be an object, got {type(job).__name__}")
    _safe_name(job.get("id"), f"{where}: id")
    jid = job["id"]
    if not isinstance(job.get("prompt"), str) or not job["prompt"].strip():
        raise ValueError(f"job '{jid}' has no prompt")
    if "batch" in job:
        _safe_name(job["batch"], f"job '{jid}': batch")
    size = job.get("size", [1024, 1024])
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or any(not isinstance(v, int) or isinstance(v, bool) or v < 64 or v % 8 for v in size)):
        raise ValueError(f"job '{jid}': size must be [width, height], whole numbers of at least 64 and a "
                         f"multiple of 8, got {size!r}")
    init = job.get("init")
    if isinstance(init, list) and not 1 <= len(init) <= 2:
        raise ValueError(f"job '{jid}': init is one image or a list of two to blend, got {len(init)}")
    if job.get("mask") and not init:
        raise ValueError(f"job '{jid}': a mask needs an init image (the mask says which part of it to repaint)")
    for c in job.get("controls") or []:
        if not isinstance(c, dict) or not c.get("model") or not c.get("image"):
            raise ValueError(f"job '{jid}': each controls item needs a model and an image, got {c!r}")
    parents = job.get("parents")
    if parents is not None and not isinstance(parents, list):
        raise ValueError(f"job '{jid}': parents must be a list of ids")
    loras = job.get("loras")
    if loras is not None:
        if not isinstance(loras, list):
            raise ValueError(f"job '{jid}': loras must be a list of {{name, strength}} items")
        for item in loras:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
                raise ValueError(f"job '{jid}': each loras item needs a name (a registered LoRA), got {item!r}")
            st = item.get("strength")
            if st is not None and (isinstance(st, bool) or not isinstance(st, (int, float))):
                raise ValueError(f"job '{jid}': a LoRA strength must be a number, got {st!r}")
    for key in ("no_trigger", "commercial"):
        if job.get(key) is not None and not isinstance(job[key], bool):
            raise ValueError(f"job '{jid}': {key} must be true or false, got {job[key]!r}")


def load_jobs(path):
    """Read and validate a jobs file. Raises ValueError (duplicate id, missing prompt, bad size, mask without
    init, an id that can't be a file name). Relative guide paths are resolved against the jobs file's folder."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            jobs = json.load(f)
    except FileNotFoundError:
        raise ValueError(f"jobs file not found: {path}") from None
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from None
    if not isinstance(jobs, list) or not jobs:
        raise ValueError(f"{path} must hold a non-empty JSON list of jobs")
    base = os.path.dirname(os.path.abspath(path))

    def resolve(p):
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))

    seen = {}  # casefolded id -> id: Windows file names ignore case, so Hero and hero would be one file
    for i, job in enumerate(jobs):
        _validate_job(job, f"job #{i + 1}")
        key = job["id"].casefold()
        if job["id"] == seen.get(key):
            raise ValueError(f"duplicate job id '{job['id']}'")
        if key in seen:
            raise ValueError(f"job ids '{seen[key]}' and '{job['id']}' differ only by case: on Windows they would "
                             "be the same file; rename one")
        seen[key] = job["id"]
        for key in ("pose", "mask"):
            if job.get(key):
                job[key] = resolve(job[key])
        if job.get("init"):
            job["init"] = [resolve(p) for p in job["init"]] if isinstance(job["init"], list) else resolve(job["init"])
        for c in job.get("controls") or []:
            c["image"] = resolve(c["image"])
    return jobs


# ------------------------------------------------------------ manifest
def _rel(path, base):
    """`path` relative to the folder `base`, with forward slashes; an absolute path when they share no root."""
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:  # another drive
        return os.path.abspath(path).replace(os.sep, "/")


def read_manifest(path):
    if not os.path.exists(path):
        return {"assets": []}
    with open(path, encoding="utf-8-sig") as f:
        m = json.load(f)
    if not isinstance(m, dict) or not isinstance(m.get("assets"), list):
        raise ValueError(f"{path} is not a batch manifest (expected an object with an 'assets' list)")
    return m


def _write_atomic(path, data):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _take_over_if_stale(lock):
    """Remove a lock older than _LOCK_STALE_S. The lock is first renamed to a unique name: only one waiter's
    rename can succeed, so two waiters never both take it over. If the renamed file turns out to be fresh (another
    waiter replaced the stale lock between our check and our rename), put it back."""
    try:
        if time.time() - os.path.getmtime(lock) <= _LOCK_STALE_S:
            return
        mine = f"{lock}.stale.{uuid.uuid4().hex}"
        os.rename(lock, mine)
    except OSError:
        return  # it vanished, or another waiter won the rename
    try:
        if time.time() - os.path.getmtime(mine) > _LOCK_STALE_S:
            os.unlink(mine)
        else:
            os.rename(mine, lock)  # a fresh lock: hand it back (fails harmlessly if a newer one exists)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(mine)


@contextlib.contextmanager
def _locked(manifest_path):
    """A lock file beside the manifest, so two runners don't read-merge-write at the same instant. A lock left by
    a crashed run (older than _LOCK_STALE_S) is taken over."""
    lock = manifest_path + ".lock"
    os.makedirs(os.path.dirname(os.path.abspath(lock)), exist_ok=True)
    deadline = time.time() + _LOCK_WAIT_S
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            _take_over_if_stale(lock)
            if time.time() > deadline:
                raise TimeoutError(f"{lock} has been held for {_LOCK_WAIT_S}s; delete it if no batch is running")
            time.sleep(0.05)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.unlink(lock)


def update_manifest(path, change):
    """Re-read the manifest from disk, call change(manifest_dict), atomically replace it. Entries other runners
    wrote since this run started are therefore kept. Returns whatever change() returns."""
    with _locked(path):
        m = read_manifest(path)
        result = change(m)
        _write_atomic(path, m)
        return result


def _unique(taken, name, sep="~"):
    """name, or name~2, name~3 ... until it is not in `taken`."""
    if name not in taken:
        return name
    n = 2
    while f"{name}{sep}{n}" in taken:
        n += 1
    return f"{name}{sep}{n}"


def _commit(manifest_path, entry, produced, dst):
    """Supersede an earlier non-superseded entry of the same id, copy the new image into place, add the entry."""
    base = os.path.dirname(os.path.abspath(manifest_path))

    def change(m):
        assets = m["assets"]
        old = next((a for a in assets if a.get("id") == entry["id"] and a.get("status") != "superseded"), None)
        if old:
            old_id = _unique({a.get("id") for a in assets}, f"{entry['id']}~s{old.get('seed')}")
            old_path = os.path.normpath(os.path.join(base, old["file"]))
            if os.path.isfile(old_path):
                stem, ext = os.path.splitext(old_path)
                new_old = f"{stem}~s{old.get('seed')}{ext}"
                n = 2
                while os.path.exists(new_old):
                    new_old = f"{stem}~s{old.get('seed')}~{n}{ext}"
                    n += 1
                os.replace(old_path, new_old)
                old["file"] = _rel(new_old, base)
            old["status"], old["id"] = "superseded", old_id
            entry["supersedes"] = old_id
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(produced, dst)
        assets.append(entry)

    update_manifest(manifest_path, change)


def done_ids(manifest_path):
    """Ids with a non-superseded entry whose file still exists (what --resume skips)."""
    base = os.path.dirname(os.path.abspath(manifest_path))
    return {a["id"] for a in read_manifest(manifest_path)["assets"]
            if a.get("status") != "superseded" and a.get("file")
            and os.path.isfile(os.path.normpath(os.path.join(base, a["file"])))}


# ------------------------------------------------------------ run
def _model_ids(job, model):
    ids = [model]
    if job.get("pose"):
        ids.append("cn_openpose")
    ids += [c["model"] for c in job.get("controls") or []]
    return ids


def _control_type(model_id):
    return model_id[3:] if model_id.startswith("cn_") else model_id


def _check_all_licenses(job_models, check_license):
    """Check every model id; name every unaccepted one, then exit 5. check_license(model_id) is
    comfy.require_license bound to the profile: it prints its message and exits 5 for a model that needs the
    user's OK."""
    refused = []
    for mid in job_models:
        try:
            check_license(mid)
        except SystemExit as e:
            if e.code != 5:
                raise
            refused.append(mid)
    if refused:
        print(f"batch stopped before anything was staged or submitted: {len(refused)} model(s) need the user's OK "
              f"({', '.join(refused)}). Ask the user, then run comfy license accept <id> for each they agree to.",
              file=sys.stderr)
        sys.exit(5)


def _job_loras(job, model, catalogue, warned):
    """[(Lora, strength)] for a job's `loras`, in order. ValueError (registry.LoraError) for a LoRA that is unknown
    or doesn't fit the job's model (not SDXL family). A base-mismatch warning is printed once per LoRA and model."""
    out = []
    for item in job.get("loras") or []:
        try:
            lora = registry.load_spec(item["name"])
            warning = registry.check_use(lora, model, catalogue)
        except registry.LoraError as e:
            raise ValueError(f"job '{job['id']}': {e}") from None
        if warning and warning not in warned:
            warned.add(warning)
            print(warning, file=sys.stderr)
        out.append((lora, float(item["strength"]) if item.get("strength") is not None else lora.strength))
    return out


def is_commercial(job):
    """An explicit `commercial` always wins; else tabletop-* uses are commercial (brief-format default)."""
    if job.get("commercial") is not None:  # null counts as not given
        return bool(job["commercial"])
    return str(job.get("use") or "").startswith("tabletop-")


def _check_commercial(todo, models, job_loras, catalogue):
    """A commercial job may only use a checkpoint and LoRAs whose commercial_output is yes: name every refusal,
    exit 5. A job is
    commercial when it says so (`commercial`, either way); with no `commercial` key, when its `use` is tabletop-*."""
    registry.check_commercial(
        [(f"job '{j['id']}' is marked commercial", lo) for j, loras in zip(todo, job_loras) if is_commercial(j)
         for lo, _ in loras], "batch", "take commercial off those jobs",
        [(f"job '{j['id']}' is marked commercial", m) for j, m in zip(todo, models) if is_commercial(j)], catalogue)


def _graph_for(job, model, guide, catalogue, loras=()):
    controls = []
    if job.get("pose"):
        controls.append({"model": "cn_openpose", "image": guide[job["pose"]],
                         "strength": job.get("cn_strength", 0.8), "end": job.get("cn_end", 0.6)})
    for c in job.get("controls") or []:
        item = {"model": c["model"], "image": guide[c["image"]], "strength": c.get("strength", 0.6),
                "end": c.get("end", 0.6)}
        if c.get("type"):
            item["type"] = c["type"]
        controls.append(item)
    init = job.get("init")
    srcs = (init if isinstance(init, list) else [init]) if init else []
    hires = job.get("hires", 1.5)
    prompt = registry.apply_triggers(job["prompt"], [lo for lo, _ in loras], job.get("no_trigger", False))
    return graphs.build_image(
        model, prompt, job.get("negative", ""), tuple(job.get("size", [1024, 1024])), job.get("seed", 0),
        init=guide[srcs[0]] if srcs else None, denoise=job.get("denoise", 0.55) if srcs else 1.0,
        init2=guide[srcs[1]] if len(srcs) > 1 else None, blend=job.get("blend", 0.5),
        mask=guide[job["mask"]] if job.get("mask") else None, controls=controls,
        hires=float(hires) if hires and hires > 1 else 0.0, hires_denoise=job.get("hires_denoise", 0.4),
        steps=job.get("steps"), cfg=job.get("cfg"), catalogue=catalogue, filename_prefix="claude/batch",
        loras=[{"name": lo.name, "strength": st, **({"file": lo.checkpoint_file} if lo.checkpoint else {})}
               for lo, st in loras])


def _saved_size(path, job):
    """[width, height] of the image ComfyUI saved (after the hi-res pass, not the job's canvas size). If the file
    can't be read, the canvas times the hi-res factor."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return list(im.size)
    except (ImportError, OSError):
        w, h = job.get("size", [1024, 1024])
        hires = job.get("hires", 1.5)
        k = float(hires) if hires and hires > 1 else 1.0
        return [round(w * k), round(h * k)]


def _entry(job, model, size, rel_file, base, loras=()):
    def guide(p):
        return _rel(p, base)

    cns = []
    if job.get("pose"):
        cns.append({"type": "openpose", "model": "cn_openpose", "guide": guide(job["pose"]),
                    "strength": job.get("cn_strength", 0.8), "end": job.get("cn_end", 0.6)})
    for c in job.get("controls") or []:
        cns.append({"type": c.get("type") or _control_type(c["model"]), "model": c["model"],
                    "guide": guide(c["image"]), "strength": c.get("strength", 0.6), "end": c.get("end", 0.6)})
    init = job.get("init")
    srcs = (init if isinstance(init, list) else [init]) if init else []
    hires = job.get("hires", 1.5)
    entry = {
        "id": job["id"], "batch": job.get("batch", "batch"), "code": job.get("code", job["id"]),
        "prompt": job["prompt"], "negative": job.get("negative", ""), "seed": job.get("seed", 0), "model": model,
        "controlnets": cns,
        "img2img": ({"init": [guide(p) for p in srcs], "denoise": job.get("denoise", 0.55),
                     "blend": job.get("blend", 0.5), "mask": guide(job["mask"]) if job.get("mask") else None}
                    if srcs else None),
        "parents": job.get("parents"),
        "hires": {"scale": hires, "denoise": job.get("hires_denoise", 0.4)},
        "size": list(size), "file": rel_file,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "status": "candidate", "supersedes": None,
    }
    if loras:
        entry["loras"] = [{"name": lo.name, "strength": st, **({"checkpoint": lo.checkpoint} if lo.checkpoint else {})}
                          for lo, st in loras]
    return entry


def check_paths(out_root, manifest_path):
    """--out is a folder and --manifest a file: say so before any work. Raises ValueError."""
    if os.path.isfile(out_root):
        raise ValueError(f"--out must be a folder, not a file: {out_root}")
    if os.path.isdir(manifest_path):
        raise ValueError(f"--manifest must be a file such as assets.json, not a folder: {manifest_path}")
    if os.path.splitext(manifest_path)[1].lower() != ".json":
        raise ValueError(f"--manifest must be a .json file, got: {manifest_path}")


def check_licenses(todo, catalogue, check_license, style_defaults=None):
    """The checks `run` makes before it stages or submits anything: unknown model ids, a ControlNet type on a
    non-union model, restricted checkpoints and LoRAs in commercial jobs, then the licence of every model (exit 5 when one is open).
    Callers that do work before `run` (the pose sheet's cut-out) call this first. Returns (models, job_loras)."""
    models = [job_model(j, style_defaults) for j in todo]
    for j, m in zip(todo, models):  # unknown ids fail with a clear message before the licence prompt
        graphs.entry(catalogue, m, "checkpoint")
        for c in j.get("controls") or []:
            graphs.entry(catalogue, c["model"], "controlnet")
            if c.get("type") and c["model"] not in graphs.UNION_MODEL_IDS:
                raise ValueError(f"job '{j['id']}': a ControlNet type only applies to the union model, "
                                 f"not '{c['model']}'")
    warned = set()
    job_loras = [_job_loras(j, m, catalogue, warned) for j, m in zip(todo, models)]
    _check_commercial(todo, models, job_loras, catalogue)  # before the licence prompt
    all_models = list(dict.fromkeys(
        [mid for j, m in zip(todo, models) for mid in _model_ids(j, m)]
        + [mid for loras in job_loras for lo, _ in loras for mid in registry.license_ids(lo, catalogue)]))
    _check_all_licenses(all_models, check_license)
    return models, job_loras


def run(jobs, out_root, manifest_path, only=None, resume=False, front=False, submit=None, stage_input=None,
        check_license=None, check_workflow=None, catalogue=None, style_defaults=None, ready=None):
    """Generate `jobs` into out_root/<batch>/<id>.png and merge their entries into the manifest.

    only: job codes to run (None = all). resume: skip ids already done with their file present. front: queue at
    the front. submit(wf, out_dir, label, front=...) -> [paths] and stage_input(path) -> name are comfy's;
    check_license(model_id) is comfy.require_license for the profile; check_workflow(wf) is
    comfy.check_workflow_licenses (optional); ready() runs once the licences are settled, before the
    first guide is staged (comfy.require_up). Returns {"done", "skipped", "failed"} id lists. Licences are checked for the jobs that will run
    (after only/resume), not for skipped ones. Exits 5 (naming
    every model) before staging or submitting anything when a model needs the user's OK; a job that fails
    in ComfyUI is reported and the rest still run (the final exit code is then 1); when ready() then says ComfyUI is
    gone, the run stops and the jobs not started count as failed.
    Raises ValueError for a bad job, path or catalogue id."""
    if not (submit and stage_input and check_license and catalogue is not None):
        raise TypeError("run() needs submit, stage_input, check_license and catalogue")
    check_paths(out_root, manifest_path)
    todo = [j for j in jobs if only is None or j.get("code", j["id"]) in set(only)]
    if only is not None and not todo:
        raise ValueError(f"no job has code {', '.join(only)}")
    skipped = []
    if resume:
        have = done_ids(manifest_path)
        skipped = [j["id"] for j in todo if j["id"] in have]
        todo = [j for j in todo if j["id"] not in have]

    models, job_loras = check_licenses(todo, catalogue, check_license, style_defaults)  # before staging or submitting

    if ready:
        ready()
    for j in todo:
        for p in _paths_of(j):
            if not os.path.isfile(p):
                raise ValueError(f"job '{j['id']}': guide image not found: {p}")
    guide = {}
    for j in todo:
        for p in _paths_of(j):
            if p not in guide:
                guide[p] = stage_input(p)
    wfs = []
    for j, m, loras in zip(todo, models, job_loras):
        wf = _graph_for(j, m, guide, catalogue, loras)
        if check_workflow:
            check_workflow(wf)
        wfs.append(wf)

    base = os.path.dirname(os.path.abspath(manifest_path))
    done, failed = [], []
    with tempfile.TemporaryDirectory(prefix="lart-batch-") as work:
        for n, (j, m, wf, loras) in enumerate(zip(todo, models, wfs, job_loras), 1):
            label = f"j{n}"
            t0 = time.time()
            try:
                kw = {"front": True} if front else {}
                with contextlib.redirect_stdout(io.StringIO()):  # submit's `output` lines name temporary copies
                    outs = [p for p in submit(wf, work, label, **kw)
                            if p.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
            except SystemExit as e:
                print(f"FAILED {j['id']}: {e.code}", file=sys.stderr)
                failed.append(j["id"])
                if ready and n < len(todo):
                    try:
                        ready()
                    except SystemExit as down:  # ComfyUI is gone: every later job would fail the same way
                        rest = [x["id"] for x in todo[n:]]
                        failed += rest
                        print(f"batch stopped: {down.code}. {len(rest)} job(s) not started; run the same command "
                              "with --resume once ComfyUI is up", file=sys.stderr)
                        break
                continue
            if not outs:
                print(f"FAILED {j['id']}: ComfyUI returned no image", file=sys.stderr)
                failed.append(j["id"])
                continue
            dst = os.path.join(out_root, j.get("batch", "batch"), j["id"] + ".png")
            entry = _entry(j, m, _saved_size(outs[-1], j), _rel(dst, base), base, loras)
            _commit(manifest_path, entry, outs[-1], dst)
            done.append(j["id"])
            print(f"{len(done) + len(failed)}/{len(todo)} {j['id']} {time.time() - t0:.0f}s", flush=True)
            print("output", dst, flush=True)
    return {"done": done, "skipped": skipped, "failed": failed}
