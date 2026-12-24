"""Download the models for some catalogue groups into a models folder and verify their size and SHA-256.

Run with ComfyUI's embedded Python (the Windows portable build ships huggingface_hub + hf_xet):
  python.exe -I fetch_models.py --stack D:\\ai-art --groups images,video [--local-cache D:\\old\\models]
  python.exe -I fetch_models.py --models-dir D:\\models --groups paint,control

--stack DIR       the stack folder; models go to DIR/models, staging to DIR/downloads/hf.
--models-dir DIR  the models folder itself (overrides DIR/models); staging goes next to it
                  unless --stack is also given.
--groups          comma list of any catalogue group names (images, video, animegen, paint, control, ...).
                  Unknown names stop the run before anything is downloaded (exit 2).
--local-cache     a folder that may already hold some of the files (by destination file name);
                  matching files are hard-linked or copied instead of downloaded. For re-installs and tests.

A new file is checked before it goes into the models folder: its size, and its SHA-256 when the catalogue has one
(an entry without one gets the size check only). Files already in place are checked by size only, so a re-run is quick.

Entries marked "manual_download": true are never downloaded: their manual_note is printed instead,
with the path the user should put the file at. They are left out of the totals.
"""
import argparse, hashlib, json, os, shutil, sys, time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_manifest():
    with open(os.path.join(SKILL_DIR, "assets", "models.json"), encoding="utf-8-sig") as f:
        return json.load(f)


def select(manifest, groups):
    """(auto, manual) model entries for these groups; ValueError naming any unknown group."""
    known = []
    for m in manifest["models"]:
        if m["group"] not in known:
            known.append(m["group"])
    unknown = [g for g in groups if g not in known]
    if unknown:
        raise ValueError(f"unknown group(s): {', '.join(unknown)} (catalogue groups: {', '.join(known)})")
    items = [m for m in manifest["models"] if m["group"] in groups]
    return [m for m in items if not m.get("manual_download")], [m for m in items if m.get("manual_download")]


def hf_download(repo_id, filename, local_dir):
    from huggingface_hub import hf_hub_download
    return hf_hub_download(repo_id=repo_id, filename=filename, local_dir=local_dir)


def problem(path, m):
    """Why the file at `path` is not catalogue entry `m` (wrong size, or wrong SHA-256 when it has one), else None."""
    size = os.path.getsize(path)
    if size != m["bytes"]:
        return f"size {size} != expected {m['bytes']}"
    if m.get("sha256"):
        with open(path, "rb") as f:
            got = hashlib.file_digest(f, "sha256").hexdigest()
        if got != m["sha256"].lower():
            return f"SHA-256 {got} != expected {m['sha256'].lower()}"
    return None


def run(manifest, groups, models_dir, staging, local_cache=None, download=hf_download):
    """Fetch every non-manual entry of `groups` into models_dir. Returns the names that failed."""
    auto, manual = select(manifest, groups)
    os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")  # one 'ok' line per file instead of huge logs

    cache = {}
    if local_cache and os.path.isdir(local_cache):
        for root, _, files in os.walk(local_cache):
            for f in files:
                cache.setdefault(f, os.path.join(root, f))

    total = sum(m["bytes"] for m in auto)
    print(f"{len(auto)} model files, {total / 1e9:.1f} GB total", flush=True)
    failed = []
    for m in auto:
        dest = os.path.join(models_dir, m["dest"].replace("/", os.sep))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        name = os.path.basename(dest)
        if os.path.isfile(dest) and os.path.getsize(dest) == m["bytes"]:
            print(f"ok (already there)  {name}", flush=True)
            continue
        t0 = time.time()
        src = cache.get(name)
        if src and problem(src, m) is None:
            if os.path.exists(dest):
                os.remove(dest)  # a wrong-size leftover
            try:
                os.link(src, dest)
                how = "hard-linked from cache"
            except OSError:
                shutil.copy2(src, dest)
                how = "copied from cache"
        else:
            print(f"downloading {name} ({m['bytes'] / 1e9:.1f} GB) from {m['repo']} ...", flush=True)
            try:
                p = download(repo_id=m["repo"], filename=m["path"], local_dir=staging)
            except Exception as e:  # network, 404, gated repo, disk full
                print(f"FAILED {name}: {e}", flush=True)
                failed.append(name)
                continue
            bad = problem(p, m)  # before the move: a wrong file in place would pass the size check of a re-run
            if bad:
                print(f"FAILED {name}: {bad} (deleted; re-run to retry)", flush=True)
                os.remove(p)
                failed.append(name)
                continue
            if os.path.exists(dest):
                os.remove(dest)
            shutil.move(p, dest)
            how = "downloaded"
        print(f"ok ({how}, {time.time() - t0:.0f}s)  {name}", flush=True)

    for m in manual:
        dest = os.path.join(models_dir, m["dest"].replace("/", os.sep))
        if os.path.isfile(dest) and os.path.getsize(dest) == m["bytes"]:
            print(f"ok (manual file present)  {os.path.basename(dest)}", flush=True)
            continue
        print(f"manual step (not downloaded): {m['id']} ({m['bytes'] / 1e9:.1f} GB, licence {m.get('license', '?')}, "
              f"needed for the '{m['group']}' group to work)\n  {m['manual_note']}\n  Put the file at: {dest}",
              flush=True)
    shutil.rmtree(staging, ignore_errors=True)
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser(description="Download catalogue models (see the module docstring).")
    ap.add_argument("--stack", default=None, help="stack folder (models go to STACK/models)")
    ap.add_argument("--models-dir", default=None, help="models folder (overrides STACK/models)")
    ap.add_argument("--groups", required=True, help="comma list of catalogue groups, e.g. images,video,paint")
    ap.add_argument("--local-cache", default=None)
    a = ap.parse_args(argv)
    if not a.stack and not a.models_dir:
        ap.error("give --stack or --models-dir")
    models_dir = a.models_dir or os.path.join(a.stack, "models")
    staging = (os.path.join(a.stack, "downloads", "hf") if a.stack
               else os.path.join(os.path.dirname(os.path.abspath(models_dir)), "downloads", "hf"))
    groups = [g.strip() for g in a.groups.split(",") if g.strip()]
    try:
        failed = run(load_manifest(), groups, models_dir, staging, a.local_cache)
    except ValueError as e:
        print(f"fetch_models: {e}", file=sys.stderr)
        return 2
    if failed:
        print(f"{len(failed)} file(s) failed: {', '.join(failed)}. Re-run the installer to resume.", file=sys.stderr)
        return 1
    print("all model files present and verified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
