"""The LoRA registry: the LoRAs the user can name with --lora, and what each one may be used for.

A LoRA lives in its own folder under the stack's models folder:

    <models>\\loras\\<name>\\<name>.safetensors     the weights (copied in by `lora register`, or saved by training)
    <models>\\loras\\<name>\\lora.json              what the registry knows about it

ComfyUI's LoraLoader names the file relative to <models>\\loras\\, so the graph's `lora_name` is
`<name>\\<name>.safetensors` (graphs.lora_file). A LoRA file with no lora.json is unregistered, and the licence gate
refuses it (comfy exit 5, with the `lora register` command).

The Wan speed LoRAs (lora_high, lora_low) are catalogue entries, not registry LoRAs: their files sit directly in
<models>\\loras\\, so for_file never matches them.

`commercial_output` is derived, never typed: the stricter of what the user declared at `lora register --commercial`
(a trained LoRA declares nothing, which means "yes") and the base model's own catalogue value. A LoRA cannot be
more commercial than the checkpoint it was trained on.

Standard library only. Call use(models_dir) once (comfy does) or pass models_dir= to a function.
"""
import dataclasses
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from lart_art import graphs

DEFAULT_STRENGTH = graphs.DEFAULT_LORA_STRENGTH
SUBFOLDER = "loras"
META = "lora.json"
KINDS = ("character", "style", "concept")
LEVELS = ("yes", "restricted", "no")  # most to least permitted
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")  # no ".", ":" or path characters: NAME:STRENGTH and NAME.safetensors stay unambiguous

# Model families, for checkpoints whose catalogue entry has no `family` field. A LoRA only works on the family it was
# trained for; the three SDXL checkpoints of the catalogue are one family.
FAMILIES = {"noobai": "sdxl", "sdxl_base": "sdxl", "dreamshaper_lightning": "sdxl"}
SUPPORTED_FAMILY = "sdxl"  # the trainer (sdxl_train_network.py) and the image commands are SDXL only


class LoraError(ValueError):
    """A LoRA that is unknown, malformed or unusable here. comfy turns it into exit 1."""


@dataclass
class Lora:
    name: str
    base: str
    kind: str = "style"
    triggers: list = field(default_factory=list)
    strength: float = DEFAULT_STRENGTH
    commercial_output: str = "no"
    licence: str = ""
    source: str = "trained"
    dataset_hash: str = ""
    picked_step: object = 0  # an int, or None for a trained LoRA nobody has picked a step for yet (lora pick)
    trained: dict = field(default_factory=dict)
    created: str = ""
    checkpoint: str = ""  # not stored: set by load_spec for a NAME@step500 / NAME@final spec (an eval-grid checkpoint)
    checkpoint_file: str = ""  # the file name of that checkpoint inside the LoRA's folder

    @property
    def file(self):
        """The name ComfyUI's LoraLoader takes: the path relative to <models>\\loras\\."""
        return graphs.lora_file(self.name, self.checkpoint_file or None)

    def to_json(self):
        return {"name": self.name, "kind": self.kind, "base": self.base, "triggers": list(self.triggers),
                "strength": self.strength, "commercial_output": self.commercial_output, "licence": self.licence,
                "source": self.source, "dataset_hash": self.dataset_hash, "picked_step": self.picked_step,
                "trained": dict(self.trained), "created": self.created}


# ------------------------------------------------------------ where
_MODELS_DIR = None


def use(models_dir):
    """Set the models folder every function below defaults to (comfy calls this with the profile's models_dir)."""
    global _MODELS_DIR
    _MODELS_DIR = str(models_dir) if models_dir else None


def _root(models_dir=None):
    md = models_dir or _MODELS_DIR
    if not md:
        raise LoraError("the LoRA registry has no models folder (no stack_dir in the profile)")
    return Path(md) / SUBFOLDER


def folder(name, models_dir=None):
    return _root(models_dir) / name


# ------------------------------------------------------------ catalogue facts
_CATALOGUE = None


def _catalogue(catalogue=None):
    global _CATALOGUE
    if catalogue is not None:
        return catalogue
    if _CATALOGUE is None:
        path = Path(__file__).resolve().parents[3] / "assets" / "models.json"
        _CATALOGUE = json.loads(path.read_text(encoding="utf-8-sig"))
    return _CATALOGUE


def _checkpoint(model_id, catalogue=None):
    return next((m for m in _catalogue(catalogue).get("models", [])
                 if m.get("id") == model_id and m.get("kind") == "checkpoint"), None)


def family(model_id, catalogue=None):
    """The model family of a catalogue checkpoint ("sdxl"), or None for an id that is not a catalogue checkpoint."""
    m = _checkpoint(model_id, catalogue)
    if m is None:
        return None
    return m.get("family") or FAMILIES.get(model_id)


def base_commercial(model_id, catalogue=None):
    m = _checkpoint(model_id, catalogue)
    return (m or {}).get("commercial_output", "no")


def stricter(a, b):
    """The less permitted of two commercial_output values (unknown values count as "no")."""
    rank = {v: i for i, v in enumerate(LEVELS)}
    return max((a, b), key=lambda v: rank.get(v, len(LEVELS)))


def derive_commercial(declared, base, catalogue=None):
    """commercial_output from what was declared and the base model: never more permitted than the base."""
    return stricter(declared, base_commercial(base, catalogue))


def require_supported(lora, catalogue=None):
    """Raise LoraError unless the LoRA's base is an SDXL-family catalogue checkpoint (the only family supported)."""
    fam = family(lora.base, catalogue)
    if fam != SUPPORTED_FAMILY:
        what = f"the {fam} family" if fam else "a model that is not a catalogue checkpoint"
        raise LoraError(f"LoRA {lora.name} was trained on {lora.base}, {what}: only {SUPPORTED_FAMILY.upper()}-family "
                        "LoRAs can be used here")


def check_use(lora, model_id, catalogue=None):
    """Whether `lora` can go on checkpoint `model_id`. Raises LoraError when the families differ, the base is not
    SDXL, or a trained LoRA has no picked checkpoint yet (a NAME@step spec for the eval grid is exempt); returns the
    warning line when the base differs (both SDXL: it runs, the identity is weaker), else None."""
    require_supported(lora, catalogue)
    if lora.picked_step is None and not lora.checkpoint:
        raise LoraError(f"LoRA {lora.name} is trained but no checkpoint is picked: pick a checkpoint first "
                        f"(comfy lora eval {lora.name}, look at the grid, then comfy lora pick {lora.name} --step N|final)")
    mfam = family(model_id, catalogue)
    if mfam != family(lora.base, catalogue):
        raise LoraError(f"LoRA {lora.name} was trained on {lora.base} ({family(lora.base, catalogue)} family) and "
                        f"cannot be used with {model_id} ({mfam or 'unknown family'})")
    if model_id != lora.base:
        return f"warning: LoRA {lora.name} was trained on {lora.base}; with {model_id} identity is weaker"
    return None


def check_commercial(entries, stopped, remedy, checkpoints=(), catalogue=None):
    """The commercial gate shared by `batch` and the single commands. `entries` is [(subject, Lora)], the subject
    being what makes the use commercial ("job 'x' is marked commercial", "--commercial is set"); `checkpoints` is
    [(subject, catalogue id)]. A checkpoint or LoRA whose commercial_output is not yes is named once per entry; then
    exit 5 before anything is staged or submitted. An accepted licence does not lift this: accepting restricted terms
    does not make the output commercial."""
    output = {m.get("id"): m.get("commercial_output") for m in _catalogue(catalogue).get("models", [])}
    bad_models = [(subject, mid) for subject, mid in checkpoints if output.get(mid) != "yes"]
    refused = [(subject, lo) for subject, lo in entries if lo.commercial_output != "yes"]
    for subject, mid in bad_models:
        print(f"{subject}, but model {mid} has commercial_output {output.get(mid) or 'unknown'}", file=sys.stderr)
    if bad_models and not refused:
        print(f"{stopped} stopped before anything was staged or submitted: use a commercial-OK model such as "
              f"sdxl_base, or {remedy}.", file=sys.stderr)
        sys.exit(5)
    if refused:
        for subject, lo in refused:
            print(f"{subject}, but LoRA {lo.name} (trained on {lo.base}) has commercial_output {lo.commercial_output}",
                  file=sys.stderr)
        print(f"{stopped} stopped before anything was staged or submitted: use a LoRA trained on a commercial-OK "
              f"base such as sdxl_base, or {remedy}.", file=sys.stderr)
        sys.exit(5)


def license_ids(lora, catalogue=None):
    """Catalogue ids whose licence the user must have accepted before this LoRA is used: the base model, and the
    registered licence when that names a catalogue model. (require_license ignores yes-licensed ids.)"""
    ids = [lora.base]
    if lora.licence and lora.licence != lora.base and _catalogue_has(lora.licence, catalogue):
        ids.append(lora.licence)
    return ids


def _catalogue_has(model_id, catalogue=None):
    return any(m.get("id") == model_id for m in _catalogue(catalogue).get("models", []))


# ------------------------------------------------------------ prompts
def apply_triggers(prompt, loras, no_trigger=False):
    """Prepend the LoRAs' trigger words to the positive prompt (once each), unless no_trigger."""
    if no_trigger:
        return prompt
    words = []
    for lo in loras:
        for t in lo.triggers:
            if t and t not in words:
                words.append(t)
    return ", ".join(words + [prompt]) if words else prompt


def parse_spec(spec):
    """'NAME[:STRENGTH]' -> (name, strength or None). LoraError for a bad strength."""
    name, sep, tail = str(spec).partition(":")
    if not sep:
        return name, None
    try:
        return name, float(tail)
    except ValueError:
        raise LoraError(f"--lora wants NAME[:STRENGTH], got '{spec}'") from None


# ------------------------------------------------------------ read
def _from_json(data, name):
    try:
        base = data["base"]
        return Lora(name=data.get("name") or name, base=base, kind=data.get("kind", "style"),
                    triggers=list(data.get("triggers") or []),
                    strength=float(data.get("strength", DEFAULT_STRENGTH)),
                    commercial_output=derive_commercial(data.get("commercial_output", "yes"), base),
                    licence=data.get("licence") or base, source=data.get("source", "trained"),
                    dataset_hash=data.get("dataset_hash", ""), picked_step=(None if "picked_step" in data and data["picked_step"] is None
                                 else int(data.get("picked_step") or 0)),
                    trained=dict(data.get("trained") or {}), created=data.get("created", ""))
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise LoraError(f"LoRA {name}: {META} is malformed ({e!r})") from None


def load(name, models_dir=None):
    """The registered LoRA called `name`. LoraError when it is not registered or its lora.json is unreadable."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise LoraError(f"'{name}' is not a LoRA name (letters, digits, _ and -; see: comfy lora list)")
    meta = folder(name, models_dir) / META
    try:
        data = json.loads(meta.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise LoraError(f"unknown LoRA '{name}' (see: comfy lora list; a downloaded file needs: comfy lora register)") from None
    except (OSError, ValueError) as e:
        raise LoraError(f"LoRA {name}: cannot read {meta}: {e}") from None
    if not isinstance(data, dict):
        raise LoraError(f"LoRA {name}: {meta} is not a JSON object")
    return _from_json(data, name)


def all(models_dir=None):
    """Every registered LoRA, by name. A folder with an unreadable lora.json is skipped with its name left out."""
    root = _root(models_dir)
    if not root.is_dir():
        return []
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / META).is_file()):
        try:
            out.append(load(d.name, models_dir))
        except LoraError:
            continue
    return out


def unreadable(models_dir=None):
    """[(name, problem)] for registry folders whose lora.json is missing fields or unreadable (all() skips them)."""
    root = _root(models_dir)
    if not root.is_dir():
        return []
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / META).is_file()):
        try:
            load(d.name, models_dir)
        except LoraError as e:
            out.append((d.name, str(e)))
    return out


def for_file(ckpt_relpath, models_dir=None):
    """The registered LoRA behind a LoraLoader `lora_name` (a path relative to <models>\\loras\\, either slash),
    or None for a file that is not in a registered LoRA's folder (a catalogue LoRA, or an unregistered download)."""
    parts = [p for p in str(ckpt_relpath).replace("\\", "/").split("/") if p]
    if len(parts) != 2 or not NAME_RE.match(parts[0]):
        return None
    try:
        root = _root(models_dir)
    except LoraError:
        return None
    if not (root / parts[0] / META).is_file():
        return None
    lora = load(parts[0], models_dir)
    return lora if _is_lora_file(lora.name, parts[1]) else None


def _is_lora_file(name, filename):
    """The LoRA's own weights, or one of its saved checkpoints (<name>-stepNNNNNNNN, the pick's <name>-final): all of
    them sit in the registered LoRA's folder and carry its base and licence."""
    pattern = rf"{re.escape(name)}(-step\d{{8}}|-final)?\.safetensors"
    return re.fullmatch(pattern, filename, re.IGNORECASE) is not None


# ------------------------------------------------------------ checkpoints
def step_file(name, step):
    """The file sd-scripts' save_every_n_steps writes: <name>-step00000500.safetensors."""
    return f"{name}-step{int(step):08d}.safetensors"


def final_backup(name):
    return f"{name}-final.safetensors"


def steps(name, models_dir=None):
    """[(step, file name)] of the saved checkpoints in the LoRA's folder, oldest first."""
    out = []
    d = folder(name, models_dir)
    if d.is_dir():
        for p in d.iterdir():
            m = re.fullmatch(rf"{re.escape(name)}-step(\d{{8}})\.safetensors", p.name, re.IGNORECASE)
            if m and p.is_file():
                out.append((int(m.group(1)), p.name))
    return sorted(out)


def final_file(lora, models_dir=None):
    """The file name of the last training step's weights. <name>.safetensors holds them until `lora pick` copies a
    checkpoint over it; pick keeps them as <name>-final.safetensors first, and that copy is used once a pick was made."""
    if lora.picked_step is not None and (folder(lora.name, models_dir) / final_backup(lora.name)).is_file():
        return final_backup(lora.name)
    return f"{lora.name}.safetensors"


def checkpoint_file(lora, checkpoint, models_dir=None):
    """(label, file name) of a checkpoint spec: 'step500', '500' or 'final'. LoraError when it is not one or the file
    is not there."""
    ck = str(checkpoint).strip().lower()
    if ck == "final":
        label, fn = "final", final_file(lora, models_dir)
    else:
        m = re.fullmatch(r"(?:step)?(\d+)", ck)
        if not m:
            raise LoraError(f"LoRA {lora.name}: a checkpoint is NAME@step500 or NAME@final, got '@{checkpoint}'")
        label, fn = f"step{int(m.group(1))}", step_file(lora.name, m.group(1))
    if not (folder(lora.name, models_dir) / fn).is_file():
        have = ", ".join(str(n) for n, _ in steps(lora.name, models_dir)) or "none"
        raise LoraError(f"LoRA {lora.name} has no checkpoint {label} ({fn} is missing; saved steps: {have})")
    return label, fn


def load_spec(spec, models_dir=None):
    """The LoRA a --lora / batch `loras` name points at: NAME, or NAME@step500 / NAME@final for one checkpoint of it
    (the eval grid). The checkpoint form carries the checkpoint file and is exempt from the picked-step rule."""
    name, sep, ck = str(spec).partition("@")
    lora = load(name, models_dir)
    if not sep:
        return lora
    label, fn = checkpoint_file(lora, ck, models_dir)
    return dataclasses.replace(lora, checkpoint=label, checkpoint_file=fn)


# ------------------------------------------------------------ write
def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=META + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(lora, models_dir=None):
    """Write lora.json (training calls this once a LoRA is picked). Returns the file."""
    meta = folder(lora.name, models_dir) / META
    _write_json(meta, lora.to_json())
    return meta


def register(file, name, licence, commercial, source, base, *, kind="style", triggers=(), strength=DEFAULT_STRENGTH,
             models_dir=None, catalogue=None):
    """Copy a LoRA file into the registry and record its licence. `commercial` is what the licence allows
    (yes | restricted | no); the stored commercial_output is never more permitted than the base model's.
    LoraError for a bad name or value, a base that is not an SDXL catalogue checkpoint, a missing file or a name in use."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise LoraError(f"'{name}' is not a usable LoRA name (letters, digits, _ and -, at most 64)")
    if commercial not in LEVELS:
        raise LoraError(f"--commercial must be one of {', '.join(LEVELS)}, got '{commercial}'")
    if kind not in KINDS:
        raise LoraError(f"--kind must be one of {', '.join(KINDS)}, got '{kind}'")
    if not licence or not str(licence).strip():
        raise LoraError("--licence names the licence the file is under (a catalogue model id, or its licence's name)")
    if not source or not str(source).strip():
        raise LoraError("--source is where the file came from (a URL)")
    try:
        strength = float(strength)
    except (TypeError, ValueError):
        raise LoraError(f"--strength must be a number, got {strength!r}") from None
    src = Path(file)
    if not src.is_file():
        raise LoraError(f"LoRA file not found: {file}")
    if src.suffix.lower() != ".safetensors":
        raise LoraError(f"a LoRA file must be a .safetensors file (not pickled), got: {src.name}")
    lora = Lora(name=name, base=base, kind=kind, triggers=[t for t in (str(t).strip() for t in triggers) if t],
                strength=strength, commercial_output=derive_commercial(commercial, base, catalogue),
                licence=str(licence).strip(), source=str(source).strip(),
                created=datetime.datetime.now().isoformat(timespec="seconds"))
    require_supported(lora, catalogue)
    dest = folder(name, models_dir)
    if (dest / META).exists():
        raise LoraError(f"a LoRA called '{name}' is already registered ({dest}); choose another --name")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest / f"{name}.safetensors")
    save(lora, models_dir)
    return lora
