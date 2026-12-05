"""``prop3d``: a 3D prop (GLB) from a prompt or an image, through local-ai-art and Blender.

Steps, all real local-ai-art flags (see assets.py for how they are called):

1. with ``--prompt``: ``txt2img --model sdxl_base`` with a studio-object prompt, then ``cutout --clean``;
   with ``--image`` the image goes straight to image3d (it cuts out by itself unless it has transparency);
2. ``image3d --image P --out DIR --name NAME --seed N``: the GLB is the last ``output`` that ends in ``.glb``.
   Exit 7 (DINOv3 not placed), 3 (below the hardware tier), 5 (licence) and every other code pass through, with the
   next step named. No final file is written;
3. Blender ``decimate.py`` takes the raw GLB (about 700k faces) down to ``--faces`` (no Blender: the raw GLB is kept
   as ``PROP.raw.glb`` and the command exits 2);
4. Python recentres the prop (base at y = 0, centred on x and z) and scales it uniformly to fit the ``--cells``
   footprint, 1 cell = 1.524 m (5 ft), then writes the GLB.

``PROP.glb.json`` always sits next to the GLB: the models behind it and their ``commercial_output``. image3d's
DINOv3 encoder is restricted (Meta's licence): that is printed (before the work starts) and recorded every
time, never refused (C4). With
``--place`` the same list goes on the placed prop's ``models`` so the export manifests carry it.

A user-STL input (rule 7.6) is refused with exit 1 before any engine call.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

from . import artcommon, assets, engine, guides, layout as layout_mod, mesh3d, sidecar, tools
from .artcommon import ArtError
from .assets import MODEL
from .export import generic
from .gltf import Material, Mesh, Node, flat_shaded, write_glb

PROMPT_SUFFIX = "single object, three-quarter view, plain light grey background, studio light"
CELL_M = 1.524            # one 5 ft cell, as the 3D export uses
DEFAULT_FACES = 20000
MIN_FACES = 100
WARN_OVER = 1.25          # a decimate that leaves more than this many times --faces is accepted with a warning
FAIL_OVER = 2.0           # ... and refused above this many times
DECIMATE_SCRIPT = Path(__file__).resolve().parents[1] / "blender" / "decimate.py"
LICENCE_NOTE = ("note: image3d's DINOv3 encoder is under Meta's restricted licence (commercial_output: restricted); "
                "this will be recorded in {record} and in the export manifest. Check that licence before you sell "
                "maps or prints that use this prop.")
NEXT_STEP = {
    7: "next step: place the DINOv3 encoder by hand as local-ai-art's setup.md (Manual downloads) describes, "
       "then run prop3d again",
    3: "next step: this PC is below image3d's video-memory/RAM minimum, so prop3d cannot run here; "
       "use a prop PNG (`prop`) instead",
    5: "next step: read the licence with `comfy.ps1 license list` and accept it yourself with "
       "`comfy.ps1 license accept <model>`, then run prop3d again",
}


def _fail(message, code=1):
    raise ArtError(message, code)


def _run_step(args):
    """assets._call, plus the next step for the exit codes that have one (the engine already printed why)."""
    try:
        return assets._call(args)
    except ArtError as e:
        if e.code in NEXT_STEP:
            print(NEXT_STEP[e.code], file=sys.stderr)
        raise


def _glb_output(res) -> Path:
    glbs = [Path(p) for p in res.outputs if str(p).lower().endswith(".glb")]
    if not glbs:
        _fail("local-ai-art finished image3d but reported no GLB")
    return glbs[-1]


def models_record(*, prompted, has_alpha, loras=()) -> list[dict]:
    """[{id, commercial_output}] for the models behind this prop, from local-ai-art's catalogue (the same lookup the
    export manifest uses) and the LoRAs' own records."""
    catalogue = generic._catalogue()
    ids = ([MODEL] if prompted else []) + (["birefnet"] if prompted or not has_alpha else []) \
        + ["trellis2", "dinov3_vitl"]
    out = [{"id": i, "commercial_output": catalogue.get(i, generic.UNKNOWN)} for i in ids]
    for spec in loras:
        name, status = generic._lora_status(spec)
        out.append({"id": name, "commercial_output": status})
    return out


def _face_count(path) -> int | None:
    try:
        parts, _, _ = mesh3d._load_glb_parts(path)
    except (mesh3d._Unsupported, OSError):
        return None
    return int(sum(len(p["idx"]) for p in parts))


def check_decimated_faces(dec, faces) -> None:
    """The decimate has to land near the budget: over WARN_OVER x it warns, over FAIL_OVER x it fails (the caller
    keeps the raw GLB)."""
    n = _face_count(dec)
    if n is None or n <= faces * WARN_OVER:
        return
    if n > faces * FAIL_OVER:
        _fail(f"the decimated mesh still has {n:,} faces, more than twice --faces {faces:,}, so the prop was not "
              "written; try a different --faces, or --from-raw on the kept raw GLB")
    print(f"warning: the decimated mesh has {n:,} faces, over --faces {faces:,}; accepted", file=sys.stderr)


def fit_glb(src, dst, fw_m: float, fh_m: float) -> int:
    """Rewrite a GLB with its base at y = 0, centred on x and z, uniformly scaled to fit fw_m x fh_m (width in x,
    depth in z). Returns the face count. Every primitive, its UVs, vertex colours and base-colour texture are kept."""
    parts, mats, _ = mesh3d._load_glb_parts(src)
    if not parts:
        _fail("the decimated GLB has no triangle meshes")
    allpos = np.concatenate([p["pos"] for p in parts])
    lo, hi = allpos.min(axis=0), allpos.max(axis=0)
    ex, ez = hi[0] - lo[0], hi[2] - lo[2]
    fits = [v for v in (fw_m / ex if ex > 1e-9 else None, fh_m / ez if ez > 1e-9 else None) if v]
    s = min(fits) if fits else 1.0
    mid = ((lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2)
    materials, nodes = {}, []
    for p in parts:
        pos = np.stack([(p["pos"][:, 0] - mid[0]) * s, (p["pos"][:, 1] - lo[1]) * s,
                        (p["pos"][:, 2] - mid[1]) * s], axis=1)
        mname = f"prop mat{p['mat']}" if p["mat"] is not None else "prop default"
        materials.setdefault(mname, mats.get(p["mat"]) or Material())
        if p["nrm"] is None:
            mesh = flat_shaded(pos, p["idx"], material=mname, uvs=p["uv"], colors=p["col"])
        else:
            mesh = Mesh(positions=pos.astype(np.float32), normals=p["nrm"].astype(np.float32), uvs=p["uv"],
                        colors=p["col"], indices=p["idx"].astype(np.uint32), material=mname)
        nodes.append(Node(p["name"], mesh))
    write_glb(nodes, materials, dst)
    return int(sum(len(p["idx"]) for p in parts))


def _stage(final: Path, data: bytes) -> str:
    fd, tmp = tempfile.mkstemp(dir=final.parent, prefix=final.name + ".", suffix=".tmp")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return tmp


def _extent(path):
    """The sorted x, y, z extents of a GLB's meshes, or None when it cannot be read."""
    try:
        parts, _, _ = mesh3d._load_glb_parts(path)
        pos = np.concatenate([p["pos"] for p in parts])
    except (mesh3d._Unsupported, OSError, ValueError):
        return None
    return np.sort(pos.max(axis=0) - pos.min(axis=0))


def check_decimated_bounds(raw, decimated) -> None:
    """Exit 1 when decimation changed the size by more than a factor of 2 on any axis (a broken collapse)."""
    before, after = _extent(raw), _extent(decimated)
    if before is None or after is None:
        return
    for b, a in zip(before, after):
        if b > 1e-9 and not 0.5 <= a / b <= 2.0:
            _fail("the decimated mesh is not the same size as the original (its bounds changed by more than 2x), so "
                  "the prop was not written; try a higher --faces, or --from-raw on the kept raw GLB")


def _raw_record_path(raw: Path) -> Path:
    return raw.with_name(raw.name + ".json")


def _read_raw_record(raw: Path) -> dict:
    try:
        data = json.loads(_raw_record_path(raw).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep_raw(out: Path, raw_glb: Path, models, prompt, seed, image_name) -> Path:
    """Keep image3d's raw GLB as PROP.raw.glb plus PROP.raw.glb.json beside the wanted output, atomically."""
    kept = out.with_name(out.stem + ".raw.glb")
    kept_rec = _raw_record_path(kept)
    artcommon.make_dirs(out.parent)
    gen_record = {"models": models, "prompt": prompt, "seed": seed, "image": image_name, "source": "image3d"}
    tmp = _stage(kept, raw_glb.read_bytes())
    try:
        tmp_rec = _stage(kept_rec, (json.dumps(gen_record, indent=2, ensure_ascii=False) + chr(10)).encode("utf-8"))
    except BaseException:
        os.unlink(tmp)
        raise
    os.replace(tmp, kept)
    os.replace(tmp_rec, kept_rec)
    return kept


def _body(*, prompt, image, faces, cells, out, place, at, level_id, rot, label, kind, loras, personal, seed,
          from_raw=None) -> int:
    cw, chh = assets.parse_cells(cells)
    if faces < MIN_FACES:
        _fail(f"--faces must be at least {MIN_FACES}, got {faces}")
    out = Path(out)
    if out.is_dir():
        _fail(f"--out must be a file such as PROP.glb, not a folder: {out}")
    if out.suffix.lower() != ".glb":
        _fail(f"--out must end in .glb, got {out.name}")
    if at and not place:
        _fail("--at needs --place LAYOUT.json")
    if place and not at:
        _fail("--place needs --at COL,ROW")
    has_alpha = True
    if image is not None:
        image = Path(image)
        if not image.is_file():
            _fail(f"the image {image} does not exist")
        if loras:
            _fail("--lora applies to the image made from --prompt; it has no effect with --image")
        has_alpha = assets.has_real_alpha(assets._open_rgba(image))
    if from_raw is not None:
        from_raw = Path(from_raw)
        if not from_raw.is_file() or from_raw.suffix.lower() != ".glb":
            _fail(f"--from-raw needs the kept raw .glb file, got {from_raw}")
        if loras:
            _fail("--lora applies to generation; it has no effect with --from-raw")
    use_loras = artcommon.gate_loras(loras, commercial=not personal) if prompt else []

    lay = lay_path = level = None
    entry_asset = None
    col = row = fw = fh = 0
    if place:
        lay_path = Path(place)
        col, row = assets.parse_at(at)
        lay = assets._load_layout(lay_path)
        try:
            level = guides.find_level(lay, level_id)
        except guides.UnknownLevel as e:
            _fail(str(e))
        if not lay.grid.contains_cell(col, row):
            _fail(f"cell {col},{row} is outside the {lay.grid.cols}x{lay.grid.rows} grid")
        fw, fh = round(cw * lay.grid.px), round(chh * lay.grid.px)
        entry_asset = artcommon.rel_to(out, lay_path.resolve().parent)
        trial = layout_mod.Layout(copy.deepcopy(lay.data))
        assets.add_prop(trial, guides.find_level(trial, level_id), kind=kind, label=label, c=col, r=row, fw=fw, fh=fh,
                        rot=rot, asset=entry_asset)
        before = set(layout_mod.errors_of(layout_mod.validate(lay)))
        new = [m for m in layout_mod.errors_of(layout_mod.validate(trial)) if m not in before]
        if new:
            _fail("the prop does not fit the map, nothing changed:\n" + "\n".join(new))

    record_path = out.with_name(out.name + ".json")
    print(LICENCE_NOTE.format(record=record_path.name))   # before the GPU work, so a long run never hides it
    work = Path(tempfile.mkdtemp(prefix="tmaps-prop3d-"))
    tmps, created = [], []
    try:
        if from_raw is not None:
            raw_glb = from_raw
            gen = _read_raw_record(raw_glb)
            prompt, seed, image_name = gen.get("prompt"), gen.get("seed"), gen.get("image")
            models = gen.get("models")
            if not isinstance(models, list) or not models:
                models = models_record(prompted=False, has_alpha=True)
                print(f"note: no {_raw_record_path(raw_glb).name} beside the raw GLB, so only image3d's own models "
                      "are recorded; add the picture models by hand if they matter", file=sys.stderr)
        else:
            image_name = image.name if image is not None else None
            seed = artcommon.choose_seed(seed)
            if prompt:
                print(f"seed {seed}")
                raw_png = assets._txt2img(f"{prompt}, {PROMPT_SUFFIX}", seed, use_loras, work, "p3d")
                source = assets._cutout(raw_png, work, "cut")
            else:
                source = image
            res = _run_step(["image3d", "--image", source, "--out", work, "--name", "mesh", "--seed", seed])
            raw_glb = _glb_output(res)
            if not raw_glb.is_file():
                _fail("image3d reported a GLB that is not on disk")
            models = models_record(prompted=bool(prompt), has_alpha=has_alpha, loras=use_loras)
            if not prompt:
                seed = None                                    # image3d ignores the seed for a picture
        created = artcommon.make_dirs(out.parent)

        if tools.blender() is None:
            if from_raw is None:
                kept = _keep_raw(out, raw_glb, models, prompt, seed, image_name)
                created = []
                n = _face_count(kept)
                heavy = f"{n:,} faces" if n else "far more faces than a tabletop prop needs (about 700,000)"
                print(f"kept the raw, heavy GLB ({heavy}) as {kept}; it is not decimated, so it is not the prop; "
                      f"once Blender is set up, finish it with --from-raw {kept.name}, which needs no GPU work",
                      file=sys.stderr)
            print(tools.missing_message(), file=sys.stderr)
            return 2

        try:
            dec = work / "decimated.glb"
            proc = tools.run_blender(DECIMATE_SCRIPT, [raw_glb, dec, faces])
            if proc.returncode != 0 or not dec.is_file():
                tail = ((proc.stderr or "") + (proc.stdout or "")).strip().splitlines()[-3:]
                _fail("Blender could not decimate the GLB" + (": " + " | ".join(tail) if tail else ""))
            check_decimated_bounds(raw_glb, dec)
            check_decimated_faces(dec, faces)
            fitted = work / "fitted.glb"
            try:
                n_faces = fit_glb(dec, fitted, cw * CELL_M, chh * CELL_M)
            except (mesh3d._Unsupported, ValueError) as e:
                _fail(f"cannot read the decimated GLB: {e}")
            record = {"models": models, "prompt": prompt, "faces": n_faces, "source": "image3d"}
            if seed is not None:
                record["seed"] = seed
            if image_name:
                record["image"] = image_name
            tmp_glb = _stage(out, fitted.read_bytes())
            tmps.append(tmp_glb)
            tmp_rec = _stage(record_path, (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            tmps.append(tmp_rec)
            entry = None
            if place:
                entry = assets.add_prop(lay, level, kind=kind, label=label, c=col, r=row, fw=fw, fh=fh, rot=rot,
                                        asset=entry_asset)
                entry["models"] = copy.deepcopy(models)
            code = artcommon.commit_files([(tmp_glb, out), (tmp_rec, record_path)], lay, lay_path)
            tmps.clear()
            if code:
                artcommon.remove_dirs(created)
                return code
            created = []
            print(f"output {out.resolve()}")
            print(f"output {record_path.resolve()}")
            print(f"{n_faces} faces; footprint {cw}x{chh} cells (the prop fits inside it, keeping its proportions)")
            if place:
                print(f"placed {entry['id']} on level {level['id']} at cell {col},{row}; "
                      "export the scene again to see it")
            return 0
        except Exception:
            if from_raw is None:        # the image3d result cost GPU time: never lose it to a later failure
                kept = _keep_raw(out, raw_glb, models, prompt, seed, image_name)
                created = []
                print(f"image3d's result is kept as {kept} (with {kept.name}.json); it is the raw, heavy mesh, not "
                      f"the prop. Fix the problem above, then finish it with --from-raw {kept.name}, which needs "
                      "no GPU work", file=sys.stderr)
            raise
    finally:
        for t in tmps:
            try:
                os.unlink(t)
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
        artcommon.remove_dirs(created)


def prop3d(*, prompt=None, image=None, faces=DEFAULT_FACES, cells="1x1", out, place=None, at=None, level_id=None,
           rot=0.0, label=None, kind="prop", loras=(), personal=False, seed=None, from_raw=None) -> int:
    """Make a 3D prop GLB. Returns the exit code (0 ok, 1 bad input or failure, 2 a needed skill or tool is
    missing, 3/5/7 passed through from local-ai-art). ``from_raw`` finishes a prop from the raw GLB kept after a
    Blender failure (decimate, fit, record, place) without any local-ai-art step."""
    given = [bool(prompt and str(prompt).strip()), bool(image), bool(from_raw)]
    if sum(given) != 1:
        print("give exactly one of --prompt TEXT, --image PATH or --from-raw RAW.glb", file=sys.stderr)
        return 1
    if image is not None and sidecar.refuse_if_user_stl(image):   # rule 7.6, before any engine call
        return 1
    if not from_raw:
        try:
            engine.require_art()
        except SystemExit as e:
            return int(e.code or 2)
    try:
        return _body(prompt=prompt, image=image, faces=faces, cells=cells, out=out, place=place, at=at,
                     level_id=level_id, rot=rot, label=label, kind=kind, loras=loras, personal=personal, seed=seed,
                     from_raw=from_raw)
    except ArtError as e:
        if str(e):
            print(e, file=sys.stderr)
        return e.code
