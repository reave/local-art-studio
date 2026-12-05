"""Pieces shared by every command that calls local-ai-art: ``paint``, ``token``, ``prop``, ``roof`` and ``anim``.

* the commercial LoRA gate (local-ai-art's single-image commands do not check a LoRA's commercial status, only its
  batch does, so this skill refuses a restricted LoRA itself, exit 5), with LoRA name parsing and de-duplication;
* the commercial checkpoint gate (local-ai-art refuses only a licence that is not accepted; an accepted restricted
  checkpoint would still paint a commercial map, so this skill refuses it itself, exit 5);
* the seed choice;
* an atomic bytes write.
"""
from __future__ import annotations

import os
import re
import secrets
import tempfile
from pathlib import Path

from . import engine, profile

LORA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")  # local-ai-art's registry.NAME_RE


class ArtError(Exception):
    """A refusal with its exit code; the command prints the message and returns the code."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def lora_name(spec: str) -> str:
    """The registered name in ``NAME[:S]``, ``NAME@final`` or ``NAME@stepN``. It is joined into a path only when
    it matches local-ai-art's name rule."""
    name = spec.split(":", 1)[0].split("@", 1)[0]
    if not LORA_NAME_RE.match(name):
        raise ArtError(f"bad LoRA name in {spec!r}: names are letters, digits, '_' and '-' (up to 64)")
    return name


def profile_loras(prof: dict) -> list[str]:
    out = []
    for item in (prof.get("style_defaults") or {}).get("tabletop-map-loras") or []:
        if isinstance(item, dict) and item.get("name"):
            out.append(f"{item['name']}:{item['strength']}" if "strength" in item else str(item["name"]))
        elif isinstance(item, str) and item:
            out.append(item)
    return out


def merge_loras(cli: list, profile_specs: list) -> list[str]:
    """Command-line specs first, then the profile's; one per LoRA name, the command line winning."""
    seen, out = set(), []
    for spec in [*cli, *profile_specs]:
        name = lora_name(spec)
        if name not in seen:
            seen.add(name)
            out.append(spec)
    return out


def models_dir():
    """local-ai-art's models folder as comfy.py resolves it: the profile's models_dir, else <stack_dir>/models."""
    try:
        cfg = profile.read_json(profile.profile_path(engine.ART_PROFILE))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    if cfg.get("models_dir"):
        return Path(cfg["models_dir"])
    if cfg.get("stack_dir"):
        return Path(cfg["stack_dir"]) / "models"
    return None


def commercial_refusal(loras: list) -> str | None:
    """A message when a LoRA is not cleared for commercial output; None when all are (or are unknown).
    Raises ArtError (exit 2) when LoRAs are requested but local-ai-art's models folder cannot be found."""
    if not loras:
        return None
    models = models_dir()
    if models is None:
        raise ArtError("cannot check LoRA licences: local-ai-art is not set up", 2)
    for spec in loras:
        name = lora_name(spec)
        path = models / "loras" / name / "lora.json"
        try:
            status = profile.read_json(path).get("commercial_output")
        except (OSError, ValueError, AttributeError):
            continue  # unknown LoRA: local-ai-art reports it
        if status != "yes":
            return (f"LoRA '{name}' is not cleared for commercial output (commercial_output: {status}). "
                    f"Pass --personal to mark this job non-commercial, or pick another LoRA.")
    return None


UNKNOWN = "unknown"  # a model whose commercial_output cannot be read


def catalogue() -> dict | None:
    """{model id: commercial_output} from local-ai-art's catalogue (``assets/models.json``), or None when it cannot
    be found or read. An entry without commercial_output maps to UNKNOWN."""
    art = engine.art_skill()
    if art is None:
        return None
    try:
        data = profile.read_json(Path(art) / "assets" / "models.json")
    except (OSError, ValueError):
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return None
    return {m["id"]: m.get("commercial_output") or UNKNOWN for m in models if isinstance(m, dict) and m.get("id")}


def catalogue_status(model: str) -> str | None:
    """``commercial_output`` of a model in local-ai-art's catalogue; None when the id is not in it (local-ai-art
    reports an unknown id itself). Raises ArtError (exit 2) when the catalogue cannot be read."""
    cat = catalogue()
    if cat is None:
        raise ArtError("cannot check the checkpoint's licence: local-ai-art's model catalogue was not found", 2)
    return cat.get(model)


def gate_checkpoint(model: str, *, commercial: bool) -> None:
    """A commercial job with a checkpoint whose commercial_output is not "yes" raises ArtError exit 5, before any
    engine call. Accepting a model's licence on this PC does not clear it for commercial output."""
    if not commercial:
        return
    status = catalogue_status(model)
    if status is not None and status != "yes":
        raise ArtError(f"checkpoint '{model}' is not cleared for commercial output (commercial_output: {status}). "
                       f"Pass --personal to mark this job non-commercial, or use a checkpoint that is, such as "
                       f"sdxl_base.", 5)


def gate_loras(cli_loras, *, commercial: bool, prof: dict | None = None) -> list[str]:
    """The merged LoRA specs (command line first, then the profile's). A commercial job with a restricted LoRA
    raises ArtError exit 5, before any engine call."""
    if prof is None:
        try:
            prof = profile.load()
        except (OSError, ValueError) as e:
            raise ArtError(f"cannot read the tabletop-maps profile {profile.profile_path()}: {e}") from None
    merged = merge_loras(list(cli_loras or []), profile_loras(prof))
    if commercial:
        refusal = commercial_refusal(merged)
        if refusal:
            raise ArtError(refusal, 5)
    return merged


def choose_seed(seed):
    return secrets.randbelow(2 ** 31) if seed is None else seed


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Rejected(Exception):
    """Raised by a commit check to roll the commit back; ``code`` is the exit code to return."""

    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


def find_guard_config(*starts) -> Path | None:
    """The nearest ``artguard.json`` at or above any of the given paths (files or folders), else None. This is the
    same rule local-ai-art's guard uses: the nearest one above the asset wins."""
    for start in starts:
        p = Path(start).resolve()
        folder = p if p.is_dir() else p.parent
        for d in (folder, *folder.parents):
            cfg = d / "artguard.json"
            if cfg.is_file():
                return cfg
    return None


def commit_files(pairs, lay=None, lay_path=None, check=None, deletes=()) -> int:
    """Install ``[(tmp, final), ...]`` and (optionally) save the layout, all or nothing.

    Order: the layout is saved (atomic), then each temp file is moved into place, then ``check()`` runs (it may
    look at the installed files; a non-zero return rolls everything back). Any failure restores the layout bytes
    and the previous content of every final file (or removes a new one). ``deletes`` are existing files removed
    in the same commit (and restored on failure). Returns 0, or the check's code.
    """
    from . import layout as layout_mod

    backups = []
    for _, final in pairs:
        final = Path(final)
        backups.append((final, final.read_bytes() if final.is_file() else None))
    for gone in deletes:
        gone = Path(gone)
        backups.append((gone, gone.read_bytes() if gone.is_file() else None))
    original = Path(lay_path).read_bytes() if lay is not None and Path(lay_path).is_file() else None
    try:
        if lay is not None:
            layout_mod.save(lay, lay_path)
        for tmp, final in pairs:
            os.replace(tmp, final)
        for gone in deletes:
            if Path(gone).is_file():
                Path(gone).unlink()
        if check is not None:
            code = check()
            if code:
                raise Rejected(code)
        return 0
    except BaseException as e:
        if lay is not None and original is not None:
            write_bytes_atomic(Path(lay_path), original)
        for final, data in backups:
            try:
                if data is None:
                    if final.is_file():
                        final.unlink()
                else:
                    write_bytes_atomic(final, data)
            except OSError:
                pass
        if isinstance(e, Rejected):
            return e.code
        raise


def make_dirs(path) -> list[Path]:
    """Create ``path`` and its parents; return the ones that did not exist before (outermost first)."""
    path = Path(path)
    missing = []
    for d in (path, *path.parents):
        if d.exists():
            break
        missing.append(d)
    path.mkdir(parents=True, exist_ok=True)
    return list(reversed(missing))


def remove_dirs(created) -> None:
    """Remove folders ``make_dirs`` created, innermost first, only while they are empty."""
    for d in reversed(list(created)):
        try:
            Path(d).rmdir()
        except OSError:
            pass


def rel_to(path, base: Path) -> str:
    """``path`` relative to ``base`` with forward slashes; absolute (forward slashes) on another drive."""
    try:
        return Path(os.path.relpath(Path(path).resolve(), base)).as_posix()
    except ValueError:
        return Path(path).resolve().as_posix()
