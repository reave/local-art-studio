"""Validate assets/models.json (the model catalogue).

Usage: python check_manifest.py [path]   (exit 1 and print each error if invalid)
"""
import fnmatch
import json
import re
import sys
from pathlib import Path

REQUIRED = ("id", "group", "repo", "path", "dest", "bytes", "license", "license_url",
            "kind", "purpose", "commercial_output", "license_summary", "default_for")
KINDS = ("checkpoint", "diffusion_model", "lora", "text_encoder", "vae", "controlnet",
         "upscale", "cutout", "image_to_3d", "image_edit", "video_upscale")
COMMERCIAL = ("yes", "restricted", "no")
DEST_PREFIXES = ("checkpoints/", "diffusion_models/", "loras/", "text_encoders/", "vae/",
                 "controlnet/", "model_patches/", "upscale_models/", "clip_vision/", "background_removal/", "3d/")
PACKAGE_REQUIRED = ("name", "version", "license", "license_url", "purpose", "bytes_approx")
# An exact pin: a bare version such as 5.1.0.95 (the installer runs pip install name==version).
EXACT_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*([a-z]+[0-9]*|\.(post|dev)[0-9]+)*")
# tools (the `training` group's trainer: micromamba, sd-scripts, the trainer's pinned Python packages)
TOOL_REQUIRED = ("id", "kind", "group", "name", "version", "source", "licence", "bytes_approx", "purpose")
TOOL_PACKAGE_REQUIRED = ("name", "version", "licence")
SHA256 = re.compile(r"[0-9a-fA-F]{64}")
GIT_COMMIT = re.compile(r"[0-9a-f]{40}")
# An exact pin of a pip package, with an optional local version such as torch's 2.11.0+cu128.
EXACT_LOCAL_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*([a-z]+[0-9]*|\.(post|dev)[0-9]+)*(\+[A-Za-z0-9]+(\.[A-Za-z0-9]+)*)?")
FAMILIES = ("sdxl", "zimage")
DENY_REPOS = ("tencent/Hunyuan3D*", "briaai/RMBG-2.0")


def file_names(m):
    """The file names that identify a model: its dest's base name, then its aliases (other names the same
    weights go by in workflows). The licence gate maps workflow files to ids by these names, so they must be
    unique across the whole catalogue."""
    names = []
    dest = m.get("dest")
    if isinstance(dest, str) and dest:
        names.append(dest.replace("\\", "/").rsplit("/", 1)[-1])
    aliases = m.get("aliases")
    if isinstance(aliases, list):
        names += [a for a in aliases if isinstance(a, str)]
    return names


def _norm(name):
    """pip's name normalisation: case-insensitive, runs of - _ . are the same."""
    return re.sub(r"[-_.]+", "-", str(name)).lower()


SAMPLING_KEYS = ("steps", "cfg", "sampler", "scheduler")


def validate_sampling(mid, m):
    """Optional per-checkpoint sampling defaults used by the graph builder: steps, cfg, sampler, scheduler."""
    s = m["sampling"]
    if m.get("kind") != "checkpoint":
        return [f"{mid}: sampling only applies to a checkpoint (kind is '{m.get('kind')}')"]
    if not isinstance(s, dict):
        return [f"{mid}: sampling must be an object with {', '.join(SAMPLING_KEYS)}"]
    errors = [f"{mid}: sampling is missing '{k}'" for k in SAMPLING_KEYS if k not in s]
    errors += [f"{mid}: sampling has unknown key '{k}'" for k in s if k not in SAMPLING_KEYS]
    st, cfg = s.get("steps"), s.get("cfg")
    if "steps" in s and not (isinstance(st, int) and not isinstance(st, bool) and st > 0):
        errors.append(f"{mid}: sampling steps must be a positive integer")
    if "cfg" in s and not (isinstance(cfg, (int, float)) and not isinstance(cfg, bool) and cfg > 0):
        errors.append(f"{mid}: sampling cfg must be a positive number")
    for k in ("sampler", "scheduler"):
        if k in s and not (isinstance(s[k], str) and s[k].strip()):
            errors.append(f"{mid}: sampling {k} must be a non-empty string")
    return errors


def validate_packages(packages):
    """python_packages: optional pip packages the installer adds to ComfyUI's embedded Python."""
    if not isinstance(packages, list):
        return ["python_packages must be a list"]
    errors = []
    seen = set()
    for i, p in enumerate(packages):
        if not isinstance(p, dict):
            errors.append(f"python_packages #{i}: must be an object")
            continue
        name = p.get("name", f"<package #{i}>")
        for f in PACKAGE_REQUIRED:
            if f not in p:
                errors.append(f"{name}: missing field '{f}'")
        if "name" in p:
            if not (isinstance(p["name"], str) and p["name"].strip()):
                errors.append(f"{name}: name must be a non-empty string")
            elif _norm(p["name"]) in seen:
                errors.append(f"{name}: duplicate package name")
            else:
                seen.add(_norm(p["name"]))
        if "version" in p:
            v = p["version"]
            if not (isinstance(v, str) and EXACT_VERSION.fullmatch(v)):
                errors.append(f"{name}: version {v!r} must be an exact pin (a bare version such as 5.1.0.95, "
                              "not a range or ==)")
        b = p.get("bytes_approx")
        if "bytes_approx" in p and not (isinstance(b, int) and not isinstance(b, bool) and b > 0):
            errors.append(f"{name}: bytes_approx must be a positive integer")
    return errors


def validate_tool_packages(tid, packages):
    if not (isinstance(packages, list) and packages):
        return [f"{tid}: packages must be a non-empty list"]
    errors = []
    seen = set()
    for i, p in enumerate(packages):
        if not isinstance(p, dict):
            errors.append(f"{tid}: package #{i} must be an object")
            continue
        name = p.get("name", f"<package #{i}>")
        for f in TOOL_PACKAGE_REQUIRED:
            if f not in p:
                errors.append(f"{tid}: package {name}: missing field '{f}'")
        if "name" in p:
            if not (isinstance(p["name"], str) and p["name"].strip()):
                errors.append(f"{tid}: package {name}: name must be a non-empty string")
            elif _norm(p["name"]) in seen:
                errors.append(f"{tid}: package {name}: duplicate package name")
            else:
                seen.add(_norm(p["name"]))
        if "version" in p:
            v = p["version"]
            if not (isinstance(v, str) and EXACT_LOCAL_VERSION.fullmatch(v)):
                errors.append(f"{tid}: package {name}: version {v!r} must be an exact pin (a bare version such as "
                              "5.17.0, or 2.11.0+cu128; not a range or ==)")
        url = p.get("index_url")
        if "index_url" in p and not (isinstance(url, str) and url.startswith("https://")):
            errors.append(f"{tid}: package {name}: index_url must be an https:// URL")
    return errors


def validate_tools(tools, model_ids=()):
    """tools: the programs the installer fetches besides models (micromamba, sd-scripts, the trainer's Python
    packages). Each is pinned: a download by sha256, a git checkout by tag plus full commit, or pip packages
    by exact version."""
    if not isinstance(tools, list):
        return ["tools must be a list"]
    errors = []
    seen = set()
    for i, t in enumerate(tools):
        if not isinstance(t, dict):
            errors.append(f"tools #{i}: must be an object")
            continue
        tid = t.get("id", f"<tool #{i}>")
        for f in TOOL_REQUIRED:
            if f not in t:
                errors.append(f"{tid}: missing field '{f}'")
        if "id" in t:
            if t["id"] in seen:
                errors.append(f"{tid}: duplicate id")
            seen.add(t["id"])
            if t["id"] in model_ids:
                errors.append(f"{tid}: id is also a model id (tool and model ids share one namespace in the CLI)")
        if "kind" in t and t["kind"] != "tool":
            errors.append(f"{tid}: kind must be 'tool' (is {t['kind']!r})")
        src = t.get("source")
        if "source" in t and not (isinstance(src, str) and src.startswith("https://")):
            errors.append(f"{tid}: source must start with https://")
        b = t.get("bytes_approx")
        if "bytes_approx" in t and not (isinstance(b, int) and not isinstance(b, bool) and b > 0):
            errors.append(f"{tid}: bytes_approx must be a positive integer")
        if not any(k in t for k in ("sha256", "commit", "packages")):
            errors.append(f"{tid}: needs a pin: sha256 (a download), commit (a git checkout) or packages (pip pins)")
        if "sha256" in t and not (isinstance(t["sha256"], str) and SHA256.fullmatch(t["sha256"])):
            errors.append(f"{tid}: sha256 must be 64 hex characters")
        if "commit" in t and not (isinstance(t["commit"], str) and GIT_COMMIT.fullmatch(t["commit"])):
            errors.append(f"{tid}: commit must be the full 40-character git commit (lower-case hex)")
        if "commit" in t and not (isinstance(t.get("tag"), str) and t["tag"].strip()):
            errors.append(f"{tid}: a git tool needs its tag next to the commit")
        if "tag" in t and "commit" not in t:
            errors.append(f"{tid}: has a tag but no commit (a tag can move; pin the full commit)")
        if "packages" in t:
            errors += validate_tool_packages(tid, t["packages"])
            if not (isinstance(t.get("python"), str) and t["python"].strip()):
                errors.append(f"{tid}: a tool with packages needs 'python' (the Python version of its environment)")
    return errors


def validate(manifest):
    errors = []
    models = manifest.get("models", [])
    seen = set()
    groups = set()
    name_owner = {}  # file name -> id of the model that uses it
    for i, m in enumerate(models):
        mid = m.get("id", f"<model #{i}>")
        for f in REQUIRED:
            if f not in m:
                errors.append(f"{mid}: missing field '{f}'")
        if "id" in m:
            if m["id"] in seen:
                errors.append(f"{mid}: duplicate id")
            seen.add(m["id"])
        if "group" in m:
            groups.add(m["group"])
        b = m.get("bytes")
        if "bytes" in m and not (isinstance(b, int) and not isinstance(b, bool) and b > 0):
            errors.append(f"{mid}: bytes must be a positive integer")
        if "kind" in m and m["kind"] not in KINDS:
            errors.append(f"{mid}: unknown kind '{m['kind']}'")
        if "commercial_output" in m and m["commercial_output"] not in COMMERCIAL:
            errors.append(f"{mid}: commercial_output must be one of {COMMERCIAL}")
        if "default_for" in m and not isinstance(m["default_for"], list):
            errors.append(f"{mid}: default_for must be a list")
        dest = m.get("dest")
        if dest is not None and not str(dest).startswith(DEST_PREFIXES):
            errors.append(f"{mid}: dest '{dest}' must start with one of {', '.join(DEST_PREFIXES)}")
        path = m.get("path")
        if path is not None and not str(path).endswith(".safetensors"):
            if not (m.get("kind") == "image_to_3d" and m.get("format_note")):
                errors.append(f"{mid}: path '{path}' must end in .safetensors "
                              "(only image_to_3d models with a format_note may differ)")
        uses = m.get("default_for")
        if isinstance(uses, list) and m.get("commercial_output") != "yes":
            for use in uses:
                if not str(use).startswith("anime"):
                    errors.append(f"{mid}: default for '{use}' needs commercial_output 'yes' "
                                  f"(is '{m.get('commercial_output')}')")
        repo = m.get("repo", "")
        for pat in DENY_REPOS:
            if fnmatch.fnmatchcase(repo.lower(), pat.lower()):
                errors.append(f"{mid}: repo '{repo}' is on the deny-list ({pat})")
        if "family" in m and m["family"] not in FAMILIES:
            errors.append(f"{mid}: family must be one of {', '.join(FAMILIES)}")
        for p in m.get("parts") or []:  # the other files a split model needs, in the same group
            if not any(x.get("id") == p and x.get("group") == m.get("group") for x in models):
                errors.append(f"{mid}: part '{p}' is not in the catalogue's {m.get('group')} group")
        if "sampling" in m:
            errors += validate_sampling(mid, m)
        # manual_download: the installers and fetch_models.py never fetch it; they print manual_note instead.
        if "manual_download" in m and not isinstance(m["manual_download"], bool):
            errors.append(f"{mid}: manual_download must be true or false")
        if m.get("manual_download") is True:
            note = m.get("manual_note")
            if not (isinstance(note, str) and note.strip()):
                errors.append(f"{mid}: manual_download needs a non-empty manual_note (how the user gets the file)")
        # aliases: other file names of the same weights (e.g. a template's name for them); optional.
        if "aliases" in m:
            aliases = m["aliases"]
            if not isinstance(aliases, list):
                errors.append(f"{mid}: aliases must be a list of .safetensors file names")
            else:
                for a in aliases:
                    if not (isinstance(a, str) and a.endswith(".safetensors") and "/" not in a and "\\" not in a):
                        errors.append(f"{mid}: alias {a!r} must be a .safetensors file name (no folder)")
        for n in file_names(m):
            if n in name_owner:
                errors.append(f"{mid}: file name '{n}' is already used by {name_owner[n]} "
                              "(dest base names and aliases must be unique: the licence gate matches by name)")
            else:
                name_owner[n] = mid
    tools = manifest.get("tools")
    if isinstance(tools, list):
        groups |= {t["group"] for t in tools if isinstance(t, dict) and "group" in t}
    for name, tier in manifest.get("tiers", {}).items():
        for g in tier.get("groups", []):
            if g not in groups:
                errors.append(f"tier '{name}': unknown group '{g}'")
        # estimate: true marks limits that are this catalogue's own guess rather than an upstream figure.
        if "estimate" in tier and not isinstance(tier["estimate"], bool):
            errors.append(f"tier '{name}': estimate must be true or false")
    if "python_packages" in manifest:
        errors += validate_packages(manifest["python_packages"])
    if "tools" in manifest:
        errors += validate_tools(manifest["tools"], seen)
    return errors


def main(argv):
    default = Path(__file__).resolve().parents[1] / "assets" / "models.json"
    path = Path(argv[1]) if len(argv) > 1 else default
    errors = validate(json.loads(path.read_text(encoding="utf-8-sig")))
    for e in errors:
        print(e)
    if errors:
        print(f"{len(errors)} error(s) in {path}")
        return 1
    print(f"OK: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
