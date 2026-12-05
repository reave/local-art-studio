"""Resumable LoRA training: `lora train`, `lora stop`, `lora status`.

The checks that gate a run (approval, tier, licence, games, the ComfyUI queue, the trainer install) live in
comfy.py's `_lora_train`, which owns the exit codes. This module does the work after they pass:

    run()      regenerate the TOML pair, decide fresh or resume (plan), launch accelerate/sdxl_train_network.py from
               the sd-scripts folder, log to datasets/<name>/train.log, record the PID in datasets/<name>/train.pid,
               then append timing.jsonl and write lora.json (picked_step null)
    detach()   start the same command through scripts/Train-Lora.ps1 in a fresh process (Start-Process)
    stop()     kill the recorded process tree and keep the newest state
    states()   what `lora status` prints

Fresh or resume. sd-scripts' states hold no dataset information, and every finished run also saves a final
`<name>-state` at the last step, which cannot be resumed (train_network.py asserts max_train_steps > the state's step).
So each run writes a record of its own, `<out>/<name>-run.json`: {dataset_hash, base, settings_digest, status,
started, offset}. A run resumes only when that record matches the dataset's current hash, its base and its settings
(gradient checkpointing aside), is not finished, there is no `<name>-state`, and the newest step state is before the
last step. Anything else is a fresh run: every state, step file, `-final` copy and old record goes first, while
<name>.safetensors and lora.json stay (the old pick keeps working until the new run succeeds; success then resets
picked_step to null). The same set and settings as the finished lora.json are refused: there is nothing to train.
A finished run deletes its states (they cannot be resumed, and are about 2 GB). A state whose save was cut off (a
stop or a crash while accelerate wrote it: train_state.json comes first, random_states_0.pkl last) is never resumed:
the newest complete one is, with a warning naming the skipped folder, and the cut-off one is deleted before a run.

Step numbers after a resume. sd-scripts v0.12.3 restarts its own step counter at 0 on --resume (it only skips whole
epochs, train_network.py:1466-1473; --skip_until_initial_step sets the counter to the state's step modulo an epoch,
1514-1518, so it does not help), and it names checkpoints and states by that counter (1671-1686). So a resumed run
writes into a folder of its own, `<out>/.resume-stepNNNNNNNN` (NNNNNNNN = the real step it resumed from), and
afterwards each file moves into the LoRA's folder under its real step (offset + its own step); each state's
train_state.json gets the real step too, so the next resume starts from the right epoch. A folder left by a killed
process is finished the same way at the start of the next run. `lora status` adds the offset to the logged step.

Every subprocess goes through a small hook (_spawn, _run_launcher, _tasklist, _taskkill) so tests patch them.
"""
import csv
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from lart_art.lora import captions, config, dataset, registry, trainer
from lart_art.lora.dataset import DatasetError

PID_FILE, LOG_FILE, TIMING_FILE = "train.pid", "train.log", "timing.jsonl"
ACCELERATE = ["-m", "accelerate.commands.launch", "--num_cpu_threads_per_process", "4", "--mixed_precision", "bf16"]
SETTINGS_KEYS = ("learning_rate", "unet_lr", "network_dim", "network_alpha", "optimizer_type", "lr_scheduler",
                 "max_train_steps", "gradient_checkpointing", "mixed_precision", "seed")
_STEP_RE = re.compile(r"steps:\s*\d+%\|[^|]*\|\s*(\d+)/(\d+)")


class TrainError(RuntimeError):
    """The trainer ran and failed (comfy turns it into exit 1)."""


# ------------------------------------------------------------ files
def pid_file(cfg, name):
    return dataset.folder(cfg, name) / PID_FILE


def log_file(cfg, name):
    return dataset.folder(cfg, name) / LOG_FILE


def output_dir(cfg, name):
    return registry.folder(name, config._models_dir(cfg))


RUN_SUFFIX = "-run.json"
RESUME_PREFIX = ".resume-step"  # <out>/.resume-stepNNNNNNNN: the own output folder of a run resumed from step N


def _entries(folder):
    try:
        return sorted(Path(folder).iterdir())
    except OSError:
        return []


def step_states(out_dir, name):
    """[(step, folder)] of the `<name>-stepNNNNNNNN-state` folders in the LoRA's folder, oldest first."""
    rx = re.compile(rf"{re.escape(name)}-step(\d{{8}})-state", re.IGNORECASE)
    out = [(int(m.group(1)), d) for d in _entries(out_dir) for m in [rx.fullmatch(d.name)] if m and d.is_dir()]
    return sorted(out)


# What a state needs for --resume. accelerate 1.15's save_state makes the folder, sd-scripts' save hook writes
# train_state.json, then the model, optimizer and scheduler follow and random_states_0.pkl comes last
# (accelerator.py save_state, checkpointing.py save_accelerator_state). A stop or a crash in between leaves a folder
# that load_state cannot read, so every resume from it would fail.
STATE_FILES = ("train_state.json", "model.safetensors", "optimizer.bin", "scheduler.bin", "random_states_0.pkl")


def state_missing(state):
    """The files a state folder lacks (missing or empty), in save order; [] for a complete state."""
    out = []
    for f in STATE_FILES:
        try:
            if (Path(state) / f).stat().st_size > 0:
                continue
        except OSError:
            pass
        out.append(f)
    return out


def _incomplete_text(state, missing):
    return f"{state} is incomplete (no {', '.join(missing)}): its save was cut off by a stop or a crash"


def newest_state(out_dir, name, warn=False, below=None):
    """The newest complete step state (after a resume the names are real steps), or None. A state whose save was cut
    off (state_missing) is skipped, with a warning naming it when `warn`. With `below`, a state at that step or later
    is skipped too (sd-scripts refuses to resume from one: a run that died between its last state and its final save
    resumes from the one before). The final `<name>-state` is never one: it is saved at the last step and cannot be
    resumed."""
    for _, d in reversed(step_states(out_dir, name)):
        missing = state_missing(d)
        if missing:
            if warn:
                print(f"warning: {_incomplete_text(d, missing)}, so it is skipped", file=sys.stderr)
            continue
        if below is not None:
            s = state_step(d)
            if s is None or s >= below:
                continue
        return d
    return None


def final_state(out_dir, name):
    return Path(out_dir) / f"{name}-state"


def state_step(state):
    """current_step from a state's train_state.json (what sd-scripts resumes from), or None."""
    try:
        step = json.loads((Path(state) / "train_state.json").read_text(encoding="utf-8"))["current_step"]
        return int(step)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _set_state_step(state, step):
    f = Path(state) / "train_state.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    data["current_step"] = int(step)
    f.write_text(json.dumps(data), encoding="utf-8")


def run_file(out_dir, name):
    return Path(out_dir) / f"{name}{RUN_SUFFIX}"


def read_run(out_dir, name):
    """This tool's record of the LoRA's last training run, or None."""
    try:
        rec = json.loads(run_file(out_dir, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def _write_run(out_dir, name, rec):
    path = run_file(out_dir, name)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def retrain_pending(lora, rec):
    """True when `rec` (read_run) is of a run that has not finished and did not write `lora` (the registered
    lora.json, or None): a retrain of a changed set or changed settings, still going, stopped or crashed. Its fresh
    start deleted the old run's checkpoints, so the step files in the folder are its own. A record whose run did
    write that lora.json (it died before marking itself finished) is not one."""
    return rec is not None and rec.get("status") != "finished" and not (
        lora is not None and lora.dataset_hash == rec.get("dataset_hash")
        and settings_digest((lora.trained or {}).get("settings")) == rec.get("settings_digest"))


def settings_digest(settings):
    """sha256 of the training settings that change the result: all of SETTINGS_KEYS but gradient checkpointing
    (it trades memory for speed; the same run can take either on another card)."""
    keep = {k: v for k, v in (settings or {}).items() if k != "gradient_checkpointing"}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode("utf-8")).hexdigest()


def _remove(path):
    """Delete a file or folder. A file another program holds (ComfyUI with a checkpoint loaded) is left, with a
    warning that names it."""
    path = Path(path)
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        where = getattr(e, "filename", None) or path
        print(f"warning: could not delete {where} ({e.strerror or e}): another program may have it open "
              "(ComfyUI: run comfy free), so it was left", file=sys.stderr)


def _resume_dirs(out_dir):
    """[(offset, folder)] of the resumed runs' own output folders."""
    rx = re.compile(rf"{re.escape(RESUME_PREFIX)}(\d{{8}})")
    return sorted((int(m.group(1)), d) for d in _entries(out_dir) for m in [rx.fullmatch(d.name)] if m and d.is_dir())


def _adopt(out_dir, name, run_dir, offset):
    """Move a resumed run's checkpoints and step states from its own folder into the LoRA's folder under their real
    step (offset + the step sd-scripts counted from 0), and write the real step into each state's train_state.json.
    A file of the same real step already there is replaced (the newer run continued from before it). Returns False
    when a file could not be moved: the caller then keeps run_dir, so the next run's _recover moves it again."""
    rx = re.compile(rf"{re.escape(name)}-step(\d{{8}})(\.safetensors|-state)", re.IGNORECASE)
    ok = True
    for p in _entries(run_dir):
        m = rx.fullmatch(p.name)
        if not m:
            continue
        real = offset + int(m.group(1))
        dst = Path(out_dir) / f"{name}-step{real:08d}{m.group(2)}"
        if m.group(2) == "-state":
            if not p.is_dir():
                continue
            _set_state_step(p, real)
        if dst.exists():
            _remove(dst)
        try:
            os.replace(p, dst)
        except OSError as e:
            ok = False
            print(f"warning: could not move {p} to {dst} ({e.strerror or e}): another program may have it open "
                  f"(ComfyUI: run comfy free). {run_dir} is kept with it, and the next comfy lora train {name} moves "
                  "it again", file=sys.stderr)
    return ok


def _prune_states(out_dir, name, keep):
    """Delete the incomplete step states (a cut-off save: nothing can resume from one), then keep the step states
    sd-scripts would keep (save_last_n_steps_state): within `keep` steps (the config's save_last_n_steps_state) of the newest complete one. Only called
    with no trainer running."""
    states = []
    for step, d in step_states(out_dir, name):
        missing = state_missing(d)
        if missing:
            print(f"note: removing {_incomplete_text(d, missing)}", file=sys.stderr)
            _remove(d)
        else:
            states.append((step, d))
    if states:
        for step, d in states:
            if step < states[-1][0] - keep:
                _remove(d)


def _recover(out_dir, name, keep):
    """Finish what a killed process left: rename the files in every .resume-step folder to their real steps. A final
    <name>.safetensors in there was never registered and goes with the folder; the next run then resumes from the
    newest step state (at most one save interval of training is repeated)."""
    for offset, d in _resume_dirs(out_dir):
        if _adopt(out_dir, name, d, offset):
            _remove(d)
    _prune_states(out_dir, name, keep)


def _fresh(out_dir, name):
    """Before a fresh run: every state, step file, -final copy, resume folder and old run record goes. The LoRA's
    <name>.safetensors and lora.json stay: an earlier pick keeps working until the new run succeeds."""
    for d in _entries(out_dir):
        if d.is_dir() and (d.name.endswith("-state") or d.name.startswith(RESUME_PREFIX)):
            _remove(d)
    for p in list(Path(out_dir).glob(f"{name}-step????????.safetensors")) + [
            Path(out_dir) / registry.final_backup(name), run_file(out_dir, name)]:
        _remove(p)


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _log(path, text):
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(f"{_now()} {text}\n")


# ------------------------------------------------------------ processes (hooks for tests)
def _tasklist(*extra):
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH", *extra], capture_output=True, text=True, timeout=30)
    return list(csv.reader(io.StringIO(r.stdout or "")))


def running_processes():
    """Lower-cased image names of the running processes ({} when the list can't be read)."""
    try:
        return {row[0].lower() for row in _tasklist() if row}
    except (OSError, subprocess.SubprocessError):
        return set()


def games_running(cfg):
    """The profile's `games` (process names) that are running now, as the profile spells them."""
    games = [str(g) for g in (cfg.get("games") or []) if str(g).strip()]
    if not games:
        return []
    running = {n.lower() for n in running_processes()}
    return [g for g in games if g.lower() in running]


def process_identity(pid):
    """(creation time as a FILETIME int, lower-cased image name) of a live process, or None when there is none.
    ctypes GetProcessTimes / QueryFullProcessImageNameW: no new dependencies."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        code = wintypes.DWORD()
        if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:  # STILL_ACTIVE
            return None
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        image = os.path.basename(buf.value).lower() if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime, image
    finally:
        k.CloseHandle(h)


def make_record(pid, **extra):
    """A record of a live process: pid plus the creation time and image name that tell it from a recycled PID."""
    ident = process_identity(pid)
    return {"pid": int(pid), "created": ident[0] if ident else None, "image": ident[1] if ident else None, **extra}


def read_record(path):
    """The record in a train.pid / train.lock file, or None (missing, unreadable, or an old bare-PID file)."""
    try:
        rec = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        return rec if isinstance(rec, dict) and int(rec["pid"]) > 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_record(path, rec):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rec), encoding="utf-8")


def record_live(rec):
    """True only when the recorded PID is a live process with the recorded creation time and image name. A PID the
    system has since given to another program does not match, so the record is stale and nothing may kill it."""
    if not rec or not rec.get("created") or not rec.get("image"):
        return False
    ident = process_identity(rec["pid"])
    return ident is not None and ident[0] == rec["created"] and ident[1] == str(rec["image"]).lower()


def _unlink(path):
    try:
        Path(path).unlink()
    except OSError:
        pass


WRAPPER_ENV = "LART_TRAIN_WRAPPER_PID"


def _is_self(pid):
    """This process, or the Train-Lora.ps1 wrapper that started it (it passes its PID in LART_TRAIN_WRAPPER_PID)."""
    return pid in (os.getpid(), int(os.environ.get(WRAPPER_ENV) or 0))


def _taskkill(pid):
    subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, text=True, timeout=60)


def _spawn(argv, env, cwd, log):
    """Start the trainer with stdout and stderr appended to `log`. Returns the Popen."""
    with open(log, "ab") as out:
        return subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT)


def _run_launcher(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.stdout:
        print(r.stdout.strip())
    if r.returncode and r.stderr:
        print(r.stderr.strip(), file=sys.stderr)
    return r.returncode


def live_record(cfg, name):
    """The live training record of a dataset, or None. A stale pid file (the process is gone, or the PID now
    belongs to another program) is deleted."""
    pf = pid_file(cfg, name)
    rec = read_record(pf)
    if rec and record_live(rec):
        return rec
    if pf.exists():
        _unlink(pf)
    return None


def running(cfg):
    """Dataset names with a live recorded training process (not this process or its wrapper)."""
    out = []
    root = dataset.root(cfg)
    for d in sorted(root.iterdir()) if root.is_dir() else ():
        rec = live_record(cfg, d.name) if d.is_dir() else None
        if rec and not _is_self(rec["pid"]):
            out.append(d.name)
    return out


# ------------------------------------------------------------ the stack-wide lock
class Busy(RuntimeError):
    """Another training run holds the lock (comfy turns it into exit 1)."""


def lock_path(cfg):
    return trainer.paths(cfg).root / "train.lock"


def lock_holder(cfg):
    """The live record of whoever holds the lock, else None (a stale lock is removed, with a note)."""
    lp = lock_path(cfg)
    rec = read_record(lp)
    if rec and record_live(rec):
        return rec
    if lp.exists():
        print(f"note: removed a stale training lock ({lp})", file=sys.stderr)
        _unlink(lp)
    return None


def _busy_text(rec):
    return (f"training is already running for '{rec.get('dataset')}' (PID {rec['pid']}): wait for it, or end it with "
            f"comfy lora stop {rec.get('dataset')}")


class lock:
    """Context manager: the one exclusive lock for GPU training on this stack (O_CREAT|O_EXCL). Holds this
    process's PID, creation time and the dataset name. Busy is raised when a live holder (not this process or
    its wrapper) has it."""

    def __init__(self, cfg, name):
        self.path, self.name = lock_path(cfg), name

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                rec = read_record(self.path)
                if rec and record_live(rec):
                    raise Busy(_busy_text(rec)) from None
                print(f"note: removed a stale training lock ({self.path})", file=sys.stderr)
                _unlink(self.path)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(make_record(os.getpid(), dataset=self.name), f)
            return self
        raise Busy("could not take the training lock; try again")

    def __exit__(self, *exc):
        _unlink(self.path)


def check_free(cfg):
    """Raise Busy when a live run holds the lock or has a pid file. For `--detach`, whose child takes the lock."""
    rec = lock_holder(cfg)
    if rec and not _is_self(rec["pid"]):
        raise Busy(_busy_text(rec))
    for other in running(cfg):
        rec = live_record(cfg, other)  # None when that run ended between the two reads
        if rec:
            raise Busy(_busy_text({"dataset": other, "pid": rec["pid"]}))


# ------------------------------------------------------------ the command
def command(cfg, name, toml, state=None):
    """(argv, env, cwd) for one training run: the accelerate command line of an earlier use, run from the sd-scripts
    folder. PYTHONDONTWRITEBYTECODE keeps __pycache__ out of the shared sd-scripts checkout."""
    p = trainer.paths(cfg)
    argv = [str(p.env_python), *ACCELERATE, trainer.TRAIN_SCRIPT, "--config_file", str(toml)]
    if state:
        argv += ["--resume", str(state)]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "HF_HUB_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    return argv, env, p.sd_scripts


def _settings(toml):
    data = tomllib.loads(Path(toml).read_text(encoding="utf-8"))
    return {k: data[k] for k in SETTINGS_KEYS if k in data}


def _finished_lora(cfg, name):
    try:
        lora = registry.load(name, config._models_dir(cfg))
    except registry.LoraError:
        return None
    return lora if lora.trained else None


def plan(cfg, name, settings, out_dir=None):
    """(state to resume, its step) or (None, 0) for a fresh run. TrainError when the finished LoRA (lora.json) came
    from this exact set and these settings: there is nothing to train. See the module docstring for the rules."""
    out_dir = Path(out_dir or output_dir(cfg, name))
    base = dataset.load_meta(cfg, name)["base"]
    current, digest = captions.dataset_hash(cfg, name), settings_digest(settings)
    rec = read_run(out_dir, name)
    total = settings.get("max_train_steps")
    # a cut-off save is skipped (resuming from it fails every time), and so is a state at the last step
    state = newest_state(out_dir, name, warn=True, below=int(total) if total else None)
    step = state_step(state) if state is not None else None
    if (rec and rec.get("status") != "finished" and rec.get("dataset_hash") == current and rec.get("base") == base
            and rec.get("settings_digest") == digest and not final_state(out_dir, name).exists()
            and step is not None and total and step < int(total)):
        return state, step
    lora = _finished_lora(cfg, name)
    if (lora is not None and lora.dataset_hash == current and lora.base == base
            and settings_digest(lora.trained.get("settings")) == digest):
        raise TrainError(f"{name} is already trained from this exact set and these settings, so there is nothing to "
                         f"train. Use it (comfy lora eval {name}, then comfy lora pick {name} --step N|final), or "
                         "change the set (and have the user approve it again) to train it again.")
    return None, 0


def refuse_if_done(cfg, name, vram_gb=None):
    """plan()'s refusal, for `--detach` to give before it starts a process (TrainError). A resumed run's files
    still waiting to be renamed mean there is a run to finish, so nothing is refused then."""
    out_dir = output_dir(cfg, name)
    if _resume_dirs(out_dir):
        return
    toml, _ = config.write(cfg, name, vram_gb=vram_gb)
    plan(cfg, name, _settings(toml), out_dir)


def run(cfg, name, vram_gb=None):
    """Train `name` in this process (blocking) and register the result. The caller has already passed every gate.
    The TOML pair is regenerated from the dataset's meta and the kind's defaults first: approval covers the
    content, not hyperparameters, so a hand-edited TOML is never run (ruling Q11). Returns a summary dict."""
    meta = dataset.load_meta(cfg, name)
    out_dir = output_dir(cfg, name)
    out_dir.mkdir(parents=True, exist_ok=True)
    toml, _ = config.write(cfg, name, vram_gb=vram_gb)
    settings = _settings(toml)
    keep = tomllib.loads(Path(toml).read_text(encoding="utf-8"))["save_last_n_steps_state"]
    _recover(out_dir, name, keep)
    steps = settings.get("max_train_steps")
    state, offset = plan(cfg, name, settings, out_dir)
    if state is None:
        _fresh(out_dir, name)
        rec = {"dataset_hash": captions.dataset_hash(cfg, name), "base": meta["base"],
               "settings_digest": settings_digest(settings), "started": _now()}
        train_dir = out_dir
    else:
        rec = read_run(out_dir, name)
        train_dir = out_dir / f"{RESUME_PREFIX}{offset:08d}"
        _remove(train_dir)
        train_dir.mkdir(exist_ok=True)
        toml, _ = config.write(cfg, name, vram_gb=vram_gb, output_dir=train_dir)
    rec.pop("exit", None)  # a resumed run starts clean: no exit code or end time of the run before it
    rec.pop("ended", None)
    rec.update(status="running", offset=offset, resumed=_now() if state is not None else None)
    _write_run(out_dir, name, rec)
    argv, env, cwd = command(cfg, name, toml, state)
    log = log_file(cfg, name)
    if state is not None:
        _log(log, f"resume from {state.name} (step {offset}; this run's step numbers start at 0 again, so its files "
                  f"are renamed to step {offset} + N when it ends)")
    _log(log, f"start {name}")
    t0, wall0 = time.monotonic(), time.time()
    proc = _spawn(argv, env, cwd, log)
    write_record(pid_file(cfg, name), make_record(proc.pid, dataset=name))
    try:
        code = proc.wait()
    finally:
        try:
            pid_file(cfg, name).unlink()
        except OSError:
            pass
    minutes = round((time.monotonic() - t0) / 60, 1)
    was_stopped = (read_run(out_dir, name) or {}).get("status") == "stopped"  # `lora stop` marks it before the kill
    _log(log, f"stopped by `lora stop` after {minutes} min (trainer exit {code})" if was_stopped
         else f"exit {code} after {minutes} min")
    final = train_dir / f"{name}.safetensors"
    fresh_final = code == 0 and final.is_file() and final.stat().st_mtime >= wall0 - 2  # not a file of an earlier run
    last = state_step(final_state(train_dir, name)) if fresh_final else None
    if state is not None:  # the resumed run's files get their real step numbers, whatever its exit code
        moved = _adopt(out_dir, name, train_dir, offset)
        if fresh_final:
            os.replace(final, out_dir / final.name)
        if moved:
            _remove(train_dir)
    final = out_dir / final.name
    if not fresh_final:
        _prune_states(out_dir, name, keep)
        now = read_run(out_dir, name)
        if was_stopped and now:
            rec.update(status="stopped", ended=now.get("ended") or _now())
            rec.pop("exit", None)
        else:
            rec.update(status="failed", exit=code, ended=_now())
        _write_run(out_dir, name, rec)
        if code != 0:
            hint = (f"Resume from the newest state with: comfy lora train {name}" if newest_state(out_dir, name)
                    else f"It stopped before its first saved state, so comfy lora train {name} starts it again")
            what = "stopped by `lora stop`" if was_stopped else f"exited with code {code}"
            raise TrainError(f"training {name} {what} after {minutes} min; see {log}. {hint}")
        raise TrainError(f"training {name} exited 0 but wrote no new {final.name} in {train_dir}; see {log}")
    if last is not None:
        steps = offset + last  # the real last step (a resume can end past max_train_steps: it trains every epoch left after the whole ones it skipped)
    for d in _entries(out_dir):  # a finished run's states cannot be resumed, and are about 2 GB
        if d.is_dir() and d.name.endswith("-state"):
            _remove(d)
    finished = _now()
    timing = trainer.paths(cfg).root / TIMING_FILE
    timing.parent.mkdir(parents=True, exist_ok=True)
    with open(timing, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"name": name, "minutes": minutes, "resumed": state is not None, "steps": steps,
                            "finished": finished}) + "\n")
    triggers = meta.get("triggers") or []
    triggers = list(triggers.values()) if isinstance(triggers, dict) else list(triggers)
    # the hash the run started from: an edit made while it trained is not in these weights
    lora = registry.Lora(name=name, base=meta["base"], kind=meta["kind"], triggers=triggers,
                         commercial_output=registry.derive_commercial("yes", meta["base"]), licence=meta["base"],
                         source="trained", dataset_hash=rec["dataset_hash"], picked_step=None,
                         trained={"steps": steps, "settings": settings, "minutes": minutes}, created=finished)
    registry.save(lora, config._models_dir(cfg))
    rec.pop("exit", None)
    rec.update(status="finished", ended=finished, steps=steps)
    _write_run(out_dir, name, rec)
    return {"minutes": minutes, "resumed": state is not None, "steps": steps, "output": str(final), "lora": lora}


# ------------------------------------------------------------ detach and stop
def launcher_script():
    return Path(__file__).resolve().parents[2] / "Train-Lora.ps1"


def detach(cfg, name):
    """Start `comfy lora train NAME` through Train-Lora.ps1 -Detach (Start-Process: a fresh process, never a
    long-lived hidden runner, which can fail to start Python with 0xC0000142). Returns the launcher's exit code."""
    comfy_py = Path(__file__).resolve().parents[2] / "comfy.py"
    ps = shutil.which("powershell") or "powershell.exe"  # Windows PowerShell 5.1 ships with every Windows
    cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(launcher_script()), "-Name", name,
           "-Python", sys.executable, "-Comfy", str(comfy_py), "-PidFile", str(pid_file(cfg, name)), "-Detach"]
    return _run_launcher(cmd)


def stop(cfg, name):
    """Kill the recorded training process tree (taskkill /T /F) and leave the state folders alone. Only a process
    whose PID, creation time and image all match the record is killed; anything else is a stale record.
    Returns (was_running, newest state folder or None)."""
    rec = live_record(cfg, name)
    was = False
    if rec:
        out_dir = output_dir(cfg, name)
        run_rec = read_run(out_dir, name)
        if run_rec and run_rec.get("status") == "running":  # before the kill: the runner sees this when it exits
            run_rec.pop("exit", None)
            run_rec.update(status="stopped", ended=_now())
            _write_run(out_dir, name, run_rec)
        _taskkill(rec["pid"])
        for _ in range(40):
            if not record_live(rec):
                break
            time.sleep(0.25)
        else:
            raise TrainError(f"process {rec['pid']} is still running after taskkill /T /F; stop it by hand")
        was = True
        _unlink(pid_file(cfg, name))
    return was, newest_state(output_dir(cfg, name), name, warn=True)


# ------------------------------------------------------------ status
def _log_progress(log, name=None):
    """(step, total, last line) from the tail of train.log. tqdm rewrites its line with \\r. With `name`, only the
    text after the last `start <name>` line counts: while a resumed run starts up, the step of the run before it
    must not be read as this run's (status adds this run's offset to it)."""
    try:
        with open(log, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 16384))
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None, None, ""
    if name:
        starts = list(re.finditer(rf"^\S+ start {re.escape(name)}\r?$", text, re.MULTILINE))
        if starts:
            text = text[starts[-1].start():]  # the start line stays the last line until the trainer writes one
    parts = [s.strip() for s in re.split(r"[\r\n]+", text) if s.strip()]
    hits = _STEP_RE.findall(text)
    step, total = (int(hits[-1][0]), int(hits[-1][1])) if hits else (None, None)
    return step, total, (parts[-1] if parts else "")[:120]


def states(cfg, name):
    """(state text, last log line) for one dataset."""
    meta = dataset.load_meta(cfg, name)
    log = log_file(cfg, name)
    step, total, last = _log_progress(log, name)
    if not total:
        try:
            total = config.training_plan(cfg, name)["steps"]
        except DatasetError:
            total = None
    out_dir = output_dir(cfg, name)
    lora = _finished_lora(cfg, name)
    rec = read_run(out_dir, name)
    # this tool's record of a run that has not finished wins over an older lora.json (a retrain of a changed set);
    # a record whose run did write that lora.json (it died before marking itself finished) does not
    unfinished = retrain_pending(lora, rec)
    if step is not None and unfinished:
        step += int(rec.get("offset") or 0)  # a resumed run counts from 0 again: show the real step
    stale = read_record(pid_file(cfg, name)) is not None
    if live_record(cfg, name):
        return (f"training at step {step}/{total}" if step is not None else "training (starting up)"), last
    if lora is not None and not unfinished:
        picked = "not picked yet" if lora.picked_step is None else f"step {lora.picked_step} picked"
        return f"trained ({picked})", last
    resume = f"comfy lora train {name}"
    if stale:
        where = f"interrupted at step {step}/{total}" if step is not None else "interrupted"
        return f"{where} (resume: {resume})", last
    state = newest_state(out_dir, name)
    if state is None and _resume_dirs(out_dir):
        return f"stopped (resume: {resume})", last
    if state is not None:
        return f"stopped, newest state {state.name} (resume: {resume})", last
    if unfinished:
        return f"stopped before its first saved state (start it again: {resume})", last
    try:
        if config.approved(cfg, name):
            return "approved", last
        return "draft" + (" (approval out of date)" if meta.get("approval") else ""), last
    except DatasetError:
        return "draft", last


def all_states(cfg):
    """[(name, state, last log line)] for every dataset folder with a meta.json."""
    root = dataset.root(cfg)
    out = []
    for d in sorted(root.iterdir()) if root.is_dir() else ():
        if (d / "meta.json").is_file():
            try:
                s, last = states(cfg, d.name)
            except (DatasetError, OSError) as e:
                s, last = f"unreadable: {e}", ""
            out.append((d.name, s, last))
    return out
