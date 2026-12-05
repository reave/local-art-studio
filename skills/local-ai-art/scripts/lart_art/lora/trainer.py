"""The LoRA trainer environment (the `training` group): where Install-Stack.ps1 puts it and the checks that
it works. Standard library only, so any Python can run `check` (the installer runs it with the trainer's own).

Layout, under the stack folder (the profile's stack_dir):
    training/sd-scripts/              kohya-ss sd-scripts at the pinned commit
    training/sd-scripts/env/          the trainer's own Python 3.10 environment (never ComfyUI's Python)
    training/tokenizer_cache/         CLIP tokenizers for sd-scripts' tokenizer_cache_dir
    training/micromamba/              the portable micromamba that built the environment
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

# The CLIP vocabulary (both SDXL tokenizers share it). A cache with any other size teaches the model no text:
# a 2-token cache in an earlier use turned every caption into the same tokens.
VOCAB_SIZE = 49408

# Folder names under tokenizer_cache_dir: sd-scripts saves a tokenizer under its Hub id with "/" turned into "_"
# (openai/clip-vit-large-patch14 and laion/CLIP-ViT-bigG-14-laion2B-39B-b160k at sd-scripts v0.12.3).
CACHE_NAMES = ("openai_clip-vit-large-patch14", "laion_CLIP-ViT-bigG-14-laion2B-39B-b160k")

# sd-scripts reads a cached tokenizer with model_max_length 77; ComfyUI's own copy says 8192.
MODEL_MAX_LENGTH = 77

TRAIN_SCRIPT = "sdxl_train_network.py"
HELP_TIMEOUT = 180
PROBE_TIMEOUT = 120

_CUDA_PROBE = ("import json, torch; ok = torch.cuda.is_available(); "
               "print(json.dumps({'cuda': bool(ok), 'bf16': bool(ok and torch.cuda.is_bf16_supported())}))")


class TrainerPaths(NamedTuple):
    root: Path
    env_python: Path
    sd_scripts: Path
    tokenizer_cache: Path


def paths(cfg):
    """Where the trainer lives for this profile. KeyError when the profile has no stack_dir."""
    root = Path(cfg["stack_dir"]) / "training"
    sd = root / "sd-scripts"
    return TrainerPaths(root=root, env_python=sd / "env" / "python.exe", sd_scripts=sd,
                        tokenizer_cache=root / "tokenizer_cache")


def vocab_size(folder):
    """Number of tokens in a saved CLIP tokenizer folder, or None when it can't be read. Reads tokenizer.json
    (what transformers 5 saves: model.vocab) or, failing that, vocab.json (ComfyUI's sd1_tokenizer)."""
    folder = Path(folder)
    for name in ("tokenizer.json", "vocab.json"):
        f = folder / name
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        vocab = data.get("model", {}).get("vocab") if name == "tokenizer.json" and isinstance(data, dict) else data
        if isinstance(vocab, (dict, list)):
            return len(vocab)
        return None
    return None


def _cache_problems(p):
    out = []
    for name in CACHE_NAMES:
        folder = p.tokenizer_cache / name
        n = vocab_size(folder)
        if n is None:
            out.append(f"tokenizer cache missing or unreadable: {folder} (re-run Install-Stack.ps1 -Install -Groups training)")
        elif n != VOCAB_SIZE:
            out.append(f"tokenizer cache {name} has a vocabulary of {n} tokens, not {VOCAB_SIZE}: "
                       "captions would not be understood. Re-run Install-Stack.ps1 -Install -Groups training to rebuild it")
    return out


def cache_ok(cfg):
    """True when both cached tokenizers hold exactly VOCAB_SIZE tokens (the installer rebuilds them otherwise)."""
    p = paths(cfg)
    return all(vocab_size(p.tokenizer_cache / name) == VOCAB_SIZE for name in CACHE_NAMES)


def probe_env():
    """The environment of every trainer probe. sd-scripts' --help text has Japanese in it: without PYTHONIOENCODING
    the child writes cp1252 to the pipe and dies (UnicodeEncodeError); PYTHONDONTWRITEBYTECODE (with -B) keeps
    __pycache__ out of the shared sd-scripts checkout."""
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}


def _run(run, cmd, cwd, timeout):
    """(CompletedProcess or None, problem text or None). The output is read as UTF-8 with bad bytes replaced, never
    in the console code page (text=True would raise UnicodeDecodeError in subprocess's reader thread)."""
    try:
        return run(cmd, cwd=str(cwd), env=probe_env(), capture_output=True, encoding="utf-8", errors="replace",
                   timeout=timeout), None
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout} s"
    except OSError as e:
        return None, f"could not start {cmd[0]}: {e}"


def check(cfg, run=subprocess.run):
    """The problems with the trainer install, as text (an empty list means it works). The probes launch the
    trainer environment's Python; `run` replaces subprocess.run in tests."""
    p = paths(cfg)
    problems = quick_check(cfg)
    have_env = p.env_python.is_file()
    have_script = (p.sd_scripts / TRAIN_SCRIPT).is_file()
    if have_env and have_script:
        py = str(p.env_python)
        # Not `-I`: isolated mode drops the script's folder from sys.path, and sd-scripts imports its `library`.
        res, err = _run(run, [py, "-B", TRAIN_SCRIPT, "--help"], p.sd_scripts, HELP_TIMEOUT)
        if err:
            problems.append(f"{TRAIN_SCRIPT} --help {err}")
        elif res.returncode != 0:
            problems.append(f"{TRAIN_SCRIPT} --help exited {res.returncode}")
        res, err = _run(run, [py, "-B", "-I", "-c", _CUDA_PROBE], p.sd_scripts, PROBE_TIMEOUT)
        flags = None
        if err:
            problems.append(f"torch probe {err}")
        elif res.returncode != 0:
            problems.append(f"torch could not be imported in the trainer environment (exit {res.returncode})")
        else:
            try:
                flags = json.loads((res.stdout or "").strip().splitlines()[-1])
            except (ValueError, IndexError):
                problems.append("torch probe printed nothing readable")
        if flags is not None:
            if not flags.get("cuda"):
                problems.append("torch in the trainer environment cannot see CUDA (no NVIDIA GPU, or the CPU build of torch)")
            elif not flags.get("bf16"):
                problems.append("this GPU does not report bf16 support, which the training configs use")
    return problems


def pinned_commit():
    """The sd-scripts commit the catalogue pins (assets/models.json), or None when it can't be read."""
    manifest = Path(__file__).resolve().parents[3] / "assets" / "models.json"
    try:
        for t in json.loads(manifest.read_text(encoding="utf-8-sig")).get("tools") or []:
            if t.get("id") == "sd_scripts":
                return t.get("commit")
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _checkout_commit_problem(p):
    """The checkout's commit from .git/HEAD (read as a file; no git, no subprocess) when it is a detached
    HEAD on a different commit than the catalogue pins. A branch HEAD or an unreadable file says nothing."""
    try:
        head = (p.sd_scripts / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    pinned = pinned_commit()
    if len(head) == 40 and all(c in "0123456789abcdef" for c in head) and pinned and head != pinned:
        return f"sd-scripts is at commit {head}, but the catalogue pins {pinned} (re-run Install-Stack.ps1 -Install -Groups training)"
    return None


def quick_check(cfg):
    """The cheap part of `check`: files, the tokenizer vocabulary and the checkout's commit. Launches nothing,
    so `status` never creates a CUDA context on a GPU another program is using."""
    p = paths(cfg)
    problems = []
    if not p.env_python.is_file():
        problems.append(f"trainer environment Python missing: {p.env_python}")
    if not (p.sd_scripts / TRAIN_SCRIPT).is_file():
        problems.append(f"{TRAIN_SCRIPT} missing under {p.sd_scripts}")
    problems += _cache_problems(p)
    commit = _checkout_commit_problem(p)
    if commit:
        problems.append(commit)
    return problems


def status_line(cfg):
    """`status` output: training: ready | not installed | broken: <first problem>. Cheap: no subprocess (the
    full `check`, with the --help and CUDA probes, is for the installer's smoke test and `lora train`)."""
    try:
        p = paths(cfg)
    except KeyError:
        return "training: not installed"
    if not p.env_python.exists() and not (p.sd_scripts / TRAIN_SCRIPT).exists():
        return "training: not installed"
    problems = quick_check(cfg)
    return "training: ready" if not problems else f"training: broken: {problems[0]}"


def build_tokenizer_cache(cfg, source):
    """Save both CLIP tokenizers into the cache from ComfyUI's own comfy/sd1_tokenizer folder (offline), with
    model_max_length 77, and fail unless each has exactly 49,408 tokens. Needs `transformers`, so the installer
    runs it with the trainer environment's Python."""
    source = Path(source)
    if not source.is_dir():
        raise FileNotFoundError(f"ComfyUI's tokenizer folder not found: {source}")
    from transformers import CLIPTokenizer
    cache = paths(cfg).tokenizer_cache
    for name in CACHE_NAMES:
        tok = CLIPTokenizer.from_pretrained(str(source))
        tok.model_max_length = MODEL_MAX_LENGTH
        dst = cache / name
        dst.mkdir(parents=True, exist_ok=True)
        tok.save_pretrained(str(dst))
        n = vocab_size(dst)
        if n != VOCAB_SIZE:
            raise RuntimeError(f"the tokenizer cache {dst} has {n} tokens, expected {VOCAB_SIZE}; "
                               f"ComfyUI's folder {source} did not load as the CLIP tokenizer")


def cli_check(stack_dir):
    """Print the problems with the trainer install under stack_dir; exit code 1 when there are any."""
    problems = check({"stack_dir": stack_dir})
    for x in problems:
        print(x)
    if not problems:
        print("trainer OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(cli_check(sys.argv[1]))
