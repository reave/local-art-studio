"""Optional glTF optimisation: KTX2 textures, meshopt geometry and LODs, plus a GPU byte estimate.

Everything here is optional and nothing is ever installed. The work is done by gltf-transform (Node), which
needs KTX-Software's ``ktx`` command for textures. A missing tool exits 2 and names what it would add.

Order (the lesson the spec fixed): textures to KTX2 first, then meshopt, then simplify for each LOD.
Every output is built in a work folder under the system temp folder and moved into place only when all steps
succeeded, so a failed step leaves no partial outputs. Facts and flags: ``references/optimise.md``.
"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from tmaps import gltf, profile

STEP_TIMEOUT_S = 3600
PROBE_TIMEOUT_S = 15           # the npx probe asks the registry for metadata, so it needs the network
KTX_MIN = (4, 4, 0)
WORK_INPUT = "0-in.glb"        # the input is copied here, so no user path reaches the command line

# Slots that hold data, not colour, get UASTC (higher quality); everything else gets ETC1S (smaller). This is
# the split gltf-transform's own `optimize --texture-compress ktx2` makes.
UASTC_SLOTS = "{normalTexture,occlusionTexture,metallicRoughnessTexture}"
LOD_ERROR = "0.01"

KTX2_MAGIC = b"\xabKTX 20\xbb\r\n\x1a\n"
KTX2_LEVEL_INDEX = 80

NODE_ADDS = "Node.js 22 or newer runs gltf-transform (winget install OpenJS.NodeJS.LTS, or nodejs.org)"
GLTF_ADDS = ("gltf-transform shrinks the file: meshopt geometry compression, LODs and KTX2 textures "
             "(npm install --global @gltf-transform/cli)")
KTX_ADDS = ("the `ktx` command from KTX-Software 4.4 or newer (it also installs `toktx`) compresses textures to KTX2, "
            "which stay compressed in GPU memory (release for Windows: github.com/KhronosGroup/KTX-Software/releases)")


# ---------------------------------------------------------------------------- GPU byte estimate
def parse_ktx2(data: bytes) -> dict:
    """Read a KTX2 header and level index: size, format, supercompression and each level's stored size.

    Returns ``{"width", "height", "vk_format", "supercompression", "levels": [{"stored", "uncompressed"}...],
    "gpu_bytes"}``. ``gpu_bytes`` is what the texture occupies on the GPU: the levels' uncompressed byte lengths
    (the stored lengths when the file has no supercompression), or, for Basis Universal data (``vkFormat`` 0),
    the BC7 blocks it is transcoded to on desktop GPUs (16 bytes per 4x4 block, every level).
    """
    if len(data) < KTX2_LEVEL_INDEX or data[:12] != KTX2_MAGIC:
        raise ValueError("not a KTX2 file")
    vk_format, _type_size, width, height, _depth, _layers, _faces, level_count, scheme = struct.unpack_from(
        "<9I", data, 12)
    level_count = max(1, level_count)                 # 0 means "generate the rest at load", the base level is stored
    if len(data) < KTX2_LEVEL_INDEX + 24 * level_count:
        raise ValueError("KTX2 level index is cut off")
    levels = []
    for i in range(level_count):
        _off, stored, uncompressed = struct.unpack_from("<3Q", data, KTX2_LEVEL_INDEX + 24 * i)
        levels.append({"stored": stored, "uncompressed": uncompressed})
    if vk_format == 0:                                # Basis Universal: transcoded to BC7 for the GPU
        gpu = 0
        for i in range(level_count):
            lw, lh = max(1, width >> i), max(1, height >> i)
            gpu += -(-lw // 4) * -(-lh // 4) * 16
    else:
        gpu = sum(lv["uncompressed"] or lv["stored"] for lv in levels)
    return {"width": width, "height": max(1, height), "vk_format": vk_format, "supercompression": scheme,
            "levels": levels, "gpu_bytes": gpu}


def _image_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return gltf._png_size(data)
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:       # lazy: reads the header only
            return im.size
    except Exception:
        return None


def estimate_gpu_bytes(glb) -> dict:
    """Estimate the GPU memory a GLB needs, from the file alone.

    ``vertex_bytes``: the accessors the meshes' attributes (and morph targets) use, each counted once.
    ``index_bytes``: the accessors used as indices. ``texture_bytes``: each image once; a PNG or JPEG is
    uncompressed RGBA, w x h x 4 x 4/3 for the mip chain; a KTX2 image is its GPU size (``parse_ktx2``).
    Files with meshopt or Draco geometry count the decoded accessor sizes, which is what the GPU holds.
    """
    data = gltf.read_glb(glb, decode_meshes=False)
    doc = data["json"]
    accessors = doc.get("accessors", [])
    sizes = {"5120": 1, "5121": 1, "5122": 2, "5123": 2, "5125": 4, "5126": 4}
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}

    def acc_bytes(i: int) -> int:
        a = accessors[i]
        return a["count"] * ncomp[a["type"]] * sizes[str(a["componentType"])]

    vertex_ids, index_ids = set(), set()
    for mesh in doc.get("meshes", []):
        for prim in mesh.get("primitives", []):
            vertex_ids.update(prim.get("attributes", {}).values())
            for target in prim.get("targets", []):
                vertex_ids.update(target.values())
            if "indices" in prim:
                index_ids.add(prim["indices"])
    textures = []
    for i, blob in enumerate(data["images"]):
        name = doc["images"][i].get("name") or f"image{i}"
        if blob[:12] == KTX2_MAGIC:
            k = parse_ktx2(blob)
            textures.append({"name": name, "format": "ktx2", "width": k["width"], "height": k["height"],
                             "bytes": k["gpu_bytes"]})
            continue
        size = _image_size(blob) if blob else None
        if size is None:
            textures.append({"name": name, "format": "unknown", "width": 0, "height": 0, "bytes": 0})
            continue
        w, h = size
        textures.append({"name": name, "format": "rgba8", "width": w, "height": h, "bytes": w * h * 4 * 4 // 3})
    v = sum(acc_bytes(i) for i in vertex_ids)
    x = sum(acc_bytes(i) for i in index_ids)
    t = sum(tx["bytes"] for tx in textures)
    return {"vertex_bytes": v, "index_bytes": x, "texture_bytes": t, "total_bytes": v + x + t,
            "file_bytes": Path(glb).stat().st_size, "textures": textures}


def _mib(n: int) -> str:
    return f"{n / 1048576:.2f} MiB"


def format_estimate(label: str, est: dict) -> str:
    return (f"{label}: GPU about {_mib(est['total_bytes'])} (vertices {_mib(est['vertex_bytes'])}, "
            f"indices {_mib(est['index_bytes'])}, textures {_mib(est['texture_bytes'])}); "
            f"file {_mib(est['file_bytes'])}")


# ---------------------------------------------------------------------------- tools
def resolve_gltf_transform() -> list | None:
    """The command (a list of arguments) that runs gltf-transform, or None. Never installs anything.

    Order: a ``gltf-transform`` on PATH (a global npm install), the profile's optional ``gltf_transform`` path,
    then ``npx --no-install @gltf-transform/cli``, which only works when the package is already in the npx cache.
    The npx probe still asks the npm registry for package metadata, so it needs the network (it gives up after
    ``PROBE_TIMEOUT_S`` seconds); it downloads no package.
    """
    found = shutil.which("gltf-transform")
    if found:
        return [found]
    try:
        mine = profile.load().get("gltf_transform")
    except (OSError, ValueError):
        mine = None
    if mine and Path(mine).is_file():
        return [str(mine)]
    npx = shutil.which("npx")
    if npx:
        cmd = [npx, "--no-install", "@gltf-transform/cli"]
        done = _run([*cmd, "--version"], PROBE_TIMEOUT_S)
        if done.returncode == 0:
            return cmd
    return None


def ktx_status() -> tuple:
    """``(path or None, version text or None)`` for KTX-Software's ``ktx`` command (gltf-transform 4.x calls
    ``ktx``, not ``toktx``)."""
    path = shutil.which("ktx")
    if not path:
        return None, None
    done = _run([path, "--version"], PROBE_TIMEOUT_S)
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", (done.stdout or "") + (done.stderr or ""))
    return path, ".".join(m.groups()) if m else None


def ktx_version_ok(version: str | None) -> bool:
    return bool(version) and tuple(int(x) for x in version.split(".")) >= KTX_MIN


def resolve_ktx() -> str | None:
    """The ``ktx`` command when it is KTX-Software 4.4.0 or newer, else None."""
    path, version = ktx_status()
    return path if ktx_version_ok(version) else None


def _kill_tree(proc) -> None:
    """Stop the child this code started and everything it started (npm shims leave a node grandchild)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    try:
        proc.kill()
    except OSError:
        pass


def _run(cmd, timeout_s: int = STEP_TIMEOUT_S) -> subprocess.CompletedProcess:
    """Run one command; a timeout or a missing file comes back as a failed CompletedProcess. On a timeout the
    child's whole process tree is killed (only the one started here)."""
    argv = [str(c) for c in cmd]
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace")
    except OSError as e:
        return subprocess.CompletedProcess(argv, 1, "", str(e))
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, err = proc.communicate()
        return subprocess.CompletedProcess(argv, 1, out, f"timed out after {timeout_s} s")
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def _missing_message(missing: list) -> str:
    lines = ["optimise needs tools that are not installed (this skill never installs them):"]
    lines += [f"  - {m}" for m in missing]
    lines.append("Run Setup-Tabletop.ps1 -Plan for the install lines. Without them the GLB is left as it is.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- the pipeline
def parse_lods(text: str | None) -> list:
    """``"0.5,0.25"`` -> [0.5, 0.25]; each ratio is above 0 and below 1. Raises ValueError otherwise."""
    if not text:
        return []
    out = []
    for part in text.split(","):
        try:
            r = float(part)
        except ValueError:
            raise ValueError(f"--lod: {part.strip()!r} is not a number") from None
        if not 0 < r < 1:
            raise ValueError(f"--lod: {part.strip()} is not between 0 and 1 (exclusive)")
        out.append(r)
    return out


def lod_path(out: Path, n: int) -> Path:
    """OUT.glb -> OUT.lod1.glb"""
    return out.with_name(f"{out.stem}.lod{n}{out.suffix}")


def build_steps(tool: list, src: Path, work: Path, *, ktx2: bool, meshopt: bool, lods: list) -> list:
    """The commands in order, as ``(label, argv, output path)``. Each step reads the previous step's output;
    every LOD reads the last full-size step. Textures first, then meshopt, then simplify."""
    steps, cur = [], Path(src)
    if ktx2:
        nxt = work / "1-uastc.glb"
        steps.append(("uastc (normal, occlusion, metal-rough maps)",
                      [*tool, "uastc", cur, nxt, "--slots", UASTC_SLOTS, "--zstd", "18"], nxt))
        cur, nxt = nxt, work / "2-etc1s.glb"
        steps.append(("etc1s (colour textures)", [*tool, "etc1s", cur, nxt], nxt))
        cur = nxt
    if meshopt:
        nxt = work / "3-meshopt.glb"
        steps.append(("meshopt", [*tool, "meshopt", cur, nxt, "--level", "high"], nxt))
        cur = nxt
    main = cur
    for i, ratio in enumerate(lods, 1):
        nxt = work / f"4-lod{i}.glb"
        steps.append((f"simplify to {ratio:g}", [*tool, "simplify", main, nxt, "--ratio", format(ratio, "g"),
                                                  "--error", LOD_ERROR], nxt))
    return steps


def stale_lods(out: Path, keep: int, src: Path) -> list:
    """Files ``<stem>.lodN<suffix>`` next to ``out`` with N above ``keep``: left over from an earlier run with more
    LODs. Only the exact pattern for this stem, only regular files, never the input."""
    pat = re.compile(rf"^{re.escape(out.stem)}\.lod(\d+){re.escape(out.suffix)}$", re.IGNORECASE)
    found = []
    try:
        names = sorted(os.listdir(out.parent))
    except OSError:
        return found
    for name in names:
        m = pat.match(name)
        f = out.parent / name
        if m and int(m.group(1)) > keep and f.is_file() and f.resolve() != src.resolve():
            found.append(f)
    return found


class PublishError(OSError):
    """Putting the outputs in place failed. ``keep_work`` is set when an old file could not be put back and its
    backup (in the work folder) must be kept."""

    def __init__(self, message, keep_work=False):
        super().__init__(message)
        self.keep_work = keep_work


def _move_aside(dest: Path, bak: Path) -> None:
    """Move ``dest`` to ``bak`` (another folder, maybe another drive). Either it moves completely, or ``dest`` is
    untouched and OSError is raised (a locked file cannot be renamed or deleted on Windows)."""
    try:
        os.replace(dest, bak)
        return
    except OSError:
        pass
    shutil.copy2(dest, bak)
    try:
        dest.unlink()
    except OSError:
        try:
            bak.unlink()
        except OSError:
            pass
        raise


def _publish(pairs: list, work: Path, stale=()) -> None:
    """Put every (source, destination) in place and remove the ``stale`` files, all or nothing.

    Stage the new copies beside their destinations; move every existing destination (and stale file) into
    ``work`` as a backup; replace the LOD files first and the main output last. On any OSError the new files are
    removed and the backups put back, then PublishError says what failed. A destination that is not a regular
    file is refused before anything is touched."""
    pairs = list(pairs)
    for _, dest in pairs:
        if dest.exists() and not dest.is_file():
            raise PublishError(f"{dest} exists and is not a file; nothing was changed")
    backups, staged, placed = [], [], []
    bakdir = work / "backup"

    def drop_staged():
        for tmp, _ in staged:
            try:
                tmp.unlink()
            except OSError:
                pass

    def restore(reason: str):
        problems = []
        for dest in reversed(placed):
            try:
                dest.unlink()
            except OSError as e:
                problems.append(f"could not remove {dest.name}: {e}")
        for dest, bak in reversed(backups):
            if not bak.exists():
                continue
            try:
                if dest.exists():
                    dest.unlink()
                shutil.move(str(bak), str(dest))
            except OSError as e:
                problems.append(f"could not put {dest.name} back (the old copy is {bak}): {e}")
        drop_staged()
        if problems:
            raise PublishError(f"{reason}; " + "; ".join(problems), keep_work=True)
        raise PublishError(f"{reason}; the earlier files were put back, nothing was changed")

    current = None
    try:
        bakdir.mkdir(parents=True, exist_ok=True)
        for src, dest in pairs:
            current = dest
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".", suffix=".tmp")
            os.close(fd)
            staged.append((Path(tmp), dest))
            shutil.copyfile(src, tmp)
        for i, dest in enumerate([d for _, d in pairs] + list(stale)):
            current = dest
            if dest.exists():
                bak = bakdir / f"{i}.bak"
                _move_aside(dest, bak)
                backups.append((dest, bak))
        main = pairs[0][1]
        for tmp, dest in sorted(staged, key=lambda t: t[1] == main):          # the main output last
            current = dest
            os.replace(tmp, dest)
            placed.append(dest)
    except OSError as e:
        restore(f"could not write {current.name if current else 'the outputs'} ({e})")
    except BaseException:
        drop_staged()
        raise


def optimise(src, out, *, ktx2: bool = False, meshopt: bool = False, lod: str | None = None) -> int:
    src, out = Path(src), Path(out)
    if not src.is_file():
        print(f"no such file: {src}", file=sys.stderr)
        return 1
    try:
        lods = parse_lods(lod)
        before = estimate_gpu_bytes(src)
    except Exception as e:                                   # a malformed file can fail in many ways
        print(f"cannot read {src.name}: {e}", file=sys.stderr)
        return 1
    if not (ktx2 or meshopt or lods):
        print("nothing to do: give --ktx2, --meshopt or --lod 0.5,0.25", file=sys.stderr)
        return 1
    destinations = [out] + [lod_path(out, i) for i in range(1, len(lods) + 1)]
    here = src.resolve()
    if any(d.resolve() == here for d in destinations):
        print("the output (or one of its --lod names) is the input file; pick another --out", file=sys.stderr)
        return 1
    missing = []
    if not shutil.which("node"):
        missing.append(f"Node.js is missing. {NODE_ADDS}")
    tool = resolve_gltf_transform()
    if tool is None:
        missing.append(f"gltf-transform is missing. {GLTF_ADDS}")
    if ktx2:
        kpath, kver = ktx_status()
        if kpath is None:
            missing.append(f"KTX-Software is missing. {KTX_ADDS}")
        elif not ktx_version_ok(kver):
            missing.append(f"KTX-Software is too old ({kver or 'version unreadable'} at {kpath}; "
                           f"4.4.0 or newer needed). {KTX_ADDS}")
    if missing:
        print(_missing_message(missing), file=sys.stderr)
        return 2
    print(format_estimate("before", before))

    work = Path(tempfile.mkdtemp(prefix="tmaps-optimise-"))
    keep_work = False
    try:
        local = work / WORK_INPUT                            # steps see work-folder paths only, never a user path
        shutil.copyfile(src, local)
        steps = build_steps(tool, local, work, ktx2=ktx2, meshopt=meshopt, lods=lods)
        for label, argv, produced in steps:
            print(f"running {label}")
            done = _run(argv)
            if done.returncode != 0 or not Path(produced).is_file():
                tail = (done.stderr or done.stdout or "").strip().splitlines()[-8:]
                print(f"step failed ({label}), exit {done.returncode}; no output was written", file=sys.stderr)
                for line in tail:
                    print(f"  {line}", file=sys.stderr)
                return 1
        full = [p for label, _, p in steps if not label.startswith("simplify")]
        lod_files = [p for label, _, p in steps if label.startswith("simplify")]
        pairs = [(full[-1] if full else local, out)] + [(p, lod_path(out, i)) for i, p in enumerate(lod_files, 1)]
        stale = stale_lods(out, len(lods), src)
        try:
            _publish(pairs, work, stale)
        except OSError as e:
            keep_work = bool(getattr(e, "keep_work", False))
            print(f"could not write the outputs: {e}", file=sys.stderr)
            return 1
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)

    for f in stale:
        print(f"removed stale {f.name}")
    for _, dest in pairs:
        try:
            after = estimate_gpu_bytes(dest)
        except Exception as e:
            print(f"{dest.name}: written, but the estimate failed ({e})", file=sys.stderr)
        else:
            print(format_estimate("after" if dest == out else f"after {dest.name}", after))
            if ktx2:
                for tx in after["textures"]:
                    if tx["format"] == "rgba8":
                        print(f"warning: {dest.name}: texture {tx['name']!r} is still PNG or JPEG after --ktx2 "
                              "(gltf-transform skipped it or could not encode it; run it by hand with -v to see why)",
                              file=sys.stderr)
        print(f"output {dest.resolve()}")
    return 0
