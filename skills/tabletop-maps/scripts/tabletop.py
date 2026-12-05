"""tabletop-maps command line. Run it through tabletop.ps1, which finds the right Python.

Exit codes: 0 ok, 1 failed check or bad input, 2 not set up or a needed skill or tool is missing,
5 a local-ai-art licence refusal (passed through unchanged).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves the script folder off sys.path


def _utf8_streams():
    """Print UTF-8 whatever the console code page is: a map name or path may hold any character, and
    PYTHONIOENCODING is not set when the launcher runs this."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # a replaced stream (tests, embedding) may lack it
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):  # a closed or detached stream: leave it alone
                pass


_utf8_streams()

from tmaps import __version__  # noqa: E402


def cmd_version(args) -> int:
    print(f"tabletop-maps {__version__}")
    return 0


def _report(problems: list[str], kind: str) -> int:
    """Print every problem; warnings alone still pass."""
    from tmaps import layout

    errors = layout.errors_of(problems)
    for m in problems:
        print(m)
    if errors:
        print(f"{kind}: {len(errors)} problem{'s' if len(errors) != 1 else ''}")
        return 1
    print("ok" if not problems else f"ok ({len(problems)} warning{'s' if len(problems) != 1 else ''})")
    return 0


def cmd_brief_check(args) -> int:
    from tmaps import brief

    return _report(brief.check(args.path), "brief")


def cmd_layout_check(args) -> int:
    from tmaps import layout

    try:
        lay = layout.load(args.path)
        problems = layout.validate(lay)
    except layout.LayoutError as e:
        print(f"{e}")
        return 1
    if not layout.errors_of(problems):
        g = lay.grid
        w, h = g.size_px
        print(f"size {w}x{h} px ({g.type} {g.cols}x{g.rows} @ {g.px})")
    return _report(problems, "layout")


def cmd_layout_gen(args) -> int:
    from tmaps import brief as brief_mod, gen, layout

    try:
        brief = brief_mod.load_brief(args.brief)
    except brief_mod.BriefError as e:
        for m in e.problems:
            print(m)
        return 1
    kind = args.kind or brief.get("kind")
    if not kind:
        print("no map kind: pass --kind dungeon|cave|outdoor|building|district or set kind in the brief")
        return 1
    if kind not in gen.KINDS:
        print(f"layout gen supports {', '.join(gen.KINDS)}")
        return 1
    try:
        lay = gen.generate(kind, brief, args.seed, roof=args.roof, interiors=args.interiors)
    except ValueError as e:
        print(f"cannot generate: {e}")
        return 1
    problems = layout.errors_of(layout.validate(lay))
    if problems:
        for m in problems:
            print(m)
        return 1
    n = brief.get("levels", 1)
    if n > 1 and kind != "building":
        print(f"note: the brief asks for {n} levels; "
              + ("a district is one level" if kind == "district" else "this kind generates level 1 only"))
    if args.roof and kind != "building":
        print("note: --roof applies to building only")
    if args.interiors and kind != "district":
        print("note: --interiors applies to district only")
    for m in lay.data.get("meta", {}).get("notes", []):
        print(f"note: {m}")
    layout.save(lay, args.out)
    print(f"seed {args.seed}")
    print(f"wrote {args.out}")
    return 0


def _load_valid(path):
    """The layout at `path`, or None after printing why it cannot be used (exit 1)."""
    from tmaps import layout

    try:
        lay = layout.load(path)
    except layout.LayoutError as e:
        print(f"{e}")
        return None
    except (OSError, ValueError) as e:
        print(f"cannot read {path}: {e}")
        return None
    errors = layout.errors_of(layout.validate(lay))
    for m in errors:
        print(m)
    if errors:
        print(f"layout: {len(errors)} problem{'s' if len(errors) != 1 else ''}")
        return None
    return lay


def cmd_guides(args) -> int:
    from pathlib import Path

    from tmaps import guides

    lay = _load_valid(args.path)
    if lay is None:
        return 1
    try:
        paths = guides.render_guides(lay, args.level, args.out)
    except guides.UnknownLevel as e:
        print(e)
        return 1
    for p in paths.values():
        print(f"output {Path(p).resolve()}")
    return 0


def cmd_layout_show(args) -> int:
    from pathlib import Path

    from tmaps import guides

    lay = _load_valid(args.path)
    if lay is None:
        return 1
    try:
        out = guides.render_preview(lay, args.level, args.out)
    except guides.UnknownLevel as e:
        print(e)
        return 1
    full, shown = lay.grid.size_px, guides.preview_size(lay)
    if shown != full:
        print(f"preview scaled down to {shown[0]}x{shown[1]} (map is {full[0]}x{full[1]}) to stay within "
              f"{guides.PREVIEW_MAX_PX} px on the long side")
    print(f"output {Path(out).resolve()}")
    return 0


def cmd_paint(args) -> int:
    from tmaps import paint

    return paint.paint(args.path, level_id=args.level, style=args.style, model=args.model, loras=args.lora or [],
                       mode=args.mode, denoise=args.denoise, seed=args.seed, out=args.out, brief_path=args.brief,
                       personal=args.personal, prepass=not args.no_prepass)


def cmd_token(args) -> int:
    from tmaps import assets

    return assets.token(prompt=args.prompt, image=args.image, ring=args.ring, size=args.size, grid=args.grid,
                        out=args.out, loras=args.lora or [], personal=args.personal, seed=args.seed,
                        backdrop=args.backdrop)


def cmd_prop(args) -> int:
    from tmaps import assets

    return assets.prop(prompt=args.prompt, kind=args.kind, cells=args.cells, out=args.out, place=args.place,
                       at=args.at, level_id=args.level, rot=args.rot, label=args.label, grid=args.grid,
                       loras=args.lora or [], personal=args.personal, seed=args.seed)


def cmd_prop3d(args) -> int:
    from tmaps import prop3d

    return prop3d.prop3d(prompt=args.prompt, image=args.image, faces=args.faces, cells=args.cells, out=args.out,
                         place=args.place, at=args.at, level_id=args.level, rot=args.rot, label=args.label,
                         kind=args.kind, loras=args.lora or [], personal=args.personal, seed=args.seed,
                         from_raw=args.from_raw)


def cmd_render3d_preview(args) -> int:
    from tmaps import render3d

    return render3d.preview(args.glb, out=args.out, view=args.view, size=args.size, engine=args.engine,
                            samples=args.samples, hide_roof=args.hide_roof)


def cmd_render3d_stl_token(args) -> int:
    from tmaps import render3d

    return render3d.stl_token(args.stl, out=args.out, ring=args.ring, px=args.px, grid=args.grid, view=args.view,
                              backdrop=args.backdrop, engine=args.engine, samples=args.samples, size=args.size)


def cmd_optimise(args) -> int:
    from tmaps import optimise

    return optimise.optimise(args.input, args.out, ktx2=args.ktx2, meshopt=args.meshopt, lod=args.lod)


def cmd_roof(args) -> int:
    from tmaps import assets

    return assets.roof(args.path, level_id=args.level, style=args.style, model=args.model, loras=args.lora or [],
                       mode=args.mode, denoise=args.denoise, seed=args.seed, brief_path=args.brief,
                       personal=args.personal, prepass=not args.no_prepass, out_dir=args.out_dir)


def cmd_anim(args) -> int:
    from tmaps import assets

    return assets.anim(args.path, material=args.material, out=args.out, level_id=args.level, seed=args.seed)


def _fail(args, message) -> int:
    """Report bad input for check/overlay: a JSON object with --json, plain text otherwise. Always exit 1."""
    import json

    if getattr(args, "json", False):
        print(json.dumps({"ok": False, "error": str(message)}, ensure_ascii=False))
    else:
        print(message)
    return 1


def _art_for(args):
    """(layout, art path) for check/overlay, or a message string when the input is unusable."""
    import contextlib
    import io

    from tmaps import check, guides

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lay = _load_valid(args.path)
    if lay is None:
        return buf.getvalue().strip()
    try:
        return lay, check.resolve_art(lay, args.path, args.level, args.art)
    except (check.CheckError, guides.UnknownLevel) as e:
        return str(e)


def cmd_check(args) -> int:
    import json

    from tmaps import check, guides

    found = _art_for(args)
    if isinstance(found, str):
        return _fail(args, found)
    lay, art = found
    try:
        res = check.check(lay, art, args.level)
    except (check.CheckError, guides.UnknownLevel) as e:
        return _fail(args, e)
    if args.json:
        print(json.dumps(res.to_json(), ensure_ascii=False))
        return 0 if res.ok else 1
    print(f"size {'ok' if res.size_ok else 'wrong'}")
    print("wall score " + ("none" if res.wall_score is None else f"{res.wall_score:.2f}")
          + (f" (pass at {check.WALL_PASS_SCORE:g})" if res.walls_judged else " (not judged)"))
    if res.weak_segments and res.walls_judged:   # unjudged: the list stays in --json only
        print("weak segments: " + ", ".join(str(i) for i in res.weak_segments))
    for n in res.notes:
        print(n)
    print("ok" if res.ok else "check: failed")
    return 0 if res.ok else 1


def cmd_overlay(args) -> int:
    from pathlib import Path

    from tmaps import check, guides

    args.json = False
    found = _art_for(args)
    if isinstance(found, str):
        return _fail(args, found)
    lay, art = found
    try:
        res = check.check(lay, art, args.level)
        out = check.overlay(lay, art, args.out, args.level, result=res)
    except (check.CheckError, guides.UnknownLevel) as e:
        return _fail(args, e)
    for n in res.notes:
        print(n)
    print(f"output {Path(out).resolve()}")
    return 0 if res.size_ok else 1


def _bed(text):
    """``220x220`` (mm) as (width, depth)."""
    import re

    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[xX]\s*(\d+(?:\.\d+)?)\s*", text or "")
    if not m or float(m.group(1)) <= 0 or float(m.group(2)) <= 0:
        raise ValueError(f"--bed must be WIDTHxDEPTH in mm, such as 220x220; got {text!r}")
    return float(m.group(1)), float(m.group(2))


def cmd_export(args) -> int:
    from tmaps import export, guides

    stl_opts = {"cell_mm": args.cell_mm, "bed": args.bed, "step_mm": args.step_mm, "clearance_mm": args.clearance_mm}
    if args.to != "stl" and any(v is not None for v in stl_opts.values()):
        print("--cell-mm, --bed, --step-mm and --clearance-mm are for --to stl only")
        return 1
    if args.bed is not None:
        try:
            stl_opts["bed"] = _bed(args.bed)
        except ValueError as e:
            print(e)
            return 1
    import math

    for flag, v, least in (("--cell-mm", args.cell_mm, "greater than 0"), ("--step-mm", args.step_mm, "0 or more"),
                           ("--clearance-mm", args.clearance_mm, "0 or more")):
        if v is not None and not (math.isfinite(v) and (v > 0 or (v == 0 and flag != "--cell-mm"))):
            print(f"{flag} must be a number {least}, got {v:g}")
            return 1
    lay = _load_valid(args.path)
    if lay is None:
        return 1
    if args.level is not None and not (args.to == "glb" and args.level == "all"):
        try:
            guides.find_level(lay, args.level)
        except guides.UnknownLevel as e:
            print(e)
            return 1
    return export.run(lay, args.path, args.to, args.out, level_id=args.level, allow_no_art=args.allow_no_art,
                      options=stl_opts if args.to == "stl" else None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tabletop.ps1", description="Tabletop RPG battle maps.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version", help="print the version (also the setup smoke test)").set_defaults(func=cmd_version)
    brief_cmd = sub.add_parser("brief", help="map brief commands")
    brief_sub = brief_cmd.add_subparsers(dest="brief_command", required=True)
    check = brief_sub.add_parser("check", help="print the problems in a map brief (exit 1 if any)")
    check.add_argument("path")
    check.set_defaults(func=cmd_brief_check)
    layout_cmd = sub.add_parser("layout", help="layout file commands")
    layout_sub = layout_cmd.add_subparsers(dest="layout_command", required=True)
    check = layout_sub.add_parser("check", help="print the problems in a layout file (exit 1 if any; warnings pass)")
    check.add_argument("path")
    check.set_defaults(func=cmd_layout_check)
    gen_cmd = layout_sub.add_parser("gen", help="generate a layout (dungeon, cave, outdoor, building or district) from a brief")
    gen_cmd.add_argument("--kind", help="dungeon, cave, outdoor, building or district (default: the brief's kind)")
    gen_cmd.add_argument("--brief", required=True)
    gen_cmd.add_argument("--seed", type=int, default=0, help="random seed (default 0, so runs repeat)")
    gen_cmd.add_argument("--roof", action="store_true", help="building: add a top roof level")
    gen_cmd.add_argument("--interiors", action="store_true", help="district: give each building rooms and doors")
    gen_cmd.add_argument("--out", required=True)
    gen_cmd.set_defaults(func=cmd_layout_gen)
    show = layout_sub.add_parser("show", help="draw a layout preview diagram (long side at most 2048 px)")
    show.add_argument("path")
    show.add_argument("--level", help="level id (default: the first)")
    show.add_argument("--out", required=True, help="preview PNG to write")
    show.set_defaults(func=cmd_layout_show)
    guides_cmd = sub.add_parser("guides", help="write seg/colour/lines/depth/wallmask guide images for a level")
    guides_cmd.add_argument("path")
    guides_cmd.add_argument("--level", help="level id (default: the first)")
    guides_cmd.add_argument("--out", required=True, help="folder for the guide images")
    guides_cmd.set_defaults(func=cmd_guides)
    paint_cmd = sub.add_parser("paint", help="paint a level's guides into a battle map through local-ai-art")
    paint_cmd.add_argument("path", help="layout file")
    paint_cmd.add_argument("--level", help="level id (default: the first)")
    paint_cmd.add_argument("--style", default="", help="style words for the prompt, as typed (default: the brief's own style field)")
    paint_cmd.add_argument("--model", help="checkpoint id (default: the profile's tabletop-map style, else sdxl_base)")
    paint_cmd.add_argument("--lora", action="append", metavar="NAME[:S]", help="a registered LoRA; repeatable")
    paint_cmd.add_argument("--mode", choices=("colour", "control"),
                           help="default: colour for a level with interior walls (a building level), else control")
    paint_cmd.add_argument("--denoise", type=float, help="override the mode's denoise (colour 0.65, control 0.9)")
    paint_cmd.add_argument("--seed", type=int)
    paint_cmd.add_argument("--brief", help="map brief (default: the layout's meta.brief)")
    paint_cmd.add_argument("--no-prepass", action="store_true",
                           help="skip the whole-map first pass that makes a map over 1024 px share one look across tiles")
    paint_cmd.add_argument("--personal", action="store_true", help="mark this map non-commercial (allows restricted LoRAs)")
    paint_cmd.add_argument("--out", required=True, help="MAP.png to write")
    paint_cmd.set_defaults(func=cmd_paint)
    token_cmd = sub.add_parser("token", help="make a circular token PNG from a prompt or an image through local-ai-art")
    src = token_cmd.add_mutually_exclusive_group(required=True)
    src.add_argument("--prompt", help="what the token shows (a portrait bust is generated, then cut out)")
    src.add_argument("--image", help="an existing image; one with transparency skips the cut-out")
    token_cmd.add_argument("--ring", default="gold", help="gold, silver, none or #rrggbb (default gold)")
    token_cmd.add_argument("--size", type=float, default=1.0, help="token size in cells, 0.25 to 20 (default 1)")
    token_cmd.add_argument("--backdrop", default="#3a3632", metavar="COLOR|none", help="#rrggbb disc under the subject, inside the ring, or none for transparent (default #3a3632)")
    token_cmd.add_argument("--grid", metavar="TYPE:PX", help="square, hex-flat or hex-pointy and cell px (default: the profile's grid, else square:70)")
    token_cmd.add_argument("--lora", action="append", metavar="NAME[:S]", help="a registered LoRA (with --prompt); repeatable")
    token_cmd.add_argument("--personal", action="store_true", help="mark this job non-commercial (allows restricted LoRAs)")
    token_cmd.add_argument("--seed", type=int)
    token_cmd.add_argument("--out", required=True, help="TOKEN.png to write")
    token_cmd.set_defaults(func=cmd_token)
    prop_cmd = sub.add_parser("prop", help="make a prop PNG scaled to a cell footprint; --place adds it to a layout")
    prop_cmd.add_argument("--prompt", required=True, help="what the prop is")
    prop_cmd.add_argument("--kind", default="prop", help="free text; common: furniture, tree, rock, barrel, crate, table, chest, statue, bush")
    prop_cmd.add_argument("--cells", default="1x1", metavar="WxH", help="footprint in cells (default 1x1)")
    prop_cmd.add_argument("--grid", metavar="TYPE:PX", help="cell size when not placing (default: the profile's grid); a placed prop uses the layout's grid")
    prop_cmd.add_argument("--place", metavar="LAYOUT.json", help="also add the prop to this layout's props")
    prop_cmd.add_argument("--at", metavar="COL,ROW", help="with --place: the cell the footprint is centred on")
    prop_cmd.add_argument("--level", help="with --place: level id (default: the first)")
    prop_cmd.add_argument("--rot", type=float, default=0.0, help="with --place: rotation in degrees")
    prop_cmd.add_argument("--label", help="with --place: the prop's label (default: its kind)")
    prop_cmd.add_argument("--lora", action="append", metavar="NAME[:S]", help="a registered LoRA; repeatable")
    prop_cmd.add_argument("--personal", action="store_true", help="mark this job non-commercial (allows restricted LoRAs)")
    prop_cmd.add_argument("--seed", type=int)
    prop_cmd.add_argument("--out", required=True, help="PROP.png to write")
    prop_cmd.set_defaults(func=cmd_prop)
    p3 = sub.add_parser("prop3d", help="make a 3D prop (GLB) from a prompt or an image through local-ai-art and Blender")
    p3.add_argument("--prompt", help="what the prop is (made into a picture first)")
    p3.add_argument("--image", help="an existing image of the prop instead of --prompt")
    p3.add_argument("--from-raw", metavar="RAW.glb", help="finish a prop from the PROP.raw.glb kept after Blender was missing or failed: "
                                                          "decimate, fit, record and place, with no local-ai-art step (no GPU)")
    p3.add_argument("--faces", type=int, default=20000, help="triangles after decimation (default 20000)")
    p3.add_argument("--cells", default="1x1", metavar="WxH", help="footprint in cells (default 1x1)")
    p3.add_argument("--kind", default="prop", help="with --place: the prop's kind")
    p3.add_argument("--place", metavar="LAYOUT.json", help="also add the prop to this layout's props")
    p3.add_argument("--at", metavar="COL,ROW", help="with --place: the cell the footprint is centred on")
    p3.add_argument("--level", help="with --place: level id (default: the first)")
    p3.add_argument("--rot", type=float, default=0.0, help="with --place: rotation in degrees")
    p3.add_argument("--label", help="with --place: the prop's label (default: its kind)")
    p3.add_argument("--lora", action="append", metavar="NAME[:S]", help="a registered LoRA for the picture; repeatable")
    p3.add_argument("--personal", action="store_true", help="mark this job non-commercial (allows restricted LoRAs)")
    p3.add_argument("--seed", type=int)
    p3.add_argument("--out", required=True, help="PROP.glb to write (PROP.glb.json goes beside it)")
    p3.set_defaults(func=cmd_prop3d)
    roof_cmd = sub.add_parser("roof", help="paint the roof level, then cut each roof into a transparent PNG (roof-N.png, roofs.json)")
    roof_cmd.add_argument("path", help="layout file")
    roof_cmd.add_argument("--level", default="roof", help="the roof level's id (default roof)")
    roof_cmd.add_argument("--style", default="", help="style words for the prompt, as for paint")
    roof_cmd.add_argument("--model", help="checkpoint id (default: as for paint)")
    roof_cmd.add_argument("--lora", action="append", metavar="NAME[:S]", help="a registered LoRA; repeatable")
    roof_cmd.add_argument("--mode", choices=("colour", "control"), default="control")
    roof_cmd.add_argument("--denoise", type=float)
    roof_cmd.add_argument("--seed", type=int)
    roof_cmd.add_argument("--brief", help="map brief (default: the layout's meta.brief)")
    roof_cmd.add_argument("--no-prepass", action="store_true",
                          help="skip the whole-map first pass for a roof map over 1024 px")
    roof_cmd.add_argument("--personal", action="store_true", help="mark this job non-commercial (allows restricted LoRAs)")
    roof_cmd.add_argument("--out-dir", required=True, help="folder for roof-map.png, roof-N.png and roofs.json")
    roof_cmd.set_defaults(func=cmd_roof)
    anim_cmd = sub.add_parser("anim", help="animate a tile of one material (needs local-ai-art's video models)")
    anim_cmd.add_argument("path", help="layout file (the level must already be painted)")
    anim_cmd.add_argument("--material", required=True, choices=("water", "lava", "fog", "torch"))
    anim_cmd.add_argument("--level", help="level id (default: the first)")
    anim_cmd.add_argument("--seed", type=int)
    anim_cmd.add_argument("--out", required=True, help="LAYER.webm to write (an unmasked LAYER.mp4 plus LAYER.mask.png when no ffmpeg with VP9 alpha is found)")
    anim_cmd.set_defaults(func=cmd_anim)
    check_cmd = sub.add_parser("check", help="test a painted map's walls and size against the layout (exit 1 on a fail)")
    check_cmd.add_argument("path", help="layout file")
    check_cmd.add_argument("--level", help="level id (default: the first)")
    check_cmd.add_argument("--art", help="MAP.png (default: the level's recorded map)")
    check_cmd.add_argument("--json", action="store_true", help="print one JSON object")
    check_cmd.set_defaults(func=cmd_check)
    overlay_cmd = sub.add_parser("overlay", help="draw the layout's grid, walls and lights over the painted map")
    overlay_cmd.add_argument("path", help="layout file")
    overlay_cmd.add_argument("--level", help="level id (default: the first)")
    overlay_cmd.add_argument("--art", help="MAP.png (default: the level's recorded map)")
    overlay_cmd.add_argument("--out", required=True, help="overlay PNG to write")
    overlay_cmd.set_defaults(func=cmd_overlay)
    export_cmd = sub.add_parser("export", help="export to Universal VTT, a Foundry VTT scene, Roll20, a generic package "
                                               "(which also holds a 3D scene, map.glb), a standalone 3D glb, or "
                                               "printable STL tiles")
    export_cmd.add_argument("path", help="layout file")
    export_cmd.add_argument("--to", required=True,
                            choices=("uvtt", "foundry", "roll20", "generic", "glb", "stl", "all"),
                            help="target; 'all' is uvtt, foundry, roll20 and generic (the generic package carries a 3D "
                                 "scene, map.glb); 'glb' writes only the 3D scene, as a textured glTF binary; 'stl' "
                                 "writes one level as printable tiles (tile_<r>_<c>.stl and PRINT.md, in mm)")
    export_cmd.add_argument("--level", help="level id (default: every level that has a painted map); with --to glb, "
                                            "'all' puts every level in one stacked map.glb")
    export_cmd.add_argument("--allow-no-art", action="store_true",
                            help="export a level with no painted map using its guide colours (a blockout); glb needs "
                                 "no flag (it uses vertex colours)")
    export_cmd.add_argument("--cell-mm", type=float,
                            help="stl: one cell in mm (side, or flat to flat on hex; default 25.4)")
    export_cmd.add_argument("--bed", help="stl: the printer bed, WIDTHxDEPTH in mm (default 220x220); every tile "
                                          "fits it with a 5 mm margin on every side")
    export_cmd.add_argument("--step-mm", type=float,
                            help="stl: the rise of one heights step in mm (default: the cell size, as one step is "
                                 "5 ft like one cell)")
    export_cmd.add_argument("--clearance-mm", type=float,
                            help="stl: how far each tile's edge is set back along a seam with its neighbour (default "
                                 "0.2, so neighbours have a 0.4 mm gap); the map's own edges are not set back")
    export_cmd.add_argument("--out", required=True,
                            help="folder; each target writes into a sub-folder named after it "
                                 "(uvtt, foundry, roll20, generic, glb), and stl into stl (stl\\<level> for each "
                                 "level of a several-level layout)")
    export_cmd.set_defaults(func=cmd_export)
    r3_cmd = sub.add_parser("render3d", help="Blender renders: a 3D map preview, or a token from an STL miniature you own")
    r3_sub = r3_cmd.add_subparsers(dest="render3d_command", required=True)
    engine_help = "cycles = CPU only (default, no GPU needed); eevee = faster, uses the GPU"
    prev = r3_sub.add_parser("preview", help="render a map's 3D scene (map.glb) as an isometric or top picture (needs Blender)")
    prev.add_argument("glb", help="the scene, such as the map.glb the export command's glb target writes")
    prev.add_argument("--view", choices=("iso", "top"), default="iso", help="iso (orthographic, 35.264 degrees up, 45 round; default) or top")
    prev.add_argument("--size", default="1600x1000", metavar="WxH", help="image size in px (default 1600x1000)")
    prev.add_argument("--engine", choices=("cycles", "eevee"), default="cycles", help=engine_help)
    prev.add_argument("--samples", type=int, default=32, help="Cycles samples (default 32; the denoiser cleans the rest)")
    prev.add_argument("--hide-roof", action="store_true", help="leave out the roof nodes (named roof ...) so the picture looks into the rooms (default: roofs shown)")
    prev.add_argument("--out", required=True, help="PREVIEW.png to write")
    prev.set_defaults(func=cmd_render3d_preview)
    stl = r3_sub.add_parser("stl-token", help="make a token from a miniature STL you own, with Blender; never sent to AI (needs Blender)")
    stl.add_argument("stl", help="the miniature's .stl file")
    stl.add_argument("--ring", default="gold", help="gold, silver, none or #rrggbb (default gold)")
    stl.add_argument("--px", type=int, help="token diameter in px (default 280, or the --grid cell size when --grid is given)")
    stl.add_argument("--size", type=float, metavar="CELLS", help="token diameter in cells of the grid (0.25 to 20; a large creature is 2 or 3); not with --px")
    stl.add_argument("--grid", metavar="TYPE:PX", help="square, hex-flat or hex-pointy and cell px (default: the profile's grid, else square:70); sets the canvas shape")
    stl.add_argument("--view", choices=("top", "front"), default="top", help="top (default) or front")
    stl.add_argument("--backdrop", default="#3a3632", metavar="COLOR|none", help="#rrggbb disc under the miniature, inside the ring, or none for transparent (default #3a3632)")
    stl.add_argument("--engine", choices=("cycles", "eevee"), default="cycles", help=engine_help)
    stl.add_argument("--samples", type=int, default=32, help="Cycles samples (default 32)")
    stl.add_argument("--out", required=True, help="TOKEN.png to write (TOKEN.png.source.json goes beside it)")
    stl.set_defaults(func=cmd_render3d_stl_token)
    opt_cmd = sub.add_parser("optimise", help="optionally shrink a GLB: KTX2 textures, meshopt, LODs; prints a GPU byte estimate "
                                              "(needs Node, gltf-transform and, for --ktx2, KTX-Software; installs nothing)")
    opt_cmd.add_argument("input", help="the GLB to optimise")
    opt_cmd.add_argument("--ktx2", action="store_true", help="compress textures to KTX2 (UASTC for normal/occlusion/metal-rough, ETC1S for colour)")
    opt_cmd.add_argument("--meshopt", action="store_true", help="compress geometry with meshopt")
    opt_cmd.add_argument("--lod", metavar="R1,R2", help="also write simplified copies at these vertex ratios, e.g. 0.5,0.25 "
                                                       "(OUT.lod1.glb, OUT.lod2.glb)")
    opt_cmd.add_argument("--out", required=True, help="OUT.glb to write")
    opt_cmd.set_defaults(func=cmd_optimise)
    return parser


def main(argv=None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as stop:
        # argparse exits 2 for bad usage; here 2 means "not set up", and bad input is 1.
        return 0 if stop.code in (0, None) else 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
