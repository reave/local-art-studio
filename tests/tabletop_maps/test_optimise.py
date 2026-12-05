import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

import tabletop
from tmaps import gltf as G
from tmaps import optimise as O
from tmaps import profile

from .test_gltf import png_bytes, quad_mesh


def quad_glb(path, w=64, h=32):
    G.write_glb([G.Node("floor", quad_mesh())], {"floor": G.Material(base_color_png=png_bytes(w, h))}, path)
    return path


def ktx2_blob(width, height, level_lengths, vk_format=37, scheme=0, uncompressed=None):
    """A synthetic KTX2 header plus level index (the data after it is not read)."""
    n = len(level_lengths)
    head = O.KTX2_MAGIC + struct.pack("<9I", vk_format, 1, width, height, 0, 0, 1, n, scheme)
    head += struct.pack("<4I2Q", 0, 0, 0, 0, 0, 0)               # dfd and kvd offsets/lengths, sgd offset/length
    assert len(head) == 80
    index = b""
    for i, ln in enumerate(level_lengths):
        un = uncompressed[i] if uncompressed else ln
        index += struct.pack("<3Q", 0, ln, un)
    return head + index


def raw_glb(path, doc, blob):
    """A GLB from a hand-written JSON document and a binary chunk."""
    jb = json.dumps(doc).encode()
    jb += b" " * (-len(jb) % 4)
    blob = blob + b"\0" * (-len(blob) % 4)
    total = 12 + 8 + len(jb) + 8 + len(blob)
    path.write_bytes(struct.pack("<III", G.GLB_MAGIC, 2, total) + struct.pack("<II", len(jb), G.CHUNK_JSON) + jb
                     + struct.pack("<II", len(blob), G.CHUNK_BIN) + blob)
    return path


# ---------------------------------------------------------------------------- the estimate
def test_estimate_on_the_quad_matches_a_hand_calculation(tmp_path):
    glb = quad_glb(tmp_path / "quad.glb", 64, 32)
    est = O.estimate_gpu_bytes(glb)
    # 2 triangles, flat shaded -> 6 vertices: POSITION 6x12, NORMAL 6x12, TEXCOORD_0 6x8, COLOR_0 6x4
    assert est["vertex_bytes"] == 6 * 12 + 6 * 12 + 6 * 8 + 6 * 4 == 216
    assert est["index_bytes"] == 6 * 4 == 24                       # six uint32 indices
    assert est["texture_bytes"] == 64 * 32 * 4 * 4 // 3 == 10922    # RGBA8 with the mip chain
    assert est["total_bytes"] == 216 + 24 + 10922
    assert est["file_bytes"] == glb.stat().st_size
    assert est["textures"][0]["format"] == "rgba8" and (est["textures"][0]["width"], est["textures"][0]["height"]) == (64, 32)


def test_ktx2_header_parsing_uncompressed_levels():
    k = O.parse_ktx2(ktx2_blob(8, 8, [256, 64, 16]))
    assert (k["width"], k["height"], k["vk_format"], k["supercompression"]) == (8, 8, 37, 0)
    assert [lv["stored"] for lv in k["levels"]] == [256, 64, 16]
    assert k["gpu_bytes"] == 336


def test_ktx2_zstd_levels_count_uncompressed_size():
    k = O.parse_ktx2(ktx2_blob(8, 8, [100, 30], scheme=2, uncompressed=[256, 64]))
    assert k["supercompression"] == 2 and k["gpu_bytes"] == 320


def test_ktx2_basis_data_is_counted_as_bc7():
    # vkFormat 0 = Basis Universal; 16x16 -> 16 + 4 + 1 blocks of 16 bytes (three levels)
    k = O.parse_ktx2(ktx2_blob(16, 16, [40, 20, 10], vk_format=0, scheme=1, uncompressed=[0, 0, 0]))
    assert k["gpu_bytes"] == (16 + 4 + 1) * 16 == 336


@pytest.mark.parametrize("data", [b"", b"not a ktx", O.KTX2_MAGIC + b"\0" * 10,
                                  ktx2_blob(8, 8, [256, 64, 16])[:90]])
def test_ktx2_rejects_garbage_and_cut_off_files(data):
    with pytest.raises(ValueError):
        O.parse_ktx2(data)


def test_estimate_reads_a_ktx2_image_and_a_meshopt_style_file(tmp_path):
    """Accessor sizes come from the JSON, so a file whose geometry buffers hold compressed bytes still estimates."""
    ktx = ktx2_blob(8, 8, [256, 64, 16])
    doc = {"asset": {"version": "2.0"},
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2}]}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 100, "type": "VEC3"},
                         {"bufferView": 0, "componentType": 5122, "count": 100, "type": "VEC3", "normalized": True},
                         {"bufferView": 0, "componentType": 5123, "count": 300, "type": "SCALAR"}],
           "images": [{"bufferView": 1, "mimeType": "image/ktx2", "name": "colour"}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 4800},     # claims more than the buffer holds
                           {"buffer": 0, "byteOffset": 0, "byteLength": len(ktx)}],
           "buffers": [{"byteLength": len(ktx)}]}
    est = O.estimate_gpu_bytes(raw_glb(tmp_path / "m.glb", doc, ktx))
    assert est["vertex_bytes"] == 100 * 12 + 100 * 6
    assert est["index_bytes"] == 600
    assert est["texture_bytes"] == 336 and est["textures"][0]["format"] == "ktx2"


def test_shared_accessors_are_counted_once(tmp_path):
    prim = {"attributes": {"POSITION": 0}, "indices": 1}
    doc = {"asset": {"version": "2.0"}, "meshes": [{"primitives": [prim]}, {"primitives": [prim]}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
                         {"bufferView": 0, "componentType": 5125, "count": 6, "type": "SCALAR"}],
           "bufferViews": [{"buffer": 0, "byteLength": 8}], "buffers": [{"byteLength": 8}]}
    est = O.estimate_gpu_bytes(raw_glb(tmp_path / "s.glb", doc, b"\0" * 8))
    assert (est["vertex_bytes"], est["index_bytes"], est["texture_bytes"]) == (48, 24, 0)


# ---------------------------------------------------------------------------- tools, P11
@pytest.fixture
def which_table(monkeypatch):
    table = {}
    monkeypatch.setattr(O.shutil, "which", lambda name, *a, **k: table.get(name))
    return table


def test_resolution_prefers_path_and_never_probes_npx(which_table, monkeypatch):
    which_table.update({"gltf-transform": "C:/npm/gltf-transform.cmd", "npx": "C:/node/npx.cmd"})
    monkeypatch.setattr(O, "_run", lambda *a, **k: pytest.fail("npx must not be run when PATH has gltf-transform"))
    assert O.resolve_gltf_transform() == ["C:/npm/gltf-transform.cmd"]


def test_resolution_uses_the_profile_path_second(which_table, monkeypatch, tmp_path):
    exe = tmp_path / "gt.cmd"
    exe.write_text("@echo off\n")
    profile.save({"gltf_transform": str(exe)})
    which_table["npx"] = "C:/node/npx.cmd"
    monkeypatch.setattr(O, "_run", lambda *a, **k: pytest.fail("npx must not be run when the profile has a path"))
    assert O.resolve_gltf_transform() == [str(exe)]


def test_a_profile_path_that_does_not_exist_is_ignored(which_table, monkeypatch, tmp_path):
    profile.save({"gltf_transform": str(tmp_path / "gone.cmd")})
    assert O.resolve_gltf_transform() is None


def test_resolution_falls_back_to_npx_no_install_only_when_cached(which_table, monkeypatch):
    which_table["npx"] = "C:/node/npx.cmd"
    seen = []

    def fake_run(cmd, timeout_s=0):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "4.5.1", "")

    monkeypatch.setattr(O, "_run", fake_run)
    assert O.resolve_gltf_transform() == ["C:/node/npx.cmd", "--no-install", "@gltf-transform/cli"]
    assert seen == [["C:/node/npx.cmd", "--no-install", "@gltf-transform/cli", "--version"]]
    assert all("--yes" not in c and "-y" not in c for c in seen)


def test_resolution_is_none_when_the_npx_cache_is_empty(which_table, monkeypatch):
    which_table["npx"] = "C:/node/npx.cmd"
    monkeypatch.setattr(O, "_run", lambda cmd, timeout_s=0: subprocess.CompletedProcess(cmd, 1, "", "npx canceled"))
    assert O.resolve_gltf_transform() is None


def test_resolution_is_none_without_node_tools(which_table):
    assert O.resolve_gltf_transform() is None


# ---------------------------------------------------------------------------- command lines
@pytest.fixture
def fake_tools(monkeypatch, which_table):
    """Tools resolve; the runner copies each step's input to its output and records the command."""
    which_table.update({"node": "C:/node/node.exe", "ktx": "C:/ktx/ktx.exe"})
    monkeypatch.setattr(O, "resolve_gltf_transform", lambda: ["gt"])
    monkeypatch.setattr(O, "ktx_status", lambda: ("C:/ktx/ktx.exe", "4.4.1"))
    calls = []
    state = {"fail_on": None}

    def fake_run(cmd, timeout_s=0):
        calls.append([str(c) for c in cmd])
        if state["fail_on"] and cmd[1] == state["fail_on"][0]:
            state["fail_on"] = (state["fail_on"][0], state["fail_on"][1] - 1)
            if state["fail_on"][1] <= 0:
                return subprocess.CompletedProcess(cmd, 3, "", "boom: bad texture\nsecond line")
        shutil.copyfile(cmd[2], cmd[3])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(O, "_run", fake_run)
    return calls, state


def shape(calls):
    """Each call as [subcommand, *flags] (the in/out paths are temp files)."""
    return [[c[1], *c[4:]] for c in calls]


@pytest.mark.parametrize("kwargs,expected", [
    (dict(ktx2=True), [["uastc", "--slots", O.UASTC_SLOTS, "--zstd", "18"], ["etc1s"]]),
    (dict(meshopt=True), [["meshopt", "--level", "high"]]),
    (dict(lod="0.5,0.25"), [["simplify", "--ratio", "0.5", "--error", "0.01"],
                            ["simplify", "--ratio", "0.25", "--error", "0.01"]]),
    (dict(ktx2=True, meshopt=True, lod="0.5"),
     [["uastc", "--slots", O.UASTC_SLOTS, "--zstd", "18"], ["etc1s"], ["meshopt", "--level", "high"],
      ["simplify", "--ratio", "0.5", "--error", "0.01"]]),
])
def test_command_lines_for_each_flag_combination(fake_tools, tmp_path, kwargs, expected):
    calls, _ = fake_tools
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", **kwargs) == 0
    assert shape(calls) == expected
    assert all(c[0] == "gt" for c in calls)


def test_steps_chain_textures_then_meshopt_then_every_lod_from_the_full_size_file(fake_tools, tmp_path):
    calls, _ = fake_tools
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", ktx2=True, meshopt=True, lod="0.5,0.25") == 0
    uastc, etc1s, meshopt, lod1, lod2 = calls
    assert Path(uastc[2]).name == O.WORK_INPUT and Path(uastc[2]).parent == Path(uastc[3]).parent
    assert etc1s[2] == uastc[3] and meshopt[2] == etc1s[3]
    assert lod1[2] == meshopt[3] and lod2[2] == meshopt[3]            # both LODs start from the meshopt output
    assert [c[1] for c in calls] == ["uastc", "etc1s", "meshopt", "simplify", "simplify"]


def test_lod_files_are_named_after_the_output(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")
    out = tmp_path / "sub" / "map.glb"
    assert O.optimise(src, out, lod="0.5,0.25") == 0
    assert out.is_file() and (tmp_path / "sub" / "map.lod1.glb").is_file() and (tmp_path / "sub" / "map.lod2.glb").is_file()
    text = capsys.readouterr().out
    assert "before: GPU about" in text and "after: GPU about" in text and "after map.lod2.glb" in text
    assert text.count("output ") == 3
    assert sorted(p.name for p in out.parent.iterdir()) == ["map.glb", "map.lod1.glb", "map.lod2.glb"]


def test_lod_ratios_are_validated():
    for bad in ("1.5", "0", "1", "-0.2", "abc", "0.5,x"):
        with pytest.raises(ValueError):
            O.parse_lods(bad)
    assert O.parse_lods("0.5, 0.25") == [0.5, 0.25] and O.parse_lods(None) == []


# ---------------------------------------------------------------------------- atomic failure
@pytest.mark.parametrize("fail_on,kwargs", [
    (("meshopt", 1), dict(ktx2=True, meshopt=True, lod="0.5,0.25")),
    (("simplify", 2), dict(meshopt=True, lod="0.5,0.25")),            # the first LOD succeeded, the second fails
    (("uastc", 1), dict(ktx2=True)),
])
def test_a_failed_step_leaves_no_outputs_and_no_temp_files(fake_tools, tmp_path, monkeypatch, capsys, fail_on, kwargs):
    calls, state = fake_tools
    state["fail_on"] = fail_on
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(O.tempfile, "tempdir", str(systmp))
    src = quad_glb(tmp_path / "in.glb")
    dest = tmp_path / "dest"
    assert O.optimise(src, dest / "out.glb", **kwargs) == 1
    assert not dest.exists() or list(dest.iterdir()) == []
    assert list(systmp.iterdir()) == [], "the work folder must be removed"
    err = capsys.readouterr().err
    assert "no output was written" in err and "boom: bad texture" in err
    assert src.is_file()


def test_a_missing_expected_output_counts_as_a_failure(fake_tools, tmp_path, monkeypatch):
    calls, _ = fake_tools
    monkeypatch.setattr(O, "_run", lambda cmd, timeout_s=0: subprocess.CompletedProcess(cmd, 0, "", ""))
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", meshopt=True) == 1
    assert not (tmp_path / "out.glb").exists()


def test_publish_failure_while_staging_leaves_existing_outputs_alone(tmp_path, monkeypatch):
    a, b = tmp_path / "a.src", tmp_path / "b.src"
    a.write_bytes(b"new-a")
    b.write_bytes(b"new-b")
    dest_a, dest_b = tmp_path / "d" / "a.glb", tmp_path / "d" / "b.glb"
    dest_a.parent.mkdir()
    dest_a.write_bytes(b"old-a")
    real = shutil.copyfile
    n = {"i": 0}

    def flaky(src, dst, *a, **k):
        n["i"] += 1
        if n["i"] == 2:
            raise OSError("disk full")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(O.shutil, "copyfile", flaky)
    with pytest.raises(O.PublishError):
        O._publish([(a, dest_a), (b, dest_b)], tmp_path / 'work')
    assert dest_a.read_bytes() == b"old-a" and not dest_b.exists()
    assert sorted(p.name for p in dest_a.parent.iterdir()) == ["a.glb"]


# ---------------------------------------------------------------------------- missing tools exit 2
def test_missing_node_exits_2_and_names_it(monkeypatch, which_table, tmp_path, capsys):
    monkeypatch.setattr(O, "resolve_gltf_transform", lambda: ["gt"])
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", meshopt=True) == 2
    err = capsys.readouterr().err
    assert "Node.js is missing" in err and "runs gltf-transform" in err
    assert not (tmp_path / "out.glb").exists()


def test_missing_gltf_transform_exits_2_with_the_install_line(monkeypatch, which_table, tmp_path, capsys):
    which_table["node"] = "C:/node/node.exe"
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", meshopt=True) == 2
    err = capsys.readouterr().err
    assert "gltf-transform is missing" in err and "npm install --global @gltf-transform/cli" in err
    assert "never installs" in err and "KTX-Software" not in err       # ktx is only named when --ktx2 asks for it


def test_missing_ktx_is_named_only_for_ktx2(monkeypatch, which_table, tmp_path, capsys):
    which_table["node"] = "C:/node/node.exe"
    monkeypatch.setattr(O, "resolve_gltf_transform", lambda: ["gt"])
    monkeypatch.setattr(O, "_run", lambda cmd, timeout_s=0: pytest.fail("nothing may run"))
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", ktx2=True) == 2
    err = capsys.readouterr().err
    assert "KTX-Software is missing" in err and "github.com/KhronosGroup/KTX-Software/releases" in err
    assert "`ktx`" in err


def test_everything_missing_is_reported_at_once(which_table, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "out.glb", ktx2=True, lod="0.5") == 2
    err = capsys.readouterr().err
    assert "Node.js is missing" in err and "gltf-transform is missing" in err and "KTX-Software is missing" in err


# ---------------------------------------------------------------------------- bad input and the CLI
def test_bad_input_exits_1(tmp_path, capsys):
    assert O.optimise(tmp_path / "none.glb", tmp_path / "o.glb", meshopt=True) == 1
    bad = tmp_path / "bad.glb"
    bad.write_bytes(b"nope")
    assert O.optimise(bad, tmp_path / "o.glb", meshopt=True) == 1
    good = quad_glb(tmp_path / "in.glb")
    assert O.optimise(good, tmp_path / "o.glb") == 1                       # no flag: nothing to do
    assert O.optimise(good, tmp_path / "o.glb", lod="2") == 1
    assert O.optimise(good, good, meshopt=True) == 1                       # output is the input
    assert not (tmp_path / "o.glb").exists()


def test_cli_wires_the_flags(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(O, "optimise", lambda src, out, **kw: seen.update(src=src, out=out, **kw) or 0)
    code = tabletop.main(["optimise", str(tmp_path / "a.glb"), "--ktx2", "--meshopt", "--lod", "0.5,0.25",
                          "--out", str(tmp_path / "b.glb")])
    assert code == 0
    assert seen == {"src": str(tmp_path / "a.glb"), "out": str(tmp_path / "b.glb"), "ktx2": True, "meshopt": True,
                    "lod": "0.5,0.25"}
    assert tabletop.main(["optimise", "a.glb"]) == 1                         # --out is required


def test_cli_without_node_tools_exits_2(which_table, tmp_path):
    src = quad_glb(tmp_path / "in.glb")
    assert tabletop.main(["optimise", str(src), "--meshopt", "--out", str(tmp_path / "o.glb")]) == 2


# ---------------------------------------------------------------------------- fix round 1
@pytest.mark.parametrize("name", ["R&D map.glb", "100%PATH%x.glb", "a^b.glb", "x&calc.glb"])
def test_no_user_path_reaches_a_command_line(fake_tools, tmp_path, name):
    calls, _ = fake_tools
    folder = tmp_path / "in & out %x% ^dir"
    folder.mkdir()
    src = quad_glb(folder / name)
    out = folder / ("o&" + name)
    assert O.optimise(src, out, ktx2=True, meshopt=True, lod="0.5") == 0
    assert out.is_file()
    for call in calls:
        for arg in call[1:]:
            if arg.endswith(".glb"):
                assert "&" not in arg and "%" not in arg and "^" not in arg and str(folder) not in arg, call
    assert Path(calls[0][2]).name == O.WORK_INPUT


def test_existing_outputs_survive_a_failed_step(fake_tools, tmp_path):
    calls, state = fake_tools
    state["fail_on"] = ("simplify", 2)
    src = quad_glb(tmp_path / "in.glb")
    out = tmp_path / "o.glb"
    out.write_bytes(b"old-main")
    (tmp_path / "o.lod1.glb").write_bytes(b"old-lod1")
    assert O.optimise(src, out, meshopt=True, lod="0.5,0.25") == 1
    assert out.read_bytes() == b"old-main" and (tmp_path / "o.lod1.glb").read_bytes() == b"old-lod1"
    assert not (tmp_path / "o.lod2.glb").exists()


def test_publish_into_a_directory_is_refused_before_anything_changes(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")
    out = tmp_path / "o.glb"
    out.write_bytes(b"old-main")
    (tmp_path / "o.lod1.glb").write_bytes(b"old-lod1")
    (tmp_path / "o.lod2.glb").mkdir()
    assert O.optimise(src, out, meshopt=True, lod="0.5,0.25") == 1
    err = capsys.readouterr().err
    assert "o.lod2.glb" in err and "not a file" in err and "Traceback" not in err
    assert out.read_bytes() == b"old-main" and (tmp_path / "o.lod1.glb").read_bytes() == b"old-lod1"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.glb", "o.glb", "o.lod1.glb", "o.lod2.glb"]


@pytest.mark.skipif(sys.platform != "win32", reason="a held-open file blocks a rename only on Windows")
def test_a_locked_destination_rolls_everything_back(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")
    out = tmp_path / "o.glb"
    out.write_bytes(b"old-main")
    (tmp_path / "o.lod1.glb").write_bytes(b"old-lod1")
    locked = tmp_path / "o.lod2.glb"
    locked.write_bytes(b"old-lod2")
    with open(locked, "rb"):                          # a viewer holding the file: it cannot be renamed or deleted
        code = O.optimise(src, out, meshopt=True, lod="0.5,0.25")
    err = capsys.readouterr().err
    assert code == 1 and "could not write the outputs" in err and "Traceback" not in err
    assert "o.lod2.glb" in err and "put back" in err
    assert out.read_bytes() == b"old-main"
    assert (tmp_path / "o.lod1.glb").read_bytes() == b"old-lod1" and locked.read_bytes() == b"old-lod2"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.glb", "o.glb", "o.lod1.glb", "o.lod2.glb"]


def test_a_failed_replace_puts_the_backups_back(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    new = {n: tmp_path / f"new-{n}" for n in ("main", "lod1")}
    for n, f in new.items():
        f.write_bytes(f"new-{n}".encode())
    d = tmp_path / "d"
    d.mkdir()
    (d / "o.glb").write_bytes(b"old-main")
    (d / "o.lod1.glb").write_bytes(b"old-lod1")
    (d / "o.lod3.glb").write_bytes(b"old-stale")
    real = os.replace
    seen = []

    def flaky(a, b):
        if str(b).endswith("o.glb"):                 # the main output is replaced last: fail there
            raise PermissionError("held by another process")
        seen.append(Path(b).name)
        return real(a, b)

    monkeypatch.setattr(O.os, "replace", flaky)
    with pytest.raises(O.PublishError) as e:
        O._publish([(new["main"], d / "o.glb"), (new["lod1"], d / "o.lod1.glb")], work, [d / "o.lod3.glb"])
    assert "o.glb" in str(e.value) and "o.lod1.glb" in seen
    assert (d / "o.glb").read_bytes() == b"old-main" and (d / "o.lod1.glb").read_bytes() == b"old-lod1"
    assert (d / "o.lod3.glb").read_bytes() == b"old-stale"
    assert sorted(p.name for p in d.iterdir()) == ["o.glb", "o.lod1.glb", "o.lod3.glb"]


def test_stale_lods_are_removed_by_the_exact_pattern_only(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")
    out = tmp_path / "map.glb"
    stale = [tmp_path / "map.lod2.glb", tmp_path / "map.lod3.glb", tmp_path / "MAP.LOD10.GLB"]
    keep = [tmp_path / n for n in ("other.lod3.glb", "map.lod3.glb.bak", "map.lodx.glb", "map.lod12.txt", "xmap.lod2.glb",
                                   "map.lod1.keep.glb")]
    for f in stale + keep:
        f.write_bytes(b"x")
    (tmp_path / "map.lod5.glb").mkdir()              # a directory with the pattern's name is not touched
    assert O.optimise(src, out, meshopt=True, lod="0.5") == 0
    assert all(not f.exists() for f in stale)
    said = capsys.readouterr().out
    assert all(f"removed stale {f.name}" in said for f in stale) and "removed stale other" not in said
    assert all(f.read_bytes() == b"x" for f in keep)
    assert (tmp_path / "map.lod5.glb").is_dir() and (tmp_path / "map.lod1.glb").is_file()


def test_the_input_is_never_removed_as_a_stale_lod(fake_tools, tmp_path):
    src = quad_glb(tmp_path / "map.lod3.glb")
    assert O.optimise(src, tmp_path / "map.glb", meshopt=True) == 0
    assert src.is_file()


def test_stale_files_come_back_when_publishing_fails(fake_tools, tmp_path):
    src = quad_glb(tmp_path / "in.glb")
    (tmp_path / "o.lod3.glb").write_bytes(b"stale")
    (tmp_path / "o.lod1.glb").mkdir()
    assert O.optimise(src, tmp_path / "o.glb", meshopt=True, lod="0.5") == 1
    assert (tmp_path / "o.lod3.glb").read_bytes() == b"stale" and not (tmp_path / "o.glb").exists()


def test_a_lod_name_may_not_overwrite_the_input(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "map.lod1.glb")
    before = src.read_bytes()
    assert O.optimise(src, tmp_path / "map.glb", meshopt=True, lod="0.5") == 1
    assert "is the input file" in capsys.readouterr().err
    assert src.read_bytes() == before and not (tmp_path / "map.glb").exists()


def test_a_timeout_kills_the_process_tree_of_the_child_it_started(monkeypatch):
    killed = []
    real_run = subprocess.run

    def spy(cmd, *a, **k):
        killed.append(list(cmd))
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(O.subprocess, "run", spy)
    started = []
    real_popen = subprocess.Popen

    def popen(*a, **k):
        p = real_popen(*a, **k)
        started.append(p)
        return p

    monkeypatch.setattr(O.subprocess, "Popen", popen)
    done = O._run([sys.executable, "-c", "import time; time.sleep(60)"], 1)
    assert done.returncode == 1 and "timed out after 1 s" in done.stderr
    assert started[0].poll() is not None, "the child must be dead"
    if os.name == "nt":
        assert killed == [["taskkill", "/T", "/F", "/PID", str(started[0].pid)]]


def test_run_reports_a_missing_program_as_a_failed_step():
    done = O._run(["definitely-not-a-program-xyz", "--version"])
    assert done.returncode == 1 and done.stderr


def test_an_old_ktx_is_not_resolved(which_table, monkeypatch):
    which_table["ktx"] = "C:/ktx/ktx.exe"
    for text, ok in [("ktx version: v4.4.0", True), ("ktx version: v4.3.2", False), ("ktx version: v4.10.0~3", True),
                     ("ktx version: v5.0.0", True), ("garbage", False), ("", False)]:
        monkeypatch.setattr(O, "_run", lambda cmd, timeout_s=0, t=text: subprocess.CompletedProcess(cmd, 0, t, ""))
        assert (O.resolve_ktx() == "C:/ktx/ktx.exe") is ok, text
    assert O.ktx_status()[1] is None
    which_table.clear()
    assert O.resolve_ktx() is None


def test_an_old_ktx_exits_2_with_its_version(which_table, monkeypatch, tmp_path, capsys):
    which_table["node"] = "C:/node/node.exe"
    monkeypatch.setattr(O, "resolve_gltf_transform", lambda: ["gt"])
    monkeypatch.setattr(O, "ktx_status", lambda: ("C:/ktx/ktx.exe", "4.3.2"))
    monkeypatch.setattr(O, "_run", lambda cmd, timeout_s=0: pytest.fail("nothing may run"))
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "o.glb", ktx2=True) == 2
    err = capsys.readouterr().err
    assert "too old" in err and "4.3.2" in err and "4.4.0 or newer" in err and not (tmp_path / "o.glb").exists()


def test_the_npx_probe_has_a_short_timeout(which_table, monkeypatch):
    which_table["npx"] = "C:/node/npx.cmd"
    seen = []
    monkeypatch.setattr(O, "_run", lambda cmd, timeout_s=0: seen.append(timeout_s) or subprocess.CompletedProcess(cmd, 1, "", ""))
    assert O.resolve_gltf_transform() is None
    assert seen == [O.PROBE_TIMEOUT_S] and O.PROBE_TIMEOUT_S <= 20


def test_ktx2_warns_when_a_texture_is_still_png(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")            # the fake tools copy the input unchanged: nothing becomes KTX2
    assert O.optimise(src, tmp_path / "o.glb", ktx2=True) == 0
    err = capsys.readouterr().err
    assert "warning" in err and "'floor'" in err and "still PNG or JPEG" in err


def test_no_ktx2_warning_without_the_flag(fake_tools, tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb")
    assert O.optimise(src, tmp_path / "o.glb", meshopt=True) == 0
    assert "warning" not in capsys.readouterr().err


def test_a_malformed_accessor_exits_1_cleanly(tmp_path, capsys):
    doc = {"asset": {"version": "2.0"}, "meshes": [{"primitives": [{"attributes": {"POSITION": 99}}]}],
           "accessors": [], "bufferViews": [], "buffers": [{"byteLength": 0}]}
    bad = raw_glb(tmp_path / "bad.glb", doc, b"")
    assert O.optimise(bad, tmp_path / "o.glb", meshopt=True) == 1
    err = capsys.readouterr().err
    assert "cannot read bad.glb" in err and "Traceback" not in err
    doc["meshes"] = [{"primitives": [{"attributes": {"POSITION": "x"}}]}]
    assert O.optimise(raw_glb(tmp_path / "bad2.glb", doc, b""), tmp_path / "o.glb", meshopt=True) == 1


def test_sparse_accessors_count_their_full_size(tmp_path):
    doc = {"asset": {"version": "2.0"}, "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
           "accessors": [{"componentType": 5126, "count": 10, "type": "VEC3",
                          "sparse": {"count": 1, "indices": {"bufferView": 0, "componentType": 5123},
                                     "values": {"bufferView": 0}}}],
           "bufferViews": [{"buffer": 0, "byteLength": 8}], "buffers": [{"byteLength": 8}]}
    assert O.estimate_gpu_bytes(raw_glb(tmp_path / "s.glb", doc, b"\0" * 8))["vertex_bytes"] == 120


def test_ktx2_level_count_zero_counts_the_base_level():
    blob = bytearray(ktx2_blob(8, 8, [256]))
    struct.pack_into("<I", blob, 40, 0)
    k = O.parse_ktx2(bytes(blob))
    assert len(k["levels"]) == 1 and k["gpu_bytes"] == 256


def test_a_uri_image_is_reported_unknown_with_zero_bytes(tmp_path):
    doc = {"asset": {"version": "2.0"}, "images": [{"uri": "tex.png", "name": "outside"}],
           "bufferViews": [], "buffers": [{"byteLength": 0}]}
    est = O.estimate_gpu_bytes(raw_glb(tmp_path / "u.glb", doc, b""))
    assert est["textures"] == [{"name": "outside", "format": "unknown", "width": 0, "height": 0, "bytes": 0}]


def test_quantised_geometry_shows_a_smaller_estimate(tmp_path):
    def build(ctype, normalized):
        acc = {"bufferView": 0, "componentType": ctype, "count": 100, "type": "VEC3"}
        if normalized:
            acc["normalized"] = True
        doc = {"asset": {"version": "2.0"}, "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
               "accessors": [acc], "bufferViews": [{"buffer": 0, "byteLength": 8}], "buffers": [{"byteLength": 8}]}
        return O.estimate_gpu_bytes(raw_glb(tmp_path / f"q{ctype}.glb", doc, b"\0" * 8))["vertex_bytes"]

    assert build(5126, False) == 1200 and build(5122, True) == 600 and build(5120, True) == 300


# ---------------------------------------------------------------------------- real run (skipped without the tools)
@pytest.mark.skipif(not (shutil.which("gltf-transform") and shutil.which("ktx")),
                    reason="needs gltf-transform and KTX-Software (the skill never installs them)")
def test_real_run_shrinks_textures_and_writes_lods(tmp_path, capsys):
    src = quad_glb(tmp_path / "in.glb", 256, 256)
    out = tmp_path / "out.glb"
    assert O.optimise(src, out, ktx2=True, meshopt=True, lod="0.5") == 0
    assert out.is_file() and (tmp_path / "out.lod1.glb").is_file()
    before, after = O.estimate_gpu_bytes(src), O.estimate_gpu_bytes(out)
    assert after["textures"][0]["format"] == "ktx2" and after["texture_bytes"] < before["texture_bytes"]
